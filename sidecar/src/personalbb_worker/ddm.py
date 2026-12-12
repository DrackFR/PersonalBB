"""DDM: three-stage dividend discount model for one B3 or US stock (also .YF ids).

    D_t   = D_{t-1} × (1 + g_t)
    g_t   = g1                                   t = 1 … n1          (explicit stage)
    g_t   = g1 + (gT − g1) × k / (n2 + 1)        k = t − n1 = 1 … n2  (transition, linear fade)
    TV    = D_N × (1 + gT) / (Ke − gT)           N = n1 + n2          (terminal, needs Ke > gT)
    value = Σ D_t / (1 + Ke)^t  +  TV / (1 + Ke)^N

Inputs come from what the terminal already has: cash proceeds as DIV shows them (app.h_div; US as-declared Tiingo
amounts are restated to today's shares with the bars' split factors), the last price (app.h_security / markets.prices)
and, for the cost of equity, the same rf and beta WACC uses (Ke = rf + β × ERP). Defaults:
  d0  cash proceeds per share with data-com in the last 365 days (JCP gross);
  g1  CAGR of the calendar-year totals over up to HISTORY_YEARS complete years, capped to GROWTH_CAP;
  gT  implied inflation of the local curve (WACC's `infl`), else TERMINAL_G[market], capped to TERMINAL_CAP;
  ke  rf + β × 5 % (wacc.DEFAULT_ERP), else KE_FALLBACK[market]; n1 = 5, n2 = 5.
Rates are in % a year, in the query string and in the answer's `assumptions`; everywhere else they are fractions.
Every query parameter (d0, price, g1, n1, n2, gt, ke) overrides its default.

`model` and the functions below it are pure (no network, no database). Route via ROUTES_GET.
"""

import math
from datetime import date, timedelta
from statistics import median

from . import config, fixtures
from .net import now_iso

HISTORY_YEARS = 10
GROWTH_CAP = (-10.0, 15.0)     # % a year, near-term growth derived from the history
TERMINAL_CAP = (0.0, 6.0)      # % a year, terminal growth derived from implied inflation
TERMINAL_G = {"BR": 4.0, "US": 2.5}
KE_FALLBACK = {"BR": 16.0, "US": 10.0}
N1, N2 = 5, 5
MAX_STAGE = 40
LIMITS = {"d0": (0.0, 1e9), "price": (1e-9, 1e12), "g1": (-99.0, 200.0), "gt": (-20.0, 50.0), "ke": (0.1, 200.0),
          "n1": (0, MAX_STAGE), "n2": (0, MAX_STAGE)}
KE_STEPS = (-2.0, -1.0, 0.0, 1.0, 2.0)
GT_STEPS = (-1.0, -0.5, 0.0, 0.5, 1.0)


def _msg(code: str, pt: str, en: str) -> dict:
    return {"code": code, "pt": pt, "en": en}


# ------------------------------------------------------------------ pure math (rates as fractions)

def growth_path(g1: float, n1: int, n2: int, gt: float) -> list[tuple[str, float]]:
    return [("explicit", g1)] * n1 + [("transition", g1 + (gt - g1) * k / (n2 + 1)) for k in range(1, n2 + 1)]


def value(d0: float, g1: float, n1: int, n2: int, gt: float, ke: float) -> dict | None:
    """Present value by stage and the projected path; None when Ke ≤ gT (the terminal value diverges)."""
    if ke <= gt or ke <= -1:
        return None
    d, df, pv = d0, 1.0, {"explicit": 0.0, "transition": 0.0}
    path = []
    for t, (stage, g) in enumerate(growth_path(g1, n1, n2, gt), 1):
        d *= 1 + g
        df /= 1 + ke
        pv[stage] += d * df
        path.append({"t": t, "stage": stage, "growth": g, "dividend": d, "discount": df, "pv": d * df})
    tv = d * (1 + gt) / (ke - gt)
    return {"value": pv["explicit"] + pv["transition"] + tv * df, "pv_explicit": pv["explicit"],
            "pv_transition": pv["transition"], "terminal_value": tv, "pv_terminal": tv * df,
            "terminal_dividend": d * (1 + gt), "path": path}


def _bisect(f, lo: float, hi: float) -> float | None:
    """Root of a monotonic f in [lo, hi]; None when the ends do not bracket one."""
    a, b = f(lo), f(hi)
    if a == 0:
        return lo
    if b == 0:
        return hi
    if (a > 0) == (b > 0):
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if (f(mid) > 0) == (a > 0):
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-10:
            break
    return (lo + hi) / 2


def implied_growth(price: float, d0: float, n1: int, n2: int, gt: float, ke: float) -> float | None:
    """Near-term growth g1 (searched in −99 % … 200 %) that makes the value equal the price."""
    if not (price and d0 > 0 and n1 + n2 > 0 and ke > gt):
        return None
    return _bisect(lambda g: value(d0, g, n1, n2, gt, ke)["value"] - price, -0.99, 2.0)


def implied_ke(price: float, d0: float, g1: float, n1: int, n2: int, gt: float) -> float | None:
    """Cost of equity (searched from just above gT to 500 %) that makes the value equal the price."""
    if not (price and d0 > 0):
        return None
    return _bisect(lambda r: value(d0, g1, n1, n2, gt, r)["value"] - price, gt + 1e-9, 5.0)


def annual_totals(items: list[dict], today: date, history_start: str | None = None) -> list[dict]:
    """Calendar-year sums of the proceeds (by data-com) for complete years, gaps as 0. `history_start` (first day the
    source covers, when its history is a window): a year the window starts inside is dropped as partial."""
    totals: dict[int, list] = {}
    for it in items:
        day, rate = it.get("ex_date") or "", it.get("rate")
        if rate is None or len(day) < 4 or int(day[:4]) >= today.year:
            continue
        t = totals.setdefault(int(day[:4]), [0.0, 0])
        t[0] += rate
        t[1] += 1
    if not totals:
        return []
    first = min(totals)
    if history_start and history_start[:4] >= str(first) and history_start[5:] > "01-15":
        first = int(history_start[:4]) + 1
    first = max(first, today.year - HISTORY_YEARS)
    return [{"year": y, "total": totals.get(y, [0.0, 0])[0], "payments": totals.get(y, [0.0, 0])[1]}
            for y in range(first, today.year)]


def history_growth(history: list[dict]) -> dict | None:
    """CAGR from the first paying year to the last complete year; None with less than 2 years apart or a zero end."""
    paying = [h for h in history if h["total"] > 0]
    if not paying or not history or history[-1]["total"] <= 0:
        return None
    a, b = paying[0], history[-1]
    years = b["year"] - a["year"]
    if years < 1:
        return None
    return {"cagr": (b["total"] / a["total"]) ** (1 / years) - 1, "from": a["year"], "to": b["year"], "years": years}


def trailing(items: list[dict], today: date) -> float:
    lo, hi = (today - timedelta(days=365)).isoformat(), today.isoformat()
    return sum(it["rate"] for it in items if it.get("rate") is not None and lo < (it.get("ex_date") or "") <= hi)


def _param(q: dict, key: str) -> float | None:
    raw = q.get(key)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        v = float(str(raw).replace(",", "."))
    except ValueError:
        v = math.nan
    lo, hi = LIMITS[key]
    if not (math.isfinite(v) and lo <= v <= hi) or (key in ("n1", "n2") and v != int(v)):
        raise ValueError(f"{key}={raw}: fora do intervalo {lo:g}…{hi:g} / out of range {lo:g}…{hi:g}")
    return v


def _irregular(history: list[dict], d0: float) -> bool:
    totals = [h["total"] for h in history]
    if len(totals) < 2:
        return False
    if any(x == 0 for x in totals):
        return True
    jumps = sum(1 for a, b in zip(totals, totals[1:]) if abs(b / a - 1) > 0.5)
    return jumps >= 2 or d0 > 1.5 * median(totals)


def model(items: list[dict], price: float | None, today: date, market: str = "BR", q: dict | None = None,
          ke_default: tuple[float, str] | None = None, gt_default: tuple[float, str] | None = None,
          history_start: str | None = None) -> dict:
    """The whole answer from plain inputs. ke_default / gt_default: (value in %, source) derived from data, else the
    stated fallbacks. q: the query parameters (rates in %)."""
    q = q or {}
    mk = "US" if market == "US" else "BR"
    history = annual_totals(items, today, history_start)
    ttm = trailing(items, today)
    warnings, reasons = [], {}

    gh = history_growth(history)
    gt_val, gt_src = gt_default or (TERMINAL_G[mk], f"premissa padrão ({mk}) / default assumption ({mk})")
    gt_val = min(max(gt_val, TERMINAL_CAP[0]), TERMINAL_CAP[1])
    ke_val, ke_src = ke_default or (KE_FALLBACK[mk], f"premissa padrão ({mk}) / default assumption ({mk})")
    gt_user = _param(q, "gt")
    if gh:
        raw = gh["cagr"] * 100
        g1_val = min(max(raw, GROWTH_CAP[0]), GROWTH_CAP[1])
        g1_src = f"CAGR {gh['from']}–{gh['to']}: {raw:.1f}%" + (
            f" (limitado a / capped to {GROWTH_CAP[0]:g}…{GROWTH_CAP[1]:g}%)" if raw != g1_val else "")
    else:
        g1_val = gt_val if gt_user is None else gt_user
        g1_src = "sem CAGR: igual ao crescimento terminal / no CAGR: same as terminal growth"
        reasons["cagr"] = _msg("no_cagr", "histórico insuficiente (ou último ano sem proventos) para calcular o CAGR",
                               "not enough history (or no payment in the last year) to compute a CAGR")

    defaults = {
        "d0": (ttm if ttm > 0 else None, "proventos por ação em 12 meses (data-com) / trailing 12-month proceeds per share"),
        "g1": (g1_val, g1_src), "n1": (N1, "padrão / default"), "n2": (N2, "padrão / default"),
        "gt": (gt_val, gt_src), "ke": (ke_val, ke_src), "price": (price, "último preço / last price"),
    }
    assumptions = {}
    for k, (dflt, src) in defaults.items():
        u = _param(q, k)
        v = dflt if u is None else u
        if k in ("n1", "n2"):
            v = int(v)
        assumptions[k] = {"value": v, "default": dflt, "source": src, "edited": u is not None}

    d0, px = assumptions["d0"]["value"], assumptions["price"]["value"]
    n1, n2 = assumptions["n1"]["value"], assumptions["n2"]["value"]
    g1, gt, ke = (assumptions[k]["value"] / 100 for k in ("g1", "gt", "ke"))

    if not d0:
        warnings.append(_msg("no_dividends", "Sem proventos em dinheiro nos últimos 12 meses: o DDM não se aplica.",
                             "No cash dividends in the last 12 months: the DDM does not apply."))
        reasons["value"] = _msg("no_dividends", "sem dividendo de partida (12 meses)", "no starting dividend (12 months)")
    if len(history) < 3:
        warnings.append(_msg("short_history", f"Menos de 3 anos completos de histórico ({len(history)}).",
                             f"Fewer than 3 complete years of history ({len(history)})."))
    if _irregular(history, d0 or 0):
        warnings.append(_msg("irregular", "Pagador irregular (ano sem provento, variações fortes ou 12 meses muito acima do usual): o ponto de partida pode distorcer o valor.",
                             "Irregular payer (a year without payment, large swings or 12 months far above usual): the starting point may distort the value."))
    if n1 and g1 >= ke:
        warnings.append(_msg("g1_ke", "O crescimento de curto prazo é maior ou igual ao custo do capital próprio.",
                             "Near-term growth is at or above the cost of equity."))
    if gt >= ke:
        warnings.append(_msg("gt_ke", "Crescimento terminal maior ou igual ao custo do capital próprio: o valor terminal diverge.",
                             "Terminal growth at or above the cost of equity: the terminal value diverges."))
        reasons.setdefault("value", _msg("gt_ke", "crescimento terminal ≥ Ke", "terminal growth ≥ cost of equity"))

    res = value(d0, g1, n1, n2, gt, ke) if d0 else None
    result = {k: (res[k] if res else None) for k in
              ("value", "pv_explicit", "pv_transition", "pv_terminal", "terminal_value", "terminal_dividend")}
    result["upside"] = res["value"] / px - 1 if res and px else None
    if not px:
        reasons["price"] = _msg("no_price", "preço indisponível", "price unavailable")

    ig = implied_growth(px, d0, n1, n2, gt, ke) if d0 and px else None
    ik = implied_ke(px, d0, g1, n1, n2, gt) if d0 and px else None
    result["implied_growth"], result["implied_ke"] = ig, ik
    if ig is None:
        reasons["implied_growth"] = _msg("no_root", "sem preço, sem dividendo, sem anos de crescimento, Ke ≤ g terminal ou fora de −99%…200%",
                                         "no price, no dividend, no growth years, Ke ≤ terminal g or outside −99%…200%")
    if ik is None:
        reasons["implied_ke"] = _msg("no_root", "sem preço, sem dividendo ou sem solução até 500%",
                                     "no price, no dividend or no solution up to 500%")

    path = [{**p, "year": today.year + p["t"]} for p in res["path"]] if res else []
    kes = [assumptions["ke"]["value"] + s for s in KE_STEPS]
    gts = [assumptions["gt"]["value"] + s for s in GT_STEPS]
    cell = lambda k, g: (value(d0, g1, n1, n2, g / 100, k / 100) or {}).get("value") if d0 else None
    return {"assumptions": assumptions, "history": history, "history_growth": gh, "ttm": ttm, "result": result,
            "path": path, "sensitivity": {"ke": kes, "gt": gts, "values": [[cell(k, g) for g in gts] for k in kes]},
            "reasons": reasons, "warnings": warnings}


# ------------------------------------------------------------------ data (the terminal's own)

def split_restated(items: list[dict], bars: list[dict]) -> list[dict]:
    """US proceeds are as declared: divide by the splits after their ex date (bar field `split_adj`, markets.prices)."""
    days = [(b["date"], b.get("split_adj") or 1.0) for b in bars]
    out = []
    for it in items:
        f = next((k for d, k in days if d >= (it.get("ex_date") or "")), 1.0)
        out.append({**it, "rate": it["rate"] / f} if it.get("rate") is not None and f != 1.0 else it)
    return out


def inputs(ticker: str) -> dict:
    """{security, items, price, price_date, history_start, market, source, price_source, errors, stale}."""
    from . import app, markets
    t = ticker.upper()
    r = markets.route(t)
    errors: list[str] = []
    if r is not None:
        if r.market not in ("US", "YF"):
            raise LookupError(f"DDM cobre ações da B3, dos EUA e .YF, não {t} / DDM covers B3, US and .YF stocks, not {t}")
        p = markets.prices(r)
        bars = [b for b in p["bars"] if b.get("close") is not None]
        items = split_restated(p["dividends"], bars) if r.market == "US" else p["dividends"]
        last = bars[-1] if bars else None
        return {"security": p["security"], "items": items, "price": last["close"] if last else None,
                "price_date": last["date"] if last else None, "history_start": bars[0]["date"] if bars else None,
                "market": "US" if r.market == "US" else "BR" if p["security"].get("currency") == "BRL" else "US",
                "source": " + ".join(p["sources"]) or "—", "price_source": last.get("source") if last else None,
                "errors": p.get("errors") or [], "stale": bool(p.get("stale_reason"))}
    d = app.h_div({}, t)
    price = day = src = None
    try:
        quote = app.h_security({}, t).get("quote") or {}
        price, day, src = quote.get("price"), str(quote.get("time") or "")[:10] or None, quote.get("source")
    except Exception as e:
        errors.append(str(e))
    return {"security": d["security"], "items": d["items"], "price": price, "price_date": day, "history_start": None,
            "market": "BR", "source": d["source"], "price_source": src, "errors": errors, "stale": bool(d.get("stale"))}


def rate_defaults(ticker: str, market: str) -> tuple[tuple[float, str] | None, tuple[float, str] | None, list[str]]:
    """(ke default, terminal-growth default, errors) from the rf, implied inflation and beta WACC uses."""
    if config.MODE == "fixtures" or ticker == fixtures.TICKER:
        return None, None, []
    from . import markets, wacc
    r = markets.route(ticker)
    if r is not None and r.market != "US":  # no local curve for other exchanges: stated fallbacks
        return None, None, []
    out, errors = {}, {}
    (wacc._rates_us if r else wacc._rates_br)(out, errors)
    wacc._beta(ticker, out, errors)
    rf, beta, infl = ((out.get(k) or {}).get("value") for k in ("rf", "beta", "infl"))
    ke = gt = None
    if rf is not None and beta is not None and rf + beta * wacc.DEFAULT_ERP > 0:
        ke = (round(rf + beta * wacc.DEFAULT_ERP, 2),
              f"CAPM: rf {rf:.2f}% + β {beta:.2f} × ERP {wacc.DEFAULT_ERP:g}% (WACC)")
    if infl is not None:
        gt = (round(infl, 2), f"inflação implícita / implied inflation {infl:.2f}% "
                              f"(limite / cap {TERMINAL_CAP[0]:g}…{TERMINAL_CAP[1]:g}%)")
    return ke, gt, list(errors.values())


def h_ddm(q, ticker):
    t = ticker.upper()
    for k in LIMITS:
        _param(q, k)  # a bad parameter fails before any fetch
    data = inputs(t)
    ke, gt, errors = rate_defaults(t, data["market"])
    out = model(data["items"], data["price"], date.today(), data["market"], q, ke, gt, data["history_start"])
    sec = data["security"]
    return {"ticker": sec.get("ticker") or t, "name": sec.get("name"), "market": data["market"],
            "currency": sec.get("currency") or "BRL", "source": data["source"], "price_source": data["price_source"],
            "price_date": data["price_date"], "stale": data["stale"], "errors": [*data["errors"], *errors],
            "computed_at": now_iso(), **out}


ROUTES_GET = [(r"^/api/ddm/([A-Za-z0-9._^=\-]+)$", h_ddm)]
