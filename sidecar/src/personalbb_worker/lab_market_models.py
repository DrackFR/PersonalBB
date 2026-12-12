"""Deterministic resampling and causal intraday volatility forecasts."""

from __future__ import annotations

from bisect import bisect_left, insort
from collections import defaultdict, deque
from datetime import timedelta
import math
import random
import statistics

from .lab_market_inputs import average, check_symbol, flag, integer, iso, label, num, quantile, records, when


def _kelly(sample, haircut, cap):
    """Empirical log-growth optimum with an adverse probability shift on wins vs losses."""
    wins = [x for x in sample if x > 0]
    losses = [x for x in sample if x < 0]
    if not wins or not losses:
        # No observed losses or no wins: no two-sided evidence for estimating size.
        return None
    risk_bound = min(cap, (1 - 1e-9) / -min(losses))
    p = max(0.0, len(wins) / (len(wins) + len(losses)) - haircut)

    def gradient(w):
        return (p * sum(x / (1 + w * x) for x in wins) / len(wins)
                + (1 - p) * sum(x / (1 + w * x) for x in losses) / len(losses))

    if gradient(0) <= 0:
        return 0.0
    if gradient(risk_bound) >= 0:
        return risk_bound
    lo, hi = 0.0, risk_bound
    for _ in range(26):
        mid = (lo + hi) / 2
        if gradient(mid) > 0:
            lo = mid
        else:
            hi = mid
    return lo


def _resample(rng, xs, block, n):
    sample = []
    while len(sample) < n:
        j = rng.randrange(len(xs))
        sample.extend(xs[(j + i) % len(xs)] for i in range(min(block, n - len(sample))))
    return sample


def _path(xs, exposure):
    wealth = high = 1.0
    drawdown = underwater = longest = 0
    for x in xs:
        wealth *= max(0, 1 + x * exposure)
        if not math.isfinite(wealth):
            raise ValueError("Crescimento fora do intervalo numérico. Reduza a exposição ou o horizonte.")
        if wealth >= high:
            high, underwater = wealth, 0
        else:
            underwater += 1
            longest = max(longest, underwater)
            drawdown = max(drawdown, 1 - wealth / high)
    return wealth - 1, drawdown, longest, underwater > 0


def sizing(data: dict) -> dict:
    seed = integer(data, "seed", 17, lo=0, hi=2**31 - 1)
    paths = integer(data, "paths", 200, lo=20, hi=3000)
    horizon = integer(data, "horizon", 63, hi=504)
    yearly = integer(data, "periods_per_year", 252, hi=100000)
    cap = num(data, "max_exposure", lo=0, hi=10)
    fixed = num(data, "fixed_exposure", lo=0, hi=cap)
    frac = num(data, "kelly_fraction", lo=0, hi=1)
    vol = num(data, "target_vol", positive=True, hi=10)
    xs, dates = [], []
    for r in records(data, "returns", limit=5000):
        if not flag(r, "out_of_sample"):
            raise ValueError("returns.out_of_sample: use somente resultados líquidos fora da amostra.")
        stamp = when(r)
        if dates and stamp <= dates[-1]:
            raise ValueError("returns.time: ordene os retornos por data, sem repetições.")
        dates.append(stamp)
        xs.append(num(r, "net_return", lo=-1, hi=1))
    if len(xs) < 10:
        raise ValueError("returns: forneça pelo menos dez retornos líquidos.")
    cases = records(data, "scenarios", limit=20)
    if len(cases) * paths * (len(xs) + horizon) > 1_200_000:
        raise ValueError("paths: escolha menos trajetórias, cenários ou períodos (cenários × trajetórias × "
                         "(retornos + horizonte) até 1,2 milhão).")
    output, estimates = [], []
    for i, sc in enumerate(cases, 1):
        block = integer(sc, "block", hi=len(xs))
        haircut = num(sc, "win_haircut", 0, lo=0, hi=1)
        tail = num(sc, "loss_factor", 1, lo=1, hi=10)
        rng = random.Random(seed)
        adjusted = [max(-1, x * tail) if x < 0 else x for x in xs]
        losses = [x for x in adjusted if x < 0]
        p = sum(x > 0 for x in adjusted) / max(1, sum(x != 0 for x in adjusted))
        # Keep tail and probability scenarios consistent for all three policies.
        # A uniform draw on each win moves haircut mass to draws from observed losses.
        flip = min(1, haircut / p) if p and losses else 0.0
        ceiling = cap / frac if frac else 0.0
        growth = _kelly(adjusted, haircut, ceiling)
        sim, kelly_dist, means = [], [], []
        for _ in range(paths):
            fit = _resample(rng, adjusted, block, len(xs))
            sample = _resample(rng, adjusted, block, horizon)
            k = _kelly(fit, haircut, ceiling)
            if k is not None:
                kelly_dist.append(k * frac)
            if flip:
                fit = [rng.choice(losses) if x > 0 and rng.random() < flip else x for x in fit]
                sample = [rng.choice(losses) if x > 0 and rng.random() < flip else x for x in sample]
            means.append(statistics.fmean(fit))
            sim.append(sample)
        # The log optimum is nonnegative. A lower bound of zero indicates fragile evidence.
        low = quantile(kelly_dist, .05) if kelly_dist else None
        high = quantile(kelly_dist, .95) if kelly_dist else None
        reasons = []
        if len(xs) < 30:
            reasons.append("menos de 30 retornos")
        if len(xs) // block < 5:
            reasons.append("menos de 5 blocos independentes")
        if growth is None:
            reasons.append("sem ganhos ou sem perdas observados")
        if len(kelly_dist) < .9 * paths:
            reasons.append("muitas reamostragens sem ganhos ou sem perdas")
        if low is None or low <= 0:
            reasons.append("fração p05 igual a zero")
        if quantile(means, .05) <= 0:
            reasons.append("intervalo de 90% da média inclui zero")
        edge = not reasons
        # Compute stressed second moments from the same scenario; use full-sample frequency
        # for the mass of exact zeros.
        winners = [x for x in adjusted if x > 0]
        nonzero = (len(winners) + len(losses)) / len(adjusted)
        win_prob = p * (1 - flip)
        mu = nonzero * (win_prob * (average(winners) or 0) + (1 - win_prob) * (average(losses) or 0))
        m2 = nonzero * (win_prob * (average([x*x for x in winners]) or 0)
                        + (1 - win_prob) * (average([x*x for x in losses]) or 0))
        annual = math.sqrt(max(0, m2 - mu * mu) * yearly)
        # Without evidence the point estimate is withheld: only its resampled distribution is shown.
        estimates.append({"case": i, "block": block, "win_haircut": haircut, "loss_factor": tail,
                          "bootstrap_mean_p05": quantile(means, .05), "bootstrap_mean_p95": quantile(means, .95),
                          "valid_kelly_paths": len(kelly_dist), "fraction_p05": low,
                          "fraction_p50": quantile(kelly_dist, .5) if kelly_dist else None, "fraction_p95": high,
                          "estimate": growth * frac if edge else None, "evidence": edge,
                          "reason": "; ".join(reasons) if reasons else "evidência suficiente"})
        kelly = growth * frac if edge else None
        for name, exposure in (("fixed", fixed), ("vol_target", min(cap, vol / annual) if annual else None),
                               ("fractional_kelly", kelly)):
            result = {"case": i, "policy": name, "exposure": exposure, "edge_supported": edge,
                      "status": "simulado" if exposure is not None else
                      "evidência insuficiente para dimensionar" if name == "fractional_kelly" else
                      "sem variância estimável"}
            if exposure is not None:
                performance = [_path(sample, exposure) for sample in sim]
                returns, dd, durations, unrecovered = zip(*performance)
                worst = sorted(returns)[:max(1, len(returns) // 20)]
                result.update(return_p05=quantile(returns, .05), return_p50=quantile(returns, .5),
                              return_cvar05=sum(worst) / len(worst),
                              return_p95=quantile(returns, .95), drawdown_p95=quantile(dd, .95),
                              worst_loss=max(0, -min(returns)), ruin_rate=sum(r <= -1 for r in returns) / paths,
                              underwater_periods_p95=quantile(durations, .95),
                              not_recovered_at_horizon=sum(unrecovered) / paths)
            output.append(result)
    supported = all(x["evidence"] for x in estimates)
    return {"sample_size": len(xs), "paths": paths, "seed": seed, "horizon": horizon,
            "all_supported": supported,
            "verdict": "evidência suficiente em todos os cenários" if supported else
                       "evidência insuficiente para dimensionar em pelo menos um cenário",
            "comparisons": output, "uncertainty": estimates,
            "interpretation": "Kelly fracionado só recebe tamanho quando a média reamostrada e a fração p05 ficam "
                              "acima de zero com amostra e blocos suficientes; senão o número é omitido e reason "
                              "explica. fraction_p05 a p95 mostram a sensibilidade da fração à reamostragem. "
                              "Exposições respeitam max_exposure. drawdown_p95, underwater_periods_p95 e "
                              "return_cvar05 medem queda, recuperação e perdas extremas no horizonte.",
            "notice": ("Evidência insuficiente para dimensionar em pelo menos um cenário. "
                       if not supported else "")
                      + "Simulações de exposição constante, sem recomendação. O tempo submerso inclui episódios "
                        "ainda abertos no horizonte. Intervalos empíricos de reamostragem circular por blocos."}


def _filter(state, rng, phi, sigma, centre, obs):
    """Bootstrap particle filter under log-variance AR(1) and normal zero-mean returns.

    state is the resampled posterior at t-1. First predict, then assimilate ONLY obs_t.
    Stable log weights and a single systematically spaced resampling pass.
    """
    particles = [centre + phi * (x - centre) + rng.gauss(0, sigma) for x in state]
    weights = [-.5 * (x + obs * obs * math.exp(-x)) for x in particles]
    peak = max(weights)
    prob = [math.exp(x - peak) for x in weights]
    stride = sum(prob) / len(prob)
    offset = rng.random() * stride
    j, mass, out = 0, prob[0], []
    for i in range(len(prob)):
        while offset + i * stride > mass and j + 1 < len(prob):
            j += 1
            mass += prob[j]
        out.append(particles[j])
    return out


def _slot(t):
    return (t.hour, t.minute)


def volatility(data: dict) -> dict:
    from . import garch

    seed = integer(data, "seed", 23, lo=0, hi=2**31 - 1)
    train = integer(data, "train", lo=12, hi=5000)
    horizon = integer(data, "horizon", 1, hi=24)
    lookback = integer(data, "window", 20, lo=2, hi=1000)
    particles = integer(data, "particles", 128, lo=32, hi=1000)
    interval = timedelta(minutes=integer(data, "interval_minutes", 5, hi=720))
    phi = num(data, "persistence", .95, lo=0, hi=.999)
    sigma = num(data, "vol_of_vol", .24, positive=True, hi=1.0)
    skip_opening = flag(data, "skip_opening", True)
    ts, ret, sessions = [], [], []
    stale = opening = 0
    prev = None
    for row in records(data, "bars", limit=6000):
        check_symbol(data, row)
        t = when(row)
        if prev is not None and t <= prev:
            raise ValueError("bars.time: as barras devem ser crescentes e únicas.")
        prev = t
        if flag(row, "stale"):
            stale += 1
            continue
        if skip_opening and flag(row, "opening"):
            opening += 1
            continue
        ts.append(t)
        ret.append(num(row, "log_return", lo=-2, hi=2))
        sessions.append(label(row, "session", t.date().isoformat()))
    if len(ret) <= train:
        raise ValueError("train: a janela inicial requer pelo menos uma barra útil posterior para avaliação.")
    if len(ret) * particles * (1 + horizon) > 3_000_000:
        raise ValueError("particles: reduza partículas, barras ou horizonte (barras × partículas × "
                         "(1 + horizonte) até 3 milhões).")
    base = sum(x*x for x in ret[:train]) / train
    if base < 1e-16:
        raise ValueError("bars: a amostra inicial não tem variação suficiente.")
    # Only training observations define the intraday seasonal scale. Shrink each slot
    # toward the pooled variance by five pseudo-observations, including unseen slots.
    slots = defaultdict(list)
    for t, r in zip(ts[:train], ret[:train]):
        slots[_slot(t)].append(r*r)
    season = {k: (sum(v) / base + 5) / (len(v) + 5) for k, v in slots.items()}
    x = [v / math.sqrt(season.get(_slot(t), 1.0)) for t, v in zip(ts, ret)]
    var = sum(z*z for z in x[:train]) / train
    method = "fixed_variance_target"
    alpha, beta, omega, mu = .08, .9, var * .02, 0.0
    if train >= garch.MIN_RETURNS and statistics.pvariance(x[:train]) > 1e-15:
        try:
            params = garch.fit(x[:train])
            fitted = tuple(params[k] for k in ("alpha", "beta", "omega", "mu"))
            if all(math.isfinite(v) for v in fitted) and fitted[0] + fitted[1] < 1 and fitted[2] > 0:
                alpha, beta, omega, mu = fitted
                method = params["method"]
            else:
                method = "fixed_variance_target (estimativa instável)"
        except (ValueError, ArithmeticError):
            method = "fixed_variance_target (estimação falhou)"
    else:
        method = f"fixed_variance_target (menos de {garch.MIN_RETURNS} barras de treino)"
    rng = random.Random(seed)
    # Choose the AR(1) log centre so the stationary mean of exp(state) equals var.
    # Reject an implied stationary log variance that is too wide to filter reliably.
    stat = sigma*sigma / (1 - phi*phi)
    if stat > 30:
        raise ValueError("persistence: persistência e vol_of_vol implicam variância latente excessiva.")
    centre = math.log(var) - .5 * stat
    state = [rng.gauss(centre, math.sqrt(stat)) for _ in range(particles)]
    g = var
    models = ("SV", "GARCH", "rolling")
    squares = [0.0]
    for z in x:
        squares.append(squares[-1] + z*z)
    filtered, forecasts, scores, rolling = [], [], [], []
    # Intervals are calibrated on *matured* forecast errors only: a sorted window of the last
    # `lookback` realised/forecast ratios per model, updated when a target matures.
    ratio_window = {k: deque() for k in models}
    ratio_sorted = {k: [] for k in models}
    recent = {k: deque() for k in models}
    pending = defaultdict(list)
    grouped = defaultdict(list)
    for i, (t, r) in enumerate(zip(ts, x)):
        # Everything below for bar i uses observations up to i only. pending targets maturing at i
        # are scored with returns start+1..i, all known at i.
        state = _filter(state, rng, phi, sigma, centre, r)
        g = omega + alpha * (r - mu)**2 + beta * g
        if i + 1 < train:
            continue
        for j in pending.pop(i, ()):
            row = forecasts[j]
            start = i - horizon
            if sessions[start] != sessions[i] or t - ts[start] != horizon * interval or any(
                ts[k] - ts[k-1] != interval or sessions[k] != sessions[start] for k in range(start+1, i+1)
            ):
                row["status"] = "gap_or_session"
                continue
            actual = sum(z*z for z in ret[start+1:i+1])
            qlike = math.log(row["variance"]) + actual / row["variance"]
            covered = row["low"] <= actual <= row["high"] if row["low"] is not None else None
            row.update(status="scored", realized=actual, qlike=qlike, covered=covered)
            model = row["model"]
            ratio = actual / row["variance"]
            ratio_window[model].append(ratio)
            insort(ratio_sorted[model], ratio)
            if len(ratio_window[model]) > lookback:
                old = ratio_window[model].popleft()
                del ratio_sorted[model][bisect_left(ratio_sorted[model], old)]
            recent[model].append(row)
            if len(recent[model]) > lookback:
                recent[model].popleft()
            grouped[(model, row["regime"])].append(row)
            grouped[(model, "all")].append(row)
        posterior = sorted(math.exp(y) for y in state)
        h = sum(posterior) / particles
        regime = "high" if h > var else "low"
        filtered.append({"time": iso(t), "filtered_variance": h,
                         "p05": quantile(posterior, .05, presorted=True),
                         "p95": quantile(posterior, .95, presorted=True), "regime": regime})
        n = min(lookback, i + 1)
        rv = (squares[i+1] - squares[i+1-n]) / n
        ahead = dict.fromkeys(models, 0.0)
        g_next = g
        for step in range(1, horizon + 1):
            scale = season.get(_slot(t + step * interval), 1.0)
            a = phi**step
            shift = centre * (1 - a) + .5 * stat * (1 - a*a)
            predicted = sum(math.exp(shift + a * y) for y in state) / particles
            ahead["SV"] += predicted * scale
            ahead["GARCH"] += (g_next + mu * mu) * scale
            ahead["rolling"] += rv * scale
            g_next = omega + (alpha + beta) * g_next
        for model, v in ahead.items():
            v = max(v, var * 1e-8)
            past = ratio_sorted[model]
            ready = len(past) >= 10
            pending[i+horizon].append(len(forecasts))
            forecasts.append({"time": iso(t), "target": iso(t + horizon * interval), "model": model,
                              "regime": regime, "variance": v,
                              "low": v * quantile(past, .05, presorted=True) if ready else None,
                              "high": v * quantile(past, .95, presorted=True) if ready else None,
                              "status": "pending"})
        line = {"time": iso(t), "n": len(recent["rolling"])}
        for model in models:
            gl = recent[model]
            covered = [v["covered"] for v in gl if v["covered"] is not None]
            line[f"qlike_{model}"] = average([v["qlike"] for v in gl])
            line[f"coverage_{model}"] = average(covered)
        for model in ("SV", "GARCH"):
            q, b = line[f"qlike_{model}"], line["qlike_rolling"]
            line[f"{model}_minus_baseline"] = q - b if q is not None and b is not None else None
        rolling.append(line)
    baseline = {regime: average([v["qlike"] for v in gl]) for (model, regime), gl in grouped.items()
                if model == "rolling"}
    for (model, regime), gl in sorted(grouped.items()):
        if gl:
            hits = [v["covered"] for v in gl if v["covered"] is not None]
            q = average([v["qlike"] for v in gl])
            scores.append({"model": model, "horizon": horizon, "regime": regime, "n": len(gl),
                           "qlike": q, "qlike_minus_baseline": q - baseline[regime] if regime in baseline else None,
                           "coverage": average(hits), "interval_n": len(hits)})
    return {"train_end": iso(ts[train-1]), "dropped": stale + opening, "dropped_stale": stale,
            "dropped_opening": opening, "horizon": horizon,
            "garch_method": method, "garch_alpha": alpha, "garch_beta": beta, "garch_omega": omega,
            "scored_targets": len(grouped.get(("rolling", "all"), ())),
            "scores": scores, "filtered": filtered, "forecasts": forecasts, "rolling": rolling,
            "interpretation": "SV é o filtro de partículas; GARCH e a média móvel (rolling) são as referências. "
                              "Cada previsão usa só barras até o seu horário, e a sazonalidade e os parâmetros vêm "
                              "apenas do treino. qlike_minus_baseline negativo indica erro menor que a média móvel. "
                              "Cobertura é a fração do realizado dentro do intervalo empírico de 90%. p05 e p95 do "
                              "filtro mostram a incerteza do estado.",
            "notice": "Variância em retornos logarítmicos decimais ao quadrado. QLIKE = log(previsão) + "
                      "realizada/previsão. Menor é melhor. Intervalos empíricos de 90% exigem 10 alvos vencidos. "
                      "Só são pontuadas janelas contínuas da mesma sessão. Um horizonte por execução. "
                      "Não há teste de significância."}
