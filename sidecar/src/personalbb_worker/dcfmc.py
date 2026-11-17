"""DCFMC: Monte Carlo on the DCF — the distribution of the per-share value when the main assumptions are uncertain,
plus a tornado of which driver moves the value most (W5-1).

It only READS the DCF engine: the base case is exactly what `/api/dcf/<t>/calc` returns for the same query
(`dcf.calc(ticker, q)`, computed once); every draw then re-runs the engine's own pure pieces (`dcf.project`,
`dcf.fcff_value`, `dcf.bridge`) on perturbed drivers. Nothing is fetched or written here and no saved case is read.
The inputs of a draw are taken from the calc output (drivers_used, valuation, history, settings), so the module works
with any dcf.py that keeps those keys. As a guard, the unperturbed reconstruction must reproduce the engine's per-share
value (1e-9 relative); if it does not, no distribution is returned.

Drivers (independent draws; a draw perturbs the whole explicit path at once)
  growth   revenue growth, additive shift in pp to every explicit year ~ Normal(0, σ). σ = standard deviation of the
           historical annual growth series when it has ≥ 4 points, else 3 pp (default, flagged).
  margin   EBIT margin, additive shift in pp ~ Normal(0, σ): history σ (≥ 4 points) else 2 pp (default).
  capex    investment: capex as % of revenue × factor, factor = exp(N(0, s)) (lognormal, median 1) — capex is positive
           and its relative error is what scales, so a multiplicative error never makes it negative. s = standard
           deviation of ln(capex % of revenue) from history (≥ 4 positive points) else 0.25 (default). D&A, working
           capital and tax stay at the base path (ΔNWC is second order next to capex; the tornado says what moves).
  wacc     discount rate, additive shift in pp ~ Normal(0, σ), default 1 pp (a cost of capital has no history of its own).
  g        terminal growth, additive shift in pp ~ Normal(0, σ), default 0.5 pp (not used when the exit multiple is
           the terminal value method).
Every σ can be overridden by the query (sd_growth, sd_margin, sd_capex, sd_wacc, sd_g); the output says where each came
from ("history", "default" or "user"). A σ that cannot be estimated is never 0 — the stated default is used and flagged.

A draw is rejected (counted by reason, never clamped) when WACC ≤ 0, WACC ≤ g + 0.5 pp (Gordon), revenue turns ≤ 0, the
result is not finite or the engine returns no value. Fewer than half of the draws valid → the distribution is flagged
unreliable. A missing base (incomplete inputs, no price/shares) gives no distribution, with the DCF's own reasons.
Banks/insurers (residual income) are not supported yet: an explicit message and no number.

All rates in the API are in % (8.0 = 8%), money in currency units per share.
"""

import math
import random
import statistics
from datetime import date

from . import dcf, native

N_DEFAULT, N_MIN, N_MAX = 2000, 100, 20000
SEED_DEFAULT = 7
MIN_HIST = 4                       # points of history needed to estimate a σ
SD_DEFAULT = {"growth": 3.0, "margin": 2.0, "capex": 0.25, "wacc": 1.0, "g": 0.5}
SD_MAX = {"growth": 30.0, "margin": 30.0, "capex": 2.0, "wacc": 10.0, "g": 5.0}
WACC_G_MIN = 0.5                   # pp: WACC ≤ g + 0.5 is rejected
Z90 = 1.2815515655446004           # N(0,1) 90th percentile
BINS = 40
PCTS = (5, 10, 25, 50, 75, 90, 95)
UNRELIABLE_BELOW = 0.5
PARITY_TOL = 1e-9
SD_KEYS = {"growth": "sd_growth", "margin": "sd_margin", "capex": "sd_capex", "wacc": "sd_wacc", "g": "sd_g"}
OWN_KEYS = ("n", "seed") + tuple(SD_KEYS.values())
LABELS = {"growth": ["Crescimento da receita (pp)", "Revenue growth (pp)"],
          "margin": ["Margem EBIT (pp)", "EBIT margin (pp)"],
          "capex": ["Investimento: capex % da receita (×)", "Investment: capex % of revenue (×)"],
          "wacc": ["Taxa de desconto WACC (pp)", "Discount rate WACC (pp)"],
          "g": ["Crescimento terminal g (pp)", "Terminal growth g (pp)"]}
REASONS = {"wacc_nonpositive": ["WACC ≤ 0", "WACC ≤ 0"],
           "wacc_le_g": ["WACC ≤ g + 0,5 pp", "WACC ≤ g + 0.5 pp"],
           "revenue_nonpositive": ["receita projetada ≤ 0", "projected revenue ≤ 0"],
           "no_value": ["o motor não devolveu valor", "the engine returned no value"],
           "non_finite": ["resultado não finito", "non-finite result"]}


# ------------------------------------------------------------------ pure helpers

def percentile(sorted_xs: list[float], p: float) -> float:
    """p in [0, 100], linear interpolation between order statistics (type 7)."""
    k = (len(sorted_xs) - 1) * p / 100.0
    lo = int(math.floor(k))
    hi = min(lo + 1, len(sorted_xs) - 1)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (k - lo)


def _clean(xs) -> list[float]:
    return [float(x) for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)]


def estimate_sds(history: list[dict]) -> dict[str, dict]:
    """σ of every driver: from the annual history when it has enough points, else the stated default (flagged)."""
    fy = [p for p in history or [] if p.get("kind") == "FY"]
    out = {}
    series = {"growth": _clean(p.get("growth") for p in fy), "margin": _clean(p.get("margin") for p in fy),
              "capex": [math.log(x) for x in _clean(p.get("capex_pct") for p in fy) if x > 0]}
    for k in ("growth", "margin", "capex"):
        xs = series[k]
        sd = statistics.stdev(xs) if len(xs) >= MIN_HIST else None
        if sd is not None and sd > SD_MAX[k]:
            out[k] = {"sd": SD_MAX[k], "source": "history_clamped", "n_hist": len(xs), "raw_sd": sd}
        elif sd is not None and sd > 1e-9:
            out[k] = {"sd": sd, "source": "history", "n_hist": len(xs)}
        else:
            out[k] = {"sd": SD_DEFAULT[k], "source": "default", "n_hist": len(xs),
                      "why": (dcf.msg("histórico sem dispersão", "history shows no dispersion") if sd is not None else
                              dcf.msg(f"menos de {MIN_HIST} pontos de histórico", f"fewer than {MIN_HIST} history points"))}
    for k in ("wacc", "g"):
        out[k] = {"sd": SD_DEFAULT[k], "source": "default", "n_hist": 0, "why": dcf.msg("sem histórico próprio", "no history of its own")}
    return out


class Base:
    """The base case unpacked from a dcf.calc output: everything the pure engine pieces need."""

    def __init__(self, out: dict):
        val, st = out["valuation"], out["settings"]
        n = int(st["years"])
        label = st.get("base_label")
        b0 = next((p for p in out.get("history") or [] if p.get("label") == label), None)
        if b0 is None or not (b0.get("revenue") or 0) > 0:
            raise ValueError("base period not found in the history")
        used = out["drivers_used"]
        self.n = n
        self.drv = {k: [float(x) for x in used[k]] for k in dcf.DRIVERS}   # in %
        self.rev0, self.nwc0 = float(b0["revenue"]), b0.get("nwc")
        self.wacc, self.g, self.exit = float(val["wacc"]), float(val["g"]), val.get("exit")
        self.method, self.mid = val.get("method") or "gordon", bool(st.get("mid", True))
        self.net_debt, self.minorities, self.nonop = val.get("net_debt"), val.get("minorities"), val.get("nonop")
        self.shares, self.price = val.get("shares"), val.get("price")
        self.timing, _ = dcf.date_timing(date.fromisoformat(st["base_end"]), n,
                                         date.fromisoformat(out["basis"]["valuation_date"]))

    def _native_args(self) -> tuple:
        """The base as the Rust kernels take it (read at call time, so the kernels see the current attributes)."""
        ctx = (self.rev0, self.nwc0, self.timing, self.net_debt, self.minorities, self.nonop, self.shares, self.price,
               self.mid, self.n)
        return ctx, [self.drv[k] for k in dcf.DRIVERS], self.wacc, self.g, self.exit, self.method == "gordon"

    def value(self, dg=0.0, dm=0.0, fc=1.0, dw=0.0, dgt=0.0) -> tuple[float | None, str | None]:
        """(per-share value, None) or (None, rejection reason) with the drivers perturbed: growth/margin +pp, capex ×fc,
        WACC/g +pp. All zero / 1.0 is the engine's own computation."""
        nat = native.module()
        if nat is not None:
            r = nat.dcfmc_value(self._native_args(), dg, dm, fc, dw, dgt)
            if r is not None:
                return r
        return self._value(dg, dm, fc, dw, dgt)

    def _value(self, dg=0.0, dm=0.0, fc=1.0, dw=0.0, dgt=0.0) -> tuple[float | None, str | None]:
        """Reference implementation of the Rust twin dcfmc_value (sidecar/native/src/dcfmc.rs) — change both
        together; test_native_dcfmc checks that they agree exactly."""
        w, gg = self.wacc + dw, self.g + dgt
        if w <= 0:
            return None, "wacc_nonpositive"
        if self.method == "gordon" and w <= gg + WACC_G_MIN:
            return None, "wacc_le_g"
        d = {"growth": [(v + dg) / 100 for v in self.drv["growth"]], "margin": [(v + dm) / 100 for v in self.drv["margin"]],
             "da": [v / 100 for v in self.drv["da"]], "capex": [(v * fc) / 100 for v in self.drv["capex"]],
             "nwc": [v / 100 for v in self.drv["nwc"]], "tax": [v / 100 for v in self.drv["tax"]]}
        rows = dcf.project(self.rev0, self.nwc0, d, self.n)
        if any(r["revenue"] <= 0 for r in rows):
            return None, "revenue_nonpositive"
        try:
            v = dcf.fcff_value(rows, w / 100, gg / 100, self.exit, self.timing, self.mid, self.method)
            ps = dcf.bridge(v["ev"], self.net_debt, self.minorities, self.nonop, self.shares, self.price)["per_share"]
        except (ArithmeticError, ValueError, TypeError):
            return None, "non_finite"
        if ps is None:
            return None, "no_value"
        if isinstance(ps, complex) or not math.isfinite(ps):
            return None, "non_finite"
        return ps, None


def _unavailable(out: dict, reasons: list, **extra) -> dict:
    return {"available": False, "reasons": reasons, "ticker": out.get("ticker"), "model": out.get("model"),
            "currency": out.get("currency"), "value": None, **extra}


def _base_reasons(out: dict) -> list:
    rs = [list(w) for w in out.get("warnings") or [] if isinstance(w, (list, tuple)) and len(w) == 2]
    for k, e in (out.get("errors") or {}).items():
        rs.append([f"{k}: {e}", f"{k}: {e}"])
    miss = list(out.get("missing") or []) + [str(x) for x in ((out.get("pit") or {}).get("missing") or [])]
    if miss:
        rs.append(["Faltam: " + ", ".join(dict.fromkeys(miss)), "Missing: " + ", ".join(dict.fromkeys(miss))])
    if not rs:
        rs.append(dcf.msg("O DCF determinístico não tem valor por ação (preço, ações ou premissas ausentes).",
                          "The deterministic DCF has no per-share value (price, shares or assumptions missing)."))
    return rs


CAVEATS = [
    dcf.msg("Limitações: (1) com g sorteado, a trajetória explícita de crescimento continua fixa (o padrão converge para o g do caso base); "
            "(2) o choque de crescimento/margem é um deslocamento de nível persistente e totalmente correlacionado entre os anos, e o σ "
            "anual do histórico é usado como σ do nível — isso superestima a dispersão acumulada; (3) o capex lognormal tem mediana 1, "
            "mas média e^(s²/2) (> 1); (4) a regra WACC ≤ g + 0,5 pp descarta justamente os sorteios de valor mais alto, então a "
            "distribuição fica truncada nessa ponta; (5) minoritários e ativos não operacionais seguem o que o DCF assumiu "
            "(0 quando não reportados).",
            "Caveats: (1) when g is drawn the explicit growth path stays fixed (the default converges to the base case's g); "
            "(2) the growth/margin shock is a persistent level shift, fully correlated across years, and the year-to-year historical σ "
            "is used as the level σ — this overstates the cumulative dispersion; (3) the lognormal capex has median 1 but mean "
            "e^(s²/2) (> 1); (4) the WACC ≤ g + 0.5 pp rule discards exactly the highest-value draws, so the distribution is "
            "truncated at that end; (5) minorities and non-operating assets follow what the DCF assumed (0 when not reported)."),
]


def method_notes(tv: str) -> list[list[str]]:
    return CAVEATS + [
        dcf.msg("Caso base = o resultado do DCF (/api/dcf/<t>/calc) com as mesmas premissas; cada sorteio recalcula o valor por ação "
                "com o mesmo motor (projeção, valor terminal, ponte EV → ação) sobre premissas perturbadas.",
                "Base case = the DCF result (/api/dcf/<t>/calc) on the same assumptions; every draw recomputes the per-share "
                "value with the same engine (projection, terminal value, EV-to-share bridge) on perturbed assumptions."),
        dcf.msg("Distribuições: crescimento e margem — choque aditivo normal (pp) aplicado a todos os anos explícitos; investimento "
                "(capex % da receita) — fator lognormal de mediana 1; WACC e g — choque aditivo normal. Sorteios independentes "
                "entre premissas (sem correlação). σ do histórico anual quando há ≥ 4 pontos; senão padrão declarado e marcado.",
                "Distributions: growth and margin — normal additive shift (pp) to every explicit year; investment (capex % of "
                "revenue) — lognormal factor with median 1; WACC and g — normal additive shift. Draws are independent across "
                "assumptions (no correlation). σ from the annual history when it has ≥ 4 points, else a stated, flagged default."),
        dcf.msg("Rejeição (contada, nunca limitada): WACC ≤ 0, WACC ≤ g + 0,5 pp, receita ≤ 0, resultado não finito ou sem valor. "
                "Menos de 50% de sorteios válidos marca a distribuição como não confiável.",
                "Rejection (counted, never clamped): WACC ≤ 0, WACC ≤ g + 0.5 pp, revenue ≤ 0, non-finite or no value. Fewer than "
                "50% valid draws flags the distribution as unreliable."),
        dcf.msg("Tornado: cada premissa no seu P10 e P90, as outras no caso base. Mostra a sensibilidade ao tamanho da incerteza "
                "declarada, não a importância econômica.",
                "Tornado: each assumption at its own P10 and P90 with the others at base. It shows sensitivity to the stated size "
                "of the uncertainty, not economic importance."),
        dcf.msg("Não é uma previsão nem um intervalo de confiança: é a dispersão do valor DCF sob as incertezas descritas. "
                "Depreciação, capital de giro, imposto e o múltiplo de saída ficam no caso base"
                + ("; g não é sorteado (valor terminal por múltiplo de saída)." if tv == "exit" else "."),
                "It is neither a forecast nor a confidence interval: it is the dispersion of the DCF value under the described "
                "uncertainties. D&A, working capital, tax and the exit multiple stay at base"
                + ("; g is not drawn (terminal value by exit multiple)." if tv == "exit" else ".")),
    ]


# ------------------------------------------------------------------ simulation

def simulate(out: dict, n: int = N_DEFAULT, seed: int = SEED_DEFAULT, sd_override: dict | None = None) -> dict:
    """Monte Carlo from a dcf.calc/evaluate output (pure; no I/O)."""
    if out.get("model") == "rim":
        return _unavailable(out, [dcf.msg("Monte Carlo ainda não suporta o modelo de lucro residual (bancos e seguradoras): sem número.",
                                          "Monte Carlo does not support the residual-income model (banks and insurers) yet: no number.")],
                            unsupported=True)
    val = out.get("valuation")
    if (out.get("pit") or {}).get("coverage") == "incomplete":
        return _unavailable(out, _base_reasons(out), incomplete=True)
    if not val or val.get("per_share") is None:
        return _unavailable(out, _base_reasons(out))
    try:
        base = Base(out)
    except (KeyError, ValueError, TypeError) as e:
        return _unavailable(out, [dcf.msg(f"Caso base não reconstruível: {e}.", f"Base case cannot be rebuilt: {e}.")])
    if base.method == "gordon" and base.wacc - base.g <= WACC_G_MIN:
        return _unavailable(out, [dcf.msg(
            f"No caso base WACC ({base.wacc:.2f}%) − g ({base.g:.2f}%) ≤ {WACC_G_MIN} pp: os sorteios seriam rejeitados; sem distribuição.",
            f"In the base case WACC ({base.wacc:.2f}%) − g ({base.g:.2f}%) ≤ {WACC_G_MIN} pp: draws would be rejected; no distribution.")])
    ref, _ = base.value()
    eng = val["per_share"]
    if ref is None or abs(ref - eng) > PARITY_TOL * max(1.0, abs(eng)):
        return _unavailable(out, [dcf.msg("O valor reconstruído não bate com o do motor DCF: sem distribuição.",
                                          "The rebuilt value does not match the DCF engine's: no distribution.")], parity=[ref, eng])
    sds = estimate_sds(out.get("history") or [])
    for k, x in (sd_override or {}).items():
        if x is not None:
            sds[k] = {"sd": float(x), "source": "user", "n_hist": sds[k]["n_hist"]}
    use_g = base.method == "gordon"
    vals, rej = _draws(base, n, seed, sds, use_g)
    valid = len(vals)
    price = base.price if (base.price or 0) > 0 else None
    res = {"available": True, "ticker": out.get("ticker"), "name": out.get("name"), "model": out.get("model"),
           "currency": out.get("currency"), "n": n, "seed": seed, "n_valid": valid, "n_rejected": n - valid,
           "rejections": {k: {"count": c, "reason": REASONS[k]} for k, c in rej.items() if c},
           "reliable": valid >= UNRELIABLE_BELOW * n and valid >= 2,
           "base": {"per_share": eng, "price": price, "upside": val.get("upside"), "wacc": base.wacc, "g": base.g,
                    "tv": base.method, "years": base.n, "scenario": (out.get("settings") or {}).get("scenario"),
                    "valuation_date": (out.get("basis") or {}).get("valuation_date"),
                    "pit": {k: (out.get("pit") or {}).get(k) for k in ("asof", "mode", "coverage")}},
           "drivers": [{"key": k, "label": LABELS[k], "kind": "lognormal" if k == "capex" else "normal",
                        "unit": "×" if k == "capex" else "pp", "sd": sds[k]["sd"], "source": sds[k]["source"],
                        "n_hist": sds[k]["n_hist"], "why_default": sds[k].get("why"), "raw_sd": sds[k].get("raw_sd"),
                        "active": k != "g" or use_g}
                       for k in SD_DEFAULT],
           "independent": True, "method": method_notes(base.method),
           "warnings": [list(w) for w in out.get("warnings") or [] if isinstance(w, (list, tuple)) and len(w) == 2],
           "rejection_warning": None,
           "stats": None, "percentiles": None, "histogram": None, "prob_above_price": None, "upside_percentiles": None,
           "tornado": []}
    if not res["reliable"]:
        res["warnings"].insert(0, dcf.msg(
            f"Distribuição não confiável: só {valid} de {n} sorteios válidos (< 50%).",
            f"Unreliable distribution: only {valid} of {n} draws valid (< 50%)."))
    if n - valid > 0.05 * n:
        pctr = (n - valid) / n * 100
        if rej["wacc_le_g"] > 0.05 * n:
            res["rejection_warning"] = dcf.msg(
                f"{pctr:.0f}% dos sorteios rejeitados (WACC ≤ g + 0,5 pp): distribuição truncada no lado de valores altos.",
                f"{pctr:.0f}% of draws rejected (WACC ≤ g + 0.5 pp): the distribution is truncated on the high-value side.")
        else:
            why = ", ".join(f"{REASONS[k][1]}: {c}" for k, c in rej.items() if c)
            res["rejection_warning"] = dcf.msg(
                f"{pctr:.0f}% dos sorteios rejeitados: a distribuição só cobre os sorteios válidos.",
                f"{pctr:.0f}% of draws rejected ({why}): the distribution covers valid draws only.")
    for k in ("growth", "margin", "capex"):
        if sds[k]["source"] == "history_clamped":
            res["warnings"].append(dcf.msg(
                f"σ histórico de {LABELS[k][0]} ({sds[k]['raw_sd']:.2f}) limitado a {SD_MAX[k]:g}: a dispersão histórica é extrema.",
                f"Historical σ of {LABELS[k][1]} ({sds[k]['raw_sd']:.2f}) capped at {SD_MAX[k]:g}: the history is extreme."))
    for k in ("minorities", "nonop"):
        if ((out.get("inputs") or {}).get(k) or {}).get("assumed_zero"):
            res["warnings"].append(dcf.msg(
                f"{'Minoritários' if k == 'minorities' else 'Ativos não operacionais'}: não reportados, o DCF assumiu 0 (mesma premissa aqui).",
                f"{'Minorities' if k == 'minorities' else 'Non-operating assets'}: not reported, the DCF assumed 0 (same assumption here)."))
    if price is None:
        res["warnings"].append(dcf.msg("Sem preço: distribuição do valor sem probabilidade nem potencial vs preço.",
                                       "No price: value distribution without probability or upside vs price."))
    if valid >= 2:
        xs = sorted(vals)
        share, pcts, hist, prob, ups = _summary(xs, price)
        res["stats"] = {"mean": statistics.fmean(xs), "sd": statistics.stdev(xs), "min": xs[0], "max": xs[-1],
                        "share_nonpositive": share}
        res["percentiles"] = pcts
        res["histogram"] = hist
        if price:
            res["prob_above_price"] = prob
            res["upside_percentiles"] = ups
    res["tornado"] = tornado(base, sds, use_g)
    return res


def _draws(base: Base, n: int, seed: int, sds: dict, use_g: bool) -> tuple[list[float], dict[str, int]]:
    """The Monte Carlo loop: valid per-share values in draw order and the rejection count per reason (native kernel
    when built; any int seed random.Random accepts as an int — other seeds and sizes run in Python)."""
    nat = native.module()
    if nat is not None and type(seed) is int and abs(seed) < 2 ** 127 and type(n) is int and n >= 0:
        r = nat.dcfmc_simulate(base._native_args(), n, seed, [sds[k]["sd"] for k in ("growth", "margin", "capex", "wacc", "g")],
                               use_g)
        if r is not None:
            return r[0], dict(zip(REASONS, r[1]))
    return _draws_ref(base, n, seed, sds, use_g)


def _draws_ref(base: Base, n: int, seed: int, sds: dict, use_g: bool) -> tuple[list[float], dict[str, int]]:
    """Reference implementation of the Rust twin dcfmc_simulate (sidecar/native/src/dcfmc.rs) — change both
    together; test_native_dcfmc checks that they agree exactly."""
    rng = random.Random(seed)
    vals: list[float] = []
    rej = {k: 0 for k in REASONS}
    for _ in range(n):
        dg = rng.gauss(0.0, sds["growth"]["sd"])        # always draw all five: a σ change keeps the other streams
        dm = rng.gauss(0.0, sds["margin"]["sd"])
        fc = math.exp(rng.gauss(0.0, sds["capex"]["sd"]))
        dw = rng.gauss(0.0, sds["wacc"]["sd"])
        dgt = rng.gauss(0.0, sds["g"]["sd"]) if use_g else 0.0
        if not use_g:
            rng.gauss(0.0, 1.0)
        v, why = base.value(dg, dm, fc, dw, dgt)
        if why:
            rej[why] += 1
        else:
            vals.append(v)
    return vals, rej


def _summary(xs: list[float], price: float | None) -> tuple:
    """(share ≤ 0, percentiles, histogram, P(value > price), upside percentiles) of the sorted valid draws (≥ 2);
    the last two are None without a price (native kernel when built)."""
    nat = native.module()
    if nat is not None:
        r = nat.dcfmc_summary(xs, price)
        if r is not None:
            share, pcts, (edges, counts, under, over), prob, ups = r
            keys = [f"p{p}" for p in PCTS]
            return (share, dict(zip(keys, pcts)),
                    {"edges": edges, "counts": counts, "under": under, "over": over, "range": "P1–P99"},
                    prob, dict(zip(keys, ups)) if ups is not None else None)
    return _summary_ref(xs, price)


def _summary_ref(xs: list[float], price: float | None) -> tuple:
    """Reference implementation of the Rust twin dcfmc_summary (sidecar/native/src/dcfmc.rs) — change both
    together; test_native_dcfmc checks that they agree exactly."""
    valid = len(xs)
    share = sum(1 for x in xs if x <= 0) / valid
    pcts = {f"p{p}": percentile(xs, p) for p in PCTS}
    lo, hi = percentile(xs, 1), percentile(xs, 99)
    if hi > lo:
        w = (hi - lo) / BINS
        counts, under, over = [0] * BINS, 0, 0
        for x in xs:
            if x < lo:
                under += 1
            elif x > hi:
                over += 1
            else:
                counts[min(BINS - 1, int((x - lo) / w))] += 1
        hist = {"edges": [lo + w * i for i in range(BINS + 1)], "counts": counts, "under": under, "over": over,
                "range": "P1–P99"}
    else:
        hist = {"edges": [lo, hi], "counts": [valid], "under": 0, "over": 0, "range": "P1–P99"}
    prob = ups = None
    if price:
        prob = sum(1 for x in xs if x > price) / valid
        ups = {f"p{p}": (percentile(xs, p) / price - 1) * 100 for p in PCTS}
    return share, pcts, hist, prob, ups


def tornado(base: Base, sds: dict, use_g: bool) -> list[dict]:
    """Per driver: the per-share value with it at its own P10 and P90, the others at base; sorted by swing."""
    rows = []
    b0 = base.value()[0]
    for k in SD_DEFAULT:
        if k == "g" and not use_g:
            continue
        sd = sds[k]["sd"]
        ends = []
        for z in (-Z90, Z90):
            kw = {"growth": {"dg": z * sd}, "margin": {"dm": z * sd}, "capex": {"fc": math.exp(z * sd)},
                  "wacc": {"dw": z * sd}, "g": {"dgt": z * sd}}[k]
            v, why = base.value(**kw)
            inp = kw.get("fc", next(iter(kw.values())))
            ends.append({"input": inp, "per_share": v, "rejected": REASONS[why] if why else None})
        lo, hi = ends
        swing = abs(hi["per_share"] - lo["per_share"]) if lo["per_share"] is not None and hi["per_share"] is not None else None
        valid_ends = [e["per_share"] for e in ends if e["per_share"] is not None]
        partial = swing is None and len(valid_ends) == 1 and b0 is not None
        part = abs(valid_ends[0] - b0) if partial else None
        rows.append({"key": k, "label": LABELS[k], "sd": sd, "source": sds[k]["source"], "p10": lo, "p90": hi, "swing": swing,
                     "one_end_rejected": partial, "swing_partial": part})
    rows.sort(key=lambda r: (r["swing"] is None and r["swing_partial"] is None,
                             -(r["swing"] if r["swing"] is not None else (r["swing_partial"] or 0.0))))
    return rows


# ------------------------------------------------------------------ route

def _int(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    raw = q.get(key)
    if raw in (None, ""):
        return default
    try:
        f = float(str(raw).strip().replace(",", "."))
        if not math.isfinite(f):
            raise ValueError("not finite")
        x = int(f)
    except (ValueError, OverflowError):
        raise ValueError(f"{key} inválido: {raw} / invalid {key}: {raw}")
    if not lo <= x <= hi:
        raise ValueError(f"{key} deve estar entre {lo} e {hi} / {key} must be between {lo} and {hi}")
    return x


def parse_query(q: dict) -> tuple[int, int, dict, dict]:
    n = _int(q, "n", N_DEFAULT, N_MIN, N_MAX)
    seed = _int(q, "seed", SEED_DEFAULT, 0, 2**31 - 1)
    sd = {}
    for k, qk in SD_KEYS.items():
        raw = q.get(qk)
        if raw in (None, ""):
            continue
        try:
            x = float(str(raw).strip().replace(",", "."))
        except (ValueError, OverflowError):
            raise ValueError(f"{qk} inválido: {raw} / invalid {qk}: {raw}")
        if not math.isfinite(x) or not 0 <= x <= SD_MAX[k]:
            raise ValueError(f"{qk} deve estar entre 0 e {SD_MAX[k]} / {qk} must be between 0 and {SD_MAX[k]}")
        sd[k] = x
    rest = {k: v for k, v in q.items() if k not in OWN_KEYS}
    return n, seed, sd, rest


def montecarlo(ticker: str, q: dict | None = None) -> dict:
    n, seed, sd, rest = parse_query(q or {})
    out = dcf.calc(ticker, rest)
    res = simulate(out, n, seed, sd)
    res.setdefault("ticker", ticker.upper())
    return res


def h_dcfmc(q, ticker):
    return montecarlo(ticker, q)


ROUTES_GET = [(r"^/api/dcfmc/([A-Za-z0-9.\-]+)$", h_dcfmc)]
