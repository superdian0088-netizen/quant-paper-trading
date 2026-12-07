#!/usr/bin/env python3
"""One-command ledger report:  ./venv/bin/python report.py   (PAPER ledgers only)"""
import os, sys, json, glob, math, datetime as dt
import pandas as pd, numpy as np
from zoneinfo import ZoneInfo
ROOT = os.path.dirname(os.path.abspath(__file__)); L = os.path.join(ROOT, "ledgers")
TPE = ZoneInfo("Asia/Taipei")
def rd(n): p = os.path.join(L, n); return pd.read_csv(p) if os.path.exists(p) and os.path.getsize(p) > 0 else pd.DataFrame()
def tpe(s): return pd.to_datetime(s, utc=True).dt.tz_convert(TPE)

def curve_stats(eq, start_val):
    """eq: Series of equity indexed by tz-aware ts. Returns dict of stats incl. arithmetic/geometric monthly."""
    if eq.empty: return {}
    e = pd.concat([pd.Series([start_val], index=[eq.index[0] - pd.Timedelta(seconds=1)]), eq])
    dd = (e / e.cummax() - 1).min()
    daily = e.resample("1D").last().dropna(); dr = daily.pct_change().dropna()
    days = max((e.index[-1] - e.index[0]).total_seconds() / 86400, 1e-9)
    tot = e.iloc[-1] / start_val - 1
    geo_m = (1 + tot) ** (30.4375 / days) - 1 if tot > -1 else -1
    return dict(final=e.iloc[-1], net_pnl=e.iloc[-1] - start_val, total_ret=tot, days=days, max_dd=dd,
                arith_month=(dr.mean() * 30.4375 if len(dr) else np.nan), geo_month=geo_m, n_days=len(dr))

def fmt(d):
    if not d: return "no data"
    m = (f"arith/mo {d['arith_month']:+.2%} | geo/mo {d['geo_month']:+.2%}") if d["days"] >= 7 else "monthly n/a (<7d of data)"
    return f"final {d['final']:.2f} | net {d['net_pnl']:+.2f} ({d['total_ret']:+.2%}) over {d['days']:.1f}d | maxDD {d['max_dd']:.2%} | {m}"

def gaps(ts, max_gap_min):
    t = pd.to_datetime(ts, utc=True).sort_values(); g = t.diff()
    bad = g[g > pd.Timedelta(minutes=max_gap_min)]
    return [(str((t[i] - g[i]).tz_convert(TPE))[:16], str(t[i].tz_convert(TPE))[:16]) for i in bad.index]

def weather():
    print("=" * 100); print("LEADERBOARD A — Polymarket daily max temperature (PAPER, 100 USDT each, hold to settlement)")
    cfg = json.load(open(os.path.join(ROOT, "config", "wx_v1.json")))
    fz = os.path.join(ROOT, "config", "FREEZE_wx_v1.json")
    print("freeze:", json.load(open(fz))["config_sha256"][:16] if os.path.exists(fz) else "NOT FROZEN", "| forward", cfg["forward_start_utc"], "->", cfg["forward_end_utc"])
    sc = rd("wx_scans.csv")
    if not sc.empty:
        print(f"scans: {len(sc)} (first {tpe(sc.ts_utc).min():%Y-%m-%d %H:%M}, last {tpe(sc.ts_utc).max():%Y-%m-%d %H:%M} Taipei) | trade-enabled scans {int(sc.trade_enabled.sum())}")
        g = gaps(sc.ts_utc, 25); print("missing-data gaps >25min:", g if g else "none")
    eq, tr, cl = rd("wx_equity.csv"), rd("wx_trades.csv"), rd("wx_trade_closes.csv")
    for s in cfg["strategies"]:
        e = eq[eq.strategy == s] if not eq.empty else pd.DataFrame()
        st = curve_stats(pd.Series(e.equity_mark.values, index=tpe(e.ts_utc)), cfg["bankroll"]) if len(e) else {}
        t = tr[tr.strategy == s] if not tr.empty else pd.DataFrame(); c = cl[cl.strategy == s] if not cl.empty else pd.DataFrame()
        line = f"  {s:15s} {fmt(st)}"
        if len(t):
            expo = (e.open_cost / (e.cash + e.open_cost)).mean() if len(e) else np.nan
            line += f"\n  {'':15s} trades {len(t)} (settled {len(c)}, open {len(t) - len(c)}) | avg exposure {expo:.1%}"
            if len(c):
                w = c[c.pnl > 0]; lo = c[c.pnl <= 0]
                line += (f" | win {len(w) / len(c):.1%} | avg win {w.pnl.mean() if len(w) else 0:+.2f} | avg loss {lo.pnl.mean() if len(lo) else 0:+.2f}"
                         f" | settled PnL {c.pnl.sum():+.2f}")
            line += f" | fees {(t.fee_per_share * t.shares).sum():.2f}"
        print(line)
    print("  (equity marked at best bid = liquidation value; NOBET = cash baseline)")
    # Brier at day-start reference (first scan with lead==0)
    res = rd("wx_resolutions.csv")
    if res.empty: print("Brier: no resolved events yet"); return
    files = sorted(glob.glob(os.path.join(ROOT, "data", "wx", "forecasts", "*", "*.parquet")))
    f = pd.concat([pd.read_parquet(x) for x in files]); f = f[f.event_slug.isin(res.event_slug)]
    f = f[f.lead == 0].sort_values("scan_ts_utc"); first = f.groupby("event_slug").scan_ts_utc.min()
    f = f[f.scan_ts_utc == f.event_slug.map(first)].merge(res[["event_slug", "official_winner"]], on="event_slug")
    f["y"] = (f.bucket == f.official_winner).astype(float)
    f["mid"] = (f.yes_bid.fillna(0) + f.yes_ask.fillna(1)) / 2; f["mkt"] = f.mid / f.groupby("event_slug").mid.transform("sum")
    for c in ("p_CAL", "p_RAW", "mkt"):
        print(f"  Brier[{c:5s}] {((f[c] - f.y) ** 2).groupby(f.event_slug).sum().mean():.4f} (per-event multi-bucket, lower=better)  n_events={f.event_slug.nunique()}")
    p = cfg["primary_single_city"]; fp = f[f.city == p]
    if len(fp): print(f"  primary city {p}: Brier CAL {((fp.p_CAL - fp.y) ** 2).groupby(fp.event_slug).sum().mean():.4f} vs market {((fp.mkt - fp.y) ** 2).groupby(fp.event_slug).sum().mean():.4f} n={fp.event_slug.nunique()}")

def crypto(prefix, cfgname, title):
    print("=" * 100); print(title)
    cfg = json.load(open(os.path.join(ROOT, "config", cfgname)))
    fz = os.path.join(ROOT, "config", f"FREEZE_{cfg['version']}.json")
    print("freeze:", json.load(open(fz))["config_sha256"][:16] if os.path.exists(fz) else "NOT FROZEN", "| forward", cfg["forward_start_utc"], "->", cfg["forward_end_utc"])
    eq, fi = rd(f"{prefix}_equity.csv"), rd(f"{prefix}_fills.csv")
    if eq.empty: print("  no runs yet (starts at forward start)"); return
    g = gaps(eq.ts_utc.drop_duplicates(), 75); print("  missing hourly runs:", g if g else "none")
    mult = cfg.get("stress_cost_multiplier", 2.0)
    for s in cfg["strategies"]:
        e = eq[eq.strategy == s]
        if e.empty: continue
        st = curve_stats(pd.Series(e.equity.values, index=tpe(e.ts_utc)), cfg["bankroll"])
        last = e.iloc[-1]; f = fi[(fi.strategy == s) & (fi.side != "NONE")] if not fi.empty else pd.DataFrame()
        stress = last.equity - (mult - 1) * (last.fees_cum + last.slip_cum)
        print(f"  {s:20s} {fmt(st)}")
        print(f"  {'':20s} fills {len(f)} | fees {last.fees_cum:.2f} | slippage {last.slip_cum:.2f} | funding {last.funding_cum:+.2f} | "
              f"gross {last.gross_exposure / max(last.equity, 1e-9):.2f}x net {last.net_exposure / max(last.equity, 1e-9):+.2f}x | stress-cost equity {stress:.2f}")
    ev = rd(f"{prefix}_events.csv")
    if not ev.empty:
        print("  risk events:"); print(ev.groupby(["strategy", "event"]).size().to_string())
    ab = fi[fi.reason.astype(str).str.startswith("pretrade_abort")] if not fi.empty else pd.DataFrame()
    if len(ab): print(f"  pre-trade aborts: {len(ab)}")

if __name__ == "__main__":
    print(f"report generated {dt.datetime.now(TPE):%Y-%m-%d %H:%M} Taipei — PAPER ONLY, no real orders")
    weather()
    crypto("crypto", "crypto_v1.json", "LEADERBOARD B — Binance USDT-M cross-sectional (PAPER, 1000 USDT each; BTC_HOLD & CASH are benchmarks)")
    crypto("aggr", "crypto_aggr_v1.json", "AGGRESSIVE SLEEVE — separate leaderboard, leveraged/small-cap (PAPER, 1000 USDT each; liquidation = terminal)")
