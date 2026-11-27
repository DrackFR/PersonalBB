"""Deribit crypto volatility, option chains, DVOL index and futures term structure/basis (BTC & ETH).

Routes:
  GET /api/deribit/overview/<currency>  — DVOL + HV history, ATM IV term structure (with 25Δ RR/BF),
                                          futures term structure & annualized basis, OI by strike & max pain
  GET /api/deribit/chain/<currency>     — full option chain (optionally filtered to one expiry)

Also exposes `deribit_surface(currency, q)` so volsurface.py (`BTC IVS` / `ETH IVS`) renders live crypto vol surfaces
in the exact same IVS 3D / Term / Skew / Vol Table / Prices interface as B3 options.
"""

import math
import statistics
from collections import defaultdict
from datetime import date, timedelta

from . import config
from .net import SourceError, now_iso
from .sources import deribit


def _today() -> date:
    return date.today()


def _flag(q: dict, key: str) -> bool:
    return str(q.get(key) or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def _call_delta(F: float, K: float, T: float, iv: float) -> float | None:
    """Black-76 call delta e^(-rT) N(d1) with r=0 (Deribit crypto inverse options use forward F)."""
    if not (F and K and T and iv) or F <= 0 or K <= 0 or T <= 0 or iv <= 0:
        return None
    d1 = (math.log(F / K) + 0.5 * iv * iv * T) / (iv * math.sqrt(T))
    return _cdf(d1)


def _interp(xs: list[float], ys: list[float], x: float) -> float | None:
    if not xs or x < xs[0] or x > xs[-1]:
        return None
    for i in range(1, len(xs)):
        if x <= xs[i]:
            x0, x1 = xs[i - 1], xs[i]
            return ys[i] if x1 == x0 else ys[i - 1] + (ys[i] - ys[i - 1]) * (x - x0) / (x1 - x0)
    return ys[-1]


def _by_delta(smile: list[dict], target: float) -> float | None:
    pts = sorted((p["delta_call"], p["iv"]) for p in smile if p.get("delta_call") is not None)
    xs, ys = [], []
    for x, y in pts:
        if not xs or x > xs[-1]:
            xs.append(x)
            ys.append(y)
    return _interp(xs, ys, target)


def _atm_iv(smile: list[dict]) -> tuple[float | None, bool]:
    pts = sorted((p["k"], p["iv"]) for p in smile)
    if not pts:
        return None, False
    ks, ivs = [p[0] for p in pts], [p[1] for p in pts]
    v = _interp(ks, ivs, 0.0)
    if v is not None:
        return v, False
    k, iv = min(pts, key=lambda p: abs(p[0]))
    return (iv, True) if abs(k) <= 0.08 else (None, False)


# ------------------------------------------------------------------ pure builders (fixture-testable)

def build_futures_curve(futs: list[dict], today: date | None = None) -> tuple[float | None, list[dict]]:
    """Compute spot/index reference and futures term structure + annualized basis. Pure."""
    td = today or _today()
    perp = next((f for f in futs if f.get("is_perp")), None)
    spot = (perp.get("index_price") if perp else None) or next((f.get("index_price") for f in futs if f.get("index_price")), None)
    if not spot and perp:
        spot = perp.get("mark_price")
    out: list[dict] = []
    for f in futs:
        mark = f.get("mark_price")
        ref = f.get("index_price") or spot
        dte = None
        basis_pct = None
        basis_ann = None
        if f.get("is_perp"):
            dte = 0
            if mark and ref and ref > 0:
                basis_pct = round((mark / ref - 1.0) * 100.0, 4)
        elif f.get("expiry"):
            dte = (date.fromisoformat(f["expiry"]) - td).days
            if mark and ref and ref > 0:
                basis_pct = round((mark / ref - 1.0) * 100.0, 3)
                if dte > 0:
                    basis_ann = round((mark / ref - 1.0) * (365.0 / dte) * 100.0, 2)
        out.append({
            "symbol": f["symbol"],
            "expiry": f["expiry"],
            "is_perp": bool(f.get("is_perp")),
            "dte": dte,
            "mark": mark,
            "spot": ref,
            "bid": f.get("bid_price"),
            "ask": f.get("ask_price"),
            "basis_pct": basis_pct,
            "basis_ann": basis_ann,
            "open_interest": f.get("open_interest") or 0.0,
            "volume_usd": f.get("volume_usd") or 0.0,
            "funding_8h": f.get("funding_8h"),
            "funding_ann": round(f["funding_8h"] * 3 * 365 * 100, 2) if f.get("funding_8h") is not None else None,
        })
    return spot, out


def build_option_analytics(opts: list[dict], spot: float | None = None, today: date | None = None) -> dict:
    """Group Deribit options by expiry: OTM smile, ATM IV, 25Δ RR/BF, term structure, OI by strike & max pain. Pure."""
    td = today or _today()
    by_exp: dict[str, list[dict]] = defaultdict(list)
    for o in opts:
        if o.get("expiry") and o.get("strike"):
            by_exp[o["expiry"]].append(o)

    term: list[dict] = []
    smiles: dict[str, list[dict]] = {}
    oi_calls_total = 0.0
    oi_puts_total = 0.0
    oi_by_strike: dict[float, dict] = {}

    for exp in sorted(by_exp):
        dte = (date.fromisoformat(exp) - td).days
        if dte <= 0:
            continue
        T = dte / 365.0
        rows = by_exp[exp]
        unds = [r["underlying_price"] for r in rows if r.get("underlying_price")]
        fwd = statistics.median(unds) if unds else spot
        if not fwd or fwd <= 0:
            continue
        smile: list[dict] = []
        c_oi = p_oi = vol_usd = 0.0
        for r in rows:
            k_strike = r["strike"]
            oi = r.get("open_interest") or 0.0
            vol_usd += r.get("volume_usd") or 0.0
            st_row = oi_by_strike.setdefault(k_strike, {"strike": k_strike, "calls_oi": 0.0, "puts_oi": 0.0})
            if r["side"] == "call":
                c_oi += oi
                st_row["calls_oi"] += oi
            else:
                p_oi += oi
                st_row["puts_oi"] += oi
            iv = r.get("mark_iv")
            if not iv or not (0.02 <= iv <= 5.0):
                continue
            otm = (r["side"] == "put" and k_strike <= fwd) or (r["side"] == "call" and k_strike >= fwd)
            if not otm:
                continue
            log_m = math.log(k_strike / fwd)
            if abs(log_m) > 1.2:
                continue
            dc = _call_delta(fwd, k_strike, T, iv)
            smile.append({
                "strike": k_strike, "k": round(log_m, 5), "mnyf": round(k_strike / fwd, 4),
                "iv": round(iv, 5), "iv_pct": round(iv * 100.0, 2), "side": r["side"],
                "delta_call": round(dc, 4) if dc is not None else None,
                "oi": oi, "symbol": r["symbol"], "origin": "source",
            })
        smile.sort(key=lambda p: p["strike"])
        oi_calls_total += c_oi
        oi_puts_total += p_oi
        atm, atm_extrap = _atm_iv(smile)
        c25, p25 = _by_delta(smile, 0.25), _by_delta(smile, 0.75)
        rr25 = round((c25 - p25) * 100.0, 2) if c25 is not None and p25 is not None else None
        bf25 = round(((c25 + p25) / 2.0 - atm) * 100.0, 2) if c25 is not None and p25 is not None and atm is not None else None
        term.append({
            "expiry": exp, "dte": dte, "t": round(T, 5), "forward": round(fwd, 2),
            "atm_iv": round(atm, 5) if atm is not None else None,
            "atm_iv_pct": round(atm * 100.0, 2) if atm is not None else None,
            "atm_extrapolated": atm_extrap,
            "w": round(atm * atm * T, 6) if atm is not None else None,
            "rr25_pp": rr25, "bf25_pp": bf25,
            "oi_calls": round(c_oi, 2), "oi_puts": round(p_oi, 2),
            "pc_ratio": round(p_oi / c_oi, 3) if c_oi > 0 else None,
            "volume_usd": round(vol_usd, 2), "n_series": len(rows), "n_smile": len(smile),
        })
        smiles[exp] = smile

    # Forward vol between consecutive expiries
    for i, t in enumerate(term):
        t["fwd_vol_pct"] = None
        t["calendar_arb"] = False
        if i > 0 and t["w"] is not None and term[i - 1]["w"] is not None:
            dw = t["w"] - term[i - 1]["w"]
            dt = t["t"] - term[i - 1]["t"]
            if dt > 0:
                if dw < -1e-6:
                    t["calendar_arb"] = True
                elif dw >= 0:
                    t["fwd_vol_pct"] = round(math.sqrt(dw / dt) * 100.0, 2)

    # OI by strike (sorted) & max pain across all active strikes
    strike_rows = sorted(oi_by_strike.values(), key=lambda x: x["strike"])
    for r in strike_rows:
        r["calls_oi"] = round(r["calls_oi"], 2)
        r["puts_oi"] = round(r["puts_oi"], 2)
        r["total_oi"] = round(r["calls_oi"] + r["puts_oi"], 2)
    max_pain = None
    if strike_rows and len(strike_rows) <= 400:
        best_loss = None
        for cand in strike_rows:
            s_px = cand["strike"]
            loss = sum(max(0.0, s_px - r["strike"]) * r["calls_oi"] + max(0.0, r["strike"] - s_px) * r["puts_oi"]
                       for r in strike_rows)
            if best_loss is None or loss < best_loss:
                best_loss, max_pain = loss, s_px

    return {
        "term": term,
        "smiles": smiles,
        "oi_calls": round(oi_calls_total, 2),
        "oi_puts": round(oi_puts_total, 2),
        "oi_total": round(oi_calls_total + oi_puts_total, 2),
        "pc_ratio": round(oi_puts_total / oi_calls_total, 3) if oi_calls_total > 0 else None,
        "oi_by_strike": sorted(strike_rows, key=lambda x: -x["total_oi"])[:30],
        "max_pain": max_pain,
    }


def _realized_vol_fallback(ccy: str, days: int) -> tuple[list[dict], str]:
    """30-day rolling realized vol from daily crypto spot candles when Deribit HV is empty."""
    try:
        from .app import h_prices
        d = h_prices({"years": "2"}, f"{ccy}-USD.CRYPTO")
        bars = [b for b in (d.get("bars") or []) if b.get("close") and b["close"] > 0]
        if len(bars) < 32:
            return [], "indisponível"
        rets = [(bars[i]["date"][:10], math.log(bars[i]["close"] / bars[i - 1]["close"])) for i in range(1, len(bars))]
        out = []
        win = 30
        for i in range(win - 1, len(rets)):
            w = [r[1] for r in rets[i - win + 1: i + 1]]
            sd = statistics.stdev(w) * math.sqrt(365.0) * 100.0
            out.append({"date": rets[i][0], "hv": round(sd, 2)})
        return out[-days:], "realizada 30d (spot)"
    except Exception:  # noqa: BLE001 — optional fallback
        return [], "indisponível"


# ------------------------------------------------------------------ IVS integration (volsurface.py)

def deribit_surface(currency: str, params: dict) -> dict:
    """Build the exact volsurface.py Surface payload from Deribit live option chains (for BTC IVS / ETH IVS)."""
    from . import volsurface as vs
    ccy = deribit.norm_currency(currency)
    force = bool(params.get("refresh"))
    opts, ingested, stale = deribit.option_book(ccy, force=force)
    futs, _, _ = deribit.future_book(ccy, force=force)
    today = _today()
    spot, _ = build_futures_curve(futs, today)
    if not spot:
        unds = [o["underlying_price"] for o in opts if o.get("underlying_price")]
        spot = statistics.median(unds) if unds else None
    if not spot:
        raise LookupError(f"{ccy}: sem preço de referência na Deribit / {ccy}: no reference spot on Deribit")

    by_exp: dict[str, list[dict]] = defaultdict(list)
    for o in opts:
        if o.get("expiry") and (date.fromisoformat(o["expiry"]) - today).days >= max(1, int(params.get("min_du", 3))):
            by_exp[o["expiry"]].append(o)
    all_exps = sorted(by_exp.keys())
    picked = all_exps[: max(1, min(12, int(params.get("n", 6))))]
    trade_date = today.isoformat()
    span = float(params.get("span", vs.SPAN_DEFAULT))
    nodes = vs.grid_nodes(span)

    expiries = []
    excluded_total: dict[str, int] = {}
    for exp in picked:
        dte = (date.fromisoformat(exp) - today).days
        T = dte / 365.0
        rows = by_exp[exp]
        unds = [r["underlying_price"] for r in rows if r.get("underlying_price")]
        fwd = statistics.median(unds) if unds else spot
        points = []
        smile = []
        excl: dict[str, int] = {}
        for r in rows:
            k_strike = r["strike"]
            mny = k_strike / spot
            mnyf = k_strike / fwd
            iv = r.get("mark_iv")
            otm = (r["side"] == "put" and k_strike <= fwd) or (r["side"] == "call" and k_strike >= fwd)
            reason = None
            if iv is None or not (vs.IV_SANE[0] < iv < vs.IV_SANE[1]):
                reason = "no_iv"
            dc = _call_delta(fwd, k_strike, T, iv) if not reason else None
            if reason:
                excl[reason] = excl.get(reason, 0) + 1
                excluded_total[reason] = excluded_total.get(reason, 0) + 1
            elif otm:
                smile.append({
                    "strike": k_strike, "k": math.log(mnyf), "mny": mny, "mnyf": mnyf,
                    "iv": iv, "origin": "source", "side": r["side"], "delta_call": dc, "symbol": r["symbol"],
                })
            points.append({
                "symbol": r["symbol"], "side": r["side"], "strike": k_strike, "mny": mny, "mnyf": mnyf,
                "price": r.get("mark_usd"), "basis": "mark", "bid": r.get("bid_usd"), "ask": r.get("ask_usd"),
                "close": r.get("last_usd"), "quote_date": trade_date, "volume": r.get("volume"),
                "oi": r.get("open_interest"), "style": "european", "iv": None if reason else iv,
                "origin": None if reason else "source", "iv_bs": None, "iv_source": iv,
                "excluded": reason, "delta_call": dc, "otm": otm,
            })
        smile.sort(key=lambda p: p["strike"])
        atm, atm_ext = _atm_iv(smile)
        c25, p25 = _by_delta(smile, 0.25), _by_delta(smile, 0.75)
        rr25 = (c25 - p25) if c25 is not None and p25 is not None else None
        bf25 = ((c25 + p25) / 2.0 - atm) if c25 is not None and p25 is not None and atm is not None else None
        expiries.append({
            "expiry": exp, "monthly": True, "trade_date": trade_date, "du": dte, "t": T,
            "rate_annual": 0.0, "rate_kind": "deribit", "forward": fwd, "fwd_used": "spot", "q": 0.0,
            "parity": None, "smile": smile, "atm_iv": atm, "atm_extrapolated": atm_ext,
            "iv_25c": c25, "iv_25p": p25, "rr25": rr25, "bf25": bf25, "points": points,
            "n_series": len(rows), "n_smile": len(smile), "excluded": excl,
            "origins": {"bs": 0, "source": len(smile)},
        })

    usable = [e for e in expiries if e["n_smile"] >= 2]
    ivs = [x["iv"] for e in usable for x in e["smile"]]
    return {
        "underlying": f"{ccy}-USD.CRYPTO", "spot": spot, "spot_source": "Deribit index",
        "trade_date": trade_date, "params": params, "expirations": all_exps, "expiries": expiries,
        "term": vs.term_structure(expiries),
        "grid": {"mny": nodes, "rows": vs.surface_grid(usable, nodes)},
        "iv_range": [min(ivs), max(ivs)] if ivs else None,
        "rates": {"kind": "override", "annual": 0.0, "session": trade_date, "source": "Deribit (forward-based)"},
        "excluded": excluded_total,
        "n_points": sum(e["n_smile"] for e in expiries), "n_series": sum(e["n_series"] for e in expiries),
        "source": deribit.SOURCE, "ingested_at": ingested, "stale": stale, "errors": [], "fixture": False,
        "notes": {
            "pt": ["Cadeia de opções cripto ao vivo da Deribit (mark_iv por contrato; T = dias corridos/365; forward = preço do futuro implícito da Deribit; prêmios convertidos em USD).",
                   "Sorriso = lado fora do dinheiro (puts abaixo do forward, calls acima). Nada é extrapolado."],
            "en": ["Live crypto option chain from Deribit (per-contract mark_iv; T = calendar days/365; forward = Deribit underlying futures price; premiums converted to USD).",
                   "Smile = out-of-the-money side (puts below forward, calls above). Nothing is extrapolated."],
        },
    }


# ------------------------------------------------------------------ routes

def _fixture_overview(ccy: str, days: int) -> dict:
    td = date(2026, 11, 26)
    spot = 92000.0 if ccy == "BTC" else 3400.0
    dvol_rows = [{"date": (td - timedelta(days=days - 1 - i)).isoformat(), "open": 52.0 + (i % 7) * 0.6,
                  "high": 54.0 + (i % 7) * 0.6, "low": 50.5 + (i % 7) * 0.6, "close": 52.5 + (i % 7) * 0.6}
                 for i in range(min(days, 30))]
    hv_rows = [{"date": r["date"], "hv": round(r["close"] - 4.2, 2)} for r in dvol_rows]
    futs = [
        {"symbol": f"{ccy}-PERPETUAL", "currency": ccy, "expiry": None, "is_perp": True,
         "mark_price": spot * 1.0005, "index_price": spot, "open_interest": 8e8, "volume_usd": 4e8, "funding_8h": 0.0001},
        {"symbol": f"{ccy}-25DEC26", "currency": ccy, "expiry": "2026-12-25", "is_perp": False,
         "mark_price": spot * 1.008, "index_price": spot, "open_interest": 3e8, "volume_usd": 1e8, "funding_8h": None},
    ]
    _, fcurve = build_futures_curve(futs, td)
    opts = []
    for exp in ("2026-12-25", "2027-03-26"):
        for mult in (0.85, 0.92, 1.0, 1.08, 1.15):
            k = round(spot * mult, -2 if ccy == "BTC" else -1)
            for side in ("call", "put"):
                iv = 0.54 + abs(mult - 1.0) * 0.4 + (0.02 if side == "put" else 0.0)
                opts.append({"symbol": f"{ccy}-{exp}-{int(k)}-{side[0].upper()}", "currency": ccy, "expiry": exp,
                             "strike": k, "side": side, "underlying_price": spot * 1.005, "mark_iv": iv,
                             "mark_iv_pct": iv * 100, "open_interest": 120.0, "volume_usd": 500000.0})
    an = build_option_analytics(opts, spot, td)
    return {
        "currency": ccy, "spot": spot, "dvol_now": dvol_rows[-1]["close"], "dvol_prev": dvol_rows[-2]["close"],
        "dvol_chg": round(dvol_rows[-1]["close"] - dvol_rows[-2]["close"], 2), "dvol_pctile": 55.0,
        "hv_now": hv_rows[-1]["hv"], "hv_source": "FIXTURE", "iv_hv_spread": round(dvol_rows[-1]["close"] - hv_rows[-1]["hv"], 2),
        "dvol_series": dvol_rows, "hv_series": hv_rows, "futures": fcurve, **an,
        "source": "FIXTURE", "ingested_at": now_iso(), "stale": False, "errors": [], "fixture": True,
    }


def h_overview(q, currency):
    ccy = deribit.norm_currency(currency)
    days = max(14, min(365, int(q.get("days") or 90)))
    force = _flag(q, "refresh")
    if config.MODE == "fixtures":
        return _fixture_overview(ccy, days)

    errors: list[str] = []
    ingested_list: list[str] = []
    stale = False

    def _safe(fn, label, default):
        nonlocal stale
        try:
            data, ing, st = fn()
            if ing:
                ingested_list.append(ing)
            stale = stale or bool(st)
            return data
        except SourceError as e:
            errors.append(f"{label}: {e}")
            return default

    dvol_rows = _safe(lambda: deribit.dvol_history(ccy, days=days, force=force), "DVOL", [])
    hv_rows = _safe(lambda: deribit.historical_volatility(ccy, force=force), "HV", [])
    futs = _safe(lambda: deribit.future_book(ccy, force=force), "futures", [])
    opts = _safe(lambda: deribit.option_book(ccy, force=force), "options", [])

    hv_source = "Deribit"
    if not hv_rows:
        hv_rows, hv_source = _realized_vol_fallback(ccy, days)

    today = _today()
    spot, fcurve = build_futures_curve(futs, today)
    an = build_option_analytics(opts, spot, today)
    if not spot and an["term"]:
        spot = an["term"][0]["forward"]

    dvol_now = dvol_rows[-1]["close"] if dvol_rows else None
    dvol_prev = dvol_rows[-2]["close"] if len(dvol_rows) >= 2 else None
    dvol_chg = round(dvol_now - dvol_prev, 2) if dvol_now is not None and dvol_prev is not None else None
    dvol_pctile = None
    if dvol_now is not None and len(dvol_rows) >= 10:
        dvol_pctile = round(sum(1 for r in dvol_rows if r["close"] <= dvol_now) / len(dvol_rows) * 100.0, 1)
    hv_now = hv_rows[-1]["hv"] if hv_rows else None
    spread = round(dvol_now - hv_now, 2) if dvol_now is not None and hv_now is not None else None

    return {
        "currency": ccy,
        "spot": round(spot, 2) if spot else None,
        "dvol_now": round(dvol_now, 2) if dvol_now is not None else None,
        "dvol_prev": round(dvol_prev, 2) if dvol_prev is not None else None,
        "dvol_chg": dvol_chg,
        "dvol_pctile": dvol_pctile,
        "hv_now": round(hv_now, 2) if hv_now is not None else None,
        "hv_source": hv_source,
        "iv_hv_spread": spread,
        "dvol_series": dvol_rows,
        "hv_series": hv_rows,
        "futures": fcurve,
        **an,
        "source": deribit.SOURCE,
        "ingested_at": max(ingested_list) if ingested_list else None,
        "stale": stale,
        "errors": errors,
        "fixture": False,
    }


def h_chain(q, currency):
    ccy = deribit.norm_currency(currency)
    expiry = (q.get("expiry") or "").strip() or None
    force = _flag(q, "refresh")
    if config.MODE == "fixtures":
        ov = _fixture_overview(ccy, 30)
        exps = [t["expiry"] for t in ov["term"]]
        chosen = expiry or (exps[0] if exps else None)
        return {"currency": ccy, "expirations": exps, "expiry": chosen,
                "series": ov["smiles"].get(chosen or "", []), "source": "FIXTURE", "ingested_at": now_iso(), "stale": False}
    opts, ingested, stale = deribit.option_book(ccy, force=force)
    exps = sorted({o["expiry"] for o in opts if o.get("expiry")})
    chosen = expiry if expiry in exps else (exps[0] if exps else None)
    series = [o for o in opts if o["expiry"] == chosen] if chosen else opts
    series.sort(key=lambda o: (o["strike"], o["side"]))
    return {"currency": ccy, "expirations": exps, "expiry": chosen, "series": series,
            "source": deribit.SOURCE, "ingested_at": ingested, "stale": stale}


def h_ivs(q, currency):
    from . import volsurface as vs
    return deribit_surface(currency, vs.params(q))


ROUTES_GET = [
    (r"^/api/deribit/overview/([A-Za-z0-9.\-]+)$", h_overview),
    (r"^/api/deribit/chain/([A-Za-z0-9.\-]+)$", h_chain),
    (r"^/api/deribit/ivs/([A-Za-z0-9.\-]+)$", h_ivs),
]
