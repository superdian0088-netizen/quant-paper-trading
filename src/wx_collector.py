"""Leaderboard A: Polymarket daily-max-temperature PAPER trading collector.
Every scan (default 10 min): discover events -> CLOB books (YES+NO) -> METAR obs -> model probs ->
paper decisions per frozen strategy -> settle resolved events -> write snapshot/forecast/equity.
PAPER ONLY. No keys, no orders. Refuses to trade if code/config hash differs from the freeze record.
"""
import sys, os, json, math, time, uuid, csv, traceback, datetime as dt
from zoneinfo import ZoneInfo
import pandas as pd, numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from common import get, ROOT, iso, utcnow, sha256_file, log, metar_temp_c, parse_bucket, settle_value, poly_fee_per_share
from wx_model import bucket_probs, params_for

CFG_PATH = os.path.join(ROOT, "config", "wx_v1.json")
FREEZE_PATH = os.path.join(ROOT, "config", "FREEZE_wx_v1.json")
CFG = json.load(open(CFG_PATH))
STN = {x["city"]: x for x in json.load(open(os.path.join(ROOT, "config", "stations.json")))}
ICAO2CITY = {v["icao"]: k for k, v in STN.items()}
PAR = json.load(open(os.path.join(ROOT, CFG["calibration_params"])))["stations"]
LED = os.path.join(ROOT, "ledgers"); DATA = os.path.join(ROOT, "data", "wx")
STATE_P = os.path.join(LED, "wx_state.json")
CACHE = {"fc_t": None, "fc": {}, "ens_t": None, "ens": {}}
NAME = "wx"

def frozen_ok():
    if not os.path.exists(FREEZE_PATH): return False, "no freeze record"
    fz = json.load(open(FREEZE_PATH))
    for rel, h in fz["files"].items():
        if sha256_file(os.path.join(ROOT, rel)) != h:
            return False, f"hash mismatch {rel}"
    return True, fz["config_sha256"]

def append_csv(path, rows, cols):
    if not rows: return
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if new: w.writeheader()
        for r in rows: w.writerow(r)

TRADE_COLS = ["trade_id", "strategy", "config_sha256", "decision_ts_utc", "book_ts_utc", "event_slug", "city", "station", "local_date",
              "lead_days", "bucket", "side", "token_id", "model_p", "mid", "best_ask", "vwap", "fee_per_share", "cost_per_share", "edge",
              "kelly_f", "target_stake", "shares", "cost_usd", "unfilled_usd", "cash_after", "rule"]
CLOSE_COLS = ["trade_id", "strategy", "settle_ts_utc", "event_slug", "bucket", "side", "official_winner", "metar_value", "metar_winner",
              "won", "shares", "cost_usd", "payout", "pnl", "cash_after"]
SKIP_COLS = ["ts_utc", "strategy", "event_slug", "bucket", "side", "model_p", "best_ask", "edge", "reason"]
EQ_COLS = ["ts_utc", "strategy", "cash", "open_cost", "open_mark_bid", "equity_mark", "n_open"]

# ---------------- data fetchers ----------------
def discover():
    out, off = [], 0
    while True:
        r = get("https://gamma-api.polymarket.com/events", {"tag_slug": "weather", "closed": "false", "limit": 100, "offset": off}).json()
        out += r
        if len(r) < 100: break
        off += 100
    evs = []
    for e in out:
        s = e["slug"]
        if not s.startswith("highest-temperature-in-"): continue
        city = s.split("-on-")[0][len("highest-temperature-in-"):]
        if city not in STN: continue
        try:
            d = dt.datetime.strptime(s.split("-on-")[1], "%B-%d-%Y").date()
        except Exception:
            continue
        mk = []
        for m in e["markets"]:
            if "clobTokenIds" not in m: continue
            b = parse_bucket(m["groupItemTitle"])
            if not b: continue
            t = json.loads(m["clobTokenIds"])
            mk.append(dict(title=m["groupItemTitle"], lo=b[0], hi=b[1], unit=b[2], yes=t[0], no=t[1], closed=bool(m.get("closed")),
                           min_size=float(m.get("orderMinSize") or 5), fee_rate=float((m.get("feeSchedule") or {}).get("rate", CFG["fee_rate"]))))
        mk.sort(key=lambda x: x["lo"])
        evs.append(dict(slug=s, city=city, date=d, markets=mk))
    return evs

def books(tokens):
    res = {}
    for i in range(0, len(tokens), 400):
        r = get("https://clob.polymarket.com/books", method="POST", jsonbody=[{"token_id": t} for t in tokens[i:i+400]]).json()
        for b in r:
            bids = sorted(((float(x["price"]), float(x["size"])) for x in b.get("bids", [])), reverse=True)
            asks = sorted((float(x["price"]), float(x["size"])) for x in b.get("asks", []))
            res[b["asset_id"]] = dict(bids=bids, asks=asks, ts=int(b.get("timestamp") or 0), hash=b.get("hash"))
    return res

def fetch_fc(now):
    if CACHE["fc_t"] and (now - CACHE["fc_t"]).total_seconds() < CFG["forecast_refresh_min"] * 60: return
    st = list(STN.values()); fc = {}
    for i in range(0, len(st), 8):
        g = st[i:i+8]
        r = get("https://api.open-meteo.com/v1/forecast", {"latitude": ",".join(str(x["lat"]) for x in g), "longitude": ",".join(str(x["lon"]) for x in g),
                "hourly": "temperature_2m", "past_days": 1, "forecast_days": 4, "timezone": "GMT"}).json()
        r = r if isinstance(r, list) else [r]
        for x, d in zip(g, r):
            fc[x["city"]] = (pd.to_datetime(d["hourly"]["time"], utc=True), np.array(d["hourly"]["temperature_2m"], dtype=float))
    CACHE["fc"], CACHE["fc_t"] = fc, now
    log(NAME, f"forecast refreshed {len(fc)} stations")

def fetch_ens(now):
    if CACHE["ens_t"] and (now - CACHE["ens_t"]).total_seconds() < CFG["ensemble_refresh_min"] * 60: return
    st = list(STN.values()); ens = {}
    for i in range(0, len(st), 4):
        g = st[i:i+4]
        try:
            r = get("https://ensemble-api.open-meteo.com/v1/ensemble", {"latitude": ",".join(str(x["lat"]) for x in g), "longitude": ",".join(str(x["lon"]) for x in g),
                    "hourly": "temperature_2m", "models": CFG["ensemble_models"], "past_days": 1, "forecast_days": 4, "timezone": "GMT"}).json()
        except Exception as e:
            log(NAME, f"ensemble fetch failed {e}"); continue
        r = r if isinstance(r, list) else [r]
        for x, d in zip(g, r):
            h = d["hourly"]; t = pd.to_datetime(h["time"], utc=True)
            mem = np.array([np.array(v, dtype=float) for k, v in h.items() if k.startswith("temperature_2m_member") or (k.startswith("temperature_2m_") and k.endswith("_ensemble") and "member" not in k)])
            ens[x["city"]] = (t, mem)
        time.sleep(1)
    if ens:
        CACHE["ens"], CACHE["ens_t"] = ens, now
        log(NAME, f"ensemble refreshed {len(ens)} stations")

def fetch_metar():
    # NOTE: the API caps a response at 400 lines -> query 3 stations at a time and warn if a cap is hit
    icaos = [v["icao"] for v in STN.values()]; lines = []
    for i in range(0, len(icaos), 3):
        t = get("https://aviationweather.gov/api/data/metar", {"ids": ",".join(icaos[i:i+3]), "format": "raw", "hours": 30}).text.splitlines()
        if len(t) >= 400: log(NAME, f"WARNING metar response capped for {icaos[i:i+3]}")
        lines += t
    now = utcnow(); obs = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("SPECI"): continue
        p = line.split()
        if p[0] in ("METAR",): p = p[1:]
        if len(p) < 2 or p[0] not in ICAO2CITY: continue
        tm = p[1]
        if not (len(tm) == 7 and tm.endswith("Z")): continue
        day, hh, mm = int(tm[:2]), int(tm[2:4]), int(tm[4:6])
        cand = now.replace(day=1, hour=hh, minute=mm, second=0, microsecond=0)
        try:
            t = cand.replace(day=day)
            if t > now + dt.timedelta(hours=2):
                prev = (now.replace(day=1) - dt.timedelta(days=1)); t = prev.replace(day=day, hour=hh, minute=mm, second=0, microsecond=0)
        except ValueError:
            continue
        v = metar_temp_c(" " + " ".join(p) + " ")
        if v is None: continue
        obs.setdefault(ICAO2CITY[p[0]], []).append((t, v))
    return obs

# ---------------- model ----------------
def model_event(ev, now, obs):
    st = STN[ev["city"]]; tz = ZoneInfo(st["tz"])
    local_now = now.astimezone(tz); lead = (ev["date"] - local_now.date()).days
    out = {"lead": lead, "local_now": local_now}
    if ev["city"] not in CACHE["fc"]: return None
    t, v = CACHE["fc"][ev["city"]]
    ld = t.tz_convert(tz).date
    day = np.array([x == ev["date"] for x in ld])
    if day.sum() < 20: return None
    best_max = float(np.nanmax(v[day]))
    rem = day & (t >= pd.Timestamp(now).floor("h"))
    rem_max = float(np.nanmax(v[rem])) if rem.any() else None
    ens_sd = None
    if ev["city"] in CACHE["ens"]:
        te, mem = CACHE["ens"][ev["city"]]
        dmask = np.array([x == ev["date"] for x in te.tz_convert(tz).date])
        if dmask.sum() >= 20 and mem.size:
            mx = np.nanmax(mem[:, dmask], axis=1); mx = mx[np.isfinite(mx)]
            if len(mx) >= 10: ens_sd = float(np.std(mx))
    obs_max = None
    if lead == 0:
        o = [val for (ts, val) in obs.get(ev["city"], []) if ts.astimezone(tz).date() == ev["date"]]
        obs_max = max(o) if o else None
    out.update(best_max=best_max, rem_max=rem_max, ens_sd=ens_sd, obs_max=obs_max)
    bk = [(m["lo"], m["hi"], m["unit"]) for m in ev["markets"]]
    for var in ("CAL", "RAW"):
        if lead == 0:
            mu, sg = params_for(var, PAR[ev["city"]], 1, best_max, ens_sd, rem_max=rem_max if rem_max is not None else None)
            if rem_max is None: mu = None
            out[var] = bucket_probs(bk, mu, sg or 1.0, obs_max=obs_max)
        else:
            mu, sg = params_for(var, PAR[ev["city"]], max(lead, 1), best_max, ens_sd)
            out[var] = bucket_probs(bk, mu, sg)
        out[var + "_mu"], out[var + "_sd"] = mu, sg
    return out

# ---------------- paper engine ----------------
def load_state():
    if os.path.exists(STATE_P): return json.load(open(STATE_P))
    return {s: {"cash": CFG["bankroll"], "open": {}, "events_traded": []} for s in CFG["strategies"]}

def walk_asks(asks, usd):
    """Fill up to usd notional walking asks. returns shares, cost (ex-fee), vwap"""
    sh = cost = 0.0
    for p, s in asks:
        take = min(s, (usd - cost) / p)
        if take <= 0: break
        sh += take; cost += take * p
        if cost >= usd - 1e-9: break
    return sh, cost, (cost / sh if sh else None)

def decide(state, evs, mod, bk, now, chash):
    trades, skips = [], []
    for sname, sc in CFG["strategies"].items():
        S = state[sname]
        if sc["type"] == "none": continue
        open_cost = sum(p["cost_usd"] for p in S["open"].values())
        equity = S["cash"] + open_cost
        for ev in evs:
            m = mod.get(ev["slug"])
            if not m or m["lead"] not in sc["leads"]: continue
            if ev["slug"] in S["events_traded"]: continue
            if m["local_now"].hour + m["local_now"].minute / 60 > sc.get("latest_local_hour", 24) and m["lead"] == 0: continue
            cands = []
            if sc["type"] == "edge":
                ps = m[sc["model"]]
                for mk, p in zip(ev["markets"], ps):
                    if mk["closed"]: continue
                    for side, tok, pp in (("YES", mk["yes"], p), ("NO", mk["no"], 1 - p)):
                        b = bk.get(tok)
                        if not b or not b["asks"]: continue
                        a = b["asks"][0][0]
                        if not (sc["min_price"] <= a <= sc["max_price"]): continue
                        c = a + poly_fee_per_share(a, mk["fee_rate"])
                        if pp - c >= sc["edge_min"]:
                            cands.append((pp - c, mk, side, tok, pp, b))
            elif sc["type"] == "favorite":
                lh = m["local_now"].hour
                if not (m["lead"] == 1 and lh >= sc["decision_local_hour"]): continue
                mids = []
                for mk in ev["markets"]:
                    b = bk.get(mk["yes"])
                    if mk["closed"] or not b or not b["asks"] or not b["bids"]: continue
                    mids.append(((b["asks"][0][0] + b["bids"][0][0]) / 2, mk, b))
                if not mids: continue
                mid, mk, b = max(mids, key=lambda x: x[0])
                a = b["asks"][0][0]
                S["events_traded"].append(ev["slug"])  # one decision per event, even if skipped
                if not (sc["min_price"] <= a <= sc["max_price"]):
                    skips.append(dict(ts_utc=iso(now), strategy=sname, event_slug=ev["slug"], bucket=mk["title"], side="YES", best_ask=a, reason="fav_price_out_of_band"))
                    continue
                cands.append((None, mk, "YES", mk["yes"], None, b))
            if not cands: continue
            cands.sort(key=lambda x: -(x[0] or 0))
            edge, mk, side, tok, pp, b = cands[0]
            a = b["asks"][0][0]
            if sc["type"] == "edge":
                c = a + poly_fee_per_share(a, mk["fee_rate"]); kf = (pp - c) / (1 - c)
                target = min(sc["kelly_mult"] * kf * equity, sc["max_frac"] * equity)
            else:
                kf = None; target = sc["stake_frac"] * equity
            if open_cost + target > sc["max_open_frac"] * equity:
                skips.append(dict(ts_utc=iso(now), strategy=sname, event_slug=ev["slug"], bucket=mk["title"], side=side, model_p=pp, best_ask=a, edge=edge, reason="open_exposure_cap")); continue
            sh, cost, vwap = walk_asks(b["asks"], target)
            # re-check edge at VWAP
            if sc["type"] == "edge" and vwap is not None and pp - (vwap + poly_fee_per_share(vwap, mk["fee_rate"])) < sc["edge_min"]:
                # shrink to levels that keep edge
                lv = [(p_, s_) for p_, s_ in b["asks"] if pp - (p_ + poly_fee_per_share(p_, mk["fee_rate"])) >= sc["edge_min"]]
                sh, cost, vwap = walk_asks(lv, target)
            if sh < mk["min_size"] or cost < 1.0:
                skips.append(dict(ts_utc=iso(now), strategy=sname, event_slug=ev["slug"], bucket=mk["title"], side=side, model_p=pp, best_ask=a, edge=edge, reason="below_min_size_or_depth")); continue
            fee = sh * poly_fee_per_share(vwap, mk["fee_rate"]); tot = cost + fee
            if tot > S["cash"]:
                skips.append(dict(ts_utc=iso(now), strategy=sname, event_slug=ev["slug"], bucket=mk["title"], side=side, reason="insufficient_cash")); continue
            S["cash"] -= tot; open_cost += tot
            if ev["slug"] not in S["events_traded"]: S["events_traded"].append(ev["slug"])
            tid = f"{sname}-{now.strftime('%Y%m%dT%H%M')}-{uuid.uuid4().hex[:6]}"
            row = dict(trade_id=tid, strategy=sname, config_sha256=chash, decision_ts_utc=iso(now), book_ts_utc=iso(dt.datetime.fromtimestamp(b["ts"] / 1000, dt.timezone.utc)) if b["ts"] else "",
                       event_slug=ev["slug"], city=ev["city"], station=STN[ev["city"]]["icao"], local_date=ev["date"].isoformat(), lead_days=m["lead"],
                       bucket=mk["title"], side=side, token_id=tok, model_p=pp, mid=None, best_ask=a, vwap=vwap, fee_per_share=poly_fee_per_share(vwap, mk["fee_rate"]),
                       cost_per_share=tot / sh, edge=(pp - tot / sh) if pp is not None else None, kelly_f=kf, target_stake=target, shares=sh, cost_usd=tot,
                       unfilled_usd=max(0.0, target - cost), cash_after=S["cash"], rule=sc["type"])
            S["open"][tid] = dict(row)
            trades.append(row)
    return trades, skips

def settle(state, now):
    closes = []
    slugs = sorted({p["event_slug"] for S in state.values() for p in S["open"].values()})
    for slug in slugs:
        try:
            e = get("https://gamma-api.polymarket.com/events", {"slug": slug}).json()
        except Exception:
            continue
        if not e: continue
        e = e[0]; winner = None; all_closed = True
        for m in e["markets"]:
            if not m.get("closed"): all_closed = False; continue
            op = json.loads(m.get("outcomePrices") or "[]")
            if op and float(op[0]) == 1.0: winner = m["groupItemTitle"]
        if not all_closed or winner is None: continue
        for sname, S in state.items():
            for tid in [k for k, p in S["open"].items() if p["event_slug"] == slug]:
                p = S["open"].pop(tid)
                won = (p["bucket"] == winner) if p["side"] == "YES" else (p["bucket"] != winner)
                payout = p["shares"] * (1.0 if won else 0.0); S["cash"] += payout
                closes.append(dict(trade_id=tid, strategy=sname, settle_ts_utc=iso(now), event_slug=slug, bucket=p["bucket"], side=p["side"],
                                   official_winner=winner, won=int(won), shares=p["shares"], cost_usd=p["cost_usd"], payout=payout,
                                   pnl=payout - p["cost_usd"], cash_after=S["cash"]))
    return closes

def resolutions(now):
    """Record official resolution for every tracked event (for Brier), once."""
    path = os.path.join(LED, "wx_resolutions.csv"); tp = os.path.join(LED, "wx_tracked.json")
    if not os.path.exists(tp): return
    tracked = json.load(open(tp))
    done = set(pd.read_csv(path).event_slug) if os.path.exists(path) else set()
    rows = []
    for slug, ld in tracked.items():
        if slug in done or dt.date.fromisoformat(ld) >= (now - dt.timedelta(hours=12)).date(): continue
        try:
            e = get("https://gamma-api.polymarket.com/events", {"slug": slug}).json()[0]
        except Exception:
            continue
        if not all(m.get("closed") for m in e["markets"]): continue
        w = [m["groupItemTitle"] for m in e["markets"] if float(json.loads(m.get("outcomePrices") or "[0]")[0]) == 1.0]
        if len(w) != 1: continue
        rows.append(dict(event_slug=slug, local_date=ld, official_winner=w[0], recorded_ts_utc=iso(now)))
    append_csv(path, rows, ["event_slug", "local_date", "official_winner", "recorded_ts_utc"])

def track(evs):
    tp = os.path.join(LED, "wx_tracked.json")
    t = json.load(open(tp)) if os.path.exists(tp) else {}
    for e in evs: t.setdefault(e["slug"], e["date"].isoformat())
    json.dump(t, open(tp + ".tmp", "w")); os.replace(tp + ".tmp", tp)

def scan(chash, trade_enabled):
    now = utcnow()
    evs = discover()
    toks = [t for e in evs for m in e["markets"] if not m["closed"] for t in (m["yes"], m["no"])]
    bk = books(toks)
    try: fetch_fc(now)
    except Exception as ex: log(NAME, f"forecast fetch failed {ex}")
    try: fetch_ens(now)
    except Exception as ex: log(NAME, f"ensemble fetch failed {ex}")
    try: obs = fetch_metar()
    except Exception as ex: obs = {}; log(NAME, f"metar fetch failed {ex}")
    mod = {}
    for e in evs:
        try: mod[e["slug"]] = model_event(e, now, obs)
        except Exception as ex: log(NAME, f"model fail {e['slug']} {ex}")
    # snapshot rows
    snap, frows = [], []
    for e in evs:
        m = mod.get(e["slug"])
        for i, mk in enumerate(e["markets"]):
            for side, tok in (("YES", mk["yes"]), ("NO", mk["no"])):
                b = bk.get(tok)
                snap.append(dict(scan_ts_utc=iso(now), event_slug=e["slug"], city=e["city"], local_date=e["date"].isoformat(), bucket=mk["title"], side=side,
                                 token_id=tok, closed=mk["closed"], book_ts_ms=b["ts"] if b else None, book_hash=b["hash"] if b else None,
                                 best_bid=b["bids"][0][0] if b and b["bids"] else None, bid_sz=b["bids"][0][1] if b and b["bids"] else None,
                                 best_ask=b["asks"][0][0] if b and b["asks"] else None, ask_sz=b["asks"][0][1] if b and b["asks"] else None,
                                 bids_top10=json.dumps(b["bids"][:10]) if b else None, asks_top10=json.dumps(b["asks"][:10]) if b else None))
            yb = bk.get(mk["yes"])
            frows.append(dict(scan_ts_utc=iso(now), event_slug=e["slug"], city=e["city"], local_date=e["date"].isoformat(), bucket=mk["title"],
                              lead=m["lead"] if m else None, p_CAL=m["CAL"][i] if m else None, p_RAW=m["RAW"][i] if m else None,
                              mu_CAL=m.get("CAL_mu") if m else None, sd_CAL=m.get("CAL_sd") if m else None, ens_sd=m.get("ens_sd") if m else None,
                              obs_max=m.get("obs_max") if m else None, best_max=m.get("best_max") if m else None,
                              yes_bid=yb["bids"][0][0] if yb and yb["bids"] else None, yes_ask=yb["asks"][0][0] if yb and yb["asks"] else None))
    day = now.strftime("%Y-%m-%d"); stamp = now.strftime("%Y%m%dT%H%M%S")
    for sub, rows in (("snapshots", snap), ("forecasts", frows)):
        d = os.path.join(DATA, sub, f"date={day}"); os.makedirs(d, exist_ok=True)
        pd.DataFrame(rows).to_parquet(os.path.join(d, f"{stamp}.parquet"), index=False)
    state = load_state()
    trades, skips, closes = [], [], []
    if trade_enabled:
        closes = settle(state, now)
        trades, skips = decide(state, evs, {k: v for k, v in mod.items() if v}, bk, now, chash)
        eq = []
        for sname, S in state.items():
            oc = sum(p["cost_usd"] for p in S["open"].values())
            mark = 0.0
            for p in S["open"].values():
                b = bk.get(p["token_id"]); mark += p["shares"] * (b["bids"][0][0] if b and b["bids"] else 0.0)
            eq.append(dict(ts_utc=iso(now), strategy=sname, cash=S["cash"], open_cost=oc, open_mark_bid=mark, equity_mark=S["cash"] + mark, n_open=len(S["open"])))
        append_csv(os.path.join(LED, "wx_trades.csv"), trades, TRADE_COLS)
        append_csv(os.path.join(LED, "wx_trade_closes.csv"), closes, CLOSE_COLS)
        append_csv(os.path.join(LED, "wx_skips.csv"), skips, SKIP_COLS)
        append_csv(os.path.join(LED, "wx_equity.csv"), eq, EQ_COLS)
        json.dump(state, open(STATE_P + ".tmp", "w"), default=str); os.replace(STATE_P + ".tmp", STATE_P)
    track(evs)
    try: resolutions(now)
    except Exception as ex: log(NAME, f"resolutions failed {ex}")
    append_csv(os.path.join(LED, "wx_scans.csv"), [dict(ts_utc=iso(now), events=len(evs), tokens=len(toks), books=len(bk), metar_stations=len(obs),
               modeled=sum(1 for v in mod.values() if v), trades=len(trades), closes=len(closes), skips=len(skips), trade_enabled=int(trade_enabled))],
               ["ts_utc", "events", "tokens", "books", "metar_stations", "modeled", "trades", "closes", "skips", "trade_enabled"])
    log(NAME, f"scan ok events={len(evs)} tokens={len(toks)} books={len(bk)} metar={len(obs)} modeled={sum(1 for v in mod.values() if v)} trades={len(trades)} closes={len(closes)} trade_enabled={trade_enabled}")

def main():
    once = "--once" in sys.argv
    while True:
        t0 = time.time()
        ok, chash = frozen_ok()
        start = dt.datetime.fromisoformat(CFG["forward_start_utc"].replace("Z", "+00:00"))
        trade_enabled = ok and utcnow() >= start
        if not ok: log(NAME, f"FREEZE CHECK FAILED ({chash}) -> collecting data only, no paper trades")
        try:
            scan(chash if ok else "UNFROZEN", trade_enabled)
        except Exception:
            log(NAME, "scan error " + traceback.format_exc().replace("\n", " | "))
        open(os.path.join(ROOT, "logs", "wx_heartbeat"), "w").write(iso(utcnow()))
        if once: break
        nxt = CFG["scan_interval_min"] * 60
        time.sleep(max(5, nxt - ((time.time()) % nxt)))  # align to wall-clock grid

if __name__ == "__main__":
    main()
