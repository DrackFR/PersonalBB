"""Yahoo Finance's unofficial chart and search endpoints (no key) — personal use only.

Yahoo has no official public API: query1.finance.yahoo.com is what its own web pages call, it may change or
start asking for a cookie/crumb at any time, and Yahoo's terms restrict automated and non-personal use. The
data stays local and everything is labelled LABEL. It answers only with a browser-like User-Agent; HTTP 429
(rate limit) is retried by net and then raised as SourceError.

chart (v8): /v8/finance/chart/<symbol>?period1=&period2=&interval=1d&events=div,splits
  - timestamps are the session open (or the exchange's midnight for FX/futures/crypto); the trading date is
    taken in exchange-local time from meta.gmtoffset. gmtoffset is today's offset, so a midnight-stamped bar
    from the other side of a DST change lands at 23:00 the previous day: local times from 22:00 on are moved
    to the next day (no daily bar is stamped that late).
  - "close" is split-adjusted (not dividend-adjusted); "adjclose" is split- and dividend-adjusted.
  - events: dividends {ts: {amount, date}} (date = ex-date), splits {ts: {numerator, denominator}}.
search (v1): /v1/finance/search?q= (no crumb today; any failure degrades to []).
quoteSummary (v10, EEG): /v10/finance/quoteSummary/<symbol>?modules=…&crumb= — the analysts' consensus (earningsTrend:
  EPS now and 7/30/60/90 days ago per period 0q/+1q/0y/+1y, revenue now; earnings: the last four quarters' actual vs
  estimate with report dates; defaultKeyStatistics: fiscal year end). Unlike chart, it needs a session: the A3 cookie
  that fc.yahoo.com sets (on its 404 answer) and a crumb from /v1/test/getcrumb sent with that cookie. Both are kept in
  memory only (CRUMB_TTL) and fetched again after a 401. Nothing about the user is sent: the cookie is anonymous.

SERIES ids (prefix YF:): the Yahoo symbol, case-insensitive. Symbols with ^ or = are outside CALC's id
alphabet ([A-Za-z0-9_.]), so these aliases are accepted everywhere: IDX_N225 -> ^N225, and any other "_" -> "="
(EURUSD_X -> EURUSD=X, ES_F -> ES=F, BRL_X -> BRL=X). Yahoo symbols never contain "_", so this is lossless.
"""

import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from .. import kvcache, net
from ..net import SourceError, get_json, now_iso

SOURCE = "Yahoo Finance"  # net stats / connector key
LABEL = "Yahoo Finance (não oficial, uso pessoal)"  # what panels show
PREFIX = "YF"
BASE = "https://query1.finance.yahoo.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36")
HIST_TTL = 6 * 3600     # the multi-year window
RECENT_TTL = 15 * 60    # the last few sessions (latest bar, quote)
SEARCH_TTL = 24 * 3600
SUMMARY_TTL = 6 * 3600  # consensus moves at most daily; EEG keeps its own daily snapshots
CRUMB_TTL = 3600
COOKIE_URL = "https://fc.yahoo.com/"
EXAMPLES = [
    ("YF:^N225", "Nikkei 225 (alias YF:IDX_N225)"),
    ("YF:SAP.DE", "SAP (Xetra, EUR)"),
    ("YF:EURUSD=X", "EUR/USD (alias YF:EURUSD_X)"),
    ("YF:ES=F", "S&P 500 E-mini, contrato contínuo (alias YF:ES_F)"),
]

net.MIN_INTERVAL.setdefault(SOURCE, 0.3)

# Yahoo exchange suffix -> short exchange name (search chip). A symbol ending in one of these ("SAP.DE", "7203.T",
# "HSBA.L") opens from Yahoo with no ".YF" typed; so do indices ("^N225") and Yahoo FX/futures ("EURUSD=X", "ES=F").
# Keep in step with YAHOO_SUFFIXES in apps/desktop/src/command.ts (test_market_sources checks both lists match).
# ".SA" (B3) is listed for search labels only: the UI and is_symbol() send B3 shapes ("PETR4.SA") to the native B3 path.
SUFFIXES = {
    # Americas
    "TO": "TSX", "V": "TSX-V", "NE": "Cboe CA", "CN": "CSE", "MX": "BMV", "BA": "BYMA", "SN": "Santiago", "SA": "B3",
    # Europe
    "L": "LSE", "IL": "LSE IOB", "DE": "Xetra", "F": "Frankfurt", "BE": "Berlim", "DU": "Düsseldorf", "HM": "Hamburgo",
    "HA": "Hannover", "MU": "Munique", "SG": "Stuttgart", "PA": "Euronext Paris", "AS": "Euronext Amsterdã",
    "BR": "Euronext Bruxelas", "LS": "Euronext Lisboa", "IR": "Euronext Dublin", "MI": "Borsa Italiana", "MC": "BME",
    "SW": "SIX", "VI": "Viena", "ST": "Nasdaq Estocolmo", "OL": "Oslo", "CO": "Nasdaq Copenhague",
    "HE": "Nasdaq Helsinque", "IC": "Nasdaq Islândia", "TL": "Tallinn", "RG": "Riga", "VS": "Vilnius", "AT": "Atenas",
    "WA": "Varsóvia", "PR": "Praga", "BD": "Budapeste", "RO": "Bucareste", "IS": "Borsa Istanbul",
    # Asia-Pacific
    "T": "Tóquio", "HK": "HKEX", "SS": "Xangai", "SZ": "Shenzhen", "KS": "KRX", "KQ": "KOSDAQ", "TW": "TWSE",
    "TWO": "TPEx", "SI": "SGX", "AX": "ASX", "NZ": "NZX", "NS": "NSE Índia", "BO": "BSE Índia", "JK": "IDX Jacarta",
    "KL": "Bursa Malásia", "BK": "SET Tailândia",
    # Middle East / Africa
    "TA": "TASE", "JO": "JSE", "SR": "Tadawul", "QA": "Qatar", "KW": "Boursa Kuwait", "CA": "EGX Cairo",
}
_B3_SHAPE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")  # PETR4, TAEE11, BOVA11


def b3_of(symbol: str) -> str | None:
    """'PETR4.SA' -> 'PETR4' (B3 has a native, better source here); None for anything else."""
    s = symbol.strip().upper()
    base, dot, sfx = s.rpartition(".")
    return base if dot and sfx == "SA" and _B3_SHAPE.match(base) else None


def is_symbol(raw: str) -> bool:
    """True when `raw` is unmistakably a Yahoo symbol: an exchange suffix (SAP.DE), the escaped index form (IDX_N225)
    or Yahoo's FX/futures form (EURUSD=X, ES=F). B3 shapes with .SA are left to the native B3 path, and bare "^…"
    indices too: ^BVSP, ^GSPC and the B3 sector indices already open through brapi ("^N225.YF" picks Yahoo)."""
    s = raw.strip().upper()
    if not s or " " in s or b3_of(s):
        return False
    if s.startswith("IDX_") and len(s) > 4:
        return True
    if re.fullmatch(r"[A-Z0-9.\-]+[=_][XF]", s):
        return True
    base, dot, sfx = s.rpartition(".")
    return bool(dot and base and sfx in SUFFIXES and re.fullmatch(r"[A-Z0-9][A-Z0-9&\-]*", base))


def exchange_of(symbol: str) -> str:
    """Short exchange / kind label for a Yahoo symbol (search chip)."""
    s = unescape(symbol)
    if s.startswith("^"):
        return "Índice"
    if s.endswith("=X"):
        return "Câmbio"
    if s.endswith("=F"):
        return "Futuro"
    sfx = s.rpartition(".")[2] if "." in s else ""
    return SUFFIXES.get(sfx, "US" if "." not in s else "")


def _headers() -> dict:
    return {"User-Agent": UA, "Accept": "application/json"}


def unescape(code: str) -> str:
    """CALC-safe alias -> Yahoo symbol: IDX_N225 -> ^N225, EURUSD_X -> EURUSD=X; a real symbol passes through."""
    s = code.strip().upper()
    if s.startswith("IDX_"):
        s = "^" + s[4:]
    return s.replace("_", "=")


def escape(symbol: str) -> str:
    """Yahoo symbol -> CALC-safe alias (inverse of unescape)."""
    s = symbol.strip().upper()
    if s.startswith("^"):
        s = "IDX_" + s[1:]
    return s.replace("=", "_")


def _get(path: str, params: dict, symbol: str):
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    try:
        return get_json(url, SOURCE, headers=_headers())
    except SourceError as e:
        if e.status == 429:
            err = SourceError(SOURCE, "limite de requisições do Yahoo (HTTP 429) — tente de novo em alguns minutos / Yahoo rate limit (HTTP 429) — try again in a few minutes", 429)
            err.retry_after = e.retry_after
            raise err from e
        if e.status == 404:
            raise SourceError(SOURCE, f"{symbol}: símbolo não encontrado no Yahoo / {symbol}: symbol not found on Yahoo", 404) from e
        raise


def _local_date(ts: int, gmtoffset: int) -> str:
    local = datetime.fromtimestamp(ts + gmtoffset, timezone.utc)
    if local.hour >= 22:  # midnight bar seen through the other side of a DST change
        local += timedelta(hours=3)
    return local.date().isoformat()


def _num(v):
    return None if v is None else float(v)


def parse_chart(d: dict, symbol: str) -> dict:
    """chart payload -> {"bars": [(date, o, h, l, c, v, adj_close)], "dividends": [(ex_date, amount)],
    "splits": [(date, factor)], "meta": {...}}. Rows without a close (holidays) are dropped; when Yahoo repeats
    a date (the live bar next to the session bar) the last one wins. A null row for the meta's own session
    (Tokyo lists today like that while trading) is filled from the meta's price and day high/low/volume."""
    chart = (d or {}).get("chart") or {}
    if chart.get("error"):
        e = chart["error"]
        raise SourceError(SOURCE, f"{symbol}: {e.get('description') or e.get('code') or e}"[:300])
    res = (chart.get("result") or [None])[0]
    if not res:
        raise SourceError(SOURCE, f"{symbol}: resposta sem dados / {symbol}: response has no data")
    m = res.get("meta") or {}
    off = int(m.get("gmtoffset") or 0)
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    adj = (((res.get("indicators") or {}).get("adjclose") or [{}])[0]).get("adjclose") or []
    bars, opens = {}, {}
    for i, t in enumerate(ts):
        def col(name, i=i):
            arr = q.get(name) or []
            return _num(arr[i]) if i < len(arr) else None
        day = _local_date(int(t), off)
        close = col("close")
        if close is None:
            opens[day] = col("open")
            continue
        a = _num(adj[i]) if i < len(adj) else None
        bars[day] = (day, col("open"), col("high"), col("low"), close, col("volume"), a if a is not None else close)
    rmt, price = m.get("regularMarketTime"), _num(m.get("regularMarketPrice"))
    if rmt and price is not None:
        # Tokyo (and others) list today's session with null OHLC while the meta already has its price: the
        # session's bar comes from the meta (last price as close, day high/low/volume so far).
        today = _local_date(int(rmt), off)
        if today in opens and today not in bars and (not bars or today > max(bars)):
            bars[today] = (today, opens[today], _num(m.get("regularMarketDayHigh")), _num(m.get("regularMarketDayLow")),
                           price, _num(m.get("regularMarketVolume")), price)
    ev = res.get("events") or {}
    divs = sorted({_local_date(int(x["date"]), off): float(x["amount"])
                   for x in (ev.get("dividends") or {}).values() if x.get("amount") is not None}.items())
    splits = sorted({_local_date(int(x["date"]), off): float(x["numerator"]) / float(x["denominator"])
                     for x in (ev.get("splits") or {}).values() if x.get("denominator")}.items())
    meta = {"symbol": m.get("symbol") or symbol, "currency": m.get("currency"), "exchange": m.get("exchangeName"),
            "exchange_name": m.get("fullExchangeName"), "timezone": m.get("exchangeTimezoneName"), "gmtoffset": off,
            "instrument_type": m.get("instrumentType"), "long_name": m.get("longName"), "short_name": m.get("shortName"),
            "name": m.get("longName") or m.get("shortName") or symbol,
            "price": price,
            "price_time": datetime.fromtimestamp(rmt, timezone.utc).isoformat(timespec="seconds") if rmt else None,
            "price_date": _local_date(int(rmt), off) if rmt else None,
            "prev_close": _num(m.get("chartPreviousClose") if m.get("previousClose") is None else m.get("previousClose")),
            "day_high": _num(m.get("regularMarketDayHigh")), "day_low": _num(m.get("regularMarketDayLow")),
            "volume": _num(m.get("regularMarketVolume")),
            "high52": _num(m.get("fiftyTwoWeekHigh")), "low52": _num(m.get("fiftyTwoWeekLow"))}
    return {"bars": [bars[k] for k in sorted(bars)], "dividends": divs, "splits": splits, "meta": meta}


def _epoch(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def _chart(symbol: str, params: dict) -> dict:
    return parse_chart(_get(f"/v8/finance/chart/{urllib.parse.quote(symbol, safe='')}",
                            {**params, "interval": "1d", "events": "div,splits", "includeAdjustedClose": "true"},
                            symbol), symbol)


def _recent(symbol: str) -> tuple[dict, str, bool]:
    return kvcache.cached(f"yf:recent:{symbol}", RECENT_TTL, lambda: _chart(symbol, {"range": "5d"}))


# Intraday: Yahoo keeps 1m bars for the last ~7 days and 2m–90m bars for the last 60 days; 1h goes back two years.
INTRADAY = {"1m": "1m", "2m": "2m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "60m", "90m": "90m"}
_INTRADAY_RANGE = {86400: "1d", 5 * 86400: "5d", 31 * 86400: "1mo", 92 * 86400: "3mo"}
_INTRADAY_MAX_DAYS = {"1m": 7, "2m": 60, "5m": 60, "15m": 60, "30m": 60, "90m": 60}


def parse_intraday(d: dict, symbol: str) -> list[dict]:
    """chart payload at an intraday interval -> [{time (Unix s, UTC), open, high, low, close, volume}], oldest first;
    rows without a close (gaps, the auction minutes some venues leave empty) are dropped."""
    chart = (d or {}).get("chart") or {}
    if chart.get("error"):
        e = chart["error"]
        raise SourceError(SOURCE, f"{symbol}: {e.get('description') or e.get('code') or e}"[:300])
    res = (chart.get("result") or [None])[0]
    if not res:
        raise SourceError(SOURCE, f"{symbol}: resposta sem dados / {symbol}: response has no data")
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    out = {}
    for i, t in enumerate(res.get("timestamp") or []):
        def col(name, i=i):
            arr = q.get(name) or []
            return _num(arr[i]) if i < len(arr) else None
        if (c := col("close")) is None:
            continue
        out[int(t)] = {"time": int(t), "open": col("open"), "high": col("high"), "low": col("low"), "close": c,
                       "volume": col("volume")}
    return [out[t] for t in sorted(out)]


def intraday(symbol: str, interval: str, seconds: int) -> list[dict]:
    """Intraday bars for any Yahoo symbol (SAP.DE, PPT.AX, 7203.T, ^N225, EURUSD=X…): the regular session only.
    1d / 5d are the last 1 / 5 sessions (Yahoo's own ranges), longer ones calendar windows."""
    iv = INTRADAY.get(interval)
    if not iv:
        raise ValueError(f"intervalo intraday Yahoo deve ser um de {', '.join(INTRADAY)} / Yahoo intraday interval must be one of {', '.join(INTRADAY)}")
    rng = _INTRADAY_RANGE.get(seconds)
    if not rng:
        raise ValueError("período intraday Yahoo deve ser 1d, 5d, 1mo ou 3mo / Yahoo intraday period must be 1d, 5d, 1mo or 3mo")
    if seconds > _INTRADAY_MAX_DAYS.get(interval, 730) * 86400:
        raise ValueError(f"o Yahoo só guarda barras de {interval} dos últimos {_INTRADAY_MAX_DAYS[interval]} dias — "
                         f"escolha um período menor ou uma barra maior (1 h) / "
                         f"Yahoo only keeps {interval} bars for the last {_INTRADAY_MAX_DAYS[interval]} days — "
                         f"choose a shorter period or a larger bar (1 h)")
    return parse_intraday(_get(f"/v8/finance/chart/{urllib.parse.quote(symbol, safe='')}",
                               {"range": rng, "interval": iv, "includePrePost": "false"}, symbol), symbol)


def history(symbol: str, since: date) -> dict:
    """Daily bars, dividends and splits from `since` (exchange-local dates, oldest first), plus meta.
    {"symbol", "bars": [(date, o, h, l, c, v, adj_close)], "dividends": [(ex_date, amount)],
     "splits": [(date, factor)], "meta", "source", "ingested_at", "stale"}.
    The window is fetched from 1 January of since's year and cached HIST_TTL; the last sessions are refreshed
    every RECENT_TTL (a stale copy is served when Yahoo fails and one exists)."""
    symbol = symbol.strip().upper()
    if isinstance(since, datetime):
        since = since.date()
    floor = date(since.year, 1, 1)
    hist, ingested, stale = kvcache.cached(
        f"yf:hist:{symbol}:{floor.year}", HIST_TTL,
        lambda: _chart(symbol, {"period1": _epoch(floor), "period2": _epoch(date.today() + timedelta(days=2))}))
    meta = hist["meta"]
    bars = {b[0]: tuple(b) for b in hist["bars"]}
    try:
        rec, r_ing, r_stale = _recent(symbol)
        bars.update({b[0]: tuple(b) for b in rec["bars"]})
        meta, ingested, stale = rec["meta"], max(ingested, r_ing), stale or r_stale
        divs = dict(map(tuple, hist["dividends"])) | dict(map(tuple, rec["dividends"]))
        splits = dict(map(tuple, hist["splits"])) | dict(map(tuple, rec["splits"]))
    except SourceError:
        stale = True
        divs, splits = dict(map(tuple, hist["dividends"])), dict(map(tuple, hist["splits"]))
    first = since.isoformat()
    return {"symbol": symbol, "bars": [bars[k] for k in sorted(bars) if k >= first],
            "dividends": sorted((d, a) for d, a in divs.items() if d >= first),
            "splits": sorted((d, f) for d, f in splits.items() if d >= first),
            "meta": meta, "source": LABEL, "ingested_at": ingested, "stale": stale}


def unadjust(h: dict) -> dict:
    """history() in as-traded terms, for tables holding raw prices next to other providers (price_bar for .US):
    Yahoo's OHLC and dividend amounts are split-adjusted, so prices and dividends are multiplied (volume divided)
    by the product of the split factors after each date. adj_close is left as Yahoo gives it."""
    splits = sorted(tuple(s) for s in h["splits"])

    def factor(day: str) -> float:
        f = 1.0
        for d, k in splits:
            if d > day:
                f *= k
        return f

    bars = []
    for d, o, hi, lo, c, v, a in h["bars"]:
        f = factor(d)
        bars.append((d, *(None if x is None else x * f for x in (o, hi, lo, c)), None if v is None else v / f, a))
    return {**h, "bars": bars, "dividends": [(d, amt * factor(d)) for d, amt in h["dividends"]]}


def quote(symbol: str) -> dict:
    """Latest price from the chart meta (no crumb): price, prev_close (last session's close), change_pct, date,
    currency, name. Cached RECENT_TTL."""
    symbol = symbol.strip().upper()
    rec, ingested, stale = _recent(symbol)
    m, bars = rec["meta"], rec["bars"]
    price = m["price"] if m["price"] is not None else (bars[-1][4] if bars else None)
    day = m["price_date"] or (bars[-1][0] if bars else None)
    prior = [b for b in bars if day and b[0] < day]
    prev = prior[-1][4] if prior else m["prev_close"]
    return {"symbol": symbol, "price": price, "prev_close": prev,
            "change_pct": (price / prev - 1) * 100 if price is not None and prev else None,
            "date": day, "time": m["price_time"], "currency": m["currency"], "name": m["name"],
            "exchange": m["exchange"], "instrument_type": m["instrument_type"],
            "source": LABEL, "ingested_at": ingested, "stale": stale}


def live_quote(symbol: str, ttl: float) -> dict:
    """{"symbol", "price", "time" (UTC ISO of Yahoo's regularMarketTime), "date", "currency", "ingested_at", "stale"}
    from a one-day chart cached only `ttl` seconds: the PERP board's reference column wants the latest print, not
    quote()'s 15-minute copy."""
    symbol = symbol.strip().upper()
    rec, ingested, stale = kvcache.cached(f"yf:live:{symbol}", ttl, lambda: _chart(symbol, {"range": "1d"}))
    m, bars = rec["meta"], rec["bars"]
    price = m["price"] if m["price"] is not None else (bars[-1][4] if bars else None)
    return {"symbol": symbol, "price": price, "time": m["price_time"], "date": m["price_date"], "currency": m["currency"],
            "ingested_at": ingested, "stale": stale}


def parse_search(d: dict) -> list[dict]:
    return [{"symbol": x["symbol"], "shortname": x.get("shortname") or x.get("longname"), "longname": x.get("longname"),
             "exchange": x.get("exchange"), "exchange_name": x.get("exchDisp"), "quoteType": x.get("quoteType")}
            for x in (d or {}).get("quotes") or [] if x.get("symbol")]


def search(term: str, limit: int = 10) -> list[dict]:
    """Symbol lookup: [{symbol, shortname, longname, exchange, exchange_name, quoteType}]. [] on any failure
    (the endpoint may start asking for a crumb/cookie)."""
    term = (term or "").strip()
    if not term:
        return []
    try:
        data, _, _ = kvcache.cached(f"yf:search:{term.lower()}:{limit}", SEARCH_TTL, lambda: parse_search(
            _get("/v1/finance/search", {"q": term, "quotesCount": limit, "newsCount": 0, "listsCount": 0}, term)))
        return data
    except (SourceError, ValueError, KeyError, TypeError):
        return []


def series(code: str, years: int = 5) -> dict:
    """SERIES contract for YF:<symbol> (closes). code is the part after 'YF:' (aliases accepted, see module
    docstring); the id keeps the caller's spelling."""
    code = code.strip().upper()
    symbol = unescape(code)
    sid = f"{PREFIX}:{code}"
    url = f"https://finance.yahoo.com/quote/{urllib.parse.quote(symbol, safe='')}"
    try:
        h = history(symbol, date.today() - timedelta(days=round(365.25 * years)))
    except SourceError as e:
        return {"id": sid, "label": symbol, "unit": "", "freq": "D", "obs": [], "source": LABEL, "url": url,
                "ingested_at": None, "stale": True, "error": str(e)}
    m = h["meta"]
    return {"id": sid, "label": m["name"], "unit": m["currency"] or "", "freq": "D", "symbol": symbol,
            "obs": [{"date": b[0], "value": b[4]} for b in h["bars"]], "source": LABEL, "url": url,
            "ingested_at": h["ingested_at"], "stale": h["stale"], "error": None}


def test() -> str:
    q = quote("^GSPC")
    return f"S&P 500 {q['price']:,.2f} em {q['date']} · {LABEL}"


# ------------------------------------------------------------------ quoteSummary (cookie + crumb)

_session: dict = {}  # {"cookie": "A3=…", "crumb": "…", "at": epoch} — memory only
_session_lock = threading.Lock()


def _cookie() -> str:
    """The anonymous A3 cookie fc.yahoo.com sets on its (404) answer."""
    net._require_online(SOURCE)
    net._throttle(SOURCE)
    req = urllib.request.Request(COOKIE_URL, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20, context=net._SSL) as r:
            headers = r.headers
    except urllib.error.HTTPError as e:  # the expected path: 404 with Set-Cookie
        headers = e.headers
    except (urllib.error.URLError, OSError) as e:
        raise SourceError(SOURCE, f"sessão do Yahoo indisponível ({type(e).__name__}) / Yahoo session unavailable ({type(e).__name__})") from e
    for h in headers.get_all("Set-Cookie") or []:
        part = h.split(";", 1)[0].strip()
        if part.startswith("A3="):
            return part
    raise SourceError(SOURCE, "o Yahoo não abriu sessão (cookie A3 ausente) — o endpoint pode ter mudado / Yahoo did not open a session (A3 cookie missing) — the endpoint may have changed")


def _new_session() -> dict:
    cookie = _cookie()
    crumb = net.get_bytes(f"{BASE}/v1/test/getcrumb", SOURCE, timeout=20,
                          headers={"User-Agent": UA, "Cookie": cookie}).decode("utf-8", "replace").strip()
    if not crumb or len(crumb) > 64 or "<" in crumb or " " in crumb:
        raise SourceError(SOURCE, "o Yahoo não devolveu o crumb da sessão — o endpoint pode ter mudado / Yahoo did not return the session crumb — the endpoint may have changed")
    return {"cookie": cookie, "crumb": crumb, "at": time.time()}


def _summary_once(symbol: str, modules: str, sess: dict) -> dict:
    url = (f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(symbol, safe='')}?"
           + urllib.parse.urlencode({"modules": modules, "crumb": sess["crumb"]}))
    return get_json(url, SOURCE, headers={**_headers(), "Cookie": sess["cookie"]})


def quote_summary(symbol: str, modules: tuple[str, ...]) -> dict:
    """quoteSummary result[0] for `symbol` (raw, uncached). LookupError when Yahoo has no such symbol."""
    mods = ",".join(modules)
    for attempt in (0, 1):
        with _session_lock:
            sess = _session.get("s")
            if attempt or not sess or time.time() - sess["at"] > CRUMB_TTL:
                sess = _session["s"] = _new_session()
        try:
            d = _summary_once(symbol, mods, sess)
        except SourceError as e:
            if e.status == 401 and not attempt:
                continue  # crumb expired: one new session
            if e.status == 404:
                raise LookupError(f"{symbol}: sem dados de consenso no Yahoo / {symbol}: no consensus data on Yahoo") from e
            if e.status == 429:
                err = SourceError(SOURCE, "limite de requisições do Yahoo (HTTP 429) — tente de novo em alguns minutos / Yahoo rate limit (HTTP 429) — try again in a few minutes", 429)
                err.retry_after = e.retry_after
                raise err from e
            raise
        res = ((d or {}).get("quoteSummary") or {}).get("result") or []
        if not res:
            raise LookupError(f"{symbol}: sem dados de consenso no Yahoo / {symbol}: no consensus data on Yahoo")
        return res[0]
    raise SourceError(SOURCE, "sessão do Yahoo recusada (HTTP 401) duas vezes / Yahoo session rejected (HTTP 401) twice")


def summary_cached(symbol: str, modules: tuple[str, ...], force: bool = False) -> tuple[dict, str, bool]:
    """(result, ingested_at, stale) through kvcache under yf:qs:<symbol>:<modules>, SUMMARY_TTL."""
    key = f"yf:qs:{symbol.upper()}:{','.join(modules)}"
    return kvcache.cached(key, 0 if force else SUMMARY_TTL, lambda: quote_summary(symbol, modules))
