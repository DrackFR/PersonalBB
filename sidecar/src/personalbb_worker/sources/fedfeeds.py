"""Federal Reserve communications for FEDS (federalreserve.gov, keyless): which documents exist, and their text.

Lists
* FOMC statements and minutes: the FOMC calendar page (the meetings of the last ~5 years with their statement and
  minutes links and the minutes' release dates) and, for older years, the yearly historical pages
  (fomchistoricalYYYY.htm); the monetary-policy press-release feed adds what is newer than the cached page.
* Speeches and testimony: the RSS feeds (15 newest each) and the JSON lists the site's own archive pages read
  (/json/ne-speeches.json and /json/ne-testimony.json: every item since 2006 with the speaker's title and name and the
  venue). The feeds only name the speaker's surname; the archive gives the full name.

Documents
* One HTML page each. The article (div#article, up to the footnotes rule) is read with html.parser into paragraphs,
  headings flagged ("Staff Review of the Economic Situation"); minutes stop at the Attendance list; share menus,
  footnote markers, the media-inquiries line and the implementation-note link are dropped. A published statement or
  speech does not change, so a document is cached for good (DOC_TTL) under kv "fedsent:doc:v1:<url>"; the lists for
  TTL (feeds, calendar page), ARCHIVE_TTL (JSON archive) and HIST_TTL (a closed year's historical page)."""

import html
import re
from datetime import date
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "Federal Reserve"
BASE = "https://www.federalreserve.gov"
HOST = "www.federalreserve.gov"
FEEDS = {"monetary": f"{BASE}/feeds/press_monetary.xml", "speech": f"{BASE}/feeds/speeches.xml",
         "testimony": f"{BASE}/feeds/testimony.xml"}
ARCHIVES = {"speech": f"{BASE}/json/ne-speeches.json", "testimony": f"{BASE}/json/ne-testimony.json"}
CALENDAR = f"{BASE}/monetarypolicy/fomccalendars.htm"
HISTORICAL = BASE + "/monetarypolicy/fomchistorical{year}.htm"
TTL = 3 * 3600                 # feeds and the FOMC calendar page
ARCHIVE_TTL = 12 * 3600        # the speeches / testimony JSON lists (450 KB / 100 KB)
HIST_TTL = 30 * 86400          # a closed year's FOMC historical page
DOC_TTL = 3650 * 86400         # a published document does not change: kept for good (cachegc may drop it unread)
OLDEST_YEAR = 2006             # the speeches / testimony archive starts here; the cached list keeps every item since
TEXT_MAX = 400_000
KINDS = ("statement", "minutes", "speech", "testimony")
FOMC = "FOMC"

_MONTHS = {m: i + 1 for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                           "september", "october", "november", "december"))}
_DOC_PATH = re.compile(r"^/(?:newsevents/pressreleases/monetary\d{8}[a-z]\d?\.htm|monetarypolicy/fomcminutes\d{8}\.htm|"
                       r"newsevents/(?:speech|testimony)/[a-z][a-z\-]*\d{8}[a-z]?\d?\.htm)$")
_URL_DAY = re.compile(r"(\d{4})(\d{2})(\d{2})[a-z]?\d?\.htm$")
_RELEASED = re.compile(r"Released\s+([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})")
_MIN_TITLE = re.compile(r"Minutes of the Federal Open Market Committee,?\s+([A-Za-z]+)\s+(\d{1,2})"
                        r"(?:\s*[-–]\s*(?:([A-Za-z]+)\s+)?(\d{1,2}))?,\s+(\d{4})", re.I)
# first match wins on a leading prefix: a longer title goes before the shorter one it starts with
_TITLES = ("Vice Chairman for Supervision and Chair of the Financial Stability Board", "Vice Chairman for Supervision",
           "Vice Chair for Supervision", "First Vice President", "Executive Vice President",
           "Senior Vice President", "Vice Chairman", "Vice Chair", "Chairwoman", "Chairman", "Chair Pro Tempore", "Chair", "Governor",
           "President")


# ------------------------------------------------------------------ small helpers (pure)

def clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(s or "").replace("​", "")).strip()


def url_day(url: str) -> str | None:
    """The date in a Fed document URL (monetary20261028a.htm, fomcminutes20261028.htm, bowman20261125a.htm)."""
    m = _URL_DAY.search(url or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def _month_day(month: str, day: str, year: str) -> str | None:
    mm = _MONTHS.get((month or "").strip().lower())
    try:
        return date(int(year), mm, int(day)).isoformat() if mm else None
    except ValueError:
        return None


def check_url(url: str) -> str:
    """The canonical https URL of a Fed statement, minutes, speech or testimony page; ValueError for anything else."""
    u = (url or "").strip().split("#", 1)[0].split("?", 1)[0]
    u = re.sub(r"^http://", "https://", u)
    if u.startswith("/"):
        u = BASE + u
    m = re.match(r"^https://(?:www\.)?federalreserve\.gov(/.*)$", u)
    if not m or not _DOC_PATH.match(m.group(1)):
        raise ValueError("url= deve ser um comunicado, ata, discurso ou depoimento em federalreserve.gov / url= must be a "
                         "statement, minutes, speech or testimony page on federalreserve.gov")
    return BASE + m.group(1)


def split_speaker(raw: str | None) -> tuple[str | None, str | None]:
    """("Michelle W. Bowman", "Vice Chair for Supervision") from "Vice Chair for Supervision Michelle W. Bowman";
    ("Randall D. Guynn", "Director, Division of …") from "Randall D. Guynn, Director, Division of …"."""
    s = clean(raw or "")
    if not s:
        return None, None
    name, _, rest = s.partition(",")
    name = name.strip()
    for t in _TITLES:
        if name.startswith(t + " "):
            return name[len(t):].strip(), t
    return name, rest.strip() or None


def minutes_meeting(title: str) -> str | None:
    """Last day of the meeting named in "Minutes of the Federal Open Market Committee, October 27-28, 2026"."""
    m = _MIN_TITLE.search(title or "")
    if not m:
        return None
    month = m.group(3) or m.group(1)
    day = m.group(4) or m.group(2)
    return _month_day(month, day, m.group(5))


# ------------------------------------------------------------------ lists (pure parsers)

def _tag(item: str, name: str) -> str:
    m = re.search(rf"<{name}(?:\s[^>]*)?>([\s\S]*?)</{name}>", item, re.I)
    if not m:
        return ""
    v = m.group(1).strip()
    c = re.match(r"^<!\[CDATA\[([\s\S]*?)\]\]>$", v)
    return clean(re.sub(r"<[^>]+>", " ", c.group(1) if c else v))


def parse_rss(data: bytes | str) -> list[dict]:
    """RSS 2.0 → [{title, link, day, description}] (regex reader: no XML entity expansion)."""
    text = data.decode("utf-8-sig", "replace") if isinstance(data, bytes) else data
    if "<rss" not in text[:400] and "<channel" not in text:
        raise SourceError(SOURCE, "feed sem RSS / feed is not RSS")
    out = []
    for it in re.split(r"<item[\s>]", text)[1:]:
        it = it.split("</item>", 1)[0]
        title, link = _tag(it, "title"), _tag(it, "link") or _tag(it, "guid")
        if not title or not link.startswith("http"):
            continue
        day = None
        try:
            day = parsedate_to_datetime(_tag(it, "pubDate")).date().isoformat()
        except (TypeError, ValueError, IndexError):
            pass
        out.append({"title": title, "link": link.replace("http://", "https://", 1), "day": day,
                    "description": _tag(it, "description") or None})
    return out


def parse_archive(data: bytes | str, kind: str, since_year: int | None = None) -> list[dict]:
    """The site's JSON list of speeches or testimony → [{kind, url, date, title, speaker, role, location}]."""
    import json
    text = data.decode("utf-8-sig", "replace") if isinstance(data, bytes) else data
    try:
        rows = json.loads(text.strip().lstrip("﻿"))
    except ValueError as e:
        raise SourceError(SOURCE, f"lista {kind} ilegível / unreadable {kind} list: {e}") from None
    if not isinstance(rows, list):
        raise SourceError(SOURCE, f"lista {kind} com formato inesperado / unexpected {kind} list shape")
    out = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("l") or not r.get("d"):
            continue
        link = r["l"] if str(r["l"]).startswith("http") else BASE + str(r["l"])
        day = url_day(link)
        if not day:
            m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(r["d"]))
            day = date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat() if m else None
        if not day or (since_year and int(day[:4]) < since_year):
            continue
        name, role = split_speaker(r.get("s"))
        out.append({"kind": kind, "url": link, "date": day, "title": clean(r.get("t") or ""), "speaker": name, "role": role,
                    "location": clean(r.get("lo") or "") or None})
    if not out and rows:
        raise SourceError(SOURCE, f"lista {kind} sem itens reconhecíveis / {kind} list without recognisable items")
    return out


def _nearest_release(page: str, pos: int, meeting: str, span: int = 400) -> str | None:
    """The "Released …" note closest to a minutes link (after it on the calendar page, before it on the historical
    pages), among the notes 1-90 days after the meeting: a neighbouring meeting's note is never taken."""
    lo, hi = date.fromisoformat(meeting).toordinal() + 1, date.fromisoformat(meeting).toordinal() + 90
    best = None
    for m in _RELEASED.finditer(page, max(0, pos - span), min(len(page), pos + span)):
        day = _month_day(m.group(1), m.group(2), m.group(3))
        if not day or not lo <= date.fromisoformat(day).toordinal() <= hi:
            continue
        d = abs(m.start() - pos)
        if best is None or d < best[0]:
            best = (d, day)
    return best[1] if best else None


def parse_fomc_page(page: str, historical: bool = False) -> list[dict]:
    """Statements and minutes linked from the FOMC calendar page (or a historical page: only links titled
    "Statement" there, as that page also links other press releases) → [{kind, url, date, meeting, title, speaker}].
    A statement is dated by its URL (released the last day of the meeting); minutes by their "Released …" note, or
    meeting + 21 days marked date_estimated when the note is missing."""
    out, seen = [], set()
    st_rx = (r'<a href="(/newsevents/pressreleases/monetary(\d{8})a\.htm)">\s*Statement\s*</a>' if historical
             else r'href="(/newsevents/pressreleases/monetary(\d{8})a\.htm)"')
    for m in re.finditer(st_rx, page):
        url = BASE + m.group(1)
        if url in seen:
            continue
        seen.add(url)
        day = url_day(url)
        out.append({"kind": "statement", "url": url, "date": day, "meeting": day, "title": "FOMC statement", "speaker": FOMC})
    for m in re.finditer(r'href="(/monetarypolicy/fomcminutes(\d{8})\.htm)"', page):
        url = BASE + m.group(1)
        if url in seen:
            continue
        seen.add(url)
        meeting = url_day(url)
        if not meeting:
            continue
        rel = _nearest_release(page, m.start(), meeting)
        row = {"kind": "minutes", "url": url, "date": rel, "meeting": meeting, "title": f"Minutes of the FOMC meeting of {meeting}",
               "speaker": FOMC}
        if not rel:
            row["date"] = date.fromordinal(date.fromisoformat(meeting).toordinal() + 21).isoformat()
            row["date_estimated"] = True
        out.append(row)
    return out


def rss_fomc(items: list[dict]) -> list[dict]:
    """FOMC statements and minutes among the monetary-policy press releases (other releases are left out)."""
    out = []
    for it in items:
        t = it["title"].lower()
        if "fomc statement" in t and re.search(r"/monetary\d{8}a\.htm$", it["link"]):
            day = url_day(it["link"])
            out.append({"kind": "statement", "url": it["link"], "date": day, "meeting": day, "title": "FOMC statement", "speaker": FOMC})
        elif t.startswith("minutes of the federal open market committee"):
            meeting = minutes_meeting(it["title"])
            if meeting:
                out.append({"kind": "minutes", "url": f"{BASE}/monetarypolicy/fomcminutes{meeting.replace('-', '')}.htm",
                            "date": it["day"] or meeting, "meeting": meeting, "title": f"Minutes of the FOMC meeting of {meeting}",
                            "speaker": FOMC})
    return out


def rss_talks(items: list[dict], kind: str, names: dict[str, str] | None = None) -> list[dict]:
    """Speeches / testimony from their feed: "Bowman, Modernizing …" → speaker (full name from `names`, the archive's
    surname → name map, when known) and title; dated by the URL."""
    out = []
    for it in items:
        speaker, _, title = it["title"].partition(",")
        if not title:
            speaker, title = None, it["title"]
        speaker = (speaker or "").strip() or None
        full = (names or {}).get((speaker or "").lower())
        out.append({"kind": kind, "url": it["link"], "date": url_day(it["link"]) or it["day"], "title": title.strip(),
                    "speaker": full or speaker, "role": None, "location": None})
    return [r for r in out if r["date"]]


# ------------------------------------------------------------------ document text (pure)

_VOID = {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr", "param"}
_BLOCK = {"p", "div", "li", "tr", "blockquote", "ul", "ol", "table", "td", "th", "dd", "dt", "section", "article", "pre",
          "figcaption", "caption"}
_HEADS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_SKIP_TAGS = {"script", "style", "noscript", "sup", "button", "form", "select", "nav", "iframe", "svg", "figure", "template"}
_SKIP_CLASSES = {"share", "shareDL", "shareDL__dropdown", "dropdown-menu", "list-unstyled", "sr-only", "visually-hidden"}
_META = {"article__time": "date_text", "title": "title", "speaker": "speaker", "location": "location", "releaseTime": None}
_JUNK = re.compile(r"^(?:share|return to text|back to top|accessible version|\[email\s*protected\]|pdf|html|last update:?.*|"
                   r"watch live|watch video|related content|related information|video|audio)$", re.I)
_JUNK_START = ("for media inquiries", "implementation note issued", "last update", "accessible keys for video")


class _Article(HTMLParser):
    """Paragraphs of a Fed article fragment, headings flagged; meta (title, speaker, location, date) kept apart."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.meta: dict[str, str] = {}
        self.buf: list[str] = []
        self.skip_tag, self.skip_depth = None, 0
        self.meta_key, self.meta_tag, self.meta_depth, self.meta_buf = None, None, 0, []
        self.stopped = False
        self.p_lead = False        # a <p> started and no text yet
        self.strong_lead = False   # inside a <strong> that opened the paragraph
        self.lead_done = False     # that <strong> closed and nothing followed yet: a <br> now makes it a heading

    def _text(self) -> str:
        return clean("".join(self.buf))

    def _flush(self, heading: bool = False) -> None:
        text, self.buf = self._text(), []
        self.p_lead = self.strong_lead = self.lead_done = False
        if self.stopped or not text:
            return
        if _JUNK.match(text) or text.lower().startswith(_JUNK_START):
            return
        text = re.sub(r"\s*Return to text\s*$", "", text)
        if heading and "title" not in self.meta and not self.blocks:
            self.meta["title"] = text  # minutes: the page's own <h3>
            return
        if heading and text.lower().rstrip(": ") == "attendance":
            self.stopped = True  # the minutes' attendance list follows: names, not text
            return
        self.blocks.append({"text": text, "h": heading})

    def _end_meta(self) -> None:
        text, key = clean("".join(self.meta_buf)), _META[self.meta_key]
        self.meta_key, self.meta_tag, self.meta_depth, self.meta_buf = None, None, 0, []
        if key and text and key not in self.meta:
            self.meta[key] = text

    def handle_starttag(self, tag, attrs):
        if self.skip_tag:
            if tag == self.skip_tag and tag not in _VOID:
                self.skip_depth += 1
            return
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        if self.meta_key is not None:
            if self.meta_tag == "p" and (tag in _BLOCK or tag in _HEADS):
                self._end_meta()        # an unclosed <p class="releaseTime"> ends where the next block starts
            elif tag == self.meta_tag:
                self.meta_depth += 1
                return
            else:
                if tag == "br":
                    self.meta_buf.append(" ")
                return
        href = a.get("href") or ""
        if tag in _SKIP_TAGS or classes & _SKIP_CLASSES or (tag == "a" and href.startswith("#f")):
            if tag not in _VOID:
                self.skip_tag, self.skip_depth = tag, 1
            return
        key = next((k for k in _META if k in classes), None)
        if key and tag not in _VOID:
            self.meta_key, self.meta_tag, self.meta_depth, self.meta_buf = key, tag, 1, []
            return
        if tag == "hr":
            self._flush()
            self.stopped = True  # footnotes and references follow
        elif tag in _HEADS:
            self._flush()
        elif tag in _BLOCK:
            self._flush()
            self.p_lead = tag == "p"
        elif tag == "br":
            if self.lead_done and self._text():
                self._flush(heading=True)   # "<p><strong>Staff Review …</strong><br />The staff …"
            else:
                self.buf.append(" ")
        elif tag in ("strong", "b") and self.p_lead and not self._text():
            self.strong_lead = True

    def handle_endtag(self, tag):
        if self.skip_tag:
            if tag == self.skip_tag:
                self.skip_depth -= 1
                if self.skip_depth <= 0:
                    self.skip_tag = None
            return
        if self.meta_key is not None:
            if tag == self.meta_tag:
                self.meta_depth -= 1
                if self.meta_depth <= 0:
                    self._end_meta()
            return
        if tag in ("strong", "b") and self.strong_lead:
            self.strong_lead, self.lead_done, self.p_lead = False, True, False
        elif tag in _HEADS:
            self._flush(heading=True)
        elif tag in _BLOCK:
            self._flush()

    def handle_data(self, data):
        if self.skip_tag:
            return
        if self.meta_key is not None:
            self.meta_buf.append(data)
            return
        if self.stopped:
            return
        if data.strip():
            if self.lead_done:
                self.lead_done = False      # text right after the bold lead: an ordinary paragraph ("Voting for …: names")
            if not self.strong_lead:
                self.p_lead = False
        self.buf.append(data)


def _fragment(page: str) -> str:
    h = re.sub(r"<!--[\s\S]*?-->", " ", page or "")
    i = -1
    for marker in ('id="article"', "id='article'", 'id="content"', "id='content'"):
        i = h.find(marker)
        if i >= 0:
            break
    i = h.find(">", i) + 1 if i >= 0 else 0
    ends = [j for j in (h.find('id="lastUpdate"', i), h.find("id='lastUpdate'", i), h.find("<footer", i)) if j > 0]
    j = min(ends) if ends else len(h)
    return h[i:h.rfind("<", i, j) if j < len(h) else j]


def parse_document(page: str) -> dict:
    """{title, speaker_raw, location, date_text, blocks: [{text, h}]} of a Fed statement, minutes, speech or testimony."""
    p = _Article()
    p.feed(_fragment(page))
    p.close()
    p._flush()
    blocks, n = [], 0
    for b in p.blocks:
        if n + len(b["text"]) > TEXT_MAX:
            break
        blocks.append(b)
        n += len(b["text"])
    return {"title": p.meta.get("title"), "speaker_raw": p.meta.get("speaker"), "location": p.meta.get("location"),
            "date_text": p.meta.get("date_text"), "blocks": blocks}


# ------------------------------------------------------------------ fetching (cached)

def _get(url: str, timeout: float = 40) -> bytes:
    return get_bytes(url, SOURCE, timeout=timeout)


def decode(data: bytes) -> str:
    """The site serves UTF-8; an older page in Windows-1252 is read as such rather than with replacement marks."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _note(meta: dict, ingested: str | None, stale: bool) -> None:
    if ingested and (meta.get("ingested_at") is None or ingested < meta["ingested_at"]):
        meta["ingested_at"] = ingested
    meta["stale"] = bool(meta.get("stale")) or bool(stale)


def _take(meta: dict, name: str, key: str, ttl: float, fetch) -> list:
    try:
        data, ingested, stale = cached(key, ttl, fetch)
    except SourceError as e:
        meta["errors"][name] = str(e)
        return []
    _note(meta, ingested, stale)
    return data or []


def fomc_documents(first_year: int, today: date | None = None) -> tuple[list[dict], dict]:
    """FOMC statements and minutes from first_year on: the calendar page, the historical pages of older years, and the
    monetary-policy feed for what is newer than the cached page. ({url: row} merged, meta {ingested_at, stale, errors})."""
    today = today or date.today()
    meta: dict = {"ingested_at": None, "stale": False, "errors": {}}
    rows: dict[str, dict] = {}
    cal = _take(meta, "FOMC calendar", "fedsent:list:calendar", TTL,
                lambda: _nonempty(parse_fomc_page(decode(_get(CALENDAR))), "FOMC calendar"))
    for r in cal:
        rows[r["url"]] = r
    years = [int(r["meeting"][:4]) for r in cal if r.get("meeting")]
    first_on_page = min(years) if years else today.year - 5
    for y in range(max(first_year, 1996), min(first_on_page, today.year - 4)):
        for r in _take(meta, f"FOMC {y}", f"fedsent:list:hist:{y}", HIST_TTL,
                       lambda y=y: _nonempty(parse_fomc_page(decode(_get(HISTORICAL.format(year=y))), True), f"FOMC {y}")):
            rows.setdefault(r["url"], r)
    for r in rss_fomc(_take(meta, "Monetary policy feed", "fedsent:list:rss:monetary", TTL, lambda: parse_rss(_get(FEEDS["monetary"])))):
        if r["url"] in rows:
            if r["kind"] == "minutes" and rows[r["url"]].get("date_estimated"):
                rows[r["url"]].update(date=r["date"], date_estimated=False)
            continue
        rows[r["url"]] = r
    return list(rows.values()), meta


def talks(kind: str, today: date | None = None) -> tuple[list[dict], dict]:
    """Speeches or testimony: the JSON archive merged with the feed (newest items, possibly not archived yet). `today`
    is accepted for symmetry with fomc_documents (the list does not depend on it)."""
    meta: dict = {"ingested_at": None, "stale": False, "errors": {}}
    # every item since OLDEST_YEAR (what /api/econ/fedsent accepts); catalogue() keeps the period asked. v2: the v1
    # lists kept only the last 7 years
    arch = _take(meta, f"{kind} archive", f"fedsent:list:json:v2:{kind}", ARCHIVE_TTL,
                 lambda: parse_archive(_get(ARCHIVES[kind], timeout=60), kind, OLDEST_YEAR))
    rows = {r["url"]: r for r in arch}
    names = {}
    for r in sorted(arch, key=lambda r: r["date"]):
        if r.get("speaker"):
            names[r["speaker"].split()[-1].lower()] = r["speaker"]
    feed = _take(meta, f"{kind} feed", f"fedsent:list:rss:{kind}", TTL, lambda: parse_rss(_get(FEEDS[kind])))
    for r in rss_talks(feed, kind, names):
        rows.setdefault(r["url"], r)
    return list(rows.values()), meta


def _nonempty(rows: list, name: str) -> list:
    if not rows:
        raise SourceError(SOURCE, f"{name}: página sem documentos (layout mudou?) / page without documents (layout changed?)")
    return rows


def catalogue(start: date, end: date, kinds: tuple[str, ...] = KINDS, today: date | None = None) -> tuple[list[dict], dict]:
    """Every listed document of the kinds asked dated start..end, newest first, and the merged list meta."""
    meta: dict = {"ingested_at": None, "stale": False, "errors": {}}
    rows: list[dict] = []
    if {"statement", "minutes"} & set(kinds):
        got, m = fomc_documents(start.year, today)
        rows += [r for r in got if r["kind"] in kinds]
        _merge(meta, m)
    for kind in ("speech", "testimony"):
        if kind in kinds:
            got, m = talks(kind, today)
            rows += got
            _merge(meta, m)
    lo, hi = start.isoformat(), end.isoformat()
    rows = [r for r in rows if r.get("date") and lo <= r["date"] <= hi]
    rows.sort(key=lambda r: (r["date"], r["url"]), reverse=True)
    return rows, meta


def _merge(meta: dict, m: dict) -> None:
    _note(meta, m.get("ingested_at"), m.get("stale"))
    meta["errors"].update(m.get("errors") or {})


def doc_key(url: str) -> str:
    return f"fedsent:doc:v1:{url}"


def document(url: str) -> tuple[dict, str, bool]:
    """(document, ingested_at, stale) of one page: {url, title, speaker_raw, location, date_text, blocks}. A minutes
    press release is followed to the minutes page it links."""
    url = check_url(url)

    def fetch():
        page = decode(_get(url))
        doc = parse_document(page)
        if "/pressreleases/" in url and "minutes of the federal open market committee" in (doc.get("title") or "").lower():
            m = re.search(r'href="(/monetarypolicy/fomcminutes\d{8}\.htm)"', page)
            if m:
                doc = parse_document(decode(_get(BASE + m.group(1))))
        if not doc["blocks"]:
            raise SourceError(SOURCE, "página sem texto reconhecível (layout mudou?) / page without recognisable text (layout changed?)")
        return {**doc, "url": url}

    return cached(doc_key(url), DOC_TTL, fetch)


def test() -> str:
    items = parse_rss(_get(FEEDS["monetary"]))
    st = [r for r in rss_fomc(items) if r["kind"] == "statement"]
    last = st[0]["date"] if st else "—"
    return (f"{len(items)} itens no feed de política monetária; último comunicado do FOMC {last} / "
            f"{len(items)} monetary-policy feed items; latest FOMC statement {last}")
