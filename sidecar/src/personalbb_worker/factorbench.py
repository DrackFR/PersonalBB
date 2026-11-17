"""BENCH: the factor-test bench. Does a signal actually rank next month's returns, for how long, at what turnover — and
would the best of the factors tried survive the fact that several were tried?

It tests cross-sectional signals on B3 stocks with the cross-sections FACT builds (factors.py: today's liquid list or
the point-in-time universe with delisted names, month-end total-return levels, CVM figures received before each
month-end). Signals, all oriented so that HIGHER = expected to do better:

  MOM     12-1 total return (months m−12 to m−1)            MOM6   6-1 total return
  REV     minus the last month's return (1-month reversal)  LOWVOL minus the annualised daily volatility of the year
  SIZE    minus the market cap (small first)                VALUE  book ÷ price (positive book only)
  EP      earnings ÷ price (profits only)                   QUAL   ROE = E/P ÷ B/P

For each signal and each formation month m with at least MIN_NAMES ranked stocks:

  * Rank IC: the Spearman correlation (average ranks for ties) between the signal at m and the total return over the
    next h months, h ∈ HORIZONS. Mean, standard deviation, t = mean ÷ (sd ÷ √n), IC IR = mean ÷ sd, share of months
    above zero. The h-month ICs overlap for h > 1, so their t is not reported — only the mean (the decay curve).
  * Quantiles: stocks sorted by (signal, ticker) and cut into Q equal-count buckets (bucket = ⌊rank·Q ÷ n⌋); the
    equal-weighted return of each bucket in month m+1. Top minus bottom is the long–short return; monotonicity is the
    Spearman correlation between the bucket number and its mean return.
  * Turnover: the share of the top (bottom) bucket's names that were not in it the month before; rank autocorrelation
    is the Spearman correlation of the signal's ranks at m and m−1 over the names in both.
  * Costs: net long–short = gross − cost × (turnover of the top + turnover of the bottom), cost in bps per unit traded,
    one way (the first month pays for building both legs).
  * Performance of the long–short series: annualised mean (×12), volatility (×√12), Sharpe (no risk-free: the
    portfolio is self-financing), maximum drawdown of the compounded curve, cumulative curve.

Overfitting (overfit.py, Bailey & López de Prado): every signal tested is a trial. The probabilistic Sharpe of each
long–short series; the deflated Sharpe of each against the expected maximum of K = number of signals tested, with the
variance of the K trial Sharpes measured here, not assumed; and the probability of backtest overfitting (CSCV) over the
months × signals matrix of long–short returns. A bench that shows only the winner would hide exactly this.

Limits said on screen: in TODAY mode the universe is today's list (survivorship and look-ahead); fundamentals exist
only where CVM filings do; equal weights; no borrow cost, taxes or market impact; a bucket return ignores a stock
whose prices stop (PIT mode uses its last close, as FACT does).

The pure functions below (ranks … factor_stats) take plain lists and are the reference of the Rust twin
(sidecar/native/src/factorbench.rs when built): change both together.
"""

import json
import math
import time
from datetime import date

from . import factors, store

HORIZONS = (1, 3, 6, 12)
MIN_NAMES = 20
QUANTILES = (3, 5, 10)
COST_BPS_DEFAULT = 20.0
CACHE_TTL = 6 * 3600
SIGNALS = [  # (id, pt, en, needs fundamentals)
    ("MOM", "Momento 12-1", "Momentum 12-1", False),
    ("MOM6", "Momento 6-1", "Momentum 6-1", False),
    ("REV", "Reversão de 1 mês", "1-month reversal", False),
    ("LOWVOL", "Baixa volatilidade", "Low volatility", False),
    ("SIZE", "Tamanho (pequenas)", "Size (small)", False),
    ("VALUE", "Valor (B/P)", "Value (B/P)", True),
    ("EP", "Lucro/preço (E/P)", "Earnings yield (E/P)", True),
    ("QUAL", "Qualidade (ROE)", "Quality (ROE)", True),
]
SIGNAL_IDS = [s[0] for s in SIGNALS]


# ------------------------------------------------------------------ pure kernels (Rust twin: factorbench.rs)

def ranks(xs: list[float]) -> list[float]:
    """Average ranks, 1-based (ties share the mean of their positions)."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            out[order[k]] = r
        i = j + 1
    return out


def pearson(a: list[float], b: list[float]) -> float | None:
    n = len(a)
    if n < 3:
        return None
    ma, mb = math.fsum(a) / n, math.fsum(b) / n
    sab = math.fsum((x - ma) * (y - mb) for x, y in zip(a, b))
    saa = math.fsum((x - ma) ** 2 for x in a)
    sbb = math.fsum((y - mb) ** 2 for y in b)
    if saa <= 0 or sbb <= 0:
        return None
    return sab / math.sqrt(saa * sbb)


def spearman(a: list[float], b: list[float]) -> float | None:
    return pearson(ranks(a), ranks(b))


def buckets(sig: list[float | None], q: int) -> list[int | None]:
    """Bucket (0 = lowest signal … q−1 = highest) of each name, None where the signal is missing: names sorted by
    (signal, position) and cut by ⌊rank·q ÷ n⌋."""
    idx = sorted((i for i, v in enumerate(sig) if v is not None), key=lambda i: (sig[i], i))
    out: list[int | None] = [None] * len(sig)
    n = len(idx)
    for r, i in enumerate(idx):
        out[i] = r * q // n
    return out


def factor_stats(sig: list[list[float | None]], rets: list[list[list[float | None]]], q: int, min_names: int = MIN_NAMES) -> dict:
    """One signal over M formation months and N names.

    sig[m][i]: the signal of name i at month m (None = no signal). rets[h][m][i]: the return of name i over the
    HORIZONS[h] months after m (None = no return); rets[0] is the next month and drives the quantile portfolios.
    Returns {ic: [per horizon: per month IC or None], n: [per month names ranked], qret: [per month: q bucket means or
    None], turn_top, turn_bot: [per month one-way turnover or None], rank_ac: [per month or None]}. A month with fewer
    than min_names names that have both the signal and the next-month return gives None everywhere."""
    M = len(sig)
    ic: list[list[float | None]] = [[None] * M for _ in rets]
    n_used: list[int] = [0] * M
    qret: list[list[float] | None] = [None] * M
    turn_top: list[float | None] = [None] * M
    turn_bot: list[float | None] = [None] * M
    rank_ac: list[float | None] = [None] * M
    prev_top: set[int] | None = None
    prev_bot: set[int] | None = None
    prev_sig: list[float | None] | None = None
    for m in range(M):
        r1 = rets[0][m]
        use = [i for i, v in enumerate(sig[m]) if v is not None and r1[i] is not None]
        n_used[m] = len(use)
        if len(use) < min_names:
            prev_top = prev_bot = None
            prev_sig = None
            continue
        s_now: list[float | None] = [None] * len(sig[m])
        for i in use:
            s_now[i] = sig[m][i]
        for h in range(len(rets)):
            pair = [i for i in use if rets[h][m][i] is not None]
            if len(pair) >= min_names:
                ic[h][m] = spearman([sig[m][i] for i in pair], [rets[h][m][i] for i in pair])
        b = buckets(s_now, q)
        sums = [0.0] * q
        cnt = [0] * q
        for i in use:
            sums[b[i]] += r1[i]
            cnt[b[i]] += 1
        qret[m] = [sums[k] / cnt[k] if cnt[k] else 0.0 for k in range(q)]
        top = {i for i in use if b[i] == q - 1}
        bot = {i for i in use if b[i] == 0}
        if prev_top is not None and prev_bot is not None:
            turn_top[m] = 1 - len(top & prev_top) / len(top) if top else None
            turn_bot[m] = 1 - len(bot & prev_bot) / len(bot) if bot else None
        if prev_sig is not None:
            both = [i for i in use if prev_sig[i] is not None]
            if len(both) >= min_names:
                rank_ac[m] = spearman([s_now[i] for i in both], [prev_sig[i] for i in both])
        prev_top, prev_bot, prev_sig = top, bot, s_now
    return {"ic": ic, "n": n_used, "qret": qret, "turn_top": turn_top, "turn_bot": turn_bot, "rank_ac": rank_ac}


def _kernel(sig, rets, q, min_names):
    """factor_stats through the Rust twin when it is built and takes the input; the Python reference otherwise."""
    from . import native
    nat = native.module()
    fn = getattr(nat, "factorbench_stats", None) if nat is not None else None
    if fn is not None:
        out = fn(sig, rets, q, min_names)
        if out is not None:
            return out
    return factor_stats(sig, rets, q, min_names)


# ------------------------------------------------------------------ summaries (small: Python only)

def _mean_sd(xs: list[float]) -> tuple[float | None, float | None]:
    n = len(xs)
    if not n:
        return None, None
    m = math.fsum(xs) / n
    if n < 2:
        return m, None
    return m, math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (n - 1))


def ic_summary(ic: list[float | None], with_t: bool) -> dict:
    xs = [x for x in ic if x is not None]
    m, sd = _mean_sd(xs)
    out = {"n": len(xs), "mean": m, "sd": sd, "ir": m / sd if m is not None and sd else None,
           "hit": sum(1 for x in xs if x > 0) / len(xs) if xs else None, "t": None}
    if with_t and m is not None and sd and len(xs) > 1:
        out["t"] = m / (sd / math.sqrt(len(xs)))
    return out


def perf(rs: list[float]) -> dict:
    """Annualised mean, volatility, Sharpe, maximum drawdown and total of a monthly return series."""
    m, sd = _mean_sd(rs)
    if m is None:
        return {"n": 0, "ann": None, "vol": None, "sharpe": None, "max_dd": None, "total": None}
    level, peak, dd = 1.0, 1.0, 0.0
    for r in rs:
        level *= 1 + r
        peak = max(peak, level)
        dd = min(dd, level / peak - 1)
    return {"n": len(rs), "ann": m * 12, "vol": sd * math.sqrt(12) if sd else None, "sharpe": m / sd * math.sqrt(12) if sd else None,
            "max_dd": dd, "total": level - 1}


def curve(rs: list[float | None]) -> list[float | None]:
    out, level = [], 1.0
    for r in rs:
        if r is None:
            out.append(None)
            continue
        level *= 1 + r
        out.append(level)
    return out


def summarise(sid: str, months: list[str], st: dict, q: int, cost_bps: float) -> dict:
    """The table row and the chart series of one signal from factor_stats' output. months[m] = holding month of
    formation month m."""
    M = len(months)
    ls: list[float | None] = [None] * M
    net: list[float | None] = [None] * M
    cost = cost_bps / 10_000
    first = True
    for m in range(M):
        qr = st["qret"][m]
        if qr is None:
            first = True
            continue
        ls[m] = qr[-1] - qr[0]
        tt, tb = st["turn_top"][m], st["turn_bot"][m]
        traded = 2.0 if first or tt is None or tb is None else tt + tb     # building both legs = 100% each
        net[m] = ls[m] - cost * traded
        first = False
    lsv = [x for x in ls if x is not None]
    netv = [x for x in net if x is not None]
    qmeans = [None] * q
    rows = [r for r in st["qret"] if r is not None]
    if rows:
        qmeans = [math.fsum(r[k] for r in rows) / len(rows) * 12 for k in range(q)]
    mono = spearman([float(k) for k in range(q)], qmeans) if rows and q >= 3 else None
    tt = [x for x in st["turn_top"] if x is not None]
    tb = [x for x in st["turn_bot"] if x is not None]
    ac = [x for x in st["rank_ac"] if x is not None]
    ics = [ic_summary(st["ic"][h], with_t=(h == 0)) for h in range(len(st["ic"]))]
    names = [n for n, r in zip(st["n"], st["qret"]) if r is not None]
    return {"id": sid, "months": len(lsv), "names": round(math.fsum(names) / len(names), 1) if names else None,
            "ic": ics[0], "decay": [{"h": HORIZONS[h], "mean": ics[h]["mean"], "n": ics[h]["n"]} for h in range(len(ics))],
            "gross": perf(lsv), "net": perf(netv), "qmeans": qmeans, "monotonic": mono,
            "turn_top": math.fsum(tt) / len(tt) if tt else None, "turn_bot": math.fsum(tb) / len(tb) if tb else None,
            "rank_ac": math.fsum(ac) / len(ac) if ac else None,
            "series": {"months": months, "ic": st["ic"][0], "ls": ls, "net": net, "curve": curve(ls), "curve_net": curve(net)}}


def overfitting(rows: list[dict]) -> dict:
    """PSR and DSR per signal (K = signals with a long–short series; the variance of their Sharpes measured) and the
    PBO over the months × signals matrix (months where every such signal has a return)."""
    from . import overfit
    live = [r for r in rows if r["gross"]["sharpe"] is not None and r["months"] >= 24]
    out: dict = {"trials": len(live), "per_signal": {}, "pbo": None, "note": None}
    if not live:
        return out
    sharpes_m = [r["gross"]["sharpe"] / math.sqrt(12) for r in live]       # per month, as overfit expects per period
    var = None
    if len(sharpes_m) > 1:
        mu = math.fsum(sharpes_m) / len(sharpes_m)
        var = math.fsum((s - mu) ** 2 for s in sharpes_m) / (len(sharpes_m) - 1)
    for r in live:
        rs = [x for x in r["series"]["ls"] if x is not None]
        row: dict = {"psr": None, "dsr": None, "sr0": None}
        try:
            row["psr"] = overfit.psr(rs, 0.0, 12)["value"]
        except (ValueError, ArithmeticError):
            pass
        if len(live) > 1 and var:
            try:
                d = overfit.deflated_sharpe(rs, len(live), var, 12)
                row["dsr"], row["sr0"] = d["value"], d["expected_max_sr"] * math.sqrt(12)   # SR₀ annualised
            except (ValueError, ArithmeticError):
                pass
        out["per_signal"][r["id"]] = row
    if len(live) >= 2:
        M = len(live[0]["series"]["ls"])
        mat = [[r["series"]["ls"][m] for r in live] for m in range(M) if all(r["series"]["ls"][m] is not None for r in live)]
        blocks = next((b for b in (16, 12, 10, 8, 6, 4) if len(mat) >= b * overfit.PBO_MIN_ROWS_PER_BLOCK), None)
        if blocks:
            try:
                p = overfit.pbo_cscv(mat, n_blocks=blocks)
                out["pbo"] = {"pbo": p["value"], "blocks": blocks, "rows": p["rows_used"], "combinations": p["combinations_used"],
                              "sampled": p["sampled"], "prob_oos_loss": p["prob_oos_loss"],
                              "signals": [r["id"] for r in live]}
            except (ValueError, ArithmeticError) as e:
                out["note"] = str(e)[:200]
        else:
            out["note"] = f"{len(mat)} meses em comum: poucos para a PBO / {len(mat)} common months: too few for the PBO"
    return out


# ------------------------------------------------------------------ cross-sections (the same loading as factors.panel)

def load_inputs(n: int, years: int, mode: str) -> dict:
    """Month-end points, point-in-time fundamentals and members, as factors.panel builds them (same helpers, same
    order). Kept apart from panel(), whose cached result holds only the factor returns, not the cross-sections."""
    from . import pitshares, quantdata
    today = date.today()
    this_month = today.isoformat()[:7]
    lookahead = max(HORIZONS)
    first_hold = factors.month_add(this_month, -12 * years)
    cvm_notes = pitshares.ensure(pitshares.years_for(factors.month_add(first_hold, -13) + "-01"))
    book = pitshares.pit()
    if mode == "PIT":
        uni = quantdata.pit_pool(factors.POOL)
    else:
        uni = quantdata.universe(n)
        if len(uni) < MIN_NAMES * 2:
            raise LookupError(f"universo líquido pequeno demais ({len(uni)} ações) / liquid universe too small ({len(uni)} stocks)")
    book.add_names(uni)
    base = [r["ticker"] for r in uni]
    aux = quantdata.class_tickers(base, book, today.isoformat())
    data, errors, notes = quantdata.load(base + aux, "BRL")
    local = {}
    if mode == "PIT":
        local = pitshares.cotahist_series([r["ticker"] for r in pitshares.cotahist_tickers() if r["ticker"] not in data])
        data.update(local)
    events = factors._events([t for t in data if t not in local])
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
    months = sorted(m for m in month_end if m >= factors.month_add(first_hold, -1))
    if len(months) < 13 + lookahead:
        raise LookupError("histórico mensal curto demais / monthly history too short")
    keep = set(months) | {factors.month_add(m, -k) for m in months[:1] for k in range(1, 13)}
    points = {t: factors.month_points(s, month_end, keep) for t, s in data.items()}
    members: dict[str, set[str]] = {}
    traded = pitshares.Traded(set(data) | (set(book.tickers) | set(book.orphans) if mode == "PIT" else set()), events)
    if mode == "PIT":
        for m in months[:-1]:
            members[m] = {r["ticker"] for r in pitshares.universe_asof(month_end[m], n, series=data, traded=traded, book=book)["rows"]}
    else:
        members = {m: set(base) for m in months}
    fund, fstats = factors.pit_signals(book, points, data, events, months, month_end, members, traded)
    ends = {t: (s["dates"][-1], s["tr"][-1]) for t, s in data.items()} if mode == "PIT" else None
    return {"months": months, "month_end": month_end, "points": points, "fund": fund, "members": members, "ends": ends, "mcap": mcap,
            "close_now": close_now, "universe": len(base), "fund_stats": fstats, "errors": errors, "notes": notes, "cvm_notes": cvm_notes}


def signal_values(sid: str, p: dict[str, dict], f: dict | None, m: str, mcap_now: float | None, close_now: float | None) -> float | None:
    """One signal of one stock at formation month m (p = its month points, f = its point-in-time fundamentals at m),
    oriented so that higher is better; None when it cannot be computed."""
    a = p.get(m)
    if not a:
        return None
    if sid in ("MOM", "MOM6"):
        p1, pk = p.get(factors.month_add(m, -1)), p.get(factors.month_add(m, -12 if sid == "MOM" else -6))
        return p1["tr"] / pk["tr"] - 1 if p1 and pk and pk["tr"] else None
    if sid == "REV":
        p1 = p.get(factors.month_add(m, -1))
        return -(a["tr"] / p1["tr"] - 1) if p1 and p1["tr"] else None
    if sid == "LOWVOL":
        return -a["vol"] if a["vol"] else None
    if sid == "SIZE":
        if f and f.get("mcap"):
            return -f["mcap"]
        return -(mcap_now * a["close"] / close_now) if mcap_now and close_now else None
    if not f:
        return None
    if sid == "VALUE":
        return f["bp"] if f.get("bp") is not None and f["bp"] > 0 else None
    if sid == "EP":
        return f["ep"] if f.get("ep") is not None and f["ep"] > 0 else None
    if sid == "QUAL":
        return f["ep"] / f["bp"] if f.get("ep") is not None and f.get("bp") is not None and f["bp"] > 0 else None
    raise ValueError(f"sinal desconhecido / unknown signal: {sid}")


def matrices(x: dict, sids: list[str]) -> tuple[list[str], list[str], dict[str, list], list[list[list[float | None]]]]:
    """(formation months, tickers, {signal: sig[m][i]}, rets[h][m][i]) from load_inputs' result. A stock counts at
    month m with MIN_OBS closes in the year to m (factors.MIN_OBS) and membership of the universe at m; the h-month
    return runs between month-end total-return levels (PIT: to the last close when prices stop in the final month)."""
    months, points, fund, members, ends = x["months"], x["points"], x["fund"], x["members"], x["ends"]
    form = months[:-1]
    tickers = sorted(points)
    sig = {s: [] for s in sids}
    rets: list[list[list[float | None]]] = [[] for _ in HORIZONS]
    for k, m in enumerate(form):
        allowed = members.get(m)
        ok = []
        for t in tickers:
            a = points[t].get(m)
            ok.append(bool(a and a["n"] >= factors.MIN_OBS and a["tr"] and (allowed is None or t in allowed)))
        for s in sids:
            sig[s].append([signal_values(s, points[t], (fund.get(t) or {}).get(m), m, x["mcap"].get(t), x["close_now"].get(t)) if ok[i] else None
                           for i, t in enumerate(tickers)])
        for hi, h in enumerate(HORIZONS):
            row: list[float | None] = []
            end_m = months[k + h] if k + h < len(months) else None
            for i, t in enumerate(tickers):
                if not ok[i] or end_m is None:
                    row.append(None)
                    continue
                a, b = points[t][m], points[t].get(end_m)
                if b:
                    row.append(b["tr"] / a["tr"] - 1)
                elif ends and t in ends and ends[t][0][:7] == end_m and ends[t][0] > a.get("date", ""):
                    row.append(ends[t][1] / a["tr"] - 1)
                else:
                    row.append(None)
            rets[hi].append(row)
    return form, tickers, sig, rets


def run(n: int, years: int, mode: str, q: int, cost_bps: float, inputs=None) -> dict:
    t0 = time.time()
    x = inputs if inputs is not None else load_inputs(n, years, mode)
    form, tickers, sig, rets = matrices(x, SIGNAL_IDS)
    hold = x["months"][1:]
    rows = []
    for sid, pt, en, needs_fund in SIGNALS:
        st = _kernel(sig[sid], rets, q, MIN_NAMES)
        r = summarise(sid, hold, st, q, cost_bps)
        r.update(pt=pt, en=en, fundamentals=needs_fund)
        rows.append(r)
    of = overfitting(rows)
    for r in rows:
        r["overfit"] = of["per_signal"].get(r["id"])
    rows.sort(key=lambda r: -(abs(r["ic"]["t"]) if r["ic"]["t"] is not None else -1))
    notes = list(x.get("notes") or [])
    if mode == "TODAY":
        notes.append("Universo = lista líquida de hoje: viés de sobrevivência e de antecipação; use PIT para o teste honesto. / "
                     "Universe = today's liquid list: survivorship and look-ahead bias; use PIT for the honest test.")
    return {"signals": rows, "overfit": {k: of[k] for k in ("trials", "pbo", "note")}, "mode": mode, "n": n, "years": years, "quantiles": q,
            "cost_bps": cost_bps, "horizons": list(HORIZONS), "min_names": MIN_NAMES, "months": len(form), "tickers": len(tickers),
            "first": hold[0] if hold else None, "last": hold[-1] if hold else None, "universe": x.get("universe"),
            "fund_stats": x.get("fund_stats"), "errors": x.get("errors"), "notes": notes, "cvm_notes": x.get("cvm_notes"),
            "seconds": round(time.time() - t0, 1), "computed_at": date.today().isoformat()}


def h_bench(q):
    """GET /api/bench → the factor-test bench on B3 stocks: per signal (MOM, MOM6, REV, LOWVOL, SIZE, VALUE, EP, QUAL)
    the rank IC (mean, t, IR, hit), its decay over 1, 3, 6 and 12 months, quantile returns and monotonicity, top and
    bottom turnover, the long–short series gross and net of costs, and the overfitting statistics over the signals
    tried (PSR, deflated Sharpe, PBO).

    q: n= stocks (40–150, default 100); window= 5Y | 10Y | 15Y | MAX; mode= TODAY | PIT; quantiles= 3 | 5 | 10;
    cost= bps per unit traded, one way (0–200, default 20). Cached for six hours per parameter set; a cold run loads the
    same histories as FACT (TODAY ≈ a minute, PIT several the first time)."""
    n = max(40, min(int(q.get("n") or 100), 150))
    window = (q.get("window") or "10Y").upper()
    if window not in factors.WINDOWS:
        raise ValueError(f"window ∈ {list(factors.WINDOWS)}")
    mode = (q.get("mode") or "TODAY").upper()
    if mode not in factors.MODES:
        raise ValueError(f"mode ∈ {list(factors.MODES)}")
    qn = int(q.get("quantiles") or 5)
    if qn not in QUANTILES:
        raise ValueError(f"quantiles ∈ {list(QUANTILES)}")
    try:
        cost = float(q.get("cost") if q.get("cost") not in (None, "") else COST_BPS_DEFAULT)
    except ValueError:
        raise ValueError("cost: bps (0–200)") from None
    if not 0 <= cost <= 200:
        raise ValueError("cost: bps (0–200)")
    key = f"bench:v1:{mode}:{n}:{window}:{qn}:{cost:g}:{date.today().isoformat()[:7]}"
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if time.time() - old["epoch"] < CACHE_TTL:
            return {**old["data"], "cached": True}
    out = run(n, factors.WINDOWS[window], mode, qn, cost)
    out["window"] = window
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": out}))
    return {**out, "cached": False}


ROUTES_GET = [(r"^/api/bench$", h_bench)]
