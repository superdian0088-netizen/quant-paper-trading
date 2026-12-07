#!/usr/bin/env python3
"""Health check: processes alive, heartbeat ages, last log lines, freeze integrity, disk use."""
import os, sys, json, time, subprocess
ROOT = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(ROOT, "src"))
from common import sha256_file
ok = True
ACTIONS = os.path.exists(os.path.join(ROOT, "run", "MODE_ACTIONS"))   # engines run on GitHub Actions; local pids are not expected
if ACTIONS:
    subprocess.call([os.path.join(ROOT, "scripts", "sync_from_github.sh")])
for k, stale in ((("wx", 1800), ("crypto", 9000), ("aggr", 9000)) if ACTIONS else (("watchdog", None), ("wx", 1800), ("crypto", 9000), ("aggr", 9000))):
    pf = os.path.join(ROOT, "run", f"{k}.pid")
    alive = True if ACTIONS else (os.path.exists(pf) and subprocess.call(["kill", "-0", open(pf).read().strip()], stderr=subprocess.DEVNULL) == 0)
    hb = os.path.join(ROOT, "logs", f"{k}_heartbeat"); age = time.time() - os.path.getmtime(hb) if os.path.exists(hb) else None
    good = alive and (stale is None or (age is not None and age < stale)); ok &= good
    print(f"{'OK ' if good else 'BAD'} {k:9s} alive={alive} heartbeat_age={'%.0fs' % age if age is not None else '-'}")
for v in ("wx_v1", "crypto_v1", "crypto_aggr_v1"):
    p = os.path.join(ROOT, "config", f"FREEZE_{v}.json")
    if not os.path.exists(p): print(f"BAD freeze {v}: missing"); ok = False; continue
    fz = json.load(open(p)); bad = [f for f, h in fz["files"].items() if sha256_file(os.path.join(ROOT, f)) != h]
    print(f"{'OK ' if not bad else 'BAD'} freeze {v} config_sha256={fz['config_sha256'][:16]} frozen_at={fz['frozen_at_utc']} {('CHANGED: ' + ','.join(bad)) if bad else ''}")
    ok &= not bad
for k in ("wx", "crypto", "aggr"):
    lp = os.path.join(ROOT, "logs", f"gh_{k}.log" if ACTIONS else f"{k}.log")
    if os.path.exists(lp):
        lines = open(lp).read().splitlines()
        errs = sum(1 for l in lines[-200:] if "error" in l.lower() or "fail" in l.lower())
        print(f"--- {k}.log last: {lines[-1][:160] if lines else ''}  (errors/fails in last 200 lines: {errs})")
print(subprocess.run(["du", "-sh", os.path.join(ROOT, "data")], capture_output=True, text=True).stdout.strip())
print("OVERALL", "OK" if ok else "ATTENTION"); sys.exit(0 if ok else 1)
