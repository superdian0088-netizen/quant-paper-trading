#!/usr/bin/env bash
# usage: ci_persist.sh <engine-name> <ledger-prefix>...
# Copies this engine's ledger files + a log tail + a status file into ./state (the `data` branch checkout), commits, pushes with retry.
set -euo pipefail
name="$1"; shift
mkdir -p state/ledgers state/logs state/status
for p in "$@"; do cp -a ledgers/${p}* state/ledgers/ 2>/dev/null || true; done
# accumulate engine log (trim to last 3000 lines)
if [[ -f logs/${name}.log ]]; then
  cat logs/${name}.log >> state/logs/${name}.log
  tail -n 3000 state/logs/${name}.log > state/logs/${name}.log.tmp && mv state/logs/${name}.log.tmp state/logs/${name}.log
fi
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
cat > state/status/${name}.json <<JSON
{"engine":"${name}","last_run_utc":"${now}","run_url":"${GITHUB_SERVER_URL:-}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID:-0}","code_sha":"${GITHUB_SHA:-}","event":"${GITHUB_EVENT_NAME:-}"}
JSON
cd state
git config user.name "quant-lab-actions"; git config user.email "actions@users.noreply.github.com"
git add -A
if git diff --cached --quiet; then echo "nothing to commit"; exit 0; fi
git commit -qm "state(${name}): ${now}"
for i in 1 2 3 4 5 6 7 8; do
  if git push -q origin HEAD:data; then echo "pushed (attempt $i)"; exit 0; fi
  echo "push rejected, rebasing (attempt $i)"
  git fetch -q origin data && git rebase -q origin/data || { git rebase --abort 2>/dev/null || true; }
  sleep $(( (RANDOM % 5) + 2 ))
done
echo "FAILED to push state after retries" >&2; exit 1
