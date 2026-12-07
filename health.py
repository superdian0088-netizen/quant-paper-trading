#!/usr/bin/env python3
"""Health check: processes alive, heartbeat ages, last log lines, freeze integrity, disk use.

run/MODE_ACTIONS controls where engines are expected to run:
  missing          — all engines local (watchdog + pids)
  'actions'/'all'  — wx, crypto, aggr all on GitHub Actions (no local pids)
  one name/line    — mixed mode, e.g. a file containing just 'wx'
                     (those engines on Actions; the rest still local)
"""
import os, sys, json, time, subprocess
ROOT = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(ROOT, "src"))
from common import sha256_file

def actions_engines():
    p = os.path.join(ROOT, "run", "MODE_ACTIONS")
    if not os.path.exists(p):
        return set()
    text = open(p).read().strip()
    if text in ("", "actions", "all"):
        return {"wx", "crypto", "aggr"}
    return {ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")}

ok = True
AE = actions_engines()
if AE:
    subprocess.call([os.path.join(ROOT, "scripts", "sync_from_github.sh")])
engines = [("wx", 1800), ("crypto", 9000), ("aggr", 9000)]
if not AE:
    engines = [("watchdog", None)] + engines
elif {"wx", "crypto", "aggr"} - AE:
    engines = [("watchdog", None)] + engines  # mixed: watchdog still runs the local engines
for k, stale in engines:
    pf = os.path.join(ROOT, "run", f"{k}.pid")
    on_actions = k in AE
    alive = True if on_actions else (os.path.exists(pf) and subprocess.call(["kill", "-0", open(pf).read().strip()], stderr=subprocess.DEVNULL) == 0)
    hb = os.path.join(ROOT, "logs", f"{k}_heartbeat")
    age = time.time() - os.path.getmtime(hb) if os.path.exists(hb) else None
    good = alive and (stale is None or (age is not None and age < stale)); ok &= good
    src = "actions" if on_actions else "local"
    print(f"{'OK ' if good else 'BAD'} {k:9s} source={src:7s} alive={alive} heartbeat_age={'%.0fs' % age if age is not None else '-'}")
for v in ("wx_v1", "crypto_v1", "crypto_aggr_v1"):
    p = os.path.join(ROOT, "config", f"FREEZE_{v}.json")
    if not os.path.exists(p): print(f"BAD freeze {v}: missing"); ok = False; continue
    fz = json.load(open(p)); bad = [f for f, h in fz["files"].items() if sha256_file(os.path.join(ROOT, f)) != h]
    print(f"{'OK ' if not bad else 'BAD'} freeze {v} config_sha256={fz['config_sha256'][:16]} frozen_at={fz['frozen_at_utc']} {('CHANGED: ' + ','.join(bad)) if bad else ''}")
    ok &= not bad
for k in ("wx", "crypto", "aggr"):
    lp = os.path.join(ROOT, "logs", f"gh_{k}.log" if k in AE else f"{k}.log")
    if os.path.exists(lp):
        lines = open(lp).read().splitlines()
        errs = sum(1 for l in lines[-200:] if "error" in l.lower() or "fail" in l.lower())
        print(f"--- {k}.log last: {lines[-1][:160] if lines else ''}  (errors/fails in last 200 lines: {errs})")
print(subprocess.run(["du", "-sh", os.path.join(ROOT, "data")], capture_output=True, text=True).stdout.strip())
print("OVERALL", "OK" if ok else "ATTENTION"); sys.exit(0 if ok else 1)
