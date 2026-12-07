#!/usr/bin/env bash
# Pull the Actions-written ledgers/logs/status from the public `data` branch into the local quant-lab tree
# so report.py / health.py keep working.  Usage: scripts/sync_from_github.sh [--snapshots]
# (run it from anywhere; the lab root is the parent of this scripts/ dir, or QL_ROOT)
set -euo pipefail
ROOT="${QL_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
REPO="${QL_REPO:-https://github.com/superdian0088-netizen/quant-paper-trading.git}"
cd "$ROOT"; mkdir -p ledgers logs run
if [[ ! -d .gh-sync/.git ]]; then
  git clone --quiet --branch data --single-branch --depth 1 "$REPO" .gh-sync
else
  (cd .gh-sync && git fetch --quiet --depth 1 origin data && git reset --quiet --hard FETCH_HEAD)
fi
cp -a .gh-sync/ledgers/. ledgers/
for f in .gh-sync/logs/*.log; do [[ -f "$f" ]] && cp -a "$f" "logs/gh_$(basename "$f")"; done
# heartbeat files: mtime = time of last successful Actions run (health.py reads these in actions mode)
for s in .gh-sync/status/*.json; do
  [[ -f "$s" ]] || continue
  n=$(basename "$s" .json); t=$(python3 -c "import json,sys;print(json.load(open('$s'))['last_run_utc'])")
  : > "logs/${n}_heartbeat"; touch -d "$t" "logs/${n}_heartbeat"
done
echo "synced ledgers from $(cd .gh-sync && git log -1 --format='%h %cI')"
if [[ "${1:-}" == "--snapshots" ]]; then python3 "$ROOT/scripts/sync_snapshots.py"; fi
