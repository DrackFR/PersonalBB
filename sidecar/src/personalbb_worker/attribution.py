"""Brinson–Fachler attribution of the LEDGER portfolio vs the Ibovespa, by sector (ATTR).

Each day t, with start-of-day sector weights w and sector returns r (p = portfolio, b = benchmark, R = total):
    allocation  A_s = (w_p,s − w_b,s)(r_b,s − R_b)
    selection   S_s = w_b,s (r_p,s − r_b,s)
    interaction I_s = (w_p,s − w_b,s)(r_p,s − r_b,s)            Σ_s (A + S + I) = R_p − R_b
A sector the portfolio does not hold takes r_p,s = r_b,s (allocation only); a sector outside the benchmark
(e.g. FIIs and ETFs, "Outros") takes r_b,s = R_b, so its whole excess return shows as interaction. Daily
effects are linked with Cariño's logarithmic factors, so the period effects add up exactly to the
compounded active return R_p − R_b.

Portfolio = the BRL securities held at each day's start (ledger replayed, quantities restated to current
shares through later SPLITs because brapi closes are in current-share units), valued at dividend-adjusted
closes: proceeds are in the returns, while cash, flows and the trade-day move from trade price to that close
are left out. It can therefore differ from PERF's TWR, which carries cash.
Benchmark = today's Ibovespa theoretical portfolio (B3), carried back with each constituent's own prices
(constant theoretical quantities: the four-monthly rebalancings and the period's corporate actions are not
replayed). Its reconstructed return is shown beside the published ^BVSP; the gap measures that approximation.
Sectors come from brapi's asset list for both sides (one taxonomy); unknown → "Outros". When the
constituents cannot be priced, only the total active return vs the published ^BVSP is given.
"""

import base64
import json
import math
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from .performance import PERIODS, business_days, carry_forward, period_start

OTHER = "Outros"
MIN_COVERAGE = 0.8   # share of the index weight that must be priced for a sector benchmark
B3_URL = "https://sistemaswebb3-listados.b3.com.br/indexProxy/indexCall/GetPortfolioDay/"


# ---------------------------------------------------------------- pure attribution

def sector_mix(values: dict[str, float], rets: dict[str, float], sector_of) -> tuple[dict[str, float], dict[str, float]]:
    """Sector weights and value-weighted sector returns from start-of-day values and the day's returns."""
    tot = sum(v for v in values.values() if v > 0)
    w: dict[str, float] = {}
    r: dict[str, float] = {}
    for t, v in values.items():
        if v <= 0 or t not in rets:
            continue
        s = sector_of(t)
        w[s] = w.get(s, 0.0) + v
        r[s] = r.get(s, 0.0) + v * rets[t]
    return {s: x / tot for s, x in w.items()}, {s: r[s] / w[s] for s in w}


def bf_day(wp: dict, rp: dict, wb: dict, rb: dict) -> tuple[float, float, dict[str, tuple[float, float, float]]]:
    """(R_p, R_b, {sector: (allocation, selection, interaction)}) for one period."""
    Rp = sum(wp[s] * rp[s] for s in wp)
    Rb = sum(wb[s] * rb[s] for s in wb)
    out = {}
    for s in set(wp) | set(wb):
        a_w, b_w = wp.get(s, 0.0), wb.get(s, 0.0)
        b_r = rb.get(s, Rb)
        p_r = rp.get(s, b_r)
        out[s] = ((a_w - b_w) * (b_r - Rb), b_w * (p_r - b_r), (a_w - b_w) * (p_r - b_r))
    return Rp, Rb, out


def _k(rp: float, rb: float) -> float:
    if abs(rp - rb) < 1e-12:
        return 1 / (1 + rp)
    return (math.log1p(rp) - math.log1p(rb)) / (rp - rb)


def link(days: list[tuple[float, float, dict]]) -> tuple[float, float, dict[str, list[float]]]:
    """Cariño linking of daily bf_day results: per-sector [A, S, I] that add up to R_p − R_b (compounded)."""
    Rp = math.prod(1 + d[0] for d in days) - 1
    Rb = math.prod(1 + d[1] for d in days) - 1
    K = _k(Rp, Rb)
    tot: dict[str, list[float]] = {}
    for rp, rb, eff in days:
        f = _k(rp, rb) / K
        for s, e in eff.items():
            acc = tot.setdefault(s, [0.0, 0.0, 0.0])
            for i in range(3):
                acc[i] += e[i] * f
    return Rp, Rb, tot


def split_factors(entries: list[dict]) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list[tuple[str, float]]] = {}
    for e in entries:
        if e["kind"] == "SPLIT" and e["ticker"] and e.get("price"):
            out.setdefault(e["ticker"], []).append((e["trade_date"], float(e["price"])))
    return out


def holdings_by_day(entries: list[dict], days: list[str]) -> list[dict[str, float]]:
    """End-of-day quantities in current-share units (BUY/SELL restated by every later SPLIT)."""
    splits = split_factors(entries)
    trades = sorted((e for e in entries if e["kind"] in ("BUY", "SELL") and e["ticker"]), key=lambda e: (e["trade_date"], e.get("id") or 0))
    out, qty, j = [], {}, 0
    for d in days:
        while j < len(trades) and trades[j]["trade_date"] <= d:
            e = trades[j]
            f = math.prod(r for sd, r in splits.get(e["ticker"], []) if sd > e["trade_date"])
            qty[e["ticker"]] = qty.get(e["ticker"], 0.0) + (1 if e["kind"] == "BUY" else -1) * float(e["qty"]) * f
            j += 1
        out.append({t: q for t, q in qty.items() if q > 1e-9})
    return out


def attribute(days: list[str], holdings: list[dict[str, float]], closes: dict[str, dict[str, float]],
              bench_weights: dict[str, float] | None, sector_of,
              historical_weights_by_date: dict[str, dict[str, float]] | None = None) -> dict:
    """Daily Brinson–Fachler over days[1:], linked. bench_weights = today's index weights (None: no sector benchmark)."""
    on = {t: carry_forward(c) for t, c in closes.items() if c}
    px = lambda t, d: on[t](date.fromisoformat(d)) if t in on else None
    last = days[-1]
    bw_now = {t: w for t, w in (bench_weights or {}).items() if px(t, last)}
    # Weights are beginning-of-day weights keyed by the preceding close. Require a complete,
    # normalised, priceable daily series before claiming historical constituent support.
    historical = bool(historical_weights_by_date) and all(
        (w := historical_weights_by_date.get(days[i - 1])) and
        all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in w.values()) and
        abs(sum(w.values()) - 1.0) < 1e-6 and
        all(px(t, days[i - 1]) and px(t, days[i]) for t, v in w.items() if v > 0)
        for i in range(1, len(days)))
    res, wsum_p, wsum_b, chain_p, chain_b, missing = [], {}, {}, {}, {}, set()
    for i in range(1, len(days)):
        d0, d1 = days[i - 1], days[i]
        vals, rets = {}, {}
        for t, q in holdings[i - 1].items():
            a, b = px(t, d0), px(t, d1)
            if a and b:
                vals[t], rets[t] = q * a, b / a - 1
            else:
                missing.add(t)
        if not vals:
            continue  # nothing held (or priced) at the start of this day
        wp, rp = sector_mix(vals, rets, sector_of)
        bvals, brets = {}, {}
        weights = historical_weights_by_date[d0] if historical else bw_now
        for t, w in weights.items():
            a, b = px(t, d0), px(t, d1)
            if a and b:
                bvals[t], brets[t] = (w if historical else w * a / px(t, last)), b / a - 1
        if bvals:
            wb, rb = sector_mix(bvals, brets, sector_of)
        else:
            wb, rb = {}, {}
        res.append(bf_day(wp, rp, wb, rb) if wb else (sum(wp[s] * rp[s] for s in wp), None, {}))
        for acc, w_, r_, ch in ((wsum_p, wp, rp, chain_p), (wsum_b, wb, rb, chain_b)):
            for s in w_:
                acc[s] = acc.get(s, 0.0) + w_[s]
                ch[s] = ch.get(s, 1.0) * (1 + r_[s])
    if not res:
        raise LookupError("sem posições com preço no período / no priced positions in the period")
    n = len(res)
    sectors = sorted(set(wsum_p) | set(wsum_b))
    if all(r[1] is not None for r in res):
        Rp, Rb, eff = link(res)
    else:  # no sector benchmark on some day: portfolio side only
        Rp, Rb, eff = math.prod(1 + r[0] for r in res) - 1, None, {}
    rows = []
    for s in sectors:
        e = eff.get(s)
        rows.append({"sector": s, "wp": wsum_p.get(s, 0.0) / n, "wb": wsum_b.get(s, 0.0) / n,
                     "rp": chain_p[s] - 1 if s in chain_p else None, "rb": chain_b[s] - 1 if s in chain_b else None,
                     "allocation": e[0] if e else None, "selection": e[1] if e else None, "interaction": e[2] if e else None,
                     "total": sum(e) if e else None})
    tot = {k: sum(r[k] for r in rows if r[k] is not None) if eff else None for k in ("allocation", "selection", "interaction", "total")}
    from .portfx import reconcile_notes
    mode = "historical_constituents" if historical else "approximate_current_constituents"
    reconstruction = {"mode": mode, "approximate": not historical, "rebalancing_omitted": not historical,
                      "reconstructed_bench_ret": Rb, "published_bench_ret": None, "approximation_gap": None,
                      "universe_label": "Ibovespa (B3)",
                      "caveat_pt": "Pesos históricos diários informados; compare com o índice publicado." if historical else "Carteira atual retroprojetada; rebalanceamentos históricos não são reproduzidos.",
                      "caveat_en": "Supplied daily historical weights; compare with the published index." if historical else "Current constituents projected backwards; historical rebalancing is omitted."}
    return {"rows": sorted(rows, key=lambda r: -(r["wp"] + r["wb"])), "totals": tot, "port_ret": Rp, "bench_ret": Rb,
            "active": Rp - Rb if Rb is not None else None, "n_days": n, "missing_prices": sorted(missing),
            "benchmark_reconstruction": reconstruction, "reconciliation_notes": reconcile_notes("brl_only", ["BRL"], attr_mode=mode)}


# ---------------------------------------------------------------- data

def ibov_weights() -> tuple[dict[str, float], str]:
    """Today's Ibovespa theoretical portfolio {ticker: weight (fraction)}: members.py when present, else B3 directly."""
    try:
        from . import members  # optional shared helper (another module); fall back to our own fetch
        w = members.weights("IBOV")
        if w:
            tot = sum(w.values())
            return {t.upper(): x / tot for t, x in w.items()}, "B3 (carteira teórica)"
    except Exception:
        pass
    from .kvcache import cached
    from .net import get_json

    def fetch():
        arg = base64.b64encode(json.dumps({"language": "pt-br", "pageNumber": 1, "pageSize": 200, "index": "IBOV",
                                           "segment": "2"}, separators=(",", ":")).encode()).decode()
        res = get_json(B3_URL + arg, "B3").get("results") or []
        return {r["cod"].strip().upper(): float(r["part"].replace(".", "").replace(",", ".")) for r in res if r.get("cod") and r.get("part")}
    w, _, _ = cached("ibov:portfolio", 12 * 3600, fetch)
    tot = sum(w.values())
    if not tot:
        raise LookupError("carteira teórica do Ibovespa vazia / Ibovespa theoretical portfolio is empty")
    return {t: x / tot for t, x in w.items()}, "B3 (carteira teórica)"


def sector_map() -> tuple[dict[str, str], str | None]:
    """{ticker: sector} from brapi's asset list (cached 6 h); movers.universe() if that fails."""
    try:
        from .sources import brapi_pro
        lst = brapi_pro.quote_list()
        return {s["stock"].upper(): s["sector"] for s in lst["stocks"] if s.get("stock") and s.get("sector")}, lst["source"]
    except Exception:
        pass
    try:
        from . import movers
        return {s["ticker"].upper(): s["sector"] for s in movers.universe() if s.get("ticker") and s.get("sector")}, "brapi"
    except Exception:
        return {}, None


def _period(q) -> str:
    p = (q.get("period") or "12M").upper()
    if p not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    return p


def h_attr(q):
    from . import ledger, stats_api           # lazy: stats_api imports app, which imports this module's routes
    period = _period(q)
    entries = [e for e in ledger._active() if (e.get("currency") or "BRL") == "BRL"]
    excluded = sorted({e["ticker"] or e["kind"] for e in ledger._active() if (e.get("currency") or "BRL") != "BRL"})
    trades = [e for e in entries if e["kind"] in ("BUY", "SELL")]
    if not trades:
        return {"empty": True, "excluded": excluded}
    today = date.today()
    first = date.fromisoformat(min(e["trade_date"] for e in trades))
    days = [d.isoformat() for d in business_days(period_start(period, first, today), today)]
    if len(days) < 2:
        return {"empty": True, "excluded": excluded}
    hold = holdings_by_day(entries, days)
    tickers = sorted({t for h in hold[:-1] for t in h})
    notes, errors = [], {}
    try:
        bw, bw_src = ibov_weights()
    except Exception as e:
        bw, bw_src = None, None
        notes.append(f"carteira teórica indisponível: {e}")
    need = sorted(set(tickers) | set(bw or {}) | {"^BVSP"})

    def one(t):
        try:
            return t, stats_api.closes(t)[0]
        except Exception as e:
            return t, e
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = dict(pool.map(one, need))
    closes = {t: v for t, v in got.items() if not isinstance(v, Exception)}
    errors = {t: str(v) for t, v in got.items() if isinstance(v, Exception) and t in tickers + ["^BVSP"]}
    ibov = closes.pop("^BVSP", None)
    coverage = None
    if bw:
        # Constituents priced over the whole period (first and last day), as a share of today's index weight.
        ok = [t for t in bw if t in closes and min(closes[t]) <= days[0]]
        coverage = sum(bw[t] for t in ok)
        if coverage < MIN_COVERAGE:
            notes.append(f"constituintes com preço cobrem só {coverage:.0%} do índice — benchmark sem setores")
            bw = None
        else:
            bw = {t: bw[t] for t in ok}
    smap, smap_src = sector_map()
    sector_of = lambda t: smap.get(t, OTHER)
    res = attribute(days, hold, {t: closes[t] for t in closes if t in tickers or (bw and t in bw)}, bw, sector_of)
    published = None
    if ibov:
        on = carry_forward(ibov)
        a, b = on(date.fromisoformat(days[0])), on(date.fromisoformat(days[-1]))
        published = b / a - 1 if a and b else None
    reconstruction = res["benchmark_reconstruction"]
    reconstruction["published_bench_ret"] = published
    reconstructed = reconstruction["reconstructed_bench_ret"]
    reconstruction["approximation_gap"] = reconstructed - published if reconstructed is not None and published is not None else None
    if res["bench_ret"] is None:
        res["bench_ret"] = published
        res["active"] = res["port_ret"] - published if published is not None else None
    held_end = hold[-1]
    return {
        **res, "period": period, "since": days[0], "until": days[-1],
        "mode": "sectors" if bw else "total",
        "bench_label": "Ibovespa (carteira teórica reconstruída)" if bw else "Ibovespa total (sem setores)",
        "bench_published": published, "bench_gap": (res["bench_ret"] - published) if bw and published is not None else None,
        "bench_coverage": coverage, "bench_source": bw_src, "sector_source": smap_src,
        "holdings": [{"ticker": t, "sector": sector_of(t), "qty": q} for t, q in sorted(held_end.items())],
        "excluded": excluded, "errors": errors, "notes": notes,
    }


ROUTES_GET = [(r"^/api/attr$", h_attr)]
