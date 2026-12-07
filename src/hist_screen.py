"""Historical screen (NOT forward evidence). Survivorship-aware daily backtest on data.binance.vision USDT-M perps.
Weights held constant between rebalances (daily re-weighting approximation). Costs: turnover*(fee+slip); funding from real prints.
Delisted symbols: return to last available close, then flat (likely optimistic for shorts/longs caught in delisting)."""
import os, json, numpy as np, pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); H = os.path.join(ROOT, "hist")
EXCL = {"USDCUSDT","FDUSDUSDT","TUSDUSDT","BUSDUSDT","USDPUSDT","DAIUSDT","USDEUSDT","USD1USDT","EURUSDT","XUSDUSDT","RLUSDUSDT","PYUSDUSDT","BFUSDUSDT","PAXGUSDT","XAUTUSDT"}
k = pd.read_parquet(os.path.join(H, "klines_1d.parquet")); k = k[~k.symbol.isin(EXCL)]
k["date"] = pd.to_datetime(k.open_time, unit="ms").dt.normalize()
C = k.pivot_table(index="date", columns="symbol", values="close"); V = k.pivot_table(index="date", columns="symbol", values="quote_vol")
f = pd.read_parquet(os.path.join(H, "funding.parquet")); f["date"] = pd.to_datetime(f.funding_time, unit="ms").dt.normalize()
FD = f.groupby(["date", "symbol"]).rate.sum().unstack().reindex(index=C.index, columns=C.columns).fillna(0)
R = C.pct_change(fill_method=None)              # return on day t = close_t/close_{t-1}-1 ; NaN after delisting -> 0
R = R.where(C.notna(), 0).fillna(0)
age = C.notna().cumsum()
qv30 = V.rolling(30, min_periods=30).sum()

def universe(d, n, skip=0, min_qv=None, min_age=120):
    q = qv30.loc[d][(age.loc[d] >= min_age) & C.loc[d].notna()].dropna().sort_values(ascending=False)
    q = q.iloc[skip:]
    if min_qv: q = q[q >= min_qv]
    return list(q.index[:n]) if n else list(q.index)

def run(name, rebal_dates, weight_fn, fee=0.0007):
    W = pd.DataFrame(0.0, index=C.index, columns=C.columns); cur = pd.Series(0.0, index=C.columns); last = None
    rd = set(rebal_dates)
    for d in C.index:
        if d in rd:
            cur = pd.Series(0.0, index=C.columns); w = weight_fn(d)
            for s, x in w.items(): cur[s] = x
        W.loc[d] = cur
    Wp = W.shift(1).fillna(0)                         # weights decided at close d apply to day d+1
    gross = (Wp * R).sum(axis=1); fund = -(Wp * FD).sum(axis=1)
    turn = (W - W.shift(1).fillna(0)).abs().sum(axis=1).shift(1).fillna(0)
    out = {}
    for tag, mult in (("base", 1), ("stress", 2)):
        net = gross + fund - turn * fee * mult
        out[tag] = net.clip(lower=-1)
    return out, fund

def stats(r, a, b):
    r = r[(r.index >= a) & (r.index <= b)]
    eq = (1 + r).cumprod(); m = (1 + r).groupby(r.index.to_period("M")).prod() - 1
    return dict(arith_m=m.mean(), geo_m=(eq.iloc[-1]) ** (1 / len(m)) - 1 if len(m) else np.nan, total=eq.iloc[-1] - 1,
                maxdd=(eq / eq.cummax() - 1).min(), neg_months=int((m < 0).sum()), months=len(m))

start = pd.Timestamp("2024-05-01")
days = C.index[C.index >= start]
month_starts = [d for d in days if d.day == 1]
mondays = [d for d in days if d.weekday() == 6]          # Sunday close -> Monday trading (approx Mon 01:00)
def mom90(d):
    u = universe(d, 20); r = (C.loc[d, u] / C.shift(90).loc[d, u] - 1).dropna().sort_values()
    return {**{s: 0.125 for s in r.index[-4:]}, **{s: -0.125 for s in r.index[:4]}}
def momfip(d):
    u = universe(d, 30); c = C[u].loc[:d].iloc[-22:]; rr = c.pct_change().iloc[1:]; ret = c.iloc[-1] / c.iloc[0] - 1
    fip = np.sign(ret) * ((rr < 0).mean() - (rr > 0).mean()); sc = (ret.rank() + fip.rank(ascending=False)).dropna().sort_values()
    return {**{s: 0.25 for s in sc.index[-2:]}, **{s: -0.25 for s in sc.index[:2]}}
def xsmom21_3x(d):
    u = universe(d, 30); r = (C.loc[d, u] / C.shift(21).loc[d, u] - 1).dropna().sort_values()
    return {**{s: 0.5 for s in r.index[-3:]}, **{s: -0.5 for s in r.index[:3]}}
def trend5x(d):
    out = {}
    for s in ("BTCUSDT", "ETHUSDT"):
        c = C[s].loc[:d].dropna(); out[s] = 2.5 if c.iloc[-1] > c.iloc[-50:].mean() else -2.5
    return out
def topmovers(d):
    u = universe(d, 0, skip=30, min_qv=5e7, min_age=60); r = (C.loc[d, u] / C.shift(7).loc[d, u] - 1).dropna().sort_values()
    return {s: 1.0 for s in r.index[-3:]}
def btc(d): return {"BTCUSDT": 1.0}
S = {"MOM90_M": (month_starts, mom90, 0.0007), "MOMFIP_W": (mondays, momfip, 0.0007), "BTC_HOLD": ([days[0]], btc, 0.0007),
     "AGG_XSMOM_3X": (mondays, xsmom21_3x, 0.0007), "AGG_BTCETH_TREND_5X": (list(days), trend5x, 0.0007), "AGG_TOPMOVERS_SC(no stop)": (list(days), topmovers, 0.0017)}
periods = [("2024-06-01", "2024-12-31"), ("2025-01-01", "2025-12-31"), ("2026-01-01", "2026-11-30")]
rows = []
for n, (rdts, fn, fee) in S.items():
    o, fund = run(n, rdts, fn, fee)
    for a, b in periods:
        for tag in ("base", "stress"):
            st = stats(o[tag], pd.Timestamp(a), pd.Timestamp(b)); rows.append(dict(strategy=n, period=f"{a[:7]}..{b[:7]}", cost=tag, **st))
    print("done", n, flush=True)
df = pd.DataFrame(rows); df.to_csv(os.path.join(H, "screen_results.csv"), index=False)
pd.set_option("display.width", 200)
print(df[df.cost == "stress"].round(4).to_string(index=False))

# --- sanity: TOPMOVERS unlevered (1/3 each), per-period, and the largest single-day leg moves
if __name__ == "__main__":
    o, _ = run("tm1x", list(days), lambda d: {s: 1/3 for s in topmovers(d)}, 0.0017)
    for a, b in periods: print("TOPMOVERS 1x gross", a[:7], {k: round(v, 4) for k, v in stats(o["stress"], pd.Timestamp(a), pd.Timestamp(b)).items()})
    print("daily mean ret 1x:", round(o["base"].mean(), 5), "worst day:", round(o["base"].min(), 4), "best day:", round(o["base"].max(), 4))
