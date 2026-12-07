#!/usr/bin/env bash
# Bundle this run's raw book snapshots + forecast inputs (data/wx/**.parquet) and attach them to a per-UTC-day GitHub Release
# (keeps big binary data out of git history). Asset name: wx_<stamp>.tar.gz
set -euo pipefail
[[ -d data/wx ]] || { echo "no data/wx"; exit 0; }
stamp=$(date -u +%Y%m%dT%H%M%SZ); tag="wxdata-$(date -u +%Y-%m-%d)"
tar -czf "/tmp/wx_${stamp}.tar.gz" data/wx
if ! gh release view "$tag" >/dev/null 2>&1; then
  gh release create "$tag" --prerelease --target main --title "$tag" --notes "Raw Polymarket weather book snapshots + model inputs for ${tag#wxdata-} (UTC). One tar.gz per scan; extract at repo root." >/dev/null 2>&1 || gh release view "$tag" >/dev/null
fi
gh release upload "$tag" "/tmp/wx_${stamp}.tar.gz" --clobber
echo "uploaded wx_${stamp}.tar.gz to $tag ($(du -h /tmp/wx_${stamp}.tar.gz | cut -f1))"
