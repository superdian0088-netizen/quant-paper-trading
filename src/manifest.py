"""Data manifest: every data/ledger/calib/config file with size, mtime, sha256. Snapshot parquet files are summarised per day
(count, bytes, sha256 over the sorted per-file hashes). Writes manifest/data_manifest.json"""
import os, sys, json, glob, hashlib
sys.path.insert(0, os.path.dirname(__file__))
from common import ROOT, sha256_file, iso, utcnow
m = {"generated_utc": iso(utcnow()), "files": {}, "daily_partitions": {}}
for pat in ("config/*.json", "calib/*", "ledgers/*.csv", "ledgers/*.jsonl", "manifest/source_access.json", "hist/*"):
    for p in sorted(glob.glob(os.path.join(ROOT, pat))):
        st = os.stat(p); m["files"][os.path.relpath(p, ROOT)] = {"bytes": st.st_size, "mtime_utc": iso(__import__("datetime").datetime.fromtimestamp(st.st_mtime, __import__("datetime").timezone.utc)), "sha256": sha256_file(p)}
cache_p = os.path.join(ROOT, "manifest", ".hashcache.json")
cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
for d in sorted(glob.glob(os.path.join(ROOT, "data", "wx", "*", "date=*"))):
    fs = sorted(glob.glob(os.path.join(d, "*.parquet"))); hs = []
    for f in fs:
        k = os.path.relpath(f, ROOT)
        if k not in cache: cache[k] = sha256_file(f)
        hs.append(cache[k])
    m["daily_partitions"][os.path.relpath(d, ROOT)] = {"files": len(fs), "bytes": sum(os.path.getsize(f) for f in fs),
        "sha256_of_file_hashes": hashlib.sha256("".join(hs).encode()).hexdigest(), "first": os.path.basename(fs[0]) if fs else None, "last": os.path.basename(fs[-1]) if fs else None}
json.dump(cache, open(cache_p, "w"))
json.dump(m, open(os.path.join(ROOT, "manifest", "data_manifest.json"), "w"), indent=1)
print("manifest:", len(m["files"]), "files,", len(m["daily_partitions"]), "partitions")
