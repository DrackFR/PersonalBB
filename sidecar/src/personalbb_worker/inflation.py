"""INFL: inflation dashboard — Brazil IPCA by groups, cores, diffusion, breakdowns, breakeven; US CPI.

Sources (every id checked on 2026-10-31: BCB SGS returned data for 09/2026, names confirmed in the SGS web service;
FRED returned 09/2026):
  IPCA          SGS 433 (monthly %), 13522 (12 months, official).
  Groups        SGS 1635–1643 (monthly % per IPCA group; the values match IBGE SIDRA 7060 for 09/2026) and the
                monthly weights of SIDRA table 7060 (variable 66, classification 315) for contributions = weight × change,
                fetched for the same month as the SGS 433 print shown (p/<yyyymm>). When SIDRA fails or does not have that
                month yet, contributions are left blank (never estimated weights, never another month's weights).
  Cores         SGS 4466 MS (trimmed means, smoothed), 11426 MA (trimmed means), 11427 EX0, 16121 EX1, 27838 EX2,
                27839 EX3, 28751 EX-FE, 16122 DP (double weighting), 28750 P55. "Média dos 5" = mean of EX0, EX3, MS, DP
                and P55 (the set the BCB's inflation report discusses), only when all five exist for the month.
  Breakdowns    SGS 11428 livres, 4449 monitorados, 10844 serviços.
  Diffusion     SGS 21379 (% of items with a price rise).
  US            FRED CPIAUCSL (CPI-U, SA) and CPILFESL (core, SA): YoY = index / index 12 months earlier − 1; MoM.
12-month figures are compounded from the monthly changes, Π(1 + m) − 1, only over 12 consecutive months present.

Breakeven (GET /api/infl/bei): reuses curves.br_curve() (Tesouro Direto via brapi Pro + B3 DI1): the implied inflation
at each IPCA+ maturity against the DI1 curve, plus the Tesouro-only version — the prefixado (LTN/NTN-F) buy rate
interpolated linearly in business days to the IPCA+ maturity, only inside the prefixado maturity range (no
extrapolation). Coupon and zero-coupon titles are mixed: an approximation, said so in the note.

GET /api/infl?months=24  → monthly table/heatmap window (12–60).
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import kvcache
from .net import SourceError, get_json
from .sources import bcb, fred

YEARS = 8
CACHE_TTL = 15 * 60          # assembled payload; the series themselves are cached 6 h by fred.py / bcb.py (a failed one retries)
WEIGHTS_TTL = 30 * 24 * 3600   # per-period cache: a published month's weights do not change
MONTHS_DEFAULT, MONTHS_MIN, MONTHS_MAX = 24, 12, 60
HEADLINE, HEADLINE_12M, DIFFUSION = "433", "13522", "21379"
# (sgs, SIDRA 7060 c315 code, pt, en)
GROUPS = [
    ("1635", "7170", "Alimentação e bebidas", "Food and beverages"),
    ("1636", "7445", "Habitação", "Housing"),
    ("1637", "7486", "Artigos de residência", "Household articles"),
    ("1638", "7558", "Vestuário", "Apparel"),
    ("1639", "7625", "Transportes", "Transportation"),
    ("1641", "7660", "Saúde e cuidados pessoais", "Health and personal care"),
    ("1642", "7712", "Despesas pessoais", "Personal expenses"),
    ("1643", "7766", "Educação", "Education"),
    ("1640", "7786", "Comunicação", "Communication"),
]
CORES = [
    ("4466", "MS", "Médias aparadas c/ suavização", "Trimmed means, smoothed"),
    ("11426", "MA", "Médias aparadas s/ suavização", "Trimmed means"),
    ("11427", "EX0", "Exclusão EX0 (s/ monitorados e alim. no domicílio)", "Exclusion EX0 (ex regulated and food at home)"),
    ("16121", "EX1", "Exclusão EX1", "Exclusion EX1"),
    ("27838", "EX2", "Exclusão EX2", "Exclusion EX2"),
    ("27839", "EX3", "Exclusão EX3", "Exclusion EX3"),
    ("28751", "EX-FE", "Ex-alimentação e energia", "Ex food and energy"),
    ("16122", "DP", "Dupla ponderação", "Double weighting"),
    ("28750", "P55", "Percentil 55", "55th percentile"),
]
CORE5 = ("EX0", "EX3", "MS", "DP", "P55")
PARTS = [("11428", "livres", "Preços livres", "Market prices"), ("4449", "monitorados", "Monitorados", "Regulated"),
         ("10844", "servicos", "Serviços", "Services")]
US = [("CPIAUCSL", "cpi", "CPI cheio (EUA)", "US CPI headline"), ("CPILFESL", "core", "CPI núcleo (EUA)", "US core CPI")]
# {period} = YYYYMM: the weights of the month whose changes are shown (never another month's weights)
SIDRA_URL = ("https://apisidra.ibge.gov.br/values/t/7060/n1/all/v/66/p/{period}/c315/"
             + ",".join(g[1] for g in GROUPS))
SIDRA_SOURCE = "IBGE SIDRA 7060"
# Continuous target set by the CMN (Res. 5.141/2024), from January 2025: 3.0% with a ±1.5 pp tolerance band.
TARGET = {"center": 3.0, "lo": 1.5, "hi": 4.5, "since": "2025-01-01"}


# ------------------------------------------------------------------ pure helpers

def ym(d: str) -> str:
    return d[:7]


def prev_ym(m: str, k: int = 1) -> str:
    y, mo = int(m[:4]), int(m[5:7]) - k
    while mo <= 0:
        y, mo = y - 1, mo + 12
    return f"{y:04d}-{mo:02d}"


def monthly(obs) -> dict[str, float]:
    """{YYYY-MM: value} from [{date, value}] or [(date, value)]."""
    out = {}
    for o in obs:
        d, v = (o["date"], o["value"]) if isinstance(o, dict) else o
        if v is not None:
            out[ym(d)] = float(v)
    return out


def acc(m: dict[str, float], end: str, n: int = 12) -> float | None:
    """Compounded change (%) over the n months ending at `end`; None unless all n are present."""
    p = 1.0
    for k in range(n):
        v = m.get(prev_ym(end, k))
        if v is None:
            return None
        p *= 1 + v / 100
    return (p - 1) * 100


def acc_series(m: dict[str, float], n: int = 12) -> list[tuple[str, float]]:
    return [(k, a) for k in sorted(m) if (a := acc(m, k, n)) is not None]


def ytd(m: dict[str, float], end: str) -> float | None:
    return acc(m, end, int(end[5:7]))


def yoy(idx: dict[str, float]) -> list[tuple[str, float]]:
    return [(k, (v / idx[p] - 1) * 100) for k, v in sorted(idx.items()) if (p := prev_ym(k, 12)) in idx and idx[p]]


def mom(idx: dict[str, float]) -> list[tuple[str, float]]:
    return [(k, (v / idx[p] - 1) * 100) for k, v in sorted(idx.items()) if (p := prev_ym(k)) in idx and idx[p]]


def interp(points: list[tuple[float, float]], x: float) -> float | None:
    """Linear interpolation inside the range of `points` (x, y), None outside (no extrapolation)."""
    pts = sorted(points)
    if not pts or x < pts[0][0] or x > pts[-1][0]:
        return None
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[0][1] if pts[0][0] == x else None


def bei_pairs(titles: list[dict]) -> list[dict]:
    """Implied inflation per IPCA+ title: vs DI1 (curves.br_curve's `bei`) and vs the Tesouro prefixado curve."""
    pre = [(t["du"], t["rate"]) for t in titles if t.get("kind") in ("LTN", "NTN-F") and t.get("rate") is not None]
    out = []
    for t in titles:
        if t.get("kind") not in ("NTN-B", "NTN-B-P") or t.get("rate") is None:
            continue
        p = interp(pre, t["du"])
        out.append({"symbol": t["symbol"], "name": t.get("name"), "kind": t["kind"], "maturity": t["maturity"], "du": t["du"],
                    "years": t["du"] / 252, "real": t["rate"], "di": t.get("di"), "bei_di": t.get("bei"),
                    "pre_td": p, "bei_td": ((1 + p / 100) / (1 + t["rate"] / 100) - 1) * 100 if p is not None else None})
    return out


# ------------------------------------------------------------------ fetch

def _sgs(code: str) -> tuple[str, dict]:
    # SGS now and then answers an empty/HTML body (seen 2026-10-31 on 1638/1642): one retry before giving up.
    for attempt in (0, 1):
        try:
            s = bcb.series(code, YEARS)
        except SourceError as e:
            s = {"obs": [], "error": str(e), "stale": True}
        if s["obs"] or attempt:
            return code, s
        time.sleep(1.5)
    return code, s


def _fred(sid: str) -> tuple[str, dict]:
    try:
        return sid, fred.series(sid, YEARS)
    except SourceError as e:
        return sid, {"obs": [], "error": str(e), "stale": True}


def _weights(month: str) -> dict:
    """IPCA group weights of `month` (YYYY-MM) from SIDRA 7060, cached per period."""
    def fetch():
        rows = get_json(SIDRA_URL.format(period=month[:4] + month[5:7]), "IBGE SIDRA", timeout=60)
        if not isinstance(rows, list):
            raise SourceError("IBGE SIDRA", f"tabela 7060 sem dados para {month} / table 7060 has no data for {month}")
        out, period = {}, None
        for r in rows[1:]:
            if not isinstance(r, dict):
                continue
            code = next((r.get(k) for k in ("D4C", "D5C", "D3C") if r.get(k) in {g[1] for g in GROUPS}), None)
            try:
                v = float(r.get("V"))
            except (TypeError, ValueError):
                continue
            if code:
                out[code] = v
                period = r.get("D3C") if (r.get("D3C") or "").isdigit() else period
        if not out:
            raise SourceError("IBGE SIDRA", f"tabela 7060 ainda sem pesos para {month} / table 7060 has no weights yet for {month}")
        return {"weights": out, "period": f"{period[:4]}-{period[4:6]}" if period else None}
    data, ing, stale = kvcache.cached(f"infl:weights7060:{month}", WEIGHTS_TTL, fetch)
    return {**data, "ingested_at": ing, "stale": stale}


def build(months: int) -> dict:
    codes = [HEADLINE, HEADLINE_12M, DIFFUSION] + [g[0] for g in GROUPS] + [c[0] for c in CORES] + [p[0] for p in PARTS]
    with ThreadPoolExecutor(max_workers=6) as ex:
        sgs = dict(ex.map(_sgs, codes))
        us = dict(ex.map(_fred, [u[0] for u in US]))
    notes, ingested = [], []
    for code, s in sgs.items():
        if s.get("ingested_at"):
            ingested.append(s["ingested_at"])
        if s.get("error"):
            notes.append({"pt": f"SGS {code}: {s['error']}" + (" (cópia em cache)" if s["obs"] else ""),
                          "en": f"SGS {code}: {s['error']}" + (" (cached copy)" if s["obs"] else "")})
    M = {c: monthly(s["obs"]) for c, s in sgs.items()}
    head = M[HEADLINE]
    if not head:
        raise SourceError("BCB SGS", "IPCA (SGS 433) indisponível / IPCA (SGS 433) unavailable")
    last = max(head)
    window = [prev_ym(last, k) for k in range(months - 1, -1, -1)]

    try:
        w = _weights(last)
    except SourceError as e:
        w = {"weights": {}, "period": None, "stale": True}
        notes.append({"pt": f"Pesos do IPCA (SIDRA 7060) de {last} indisponíveis: {e} — contribuições em branco.",
                      "en": f"IPCA weights (SIDRA 7060) for {last} unavailable: {e} — contributions left blank."})
    else:
        if w.get("period") != last:  # never multiply this month's changes by another month's weights
            notes.append({"pt": f"Pesos do IPCA de {last} ainda não disponíveis no SIDRA 7060 — contribuições em branco.",
                          "en": f"IPCA weights for {last} not yet in SIDRA 7060 — contributions left blank."})
            w = {"weights": {}, "period": None, "stale": w.get("stale")}

    def row(m: dict, extra: dict) -> dict:
        lm = max(m) if m else None
        return {**extra, "last_month": lm, "m": m.get(last), "acc12": acc(m, last), "ytd": ytd(m, last),
                "acc12_prev": acc(m, prev_ym(last)), "months": [m.get(k) for k in window]}

    groups = []
    for code, c315, pt, en in GROUPS:
        r = row(M[code], {"code": code, "name": pt, "name_en": en, "weight": w["weights"].get(c315)})
        r["contrib"] = r["weight"] * r["m"] / 100 if r["weight"] is not None and r["m"] is not None else None
        groups.append(r)
    cores = [row(M[code], {"code": code, "key": key, "name": pt, "name_en": en}) for code, key, pt, en in CORES]
    core5 = {}
    by_key = {c[1]: M[c[0]] for c in CORES}
    for k in sorted(set().union(*(by_key[x].keys() for x in CORE5))):
        vals = [by_key[x].get(k) for x in CORE5]
        if all(v is not None for v in vals):
            core5[k] = sum(vals) / len(vals)
    cores.append(row(core5, {"code": None, "key": "MED5", "name": "Média dos 5 (EX0, EX3, MS, DP, P55)",
                             "name_en": "Mean of 5 (EX0, EX3, MS, DP, P55)"}))
    parts = [row(M[code], {"code": code, "key": key, "name": pt, "name_en": en}) for code, key, pt, en in PARTS]
    headline = row(head, {"code": HEADLINE, "key": "IPCA", "name": "IPCA", "name_en": "IPCA"})
    official12 = M[HEADLINE_12M].get(last)
    diff = M[DIFFUSION]
    diff_hist = sorted(diff.items())
    diff_avg12 = (sum(diff[k] for k in diff if k > prev_ym(last, 12) and k <= last) / 12
                  if all(prev_ym(last, k) in diff for k in range(12)) else None)

    # history for the chart (12-month, compounded) — IPCA, mean of 5 cores, services, US CPI/core YoY
    chart = {"ipca": acc_series(head), "core5": acc_series(core5), "servicos": acc_series(M["10844"]),
             "ipca_m": sorted(head.items())}
    us_rows = []
    for sid, key, pt, en in US:
        s = us[sid]
        if s.get("ingested_at"):
            ingested.append(s["ingested_at"])
        idx = monthly(s["obs"])
        y, mm = yoy(idx), mom(idx)
        chart[f"us_{key}"] = y
        if s.get("error"):
            notes.append({"pt": f"FRED {sid}: {s['error']}", "en": f"FRED {sid}: {s['error']}"})
        us_rows.append({"code": sid, "key": key, "name": pt, "name_en": en, "last_month": y[-1][0] if y else None,
                        "yoy": y[-1][1] if y else None, "yoy_prev": y[-2][1] if len(y) > 1 else None,
                        "mom": mm[-1][1] if mm else None,
                        "ann3m": ((idx[y[-1][0]] / idx[prev_ym(y[-1][0], 3)]) ** 4 - 1) * 100
                                 if y and prev_ym(y[-1][0], 3) in idx else None})
    lagging = [g["name"] for g in groups + cores[:-1] + parts if g["last_month"] and g["last_month"] < last]
    if lagging:
        notes.append({"pt": f"Sem o dado de {last} ainda: {', '.join(lagging)}.",
                      "en": f"No {last} print yet: {', '.join(lagging)}."})
    return {"last": last, "window": window, "headline": {**headline, "acc12_official": official12},
            "groups": groups, "cores": cores, "parts": parts,
            "diffusion": {"last": diff.get(last), "avg12": diff_avg12, "hist": diff_hist[-(months * 3):]},
            "us": us_rows, "chart": chart, "target": TARGET, "weights_period": w.get("period"),
            "notes": notes, "ingested_at": min(ingested) if ingested else None,
            "stale": any(s.get("stale") for s in sgs.values()) or any(s.get("stale") for s in us.values())}


def h_infl(q):
    v = q.get("months") or ""
    months = int(v) if v.isdigit() else MONTHS_DEFAULT
    if not MONTHS_MIN <= months <= MONTHS_MAX:
        raise ValueError(f"months deve ser um inteiro entre {MONTHS_MIN} e {MONTHS_MAX} / months must be an integer between {MONTHS_MIN} and {MONTHS_MAX}")
    data, ingested, stale = kvcache.cached(f"infl:v2:{months}:{date.today().isoformat()}", CACHE_TTL, lambda: build(months))
    return {**data, "computed_at": ingested, "stale": stale or data["stale"]}


def h_bei(q):
    """Breakeven from CURVE BR's data; an honest 'unavailable' payload when Tesouro/DI1 cannot be read."""
    from . import curves
    try:
        c = curves.br_curve()
    except (SourceError, LookupError) as e:
        return {"available": False, "rows": [], "error": str(e),
                "note": {"pt": "Breakeven indisponível: requer Tesouro Direto e DI1 (brapi Pro). " + str(e),
                         "en": "Breakeven unavailable: needs Tesouro Direto and DI1 (brapi Pro). " + str(e)}}
    return {"available": True, "rows": bei_pairs(c.get("titles") or []), "td_date": c.get("td_date"), "di_date": c.get("date"),
            "sources": c.get("sources"), "fixture": c.get("fixture"),
            "note": {"pt": "Inflação implícita = (1 + nominal) / (1 + real) − 1. Contra DI1: taxa DI1 flat-forward (DU/252) no vencimento "
                           "do IPCA+. Contra Tesouro: taxa prefixada (LTN/NTN-F) interpolada linearmente em dias úteis, só dentro do "
                           "intervalo de vencimentos prefixados. Mistura títulos com e sem cupom e inclui prêmio de risco "
                           "inflacionário/liquidez — não é expectativa pura.",
                     "en": "Implied inflation = (1 + nominal) / (1 + real) − 1. Vs DI1: DI1 flat-forward rate (DU/252) at the IPCA+ "
                           "maturity. Vs Tesouro: prefixado (LTN/NTN-F) rate interpolated linearly in business days, only inside the "
                           "prefixado maturity range. Mixes coupon and zero-coupon titles and includes inflation-risk/liquidity "
                           "premia — not a pure expectation."}}


ROUTES_GET = [(r"^/api/infl$", h_infl), (r"^/api/infl/bei$", h_bei)]
