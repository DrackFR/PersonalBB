"""Contract declarations (round 1: flow 1 price series / total return, flow 4 macro series / CALC; round 2: flow 2
statements / DCF / WACC / saved cases, flow 3 ledger / performance / risk, flow 5 the ASK run_sql result).

Each response keeps every field it had (additive change) and gains "contract" (the tag) and "metadata". Bumping a
version: copy the declaration, change what breaks compatibility, register both until the UI moved over.
apps/desktop/src/contracts.gen.ts is generated from this file: python scripts/gen-contract-types.py.
"""

from . import meta, meta_ask, meta_fin, meta_port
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

# Round-2 blocks of the metadata (optional: only the flows they describe carry them).

def _pit_summary_rules(p, path, errs):
    if p.get("coverage") == "complete" and p.get("missing"):
        errs.add(f"{path}.missing" if path else "missing", "coverage complete but components missing")
    if p.get("coverage") == "incomplete" and not p.get("missing"):
        errs.add(f"{path}.missing" if path else "missing", "coverage incomplete without the missing components")


STATEMENT_COLUMN = Obj("StatementColumnV1", {
    "key": F(Str(), doc="Column key as in columns[] (label|start|end)."),
    "label": F(Str()),
    "period_start": F(Null(Date()), doc="null for a balance sheet (instant) or a periods-view column keyed by its end."),
    "period_end": F(Null(Date())),
    "basis": F(Str(meta_fin.PERIOD_BASES),
               doc="instant (balance sheet), quarter (3 months), ytd (year to date), annual, ttm (trailing 12 months)."),
    "derived": F(Bool(), doc="Computed, not filed (CVM 4T* = year − 9 months YTD; SEC derived Q4)."),
    "available_at": F(Null(Str()), doc="CVM receipt date (DT_RECEB) / SEC first filing: when the column became public."),
    "version": F(Null(Num(integer=True, positive=True)), doc="CVM VERSAO used (the latest available); SEC 1."),
    "restated": F(Bool(), doc="The version used is a restatement (VERSAO > 1)."),
})

STATEMENT_META = Obj("StatementMetaV1", {
    "scale": F(Null(Str(meta_fin.SCALES)), doc="Money values in units, thousands (CVM MIL) or millions (SEC)."),
    "scale_factor": F(Null(Num(positive=True)), doc="Multiply a money value by this to get currency units."),
    "period_basis": F(Null(Str(meta_fin.PERIOD_BASES + ("mixed",))), doc="The columns' basis when they share one."),
    "columns": F(Arr(STATEMENT_COLUMN)),
}, doc="Accounting unit and period basis of a FIN answer.")

PIT_SUMMARY = Obj("PointInTimeSummaryV1", {
    "asof": F(Null(Date()), doc="Valuation as of this date (null: today's data)."),
    "mode": F(Str(meta_fin.PIT_MODES)),
    "coverage": F(Str(("complete", "incomplete"))),
    "missing": F(Arr(Str())),
    "hybrid": F(Arr(Str()), doc="Components filled with today's data (mode hybrid)."),
    "stale": F(Arr(Str()), doc="Market inputs 11–31 days older than asof."),
}, checks=(_pit_summary_rules,))

PORTFOLIO_META = Obj("PortfolioBasisV1", {
    "base_currency": F(Str(nonempty=True), doc="Currency of the portfolio figures (BRL)."),
    "currencies": F(Arr(Str()), doc="Currencies of the positions / entries."),
    "fx_basis": F(Str(), doc="How other currencies were converted, or that they were not."),
    "returns": F(Map(Str(("TWR", "MWR"))), doc="Field → method: TWR (external flows excluded) or MWR (XIRR)."),
    "external_flows": F(Str(), doc="What counts as money in / out (never as return)."),
    "valuation_date": F(Null(Str())),
    "missing_prices": F(Arr(Str()), doc="Held positions without a price (outside the market value)."),
    "excluded": F(Arr(Str()), doc="Entries / positions left out of the figures (other currencies…)."),
}, doc="Personal portfolio basis.")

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
    "statement": F(Null(STATEMENT_META), required=False, doc="FIN only: accounting scale and the basis of each column."),
    "point_in_time": F(Null(PIT_SUMMARY), required=False, doc="DCF / WACC only: the as-of date, mode and coverage (C07)."),
    "portfolio": F(Null(PORTFOLIO_META), required=False,
                   doc="LEDGER / PERF / RISK only: base currency, FX basis, return methods, external flows."),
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


# ------------------------------------------------------------------ flow 2: statements (FIN)

def _at(path, k):
    return f"{path}.{k}" if path else k


FIN_ROW = Obj("StatementRowV1", {
    "code": F(Str()),
    "label": F(Str()),
    "depth": F(Num(integer=True), required=False),
    "values": F(Map(Null(Num())), doc="Column key → value in metadata.statement.scale. A key absent or null = not "
                                      "reported (never 0); a reported zero is 0."),
    "unit": F(Str(), required=False, doc="RAT / KEY rows: pct, x, money or eps."),
    "sep": F(Bool(), required=False, doc="KEY: a blank separator row (no values)."),
}, open=True)

FIN_COL_FLAGS = Obj("StatementColumnFlagsV1", {
    "available_at": F(Null(Str())), "versao": F(Null(Num())), "derived": F(Bool()),
}, open=True)

FIN = Contract("fin", 1, (r"^/api/fin/([A-Za-z0-9._^=\-]+)$",), Obj("FinV1", {
    "security": F(SECURITY),
    "doc": F(Str(), doc="DFP / ITR (CVM) or 10-K / 10-Q (SEC)."),
    "stmt": F(Str(), doc="DRE, BPA, BPP, DFC_MI, RAT (ratios) or KEY (highlights)."),
    "year": F(Null(Num(integer=True)), required=False),
    "dt_refer": F(Null(Str()), required=False, doc="Newest period end."),
    "versao": F(Null(Num()), required=False, doc="CVM version of the newest column."),
    "escala": F(Null(Str()), required=False, doc="As filed: MIL (thousands) or UNIDADE; SEC: MI. See metadata.statement."),
    "scale_label": F(Null(Str()), required=False),
    "moeda": F(Null(Str()), required=False, doc="As filed (REAL, USD); ISO code in metadata.currency."),
    "available_at": F(Null(Str()), required=False, doc="Receipt / filing date of the newest column."),
    "columns": F(Arr(Str()), doc="Column keys 'label|start|end', newest first."),
    "col_meta": F(Null(Map(FIN_COL_FLAGS)), required=False, doc="Per column flags (null on RAT/KEY when the DRE had none)."),
    "rows": F(Arr(FIN_ROW)),
    "restated": F(Null(Bool()), required=False),
    "multi": F(Null(Bool()), required=False),
    "market_cap": F(Null(Num(positive=True)), required=False, doc="RAT / KEY: today's market value (null = unknown)."),
    "metadata": F(METADATA, ts_optional=True),
}, doc="GET /api/fin/<id>: financial statements as filed (FIN, DES, DCF inputs)."), meta_fin.fin,
    doc="Flow 2: statements (CVM DFP/ITR, SEC 10-K/10-Q).")


# ------------------------------------------------------------------ flow 2: DCF / WACC (C07 point in time)

def _num_or_none(v):
    return v if type(v) in (int, float) else None


def _mode_rules(mode, asof, items: dict, hybrid_list, path, where: str, errs):
    """historical: no input from today's data; hybrid: today's inputs are exactly the hybrid list, each marked, and
    there is at least one (C07). Shared by the DCF pit block and the WACC answer."""
    if mode == "current" and asof:
        errs.add(_at(path, "mode"), f"mode current with asof {asof}")
    if mode in ("historical", "hybrid") and not asof:
        errs.add(_at(path, "asof"), f"mode {mode} without asof")
    current = sorted(k for k, c in items.items() if type(c) is dict and c.get("basis") == "current")
    flagged = sorted(k for k, c in items.items() if type(c) is dict and c.get("hybrid"))
    if mode == "historical":
        for k in sorted(set(current) | set(flagged)):
            errs.add(_at(path, f"{where}.{k}"), "today's data (basis current / hybrid) in historical mode")
    elif mode == "hybrid":
        hl = sorted(str(x) for x in hybrid_list or [])
        if not hl:
            errs.add(_at(path, "mode"), "mode hybrid with an empty hybrid list")
        if current != hl:
            errs.add(_at(path, where), f"basis current {current} differs from the hybrid list {hl}")
        for k in current:
            if not items[k].get("hybrid"):
                errs.add(_at(path, f"{where}.{k}.hybrid"), "a current value in hybrid mode must be marked hybrid")


def pit_required(comps: dict) -> list[str]:
    """Components a complete DCF needs (docs/dcf-point-in-time.md): statements, net debt (FCFF) or book equity (RIM),
    shares, price, the rate and — unless the user typed the rate — its parts (RIM: the Ke parts; FCFF: kd only when
    D > 0)."""
    rim = "ke" in comps and "wacc" not in comps
    req = ["filings", "equity" if rim else "net_debt", "shares", "price", "ke" if rim else "wacc"]
    if (comps.get("ke" if rim else "wacc") or {}).get("basis") != "user":
        req += ["rf", "beta", "erp", "crp"] + ([] if rim else ["tax", "e", "d"])
        d = _num_or_none((comps.get("d") or {}).get("value"))
        if not rim and (d is None or d > 0):
            req.append("kd")
    return req


def _pit_rules(p, path, errs):
    """A component's basis says whether it has a value; nothing historical is dated after asof; the mode matches the
    components; complete coverage has every required component (C07)."""
    asof = p.get("asof")
    comps = p.get("components") if type(p.get("components")) is dict else {}
    _mode_rules(p.get("mode"), asof, comps, p.get("hybrid"), path, "components", errs)
    if p.get("coverage") == "complete":
        if p.get("missing"):
            errs.add(_at(path, "missing"), "coverage complete but components missing")
        for k in pit_required(comps):
            if (comps.get(k) or {}).get("basis", "missing") == "missing":
                errs.add(_at(path, f"components.{k}"), "required component missing while coverage is complete")
    for k, c in comps.items():
        if type(c) is not dict:
            continue
        if c.get("basis") == "missing" and c.get("value") is not None:
            errs.add(_at(path, f"components.{k}"), "basis missing with a value")
        if c.get("value") is None and c.get("basis") not in ("missing", None):
            errs.add(_at(path, f"components.{k}"), f"no value but basis {c.get('basis')} (a missing value is basis missing)")
        if asof and c.get("basis") == "historical" and c.get("date") and str(c["date"])[:10] > asof:
            errs.add(_at(path, f"components.{k}.date"), f"{c['date']} after asof {asof}: not point in time")
        if asof and not c.get("hybrid") and c.get("available_at") and str(c["available_at"])[:10] > asof:
            errs.add(_at(path, f"components.{k}.available_at"), f"{c['available_at']} after asof {asof}")


PIT_COMPONENT = Obj("PitComponentV1", {
    "value": F(Any(), doc="A number, a label (filings) or null."),
    "date": F(Null(Str()), doc="Date of the value (null: undated convention or user assumption)."),
    "source": F(Null(Str())),
    "basis": F(Str(meta_fin.PIT_BASES),
               doc="historical (≤ asof), current (today's data), convention, user, derived (the rate) or missing."),
    "hybrid": F(Bool(), required=False, doc="A current value filling a historical gap (mode hybrid)."),
    "events": F(Arr(Any()), required=False, doc="Share events used to put the price / count in as-traded units."),
}, open=True)

PIT = Obj("DcfPointInTimeV1", {
    "asof": F(Null(Date())),
    "mode": F(Str(meta_fin.PIT_MODES), doc="Mode actually used: current (no asof), historical, or hybrid."),
    "mode_requested": F(Null(Str(("historical", "hybrid")))),
    "valuation_date": F(Null(Date())),
    "coverage": F(Str(("complete", "incomplete"))),
    "missing": F(Arr(Str())),
    "hybrid": F(Arr(Str())),
    "user": F(Arr(Str())),
    "future_refused": F(Arr(Str())),
    "too_old": F(Arr(Str())),
    "stale": F(Arr(Str())),
    "unverified": F(Arr(Str())),
    "share_scale": F(Null(Str()), doc="ok, scaled or unverified."),
    "unverified_reason": F(Null(Str())),
    "undated_excluded": F(Arr(Str())),
    "components": F(Map(PIT_COMPONENT), doc="Every input: value, date, source, basis (docs/dcf-point-in-time.md)."),
}, checks=(_pit_rules,), doc="C07: what the valuation is as of, and where each input comes from.")

FILING = Obj("DcfFilingV1", {
    "label": F(Null(Str()), required=False), "doc": F(Null(Str()), required=False),
    "dt_refer": F(Null(Str()), required=False), "versao": F(Null(Num()), required=False),
    "available_at": F(Null(Str()), required=False, doc="CVM DT_RECEB / SEC filed: when the filing became public."),
}, open=True)

DCF_BASIS = Obj("DcfBasisV1", {
    "filings": F(Arr(FILING)),
    "sources": F(Arr(Str())),
    "valuation_date": F(Date()),
    "price": F(Null(Obj("DcfPriceV1", {"price": F(Null(Num(positive=True)), required=False),
                                       "date": F(Null(Str()), required=False)}, open=True))),
    "asof": F(Null(Str()), required=False),
}, open=True)

DCF_VALUATION = Obj("DcfValuationV1", {
    "per_share": F(Null(Num()), required=False),
    "upside": F(Null(Num()), required=False, doc="% vs price; null without a price (never 0)."),
    "price": F(Null(Num(positive=True)), required=False),
    "method": F(Str(), required=False),
}, open=True)


def _dcf_rules(d, path, errs):
    """As of a date: every filing received and ending by then; the price, balance sheet and share count dated by then
    unless that component is a marked hybrid fallback."""
    pit = d.get("pit") if type(d.get("pit")) is dict else {}
    asof = pit.get("asof")
    if not asof:
        return
    basis = d.get("basis") if type(d.get("basis")) is dict else {}
    comps = pit.get("components") if type(pit.get("components")) is dict else {}
    for i, f in enumerate(basis.get("filings") or []):
        if type(f) is not dict:
            continue
        if not f.get("available_at") or str(f["available_at"])[:10] > asof:
            errs.add(_at(path, f"basis.filings[{i}].available_at"),
                     f"{f.get('available_at')!r}: a filing used as of {asof} must be received by then")
        if f.get("dt_refer") and str(f["dt_refer"])[:10] > asof:
            errs.add(_at(path, f"basis.filings[{i}].dt_refer"), f"{f['dt_refer']}: a period ending after asof {asof}")

    def hyb(k, block):
        return bool((comps.get(k) or {}).get("hybrid")) or bool((block or {}).get("hybrid"))
    px = basis.get("price") if type(basis.get("price")) is dict else None
    if px and px.get("date") and str(px["date"])[:10] > asof and not hyb("price", px):
        errs.add(_at(path, "basis.price.date"), f"{px['date']} after asof {asof}")
    for k in ("balance", "shares"):
        b = basis.get(k) if type(basis.get(k)) is dict else None
        if not b or hyb("shares" if k == "shares" else "net_debt", b):
            continue
        for f in ("available_at", "date", "dt_refer"):
            if b.get(f) and str(b[f])[:10] > asof:
                errs.add(_at(path, f"basis.{k}.{f}"), f"{b[f]} after asof {asof}")


DCF = Contract("dcf", 1, (r"^/api/dcf/([A-Za-z0-9.\-]+)/calc$", r"^/api/dcf/([A-Za-z0-9.\-]+)$"), Obj("DcfV1", {
    "ticker": F(Str()),
    "market": F(Str()),
    "name": F(Null(Str()), required=False),
    "currency": F(Null(Str())),
    "model": F(Str(("fcff", "rim"))),
    "history": F(Arr(Obj("DcfHistoryV1", {"label": F(Str(), required=False)}, open=True))),
    "inputs": F(Map(Any()), required=False),
    "valuation": F(Null(DCF_VALUATION)),
    "basis": F(DCF_BASIS),
    "pit": F(PIT),
    "errors": F(Map(Any())),
    "warnings": F(Arr(Any())),
    "computed_at": F(Str()),
    "built_at": F(Null(Str()), required=False),
    "metadata": F(METADATA, ts_optional=True),
}, open=True, checks=(_dcf_rules,), doc="GET /api/dcf/<T>[/calc]: DCF / RIM valuation (C07: as of a date)."),
    meta_fin.dcf, doc="Flow 2: DCF valuation with its point-in-time block.")


WACC_PARAMS = ("rf", "beta", "erp", "crp", "kd", "tax", "infl", "e", "d")  # = wacc.PARAMS


def wacc_required(inputs: dict) -> list[str]:
    """What the WACC needs (wacc.wacc): every parameter but the optional infl; kd unless D is a number <= 0."""
    d = _num_or_none((inputs.get("d") or {}).get("value"))
    return [k for k in WACC_PARAMS if k != "infl" and not (k == "kd" and d is not None and d <= 0)]


def _wacc_rules(w, path, errs):
    asof = w.get("asof")
    inputs = w.get("inputs") if type(w.get("inputs")) is dict else {}
    cov0 = w.get("coverage") if type(w.get("coverage")) is dict else {}
    _mode_rules(w.get("mode"), asof, inputs, cov0.get("hybrid"), path, "inputs", errs)
    req = wacc_required(inputs)
    if cov0.get("status") == "complete":
        for k in req:
            if (inputs.get(k) or {}).get("basis", "missing") == "missing":
                errs.add(_at(path, f"inputs.{k}"), "required input missing while coverage is complete")
    res0 = w.get("result") if type(w.get("result")) is dict else {}
    if type(res0.get("wacc")) in (int, float):
        for k in req:
            if (inputs.get(k) or {}).get("value") is None:
                errs.add(_at(path, "result.wacc"), f"a WACC without {k} (every required input must have a value)")
    for k, x in inputs.items():
        if type(x) is not dict:
            continue
        if (x.get("value") is None) != (x.get("basis") == "missing"):
            errs.add(_at(path, f"inputs.{k}"), f"value {x.get('value')!r} with basis {x.get('basis')!r}")
        if asof and x.get("basis") == "historical" and x.get("date") and str(x["date"])[:10] > asof:
            errs.add(_at(path, f"inputs.{k}.date"), f"{x['date']} after asof {asof}: not point in time")
    cov = w.get("coverage") if type(w.get("coverage")) is dict else {}
    res = w.get("result") if type(w.get("result")) is dict else {}
    if cov.get("status") == "incomplete" and type(res.get("wacc")) in (int, float):
        errs.add(_at(path, "result.wacc"), "a WACC with incomplete coverage (no silent today, C07)")


WACC_INPUT = Obj("WaccInputV1", {
    "value": F(Null(Num())),
    "default": F(Null(Num()), required=False),
    "source": F(Null(Str()), required=False),
    "date": F(Null(Str()), required=False),
    "basis": F(Str(meta_fin.PIT_BASES)),
    "edited": F(Bool()),
    "hybrid": F(Bool()),
}, open=True)

WACC_COVERAGE = Obj("WaccCoverageV1", {
    "status": F(Str(("complete", "incomplete"))),
    "missing": F(Arr(Str())),
    "stale": F(Arr(Str())),
    "too_old": F(Arr(Str())),
    "hybrid": F(Arr(Str())),
    "future_refused": F(Arr(Str())),
}, open=True)

WACC = Contract("wacc", 1, (r"^/api/wacc/([A-Za-z0-9.\-]+)$",), Obj("WaccV1", {
    "ticker": F(Str()),
    "market": F(Str()),
    "currency": F(Null(Str())),
    "inputs": F(Map(WACC_INPUT), doc="rf, beta, erp, crp, kd, tax, infl, e, d: value, date, source, basis."),
    "result": F(Obj("WaccResultV1", {"wacc": F(Null(Num())), "ke": F(Null(Num()))}, open=True)),
    "coverage": F(WACC_COVERAGE),
    "mode": F(Str(meta_fin.PIT_MODES)),
    "asof": F(Null(Date())),
    "as_of": F(Date()),
    "errors": F(Map(Any())),
    "notes": F(Arr(Str())),
    "metadata": F(METADATA, ts_optional=True),
}, open=True, checks=(_wacc_rules,), doc="GET /api/wacc/<T>: WACC with each input's date and basis (C07)."),
    meta_fin.wacc, doc="Flow 2: WACC.")

CASE_SUMMARY = Obj("DcfCaseSummaryV1", {
    "asof": F(Null(Str()), required=False),
    "mode": F(Null(Str()), required=False),
    "valuation_date": F(Null(Str()), required=False),
    "coverage": F(Null(Str()), required=False),
    "per_share": F(Null(Num()), required=False),
    "upside": F(Null(Num()), required=False),
    "restore": F(Null(Obj("DcfCaseRestoreV1", {"asof": F(Null(Str())), "mode": F(Str())})), required=False,
                 doc="How to reopen the case as valued (absent: saved before C07, recomputes on today's data)."),
    "error": F(Str(), required=False, doc="The case could not be valued when it was saved."),
}, open=True)

CASE = Obj("DcfCaseV1", {
    "id": F(Num(integer=True, positive=True)),
    "ticker": F(Str()),
    "name": F(Str()),
    "version": F(Num(integer=True, positive=True)),
    "created_at": F(Str()),
    "note": F(Null(Str()), required=False),
    "summary": F(Null(CASE_SUMMARY)),
    "assumptions": F(Map(Any()), required=False),
    "versions": F(Num(integer=True, positive=True), required=False, doc="List view: how many versions the name has."),
}, open=True)

DCF_CASES = Contract("dcf_cases", 1, (r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$",), Obj("DcfCasesV1", {
    "ticker": F(Str()),
    "name": F(Str(), required=False),
    "cases": F(Arr(CASE), required=False, doc="Latest version of each name."),
    "versions": F(Arr(CASE), required=False, doc="?name=: every version of that name."),
    "case": F(CASE, required=False, doc="?id=: one case with its assumptions."),
    "metadata": F(METADATA, ts_optional=True),
}, doc="GET /api/dcf/<T>/cases: the user's saved DCF cases (personal)."), meta_fin.dcf_cases,
    doc="Flow 2: saved DCF cases (personal data).")


# ------------------------------------------------------------------ flow 3: ledger, performance, risk (personal)

def _ledger_rules(entry, path, errs):
    k = entry.get("kind")
    if k in ("BUY", "SELL") and not (type(entry.get("qty")) in (int, float) and entry["qty"] > 0):
        errs.add(_at(path, "qty"), f"{k} with qty {entry.get('qty')!r}")
    if k == "SPLIT" and not (type(entry.get("price")) in (int, float) and entry["price"] > 0):
        errs.add(_at(path, "price"), f"SPLIT ratio {entry.get('price')!r} (must be > 0)")


LEDGER_ENTRY = Obj("LedgerEntryV1", {
    "id": F(Num(integer=True, positive=True)),
    "trade_date": F(Date()),
    "account": F(Str()),
    "kind": F(Str(meta_port.LEDGER_KINDS)),
    "ticker": F(Null(Str())),
    "qty": F(Num(), doc="BUY/SELL: shares (> 0); SPLIT: unused; 0 for cash entries (not applicable)."),
    "price": F(Num(), doc="BUY/SELL: price; SPLIT: the ratio; 0 for cash entries (not applicable)."),
    "amount": F(Num(), doc="Signed cash effect in `currency` (BUY < 0, SELL/DIVIDEND/DEPOSIT > 0)."),
    "currency": F(Str(nonempty=True)),
    "note": F(Null(Str()), required=False),
    "reverses_id": F(Null(Num(integer=True, positive=True)), required=False),
    "created_at": F(Null(Str()), required=False),
}, open=True, checks=(_ledger_rules,))

POSITION = Obj("LedgerPositionV1", {
    "account": F(Str()),
    "ticker": F(Str()),
    "qty": F(Num()),
    "avg": F(Num(), doc="Weighted-average cost in the position's currency."),
    "realized": F(Num()),
    "income": F(Num()),
    "currency": F(Str(nonempty=True)),
    "cost": F(Num()),
    "last": F(Num(positive=True), required=False, doc="Last close; absent = no price (outside market_value), never 0."),
    "last_date": F(Date(), required=False),
    "price_source": F(Null(Str()), required=False),
    "mv": F(Num(), required=False, doc="Market value in the position's currency."),
    "unrealized": F(Num(), required=False),
    "fx_rate": F(Num(positive=True), required=False, doc="BRL per unit of the currency (1 for BRL): PTAX on or before last_date."),
    "fx_date": F(Date(), required=False),
    "mv_brl": F(Num(), required=False, doc="mv × fx_rate."),
}, open=True)


def _ledger_totals(p, path, errs):
    """A BRL total is never an unconverted sum: null with its reason when a rate is missing."""
    for k in ("market_value", "income"):
        if k in p and p[k] is None and not str(p.get(f"{k}_reason") or "").strip():
            errs.add(_at(path, f"{k}_reason"), f"{k} is null without a reason")
    if type(p.get("market_value")) in (int, float):
        for i, x in enumerate(p.get("positions") or []):
            if type(x) is dict and "mv" in x and "mv_brl" not in x:
                errs.add(_at(path, f"positions[{i}].mv_brl"), "market_value in BRL counts a position that was not converted")


FX_USED = Obj("FxRateUsedV1", {"rate": F(Num(positive=True)), "date": F(Date()), "source": F(Str())})

LEDGER = Contract("ledger", 1, (r"^/api/ledger$",), Obj("LedgerV1", {
    "entries": F(Arr(LEDGER_ENTRY)),
    "positions": F(Arr(POSITION)),
    "cash": F(Arr(Obj("LedgerCashV1", {"account": F(Str()), "currency": F(Str()), "balance": F(Num())}))),
    "market_value": F(Null(Num()), doc="BRL: each priced position's mv at the latest PTAX sell on or before its last_date; "
                                       "null (with market_value_reason) when a rate is missing — never an unconverted sum."),
    "market_value_reason": F(Null(Str()), required=False),
    "market_value_by_currency": F(Map(Num()), required=False, doc="Market value per currency (local, unconverted)."),
    "base_currency": F(Str(), required=False),
    "fx": F(Map(FX_USED), required=False, doc="Currency → PTAX used for market_value (the newest one)."),
    "income": F(Null(Num()), doc="BRL: DIVIDEND/JCP, each at its date's PTAX; null with income_reason without a rate."),
    "income_reason": F(Null(Str()), required=False),
    "mwr": F(Null(Num()), doc="Money-weighted return (XIRR) of the flows in BRL at each date's PTAX; null when it "
                              "cannot be solved or a rate is missing (mwr_reason)."),
    "mwr_reason": F(Null(Str()), required=False),
    "basis": F(Str()),
    "note": F(Str()),
    "metadata": F(METADATA, ts_optional=True),
}, checks=(_ledger_totals,), doc="GET /api/ledger: entries and positions (LEDGER, PORT)."), meta_port.ledger,
    doc="Flow 3: ledger and positions (personal data).")


def _perf_lengths(p, path, errs):
    n = len(p["dates"]) if type(p.get("dates")) is list else None
    for k in ("port", "cdi", "bench"):
        if n is not None and type(p.get(k)) is list and len(p[k]) != n:
            errs.add(_at(path, k), f"{len(p[k])} values for {n} dates")


PERF_METRICS = Obj("PerfMetricsV1", {
    "twr": F(Null(Num()), doc="Time-weighted return of the period (external flows excluded)."),
    "twr_ann": F(Null(Num()), doc="Annualised TWR (null under one year)."),
    "mwr": F(Null(Num()), doc="Money-weighted return (XIRR) since the first entry, not of the period (BRL at PTAX)."),
    "mwr_reason": F(Null(Str()), required=False, doc="Why mwr is null when a rate is missing."),
    "cdi": F(Null(Num())), "bench": F(Null(Num())), "pct_cdi": F(Null(Num())),
    "vol": F(Null(Num(nonneg=True))), "max_drawdown": F(Null(Num(le=0))),
    "days": F(Num(integer=True, nonneg=True)), "since": F(Date()),
}, open=True)

_PERF_SERIES = {
    "empty": F(Bool(), required=False, doc="No ledger entries: nothing else is present."),
    "dates": F(Arr(Date(), ascending=True), required=False),
    "port": F(Arr(Null(Num())), required=False, doc="Portfolio TWR index, 1.0 on dates[0]."),
    "cdi": F(Arr(Null(Num())), required=False),
    "bench": F(Null(Arr(Null(Num()))), required=False),
    "bench_id": F(Str(), required=False),
    "bench_label": F(Null(Str()), required=False),
    "period": F(Str(), required=False),
    "mode": F(Str(("conta", "carteira")), required=False,
              doc="conta: DEPOSIT/WITHDRAW are the external flows; carteira: each BUY is new money."),
    "excluded": F(Arr(Str()), required=False, doc="Non-BRL entries left out (no FX conversion)."),
    "errors": F(Map(Str()), required=False, doc="Ticker → why it has no price history (valued at its trade price)."),
    "currency_mode": F(Str(), required=False), "base_currency": F(Str(), required=False),
    "currencies": F(Arr(Str()), required=False), "fx_basis": F(Str(), required=False),
    "fx_carried_days": F(Num(integer=True, nonneg=True), required=False),
    "fx_errors": F(Map(Str()), required=False), "cash_by_currency": F(Map(Num()), required=False),
    "reconciliation_notes": F(Arr(Any()), required=False),
}

PERF = Contract("perf", 1, (r"^/api/perf$",), Obj("PerfV1", {
    **_PERF_SERIES,
    "value": F(Num(), required=False, doc="Book value on the last day (BRL)."),
    "metrics": F(PERF_METRICS, required=False),
    "monthly": F(Arr(Obj("PerfMonthV1", {"month": F(Str())}, open=True)), required=False),
    "metadata": F(METADATA, ts_optional=True),
}, checks=(_perf_lengths,), doc="GET /api/perf: TWR of the ledger vs CDI and a benchmark (PERF, PORT)."),
    meta_port.perf, doc="Flow 3: performance (personal data).")

PERF_STATS = Contract("perf_stats", 1, (r"^/api/perf/stats$",), Obj("PerfStatsV1", {
    **_PERF_SERIES,
    "short": F(Bool(), required=False, doc="Under 3 days of history: only dates and bench_label."),
    "summary": F(Map(Any()), required=False),
    "metadata": F(METADATA, ts_optional=True),
}, open=True, checks=(_perf_lengths,), doc="GET /api/perf/stats: PERF statistics page."),
    meta_port.perf, doc="Flow 3: performance statistics (personal data).")

RISK_POSITION = Obj("RiskPositionV1", {
    "ticker": F(Str()),
    "currency": F(Str(), doc="Currency of the holding (USD converted to BRL at PTAX)."),
    "qty": F(Num()),
    "price": F(Num(positive=True), doc="Last close in BRL; a holding without one is in unpriced, never 0."),
    "price_date": F(Date()),
    "mv": F(Num()),
    "weight": F(Num()),
    "modelled": F(Bool()),
}, open=True)

RISK = Contract("risk", 1, (r"^/api/risk$",), Obj("RiskV1", {
    "empty": F(Bool(), required=False),
    "value": F(Num(), required=False, doc="Invested value in BRL (cash left out)."),
    "value_modelled": F(Num(), required=False),
    "coverage": F(Num(nonneg=True, le=1), required=False, doc="Share of the value in the VaR model."),
    "since": F(Date(), required=False), "until": F(Date(), required=False),
    "metrics": F(Map(Null(Num())), required=False),
    "positions": F(Arr(RISK_POSITION), required=False),
    "unpriced": F(Arr(Str()), required=False),
    "short_history": F(Arr(Str()), required=False),
    "excluded": F(Arr(Str()), required=False),
    "errors": F(Map(Str()), required=False),
    "fx_note": F(Null(Str()), required=False),
    "as_of": F(Date(), required=False),
    "window": F(Str(), required=False),
    "metadata": F(METADATA, ts_optional=True),
}, open=True, doc="GET /api/risk: VaR/ES, beta, stress of today's holdings (RISK)."), meta_port.risk,
    doc="Flow 3: risk (personal data).")


# ------------------------------------------------------------------ flow 5: ASK run_sql (in process, no route)

ASK_SQL = Contract("ask_sql", 1, (), Obj("AskSqlV1", {
    "sql": F(Str()),
    "columns": F(Arr(Str())),
    "rows": F(Arr(Arr(Any()))),
    "row_count": F(Num(integer=True, nonneg=True)),
    "truncated": F(Bool()),
    "tables": F(Arr(Str()), doc="Tables the statement read (SQLite authorizer)."),
    "metadata": F(METADATA, ts_optional=True),
}, open=True, doc="ASK run_sql result handed to the model (ai.run_sql)."), meta_ask.sql,
    doc="Flow 5: the ASK tool's SQL result carries source and date.")


CONTRACTS = [PRICES, TOTAL_RETURN, TRA, SERIES, CALC, FIN, DCF, WACC, DCF_CASES, LEDGER, PERF, PERF_STATS, RISK, ASK_SQL]
