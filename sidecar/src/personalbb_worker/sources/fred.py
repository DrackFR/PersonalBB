"""FRED (St. Louis Fed) series; requires a free API key in FRED_API_KEY."""

import time
import urllib.parse
from datetime import date, timedelta

from .. import config, store
from ..net import SourceError, get_json, now_iso

SOURCE = "FRED"
TTL = 6 * 3600

CATALOG = {
    "FEDFUNDS": ("Fed funds efetiva", "%"),
    "DGS2": ("Treasury 2Y", "%"),
    "DGS10": ("Treasury 10Y", "%"),
    "T10Y2Y": ("10Y-2Y", "pp"),
    "CPIAUCSL": ("CPI (índice)", "1982-84=100"),
    "UNRATE": ("Desemprego", "%"),
    "DTWEXBGS": ("Dólar amplo (DXY-like)", "índice"),
    "VIXCLS": ("VIX", "pts"),
}
MACRO_US = list(CATALOG)


def series(series_id: str, years: int = 5) -> dict:
    if not config.FRED_API_KEY:
        raise SourceError(SOURCE, "FRED_API_KEY not set — get a free key at fred.stlouisfed.org and set it in the worker environment")
    key = store.kv_get(f"fred:{series_id}")
    stale, error = False, None
    if not key or time.time() - float(key.split("|")[0]) > TTL:
        start = (date.today() - timedelta(days=365 * years)).isoformat()
        params = urllib.parse.urlencode({"series_id": series_id, "api_key": config.FRED_API_KEY,
                                         "file_type": "json", "observation_start": start})
        try:
            data = get_json(f"https://api.stlouisfed.org/fred/series/observations?{params}", SOURCE)
            ingested = now_iso()
            obs = [(f"FRED:{series_id}", o["date"], float(o["value"]) if o["value"] not in (".", "") else None,
                    SOURCE, ingested) for o in data.get("observations", [])]
            conn = store.db()
            conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)", obs)
            conn.commit()
            store.kv_set(f"fred:{series_id}", f"{time.time()}|{ingested}")
        except Exception as e:
            stale, error = True, str(e)
    key = store.kv_get(f"fred:{series_id}")
    obs = store.rows("SELECT date, value FROM macro_obs WHERE series=? ORDER BY date", (f"FRED:{series_id}",))
    label, unit = CATALOG.get(series_id, (series_id, ""))
    return {"id": f"FRED:{series_id}", "label": label, "unit": unit, "obs": obs, "source": SOURCE,
            "ingested_at": key.split("|")[1] if key else None, "stale": stale, "error": error}
