"""IVS: implied-volatility surface of a B3 underlying from its listed options (brapi Pro chains).

Per expiry: the smile (IV vs strike, vs forward moneyness K/F and vs call delta), the ATM IV, 25-delta risk
reversal / butterfly; across expiries: the ATM term structure (total variance, forward vol between expiries and a
calendar-arbitrage flag) and a strike x expiry grid for the 3D view. Nothing is extrapolated or smoothed: a grid
cell outside an expiry's quoted moneyness range stays empty, and a strike without a usable quote has no point.

Pricing clock and inputs (same engine as OPT, options.py):
  T = business_days(chain session, expiry) / 252                      (national calendar)
  r = ln(1 + DI1 rate at the expiry's DU)                              (B3 DI1 settlements, flat-forward
      interpolation between vertices, futures.interp_flat_forward; brapi Pro futures). Without DI1 (no token,
      source down) the flat CDI of OPT (SGS 4389 / Selic 432) is used and flagged; r= overrides both.
  q = 0: dividends are ignored. A dividend before the expiry lowers the forward, so calls look cheaper and puts
      dearer than BS with q = 0 implies (put IV up, call IV down) — read the skew of dividend payers with that in mind.
  F = S * exp(r * T); moneyness k = ln(K / F).
  Diagnostic per expiry: the forward implied by put-call parity on the strikes nearest the money and the carry
  q_implied it prices in. fwd=parity uses that carry (q = q_implied, F = parity forward) instead of q = 0, and then
  every IV is our own inversion (the source's IVs embed brapi's dividend assumption).

IV per series (iv=): "auto" (default) = the source's IV (brapi analytics: closing price, calendar days / 365,
binomial for American series) when present, else our Black-Scholes inversion of the premium; "own" = always ours;
"source" = brapi's only. Each point carries its origin. The premium is OPT's: the close if the series traded in the
chain session, else the closing bid/ask mid (older closes are excluded unless stale=1).

Smile = out-of-the-money side only (puts below the forward, calls above): ITM quotes are thin and, for American
puts, carry an early-exercise premium BS ignores. Both sides stay in `strikes` for the table.

Quality filters (never replaced by invented quotes): no trade nor two-sided book (no_quote), crossed book
(crossed), older last trade (stale), premium below min_price (below_min_price: default R$ 0.05 — deep-OTM ticks
give meaningless IVs), bid/ask mid with spread above max_spread of the mid (wide_spread), IV that does not
invert (below_intrinsic, no_time_value, ...).

US options: the options source (brapi) lists B3 series only, so IVS is B3-only. Route: ROUTES_GET.
"""

import math
from datetime import date

from . import config, fixtures, futures, markets, options
from .calendar_br import business_days
from .net import SourceError
from .sources import brapi_options as src

N_DEFAULT, N_MAX = 6, 12
MIN_DU_DEFAULT = 3
MIN_PRICE_DEFAULT = 0.05
MAX_SPREAD_DEFAULT = 0.5
SPAN_DEFAULT, SPAN_MIN, SPAN_MAX = 0.30, 0.05, 0.80
GRID_STEP = 0.025
ATM_EXTRAP = 0.05          # nearest point within 5% of the forward still reads as ATM (flagged)
IV_SANE = (0.005, 5.0)     # source IVs outside this band are ignored
IV_MODES = ("auto", "own", "source")
FWD_MODES = ("spot", "parity")


def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


# ------------------------------------------------------------------ pure helpers

def call_delta(S: float, K: float, T: float, r: float, iv: float, q: float = 0.0) -> float | None:
    """e^(-qT) N(d1): ~1 deep ITM -> 0 deep OTM (a put's delta is this minus e^(-qT))."""
    if not (S and K and T and iv) or S <= 0 or K <= 0 or T <= 0 or iv <= 0:
        return None
    d1 = (math.log(S / K) + (r - q + 0.5 * iv * iv) * T) / (iv * math.sqrt(T))
    return math.exp(-q * T) * _cdf(d1)


def parity_forward(series: list[dict], spot: float, T: float, r: float, n: int = 3) -> dict | None:
    """Forward implied by put-call parity, C - P = e^(-rT) (F - K), on the strikes where |C - P| is smallest.

    Only strikes where both sides have a fresh price (session close or closing mid) count; F is the median of
    the n estimates. q_implied = r - ln(F/S)/T is the carry the quotes price in (dividends, borrow, early exercise
    of American calls), shown as a diagnostic; fwd=parity uses it instead of q = 0."""
    by: dict[float, dict] = {}
    for s in series:
        if s.get("price_basis") in ("close", "mid") and s.get("price_used") and s.get("side") in ("call", "put"):
            by.setdefault(s["strike"], {})[s["side"]] = s["price_used"]
    pairs = sorted(((abs(v["call"] - v["put"]), k, v["call"] - v["put"]) for k, v in by.items() if "call" in v and "put" in v))
    if not pairs or T <= 0 or not spot:
        return None
    ests = sorted(k + d * math.exp(r * T) for _, k, d in pairs[:n])
    F = ests[len(ests) // 2] if len(ests) % 2 else (ests[len(ests) // 2 - 1] + ests[len(ests) // 2]) / 2
    if F <= 0:
        return None
    return {"forward": F, "q_implied": r - math.log(F / spot) / T, "strikes": sorted(k for _, k, _ in pairs[:n]),
            "ratio_to_model": F / (spot * math.exp(r * T))}


def quality(s: dict, min_price: float, max_spread: float, stale_ok: bool) -> str | None:
    """Reason to exclude one enriched series (options.enrich) from the surface, or None."""
    if s.get("side") not in ("call", "put"):
        return "no_side"
    bid, ask = s.get("bid"), s.get("ask")
    if bid and ask and bid > ask:
        return "crossed"
    price, basis = s.get("price_used"), s.get("price_basis")
    if price is None:
        return "no_quote"
    if basis == "close_stale" and not stale_ok:
        return "stale"
    if price < min_price:
        return "below_min_price"
    if basis == "mid" and max_spread > 0 and bid and ask and (ask - bid) / price > max_spread:
        return "wide_spread"
    return None


def pick_iv(s: dict, mode: str) -> tuple[float | None, str | None, str | None]:
    """(iv, origin "bs"|"source", reason when None) by iv mode."""
    src_iv = s.get("iv_brapi")
    src_ok = src_iv is not None and IV_SANE[0] < src_iv < IV_SANE[1]
    if mode == "source":
        return (src_iv, "source", None) if src_ok else (None, None, "no_source_iv")
    if mode == "auto" and src_ok:
        return src_iv, "source", None
    if s.get("iv"):
        return s["iv"], "bs", None
    return None, None, s.get("iv_reason") or "no_iv"


def interp(xs: list[float], ys: list[float], x: float) -> float | None:
    """Linear interpolation on ascending xs; None outside [xs[0], xs[-1]] (no extrapolation)."""
    if not xs or x < xs[0] or x > xs[-1]:
        return None
    for i in range(1, len(xs)):
        if x <= xs[i]:
            x0, x1 = xs[i - 1], xs[i]
            return ys[i] if x1 == x0 else ys[i - 1] + (ys[i] - ys[i - 1]) * (x - x0) / (x1 - x0)
    return ys[-1]


def atm_from_smile(smile: list[dict]) -> dict | None:
    """IV at k = 0 by linear interpolation in log-moneyness; the nearest point within ATM_EXTRAP if not bracketed."""
    pts = sorted((p["k"], p["iv"]) for p in smile)
    if not pts:
        return None
    ks, ivs = [p[0] for p in pts], [p[1] for p in pts]
    v = interp(ks, ivs, 0.0)
    if v is not None:
        return {"iv": v, "extrapolated": False}
    k, iv = min(pts, key=lambda p: abs(p[0]))
    return {"iv": iv, "extrapolated": True} if abs(k) <= ATM_EXTRAP else None


def by_delta(smile: list[dict], d: float) -> float | None:
    """IV at call delta d, interpolated along the smile (no extrapolation)."""
    pts = sorted((p["delta_call"], p["iv"]) for p in smile if p.get("delta_call") is not None)
    # delta falls with strike; keep a strictly increasing x sequence (drop ties from equal-delta far wings)
    xs, ys = [], []
    for x, y in pts:
        if not xs or x > xs[-1]:
            xs.append(x)
            ys.append(y)
    return interp(xs, ys, d)


def skew_stats(smile: list[dict], atm: float | None) -> dict:
    c25, p25 = by_delta(smile, 0.25), by_delta(smile, 0.75)  # 25Δ call; 25Δ put ≈ call delta 0.75 (put Δ = call Δ − e^(−qT))
    return {"iv_25c": c25, "iv_25p": p25,
            "rr25": c25 - p25 if c25 is not None and p25 is not None else None,
            "bf25": (c25 + p25) / 2 - atm if c25 is not None and p25 is not None and atm is not None else None}


def term_structure(exps: list[dict]) -> list[dict]:
    """ATM IV by expiry with total variance w = iv^2 T and the forward vol between consecutive expiries.

    calendar_arb = total variance falls from the previous expiry (no forward vol exists): a stale or
    mispriced quote, or a dividend/event effect, rather than a tradable arbitrage at face value."""
    out, prev = [], None
    for e in exps:
        a = e.get("atm_iv")
        row = {"expiry": e["expiry"], "du": e["du"], "t": e["t"], "atm_iv": a, "atm_extrapolated": e.get("atm_extrapolated"),
               "w": a * a * e["t"] if a is not None else None, "fwd_vol": None, "calendar_arb": False,
               "rr25": e.get("rr25"), "bf25": e.get("bf25"), "rate": e.get("rate_annual")}
        if row["w"] is not None and prev is not None and e["t"] > prev["t"]:
            dw = row["w"] - prev["w"]
            if dw > 0:
                row["fwd_vol"] = math.sqrt(dw / (e["t"] - prev["t"]))
            else:
                row["calendar_arb"] = True
        if row["w"] is not None:
            prev = row
        out.append(row)
    return out


def grid_nodes(span: float, step: float = GRID_STEP) -> list[float]:
    n = int(round(span / step))
    return [round(1 + step * i, 6) for i in range(-n, n + 1) if 1 + step * i > 0]


def surface_grid(exps: list[dict], nodes: list[float]) -> list[dict]:
    """Per expiry, IV at each K/F node, linear in k = ln(K/F) inside the expiry's quoted range; None outside."""
    rows = []
    for e in exps:
        pts = sorted((p["k"], p["iv"]) for p in e["smile"])
        ks, ivs = [p[0] for p in pts], [p[1] for p in pts]
        rows.append({"expiry": e["expiry"], "du": e["du"], "t": e["t"],
                     "iv": [interp(ks, ivs, math.log(m)) if len(ks) >= 2 else None for m in nodes]})
    return rows


# ------------------------------------------------------------------ rates

def di_vertices(settle: date) -> tuple[list[tuple[int, float]], dict]:
    """DI1 settlement rates as (DU from `settle`, annual decimal) vertices; raises on no data."""
    from .sources import brapi_futures
    ts = brapi_futures.term_structure("DI1")
    board = futures.board("DI1", ts["contracts"], prev=None)
    pts = {}
    for r in board["rows"]:
        if r.get("expired") or r.get("rate") is None or not r.get("expiry"):
            continue
        du = business_days(settle, date.fromisoformat(r["expiry"]))
        if du > 0 and du not in pts:
            pts[du] = r["rate"]
    if not pts:
        raise LookupError("DI1: nenhum vértice / DI1: no vertices")
    return sorted(pts.items()), {"source": ts["source"], "session": board["session"], "ingested_at": ts.get("ingested_at"),
                                 "stale": bool(ts.get("stale"))}


class Rates:
    """r for each expiry: override, DI1 curve, or OPT's flat CDI (fallback)."""

    def __init__(self, override, settle: date, fixture: bool, trade_date: str | None, errors: list[str]):
        self.kind, self.meta, self.vertices, self.flat = None, {}, [], None
        if override not in (None, ""):
            self.flat = options.risk_free(override)
            self.kind = "override"
            return
        if fixture:
            self.flat = options.fixture_rate()
            self.kind = "fixture"
            return
        try:
            self.vertices, self.meta = di_vertices(settle)
            self.kind = "di1"
            return
        except (SourceError, LookupError, ValueError, KeyError) as e:  # TokenMissing is a LookupError: CDI fallback
            errors.append(f"DI1: {e}")
        self.flat = options.risk_free(None, trade_date)
        self.kind = "cdi"

    def at(self, du: int) -> dict:
        if self.kind == "di1":
            a = futures.interp_flat_forward(self.vertices, max(du, 1))
            if a is not None:
                return {"annual": a, "r_cont": options.cont_rate(a), "kind": "di1"}
            a = self.vertices[-1][1]  # beyond the last DI1 vertex (never for listed equity options in practice)
            return {"annual": a, "r_cont": options.cont_rate(a), "kind": "di1_last"}
        return {"annual": self.flat["annual"], "r_cont": self.flat["r_cont"], "kind": self.kind}

    def describe(self) -> dict:
        if self.kind == "di1":
            return {"kind": "di1", "label": "DI1 (B3) interpolado flat-forward no DU do vencimento", **self.meta,
                    "vertices": [{"du": d, "rate": r} for d, r in self.vertices[:40]]}
        f = self.flat or {}
        return {"kind": self.kind, "label": {"override": "informada (r=)", "fixture": "fixture",
                                             "cdi": "CDI (SGS 4389; Selic 432) — DI1 indisponível"}.get(self.kind),
                "annual": f.get("annual"), "source": f.get("source"), "series": f.get("series"), "date": f.get("date"),
                "stale": f.get("stale", False)}


# ------------------------------------------------------------------ assembly

def _float(q: dict, key: str, default: float, lo: float, hi: float) -> float:
    v = q.get(key)
    if v in (None, ""):
        return default
    try:
        x = float(v)
    except ValueError as e:
        raise ValueError(f"{key} deve ser um número / {key} must be a number") from e
    if not lo <= x <= hi:
        raise ValueError(f"{key} deve estar entre {lo} e {hi} / {key} must be between {lo} and {hi}")
    return x


def _int(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    v = q.get(key)
    if v in (None, ""):
        return default
    if not str(v).isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} deve ser um inteiro entre {lo} e {hi} / {key} must be an integer between {lo} and {hi}")
    return int(v)


def params(q: dict) -> dict:
    mode = (q.get("iv") or "auto").lower()
    if mode not in IV_MODES:
        raise ValueError(f"iv deve ser um de {IV_MODES} / iv must be one of {IV_MODES}")
    fwd = (q.get("fwd") or "spot").lower()
    if fwd not in FWD_MODES:
        raise ValueError(f"fwd deve ser um de {FWD_MODES} / fwd must be one of {FWD_MODES}")
    return {"n": _int(q, "n", N_DEFAULT, 1, N_MAX), "weekly": q.get("weekly") == "1", "fwd": fwd,
            "min_du": _int(q, "min_du", MIN_DU_DEFAULT, 1, 60),
            "min_price": _float(q, "min_price", MIN_PRICE_DEFAULT, 0.0, 100.0),
            "max_spread": _float(q, "max_spread", MAX_SPREAD_DEFAULT, 0.0, 10.0),
            "stale": q.get("stale") == "1", "iv": mode, "span": _float(q, "span", SPAN_DEFAULT, SPAN_MIN, SPAN_MAX),
            "r": q.get("r") or None, "refresh": q.get("refresh") == "1"}


def expiry_slice(spot: float, series: list[dict], expiry: str, trade_date: str, rate: dict, p: dict,
                 brapi_rows: dict | None = None) -> dict:
    """One expiry: enrich every series (OPT's engine), filter, pick the IV, build the OTM smile."""
    settle = date.fromisoformat(trade_date)
    du, T = options.year_fraction(settle, date.fromisoformat(expiry))
    r = rate["r_cont"]
    rows = brapi_rows or {}

    def enrich_all(div_q: float, with_source: bool) -> list[dict]:
        return [options.enrich(s, spot=spot, settle=settle, trade_date=trade_date, r=r, q=div_q, basis="auto", expiry=expiry,
                               brapi_row=rows.get((s["symbol"], s.get("strike"))) if with_source else None)
                for s in series]

    enriched = enrich_all(0.0, True)
    par = parity_forward(enriched, spot, T, r)
    div_q, fwd_used = 0.0, "spot"
    if p["fwd"] == "parity" and par:
        # the source's IVs embed brapi's own dividend yield: in parity mode every IV is ours, on the implied carry
        div_q, fwd_used = par["q_implied"], "parity"
        enriched = enrich_all(div_q, False)
    F = spot * math.exp((r - div_q) * T)
    excluded: dict[str, int] = {}
    pts = []
    for s in enriched:
        if (s.get("expiration") or expiry) != expiry or s.get("strike") is None:
            continue
        reason = quality(s, p["min_price"], p["max_spread"], p["stale"])
        iv, origin = None, None
        if reason is None:
            iv, origin, reason = pick_iv(s, "own" if fwd_used == "parity" else p["iv"])
        K = s["strike"]
        pt = {"symbol": s["symbol"], "side": s.get("side"), "strike": K, "k": math.log(K / F), "mny": K / spot, "mnyf": K / F,
              "price": s.get("price_used"), "basis": s.get("price_basis"), "bid": s.get("bid"), "ask": s.get("ask"),
              "close": s.get("close"), "quote_date": s.get("quote_date"), "volume": s.get("volume"),
              "trades": s.get("trades"), "oi": s.get("open_interest"), "style": s.get("style"),
              "iv": iv, "origin": origin, "iv_bs": s.get("iv"), "iv_source": s.get("iv_brapi"),
              "excluded": reason, "inferred": s.get("inferred") or []}
        pt["delta_call"] = call_delta(spot, K, T, r, iv, div_q) if iv else None
        pt["otm"] = (s.get("side") == "call" and K >= F) or (s.get("side") == "put" and K < F)
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        pts.append(pt)
    # OTM smile; duplicate (side, strike) series keep the most traded one
    best: dict[tuple, dict] = {}
    for x in pts:
        if x["iv"] is None or not x["otm"]:
            continue
        key = (x["side"], x["strike"])
        cur = best.get(key)
        if cur is None or (x.get("volume") or 0) > (cur.get("volume") or 0):
            best[key] = x
    smile = sorted(best.values(), key=lambda x: x["strike"])
    atm = atm_from_smile(smile)
    sk = skew_stats(smile, atm["iv"] if atm else None)
    return {"expiry": expiry, "monthly": options.is_monthly(expiry), "trade_date": trade_date, "du": du, "t": T,
            "rate_annual": rate["annual"], "r_cont": r, "rate_kind": rate["kind"], "forward": F, "fwd_used": fwd_used,
            "q": div_q, "parity": par,
            "smile": [{k: x[k] for k in ("strike", "k", "mny", "mnyf", "iv", "origin", "side", "delta_call", "symbol")} for x in smile],
            "atm_iv": atm["iv"] if atm else None, "atm_extrapolated": atm["extrapolated"] if atm else None, **sk,
            "points": sorted(pts, key=lambda x: (x["strike"], x["side"] or "")), "n_series": len(pts),
            "n_smile": len(smile), "excluded": excluded,
            "origins": {o: sum(1 for x in smile if x["origin"] == o) for o in ("bs", "source")}}


def _today() -> date:  # patched in tests
    return date.today()


def _pick_expiries(exps: list[str], ref: str, p: dict) -> list[str]:
    ref_d = date.fromisoformat(ref)
    out = []
    for e in exps:
        if e < ref or (not p["weekly"] and not options.is_monthly(e)):
            continue
        if business_days(ref_d, date.fromisoformat(e)) < p["min_du"]:
            continue
        out.append(e)
    return out[:p["n"]]


def surface(underlying: str, q: dict | None = None) -> dict:
    q = q or {}
    u = underlying.upper()
    if u in ("BTC", "ETH", "BTC.CRYPTO", "ETH.CRYPTO", "BTC.CR", "ETH.CR", "BTC-USD.CRYPTO", "ETH-USD.CRYPTO"):
        from . import deribit_api
        return deribit_api.deribit_surface(u, params(q))
    if markets.route(u) is not None:
        raise LookupError("IVS: só opções listadas da B3 (ou BTC/ETH via Deribit) — a fonte de opções não cobre EUA ou índices macro / IVS: only B3-listed options (or BTC/ETH via Deribit)")
    p = params(q)
    errors: list[str] = []
    fixture = u == fixtures.TICKER or config.MODE == "fixtures"
    chains: list[dict] = []
    if fixture:
        if u != fixtures.TICKER:
            raise LookupError(f"modo fixtures: IVS disponível só para {fixtures.TICKER} / fixtures mode: IVS available only for {fixtures.TICKER}")
        fx = options.fixture_market()
        all_exps = fx["expirations"]
        trade_date = fx["date"]
        spot, spot_src = fx["spot"], fixtures.SOURCE
        for e in _pick_expiries(all_exps, trade_date, p):
            chains.append({"expiry": e, "date": trade_date, "series": fx["chains"][e], "an": {},
                           "source": fixtures.SOURCE, "ingested_at": None, "stale": False})
    else:
        ex = src.expirations(u, p["refresh"])
        if ex.get("error"):
            errors.append(ex["error"])
        all_exps = ex["expirations"]
        if not all_exps:
            raise LookupError(f"{u}: sem opções negociadas na brapi / {u}: no options traded on brapi")
        picked = _pick_expiries(all_exps, _today().isoformat(), p)
        if not picked:
            raise LookupError(f"{u}: nenhum vencimento {'' if p['weekly'] else 'mensal '}com {p['min_du']}+ DU / {u}: no {'' if p['weekly'] else 'monthly '}expiry with {p['min_du']}+ business days")
        first_an = None
        for e in picked:
            ch = src.chain(u, e, None, p["refresh"])
            if ch.get("error"):
                errors.append(f"{e}: {ch['error']}")
            an_rows = {}
            if p["iv"] != "own":
                try:
                    an = src.analytics(u, e, None, p["refresh"])
                    an_rows = an.get("rows") or {}
                    first_an = first_an or an
                    if an.get("error"):
                        errors.append(f"{e} analytics: {an['error']}")
                except (SourceError, LookupError) as err:  # source IV is optional (auto falls back to ours)
                    errors.append(f"{e} analytics: {err}")
            chains.append({"expiry": e, "date": ch.get("date"), "series": ch["series"], "an": an_rows,
                           "source": ch["source"], "ingested_at": ch["ingested_at"], "stale": bool(ch.get("stale"))})
        dates = sorted({c["date"] for c in chains if c.get("date")})
        trade_date = dates[-1] if dates else _today().isoformat()
        if len(dates) > 1:
            errors.append(f"cadeias com pregões diferentes ({', '.join(dates)}): cada vencimento usa o seu / chains with different sessions ({', '.join(dates)}): each expiry uses its own")
        if q.get("spot"):
            spot, spot_src = float(q["spot"]), "informado (spot=)"
        else:
            spot, spot_src = options._live_spot(u, first_an, trade_date, errors)
    if not spot:
        raise LookupError(f"{u}: sem preço do ativo-objeto / {u}: no underlying price")
    if q.get("spot") and fixture:
        spot, spot_src = float(q["spot"]), "informado (spot=)"
    settle = date.fromisoformat(trade_date)
    rates = Rates(p["r"], settle, fixture, trade_date, errors)
    exps = []
    for c in chains:
        td = c.get("date") or trade_date
        du, _ = options.year_fraction(date.fromisoformat(td), date.fromisoformat(c["expiry"]))
        if du < p["min_du"]:
            continue
        rate = rates.at(business_days(settle, date.fromisoformat(c["expiry"])))
        exps.append(expiry_slice(spot, c["series"], c["expiry"], td, rate, p, c["an"]))
    exps.sort(key=lambda e: e["expiry"])
    nodes = grid_nodes(p["span"])
    usable = [e for e in exps if e["n_smile"] >= 2]
    excluded: dict[str, int] = {}
    for e in exps:
        for k, n in e["excluded"].items():
            excluded[k] = excluded.get(k, 0) + n
    ivs = [x["iv"] for e in usable for x in e["smile"]]
    srcs = sorted({c["source"] for c in chains if c.get("source")})
    return {
        "underlying": u, "spot": spot, "spot_source": spot_src, "trade_date": trade_date, "params": p,
        "expirations": all_exps, "expiries": exps, "term": term_structure(exps),
        "grid": {"mny": nodes, "rows": surface_grid(usable, nodes)},
        "iv_range": [min(ivs), max(ivs)] if ivs else None,
        "rates": rates.describe(), "excluded": excluded,
        "n_points": sum(e["n_smile"] for e in exps), "n_series": sum(e["n_series"] for e in exps),
        "source": " + ".join(srcs), "ingested_at": max((c["ingested_at"] for c in chains if c.get("ingested_at")), default=None),
        "stale": any(c["stale"] for c in chains), "errors": errors, "fixture": fixture,
        "notes": {
            "pt": ["T = dias úteis/252 (calendário nacional) a partir do pregão da cadeia; r = ln(1 + DI1 interpolado "
                   "flat-forward no DU do vencimento) (CDI plano se o DI1 faltar).",
                   "Dividendos ignorados (q = 0): um provento antes do vencimento baixa o forward, então a IV das puts "
                   "sobe e a das calls cai em relação ao que o BS com q = 0 mostra. Diagnóstico: forward implícito pela "
                   "paridade put-call nos strikes perto do dinheiro e o carrego q que ele embute; fwd=parity usa esse q "
                   "(todas as IVs passam a ser BS próprio).",
                   "Sorriso = lado fora do dinheiro (puts abaixo do forward, calls acima). IV da fonte (brapi: dias "
                   "corridos/365, binomial nas americanas) quando existe (iv=auto); senão BS europeu próprio sobre o "
                   "fechamento do pregão ou o meio do bid/ask de fechamento.",
                   "Excluídos: sem negócio nem livro, livro cruzado, último negócio antigo, prêmio abaixo do mínimo, "
                   "spread largo e IV que não inverte. Nada é extrapolado: células fora do intervalo cotado ficam vazias."],
            "en": ["T = business days/252 (national calendar) from the chain's session; r = ln(1 + DI1 interpolated "
                   "flat-forward at the expiry's DU) (flat CDI when DI1 is missing).",
                   "Dividends ignored (q = 0): a payout before expiry lowers the forward, so put IV rises and call IV "
                   "falls relative to what BS with q = 0 shows. Diagnostic: the forward implied by put-call parity on "
                   "the strikes nearest the money and the carry q it prices in; fwd=parity uses that q (all IVs are then "
                   "our own BS).",
                   "Smile = out-of-the-money side (puts below the forward, calls above). Source IV (brapi: calendar "
                   "days/365, binomial for American series) when present (iv=auto); otherwise our European BS on the "
                   "session close or the closing bid/ask mid.",
                   "Excluded: no trade nor book, crossed book, older last trade, premium below the minimum, wide spread "
                   "and IV that does not invert. Nothing is extrapolated: cells outside the quoted range stay empty."]},
    }


# ------------------------------------------------------------------ routes

def h_ivs(q, ticker):
    """IV surface. q: n= (expiries, 1–12, default 6), weekly=1, min_du=3, min_price=0.05, max_spread=0.5,
    stale=1, iv=auto|own|source, fwd=spot|parity, span=0.30 (grid K/F ± span), r= (annual override), spot=, refresh=1."""
    return surface(ticker, q)


ROUTES_GET = [(r"^/api/ivs/([A-Za-z0-9.]+)$", h_ivs)]
