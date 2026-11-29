"""TradingView stock screener (scanner.tradingview.com/<market>/scan; unofficial — personal use only, never
redistributed).

POST {"columns": [...], "filter": [{"left", "operation", "right"}], "sort": {"sortBy", "sortOrder"}, "range": [a, b],
"markets": [...], "price_conversion": {"to_currency": "usd"}} answers {"totalCount": n, "data": [{"s": "NASDAQ:AAPL",
"d": [values in column order]}]}. One market per path (america, brazil, germany, uk, japan…); "global" takes a list
of markets. price_conversion turns the money fundamentals (market cap, revenue, FCF) into US$ — for the filters too —
while prices stay in the listing currency. An unknown column comes back as null and an unknown filter field simply
matches nothing, so changes to the endpoint are detected from the answer's shape and from columns that are null on
every row.
"""

from ..net import SourceError, post_json

SOURCE = "TradingView Screener"
URL = "https://www.tradingview.com/screener/"
API = "https://scanner.tradingview.com/{market}/scan"
HEADERS = {"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"}
# Equity markets (path names). "global" scans several at once (GLOBAL_MARKETS).
MARKETS = ("america", "brazil", "canada", "mexico", "argentina", "chile", "uk", "germany", "france", "italy", "spain",
           "netherlands", "belgium", "portugal", "ireland", "switzerland", "austria", "sweden", "norway", "denmark", "finland",
           "poland", "turkey", "israel", "ksa", "rsa", "japan", "china", "hongkong", "taiwan", "korea", "india", "singapore",
           "indonesia", "malaysia", "thailand", "australia", "newzealand")
GLOBAL_MARKETS = ("america", "canada", "brazil", "mexico", "uk", "germany", "france", "netherlands", "switzerland", "italy",
                  "spain", "sweden", "japan", "china", "hongkong", "taiwan", "korea", "india", "australia")
OPERATIONS = ("greater", "egreater", "less", "eless", "equal", "nequal", "in_range", "not_in_range", "match")


def body(columns: list[str], filters: list[dict], sort: str | None, desc: bool, limit: int, market: str,
         usd: bool = True, symbols: dict | None = None, markets: list[str] | None = None) -> dict:
    """symbols: {"symbolset": ["SYML:SP;SPX"]} restricts the scan to an index's members, {"tickers": [...]} to a list.
    markets overrides the markets list ([] sends none: with "global" and a ticker list, index symbols such as
    TVC:SX5E are found only that way)."""
    b = {"columns": columns, "filter": filters, "options": {"lang": "en"}, "range": [0, limit]}
    if markets is None:
        b["markets"] = list(GLOBAL_MARKETS) if market == "global" else [market]
    elif markets:
        b["markets"] = list(markets)
    if sort:
        b["sort"] = {"sortBy": sort, "sortOrder": "desc" if desc else "asc"}
    if usd:
        b["price_conversion"] = {"to_currency": "usd"}
    if symbols:
        b["symbols"] = symbols
    return b


def parse(payload, columns: list[str]) -> tuple[int, list[dict]]:
    """(totalCount, rows as {"symbol": "NASDAQ:AAPL", <column>: value}); SourceError when the shape changed."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise SourceError(SOURCE, "formato da resposta do screener mudou (sem 'data') / screener response format changed (no 'data')")
    rows = []
    for item in payload["data"]:
        d = item.get("d") if isinstance(item, dict) else None
        if not isinstance(d, list) or not isinstance(item.get("s"), str) or len(d) != len(columns):
            raise SourceError(SOURCE, "formato da resposta do screener mudou (linhas sem 's'/'d' ou com nº de colunas diferente) / screener response format changed (rows without 's'/'d' or with a different number of columns)")
        rows.append({"symbol": item["s"], **dict(zip(columns, d))})
    total = payload.get("totalCount")
    return (int(total) if isinstance(total, (int, float)) else len(rows)), rows


def scan(market: str, columns: list[str], filters: list[dict], sort: str | None = None, desc: bool = True,
         limit: int = 100, usd: bool = True, symbols: dict | None = None,
         markets: list[str] | None = None) -> tuple[int, list[dict]]:
    if market != "global" and market not in MARKETS:
        raise ValueError(f"mercado desconhecido: {market} / unknown market: {market}")
    try:
        payload = post_json(API.format(market=market), body(columns, filters, sort, desc, limit, market, usd, symbols, markets), SOURCE,
                            timeout=30, headers=HEADERS, idempotent=True)
    except SourceError as e:
        if e.status in (400, 404, 422):
            why = f": {e.detail}" if e.detail else ""
            raise SourceError(SOURCE, f"consulta recusada (HTTP {e.status}){why} — o endpoint pode ter mudado / query rejected (HTTP {e.status}){why} — the endpoint may have changed", e.status) from e
        raise
    return parse(payload, columns)
