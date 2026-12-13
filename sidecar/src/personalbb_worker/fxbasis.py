"""FX forwards against interest rates: cross-currency basis (XCCY), covered-parity arbitrage (FXFA) and
exchange-for-physical pricing on CME FX futures (EFP).

Routes (public data):
  GET /api/fxbasis/xccy?date=                    every currency: traded basis (DTCC) and basis implied by forwards
  GET /api/fxbasis/xccy/{ccy}?sessions=20        history: traded basis per DTCC session, implied basis per day computed
  GET /api/fxbasis/fxfa/{pair}?date=&source=&family=   forwards, parity forwards, implied rates and basis by tenor
  GET /api/fxbasis/efp?date=                     every CME FX future: EFP points, parity EFP, rich / cheap, volume, OI

Market forwards, in order of preference: B3's reference dollar curve (USDBRL), CME futures, NDF trades reported to DTCC.
CME points are the median of (future - spot) over matched 15-minute bars of the last 24 hours of trading (Yahoo,
futures delayed ~10 minutes); for past dates, daily closes (fxrates.cme), which are struck at different times and are
noisier. Interest rates are fxrates.curve: OIS from DTCC swap trades, else government curves, else BIS / OECD monthly
rates; "family" says which.

Basis convention (same as fxrates): the rate the forward implies for the non-dollar currency, given the dollar rate of
the same family, minus that currency's own rate, in bp a year. Positive: the forward pays more in that currency than
its own curve. Simple up to a year, annual compounding beyond (ACT/365). Traded basis is DTCC's cross-currency swaps
against SOFR, a different (swap) market from the forward-implied figure; they need not agree.

Contracts with fewer than 5 matched bars are listed but not interpolated. Limits: no deliverable OTC forward quotes are free; CME contracts beyond the second quarter trade thinly (the bar count
is shown); the EFP market price itself (a negotiated exchange of the future for spot) is not published, so the EFP shown
is futures minus spot."""

import json
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

from . import config, fxrates, store
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import sdr_fx, yahoo, yahoofut

TENORS = [("1W", 7), ("2W", 14), ("1M", 30), ("2M", 61), ("3M", 91), ("6M", 183), ("9M", 274), ("1Y", 365), ("18M", 548), ("2Y", 730)]
XCCY_TENORS = [("3M", 91), ("6M", 183), ("1Y", 365), ("2Y", 730), ("5Y", 1826)]
XCCY_CCYS = ["EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "NOK", "SEK", "DKK", "MXN", "BRL", "ZAR", "KRW", "INR", "TWD",
             "CNY", "CLP", "COP", "IDR", "PHP", "MYR"]
SOURCES = ("AUTO", "B3", "CME", "SDR")
FAMILIES = ("AUTO", "OIS", "GOV", "MM")
FIVE_DAYS = 5 * 86400
MATCH_BACK = 86400  # matched bars within a day of the last one
MIN_BARS = 5  # a contract with fewer matched bars is listed but not used in interpolated forwards
# fixtures mode only, for the pairs without a fixture spot history (market orientation: GBP, AUD, NZD per unit, the rest per dollar)
FIXTURE_SPOT = {"GBP": 1.27, "AUD": 0.66, "NZD": 0.60, "JPY": 150.0, "CAD": 1.38, "CHF": 0.88, "MXN": 18.0, "ZAR": 18.0}


# ------------------------------------------------------------------ arithmetic

def implied_basis(forward: float, spot: float, years: float, r_usd: float, r_ccy: float, ccy_is_quote: bool) -> tuple[float, float]:
    """(implied % a year of the non-dollar currency, basis in bp over its own rate r_ccy)."""
    g_usd = fxrates.growth(r_usd, years)
    g = (forward / spot) * g_usd if ccy_is_quote else (spot / forward) * g_usd
    rate = 100 * ((g - 1) / years if years <= 1 else g ** (1 / years) - 1)
    return rate, 100 * (rate - r_ccy)


def interp_points(pts: list[tuple[int, float]], days: float) -> float | None:
    """Linear in days from (0, 0); None beyond the last expiry plus 40 days."""
    if not pts or days < 0 or days > pts[-1][0] + 40:
        return None
    prev = (0, 0.0)
    for n, p in pts:
        if days <= n:
            return prev[1] + (p - prev[1]) * (days - prev[0]) / (n - prev[0]) if n > prev[0] else p
        prev = (n, p)
    return prev[1]


def rows_by_days(rows: list[dict], day: date) -> list[tuple[int, float]]:
    out = {}
    for r in rows or []:
        n = r.get("days") if isinstance(r.get("days"), int) else (date.fromisoformat(r["date"]) - day).days
        thin = r.get("n_bars") is not None and r["n_bars"] < MIN_BARS
        if n >= 2 and r.get("points") is not None and not thin:
            out[n] = r["points"]
    return sorted(out.items())


def pick_source(available: dict, source: str, b: str, q: str) -> str | None:
    if source != "AUTO":
        return source if source in available else None
    order = (["B3"] if (b, q) == ("USD", "BRL") else []) + ["CME", "SDR", "B3"]
    return next((s for s in order if s in available), None)


# ------------------------------------------------------------------ CME matched to spot

def _bars(symbol: str) -> dict[int, float]:
    return {x["time"]: x["close"] for x in yahoo.intraday(symbol, "15m", FIVE_DAYS) if x.get("close")}


def spot_bars(b: str, q: str) -> dict[int, float]:
    mb, mq = fxrates.market_pair(b, q)
    rows = cached(f"fxi:15m:{mb}{mq}", 600, lambda: sorted(_bars(f"{mb}{mq}=X").items()))[0]
    return {int(t): (v if (mb, mq) == (b, q) else 1 / v) for t, v in rows}


def matched_points(future: dict[int, float], spot: dict[int, float], inverted: bool) -> dict | None:
    """Median of (outright in the pair's terms - spot) over the bars both have in the last MATCH_BACK seconds."""
    both = sorted(t for t in future if t in spot and future[t])
    if not both:
        return None
    last = both[-1]
    recent = [t for t in both if t > last - MATCH_BACK]
    outright = [1 / future[t] if inverted else future[t] for t in recent]
    pts = [o - spot[t] for o, t in zip(outright, recent)]
    med = statistics.median(pts)
    return {"points": med, "mid": spot[last] + med, "spot": spot[last], "n_bars": len(recent), "epoch": last,
            "asof": datetime.fromtimestamp(last, timezone.utc).date().isoformat()}


def cme_pair(b: str, q: str) -> str | None:
    other = q if b == "USD" else b if q == "USD" else None
    return other if other in fxrates.CME_ROOT else None


def _fixture_cme(b: str, q: str, d: date, other: str, n: int) -> list[dict]:
    """Synthetic contracts for fixtures mode: covered parity of the fixture curves plus a small gap."""
    spot = spot_for(b, q, d)["value"]
    cu, cc = fxrates.curve("USD", d), fxrates.curve(other, d)
    fam = fxrates.pick_family(cu, cc)
    if not fam:
        return []
    cb, cq = (cu, cc) if b == "USD" else (cc, cu)
    out = []
    for sym, dl in fxrates.cme_contracts(fxrates.CME_ROOT[other][0], d, n):
        days = (dl - d).days
        fwd = fxrates.cip(spot, cb, cq, days / 365, fam)
        if fwd is None:
            continue
        points = fwd - spot + spot * 0.0005 * days / 365
        out.append({"label": sym.split(".")[0], "symbol": sym, "date": dl.isoformat(), "days": days, "points": points,
                    "mid": spot + points, "spot": spot, "n_bars": 96, "asof": d.isoformat()})
    return out


def cme_points(b: str, q: str, d: date, n: int = 4) -> list[dict]:
    """[{label, date, days, points, mid, spot, n_bars, asof, contract_price}] of the listed contracts, newest session."""
    other = cme_pair(b, q)
    if not other:
        return []
    if config.MODE == "fixtures":
        return _fixture_cme(b, q, d, other, n)
    if (date.today() - d).days > 3:
        rows = fxrates.cme(b, q, d)
        h = fxrates.history(b, q, 3) if rows else None
        out = []
        for r in rows:
            bar = fxrates.close_at(h["bars"], r["asof"])
            if bar:
                out.append({"label": r["label"], "date": r["date"], "days": (date.fromisoformat(r["date"]) - d).days,
                            "points": r["mid"] - bar[1], "mid": r["mid"], "spot": bar[1], "n_bars": None, "asof": r["asof"],
                            "volume": r.get("volume")})
        return out
    root = fxrates.CME_ROOT[other][0]
    # a CME FX future is dollars per unit of the other currency: invert it when the pair is USDxxx
    inverted = q == other
    want = fxrates.cme_contracts(root, d, n)
    spot = spot_bars(b, q)

    def one(x):
        sym, dl = x
        try:
            rows = cached(f"fxi:fut:{sym}", 600, lambda: sorted(_bars(sym).items()))[0]
        except (SourceError, LookupError, ValueError):
            return None
        got = matched_points({int(t): v for t, v in rows}, spot, inverted)
        return None if got is None else {"label": sym.split(".")[0], "symbol": sym, "date": dl.isoformat(), "days": (dl - d).days, **got}

    with ThreadPoolExecutor(max_workers=3) as pool:
        out = [r for r in pool.map(one, want) if r]
    newest = max((r["asof"] for r in out), default=None)
    return [r for r in out if r["asof"] == newest]


# ------------------------------------------------------------------ market forward

def market_forwards(b: str, q: str, d: date, errors: list[str] | None = None) -> dict[str, dict]:
    """{source: {"rows": [...], "name", "date", "url"}} for a pair in market orientation."""
    out: dict[str, dict] = {}
    try:
        cm = cme_points(b, q, d)
        if cm:
            out["CME"] = {"rows": cm, "date": cm[0]["asof"], "name": "CME (Yahoo Finance)", "url": "https://www.cmegroup.com/markets/fx.html"}
    except (SourceError, LookupError, ValueError) as e:
        if errors is not None:
            errors.append(f"CME: {e}")
    try:
        nd = fxrates.sdr_ndf(b, q, d)
        if nd:
            out["SDR"] = {"rows": nd["rows"], "date": nd["date"], "name": sdr_fx.SOURCE, "url": nd["url"]}
    except (SourceError, LookupError, ValueError) as e:
        if errors is not None:
            errors.append(f"DTCC: {e}")
    if (b, q) == ("USD", "BRL"):
        try:
            x = fxrates.b3_forwards(d)
            if x:
                out["B3"] = {"rows": x["rows"], "date": x["date"], "name": x["source"], "url": x["url"]}
        except (SourceError, LookupError, ValueError) as e:
            if errors is not None:
                errors.append(f"B3: {e}")
    return out


def spot_for(b: str, q: str, d: date) -> dict:
    """{"value", "date", "source"} of the pair near the date."""
    if config.MODE != "fixtures" and (date.today() - d).days <= 3:
        try:
            got = spot_bars(b, q)
            if got:
                t = max(got)
                return {"value": got[t], "date": datetime.fromtimestamp(t, timezone.utc).date().isoformat(),
                        "time": datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M UTC"), "source": "Yahoo Finance"}
        except (SourceError, LookupError, ValueError):
            pass
    try:
        h = fxrates.history(b, q, max(3, (date.today() - d).days // 365 + 2))
    except (SourceError, LookupError):
        other = q if b == "USD" else b
        if config.MODE != "fixtures" or other not in FIXTURE_SPOT:
            raise
        return {"value": FIXTURE_SPOT[other], "date": d.isoformat(), "time": None, "source": "fixtures (sintético / synthetic)"}
    bar = fxrates.close_at(h["bars"], d.isoformat())
    if not bar:
        raise LookupError(f"sem spot de {b}{q} em {d} / no spot of {b}{q} on {d}")
    return {"value": bar[1], "date": bar[0], "time": None, "source": h["source"]}


def rates_for(ccy: str, d: date, family: str, cu: dict, cc: dict) -> str | None:
    if family != "AUTO":
        return family if family in cu["families"] and family in cc["families"] else None
    return fxrates.pick_family(cu, cc)


# ------------------------------------------------------------------ FXFA

def fxfa(q: dict, pair: str) -> dict:
    b0, q0 = fxrates.check_pair(pair)
    b, c = fxrates.market_pair(b0, q0)
    if "USD" not in (b, c):
        raise ValueError("FXFA: um par contra o dólar / a dollar pair")
    ccy = c if b == "USD" else b
    source = (q.get("source") or "AUTO").upper()
    family = (q.get("family") or "AUTO").upper()
    if source not in SOURCES:
        raise ValueError(f"source: {' '.join(SOURCES)}")
    if family not in FAMILIES:
        raise ValueError(f"family: {' '.join(FAMILIES)}")
    d = fxrates.as_day(q.get("date"))
    errors: list[str] = []
    spot = spot_for(b, c, d)
    s = spot["value"]
    fwd = market_forwards(b, c, d, errors)
    used = pick_source(fwd, source, b, c)
    with ThreadPoolExecutor(max_workers=2) as pool:
        fu, fc = pool.submit(fxrates.curve, "USD", d), pool.submit(fxrates.curve, ccy, d)
        cu, cc = fu.result(), fc.result()
    fam = rates_for(ccy, d, family, cu, cc)
    pts = rows_by_days(fwd[used]["rows"], d) if used else []
    cb, cq = (cu, cc) if b == "USD" else (cc, cu)
    rows = []
    for tenor, days in TENORS:
        y = days / 365
        r_usd = fxrates.lin(cu["families"][fam]["pts"], y) if fam else None
        r_ccy = fxrates.lin(cc["families"][fam]["pts"], y) if fam else None
        row: dict = {"tenor": tenor, "days": days, "r_usd": r_usd, "r_ccy": r_ccy, "market": None, "parity": None, "parity_traded": None,
                     "implied": None, "basis_bp": None, "traded_basis_bp": fxrates.lin(cc["basis"], y) if cc["basis"] else None}
        p = interp_points(pts, days)
        if p is not None:
            row["market"] = {"points": p, "outright": s + p}
        if fam and r_usd is not None and r_ccy is not None:
            r_base, r_quote = (r_usd, r_ccy) if b == "USD" else (r_ccy, r_usd)
            par = s * fxrates.growth(r_quote, y) / fxrates.growth(r_base, y)
            row["parity"] = {"points": par - s, "outright": par}
            full = fxrates.cip(s, cb, cq, y, fam)
            if full is not None:
                row["parity_traded"] = {"points": full - s, "outright": full}
            if p is not None:
                row["implied"], row["basis_bp"] = implied_basis(s + p, s, y, r_usd, r_ccy, b == "USD")
        rows.append(row)
    if all(r["market"] is None and r["parity"] is None for r in rows):
        raise LookupError("; ".join(errors) or f"sem forwards nem curvas para {b}{c} / no forwards or curves for {b}{c}")
    curves = {x: {"family": fam, "source": y["families"][fam]["source"], "index": y["families"][fam].get("index"),
                  "asof": y["families"][fam]["asof"]} for x, y in (("USD", cu), (ccy, cc))} if fam else {}
    return {"pair": b + c, "ccy": ccy, "date": d.isoformat(), "spot": spot, "forward_source": used,
            "forward": {k: v for k, v in (fwd.get(used) or {}).items() if k != "rows"} or None,
            "expiries": (fwd.get(used) or {}).get("rows") or [], "available": sorted(fwd), "family": fam, "curves": curves,
            "rows": rows, "errors": errors, "fetched_at": now_iso(), "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ XCCY

def _nearest_bp(points: list[list], years: float) -> list | None:
    p = min(points, key=lambda x: abs(x[0] - years), default=None)
    return p if p and abs(p[0] - years) <= max(0.06, 0.1 * years) else None


def xccy_row(ccy: str, d: date) -> dict:
    errors: list[str] = []
    cu, cc = fxrates.curve("USD", d), fxrates.curve(ccy, d)
    traded = {}
    swaps_basis = [] if ccy == "BRL" else cc["basis"]  # BRL's curve basis is B3's forwards: that is "implied", not traded
    for tenor, days in XCCY_TENORS:
        p = _nearest_bp(swaps_basis, days / 365) if swaps_basis else None
        if p:
            traded[tenor] = {"bp": p[1], "n": p[2], "session": p[3]}
    b, c = fxrates.market_pair("USD", ccy)
    implied: dict = {}
    source = None
    fwd = market_forwards(b, c, d, errors)
    source = pick_source(fwd, "AUTO", b, c)
    fam = fxrates.pick_family(cu, cc)
    if source and fam:
        spot = spot_for(b, c, d)["value"]
        pts = rows_by_days(fwd[source]["rows"], d)
        for tenor, days in XCCY_TENORS:
            y = days / 365
            p = interp_points(pts, days)
            if p is None or days < 20:
                continue
            r_usd, r_ccy = fxrates.lin(cu["families"][fam]["pts"], y), fxrates.lin(cc["families"][fam]["pts"], y)
            if r_usd is None or r_ccy is None:
                continue
            rate, bp = implied_basis(spot + p, spot, y, r_usd, r_ccy, b == "USD")
            implied[tenor] = {"bp": bp, "rate": rate, "forward": spot + p}
    return {"ccy": ccy, "pair": b + c, "traded": traded, "implied": implied, "forward_source": source if implied else None,
            "family": fam if implied else None, "errors": errors}


def _history_key() -> str:
    return "fxfix:xccyhist"


def snapshot(day: str, rows: list[dict]) -> dict:
    """Keeps the implied basis of each computed day (kv), at most 500 days."""
    try:
        hist = json.loads(store.kv_get(_history_key()) or "{}")
    except ValueError:
        hist = {}
    got = {r["ccy"]: {t: round(v["bp"], 2) for t, v in r["implied"].items()} for r in rows if r["implied"]}
    if got and config.MODE != "fixtures":
        hist[day] = got
        hist = {k: hist[k] for k in sorted(hist)[-500:]}
        store.kv_set(_history_key(), json.dumps(hist))
    return hist


def xccy(q: dict) -> dict:
    d = fxrates.as_day(q.get("date"))
    errors: list[str] = []

    def one(ccy):
        try:
            return xccy_row(ccy, d)
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"{ccy}: {e}")
            return None

    def compute():
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = [r for r in pool.map(one, XCCY_CCYS) if r and (r["traded"] or r["implied"])]
        if not rows:
            raise SourceError(sdr_fx.SOURCE, "; ".join(errors) or "sem base / no basis")
        return {"rows": rows, "errors": errors}

    if config.MODE == "fixtures":
        got, ingested, stale = compute(), None, False
    else:
        got, ingested, stale = cached(f"fxfix:xccy:{d.isoformat()}", 3600 if d >= date.today() else 86400, compute)
        snapshot(d.isoformat(), got["rows"])
    return {"date": d.isoformat(), "tenors": [t for t, _ in XCCY_TENORS], **got, "ingested_at": ingested, "stale": stale,
            "note": "negociada: swaps de base reportados à DTCC; implícita: forwards x curvas / traded: DTCC basis swaps; implied: forwards vs curves",
            "fixture": config.MODE == "fixtures"}


def xccy_history(q: dict, ccy: str) -> dict:
    ccy = fxrates.check_ccy(ccy)
    try:
        n = int(q.get("sessions") or 20)
    except ValueError:
        raise ValueError("sessions: 2-40") from None
    n = max(2, min(40, n))
    errors: list[str] = []
    traded: list[dict] = []
    try:
        for s in sdr_fx.latest("RATES", date.today(), sessions=n, back=n * 2 + 6):
            row = {t: v["mid"] for t, v in (s["xccy"].get(ccy) or {}).items()}
            if row:
                traded.append({"date": s["date"], "bp": row, "n": {t: v["n"] for t, v in s["xccy"][ccy].items()}})
    except SourceError as e:
        errors.append(f"DTCC: {e}")
    try:
        hist = json.loads(store.kv_get(_history_key()) or "{}")
    except ValueError:
        hist = {}
    implied = [{"date": day, "bp": rows[ccy]} for day, rows in sorted(hist.items()) if ccy in rows]
    if not traded and not implied:
        raise LookupError("; ".join(errors) or f"sem história de base de {ccy} / no basis history for {ccy}")
    return {"ccy": ccy, "traded": sorted(traded, key=lambda x: x["date"]), "implied": implied, "errors": errors,
            "note": "a série implícita acumula a cada consulta do XCCY / the implied series builds up with each XCCY run",
            "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ EFP

def efp_row(b: str, c: str, d: date, futures_quotes: dict, errors: list[str]) -> dict | None:
    other = cme_pair(b, c)
    rows = cme_points(b, c, d)
    if not rows:
        return None
    ccy = other
    try:
        cu, cc = fxrates.curve("USD", d), fxrates.curve(ccy, d)
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"{ccy}: {e}")
        cu = cc = {"families": {}, "basis": []}
    fam = fxrates.pick_family(cu, cc)
    contracts = []
    for r in rows:
        y = r["days"] / 365
        fair = None
        if fam:
            ru, rc = fxrates.lin(cu["families"][fam]["pts"], y), fxrates.lin(cc["families"][fam]["pts"], y)
            if ru is not None and rc is not None:
                rb, rq = (ru, rc) if b == "USD" else (rc, ru)
                fair = r["spot"] * fxrates.growth(rq, y) / fxrates.growth(rb, y) - r["spot"]
        sym = r.get("symbol") or f"{r['label']}.CME"
        quote = futures_quotes.get(sym) or {}
        inverted = b == "USD"
        traded = None
        if fam and r["days"] > 20:
            ru, rc = fxrates.lin(cu["families"][fam]["pts"], y), fxrates.lin(cc["families"][fam]["pts"], y)
            if ru is not None and rc is not None:
                traded = implied_basis(r["spot"] + r["points"], r["spot"], y, ru, rc, b == "USD")[1]
        contracts.append({"contract": r["label"], "symbol": sym, "expiry": r["date"], "days": r["days"], "spot": r["spot"],
                          "outright": r["mid"], "future": quote.get("last"), "bid": quote.get("bid"), "ask": quote.get("ask"),
                          "change": quote["last"] / quote["prev"] - 1 if quote.get("last") and quote.get("prev") else None,
                          "volume": quote.get("volume"), "oi": quote.get("oi"), "inverted": inverted,
                          "efp": r["points"], "efp_fair": fair, "rich": r["points"] - fair if fair is not None else None,
                          "basis_bp": traded, "n_bars": r.get("n_bars"), "asof": r["asof"], "epoch": r.get("epoch")})
    return {"ccy": ccy, "pair": b + c, "root": fxrates.CME_ROOT[ccy][0], "family": fam, "contracts": contracts}


def efp(q: dict) -> dict:
    d = fxrates.as_day(q.get("date"))
    errors: list[str] = []
    pairs = [fxrates.market_pair("USD", c) for c in fxrates.CME_ROOT]
    quotes: dict = {}
    if config.MODE != "fixtures" and (date.today() - d).days <= 3:
        syms = [s for c, (root, _) in fxrates.CME_ROOT.items() for s, _ in fxrates.cme_contracts(root, d, 4)]
        try:
            quotes = yahoofut.quotes(syms)
        except (SourceError, ValueError) as e:
            errors.append(f"Yahoo quotes: {e}")

    def one(p):
        try:
            return efp_row(p[0], p[1], d, quotes, errors)
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"{p[0]}{p[1]}: {e}")
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = [r for r in pool.map(one, pairs) if r]
    if not rows:
        raise LookupError("; ".join(errors) or "sem futuros / no futures")
    return {"date": d.isoformat(), "groups": rows, "errors": errors, "source": "CME (Yahoo Finance)",
            "note": "EFP = futuro - spot em barras de 15 min casadas; o preço negociado de EFP não é publicado / EFP = future minus spot on matched 15-minute bars; the negotiated EFP price is not published",
            "fetched_at": now_iso(), "fixture": config.MODE == "fixtures"}


ROUTES_GET = [
    (r"^/api/fxbasis/xccy$", xccy),
    (r"^/api/fxbasis/xccy/([A-Za-z]{3})$", xccy_history),
    (r"^/api/fxbasis/fxfa/([A-Za-z]{6})$", fxfa),
    (r"^/api/fxbasis/efp$", efp),
]
ROUTES_POST: list = []
