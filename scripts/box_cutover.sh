#!/usr/bin/env bash
# Hand scanning over from the box to GitHub Actions without double counting.
# 1) disable workflows  2) stop box watchdog+engines  3) re-seed data branch from the box's final ledgers  4) mark box as actions-mode  5) enable workflows
set -euo pipefail
LAB=/workspace/quant-lab; SLUG=superdian0088-netizen/quant-paper-trading; URL=https://github.com/$SLUG.git
cred='!f() { echo username=x-access-token; echo "password=$GH_PAT"; }; f'
g() { git -c credential.helper= -c credential.helper="$cred" "$@"; }
api() { curl -s -H "Authorization: Bearer $GH_PAT" -H "Accept: application/vnd.github+json" "$@"; }
for w in wx-scan crypto-run; do api -X PUT "https://api.github.com/repos/$SLUG/actions/workflows/$w.yml/disable" -o /dev/null; done
echo "waiting for in-flight runs"; sleep 20
for i in $(seq 1 30); do n=$(api "https://api.github.com/repos/$SLUG/actions/runs?status=in_progress" | python3 -c "import sys,json;print(json.load(sys.stdin).get('total_count',0))"); [[ $n == 0 ]] && break; sleep 10; done
(cd "$LAB" && ./stop.sh; sleep 3; pkill -f "src/(wx_collector|crypto_paper|crypto_aggr).py" || true)
seed=$(mktemp -d); cd "$seed"; git init -q -b data; mkdir -p ledgers logs status; cp "$LAB"/ledgers/* ledgers/
git add -A; git -c user.name=grokbot -c user.email=grokbot@users.noreply.github.com commit -qm "cutover seed from box $(date -u +%FT%TZ)"
g push -q "$URL" data:data --force; rm -rf "$seed"
echo actions > "$LAB/run/MODE_ACTIONS"
for w in wx-scan crypto-run; do api -X PUT "https://api.github.com/repos/$SLUG/actions/workflows/$w.yml/enable" -o /dev/null; done
echo "cutover done: Actions is now the only scanner"
