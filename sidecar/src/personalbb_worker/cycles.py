"""CYCL: business-cycle quadrant per country (Recuperação / Expansão / Desaceleração / Recessão).

Data: OECD Composite Leading Indicators, amplitude adjusted (long-term trend = 100), monthly, through FRED
(series <ISO3>LOLITOAASTSAM; every id in COUNTRIES was checked against FRED on 2026-10-31 and returned data up to
2026-09 — the normalised *LOLITONOSTSAM ids and the zone aggregates EA19/OECD/OECDE stopped in 2023–24 or are empty,
so they are not used). Brazil also gets an activity line from IBC-Br (BCB SGS 24364, seasonally adjusted): its gap to
a one-sided Hodrick–Prescott trend (λ = 129 600, monthly; each month's trend is estimated with data up to that month
only, so the latest point is not revised by later data inside this calculation), in % — a different measure from the
CLI, shown as its own point.

Quadrant: x = level − 100 (CLI above or below its trend; IBC-Br: gap in %), y = 6-month change of that level
(momentum). Phases: Expansão x ≥ 0, y ≥ 0; Desaceleração x ≥ 0, y < 0; Recessão x < 0, y < 0; Recuperação x < 0, y ≥ 0.
`months` = consecutive months in the current phase (counting the last one). OECD publishes with a ~1–2 month lag:
each row carries its own last date.

GET /api/cycl?trail=12 → {countries: [...], asof, notes, ingested_at}
"""

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import kvcache
from .net import SourceError
from .sources import bcb, fred

YEARS = 15                 # history fetched per series (months-in-phase can run long)
MOM = 6                    # momentum window, months
TRAIL_DEFAULT, TRAIL_MAX = 12, 36
HP_LAMBDA = 129600.0       # Ravn–Uhlig monthly
HP_MIN = 36                # months of data before the first one-sided HP trend
IBC_CODE = "24364"
CACHE_TTL = 15 * 60          # assembled payload; the series themselves are cached 6 h by fred.py / bcb.py (a failed one retries)

# (code, FRED id, pt, en, group) — groups drive the "All" filter in the UI.
COUNTRIES = [
    ("USA", "USALOLITOAASTSAM", "EUA", "United States", "dm"),
    ("BRA", "BRALOLITOAASTSAM", "Brasil", "Brazil", "em"),
    ("CHN", "CHNLOLITOAASTSAM", "China", "China", "em"),
    ("DEU", "DEULOLITOAASTSAM", "Alemanha", "Germany", "dm"),
    ("JPN", "JPNLOLITOAASTSAM", "Japão", "Japan", "dm"),
    ("GBR", "GBRLOLITOAASTSAM", "Reino Unido", "United Kingdom", "dm"),
    ("FRA", "FRALOLITOAASTSAM", "França", "France", "dm"),
    ("ITA", "ITALOLITOAASTSAM", "Itália", "Italy", "dm"),
    ("ESP", "ESPLOLITOAASTSAM", "Espanha", "Spain", "dm"),
    ("CAN", "CANLOLITOAASTSAM", "Canadá", "Canada", "dm"),
    ("AUS", "AUSLOLITOAASTSAM", "Austrália", "Australia", "dm"),
    ("KOR", "KORLOLITOAASTSAM", "Coreia do Sul", "South Korea", "em"),
    ("IND", "INDLOLITOAASTSAM", "Índia", "India", "em"),
    ("MEX", "MEXLOLITOAASTSAM", "México", "Mexico", "em"),
    ("IDN", "IDNLOLITOAASTSAM", "Indonésia", "Indonesia", "em"),
    ("TUR", "TURLOLITOAASTSAM", "Turquia", "Turkey", "em"),
    ("ZAF", "ZAFLOLITOAASTSAM", "África do Sul", "South Africa", "em"),
    ("G7", "G7LOLITOAASTSAM", "G7", "G7", "agg"),
]
PHASES = {"recovery": ("Recuperação", "Recovery"), "expansion": ("Expansão", "Expansion"),
          "slowdown": ("Desaceleração", "Slowdown"), "recession": ("Recessão", "Recession")}


# ------------------------------------------------------------------ pure helpers

def phase(x: float, y: float) -> str:
    if x >= 0:
        return "expansion" if y >= 0 else "slowdown"
    return "recovery" if y >= 0 else "recession"


def points(obs: list[tuple[str, float]], base: float = 100.0, mom: int = MOM) -> list[tuple[str, float, float, float]]:
    """[(date, level, x, y)] from monthly (date, level) pairs: x = level − base, y = level − level 6 months earlier.
    The momentum lag is by calendar month (a missing month leaves no point rather than a longer window)."""
    by = {d[:7]: v for d, v in obs if v is not None}
    out = []
    for d, v in obs:
        if v is None:
            continue
        y0, m0 = int(d[:4]), int(d[5:7]) - mom
        while m0 <= 0:
            y0, m0 = y0 - 1, m0 + 12
        prev = by.get(f"{y0:04d}-{m0:02d}")
        if prev is None:
            continue
        out.append((d, v, v - base, v - prev))
    return out


def run_length(phases: list[str]) -> tuple[int, str | None]:
    """(months in the current phase, the phase before it — None when the whole history is one run)."""
    if not phases:
        return 0, None
    cur, n = phases[-1], 0
    for p in reversed(phases):
        if p != cur:
            return n, p
        n += 1
    return n, None


def hp_trend(y: list[float], lam: float = HP_LAMBDA) -> list[float]:
    """Two-sided Hodrick–Prescott trend: solves (I + λ D'D) τ = y, D the second-difference operator.
    The system is symmetric pentadiagonal; solved by banded Gaussian elimination (no pivoting needed: SPD)."""
    n = len(y)
    if n < 3:
        return list(y)
    # bands of A = I + λ D'D: a0 main, a1 first off-diagonal, a2 second off-diagonal
    if n == 3:
        a0 = [1 + lam, 1 + 4 * lam, 1 + lam]
        a1 = [-2 * lam, -2 * lam]
    else:
        a0 = [1 + lam * c for c in [1, 5] + [6] * (n - 4) + [5, 1]]
        a1 = [-2 * lam] + [-4 * lam] * (n - 3) + [-2 * lam]
    a2 = [lam] * (n - 2)
    # full band storage rows: for i, columns i-2..i+2
    m = [[0.0] * 5 for _ in range(n)]
    for i in range(n):
        m[i][2] = a0[i]
        if i + 1 < n:
            m[i][3] = a1[i]
            m[i + 1][1] = a1[i]
        if i + 2 < n:
            m[i][4] = a2[i]
            m[i + 2][0] = a2[i]
    b = list(y)
    for k in range(n):  # forward elimination within the band
        piv = m[k][2]
        for r in (1, 2):
            i = k + r
            if i >= n:
                break
            f = m[i][2 - r] / piv
            if f == 0:
                continue
            for c in range(0, 3):  # columns k..k+2 of row k → row i offsets
                col = k + c
                if col >= n:
                    break
                m[i][col - i + 2] -= f * m[k][c + 2]
            b[i] -= f * b[k]
    x = [0.0] * n
    for k in range(n - 1, -1, -1):
        s = b[k]
        for c in (1, 2):
            if k + c < n:
                s -= m[k][2 + c] * x[k + c]
        x[k] = s / m[k][2]
    return x


def one_sided_gap(obs: list[tuple[str, float]], lam: float = HP_LAMBDA, start: int = HP_MIN) -> list[tuple[str, float]]:
    """Real-time HP gap in % (100 × (ln y − ln τ)): month t uses the trend fitted to data up to t only."""
    vals = [(d, v) for d, v in obs if v is not None and v > 0]
    logs = [math.log(v) for _, v in vals]
    out = []
    for t in range(start - 1, len(vals)):
        tr = hp_trend(logs[: t + 1], lam)
        out.append((vals[t][0], 100.0 * (logs[t] - tr[-1])))
    return out


def summarise(pts: list[tuple[str, float, float, float]], trail: int) -> dict | None:
    if not pts:
        return None
    phs = [phase(x, y) for _, _, x, y in pts]
    months, prev = run_length(phs)
    d, lvl, x, y = pts[-1]
    tail = pts[-(trail + 1):]
    return {"date": d, "level": lvl, "x": x, "y": y, "phase": phs[-1], "months": months, "prev_phase": prev,
            "since": pts[-months][0], "trail": [[p[0], round(p[2], 4), round(p[3], 4)] for p in tail],
            "spark": [round(p[1], 3) for p in pts[-36:]],
            "x_pctl": _pctl([p[2] for p in pts], x)}


def _pctl(xs: list[float], v: float) -> float | None:
    return (sum(1 for a in xs if a <= v) / len(xs)) if xs else None


# ------------------------------------------------------------------ fetch + assemble

def _fetch_cli(row) -> tuple:
    code, sid = row[0], row[1]
    try:
        s = fred.series(sid, YEARS)
        obs = [(o["date"], o["value"]) for o in s["obs"]]
        return row, obs, s.get("ingested_at"), s.get("stale"), s.get("error")
    except SourceError as e:
        return row, [], None, True, str(e)


def build(trail: int = TRAIL_DEFAULT) -> dict:
    notes = []
    rows = []
    ingested = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(_fetch_cli, COUNTRIES))
    for (code, sid, pt, en, grp), obs, ing, stale, err in res:
        s = summarise(points(obs), trail)
        if ing:
            ingested.append(ing)
        if not s:
            notes.append({"pt": f"{pt}: sem dados do CLI ({sid}){' — ' + err if err else ''}.",
                          "en": f"{en}: no CLI data ({sid}){' — ' + err if err else ''}."})
            continue
        rows.append({"code": code, "name": pt, "name_en": en, "group": grp, "kind": "cli", "series": f"FRED:{sid}",
                     "source": "OECD CLI via FRED", "stale": bool(stale), "error": err if stale else None, **s})
    # Brazil activity: IBC-Br real-time HP gap
    try:
        b = bcb.series(IBC_CODE, 25)
        obs = [(o["date"], o["value"]) for o in b["obs"]]
        gap = one_sided_gap(obs)
        s = summarise(points(gap, base=0.0), trail)
        if s:
            if b.get("ingested_at"):
                ingested.append(b["ingested_at"])
            rows.append({"code": "BRA-IBC", "name": "Brasil (IBC-Br)", "name_en": "Brazil (IBC-Br)", "group": "em",
                         "kind": "ibc", "series": f"SGS:{IBC_CODE}", "source": "BCB SGS 24364 (IBC-Br dessaz.)",
                         "stale": bool(b.get("stale")), "error": b.get("error"), **s})
        else:
            notes.append({"pt": "IBC-Br: histórico insuficiente para o hiato.", "en": "IBC-Br: not enough history for the gap."})
    except SourceError as e:
        notes.append({"pt": f"IBC-Br indisponível: {e}", "en": f"IBC-Br unavailable: {e}"})
    if not rows:
        raise SourceError("FRED", "nenhuma série de ciclo disponível (FRED_API_KEY configurada?) / no cycle series available (is FRED_API_KEY set?)")
    asof = max(r["date"] for r in rows if r["kind"] == "cli") if any(r["kind"] == "cli" for r in rows) else None
    lag = [r["code"] for r in rows if r["kind"] == "cli" and asof and r["date"] < asof]
    if lag:
        notes.append({"pt": f"Defasados em relação a {asof[:7]}: {', '.join(lag)}.",
                      "en": f"Behind {asof[:7]}: {', '.join(lag)}."})
    return {"countries": rows, "asof": asof, "mom_months": MOM, "trail": trail, "notes": notes,
            "ingested_at": min(ingested) if ingested else None,
            "phases": {k: {"pt": v[0], "en": v[1]} for k, v in PHASES.items()}}


def h_cycl(q):
    v = q.get("trail") or ""
    trail = int(v) if v.isdigit() else TRAIL_DEFAULT
    if not 1 <= trail <= TRAIL_MAX:
        raise ValueError(f"trail deve ser um inteiro entre 1 e {TRAIL_MAX} / trail must be an integer between 1 and {TRAIL_MAX}")
    key = f"cycl:v1:{trail}:{date.today().isoformat()}"
    data, ingested, stale = kvcache.cached(key, CACHE_TTL, lambda: build(trail))
    return {**data, "computed_at": ingested, "stale": stale or any(r.get("stale") for r in data["countries"])}


ROUTES_GET = [(r"^/api/cycl$", h_cycl)]
