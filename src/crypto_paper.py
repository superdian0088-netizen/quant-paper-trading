"""Leaderboard B: forward PAPER trading of Binance USDT-M cross-sectional strategies.
Runs hourly. Rebalance at pre-registered times; marks hourly; applies real funding prints.
PAPER ONLY: public REST endpoints, no keys, no orders.
"""
import sys, os, json, math, time, csv, traceback, datetime as dt
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
from common import get, ROOT, iso, utcnow, sha256_file, log
from execution import PaperAdapter, plan_basket, pretrade_check, execute, reconcile, RiskGuard, OrderJournal
JOURNAL = OrderJournal(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'ledgers', 'crypto_orders.jsonl'))

CFG = json.load(open(os.path.join(ROOT, "config", "crypto_v1.json")))
FREEZE = os.path.join(ROOT, "config", "FREEZE_crypto_v1.json")
LED = os.path.join(ROOT, "ledgers"); STATE_P = os.path.join(LED, "crypto_state.json")
F = "https://fapi.binance.com"; NAME = "crypto"

def frozen_ok():
    if not os.path.exists(FREEZE): return False, "no freeze record"
    fz = json.load(open(FREEZE))
    for rel, h in fz["files"].items():
        if sha256_file(os.path.join(ROOT, rel)) != h: return False, f"hash mismatch {rel}"
    return True, fz["config_sha256"]

def append_csv(path, rows, cols):
    if not rows: return
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if new: w.writeheader()
        for r in rows: w.writerow(r)

FILL_COLS = ["fill_id", "strategy", "config_sha256", "ts_utc", "rebalance_id", "symbol", "side", "qty", "ref_bid", "ref_ask", "fill_price",
             "notional", "fee", "slippage_cost", "target_weight", "reason"]
EQ_COLS = ["ts_utc", "strategy", "cash", "upnl", "equity", "gross_exposure", "net_exposure", "n_pos", "funding_cum", "fees_cum", "slip_cum"]
SIG_COLS = ["ts_utc", "strategy", "rebalance_id", "symbol", "rank", "score", "target_weight", "feasible_at_100u", "note"]
FUND_COLS = ["ts_utc", "strategy", "symbol", "funding_time_utc", "rate", "mark_price", "qty", "payment"]

# ---------- market data ----------
def exchange_info():
    return get(F + "/fapi/v1/exchangeInfo").json()["symbols"]

_UNI = {}
QV = {}
def universe(info, n, now):
    key = now.strftime("%Y%m%d%H")
    if key in _UNI: return _UNI[key][:n]
    ex = set(CFG["exclude_bases"])
    cands = [s for s in info if s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT" and s["status"] == "TRADING"
             and s.get("underlyingType") == "COIN" and s["baseAsset"] not in ex
             and (now.timestamp() * 1000 - s["onboardDate"]) > CFG["min_listing_days"] * 86400000]
    def qv(s):
        k = get(F + "/fapi/v1/klines", {"symbol": s["symbol"], "interval": "1d", "limit": 31}).json()
        k = [x for x in k if x[6] < now.timestamp() * 1000]  # completed days only
        return (sum(float(x[7]) for x in k[-30:]), s["symbol"]) if len(k) >= 30 else None
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(12) as ex_:
        vol = [v for v in ex_.map(qv, cands) if v]
    vol.sort(reverse=True)
    QV.update({s_: v_ for v_, s_ in vol})
    _UNI[key] = [s for _, s in vol]
    return _UNI[key][:n]

def closes_daily(sym, n, now):
    k = get(F + "/fapi/v1/klines", {"symbol": sym, "interval": "1d", "limit": n + 2}).json()
    k = [x for x in k if x[6] < now.timestamp() * 1000]
    return np.array([float(x[4]) for x in k])

def rsj(sym, now):
    k = get(F + "/fapi/v1/klines", {"symbol": sym, "interval": "1h", "limit": 722}).json()
    k = [x for x in k if x[6] < now.timestamp() * 1000][-720:]
    c = np.array([float(x[4]) for x in k]); o = float(k[0][1])
    r = np.diff(np.log(np.concatenate([[o], c])))
    rv = (r ** 2).sum()
    return ((r[r > 0] ** 2).sum() - (r[r < 0] ** 2).sum()) / rv if rv > 0 else 0.0

def signals(name, sc, info, now):
    if sc["signal"] == "btc":
        return [("BTCUSDT", 1, 1.0, sc["gross"])]
    uni = universe(info, sc["universe_n"], now)
    sc_ = []
    for s in uni:
        try:
            if sc["signal"] == "ret90":
                c = closes_daily(s, 91, now); sc_.append((s, c[-1] / c[-91] - 1))
            elif sc["signal"] == "rsj720h":
                sc_.append((s, -rsj(s, now)))  # long LOW rsj => higher score
            elif sc["signal"] == "mom21_fip":
                c = closes_daily(s, 22, now); r = np.diff(c[-22:]) / c[-22:-1]
                ret = c[-1] / c[-22] - 1
                fip = np.sign(ret) * ((r < 0).mean() - (r > 0).mean())
                sc_.append((s, ret, fip))
        except Exception as e:
            log(NAME, f"signal fail {s} {e}")
        time.sleep(0.03)
    if sc["signal"] == "mom21_fip":
        d = pd.DataFrame(sc_, columns=["s", "ret", "fip"])
        d["score"] = d.ret.rank(ascending=True) + d.fip.rank(ascending=False)  # high mom + low (smooth) ID
        sc_ = list(zip(d.s, d.score))
    sc_.sort(key=lambda x: -x[1])
    nl, ns = sc["n_long"], sc["n_short"]
    out = []
    for i, (s, v) in enumerate(sc_):
        w = 0.0
        if i < nl: w = sc["gross"] / 2 / nl
        elif i >= len(sc_) - ns: w = -sc["gross"] / 2 / ns
        out.append((s, i + 1, v, w))
    return out

def due(name, sc, S, now):
    last = S.get("last_rebalance")
    if last is None: return CFG["inception_rebalance"] and sc["schedule"] != "none"
    last = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
    if sc["schedule"] == "monthly":
        b = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return last < b <= now
    if sc["schedule"] == "weekly_mon_01":
        b = (now - dt.timedelta(days=now.weekday())).replace(hour=1, minute=0, second=0, microsecond=0)
        if b > now: b -= dt.timedelta(days=7)
        return last < b <= now
    return False

def lot(info_map, sym):
    s = info_map[sym]; step = mn = 0.0; minq = 0.0
    for f in s["filters"]:
        if f["filterType"] == "MARKET_LOT_SIZE": step = float(f["stepSize"]); minq = float(f["minQty"])
        if f["filterType"] == "MIN_NOTIONAL": mn = float(f["notional"])
    return step, minq, mn

def apply_fills(S, results):
    """Update paper positions/cash from adapter fill results (realize PnL on reductions)."""
    for r in results:
        if r.get("status") != "FILLED" or "leg" not in r: continue
        s = r["symbol"]; px = r["avg_price"]; dq = r["qty"] * (1 if r["side"] == "BUY" else -1)
        p = S["pos"].get(s, {"qty": 0.0, "entry": px}); q0, e0 = p["qty"], p["entry"]
        if q0 == 0 or np.sign(q0) == np.sign(dq):
            nq = q0 + dq; S["pos"][s] = {"qty": nq, "entry": (q0 * e0 + dq * px) / nq}
        else:
            closed = min(abs(dq), abs(q0)) * np.sign(q0); S["cash"] += closed * (px - e0); nq = q0 + dq
            if abs(nq) < 1e-12: S["pos"].pop(s, None)
            elif np.sign(nq) == np.sign(q0): S["pos"][s] = {"qty": nq, "entry": e0}
            else: S["pos"][s] = {"qty": nq, "entry": px}
        S["cash"] -= r["fee"]; S["fees_cum"] = S.get("fees_cum", 0) + r["fee"]
        S["slip_cum"] = S.get("slip_cum", 0) + abs(px - r["mid"]) * r["qty"]

def rebalance(name, S, targets, info_map, book, now, chash, rid, equity):
    rules = {s: lot(info_map, s) for s in set(book) & set(info_map)}
    ad = PaperAdapter(CFG, book, rules)
    tw = {s: w for s, _, _, w in targets if w != 0}
    legs = plan_basket(name, rid, tw, {s: p["qty"] for s, p in S["pos"].items()}, equity, ad)
    ok, why = pretrade_check(legs, equity, equity, CFG)
    rows = []
    if not ok:
        log(NAME, f"{name} {rid} PRETRADE CHECK FAILED -> keep old portfolio: {why}")
        rows.append(dict(fill_id=f"{rid}-ABORT", strategy=name, config_sha256=chash, ts_utc=iso(now), rebalance_id=rid, symbol="*", side="NONE", qty=0, reason="pretrade_abort:" + ";".join(why)[:300]))
        return rows
    res = execute(name, legs, ad, JOURNAL, NAME)
    apply_fills(S, res)
    for r in res:
        if "leg" not in r: continue
        l = r["leg"]
        rows.append(dict(fill_id=r["client_id"], strategy=name, config_sha256=chash, ts_utc=iso(now), rebalance_id=rid, symbol=r["symbol"], side=r["side"],
                         qty=r["qty"], ref_bid=book[r["symbol"]][0], ref_ask=book[r["symbol"]][1], fill_price=r["avg_price"], notional=r["qty"] * r["avg_price"],
                         fee=r["fee"], slippage_cost=abs(r["avg_price"] - r["mid"]) * r["qty"], target_weight=l["target_w"], reason="rebalance"))
    S["last_rebalance"] = iso(now)
    return rows

def mid(book, s):
    b = book.get(s); return (b[0] + b[1]) / 2 if b else 0.0

def apply_funding(name, S, now, marks):
    rows = []
    since = S.get("funding_checked_ms")
    for s, p in S["pos"].items():
        if s == "__": continue
        st = since or int((now - dt.timedelta(hours=1)).timestamp() * 1000)
        fr = get(F + "/fapi/v1/fundingRate", {"symbol": s, "startTime": st + 1, "limit": 100}).json()
        for f in fr:
            if f["fundingTime"] > now.timestamp() * 1000: continue
            mp = float(f.get("markPrice") or marks.get(s, 0)); rate = float(f["fundingRate"])
            pay = -p["qty"] * mp * rate
            S["cash"] += pay; S["funding_cum"] = S.get("funding_cum", 0) + pay
            rows.append(dict(ts_utc=iso(now), strategy=name, symbol=s, funding_time_utc=iso(dt.datetime.fromtimestamp(f["fundingTime"] / 1000, dt.timezone.utc)),
                             rate=rate, mark_price=mp, qty=p["qty"], payment=pay))
    S["funding_checked_ms"] = int(now.timestamp() * 1000)
    return rows

def run_once():
    now = utcnow()
    ok, chash = frozen_ok()
    start = dt.datetime.fromisoformat(CFG["forward_start_utc"].replace("Z", "+00:00"))
    if not ok: log(NAME, f"FREEZE CHECK FAILED ({chash}); not trading"); return
    if now < start: log(NAME, "before forward start; idle"); return
    state = json.load(open(STATE_P)) if os.path.exists(STATE_P) else {k: {"cash": CFG["bankroll"], "pos": {}} for k in CFG["strategies"]}
    bt = {x["symbol"]: (float(x["bidPrice"]), float(x["askPrice"])) for x in get(F + "/fapi/v1/ticker/bookTicker").json() if float(x["bidPrice"]) > 0}
    pidx = {x["symbol"]: float(x["markPrice"]) for x in get(F + "/fapi/v1/premiumIndex").json()}
    info = None; imap = None; fills, sigs, funds, eqs = [], [], [], []
    guard = RiskGuard(CFG)
    for name, sc in CFG["strategies"].items():
        S = state[name]
        funds += apply_funding(name, S, now, pidx)
        up = {s: p["qty"] * (pidx.get(s, p["entry"]) - p["entry"]) for s, p in S["pos"].items()}
        equity = S["cash"] + sum(up.values())
        act, legs_cut = guard.check(name, S, equity, up, now)
        if act == "HALTED": pass
        elif act in ("FLATTEN_AND_HALT", "CUT_LEGS") and legs_cut:
            if imap is None: info = exchange_info(); imap = {s["symbol"]: s for s in info}
            keep = [(s, 0, 0, (S["pos"][s]["qty"] * pidx[s] / equity)) for s in S["pos"] if s not in legs_cut]
            rid = f"{name}-RISK-{now.strftime('%Y%m%dT%H')}"
            log(NAME, f"{name} RISK {act} legs={legs_cut}")
            fills += rebalance(name, S, keep, imap, bt, now, chash, rid, equity)
        elif due(name, sc, S, now):
            if imap is None: info = exchange_info(); imap = {s["symbol"]: s for s in info}
            rid = f"{name}-{now.strftime('%Y%m%dT%H')}"
            t = signals(name, sc, info, now)
            # feasibility of the same basket at the small (100U) bankroll, recorded for the live plan
            ad100 = PaperAdapter(CFG, bt, {s: lot(imap, s) for s in set(bt) & set(imap)})
            l100 = plan_basket(name, rid + "-f100", {s: w for s, _, _, w in t if w}, {}, CFG["feasibility_bankroll"], ad100)
            ok100, why100 = pretrade_check(l100, CFG["feasibility_bankroll"], CFG["feasibility_bankroll"], CFG)
            bad100 = {w.split(":")[0] for w in why100}
            for s, rk, v, w in t:
                sigs.append(dict(ts_utc=iso(now), strategy=name, rebalance_id=rid, symbol=s, rank=rk, score=v, target_weight=w,
                                 feasible_at_100u=int(s not in bad100), note="" if ok100 else "basket_infeasible_at_100u"))
            fills += rebalance(name, S, t, imap, bt, now, chash, rid, equity)
            log(NAME, f"{name} rebalanced {rid}: " + ", ".join(f"{s}:{w:+.3f}" for s, _, _, w in t if w))
        up = sum(p["qty"] * (pidx.get(s, p["entry"]) - p["entry"]) for s, p in S["pos"].items())
        gross = sum(abs(p["qty"]) * pidx.get(s, p["entry"]) for s, p in S["pos"].items())
        net = sum(p["qty"] * pidx.get(s, p["entry"]) for s, p in S["pos"].items())
        eqs.append(dict(ts_utc=iso(now), strategy=name, cash=S["cash"], upnl=up, equity=S["cash"] + up, gross_exposure=gross, net_exposure=net,
                        n_pos=len(S["pos"]), funding_cum=S.get("funding_cum", 0), fees_cum=S.get("fees_cum", 0), slip_cum=S.get("slip_cum", 0)))
    append_csv(os.path.join(LED, "crypto_fills.csv"), fills, FILL_COLS)
    append_csv(os.path.join(LED, "crypto_signals.csv"), sigs, SIG_COLS)
    append_csv(os.path.join(LED, "crypto_funding.csv"), funds, FUND_COLS)
    append_csv(os.path.join(LED, "crypto_equity.csv"), eqs, EQ_COLS)
    json.dump(state, open(STATE_P + ".tmp", "w")); os.replace(STATE_P + ".tmp", STATE_P)
    log(NAME, "run ok " + " ".join(f"{e['strategy']}={e['equity']:.2f}" for e in eqs))

def main():
    once = "--once" in sys.argv
    pend = JOURNAL.pending()
    if pend: log(NAME, f"startup: {len(pend)} non-terminal journal entries (paper fills are synchronous; live mode would reconcile by client id)")
    while True:
        try: run_once()
        except Exception: log(NAME, "error " + traceback.format_exc().replace("\n", " | "))
        open(os.path.join(ROOT, "logs", "crypto_heartbeat"), "w").write(iso(utcnow()))
        if once: break
        t = time.time(); nxt = 3600 - (t % 3600) + 90   # run at hh:01:30 UTC
        time.sleep(nxt)

if __name__ == "__main__":
    main()
