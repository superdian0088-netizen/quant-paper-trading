#!/usr/bin/env bash
# Copy persisted state (checked out from the `data` branch into ./state) into the working tree the frozen engines expect.
set -euo pipefail
mkdir -p ledgers logs
[[ -d state/ledgers ]] && cp -a state/ledgers/. ledgers/
echo "restored $(ls ledgers | wc -l) ledger files"
