"""Metadata of flow 2 (C08 round 2): FIN statements (CVM / SEC), DCF and WACC (C07's point-in-time block), saved
DCF cases. Same rules as meta.py: read the handler's payload, return a new dict, never mutate, lazy package imports.

Statements:
- money values are in the statement's accounting scale: CVM ESCALA_MOEDA "MIL" (thousands) or "UNIDADE" (units);
  SEC is normalised to millions by sources/edgar.py. metadata.statement.scale_factor turns a value into units.
- a line item absent from a column, or null there, was not reported: never 0 (a reported 0 is 0).
- each column has its own period basis (instant balance sheet, 3-month quarter, year to date, annual, TTM), its CVM
  receipt date (DT_RECEB) / SEC first filing date as `available_at`, and the version used (CVM VERSAO).
"""

from datetime import date

from . import meta

PERIOD_BASES = ("instant", "quarter", "ytd", "annual", "ttm")
PIT_BASES = ("historical", "current", "convention", "user", "missing", "derived")
PIT_MODES = ("current", "historical", "hybrid")
SCALES = ("units", "thousands", "millions")

_CURRENCY = {"REAL": "BRL", "R$": "BRL", "BRL": "BRL", "USD": "USD", "US$": "USD", "DOLAR": "USD", "DÓLAR": "USD"}


def _scale(payload: dict) -> tuple[str | None, float | None]:
    esc = str(payload.get("escala") or "").upper()
    if esc == "MIL":
        return "thousands", 1e3
    if esc in ("UNIDADE", "UNIDADES", "UN"):
        return "units", 1.0
    if esc == "MI":
        return "millions", 1e6
    return None, None


def _currency(payload: dict) -> str | None:
    m = str(payload.get("moeda") or "").strip().upper()
    return _CURRENCY.get(m) or (m if len(m) == 3 and m.isalpha() else None)


def column_basis(key: str, stmt: str | None = None) -> tuple[str, str | None, str | None]:
    """(basis, start, end) of a FIN column key 'label|start|end': no start = instant (balance sheet); otherwise the
    span: up to 100 days a quarter, 350–380 days a year, anything else between them year to date. The 4T* column
    derived from the year minus 9 months is a quarter."""
    parts = key.split("|")
    label, start, end = parts[0], (parts[1] if len(parts) > 1 else "") or None, parts[-1] if len(parts) > 1 else None
    end = end if end and len(end) == 10 else None
    if "TTM" in label.upper() or "12M" in label.upper():
        return "ttm", start, end
    if stmt in ("BPA", "BPP") or not start or not end:
        if not start and end and stmt not in ("BPA", "BPP") and label.startswith("FY"):
            return "annual", None, end
        if not start and end and stmt not in ("BPA", "BPP") and label[:2] in ("1T", "2T", "3T", "4T"):
            return "quarter", None, end  # FIN periods view: 3-month flows keyed by their end only
        return "instant", None, end
    try:
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    except ValueError:
        return "instant", start, end
    if days <= 100:
        return "quarter", start, end
    if 350 <= days <= 380:
        return "annual", start, end
    return "ytd", start, end


def statement_columns(payload: dict) -> list[dict]:
    cm = payload.get("col_meta") if type(payload.get("col_meta")) is dict else {}
    stmt = str(payload.get("stmt") or "").upper()
    out = []
    for k in payload.get("columns") or []:
        k = str(k)
        basis, start, end = column_basis(k, stmt)
        if stmt in ("RAT", "KEY") and basis == "instant":
            basis = "annual" if str(payload.get("doc") or "").upper() in ("DFP", "10-K") else "quarter"
        m = cm.get(k) or {}
        v = m.get("versao") if m else payload.get("versao")
        version = int(v) if type(v) in (int, float) and v >= 1 else None
        out.append({"key": k, "label": k.split("|")[0], "period_start": start, "period_end": end, "basis": basis,
                    "derived": bool(m.get("derived")) or k.split("|")[0].endswith("*"),
                    "available_at": (m.get("available_at") if m else payload.get("available_at")) or None,
                    "version": version, "restated": bool(version and version > 1)})
    return out


def _sources(payload: dict) -> list[str]:
    doc = str(payload.get("doc") or "")
    src = (payload.get("meta") or {}).get("source") if type(payload.get("meta")) is dict else None
    if src:
        return [str(src)]
    if doc in ("10-K", "10-Q"):
        return ["SEC EDGAR"]
    if any(str(s).startswith(meta.FIXTURE) for s in [(payload.get("security") or {}).get("source")]):
        return [meta.FIXTURE]
    return [f"CVM {doc}"] if doc else ["CVM"]


def fin(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    stmt = str(payload.get("stmt") or "").upper()
    doc = str(payload.get("doc") or "").upper()
    rows = [r for r in payload.get("rows") or [] if type(r) is dict and not r.get("sep")]
    cols = statement_columns(payload)
    keys = [c["key"] for c in cols]
    cur = _currency(payload)
    scale, factor = _scale(payload)
    us = doc in ("10-K", "10-Q")
    ratio_page = stmt in ("RAT", "KEY")
    unit = None
    if not ratio_page and cur and scale:
        unit = f"{cur} {'mil' if scale == 'thousands' else 'mi' if scale == 'millions' else ''}".strip()
    missing = sum(1 for r in rows for k in keys if (r.get("values") or {}).get(k) is None)
    bases = sorted({c["basis"] for c in cols})
    newest = cols[0] if cols else {}
    smeta = (payload.get("meta") or {}) if type(payload.get("meta")) is dict else {}
    stale = None
    if smeta.get("stale"):
        stale = f"falha ao atualizar o arquivo de {'SEC' if us else 'CVM'}: servindo cópia de {smeta.get('fetched_at') or 'data desconhecida'}"
    partial = None
    if not rows or not cols:
        partial = "sem demonstrações para o período pedido"
    elif ratio_page and payload.get("market_cap") is None:
        partial = "sem valor de mercado: múltiplos de mercado (P/L, P/VP, EV) ausentes"
    undated = [c["label"] for c in cols if not c["available_at"]]
    notes = []
    if any(c["derived"] for c in cols):
        notes.append("colunas com * são derivadas (ano − 9 meses acumulados), não arquivadas")
    if any(c["restated"] for c in cols) or payload.get("restated"):
        notes.append("há colunas reapresentadas: mostra-se a versão mais recente (VERSAO > 1)" if not us else
                     "fatos reapresentados: o valor mostrado é o do último arquivamento")
    if undated:
        notes.append("sem data de recebimento (DT_RECEB): " + ", ".join(undated[:6]))
    if us:
        notes.append("SEC: valores em US$ mi; ações em mi; LPA em US$/ação (linhas com unidade no rótulo)")
    if ratio_page:
        notes.append("razões, % e múltiplos: unidade por linha (rows[].unit); valores monetários na escala do demonstrativo")
    if doc == "ITR" and stmt not in ("BPA", "BPP") and any(c["basis"] == "ytd" for c in cols):
        notes.append("ITR arquivado traz trimestre (3 meses) e acumulado do ano: veja metadata.statement.columns[].basis")
    revision = {"tracked": True, "history": None,
                "note": ("fatos XBRL: data do primeiro arquivamento; reapresentações substituem o valor" if us else
                         "versões da CVM (VERSAO): cada coluna usa a mais recente; versão e DT_RECEB por coluna")}
    sources = _sources(payload)
    return {**payload, "metadata": meta.base(
        currency=cur, unit=unit, frequency=("Q" if doc in ("ITR", "10-Q") else "A") if doc else None, calendar=None,
        measure="level", adjustment={"value": "as_published", "note": "como arquivado" + (
            "; ações e LPA ajustados por desdobramentos posteriores" if us else "")},
        transformation="none" if not ratio_page else ("razões (RAT)" if stmt == "RAT" else "destaques (KEY)"),
        asof=newest.get("period_end"), published_at=newest.get("available_at"),
        ingested_at=smeta.get("fetched_at"),
        stale=stale is not None, stale_reason=stale, partial=partial is not None, partial_reason=partial,
        missing_values=missing,
        missing_reason="conta não informada nesta coluna (ausente ≠ zero; zero informado é 0)" if missing else None,
        revision=revision, usage=meta.usage(pattern, sources, (path,)), notes=notes,
        statement={"scale": scale, "scale_factor": factor,
                   "period_basis": (bases[0] if len(bases) == 1 else "mixed") if bases else None, "columns": cols},
        why={"currency": "moeda não informada no arquivo", "unit": ("por linha (razões, %, múltiplos)" if ratio_page
                                                                    else "escala ou moeda não informada no arquivo"),
             "frequency": "documento não identificado",
             "calendar": "demonstrações: períodos contábeis, não pregões",
             "asof": "sem colunas", "published_at": "coluna mais recente sem data de recebimento (DT_RECEB)",
             "ingested_at": "coleta não registrada (fixture ou arquivo sem metadados)"})}


# ------------------------------------------------------------------ DCF / WACC (C07)

def _pit_summary(asof, mode, coverage, missing, hybrid, stale) -> dict:
    return {"asof": asof, "mode": mode, "coverage": coverage, "missing": list(missing or []),
            "hybrid": list(hybrid or []), "stale": list(stale or [])}


def _pit_flags(asof, coverage, missing, stale, mode, hybrid, notes: list) -> tuple[str | None, str | None]:
    partial = (f"cobertura incompleta{' em ' + asof if asof else ''}: sem dado para {', '.join(missing)}"
               if coverage == "incomplete" else None)
    st = (f"dados de mercado com mais de 10 dias antes de {asof}: {', '.join(stale)}" if stale and asof else None)
    if mode == "hybrid":
        notes.append(f"HÍBRIDO: {', '.join(hybrid)} com dados atuais (não de {asof})")
    return partial, st


def dcf(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    pit = payload.get("pit") if type(payload.get("pit")) is dict else {}
    basis = payload.get("basis") if type(payload.get("basis")) is dict else {}
    filings = [f for f in basis.get("filings") or [] if type(f) is dict]
    asof = pit.get("asof") or basis.get("valuation_date")
    notes = []
    partial, stale = _pit_flags(pit.get("asof"), pit.get("coverage"), pit.get("missing") or [], pit.get("stale") or [],
                                pit.get("mode"), pit.get("hybrid") or [], notes)
    if payload.get("valuation") is None and not partial:
        partial = "sem valor calculado: faltam premissas (veja warnings)"
    if pit.get("user"):
        notes.append("premissas do usuário: " + ", ".join(pit["user"]))
    dated = [str(f.get("available_at")) for f in filings if f.get("available_at")]
    cur = payload.get("currency")
    sources = [str(s) for s in basis.get("sources") or []]
    return {**payload, "metadata": meta.base(
        currency=cur, unit=f"{cur}/share" if cur else None, frequency="A", calendar=None, measure="price",
        adjustment={"value": "as_published", "note": "demonstrações como arquivadas até asof (C07)"},
        transformation="dcf" if payload.get("model") != "rim" else "rim",
        asof=asof[:10] if asof else None, published_at=max(dated) if dated else None,
        ingested_at=payload.get("built_at"),
        stale=stale is not None, stale_reason=stale, partial=partial is not None, partial_reason=partial,
        usage=meta.usage(pattern, sources, (path,)), notes=notes,
        point_in_time=_pit_summary(pit.get("asof"), pit.get("mode") or "current", pit.get("coverage") or "incomplete",
                                   pit.get("missing"), pit.get("hybrid"), pit.get("stale")),
        why={"currency": "moeda da empresa não identificada", "unit": "moeda da empresa não identificada",
             "calendar": "avaliação: datas das demonstrações e do preço em point_in_time.components",
             "asof": "sem data-base", "published_at": "demonstrações sem data de recebimento",
             "ingested_at": "base histórica sem registro de coleta"})}


def wacc(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    cov = payload.get("coverage") if type(payload.get("coverage")) is dict else {}
    asof = payload.get("asof")
    notes = []
    status = cov.get("status") or "incomplete"
    partial, stale = _pit_flags(asof, status, cov.get("missing") or [], cov.get("stale") or [], payload.get("mode"),
                                cov.get("hybrid") or [], notes)
    inputs = payload.get("inputs") if type(payload.get("inputs")) is dict else {}
    sources = sorted({str(x.get("source")) for x in inputs.values() if type(x) is dict and x.get("source")})
    return {**payload, "metadata": meta.base(
        currency=None, unit="% a.a.", frequency=None, calendar=None, measure="percent",
        adjustment={"value": "as_published", "note": "taxas nominais em moeda local"}, transformation="wacc",
        asof=asof or payload.get("as_of"), ingested_at=payload.get("computed_at"),
        stale=stale is not None, stale_reason=stale, partial=partial is not None, partial_reason=partial,
        usage=meta.usage(pattern, [], (path,)), notes=notes + [f"entradas: {', '.join(sources[:6])}"] if sources else notes,
        point_in_time=_pit_summary(asof, payload.get("mode") or "current", status, cov.get("missing"),
                                   cov.get("hybrid"), cov.get("stale")),
        why={"currency": "taxa em %: sem moeda (a moeda da empresa fica em currency)",
             "frequency": "taxa anual pontual (não é série)",
             "calendar": "cada entrada mostra a própria data (inputs[].date)",
             "published_at": "cada entrada mostra a própria data e fonte (inputs[])",
             "ingested_at": "sem registro de coleta"})}


def dcf_cases(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    rows = []
    for k in ("cases", "versions"):
        rows += [r for r in payload.get(k) or [] if type(r) is dict]
    if type(payload.get("case")) is dict:
        rows.append(payload["case"])
    created = sorted(str(r.get("created_at")) for r in rows if r.get("created_at"))
    summaries = [r.get("summary") for r in rows]
    notes = []
    old = sum(1 for s in summaries if type(s) is dict and "restore" not in s and "error" not in s)
    if old:
        notes.append(f"{old} caso(s) salvos antes da data-base (C07): reabrir recalcula com dados de hoje")
    err = sum(1 for s in summaries if type(s) is dict and s.get("error"))
    if err:
        notes.append(f"{err} caso(s) sem avaliação no momento do salvamento (summary.error)")
    return {**payload, "metadata": meta.base(
        currency=None, unit=None, frequency=None, calendar=None, measure=None,
        transformation="none", asof=created[-1][:10] if created else None, ingested_at=created[-1] if created else None,
        partial=False, usage=meta.usage(pattern, ["PersonalBB DCF (casos salvos)"], (path,)), notes=notes,
        why={"currency": "casos de vários resultados: veja summary de cada caso", "unit": "casos: veja summary",
             "frequency": "dados do usuário (não é série)", "calendar": "dados do usuário (não é série)",
             "asof": "nenhum caso salvo", "published_at": "dados do usuário: sem publicação",
             "ingested_at": "nenhum caso salvo"})}
