"""FXFIX: central-bank FX fixings side by side, an in-house dollar index, and traded NDF / cross-currency basis.

Routes (public data):
  GET /api/fxfix?quote=USD|BRL|EM         latest fixing of each pair at each central bank, with the gaps between them
  GET /api/fxfix/pair?pair=USDBRL&days=   one pair's history at each source and its difference to the median
  GET /api/fxfix/index?basket=&years=     dollar index computed from the ECB reference rates
  GET /api/fxfix/ndf                      latest DTCC session: NDF forward points and traded basis (fxrates.py)

Sources: BCB PTAX (selling rate of the closing bulletin), ECB reference rates, and sources/cbank_fixings.py (majors
for USD and BRL; the emerging-market fixings - CFETS, TCMB, Bank of Israel, CNB, BNR, BNM, BCRA, TRM, dólar observado -
for quote=EM and for pairs of their own currency). Fixings
are struck at different hours of the day (London, Frankfurt, Warsaw, New York …), so a gap between two of them is
mostly the market moving, not an error. A gap is only computed between values of the same date.

Method:
  cross rate   base/quote = price of the base / price of the quote, both in the publisher's own currency
  median, gap  median over the sources that have the row's reference date (the latest date at least two of them share);
               gap = (value / median - 1) x 10,000 basis points
  index        chain linked from ECB rates: ln I(t) = ln I(t-1) + sum of w_i ln(s_i(t) / s_i(t-1)), s = units of
               currency i per US dollar, weights renormalised over the currencies quoted on both days; base 100 at the
               first day. BROAD = the Federal Reserve's broad-dollar weights of each year (H.10 weights page); the ECB
               does not quote ARS, CLP, COP, RUB, TWD or VND, so coverage is below 100% and is reported. The Saudi riyal
               is held at its 3.75 peg. G6 = the ICE U.S. Dollar Index formula (50.14348112 x the weighted geometric
               mean of EUR, JPY, GBP, CAD, SEK, CHF) on ECB rates, not ICE's own print. EQUAL = nine G10 currencies,
               one ninth each. BBG = the published Bloomberg Dollar Spot Index (BBDXY) weights (rebalanced each July)
               on Yahoo daily closes, chain linked geometrically: an approximation of BBDXY, not Bloomberg's print
               (Bloomberg's own fix is at 17:00 New York and its history before July 2025 uses other weights; this
               series holds the July 2025 weights before then). ICE's DXY (Yahoo DX-Y.NYB) is drawn beside it.

NDF and basis come from DTCC's public swap reports (trades, not quotes). There is no free source for EFP pricing."""

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from html.parser import HTMLParser
from statistics import median

from . import config
from .kvcache import cached
from .net import SourceError, get_bytes
from .sources import cbank_fixings as cbank

# pair -> currency whose price is taken against the quote currency
PAIRS = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "USDCHF", "USDCAD", "USDNOK", "USDSEK", "USDDKK", "USDCNY",
         "USDBRL", "USDMXN", "USDINR", "USDKRW", "USDZAR", "USDSGD", "USDHKD", "USDPLN"]
BRL_PAIRS = ["USDBRL", "EURBRL", "GBPBRL", "JPYBRL", "CHFBRL", "CADBRL", "AUDBRL", "NOKBRL", "SEKBRL", "DKKBRL", "CNYBRL",
             "MXNBRL", "PLNBRL"]
SOURCE_ORDER = ["ptax", "ecb", "fed", "boe", "boc", "norges", "riksbank", "nbp"]
EXTRA_SOURCES = {"ptax": {"name": "BCB PTAX", "base": "BRL", "time": "~13:00 Brasília",
                          "page": "https://www.bcb.gov.br/estabilidadefinanceira/historicocotacoes"},
                 "ecb": {"name": "ECB", "base": "EUR", "time": "14:15 Frankfurt",
                         "page": "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/"}}
TTL = 6 * 3600
WEIGHTS_URL = "https://www.federalreserve.gov/releases/h10/weights/default.htm"
COUNTRY_CCY = {
    "Argentina": "ARS", "Australia": "AUD", "Brazil": "BRL", "Canada": "CAD", "Chile": "CLP", "China": "CNY", "Colombia": "COP",
    "Euro Area": "EUR", "Hong Kong": "HKD", "India": "INR", "Indonesia": "IDR", "Israel": "ILS", "Japan": "JPY", "Korea": "KRW",
    "Malaysia": "MYR", "Mexico": "MXN", "Philippines": "PHP", "Russia": "RUB", "Saudi Arabia": "SAR", "Singapore": "SGD",
    "Sweden": "SEK", "Switzerland": "CHF", "Taiwan": "TWD", "Thailand": "THB", "United Kingdom": "GBP", "Vietnam": "VND",
}
PEGS = {"SAR": 3.75}
DXY_WEIGHTS = {"EUR": 0.576, "JPY": 0.136, "GBP": 0.119, "CAD": 0.091, "SEK": 0.042, "CHF": 0.036}
DXY_CONSTANT = 50.14348112
EQUAL_CCYS = ["EUR", "JPY", "GBP", "CHF", "CAD", "AUD", "NZD", "NOK", "SEK"]
BASKETS = ("BROAD", "G6", "EQUAL", "BBG")
# Bloomberg's published BBDXY weights in %, effective after the close of 30 June of each year
BBG_WEIGHTS = {
    "2025-07-01": {"EUR": 29.47, "JPY": 12.38, "CAD": 11.65, "GBP": 10.27, "MXN": 9.62, "CNH": 7.00, "CHF": 4.47,
                   "AUD": 4.39, "KRW": 3.16, "INR": 2.83, "SGD": 2.61, "TWD": 2.15},
    "2026-07-01": {"EUR": 29.01, "JPY": 12.80, "CAD": 11.01, "MXN": 9.83, "GBP": 8.98, "CNH": 7.00, "CHF": 5.41,
                   "AUD": 4.37, "KRW": 3.22, "INR": 3.14, "SGD": 2.73, "TWD": 2.50},
}
BBG_PAGE = "https://www.wisdomtree.com/us/media/bloomberg-us-dollar-index-updates"
INVERTED = ("EUR", "GBP", "AUD")  # Yahoo quotes these as dollars per unit
EM_PAIRS = ["USDCNY", "USDTRY", "USDILS", "USDCZK", "USDPLN", "USDRON", "USDHUF", "USDZAR", "USDMYR", "USDSGD", "USDHKD",
            "USDINR", "USDKRW", "USDTHB", "USDIDR", "USDPHP", "USDBRL", "USDMXN", "USDARS", "USDCOP", "USDCLP", "USDPEN"]
EM_SOURCE_ORDER = ["ptax", "ecb", "fed", "nbp", *cbank.EM_HOME]


def meta(source: str) -> dict:
    return {"id": source, **(EXTRA_SOURCES.get(source) or cbank.SOURCES[source])}


# ------------------------------------------------------------------ loading

def _ptax_table(ccys: list[str], days: int) -> dict:
    """{date: {ccy: BRL per unit}} from the closing PTAX bulletins (selling rate)."""
    from .sources import bcb_olinda
    today = date.today()
    out: dict[str, dict[str, float]] = {}
    for ccy in ccys:
        if ccy not in bcb_olinda.PTAX_CCYS:
            continue
        for b in bcb_olinda.ptax(ccy, today - timedelta(days=days), today, closing_only=True):
            if b.get("ask"):
                out.setdefault(b["date"], {"BRL": 1.0})[ccy] = b["ask"]
    if not out:
        raise SourceError(bcb_olinda.SOURCE_PTAX, "PTAX sem boletins / PTAX without bulletins")
    return out


def _ecb_table(days: int) -> dict:
    """{date: {ccy: EUR per unit}} from the ECB reference rates (published as units per euro)."""
    from .sources import ecb
    rates, _ = ecb.rates([], date.today() - timedelta(days=days))
    out: dict[str, dict[str, float]] = {}
    for ccy, series in rates.items():
        for d, v in series.items():
            if v:
                out.setdefault(d, {"EUR": 1.0})[ccy] = 1.0 / v
    if not out:
        raise SourceError("ECB", "sem taxas de referência / no reference rates")
    return out


def synthetic_table(source: str, days: int) -> dict:
    base = EXTRA_SOURCES[source]["base"]
    usd = {**cbank._USD, "KRW": 0.00072, "ZAR": 0.055, "SGD": 0.74, "HKD": 0.128, "INR": 0.012}
    out, day, i = {}, date.today(), 0
    while len(out) < max(5, min(days * 5 // 7, 500)):
        day -= timedelta(days=1)
        if day.weekday() >= 5:
            continue
        i += 1
        k = 1 + 0.002 * math.sin(i / 7) + (3e-4 if source == "ecb" else 0)
        out[day.isoformat()] = {c: (1.0 if c == base else v / usd[base] * (k if c != "USD" else 1.0)) for c, v in usd.items()}
    return dict(sorted(out.items()))


def table(source: str, days: int) -> dict:
    """{date: {ccy: price in the source's base}} of one source."""
    if source in cbank.SOURCES:
        return cbank.load(source, days)[0]
    if config.MODE == "fixtures":
        return synthetic_table(source, days)
    if source == "ecb":
        return cached(f"fxfix:ecb:{days}", TTL, lambda: _ecb_table(days))[0]
    ccys = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "DKK", "NOK", "SEK"]
    return cached(f"fxfix:ptax:{days}", TTL, lambda: _ptax_table(ccys, days))[0]


def cross(row: dict, pair: str) -> float | None:
    base, quote = pair[:3], pair[3:]
    a, b = row.get(base), row.get(quote)
    return a / b if a and b else None


def series_of(tbl: dict, pair: str) -> list[tuple[str, float]]:
    return [(d, v) for d in sorted(tbl) if (v := cross(tbl[d], pair)) is not None]


# ------------------------------------------------------------------ matrix and pair

def compare(cells: dict[str, tuple[str, float]]) -> dict:
    """{source: (date, value)} -> reference date (latest date at least two share), median and gaps in bp."""
    counts: dict[str, int] = {}
    for d, _ in cells.values():
        counts[d] = counts.get(d, 0) + 1
    shared = [d for d, n in counts.items() if n > 1]
    ref = max(shared) if shared else max(counts) if counts else None
    same = {s: v for s, (d, v) in cells.items() if d == ref}
    mid = median(same.values()) if len(same) > 1 else None
    gaps = {s: (v / mid - 1) * 1e4 for s, v in same.items()} if mid else {}
    return {"date": ref, "median": mid, "n": len(same), "gaps": gaps,
            "range_bp": max(gaps.values()) - min(gaps.values()) if gaps else None}


def on_date(tbl: dict, pair: str, day: str) -> tuple[str, float] | None:
    v = cross(tbl.get(day) or {}, pair)
    return (day, v) if v is not None else None


def matrix_rows(tables: dict[str, dict], pairs: list[str]) -> list[dict]:
    """One row per pair. Each source shows its value of the reference date; a source that has not published it yet (or
    stopped) shows its latest value with that older date, left out of the median."""
    out = []
    for pair in pairs:
        latest = {s: series_of(t, pair)[-1] for s, t in tables.items() if series_of(t, pair)}
        if not latest:
            continue
        ref = compare(latest)["date"]
        cells = {s: on_date(tables[s], pair, ref) or latest[s] for s in latest}
        got = compare(cells)
        out.append({"pair": pair, **{k: got[k] for k in ("date", "median", "n", "range_bp")},
                    "cells": {s: {"date": d, "value": v, "gap_bp": got["gaps"].get(s)} for s, (d, v) in cells.items()}})
    return out


def sources_for(pair: str) -> list[str]:
    """The publishers asked for a pair: the common eight plus the home fixing of an emerging currency in it."""
    return SOURCE_ORDER + [s for s, c in cbank.EM_HOME.items() if c in (pair[:3], pair[3:])]


def _tables(days: int, errors: list[str], sources: list[str] = SOURCE_ORDER) -> dict[str, dict]:
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {s: pool.submit(table, s, days) for s in sources}
    out = {}
    for s in sources:
        try:
            out[s] = jobs[s].result()
        except SourceError as e:
            errors.append(f"{meta(s)['name']}: {e}")
    return out


def matrix(q: dict) -> dict:
    quote = (q.get("quote") or "USD").upper()
    if quote not in ("USD", "BRL", "EM"):
        raise ValueError("quote: USD | BRL | EM")
    errors: list[str] = []
    order = EM_SOURCE_ORDER if quote == "EM" else SOURCE_ORDER
    tables = _tables(14, errors, order)
    rows = matrix_rows(tables, {"USD": PAIRS, "BRL": BRL_PAIRS, "EM": EM_PAIRS}[quote])
    if not rows:
        raise LookupError("; ".join(errors) or "sem fixings / no fixings")
    return {"quote": quote, "sources": [meta(s) for s in order if s in tables], "rows": rows, "errors": errors,
            "fixture": config.MODE == "fixtures"}


def pair_history(tables: dict[str, dict], pair: str) -> dict:
    series = {s: dict(v) for s, t in tables.items() if (v := series_of(t, pair))}
    days = sorted({d for v in series.values() for d in v})
    gaps: dict[str, list[float]] = {s: [] for s in series}
    rows = []
    for d in days:
        values = {s: v[d] for s, v in series.items() if d in v}
        mid = median(values.values()) if len(values) > 1 else None
        if mid:
            for s, v in values.items():
                gaps[s].append((v / mid - 1) * 1e4)
        rows.append({"date": d, "median": mid, "values": values})
    summary = [{"source": s, "n": len(g), "mean_abs_bp": sum(map(abs, g)) / len(g) if g else None,
                "mean_bp": sum(g) / len(g) if g else None, "max_abs_bp": max(map(abs, g)) if g else None,
                "last_date": max(series[s]), "last": series[s][max(series[s])]} for s, g in gaps.items()]
    return {"rows": rows, "summary": summary}


def pair(q: dict) -> dict:
    name = (q.get("pair") or "USDBRL").upper().replace("/", "")
    if len(name) != 6 or not name.isalpha() or name[:3] == name[3:]:
        raise ValueError("pair: AAABBB (ex. USDBRL) / e.g. USDBRL")
    try:
        days = int(q.get("days") or 90)
    except ValueError:
        raise ValueError("days: 7-365") from None
    days = max(7, min(365, days))
    errors: list[str] = []
    order = sources_for(name)
    tables = _tables(days, errors, order)
    got = pair_history(tables, name)
    if not got["rows"]:
        raise LookupError(f"nenhuma fonte cota {name} / no source quotes {name}")
    used = [s for s in order if any(x["source"] == s for x in got["summary"])]
    notes = []
    if "riksbank" in used:
        notes.append("Riksbank: só o último dia / latest day only")
    if "nbp" in used and days > 90:
        notes.append("NBP: no máximo 67 dias úteis / 67 business days at most")
    return {"pair": name, "days": days, "sources": [meta(s) for s in used], **got, "errors": errors, "notes": notes,
            "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ dollar index

class _Tables(HTMLParser):
    """Text of the cells of every table row."""

    def __init__(self):
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row:
            self.rows.append(self._row)
            self._row = None


def parse_weights(html: str) -> dict[str, dict[str, float]]:
    """{year: {currency: weight as a fraction}} from the H.10 broad-index weights table."""
    parser = _Tables()
    parser.feed(html)
    years: list[str] = []
    out: dict[str, dict[str, float]] = {}
    for row in parser.rows:
        head = row[0].lstrip("*").strip()
        if not years:
            if head.lower().startswith("country"):
                years = [c for c in row[1:] if c.isdigit() and len(c) == 4]
            continue
        ccy = COUNTRY_CCY.get(head)
        if not ccy:
            continue
        for year, cell in zip(years, row[1:]):
            try:
                out.setdefault(year, {})[ccy] = float(cell) / 100.0
            except ValueError:
                continue
    # the euro area and China alone are over a third of any year of the broad index
    if not out or any(sum(w.values()) < 0.9 for w in out.values()):
        raise SourceError("Federal Reserve", "tabela de pesos do H.10 mudou / H.10 weights table changed")
    return out


def synthetic_weights() -> dict:
    return {str(date.today().year): {"EUR": 0.21, "CNY": 0.14, "MXN": 0.14, "CAD": 0.13, "JPY": 0.06, "GBP": 0.05, "KRW": 0.04,
                                     "INR": 0.03, "CHF": 0.03, "BRL": 0.02, "SGD": 0.02, "HKD": 0.02, "AUD": 0.02, "SEK": 0.01, "ARS": 0.08}}


def weights() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_weights(), None, False
    return cached("fxfix:weights", 30 * 86400,
                  lambda: parse_weights(get_bytes(WEIGHTS_URL, "Federal Reserve").decode("utf-8", "replace")))


def per_usd(rates: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """ECB {ccy: {date: per EUR}} -> {date: {ccy: units per USD}}."""
    usd = rates.get("USD") or {}
    out: dict[str, dict[str, float]] = {}
    for d, per_eur_usd in sorted(usd.items()):
        if not per_eur_usd:
            continue
        row = {"EUR": 1.0 / per_eur_usd, **PEGS}
        for ccy, series in rates.items():
            v = series.get(d)
            if v and ccy != "USD":
                row[ccy] = v / per_eur_usd
        out[d] = row
    return out


def chain_index(table_: dict[str, dict[str, float]], weights_of, base: float = 100.0) -> list[tuple[str, float, float]]:
    """[(date, level, weight covered)]; weights_of(date) -> {ccy: weight}. Up = the dollar buys more."""
    out: list[tuple[str, float, float]] = []
    level, prev = base, None
    for d in sorted(table_):
        row = table_[d]
        if prev is None:
            prev = row
            total = sum(weights_of(d).values())
            covered = sum(w for c, w in weights_of(d).items() if c in row) / total if total else 0.0
            out.append((d, level, covered))
            continue
        w = weights_of(d)
        have = [c for c in w if c in row and c in prev]
        used = sum(w[c] for c in have)
        if not used:
            continue
        level *= math.exp(sum(w[c] * math.log(row[c] / prev[c]) for c in have) / used)
        prev = row
        total = sum(w.values())
        out.append((d, level, used / total if total else 0.0))
    return out


def dxy(row: dict[str, float]) -> float | None:
    if any(c not in row for c in DXY_WEIGHTS):
        return None
    level = DXY_CONSTANT
    for c, w in DXY_WEIGHTS.items():
        level *= row[c] ** w
    return level


def weights_for(all_weights: dict[str, dict[str, float]]):
    years = sorted(all_weights)

    def pick(d: str) -> dict[str, float]:
        year = d[:4]
        usable = [y for y in years if y <= year]
        return all_weights[usable[-1] if usable else years[0]]

    return pick


def bbg_weights(d: str) -> dict[str, float]:
    """Fractions of the weight set in force on a date (the first set before its own start)."""
    starts = sorted(BBG_WEIGHTS)
    usable = [x for x in starts if x <= d]
    w = BBG_WEIGHTS[usable[-1] if usable else starts[0]]
    return {c: v / 100 for c, v in w.items()}


def yahoo_per_usd(history: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """{ccy: {date: Yahoo close}} -> {date: {ccy: units per USD}}; a day needs at least the euro and the yen."""
    out: dict[str, dict[str, float]] = {}
    for ccy, series in history.items():
        for d, v in series.items():
            if v:
                out.setdefault(d, {})[ccy] = 1.0 / v if ccy in INVERTED else v
    return {d: row for d, row in sorted(out.items()) if "EUR" in row and "JPY" in row}


def yahoo_symbol(ccy: str) -> str:
    return f"{ccy}USD=X" if ccy in INVERTED else "DX-Y.NYB" if ccy == "DXY" else f"{ccy}=X"


def _yahoo_closes(ccys: list[str], start: date, errors: list[str]) -> tuple[dict, str | None, bool]:
    """({ccy: {date: close}}, oldest ingested_at, any stale)."""
    if config.MODE == "fixtures":
        level = {"EUR": 1.10, "JPY": 150.0, "CAD": 1.38, "MXN": 18.0, "GBP": 1.30, "CNH": 7.1, "CHF": 0.85, "AUD": 0.66,
                 "KRW": 1400.0, "INR": 88.0, "SGD": 1.30, "TWD": 32.0, "DXY": 100.0}
        out: dict[str, dict[str, float]] = {}
        day = date.today()
        for i in range((date.today() - start).days):
            day -= timedelta(days=1)
            if day.weekday() >= 5:
                continue
            for k, c in enumerate(ccys):
                out.setdefault(c, {})[day.isoformat()] = level[c] * (1 + 0.03 * math.sin((i + 40 * k) / 90))
        return out, None, False
    from .sources import yahoo
    out, ingested, stale = {}, [], False
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {c: pool.submit(yahoo.history, yahoo_symbol(c), start) for c in ccys}
    for c, job in jobs.items():
        try:
            got = job.result()
        except SourceError as e:
            errors.append(f"Yahoo {yahoo_symbol(c)}: {e}")
            continue
        out[c] = {b[0]: b[4] for b in got["bars"] if b[0] >= start.isoformat() and b[4]}
        ingested.append(got.get("ingested_at"))
        stale = stale or bool(got.get("stale"))
    return out, min((x for x in ingested if x), default=None), stale


def _bbg_index(years: int, errors: list[str]) -> dict:
    start = date.today() - timedelta(days=365 * years + 7)
    ccys = sorted(bbg_weights(date.today().isoformat()))
    closes, ingested, stale = _yahoo_closes([*ccys, "DXY"], start, errors)
    missing = [c for c in ccys if not closes.get(c)]
    if len(missing) > 2 or "EUR" in missing or "JPY" in missing:
        raise LookupError("; ".join(errors) or "sem histórico do Yahoo / no Yahoo history")
    table_ = yahoo_per_usd({c: closes[c] for c in ccys if closes.get(c)})
    series = chain_index(table_, bbg_weights)
    if len(series) < 2:
        raise LookupError("histórico insuficiente do Yahoo / not enough Yahoo history")
    return {"series": series, "last_row": table_[series[-1][0]], "market": _dxy_market(closes, series),
            "weights_source": {"source": "Bloomberg (publicados / published)", "url": BBG_PAGE, "ingested_at": ingested, "stale": stale}}


def _dxy_market(closes: dict, series: list) -> dict | None:
    """ICE's DXY rescaled to start where the computed series starts, to draw them together."""
    ice = sorted((d, v) for d, v in (closes.get("DXY") or {}).items() if d >= series[0][0])
    if not ice:
        return None
    scale = series[0][1] / ice[0][1]
    return {"id": "DXY", "name": "ICE U.S. Dollar Index", "source": "Yahoo Finance DX-Y.NYB",
            "series": [[d, round(v * scale, 4)] for d, v in ice], "last_raw": ice[-1][1], "date": ice[-1][0],
            "changes": changes(ice)}


def _ecb_history(ccys: list[str], years: int) -> dict:
    """{date: {ccy: units per USD}} from the ECB."""
    if config.MODE == "fixtures":
        got: dict[str, dict[str, float]] = {}
        level = {"USD": 1.10, "JPY": 165.0, "GBP": 0.85, "CNY": 7.9, "BRL": 6.0, "CAD": 1.5, "MXN": 20.0, "SEK": 11.3, "CHF": 0.95}
        day = date.today()
        for i in range(years * 250):
            day -= timedelta(days=1)
            for k, (c, v) in enumerate(level.items()):
                got.setdefault(c, {})[day.isoformat()] = v * (1 + 0.03 * math.sin((i + 40 * k) / 90))
        return per_usd(got)
    from .sources import ecb
    start = date.today() - timedelta(days=365 * years + 7)

    def fetch():
        rates, _ = ecb.rates(ccys, start)
        if not rates.get("USD"):
            raise SourceError("ECB", "sem a taxa do dólar / no dollar rate")
        return per_usd(rates)

    return cached(f"fxfix:ecbh:{years}:{'+'.join(sorted(ccys))}", TTL, fetch)[0]


def index(q: dict) -> dict:
    basket = (q.get("basket") or "BROAD").upper()
    if basket not in BASKETS:
        raise ValueError(f"basket: {' '.join(BASKETS)}")
    try:
        years = int(q.get("years") or 5)
    except ValueError:
        raise ValueError("years: 1-20") from None
    years = max(1, min(20, years))
    errors: list[str] = []
    if basket == "BBG":
        got = _bbg_index(years, errors)
        series = got["series"]
        last_date, last, coverage = series[-1]
        current = bbg_weights(date.today().isoformat())
        return {"basket": basket, "years": years, "date": last_date, "value": last, "coverage": coverage,
                "series": [[d, round(v, 4)] for d, v, _ in series],
                "weights": [{"ccy": c, "weight": w, "quoted": c in got["last_row"]} for c, w in sorted(current.items(), key=lambda x: -x[1])],
                "changes": changes([(d, v) for d, v, _ in series]), "weights_source": got["weights_source"], "fed": None,
                "market": got["market"], "errors": errors, "fixture": config.MODE == "fixtures"}
    weights_meta = None
    if basket == "BROAD":
        all_weights, ingested, stale = weights()
        pick = weights_for(all_weights)
        weights_meta = {"source": "Federal Reserve H.10", "url": WEIGHTS_URL, "ingested_at": ingested, "stale": stale}
    elif basket == "G6":
        pick = lambda d: DXY_WEIGHTS  # noqa: E731
    else:
        pick = lambda d: {c: 1 / len(EQUAL_CCYS) for c in EQUAL_CCYS}  # noqa: E731
    current = pick(date.today().isoformat())
    wanted = sorted({"USD", *DXY_WEIGHTS, *EQUAL_CCYS, *COUNTRY_CCY.values()} - {"EUR"} - set(PEGS)) if basket == "BROAD" \
        else sorted({"USD", *current} - {"EUR"})
    table_ = _ecb_history(wanted, years)
    if basket == "G6":
        series = [(d, v, 1.0) for d in sorted(table_) if (v := dxy(table_[d])) is not None]
    else:
        series = chain_index(table_, pick)
    if len(series) < 2:
        raise LookupError("histórico insuficiente do BCE / not enough ECB history")
    last_date, last, coverage = series[-1]
    latest_row = table_[last_date]
    out: dict = {"basket": basket, "years": years, "date": last_date, "value": last, "coverage": coverage,
                 "series": [[d, round(v, 4)] for d, v, _ in series],
                 "weights": [{"ccy": c, "weight": w, "quoted": c in latest_row} for c, w in sorted(current.items(), key=lambda x: -x[1])],
                 "changes": changes([(d, v) for d, v, _ in series]), "weights_source": weights_meta, "fed": None, "market": None,
                 "errors": errors,
                 "fixture": config.MODE == "fixtures"}
    if basket == "G6":  # ICE's own print beside the formula on ECB rates
        out["market"] = _dxy_market(_yahoo_closes(["DXY"], date.fromisoformat(series[0][0]), errors)[0], series)
    if basket == "BROAD" and config.MODE != "fixtures":
        try:
            from .sources import fred
            got, ingested, stale = fred.public_many(["DTWEXBGS"], series[0][0])
            fed = got.get("DTWEXBGS") or []
            if fed:
                scale = series[0][1] / fed[0][1]
                out["fed"] = {"id": "DTWEXBGS", "series": [[d, round(v * scale, 4)] for d, v in fed], "last_raw": fed[-1][1],
                              "date": fed[-1][0], "changes": changes(fed), "source": "FRED", "ingested_at": ingested, "stale": stale}
        except SourceError as e:
            errors.append(f"FRED DTWEXBGS: {e}")
    return out


def changes(series: list) -> dict:
    """Fractional change over 1 week, 1 month, 3 months, 1 year and since the start of the year."""
    if not series:
        return {}
    last_date, last = series[-1][0], series[-1][1]
    day = date.fromisoformat(last_date)

    def since(cut: str) -> float | None:
        before = [v for d, v in series if d <= cut]
        return last / before[-1] - 1 if before and before[-1] else None

    return {"1w": since((day - timedelta(days=7)).isoformat()), "1m": since((day - timedelta(days=30)).isoformat()),
            "3m": since((day - timedelta(days=91)).isoformat()), "1y": since((day - timedelta(days=365)).isoformat()),
            "ytd": since(f"{day.year - 1}-12-31")}


# ------------------------------------------------------------------ NDF and basis (DTCC)

def ndf(q: dict) -> dict:
    from . import fxrates
    today = date.today()
    out: dict = {"ndf": [], "basis": [], "errors": [], "fixture": config.MODE == "fixtures",
                 "note": "negócios reportados à DTCC, não cotações / trades reported to DTCC, not quotes"}
    for ccy in sorted(fxrates.NDF_CCYS):
        try:
            got = fxrates.sdr_ndf("USD", ccy, today)
        except SourceError as e:
            out["errors"].append(f"{ccy}: {e}")
            continue
        if got and got.get("rows"):
            out["ndf"].append({"pair": f"USD{ccy}", **got})
    days = fxrates.sessions(today)
    ccys = sorted({c for s in days for c in (s.get("xccy") or {})})
    for ccy in ccys:
        points = fxrates.basis_points(days, ccy)
        if points:
            out["basis"].append({"ccy": ccy, "points": [{"years": y, "bp": bp, "trades": n, "session": s} for y, bp, n, s in points]})
    if not out["ndf"] and not out["basis"]:
        raise LookupError("; ".join(out["errors"]) or "sem negócios na DTCC / no DTCC trades")
    return out


ROUTES_GET = [
    (r"^/api/fxfix$", matrix),
    (r"^/api/fxfix/pair$", pair),
    (r"^/api/fxfix/index$", index),
    (r"^/api/fxfix/ndf$", ndf),
]
ROUTES_POST: list = []
