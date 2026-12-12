"""Press-release feeds of central banks (RSS / Atom / RDF, keyless), for the latest policy statement link in CBRT.

One feed per bank, read with the XML parser of the standard library and filtered by title to the monetary-policy
releases. Titles and links are the bank's; nothing is rewritten. The Bank of Russia publishes this feed in Russian
only (its English feed answers 404). The People's Bank of China has no feed: the panel links to its page instead.
"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

from ..kvcache import cached
from ..net import SourceError, get_bytes

TTL = 3600
MAX_ITEMS = 60

# bank -> (source label, feed URL or None, policy-release title pattern, human page)
FEEDS: dict[str, tuple[str, str | None, str | None, str]] = {
    "FED": ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_monetary.xml",
            r"FOMC statement|FOMC minutes|Federal Open Market Committee",
            "https://www.federalreserve.gov/monetarypolicy.htm"),
    "ECB": ("ECB", "https://www.ecb.europa.eu/rss/press.html",
            r"Monetary policy decisions|Monetary policy statement|Monetary policy account",
            "https://www.ecb.europa.eu/press/govcdec/mopo/html/index.en.html"),
    "BOE": ("Bank of England", "https://www.bankofengland.co.uk/rss/news", r"Bank Rate|Monetary Policy",
            "https://www.bankofengland.co.uk/monetary-policy"),
    "BOJ": ("Bank of Japan", "https://www.boj.or.jp/en/rss/whatsnew.xml",
            r"Monetary Policy|Summary of Opinions|Outlook for Economic Activity",
            "https://www.boj.or.jp/en/mopo/index.htm"),
    "BOC": ("Bank of Canada", "https://www.bankofcanada.ca/content_type/press-releases/feed/",
            r"policy (interest )?rate|monetary policy", "https://www.bankofcanada.ca/core-functions/monetary-policy/"),
    "SNB": ("Swiss National Bank", "https://www.snb.ch/public/en/rss/pressrel", r"Monetary policy assessment",
            "https://www.snb.ch/en/the-snb/mandates-goals/monetary-policy"),
    "RBA": ("Reserve Bank of Australia", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml",
            r"Monetary Policy Decision|Cash Rate", "https://www.rba.gov.au/monetary-policy/"),
    "CBR": ("Bank of Russia", "https://www.cbr.ru/rss/RssPress", r"ключев|key rate",
            "https://www.cbr.ru/eng/dkp/"),
    "RBI": ("Reserve Bank of India", "https://www.rbi.org.in/pressreleases_rss.xml",
            r"Monetary Policy|Policy Repo|Governor.s Statement", "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx"),
    "PBOC": ("People's Bank of China", None, None, "http://www.pbc.gov.cn/en/3688006/index.html"),
    # no feed read here: CBRT takes Copom statements from the BCB site API (sources/bcb_site.py)
    "BCB": ("BCB", None, None, "https://www.bcb.gov.br/controleinflacao/copom"),
}


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _day(text: str) -> str | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def parse(data: bytes) -> list[dict]:
    """[{title, url, date}] of an RSS 2.0, RDF (RSS 1.0) or Atom feed, newest first; items without a title or link are
    dropped."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise SourceError("RSS", "feed ilegível / unreadable feed") from e
    out = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        for child in node:
            name = _local(child.tag)
            text = "".join(child.itertext()).strip() or (child.get("href") or "").strip()
            if name and text and name not in fields:
                fields[name] = text
        title = re.sub(r"\s+", " ", fields.get("title") or "").strip()
        url = (fields.get("link") or "").strip()
        day = next((d for k in ("pubdate", "date", "updated", "published") if (d := _day(fields.get(k)))), None)
        if title and re.match(r"https?://", url):
            out.append({"title": title, "url": url, "date": day})
    out.sort(key=lambda r: r["date"] or "", reverse=True)
    return out[:MAX_ITEMS]


def pick(items: list[dict], pattern: str, n: int = 6) -> list[dict]:
    """The latest releases whose title matches the bank's policy pattern. A feed holds only the newest releases, so the
    list can be empty between decisions: the panel then links the bank's page instead of showing unrelated items."""
    rx = re.compile(pattern, re.I)
    return [i for i in items if rx.search(i["title"])][:n]


def releases(bank: str) -> tuple[list[dict], str, bool]:
    """(latest policy releases, ingested_at, stale) of one bank; [] for a bank without a feed."""
    source, url, pattern, _ = FEEDS[bank]
    if not url:
        return [], None, False

    def fetch():
        items = parse(get_bytes(url, source, timeout=30, headers={"User-Agent": "Mozilla/5.0 (PersonalBB feed reader)"}))
        if not items:
            raise SourceError(source, "feed sem itens / feed without items")
        return pick(items, pattern)

    return cached(f"cbrt:feed:{bank}", TTL, fetch)
