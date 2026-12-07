#!/usr/bin/env bash
# Box-side one-time deploy. Needs env GH_PAT (fine-grained PAT: Contents+Workflows+Actions read/write on this repo). Never prints the token.
# step 1: push main + seed the `data` branch from /workspace/quant-lab/ledgers (workflows start firing as soon as main is pushed)
set -euo pipefail
REPO_DIR=/workspace/quant-paper-trading; LAB=/workspace/quant-lab; URL=https://github.com/superdian0088-netizen/quant-paper-trading.git
cred='!f() { echo username=x-access-token; echo "password=$GH_PAT"; }; f'
g() { git -c credential.helper= -c credential.helper="$cred" "$@"; }
cd "$REPO_DIR"; git remote get-url origin >/dev/null 2>&1 || git remote add origin "$URL"
# seed data branch first (so scheduled runs that fire right after the push can check it out)
seed=$(mktemp -d); cd "$seed"; git init -q -b data; mkdir -p ledgers logs status; cp "$LAB"/ledgers/* ledgers/
git add -A; git -c user.name=grokbot -c user.email=grokbot@users.noreply.github.com commit -qm "seed ledgers from box $(date -u +%FT%TZ)"
g push -q "$URL" data:data --force; rm -rf "$seed"
cd "$REPO_DIR"; g push -q origin main
echo "pushed main + data"
