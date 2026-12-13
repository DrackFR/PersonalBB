"""WS / OIS / NSV: swap, OIS and inflation-swap curves by currency, traded forward swaps and swaption normal volatilities,
reduced from the trades publicly reported to the DTCC swap data repository (sources/dtcc_sdr.py: the CFTC cumulative
end-of-day RATES file of one session, ~1.5 MB, keyless; every new trade is public by CFTC part 43).

What a session gives (checked on the 2026-12-11 file: 25,562 rows; USD SOFR OIS 5,202 trades, EUR EURIBOR 2,409, GBP
SONIA 1,266, JPY TONA 1,116, EUR €STR 850, CAD CORRA 703, MXN F-TIIE 607 … swaptions 976 rows):
  * Spot-starting swaps: effective date 4 days before to 7 days after the trade date, and a term (effective → end) within
    max(4 days, 1.2 %) of a standard tenor (1W … 50Y). Per curve and tenor the prints are filtered (dropped when farther
    than max(15 bp, 5 × 1.4826 × MAD) from the median: fat fingers, off-market package legs) and summarised as `rate`
    = the median of the last 7 kept prints in time (a closing proxy), plus the day's median, notional-weighted mean,
    low / high, count and notional. Corrections and cancellations of the session are applied (dtcc_sdr.Book); trades
    that are not negotiated (novation, compression, exercise…) and late reports are left out.
  * Forward-starting swaps: effective date 1Y, 2Y, 3Y, 5Y or 10Y after the trade date (same tolerance) × standard tenor:
    the traded forward matrix (FRDN-like), next to the forwards computed from the spot curve.
  * Zero-coupon inflation swaps (USD CPI-U, EUR HICPxT, EUR French CPI, GBP RPI): the same reduction — the market's
    inflation swap curve (breakeven of the swap, % a year).
  * Swaptions (USD, EUR, GBP, JPY, CHF, CAD, AUD): option expiry = "Expiration Date", the underlying swap runs from it to
    "Maturity date of the underlier"; strike and premium as reported. The forward swap rate F and annuity A come from the
    same session's curve (the OIS curve; EUR Fxd/Flt on the EURIBOR curve, single-curve), premium/notional/A is solved
    for the Bachelier (normal) volatility. Checked on the file: "P" (put) rows price as receivers and "Call" as payers;
    a straddle traded as a package is reported as twin Call/P rows that each carry the whole premium, so such twins are
    priced once as a straddle; "Opt" (choice) rows are straddles. Capped notionals, zero premiums and premiums in another
    currency are skipped. These vols are estimates from public prints (curve built from the same prints, annual fixed
    leg), not dealer quotes: shown in italics with their count.

Curves are bootstrapped here (pure, `bootstrap`): ≤ 1Y one payment, DF = 1/(1 + r·τ·t); above, annual fixed periods,
par rates linear in maturity between quoted tenors, DF_n = (1 − r·τ·Σ DF_i)/(1 + r·τ), τ = 365/360 for ACT/360 fixed
legs, 1 for ACT/365F, 30/360 and ACT/ACT. OIS curves are their own discount curve; IBOR swaps (EURIBOR, BBSW, STIBOR…)
are bootstrapped single-curve and with an annual fixed leg even where the market's is semiannual or quarterly — an
approximation stated in the answer. BRL CDI rates are already annual DU/252 zero rates (B3's own swap curve is in SWAP).

Storage (a re-derivable public cache, never user data): per session a compact reduction — rate and count per curve ×
tenor, forwards and inflation — in kv `swpc:day:<date>` (a few kB, kept for the history), and the full reduction
(prints, swaptions, low/high/notional) in `swpc:full:<date>` for the KEEP_FULL latest sessions only (older ones are
pruned after each download; a full view of an older day downloads its file again). `swpc:miss:<date>` remembers a
weekday without a file. A history call downloads at most BACKFILL missing sessions (the answer says how many are still
pending). Fixtures mode serves deterministic synthetic sessions (no network).

Routes (GET): /api/swpc (matrix of every curve at standard tenors, Δ vs earlier stored sessions), /api/swpc/curve (one
curve: prints, zero / discount / forward curve, computed forward-par matrix, traded forward matrix, DV01 per 1 million),
/api/swpc/history (one curve × tenor over stored sessions), /api/swpc/inflation, /api/swpc/vol (ATM normal-vol grid
expiry × tenor, cube by strike offset, the prints, MOVE and realised Treasury vol), /api/swpc/policy (the policy path
implied by each OIS curve's 3-month forwards against the overnight fixing).
"""

import json
import math
import statistics
from datetime import date, datetime, timedelta, timezone

from . import config, ratesmath as M, store
from .net import SourceError, now_iso
from .sources import dtcc_sdr as S

VERSION = 2
KV = "swpc:day:"        # + ISO day -> compact reduction (rates and counts), kept
KV_FULL = "swpc:full:"  # + ISO day -> full reduction (prints, swaptions), the KEEP_FULL latest only
KV_MISS = "swpc:miss:"  # + ISO day -> a weekday without a file
KEEP_FULL = 12
BACKFILL = 4
MAX_SESSIONS = 260
SOURCE = "DTCC SDR (CFTC part 43, público / public)"
URL = S.URL

# id: (name in the SDR file, kinds, currency, pt, en, fixed-leg τ per year, overnight id in RFR or None, OIS?)
A360 = 365 / 360
CURVES = {
    "USD-SOFR": ("USD SOFR", ("ois", "swaps"), "USD", "Swap SOFR (OIS)", "SOFR OIS", A360, "SOFR", True),
    "USD-FF": ("USD Fed Funds", ("ois",), "USD", "Swap Fed funds (OIS)", "Fed funds OIS", A360, "EFFR", True),
    "EUR-ESTR": ("EUR ESTR", ("ois",), "EUR", "Swap €STR (OIS)", "€STR OIS", A360, "ESTR", True),
    "EUR-EURIBOR": ("EUR EURIBOR", ("swaps",), "EUR", "Swap EURIBOR (3M até 2A, 6M acima)", "EURIBOR swap (3M to 2Y, 6M above)", 1.0, None, False),
    "GBP-SONIA": ("GBP SONIA", ("ois", "swaps"), "GBP", "Swap SONIA (OIS)", "SONIA OIS", 1.0, "SONIA", True),
    "JPY-TONA": ("JPY TONA", ("ois", "swaps"), "JPY", "Swap TONA (OIS)", "TONA OIS", 1.0, "TONA", True),
    "CHF-SARON": ("CHF SARON", ("ois", "swaps"), "CHF", "Swap SARON (OIS)", "SARON OIS", A360, "SARON", True),
    "CAD-CORRA": ("CAD CORRA", ("ois", "swaps"), "CAD", "Swap CORRA (OIS)", "CORRA OIS", 1.0, "CORRA", True),
    "AUD-BBSW": ("AUD BBSW", ("swaps",), "AUD", "Swap BBSW", "BBSW swap", 1.0, None, False),
    "AUD-AONIA": ("AUD AONIA", ("ois",), "AUD", "Swap AONIA (OIS)", "AONIA OIS", 1.0, None, True),
    "NZD-BKBM": ("NZD BKBM", ("swaps",), "NZD", "Swap BKBM", "BKBM swap", 1.0, None, False),
    "SEK-STIBOR": ("SEK STIBOR", ("swaps",), "SEK", "Swap STIBOR", "STIBOR swap", 1.0, None, False),
    "NOK-NIBOR": ("NOK NIBOR", ("swaps",), "NOK", "Swap NIBOR", "NIBOR swap", 1.0, None, False),
    "DKK-CIBOR": ("DKK CIBOR", ("swaps",), "DKK", "Swap CIBOR", "CIBOR swap", 1.0, None, False),
    "PLN-WIBOR": ("PLN WIBOR", ("swaps",), "PLN", "Swap WIBOR", "WIBOR swap", 1.0, None, False),
    "CZK-PRIBOR": ("CZK PRIBOR", ("swaps",), "CZK", "Swap PRIBOR", "PRIBOR swap", 1.0, None, False),
    "HUF-BUBOR": ("HUF BUBOR", ("swaps",), "HUF", "Swap BUBOR", "BUBOR swap", 1.0, None, False),
    "ZAR-ZARONIA": ("ZAR ZARONIA", ("ois",), "ZAR", "Swap ZARONIA (OIS)", "ZARONIA OIS", 1.0, None, True),
    "ZAR-JIBAR": ("ZAR JIBAR", ("swaps",), "ZAR", "Swap JIBAR", "JIBAR swap", 1.0, None, False),
    "MXN-TIIE": ("MXN F-TIIE", ("ois", "swaps"), "MXN", "Swap TIIE de fondeo (OIS)", "F-TIIE OIS", A360, None, True),
    "BRL-CDI": ("BRL CDI", ("ois", "swaps"), "BRL", "Swap DI × pré (DTCC)", "BRL CDI swap (DTCC)", "bd", "CDI", True),
    "CLP-CAMARA": ("CLP Camara", ("swaps", "ois"), "CLP", "Swap Cámara", "Camara swap", A360, None, True),
    "COP-IBR": ("COP IBR", ("ois", "swaps"), "COP", "Swap IBR (OIS)", "IBR OIS", A360, None, True),
    "KRW-CD": ("KRW CD", ("swaps",), "KRW", "Swap CD 91 dias", "KRW CD swap", 1.0, None, False),
    "INR-MIBOR": ("INR MIBOR", ("ois", "swaps"), "INR", "Swap MIBOR (OIS)", "MIBOR OIS", 1.0, None, True),
    "SGD-SORA": ("SGD SORA", ("ois",), "SGD", "Swap SORA (OIS)", "SORA OIS", 1.0, None, True),
    "THB-THOR": ("THB THOR", ("ois",), "THB", "Swap THOR (OIS)", "THOR OIS", 1.0, None, True),
    "CNY-REPO": ("CNY 7D Repo", ("swaps",), "CNY", "Swap repo 7 dias", "7-day repo swap", 1.0, None, False),
    "HKD-HIBOR": ("HKD HIBOR", ("swaps",), "HKD", "Swap HIBOR", "HIBOR swap", 1.0, None, False),
    "TWD-TAIBOR": ("TWD TAIBOR", ("swaps",), "TWD", "Swap TAIBOR", "TAIBOR swap", 1.0, None, False),
    "MYR-KLIBOR": ("MYR KLIBOR", ("swaps",), "MYR", "Swap KLIBOR", "KLIBOR swap", 1.0, None, False),
    "ILS-SHIR": ("ILS SHIR", ("ois",), "ILS", "Swap SHIR (OIS)", "SHIR OIS", 1.0, None, True),
}
INFLATION = {
    "USD-CPI": ("USD CPI-U", "USD", "Swap de inflação EUA (CPI-U, zero cupom)", "US CPI-U zero-coupon inflation swap"),
    "EUR-HICPX": ("EUR HICPxT", "EUR", "Swap de inflação euro (HICP ex-tabaco)", "Euro HICPxT zero-coupon inflation swap"),
    "EUR-FRCPI": ("EUR FRCPIx", "EUR", "Swap de inflação França (CPI ex-tabaco)", "French CPI ex-tobacco inflation swap"),
    "GBP-RPI": ("GBP RPI", "GBP", "Swap de inflação Reino Unido (RPI)", "UK RPI zero-coupon inflation swap"),
}
SWAPTION_CURVE = {"USD": "USD-SOFR", "EUR": "EUR-EURIBOR", "GBP": "GBP-SONIA", "JPY": "JPY-TONA", "CHF": "CHF-SARON",
                  "CAD": "CAD-CORRA", "AUD": "AUD-BBSW"}
SWAPTION_OIS = {"EUR": "EUR-ESTR"}  # swaptions on an OIS underlying (FISN "OIS") use this curve instead

TENORS = [("1W", 7), ("2W", 14), ("1M", 30.4), ("2M", 60.9), ("3M", 91.3), ("6M", 182.6), ("9M", 273.9), ("1Y", 365.25),
          ("18M", 547.9), ("2Y", 730.5), ("3Y", 1095.75), ("4Y", 1461), ("5Y", 1826.25), ("6Y", 2191.5), ("7Y", 2556.75),
          ("8Y", 2922), ("9Y", 3287.25), ("10Y", 3652.5), ("12Y", 4383), ("15Y", 5478.75), ("20Y", 7305), ("25Y", 9131.25),
          ("30Y", 10957.5), ("40Y", 14610), ("50Y", 18262.5)]
YEARS = {lbl: d / 365.25 for lbl, d in TENORS}
MATRIX_TENORS = ["1M", "3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "15Y", "20Y", "30Y"]
FWD_STARTS = [("1Y", 365.25), ("2Y", 730.5), ("3Y", 1095.75), ("5Y", 1826.25), ("10Y", 3652.5)]
FWD_TENORS = ["1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"]
EXPIRIES = [("1M", 1 / 12), ("3M", 0.25), ("6M", 0.5), ("1Y", 1), ("2Y", 2), ("3Y", 3), ("5Y", 5), ("7Y", 7), ("10Y", 10)]
VOL_TENORS = [("1Y", 1), ("2Y", 2), ("5Y", 5), ("10Y", 10), ("20Y", 20), ("30Y", 30)]
MONEYNESS = [-200, -100, -50, -25, 0, 25, 50, 100, 200]
ATM_BAND_BP = 25
LAST_N = 7
COMPARE = {"1D": 1, "1W": 7, "1M": 30}


# ------------------------------------------------------------------ pure: matching and summaries

def tenor_of(days: float, short_tol: float = 4.0) -> str | None:
    """The standard tenor a term in days matches (within max(short_tol, 1.2 %)), else None."""
    for lbl, d in TENORS:
        if abs(days - d) <= max(short_tol, 0.012 * d):
            return lbl
    return None


def start_of(days: float) -> str | None:
    for lbl, d in FWD_STARTS:
        if abs(days - d) <= max(6.0, 0.012 * d):
            return lbl
    return None


def summarize(points: list[tuple[str, float, float]]) -> dict | None:
    """[(time ISO, rate %, notional)] → robust summary (see the module docstring); None when empty."""
    pts = [p for p in points if p[1] is not None and math.isfinite(p[1]) and 0 < abs(p[1]) < 80]
    if not pts:
        return None
    med = statistics.median(p[1] for p in pts)
    mad = statistics.median(abs(p[1] - med) for p in pts)
    band = max(0.15, 5 * 1.4826 * mad)
    kept = sorted((p for p in pts if abs(p[1] - med) <= band), key=lambda p: p[0])
    if not kept:
        return None
    rates = [p[1] for p in kept]
    notional = sum(p[2] or 0 for p in kept)
    vwap = sum(p[1] * (p[2] or 0) for p in kept) / notional if notional else None
    return {"rate": round(statistics.median(rates[-LAST_N:]), 6), "median": round(statistics.median(rates), 6),
            "vwap": round(vwap, 6) if vwap is not None else None, "lo": min(rates), "hi": max(rates), "n": len(kept),
            "dropped": len(pts) - len(kept), "notional": notional, "last_ts": kept[-1][0]}


def _ts(t) -> str:
    return t.ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def collect(trades, session: date) -> dict:
    """Group the spot-starting, forward-starting and inflation prints of one book by curve and tenor (pure)."""
    by_name = {v[0]: k for k, v in CURVES.items()}
    infl_name = {v[0]: k for k, v in INFLATION.items()}
    spot: dict = {}
    fwd: dict = {}
    infl: dict = {}
    for t in trades:
        if t.px is None or t.pxk != "%" or not t.eff or not t.exp or t.flags & (S.NOT_TRAD | S.LATE):
            continue
        if t.sub == "inflation":
            cid = infl_name.get(t.name)
            target = infl
        elif t.sub in ("ois", "swaps") and t.name in by_name and t.sub in CURVES[by_name[t.name]][1]:
            cid = by_name[t.name]
            target = spot
        else:
            continue
        if cid is None:
            continue
        trade_day = t.ts.date()
        lag = (t.eff - trade_day).days
        term = (t.exp - t.eff).days
        ten = tenor_of(term)
        if ten is None:
            continue
        p = (_ts(t), t.px, (t.loc or 0) / 1e6)
        if -4 <= lag <= 7:
            target.setdefault(cid, {}).setdefault(ten, []).append(p)
        elif target is spot and (st := start_of(lag)) and ten in FWD_TENORS:
            fwd.setdefault(cid, {}).setdefault(f"{st}x{ten}", []).append(p)
    return {"spot": spot, "fwd": fwd, "infl": infl}


# ------------------------------------------------------------------ pure: curves

def tau_of(cid: str) -> float | str:
    return CURVES[cid][5]


def par_points(tenors: dict) -> list[tuple[float, float]]:
    """{tenor: summary} → [(years, rate %)] sorted, the 18M point left out (an odd-period swap)."""
    return sorted((YEARS[k], v["rate"]) for k, v in tenors.items() if v and k != "18M" and v.get("rate") is not None)


def bootstrap(par: list[tuple[float, float]], tau) -> M.Curve:
    """Discount curve from par swap rates [(years, %)] (see the module docstring). tau "bd": zero rates DU/252."""
    pts = sorted((t, r / 100) for t, r in par if r is not None and t > 0)
    if not pts:
        return M.Curve([])
    if tau == "bd":
        return M.curve_from_zeros(pts, "ann")
    nodes = [(t, 1 / (1 + r * tau * t)) for t, r in pts if t <= 1 + 1e-9]
    longer = [(t, r) for t, r in pts if t > 1 + 1e-9]
    if not longer:
        return M.Curve(nodes)
    ts, rs = [t for t, _ in pts], [r for _, r in pts]

    def par_at(x: float) -> float:
        if x <= ts[0]:
            return rs[0]
        for i in range(1, len(ts)):
            if x <= ts[i] + 1e-12:
                return rs[i - 1] + (rs[i] - rs[i - 1]) * (x - ts[i - 1]) / (ts[i] - ts[i - 1])
        return rs[-1]

    known: dict[int, float] = {}
    short = M.Curve(nodes)
    d1 = short.df(1.0)
    known[1] = d1 if d1 is not None else 1 / (1 + par_at(1.0) * tau)
    for n in range(2, int(math.floor(longer[-1][0] + 1e-9)) + 1):
        c = par_at(float(n))
        s = sum(known[k] for k in range(1, n))
        known[n] = (1 - c * tau * s) / (1 + c * tau)
    return M.Curve(nodes + [(float(k), d) for k, d in known.items()])


def annuity(curve: M.Curve, start: float, end: float, tau) -> float | None:
    """Σ τ·DF over annual fixed periods counted back from `end` (a short first period when needed)."""
    if tau == "bd":
        tau = 1.0
    pts, t = [], end
    while t > start + 1e-6:
        pts.append(t)
        t -= 1
    a, prev = 0.0, start
    for x in sorted(pts):
        d = curve.df(x)
        if d is None:
            return None
        a += (x - prev) * tau * d
        prev = x
    return a or None


def forward_swap(curve: M.Curve, start: float, end: float, tau) -> tuple[float | None, float | None]:
    """(par rate, annuity) of a swap from start to end (years), from the discount curve."""
    a = annuity(curve, start, end, tau)
    ds, de = curve.df(start), curve.df(end)
    if a is None or ds is None or de is None:
        return None, None
    return (ds - de) / a, a


def curve_rows(curve: M.Curve, tau, grid=(0.25, 0.5, 1, 2, 3, 4, 5, 7, 10, 12, 15, 20, 25, 30, 40, 50)) -> list[dict]:
    out = []
    for t in grid:
        if t > curve.last + 1e-9:
            break
        z = curve.zero(t, "ann")
        f = M.forward_rate(curve, t, t + 0.25, "ann") if t + 0.25 <= curve.last + 1e-9 else None
        f1 = M.forward_rate(curve, t, t + 1, "ann") if t + 1 <= curve.last + 1e-9 else None
        par, ann = forward_swap(curve, 0, t, tau) if t >= 1 else (None, None)
        out.append({"years": t, "df": curve.df(t), "zero": z * 100 if z is not None else None,
                    "fwd3m": f * 100 if f is not None else None, "fwd1y": f1 * 100 if f1 is not None else None,
                    "par": par * 100 if par is not None else None,
                    "dv01_per_mm": ann * 1e6 * 1e-4 if ann is not None else None})
    return out


def forward_par_matrix(curve: M.Curve, tau, starts=FWD_STARTS, tenors=FWD_TENORS) -> list[dict]:
    rows = []
    for s_lbl, s_days in [("0", 0.0)] + list(starts):
        s = s_days / 365.25
        row = []
        for t_lbl in tenors:
            f, _ = forward_swap(curve, s, s + YEARS[t_lbl], tau)
            row.append(f * 100 if f is not None else None)
        rows.append({"start": s_lbl, "rates": row})
    return rows


# ------------------------------------------------------------------ pure: Bachelier swaption vols

def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _npdf(x: float) -> float:
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def bachelier(f: float, k: float, sd: float, kind: str) -> float:
    """Undiscounted per-annuity price of a payer ("P"), receiver ("R") or straddle ("S"), sd = σ·√T (decimals)."""
    if sd <= 0:
        pay, rec = max(f - k, 0.0), max(k - f, 0.0)
    else:
        d = (f - k) / sd
        pay = (f - k) * _ncdf(d) + sd * _npdf(d)
        rec = (k - f) * _ncdf(-d) + sd * _npdf(d)
    return pay if kind == "P" else rec if kind == "R" else pay + rec


def implied_normal_vol(price: float, f: float, k: float, t: float, kind: str) -> float | None:
    """σ (decimal per year) such that bachelier(f, k, σ√t) = price; None outside [0.01 bp, 2000 bp]."""
    if t <= 0 or price <= 0:
        return None
    lo, hi = 1e-6, 0.2
    rt = math.sqrt(t)
    if bachelier(f, k, hi * rt, kind) < price or bachelier(f, k, lo * rt, kind) > price:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if bachelier(f, k, mid * rt, kind) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def swaption_rows(raw_rows, session: date, curves: dict[str, M.Curve]) -> list[dict]:
    """Implied normal vols of the session's swaption prints (NEWT, TRAD, with an underlying maturity)."""
    cand = []
    for r in raw_rows:
        fisn = (r.get("fisn") or "").upper()
        if r.get("action") != "NEWT" or r.get("event") != "TRAD" or not r.get("und_mat") or not fisn.startswith("NA/O"):
            continue
        ccy = (r.get("c1") or "").strip()
        if ccy not in SWAPTION_CURVE or (r.get("premccy") or "").strip() != ccy:
            continue
        n, cap = S.amount(r.get("n1", ""))
        prem, k = S._num(r.get("prem", "")), S._num(r.get("strike", ""))
        ts = S._stamp(r.get("exec", ""))
        if not n or cap or not prem or prem <= 0 or k is None or abs(k) > 0.5 or ts is None:
            continue
        try:
            exp, um = date.fromisoformat(r["exp"][:10]), date.fromisoformat(r["und_mat"][:10])
        except ValueError:
            continue
        words = fisn.split()
        kind = "P" if "CALL" in words else "R" if "P" in words or "PUT" in words else "S"
        cid = SWAPTION_OIS.get(ccy) if " OIS " in f" {fisn} " and ccy in SWAPTION_OIS else SWAPTION_CURVE[ccy]
        cand.append({"ccy": ccy, "cid": cid, "kind": kind, "n": n, "prem": prem, "k": k, "ts": ts, "exp": exp, "um": um,
                     "pkg": r.get("package") == "TRUE", "mic": (r.get("mic") or "").strip()})
    # twin Call/P rows of one package (same minute, strike, notional, dates) = one straddle
    groups: dict[tuple, list[dict]] = {}
    for c in cand:
        groups.setdefault((c["ccy"], c["ts"].strftime("%Y%m%d%H%M"), c["k"], c["n"], c["exp"], c["um"]), []).append(c)
    out = []
    for g in groups.values():
        kinds = {c["kind"] for c in g}
        if len(g) >= 2 and kinds == {"P", "R"} and all(c["pkg"] for c in g) and len({c["prem"] for c in g}) == 1:
            g = [{**g[0], "kind": "S"}]
        for c in g:
            curve = curves.get(c["cid"])
            if curve is None:
                continue
            t = (c["exp"] - c["ts"].date()).days / 365.0
            s, e = (c["exp"] - session).days / 365.25, (c["um"] - session).days / 365.25
            if t < 7 / 365 or e - s < 0.9 or s < 0:
                continue
            f, a = forward_swap(curve, s, e, tau_of(c["cid"]))
            if f is None or not a:
                continue
            vol = implied_normal_vol(c["prem"] / c["n"] / a, f, c["k"], t, c["kind"])
            if vol is None:
                continue
            out.append({"ccy": c["ccy"], "curve": c["cid"], "kind": c["kind"], "expiry": round(t, 4), "tenor": round(e - s, 3),
                        "strike": round(c["k"] * 100, 5), "fwd": round(f * 100, 5), "mny_bp": round((c["k"] - f) * 1e4, 1),
                        "vol_bp": round(vol * 1e4, 2), "notional": c["n"] / 1e6, "ts": c["ts"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "package": c["pkg"], "mic": c["mic"]})
    out.sort(key=lambda x: x["ts"])
    return out


def _nearest(x: float, grid: list[tuple[str, float]], tol: float) -> str | None:
    lbl, v = min(grid, key=lambda g: abs(math.log(max(x, 1e-6) / g[1])))
    return lbl if abs(math.log(max(x, 1e-6) / v)) <= tol else None


def vol_grid(points: list[dict], ccy: str, band_bp: float = ATM_BAND_BP) -> dict:
    """ATM grid (expiry × tenor): median vol of prints with |K − F| ≤ band_bp, with counts."""
    cells: dict[tuple[str, str], list[float]] = {}
    for p in points:
        if p["ccy"] != ccy or abs(p["mny_bp"]) > band_bp:
            continue
        e, t = _nearest(p["expiry"], EXPIRIES, 0.35), _nearest(p["tenor"], VOL_TENORS, 0.3)
        if e and t:
            cells.setdefault((e, t), []).append(p["vol_bp"])
    return {"expiries": [e for e, _ in EXPIRIES], "tenors": [t for t, _ in VOL_TENORS],
            "vol": [[round(statistics.median(cells[(e, t)]), 1) if (e, t) in cells else None for t, _ in VOL_TENORS] for e, _ in EXPIRIES],
            "n": [[len(cells.get((e, t), [])) for t, _ in VOL_TENORS] for e, _ in EXPIRIES]}


def vol_cube(points: list[dict], ccy: str) -> list[dict]:
    """Per expiry × tenor cell with prints: median vol per strike offset bucket (bp from the forward)."""
    cells: dict[tuple[str, str], dict[int, list[float]]] = {}
    for p in points:
        if p["ccy"] != ccy:
            continue
        e, t = _nearest(p["expiry"], EXPIRIES, 0.35), _nearest(p["tenor"], VOL_TENORS, 0.3)
        if not (e and t):
            continue
        m = min(MONEYNESS, key=lambda x: abs(x - p["mny_bp"]))
        if abs(m - p["mny_bp"]) > max(15, abs(m) * 0.35):
            continue
        cells.setdefault((e, t), {}).setdefault(m, []).append(p["vol_bp"])
    out = []
    for (e, t), by in cells.items():
        out.append({"expiry": e, "tenor": t, "vols": [round(statistics.median(by[m]), 1) if m in by else None for m in MONEYNESS],
                    "n": [len(by.get(m, [])) for m in MONEYNESS]})
    order = {e: i for i, (e, _) in enumerate(EXPIRIES)}
    order_t = {t: i for i, (t, _) in enumerate(VOL_TENORS)}
    out.sort(key=lambda x: (order[x["expiry"]], order_t[x["tenor"]]))
    return out


# ------------------------------------------------------------------ one session

def reduce_session(raw_rows: list[dict], session: date) -> dict:
    """The stored reduction of one SDR rates file (pure given the rows)."""
    book = S.Book("rates", session)
    book.feed(raw_rows)
    g = collect(book.trades.values(), session)
    curves_out, built = {}, {}
    for cid, tenors in g["spot"].items():
        summ = {k: s for k, v in tenors.items() if (s := summarize(v))}
        if not summ:
            continue
        curves_out[cid] = summ
        par = par_points(summ)
        if len(par) >= 2:
            built[cid] = bootstrap(par, tau_of(cid))
    fwd_out = {cid: {k: s for k, v in cells.items() if (s := summarize(v))} for cid, cells in g["fwd"].items()}
    infl_out = {cid: {k: s for k, v in tenors.items() if (s := summarize(v))} for cid, tenors in g["infl"].items()}
    vols = swaption_rows(raw_rows, session, built)
    return {"date": session.isoformat(), "version": VERSION, "curves": curves_out, "forwards": fwd_out,
            "inflation": infl_out, "swaptions": vols, "rows": book.stats.get("rows"), "trades": len(book.trades)}


# ------------------------------------------------------------------ sessions: fixtures, kv, network

def _fixture_session(d: date) -> dict:
    """Deterministic synthetic session (FIXTURE): smooth curves with a small day-dependent shift."""
    k = d.toordinal() % 40
    shift = 0.02 * math.sin(k / 6)
    base = {"USD-SOFR": (4.20, 0.25, -0.05), "EUR-ESTR": (2.45, 0.40, 0.0), "EUR-EURIBOR": (2.60, 0.55, 0.0),
            "GBP-SONIA": (4.00, 0.30, 0.05), "JPY-TONA": (1.20, 1.80, 0.0), "CHF-SARON": (0.00, 0.60, 0.0),
            "CAD-CORRA": (2.75, 0.60, 0.0), "AUD-BBSW": (4.10, 0.70, 0.0), "MXN-TIIE": (7.50, 0.40, 0.0),
            "BRL-CDI": (14.90, -0.80, 0.0), "ZAR-ZARONIA": (6.90, 1.00, 0.0)}
    curves_out = {}
    for cid, (lvl, slope, hump) in base.items():
        cur = {}
        for lbl in MATRIX_TENORS + ["4Y", "25Y"]:
            y = YEARS[lbl]
            r = lvl + slope * (1 - math.exp(-y / 4)) + hump * y * math.exp(-y / 3) + shift
            cur[lbl] = {"rate": round(r, 6), "median": round(r, 6), "vwap": round(r, 6), "lo": round(r - 0.01, 6),
                        "hi": round(r + 0.01, 6), "n": 5 + int(y), "dropped": 0, "notional": 100.0 * (1 + int(y)),
                        "last_ts": f"{d.isoformat()}T20:00:00Z"}
        curves_out[cid] = cur
    infl = {cid: {lbl: {"rate": round(b + 0.03 * math.log(1 + YEARS[lbl]) + shift / 2, 6), "median": None, "vwap": None,
                        "lo": None, "hi": None, "n": 3, "dropped": 0, "notional": 50.0, "last_ts": f"{d.isoformat()}T20:00:00Z"}
                  for lbl in ("1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y")}
            for cid, b in (("USD-CPI", 2.3), ("EUR-HICPX", 1.9), ("GBP-RPI", 3.3), ("EUR-FRCPI", 1.7))}
    built = {cid: bootstrap(par_points(c), tau_of(cid)) for cid, c in curves_out.items()}
    vols = []
    for ccy, cid, lvl in (("USD", "USD-SOFR", 95.0), ("EUR", "EUR-EURIBOR", 75.0), ("GBP", "GBP-SONIA", 85.0)):
        for e_lbl, e in EXPIRIES[1:7]:
            for t_lbl, t in VOL_TENORS[:5]:
                f, _ = forward_swap(built[cid], e, e + t, tau_of(cid))
                if f is None:
                    continue
                for m in (-50, 0, 50):
                    vols.append({"ccy": ccy, "curve": cid, "kind": "S", "expiry": e, "tenor": float(t), "strike": round(f * 100 + m / 100, 5),
                                 "fwd": round(f * 100, 5), "mny_bp": float(m), "vol_bp": round(lvl + 8 * math.log(1 + e) - 6 * math.log(t) + abs(m) * 0.06, 2),
                                 "notional": 100.0, "ts": f"{d.isoformat()}T18:00:00Z", "package": False, "mic": "FIXT"})
    fwd = {"USD-SOFR": {f"{s}x{t}": {"rate": round(forward_swap(built["USD-SOFR"], YEARS[s], YEARS[s] + YEARS[t], A360)[0] * 100, 6),
                                     "median": None, "vwap": None, "lo": None, "hi": None, "n": 2, "dropped": 0, "notional": 100.0,
                                     "last_ts": f"{d.isoformat()}T19:00:00Z"}
                        for s in ("1Y", "2Y", "5Y") for t in ("1Y", "5Y", "10Y")}}
    return {"date": d.isoformat(), "version": VERSION, "curves": curves_out, "forwards": fwd, "inflation": infl,
            "swaptions": vols, "rows": 0, "trades": 0, "fixture": True}


def _weekdays_back(last: date, n: int) -> list[date]:
    out, d = [], last
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def last_session(now: datetime | None = None) -> date:
    return S.last_published(now or datetime.now(timezone.utc))


def compact(full: dict) -> dict:
    """The part of a session kept for history: rate and count per curve × tenor (curves, forwards, inflation)."""
    def sec(name):
        return {cid: {k: {"rate": v["rate"], "n": v["n"]} for k, v in cells.items()} for cid, cells in (full.get(name) or {}).items()}
    return {"date": full["date"], "version": VERSION, "curves": sec("curves"), "forwards": sec("forwards"),
            "inflation": sec("inflation"), "compact": True, "fixture": full.get("fixture", False)}


def _load(key: str) -> dict | None:
    hit = store.kv_get(key)
    if not hit:
        return None
    try:
        data = json.loads(hit)
    except ValueError:
        return None
    return data if data.get("version") == VERSION else None


def _missing(d: date) -> bool:
    return store.kv_get(KV_MISS + d.isoformat()) is not None


def _prune_full() -> None:
    """Keep the full reductions of the KEEP_FULL latest sessions only (the compact ones stay)."""
    keys = [r["k"] for r in store.rows("SELECT k FROM kv WHERE k LIKE ? ORDER BY k DESC", (KV_FULL + "%",))]
    old = keys[KEEP_FULL:]
    if old:
        conn = store.db()
        conn.executemany("DELETE FROM kv WHERE k = ?", [(k,) for k in old])
        conn.commit()


def _download(d: date) -> dict | None:
    blob = S.fetch(S.file_url("rates", d))
    if blob is None:
        if d < last_session() - timedelta(days=3):  # an old weekday without a file (US holiday): remember
            store.kv_set(KV_MISS + d.isoformat(), now_iso())
        return None
    data = reduce_session(list(S.rows(blob)), d)
    data["ingested_at"] = now_iso()
    store.kv_set(KV_FULL + d.isoformat(), json.dumps(data, separators=(",", ":")))
    store.kv_set(KV + d.isoformat(), json.dumps(compact(data), separators=(",", ":")))
    _prune_full()
    return data


def session(d: date, download: bool = True) -> dict | None:
    """The full reduction of session d (prints, swaptions): stored, else downloaded (None when there is no file)."""
    if config.MODE == "fixtures":
        return _fixture_session(d) if d.weekday() < 5 else None
    hit = _load(KV_FULL + d.isoformat())
    if hit or not download or _missing(d):
        return hit
    return _download(d)


def session_rates(d: date, download: bool = True) -> dict | None:
    """The compact reduction of session d (rates and counts): stored, else downloaded."""
    if config.MODE == "fixtures":
        s = _fixture_session(d) if d.weekday() < 5 else None
        return compact(s) if s else None
    hit = _load(KV + d.isoformat())
    if hit or not download or _missing(d):
        return hit
    full = _download(d)
    return compact(full) if full else None


def latest(day: str | None = None) -> dict:
    """The session on `day` (ISO) or the latest published one (falls back over up to 5 weekdays)."""
    start = date.fromisoformat(day) if day else last_session()
    for d in _weekdays_back(start, 6):
        s = session(d)
        if s:
            return s
    raise LookupError("DTCC SDR: nenhum arquivo de taxas nos últimos dias úteis / no rates file in the last weekdays")


def sessions(last: date, n: int, budget: int = BACKFILL) -> tuple[list[dict], int]:
    """Compact reductions of up to n weekday sessions ending at `last`, oldest first; downloads at most `budget`
    missing ones (the latest first) and counts the rest as pending."""
    got, pending = [], 0
    left = budget
    for d in _weekdays_back(last, n):
        s = session_rates(d, download=False)
        if s is None and config.MODE != "fixtures" and not _missing(d):
            if left > 0:
                left -= 1
                try:
                    s = session_rates(d)
                except SourceError:
                    s = None
            else:
                pending += 1
        if s:
            got.append(s)
    got.sort(key=lambda s: s["date"])
    return got, pending


# ------------------------------------------------------------------ views

def curve_label(cid: str) -> list[str]:
    if cid in CURVES:
        return [CURVES[cid][3], CURVES[cid][4]]
    return [INFLATION[cid][2], INFLATION[cid][3]]


def built_curve(s: dict, cid: str) -> M.Curve | None:
    c = (s.get("curves") or {}).get(cid)
    if not c:
        return None
    par = par_points(c)
    return bootstrap(par, tau_of(cid)) if len(par) >= 2 else None


def _rate(s: dict | None, cid: str, tenor: str, section: str = "curves") -> float | None:
    if not s:
        return None
    v = ((s.get(section) or {}).get(cid) or {}).get(tenor)
    return v.get("rate") if v else None


def _compare_sessions(now: dict, earlier: list[dict]) -> dict[str, dict | None]:
    """{"1D": session, "1W": …}: the latest stored session on or before now − N calendar days (1D = the previous one)."""
    out: dict[str, dict | None] = {}
    d0 = date.fromisoformat(now["date"])
    prior = [s for s in earlier if s["date"] < now["date"]]
    for k, n in COMPARE.items():
        cut = (d0 - timedelta(days=n)).isoformat()
        cands = [s for s in prior if s["date"] <= cut] if k != "1D" else prior
        out[k] = cands[-1] if cands else None
    return out


def matrix(now: dict, compare: dict[str, dict | None], ids: list[str], tenors=MATRIX_TENORS, section: str = "curves") -> list[dict]:
    rows = []
    for cid in ids:
        cur = (now.get(section) or {}).get(cid)
        if not cur:
            continue
        row = {"id": cid, "currency": (CURVES.get(cid) or (None, None, INFLATION.get(cid, (None, ""))[1]))[2],
               "name": curve_label(cid), "rates": [], "n": [], "chg": {}}
        for t in tenors:
            v = cur.get(t)
            row["rates"].append(v["rate"] if v else None)
            row["n"].append(v["n"] if v else 0)
        for k, s in compare.items():
            row["chg"][k] = [((r - o) * 100 if r is not None and (o := _rate(s, cid, t, section)) is not None else None)
                             for r, t in zip(row["rates"], tenors)]
        rows.append(row)
    return rows


def _meta(s: dict) -> dict:
    return {"date": s["date"], "source": "FIXTURE (sintético)" if s.get("fixture") else SOURCE, "url": None if s.get("fixture") else URL,
            "ingested_at": s.get("ingested_at"), "fixture": bool(s.get("fixture")), "file_rows": s.get("rows"), "file_trades": s.get("trades")}


METHOD = {"pt": "Taxa = mediana dos últimos 7 negócios do dia (filtrados) por prazo padrão, swaps com início à vista; curvas "
                "IBOR com perna fixa anual e curva única (aproximação). Negócios públicos do repositório DTCC, não cotações de dealer.",
          "en": "Rate = median of the day's last 7 (filtered) prints per standard tenor, spot-starting swaps; IBOR curves with an "
                "annual fixed leg and a single curve (approximation). Public DTCC repository prints, not dealer quotes."}


def _int(q, key, default, lo, hi) -> int:
    try:
        return max(lo, min(hi, int(q.get(key) or default)))
    except ValueError:
        raise ValueError(f"{key}: inteiro de {lo} a {hi} / integer from {lo} to {hi}") from None


def _day(q) -> str | None:
    d = (q.get("date") or "").strip()
    if d:
        date.fromisoformat(d)
    return d or None


def _history_for_compare(now: dict, budget: int = 2) -> list[dict]:
    """Stored sessions of the last ~5 weeks (downloads at most `budget` missing ones: 1D and 1W first)."""
    got, _ = sessions(date.fromisoformat(now["date"]), 24, budget=budget)
    return got


def h_matrix(q):
    """GET /api/swpc?kind=all|ois|ibor&ccy=&date=  — every curve at the standard tenors, Δ bp vs 1D / 1W / 1M."""
    now = latest(_day(q))
    kind = (q.get("kind") or "all").lower()
    if kind not in ("all", "ois", "ibor"):
        raise ValueError("kind: all, ois, ibor")
    ccys = {c.strip().upper() for c in (q.get("ccy") or "").split(",") if c.strip()}
    ids = [cid for cid, v in CURVES.items() if (kind == "all" or (kind == "ois") == v[7]) and (not ccys or v[2] in ccys)]
    hist = _history_for_compare(now)
    comp = _compare_sessions(now, hist)
    return {**_meta(now), "tenors": MATRIX_TENORS, "rows": matrix(now, comp, ids), "kind": kind,
            "compare_dates": {k: (s or {}).get("date") for k, s in comp.items()}, "method": METHOD, "fetched_at": now_iso()}


def h_curve(q):
    """GET /api/swpc/curve?id=USD-SOFR&date= — prints per tenor, bootstrapped curve, forward matrices, DV01."""
    cid = (q.get("id") or "USD-SOFR").upper()
    if cid not in CURVES:
        raise ValueError(f"id: {', '.join(CURVES)}")
    now = latest(_day(q))
    cur = (now.get("curves") or {}).get(cid)
    if not cur:
        raise LookupError(f"{cid}: sem negócios na sessão {now['date']} / no prints in session {now['date']}")
    curve = built_curve(now, cid)
    tau = tau_of(cid)
    tenors = [{"tenor": lbl, "years": YEARS[lbl], **cur[lbl]} for lbl, _ in TENORS if lbl in cur]
    traded = (now.get("forwards") or {}).get(cid) or {}
    return {**_meta(now), "id": cid, "name": curve_label(cid), "currency": CURVES[cid][2], "ois": CURVES[cid][7],
            "rfr": CURVES[cid][6], "tenors": tenors,
            "curve": curve_rows(curve, tau) if curve else [], "last_years": curve.last if curve else None,
            "forward_par": {"starts": ["0"] + [s for s, _ in FWD_STARTS], "tenors": FWD_TENORS,
                            "rows": forward_par_matrix(curve, tau) if curve else []},
            "forward_traded": {"starts": [s for s, _ in FWD_STARTS], "tenors": FWD_TENORS,
                               "rows": [{"start": s, "cells": [traded.get(f"{s}x{t}") for t in FWD_TENORS]} for s, _ in FWD_STARTS]},
            "fixed_leg": "ACT/360" if tau == A360 else "DU/252 (zero)" if tau == "bd" else "ACT/365 · 30/360 · ACT/ACT (τ = 1)",
            "method": METHOD, "fetched_at": now_iso()}


def h_history(q):
    """GET /api/swpc/history?id=&tenor=10Y&sessions=60 — one curve × tenor over stored sessions (backfill budget)."""
    cid = (q.get("id") or "USD-SOFR").upper()
    section = "inflation" if cid in INFLATION else "curves"
    if cid not in CURVES and cid not in INFLATION:
        raise ValueError("id: " + ", ".join([*CURVES, *INFLATION]))
    tenors = [t.strip().upper() for t in (q.get("tenor") or "2Y,10Y,30Y").split(",") if t.strip()]
    if any(t not in YEARS for t in tenors):
        raise ValueError("tenor: " + ", ".join(YEARS))
    n = _int(q, "sessions", 60, 5, MAX_SESSIONS)
    last = date.fromisoformat(latest(_day(q))["date"])
    got, pending = sessions(last, n)
    series = {t: [{"date": s["date"], "value": _rate(s, cid, t, section),
                   "n": (((s.get(section) or {}).get(cid) or {}).get(t) or {}).get("n")} for s in got] for t in tenors}
    return {"id": cid, "name": curve_label(cid), "tenors": tenors, "series": series, "sessions": len(got), "pending": pending,
            "source": SOURCE if config.MODE != "fixtures" else "FIXTURE (sintético)", "url": URL,
            "fixture": config.MODE == "fixtures", "fetched_at": now_iso(),
            "note": {"pt": f"Cada chamada baixa no máximo {BACKFILL} sessões que faltam (~1,5 MB cada); faltam {pending}.",
                     "en": f"Each call downloads at most {BACKFILL} missing sessions (~1.5 MB each); {pending} still pending."}}


INFL_TENORS = ["1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "15Y", "20Y", "30Y"]


def inflation_view(now: dict, compare: dict[str, dict | None]) -> dict:
    rows = matrix(now, compare, list(INFLATION), INFL_TENORS, "inflation")
    for r in rows:
        by = dict(zip(INFL_TENORS, r["rates"]))
        b5, b10 = by.get("5Y"), by.get("10Y")
        r["fwd5y5y"] = (((1 + b10 / 100) ** 10 / (1 + b5 / 100) ** 5) ** 0.2 - 1) * 100 if b5 is not None and b10 is not None else None
    return {"tenors": INFL_TENORS, "rows": rows}


def h_inflation(q):
    """GET /api/swpc/inflation?date= — zero-coupon inflation swap curves (US CPI-U, euro HICPxT, French CPI, UK RPI)."""
    now = latest(_day(q))
    comp = _compare_sessions(now, _history_for_compare(now))
    return {**_meta(now), **inflation_view(now, comp), "compare_dates": {k: (s or {}).get("date") for k, s in comp.items()},
            "fetched_at": now_iso(),
            "method": {"pt": "Taxa fixa dos swaps de inflação zero cupom negociados à vista (mediana dos últimos 7 por prazo); "
                             "5A5A = forward entre 5 e 10 anos, calculado.",
                       "en": "Fixed rate of spot-starting zero-coupon inflation swaps (median of the last 7 per tenor); "
                             "5y5y = forward between 5 and 10 years, computed."}}


# ------------------------------------------------------------------ vol view: SDR swaptions + MOVE + realised UST vol

def realised_normal_vol(values: list[float | None], window: int) -> float | None:
    """Annualised normal vol (bp/yr) of daily changes of a yield series in % over the last `window` changes."""
    xs = [v for v in values if v is not None]
    ch = [(b - a) * 100 for a, b in zip(xs, xs[1:])][-window:]
    if len(ch) < max(5, window // 2):
        return None
    m = sum(ch) / len(ch)
    var = sum((c - m) ** 2 for c in ch) / (len(ch) - 1)
    return math.sqrt(var * 252)


def _move() -> dict | None:
    if config.MODE == "fixtures":
        return None
    from .sources import yahoo
    h = yahoo.history("^MOVE", date.today() - timedelta(days=400))
    if (h.get("meta") or {}).get("instrument_type") not in (None, "INDEX"):
        return None
    pts = [(b[0], b[4]) for b in h["bars"] if b[4] is not None]
    if not pts:
        return None
    last = pts[-1]
    prev = pts[-2] if len(pts) > 1 else None
    yr = [v for _, v in pts[-252:]]
    return {"date": last[0], "last": last[1], "chg": last[1] - prev[1] if prev else None, "lo52": min(yr), "hi52": max(yr),
            "history": [{"date": d, "value": v} for d, v in pts[-260:]], "source": h.get("source"), "stale": h.get("stale")}


def _realised() -> dict:
    from . import fwcm
    tbl, _, _, source = fwcm.table("US", 1)
    days = sorted(tbl["rows"])
    out = []
    for lbl, y in tbl["tenors"]:
        if y not in (2, 5, 10, 30):
            continue
        i = [k for k, (_, yy) in enumerate(tbl["tenors"]) if yy == y][0]
        vals = [tbl["rows"][d][i] for d in days]
        out.append({"tenor": lbl, "years": y, "vol1m": realised_normal_vol(vals, 21), "vol3m": realised_normal_vol(vals, 63),
                    "vol1y": realised_normal_vol(vals, 250)})
    return {"rows": out, "source": source, "date": days[-1] if days else None}


def h_vol(q):
    """GET /api/swpc/vol?ccy=USD&date= — swaption ATM normal-vol grid, cube and prints; MOVE; realised UST vol."""
    ccy = (q.get("ccy") or "USD").upper()
    if ccy not in SWAPTION_CURVE:
        raise ValueError(f"ccy: {', '.join(SWAPTION_CURVE)}")
    now = latest(_day(q))
    pts = now.get("swaptions") or []
    errors = {}
    move = real = None
    try:
        move = _move()
    except (SourceError, LookupError, KeyError, ValueError, TypeError) as e:
        errors["MOVE"] = str(e)
    try:
        real = _realised()
    except (SourceError, LookupError, KeyError, ValueError, TypeError, IndexError) as e:
        errors["UST"] = str(e)
    counts = {}
    for p in pts:
        counts[p["ccy"]] = counts.get(p["ccy"], 0) + 1
    return {**_meta(now), "ccy": ccy, "atm": vol_grid(pts, ccy), "cube": {"moneyness": MONEYNESS, "rows": vol_cube(pts, ccy)},
            "prints": [p for p in pts if p["ccy"] == ccy][-400:], "counts": counts, "atm_band_bp": ATM_BAND_BP,
            "move": move, "realised": real, "errors": errors, "fetched_at": now_iso(),
            "method": {"pt": "Vol normal (Bachelier, bp/ano) implícita no prêmio de cada swaption negociada, com forward e anuidade "
                             "da curva do mesmo dia; grade ATM = mediana dos negócios a ±25 bp do forward. Estimativa a partir de "
                             "negócios públicos, não cotação.",
                       "en": "Normal (Bachelier, bp/yr) vol implied by each traded swaption's premium, with the forward and annuity "
                             "from the same day's curve; ATM grid = median of prints within ±25 bp of the forward. An estimate from "
                             "public prints, not a quote."}}


def h_policy(q):
    """GET /api/swpc/policy — implied overnight path per OIS curve: 1M…2Y OIS and 3-month forwards vs the fixing."""
    from . import rfr
    now = latest(_day(q))
    out, errors = [], {}
    for cid, v in CURVES.items():
        if not v[7] or cid not in (now.get("curves") or {}):
            continue
        curve = built_curve(now, cid)
        on = None
        if v[6]:
            try:
                on = rfr.row(v[6])
            except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
                errors[cid] = str(e)
        last = on.get("last") if on else None
        steps = []
        for lbl, t in (("3M", 0.25), ("6M", 0.5), ("9M", 0.75), ("1Y", 1.0), ("18M", 1.5), ("2Y", 2.0)):
            f = M.forward_rate(curve, t - 0.25, t, "cont") if curve else None
            fr = ((math.exp(f * 0.25) - 1) / (0.25 * (A360 if v[5] == A360 else 1.0)) * 100) if f is not None else None
            steps.append({"end": lbl, "fwd3m": fr, "vs_on_bp": (fr - last) * 100 if fr is not None and last is not None else None})
        out.append({"id": cid, "currency": v[2], "name": [v[3], v[4]], "overnight": v[6], "on_rate": last,
                    "on_date": on.get("date") if on else None, "policy": on.get("policy") if on else None,
                    "ois": {t: _rate(now, cid, t) for t in ("1M", "3M", "6M", "1Y", "2Y")}, "path": steps})
    return {**_meta(now), "rows": out, "errors": errors, "fetched_at": now_iso(),
            "method": {"pt": "Forward de 3 meses da curva OIS (simples, base da perna fixa) menos o último fixing overnight: "
                             "o caminho implícito do juro overnight (inclui prêmio a termo).",
                       "en": "3-month forward from the OIS curve (simple, fixed-leg basis) minus the latest overnight fixing: "
                             "the implied overnight path (includes a term premium)."}}


ROUTES_GET = [
    (r"^/api/swpc$", h_matrix),
    (r"^/api/swpc/curve$", h_curve),
    (r"^/api/swpc/history$", h_history),
    (r"^/api/swpc/inflation$", h_inflation),
    (r"^/api/swpc/vol$", h_vol),
    (r"^/api/swpc/policy$", h_policy),
]
