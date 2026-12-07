"""Test every public data source from this box; write manifest/source_access.json"""
import os, sys, json, time
sys.path.insert(0, os.path.dirname(__file__))
from common import ROOT, S, iso, utcnow
T = [
 ("polymarket_gamma_events", "https://gamma-api.polymarket.com/events?tag_slug=weather&closed=false&limit=5", "market discovery + rules text + resolution; limit<=100/page"),
 ("polymarket_clob_book", "https://clob.polymarket.com/book?token_id=916674423774495533207962817197783602958802162232137704558348214744156995584", "single order book; POST /books batches (400 used)"),
 ("polymarket_clob_prices_history", "https://clob.polymarket.com/prices-history?market=916674423774495533207962817197783602958802162232137704558348214744156995584&interval=1d&fidelity=60", "historical mid/last only, NO depth history"),
 ("polymarket_docs_fees", "https://docs.polymarket.com/trading/fees", "weather taker fee = C*0.01*p*(1-p), makers 0"),
 ("open_meteo_forecast", "https://api.open-meteo.com/v1/forecast?latitude=51.5&longitude=0.05&hourly=temperature_2m&forecast_days=1", "free tier ~10k calls/day, 600/min (non-commercial)"),
 ("open_meteo_ensemble", "https://ensemble-api.open-meteo.com/v1/ensemble?latitude=51.5&longitude=0.05&hourly=temperature_2m&models=gfs025&forecast_days=1", "GFS 31 + ECMWF IFS 51 members; heavy call weight"),
 ("open_meteo_previous_runs", "https://previous-runs-api.open-meteo.com/v1/forecast?latitude=51.5&longitude=0.05&hourly=temperature_2m_previous_day1&past_days=2&forecast_days=1", "as-issued day-1/day-2 forecasts for calibration"),
 ("open_meteo_historical_forecast", "https://historical-forecast-api.open-meteo.com/v1/forecast?latitude=51.5&longitude=0.05&start_date=2026-11-01&end_date=2026-11-02&daily=temperature_2m_max", "stitched short-lead forecasts"),
 ("open_meteo_archive_era5", "https://archive-api.open-meteo.com/v1/archive?latitude=51.5&longitude=0.05&start_date=2026-11-01&end_date=2026-11-02&daily=temperature_2m_max", "reanalysis, ~5 day lag"),
 ("nws_api_obs", "https://api.weather.gov/stations/KLGA/observations/latest", "US stations only"),
 ("aviationweather_metar", "https://aviationweather.gov/api/data/metar?ids=EGLC&format=raw&hours=2", "OFFICIAL settlement source; response CAPPED AT 400 LINES -> query <=3 stations"),
 ("aviationweather_stationinfo", "https://aviationweather.gov/api/data/stationinfo?ids=EGLC&format=json", "lat/lon/elev"),
 ("iem_asos_metar_archive", "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station=EGLC&data=metar&year1=2026&month1=12&day1=1&year2=2026&month2=12&day2=2&tz=Etc/UTC&format=onlycomma&report_type=3", "historical raw METAR (global), used for calibration"),
 ("meteostat_rapidapi", "https://meteostat.p.rapidapi.com/stations/hourly?station=03772&start=2026-12-01&end=2026-12-01", "needs RapidAPI key -> not used"),
 ("binance_spot_ping", "https://api.binance.com/api/v3/ping", "spot REST"),
 ("binance_usdm_exchangeinfo", "https://fapi.binance.com/fapi/v1/exchangeInfo", "current symbols only (delisted mostly absent) -> history needs data.binance.vision"),
 ("binance_usdm_klines", "https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=1d&limit=2", "weight 1-5; 2400/min IP limit"),
 ("binance_usdm_funding", "https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=2", "500/5min/IP"),
 ("binance_usdm_bookticker", "https://fapi.binance.com/fapi/v1/ticker/bookTicker", "all symbols best bid/ask"),
 ("binance_vision_monthly_klines", "https://data.binance.vision/data/futures/um/monthly/klines/BTCUSDT/1d/BTCUSDT-1d-2026-10.zip", "bulk history incl. delisted symbols; .CHECKSUM files available"),
 ("bitget_public_time", "https://api.bitget.com/api/v2/public/time", ""),
 ("bitget_usdt_futures_tickers", "https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES", "public REST works"),
]
out = []
for name, url, note in T:
    t = time.time()
    try:
        r = S.get(url, timeout=30); code = r.status_code; n = len(r.content)
    except Exception as e:
        code, n = repr(e)[:80], 0
    out.append(dict(name=name, url=url, status=code, bytes=n, latency_s=round(time.time() - t, 2), ok=(code == 200), note=note, tested_utc=iso(utcnow())))
    print(f"{'OK ' if code == 200 else 'NO '} {code} {name} {out[-1]['latency_s']}s")
os.makedirs(os.path.join(ROOT, "manifest"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "manifest", "source_access.json"), "w"), indent=1)
