"""IFS: industry statistics read by the AI — one operating KPI table across a company's listed industry peers.

Bloomberg's IFS and BI <sector> panels show operating data per industry (stores, fleet, subscribers, capacity…) that
analysts collect by hand. Here the same table is built from the companies' own releases, read once each by the AI
reader of dockpi.py (every number quotes its document, checked word for word there).

Peers: TradingView's industry classification through compfree (compfree.lookup + compfree.find_peers: the same
industry on the same market, falling back to the sector when the industry has fewer than 3 companies; one share class
per company). It covers B3 and US listings alike; IFS accepts only those two markets because dockpi reads only CVM and
SEC documents. find_peers picks the n-1 companies closest in market cap; the company itself is added and the list is
shown largest first (market cap in the market's own currency, so B3 and US lists are never mixed).

Table: only company-wide KPIs (no scope; never the free-label "other" key) that at least MIN_REPORTING companies
report, one column per KPI key and basis (stock / flow / change). Each company keeps its own unit string and its own
definition: nothing is converted; a column total is given only when every company states the same unit string for the
same period, for an additive KPI (units, members, fleet… — never countries, rates, prices or changes). Units by
country (dockpi.countries) ride along per company.

AI spend rule: the model is called only from POST /api/kpisector/read, on the user's click. GET never spends, nothing
runs on a timer. Worst case per click: `max` model calls (default 6, hard cap MAX_CAP = 12), one dockpi.read per peer
with nothing read yet (one "kpi_extract" call each, the cheapest model, within the daily AI ceiling); a peer whose
document has no readable text costs no call. The job stops at the first budget refusal (aibudget.BudgetError) or
consent refusal. One job at a time in the whole worker.

Job state lives in memory and in kv `dockpi:sectorjob` (the dockpi namespace, PERSONAL in ai_exposure): a restarted
worker shows the last job; one still marked running at startup is shown as interrupted.
Contract: docs/kpisector.md.
"""
from __future__ import annotations

import copy
import re
import threading

from . import ai, aibudget, config, dockpi
from .net import SourceError, now_iso

N_DEFAULT = 12
N_CAP = 30
MAX_DEFAULT = 6
MAX_CAP = 12
MIN_REPORTING = 2
JOB_KEY = "dockpi:sectorjob"
# KPIs whose company values can be added into an industry total (never a count of countries, a rate or a price)
ADDITIVE = {"units", "units_opened", "units_closed", "members", "active_users", "employees", "area", "capacity", "volume", "gmv", "tpv",
            "loan_book", "aum", "backlog", "launches", "presales", "fleet", "passengers", "beds", "lives", "students", "capex"}
_B3 = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")

NOTE = ["Valores lidos pela IA nos releases de cada empresa, com a citação conferida no documento. Unidades e definições "
        "são as de cada empresa (uma 'loja' ou um 'cliente' não é igual em todas): nada é convertido, e só há total quando "
        "todas usam a mesma unidade e o mesmo período.",
        "Values read by the AI in each company's releases, with the quote checked in the document. Units and definitions are "
        "each company's own (a 'store' or a 'customer' differs between companies): nothing is converted, and a total is "
        "given only when all use the same unit and period."]

_lock = threading.Lock()
_job: dict | None = None   # this process's current or last job; None until one starts here


def _spawn(fn) -> None:
    """Runs the job in its own thread (tests replace this to run it inline or not at all)."""
    threading.Thread(target=fn, daemon=True, name="kpisector").start()


# ------------------------------------------------------------------ ids and peers

def canonical(raw: str) -> str:
    """'petr4' -> 'PETR4'; 'aapl' or 'AAPL US' -> 'AAPL.US'. Only B3 and US listings (dockpi reads CVM and SEC)."""
    from . import compfree
    sec = compfree.canonical(str(raw or ""), us=True)
    if not (_B3.match(sec) or sec.endswith(".US")):
        raise ValueError("IFS cobre ações da B3 e dos EUA / IFS covers B3 and US stocks")
    return sec


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def peers(ticker: str, n: int = N_DEFAULT) -> dict:
    """{ticker, industry, level, sector, currency, source, as_of, peers: [{ticker, name, mcap, currency, self}]}: the
    company and up to n-1 listed companies of its TradingView industry (same market), largest market cap first."""
    from . import compfree
    from .sources import tradingview_scanner as tvs
    sec = canonical(ticker)
    n = max(1, min(int(n), N_CAP))
    me, _, _ = compfree.lookup([sec])
    if sec not in me:
        raise LookupError(f"{sec}: não encontrado no TradingView / not found on TradingView")
    row = me[sec]
    out = {"ticker": sec, "industry": row.get("industry"), "level": "industry", "sector": row.get("sector"), "currency": row.get("currency"),
           "source": tvs.SOURCE, "as_of": None, "errors": []}
    ids: list[str] = []
    if n > 1:
        try:
            ids, info = compfree.find_peers(sec, row, n - 1, "industry", "market")
            out.update(industry=info.get("sector") or out["industry"], level=info.get("level") or "industry", as_of=info.get("list_ingested_at"))
        except LookupError as e:
            out["errors"].append(str(e))
    rows = compfree.lookup(ids)[0] if ids else {}
    lst = [{"ticker": sec, "name": row.get("description") or row.get("name"), "mcap": _f(row.get("market_cap_basic")), "currency": row.get("currency"), "self": True}]
    for pid in ids:
        r = rows.get(pid) or {}
        lst.append({"ticker": pid, "name": r.get("description") or r.get("name"), "mcap": _f(r.get("market_cap_basic")),
                    "currency": r.get("currency"), "self": False})
    lst.sort(key=lambda p: (-(p["mcap"] or 0), p["ticker"]))
    out["peers"] = lst
    return out


# ------------------------------------------------------------------ the comparison table

def company_values(recs: list[dict]) -> tuple[dict, list[dict]]:
    """({'<key>|<basis>': cell}, units by country) of one company from its stored readings: company-wide KPIs only, the
    newest period of each key and basis (the first of merged's order on a tie)."""
    m = dockpi.merged(recs)
    vals: dict[str, dict] = {}
    for k in m["kpis"]:
        if k["scope"] or k["key"] == "other":
            continue
        cid = f"{k['key']}|{k['basis']}"
        cur = vals.get(cid)
        if cur is None or dockpi._period_key(k["period"]) > dockpi._period_key(cur["period"]):
            vals[cid] = {"value": k["value"], "unit": k.get("unit"), "period": k["period"], "label": k["label"], "quote": k["quote"],
                         "source": k["source"], "via": k.get("via", "text"), **{f: k[f] for f in ("page", "figure", "checked") if f in k}}
    ctry = [{"name": c["name"], "units": c.get("units"), "period": c.get("period"), "new": bool(c.get("new"))}
            for c in dockpi.countries(m) if c.get("units") is not None or c.get("new")]
    return vals, ctry


def build_table(companies: list[tuple[dict, list[dict]]]) -> dict:
    """{keys, rows}: one row per company (in the order given), one column per KPI key and basis that at least
    MIN_REPORTING companies report. companies: [(peer row {ticker, name}, its dockpi records)]."""
    rows, counts = [], {}
    for p, recs in companies:
        vals, ctry = company_values(recs) if recs else ({}, [])
        for cid in vals:
            counts[cid] = counts.get(cid, 0) + 1
        rows.append({"ticker": p["ticker"], "name": p.get("name"), "values": vals, "countries": ctry})
    order = {k: i for i, k in enumerate(dockpi.KPI_KEYS)}
    cols = sorted((c for c, n in counts.items() if n >= MIN_REPORTING),
                  key=lambda c: (order[c.split("|")[0]], dockpi.BASES.index(c.split("|")[1])))
    keys = []
    for cid in cols:
        key, basis = cid.split("|")
        cells = [r["values"][cid] for r in rows if cid in r["values"]]
        units = {(c["unit"] or "").strip() for c in cells}
        periods = {c["period"] for c in cells}
        same = len(units) == 1 and "" not in units
        total = (sum(c["value"] for c in cells)
                 if same and key in ADDITIVE and basis != "change" and len(periods) == 1 and None not in periods else None)
        keys.append({"id": cid, "key": key, "label": list(dockpi.KPI_KEYS[key]), "basis": basis,
                     "unit": cells[0]["unit"] if same else None, "same_unit": same, "companies": len(cells),
                     "period": next(iter(periods)) if len(periods) == 1 else None, "total": total})
    for r in rows:
        r["values"] = {c: v for c, v in r["values"].items() if c in cols}
    return {"keys": keys, "rows": rows}


# ------------------------------------------------------------------ AI and job state (never spends)

def ai_state() -> dict:
    try:
        ai._key()
    except ValueError as e:
        return {"state": "disabled", "reason": str(e)}
    if not ai.consent()["given"]:
        return {"state": "disabled", "reason": str(ai.ConsentRequired())}
    return {"state": "ready"}


def _save_locked() -> None:
    dockpi._put(JOB_KEY, _job)


def job_state() -> dict:
    """The current job of this process, else the last one stored (one left running by a stopped worker: interrupted)."""
    with _lock:
        if _job is not None:
            return copy.deepcopy(_job)
    stored = dockpi._get(JOB_KEY)
    if not isinstance(stored, dict):
        return {"state": "idle"}
    if stored.get("state") == "running":
        return {**stored, "state": "interrupted",
                "note": ["O worker foi reiniciado durante a leitura; o que foi lido ficou salvo.",
                         "The worker restarted during the reading; what was read is kept."]}
    return stored


# ------------------------------------------------------------------ the job (the only place the model is reached)

def start(ticker: str, max_calls=MAX_DEFAULT) -> dict:
    """Starts the background reading of the latest release of up to `max_calls` peers (cap MAX_CAP) that have nothing
    read yet, largest first. {disabled} without key, consent or in fixtures mode; {already_running, job} while a job
    runs; {started, job} otherwise. Worst case: `max_calls` model calls."""
    global _job
    if config.MODE == "fixtures":
        return {"disabled": "modo fixtures / fixtures mode"}
    sec = canonical(ticker)
    try:
        mx = max(1, min(int(max_calls if max_calls is not None else MAX_DEFAULT), MAX_CAP))
    except (TypeError, ValueError):
        raise ValueError("max inválido / invalid max") from None
    try:
        ai._key()
        ai.require_consent()
    except ValueError as e:
        return {"disabled": str(e)}
    with _lock:
        if _job is not None and _job.get("state") == "running":
            return {"already_running": True, "job": copy.deepcopy(_job)}
        _job = {"state": "running", "ticker": sec, "industry": None, "max": mx, "done": 0, "total": 0, "cost": 0.0, "items": [],
                "stopped": None, "error": None, "started_at": now_iso(), "finished_at": None}
        _save_locked()
    try:
        p = peers(sec)
        todo = [x for x in p["peers"] if not dockpi.records(x["ticker"])][:mx]
    except Exception as e:
        with _lock:
            _job.update(state="error", error=str(e) or type(e).__name__, finished_at=now_iso())
            _save_locked()
        raise
    with _lock:
        _job.update(industry=p.get("industry"), total=len(todo),
                    items=[{"ticker": x["ticker"], "name": x.get("name"), "outcome": "pending", "reason": None, "cost": 0.0} for x in todo])
        if not todo:
            _job.update(state="done", finished_at=now_iso(), stopped="nothing_to_read")
        _save_locked()
        snap = copy.deepcopy(_job)
    if todo:
        _spawn(_run)
    return {"started": bool(todo), "job": snap}


def _set(i: int, **kw) -> None:
    with _lock:
        _job["items"][i].update(kw)
        _job["done"] = sum(1 for it in _job["items"] if it["outcome"] not in ("pending", "running"))
        _job["cost"] = round(sum(it.get("cost") or 0.0 for it in _job["items"]), 6)
        _save_locked()


def _run() -> None:
    try:
        stop = None
        for i, it in enumerate(list(_job["items"])):
            if stop:
                _set(i, outcome="skipped", reason="não iniciado: leitura interrompida / not started: reading stopped")
                continue
            t = it["ticker"]
            _set(i, outcome="running")
            if dockpi.records(t):
                _set(i, outcome="skipped", reason="já lido / already read")
                continue
            try:
                rec = dockpi.read(t)
            except aibudget.BudgetError as e:
                stop = "budget"
                _set(i, outcome="skipped", reason=str(e))
            except ai.ConsentRequired as e:
                stop = "consent"
                _set(i, outcome="skipped", reason=str(e))
            except LookupError as e:
                _set(i, outcome="skipped", reason=str(e))
            except Exception as e:  # noqa: BLE001 — one company's failure is reported, the others go on
                _set(i, outcome="error", reason=str(e) or type(e).__name__)
            else:
                if rec.get("disabled"):
                    stop = "disabled"
                    _set(i, outcome="skipped", reason=rec["disabled"])
                elif rec.get("cached"):
                    _set(i, outcome="cached", title=rec.get("title"), date=rec.get("date"))
                else:
                    _set(i, outcome="read", cost=float(rec.get("cost") or 0.0), kept=rec.get("kept"), title=rec.get("title"), date=rec.get("date"))
        with _lock:
            _job.update(state="done", stopped=stop, finished_at=now_iso())
            _save_locked()
    except Exception as e:  # noqa: BLE001 — shown by the GET
        with _lock:
            _job.update(state="error", error=str(e) or type(e).__name__, finished_at=now_iso())
            _save_locked()


# ------------------------------------------------------------------ view

def _peer_row(p: dict, recs: list[dict]) -> dict:
    last = recs[0] if recs else None
    return {**{k: p.get(k) for k in ("ticker", "name", "mcap", "currency", "self")}, "read": bool(recs), "documents_read": len(recs),
            "last_read_at": max((r.get("at") or "" for r in recs), default=None) or None,
            "latest": {"title": last.get("title"), "date": last.get("date"), "url": last.get("url")} if last else None}


def _payload(sec: str, p: dict, companies: list[tuple[dict, list[dict]]], ai_: dict, job: dict, errors: list[str]) -> dict:
    peers_out = [_peer_row(x, recs) for x, recs in companies]
    unread = sum(1 for x in peers_out if not x["read"])
    table = build_table(companies)
    note = list(NOTE)
    if any(not k["same_unit"] for k in table["keys"]):
        note = [note[0] + " Colunas marcadas com ≠ misturam unidades diferentes: compare com cuidado.",
                note[1] + " Columns marked ≠ mix different units: compare with care."]
    return {"ticker": sec, "industry": p.get("industry"), "level": p.get("level"), "sector": p.get("sector"), "currency": p.get("currency"),
            "source": p.get("source"), "as_of": p.get("as_of"), "peers": peers_out, "table": table,
            "coverage": {"read": len(peers_out) - unread, "total": len(peers_out)},
            "plan": {"unread": unread, "max_default": MAX_DEFAULT, "max_cap": MAX_CAP, "calls": min(unread, MAX_DEFAULT)},
            "job": job, "ai": ai_, "note": note, "errors": errors}


def view(ticker: str, n=N_DEFAULT) -> dict:
    """The GET payload (docs/kpisector.md). Never calls the model."""
    sec = canonical(ticker)
    try:
        n = max(2, min(int(n), N_CAP))
    except (TypeError, ValueError):
        n = N_DEFAULT
    if config.MODE == "fixtures":
        return fixture_view(sec)
    errors: list[str] = []
    try:
        p = peers(sec, n)
        errors += p.pop("errors", [])
    except (SourceError, LookupError) as e:
        p = {"industry": None, "peers": [{"ticker": sec, "name": None, "mcap": None, "currency": None, "self": True}]}
        errors.append(str(e))
    companies = [(x, dockpi.records(x["ticker"])) for x in p["peers"]]
    return _payload(sec, p, companies, ai_state(), job_state(), errors)


# ------------------------------------------------------------------ fixtures

_FIX = [
    ("FIXB3", "Rede B (fixture)", 6.1e9,
     "A rede encerrou o trimestre com 962 unidades em 6 países, após a abertura de 21 unidades no período.\n"
     "A base de clientes atingiu 2,4 milhões de membros ao final de setembro.\n"
     "No Brasil eram 700 unidades e no Chile 262 unidades ao final de setembro.",
     [("units", "Unidades", 962, "unidades", None, "stock", "A rede encerrou o trimestre com 962 unidades em 6 países"),
      ("countries", "Países", 6, "países", None, "stock", "A rede encerrou o trimestre com 962 unidades em 6 países"),
      ("units_opened", "Aberturas", 21, "unidades", None, "flow", "após a abertura de 21 unidades no período"),
      ("members", "Membros", 2.4, "milhões", None, "stock", "A base de clientes atingiu 2,4 milhões de membros"),
      ("units", "Unidades", 700, "unidades", "Brasil", "stock", "No Brasil eram 700 unidades e no Chile 262 unidades"),
      ("units", "Unidades", 262, "unidades", "Chile", "stock", "No Brasil eram 700 unidades e no Chile 262 unidades")]),
    ("FIXC3", "Rede C (fixture)", 1.9e9,
     "Encerramos o 3T26 com 388 academias próprias e franqueadas, com a abertura de 9 academias no trimestre.\n"
     "Temos 1,1 milhão de alunos matriculados nas nossas academias.",
     [("units", "Academias", 388, "academias", None, "stock", "Encerramos o 3T26 com 388 academias próprias e franqueadas"),
      ("units_opened", "Aberturas", 9, "academias", None, "flow", "com a abertura de 9 academias no trimestre"),
      ("students", "Alunos", 1.1, "milhão", None, "stock", "Temos 1,1 milhão de alunos matriculados")]),   # one company only: left out
]


def fixture_records(sec: str) -> list[tuple[dict, dict]]:
    """[(peer row, record)]: the asked ticker as dockpi's fixture company plus two synthetic peers, every answer run
    through dockpi.verify against its own synthetic text."""
    base = dockpi.fixture_record(sec)
    out = [({"ticker": sec, "name": base["name"], "mcap": 14.2e9, "currency": "BRL", "self": True}, base)]
    for t, name, mcap, text, kpis in _FIX:
        answer = {"period": "2026-Q3", "kpis": [{"key": k, "label": lb, "value": v, "unit": u, "period": "2026-Q3", "basis": b, "scope": s, "quote": q}
                                               for k, lb, v, u, s, b, q in kpis]}
        facts, dropped = dockpi.verify(answer, text)
        rec = {**{k: v for k, v in base.items() if k != "figures"}, "ticker": t, "name": name, "title": f"Release de resultados 3T26 de {name} (fictício)", "facts": facts,
               "kept": sum(len(x) for x in facts.values()), "dropped": dropped}
        out.append(({"ticker": t, "name": name, "mcap": mcap, "currency": "BRL", "self": False}, rec))
    return out


def fixture_view(sec: str) -> dict:
    companies = [(p, [rec]) for p, rec in fixture_records(sec)]
    p = {"industry": "Academias (fictício) / Gyms (fictitious)", "level": "industry", "sector": "Consumer Services", "currency": "BRL",
         "source": "fixture", "as_of": None}
    out = _payload(sec, p, companies, {"state": "disabled", "reason": "modo fixtures / fixtures mode"}, {"state": "idle"}, [])
    out["fixture"] = True
    return out


# ------------------------------------------------------------------ routes

def h_view(q, ticker):
    """IFS: one operating KPI table across the company's TradingView industry peers (B3 or US), built from what the AI
    already read in each company's releases (dockpi), with the peers' read state and the reading job. Never calls the
    model."""
    return view(ticker, q.get("n") or N_DEFAULT)


def h_read(body):
    """Read the latest release of up to `max` peers (default 6, cap 12) with nothing read yet, largest first, in one
    background job (one at a time; the user's key, within the daily AI ceiling; stops at the first budget refusal).
    Body: {ticker, max?}. Worst case: `max` model calls."""
    body = body or {}
    return start(str(body.get("ticker") or ""), body.get("max", MAX_DEFAULT))


ROUTES_GET = [(r"^/api/kpisector/([A-Za-z0-9._\-]+)$", h_view)]
ROUTES_POST = [(r"^/api/kpisector/read$", h_read)]
