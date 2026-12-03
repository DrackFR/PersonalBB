"""REGS feeds of Asia-Pacific regulators and the global standard setters (MAS, HKMA, SFC, ASIC, APRA, RBA, JFSA, RBI,
RBNZ; BCBS, CPMI, FSB, IOSCO, IFRS, IMF), with their parsers (pure; names prefixed "ap_").

Sources and their quirks (live-checked through the worker's own download on 2026-12-03):

- MAS (Singapore). No RSS: the site's own Solr search endpoint `www.mas.gov.sg/api/v1/search` (the one its search page
  calls) answers JSON with `fq` filters and `sort=mas_date_tdt desc`. Three feeds: News (media releases, enforcement
  releases, speeches), Consultations (machine-readable `masconsultation_closingdate_tdt`, `mas_consultationstatus_s`
  Open/Responded, the paper number) and the Regulation section (notices, circulars, guidelines, directions…, "Pages"
  excluded). MAS stores dates as midnight Singapore time in UTC (16:00Z the day before), so calendar dates are read in
  SGT. MAS terms reserve all rights: title, link and the search lead only (text "none").
  NOT REGISTERED YET (`MAS_FEEDS`, outside `FEEDS`): the source survey read JSON from this endpoint on 2026-12-03, but
  from ~06:10 UTC the same day every request from the build machine (API and home page, urllib and curl) got Akamai's
  200 "Maintenance" page with a reference ID, i.e. a WAF block, so no live answer was recorded. `ap_mas` is written
  from the survey's field names, tested on a hand-made sample, and raises SourceError on that page. Move `MAS_FEEDS`
  into `FEEDS` once a sandboxed `regulatory_feeds.fetch` of them returns rows.
- HKMA (Hong Kong). RSS per document class: circulars, consultations, Supervisory Policy Manual and statutory
  guidelines link to the Banking Regulatory Document Repository (brdr.hkma.gov.hk), whose PDF endpoint
  `/eng/doc-ldg/docId/getPdf/<id>/<id>.pdf` becomes `doc_url`; consultation titles carry their enclosures
  ("… Enclosure : …", moved to `extra.enclosures`); the SPM feed is the whole manual index by update date (old modules
  fall out through max_age). Press releases are mostly tenders and statistics: a deny list keeps the policy ones. Empty
  descriptions everywhere. HKMA terms: non-commercial reproduction (text "brief").
- SFC (Hong Kong). RSS of circulars, consultations & conclusions and press releases (5–10 items: polled hourly). The
  guid is the SFC reference (26EC81, 26PR187); item links open a script-only page, so `extra.text_api` holds the
  e-distribution JSON endpoint (`apps.sfc.hk/edistributionWeb/api/<circular|news>/content?refNo=…&lang=EN`, fields
  refNo, releasedDate, title, html) for a document-text fetcher. Its consultation search API (POST) answered 500 to every
  body tried, so the comment deadline of an SFC paper is not read. © SFC, all rights reserved (text "none").
- ASIC (Australia). No RSS (404 since the site rebuild): the newsroom reads static JSON files on download.asic.gov.au.
  `newsroom-mr-latest.json` = the 20 latest media releases (document number in the title, `metaFunction` enforcement /
  regulation, `metaSubject` topics); `all-resources.json` = every consultation paper, regulatory guide, report,
  information sheet, form and legislative instrument (1.8 MB, 230 KB gzipped). `publishedDate` is labelled Z but is
  Sydney local time, except when it equals `updateDate` (then it is a real UTC publish stamp); for a consultation
  paper `publishedDate` is the comment deadline (CP 392: released 15 October, "Comments due 27 November 2026",
  publishedDate 2026-11-27T17:00), so the item is dated by its page creation (`createDate`, true UTC, a few days before
  release at most). Instruments link to legislation.gov.au (ref = the FRL id). Forms are skipped. A few `url` values
  are cut at ~100 characters by ASIC and 404. Media releases, guides, reports, CPs and instruments are CC BY 4.0
  (ASIC copyright page, "10 classes of documents"): text "show".
- APRA (Australia). Its only RSS is a front-page feed of statistics; the news-and-publications list (Drupal view,
  filtered to media releases, letters and information papers, newest first, 10 per page) is read from its HTML:
  `views-row` blocks with the title link, the summary and the "Published d Month yyyy" pill (statistics releases are
  denied). The consultations list has no dates (not read). CC BY 4.0 (apra.gov.au/copyright): text "show".
- RBA (Australia). Media releases RSS (RSS-CB RDF, only the latest item: polled hourly; Akamai blocks curl, urllib
  passes). CC BY 4.0 (rba.gov.au/copyright): text "show". RBA bulletins are BI's (`rba_bulletin`).
- JFSA (Japan). English "What's new" RSS (10 items, ~2 weeks): titles start with a category ("Publication,",
  "Press Conferences,", "International,", "Securities,", "Others,") that `ap_jfsa` moves to `cats` / the type.
  Public Data License 1.0 (compatible with CC BY 4.0, fsa.go.jp/en/rules): text "show".
- RBI (India). Notifications RSS (directions, amendment directions, A.P. (DIR) circulars; 10 items): the description
  is the full notification (reference RBI/…/2026-27/NNN, circular number, "come into effect from <date>" →
  `effective_on`). pubDate has no zone (IST): read as +05:30, or fresh items would look 5½ hours in the future and be
  dropped. RBI press releases are BI's mirror `rbi` (not polled here; its BI deny list drops penalties and money-market
  notices). RBI copyright: accurate reproduction with acknowledgement (licence COPY, text "brief").
- RBNZ (New Zealand). News RSS (200 items back to 2024; the item pages and the copyright page answer 403 to the
  worker): title, link and lead only.
- BCBS / CPMI (BIS). The 2026 bis.org redesign removed the committee RSS feeds (bcbs_publs.rss, cpmi_publs.rss… 404);
  the committee publication lists are server-rendered cards (`card-wrapper`: header badges = series, `card-date`
  "30 Nov 2026", `card-heading`, `card-description`, topic badges). BCBS is filtered to Consultative, Standards,
  Guidelines and Sound practices; the comment deadline is free text in the description ("issued for comment by
  14 January 2027"). BIS press releases and FSI publications are BI's mirrors `bis_press`, `bis_fsi`. BIS terms:
  non-commercial redistribution, extracts with citation (COPY, "brief").
- FSB. WordPress RSS of all content (10 items; `content:encoded` holds only the first ~500 characters); press
  release numbers ("Ref: 18/2026") and any stated comment deadline are read from it. Section feeds return the static
  page and the REST API 403s. FSB terms: non-commercial reproduction with citation ("brief").
- IOSCO. Media releases RSS: title, link to the release PDF and date only (no lead). The public reports list
  (FR/CR numbers) answers 403 to the worker. Non-commercial reproduction with citation ("brief").
- IFRS Foundation (IASB, ISSB). The news page's AEM model.json (`resultList[]`: title = item type, description =
  headline, date "30 November 2026", uri under /content/ifrs/home): meetings, webcasts, podcasts, IASB/ISSB "Update"
  digests and other non-rulemaking types are dropped. "Open for comment" is an HTML tile list with "Comments due by
  <date>" (no publication date). © IFRS Foundation ("brief" for news; titles and deadlines only for the tiles).
- IMF. www.imf.org answers 403 (Akamai) to every automated client: press releases come as titles through Google News
  (news.google.com RSS search `site:imf.org/en/news/articles`), like BI's IMF blog feed (VIA_G, titles only).

Not listed: FATF, OECD, FMA (NZ) (Cloudflare challenge for urllib), SEBI (TLS handshake times out from the worker),
CSRC and OJK (TCP connection fails), IAIS (feeds disabled, REST API 401; only a sitemap), IOSCO public reports (403),
APRA consultations (no dates), BNM / SC Malaysia / NFRA / FSC Korea / Thai SEC (HTML or embedded-JSON lists, low value
per byte so far; candidates for a later round), e-Gov public comment for JFSA drafts (Japanese, 1-day window).
"""

import html
import json
import re
from datetime import date, datetime, timedelta, timezone

from ..net import SourceError
from . import regulatory_feeds as R
from . import research_feeds as rf

# ------------------------------------------------------------------ helpers (pure)

_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE = rf"(\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\.?,?\s+\d{{4}}|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})"
_DEADLINE_RX = [re.compile(p, re.I) for p in (
    rf"\bcomments?\s+(?:are\s+)?due\s+(?:by|on)?\s*{_DATE}",
    rf"\b(?:issued|published|released)\s+for\s+(?:public\s+)?(?:comment|consultation)\b[^.;]{{0,40}}?\b(?:by|until|before)\s+{_DATE}",
    rf"\b(?:comments?|responses?|feedback|views|submissions?|input)\b[^.;]{{0,120}}?\b(?:by|until|before|no later than|on or before|due)\s+"
    rf"(?:(?:close of business|COB|midnight|noon|\d{{1,2}}(?::\d{{2}})?\s*[ap]\.?m\.?)\s+(?:[A-Z]{{3,4}}\s+)?(?:on\s+)?)?(?:\w+day,?\s+)?{_DATE}",
    rf"\b(?:consultation|comment period|submissions?)\s+(?:closes|will close|close|ends|runs until|is open until)\s+(?:on\s+)?(?:\w+day,?\s+)?{_DATE}",
    rf"\bclosing date\b[^.;]{{0,20}}?{_DATE}",
)]
_EFFECTIVE_RX = [re.compile(p, re.I) for p in (
    rf"\b(?:come|comes|coming|came)\s+into\s+(?:force|effect)\s+(?:from|on|with effect from|w\.?e\.?f\.?)\s+{_DATE}",
    rf"\b(?:with effect from|w\.e\.f\.?|effective from|effective on|takes? effect (?:on|from)|become effective on)\s+{_DATE}",
)]


def _when(raw: str) -> str | None:
    d = R.day(re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", re.sub(r"\s+", " ", raw or "")).replace(" ,", ","))
    if d and 2000 <= int(d[:4]) <= 2100:
        return d
    return None


def deadline_in(text: str | None) -> str | None:
    """A comment deadline stated in free text ("issued for comment by 14 January 2027", "Comments due by …",
    "responses … by 5pm on 30 June 2026"), as YYYY-MM-DD; None when no explicit date is given."""
    if not text:
        return None
    for rx in _DEADLINE_RX:
        m = rx.search(text)
        if m and _when(m.group(1)):
            return _when(m.group(1))
    return None


def effective_in(text: str | None) -> str | None:
    """An entry-into-force date stated in free text ("shall come into effect from July 1, 2027", "(w.e.f 30 November
    2026)"); None for "immediate effect" or no explicit date."""
    if not text:
        return None
    for rx in _EFFECTIVE_RX:
        m = rx.search(text)
        if m and _when(m.group(1)):
            return _when(m.group(1))
    return None


_CONSULT = re.compile(r"\b(consults?|consulting|consultation|consultative|seeks? (?:views|feedback|comments?|input)|invites? (?:public )?comments?|"
                      r"exposure draft|request for (?:information|comment)|discussion paper|draft for comments?|call for (?:evidence|input))\b", re.I)
_CONCLUDED = re.compile(r"\b(conclud\w*|conclusions?|response to (?:feedback|consultation|submissions)|feedback statement|finali[sz]\w*|"
                        r"(?:to )?proceeds? (?:with|to)|to proceed)\b", re.I)


def consult_type(title: str, conclusions: bool = False) -> str | None:
    """"consultation" for a paper out for comment, "final" for its conclusions, None otherwise. `conclusions`: the
    feed lists only consultations and their outcomes ("SFC to proceed with …" is then a conclusion)."""
    if _CONCLUDED.search(title) and (conclusions or re.search(r"consult", title, re.I)):
        return "final"
    if _CONSULT.search(title):
        return "consultation"
    return None


def _xml(feed: dict, text: str) -> str:
    head = text[:3000].lower()
    if "<html" in head and not re.search(r"<(rss|feed|rdf:rdf|channel)\b", head):
        raise SourceError(R.SOURCE, f"{feed['id']}: a resposta é HTML, não um feed / the response is HTML, not a feed")
    return text


def _items(text: str) -> list[str]:
    return [it.split("</item>")[0] for it in re.split(r"<item[\s>]", re.sub(r"<(/?)rss:(item|title|link|description)\b", r"<\1\2", text))[1:]]


def _raw(it: str, name: str) -> str:
    """Raw content of a tag, CDATA unwrapped (HTML kept)."""
    raw = rf._tag(it, name) or ""
    return re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", raw)


def _plain(raw: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(raw or "")))).strip()


def _shape(feed: dict, what: str) -> SourceError:
    return SourceError(R.SOURCE, f"{feed['id']}: formato inesperado ({what}) / unexpected format ({what})")


# ------------------------------------------------------------------ generic RSS with deadlines (FSB, RBA, RBNZ, IOSCO)

_RSS_REF = {"fsb_all": re.compile(r"\bRef:\s*(\d{1,3}/\d{4})"), "rba_mr": re.compile(r"Media release number\s+(\d{4}-\d{1,3})\s*:?\s*", re.I)}


def parse_rss(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """RSS / RDF items plus the comment deadline and entry-into-force date when the lead (or the excerpt in
    content:encoded) states one; FSB press numbers and RBA release numbers as `ref`."""
    rows = []
    for it in _items(_xml(feed, text)):
        title, link = rf.text_of(it, "title"), rf.text_of(it, "link") or rf.text_of(it, "guid")
        lead = rf.text_of(it, "description")
        body = _plain(_raw(it, "content:encoded"))
        ref = None
        rx = _RSS_REF.get(feed["id"])
        if rx:
            m = rx.search(f"{lead} {body}")
            if m:
                ref = m[1]
                if feed["id"] == "rba_mr":
                    lead = rx.sub("", lead, count=1)
        both = f"{lead} {body}"
        cats = [_plain(c) for c in re.findall(r"<category[^>]*>([\s\S]*?)</category>", it)]
        r = R.row(feed, title, link, lead, rf.text_of(it, "pubDate", "dc:date", "date", "a10:updated"), now=now,
                  cats=[c for c in cats if c][:8], ref=ref, comment_close=deadline_in(both), effective_on=effective_in(both))
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ MAS (Solr site search JSON)

_MAS_TYPES = (("enforcement", "enforcement"), ("consultation", "consultation"), ("speech", "speech"), ("notice", "final"),
              ("regulation", "final"), ("subsidiary legislation", "final"), ("direction", "final"), ("act", "legislation"),
              ("circular", "guidance"), ("guideline", "guidance"), ("guidance", "guidance"), ("practice note", "guidance"),
              ("faq", "guidance"), ("code", "guidance"), ("exemption", "decision"), ("parliamentary", "notice"),
              ("letter", "notice"), ("media release", None), ("monetary policy", None))


def _first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _sgt_day(raw) -> str | None:
    """A Solr date of MAS (midnight Singapore time stored as 16:00Z of the day before) as the SGT calendar date."""
    dt = rf.parse_date(str(raw or ""))
    if not dt or dt.year < 1990:
        return None
    return (dt + timedelta(hours=8)).date().isoformat()


def _sgt_midnight(raw) -> str:
    """A MAS Solr date that is midnight in Singapore (16:00Z the day before) as the bare SGT day; anything else as is."""
    raw = str(raw or "")
    dt = rf.parse_date(raw)
    sgt = dt + timedelta(hours=8) if dt else None
    return sgt.date().isoformat() if sgt and (sgt.hour, sgt.minute, sgt.second) == (0, 0, 0) and sgt.year >= 1990 else raw


def parse_mas(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """MAS `api/v1/search` (Solr, json.nl=map): response.docs[] with document_title_string_s, page_url_s,
    document_shortsummary_t, mas_date_tdt, mas_contenttype_s, mas_sector_sm, mas_focus_areas_sm and, for
    consultations, masconsultation_closingdate_tdt / mas_consultationstatus_s / masconsultation_consultationnumber_t /
    masconsultation_responsedate_tdt."""
    j = R.json_of(text, feed)
    docs = (j.get("response") or {}).get("docs") if isinstance(j, dict) else None
    if not isinstance(docs, list):
        raise _shape(feed, "response.docs")
    rows = []
    for d in docs:
        if not isinstance(d, dict):
            continue
        title = _plain(str(_first(d.get("document_title_string_s")) or _first(d.get("title")) or ""))
        url = str(_first(d.get("page_url_s")) or _first(d.get("url")) or "")
        ctype = str(_first(d.get("mas_contenttype_s")) or "")
        if ctype.lower() == "pages":
            continue
        typ = None
        for word, t in _MAS_TYPES:
            if re.search(rf"\b{word}", ctype, re.I):  # "Practice Notes" is not an "act"
                typ = t
                break
        status = str(_first(d.get("mas_consultationstatus_s")) or "") or None
        close = _sgt_day(_first(d.get("masconsultation_closingdate_tdt")))
        if close or status:
            typ = "consultation"
        num = _first(d.get("masconsultation_consultationnumber_t"))
        ref = str(num).strip() if num else None
        if not ref:
            m = re.search(r"\[([A-Z][A-Z0-9]{0,6}(?:-[A-Z0-9]{1,6}){1,3})\]|\bNotice\s+(?:No\.?\s*)?([A-Z0-9]{2,6}(?:[ -][A-Z0-9]{1,6}){0,2})\b", title)
            ref = (m[1] or m[2]) if m else None
        summary = _plain(str(_first(d.get("document_shortsummary_t")) or _first(d.get("mas_description_t")) or ""))
        sectors = [str(s) for s in (d.get("mas_sector_sm") or []) if s] if isinstance(d.get("mas_sector_sm"), list) else []
        focus = [str(s) for s in (d.get("mas_focus_areas_sm") or []) if s] if isinstance(d.get("mas_focus_areas_sm"), list) else []
        r = R.row(feed, title, url, summary, _sgt_midnight(_first(d.get("mas_date_tdt"))), now=now, cats=[ctype, *sectors][:8],
                  type=typ, ref=ref, comment_close=close, effective_on=effective_in(title),
                  extra={"content_type": ctype, "status": status, "response_date": _sgt_day(_first(d.get("masconsultation_responsedate_tdt"))),
                         "topics": [*focus, *sectors]})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ HKMA (RSS → BRDR)

_HKMA_DOC = re.compile(r"brdr\.hkma\.gov\.hk/eng/doc-ldg/current/((\d{8}-\d+)-[A-Z]{2})")
_HKMA_PREFIX = {"hkma_spm": "Supervisory Policy Manual: "}


def parse_hkma(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """HKMA RSS (empty descriptions; +0800 dates). BRDR links give `ref` (the BRDR document id) and the PDF `doc_url`;
    "… Enclosure : …" parts of a title go to extra.enclosures."""
    rows = []
    for it in _items(_xml(feed, text)):
        title, link = rf.text_of(it, "title"), rf.text_of(it, "link")
        parts = [p.strip() for p in re.split(r"\s+Enclosures?\s*\d*\s*:\s*", title) if p.strip()]
        title = _HKMA_PREFIX.get(feed["id"], "") + (parts[0] if parts else title)
        m = _HKMA_DOC.search(link)
        doc_url = f"https://brdr.hkma.gov.hk/eng/doc-ldg/docId/getPdf/{m[1]}/{m[1]}.pdf" if m else None
        typ = consult_type(title) if feed["id"] != "hkma_press" else None
        r = R.row(feed, title, link, rf.text_of(it, "description"), rf.text_of(it, "pubDate") or rf.text_of(it, "sortDate"), now=now,
                  type=typ, ref=f"BRDR {m[2]}" if m else None, doc_url=doc_url, effective_on=effective_in(title),
                  extra={"enclosures": parts[1:]})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ SFC (RSS; e-distribution JSON for the text)

_SFC_API = {"circular": "https://apps.sfc.hk/edistributionWeb/api/circular/content?refNo={ref}&lang=EN",
            "news": "https://apps.sfc.hk/edistributionWeb/api/news/content?refNo={ref}&lang=EN"}


def parse_sfc(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """SFC RSS: the guid is the SFC reference (26EC81 circular, 26PR187 press release); multi-line titles become
    "first line — rest"; extra.text_api = the e-distribution JSON of the full text."""
    rows = []
    for it in _items(_xml(feed, text)):
        raw_title = html.unescape(re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", rf._tag(it, "title") or ""))
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw_title.splitlines() if ln.strip()]
        title = lines[0] + (" — " + "; ".join(lines[1:]) if len(lines) > 1 else "") if lines else ""
        link, ref = rf.text_of(it, "link"), rf.text_of(it, "guid") or None
        if not ref:
            m = re.search(r"refNo=([A-Z0-9]+)", link)
            ref = m[1] if m else None
        kind = "circular" if "/circular/" in link else "news"
        typ = None
        if feed["id"] == "sfc_consult":
            typ = consult_type(title, conclusions=True) or "consultation"
        elif re.match(r"New speech by\b", title, re.I):
            typ = "speech"
        r = R.row(feed, title, link, rf.text_of(it, "description"), rf.text_of(it, "pubDate"), now=now, type=typ, ref=ref,
                  effective_on=effective_in(title),
                  extra={"text_api": _SFC_API[kind].format(ref=ref) if ref and re.fullmatch(r"[A-Z0-9]{3,12}", ref) else None})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ ASIC (newsroom / all-resources JSON)

def _sydney(dt: datetime) -> timezone:
    """UTC offset of Sydney for a local wall-clock time: AEDT (+11) from the first Sunday of October to the first
    Sunday of April, AEST (+10) otherwise (the day of the change is approximated)."""
    def first_sunday(y: int, m: int) -> date:
        d = date(y, m, 1)
        return d + timedelta(days=(6 - d.weekday()) % 7)
    d = dt.date()
    if d.month in (11, 12, 1, 2, 3):
        return timezone(timedelta(hours=11))
    if d.month == 10:
        return timezone(timedelta(hours=11 if d >= first_sunday(d.year, 10) else 10))
    if d.month == 4:
        return timezone(timedelta(hours=11 if d < first_sunday(d.year, 4) else 10))
    return timezone(timedelta(hours=10))


def _asic_time(raw, utc: bool = False) -> str | None:
    """ASIC dates: "0001-01-01…" = none; labelled Z but Sydney wall-clock unless `utc`."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", str(raw or ""))
    if not m or m[1] < "1990":
        return None
    dt = datetime(*(int(x) for x in m.groups()))
    return rf.iso(dt.replace(tzinfo=timezone.utc if utc else _sydney(dt)))


_ASIC_TYPES = {"consultation paper": "consultation", "regulatory guide": "guidance", "information sheet": "guidance",
               "report": "report", "instrument": "final", "media release": None}
_ASIC_SKIP = {"form"}


def parse_asic(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """ASIC newsroom and all-resources JSON arrays: {name, documentNumber, publishedDate, createDate, updateDate,
    url, metaDescription, metaType, metaFunction, metaSubject, metaAudience} (instruments: dateCreated,
    commencementDate, instrumentType; url on legislation.gov.au)."""
    j = R.json_of(text, feed)
    if isinstance(j, dict):
        j = j.get("items") or j.get("results")
    if not isinstance(j, list):
        raise _shape(feed, "array")
    rows = []
    for d in j:
        if not isinstance(d, dict):
            continue
        mtype = str(d.get("metaType") or "").strip().lower()
        if mtype in _ASIC_SKIP:
            continue
        name = re.sub(r"\s*\((?:PDF|DOCX?|XLSX?)\s+[\d.,]+\s*[KM]B\)\s*$", "", re.sub(r"\s+", " ", str(d.get("name") or "")).strip(), flags=re.I)
        docno = str(d.get("documentNumber") or "").strip()
        title, ref = name, docno or None
        m = re.match(r"(\d{2}-\d{2,4}MR)\s+(.+)$", name)
        if m:  # "26-307MR ASIC permanently bans …"
            ref, title = m[1], m[2]
        url = str(d.get("url") or "").strip()
        if url.startswith("/"):
            url = "https://asic.gov.au" + url
        pub, created, updated = d.get("publishedDate"), d.get("createDate"), d.get("updateDate")
        close = None
        if mtype == "consultation paper":  # publishedDate = the comment deadline (Sydney wall clock); dated by creation
            close = _when(str(pub or "")[:10]) if str(pub) != str(updated) else None  # equal = a CMS publish stamp
            when = _asic_time(created, utc=True) or _asic_time(pub, utc=str(pub) == str(updated))
            if close and when and close < when[:10]:
                close = None  # not a deadline after all
        elif mtype == "instrument":
            when = (str(d.get("dateCreated") or "")[:10] or None) if not str(d.get("dateCreated") or "").startswith("0001") else None
            fm = re.search(r"/(F\d{4}[A-Z]\d{5})/", url)
            ref = fm[1] if fm else ref
        else:
            when = _asic_time(pub, utc=str(pub) == str(updated))
        functions = [str(x) for x in d.get("metaFunction") or [] if x] if isinstance(d.get("metaFunction"), list) else []
        subjects = [str(x) for x in d.get("metaSubject") or [] if x] if isinstance(d.get("metaSubject"), list) else []
        typ = _ASIC_TYPES.get(mtype)
        if mtype == "media release" and functions == ["enforcement"]:
            typ = "enforcement"
        elif mtype == "media release":
            typ = consult_type(title)
        lead = _plain(str(d.get("metaDescription") or d.get("summary") or ""))
        r = R.row(feed, title, url, lead, when or "", now=now, cats=[mtype, *subjects][:8], type=typ, ref=ref,
                  comment_close=close, effective_on=_when(str(d.get("commencementDate") or "")[:10]) or effective_in(lead),
                  updated_at=_asic_time(updated, utc=True), abstract=_plain(str(d.get("summary") or "")) or None,
                  extra={"doc_type": mtype or None, "function": functions, "topics": subjects,
                         "audience": [str(x) for x in d.get("metaAudience") or [] if x][:6] if isinstance(d.get("metaAudience"), list) else []})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ APRA (Drupal news list, HTML)

_APRA_TYPES = {"speech": "speech", "information paper": "report", "letter": "guidance"}


def parse_apra(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """APRA news-and-publications list: per `views-row`, the h2 link, the summary field, the industry and type pills
    and "Published <d Month yyyy>"."""
    blocks = text.split('class="views-row"')[1:]
    if not blocks:
        if "views-row" in text or "search-page__header" in text:
            return []
        raise _shape(feed, "views-row")
    rows = []
    for b in blocks:
        a = re.search(r"<h2[^>]*>\s*<a\s+href=\"([^\"]+)\"[^>]*>([\s\S]*?)</a>", b)
        if not a:
            continue
        summ = re.search(r"field--name-field-summary[^>]*>([\s\S]*?)</div>", b)
        kind = re.search(r"tag-bungle-type[^>]*>\s*([^<]*?)\s*<", b)
        pills = [_plain(p) for p in re.findall(r"class=\"anx-pill anx-pill--dark anx-pill--\"\s*>([^<]*)<", b)]
        when = re.search(r"Published\s*</div>\s*<div[^>]*>\s*([^<]*?)\s*<", b)
        title, lead, kind = _plain(a[2]), _plain(summ[1] if summ else ""), _plain(kind[1] if kind else "")
        typ = consult_type(title) or _APRA_TYPES.get(kind.lower())
        r = R.row(feed, title, html.unescape(a[1]), lead, (_when(when[1]) or "") if when else "", now=now,
                  cats=[c for c in (kind, *pills) if c][:8], type=typ, comment_close=deadline_in(lead), effective_on=effective_in(lead),
                  extra={"doc_type": kind or None, "industry": [p for p in pills if p]})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ JFSA (English what's new RSS)

_JFSA_TYPES = {"press conferences": "speech", "publication": "report"}


def parse_jfsa(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """JFSA English RSS: "Category,Title" titles; the category goes to cats/extra and decides speech/report."""
    rows = []
    for it in _items(_xml(feed, text)):
        title = rf.text_of(it, "title")
        cat = None
        m = re.match(r"(Press Conferences|Publication|International|Securities|Banking|Insurance|Others|Press Releases?|"
                     r"Speeches|Statistics),\s*(.+)$|([A-Z][A-Za-z ]{2,24}?),(?=\S)(.+)$", title)
        if m:
            cat, title = m[1] or m[3], (m[2] or m[4]).strip()
        typ = _JFSA_TYPES.get((cat or "").lower())
        if re.match(r"(Updated:\s*)?Speeches?\b", title, re.I):
            typ = "speech"
        typ = consult_type(title) or typ
        r = R.row(feed, title, rf.text_of(it, "link"), rf.text_of(it, "description"), rf.text_of(it, "pubDate"), now=now,
                  cats=[cat] if cat else None, type=typ, extra={"category": cat})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ RBI (notifications RSS, full text in the description)

_RBI_REF = re.compile(r"\bRBI/(?:[A-Z]+/)?\d{4}-\d{2}/\d+")
_RBI_SKIP = re.compile(r"^(to\b|all\b|madam|dear|sir|the chairman|the chief|the managing|ref\.?|rbi/|[a-z]+ \d{1,2}, \d{4}$)", re.I)


def _rbi_date(raw: str) -> str:
    """RBI pubDates have no zone; they are India time."""
    raw = (raw or "").strip()
    if raw and not re.search(r"([+-]\d{2}:?\d{2}|\b[A-Z]{2,4}|Z)$", raw):
        return raw + " +0530"
    return raw


def parse_rbi(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """RBI notifications RSS: the description is the notification itself (reference, circular number, date,
    addressees, then the text). Gives `ref`, the first substantive paragraph as the lead and `effective_on`."""
    rows = []
    for it in _items(_xml(feed, text)):
        title = rf.text_of(it, "title")
        desc = _raw(it, "description")
        full = _plain(desc)
        m = _RBI_REF.search(full)
        ref = m[0] if m else None
        circ = re.search(rf"{re.escape(ref)}\s+(.{{3,80}}?)\s+{_MONTH}\s+\d{{1,2}},\s+\d{{4}}", full) if ref else None
        lead = ""
        for attrs, p in re.findall(r"<p\b([^>]*)>([\s\S]*?)</p>", desc, re.I):
            if re.search(r"class=\"?head", attrs):
                continue
            t = _plain(p)
            if len(t) < 60 or _RBI_SKIP.match(t) or (ref and ref in t) or t.rstrip(".") == title.rstrip("."):
                continue
            lead = re.sub(r"^\d{1,2}(?:\.\d{1,2})*\.?\s+", "", t)
            break
        typ = "proposal" if re.search(r"\bdraft\b", title, re.I) else None
        significant = bool(re.search(r"\b(Directions?|Guidelines|Regulations),\s*\d{4}$", title) and not re.search(r"amendment|repeal", title, re.I))
        r = R.row(feed, title, rf.text_of(it, "link"), lead, _rbi_date(rf.text_of(it, "pubDate")), now=now, type=typ, ref=ref,
                  effective_on=effective_in(full), comment_close=deadline_in(full) if typ else None, significant=significant,
                  extra={"circular_no": circ[1].strip() if circ else None})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ BIS committee publication lists (BCBS, CPMI)

_BIS_TYPES = {"consultative": "consultation", "standards": "final", "guidelines": "guidance", "sound practices": "guidance",
              "faqs": "guidance", "implementation reports": "report", "cpmi papers": "report", "cpmi briefs": "report",
              "bcbs working papers": "report", "bcbs newsletter": "notice"}


def parse_bis(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """bis.org committee publication cards: header badges (Publication, series, number), card-date "30 Nov 2026",
    card-heading, card-description, topic badges. A deadline in the description becomes comment_close."""
    cards = text.split('class="card-wrapper"')[1:]
    if not cards:
        if re.search(r"Displaying\s+0\b|No results", text):
            return []
        raise _shape(feed, "card-wrapper")
    rows = []
    for c in cards:
        href = re.search(r"<a\s+href=\"([^\"]+)\"", c)
        head = re.search(r"card-heading[^>]*>([\s\S]*?)</h\d>", c)
        if not href or not head:
            continue
        header = c.split("card-heading")[0]
        topic_part = c.split("card-topic")[1] if "card-topic" in c else ""
        badges = [_plain(b) for b in re.findall(r"<span\s+class=\"badge[^\"]*\"\s*>([\s\S]*?)</span>", header)]
        topics = [_plain(b) for b in re.findall(r"<span\s+class=\"badge[^\"]*\"\s*>([\s\S]*?)</span>", topic_part)]
        series = [b for b in badges if b and b.lower() != "publication" and not re.match(r"No\.? ?\d+$", b)]
        number = next((b for b in badges if re.match(r"No\.? ?\d+$", b)), None)
        when = re.search(r"card-date[^>]*>([^<]*)<", c)
        desc = re.search(r"card-description[^>]*>([\s\S]*?)</div>", c)
        title, lead = _plain(head[1]), _plain(desc[1] if desc else "")
        typ = next((_BIS_TYPES[s.lower()] for s in series if s.lower() in _BIS_TYPES), None)
        if typ in (None, "report") and _CONSULT.search(title):
            typ = "consultation"
        elif typ in (None, "report") and re.search(r"\bfinal report\b", title, re.I):
            typ = "final"
        close = deadline_in(lead)
        r = R.row(feed, title, html.unescape(href[1]), lead, _when(when[1]) if when else "", now=now,
                  cats=[*series, *topics][:8], type=typ, ref=f"{series[0]} {number}" if series and number else None,
                  comment_close=close, significant=typ == "final" and "Standards" in series and not re.search(r"technical amendment|FAQ|frequently", title, re.I),
                  extra={"series": series, "topics": topics})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ IFRS (news model.json, open-for-comment tiles)

_IFRS_KEEP = {"agenda consultation": "consultation", "consultation": "consultation", "jurisdictional consultation": "consultation",
              "amendment": "final", "ifrs amendment": "final", "ifrs standard": "final", "ifrs for smes accounting standard": "final",
              "practice statement": "final", "agenda decision": "decision", "announcement": None, "statement": None,
              "project summary": "report", "project update": None, "new project": None, "research": "report", "speech": "speech",
              "ifrs taxonomy": "guidance", "ifrs taxonomy update": "guidance", "forthcoming publication": "notice"}


def _ifrs_url(uri: str) -> str:
    uri = (uri or "").strip()
    if not uri or re.match(r"https?://", uri):
        return uri
    if uri.startswith("/content/dam/"):
        return "https://www.ifrs.org" + uri
    path = re.sub(r"^/content/ifrs/home", "", uri)
    path = re.sub(r"\.html$", "", path)
    return "https://www.ifrs.org" + path + "/"


def parse_ifrs_news(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """IFRS news tile JSON: resultList[] {title: item type, description: headline, date "D Month YYYY", uri,
    focusFilters}. Only rulemaking types are kept (meetings, webcasts, podcasts, Update digests… are dropped)."""
    j = R.json_of(text, feed)
    items = j.get("resultList") if isinstance(j, dict) else None
    if not isinstance(items, list):
        raise _shape(feed, "resultList")
    rows = []
    for d in items:
        if not isinstance(d, dict):
            continue
        kind = re.sub(r"\s+", " ", str(d.get("title") or "")).strip()
        if kind.lower() not in _IFRS_KEEP:
            continue
        ff = d.get("focusFilters") if isinstance(d.get("focusFilters"), dict) else {}
        title = _plain(str(d.get("description") or ""))
        board = next((b for b in ("ISSB", "IASB", "IFRIC") if re.search(rf"\b{b}\b", title)), None)
        if not board and not ff.get("foundationAndGovernanceFilter"):
            board = "ISSB" if ff.get("sustainabilityFilter") and not ff.get("accountingFilter") else "IASB" if ff.get("accountingFilter") else None
        typ = _IFRS_KEEP[kind.lower()] or consult_type(title)
        r = R.row(feed, title, _ifrs_url(str(d.get("uri") or "")), "", _when(str(d.get("date") or "")) or "", now=now, cats=[kind],
                  type=typ, significant=kind.lower() in ("ifrs standard", "ifrs for smes accounting standard"),
                  extra={"kind": kind, "board": board,
                         "topics": ["sustainability-related disclosure"] if board == "ISSB" else ["accounting standards"] if board in ("IASB", "IFRIC") else []})
        if r:
            rows.append(r)
    return rows


def parse_ifrs_open(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """IFRS "Open for comment" tiles: link, h3 "<Document> and comment letters: <Project>", "Comments due by <date>".
    No publication date (the store dates them by first sight)."""
    if "commonlettertile" not in text:
        raise _shape(feed, "commonlettertile")
    rows = []
    for tile in re.findall(r"<a\s+href=\"([^\"]+)\"[^>]*>\s*<div[^>]*commonlettertile__container__tile__content[^>]*>([\s\S]*?)</div>", text):
        href, inner = tile
        h = re.search(r"<h\d[^>]*>([\s\S]*?)</h\d>", inner)
        if not h:
            continue
        raw = _plain(h[1])
        due = deadline_in(_plain(inner))
        doc, _, project = raw.partition(":")
        doc = re.sub(r"\s+and comment letters?$", "", doc.strip(), flags=re.I)
        title = f"{doc}: {project.strip()}" if project else raw
        r = R.row(feed, title, _ifrs_url(html.unescape(href)), "", "", now=now, type="consultation", comment_close=due,
                  extra={"document": doc or None, "project": project.strip() or None})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ IMF via Google News (titles only)

def parse_gnews(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """Google News search RSS (titles only; the source suffix is cut by research_feeds). IMF Board decisions and
    staff-level agreements are "decision"; the rest "press" (an Article IV "consultation" is not a comment period)."""
    rows = []
    for r in rf.parse_gnews(feed, _xml(feed, text), now):
        t = r["title"]
        typ = "decision" if re.search(r"\bExecutive Board\b.*\b(concludes|approves|completes)\b|\bstaff-level agreement\b", t, re.I) else "press"
        rows.append(R.extend(r, feed, type=typ))
    return rows


PARSERS = {"ap_rss": parse_rss, "ap_mas": parse_mas, "ap_hkma": parse_hkma, "ap_sfc": parse_sfc, "ap_asic": parse_asic,
           "ap_apra": parse_apra, "ap_jfsa": parse_jfsa, "ap_rbi": parse_rbi, "ap_bis": parse_bis, "ap_ifrs_news": parse_ifrs_news,
           "ap_ifrs_open": parse_ifrs_open, "ap_gnews": parse_gnews}


# ------------------------------------------------------------------ registry

_MAS = "https://www.mas.gov.sg/api/v1/search?json.nl=map&q=*:*&start=0&rows=30&sort=mas_date_tdt%20desc&fq="
_HKMA = "https://www.hkma.gov.hk/eng/other-information/rss/"
_HKMA_DENY = (r"\b(tenders?|results? of|tender results|exchange fund (bills|notes|abridged|analytical|advisory)|analytical accounts|statistics|"
              r"survey|international reserves|reserve assets|currency board|issuance schedule|government bonds|green bonds?|silver bond|"
              r"interest payment|renminbi (bills|sovereign bonds)|RMB bills|HKMC|HKMCA|mortgage corporation|gong-striking|negative equity|"
              r"coin collection|anniversary|summit|symposium|conference|training program(me)?|financial leaders|intake|base rate|"
              r"response to US Fed|fintech week|solution day|taskforce holds|field trip|campaign|monthly|record of discussion)\b")
_FEED = R.feed

# Singapore — MAS site search (Solr JSON). Not in FEEDS until a live fetch succeeds (see the module docstring).
MAS_FEEDS: list[dict] = [
    _FEED("mas_consult", "MAS", "Monetary Authority of Singapore", "Consultations (site search)",
          _MAS + "mas_contenttype_s:%22Consultations%22", jurisdiction="SG", parser="ap_mas", poll=180, licence=R.COPY,
          type="consultation", core=True, note="Closing date and Open/Responded status from the search index"),
    _FEED("mas_reg", "MAS", "Monetary Authority of Singapore", "Regulation: notices, circulars, guidelines (site search)",
          _MAS + "mas_sections_s:%22Regulation%22&fq=-mas_contenttype_s:%22Pages%22", jurisdiction="SG", parser="ap_mas",
          poll=180, licence=R.COPY, core=True),
    _FEED("mas_news", "MAS", "Monetary Authority of Singapore", "Media releases, enforcement and speeches (site search)",
          _MAS + "mas_mastercontenttypes_sm:%22News%22", jurisdiction="SG", parser="ap_mas", poll=60, licence=R.COPY),
]

FEEDS: list[dict] = [
    # Hong Kong — HKMA RSS (BRDR documents) and SFC RSS
    _FEED("hkma_circulars", "HKMA", "Hong Kong Monetary Authority", "Circulars", _HKMA + "rss_circulars.xml", jurisdiction="HK",
          parser="ap_hkma", poll=180, type="guidance", text="brief", core=True),
    _FEED("hkma_consult", "HKMA", "Hong Kong Monetary Authority", "Consultations", _HKMA + "rss_consultations.xml",
          jurisdiction="HK", parser="ap_hkma", poll=360, type="consultation", text="brief", core=True),
    _FEED("hkma_spm", "HKMA", "Hong Kong Monetary Authority", "Supervisory Policy Manual", _HKMA + "rss_supervisory-policy-manual.xml",
          jurisdiction="HK", parser="ap_hkma", poll=720, type="guidance", text="brief"),
    _FEED("hkma_guidelines", "HKMA", "Hong Kong Monetary Authority", "Guidelines", _HKMA + "rss_guidelines.xml", jurisdiction="HK",
          parser="ap_hkma", poll=1440, type="guidance", text="brief"),
    _FEED("hkma_press", "HKMA", "Hong Kong Monetary Authority", "Press releases (policy)", _HKMA + "rss_press-release.xml",
          jurisdiction="HK", parser="ap_hkma", poll=120, text="brief", deny=_HKMA_DENY, max_age_days=120,
          note="Tenders, statistics and HKMC items are denied"),
    _FEED("sfc_circulars", "SFC", "Securities and Futures Commission (Hong Kong)", "Circulars", "https://www.sfc.hk/en/RSS-Feeds/Circulars",
          jurisdiction="HK", parser="ap_sfc", poll=60, type="guidance"),
    _FEED("sfc_consult", "SFC", "Securities and Futures Commission (Hong Kong)", "Consultations and conclusions",
          "https://www.sfc.hk/en/RSS-Feeds/Consultations-and-Conclusions", jurisdiction="HK", parser="ap_sfc", poll=120,
          type="consultation", core=True),
    _FEED("sfc_press", "SFC", "Securities and Futures Commission (Hong Kong)", "Press releases", "https://www.sfc.hk/en/RSS-Feeds/Press-releases",
          jurisdiction="HK", parser="ap_sfc", poll=60),
    # Australia — ASIC JSON data files, APRA list, RBA RSS
    _FEED("asic_docs", "ASIC", "Australian Securities and Investments Commission",
          "Consultation papers, regulatory guides, reports, instruments", "https://download.asic.gov.au/asic-nga/data/all-resources.json",
          jurisdiction="AU", parser="ap_asic", poll=360, licence=R.CCBY, text="show", core=True, cap=120,
          note="One 1.8 MB file of every document; a consultation paper's publishedDate is its comment deadline"),
    _FEED("asic_mr", "ASIC", "Australian Securities and Investments Commission", "Media releases",
          "https://download.asic.gov.au/asic-nga/data/newsroom/newsroom-mr-latest.json", jurisdiction="AU", parser="ap_asic", poll=60,
          licence=R.CCBY, text="show", core=True),
    _FEED("apra_news", "APRA", "Australian Prudential Regulation Authority", "Media releases, letters and information papers",
          "https://www.apra.gov.au/news-and-publications?document_type[]=tid:2002&document_type[]=tid:3085&document_type[]=tid:3084"
          "&sort_bef_combine=created_DESC", jurisdiction="AU", parser="ap_apra", poll=180, licence=R.CCBY, text="show", core=True,
          deny=r"\bstatistics\b|^APRA releases (monthly|quarterly)\b", note="HTML list (no usable RSS)"),
    _FEED("rba_mr", "RBA", "Reserve Bank of Australia", "Media releases", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml",
          jurisdiction="AU", parser="ap_rss", poll=60, licence=R.CCBY, text="show", note="The feed holds only the latest release"),
    # Japan, India, New Zealand
    _FEED("jfsa_en", "JFSA", "Financial Services Agency (Japan)", "What's new (English)", "https://www.fsa.go.jp/fsaEnNewsList_rss2.xml",
          jurisdiction="JP", parser="ap_jfsa", poll=120, licence=R.CCBY, text="show", core=True,
          note="Public Data License 1.0 (compatible with CC BY 4.0)"),
    _FEED("rbi_notif", "RBI", "Reserve Bank of India", "Notifications (directions and circulars)", "https://www.rbi.org.in/notifications_rss.xml",
          jurisdiction="IN", parser="ap_rbi", poll=60, type="final", text="brief", core=True,
          note="10-item window; press releases come from BI's mirror rbi"),
    _FEED("rbnz_news", "RBNZ", "Reserve Bank of New Zealand", "News releases", "https://www.rbnz.govt.nz/feeds/news", jurisdiction="NZ",
          parser="ap_rss", poll=240, core=True),
    # Global standard setters
    _FEED("bcbs_pubs", "BCBS", "Basel Committee on Banking Supervision", "Consultative documents, standards and guidelines",
          "https://www.bis.org/committees/bcbs/publications?series[]=Consultative&series[]=Standards&series[]=Guidelines"
          "&series[]=Sound%20practices", jurisdiction="GLOBAL", parser="ap_bis", poll=360, text="brief", core=True,
          note="HTML cards (the BCBS RSS feeds were removed in the 2026 redesign)"),
    _FEED("cpmi_pubs", "CPMI", "Committee on Payments and Market Infrastructures", "Publications (incl. CPMI-IOSCO)",
          "https://www.bis.org/committees/cpmi/publications", jurisdiction="GLOBAL", parser="ap_bis", poll=720, text="brief"),
    _FEED("fsb_all", "FSB", "Financial Stability Board", "Publications, consultations and press releases", "https://www.fsb.org/feed/",
          jurisdiction="GLOBAL", parser="ap_rss", poll=120, text="brief", core=True),
    _FEED("iosco_mr", "IOSCO", "International Organization of Securities Commissions", "Media releases", "https://www.iosco.org/rss/rss.xml",
          jurisdiction="GLOBAL", parser="ap_rss", poll=360, text="brief", core=True, note="Links are the release PDFs; no lead"),
    _FEED("ifrs_news", "IFRS", "IFRS Foundation (IASB, ISSB)", "Standards, amendments and consultations (news)",
          "https://www.ifrs.org/content/ifrs/home/news-and-events/news/jcr:content/root/responsivegrid/mynewstile.model.json",
          jurisdiction="GLOBAL", parser="ap_ifrs_news", poll=360, text="brief"),
    _FEED("ifrs_comment", "IFRS", "IFRS Foundation (IASB, ISSB)", "Open for comment", "https://www.ifrs.org/projects/open-for-comment/",
          jurisdiction="GLOBAL", parser="ap_ifrs_open", poll=1440, type="consultation"),
    _FEED("imf_press", "IMF", "International Monetary Fund", "Press releases and statements (via Google News)",
          rf._gnews("site:imf.org/en/news/articles when:30d"), jurisdiction="GLOBAL", parser="ap_gnews", poll=360, licence=R.VIA_G,
          type="press", max_age_days=45, note="imf.org blocks automated clients; titles only"),
]
