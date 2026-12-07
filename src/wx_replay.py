"""Offline replay (holdout) of the CAL model vs Polymarket market prices.
Decision time: D-1 18:00 station-local. Price: CLOB prices-history last point <= decision (mid/last, NO depth).
Indicative only: no order book depth history, assumes half-spread 0.01 + taker fee.
Usage: wx_replay.py PARAMS_TAG START END
"""
import sys, os, json, datetime as dt, math
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
import pandas as pd, numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from common import get, ROOT, parse_bucket, settle_value, poly_fee_per_share
from wx_model import bucket_probs, params_for

STN = {x["city"]: x for x in json.load(open(os.path.join(ROOT, "config", "stations.json")))}
tag, A, B = sys.argv[1], sys.argv[2], sys.argv[3]
P = json.load(open(os.path.join(ROOT, "calib", f"params_{tag}.json")))["stations"]
obs = pd.read_csv(os.path.join(ROOT, "calib", "obs_daily.csv")); fc = pd.read_csv(os.path.join(ROOT, "calib", "fc_daily.csv"))
obs = obs.set_index(["city", "ldate"]); fc = fc.set_index(["city", "ldate"])

def slug(city, d):
    return f"highest-temperature-in-{city}-on-{d.strftime('%B').lower()}-{d.day}-{d.year}"

def one(args):
    city, d = args
    try:
        ev = get("https://gamma-api.polymarket.com/events", {"slug": slug(city, d)}).json()
        if not ev: return []
        ev = ev[0]; st = STN[city]
        dec = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(18, 0), ZoneInfo(st["tz"]))
        ts = int(dec.timestamp())
        rows = []
        for m in ev["markets"]:
            b = parse_bucket(m["groupItemTitle"]); tok = json.loads(m["clobTokenIds"])[0]
            res = json.loads(m["outcomePrices"]) if m.get("closed") else None
            h = get("https://clob.polymarket.com/prices-history", {"market": tok, "startTs": ts - 6 * 3600, "endTs": ts, "fidelity": 10}).json().get("history", [])
            px = h[-1]["p"] if h else None
            rows.append(dict(city=city, date=d.isoformat(), bucket=m["groupItemTitle"], lo=b[0], hi=b[1], unit=b[2],
                             px=px, px_t=h[-1]["t"] if h else None, resolved_yes=(float(res[0]) if res else None)))
        return rows
    except Exception as e:
        print("ERR", city, d, e); return []

days = pd.date_range(A, B).date
jobs = [(c, d) for c in STN for d in days]
with ThreadPoolExecutor(8) as ex:
    allrows = [r for rs in ex.map(one, jobs) for r in rs]
df = pd.DataFrame(allrows)
out = []
for (city, date), g in df.groupby(["city", "date"]):
    k = (city, date)
    if k not in fc.index or pd.isna(fc.loc[k, "fc1"]): continue
    mu, sig = params_for("CAL", P[city], 1, float(fc.loc[k, "fc1"]), None)
    probs = bucket_probs(list(zip(g.lo, g.hi, g.unit)), mu, sig)
    g = g.copy(); g["p_model"] = probs
    if k in obs.index:
        sv = settle_value(float(obs.loc[k, "tmax_c"]), g.unit.iloc[0])
        g["our_yes"] = [(lo <= sv <= hi) * 1.0 for lo, hi in zip(g.lo, g.hi)]
    out.append(g)
r = pd.concat(out)
r.to_csv(os.path.join(ROOT, "calib", f"replay_{tag}_{A}_{B}.csv"), index=False)
r = r.dropna(subset=["px", "resolved_yes"])
r = r[r.resolved_yes.isin([0.0, 1.0])]
print("events", r.groupby(["city", "date"]).ngroups, "bucket rows", len(r))
print("settlement agreement (our METAR calc vs official):", (r.our_yes == r.resolved_yes).mean().round(4))
y = r.resolved_yes
print("Brier model %.4f  market %.4f  blend50 %.4f" % (((r.p_model - y) ** 2).mean(), ((r.px - y) ** 2).mean(), (((r.p_model + r.px) / 2 - y) ** 2).mean()))
print("LogLoss model %.4f market %.4f" % (-(y * np.log(r.p_model.clip(1e-4, 1 - 1e-4)) + (1 - y) * np.log(1 - r.p_model.clip(1e-4, 1 - 1e-4))).mean(),
      -(y * np.log(r.px.clip(1e-4, 1 - 1e-4)) + (1 - y) * np.log(1 - r.px.clip(1e-4, 1 - 1e-4))).mean()))
# indicative trades
tr = []
for _, x in r.iterrows():
    for side in ("YES", "NO"):
        p = x.p_model if side == "YES" else 1 - x.p_model
        c = (x.px if side == "YES" else 1 - x.px) + 0.01
        if c >= 0.99 or c <= 0.01: continue
        cost = c + poly_fee_per_share(c)
        if p - cost >= 0.08:
            win = x.resolved_yes if side == "YES" else 1 - x.resolved_yes
            tr.append(dict(city=x.city, date=x.date, bucket=x.bucket, side=side, p=p, cost=cost, win=win, ret=(win - cost) / cost))
t = pd.DataFrame(tr)
if len(t):
    print(f"indicative trades {len(t)}  win {t.win.mean():.3f}  mean model p {t.p.mean():.3f}  mean cost {t.cost.mean():.3f}  avg return/$ {t.ret.mean():+.3f}  median {t.ret.median():+.3f}")
    print(t.groupby("side").agg(n=("ret", "size"), win=("win", "mean"), p=("p", "mean"), cost=("cost", "mean"), ret=("ret", "mean")).round(3))
    t.to_csv(os.path.join(ROOT, "calib", f"replay_trades_{tag}_{A}_{B}.csv"), index=False)
