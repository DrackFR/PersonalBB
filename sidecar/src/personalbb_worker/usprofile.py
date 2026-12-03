"""Keyless US company profile for the research tearsheet (RMST) and the idea pipeline (RMSI) — no SEC user agent.

profile("NVDA.US") -> name, sector, industry, GICS sector / sub-industry, country, currency, exchange, market cap,
employees, website and a short description; names([...]) -> long names for many tickers at once.

Sources (nothing here needs a key; labels in `sources`):
  - Yahoo Finance quoteSummary (modules price, assetProfile, summaryDetail) through sources/yahoo.summary_cached —
    unofficial, personal use; cached there in kv for SUMMARY_TTL (6 h). When the quoteSummary session fails, the chart
    meta (sources/yahoo.quote, no crumb) still gives name, currency and exchange.
  - GICS sector and sub-industry from Wikipedia's S&P 500 constituents table (marketmap_us._gics, cached a week);
    only S&P 500 members are listed there, any other ticker simply has no GICS (None, never guessed).
names() reads the chart meta (the cheapest answer with longName/shortName, no crumb session) with a small thread
pool and keeps each name NAME_TTL (24 h) in kv under usprofile:name:<symbol>.

Soft by design: network and parse failures land in `errors` (profile) or None (names); a missing value is None, never
invented. A B3 or malformed ticker raises ValueError. US tickers are "NVDA.US" in the app (a bare "NVDA" is a B3 BDR);
share classes "BRK-B.US" and "BRK.B.US" are Yahoo's "BRK-B".
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import kvcache
from .net import SourceError
from .sources import yahoo

LABEL_YAHOO = yahoo.LABEL  # "Yahoo Finance (não oficial, uso pessoal)"
LABEL_YAHOO_CHART = "Yahoo Finance — gráfico (não oficial, uso pessoal) / Yahoo Finance chart (unofficial, personal use)"
LABEL_GICS = "Wikipedia — lista do S&P 500 (GICS) / Wikipedia S&P 500 list (GICS)"
MODULES = ("price", "assetProfile", "summaryDetail")
NAME_TTL = 24 * 3600
NAMES_WORKERS = 4
DESCRIPTION_CHARS = 600

_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.\-][A-Z])?")  # NVDA, BRK-B, BRK.B (one-letter share class)
_B3_SHAPE = re.compile(r"[A-Z]{4}\d{1,2}[A-Z]?")


def symbol_of(ticker: str, us: bool = False) -> str:
    """Yahoo symbol for an app ticker: "NVDA.US" -> NVDA, "BRK.B.US" / "BRK-B.US" -> BRK-B. A bare "NVDA" is accepted
    only with us=True (and a bare B3 shape like PETR4 never). ValueError for B3 (.SA / bare), other exchange suffixes
    and malformed tickers."""
    raw = str(ticker or "").strip().upper()
    explicit = raw.endswith(".US")
    if not explicit and not us:
        raise ValueError(f"{ticker!r}: não é um ticker US (use NVDA.US) / not a US ticker (use NVDA.US)")
    base = raw[:-3] if explicit else raw
    if not _SYMBOL.fullmatch(base) or (not explicit and _B3_SHAPE.fullmatch(base)):
        raise ValueError(f"{ticker!r}: ticker US inválido ou da B3 / invalid US ticker, or a B3 one")
    return base.replace(".", "-")


def _raw(x):
    """Yahoo wraps numbers as {"raw": n, "fmt": "…"}; a plain number passes; anything else (incl. {}) is None."""
    if isinstance(x, dict):
        x = x.get("raw")
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or x in (float("inf"), float("-inf")):
        return None
    return x


def _text(x) -> str | None:
    return x.strip() if isinstance(x, str) and x.strip() else None


def _gics_of(symbol: str) -> tuple[dict | None, str | None]:
    """(Wikipedia row {name, sector, sub} or None, error). Wikipedia writes share classes with a dot (BRK.B)."""
    from . import marketmap_us
    try:
        table, err, _stale = marketmap_us._gics()
    except Exception as e:  # noqa: BLE001 — classification is optional
        return None, f"{e}"[:240] or type(e).__name__
    for key in dict.fromkeys((symbol, symbol.replace("-", "."))):
        row = table.get(key)
        if row:
            return row, err
    return None, err


def profile(ticker: str, us: bool = False) -> dict:
    """Company profile of a US ticker (see module docstring). Raises ValueError for a non-US or malformed ticker only."""
    sym = symbol_of(ticker, us)
    errors: dict[str, str] = {}
    sources: dict[str, str] = {}
    out = {"ticker": str(ticker).strip().upper(), "symbol": sym,
           "name": None, "short_name": None, "sector": None, "industry": None, "gics_sector": None,
           "gics_sub_industry": None, "country": None, "currency": None, "exchange": None, "market_cap": None,
           "employees": None, "website": None, "description": None}
    if not out["ticker"].endswith(".US"):
        out["ticker"] += ".US"
    asof = None

    def put(field, value, label):
        if value is not None and out[field] is None:
            out[field] = value
            sources[field] = label

    res = None
    try:
        res, asof, _stale = yahoo.summary_cached(sym, MODULES)
    except LookupError as e:
        errors["yahoo"] = f"{e}"[:240]
    except (SourceError, ValueError, KeyError, TypeError) as e:
        errors["yahoo"] = f"{e}"[:240] or type(e).__name__
    if isinstance(res, dict):
        price = res.get("price") if isinstance(res.get("price"), dict) else {}
        asset = res.get("assetProfile") if isinstance(res.get("assetProfile"), dict) else {}
        detail = res.get("summaryDetail") if isinstance(res.get("summaryDetail"), dict) else {}
        put("name", _text(price.get("longName")) or _text(price.get("shortName")), LABEL_YAHOO)
        put("short_name", _text(price.get("shortName")), LABEL_YAHOO)
        put("currency", _text(price.get("currency")) or _text(detail.get("currency")), LABEL_YAHOO)
        put("exchange", _text(price.get("exchangeName")) or _text(price.get("exchange")), LABEL_YAHOO)
        cap = _raw(price.get("marketCap"))
        put("market_cap", cap if cap else _raw(detail.get("marketCap")) or None, LABEL_YAHOO)
        put("sector", _text(asset.get("sector")), LABEL_YAHOO)
        put("industry", _text(asset.get("industry")), LABEL_YAHOO)
        put("country", _text(asset.get("country")), LABEL_YAHOO)
        emp = _raw(asset.get("fullTimeEmployees"))
        put("employees", int(emp) if emp is not None else None, LABEL_YAHOO)
        put("website", _text(asset.get("website")), LABEL_YAHOO)
        desc = _text(asset.get("longBusinessSummary"))
        put("description", desc[:DESCRIPTION_CHARS] if desc else None, LABEL_YAHOO)
    if out["name"] is None or out["currency"] is None:
        # quoteSummary failed or came back empty: the chart meta (no crumb) still names the company
        try:
            q = yahoo.quote(sym)
            nm = q.get("name")
            put("name", nm if nm and nm.upper() != sym else None, LABEL_YAHOO_CHART)
            put("currency", _text(q.get("currency")), LABEL_YAHOO_CHART)
            put("exchange", _text(q.get("exchange")), LABEL_YAHOO_CHART)
            asof = asof or q.get("ingested_at")
        except (SourceError, ValueError, KeyError, TypeError, LookupError) as e:
            errors["yahoo_chart"] = f"{e}"[:240] or type(e).__name__
    row, gerr = _gics_of(sym)
    if gerr:
        errors["wikipedia"] = gerr
    if row:
        put("gics_sector", _text(row.get("sector")), LABEL_GICS)
        put("gics_sub_industry", _text(row.get("sub")), LABEL_GICS)
        put("name", _text(row.get("name")), LABEL_GICS)
    out["sources"] = sources
    out["asof"] = asof or datetime.now(timezone.utc).isoformat(timespec="seconds")
    out["errors"] = errors
    return out


def _name_of(sym: str) -> str | None:
    q, _ing, _stale = kvcache.cached(f"usprofile:name:{sym}", NAME_TTL, lambda: _fetch_name(sym))
    return q or None


def _fetch_name(sym: str) -> str:
    """Long (else short) name from the chart meta; SourceError when Yahoo has none, so nothing is cached for it."""
    n = (yahoo.quote(sym) or {}).get("name")
    if not n or str(n).upper() == sym:
        raise SourceError(yahoo.SOURCE, f"{sym}: sem nome no Yahoo / {sym}: no name on Yahoo")
    return str(n)


def names(tickers, us: bool = False) -> dict[str, str | None]:
    """{ticker as given: long name or None} for US tickers, concurrent (NAMES_WORKERS) and cached NAME_TTL. A malformed,
    non-US or unknown ticker, or a failing source, gives None for that ticker only."""
    todo: dict[str, str] = {}
    out: dict[str, str | None] = {}
    for t in tickers or []:
        try:
            todo[t] = symbol_of(t, us)
        except ValueError:
            out[t] = None

    def one(sym: str) -> str | None:
        try:
            return _name_of(sym)
        except Exception:  # noqa: BLE001 — a name is cosmetic: never fails the caller
            return None
    syms = list(dict.fromkeys(todo.values()))
    with ThreadPoolExecutor(max_workers=NAMES_WORKERS) as pool:
        got = dict(zip(syms, pool.map(one, syms)))
    for t, sym in todo.items():
        out[t] = got.get(sym)
    return out
