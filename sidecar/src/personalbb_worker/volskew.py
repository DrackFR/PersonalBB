"""SKEW and VCMP: skew across expiries, and implied against realised volatility with its spread.

Both only compose what IVS, OPTUS and HIVG already read:
  SKEW  B3 and BTC/ETH: volsurface.surface (the IVS smile). US: the chain optionsus reads (Cboe, else Yahoo or
        Nasdaq) — its published IVs and deltas. History (B3 only): the chains this app has already opened
        (brapi_opt_capture, written by OPT and OPTA); nothing is backfilled.
  VCMP  ivhist: Cboe volatility indices, the B3 ATM IV snapshots HIVG keeps, realised close-to-close vol. Reading
        a B3 name here does not add it to HIVG's daily-snapshot list.

Definitions (IV as a fraction, K/S = strike over spot; docs/gfields.md):
  skew 90-110 = IV(90% of spot) − IV(110%)          positive: downside protection dearer
  RR 25Δ      = IV(25Δ call) − IV(25Δ put)          IVS's sign (call − put)
  BF 25Δ      = (IV(25Δ call) + IV(25Δ put)) / 2 − ATM
  spread      = IV − RV of the same day

  GET /api/skew/<ticker>?n=6
  GET /api/vcmp/<ticker or Cboe index>?period=1Y&rv=21&vs=<ticker or index>
"""

from __future__ import annotations

import math
from datetime import date

from . import config, ivhist, markets, optionsus, pebd, volsurface
from .net import now_iso

N_DEFAULT, N_MAX = 6, 10
MIN_DAYS = 5            # an expiry this close has no readable skew
MONEYNESS = (0.9, 1.0, 1.1)
HISTORY_MAX = 500


# ------------------------------------------------------------------ pure

def at_moneyness(points: list[tuple[float, float]], m: float) -> float | None:
    """IV at K/S = m, linear between quoted strikes; None outside them (no extrapolation)."""
    pts = sorted(points)
    return volsurface.interp([p[0] for p in pts], [p[1] for p in pts], m)


def skew_row(points: list[tuple[float, float]], atm: float | None) -> dict:
    iv90, iv100, iv110 = (at_moneyness(points, m) for m in MONEYNESS)
    return {"iv90": iv90, "iv100": iv100, "iv110": iv110, "atm_iv": atm if atm is not None else iv100,
            "skew_90_110": None if iv90 is None or iv110 is None else iv90 - iv110}


def capture_history(rows: list[dict]) -> list[dict]:
    """Per captured session, the skew of the nearest expiry with at least MIN_DAYS business days: OTM side only
    (puts below spot, calls from spot up), K/S against that session's spot."""
    days: dict[str, dict[str, list[dict]]] = {}
    for r in rows:
        if r.get("iv") and r.get("spot") and r.get("strike") and (r.get("du") or 0) >= MIN_DAYS:
            days.setdefault(r["trade_date"], {}).setdefault(r["expiration"], []).append(r)
    out = []
    for day in sorted(days):
        expiry = min(days[day])
        chain = days[day][expiry]
        smile = {}
        for r in chain:
            m = r["strike"] / r["spot"]
            if (r["side"] == "put" and m < 1) or (r["side"] == "call" and m >= 1):
                smile[m] = r["iv"]
        row = skew_row(list(smile.items()), None)
        if row["skew_90_110"] is not None:
            out.append({"date": day, "expiry": expiry, "du": chain[0].get("du"), **row})
    return out[-HISTORY_MAX:]


def spread_view(out: dict) -> dict:
    """Adds spread (IV − RV per date), its mean ±1/±2σ, z and percentile now to an ivhist view."""
    spread = [None if v is None or r is None else v - r for v, r in zip(out.get("iv") or [], out.get("rv") or [])]
    current = spread[-1] if spread else None
    s = pebd.stats([x for x in spread if x is not None], current)
    levels = {key: (None if s["mean"] is None or (k and s["std"] is None) else s["mean"] + k * (s["std"] or 0.0))
              for key, k in pebd.BANDS}
    iv_now = out["iv"][-1] if out.get("iv") else None
    rv_now = out["rv"][-1] if out.get("rv") else None
    return {**out, "spread": spread, "spread_stats": s, "spread_levels": levels,
            "ratio": None if iv_now is None or not rv_now else iv_now / rv_now}


# ------------------------------------------------------------------ SKEW data

def _surface_view(t: str, n: int) -> dict:
    s = volsurface.surface(t, {"n": str(n)})
    exps = []
    for e in s["expiries"]:
        pts = [(p["mny"], p["iv"]) for p in e["smile"]]
        atm = e.get("atm_iv")
        exps.append({"expiry": e["expiry"], "days": e["du"], "t": e["t"], **skew_row(pts, atm),
                     "rr25": e.get("rr25"), "bf25": e.get("bf25"), "forward": e.get("forward"),
                     "smile": [{"mny": m, "iv": v} for m, v in sorted(pts)]})
    return {"underlying": s["underlying"], "market": "B3" if not s["underlying"].startswith(("BTC", "ETH")) else "CRYPTO",
            "spot": s["spot"], "session": s["trade_date"], "expiries": exps, "day_basis": "DU/252",
            "source": s["source"], "ingested_at": s["ingested_at"], "stale": s["stale"], "errors": s["errors"],
            "fixture": s.get("fixture", False)}


def _us_view(sym: str, t: str, n: int) -> dict:
    raw = optionsus.raw_chain(sym)
    und, session = raw["underlying"], raw["session"]
    spot = raw["quote"].get("current_price") or raw["quote"].get("close")
    if not spot:
        raise LookupError(f"{t}: sem preço do ativo-objeto / {t}: no underlying price")
    ref = date.fromisoformat(session) if session else date.today()
    exps = [e for e in optionsus.open_expiries(raw) if (date.fromisoformat(e) - ref).days >= MIN_DAYS]
    if not exps:
        raise LookupError(f"{t}: cadeia sem vencimentos / {t}: chain has no open expiries")
    monthly = [e for e in exps if optionsus.third_friday(date.fromisoformat(e))]
    want = (monthly if len(monthly) >= 2 else exps)[:n]
    raw = optionsus.ensure(raw, sym, want)
    out = []
    for e in want:
        es = [s for s in raw["series"] if s["expiration"] == e]
        roots = {s["root"] for s in es}
        root = optionsus.standard_root(und, roots) or (max(roots) if roots else None)
        series = [s for s in es if s["root"] == root]
        if not series:
            continue
        rows = optionsus.by_strike(series)
        smile = [(r["strike"] / spot, r["iv_otm"]) for r in optionsus.smile(rows, spot) if r["iv_otm"]]
        atm = optionsus.atm_iv(rows, spot)
        c25, p25 = optionsus.delta_iv(series, "call", 0.25), optionsus.delta_iv(series, "put", 0.25)
        days = (date.fromisoformat(e) - ref).days
        out.append({"expiry": e, "days": days, "t": days / 365, **skew_row(smile, atm),
                    "rr25": None if c25 is None or p25 is None else c25 - p25,
                    "bf25": None if c25 is None or p25 is None or atm is None else (c25 + p25) / 2 - atm,
                    "forward": None, "smile": [{"mny": m, "iv": v} for m, v in sorted(smile)]})
    return {"underlying": und, "market": "US", "spot": spot, "session": session, "expiries": out, "day_basis": "cal/365",
            "source": raw["source"], "ingested_at": raw["ingested_at"], "stale": raw["stale"],
            "errors": raw.get("errors") or [], "fixture": False}


def _captures(u: str) -> list[dict]:
    from . import store
    from .sources import brapi_options
    brapi_options._db()  # creates the capture table on a fresh store
    return store.rows("SELECT trade_date, expiration, strike, side, iv, spot, du FROM brapi_opt_capture "
                      "WHERE underlying=? AND iv IS NOT NULL ORDER BY trade_date", (u,))


def skew(ticker: str, n: int = N_DEFAULT) -> dict:
    t = ticker.strip().upper()
    route = markets.route(t)
    if route is not None and route.market == "US":
        out = _us_view(route.symbol, t, n)
    else:
        out = _surface_view(t, n)
    history = capture_history(_captures(out["underlying"])) if out["market"] == "B3" and not out["fixture"] else []
    usable = [e for e in out["expiries"] if e["skew_90_110"] is not None or e["rr25"] is not None]
    if not usable:
        raise LookupError(f"{t}: sem cotações suficientes para medir o skew / {t}: not enough quotes to measure skew")
    return {"ticker": t, **out, "history": history, "as_of": now_iso()}


# ------------------------------------------------------------------ VCMP data

def vol_side(name: str, period: str, rv_n: int) -> dict:
    """One name's IV history, realised vol and spread. A Cboe index symbol (VIX…) or a security."""
    u = name.strip().upper()
    if u in ivhist.INDICES:
        out = ivhist.index_view(u, period, rv_n)
        label = ivhist.INDICES[u]
        out["label"], out["label_en"] = label[0], label[1]
    else:
        out = ivhist.security_view(u, period, rv_n, watch_b3=False)
    out = {k: v for k, v in out.items() if k not in ("poller", "points", "notes", "indices")}  # poller = watch list
    return {**spread_view(out), "name": u}


def vcmp(ticker: str, period: str = "1Y", rv_n: int = 21, vs: str | None = None) -> dict:
    period = (period or "1Y").upper()
    if period not in ivhist.PERIODS:
        raise ValueError(f"period ∈ {list(ivhist.PERIODS)}")
    if not 5 <= rv_n <= 252:
        raise ValueError("rv entre 5 e 252 / rv between 5 and 252")
    main = vol_side(ticker, period, rv_n)
    errors = list(main.get("errors") or [])
    other = None
    if vs and vs.strip().upper() != main["name"]:
        try:
            other = vol_side(vs, period, rv_n)
        except (LookupError, ValueError, OSError, RuntimeError) as e:
            errors.append(f"{vs.strip().upper()}: {e}")
    return {"ticker": main["name"], "period": period, "rv_window": rv_n, "main": main, "vs": other, "errors": errors,
            "as_of": now_iso()}


# ------------------------------------------------------------------ routes

def _int(q, key, default, lo, hi) -> int:
    v = str(q.get(key) or "").strip()
    if not v:
        return default
    if not v.isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} between {lo} and {hi}")
    return int(v)


def h_skew(q, ticker):
    """SKEW: skew by expiry (90/100/110% of spot, RR and BF 25Δ) and, for B3, its history. q: n= expiries (2–10)"""
    return skew(ticker, _int(q, "n", N_DEFAULT, 2, N_MAX))


def h_vcmp(q, ticker):
    """VCMP: implied against realised vol with the spread's bands. q: period=; rv= window; vs= second security/index"""
    return vcmp(ticker, q.get("period") or "1Y", _int(q, "rv", 21, 5, 252), q.get("vs"))


ROUTES_GET = [
    (r"^/api/skew/([A-Za-z0-9._^=\-]+)$", h_skew),
    (r"^/api/vcmp/([A-Za-z0-9._^=\-]+)$", h_vcmp),
]
