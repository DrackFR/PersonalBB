"""OPTUS (US option chains: Cboe delayed, else Yahoo, else Nasdaq) and VXC (VIX futures term structure, Cboe settlements).

  GET /api/optus/<SYM>?expiry=&root=   one expiry's chain (calls | strike | puts), smile, ATM term structure,
                                       put/call OI and volume, expected move, 25-delta skew, spreads and quote age
  GET /api/vxc?months=                 VX curve on the latest settlement date, VIX spot, contango, roll, history of
                                       the front–second spread and of the 30-day constant-maturity future

IV and greeks are Cboe's own (published per series; the model is Cboe's, American-style for equities and ETFs),
used as given and labelled — they are not recomputed here. Days to expiry are calendar days from the chain's session.
Quotes are delayed ≥ 15 min and the file is a snapshot (its UTC timestamp and age are returned); personal use only.

When Cboe refuses or has no chain for the symbol, the same view is built from Yahoo (its own published IV; deltas are
Black-Scholes here) or Nasdaq (bid/ask and OI only; IV and delta backed out of the mid here). The answer names the
provider and how IV and delta were obtained. Yahoo is asked for the chosen expiry plus a few along the curve.

VX definitions (vol points unless %):
  contango %         = M2 / M1 − 1 (negative = backwardation)
  front premium %    = M1 / VIX − 1
  roll per day       = (M1 − VIX) / business days to M1's expiry — how fast M1 converges to spot if VIX stays put
  VX30               = M1 and M2 interpolated linearly in calendar days to a 30-day constant maturity
  30-day roll %      = VX30 / VIX − 1 — what a constant 30-day long VX position loses in a month if VIX and the
                       curve stay where they are (a short gains it); an assumption, not a forecast.
"""

from datetime import date, datetime, timedelta, timezone

from . import config, options
from .kvcache import cached
from .net import SourceError
from .sources import cboe, etf_options, yahoo

MONTH_CODES = "FGHJKMNQUVXZ"
CURVE_MAX = 9


def _mid(s: dict | None) -> float | None:
    if not s:
        return None
    b, a = s.get("bid"), s.get("ask")
    return (a + b) / 2 if b and a and a >= b else None


def third_friday(d: date) -> bool:
    return d.weekday() == 4 and 15 <= d.day <= 21


def standard_root(und: str, roots: set[str]) -> str | None:
    for r in (und, f"{und}W", f"{und}P"):
        if r in roots:
            return r
    return None


def pick_expiry(exps: list[str], wanted: str | None, session: str | None) -> str:
    if wanted:
        w = wanted.strip()
        hit = [e for e in exps if e.startswith(w)]
        if not hit:
            raise LookupError(f"vencimento {w} não existe nesta cadeia / expiry {w} does not exist in this chain")
        return hit[0]
    ref = date.fromisoformat(session) if session else date.today()
    monthly = [e for e in exps if third_friday(date.fromisoformat(e)) and (date.fromisoformat(e) - ref).days >= 7]
    return monthly[0] if monthly else exps[0]


def by_strike(series: list[dict]) -> list[dict]:
    rows: dict[float, dict] = {}
    for s in series:
        row = rows.setdefault(s["strike"], {"strike": s["strike"], "call": None, "put": None})
        row[s["side"]] = s
    return [rows[k] for k in sorted(rows)]


def _nearest(rows: list[dict], spot: float) -> dict | None:
    return min(rows, key=lambda r: abs(r["strike"] - spot)) if rows and spot else None


def atm_iv(rows: list[dict], spot: float) -> float | None:
    r = _nearest(rows, spot)
    if not r:
        return None
    ivs = [x["iv_cboe"] for x in (r["call"], r["put"]) if x and x.get("iv_cboe")]
    return sum(ivs) / len(ivs) if ivs else None


def delta_iv(series: list[dict], side: str, target: float) -> float | None:
    """IV at |delta| = target, linear between the two series bracketing it (Cboe deltas)."""
    pts = sorted((abs(s["delta_cboe"]), s["iv_cboe"]) for s in series
                 if s["side"] == side and s.get("delta_cboe") is not None and s.get("iv_cboe"))
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if d0 <= target <= d1 and d1 > d0:
            return v0 + (v1 - v0) * (target - d0) / (d1 - d0)
    return None


def aggregates(series: list[dict], rows: list[dict], spot: float | None) -> dict:
    calls = [s for s in series if s["side"] == "call"]
    puts = [s for s in series if s["side"] == "put"]
    tot = lambda xs, k: sum(s.get(k) or 0 for s in xs)
    c_oi, p_oi, c_v, p_v = tot(calls, "open_interest"), tot(puts, "open_interest"), tot(calls, "volume"), tot(puts, "volume")
    atm = _nearest(rows, spot) if spot else None
    straddle = None
    if atm and _mid(atm["call"]) is not None and _mid(atm["put"]) is not None:
        straddle = _mid(atm["call"]) + _mid(atm["put"])
    near = [s for s in series if spot and abs(s["strike"] / spot - 1) <= 0.10]
    spreads = sorted((s["ask"] - s["bid"]) / _mid(s) for s in near if _mid(s))
    p25, c25 = delta_iv(series, "put", 0.25), delta_iv(series, "call", 0.25)
    top = lambda xs: [{"strike": s["strike"], "oi": s["open_interest"]} for s in
                      sorted((s for s in xs if s.get("open_interest")), key=lambda s: -s["open_interest"])[:5]]
    return {
        "call_oi": c_oi, "put_oi": p_oi, "pc_oi": p_oi / c_oi if c_oi else None,
        "call_volume": c_v, "put_volume": p_v, "pc_volume": p_v / c_v if c_v else None,
        "atm_strike": atm["strike"] if atm else None, "atm_iv": atm_iv(rows, spot) if spot else None,
        "straddle": straddle, "expected_move_pct": straddle / spot if straddle and spot else None,
        "put25_iv": p25, "call25_iv": c25, "skew25": p25 - c25 if p25 is not None and c25 is not None else None,
        "near_count": len(near), "near_quoted": len(spreads),
        "median_spread_pct": spreads[len(spreads) // 2] if spreads else None,
        "top_call_oi": top(calls), "top_put_oi": top(puts),
    }


SMILE_BAND = 0.30  # strikes within ±30% of spot: Cboe's IV on deep-ITM / far-wing series runs to several hundred %


def smile(rows: list[dict], spot: float | None, band: float = SMILE_BAND) -> list[dict]:
    """OTM IV per strike (puts below spot, calls above) plus both sides, for strikes within ±band of spot; a side
    counts only when it has a bid (an unquoted series' IV is a model number, not a market one)."""
    out = []
    iv = lambda s: s.get("iv_cboe") if s.get("bid") else None
    for r in rows:
        if spot and abs(r["strike"] / spot - 1) > band:
            continue
        c, p = r["call"] or {}, r["put"] or {}
        otm = iv(p if spot and r["strike"] < spot else c)
        out.append({"strike": r["strike"], "iv_otm": otm, "iv_call": iv(c), "iv_put": iv(p),
                    "oi_call": c.get("open_interest"), "oi_put": p.get("open_interest")})
    return out


def _age_min(ts: str | None, now: datetime | None = None) -> float | None:
    try:
        t = datetime.strptime(ts or "", "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return round(((now or datetime.now(timezone.utc)) - t).total_seconds() / 60, 1)


# ------------------------------------------------------------------ chain from the first provider that answers

FALLBACK_TTL = 15 * 60
NASDAQ_ASSETS = ("stocks", "etf", "index")
NOTE_YAHOO = ("A Cboe não respondeu: cadeia do Yahoo Finance (não oficial, uso pessoal, com atraso). A IV é a publicada pelo Yahoo; o delta é "
              "Black-Scholes calculado aqui com essa IV, taxa {rate} e sem dividendos. Só alguns vencimentos foram lidos para a curva a termo.|"
              "Cboe did not answer: chain from Yahoo Finance (unofficial, personal use, delayed). The IV is the one Yahoo publishes; delta is "
              "Black-Scholes computed here from that IV, rate {rate} and no dividends. Only some expiries were read for the term structure.")
NOTE_NASDAQ = ("A Cboe e o Yahoo não responderam: cadeia da Nasdaq (bid/ask e OI). IV e delta são calculados aqui (Black-Scholes sobre o meio do "
               "bid/ask, taxa {rate}, sem dividendos).|"
               "Cboe and Yahoo did not answer: Nasdaq chain (bid/ask and OI). IV and delta are computed here (Black-Scholes on the bid/ask mid, "
               "rate {rate}, no dividends).")


def _rate() -> tuple[float, str]:
    """(continuous rate, label) of the 3-month T-bill; 0 when it cannot be read (said in the label)."""
    from .optbacktest import rate_points
    try:
        pts, src = rate_points("US", 1, [])
        d, a = pts[-1]
        return options.cont_rate(a), f"{a * 100:.2f}% ({src}, {d})"
    except Exception:  # noqa: BLE001 — the chain stands without a rate
        return 0.0, "0% (T-bill indisponível / unavailable)"


def _series(root: str, und: str, expiration: str, side: str, strike: float, **kw) -> dict:
    return {"symbol": None, "underlying": und, "side": side, "style": None, "market": "US", "strike": strike, "lot": 100,
            "expiration": expiration, "first_trade": None, "last_trade": None, "open": None, "high": None, "low": None, "average": None,
            "close": None, "reference": None, "bid": None, "ask": None, "trades": None, "volume": None, "financial_volume": None,
            "quote_date": None, "open_interest": None, "oi_change": None, "oi_date": None, "root": root, "iv_cboe": None, "delta_cboe": None,
            "gamma_cboe": None, "vega_cboe": None, "theta_cboe": None, "rho_cboe": None, "theo_cboe": None, "last_trade_time": None, **kw}


def add_greeks(series: list[dict], spot: float | None, session: str, r: float, iv_from_mid: bool) -> None:
    """Delta (and, with iv_from_mid, the IV) by Black-Scholes on calendar days / 365 from the session."""
    ref = date.fromisoformat(session)
    for s in series:
        T = (date.fromisoformat(s["expiration"]) - ref).days / 365
        if not spot or T <= 0:
            continue
        if iv_from_mid and (m := _mid(s)):
            s["iv_cboe"] = options.implied_vol(m, spot, s["strike"], T, r, s["side"])[0]
        if s["iv_cboe"]:
            s["delta_cboe"] = options.greeks(spot, s["strike"], T, r, s["iv_cboe"], s["side"]).get("delta")


def parse_yahoo_chain(d: dict, und: str) -> tuple[dict, list[dict], list[str]]:
    """(quote block of the answer, series of its expiry, every listed expiry)."""
    r = (((d or {}).get("optionChain") or {}).get("result") or [None])[0]
    if not r:
        raise LookupError(f"{und}: sem opções no Yahoo / no options on Yahoo")
    tz = timezone(timedelta(milliseconds=cboe._num((r.get("quote") or {}).get("gmtOffSetMilliseconds")) or -18000000))
    out = []
    for o in r.get("options") or []:
        for key, side in (("calls", "call"), ("puts", "put")):
            for x in o.get(key) or []:
                occ = cboe.parse_occ(x.get("contractSymbol"))
                if not occ:
                    continue
                iv, lt = cboe._num(x.get("impliedVolatility")), x.get("lastTradeDate")
                bid, ask = cboe._px(x.get("bid")), cboe._px(x.get("ask"))
                out.append(_series(
                    occ["root"], und, occ["expiration"], side, occ["strike"], symbol=x["contractSymbol"], bid=bid, ask=ask,
                    close=cboe._px(x.get("lastPrice")), volume=cboe._num(x.get("volume")), open_interest=cboe._num(x.get("openInterest")),
                    iv_cboe=iv if iv and iv > 0.005 and (bid or ask) else None,  # Yahoo sends 0.00001 for a series without quotes
                    quote_date=datetime.fromtimestamp(lt, tz).date().isoformat() if lt else None))
    exps = [datetime.fromtimestamp(t, timezone.utc).date().isoformat() for t in r.get("expirationDates") or []]
    return r.get("quote") or {}, out, exps


_PART = ("symbol", "root", "expiration", "side", "strike", "bid", "ask", "close", "volume", "open_interest", "iv_cboe", "quote_date")


def _yahoo_part(ysym: str, und: str, stamp: int | None) -> tuple[dict, list[dict], list[str], str, bool]:
    """One expiry's answer (the nearest one without a stamp), kept 15 min as compact rows."""
    def fetch():
        q, series, exps = parse_yahoo_chain(etf_options._yahoo_get(ysym, stamp), und)
        keep = ("regularMarketPrice", "regularMarketTime", "gmtOffSetMilliseconds", "bid", "ask", "regularMarketOpen", "regularMarketDayHigh",
                "regularMarketDayLow", "regularMarketPreviousClose", "regularMarketVolume", "regularMarketChangePercent")
        return {"quote": {k: q.get(k) for k in keep}, "rows": [[s[k] for k in _PART] for s in series], "exps": exps}
    d, ingested, stale = cached(f"optus:yh:{ysym}:{stamp or ''}", FALLBACK_TTL, fetch)
    out = []
    for row in d["rows"]:
        x = dict(zip(_PART, row))
        out.append(_series(x.pop("root"), und, x.pop("expiration"), x.pop("side"), x.pop("strike"), **x))
    return d["quote"], out, d["exps"], ingested, stale


def _yahoo_raw(sym: str, want: list[str]) -> dict:
    cs = cboe.cboe_symbol(sym)
    und, index = cs.lstrip("_"), cs.startswith("_")
    ysym = f"^{und}" if index else und.replace(".", "-")
    quote, series, exps, ingested, stale = _yahoo_part(ysym, und, None)
    stamps = {e: int(datetime.fromisoformat(e).replace(tzinfo=timezone.utc).timestamp()) for e in exps}
    when = quote.get("regularMarketTime")
    at = datetime.fromtimestamp(when, timezone.utc) if when else datetime.now(timezone.utc)
    session = at.astimezone(timezone(timedelta(milliseconds=cboe._num(quote.get("gmtOffSetMilliseconds")) or -18000000))).date().isoformat()
    got = {s["expiration"] for s in series}
    picks = [pick_expiry([e for e in exps if e >= session] or exps, None, session)] if exps else []
    picks += [e for e in want if e in stamps]
    picks += [datetime.fromtimestamp(t, timezone.utc).date().isoformat() for t in etf_options.spread_expiries(list(stamps.values()))]
    for e in dict.fromkeys(picks):
        if e not in got:
            series += _yahoo_part(ysym, und, stamps[e])[1]
            got.add(e)
    if not series:
        raise LookupError(f"{sym}: cadeia vazia no Yahoo / {sym}: empty chain on Yahoo")
    r, label = _rate()
    spot = cboe._num(quote.get("regularMarketPrice"))
    add_greeks(series, spot, session, r, False)
    q = {"current_price": spot, "close": spot, "bid": cboe._px(quote.get("bid")), "ask": cboe._px(quote.get("ask")),
         "open": cboe._px(quote.get("regularMarketOpen")), "high": cboe._px(quote.get("regularMarketDayHigh")),
         "low": cboe._px(quote.get("regularMarketDayLow")), "prev_day_close": cboe._px(quote.get("regularMarketPreviousClose")),
         "volume": cboe._num(quote.get("regularMarketVolume")), "iv30": None, "price_change_percent": cboe._num(quote.get("regularMarketChangePercent"))}
    return {"underlying": und, "index": index, "timestamp": at.strftime("%Y-%m-%d %H:%M:%S"), "session": session, "quote": q, "series": series,
            "expirations": sorted(exps), "cboe_symbol": ysym, "source": yahoo.LABEL, "url": f"https://finance.yahoo.com/quote/{ysym}/options",
            "note": NOTE_YAHOO.format(rate=label), "ingested_at": ingested, "stale": stale}


def _nasdaq_raw(sym: str, want: list[str]) -> dict:
    cs = cboe.cboe_symbol(sym)
    und, index = cs.lstrip("_"), cs.startswith("_")
    err: Exception | None = None
    for kind in (("index",) if index else NASDAQ_ASSETS[:2]):
        try:
            c, ingested, stale = cached(f"optus:nq:{und}:{kind}", FALLBACK_TTL, lambda kind=kind: etf_options.from_nasdaq(und, kind))
        except (SourceError, LookupError) as e:
            err = e
            continue
        if not c["expiries"] or not c["spot"]:
            continue
        series = [_series(und, und, e, side, k, bid=b or None, ask=a or None, open_interest=oi)
                  for e, legs in c["expiries"].items() for k, side, b, a, oi in legs]
        r, label = _rate()
        add_greeks(series, c["spot"], c["date"], r, True)
        return {"underlying": und, "index": index, "timestamp": None, "session": c["date"],
                "quote": {"current_price": c["spot"], "close": c["spot"]}, "series": series, "expirations": sorted(c["expiries"]), "cboe_symbol": und,
                "source": etf_options.NASDAQ, "ingested_at": ingested, "stale": stale, "note": NOTE_NASDAQ.format(rate=label),
                "url": f"https://www.nasdaq.com/market-activity/{kind}/{und.lower()}/option-chain"}
    raise err or LookupError(f"{sym}: sem opções na Nasdaq / {sym}: no options on Nasdaq")


def raw_chain(sym: str, want=()) -> dict:
    """cboe.raw_chain, or the same shape from Yahoo / Nasdaq (extra keys: expirations, note, url, errors). `want` = expiries
    that must be in the answer (Yahoo serves one expiry per request)."""
    try:
        return cboe.raw_chain(sym)
    except (SourceError, LookupError) as e:
        if config.MODE == "fixtures":
            raise
        first = e
    errs = [str(first)]
    for fn in (_yahoo_raw, _nasdaq_raw):
        try:
            return {**fn(sym, list(want)), "errors": [str(first)]}
        except (SourceError, LookupError, OSError) as e:  # OSError: the crumb session
            errs.append(str(e) or type(e).__name__)
    if isinstance(first, SourceError):
        raise SourceError(first.source, "; ".join(errs), first.status)
    raise LookupError("; ".join(errs))


def ensure(raw: dict, sym: str, want: list[str]) -> dict:
    """The chain with the wanted expiries loaded (a no-op for providers that send the whole chain)."""
    have = {s["expiration"] for s in raw["series"]}
    return raw_chain(sym, want) if any(e not in have for e in want) else raw


def open_expiries(raw: dict) -> list[str]:
    floor = raw["session"] or ""
    return sorted(e for e in (raw.get("expirations") or {s["expiration"] for s in raw["series"]}) if e >= floor)


def chain_view(sym: str, q: dict | None = None) -> dict:
    q = q or {}
    raw = raw_chain(sym)
    und, session = raw["underlying"], raw["session"]
    spot = raw["quote"].get("current_price") or raw["quote"].get("close")
    exps = open_expiries(raw)
    if not exps:
        raise LookupError(f"{sym}: cadeia sem vencimentos em aberto / {sym}: chain has no open expiries")
    expiry = pick_expiry(exps, q.get("expiry"), session)
    raw = ensure(raw, sym, [expiry])
    in_exp = [s for s in raw["series"] if s["expiration"] == expiry]
    roots: dict[str, int] = {}
    for s in in_exp:
        roots[s["root"]] = roots.get(s["root"], 0) + 1
    if not in_exp:
        raise LookupError(f"{sym}: sem séries em {expiry} / {sym}: no series in {expiry}")
    root = (q.get("root") or "").upper() or standard_root(und, set(roots)) or max(roots, key=roots.get)
    if root not in roots:
        raise LookupError(f"raiz {root} não existe no vencimento {expiry}: {', '.join(sorted(roots))} / root {root} does not exist in expiry {expiry}: {', '.join(sorted(roots))}")
    series = [s for s in in_exp if s["root"] == root]
    rows = by_strike(series)
    ref = date.fromisoformat(session) if session else date.today()
    term = []
    for e in exps:
        es = [s for s in raw["series"] if s["expiration"] == e]
        rts = {s["root"] for s in es}
        r0 = standard_root(und, rts) or (root if root in rts else None)
        if not r0:
            continue
        iv = atm_iv(by_strike([s for s in es if s["root"] == r0]), spot)
        term.append({"expiry": e, "days": (date.fromisoformat(e) - ref).days, "root": r0, "atm_iv": iv,
                     "monthly": third_friday(date.fromisoformat(e))})
    nonstd = sorted(r for r in {s["root"] for s in raw["series"]} if r not in (und, f"{und}W", f"{und}P"))
    notes = [raw["note"]] if raw.get("note") else [
        cboe.DELAY_NOTE,
        "IV e gregas são as publicadas pela Cboe (modelo da Cboe), não recalculadas aqui.|"
        "IV and greeks are those published by Cboe (Cboe's model), not recomputed here."]
    if nonstd:
        notes.append(f"Raízes não padrão na cadeia (ajustadas/outras): {', '.join(nonstd)} — escolha em Raiz.|"
                     f"Non-standard roots in the chain (adjusted/other): {', '.join(nonstd)} — pick them under Root.")
    return {
        "underlying": und, "cboe_symbol": raw["cboe_symbol"], "index": raw["index"], "spot": spot, "quote": raw["quote"],
        "session": session, "timestamp": raw["timestamp"], "age_min": _age_min(raw["timestamp"]),
        "expirations": exps, "expiry": expiry, "days": (date.fromisoformat(expiry) - ref).days,
        "monthly": third_friday(date.fromisoformat(expiry)), "roots": roots, "root": root,
        "rows": rows, "series_count": len(series), "agg": aggregates(series, rows, spot), "smile": smile(rows, spot),
        "term": term, "notes": notes, "delayed": True, "source": raw["source"], "url": raw.get("url") or cboe.PAGE_OPT,
        "errors": raw.get("errors") or [],
        "ingested_at": raw["ingested_at"], "stale": raw["stale"],
    }


# ------------------------------------------------------------------ VX

def contract_label(expiry: str) -> str:
    """Contract month (the month before the third-Friday month it settles against = its own month)."""
    d = date.fromisoformat(expiry)
    return f"{MONTH_CODES[d.month - 1]}{d.year % 100:02d}"


def _bdays(a: date, b: date) -> int:
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if cboe._business(d):
            n += 1
    return n


def vx30(m1: float, d1: int, m2: float | None, d2: int | None) -> float | None:
    if m2 is None or d2 is None or d2 <= d1:
        return m1 if d1 >= 30 else None
    w = min(1.0, max(0.0, (30 - d1) / (d2 - d1)))
    return m1 + (m2 - m1) * w


def build_history(contracts: list[dict], vix: dict[str, float], start: str) -> list[dict]:
    """One row per trade date ≥ start: front (first expiry after the date) and second contract settlements."""
    by_date: dict[str, dict[str, float]] = {}
    for c in contracts:
        for r in c["rows"]:
            if r["settle"] is not None and r["date"] >= start:
                by_date.setdefault(r["date"], {})[c["expiry"]] = r["settle"]
    out = []
    for d in sorted(by_date):
        live = sorted((e, v) for e, v in by_date[d].items() if e > d)
        if len(live) < 2:
            continue
        (e1, m1), (e2, m2) = live[0], live[1]
        dd = date.fromisoformat(d)
        d1, d2 = (date.fromisoformat(e1) - dd).days, (date.fromisoformat(e2) - dd).days
        out.append({"date": d, "m1": m1, "m2": m2, "e1": e1, "spread": m2 - m1, "contango_pct": (m2 / m1 - 1) * 100,
                    "vix": vix.get(d), "vx30": vx30(m1, d1, m2, d2)})
    return out


def curve_on(contracts: list[dict], on: str) -> list[dict]:
    out = []
    for c in contracts:
        if c["expiry"] <= on:
            continue
        r = next((r for r in reversed(c["rows"]) if r["date"] <= on and r["settle"] is not None), None)
        if not r:
            continue
        out.append({"expiry": c["expiry"], "contract": contract_label(c["expiry"]), "settle": r["settle"],
                    "as_of": r["date"], "behind": r["date"] != on, "volume": r["volume"], "oi": r["oi"],
                    "days": (date.fromisoformat(c["expiry"]) - date.fromisoformat(on)).days})
    return out[:CURVE_MAX]


def percentile(xs: list[float], v: float) -> float | None:
    xs = [x for x in xs if x is not None]
    return 100 * sum(1 for x in xs if x <= v) / len(xs) if xs else None


def vx_view(q: dict | None = None, today: date | None = None) -> dict:
    from . import ivhist
    q = q or {}
    try:
        months = max(3, min(60, int(q.get("months") or 12)))
    except ValueError:
        raise ValueError("months deve ser um inteiro / months must be an integer") from None
    today = today or date.today()
    start = today - timedelta(days=round(months * 30.44))
    contracts, missing = [], []
    for e in cboe.vx_expiries(start, today + timedelta(days=300)):
        c = cboe.vx_contract(e, today)
        if c is None:
            missing.append(e.isoformat())
        elif c["rows"]:
            contracts.append(c)
    if not contracts:
        raise LookupError("Cboe: nenhum contrato VX encontrado / no VX contract found")
    live = [c for c in contracts if c["expiry"] > today.isoformat()] or contracts[-2:]
    on = max(r["date"] for c in live for r in c["rows"] if r["settle"] is not None)
    curve = curve_on(contracts, on)
    errors = []
    try:
        vs = ivhist.cboe_series("VIX")
        vix = {d: v * 100 for d, v in vs["points"]}
    except Exception as e:  # noqa: BLE001 — the curve stands without spot
        vix, vs = {}, None
        errors.append(f"VIX: {e}")
    spot_d = max((d for d in vix if d <= on), default=None)
    spot = vix.get(spot_d) if spot_d else None
    hist = build_history(contracts, vix, start.isoformat())
    m = {}
    if curve:
        c1 = curve[0]
        c2 = curve[1] if len(curve) > 1 else None
        m1, d1 = c1["settle"], c1["days"]
        x30 = vx30(m1, d1, c2["settle"] if c2 else None, c2["days"] if c2 else None)
        bd = _bdays(date.fromisoformat(on), date.fromisoformat(c1["expiry"]))
        m = {"m1": m1, "m2": c2["settle"] if c2 else None,
             "spread": c2["settle"] - m1 if c2 else None,
             "contango_pct": (c2["settle"] / m1 - 1) * 100 if c2 else None,
             "front_premium_pct": (m1 / spot - 1) * 100 if spot else None,
             "roll_per_day": (m1 - spot) / bd if spot and bd else None, "bdays_m1": bd,
             "vx30": x30, "roll30_pct": (x30 / spot - 1) * 100 if x30 and spot else None,
             "state": None if not c2 else "contango" if c2["settle"] > m1 else "backwardation" if c2["settle"] < m1 else "flat"}
    cs = [h["contango_pct"] for h in hist]
    stats = {"days": len(hist), "backwardation_pct": 100 * sum(1 for x in cs if x < 0) / len(cs) if cs else None,
             "contango_pctile": percentile(cs, m["contango_pct"]) if m.get("contango_pct") is not None else None,
             "spread_min": min((h["spread"] for h in hist), default=None),
             "spread_max": max((h["spread"] for h in hist), default=None)}
    return {
        "as_of": on, "as_of_age_days": (today - date.fromisoformat(on)).days, "curve": curve, "vix": spot, "vix_date": spot_d, "metrics": m, "history": hist, "stats": stats,
        "months": months, "missing": missing, "errors": errors,
        "notes": ["Liquidação diária oficial da CFE (Cboe Futures Exchange); VIX à vista = fechamento do índice.|"
                  "Official CFE daily settlement prices; VIX spot = index close.",
                  "A Cboe atualiza os CSVs de liquidação com atraso (em 2026-11-10 o último era de 2026-11-06): veja 'em'.|"
                  "Cboe updates the settlement CSVs with a lag (on 2026-11-10 the latest was 2026-11-06): see 'as of'.",
                  "Roll de 30 dias = VX30/VIX − 1: perda mensal de um VX comprado de prazo constante se VIX e curva não se moverem (suposição, não previsão).|"
                  "30-day roll = VX30/VIX − 1: monthly loss of a constant-maturity long VX position if VIX and the curve "
                  "do not move (an assumption, not a forecast).",
                  "Vencimentos calculados pela regra da CFE (quarta-feira 30 dias antes da 3ª sexta do mês seguinte).|"
                  "Expiries computed with the CFE rule (Wednesday 30 days before the third Friday of the next month)."],
        "source": f"{cboe.SOURCE} (CFE VX)", "url": cboe.PAGE_VX,
        "ingested_at": max((c["ingested_at"] or "" for c in live), default=None) or None,
        "stale": any(c["stale"] for c in live),
    }


def h_chain(q, sym):
    """OPTUS: one expiry of a US option chain (Cboe delayed ≥ 15 min, else Yahoo, else Nasdaq): smile, term, P/C, expected move, skew.

    q: expiry= YYYY-MM-DD or YYYY-MM (default: next monthly ≥ 7 days); root= option root (SPX, SPXW…)"""
    return chain_view(sym, q)


def h_vx(q):
    """VXC: VIX futures curve (CFE settlements), contango, roll, front–second spread history.

    q: months= 3–60 of history (default 12)"""
    return vx_view(q)


ROUTES_GET = [
    (r"^/api/optus/([A-Za-z0-9._^\-]+)$", h_chain),
    (r"^/api/vxc$", h_vx),
]
