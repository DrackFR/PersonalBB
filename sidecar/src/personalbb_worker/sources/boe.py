"""Bank of England — policy communication and a daily gilt yield for the KRNS policy listener (public pages, no key).

* Feeds (RSS 2.0): /rss/news (everything the Bank publishes; the listener keeps the Monetary Policy Summary and
  Minutes, the Monetary Policy Report and the Governor's interview transcripts) and /rss/speeches (every speech, MPC
  members and staff alike; announced speeches carry "to be released" until the text is out).
* Monetary Policy Summary and Minutes: one page per MPC announcement at
  /monetary-policy-summary-and-minutes/<year>/<month>-<year>, the Summary first (an <h2> "Monetary Policy Summary,
  <Month> <year>") and the Minutes after it (<h2> "Minutes of the Monetary Policy Committee meeting ending on …").
  The Bank's own list page is filled by a third-party search script, so the list is built by asking for each month's
  page (a month without an announcement answers 404). The page <title> carries the decision ("Bank Rate increased to
  4% - November 2026"), the "published-date" block the announcement day. Announcements are at 12:00 UK time.
* Market series: the Bank's statistical database (IADB) CSV export. It has no 2-year gilt series: the closest keyless
  official series is the 5-year nominal zero-coupon yield (IUDSNZC, Bank of England yield-curve estimate), used
  under its own label — never presented as a 2-year yield.

Parsers are pure (str in, plain values out); only mps_page and gilt_points touch the network."""

import html as _html
import re
from datetime import date, datetime, timedelta

from ..net import SourceError, get_bytes
from .jgb_boe import parse_boe

SOURCE = "Bank of England"
BASE = "https://www.bankofengland.co.uk"
NEWS_RSS = BASE + "/rss/news"
SPEECH_RSS = BASE + "/rss/speeches"
MPS_PATH = "/monetary-policy-summary-and-minutes/"
MPS_URL = BASE + MPS_PATH + "{y}/{month}-{y}"
IADB = BASE + "/boeapps/database/_iadb-fromshowcolumns.asp"
GILT_5Y = "IUDSNZC"          # 5-year nominal zero-coupon gilt yield, % (BoE yield-curve estimate, daily)
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")

_DECISION = re.compile(r"bank rate (increased|raised|reduced|cut|lowered|maintained|held|kept)\s+(?:to|at)\s+([\d.]+)\s*%", re.I)
_SPEAKER_BY = re.compile(r"(?:speech|remarks|panel(?: remarks)?|lecture|keynote(?: speech)?|address|fireside chat|podcast)"
                         r"\s+(?:by|from|with)\s+([A-Z][\w.'\- ]{2,40}?)\s*$", re.I)
_SPEAKER_HEAD = re.compile(r"^\s*([A-Z][\w.'\- ]{2,40}?):\s")


def mps_url(year: int, month: int) -> str:
    return MPS_URL.format(y=year, month=MONTHS[month - 1])


def uk_noon_utc(day: str) -> str:
    """"HH:MM:SS" (UTC) of 12:00 UK time on an ISO day: 11:00 in British Summer Time (last Sunday of March to the
    last Sunday of October), 12:00 otherwise."""
    d = date.fromisoformat(day)

    def last_sunday(m: int) -> date:
        end = date(d.year, m, 31)
        return end - timedelta(days=(end.weekday() + 1) % 7)

    return "11:00:00" if last_sunday(3) <= d < last_sunday(10) else "12:00:00"


def page_title(page: str) -> str:
    m = re.search(r"<title>([\s\S]*?)</title>", page or "", re.I)
    t = _html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    return re.sub(r"\s*\|\s*Bank of England.*$", "", t)


def published(page: str) -> str | None:
    """ISO day of the page's "Published on" block, or None."""
    m = re.search(r'class="published-date">\s*Published on\s+(\d{1,2} [A-Za-z]+ \d{4})', page or "")
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%d %B %Y").date().isoformat()
    except ValueError:
        return None


def decision(title: str) -> tuple[int | None, float | None]:
    """(+1 raised, −1 cut, 0 held; None when the title does not say) and the Bank Rate in % from an MPS title."""
    m = _DECISION.search(title or "")
    if not m:
        return None, None
    word = m.group(1).lower()
    return (1 if word in ("increased", "raised") else -1 if word in ("reduced", "cut", "lowered") else 0), float(m.group(2))


def article_html(page: str, section: str | None = None) -> str:
    """The article's HTML (div#content up to the related-links column). section: "summary" (the Monetary Policy
    Summary only), "minutes" (the Minutes only; "" when the page has none) or None (everything)."""
    h = page or ""
    i = h.find('id="content"')
    if i >= 0:
        i = h.find(">", i) + 1
        end = len(h)
        for mark in ('class="col3"', "container-latest", 'class="hero-paragraph"', "</main>"):
            j = h.find(mark, i)
            if 0 < j < end:
                end = j
        cut = h.rfind("<", i, end)  # the opening "<" of the tag that holds the marker
        h = h[i:cut if cut > i else end]
    if section:
        k = re.search(r"<h2[^>]*>\s*Minutes of the Monetary Policy Committee", h, re.I)
        if k:
            h = h[k.start():] if section == "minutes" else h[:k.start()]
        elif section == "minutes":
            return ""
    return h


def parse_mps(page: str, url: str) -> dict | None:
    """One MPS page → {url, date, title, dir, rate}; None when it is not an MPS page with a publication day."""
    day = published(page)
    title = page_title(page)
    if not day or not title:
        return None
    d, rate = decision(title)
    return {"url": url, "date": day, "title": title, "dir": d, "rate": rate}


def mps_page(year: int, month: int) -> dict | None:
    """The MPS of a month (see parse_mps), or None when the Bank made no announcement that month (HTTP 404).
    Any other failure raises SourceError, so a half-read list is never cached as complete."""
    url = mps_url(year, month)
    try:
        page = get_bytes(url, SOURCE, timeout=40).decode("utf-8", "replace")
    except SourceError as e:
        if e.status == 404:
            return None
        raise
    return parse_mps(page, url)


def classify(feed_id: str, title: str, link: str) -> tuple[str | None, str | None]:
    """(kind, speaker) of one Bank of England feed item; (None, None) for items the listener does not read (banknotes,
    regulation, statistics, committee minutes other than the MPC's…)."""
    if feed_id == "boe_speech":
        m = _SPEAKER_BY.search(title)
        if m:
            return "speech", m.group(1).strip()
        m = _SPEAKER_HEAD.match(title)
        return "speech", (m.group(1).strip() if m and len(m.group(1).split()) <= 4 else None)
    t = title.lower()
    if MPS_PATH in link:
        return "statement", "MPC"
    if "/monetary-policy-report/" in link:
        return "projections", "MPC"
    if t.startswith("transcript") and "interview" in t and "governor" in t:
        return "interview", "Governor"
    return None, None


def gilt_points(start: date, series: str = GILT_5Y) -> list[list]:
    """[[ISO day, %]] of one IADB daily series since `start`, oldest first (missing days left out)."""
    q = (f"?csv.x=yes&Datefrom={start.strftime('%d/%b/%Y')}&Dateto=now&SeriesCodes={series}"
         "&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
    text = get_bytes(IADB + q, SOURCE, timeout=60).decode("utf-8", "replace")
    if not text.lstrip().upper().startswith("DATE"):  # an unknown code or a bad window answers an HTML error page
        raise SourceError(SOURCE, f"IADB {series}: resposta inesperada / unexpected answer")
    rows = parse_boe(text)["rows"]
    return [[d, v[0]] for d, v in rows.items() if v and v[0] is not None]
