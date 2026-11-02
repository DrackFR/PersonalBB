"""Formal employment (CAGED / Novo CAGED) through the BCB SGS series — the Ministry's own microdata are monthly .7z
files on the PDET FTP, with no API, so the BCB copy is used.

SGS 28763 is the stock of formal jobs (CAGED until 2019, Novo CAGED since 2020), one value a month dated on the 1st.
Its month-on-month change is the net hiring balance ("saldo") the Ministry announces. The SGS API does not return the
series title; it was identified from its values matching the announced balances (not verifiable from this build's
network) — the response carries that caveat.
"""

import math
import random
from datetime import date

from .. import config, fixtures
from . import bcb

SOURCE = bcb.SOURCE
CODE = "28763"
LABEL = ("Emprego formal — estoque (CAGED / Novo CAGED)", "Formal employment — stock (CAGED / Novo CAGED)")
NOTE = {"pt": "Estoque de empregos formais da série SGS 28763 do BCB; o saldo é a variação mensal do estoque. O BCB não "
              "publica o título da série pela API: identificada pelos saldos anunciados pelo Ministério do Trabalho.",
        "en": "Formal job stock from BCB SGS series 28763; the balance is the stock's monthly change. The BCB API does not "
              "return the series title: it was identified by matching the Labour Ministry's announced balances."}


def synthetic(first_year: int) -> list[tuple[str, float]]:
    rng = random.Random(28763)
    today = date.today()
    last = today.year * 12 + today.month - 3  # published with about a month's lag: the last month is two back
    out, level = [], 38_000_000.0
    for y in range(first_year, today.year + 1):
        for m in range(1, 13):
            if y * 12 + m - 1 > last:
                return out
            season = -350_000 if m == 12 else 120_000 * math.sin(2 * math.pi * (m - 1) / 12)
            level += 110_000 + season + rng.gauss(0, 60_000)
            out.append((f"{y:04d}-{m:02d}-01", round(level)))
    return out


def stock(years: int) -> dict:
    """{"obs": [(YYYY-MM-01, jobs)], label, provenance}; the BCB fetch keeps serving its last copy when offline."""
    first = date.today().year - years
    if config.MODE == "fixtures":
        return {"obs": synthetic(first), "fixture": True, "error": None,
                "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False}}
    s = bcb.series(CODE, years + 1)
    obs = [(o["date"], o["value"]) for o in s["obs"] if o["value"] is not None]
    return {"obs": obs, "fixture": False, "error": s.get("error"),
            "meta": {"source": SOURCE, "url": s["url"], "fetched_at": s.get("ingested_at"), "stale": bool(s.get("stale"))}}
