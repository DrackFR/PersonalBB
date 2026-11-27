"""RATG and TRNS: a company's credit-rating agency reports and earnings-call transcripts filed on CVM IPE, each opened in
the document viewer, with an opt-in AI reading (agency, grade, outlook and date of a rating action; a summary of a call)
labelled as AI output to be checked against the document.

Data: the yearly IPE files the worker already downloads for DOCS, ERN and the news feed (sources/cvm_events.ipe: one
parse per file and download, filtered per company), so nothing new is fetched for the lists. Selection:
  - RATG: Tipo "Relatório de Agência de Rating" (category "Dados Econômico-Financeiros"), match="type"; filings of any
    other type whose subject names a rating action or an agency (a fato relevante on an upgrade…), match="subject".
  - TRNS: IPE has no category or type for call transcripts; companies file them voluntarily, usually as "Comunicado ao
    Mercado › Apresentações a analistas/agentes do mercado". Selected by keywords: match="explicit" when type, kind or
    subject names a transcription ("transcrição da teleconferência", "transcript"); match="call" when an analyst-
    presentation filing's subject names the call itself (teleconferência, conference call, webcast) and is not an
    invitation or a date notice — such a filing may hold only the slides, so the list says to check.
The agency column comes from the subject by name matching, never guessed.

AI (POST /api/ipe/ai): the filing is fetched through the viewer (docviewer.fetch — the same SHA-256-stamped bytes the
viewer shows) and read by aidocs.ask_doc, the handler of /api/ai/doc/ask, with a fixed question per mode, so the answer
carries page citations and the daily AI budget applies. Answers are cached per filing link, document hash and prompt
version; the rating answer's labelled lines become fields for the list.
"""

import json
import re
from datetime import date

# ai before aidocs: the two import each other and only this order resolves.
from . import ai, aidocs, docviewer, fixtures, pdfx, store  # noqa: F401
from .net import SourceError, now_iso
from .sources import cvm_events
from .sources.cvm import BASE

PROMPT_VERSION = "v1"
RATING_TYPE = "Relatório de Agência de Rating"
RATING_CATEGORY = "Dados Econômico-Financeiros"
ANALYST_TYPE = "Apresentações a analistas/agentes do mercado"
MATCHES = {"rating": ("type", "subject"), "transcript": ("explicit", "call")}
MODES = tuple(MATCHES)
YEARS_DEFAULT, YEARS_MAX = 3, 6
LABEL = {"pt": "extraído por IA — conferir", "en": "AI-extracted — check"}
SOURCE = "CVM IPE"

AGENCIES = [  # (canonical name, pattern on accent-free lower-case text)
    ("Fitch Ratings", r"\bfitch\b"),
    ("S&P Global Ratings", r"\bs\s*&\s*p\b|standard\s*(?:and|&)\s*poor"),
    ("Moody's", r"\bmoody"),
    ("Austin Rating", r"\baustin\s+rating"),
    ("Liberum Ratings", r"\bliberum\b"),
    ("LF Rating", r"\blf\s+rating"),
    ("SR Rating", r"\bsr\s+rating"),
]
_AGENCY = [(name, re.compile(p)) for name, p in AGENCIES]
_RATING_SUBJECT = re.compile(r"\bratings?\b|classificacao de risco|agencia de classificacao|nota de credito|"
                             + "|".join(p for _, p in AGENCIES))
_TRANSCRIPT = re.compile(r"transcri(?:cao|coes|pt|ption|bed)")
_CALL = re.compile(r"teleconferencia|conference\s*call|earnings\s*call|call de resultados|webcast|videoconferencia")
# Announcements of a call to come, not its record.
_NOT_RECORD = re.compile(r"convite|convida|invitation|invite|aviso|lembrete|realizara|will hold|data de divulgacao|"
                         r"calendario|agenda")

QUESTIONS = {
    "rating": (
        "Extraia a ação de rating deste relatório. Comece com exatamente estas cinco linhas, no formato 'Rótulo: valor':\n"
        "Agência: nome da agência de classificação de risco\n"
        "Nota: a nota atribuída, afirmada, elevada ou rebaixada, com a escala (ex.: AA(bra), brAA+, AA.br, Aa1.br, "
        "BB- em escala global)\n"
        "Perspectiva: Estável, Positiva, Negativa, Em observação ou Em desenvolvimento\n"
        "Data: data da ação de rating, em DD/MM/AAAA\n"
        "Escopo: o que foi classificado (emissor em escala nacional ou global, ou a emissão/série)\n"
        "Se houver várias notas, use nessas cinco linhas a do emissor em escala nacional e liste as demais depois, em "
        "tópicos curtos com a ação (atribuição, afirmação, elevação, rebaixamento). Escreva 'não informado' no que o "
        "relatório não disser."),
    "transcript": (
        "Resuma esta transcrição de teleconferência de resultados para um analista de investimentos, em markdown, nesta "
        "estrutura (omita o que não houver): **Em uma frase:** o principal recado da administração. **Destaques do "
        "período** — 3 a 6 tópicos com os números citados. **Guidance e perspectivas** — metas, projeções, "
        "investimentos, dividendos. **Perguntas dos analistas** — os temas mais perguntados e o que a administração "
        "respondeu. **Tom da administração** — confiante ou cauteloso, com exemplos. **Riscos e pontos de atenção**. "
        "Se o documento não for uma transcrição, diga isso em uma linha."),
}
FIELDS = {"agencia": "agency", "nota": "grade", "perspectiva": "outlook", "data": "date", "escopo": "scope"}
_FIELD = re.compile(r"^[\s>*_-]*(ag[eê]ncia|nota|perspectiva|data|escopo)[*_\s]*:[*_\s]*(.+?)\s*$", re.I | re.M)
_CITE = re.compile(r"\s*\[(?:p\. ?\d+(?:–\d+)?|§\d+)\]")
_EMPTY = {"", "-", "—", "n/a", "nao informado", "nao informada", "nao consta"}


# ---------------------------------------------------------------- selection

def agency_of(text: str | None) -> str | None:
    plain = cvm_events._plain(text or "")
    return next((name for name, rx in _AGENCY if rx.search(plain)), None)


def classify(row: dict, mode: str) -> str | None:
    """Rating: 'type' (the filing's own type says so), 'subject' (only its subject does). Transcript: 'explicit' (names
    a transcription), 'call' (an analyst-presentation filing about the call itself). None: not selected."""
    if mode == "rating":
        # The type per the IPE files; the category too, in case CVM ever files the reports as a category of their own.
        if cvm_events._plain(RATING_TYPE) in (cvm_events._plain(row.get("type")), cvm_events._plain(row.get("category"))):
            return "type"
        return "subject" if _RATING_SUBJECT.search(cvm_events._plain(row.get("subject"))) else None
    text = cvm_events._plain(f"{row.get('type') or ''} {row.get('kind') or ''} {row.get('subject') or ''}")
    if _TRANSCRIPT.search(text):
        return "explicit"
    about = cvm_events._plain(f"{row.get('kind') or ''} {row.get('subject') or ''}")
    analysts = cvm_events._plain(row.get("type")) == cvm_events._plain(ANALYST_TYPE)
    return "call" if analysts and _CALL.search(about) and not _NOT_RECORD.search(about) else None


def select(rows: list[dict], mode: str) -> list[dict]:
    """Selected filings, newest first, each with match and the agency named in its subject."""
    out = []
    for r in rows:
        if m := classify(r, mode):
            out.append({**r, "match": m, "agency": agency_of(r.get("subject")) if mode == "rating" else None})
    return sorted(out, key=lambda r: (r.get("delivered") or "", r.get("protocol") or ""), reverse=True)


def _year_rows(cd_cvm: str, year: int) -> tuple[list[dict], dict]:
    """A company's IPE rows of one year and that file's provenance (refreshed under cvm_events' own TTL)."""
    path_meta = cvm_events._yearly(f"{BASE}/DOC/IPE/DADOS/ipe_cia_aberta_{year}.zip", f"ipe_cia_aberta_{year}.zip",
                                   cvm_events._ttl(year), False)
    rows = next(iter(cvm_events.ipe([cd_cvm], year).values()), [])
    return rows, path_meta[1]


def ipe_rows(cd_cvm: str, years: int, today: date | None = None) -> tuple[list[dict], dict, dict[str, str]]:
    """(rows of the last `years` IPE files, provenance of the newest file read, {year: error}); raises when no year
    could be read at all."""
    last = (today or date.today()).year
    rows, metas, errors = [], [], {}
    for y in range(last, last - years, -1):
        try:
            got, meta = _year_rows(cd_cvm, y)
        except SourceError as e:
            errors[str(y)] = str(e)
            continue
        rows += got
        metas.append(meta)
    if not metas:
        raise SourceError(SOURCE, next(iter(errors.values()), "IPE indisponível / IPE unavailable"))
    meta = {"source": SOURCE, "fetched_at": metas[0].get("fetched_at"), "stale": any(m.get("stale") for m in metas)}
    return rows, meta, errors


def fixture_rows() -> list[dict]:
    """FICTIONAL filings for DEMO3 (no links: nothing to open offline)."""
    y = date.today().year
    base = {"kind": "", "version": "1", "link": "", "presentation": "AP - Apresentação", "company": fixtures.COMPANY["name"]}
    return [
        {**base, "delivered": f"{y}-05-12", "reference": f"{y}-05-12", "category": RATING_CATEGORY, "type": RATING_TYPE,
         "subject": "Fitch afirma rating 'AA(bra)' da Demonstração S.A.; perspectiva estável (fictício)", "protocol": "FIX-1"},
        {**base, "delivered": f"{y - 1}-09-03", "reference": f"{y - 1}-09-03", "category": RATING_CATEGORY,
         "type": RATING_TYPE, "subject": "Relatório S&P Global Ratings — brAA+ (fictício)", "protocol": "FIX-2"},
        {**base, "delivered": f"{y - 1}-02-20", "reference": f"{y - 1}-02-20", "category": "Fato Relevante", "type": "",
         "subject": "Elevação do rating corporativo pela Moody's Local (fictício)", "protocol": "FIX-3"},
        {**base, "delivered": f"{y}-08-15", "reference": f"{y}-06-30", "category": "Comunicado ao Mercado",
         "type": ANALYST_TYPE, "subject": "Transcrição da teleconferência de resultados do 2T (fictício)", "protocol": "FIX-4"},
        {**base, "delivered": f"{y}-08-14", "reference": f"{y}-06-30", "category": "Comunicado ao Mercado", "type": "",
         "subject": "Resultado do 2T (fictício)", "protocol": "FIX-5"},
        {**base, "delivered": f"{y}-08-07", "reference": f"{y}-08-07", "category": "Comunicado ao Mercado",
         "type": ANALYST_TYPE, "subject": "Convite para a teleconferência de resultados do 2T (fictício)", "protocol": "FIX-6"},
        {**base, "delivered": f"{y}-05-16", "reference": f"{y}-03-31", "category": "Comunicado ao Mercado",
         "type": ANALYST_TYPE, "subject": "Teleconferência de resultados do 1T (fictício)", "protocol": "FIX-7"},
    ]


# ---------------------------------------------------------------- AI reading

def _ai_key(mode: str, link: str) -> str:
    return f"ipe:ai:{PROMPT_VERSION}:{mode}:{link}"


def _clean(value: str) -> str | None:
    v = _CITE.sub("", value).strip().strip("*_").strip().rstrip(".;").strip()
    return None if cvm_events._plain(v) in _EMPTY else v


def parse_rating(markdown: str) -> dict:
    """Fields from the answer's labelled lines (the first occurrence of each label); date also as ISO when DD/MM/AAAA."""
    out: dict = {}
    for label, value in _FIELD.findall(markdown or ""):
        key = FIELDS[cvm_events._plain(label)]
        if key not in out:
            out[key] = _clean(value)
    out["agency_name"] = agency_of(out.get("agency")) or out.get("agency")
    out["date_iso"] = cvm_events.iso(out.get("date") or "")
    return out


def _summary(rec: dict) -> dict:
    """What the list shows of a cached reading."""
    return {"generated_at": rec.get("generated_at"), "model": rec.get("model"), "sha": rec.get("sha"),
            **({"fields": rec["fields"]} if rec.get("fields") else {})}


def cached(mode: str, link: str) -> dict | None:
    hit = store.kv_get(_ai_key(mode, link)) if link else None
    return json.loads(hit) if hit else None


def h_ai(body: dict) -> dict:
    """RATG / TRNS AI reading of one filing: rating fields (agency, grade, outlook, date, scope) or a call summary, with
    page citations, labelled 'extraído por IA — conferir'. Cached per link, document hash and prompt version.

    body: link= the filing's CVM download link; mode= rating|transcript; title= document title; refresh= true to
    read again (costs a new call)."""
    mode = body.get("mode") or ""
    if mode not in MODES:
        raise ValueError(f"mode ∈ {list(MODES)}")
    link = (body.get("link") or "").strip()
    docviewer.source_of(link)
    stamp = docviewer.fetch(link)
    hit = cached(mode, link)
    if hit and hit.get("sha") == stamp["sha256"] and not body.get("refresh"):
        return {**hit, "cached": True}
    res = aidocs.ask_doc({"sha": stamp["sha256"], "kind": stamp["kind"], "title": body.get("title"),
                          "question": QUESTIONS[mode]})
    out = {**res, "mode": mode, "link": link, "sha": stamp["sha256"], "generated_at": now_iso(), "label": LABEL,
           "fields": parse_rating(res.get("markdown", "")) if mode == "rating" else None}
    store.kv_set(_ai_key(mode, link), json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}


# ---------------------------------------------------------------- lists

def notes(mode: str) -> list[dict]:
    if mode == "rating":
        return [{"pt": f"Tipo IPE \"{RATING_TYPE}\" (categoria \"{RATING_CATEGORY}\"); também documentos de outros tipos "
                       "cujo assunto cita rating ou uma agência (marcados 'assunto'). Agência pelo nome no assunto; nota, "
                       "perspectiva e data só pela leitura por IA de cada relatório.",
                 "en": f"IPE type \"{RATING_TYPE}\" (category \"{RATING_CATEGORY}\"); also filings of other types whose "
                       "subject names a rating or an agency (marked 'subject'). Agency from the name in the subject; "
                       "grade, outlook and date only from the AI reading of each report."}]
    return [{"pt": "O IPE não tem categoria nem tipo para transcrições: as empresas as arquivam por vontade própria, em "
                   f"geral em \"Comunicado ao Mercado › {ANALYST_TYPE}\". A seleção é por palavras-chave: 'transcrição' "
                   "quando o tipo, a espécie ou o assunto cita transcrição/transcript; 'call' quando um documento de "
                   "apresentação a analistas trata da teleconferência (sem ser convite ou aviso de data) — pode conter só "
                   "os slides, confira. Muitas empresas só publicam o áudio — veja DOCS.",
             "en": "IPE has no category or type for transcripts: companies file them voluntarily, usually as \"Comunicado "
                   f"ao Mercado › {ANALYST_TYPE}\". Selection is by keywords: 'transcript' when the type, kind or subject "
                   "mentions a transcription/transcript; 'call' when an analyst-presentation filing is about the call "
                   "(not an invitation or a date notice) — it may hold only the slides, check. Many companies publish only "
                   "the audio — see DOCS."}]


def security(ticker: str) -> dict:
    """The security as DOCS resolves it (CVM FCA registry; DEMO3 is the fixture)."""
    from . import app  # lazy: app imports this module's routes
    return app.resolve(ticker)


def listing(ticker: str, q: dict, mode: str) -> dict:
    sec = security(ticker)
    years = max(1, min(int(q.get("years") or YEARS_DEFAULT), YEARS_MAX))
    if sec.get("source") == fixtures.SOURCE:
        rows, meta, errors = fixture_rows(), {"source": fixtures.SOURCE, "fetched_at": None, "stale": False}, {}
    elif not sec.get("cd_cvm"):
        raise LookupError(f"{sec['ticker']} sem código CVM (não é companhia aberta brasileira ou cadastro indisponível) / {sec['ticker']} has no CVM code (not a Brazilian listed company or registry unavailable)")
    else:
        rows, meta, errors = ipe_rows(sec["cd_cvm"], years)
    items = []
    for r in select(rows, mode):
        hit = cached(mode, r.get("link") or "")
        items.append({**r, "ai": _summary(hit) if hit else None,
                      **({"pdf": pdfx.summary("rating", r.get("link"))} if mode == "rating" else {})})
    last = date.today().year
    return {"security": sec, "mode": mode, "years": [last - years + 1, last], "items": items,
            "counts": {m: sum(1 for i in items if i["match"] == m) for m in MATCHES[mode]},
            "meta": meta, "errors": errors, "label": LABEL, "notes": notes(mode)}


def h_ratg(q, ticker):
    """RATG: credit-rating agency reports a company filed on CVM IPE (plus filings whose subject names a rating action),
    newest first, with the agency named in the subject and any cached AI reading (agency, grade, outlook, date).

    q: years= IPE years to read, 1–6 (default 3: this year and the two before)."""
    return listing(ticker, q, "rating")


def h_trns(q, ticker):
    """TRNS: earnings-call transcripts a company filed on CVM IPE, newest first, with any cached AI summary. IPE has no
    transcript type: filings naming a transcription (match=explicit) and analyst-presentation filings about the call
    itself, invitations excluded (match=call).

    q: years= IPE years to read, 1–6 (default 3: this year and the two before)."""
    return listing(ticker, q, "transcript")


ROUTES_GET = [
    (r"^/api/ratg/([A-Za-z0-9.\-]+)$", h_ratg),
    (r"^/api/trns/([A-Za-z0-9.\-]+)$", h_trns),
]
ROUTES_POST = [(r"^/api/ipe/ai$", h_ai)]
