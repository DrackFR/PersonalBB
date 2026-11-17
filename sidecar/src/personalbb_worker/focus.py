"""FOCUS (ECFC): BCB Focus market expectations.

Four views over the same survey: the weekly report table (median now, one and four weeks earlier,
weekly behaviour, respondents, 5-business-day median), the Selic path by Copom meeting, monthly
expectations with the 12-month-ahead inflation, and the daily history of any annual expectation.
The survey is computed daily but released weekly, so "now" is the latest survey date, not today.
"""

import bisect
import random
from datetime import date, timedelta

from . import config, fixtures
from .calendar_br import is_business_day
from .kvcache import cached
from .net import SourceError
from .sources import bcb_olinda as O

TTL = 3 * 3600
WEEKS = 13  # weekly behaviour is counted back at most this many weeks
STATS = "Media,Mediana,DesvioPadrao,Minimo,Maximo,numeroRespondentes"
ANNUAL = f"Indicador,IndicadorDetalhe,Data,DataReferencia,{STATS}"

# key, Indicador, IndicadorDetalhe, label pt, label en, unit, row of the Focus report's main table
INDICATORS = [
    ("IPCA", "IPCA", None, "IPCA (variação %)", "IPCA (% change)", "%", True),
    ("PIB", "PIB Total", None, "PIB Total (variação % sobre ano anterior)", "GDP (% change y/y)", "%", True),
    ("CAMBIO", "Câmbio", None, "Câmbio (R$/US$)", "Exchange rate (BRL/USD)", "R$/US$", True),
    ("SELIC", "Selic", None, "Selic (% a.a.)", "Selic (% p.a.)", "% a.a.", True),
    ("IGPM", "IGP-M", None, "IGP-M (variação %)", "IGP-M (% change)", "%", True),
    ("IPCAADM", "IPCA Administrados", None, "IPCA Administrados (variação %)", "IPCA regulated prices (% change)", "%", True),
    ("CC", "Conta corrente", None, "Conta corrente (US$ bilhões)", "Current account (US$ bn)", "US$ bi", True),
    ("BC", "Balança comercial", "Saldo", "Balança comercial (US$ bilhões)", "Trade balance (US$ bn)", "US$ bi", True),
    ("IDP", "Investimento direto no país", None, "Investimento direto no país (US$ bilhões)", "Direct investment in Brazil (US$ bn)", "US$ bi", True),
    ("DLSP", "Dívida líquida do setor público", None, "Dívida líquida do setor público (% do PIB)", "Public sector net debt (% of GDP)", "% PIB", True),
    ("PRIM", "Resultado primário", None, "Resultado primário (% do PIB)", "Primary balance (% of GDP)", "% PIB", True),
    ("NOM", "Resultado nominal", None, "Resultado nominal (% do PIB)", "Nominal balance (% of GDP)", "% PIB", True),
    ("DBGG", "Dívida bruta do governo geral", None, "Dívida bruta do governo geral (% do PIB)", "General government gross debt (% of GDP)", "% PIB", False),
    ("DESOC", "Taxa de desocupação", None, "Taxa de desocupação (%)", "Unemployment rate (%)", "%", False),
    ("IPCALIV", "IPCA Livres", None, "IPCA Livres (variação %)", "IPCA market prices (% change)", "%", False),
    ("IPCASERV", "IPCA Serviços", None, "IPCA Serviços (variação %)", "IPCA services (% change)", "%", False),
    ("IPCAIND", "IPCA Bens industrializados", None, "IPCA Bens industrializados (variação %)", "IPCA industrial goods (% change)", "%", False),
    ("IPCAALIM", "IPCA Alimentação no domicílio", None, "IPCA Alimentação no domicílio (variação %)", "IPCA food at home (% change)", "%", False),
    ("PIBAGRO", "PIB Agropecuária", None, "PIB Agropecuária (variação %)", "GDP agriculture (% change)", "%", False),
    ("PIBIND", "PIB Indústria", None, "PIB Indústria (variação %)", "GDP industry (% change)", "%", False),
    ("PIBSERV", "PIB Serviços", None, "PIB Serviços (variação %)", "GDP services (% change)", "%", False),
    ("PIBFAM", "PIB Despesa de consumo das famílias", None, "PIB Consumo das famílias (variação %)", "GDP household consumption (% change)", "%", False),
    ("PIBGOV", "PIB Despesa de consumo da administração pública", None, "PIB Consumo do governo (variação %)", "GDP government consumption (% change)", "%", False),
    ("PIBFBCF", "PIB Formação Bruta de Capital Fixo", None, "PIB Formação bruta de capital fixo (variação %)", "GDP fixed investment (% change)", "%", False),
    ("PIBEXP", "PIB Exportação de bens e serviços", None, "PIB Exportações (variação %)", "GDP exports (% change)", "%", False),
    ("PIBIMP", "PIB Importação de bens e serviços", None, "PIB Importações (variação %)", "GDP imports (% change)", "%", False),
    ("EXP", "Balança comercial", "Exportações", "Exportações (US$ bilhões)", "Exports (US$ bn)", "US$ bi", False),
    ("IMP", "Balança comercial", "Importações", "Importações (US$ bilhões)", "Imports (US$ bn)", "US$ bi", False),
]
BY_KEY = {i[0]: i for i in INDICATORS}
# Indicators with monthly expectations (ExpectativaMercadoMensais).
MONTHLY = ["IPCA", "IPCALIV", "IPCASERV", "IPCAIND", "IPCAALIM", "IPCAADM", "IGPM", "CAMBIO", "DESOC"]


def _meta(source_label: str) -> dict:
    return {"source": source_label, "url": O.URL_FOCUS}


# ------------------------------------------------------------------ pure helpers

def on_or_before(points: dict[str, float], day: str):
    """Value on the latest date <= day (points keyed by ISO date)."""
    dates = sorted(points)
    i = bisect.bisect_right(dates, day)
    return points[dates[i - 1]] if i else None


def weekly(points: dict[str, float], asof: date, weeks: int = WEEKS) -> list:
    """Values now, one week ago, … `weeks` weeks ago (each on or before that day)."""
    return [on_or_before(points, (asof - timedelta(days=7 * k)).isoformat()) for k in range(weeks + 1)]


def streak(vals: list) -> dict:
    """Focus "comportamento semanal": direction of the last weekly change and for how many consecutive
    weeks the median has moved that way (= counts unchanged weeks). Compared at the report's 2 decimals.
    capped = the run fills the whole window, so it may be longer than n."""
    r = [round(v, 2) if v is not None else None for v in vals]
    if len(r) < 2 or r[0] is None or r[1] is None:
        return {"dir": None, "n": 0, "capped": False}
    sgn = lambda a, b: (a > b) - (a < b)  # noqa: E731
    d, n = sgn(r[0], r[1]), 1
    for k in range(1, len(r) - 1):
        if r[k] is None or r[k + 1] is None or sgn(r[k], r[k + 1]) != d:
            break
        n += 1
    return {"dir": d, "n": n, "capped": n == len(r) - 1}


def summary(rows0: list[dict], rows5: list[dict], asof: str) -> dict:
    """The report table from baseCalculo-0 rows over several weeks and baseCalculo-1 rows on `asof`."""
    day = date.fromisoformat(asof)
    years = [str(day.year + i) for i in range(4)]
    series: dict[tuple, dict[str, dict]] = {}
    for r in rows0:
        if r["Data"] <= asof:
            series.setdefault((r["Indicador"], r.get("IndicadorDetalhe"), r["DataReferencia"]), {})[r["Data"]] = r
    five = {(r["Indicador"], r.get("IndicadorDetalhe"), r["DataReferencia"]): r for r in rows5}
    rows = []
    for key, ind, det, pt, en, unit, main in INDICATORS:
        cells = {}
        for y in years:
            pts = series.get((ind, det, y))
            if not pts:
                continue
            w = weekly({d: r["Mediana"] for d, r in pts.items()}, day)
            last = pts[max(pts)]
            f = five.get((ind, det, y))
            cells[y] = {"now": w[0], "w1": w[1], "w4": w[4], "streak": streak(w), "date": last["Data"],
                        "resp": last["numeroRespondentes"], "mean": last["Media"], "sd": last["DesvioPadrao"],
                        "min": last["Minimo"], "max": last["Maximo"],
                        "now5": f["Mediana"] if f else None, "resp5": f["numeroRespondentes"] if f else None}
        rows.append({"key": key, "label": [pt, en], "unit": unit, "main": main, "cells": cells})
    return {"date": asof, "years": years, "rows": rows}


def _meeting_key(m: str) -> tuple[int, int]:
    n, y = m.lstrip("R").split("/")  # "R6/2028"
    return int(y), int(n)


def path(rows: list[dict]) -> dict:
    """Selic median by Copom meeting on the latest survey date and four weeks earlier."""
    if not rows:
        return {"date": None, "meetings": []}
    asof = max(r["Data"] for r in rows)
    w4 = (date.fromisoformat(asof) - timedelta(days=28)).isoformat()
    by: dict[str, dict[str, dict]] = {}
    for r in rows:
        by.setdefault(r["Reuniao"], {})[r["Data"]] = r
    out = []
    for m in sorted(by, key=_meeting_key):
        pts = by[m]
        if asof not in pts:
            continue  # meeting already held (no longer surveyed)
        r = pts[asof]
        before = on_or_before({d: x["Mediana"] for d, x in pts.items()}, w4)
        out.append({"meeting": m, "median": r["Mediana"], "w4": before, "mean": r["Media"], "sd": r["DesvioPadrao"],
                    "min": r["Minimo"], "max": r["Maximo"], "resp": r["numeroRespondentes"]})
    return {"date": asof, "w4_date": w4, "meetings": out}


def _month_key(m: str) -> tuple[int, int]:
    mm, yy = m.split("/")  # "10/2026"
    return int(yy), int(mm)


def months(rows: list[dict]) -> dict:
    """Monthly medians on the latest survey date and four weeks earlier, by reference month."""
    if not rows:
        return {"date": None, "months": []}
    asof = max(r["Data"] for r in rows)
    w4 = (date.fromisoformat(asof) - timedelta(days=28)).isoformat()
    by: dict[str, dict[str, dict]] = {}
    for r in rows:
        by.setdefault(r["DataReferencia"], {})[r["Data"]] = r
    out = []
    for m in sorted(by, key=_month_key):
        pts = by[m]
        if asof not in pts:
            continue
        r = pts[asof]
        out.append({"month": m, "median": r["Mediana"], "w4": on_or_before({d: x["Mediana"] for d, x in pts.items()}, w4),
                    "mean": r["Media"], "sd": r["DesvioPadrao"], "min": r["Minimo"], "max": r["Maximo"],
                    "resp": r["numeroRespondentes"]})
    return {"date": asof, "w4_date": w4, "months": out}


# ------------------------------------------------------------------ fixtures (synthetic, labelled FIXTURE)

def _fixture_days(n_days: int) -> list[str]:
    end = date.today()
    while not is_business_day(end) or end.weekday() != 4:  # last Friday, like a released survey
        end -= timedelta(days=1)
    d, out = end - timedelta(days=n_days), []
    while d <= end:
        if is_business_day(d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _walk(seed: str, days: list[str], base: float, vol: float) -> dict[str, float]:
    rng, v, out = random.Random(seed), base, {}
    for d in days:
        if rng.random() < 0.3:
            v += rng.gauss(0, vol)
        out[d] = round(v, 2)
    return out


def _stat(d: str, med: float, n: int, **extra) -> dict:
    return {"Data": d, "Mediana": med, "Media": round(med + 0.01, 4), "DesvioPadrao": round(abs(med) * 0.05 + 0.1, 4),
            "Minimo": round(med * 0.8, 4), "Maximo": round(med * 1.2, 4), "numeroRespondentes": n, **extra}


_FIX_BASE = {"IPCA": 4.5, "PIB": 2.0, "CAMBIO": 5.4, "SELIC": 12.0, "IGPM": 4.0, "IPCAADM": 4.2, "CC": -60.0, "BC": 70.0,
             "IDP": 70.0, "DLSP": 68.0, "PRIM": -0.5, "NOM": -8.0, "DBGG": 80.0, "DESOC": 6.0}


def _fixture_annual(days: list[str], base: int) -> list[dict]:
    y0 = date.fromisoformat(days[-1]).year
    out = []
    for key, ind, det, *_ in INDICATORS:
        b = _FIX_BASE.get(key, 2.5)
        for i in range(4):
            for d, v in _walk(f"{key}{i}{base}", days, b + i * 0.1, abs(b) * 0.01 + 0.02).items():
                out.append(_stat(d, v, 90 - 30 * base, Indicador=ind, IndicadorDetalhe=det, DataReferencia=str(y0 + i)))
    return out


# ------------------------------------------------------------------ handlers

def _base(q) -> int:
    b = str(q.get("base") or "0")
    if b not in ("0", "1"):
        raise ValueError("base deve ser 0 (30 dias) ou 1 (5 dias úteis) / base must be 0 (30 days) or 1 (5 business days)")
    return int(b)


def _load_summary() -> dict:
    since = date.today() - timedelta(days=7 * WEEKS + 21)
    lo = since.year if since.month == 12 else date.today().year  # January: the latest survey may be December's
    years = f"DataReferencia ge '{lo}' and DataReferencia le '{lo + 4}'"
    rows0 = O.focus("ExpectativasMercadoAnuais", f"Data ge '{since.isoformat()}' and baseCalculo eq 0 and {years}", ANNUAL)
    if not rows0:
        raise SourceError(O.SOURCE_FOCUS, "nenhuma expectativa anual no período / no annual expectations in the period")
    asof = max(r["Data"] for r in rows0)
    rows5 = O.focus("ExpectativasMercadoAnuais", f"Data eq '{asof}' and baseCalculo eq 1 and {years}", ANNUAL)
    return summary(rows0, rows5, asof)


def h_summary(q):
    if config.MODE == "fixtures":
        days = _fixture_days(7 * WEEKS + 21)
        return {**summary(_fixture_annual(days, 0), [r for r in _fixture_annual(days, 1) if r["Data"] == days[-1]], days[-1]),
                **_meta(fixtures.SOURCE), "ingested_at": None, "stale": False, "fixture": True}
    data, ingested, stale = cached("focus:summary", TTL, _load_summary)
    return {**data, **_meta(O.SOURCE_FOCUS), "ingested_at": ingested, "stale": stale}


def _current_selic() -> dict | None:
    from .sources import bcb
    try:
        obs = [o for o in bcb.series("432", 1)["obs"] if o["value"] is not None and o["date"] <= date.today().isoformat()]
        return obs[-1] if obs else None
    except Exception:
        return None


def h_copom(q):
    base = _base(q)
    if config.MODE == "fixtures":
        days = _fixture_days(50)
        y0 = date.fromisoformat(days[-1]).year
        rows = [_stat(d, v, 80, Reuniao=f"R{n}/{y}") for y in (y0, y0 + 1) for n in range(1, 9)
                for d, v in _walk(f"R{n}{y}", days, 12.0 - (y - y0) * 1.0 - n * 0.1, 0.1).items()]
        return {**path(rows), "base": base, "selic": None, **_meta(fixtures.SOURCE), "ingested_at": None, "stale": False, "fixture": True}
    since = (date.today() - timedelta(days=50)).isoformat()
    data, ingested, stale = cached(f"focus:copom:{base}", TTL, lambda: path(O.focus(
        "ExpectativasMercadoSelic", f"Data ge '{since}' and baseCalculo eq {base}", f"Data,Reuniao,{STATS}")))
    return {**data, "base": base, "selic": _current_selic(), **_meta(O.SOURCE_FOCUS), "ingested_at": ingested, "stale": stale}


def h_monthly(q):
    base = _base(q)
    key = (q.get("ind") or "IPCA").upper()
    if key not in MONTHLY:
        raise ValueError(f"expectativas mensais: {' '.join(MONTHLY)} / monthly expectations: {' '.join(MONTHLY)}")
    ind = BY_KEY[key][1]
    if config.MODE == "fixtures":
        days = _fixture_days(50)
        y0 = date.fromisoformat(days[-1]).year
        rows = [_stat(d, v, 80, DataReferencia=f"{m:02d}/{y}") for y in (y0, y0 + 1) for m in range(1, 13)
                for d, v in _walk(f"{key}{m}{y}", days, 0.35, 0.03).items()]
        ahead = [_stat(d, v, 80, Indicador=i) for i in ("IPCA", "IGP-M") for d, v in _walk(i, days, 4.0, 0.05).items()]
        src, ingested, stale = fixtures.SOURCE, None, False
    else:
        since = (date.today() - timedelta(days=50)).isoformat()

        def load():
            return {"rows": O.focus("ExpectativaMercadoMensais", f"Indicador eq '{ind}' and Data ge '{since}' and baseCalculo eq {base}",
                                    f"Data,DataReferencia,{STATS}"),
                    "ahead": O.focus("ExpectativasMercadoInflacao12Meses",
                                     f"Data ge '{since}' and baseCalculo eq {base} and Suavizada eq 'S'", f"Indicador,Data,{STATS}")}
        got, ingested, stale = cached(f"focus:monthly:{key}:{base}", TTL, load)
        rows, ahead, src = got["rows"], got["ahead"], O.SOURCE_FOCUS
    infl = {}
    for i in ("IPCA", "IGP-M"):
        pts = {r["Data"]: r for r in ahead if r["Indicador"] == i}
        if pts:
            last = pts[max(pts)]
            w4 = on_or_before({d: r["Mediana"] for d, r in pts.items()}, (date.fromisoformat(last["Data"]) - timedelta(days=28)).isoformat())
            infl[i] = {"date": last["Data"], "median": last["Mediana"], "w4": w4, "resp": last["numeroRespondentes"]}
    return {**months(rows), "key": key, "label": list(BY_KEY[key][3:5]), "unit": BY_KEY[key][5], "base": base, "ahead12": infl,
            **_meta(src), "ingested_at": ingested, "stale": stale, "fixture": src == fixtures.SOURCE}


def h_history(q, key):
    key = key.upper()
    if key not in BY_KEY:
        raise ValueError(f"indicador desconhecido: {key}. Use {' '.join(BY_KEY)} / unknown indicator: {key}. Use {' '.join(BY_KEY)}")
    _, ind, det, pt, en, unit, _ = BY_KEY[key]
    base = _base(q)
    ref = str(q.get("ref") or date.today().year)
    if not (ref.isdigit() and len(ref) == 4):
        raise ValueError("ref deve ser um ano (AAAA) / ref must be a year (YYYY)")
    if config.MODE == "fixtures":
        days = _fixture_days(720)
        obs = [_stat(d, v, 80) for d, v in _walk(f"{key}{ref}", days, _FIX_BASE.get(key, 2.5), abs(_FIX_BASE.get(key, 2.5)) * 0.01 + 0.02).items()]
        src, ingested, stale = fixtures.SOURCE, None, False
    else:
        filt = f"Indicador eq '{ind}' and DataReferencia eq '{ref}' and baseCalculo eq {base}"
        if det:
            filt += f" and IndicadorDetalhe eq '{det}'"
        obs, ingested, stale = cached(f"focus:hist:{key}:{ref}:{base}", TTL,
                                      lambda: O.focus("ExpectativasMercadoAnuais", filt, f"Data,{STATS}", "Data"))
        src = O.SOURCE_FOCUS
    if not obs:
        raise LookupError(f"Focus sem expectativas de {ind} para {ref} / Focus has no expectations for {ind} for {ref}")
    return {"key": key, "label": [pt, en], "unit": unit, "ref": ref, "base": base,
            "obs": [{"date": r["Data"], "median": r["Mediana"], "mean": r["Media"], "sd": r["DesvioPadrao"], "min": r["Minimo"],
                     "max": r["Maximo"], "resp": r["numeroRespondentes"]} for r in obs],
            **_meta(src), "ingested_at": ingested, "stale": stale, "fixture": src == fixtures.SOURCE}


def h_indicators(q):
    return {"indicators": [{"key": k, "label": [pt, en], "unit": u, "main": m, "monthly": k in MONTHLY}
                           for k, _, _, pt, en, u, m in INDICATORS]}


ROUTES_GET = [
    (r"^/api/focus/summary$", h_summary),
    (r"^/api/focus/copom$", h_copom),
    (r"^/api/focus/monthly$", h_monthly),
    (r"^/api/focus/history/([A-Za-z]+)$", h_history),
    (r"^/api/focus/indicators$", h_indicators),
]
