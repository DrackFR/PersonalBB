"""Current LEDGER portfolio factor risk with HAC estimates and an optional panel."""

import math

from . import packs
from .sources import fama_french, nefin

ANN = 252
MIN_COVERAGE = 0.80
FMB_WINDOW = 126
FMB_STEP = 21


def _finite(value):
    return float(value) if math.isfinite(value) else None


def _coef(factors, values, stderr, tstats):
    return [{"factor": f, "beta": _finite(b), "se": _finite(s), "t": _finite(t)}
            for f, b, s, t in zip(["ALPHA", *factors], values, stderr, tstats)]


def _lags(n):
    return min(n - 1, int(4 * (n / 100) ** (2 / 9)))


def portfolio_fit(days, factors, x, y, rolling):
    packs.require("analysis")
    import numpy as np
    import statsmodels.api as sm

    daily = np.asarray(x, dtype=float)
    design = sm.add_constant(daily, has_constant="add")
    target = np.asarray(y, dtype=float)

    def fit(a, b):
        if np.linalg.matrix_rank(a) < a.shape[1]:
            return None
        return sm.OLS(b, a).fit(cov_type="HAC", cov_kwds={"maxlags": _lags(len(b)), "use_correction": True})

    if len(days) < max(30, len(factors) + 3) or (result := fit(design, target)) is None:
        raise LookupError("histórico curto ou fatores colineares / insufficient history or collinear factors")
    betas = result.params[1:]
    covariance = np.atleast_2d(np.cov(daily, rowvar=False)) * ANN
    components = betas * (covariance @ betas)
    systematic = float(components.sum())
    idiosyncratic = float(np.var(result.resid, ddof=1) * ANN)
    total = systematic + idiosyncratic
    points = []
    if rolling <= len(days):
        ends = sorted(set(range(rolling, len(days) + 1, 5)) | {len(days)})
        for end in ends:
            sub = fit(design[end - rolling:end], target[end - rolling:end])
            if sub is not None:
                points.append({"date": days[end - 1], "coefficients": _coef(factors, sub.params, sub.bse, sub.tvalues)})
    return {"observations": len(days), "from": days[0], "to": days[-1], "r2": _finite(result.rsquared),
            "coefficients": _coef(factors, result.params, result.bse, result.tvalues),
            "rolling": points, "rolling_sessions": rolling, "hac_lags": _lags(len(days)),
            "variance": {"total": total, "systematic": systematic, "idiosyncratic": idiosyncratic},
            "volatility": math.sqrt(max(0, total)),
            "contributions": [{"factor": f, "variance": float(c), "share": float(c) / total if total > 0 else None}
                              for f, c in zip(factors, components)]}


def panel_fits(days, factors, x, assets):
    packs.require("panel")
    import numpy as np
    import pandas as pd
    from linearmodels.panel import FamaMacBeth, PooledOLS

    design = np.column_stack((np.ones(len(days)), x))
    columns = ["intercept", *factors]
    targets = np.array([[assets[t].get(d, np.nan) for d in days] for t in assets]).T

    def frame(records, design_columns):
        return pd.DataFrame.from_records(records, columns=["ticker", "date", "ret", *design_columns]).set_index(
            ["ticker", "date"]).sort_index()

    def summary(result, observations):
        return {"dates": observations, "observations": int(result.nobs),
                "coefficients": _coef(factors, result.params, result.std_errors, result.tstats)}

    times = pd.to_datetime(days)
    pooled = frame([(ticker, times[i], targets[i, j], *design[i]) for j, ticker in enumerate(assets)
                    for i in np.flatnonzero(np.isfinite(targets[:, j]))], columns)
    pooled_days = pooled.index.get_level_values("date").nunique()
    out = {}
    if len(assets) >= 2 and pooled_days >= 30 and len(pooled) > len(columns):
        model = PooledOLS(pooled["ret"], pooled[columns]).fit(cov_type="kernel", kernel="bartlett",
                                                             bandwidth=_lags(pooled_days))
        out["pooled"] = summary(model, pooled_days)

    records = []
    if len(assets) > len(columns):
        for start in range(FMB_WINDOW, len(days), FMB_STEP):
            train_x = design[start - FMB_WINDOW:start]
            past = targets[start - FMB_WINDOW:start]
            exposures = {}
            for j, ticker in enumerate(assets):
                keep = np.isfinite(past[:, j])
                if int(keep.sum()) < math.ceil(FMB_WINDOW * MIN_COVERAGE):
                    continue
                estimate, _, rank, _ = np.linalg.lstsq(train_x[keep], past[keep, j], rcond=None)
                if rank == len(columns):
                    exposures[j] = ticker, [1.0, *estimate[1:]]
            for i in range(start, min(start + FMB_STEP, len(days))):
                valid = [(j, ticker, row) for j, (ticker, row) in exposures.items() if np.isfinite(targets[i, j])]
                if len(valid) > len(columns) and np.linalg.matrix_rank([row for _, _, row in valid]) == len(columns):
                    records.extend((ticker, times[i], targets[i, j], *row) for j, ticker, row in valid)
    cross_section = frame(records, columns)
    cross_days = cross_section.index.get_level_values("date").nunique()
    if cross_days >= 30:
        out["fama_macbeth"] = summary(FamaMacBeth(cross_section["ret"], cross_section[columns]).fit(
            cov_type="kernel", kernel="bartlett", bandwidth=_lags(cross_days)), cross_days)
    return out


def _factor_data(market):
    if market == "BR":
        source = nefin.factors()
        factors = list(nefin.FACTORS)
        values = {day: {f: source[f][i] for f in ("RF", *factors)} for i, day in enumerate(source["dates"])}
        return factors, values, [source["meta"]]
    five = fama_french.series("US", "D", "5F")
    mom = fama_french.series("US", "D", "MOM")
    momentum = {row["date"]: row["MOM"] for row in mom["rows"]}
    factors = [f for f in five["factors"] if f != "RF"] + ["MOM"]
    values = {r["date"]: {f: None if val is None else val / 100
                          for f, val in ({k: r[k] for k in ("RF", *factors[:-1])} | {"MOM": momentum.get(r["date"])}).items()}
              for r in five["rows"]}
    return factors, values, [{k: data.get(k) for k in ("source", "url", "ingested_at", "stale")} for data in (five, mom)]


def _factor_intervals(market, start, rate_on):
    regions = ("BR", "US") if market == "BOTH" else (market,)
    names, calendars, sources = [], [], []
    for region in regions:
        keys, values, meta = _factor_data(region)
        dates = sorted(values)
        names.extend(f"{region}:{f}" if market == "BOTH" else f for f in keys)
        calendars.append({day: (prior, [values[day][f] for f in keys], values[day]["RF"])
                          for prior, day in zip(dates, dates[1:]) if day >= start})
        sources.extend(meta)
    if market != "BOTH":
        return names, calendars[0], sources
    br, us = calendars
    merged = {}
    for day, (prior, br_factors, rf) in br.items():
        if day not in us or us[day][0] != prior:
            continue
        earlier, later = rate_on(prior), rate_on(day)
        fx = later / earlier - 1 if earlier and later else None
        merged[day] = (prior, br_factors + us[day][1] + [fx], rf)
    return [*names, "USD/BRL"], merged, sources


def _returns(data, intervals):
    out = {}
    for ticker, series in data.items():
        index = dict(zip(series["dates"], series["tr"]))
        out[ticker] = {d: index[d] / index[p] - 1 - rf for d, (p, _, rf) in intervals.items()
                       if index.get(d) and index.get(p)}
    return out


def _market(ticker):
    from . import markets
    route = markets.route(ticker)
    return route.market if route else "BR"


def h_factor_risk(q):
    from . import quantdata, risk
    from .stats import since_for

    packs.require("analysis")
    panel = q.get("panel") == "1"
    if panel:
        packs.require("panel")
    market = (q.get("market") or "BOTH").upper()
    window = (q.get("window") or "3Y").upper()
    rolling = int(q.get("roll") or 126)
    if market not in ("BR", "US", "BOTH") or window not in ("1Y", "2Y", "3Y", "5Y") or not 30 <= rolling <= 504:
        raise ValueError("market ∈ BR, US, BOTH; window ∈ 1Y, 2Y, 3Y, 5Y; roll ∈ [30, 504]")
    holdings, excluded = risk._holdings()
    allowed = ("BR", "US") if market == "BOTH" else (market,)
    selected = [h for h in holdings if _market(h["ticker"]) in allowed]
    excluded = sorted(set(excluded + [h["ticker"] for h in holdings if h not in selected]))
    base = {"market": market, "window": window, "excluded": excluded, "currency": "USD" if market == "US" else "BRL"}
    if not selected:
        return {**base, "empty": True}
    data, errors, notes = quantdata.load(sorted({h["ticker"] for h in selected}), "LOCAL")
    rate_on = quantdata.ptax(int(window[0]) + 2) if market == "BOTH" else None
    if rate_on:
        for ticker, series in data.items():
            if series["currency"] == "USD":
                data[ticker] = quantdata.to_brl(series, rate_on)
    values = {}
    for holding in selected:
        ticker = holding["ticker"]
        series = data.get(ticker)
        if not series or not series["close"]:
            errors.setdefault(ticker, "sem preço / no price")
            continue
        if series["currency"] != base["currency"]:
            errors[ticker] = "moeda fora do modelo / currency outside model"
            continue
        if series["close"][-1] > 0:
            values[ticker] = values.get(ticker, 0) + series["close"][-1] * holding["qty"]
    total = sum(values.values())
    if not total:
        return {**base, "empty": True, "errors": errors}
    weights = {t: v / total for t, v in values.items()}
    factors, periods, sources = _factor_intervals(market, since_for(window), rate_on)
    complete = {d: (prior, x, rf) for d, (prior, x, rf) in periods.items()
                if rf is not None and all(f is not None for f in x)}
    asset_returns = _returns({t: data[t] for t in weights}, complete)
    days, x, y, coverage = [], [], [], []
    for day in sorted(complete):
        observed = [(weights[t], r[day]) for t, r in asset_returns.items() if day in r]
        cover = sum(w for w, _ in observed)
        if cover >= MIN_COVERAGE - 1e-9:
            days.append(day)
            x.append(complete[day][1])
            y.append(sum(w * r for w, r in observed) / cover)
            coverage.append(cover)
    if not coverage:
        return {**base, "empty": True, "errors": errors, "weights": weights}
    out = {**base, **portfolio_fit(days, factors, x, y, rolling), "sources": sources, "weights": weights,
           "coverage": {"min": min(coverage), "mean": sum(coverage) / len(coverage), "eligible_days": len(complete)},
           "errors": errors, "notes": notes}
    if panel:
        try:
            out["panel"] = panel_fits(days, factors, x, asset_returns)
        except (ValueError, ArithmeticError) as exc:
            out["panel"] = {}
            out["panel_error"] = str(exc)
    return out


ROUTES_GET = [(r"^/api/factor-risk$", h_factor_risk)]
