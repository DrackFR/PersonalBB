"""Graph fields (GE, GR, GRET, MGR in Bloomberg's words): one field of a security over time with bands, two fields
against each other with their ratio and spread, several securities/fields as returns, several fields of one company.

This module only composes data the worker already reads; it adds no source:
  price            totalreturn.record (the closes TRA uses), restated to today's share units
  pe, pb, ps,      pebd.gather + pebd.compute (point in time: a statement counts from the day it was filed)
  evebitda
  dy               the cash dividends totalreturn.record already carries (brapi / Tiingo / Yahoo)
  everything else  mgf.graph (CVM DFP/ITR and SEC XBRL, quarterly, annual or trailing twelve months)

Formulas: docs/gfields.md. A value that cannot be computed is null (shown as "—"), never filled or estimated.

  GET /api/gfields                       field catalogue
  GET /api/gfields/<ticker>?fields=pe,roe&years=5&freq=TTM
  GET /api/gfields/<ticker>/pair?field=pe&other=VALE3&field2=pe&years=5&freq=TTM
  GET /api/gret?items=PETR4:price,VALE3:price,PETR4:pe&years=3&freq=TTM
"""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date, timedelta

from . import fiidocs, fiireit, mgf, pebd, totalreturn
from .net import now_iso

YEARS_DEFAULT, YEARS_MIN, YEARS_MAX = 5, 1, 15
MAX_FIELDS = 8
MAX_ITEMS = 8
FREQS = ("Q", "A", "TTM")
DY_WINDOW = 365
ASSUMED_LAG_DAYS = pebd.ASSUMED_LAG_DAYS   # a period with no filing date is used from its end + this
BANDS = pebd.BANDS                         # (key, k): mean + k standard deviations

# key -> (pt, en, unit, source). unit: price | money | per_share | pct (a ratio, 0.05 = 5%) | x
_MARKET = {
    "price": ("Preço", "Price", "price", "price"),
    "pe": ("P/L", "P/E", "x", "pebd"),
    "pb": ("P/VP", "P/B", "x", "pebd"),
    "evebitda": ("EV/EBITDA", "EV/EBITDA", "x", "pebd"),
    "ps": ("P/Receita", "P/S", "x", "pebd"),
    "dy": ("Dividend yield 12m", "Dividend yield 12m", "pct", "dividends"),
    "navps": ("VP/cota", "NAV/unit", "per_share", "fii"),
}
FII_SERIES = {"pb": "p_nav", "dy": "dy_12m", "navps": "nav_ps"}   # FIIs: brapi's monthly indicator history
PEBD_METRIC = {"pe": "PE", "pb": "PB", "evebitda": "EVEBITDA", "ps": "PS"}
FIELDS: dict[str, tuple[str, str, str, str]] = {
    **_MARKET, **{k: (v[0], v[1], v[2], "mgf") for k, v in mgf.FIELDS.items()}}
# What people type that is not the key.
ALIASES = {"p/e": "pe", "pl": "pe", "p/l": "pe", "p/b": "pb", "pvp": "pb", "p/vp": "pb", "p/s": "ps", "ev/ebitda": "evebitda",
           "ev_ebitda": "evebitda", "yield": "dy", "px": "price", "preco": "price", "margin": "net_margin"}
SOURCE_LABEL = {
    "price": "preço (CHART/TRA) / price (CHART/TRA)",
    "pebd": "PEBD: CVM DFP/ITR, SEC companyfacts",
    "dividends": "proventos (brapi / Tiingo / Yahoo) ÷ preço / dividends ÷ price",
    "mgf": "MGF: CVM DFP/ITR, SEC XBRL",
    "fii": "brapi /fii/indicators/history",
}


def key_of(name: str) -> str:
    k = str(name or "").strip().lower()
    k = ALIASES.get(k, k)
    if k not in FIELDS:
        raise ValueError(f"campo desconhecido: {name} ({', '.join(FIELDS)}) / unknown field: {name}")
    return k


def catalogue() -> list[dict]:
    return [{"key": k, "pt": v[0], "en": v[1], "unit": v[2], "source": v[3], "source_label": SOURCE_LABEL[v[3]],
             "daily": v[3] != "mgf"} for k, v in FIELDS.items()]


# ------------------------------------------------------------------ pure calculation

def clip_years(years) -> int:
    try:
        y = int(str(years or YEARS_DEFAULT).upper().rstrip("Y"))
    except ValueError:
        raise ValueError("years deve ser um inteiro / years must be an integer") from None
    return max(YEARS_MIN, min(YEARS_MAX, y))


def since(last: str, years: int) -> str:
    """`years` before the last observation (29 February -> 28)."""
    return pebd._years_back(last, years)


def bands(points: list[dict]) -> tuple[dict, dict]:
    """(statistics, band levels) of the points' values. "current" is the latest point's value: when the latest
    observation has none (e.g. negative earnings today) there is no current value, percentile or z-score."""
    current = points[-1]["v"] if points else None
    s = pebd.stats([p["v"] for p in points if p["v"] is not None], current)
    levels = {key: (None if s["mean"] is None or (k and s["std"] is None) else s["mean"] + k * (s["std"] or 0.0))
              for key, k in BANDS}
    return s, levels


def dividend_yield(dates: list[str], px: list[float], divs: dict[int, float], splits: dict[int, float]) -> list[float | None]:
    """Cash per share gone ex in the 365 days ending at each date, in that date's share units, / that date's price.
    `px` is in today's share units, `divs` per share as they were on the ex date; `splits` multiply shares on their
    session. None until the history is a full year long."""
    later = [1.0] * len(dates)                       # product of the splits after session i
    f = 1.0
    for i in range(len(dates) - 1, -1, -1):
        later[i] = f
        f *= splits.get(i, 1.0)
    paid = sorted((dates[i], d / later[i]) for i, d in divs.items())   # today's share units
    out: list[float | None] = []
    first = date.fromisoformat(dates[0]) if dates else None
    lo = hi = 0
    total = 0.0
    for i, day in enumerate(dates):
        d = date.fromisoformat(day)
        while hi < len(paid) and paid[hi][0] <= day:
            total += paid[hi][1]
            hi += 1
        cut = (d - timedelta(days=DY_WINDOW)).isoformat()
        while lo < hi and paid[lo][0] <= cut:
            total -= paid[lo][1]
            lo += 1
        if (d - first).days < DY_WINDOW or not px[i]:
            out.append(None)
        else:
            out.append(max(total, 0.0) / px[i])
    return out


def restate(closes: list[float], splits: dict[int, float]) -> list[float]:
    """Closes in today's share units (a split of factor s on session j divides every earlier close by s)."""
    out = [0.0] * len(closes)
    f = 1.0
    for i in range(len(closes) - 1, -1, -1):
        out[i] = closes[i] / f
        f *= splits.get(i, 1.0)
    return out


def step_daily(days: list[str], periods: list[dict]) -> list[float | None]:
    """A periodic series on daily dates: the latest period (by period end) known by each day. A period is known from
    its filing date, or from its end + ASSUMED_LAG_DAYS when there is none; a restated older period never replaces a
    newer one; a period older than pebd.MAX_PERIOD_AGE_DAYS no longer describes the company."""
    known = sorted(((p.get("available") or (date.fromisoformat(p["t"]) + timedelta(days=ASSUMED_LAG_DAYS)).isoformat())[:10],
                    p["t"], p["v"]) for p in periods)
    out, i, cur = [], 0, None
    for day in days:
        while i < len(known) and known[i][0] <= day:
            if cur is None or known[i][1] >= cur[1]:
                cur = known[i]
            i += 1
        if cur is None or (date.fromisoformat(day) - date.fromisoformat(cur[1])).days > pebd.MAX_PERIOD_AGE_DAYS:
            out.append(None)
        else:
            out.append(cur[2])
    return out


def align(a: dict, b: dict) -> tuple[list[str], list[float | None], list[float | None]]:
    """(dates, a values, b values). Two periodic series meet on the calendar quarter/year (`slot`), so companies with
    different fiscal calendars compare; two daily series on the dates both have; a periodic one against a daily one is
    stepped onto the daily dates from its filing date."""
    if not a["daily"] and not b["daily"]:
        bx = {p["slot"]: p for p in b["points"]}
        rows = [(p["slot"], p["t"], p["v"], bx[p["slot"]]["v"]) for p in a["points"] if p["slot"] in bx]
        return [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows]
    if a["daily"] and b["daily"]:
        bx = {p["t"]: p["v"] for p in b["points"]}
        rows = [(p["t"], p["v"], bx[p["t"]]) for p in a["points"] if p["t"] in bx]
        return [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]
    daily, other = (a, b) if a["daily"] else (b, a)
    days = [p["t"] for p in daily["points"]]
    mine = [p["v"] for p in daily["points"]]
    stepped = step_daily(days, other["points"])
    return (days, mine, stepped) if a["daily"] else (days, stepped, mine)


def ratio_spread(va: list[float | None], vb: list[float | None], spread_ok: bool) -> dict:
    """ratio = a / b (only where b > 0: a ratio to zero or a negative number has no reading); spread = a − b when
    both are in the same unit and currency."""
    ratio = [None if x is None or y is None or y <= 0 else x / y for x, y in zip(va, vb)]
    spread = [None if x is None or y is None or not spread_ok else x - y for x, y in zip(va, vb)]
    return {"ratio": ratio, "spread": spread if spread_ok else None}


def rebase_change(values: list[float | None], unit: str) -> tuple[list[float | None], str]:
    """Change from the first value: percentage points for a `pct` field (0.01 = 1 p.p.), else (v − v0) / |v0|.
    v0 = the first non-null value; with v0 = 0 a relative change does not exist."""
    v0 = next((v for v in values if v is not None), None)
    if unit == "pct":
        return [None if v is None or v0 is None else v - v0 for v in values], "pp"
    if not v0:
        return [None] * len(values), "pct"
    return [None if v is None else (v - v0) / abs(v0) for v in values], "pct"


# ------------------------------------------------------------------ data

class Company:
    """One security's series, each source read once per request."""

    def __init__(self, ticker: str, years: int, freq: str):
        self.ticker, self.years, self.freq = ticker.strip().upper(), years, freq
        self._memo: dict = {}

    def _once(self, key, make):
        if key not in self._memo:
            try:
                self._memo[key] = (make(), None)
            except Exception as e:  # noqa: BLE001 — one missing source leaves its own fields empty
                self._memo[key] = (None, e)
        value, err = self._memo[key]
        if err is not None:
            raise err
        return value

    def record(self) -> dict:
        return self._once("record", lambda: totalreturn.record(self.ticker))

    def gather(self) -> dict:
        return self._once("gather", lambda: pebd.gather(self.ticker, self.years))

    def fundamentals(self, keys: list[str]) -> dict:
        def read():
            d = mgf.graph(self.ticker, keys, self.freq, [], max(mgf.MIN_YEARS, self.years))
            return d["companies"][0]
        return self._once(("mgf", tuple(keys)), read)

    def price(self) -> tuple[list[str], list[float]]:
        rec = self.record()
        return rec["dates"], restate(rec["closes"], rec.get("splits") or {})

    def series(self, field: str, mgf_keys: list[str] | None = None) -> dict:
        """{ticker, field, daily, points [{t, v, …}], currency, source, warnings}; LookupError when it has none."""
        pt, en, unit, src = FIELDS[field]
        out = {"ticker": self.ticker, "field": field, "pt": pt, "en": en, "unit": unit, "daily": src != "mgf",
               "warnings": [], "reasons": {}}
        if field in FII_SERIES and fiidocs.matches(self.ticker):
            rows = self._once(("fii", field), lambda: fiireit.series_for(self.ticker, FII_SERIES[field]))
            # monthly points; a month is known once its informe is filed (by the 15th of the next one)
            points = [{"t": r["date"], "v": r["value"], "slot": r["date"][:7],
                       "available": (date.fromisoformat(r["date"]) + timedelta(days=45)).isoformat()} for r in rows]
            out.update(daily=False, currency="BRL", source=SOURCE_LABEL["fii"])
        elif src == "fii":
            raise LookupError(f"{self.ticker}: VP/cota só para FIIs / {self.ticker}: NAV/unit is for FIIs only")
        elif src == "price":
            rec = self.record()
            dates, px = self.price()
            points = [{"t": d, "v": v} for d, v in zip(dates, px)]
            out.update(currency=rec.get("currency"), source=" + ".join(rec.get("sources") or []), name=rec.get("name"))
        elif src == "dividends":
            rec = self.record()
            if rec["kind"] not in ("br", "us") and not rec.get("pays_dividends"):
                raise LookupError(f"{self.ticker}: sem proventos para este tipo de ativo / no dividends for this asset type")
            if rec.get("dividends_status") not in (None, "fetched"):
                raise LookupError(f"{self.ticker}: proventos não foram lidos / dividends were not read")
            dates, px = self.price()
            ys = dividend_yield(dates, px, rec["divs"], rec.get("splits") or {})
            points = [{"t": d, "v": v} for d, v in zip(dates, ys)]
            out.update(currency=rec.get("currency"), source=" + ".join(rec.get("sources") or []), name=rec.get("name"))
            out["warnings"].append(pebd.msg("Proventos brutos pagos nos 365 dias até cada data ÷ preço; zero quando nada foi pago.",
                                            "Gross cash paid in the 365 days up to each date ÷ price; zero when nothing was paid."))
        elif src == "pebd":
            g = self.gather()
            c = pebd.compute(g["prices"], g["points"], PEBD_METRIC[field], self.years)
            points = [{"t": r["date"], "v": r["multiple"]} for r in c["series"]]
            out.update(currency=g["currency"], source=" + ".join(g["sources"]), name=g.get("name"),
                       warnings=list(g["warnings"]) + c["warnings"], reasons=c["null_days"])
        else:
            keys = mgf_keys or [field]
            c = self.fundamentals(keys)
            points = [{"t": p["period_end"], "v": p["value"], "slot": p["slot"], "available": p["available_at"],
                       "derived": p["derived"]} for p in c["series"].get(field, [])]
            out.update(currency=c["currency"], source=c["source"], name=c.get("name"), freq=self.freq)
            if c.get("financial") and field in ("ebit", "ebitda", "cash", "debt", "net_debt", "capex", "fcf"):
                out["warnings"].append(pebd.msg("Banco/seguradora: esta conta não existe no plano de contas.",
                                                "Bank/insurer: this account does not exist in its chart of accounts."))
        if not points or all(p["v"] is None for p in points):
            why = ", ".join(sorted(out["reasons"])) if out["reasons"] else ""
            raise LookupError(f"{self.ticker} {pt}: sem dados{f' ({why})' if why else ''} / {self.ticker} {en}: no data")
        cut = since(points[-1]["t"], self.years)
        out["points"] = [p for p in points if p["t"] >= cut]
        return out


def _with_bands(s: dict) -> dict:
    stats, levels = bands(s["points"])
    return {**s, "stats": stats, "levels": levels, "current_date": s["points"][-1]["t"]}


def _freq(freq) -> str:
    f = str(freq or "TTM").upper()
    if f not in FREQS:
        raise ValueError("freq: Q, A, TTM")
    return f


def _split(s) -> list[str]:
    return [x.strip() for x in str(s or "").split(",") if x.strip()]


# ------------------------------------------------------------------ GE / MGR

def graph(ticker: str, fields: list[str] | None = None, years: int = YEARS_DEFAULT, freq: str = "TTM",
          company=None) -> dict:
    keys = list(dict.fromkeys(key_of(f) for f in (fields or ["pe"])))
    if len(keys) > MAX_FIELDS:
        raise ValueError(f"no máximo {MAX_FIELDS} campos / at most {MAX_FIELDS} fields")
    years, freq = clip_years(years), _freq(freq)
    c = company or Company(ticker, years, freq)
    mgf_keys = [k for k in keys if FIELDS[k][3] == "mgf"]
    series = []
    for k in keys:
        try:
            series.append(_with_bands(c.series(k, mgf_keys or None)))
        except (LookupError, ValueError, OSError, RuntimeError) as e:  # that field shows "—" with the reason
            pt, en, unit, src = FIELDS[k]
            series.append({"ticker": c.ticker, "field": k, "pt": pt, "en": en, "unit": unit, "daily": src != "mgf",
                           "points": [], "error": str(e)})
    if all(s.get("error") for s in series):
        raise LookupError(series[0]["error"])
    return {"ticker": c.ticker, "name": next((s.get("name") for s in series if s.get("name")), None), "years": years,
            "freq": freq, "fields": keys, "series": series, "as_of": now_iso()}


# ------------------------------------------------------------------ GR

def pair(ticker: str, field: str = "pe", other: str | None = None, field2: str | None = None,
         years: int = YEARS_DEFAULT, freq: str = "TTM", companies=None) -> dict:
    fa = key_of(field)
    fb = key_of(field2) if field2 else fa
    years, freq = clip_years(years), _freq(freq)
    a_t = ticker.strip().upper()
    b_t = (other or "").strip().upper() or a_t
    if a_t == b_t and fa == fb:
        raise ValueError("compare dois campos ou dois ativos / compare two fields or two securities")
    ca = companies[0] if companies else Company(a_t, years, freq)
    cb = companies[1] if companies else (ca if b_t == a_t else Company(b_t, years, freq))
    same = [k for k in dict.fromkeys((fa, fb)) if FIELDS[k][3] == "mgf"] if ca is cb else None
    a = ca.series(fa, same or ([fa] if FIELDS[fa][3] == "mgf" else None))
    b = cb.series(fb, same or ([fb] if FIELDS[fb][3] == "mgf" else None))
    days, va, vb = align(a, b)
    if not days:
        raise LookupError("sem datas em comum / no common dates")
    money = a["unit"] in ("price", "money", "per_share")
    spread_ok = a["unit"] == b["unit"] and (not money or a.get("currency") == b.get("currency"))
    r = ratio_spread(va, vb, spread_ok)
    warnings = []
    if money and a.get("currency") != b.get("currency"):
        warnings.append(pebd.msg(f"Moedas diferentes ({a.get('currency')} e {b.get('currency')}): sem spread; a razão mistura câmbio.",
                                 f"Different currencies ({a.get('currency')} and {b.get('currency')}): no spread; the ratio mixes in FX."))
    elif a["unit"] != b["unit"]:
        warnings.append(pebd.msg("Unidades diferentes: só a razão.", "Different units: ratio only."))
    if a["daily"] != b["daily"]:
        warnings.append(pebd.msg("O campo por período entra em cada data a partir do dia em que o balanço foi entregue.",
                                 "The per-period field enters each date from the day its statement was filed."))
    out = {"a": {k: a.get(k) for k in ("ticker", "field", "pt", "en", "unit", "currency", "source")},
           "b": {k: b.get(k) for k in ("ticker", "field", "pt", "en", "unit", "currency", "source")},
           "years": years, "freq": freq, "dates": days, "values": {"a": va, "b": vb}, "ratio": r["ratio"],
           "spread": r["spread"], "warnings": warnings + a["warnings"] + b["warnings"], "as_of": now_iso()}
    for key in ("ratio", "spread"):
        xs = out[key]
        if xs is None:
            out[f"{key}_stats"], out[f"{key}_levels"] = None, None
            continue
        out[f"{key}_stats"], out[f"{key}_levels"] = bands([{"v": x} for x in xs])
    return out


# ------------------------------------------------------------------ GRET

def parse_items(text: str) -> list[tuple[str, str]]:
    out = []
    for item in _split(text):
        t, _, f = item.partition(":")
        if not t.strip():
            continue
        out.append((t.strip().upper(), key_of(f or "price")))
    out = list(dict.fromkeys(out))
    if not out:
        raise ValueError("informe itens TICKER:campo / give TICKER:field items")
    if len(out) > MAX_ITEMS:
        raise ValueError(f"no máximo {MAX_ITEMS} itens / at most {MAX_ITEMS} items")
    return out


def returns(items: list[tuple[str, str]], years: int = YEARS_DEFAULT, freq: str = "TTM", company=None) -> dict:
    """Each item's change from the common start (the latest first date among them). `price` is the total return
    (dividends reinvested, TRA's convention); a margin or other pct field moves in percentage points."""
    years, freq = clip_years(years), _freq(freq)
    cos: dict[str, Company] = {}
    make = company or (lambda t: Company(t, years, freq))
    mine: dict[str, list[str]] = {}
    for t, f in items:
        if FIELDS[f][3] == "mgf":
            mine.setdefault(t, []).append(f)
    loaded, errors = [], []
    for t, f in items:
        c = cos.setdefault(t, make(t))
        try:
            if f == "price":
                rec = c.record()
                _, tr = totalreturn.chain(rec["closes"], rec["divs"], rec.get("splits") or {})
                cut = since(rec["dates"][-1], years)
                pts = [{"t": d, "v": v} for d, v in zip(rec["dates"], tr) if d >= cut]
                loaded.append({"ticker": t, "field": f, "pt": "Retorno total", "en": "Total return", "unit": "price",
                               "points": pts, "source": " + ".join(rec.get("sources") or [])})
            else:
                s = c.series(f, mine.get(t))
                loaded.append({k: s.get(k) for k in ("ticker", "field", "pt", "en", "unit", "points", "source")})
        except (LookupError, ValueError, OSError, RuntimeError) as e:
            errors.append({"ticker": t, "field": f, "error": str(e)})
    if not loaded:
        raise LookupError(errors[0]["error"])
    firsts = [next((p["t"] for p in s["points"] if p["v"] is not None), None) for s in loaded]
    start = max(d for d in firsts if d) if any(firsts) else None
    out = []
    for s in loaded:
        pts = [p for p in s["points"] if p["t"] >= start] if start else []
        # a periodic series whose last figure precedes the common start by less than a period begins at its latest one
        if not pts:
            errors.append({"ticker": s["ticker"], "field": s["field"], "error": "sem dados no período comum / no data in the common window"})
            continue
        change, kind = rebase_change([p["v"] for p in pts], "pct" if s["unit"] == "pct" else "other")
        last = next((c for c in reversed(change) if c is not None), None)
        out.append({"ticker": s["ticker"], "field": s["field"], "pt": s["pt"], "en": s["en"], "unit": s["unit"],
                    "kind": kind, "source": s.get("source"), "from": pts[0]["t"], "to": pts[-1]["t"], "last": last,
                    "points": [{"t": p["t"], "v": p["v"], "change": c} for p, c in zip(pts, change)]})
    if not out:
        raise LookupError(errors[-1]["error"])
    return {"years": years, "freq": freq, "start": start, "items": out, "errors": errors, "as_of": now_iso()}


# ------------------------------------------------------------------ routes

def h_catalogue(q):
    return {"fields": catalogue()}


def h_graph(q, ticker):
    """One company's fields over time with mean ±1/±2σ bands and today's percentile.

    q: fields= comma list (pe, pb, evebitda, ps, dy, price, roe, ebitda_margin…); years= 1–15; freq= Q|A|TTM"""
    return graph(ticker, _split(q.get("fields")) or None, q.get("years") or YEARS_DEFAULT, q.get("freq") or "TTM")


def h_pair(q, ticker):
    """Two fields, or one field of two securities, with ratio and spread.

    q: field= ; other= second security (default: the same); field2= (default: field); years=; freq="""
    return pair(ticker, q.get("field") or "pe", q.get("other"), q.get("field2"),
                q.get("years") or YEARS_DEFAULT, q.get("freq") or "TTM")


def h_gret(q):
    """Changes of securities/fields from a common start. q: items= TICKER:field,… ; years=; freq="""
    return returns(parse_items(q.get("items") or ""), q.get("years") or YEARS_DEFAULT, q.get("freq") or "TTM")


ROUTES_GET = [
    (r"^/api/gfields$", h_catalogue),
    (r"^/api/gfields/([A-Za-z0-9._^=\-]+)$", h_graph),
    (r"^/api/gfields/([A-Za-z0-9._^=\-]+)/pair$", h_pair),
    (r"^/api/gret$", h_gret),
]
