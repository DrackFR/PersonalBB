"""WACC: cost of capital calculator (CAPM cost of equity + after-tax cost of debt).

    Ke   = rf + β × ERP + CRP
    Kd'  = Kd × (1 − t)
    WACC = E/(E+D) × Ke + D/(E+D) × Kd'
    real = (1 + nominal) / (1 + π) − 1, π = implied inflation (default: breakeven of the two rf inputs)

Every input has a default with its source and can be overridden (query params, % a.a. unless noted):
  rf    Brazil: DI1 pre rate interpolated at 10 years (2520 DU, flat-forward on the B3 settlement curve);
        US: Treasury 10-year par yield. Both are nominal, local currency.
  infl  π for the real figures: breakeven of rf against the real rate (Brazil: NTN-B nearest to 10 years,
        Tesouro Direto buy rate; US: 10-year TIPS par yield).
  beta  OLS beta of weekly returns over 2 years vs Ibovespa (US: SPY), as BETA computes it; the
        Blume-adjusted value (0.67 β + 0.33) is reported alongside, not used by default.
  erp   equity risk premium — a conventional 5.0% placeholder, not a market estimate; edit it.
  crp   country risk premium — 0 by default: a local-currency rf (DI1) already prices Brazil risk;
        add CRP only when rf is a USD risk-free rate.
  kd    pre-tax cost of debt. Brazil: financial expenses of the last DFP (the "despesas financeiras"
        sub-account when the company splits out FX variation, else DRE 3.06.02) ÷ average gross debt
        (BPP 2.01.04 + 2.02.01, start and end of the year). US: interest expense ÷ average debt from
        SEC XBRL. Financial expenses include more than interest, so this is an approximation; when the
        result is missing or implausible (outside 1–40% a.a.) the default is rf + 2.0 p.p., flagged.
  tax   34% Brazil (IRPJ 25% + CSLL 9%), 21% US (federal statutory; state taxes not included).
  e, d  equity and debt values (currency units): market cap (brapi / Finnhub) and net debt (gross
        debt − cash and financial investments) from the latest quarterly balance sheet; debt=gross
        uses gross debt. Book debt stands in for market value of debt. Net cash counts as D = 0.
Banks and insurers: WACC does not fit funding-is-the-business companies; D defaults to 0 (WACC = Ke).

Point in time (asof=YYYY-MM-DD; docs/dcf-point-in-time.md). Historical by default: every input is taken as of that day —
  rf/infl  US: Treasury daily par file of that year, the last date on or before asof (10y nominal, TIPS 10y).
           Brazil: a recent stored DI1 10-year settlement on or before asof, with dated Tesouro Direto
           LTN/NTN-F buy yields as the fallback. Before that nominal archive starts, use the annualized
           overnight Selic (SGS 1178). NTN-B buy yields provide the real rate and, where dates and
           maturities are comparable, implied inflation.
  beta     the same weekly 2-year OLS on closes up to asof (window ending at asof; no price after it), adjusted only
           for the proceeds and splits that had happened by asof (closes_asof), not the adjusted series served today.
  e        close on or before asof × shares outstanding from the filings available by asof (dcf's point-in-time base),
           the count put in the shares of that close (dcf.shares_asof).
  d, kd    balance sheet and fiscal year from the filings available by asof (CVM DT_RECEB / SEC filed date).
  tax      statutory rate as known on asof (US: 35% until the TCJA was enacted on 2017-12-22, 21% after; the same
           rule feeds the DCF's NOPAT tax fallback); erp, crp: conventions (undated).
  An input with no value on or before asof stays missing (coverage "incomplete", WACC not computed) unless the user
  types it (labelled "user"); a dated value after asof is refused. mode=hybrid is the explicit opt-in that fills the
  missing ones with today's value, each marked basis "current" + hybrid, and the result says mode "hybrid".
  Every input carries value, date, source and basis (historical | current | convention | user | missing).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import json
import time
from datetime import date, timedelta

from . import store
from .net import SourceError, now_iso

DEFAULT_ERP = 5.0
DEFAULT_SPREAD = 2.0
TAX = {"BR": 34.0, "US": 21.0}
US_TAX_PRE_TCJA = 35.0      # federal statutory rate (Omnibus Budget Reconciliation Act of 1993) until the TCJA
TCJA = "2017-12-22"         # TCJA enacted (21% from 2018): as of an earlier date the law in force and expected was 35%
US_TAX_1993 = "1993-08-10"
KD_RANGE = (1.0, 40.0)
TTL = 6 * 3600
STALE_DAYS = 10             # a market input dated more than this before asof is flagged stale (still historical)
MAX_AGE_DAYS = 31           # … and more than this: missing as of asof (unless typed or filled in hybrid mode)
BETA_MIN_WEEKS = 52         # a beta as of a date needs at least this many weekly returns
RAW_JUMP = (-0.45, 0.80)    # a daily move of an as-traded close outside this is a split / reverse split, not a return
MODES = ("historical", "hybrid")
CONVENTION = ("erp", "crp", "tax")
_FINANCIAL = ("banco", "bancos", "intermedia", "segurad", "previdência", "previdencia", "seguros")


# ------------------------------------------------------------------ pure math

def statutory_tax(market: str, day: str | None = None) -> tuple[float, str, str | None]:
    """(rate %, source, date the rule dates from) of the statutory income tax as known on `day` (default: today).
    US: 35% before the TCJA was enacted (2017-12-22), 21% from then on; Brazil: IRPJ 25% + CSLL 9%."""
    if market == "US":
        if day and day < TCJA:
            # (the text names no later date: an answer as of `day` carries nothing dated after it)
            return US_TAX_PRE_TCJA, f"federal 35% em vigor em {day} (antes do TCJA; sem impostos estaduais)", US_TAX_1993
        return TAX["US"], f"federal 21% (TCJA, sancionado em {TCJA}; sem impostos estaduais)", TCJA
    return TAX["BR"], "IRPJ 25% + CSLL 9%", None


def real_rate(nominal: float | None, infl: float | None) -> float | None:
    if nominal is None or infl is None:
        return None
    return ((1 + nominal / 100) / (1 + infl / 100) - 1) * 100


def compute(rf, beta, erp, crp, kd, tax, equity, debt, infl) -> dict:
    """All rates in % a.a.; equity/debt in currency units. Missing inputs give None outputs, never zeros."""
    ke = rf + beta * erp + (crp or 0) if None not in (rf, beta, erp) else None
    kd_at = kd * (1 - tax / 100) if None not in (kd, tax) else None
    d = max(debt, 0.0) if debt is not None else None
    if equity is not None and d is not None and equity + d > 0:
        we, wd = equity / (equity + d), d / (equity + d)
    else:
        we = wd = None
    if we is not None and ke is not None and (wd == 0 or kd_at is not None):
        wacc = we * ke + (wd * kd_at if wd else 0.0)
    else:
        wacc = None
    return {"ke": ke, "kd_after_tax": kd_at, "we": we, "wd": wd, "d_e": d / equity if d is not None and equity else None,
            "wacc": wacc, "ke_real": real_rate(ke, infl), "kd_after_tax_real": real_rate(kd_at, infl),
            "wacc_real": real_rate(wacc, infl), "beta_premium": beta * erp if None not in (beta, erp) else None}


def implied_kd(interest: float | None, debt_end: float | None, debt_start: float | None) -> float | None:
    """|financial expense| ÷ average gross debt, in %; None when either side is missing or debt is 0."""
    debts = [x for x in (debt_end, debt_start) if x is not None]
    if interest is None or not debts:
        return None
    avg = sum(debts) / len(debts)
    return abs(interest) / avg * 100 if avg > 0 else None


def _num(v) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"valor inválido: {v} / invalid value: {v}")


# ------------------------------------------------------------------ default inputs (network)

def _inp(value, source, when=None, note=None, **extra) -> dict:
    return {"value": value, "source": source, "date": when, "note": note, **extra}


def _rates_br(out: dict, errors: dict) -> None:
    from . import curves, futures
    try:
        c = curves.br_curve()
        vertices = [(r["du"], r["rate"] / 100) for r in c["di"]]
        if not vertices:
            raise LookupError("curva DI1 vazia / empty DI1 curve")
        du = min(2520, vertices[-1][0])
        rf = futures.interp_flat_forward(vertices, du)
        out["rf"] = _inp(rf * 100 if rf is not None else None,
                         f"B3 DI1 pré, {du / 252:.1f} anos ({du} DU, flat-forward)", c.get("date"),
                         None if du == 2520 else "curva DI1 não chega a 10 anos: usado o último vértice")
        ntnb = [t for t in c["titles"] if t["kind"] == "NTN-B" and t.get("rate") is not None]
        if ntnb:
            b = min(ntnb, key=lambda t: abs(t["years"] - du / 252))
            out["rf_real"] = _inp(b["rate"], f"Tesouro Direto NTN-B {b['maturity'][:4]} (taxa de compra, IPCA+)", c.get("td_date"))
            if rf is not None:
                out["infl"] = _inp(curves.breakeven(rf * 100, b["rate"]), "inflação implícita: DI1 10a vs NTN-B", c.get("date"))
    except Exception as e:
        errors["rf"] = str(e)


def _rates_us(out: dict, errors: dict) -> None:
    from . import curves
    try:
        c = curves.us_curve()
        ten = next((x for x in c["tenors"] if x["years"] == 10), None)
        if not ten or ten.get("now") is None:
            raise LookupError("sem taxa de 10 anos na curva do Treasury / no 10-year rate in the Treasury curve")
        out["rf"] = _inp(ten["now"], "US Treasury 10 anos (par yield)", c.get("date"))
        if ten.get("real") is not None:
            out["rf_real"] = _inp(ten["real"], "TIPS 10 anos (par real yield)", c.get("real_date") or c.get("date"))
            out["infl"] = _inp(ten.get("bei") if ten.get("bei") is not None else ten["now"] - ten["real"],
                               "breakeven 10 anos (Treasury − TIPS)", c.get("date"))
    except Exception as e:
        errors["rf"] = str(e)


def _beta(ticker: str, out: dict, errors: dict) -> None:
    from . import stats_api
    try:
        b = stats_api.h_beta({"period": "2Y", "freq": "W"}, ticker)
        if b.get("beta_raw") is None:
            raise LookupError("histórico insuficiente para o beta / insufficient history for beta")
        out["beta"] = _inp(b["beta_raw"], f"BETA vs {b['bench_label']}, semanal, 2 anos (MQO)", now_iso()[:10],
                           f"ajustado (Blume) {b['beta_adj']:.2f} · R² {b['r2']:.2f} · n={b['n']}" if b.get("beta_adj") is not None else None,
                           beta_adj=b.get("beta_adj"), r2=b.get("r2"), se=b.get("se_beta"), n=b.get("n"), bench=b["bench"])
    except Exception as e:
        errors["beta"] = str(e)


# ------------------------------------------------------------------ default inputs as of a past date (point in time)

def _hist(when, value, source, note=None, **extra) -> dict:
    return _inp(value, source, when, note, basis="historical", **extra)


def ust_on(rows_by_year: list[dict], years: float, asof: str) -> tuple[float | None, str | None]:
    """(value, date) of one tenor on the last Treasury date on or before asof, from ust.year()-shaped tables."""
    pts = {}
    for tbl in rows_by_year:
        i = next((j for j, (_, y) in enumerate(tbl.get("tenors") or []) if y == years), None)
        if i is None:
            continue
        for d, vals in (tbl.get("rows") or {}).items():
            if d <= asof and i < len(vals) and vals[i] is not None:
                pts[d] = vals[i]
    if not pts:
        return None, None
    d = max(pts)
    return pts[d], d


def _rates_us_asof(asof: str, out: dict, errors: dict) -> None:
    from . import curves
    y = int(asof[:4])
    try:
        nominal = [curves._ust("nominal", yy)[0] for yy in (y - 1, y)]
        rf, when = ust_on(nominal, 10, asof)
        if rf is None:
            raise LookupError(f"sem taxa de 10 anos do Treasury até {asof} / no 10-year Treasury rate up to {asof}")
        out["rf"] = _hist(when, rf, "US Treasury 10 anos (par yield), arquivo diário do ano")
    except Exception as e:
        errors["rf"] = str(e)
        return
    try:
        real = [curves._ust("real", yy)[0] for yy in (y - 1, y)]
        rr, rwhen = ust_on(real, 10, asof)
        if rr is not None:
            out["rf_real"] = _hist(rwhen, rr, "TIPS 10 anos (par real yield)")
            if rwhen == when:
                out["infl"] = _hist(when, rf - rr, "breakeven 10 anos (Treasury − TIPS)")
    except Exception:
        pass  # optional: only the real figures and DCF's default g use it


def _rates_br_asof(asof: str, out: dict, errors: dict) -> None:
    from . import curveanalytics as ca, curves
    from .sources import bcb, tesouro_transparente as td

    earliest = (date.fromisoformat(asof) - timedelta(days=MAX_AGE_DAYS)).isoformat()
    try:
        i10 = next(i for i, (du, _) in enumerate(ca.VERTICES) if du == 2520)
        hist = [h for h in ca.history(ca._stored_di_bars())
                if earliest <= h["date"] <= asof and h["rates"][i10] is not None]
        if hist:
            h = max(hist, key=lambda row: row["date"])
            out["rf"] = _hist(h["date"], h["rates"][i10], "B3 DI1 pré, vértice 10 anos (2520 DU), ajustes guardados")
    except Exception as e:
        errors["rf"] = str(e)

    if "rf" not in out and asof < td.FIRST_NOMINAL_QUOTE:
        try:
            selic = bcb.daily_asof("1178", asof)
            if selic:
                out["rf"] = _hist(*selic, "BCB SGS 1178 · Selic overnight anualizada / annualized",
                                  "Taxa de um dia útil / One-business-day rate", tenor_years=1 / 252)
                errors.pop("rf", None)
                return  # no comparable long real rate or breakeven at the overnight tenor
        except SourceError as e:
            errors["rf"] = str(e)

    try:
        data = td.titles()
    except SourceError as e:
        if "rf" not in out:
            errors["rf"] = str(e)
        return
    titles, source = data["titles"], data["meta"]["source"]

    def quoted(row):
        return _hist(row["date"], row["rate"], f'{source} · {row["kind"]} · {row["maturity"]} ({row["tenor"]:.2f} anos/years)',
                     "Taxa de compra (% a.a.) / Buy yield (% p.a.)",
                     maturity=row["maturity"], tenor_years=round(row["tenor"], 2),
                     stale=bool(data["meta"].get("stale")))

    nominal_tenor = 10.0
    if "rf" not in out:
        nominal = td.yields_asof(titles, asof, ("LTN", "NTN-F"))
        if not nominal:
            errors.setdefault("rf", f"sem DI1, LTN ou NTN-F observado nos 7 dias até {asof} / no DI1, LTN or NTN-F quote within 7 days of {asof}")
        else:
            out["rf"] = quoted(nominal[0])
            nominal_tenor = nominal[0]["tenor"]
            errors.pop("rf", None)

    real = td.yields_asof(titles, asof, ("NTN-B", "NTN-B-P"))
    if real:
        rf = out.get("rf")
        matched = min((r for r in real if rf and r["date"] == rf["date"]),
                      key=lambda r: abs(r["tenor"] - nominal_tenor), default=None)
        if matched and abs(matched["tenor"] - nominal_tenor) <= 2:
            out["rf_real"] = quoted(matched)
            out["infl"] = _hist(rf["date"], curves.breakeven(rf["value"], matched["rate"]),
                                f'Breakeven · {rf["source"]} / {out["rf_real"]["source"]}',
                                "Mesmo pregão; diferença de prazo de até 2 anos / Same session; maturities within 2 years")
        else:
            out["rf_real"] = quoted(real[0])


def beta_asof(sec: dict[str, float], bench: dict[str, float], asof: str, period: str = "2Y") -> dict:
    """BETA's weekly OLS on closes on or before asof, over the `period` window ending at asof."""
    from . import stats
    since = (date.fromisoformat(asof) - timedelta(days=stats.PERIODS[period])).isoformat()
    xy = stats.aligned_returns({d: c for d, c in sec.items() if d <= asof}, {d: c for d, c in bench.items() if d <= asof},
                               "W", since)
    if len(xy) < BETA_MIN_WEEKS:
        raise ValueError(f"só {len(xy)} retornos semanais até {asof} (mínimo {BETA_MIN_WEEKS}) / only {len(xy)} weekly returns up to {asof} (minimum {BETA_MIN_WEEKS})")
    return {**stats.regress(xy, stats.FREQS["W"]), "start": xy[0][0], "end": xy[-1][0]}


def back_adjusted(closes: dict[str, float], proceeds: list[tuple[str, float]], last_cum: bool) -> dict[str, float]:
    """Closes (one share unit throughout) back-adjusted for cash proceeds, factor (1 − D/P) each, never rounded.
    last_cum=True (Brazil): the date is the last day with rights, P its close, bars on or before it are scaled (as
    app.adjusted does); False (US): the date is the ex-date, P the close of the session before, bars before it are
    scaled. A proceed whose reference close is missing is skipped."""
    days = sorted(closes)
    factors = []
    for d, amount in sorted(proceeds):
        if last_cum:
            ref, upto = closes.get(d), d
        else:
            prev = [x for x in days if x < d]
            ref, upto = (closes[prev[-1]], prev[-1]) if prev else (None, None)
        if ref and amount:
            factors.append((upto, 1 - amount / ref))
    out = {}
    for d in days:
        f = 1.0
        for upto, k in factors:
            if d <= upto:
                f *= k
        out[d] = closes[d] * f
    return out


def closes_asof(ticker: str, asof: str) -> dict[str, float]:
    """{date: adjusted close} as it could be computed on asof: bars on or before asof, adjusted only for the proceeds
    and splits that had happened by then. The adjusted series a source serves today carries every later proceed
    (app.adjusted rounds it to 4 decimals, so a dividend paid after asof moved the as-of beta in the 6th digit) and
    every later split; here later events cancel out or are never read.
      Brazil: app.h_prices closes (one share unit) × (1 − D/P) of the proceeds with last cum date <= asof.
      US: raw closes put in the shares of asof (split_adj of each bar ÷ that of the last bar on or before asof), then
          the cash dividends gone ex by asof.
      An index (^BVSP) has no adjustment: its levels on or before asof."""
    from . import app, markets, stats_api
    from .sources import cotahist
    t = ticker.upper()
    r = None if t.startswith("^") else markets.route(t)
    if t.startswith("^") or (r is not None and r.market != "US"):
        return {d: c for d, c in stats_api.closes(t)[0].items() if d <= asof}
    p = markets.prices(r) if r else app.h_prices({}, t)
    bars = sorted((b for b in p.get("bars") or [] if b.get("close") and b["date"] <= asof), key=lambda b: b["date"])
    if not bars:
        return {}
    divs = [x for x in p.get("dividends") or [] if x.get("ex_date") and x.get("rate") and x["ex_date"] <= asof]
    if r:
        ref = bars[-1].get("split_adj") or 1.0          # splits after asof: common to every bar, they cancel
        unit = {b["date"]: ref / (b.get("split_adj") or 1.0) for b in bars}   # exactly 1.0 with no split in between
        closes = {b["date"]: b["close"] * unit[b["date"]] for b in bars}
        days = sorted(closes)

        def in_asof_shares(x):  # a dividend is per share of its ex-date
            on = next((d for d in days if d >= x["ex_date"]), None)
            return x["rate"] * (unit[on] if on else 1.0)
        return back_adjusted(closes, [(x["ex_date"], in_asof_shares(x)) for x in divs], last_cum=False)
    closes = {b["date"]: b["close"] for b in bars}
    raw = {b["date"] for b in bars if b.get("source") == cotahist.SOURCE} if p.get("cotahist_units") == "raw" else set()
    if not raw:
        return back_adjusted(closes, [(x["ex_date"], x["rate"]) for x in divs], last_cum=True)
    # COTAHIST bars left as traded (app.h_prices had no share events): a split inside the window is a −50% "return".
    # With the event list they go to the same shares as brapi's bars and proceeds (÷ the events on or after the bar);
    # without it the series is used as traded with the proceeds as declared, unless it shows a jump only a split
    # explains — then there is no beta as of the date.
    from . import dcf
    evs = dcf._share_events(t)[0]
    if evs is not None:
        closes = {d: (c / dcf.event_factor(evs, d) if d in raw else c) for d, c in closes.items()}
        return back_adjusted(closes, [(x["ex_date"], x["rate"]) for x in divs], last_cum=True)
    days = sorted(closes)
    jump = next((b for a, b in zip(days, days[1:]) if not RAW_JUMP[0] <= closes[b] / closes[a] - 1 <= RAW_JUMP[1]), None)
    if jump:
        raise LookupError(f"fechamentos como negociados (COTAHIST) com salto em {jump} e sem a lista de desdobramentos: "
                          f"série não ajustável na data / closes as traded (COTAHIST) with a jump at {jump} and no split list: series cannot be adjusted on that date")
    return back_adjusted(closes, [(x["ex_date"], x["rate_declared"] if x["ex_date"] in raw and x.get("rate_declared") else x["rate"])
                                  for x in divs], last_cum=True)


def _beta_asof(ticker: str, asof: str, out: dict, errors: dict) -> None:
    from . import stats_api
    try:
        bench = stats_api.default_bench(ticker)
        b = beta_asof(closes_asof(ticker, asof), closes_asof(bench, asof), asof)
        out["beta"] = _hist(b["end"], b["beta_raw"], f"BETA vs {stats_api.label(bench)}, semanal, 2 anos até {asof} (MQO)",
                            f"ajustado (Blume) {b['beta_adj']:.2f} · R² {b['r2']:.2f} · n={b['n']} · {b['start']} → {b['end']}",
                            beta_adj=b["beta_adj"], r2=b["r2"], se=b["se_beta"], n=b["n"], bench=bench, window=[b["start"], b["end"]])
    except Exception as e:
        errors["beta"] = str(e)


def _fin_br_asof(base: dict, asof: str, errors: dict, extra: dict) -> None:
    """Capital structure and cost of debt from dcf's point-in-time CVM base (filings received by asof)."""
    bal = base.get("balance") or {}
    loans, cash = bal.get("loans"), bal.get("cash")
    if loans is None:
        errors["d"] = f"sem balanço com empréstimos e financiamentos recebido pela CVM até {asof} / no balance sheet with loans and financing received by the CVM up to {asof}"
    else:
        extra["balance"] = {"date": bal.get("date"), "label": bal.get("label"), "gross_debt": loans, "cash": cash,
                            "net_debt": loans - (cash or 0), "available_at": bal.get("available_at"),
                            "source": f"CVM ITR/DFP recebidos até {asof} — BPP 2.01.04 + 2.02.01; BPA 1.01.01 + 1.01.02"}
    ann = base.get("annual") or []
    if not ann:
        errors["kd"] = f"sem DFP recebido pela CVM até {asof} / no DFP received by the CVM up to {asof}"
        return
    a, prev = ann[-1], (ann[-2] if len(ann) > 1 else {})
    fin = a.get("fin_exp")
    extra["kd_calc"] = {"period": a.get("label"), "date": a.get("end"), "interest": -fin if fin is not None else None,
                        "account": a.get("fin_exp_account"), "debt_end": a.get("loans"), "debt_start": prev.get("loans"),
                        "unit": "UNIDADE", "kd": implied_kd(fin, a.get("loans"), prev.get("loans")),
                        "source": f"CVM DFP recebido até {asof}", "available_at": a.get("available_at")}


def defaults_asof(ticker: str, asof: str, force: bool = False, ctx: dict | None = None) -> dict:
    """Default inputs as of a past date; nothing dated after asof. ctx may carry dcf's point-in-time 'base' and 'px'
    (the DCF passes its own, so the WACC and the valuation read the same filings and the same close)."""
    from . import dcf, markets
    t = ticker.upper()
    r = markets.route(t)
    if r is not None and r.market != "US":
        raise ValueError(f"{t}: WACC cobre ações brasileiras e americanas / {t}: WACC covers Brazilian and US stocks")
    market = "US" if r else "BR"
    out, errors, extra = {}, {}, {}
    (_rates_us_asof if r else _rates_br_asof)(asof, out, errors)
    _beta_asof(t, asof, out, errors)
    ctx = ctx or {}
    base = ctx.get("base")
    if base is None:
        base = dcf._cached_base(t, dcf.HIST_YEARS, asof, force)
    px = ctx.get("px", False)
    if px is False:  # WACC route on its own: the same price and share-count rules as the DCF
        try:
            px = dcf._price(t, asof)
        except Exception as e:
            px, errors["e"] = None, f"sem preço até {asof}: {e}"
        if px and (date.fromisoformat(asof) - date.fromisoformat(px["date"][:10])).days > MAX_AGE_DAYS:
            px, errors["e"] = None, f"último fechamento em {px['date']}, mais de {MAX_AGE_DAYS} dias antes de {asof}"
        base = dcf.shares_asof(base, px)   # Brazil: units and thousands; US: splits between the cover page and the close
    if (base.get("shares") or {}).get("scale_status") == "unverified":
        errors["e"] = (f"unidade da contagem de ações não verificável em {asof} (P/VP implausível ou sem patrimônio, e sem "
                       f"lucro por ação que a confirme; ou sem a lista de desdobramentos) — informe e= / unit of the share count cannot be verified at {asof} (implausible P/B or no equity, and no earnings per share to confirm it; or no split list) — provide e=")
        base = {**base, "shares": None}
    sh = base.get("shares") or {}
    if px and px.get("price") is not None and sh.get("shares"):
        out["e"] = _hist(px.get("date"), px["price"] * sh["shares"],
                         f"fechamento de {px.get('date')} ({px.get('source') or '—'}) × ações ({sh.get('source') or '—'})",
                         price=px["price"], shares=sh["shares"], shares_date=sh.get("dt_refer"))
    elif "e" not in errors:
        errors["e"] = f"sem {'preço' if not px else 'número de ações'} até {asof} — informe e= / no {'price' if not px else 'share count'} up to {asof} — provide e="
    if r:
        _fin_us(r, out, errors, extra, asof)
    else:
        _fin_br_asof(base, asof, errors, extra)
    return {"ticker": t, "market": market, "name": base.get("name"), "sector": base.get("sector"),
            "currency": base.get("currency") or ("USD" if r else "BRL"), "financial": bool(base.get("financial")),
            # financial or not as of the date (dcf.classify_asof: dated evidence only, never today's sector / SIC)
            "classification": base.get("classification"),
            "inputs": out, "errors": errors, **extra, "asof": asof, "computed_at": now_iso()}


def _col_value(stmt: dict, codes: list[str], col: str) -> float | None:
    for code in codes:
        row = next((r for r in stmt["rows"] if r["code"] == code), None)
        if row and row["values"].get(col) is not None:
            return row["values"][col]
    return None


def _sum(*xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def br_interest(dre: dict, col: str) -> tuple[float | None, str]:
    """Financial expenses of one DRE column: the 'despesas financeiras'/'juros' sub-account of 3.06.02 when the
    company splits FX variation out (Petrobras, Rumo), else 3.06.02 itself."""
    subs = [r for r in dre["rows"] if r["code"].startswith("3.06.02.") and r["code"].count(".") == 3]
    for r in subs:
        label = (r["label"] or "").lower()
        if ("despesas financeiras" in label or "juros" in label) and r["values"].get(col):
            return r["values"][col], f"{r['code']} {r['label']}"
    v = _col_value(dre, ["3.06.02"], col)
    return v, "3.06.02 Despesas Financeiras"


def _fin_br(ticker: str, out: dict, errors: dict, extra: dict) -> None:
    from . import app
    # Capital structure: latest balance sheet (quarterly view; the newest column may be a DFP year end).
    try:
        bpp = app.h_fin({"doc": "ITR", "stmt": "BPP", "depth": "3"}, ticker)
        bpa = app.h_fin({"doc": "ITR", "stmt": "BPA", "depth": "3"}, ticker)
        col = bpp["columns"][0]
        scale = 1000.0 if bpp.get("escala") == "MIL" else 1.0
        gross = _sum(_col_value(bpp, ["2.01.04"], col), _col_value(bpp, ["2.02.01"], col))
        acol = next((c for c in bpa["columns"] if c.split("|")[-1] == col.split("|")[-1]), None)
        cash = _sum(_col_value(bpa, ["1.01.01"], acol), _col_value(bpa, ["1.01.02"], acol)) if acol else None
        extra["balance"] = {"date": col.split("|")[-1], "label": col.split("|")[0], "gross_debt": gross * scale if gross is not None else None,
                            "cash": cash * scale if cash is not None else None,
                            "net_debt": (gross - cash) * scale if gross is not None and cash is not None else None,
                            "source": "CVM ITR/DFP — BPP 2.01.04 + 2.02.01; BPA 1.01.01 + 1.01.02", "available_at": bpp.get("available_at")}
    except Exception as e:
        errors["d"] = str(e)
    # Cost of debt: last fiscal year.
    try:
        dre = app.h_fin({"doc": "DFP", "stmt": "DRE", "depth": "4"}, ticker)
        bpp_y = app.h_fin({"doc": "DFP", "stmt": "BPP", "depth": "3"}, ticker)
        col = dre["columns"][0]
        interest, account = br_interest(dre, col)
        cols = [c for c in bpp_y["columns"]]
        debt_end = _sum(_col_value(bpp_y, ["2.01.04"], cols[0]), _col_value(bpp_y, ["2.02.01"], cols[0])) if cols else None
        debt_start = _sum(_col_value(bpp_y, ["2.01.04"], cols[1]), _col_value(bpp_y, ["2.02.01"], cols[1])) if len(cols) > 1 else None
        extra["kd_calc"] = {"period": col.split("|")[0], "date": col.split("|")[-1], "interest": interest, "account": account,
                            "debt_end": debt_end, "debt_start": debt_start, "unit": dre.get("escala"),
                            "kd": implied_kd(interest, debt_end, debt_start), "source": "CVM DFP",
                            "available_at": dre.get("available_at")}
    except Exception as e:
        errors["kd"] = str(e)


def _fact(gaap: dict, concepts: list[str], flow: bool, fresh_after: str | None) -> tuple[float | None, str | None, str | None]:
    """Latest 10-K value of the first concept with a value ending on/after fresh_after -> (value, end, concept)."""
    for c in concepts:
        pts = [x for x in ((gaap.get(c) or {}).get("units") or {}).get("USD", []) if x.get("form") == "10-K"
               and (not flow or (x.get("start") and (date.fromisoformat(x["end"]) - date.fromisoformat(x["start"])).days > 300))]
        if not pts:
            continue
        p = max(pts, key=lambda x: (x["end"], x.get("filed", "")))
        if fresh_after and p["end"] < fresh_after:
            continue
        return float(p["val"]), p["end"], c
    return None, None, None


def us_debt(gaap: dict) -> dict:
    """Debt, cash and interest from SEC XBRL companyfacts (latest 10-K; concepts older than the latest fiscal year are skipped)."""
    pts10k = [x for c in ("Assets", "Liabilities") for x in ((gaap.get(c) or {}).get("units") or {}).get("USD", [])
              if x.get("form") == "10-K"]
    ends = [x["end"] for x in pts10k]
    fy_end = max(ends) if ends else None
    filed = min((x["filed"] for x in pts10k if x["end"] == fy_end and x.get("filed")), default=None)
    fresh = fy_end
    lt, end, c1 = _fact(gaap, ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"], False, fresh)
    lt_cur, _, _ = _fact(gaap, ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"], False, fresh)
    if lt is None:
        lt, end, c1 = _fact(gaap, ["LongTermDebt"], False, fresh)
        lt_cur = None
    cp, _, _ = _fact(gaap, ["CommercialPaper", "ShortTermBorrowings"], False, fresh)
    gross = _sum(lt, lt_cur, cp) if lt is not None else None
    cash = _sum(_fact(gaap, ["CashAndCashEquivalentsAtCarryingValue"], False, fresh)[0],
                _fact(gaap, ["MarketableSecuritiesCurrent", "ShortTermInvestments"], False, fresh)[0])
    interest, i_end, ic = _fact(gaap, ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"], True, fresh)
    prev_lt = None
    if lt is not None and c1:
        pts = sorted({x["end"]: x["val"] for x in gaap[c1]["units"]["USD"] if x.get("form") == "10-K" and x["end"] < end}.items())
        prev_lt = float(pts[-1][1]) if pts else None
    return {"date": fy_end, "gross_debt": gross, "cash": cash, "net_debt": gross - cash if gross is not None and cash is not None else None,
            "interest": interest, "interest_concept": ic,
            "kd": implied_kd(interest, lt + (lt_cur or 0) if lt is not None else None, prev_lt + (lt_cur or 0) if prev_lt is not None else None),
            "source": "SEC XBRL companyfacts (10-K)", "available_at": filed}


def filed_by(gaap: dict, asof: str) -> dict:
    """companyfacts restricted to the facts filed on or before asof (public by the end of that day); a fact without
    a filing date is left out."""
    return {c: {**v, "units": {u: [f for f in pts if f.get("filed") and f["filed"][:10] <= asof] for u, pts in (v.get("units") or {}).items()}}
            for c, v in gaap.items()}


def _fin_us(r, out: dict, errors: dict, extra: dict, asof: str | None = None) -> None:
    from .sources import edgar
    try:
        row = edgar.lookup(r.symbol)
        if not row:
            raise LookupError("ticker fora da lista da SEC / ticker not in the SEC list")
        facts, _ = edgar.companyfacts(int(row["cik"]))
        gaap = (facts.get("facts") or {}).get("us-gaap") or {}
        d = us_debt(filed_by(gaap, asof) if asof else gaap)
        src = d["source"] + (f", arquivados até {asof}" if asof else "")
        extra["balance"] = {**{k: d[k] for k in ("date", "gross_debt", "cash", "net_debt", "available_at")}, "source": src}
        extra["kd_calc"] = {"period": d["date"], "date": d["date"], "interest": d["interest"], "account": d["interest_concept"],
                            "kd": d["kd"], "unit": "USD", "source": src, "available_at": d["available_at"]}
        if d["gross_debt"] is None:
            errors["d"] = "dívida não encontrada no XBRL do último 10-K — informe d= / debt not found in the XBRL of the latest 10-K — provide d="
    except Exception as e:
        errors["d"] = str(e)


def defaults(ticker: str) -> dict:
    """Default inputs (with sources) for a ticker; network-heavy, cached 6 h (5 min when something failed)."""
    from . import app, markets
    t = ticker.upper()
    r = markets.route(t)
    if r is not None and r.market != "US":
        raise ValueError(f"{t}: WACC cobre ações brasileiras e americanas / {t}: WACC covers Brazilian and US stocks")
    market = "US" if r else "BR"
    out, errors, extra = {}, {}, {}
    (_rates_us if r else _rates_br)(out, errors)
    _beta(t, out, errors)
    name = sector = currency = None
    try:
        view = app.h_security({}, t)
        q = view.get("quote") or {}
        mcap = view.get("market_cap") or q.get("market_cap")
        sec = view.get("security") or {}
        co = view.get("company") or {}
        name, sector, currency = sec.get("name") or co.get("name"), co.get("sector") or co.get("industry"), sec.get("currency")
        if mcap:
            out["e"] = _inp(float(mcap), "valor de mercado (brapi)" if market == "BR" else "valor de mercado (Finnhub)",
                            (q.get("time") or "")[:10] or None, price=q.get("price"))
        else:
            errors["e"] = "valor de mercado indisponível — informe e= / market value unavailable — provide e="
    except Exception as e:
        errors["e"] = str(e)
    (_fin_us if r else _fin_br)(r if r else t, out, errors, extra)
    financial = any(k in (sector or "").lower() for k in _FINANCIAL)
    return {"ticker": t, "market": market, "name": name, "sector": sector, "currency": currency or ("USD" if r else "BRL"),
            "financial": financial, "inputs": out, "errors": errors, **extra, "computed_at": now_iso()}


def _cached_defaults(ticker: str, force: bool, asof: str | None = None, ctx: dict | None = None) -> dict:
    """Current defaults under wacc:defaults:{T}; a past date under its own key wacc:defaults:{T}:asof:{date}."""
    key = f"wacc:defaults:{ticker.upper()}" + (f":asof:{asof}" if asof else "")
    hit = store.kv_get(key)
    if hit and not force:
        c = json.loads(hit)
        if time.time() - c["epoch"] < (TTL if not c["data"]["errors"] else 300):
            return c["data"]
    data = defaults_asof(ticker, asof, force, ctx) if asof else defaults(ticker)
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}, ensure_ascii=False, default=str))
    return data


def check_asof(asof) -> str | None:
    """'YYYY-MM-DD' or None; a date after today is refused (no data can be dated after it yet)."""
    if asof in (None, ""):
        return None
    try:
        d = date.fromisoformat(str(asof)[:10])
    except ValueError:
        raise ValueError(f"asof inválido: {asof} (use AAAA-MM-DD) / invalid asof: {asof} (use YYYY-MM-DD)")
    if d > date.today():
        raise ValueError(f"asof {d.isoformat()} está no futuro / asof {d.isoformat()} is in the future")
    return d.isoformat()


def check_mode(mode) -> str:
    m = (mode or "historical").lower()
    if m not in MODES:
        raise ValueError("mode deve ser historical ou hybrid / mode must be historical or hybrid")
    return m


def _after(when, asof: str) -> bool:
    return bool(when) and str(when)[:10] > asof


def _with_hybrid(base: dict, asof: str, mode: str, force: bool) -> tuple[dict, list[str], list[str], list[str]]:
    """Historical defaults with any input dated after asof refused and any market input (rf, E) older than
    MAX_AGE_DAYS dropped, then (mode=hybrid only) the missing ones filled from today's defaults, each marked basis
    'current' + hybrid. Returns (base copy, future refused, hybrid keys, too old)."""
    b = {**base, "inputs": dict(base.get("inputs") or {}), "errors": dict(base.get("errors") or {})}
    future = []
    for k, x in list(b["inputs"].items()):
        if _after(x.get("date"), asof):
            future.append(k)
            b["inputs"].pop(k)
            b["errors"][k] = f"{k}: dado de {x.get('date')} posterior a {asof} — recusado"
    too_old = []
    for k in ("rf", "e"):
        x = b["inputs"].get(k) or {}
        if x.get("value") is not None and x.get("date") and \
                (date.fromisoformat(asof) - date.fromisoformat(str(x["date"])[:10])).days > MAX_AGE_DAYS:
            too_old.append(k)
            b["inputs"].pop(k)
            b["errors"][k] = f"{k}: último dado em {x['date']}, mais de {MAX_AGE_DAYS} dias antes de {asof} — sem valor na data"
    for k in ("balance", "kd_calc"):
        x = b.get(k) or {}
        if x and (_after(x.get("date"), asof) or _after(x.get("available_at"), asof)):
            future.append(k)
            b[k] = None
    hybrid = []
    if mode != "hybrid":
        return b, future, hybrid, too_old
    cur = None

    def current() -> dict:
        nonlocal cur
        if cur is None:
            try:
                cur = _cached_defaults(base["ticker"], force)
            except Exception as e:
                cur = {"inputs": {}, "errors": {"current": str(e)}}
        return cur

    for k in ("rf", "beta", "e", "infl", "rf_real"):
        if (b["inputs"].get(k) or {}).get("value") is None and (current()["inputs"].get(k) or {}).get("value") is not None:
            b["inputs"][k] = {**current()["inputs"][k], "basis": "current", "hybrid": True}
            b["errors"].pop(k, None)
            hybrid.append(k)
    bal = b.get("balance") or {}
    if bal.get("net_debt") is None and bal.get("gross_debt") is None and (current().get("balance") or {}).get("gross_debt") is not None:
        b["balance"] = {**current()["balance"], "hybrid": True}
        b["errors"].pop("d", None)
        hybrid.append("d")
    if (b.get("kd_calc") or {}).get("kd") is None and (current().get("kd_calc") or {}).get("kd") is not None:
        b["kd_calc"] = {**current()["kd_calc"], "hybrid": True}
        b["errors"].pop("kd", None)
        hybrid.append("kd")
    return b, future, hybrid, too_old


def coverage(inputs: dict, required, asof: str | None, future=(), too_old=()) -> dict:
    """complete when every required input has a value (historical, convention or a user assumption — or, in hybrid
    mode, a current fallback); incomplete lists what is missing. Stale = market input > STALE_DAYS before asof."""
    missing = [k for k in required if (inputs.get(k) or {}).get("value") is None]
    stale = []
    if asof:
        for k in ("rf", "beta", "e"):
            x = inputs.get(k) or {}
            if x.get("basis") == "historical" and x.get("date") and \
                    (date.fromisoformat(asof) - date.fromisoformat(str(x["date"])[:10])).days > STALE_DAYS:
                stale.append(k)
    return {"status": "incomplete" if missing else "complete", "missing": missing,
            "user": [k for k, x in inputs.items() if x.get("basis") == "user"],
            "hybrid": [k for k, x in inputs.items() if x.get("hybrid")],
            "future_refused": list(future), "stale": stale, "too_old": list(too_old),
            "optional_missing": [k for k in ("infl",) if (inputs.get(k) or {}).get("value") is None]}


# ------------------------------------------------------------------ assemble

PARAMS = ("rf", "beta", "erp", "crp", "kd", "tax", "infl", "e", "d")


def wacc(ticker: str, q: dict | None = None, base: dict | None = None, asof: str | None = None, mode: str | None = None,
         ctx: dict | None = None) -> dict:
    """Inputs = defaults overridden by query params; returns every input (value, default, source, date, basis), the
    result and its coverage. asof/mode come as arguments (DCF) or query params (WACC route)."""
    q = q or {}
    asof = check_asof(asof if asof is not None else q.get("asof"))
    mode = check_mode(mode if mode is not None else q.get("mode"))
    force = q.get("refresh") == "1"
    base = base if base is not None else _cached_defaults(ticker, force, asof, ctx)
    future, too_old = [], []
    if asof:
        base, future, _, too_old = _with_hybrid(base, asof, mode, force)  # filled inputs carry hybrid=True themselves
    market = base["market"]
    basis = (q.get("debt") or "net").lower()
    if basis not in ("net", "gross"):
        raise ValueError("debt deve ser net ou gross / debt must be net or gross")
    di = base["inputs"]
    bal = base.get("balance") or {}
    kc = base.get("kd_calc") or {}
    notes = []
    rf_d = (di.get("rf") or {}).get("value")
    own = "historical" if asof else "current"  # basis of a dated default that carries none
    unavailable = f"indisponível até {asof}" if asof else "indisponível"
    # Defaults that depend on other defaults.
    kd_d, kd_src, kd_note = kc.get("kd"), f"{kc.get('account') or 'despesa financeira'} ÷ dívida bruta média ({kc.get('period') or '—'})", None
    kd_basis, kd_date, kd_hyb = ("current" if kc.get("hybrid") else own), kc.get("date"), bool(kc.get("hybrid"))
    if kd_d is None or not (KD_RANGE[0] <= kd_d <= KD_RANGE[1]):
        kd_note = (f"implícito {kd_d:.1f}% fora da faixa plausível" if kd_d is not None else "sem dados para o implícito") + \
                  f"; padrão = rf + {DEFAULT_SPREAD:.1f} p.p."
        kd_d, kd_src = (rf_d + DEFAULT_SPREAD if rf_d is not None else None), f"rf + {DEFAULT_SPREAD:.1f} p.p. (convencional)"
        kd_basis, kd_date = (di.get("rf") or {}).get("basis") or own, (di.get("rf") or {}).get("date")
        kd_hyb = bool((di.get("rf") or {}).get("hybrid"))
    debt_key = "net_debt" if basis == "net" else "gross_debt"
    d_d = bal.get(debt_key)
    d_src = ("dívida líquida" if basis == "net" else "dívida bruta") + f" — {bal.get('source') or '—'}"
    d_basis = "current" if bal.get("hybrid") else own
    if base.get("financial"):
        d_d, d_src, d_basis = 0.0, "banco/seguradora: D = 0 (WACC = Ke)", "convention"
        notes.append("Instituições financeiras: dívida é matéria-prima, não estrutura de capital — use Ke (D = 0 por padrão).")
    tax = _inp(*statutory_tax(market, asof))
    defaults_ = {
        "rf": di.get("rf") or _inp(None, unavailable),
        "beta": di.get("beta") or _inp(None, unavailable),
        "erp": _inp(DEFAULT_ERP, "convencional (não é estimativa de mercado) — edite"),
        "crp": _inp(0.0, "0: rf local já embute o risco-país" if market == "BR" else "0 (EUA)"),
        "kd": _inp(kd_d, kd_src, kd_date, kd_note, basis=kd_basis, available_at=kc.get("available_at"), hybrid=kd_hyb),
        "tax": tax,
        "infl": di.get("infl") or _inp(None, unavailable),
        "e": di.get("e") or _inp(None, unavailable),
        "d": _inp(d_d, d_src, bal.get("date"), basis=d_basis, available_at=bal.get("available_at"),
                  hybrid=bool(bal.get("hybrid")) and d_basis == "current"),
    }
    inputs, missing = {}, []
    for k in PARAMS:
        d = defaults_[k]
        v = _num(q.get(k))
        dflt = ("missing" if d["value"] is None else d.get("basis") or ("convention" if k in CONVENTION else own))
        inputs[k] = {**d, "default": d["value"], "value": v if v is not None else d["value"], "edited": v is not None,
                     "default_basis": dflt, "basis": "user" if v is not None else dflt,
                     "hybrid": bool(d.get("hybrid")) and v is None}
        if inputs[k]["value"] is None and k != "infl":
            missing.append(k)
    v = {k: inputs[k]["value"] for k in PARAMS}
    required = [k for k in PARAMS if k != "infl" and not (k == "kd" and v["d"] is not None and v["d"] <= 0)]
    cov = coverage(inputs, required, asof, future, too_old)
    used_hybrid = bool(cov["hybrid"])
    if asof and (base.get("classification") or {}).get("basis") == "missing":
        notes.append(f"Em {asof} não há evidência datada de que a empresa fosse (ou não) banco/seguradora "
                     f"({base['classification'].get('source')}): a classificação de hoje não é usada e D não foi zerado — "
                     "para banco/seguradora use Ke.")
    if asof and cov["missing"]:
        notes.append(f"Sem dado em ou antes de {asof} para: {', '.join(cov['missing'])} — informe como premissa "
                     "(fica marcada como sua) ou use mode=hybrid (dados atuais, marcados). WACC não calculado com lacuna.")
    if used_hybrid:
        notes.append(f"HÍBRIDO: {', '.join(cov['hybrid'])} com dados atuais (não de {asof}); cada um mostra a própria data.")
    if v["d"] is not None and v["d"] < 0:
        notes.append("Caixa líquido (dívida líquida negativa): D = 0 na estrutura de capital.")
    res = compute(v["rf"], v["beta"], v["erp"], v["crp"], v["kd"], v["tax"], v["e"], v["d"], v["infl"])
    if market == "BR" and (v["crp"] or 0) > 0 and not inputs["rf"]["edited"]:
        notes.append("CRP somado a um rf local (DI1) conta o risco-país duas vezes; use CRP só com rf em dólar.")
    notes.append("Taxas nominais em moeda local; reais = (1 + nominal) ÷ (1 + inflação implícita) − 1.")
    notes.append("Dívida a valor contábil no lugar do valor de mercado; Kd implícito inclui despesas financeiras além de juros.")
    return {"ticker": base["ticker"], "market": market, "name": base.get("name"), "sector": base.get("sector"),
            "currency": base.get("currency"), "financial": base.get("financial"), "debt_basis": basis,
            "inputs": inputs, "extra": {"rf_real": di.get("rf_real"), "balance": bal or None, "kd_calc": kc or None},
            "result": res, "missing": missing, "errors": base.get("errors") or {}, "notes": notes,
            "computed_at": base.get("computed_at"), "as_of": asof or date.today().isoformat(), "asof": asof,
            "mode": ("hybrid" if used_hybrid else "historical") if asof else "current", "mode_requested": mode if asof else None,
            "coverage": cov}


def h_wacc(q, ticker):
    return wacc(ticker, q)


ROUTES_GET = [
    (r"^/api/wacc/([A-Za-z0-9.\-]+)$", h_wacc),
]
