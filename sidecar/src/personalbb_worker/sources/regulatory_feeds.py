"""Official regulatory feeds of REGS: regulators, supervisors, standard setters, gazettes and legislatures by region.

FEEDS is the registry, assembled from the region modules (regfeeds_br, regfeeds_eu, regfeeds_amer, regfeeds_apac).
Each entry is a dict built by feed(): the research_feeds fields (so research_feeds' RSS/Atom parsers read it) plus the
REGS fields regulator, region, jurisdiction, default document type, text policy and request method. MIRRORS lists the
regulator feeds that BI (research_feeds) already polls: REGS copies their rows from bi_item instead of polling twice.

fetch(feed, etag, modified) downloads one feed under one net source name (SOURCE, so the SOURCES switch and the
provider stats cover every REGS request), with a size cap and a conditional GET, and returns normalized rows;
parse(feed, text, now) is pure. A row is research_feeds' row (key, feed, kind, title, url, summary ≤ 300 characters,
authors, published_at, lang, doc, media, future, cats) plus type, ref, comment_close, effective_on, doc_url,
updated_at, significant, abstract and extra.

Stored per item: title, link, the feed's own lead, dates, references and deadlines. The official abstract (≤ 2000
characters) is kept only for feeds whose licence allows reuse (text="show"): US federal works (public domain), UK
Open Government Licence, EU reuse decision 2011/833/EU, CC BY, gov.br (CC BY-ND, kept verbatim). Never a press body.
"""

import email.utils
import json
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from ..net import SourceError, open_stream, record_ok
from . import research_feeds as rf

SOURCE = "Regulatory feeds"
MAX_BYTES = 3_000_000     # per feed body (newest items come first; the rest is not read)
TIMEOUT = 25
ABSTRACT_MAX = 2000       # characters of an official abstract kept for text="show" feeds
EXTRA_MAX = 4000          # bytes of the JSON `extra` of a row
DEFAULT_MAX_AGE = 400     # days: older items are dropped on the first (backfill) read
DEFAULT_WINDOW = 14       # days: {since} placeholder of date-windowed APIs

REGIONS = ("BR", "AMER", "EU", "UK", "APAC", "GLOBAL")
REGION_LABELS = {
    "BR": ("Brasil", "Brazil"), "AMER": ("Américas", "Americas"), "EU": ("UE e Europa", "EU & Europe"),
    "UK": ("Reino Unido", "UK"), "APAC": ("Ásia-Pacífico", "APAC"), "GLOBAL": ("Global (padrões internacionais)", "Global (standard setters)"),
}
# code -> (pt, en, region)
JURISDICTIONS = {
    "BR": ("Brasil", "Brazil", "BR"),
    "US": ("Estados Unidos", "United States", "AMER"), "CA": ("Canadá", "Canada", "AMER"), "MX": ("México", "Mexico", "AMER"),
    "CL": ("Chile", "Chile", "AMER"), "CO": ("Colômbia", "Colombia", "AMER"), "AR": ("Argentina", "Argentina", "AMER"),
    "EU": ("União Europeia", "European Union", "EU"), "CH": ("Suíça", "Switzerland", "EU"),
    "UK": ("Reino Unido", "United Kingdom", "UK"),
    "SG": ("Singapura", "Singapore", "APAC"), "HK": ("Hong Kong", "Hong Kong", "APAC"), "AU": ("Austrália", "Australia", "APAC"),
    "NZ": ("Nova Zelândia", "New Zealand", "APAC"), "JP": ("Japão", "Japan", "APAC"), "IN": ("Índia", "India", "APAC"),
    "CN": ("China", "China", "APAC"), "KR": ("Coreia do Sul", "South Korea", "APAC"), "MY": ("Malásia", "Malaysia", "APAC"),
    "ID": ("Indonésia", "Indonesia", "APAC"), "TH": ("Tailândia", "Thailand", "APAC"),
    "GLOBAL": ("Global", "Global", "GLOBAL"),
}

# Licence remarks (shown with every item; they decide what may be stored and shown).
PD = "Domínio público (governo federal dos EUA) / Public domain (US federal government)"
OGL = "Open Government Licence v3.0 (UK): reuso com atribuição / reuse with attribution"
EUREUSE = "Decisão 2011/833/UE, reuso com atribuição / EU reuse decision 2011/833/EU, reuse with attribution"
GOVBR = "gov.br CC BY-ND 3.0: texto sem alteração, com atribuição / unaltered text, with attribution"
BRPUB = "Ato oficial publicado (Lei 9.610/98 art. 8º, IV: atos oficiais não são protegidos) / Published official act (not copyrighted in Brazil)"
CCBY = "CC BY 4.0: reuso com atribuição / reuse with attribution"
CANADA = "Reprodução não comercial permitida (Governo do Canadá) / Non-commercial reproduction permitted (Government of Canada)"
COPY = "© do publicador, só título, link e resumo do feed, uso pessoal / © publisher, title, link and feed lead only, personal use"
VIA_G = rf.VIA_G

TEXTS = ("show", "brief", "none")   # show: text may be shown in the app and read by the AI brief; brief: only read for
                                    # the AI brief on the user's click; none: lead and link only
TYPES = ("proposal", "consultation", "final", "guidance", "enforcement", "speech", "report", "legislation", "decision",
         "notice", "press")

_PLACEHOLDER = re.compile(r"\{(year|prev_year|today|today_dmy|since|since_dmy)\}")


def feed(fid: str, regulator: str, publisher: str, name: str, url: str, *, jurisdiction: str, region: str | None = None,
         parser: str = "rss", poll: int = 180, licence: str = COPY, lang: str = "en", type: str | None = None,
         text: str = "none", core: bool = False, deny: str | None = None, allow: str | None = None,
         max_age_days: int = DEFAULT_MAX_AGE, cap: int = 60, method: str = "GET", body: object = None,
         headers: dict | None = None, window: int = DEFAULT_WINDOW, note: str = "") -> dict:
    """One registry entry. `url` (and a POST `body`) may hold {year} {prev_year} {today} {today_dmy} {since}
    {since_dmy}, filled at fetch time ({since} = today − `window` days). `type` is the default document type of the
    feed's items (None: the classifier decides from the words); `text` one of TEXTS."""
    if jurisdiction not in JURISDICTIONS:
        raise ValueError(f"unknown jurisdiction {jurisdiction!r} in feed {fid}")
    region = region or JURISDICTIONS[jurisdiction][2]
    if region not in REGIONS:
        raise ValueError(f"unknown region {region!r} in feed {fid}")
    if type is not None and type not in TYPES:
        raise ValueError(f"unknown type {type!r} in feed {fid}")
    if text not in TEXTS:
        raise ValueError(f"unknown text policy {text!r} in feed {fid}")
    d = rf._f(fid, publisher, regulator, name, url, poll, licence, "gov_finreg", region, "policy", "policy", lang=lang,
              parser=parser, core=core, deny=deny, allow=allow, max_age_days=max_age_days, cap=cap)
    d.update(regulator=regulator, region=region, jurisdiction=jurisdiction, type=type, text=text, method=method.upper(),
             body=body, headers=dict(headers or {}), window=window, note=note)
    return d


# ------------------------------------------------------------------ normalization helpers (pure)

def day(raw) -> str | None:
    """A calendar date as YYYY-MM-DD: date/datetime, ISO, dd/mm/yyyy, dd-mm-yyyy, dd.mm.yyyy, RFC 822, 'May 5, 2026'."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    if isinstance(raw, date):
        return raw.isoformat()
    s = str(raw).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return None
    m = re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", s)
    if m:
        try:
            return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
        except ValueError:
            return None
    s = re.sub(r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday),\s*", "", s, flags=re.I)  # FCA
    m = re.match(r"(\d{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3,9})\.?,? (\d{4})\b", s)  # 2 December 2026 (UK, EU)
    if m and m[2][:3].lower() in rf._MONTHS:
        try:
            return date(int(m[3]), rf._MONTHS[m[2][:3].lower()], int(m[1])).isoformat()
        except ValueError:
            return None
    dt = rf.parse_date(s)
    return dt.date().isoformat() if dt else None


def clip(text: str | None, n: int) -> str | None:
    if not text:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text or None
    cut = text[:n]
    sp = cut.rfind(" ")
    return re.sub(r"[\s.,;:…-]+$", "", cut[:sp] if sp > n * 0.7 else cut) + "…"


def _extra(extra: dict | None) -> dict:
    if not extra:
        return {}
    out = {k: v for k, v in extra.items() if v not in (None, "", [], {})}
    while out and len(json.dumps(out, ensure_ascii=False)) > EXTRA_MAX:
        out.pop(max(out, key=lambda k: len(json.dumps(out[k], ensure_ascii=False))))
    return out


def extend(r: dict, feed: dict, *, type: str | None = None, ref: str | None = None, comment_close=None, effective_on=None,
           doc_url: str | None = None, updated_at=None, significant: bool = False, abstract: str | None = None,
           extra: dict | None = None) -> dict:
    """Adds the REGS fields to a research_feeds row (in place) and returns it."""
    doc = rf.canonical(urllib.parse.urljoin(feed["url"], doc_url)) if doc_url else ""
    upd = rf.parse_date(updated_at) if isinstance(updated_at, str) else updated_at
    r.update(type=type or feed["type"], ref=(re.sub(r"\s+", " ", ref).strip()[:120] or None) if ref else None,
             comment_close=day(comment_close), effective_on=day(effective_on), doc_url=doc or None,
             updated_at=rf.iso(upd) if isinstance(upd, datetime) else None, significant=bool(significant),
             abstract=clip(abstract, ABSTRACT_MAX) if feed["text"] == "show" else None, extra=_extra(extra))
    return r


def row(feed: dict, title: str, url: str, summary: str = "", raw_date: str = "", *, now: datetime | None = None,
        authors: list[str] | None = None, cats: list[str] | None = None, doc: str | None = None, **regs) -> dict | None:
    """research_feeds._row (canonical link, dates, age and allow/deny filters, lead ≤ 300) + extend(**regs).
    None when the item is dropped (no title/link, too old, denied)."""
    r = rf._row(feed, title, url, summary, raw_date, authors or [], cats, doc=doc, now=now)
    if r and r["published_at"] and (d := day_only(raw_date)):
        r["published_at"] = d  # the day alone: midnight UTC would read as the evening before west of Greenwich
    return extend(r, feed, **regs) if r else None


_ISO_DAY = re.compile(r"\s*(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?")
_CLOCK = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?")


def day_only(raw_date) -> str | None:
    """'YYYY-MM-DD' when the source gives a publication day without a time of day: no time at all ("2026-12-02",
    "2 December 2026"), or midnight in the source's own zone (a parser's local midnight, "…T00:00:00-03:00", or an
    RFC 822 "00:00:00 GMT"); the day is the source's, not UTC's. None for a real time."""
    s = str(raw_date or "").strip()
    if not s:
        return None
    m = _ISO_DAY.match(s)
    if m:
        midnight = m[2] is None or (m[2] == "00" and m[3] == "00" and (m[4] or "00") == "00")
        return m[1] if midnight else None
    t = _CLOCK.search(s)
    if t is None:
        dt = rf.parse_date(s)
        return dt.date().isoformat() if dt else None
    if (int(t[1]), int(t[2]), int(t[3] or 0)) != (0, 0, 0):
        return None
    try:
        return email.utils.parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def _per_item(feed: dict, text: str, now: datetime | None, tag: str, parse, date_tags: tuple[str, ...]) -> list[dict]:
    """A research_feeds parser run on one <tag> at a time, so each row's own raw date goes through day_only (the
    shared parsers keep only the parsed instant, and a bare day would come out as midnight UTC); plus the feed's
    default REGS fields. The item text is the same the parser itself splits out."""
    rows = []
    for block in re.split(rf"<{tag}[\s>]", text)[1:]:
        raw = rf.text_of(block.split(f"</{tag}>")[0], *date_tags)
        for r in parse(feed, f"<{tag}>{block}", now):
            if r.get("published_at") and (d := day_only(raw)):
                r["published_at"] = d
            rows.append(extend(r, feed))
    return rows


def parse_rss(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """RSS 2.0 / RDF through research_feeds, plus the feed's default REGS fields."""
    text = re.sub(r"<(/?)rss:(item|title|link|description)\b", r"<\1\2", text)  # as rf.parse_rss does before splitting
    return _per_item(feed, text, now, "item", rf.parse_rss, ("pubDate", "dc:date", "date", "a10:updated", "published"))


def parse_atom(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    return _per_item(feed, text, now, "entry", rf.parse_atom, ("published", "updated"))


def parse_govbr(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    return _per_item(feed, text, now, "item", rf.parse_govbr, ("dc:date",))


def json_of(text: str, feed: dict):
    try:
        return json.loads(text)
    except ValueError as e:
        raise SourceError(SOURCE, f"{feed['id']}: resposta não é JSON / response is not JSON") from e


# Parsers shared by every region; region modules add theirs to their own PARSERS dict.
BASE_PARSERS = {"rss": parse_rss, "atom": parse_atom, "govbr": parse_govbr}


# ------------------------------------------------------------------ registry (assembled lazily: no import cycle)

_registry: dict | None = None


def _load() -> dict:
    global _registry
    if _registry is None:
        from . import regfeeds_amer, regfeeds_apac, regfeeds_br, regfeeds_eu
        feeds, parsers = [], dict(BASE_PARSERS)
        for mod in (regfeeds_br, regfeeds_amer, regfeeds_eu, regfeeds_apac):
            feeds.extend(mod.FEEDS)
            for name, fn in getattr(mod, "PARSERS", {}).items():
                if name in parsers and parsers[name] is not fn:
                    raise ValueError(f"parser {name!r} defined twice")
                parsers[name] = fn
        ids = [f["id"] for f in feeds]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"duplicate REGS feed ids: {sorted(dup)}")
        clash = set(ids) & set(MIRRORS)
        if clash:
            raise ValueError(f"REGS feed ids clash with BI mirrors: {sorted(clash)}")
        missing = [f["id"] for f in feeds if f["parser"] not in parsers]
        if missing:
            raise ValueError(f"feeds with an unknown parser: {missing}")
        _registry = {"feeds": feeds, "by_id": {f["id"]: f for f in feeds}, "parsers": parsers}
    return _registry


def feeds() -> list[dict]:
    """Every REGS feed (polled by REGS itself)."""
    return _load()["feeds"]


def by_id(fid: str) -> dict | None:
    return _load()["by_id"].get(fid)


def parsers() -> dict:
    return _load()["parsers"]


# BI feeds (research_feeds.FEEDS ids) that are regulators or policy bodies: REGS reads their bi_item rows instead of
# polling them again. Values: the REGS fields of their items (type None = the classifier decides).
MIRRORS: dict[str, dict] = {
    "sec_press": dict(regulator="SEC", jurisdiction="US", region="AMER", type=None, text="show", licence=PD),
    "sec_speeches": dict(regulator="SEC", jurisdiction="US", region="AMER", type="speech", text="show", licence=PD),
    "sec_lit": dict(regulator="SEC", jurisdiction="US", region="AMER", type="enforcement", text="show", licence=PD),
    "cftc": dict(regulator="CFTC", jurisdiction="US", region="AMER", type=None, text="show", licence=PD),
    "occ": dict(regulator="OCC", jurisdiction="US", region="AMER", type=None, text="show", licence=PD),
    "fdic": dict(regulator="FDIC", jurisdiction="US", region="AMER", type=None, text="show", licence=PD),
    "fed_bcreg": dict(regulator="FED", jurisdiction="US", region="AMER", type=None, text="show", licence=PD),
    "fed_press": dict(regulator="FED", jurisdiction="US", region="AMER", type=None, text="show", licence=PD),
    "fedreg": dict(regulator="FR", jurisdiction="US", region="AMER", type="final", text="show", licence=PD,
                   day_only=True),  # publication_date is a day: BI stores it as midnight UTC
    "boc_press": dict(regulator="BOC", jurisdiction="CA", region="AMER", type=None, text="none", licence=CANADA),
    "esma": dict(regulator="ESMA", jurisdiction="EU", region="EU", type=None, text="brief", licence=EUREUSE),
    "ssm": dict(regulator="SSM", jurisdiction="EU", region="EU", type=None, text="brief", licence=EUREUSE),
    "ecb_press": dict(regulator="ECB", jurisdiction="EU", region="EU", type=None, text="brief", licence=EUREUSE, publisher="European Central Bank"),
    "snb": dict(regulator="SNB", jurisdiction="CH", region="EU", type=None, text="none", licence=COPY),
    "boe_news": dict(regulator="BOE", jurisdiction="UK", region="UK", type=None, text="brief", licence=COPY),
    "bis_press": dict(regulator="BIS", jurisdiction="GLOBAL", region="GLOBAL", type=None, text="brief", licence=rf.ATT,
                      publisher="Bank for International Settlements"),
    "bis_fsi": dict(regulator="BIS", jurisdiction="GLOBAL", region="GLOBAL", type="report", text="brief", licence=rf.ATT,
                    publisher="Bank for International Settlements"),
    "rbi": dict(regulator="RBI", jurisdiction="IN", region="APAC", type=None, text="none", licence=COPY),
    "boj": dict(regulator="BOJ", jurisdiction="JP", region="APAC", type=None, text="none", licence=COPY),
    "govbr_cade": dict(regulator="CADE", jurisdiction="BR", region="BR", type=None, text="show", licence=GOVBR,
                       publisher="Conselho Administrativo de Defesa Econômica"),
    "govbr_fazenda": dict(regulator="MF", jurisdiction="BR", region="BR", type=None, text="show", licence=GOVBR),
    "camara_eco": dict(regulator="CAM", jurisdiction="BR", region="BR", type="legislation", text="none", licence=COPY),
}


# ------------------------------------------------------------------ download (one net source for all of REGS)

def url_of(feed: dict, now: datetime | None = None, template: str | None = None) -> str:
    """The feed URL (or `template`) with its date placeholders filled for `now` (UTC)."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=feed.get("window") or DEFAULT_WINDOW)
    values = {"year": f"{now.year}", "prev_year": f"{now.year - 1}", "today": now.date().isoformat(),
              "today_dmy": now.strftime("%d/%m/%Y"), "since": since.date().isoformat(), "since_dmy": since.strftime("%d/%m/%Y")}
    return _PLACEHOLDER.sub(lambda m: values[m[1]], template if template is not None else feed["url"])


def _fill(obj, feed: dict, now: datetime | None):
    if isinstance(obj, str):
        return url_of(feed, now, obj)
    if isinstance(obj, dict):
        return {k: _fill(v, feed, now) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_fill(v, feed, now) for v in obj]
    return obj


def download(feed: dict, cond: dict | None = None, now: datetime | None = None) -> tuple[bytes | None, dict]:
    """(body ≤ MAX_BYTES, or None on 304; lower-cased headers). GET through research_feeds.download (conditional GET,
    gzip, the SEC user agent for sec.gov); POST with the feed's JSON body through net.open_stream."""
    url = url_of(feed, now)
    if feed["method"] == "GET":
        return rf.download(url, SOURCE, {**feed["headers"], **(cond or {})}, cap=MAX_BYTES)
    hdr = {"Accept": "application/json, */*;q=0.5", **feed["headers"]}
    try:
        resp = open_stream(url, SOURCE, headers=hdr, json_body=_fill(feed["body"], feed, now) if feed["body"] is not None else {},
                           timeout=TIMEOUT)
    except SourceError:
        raise
    try:
        with resp:
            body = resp.read(MAX_BYTES)
            out = {k.lower(): v for k, v in resp.headers.items()}
        body = rf._inflate(body)
    except Exception as e:  # noqa: BLE001 — a connection cut while reading
        record_ok(SOURCE, False, "network error")
        raise SourceError(SOURCE, f"network error: {type(e).__name__}") from e
    record_ok(SOURCE)
    return body, out


def parse(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """Rows of one feed, newest first, at most feed["cap"], one per link (pure)."""
    head = text[:3000].lower()
    if feed["parser"] in ("rss", "atom", "govbr") and "<html" in head and not re.search(r"<(rss|feed|rdf:rdf|channel)\b", head):
        raise SourceError(SOURCE, f"{feed['id']}: a resposta é HTML, não um feed / the response is HTML, not a feed")
    parser = feed["parser"]
    if parser == "rss" and "<item" not in text and "<rss:item" not in text and "<entry" in text:
        parser = "atom"
    rows, seen = [], set()
    for r in parsers()[parser](feed, text, now):
        if r and r["key"] not in seen:
            seen.add(r["key"])
            rows.append(r)
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows[:feed["cap"]]


def fetch(feed: dict, etag: str | None = None, modified: str | None = None, now: datetime | None = None) -> tuple[list[dict] | None, dict]:
    """(rows, {etag, modified}); rows None when the feed did not change since the stored validators."""
    cond = {}
    if etag:
        cond["If-None-Match"] = etag
    if modified:
        cond["If-Modified-Since"] = modified
    body, hdr = download(feed, cond, now)
    if body is None:
        return None, {"etag": etag, "modified": modified}
    return parse(feed, rf.decode(body), now), {"etag": hdr.get("etag"), "modified": hdr.get("last-modified")}


def test() -> str:
    """Connector check (SOURCES → Test): one small official feed."""
    f = by_id("fedreg_sec") or feeds()[0]
    rows, _ = fetch(f)
    return f"{f['regulator']}: {len(rows or [])} itens / items"
