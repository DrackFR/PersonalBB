"""Read-only adapters for explicit user imports. Never fetch a document or trigger schema setup."""
import hashlib
import json
import re

from . import config, doctext, docviewer, estimates, store
from .lab_equity_common import day, label, period
from .lab_equity_events import _RANGE

_GUIDE = re.compile(r"\b(?:guidance|estimamos|projetamos|previs[aã]o|proje[cç][aã]o|proje[cç][oõ]es|metas?|outlook|expect(?:s|ed)?)\b", re.I)
_CLAUSE = re.compile(r"\b(?:covenants?|ebitda|alavancagem|[ií]ndices? financeiros?|vencimento antecipado|leverage|interest coverage)\b", re.I)


def _candidates(tool, params):
    cutoff = day(params, "as_of")
    url = label(params, "url")
    docviewer.source_of(url)
    raw = store.kv_get("doc:"+url)
    if not raw:
        raise ValueError("Abra antes o documento via DOCV ou TRNS e use o endereço original")
    try:
        stamp = json.loads(raw)
    except ValueError:
        stamp = None
    if not isinstance(stamp, dict):
        raise ValueError("Registro do documento em cache ilegível. Abra de novo no DOCV")
    sha = label(stamp, "sha256")
    kind = label(stamp, "kind")
    if not re.fullmatch("[a-f0-9]{64}", sha) or kind not in ("pdf", "txt", "html", "xml") or stamp.get("url") != url:
        raise ValueError("Formato ou identificação inválida do documento em cache")
    available = day({"date": label(stamp, "fetched_at")[:10]})
    if available > cutoff:
        raise ValueError("Esta versão do documento só foi capturada após o corte")
    path = config.DATA_DIR / "docs" / f"{sha}.{kind}"
    if not path.is_file() or path.stat().st_size > docviewer.MAX_BYTES:
        raise ValueError("Documento ausente ou muito grande. Confira o DOCV")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("Conteúdo diferente do hash do DOCV")
    title, blocks, note = doctext.blocks_of(data, kind)
    if not blocks:
        raise ValueError(note or "Documento sem texto extraível")
    if tool == "05":
        doctext.transcript(blocks)
    needle = doctext.fold(label(params, "term")) if params.get("term") else ""
    hits = []
    for b in blocks:
        original = b.get("text", "")
        if needle and needle not in doctext.fold(original):
            continue
        match = (_GUIDE if tool == "05" else _CLAUSE).search(original)
        rg = _RANGE.search(original) if tool == "05" else None
        if not (needle or match or rg):
            continue
        at = (rg or match).start() if rg or match else doctext.fold(original).find(needle)
        left = max(0, at-280)
        hits.append({"block": b["id"], "page": b.get("page"), "date": available, "source": url,
                     "quote": original[left:left+890], "speaker": b.get("speaker") or "", "confirmed": False,
                     "review": "Candidato, não dado: confira trecho, data de publicação (aqui é a da captura), "
                               "unidade e quem falou antes de usar"})
        if len(hits) == 30:
            break
    return {"candidates": hits, "document_hash": sha, "document_title": title, "as_of": cutoff}


def _table(name):
    return bool(store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def _est(params):
    start, end = period(params)
    ticker = estimates._ticker(label(params, "ticker"))
    metric = estimates._metric(label(params, "metric"))
    fiscal = estimates._period(label(params, "period"))
    if not _table("estimate"):
        raise ValueError("EST ainda não possui histórico. Cadastre uma estimativa ou use o CSV")
    trail = store.rows(
        "SELECT id, source, currency, value, as_of, created_at, deleted, supersedes_id FROM estimate "
        "WHERE ticker=? AND metric=? AND period=? AND as_of<=? AND substr(created_at,1,10)<=? ORDER BY id LIMIT 25001",
        (ticker, metric, fiscal, end, end))
    if len(trail) > 25000:
        raise ValueError("Histórico demasiado longo. Reduza o corte ou use CSV")
    if not trail:
        raise ValueError("Sem estimativas locais de EST nesse horizonte")
    if any(r["currency"] != "BRL" for r in trail):
        raise ValueError("EST com outra moeda. Separe a moeda em arquivo próprio")
    # The underlying EST history has tombstones per chain. Re-evaluate the latest active chain per house
    # at each date. An old chain being removed is not a withdrawal if a second active forecast exists.
    records, active, changes = {}, {}, []
    for r in trail:
        when = max(day(r, "as_of"), day({"date": r["created_at"][:10]}))
        records.setdefault((when, r["source"]), []).append(r)
    for (when, house), events in sorted(records.items()):
        index = active.setdefault(house, {})
        best = lambda: max(index.values(), key=lambda x: (x["as_of"], x["id"]), default=None)
        previous = best()
        for r in events:
            index.pop(r["supersedes_id"], None)
            if not r["deleted"]:
                index[r["id"]] = r
        current = best()
        if previous == current:
            continue
        changes.append({"date": when, "event": "estimate" if current else "withdraw",
                        "house": house, "analyst": "agregado da fonte EST",
                        "value": current["value"] if current else None, "source": f"EST #{(current or events[-1])['id']}"})
    if not changes:
        raise ValueError("Nenhuma estimativa válida ao final de um dia no período")
    note = "Estimativas de EST agregadas por fonte (sem analista individual). Confira antes de calcular."
    cd = estimates._cd_cvm(ticker) if _table("security") else None
    if cd and not _table("fundamental_fact"):
        cd, note = None, note + " Sem demonstrações CVM locais: resultado não importado."
    elif not cd:
        note += " Sem código CVM local para o ticker: resultado não importado."
    if cd:
        facts = [f for f in estimates._db_facts(cd) if f.get("available_at") and f["available_at"][:10] <= end]
        initial = estimates._actual(estimates._filings(facts), ticker, metric, fiscal)
        if initial and initial.get("available_at") and initial["available_at"][:10] <= end:
            changes.append({"date": initial["available_at"][:10], "event": "actual", "value": initial["value"],
                            "source": f"CVM {initial['doc']} {initial['dt_refer']}" + (" (derivado)" if initial["derived"] else "")})
    return {"start": start, "as_of": end, "ticker": ticker, "metric": metric, "period": fiscal,
            "segment": "consolidado", "horizon": "mesmo período fiscal", "unit": "BRL/ação" if metric in estimates.PER_SHARE else "BRL",
            "events": sorted(changes, key=lambda x: x["date"]), "source_note": note}


def import_data(tool_id: str, params: dict) -> dict:
    if not isinstance(params, dict):
        raise ValueError("Informe os parâmetros de importação")
    if tool_id in ("05", "16"):
        return _candidates(tool_id, params)
    if tool_id == "09":
        return _est(params)
    raise ValueError("A importação direta está disponível para 05, 09 e 16")
