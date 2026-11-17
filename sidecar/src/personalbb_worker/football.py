"""FFLD: valuation football field — value-per-share ranges from several methods against the current price.

Every bar is a range in the currency of the share price (R$ or US$ per share) with low, mid (when the method has one)
and high, the method, its source and as-of date, the inputs it used (each with its date) and how the range was
built. A method whose inputs are missing is listed under "unavailable" with the reason: it never becomes a bar at 0.
A bar built from partial inputs carries partial=True and the list of what was missing.

Bars (fixed order)
  dcf          DCF base case (dcf.calc with its defaults: CVM DFP/ITR or SEC XBRL, WACC/Ke from wacc.py). Range = the
               inner 3×3 of DCF's own sensitivity grid around the base: WACC ± 1 pp × terminal g ± 0.5 pp (Gordon), or
               WACC ± 1 pp × exit multiple ± 1 step when the case values with an exit multiple; Ke × g for banks and
               insurers (residual income). Mid = the base case.
  dcf_cases    (only with cases=1: the user's saved DCF cases are personal data) the per-share value each saved case
               recorded when it was saved (latest version of each name; not recomputed), restated to today's share
               units with the share events after the date it was valued at (its asof/price date, else when it was
               computed): a case valued before a 4:1 split is divided by 4. Low/high = min/max over the cases, mid =
               the case named "base" (or whose scenario is base), else their median. Without the share-event list
               the values are kept as recorded and the bar is partial.
  comps_*      one bar per peer multiple from COMP (comps.py, brapi Pro): P/E, P/B, EV/EBITDA, EV/Revenue. Range = the
               peers' 25th–75th percentile (linear interpolation), mid = the median, applied to the company's own
               metric, which is read from its own multiple at the same brapi price:
                 P/E, P/B         implied price = peer multiple × (price ÷ own multiple)   [= × EPS or × BVPS]
                 EV/EBITDA, EV/S  metric = EV ÷ own multiple; net debt (as brapi's EV defines it) = EV − market cap;
                                  share count = market cap ÷ price;
                                  implied price = (peer multiple × metric − net debt) ÷ share count.
               A non-positive multiple (negative earnings/EBITDA/book) is not meaningful: such peers are excluded and
               listed; if the company's own one is non-positive the bar is unavailable. Fewer than MIN_PEERS valid
               peers → unavailable. Banks and insurers (DCF's financial flag, else brapi's sector): EV/EBITDA and
               EV/Revenue are unavailable — their debt is operating funding, so EV and the EV − market cap bridge
               mean nothing; P/E and P/B stay.
  own_pe       the company's own trailing P/E over the last 5 years × today's earnings: for each session, the close ×
               (net income now ÷ the fiscal-year net income known that day: filed before the session, so a filing
               delivered on day D counts from the next session) — the same as P/E_then × EPS_now with a constant share
               count. Range p10–p90, mid = median. Days with non-positive earnings drop.
  analyst      third-party target price low / mean / high (brapi Pro financialData, often empty). FactSet consensus is
               not used here: its licence keeps it out of every worker route (factset.py) and it has no target price.
               No target at all → unavailable "sem estimativas disponíveis".
  range_52w    52-week low/high (daily highs/lows when every bar has them, else closes); brapi's own 52-week fields
               when the stored history does not cover the year (free plan: 3 months; gaps).
  range_5y     5-year low/high from the same bars.
               A window is complete when the history spans it (within a few days), has at least MIN_COVERAGE of the
               expected sessions and no hole longer than MAX_GAP_DAYS; otherwise the bar is partial with the coverage.

Prices are in current-share units so that past ranges compare with today's price: brapi restates its history for
splits; app.h_prices already restates imported COTAHIST bars with brapi's share events (cotahist_units "current")
and they are used as they are; when it could not (cotahist_units "raw") they are restated here with /api/events, or
flagged unverified; US bars (raw closes) are divided by their split_adj. Currency: every bar must be in the currency
of the price; a bar in another one is refused with a message instead of being drawn on the same axis. BDR tickers
refuse the fundamentals-based bars outright; so do US foreign private issuers (latest annual report a 20-F/40-F at
the SEC: ADRs and most foreign listings), whose fundamentals are per ordinary share and often in another currency
while the price is per ADS — the ADS ratio is not known here. B3 units/funds (…11) refuse DCF (DCF is per share, the
price per unit). The price is the last close of the series; its age in sessions is returned and a price older than
STALE_SESSIONS sessions is flagged.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import math
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from .garch import quantile
from .net import now_iso

MIN_PEERS = 3
PEER_Q = (0.25, 0.75)
OWN_Q = (0.10, 0.90)
OWN_MIN_OBS = 250          # sessions with a positive known earnings figure for the own-P/E bar
YEAR_DAYS = 365
FULL_52W_DAYS = 355        # first-to-last span of a complete 52-week window (holidays at its start allowed for)
YEARS_LONG = 5
FULL_LONG_DAYS = round(YEARS_LONG * 365.25) - 10
MIN_LONG_DAYS = round(1.5 * 365.25)
SESSIONS_PER_YEAR = 245    # B3 ~248, NYSE 252: a little below both
MIN_COVERAGE = 0.9         # sessions in a window ÷ expected sessions below this → partial
MAX_GAP_DAYS = 10          # calendar days between two consecutive bars above this → partial (a hole in the history)
STALE_SESSIONS = 3         # weekdays since the price's date above this → stale price
_FOREIGN_FORMS = ("20-F", "20-F/A", "40-F", "40-F/A")
_ANNUAL_FORMS = ("10-K", "10-K/A", "10-KT") + _FOREIGN_FORMS
_FIN_WORDS = ("financ", "banco", "bank", "segur", "insur", "previd")
ORDER = ("dcf", "dcf_cases", "comps_pe", "comps_pb", "comps_ev_ebitda", "comps_ev_revenue", "own_pe", "analyst",
         "range_52w", "range_5y")
_BDR = re.compile(r"^[A-Z]{4}(3[1-5]|39)$")
_UNIT = re.compile(r"^[A-Z]{4}11$")
CUR_UNIT = {"BRL": ("R$/ação", "R$/share"), "USD": ("US$/ação", "US$/share")}

# key, pt, en, comps field, kind ("equity": × price/own; "ev": EV bridge)
MULTIPLES = (
    ("comps_pe", "P/L dos pares", "Peer P/E", "pe", "equity"),
    ("comps_pb", "P/VP dos pares", "Peer P/B", "pvp", "equity"),
    ("comps_ev_ebitda", "EV/EBITDA dos pares", "Peer EV/EBITDA", "ev_ebitda", "ev"),
    ("comps_ev_revenue", "EV/Receita dos pares", "Peer EV/Revenue", "ev_revenue", "ev"),
)
METRIC_NAME = {"pe": ("LPA", "EPS"), "pvp": ("VPA", "BVPS"), "ev_ebitda": ("EBITDA", "EBITDA"),
               "ev_revenue": ("Receita", "Revenue")}


def msg(pt: str, en: str) -> list[str]:
    """A text in both languages (the UI picks one with t())."""
    return [pt, en]


class Unavailable(LookupError):
    """A method without data, with the reason in both languages (str() is the Portuguese one)."""

    def __init__(self, pt: str, en: str):
        super().__init__(pt)
        self.pair = [pt, en]


def _f(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _bar(key: str, label: list, low, mid, high, currency: str | None, source: str, as_of: str | None, method: list,
         components: list | None = None, notes: list | None = None, missing: list | None = None, **extra) -> dict:
    return {"key": key, "label": label, "low": low, "mid": mid, "high": high, "currency": currency, "source": source,
            "as_of": as_of, "method": method, "components": components or [], "notes": notes or [],
            "missing": missing or [], "partial": bool(missing), "personal": False, **extra}


def _unavailable(key: str, label: list, reason: list, source: str | None = None) -> dict:
    return {"key": key, "label": label, "reason": reason, "source": source}


def _comp(label: list, value, when: str | None, source: str | None, unit: str | None = None) -> dict:
    return {"label": label, "value": value, "date": when, "source": source, "unit": unit}


def security_kind(ticker: str) -> str:
    """"US", "B3", "BDR", "UNIT" (B3 …11: units, FIIs, ETFs) or "OTHER" (macro series, crypto, Yahoo, custom)."""
    from . import markets
    t = ticker.upper()
    r = markets.route(t)
    if r is not None:
        return "US" if r.market == "US" else "OTHER"
    if _BDR.match(t):
        return "BDR"
    if _UNIT.match(t):
        return "UNIT"
    return "B3"


def foreign_issuer(forms: list[str]) -> str | None:
    """The SEC form that makes a US-listed company a foreign private issuer, from its filings (newest first, as in
    the SEC submissions file): the latest annual report is a 20-F/40-F, or there is no annual report but 6-Ks.
    None for a domestic filer (10-K)."""
    fs = [str(f or "").upper() for f in forms or []]
    annual = next((f for f in fs if f in _ANNUAL_FORMS), None)
    if annual is not None:
        return annual if annual in _FOREIGN_FORMS else None
    return "6-K" if "6-K" in fs else None


def financial_reason(dcf_out: dict | None, comps_target: dict | None) -> list | None:
    """Why the company is a bank/insurer (EV multiples meaningless) as [pt, en], or None: DCF's own flag (CVM sector,
    bank statement layout, SIC 6000–6499) when DCF answered, else brapi's sector name."""
    if dcf_out is not None:
        if not dcf_out.get("financial"):
            return None
        return msg("instituição financeira segundo a DCF (setor CVM/SIC ou DRE de banco)",
                   "financial institution per the DCF (CVM sector/SIC or bank statement layout)")
    sector = str((comps_target or {}).get("sector") or "")
    if any(w in sector.lower() for w in _FIN_WORDS):
        return msg(f"setor financeiro na brapi ({sector})", f"financial sector at brapi ({sector})")
    return None


# ------------------------------------------------------------------ price ranges (pure)

def restate_bars(bars: list[dict], cotahist_source: str | None = None,
                 events: list[tuple[str, float]] | None = None,
                 cotahist_units: str | None = None) -> tuple[list[dict], list]:
    """Bars in current-share units. Returns (bars, notes).
    - COTAHIST bars (cotahist_source): app.h_prices already divides them by brapi's share events when it has them
      (cotahist_units "current", or a bar carrying close_raw = the as-traded close): used as they are (B3 bars carry
      no split_adj since C08 round 2; an older shape that still has one is not divided either). Otherwise they are as traded: ÷ the factors of the share events whose last cum date is on or after the
      bar (dcf.event_factor's rule), or flagged unverified when `events` is None.
    - Other bars with split_adj (US: raw close, split_adj = product of the later splits): close ÷ split_adj.
    - brapi bars are already in current units."""
    from .dcf import event_factor
    out, notes, unverified = [], [], 0
    for b in bars:
        c = _f(b.get("close"))
        if c is None or c <= 0:
            continue
        if cotahist_source and b.get("source") == cotahist_source:
            k = 1.0
            if cotahist_units != "current" and b.get("close_raw") is None:
                if events is None:
                    unverified += 1
                else:
                    k = event_factor(events, str(b["date"])[:10]) or 1.0
        else:
            k = _f(b.get("split_adj")) or 1.0
        hi, lo = _f(b.get("high")), _f(b.get("low"))
        out.append({"date": str(b["date"])[:10], "close": c / k, "high": hi / k if hi and hi > 0 else None,
                    "low": lo / k if lo and lo > 0 else None, "source": b.get("source")})
    if unverified:
        notes.append(msg(f"{unverified} pregões do COTAHIST sem eventos de ações (desdobramentos/grupamentos) disponíveis: "
                         "unidade desses preços não verificada.",
                         f"{unverified} COTAHIST sessions without share events (splits/reverse splits) available: "
                         "units of those prices not verified."))
    return out, notes


def price_range(bars: list[dict], days: int) -> dict | None:
    """Low/high of the bars in the last `days` calendar days up to the last bar (ascending, restated). Uses daily highs
    and lows only when every bar in the window has them, else closes. None without bars."""
    if not bars:
        return None
    last = bars[-1]["date"]
    since = (date.fromisoformat(last) - timedelta(days=days)).isoformat()
    win = [b for b in bars if b["date"] >= since]
    hl = all(b.get("high") is not None and b.get("low") is not None for b in win)
    lows = [b["low"] if hl else b["close"] for b in win]
    highs = [b["high"] if hl else b["close"] for b in win]
    i_lo = min(range(len(win)), key=lambda i: lows[i])
    i_hi = max(range(len(win)), key=lambda i: highs[i])
    gap, gap_from, gap_to = 0, None, None
    for a, b in zip(win, win[1:]):
        g = (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days
        if g > gap:
            gap, gap_from, gap_to = g, a["date"], b["date"]
    return {"low": lows[i_lo], "low_date": win[i_lo]["date"], "high": highs[i_hi], "high_date": win[i_hi]["date"],
            "first": win[0]["date"], "last": last, "n": len(win), "basis": "high_low" if hl else "close",
            "span_days": (date.fromisoformat(last) - date.fromisoformat(win[0]["date"])).days,
            "max_gap": gap, "gap_from": gap_from, "gap_to": gap_to,
            "sources": sorted({b["source"] for b in win if b.get("source")})}


def coverage_missing(r: dict, full_days: int, span_tag: str) -> list[str]:
    """What keeps a price_range window from being complete: a span shorter than full_days (span_tag), fewer than
    MIN_COVERAGE of the expected sessions over the span, or a hole longer than MAX_GAP_DAYS. Empty when complete."""
    miss = []
    if r["span_days"] < full_days:
        miss.append(span_tag)
    expected = r["span_days"] / 365.25 * SESSIONS_PER_YEAR
    if expected >= 20 and r["n"] < MIN_COVERAGE * expected:
        miss.append(f"sessions {r['n']}/~{round(expected)}")
    if r["max_gap"] > MAX_GAP_DAYS:
        miss.append(f"gap {r['max_gap']}d {r['gap_from']}→{r['gap_to']}")
    return miss


def _coverage_text(r: dict, miss: list[str]) -> list:
    """The coverage problems of a window in words."""
    pt, en = [], []
    for m in miss:
        if m.startswith("sessions"):
            pt.append(f"{r['n']} pregões onde se esperavam ~{m.split('~')[1]}")
            en.append(f"{r['n']} sessions where ~{m.split('~')[1]} were expected")
        elif m.startswith("gap"):
            pt.append(f"buraco de {r['max_gap']} dias sem pregões ({r['gap_from']} a {r['gap_to']})")
            en.append(f"a {r['max_gap']}-day hole without sessions ({r['gap_from']} to {r['gap_to']})")
        else:
            pt.append(f"só {r['span_days']} dias de histórico ({r['first']} a {r['last']})")
            en.append(f"only {r['span_days']} days of history ({r['first']} to {r['last']})")
    return msg("; ".join(pt), "; ".join(en))


def _basis_text(basis: str) -> list:
    return msg("máximas/mínimas diárias", "daily highs/lows") if basis == "high_low" else msg("fechamentos", "closes")


def range_52w_complete(r: dict | None) -> bool:
    return bool(r) and not coverage_missing(r, FULL_52W_DAYS, "span")


def range_52w_bar(bars: list[dict], currency: str, quote52: dict | None = None) -> dict:
    """52-week bar from the restated bars; brapi's own 52-week fields (quote52: high52, low52, date, source) when the
    stored history does not cover the year (coverage_missing)."""
    label = msg("Faixa de 52 semanas", "52-week range")
    r = price_range(bars, YEAR_DAYS)
    if range_52w_complete(r):
        return _bar("range_52w", label, r["low"], None, r["high"], currency, " + ".join(r["sources"]), r["last"],
                    msg(f"Mínima e máxima de {r['first']} a {r['last']} ({r['n']} pregões), sobre "
                        f"{_basis_text(r['basis'])[0]}; preços em unidades de ações atuais.",
                        f"Low and high from {r['first']} to {r['last']} ({r['n']} sessions), on "
                        f"{_basis_text(r['basis'])[1]}; prices in current-share units."),
                    [_comp(msg("Mínima", "Low"), r["low"], r["low_date"], None),
                     _comp(msg("Máxima", "High"), r["high"], r["high_date"], None)])
    q = quote52 or {}
    hi, lo = _f(q.get("high52")), _f(q.get("low52"))
    if hi and lo and hi >= lo > 0:
        return _bar("range_52w", label, lo, None, hi, currency, q.get("source") or "brapi", q.get("date"),
                    msg("Mínima e máxima de 52 semanas informadas pela cotação da brapi (intradiárias): o histórico "
                        "gravado não cobre o ano inteiro.",
                        "52-week low and high as brapi's quote reports them (intraday): the stored history does not "
                        "cover the whole year."),
                    [_comp(msg("Mínima 52s", "52w low"), lo, q.get("date"), q.get("source")),
                     _comp(msg("Máxima 52s", "52w high"), hi, q.get("date"), q.get("source"))])
    if r and r["span_days"] >= 60:
        miss = coverage_missing(r, FULL_52W_DAYS, f"history<{FULL_52W_DAYS}d")
        why = _coverage_text(r, miss)
        return _bar("range_52w", label, r["low"], None, r["high"], currency, " + ".join(r["sources"]), r["last"],
                    msg(f"Mínima e máxima de {r['first']} a {r['last']} ({r['n']} pregões) sobre "
                        f"{_basis_text(r['basis'])[0]} — faixa parcial: {why[0]}.",
                        f"Low and high from {r['first']} to {r['last']} ({r['n']} sessions) on "
                        f"{_basis_text(r['basis'])[1]} — partial range: {why[1]}."),
                    [_comp(msg("Mínima", "Low"), r["low"], r["low_date"], None),
                     _comp(msg("Máxima", "High"), r["high"], r["high_date"], None)],
                    missing=miss)
    span = r["span_days"] if r else 0
    raise Unavailable(f"histórico de preços de {span} dias: curto demais para a faixa de 52 semanas",
                      f"{span} days of price history: too short for the 52-week range")


def range_long_bar(bars: list[dict], currency: str, years: int = YEARS_LONG) -> dict:
    label = msg(f"Faixa de {years} anos", f"{years}-year range")
    r = price_range(bars, round(years * 365.25))
    if not r or r["span_days"] < MIN_LONG_DAYS:
        span = r["span_days"] if r else 0
        raise Unavailable(f"histórico de preços de {span} dias (mínimo {MIN_LONG_DAYS}): sem a faixa de {years} anos",
                          f"{span} days of price history (minimum {MIN_LONG_DAYS}): no {years}-year range")
    span_y = r["span_days"] / 365.25
    miss = coverage_missing(r, FULL_LONG_DAYS, f"history {span_y:.1f}y<{years}y")
    why = _coverage_text(r, miss) if miss else None
    tail = (f" — faixa parcial: {why[0]}", f" — partial range: {why[1]}") if why else ("", "")
    return _bar("range_5y", label, r["low"], None, r["high"], currency, " + ".join(r["sources"]), r["last"],
                msg(f"Mínima e máxima de {r['first']} a {r['last']} ({r['n']} pregões), sobre "
                    f"{_basis_text(r['basis'])[0]}; preços em unidades de ações atuais (ajustados por desdobramentos, "
                    f"não por proventos){tail[0]}.",
                    f"Low and high from {r['first']} to {r['last']} ({r['n']} sessions), on "
                    f"{_basis_text(r['basis'])[1]}; prices in current-share units (split-adjusted, not "
                    f"dividend-adjusted){tail[1]}."),
                [_comp(msg("Mínima", "Low"), r["low"], r["low_date"], None),
                 _comp(msg("Máxima", "High"), r["high"], r["high_date"], None)],
                missing=miss)


# ------------------------------------------------------------------ DCF (pure, on dcf.calc's output)

def _inner(grid: dict) -> list[tuple[float, float, float | None]]:
    """Every cell of the 3×3 block around the centre of a dcf sensitivity grid as (row, col, value); value None where
    the grid has none (e.g. WACC ≤ g)."""
    rows, cols, vals = grid.get("rows") or [], grid.get("cols") or [], grid.get("values") or []
    if not rows or not cols or not vals:
        return []
    ci, cj = len(rows) // 2, len(cols) // 2
    picked = []
    for i in range(max(0, ci - 1), min(len(rows), ci + 2)):
        row = (vals[i] if i < len(vals) else None) or []
        for j in range(max(0, cj - 1), min(len(cols), cj + 2)):
            picked.append((rows[i], cols[j], _f(row[j]) if j < len(row) else None))
    return picked


def dcf_bar(out: dict, price_currency: str) -> dict:
    """Bar from dcf.calc's answer (or raises Unavailable with the reason)."""
    label = msg("DCF (caso base ± sensibilidade)", "DCF (base case ± sensitivity)")
    if out.get("currency") and out["currency"] != price_currency:
        raise Unavailable(f"DCF em {out['currency']} e preço em {price_currency}: moedas diferentes (BDR/ADR?) — "
                          "não comparável sem câmbio e razão de conversão",
                          f"DCF in {out['currency']} and price in {price_currency}: different currencies (BDR/ADR?) — "
                          "not comparable without FX and the conversion ratio")
    val = out.get("valuation") or {}
    per = _f(val.get("per_share"))
    if per is None:
        miss = ", ".join(map(str, out.get("missing") or []))
        raise Unavailable("DCF sem valor por ação" + (f": faltam {miss}" if miss else ""),
                          "DCF without a value per share" + (f": missing {miss}" if miss else ""))
    if per <= 0:
        raise Unavailable(f"DCF dá valor por ação ≤ 0 ({per:.2f}) com as premissas padrão",
                          f"DCF gives a value per share ≤ 0 ({per:.2f}) on the default assumptions")
    model = out.get("model") or "fcff"
    sens = out.get("sensitivity") or {}
    settings = out.get("settings") or {}
    if model == "rim":
        grid, how = sens.get("ke_g") or {}, msg("Ke ± 1 pp × g ± 0,5 pp", "Ke ± 1 pp × g ± 0.5 pp")
    elif settings.get("tv") == "exit":
        grid, how = sens.get("wacc_exit") or {}, msg("WACC ± 1 pp × múltiplo de saída ± 1 passo",
                                                     "WACC ± 1 pp × exit multiple ± 1 step")
    else:
        grid, how = sens.get("wacc_g") or {}, msg("WACC ± 1 pp × g ± 0,5 pp", "WACC ± 1 pp × g ± 0.5 pp")
    picked = _inner(grid)
    xs = [v for _, _, v in picked if v is not None and v > 0]
    bad = [(r, c, v) for r, c, v in picked if v is None or v <= 0]
    missing, notes = [], []
    if len(xs) >= 2:
        low, high = min(min(xs), per), max(max(xs), per)
        if bad:
            missing.append(f"sensitivity: {len(bad)}/{len(picked)} cells ≤ 0 or undefined")
            notes.append(msg(f"{len(bad)} de {len(picked)} células da grade têm valor ≤ 0 ou indefinido (p.ex. WACC ≤ g) "
                             "e ficaram fora da faixa: o mínimo da barra subestima o pior caso.",
                             f"{len(bad)} of {len(picked)} grid cells are ≤ 0 or undefined (e.g. WACC ≤ g) and were left "
                             "out of the range: the bar's low understates the downside."))
    else:
        low = high = per
        missing.append("sensitivity")
        notes.append(msg("Grade de sensibilidade indisponível: só o caso base.", "Sensitivity grid unavailable: base case only."))
    basis = out.get("basis") or {}
    px = basis.get("price") or {}
    filings = basis.get("filings") or []
    last_f = filings[-1] if filings else {}
    inputs = out.get("inputs") or {}
    comps = [_comp(msg("Caso base", "Base case"), per, basis.get("valuation_date"), "dcf.py")]
    rate_key = "ke" if model == "rim" else "wacc"
    rate = _f(val.get(rate_key))
    if rate is not None:
        comps.append(_comp(msg("Ke" if model == "rim" else "WACC", "Ke" if model == "rim" else "WACC"), rate,
                           ((out.get("wacc") or {}).get("asof")) or basis.get("valuation_date"), "wacc.py", "%"))
    if _f(val.get("g")) is not None:
        comps.append(_comp(msg("g perpetuidade", "Terminal g"), val["g"], None, (inputs.get("g") or {}).get("source"), "%"))
    if model != "rim" and _f(val.get("net_debt")) is not None:
        comps.append(_comp(msg("Dívida líquida", "Net debt"), val["net_debt"], (inputs.get("net_debt") or {}).get("date"),
                           (inputs.get("net_debt") or {}).get("source"), "money"))
    if _f(val.get("shares")) is not None:
        comps.append(_comp(msg("Ações (todas as classes)", "Shares (all classes)"), val["shares"],
                           (inputs.get("shares") or {}).get("date"), (inputs.get("shares") or {}).get("source"), "count"))
    if last_f:
        comps.append(_comp(msg(f"Última demonstração ({last_f.get('label')})", f"Latest filing ({last_f.get('label')})"),
                           None, last_f.get("available_at") or last_f.get("dt_refer"), last_f.get("doc")))
    if px:
        comps.append(_comp(msg("Preço usado pela DCF", "Price used by the DCF"), _f(px.get("price")), px.get("date"), px.get("source")))
    for r, c, v in picked:
        cell = f"{grid.get('row_key', '').upper()} {r:.2f}% × {grid.get('col_key', '')} {c:.2f}"
        out_of_range = v is None or v <= 0
        comps.append(_comp(msg(cell + (" (fora da faixa)" if out_of_range else ""),
                               cell + (" (left out)" if out_of_range else "")), v, None, "sensitivity"))
    for w in (out.get("warnings") or [])[:3]:
        if isinstance(w, list) and len(w) == 2:
            notes.append(w)
    notes.append(msg("Valor por ação = patrimônio ÷ total de ações (todas as classes): ON e PN valem o mesmo na DCF.",
                     "Value per share = equity ÷ total shares (all classes): common and preferred are worth the same in the DCF."))
    model_txt = msg("lucro residual (banco/seguradora)", "residual income (bank/insurer)") if model == "rim" else msg("FCFF", "FCFF")
    return _bar("dcf", label, low, per, high, out.get("currency"),
                " + ".join(basis.get("sources") or []) or "dcf.py", basis.get("valuation_date"),
                msg(f"DCF ({model_txt[0]}) com as premissas padrão; faixa = mínimo e máximo da grade {how[0]} em torno do "
                    "caso base (bloco 3×3 da sensibilidade do DCF).",
                    f"DCF ({model_txt[1]}) on the default assumptions; range = min and max of the {how[1]} grid around the "
                    "base case (the 3×3 block of DCF's sensitivity)."),
                comps, notes, missing, model=model)


def case_units_date(c: dict) -> str | None:
    """The date whose share units a saved case's per_share is in. A case valued as of a past date (summary.asof) used
    the close traded on its price date with the share count filed then (dcf as-traded units); a case valued on the
    data of the day it was computed used brapi's history as restated on that day."""
    s = c.get("summary") or {}
    if s.get("asof"):
        return str(s.get("price_date") or s["asof"])[:10]
    return (str(s.get("valuation_date") or s.get("computed_at") or c.get("created_at") or "")[:10]) or None


def cases_bar(cases: list[dict], price_currency: str, dcf_currency: str | None,
              events: list[tuple[str, float]] | None = None) -> dict:
    """Bar from the user's saved DCF cases (dcf.list_cases rows: name, version, created_at, summary{per_share,
    scenario, computed_at, asof, valuation_date, price_date}). Each value is restated to today's share units with the
    share events (last cum date, factor) on or after case_units_date (dcf.event_factor's rule); events None = not
    available: values kept as recorded, bar partial. Personal."""
    from .dcf import event_factor
    label = msg("DCF — casos salvos", "DCF — saved cases")
    if dcf_currency and dcf_currency != price_currency:
        raise Unavailable(f"casos em {dcf_currency} e preço em {price_currency}: moedas diferentes",
                          f"cases in {dcf_currency} and price in {price_currency}: different currencies")
    used, skipped, unverified, notes = [], [], [], []
    for c in cases:
        s = c.get("summary") or {}
        v = _f(s.get("per_share"))
        if v is None or v <= 0:
            skipped.append(c.get("name"))
            continue
        units = case_units_date(c)
        k = 1.0
        if events is None or units is None:
            unverified.append(c.get("name"))
        else:
            k = event_factor(events, units) or 1.0
            if abs(k - 1.0) > 1e-9:
                notes.append(msg(f"{c.get('name')}: {v:.2f} em ações de {units} ÷ {k:g} (desdobramentos/grupamentos/"
                                 f"bonificações depois) = {v / k:.2f} em ações de hoje.",
                                 f"{c.get('name')}: {v:.2f} in shares of {units} ÷ {k:g} (splits/reverse splits/bonus "
                                 f"issues since) = {v / k:.2f} in today's shares."))
        used.append((c, s, v / k, units))
    if not used:
        names = ", ".join(map(str, skipped))
        raise Unavailable("nenhum caso salvo com valor por ação" + (f" ({names} sem valor)" if skipped else ""),
                          "no saved case with a value per share" + (f" ({names} without one)" if skipped else ""))
    vals = [v for _, _, v, _ in used]
    base = next((v for c, s, v, _ in used if str(c.get("name") or "").strip().lower() == "base"), None)
    if base is None:
        base = next((v for c, s, v, _ in used if s.get("scenario") == "base"), None)
    mid = base if base is not None else statistics.median(vals)
    valued = [str(s.get("asof") or s.get("valuation_date") or s.get("computed_at") or c.get("created_at") or "")[:10]
              for c, s, _, _ in used]
    when = max(valued) or None
    comps = []
    for (c, s, v, units), vd in zip(used, valued):
        name = f"{c.get('name')} v{c.get('version')}" + (f" ({s['scenario']})" if s.get("scenario") else "")
        kind = msg(f" — avaliado em {s['asof']}", f" — valued as of {s['asof']}") if s.get("asof") else msg("", "")
        comps.append(_comp(msg(name + kind[0], name + kind[1]), v, vd or None, "dcf_case"))
        saved = str(s.get("computed_at") or c.get("created_at") or "")[:10]
        if saved:
            comps.append(_comp(msg(f"{c.get('name')}: salvo em", f"{c.get('name')}: saved on"), None, saved, "dcf_case"))
    notes.insert(0, msg("Valores gravados quando cada caso foi salvo (não recalculados com os dados de hoje); a data de "
                        "cada um é a data de avaliação (asof do caso, ou o dia em que foi calculado).",
                        "Values recorded when each case was saved (not recomputed on today's data); each one is dated "
                        "by its valuation date (the case's asof, or the day it was computed)."))
    if skipped:
        notes.append(msg(f"Sem valor por ação: {', '.join(map(str, skipped))}.", f"No value per share: {', '.join(map(str, skipped))}."))
    missing = ["cases<2"] if len(used) < 2 else []
    if unverified:
        missing.append("share_events")
        notes.append(msg(f"Eventos de ações (desdobramentos/grupamentos) indisponíveis: {', '.join(map(str, unverified))} "
                         "ficam nas unidades de ações da data de avaliação, não verificadas contra as de hoje.",
                         f"Share events (splits/reverse splits) unavailable: {', '.join(map(str, unverified))} stay in "
                         "the share units of their valuation date, not checked against today's."))
    return {**_bar("dcf_cases", label, min(vals), mid, max(vals), dcf_currency or price_currency, "dcf_case (seus casos)",
                   when,
                   msg("Mínimo e máximo do valor por ação dos casos DCF salvos (última versão de cada nome), em ações de "
                       "hoje (divididos pelos eventos de ações após a data de avaliação); meio = o caso \"base\" (ou de "
                       "cenário base), senão a mediana.",
                       "Min and max value per share of the saved DCF cases (latest version of each name), in today's "
                       "shares (divided by the share events after the valuation date); mid = the case named \"base\" "
                       "(or with the base scenario), else the median."),
                   comps, notes, missing), "personal": True}


# ------------------------------------------------------------------ comparable multiples (pure)

def peer_range(values: list[float], q=PEER_Q) -> tuple[float, float, float]:
    xs = sorted(values)
    return quantile(xs, q[0]), quantile(xs, 0.5), quantile(xs, q[1])


def comps_bars(target: dict, peers: list[dict], currency: str, source: str = "brapi Pro",
               min_peers: int = MIN_PEERS, financial: list | None = None) -> tuple[list[dict], list[dict]]:
    """Implied value per share from each peer multiple (see the module docstring). target/peers are comps rows
    (price, market_cap, ev, pe, pvp, ev_ebitda, ev_revenue, statement_date, ingested_at, ticker); a non-positive or
    missing multiple is excluded. financial: [pt, en] reason when the company is a bank/insurer (financial_reason):
    the EV-based multiples are unavailable. Returns (bars, unavailable)."""
    bars, unav = [], []
    price, mcap, ev = _f(target.get("price")), _f(target.get("market_cap")), _f(target.get("ev"))
    t_when = target.get("statement_date")
    p_when = (target.get("ingested_at") or "")[:10] or None
    for key, pt, en, field, kind in MULTIPLES:
        label = msg(pt, en)
        if kind == "ev" and financial:
            unav.append(_unavailable(key, label, msg(
                f"EV não significativo para banco/seguradora ({financial[0]}): a dívida é captação operacional, não "
                "estrutura de capital — use P/L e P/VP",
                f"EV is not meaningful for a bank/insurer ({financial[1]}): debt is operating funding, not capital "
                "structure — use P/E and P/B"), source))
            continue
        valid, excluded = [], []
        for p in peers:
            x = _f(p.get(field))
            if x is not None and x > 0:
                valid.append((p, x))
            else:
                excluded.append(p.get("ticker"))
        own = _f(target.get(field))
        mname = METRIC_NAME[field]
        if own is None or own <= 0:
            unav.append(_unavailable(key, label, msg(
                f"{pt.split(' dos')[0]} da empresa não significativo ({mname[0]} ≤ 0 ou ausente)",
                f"the company's own {en.split('Peer ')[-1]} is not meaningful ({mname[1]} ≤ 0 or missing)"), source))
            continue
        if price is None or price <= 0:
            unav.append(_unavailable(key, label, msg("preço da empresa ausente na brapi", "company price missing at brapi"), source))
            continue
        if len(valid) < min_peers:
            unav.append(_unavailable(key, label, msg(
                f"só {len(valid)} pares com múltiplo positivo (mínimo {min_peers})",
                f"only {len(valid)} peers with a positive multiple (minimum {min_peers})"), source))
            continue
        lo_m, med_m, hi_m = peer_range([x for _, x in valid])
        comps = []
        if kind == "equity":
            metric = price / own                     # EPS or BVPS at brapi's price
            implied = lambda m: m * metric           # noqa: E731
            formula = msg(f"preço implícito = múltiplo dos pares × {mname[0]}; {mname[0]} = preço ÷ {pt.split(' dos')[0]} "
                          f"próprio = {price:.2f} ÷ {own:.2f} = {metric:.4g}",
                          f"implied price = peer multiple × {mname[1]}; {mname[1]} = price ÷ own {en.split('Peer ')[-1]} "
                          f"= {price:.2f} ÷ {own:.2f} = {metric:.4g}")
            comps.append(_comp(msg(mname[0], mname[1]), metric, p_when, source))
        else:
            if mcap is None or mcap <= 0 or ev is None:
                unav.append(_unavailable(key, label, msg("EV ou valor de mercado da empresa ausente na brapi",
                                                         "company EV or market cap missing at brapi"), source))
                continue
            metric = ev / own
            net_debt = ev - mcap
            shares = mcap / price
            implied = lambda m: (m * metric - net_debt) / shares  # noqa: E731
            formula = msg(f"preço implícito = (múltiplo dos pares × {mname[0]} − dívida líquida) ÷ ações; "
                          f"{mname[0]} = EV ÷ múltiplo próprio; dívida líquida = EV − valor de mercado; ações = valor de "
                          "mercado ÷ preço (todos da brapi, mesma data)",
                          f"implied price = (peer multiple × {mname[1]} − net debt) ÷ shares; {mname[1]} = EV ÷ own "
                          "multiple; net debt = EV − market cap; shares = market cap ÷ price (all from brapi, same date)")
            comps += [_comp(msg(mname[0], mname[1]), metric, p_when, source, "money"),
                      _comp(msg("EV", "EV"), ev, p_when, source, "money"),
                      _comp(msg("Valor de mercado", "Market cap"), mcap, p_when, source, "money"),
                      _comp(msg("Dívida líquida (EV − valor de mercado)", "Net debt (EV − market cap)"), net_debt, p_when, source, "money"),
                      _comp(msg("Ações (valor de mercado ÷ preço)", "Shares (market cap ÷ price)"), shares, p_when, source, "count")]
        low, mid, high = implied(lo_m), implied(med_m), implied(hi_m)
        comps = [_comp(msg(f"{pt.split(' dos')[0]} próprio", f"Own {en.split('Peer ')[-1]}"), own, p_when, source, "x"),
                 _comp(msg("Preço (brapi)", "Price (brapi)"), price, p_when, source),
                 *comps,
                 _comp(msg("Última demonstração anual (brapi)", "Latest annual statement (brapi)"), None, t_when, source),
                 _comp(msg("Pares p25", "Peers p25"), lo_m, None, source, "x"),
                 _comp(msg("Pares mediana", "Peers median"), med_m, None, source, "x"),
                 _comp(msg("Pares p75", "Peers p75"), hi_m, None, source, "x"),
                 *[_comp(msg(str(p.get("ticker")), str(p.get("ticker"))), x, p.get("statement_date"), source, "x") for p, x in valid]]
        notes = []
        if excluded:
            notes.append(msg(f"Excluídos (múltiplo ≤ 0 ou ausente): {', '.join(map(str, excluded))}.",
                             f"Excluded (multiple ≤ 0 or missing): {', '.join(map(str, excluded))}."))
        if len(valid) < 5:
            notes.append(msg(f"Só {len(valid)} pares: os percentis dependem de um ou dois nomes (instáveis).",
                             f"Only {len(valid)} peers: the percentiles hinge on one or two names (unstable)."))
        if low <= 0:
            notes.append(msg("No p25 dos pares o patrimônio implícito é ≤ 0 (dívida líquida acima do EV implícito).",
                             "At the peers' p25 the implied equity is ≤ 0 (net debt above the implied EV)."))
        if mid <= 0:
            unav.append(_unavailable(key, label, msg(
                f"valor implícito ≤ 0 na mediana dos pares ({mid:.2f}): dívida líquida acima do EV implícito",
                f"implied value ≤ 0 at the peers' median ({mid:.2f}): net debt above the implied EV"), source))
            continue
        bars.append(_bar(key, label, low, mid, high, currency, source, p_when,
                         msg(f"Percentis 25–75 (mediana no meio) de {len(valid)} pares; " + formula[0] + ".",
                             f"25th–75th percentile (median in the middle) of {len(valid)} peers; " + formula[1] + "."),
                         comps, notes, peers_used=[p.get("ticker") for p, _ in valid], peers_excluded=excluded))
    return bars, unav


def analyst_bar(target: dict, currency: str, source: str = "brapi Pro") -> dict:
    """Third-party target prices (brapi financialData). Raises LookupError "sem estimativas disponíveis" when empty."""
    lo, mean, hi = _f(target.get("target_low")), _f(target.get("target_mean")), _f(target.get("target_high"))
    vals = [x for x in (lo, mean, hi) if x is not None and x > 0]
    if not vals:
        raise Unavailable("sem estimativas disponíveis", "no estimates available")
    missing = [k for k, x in (("target_low", lo), ("target_mean", mean), ("target_high", hi)) if x is None or x <= 0]
    n = _f(target.get("n_analysts"))
    when = (target.get("ingested_at") or "")[:10] or None
    comps = [_comp(msg("Alvo mínimo", "Low target"), lo, when, source), _comp(msg("Alvo médio", "Mean target"), mean, when, source),
             _comp(msg("Alvo máximo", "High target"), hi, when, source)]
    if n is not None:
        comps.append(_comp(msg("Nº de analistas", "# analysts"), n, when, source, "count"))
    if target.get("recommendation"):
        comps.append(_comp(msg("Recomendação", "Recommendation"), target["recommendation"], when, source, "text"))
    notes = [msg("Consenso de terceiros repassado pela brapi (fonte primária não identificada); não é recomendação.",
                 "Third-party consensus passed on by brapi (primary source not identified); not a recommendation.")]
    if missing:
        notes.append(msg("Faixa incompleta: " + ", ".join(missing) + " ausente(s).", "Incomplete range: " + ", ".join(missing) + " missing."))
    return _bar("analyst", msg("Preço-alvo de analistas", "Analyst target price"), min(vals), mean, max(vals), currency,
                source, when, msg("Alvo mínimo, médio e máximo dos analistas (terceiros) como a brapi informa.",
                                  "Low, mean and high analyst targets (third-party) as brapi reports them."),
                comps, notes, missing)


# ------------------------------------------------------------------ own historical P/E (pure)

def own_pe_bar(history: list[dict], bars: list[dict], currency: str, shares: float | None = None,
               years: int = YEARS_LONG, min_obs: int = OWN_MIN_OBS) -> dict:
    """Own trailing P/E range × today's earnings (module docstring). history: dcf periods (kind FY/LTM, ni, end,
    available_at, label); bars: restated, ascending."""
    label = msg(f"P/L histórico próprio ({years} anos)", f"Own historical P/E ({years}Y)")
    fy_all = [p for p in history if p.get("kind") == "FY" and _f(p.get("ni")) is not None]
    fy = sorted((p for p in fy_all if p.get("available_at")), key=lambda p: str(p["available_at"])[:10])
    ltm = next((p for p in history if p.get("kind") == "LTM" and _f(p.get("ni")) is not None), None)
    cur = ltm or max(fy_all, key=lambda p: p.get("end") or "", default=None)
    if cur is None:
        raise Unavailable("sem lucro líquido nas demonstrações", "no net income in the statements")
    ni_now = _f(cur["ni"])
    if ni_now <= 0:
        raise Unavailable(f"lucro atual ({cur.get('label')}) ≤ 0: P/L não significativo",
                          f"current earnings ({cur.get('label')}) ≤ 0: P/E not meaningful")
    if not fy or not bars:
        raise Unavailable("sem histórico de lucros datados ou de preços", "no dated earnings history or no prices")
    since = (date.fromisoformat(bars[-1]["date"]) - timedelta(days=round(years * 365.25))).isoformat()
    # fiscal years without a delivery date that would have been the known one inside the window
    undated = [p for p in fy_all if not p.get("available_at") and str(p.get("end") or "") >= f"{int(since[:4]) - 1}"]
    implied, pes, dropped, j, known = [], [], 0, 0, None
    for b in (b for b in bars if b["date"] >= since):
        # known from the session after its delivery: a filing received on day D (often after the close) is not in D's close
        while j < len(fy) and str(fy[j]["available_at"])[:10] < b["date"]:
            known = fy[j]
            j += 1
        if known is None:
            continue
        ni = _f(known["ni"])
        if ni <= 0:
            dropped += 1
            continue
        implied.append(b["close"] * ni_now / ni)
        if shares:
            pes.append(b["close"] * shares / ni)
    if len(implied) < min_obs:
        raise Unavailable(f"só {len(implied)} pregões com lucro positivo conhecido (mínimo {min_obs})",
                          f"only {len(implied)} sessions with known positive earnings (minimum {min_obs})")
    xs = sorted(implied)
    low, mid, high = quantile(xs, OWN_Q[0]), quantile(xs, 0.5), quantile(xs, OWN_Q[1])
    comps = [_comp(msg(f"Lucro atual ({cur.get('label')})", f"Current earnings ({cur.get('label')})"), ni_now,
                   cur.get("available_at") or cur.get("end"), cur.get("doc"), "money")]
    if pes:
        ps = sorted(pes)
        comps += [_comp(msg("P/L p10", "P/E p10"), quantile(ps, OWN_Q[0]), None, None, "x"),
                  _comp(msg("P/L mediano", "Median P/E"), quantile(ps, 0.5), None, None, "x"),
                  _comp(msg("P/L p90", "P/E p90"), quantile(ps, OWN_Q[1]), None, None, "x"),
                  _comp(msg("LPA atual", "Current EPS"), ni_now / shares, cur.get("end"), None)]
    comps += [_comp(msg(f"Lucro {p.get('label')}", f"Earnings {p.get('label')}"), _f(p["ni"]), str(p["available_at"])[:10],
                    p.get("doc"), "money") for p in fy if str(p["available_at"])[:10] >= since or p is known]
    notes = [msg("Lucro anual (exercício fiscal) conhecido em cada data pela data de entrega; entre exercícios o P/L usa "
                 "o último exercício, não os 12 meses móveis. Contagem de ações constante (recompras e emissões ignoradas).",
                 "Fiscal-year earnings known on each date by filing date; between fiscal years the P/E uses the latest "
                 "fiscal year, not trailing twelve months. Constant share count (buybacks and issuance ignored).")]
    if dropped:
        notes.append(msg(f"{dropped} pregões com lucro ≤ 0 excluídos.", f"{dropped} sessions with earnings ≤ 0 excluded."))
    missing = []
    if undated:
        names = ", ".join(str(p.get("label")) for p in undated)
        missing.append("available_at: " + names)
        notes.append(msg(f"Exercícios sem data de entrega ignorados ({names}): nos pregões depois deles o P/L usa um "
                         "exercício mais antigo.",
                         f"Fiscal years without a delivery date skipped ({names}): sessions after them use an older "
                         "fiscal year in the P/E."))
    first = next(b["date"] for b in bars if b["date"] >= since)
    span = (date.fromisoformat(bars[-1]["date"]) - date.fromisoformat(first)).days
    if span < FULL_LONG_DAYS:
        missing.insert(0, f"history {span / 365.25:.1f}y<{years}y")
    return _bar("own_pe", label, low, mid, high, currency, (cur.get("doc") or "") + " + preços / prices",
                bars[-1]["date"],
                msg(f"Percentis 10–90 (mediana no meio) de {len(implied)} pregões: fechamento × (lucro atual ÷ lucro "
                    "conhecido no dia) = P/L daquele dia × LPA atual.",
                    f"10th–90th percentile (median in the middle) of {len(implied)} sessions: close × (current earnings ÷ "
                    "earnings known that day) = that day's P/E × current EPS."),
                comps, notes, missing)


# ------------------------------------------------------------------ assembly (pure)

def assemble(ticker: str, price: dict, currency: str, bars: list[dict], unavailable: list[dict]) -> dict:
    """Currency check, order, distance to the price and the axis. price: {value, date, source}."""
    p = _f(price.get("value"))
    ok, unav = [], list(unavailable)
    for b in bars:
        if b.get("currency") and b["currency"] != currency:
            unav.append(_unavailable(b["key"], b["label"], msg(
                f"valores em {b['currency']} e preço em {currency}: moedas diferentes (BDR/ADR?) — não comparável sem "
                "câmbio e razão de conversão",
                f"values in {b['currency']} and price in {currency}: different currencies (BDR/ADR?) — not comparable "
                "without FX and the conversion ratio"), b.get("source")))
            continue
        vs = {k: (b[k] / p - 1) * 100 if p and b.get(k) is not None else None for k in ("low", "mid", "high")}
        ok.append({**b, "currency": currency, "vs_price": vs})
    rank = {k: i for i, k in enumerate(ORDER)}
    ok.sort(key=lambda b: rank.get(b["key"], len(ORDER)))
    unav.sort(key=lambda b: rank.get(b["key"], len(ORDER)))
    xs = [x for b in ok for x in (b["low"], b["high"]) if x is not None] + ([p] if p else [])
    axis = None
    if xs:
        lo, hi = min(xs), max(xs)
        pad = (hi - lo) * 0.06 or abs(hi) * 0.1 or 1.0
        axis = {"min": lo - pad if lo - pad > 0 or lo <= 0 else 0.0, "max": hi + pad}
    return {"ticker": ticker, "currency": currency, "unit": CUR_UNIT.get(currency, (f"{currency}/ação", f"{currency}/share")),
            "price": price, "bars": ok, "unavailable": unav, "axis": axis,
            "personal": any(b.get("personal") for b in ok)}


METHOD_NOTES = [
    msg("Cada barra é uma faixa de valor por ação na moeda do preço; o traço no meio é o caso base ou a mediana. Faixas "
        "de preço (52 semanas, 5 anos) não têm meio.",
        "Each bar is a value-per-share range in the price's currency; the tick in the middle is the base case or the "
        "median. Price ranges (52 weeks, 5 years) have no middle."),
    msg("Métodos sem dados aparecem como \"não disponível\" com o motivo — nunca como barra em zero. Barras com dados "
        "incompletos são marcadas como parciais com a lista do que faltou.",
        "Methods without data show as \"not available\" with the reason — never as a bar at zero. Bars with incomplete "
        "data are marked partial with the list of what was missing."),
    msg("Os métodos não são independentes nem probabilidades: DCF depende das premissas padrão, múltiplos dependem da "
        "escolha de pares (mesmo setor da brapi, por valor de mercado) e de definições da brapi diferentes das da CVM.",
        "The methods are neither independent nor probabilities: DCF rests on the default assumptions, multiples on the "
        "peer choice (same brapi sector, by market cap) and on brapi's definitions, which differ from CVM's."),
]


# ------------------------------------------------------------------ I/O

def _share_events(t: str, kind: str) -> list[tuple[str, float]]:
    """(last cum date, factor) of the splits, reverse splits and bonus issues (/api/events: brapi for B3, Tiingo for
    the US). Tiingo dates a split by its ex-date: the day before is its last cum date."""
    from . import stats_api
    from .sources import brapi
    evs = brapi.share_events(stats_api.h_events({}, t)["items"])
    if kind == "US":
        evs = [((date.fromisoformat(d[:10]) - timedelta(days=1)).isoformat(), k) for d, k in evs]
    return evs


def _prices(t: str, kind: str) -> dict:
    from . import app, markets
    from .sources import cotahist
    r = markets.route(t)
    d = markets.prices(r) if r is not None else app.h_prices({}, t)
    src = " + ".join(d.get("sources") or []) or None
    raw = [b if b.get("source") else {**b, "source": src} for b in d.get("bars") or [] if _f(b.get("close"))]
    units = d.get("cotahist_units")
    events = None
    if (kind != "US" and units != "current"
            and any(b.get("source") == cotahist.SOURCE and b.get("close_raw") is None for b in raw)):
        try:
            events = _share_events(t, kind)
        except Exception:  # noqa: BLE001 — without the events the raw bars are flagged unverified
            events = None
    bars, notes = restate_bars(raw, cotahist.SOURCE, events, units)
    sec = d.get("security") or {}
    return {"bars": bars, "notes": notes, "name": sec.get("name"), "sources": d.get("sources") or [],
            "ingested_at": d.get("ingested_at"), "errors": d.get("errors") or [], "stale_reason": d.get("stale_reason")}


def _quote52(t: str) -> dict | None:
    from .sources import brapi
    q = brapi.quote(t)
    return {"high52": q.get("high52"), "low52": q.get("low52"), "date": str(q.get("time") or "")[:10] or None,
            "source": q.get("source") or "brapi"}


def _dcf(t: str, refresh: bool) -> dict:
    from . import dcf
    return dcf.calc(t, {"refresh": "1"} if refresh else {}, assumptions=False)


def _cases(t: str) -> list[dict]:
    from . import dcf
    return dcf.list_cases(t).get("cases") or []


def _comps(t: str, peers, n: int, refresh: bool) -> dict:
    from . import comps
    return comps.comps(t, peers, n, force=refresh)


def _us_filer(t: str) -> dict:
    """The SEC forms of a .US company (newest first) from its submissions file (cached a day by edgar)."""
    from . import markets
    from .sources import edgar
    r = markets.route(t)
    row = edgar.lookup(r.symbol)
    if not row:
        raise LookupError(f"{r.symbol}: CIK não encontrado na SEC / {r.symbol}: CIK not found at the SEC")
    s, meta = edgar.submissions(int(row["cik"]))
    forms = ((s.get("filings") or {}).get("recent") or {}).get("form") or []
    return {"forms": list(forms[:300]), "cik": int(row["cik"]), "fetched_at": (meta or {}).get("fetched_at")}


def _today() -> date:
    return date.today()


def sessions_since(day: str, today: date) -> int:
    """Weekdays after `day` up to and including today: sessions the price has missed (holidays not counted)."""
    d0 = date.fromisoformat(day[:10])
    return sum(1 for k in range(1, (today - d0).days + 1) if (d0 + timedelta(days=k)).weekday() < 5)


def _parse(q: dict) -> dict:
    n = q.get("n") or "8"
    if not str(n).isdigit() or not 3 <= int(n) <= 30:
        raise ValueError("n (pares) entre 3 e 30 / n (peers) between 3 and 30")
    cases = str(q.get("cases") or "").strip().lower() in ("1", "true", "yes", "sim", "on")
    return {"cases": cases, "n": int(n), "peers": q.get("peers") or None, "refresh": q.get("refresh") == "1"}


FUNDAMENTAL_KEYS = (("dcf", msg("DCF (caso base ± sensibilidade)", "DCF (base case ± sensitivity)")),
                    ("dcf_cases", msg("DCF — casos salvos", "DCF — saved cases")),
                    ("own_pe", msg(f"P/L histórico próprio ({YEARS_LONG} anos)", f"Own historical P/E ({YEARS_LONG}Y)")))


def football(ticker: str, q: dict | None = None) -> dict:
    o = _parse(q or {})
    t = ticker.upper()
    kind = security_kind(t)
    if kind == "OTHER":
        raise ValueError("FFLD cobre ações da B3 e dos EUA (TICKER.US) / FFLD covers B3 and US stocks (TICKER.US)")
    currency = "USD" if kind == "US" else "BRL"
    errors: dict[str, str] = {}
    unav: list[dict] = []
    notes: list[list] = []
    jobs = {"prices": lambda: _prices(t, kind)}
    if kind == "BDR":
        reason = msg("BDR: preço em R$ por recibo, fundamentos da empresa estrangeira em outra moeda e na razão BDR/ação "
                     "— moedas diferentes, não comparável sem câmbio e razão de conversão",
                     "BDR: price in R$ per receipt, the foreign company's fundamentals in another currency and the "
                     "BDR/share ratio — different currencies, not comparable without FX and the conversion ratio")
        for k, lab in (("dcf", msg("DCF", "DCF")), ("comps", msg("Múltiplos de pares", "Peer multiples")),
                       ("own_pe", msg("P/L histórico próprio", "Own historical P/E")),
                       ("analyst", msg("Preço-alvo de analistas", "Analyst target price"))):
            unav.append(_unavailable(k, lab, reason))
    else:
        jobs["dcf"] = lambda: _dcf(t, o["refresh"])
        if kind == "US":
            jobs["filer"] = lambda: _us_filer(t)
            unav.append(_unavailable("comps", msg("Múltiplos de pares", "Peer multiples"),
                                     msg("COMP (brapi Pro) cobre só ações da B3", "COMP (brapi Pro) covers B3 stocks only")))
            unav.append(_unavailable("analyst", msg("Preço-alvo de analistas", "Analyst target price"),
                                     msg("sem estimativas disponíveis (nenhuma fonte gratuita de preço-alvo para os EUA)",
                                         "no estimates available (no free target-price source for the US)")))
        else:
            jobs["comps"] = lambda: _comps(t, o["peers"], o["n"], o["refresh"])
        if o["cases"]:
            jobs["cases"] = lambda: _cases(t)
            jobs["events"] = lambda: _share_events(t, kind)
    res: dict = {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futs = {k: pool.submit(fn) for k, fn in jobs.items()}
        for k, f in futs.items():
            try:
                res[k] = f.result()
            except Exception as e:  # noqa: BLE001 — each method fails on its own; the field shows the reason
                errors[k] = str(e) or type(e).__name__
    if "prices" not in res:
        raise LookupError(f"sem preços para {t}: {errors.get('prices')} / no prices for {t}: {errors.get('prices')}")
    px = res["prices"]
    bars_px = px["bars"]
    if not bars_px:
        raise LookupError(f"sem preços para {t} / no prices for {t}")
    last = bars_px[-1]
    age = sessions_since(last["date"], _today())
    stale = age > STALE_SESSIONS
    price = {"value": last["close"], "date": last["date"], "source": last.get("source"),
             "ingested_at": px.get("ingested_at"), "age_sessions": age, "stale": stale,
             "basis": msg("último fechamento da série de preços (unidades de ações atuais)",
                          "last close of the price series (current-share units)")}
    if stale:
        why = f" ({px['stale_reason']})" if px.get("stale_reason") else ""
        notes.append(msg(f"Preço desatualizado: último fechamento em {last['date']}, {age} pregões atrás{why} — as "
                         "distâncias ao preço comparam com esse fechamento.",
                         f"Stale price: last close on {last['date']}, {age} sessions ago{why} — the distances to the "
                         "price compare with that close."))
    bars: list[dict] = []

    def attempt(key: str, label: list, fn, source: str | None = None):
        try:
            b = fn()
            if b:
                bars.append(b)
        except LookupError as e:
            unav.append(_unavailable(key, label, getattr(e, "pair", None) or msg(str(e), str(e)), source))
        except Exception as e:  # noqa: BLE001 — a malformed upstream answer must not take the other bars down
            unav.append(_unavailable(key, label, msg(f"erro: {e}", f"error: {e}"), source))
            errors[key] = str(e)

    # Prices.
    q52 = None
    r52 = price_range(bars_px, YEAR_DAYS)
    from . import config, fixtures
    if kind != "US" and not range_52w_complete(r52) and t != fixtures.TICKER and config.MODE != "fixtures":
        try:
            q52 = _quote52(t)
        except Exception as e:  # noqa: BLE001
            errors["quote52"] = str(e)
    attempt("range_52w", msg("Faixa de 52 semanas", "52-week range"), lambda: range_52w_bar(bars_px, currency, q52))
    attempt("range_5y", msg("Faixa de 5 anos", "5-year range"), lambda: range_long_bar(bars_px, currency))
    # US foreign private issuers (ADRs): fundamentals per ordinary share, price per ADS.
    foreign, filer_note = None, None
    if kind == "US":
        if "filer" in res:
            foreign = foreign_issuer(res["filer"]["forms"])
        else:
            filer_note = msg(f"Não verificado se é ADR/emissor estrangeiro (SEC: {errors.get('filer')}): se for, o valor é "
                             "por ação ordinária e o preço por ADS.",
                             f"Not checked whether this is an ADR/foreign issuer (SEC: {errors.get('filer')}): if it is, "
                             "the value is per ordinary share and the price per ADS.")
    # DCF and its derivatives.
    d = res.get("dcf")
    dcf_label = FUNDAMENTAL_KEYS[0][1]
    if foreign:
        why = msg(f"emissor estrangeiro na SEC (último relatório anual: {foreign}; ADR ou listagem estrangeira): "
                  "fundamentos por ação ordinária, muitas vezes em outra moeda, e preço por ADS — moedas/unidades "
                  "diferentes, não comparável sem câmbio e a razão ADS/ação",
                  f"foreign issuer at the SEC (latest annual report: {foreign}; ADR or foreign listing): fundamentals "
                  "per ordinary share, often in another currency, and price per ADS — different currencies/units, not "
                  "comparable without FX and the ADS ratio")
        for k, lab in FUNDAMENTAL_KEYS:
            if k != "dcf_cases" or o["cases"]:
                unav.append(_unavailable(k, lab, why, "SEC EDGAR"))
    elif kind != "BDR":
        if d is None:
            unav.append(_unavailable("dcf", dcf_label, msg(f"DCF indisponível: {errors.get('dcf')}", f"DCF unavailable: {errors.get('dcf')}"), "dcf.py"))
        elif kind == "UNIT":
            unav.append(_unavailable("dcf", dcf_label, msg(
                "ticker …11 (unit ou fundo): o preço é por unit/cota e a DCF dá valor por ação",
                "…11 ticker (unit or fund): the price is per unit/share of the fund and the DCF gives value per share"), "dcf.py"))
        else:
            attempt("dcf", dcf_label, lambda: dcf_bar(d, currency), "dcf.py")
        if o["cases"]:
            lab = FUNDAMENTAL_KEYS[1][1]
            if "cases" not in res:
                unav.append(_unavailable("dcf_cases", lab, msg(f"casos indisponíveis: {errors.get('cases')}",
                                                               f"cases unavailable: {errors.get('cases')}"), "dcf_case"))
            elif kind == "UNIT":
                unav.append(_unavailable("dcf_cases", lab, msg("ticker …11: preço por unit, casos DCF por ação",
                                                               "…11 ticker: price per unit, DCF cases per share"), "dcf_case"))
            else:
                attempt("dcf_cases", lab, lambda: cases_bar(res["cases"], currency, (d or {}).get("currency"),
                                                            res.get("events")), "dcf_case")
        own_lab = FUNDAMENTAL_KEYS[2][1]
        if d is None:
            unav.append(_unavailable("own_pe", own_lab, msg("sem as demonstrações (DCF indisponível)",
                                                            "no statements (DCF unavailable)"), "dcf.py"))
        elif d.get("currency") and d["currency"] != currency:
            unav.append(_unavailable("own_pe", own_lab, msg(f"lucro em {d['currency']} e preço em {currency}: moedas diferentes",
                                                            f"earnings in {d['currency']} and price in {currency}: different currencies")))
        else:
            sh = _f((d.get("valuation") or {}).get("shares")) or _f(((d.get("inputs") or {}).get("shares") or {}).get("value"))
            attempt("own_pe", own_lab, lambda: own_pe_bar(d.get("history") or [], bars_px, currency, sh))
    if filer_note:
        for b in bars:
            if b["key"] in ("dcf", "dcf_cases", "own_pe"):
                b["notes"].append(filer_note)
                b["missing"] = b["missing"] + ["adr_check"]
                b["partial"] = True
    # Comparable multiples and analyst targets.
    if kind in ("B3", "UNIT"):
        c = res.get("comps")
        if c is None:
            why = errors.get("comps") or "?"
            unav.append(_unavailable("comps", msg("Múltiplos de pares", "Peer multiples"),
                                     msg(f"COMP indisponível: {why}", f"COMP unavailable: {why}"), "brapi Pro"))
            unav.append(_unavailable("analyst", msg("Preço-alvo de analistas", "Analyst target price"),
                                     msg(f"sem estimativas disponíveis (brapi Pro: {why})",
                                         f"no estimates available (brapi Pro: {why})"), "brapi Pro"))
        else:
            src = c.get("source") or "brapi Pro"
            target = c.get("target") or {}
            cb, cu = comps_bars(target, c.get("peers") or [], currency, src, financial=financial_reason(d, target))
            for b in cb:
                sel = c.get("selection") or {}
                b["notes"].append(msg(
                    "Pares: " + (f"mesmo setor da brapi ({sel.get('sector')}), mais próximos em valor de mercado"
                                 if sel.get("method") == "sector" else "lista informada") + ".",
                    "Peers: " + (f"same brapi sector ({sel.get('sector')}), closest by market cap"
                                 if sel.get("method") == "sector" else "the list given") + "."))
                if c.get("stale"):
                    b["notes"].append(msg("Dados da brapi em cache vencido (atualização falhou).", "brapi data from a stale cache (refresh failed)."))
                if c.get("fixture"):
                    b["fixture"] = True
            bars += cb
            unav += cu
            attempt("analyst", msg("Preço-alvo de analistas", "Analyst target price"),
                    lambda: analyst_bar(target, currency, src), src)
    for b in bars:
        if b["key"] in ("range_52w", "range_5y", "own_pe"):
            b["notes"] = b["notes"] + px["notes"]
    out = assemble(t, price, currency, bars, unav)
    return {**out, "name": px.get("name") or (d or {}).get("name"), "kind": kind,
            "mode": "cases" if o["cases"] else "public", "method": METHOD_NOTES, "notes": notes,
            "foreign_issuer": foreign, "price_sources": px["sources"], "errors": errors, "computed_at": now_iso()}


def h_ffld(q, ticker):
    return football(ticker, q)


ROUTES_GET = [(r"^/api/ffld/([A-Za-z0-9.\-]+)$", h_ffld)]
