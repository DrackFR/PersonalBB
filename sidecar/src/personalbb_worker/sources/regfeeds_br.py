"""REGS feeds of Brazil: CVM, BCB / CMN, SUSEP, PREVIC, Receita Federal, Câmara, Senado and B3 (no key, no login).

Every entry is built with regulatory_feeds.feed(); parsers are pure (no network), build rows with
regulatory_feeds.row() and are registered in PARSERS under names prefixed "br_". Acts are given a readable headline
"<act> — <ementa>" (the sources title them only by number), the act id goes to `ref`, the full ementa to `abstract`.
Dates that come without a time (DOU, act, presentation dates) are read as midnight in Brasília (UTC−3), so the UI
never shows them on the day before.

Sources (live-checked 2026-12-03 through regulatory_feeds.fetch):

- CVM, conteudo.cvm.gov.br RSS (10 items each, links on http://www.cvm.gov.br, rewritten to https://conteudo.cvm.gov.br):
  · legislacao.xml: Resoluções, Deliberações, Ofícios-Circulares, Pareceres de Orientação, Notas Explicativas.
    pubDate is the page MODIFICATION time, so old acts come back when an amendment edits them: the item date is the
    "(Publicada no DOU de dd.mm.yyyy)" date, or the act date of the title, unless the pubDate falls within 10 days of
    it (then the pubDate, which has the time). Old acts that resurface are dropped by the age limit. The lead gives
    the official text links ([PDF] first, then [HTML]) as doc_url, "ALTERADA pela …" (extra.amended_by) and
    "CONSULTA PÚBLICA: SDM 02/25" (extra.consultation, normalised to "SDM 02/2025", the ref of the consultation).
  · audiencias.xml: public consultations SDM (rules) and SNC (accounting pronouncements); "Prazo para Manifestação:
    dd/mm/yyyy" → comment_close, "Fase: …" → extra.phase (Aberta para manifestações | Em análise | Norma
    publicada). pubDate is again the last change (a phase change bumps it).
  · decisoes.xml: extracts of the Colegiado minutes, published weeks after the meeting (meeting date in the title,
    extra.meeting_date). The lead starts with the list of participants: only the "Decisão referente ao Proc./PAS …"
    sentences are kept; process numbers go to extra.processes.
  · informativos_colegiado.xml: weekly board bulletins; no lead, the link is the PDF itself.
  Skipped: sancionadores.xml (frozen, newest item 14 months old), despachos.xml (dead since 2019).
- gov.br news of CVM, SUSEP and PREVIC (parser br_volto). These sites moved to Plone Volto (React SSR): every
  @@search_rss now answers a 404 page and ++api++/@search a maintenance page. The home page carries its state as
  `window.__data={…}` (JSON with bare `undefined`), whose content blocks hold the latest "News Item" teasers (@id,
  title, description, effective, dados_noticia[].categoria). Folder listings are position-ordered and capped at 25 in
  SSR, so the home page is the only way to the newest items. Receita Federal is still Plone classic: its search RSS
  goes through the base govbr parser (news pages only).
- BCB, www.bcb.gov.br:
  · Atom api/feed/app/normativos/normativos?ano={prev_year} (parameter mandatory, HTTP 500 without it; it means "from
    that year on" and the 10 newest entries come first, so the previous year covers the turn of the year; BOM,
    titles "BC - Resolução CMN N° 5.353 de 26/11/2026", links with a double slash). Resolução CMN, Resolução BCB,
    Instrução Normativa BCB; a Resolução CMN row sets regulator "CMN" (the CMN has no channel of its own).
    extra.tipo / extra.numero name the act for the exibenormativo text API
    (api/conteudo/app/normativos/exibenormativo?p1=<tipo>&p2=<numero>). The entry date is the site publication.
  · SharePoint search JSON api/search/app/normativos/buscanormativos (the archive behind the site's search): one
    query for Comunicados (about 13 a day, nearly all auctions, swaps, repo offers, TR/TBF and rural-credit rates,
    term-deposit calls, UPC and the names of people elected to boards: those are dropped by _BCB_NOISE, also because
    they name private persons; what is left is the occasional licensing or market-structure notice) and one for the
    rarer types the Atom feed does not carry (Resolução Conjunta, Portaria Conjunta, Ato do Presidente, Ato Normativo
    Conjunto…; Atos de Diretor that appoint staff or liquidators are denied). An Ato do Presidente that decrees a
    liquidation, intervention or special regime is typed "enforcement". `data` is UTC.
  · Atom api/feed/sitebcb/sitefeeds/atascopat: agendas and minutes of the sanctions committee (COPAS), quarterly.
  Skipped: the consultations list www3.bcb.gov.br/audpub/AudienciasAtivas (an Apache Wicket app that answers every
  request without a session cookie with a 302 to itself: the worker's downloader keeps no cookie jar, see
  AUDPUB_NOTE); the Diário Eletrônico feed (one generic entry a day); notas à imprensa / Copom / REF / RPM / Focus
  (already polled by BI and newsfeed).
- SUSEP and PREVIC BNWeb JSON (bnmapi.exe?router=search, the same library product, self-hosted on
  www2.susep.gov.br and previc.bnweb.org). `exp` is a full-text expression; `sort=codigo desc` is chronological on
  SUSEP only (PREVIC back-filled 1991 CNSP resolutions on top of its codes), so PREVIC sorts on `datadoc desc` (the
  inclusion date; `data_processo desc` returns nothing). Both libraries mix in personnel acts (appointments,
  dismissals, praise) and, at PREVIC, hundreds of portarias approving individual pension-plan statutes: only
  resoluções, circulares, instruções, editais de consulta pública, ofícios-circulares and the portarias whose ementa
  starts with a normative verb are kept. "[Em vigor dd/mm/yy]" in a SUSEP ementa → effective_on. Item link: the
  BNPortal record page (…/bnportal/internet/pt-BR/search/<codigo>); doc_url: the PDF (router=upload/<cod_anexo>).
  Editais and ofícios-circulares restart their numbers every year: their ref gets "/<year>". PREVIC also files CNSP
  resolutions and ministry / BCB portarias (denied there: the CNSP acts come from SUSEP), opens its circular letters
  with "Cumprimentando-o(a) cordialmente," (cut) and pastes ementas from PDFs that lost the "ti" ligature
  ("norma+vos", repaired).
- Receita Federal SIJUT2 (normas.receita.fazenda.gov.br/api/indexacao/ato/pesquisar, POST JSON, dates dd/mm/yyyy;
  ISO dates give HTTP 500): Instruções Normativas (also joint), Pareceres Normativos, Atos Declaratórios
  Interpretativos / Normativos, Atos Conjuntos (RFB/CGIBS, the IBS/CBS reform), Portarias Normativas, Orientações
  Normativas, Consultas Públicas and Soluções de Divergência published in the last 30 days. Left out: Atos
  Declaratórios Executivos (≈ 100 a fortnight, operational), Soluções de Consulta (mostly regional rulings),
  Portarias (administrative), Resoluções CGSN (Simples Nacional). The official viewer is a hash-routed SPA
  (urlVisualizacao …/#/consulta/externa/<id>, whose fragment canonical() would drop): the item link is the legacy
  permalink /sijut2consulta/link.action?idAto=<id>, which the SPA still routes to the act.
- Câmara dos Deputados Dados Abertos v2 /proposicoes: PL, PLP, PEC and MPV of the themes Economia (40) and Finanças
  Públicas e Orçamento (70) with any procedural movement between {since} and {today}, newest ids first (one page of
  100 of about 350 moved in a week: the newest bills; older ones that moved are on the next pages), kept when the
  ementa names a market, financial or tax subject (_LEGIS). The list carries no status and no
  movement date (each would cost one detail call), so an item is dated by its presentation: bills presented more
  than 400 days ago are dropped even when they moved. Agência Câmara news are the BI mirror camara_eco.
- Senado Federal Dados Abertos /processo?numdias=3&tramitando=S (never without a filter: unknown parameters are
  ignored and the whole 9 MB dataset comes back; about 650 matters moved in 3 days, 0.6 MB): PL, PLS, PLC, PLP, PEC,
  MPV with the same subject filter. The item date is the date of the current procedural situation
  (dataSituacaoAtual), so a bill that moves again comes back to the top; situacaoAtual → extra.situation and the lead.
- B3 ofícios circulares and comunicados externos (www.b3.com.br, Lumis CMS, server-rendered list, the latest 10; no
  RSS or JSON exists). Parsed from the accordion items (div.least-content date dd/mm/yy, p.primary-text number and
  kind, p.assunto-oficio subject, p.resumo-oficio summary, the PDF link with spaces in its name); effective dates
  from "entrará em vigor …"/"a partir de …" in the summary. B3's terms allow personal use only: title, link and
  summary, text "none". A layout change raises SourceError (no item found), never a crash.

Not covered: the Diário Oficial da União (in.gov.br answers scripted clients with an F5 "Request Rejected" page;
INLABS needs a registered login), LexML (JavaScript challenge), ANBIMA (no feed, list rendered client-side,
proprietary content), Participa + Brasil (timed out). CADE, Fazenda news and Agência Câmara come from BI (MIRRORS).
"""

import html
import json
import re
import urllib.parse
from datetime import date

from ..net import SourceError
from . import regulatory_feeds as R
from . import research_feeds as rf
from .. import newsfeed

BR_TZ = "-03:00"
CVM_PUB = "Comissão de Valores Mobiliários"
BCB_PUB = "Banco Central do Brasil"
SUSEP_PUB = "Superintendência de Seguros Privados"
PREVIC_PUB = "Superintendência Nacional de Previdência Complementar"
RFB_PUB = "Receita Federal do Brasil"

_BCB_SEARCH = "https://www.bcb.gov.br/api/search/app/normativos/buscanormativos?"
_SUSEP_API = "https://www2.susep.gov.br/safe/scripts/bnweb/bnmapi.exe"
_PREVIC_API = "https://previc.bnweb.org/scripts/bnweb/bnmapi.exe"

# Market, financial and tax subjects of a bill (title + ementa): the Câmara and Senado lists are filtered with it.
_LEGIS = (r"mercados? de capita|valores mobili[aá]rios|\bCVM\b|Banco Central|Conselho Monet[aá]rio|sistema financeiro|"
          r"institui[cç](?:[aã]o|[oõ]es) (?:financeir|de pagamento|banc[aá]ri)|\bbancos?\b(?! de (?:dados|leite|alimentos|sangue|horas))|"
          r"bolsas? de valores|derivativ|fundos? de investimento|fundos? patrimoniai|deb[eê]ntures?|companhias? abertas?|"
          r"sociedades? an[oô]nimas?|governan[cç]a corporativa|t[ií]tulos? (?:p[uú]blicos|de cr[eé]dito|e valores)|securitiza|"
          r"\b(?:CRI|CRA|LCA|LCI|LCD|CDCA|FIDC|FII)s?\b|letras? de cr[eé]dito|imposto|tribut|\bIOF\b|\bCSLL\b|\bIBS\b|\bCBS\b|"
          r"contribui[cç](?:[aã]o|[oõ]es) sociai?s|opera[cç](?:[aã]o|[oõ]es) de cr[eé]dito|cr[eé]dito (?:consignado|rural|imobili)|"
          r"taxas? de juros|juros|c[aâ]mbio|moeda|criptoativ|ativos? virtua|criptomoed|meios? de pagamento|\bPix\b|"
          r"cart[aãõo]+e?s? de cr[eé]dito|seguros? (?:privad|de vida|rural|garantia)|resseguro|previd[eê]ncia complementar|"
          r"apostas de quota fixa|recupera[cç][aã]o judicial|fal[eê]ncia|d[ií]vida p[uú]blica|t[ií]tulos do Tesouro|"
          r"open finance|cooperativas? de cr[eé]dito|Lei n?[ºo°]?\.? ?6\.(?:385|404)")

# Comunicados BCB that are routine market operations, rates or the names of people (dropped).
_BCB_NOISE = re.compile(
    r"leil[aãõo]+e?s?\b|\bswaps?\b|compromissad|oferta p[uú]blica|resultado|retifica|taxas? b[aá]sicas? financeiras|"
    r"taxas? referenciai?s?|\bTR\b|\bTBF\b|taxa legal|fator selic|fator ipca|unidade padr[aã]o de capital|\bUPC\b|"
    r"nomes? (?:aprovados? )?de pessoas|eleitas|nomeadas|interesse em assumir|certificados digitais|"
    r"prazo para conclus[aã]o de inqu[eé]rito|cota[cç](?:[aã]o|[oõ]es)|\bPTAX\b|paridades?|Ofpub|"
    r"cronograma de (?:leil|ofertas)|\bLTN\b|\bNTN|\bLFT\b|taxas? de juros\s*[\"“]|fator de ajuste|dep[oó]sitos volunt[aá]rios",
    re.I)

_MONTHS_PT = {m: i for i, m in enumerate(("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
                                          "setembro", "outubro", "novembro", "dezembro"), 1)}
_MONTHS_PT["marco"] = 3


# ------------------------------------------------------------------ helpers (pure)

def _plain(raw) -> str:
    """HTML (possibly escaped twice, as BCB and CVM send it) as one line of text."""
    t = newsfeed.plain_text(re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", str(raw or "")))
    return re.sub(r"\s+", " ", html.unescape(t) if "&" in t else t).strip()


def _br_day(raw) -> str | None:
    """dd/mm/yyyy, dd.mm.yyyy, dd/mm/yy, ISO or '27 de novembro de 2026' as YYYY-MM-DD."""
    s = str(raw or "").strip()
    m = re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2})$", s) or re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2})\D", s + " ")
    if m and not re.match(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{3}", s):
        try:
            return date(2000 + int(m[3]), int(m[2]), int(m[1])).isoformat()
        except ValueError:
            return None
    m = re.search(r"(\d{1,2})º? de ([a-zç]+) de (\d{4})", s, re.I)
    if m and m[2].lower() in _MONTHS_PT:
        try:
            return date(int(m[3]), _MONTHS_PT[m[2].lower()], int(m[1])).isoformat()
        except ValueError:
            return None
    return R.day(s)


def _at_midnight(raw) -> str:
    """A date without time as midnight in Brasília (ISO with offset), '' when unknown."""
    d = _br_day(raw)
    return f"{d}T00:00:00{BR_TZ}" if d else ""


def _local(raw) -> str:
    """'2026-12-02T12:10' (Brasília time without zone, as the Câmara and Senado APIs write it) with its offset."""
    s = str(raw or "").strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?", s)
    if not m:
        return _at_midnight(s)
    if re.search(r"(Z|[+-]\d{2}:?\d{2})$", s):
        return s
    return f"{m[1]}T{m[2] or '00:00'}{'' if m[2] and m[2].count(':') == 2 else ':00'}{BR_TZ}"


def _headline(act: str, ementa: str | None, n: int = 240) -> str:
    """'<act> — <ementa>' clipped: acts are titled only by their number at the source."""
    act = re.sub(r"\s+", " ", act or "").strip(" -–—:")
    if not ementa:
        return act
    return R.clip(f"{act} — {ementa}", n) or act


_NEW_RULE = re.compile(r"\s*(disp[õo]e|estabelece|institui|regulamenta|disciplina|consolida|aprova o regulamento)\b", re.I)


def _act_type(name: str) -> str | None:
    """REGS document type of a Brazilian act from its kind (None: let the classifier decide)."""
    n = name.lower()
    if re.search(r"consulta p[uú]blica|edital de consulta|audi[eê]ncia (p[uú]blica|restrita)", n):
        return "consultation"
    if re.search(r"parecer|nota explicativa|of[ií]cio[- ]circular|carta[- ]circular|interpretativo|orienta[cç][aã]o normativa|"
                 r"solu[cç][aã]o de (consulta|diverg)", n):
        return "guidance"
    if re.search(r"^(resolu|instru[cç][aã]o|circular\b|portaria normativa|portaria conjunta|ato conjunto|ato normativo|"
                 r"ato declarat[oó]rio normativo|lei\b|decreto)", n):
        return "final"
    if n.startswith("delibera") or n.startswith("decis"):
        return "decision"
    if n.startswith("comunicado"):
        return "notice"
    return None


def _significant(kind: str, ementa: str | None) -> bool:
    """A new framework rule: a resolution (or an RFB / PREVIC / SUSEP instruction, a joint act) that 'dispõe sobre',
    not one that only amends. BCB normative instructions are implementing detail and never count."""
    return bool(re.match(r"(resolu|instru[cç][aã]o\b(?! normativa bcb)|ato conjunto)", kind.lower()) and ementa
                and _NEW_RULE.match(ementa))


def _consultation_ref(raw: str) -> str | None:
    """'SDM 02/25', 'Consulta Pública SNC 05/26' → 'SDM 02/2025' / 'SNC 05/2026'."""
    m = re.search(r"\b(SDM|SNC|SIN|SMI|SEP|SSE)\s*(?:n[ºo°]\s*)?(\d{1,3})/(\d{2,4})\b", raw or "", re.I)
    if not m:
        return None
    year = m[3] if len(m[3]) == 4 else f"20{m[3]}"
    return f"{m[1].upper()} {int(m[2]):02d}/{year}"


def _effective(text: str) -> str | None:
    """'entrará em vigor em 30/11/2026', 'Em 30/11/2026, entrará em vigor', 'a partir de 01/12/2026' → YYYY-MM-DD."""
    m = (re.search(r"(?:entra(?:r[aáã]o?|m)? em vigor|vig[eê]ncia|vigorar[aáã]o?|a partir de)\D{0,25}?(\d{1,2}/\d{1,2}/\d{2,4})", text or "", re.I)
         or re.search(r"(\d{1,2}/\d{1,2}/\d{4})\D{0,20}entrar[aáã]o? em vigor", text or "", re.I))
    return _br_day(m[1]) if m else None


# ------------------------------------------------------------------ CVM (conteudo.cvm.gov.br RSS)

def _cvm_url(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?cvm\.gov\.br/", "https://conteudo.cvm.gov.br/", (url or "").strip())


_CVM_CUT = re.compile(r"\(Publicad[ao]|\(Retificad[ao]|\bALTERAD[AO]S?\b|\bREVOGAD[AO]S?\b|CONSULTA P[UÚ]BLICA\s*:|\[HTML\]|\[PDF\]|"
                      r"\(texto consolidado\)|Prazo para Manifesta|Fase\s*:", re.I)


def _cvm_ementa(text: str) -> str:
    m = _CVM_CUT.search(text)
    out = text[:m.start()] if m else text
    out = re.sub(r"\s*-\s*[^.]{0,80}:\s*$", "", out.strip())  # "… - Resolução CVM 253:" before the links
    return out.strip(" -")


def parse_cvm(feed: dict, text: str, now=None) -> list[dict]:
    """conteudo.cvm.gov.br RSS (legislacao, audiencias, decisoes, informativos_colegiado)."""
    rows = []
    for it in re.split(r"<item[\s>]", text)[1:]:
        it = it.split("</item>")[0]
        title = rf.text_of(it, "title")
        link = _cvm_url(rf.text_of(it, "link"))
        raw_desc = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", rf._tag(it, "description") or "")
        desc = _plain(raw_desc)
        pub = rf.text_of(it, "pubDate")
        kind = re.split(r"\s+(?:CVM\b|n[ºo°]|\d)", title, maxsplit=1)[0].strip()
        act = re.sub(r",?\s+de\s+\d{1,2}º?\s+de\s+[A-Za-zç]+\s+de\s+\d{4}\s*$", "", title).strip()
        act_date = _br_day(title[len(act):]) if act != title else None
        extra: dict = {}
        summary, abstract, raw_date = desc, None, pub
        regs: dict = {}
        if "/feed/audiencias" in feed["url"]:
            summary = abstract = _cvm_ementa(desc)
            close = re.search(r"Prazo para Manifesta[cç][aã]o\s*:\s*(\d{1,2}/\d{1,2}/\d{4})", desc, re.I)
            phase = re.search(r"Fase\s*:\s*([^.]+?)\s*$", desc)
            extra["phase"] = phase[1].strip() if phase else None
            ref = _consultation_ref(title)
            regs = dict(type="consultation", ref=ref or act, comment_close=close[1] if close else None,
                        significant=bool(ref and ref.startswith("SDM")))
            title = _headline(act, summary)
        elif "/feed/decisoes" in feed["url"]:
            sentences = re.findall(r"Decis[aã]o referente a[^;]*?publicada no site em \d{2}\.\d{2}\.\d{4}", desc, re.I)
            summary = abstract = "; ".join(sentences)
            meeting = re.search(r"(\d{2}\.\d{2}\.\d{4})\s*$", title)
            extra["meeting_date"] = _br_day(meeting[1]) if meeting else None
            kind_m = re.search(r"Tipo\s*:\s*(\w+)", desc)
            extra["meeting"] = kind_m[1] if kind_m else None
            extra["processes"] = sorted(set(re.findall(r"(?:Proc\.|PAS|Processo)\s*(?:SEI\s*)?(?:n[ºo°]\s*)?(\d{5}\.\d{6}/\d{4}-\d{2}|[A-Z]{2}\d{4}/\d+)", desc)))
            if title.upper() == title:
                title = re.sub(r"\bcolegiado\b", "Colegiado", title.capitalize())
            regs = dict(type="decision")
        elif "/feed/legislacao" in feed["url"]:
            ementa = summary = abstract = _cvm_ementa(desc)
            dou = re.search(r"Publicad[ao] no DOU(?: extra)? de (\d{2}\.\d{2}\.\d{4})", desc, re.I)
            official = _br_day(dou[1]) if dou else act_date
            seen = rf.parse_date(pub)
            if official and (not seen or abs((seen.date() - date.fromisoformat(official)).days) > 10):
                raw_date = _at_midnight(official)  # an old act edited after an amendment, not a new one
            amended = re.search(r"ALTERAD[AO]S?\s+pel[ao]s?\s+(.+?)(?:\.\s|\.$|$)", desc)
            consult = re.search(r"CONSULTA P[UÚ]BLICA\s*:\s*([A-Z]{3}\s*\d{1,3}/\d{2,4})", desc, re.I)
            extra.update(act_date=act_date, dou_date=_br_day(dou[1]) if dou else None,
                         amended_by=amended[1].strip()[:200] if amended else None,
                         consultation=_consultation_ref(consult[1]) if consult else None)
            links = {k.upper(): html.unescape(v) for v, k in re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>\s*\[(PDF|HTML|DOC)\]', raw_desc, re.I)}
            doc = links.get("PDF") or links.get("HTML")
            regs = dict(type=_act_type(kind), ref=act, doc_url=_cvm_url(urllib.parse.urljoin(feed["url"], doc)) if doc else None,
                        updated_at=pub if raw_date != pub else None, significant=_significant(kind, ementa))
            title = _headline(act, ementa)
        else:  # informativos_colegiado: the link is the PDF, there is no lead
            meeting = re.search(r"Colegiado(?: N[ºo°] ?\d+)? de (\d{2}/\d{2}/\d{4})", title)
            extra["meeting_date"] = _br_day(meeting[1]) if meeting else None
            title = act
        r = R.row(feed, title, link, summary or "", raw_date, now=now, abstract=abstract or None, extra=extra, **regs)
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ gov.br Plone Volto home pages

def _volto_state(text: str, feed: dict) -> dict:
    m = re.search(r"window\.__data\s*=\s*(\{[\s\S]*?\})\s*;?\s*</script>", text)
    if not m:
        raise SourceError(R.SOURCE, f"{feed['id']}: página sem window.__data / page without window.__data")
    raw = re.sub(r"(?<=[:,\[])\s*undefined(?=\s*[,}\]])", "null", m[1])
    try:
        return json.loads(raw)
    except ValueError as e:
        raise SourceError(R.SOURCE, f"{feed['id']}: estado da página ilegível / unreadable page state") from e


def parse_volto(feed: dict, text: str, now=None) -> list[dict]:
    """gov.br (Plone Volto) home page: the 'News Item' teasers of window.__data, of the agency's own site only."""
    state = _volto_state(text, feed)
    base = re.match(r"https://www\.gov\.br/[^/]+/", feed["url"] + "/")
    found: dict[str, dict] = {}

    def walk(o):
        if isinstance(o, dict):
            if o.get("@type") == "News Item" and o.get("effective") and isinstance(o.get("@id"), str):
                found.setdefault(o["@id"], o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(state.get("content") or state)
    rows = []
    for url, o in found.items():
        if base and not url.startswith(base[0]):
            continue
        dn = o.get("dados_noticia") or []
        cat = (dn[0] or {}).get("categoria") if dn and isinstance(dn[0], dict) else None
        extra = {"kicker": o.get("subtitle") or ((dn[0] or {}).get("subtitulo") if dn and isinstance(dn[0], dict) else None),
                 "category": cat}
        r = R.row(feed, _plain(o.get("title") or o.get("Title")), url, _plain(o.get("description") or o.get("Description")),
                  o.get("effective") or "", now=now, cats=[c for c in (cat, o.get("category_title")) if c], extra=extra)
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ BCB (Atom feeds and the normative search JSON)

_BCB_TITLE = re.compile(r"(?P<tipo>.+?)\s+N[º°o]\.?\s*(?P<num>[\d.]+)(?:\s+de\s+(?P<date>\d{2}/\d{2}/\d{4}))?\s*$")
# Atos do Presidente that decree a liquidation, an intervention or a special regime (resolution of an institution).
_RESOLUTION_REGIME = re.compile(r"\s*Decreta (?:a|o) (?:liquida[cç][aã]o|interven[cç][aã]o|regime)", re.I)


def _bcb_url(tipo: str, numero: str) -> str:
    return "https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?" + urllib.parse.urlencode({"tipo": tipo, "numero": numero})


def _bcb_act(feed: dict, title: str, url: str, ementa: str, raw_date: str, now, extra: dict | None = None) -> dict | None:
    m = _BCB_TITLE.match(title)
    extra = dict(extra or {})
    if not m:  # COPAS minutes and other site feeds: keep the title
        return R.row(feed, title, url, ementa, raw_date, now=now, extra=extra)
    tipo, num = m["tipo"].strip(), m["num"]
    extra.update(tipo=tipo, numero=num.replace(".", ""), act_date=_br_day(m["date"]) if m["date"] else None)
    typ = "enforcement" if _RESOLUTION_REGIME.match(ementa or "") else _act_type(tipo)
    r = R.row(feed, _headline(f"{tipo} nº {num}", ementa), url, ementa, raw_date, now=now, type=typ,
              ref=f"{tipo} {num}", significant=_significant(tipo, ementa), abstract=ementa, extra=extra)
    if r and tipo.lower() == "resolução cmn":
        r["regulator"] = "CMN"
    return r


def parse_bcb_atom(feed: dict, text: str, now=None) -> list[dict]:
    """BCB Atom feeds: 'BC - ' prefix, double-slash links, escaped HTML content; normativos get type, ref, act ids."""
    rows = []
    for e in re.split(r"<entry[\s>]", text)[1:]:
        e = e.split("</entry>")[0]
        href = re.search(r"<link\b[^>]*\bhref=[\"']([^\"']+)", e)
        url = re.sub(r"(https://www\.bcb\.gov\.br)/{2,}", r"\1/", html.unescape(href[1]).strip()) if href else ""
        title = re.sub(r"^BC\s*-\s*", "", rf.text_of(e, "title"))
        r = _bcb_act(feed, title, url, _plain(rf._tag(e, "content") or rf._tag(e, "summary") or ""),
                     rf.text_of(e, "published", "updated"), now)
        if r:
            rows.append(r)
    return rows


def parse_bcb_search(feed: dict, text: str, now=None) -> list[dict]:
    """buscanormativos JSON {Rows: [{title, TipodoNormativoOWSCHCS, NumeroOWSNMBR, data, AssuntoNormativoOWSMTXT…}]};
    routine Comunicados (auctions, rates, names of people) are dropped."""
    j = R.json_of(text, feed)
    if not isinstance(j, dict) or not isinstance(j.get("Rows"), list):
        raise SourceError(R.SOURCE, f"{feed['id']}: resposta sem Rows / response without Rows")
    rows = []
    for d in j["Rows"]:
        if not isinstance(d, dict):
            continue
        tipo = (d.get("TipodoNormativoOWSCHCS") or "").strip()
        try:
            numero = str(int(float(d.get("NumeroOWSNMBR") or "")))
        except ValueError:
            continue
        ementa = _plain(d.get("AssuntoNormativoOWSMTXT"))
        if not tipo or (tipo == "Comunicado" and (not ementa or _BCB_NOISE.search(ementa))) or d.get("CanceladoOWSBOOL") == "1":
            continue
        num = f"{int(numero):,}".replace(",", ".")
        r = _bcb_act(feed, f"{tipo} Nº {num}", _bcb_url(tipo, numero), ementa, d.get("data") or "", now,
                     {"department": d.get("ResponsavelOWSText"), "revoked": d.get("RevogadoOWSBOOL") == "1" or None})
        if r:
            rows.append(r)
    return rows


def _bcb_search_url(querytext: str, rowlimit: int) -> str:
    return _BCB_SEARCH + urllib.parse.urlencode({"querytext": querytext, "rowlimit": rowlimit, "startrow": 0,
                                                 "sortlist": "Data1OWSDATE:descending", "refinementfilters": ""},
                                                quote_via=urllib.parse.quote)


# ------------------------------------------------------------------ SUSEP / PREVIC (BNWeb JSON)

_ACRONYMS = {"SUSEP", "CNSP", "PREVIC", "CNPC", "DIORE", "DEATI", "COGER", "CGGPD", "COCAB", "SUPEX"}


def _tidy_act(s: str) -> str:
    """'RESOLUCAO CNSP n.º 498' → 'Resolução CNSP nº 498' (SUSEP writes act names in capitals, without accents)."""
    s = re.sub(r"\bRESOLUCAO\b", "RESOLUÇÃO", re.sub(r"\s+", " ", s or "").strip()).replace("n.º", "nº").replace("/ ", "/")
    s = re.sub(r"\b([A-ZÁÂÃÉÊÍÓÔÕÚÇ]{4,})\b", lambda m: m[1] if m[1] in _ACRONYMS else m[1].capitalize(), s)
    return re.sub(r"\b(DE|DA|DO|DAS|DOS|E)\b", lambda m: m[1].lower(), s)


_BNWEB_KINDS = re.compile(r"^(resolu|circular|instru|edital de consulta|of[ií]cio[- ]circular|portaria|delibera)", re.I)
_BNWEB_PORTARIA = re.compile(r"^\s*(disp[õo]e|divulga|estabelece|altera|regulamenta|define|fica aprovad[oa] o plano)\b", re.I)


def parse_bnweb(feed: dict, text: str, now=None) -> list[dict]:
    """BNWeb library search {pagination, data: [{codigo, titulo, nome_especie, data_documento, data_processo, ementa,
    publicacao, leg_status, anexos[]}]}: normative acts only (no personnel acts, no individual plan approvals)."""
    j = R.json_of(text, feed)
    if not isinstance(j, dict) or not isinstance(j.get("data"), list):
        raise SourceError(R.SOURCE, f"{feed['id']}: resposta sem data / response without data")
    api = feed["url"].split("?")[0]
    portal = re.sub(r"/scripts/bnweb/bnmapi\.exe$", "/bnportal/internet/pt-BR/search/", api)
    rows = []
    for d in j["data"]:
        if not isinstance(d, dict) or not d.get("codigo"):
            continue
        titulo = re.sub(r"\s+", " ", d.get("titulo") or "").strip().rstrip(".")
        kind = (d.get("nome_especie") or re.split(r"\s+n\.?[ºo°]", titulo, maxsplit=1)[0]).strip()
        ementa = _plain(d.get("ementa"))
        if not _BNWEB_KINDS.match(kind) or (kind.lower().startswith("portaria") and not _BNWEB_PORTARIA.match(ementa)):
            continue
        ementa = re.sub(r"(?<=[a-zà-ú])\+(?=[a-zà-ú])", "ti", ementa)  # PDF ligature lost in copy: "norma+vos"
        greeting = re.match(r"Cumprimentando-o(?:\(a\)|s|\(as\)|a)?\s+cordialmente,\s*", ementa, re.I)  # PREVIC letters
        if greeting and len(ementa) > greeting.end():
            ementa = ementa[greeting.end()].upper() + ementa[greeting.end() + 1:]
        act = _tidy_act(re.sub(r",?\s+de\s+\d{1,2}º?\s+de\s+[A-Za-zç]+\s+de\s+\d{4}$", "", titulo))
        kind = _tidy_act(kind)
        year = d.get("anodoc") or (_br_day(d.get("data_documento")) or "")[:4]
        if re.match(r"(edital|of[ií]cio)", kind, re.I) and re.search(r"\d$", act) and year:
            act = f"{act}/{year}"  # their numbers restart every year
        anexos = [a for a in d.get("anexos") or [] if isinstance(a, dict) and a.get("cod_anexo")]
        anexos.sort(key=lambda a: ("fonte" in a, "voto" in str(a.get("arquivo") or "").lower(),
                                   "original" not in str(a.get("descricao") or "").lower()))
        vig = re.search(r"\[\s*Em vigor\s+(\d{1,2}/\d{1,2}/\d{2,4})\s*\]", ementa, re.I)
        extra = {"codigo": d.get("codigo"), "kind": kind, "signed": _br_day(d.get("data_documento")),
                 "publication": d.get("publicacao"), "status": d.get("leg_status")}
        r = R.row(feed, _headline(act, ementa), f"{portal}{d['codigo']}", ementa, _at_midnight(d.get("data_processo") or d.get("data_documento")),
                  now=now, type=_act_type(kind), ref=act, effective_on=_br_day(vig[1]) if vig else None,
                  doc_url=f"{api}?router=upload/{anexos[0]['cod_anexo']}" if anexos else None,
                  significant=_significant(kind, ementa), abstract=ementa, extra=extra)
        if r:
            rows.append(r)
    return rows


def _bnweb_url(api: str, **q) -> str:
    return f"{api}?" + urllib.parse.urlencode(dict(router="search", **q), quote_via=urllib.parse.quote)


# ------------------------------------------------------------------ Receita Federal (SIJUT2)

_SIJUT_TYPES = "42,79,59,10,11,100,65,54,27,73"   # IN, IN Conj., Parecer Normativo, ADI, ADN, Ato Conjunto,
                                                  # Portaria Normativa, Orientação Normativa, Consulta Pública, Sol. Divergência


def parse_sijut(feed: dict, text: str, now=None) -> list[dict]:
    """SIJUT2 search {atos: [{idAto, numeroAto, anoAto, dataAto, dataPublicacao, tipoAto{nomeTipoAto, siglaTipoAto},
    orgaos[{siglaOrgao}], ementa, vigente}]}."""
    j = R.json_of(text, feed)
    if not isinstance(j, dict) or not isinstance(j.get("atos"), list):
        raise SourceError(R.SOURCE, f"{feed['id']}: resposta sem atos / response without atos")
    rows = []
    for a in j["atos"]:
        if not isinstance(a, dict) or not a.get("idAto"):
            continue
        t = a.get("tipoAto") or {}
        name, sigla = (t.get("nomeTipoAto") or "").strip(), (t.get("siglaTipoAto") or "").strip()
        orgs = "/".join(o.get("siglaOrgao") for o in a.get("orgaos") or [] if isinstance(o, dict) and o.get("siglaOrgao"))
        num = f"{a.get('numeroAto')}/{a.get('anoAto')}" if a.get("anoAto") else str(a.get("numeroAto") or "")
        ementa = _plain(a.get("ementa"))
        act = f"{name} {orgs} nº {num}".replace("  ", " ")
        kind = name or sigla
        r = R.row(feed, _headline(act, ementa), f"https://normas.receita.fazenda.gov.br/sijut2consulta/link.action?idAto={a['idAto']}",
                  ementa, _at_midnight(a.get("dataPublicacao") or a.get("dataAto")), now=now, type=_act_type(kind),
                  ref=f"{sigla or name} {orgs} {num}".replace("  ", " "), significant=_significant(kind, ementa), abstract=ementa,
                  extra={"id": a["idAto"], "act_date": _br_day(a.get("dataAto")), "organs": orgs or None,
                         "in_force": {"1": True, "0": False}.get(str(a.get("vigente")))})
        if r:
            rows.append(r)
    return rows


def _sijut_body(types: str) -> dict:
    return {"tipoPesquisa": "", "termo": "", "tipoData": "dataPublicacao", "dataInicio": "{since_dmy}", "dataFim": "{today_dmy}",
            "anoAto": "", "numeroAto": "", "apenasAtosVigentes": False, "apenasAtosInternos": False, "publicado": True,
            "internet": True, "orgaosSelecionados": "", "tiposAtosSelecionados": types,
            "refino": {"tipoAtoFacet": "", "siglaOrgaoFacet": "", "anoAtoFacet": "", "idTipoAtoFacet": ""},
            "ordenacaoColuna": "publicacao", "ordenacaoDirecao": "desc", "paginacaoPaginaAtual": 1,
            "paginacaoQuantidadePorPagina": 50, "skipAggregations": True}


# ------------------------------------------------------------------ Câmara dos Deputados / Senado Federal

def parse_camara(feed: dict, text: str, now=None) -> list[dict]:
    """Dados Abertos v2 /proposicoes {dados: [{id, siglaTipo, numero, ano, ementa, dataApresentacao}]}; the feed's
    allow regex keeps the market / financial / tax bills."""
    j = R.json_of(text, feed)
    if not isinstance(j, dict) or not isinstance(j.get("dados"), list):
        raise SourceError(R.SOURCE, f"{feed['id']}: resposta sem dados / response without dados")
    rows = []
    for d in j["dados"]:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        ref = f"{d.get('siglaTipo')} {d.get('numero')}/{d.get('ano')}"
        ementa = _plain(d.get("ementa"))
        r = R.row(feed, _headline(ref, ementa), f"https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao={d['id']}",
                  ementa, _local(d.get("dataApresentacao")), now=now, ref=ref,
                  significant=d.get("siglaTipo") in ("MPV", "PEC"), abstract=ementa,
                  extra={"id": d["id"], "presented": _br_day(d.get("dataApresentacao"))})
        if r:
            rows.append(r)
    return rows


def parse_senado(feed: dict, text: str, now=None) -> list[dict]:
    """Dados Abertos /processo [{codigoMateria, identificacao, ementa, situacaoAtual, dataSituacaoAtual,
    dataUltimaAtualizacao, autoria, tramitando}]: bills (PL, PLS, PLC, PLP), PECs and MPVs in progress."""
    j = R.json_of(text, feed)
    if not isinstance(j, list):
        raise SourceError(R.SOURCE, f"{feed['id']}: resposta não é uma lista / response is not a list")
    rows = []
    for d in j:
        if not isinstance(d, dict) or not d.get("codigoMateria"):
            continue
        ident = re.sub(r"\s+", " ", d.get("identificacao") or "").strip()
        if not re.match(r"(PL|PLS|PLC|PLP|PEC|MPV) \d", ident) or str(d.get("tramitando") or "Sim").lower() not in ("sim", "s"):
            continue
        ementa = _plain(d.get("ementa"))
        situation = (d.get("situacaoAtual") or "").strip()
        when = _br_day(d.get("dataSituacaoAtual"))
        lead = f"{situation.capitalize()} ({date.fromisoformat(when).strftime('%d/%m/%Y')}). {ementa}" if situation and when else ementa
        r = R.row(feed, _headline(ident, ementa), f"https://www25.senado.leg.br/web/atividade/materias/-/materia/{d['codigoMateria']}",
                  lead, _at_midnight(when) or _local(d.get("dataApresentacao")), now=now, ref=ident,
                  updated_at=_local(d.get("dataUltimaAtualizacao")) or None, significant=ident.startswith(("MPV", "PEC")),
                  abstract=ementa, extra={"situation": situation or None, "situation_date": when, "author": d.get("autoria"),
                                          "presented": _br_day(d.get("dataApresentacao")), "nickname": d.get("apelido")})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ B3 (ofícios circulares, comunicados externos)

def parse_b3(feed: dict, text: str, now=None) -> list[dict]:
    """B3 Lumis list: one <li class="accordion-navigation"> per document."""
    blocks = re.split(r"<li\b[^>]*class=\"accordion-navigation\"", text)[1:]
    rows = []
    for b in blocks:
        b = b[:6000]
        when = re.search(r"class=\"least-content\"[^>]*>\s*(\d{1,2}/\d{1,2}/\d{2,4})", b)
        num = re.search(r"class=\"primary-text\"[^>]*>([\s\S]*?)</p>", b)
        subj = re.search(r"class=\"secondary-text[^\"]*\"[^>]*>([\s\S]*?)</p>", b)
        res = re.search(r"class=\"resumo-oficio\"[^>]*>([\s\S]*?)</p>", b)
        href = re.search(r"<a\b[^>]*href=\"([^\"]+?\.pdf)\"", b, re.I)
        if not (num and href):
            continue
        number = _plain(num[1])
        m = re.match(r"(\d{1,4})-(\d{4})-([A-Z]{2,6})-(.+)$", number)
        kind, ident = (m[4].strip(), f"{m[1]}/{m[2]}-{m[3]}") if m else (number, "")
        subject, summary = _plain(subj[1]) if subj else "", _plain(res[1]) if res else ""
        p = urllib.parse.urlsplit(urllib.parse.urljoin("https://www.b3.com.br/", html.unescape(href[1])))
        url = urllib.parse.urlunsplit((p.scheme, p.netloc, urllib.parse.quote(urllib.parse.unquote(p.path), safe="/()"), p.query, ""))
        typ = "consultation" if re.search(r"audi[eê]ncia (restrita|p[uú]blica)", f"{subject} {summary}", re.I) else None
        r = R.row(feed, f"{kind} {ident}: {subject}".strip(" :") if subject else f"{kind} {ident}".strip(), url, summary,
                  _at_midnight(when[1]) if when else "", now=now, doc="pdf", type=typ, ref=f"{kind} {ident}".strip(),
                  effective_on=_effective(summary), extra={"kind": kind})
        if r:
            rows.append(r)
    if not rows:
        raise SourceError(R.SOURCE, f"{feed['id']}: nenhum ofício na página (layout mudou?) / no item on the page (layout changed?)")
    return rows


PARSERS = {"br_cvm": parse_cvm, "br_volto": parse_volto, "br_bcb_atom": parse_bcb_atom, "br_bcb_search": parse_bcb_search,
           "br_bnweb": parse_bnweb, "br_sijut": parse_sijut, "br_camara": parse_camara, "br_senado": parse_senado,
           "br_b3": parse_b3}


# ------------------------------------------------------------------ registry

def _cvm(fid: str, feed_name: str, name: str, poll: int, **kw) -> dict:
    return R.feed(fid, "CVM", CVM_PUB, name, f"https://conteudo.cvm.gov.br/feed/{feed_name}.xml", jurisdiction="BR",
                  parser="br_cvm", poll=poll, licence=kw.pop("licence", R.BRPUB), lang="pt", text="show", **kw)


def _volto(fid: str, regulator: str, publisher: str, org: str, poll: int) -> dict:
    return R.feed(fid, regulator, publisher, "Notícias (gov.br)", f"https://www.gov.br/{org}/pt-br", jurisdiction="BR",
                  parser="br_volto", poll=poll, licence=R.GOVBR, lang="pt", text="show",
                  note="Plone Volto: notícias lidas do estado SSR da página inicial / news read from the home page SSR state")


FEEDS: list[dict] = [
    # ---- CVM
    _cvm("cvm_legislacao", "legislacao", "Legislação (resoluções, deliberações, ofícios-circulares, pareceres)", 60, core=True),
    _cvm("cvm_audiencias", "audiencias", "Audiências e consultas públicas (SDM, SNC)", 120, type="consultation", core=True),
    _cvm("cvm_decisoes", "decisoes", "Decisões do Colegiado (extratos de ata)", 180, type="decision"),
    _cvm("cvm_informativos", "informativos_colegiado", "Informativos do Colegiado", 360, type="decision", licence=R.GOVBR),
    _volto("cvm_noticias", "CVM", CVM_PUB, "cvm", 120),
    # ---- BCB / CMN
    R.feed("bcb_normativos", "BCB", BCB_PUB, "Normativos (Resoluções CMN e BCB, Instruções Normativas BCB)",
           "https://www.bcb.gov.br/api/feed/app/normativos/normativos?ano={prev_year}", jurisdiction="BR", parser="br_bcb_atom",
           poll=60, licence=R.BRPUB, lang="pt", type="final", text="show", core=True,
           note="?ano= obrigatório e vale 'a partir de': o ano anterior cobre a virada do ano / ?ano= is mandatory and means 'from': the previous year covers the turn of the year"),
    R.feed("bcb_comunicados", "BCB", BCB_PUB, "Comunicados (sem leilões, taxas e nomeações)",
           _bcb_search_url("ContentType:normativo AND contentSource:normativos AND RefinableString03:Comunicado", 50),
           jurisdiction="BR", parser="br_bcb_search", poll=120, licence=R.BRPUB, lang="pt", type="notice", text="show"),
    R.feed("bcb_atos", "BCB", BCB_PUB, "Demais normativos (resoluções conjuntas, portarias conjuntas, atos)",
           _bcb_search_url('ContentType:normativo AND contentSource:normativos AND NOT RefinableString03:Comunicado'
                           ' AND NOT RefinableString03:"Resolução CMN" AND NOT RefinableString03:"Resolução BCB"'
                           ' AND NOT RefinableString03:"Instrução Normativa BCB"', 20),
           jurisdiction="BR", parser="br_bcb_search", poll=360, licence=R.BRPUB, lang="pt", type="notice", text="show",
           deny=r"— (?:Designa servidores|Dispensa e nomeia|Nomeia|Dispensa)\b"),  # staff and liquidator appointments
    R.feed("bcb_copas", "BCB", BCB_PUB, "COPAS — pautas e atas do comitê de processo sancionador",
           "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/atascopat", jurisdiction="BR", parser="br_bcb_atom", poll=720,
           licence=R.BRPUB, lang="pt", type="enforcement", text="show"),
    # ---- SUSEP / CNSP and PREVIC / CNPC
    R.feed("susep_normas", "SUSEP", SUSEP_PUB, "Normas (Resoluções CNSP e SUSEP, circulares, editais de consulta pública)",
           _bnweb_url(_SUSEP_API, exp="RESOLUÇÃO", limit=30, sort="codigo desc", expand="anexos"), jurisdiction="BR",
           parser="br_bnweb", poll=240, licence=R.BRPUB, lang="pt", text="show"),
    _volto("susep_noticias", "SUSEP", SUSEP_PUB, "susep", 240),
    R.feed("previc_normas", "PREVIC", PREVIC_PUB, "Normas (Resoluções PREVIC e CNPC, instruções, ofícios-circulares)",
           _bnweb_url(_PREVIC_API, exp="RESOLUÇÃO", limit=30, sort="datadoc desc", expand="anexos"), jurisdiction="BR",
           parser="br_bnweb", poll=720, licence=R.BRPUB, lang="pt", text="show",
           deny=r"^(Resolu[cç][aã]o CNSP|Portaria (Banco Central|Minist[eé]rio))"),  # CNSP acts come from susep_normas
    _volto("previc_noticias", "PREVIC", PREVIC_PUB, "previc", 360),
    # ---- Receita Federal
    R.feed("rfb_normas", "RFB", RFB_PUB, "Atos normativos (INs, pareceres normativos, ADIs, atos conjuntos RFB/CGIBS)",
           "https://normas.receita.fazenda.gov.br/api/indexacao/ato/pesquisar", jurisdiction="BR", parser="br_sijut", poll=360,
           licence=R.BRPUB, lang="pt", text="show", method="POST", body=_sijut_body(_SIJUT_TYPES),
           headers={"Content-Type": "application/json; charset=UTF-8"}, window=30),
    R.feed("rfb_noticias", "RFB", RFB_PUB, "Notícias (gov.br)",
           "https://www.gov.br/receitafederal/pt-br/@@search_rss?portal_type:list=collective.nitf.content&sort_on=effective&sort_order=reverse",
           jurisdiction="BR", parser="govbr", poll=180, licence=R.GOVBR, lang="pt", text="show"),
    # ---- Legislature (bills on market, financial and tax subjects)
    R.feed("cam_proposicoes", "CAM", "Câmara dos Deputados", "Proposições em tramitação (economia, finanças públicas)",
           "https://dadosabertos.camara.leg.br/api/v2/proposicoes?codTema=40,70&siglaTipo=PL,PLP,PEC,MPV"
           "&dataInicio={since}&dataFim={today}&ordem=DESC&ordenarPor=id&itens=100",
           jurisdiction="BR", parser="br_camara", poll=360, licence=R.BRPUB, lang="pt", type="legislation", text="show",
           allow=_LEGIS, headers={"Accept": "application/json"}, window=7),
    R.feed("sen_processos", "SEN", "Senado Federal", "Matérias com movimentação recente (PL, PLP, PEC, MPV)",
           "https://legis.senado.leg.br/dadosabertos/processo?numdias=3&tramitando=S&v=1",
           jurisdiction="BR", parser="br_senado", poll=360, licence=R.BRPUB, lang="pt", type="legislation", text="show",
           allow=_LEGIS, headers={"Accept": "application/json"}),
    # ---- B3 (exchange rules and notices; personal use only)
    R.feed("b3_oficios", "B3", "B3 S.A. — Brasil, Bolsa, Balcão", "Ofícios circulares e comunicados externos",
           "https://www.b3.com.br/pt_br/regulacao/oficios-e-comunicados/oficios-e-comunicados/", jurisdiction="BR",
           parser="br_b3", poll=240, licence=R.COPY, lang="pt", type="notice", text="none"),
]

# BCB public consultations (www3.bcb.gov.br/audpub/AudienciasAtivas): the only BCB source of consultations ("Data final
# da consulta: dd/mm/yyyy", number "132/2026"). Not listed: the Wicket app answers a request without its JSESSIONID
# cookie with a 302 to itself (urllib then stops with HTTP 302), and regulatory_feeds.download keeps no cookie jar.
AUDPUB_NOTE = "https://www3.bcb.gov.br/audpub/AudienciasAtivas needs a cookie jar (Wicket session); not polled"
