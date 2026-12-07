#!/usr/bin/env bash
# Pull Actions-written ledgers/logs/status from the public `data` branch into the local tree
# so report.py / health.py keep working. Usage: scripts/sync_from_github.sh [--snapshots]
# In mixed mode (run/MODE_ACTIONS lists specific engines), only those engines' ledger prefixes are overwritten.
set -euo pipefail
ROOT="${QL_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
REPO="${QL_REPO:-https://github.com/superdian0088-netizen/quant-paper-trading.git}"
cd "$ROOT"; mkdir -p ledgers logs run
if [[ ! -d .gh-sync/.git ]]; then
  git clone --quiet --branch data --single-branch --depth 1 "$REPO" .gh-sync
else
  (cd .gh-sync && git fetch --quiet --depth 1 origin data && git reset --quiet --hard FETCH_HEAD)
fi
# Which ledger prefixes to copy
mode="$ROOT/run/MODE_ACTIONS"
prefixes=()
if [[ -f "$mode" ]]; then
  t=$(tr -d '\r' < "$mode" | sed 's/[[:space:]]*$//')
  if [[ -z "$t" || "$t" == "actions" || "$t" == "all" ]]; then
    prefixes=(wx_ crypto_ aggr_)
  else
    while IFS= read -r e; do
      [[ -z "$e" || "$e" == \#* ]] && continue
      case "$e" in
        wx) prefixes+=(wx_) ;;
        crypto) prefixes+=(crypto_) ;;
        aggr) prefixes+=(aggr_) ;;
      esac
    done <<< "$t"
  fi
else
  prefixes=(wx_ crypto_ aggr_)
fi
for pre in "${prefixes[@]}"; do
  for f in .gh-sync/ledgers/${pre}*; do
    [[ -e "$f" ]] && cp -a "$f" ledgers/
  done
done
for pre in "${prefixes[@]}"; do
  n="${pre%_}"
  f=".gh-sync/logs/${n}.log"
  [[ -f "$f" ]] && cp -a "$f" "logs/gh_${n}.log"
  s=".gh-sync/status/${n}.json"
  if [[ -f "$s" ]]; then
    ts=$(python3 -c "import json;print(json.load(open('$s')).get('last_run_utc',''))")
    if [[ -n "$ts" ]]; then
      : > "logs/${n}_heartbeat"
      touch -d "$ts" "logs/${n}_heartbeat"
    fi
  fi
done
echo "synced prefixes ${prefixes[*]} from $(cd .gh-sync && git log -1 --format='%h %cI')"
if [[ "${1:-}" == "--snapshots" ]]; then python3 "$ROOT/scripts/sync_snapshots.py"; fi
