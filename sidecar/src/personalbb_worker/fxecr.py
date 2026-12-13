"""Emerging-currency forecast table (XLTP XECR): every published forecast of each emerging pair, side by side.

Routes (public data):
  GET /api/fxecr?region=ALL|ASIA|EMEA|LATAM|MIDEAST&date=

Sources are those of fxfc.contributors without the models: bank publications (ING THINK, Scotiabank), surveys (BCB
Focus for USDBRL, BCRA REM for USDARS) and official projections (OECD, IMF; technical assumptions, marked). Each value
keeps its publisher and date; the median is over what exists for that pair and horizon, with the count. A pair with no
published forecast is listed with empty cells."""

from concurrent.futures import ThreadPoolExecutor

from . import config, fxfc, fxrates
from .net import SourceError, now_iso

REGIONS = ("ASIA", "EMEA", "LATAM", "MIDEAST")


def pair_row(pair: str, region: str, d, errors: dict) -> dict:
    b, q = pair[:3], pair[3:]
    hz = fxfc.horizons(d)
    spot = spot_date = None
    try:
        bars = fxfc.bars_to(b, q, d)["bars"]
        if bars:
            spot_date, spot = bars[-1][0], bars[-1][1]
    except (SourceError, LookupError, ValueError) as e:
        errors[f"{pair} spot"] = str(e)
    cs = [c for c in fxfc.contributors(b, q, d, hz, [], errors, models=False) if c["kind"] != "model"]
    got = fxfc.summary(cs, len(hz))
    return {"pair": pair, "region": region, "spot": spot, "spot_date": spot_date, "median": got["median"], "n": got["n"],
            "change": [m / spot - 1 if m and spot else None for m in got["median"]],
            "sources": [{k: c.get(k) for k in ("id", "name", "kind", "date", "values", "url", "source", "stale", "interpolated", "technical")} for c in cs]}


def table(q: dict) -> dict:
    region = (q.get("region") or "ALL").upper()
    if region != "ALL" and region not in REGIONS:
        raise ValueError(f"region: ALL {' '.join(REGIONS)}")
    d = fxrates.as_day(q.get("date"))
    wanted = [(p, r) for r in REGIONS if region in ("ALL", r) for p in fxfc.REGIONS[r]]
    errors: dict[str, str] = {}
    # the first pair fills the shared caches (publications, surveys); the rest run side by side
    rows = [pair_row(*wanted[0], d, errors)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows += list(pool.map(lambda x: pair_row(*x, d, errors), wanted[1:]))
    if not any(r["sources"] for r in rows):
        raise LookupError("; ".join(f"{k}: {v}" for k, v in errors.items()) or "sem previsões publicadas / no published forecasts")
    publications = []
    for x in fxfc._safe("Banks", lambda: fxfc.bank_issues(errors), errors) or []:
        publications.append({k: x.get(k) for k in ("source", "region", "issue", "published", "url", "title", "stale", "published_approx")})
    return {"region": region, "date": d.isoformat(), "horizons": fxfc.horizons(d), "rows": rows, "publications": publications,
            "errors": errors, "fetched_at": now_iso(), "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/fxecr$", table)]
ROUTES_POST: list = []
