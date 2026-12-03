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


# ------------------------------------------------------------------ several series at once, no key (econ screens)

META = "https://fred.stlouisfed.org/graph/api/series/"
MAX_IDS = 12  # fredgraph.csv silently drops the 13th id onwards


def parse_graph_payload(data: bytes) -> dict[str, list[tuple[str, float]]]:
    """fredgraph.csv with several ids: a CSV `observation_date,A,B,…` when they share a frequency, else a zip with one
    CSV per frequency (monthly.csv, quarterly.csv, not_applicable.csv …) plus README.txt. Missing cells are skipped."""
    import csv
    import io
    import zipfile
    texts = []
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            texts = [z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.lower().endswith(".csv")]
    else:
        texts = [data.decode("utf-8", "replace")]
    out: dict[str, list[tuple[str, float]]] = {}
    for text in texts:
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or not rows[0] or rows[0][0].strip().lower() not in ("observation_date", "date"):
            continue
        ids = [h.strip() for h in rows[0][1:]]
        for sid in ids:
            out.setdefault(sid, [])
        for row in rows[1:]:
            if not row or len(row[0]) != 10 or row[0][4] != "-":
                continue
            for sid, cell in zip(ids, row[1:]):
                cell = cell.strip()
                if cell in ("", "."):
                    continue
                try:
                    out[sid].append((row[0], float(cell)))
                except ValueError:
                    continue
    return out


def public_many(ids: list[str], start: str | None = None, ttl: float = TTL) -> tuple[dict[str, list[tuple[str, float]]], str, bool]:
    """Observations of several FRED ids without a key: fredgraph.csv in chunks of 12 (one `cosd` per id), cached per
    chunk. Returns ({id: [(date, value)]}, ingested_at of the oldest chunk, stale if any chunk is a stale copy).
    An id FRED does not know comes back as an empty list. Do not send a browser-like User-Agent: Akamai holds it."""
    from ..kvcache import cached
    ids = [i.strip().upper() for i in ids if i and i.strip()]
    if config.MODE == "fixtures":
        raise SourceError(SOURCE, "FRED indisponível no modo fixtures / FRED is not available in fixtures mode")
    out: dict[str, list[tuple[str, float]]] = {}
    ingested_all, stale_any = None, False
    for k in range(0, len(ids), MAX_IDS):
        chunk = ids[k:k + MAX_IDS]
        params = {"id": ",".join(chunk)}
        if start:
            params["cosd"] = ",".join([start] * len(chunk))

        def fetch(params=params, chunk=chunk):
            data = get_bytes(f"{CSV}?{urllib.parse.urlencode(params)}", SOURCE, timeout=60)
            if data[:1] == b"<":
                raise SourceError(SOURCE, f"{','.join(chunk)}: resposta HTML (id inválido?) / HTML answer (unknown id?)")
            got = parse_graph_payload(data)
            if not any(got.values()):
                raise SourceError(SOURCE, f"{','.join(chunk)}: CSV sem observações / CSV without observations")
            return {sid: [[d, v] for d, v in got.get(sid, [])] for sid in chunk}

        got, ingested, stale = cached(f"fred:many:{','.join(chunk)}:{start or ''}", ttl, fetch)
        for sid in chunk:
            out[sid] = [(d, v) for d, v in got.get(sid, [])]
        if ingested and (ingested_all is None or ingested < ingested_all):
            ingested_all = ingested
        stale_any = stale_any or bool(stale)
    return out, ingested_all or now_iso(), stale_any


def meta_many(ids: list[str], ttl: float = 7 * 86400) -> dict[str, dict]:
    """Title, units, frequency, seasonal adjustment, last update and observation range of FRED ids, without a key,
    from the JSON the series' chart page reads (graph/api/series). Ids it does not know are left out."""
    from ..kvcache import cached
    ids = [i.strip().upper() for i in ids if i and i.strip()]
    out: dict[str, dict] = {}
    for k in range(0, len(ids), MAX_IDS):
        chunk = ids[k:k + MAX_IDS]

        def fetch(chunk=chunk):
            data = get_json(f"{META}?{urllib.parse.urlencode({'id': ','.join(chunk)})}", SOURCE, timeout=40)
            found = {}
            for cs in (data or {}).get("chart_series") or []:
                for a in ((cs or {}).get("series_objects") or {}).values():
                    sid = (a or {}).get("series_id")
                    if sid:
                        found[sid] = {"id": sid, "title": a.get("title"), "units": a.get("units"), "units_short": a.get("units_short"),
                                      "freq": a.get("frequency_short"), "frequency": a.get("frequency"), "sa": a.get("season_short"),
                                      "last_updated": a.get("last_updated"), "first": a.get("min_obs_start_date"),
                                      "last": a.get("max_obs_start_date")}
            if not found:
                raise SourceError(SOURCE, f"{','.join(chunk)}: sem metadados / no metadata")
            return found

        try:
            got, _, _ = cached(f"fred:meta:{','.join(chunk)}", ttl, fetch)
        except SourceError:
            if len(chunk) == 1:
                continue
            got = {}
            for sid in chunk:  # one unknown id makes the whole call fail (422): retry one by one
                try:
                    one, _, _ = cached(f"fred:meta:{sid}", ttl, lambda sid=sid: fetch([sid]))
                    got.update(one)
                except SourceError:
                    continue
        out.update(got)
    return out
