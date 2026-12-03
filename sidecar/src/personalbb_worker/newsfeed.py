"""Brazilian news feed (ported from Soar-Terminal, SOAR-030): official releases (IBGE, BCB, CVM)
and press headlines (outlets' RSS), from an allowlist, each polled on its own interval.

Only metadata and the feed's own lead (≤300 chars) are stored — never the article body; the
story opens on the outlet's site. Every item is:
  - de-duplicated by a stable key "<source>:<guid or url>";
  - checked by the topic filter (news_filter.off_topic; hidden items keep their reason);
  - tagged with topics and tickers by dictionary (no AI);
  - clustered with earlier items about the same event (rare shared title words within 24 h).
A background thread polls due sources while the worker runs.
"""

import email.utils
import html
import json
import math
import re
import threading
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import config, store
from .net import SourceError, get_bytes, get_json, now_iso
from .news_filter import off_topic

RULES_VERSION = "soar-030-3"  # bump after changing filter/topic/ticker rules: stored items are reclassified on start
RETENTION_DAYS = 60
SUMMARY_MAX = 300
PRESS_MAX_AGE_DAYS = 10

# (id, publisher, name, url, kind, poll_minutes, licence note)
SOURCES = [
    ("ibge", "IBGE", "Agência de Notícias: releases e notícias econômicas", "https://servicodados.ibge.gov.br/api/v3/noticias/", "oficial", 15,
     "API pública do IBGE; reprodução com citação da fonte"),
    ("bcb_notas", "BCB", "Notas à imprensa", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/notasImprensa", "oficial", 15, "Feed público do Banco Central"),
    ("bcb_noticias", "BCB", "Notícias", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/noticias", "oficial", 15, "Feed público do Banco Central"),
    ("bcb_copom", "BCB", "Comunicados do Copom", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/comunicadoscopom", "oficial", 15, "Feed público do Banco Central"),
    ("bcb_atas", "BCB", "Atas do Copom", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/atascopom", "oficial", 15, "Feed público do Banco Central"),
    ("cvm_noticias", "CVM", "Notícias da CVM", "https://www.gov.br/cvm/pt-br/@@search_rss", "oficial", 15, "gov.br CC BY-ND 3.0: título, link e descrição oficial"),
    ("infomoney", "InfoMoney", "Últimas notícias", "https://www.infomoney.com.br/feed/", "imprensa", 5, "RSS público do veículo; uso pessoal"),
    ("moneytimes", "Money Times", "Últimas notícias", "https://www.moneytimes.com.br/feed/", "imprensa", 5, "RSS público do veículo; uso pessoal"),
    ("exame", "Exame", "Últimas notícias", "https://exame.com/feed/", "imprensa", 10, "RSS público do veículo; uso pessoal"),
    ("seudinheiro", "Seu Dinheiro", "Últimas notícias", "https://www.seudinheiro.com/feed/", "imprensa", 10, "RSS público do veículo; uso pessoal"),
    ("valor", "Valor", "Últimas notícias", "https://pox.globo.com/rss/valor/", "imprensa", 10, "RSS público (paywall no site); uso pessoal"),
    ("neofeed", "NeoFeed", "Últimas notícias", "https://neofeed.com.br/feed/", "imprensa", 10, "RSS público do veículo; uso pessoal"),
    ("folha_mercado", "Folha", "Mercado", "https://feeds.folha.uol.com.br/mercado/rss091.xml", "imprensa", 15, "RSS público do veículo; uso pessoal"),
    ("g1_economia", "g1", "Economia", "https://g1.globo.com/rss/g1/economia/", "imprensa", 15, "RSS público do veículo; uso pessoal"),
    ("investnews", "InvestNews", "Últimas notícias", "https://investnews.com.br/feed/", "imprensa", 15, "RSS público do veículo; uso pessoal"),
    ("braziljournal", "Brazil Journal", "Últimas notícias", "https://braziljournal.com/feed/", "imprensa", 15, "RSS público do veículo; uso pessoal"),
    ("agenciabrasil", "Agência Brasil", "Economia", "https://agenciabrasil.ebc.com.br/rss/economia/feed.xml", "imprensa", 15, "RSS público da EBC; uso pessoal"),
]
SOURCE_BY_ID = {s[0]: s for s in SOURCES}
ALERT_CATEGORIES = {"Comunicado do Copom", "Ata do Copom"}

_lock = threading.Lock()


def _db():
    conn = store.db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS news_source_state (
      id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, last_polled_at REAL, last_ok TEXT, last_error TEXT, last_count INTEGER);
    CREATE TABLE IF NOT EXISTS news_item (
      key TEXT PRIMARY KEY, source TEXT NOT NULL, category TEXT, title TEXT NOT NULL, url TEXT NOT NULL, summary TEXT,
      published_at TEXT, collected_at TEXT NOT NULL, topics TEXT NOT NULL DEFAULT '[]', tickers TEXT NOT NULL DEFAULT '[]',
      cluster_key TEXT, off_topic TEXT);
    CREATE INDEX IF NOT EXISTS ix_news_item_when ON news_item(coalesce(published_at, collected_at));
    CREATE INDEX IF NOT EXISTS ix_news_item_cluster ON news_item(cluster_key);
    CREATE TABLE IF NOT EXISTS news_item_image (key TEXT PRIMARY KEY, image_url TEXT NOT NULL);
    """)
    return conn


# ---------------------------------------------------------------- text helpers

def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if not 0x300 <= ord(c) <= 0x36F)


def decode_entities(s: str) -> str:
    return html.unescape(re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", s))


def plain_text(raw: str | None) -> str:
    """XML with escaped HTML inside (BCB): decode, strip tags, decode again."""
    s = decode_entities(re.sub(r"<[^>]+>", " ", decode_entities(raw or "")))
    s = re.sub(r"\s+([.,;:!?)])", r"\1", s)
    s = re.sub(r"[​-‍﻿]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def lead(text: str) -> str | None:
    if not text:
        return None
    if len(text) <= SUMMARY_MAX:
        return text
    cut = text[:SUMMARY_MAX]
    sp = cut.rfind(" ")
    return re.sub(r"[\s.,;:…-]+$", "", cut[:sp] if sp > 200 else cut) + "…"


def xml_tag(xml: str, name: str) -> str | None:
    m = re.search(rf"<{re.escape(name)}(?:\s[^>]*)?>([\s\S]*?)</{re.escape(name)}>", xml)
    return m.group(1) if m else None


def norm_name(s: str) -> str:
    s = strip_accents(s).upper()
    s = re.sub(r"EM RECUPERACAO JUDICIAL|EM LIQUIDACAO", " ", s)
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    s = re.sub(r"\b(S A|SA|CIA|COMPANHIA)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def rss_date(raw: str) -> str | None:
    if not raw:
        return None
    dt = None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?", raw):  # Exame: no zone = Brasília time
            dt = datetime.fromisoformat(raw).replace(tzinfo=timezone(timedelta(hours=-3)))
        elif re.match(r"\d{4}-\d{2}-\d{2}", raw):
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        else:
            dt = email.utils.parsedate_to_datetime(raw)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt > datetime.now(timezone.utc) + timedelta(minutes=15):
        return None
    return _iso(dt)


# ---------------------------------------------------------------- fetching / parsing

def get_text(url: str, source: str) -> str:
    for attempt in range(3):
        try:
            buf = get_bytes(url, source, timeout=30, headers={
                "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml"})
            break
        except SourceError as e:
            if (e.status == 429 or (e.status or 0) >= 500) and attempt < 2:
                time.sleep(1.5 * 2 ** attempt)
                continue
            raise
    # Some feeds (Folha) are ISO-8859-1: decode by the XML prologue, falling back from UTF-8.
    head = buf[:200].decode("latin-1")
    m = re.search(r"encoding=[\"']([\w-]+)[\"']", head, re.I)
    if m and m.group(1).lower() in ("iso-8859-1", "latin1", "windows-1252"):
        return buf.decode("cp1252", errors="replace")
    try:
        return buf.decode("utf-8")
    except UnicodeDecodeError:
        return buf.decode("cp1252", errors="replace")


IBGE_PHOTO_CREDIT = re.compile(r"\s*[-–]\s*Foto:\s*[^/]{2,60}/(?:Agência IBGE Notícias|Agência Brasil|Agência Petrobras|Agência Senado|"
                               r"Agência Câmara|Wikimedia [Cc]ommons|Brasil com S|\S+)(?:/Arquivo)?\s+")


IBGE_SITE = "https://agenciadenoticias.ibge.gov.br/"


def ibge_image(imagens) -> str | None:
    """The picture of an IBGE news item: `imagens` is a JSON string whose image_intro (else image_fulltext) is a path on
    the agency's site ("images/agenciadenoticias/…/capa.jpg"), served there over https."""
    try:
        j = json.loads(imagens) if isinstance(imagens, str) else imagens
        path = str((j or {}).get("image_intro") or (j or {}).get("image_fulltext") or "").strip()
    except (ValueError, TypeError, AttributeError):
        return None
    path = re.sub(r"^https?://agenciadenoticias\.ibge\.gov\.br/", "", path, flags=re.I).lstrip("/")
    if not path or ".." in path or not re.fullmatch(r"""[^\r\n\t:?#\\<>"']+\.(jpe?g|png|webp|gif)""", path, re.I) or len(path) > 500:
        return None
    return IBGE_SITE + urllib.parse.quote(path, safe="/%-._~")


def news_ibge(url: str, days: int) -> list[dict]:
    today = datetime.now(timezone(timedelta(hours=-3))).date()
    mdy = lambda d: d.strftime("%m-%d-%Y")
    rows = []
    for page in range(1, 41):
        j = get_json(f"{url}?qtd=30&page={page}&de={mdy(today - timedelta(days=days))}&ate={mdy(today)}", "IBGE")
        for n in j.get("items") or []:
            if n.get("tipo") != "Release" and "economicas" not in str(n.get("editorias") or ""):
                continue
            p = re.search(r"(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2}):(\d{2})", str(n.get("data_publicacao") or ""))
            intro = re.sub(r"\.\s*\.\s", ". ", IBGE_PHOTO_CREDIT.sub(". ", plain_text(n.get("introducao"))))
            published = _iso(datetime(int(p[3]), int(p[2]), int(p[1]), int(p[4]), int(p[5]), int(p[6]),
                                       tzinfo=timezone(timedelta(hours=-3)))) if p else None
            rows.append({"source": "ibge", "key": f"ibge:{n['id']}", "category": n.get("tipo"), "title": plain_text(n.get("titulo")),
                         "url": re.sub(r"^http:", "https:", str(n.get("link"))), "summary": lead(intro), "published_at": published,
                         "image": ibge_image(n.get("imagens"))})
        if not j.get("nextPage") or page >= (j.get("totalPages") or 1):
            break
    return rows


BCB_CATEGORY = {"bcb_notas": "Nota à imprensa", "bcb_noticias": "Notícia", "bcb_copom": "Comunicado do Copom", "bcb_atas": "Ata do Copom"}


def news_bcb(source: str, url: str) -> list[dict]:
    xml = get_text(url, "BCB")
    rows = []
    for e in xml.split("<entry>")[1:]:
        ident = plain_text(xml_tag(e, "id"))
        m = re.search(r'<link[^>]*href="([^"]+)"', e)
        link = decode_entities(m.group(1)) if m else ""
        title = re.sub(r"^BC - Copom (Comunicado|Ata) - ", "", plain_text(xml_tag(e, "title")))
        if title and link:
            rows.append({"source": source, "key": f"bcb:{ident or link}", "category": BCB_CATEGORY.get(source), "title": title, "url": link,
                         "summary": lead(plain_text(xml_tag(e, "content") or xml_tag(e, "summary"))),
                         "published_at": rss_date(plain_text(xml_tag(e, "updated")))})
    return rows


def news_cvm(url: str) -> list[dict]:
    """gov.br RSS lists every site change (attachments, PDFs, images); only news items stay."""
    xml = get_text(f"{url}?sort_on=effective&sort_order=reverse", "CVM")
    rows = []
    for it in xml.split("<item ")[1:]:
        link = plain_text(xml_tag(it, "link"))
        if not re.search(r"/cvm/pt-br/assuntos/noticias/\d{4}/[^/]+$", link) or plain_text(xml_tag(it, "dc:type")) != "Notícia":
            continue
        d = re.search(r"(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2}) GMT([+-])(\d+)", plain_text(xml_tag(it, "dc:date")))
        published = None
        if d:
            tz = timezone(timedelta(hours=int(d[8]) * (1 if d[7] == "+" else -1)))
            published = _iso(datetime(int(d[1]), int(d[2]), int(d[3]), int(d[4]), int(d[5]), int(d[6]), tzinfo=tz))
        rows.append({"source": "cvm_noticias", "key": f"cvm:{link}", "category": "Notícia", "title": plain_text(xml_tag(it, "title")),
                     "url": link, "summary": lead(plain_text(xml_tag(it, "description"))), "published_at": published})
    return rows


def parse_press(source: str, xml: str) -> list[dict]:
    """Generic RSS 2.0 (WordPress, Globo, Folha). Keeps the feed's subtitle/description, truncated;
    items older than 10 days are ignored (long feeds carry old stories)."""
    since = datetime.now(timezone.utc) - timedelta(days=PRESS_MAX_AGE_DAYS)
    rows = []
    for it in re.split(r"<item[\s>]", xml)[1:]:
        title = plain_text(xml_tag(it, "title"))
        guid = plain_text(xml_tag(it, "guid"))
        link = plain_text(xml_tag(it, "link")) or (guid if re.match(r"https?://", guid) else "")
        if not title or not re.match(r"https?://", link):
            continue
        published = rss_date(plain_text(xml_tag(it, "pubDate") or xml_tag(it, "dc:date")))
        if published and datetime.fromisoformat(published.replace("Z", "+00:00")) < since:
            continue
        image = _image_of(it.split("</item>")[0])
        # Images with an escaped caption inside an attribute (WordPress) break tag stripping: remove them first, honouring quotes.
        raw = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", xml_tag(it, "atom:subtitle") or xml_tag(it, "description") or "")
        raw = re.sub(r"<(img|figure|figcaption|source|picture)\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>", " ", raw, flags=re.I)
        raw = re.sub(r"</(figure|figcaption|picture)>", " ", raw, flags=re.I)
        text = plain_text(raw)
        text = re.sub(r"\s*(The post|O post) .{0,300}(appeared first on|apareceu primeiro em) .*$", "", text, flags=re.I)
        text = re.sub(r"\s*\[(…|\.\.\.)\]\s*$", "…", text)
        category = plain_text(xml_tag(it, "category"))[:40] or None
        rows.append({"source": source, "key": f"{source}:{guid or link}", "category": category, "title": title, "url": link,
                     "summary": lead(text), "published_at": published, "image": image})
    return rows


def _image_of(item: str) -> str | None:
    """The picture the feed gives for an item (research_feeds.image_of: media tags, an image enclosure, the first <img>)."""
    from .sources import research_feeds  # late: research_feeds imports this module
    return research_feeds.image_of(item)


def news_press(source: str, url: str, publisher: str) -> list[dict]:
    return parse_press(source, get_text(url, publisher))


# ---------------------------------------------------------------- topics

_OURO_EXCLUDE = re.compile(r"(bola|medalha|globo|luva|chuteira|bota|palma|leao|urso) de $")
# Portuguese first, then the English words of the international stories (the worker's ids stay Portuguese).
NEWS_TOPICS = [
    # 'mercados' also matches "ouro" unless it is a prize ("Bola de Ouro"…): checked in topics_of (Python lookbehinds are fixed-width).
    ("mercados", re.compile(r"\b(ibovespa|bolsas?(?! familia)|acoes|wall street|nasdaq|dow jones|s&p 500|petroleo|minerio de ferro|commodities|"
                            r"bitcoin|criptomoedas?|juros futuros|di futuro|"
                            r"stocks?|equities|shares (?:rise|fall|jump|drop|slide|sink|surge|soar|tumble|climb|rally)|stock market|bond yields?|treasur(?:y|ies) yields?|treasuries|"
                            r"sell-?off|bull market|bear market|futures|gold prices?|copper|crude|brent|cryptocurrenc(?:y|ies)|crypto|ethereum|hedge funds?|investors)\b")),
    ("empresas", re.compile(r"\b(lucro|prejuizo|balanco|dividendos|jcp|proventos|recompra|ipo|follow-on|fusao|aquisicao|debentures|guidance|ebitda|"
                            r"receita liquida|recuperacao judicial|"
                            r"earnings|quarterly results|profits?|revenue|buybacks?|dividends?|chief executive|ceo|layoffs|bankruptcy|"
                            r"results beat|outlook (?:cut|raised)|job cuts)\b")),
    ("inflacao", re.compile(r"\b(ipca|ipca-15|inpc|igp-?m|igp-?di|inflacao|deflacao|precos ao consumidor|indice de precos|custo da construcao|sinapi|"
                            r"inflation|deflation|consumer prices?|cpi|pce|producer prices?)\b")),
    ("juros", re.compile(r"\b(selic|copom|juros|politica monetaria|taxa basica|"
                         r"interest rates?|rate (?:cuts?|hikes?)|monetary policy|fomc|federal reserve|fed(?:'s)?|ecb|bank of england|boj|bank of japan|central banks?|basis points)\b")),
    ("cambio", re.compile(r"\b(cambio|cambial|dolar|ptax|setor externo|reservas internacionais|balanco de pagamentos|transacoes correntes|"
                          r"currenc(?:y|ies)|dollar (?:rises|falls|gains|slips|index|strength|weakness|rallies)|the dollar|yen|euro (?:rises|falls|gains|slips)|sterling|yuan|renminbi|forex|foreign exchange)\b")),
    ("pib", re.compile(r"\b(pib|produto interno bruto|contas nacionais|ibc-br|atividade economica|gdp|gross domestic product|economic growth|recession)\b")),
    ("emprego", re.compile(r"\b(desemprego|desocupacao|emprego|pnad|mercado de trabalho|caged|rendimento medio|reajustes salariais|ocupados|"
                           r"unemployment|jobless|payrolls?|job openings|labou?r market|jobs report|wage growth|hiring)\b")),
    ("fiscal", re.compile(r"\b(fiscal|divida publica|resultado primario|arrecadacao|tesouro nacional|orcamento|deficit|superavit|"
                          r"budget|government debt|public debt|tariffs?|tax (?:cuts?|hikes?|bill|plan)|spending bill|government shutdown)\b")),
    ("atividade", re.compile(r"\b(industria|industrial|varejo|varejista|comercio|servicos|safra|producao agricola|construcao civil|"
                             r"retail sales|manufacturing|factory (?:orders|output|activity)|industrial production|pmi|home sales|housing starts|consumer (?:spending|confidence|sentiment)|exports?|imports?)\b")),
    ("credito", re.compile(r"\b(credito|inadimplencia|endividamento|open finance|pix|cooperativas de credito|"
                           r"loans?|lending|credit markets?|private credit|defaults?|delinquenc(?:y|ies)|junk bonds?|high-yield)\b")),
    ("regulacao", re.compile(r"\b(resolucao|resolucoes|consulta publica|regulamentacao|regras|norma|normas|termo de compromisso|julgamento|colegiado|cmn|"
                             r"regulators?|regulations?|antitrust|lawsuits?|sues|sued|probe|court|fined?|settlement|sanctions?|securities and exchange commission|ftc|doj|compliance)\b")),
    ("negocios", re.compile(r"\b(fus(?:ao|oes)|aquisic(?:ao|oes)|adquire|opa|joint venture|oferta publica|ipo|follow-on|"
                            r"m&a|mergers?|acquisitions?|acquires?|to acquire|to buy|takeovers?|buyouts?|private equity|stake|deal to|bid for|spin-?off|raises \$|ipos|going public|go public|divest\w*)\b")),
    ("financeiro", re.compile(r"\b(bancos?(?! central)|bradesco|itau|santander|fintechs?|seguradoras?|gestoras?|fundos? de investimento|"
                              r"banks?|banking|lenders?|wall street banks?|jpmorgan|goldman sachs|morgan stanley|citigroup|insurers?|insurance|asset managers?|blackrock|blackstone|kkr|hedge funds?|fintech)\b")),
    ("tecnologia", re.compile(r"\b(tecnologia|inteligencia artificial|semicondutores|data centers?|startups?|software|"
                              r"artificial intelligence|ai|chipmakers?|chips?|semiconductors?|nvidia|openai|anthropic|microsoft|google|alphabet|apple|meta platforms|amazon web services|tech(?:nology)? (?:stocks|giants?|companies|shares)|cyber\w*|cloud computing)\b")),
    ("energia", re.compile(r"\b(petroleo|gas natural|energia|petrobras|opep|combustive(?:l|is)|usinas?|eletric[ao]s?|"
                           r"oil (?:prices?|output|producers?|companies)|crude|brent|opec\+?|natural gas|lng|refiner(?:y|ies)|pipelines?|electricity|power grid|nuclear|energy)\b")),
    ("esg", re.compile(r"\b(esg|sustentabilidade|mudancas climaticas|creditos? de carbono|descarbonizacao|transicao energetica|energia (?:solar|eolica|renovavel)|desmatamento|"
                       r"climate|carbon|emissions|net[- ]zero|renewables?|solar (?:power|panels?|farms?|energy|projects?|ppas?|capacity|plants?|modules?)|wind (?:farm|power|energy)|sustainab\w+|clean energy|green bonds?|deforestation|biodiversity)\b")),
]
TOPIC_LABEL = {"mercados": "Mercados", "empresas": "Empresas", "inflacao": "Inflação", "juros": "Juros", "cambio": "Câmbio", "pib": "PIB",
               "emprego": "Emprego", "fiscal": "Fiscal", "atividade": "Atividade", "credito": "Crédito", "regulacao": "Regulação",
               "negocios": "Negócios", "financeiro": "Financeiro", "tecnologia": "Tecnologia", "energia": "Energia", "esg": "ESG"}


def _gold(t: str) -> bool:
    return any(not _OURO_EXCLUDE.search(t[:m.start()]) for m in re.finditer(r"\bouro\b", t))


def topics_of(text: str) -> list[str]:
    t = strip_accents(text).lower()
    return [k for k, rx in NEWS_TOPICS if rx.search(t) or (k == "mercados" and _gold(t))]


def topic_scores(title: str, summary: str | None = None) -> dict[str, int]:
    """{topic: 3 × distinct words of it in the title + those of the lead}: the strongest is the story's main topic."""
    a, b = strip_accents(title or "").lower(), strip_accents(summary or "").lower()
    out = {}
    for k, rx in NEWS_TOPICS:
        n = 3 * (len({m.group(0) for m in rx.finditer(a)}) + (1 if k == "mercados" and _gold(a) else 0)) + len({m.group(0) for m in rx.finditer(b)})
        if n:
            out[k] = n
    return out


# ---------------------------------------------------------------- ticker tagging (dictionary, no AI)

# Ambiguous names (common words, cities, regions) stay out; short names only count in capitals.
ALIAS_STOP = {"BRASIL", "VALE", "AMAZONIA", "MERCANTIL", "MUNDIAL", "SAO CARLOS", "SAO MARTINHO", "RIACHUELO", "PARANAPANEMA", "CAMBUCI",
              "ESTRELA", "CRISTAL", "AZUL", "RENOVA", "VIVER", "VESTE", "LIGHT", "VALID", "CEDRO", "PORTO SEGURO", "MELHOR SP", "NORD BRASIL",
              "FICA", "EVEN", "CASH", "PINE", "COMPASS", "TENDA", "GPS", "CEB", "CEG", "CBA", "IMC", "BRAVA", "MINERVA", "NATURA",
              "EQUATORIAL", "HIDROVIAS", "UNICASA", "ALFA HOLDING"}
EXTRA_ALIASES = [("ITAU UNIBANCO", "ITUB"), ("BANCO DO BRASIL", "BBAS"), ("BTG PACTUAL", "BPAC"), ("SANTANDER", "SANB"),
                 ("MAGAZINE LUIZA", "MGLU"), ("RAIA DROGASIL", "RADL"), ("ELETROBRAS", "AXIA"), ("IRB", "IRBR"), ("CSN", "CSNA")]
SYMBOL_RX = re.compile(r"^[A-Z]{4}(11|[3-8])$")
_dict_cache: dict = {"at": 0.0, "dict": None}


def ticker_dict() -> dict:
    if _dict_cache["dict"] and time.time() - _dict_cache["at"] < 6 * 3600:
        return _dict_cache["dict"]
    secs = store.rows("SELECT ticker, cd_cvm FROM security WHERE cd_cvm IS NOT NULL")
    symbols = {s["ticker"] for s in secs if SYMBOL_RX.match(s["ticker"])}
    by_code: dict[str, list[str]] = {}
    codes_of_cvm: dict[str, set[str]] = {}
    for s in sorted(secs, key=lambda x: x["ticker"]):
        if s["ticker"] in symbols:
            by_code.setdefault(s["ticker"][:4], []).append(s["ticker"])
            codes_of_cvm.setdefault(s["cd_cvm"], set()).add(s["ticker"][:4])
    aliases, legal = [], []

    def add(alias: str, code: str):
        a = re.sub(r"\s+(S/A|S\.A\.?|SA|ON|PART)$", "", strip_accents(alias).upper()).strip()
        if len(a) < 3 or a in ALIAS_STOP or code not in by_code or a.isdigit():
            return
        rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(a).replace(r"\ ", r"\s+").replace(" ", r"\s+") + r"(?![A-Za-z0-9])", re.I)
        aliases.append((rx, len(a) < 5, code))

    for c in store.rows("SELECT cd_cvm, name, trade_name FROM company"):
        for code in codes_of_cvm.get(c["cd_cvm"], ()):
            if c["trade_name"]:
                add(c["trade_name"], code)
            n = norm_name(c["name"] or "")
            if len(n) >= 12 and " " in n:
                legal.append((n, code))
    for a, code in EXTRA_ALIASES:
        add(a, code)
    d = {"symbols": symbols, "by_code": by_code, "aliases": aliases, "legal": legal}
    _dict_cache.update(at=time.time(), dict=d)
    return d


def tickers_of(text: str, d: dict) -> list[str]:
    out = {m.group(0) for m in re.finditer(r"\b[A-Z]{4}(?:11|[3-8])\b", text) if m.group(0) in d["symbols"]}
    codes = set()
    plain = strip_accents(text)
    for rx, short, code in d["aliases"]:
        m = rx.search(plain)
        if m and (m.group(0) == m.group(0).upper() if short else m.group(0)[:1].isupper()):
            codes.add(code)
    norm = f" {norm_name(text)} "
    for name, code in d["legal"]:
        if f" {name} " in norm:
            codes.add(code)
    for c in codes:
        out.update(d["by_code"].get(c, []))
    return sorted(out)


# ---------------------------------------------------------------- clustering (same story, no AI)

TITLE_STOP = set(("para com por pelo pela pelos pelas sobre apos ate entre como mais menos que quem qual quando onde sem sob tem ter sao foi era sera vai "
                  "dos das nos nas aos uma uns umas seu sua seus suas este esta esse essa isso diz dizem veja entenda saiba confira hoje ontem agora ano anos dia dias "
                  "brasil brasileiro brasileira governo novo nova").split())


def title_words(title: str) -> set[str]:
    t = re.sub(r"[^a-z0-9%$ ]+", " ", strip_accents(title).lower())
    return {w for w in t.split(" ") if (len(w) >= 3 or re.search(r"\d", w)) and w not in TITLE_STOP}


def story_matcher(titles: list[set[str]]):
    """IDF weights over the recent headlines: on a day with a dominant theme those words barely count
    and only what distinguishes the event (Argentina, ETF, Petrobras, circuit breaker) clusters."""
    df: dict[str, int] = {}
    for t in titles:
        for w in t:
            df[w] = df.get(w, 0) + 1
    n = max(len(titles), 1)
    idf = lambda w: math.log((n + 1) / (df.get(w, 0) + 1))
    rare_limit = max(4, n * 0.02)
    weight = lambda s: sum(idf(w) for w in s)

    def same(a: dict, b: dict) -> bool:
        if abs(a["at"] - b["at"]) > 24 * 3600:
            return False
        shared = rare = 0.0
        for w in a["words"]:
            if w in b["words"]:
                shared += idf(w)
                if df.get(w, 0) <= rare_limit:
                    rare += 1
        overlap = shared / max(min(weight(a["words"]), weight(b["words"])), 1e-9)
        shared_ticker = any(t in b["tickers"] for t in a["tickers"])
        return (rare >= 2 and overlap >= 0.45) or (shared_ticker and rare >= 1 and overlap >= 0.4)

    return same


def _epoch(iso: str | None) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else time.time()


# ---------------------------------------------------------------- ingestion

def _state() -> dict[str, dict]:
    _db()
    return {r["id"]: r for r in store.rows("SELECT * FROM news_source_state")}


def _fetch(src) -> list[dict]:
    sid, publisher, _, url, kind, _, _ = src
    if sid == "ibge":
        return news_ibge(url, 2)
    if sid.startswith("bcb_"):
        return news_bcb(sid, url)
    if sid == "cvm_noticias":
        return news_cvm(url)
    return news_press(sid, url, publisher)


def poll(force: bool = False) -> dict:
    """Poll due sources (each respects its own interval), classify, tag, cluster and store."""
    if config.MODE == "fixtures":
        return {"polled": 0, "new": 0}
    from . import connectors  # late: connectors imports newsfeed lazily too
    if "news" in connectors.disabled():
        return {"polled": 0, "new": 0, "clustered": 0, "off_topic": 0, "sources": {}, "notes": ["desativado em SOURCES"]}
    with _lock:
        conn = _db()
        state = _state()
        due = [s for s in SOURCES if state.get(s[0], {}).get("enabled", 1)
               and (force or not state.get(s[0], {}).get("last_polled_at") or time.time() - state[s[0]]["last_polled_at"] >= (s[5] - 1) * 60)]
        if not due:
            return {"polled": 0, "new": 0}
        rows, counts, notes = [], {}, []

        def run(src):
            try:
                return src[0], _fetch(src), None
            except Exception as e:  # one broken feed never stops the others
                return src[0], [], str(e)[:160]

        with ThreadPoolExecutor(max_workers=6) as pool:
            for sid, got, err in pool.map(run, due):
                counts[sid] = len(got)
                rows += got
                if err:
                    notes.append(f"{sid}: {err}")
                conn.execute("INSERT INTO news_source_state(id, enabled, last_polled_at, last_ok, last_error, last_count) VALUES (?,1,?,?,?,?) "
                             "ON CONFLICT(id) DO UPDATE SET last_polled_at=excluded.last_polled_at, last_error=excluded.last_error, "
                             "last_count=excluded.last_count, last_ok=coalesce(excluded.last_ok, news_source_state.last_ok)",
                             (sid, time.time(), None if err else now_iso(), err, len(got)))
        d = ticker_dict()
        uniq = {r["key"]: r for r in rows}.values()
        for r in uniq:
            text = f"{r['title']} {r['summary'] or ''}"
            r.update(topics=topics_of(text), tickers=tickers_of(text, d), off_topic=off_topic(r["url"], r["category"], r["title"]))
        known = {k for (k,) in conn.execute(f"SELECT key FROM news_item WHERE key IN ({','.join('?' * len(uniq))})", [r["key"] for r in uniq])} if uniq else set()
        fresh = sorted((r for r in uniq if r["key"] not in known), key=lambda r: r["published_at"] or "")
        old = [r for r in uniq if r["key"] in known]

        # A new item joins the cluster of a similar one from the last 48 h (or of another new one from this poll);
        # otherwise it opens its own. Off-topic items keep their own cluster and attract nothing.
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        recent = store.rows("SELECT key, cluster_key, title, tickers, published_at, collected_at FROM news_item "
                            "WHERE collected_at >= ? AND off_topic IS NULL", (cutoff,)) if fresh else []
        pool_refs = [{"key": r["key"], "cluster": r["cluster_key"] or r["key"], "words": title_words(r["title"]),
                      "tickers": json.loads(r["tickers"]), "at": _epoch(r["published_at"] or r["collected_at"])} for r in recent]
        fresh_refs = [{"key": r["key"], "cluster": r["key"], "words": title_words(r["title"]), "tickers": r["tickers"],
                       "at": _epoch(r["published_at"])} for r in fresh]
        same = story_matcher([p["words"] for p in pool_refs + fresh_refs])
        now = now_iso()
        for r, ref in zip(fresh, fresh_refs):
            if not r["off_topic"]:
                match = next((p for p in pool_refs if p["key"] != r["key"] and same(ref, p)), None)
                if match:
                    ref["cluster"] = match["cluster"]
                pool_refs.append(ref)
            conn.execute("INSERT OR IGNORE INTO news_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (r["key"], r["source"], r["category"], r["title"], r["url"], r["summary"], r["published_at"], now,
                          json.dumps(r["topics"]), json.dumps(r["tickers"]), ref["cluster"], r["off_topic"]))
        # The feed's picture of an item (TOP's Spotlight) lives beside news_item: its positional INSERT stays as older workers write it.
        for r in uniq:
            if r.get("image"):
                conn.execute("INSERT INTO news_item_image(key, image_url) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET image_url=excluded.image_url",
                             (r["key"], r["image"]))
        # Known items: refresh title/lead/tags if the source corrected them, keeping the cluster and collected_at.
        for r in old:
            conn.execute("UPDATE news_item SET category=?, title=?, url=?, summary=?, published_at=?, topics=?, tickers=?, off_topic=? WHERE key=?",
                         (r["category"], r["title"], r["url"], r["summary"], r["published_at"], json.dumps(r["topics"]),
                          json.dumps(r["tickers"]), r["off_topic"], r["key"]))
        conn.execute("DELETE FROM news_item WHERE collected_at < ?", ((datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).isoformat(),))
        conn.execute("DELETE FROM news_item_image WHERE key NOT IN (SELECT key FROM news_item)")
        conn.commit()
        return {"polled": len(due), "sources": counts, "new": len(fresh), "clustered": sum(1 for r, f in zip(fresh, fresh_refs) if f["cluster"] != r["key"]),
                "with_ticker": sum(1 for r in uniq if r["tickers"]), "off_topic": sum(1 for r in fresh if r["off_topic"]), "notes": notes[:5]}


def reclassify() -> int:
    """Re-run topics, ticker tags and the topic filter on stored items (after changing the rules)."""
    with _lock:
        conn = _db()
        _dict_cache["dict"] = None
        d = ticker_dict()
        n = 0
        for r in store.rows("SELECT key, category, title, url, summary FROM news_item"):
            text = f"{r['title']} {r['summary'] or ''}"
            conn.execute("UPDATE news_item SET topics=?, tickers=?, off_topic=? WHERE key=?",
                         (json.dumps(topics_of(text)), json.dumps(tickers_of(text, d)), off_topic(r["url"], r["category"], r["title"]), r["key"]))
            n += 1
        conn.commit()
        store.kv_set("news:rules", RULES_VERSION)
        return n


def start_poller(interval: float = 60) -> None:
    """Background polling while the worker runs; reclassifies stored items when the rules changed."""
    if config.MODE == "fixtures":
        return

    def loop():
        if store.kv_get("news:rules") != RULES_VERSION:
            try:
                reclassify()
            except Exception:
                pass
        while True:
            try:
                poll()
            except Exception:
                pass
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="news-poller").start()


# ---------------------------------------------------------------- feed (read side)

def search_terms(q: str | None) -> list[list[str]]:
    """Search box terms: "dólar|câmbio;copom" = (dólar OR câmbio) AND copom, accents and case ignored."""
    terms = []
    for part in (q or "").split(";"):
        alts = [strip_accents(a.replace("_", " ")).casefold().strip() for a in part.split("|")]
        if alts := [a for a in alts if a]:
            terms.append(alts)
    return terms


def matches(r: dict, terms: list[list[str]]) -> bool:
    text = strip_accents(" ".join([r.get("title") or "", r.get("summary") or "", " ".join(r.get("tickers") or [])])).casefold()
    return all(any(a in text for a in alts) for alts in terms)


def feed(kind: str | None = None, publisher: str | None = None, topic: str | None = None, ticker: str | None = None,
         hours: int = 72, limit: int = 150, q: str | None = None) -> dict:
    """Grouped feed: the first publication of a story leads; other outlets that ran it follow
    (one per outlet); groups are ordered by their latest item. `topic` and `publisher` take one value or several
    separated by commas (any of them); `q` filters by search terms (search_terms)."""
    _db()
    state = _state()
    enabled = [s for s in SOURCES if state.get(s[0], {}).get("enabled", 1)]
    allowed = {s[0] for s in enabled if not kind or s[4] == kind}
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    items = store.rows("SELECT n.*, i.image_url IS NOT NULL AS img FROM news_item n LEFT JOIN news_item_image i ON i.key = n.key "
                       "WHERE n.off_topic IS NULL AND coalesce(n.published_at, n.collected_at) >= ?", (since,))
    hidden = store.rows("SELECT off_topic AS reason, COUNT(*) AS n FROM news_item WHERE off_topic IS NOT NULL AND collected_at >= ? GROUP BY off_topic", (since,))
    out = []
    enabled_ids = {s[0] for s in enabled}
    terms = search_terms(q)
    topics = {x.strip().lower() for x in (topic or "").split(",") if x.strip()}
    # Outlet names arrive from command tails in upper case ("G1", "MONEY TIMES"): compare case-insensitively.
    outlets = {x.strip().casefold() for x in (publisher or "").split(",") if x.strip()}
    topic_stories: dict[str, set] = {t: set() for t in TOPIC_LABEL}
    for r in items:
        src = SOURCE_BY_ID.get(r["source"])
        if not src or r["source"] not in enabled_ids:
            continue
        r["topics"], r["tickers"] = json.loads(r["topics"]), json.loads(r["tickers"])
        # Topic choices come from every story in the window, not from the filtered result
        # (as in Soar): picking a filter must never make the other choices disappear.
        for tp in r["topics"]:
            topic_stories.setdefault(tp, set()).add(r["cluster_key"] or r["key"])
        if r["source"] not in allowed or (outlets and src[1].casefold() not in outlets):
            continue
        if (topics and topics.isdisjoint(r["topics"])) or (ticker and ticker.upper() not in r["tickers"]):
            continue
        if terms and not matches(r, terms):
            continue
        out.append({**r, "publisher": src[1], "kind": src[4], "when": r["published_at"] or r["collected_at"],
                    "alert": r["category"] in ALERT_CATEGORIES})
    groups: dict[str, list] = {}
    for r in out:
        groups.setdefault(r["cluster_key"] or r["key"], []).append(r)
    result = []
    for g in groups.values():
        g.sort(key=lambda x: x["when"])
        seen = {g[0]["publisher"]}
        others = []
        for x in g[1:]:  # one item per outlet (the same outlet may repeat the story in updates)
            if x["publisher"] not in seen:
                seen.add(x["publisher"])
                others.append({"publisher": x["publisher"], "title": x["title"], "url": x["url"]})
        lead_ = g[0]
        result.append({**{k: lead_[k] for k in ("key", "source", "publisher", "kind", "category", "title", "url", "summary", "published_at",
                                                 "collected_at", "topics", "alert")},
                       "tickers": sorted({t for x in g for t in x["tickers"]}), "others": others, "latest": g[-1]["when"],
                       "img": any(x["img"] for x in g)})
    result.sort(key=lambda x: x["latest"], reverse=True)
    present_topics = [t for t in TOPIC_LABEL if topic_stories.get(t)]
    sources = source_catalogue(state)
    return {"groups": result[:limit], "total_groups": len(result), "items": len(out), "hidden": {h["reason"]: h["n"] for h in hidden},
            "topics": [{"id": t, "label": TOPIC_LABEL[t], "stories": len(topic_stories[t])} for t in present_topics],
            "publishers": sorted({s[1] for s in enabled if not kind or s[4] == kind}), "sources": sources, "rules": RULES_VERSION}


def source_catalogue(state=None):
    """Configured RSS sources, including their current polling state."""
    if state is None:
        _db()
        state = _state()
    return [{"id": s[0], "publisher": s[1], "name": s[2], "kind": s[4], "poll_minutes": s[5], "licence": s[6],
                "enabled": bool(state.get(s[0], {}).get("enabled", 1)), "last_ok": state.get(s[0], {}).get("last_ok"),
                "last_error": state.get(s[0], {}).get("last_error"), "last_count": state.get(s[0], {}).get("last_count")} for s in SOURCES]


def set_enabled(sid: str, enabled: bool) -> dict:
    if sid not in SOURCE_BY_ID:
        raise LookupError(f"fonte desconhecida: {sid}")
    conn = _db()
    conn.execute("INSERT INTO news_source_state(id, enabled) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled",
                 (sid, 1 if enabled else 0))
    conn.commit()
    return {"id": sid, "enabled": enabled}
