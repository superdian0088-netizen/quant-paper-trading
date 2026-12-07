"""AGGRESSIVE SLEEVE: leveraged / small-cap trend, PAPER ONLY, separate ledgers (ledgers/aggr_*).
Adds: intra-hour liquidation model (cross margin per strategy, worst-case 1h high/low of every held leg),
per-leg stop-loss for TOPMOVERS, terminal BLOWN state.
"""
import sys, os, json, math, time, traceback, datetime as dt
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
from common import get, ROOT, iso, utcnow, sha256_file, log
import crypto_paper as base
from execution import PaperAdapter, plan_basket, pretrade_check, execute, OrderJournal

CFG = json.load(open(os.path.join(ROOT, "config", "crypto_aggr_v1.json")))
FREEZE = os.path.join(ROOT, "config", "FREEZE_crypto_aggr_v1.json")
LED = os.path.join(ROOT, "ledgers"); STATE_P = os.path.join(LED, "aggr_state.json"); NAME = "aggr"
JOURNAL = OrderJournal(os.path.join(LED, "aggr_orders.jsonl"))
F = base.F
EV_COLS = ["ts_utc", "strategy", "event", "symbol", "detail", "equity_before", "equity_after"]

def frozen_ok():
    if not os.path.exists(FREEZE): return False, "no freeze record"
    fz = json.load(open(FREEZE))
    for rel, h in fz["files"].items():
        if sha256_file(os.path.join(ROOT, rel)) != h: return False, f"hash mismatch {rel}"
    return True, fz["config_sha256"]

def due(sc, S, now):
    last = S.get("last_rebalance")
    if last is None: return True
    last = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
    if sc["schedule"] == "daily_00":
        return last < now.replace(hour=0, minute=0, second=0, microsecond=0) <= now
    if sc["schedule"] == "weekly_mon_01":
        b = (now - dt.timedelta(days=now.weekday())).replace(hour=1, minute=0, second=0, microsecond=0)
        if b > now: b -= dt.timedelta(days=7)
        return last < b <= now
    return False

def ranked_universe(info, now):
    base.CFG = dict(base.CFG, exclude_bases=CFG["exclude_bases"], min_listing_days=CFG["min_listing_days"])
    full = base.universe(info, 10_000, now)
    return full

def qvol30(sym, now):
    k = get(F + "/fapi/v1/klines", {"symbol": sym, "interval": "1d", "limit": 31}).json()
    k = [x for x in k if x[6] < now.timestamp() * 1000]
    return sum(float(x[7]) for x in k[-30:])

def targets(name, sc, info, now):
    if sc["signal"] == "sma50_trend":
        out = []
        for s in sc["symbols"]:
            c = base.closes_daily(s, 51, now)
            w = sc["gross"] / len(sc["symbols"]) * (1 if c[-1] > c[-50:].mean() else -1)
            out.append((s, 0, float(c[-1] / c[-50:].mean() - 1), w))
        return out
    uni = ranked_universe(info, now)
    if sc["signal"] == "ret21":
        sc_ = []
        for s in uni[:sc["universe_n"]]:
            c = base.closes_daily(s, 22, now); sc_.append((s, c[-1] / c[-22] - 1))
        sc_.sort(key=lambda x: -x[1]); n = len(sc_)
        return [(s, i + 1, v, (sc["gross"] / 2 / sc["n_long"]) if i < sc["n_long"] else (-sc["gross"] / 2 / sc["n_short"] if i >= n - sc["n_short"] else 0.0))
                for i, (s, v) in enumerate(sc_)]
    if sc["signal"] == "topmovers_7d":
        from concurrent.futures import ThreadPoolExecutor
        cand = [s for s in uni[sc["rank_skip"]:] if base.QV.get(s, 0) >= sc["min_qvol_30d"]]
        def r7(s):
            c = base.closes_daily(s, 8, now)
            return (s, c[-1] / c[-8] - 1) if len(c) >= 8 else None
        with ThreadPoolExecutor(8) as ex: sc_ = [x for x in ex.map(r7, cand) if x]
        sc_.sort(key=lambda x: -x[1])
        return [(s, i + 1, v, sc["gross"] / sc["n_long"] if i < sc["n_long"] else 0.0) for i, (s, v) in enumerate(sc_)]

def hour_extremes(sym, since_ms, now):
    k = get(F + "/fapi/v1/klines", {"symbol": sym, "interval": "1h", "startTime": since_ms, "limit": 200}).json()
    k = [x for x in k if x[6] < now.timestamp() * 1000 + 1]
    if not k: return None
    return min(float(x[3]) for x in k), max(float(x[2]) for x in k), k

def risk_events(name, sc, S, now, bt, pidx, evs):
    """Intra-period checks since last check using 1h klines: per-leg stops, then cross-margin liquidation (worst case)."""
    since = S.get("risk_checked_ms") or int((now - dt.timedelta(hours=1)).timestamp() * 1000)
    S["risk_checked_ms"] = int(now.timestamp() * 1000)
    if not S["pos"]: return
    ext = {s: hour_extremes(s, since, now) for s in list(S["pos"])}
    # 1) stops (TOPMOVERS longs)
    if sc.get("stop_loss"):
        for s, p in list(S["pos"].items()):
            e = ext.get(s)
            if not e or p["qty"] <= 0: continue
            stop = p["entry"] * (1 - sc["stop_loss"])
            if e[0] <= stop:
                px = stop * (1 - CFG["stop_fill_slippage"]); eb = equity(S, pidx)
                S["cash"] += p["qty"] * (px - p["entry"]) - p["qty"] * px * CFG["taker_fee"]
                S["fees_cum"] = S.get("fees_cum", 0) + p["qty"] * px * CFG["taker_fee"]
                S["pos"].pop(s)
                evs.append(dict(ts_utc=iso(now), strategy=name, event="STOP", symbol=s, detail=f"entry={p['entry']:.6g} stop_fill={px:.6g}", equity_before=eb, equity_after=equity(S, pidx)))
    # 2) liquidation: worst-case adverse extreme of all legs simultaneously
    worst = S["cash"]; mm = 0.0
    for s, p in S["pos"].items():
        e = ext.get(s); lo, hi = (e[0], e[1]) if e else (pidx.get(s, p["entry"]),) * 2
        adv = lo if p["qty"] > 0 else hi
        worst += p["qty"] * (adv - p["entry"])
        mm += abs(p["qty"]) * adv * (CFG["maint_margin_major"] if s in CFG["majors"] else CFG["maint_margin_other"])
    if worst <= mm:
        gross = sum(abs(p["qty"]) * pidx.get(s, p["entry"]) for s, p in S["pos"].items())
        eb = equity(S, pidx)
        S["cash"] = max(0.0, worst - CFG["liquidation_fee"] * gross); S["pos"] = {}; S["blown"] = iso(now)
        evs.append(dict(ts_utc=iso(now), strategy=name, event="LIQUIDATED_BLOWN", symbol="*", detail=f"worst_equity={worst:.2f} maint={mm:.2f}", equity_before=eb, equity_after=S["cash"]))
        log(NAME, f"{name} LIQUIDATED: worst equity {worst:.2f} <= maintenance {mm:.2f}; terminal")

def equity(S, pidx):
    return S["cash"] + sum(p["qty"] * (pidx.get(s, p["entry"]) - p["entry"]) for s, p in S["pos"].items())

def run_once():
    now = utcnow(); ok, chash = frozen_ok()
    if not ok: log(NAME, f"FREEZE CHECK FAILED ({chash}); not trading"); return
    if now < dt.datetime.fromisoformat(CFG["forward_start_utc"].replace("Z", "+00:00")): log(NAME, "before forward start; idle"); return
    state = json.load(open(STATE_P)) if os.path.exists(STATE_P) else {k: {"cash": CFG["bankroll"], "pos": {}} for k in CFG["strategies"]}
    bt = {x["symbol"]: (float(x["bidPrice"]), float(x["askPrice"])) for x in get(F + "/fapi/v1/ticker/bookTicker").json() if float(x["bidPrice"]) > 0}
    pidx = {x["symbol"]: float(x["markPrice"]) for x in get(F + "/fapi/v1/premiumIndex").json()}
    info = imap = None; fills, sigs, funds, eqs, evs = [], [], [], [], []
    for name, sc in CFG["strategies"].items():
        S = state[name]
        if not S.get("blown"):
            funds += base.apply_funding(name, S, now, pidx)
            risk_events(name, sc, S, now, bt, pidx, evs)
        if not S.get("blown") and due(sc, S, now):
            if imap is None: info = base.exchange_info(); imap = {s["symbol"]: s for s in info}
            rid = f"{name}-{now.strftime('%Y%m%dT%H')}"
            t = targets(name, sc, info, now)
            for s, rk, v, w in t:
                if w: sigs.append(dict(ts_utc=iso(now), strategy=name, rebalance_id=rid, symbol=s, rank=rk, score=v, target_weight=w))
            eq = equity(S, pidx)
            slip = CFG["extra_slippage"] if sc["signal"] == "sma50_trend" else CFG["smallcap_extra_slippage"] if sc["signal"] == "topmovers_7d" else CFG["extra_slippage"]
            ad = PaperAdapter(dict(CFG, extra_slippage=slip), bt, {s: base.lot(imap, s) for s in set(bt) & set(imap)})
            legs = plan_basket(name, rid, {s: w for s, _, _, w in t if w}, {s: p["qty"] for s, p in S["pos"].items()}, eq, ad)
            okb, why = pretrade_check(legs, eq, eq, CFG)
            if not okb:
                evs.append(dict(ts_utc=iso(now), strategy=name, event="PRETRADE_ABORT", symbol="*", detail=";".join(why)[:300], equity_before=eq, equity_after=eq))
            else:
                res = execute(name, legs, ad, JOURNAL, NAME); base.apply_fills(S, res)
                for r in res:
                    if "leg" in r:
                        fills.append(dict(fill_id=r["client_id"], strategy=name, config_sha256=chash, ts_utc=iso(now), rebalance_id=rid, symbol=r["symbol"], side=r["side"],
                                          qty=r["qty"], ref_bid=bt[r["symbol"]][0], ref_ask=bt[r["symbol"]][1], fill_price=r["avg_price"], notional=r["qty"] * r["avg_price"],
                                          fee=r["fee"], slippage_cost=abs(r["avg_price"] - r["mid"]) * r["qty"], target_weight=r["leg"]["target_w"], reason="rebalance"))
                S["last_rebalance"] = iso(now); S["risk_checked_ms"] = int(now.timestamp() * 1000)
                log(NAME, f"{name} rebalanced: " + ", ".join(f"{s}:{w:+.2f}" for s, _, _, w in t if w))
        up = sum(p["qty"] * (pidx.get(s, p["entry"]) - p["entry"]) for s, p in S["pos"].items())
        eqs.append(dict(ts_utc=iso(now), strategy=name, cash=S["cash"], upnl=up, equity=S["cash"] + up,
                        gross_exposure=sum(abs(p["qty"]) * pidx.get(s, p["entry"]) for s, p in S["pos"].items()),
                        net_exposure=sum(p["qty"] * pidx.get(s, p["entry"]) for s, p in S["pos"].items()), n_pos=len(S["pos"]),
                        funding_cum=S.get("funding_cum", 0), fees_cum=S.get("fees_cum", 0), slip_cum=S.get("slip_cum", 0)))
    base.append_csv(os.path.join(LED, "aggr_fills.csv"), fills, base.FILL_COLS)
    base.append_csv(os.path.join(LED, "aggr_signals.csv"), sigs, ["ts_utc", "strategy", "rebalance_id", "symbol", "rank", "score", "target_weight"])
    base.append_csv(os.path.join(LED, "aggr_funding.csv"), funds, base.FUND_COLS)
    base.append_csv(os.path.join(LED, "aggr_equity.csv"), eqs, base.EQ_COLS)
    base.append_csv(os.path.join(LED, "aggr_events.csv"), evs, EV_COLS)
    json.dump(state, open(STATE_P + ".tmp", "w")); os.replace(STATE_P + ".tmp", STATE_P)
    log(NAME, "run ok " + " ".join(f"{e['strategy']}={e['equity']:.2f}" for e in eqs))

def main():
    once = "--once" in sys.argv
    while True:
        try: run_once()
        except Exception: log(NAME, "error " + traceback.format_exc().replace("\n", " | "))
        open(os.path.join(ROOT, "logs", "aggr_heartbeat"), "w").write(iso(utcnow()))
        if once: break
        time.sleep(3600 - (time.time() % 3600) + 150)   # hh:02:30 UTC

if __name__ == "__main__":
    main()
