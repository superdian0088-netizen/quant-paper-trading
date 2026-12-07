"""Build station table for all Polymarket 'highest-temperature-in-<city>' events settled by METAR."""
import json, re, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import get, ROOT, parse_bucket

def all_weather_events(closed="false"):
    out, off = [], 0
    while True:
        r = get("https://gamma-api.polymarket.com/events",
                {"tag_slug": "weather", "closed": closed, "limit": 100, "offset": off}).json()
        out += r
        if len(r) < 100: break
        off += 100
    return out

def main():
    ev = [e for e in all_weather_events() if e["slug"].startswith("highest-temperature-in-")]
    st = {}
    for e in ev:
        city = e["slug"].split("-on-")[0][len("highest-temperature-in-"):]
        m = re.search(r"metar\?ids=([A-Z0-9]{4})", (e["markets"][0].get("resolutionSource") or "") + e["description"])
        if not m or "METAR" not in e["description"]:
            continue
        b = parse_bucket(e["markets"][0]["groupItemTitle"])
        st.setdefault(city, {"city": city, "icao": m.group(1), "unit": b[2] if b else None})
    ids = ",".join(v["icao"] for v in st.values())
    info = {x["icaoId"]: x for x in get("https://aviationweather.gov/api/data/stationinfo", {"ids": ids, "format": "json"}).json()}
    lats = [info[v["icao"]]["lat"] for v in st.values()]; lons = [info[v["icao"]]["lon"] for v in st.values()]
    tz = get("https://api.open-meteo.com/v1/forecast", {"latitude": ",".join(map(str, lats)), "longitude": ",".join(map(str, lons)),
             "daily": "temperature_2m_max", "timezone": "auto", "forecast_days": 1}).json()
    for v, t in zip(st.values(), tz):
        i = info[v["icao"]]
        v.update(lat=i["lat"], lon=i["lon"], elev=i["elev"], site=i["site"], tz=t["timezone"])
    rows = sorted(st.values(), key=lambda x: x["city"])
    json.dump(rows, open(os.path.join(ROOT, "config", "stations.json"), "w"), indent=1, ensure_ascii=False)
    print(len(rows), "stations"); [print(r) for r in rows]

if __name__ == "__main__":
    main()
