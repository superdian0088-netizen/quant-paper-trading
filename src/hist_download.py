"""Download survivorship-aware history from data.binance.vision: every USDT-M perp symbol that ever had monthly
1d klines (incl. delisted), plus monthly funding. Verifies .CHECKSUM (sha256). Output hist/klines_1d.parquet, hist/funding.parquet"""
import os, sys, io, zipfile, re, json, hashlib
from concurrent.futures import ThreadPoolExecutor
import pandas as pd, requests
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); H = os.path.join(ROOT, "hist")
S = requests.Session(); B = "https://data.binance.vision/"; L = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
def listing(prefix):
    out, marker = [], ""
    while True:
        r = S.get(L, params={"prefix": prefix, "delimiter": "/", "marker": marker}, timeout=60).text
        ps = re.findall(r"<Prefix>([^<]+)</Prefix>", r)[1:]; ks = re.findall(r"<Key>([^<]+)</Key>", r)
        out += ps + ks
        if "<IsTruncated>true" not in r: break
        marker = (ps + ks)[-1]
    return out
syms = sorted({p.rstrip("/").split("/")[-1] for p in listing("data/futures/um/monthly/klines/")})
syms = [s for s in syms if s.endswith("USDT")]
months = [f"{y}-{m:02d}" for y in (2024, 2025, 2026) for m in range(1, 13) if f"{y}-{m:02d}" <= "2026-11"]
print(len(syms), "symbols", len(months), "months", flush=True)
def fetch(kind, s, ym):
    try:
        return _fetch(kind, s, ym)
    except Exception as e:
        return ("ERR", f"{kind} {s} {ym} {e!r}"[:200])
def _fetch(kind, s, ym):
    if kind == "k": url = f"{B}data/futures/um/monthly/klines/{s}/1d/{s}-1d-{ym}.zip"
    else: url = f"{B}data/futures/um/monthly/fundingRate/{s}/{s}-fundingRate-{ym}.zip"
    for _ in range(3):
        try:
            r = S.get(url, timeout=60)
            if r.status_code == 404: return None
            r.raise_for_status(); break
        except Exception: continue
    else: return ("ERR", url)
    ck = S.get(url + ".CHECKSUM", timeout=60)
    okck = ck.ok and ck.text.split()[0] == hashlib.sha256(r.content).hexdigest()
    z = zipfile.ZipFile(io.BytesIO(r.content)); txt = z.read(z.namelist()[0]).decode()
    lines = [l for l in txt.splitlines() if l and l[0].isdigit()]
    return (kind, s, ym, lines, okck)
jobs = [(k, s, ym) for s in syms for ym in months for k in ("k", "f")]
rows_k, rows_f, bad, errs = [], [], 0, []
with ThreadPoolExecutor(96) as ex:
    for i, r in enumerate(ex.map(lambda j: fetch(*j), jobs)):
        if r is None: continue
        if r[0] == "ERR": errs.append(r[1]); continue
        kind, s, ym, lines, okck = r; bad += (not okck)
        for l in lines:
            p = l.split(",")
            if kind == "k": rows_k.append((s, int(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[7])))
            else: rows_f.append((s, int(p[0]), float(p[2]) if len(p) > 2 else float(p[1])))
        if i % 5000 == 0: print(i, len(jobs), flush=True)
k = pd.DataFrame(rows_k, columns=["symbol", "open_time", "open", "high", "low", "close", "quote_vol"]).drop_duplicates(["symbol", "open_time"])
f = pd.DataFrame(rows_f, columns=["symbol", "funding_time", "rate"])
k.to_parquet(os.path.join(H, "klines_1d.parquet")); f.to_parquet(os.path.join(H, "funding.parquet"))
json.dump({"symbols": len(syms), "kline_rows": len(k), "funding_rows": len(f), "checksum_failures": bad, "errors": errs[:50], "n_errors": len(errs)},
          open(os.path.join(H, "download_report.json"), "w"), indent=1)
print("done", len(k), len(f), "checksum_fail", bad, "errors", len(errs))
