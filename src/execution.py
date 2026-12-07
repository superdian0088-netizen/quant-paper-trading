"""Execution layer shared by PAPER / DEMO / LIVE modes.

Strategy code produces target weights -> plan_basket() -> pretrade_check() (whole basket, before ANY order)
-> OrderJournal (intent written before send, idempotent client order IDs) -> adapter.place()
-> reconcile() by client order id after restart -> RiskGuard kill switches.

Modes:
  paper : PaperAdapter, fills against the public book + slippage (this run).
  demo  : CcxtAdapter(sandbox=True)  Binance USDM testnet / Bitget demo   (NOT enabled in this run)
  live  : CcxtAdapter(sandbox=False)                                       (NOT enabled in this run)
DEMO/LIVE require: config execution.mode set, env vars with API keys (never stored in files/chat),
and an arm file logs/ARMED_<mode> created by the user. Without all three the adapter refuses.
"""
import os, json, math, hashlib, time, datetime as dt
from common import ROOT, iso, utcnow, log

NAME = "exec"

def client_order_id(strategy, rebalance_id, symbol, leg_seq):
    """Deterministic, idempotent id (<=36 chars, Binance limit). Same inputs -> same id -> exchange rejects duplicates."""
    h = hashlib.sha1(f"{strategy}|{rebalance_id}|{symbol}|{leg_seq}".encode()).hexdigest()[:20]
    return f"ql{strategy[:8]}{h}"[:36]

class OrderJournal:
    """Append-only JSONL. Every order: INTENT -> (SENT) -> FILLED/REJECTED/UNKNOWN. Used for restart safety."""
    def __init__(self, path):
        self.path = path
    def write(self, rec):
        rec = dict(rec, journal_ts=iso(utcnow()))
        with open(self.path, "a") as f:
            f.write(json.dumps(rec) + "\n"); f.flush(); os.fsync(f.fileno())
    def latest(self):
        out = {}
        if os.path.exists(self.path):
            for line in open(self.path):
                r = json.loads(line); out[r["client_id"]] = r
        return out
    def pending(self):
        return [r for r in self.latest().values() if r["status"] in ("INTENT", "SENT", "UNKNOWN")]

# ---------------- adapters ----------------
class PaperAdapter:
    mode = "paper"
    def __init__(self, cfg, book, rules):
        self.cfg, self.book, self.rules = cfg, book, rules   # book: sym->(bid,ask); rules: sym->(step,minQty,minNotional)
        self.filled = {}
    def market_rules(self, sym): return self.rules.get(sym)
    def price(self, sym): return self.book.get(sym)
    def place(self, sym, side, qty, client_id, reduce_only=False):
        if client_id in self.filled: return self.filled[client_id]          # idempotent
        bid, ask = self.book[sym]
        px = (ask if side == "BUY" else bid) * (1 + self.cfg["extra_slippage"] * (1 if side == "BUY" else -1))
        r = {"client_id": client_id, "status": "FILLED", "symbol": sym, "side": side, "qty": qty, "avg_price": px,
             "fee": qty * px * self.cfg["taker_fee"], "mid": (bid + ask) / 2}
        self.filled[client_id] = r; return r
    def fetch_order(self, sym, client_id): return self.filled.get(client_id, {"client_id": client_id, "status": "NOT_FOUND"})

class CcxtAdapter:
    """Skeleton for Binance USDM / Bitget USDT-futures demo or live via ccxt. Not used in this run."""
    def __init__(self, cfg, exchange_id, mode):
        assert mode in ("demo", "live")
        arm = os.path.join(ROOT, "logs", f"ARMED_{mode}")
        key, sec = os.environ.get(f"QL_{exchange_id.upper()}_KEY"), os.environ.get(f"QL_{exchange_id.upper()}_SECRET")
        if not (os.path.exists(arm) and key and sec and cfg.get("execution", {}).get("mode") == mode):
            raise PermissionError(f"{mode} trading not armed (needs config execution.mode, env keys, and {arm}); refusing")
        import ccxt
        klass = {"binance": ccxt.binanceusdm, "bitget": ccxt.bitget}[exchange_id]
        opts = {"apiKey": key, "secret": sec, "enableRateLimit": True, "options": {"defaultType": "swap"}}
        if exchange_id == "bitget": opts["password"] = os.environ.get("QL_BITGET_PASSPHRASE")
        self.x = klass(opts)
        if mode == "demo": self.x.set_sandbox_mode(True)
        self.x.load_markets(); self.mode = mode; self.cfg = cfg
    def market_rules(self, sym):
        m = self.x.market(sym); lim = m["limits"]
        return (m["precision"]["amount"], lim["amount"]["min"] or 0, (lim.get("cost") or {}).get("min") or 0)
    def price(self, sym):
        t = self.x.fetch_ticker(sym); return (t["bid"], t["ask"])
    def balance_usdt(self): return float(self.x.fetch_balance()["USDT"]["free"])
    def positions(self): return {p["symbol"]: float(p["contracts"]) * (1 if p["side"] == "long" else -1) for p in self.x.fetch_positions() if float(p["contracts"] or 0)}
    def place(self, sym, side, qty, client_id, reduce_only=False):
        params = {"newClientOrderId": client_id} if self.x.id.startswith("binance") else {"clientOid": client_id}
        if reduce_only: params["reduceOnly"] = True
        try:
            o = self.x.create_order(sym, "market", side.lower(), qty, None, params)
        except Exception as e:
            # network error: state UNKNOWN -> must reconcile before any retry
            return {"client_id": client_id, "status": "UNKNOWN", "error": repr(e)}
        return {"client_id": client_id, "status": "FILLED" if o.get("status") == "closed" else o.get("status", "SENT").upper(),
                "exchange_id": o.get("id"), "avg_price": o.get("average"), "qty": o.get("filled"), "fee": (o.get("fee") or {}).get("cost")}
    def fetch_order(self, sym, client_id):
        try:
            o = self.x.fetch_order(None, sym, {"origClientOrderId": client_id} if self.x.id.startswith("binance") else {"clientOid": client_id})
            return {"client_id": client_id, "status": "FILLED" if o["status"] == "closed" else o["status"].upper(), "avg_price": o.get("average"), "qty": o.get("filled")}
        except Exception as e:
            return {"client_id": client_id, "status": "NOT_FOUND", "error": repr(e)}

# ---------------- planning & checks ----------------
def plan_basket(strategy, rebalance_id, targets, positions, equity, adapter):
    """targets: {sym: weight}. positions: {sym: qty}. Returns list of legs (closes/reductions first, then opens)."""
    legs = []
    for sym in sorted(set(targets) | set(positions)):
        pr = adapter.price(sym)
        if not pr: legs.append({"symbol": sym, "error": "no_price"}); continue
        mid = (pr[0] + pr[1]) / 2
        step, minq, minnot = adapter.market_rules(sym) or (0, 0, 0)
        want = targets.get(sym, 0.0) * equity / mid
        if step: want = math.copysign(math.floor(abs(want) / step + 1e-9) * step, want)
        cur = positions.get(sym, 0.0); dq = want - cur
        if abs(dq) < 1e-12: continue
        reduce = (cur != 0 and (abs(want) < abs(cur) or math.copysign(1, want) != math.copysign(1, cur)))
        legs.append({"symbol": sym, "side": "BUY" if dq > 0 else "SELL", "qty": abs(dq), "mid": mid, "target_qty": want, "cur_qty": cur,
                     "target_w": targets.get(sym, 0.0), "reduce": reduce, "step": step, "min_qty": minq, "min_notional": minnot})
    legs.sort(key=lambda l: (not l.get("reduce", False), l["symbol"]))
    for i, l in enumerate(legs): l["client_id"] = client_order_id(strategy, rebalance_id, l["symbol"], i)
    return legs

def pretrade_check(legs, equity, free_balance, cfg):
    """Whole-basket check BEFORE any order. Returns (ok, reasons). Any failing open-leg aborts the whole rebalance
    so the old portfolio is never closed only to discover the new one cannot be built."""
    bad = []
    for l in legs:
        if "error" in l: bad.append(f"{l['symbol']}:{l['error']}"); continue
        if l["target_qty"] != 0:
            tn = abs(l["target_qty"]) * l["mid"]
            if abs(l["target_qty"]) < l["min_qty"] or tn < l["min_notional"]:
                bad.append(f"{l['symbol']}:target_below_min(notional={tn:.2f},min={l['min_notional']})")
        if not l["reduce"] and l["qty"] * l["mid"] < l["min_notional"] and l["target_qty"] != 0 and l["cur_qty"] != 0:
            l["skip_small_adjust"] = True
    gross = sum(abs(l.get("target_qty", 0)) * l.get("mid", 0) for l in legs)
    if gross > cfg["risk"]["max_gross_leverage"] * equity * 1.001: bad.append(f"gross {gross:.2f} > cap")
    need_margin = gross / cfg["risk"]["assumed_leverage"]
    if need_margin > free_balance * 1.001 + 1e-9: bad.append(f"margin need {need_margin:.2f} > free {free_balance:.2f}")
    return (len(bad) == 0), bad

class RiskGuard:
    """Kill switches. State persisted in strategy state dict. HALT is sticky until a human deletes logs/HALT_<strategy>."""
    def __init__(self, cfg): self.r = cfg["risk"]
    def check(self, name, S, equity, pos_pnl, now):
        halt = os.path.join(ROOT, "logs", f"HALT_{name}")
        if os.path.exists(halt): return "HALTED", []
        day = now.strftime("%Y-%m-%d")
        if S.get("risk_day") != day: S["risk_day"], S["day_start_equity"] = day, equity
        dd = equity / S["day_start_equity"] - 1 if S["day_start_equity"] else 0
        if dd <= -self.r["daily_loss_limit"]:
            open(halt, "w").write(f"{iso(now)} daily loss {dd:.4f} <= -{self.r['daily_loss_limit']}")
            return "FLATTEN_AND_HALT", list(pos_pnl)
        cut = [s for s, p in pos_pnl.items() if p <= -self.r["per_position_loss_limit"] * equity]
        return ("CUT_LEGS" if cut else "OK"), cut

def execute(strategy, legs, adapter, journal, log_name="crypto"):
    """Send legs in order (reductions first). Journals intent before send; stops on first UNKNOWN/REJECT."""
    done = journal.latest(); results = []
    for l in legs:
        if l.get("skip_small_adjust"): continue
        cid = l["client_id"]
        if cid in done and done[cid]["status"] == "FILLED":
            results.append(done[cid]); continue                    # restart: never resend a filled order
        if cid in done and done[cid]["status"] in ("INTENT", "SENT", "UNKNOWN"):
            r = adapter.fetch_order(l["symbol"], cid)               # reconcile first
            if r["status"] != "NOT_FOUND":
                journal.write(dict(done[cid], **r)); results.append(r); continue
        journal.write({"client_id": cid, "strategy": strategy, "status": "INTENT", **{k: l[k] for k in ("symbol", "side", "qty")}, "mode": adapter.mode})
        r = adapter.place(l["symbol"], l["side"], l["qty"], cid, reduce_only=l["reduce"])
        journal.write({"strategy": strategy, "symbol": l["symbol"], "side": l["side"], "mode": adapter.mode, **r})
        results.append(dict(r, leg=l))
        if r["status"] not in ("FILLED",):
            log(log_name, f"{strategy} leg {cid} status {r['status']} -> stop basket, reconcile next run"); break
    return results

def reconcile(journal, adapter):
    """On startup: resolve every non-terminal journal entry by client order id."""
    out = []
    for r in journal.pending():
        q = adapter.fetch_order(r["symbol"], r["client_id"])
        journal.write(dict(r, **q)); out.append(q)
    return out
