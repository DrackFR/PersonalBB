"""FII management reports read by the AI: the FII side of dockpi (KPI / GUID), as market-expectation data.

The documents come from B3 Fundos.NET (sources/fnet.py): "Relatório Gerencial", "Fato Relevante" and "Comunicado ao
Mercado" are PDFs the reader can use; informes and aviso files are structured XML the app already has from CVM and
brapi, so they are only listed. The reading itself is dockpi's: same model call (feature kpi_extract, on the user's
click only), same quote-and-number check, same kv records, plus a FII hint list appended to the system prompt
(vacancy, delinquency, distribution per unit and its guidance, result per unit, accumulated reserve, acquisitions and
sales, unit issues, WAULT, lease reviews, CRI LTV and spread).

dockpi reaches these documents through two small hooks (docs/fiidocs.md): `matches` / `dockpi_documents` / `hint`,
and fnet's host in docviewer.HOSTS.

Which tickers are FIIs: the ticker shape (XXXX11…15) is shared with stock units and ETFs, so the fund must be in the
FII registry: brapi's FII list when there is a token, else CVM's FII monthly report (ISIN BRxxxxCTF). Answers,
negative ones included, are cached in kv `fiidocs:id:<SYM>`; the listing in `fiidocs:list:<SYM>`.
"""
from __future__ import annotations

import json
import re
import time

from . import ai, ai_exposure, config, dockpi, kvcache, store
from .net import SourceError, now_iso
from .sources import brapi_fii, fnet

ID_TTL = 7 * 86400
LIST_TTL = 6 * 3600
MAX_FILINGS = 60

TICKER = re.compile(r"^[A-Z]{4}1[1-5]B?$")

HINT = """

THIS DOCUMENT is from a Brazilian listed real-estate investment fund (FII), usually its monthly management report \
("relatório gerencial"). For it, the rules above change as follows:
- kpis: ALSO return the fund's per-unit and portfolio figures (the income statement restriction does not apply to \
them), with the label in the document's language. Use these keys and labels: physical and financial vacancy (key \
"other", labels "Vacância física" and "Vacância financeira"); delinquency (key "npl", label "Inadimplência"); \
distribution per unit (key "other", label "Rendimento por cota", basis "flow"); result per unit (label "Resultado \
por cota", basis "flow"); accumulated reserve (label "Reserva acumulada"); equity per unit (label "VP por cota"); \
gross leasable area (key "area"); number of properties or CRIs (key "units"); average remaining lease or debt term \
(label "WAULT" or "Prazo médio"); contracts due, under review or adjustment (label as written, e.g. "Contratos a \
revisar"); LTV of the CRIs (label "LTV dos CRIs"); average spread or rate of the CRIs (label "Spread médio"); CRI \
delinquency (key "npl", label "Inadimplência dos CRIs"); unitholders (key "members", label "Cotistas").
- guidance: the distribution guidance ("guidance de rendimento") as metric "Rendimento por cota" with its period and \
range; also any stated expectation for vacancy, results or rents.
- events: property and CRI acquisitions (acquisition) and sales (divestiture), unit issues (financing), new, renewed \
and terminated leases (contract), each with the amount or area when the document states it.
- takeaways: include what the manager expects for the market and the portfolio (rents, vacancy, rates, \
distributions)."""


def _sym(ticker: str) -> str:
    return str(ticker or "").strip().upper()


def fixture_identity(sym: str) -> dict | None:
    row = next((r for r in brapi_fii._FIX if r[0] == sym), None)
    return {"cnpj": "00000000000191", "name": row[1]} if row else None


def _from_brapi(sym: str) -> tuple[bool, dict | None]:
    """(answered, identity) from brapi's FII list; answered False when brapi cannot be asked (no token, offline)."""
    try:
        funds = brapi_fii.fii_list()["fiis"]
    except Exception:  # TokenMissing or SourceError: CVM answers instead
        return False, None
    f = next((x for x in funds if x["symbol"] == sym), None)
    cnpj = "".join(c for c in str((f or {}).get("cnpj") or "") if c.isdigit())
    return True, {"cnpj": cnpj, "name": f.get("name")} if f and len(cnpj) == 14 else None


def _from_cvm(sym: str) -> dict | None:
    """From CVM's FII monthly report; LookupError there means "not a FII", SourceError propagates."""
    from . import cvmfunds
    try:
        d = cvmfunds.fii_detail(sym)
    except (LookupError, ValueError):
        return None
    cnpj = "".join(c for c in d["cnpj"] if c.isdigit())
    return {"cnpj": cnpj, "name": d.get("name")} if len(cnpj) == 14 else None


def identity(ticker: str) -> dict | None:
    """{"cnpj", "name"} of the FII behind a ticker, or None when the ticker is not a FII. SourceError when neither
    registry can be read."""
    sym = _sym(ticker)
    if not TICKER.match(sym):
        return None
    if config.MODE == "fixtures":
        return fixture_identity(sym)
    key = f"fiidocs:id:{sym}"
    quiet = ai_exposure.history_free()
    if not quiet:
        try:
            hit = json.loads(store.kv_get(key) or "null")
        except ValueError:
            hit = None
        if hit and time.time() - hit["epoch"] < ID_TTL:
            return hit["id"]
    answered, out = _from_brapi(sym)
    if not answered:
        out = _from_cvm(sym)
    if not quiet:
        store.kv_set(key, json.dumps({"epoch": time.time(), "id": out}))
    return out


def matches(ticker: str) -> bool:
    """dockpi hook: is this ticker a FII? Never raises (an unreadable registry means "no": dockpi's own path runs)."""
    try:
        return identity(ticker) is not None
    except SourceError:
        return False


def hint(ticker: str) -> str:
    """dockpi hook: the text appended to the system prompt for a FII ("" for anything else)."""
    return HINT if matches(ticker) else ""


# ------------------------------------------------------------------ documents

def doc_kind(d: dict) -> str | None:
    """dockpi's kinds for the readable documents: the management report is the "release" of a fund."""
    low = dockpi._squash(f"{d.get('category')} {d.get('type')}")
    if "relatorio gerencial" in low:
        return "release"
    if "fato relevante" in low or "comunicado ao mercado" in low:
        return "event"
    return None


def _title(d: dict) -> str:
    parts = [d["type"] or d["category"], d["species"] or None, d["reference"]]
    return " · ".join(p for p in parts if p)[:200]


def fixture_listing() -> list[dict]:
    """Synthetic fnet rows (parsed like live ones)."""
    def r(i, cat, typ, ref, delivered):
        return {"id": i, "categoriaDocumento": cat, "tipoDocumento": typ, "dataReferencia": ref, "dataEntrega": delivered,
                "status": "AC", "descricaoFundo": "FII DEMONSTRAÇÃO (fictício)"}
    return fnet.parse_listing({"data": [
        r(3, "Relatórios", "Relatório Gerencial", "31/10/2026", "10/11/2026 19:00"),
        r(2, "Fato Relevante", "", "05/11/2026", "05/11/2026 18:00"),
        r(1, "Informes Periódicos", "Informe Mensal Estruturado", "10/2026", "13/11/2026 19:55")]})


def filings(ticker: str, force: bool = False) -> dict:
    """{"fund": {cnpj, name}, "items": [every current fnet filing], "stale"}. LookupError when not a FII."""
    sym = _sym(ticker)
    who = identity(sym)
    if not who:
        raise LookupError(f"{sym}: não é um FII conhecido / {sym}: not a known FII")
    if config.MODE == "fixtures":
        return {"fund": who, "items": fixture_listing(), "stale": False, "fetched_at": "2026-11-10T12:00:00+00:00"}
    if ai_exposure.history_free():  # leaves no trace of which funds were opened
        return {"fund": who, "items": fnet.listing(who["cnpj"]), "stale": False, "fetched_at": now_iso()}
    items, at, stale = kvcache.cached(f"fiidocs:list:{sym}", 0 if force else LIST_TTL, lambda: fnet.listing(who["cnpj"]))
    return {"fund": who, "items": items, "stale": stale, "fetched_at": at}


def _readable(items: list[dict]) -> list[dict]:
    out = []
    for d in items:
        kind = doc_kind(d)
        if kind:
            out.append({"url": d["url"], "date": (d["delivered"] or "")[:10], "reference": d["reference"],
                        "title": _title(d), "kind": kind, "source": fnet.SOURCE})
    return out[:dockpi.MAX_DOCS]


def fii_documents(ticker: str) -> list[dict]:
    """The FII's documents worth reading, newest first, in dockpi's shape:
    [{url, date, reference, title, kind ("release" = management report | "event"), source}]."""
    return _readable(filings(ticker)["items"])


def dockpi_documents(ticker: str) -> dict:
    """dockpi hook: the same {security, items} dockpi.documents returns for a company."""
    got = filings(ticker)
    sym = _sym(ticker)
    return {"security": {"ticker": sym, "name": got["fund"].get("name") or sym, "kind": "FII"},
            "items": _readable(got["items"])}


# ------------------------------------------------------------------ view and reading

def view(ticker: str, force: bool = False) -> dict:
    """Documents, the other filings, what was already read and the state of the AI layer. Never calls the model."""
    sym = _sym(ticker)
    if not TICKER.match(sym):
        raise ValueError(f"{sym} não parece um ticker de FII (ex.: HGLG11) / {sym} does not look like a FII ticker (e.g. HGLG11)")
    got = filings(sym, force)
    items = _readable(got["items"])
    recs = dockpi.records(sym)
    by_url = {r["url"]: r for r in recs}
    documents = []
    for d in items:
        r = by_url.get(d["url"])
        documents.append({**d, "read": bool(r), **({"kept": r["kept"], "dropped": r["dropped"], "at": r["at"],
                                                    "model": r.get("model"), "cost": r.get("cost")} if r else {})})
    other = [{"url": d["url"], "title": _title(d), "date": (d["delivered"] or "")[:10], "reference": d["reference"],
              "category": d["category"]} for d in got["items"] if not doc_kind(d)][:MAX_FILINGS]
    return {"ticker": sym, "security": {"ticker": sym, "name": got["fund"].get("name"), "cnpj": got["fund"]["cnpj"]},
            "documents": documents, "filings": other, **dockpi.merged(recs), "readings": len(recs),
            "ai": dockpi.ai_state(sym, dockpi.latest(items)), "note": ai.NOTE_AI if recs else None,
            "source": fnet.SOURCE, "fetched_at": got["fetched_at"], "stale": got["stale"],
            "fixture": config.MODE == "fixtures"}


def read(ticker: str, url: str | None = None, force: bool = False) -> dict:
    """Read one document of the fund with the AI (the newest management report without url): dockpi.read."""
    sym = _sym(ticker)
    if config.MODE == "fixtures":
        return {"disabled": "modo fixtures / fixtures mode"}
    if not identity(sym):
        raise LookupError(f"{sym}: não é um FII conhecido / {sym}: not a known FII")
    return dockpi.read(sym, url=url, force=force)


# ------------------------------------------------------------------ routes

def h_view(q, symbol):
    """An FII's Fundos.NET documents (management reports, material facts) and what the AI already read in them."""
    return view(symbol, force=q.get("refresh") == "1")


def h_read(body, symbol):
    """Read one FII document with the AI (user's key, daily ceiling). Body: {url?, refresh?}."""
    body = body or {}
    return read(symbol, url=(str(body["url"]).strip() if body.get("url") else None), force=bool(body.get("refresh")))


ROUTES_GET = [(r"^/api/fiidocs/([A-Za-z0-9]{5,7})$", h_view)]
ROUTES_POST = [(r"^/api/fiidocs/([A-Za-z0-9]{5,7})/read$", h_read)]
