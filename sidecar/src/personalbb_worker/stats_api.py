"""HTTP handlers for BETA, CORR (matrix and two-security pair view) and corporate events (splits/bonuses).

Prices come through app.h_prices (imported lazily: app imports this module),
so every market and source works the same way as CHART. Benchmarks: Ibovespa
(brapi ^BVSP) for Brazil, SPY for the US, BTC for crypto.
"""

import json
import math
import time
import urllib.parse
from datetime import date, timedelta

from . import config, markets, store
from .net import SourceError, get_json, now_iso
from .stats import FREQS, PERIODS, aligned_returns, corr_matrix, regress, resample_last, since_for

INDEX_NAMES = {"^BVSP": "Ibovespa", "^IFIX": "IFIX"}


def default_bench(ticker: str) -> str:
    r = markets.route(ticker)
    return "^BVSP" if r is None or r.market in markets.MACRO else "SPY.US" if r.market == "US" else "BTC-USD.CRYPTO"


def closes(ticker: str) -> tuple[dict[str, float], str]:
    """{date: adjusted close} and a source label for any security id or a brapi index (^BVSP)."""
    t = ticker.upper()
    if t.startswith("^"):
        if not config.BRAPI_TOKEN:
            raise SourceError("brapi", "índices (^BVSP) exigem token brapi / indices (^BVSP) require a brapi token")
        stamp = store.kv_get(f"index:{t}")
        if not stamp or time.time() - float(stamp) > 6 * 3600:
            params = urllib.parse.urlencode({"range": "max", "interval": "1d", "token": config.BRAPI_TOKEN})
            res = (get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(t)}?{params}", "brapi").get("results") or [{}])[0]
            ing = now_iso()
            conn = store.db()
            conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                (t, time.strftime("%Y-%m-%d", time.gmtime(b["date"])), b.get("open"), b.get("high"), b.get("low"), b.get("close"),
                 b.get("volume"), None, None, "brapi", ing) for b in res.get("historicalDataPrice") or [] if b.get("close") is not None])
            conn.commit()
            store.kv_set(f"index:{t}", str(time.time()))
        rows = store.rows("SELECT date, close FROM price_bar WHERE ticker=? ORDER BY date", (t,))
        return {r["date"]: r["close"] for r in rows}, "brapi"
    from .app import h_prices  # lazy: app imports this module
    d = h_prices({}, t)
    return {b["date"]: (b.get("adj_close") or b["close"]) for b in d["bars"] if b.get("close")}, " + ".join(d["sources"])


def label(ticker: str) -> str:
    return INDEX_NAMES.get(ticker.upper(), ticker.upper())


def h_beta(q, ticker):
    bench = (q.get("bench") or default_bench(ticker)).upper()
    period = (q.get("period") or "2Y").upper()
    freq = (q.get("freq") or "W").upper()
    if period not in PERIODS or freq not in FREQS:
        raise ValueError(f"period ∈ {list(PERIODS)}, freq ∈ {list(FREQS)}")
    sec, src_a = closes(ticker)
    ben, src_b = closes(bench)
    xy = aligned_returns(sec, ben, freq, since_for(period))
    stats = regress(xy, FREQS[freq])
    return {"ticker": ticker.upper(), "bench": bench, "bench_label": label(bench), "period": period, "freq": freq, **stats,
            "points": [{"date": d, "x": x, "y": y} for d, x, y in xy], "sources": [src_a, src_b]}


def h_corr(q):
    tickers = [t.strip().upper() for t in (q.get("tickers") or "").replace(" ", ",").split(",") if t.strip()][:20]
    if len(tickers) < 2:
        raise ValueError("informe pelo menos 2 tickers / provide at least 2 tickers")
    period = (q.get("period") or "1Y").upper()
    freq = (q.get("freq") or "D").upper()
    series, errors = {}, {}
    for t in tickers:
        try:
            series[t] = closes(t)[0]
        except Exception as e:
            errors[t] = str(e)
    res = corr_matrix(series, freq, since_for(period))
    return {**res, "labels": [label(n) for n in res["names"]], "period": period, "freq": freq, "errors": errors}


# ------------------------------------------------------------------ CORR pair: two securities side by side
# Log returns ln(Pt/Pt-1) on adjusted closes, on dates both series have a price (inner join) before resampling.
PAIR_PERIODS = {**PERIODS, "10Y": 3652}
PAIR_WINDOWS = {"D": 63, "W": 26, "M": 12}  # rolling window in periods: ~3 months daily, ~6 months weekly, 1 year monthly
RATE_IDS = {"CDI.IDX", "SELIC.IDX"}  # accrue a ~constant daily rate: their returns barely move, so ρ/β with them is noise
Z95 = 1.959963984540054
FREQ_PT = {"D": "diários", "W": "semanais", "M": "mensais"}


def _flat(xs: list[float], sxx: float) -> bool:
    """Constant series, float noise included (Σ(x−x̄)² negligible against Σx²)."""
    return sxx <= 1e-20 * sum(x * x for x in xs)


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson ρ; None when either side is constant or there are fewer than 3 points (never NaN)."""
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if _flat(xs, sxx) or _flat(ys, syy):
        return None
    r = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)
    return max(-1.0, min(1.0, r))


def fisher_ci(r: float | None, n: int) -> list[float] | None:
    """95% interval of ρ via Fisher z: tanh(atanh ρ ± 1.96/√(n−3))."""
    if r is None or n < 4:
        return None
    if abs(r) >= 1:
        return [r, r]
    z, se = math.atanh(r), 1 / math.sqrt(n - 3)
    return [math.tanh(z - Z95 * se), math.tanh(z + Z95 * se)]


def ols(xs: list[float], ys: list[float], per_year: int) -> dict | None:
    """y = α + βx by least squares (y = returns of a, x = returns of b); None when x is constant."""
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if _flat(xs, sxx):
        return None
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = sxy / sxx
    alpha = my - beta * mx
    sse = syy - beta * sxy
    exact = sse <= 1e-12 * syy  # perfect fit (float noise): t undefined, never inf (not valid JSON)
    se = 0.0 if exact else math.sqrt(sse / (n - 2) / sxx)
    return {"beta": beta, "alpha": alpha, "alpha_ann": math.exp(alpha * per_year) - 1,  # log returns: e^(α·períodos/ano) − 1
            "r2": sxy * sxy / (sxx * syy) if syy else None, "se_beta": se, "t_beta": None if exact else beta / se}


def rolling_corr(dates: list[str], xs: list[float], ys: list[float], window: int) -> list[dict]:
    """ρ over the trailing `window` returns, dated on the window's last return: len = n − window + 1."""
    return [{"date": dates[i], "corr": pearson(xs[i - window + 1:i + 1], ys[i - window + 1:i + 1])}
            for i in range(window - 1, len(xs))]


def _sd(xs: list[float]) -> float:
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / max(1, len(xs) - 1))


def rate_like(rets: list[float]) -> bool:
    """Only accrues a positive, nearly fixed rate (CDI, Selic, a DI fund): sd of returns < ¼ of their mean."""
    if len(rets) < 8:
        return False
    m = sum(rets) / len(rets)
    return m > 0 and _sd(rets) < 0.25 * m


def sparse(closes: dict[str, float]) -> bool:
    """Monthly (or rarer) series such as IPCA: median gap between observations above 20 days."""
    ds = sorted(closes)
    if len(ds) < 3:
        return False
    gaps = sorted((date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(ds, ds[1:]))
    return gaps[len(gaps) // 2] > 20


def _buckets(closes: dict[str, float], since: str, freq: str) -> dict[str, tuple[str, float]]:
    """{week/month key: (last date, last value)} of one series on its own calendar."""
    out: dict[str, tuple[str, float]] = {}
    for d in sorted(x for x in closes if x >= since and closes[x] is not None):
        dt = date.fromisoformat(d)
        key = d if freq == "D" else f"{dt.isocalendar()[0]}-W{dt.isocalendar()[1]:02d}" if freq == "W" else d[:7]
        out[key] = (d, closes[d])
    return out


def corr_pair(a: dict[str, float], b: dict[str, float], freq: str, since: str, window: int,
              rate: tuple[bool, bool] = (False, False), names: tuple[str, str] = ("A", "B"), bucket: bool = False) -> dict:
    """Pure core of CORR A B: inner join on dates ≥ since, resample (last close), log returns, ρ + Fisher CI,
    β of a on b, rolling ρ, scatter (x = ret b, y = ret a), level ρ (flagged) and both curves rebased to 100.
    bucket=True (a monthly series such as IPCA, dated on calendar month ends): resample each series on its own
    calendar and join on the week/month, so months ending on a weekend are not lost; dated on the later date."""
    if bucket:
        ka, kb = _buckets(a, since, freq), _buckets(b, since, freq)
        joined = sorted(set(ka) & set(kb))
        good = [k for k in joined if ka[k][1] > 0 and kb[k][1] > 0]
        la = {max(ka[k][0], kb[k][0]): ka[k][1] for k in good}
        lb = {max(ka[k][0], kb[k][0]): kb[k][1] for k in good}
    else:
        joined = sorted(d for d in set(a) & set(b) if d >= since and a[d] is not None and b[d] is not None)
        good = [d for d in joined if a[d] > 0 and b[d] > 0]  # log returns need positive levels (WTI hit −37 in Apr/2020)
        la = resample_last({d: a[d] for d in good}, freq)
        lb = resample_last({d: b[d] for d in good}, freq)
    dates = sorted(set(la) & set(lb))
    if len(dates) < 9:
        raise ValueError(f"poucos pontos em comum ({max(0, len(dates) - 1)} retornos) — aumente o período ou use frequência diária / too few common points ({max(0, len(dates) - 1)} returns) — extend the period or use daily frequency")
    ra = [math.log(la[y] / la[x]) for x, y in zip(dates, dates[1:])]
    rb = [math.log(lb[y] / lb[x]) for x, y in zip(dates, dates[1:])]
    rdates = dates[1:]
    n, per_year = len(ra), FREQS[freq]
    rate = (rate[0] or rate_like(ra), rate[1] or rate_like(rb))
    notes = []
    if len(good) < len(joined):
        notes.append(f"{len(joined) - len(good)} data(s) com preço ≤ 0 ignorada(s) (retorno log exige preço positivo)")
    meaningful = not any(rate)
    if not meaningful:
        who = " e ".join(nm for nm, f in zip(names, rate) if f)
        notes.append(f"{who} acumula uma taxa quase constante: os retornos {FREQ_PT[freq]} quase não variam, então ρ e β "
                     "contra ele não têm significado — compare as curvas e o retorno relativo")
    r = pearson(ra, rb) if meaningful else None
    reg = ols(rb, ra, per_year) if meaningful else None
    if meaningful and r is None:
        notes.append("uma das séries não varia no período: correlação indefinida")
    w = max(3, int(window))
    roll = rolling_corr(rdates, ra, rb, w) if meaningful and w < n else []
    if meaningful and w >= n:
        notes.append(f"janela {w} ≥ {n} retornos: sem correlação móvel — reduza a janela ou aumente o período")
    lv_a, lv_b = [la[d] for d in dates], [lb[d] for d in dates]
    a0, b0 = lv_a[0], lv_b[0]
    ta, tb = lv_a[-1] / a0 - 1, lv_b[-1] / b0 - 1
    g = (lambda k: reg[k]) if reg else (lambda k: None)
    return {
        "start": dates[0], "end": dates[-1], "n": n, "freq": freq, "per_year": per_year, "returns": "log",
        "corr": r, "ci95": fisher_ci(r, n), "rate_like": list(rate),
        "beta": g("beta"), "alpha": g("alpha"), "alpha_ann": g("alpha_ann"), "r2": g("r2"), "se_beta": g("se_beta"), "t_beta": g("t_beta"),
        "vol_a": _sd(ra) * math.sqrt(per_year), "vol_b": _sd(rb) * math.sqrt(per_year),
        "level_corr": pearson(lv_a, lv_b), "level_n": len(dates),
        "level_warning": "ρ de níveis: séries com tendência correlacionam por construção (regressão espúria) — use ρ dos retornos / levels ρ: trending series correlate by construction (spurious regression) — use returns ρ",
        "ret_a": ta, "ret_b": tb, "rel": (1 + ta) / (1 + tb) - 1,
        "window": w, "rolling": roll,
        "scatter": [{"date": d, "x": x, "y": y} for d, x, y in zip(rdates, rb, ra)] if meaningful else [],
        "curves": [{"date": d, "a": x / a0 * 100, "b": y / b0 * 100, "rel": (x / a0) / (y / b0) * 100}
                   for d, x, y in zip(dates, lv_a, lv_b)],
        "notes": notes,
    }


def _ident(ticker: str) -> dict:
    """Canonical id, name and unit for the pair header (macro aliases resolve: BRENT -> BRENT.CMD)."""
    from . import macroseries
    t = ticker.upper()
    r = markets.route(t)
    if markets.is_macro(r) and (spec := macroseries.SPECS.get(r.id)):
        return {"id": r.id, "name": spec["name"], "unit": spec["unit"], "currency": spec["currency"], "market": r.market}
    return {"id": r.id if r else t, "name": INDEX_NAMES.get(t), "unit": None,
            "market": r.market if r else "INDEX" if t.startswith("^") else "BR"}


def _closes(ticker: str) -> tuple[dict[str, float], str]:
    """closes() with the ticker named in the error (the pair view shows one message for two fetches)."""
    try:
        return closes(ticker)
    except SourceError as e:
        raise SourceError(ticker, str(e), e.status) from e
    except (LookupError, ValueError) as e:
        raise ValueError(f"{ticker}: {e}") from e


def h_corr_pair(q):
    """GET /api/corr/pair?a=PETR4&b=BRENT.CMD&period=2Y&freq=D&window=63"""
    a, b = (q.get("a") or "").strip().upper(), (q.get("b") or "").strip().upper()
    if not a or not b:
        raise ValueError("informe a e b (ex.: a=PETR4&b=BRENT.CMD) / provide a and b (e.g. a=PETR4&b=BRENT.CMD)")
    period = (q.get("period") or "2Y").upper()
    freq = (q.get("freq") or "D").upper()
    if period not in PAIR_PERIODS or freq not in FREQS:
        raise ValueError(f"period ∈ {list(PAIR_PERIODS)}, freq ∈ {list(FREQS)}")
    window = int(q["window"]) if (q.get("window") or "").isdigit() else None
    if window is not None and window < 3:
        raise ValueError("window ≥ 3")
    ia, ib = _ident(a), _ident(b)
    ca, src_a = _closes(a)
    cb, src_b = _closes(b)
    notes = []
    monthly = [i["id"] for i, c in ((ia, ca), (ib, cb)) if sparse(c)]
    forced = freq != "M" and bool(monthly)
    if forced:
        notes.append(f"{' e '.join(monthly)} é mensal: frequência forçada para mensal")
        freq, window = "M", None
    since = (date.today() - timedelta(days=PAIR_PERIODS[period])).isoformat()
    res = corr_pair(ca, cb, freq, since, window or PAIR_WINDOWS[freq],
                    (ia["id"] in RATE_IDS, ib["id"] in RATE_IDS), (ia["id"], ib["id"]), bucket=bool(monthly))
    res["notes"] = notes + res["notes"]
    return {"a": {**ia, "source": src_a}, "b": {**ib, "source": src_b}, "period": period, "freq_forced": forced,
            **res, "sources": [src_a, src_b]}


def h_events(q, ticker):
    """Splits, reverse splits and bonus shares (brapi stockDividends for Brazil, Tiingo splitFactor for the US)."""
    r = markets.route(ticker)
    if r is not None:
        if r.market != "US":
            return {"items": [], "source": "—"}
        from .sources import tiingo
        markets.prices(r)  # refresh Tiingo history (and its splitFactor column)
        items = [{"date": d, "label": "DESDOBRAMENTO" if e["split_factor"] > 1 else "GRUPAMENTO", "factor": e["split_factor"],
                  "text": f"{e['split_factor']:g} para 1"} for d, e in sorted(tiingo.extras(r.id).items(), reverse=True)
                 if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9]
        return {"items": items, "source": "Tiingo"}
    key = f"events:{ticker.upper()}"
    cached = store.kv_get(key)
    if cached and time.time() - json.loads(cached)["epoch"] < 12 * 3600:
        return json.loads(cached)["data"]
    params = {"range": "1d", "interval": "1d", "dividends": "true"}
    if config.BRAPI_TOKEN:
        params["token"] = config.BRAPI_TOKEN
    res = (get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(ticker.upper())}?{urllib.parse.urlencode(params)}", "brapi")
           .get("results") or [{}])[0]
    from .sources import brapi  # net-zero events (a reverse split and the split back in one act) get factor 1
    items = [brapi.share_event_item(s) for s in ((res.get("dividendsData") or {}).get("stockDividends") or [])]
    data = {"items": sorted(items, key=lambda x: x["date"], reverse=True), "source": "brapi"}
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
    return data


ROUTES_GET = [
    (r"^/api/beta/([A-Za-z0-9.\-^]+)$", h_beta),
    (r"^/api/corr$", h_corr),
    (r"^/api/corr/pair$", h_corr_pair),
    (r"^/api/events/([A-Za-z0-9.\-]+)$", h_events),
]
