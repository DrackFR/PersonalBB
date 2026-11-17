"""DCF: equity valuation — FCFF discounted at the WACC for companies; residual income (excess return on equity)
plus a Gordon dividend discount model for banks and insurers.

History (never fetched from providers here; everything goes through the data layer FIN uses)
  Brazil  CVM DFP fiscal years (latest version of each, consolidated, "ÚLTIMO") parsed into store.fundamental_fact
          by sources/cvm.py; LTM = ITR year-to-date + last fiscal year − the same year-to-date a year earlier (both
          YTD columns come from the same ITR, so restatements match). Every value is converted to R$ with its
          ESCALA_MOEDA (MIL → ×1000) and every period keeps its CVM receipt date (DT_RECEB) as availability;
          asof=YYYY-MM-DD drops filings received later (point-in-time).
  US      SEC XBRL companyfacts via sources/edgar.py (10-K fiscal years; LTM from 10-Q year-to-date the same way);
          availability = first filing date of the period.
  Fields  revenue · EBIT · D&A (cash-flow add-backs) · effective tax rate (income tax ÷ pre-tax income) · capex
          (purchases of PP&E/intangibles in investing cash flow) · operating NWC = (current assets − cash −
          short-term investments) − (current liabilities − short-term debt − current lease liabilities) · net debt =
          loans/debentures (2.01.04 + 2.02.01) + IFRS 16 lease liabilities booked elsewhere − cash − short-term
          investments · minorities (book) · long-term financial investments (cash-like, non-operating) · shares
          outstanding (CVM capital composition net of treasury shares; SEC dei cover-page count).
Model (FCFF)
  FCFF = EBIT·(1−t) + D&A − capex − ΔNWC over 5–10 explicit years. Drivers per year, as a fade (from → to) or
  constant: revenue growth, EBIT margin, D&A, capex and NWC as % of revenue, tax rate. Defaults are the medians of
  the last 5 fiscal years (growth fades from its median to the terminal g). Terminal value: Gordon
  FCFF_{N+1}/(WACC − g) or exit EV/EBITDA × EBITDA_N. Mid-year convention (default on): each year's flow is
  discounted from the middle of the part of the year still ahead; the Gordon value then also gains (1+WACC)^0.5
  (its flows are mid-year too), the exit-multiple value is a point-in-time price at the end of year N.
  The first forecast year is a stub: only the fraction still ahead of the valuation date (today or asof) counts.
  EV → equity = EV − net debt − minorities + non-operating cash-like assets → ÷ shares → upside vs price.
  WACC default from wacc.py (every input overridable: w_rf, w_beta, w_erp, w_crp, w_kd, w_tax, w_e, w_d, or wacc=).
Point in time (asof=YYYY-MM-DD, docs/dcf-point-in-time.md): fully historical by default — filings available by asof,
  the close on or before it, shares from filings received by then, and the WACC as of asof (wacc.defaults_asof: rf,
  beta, E, D, Kd, tax of that date). A required input with no value on or before asof is never replaced by today's:
  the result says coverage "incomplete" (and no value is computed while the discount rate lacks a component) unless
  the user types it (basis "user"). mode=hybrid is the explicit opt-in to fall back to current values, each marked,
  the result flagged "hybrid". Output "pit": asof, mode, coverage, missing, and value/date/source/basis per input;
  saved cases keep the same record in summary_json (case_record) so a reopened case can be recomputed as of its date.
Model (banks / insurers, detected from the CVM sector or the bank statement layout; SIC 6000–6499 in the US. As of a
  date today's sector / SIC is not read: a dated FCA sector, else the as-of statements' own form, else the user's
  model= — or no number; classify_asof)
  Debt is raw material, not capital structure, and capex/working capital cannot be split from operations, so FCFF
  and WACC do not apply. Residual income: value = BV0 + Σ (ROE_t − Ke)·BV_{t−1}/(1+Ke)^t + RI_{N+1}/(Ke − g)
  discounted from N, BV_t = BV_{t−1} + NI_t·(1 − payout_t). Gordon DDM: D1/(Ke − g), D1 = BV0·ROE_1·payout_1.
  Both are consistent when g = ROE·(1 − payout) (sustainable growth), and the output says when they are not.
Scenarios, sensitivity (WACC × g, WACC × exit multiple; Ke × g, Ke × ROE), reverse DCF (flat growth or margin —
ROE for banks — that makes the value equal today's price, by bisection) and saved cases (dcf_case table: every save
is a new version; a stale base_version is refused, nothing is ever overwritten).

All rates and ratios in the API are in % (8.0 = 8%), multiples in x, money in currency units.
Routes are exposed via ROUTES_GET / ROUTES_POST for app.py to mount.
"""

import json
import math
import sqlite3
import statistics
import time
import unicodedata
import zipfile
from datetime import date

from . import native, store
from .net import now_iso

TTL = 6 * 3600          # history + shares (filings change at most daily)
PX_TTL = 600            # price
HIST_YEARS = 8          # fiscal years of history (DFP 2018+ for a 2026 run)
MED_YEARS = 5           # medians for the default drivers
DEFAULT_YEARS = 5
YEARS_RANGE = (5, 10)
TV_WARN = 0.75
FALLBACK_G = {"BR": 4.0, "US": 2.5}
FALLBACK_EXIT = 8.0
GROWTH_CLAMP = (-10.0, 25.0)
DRIVERS = ("growth", "margin", "da", "capex", "nwc", "tax")
FIN_DRIVERS = ("roe", "payout")
SHIFT_KEYS = {"fcff": DRIVERS + ("g", "wacc", "exit"), "rim": FIN_DRIVERS + ("g", "ke")}
DEFAULT_SHIFTS = {"fcff": {"bear": {"growth": -3.0, "margin": -2.0}, "bull": {"growth": 3.0, "margin": 2.0}},
                  "rim": {"bear": {"roe": -2.0}, "bull": {"roe": 2.0}}}
WACC_KEYS = ("rf", "beta", "erp", "crp", "kd", "tax", "e", "d")
SCALARS = ("g", "exit", "wacc", "ke", "net_debt", "minorities", "nonop", "shares", "price", "equity")
PCT = ("growth", "margin", "da_pct", "capex_pct", "nwc_pct", "tax_rate", "roe", "payout")
_FIN_SECTORS = ("banco", "intermediacao financeira", "segurad", "previdencia", "arrendamento mercantil",
                "credito imobiliario", "securitizacao")

# CVM cash-flow / balance labels (accent-free, lower case). The first matching account wins and its sub-accounts are
# skipped, so a parent that already sums "Depreciação" and "Amortização" is not counted twice.
DA_INC = ("deprec", "amortiz", "exaust", "deplec")
DA_EXC = ("emprest", "financiament", "debent", "juros", "transac", "captac", "titulos", "premio", "agio")
CAPEX_INC = ("imobilizad", "intangiv", "ativo fixo", "ativos fixos", "capex", "oleo e gas", "exploracao",
             "propriedade para investimento", "propriedades para investimento")
CAPEX_EXC = ("venda", "alienac", "baixa", "recebimento", "resgate", "dividend", "juros", "aplicac", "titulo",
             "caixa adquirido", "combinacao", "controlad", "coligad", "participac", "subvenc", "indeniza", "seguro")
DIV_INC = ("dividend", "juros sobre capital", "juros sobre o capital", "jcp")
DIV_EXC = ("nao controlador", "minoritari", "recebid")
BUYBACK_INC = ("recompra", "acoes em tesouraria", "acoes proprias")
BUYBACK_EXC = ("alienac", "venda", "liquidac", "recebiment", "nao controlador")
NONOP_INC = ("aplicacoes financeiras", "aplicacao financeira", "titulos e valores mobiliarios")
FLOW_FIELDS = ("revenue", "ebit", "ebt", "tax_exp", "ni", "ni_total", "da", "capex", "dividends", "buybacks", "fin_exp")
PIT_MODES = ("historical", "hybrid")
RAW_PRICE_MAX = 500.0   # R$: a brapi close × known share events above this hides an event brapi does not list (pitshares)
MAX_AGE_DAYS = 31       # as of a date, a price older than this is no price (wacc.MAX_AGE_DAYS for rf and E)
PB_RANGE = (0.05, 50.0)  # plausible price-to-book: outside it a CVM share count is checked for thousands (×1000)
PB_SCALED = (0.2, 20.0)  # … and ×1000 is accepted only when it lands well inside (a real P/B of 0.03 must not pass)
EPS_TOL = 3.0           # filed count vs net income ÷ EPS of the same filing: within ×/÷ this (average vs period-end count)
EPS_MIN = 0.005         # R$ per share: a smaller EPS is mostly rounding
FY_GAP_DAYS = (300, 430)  # two fiscal years are consecutive when their ends are this far apart
HOLDING_SHARE = 0.5     # commercial DRE whose EBIT is at least this much equity-method income: the layout does not settle the model
# US-GAAP accounts only a bank / insurer reports, and accounts only an industrial or commercial company does (as-of evidence)
US_FIN_TAGS = ("Deposits", "InterestExpenseDeposits", "NoninterestExpense", "ProvisionForLoanAndLeaseLosses",
               "PremiumsEarnedNet", "PolicyholderBenefitsAndClaimsIncurredNet")
US_IND_TAGS = ("InventoryNet", "CostOfGoodsAndServicesSold", "CostOfRevenue", "CostOfGoodsSold")


# ------------------------------------------------------------------ small helpers

def _num(v) -> float | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    try:
        x = float(str(v).strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"valor inválido: {v} / invalid value: {v}")
    return x if math.isfinite(x) else None


def _flag(v, default: bool) -> bool:
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "no", "nao", "não", "off")


def _norm(s: str | None) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def _code_key(c: str):
    return [int(x) if x.isdigit() else x for x in c.split(".")]


def _sum(*xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def median(xs) -> float | None:
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return statistics.median(xs) if xs else None


def _clamp(x, lo, hi):
    return None if x is None else max(lo, min(hi, x))


def _add_years(d: date, k: int) -> date:
    try:
        return d.replace(year=d.year + k)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + k, day=28)


def msg(pt: str, en: str) -> list[str]:
    """A note in both languages (the UI picks one with t())."""
    return [pt, en]


# ------------------------------------------------------------------ pure math

def fade(a: float, b: float, n: int) -> list[float]:
    """Linear path from a (year 1) to b (year n)."""
    if n <= 1:
        return [float(a)]
    return [a + (b - a) * i / (n - 1) for i in range(n)]


def resolve_path(spec, n: int, default: list | None) -> tuple[list | None, bool]:
    """A driver for n years from the user's spec (in %):
       None → default · 8 → constant · "10:4" or {"from":10,"to":4} → fade · "8;7;6" or [8,7,null] or
       {"years":[…]} → per year (null keeps the default/fade value) · {"from","to","years"} → fade, then years."""
    if spec is None or spec == "" or spec == {} or spec == []:
        return (list(default) if default else None), False
    if isinstance(spec, bool):
        raise ValueError("premissa inválida / invalid assumption")
    if isinstance(spec, (int, float)):
        return [float(spec)] * n, True
    if isinstance(spec, str):
        s = spec.strip()
        if ":" in s:
            a, b = s.split(":", 1)
            spec = {"from": a, "to": b}
        elif ";" in s:
            spec = {"years": s.split(";")}
        else:
            x = _num(s)
            return ([x] * n if x is not None else (list(default) if default else None)), x is not None
    if isinstance(spec, list):
        spec = {"years": spec}
    if not isinstance(spec, dict):
        raise ValueError("premissa inválida / invalid assumption")
    vals = list(default) if default else [None] * n
    a, b = _num(spec.get("from")), _num(spec.get("to"))
    if a is not None or b is not None:
        a = a if a is not None else (default[0] if default else b)
        b = b if b is not None else (default[-1] if default else a)
        vals = fade(a, b, n)
    for i, x in enumerate(list(spec.get("years") or [])[:n]):
        x = _num(x)
        if x is not None:
            vals[i] = x
    return (vals if all(v is not None for v in vals) else None), True


def project(revenue0: float, nwc0: float | None, drv: dict[str, list[float]], n: int) -> list[dict]:
    """FCFF projection; drv values are fractions. NWC of year 0 is the actual one when known (else the year-1 %)."""
    rows = []
    rev_prev = revenue0
    nwc_prev = nwc0 if nwc0 is not None else revenue0 * drv["nwc"][0]
    for i in range(n):
        g, m, da, cx, nw, t = (drv[k][i] for k in DRIVERS)
        rev = rev_prev * (1 + g)
        ebit, d, capex, nwc = rev * m, rev * da, rev * cx, rev * nw
        dnwc = nwc - nwc_prev
        nopat = ebit * (1 - t)
        rows.append({"revenue": rev, "growth": g, "ebit": ebit, "margin": m, "da": d, "da_pct": da, "ebitda": ebit + d,
                     "tax_rate": t, "taxes": ebit * t, "nopat": nopat, "capex": capex, "capex_pct": cx, "nwc": nwc,
                     "nwc_pct": nw, "dnwc": dnwc, "fcff": nopat + d - capex - dnwc})
        rev_prev, nwc_prev = rev, nwc
    return rows


def whole_years(n: int, frac1: float = 1.0) -> list[tuple[float, float, float]]:
    """(fraction still ahead, years to the end of the period, period length) for whole years; year 1 may be a stub."""
    return [(frac1 if i == 0 else 1.0, frac1 + i, 1.0) for i in range(n)]


def date_timing(base_end: date, n: int, valdate: date) -> tuple[list[tuple[float, float, float]], list[date]]:
    """Timing of n yearly periods after base_end seen from valdate: each period counts as exactly one year, of which
    the fraction still ahead of valdate counts (periods already over count 0); t_end accumulates those fractions."""
    out, ends, start, t = [], [], base_end, 0.0
    for i in range(1, n + 1):
        end = _add_years(base_end, i)
        frac = min(1.0, max(0.0, (end - valdate).days / max(1, (end - start).days)))
        t += frac
        out.append((frac, t, 1.0))
        ends.append(end)
        start = end
    return out, ends


def discount(rows: list[dict], wacc: float, timing, mid: bool) -> float:
    """Adds frac, t, df and pv to each row; returns Σ PV. Mid-year: the middle of the part of the period ahead."""
    total = 0.0
    for r, (frac, t_end, length) in zip(rows, timing):
        t = t_end - frac * length / 2 if mid else t_end
        df = (1 + wacc) ** -t
        r.update(frac=frac, t=t, df=df, pv=r["fcff"] * frac * df)
        total += r["pv"]
    return total


def gordon(cf_next: float, rate: float, g: float) -> float | None:
    """Value one period before cf_next of a perpetuity growing at g (None when rate <= g)."""
    return cf_next / (rate - g) if rate > g else None


def fcff_value(rows: list[dict], wacc: float, g: float, exit_mult: float | None, timing, mid: bool,
               method: str = "gordon") -> dict:
    """EV from projected rows (fractions). Gordon TV gains (1+WACC)^0.5 under mid-year flows; exit TV does not."""
    sum_pv = discount(rows, wacc, timing, mid)
    last, t_n = rows[-1], timing[-1][1]
    half = (1 + wacc) ** 0.5 if mid else 1.0
    tv_g = gordon(last["fcff"] * (1 + g), wacc, g)
    tv_g = tv_g * half if tv_g is not None else None
    tv_x = last["ebitda"] * exit_mult if exit_mult is not None else None
    tv = tv_g if method == "gordon" else tv_x
    pv_tv = tv * (1 + wacc) ** -t_n if tv is not None else None
    ev = sum_pv + pv_tv if pv_tv is not None else None
    f = last["fcff"] * half
    return {"sum_pv": sum_pv, "tv": tv, "pv_tv": pv_tv, "ev": ev, "tv_pct": _div(pv_tv, ev) if ev and ev > 0 else None,
            "tv_gordon": tv_g, "tv_exit": tv_x,
            "gordon_implied_exit": _div(tv_g, last["ebitda"]) if tv_g is not None and last["ebitda"] > 0 else None,
            "exit_implied_g": (tv_x * wacc - f) / (tv_x + f) if tv_x is not None and tv_x + f != 0 else None}


def bridge(ev, net_debt, minorities, nonop, shares, price) -> dict:
    equity = ev - net_debt - (minorities or 0) + (nonop or 0) if ev is not None and net_debt is not None else None
    ps = equity / shares if equity is not None and shares else None
    return {"equity": equity, "per_share": ps, "upside": ps / price - 1 if ps is not None and price else None}


def rim(bv0: float, roe: list[float], payout: list[float], ke: float, g: float,
        roe_t: float | None = None, payout_t: float | None = None) -> dict:
    """Residual income on book value (fractions; whole years, end-of-year)."""
    bv, pv_ri, rows = bv0, 0.0, []
    for i in range(len(roe)):
        ni = roe[i] * bv
        div = ni * payout[i]
        ri = ni - ke * bv
        df = (1 + ke) ** -(i + 1)
        rows.append({"bv_begin": bv, "roe": roe[i], "ni": ni, "payout": payout[i], "div": div, "ri": ri, "df": df,
                     "pv_ri": ri * df, "pv_div": div * df, "bv_end": bv + ni - div})
        pv_ri += ri * df
        bv += ni - div
    roe_t = roe[-1] if roe_t is None else roe_t
    payout_t = payout[-1] if payout_t is None else payout_t
    tv = gordon((roe_t - ke) * bv, ke, g)
    pv_tv = tv * rows[-1]["df"] if tv is not None else None
    value = bv0 + pv_ri + pv_tv if pv_tv is not None else None
    return {"rows": rows, "bv0": bv0, "sum_pv_ri": pv_ri, "tv": tv, "pv_tv": pv_tv, "value": value,
            "tv_pct": _div(pv_tv, value) if value and value > 0 else None, "sustainable_g": roe_t * (1 - payout_t)}


def ddm_gordon(bv0: float, roe1: float, payout1: float, ke: float, g: float) -> dict:
    d1 = bv0 * roe1 * payout1
    return {"d1": d1, "value": gordon(d1, ke, g)}


def bisect(f, lo: float, hi: float, tol: float = 1e-9, maxit: int = 200) -> float | None:
    flo, fhi = f(lo), f(hi)
    if flo is None or fhi is None:
        return None
    if flo == 0:
        return lo
    if fhi == 0:
        return hi
    if (flo > 0) == (fhi > 0):
        return None
    for _ in range(maxit):
        mid = (lo + hi) / 2
        fm = f(mid)
        if fm is None:
            return None
        if fm == 0 or hi - lo < tol:
            return mid
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2


def solve(f, lo: float, hi: float, steps: int = 60) -> float | None:
    """First root of f on [lo, hi]: scan for a sign change, then bisect inside it."""
    px = pv = None
    for i in range(steps + 1):
        x = lo + (hi - lo) * i / steps
        v = f(x)
        if v is None:
            px = None
            continue
        if v == 0:
            return x
        if px is not None and (v > 0) != (pv > 0):
            return bisect(f, px, x)
        px, pv = x, v
    return None


# ------------------------------------------------------------------ the runs of _eval_fcff / _eval_rim
# One valuation run per scenario, sensitivity cell and root-finder step. The grids and the reverse-DCF solves run in
# Rust when the extension is built (sidecar/native/src/dcf.rs, through native.py); the *_ref functions are the
# reference implementations of those kernels and the fallback. Change both together; test_native_dcf checks that
# they agree exactly.

def _fcff_run(ctx: dict, n: int, drv_pct: dict, w, gg, x, meth: str, shift: dict | None = None) -> dict:
    """One FCFF valuation of _eval_fcff: drivers / WACC / g / exit in %, shifted, then project → fcff_value → bridge.

    Reference implementation of the Rust twins dcf_fcff_sensitivity / dcf_fcff_solve (sidecar/native/src/dcf.rs),
    which evaluate it with an empty shift — change both together."""
    shift = shift or {}
    d = {k: [v + shift.get(k, 0.0) for v in drv_pct[k]] for k in DRIVERS}
    w, gg = w + shift.get("wacc", 0.0), gg + shift.get("g", 0.0)
    x = x + shift.get("exit", 0.0) if x is not None else None
    rows = project(ctx["rev0"], ctx["nwc0"], {k: [v / 100 for v in d[k]] for k in DRIVERS}, n)
    val = fcff_value(rows, w / 100, gg / 100, x, ctx["timing"], ctx["mid"], meth)
    return {"rows": rows, "drivers": d, "wacc": w, "g": gg, "exit": x,
            **val, **bridge(val["ev"], ctx["net_debt"], ctx["minorities"], ctx["nonop"], ctx["shares"], ctx["price"])}


def _fcff_native_ctx(ctx: dict, n: int) -> tuple:
    return (ctx["rev0"], ctx["nwc0"], ctx["timing"], ctx["net_debt"], ctx["minorities"], ctx["nonop"], ctx["shares"],
            ctx["price"], ctx["mid"], n)


def _fcff_sensitivity(ctx: dict, n: int, d_main: dict, ws: list, gs: list, xs: list, Gm, Xm) -> tuple[list, list]:
    """Per-share values of the WACC × g (Gordon) and WACC × exit-multiple grids (native kernel when built)."""
    nat = native.module()
    if nat is not None:
        res = nat.dcf_fcff_sensitivity(_fcff_native_ctx(ctx, n), [d_main[k] for k in DRIVERS], ws, gs, xs, Gm, Xm)
        if res is not None:
            return res[0], res[1]
    return _fcff_sensitivity_ref(ctx, n, d_main, ws, gs, xs, Gm, Xm)


def _fcff_sensitivity_ref(ctx: dict, n: int, d_main: dict, ws: list, gs: list, xs: list, Gm, Xm) -> tuple[list, list]:
    """Reference implementation of the Rust twin dcf_fcff_sensitivity (sidecar/native/src/dcf.rs) — change both
    together."""
    ps = lambda r: r["per_share"]  # noqa: E731
    wg = [[ps(_fcff_run(ctx, n, d_main, w, gg, Xm, "gordon")) if w > gg else None for gg in gs] for w in ws]
    wx = [[ps(_fcff_run(ctx, n, d_main, w, Gm, x, "exit")) for x in xs] for w in ws]
    return wg, wx


def _fcff_solve(ctx: dict, n: int, d_main: dict, Wm, Gm, Xm, method: str, price, key: str,
                lo: float, hi: float, steps: int) -> float | None:
    """Reverse DCF: the flat value of driver `key` (all years) that makes the per-share value equal the price."""
    nat = native.module()
    if nat is not None:
        ok, root = nat.dcf_fcff_solve(_fcff_native_ctx(ctx, n), [d_main[k] for k in DRIVERS], Wm, Gm, Xm, method,
                                      price, DRIVERS.index(key), lo, hi, steps)
        if ok:
            return root
    return _fcff_solve_ref(ctx, n, d_main, Wm, Gm, Xm, method, price, key, lo, hi, steps)


def _fcff_solve_ref(ctx: dict, n: int, d_main: dict, Wm, Gm, Xm, method: str, price, key: str,
                    lo: float, hi: float, steps: int) -> float | None:
    """Reference implementation of the Rust twin dcf_fcff_solve (sidecar/native/src/dcf.rs) — change both
    together."""
    def f(x):
        v = _fcff_run(ctx, n, {**d_main, key: [x] * n}, Wm, Gm, Xm, method)["per_share"]
        return v - price if v is not None else None
    return solve(f, lo, hi, steps)


def _rim_run(bv0, shares, price, drv_pct: dict, ke, gg, shift: dict | None = None) -> dict:
    """One residual-income valuation of _eval_rim (ROE / payout / Ke / g in %, shifted) plus the Gordon DDM.

    Reference implementation of the Rust twins dcf_rim_sensitivity / dcf_rim_solve (sidecar/native/src/dcf.rs),
    which evaluate its per-share value with an empty shift — change both together."""
    shift = shift or {}
    d = {k: [v + shift.get(k, 0.0) for v in drv_pct[k]] for k in FIN_DRIVERS}
    ke, gg = ke + shift.get("ke", 0.0), gg + shift.get("g", 0.0)
    r = rim(bv0, [x / 100 for x in d["roe"]], [_clamp(x, 0, 100) / 100 for x in d["payout"]], ke / 100, gg / 100)
    dd = ddm_gordon(bv0, d["roe"][0] / 100, _clamp(d["payout"][0], 0, 100) / 100, ke / 100, gg / 100)
    per = r["value"] / shares if r["value"] is not None and shares else None
    return {**r, "drivers": d, "ke": ke, "g": gg, "ddm": dd, "per_share": per,
            "upside": per / price - 1 if per is not None and price else None,
            "ddm_per_share": dd["value"] / shares if dd["value"] is not None and shares else None}


def _rim_sensitivity(bv0, shares, price, d_main: dict, ks: list, gs: list, rs: list, Gm) -> tuple[list, list]:
    """Per-share values of the Ke × g and Ke × ROE-shift grids (native kernel when built)."""
    nat = native.module()
    if nat is not None:
        res = nat.dcf_rim_sensitivity(bv0, shares, d_main["roe"], d_main["payout"], ks, gs, rs, Gm)
        if res is not None:
            return res[0], res[1]
    return _rim_sensitivity_ref(bv0, shares, price, d_main, ks, gs, rs, Gm)


def _rim_sensitivity_ref(bv0, shares, price, d_main: dict, ks: list, gs: list, rs: list, Gm) -> tuple[list, list]:
    """Reference implementation of the Rust twin dcf_rim_sensitivity (sidecar/native/src/dcf.rs) — change both
    together."""
    ke_g = [[_rim_run(bv0, shares, price, d_main, k, gg)["per_share"] if k > gg else None for gg in gs] for k in ks]
    ke_roe = [[_rim_run(bv0, shares, price, {**d_main, "roe": [x + r for x in d_main["roe"]]}, k, Gm)["per_share"]
               if k > Gm else None for r in rs] for k in ks]
    return ke_g, ke_roe


def _rim_solve(bv0, shares, price, d_main: dict, Km, Gm, n: int, lo: float, hi: float, steps: int) -> float | None:
    """Reverse RIM: the flat ROE (all years) that makes the per-share value equal the price."""
    nat = native.module()
    if nat is not None:
        ok, root = nat.dcf_rim_solve(bv0, shares, price, d_main["payout"], Km, Gm, n, lo, hi, steps)
        if ok:
            return root
    return _rim_solve_ref(bv0, shares, price, d_main, Km, Gm, n, lo, hi, steps)


def _rim_solve_ref(bv0, shares, price, d_main: dict, Km, Gm, n: int, lo: float, hi: float, steps: int) -> float | None:
    """Reference implementation of the Rust twin dcf_rim_solve (sidecar/native/src/dcf.rs) — change both together."""
    def f(x):
        v = _rim_run(bv0, shares, price, {**d_main, "roe": [x] * n}, Km, Gm)["per_share"]
        return v - price if v is not None else None
    return solve(f, lo, hi, steps)


# ------------------------------------------------------------------ CVM facts -> fields (pure)

def _scale(escala: str | None) -> float:
    return 1000.0 if (escala or "").strip().upper() == "MIL" else 1.0


def fact_set(rows: list[dict], ordem: str) -> dict[str, dict[str, tuple[float, str]]]:
    """{statement: {code: (value in currency units, label)}} for one column of a CVM filing. Flows keep the longest
    period per account (year-to-date over the 3-month column); ESCALA_MOEDA MIL → ×1000. EPS (3.99) is skipped."""
    best: dict[tuple[str, str], tuple] = {}
    for r in rows:
        if r.get("ordem") != ordem or r.get("value") is None or r["cd_conta"].startswith("3.99"):
            continue
        k = (r["statement"], r["cd_conta"])
        start = r.get("dt_ini") or ""
        cur = best.get(k)
        if cur is None or (start and (not cur[0] or start < cur[0])):
            best[k] = (start, r["value"] * _scale(r.get("escala")), r.get("ds_conta") or "")
    out: dict[str, dict] = {}
    for (st, code), (_, v, label) in best.items():
        out.setdefault(st, {})[code] = (v, label)
    return out


def _by_label(st: dict, depth: int, *needles: str, parent: str | None = None) -> tuple[str | None, float | None]:
    for code in sorted(st, key=_code_key):
        if code.count(".") + 1 != depth or (parent and not code.startswith(parent + ".")):
            continue
        if all(nd in _norm(st[code][1]) for nd in needles):
            return code, st[code][0]
    return None, None


def _coded(st: dict, code: str, *any_needle: str) -> float | None:
    """A fixed CVM account, checked against its label (banks reuse the codes for other lines)."""
    x = st.get(code)
    return x[0] if x and any(nd in _norm(x[1]) for nd in any_needle) else None


def _matching(st: dict, prefix: str, inc, exc=(), sign: int = 0) -> float | None:
    """Sum of the accounts under prefix whose label has one of inc and none of exc (sign<0: ≤ 0 only; >0: ≥ 0)."""
    picked, total = [], 0.0
    for code in sorted(st, key=_code_key):
        if not code.startswith(prefix + ".") or any(code.startswith(p + ".") for p in picked):
            continue
        v, label = st[code]
        n = _norm(label)
        if v is None or not any(x in n for x in inc) or any(x in n for x in exc):
            continue
        if (sign < 0 and v > 0) or (sign > 0 and v < 0):
            continue
        picked.append(code)
        total += v
    return total if picked else None


def br_fin_expense(dre: dict) -> tuple[float | None, str | None]:
    """Financial expenses of one column (positive), as wacc.br_interest picks them: the 'despesas financeiras'/'juros'
    sub-account of 3.06.02 when the company splits FX variation out, else 3.06.02 itself."""
    for code in sorted(dre, key=_code_key):
        if code.startswith("3.06.02.") and code.count(".") == 3:
            v, label = dre[code]
            if v and ("despesas financeiras" in _norm(label) or "juros" in _norm(label)):
                return abs(v), f"{code} {label}"
    x = dre.get("3.06.02")
    return (abs(x[0]), f"3.06.02 {x[1]}") if x and x[0] is not None else (None, None)


def br_fields(s: dict) -> dict:
    """Valuation fields of one CVM column (currency units; expenses/outflows as positive numbers)."""
    dre, bpa, bpp, dfc = (s.get(k) or {} for k in ("DRE", "BPA", "BPP", "DFC_MI"))
    f: dict = {"revenue": (dre.get("3.01") or (None,))[0]}
    f["fin_exp"], f["fin_exp_account"] = br_fin_expense(dre)
    f["ebit"] = _by_label(dre, 2, "antes do resultado financeiro")[1]
    f["ebt"] = _by_label(dre, 2, "antes dos tributos sobre o lucro")[1]
    tax = _by_label(dre, 2, "imposto de renda e contribuicao social sobre o lucro")[1]
    f["tax_exp"] = -tax if tax is not None else None
    ni_code, ni = _by_label(dre, 2, "consolidado do periodo")
    parent = _by_label(dre, 3, "controladora", parent=ni_code)[1] if ni_code else None
    f["ni_total"], f["ni"] = ni, parent if parent is not None else ni
    da = _matching(dfc, "6.01", DA_INC, DA_EXC)
    f["da"] = abs(da) if da is not None else None
    capex = _matching(dfc, "6.02", CAPEX_INC, CAPEX_EXC, sign=-1)
    f["capex"] = -capex if capex is not None else None
    div = _matching(dfc, "6.03", DIV_INC, DIV_EXC, sign=-1)
    f["dividends"] = -div if div is not None else None
    bb = _matching(dfc, "6.03", BUYBACK_INC, BUYBACK_EXC, sign=-1)
    f["buybacks"] = -bb if bb is not None else None
    ca, cash, stfi = _coded(bpa, "1.01", "circulante"), _coded(bpa, "1.01.01", "caixa"), _coded(bpa, "1.01.02", "aplica")
    cl = _coded(bpp, "2.01", "circulante")
    std, ltd = _coded(bpp, "2.01.04", "emprest", "financ"), _coded(bpp, "2.02.01", "emprest", "financ")
    lease_c = _matching(bpp, "2.01.05", ("arrendament",), ("receber",), sign=1)
    lease_nc = _matching(bpp, "2.02.02", ("arrendament",), ("receber",), sign=1)
    f["leases"] = _sum(lease_c, lease_nc)
    f["nonop"] = _matching(bpa, "1.02.01", NONOP_INC, sign=1) if ca is not None else None  # banks: not a cash pile
    eq_code, eq = _by_label(bpp, 2, "patrimonio liquido")
    mino = _by_label(bpp, 3, "nao controladores", parent=eq_code)[1] if eq_code else None
    f["minorities"] = mino
    f["equity"] = eq - (mino or 0) if eq is not None else None
    f["cash"] = _sum(cash, stfi)
    f["nwc"] = (ca - (cash or 0) - (stfi or 0)) - (cl - (std or 0) - (lease_c or 0)) if ca is not None and cl is not None else None
    gross = (std or 0) + (ltd or 0) + (f["leases"] or 0) if (std is not None or ltd is not None) else None
    f["loans"] = (std or 0) + (ltd or 0) if (std is not None or ltd is not None) else None  # WACC's D (no leases)
    f["gross_debt"] = gross
    f["net_debt"] = gross - (f["cash"] or 0) if gross is not None else None
    f["bank_layout"] = "intermediacao financeira" in _norm((dre.get("3.01") or (0, ""))[1])
    # The CVM form the company files (its chart of accounts): financial institutions, insurers, or commercial /
    # industrial and others. Dated like the filing, so it is evidence of what the company was then.
    top = _norm((dre.get("3.01") or (0, ""))[1])
    labels = [_norm(x[1]) for x in dre.values()]
    f["layout"] = ("bank" if f["bank_layout"] else
                   "insurer" if (top.startswith("receitas das operacoes") or "premios" in top or "seguros" in top)
                   and any("sinistro" in x for x in labels) else
                   "commercial" if "venda de bens" in top or top.startswith("receita de venda") else None)
    f["equity_income"] = _by_label(dre, 3, "equivalencia patrimonial")[1]
    return f


def br_evidence(p: dict | None) -> tuple[str | None, str]:
    """What the statements of a period say the company is, by themselves: ("financial" | "non_financial" | None,
    why). The bank and insurer forms are financial; the commercial form is non-financial unless most of its EBIT is
    equity-method income (a holding of banks/insurers files the commercial form: the layout does not settle it)."""
    if not p:
        return None, "sem demonstração na data"
    layout = p.get("layout")
    if layout == "bank":
        return "financial", "DRE no formato de instituição financeira"
    if layout == "insurer":
        return "financial", "DRE no formato de seguradora"
    if layout == "commercial":
        ebit, eq = p.get("ebit"), p.get("equity_income")
        if eq and ebit and abs(eq) >= HOLDING_SHARE * abs(ebit):
            return None, ("DRE no formato comercial, mas o resultado operacional é sobretudo equivalência patrimonial "
                          f"({abs(eq) / abs(ebit):.0%}): holding — as demonstrações não dizem se o modelo é FCFF ou lucro residual")
        return "non_financial", "DRE no formato de empresa comercial/industrial (receita de venda de bens e/ou serviços)"
    return None, "formato da DRE não reconhecido (nem instituição financeira, nem seguradora, nem comercial)"


def us_evidence(gaap: dict, fy_end: str | None) -> tuple[str | None, str]:
    """The same from SEC XBRL facts (already restricted to those filed by asof) of the last fiscal year end: a
    classified balance sheet (current assets and liabilities) without bank/insurer accounts is non-financial; an
    unclassified one with bank/insurer accounts and no inventory / cost of sales is financial; anything else (a
    conglomerate with a finance arm, a holding, a REIT) is not settled by the statements."""
    from .sources import edgar
    if not fy_end:
        return None, "sem 10-K na data"

    def has(c):
        return any(f.get("end") == fy_end and f.get("form") in edgar.ANNUAL_FORMS
                   for f in ((gaap.get(c) or {}).get("units") or {}).get("USD", []))
    fin = [c for c in US_FIN_TAGS if has(c)]
    ind = [c for c in US_IND_TAGS if has(c)]
    classified = has("AssetsCurrent") and has("LiabilitiesCurrent")
    if classified and not fin:
        return "non_financial", "balanço classificado (ativo e passivo circulantes) e sem contas de banco/seguradora no 10-K"
    if fin and not classified and not ind:
        return "financial", f"balanço não classificado e contas de banco/seguradora ({', '.join(fin[:3])}) no 10-K"
    if fin:
        return None, (f"contas de banco/seguradora ({', '.join(fin[:3])}) junto com "
                      + ("contas industriais (" + ", ".join(ind[:2]) + ")" if ind else "balanço classificado")
                      + ": as demonstrações não dizem se o modelo é FCFF ou lucro residual")
    return None, "balanço não classificado e sem contas de banco/seguradora: as demonstrações não dizem se o modelo é FCFF ou lucro residual"


def br_sector_asof(cd: str, cnpj: str | None, asof: str) -> dict | None:
    """Sector the company declared in its Formulário Cadastral (FCA): the last version CVM had received by asof.
    The FCA is refiled whenever the register changes and each version has its receipt date (the zip's index), so this
    is a dated sector. Read only from the yearly FCA zips already in the raw cache (pitshares fetches them for the
    listings): nothing is downloaded here, and without them there is no dated sector (None)."""
    from . import net
    from .sources import cvm
    best = None
    y = int(asof[:4])
    for yr in (y, y - 1, y - 2):
        path = net.raw_root() / "cvm" / f"fca_cia_aberta_{yr}.zip"
        if not path.exists():
            continue
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                index, geral = f"fca_cia_aberta_{yr}.csv", next((n for n in names if "_geral_" in n), None)
                if index not in names or not geral:
                    continue
                received = {}
                with z.open(index) as fh:
                    for r in cvm._reader(fh):
                        if cvm._norm_cvm(r.get("CD_CVM")) == cd and (r.get("DT_RECEB") or "").strip():
                            received[((r.get("DT_REFER") or "").strip()[:10], int(r.get("VERSAO") or 1))] = r["DT_RECEB"].strip()[:10]
                with z.open(geral) as fh:
                    for r in cvm._reader(fh):
                        if cvm._norm_cvm(r.get("Codigo_CVM")) != cd and (not cnpj or (r.get("CNPJ_Companhia") or "").strip() != cnpj):
                            continue
                        v = int(r.get("Versao") or 1)
                        when = received.get(((r.get("Data_Referencia") or "").strip()[:10], v))
                        sector = (r.get("Setor_Atividade") or "").strip()
                        if sector and when and when <= asof and (best is None or (when, v) > (best["date"], best["versao"])):
                            best = {"sector": sector, "date": when, "versao": v, "year": yr}
        except Exception:
            continue
    return best


def classify_asof(dated: dict | None, evidence: tuple[str | None, str], period: dict | None, fin_words=_FIN_SECTORS) -> dict:
    """FCFF or RIM as of a date, without today's label (docs/dcf-point-in-time.md): a dated register entry decides
    (basis "asof"; the bank/insurer form of the statements also makes it financial); else the statements' own
    evidence (basis "statements"); else nothing does (basis "missing": the user chooses model=, or hybrid mode uses
    today's label, marked). Pure."""
    ev, why = evidence
    label = (period or {}).get("label")
    if dated:
        by_sector = any(k in _norm(dated["sector"]) for k in fin_words)
        return {"basis": "asof", "financial": by_sector or ev == "financial", "date": dated["date"], "sector": dated["sector"],
                "source": f"setor no formulário cadastral (FCA v{dated['versao']}) recebido pela CVM em {dated['date']}: {dated['sector']}"
                          + (f"; {why} ({label})" if ev == "financial" and not by_sector else "")}
    if ev:
        return {"basis": "statements", "financial": ev == "financial", "date": (period or {}).get("available_at"), "sector": None,
                "source": f"{why} ({label})"}
    return {"basis": "missing", "financial": None, "date": None, "sector": None, "source": why + (f" ({label})" if label else "")}


def ltm_combine(cur: dict, fy: dict, prior: dict) -> dict:
    """LTM flows = year-to-date + last fiscal year − the same year-to-date a year earlier; balances from cur."""
    out = {k: v for k, v in cur.items() if k not in FLOW_FIELDS}
    for k in FLOW_FIELDS:
        a, b, c = cur.get(k), fy.get(k), prior.get(k)
        out[k] = a + b - c if None not in (a, b, c) else None
    return out


def _consecutive(prev: dict | None, p: dict) -> bool:
    """prev is the fiscal year right before p. As of a date a year can be missing (its only version in the data was
    received later): growth, ΔNWC and average equity across the hole would pass two years off as one."""
    if not prev:
        return False
    try:
        gap = (date.fromisoformat(str(p["end"])[:10]) - date.fromisoformat(str(prev["end"])[:10])).days
    except (KeyError, TypeError, ValueError):
        return True   # undated periods: nothing to check
    return FY_GAP_DAYS[0] <= gap <= FY_GAP_DAYS[1]


def derive(annual: list[dict], ltm: dict | None = None) -> None:
    """Ratios on each period (fractions): margins, % of revenue, effective tax, growth, ΔNWC, ROE, payout, FCFF."""
    prev = None
    for p in annual + ([ltm] if ltm else []):
        rev = p.get("revenue")
        p["ebitda"] = _sum(p.get("ebit"), p.get("da")) if p.get("ebit") is not None and p.get("da") is not None else None
        p["margin"] = _div(p.get("ebit"), rev) if rev and rev > 0 else None
        for k in ("da", "capex", "nwc"):
            p[f"{k}_pct"] = _div(p.get(k), rev) if rev and rev > 0 else None
        ebt, tx = p.get("ebt"), p.get("tax_exp")
        p["tax_rate"] = tx / ebt if ebt and ebt > 0 and tx is not None and 0 <= tx / ebt <= 0.6 else None
        ni = p.get("ni")
        paid = _sum(p.get("dividends"), p.get("buybacks"))
        p["payout"] = paid / ni if ni and ni > 0 and paid is not None else None
        is_ltm = p is ltm
        base = prev if not is_ltm and _consecutive(prev, p) else None
        p["growth"] = rev / base["revenue"] - 1 if base and rev is not None and (base.get("revenue") or 0) > 0 else None
        p["dnwc"] = p["nwc"] - base["nwc"] if base and p.get("nwc") is not None and base.get("nwc") is not None else None
        eqs = [x for x in (p.get("equity"), (base or {}).get("equity")) if x]
        p["roe"] = ni / (sum(eqs) / len(eqs)) if ni is not None and eqs and sum(eqs) > 0 else None
        t = p["tax_rate"]
        p["nopat"] = p["ebit"] * (1 - t) if p.get("ebit") is not None and t is not None else None
        p["fcff"] = (p["nopat"] + p["da"] - p["capex"] - p["dnwc"]
                     if None not in (p["nopat"], p.get("da"), p.get("capex"), p["dnwc"]) else None)
        if not is_ltm:
            prev = p


def share_scale(shares: float | None, market_cap: float | None, price: float | None) -> tuple[float, str | None]:
    """CVM capital composition is in units for most companies but in thousands for some (banks): compare with the
    share count the quote implies (market cap ÷ price)."""
    if shares and market_cap and price:
        r = market_cap / price / shares
        if 300 <= r <= 3000:
            return 1000.0, "composição do capital informada em milhares (conferido com valor de mercado ÷ preço): ×1.000"
    return 1.0, None


# ------------------------------------------------------------------ data layer (Brazil)

def _br_shares(cnpj: str | None, asof: str | None = None, cd: str | None = None, lost: list | None = None) -> dict | None:
    """Shares outstanding = total − treasury from the newest CVM 'composicao_capital' (ITR/DFP zips in the raw cache).
    With asof: the newest one of a filing (doc, period, version) the CVM had received by then. `lost` receives the
    filings received by asof whose count is no longer in the file (it carries a later version's row) and that are
    newer than the count returned: the count the market had on asof is not the one used."""
    from .sources import cvm
    if not cnpj:
        return None
    best = None
    skipped: set[tuple[str, str]] = set()
    y = date.fromisoformat(asof).year if asof else date.today().year
    allowed = None
    if asof:
        allowed = {(r["doc"], r["dt_refer"], int(r["versao"])) for r in store.rows(
            "SELECT DISTINCT doc, dt_refer, versao FROM fundamental_fact WHERE cd_cvm=? AND available_at IS NOT NULL "
            "AND substr(available_at, 1, 10) <= ?", (cd, asof))} if cd else set()
        known = {(d, dt) for d, dt, _ in allowed}
    for doc, yr in (("ITR", y), ("DFP", y - 1), ("ITR", y - 1), ("DFP", y)):
        try:
            path, _ = cvm._doc_zip(doc, yr)
            with zipfile.ZipFile(path) as z:
                member = next((n for n in z.namelist() if "composicao_capital" in n), None)
                if not member:
                    continue
                with z.open(member) as fh:
                    for r in cvm._reader(fh):
                        if (r.get("CNPJ_CIA") or "").strip() != cnpj:
                            continue
                        key = (r.get("DT_REFER") or "", int(r.get("VERSAO") or 1))
                        if allowed is not None and (doc, key[0], key[1]) not in allowed:
                            if (doc, key[0]) in known:
                                skipped.add((doc, key[0]))  # a version was received by asof; this row is a later one's
                            continue  # not yet received by the CVM on asof
                        if best is None or key > best["key"]:
                            tot, tes = _num(r.get("QT_ACAO_TOTAL_CAP_INTEGR")), _num(r.get("QT_ACAO_TOTAL_TESOURO")) or 0.0
                            best = {"key": key, "total": tot, "treasury": tes, "doc": doc, "dt_refer": key[0], "versao": key[1],
                                    "on": _num(r.get("QT_ACAO_ORDIN_CAP_INTEGR")), "pn": _num(r.get("QT_ACAO_PREF_CAP_INTEGR"))}
        except Exception:
            continue
    if lost is not None:
        lost += [f"composição do capital {d} {dt} (versão recebida até {asof} fora dos dados)" for d, dt in sorted(skipped)
                 if not best or dt > best["dt_refer"]]
    if not best or not best["total"]:
        return None
    best.pop("key")
    return {**best, "shares": best["total"] - best["treasury"],
            "source": f"CVM {best['doc']} composição do capital ({best['dt_refer']}): total − tesouraria"}


def _br_rows(cd: str, doc: str, dt_refer: str, versao: int) -> list[dict]:
    return store.rows("SELECT statement, ordem, dt_ini, dt_fim, cd_conta, ds_conta, value, escala, available_at "
                      "FROM fundamental_fact WHERE cd_cvm=? AND doc=? AND dt_refer=? AND versao=?", (cd, doc, dt_refer, versao))


def eps_shares(rows: list[dict]) -> dict | None:
    """Share count a CVM filing implies by itself: net income of the parent ÷ basic earnings per share (DRE 3.99.01.xx,
    R$ per share, never scaled by ESCALA_MOEDA), both from the year-to-date column of the same filing. ON and PN can
    earn different amounts per share, so the answer is a range: |NI| ÷ the highest EPS … |NI| ÷ the lowest.
    None when the filing has no usable EPS (absent, below EPS_MIN, or with the opposite sign of the income)."""
    dre = [r for r in rows if r.get("statement") == "DRE" and r.get("ordem") == "ÚLTIMO" and r.get("value") is not None]
    if not dre:
        return None
    start = min((r.get("dt_ini") or "") for r in dre)                 # the longest column: year to date
    col = [r for r in dre if (r.get("dt_ini") or "") == start]
    st = {r["cd_conta"]: (r["value"] * _scale(r.get("escala")), r.get("ds_conta") or "") for r in col
          if not r["cd_conta"].startswith("3.99")}
    ni_code, ni = _by_label(st, 2, "consolidado do periodo")
    parent = _by_label(st, 3, "controladora", parent=ni_code)[1] if ni_code else None
    ni = parent if parent is not None else ni
    eps = [float(r["value"]) for r in col if r["cd_conta"].startswith("3.99.01.") and r["value"]]
    if not ni or not eps or any((x > 0) != (ni > 0) for x in eps):
        return None
    lo, hi = min(abs(x) for x in eps), max(abs(x) for x in eps)
    if lo < EPS_MIN:
        return None
    return {"ni": ni, "eps": eps, "low": abs(ni) / hi, "high": abs(ni) / lo, "period_start": start or None}


def eps_scale(shares: float | None, eps: dict | None) -> tuple[float, str | None]:
    """Unit of a filed share count against the count its own filing implies (eps_shares): within ×/÷ EPS_TOL of the
    implied range → units ("ok"); the same after ×1000 → thousands ("scaled"); anything else says nothing (None): the
    EPS may be per lot of a thousand shares, restated for a later split, or on a very different average count."""
    if not shares or not eps:
        return 1.0, None
    lo, hi = eps["low"] / EPS_TOL, eps["high"] * EPS_TOL
    if lo <= shares <= hi:
        return 1.0, "ok"
    if lo <= shares * 1000 <= hi:
        return 1000.0, "scaled"
    return 1.0, None


def _br_receipts(cd: str, doc: str, years) -> dict[tuple[str, int], str]:
    """{(period end, version): DT_RECEB} of every version CVM's yearly index lists for the company. The index names
    each version of a filing with its receipt date; the statement files carry the numbers of the last one only."""
    from .sources import cvm
    out: dict[tuple[str, int], str] = {}
    for y in years:
        try:
            path, _ = cvm._doc_zip(doc, y)
            with zipfile.ZipFile(path) as z:
                member = f"{doc.lower()}_cia_aberta_{y}.csv"
                if member not in z.namelist():
                    continue
                with z.open(member) as fh:
                    for r in cvm._reader(fh):
                        if cvm._norm_cvm(r.get("CD_CVM")) == cd and (r.get("DT_RECEB") or "").strip() and r.get("DT_REFER"):
                            out[(r["DT_REFER"].strip(), int(r.get("VERSAO") or 1))] = r["DT_RECEB"].strip()[:10]
        except Exception:
            continue
    return out


def superseded(received: dict[tuple[str, int], str], stored: dict[str, int], asof: str, doc: str) -> list[str]:
    """Periods whose statements as known on asof are not in the data: the index says a version had been received by
    then, the stored numbers are of an older version or of none (CVM keeps only the last version's numbers, so a
    filing restated after asof loses the figures the market had on asof). Pure."""
    out = []
    for dt in sorted({d for (d, _), when in received.items() if d <= asof and when <= asof}):
        v, when = max((v, w) for (d, v), w in received.items() if d == dt and w <= asof)
        if stored.get(dt, 0) >= v:
            continue
        later = sorted((w, vv) for (d, vv), w in received.items() if d == dt and w > asof)
        out.append(f"{doc} {dt} v{v} (recebida em {when}"
                   + (f"; os números nos dados são da v{later[-1][1]}, de {later[-1][0]}" if later else "; números fora dos dados") + ")")
    return out


def _meta(rows: list[dict], ordem: str = "ÚLTIMO") -> dict:
    starts = [r["dt_ini"] for r in rows if r["statement"] == "DRE" and r["ordem"] == ordem and r.get("dt_ini")]
    return {"start": min(starts) if starts else None,
            "available_at": next((r["available_at"] for r in rows if r.get("available_at")), None),
            "escala": next((r["escala"] for r in rows if r.get("escala")), None)}


def _pit_versions(cd: str, doc: str, asof: str | None, excluded: list | None) -> list[dict]:
    """(dt_refer, versao) per period, oldest first: the highest version. With asof (point in time): only periods
    ended on or before asof, and the highest version the CVM had received by then (available_at <= asof, i.e. known
    by the end of that day). A version without a receipt date is never used as of a date: listed in `excluded`."""
    if not asof:
        return store.rows(f"SELECT dt_refer, MAX(versao) AS versao FROM fundamental_fact WHERE cd_cvm=? AND doc='{doc}' "
                          "GROUP BY dt_refer ORDER BY dt_refer", (cd,))
    rows = store.rows(f"SELECT dt_refer, versao, MAX(available_at) AS av, COUNT(available_at) AS dated, COUNT(*) AS n "
                      f"FROM fundamental_fact WHERE cd_cvm=? AND doc='{doc}' AND dt_refer <= ? GROUP BY dt_refer, versao "
                      "ORDER BY dt_refer, versao", (cd, asof))
    best: dict[str, int] = {}
    for r in rows:
        if r["dated"] < r["n"] or not r["av"]:   # some or all rows of this version have no DT_RECEB
            if excluded is not None:
                excluded.append(f"{doc} {r['dt_refer']} v{r['versao']}")
            continue
        if r["av"][:10] <= asof:
            best[r["dt_refer"]] = max(best.get(r["dt_refer"], 0), int(r["versao"]))
    return [{"dt_refer": d, "versao": v} for d, v in sorted(best.items())]


def br_periods(cd: str, asof: str | None = None, excluded: list | None = None) -> tuple[list[dict], dict | None, list[str]]:
    """Fiscal years (oldest first) and the LTM column from the facts cvm.load_facts stored (point in time with asof;
    undated versions go to `excluded`)."""
    from .sources import cvm
    notes = []
    annual = []
    for d in _pit_versions(cd, "DFP", asof, excluded):
        rows = _br_rows(cd, "DFP", d["dt_refer"], d["versao"])
        f = br_fields(fact_set(rows, "ÚLTIMO"))
        if f.get("revenue") is None and f.get("ni") is None:
            continue
        annual.append({"label": f"FY {d['dt_refer'][:4]}", "kind": "FY", "doc": "DFP", "end": d["dt_refer"],
                       "versao": d["versao"], **_meta(rows), **f})
    ltm = None
    itrs = _pit_versions(cd, "ITR", asof, excluded)
    itr = itrs[-1] if itrs else None
    if itr and annual and itr["dt_refer"] > annual[-1]["end"]:
        rows = _br_rows(cd, "ITR", itr["dt_refer"], itr["versao"])
        prior_end = max((r["dt_fim"] for r in rows if r["ordem"] == "PENÚLTIMO" and r["statement"] == "DRE" and r.get("dt_fim")), default=None)
        fy = annual[-1]
        if prior_end and prior_end < fy["end"] < itr["dt_refer"]:
            cur, prior = br_fields(fact_set(rows, "ÚLTIMO")), br_fields(fact_set(rows, "PENÚLTIMO"))
            ltm = {"label": f"LTM {cvm._qlabel(itr['dt_refer'])}", "kind": "LTM", "doc": "ITR", "end": itr["dt_refer"],
                   "versao": itr["versao"], **_meta(rows), **ltm_combine(cur, fy, prior),
                   "bridge": f"ITR {itr['dt_refer']} (acumulado no ano) + {fy['label']} − mesmo período de {prior_end[:4]}"}
        else:
            notes.append(f"ITR {itr['dt_refer']}: sem o DFP do exercício anterior para montar os 12 meses — LTM omitido")
    return annual, ltm, notes


def _br_base(t: str, hist: int, asof: str | None) -> dict:
    from . import app, fixtures
    from .sources import cvm
    sec = app.resolve(t)
    if sec.get("source") == fixtures.SOURCE:
        raise LookupError("DCF precisa de demonstrações reais (DEMO3 é fictício) / DCF needs real financial statements (DEMO3 is fictitious)")
    app._need_cvm(sec)
    cd = cvm._norm_cvm(sec["cd_cvm"])
    errors = {}
    y1 = (date.fromisoformat(asof).year if asof else date.today().year)
    for y in range(y1 - hist, y1 + 1):
        try:
            cvm.load_facts(cd, "DFP", y)
        except Exception as e:
            if y < y1:
                errors[f"DFP {y}"] = str(e)
    for y in (y1 - 1, y1):
        try:
            cvm.load_facts(cd, "ITR", y)
        except Exception as e:
            errors[f"ITR {y}"] = str(e)
    undated: list[str] = []
    annual, ltm, notes = br_periods(cd, asof, undated)
    annual = annual[-hist:]
    co = cvm.company(cd) or {}
    sector = co.get("sector")
    bank = bool(annual and annual[-1].get("bank_layout"))
    fin_sector = any(k in _norm(sector) for k in _FIN_SECTORS)
    gone: list[str] = []
    shares = _br_shares(sec.get("cnpj") or co.get("cnpj"), asof, cd, gone)
    if asof:
        if shares:  # the count's own filing (received by asof) says what unit it is in: net income ÷ EPS
            shares["eps"] = eps_shares(_br_rows(cd, shares["doc"], shares["dt_refer"], int(shares["versao"])))
        # statements the market had on asof whose numbers are no longer in the data (restated later)
        first = annual[0]["end"] if annual else ""
        dfp = superseded(_br_receipts(cd, "DFP", range(y1 - hist, y1 + 1)),
                         {r["dt_refer"]: int(r["versao"]) for r in _pit_versions(cd, "DFP", asof, None)}, asof, "DFP")
        gone += [x for x in dfp if x.split()[1] >= first]
        itr = superseded(_br_receipts(cd, "ITR", (y1 - 1, y1)),
                         {r["dt_refer"]: int(r["versao"]) for r in _pit_versions(cd, "ITR", asof, None)}, asof, "ITR")
        used = ltm["end"] if ltm else (annual[-1]["end"] if annual else "")
        gone += [x for x in itr[-1:] if x.split()[1] > used]   # only a quarter newer than the base used matters (LTM)
    filings = [{"label": p["label"], "doc": p["doc"], "dt_refer": p["end"], "versao": p["versao"],
                "available_at": p.get("available_at"), "escala": p.get("escala")} for p in annual + ([ltm] if ltm else [])]
    # FCFF or RIM. Today (no asof): the bank form of the statements or today's CVM sector, as always. As of a date:
    # never today's sector (the register keeps no history) — a dated FCA sector, else the statements' own evidence,
    # else undecided (classify_asof). Today's label is kept aside for hybrid mode only (label_today).
    today_reason = (f"setor CVM: {sector}" if fin_sector else "DRE no formato de instituição financeira") if (bank or fin_sector) else None
    today = {"financial": bank or fin_sector, "sector": sector, "reason": today_reason,
             "source": f"setor do cadastro CVM de hoje: {sector or '—'}"}
    if asof:
        last = annual[-1] if annual else None
        cls = classify_asof(br_sector_asof(cd, sec.get("cnpj") or co.get("cnpj"), asof), br_evidence(last), last)
        financial, sector_out = cls["financial"], cls["sector"]
        reason = cls["source"] if financial else None
    else:
        cls = {"basis": "statements" if bank else "current", "financial": bank or fin_sector, "date": None, "sector": sector,
               "source": (f"DRE no formato de instituição financeira ({annual[-1]['label']})" if bank else today["source"])}
        financial, sector_out, reason = bank or fin_sector, sector, today_reason
    return {"ticker": t, "market": "BR", "name": sec.get("name") or co.get("trade_name") or co.get("name"),
            "sector": sector_out, "currency": "BRL", "id": f"CVM {cd}",
            "financial": financial, "superseded": gone, "classification": cls, "label_today": today if asof else None,
            "financial_reason": reason,
            "annual": annual, "ltm": ltm, "shares": shares, "filings": filings,
            "units": msg("Valores em R$: cada conta da CVM convertida pela sua ESCALA_MOEDA (MIL → ×1.000; UNIDADE → ×1).",
                         "Values in R$: each CVM account converted by its ESCALA_MOEDA (MIL → ×1,000; UNIDADE → ×1)."),
            "sources": ["CVM DFP/ITR (dados.cvm.gov.br)", "CVM composição do capital"],
            "notes": notes, "errors": errors, "undated_excluded": undated}


# ------------------------------------------------------------------ data layer (United States)

US_FLOW = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax"],
    "ebit": ["OperatingIncomeLoss"],
    "da": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization",
           "Depreciation"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "ebt": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "tax_exp": ["IncomeTaxExpenseBenefit"],
    "ni": ["NetIncomeLoss"],
    "dividends": ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
}
US_INST = {
    "ca": ["AssetsCurrent"], "cash0": ["CashAndCashEquivalentsAtCarryingValue"],
    "stfi": ["MarketableSecuritiesCurrent", "ShortTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"],
    "cl": ["LiabilitiesCurrent"], "std": ["LongTermDebtCurrent", "DebtCurrent"], "cp": ["CommercialPaper", "ShortTermBorrowings"],
    "ltd": ["LongTermDebtNoncurrent"], "ltd_total": ["LongTermDebt"], "equity": ["StockholdersEquity"],
    "minorities": ["MinorityInterest"], "assets": ["Assets"],
    "nonop": ["MarketableSecuritiesNoncurrent", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent"],
}


def _span(f) -> int | None:
    return (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days if f.get("start") else None


def us_ltm(gaap: dict, concepts: list[str], fy_end: str) -> tuple[float, str, str] | None:
    """(LTM value, period end, first filed) = 10-Q year-to-date + fiscal year − the year-to-date a year earlier."""
    from .sources import edgar
    for c in concepts:
        vals = [f for f in ((gaap.get(c) or {}).get("units") or {}).get("USD", []) if f.get("start")]
        q = [f for f in vals if f.get("form") in edgar.QUARTER_FORMS and 80 <= _span(f) <= 290 and f["end"] > fy_end]
        if not q:
            continue
        end = max(f["end"] for f in q)
        cur = max((f for f in q if f["end"] == end), key=lambda f: (_span(f), f["filed"]))
        sp, e0 = _span(cur), date.fromisoformat(end)
        prior = [f for f in vals if abs((e0 - date.fromisoformat(f["end"])).days - 365) <= 10 and abs(_span(f) - sp) <= 10]
        fy = [f for f in vals if f["end"] == fy_end and 350 <= _span(f) <= 380]
        if prior and fy:
            p, a = max(prior, key=lambda f: f["filed"]), max(fy, key=lambda f: f["filed"])
            first = min(f["filed"] for f in q if f["end"] == end)
            return float(cur["val"]) + float(a["val"]) - float(p["val"]), end, first
    return None


def _us_fields(flow: dict, inst: dict) -> dict:
    f = dict(flow)
    ca, cl = inst.get("ca"), inst.get("cl")
    cash, stfi = inst.get("cash0"), inst.get("stfi")
    std, cp = inst.get("std"), inst.get("cp")
    if inst.get("ltd") is not None:
        gross = _sum(inst["ltd"], std, cp)
    elif inst.get("ltd_total") is not None:
        gross = _sum(inst["ltd_total"], cp)
    else:
        gross = _sum(std, cp)
    if gross is None and inst.get("assets") is not None:
        gross = 0.0  # no debt concept reported at all
    f.update(cash=_sum(cash, stfi), gross_debt=gross, minorities=inst.get("minorities"), nonop=inst.get("nonop"),
             equity=inst.get("equity"), leases=None, ni_total=flow.get("ni"), bank_layout=False, layout=None)
    f["net_debt"] = gross - (f["cash"] or 0) if gross is not None else None
    f["nwc"] = (ca - (cash or 0) - (stfi or 0)) - (cl - (std or 0) - (cp or 0)) if ca is not None and cl is not None else None
    return f


def _us_base(t: str, r, hist: int, asof: str | None) -> dict:
    from .sources import edgar
    row = edgar.lookup(r.symbol)
    if not row:
        raise LookupError(f"{r.symbol}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {r.symbol}: CIK not found (set SEC_USER_AGENT in SOURCES)")
    cik = int(row["cik"])
    facts, meta = edgar.companyfacts(cik)
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    if asof:  # point in time: only what had been filed by then (a fact without a filing date is not used)
        from .wacc import filed_by
        gaap = filed_by(gaap, asof)
    idx = edgar.fiscal_index(gaap)
    flows = {k: edgar._points(gaap, c, "USD", edgar.ANNUAL_FORMS, 350, 380, idx)[0] for k, c in US_FLOW.items()}
    inst = {k: edgar._points(gaap, c, "USD", edgar.ANNUAL_FORMS + edgar.QUARTER_FORMS, 0, 0, idx)[0] for k, c in US_INST.items()}
    ends = sorted(set(flows["revenue"]) | set(flows["ni"]))[-hist:]
    annual = []
    for end in ends:
        pts = [flows[k][end] for k in flows if end in flows[k]]
        fy = next((p.get("fy") for p in pts if p.get("fy")), None)
        f = _us_fields({k: (flows[k].get(end) or {}).get("value") for k in US_FLOW},
                       {k: (inst[k].get(end) or {}).get("value") for k in US_INST})
        annual.append({"label": f"FY {fy or end[:4]}", "kind": "FY", "doc": "10-K", "end": end,
                       "start": next((p.get("start") for p in pts if p.get("start")), None), "versao": 1,
                       "available_at": min(p["first_filed"] for p in pts), "escala": "UNIDADE", **f})
    ltm = None
    if annual:
        fy_end = annual[-1]["end"]
        got = {k: us_ltm(gaap, c, fy_end) for k, c in US_FLOW.items()}
        found = [g for g in got.values() if g]
        if found:
            end = max(g[1] for g in found)
            flow = {k: (g[0] if g and g[1] == end else None) for k, g in got.items()}
            bal = {k: (inst[k].get(end) or {}).get("value") for k in US_INST}
            ltm = {"label": f"LTM {end[5:7]}/{end[2:4]}", "kind": "LTM", "doc": "10-Q", "end": end, "versao": 1,
                   "available_at": min(g[2] for g in found if g[1] == end), "escala": "UNIDADE", **_us_fields(flow, bal),
                   "bridge": f"10-Q {end} (acumulado no ano fiscal) + {annual[-1]['label']} − mesmo período do ano anterior"}
    dei = (((facts.get("facts") or {}).get("dei") or {}).get("EntityCommonStockSharesOutstanding") or {}).get("units", {}).get("shares") or []
    if asof:
        dei = [p for p in dei if p.get("filed") and p["filed"][:10] <= asof]
    shares = None
    if dei:
        p = max(dei, key=lambda x: (x.get("end") or "", x.get("filed") or ""))
        shares = {"shares": float(p["val"]), "dt_refer": p.get("end"), "doc": p.get("form"),
                  "source": f"SEC dei:EntityCommonStockSharesOutstanding ({p.get('form')} {p.get('end')})"}
    sic = sector = None
    try:
        prof = edgar.profile(cik)
        sic, sector = prof.get("sic"), prof.get("sector")
    except Exception:
        pass
    sic_i = int(sic) if str(sic or "").isdigit() else None
    fin = sic_i is not None and 6000 <= sic_i <= 6499
    filings = [{"label": p["label"], "doc": p["doc"], "dt_refer": p["end"], "versao": 1, "available_at": p.get("available_at"),
                "escala": "UNIDADE"} for p in annual + ([ltm] if ltm else [])]
    # FCFF or RIM. Today: SIC 6000–6499. As of a date: SEC's submissions file carries only today's SIC (no dated
    # one in the stored data), so the statements filed by asof decide, or nothing does (classify_asof).
    today = {"financial": fin, "sector": sector, "reason": f"SIC {sic} ({sector})" if fin else None,
             "source": f"SIC de hoje: {sic or '—'} ({sector or '—'})"}
    if asof:
        last = annual[-1] if annual else None
        cls = classify_asof(None, us_evidence(gaap, last["end"] if last else None), last)
        financial, sector_out, reason = cls["financial"], None, (cls["source"] if cls["financial"] else None)
    else:
        cls = {"basis": "current", "financial": fin, "date": None, "sector": sector, "source": today["source"]}
        financial, sector_out, reason = fin, sector, today["reason"]
    return {"ticker": t, "market": "US", "name": row.get("name"), "sector": sector_out, "currency": "USD", "id": f"CIK {cik}",
            "financial": financial, "financial_reason": reason, "classification": cls, "label_today": today if asof else None,
            "annual": annual, "ltm": ltm, "shares": shares, "filings": filings,
            "units": msg("Valores em US$ (XBRL em unidades).", "Values in US$ (XBRL in units)."),
            "sources": ["SEC EDGAR XBRL companyfacts", "SEC dei (ações em circulação)"], "notes": [], "errors": {}}


def build_base(ticker: str, hist: int = HIST_YEARS, asof: str | None = None) -> dict:
    from . import markets
    t = ticker.upper()
    r = markets.route(t)
    if r is not None and r.market != "US":
        raise ValueError(f"{t}: DCF cobre ações brasileiras e americanas / {t}: DCF covers Brazilian and US stocks")
    base = _us_base(t, r, hist, asof) if r else _br_base(t, hist, asof)
    derive(base["annual"], base.get("ltm"))
    last = base["ltm"] or (base["annual"][-1] if base["annual"] else None)
    keys = ("gross_debt", "cash", "leases", "net_debt", "minorities", "nonop", "equity", "nwc", "loans")
    base["balance"] = {"label": last["label"], "date": last["end"], "available_at": last.get("available_at"),
                       **{k: last.get(k) for k in keys}} if last else {}
    base.update(asof=asof, hist=hist, built_at=now_iso())
    return base


def _cached_base(ticker: str, hist: int, asof: str | None, force: bool) -> dict:
    key = f"dcf:base:v4:{ticker.upper()}:{hist}:{asof or ''}"  # v4: classification as of the date (no label of today)
    hit = store.kv_get(key)
    if hit and not force:
        c = json.loads(hit)
        if time.time() - c["epoch"] < (TTL if c["data"]["annual"] else 300):
            return c["data"]
    data = build_base(ticker, hist, asof)
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}, ensure_ascii=False, default=str))
    return data


def event_factor(events: list[tuple[str, float]], since: str, until: str | None = None) -> float:
    """Product of share-event factors (new shares per old) with last cum date >= since (and < until)."""
    return float(math.prod(k for d, k in events or [] if d >= since and (until is None or d < until) and k))


def as_traded(close: float, day: str, source: str | None, events: list[tuple[str, float]] | None,
              known: str | None = None) -> tuple[float | None, float, str | None]:
    """brapi restates every close to current-share units; as of a date the price must be the one traded that day,
    in the units of the share count filed then: close × the factors of the events whose last cum date is on or after
    the bar (pitshares' rule). `known` is the day the bar was fetched (price_bar.ingested_at): the close carries only
    the events that had taken effect by then, so an event with a last cum date on or after it is left out — a bar
    kept from an older download (free brapi plan: only the last three months are refreshed) is not restated for a
    split that came later, and neither is any bar for a split brapi lists ahead of its date. Raw COTAHIST closes
    stay. A restated close × factors above RAW_PRICE_MAX means brapi adjusted for an event its list lacks: no usable
    price. Returns (price, factor, problem)."""
    from .sources import cotahist
    if source == cotahist.SOURCE:
        return close, 1.0, None
    if events is None:
        return None, 1.0, "eventos de ações (desdobramentos/grupamentos) indisponíveis: unidade do preço não verificável / share events (splits/reverse splits) unavailable: price unit cannot be verified"
    f = event_factor(events, day, known)
    if close * f > RAW_PRICE_MAX:
        return None, f, f"preço {close:.2f} × eventos {f:g} acima de R$ {RAW_PRICE_MAX:.0f}: ajuste da brapi com evento não listado / price {close:.2f} × events {f:g} above R$ {RAW_PRICE_MAX:.0f}: brapi adjustment with an unlisted event"
    return close * f, f, None


def _share_events(ticker: str) -> tuple[list[tuple[str, float]] | None, list[dict]]:
    """Splits, reverse splits and bonus shares of a Brazilian ticker (brapi, cached 12 h): (last cum date, factor)
    pairs — None when unavailable — and the same events as {date, type, factor} for display."""
    from . import stats_api
    from .sources import brapi
    try:
        items = stats_api.h_events({}, ticker)["items"]
        evs = brapi.share_events(items)
    except Exception:
        return None, []
    keep = set(evs)
    detail = [{"date": e["date"], "type": e.get("label"), "factor": float(e["factor"])} for e in items
              if e.get("date") and e.get("factor") and (e["date"], float(e["factor"])) in keep]
    return evs, sorted(detail, key=lambda x: x["date"])


def events_between(detail: list[dict], since: str, until: str | None = None) -> list[dict]:
    """The displayed events event_factor multiplies: last cum date >= since (and < until)."""
    return [e for e in detail or [] if e["date"] >= since and (until is None or e["date"] < until)]


def _price(ticker: str, asof: str | None) -> dict:
    """Last price (and market cap when the quote has one); with asof, the close on or before that day, in the units
    it traded at (Brazil: brapi's restated close × later share events; see as_traded)."""
    from . import app, markets
    t = ticker.upper()
    key = f"dcf:px:v3:{t}:{asof or ''}"
    hit = store.kv_get(key)
    if hit:
        c = json.loads(hit)
        if time.time() - c["epoch"] < PX_TTL:
            return c["data"]
    r = markets.route(t)
    if asof or r:
        p = markets.prices(r) if r else app.h_prices({}, t)
        bars = [b for b in p["bars"] if b.get("close") is not None and (not asof or b["date"] <= asof)]
        if not bars:
            raise LookupError("sem preço / no price")
        b = bars[-1]
        data = {"price": b["close"], "date": b["date"], "source": b.get("source"), "market_cap": None}
        if asof and not r:  # Brazil as of a date: back to as-traded units
            events, detail = _share_events(t)
            # COTAHIST bars restated to current shares (app.h_prices, cotahist_units "current") keep the as-traded
            # close in close_raw; older payloads and brapi bars carry only close.
            raw = b.get("close_raw")
            known = str(b.get("ingested_at") or "")[:10] or None   # the day this bar was fetched (None: unknown)
            price, f, problem = as_traded(raw if raw is not None else b["close"], b["date"], b.get("source"), events, known)
            if problem:
                raise LookupError(problem)
            # events / events_detail stay internal (calc pops them): they convert the share count;
            # events_used are the ones this price was multiplied by (shown in pit.components.price)
            data.update(price=price, events=events, events_detail=detail, as_traded=True, units=f"como negociado em {b['date']}",
                        events_used=[] if raw is not None or f == 1 else events_between(detail, b["date"], known))
        elif asof and r is not None and r.market == "US":
            # US closes are stored as traded. The splits that took effect up to this bar (ex-date, new shares per
            # old) put a cover-page share count of an earlier day in this close's shares (_us_shares_asof); a split
            # after the bar is never read. split_adj = product of the splits after a bar (markets.prices).
            splits = []
            for prev, cur in zip(bars, bars[1:]):
                a, c = prev.get("split_adj") or 1.0, cur.get("split_adj") or 1.0
                if c and abs(a / c - 1) > 1e-9:
                    splits.append([cur["date"], a / c])
            data.update(splits=splits, first_bar=bars[0]["date"], as_traded=True, units=f"como negociado em {b['date']}")
    else:
        q = (app.h_security({}, t).get("quote") or {})
        if q.get("price") is None:
            raise LookupError("cotação indisponível / quote unavailable")
        data = {"price": q["price"], "date": str(q.get("time") or "")[:10] or None, "source": q.get("source"),
                "market_cap": q.get("market_cap"), "stale": q.get("stale", False)}
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
    return data


# ------------------------------------------------------------------ assumptions

def parse_assumptions(q: dict) -> dict:
    """Assumptions from a JSON object (a=…, or the saved case) overlaid with flat query params."""
    a = {}
    if q.get("a"):
        try:
            a = json.loads(q["a"]) if isinstance(q["a"], str) else q["a"]
        except json.JSONDecodeError as e:
            raise ValueError(f"a= não é JSON válido: {e} / a= is not valid JSON: {e}")
        if not isinstance(a, dict):
            raise ValueError("a= deve ser um objeto JSON / a= must be a JSON object")
    out = {k: v for k, v in a.items() if k not in ("drivers", "wacc_inputs", "shifts")}
    out["drivers"] = dict(a.get("drivers") or {})
    for k in DRIVERS + FIN_DRIVERS:
        if k in out:
            out["drivers"][k] = out.pop(k)
    out["wacc_inputs"] = dict(a.get("wacc_inputs") or {})
    out["shifts"] = {s: dict(v or {}) for s, v in (a.get("shifts") or {}).items()}
    for k in DRIVERS + FIN_DRIVERS:
        if q.get(k) not in (None, ""):
            out["drivers"][k] = q[k]
    for k in SCALARS + ("years", "grid_w", "grid_g", "grid_x"):
        if q.get(k) not in (None, ""):
            out[k] = q[k]
    for k in WACC_KEYS:
        if q.get(f"w_{k}") not in (None, ""):
            out["wacc_inputs"][k] = q[f"w_{k}"]
    for s in ("bear", "bull"):
        for k in SHIFT_KEYS["fcff"] + SHIFT_KEYS["rim"]:
            if q.get(f"{s}_{k}") not in (None, ""):
                out["shifts"].setdefault(s, {})[k] = q[f"{s}_{k}"]
    for k in ("tv", "scenario", "base", "model", "mid", "asof", "mode"):
        if q.get(k) not in (None, ""):
            out[k] = q[k]
    # validate early (400 instead of a half-built answer)
    for k in SCALARS + ("years", "grid_w", "grid_g", "grid_x"):
        _num(out.get(k))
    for k in WACC_KEYS:
        _num(out["wacc_inputs"].get(k))
    for k in ("price", "shares", "exit"):  # C08: a typed 0 is not "unknown" — leave the field empty for that
        v = _num(out.get(k))
        if v is not None and v <= 0:
            raise ValueError(f"{k} deve ser > 0 (deixe em branco para usar o dado da fonte) / {k} must be > 0 (leave blank to use the source data)")
    if (out.get("tv") or "gordon") not in ("gordon", "exit"):
        raise ValueError("tv deve ser gordon ou exit / tv must be gordon or exit")
    if (out.get("scenario") or "base") not in ("bear", "base", "bull"):
        raise ValueError("scenario deve ser bear, base ou bull / scenario must be bear, base or bull")
    if (out.get("base") or "ltm") not in ("fy", "ltm"):
        raise ValueError("base deve ser fy ou ltm / base must be fy or ltm")
    if (out.get("model") or "auto") not in ("auto", "fcff", "rim"):
        raise ValueError("model deve ser fcff ou rim / model must be fcff or rim")
    if out.get("asof"):
        date.fromisoformat(str(out["asof"]))
    if (out.get("mode") or "historical") not in PIT_MODES:
        raise ValueError("mode deve ser historical ou hybrid / mode must be historical or hybrid")
    return out


def _years(A: dict) -> int:
    n = _num(A.get("years"))
    n = int(n) if n is not None else DEFAULT_YEARS
    if not YEARS_RANGE[0] <= n <= YEARS_RANGE[1]:
        raise ValueError(f"years deve estar entre {YEARS_RANGE[0]} e {YEARS_RANGE[1]} / years must be between {YEARS_RANGE[0]} and {YEARS_RANGE[1]}")
    return n


def _shifts(A: dict, model: str) -> dict:
    out = {"base": {}}
    for s in ("bear", "bull"):
        merged = dict(DEFAULT_SHIFTS[model][s])
        for k, v in ((A.get("shifts") or {}).get(s) or {}).items():
            if k not in SHIFT_KEYS[model]:
                continue  # a case saved for the other model keeps its keys; they do not apply here
            x = _num(v)
            if x is None:
                merged.pop(k, None)
            else:
                merged[k] = x
        out[s] = merged
    return out


def _scalar(A: dict, key: str, default, source, when=None, note=None) -> dict:
    v = _num(A.get(key))
    return {"value": v if v is not None else default, "default": default, "source": source, "date": when, "note": note,
            "edited": v is not None}


def _pct_out(d: dict) -> dict:
    return {k: (v * 100 if k in PCT and isinstance(v, (int, float)) else v) for k, v in d.items()}


def _label(end: date, fiscal_dec: bool) -> str:
    return f"{end.year}E" if fiscal_dec else f"{end.month:02d}/{str(end.year)[2:]}E"


def _wacc_summary(wres: dict | None) -> dict | None:
    if not wres:
        return None
    res, inp = wres.get("result") or {}, wres.get("inputs") or {}
    return {**{k: res.get(k) for k in ("wacc", "ke", "kd_after_tax", "we", "wd", "wacc_real", "ke_real")},
            "inputs": {k: {x: inp[k].get(x) for x in ("value", "default", "source", "edited", "date", "note", "basis", "hybrid")}
                       for k in inp},
            "missing": wres.get("missing") or [], "financial": wres.get("financial"), "debt_basis": wres.get("debt_basis"),
            "asof": wres.get("asof"), "mode": wres.get("mode"), "coverage": wres.get("coverage")}


# ------------------------------------------------------------------ evaluation (offline: base + WACC + price in)

def evaluate(base: dict, A: dict, wres: dict | None = None, px: dict | None = None, today: date | None = None) -> dict:
    """Full model output from a base (history), the WACC module's answer and a price. No I/O."""
    choice = A.get("model") or "auto"
    model = choice if choice != "auto" else ("rim" if base.get("financial") else "fcff")
    if base.get("financial"):
        reason = msg(f"Instituição financeira ({base.get('financial_reason')}): captação é matéria-prima, não estrutura de capital, "
                     "e capex/capital de giro não se separam da operação — FCFF e WACC não se aplicam. Usado lucro residual "
                     "(ROE − Ke sobre o patrimônio) e DDM de Gordon, descontados ao custo do capital próprio (Ke).",
                     f"Financial institution ({base.get('financial_reason')}): funding is raw material, not capital structure, and "
                     "capex/working capital cannot be split from operations — FCFF and WACC do not apply. Residual income "
                     "(ROE − Ke on book equity) and a Gordon DDM are used, discounted at the cost of equity (Ke).")
    else:
        why = base.get("sector") or ((base.get("classification") or {}).get("source") if base.get("asof") else None) or "—"
        reason = msg(f"Empresa não financeira ({why}): fluxo de caixa livre da firma (FCFF) descontado ao WACC.",
                     f"Non-financial company ({why}): free cash flow to the firm (FCFF) discounted at the WACC.")
    today = today or (date.fromisoformat(A["asof"]) if A.get("asof") else date.today())
    out = _eval_rim(base, A, wres, px, today) if model == "rim" else _eval_fcff(base, A, wres, px, today)
    if choice != "auto" and base.get("financial") is not None and (model == "rim") != bool(base.get("financial")):
        out["warnings"].insert(0, msg(f"Modelo {model.upper()} forçado (o automático seria {'RIM' if base.get('financial') else 'FCFF'}).",
                                      f"{model.upper()} model forced (automatic would be {'RIM' if base.get('financial') else 'FCFF'})."))
    hist = [_pct_out({k: v for k, v in p.items() if k not in ("bank_layout", "layout")}) for p in base["annual"] + ([base["ltm"]] if base.get("ltm") else [])]
    return {"ticker": base["ticker"], "market": base["market"], "name": base.get("name"), "sector": base.get("sector"),
            "currency": base.get("currency"), "model": model, "model_reason": reason, "financial": bool(base.get("financial")),
            "history": hist, **out, "wacc": _wacc_summary(wres),
            "basis": {"filings": base.get("filings") or [], "units": base.get("units"), "sources": base.get("sources") or [],
                      "balance": base.get("balance"), "shares": base.get("shares"), "valuation_date": today.isoformat(),
                      "price": px, "asof": base.get("asof"), "id": base.get("id")},
            "errors": {**(base.get("errors") or {}), **(A.get("_errors") or {})},
            "built_at": base.get("built_at"), "computed_at": now_iso()}


ZERO_ASSUMED = "zero assumido (não reportado)"


def _assumed_zero(x: dict, reported) -> dict:
    """A scalar whose filing value is absent: 0 is used, and said (C08)."""
    if reported is not None or x.get("edited"):
        return x
    return {**x, "date": None, "note": ZERO_ASSUMED, "assumed_zero": True}


def _common_scalars(base: dict, A: dict, px: dict | None, notes: list) -> dict:
    bal, sh = base.get("balance") or {}, base.get("shares") or {}
    when = bal.get("date")
    debt_src = ("dívida bruta (empréstimos, debêntures e arrendamentos) − caixa e aplicações" if base["market"] == "BR"
                else "dívida (LongTermDebt + atual + commercial paper) − caixa e títulos de curto prazo")
    shares, note = sh.get("shares"), None
    # As of a date the unit of a filed count is settled by _br_shares_asof with data of the date; today's market cap
    # (a hybrid price carries one) checks only a count that is itself today's.
    if base["market"] == "BR" and shares and (not base.get("asof") or sh.get("hybrid")):
        k, note = share_scale(shares, (px or {}).get("market_cap"), (px or {}).get("price"))
        shares *= k
        if note:
            notes.append(msg(f"Ações: {note}.", "Shares: CVM capital composition reported in thousands for this company "
                                                "(checked against market cap ÷ price): ×1,000."))
    return {
        "net_debt": _scalar(A, "net_debt", bal.get("net_debt"), f"{bal.get('label') or '—'}: {debt_src}", when),
        # Not reported in the filings: 0 is assumed, marked (assumed_zero, note) and shown in pit.components as a
        # convention — never a silent zero (C08). A reported value (0 included) is the filing's.
        "minorities": _assumed_zero(_scalar(A, "minorities", bal.get("minorities") or 0.0,
                                            "participação de não controladores (valor contábil)", when), bal.get("minorities")),
        "nonop": _assumed_zero(_scalar(A, "nonop", bal.get("nonop") or 0.0,
                                       "aplicações financeiras de longo prazo (caixa não operacional)" if base["market"] == "BR"
                                       else "títulos negociáveis de longo prazo (caixa não operacional)", when), bal.get("nonop")),
        "shares": _shares_scalar(A, shares, sh, note),
        "price": _scalar(A, "price", (px or {}).get("price"), (px or {}).get("source") or "indisponível", (px or {}).get("date")),
    }


def _shares_scalar(A: dict, shares, sh: dict, note) -> dict:
    """The share count input. A count whose unit could not be checked as of the date (thousands? pre-split?) is not
    used: no per-share value, no market cap, no EV/EBITDA default from it — the field asks for the user's number and
    shows the filed one in `filed`."""
    if sh.get("scale_status") != "unverified":
        return _scalar(A, "shares", shares, sh.get("source") or "indisponível", sh.get("dt_refer"), note)
    x = _scalar(A, "shares", None, sh.get("source") or "indisponível", sh.get("dt_refer"),
                "unidade da contagem não verificada na data: informe o número de ações")
    return {**x, "unverified": True, "filed": shares}


def _g_default(base: dict, wres: dict | None) -> tuple[float, str]:
    infl = (((wres or {}).get("inputs") or {}).get("infl") or {}).get("value")
    if infl is not None and 0 <= infl <= 15:
        return infl, "inflação implícita de 10 anos (crescimento real zero na perpetuidade)"
    return FALLBACK_G[base["market"]], "convencional (inflação implícita indisponível)"


def _statutory(market: str, day: date) -> tuple[float, str, str | None]:
    """Statutory tax as known on the valuation date (US: 35% before the TCJA's enactment) — wacc.statutory_tax."""
    from . import wacc
    return wacc.statutory_tax(market, day.isoformat())


def _grid_steps(center: float, step: float, k: int = 2) -> list[float]:
    return [center + step * i for i in range(-k, k + 1)]


def _eval_fcff(base: dict, A: dict, wres: dict | None, px: dict | None, today: date) -> dict:
    notes, warnings, missing = [], [], []
    market = base["market"]
    ann, ltm = base["annual"], base.get("ltm")
    n = _years(A)
    use_ltm = (A.get("base") or "ltm") == "ltm" and ltm is not None
    b0 = ltm if use_ltm else (ann[-1] if ann else None)
    if not b0 or not b0.get("revenue") or b0["revenue"] <= 0:
        raise LookupError("sem receita histórica para projetar (DFP/10-K sem a conta de receita) / no historical revenue to project from (DFP/10-K has no revenue line)")
    recent = ann[-MED_YEARS:]
    med = {"growth": median(p.get("growth") for p in recent), "margin": median(p.get("margin") for p in recent),
           "da": median(p.get("da_pct") for p in recent), "capex": median(p.get("capex_pct") for p in recent),
           "nwc": median(p.get("nwc_pct") for p in recent), "tax": median(p.get("tax_rate") for p in recent)}
    med_pct = {k: (v * 100 if v is not None else None) for k, v in med.items()}
    k_years = len(recent)
    g_def, g_src = _g_default(base, wres)
    g_in = _scalar(A, "g", g_def, g_src)
    g = g_in["value"]
    defaults: dict[str, tuple[list | None, str]] = {}
    gr0 = _clamp(med_pct["growth"], *GROWTH_CLAMP)
    if gr0 is None:
        defaults["growth"] = (fade(g, g, n), "sem histórico de crescimento: g terminal")
    else:
        defaults["growth"] = (fade(gr0, g, n), f"mediana de {k_years} anos ({med_pct['growth']:.1f}%"
                              + (f", limitada a {gr0:.1f}%" if gr0 != med_pct["growth"] else "") + f") → g terminal ({g:.1f}%)")
    defaults["margin"] = ([med_pct["margin"]] * n, f"mediana de {k_years} anos") if med_pct["margin"] is not None else (None, "indisponível")
    if med_pct["da"] is not None:
        defaults["da"] = ([med_pct["da"]] * n, f"mediana de {k_years} anos")
    else:
        defaults["da"] = ([0.0] * n, "D&A indisponível no fluxo de caixa: 0 (informe)")
        notes.append(msg("D&A não encontrado na DFC (método direto?): usado 0% — informe a premissa.",
                         "D&A not found in the cash-flow statement (direct method?): 0% used — enter the driver."))
    if med_pct["capex"] is not None:
        defaults["capex"] = ([med_pct["capex"]] * n, f"mediana de {k_years} anos")
    else:
        defaults["capex"] = (list(defaults["da"][0]), "capex indisponível: igual ao D&A (manutenção)")
        notes.append(msg("Capex não encontrado: assumido igual ao D&A.", "Capex not found: assumed equal to D&A."))
    defaults["nwc"] = (([med_pct["nwc"]] * n, f"mediana de {k_years} anos") if med_pct["nwc"] is not None
                       else ([0.0] * n, "capital de giro indisponível: 0"))
    defaults["tax"] = (([med_pct["tax"]] * n, f"alíquota efetiva, mediana de {k_years} anos") if med_pct["tax"] is not None
                       else ([_statutory(market, today)[0]] * n, f"alíquota nominal (efetiva indisponível): {_statutory(market, today)[1]}"))
    drivers = {}
    for k in DRIVERS:
        d, src = defaults[k]
        vals, edited = resolve_path((A.get("drivers") or {}).get(k), n, d)
        if vals is None:
            missing.append(k)
        drivers[k] = {"values": vals, "default": d, "median": med_pct[k], "source": src, "edited": edited}
    sc = _common_scalars(base, A, px, notes)
    w_def = ((wres or {}).get("result") or {}).get("wacc")
    w_in = _scalar(A, "wacc", w_def, "WACC (CAPM + Kd após IR, pesos de mercado)" if w_def is not None else "indisponível")
    # Market multiples (for the exit default and the comparison).
    ref = ltm or ann[-1]
    price, shares = sc["price"]["value"], sc["shares"]["value"]
    mcap = price * shares if price and shares else None
    nd, mino, nonop = sc["net_debt"]["value"], sc["minorities"]["value"], sc["nonop"]["value"]
    ev_mkt = mcap + nd + (mino or 0) - (nonop or 0) if mcap is not None and nd is not None else None
    mkt_ev_ebitda = _div(ev_mkt, ref.get("ebitda")) if (ref.get("ebitda") or 0) > 0 else None
    if mkt_ev_ebitda is not None and 2 <= mkt_ev_ebitda <= 30:
        x_def, x_src = mkt_ev_ebitda, (f"EV/EBITDA em {A['asof']} ({ref['label']}) pelo preço dessa data" if A.get("asof")
                                       else f"EV/EBITDA atual ({ref['label']}) pelo preço de mercado")
    else:
        x_def, x_src = FALLBACK_EXIT, "convencional (múltiplo atual indisponível ou fora de 2–30x)"
    x_in = _scalar(A, "exit", x_def, x_src)
    sc.update(g=g_in, exit=x_in, wacc=w_in)
    for k in ("wacc", "net_debt", "shares", "price"):
        if sc[k]["value"] is None:
            missing.append(k)
    method = A.get("tv") or "gordon"
    mid = _flag(A.get("mid"), True)
    scen = A.get("scenario") or "base"
    shifts = _shifts(A, "fcff")
    base_end = date.fromisoformat(b0["end"])
    timing, ends = date_timing(base_end, n, today)
    fiscal_dec = base_end.month == 12 and not use_ltm
    labels = [_label(e, fiscal_dec) for e in ends]
    ctx = {"rev0": b0["revenue"], "nwc0": b0.get("nwc"), "timing": timing, "net_debt": nd, "minorities": mino,
           "nonop": nonop, "shares": shares, "price": price, "mid": mid}

    def run(drv_pct, w, gg, x, meth, shift=None):
        return _fcff_run(ctx, n, drv_pct, w, gg, x, meth, shift)

    result = dict(drivers=drivers, inputs=sc, medians=med_pct, notes=notes, warnings=warnings, missing=missing,
                  settings={"years": n, "base": "ltm" if use_ltm else "fy", "tv": method, "mid": mid, "scenario": scen,
                            "model": "fcff", "base_label": b0["label"], "base_end": b0["end"]},
                  shifts=shifts, projection=[], valuation=None, scenarios={}, sensitivity={}, reverse={})
    if any(drivers[k]["values"] is None for k in DRIVERS) or w_in["value"] is None:
        warnings.append(msg("Faltam premissas para avaliar: " + ", ".join(missing) + ".",
                            "Missing inputs to value the company: " + ", ".join(missing) + "."))
        return result
    dv = {k: drivers[k]["values"] for k in DRIVERS}
    W, X = w_in["value"], x_in["value"]
    main = run(dv, W, g, X, method, shifts[scen])
    rows = main["rows"]
    result["projection"] = [_pct_out({**r, "label": lab, "end": e.isoformat()}) for r, lab, e in zip(rows, labels, ends)]
    result["drivers_used"] = main["drivers"]
    ni_ref = ref.get("ni")
    val = {k: main.get(k) for k in ("sum_pv", "tv", "pv_tv", "ev", "tv_pct", "tv_gordon", "tv_exit", "gordon_implied_exit",
                                    "exit_implied_g", "equity", "per_share", "upside")}
    val.update(wacc=main["wacc"], g=main["g"], exit=main["exit"], method=method, net_debt=nd, minorities=mino, nonop=nonop,
               shares=shares, price=price, market_cap=mcap, ev_market=ev_mkt, ref_label=ref["label"],
               ebitda_ref=ref.get("ebitda"), ni_ref=ni_ref,
               implied_ev_ebitda=_div(main["ev"], ref.get("ebitda")) if (ref.get("ebitda") or 0) > 0 else None,
               implied_ev_ebitda_fwd=_div(main["ev"], rows[0]["ebitda"]) if rows[0]["ebitda"] > 0 else None,
               implied_pe=_div(main["equity"], ni_ref) if ni_ref and ni_ref > 0 else None,
               market_ev_ebitda=mkt_ev_ebitda, market_pe=_div(mcap, ni_ref) if ni_ref and ni_ref > 0 and mcap else None)
    if val["exit_implied_g"] is not None:
        val["exit_implied_g"] *= 100
    if val["tv_pct"] is not None:
        val["tv_pct"] *= 100
    if val["upside"] is not None:
        val["upside"] *= 100
    result["valuation"] = val
    # Warnings.
    if main["tv_pct"] is not None and main["tv_pct"] > TV_WARN:
        warnings.append(msg(f"Valor terminal = {main['tv_pct']:.0%} do EV (acima de {TV_WARN:.0%}): o resultado depende mais da "
                            "perpetuidade do que dos anos projetados.",
                            f"Terminal value = {main['tv_pct']:.0%} of EV (above {TV_WARN:.0%}): the result rests on the "
                            "perpetuity more than on the explicit years."))
    if method == "gordon" and main["wacc"] <= main["g"]:
        warnings.append(msg("WACC ≤ g: perpetuidade de Gordon indefinida.", "WACC ≤ g: Gordon perpetuity undefined."))
    rf = ((((wres or {}).get("inputs") or {}).get("rf")) or {}).get("value")
    if rf is not None and main["g"] > rf:
        warnings.append(msg(f"g ({main['g']:.1f}%) acima da taxa livre de risco ({rf:.1f}%).",
                            f"g ({main['g']:.1f}%) above the risk-free rate ({rf:.1f}%)."))
    if method == "gordon" and rows[-1]["fcff"] <= 0:
        warnings.append(msg("FCFF do último ano ≤ 0: a perpetuidade é negativa.", "Final-year FCFF ≤ 0: the perpetuity is negative."))
    if main["equity"] is not None and main["equity"] <= 0:
        warnings.append(msg("Valor do patrimônio ≤ 0 com estas premissas.", "Equity value ≤ 0 under these assumptions."))
    if (today - date.fromisoformat(ann[-1]["end"])).days > 548:
        warnings.append(msg(f"Último exercício ({ann[-1]['label']}) tem mais de 18 meses.", f"Latest fiscal year ({ann[-1]['label']}) is over 18 months old."))
    over = [lab for lab, (fr, _, _) in zip(labels, timing) if fr == 0]
    if over:
        warnings.append(msg(f"{', '.join(over)}: período já encerrado em {today.isoformat()} — não conta (use base LTM ou mais anos).",
                            f"{', '.join(over)}: period already over on {today.isoformat()} — not counted (use the LTM base or more years)."))
    stub = next(((lab, fr) for lab, (fr, _, _) in zip(labels, timing) if 0 < fr < 1), None)
    if stub:
        notes.append(msg(f"{stub[0]}: só {stub[1]:.0%} do período ainda por vir em {today.isoformat()} — conta essa fração do fluxo.",
                         f"{stub[0]}: only {stub[1]:.0%} of the period is still ahead on {today.isoformat()} — that fraction of the flow counts."))
    nwc0_pct = _div(b0.get("nwc"), b0["revenue"])
    if nwc0_pct is not None and abs(nwc0_pct * 100 - main["drivers"]["nwc"][0]) > 3:
        notes.append(msg(f"Capital de giro no ano-base = {nwc0_pct:.1%} da receita vs {main['drivers']['nwc'][0]:.1f}% projetado: "
                         f"o primeiro ano absorve a diferença (ΔNWC {rows[0]['dnwc'] / 1e6:,.0f} mi).".replace(",", "."),
                         f"Base-year working capital = {nwc0_pct:.1%} of revenue vs {main['drivers']['nwc'][0]:.1f}% projected: "
                         f"year 1 absorbs the difference (ΔNWC {rows[0]['dnwc'] / 1e6:,.0f} M)."))
    notes.append(msg("Valor por ação = patrimônio ÷ total de ações (todas as classes, sem tesouraria); minoritários a valor contábil.",
                     "Value per share = equity ÷ total shares (all classes, ex-treasury); minorities at book value."))
    if mid:
        notes.append(msg("Convenção de meio do ano: fluxos no meio do período; a perpetuidade de Gordon ganha (1+WACC)^0,5, o múltiplo de saída não.",
                         "Mid-year convention: flows mid-period; the Gordon perpetuity gains (1+WACC)^0.5, the exit multiple does not."))
    # Scenarios.
    for s in ("bear", "base", "bull"):
        r = run(dv, W, g, X, method, shifts[s])
        result["scenarios"][s] = {"per_share": r["per_share"], "upside": r["upside"] * 100 if r["upside"] is not None else None,
                                  "ev": r["ev"], "equity": r["equity"], "tv_pct": r["tv_pct"] * 100 if r["tv_pct"] is not None else None,
                                  "shift": shifts[s]}
    # Sensitivity (selected scenario's drivers).
    d_main, Wm, Gm, Xm = main["drivers"], main["wacc"], main["g"], main["exit"]
    sw, sg = _num(A.get("grid_w")) or 1.0, _num(A.get("grid_g")) or 0.5
    sx = _num(A.get("grid_x")) or (1.0 if (Xm or 0) >= 6 else 0.5)
    ws, gs = _grid_steps(Wm, sw), _grid_steps(Gm, sg)
    xs = [x for x in _grid_steps(Xm, sx) if x > 0] if Xm is not None else []
    wg, wx = _fcff_sensitivity(ctx, n, d_main, ws, gs, xs, Gm, Xm)
    result["sensitivity"] = {
        "wacc_g": {"rows": ws, "cols": gs, "row_key": "wacc", "col_key": "g", "method": "gordon", "values": wg},
        "wacc_exit": {"rows": ws, "cols": xs, "row_key": "wacc", "col_key": "exit", "method": "exit", "values": wx},
        "price": price,
    }
    # Reverse DCF.
    if price and shares:
        gx = _fcff_solve(ctx, n, d_main, Wm, Gm, Xm, method, price, "growth", -30.0, 60.0, 90)
        mx = _fcff_solve(ctx, n, d_main, Wm, Gm, Xm, method, price, "margin", -30.0, 80.0, 110)
        result["reverse"] = {"price": price,
                             "growth": {"value": gx, "range": [-30.0, 60.0], "hold": "margin"},
                             "margin": {"value": mx, "range": [-30.0, 80.0], "hold": "growth"}}
    return result


def _eval_rim(base: dict, A: dict, wres: dict | None, px: dict | None, today: date) -> dict:
    notes, warnings, missing = [], [], []
    ann, ltm = base["annual"], base.get("ltm")
    n = _years(A)
    recent = ann[-MED_YEARS:]
    med_roe = median(p.get("roe") for p in recent)
    med_pay = median(_clamp(p.get("payout"), 0.0, 1.0) for p in recent)
    k_years = len(recent)
    defaults = {
        "roe": ([med_roe * 100] * n, f"ROE sobre PL médio, mediana de {k_years} anos") if med_roe is not None else (None, "indisponível"),
        "payout": ([med_pay * 100] * n, f"dividendos + JCP + recompras pagos ÷ lucro, mediana de {k_years} anos") if med_pay is not None
        else ([50.0] * n, "convencional 50% (dividendos indisponíveis)"),
    }
    drivers = {}
    for k in FIN_DRIVERS:
        d, src = defaults[k]
        vals, edited = resolve_path((A.get("drivers") or {}).get(k), n, d)
        if vals is None:
            missing.append(k)
        drivers[k] = {"values": vals, "default": d, "median": (med_roe if k == "roe" else med_pay) * 100
                      if (med_roe if k == "roe" else med_pay) is not None else None, "source": src, "edited": edited}
    sc = {k: v for k, v in _common_scalars(base, A, px, notes).items() if k in ("shares", "price")}
    bal = base.get("balance") or {}
    sc["equity"] = _scalar(A, "equity", bal.get("equity"), f"{bal.get('label') or '—'}: patrimônio líquido dos controladores", bal.get("date"))
    ke_def = ((wres or {}).get("result") or {}).get("ke")
    sc["ke"] = _scalar(A, "ke", ke_def, "Ke = rf + β × ERP + CRP (CAPM, módulo WACC)" if ke_def is not None else "indisponível")
    g_def, g_src = _g_default(base, wres)
    sc["g"] = _scalar(A, "g", g_def, g_src)
    for k in ("ke", "equity", "shares", "price"):
        if sc[k]["value"] is None:
            missing.append(k)
    scen = A.get("scenario") or "base"
    shifts = _shifts(A, "rim")
    bv_end = date.fromisoformat(bal["date"]) if bal.get("date") else today
    ends = [_add_years(bv_end, i) for i in range(1, n + 1)]
    labels = [_label(e, bv_end.month == 12) for e in ends]
    result = dict(drivers=drivers, inputs=sc, medians={"roe": drivers["roe"]["median"], "payout": drivers["payout"]["median"]},
                  notes=notes, warnings=warnings, missing=missing,
                  settings={"years": n, "base": "balance", "tv": "gordon", "mid": False, "scenario": scen, "model": "rim",
                            "base_label": bal.get("label"), "base_end": bal.get("date")},
                  shifts=shifts, projection=[], valuation=None, scenarios={}, sensitivity={}, reverse={})
    if any(drivers[k]["values"] is None for k in FIN_DRIVERS) or sc["ke"]["value"] is None or sc["equity"]["value"] is None:
        warnings.append(msg("Faltam premissas para avaliar: " + ", ".join(missing) + ".",
                            "Missing inputs to value the company: " + ", ".join(missing) + "."))
        return result
    bv0, shares, price = sc["equity"]["value"], sc["shares"]["value"], sc["price"]["value"]
    KE, G = sc["ke"]["value"], sc["g"]["value"]
    dv = {k: drivers[k]["values"] for k in FIN_DRIVERS}

    def run(drv_pct, ke, gg, shift=None):
        return _rim_run(bv0, shares, price, drv_pct, ke, gg, shift)

    main = run(dv, KE, G, shifts[scen])
    result["projection"] = [_pct_out({**r, "label": lab, "end": e.isoformat()}) for r, lab, e in zip(main["rows"], labels, ends)]
    result["drivers_used"] = main["drivers"]
    ref = ltm or ann[-1]
    ni_ref = ref.get("ni")
    mcap = price * shares if price and shares else None
    val = {"bv0": bv0, "sum_pv_ri": main["sum_pv_ri"], "tv": main["tv"], "pv_tv": main["pv_tv"], "value": main["value"],
           "equity": main["value"], "per_share": main["per_share"], "upside": main["upside"] * 100 if main["upside"] is not None else None,
           "tv_pct": main["tv_pct"] * 100 if main["tv_pct"] is not None else None, "ke": main["ke"], "g": main["g"],
           "sustainable_g": main["sustainable_g"] * 100, "ddm_d1": main["ddm"]["d1"], "ddm_value": main["ddm"]["value"],
           "ddm_per_share": main["ddm_per_share"],
           "ddm_upside": (main["ddm_per_share"] / price - 1) * 100 if main["ddm_per_share"] is not None and price else None,
           "shares": shares, "price": price, "market_cap": mcap, "ref_label": ref["label"], "ni_ref": ni_ref,
           "bvps": bv0 / shares if shares else None,
           "implied_pb": _div(main["value"], bv0) if bv0 and bv0 > 0 and main["value"] is not None else None,
           "implied_pe": _div(main["value"], ni_ref) if ni_ref and ni_ref > 0 and main["value"] is not None else None,
           "market_pb": _div(mcap, bv0) if mcap and bv0 and bv0 > 0 else None,
           "market_pe": _div(mcap, ni_ref) if mcap and ni_ref and ni_ref > 0 else None, "method": "rim"}
    result["valuation"] = val
    if main["tv_pct"] is not None and main["tv_pct"] > TV_WARN:
        warnings.append(msg(f"Valor terminal = {main['tv_pct']:.0%} do valor (acima de {TV_WARN:.0%}).",
                            f"Terminal value = {main['tv_pct']:.0%} of value (above {TV_WARN:.0%})."))
    if main["ke"] <= main["g"]:
        warnings.append(msg("Ke ≤ g: perpetuidade indefinida.", "Ke ≤ g: perpetuity undefined."))
    if abs(main["g"] - main["sustainable_g"] * 100) > 0.5:
        warnings.append(msg(f"g ({main['g']:.1f}%) difere do crescimento sustentável ROE × (1 − payout) = {main['sustainable_g']:.1%}: "
                            "lucro residual e DDM só coincidem quando são iguais.",
                            f"g ({main['g']:.1f}%) differs from sustainable growth ROE × (1 − payout) = {main['sustainable_g']:.1%}: "
                            "residual income and DDM only agree when they match."))
    notes.append(msg(f"Anos inteiros a partir do último balanço ({bal.get('label')}, {bal.get('date')}); fluxos no fim de cada ano.",
                     f"Whole years from the latest balance sheet ({bal.get('label')}, {bal.get('date')}); end-of-year flows."))
    notes.append(msg("DDM de Gordon: D1 = PL × ROE do ano 1 × payout do ano 1, crescendo a g para sempre. Payout = (dividendos + JCP "
                     "+ recompras pagos) ÷ lucro dos controladores, pelo fluxo de caixa.",
                     "Gordon DDM: D1 = book equity × year-1 ROE × year-1 payout, growing at g forever. Payout = (dividends + "
                     "buybacks paid) ÷ net income to shareholders, from the cash-flow statement."))
    for s in ("bear", "base", "bull"):
        r = run(dv, KE, G, shifts[s])
        result["scenarios"][s] = {"per_share": r["per_share"], "upside": r["upside"] * 100 if r["upside"] is not None else None,
                                  "value": r["value"], "ddm_per_share": r["ddm_per_share"], "shift": shifts[s]}
    d_main, Km, Gm = main["drivers"], main["ke"], main["g"]
    sk, sg = _num(A.get("grid_w")) or 1.0, _num(A.get("grid_g")) or 0.5
    ks, gs, rs = _grid_steps(Km, sk), _grid_steps(Gm, sg), _grid_steps(0.0, 2.0)
    roe_avg = statistics.fmean(d_main["roe"])
    ke_g, ke_roe = _rim_sensitivity(bv0, shares, price, d_main, ks, gs, rs, Gm)
    result["sensitivity"] = {
        "ke_g": {"rows": ks, "cols": gs, "row_key": "ke", "col_key": "g", "values": ke_g},
        "ke_roe": {"rows": ks, "cols": [roe_avg + r for r in rs], "row_key": "ke", "col_key": "roe", "values": ke_roe},
        "price": price,
    }
    if price and shares:
        roe_x = _rim_solve(bv0, shares, price, d_main, Km, Gm, n, -10.0, 60.0, 70)
        result["reverse"] = {"price": price, "roe": {"value": roe_x, "range": [-10.0, 60.0], "hold": "payout"}}
    return result


# ------------------------------------------------------------------ assemble (I/O)

def _comp(value, when, source, basis, **extra) -> dict:
    return {"value": value, "date": when, "source": source, "basis": basis, **extra}


def point_in_time(out: dict, base: dict, A: dict, wres: dict | None, asof: str | None, mode: str,
                  future: list | None = None, too_old: list | None = None) -> dict:
    """Value, date, source and basis (historical | current | convention | user | missing) of every input of the
    valuation, the mode actually used and the coverage. No I/O (docs/dcf-point-in-time.md)."""
    own = "historical" if asof else "current"
    rim = out.get("model") == "rim"
    sc = out.get("inputs") or {}
    comps: dict[str, dict] = {}
    fl = (base.get("filings") or [{}])[-1] if base.get("filings") else {}
    comps["filings"] = _comp(fl.get("label"), fl.get("available_at"), " · ".join(base.get("sources") or []) or None,
                             own if fl else "missing", period_end=fl.get("dt_refer"), doc=fl.get("doc"))
    bal = base.get("balance") or {}
    sh = base.get("shares") or {}
    px = (out.get("basis") or {}).get("price") or {}
    origin = {"net_debt": (bal.get("date"), False), "equity": (bal.get("date"), False),
              "shares": (sh.get("dt_refer"), bool(sh.get("hybrid"))), "price": (px.get("date"), bool(px.get("hybrid")))}
    scalars = ("equity", "shares", "price") if rim else ("net_debt", "shares", "price")
    for k in scalars:
        x = sc.get(k) or {}
        when, hyb = origin[k]
        basis = "user" if x.get("edited") else ("missing" if x.get("value") is None else ("current" if hyb else own))
        comps[k] = _comp(x.get("value"), None if x.get("edited") else when, "premissa do usuário" if x.get("edited") else x.get("source"),
                         basis, hybrid=hyb and not x.get("edited"),
                         available_at=bal.get("available_at") if k in ("net_debt", "equity") else None)
    if not rim:  # minorities / non-operating assets: the filing's value, a user assumption, or 0 assumed (C08)
        for k in ("minorities", "nonop"):
            x = sc.get(k)
            if not x:
                continue
            if x.get("edited"):
                comps[k] = _comp(x.get("value"), None, "premissa do usuário", "user")
            elif x.get("assumed_zero"):
                comps[k] = _comp(x.get("value"), None, x.get("source"), "convention", note=ZERO_ASSUMED)
            else:
                comps[k] = _comp(x.get("value"), bal.get("date"), x.get("source"), own, available_at=bal.get("available_at"))
    # Share events (date, type, factor) the as-traded conversion multiplied by: the price by those after its bar, the
    # filed count by those between its period end and the price's day — a suspicious brapi event shows here.
    comps["shares"]["events"] = list(sh.get("events_used") or [])
    if sh.get("scale_status"):  # Brazil as of a date: how the unit of the filed count was checked
        comps["shares"]["unit_check"] = {"status": sh.get("scale_status"), "basis": sh.get("scale_basis"), "pb": sh.get("pb_check"),
                                         "eps": sh.get("eps_check"), "filed": sh.get("shares_filed")}
    comps["price"]["events"] = list(px.get("events_used") or [])
    rate = "ke" if rim else "wacc"
    r = sc.get(rate) or {}
    w_inputs = (wres or {}).get("inputs") or {}
    parts = ("rf", "beta", "erp", "crp") if rim else ("rf", "beta", "erp", "crp", "kd", "tax", "e", "d", "infl")
    for k in parts:
        x = w_inputs.get(k)
        if x is not None:
            comps[k] = _comp(x.get("value"), x.get("date"), "premissa do usuário" if x.get("edited") else x.get("source"),
                             x.get("basis") or ("missing" if x.get("value") is None else own), hybrid=bool(x.get("hybrid")))
    comps[rate] = _comp(r.get("value"), None, "premissa do usuário" if r.get("edited") else r.get("source"),
                        "user" if r.get("edited") else ("missing" if r.get("value") is None else "derived"))
    # Terminal assumptions: g (implied inflation of the date, or a convention) and the exit multiple (EV/EBITDA at the
    # date's price, or a convention).
    g = sc.get("g") or {}
    infl = w_inputs.get("infl") or {}
    if g.get("edited"):
        comps["g"] = _comp(g.get("value"), None, "premissa do usuário", "user")
    elif str(g.get("source") or "").startswith("inflação implícita") and infl.get("value") is not None:
        comps["g"] = _comp(g.get("value"), infl.get("date"), g.get("source"), infl.get("basis") or own, hybrid=bool(infl.get("hybrid")))
    elif g:
        comps["g"] = _comp(g.get("value"), None, g.get("source"), "convention")
    x = sc.get("exit") or {}
    if x and not rim:
        if x.get("edited"):
            comps["exit"] = _comp(x.get("value"), None, "premissa do usuário", "user")
        elif "EV/EBITDA" in str(x.get("source") or ""):
            comps["exit"] = _comp(x.get("value"), px.get("date"), x.get("source"), "current" if px.get("hybrid") else own,
                                  hybrid=bool(px.get("hybrid")))
        else:
            comps["exit"] = _comp(x.get("value"), None, x.get("source"), "convention")
    missing = [k for k in scalars if comps[k]["value"] is None]
    unverified = []
    if sh.get("scale_status") == "unverified" and comps["shares"]["basis"] != "user":
        unverified.append("shares")  # the count's unit (units or thousands) could not be checked: it is not used
        missing.append("shares")
    gone = list(base.get("superseded") or []) if asof else []
    if gone:  # statements the market had on asof whose numbers are no longer in the data (restated later)
        missing.append("filings")
    # What decided FCFF vs RIM (classify_asof). As of a date it is an input like the others: dated evidence
    # ("asof": a register entry received by then; "statements": the as-of filings' own layout), the user's model=,
    # today's label only as a marked hybrid fallback — or missing, and then nothing is valued (calc).
    cl = base.get("classification") or {}
    forced = (A.get("model") or "auto") != "auto"
    undecided = bool(asof) and cl.get("basis") == "missing" and not forced
    if asof:
        if forced:
            comps["model"] = _comp(out.get("model"), None, "premissa do usuário (model=)", "user")
        elif undecided:
            comps["model"] = _comp(None, None, cl.get("source"), "missing")
            missing.append("model")
        elif cl.get("hybrid"):
            comps["model"] = _comp(out.get("model"), cl.get("date"), cl.get("source"), "current", hybrid=True)
        else:
            comps["model"] = _comp(out.get("model"), cl.get("date"), cl.get("source"), "historical", evidence=cl.get("basis"))
    classification = {"model": None if undecided else out.get("model"),
                      "financial": None if undecided else bool(base.get("financial")) if not forced else out.get("model") == "rim",
                      "basis": "user" if forced else cl.get("basis"),
                      "source": "premissa do usuário (model=)" if forced else cl.get("source"),
                      "date": None if forced else cl.get("date"), "sector": base.get("sector"),
                      "sector_basis": None if not base.get("sector") else "current" if (not asof or cl.get("hybrid")) else "asof"}
    if not r.get("edited"):  # the rate is built from its components: each required one must be covered
        if wres is None:
            missing.append(rate)
        else:
            missing += [k for k in ((wres.get("coverage") or {}).get("missing") or []) if k in parts]
    wcov = (wres or {}).get("coverage") or {}
    stale = [] if r.get("edited") else list(wcov.get("stale") or [])
    if asof and px.get("date") and not px.get("hybrid") and (date.fromisoformat(asof) - date.fromisoformat(px["date"][:10])).days > 10:
        stale.append("price")
    hybrid = [k for k, x in comps.items() if x.get("hybrid")]
    return {"asof": asof, "mode": ("hybrid" if hybrid else "historical") if asof else "current",
            "mode_requested": mode if asof else None, "valuation_date": (out.get("basis") or {}).get("valuation_date"),
            "coverage": "incomplete" if missing else "complete", "missing": list(dict.fromkeys(missing)), "hybrid": hybrid,
            "user": [k for k, x in comps.items() if x.get("basis") == "user"],
            "future_refused": list(future or []) + list(wcov.get("future_refused") or []),
            "too_old": list(too_old or []) + ([] if r.get("edited") else [k for k in wcov.get("too_old") or [] if k in parts]),
            "stale": stale, "unverified": unverified, "share_scale": sh.get("scale_status"),
            "unverified_reason": sh.get("unverified_reason") if unverified else None,
            "undated_excluded": list(base.get("undated_excluded") or []) if asof else [], "superseded": gone,
            "classification": classification, "components": comps}


def _pit_warnings(pit: dict) -> list[list[str]]:
    out = []
    if pit["mode"] == "hybrid":
        out.append(msg(f"Avaliação HÍBRIDA: {', '.join(pit['hybrid'])} com dados atuais, não de {pit['asof']} (cada um mostra a própria data).",
                       f"HYBRID valuation: {', '.join(pit['hybrid'])} use current data, not {pit['asof']} (each shows its own date)."))
    if pit["asof"] and "model" in pit["missing"]:
        why = (pit.get("classification") or {}).get("source") or "sem evidência na data"
        out.append(msg(f"Modelo não determinado em {pit['asof']}: {why}. A classificação de hoje não é usada numa avaliação "
                       "histórica. Escolha o modelo — FCFF (model=fcff) ou lucro residual (model=rim), fica marcado como premissa "
                       "sua — ou use o modo híbrido (classificação de hoje, marcada). Nenhum valor é calculado sem essa escolha.",
                       f"Model not determined on {pit['asof']}: {why}. Today's classification is not used in a historical "
                       "valuation. Choose the model — FCFF (model=fcff) or residual income (model=rim), labelled your assumption "
                       "— or use hybrid mode (today's classification, marked). No value is computed without that choice."))
    if pit["coverage"] == "incomplete":
        when = f"em {pit['asof']}" if pit["asof"] else "hoje"
        out.append(msg(f"Cobertura incompleta {when}: sem dado para {', '.join(pit['missing'])}"
                       + (" em ou antes da data — informe como premissa (fica marcada como sua) ou use o modo híbrido." if pit["asof"] else "."),
                       f"Incomplete coverage {'on ' + pit['asof'] if pit['asof'] else 'today'}: no data for {', '.join(pit['missing'])}"
                       + (" on or before that date — enter it as an assumption (labelled yours) or use hybrid mode." if pit["asof"] else ".")))
    if pit["too_old"]:
        out.append(msg(f"Sem valor recente em {pit['asof']}: {', '.join(pit['too_old'])} (último dado mais de {MAX_AGE_DAYS} dias antes).",
                       f"No recent value on {pit['asof']}: {', '.join(pit['too_old'])} (last data more than {MAX_AGE_DAYS} days before)."))
    if pit["unverified"] and pit.get("unverified_reason") == "price_missing":
        out.append(msg(f"Ações: sem preço em {pit['asof']}, a contagem da CVM não pôde ser posta nas unidades do preço nem conferida "
                       "(um preço atual no modo híbrido não serve para isso).",
                       f"Shares: no price on {pit['asof']}, so the CVM count could not be put in the price's units nor checked "
                       "(a current hybrid price cannot do that)."))
    elif pit["unverified"] and pit.get("unverified_reason") == "events_missing":
        out.append(msg(f"Ações: sem a lista de desdobramentos/grupamentos/bonificações, a contagem da CVM não pôde ser posta nas "
                       f"unidades do preço de {pit['asof']} — informe o número de ações.",
                       f"Shares: without the list of splits / reverse splits / bonus issues the CVM count could not be put in the "
                       f"units of the price of {pit['asof']} — enter the share count."))
    elif pit["unverified"] and pit.get("unverified_reason") == "unit_conflict":
        out.append(msg("Ações: as duas conferências da unidade da contagem da CVM discordam (preço × ações ÷ patrimônio vs lucro ÷ "
                       "lucro por ação do mesmo documento) — informe o número de ações.",
                       "Shares: the two checks of the CVM count's unit disagree (price × shares ÷ book equity vs net income ÷ "
                       "earnings per share of the same filing) — enter the share count."))
    elif pit["unverified"]:
        out.append(msg("Ações: a unidade da contagem da CVM (unidades ou milhares) não pôde ser conferida na data, nem pelo "
                       "patrimônio nem pelo lucro por ação — informe o número de ações.",
                       "Shares: the unit of the CVM count (units or thousands) could not be checked on the date, neither against "
                       "book equity nor by earnings per share — enter the share count."))
    if pit["share_scale"] == "scaled":
        by_eps = ((pit["components"].get("shares") or {}).get("unit_check") or {}).get("basis") == "eps"
        out.append(msg("Ações: contagem da CVM em milhares (" + ("lucro ÷ lucro por ação do mesmo documento" if by_eps
                                                                 else "preço × ações ÷ patrimônio implausível") + "): ajustada ×1.000.",
                       "Shares: CVM count reported in thousands (" + ("net income ÷ EPS of the same filing" if by_eps
                                                                      else "price × shares ÷ book equity implausible") + "): scaled ×1,000."))
    if pit.get("superseded"):
        out.append(msg(f"Demonstrações que existiam em {pit['asof']} mas cujos números não estão mais nos dados (a CVM guarda só a "
                       f"última versão; reapresentadas depois): {'; '.join(pit['superseded'])}. A avaliação usa o que resta — "
                       "cobertura incompleta.",
                       f"Statements that existed on {pit['asof']} whose numbers are no longer in the data (CVM keeps only the last "
                       f"version; restated later): {'; '.join(pit['superseded'])}. The valuation uses what is left — "
                       "incomplete coverage."))
    if pit["undated_excluded"]:
        out.append(msg(f"Demonstrações sem data de recebimento (DT_RECEB) excluídas em {pit['asof']}: {', '.join(pit['undated_excluded'])}.",
                       f"Filings without a receipt date (DT_RECEB) excluded on {pit['asof']}: {', '.join(pit['undated_excluded'])}."))
    if pit["stale"]:
        out.append(msg(f"Dados de mercado com mais de 10 dias antes de {pit['asof']}: {', '.join(pit['stale'])}.",
                       f"Market data more than 10 days before {pit['asof']}: {', '.join(pit['stale'])}."))
    return out


def _guard_base(base: dict, asof: str) -> tuple[dict, list[str]]:
    """Defence in depth (the data layer already filters by availability): a filing without a receipt date, received
    after asof or for a period ending after it is refused; a balance sheet or share count dated after asof is dropped
    (missing, listed in future_refused). No filing left: refused with the reason (coverage incomplete)."""
    bad = [f["label"] for f in base.get("filings") or []
           if not f.get("available_at") or str(f["available_at"])[:10] > asof or str(f.get("dt_refer") or "")[:10] > asof]
    if bad:
        raise LookupError(f"demonstrações sem data ou posteriores a {asof} na base ({', '.join(bad)}) — recusado / statements undated or later than {asof} in the database ({', '.join(bad)}) — refused")
    if not base.get("annual"):
        ex = base.get("undated_excluded") or []
        raise LookupError(f"cobertura incompleta: nenhuma demonstração recebida até {asof}"
                          + (f" ({len(ex)} sem data de recebimento excluídas: {', '.join(ex[:6])})" if ex else "")
                          + f" / incomplete coverage: no statements received by {asof}"
                          + (f" ({len(ex)} without a receipt date excluded: {', '.join(ex[:6])})" if ex else ""))
    future = []
    bal = base.get("balance") or {}
    if bal and (str(bal.get("date") or "")[:10] > asof or not bal.get("available_at") or str(bal["available_at"])[:10] > asof):
        keep = ("label", "date", "available_at")
        base, future = {**base, "balance": {k: (v if k in keep else None) for k, v in bal.items()}}, future + ["balance"]
    sh = base.get("shares") or {}
    if sh.get("dt_refer") and str(sh["dt_refer"])[:10] > asof:
        base, future = {**base, "shares": None}, future + ["shares"]
    return base, future


def verify_share_scale(shares: float | None, price: float | None, equity: float | None) -> tuple[float, str, float | None]:
    """CVM capital composition has no unit column and many filers report thousands. As of a date there is no vendor
    market cap to compare with (share_scale), so price × shares ÷ book equity must be plausible (PB_RANGE): below it
    and ×1000 well inside PB_SCALED → thousands (scaled); plausible → ok; anything else (or no positive equity) →
    unverified.
    Returns (factor, status, P/B as checked)."""
    if not shares or not price or not equity or equity <= 0:
        return 1.0, "unverified", None
    pb = price * shares / equity
    lo, hi = PB_RANGE
    if lo <= pb <= hi:
        return 1.0, "ok", pb
    if pb < lo and PB_SCALED[0] <= pb * 1000 <= PB_SCALED[1]:
        return 1000.0, "scaled", pb * 1000
    return 1.0, "unverified", pb


def _br_shares_asof(base: dict, px: dict | None) -> dict:
    """Brazil as of a date: the filed share count in the units of the as-traded price — × the share events between
    the count's period end and the price's day — then its unit (units or thousands) checked two ways with data of
    the date: price × shares ÷ book equity (verify_share_scale) and the count its own filing implies, net income ÷
    earnings per share (eps_scale; it needs no equity, so it also settles zero/negative-equity names and a genuinely
    tiny P/B). They agree, or only one has an opinion → that answer; they disagree → unverified ("unit_conflict")."""
    sh = base.get("shares") or {}
    if not sh.get("shares"):
        return base
    if not px or px.get("price") is None:  # nothing to put the count in units of, nor to check it with
        return {**base, "shares": {**sh, "scale_status": "unverified", "unverified_reason": "price_missing"}}
    c, p = str(sh.get("dt_refer") or ""), px["date"]
    if c and c != p and px.get("events") is None:
        # no list of splits / reverse splits / bonus issues (a COTAHIST close needs none, the count does): one between
        # the count and the price would go unseen
        return {**base, "shares": {**sh, "scale_status": "unverified", "unverified_reason": "events_missing"}}
    evs = px.get("events") or []
    # count at the period end c, price on p: the events with last cum date in [c, p) happened in between; a count
    # dated after the price (a stale close) is taken back through the events in [p, c)
    k_ev = 1.0 if not c else (event_factor(evs, c, p) if c <= p else 1.0 / event_factor(evs, p, c))
    n = sh["shares"] * k_ev
    k, status, pb = verify_share_scale(n, px["price"], (base.get("balance") or {}).get("equity"))
    eps = sh.get("eps")
    ek, estatus = eps_scale(sh["shares"], eps)          # the filing's own units: before any later event
    by, reason = "pb", "unit"
    if estatus and status == "unverified":
        k, status, by = ek, estatus, "eps"
    elif estatus and (ek, estatus) == (k, status):
        by = "pb+eps"
    elif estatus:
        k, status, reason = 1.0, "unverified", "unit_conflict"
    src = sh.get("source") or "CVM composição do capital"
    if k_ev != 1:
        src += f" × {k_ev:g} (desdobramentos/grupamentos entre {min(c, p)} e {max(c, p)})"
    if k != 1:
        src += " × 1.000 (informada em milhares: " + ("lucro ÷ LPA do mesmo documento" if by == "eps" else "P/VP implausível em unidades") + ")"
    used = (events_between(px.get("events_detail") or [], min(c, p), max(c, p)) if k_ev != 1 else [])
    check = {"status": estatus, "implied_low": eps["low"], "implied_high": eps["high"], "ni": eps["ni"], "eps": eps["eps"],
             "filing": f"{sh.get('doc')} {c} v{sh.get('versao')}"} if eps else None
    return {**base, "shares": {**sh, "shares": n * k, "shares_filed": sh["shares"], "share_factor": k_ev, "scale": k,
                               "scale_status": status, "scale_basis": by if status != "unverified" else None,
                               "pb_check": pb, "eps_check": check, "source": src, "events_used": used,
                               **({"unverified_reason": reason} if status == "unverified" else {})}}


def _us_shares_asof(base: dict, px: dict | None) -> dict:
    """US as of a date: the dei cover-page count is as of its own day (weeks before the filing); a split taking
    effect between that day and the close's day (ex-date in (count day, price day]) multiplies it, so the count and
    the as-traded close are in the same shares. Splits after the price's day are not in px. Unchanged without one."""
    sh = base.get("shares") or {}
    if not sh.get("shares") or not sh.get("dt_refer") or not px or px.get("price") is None or not px.get("date"):
        return base
    used = [(d, float(k)) for d, k in px.get("splits") or [] if str(sh["dt_refer"])[:10] < d <= px["date"]]
    k = float(math.prod(x for _, x in used))
    if not used or k == 1:
        return base
    return {**base, "shares": {**sh, "shares": sh["shares"] * k, "shares_filed": sh["shares"], "share_factor": k,
                               "source": f"{sh.get('source')} × {k:g} (desdobramentos/grupamentos entre {sh['dt_refer']} e {px['date']})",
                               "events_used": [{"date": d, "type": "DESDOBRAMENTO" if x > 1 else "GRUPAMENTO", "factor": x}
                                               for d, x in used]}}


def shares_asof(base: dict, px: dict | None) -> dict:
    """The filed share count in the shares of the as-of close (and, for Brazil, with its unit checked)."""
    return _br_shares_asof(base, px) if base.get("market") == "BR" else _us_shares_asof(base, px)


def calc(ticker: str, q: dict | None = None, assumptions: bool = True) -> dict:
    """Defaults + history + valuation; with assumptions=False the query only steers refresh/hist/asof/mode.
    asof: every input as of that date (historical); mode=hybrid lets missing ones fall back to today's, marked."""
    from . import wacc
    q = q or {}
    A = parse_assumptions(q) if assumptions else {k: q[k] for k in ("asof", "mode") if q.get(k)}
    hist = int(_num(q.get("hist")) or HIST_YEARS)
    if not 3 <= hist <= 12:
        raise ValueError("hist deve estar entre 3 e 12 anos / hist must be between 3 and 12 years")
    asof = wacc.check_asof(A.get("asof"))
    mode = wacc.check_mode(A.get("mode"))
    if asof:
        A["asof"] = asof
    force = q.get("refresh") == "1"
    base = _cached_base(ticker, hist, asof, force)
    future, too_old = [], []
    errors = {}
    if asof:
        base, future = _guard_base(base, asof)
    try:
        px = _price(ticker, asof)
    except Exception as e:
        px, errors["price"] = None, str(e)
    if asof and px and px.get("date") and (date.fromisoformat(asof) - date.fromisoformat(px["date"][:10])).days > MAX_AGE_DAYS:
        errors["price"] = f"último fechamento em {px['date']}, mais de {MAX_AGE_DAYS} dias antes de {asof} — sem preço na data / last close on {px['date']}, more than {MAX_AGE_DAYS} days before {asof} — no price on the date"
        px, too_old = None, too_old + ["price"]
    if asof:
        base = shares_asof(base, px)
    if px:  # internal fields: what converts the share count
        px = {k: v for k, v in px.items() if k not in ("events", "events_detail", "splits", "first_bar")}
    base_hist, px_hist = base, px
    if asof and mode == "hybrid":  # explicit opt-in: today's price / share count where the date has none, marked
        if px is None:
            try:
                px = {**_price(ticker, None), "hybrid": True}
                errors.pop("price", None)
            except Exception:
                pass
        if not (base.get("shares") or {}).get("shares"):
            try:
                cur_sh = _cached_base(ticker, hist, None, False).get("shares") or {}
                if cur_sh.get("shares"):
                    base = {**base, "shares": {**cur_sh, "hybrid": True}}
            except Exception:
                pass
        lt = base.get("label_today")
        if (base.get("classification") or {}).get("basis") == "missing" and (A.get("model") or "auto") == "auto" and lt:
            # FCFF or RIM undecided on the date: today's label, marked like every other hybrid input. The WACC keeps
            # the historical base (base_hist), so a cached as-of WACC never carries today's label.
            base = {**base, "financial": bool(lt["financial"]), "financial_reason": lt.get("reason"), "sector": lt.get("sector"),
                    "classification": {"basis": "current", "hybrid": True, "financial": bool(lt["financial"]),
                                       "date": date.today().isoformat(), "sector": lt.get("sector"), "source": lt.get("source")}}
    wres = None
    try:
        wq = {k: str(v) for k, v in (A.get("wacc_inputs") or {}).items() if _num(v) is not None}
        if force:
            wq["refresh"] = "1"
        wres = wacc.wacc(ticker, wq, asof=asof, mode=mode, ctx={"base": base_hist, "px": px_hist} if asof else None)
        if wres.get("errors"):
            errors.update({f"wacc.{k}": v for k, v in wres["errors"].items()})
    except Exception as e:
        errors["wacc"] = str(e)
    A["_errors"] = errors
    out = evaluate(base, A, wres, px)
    if out["model"] == "rim":  # banks only need Ke: the debt side of the WACC is irrelevant
        out["errors"] = {k: v for k, v in out["errors"].items() if k not in ("wacc.d", "wacc.kd")}
    out["pit"] = point_in_time(out, base, A, wres, asof, mode, future, too_old)
    if asof and "model" in out["pit"]["missing"]:
        # Undecided between FCFF and RIM on the date: the answer keeps the inputs (FCFF layout) so the user can see
        # them, but no number computed under a guessed model — and never under today's classification.
        out.update(valuation=None, projection=[], scenarios={}, sensitivity={}, reverse={})
        out.pop("drivers_used", None)
        if "model" not in out["missing"]:
            out["missing"].append("model")
        out["warnings"] = []   # they were about the numbers just removed
        src = out["pit"]["classification"]["source"] or "sem evidência na data"
        out["model_reason"] = msg(f"Modelo não determinado em {asof} ({src}): escolha FCFF ou lucro residual.",
                                  f"Model not determined on {asof} ({src}): choose FCFF or residual income.")
    out["warnings"][:0] = _pit_warnings(out["pit"])
    return out


def h_dcf(q, ticker):
    return calc(ticker, q, assumptions=False)


def h_calc(q, ticker):
    return calc(ticker, q)


# ------------------------------------------------------------------ saved cases

def _db() -> sqlite3.Connection:
    conn = store.db()
    conn.execute("""CREATE TABLE IF NOT EXISTS dcf_case (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL,
        assumptions_json TEXT NOT NULL, summary_json TEXT, note TEXT, created_at TEXT NOT NULL,
        UNIQUE (ticker, name, version))""")
    return conn


def _finite(x):
    from .contracts.core import sanitize  # NaN / ±Inf -> null
    return sanitize(x)


def save_case(ticker: str, body: dict, summary: dict | None = None) -> dict:
    """New version of a named case (versions are never overwritten). base_version, when given, must be the latest
    version: saving on top of a stale copy is refused instead of silently replacing someone else's newer save."""
    t = ticker.upper()
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ValueError("name obrigatório (até 80 caracteres) / name is required (up to 80 characters)")
    a = body.get("assumptions")
    if not isinstance(a, dict):
        raise ValueError("assumptions deve ser um objeto / assumptions must be an object")
    parse_assumptions({"a": a})  # validates
    conn = _db()
    for _ in range(3):
        latest = conn.execute("SELECT MAX(version) FROM dcf_case WHERE ticker=? AND name=?", (t, name)).fetchone()[0] or 0
        bv = body.get("base_version")
        if bv not in (None, "") and int(bv) != latest:
            raise ValueError(f"conflito: o caso '{name}' já está na versão {latest} (você editou a {int(bv)}) — "
                             "recarregue ou salve com outro nome; nada foi sobrescrito / "
                             f"conflict: case '{name}' is already at version {latest} (you edited {int(bv)}) — "
                             "reload or save under another name; nothing was overwritten")
        created = now_iso()
        try:
            cur = conn.execute("INSERT INTO dcf_case (ticker, name, version, assumptions_json, summary_json, note, created_at) "
                               "VALUES (?,?,?,?,?,?,?)", (t, name, latest + 1, json.dumps(a, ensure_ascii=False),
                                                          # NaN/±Inf never stored (C08): they would come back in /cases
                                                          json.dumps(_finite(summary), ensure_ascii=False, allow_nan=False) if summary else None,
                                                          (str(body.get("note") or "")[:500] or None), created))
            conn.commit()
            return {"id": cur.lastrowid, "ticker": t, "name": name, "version": latest + 1, "created_at": created,
                    "previous_versions": latest, "summary": summary}
        except sqlite3.IntegrityError:
            conn.rollback()  # another save took this version number: take the next one
    raise ValueError("não foi possível gravar o caso (concorrência) / could not save the case (concurrency)")


def list_cases(ticker: str, q: dict | None = None) -> dict:
    q = q or {}
    t = ticker.upper()
    conn = _db()
    cols = "id, ticker, name, version, summary_json, note, created_at"
    if q.get("id"):
        r = conn.execute(f"SELECT {cols}, assumptions_json FROM dcf_case WHERE ticker=? AND id=?", (t, int(q["id"]))).fetchone()
        if not r:
            raise LookupError("caso não encontrado / case not found")
        d = dict(r)
        d["assumptions"] = json.loads(d.pop("assumptions_json"))
        d["summary"] = json.loads(d.pop("summary_json")) if d.get("summary_json") else None
        return {"ticker": t, "case": d}
    rows = [dict(r) for r in conn.execute(f"SELECT {cols} FROM dcf_case WHERE ticker=? "
                                          + ("AND name=? " if q.get("name") else "") + "ORDER BY name, version DESC",
                                          (t, q["name"]) if q.get("name") else (t,)).fetchall()]
    for r in rows:
        r["summary"] = json.loads(r.pop("summary_json")) if r.get("summary_json") else None
    if q.get("name"):
        return {"ticker": t, "name": q["name"], "versions": rows}
    latest: dict[str, dict] = {}
    for r in rows:
        if r["name"] not in latest:
            latest[r["name"]] = {**r, "versions": 0}
        latest[r["name"]]["versions"] += 1
    return {"ticker": t, "cases": sorted(latest.values(), key=lambda r: r["created_at"], reverse=True)}


def h_cases(q, ticker):
    return list_cases(ticker, q)


def case_record(d: dict) -> dict:
    """What a saved case keeps besides its assumptions (additive keys of summary_json): the date it was valued as of,
    the mode, the coverage and each input's value/date/source/basis, plus the filings it read. A case without asof
    was valued on current data on valuation_date; reopening it with asof=valuation_date reproduces the inputs
    available that day (restorable valuation), reopening it as saved recomputes on today's data."""
    pit = d.get("pit") or {}
    b = d.get("basis") or {}
    return {"asof": pit.get("asof"), "mode": pit.get("mode"), "valuation_date": b.get("valuation_date"),
            "coverage": pit.get("coverage"), "missing": pit.get("missing") or [], "hybrid": pit.get("hybrid") or [],
            "inputs": {k: {x: c.get(x) for x in ("value", "date", "source", "basis")} for k, c in (pit.get("components") or {}).items()},
            "price_date": (b.get("price") or {}).get("date"),
            "filings": [{x: f.get(x) for x in ("label", "doc", "dt_refer", "versao", "available_at")} for f in b.get("filings") or []],
            "restore": {"asof": pit.get("asof") or b.get("valuation_date"), "mode": pit.get("mode_requested") or "historical"}}


def h_save_case(body, ticker):
    summary = None
    try:
        a = body.get("assumptions") if isinstance(body.get("assumptions"), dict) else {}
        d = calc(ticker, {"a": json.dumps(a)})
        v = d.get("valuation") or {}
        summary = {"model": d["model"], "per_share": v.get("per_share"), "upside": v.get("upside"), "price": v.get("price"),
                   "scenario": d["settings"]["scenario"], "computed_at": d["computed_at"], **case_record(d)}
    except Exception as e:  # the case is the user's input; it is kept even when it cannot be valued right now
        summary = {"error": str(e)}
    return save_case(ticker, body, summary)


ROUTES_GET = [
    (r"^/api/dcf/([A-Za-z0-9.\-]+)/calc$", h_calc),
    (r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$", h_cases),
    (r"^/api/dcf/([A-Za-z0-9.\-]+)$", h_dcf),
]
ROUTES_POST = [
    (r"^/api/dcf/([A-Za-z0-9.\-]+)/case$", h_save_case),
]
