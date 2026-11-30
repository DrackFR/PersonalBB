"""brapi.dev quotes, daily history and dividends (token optional).

Without a token only brapi's public test tickers work (PETR4, VALE3, ITUB4,
MGLU3) and history is limited to ~3 months; COTAHIST imports cover the rest.
With a paid token (BRAPI_TOKEN) longer ranges are accepted: brapi's OpenAPI
spec lists range = 1d 2d 5d 7d 1mo 3mo 6mo 1y 2y 5y 10y ytd max, and the plan
decides which of them work (Pro: 10+ years). A range outside the plan comes
back from brapi as an HTTP error, which surfaces as SourceError.

brapi v2 first (user decision, 2026-11-29). With a token, quote() asks the three v2 routes
/api/v2/stocks/historical (range, interval=1d, sortOrder=asc, includeRaw=true), /api/v2/stocks/dividends
(includeRaw=true) and /api/v2/stocks/quote, and rebuilds the v1 answer from them, so _ingest and every correction
(NET_ZERO_EVENTS, MISDATED_EVENTS, FACTOR_CORRECTIONS, restate_dividends) run on one code path whatever route
answered. The v1 route /api/quote/{ticker}?range&interval=1d&dividends=true stays as the fallback when any of the
three fails (brapifirst.prefer), and is the only route without a token (exactly as before v2), for index symbols
(^BVSP: v2 dividends has nothing for an index and v1 answers in one request) and for a ticker v2 refused a moment
ago (V2_SKIP_TTL). Checked on 2026-11-29 with the public test ticker MGLU3 (no token): the v1 and v2 bars (3mo, and
a custom window across the 2025-12-29 bonus issue) and the cash / share-event lists are identical field by field,
so the adjustment basis is the same. A v2 answer that swaps the ticker for its current one (`changed`, e.g.
VVAR3 -> BHIA3) is not used: v1 keeps today's behaviour for it. includeRaw (Pro) adds the as-traded prices
(rawOpen/High/Low/Close) and the declared cash amount (rawRate): the raw bars go to brapi_bar_raw (price_bar has
no column for them and its positional INSERTs are shared by eleven modules), rawRate is kept as `rate_raw` in the
dividend items. A plan that refuses includeRaw (HTTP 400/403) is asked again without it, and not again for
RAW_REFUSED_TTL.
"""

import json
import math
import time
import urllib.parse

from .. import config, kvcache, store
from ..net import SingleFlight, SourceError, get_json, now_iso

SOURCE = "brapi"
TTL = 15 * 60
LONG_TTL = 6 * 3600  # long histories change by one bar a day; no need to refetch every 15 min

DEFAULT_RANGE = "3mo"
# Documented `range` values for /api/quote/{tickers} (brapi OpenAPI, v1 quote).
RANGES = ("1d", "2d", "5d", "7d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max")
FREE_RANGES = ("1d", "2d", "5d", "7d", "1mo", "3mo")
CACHE_VERSION = "v5"  # v3: dividends restated by share events only (not mergers); v4: no dividendsData = no keys;
# v5: proceeds no longer restated twice (brapi's `rate` is already in current shares, see proceeds_current_units)
_flights = SingleFlight()

V1_BASE = "https://brapi.dev/api/quote"
V2_BASE = "https://brapi.dev/api/v2/stocks"
V2_SKIP_TTL = LONG_TTL  # after a deterministic v2 refusal (400/403/404, swapped ticker) v1 answers for this long
RAW_REFUSED_TTL = LONG_TTL  # includeRaw refused by the plan: not asked again for this long
_v2_skip: dict[str, float] = {}  # ticker -> epoch until which v2 is not tried
_raw_refused = {"until": 0.0}


def check_range(range_: str) -> str:
    """Validate a history range; ranges beyond 3 months need a token."""
    r = (range_ or DEFAULT_RANGE).lower()
    if r not in RANGES:
        raise ValueError(f"range deve ser um de {', '.join(RANGES)} / range must be one of {', '.join(RANGES)}")
    if r not in FREE_RANGES and not config.BRAPI_TOKEN:
        raise LookupError(f"range {r} exige token brapi (defina BRAPI_TOKEN); sem token o limite é {DEFAULT_RANGE} / range {r} requires a brapi token (set BRAPI_TOKEN); without a token the limit is {DEFAULT_RANGE}")
    return r


# brapi's stockDividends list also carries mergers (INCORPORACAO), receipt redemptions (RESG TOTAL RV) and the like,
# with factors that are not share-count changes (BRAV3 "80.5", HBSA3 "100"). Only these restate prices and proceeds.
SHARE_EVENTS = ("DESDOBRAMENTO", "GRUPAMENTO", "BONIFICACAO")


# Events B3 (and brapi after it) list as a one-way reverse split although the company did the reverse split and the
# split back in the same act, so the share never changed unit. Applying the listed factor made every earlier close
# and proceed 100 times too large (corpus C10-B3). Only events confirmed on B3's own as-traded quotes are listed:
# ITUB3 closed 28.06 on 2011-10-31 and 27.49 on 2011-11-01, ITUB4 32.73 and 32.13 (COTAHIST_A2011, fetched
# 2026-11-10/11). The set also holds Vale's BONIFICACAO of 100% listed with last cum date 1997-04-18, which did not
# change the share's unit either (not a reverse split with a split back: the quotes only show that the price did not
# halve, so the note share_event_item attaches does not describe it): Vale ON closed 29.95 on 1997-04-18 and 29.90
# on 1997-04-22, Vale PN 26.10 and 25.75 (COTAHIST_A1997, fetched 2026-11-11; corpus case OFF-B3-VALE-1997).
# The corpus test requires this set to equal the pairs backed by stored B3 records. (ISIN, last cum date).
NET_ZERO_EVENTS = frozenset({("BRITUBACNOR4", "2011-10-31"), ("BRITUBACNPR1", "2011-10-31"),
                             ("BRVALEACNOR0", "1997-04-18"), ("BRVALEACNPR7", "1997-04-18")})


# Provider rows ("manual" ones, not in B3's events answer) that carry the first ex session as the last cum date, so
# that session was restated once too often (corpus C10-B4). (ISIN, listed date) -> the real last cum session, from
# B3's as-traded quotes: ITUB4 closed 92.15 on 2007-09-28 and 47.40 on 2007-10-01 (ex marker; factor 2), 50.46 on
# 2008-05-30 and 38.60 on 2008-06-02 (factor 1.25). A list of confirmed rows, not a rule.
MISDATED_EVENTS = {("BRITUBACNPR1", "2007-10-01"): "2007-09-28", ("BRITUBACNPR1", "2008-06-02"): "2008-05-30"}


# Events listed with a factor that B3's own quotes contradict (corpus C10-B5). (ISIN, last cum date) -> new shares
# per old share shown by the prices. Vale, 1996-04-10, listed as GRUPAMENTO 0,1: PN closed 146.00 per thousand shares
# (0.146 a share) on 1996-04-10 and 18.25 a share on 1996-04-11, exactly 125 times more, i.e. 1000 old shares became
# 8; ON closed 215.00 per thousand on 1996-04-09 and opened at 26.00 on 1996-04-11 (121 times, two sessions apart).
# With the listed 0.1, Vale prices and proceeds on or before that date came out 12.5 times too small.
FACTOR_CORRECTIONS = {("BRVALEACNOR0", "1996-04-10"): 0.008, ("BRVALEACNPR7", "1996-04-10"): 0.008}


def share_event_item(e: dict) -> dict:
    """One brapi stockDividends row as the product keeps it. A listed event that did not change the share's unit
    (NET_ZERO_EVENTS) keeps its label and date but gets factor 1, so every consumer leaves prices, proceeds and share
    counts alone, with the listed factor in `factor_listed` and a note; a row listed on its first ex session
    (MISDATED_EVENTS) gets the real last cum date, with the listed one in `date_listed`; one whose listed factor the
    quotes contradict (FACTOR_CORRECTIONS) gets the factor the prices show."""
    item = {"date": (e.get("lastDatePrior") or "")[:10], "approved": (e.get("approvedOn") or "")[:10],
            "label": e.get("label"), "factor": e.get("factor"), "text": e.get("completeFactor"), "isin": e.get("isinCode")}
    key = (item["isin"], item["date"])
    if key in NET_ZERO_EVENTS:
        item.update(factor=1.0, factor_listed=e.get("factor"),
                    note="as cotações da B3 mostram que a ação não mudou de unidade neste evento (fator listado não "
                         "aplicado) / B3's quotes show the share did not change unit at this event (listed factor "
                         "not applied)")
    elif key in FACTOR_CORRECTIONS:
        item.update(factor=FACTOR_CORRECTIONS[key], factor_listed=e.get("factor"),
                    note="fator listado contradiz as cotações da B3; usado o fator que os preços mostram / listed "
                         "factor contradicts B3's quotes; the factor the prices show is used")
    elif key in MISDATED_EVENTS:
        item.update(date=MISDATED_EVENTS[key], date_listed=item["date"],
                    note="data listada era o primeiro pregão ex; corrigida para o último pregão com / listed date "
                         "was the first ex session; corrected to the last cum session")
    return item


def share_events(events: list[dict]) -> list[tuple[str, float]]:
    """(last cum date, factor = new shares per old share) of the splits, reverse splits and bonus issues."""
    import unicodedata
    def norm(s):
        return "".join(c for c in unicodedata.normalize("NFD", (s or "").upper()) if not unicodedata.combining(c))
    return [(e["date"], float(e["factor"])) for e in events
            if e.get("date") and e.get("factor") and norm(e.get("label")).startswith(SHARE_EVENTS)]


def restate_dividends(divs: list[dict], events: list[dict]) -> list[dict]:
    """Cash proceeds in current-share units, like brapi's closes. `rate` must be the amount AS DECLARED (per share at
    the time: brapi's rawRate, a B3 / CVM record) — brapi's own `rate` is already restated, see
    proceeds_current_units. Each amount is divided by the factors (new shares per old share) of the events whose
    last cum date is on or after its own. The declared amount stays in rate_declared."""
    evs = share_events(events)
    out = []
    for d in divs:
        f = math.prod(k for dt, k in evs if dt >= d["ex_date"]) if d.get("ex_date") and d.get("rate") else 1.0
        out.append({**d, "rate": d["rate"] / f, "rate_declared": d["rate"], "share_factor": f} if f and abs(f - 1) > 1e-9 else d)
    return out


def proceeds_current_units(divs: list[dict], events: list[dict]) -> list[dict]:
    """brapi cash proceeds in current-share units, restated once.

    brapi's `rate` is NOT the declared amount: it already comes divided by brapi's own share-event factors (checked
    live 2026-11-29: MGLU3 last cum 2017-04-25 rawRate 1.0173, rate 0.0378 = 1.0173 / 26.88, the product of the five
    later events). Before v5 restate_dividends divided it again (0.0014). Now:
      - with `rate_raw` (v2 includeRaw, Pro: the amount as declared) the declared amount goes through
        restate_dividends, so our own corrections (NET_ZERO / MISDATED / FACTOR_CORRECTIONS, checked against B3's
        as-traded quotes) decide the factor — e.g. ITUB4 2007-09-28: brapi divides by 2.74, the B3 quotes say 6.84;
      - without it (v1, or a plan without includeRaw) brapi's `rate` is kept as the current-units amount, and
        `rate_declared` is estimated as rate × our factor (`rate_basis` = "brapi": brapi's factors, not ours, made it).
    """
    evs = share_events(events)
    out = []
    for d in divs:
        if d.get("rate_raw") is not None:
            out += restate_dividends([{**d, "rate": d["rate_raw"]}], events)
            continue
        f = math.prod(k for dt, k in evs if dt >= d["ex_date"]) if d.get("ex_date") and d.get("rate") else 1.0
        out.append({**d, "rate_declared": d["rate"] * f, "share_factor": f, "rate_basis": "brapi"}
                   if f and abs(f - 1) > 1e-9 else d)
    return out


def cache_key(ticker: str, range_: str) -> str:
    return f"brapi:{ticker}:{range_}:{CACHE_VERSION}"


def is_cache_key(key: str) -> bool:
    """A quote stored by quote() under the current cache version."""
    parts = key.split(":")
    return len(parts) == 4 and parts[0] == "brapi" and parts[2] in RANGES and parts[3] == CACHE_VERSION


def is_superseded_key(key: str) -> bool:
    """A quote stored under an older cache version (brapi:<ticker>:<range>[:vN]): nothing reads it any more."""
    parts = key.split(":")
    return (parts[0] == "brapi" and len(parts) in (3, 4) and parts[2] in RANGES
            and (len(parts) == 3 or parts[3] != CACHE_VERSION))


def _record(key: str) -> dict | None:
    hit = store.kv_get(key)
    return json.loads(hit) if hit else None


def _is_fresh(rec: dict, ttl: float) -> bool:
    from ..monitorflags import closing_refresh_due  # lazy: monitorflags imports futures
    return time.time() - rec["epoch"] < ttl and not (ttl == TTL and closing_refresh_due(rec["epoch"]))


def quote(ticker: str, range_: str | None = None) -> dict:
    """Quote + daily bars (upserted into price_bar) + cash dividends.

    range_=None keeps the historical 3mo behaviour for existing callers. Concurrent misses for one
    ticker and range share a single brapi request (each counts against the monthly quota).
    """
    range_ = check_range(range_ or DEFAULT_RANGE)
    ttl = TTL if range_ in FREE_RANGES else LONG_TTL
    key = cache_key(ticker, range_)
    rec = _record(key)
    if rec and _is_fresh(rec, ttl):
        kvcache.touch(key)
        return rec["data"]
    return json.loads(_flights.do(key, lambda: _refresh(ticker, range_, key, ttl)))  # a private copy per caller


def _refresh(ticker: str, range_: str, key: str, ttl: float) -> str:
    """JSON text of what quote() returns, for one caller per key at a time."""
    rec = _record(key)
    if rec and _is_fresh(rec, ttl):  # refreshed by the request this call waited behind
        return json.dumps(rec["data"])
    try:
        payload, api, v2_error = _fetch(ticker, range_)
    except Exception as e:
        if rec:  # stale_error: SourceError messages never carry the URL (token)
            return json.dumps({**rec["data"], "stale": True, "stale_error": str(e)})
        raise
    data = _ingest(ticker, range_, payload)
    data["brapi_api"] = api  # which brapi route answered: "v2" (three /api/v2/stocks calls) or "v1" (/api/quote)
    if v2_error:
        data["brapi_v2_error"] = v2_error  # why v2 did not answer (never a URL or token)
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
    kvcache.touch(key)
    return json.dumps(data)


def v2_wanted(ticker: str) -> bool:
    """v2 is tried for this ticker now: not an index symbol, not refused a moment ago."""
    return not ticker.startswith("^") and time.time() >= _v2_skip.get(ticker.upper(), 0.0)


def _fetch(ticker: str, range_: str) -> tuple[dict, str, str | None]:
    """(v1-shaped payload, "v2" | "v1", why v2 did not answer). brapi v2 first, v1 on failure (brapifirst.prefer);
    without a token, in fixtures mode and when v2_wanted() is False only v1, exactly as before v2."""
    from .. import brapifirst
    if not v2_wanted(ticker) or brapifirst.brapi_ready() is not None:
        return _fetch_v1(ticker, range_), "v1", None
    out = brapifirst.prefer(lambda: {"payload": _fetch_v2(ticker, range_)}, lambda: {"payload": _fetch_v1(ticker, range_)},
                            what=f"cotação {ticker} (v2)")
    if out["source_used"] == "brapi":
        return out["payload"], "v2", None
    return out["payload"], "v1", out.get("brapi_error")


def _fetch_v1(ticker: str, range_: str) -> dict:
    """Quote, daily history and dividends of one ticker in one v1 request (the route used before v2)."""
    params = {"range": range_, "interval": "1d", "dividends": "true"}
    if config.BRAPI_TOKEN:
        params["token"] = config.BRAPI_TOKEN  # never logged: SourceError messages carry no URL
    return get_json(f"{V1_BASE}/{urllib.parse.quote(ticker)}?{urllib.parse.urlencode(params)}", SOURCE)


def v2_get(path: str, params: dict):
    """GET /api/v2/stocks/<path> (token added when configured). A body that is not JSON is a SourceError, so
    brapifirst falls back instead of reading it as bad user input."""
    if config.BRAPI_TOKEN:
        params = {**params, "token": config.BRAPI_TOKEN}  # never logged: SourceError messages carry no URL
    try:
        return get_json(f"{V2_BASE}/{path}?{urllib.parse.urlencode(params)}", SOURCE)
    except ValueError as e:
        raise SourceError(SOURCE, f"v2 {path}: resposta não é JSON / response is not JSON") from e


def v2_data(payload, ticker: str, what: str) -> dict:
    """`data` of the v2 result for this ticker. Raises BrapiUnusable when the answer has none, or when brapi swapped
    the ticker for another one (`changed`: a renamed or converted ticker — v1 keeps today's behaviour for it)."""
    from ..brapifirst import BrapiUnusable
    res = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(res, list) or not res:
        raise BrapiUnusable(f"brapi v2 {what}: sem resultado para {ticker} / no result for {ticker}")
    r = next((x for x in res if isinstance(x, dict) and str(x.get("requestedSymbol") or "").upper() == ticker.upper()),
             res[0] if isinstance(res[0], dict) else {})
    sym = str(r.get("symbol") or ticker).upper()
    if r.get("changed") or sym != ticker.upper():
        _v2_skip[ticker.upper()] = time.time() + V2_SKIP_TTL
        raise BrapiUnusable(f"brapi v2 {what}: {ticker} respondido como {sym} (ticker trocado) / answered as {sym}")
    data = r.get("data")
    if not isinstance(data, dict):
        raise BrapiUnusable(f"brapi v2 {what}: resposta sem dados para {ticker} / answer without data")
    return data


def _fetch_v2(ticker: str, range_: str) -> dict:
    """The v1 answer rebuilt from /api/v2/stocks/historical, /dividends and /quote (asked in parallel). Field names are
    the v1 ones (brapi's OpenAPI spec uses the same HistoricalDataPrice and DividendsData schemas for both), so
    _ingest and the corrections stay as they are."""
    from concurrent.futures import ThreadPoolExecutor
    from ..brapifirst import BrapiUnusable
    hist_p = {"symbols": ticker, "range": range_, "interval": "1d", "sortOrder": "asc"}

    def ask(raw_too: bool):
        extra = {"includeRaw": "true"} if raw_too else {}
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = [pool.submit(v2_get, "historical", {**hist_p, **extra}),
                    # v1 lists proceeds by last cum date, newest first; v2's default is paymentDate: ask for v1's order
                    pool.submit(v2_get, "dividends", {"symbols": ticker, "sortBy": "lastDatePrior", "sortOrder": "desc", **extra}),
                    pool.submit(v2_get, "quote", {"symbols": ticker})]
            return [f.result() for f in futs]  # the first failure propagates

    raw = time.time() >= _raw_refused["until"]
    try:
        try:
            hist, divs, snap = ask(raw)
        except SourceError as e:
            if not raw or e.status not in (400, 403):
                raise
            hist, divs, snap = ask(False)  # the plan may refuse includeRaw (Pro only): once more without it
            _raw_refused["until"] = time.time() + RAW_REFUSED_TTL
    except SourceError as e:
        if e.status in (400, 403, 404):  # refused for this ticker (a FII on /stocks/dividends, a plan limit): v1 a while
            _v2_skip[ticker.upper()] = time.time() + V2_SKIP_TTL
        raise
    h = v2_data(hist, ticker, "historical")
    d = v2_data(divs, ticker, "dividends")
    q = v2_data(snap, ticker, "quote")
    if not isinstance(h.get("historicalDataPrice"), list):
        raise BrapiUnusable(f"brapi v2 historical: sem historicalDataPrice para {ticker} / no price series")
    res = {**q, "historicalDataPrice": h["historicalDataPrice"], "usedRange": h.get("usedRange") or range_,
           "dividendsData": {k: d.get(k) or [] for k in ("cashDividends", "stockDividends", "subscriptions")}}
    return {"results": [res]}


def _ingest(ticker: str, range_: str, payload: dict) -> dict:
    """Upsert the daily bars into price_bar and shape the quote."""
    res = (payload.get("results") or [{}])[0]
    ingested = now_iso()
    bars = []
    for b in res.get("historicalDataPrice") or []:
        d = time.strftime("%Y-%m-%d", time.gmtime(b["date"]))
        bars.append({"date": d, "open": b.get("open"), "high": b.get("high"), "low": b.get("low"),
                     "close": b.get("close"), "volume": b.get("volume")})
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(ticker, b["date"], b["open"], b["high"], b["low"], b["close"], b["volume"], None, None,
                       SOURCE, ingested) for b in bars if b["close"] is not None])
    _store_raw(conn, ticker, res.get("historicalDataPrice") or [], ingested)
    conn.commit()
    divs = [
        {"ex_date": (d.get("lastDatePrior") or "")[:10], "pay_date": (d.get("paymentDate") or "")[:10],
         "approved": (d.get("approvedOn") or "")[:10], "rate": d.get("rate"), "label": d.get("label"),
         "related": d.get("relatedTo"), "isin": d.get("isinCode"),
         # includeRaw (Pro): the amount as declared, in the scale of the unadjusted prices; absent otherwise
         **({"rate_raw": d.get("rawRate")} if "rawRate" in d else {})}
        for d in ((res.get("dividendsData") or {}).get("cashDividends") or [])
    ]
    events = [{k: v for k, v in share_event_item(e).items() if k in ("date", "factor", "label", "factor_listed", "note")}
              for e in ((res.get("dividendsData") or {}).get("stockDividends") or [])]
    divs = proceeds_current_units(divs, events)
    # Without dividendsData the answer says nothing about proceeds or share events: the keys stay out, so callers
    # (app.h_prices, contract prices.v1) can tell "none" from "not reported".
    corporate = {"dividends": divs, "share_events": events} if "dividendsData" in res else {}
    return {
        "ticker": ticker, "name": res.get("longName") or res.get("shortName"), "currency": res.get("currency"),
        "price": res.get("regularMarketPrice"), "change_pct": res.get("regularMarketChangePercent"),
        "time": res.get("regularMarketTime"), "volume": res.get("regularMarketVolume"),
        "market_cap": res.get("marketCap"), "high52": res.get("fiftyTwoWeekHigh"), "low52": res.get("fiftyTwoWeekLow"),
        **corporate, "bars": len(bars), "range": res.get("usedRange") or range_,
        "source": SOURCE, "ingested_at": ingested,
    }


RAW_SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_bar_raw (
  ticker TEXT NOT NULL, date TEXT NOT NULL,
  open_raw REAL, high_raw REAL, low_raw REAL, close_raw REAL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (ticker, date)
);
"""


def _store_raw(conn, ticker: str, hist: list, ingested: str) -> None:
    """includeRaw (Pro): the as-traded daily prices kept next to price_bar's (same ticker and date). Nothing is written
    when the answer carries no raw field (v1, or a plan without includeRaw)."""
    rows = [(ticker, time.strftime("%Y-%m-%d", time.gmtime(b["date"])), b.get("rawOpen"), b.get("rawHigh"),
             b.get("rawLow"), b.get("rawClose"), SOURCE, ingested)
            for b in hist if isinstance(b, dict) and b.get("rawClose") is not None and b.get("date") is not None]
    if rows:
        conn.execute(RAW_SCHEMA)
        conn.executemany("INSERT OR REPLACE INTO brapi_bar_raw VALUES (?,?,?,?,?,?,?,?)", rows)


def raw_bars(ticker: str) -> dict[str, dict]:
    """date -> {open_raw, high_raw, low_raw, close_raw, ingested_at}: the as-traded prices brapi v2 sent with
    includeRaw=true (Pro), oldest first; empty without them. Deliberately not merged into app.h_prices: there
    close_raw marks a restated COTAHIST bar, and the lean feed, techscreen and fscores change behaviour on it."""
    conn = store.db()
    conn.execute(RAW_SCHEMA)
    rows = conn.execute("SELECT date, open_raw, high_raw, low_raw, close_raw, ingested_at FROM brapi_bar_raw "
                        "WHERE ticker=? ORDER BY date", (ticker.upper(),)).fetchall()
    return {r["date"]: {k: r[k] for k in ("open_raw", "high_raw", "low_raw", "close_raw", "ingested_at")} for r in rows}


def cached_quote(ticker: str) -> tuple[dict, float] | None:
    """(data, epoch) of the newest answer quote() stored for this ticker, whatever its range or age (None when there is
    none): proceeds and share events without a request (app.h_prices, when a recent COTAHIST import makes brapi's bars
    unnecessary). The caller decides how old is too old."""
    recs = [r for r in (_record(cache_key(ticker, rng)) for rng in RANGES) if r]
    newest = max(recs, key=lambda r: r["epoch"]) if recs else None
    return (newest["data"], newest["epoch"]) if newest else None


def history(ticker: str, range_: str = "max") -> dict:
    """Long daily history (paid token). Bars land in price_bar like quote()."""
    return quote(ticker, range_)
