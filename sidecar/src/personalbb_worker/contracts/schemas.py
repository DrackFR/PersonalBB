"""Contract declarations (round 1: flow 1 price series / total return, flow 4 macro series / CALC).

Each response keeps every field it had (additive change) and gains "contract" (the tag) and "metadata". Bumping a
version: copy the declaration, change what breaks compatibility, register both until the UI moved over.
apps/desktop/src/contracts.gen.ts is generated from this file: python scripts/gen-contract-types.py.
"""

from . import meta
from .core import Any, Arr, Bool, Contract, Date, F, Lit, Map, Null, Num, Obj, Str  # noqa: F401  (Lit/Any for new contracts)

# ------------------------------------------------------------------ metadata (shared by every contract)

EXPLAIN_NULL = ("currency", "unit", "frequency", "calendar", "asof", "published_at", "ingested_at")


def _metadata_rules(m, path, errs):
    """A flag is never raised without its reason, and a null metadata value always says why it is null."""
    def at(k):
        return f"{path}.{k}" if path else k
    for flag in ("stale", "partial"):
        if m.get(flag) is True and not str(m.get(f"{flag}_reason") or "").strip():
            errs.add(at(f"{flag}_reason"), f"{flag} is true without a reason")
    if type(m.get("missing_values")) is int and m["missing_values"] > 0 and not str(m.get("missing_reason") or "").strip():
        errs.add(at("missing_reason"), "missing values without a reason")
    reasons = m.get("null_reasons") if type(m.get("null_reasons")) is dict else {}
    for k in EXPLAIN_NULL:
        if k in m and m[k] is None and not str(reasons.get(k) or "").strip():
            errs.add(at(k), "null without a reason in null_reasons")


LICENCE = Obj("SourceLicenceV1", {
    "source": F(Str()),
    "licence": F(Null(Str()), doc="Licence from the SOURCES registry (connectors.py); null when the source is not catalogued."),
})

USAGE = Obj("UsageV1", {
    "export": F(Bool(), doc="CSV/Excel export allowed."),
    "export_note": F(Null(Str()), doc="Restriction to show next to an export (personal use only, licensed data…)."),
    "ai_class": F(Str(("public", "personal", "never")),
                  doc="ASK exposure class of the route (ai_exposure.py); a CIX custom index makes it personal."),
    "licences": F(Arr(LICENCE)),
}, doc="What may be done with the data.")

ADJUSTMENT = Obj("AdjustmentV1", {
    "close": F(Str(meta.BASES), required=False, doc="Basis of bars[].close."),
    "adj_close": F(Null(Str(meta.BASES)), required=False, doc="Basis of bars[].adj_close."),
    "value": F(Str(meta.BASES), required=False, doc="Basis of the values (series, total-return indices)."),
    "note": F(Null(Str())),
}, doc="Adjustment basis: unadjusted, split_adjusted, total_return, as_published, or mixed (sources disagree).")

REVISION = Obj("RevisionV1", {
    "tracked": F(Bool(), doc="Revisions of this series are recorded (VINT)."),
    "history": F(Null(Str()), doc="Command that shows the revision history."),
    "note": F(Str()),
})

METADATA = Obj("DataMetadataV1", {
    "currency": F(Null(Str(nonempty=True)), doc="ISO 4217 code of money values; null for rates and indices."),
    "unit": F(Null(Str(nonempty=True)), doc="Unit of the values (BRL/share, % a.a., índice…)."),
    "frequency": F(Null(Str(meta.FREQS)), doc="D, W, M, Q or A."),
    "calendar": F(Null(Str(meta.CALENDARS)),
                  doc="B3 / NYSE sessions, the listing exchange's, calendar days (24/7) or the publisher's release dates."),
    "measure": F(Null(Str(meta.MEASURES)), doc="price, index, percent (a rate or share) or level: never confuse an index with a rate."),
    "adjustment": F(Null(ADJUSTMENT)),
    "transformation": F(Null(Str()), doc="'none' (as published), 'rebase', or the CALC expression."),
    "asof": F(Null(Date()), doc="Date of the last value."),
    "published_at": F(Null(Str()), doc="Official publication date, when the source gives it."),
    "ingested_at": F(Null(Str()), doc="When the worker collected the data (UTC ISO)."),
    "stale": F(Bool(), doc="The data may not be current (refresh failed, or the last value is old)."),
    "stale_reason": F(Null(Str())),
    "partial": F(Bool(), doc="Part of what was asked is missing (history, proceeds, some tickers…)."),
    "partial_reason": F(Null(Str())),
    "missing_values": F(Num(integer=True, nonneg=True), doc="Values that are null (absent, never 0)."),
    "missing_reason": F(Null(Str())),
    "revision": F(Null(REVISION)),
    "usage": F(USAGE),
    "null_reasons": F(Map(Str(nonempty=True)), doc="Why each null metadata field is null."),
    "notes": F(Arr(Str())),
    "volume_unit": F(Null(Str()), required=False,
                     doc="Unit of bars[].volume: shares, BRL (COTAHIST VOLTOT: traded amount) or mixed."),
}, doc="What a contracted response says about its data.", checks=(_metadata_rules,))


# ------------------------------------------------------------------ flow 1: prices

# The closes of a positive-price market (meta.positive_rule) must be > 0: a 0 there is a missing value written as
# zero. A zero open/high/low is nulled by meta.prices (with a note) instead of failing the response.
_PRICE_KEYS = ("close", "adj_close")


def _positive_prices(p, path, errs):
    sec = p.get("security") if type(p.get("security")) is dict else {}
    if not meta.positive_rule(sec):
        return
    for i, b in enumerate(p.get("bars") or []):
        if type(b) is not dict:
            continue
        for k in _PRICE_KEYS:
            v = b.get(k)
            if type(v) in (int, float) and v <= 0:
                errs.add(f"bars[{i}].{k}", f"{v!r}: a {meta.market_of(sec)} price must be > 0 (a missing value is null, not 0)")


SECURITY = Obj("SecurityRefV1", {
    "ticker": F(Str()),
    "id": F(Str(), required=False),
    "name": F(Null(Str()), required=False),
    "name_en": F(Null(Str()), required=False),
    "currency": F(Null(Str()), required=False),
    "unit": F(Null(Str()), required=False),
    "class": F(Null(Str()), required=False),
    "market": F(Str(), required=False),
    "mic": F(Null(Str()), required=False),
    "base100": F(Bool(), required=False, doc="Accumulated rate shown as an index (CDI, Selic, IPCA)."),
    "days_per_year": F(Num(positive=True), required=False),
    "source": F(Null(Str()), required=False),
    "unresolved": F(Bool(), required=False),
}, open=True, doc="The security as resolved by the worker (more keys per market).")

BAR = Obj("PriceBarV1", {
    "date": F(Date()),
    "open": F(Null(Num()), required=False),
    "high": F(Null(Num()), required=False),
    "low": F(Null(Num()), required=False),
    "close": F(Null(Num()), doc="Basis in metadata.adjustment.close; null = no close that day (never 0)."),
    "adj_close": F(Null(Num()), required=False, doc="Basis in metadata.adjustment.adj_close."),
    "volume": F(Null(Num(nonneg=True)), required=False),
    "split_adj": F(Num(positive=True), required=False,
                   doc="US only: product of the splits after the bar, close as traded (close / split_adj = today's shares)."),
    "close_raw": F(Null(Num()), required=False,
                   doc="B3 only: the as-traded close of a COTAHIST bar restated to today's shares (close is current)."),
    "source": F(Str(), required=False),
    "ingested_at": F(Null(Str()), required=False),
})

DIVIDEND = Obj("DividendV1", {
    "ex_date": F(Null(Str()), doc="B3: last cum date (lastDatePrior); US/Yahoo: ex date."),
    "rate": F(Null(Num()), doc="Cash per share (gross)."),
    "label": F(Str(), required=False),
    "pay_date": F(Null(Str()), required=False),
}, open=True)

SHARE_EVENT = Obj("ShareEventV1", {"date": F(Str(), doc="Last cum date."), "factor": F(Num(positive=True),
                                                                                       doc="New shares per old share.")})

PRICES = Contract("prices", 1, (r"^/api/prices/([A-Za-z0-9._^=\-]+)$",), Obj("PricesV1", {
    "security": F(SECURITY),
    "bars": F(Arr(BAR, ascending="date"), doc="Daily bars, ascending, one per date."),
    "sources": F(Arr(Str())),
    "dividends": F(Arr(DIVIDEND), required=False),
    "errors": F(Arr(Str()), required=False, doc="Source failures (the bars may be served from cache)."),
    "notes": F(Arr(Str()), required=False),
    "ingested_at": F(Null(Str()), required=False),
    "dividends_status": F(Str(meta.DIVIDEND_STATUS), required=False,
                          doc="B3 only: whether brapi proceeds were read for adj_close."),
    "dividends_note": F(Null(Str()), required=False, doc="B3 only: why the proceeds were not read."),
    "stale_reason": F(Null(Str()), required=False, doc="Set when the source answered from its cache (refresh failed)."),
    "cotahist_units": F(Str(("current", "raw")), required=False,
                        doc="B3 with COTAHIST bars: restated to today's shares (current) or left as traded (raw: share "
                            "events unread)."),
    "cotahist_check": F(Null(Str()), required=False,
                        doc="B3: a restated COTAHIST close disagrees with brapi's close on the same date (basis mixed)."),
    "share_events": F(Arr(SHARE_EVENT), required=False,
                      doc="B3 only: brapi splits / reverse splits / bonuses read with the proceeds (absent = not read)."),
    "metadata": F(METADATA, ts_optional=True),
}, doc="GET /api/prices/<id>: daily price series (CHART, W, DES, SEAS…).", checks=(_positive_prices,)),
    meta.prices, doc="Flow 1: price series behind CHART and its CSV export.")


# ------------------------------------------------------------------ flow 1: total return

def _tr_lengths(it, path, errs):
    n = [len(it[k]) for k in ("dates", "tr", "pr") if type(it.get(k)) is list]
    if len(n) == 3 and len(set(n)) != 1:
        errs.add(path or "$", f"dates/tr/pr lengths differ: {n}")


PERIOD = Obj("PeriodReturnV1", {"tr": F(Num()), "pr": F(Num()), "tr_ann": F(Null(Num())), "pr_ann": F(Null(Num()))})
METRICS = Obj("TotalReturnMetricsV1", {
    "tr": F(Num(), doc="Total return over the window (0.12 = 12%)."),
    "pr": F(Num(), doc="Price return over the window."),
    "div_contrib": F(Num(), doc="tr − pr."),
    "tr_ann": F(Null(Num()), doc="Annualised (null under one year)."),
    "pr_ann": F(Null(Num())),
    "vol": F(Null(Num(nonneg=True)), doc="Annualised volatility of the total-return index (null with < 3 returns)."),
    "max_drawdown": F(Num(le=0)),
    "since": F(Date()),
    "days": F(Num(integer=True, nonneg=True)),
    "n_divs": F(Num(integer=True, nonneg=True)),
    "dy_12m": F(Null(Num()), doc="Proceeds of the last 12 months ÷ last close (B3/US only)."),
})
YEAR = Obj("CalendarYearReturnV1", {"year": F(Num(integer=True)), "tr": F(Num()), "pr": F(Num()), "partial": F(Bool())})
TR_DIV = Obj("ProceedV1", {"date": F(Date()), "amount": F(Num())})


def _item_fields():
    return {
        "ticker": F(Str()),
        "name": F(Null(Str())),
        "kind": F(Str(("br", "us", "crypto", "yf", "index", "cmdty", "fx"))),
        "basis": F(Str(), doc="How proceeds are reinvested, in words."),
        "currency": F(Null(Str()), required=False, doc="Currency of the closes (returns are in local currency)."),
        "sources": F(Arr(Str())),
        "notes": F(Arr(Str())),
        "errors": F(Arr(Str()), required=False, doc="Source failures behind this item."),
        "ingested_at": F(Null(Str()), required=False),
        "dividends_status": F(Null(Str(meta.DIVIDEND_STATUS)), required=False),
        "stale_reason": F(Null(Str()), required=False, doc="Set when the prices came from a cache after a failed refresh."),
        "dates": F(Arr(Date(), ascending=True)),
        "tr": F(Arr(Num()), doc="Total-return index, 1.0 on dates[0]."),
        "pr": F(Arr(Num()), doc="Price index, 1.0 on dates[0]."),
        "last": F(Num()),
        "last_date": F(Date()),
        "partial": F(Bool(), doc="History shorter than the period (measured from the first close)."),
        "metrics": F(METRICS),
        "periods": F(Map(Null(PERIOD)), doc="1M … 10Y; null when the history does not reach the period."),
        "years": F(Arr(YEAR)),
        "divs": F(Arr(TR_DIV)),
        "metadata": F(METADATA, ts_optional=True),
    }


TR_ITEM = Obj("TotalReturnItemV1", _item_fields(), checks=(_tr_lengths,))
PERIODS = ("1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y", "MAX")

TOTAL_RETURN = Contract("total_return", 1, (r"^/api/tr/([A-Za-z0-9.\-^]+)$",), Obj(
    "TotalReturnV1", _item_fields(), checks=(_tr_lengths,), doc="GET /api/tr/<id>: one security's total return."),
    meta.total_return, doc="Flow 1: total return of one security.")

TRA = Contract("tra", 1, (r"^/api/tra$",), Obj("TraV1", {
    "period": F(Str(PERIODS)),
    "items": F(Arr(TR_ITEM)),
    "errors": F(Map(Str()), doc="Ticker → why it has no item."),
    "metadata": F(METADATA, ts_optional=True,
                  doc="The comparison as a whole (mixed currencies or end dates are flagged here)."),
}, doc="GET /api/tra?tickers=…&period=…: TRA comparison."), meta.tra, doc="Flow 1: TRA, price vs total return.")


# ------------------------------------------------------------------ flow 4: macro series and CALC

OBS = Obj("SeriesObsV1", {"date": F(Date()), "value": F(Null(Num()), doc="null = published without a value (never 0).")})

SERIES = Contract("series", 1, (r"^/api/series/([A-Za-z0-9:%_.\-]+)$",), Obj("SeriesV1", {
    "id": F(Str()),
    "label": F(Str()),
    "unit": F(Null(Str()), doc="As published ('' when the source gives none; see metadata.unit)."),
    "freq": F(Null(Str()), required=False, doc="As given by the source; metadata.frequency is the normalised one."),
    "obs": F(Arr(OBS, ascending="date")),
    "source": F(Null(Str()), required=False),
    "url": F(Null(Str()), required=False),
    "ingested_at": F(Null(Str()), required=False),
    "stale": F(Bool(), required=False),
    "error": F(Null(Str()), required=False),
    "metadata": F(METADATA, ts_optional=True),
}, doc="GET /api/series/<id>: one macro series (SERIES)."), meta.series, doc="Flow 4: macro series.")

CALC_OBS = Obj("CalcObsV1", {"date": F(Date()), "value": F(Num())})
CALC_INPUT = Obj("CalcInputV1", {
    "id": F(Str()),
    "label": F(Null(Str())),
    "unit": F(Null(Str())),
    "freq": F(Str(meta.FREQS)),
    "source": F(Null(Str())),
    "ingested_at": F(Null(Str())),
    "stale": F(Bool()),
    "error": F(Null(Str()), required=False),
    "last": F(CALC_OBS),
})

CALC = Contract("calc", 1, (r"^/api/calc$",), Obj("CalcV1", {
    "expr": F(Str()),
    "years": F(Num(integer=True, positive=True)),
    "freq": F(Str(meta.FREQS)),
    "obs": F(Arr(CALC_OBS, ascending="date")),
    "inputs": F(Arr(CALC_INPUT)),
    "ingested_at": F(Null(Str())),
    "stale": F(Bool()),
    "sources": F(Arr(Str())),
    "metadata": F(METADATA, ts_optional=True),
}, doc="GET /api/calc?expr=…&years=…: CALC formula result."), meta.calc, doc="Flow 4: CALC.")


CONTRACTS = [PRICES, TOTAL_RETURN, TRA, SERIES, CALC]
