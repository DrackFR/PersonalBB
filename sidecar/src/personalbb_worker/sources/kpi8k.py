"""ALTD 8-K KPIs (WP2): US earnings releases (8-K item 2.02), their press-release exhibit and the operating KPIs read
from it, for altd_truth (reported KPIs). No table of its own: altd_truth stores what this module returns.

Listing. The company's submissions JSON (edgar.submissions, cached a day) gives every 8-K whose items include 2.02
(form "8-K" only, amendments skipped, like events.us_releases) with its SEC acceptance time, turned into the New York
date, HH:MM and bmo / dmh / amc by events.ny_time. Filings older than the ~1000 rows of filings.recent come from the
filings.files pages (edgar_form4._page, cached 30 days), read only when the window starts before the oldest recent
row (Walmart's and Netflix's recent rows start in 2023).

Exhibit. The filing index page (<accession>-index.htm; a filing never changes, so it is cached for ten years under
DATA_DIR/raw) lists each document with its type: the press release is EX-99.1, else EX-99.01, else EX-99, else the
first EX-99.x whose description says release / results / earnings. It is downloaded transiently
(docviewer.fetch_transient: no viewer cache, no reading-history stamp) and cut into blocks by doctext.blocks_of
(paragraphs, headings and table rows).

Extraction (pure, tested offline on sentences and table rows copied from real releases). Values are decimal growth
rates (0.054 = 5.4 %) or counts, each with the sentence or table row it came from and the extractor id ("wing/1").
Sentences are split without breaking on decimals ("5.4%") or abbreviations ("U.S.", "vs."); "were flat" = 0.
  * WING: system-wide sales growth and domestic same store sales from the highlights ("System-wide sales of $1.4
    billion increased 6.0%", "Domestic same store sales decreased 5.4%"), the key-metrics table row as a fallback;
    restaurants system-wide at the period end ("there were 3,331 Wingstop restaurants system-wide").
  * SBUX: Global / North America / U.S. / International / China comparable store (or, from the 2026-10-29 release,
    coffeehouse) sales, searched only inside the "Q# Fiscal Year YYYY Highlights" section (Q4 releases repeat the
    full-year figures below it); "North America and U.S." sets both.
  * WMT: Walmart U.S. comp sales (ex. fuel) from the first figure of the "Comp sales (ex. fuel)" row under the
    "Walmart U.S." header (footnote digits glued to the label), else the "Without Fuel" column of the U.S.
    comparable sales results table; Walmart's comps cover 13 weeks ending on a Friday (kept in the sentence).
  * CMG: comparable restaurant sales. MCD: Global, U.S., International Operated Markets and International
    Developmental Licensed Markets comparable sales.
  * Any other company: the generic rule, the first "same store / comparable (store|restaurant|coffeehouse) sales
    (increased|decreased|grew|declined|were flat) N%" in document order.
"""

import re
from datetime import date, timedelta

from .. import config, net
from ..net import SourceError
from . import edgar

SOURCE = edgar.SOURCE  # every request goes to the SEC (net pacing "SEC EDGAR": 0.11 s)
ARCHIVES = "https://www.sec.gov/Archives/edgar/data/"
INDEX_TTL = 3650 * 86400  # a filing index never changes
MAX_PAGES = 2  # older submissions pages read per listing
EXHIBIT_TYPES = ("EX-99.1", "EX-99.01", "EX-99")

# extractor versions: bump one to have its releases read again (altd_truth keeps the id with every value)
VERSIONS = {"wing": 1, "sbux": 1, "wmt": 1, "cmg": 1, "mcd": 1, "generic": 1}
# KPI ids each ticker's extractor can yield (altd_truth.kpis_for); every other US company gets the generic "comps"
TICKER_KPIS = {
    "WING": ("sws_growth", "sss_dom", "units"),
    "SBUX": ("comps_global", "comps_na", "comps_us", "comps_intl", "comps_china"),
    "WMT": ("comps_us_exfuel",),
    "CMG": ("comps",),
    "MCD": ("comps_global", "comps_us", "comps_iom", "comps_idl"),
}
GENERIC_KPIS = ("comps",)
# newest release of these must yield these KPIs (canary)
CANARY = {"WING": (1636222, ("sws_growth", "sss_dom")), "SBUX": (829224, ("comps_global", "comps_us"))}


def kpis_for_symbol(symbol: str) -> tuple[str, ...]:
    return TICKER_KPIS.get((symbol or "").upper(), GENERIC_KPIS)


def extractor_id(symbol: str) -> str:
    name = (symbol or "").lower() if (symbol or "").upper() in TICKER_KPIS else "generic"
    return f"{name}/{VERSIONS[name]}"


# ------------------------------------------------------------------ listing (submissions JSON)

def parse_filings(cols: dict) -> list[dict]:
    """Rows of a submissions column block (filings.recent or an older page): parallel arrays -> dicts."""
    forms = cols.get("form") or []

    def col(k, i):
        v = cols.get(k) or []
        return (v[i] if i < len(v) else "") or ""

    return [{"accession": col("accessionNumber", i), "form": f, "filed": col("filingDate", i),
             "accepted": col("acceptanceDateTime", i), "items": col("items", i), "primary": col("primaryDocument", i),
             "event": col("reportDate", i)} for i, f in enumerate(forms)]


def earnings_8ks(rows: list[dict], since: str | None = None) -> list[dict]:
    """Item 2.02 8-Ks (amendments skipped), oldest first, with the New York release date, time and timing."""
    from .. import events  # lazy: route module (ny_time is its SEC acceptance-time rule)
    out, seen = [], set()
    for r in rows:
        if r.get("form") != "8-K" or "2.02" not in str(r.get("items") or "") or not r.get("accepted"):
            continue
        if r["accession"] in seen:
            continue
        seen.add(r["accession"])
        day, hm, timing = events.ny_time(r["accepted"])
        if since and day < since:
            continue
        out.append({**r, "release": day, "time": hm, "timing": timing})
    return sorted(out, key=lambda r: (r["release"], r["accession"]))


def _fixture_releases(cik: int, since: str | None) -> list[dict]:
    """Synthetic releases ~25 days after each calendar quarter end (fixtures mode, no network)."""
    out, today = [], date.today()
    for y in range(today.year - 7, today.year + 1):
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            rel = date(y, m, d) + timedelta(days=25)
            if rel > today or (since and rel.isoformat() < since):
                continue
            acc = f"0000000000-{y % 100:02d}-{m:06d}"
            out.append({"accession": acc, "form": "8-K", "filed": rel.isoformat(), "accepted": f"{rel}T20:05:00.000Z",
                        "items": "2.02,9.01", "primary": "fixture.htm", "event": rel.isoformat(),
                        "release": rel.isoformat(), "time": "16:05", "timing": "amc", "fixture": True})
    return out


def releases(cik: int, since: str | None = None) -> list[dict]:
    """Item 2.02 8-Ks of a company released on or after `since`, oldest first: [{"accession", "form", "filed",
    "accepted", "items", "primary", "event", "release" (NY date), "time", "timing"}]."""
    if config.MODE == "fixtures":
        return _fixture_releases(cik, since)
    from . import edgar_form4  # its older-submissions page reader (validated name, cached 30 days)
    sub, _ = edgar.submissions(int(cik))
    filings = sub.get("filings") or {}
    rows = parse_filings(filings.get("recent") or {})
    oldest = min((r["filed"] for r in rows if r["filed"]), default=None)
    if since and oldest and since < oldest:
        files = sorted(filings.get("files") or [], key=lambda f: f.get("filingTo") or "", reverse=True)
        for f in [f for f in files if (f.get("filingTo") or "9999") >= since][:MAX_PAGES]:
            rows += parse_filings(edgar_form4._page(f.get("name") or ""))
    return earnings_8ks(rows, since)


# ------------------------------------------------------------------ exhibit

_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.I | re.S)
_TD = re.compile(r"<td\b[^>]*>(.*?)</td\s*>", re.I | re.S)
_HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
_TAGS = re.compile(r"<[^>]+>")


def _cell(s: str) -> str:
    return " ".join(_TAGS.sub(" ", s).replace("&nbsp;", " ").split())


def parse_index(html: str) -> list[dict]:
    """Documents of an EDGAR filing index page: [{"seq", "description", "document", "type", "size", "href"}]
    (href absolute, the inline-XBRL viewer prefix removed)."""
    out = []
    for row in _TR.findall(html or ""):
        cells = _TD.findall(row)
        if len(cells) < 4:
            continue
        m = _HREF.search(cells[2])
        if not m:
            continue
        href = m.group(1).replace("/ix?doc=", "")
        if href.startswith("/"):
            href = "https://www.sec.gov" + href
        out.append({"seq": _cell(cells[0]), "description": _cell(cells[1]), "document": _cell(cells[2]).split(" ")[0],
                    "type": _cell(cells[3]).upper(), "size": _cell(cells[4]) if len(cells) > 4 else "", "href": href})
    return out


def pick_exhibit(docs: list[dict]) -> dict | None:
    """The press release among a filing's documents: EX-99.1, EX-99.01, EX-99, else an EX-99.x described as a
    release / results / earnings. Only readable documents (HTML, text, PDF)."""
    readable = [d for d in docs if re.search(r"\.(?:htm|html|txt|pdf)$", d.get("document") or "", re.I)]
    for t in EXHIBIT_TYPES:
        hit = next((d for d in readable if d["type"] == t), None)
        if hit:
            return hit
    return next((d for d in readable if d["type"].startswith("EX-99")
                 and re.search(r"release|results|earnings", d.get("description") or "", re.I)), None)


def exhibit(cik: int, accession: str) -> dict | None:
    """The press-release document of one filing ({"href", "type", "description", ...}) or None."""
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession or ""):
        raise ValueError(f"número de acesso inválido: {accession!r} / invalid accession number: {accession!r}")
    url = f"{ARCHIVES}{int(cik)}/{accession.replace('-', '')}/{accession}-index.htm"
    path, _ = net.cached_file(url, SOURCE, f"index_{accession}.htm", INDEX_TTL, headers=edgar._headers())
    return pick_exhibit(parse_index(path.read_text("utf-8", errors="replace")))


def fetch_blocks(url: str) -> list[dict]:
    """Blocks of a document downloaded now and kept nowhere (no viewer cache, no reading history)."""
    from .. import docviewer, doctext  # lazy: viewer host allow-list and the HTML/PDF block reader
    stamp, data = docviewer.fetch_transient(url)
    _, blocks, _ = doctext.blocks_of(data, stamp["kind"])
    return blocks


# ------------------------------------------------------------------ text helpers (pure)

_ABBR = re.compile(r"(?:\b(?:vs|Inc|Corp|Co|Ltd|No|Nos|approx|Mr|Ms|Mrs|Dr|St|Jr|Sr|etc|ex|incl|Jan|Feb|Mar|Apr|Jun|Jul|"
                   r"Aug|Sep|Sept|Oct|Nov|Dec)|(?:\b[A-Za-z]\.)+[A-Za-z])\.$")
_END = re.compile(r"[.!?][\"”’)\]]*(?=\s+[\"“(\[]?[A-Z0-9$•▪◦])")
_DOWN = ("decreas", "declin", "fell", "down", "drop", "lower")


def sentences(text: str) -> list[str]:
    """Sentences of a paragraph, split at . ! ? followed by a capital, never inside "5.4%", "$1.4", "U.S." or "vs."."""
    out, start = [], 0
    for m in _END.finditer(text or ""):
        piece = text[start:m.end()]
        if _ABBR.search(piece.rstrip("\"”’)]")):
            continue
        if piece.strip():
            out.append(piece.strip())
        start = m.end()
    tail = (text or "")[start:].strip()
    if tail:
        out.append(tail)
    return out


def clause(sentence: str, start: int) -> str:
    """The ';'-separated part of a sentence that contains position `start`."""
    lo = sentence.rfind(";", 0, start) + 1
    hi = sentence.find(";", start)
    return sentence[lo:hi if hi >= 0 else len(sentence)].strip(" ;")


def signed(verb: str | None, num: str | None) -> float | None:
    """Decimal growth from a verb and a percentage: "decreased", "5.4" -> -0.054; "were flat" -> 0.0."""
    v = (verb or "").lower()
    if "flat" in v:
        return 0.0
    if num is None or num == "":
        return None
    x = float(num) / 100.0
    return -x if any(w in v for w in _DOWN) else x


_PCT_CELL = re.compile(r"\(?\s*([-+−–]?)\s*(\d+(?:\.\d+)?)\s*\)?\s*%\s*\)?\d{0,2}")
_PCT_LOOSE = re.compile(r"\(?\s*([-+−–]?)\s*(\d+(?:\.\d+)?)\s*\)?\s*%?\s*\)?")


def pct_cell(cell: str, loose: bool = False) -> float | None:
    """A table cell as a decimal: "(5.4) %" -> -0.054, "2.9%" -> 0.029, "-0.3%" -> -0.003, "3.4%2" (footnote) ->
    0.034, "(1.2%)" -> -0.012; anything else (NP, bps, $) -> None. loose=True also reads a bare number as a
    percentage ("1.4" in a column whose first row carries the % sign)."""
    s = (cell or "").strip()
    m = (_PCT_LOOSE if loose else _PCT_CELL).fullmatch(s)
    if not m:
        return None
    x = float(m.group(2)) / 100.0
    return -x if (m.group(1) in ("-", "−", "–") or s.startswith("(")) else x


def count_cell(cell: str) -> float | None:
    s = (cell or "").strip()
    return float(s.replace(",", "")) if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", s) else None


def _prose(blocks: list[dict]):
    """(block index, sentence) of every paragraph, in document order."""
    for i, b in enumerate(blocks):
        if "rows" in b:
            continue
        for s in sentences(b.get("text") or ""):
            yield i, s


def _tables(blocks: list[dict]):
    for i, b in enumerate(blocks):
        if "rows" in b:
            yield i, b["rows"]


_BULLETS = " \t•▪◦·‣∙●○■□-–—*§�"


def clean(text: str) -> str:
    """A sentence without its list bullet ("•Comparable restaurant sales increased 2.1%" -> "Comparable ...")."""
    return " ".join((text or "").lstrip(_BULLETS).split())


def _row(kpi, value, sentence, ext, how="prose", unit="pct") -> dict:
    return {"kpi": kpi, "value": value, "unit": unit, "sentence": clean(sentence)[:600], "extractor": ext, "how": how}


_VERB_ALT = (r"increased|decreased|declined|grew|rose|fell|improved|were flat|was flat|were up|were down|was up|"
             r"was down|growth of|increase of|decline of|decrease of")
_VERB = "(" + _VERB_ALT + ")"
_NUM = r"(?:\s+(?:by\s+)?(?:approximately\s+)?(\d+(?:\.\d+)?)\s?%)?"


def _first_prose(blocks, rx: re.Pattern, kpi: str, ext: str) -> dict | None:
    for _, s in _prose(blocks):
        m = rx.search(s)
        if m:
            v = signed(m.group(1), m.group(2))
            if v is not None:
                return _row(kpi, v, clause(s, m.start()), ext)
    return None


# ------------------------------------------------------------------ per-ticker extractors (pure)

_WING_SWS = re.compile(r"system[- ]wide sales(?: of \$\s?[\d.,]+\s?(?:million|billion))?\s+"
                       r"(increased|decreased|grew|declined|rose|fell)(?:\s+by)?\s+(\d+(?:\.\d+)?)\s?%", re.I)
_WING_SSS = re.compile(r"domestic same[- ]store sales\s+(increased|decreased|grew|declined|rose|fell|were flat|was flat)"
                       + _NUM, re.I)
_WING_UNITS = re.compile(r"there were ([\d,]+) (?:[A-Z][\w’']* )?restaurants system-wide", re.I)


def wing(blocks: list[dict]) -> list[dict]:
    ext, out = extractor_id("WING"), []
    sws = _first_prose(blocks, _WING_SWS, "sws_growth", ext)
    if sws:
        out.append(sws)
    sss = _first_prose(blocks, _WING_SSS, "sss_dom", ext)
    if sss is None:  # the key-metrics table: "Domestic same store sales growth | (5.4) % | (5.6) %"
        for _, rows in _tables(blocks):
            r = next((r for r in rows if re.match(r"domestic same store sales growth", r[0], re.I)), None)
            v = next((x for x in (pct_cell(c) for c in (r or [])[1:]) if x is not None), None)
            if v is not None:
                sss = _row("sss_dom", v, " | ".join(r), ext, "table")
                break
    if sss:
        out.append(sss)
    units = None
    for _, s in _prose(blocks):
        m = _WING_UNITS.search(s)
        if m:
            units = _row("units", float(m.group(1).replace(",", "")), s, ext, unit="count")
            break
    if units is None:  # "Number of system-wide restaurants open at end of period | 3,331 | 2,932"
        for _, rows in _tables(blocks):
            r = next((r for r in rows if re.match(r"number of system-wide restaurants", r[0], re.I)), None)
            v = next((x for x in (count_cell(c) for c in (r or [])[1:]) if x is not None), None)
            if v is not None:
                units = _row("units", v, " | ".join(r), ext, "table", unit="count")
                break
    if units:
        out.append(units)
    return out


_SBUX_HEAD = re.compile(r"^Q([1-4]) Fiscal (?:Year )?(\d{4}) Highlights\b", re.I)
_SBUX_COMP = re.compile(r"(Global|North America and U\.S\.|North America|U\.S\.|International|China) "
                        r"comparable (?:store|coffeehouse) sales\s+" + _VERB + _NUM, re.I)
_SBUX_KPI = {"Global": ("comps_global",), "North America and U.S.": ("comps_na", "comps_us"),
             "North America": ("comps_na",), "U.S.": ("comps_us",), "International": ("comps_intl",),
             "China": ("comps_china",)}


def sbux_section(blocks: list[dict]) -> list[dict]:
    """The blocks of the quarter's highlights ("Q4 Fiscal Year 2026 Highlights" up to the next heading); without that
    heading, the first 30 paragraphs before any full-year heading."""
    start = next((i for i, b in enumerate(blocks) if "rows" not in b and _SBUX_HEAD.match(b.get("text") or "")), None)
    if start is None:
        out = []
        for b in blocks:
            if re.search(r"full (?:fiscal )?year", b.get("text") or "", re.I) and len(b.get("text") or "") < 80:
                break
            out.append(b)
        return [b for b in out if "rows" not in b][:30]
    out = []
    for b in blocks[start + 1:]:
        t = b.get("text") or ""
        if b.get("h") or _SBUX_HEAD.match(t) or re.match(r"full (?:fiscal )?year", t, re.I):
            break
        out.append(b)
    return out


def sbux(blocks: list[dict]) -> list[dict]:
    ext, out, seen = extractor_id("SBUX"), [], set()
    canon = {k.lower(): k for k in _SBUX_KPI}
    for _, s in _prose(sbux_section(blocks)):
        for m in _SBUX_COMP.finditer(s):
            v = signed(m.group(2), m.group(3))
            if v is None:
                continue
            for k in _SBUX_KPI[canon[m.group(1).lower()]]:
                if k not in seen:
                    seen.add(k)
                    out.append(_row(k, v, clause(s, m.start()), ext))
    return out


_DATE_MDY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def wmt(blocks: list[dict]) -> list[dict]:
    """Walmart U.S. comp sales ex. fuel (13 weeks, 14 in a 53-week quarter, ending on a Friday: not the fiscal
    quarter's last day; the comp period is kept in the sentence)."""
    ext = extractor_id("WMT")
    primary, check, comp_end, weeks = None, None, None, None
    for _, rows in _tables(blocks):
        section = None
        for r in rows:
            if weeks is None:
                w = next((re.match(r"(\d{2}) Weeks Ended", c) for c in r if re.match(r"\d{2} Weeks Ended", c)), None)
                weeks = int(w.group(1)) if w else None
            first = re.sub(r"\d+$", "", r[0]).strip()  # footnote digits glued to labels: "Comp sales (ex. fuel)2"
            if re.fullmatch(r"Walmart U\.S\.|Walmart International|Sam['’]s Club U\.S\.", first):
                nums = [x for x in (pct_cell(c) for c in r[1:]) if x is not None]
                if first == "Walmart U.S." and len(nums) >= 6 and check is None:
                    check = (nums[2], " | ".join(r))  # with fuel ×2, without fuel ×2, fuel impact ×2
                section = first
                continue
            if comp_end is None and sum(1 for c in r if _DATE_MDY.match(c)) >= 2:
                m = _DATE_MDY.match(next(c for c in r if _DATE_MDY.match(c)))
                comp_end = date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
            if primary is None and section == "Walmart U.S." and re.fullmatch(r"Comp sales \(ex\. fuel\)", first, re.I):
                v = next((x for x in (pct_cell(c) for c in r[1:]) if x is not None), None)
                if v is not None:
                    primary = (v, "Walmart U.S. | " + " | ".join(r))
    got = primary or check
    if not got:
        return []
    tail = f" [{weeks or 13} weeks ended {comp_end}]" if comp_end else ""
    return [_row("comps_us_exfuel", got[0], got[1] + tail, ext, "table")]


_CMG = re.compile(r"comparable restaurant sales\s+" + _VERB + _NUM, re.I)


def cmg(blocks: list[dict]) -> list[dict]:
    hit = _first_prose(blocks, _CMG, "comps", extractor_id("CMG"))
    return [hit] if hit else []


_IOM = r"International Operated Markets"
_IDL = r"International Developmental Licensed Markets(?: (?:&|and) Corporate)?"
# table row label -> KPI ("COMPARABLE SALES" table: U.S. | (0.2)% | 2.4%, ..., Total Company | 1.5% | 3.6%)
_MCD_ROWS = (("comps_us", re.compile(r"U\.S\.?")), ("comps_iom", re.compile(_IOM + r".*")),
             ("comps_idl", re.compile(_IDL + r".*")), ("comps_global", re.compile(r"Total(?: Company)?|Global")))
_MCD_PROSE = {
    "comps_global": re.compile(r"global comparable sales\s+" + _VERB + _NUM, re.I),
    "comps_us": re.compile(r"U\.S\.(?: segment)? comparable sales\s+" + _VERB + _NUM, re.I),
    "comps_iom": re.compile(_IOM + r"(?: segment)?(?:'s|’s)? comparable sales\s+" + _VERB + _NUM, re.I),
    "comps_idl": re.compile(_IDL + r"(?: segment)?(?:'s|’s)? comparable sales\s+" + _VERB + _NUM, re.I),
}
# sub-bullets under "Global comparable sales increased 1.5%:" -> "U.S. decreased 0.2%"
_MCD_SUB = {"comps_us": re.compile(r"^U\.S\.:?\s+" + _VERB + _NUM, re.I),
            "comps_iom": re.compile(r"^" + _IOM + r":?\s+" + _VERB + _NUM, re.I),
            "comps_idl": re.compile(r"^" + _IDL + r":?\s+" + _VERB + _NUM, re.I)}


def _tables_after(blocks: list[dict], heading: re.Pattern, within: int = 4):
    """The first table within `within` blocks after each paragraph matching `heading`."""
    for i, b in enumerate(blocks):
        if "rows" not in b and heading.match(clean(b.get("text") or "")):
            for j in range(i + 1, min(len(blocks), i + 1 + within)):
                if "rows" in blocks[j]:
                    yield blocks[j]["rows"]
                    break


def mcd(blocks: list[dict]) -> list[dict]:
    """Global / U.S. / IOM / IDL comparable sales: the "COMPARABLE SALES" table (first column = the quarter; cells
    after the first row may lack the % sign), else the highlight bullets."""
    ext, got = extractor_id("MCD"), {}
    for rows in _tables_after(blocks, re.compile(r"comparable sales$", re.I)):
        for r in rows:
            label = re.sub(r"\d+$", "", clean(r[0])).strip()
            kpi = next((k for k, rx in _MCD_ROWS if rx.fullmatch(label)), None)
            v = next((x for x in (pct_cell(c, loose=True) for c in r[1:]) if x is not None), None) if kpi else None
            if kpi and v is not None and kpi not in got:
                got[kpi] = _row(kpi, v, "COMPARABLE SALES | " + " | ".join(r), ext, "table")
        if got:
            break
    for kpi, rx in _MCD_PROSE.items():
        if kpi not in got:
            hit = _first_prose(blocks, rx, kpi, ext)
            if hit:
                got[kpi] = hit
    if "comps_global" in got and got["comps_global"]["how"] == "prose":
        i = next((i for i, s in _prose(blocks) if _MCD_PROSE["comps_global"].search(s)), None)
        for b in blocks[(i or 0) + 1:(i or 0) + 6] if i is not None else []:
            t = clean(b.get("text") or "")
            for kpi, rx in _MCD_SUB.items():
                m = rx.match(t)
                if m and kpi not in got and signed(m.group(1), m.group(2)) is not None:
                    got[kpi] = _row(kpi, signed(m.group(1), m.group(2)), t, ext)
    return [got[k] for k in ("comps_global", "comps_us", "comps_iom", "comps_idl") if k in got]


_GENERIC = re.compile(r"(?:same[- ]store|comparable(?: store| restaurant| coffeehouse)?)(?: sales| sales growth)\s+"
                      + _VERB + _NUM, re.I)


def generic(blocks: list[dict]) -> list[dict]:
    hit = _first_prose(blocks, _GENERIC, "comps", extractor_id(""))
    return [hit] if hit else []


EXTRACTORS = {"WING": wing, "SBUX": sbux, "WMT": wmt, "CMG": cmg, "MCD": mcd}


def extract(symbol: str, blocks: list[dict]) -> list[dict]:
    """KPI rows of one release: [{"kpi", "value", "unit", "sentence", "extractor", "how"}] (first value per KPI)."""
    fn = EXTRACTORS.get((symbol or "").upper(), generic)
    out, seen = [], set()
    for r in fn(blocks):
        if r["kpi"] not in seen and r["value"] is not None:
            seen.add(r["kpi"])
            out.append(r)
    return out


def parse(symbol: str, blocks: list[dict]) -> list[dict]:
    """The pure parser of the source contract (docs/altd.md section 0): the KPI rows of one release's text blocks."""
    return extract(symbol, blocks)


# ------------------------------------------------------------------ one release

def release_kpis(symbol: str, cik: int, accession: str) -> dict:
    """{"accession", "doc_url", "extractor", "rows", "note", "fixture"} for one item 2.02 8-K (two SEC requests: the
    index page, cached; the exhibit, transient). A filing without a readable EX-99 gives rows [] and a note."""
    ext = extractor_id(symbol)
    if config.MODE == "fixtures":
        return {"accession": accession, "doc_url": None, "extractor": ext, "rows": [], "fixture": True,
                "note": "modo fixtures: nenhum documento lido / fixtures mode: no document read"}
    doc = exhibit(cik, accession)
    if not doc:
        return {"accession": accession, "doc_url": None, "extractor": ext, "rows": [], "fixture": False,
                "note": "sem EX-99 legível no 8-K / no readable EX-99 in the 8-K"}
    rows = extract(symbol, fetch_blocks(doc["href"]))
    return {"accession": accession, "doc_url": doc["href"], "extractor": ext, "rows": rows, "fixture": False,
            "note": None if rows else "nenhum KPI reconhecido no comunicado / no KPI recognised in the release"}


def validate_newest(symbol: str, got: dict) -> str:
    """Canary check (pure): the newest release of `symbol` yields every KPI of CANARY[symbol]."""
    want = CANARY[symbol][1]
    have = {r["kpi"]: r["value"] for r in got.get("rows") or []}
    missing = [k for k in want if have.get(k) is None]
    if missing:
        raise AssertionError(f"{symbol}: KPIs ausentes no último comunicado / missing in the newest release: {missing}")
    return f"{symbol} {got.get('accession')}: " + ", ".join(f"{k} {have[k]:+.1%}" for k in want)


def newest(symbol: str) -> dict:
    """KPIs of the newest item 2.02 release of a CANARY ticker (live: submissions, index page, exhibit)."""
    cik = CANARY[symbol][0]
    rel = releases(cik, (date.today() - timedelta(days=200)).isoformat())
    if not rel:
        raise SourceError(SOURCE, f"{symbol}: nenhum 8-K item 2.02 em 200 dias / no item 2.02 8-K in 200 days")
    return release_kpis(symbol, cik, rel[-1]["accession"])


def test() -> str:
    """One small live check (WING's newest release) for SOURCES / the canary."""
    return validate_newest("WING", newest("WING"))
