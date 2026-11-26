"""SEC EDGAR full-text search (public domain): the documents filed since 2001 whose text holds a phrase.

Endpoint: https://efts.sec.gov/LATEST/search-index (the JSON behind https://www.sec.gov/edgar/search). Parameters used
(checked live 2026-11-25): q ("phrase", word, -word, OR; no parentheses), forms, ciks (10 digits), sics, locationCode +
locationType=located, dateRange=custom with startdt / enddt, from (100 hits per page), sort=desc (filing date). The
answer counts every match (up to 10,000: relation "gte") and facets it by form, filer, industry (SIC) and state; it has
no snippets, so excerpts are read from the document itself (docsearch.py).

Same access rules as edgar.py: a User-Agent naming the requester (SEC_USER_AGENT), at most 10 requests / second.
"""

import hashlib
import json
import re
import time
import urllib.parse

from ..kvcache import cached
from ..net import SourceError, get_bytes
from .edgar import SOURCE, _headers

URL = "https://efts.sec.gov/LATEST/search-index"
PAGE = 100
MAX_TOTAL = 10_000
TTL = 3600
CLOSED_TTL = 7 * 86400      # a window that ended over 10 days ago: late filings no longer change it
SIC_URL = "https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list"
SIC_TTL = 30 * 86400

_DISPLAY = re.compile(r"^(.*?)\s*(?:\(([A-Z0-9.,\- ]{1,120})\)\s*)?\(CIK (\d{10})\)\s*$")


def company(display: str) -> dict:
    """"NVIDIA CORP  (NVDA)  (CIK 0001045810)" → {name, tickers, cik}."""
    m = _DISPLAY.match(display or "")
    if not m:
        return {"name": (display or "").strip(), "tickers": [], "cik": None}
    return {"name": re.sub(r"\s+", " ", m.group(1)).strip(), "cik": m.group(3),
            "tickers": [t.strip() for t in (m.group(2) or "").split(",") if t.strip()]}


def doc_url(cik: str, adsh: str, file: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/{file}"


def parse(d: dict) -> dict:
    """The answer reduced to what DS shows: {total, capped, items, facets}."""
    hits = d.get("hits") or {}
    total = hits.get("total") or {}
    items = []
    for h in hits.get("hits") or []:
        s = h.get("_source") or {}
        adsh, _, file = str(h.get("_id") or "").partition(":")
        who = [company(x) for x in s.get("display_names") or []]
        ciks = s.get("ciks") or []
        if not (adsh and file and ciks):
            continue
        main = next((w for w in who if w["cik"] == ciks[0]), who[0] if who else {"name": "", "tickers": [], "cik": ciks[0]})
        items.append({"id": f"{adsh}:{file}", "adsh": adsh, "file": file, "cik": main["cik"] or ciks[0], "company": main["name"],
                      "tickers": main["tickers"], "form": s.get("form") or "", "file_type": s.get("file_type") or "",
                      "desc": s.get("file_description") or "", "date": s.get("file_date"), "period": s.get("period_ending"),
                      "items": s.get("items") or [], "sics": s.get("sics") or [], "states": s.get("biz_states") or [],
                      "filers": len(who), "url": doc_url(ciks[0], adsh, file), "score": h.get("_score")})
    ag = d.get("aggregations") or {}
    buckets = lambda k: [{"key": b["key"], "n": b["doc_count"]} for b in (ag.get(k) or {}).get("buckets") or []]  # noqa: E731
    return {"total": int(total.get("value") or 0), "capped": total.get("relation") == "gte", "items": items,
            "facets": {"forms": buckets("form_filter"), "entities": [{**company(b["key"]), "n": b["n"]} for b in buckets("entity_filter")],
                       "sics": buckets("sic_filter"), "states": buckets("biz_states_filter")}}


def params(q: str = "", forms=(), ciks=(), sics=(), loc: str | None = None, since: str | None = None, until: str | None = None,
           offset: int = 0, sort: str = "rank") -> dict:
    p: dict = {"q": q or ""}
    if forms:
        p["forms"] = ",".join(forms)
    if ciks:
        p["ciks"] = ",".join(str(c).zfill(10) for c in ciks)
    if sics:
        p["sics"] = ",".join(str(s) for s in sics)
    if loc:
        p["locationCode"], p["locationType"] = loc, "located"
    if since or until:
        p.update(dateRange="custom", startdt=since or "2001-01-01", enddt=until or time.strftime("%Y-%m-%d"))
    if offset:
        p["from"] = int(offset)
    if sort == "date":
        p["sort"] = "desc"
    return p


def _fetch(p: dict) -> dict:
    url = f"{URL}?{urllib.parse.urlencode(p)}"
    try:
        data = get_bytes(url, SOURCE, timeout=20, headers=_headers())
    except SourceError as e:
        if e.status != 500:  # the search backend answers 500 now and then; the same request then works
            raise
        data = get_bytes(url, SOURCE, timeout=20, headers=_headers())
    try:
        d = json.loads(data)
    except ValueError:
        raise SourceError(SOURCE, "resposta inesperada da busca / unexpected search response") from None
    if not isinstance(d, dict) or "hits" not in d:
        raise SourceError(SOURCE, "resposta inesperada da busca / unexpected search response")
    return parse(d)


def search(ttl: float = TTL, **kw) -> tuple[dict, str, bool]:
    """(parsed page, ingested_at, stale); the same search is asked of the SEC once an hour."""
    p = params(**kw)
    key = "fts:" + hashlib.sha1(json.dumps(p, sort_keys=True).encode()).hexdigest()
    _headers()  # no contact set: say so instead of serving a copy fetched under another profile
    return cached(key, ttl, lambda: _fetch(p))


def count(ttl: float = TTL, **kw) -> tuple[int, bool]:
    """(documents that match, capped at 10,000?): only the number is kept, not the page."""
    p = params(**kw)
    key = "ftsn:" + hashlib.sha1(json.dumps(p, sort_keys=True).encode()).hexdigest()
    _headers()

    def fetch():
        d = _fetch(p)
        return {"total": d["total"], "capped": d["capped"]}
    data, _, _ = cached(key, ttl, fetch)
    return data["total"], data["capped"]


def parse_sics(page: str) -> dict[str, str]:
    """{code: industry title} of the SEC's SIC list page (one table: code | office | title)."""
    out = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.I | re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.I | re.S)]
        if len(cells) >= 3 and re.fullmatch(r"\d{3,4}", cells[0]):
            out[cells[0].zfill(4) if len(cells[0]) < 4 else cells[0]] = cells[2].replace("&amp;", "&").title()
    return out


def sic_names() -> dict[str, str]:
    """Industry names by SIC code, re-read monthly; {} when the page cannot be read (the code is shown instead)."""
    def fetch():
        out = parse_sics(get_bytes(SIC_URL, SOURCE, timeout=20, headers=_headers()).decode("utf-8", "replace"))
        if not out:
            raise SourceError(SOURCE, "lista de códigos SIC ilegível / SIC code list unreadable")
        return out
    try:
        return cached("fts:sic-names", SIC_TTL, fetch)[0]
    except SourceError:
        return {}
