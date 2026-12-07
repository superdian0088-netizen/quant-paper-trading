#!/usr/bin/env bash
# Hand selected engines from the box to GitHub Actions without double counting.
# Usage: box_cutover.sh [wx] [crypto] [aggr]
#   no args          — all three (stops the box watchdog and every engine)
#   box_cutover.sh wx — weather only (crypto/aggr keep running locally; crypto-run workflow is disabled)
set -euo pipefail
LAB=/workspace/quant-lab; SLUG=superdian0088-netizen/quant-paper-trading; URL=https://github.com/$SLUG.git
REPO_DIR=/workspace/quant-paper-trading
cred='!f() { echo username=x-access-token; echo "password=$GH_PAT"; }; f'
g() { git -c credential.helper= -c credential.helper="$cred" "$@"; }
api() { curl -sS -H "Authorization: Bearer $GH_PAT" -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28" "$@"; }
engines=("$@")
if [[ ${#engines[@]} -eq 0 ]]; then engines=(wx crypto aggr); fi
wf_for() { case "$1" in wx) echo wx-scan ;; crypto|aggr) echo crypto-run ;; esac; }
# 1) write MODE_ACTIONS first so a still-running watchdog will not restart cut-over engines
mkdir -p "$LAB/run"
printf '%s\n' "${engines[@]}" > "$LAB/run/MODE_ACTIONS"
# 2) disable the workflows we are about to re-seed under, and disable crypto-run if crypto/aggr stay local
declare -A want_wf
for e in "${engines[@]}"; do want_wf[$(wf_for "$e")]=1; done
for w in wx-scan crypto-run; do
  if [[ -n "${want_wf[$w]:-}" ]]; then api -X PUT "https://api.github.com/repos/$SLUG/actions/workflows/$w.yml/disable" -o /dev/null
  else api -X PUT "https://api.github.com/repos/$SLUG/actions/workflows/$w.yml/disable" -o /dev/null
  fi
done
# if crypto stays local, leave crypto-run disabled; if it's being cut over, we'll re-enable below
echo "waiting for in-flight runs"; sleep 15
for i in $(seq 1 40); do
  n=$(api "https://api.github.com/repos/$SLUG/actions/runs?status=in_progress" | python3 -c "import sys,json;print(json.load(sys.stdin).get('total_count',0))")
  [[ $n == 0 ]] && break
  sleep 8
done
# 3) stop only the engines moving to Actions; keep the others
all=0
if [[ " ${engines[*]} " == *" wx "* && " ${engines[*]} " == *" crypto "* && " ${engines[*]} " == *" aggr "* ]]; then all=1; fi
if [[ $all == 1 ]]; then
  (cd "$LAB" && ./stop.sh; sleep 3; pkill -f "src/(wx_collector|crypto_paper|crypto_aggr).py" || true)
else
  for e in "${engines[@]}"; do
    case "$e" in
      wx) f=run/wx.pid; pat="src/wx_collector.py" ;;
      crypto) f=run/crypto.pid; pat="src/crypto_paper.py" ;;
      aggr) f=run/aggr.pid; pat="src/crypto_aggr.py" ;;
    esac
    if [[ -f "$LAB/$f" ]]; then kill "$(cat "$LAB/$f")" 2>/dev/null || true; rm -f "$LAB/$f"; echo "stopped $e"; fi
    pkill -f "$pat" 2>/dev/null || true
  done
  # Restart watchdog so it re-reads MODE_ACTIONS (a already-running loop would still start the old engines).
  if [[ -f "$LAB/run/watchdog.pid" ]]; then kill "$(cat "$LAB/run/watchdog.pid")" 2>/dev/null || true; rm -f "$LAB/run/watchdog.pid"; fi
  (cd "$LAB" && ./start.sh)
fi
# 4) re-seed data branch ledgers from the box, PRESERVING .github (needed while `data` is the repo default branch)
seed=$(mktemp -d)
g clone --quiet --branch data --single-branch --depth 20 "$URL" "$seed" || { mkdir -p "$seed"; (cd "$seed" && git init -q -b data); }
mkdir -p "$seed/ledgers" "$seed/.github/workflows"
# refresh workflow files from the code repo so a later force-seed cannot drop cron
cp -a "$REPO_DIR"/.github/workflows/. "$seed/.github/workflows/"
# replace ledgers with the box's final copies (source of truth at cutover)
rm -rf "$seed/ledgers"; mkdir -p "$seed/ledgers"; cp -a "$LAB"/ledgers/. "$seed/ledgers/"
(cd "$seed" && git add -A && git -c user.name=grokbot -c user.email=grokbot@users.noreply.github.com diff --cached --quiet || git -c user.name=grokbot -c user.email=grokbot@users.noreply.github.com commit -qm "cutover seed from box $(date -u +%FT%TZ)")
(cd "$seed" && g push -q "$URL" HEAD:data)
rm -rf "$seed"
# 5) re-enable only the workflows whose engines moved
for w in "${!want_wf[@]}"; do api -X PUT "https://api.github.com/repos/$SLUG/actions/workflows/$w.yml/enable" -o /dev/null; done
echo "cutover done: Actions runs [${engines[*]}]; local keeps the rest (MODE_ACTIONS written)"
