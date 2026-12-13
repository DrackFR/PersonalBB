"""DDIS HIST: how a company's debt has been distributed over time (docs/ddishist.md).

GET /api/ddis-hist/<ticker>

* Brazil (B3 tickers): CVM ITR/DFP balance sheets, quarter by quarter: loans, financing and debentures due within one
  year (2.01.04) and after it (2.02.01), the debentures and lease parts inside them, cash and financial investments
  (1.01.01 + 1.01.02). Leases booked outside 2.01.04/2.02.01 are not included.
* United States: SEC XBRL company facts (10-K): long-term debt maturing in each of the next five years and after, as
  reported at each fiscal year end.

Computed: total debt, share due within one year, net debt, share of each maturity bucket. Values are in the filing's
currency, millions. Missing values stay null (never 0). Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

import re
from datetime import date

from . import config, fixtures
from .net import SourceError

_B3 = re.compile(r"^[A-Z]{4}[0-9]{1,2}[A-Z]?$")
QUARTERS = 12
US_BUCKETS = (
    ("y1", "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths"),
    ("y2", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo"),
    ("y3", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree"),
    ("y4", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour"),
    ("y5", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive"),
    ("after", "LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive"),
)
CVM_PAGE = "https://dados.cvm.gov.br/dataset/cia_aberta-doc-itr"


def _pct(a, b) -> float | None:
    return None if a is None or not b else round(a / b * 100, 1)


def br_rows(bpp: dict, bpa: dict | None) -> list[dict]:
    """One row per balance-sheet column of cvm.periods() (oldest first), in millions."""
    scale = 1000.0 if str(bpp.get("escala") or "").upper().startswith("MIL") else 1_000_000.0
    rows = {r["code"]: r for r in bpp.get("rows") or []}
    cash_rows = {r["code"]: r for r in (bpa or {}).get("rows") or []}
    out = []
    for col in reversed(bpp.get("columns") or []):
        def value(code: str, table=rows):
            v = (table.get(code) or {}).get("values", {}).get(col)
            return None if v is None else round(v / scale, 1)

        def part(parent: str, word: str):
            vals = [value(c) for c, r in rows.items()
                    if c.startswith(parent + ".") and c.count(".") == 3 and word in str(r.get("label", "")).lower()]
            vals = [v for v in vals if v is not None]
            return round(sum(vals), 1) if vals else None

        st, lt = value("2.01.04"), value("2.02.01")
        if st is None and lt is None:
            continue
        total = None if st is None or lt is None else round(st + lt, 1)
        cash = [value(c, cash_rows) for c in ("1.01.01", "1.01.02")]
        cash = round(sum(v for v in cash if v is not None), 1) if any(v is not None for v in cash) else None
        debentures = [v for v in (part("2.01.04", "deb"), part("2.02.01", "deb")) if v is not None]
        leases = [v for v in (part("2.01.04", "arrendamento"), part("2.02.01", "arrendamento")) if v is not None]
        out.append({"label": col.split("|")[0], "end": col.split("|")[2], "st": st, "lt": lt, "total": total,
                    "st_share": _pct(st, total), "debentures": round(sum(debentures), 1) if debentures else None,
                    "leases": round(sum(leases), 1) if leases else None, "cash": cash,
                    "net_debt": None if total is None or cash is None else round(total - cash, 1)})
    return out


def us_rows(facts: dict) -> list[dict]:
    """Maturity ladder per fiscal year end (USD millions) from the 10-K values of a companyfacts document."""
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    by_end: dict[str, dict] = {}
    filed: dict[tuple, str] = {}
    for key, concept in US_BUCKETS:
        for v in ((gaap.get(concept) or {}).get("units") or {}).get("USD") or []:
            if not str(v.get("form") or "").startswith("10-K") or v.get("val") is None:
                continue
            end = v["end"]
            if v.get("filed", "") >= filed.get((end, key), ""):  # the latest filing restates
                filed[(end, key)] = v.get("filed", "")
                by_end.setdefault(end, {})[key] = round(v["val"] / 1e6, 1)
    out = []
    for end in sorted(by_end):
        b = by_end[end]
        if "y1" not in b:  # interim or partial tagging
            continue
        total = round(sum(b.values()), 1)
        out.append({"label": f"FY {end[:4]}", "end": end, **{k: b.get(k) for k, _ in US_BUCKETS}, "total": total,
                    "st_share": _pct(b.get("y1"), total), "complete": len(b) == len(US_BUCKETS)})
    return out[-10:]


def _br(ticker: str) -> dict:
    from . import app  # lazy: app imports the route modules
    from .sources import cvm
    sec = app.resolve(ticker)
    app._need_cvm(sec)
    year = date.today().year
    bpp = cvm.periods(sec["cd_cvm"], "ITR", "BPP", year, QUARTERS, 4)
    bpa = cvm.periods(sec["cd_cvm"], "ITR", "BPA", year, QUARTERS, 3)
    rows = br_rows(bpp, bpa)
    if not rows:
        raise LookupError(f"{ticker}: sem empréstimos no balanço CVM / no loan lines in the CVM balance sheet")
    meta = bpp.get("meta") or {}
    return {"market": "BR", "name": sec.get("name"), "currency": "BRL", "rows": rows, "source": "CVM (ITR/DFP)",
            "url": CVM_PAGE, "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale"))}


def _us(ticker: str) -> dict:
    from .sources import edgar
    sec = edgar.lookup(ticker)
    if not sec:
        raise LookupError(f"{ticker}: não encontrado na SEC (configure o agente SEC em Ajustes) / not found at the SEC "
                          "(set the SEC user agent in Settings)")
    facts, meta = edgar.companyfacts(sec["cik"])
    rows = us_rows(facts)
    if not rows:
        raise LookupError(f"{ticker}: o 10-K não traz a escada de vencimentos em XBRL / the 10-K has no XBRL maturity ladder")
    return {"market": "US", "name": sec.get("name"), "currency": "USD", "rows": rows, "source": "SEC XBRL (10-K)",
            "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={sec['cik']:010d}&type=10-K",
            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale"))}


def _fixture(ticker: str) -> dict:
    br = bool(_B3.match(ticker))
    rows = []
    for i in range(8):
        y, q = 2029 + i // 4, i % 4 + 1
        if br:
            st, lt = 1000.0 + 40 * i, 6000.0 - 90 * i
            rows.append({"label": f"{q}T{str(y)[2:]}", "end": f"{y}-{q * 3:02d}-30", "st": st, "lt": lt, "total": st + lt,
                         "st_share": _pct(st, st + lt), "debentures": 2000.0, "leases": None, "cash": 1500.0,
                         "net_debt": st + lt - 1500.0})
        elif q == 4:
            b = {"y1": 900.0 + i, "y2": 800.0, "y3": 700.0, "y4": 600.0, "y5": 500.0, "after": 3000.0}
            total = round(sum(b.values()), 1)
            rows.append({"label": f"FY {y}", "end": f"{y}-12-31", **b, "total": total, "st_share": _pct(b["y1"], total),
                         "complete": True})
    return {"market": "BR" if br else "US", "name": ticker, "currency": "BRL" if br else "USD", "rows": rows,
            "source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False}


def h_history(q, ticker):
    t = ticker.upper()
    for suffix in (".US", ".BZ", ".SA"):  # the market suffix the terminal puts after a security
        t = t.removesuffix(suffix)
    if config.MODE == "fixtures":
        data = _fixture(t)
    else:
        try:
            data = _br(t) if _B3.match(t) else _us(t)
        except (KeyError, ValueError) as e:
            raise SourceError("DDIS", str(e)) from e
    return {"ticker": t, "unit": "millions", **data, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/ddis-hist/([A-Za-z0-9.\-]+)$", h_history)]
