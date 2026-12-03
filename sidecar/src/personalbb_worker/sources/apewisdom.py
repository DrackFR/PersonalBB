"""ApeWisdom (apewisdom.io; keyless, unofficial use — personal use only, never redistributed): mentions of stock tickers
on Reddit's investing boards over the last 24 hours, as counted by the site.

Endpoint (JSON):
  GET https://apewisdom.io/api/v1.0/filter/all-stocks/page/<N>
      {count, pages, current_page, results: [{rank, ticker, name, mentions, upvotes, rank_24h_ago, mentions_24h_ago}]}
      about 100 tickers per page, by rank; mentions = the rolling 24 h count, mentions_24h_ago = the same count a day
      earlier.

Only the counts are kept (no post text exists in this answer). US tickers only. No documented rate limit: the pages are
cached (TTL) and paced (net.MIN_INTERVAL).
"""

import html

from .. import kvcache, net
from ..net import SourceError

SOURCE = "ApeWisdom"
URL = "https://apewisdom.io/"
API = "https://apewisdom.io/api/v1.0/filter/all-stocks/page/{page}"
TTL = 900
PAGES = 3

net.MIN_INTERVAL.setdefault(SOURCE, 1.0)


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        return int(x)
    if isinstance(x, str) and x.strip().lstrip("-").isdigit():
        return int(x.strip())
    return None


def parse_page(payload) -> dict:
    """{pages, page, rows: [{ticker, name, rank, rank_24h, mentions, mentions_24h, upvotes}]}; SourceError when the
    shape changed."""
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        why = payload.get("error") if isinstance(payload, dict) and payload.get("error") else "sem 'results' / no 'results'"
        raise SourceError(SOURCE, f"formato do ApeWisdom mudou ou erro: {why} / ApeWisdom format changed or error: {why}")
    rows = []
    for r in payload["results"]:
        if not isinstance(r, dict) or not isinstance(r.get("ticker"), str):
            continue
        rows.append({"ticker": r["ticker"].strip().upper(), "name": html.unescape(r["name"]) if isinstance(r.get("name"), str) else None,
                     "rank": _int(r.get("rank")), "rank_24h": _int(r.get("rank_24h_ago")),
                     "mentions": _int(r.get("mentions")), "mentions_24h": _int(r.get("mentions_24h_ago")),
                     "upvotes": _int(r.get("upvotes"))})
    return {"pages": _int(payload.get("pages")), "page": _int(payload.get("current_page")), "rows": rows}


def page(n: int) -> dict:
    return parse_page(net.get_json(API.format(page=int(n)), SOURCE, timeout=20, headers={"Accept": "application/json"}))


def top(pages: int = PAGES, force: bool = False) -> dict:
    """The first `pages` pages (about 100 tickers each), cached TTL seconds: (rows by rank, ingested_at, stale)."""
    pages = max(1, min(int(pages), 9))

    def fetch():
        rows, total = [], None
        for n in range(1, pages + 1):
            d = page(n)
            rows += d["rows"]
            total = d["pages"]
            if total is not None and n >= total:
                break
        return {"rows": rows, "pages": total}

    data, ingested, stale = kvcache.cached(f"apewisdom:top:{pages}", 0 if force else TTL, fetch)
    return {**data, "ingested_at": ingested, "stale": stale}


def test() -> str:
    """Small live check for SOURCES and the canary: the first page."""
    d = page(1)
    if not d["rows"]:
        raise SourceError(SOURCE, "primeira página sem tickers / first page has no tickers")
    r = d["rows"][0]
    return f"{len(d['rows'])} tickers na página 1 de {d['pages']}; 1º {r['ticker']} com {r['mentions']} menções em 24 h"
