#!/usr/bin/env python3
import json, hashlib, os, sys, glob
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); bad = 0
for fz in sorted(glob.glob(os.path.join(root, "config", "FREEZE_*.json"))):
    rec = json.load(open(fz))
    for rel, h in rec["files"].items():
        got = hashlib.sha256(open(os.path.join(root, rel), "rb").read()).hexdigest()
        if got != h: print(f"MISMATCH {rec['version']} {rel}"); bad += 1
    print(f"{rec['version']}: config_sha256={rec['config_sha256'][:16]} files={len(rec['files'])}")
print("FREEZE OK" if not bad else f"FREEZE BROKEN ({bad})"); sys.exit(1 if bad else 0)
