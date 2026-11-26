"""Live FX quotes from the few places that publish a real bid and ask without a key (checked 2026-11-25).

TradingView forex scanner (unofficial; personal use only, never redistributed): POST scanner.tradingview.com/forex/scan,
one row per broker feed of a pair (29 for EURUSD) with bid, ask and last. Some feeds give only the last; the scanner does
not say when each quote was made, so the time shown is the time of our query. For non-deliverable currencies most of
these feeds are rolling CFDs priced off the forward, not the onshore spot: fxquotes.py compares every feed with a
reference and marks those that are away from it.

Swissquote public quotes: forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/EUR/USD — best bid and offer
per platform and per spread profile (standard, premium, prime, elite), each with a millisecond timestamp.

Kraken spot FX order books (api.kraken.com Ticker): best bid and ask with their size, and the last trade.

NBP (National Bank of Poland) table C: official buying and selling rates of the złoty, published each business day.

Federal Reserve H.10 noon buying rates through FRED's keyless CSV (fredgraph.csv), and the US Treasury quarterly
reporting rates of exchange (fiscaldata.treasury.gov).
"""

import csv
import io
import urllib.parse
from datetime import date, timedelta

from ..net import SourceError, get_bytes, get_json, post_json
from . import tradingview_scanner as tv

TV, SWQ, KRAKEN, NBP, H10, TREASURY = "TradingView Screener", "Swissquote", "Kraken", "NBP", "FRED", "US Treasury"
TV_URL = "https://scanner.tradingview.com/forex/scan"
SWQ_URL = "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/{b}/{q}"
SWQ_PAGE = "https://www.swissquote.com/en/private/trade/products/forex"
KRAKEN_URL = "https://api.kraken.com/0/public/Ticker?pair={p}"
KRAKEN_PAIRS = {"AUDJPY", "AUDUSD", "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "USDCHF", "EURUSD", "GBPUSD", "USDCAD", "USDJPY"}
NBP_URL = "https://api.nbp.pl/api/exchangerates/tables/c/{d}?format=json"
H10_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={since}"
# FRED ids of the H.10 noon rates; True = the series is dollars per unit of the currency.
H10_IDS = {"EUR": ("DEXUSEU", True), "GBP": ("DEXUSUK", True), "AUD": ("DEXUSAL", True), "NZD": ("DEXUSNZ", True), "JPY": ("DEXJPUS", False),
           "CAD": ("DEXCAUS", False), "CHF": ("DEXSZUS", False), "SEK": ("DEXSDUS", False), "NOK": ("DEXNOUS", False), "DKK": ("DEXDNUS", False),
           "CNY": ("DEXCHUS", False), "HKD": ("DEXHKUS", False), "INR": ("DEXINUS", False), "KRW": ("DEXKOUS", False), "SGD": ("DEXSIUS", False),
           "TWD": ("DEXTAUS", False), "THB": ("DEXTHUS", False), "MYR": ("DEXMAUS", False), "BRL": ("DEXBZUS", False), "MXN": ("DEXMXUS", False),
           "ZAR": ("DEXSFUS", False)}
TREASURY_URL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/rates_of_exchange"
TREASURY_NAMES = {"EUR": "Euro Zone-Euro", "GBP": "United Kingdom-Pound", "AUD": "Australia-Dollar", "NZD": "New Zealand-Dollar", "JPY": "Japan-Yen",
                  "CAD": "Canada-Dollar", "CHF": "Switzerland-Franc", "SEK": "Sweden-Krona", "NOK": "Norway-Krone", "DKK": "Denmark-Krone",
                  "CNY": "China-Renminbi", "HKD": "Hong Kong-Dollar", "INR": "India-Rupee", "KRW": "Korea-Won", "SGD": "Singapore-Dollar",
                  "TWD": "Taiwan-Dollar", "THB": "Thailand-Baht", "IDR": "Indonesia-Rupiah", "MYR": "Malaysia-Ringgit", "PHP": "Philippines-Peso",
                  "PLN": "Poland-Zloty", "HUF": "Hungary-Forint", "CZK": "Czech Republic-Koruna", "RON": "Romania-New Leu", "TRY": "Turkey-New Lira",
                  "ZAR": "South Africa-Rand", "ILS": "Israel-Shekel", "SAR": "Saudi Arabia-Riyal", "AED": "United Arab Emirates-Dirham",
                  "BRL": "Brazil-Real", "MXN": "Mexico-Peso", "CLP": "Chile-Peso", "COP": "Colombia-Peso", "ARS": "Argentina-Peso"}
# Names of the feeds as the scanner codes them; an unknown code shows as it is.
BROKERS = {"OANDA": "OANDA", "SAXO": "Saxo Bank", "FOREXCOM": "FOREX.com", "FX": "FXCM", "FX_IDC": "ICE Data Services (IDC)", "IG": "IG", "IBKR": "Interactive Brokers",
           "PEPPERSTONE": "Pepperstone", "CAPITALCOM": "Capital.com", "VELOCITY": "Velocity Trade", "ICMARKETS": "IC Markets", "EIGHTCAP": "Eightcap",
           "BLACKBULL": "BlackBull Markets", "THINKMARKETS": "ThinkMarkets", "PHILLIPNOVA": "Phillip Nova", "SKILLING": "Skilling", "EASYMARKETS": "easyMarkets",
           "FPMARKETS": "FP Markets", "SPREADEX": "Spreadex", "WHSELFINVEST": "WH SelfInvest", "GBEBROKERS": "GBE Brokers", "VANTAGE": "Vantage",
           "ACTIVTRADES": "ActivTrades", "FUSIONMARKETS": "Fusion Markets", "CMCMARKETS": "CMC Markets", "SWISSQUOTE": "Swissquote", "TICKMILL": "Tickmill",
           "FXOPEN": "FXOpen", "MARKETSCOM": "markets.com", "CITYINDEX": "City Index", "TRADENATION": "Trade Nation", "OSMANLIFX": "OsmanliFX"}
_COLUMNS = ["name", "exchange", "bid", "ask", "close", "description"]


def _pos(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0 else None


def parse_tv(payload, pair: str) -> list[dict]:
    _, rows = tv.parse(payload, _COLUMNS)
    out = []
    for r in rows:
        if r.get("name") != pair:
            continue
        code = str(r.get("exchange") or r["symbol"].split(":")[0])
        bid, ask, last = _pos(r.get("bid")), _pos(r.get("ask")), _pos(r.get("close"))
        if bid and ask and ask < bid:
            bid = ask = None  # a crossed quote is not a quote
        if bid or ask or last:
            out.append({"code": code, "name": BROKERS.get(code, code), "bid": bid, "ask": ask, "last": last,
                        "url": f"https://www.tradingview.com/symbols/{pair}/?exchange={urllib.parse.quote(code)}"})
    return out


def tradingview(pair: str) -> list[dict]:
    body = {"columns": _COLUMNS, "filter": [{"left": "name", "operation": "equal", "right": pair}], "options": {"lang": "en"}, "range": [0, 80]}
    return parse_tv(post_json(TV_URL, body, TV, timeout=15, headers=tv.HEADERS, idempotent=True), pair)


def parse_swissquote(payload) -> list[dict]:
    """The tightest platform's profiles: [{"profile", "bid", "ask", "ts"}], widest first."""
    best: dict[str, dict] = {}
    for p in payload if isinstance(payload, list) else []:
        for s in p.get("spreadProfilePrices") or []:
            bid, ask = _pos(s.get("bid")), _pos(s.get("ask"))
            name = str(s.get("spreadProfile") or "")
            if not (bid and ask and name) or ask < bid:
                continue
            if name not in best or ask - bid < best[name]["ask"] - best[name]["bid"]:
                best[name] = {"profile": name, "bid": bid, "ask": ask, "ts": p.get("ts"), "platform": (p.get("topo") or {}).get("platform")}
    order = {"standard": 0, "premium": 1, "prime": 2, "elite": 3}
    return sorted(best.values(), key=lambda x: order.get(x["profile"], 9))


def swissquote(base: str, quote: str) -> list[dict]:
    try:
        return parse_swissquote(get_json(SWQ_URL.format(b=base, q=quote), SWQ, timeout=15))
    except SourceError as e:
        if e.status in (400, 404):  # the pair is not in the feed
            return []
        raise


def parse_kraken(payload) -> dict | None:
    if not isinstance(payload, dict) or payload.get("error"):
        raise SourceError(KRAKEN, "; ".join(map(str, (payload or {}).get("error") or ["resposta inesperada / unexpected answer"])))
    t = next(iter((payload.get("result") or {}).values()), None)
    if not t:
        return None
    bid, ask, last = float(t["b"][0]), float(t["a"][0]), float(t["c"][0])
    return {"bid": bid, "ask": ask, "last": last, "bid_size": float(t["b"][2]), "ask_size": float(t["a"][2]), "volume": float(t["v"][1])}


def kraken(pair: str) -> dict | None:
    return parse_kraken(get_json(KRAKEN_URL.format(p=pair), KRAKEN, timeout=15)) if pair in KRAKEN_PAIRS else None


def parse_nbp(payload) -> dict:
    t = payload[0]
    return {"date": t.get("effectiveDate") or t.get("tradingDate"), "no": t.get("no"), "rates": {r["code"]: (float(r["bid"]), float(r["ask"])) for r in t["rates"]}}


def nbp(d: date | None = None) -> dict | None:
    """Table C: złoty per unit of currency, (buying, selling)."""
    try:
        return parse_nbp(get_json(NBP_URL.format(d=d.isoformat() if d else "last"), NBP, timeout=20))
    except SourceError as e:
        if e.status == 404:
            return None
        raise


def parse_h10(text: str) -> list[tuple[str, float]]:
    out = []
    for r in list(csv.reader(io.StringIO(text)))[1:]:
        if len(r) >= 2 and r[1] not in ("", "."):
            out.append((r[0], float(r[1])))
    return out


def h10(ccy: str, upto: date | None = None) -> dict | None:
    """Last noon buying rate of a currency as dollars per unit: {"date", "usd", "id"}."""
    if ccy not in H10_IDS:
        return None
    sid, usd_per = H10_IDS[ccy]
    end = upto or date.today()
    obs = [o for o in parse_h10(get_bytes(H10_URL.format(id=sid, since=(end - timedelta(days=30)).isoformat()), H10, timeout=20).decode("utf-8", "replace"))
           if o[0] <= end.isoformat()]
    if not obs:
        return None
    d, x = obs[-1]
    return {"date": d, "usd": x if usd_per else 1 / x, "id": sid}


def parse_treasury(payload) -> dict[str, dict]:
    """{ccy: {"date", "rate"}} — units of the currency per dollar, the newest record of each."""
    by = {v: k for k, v in TREASURY_NAMES.items()}
    out: dict[str, dict] = {}
    for r in payload.get("data") or []:
        c = by.get(r.get("country_currency_desc"))
        if c and (c not in out or r["record_date"] > out[c]["date"]):
            out[c] = {"date": r["record_date"], "rate": float(r["exchange_rate"])}
    return out


def treasury(upto: date) -> dict[str, dict]:
    q = urllib.parse.urlencode({"fields": "record_date,country_currency_desc,exchange_rate", "page[size]": 900, "sort": "-record_date",
                                "filter": f"record_date:lte:{upto.isoformat()},record_date:gte:{(upto - timedelta(days=200)).isoformat()}"})
    return parse_treasury(get_json(f"{TREASURY_URL}?{q}", TREASURY, timeout=30))
