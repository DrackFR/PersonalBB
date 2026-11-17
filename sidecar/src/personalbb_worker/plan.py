"""PLAN: goals and retirement planning by Monte Carlo, in real (today's money) and nominal terms.

Plan (all money in today's BRL, monthly steps, flows at the end of each month):
  - initial wealth W0: typed, or the LEDGER portfolio's current value (PERF's valuation: positions × last close + cash);
  - contributions C per month until retirement, growing in real terms by `cgrowth` % a year (stepped once a year);
  - from retirement, a constant real withdrawal D per month (the income target) until the horizon end;
  - targets: real wealth T at retirement (or at the horizon when retirement is beyond it) and/or the income D.
Return model (real monthly returns = (1 + nominal) ÷ (1 + IPCA of the same month) − 1):
  - LEDGER: the LEDGER portfolio's own monthly time-weighted returns (PERF's TWR index, month ends);
  - MIX: a mix of CDI (BCB SGS 12 compounded), IBOV (^BVSP, total return), IMAB (IMAB11 ETF — the IMA-B proxy, history
    only since its listing), USD (PTAX, SGS 1 — dollar cash, no interest) or any security id, rebalanced monthly;
  - PARAM: typed real return and volatility (% a year): lognormal iid months, E[annual growth] = 1 + return.
  LEDGER and MIX draw circular blocks of `block` consecutive months (default 12) from the joint history — returns and
  IPCA of the same months, so their correlation and short-run momentum/mean reversion survive the resampling.
Inflation (for the nominal view only; real wealth never depends on it): FOCUS = the BCB Focus median IPCA for each
calendar year (the last survey year carried forward, deterministic), IPCA = the historical months drawn with the
returns (or independent blocks of IPCA under PARAM), FIXED = a typed rate.
Outputs: percentile fan (5/25/50/75/95) by year in real and nominal terms; probability of success (every target met:
wealth at retirement ≥ T; never running out of money while withdrawing D); safe withdrawal rate = the constant real
withdrawal, as % a year of the wealth at retirement, that lasts until the horizon in 50/90/95 % of paths
(per path 12 ÷ Σ_j 1/G_j, G_j = real growth over the first j months of retirement — independent of the amount);
sustainable real income; the monthly contribution that meets the targets in 80/90 % of paths (exact: wealth at
retirement is linear in C on each path); years to reach T; sequence-of-returns risk (safe withdrawal rate and success
for the paths in the worst and best quartile of real return over the first 5 years of retirement); a sensitivity
grid of success (or median wealth) for contribution × a shift of the real return. Same seed, same answer.
Not modelled: taxes (IR on gains and on withdrawals from PGBL/VGBL, come-cotas), fees beyond what the history embeds,
longevity risk (the horizon is fixed), changes of plan along the way, a pension/INSS income.
"""

import math
import random
from datetime import date

from .namedcases import NamedCases

SCHEMA = 1
MODELS = ("LEDGER", "MIX", "PARAM")
INFLS = ("FOCUS", "IPCA", "FIXED")
MIX_IDS = {"CDI": "CDI (BCB SGS 12)", "IBOV": "Ibovespa (^BVSP, retorno total)",
           "IMAB": "IMA-B (proxy: ETF IMAB11)", "USD": "Dólar (PTAX venda, SGS 1)"}
DEFAULT_MIX = "CDI:50,IBOV:35,USD:15"
PCTS = (5, 25, 50, 75, 95)
SHIFTS = (-0.02, -0.01, 0.0, 0.01, 0.02)
DEFAULT_PATHS, MAX_PATHS, SENS_PATHS = 2000, 10000, 1000
MAX_YEARS = 80
SEQ_MONTHS = 60
MIN_SAMPLE = 24
CAVEATS = [
    "Impostos não modelados: IR sobre ganhos (15–22,5% renda fixa, 15% ações), come-cotas e IR nos resgates/retiradas "
    "(PGBL tributa o valor total; VGBL só o rendimento) reduzem o patrimônio e a renda líquida.",
    "Valores em reais de hoje (reais): o aporte cresce pela taxa real informada; a renda é constante em termos reais.",
    "O passado não garante o futuro: a reamostragem só repete combinações de meses já vistos na amostra.",
    "Horizonte fixo (sem risco de longevidade), sem INSS/previdência, sem mudanças de plano no caminho.",
]

cases = NamedCases("plan_case", SCHEMA, r"^[^\x00-\x1f]{1,60}$", "1–60 caracteres")


# ---------------------------------------------------------------- small helpers

def _f(body: dict, key: str, default, lo=None, hi=None, label=None):
    raw = body.get(key)
    if raw in (None, ""):
        return default
    try:
        x = float(str(raw).replace(",", ".").replace("%", "").strip())
    except ValueError:
        raise ValueError(f"{label or key}: número inválido ({raw}) / {label or key}: invalid number ({raw})")
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{label or key}: fora do intervalo {lo}–{hi} / {label or key}: out of range {lo}–{hi}")
    return x


def pct(sorted_x: list[float], q: float) -> float | None:
    """Linear-interpolated quantile of an ascending list, q in [0, 1]."""
    if not sorted_x:
        return None
    k = (len(sorted_x) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    a, b = sorted_x[lo], sorted_x[hi]
    if a == b or lo == hi:
        return a
    return a + (b - a) * (k - lo)


def month_returns(dates: list[str], values: list[float | None], until: str | None = None) -> dict[str, float]:
    """{YYYY-MM: return} from the last value of each month over the previous month's last value; months ≥ `until`
    (the current, incomplete month) dropped."""
    last: dict[str, float] = {}
    for d, v in zip(dates, values):
        if v:
            last[d[:7]] = v
    ks = sorted(k for k in last if until is None or k < until)
    return {k: last[k] / last[p] - 1 for p, k in zip(ks, ks[1:])}


def add_months(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) - 1 + n
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


# ---------------------------------------------------------------- samplers

class Sampler:
    """Monthly real growth factors and inflation for one path.
    kind BOOT: circular blocks of the joint (real, ipca) history; PARAM: lognormal real returns.
    infl_path (monthly rates, deterministic) replaces the drawn IPCA when given (FOCUS / FIXED)."""

    def __init__(self, kind: str, real: list[float] | None = None, ipca: list[float] | None = None, block: int = 12,
                 mu: float = 0.0, vol: float = 0.0, infl_path: list[float] | None = None):
        self.kind, self.real, self.ipca, self.block = kind, real or [], ipca or [], max(1, int(block))
        self.infl_path = infl_path
        self.m = math.log(1 + mu) / 12 - (vol / math.sqrt(12)) ** 2 / 2
        self.s = vol / math.sqrt(12)
        if kind == "BOOT" and not self.real:
            raise ValueError("amostra histórica vazia / empty historical sample")

    def _blocks(self, rng: random.Random, n: int, size: int) -> list[int]:
        out: list[int] = []
        while len(out) < n:
            k = rng.randrange(size)
            out.extend((k + j) % size for j in range(self.block))
        return out[:n]

    def path(self, rng: random.Random, M: int) -> tuple[list[float], list[float]]:
        if self.kind == "BOOT":
            idx = self._blocks(rng, M, len(self.real))
            g = [1 + self.real[k] for k in idx]
            infl = self.infl_path if self.infl_path is not None else [self.ipca[k] for k in idx]
        else:
            g = [math.exp(rng.gauss(self.m, self.s)) if self.s else math.exp(self.m) for _ in range(M)]
            if self.infl_path is not None:
                infl = self.infl_path
            else:
                infl = [self.ipca[k] for k in self._blocks(rng, M, len(self.ipca))]
        return g, infl


# ---------------------------------------------------------------- the simulation (pure)

def simulate(p: dict, sampler: Sampler) -> dict:
    """p: W0, C (monthly), cg (real growth a year, decimal), D (monthly real income), T (real target), Rm (months to
    retirement, ≤ M), M (months, multiple of 12), N (paths), seed. Returns the result body (see module doc)."""
    W0, C, cg, D, T = p["W0"], p["C"], p["cg"], p["D"], p["T"]
    M, N = int(p["M"]), int(p["N"])
    Rm = min(int(p["Rm"]), M)
    K = M - Rm
    years = M // 12
    rng = random.Random(p.get("seed", 1))
    steps = [(1 + cg) ** (m // 12) for m in range(Rm)]
    flows = [C * s for s in steps]
    seq_n = min(SEQ_MONTHS, K)
    ns = min(N, SENS_PATHS)
    fk = [(1 + d) ** (1 / 12) for d in SHIFTS]
    real_y = [[0.0] * N for _ in range(years + 1)]
    nom_y = [[0.0] * N for _ in range(years + 1)]
    A, B, S, PR, SEQ = [0.0] * N, [0.0] * N, [0.0] * N, [1.0] * N, [1.0] * N
    hit: list[float] = [math.inf] * N
    ruin: list[float] = [math.inf] * N
    sA = [[0.0] * ns for _ in SHIFTS]
    sB = [[0.0] * ns for _ in SHIFTS]
    sS = [[0.0] * ns for _ in SHIFTS]
    for i in range(N):
        g, infl = sampler.path(rng, M)
        W, P, a, b, G, Ssum = W0, 1.0, W0, 0.0, 1.0, 0.0
        real_y[0][i] = nom_y[0][i] = W0
        if T > 0 and W0 >= T:
            hit[i] = 0
        sens = i < ns
        if sens:
            kb = [0.0] * len(SHIFTS)
            kG = [1.0] * len(SHIFTS)
            kS = [0.0] * len(SHIFTS)
        for m in range(M):
            gm = g[m]
            if m < Rm:
                W = W * gm + flows[m]
                a *= gm
                b = b * gm + steps[m]
                if sens:
                    for k, f in enumerate(fk):
                        kb[k] = kb[k] * gm * f + steps[m]
            else:
                G *= gm
                Ssum += 1 / G
                if m - Rm + 1 == seq_n:
                    SEQ[i] = G
                if W > 0:
                    W = W * gm - D
                    if W <= 0:
                        W, ruin[i] = 0.0, m + 1
                if sens:
                    for k, f in enumerate(fk):
                        kG[k] *= gm * f
                        kS[k] += 1 / kG[k]
            P *= 1 + infl[m]
            if m + 1 == Rm:
                PR[i] = P
            if hit[i] == math.inf and T > 0 and W >= T:
                hit[i] = m + 1
            if (m + 1) % 12 == 0:
                y = (m + 1) // 12
                real_y[y][i] = W
                nom_y[y][i] = W * P
        A[i], B[i], S[i] = a, b, Ssum
        if sens:
            for k, f in enumerate(fk):
                sA[k][i] = a * f ** Rm
                sB[k][i] = kb[k]
                sS[k][i] = kS[k]

    WR = [A[i] + C * B[i] for i in range(N)]
    has_T, has_D = T > 0, D > 0 and K > 0

    def ok(wr: float, s: float) -> bool:
        return (not has_T or wr >= T - 1e-9) and (not has_D or wr >= D * s - 1e-9)

    succ = [ok(WR[i], S[i]) for i in range(N)] if (has_T or has_D) else None
    out: dict = {"paths": N, "months": M, "retire_month": Rm, "years": list(range(years + 1))}
    out["fan_real"] = {f"p{q}": [pct(sorted(row), q / 100) for row in real_y] for q in PCTS}
    out["fan_nominal"] = {f"p{q}": [pct(sorted(row), q / 100) for row in nom_y] for q in PCTS}
    wr_s = sorted(WR)
    out["at_retirement"] = {f"p{q}": pct(wr_s, q / 100) for q in PCTS}
    out["at_retirement_nominal_p50"] = pct(sorted(WR[i] * PR[i] for i in range(N)), 0.5)
    out["price_index_p50"] = {"retire": pct(sorted(PR), 0.5), "end": pct(sorted(nom_y[-1][i] / real_y[-1][i]
                                                                                for i in range(N) if real_y[-1][i] > 0), 0.5)}
    out["success"] = sum(succ) / N if succ is not None else None
    out["success_wealth"] = sum(1 for w in WR if w >= T - 1e-9) / N if has_T else None
    out["success_income"] = sum(1 for i in range(N) if WR[i] >= D * S[i] - 1e-9) / N if has_D else None
    out["ruin_prob"] = sum(1 for r in ruin if r < math.inf) / N if has_D else None
    ruined = sorted(r for r in ruin if r < math.inf)
    out["ruin_month_p50"] = pct(ruined, 0.5) if ruined else None
    out["end_real"] = {f"p{q}": out["fan_real"][f"p{q}"][-1] for q in PCTS}

    # required monthly contribution (wealth at retirement is linear in C on each path)
    req = {"p80": None, "p90": None}
    if Rm > 0 and (has_T or has_D):
        need = []
        for i in range(N):
            x = -math.inf
            if has_T:
                x = max(x, (T - A[i]) / B[i])
            if has_D:
                x = max(x, (D * S[i] - A[i]) / B[i])
            need.append(x)
        need.sort()
        for q in (80, 90):
            v = need[max(0, math.ceil(q / 100 * N) - 1)]
            req[f"p{q}"] = max(0.0, v)
    out["required_contribution"] = req

    # safe withdrawal rate and sustainable income
    if K > 0:
        rates = sorted(12 / s for s in S)
        out["swr"] = {"p50": pct(rates, 0.5), "p90": pct(rates, 0.10), "p95": pct(rates, 0.05)}
        inc = sorted(WR[i] / S[i] for i in range(N))
        out["income_sustainable"] = {"p50": pct(inc, 0.5), "p90": pct(inc, 0.10), "p95": pct(inc, 0.05)}
    else:
        out["swr"] = out["income_sustainable"] = None

    # years to the wealth target
    if has_T:
        hs = sorted(hit)
        yrs = {}
        for q in (25, 50, 75):
            v = hs[min(N - 1, (q * N) // 100)]
            yrs[f"p{q}"] = v / 12 if v < math.inf else None
        out["years_to_target"] = {"prob": sum(1 for h in hit if h < math.inf) / N, **yrs}
    else:
        out["years_to_target"] = None

    # sequence-of-returns risk: paths by real return over the first years of retirement
    if K >= 12 and N >= 8:
        order = sorted(range(N), key=lambda i: SEQ[i])
        q = N // 4
        groups = {"bottom": order[:q], "top": order[-q:]}
        seq = {"months": seq_n}
        for name, ix in groups.items():
            seq[name] = {"real_return": pct(sorted(SEQ[i] for i in ix), 0.5) - 1,
                         "swr_p50": pct(sorted(12 / S[i] for i in ix), 0.5),
                         "success": (sum(1 for i in ix if succ[i]) / len(ix)) if succ is not None else None}
        out["sequence"] = seq
    else:
        out["sequence"] = None

    # sensitivity: contribution × real-return shift
    levels = [round(C * x, 2) for x in (0.5, 0.75, 1.0, 1.25, 1.5)] if C > 0 else [0.0, 500.0, 1000.0, 2000.0, 5000.0]
    grid = []
    metric = "success" if (has_T or has_D) else "median_wealth"
    for c in levels:
        row = []
        for k in range(len(SHIFTS)):
            wr = [sA[k][i] + c * sB[k][i] for i in range(ns)]
            if metric == "success":
                row.append(sum(1 for i in range(ns) if ok(wr[i], sS[k][i])) / ns)
            else:
                row.append(pct(sorted(wr), 0.5))
        grid.append(row)
    out["sensitivity"] = {"metric": metric, "contribs": levels, "shifts": list(SHIFTS), "grid": grid, "paths": ns}
    return out


# ---------------------------------------------------------------- data (network; tests inject their own samplers)

def _ipca_monthly() -> dict[str, float]:
    from .sources import bcb
    return {o["date"][:7]: o["value"] / 100 for o in bcb.series("433", 30)["obs"] if o["value"] is not None}


def _cdi_monthly(since: str) -> dict[str, float]:
    from . import quantdata
    acc: dict[str, float] = {}
    for d, r in sorted(quantdata.cdi_rates(f"{since}-01").items()):
        acc[d[:7]] = acc.get(d[:7], 1.0) * (1 + r)
    return {k: v - 1 for k, v in acc.items()}


def _asset_monthly(key: str, since: str, until: str) -> dict[str, float]:
    from . import quantdata
    from .sources import bcb
    if key == "CDI":
        return {k: v for k, v in _cdi_monthly(since).items() if k < until}
    if key == "USD":
        obs = [o for o in bcb.series("1", max(1, date.today().year - int(since[:4]) + 1))["obs"] if o["value"]]
        return month_returns([o["date"] for o in obs], [o["value"] for o in obs], until)
    sid = {"IBOV": "^BVSP", "IMAB": "IMAB11"}.get(key, key)
    data, errors, _ = quantdata.load([sid], "BRL")
    if sid not in data:
        raise LookupError(f"{key}: {errors.get(sid, 'sem histórico')} / {key}: {errors.get(sid, 'no history')}")
    s = data[sid]
    return month_returns(s["dates"], s["tr"], until)


def history(model: str, mix: dict[str, float], since: str) -> dict:
    """Joint monthly sample {months, nominal, ipca, label, notes} for LEDGER or MIX."""
    until = date.today().isoformat()[:7]
    ipca = _ipca_monthly()
    notes: list[str] = []
    if model == "LEDGER":
        from . import performance
        d = performance.h_perf({"period": "ALL"})
        if d.get("empty"):
            raise LookupError("LEDGER vazio: registre operações ou use o modelo MIX/PARAM / LEDGER is empty: record trades or use the MIX/PARAM model")
        series = month_returns(d["dates"], d["port"], until)
        label = "Carteira do LEDGER (TWR mensal)"
        if d.get("excluded"):
            notes.append(f"fora do TWR (outra moeda): {', '.join(d['excluded'])}")
        months = sorted(k for k in series if k in ipca and k >= since)
        nominal = [series[k] for k in months]
    else:
        parts = {k: _asset_monthly(k, since, until) for k, w in mix.items() if w > 0}
        months = sorted(k for k in set.intersection(*(set(s) for s in parts.values()), set(ipca)) if k >= since)
        nominal = [sum(w * parts[k][m] for k, w in mix.items() if w > 0) for m in months]
        label = " + ".join(f"{k} {w:.0%}" for k, w in mix.items() if w > 0)
        first = {k: min(s) for k, s in parts.items() if s}
        late = [k for k, f in first.items() if f > since and f == max(first.values())]
        if months and late:
            notes.append(f"amostra começa em {months[0]} (início do histórico de {', '.join(late)})")
        notes.append("carteira rebalanceada todo mês para os pesos")
    if len(months) < MIN_SAMPLE:
        short = short_en = ""
        if model != "LEDGER":
            lens = {k: len(s) for k, s in parts.items()}
            k = min(lens, key=lens.get)
            short = f"; {k} tem só {lens[k]} meses de histórico" if lens[k] < MIN_SAMPLE + 12 else ""
            short_en = f"; {k} has only {lens[k]} months of history" if lens[k] < MIN_SAMPLE + 12 else ""
        raise LookupError(f"amostra histórica curta demais ({len(months)} meses; mínimo {MIN_SAMPLE}{short}) — "
                          "tire esse ativo do mix, use outro modelo de retorno ou um início mais antigo"
                          f" / historical sample too short ({len(months)} months; minimum {MIN_SAMPLE}{short_en}) — "
                          "drop that asset from the mix, use another return model or an earlier start")
    if len(months) < 60:
        notes.append(f"amostra curta ({len(months)} meses): poucos ciclos de mercado representados")
    return {"months": months, "nominal": nominal, "ipca": [ipca[m] for m in months], "label": label, "notes": notes}


def focus_path(M: int, start_ym: str) -> tuple[list[float], dict[str, float]]:
    """Monthly inflation from the Focus median IPCA per calendar year (last year carried forward)."""
    from . import focus
    d = focus.h_summary({})
    row = next((r for r in d["rows"] if r["key"] == "IPCA"), None)
    by_year = {y: c["now"] for y, c in (row or {}).get("cells", {}).items() if c.get("now") is not None}
    if not by_year:
        raise LookupError("Focus sem expectativa de IPCA / Focus has no IPCA expectation")
    last = max(by_year)
    path = []
    for m in range(M):
        y = add_months(start_ym, m + 1)[:4]
        r = by_year.get(y, by_year[last] if y > last else by_year[min(by_year)])
        path.append((1 + r / 100) ** (1 / 12) - 1)
    return path, {y: v / 100 for y, v in sorted(by_year.items())}


# ---------------------------------------------------------------- inputs

def parse(body: dict) -> dict:
    """Validated plan inputs (percent fields in % a.a.)."""
    model = str(body.get("model") or "MIX").upper()
    if model not in MODELS:
        raise ValueError(f"model ∈ {list(MODELS)}")
    infl = str(body.get("infl") or "FOCUS").upper()
    if infl not in INFLS:
        raise ValueError(f"infl ∈ {list(INFLS)}")
    age = _f(body, "age", None, 0, 110, "idade")
    if age is not None:
        retire_age = _f(body, "retire_age", 65, 0, 120, "idade de aposentadoria")
        end_age = _f(body, "end_age", 95, 1, 130, "idade final")
        if end_age <= age:
            raise ValueError("idade final deve ser maior que a idade atual / final age must be greater than current age")
        years = int(round(end_age - age))
        retire_in = max(0.0, retire_age - age)
    else:
        years = int(_f(body, "years", 40, 1, MAX_YEARS, "horizonte (anos)"))
        retire_in = _f(body, "retire_in", min(25, years), 0, MAX_YEARS, "anos até a aposentadoria")
    if not 1 <= years <= MAX_YEARS:
        raise ValueError(f"horizonte entre 1 e {MAX_YEARS} anos / horizon between 1 and {MAX_YEARS} years")
    wealth = _f(body, "wealth", None, 0, 1e12, "patrimônio")
    src = str(body.get("wealth_src") or ("TYPED" if wealth is not None else "LEDGER")).upper()
    if src not in ("TYPED", "LEDGER"):
        raise ValueError("wealth_src ∈ TYPED, LEDGER")
    mix_raw = str(body.get("mix") or DEFAULT_MIX)
    from .backtest import parse_weights
    mix = parse_weights(mix_raw) if model == "MIX" else {}
    for k in mix:
        if k.endswith(".CIX") or k.startswith("CIX:"):
            raise ValueError("índices CIX não entram no PLAN (use os membros) / CIX indices cannot be used in PLAN (use the members)")
    return {
        "model": model, "infl": infl, "age": age, "years": years, "retire_in": retire_in,
        "wealth": wealth, "wealth_src": src, "mix": mix,
        "contrib": _f(body, "contrib", 0.0, 0, 1e9, "aporte mensal"),
        "cgrowth": _f(body, "cgrowth", 0.0, -20, 20, "crescimento real do aporte") / 100,
        "income": _f(body, "income", 0.0, 0, 1e9, "renda mensal"),
        "target": _f(body, "target", 0.0, 0, 1e12, "patrimônio-alvo"),
        "mu": _f(body, "mu", 4.0, -50, 50, "retorno real") / 100,
        "vol": _f(body, "vol", 10.0, 0, 150, "volatilidade") / 100,
        "infl_rate": _f(body, "infl_rate", 4.0, -5, 100, "inflação") / 100,
        "since": int(_f(body, "since", 2003, 1995, date.today().year - 2, "início da amostra")),
        "block": int(_f(body, "block", 12, 1, 60, "bloco (meses)")),
        "paths": int(_f(body, "paths", DEFAULT_PATHS, 100, MAX_PATHS, "trajetórias")),
        "seed": int(_f(body, "seed", 1, 0, 2 ** 31, "semente")),
    }


def run(body: dict) -> dict:
    x = parse(body)
    notes: list[str] = []
    M = x["years"] * 12
    Rm = min(M, int(round(x["retire_in"] * 12)))
    W0 = x["wealth"] or 0.0
    if x["wealth_src"] == "LEDGER":
        from . import performance
        d = performance.h_perf({"period": "ALL"})
        if d.get("empty"):
            raise LookupError("LEDGER vazio: informe o patrimônio inicial / LEDGER is empty: provide the initial wealth")
        W0 = float(d["value"] or 0.0)
        notes.append(f"patrimônio inicial = valor da carteira no LEDGER (modo {d.get('mode')})")
    since = f"{x['since']:04d}-01"
    start_ym = date.today().isoformat()[:7]
    hist, model_info = None, {}
    if x["model"] in ("LEDGER", "MIX"):
        hist = history(x["model"], x["mix"], since)
        notes += hist["notes"]
        real = [(1 + r) / (1 + i) - 1 for r, i in zip(hist["nominal"], hist["ipca"])]
        n = len(real)
        gm = math.exp(sum(math.log(1 + r) for r in real) / n)
        mean = sum(real) / n
        sd = math.sqrt(sum((r - mean) ** 2 for r in real) / (n - 1)) if n > 1 else 0.0
        nom_g = math.exp(sum(math.log(1 + r) for r in hist["nominal"]) / n)
        ipca_g = math.exp(sum(math.log(1 + r) for r in hist["ipca"]) / n)
        model_info = {"label": hist["label"], "sample": {"start": hist["months"][0], "end": hist["months"][-1], "months": n},
                      "real_return": gm ** 12 - 1, "real_vol": sd * math.sqrt(12), "nominal_return": nom_g ** 12 - 1,
                      "ipca": ipca_g ** 12 - 1, "block": x["block"],
                      "worst_12m_real": min((math.prod(1 + r for r in real[k:k + 12]) - 1 for k in range(n - 11)), default=None)}
    else:
        model_info = {"label": "Paramétrico (lognormal)", "real_return": x["mu"], "real_vol": x["vol"]}
    model_info["kind"] = x["model"]

    infl_path, infl_info = None, {"kind": x["infl"]}
    ipca_hist = hist["ipca"] if hist else None
    if x["infl"] == "FOCUS":
        try:
            infl_path, by_year = focus_path(M, start_ym)
            infl_info["focus"] = by_year
        except Exception as e:
            notes.append(f"Focus indisponível ({e}): inflação = IPCA histórico")
            infl_info["kind"] = "IPCA"
    elif x["infl"] == "FIXED":
        infl_path = [(1 + x["infl_rate"]) ** (1 / 12) - 1] * M
        infl_info["rate"] = x["infl_rate"]
    if infl_path is None and ipca_hist is None:
        ip = _ipca_monthly()
        ipca_hist = [v for k, v in sorted(ip.items()) if k >= since]
        if len(ipca_hist) < MIN_SAMPLE:
            raise LookupError("IPCA (SGS 433) indisponível / IPCA (SGS 433) unavailable")
    if infl_path is None:
        g = math.exp(sum(math.log(1 + r) for r in ipca_hist) / len(ipca_hist))
        infl_info["hist_mean"] = g ** 12 - 1

    if hist:
        sampler = Sampler("BOOT", real=real, ipca=hist["ipca"], block=x["block"], infl_path=infl_path)
    else:
        sampler = Sampler("PARAM", mu=x["mu"], vol=x["vol"], ipca=ipca_hist, block=x["block"], infl_path=infl_path)
    p = {"W0": W0, "C": x["contrib"], "cg": x["cgrowth"], "D": x["income"], "T": x["target"], "Rm": Rm, "M": M,
         "N": x["paths"], "seed": x["seed"]}
    out = simulate(p, sampler)
    if not (x["target"] > 0 or (x["income"] > 0 and Rm < M)):
        notes.append("sem meta (patrimônio-alvo ou renda): sem probabilidade de sucesso, só a distribuição")
    if Rm >= M:
        notes.append("aposentadoria no fim do horizonte ou depois: sem fase de retiradas (renda ignorada)")
    ages = [x["age"] + y for y in out["years"]] if x["age"] is not None else None
    return {**out, "inputs": {**{k: v for k, v in x.items() if k != "mix"}, "mix": x["mix"], "W0": W0, "M": M, "Rm": Rm},
            "ages": ages, "start": start_ym, "model": model_info, "inflation": infl_info, "notes": notes,
            "caveats": CAVEATS, "computed_at": date.today().isoformat()}


# ---------------------------------------------------------------- HTTP handlers

def h_run(body):
    """PLAN Monte Carlo of a plan (JSON body).

    q: model= LEDGER|MIX|PARAM; mix= CDI:40,IBOV:40,IMAB:20,USD:0 or any id; mu=, vol= real % a.a. (PARAM); infl=
    FOCUS|IPCA|FIXED; infl_rate= % a.a.; wealth= BRL or wealth_src=LEDGER; contrib= BRL/month; cgrowth= % a.a. real;
    income= BRL/month from retirement; target= real BRL; age=, retire_age=, end_age= or years=, retire_in=; since= first
    sample year; block= months; paths= 100–10000; seed="""
    return run(body or {})


def _summary(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    return {k: (float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None)
            for k, v in list(raw.items())[:20] if isinstance(k, str) and len(k) <= 40}


def h_saved(q):
    """PLAN saved plans: the list (latest version of each), or one plan.

    q: name= (the plan's latest version or version=; with versions=1 its history)"""
    if q.get("name"):
        if q.get("versions"):
            return {"name": q["name"], "versions": cases.versions(q["name"])}
        return {"plan": cases.get(q["name"], q.get("version"))}
    return {"plans": [{k: r[k] for k in ("name", "version", "versions", "summary", "note", "created_at")} | {"params": r["payload"]}
                      for r in cases.list()]}


def h_save(body):
    """PLAN save a named plan: {name, params, summary?, base_version?, note?} (a new version each time)."""
    body = body or {}
    params = body.get("params")
    if not isinstance(params, dict):
        raise ValueError("params deve ser um objeto / params must be an object")
    parse(params)  # validates
    return cases.save(body.get("name"), params, _summary(body.get("summary")), body.get("base_version"), body.get("note"))


def h_delete(body):
    """PLAN delete a saved plan (every version): {name}."""
    return cases.delete((body or {}).get("name"))


ROUTES_GET = [(r"^/api/plan/saved$", h_saved)]
ROUTES_POST = [
    (r"^/api/plan/run$", h_run),
    (r"^/api/plan/save$", h_save),
    (r"^/api/plan/delete$", h_delete),
]
