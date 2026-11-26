"""FRED (St. Louis Fed) series: the API with the free key in FRED_API_KEY, else the public CSV of the series' chart page."""

import time
import urllib.parse
from datetime import date, timedelta

from .. import config, store
from ..net import SourceError, get_bytes, get_json, now_iso

SOURCE = "FRED"
CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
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


def _public(series_id: str, years: int) -> dict:
    """Without a key: the public CSV of the series' chart page (same observations), cached 6 h."""
    from ..kvcache import cached
    from ..macroseries import parse_fred_csv
    start = (date.today() - timedelta(days=365 * years)).isoformat()

    def fetch():
        url = f"{CSV}?{urllib.parse.urlencode({'id': series_id, 'cosd': start})}"
        rows = parse_fred_csv(get_bytes(url, SOURCE, timeout=40).decode("utf-8", "replace"))
        if not rows:
            raise SourceError(SOURCE, f"{series_id}: CSV sem observações / {series_id}: CSV without observations")
        return rows

    rows, ingested, stale = cached(f"fred:csv:{series_id}:{years}", TTL, fetch)
    label, unit = CATALOG.get(series_id, (series_id, ""))
    return {"id": f"FRED:{series_id}", "label": label, "unit": unit, "obs": [{"date": d, "value": v} for d, v in rows],
            "source": "FRED (CSV público, sem chave / public CSV, no key)", "ingested_at": ingested, "stale": stale, "error": None}


def series(series_id: str, years: int = 5) -> dict:
    if not config.FRED_API_KEY:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "FRED indisponível no modo fixtures / FRED is not available in fixtures mode")
        return _public(series_id, years)
    key = store.kv_get(f"fred:{series_id}")  # "epoch|ingested|years fetched"
    parts = key.split("|") if key else []
    stale, error = False, None
    start = (date.today() - timedelta(days=365 * years)).isoformat()
    # Refetch when old, or when a longer window is asked than was fetched (MACRO loads 2 years, SERIES 5Y more).
    if not parts or time.time() - float(parts[0]) > TTL or (int(parts[2]) if len(parts) > 2 else 0) < years:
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
            store.kv_set(f"fred:{series_id}", f"{time.time()}|{ingested}|{years}")
        except Exception as e:
            stale, error = True, str(e)
    key = store.kv_get(f"fred:{series_id}")
    obs = store.rows("SELECT date, value FROM macro_obs WHERE series=? AND date>=? ORDER BY date", (f"FRED:{series_id}", start))
    label, unit = CATALOG.get(series_id, (series_id, ""))
    return {"id": f"FRED:{series_id}", "label": label, "unit": unit, "obs": obs, "source": SOURCE,
            "ingested_at": key.split("|")[1] if key else None, "stale": stale, "error": error}
