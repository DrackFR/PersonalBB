"""GOVC: government contracts and payments to a listed company (revenue exposure to the public sector — a partial
supply-chain view on the customer side).

Sources: PNCP (keyless; every sphere, contracts published under Lei 14.133/2021 since 2021, through the portal's
search service) and the Portal da Transparência (CGU; federal executive contracts of any date and payments — needs
the free key PORTAL_TRANSPARENCIA_KEY; without it that half says so and the rest still answers). Both are asked for
the company's HQ CNPJ (secmaster.cnpj_of: CVM cadastro); rows are kept when the supplier's CNPJ root matches, so a
branch that signed shows too when the source returns it. Exposure: the value of contracts in force and signed in the
last 12 months next to the last annual revenue (CVM DFP, DRE 3.01) when the worker already has it loaded locally.
Cached a day per company (kv govc:<root>, personal class: the key names the company the user opened)."""

import re
from datetime import date, timedelta

from . import kvcache, store
from .net import SourceError
from .sources import pncp, transparencia

TTL = 86400


def _revenue(cnpj14: str) -> dict | None:
    """Last annual revenue in the local CVM facts (no download here)."""
    try:
        fmt = f"{cnpj14[:2]}.{cnpj14[2:5]}.{cnpj14[5:8]}/{cnpj14[8:12]}-{cnpj14[12:]}"
        co = store.one("SELECT cd_cvm FROM company WHERE cnpj IN (?, ?)", (fmt, cnpj14))
        if not co:
            return None
        r = store.one("SELECT value, escala, dt_fim FROM fundamental_fact WHERE cd_cvm=? AND doc='DFP' AND statement='DRE' "
                      "AND cd_conta='3.01' ORDER BY dt_fim DESC, versao DESC LIMIT 1", (co["cd_cvm"],))
    except Exception:  # noqa: BLE001 — exposure is context
        return None
    if not r or r.get("value") is None:
        return None
    mult = 1000 if str(r.get("escala") or "").upper().startswith("MIL") else 1
    return {"value": r["value"] * mult, "period_end": r.get("dt_fim"), "source": "CVM DFP (DRE 3.01)"}


def _summary(rows: list[dict], today: date) -> dict:
    live = [r for r in rows if not r.get("cancelled") and (r.get("end") or "") >= today.isoformat()]
    since = (today - timedelta(days=365)).isoformat()
    last12 = [r for r in rows if not r.get("cancelled") and (r.get("signed") or "") >= since]
    by_agency: dict[str, float] = {}
    by_sphere: dict[str, float] = {}
    by_year: dict[str, float] = {}
    for r in rows:
        if r.get("cancelled") or r.get("value") is None:
            continue
        by_agency[r.get("agency") or "—"] = by_agency.get(r.get("agency") or "—", 0) + r["value"]
        by_sphere[r.get("sphere") or "—"] = by_sphere.get(r.get("sphere") or "—", 0) + r["value"]
        y = (r.get("signed") or "")[:4] or "—"
        by_year[y] = by_year.get(y, 0) + r["value"]
    s = lambda xs: sum(r["value"] for r in xs if r.get("value") is not None)  # noqa: E731
    return {"contracts": len(rows), "in_force": len(live), "in_force_value": s(live), "signed_12m": len(last12),
            "signed_12m_value": s(last12),
            "top_agencies": sorted(({"agency": k, "value": v} for k, v in by_agency.items()), key=lambda x: -x["value"])[:10],
            "by_sphere": by_sphere, "by_year": dict(sorted(by_year.items()))}


def _dedupe(rows: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in rows:
        k = (r["source"], r.get("id") or r.get("number"), r.get("agency_code"))
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def fetch(cnpj14: str, today: date | None = None) -> dict:
    today = today or date.today()
    root = cnpj14[:8]
    rows: list[dict] = []
    status: dict[str, dict] = {}
    try:
        r, more, total = pncp.contracts(cnpj14, root)
        rows += r
        status["PNCP"] = {"ok": True, "rows": len(r), "truncated": more, "hits": total}
    except SourceError as e:
        status["PNCP"] = {"ok": False, "error": str(e)}
    payments: list[dict] = []
    if transparencia.has_key():
        try:
            r, more = transparencia.contracts(cnpj14)
            r = [x for x in r if not x.get("supplier_doc") or x["supplier_doc"].startswith(root)]
            rows += r
            status["CGU contratos"] = {"ok": True, "rows": len(r), "truncated": more}
        except SourceError as e:
            status["CGU contratos"] = {"ok": False, "error": str(e)}
        for y in (today.year, today.year - 1):
            try:
                p, more = transparencia.payments(cnpj14, y)
                payments += p
                status[f"CGU pagamentos {y}"] = {"ok": True, "rows": len(p), "truncated": more}
            except SourceError as e:
                status[f"CGU pagamentos {y}"] = {"ok": False, "error": str(e)}
    else:
        from . import secrets
        status["CGU"] = {"ok": False, "error": secrets.no_key_text(transparencia.SECRET), "no_key": True}
    if not any(v.get("ok") for v in status.values()):
        raise SourceError("PNCP", "; ".join(f"{k}: {v.get('error')}" for k, v in status.items()))
    rows = _dedupe(rows)
    rows.sort(key=lambda r: r.get("signed") or "", reverse=True)
    pay_by_year: dict[str, float] = {}
    for p in payments:
        if p.get("value") is not None:
            y = (p.get("date") or "")[:4] or "—"
            pay_by_year[y] = pay_by_year.get(y, 0) + p["value"]
    return {"rows": rows[:500], "payments": payments[:300], "payments_by_year": pay_by_year,
            "summary": _summary(rows, today), "sources": status}


def govc(q: str) -> dict:
    from . import secmaster
    s = re.sub(r"[.\-/\s]", "", str(q or ""))
    if s.isdigit() and len(s) == 14:
        cnpj, name = s, None
    else:
        cnpj, name = secmaster.cnpj_of(q)
    if not cnpj:
        raise LookupError(f"GOVC: sem CNPJ para {q} (cadastro CVM; só empresas brasileiras) / no CNPJ for {q} (CVM registry; Brazilian companies only)")
    data, at, stale = kvcache.cached(f"govc:{cnpj[:8]}", TTL, lambda: fetch(cnpj))
    rev = _revenue(cnpj)
    out = {"query": q, "cnpj": cnpj, "root": cnpj[:8], "name": name, **data, "revenue": rev, "ingested_at": at, "stale": stale,
           "source": "PNCP · Portal da Transparência (CGU)"}
    if rev and rev.get("value"):
        sm = data["summary"]
        out["exposure"] = {"signed_12m_pct_revenue": 100 * sm["signed_12m_value"] / rev["value"] if sm["signed_12m_value"] else 0.0,
                           "in_force_pct_revenue": 100 * sm["in_force_value"] / rev["value"] if sm["in_force_value"] else 0.0,
                           "note": "valor contratado (vigência inteira) ÷ receita de um ano: teto, não receita reconhecida / "
                                   "contracted value (whole term) ÷ one year of revenue: a ceiling, not recognised revenue"}
    return out


def h_govc(q, ident):
    return govc(ident)


ROUTES_GET = [(r"^/api/govc/([A-Za-z0-9.\-]+)$", h_govc)]
