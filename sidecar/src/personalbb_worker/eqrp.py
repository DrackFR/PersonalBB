"""EQRP: equity risk premium by country and the implied US premium over time (docs/eqrp.md).

GET /api/eqrp   Damodaran's country table (total equity risk premium, country risk premium, rating, default spread)
                and the implied S&P 500 premium at each year end since 1960 (sources/damodaran_erp.py).

These are one analyst's model estimates, published once or twice a year; `implied_as_of` is the year end of the last
implied premium. The average and the percentile of the current implied premium are computed here. Nothing is
estimated for a country the file does not carry. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

from . import config, countryref, fixtures
from .net import SourceError
from .sources import damodaran_erp

NOTE = ("Estimativas de Aswath Damodaran (NYU Stern), atualizadas 1–2 vezes por ano: não são cotações. / "
        "Aswath Damodaran's estimates (NYU Stern), updated once or twice a year: not market quotes.")


def _fixture_country() -> dict:
    rows = [{"country": c["en"], "region": "FIXTURE", "rating": "Baa1", "default_spread": round(0.4 * (i % 7), 2),
             "erp": round(4.2 + 0.55 * (i % 7), 2), "crp": round(0.55 * (i % 7), 2), "cds": None}
            for i, c in enumerate(countryref.COUNTRIES.values()) if c["iso2"] != "XM"]
    return {"mature_erp": 4.2, "us_erp": 4.4, "rows": rows}


def _fixture_history() -> list[dict]:
    return [{"year": y, "earnings_yield": 4.0 + (y % 5) / 5, "dividend_yield": 1.5, "sp500": 1000.0 + 100 * (y - 2000),
             "tbond": 3.0 + (y % 3) / 2, "erp": round(4.0 + (y % 7) / 4, 2)} for y in range(2000, 2030)]


def countries_table() -> tuple[dict | None, dict]:
    """(parsed country sheet with an `iso2` per matched row, meta); (None, meta with error) when it cannot be read."""
    try:
        if config.MODE == "fixtures":
            data, meta = _fixture_country(), {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False}
        else:
            data, ingested, stale = damodaran_erp.country_erp()
            meta = {"source": damodaran_erp.SOURCE, "url": damodaran_erp.PAGE, "ingested_at": ingested, "stale": stale}
    except (SourceError, ValueError, KeyError, OSError) as e:
        return None, {"source": damodaran_erp.SOURCE, "url": damodaran_erp.PAGE, "ingested_at": None, "stale": True,
                      "error": str(e)}
    return {**data, "rows": [{**r, "iso2": countryref.resolve(r["country"])} for r in data["rows"]]}, meta


def by_iso2(table: dict | None) -> dict[str, dict]:
    return {r["iso2"]: r for r in (table or {}).get("rows", []) if r.get("iso2")}


def summary(history: list[dict]) -> dict:
    """Latest implied premium against its own history (mean and percentile computed)."""
    values = [(r["year"], r["erp"]) for r in history if r.get("erp") is not None]
    if not values:
        return {"year": None, "erp": None, "mean": None, "percentile": None, "since": None}
    year, last = values[-1]
    return {"year": year, "erp": last, "since": values[0][0], "mean": round(sum(v for _, v in values) / len(values), 2),
            "percentile": round(100 * sum(1 for _, v in values if v <= last) / len(values), 1)}


def h_eqrp(q):
    table, meta = countries_table()
    try:
        if config.MODE == "fixtures":
            history, hmeta = _fixture_history(), {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False}
        else:
            history, ingested, stale = damodaran_erp.implied_history()
            hmeta = {"source": damodaran_erp.SOURCE, "url": damodaran_erp.HISTORY_URL, "ingested_at": ingested, "stale": stale}
    except (SourceError, ValueError, KeyError) as e:
        history, hmeta = [], {"source": damodaran_erp.SOURCE, "url": damodaran_erp.HISTORY_URL, "ingested_at": None,
                              "stale": True, "error": str(e)}
    if table is None and not history:
        raise SourceError(damodaran_erp.SOURCE, meta.get("error") or hmeta.get("error") or "sem dados / no data")
    info = summary(history)
    return {"implied": history, "summary": info, "implied_as_of": f"{info['year']}-12-31" if info["year"] else None,
            "mature_erp": (table or {}).get("mature_erp"), "us_erp": (table or {}).get("us_erp"),
            "countries": sorted((table or {}).get("rows", []), key=lambda r: r["country"]),
            "sources": {"countries": meta, "implied": hmeta}, "note": NOTE, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/eqrp$", h_eqrp)]
