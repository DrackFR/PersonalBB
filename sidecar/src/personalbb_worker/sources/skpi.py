"""SERIES/ECON provider for Brazilian regulator sector KPIs: SKPI:<id>.

Exposes every KPI series from sectorkpi.py (SUSEP, ANAC, ANS, ANATEL, ANP E&P, CONAB) under the globalseries
contract (SOURCE, PREFIX, KEY, EXAMPLES, series, search, test), so any KPI can be charted in SERIES/CALC or
discovered from ECON search without duplicating fetches.
"""

from __future__ import annotations

from datetime import date, timedelta

SOURCE = "Reguladores BR (SKPI)"
PREFIX = "SKPI"
KEY = None
EXAMPLES = [
    ("SKPI:ANAC.AZUL4.RPK", "Azul (AZUL4) — RPK mensal (ANAC)", "Azul (AZUL4) — monthly RPK (ANAC)"),
    ("SKPI:SUSEP.BBSE3.LOSS_RATIO", "BB Seguridade (BBSE3) — sinistralidade (SUSEP)", "BB Seguridade (BBSE3) — loss ratio (SUSEP)"),
    ("SKPI:ANATEL.VIVT3.MOBILE", "Vivo (VIVT3) — acessos móveis (ANATEL)", "Vivo (VIVT3) — mobile accesses (ANATEL)"),
    ("SKPI:ANP.PETR4.TOTAL_BOED", "Petrobras (PETR4) — produção óleo+gás (ANP)", "Petrobras (PETR4) — oil+gas production (ANP)"),
    ("SKPI:ANS.HAPV3.MEDICAL", "Hapvida (HAPV3) — beneficiários médicos (ANS)", "Hapvida (HAPV3) — medical beneficiaries (ANS)"),
    ("SKPI:CONAB.SOJA.PRODUCTION", "CONAB — produção brasileira de soja", "CONAB — Brazil soybean production"),
]


def series(code: str, years: int = 5) -> dict:
    from .. import sectorkpi
    raw_id = code.strip().upper()
    if raw_id.startswith("SKPI:"):
        raw_id = raw_id[5:]
    res = sectorkpi.get_series(raw_id)
    start = (date.today() - timedelta(days=int(365.25 * max(1, years)))).isoformat()
    obs = [o for o in res.get("obs", []) if (o.get("date") or "") >= start]
    return {
        "id": f"{PREFIX}:{raw_id}",
        "label": res["label"],
        "unit": res.get("unit", ""),
        "freq": res.get("freq", "M"),
        "obs": obs,
        "source": res.get("source") or SOURCE,
        "url": res.get("url"),
        "ingested_at": res.get("ingested_at"),
        "stale": bool(res.get("stale", False)),
        "error": res.get("error"),
    }


def search(text: str, limit: int = 12) -> list[dict]:
    from .. import sectorkpi
    q = (text or "").strip().lower()
    out = []
    for item in sectorkpi.series_catalogue():
        hay = f"{item['id']} {item['ticker']} {item['sector']} {item['source']} {item['label'][0]} {item['label'][1]}".lower()
        if q and not all(tok in hay for tok in q.split()):
            continue
        out.append({
            "id": f"{PREFIX}:{item['id']}",
            "code": item["id"],
            "name": f"{item['label'][0]} ({item['source']})",
            "source": item["source"],
            "freq": item["freq"],
            "unit": item["unit"],
            "updated": None,
        })
        if len(out) >= limit:
            break
    return out


def test() -> str:
    from .. import sectorkpi
    cat = sectorkpi.catalogue()
    return f"{len(cat['series'])} séries SKPI · {len(cat['tickers'])} tickers · {len(cat['sources'])} reguladores"
