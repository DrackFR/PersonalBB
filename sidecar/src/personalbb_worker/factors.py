"""Factor research (FACT) on B3 stocks: monthly long–short factor returns and the exposures of the current LEDGER
portfolio.

Universe (mode):
  - TODAY: today's most traded B3 stocks (quantdata.universe: the MOST liquidity floor, one share class per company),
    top N by traded value (default 100) — survivorship and look-ahead by construction;
  - PIT (point in time): at each month-end the companies listed on that date per CVM (pitshares.universe_asof:
    cadastro registration/cancellation + FCA listing dates — delisted ones included), ranked by mean daily traded
    value over the 92 days to that date (no later data), top N, one ticker per company. Prices: brapi histories of
    every stock in today's brapi list (quantdata.pit_pool, no liquidity floor) plus imported COTAHIST bars for any
    other ticker (raw closes, price only, splits neutralised). The coverage table says, per date, how many members
    exist, how many have prices, and which COTAHIST years to import for the rest.
Monthly total returns from month-end levels of each stock's total-return index (quantdata.series: proceeds
reinvested). At each month-end m the stocks with a valid signal are ranked and the factor return of month m+1 is the
equal-weighted top 30% minus the bottom 30% (at least 20 ranked stocks):
  - MOM (12-1): total return from m−12 to m−1 (the most recent month skipped), winners minus losers;
  - LOWVOL: annualised volatility of daily total returns over the 365 days to m; low minus high;
  - SMB (size): market cap at m = Σ over share classes of outstanding shares × close (pitshares: CVM composição do
    capital / FRE received before m, restated by later stock events to the closes' current-share units); TODAY
    mode falls back to today's market cap × close_m ÷ today's close for a stock without a CVM count;
  - VALUE (B/P): book equity attributable to the parent (latest DFP/ITR received before m) ÷ market cap at m; high
    minus low; negative book excluded;
  - EP (E/P): trailing-twelve-month net income attributable to the parent (pieces received before m) ÷ market cap
    at m; high minus low; losses excluded;
  - MKT: Ibovespa (published, a total-return index) minus CDI (BCB SGS 12).
Point in time: a CVM figure counts from the day after its DT_RECEB (only versions received by then); prices up to m.
A stock enters month m only with ≥ 150 closes in the 365 days to m (point-in-time trading activity), a close in the
last 7 days of m, and a close at the end of m+1 — in PIT mode a stock whose prices stop during m+1 earns the return
to its last close (a delisting proxy; takeover premia and bankruptcies are not modelled).
Exposures: the current LEDGER holdings at today's weights (constant, rebalanced monthly; a month counts when holdings
worth ≥ 80% of the weight have a return, renormalised). Excess return over CDI is regressed by OLS on MKT, SMB, VALUE,
MOM and LOWVOL (VALUE dropped when it has fewer than 24 months) — classical standard errors, alpha annualised × 12.
Runtime: the factor panel is cached for CACHE_TTL; a cold TODAY run downloads N price histories (≈ 6 in parallel;
about 20–60 s for 100 stocks); a cold PIT run downloads up to 300 histories plus their stock events, and the CVM
files (FCA/FRE/DFP/ITR zips, once) — several minutes the first time.
"""

import json
import math
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import store
from .optimiser import inverse

TOP_FRAC = 0.3
MIN_STOCKS = 20
MIN_OBS = 150
WINDOWS = {"5Y": 5, "10Y": 10, "15Y": 15, "MAX": 25}
MODES = ("TODAY", "PIT")
POOL = 300
CACHE_TTL = 6 * 3600
FACTORS = [  # (id, pt, en)
    ("MKT", "Mercado (Ibovespa − CDI)", "Market (Ibovespa − CDI)"),
    ("MOM", "Momento 12-1 (vencedores − perdedores)", "Momentum 12-1 (winners − losers)"),
    ("LOWVOL", "Baixa volatilidade (baixa − alta)", "Low volatility (low − high)"),
    ("SMB", "Tamanho (pequenas − grandes)", "Size (small − big)"),
    ("VALUE", "Valor B/P (baratas − caras)", "Value B/P (cheap − expensive)"),
    ("EP", "Lucro/preço 12m (alto − baixo)", "Earnings yield E/P (high − low)"),
]
LS = ("MOM", "LOWVOL", "SMB", "VALUE", "EP")
REGRESSORS = ("MKT", "SMB", "VALUE", "MOM", "LOWVOL")


# ---------------------------------------------------------------- pure computation

def month_add(m: str, k: int) -> str:
    y, mo = int(m[:4]), int(m[5:7]) - 1 + k
    return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}"


def month_points(s: dict, month_end: dict[str, str], keep: set[str] | None = None) -> dict[str, dict]:
    """Per month (YYYY-MM): total-return level, close, closes in the 365 days to the month's last close and the
    annualised daily volatility over them — only months whose last close is within 7 days of the market's month-end."""
    ds, tr, cl = s["dates"], s["tr"], s["close"]
    last: dict[str, int] = {}
    for i, d in enumerate(ds):
        last[d[:7]] = i
    out = {}
    for m, i in last.items():
        end = month_end.get(m)
        if keep is not None and m not in keep or not end or ds[i] < (date.fromisoformat(end) - timedelta(days=7)).isoformat():
            continue
        a = bisect_right(ds, (date.fromisoformat(ds[i]) - timedelta(days=365)).isoformat())
        rets = [tr[j] / tr[j - 1] - 1 for j in range(a + 1, i + 1) if tr[j - 1]]
        vol = None
        if len(rets) > 20:
            mu = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - mu) ** 2 for r in rets) / (len(rets) - 1) * 252)
        out[m] = {"tr": tr[i], "close": cl[i], "date": ds[i], "n": i - a + 1, "vol": vol}
    return out


def long_short(signal: dict[str, float], ret: dict[str, float], high_long: bool, frac: float = TOP_FRAC) -> tuple[float | None, int]:
    """Equal-weighted top `frac` minus bottom `frac` by signal (default 30%; FCTR uses terciles, 1/3); high_long: the
    high-signal group is the long leg."""
    names = [t for t in signal if t in ret]
    if len(names) < MIN_STOCKS:
        return None, len(names)
    names.sort(key=lambda t: (signal[t], t))
    k = max(1, int(len(names) * frac))
    low, high = names[:k], names[-k:]
    long_, short = (high, low) if high_long else (low, high)
    return sum(ret[t] for t in long_) / k - sum(ret[t] for t in short) / k, len(names)


def factor_returns(points: dict[str, dict[str, dict]], mcap_now: dict[str, float], close_now: dict[str, float],
                   months: list[str], fund: dict[str, dict[str, dict]] | None = None,
                   members: dict[str, set[str]] | None = None, ends: dict[str, tuple[str, float]] | None = None,
                   frac: float = TOP_FRAC) -> list[dict]:
    """[{month (holding), MOM, LOWVOL, SMB, VALUE, EP, QUAL, CW, n_*}] for each holding month months[k+1] formed at
    months[k]. QUAL (quality) = ROE = trailing-twelve-month parent net income ÷ parent book equity (E/P ÷ B/P of the
    same point-in-time signal; positive book only), high minus low; CW = the market-cap-weighted mean return of every
    eligible stock (a cap-weighted universe market, before CDI).
    fund: {ticker: {month: {mcap, bp, ep}}} point-in-time signals at the formation month (SMB falls back to
    mcap_now × close_m ÷ close_now when there is no CVM market cap); members: {month: tickers allowed}; ends:
    {ticker: (last date, last total-return level)} — a stock whose prices stop during the holding month earns the
    return to its last close."""
    out = []
    for m, nxt in zip(months, months[1:]):
        ret, mom, vol, size, bp, ep, roe = {}, {}, {}, {}, {}, {}, {}
        pit_size = 0
        allowed = members.get(m) if members is not None else None
        for t, p in points.items():
            if allowed is not None and t not in allowed:
                continue
            a, b = p.get(m), p.get(nxt)
            if not a or a["n"] < MIN_OBS or not a["tr"]:
                continue
            if b:
                ret[t] = b["tr"] / a["tr"] - 1
            elif ends and t in ends and ends[t][0][:7] == nxt and ends[t][0] > a.get("date", ""):
                ret[t] = ends[t][1] / a["tr"] - 1
            else:
                continue
            p1, p12 = p.get(month_add(m, -1)), p.get(month_add(m, -12))
            if p1 and p12 and p12["tr"]:
                mom[t] = p1["tr"] / p12["tr"] - 1
            if a["vol"]:
                vol[t] = a["vol"]
            f = (fund or {}).get(t, {}).get(m)
            if f and f.get("mcap"):
                size[t] = f["mcap"]
                pit_size += 1
            elif mcap_now.get(t) and close_now.get(t):
                size[t] = mcap_now[t] * a["close"] / close_now[t]
            if f and f.get("bp") is not None and f["bp"] > 0:
                bp[t] = f["bp"]
            if f and f.get("ep") is not None and f["ep"] > 0:
                ep[t] = f["ep"]
            if f and f.get("ep") is not None and f.get("bp") is not None and f["bp"] > 0:
                roe[t] = f["ep"] / f["bp"]
        row = {"month": nxt}
        row["MOM"], row["n_MOM"] = long_short(mom, ret, True, frac)
        row["LOWVOL"], row["n_LOWVOL"] = long_short(vol, ret, False, frac)
        row["SMB"], row["n_SMB"] = long_short(size, ret, False, frac)
        row["VALUE"], row["n_VALUE"] = long_short(bp, ret, True, frac)
        row["EP"], row["n_EP"] = long_short(ep, ret, True, frac)
        row["QUAL"], row["n_QUAL"] = long_short(roe, ret, True, frac)
        cw = [(size[t], ret[t]) for t in size if t in ret and size[t] > 0]
        tot = sum(w for w, _ in cw)
        row["CW"], row["n_CW"] = (sum(w * r for w, r in cw) / tot if tot and len(cw) >= MIN_STOCKS else None), len(cw)
        row["n_SMB_pit"] = pit_size
        out.append(row)
    return out


def summary(xs: list[float]) -> dict:
    n = len(xs)
    if n < 2:
        return {"n": n, "mean": None, "ann": None, "vol": None, "sharpe": None, "t": None, "hit": None, "cum": None, "max_dd": None}
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    cum, peak, mdd = 1.0, 1.0, 0.0
    for x in xs:
        cum *= 1 + x
        peak = max(peak, cum)
        mdd = min(mdd, cum / peak - 1)
    return {"n": n, "mean": m, "ann": m * 12, "vol": sd * math.sqrt(12), "sharpe": m / sd * math.sqrt(12) if sd else None,
            "t": m / (sd / math.sqrt(n)) if sd else None, "hit": sum(1 for x in xs if x > 0) / n, "cum": cum - 1, "max_dd": mdd}


def ols(y: list[float], X: list[list[float]]) -> dict | None:
    """OLS with an intercept column already in X (rows = observations). Coefficients, classical t-stats, R²."""
    n, k = len(y), len(X[0])
    if n <= k + 2:
        return None
    XtX = [[sum(r[i] * r[j] for r in X) for j in range(k)] for i in range(k)]
    inv = inverse(XtX)
    if inv is None:
        return None
    Xty = [sum(r[i] * yy for r, yy in zip(X, y)) for i in range(k)]
    beta = [sum(inv[i][j] * Xty[j] for j in range(k)) for i in range(k)]
    fit = [sum(b * x for b, x in zip(beta, r)) for r in X]
    res = [a - b for a, b in zip(y, fit)]
    ssr = sum(e * e for e in res)
    my = sum(y) / n
    sst = sum((a - my) ** 2 for a in y)
    s2 = ssr / (n - k)
    se = [math.sqrt(max(0.0, s2 * inv[i][i])) for i in range(k)]
    r2 = 1 - ssr / sst if sst else None
    return {"beta": beta, "se": se, "t": [b / s if s else None for b, s in zip(beta, se)], "r2": r2,
            "r2_adj": 1 - (1 - r2) * (n - 1) / (n - k) if r2 is not None else None, "n": n, "resid_vol": math.sqrt(s2 * 12)}


def corr(a: list[float | None], b: list[float | None]) -> float | None:
    xy = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(xy) < 3:
        return None
    mx, my = sum(x for x, _ in xy) / len(xy), sum(y for _, y in xy) / len(xy)
    sxy = sum((x - mx) * (y - my) for x, y in xy)
    sx, sy = math.sqrt(sum((x - mx) ** 2 for x, _ in xy)), math.sqrt(sum((y - my) ** 2 for _, y in xy))
    return sxy / (sx * sy) if sx and sy else None


# ---------------------------------------------------------------- data

def _market(months: list[str], month_end: dict[str, str]) -> tuple[dict[str, float], dict[str, float], list[str]]:
    """Monthly Ibovespa and CDI returns {holding month: r} for months[1:]."""
    from . import quantdata
    notes = []
    ibov: dict[str, float] = {}
    try:
        s = quantdata.series("^BVSP")
        pts = month_points({**s, "close": s["tr"]}, month_end)
        ibov = {nxt: pts[nxt]["tr"] / pts[m]["tr"] - 1 for m, nxt in zip(months, months[1:]) if m in pts and nxt in pts}
    except Exception as e:
        notes.append(f"Ibovespa indisponível: {e}")
    ends = [month_end[m] for m in months]
    idx = quantdata.cdi_index(ends, quantdata.cdi_rates(ends[0]))
    cdi = {nxt: b / a - 1 for nxt, a, b in zip(months[1:], idx, idx[1:])}
    return ibov, cdi, notes


def _events(tickers: list[str]) -> dict[str, list]:
    from . import pitshares
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(zip(tickers, pool.map(pitshares.events_of, tickers)))


def pit_signals(book, points: dict[str, dict], data: dict[str, dict], events: dict[str, list], months: list[str],
                month_end: dict[str, str], cand: dict[str, set[str]], traded=None) -> tuple[dict, dict]:
    """{ticker: {month: {mcap, bp, ep}}} at each formation month for the candidate tickers; figures received before
    the month-end (cutoff = month-end − 1 day), closes at the month-end; traded (pitshares.Traded) feeds the turnover
    sanity check. Also counts: with a CVM market cap, without, class/unit price proxies, counts filed in thousands
    (rescaled from another filing) and unit fixes from the price-to-book / turnover checks."""
    fund: dict[str, dict] = {}
    stats = {"pit": 0, "none": 0, "approx": 0, "scaled": 0, "unit_fix": 0}
    for m in months[:-1]:
        cutoff = (date.fromisoformat(month_end[m]) - timedelta(days=1)).isoformat()
        d0 = (date.fromisoformat(month_end[m]) - timedelta(days=92)).isoformat()

        def price_of(t, m=m):
            pt = points.get(t, {}).get(m)
            if not pt:
                return None
            s = data.get(t) or {}
            return pt["close"], (s.get("events") if s.get("raw") else events.get(t)), bool(s.get("raw"))

        for t in cand.get(m, ()):
            a = points.get(t, {}).get(m)
            cd = book.cd_of(t)
            if not a or not cd:
                stats["none"] += 1
                continue
            tv = None
            if traded is not None:
                tot, k, _ = traded.window(t, d0, month_end[m])
                tv = tot / k if k else None
            sig = book.signals(cd, cutoff, a["date"], price_of, tv)
            if not sig:
                stats["none"] += 1
                continue
            stats["pit"] += 1
            stats["approx"] += bool(sig["approx"])
            stats["scaled"] += sig["scale"] != 1.0
            stats["unit_fix"] += sig["unit_fix"] != 1.0
            fund.setdefault(t, {})[m] = {"mcap": sig["mcap"], "bp": sig["bp"], "ep": sig["ep"]}
    return fund, stats


def panel(n: int, years: int, mode: str = "TODAY") -> dict:
    """Factor returns over the window (cached CACHE_TTL)."""
    from . import pitshares, quantdata
    # Same key as before FCTR (EXPO reads it directly); an entry from before the tercile rows is recomputed.
    key = f"fact:panel2:{mode}:{n}:{years}:{date.today().isoformat()[:7]}"
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if time.time() - old["epoch"] < CACHE_TTL and "rows_t3" in old["data"]:
            return old["data"]
    t0 = time.time()
    today = date.today()
    this_month = today.isoformat()[:7]
    first_hold = month_add(this_month, -12 * years)
    cvm_notes = pitshares.ensure(pitshares.years_for(month_add(first_hold, -13) + "-01"))
    book = pitshares.pit()
    if mode == "PIT":
        uni = quantdata.pit_pool(POOL)
    else:
        uni = quantdata.universe(n)
        if len(uni) < MIN_STOCKS * 2:
            raise LookupError(f"universo líquido pequeno demais ({len(uni)} ações) / liquid universe too small ({len(uni)} stocks)")
    book.add_names(uni)
    base = [r["ticker"] for r in uni]
    aux = quantdata.class_tickers(base, book, today.isoformat())
    data, errors, notes = quantdata.load(base + aux, "BRL")
    local = {}
    if mode == "PIT":
        local = pitshares.cotahist_series([r["ticker"] for r in pitshares.cotahist_tickers() if r["ticker"] not in data])
        data.update(local)
    events = _events([t for t in data if t not in local])
    for t in data:
        if t in events and not data[t].get("raw"):
            data[t] = {**data[t], "events": events[t]}
    mcap = {r["ticker"]: r.get("market_cap") for r in uni} if mode == "TODAY" else {}
    close_now = {t: s["close"][-1] for t, s in data.items() if s["close"]} if mode == "TODAY" else {}
    month_end: dict[str, str] = {}
    for s in data.values():
        for d in s["dates"]:
            if d[:7] < this_month and d > month_end.get(d[:7], ""):
                month_end[d[:7]] = d
    months = sorted(m for m in month_end if m >= month_add(first_hold, -1))
    if len(months) < 13:
        raise LookupError("histórico mensal curto demais / monthly history too short")
    keep = set(months) | {month_add(m, -k) for m in months[:1] for k in range(1, 13)}
    points = {t: month_points(s, month_end, keep) for t, s in data.items()}
    coverage, members = [], {}
    traded = pitshares.Traded(set(data) | (set(book.tickers) | set(book.orphans) if mode == "PIT" else set()), events)
    if mode == "PIT":
        for m in months[:-1]:
            u = pitshares.universe_asof(month_end[m], n, series=data, traded=traded, book=book)
            members[m] = {r["ticker"] for r in u["rows"]}
            coverage.append({"month": m, "date": month_end[m], "members": u["members"], "orphans": u["orphans"],
                             "with_ticker": u["with_ticker"], "priced": u["priced"], "universe": len(u["rows"]),
                             "no_volume": u["no_volume"], "missing": len(u["missing"]),
                             "missing_sample": [f"{x['name'] or x['cd_cvm']}" + (f" ({'/'.join(x['tickers'])})" if x["tickers"] else "")
                                                for x in u["missing"][:40]] if m[5:] == "12" or m == months[-2] else None})
    else:
        members = {m: set(base) for m in months}
    fund, fstats = pit_signals(book, points, data, events, months, month_end, members, traded)
    ends = {t: (s["dates"][-1], s["tr"][-1]) for t, s in data.items()} if mode == "PIT" else None
    rows = factor_returns(points, mcap, close_now, months, fund, members, ends)
    rows_t3 = factor_returns(points, mcap, close_now, months, fund, members, ends, frac=1 / 3)   # FCTR: terciles
    ibov, cdi, mnotes = _market(months, month_end)
    for r in rows + rows_t3:
        r["MKT"] = ibov[r["month"]] - cdi[r["month"]] if r["month"] in ibov and r["month"] in cdi else None
        r["CDI"] = cdi.get(r["month"])
        r["MKTCW"] = r["CW"] - cdi[r["month"]] if r.get("CW") is not None and r["month"] in cdi else None
        r["date"] = month_end[r["month"]]
    if mode == "PIT":
        last = members.get(months[-2], set())
        uni_rows = [{"ticker": t, "name": data[t].get("name") or book.name(book.cd_of(t) or ""), "sector": None,
                     "market_cap": (fund.get(t, {}).get(months[-2]) or {}).get("mcap"), "traded": None,
                     "since": data[t]["dates"][0], "source": "COTAHIST" if data[t].get("raw") else "brapi"} for t in sorted(last)]
    else:
        uni_rows = [{"ticker": r["ticker"], "name": r.get("name"), "sector": r.get("sector"), "market_cap": r.get("market_cap"),
                     "traded": r.get("traded"), "since": data[r["ticker"]]["dates"][0] if r["ticker"] in data else None}
                    for r in uni]
    data_out = {"rows": rows, "rows_t3": rows_t3, "universe": uni_rows, "mode": mode, "coverage": coverage, "pool": len(base),
                "aux": aux, "local": len(local), "fund_stats": fstats, "cvm_notes": cvm_notes,
                "errors": errors, "notes": notes + mnotes, "seconds": round(time.time() - t0, 1),
                "month_end": month_end, "computed_at": today.isoformat()}
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data_out}))
    return data_out


def exposures(rows: list[dict], month_end: dict[str, str]) -> dict:
    """Regression of the current LEDGER portfolio's monthly excess return on the factors."""
    from . import quantdata
    hold = quantdata.ledger_weights()
    w = hold["weights"]
    if not w:
        return {"empty": True}
    data, errors, _ = quantdata.load(sorted(w), "BRL")
    months = [r["month"] for r in rows]
    keep = set(months) | {month_add(m, -1) for m in months}
    pts = {t: month_points(s, month_end, keep) for t, s in data.items()}
    port, cover = {}, {}
    for m in months:
        prev = month_add(m, -1)
        got = {t: pts[t][m]["tr"] / pts[t][prev]["tr"] - 1 for t in pts if m in pts[t] and prev in pts[t] and pts[t][prev]["tr"]}
        cw = sum(w[t] for t in got)
        if cw >= 0.8 - 1e-9:
            port[m] = sum(w[t] * r for t, r in got.items()) / cw
            cover[m] = cw
    base = [r for r in rows if r["month"] in port and r.get("CDI") is not None]
    regs = list(REGRESSORS)
    if sum(1 for r in base if all(r.get(f) is not None for f in regs)) < 24:
        regs.remove("VALUE")
    use = [r for r in base if all(r.get(f) is not None for f in regs)]
    y = [port[r["month"]] - r["CDI"] for r in use]
    X = [[1.0] + [r[f] for f in regs] for r in use]
    reg = ols(y, X) if len(use) >= 12 else None
    out = {"weights": w, "n_months": len(use), "since": use[0]["month"] if use else None,
           "until": use[-1]["month"] if use else None, "errors": errors, "excluded": hold["excluded"], "regressors": regs,
           "coverage_min": min(cover.values()) if cover else None, "port": [{"month": r["month"], "ret": port[r["month"]]} for r in use]}
    if reg:
        names = ["ALPHA"] + regs
        out["coef"] = [{"factor": f, "beta": b * (12 if f == "ALPHA" else 1), "t": t, "se": s * (12 if f == "ALPHA" else 1)}
                       for f, b, t, s in zip(names, reg["beta"], reg["t"], reg["se"])]
        out.update(r2=reg["r2"], r2_adj=reg["r2_adj"], resid_vol=reg["resid_vol"])
    else:
        out["reason"] = f"poucos meses com dados ({len(use)}; mínimo 12)"
    return out


def coverage_summary(coverage: list[dict]) -> list[dict]:
    """One line per year (its December, or the last month): members, priced, universe size."""
    by_year: dict[str, dict] = {}
    for c in coverage:
        by_year[c["month"][:4]] = c
    return [by_year[y] for y in sorted(by_year)]


# ---------------------------------------------------------------- HTTP handler

def h_fact(q):
    """Monthly long–short factor returns (MOM, LOWVOL, SMB, VALUE, EP, MKT) on B3 stocks — today's liquid list or a
    point-in-time universe with delisted names — and the LEDGER portfolio's exposures."""
    from . import pitshares
    n = max(40, min(int(q.get("n") or 100), 150))
    window = (q.get("window") or "10Y").upper()
    if window not in WINDOWS:
        raise ValueError(f"window ∈ {list(WINDOWS)}")
    mode = (q.get("mode") or "TODAY").upper()
    if mode not in MODES:
        raise ValueError(f"mode ∈ {list(MODES)}")
    p = panel(n, WINDOWS[window], mode)
    rows = [r for r in p["rows"] if any(r.get(f) is not None for f in LS)]
    if not rows:
        raise LookupError("nenhum mês com ações suficientes para formar os fatores / no month with enough stocks to build the factors")
    stats = []
    for f, pt, en in FACTORS:
        xs = [r[f] for r in rows if r.get(f) is not None]
        stats.append({"id": f, "pt": pt, "en": en, **summary(xs),
                      "avg_stocks": (sum(r[f"n_{f}"] for r in rows if r.get(f) is not None) / len(xs)) if f in LS and xs else None})
    corrm = [[corr([r.get(a) for r in rows], [r.get(b) for r in rows]) for b, *_ in FACTORS] for a, *_ in FACTORS]
    cum: dict[str, list[float | None]] = {}
    for f, *_ in FACTORS:
        acc, line = 1.0, []
        for r in rows:
            if r.get(f) is not None:
                acc *= 1 + r[f]
            line.append(acc)
        cum[f] = line
    try:
        expo = exposures(rows, p["month_end"])
    except Exception as e:
        expo = {"error": str(e)}
    fs = p.get("fund_stats") or {}
    cov = p.get("coverage") or []
    biases = []
    if mode == "PIT":
        biases.append("Universo ponto-no-tempo: empresas listadas em cada data pelo cadastro e FCA da CVM (inclusive as que "
                      "saíram depois), ranqueadas pela liquidez dos 92 dias até a data. Preços: históricos brapi das ações "
                      "listadas hoje e COTAHIST importado para as demais — ver cobertura; sem COTAHIST, empresas que saíram "
                      "da bolsa ficam sem preço e o viés de sobrevivência persiste em parte.")
        biases.append("Ações só do COTAHIST: fechamento bruto, sem proventos (retorno = preço), desdobramentos detectados "
                      "pelo salto de preço; na saída da bolsa o retorno vai até o último negócio (sem prêmio de aquisição "
                      "nem perda de falência).")
    else:
        biases.append("Universo = ações listadas hoje e ranqueadas pela liquidez de hoje: viés de sobrevivência e look-ahead "
                      "(empresas que quebraram, fecharam o capital ou foram compradas não estão nos dados). Use o modo PIT.")
    biases += [
        "Tamanho, valor e lucro/preço usam valor de mercado ponto-no-tempo: ações em circulação por classe (composição do "
        "capital das ITR/DFP da CVM desde 2020; antes, o Formulário de Referência, uma foto por ano) × fechamento da classe, "
        "só com documentos recebidos (DT_RECEB) antes do fim do mês.",
        "Carteiras iguais em peso, terços (30%) superiores e inferiores, rebalanceadas todo mês, sem custos.",
    ]
    return {
        "n": n, "window": window, "mode": mode, "since": rows[0]["month"], "until": rows[-1]["month"], "months": len(rows),
        "rows": [{k: v for k, v in r.items()} for r in rows], "dates": [r["date"] for r in rows], "cum": cum,
        "stats": stats, "corr": corrm, "factors": [f for f, *_ in FACTORS], "exposures": expo,
        "universe": p["universe"], "errors": p["errors"], "notes": p["notes"] + (p.get("cvm_notes") or []),
        "seconds": p["seconds"], "computed_at": p["computed_at"],
        "coverage": coverage_summary(cov), "pool": p.get("pool"), "local": p.get("local"),
        "cotahist": {"years": pitshares.cotahist_years(),
                     "suggest": pitshares.suggest_years(rows[0]["date"], rows[-1]["date"]) if mode == "PIT" else []},
        "fund_stats": fs,
        "value_note": "Valor (B/P) = patrimônio líquido dos controladores (último BPP da DFP/ITR recebido antes do fim do mês) "
                      "÷ valor de mercado ponto-no-tempo; E/P = lucro dos controladores em 12 meses (ITR acumulada + último "
                      "ano − mesmo período do ano anterior, cada parte já recebida) ÷ valor de mercado. PL negativo e "
                      f"prejuízo ficam fora. Sinais CVM: {fs.get('pit', 0)} ação-meses com valor de mercado CVM, "
                      f"{fs.get('none', 0)} sem (sem código CVM, contagem de ações recente ou com valor implausível), "
                      f"{fs.get('approx', 0)} com preço de outra classe/unit, {fs.get('scaled', 0)} com contagem enviada em "
                      f"milhares (corrigida por outro documento) e {fs.get('unit_fix', 0)} corrigidas pelo teste de P/VPA ou "
                      "giro diário.",
        "biases": biases,
    }


ROUTES_GET = [(r"^/api/fact$", h_fact)]
