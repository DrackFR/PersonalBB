"""OPTA: aggregated B3 options analysis — put/call ratios, open interest by strike and its change, max pain, gamma
exposure (GEX) under an explicit dealer-position hypothesis, and the liquidity / quote age behind every number.

Data: brapi Pro chains (sources/brapi_options.py: the same cached /v2/options/chain and /analytics calls as OPT and
IVS), one chain per selected expiry, priced with OPT's engine (options.enrich: Black-Scholes, T = DU/252, r = ln(1 + CDI)).
Per series brapi gives its own last session (`date` -> quote_date), OHLC/average, closing bid/ask (0 = empty side),
trades, volume (in options), financialVolume (R$), openInterest (in options) with its own openInterestDate (usually
the session before the chain date) and openInterestChange. brapi lists only series quoted in the 10 sessions up to
the chain date, so the OI of series without a trade for longer is NOT in the chain: every OI total covers the listed
series only. Quotes are end-of-day: there is no intraday time, so ages are counted in sessions (DU).

Contract size: a B3 equity option is the right on ONE share; brapi/B3 count volume and OI in options (the standard
lot, allocationRoundLot = 100, is only the trading unit). Checked on the data: sum(financialVolume) /
sum(volume x average) ~ 1. A ratio ~ 100 would mean contracts of 100 shares: the multiplier then follows the data
and is flagged.

Definitions (every block carries the share of OI it was computed from):
  PCR volume   = put volume / call volume on the chain session (a series whose last trade is older traded 0 that day)
  PCR OI       = put OI / call OI
  PCR notional = put premium traded / call premium traded; premium traded = financialVolume (sum of price x
                 quantity); average x volume when brapi omits it (flagged estimated)
  Concentration = OI of the 5 strikes with most OI (calls + puts) / total OI
  dOI          = brapi openInterestChange (vs the previous OI date); when null, OI minus the OI of the local capture
                 (brapi_opt_capture, written by OPT and OPTA views) of the session IMMEDIATELY before the chain's, and
                 only when brapi's OI date has reached that session (else a stale OI would read as a false 0); an older
                 capture, or none, -> null ("sem histórico de OI"), never zero. Both sources cover one session.
  Max pain     = the listed strike P minimising sum_calls OI*max(0, P-K) + sum_puts OI*max(0, K-P) (x multiplier =
                 R$ paid to holders at expiry), per expiry
  GEX          = gamma x OI x multiplier x S^2 x 0.01 per series: the R$ change of the delta exposure for a 1% move
                 of the underlying ("dollar gamma per 1%"). gamma = Black-Scholes gamma on DU/252 (options.greeks)
                 with the series' IV: ours, inverted from the premium (iv=own, default), or brapi's (iv=brapi). brapi
                 calibrates its IV on calendar days/365 (binomial for American series), so it is rescaled to the same
                 total variance on our clock: sigma_252 = sigma_brapi x sqrt(T_brapi / (DU/252)), T_brapi = brapi's
                 timeToExpirationYears (calendar days/365 from the chain date when absent). brapi's own gamma is a
                 cross-check only.
  Stale IVs    = an IV backed out of an older close (price_basis close_stale: no trade on the chain session and no
                 two-sided book) against today's spot. Left out of GEX by default (stale_iv=drop, counted with its OI);
                 stale_iv=keep keeps them. The GEX block reports how much OI and gross gamma comes from each price basis.
  Sign hypothesis (sign=), never inferred from the data:
      a       dealers long calls and short puts (customers sell calls — covered calls — and buy puts): the usual
              SpotGamma-style convention, call GEX +, put GEX -   (default)
      b       the inverse: dealers short calls and long puts, call GEX -, put GEX +
      unknown gross unsigned gamma only: no net GEX, no flip
  Gamma flip   = the spot where net GEX changes sign, re-evaluating every series' gamma on a grid of spots
                 S x (1 +/- span) (sticky strike: each series keeps its IV, T and r); the crossing nearest to S.
                 Under b the net curve is the mirror of a, so the level is the same and only the reading flips.
  Call / put wall = strike with the largest call / put gamma exposure (unsigned); OI walls = largest call / put OI.
Filters (max_age=, min_oi=) drop series from every aggregate; the dropped OI is reported, never counted as zero.
A series without IV/gamma is left out of GEX only, counted with its reason; with no series left, every GEX total is
null (never 0). Views with what-if inputs (spot=, r=, q=) are not written to the capture table, and a view without a
risk-free rate only adds captures for series not yet captured that session (it never overwrites a stored IV).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import math
from datetime import date

from . import config, fixtures, markets, options, store
from .calendar_br import business_days
from .net import SourceError
from .sources import brapi_options as src

SIGNS = ("a", "b", "unknown")
IV_MODES = ("own", "brapi")
STALE_IV = ("drop", "keep")
N_DEFAULT, N_MAX = 6, 12          # expiries when expiry=all
SPAN_DEFAULT, SPAN_MIN, SPAN_MAX = 0.20, 0.05, 0.50
GRID_N = 121                      # spots on the flip grid
STALE_DU = 5                      # liquidity bucket: no trade for more than this many sessions
WIDE_SPREAD = 0.30                # (ask - bid) / mid above this = wide
TOP_N = 5                         # strikes in the concentration measure
TOP_LIST = 10                     # strikes listed in "top"
MULT_DEFAULT = 1.0                # shares per option (B3 equity options)
LIQUIDITY_FLAGS = ("no_oi", "stale", "low_oi")


# ------------------------------------------------------------------ parameters

def _today() -> date:  # patched in tests
    return date.today()


def _float(q: dict, key: str, default, lo: float, hi: float):
    v = q.get(key)
    if v in (None, ""):
        return default
    try:
        x = float(str(v).replace(",", "."))
    except ValueError as e:
        raise ValueError(f"{key} deve ser um número / {key} must be a number") from e
    if not lo <= x <= hi:
        raise ValueError(f"{key} deve estar entre {lo:g} e {hi:g} / {key} must be between {lo:g} and {hi:g}")
    return x


def _int(q: dict, key: str, default, lo: int, hi: int):
    v = q.get(key)
    if v in (None, ""):
        return default
    if not str(v).strip().isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} deve ser um inteiro entre {lo} e {hi} / {key} must be an integer between {lo} and {hi}")
    return int(v)


def params(q: dict) -> dict:
    sign = (q.get("sign") or "a").lower()
    if sign not in SIGNS:
        raise ValueError(f"sign deve ser um de {SIGNS} (a = dealers comprados em calls e vendidos em puts; "
                         f"b = o inverso; unknown = só gama bruto) / sign must be one of {SIGNS} (a = dealers long calls and short puts; b = the opposite; unknown = raw gamma only)")
    iv = (q.get("iv") or "own").lower()
    if iv not in IV_MODES:
        raise ValueError(f"iv deve ser um de {IV_MODES} / iv must be one of {IV_MODES}")
    stale_iv = (q.get("stale_iv") or "drop").lower()
    if stale_iv not in STALE_IV:
        raise ValueError(f"stale_iv deve ser um de {STALE_IV} / stale_iv must be one of {STALE_IV}")
    exp = (q.get("expiry") or "").strip()
    return {"expiry": exp, "all": exp.lower() == "all", "n": _int(q, "n", N_DEFAULT, 1, N_MAX),
            "weekly": q.get("weekly", "1") != "0", "sign": sign, "iv": iv, "stale_iv": stale_iv,
            "max_age": _int(q, "max_age", None, 0, 60), "min_oi": _float(q, "min_oi", 0.0, 0.0, 1e12),
            "span": _float(q, "span", SPAN_DEFAULT, SPAN_MIN, SPAN_MAX), "r": q.get("r") or None,
            "spot": _float(q, "spot", None, 1e-6, 1e9), "q": _float(q, "q", 0.0, 0.0, 1.0),
            "refresh": q.get("refresh") == "1"}


# ------------------------------------------------------------------ small helpers

def _ratio(num: float | None, den: float | None) -> float | None:
    return num / den if num is not None and den else None


def _du_cache():
    memo: dict[tuple[str, str], int | None] = {}

    def du(a: str | None, b: str | None) -> int | None:
        if not a or not b:
            return None
        k = (a, b)
        if k not in memo:
            memo[k] = business_days(date.fromisoformat(a[:10]), date.fromisoformat(b[:10]))
        return memo[k]
    return du


def contract_multiplier(series: list[dict]) -> dict:
    """Shares per option from the data: sum(financialVolume) / sum(volume x average) (~1 = one share per option)."""
    num = den = 0.0
    n = 0
    for s in series:
        fv, v, a = s.get("financial_volume"), s.get("volume"), s.get("average")
        if fv and v and a:
            num += fv
            den += v * a
            n += 1
    ratio = num / den if den else None
    if ratio is None:
        check = "unavailable"
        mult = MULT_DEFAULT
    elif 0.9 <= ratio <= 1.1:
        check, mult = "confirmed", 1.0
    elif 90 <= ratio <= 110:
        check, mult = "detected_100", 100.0
    else:
        check, mult = "inconsistent", MULT_DEFAULT
    return {"multiplier": mult, "check": check, "ratio": ratio, "n": n,
            "basis": "1 opção = 1 ação; volume e OI em quantidade de opções (lote-padrão 100 é só a unidade de negociação)"
            if mult == 1.0 else "volume ÷ valor negociado indica contratos de 100 ações"}


# ------------------------------------------------------------------ per contract

def _premium_traded(s: dict) -> tuple[float | None, bool]:
    """R$ premium traded on the session -> (value, estimated)."""
    if s.get("financial_volume") is not None:
        return s["financial_volume"], False
    v = s.get("volume")
    px = s.get("average") if s.get("average") is not None else s.get("close")
    if v is not None and px is not None:
        return v * px, True
    return None, False


def contract_row(s: dict, *, trade_date: str | None, du, prev: dict | None, p: dict) -> dict:
    """One enriched series (options.enrich) -> the fields OPTA aggregates, with its liquidity flags."""
    qd = s.get("quote_date")
    age = du(qd, trade_date) if qd and trade_date else None
    fresh = qd is not None and trade_date is not None and qd >= trade_date
    vol = s.get("volume")
    # The series' bar is from its own last session: a last trade older than the chain session means nothing traded
    # on that session (a known 0); an unknown session leaves the session volume unknown.
    if qd is None:
        vol_session, (notional, est) = None, (None, False)
    elif fresh:
        vol_session, (notional, est) = vol, _premium_traded(s)
    else:
        vol_session, (notional, est) = 0.0, (0.0, False)
    bid, ask = s.get("bid"), s.get("ask")
    mid = (bid + ask) / 2 if bid and ask and ask >= bid else None
    spread = (ask - bid) / mid if mid else None
    oi = s.get("open_interest")
    oi_date = src.day(s.get("oi_date"))
    chg, chg_src, prev_date, chg_note = s.get("oi_change"), None, None, None
    if chg is not None:
        chg_src = "brapi"
    elif oi is not None and prev and prev.get("oi") is not None:
        # One session only: the capture must be of the session right before the chain's, and brapi's OI date must have
        # reached it (the capture's OI is dated at or before its own session) - else the difference spans an unknown
        # window or compares the same OI with itself (a false 0).
        gap = du(prev["date"], trade_date) if trade_date else None
        if gap != 1:
            chg_note = "old_capture"
        elif oi_date is not None and oi_date < prev["date"]:
            chg_note = "oi_not_advanced"
        else:
            chg, chg_src, prev_date = oi - prev["oi"], "captura", prev["date"]
    t_brapi, t_brapi_src = None, None
    if p["iv"] == "brapi":
        iv_raw, iv_src = s.get("iv_brapi"), "brapi"
        iv_reason = None if iv_raw else (s.get("null_reason_brapi") or "no_brapi_iv")
        t_brapi, t_brapi_src = s.get("t_brapi"), "brapi"
        if not t_brapi and trade_date and s.get("expiration"):
            t_brapi = (date.fromisoformat(s["expiration"][:10]) - date.fromisoformat(trade_date[:10])).days / 365
            t_brapi_src = "calc"
        t = s.get("t")
        if iv_raw and t and t > 0:
            # Same total variance on our clock: sigma_252^2 x DU/252 = sigma_brapi^2 x T_brapi.
            iv = iv_raw * math.sqrt(t_brapi / t) if t_brapi and t_brapi > 0 else None
            if iv is None:
                iv_reason = "no_brapi_time"
        else:
            iv = iv_raw
        psb = s.get("price_source_brapi")
        iv_basis = ("close" if fresh else "close_stale") if psb in (None, "close") else psb
    else:
        iv, iv_src, iv_reason = s.get("iv"), "own", s.get("iv_reason")
        iv_basis = s.get("price_basis")
    flags = []
    if oi is None:
        flags.append("no_oi")
    if p["max_age"] is not None and (age is None or age > p["max_age"]):
        flags.append("stale")
    if oi is not None and p["min_oi"] and oi < p["min_oi"]:
        flags.append("low_oi")
    if age is not None and age > 0:
        flags.append("no_trade_session")
    if bid is None or ask is None:
        flags.append("no_book")
    elif spread is not None and spread > WIDE_SPREAD:
        flags.append("wide_spread")
    included = not any(f in flags for f in LIQUIDITY_FLAGS)
    return {
        "symbol": s["symbol"], "side": s.get("side"), "strike": s.get("strike"), "expiry": s.get("expiration"),
        "style": s.get("style"), "du": s.get("du"), "t": s.get("t"), "inferred": s.get("inferred") or [],
        "oi": oi, "oi_date": oi_date, "oi_chg": chg, "oi_chg_src": chg_src, "oi_prev_date": prev_date,
        "oi_chg_note": chg_note,
        "volume": vol, "vol_session": vol_session, "trades": s.get("trades"), "fin_volume": s.get("financial_volume"),
        "notional": notional, "notional_est": est,
        "close": s.get("close"), "average": s.get("average"), "bid": bid, "ask": ask, "spread_pct": spread,
        "quote_date": qd, "last_trading_day": s.get("last_trade"), "age_du": age,
        "price_used": s.get("price_used"), "price_basis": s.get("price_basis"), "iv_basis": iv_basis,
        "iv": iv, "iv_src": iv_src, "iv_reason": None if iv else (iv_reason or "no_iv"),
        "iv_own": s.get("iv"), "iv_brapi": s.get("iv_brapi"), "t_brapi": t_brapi, "t_brapi_src": t_brapi_src,
        "gamma_brapi": s.get("gamma_brapi"),
        "gamma": None, "gex": None, "flags": flags, "included": included,
    }


# ------------------------------------------------------------------ aggregates (pure)

def _sum(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def oi_coverage(rows: list[dict], used: list[dict]) -> dict:
    """OI the aggregate was computed from vs all OI the chain shows (series with unknown OI counted apart)."""
    total = _sum(r["oi"] for r in rows)
    part = _sum(r["oi"] for r in used)
    if part is None and total is not None:
        part = 0.0  # OI is known, none of it was used
    return {"oi_used": part, "oi_total": total, "share": _ratio(part, total), "n_used": len(used), "n_total": len(rows),
            "n_no_oi": sum(1 for r in rows if r["oi"] is None)}


def pcr(rows: list[dict]) -> dict:
    """Put/call ratios by session volume, OI and premium traded over `rows` (already filtered)."""
    out: dict = {}
    reasons: dict[str, str] = {}
    for key, field in (("volume", "vol_session"), ("oi", "oi"), ("notional", "notional")):
        c = _sum(r[field] for r in rows if r["side"] == "call")
        pv = _sum(r[field] for r in rows if r["side"] == "put")
        missing = sum(1 for r in rows if r[field] is None)
        out[f"call_{key}"], out[f"put_{key}"] = c, pv
        out[key] = _ratio(pv, c)
        out[f"{key}_missing"] = missing
        if out[key] is None:
            reasons[key] = "sem calls com valor (denominador zero ou ausente)" if pv is not None or c == 0 \
                else "sem dados"
    out["notional_estimated"] = sum(1 for r in rows if r.get("notional_est"))
    out["reasons"] = reasons
    return out


def oi_by_strike(rows: list[dict]) -> list[dict]:
    """Calls/puts OI, dOI and session volume per strike (strikes summed across the expiries in `rows`)."""
    by: dict[float, dict] = {}
    for r in rows:
        if r["strike"] is None or r["side"] not in ("call", "put"):
            continue
        b = by.setdefault(r["strike"], {"strike": r["strike"], "call_oi": None, "put_oi": None, "call_chg": None,
                                        "put_chg": None, "call_vol": None, "put_vol": None, "chg_missing": 0})
        sd = r["side"]
        if r["oi"] is not None:
            b[f"{sd}_oi"] = (b[f"{sd}_oi"] or 0.0) + r["oi"]
        if r["oi_chg"] is not None:
            b[f"{sd}_chg"] = (b[f"{sd}_chg"] or 0.0) + r["oi_chg"]
        elif r["oi"] is not None:
            b["chg_missing"] += 1
        if r["vol_session"] is not None:
            b[f"{sd}_vol"] = (b[f"{sd}_vol"] or 0.0) + r["vol_session"]
    out = [by[k] for k in sorted(by)]
    for b in out:
        b["total_oi"] = _sum([b["call_oi"], b["put_oi"]])
    return out


def concentration(strikes: list[dict], top_n: int = TOP_N) -> dict:
    tot = sum(s["total_oi"] or 0.0 for s in strikes)
    ranked = sorted((s for s in strikes if s["total_oi"]), key=lambda s: -s["total_oi"])
    top = ranked[:top_n]
    return {"top_n": top_n, "share": _ratio(sum(s["total_oi"] for s in top), tot) if top else None,
            "top": [{"strike": s["strike"], "total_oi": s["total_oi"], "call_oi": s["call_oi"], "put_oi": s["put_oi"],
                     "share": _ratio(s["total_oi"], tot)} for s in ranked[:TOP_LIST]],
            "call_oi_wall": max((s for s in strikes if s["call_oi"]), key=lambda s: s["call_oi"], default={}).get("strike"),
            "put_oi_wall": max((s for s in strikes if s["put_oi"]), key=lambda s: s["put_oi"], default={}).get("strike")}


def oi_change(rows: list[dict]) -> dict:
    """One-session change of OI: brapi's openInterestChange, else the capture of the session right before the chain's.

    Both cover the move from the previous OI date to the current one; each source is also reported on its own with its
    window, and local captures refused for their window are counted."""
    known = [r for r in rows if r["oi_chg"] is not None]
    with_oi = [r for r in rows if r["oi"] is not None]
    srcs = sorted({r["oi_chg_src"] for r in known})
    rejected = {k: sum(1 for r in rows if r.get("oi_chg_note") == k) for k in ("old_capture", "oi_not_advanced")}
    rejected = {k: n for k, n in rejected.items() if n}
    by_source = {}
    for name in srcs:
        sel = [r for r in known if r["oi_chg_src"] == name]
        by_source[name] = {
            "call": _sum(r["oi_chg"] for r in sel if r["side"] == "call"),
            "put": _sum(r["oi_chg"] for r in sel if r["side"] == "put"),
            "total": sum(r["oi_chg"] for r in sel), "n": len(sel),
            "oi_dates": sorted({r["oi_date"] for r in sel if r["oi_date"]}),
            "prev_dates": sorted({r["oi_prev_date"] for r in sel if r["oi_prev_date"]}),
            "window": "OI da brapi vs o pregão de OI anterior (openInterestChange)" if name == "brapi"
            else "OI desta cadeia vs captura local do pregão imediatamente anterior"}
    if not known:
        why = "sem histórico de OI (brapi sem openInterestChange e nenhuma captura local do pregão anterior)"
        if rejected:
            why += "; capturas locais recusadas pela janela"
        return {"call": None, "put": None, "total": None, "n_known": 0, "n_missing": len(with_oi), "sources": [],
                "by_source": {}, "rejected": rejected, "oi_share": None, "reason": why}
    return {"call": _sum(r["oi_chg"] for r in known if r["side"] == "call"),
            "put": _sum(r["oi_chg"] for r in known if r["side"] == "put"),
            "total": sum(r["oi_chg"] for r in known), "n_known": len(known),
            "n_missing": sum(1 for r in with_oi if r["oi_chg"] is None), "sources": srcs, "by_source": by_source,
            "rejected": rejected,
            "oi_share": _ratio(_sum(r["oi"] for r in known), _sum(r["oi"] for r in with_oi)),
            "reason": None if len(known) == len(with_oi) else "parcial: séries sem variação conhecida ficam de fora"}


def max_pain(rows: list[dict], mult: float = 1.0, spot: float | None = None) -> dict:
    """Strike minimising the intrinsic value paid to option holders at expiry (one expiry's rows)."""
    used = [r for r in rows if r["oi"] is not None and r["strike"] is not None and r["side"] in ("call", "put")]
    strikes = sorted({r["strike"] for r in used})
    if not strikes:
        return {"strike": None, "curve": [], "reason": "sem OI conhecido"}
    curve = []
    for P in strikes:
        calls = sum(r["oi"] * max(0.0, P - r["strike"]) for r in used if r["side"] == "call") * mult
        puts = sum(r["oi"] * max(0.0, r["strike"] - P) for r in used if r["side"] == "put") * mult
        curve.append({"strike": P, "calls": calls, "puts": puts, "total": calls + puts})
    low = min(c["total"] for c in curve)
    ties = [c["strike"] for c in curve if c["total"] <= low * (1 + 1e-12) + 1e-9]
    best = min(ties, key=lambda k: (abs(k - spot), k)) if spot else ties[0]
    return {"strike": best, "pain": low, "ties": ties if len(ties) > 1 else [], "curve": curve,
            "distance": (best / spot - 1) if spot else None, "reason": None}


def _sign(side: str, conv: str) -> float | None:
    if conv == "unknown":
        return None
    s = 1.0 if side == "call" else -1.0
    return s if conv == "a" else -s


def dollar_gamma(gamma: float, oi: float, mult: float, spot: float) -> float:
    """R$ change of the delta exposure for a 1% move: gamma x OI x multiplier x S^2 x 0.01."""
    return gamma * oi * mult * spot * spot * 0.01


def _gamma_at(r: dict, S: float, rate: float, q: float) -> float | None:
    if not r["iv"] or not r["t"] or r["t"] <= 0 or not r["strike"]:
        return None
    return options.greeks(S, r["strike"], r["t"], rate, r["iv"], r["side"], q).get("gamma")


IV_BASES = ("close", "mid", "close_stale")


def gex(rows: list[dict], spot: float | None, rate: float | None, mult: float, conv: str, q: float = 0.0,
        span: float = SPAN_DEFAULT, n: int = GRID_N, stale_iv: str = "drop") -> dict:
    """Per-strike GEX at the spot, totals, walls and the gamma-flip curve. Sets r["gamma"] / r["gex"] on `rows`.

    Rows without IV/gamma are left out and counted by reason (never zero); so are, with stale_iv="drop", rows whose IV
    was backed out of an older close (iv_basis close_stale). With no row left every total is None."""
    excluded: dict[str, int] = {}
    excl_oi = 0.0
    used = []
    for r in rows:
        if r["oi"] is None:
            continue
        g = _gamma_at(r, spot, rate, q) if spot and rate is not None else None
        why = None
        if g is None:
            why = "no_spot" if not spot else "no_rate" if rate is None else \
                "expired" if (r["du"] is not None and r["du"] <= 0) else (r["iv_reason"] or "no_gamma")
        elif stale_iv == "drop" and r.get("iv_basis") == "close_stale":
            why = "stale_iv"
        if why is not None:
            excluded[why] = excluded.get(why, 0) + 1
            excl_oi += r["oi"]
            flag = "stale_iv" if why == "stale_iv" else "no_gamma"
            if flag not in r["flags"]:
                r["flags"].append(flag)
            continue
        sg = _sign(r["side"], conv)
        unsigned = dollar_gamma(g, r["oi"], mult, spot)
        r["gamma"], r["gex"] = g, unsigned if sg is None else sg * unsigned
        used.append(r)
    by: dict[float, dict] = {}
    for r in used:
        b = by.setdefault(r["strike"], {"strike": r["strike"], "call": 0.0, "put": 0.0, "call_abs": 0.0, "put_abs": 0.0})
        b[r["side"]] += r["gex"]
        b[f"{r['side']}_abs"] += abs(r["gex"])
    strikes = [by[k] for k in sorted(by)]
    for b in strikes:
        b["gross"] = b["call_abs"] + b["put_abs"]
        b["net"] = None if conv == "unknown" else b["call"] + b["put"]
    signed = bool(used) and conv != "unknown"
    call_tot = sum(b["call"] for b in strikes) if signed else None
    put_tot = sum(b["put"] for b in strikes) if signed else None
    gross = sum(b["gross"] for b in strikes) if used else None
    cw = max((b for b in strikes if b["call_abs"] > 0), key=lambda b: b["call_abs"], default=None)
    pw = max((b for b in strikes if b["put_abs"] > 0), key=lambda b: b["put_abs"], default=None)
    flip = flip_curve(used, spot, rate, mult, conv, q, span, n) if signed else None
    # How much of the estimate rests on each premium basis (a closing mid or an older close is weaker than a trade).
    basis = {}
    for k in (*IV_BASES, "other"):
        sel = [r for r in used if (r.get("iv_basis") if r.get("iv_basis") in IV_BASES else "other") == k]
        if sel:
            gsum = sum(abs(r["gex"]) for r in sel)
            basis[k] = {"n": len(sel), "oi": sum(r["oi"] for r in sel), "gross": gsum, "gross_share": _ratio(gsum, gross)}
    return {"convention": conv, "multiplier": mult, "spot": spot, "strikes": strikes,
            "call": call_tot, "put": put_tot, "net": call_tot + put_tot if signed else None, "gross": gross,
            "call_gross": sum(b["call_abs"] for b in strikes) if used else None,
            "put_gross": sum(b["put_abs"] for b in strikes) if used else None,
            "call_wall": cw["strike"] if cw else None, "put_wall": pw["strike"] if pw else None,
            "flip": flip, "n_used": len(used), "excluded": excluded, "excluded_oi": excl_oi,
            "oi_used": sum(r["oi"] for r in used), "stale_iv": stale_iv, "iv_basis": basis,
            "reason": None if used else "nenhuma série com gama (sem IV, sem taxa, sem preço do ativo ou excluídas)"}


def flip_curve(used: list[dict], spot: float, rate: float, mult: float, conv: str, q: float = 0.0,
               span: float = SPAN_DEFAULT, n: int = GRID_N) -> dict:
    """Net GEX re-evaluated on a grid of spots (sticky strike); the sign changes, the one nearest to spot first."""
    lo, hi = spot * (1 - span), spot * (1 + span)
    grid = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    net = []
    for S in grid:
        tot = 0.0
        for r in used:
            g = _gamma_at(r, S, rate, q)
            if g:
                tot += _sign(r["side"], conv) * dollar_gamma(g, r["oi"], mult, S)
        net.append(tot)
    # A strict sign change between non-zero values: gamma underflowing to exactly 0 far from the strikes is no flip.
    crossings = []
    last = None  # index of the last non-zero point
    for i in range(n):
        if net[i] == 0:
            continue
        if last is not None and net[last] * net[i] < 0:
            a, b = net[last], net[i]
            crossings.append(grid[last] + (grid[i] - grid[last]) * (-a) / (b - a))
        last = i
    crossings = sorted(set(round(c, 6) for c in crossings), key=lambda c: abs(c - spot))
    level = crossings[0] if crossings else None
    return {"spots": grid, "net": net, "level": level, "crossings": crossings,
            "distance": (level / spot - 1) if level else None, "span": span,
            "reason": None if level else f"sem troca de sinal entre {lo:.2f} e {hi:.2f} (±{span:.0%})",
            "regime": None if not net or net[(n - 1) // 2] == 0 else ("positive" if net[(n - 1) // 2] > 0 else "negative")}


def liquidity(rows: list[dict], max_age: int | None) -> dict:
    """How much OI sits in old, unquoted or wide-spread series."""
    total = _sum(r["oi"] for r in rows)
    cut = max_age if max_age is not None else STALE_DU

    def bucket(pred) -> dict:
        sel = [r for r in rows if pred(r)]
        oi = _sum(r["oi"] for r in sel) if sel else (0.0 if total is not None else None)  # no series: a known 0
        return {"n": len(sel), "oi": oi, "share": _ratio(oi, total), "n_no_oi": sum(1 for r in sel if r["oi"] is None)}

    ages = [r["age_du"] for r in rows if r["age_du"] is not None]
    spreads = sorted(r["spread_pct"] for r in rows if r["spread_pct"] is not None)
    return {
        "oi_total": total, "stale_du": cut,
        "traded_session": bucket(lambda r: r["age_du"] == 0),
        "age_1_to_cut": bucket(lambda r: r["age_du"] is not None and 0 < r["age_du"] <= cut),
        "age_over_cut": bucket(lambda r: r["age_du"] is not None and r["age_du"] > cut),
        "age_unknown": bucket(lambda r: r["age_du"] is None),
        "no_book": bucket(lambda r: "no_book" in r["flags"]),
        "wide_spread": bucket(lambda r: "wide_spread" in r["flags"]),
        "no_oi": sum(1 for r in rows if r["oi"] is None),
        "max_age_du": max(ages) if ages else None,
        "median_spread": spreads[len(spreads) // 2] if spreads else None, "wide_spread_cut": WIDE_SPREAD,
    }


# ------------------------------------------------------------------ loading

def _pick(exps: list[str], ref: str, p: dict) -> list[str]:
    if not p["all"]:
        return [options.pick_expiry(exps, p["expiry"] or None, ref)]
    out = [e for e in exps if e >= ref and (p["weekly"] or options.is_monthly(e))]
    if not out:
        raise LookupError(f"nenhum vencimento {'' if p['weekly'] else 'mensal '}a partir de {ref} / no {'' if p['weekly'] else 'monthly '}expiry from {ref} onward")
    return out[:p["n"]]


def _prev_oi(u: str, expiry: str, trade_date: str | None) -> dict[tuple, dict]:
    """Latest local capture before `trade_date` per (symbol, strike): {"date", "oi"} (read-only; table may not exist)."""
    if not trade_date:
        return {}
    try:
        rows = store.rows("SELECT symbol, strike, trade_date, open_interest FROM brapi_opt_capture WHERE underlying=? "
                          "AND expiration=? AND trade_date<? AND open_interest IS NOT NULL ORDER BY trade_date",
                          (u, expiry, trade_date))
    except Exception:  # noqa: BLE001 — OPT never ran: no table
        return {}
    out: dict[tuple, dict] = {}
    for r in rows:  # ascending: the latest one wins
        out[(r["symbol"], r["strike"])] = {"date": r["trade_date"], "oi": r["open_interest"]}
    return out


def _captured(u: str, expiry: str, trade_date: str) -> set[tuple]:
    """(symbol, strike) already captured for this session (read-only; table may not exist)."""
    try:
        rows = store.rows("SELECT symbol, strike FROM brapi_opt_capture WHERE underlying=? AND expiration=? "
                          "AND trade_date=?", (u, expiry, trade_date))
    except Exception:  # noqa: BLE001 — OPT never ran: no table
        return set()
    return {(r["symbol"], r["strike"]) for r in rows}


def _save_captures(u: str, c: dict, td: str | None, spot, rate: dict | None, p: dict) -> dict:
    """Store this session's series like OPT does (OI history for dOI, IV history for ivhist) — but never hypothetical
    values, and never overwrite a stored IV with an empty one."""
    if p["spot"] or p["r"] or p["q"]:
        return {"saved": 0, "skipped": len(c["enriched"]),
                "reason": "valores hipotéticos (spot=, r= ou q=) não são gravados no histórico"}
    rows = c["enriched"]
    reason = None
    if rate is None:
        have = _captured(u, c["expiry"], td) if td else set()
        rows = [x for x in rows if (x["symbol"], x.get("strike")) not in have]
        reason = "sem taxa livre de risco: só séries ainda não capturadas neste pregão (IV vazia, não sobrescreve)"
    n = src.save_capture([{**x, "underlying": u, "trade_date": td, "spot": spot,
                           "r_cont": rate["r_cont"] if rate else None, "source": c["source"],
                           "ingested_at": c["ingested_at"]} for x in rows]) if rows else 0
    return {"saved": n, "skipped": len(c["enriched"]) - n, "reason": reason}


def _enrich(s: dict, *, spot, trade_date, rate: dict | None, p: dict, expiry: str, an_row: dict | None) -> dict:
    """options.enrich with the chain session as settle; without a risk-free rate IV/greeks stay empty (no_rate)."""
    settle = date.fromisoformat(trade_date) if trade_date else _today()
    out = options.enrich(s, spot=spot, settle=settle, trade_date=trade_date, r=rate["r_cont"] if rate else 0.0,
                         q=p["q"], basis="auto", expiry=expiry, brapi_row=an_row)
    if rate is None:
        out.update({"iv": None, "iv_reason": "no_rate", "delta": None, "gamma": None, "vega_pp": None,
                    "theta_du": None, "rho_pp": None})
    b = an_row or {}
    out["gamma_brapi"], out["t_brapi"], out["price_source_brapi"] = b.get("gamma"), b.get("t_years"), b.get("price_source")
    return out


def load(u: str, p: dict) -> dict:
    """Chains of the selected expiries, enriched, + spot / rate / sources."""
    errors: list[str] = []
    fixture = u == fixtures.TICKER or config.MODE == "fixtures"
    chains: list[dict] = []
    first_an = None
    if fixture:
        if u != fixtures.TICKER:
            raise LookupError(f"modo fixtures: OPTA disponível só para {fixtures.TICKER} / fixtures mode: OPTA available only for {fixtures.TICKER}")
        fx = options.fixture_market()
        all_exps = fx["expirations"]
        for e in _pick(all_exps, fx["date"], p):
            chains.append({"expiry": e, "date": fx["date"], "series": fx["chains"][e], "an": {},
                           "source": fixtures.SOURCE, "ingested_at": None, "stale": False})
        spot, spot_src = fx["spot"], fixtures.SOURCE
    else:
        ex = src.expirations(u, p["refresh"])
        if ex.get("error"):
            errors.append(ex["error"])
        all_exps = ex["expirations"]
        if not all_exps:
            raise LookupError(f"{u}: sem opções negociadas na brapi / {u}: no options traded on brapi")
        for e in _pick(all_exps, _today().isoformat(), p):
            ch = src.chain(u, e, None, p["refresh"])
            if ch.get("error"):
                errors.append(f"{e}: {ch['error']}")
            if p.get("positions"):
                try:
                    snapshot = src.enrich_positions(ch, u, e, p["refresh"])
                    if snapshot.get("error"):
                        errors.append(f"{e} OI: {snapshot['error']}")
                except (SourceError, LookupError) as err:
                    errors.append(f"{e} OI: {err}")
            an_rows = {}
            try:
                an = src.analytics(u, e, None, p["refresh"])
                an_rows = an.get("rows") or {}
                first_an = first_an or an
                if an.get("error"):
                    errors.append(f"{e} analytics: {an['error']}")
            except (SourceError, LookupError) as err:  # spot + cross-check only
                errors.append(f"{e} analytics: {err}")
            chains.append({"expiry": e, "date": ch.get("date"), "series": ch["series"], "an": an_rows,
                           "source": ch["source"], "ingested_at": ch["ingested_at"], "stale": bool(ch.get("stale"))})
        spot = spot_src = None
    dates = sorted({c["date"] for c in chains if c.get("date")})
    trade_date = dates[-1] if dates else None
    if len(dates) > 1:
        errors.append(f"cadeias com pregões diferentes ({', '.join(dates)}): cada vencimento usa o seu / chains with different sessions ({', '.join(dates)}): each expiry uses its own")
    if p["spot"]:
        spot, spot_src = p["spot"], "informado (spot=)"
    elif not fixture:
        spot, spot_src = options._live_spot(u, first_an, trade_date, errors)
    if fixture:
        rate = options.risk_free(p["r"]) if p["r"] else options.fixture_rate()
    else:
        try:
            rate = options.risk_free(p["r"], trade_date)
        except LookupError as e:
            rate = None
            errors.append(f"{e} — IV, gama e GEX indisponíveis / {e} — IV, gamma and GEX unavailable")
    for c in chains:
        td = c.get("date") or trade_date
        c["enriched"] = [_enrich(s, spot=spot, trade_date=td, rate=rate, p=p, expiry=c["expiry"],
                                 an_row=c["an"].get((s["symbol"], s.get("strike")))) for s in c["series"]]
        c["capture"] = _save_captures(u, c, td, spot, rate, p) if not fixture and c["enriched"] else \
            {"saved": 0, "skipped": 0, "reason": "modo fixtures" if fixture else None}
    return {"underlying": u, "fixture": fixture, "expirations": all_exps, "chains": chains, "trade_date": trade_date,
            "spot": spot, "spot_source": spot_src, "rate": rate, "errors": errors}


# ------------------------------------------------------------------ view

NOTES = {
    "pt": [
        "Fonte: brapi Pro (cadeia de fechamento da B3). A brapi só lista séries negociadas nos 10 pregões até a data da "
        "cadeia: o OI de séries paradas há mais tempo não aparece, então todos os totais de OI cobrem só as séries listadas.",
        "Cotações de fim de dia: a fonte não informa a hora do último negócio, só o pregão; a idade é contada em pregões (DU). "
        "O OI tem data própria (openInterestDate, em geral o pregão anterior ao da cadeia).",
        "Contrato: 1 opção = 1 ação; volume e OI em quantidade de opções (lote-padrão de 100 é só a unidade de negociação). "
        "Conferido nos dados: valor negociado ÷ (volume × preço médio) ≈ 1.",
        "PCR por volume usa só o volume do pregão da cadeia (série sem negócio no pregão = 0 nesse dia); PCR nocional = "
        "prêmio negociado (valor financeiro = Σ preço × quantidade) das puts ÷ das calls.",
        "Max pain: strike que minimiza o valor intrínseco pago aos titulares no vencimento, com o OI atual — supõe que as "
        "posições abertas hoje ficam até o vencimento.",
        "GEX = Γ × OI × multiplicador × S² × 0,01: variação, em R$, da exposição em delta para um movimento de 1% do ativo. "
        "Γ recalculado aqui (Black-Scholes, DU/252, r = CDI) com a IV de cada série — a nossa, invertida do prêmio, ou a da "
        "brapi —; o gama informado pela brapi aparece só como conferência. A IV da brapi é calibrada em dias corridos/365: "
        "é convertida para a mesma variância total em DU/252 (σ₂₅₂ = σ_brapi × √(T_brapi ÷ DU/252)).",
        "IV de fechamento antigo: uma série sem negócio no pregão e sem bid e ask tem a IV invertida de um fechamento "
        "anterior contra o preço de hoje — fica fora do GEX por padrão (contada com seu OI); o bloco GEX mostra quanto "
        "do gama vem de negócio do pregão, do meio bid/ask e de fechamento antigo.",
        "Variação de OI: openInterestChange da brapi; na falta, a diferença para a captura local do pregão imediatamente "
        "anterior (só se o OI da brapi já é dessa data ou mais novo). Captura mais antiga: sem histórico, nunca zero. "
        "A data do OI da captura anterior não é guardada: supõe-se a mesma defasagem de um pregão.",
        "Virada de gama: nível do ativo em que o GEX líquido troca de sinal, recalculando o gama de cada série numa grade de "
        "preços com IV, prazo e taxa fixos (sticky strike). Paredes: strike de maior exposição de gama em calls / puts.",
    ],
    "en": [
        "Source: brapi Pro (B3 end-of-day chain). brapi lists only series traded in the 10 sessions up to the chain date: "
        "the OI of series idle for longer is missing, so every OI total covers the listed series only.",
        "End-of-day quotes: the source gives no time of the last trade, only its session; age is counted in sessions (DU). "
        "OI has its own date (openInterestDate, usually the session before the chain's).",
        "Contract: 1 option = 1 share; volume and OI counted in options (the standard lot of 100 is only the trading unit). "
        "Checked on the data: traded value ÷ (volume × average price) ≈ 1.",
        "PCR by volume uses the chain session's volume only (a series that did not trade that session = 0 that day); "
        "notional PCR = premium traded (traded value = Σ price × quantity) of puts ÷ calls.",
        "Max pain: the strike minimising the intrinsic value paid to holders at expiry, with today's OI — assumes the "
        "positions open today stay open to expiry.",
        "GEX = Γ × OI × multiplier × S² × 0.01: the R$ change of the delta exposure for a 1% move of the underlying. "
        "Γ recomputed here (Black-Scholes, DU/252, r = CDI) with each series' IV — ours, inverted from the premium, or "
        "brapi's —; brapi's reported gamma is shown only as a cross-check. brapi's IV is calibrated on calendar days/365: "
        "it is converted to the same total variance on DU/252 (σ₂₅₂ = σ_brapi × √(T_brapi ÷ DU/252)).",
        "Stale-close IV: a series without a trade in the session and without both bid and ask has its IV backed out of an "
        "older close against today's price — left out of GEX by default (counted with its OI); the GEX block shows how "
        "much gamma comes from a session trade, the bid/ask mid and an older close.",
        "OI change: brapi's openInterestChange; failing that, the difference to the local capture of the session right "
        "before (only when brapi's OI is dated that session or later). An older capture: no history, never zero. The "
        "earlier capture's OI date is not stored: the same one-session lag is assumed.",
        "Gamma flip: the underlying level where net GEX changes sign, recomputing every series' gamma on a price grid with "
        "IV, time and rate held fixed (sticky strike). Walls: strike with the largest call / put gamma exposure.",
    ],
}

CAVEAT = {
    "pt": "Contratos em aberto, sozinhos, não revelam a posição dos dealers: o OI diz quantas opções existem, não quem "
          "está comprado ou vendido. Na B3, formadores de mercado, tesourarias e o lançamento coberto do varejo (venda de "
          "calls contra ações) tornam o sinal incerto — o GEX líquido e a virada de gama valem só sob a hipótese escolhida. "
          "Gamas recalculados aqui (BS europeu, DU/252) podem diferir dos da brapi; séries sem IV e, por padrão, as com IV de "
          "fechamento antigo ficam fora do GEX, e séries ilíquidas ou paradas são marcadas (ou excluídas pelos filtros), "
          "com a parcela de OI informada em cada bloco.",
    "en": "Open interest alone does not reveal dealer positioning: OI says how many options exist, not who is long or "
          "short. On B3, market makers, bank desks and retail covered-call writing (calls sold against stock) make the sign "
          "uncertain — net GEX and the gamma flip hold only under the chosen hypothesis. Gammas recomputed here (European "
          "BS, DU/252) may differ from brapi's; series without IV and, by default, those with an IV from an older close are "
          "left out of GEX, and illiquid or idle series are flagged (or dropped by the filters), with the OI share "
          "stated on every block.",
}

SIGN_TEXT = {
    "a": ("Hipótese a: dealers comprados em calls e vendidos em puts (clientes lançam calls e compram puts) — "
          "GEX de calls +, de puts −", "Hypothesis a: dealers long calls and short puts (customers sell calls and buy "
          "puts) — call GEX +, put GEX −"),
    "b": ("Hipótese b: dealers vendidos em calls e comprados em puts (clientes compram calls e lançam puts) — "
          "GEX de calls −, de puts +", "Hypothesis b: dealers short calls and long puts (customers buy calls and sell "
          "puts) — call GEX −, put GEX +"),
    "unknown": ("Sinal desconhecido: só o gama bruto (sem sinal), sem GEX líquido nem virada",
                "Unknown sign: gross unsigned gamma only, no net GEX and no flip"),
}


def _expiry_block(c: dict, rows: list[dict], used: list[dict], mult: float, spot: float | None, du_fn) -> dict:
    td = c.get("date")
    return {"expiry": c["expiry"], "monthly": options.is_monthly(c["expiry"]), "trade_date": td,
            "du": du_fn(td, c["expiry"]) if td else None,
            "oi_dates": sorted({r["oi_date"] for r in rows if r["oi_date"]}),
            "strikes": oi_by_strike(used),
            "n_series": len(rows), "coverage": oi_coverage(rows, used), "pcr": pcr(used),
            "max_pain": max_pain(used, mult, spot), "oi_change": oi_change(used),
            "source": c["source"], "ingested_at": c["ingested_at"], "stale": c["stale"]}


def view(underlying: str, q: dict | None = None) -> dict:
    q = q or {}
    u = underlying.upper()
    if markets.route(u) is not None:
        raise LookupError("OPTA: só opções listadas da B3 — a fonte de opções (brapi) não cobre EUA, cripto ou índices macro / OPTA: only B3-listed options — the options source (brapi) does not cover US, crypto or macro indices")
    p = params(q)
    p["positions"] = q.get("positions") == "1"
    d = load(u, p)
    spot, rate = d["spot"], d["rate"]
    du_fn = _du_cache()
    every = [s for c in d["chains"] for s in c["enriched"]]
    mult_info = contract_multiplier(every)
    mult = mult_info["multiplier"]
    rows_all: list[dict] = []
    blocks = []
    for c in d["chains"]:
        prev = {} if d["fixture"] else _prev_oi(u, c["expiry"], c.get("date"))
        rows = [contract_row(s, trade_date=c.get("date"), du=du_fn, prev=prev.get((s["symbol"], s.get("strike"))),
                             p=p) for s in c["enriched"]]
        used = [r for r in rows if r["included"]]
        blocks.append(_expiry_block(c, rows, used, mult, spot, du_fn))
        rows_all += rows
    used_all = [r for r in rows_all if r["included"]]
    g = gex(used_all, spot, rate["r_cont"] if rate else None, mult, p["sign"], p["q"], p["span"],
            stale_iv=p["stale_iv"])
    for b in blocks:  # per-expiry GEX share
        ex = [r for r in used_all if r["expiry"] == b["expiry"] and r["gex"] is not None]
        b["gex"] = {"net": None if p["sign"] == "unknown" else sum(r["gex"] for r in ex) if ex else None,
                    "gross": sum(abs(r["gex"]) for r in ex) if ex else None, "n_used": len(ex)}
    strikes = oi_by_strike(used_all)
    oi_all = _sum(r["oi"] for r in rows_all)
    excluded: dict[str, int] = {}
    for r in rows_all:
        for f in r["flags"]:
            if f in LIQUIDITY_FLAGS:
                excluded[f] = excluded.get(f, 0) + 1
    td = d["trade_date"]
    today = _today()
    srcs = sorted({c["source"] for c in d["chains"] if c.get("source")})
    ingested = max((c["ingested_at"] for c in d["chains"] if c.get("ingested_at")), default=None)
    oi_dates = sorted({r["oi_date"] for r in rows_all if r["oi_date"]})
    source = " + ".join(srcs)
    asof = {"trade_date": td, "oi_date": oi_dates[-1] if oi_dates else None, "source": source, "ingested_at": ingested}
    partial_reasons = []
    if excluded:
        partial_reasons.append("séries excluídas pelos filtros ou sem OI")
    if g["excluded"]:
        partial_reasons.append("séries sem IV/gama ou com IV de fechamento antigo fora do GEX")
    return {
        "underlying": u, "spot": spot, "spot_source": d["spot_source"], "trade_date": td, "asof": asof,
        "chain_age": {"du": du_fn(td, today.isoformat()) if td else None,
                      "days": (today - date.fromisoformat(td)).days if td else None, "ingested_at": ingested},
        "params": p, "expirations": d["expirations"], "selected": [c["expiry"] for c in d["chains"]],
        "rate": rate, "contract": mult_info,
        "coverage": oi_coverage(rows_all, used_all), "filters_excluded": excluded,
        "pcr": {**pcr(used_all), "asof": td, "source": source,
                "definition": "volume: puts ÷ calls no pregão da cadeia; OI: puts ÷ calls; nocional: prêmio negociado "
                              "(valor financeiro) das puts ÷ das calls"},
        "oi": {"strikes": strikes, "concentration": concentration(strikes), "change": oi_change(used_all),
               "oi_dates": oi_dates, "asof": asof["oi_date"], "source": source},
        "expiries": blocks,
        "gex": {**g, "asof": td, "source": source, "iv_mode": p["iv"],
                "hypothesis": {"code": p["sign"], "pt": SIGN_TEXT[p["sign"]][0], "en": SIGN_TEXT[p["sign"]][1]},
                "coverage": {"oi_used": g["oi_used"] if oi_all is not None else None, "oi_total": oi_all,
                             "share": _ratio(g["oi_used"], oi_all)},
                "units": "R$ por 1% de movimento do ativo"},
        "liquidity": {**liquidity(rows_all, p["max_age"]), "asof": td, "source": source},
        "contracts": sorted(rows_all, key=lambda r: (r["expiry"] or "", r["strike"] or 0, r["side"] or "")),
        "partial": bool(partial_reasons), "partial_reasons": partial_reasons,
        "caveat": CAVEAT, "notes": NOTES,
        "source": source, "ingested_at": ingested, "stale": any(c["stale"] for c in d["chains"]),
        "errors": d["errors"], "fixture": d["fixture"],
        "capture": {"saved": sum(c["capture"]["saved"] for c in d["chains"]),
                    "skipped": sum(c["capture"]["skipped"] for c in d["chains"]),
                    "reason": next((c["capture"]["reason"] for c in d["chains"] if c["capture"]["reason"]), None)},
    }


# ------------------------------------------------------------------ routes

def h_opta(q, ticker):
    """Aggregated options analysis. q: expiry=YYYY-MM-DD|YYYY-MM|all (default: next monthly), n= (expiries with all,
    1–12, default 6), weekly=0 (monthly only with all), sign=a|b|unknown (dealer hypothesis, default a),
    iv=own|brapi, stale_iv=drop|keep (IVs from an older close in GEX, default drop), max_age= (sessions without a
    trade, off by default), min_oi=, span=0.20 (flip grid ±), r=, spot=, q= (dividend yield; spot/r/q are what-if
    inputs, never stored), refresh=1."""
    return view(ticker, q)


ROUTES_GET = [(r"^/api/opta/([A-Za-z0-9.]+)$", h_opta)]
