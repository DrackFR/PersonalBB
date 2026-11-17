"""MNA: M&A deal scanner — SEC EDGAR deal filings (US) and CVM IPE material facts (Brazil), grouped into deals.

US (SEC EDGAR full-text search, efts.sec.gov/LATEST/search-index, same contact User-Agent and fair-access budget as
every other SEC call: net.py paces "SEC EDGAR" requests, and this module adds its own gap on top):
  - high confidence: S-4, DEFM14A/PREM14A (and the 14C information statements), SC TO-T, SC 14D9, SC 13E3
  - medium: 425 communications, SC TO-C, 8-K items 1.01 / 2.01 / 1.02 / 5.01 that mention a merger or purchase
    agreement, Schedule 13D (XML era: "SCHEDULE 13D") with activist / deal wording, SC TO-I only when it mentions a
    merger or Rule 13e-3 (most issuer tender offers are buybacks and fund repurchases)
  - 25-NSE (delisting) only updates the status of a deal already found (probable completion)
  Parties come from the filing's entity list: EDGAR lists the SUBJECT company first and the FILED-BY entities after,
  so on schedules / 425 the first entity is the target and the others the bidder. Single-filer forms get a role by
  form (proxy / 14D9 = target, S-4 = acquirer); for 8-K / 425 the press release wording decides when it can.
  Deal value: regex over the fee exhibit ("Transaction Valuation"), the 8-K / 425 text or press release (enterprise
  / equity / transaction value, aggregate consideration, "$X per share in cash"); otherwise marked unparsed.
  The first scan of a window runs in a background thread (≈15–25 search requests, then up to MAX_DOCS documents per
  round); later refreshes only re-read the last OVERLAP_DAYS (incremental). Results are kept in sqlite.

Brazil (CVM IPE open-data file, the same raw file ALRT / DOCS use — delivery DATE only, a few days behind RAD):
  Fato Relevante, Comunicado ao Mercado (not the art. 12 holding declarations), OPA documents and the "Protocolo e
  Justificação de Incorporação, Fusão ou Cisão" create deals; board / shareholder meeting documents only attach to a
  deal of the same company. Classification is keyword-based on the subject (accent-folded): incorporação (de ações),
  fusão, cisão, alienação de controle, OPA, joint venture, memorando de entendimentos, aquisição, alienação / venda.

Everything here is keyword / pattern based: false positives (a credit agreement terminated at closing, a fund's
self-tender, an internal reorganisation) and misses are expected; the UI says so.
"""

import html
import json
import re
import threading
import time
import unicodedata
import urllib.parse
import zipfile
from datetime import date, timedelta

from . import config, kvcache, store
from .net import SourceError, cached_file, get_bytes, get_json, now_iso
from .sources import cvm, edgar

FTS_URL = "https://efts.sec.gov/LATEST/search-index"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
DEFAULT_DAYS = 30
MAX_DAYS = 365
COMPANY_DAYS = 365
US_TTL = 30 * 60          # re-read the newest days at most every 30 min (EFTS indexes with some lag)
OVERLAP_DAYS = 3          # incremental refresh re-reads this many days back
RETRY_AFTER_FAIL = 120    # a failed background scan is not retried before this
PAGE = 100                # EFTS page size
MAX_PAGES = 8             # per query and range
MAX_DOCS = 60            # documents fetched per background round (value / role extraction)
DOC_MAX_CHARS = 400_000
EFTS_RETRIES = 2          # extra tries of an EFTS page that answered 5xx
EFTS_BACKOFF = 2.0        # seconds before the first of them (then doubled)
DOC_FAILURES = 3          # documents the SEC fails to serve before a background round gives up
DOC_COOLDOWN = 600        # a document the SEC failed to serve is not asked again before this (seconds)
DOC_GIVE_UP = 3           # failed attempts after which a document is stored as unreadable
GAP = 0.15                # extra pause between this module's SEC requests (fair access: well under 10 req/s)
RETENTION_DAYS = 400
CVM_FILE_TTL = 3600
NOTE = ("Classificação por formulário e palavras-chave: há falsos positivos e omissões. SEC: busca textual do EDGAR "
        "(full-text search) com o contato de SOURCES; CVM: arquivo IPE de dados abertos (só a data de entrega, dias "
        "atrás do RAD). Valor extraído por padrões de texto quando declarado.")

# ------------------------------------------------------------------ helpers


def fold(s: str | None) -> str:
    """Lower-case, accents removed, whitespace collapsed ("Incorporação  de Ações" -> "incorporacao de acoes")."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


def _iso(d: date) -> str:
    return d.isoformat()


def _minus(day: str, n: int) -> str:
    return _iso(date.fromisoformat(day) - timedelta(days=n))


_ready: set[int] = set()


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS mna_filing (key TEXT PRIMARY KEY, market TEXT NOT NULL, filed TEXT NOT NULL,
          data TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_mna_filing_filed ON mna_filing(market, filed);
        CREATE TABLE IF NOT EXISTS mna_doc (url TEXT PRIMARY KEY, adsh TEXT NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_mna_doc_adsh ON mna_doc(adsh);
        """)
        _ready.add(id(conn))
    return conn


# ------------------------------------------------------------------ value parsing

_US_UNIT = {"trillion": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mm": 1e6, "mn": 1e6, "m": 1e6}
_MONEY_US = (r"(?:US\s?)?\$\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
             r"(?:\s*(?P<unit>trillion|billion|million|bn|mm|mn)\b|(?P<u1>[MB])\b)?")
_TOTAL_CUE = re.compile(
    r"(?:enterprise value|equity value|transaction value|total (?:transaction |deal )?value|implied (?:equity |enterprise )?value"
    r"|aggregate (?:purchase price|merger consideration|cash consideration|consideration|transaction value|value|amount paid)"
    r"|total (?:purchase price|consideration|cash consideration)|purchase price|valued at|valuing\b[^$.;]{0,80}?\bat"
    r"|for (?:total consideration of |a total of )?approximately)"
    r"[^$.;]{0,140}?" + _MONEY_US, re.I)
_NOT_DEAL = re.compile(r"termination fee|break-?up fee|reverse termination|financing|credit facilit|credit agreement|loan|"
                       r"notes due|indebtedness|revenue|sales of|ebitda|dividend|expense|ticking fee|filing fee|par value|"
                       r"escrow|retention|bonus|compensation|placement|proceeds|offering|discount|earn-?out|warrant", re.I)
_NOT_PER_SHARE = re.compile(r"exercise price|warrant|placement|offering|net (?:income|loss)|earnings|proceeds|volume[- ]weighted|"
                            r"vwap|increase of|premium|dividend|par value|issued at|book value|closing price|trading price|"
                            r"conversion price|strike", re.I)
_PER_SHARE = re.compile(
    r"(?:receive|consideration of|offer price of|price of|for|at|to|equal to|of)\s+(?:US)?\$\s?(\d{1,5}(?:\.\d{1,4})?)\s+"
    r"(?:in cash\s+)?(?:per|for each)\s+(?:outstanding\s+|issued and outstanding\s+)?(?:share|common share|ordinary share|ADS|unit)", re.I)
_FEE_TOTAL = re.compile(r"Total Transaction Valuation\s*:?\s*\$\s*(\d[\d,]*(?:\.\d+)?)", re.I)
_FEE_ROW = re.compile(r"(?:Proposed Maximum Aggregate Value of Transaction|Transaction Valuation)[^$]{0,300}?\$\s*(\d[\d,]*(?:\.\d+)?)", re.I)


def _us_amount(num: str, unit: str | None) -> float:
    v = float(num.replace(",", ""))
    return round(v * _US_UNIT.get((unit or "").lower(), 1.0), 2)


def parse_value_us(text: str) -> dict | None:
    """Deal value stated in an SEC document: {"amount", "currency": "USD", "kind": total|fee|per_share, "text"}.

    Order: fee-table transaction valuation (exact, from the filing fee exhibit), then the first headline total
    ("enterprise value of approximately $16.1 billion", "aggregate merger consideration of $452 million") that is
    not a fee / financing / revenue figure, then a per-share price ("$212.00 per share in cash")."""
    if not text:
        return None
    m = _FEE_TOTAL.search(text) or _FEE_ROW.search(text)
    if m:
        v = float(m.group(1).replace(",", ""))
        if v >= 1e5:
            return {"amount": v, "currency": "USD", "kind": "fee", "text": _snip(text, m)}
    for m in _TOTAL_CUE.finditer(text):
        ctx = text[max(0, m.start() - 60):m.end() + 25]
        if _NOT_DEAL.search(ctx):
            continue
        v = _us_amount(m.group("num"), m.group("unit") or m.group("u1"))
        if v >= 1e6:
            return {"amount": v, "currency": "USD", "kind": "total", "text": _snip(text, m)}
    for m in _PER_SHARE.finditer(text):
        if not _NOT_PER_SHARE.search(text[max(0, m.start() - 80):m.end() + 25]):
            return {"amount": float(m.group(1)), "currency": "USD", "kind": "per_share", "text": _snip(text, m)}
    return None


def _snip(text: str, m: re.Match, pad: int = 90) -> str:
    return re.sub(r"\s+", " ", text[max(0, m.start() - pad):m.end() + 40]).strip()[:320]


_MONEY_BR = re.compile(r"(?P<cur>US\$|R\$)\s?(?P<num>\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?)"
                       r"(?:\s*(?P<unit>trilh(?:ão|ao|ões|oes)|bilh(?:ão|ao|ões|oes)|milh(?:ão|ao|ões|oes)|bi|mi|mil)\b)?", re.I)


def parse_value_br(text: str) -> dict | None:
    """First money amount in a Portuguese subject: "R$ 1,2 bilhão", "R$ 350 milhões", "R$ 12.345.678,90", "US$ 500 mi"."""
    m = _MONEY_BR.search(text or "")
    if not m:
        return None
    v = float(m.group("num").replace(".", "").replace(",", "."))
    u = fold(m.group("unit") or "")
    v *= (1e12 if u.startswith("tri") else 1e9 if u.startswith("bi") else 1e6 if u.startswith("milh") or u == "mi"
          else 1e3 if u == "mil" else 1.0)
    if v < 1e5:
        return None
    return {"amount": v, "currency": "USD" if m.group("cur").upper().startswith("US") else "BRL", "kind": "total",
            "text": (text or "")[:320]}


# ------------------------------------------------------------------ SEC: classification

# root form -> (type, confidence, status, role of a single filer)
FORM_RULES = {
    "SC TO-T": ("tender_offer", "high", "pending", "acquirer"),
    "SC TO-C": ("tender_offer", "medium", "announced", "unknown"),
    "SC 14D9": ("target_response", "high", "pending", "target"),
    "SC 13E3": ("going_private", "high", "pending", "target"),
    "DEFM14A": ("merger_proxy", "high", "pending", "target"),
    "PREM14A": ("merger_proxy", "high", "pending", "target"),
    "DEFM14C": ("merger_proxy", "high", "pending", "target"),
    "PREM14C": ("merger_proxy", "high", "pending", "target"),
    "S-4": ("registration", "high", "pending", "acquirer"),
    "425": ("communication", "medium", "announced", "unknown"),
    "SCHEDULE 13D": ("activist_13d", "medium", "announced", "unknown"),
    "SC TO-I": ("issuer_tender", "medium", "pending", "target"),
    "25-NSE": ("delisting", "medium", "completed", "target"),
}
# forms whose entity list is SUBJECT company first, then the FILED-BY entities
SUBJECT_FORMS = {"SC TO-T", "SC TO-C", "SC TO-I", "SC 14D9", "SC 13E3", "SCHEDULE 13D", "425", "25-NSE"}
HIGH_FORMS = ("S-4", "DEFM14A", "PREM14A", "DEFM14C", "PREM14C", "SC TO-T", "SC 14D9", "SC 13E3", "SC TO-C")
TYPE_RANK = {"tender_offer": 9, "going_private": 8, "merger_agreement": 7, "merger_proxy": 6, "registration": 5,
             "target_response": 5, "acquisition_agreement": 4, "communication": 3, "issuer_tender": 3, "activist_13d": 2,
             "completion": 1, "termination": 1, "shareholder_vote": 1, "delisting": 0, "update": 0,
             # Brazil
             "opa": 9, "incorporacao_acoes": 8, "fusao": 8, "alienacao_controle": 8, "incorporacao": 7, "combinacao": 7,
             "cisao": 6, "aquisicao": 5, "joint_venture": 4, "alienacao": 4, "mou": 3}
STATUS_RANK = {"announced": 0, "pending": 1, "completed": 2, "terminated": 2}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}

# EFTS queries: (tag, q, forms). "" = every filing of those forms in the window.
MERGER_Q = '"agreement and plan of merger" OR "merger agreement"'
PURCHASE_Q = ('"stock purchase agreement" OR "share purchase agreement" OR "asset purchase agreement" OR '
              '"equity purchase agreement" OR "membership interest purchase agreement"')
ACTIVIST_Q = ('"strategic alternatives" OR "non-binding proposal" OR "agreement and plan of merger" OR "take-private" '
              'OR "go-private" OR "sale of the company" OR "business combination"')
QUERIES = [
    ("forms", "", ",".join(HIGH_FORMS)),
    ("forms", "", "425"),
    ("merger", MERGER_Q, "8-K"),
    ("purchase", PURCHASE_Q, "8-K"),
    ("activist", ACTIVIST_Q, "SCHEDULE 13D"),
    # every Schedule TO cover carries the "going-private transaction subject to Rule 13e-3" box: only the merger wording
    ("itender", '"agreement and plan of merger"', "SC TO-I"),
    ("fees", '"transaction valuation"', "SC TO-T,SC TO-I,DEFM14A,PREM14A,DEFM14C,PREM14C,SC 13E3"),
    ("delist", "", "25-NSE"),
]

_DISPLAY = re.compile(r"^(?P<name>.*?)\s*(?:\((?P<tk>[A-Z0-9.,\- ]+)\))?\s*\(CIK (?P<cik>\d+)\)\s*$")


def parse_display_name(s: str) -> dict:
    """'SOUNDTHINKING, INC.  (SSTI)  (CIK 0001351636)' -> {"name", "tickers": ["SSTI"], "cik": 1351636}."""
    m = _DISPLAY.match((s or "").strip())
    if not m:
        return {"name": (s or "").strip(), "tickers": [], "cik": None}
    tks = [t.strip() for t in (m.group("tk") or "").split(",") if t.strip()]
    return {"name": m.group("name").strip(), "tickers": tks, "cik": int(m.group("cik"))}


def root_form(form: str) -> str:
    f = (form or "").upper().strip()
    return f[:-2] if f.endswith("/A") else f


def filings_from_hits(hits: list[dict], tag: str) -> dict[str, dict]:
    """EFTS hits (one per matching document) -> filings by accession number, documents merged."""
    out: dict[str, dict] = {}
    for h in hits:
        s = h.get("_source") or {}
        adsh = s.get("adsh") or (h.get("_id") or "").split(":")[0]
        if not adsh:
            continue
        fname = (h.get("_id") or "").split(":", 1)[1] if ":" in (h.get("_id") or "") else ""
        names = s.get("display_names") or []
        ents = [parse_display_name(n) for n in names]
        if not ents:
            ents = [{"name": "", "tickers": [], "cik": int(c)} for c in s.get("ciks") or [] if str(c).isdigit()]
        f = out.get(adsh)
        if f is None:
            form = s.get("form") or (s.get("root_forms") or [""])[0]
            f = out[adsh] = {"key": f"SEC:{adsh}", "market": "US", "adsh": adsh, "form": form,
                             "root": root_form((s.get("root_forms") or [form])[0]), "filed": s.get("file_date") or "",
                             "entities": ents, "items": sorted(set(s.get("items") or [])), "docs": {}, "tags": [tag]}
        if fname:
            f["docs"][fname] = s.get("file_type") or ""
    return out


def merge_filing(old: dict | None, new: dict) -> dict:
    if not old:
        return new
    out = dict(old)
    out["docs"] = {**old.get("docs", {}), **new.get("docs", {})}
    out["tags"] = sorted(set(old.get("tags", [])) | set(new.get("tags", [])))
    out["items"] = sorted(set(old.get("items", [])) | set(new.get("items", [])))
    if len(new.get("entities") or []) > len(old.get("entities") or []):
        out["entities"] = new["entities"]
    return out


def classify_8k(items, tags) -> tuple | None:
    its = set(items or [])
    deal = "merger" in tags or "purchase" in tags
    if not deal:
        return None
    if its & {"2.01", "5.01"} or ("1.02" in its and "3.01" in its):
        return ("completion", "medium", "completed", True)
    if "1.01" in its:
        # 1.01 + 2.03 without a closing is usually a credit agreement (acquisition financing at best)
        conf = "low" if "2.03" in its else "medium"
        return ("merger_agreement" if "merger" in tags else "acquisition_agreement", conf, "announced", True)
    if "1.02" in its:  # a terminated agreement that mentions a merger: often the deal itself, sometimes a credit line
        return ("termination", "low", "terminated", True)
    if "5.07" in its:
        return ("shareholder_vote", "medium", "pending", False)
    return ("update", "low", None, False)


def classify_sec(f: dict) -> dict | None:
    """{type, confidence, status, create, target, acquirers, party} for a deal filing, None when it is not one."""
    root, tags = f.get("root", ""), set(f.get("tags") or [])
    ents = [e for e in f.get("entities") or [] if e.get("cik")]
    if not ents:
        return None
    if root == "8-K":
        c = classify_8k(f.get("items"), tags)
        if not c:
            return None
        typ, conf, status, create = c
        single_role = "unknown"
    elif root in FORM_RULES:
        if root == "SCHEDULE 13D" and "activist" not in tags:
            return None
        if root == "SC TO-I" and "itender" not in tags:
            return None
        typ, conf, status, single_role = FORM_RULES[root]
        create = root != "25-NSE"
    else:
        return None
    target, acquirers, party = None, [], None
    if root in SUBJECT_FORMS and len(ents) > 1:
        target = ents[0]
        acquirers = [] if root == "25-NSE" else ents[1:]
    elif root == "S-4":
        acquirers = ents[:1]
    elif single_role == "target":
        target = ents[0]
    elif single_role == "acquirer":
        acquirers = ents[:1]
    else:
        party = ents[0]
    return {"type": typ, "confidence": conf, "status": status, "create": create, "target": target,
            "acquirers": acquirers, "party": party}


def folder_url(f: dict) -> str:
    cik = next((e["cik"] for e in f.get("entities") or [] if e.get("cik")), None)
    return f"{ARCHIVES}/{cik}/{f['adsh'].replace('-', '')}/"


def main_doc(f: dict) -> str | None:
    for name, typ in (f.get("docs") or {}).items():
        if typ and (root_form(typ) == f.get("root") or typ.upper() == (f.get("form") or "").upper()):
            return name
    return None


def filing_link(f: dict) -> str:
    if f.get("market") == "BR":
        return f.get("link") or ""
    doc = main_doc(f)
    return folder_url(f) + (doc if doc else f"{f['adsh']}-index.htm")


def candidate_docs(f: dict) -> list[str]:
    """Up to two small documents worth reading for the value / roles: the fee exhibit, the press release, the 8-K or
    425 body. Merger agreements, offers to purchase and proxy statements are skipped (too large)."""
    docs = f.get("docs") or {}
    fee = [n for n, t in docs.items() if (t or "").upper().startswith(("EX-FILING FEES", "EX-107"))]
    pr = [n for n, t in docs.items() if (t or "").upper() in ("EX-99.1", "EX-99.01", "EX-99")]
    body = [n for n, t in docs.items() if f.get("root") in ("8-K", "425") and root_form(t) == f.get("root")]
    out = []
    for n in fee[:1] + pr[:1] + body[:1]:
        if n not in out and not n.lower().endswith((".pdf", ".jpg", ".png", ".gif", ".xml", ".zip")):
            out.append(n)
    return out[:2]


# ------------------------------------------------------------------ SEC: document text


def doc_text(raw: bytes) -> str:
    s = raw[:DOC_MAX_CHARS * 3].decode("utf-8", "replace")
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s).replace(" ", " ").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s)[:DOC_MAX_CHARS]


_ROLE_TARGET = re.compile(
    r"with and into the Company|the Company (?:will|would|shall) (?:survive|continue as the surviving)|"
    r"surviving (?:corporation|company|entity) (?:as|and) a wholly[- ]owned subsidiary of (?!the Company)|"
    r"acquisition of the Company by|(?:Parent|Purchaser|Buyer) (?:will|would|agreed to) acquire (?:all of )?the (?:Company|outstanding)|"
    r"the Company (?:has )?agreed to be acquired", re.I)
_ROLE_ACQUIRER = re.compile(
    r"the Company (?:has )?(?:agreed to|will|would|shall) acquire|pursuant to which the Company (?:will|would|agreed to) acquire|"
    r"(?:a |an )?(?:direct |indirect )?wholly[- ]owned subsidiary of the Company (?:\(\"?Merger Sub\"?\) )?(?:will|would|shall) merge|"
    r"Merger Sub, a (?:direct |indirect )?wholly[- ]owned subsidiary of the Company|"
    r"(?:surviving|survive) as a wholly[- ]owned subsidiary of the Company", re.I)


_ROLE_SELLER = re.compile(
    r"(?:completed|consummated|closed) (?:the|its) (?:previously announced )?(?:sale|divestiture|disposition)|"
    r"the Company (?:has )?(?:sold|agreed to sell|will sell)\b|pursuant to which the Company (?:will|would|agreed to) sell", re.I)


def role_from_text(text: str) -> str | None:
    """'target' / 'acquirer' / 'seller' when the 8-K or release says which side the filer ("the Company") is on."""
    t = len(_ROLE_TARGET.findall(text or ""))
    a = len(_ROLE_ACQUIRER.findall(text or ""))
    s = len(_ROLE_SELLER.findall(text or ""))
    if s > max(t, a):
        return "seller"
    if t > a:
        return "target"
    if a > t:
        return "acquirer"
    return None


def analyze_doc(text: str) -> dict:
    return {"value": parse_value_us(text), "role": role_from_text(text)}


# ------------------------------------------------------------------ SEC: fetching

_last_req = {"at": 0.0}
_req_lock = threading.Lock()


def _pace():
    with _req_lock:
        wait = _last_req["at"] + GAP - time.time()
        _last_req["at"] = time.time() + max(0.0, wait)
    if wait > 0:
        time.sleep(wait)


def fts_url(q: str, forms: str, start: str, end: str, offset: int = 0, ciks: str | None = None) -> str:
    p = {"q": q, "forms": forms, "dateRange": "custom", "startdt": start, "enddt": end}
    if offset:
        p["from"] = offset
    if ciks:
        p["ciks"] = ciks
    return f"{FTS_URL}?{urllib.parse.urlencode(p)}"


def _server_error(e: SourceError) -> bool:
    return e.status is not None and 500 <= e.status < 600


def _transient(e: SourceError) -> bool:
    """Worth trying again later: a 5xx or a network failure. A 4xx (403 from SEC fair access, 429 after net.py's
    retries) or a missing contact stops the round at once: more requests would only extend a block."""
    return _server_error(e) or (e.status is None and "SEC_USER_AGENT" not in str(e))


def _fts_get(url: str):
    """One EFTS page. EFTS answers sporadic HTTP 500s that clear on a second try, and net.py retries only
    429/502/503/504, so 5xx are retried here (EFTS_RETRIES times, EFTS_BACKOFF doubling)."""
    for attempt in range(EFTS_RETRIES + 1):
        _pace()
        try:
            return get_json(url, edgar.SOURCE, timeout=40, headers=edgar._headers())
        except SourceError as e:
            if attempt >= EFTS_RETRIES or not _server_error(e):
                raise
        time.sleep(EFTS_BACKOFF * 2 ** attempt)


def fts_search(q: str, forms: str, start: str, end: str, ciks: str | None = None, max_pages: int = MAX_PAGES) -> tuple[list, int]:
    """(hits, total) of one EDGAR full-text search, paging 100 at a time up to max_pages."""
    hits, total, offset = [], 0, 0
    for _ in range(max_pages):
        d = _fts_get(fts_url(q, forms, start, end, offset, ciks))
        h = (d or {}).get("hits") or {}
        page = h.get("hits") or []
        total = int((h.get("total") or {}).get("value") or 0)
        hits += page
        offset += len(page)
        if len(page) < PAGE or offset >= total:
            break
    return hits, total


def _load_filings(where: str = "", params=()) -> list[dict]:
    _db()
    return [json.loads(r["data"]) for r in store.rows(f"SELECT data FROM mna_filing {where}", params)]


def save_filings(found: dict[str, dict]) -> int:
    if not found:
        return 0
    conn = _db()
    keys = list(found)
    old = {}
    for i in range(0, len(keys), 400):
        chunk = keys[i:i + 400]
        for r in store.rows(f"SELECT key, data FROM mna_filing WHERE key IN ({','.join('?' * len(chunk))})", chunk):
            old[r["key"]] = json.loads(r["data"])
    now = now_iso()
    with conn:
        for k, f in found.items():
            m = merge_filing(old.get(k), f)
            conn.execute("INSERT OR REPLACE INTO mna_filing(key, market, filed, data, updated_at) VALUES (?,?,?,?,?)",
                         (k, m["market"], m["filed"], json.dumps(m, ensure_ascii=False), now))
        conn.execute("DELETE FROM mna_filing WHERE filed < ?", (_iso(date.today() - timedelta(days=RETENTION_DAYS)),))
    return len(found)


def scan_us(start: str, end: str, ciks: str | None = None, max_pages: int = MAX_PAGES) -> dict:
    """Run every deal query for [start, end] (optionally one company) and store the filings. A query that fails does
    not stop the others: what came back is stored, then SourceError says how many failed (the caller retries)."""
    found: dict[str, dict] = {}
    totals = {}
    errors: list[SourceError] = []
    for tag, q, forms in QUERIES:
        try:
            hits, total = fts_search(q, forms, start, end, ciks, max_pages)
        except SourceError as e:
            if not _transient(e):
                save_filings(found)                     # keep what the earlier queries brought
                raise                                   # 4xx / no contact: every query would fail the same way
            errors.append(e)
            continue
        totals[f"{tag}:{forms[:20]}"] = total
        for k, f in filings_from_hits(hits, tag).items():
            found[f["key"]] = merge_filing(found.get(f["key"]), f)
    save_filings(found)
    if errors:
        e0 = errors[0]
        why = f"HTTP {e0.status}" if e0.status else str(e0).split(": ", 1)[-1][:80]
        hint = " — instabilidade da SEC; nova tentativa em 2 min" if _server_error(e0) else ""
        hint_en = " — SEC instability; retrying in 2 min" if _server_error(e0) else ""
        raise SourceError(edgar.SOURCE, f"busca textual falhou em {len(errors)} de {len(QUERIES)} consultas ({why}){hint}"
                          f" / full-text search failed in {len(errors)} of {len(QUERIES)} queries ({why}){hint_en}",
                          status=e0.status)
    return {"filings": len(found), "totals": totals}


def _doc_rows(adshs: list[str]) -> dict[str, dict]:
    _db()
    out = {}
    for i in range(0, len(adshs), 400):
        chunk = adshs[i:i + 400]
        for r in store.rows(f"SELECT url, data FROM mna_doc WHERE adsh IN ({','.join('?' * len(chunk))})", chunk):
            out[r["url"]] = json.loads(r["data"])
    return out


# url -> (failed attempts, not before): documents the SEC failed to serve, in memory (a worker restart retries them)
_doc_fails: dict[str, tuple[int, float]] = {}


def pending_docs(filings: list[dict], limit: int = MAX_DOCS) -> list[tuple[str, str]]:
    """(url, adsh) of candidate documents not read yet, newest filings first, deal filings only; documents in their
    cooldown after a failure are skipped (so they neither block the others nor restart the background job)."""
    fs = sorted((f for f in filings if f.get("market") == "US" and classify_sec(f)), key=lambda f: f["filed"], reverse=True)
    done = _doc_rows([f["adsh"] for f in fs])
    now = time.time()
    out = []
    for f in fs:
        for n in candidate_docs(f):
            url = folder_url(f) + n
            if url not in done and _doc_fails.get(url, (0, 0.0))[1] <= now:
                out.append((url, f["adsh"]))
                if len(out) >= limit:
                    return out
    return out


def analyze_pending(filings: list[dict], limit: int = MAX_DOCS) -> int:
    """Read up to `limit` pending documents. A document the SEC fails to serve (5xx, network) waits DOC_COOLDOWN before
    it is asked again and is stored as unreadable after DOC_GIVE_UP attempts; after DOC_FAILURES failures in one round
    the round stops and the last error is raised (the job then backs off RETRY_AFTER_FAIL)."""
    conn = _db()
    n = failed = 0
    for url, adsh in pending_docs(filings, limit):
        try:
            _pace()
            data = analyze_doc(doc_text(get_bytes(url, edgar.SOURCE, timeout=60, headers=edgar._headers())))
        except SourceError as e:
            if e.status in (404, 410):
                data = {"value": None, "role": None, "error": f"HTTP {e.status}"}
            elif _transient(e):
                tries = _doc_fails.get(url, (0, 0.0))[0] + 1
                failed += 1
                if tries < DOC_GIVE_UP:
                    _doc_fails[url] = (tries, time.time() + DOC_COOLDOWN)
                    if failed >= DOC_FAILURES:
                        raise
                    continue
                data = {"value": None, "role": None, "error": f"HTTP {e.status}" if e.status else "falha de rede / network failure"}
            else:
                raise
        _doc_fails.pop(url, None)
        with conn:
            conn.execute("INSERT OR REPLACE INTO mna_doc(url, adsh, data, at) VALUES (?,?,?,?)",
                         (url, adsh, json.dumps(data, ensure_ascii=False), now_iso()))
        n += 1
    return n


# ------------------------------------------------------------------ SEC: background refresh

COV_KEY = "mna:us:cov"
_job = {"thread": None, "error": None, "error_at": 0.0, "started": None, "finished": None, "phase": None, "docs": 0}
_job_lock = threading.Lock()


def coverage() -> dict | None:
    try:
        return json.loads(store.kv_get(COV_KEY) or "null")
    except ValueError:
        return None


def plan_ranges(start: str, today: str, cov: dict | None, now: float, force: bool = False) -> list[tuple[str, str]]:
    """Date ranges still to fetch: the whole window the first time; afterwards an older gap (window widened) and the
    newest OVERLAP_DAYS when the last refresh is older than US_TTL (or forced)."""
    if not cov:
        return [(start, today)]
    out = []
    if start < cov["from"]:
        out.append((start, _minus(cov["from"], 1)))
    if force or now - float(cov.get("at") or 0) >= US_TTL or cov["to"] < today:
        out.append((max(cov["from"], _minus(cov["to"], OVERLAP_DAYS)), today))
    return out


def _run(ranges: list[tuple[str, str]], start: str, today: str):
    try:
        errors = []
        for a, b in ranges:
            _job["phase"] = f"busca {a} → {b}"
            try:
                scan_us(a, b)
            except SourceError as e:
                if not _transient(e):
                    raise
                errors.append(e)                        # partial results are stored; coverage is not advanced
        if ranges and not errors:
            cov = coverage()
            store.kv_set(COV_KEY, json.dumps({"from": min(start, (cov or {}).get("from") or start), "to": today,
                                              "at": time.time(), "fetched_at": now_iso()}))
        _job["phase"] = "documentos"
        window = _load_filings("WHERE market='US' AND filed >= ?", (_minus(today, MAX_DAYS),))
        _job["docs"] = analyze_pending(window, MAX_DOCS)
        if errors:
            raise errors[0]
        _job["error"] = None
    except SourceError as e:
        _job.update(error=str(e)[:200], error_at=time.time())
    except Exception as e:  # noqa: BLE001 — a background failure is reported in the panel, never raised
        _job.update(error=f"{type(e).__name__}: {e}"[:200], error_at=time.time())
    finally:
        _job.update(phase=None, finished=now_iso())


def refreshing() -> bool:
    t = _job.get("thread")
    return bool(t and t.is_alive())


def kick(start: str, force: bool = False) -> bool:
    """Start the background SEC refresh when something is due; True when a thread is running."""
    if config.MODE == "fixtures":
        return False
    today = _iso(date.today())
    with _job_lock:
        if refreshing():
            return True
        if not force and _job["error"] and time.time() - _job["error_at"] < RETRY_AFTER_FAIL:
            return False
        ranges = plan_ranges(start, today, coverage(), time.time(), force)
        if not ranges:
            window = _load_filings("WHERE market='US' AND filed >= ?", (_minus(today, MAX_DAYS),))
            if not pending_docs(window, 1):
                return False
        th = threading.Thread(target=_run, args=(ranges, start, today), daemon=True, name="mna-sec")
        _job.update(thread=th, started=now_iso())
        th.start()
        return True


# ------------------------------------------------------------------ Brazil: CVM IPE

BR_RULES = [
    ("opa", r"oferta publica (?:de|para) aquisicao|oferta publica unificada|\bopa\b"),
    ("incorporacao_acoes", r"incorporacao de (?:totalidade das )?acoes"),
    ("alienacao_controle", r"(?:alienacao|transferencia|mudanca|aquisicao|venda) (?:de |do )?controle"),
    ("fusao", r"\bfusao\b"),
    ("cisao", r"\bcisao\b"),
    ("incorporacao", r"\bincorpora(?:cao|da|do|r|ra|ram)\b"),
    ("combinacao", r"combinacao de negocios|business combination"),
    ("joint_venture", r"joint[ -]?venture"),
    ("mou", r"memorando de entendimentos?|\bmou\b|term sheet|proposta nao vinculante|carta de intencoes|acordo de exclusividade"),
    ("aquisicao", r"\baquisicao\b|\badquir\w*|\bcompra d[aeo]s?\b|contrato de compra e venda de (?:acoes|quotas)"),
    ("alienacao", r"\balienacao\b|\balienar\b|\bvenda d[aeo]s?\b|desinvestimento"),
]
BR_RULES_RE = [(k, re.compile(p)) for k, p in BR_RULES]
BR_EXCLUDE = re.compile(r"recompra|propria emissao|participacao acionaria relevante|\bart\.? ?12\b|"
                        r"compra e venda de (?:energia|gas)|vagoes|material rodante|debentures|notas comerciais|aeronaves|"
                        r"blocos? exploratorios?|frota|imoveis|direitos creditorios|precatorios|emissao d[ae] propria|"
                        r"propria companhia|tesouraria|aquisicao de energia|leilao de (?:energia|transmissao|reserva)")
BR_STRONG = {"opa", "incorporacao_acoes", "alienacao_controle", "fusao", "cisao", "incorporacao", "combinacao"}
BR_INTERNAL = re.compile(r"subsidiaria integral|controlada|reorganizacao societaria|simplificacao (?:da )?estrutura")
BR_STATUS = [
    ("terminated", re.compile(r"rescisao|resilicao|encerramento das (?:negociacoes|tratativas)|desistencia|"
                              r"cancelamento d[ao]|termino das negociacoes|nao (?:sera|foi) (?:concluid|consumad)|"
                              r"extincao d[ao] (?:acordo|contrato)|reprovacao|nao aprovacao")),
    ("completed", re.compile(r"\bconclu|\bconsumac|\bconsumad|fechamento d[ao] (?:operacao|transacao|aquisicao|negocio)|"
                             r"\bclosing\b|liquidacao (?:financeira )?d[ao] (?:opa|leilao|operacao)|resultado d[ao] leilao|efetivacao")),
    ("pending", re.compile(r"\baprov|\bcade\b|assembleia|protocolo|cronograma|recesso|laudo|edital|leilao|convocacao|"
                           r"condicoes precedentes|registro d[ao] opa")),
]
_CONDITIONAL = re.compile(r"sujeit|depend|condicionad|previst|estimad|expectativa|aprovac|pendente")
FAMILY = {"incorporacao": "reorg", "incorporacao_acoes": "reorg", "fusao": "reorg", "cisao": "reorg", "combinacao": "reorg",
          "opa": "control", "alienacao_controle": "control", "aquisicao": "acq", "alienacao": "div",
          "joint_venture": "jv", "mou": "jv"}


def br_source(category: str, tipo: str, especie: str, subject: str) -> tuple[str, bool] | None:
    """(base confidence, creates a deal) for an IPE row, None when its category never matters here."""
    c, tp, es = fold(category), fold(tipo), fold(especie)
    if c.startswith("fato relevante"):
        return "high", True
    if c.startswith("opa") or "oferta publica de aquisicao" in c:
        return "high", True
    if es.startswith("protocolo e justificacao"):
        return "high", True
    if c.startswith("comunicado ao mercado"):
        if "participacao acionaria" in tp or "art. 12" in tp:
            return None
        return "medium", True
    if c.startswith("dados economico") and "laudo" in tp and re.search(r"\bopa\b|oferta publica", fold(subject)):
        return "high", True
    if c.startswith(("assembleia", "reuniao da administracao")):
        return "medium", False
    return None


def classify_br(category: str, tipo: str, especie: str, subject: str) -> dict | None:
    """{type, confidence, status, create, internal} for an IPE document, None when it does not look like M&A."""
    src = br_source(category, tipo, especie, subject)
    if not src:
        return None
    base, create = src
    text = fold(f"{subject} {especie if fold(especie).startswith('protocolo') else ''}")
    if not text or BR_EXCLUDE.search(text):
        return None
    typ = next((k for k, rx in BR_RULES_RE if rx.search(fold(subject))), None)
    if typ is None and fold(especie).startswith("protocolo e justificacao"):
        typ = "incorporacao"
    if typ is None:
        return None
    internal = typ in ("incorporacao", "cisao", "fusao", "incorporacao_acoes") and bool(BR_INTERNAL.search(text))
    if typ in BR_STRONG and base == "high":
        conf = "high"
    elif typ in BR_STRONG or base == "high":
        conf = "medium"
    else:
        conf = "low"
    if internal and conf == "high":
        conf = "medium"
    status = next((s for s, rx in BR_STATUS if rx.search(text)), "announced")
    if status == "completed":
        m = BR_STATUS[1][1].search(text)
        # "a conclusão da operação está sujeita a…" is a condition, not a closing; meeting agendas only propose acts
        if not create or _CONDITIONAL.search(text[m.end():m.end() + 70]):
            status = "pending"
    return {"type": typ, "confidence": conf, "status": status, "create": create, "internal": internal}


_CONNECT = {"de", "da", "do", "das", "dos", "e", "&", "na", "no", "nas", "nos", "pela", "pelo", "com", "entre", "a", "o", "em", "para"}
_GENERIC = {"participacao", "participacoes", "remanescente", "ativos", "ativo", "empresa", "companhia", "totalidade", "acoes",
            "acao", "controle", "operacao", "proposta", "capital", "social", "quotas", "sociedade", "subsidiaria", "integral",
            "controlada", "processo", "contrato", "conclusao", "aprovacao", "atualizacao", "cronograma", "fato", "relevante",
            "comunicado", "mercado", "aquisicao", "venda", "alienacao", "incorporacao", "fusao", "cisao", "compra",
            "opa", "oferta", "publica", "unificada", "acionista", "acionistas", "assinatura", "celebracao", "acordo",
            "investimento", "negocio", "negocios", "combinacao", "parcial", "total", "estimado", "resultado", "direito",
            "consumacao", "versao", "ingles", "sobre", "the", "of", "loja", "lojas", "unidade", "unidades", "imovel",
            "imoveis", "fabrica", "planta", "carteira", "negociacao", "negociacoes", "comunica", "informa"}
_KEYWORD = re.compile(r"(?i)\b(aquisi[çc][ãa]o|compra|incorpora[çc][ãa]o|venda|aliena[çc][ãa]o|fus[ãa]o|cis[ãa]o|"
                      r"combina[çc][ãa]o|joint[ -]?venture|OPA)\b")


def counterpart(subject: str) -> str | None:
    """The other company named after the deal keyword ("Aquisição da Teki" -> "Teki", "Incorporação I-Systems" ->
    "I-Systems", "Venda da Participação Remanescente na UHE Dardanelos" -> "UHE Dardanelos"); None when unclear."""
    for m in _KEYWORD.finditer(subject or ""):
        rest = re.sub(r"(\d),(?=\d)", r"\g<1>.", subject[m.end():]).replace("%", " ")
        toks = re.findall(r"[\w&.\-/]+|[,;:()\-–|]", rest)
        name, skipped = [], 0
        for tk in toks:
            f = fold(tk).strip(".")
            if tk in ",;:()–|" or (tk == "-" and name):
                break
            if name:
                if f in _CONNECT and len(name) < 6:
                    name.append(tk)
                    continue
                if tk[:1].isupper() or tk[:1].isdigit():
                    name.append(tk)
                    continue
                break
            if f in _CONNECT or f in _GENERIC or not f or re.fullmatch(r"[\d.,%]+", tk):
                skipped += 1
            elif tk[:1].isupper() and len(f) >= 2:
                name.append(tk)
            else:
                skipped += 1
            if skipped > 12:
                break
        while name and fold(name[-1]) in _CONNECT:
            name.pop()
        if name:
            out = " ".join(name).strip(" .-")
            if len(fold(out)) >= 2 and fold(out) not in _GENERIC:
                return out[:80]
    return None


_SUFFIX = re.compile(r"\b(s\.?\s?a\.?|sa|ltda|cia|companhia|participacoes|holding|holdings|inc|corp|plc|ltd|em recuperacao judicial|"
                     r"de|da|do|das|dos|e)\b")


def norm_name(s: str | None) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", fold(s).replace("-", ""))
    return re.sub(r"\s+", " ", _SUFFIX.sub(" ", s)).strip()


def same_company(a: str | None, b: str | None) -> bool:
    """Loose match of two company names by their first significant word (4+ letters), e.g. 'Desktop' ~ 'DESKTOP S.A.'."""
    na, nb = norm_name(a).split(), norm_name(b).split()
    if not na or not nb:
        return False
    return na[0] == nb[0] and len(na[0]) >= 4


def cp_overlap(a: str | None, b: str | None, company: str | None) -> bool:
    """Two counterparts of one company's filings name the same deal: they share a significant word that is not part of
    the filer's own name ("Yduqs e Afya" ~ "Afya" for YDUQS)."""
    own = set(norm_name(company).split())
    ta = {w for w in norm_name(a).split() if len(w) >= 3} - own
    tb = {w for w in norm_name(b).split() if len(w) >= 3} - own
    return bool(ta & tb)


def br_roles(c: dict, company: dict, cp: str | None, subject: str) -> tuple[dict | None, dict | None, dict | None]:
    """(target, acquirer, party) of a Brazilian filing."""
    other = {"name": cp} if cp else None
    s = fold(subject)
    typ = c["type"]
    if typ in ("opa", "alienacao_controle", "cisao"):
        return company, other, None
    if typ in ("incorporacao", "incorporacao_acoes", "fusao", "combinacao"):
        if re.search(r"(?:acoes|incorporacao) da companhia|companhia (?:sera|seja) incorporada|da companhia pel[ao]", s):
            return company, other, None
        return other, company, None
    if typ == "aquisicao":
        return other, company, None
    if typ == "alienacao":
        return other, None, company
    return None, None, company  # joint venture, MoU: both sides are parties


_br_cache: dict = {}
_br_lock = threading.Lock()


def _ticker_map() -> dict[str, str]:
    m: dict[str, str] = {}
    for r in store.rows("SELECT cd_cvm, ticker FROM security WHERE cd_cvm IS NOT NULL ORDER BY length(ticker), ticker"):
        m.setdefault(cvm._norm_cvm(r["cd_cvm"]), r["ticker"])
    return m


def ipe_deal_rows(path, year_key) -> list[dict]:
    """Every M&A-looking IPE row of one yearly file (classified once per downloaded file)."""
    with _br_lock:
        hit = _br_cache.get(year_key)
        if hit is not None:
            return hit
    out = []
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(member) as fh:
            for r in cvm._reader(fh):
                cat, tipo, esp = cvm._pick(r, "Categoria"), cvm._pick(r, "Tipo"), cvm._pick(r, "Especie")
                subj = cvm._pick(r, "Assunto")
                c = classify_br(cat, tipo, esp, subj)
                if not c:
                    continue
                proto = cvm._pick(r, "Protocolo_Entrega") or cvm._pick(r, "Link_Download")
                version = cvm._pick(r, "Versao") or "1"
                out.append({"key": f"CVM:{proto}:{version}", "market": "BR", "filed": cvm._pick(r, "Data_Entrega")[:10],
                            "cd": cvm._norm_cvm(cvm._pick(r, "Codigo_CVM", "CD_CVM")), "company": cvm._pick(r, "Nome_Companhia"),
                            "category": cat, "tipo": tipo, "especie": esp, "subject": subj, "version": version,
                            "link": cvm._pick(r, "Link_Download"), "class": c})
    with _br_lock:
        for k in [k for k in _br_cache if k[0] == year_key[0]]:
            _br_cache.pop(k, None)  # older parse of the same year
        _br_cache[year_key] = out
    return out


def br_filings(start: str, end: str) -> tuple[list[dict], dict]:
    """Classified IPE filings delivered in [start, end] (latest version of each protocol) and the file metadata."""
    today = date.today()
    rows, metas = [], []
    for y in range(int(start[:4]), int(end[:4]) + 1):
        try:
            path, meta = cached_file(f"{cvm.BASE}/DOC/IPE/DADOS/ipe_cia_aberta_{y}.zip", cvm.SOURCE, f"ipe_cia_aberta_{y}.zip",
                                     CVM_FILE_TTL if y == today.year else 30 * 86400)
        except SourceError:
            if y == today.year and today.month == 1 and today.day < 10:
                continue  # the new year's file may not exist yet
            raise
        metas.append(meta)
        rows += [r for r in ipe_deal_rows(path, (y, meta.get("fetched_at"))) if start <= r["filed"] <= end]
    latest: dict[str, dict] = {}
    for r in rows:
        base = r["key"].rsplit(":", 1)[0]
        if base not in latest or int(r["version"] or 1) > int(latest[base]["version"] or 1):
            latest[base] = r
    return list(latest.values()), {"fetched_at": metas[-1].get("fetched_at") if metas else None,
                                   "stale": any(m.get("stale") for m in metas),
                                   "latest_delivery": max((r["filed"] for r in rows), default=None)}


# ------------------------------------------------------------------ deals


def _party(e: dict | None) -> dict | None:
    if not e or not e.get("name") and not e.get("cik"):
        return None
    return {k: v for k, v in {"name": e.get("name"), "cik": e.get("cik"), "ticker": (e.get("tickers") or [None])[0] or e.get("ticker"),
                              "cd": e.get("cd")}.items() if v}


def _filing_out(f: dict, c: dict) -> dict:
    if f["market"] == "US":
        title = f"{f['form']}" + (f" · Item {', '.join(f['items'])}" if f.get("items") else "")
        return {"key": f["key"], "date": f["filed"], "form": f["form"], "type": c["type"], "confidence": c["confidence"],
                "status": c["status"], "title": title, "link": filing_link(f), "index": folder_url(f) + f"{f['adsh']}-index.htm",
                "entities": [e["name"] for e in f.get("entities") or []][:4]}
    return {"key": f["key"], "date": f["filed"], "form": f["category"], "type": c["type"], "confidence": c["confidence"],
            "status": c["status"], "title": f.get("subject") or f.get("especie") or f.get("tipo") or f["category"],
            "link": f.get("link"), "version": f.get("version"), "entities": [f.get("company")],
            "internal": c.get("internal", False)}


class _Deal:
    def __init__(self, market: str):
        self.market = market
        self.target = None
        self.acquirer = None
        self.party = None
        self.items: list[tuple[dict, dict]] = []  # (filing, classification)
        self.cp = None  # BR: counterpart text
        self.cd = None  # BR: filer company code
        self.family = None
        self.seller = False  # the party sells (a divestiture): BR alienação, US 8-K "completed the sale of"

    def add(self, f, c):
        self.items.append((f, c))

    def ciks(self) -> set:
        return {p["cik"] for p in (self.target, self.acquirer, self.party) if p and p.get("cik")}


def _deal_status(items) -> str:
    final = [(f["filed"], c["status"]) for f, c in items if c.get("status") in ("completed", "terminated")]
    if final:
        return max(final)[1]
    if any(c.get("status") == "pending" for _, c in items):
        return "pending"
    return "announced"


def _deal_value(d: _Deal, docs: dict[str, dict]) -> tuple[dict | None, str]:
    best = {}
    pending = False
    for f, _ in sorted(d.items, key=lambda x: x[0]["filed"], reverse=True):
        if f["market"] == "BR":
            v = parse_value_br(f.get("subject") or "")
            if v:
                v["date"], v["url"] = f["filed"], f.get("link")
                best.setdefault(v["kind"], v)
            continue
        for n in candidate_docs(f):
            url = folder_url(f) + n
            a = docs.get(url)
            if a is None:
                pending = True
                continue
            v = a.get("value")
            if v:
                best.setdefault(v["kind"], {**v, "date": f["filed"], "url": url})
    for kind in ("total", "fee", "per_share"):
        if kind in best:
            return best[kind], "parsed"
    return None, "pending" if pending else "unparsed"


def build_deals(filings: list[dict], docs: dict[str, dict] | None = None) -> list[dict]:
    """Group classified filings into deals (one per target): US by CIK roles, Brazil by company + counterpart."""
    docs = docs or {}
    deals: list[_Deal] = []
    us = [(f, classify_sec(f)) for f in filings if f.get("market") == "US"]
    us = sorted([(f, c) for f, c in us if c], key=lambda x: (x[0]["filed"], x[0]["key"]))
    by_target: dict[int, _Deal] = {}

    def find(cik):
        if cik in by_target:
            return by_target[cik]
        hits = [d for d in deals if d.market == "US" and not d.seller and cik in d.ciks()]
        return hits[-1] if hits else None

    # roles first from filings that state them; 8-K / 425 single filers use the document's wording when read
    for f, c in us:
        role_hint = None
        if c["party"]:
            for n in candidate_docs(f):
                r = (docs.get(folder_url(f) + n) or {}).get("role")
                if r:
                    role_hint = r
                    break
            if role_hint == "target":
                c = {**c, "target": c["party"], "party": None}
            elif role_hint == "acquirer":
                c = {**c, "acquirers": [c["party"]], "party": None}
        tgt = c["target"]
        acq = (c["acquirers"] or [None])[0]
        d = None
        if role_hint == "seller":
            # a divestiture by the filer is a deal of its own, never folded into a deal where the filer is the target
            d = next((x for x in reversed(deals) if x.seller and x.party["cik"] == c["party"]["cik"]), None)
            if d is None and c["create"]:
                d = _Deal("US")
                d.party, d.seller = _party(c["party"]), True
                deals.append(d)
            if d is not None:
                d.add(f, c)
            continue
        if tgt:
            d = by_target.get(tgt["cik"])
            if d is None:
                d = next((x for x in reversed(deals) if x.market == "US" and not x.seller and x.party
                          and x.party.get("cik") == tgt["cik"]), None)
                if d is None and acq:
                    d = next((x for x in reversed(deals) if x.market == "US" and not x.target
                              and acq["cik"] in {(x.acquirer or {}).get("cik"), (x.party or {}).get("cik")}), None)
                    if d is not None and d.party and d.party.get("cik") == acq["cik"]:
                        d.acquirer, d.party = d.party, None  # the 8-K filer turns out to be the bidder
                if d is not None:
                    d.target, d.party = _party(tgt), None if d.party and d.party.get("cik") == tgt["cik"] else d.party
                    by_target[tgt["cik"]] = d
        elif acq:
            d = next((x for x in reversed(deals) if x.market == "US" and not x.seller and acq["cik"] in x.ciks()), None)
        elif c["party"]:
            d = find(c["party"]["cik"])
        if d is None:
            if not c["create"]:
                continue
            d = _Deal("US")
            d.target, d.party = _party(tgt), _party(c["party"])
            deals.append(d)
            if tgt:
                by_target[tgt["cik"]] = d
        if acq and not d.acquirer and (not d.target or d.target.get("cik") != acq["cik"]):
            d.acquirer = _party(acq)
            if d.party and d.party.get("cik") == acq["cik"]:
                d.party = None
        d.add(f, c)

    # Brazil
    br = sorted([(f, f["class"]) for f in filings if f.get("market") == "BR"], key=lambda x: (x[0]["filed"], x[0]["key"]))
    tmap = _ticker_map() if br else {}
    comp: dict[str, list[_Deal]] = {}
    later = []
    for f, c in br:
        cp = counterpart(f.get("subject") or "") if c["create"] else None
        if not c["create"] or not cp:
            later.append((f, c))
            continue
        lst = comp.setdefault(f["cd"], [])
        d = next((x for x in lst if x.cp and cp_overlap(x.cp, cp, f["company"])), None)
        if d is None:
            d = _Deal("BR")
            d.cd, d.cp, d.family = f["cd"], cp, FAMILY.get(c["type"])
            company = {"name": f["company"], "cd": f["cd"], "ticker": tmap.get(f["cd"])}
            t, a, p = br_roles(c, company, cp, f.get("subject") or "")
            d.target, d.acquirer, d.party = _party(t), _party(a), _party(p)
            d.seller = c["type"] == "alienacao"
            lst.append(d)
            deals.append(d)
        d.add(f, c)
    for f, c in later:
        lst = comp.setdefault(f["cd"], [])
        fam = FAMILY.get(c["type"])
        same = [x for x in lst if x.family == fam] or ([] if c["create"] else lst)
        d = min(same, key=lambda x: abs((date.fromisoformat(x.items[-1][0]["filed"]) - date.fromisoformat(f["filed"])).days),
                default=None)
        if d is None:
            if not c["create"]:
                continue
            d = _Deal("BR")
            d.cd, d.family = f["cd"], fam
            company = {"name": f["company"], "cd": f["cd"], "ticker": tmap.get(f["cd"])}
            t, a, p = br_roles(c, company, None, f.get("subject") or "")
            d.target, d.acquirer, d.party = _party(t), _party(a), _party(p)
            d.seller = c["type"] == "alienacao"
            lst.append(d)
            deals.append(d)
        d.add(f, c)
    # the same Brazilian deal filed by both companies: counterpart of one = the other filer
    brd = [d for d in deals if d.market == "BR"]
    gone = set()
    for d in brd:
        if id(d) in gone:
            continue
        for o in brd:
            if o is d or id(o) in gone or o.cd == d.cd:
                continue
            oname = o.items[0][0]["company"]
            dname = d.items[0][0]["company"]
            # a joint notice (controller and subsidiary deliver the same text) or the other side named as counterpart
            twin = any(len(fold(a.get("subject"))) >= 25 and fold(a.get("subject")) == fold(b.get("subject"))
                       and abs((date.fromisoformat(a["filed"]) - date.fromisoformat(b["filed"])).days) <= 3
                       for a, _ in d.items for b, _ in o.items)
            if twin or (d.cp and same_company(d.cp, oname)) or (o.cp and same_company(o.cp, dname)):
                for it in o.items:
                    d.add(*it)
                if d.target and d.target.get("name") == d.cp and not d.target.get("cd"):
                    d.target = {"name": oname, "cd": o.cd, **({"ticker": tmap[o.cd]} if tmap.get(o.cd) else {})}
                elif d.acquirer and d.acquirer.get("name") == d.cp and not d.acquirer.get("cd"):
                    d.acquirer = {"name": oname, "cd": o.cd, **({"ticker": tmap[o.cd]} if tmap.get(o.cd) else {})}
                gone.add(id(o))
    deals = [d for d in deals if id(d) not in gone]

    out = []
    for d in deals:
        items = sorted(d.items, key=lambda x: (x[0]["filed"], x[0]["key"]), reverse=True)
        main = max(items, key=lambda x: (TYPE_RANK.get(x[1]["type"], 0), x[0]["filed"]))
        value, vstatus = _deal_value(d, docs)
        conf = max((c["confidence"] for _, c in items), key=lambda x: CONF_RANK[x])
        tgt, acq, party = d.target, d.acquirer, d.party
        ident = (f"US:{tgt['cik']}" if tgt else f"US:P{(party or acq or {}).get('cik')}") if d.market == "US" \
            else f"BR:{d.cd}:{norm_name(d.cp or d.family or '')[:24]}:{items[-1][0]['filed']}"
        tickers = sorted({p["ticker"] for p in (tgt, acq, party) if p and p.get("ticker")})
        out.append({
            "id": ident, "market": d.market, "first": items[-1][0]["filed"], "last": items[0][0]["filed"],
            "target": tgt, "acquirer": acq, "party": party, "counterpart": d.cp, "type": main[1]["type"],
            "confidence": conf, "status": _deal_status(items), "value": value, "value_status": vstatus,
            "internal": d.market == "BR" and all(c.get("internal") for _, c in items),
            "seller": d.seller,
            "tickers": tickers, "filings": [_filing_out(f, c) for f, c in items],
        })
    out.sort(key=lambda x: (x["last"], CONF_RANK[x["confidence"]]), reverse=True)
    return out


# ------------------------------------------------------------------ query / routes

B3_TICKER = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")


def resolve_query(raw: str) -> dict:
    """'PETR4' -> Brazil company; 'AAPL US' / 'AAPL.US' -> SEC CIK; anything else -> a name filter."""
    s = re.sub(r"\s+", " ", (raw or "").strip().upper())
    if not s:
        return {}
    m = re.fullmatch(r"([A-Z0-9\-]{1,10})(?:\.US| US)", s)
    if m or (not B3_TICKER.match(s) and re.fullmatch(r"[A-Z]{1,5}", s)):
        sym = m.group(1) if m else s
        try:
            row = edgar.lookup(sym) or (edgar.lookup(sym.replace(".", "-")) if "." in sym else None)
        except SourceError:
            row = None
        if row:
            return {"market": "US", "cik": int(row["cik"]), "name": row.get("name"), "ticker": sym}
        if m:
            return {"market": "US", "error": f"{sym}: não encontrado na lista de tickers da SEC / {sym}: not found in the SEC ticker list"}
    if B3_TICKER.match(s):
        row = store.one("SELECT cd_cvm, name FROM security WHERE ticker=?", (s,))
        if row and row.get("cd_cvm"):
            return {"market": "BR", "cd": cvm._norm_cvm(row["cd_cvm"]), "name": row.get("name"), "ticker": s}
        return {"market": "BR", "error": f"{s}: sem código CVM no cadastro (não é companhia aberta?) / {s}: no CVM code in the register (not a listed company?)", "ticker": s}
    return {"text": fold(raw)}


def _matches_text(d: dict, text: str) -> bool:
    hay = " ".join(filter(None, [*(p.get("name") or "" for p in (d["target"], d["acquirer"], d["party"]) if p),
                                 d.get("counterpart") or "", " ".join(d["tickers"])]))
    return text in fold(hay)


def _ensure_br_tickers():
    if store.one("SELECT 1 AS x FROM security LIMIT 1"):
        return
    try:
        cvm.load_tickers()
    except Exception:  # noqa: BLE001 — tickers are a nicety: deals still list the CVM company names
        pass


def company_scan(cik: int, start: str, end: str) -> dict:
    """One company's deal filings over a longer window (cached 1 h): the same queries restricted by CIK, one page each."""
    key = f"mna:co:{cik}:{start}"
    data, at, stale = kvcache.cached(key, 3600, lambda: scan_us(start, end, ciks=f"{cik:010d}", max_pages=1))
    return {"fetched_at": at, "stale": stale, **(data or {})}


def deals(market: str = "ALL", days: int = 0, q: str = "", refresh: bool = False, confidence: str = "") -> dict:
    """Deals of the window (days=0: 30 days, or 365 for one company), newest first."""
    market = (market or "ALL").upper()
    query = resolve_query(q) if q else {}
    if query.get("market"):
        market = query["market"]
    company = bool(query.get("cik") or query.get("cd"))
    days = max(1, min(int(days or (COMPANY_DAYS if company else DEFAULT_DAYS)), MAX_DAYS))
    today = date.today()
    start, end = _iso(today - timedelta(days=days)), _iso(today)
    out: dict = {"window": {"from": start, "to": end, "days": days}, "query": query, "note": NOTE,
                 "us": None, "br": None, "deals": []}
    filings: list[dict] = []
    if query.get("error"):
        out["error"] = query["error"]
        return out
    if config.MODE == "fixtures":
        out["note"] = "Modo fixtures: sem consulta à SEC nem à CVM."
        return out
    if market in ("ALL", "US"):
        us = {"coverage": coverage(), "error": None, "refreshing": False}
        try:
            if query.get("cik"):
                us["company"] = company_scan(query["cik"], start, end)
                kick(_iso(today - timedelta(days=DEFAULT_DAYS)))  # documents of the company's filings, in background
            else:
                kick(start, force=refresh)
        except SourceError as e:
            us["error"] = str(e)[:200]
        us["refreshing"] = refreshing()
        us["phase"] = _job.get("phase")
        us["error"] = us["error"] or _job.get("error")
        us["finished"] = _job.get("finished")
        filings += _load_filings("WHERE market='US' AND filed >= ? AND filed <= ?", (start, end))
        if query.get("cik"):
            filings = [f for f in filings if any(e.get("cik") == query["cik"] for e in f.get("entities") or [])]
        out["us"] = us
    if market in ("ALL", "BR"):
        br = {"error": None}
        try:
            _ensure_br_tickers()
            rows, meta = br_filings(start, end)
            if query.get("cd"):
                name = query.get("name") or ""
                rows_all = rows
                rows = [r for r in rows_all if r["cd"] == query["cd"]]
                # deals filed by the other side that name this company as the counterpart
                rows += [r for r in rows_all if r["cd"] != query["cd"] and counterpart(r.get("subject") or "")
                         and same_company(counterpart(r.get("subject") or ""), name)]
            br.update(meta)
            filings += rows
        except (SourceError, OSError, zipfile.BadZipFile, StopIteration) as e:
            br["error"] = str(e)[:200]
        out["br"] = br
    docs = _doc_rows([f["adsh"] for f in filings if f.get("market") == "US"])
    ds = build_deals(filings, docs)
    if query.get("cd"):
        ds = [d for d in ds if any((p or {}).get("cd") == query["cd"] for p in (d["target"], d["acquirer"], d["party"]))
              or same_company(d.get("counterpart"), query.get("name"))]
    if query.get("text"):
        ds = [d for d in ds if _matches_text(d, query["text"])]
    if confidence in ("high", "medium", "low"):
        ds = [d for d in ds if CONF_RANK[d["confidence"]] >= CONF_RANK[confidence]]
    out["deals"] = ds
    out["counts"] = {"deals": len(ds), "us": sum(d["market"] == "US" for d in ds), "br": sum(d["market"] == "BR" for d in ds),
                     "filings": sum(len(d["filings"]) for d in ds)}
    return out


def h_list(q):
    """MNA: M&A deals from SEC EDGAR deal filings and CVM IPE material facts, grouped by target.

    q: market= ALL|US|BR (default ALL); days= window, 1–365 (default 30, 365 for a company); q= ticker (PETR4, AAPL US)
    or name; refresh=1 re-reads the newest SEC days now (background); confidence= high|medium|low (minimum)"""
    return deals(market=q.get("market") or "ALL", days=int(q.get("days") or 0), q=q.get("q") or "",
                 refresh=q.get("refresh") == "1", confidence=(q.get("confidence") or "").lower())


ROUTES_GET = [(r"^/api/mna$", h_list)]
