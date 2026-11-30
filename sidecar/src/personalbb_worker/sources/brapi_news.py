"""brapi v2 news, earnings and equity screening requests."""
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from .. import brapifirst, config
from .brapi_pro import _get

NEWS = "eventTypes sentiment minImportance from to limit cursor includeArticle".split()
EARNINGS = "symbols cnpjs from to types status dateStatus updatedSince page limit".split()
SCREEN = "search type subType sector subsector sortBy sortOrder page limit".split()
RANGES = (
    "lastPrice changePercent volume marketCap trailingPE priceToBook enterpriseToEbitda enterpriseToRevenue "
    "pegRatio earningsPerShare bookValuePerShare netMargin enterpriseValue fiftyTwoWeekChange dividendYield "
    "returnOnEquity returnOnAssets grossMargin ebitdaMargin operatingMargin debtToEquity netDebtToEbitda "
    "currentRatio quickRatio revenueGrowth earningsGrowth revenueGrowthAnnual earningsGrowthAnnual "
    "totalRevenue ebitda freeCashflow totalDebt totalCash"
).split()
SCREEN += [field + bound for field in RANGES for bound in ("Min", "Max")]


# Worker-side cache per (route, parameters): SECTOR, MMAP and EQS page through the screener (up to 20 requests) on
# every open, DES/W ask news and earnings per ticker — the same answer within these windows costs no brapi quota.
CACHE_TTL = {"stocks/screener": 3600, "stocks/earnings-calendar": 6 * 3600, "news": 600}


def request(path, q, fields):
    params = {key: q[key] for key in fields if q.get(key) not in (None, "")}
    ttl = CACHE_TTL.get(path if not path.startswith("news/") else "news")
    if not ttl or config.MODE == "fixtures":
        return _get("v2/" + path, params, "brapi")
    from .. import kvcache
    key = "brapiv2:" + path + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
    data, _, _ = kvcache.cached(key, ttl, lambda: _get("v2/" + path, params, "brapi"))
    return data


def public_scope(q, groups=()):
    return (str(q.get("scope") or "").lower() not in ("portfolio", "carteira")
            and all(str(q.get(k) or "").strip().upper() not in ("PORT", "CARTEIRA")
                    for k in ("ticker", "tickers", "symbols")))


def news(q):
    tickers = q.get("tickers") or q.get("ticker")
    if tickers and not q.get("tickers"):
        q = {**q, "tickers": tickers}
    portfolio = not public_scope(q)
    if portfolio:
        holdings, _ = brapifirst.scope_tickers(q)
        tickers = ",".join(holdings)
    params = {**q, "tickers": tickers, "limit": min(100, max(1, int(q.get("limit") or 60)))}
    if not params.get("from") and q.get("hours"):
        params["from"] = (datetime.now(timezone.utc) - timedelta(hours=int(q["hours"]))).isoformat()
    if portfolio and len(holdings) > 20:
        if q.get("cursor"):
            raise ValueError("cursor indisponivel para carteiras com mais de 20 ativos")
        pages = [request("news", {**params, "tickers": ",".join(holdings[i:i + 20])}, [*NEWS, "tickers"])
                 for i in range(0, len(holdings), 20)]
        unique = {r["id"]: r for page in pages for r in page["results"]}
        results = sorted(unique.values(), key=lambda r: (r.get("importance") or 0, r["publishedAt"]), reverse=True)
        data = {**pages[0], "results": results[:params["limit"]], "nextCursor": None}
    else:
        data = request("news" if tickers else "news/market", params, [*NEWS, "tickers"])
    groups = []
    for row in data["results"]:
        sources = row.get("sources") or []
        outlet = sources[0].get("name") if sources else "brapi"
        tickers = list(dict.fromkeys(t for asset in row.get("assets") or []
                                    for t in (asset.get("tickers") or [asset.get("ticker")]) if t))
        groups.append({**row, "key": row["id"], "brapi_id": row["id"], "source": "brapi",
                       "publisher": outlet, "code": outlet, "kind": "press", "group": "press",
                       "summary": row.get("summary") or row.get("description"),
                       "published_at": row["publishedAt"], "collected_at": row["publishedAt"], "latest": row["publishedAt"], "lang": "pt",
                       "tickers": tickers, "topics": row.get("topics") or [], "cats": [], "regions": ["BR"],
                       "others": [{"publisher": s["name"], "title": s["title"], "url": s["url"]}
                                  for s in sources[1:]], "outlets": len(sources)})
    if portfolio:
        groups.sort(key=lambda row: row.get("importance") or 0, reverse=True)
    items = [{**g, "subject": g["title"], "link": g.get("url"), "time": g["published_at"],
              "delivered": g["published_at"][:10], "ticker": next(iter(g["tickers"]), None),
              "src": g["publisher"]} for g in groups]
    return {**data, "groups": groups, "items": items, "total_groups": len(groups), "topics": [],
            "meta": {"source": "brapi"}}


def detail(q, story_id):
    return brapifirst.prefer(lambda: request("news/" + quote(story_id, safe=""), {}, ()),
                             None, what="news detail")


def screen(q):
    params = dict(q)
    holdings = None
    if not public_scope(q):
        holdings = set(brapifirst.scope_tickers(q)[0])
    if holdings is None:
        return request("stocks/screener", params, SCREEN)
    # The provider has no symbols filter. Filter the complete result before local pagination.
    page, limit = int(q.get("page") or 1), int(q.get("limit") or 50)
    params.update(page=1, limit=100)
    if page < 1 or not 1 <= limit <= 100:
        raise ValueError("page >= 1 e limit entre 1 e 100")
    rows = []
    while True:
        result = request("stocks/screener", params, SCREEN)
        rows.extend(r for r in result["results"] if r.get("symbol") in holdings)
        if len(rows) >= len(holdings) or not result["pagination"]["hasMore"]:
            break
        params["page"] += 1
    start = (page - 1) * limit
    return {**result, "results": rows[start:start + limit],
            "pagination": {"page": page, "limit": limit, "total": len(rows), "hasMore": start + limit < len(rows)}}
