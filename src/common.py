"""Shared helpers: HTTP with retry, hashing, time, METAR parsing, settlement rounding."""
import hashlib, json, math, os, re, time, datetime as dt
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "quant-lab-paper-research/1.0 (public data only)"}
S = requests.Session(); S.headers.update(UA)

def get(url, params=None, tries=4, timeout=30, method="GET", jsonbody=None):
    last = None
    for i in range(tries):
        try:
            if method == "POST":
                r = S.post(url, json=jsonbody, timeout=timeout)
            else:
                r = S.get(url, params=params, timeout=timeout)
            if r.status_code == 429:
                time.sleep(5 * (i + 1)); last = f"429 {r.text[:200]}"; continue
            r.raise_for_status()
            return r
        except Exception as e:  # network / 5xx
            last = repr(e); time.sleep(2 * (i + 1))
    raise RuntimeError(f"GET failed {url}: {last}")

def utcnow():
    return dt.datetime.now(dt.timezone.utc)

def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()

def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()

def log(name, msg):
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    line = f"{iso(utcnow())} {msg}"
    with open(os.path.join(ROOT, "logs", f"{name}.log"), "a") as f:
        f.write(line + "\n")
    print(line, flush=True)

# ---- METAR per Polymarket rules ----
T_GRP = re.compile(r"\bT([01])(\d{3})([01])(\d{3})\b")
BODY_T = re.compile(r"\s(M?\d{2})/(M?\d{2})?\s")

def metar_temp_c(raw):
    """Return temperature in C per Polymarket rule: T-group tenths if present,
    else body whole-degree group. None if no temperature."""
    m = T_GRP.search(raw)
    if m:
        v = int(m.group(2)) / 10.0
        return -v if m.group(1) == "1" else v
    body = raw.split(" RMK")[0] + " "
    m = BODY_T.search(body)
    if m:
        s = m.group(1)
        return -int(s[1:]) if s.startswith("M") else int(s)
    return None

def round_half_up(x):
    return math.floor(x + 0.5)

def settle_value(temp_c, unit):
    """Whole-degree settlement value in market unit (C or F) per rules."""
    if unit == "F":
        return round_half_up(temp_c * 9 / 5 + 32 + 1e-9)
    return round_half_up(temp_c + 1e-9)

BUCKET = re.compile(r"(-?\d+)(?:-(-?\d+))?°([CF])(?: or (below|higher))?")
def parse_bucket(title):
    """'48-49°F' -> (48,49,'F'); '4°C or below' -> (-inf,4,'C'); '32°C or higher' -> (32,inf,'C')"""
    m = BUCKET.search(title.replace("−", "-"))
    if not m:
        return None
    a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else a
    unit = m.group(3); tail = m.group(4)
    if tail == "below": return (-math.inf, a, unit)
    if tail == "higher": return (a, math.inf, unit)
    return (a, b, unit)

def bucket_bounds_c(lo, hi, unit):
    """Continuous C interval [L,U) whose settlement value falls in [lo,hi]."""
    def to_c(f): return (f - 32) * 5 / 9
    L = -math.inf if lo == -math.inf else (lo - 0.5)
    U = math.inf if hi == math.inf else (hi + 0.5)
    if unit == "F":
        L = -math.inf if L == -math.inf else to_c(L)
        U = math.inf if U == math.inf else to_c(U)
    return L, U

def poly_fee_per_share(p, rate=0.01):
    return rate * p * (1 - p)
