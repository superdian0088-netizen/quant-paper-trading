"""Pre-registration: hash config + code + calibration, write FREEZE_<version>.json. Engines refuse to trade if any hash changes.
Usage: python src/freeze.py wx_v1|crypto_v1"""
import sys, os, json
sys.path.insert(0, os.path.dirname(__file__))
from common import ROOT, sha256_file, iso, utcnow
FILES = {
 "wx_v1": ["config/wx_v1.json", "config/stations.json", "calib/params_live.json", "src/common.py", "src/wx_model.py", "src/wx_collector.py"],
 "crypto_v1": ["config/crypto_v1.json", "src/common.py", "src/execution.py", "src/crypto_paper.py"],
 "crypto_aggr_v1": ["config/crypto_aggr_v1.json", "src/common.py", "src/execution.py", "src/crypto_paper.py", "src/crypto_aggr.py"],
}
v = sys.argv[1]
out = os.path.join(ROOT, "config", f"FREEZE_{v}.json")
if os.path.exists(out) and "--force" not in sys.argv:
    sys.exit(f"{out} exists; a frozen version must not be re-frozen. Create a new version instead.")
files = {f: sha256_file(os.path.join(ROOT, f)) for f in FILES[v]}
cfg = json.load(open(os.path.join(ROOT, f"config/{v}.json")))
rec = {"version": v, "frozen_at_utc": iso(utcnow()), "forward_start_utc": cfg["forward_start_utc"], "forward_end_utc": cfg["forward_end_utc"],
       "config_sha256": files[f"config/{v}.json"], "files": files}
json.dump(rec, open(out, "w"), indent=1); print(json.dumps(rec, indent=1))
