#!/usr/bin/env python3
"""Download not-yet-fetched raw snapshot bundles (Release assets wx_*.tar.gz) and extract them into data/wx/ (public repo, no auth needed;
set GH_TOKEN to lift the 60 req/h anonymous limit)."""
import os, sys, json, tarfile, io, requests
ROOT = os.environ.get("QL_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.environ.get("QL_SLUG", "superdian0088-netizen/quant-paper-trading")
H = {"Accept": "application/vnd.github+json"}
if os.environ.get("GH_TOKEN"): H["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
done_p = os.path.join(ROOT, "data", ".snapshots_synced.json"); os.makedirs(os.path.dirname(done_p), exist_ok=True)
done = set(json.load(open(done_p))) if os.path.exists(done_p) else set()
n = 0
for page in range(1, 20):
    rels = requests.get(f"https://api.github.com/repos/{REPO}/releases", params={"per_page": 30, "page": page}, headers=H, timeout=60).json()
    if not rels: break
    for r in rels:
        if not r["tag_name"].startswith("wxdata-"): continue
        for a in r["assets"]:
            if a["name"] in done: continue
            b = requests.get(a["browser_download_url"], timeout=120); b.raise_for_status()
            tarfile.open(fileobj=io.BytesIO(b.content)).extractall(ROOT, filter="data")
            done.add(a["name"]); n += 1
json.dump(sorted(done), open(done_p, "w")); print(f"snapshots: {n} new bundles extracted, {len(done)} total")
