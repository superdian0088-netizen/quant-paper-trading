"""Station calibration: observed daily max (Polymarket METAR rule) vs Open-Meteo best_match
forecasts issued ~1 day earlier (previous_day1) and ~2 days earlier (previous_day2).
Writes calib/obs_daily.csv, calib/fc_daily.csv, calib/params_<tag>.json
Usage: calibrate.py fetch START END ; calibrate.py fit TAG FIT_START FIT_END
"""
import sys, os, json, io, datetime as dt
from zoneinfo import ZoneInfo
import pandas as pd, numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from common import get, ROOT, metar_temp_c

STN = json.load(open(os.path.join(ROOT, "config", "stations.json")))
CAL = os.path.join(ROOT, "calib")

def fetch_obs(start, end):
    s = dt.date.fromisoformat(start) - dt.timedelta(days=1); e = dt.date.fromisoformat(end) + dt.timedelta(days=2)
    rows = []
    for i in range(0, len(STN), 12):
        grp = STN[i:i+12]
        params = [("station", x["icao"]) for x in grp] + [("data", "metar"), ("year1", s.year), ("month1", s.month), ("day1", s.day),
                  ("year2", e.year), ("month2", e.month), ("day2", e.day), ("tz", "Etc/UTC"), ("format", "onlycomma"), ("report_type", 3)]
        txt = get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", params, timeout=120).text
        df = pd.read_csv(io.StringIO(txt))
        rows.append(df)
    df = pd.concat(rows)
    df["icao"] = df["metar"].str.split().str[0]
    df["t_c"] = df["metar"].map(lambda m: metar_temp_c(" " + str(m) + " "))
    df["valid"] = pd.to_datetime(df["valid"], utc=True)
    out = []
    for x in STN:
        d = df[df.icao == x["icao"]].dropna(subset=["t_c"]).copy()
        d["ldate"] = d["valid"].dt.tz_convert(ZoneInfo(x["tz"])).dt.date
        g = d.groupby("ldate").agg(tmax_c=("t_c", "max"), n_obs=("t_c", "size")).reset_index()
        g["city"] = x["city"]; out.append(g)
    o = pd.concat(out); o = o[(o.ldate >= dt.date.fromisoformat(start)) & (o.ldate <= dt.date.fromisoformat(end))]
    o.to_csv(os.path.join(CAL, "obs_daily.csv"), index=False); print("obs rows", len(o))

def fetch_fc(start, end):
    s = (dt.date.fromisoformat(start) - dt.timedelta(days=1)).isoformat(); e = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
    out = []
    for i in range(0, len(STN), 8):
        grp = STN[i:i+8]
        r = get("https://previous-runs-api.open-meteo.com/v1/forecast", {
            "latitude": ",".join(str(x["lat"]) for x in grp), "longitude": ",".join(str(x["lon"]) for x in grp),
            "hourly": "temperature_2m,temperature_2m_previous_day1,temperature_2m_previous_day2",
            "start_date": s, "end_date": e, "timezone": "GMT"}, timeout=120).json()
        if isinstance(r, dict): r = [r]
        for x, d in zip(grp, r):
            h = pd.DataFrame(d["hourly"]); h["time"] = pd.to_datetime(h["time"], utc=True)
            h["ldate"] = h["time"].dt.tz_convert(ZoneInfo(x["tz"])).dt.date
            g = h.groupby("ldate").agg(fc0=("temperature_2m", "max"), fc1=("temperature_2m_previous_day1", "max"),
                                       fc2=("temperature_2m_previous_day2", "max"), nh=("time", "size")).reset_index()
            g = g[g.nh == 24]; g["city"] = x["city"]; out.append(g)
    f = pd.concat(out); f.to_csv(os.path.join(CAL, "fc_daily.csv"), index=False); print("fc rows", len(f))

def fit(tag, a, b):
    o = pd.read_csv(os.path.join(CAL, "obs_daily.csv"), parse_dates=["ldate"]); f = pd.read_csv(os.path.join(CAL, "fc_daily.csv"), parse_dates=["ldate"])
    m = o.merge(f, on=["city", "ldate"]); m = m[(m.ldate >= a) & (m.ldate <= b) & (m.n_obs >= 18)]
    P = {}
    for c, g in m.groupby("city"):
        p = {"n": int(len(g))}
        for L in ("fc1", "fc2"):
            r = (g["tmax_c"] - g[L]).dropna()
            p[f"bias_{L}"] = float(r.median()); p[f"sd_{L}"] = float(np.sqrt(((r - r.median()) ** 2).mean()))
            p[f"mae_{L}"] = float((r - r.median()).abs().mean())
        P[c] = p
    meta = {"tag": tag, "fit_start": a, "fit_end": b, "source": "Open-Meteo previous-runs best_match vs IEM routine METAR (Polymarket T-group rule)", "stations": P}
    json.dump(meta, open(os.path.join(CAL, f"params_{tag}.json"), "w"), indent=1)
    df = pd.DataFrame(P).T; print(df.describe().round(2)); print(df.sort_values("sd_fc1").round(2).to_string())

if __name__ == "__main__":
    if sys.argv[1] == "fetch":
        fetch_obs(sys.argv[2], sys.argv[3]); fetch_fc(sys.argv[2], sys.argv[3])
    else:
        fit(sys.argv[2], sys.argv[3], sys.argv[4])
