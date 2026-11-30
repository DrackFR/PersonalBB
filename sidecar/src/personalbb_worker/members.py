"""MEMB: index members and weights from B3's "carteira do dia" (theoretical portfolio).

Source: sistemaswebb3-listados.b3.com.br/indexProxy/indexCall/GetPortfolioDay/<base64 json>, the
endpoint behind the B3 index pages. With segment "2" each row also carries the B3 sector
classification ("Setor / Subsetor"), so one call gives ticker, name, share type, theoretical
quantity, weight (% of the portfolio, B3's own figure, three decimals) and sector. B3 publishes
the portfolio of the day (weights move with prices; quantities change at the quadrimestral
rebalances and on corporate events); results are cached for a few hours in the kv table and
served stale if B3 is unreachable.

`weights(index)` -> {ticker: weight fraction} is the helper other modules import (attribution).
Routes are exposed via ROUTES_GET for app.py to mount.
"""

import base64
import json
import time
from datetime import datetime

from . import store
from .kvcache import cached
from .net import SourceError, get_json, now_iso

SOURCE = "B3"
URL = "https://sistemaswebb3-listados.b3.com.br/indexProxy/indexCall/GetPortfolioDay/"
TTL = 6 * 3600
PAGE = 120

# Index codes verified against the endpoint (2026-10-28) -> name.
INDEXES = {
    "IBOV": "Ibovespa", "IBXX": "IBrX 100", "IBXL": "IBrX 50", "IBRA": "IBrA (Brasil Amplo)", "SMLL": "Small Cap",
    "MLCX": "MidLarge Cap", "IDIV": "Dividendos (IDIV)", "IVBX": "Valor (IVBX-2)", "IGCX": "Governança Corporativa (IGC)",
    "IGCT": "Governança Corporativa Trade (IGCT)", "IGNM": "Governança Novo Mercado (IGC-NM)", "ITAG": "Tag Along (ITAG)",
    "ICO2": "Carbono Eficiente (ICO2)", "ISEE": "Sustentabilidade Empresarial (ISE)", "IFNC": "Financeiro (IFNC)",
    "IMAT": "Materiais Básicos (IMAT)", "INDX": "Industrial (INDX)", "ICON": "Consumo (ICON)", "IEEX": "Energia Elétrica (IEE)",
    "UTIL": "Utilidade Pública (UTIL)", "IMOB": "Imobiliário (IMOB)", "IFIX": "Fundos Imobiliários (IFIX)",
    "AGFS": "Agronegócio (IAGRO)", "BDRX": "BDRs (BDRX)",
}
ALIASES = {"IBOVESPA": "IBOV", "IBRX": "IBXX", "IBRX100": "IBXX", "IBX100": "IBXX", "IBRX50": "IBXL", "IBX50": "IBXL",
           "SMALL": "SMLL", "SMALLCAP": "SMLL", "ISE": "ISEE", "IEE": "IEEX", "IGC": "IGCX", "IAGRO": "AGFS", "BOVA": "IBOV"}


def code(index: str) -> str:
    c = (index or "IBOV").upper().replace("-", "").replace(" ", "").lstrip("^")
    c = ALIASES.get(c, c)
    if c not in INDEXES:
        raise ValueError(f"índice desconhecido: {index} — use um de {', '.join(INDEXES)} / unknown index: {index} — use one of {', '.join(INDEXES)}")
    return c


def _num(s) -> float | None:
    """B3 pt-BR numbers: "4.043.349.180" -> 4043349180, "2,559" -> 2.559."""
    if s is None or str(s).strip() == "":
        return None
    try:
        return float(str(s).strip().replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _date(s: str | None) -> str | None:
    for fmt in ("%d/%m/%y", "%d/%m/%Y"):
        try:
            return datetime.strptime((s or "").strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _url(idx: str, page: int) -> str:
    q = {"language": "pt-br", "pageNumber": page, "pageSize": PAGE, "index": idx, "segment": "2"}
    return URL + base64.b64encode(json.dumps(q, separators=(",", ":")).encode()).decode()


def fetch(idx: str) -> dict:
    """All pages of the portfolio of the day (raw B3 header + results)."""
    first = get_json(_url(idx, 1), SOURCE)
    results = list(first.get("results") or [])
    pages = int((first.get("page") or {}).get("totalPages") or 1)
    for p in range(2, min(pages, 10) + 1):
        results += get_json(_url(idx, p), SOURCE).get("results") or []
    if not results:
        raise SourceError(SOURCE, f"carteira de {idx} vazia / {idx} portfolio is empty")
    return {"header": first.get("header") or {}, "results": results}


def parse(idx: str, raw: dict) -> dict:
    """Rows sorted by weight (fractions, 0.02559 = 2.559%) plus a by-sector table."""
    rows = []
    for r in raw["results"]:
        seg = (r.get("segment") or "").strip()
        sector, _, sub = seg.partition("/")
        w = _num(r.get("part"))
        rows.append({"ticker": (r.get("cod") or "").strip().upper(), "name": (r.get("asset") or "").strip(),
                     "type": " ".join((r.get("type") or "").split()), "qty": _num(r.get("theoricalQty")),
                     "weight": w / 100 if w is not None else None, "sector": sector.strip() or None,
                     "subsector": sub.strip() or None, "segment": seg or None})
    rows.sort(key=lambda r: (r["weight"] is None, -(r["weight"] or 0), r["ticker"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    sectors: dict[str, dict] = {}
    for r in rows:
        s = sectors.setdefault(r["sector"] or "—", {"sector": r["sector"] or "—", "weight": 0.0, "count": 0})
        s["weight"] += r["weight"] or 0
        s["count"] += 1
    h = raw.get("header") or {}
    total = sum(r["weight"] or 0 for r in rows)
    top10 = sum(r["weight"] or 0 for r in rows[:10])
    return {"index": idx, "name": INDEXES.get(idx, idx), "date": _date(h.get("date")), "count": len(rows), "rows": rows,
            "sectors": sorted(sectors.values(), key=lambda s: -s["weight"]),
            "total_weight": total, "top10_weight": top10, "reductor": _num(h.get("reductor")),
            "total_qty": _num(h.get("theoricalQty")),
            "hhi": sum((r["weight"] or 0) ** 2 for r in rows) or None}


def members(index: str, force: bool = False, source: str | None = None) -> dict:
    """B3's portfolio of the day; brapi's composition (funds2.index_members: the tracking ETF's monthly CDA,
    approximated) when B3 fails with nothing cached, or first with source="brapi". Same shape either way, plus
    source_used ("b3" | "brapi" | "fallback") and, after a fallback, the reason."""
    idx = code(index)
    if (source or "").lower() == "brapi":
        from . import brapifirst, funds2
        out = brapifirst.prefer(lambda: funds2.index_members(idx, force), lambda: _b3_members(idx, force),
                                what=f"MEMB {idx}")
        return {**out, "source_used": "brapi" if out["source_used"] == "brapi" else "b3",
                **({"brapi_error": out["brapi_error"]} if out.get("brapi_error") else {})}
    try:
        return {**_b3_members(idx, force), "source_used": "b3"}
    except SourceError as e:
        from . import brapifirst, funds2
        if brapifirst.brapi_ready() is not None:
            raise
        try:
            out = funds2.index_members(idx)
        except Exception:  # noqa: BLE001 — brapi is only the second source here: B3's error is the one to show
            raise e from None
        return {**out, "source_used": "fallback", "b3_error": str(e)}


def _b3_members(idx: str, force: bool = False) -> dict:
    key = f"memb:{idx}"
    data = None
    if force:
        try:
            data, ingested, stale = fetch(idx), now_iso(), False
            store.kv_set(key, json.dumps({"epoch": time.time(), "ingested_at": ingested, "data": data}, ensure_ascii=False))
        except SourceError:
            data = None  # fall back to the cached copy below (served stale)
    if data is None:
        data, ingested, stale = cached(key, TTL, lambda: fetch(idx))
    out = parse(idx, data)
    out.update(source=f"{SOURCE} — carteira do dia ({INDEXES[idx]})", ingested_at=ingested, stale=stale,
               basis=("peso = participação % publicada pela B3 na carteira do dia; quantidade teórica = carteira teórica "
                      "vigente (rebalanceada a cada quadrimestre)"))
    return out


def weights(index: str = "IBOV") -> dict[str, float]:
    """{ticker: weight fraction} of the B3 portfolio of the day (cached)."""
    return {r["ticker"]: r["weight"] for r in members(index)["rows"] if r["weight"] is not None}


# ------------------------------------------------------------------ routes

def h_members(q, index):
    """MEMB: q: refresh=1; source=brapi asks brapi's approximated composition first (B3 then answers on failure)."""
    return members(index, force=q.get("refresh") == "1", source=q.get("source"))


def h_indexes(q):
    return {"items": [{"code": c, "name": n} for c, n in INDEXES.items()]}


ROUTES_GET = [
    (r"^/api/members$", h_indexes),
    (r"^/api/members/([A-Za-z0-9^\-]+)$", h_members),
]
