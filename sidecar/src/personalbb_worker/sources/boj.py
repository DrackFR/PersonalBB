"""Bank of Japan — policy communication for the KRNS policy listener, and the 2-year JGB yield (public pages, no key).

* Feed: /en/rss/whatsnew.xml (RSS 2.0, links in http://; everything the Bank publishes). The listener keeps the
  Statement on Monetary Policy / Change in the Guideline for Money Market Operations / Changes in the Monetary Policy
  Framework (statement), the Summary of Opinions and the Minutes of the Monetary Policy Meeting (minutes), the
  Outlook Report's "The Bank's View" (projections), speeches and remarks by the Governor, the Deputy Governors and
  the Board members, and press conferences. Statistics, operations and "(Reference)" papers are dropped.
* Statements: the yearly index /en/mopo/mpmdeci/state_<year>/index.htm. Up to March 2026 a statement is an HTML page
  (state_<year>/kYYMMDDa.htm, text in <main id="contents">); since April 2026 the Bank publishes it as a PDF only
  (mpr_<year>/kYYMMDDa.pdf). A speech page holds the abstract and a link to the full-text PDF. PDFs are read with
  pdftext (stdlib): runs joined in content order — reading order survives the two-column slides better than
  re-sorting by position, at the cost of an occasional split or glued word. Statements are released around noon
  JST (03:00 UTC), during the Tokyo lunch break.
* Market series: Ministry of Finance JGB par yields (jgbcme_all.csv since 1974, closed months; jgbcme.csv for the
  current month), 2-year column, % — official, keyless.

Parsers are pure (str / bytes in, plain values out); only jgb_2y_points touches the network."""

import html as _html
import re
from datetime import date

from .. import pdftext
from ..net import SourceError, get_bytes
from .jgb_boe import MOF, MOF_URL, parse_mof

SOURCE = "Bank of Japan"
BASE = "https://www.boj.or.jp"
RSS = BASE + "/en/rss/whatsnew.xml"
STATE_INDEX = BASE + "/en/mopo/mpmdeci/state_{y}/index.htm"
MOF_ALL_URL = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv"
PUBLISH_UTC = "03:00:00"

_STATEMENT = re.compile(r"^(?:Statement on Monetary Policy|Changes? in the (?:Guideline for Money Market Operations|Monetary Policy Framework))")
_SPEECH = re.compile(r"\b(?:Speech|Remarks|Address|Lecture)\b.*?\bby (?:the )?(Governor|Deputy Governor|Board Member|Executive Director)\s+"
                     r"([A-Z]{2,}(?:\s[A-Z]{2,})?)\b")
_INDEX_LINK = re.compile(r'href="(/en/mopo/mpmdeci/(?:state|mpr)_\d{4}/k(\d{6})a\.(?:htm|pdf))"[^>]*>([^<]*)<')


def https(link: str) -> str:
    """The feed writes http:// links; the site serves the same paths over https."""
    return re.sub(r"^http://(www\.)?boj\.or\.jp/", "https://www.boj.or.jp/", link or "")


def classify(title: str, link: str) -> tuple[str | None, str | None]:
    """(kind, speaker) of one feed item; (None, None) for items the listener does not read."""
    t = (title or "").strip()
    if t.startswith("(Reference)"):
        return None, None
    if _STATEMENT.match(t):
        return "statement", "BoJ"
    if t.startswith("Summary of Opinions at the Monetary Policy Meeting") or t.startswith("Minutes of the Monetary Policy Meeting"):
        return "minutes", "BoJ"
    if "Outlook for Economic Activity and Prices" in t and "Bank's View" in t:
        return "projections", "BoJ"
    m = _SPEECH.search(t)
    if m:
        return "speech", m.group(2).title()
    if "press conference" in t.lower():
        m = re.search(r"Governor\s+([A-Z][A-Za-z]+)", t)
        return "conference", m.group(1).title() if m else "BoJ"
    return None, None


def parse_statements(page: str) -> list[dict]:
    """A yearly "Statements on Monetary Policy" index → [{url, date, title}], newest first, one per meeting day (the
    kYYMMDDa document; "(Reference)" papers dropped)."""
    seen, out = set(), []
    for path, ymd, label in _INDEX_LINK.findall(page or ""):
        title = re.sub(r"\s*\[PDF[^\]]*\]\s*$", "", _html.unescape(label).replace("\xa0", " ")).strip()
        iso = f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:]}"
        if iso in seen or not title or title.startswith("(Reference)"):
            continue
        seen.add(iso)
        out.append({"url": BASE + path, "date": iso, "title": title})
    return sorted(out, key=lambda r: r["date"], reverse=True)


def article_html(page: str) -> str:
    """The article's HTML: <main id="contents"> (the whole page when it is missing)."""
    m = re.search(r'<main[^>]*id="contents"[^>]*>([\s\S]*?)</main>', page or "", re.I)
    return m.group(1) if m else (page or "")


def full_text_pdf(page: str, url: str) -> str | None:
    """Absolute URL of the first PDF linked from the article (a speech's "Full Text"), or None."""
    m = re.search(r'href="([^"]+\.pdf)"', article_html(page), re.I)
    if not m:
        return None
    href = m.group(1)
    if href.startswith("http"):
        return https(href)
    if href.startswith("/"):
        return BASE + href
    return url.rsplit("/", 1)[0] + "/" + href


def join_runs(runs: list[tuple[int, float, float, str]]) -> str:
    """pdftext runs (page, y, x, text) → text: runs on one line joined as they come, a new line when the page or the
    baseline changes, then the extractor's stray spaces tidied ("0. 1" → "0.1", "exchange - traded" → "exchange-traded",
    " ," → ",")."""
    lines, cur, prev = [], [], None
    for page, y, _x, t in runs:
        if prev is not None and (page != prev[0] or abs(y - prev[1]) > 2):
            lines.append("".join(cur))
            cur = []
        cur.append(t)
        prev = (page, y)
    if cur:
        lines.append("".join(cur))
    text = "\n".join(re.sub(r"[ \t]+", " ", x).strip() for x in lines if x.strip())
    text = re.sub(r"(\d)\. (\d)", r"\1.\2", text)
    text = re.sub(r"(\w) - (\w)", r"\1-\2", text)
    text = re.sub(r" ([,.;:)])", r"\1", text)
    return re.sub(r"\( ", "(", text)


def pdf_text(data: bytes) -> str:
    """Text of a BoJ PDF ("" when the extractor finds none: scanned or unsupported)."""
    return join_runs(pdftext.extract(data or b""))


def jgb_2y(hist_csv: str, month_csv: str | None, start: date) -> list[list]:
    """[[ISO day, 2-year JGB %]] since `start` from the MoF history file and the current-month file (a day in both
    takes the current-month value)."""
    rows: dict[str, list] = {}
    for text in (hist_csv, month_csv):
        if not text:
            continue
        parsed = parse_mof(text)
        i = next((k for k, (label, _) in enumerate(parsed["tenors"]) if label == "2Y"), None)
        if i is None:
            continue
        rows.update({d: [v[i]] for d, v in parsed["rows"].items() if i < len(v) and v[i] is not None})
    return [[d, rows[d][0]] for d in sorted(rows) if d >= start.isoformat()]


def jgb_2y_points(start: date) -> list[list]:
    hist = get_bytes(MOF_ALL_URL, MOF, timeout=90).decode("utf-8", "replace")
    try:
        cur = get_bytes(MOF_URL, MOF, timeout=40).decode("utf-8", "replace")
    except SourceError:  # the closed months alone still answer
        cur = None
    return jgb_2y(hist, cur, start)
