"""Forecast ablation (04) and announcement-clock event studies (17)."""

from __future__ import annotations

import difflib
import hashlib
import json
from collections import defaultdict
from datetime import timedelta
from statistics import fmean

from .altd_model import kpi_stats
from .lab_data_common import field, number, rows, stamp, unique


def _freeze(values):
    # Fingerprint the forecast actually available, independently of later published outcomes.
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()


def score_sources(data):
    """Compare an additive forecast with each component left out, holding the observations fixed."""
    kpi = field(data, "kpi")
    unit = field(data, "unit")
    cohort = {}
    cohorts = set()
    for obs in rows(data, "observations", required=True):
        uid = field(obs, "id")
        if obs.get("kpi", kpi) != kpi or obs.get("unit", unit) != unit:
            raise ValueError("kpi/unit: mantenha a mesma definição e unidade de KPI em toda a avaliação")
        cutoff = stamp(obs, "cutoff")
        planned = stamp(obs, "scheduled")
        lag = (planned - cutoff).total_seconds() / 86400
        if lag <= 0:
            raise ValueError("cutoff: o corte deve preceder a divulgação prevista (scheduled)")
        if stamp(obs, "baseline_at") > cutoff:
            raise ValueError("baseline_at: referência ainda indisponível no corte")
        base = number(obs, "baseline")
        published = stamp(obs, "released") if obs.get("released") else None
        if bool(published) != (obs.get("actual") not in ("", None)):
            raise ValueError("actual/released: informe a primeira divulgação e seu valor juntos")
        if published and published <= cutoff:
            raise ValueError("released: a divulgação ocorreu antes do corte e contaminaria a previsão")
        key = (field(obs, "company"), field(obs, "period"), planned - cutoff)
        if key in cohorts:
            raise ValueError("observations: horizonte duplicado para o mesmo período")
        revised = None
        if obs.get("revised") not in (None, ""):
            # A later revision is kept apart: the score uses the first release, as known at the time.
            if not published or stamp(obs, "revised_at") <= published:
                raise ValueError("revised_at: a revisão deve ser posterior à primeira divulgação")
            revised = number(obs, "revised")
        row = dict(id=uid, company=key[0], period=key[1], horizon_days=lag, cutoff=cutoff,
                   baseline=base, actual=number(obs, "actual") if published else None,
                   published=published, revised=revised, samples={}, late_inputs=[])
        for key2 in ("consensus", "own"):
            row[key2] = None
            if obs.get(key2) not in (None, ""):
                # Only a forecast dated up to the cut-off competes; a later one is listed, never used.
                if stamp(obs, key2 + "_at") <= cutoff:
                    row[key2] = number(obs, key2)
                else:
                    number(obs, key2)
                    row["late_inputs"].append(key2)
        unique(cohort, uid, row)
        cohorts.add(key)

    components = set()
    detail = []
    for signal in rows(data, "signals", required=True):
        uid, src = field(signal, "id"), field(signal, "source")
        if uid not in cohort:
            raise ValueError(f"signals: id {uid} sem observação correspondente")
        components.add(src)
        obs = cohort[uid]
        available = stamp(signal, "available")
        if signal.get("received"):
            available = max(available, stamp(signal, "received"))
        if signal.get("calibrated"):
            available = max(available, stamp(signal, "calibrated"))
        valid = available <= obs["cutoff"]
        value = number(signal, "value")
        weight = number(signal, "weight")
        impact = value * weight
        lead = (obs["published"] - available).total_seconds() / 86400 if obs["published"] else None
        # Anything that arrives after the cut-off cannot have informed the frozen forecast: explanatory only.
        sample = dict(id=uid, source=src, value=value, weight=weight, contribution=impact,
                      available=available.isoformat(), eligible=valid, lead_days=lead,
                      cost=number(signal, "cost", 0, lo=0),
                      status="disponível" if valid else "explicativa",
                      timing="antes do corte" if valid else "após a divulgação" if lead is not None and lead <= 0
                      else "após o corte")
        unique(obs["samples"], src, sample)
        detail.append(sample)
    if len(components) > 100:
        raise ValueError("signals: máximo de 100 fontes por avaliação")
    frozen, groups = [], defaultdict(list)
    for obs in cohort.values():
        selected = {src: s for src, s in obs["samples"].items() if s["eligible"]}
        forecast = obs["baseline"] + sum(s["contribution"] for s in selected.values())
        f = {k: obs[k] for k in ("id", "company", "period", "horizon_days", "baseline", "consensus", "own")}
        f.update(cutoff=obs["cutoff"].isoformat(), forecast=forecast, sources=", ".join(sorted(selected)))
        f["sha256"] = _freeze([kpi, unit, f, {k: {key: v for key, v in s.items() if key != "lead_days"}
                                            for k, s in selected.items()}])
        f.update(actual=obs["actual"], released=obs["published"].isoformat() if obs["published"] else None,
                 revised=obs["revised"],
                 revision=obs["revised"] - obs["actual"] if obs["revised"] is not None else None,
                 late_inputs=", ".join(obs["late_inputs"]),
                 late_sources=", ".join(sorted(k for k, v in obs["samples"].items() if not v["eligible"])))
        frozen.append(f)
        if obs["actual"] is not None:
            groups[(obs["company"], obs["horizon_days"])].append((f, selected, obs["samples"]))

    results = []
    for (company, horizon), exams in groups.items():
        for src in [None, *sorted(components)]:
            matched = [(f, signals) for f, signals, _ in exams if src is None or src in signals]
            actual = [f["actual"] for f, _ in matched]
            estimates = [f["forecast"] for f, _ in matched]
            without = [f["baseline"] if src is None else f["forecast"] - signals[src]["contribution"]
                       for f, signals in matched]
            model_mae = kpi_stats(actual, estimates)["mae"]
            without_mae = kpi_stats(actual, without)["mae"]
            samples = [r for _, sel in matched for name, r in sel.items() if src is None or src == name]
            summary = dict(company=company, horizon_days=horizon, source=src or "Todas × referência",
                           n=len(matched), total=len(exams), coverage=len(matched) / len(exams),
                           mae=model_mae, without_mae=without_mae,
                           reduction=without_mae - model_mae if matched else None,
                           lead_days=fmean(r["lead_days"] for r in samples) if samples else None,
                           late=sum(not r["eligible"] for _, _, sm in exams
                                    for key, r in sm.items() if not src or key == src),
                           cost=sum(r["cost"] for _, _, sm in exams for key, r in sm.items() if not src or key == src))
            revised = [(f["revised"], f["forecast"]) for f, _ in matched if f["revised"] is not None]
            summary["revised_n"] = len(revised)
            summary["revised_mae"] = fmean(abs(a - b) for a, b in revised) if revised else None
            for comp in ("consensus", "own"):
                tri = [(f["actual"], f["forecast"], f[comp]) for f, _ in matched if f[comp] is not None]
                summary[comp + "_n"] = len(tri)
                summary[comp + "_mae"] = fmean(abs(a - b) for a, _, b in tri) if tri else None
                summary[comp + "_model_mae"] = fmean(abs(a - b) for a, b, _ in tri) if tri else None
            results.append(summary)
    return {"kpi": kpi, "unit": unit, "comparison": results, "forecasts": frozen, "sources": detail,
            "interpretation": "Redução positiva = retirar a fonte aumentou o erro absoluto médio. Cada linha compara "
                              "apenas os pares em que a fonte entrou na previsão congelada (n pares de total). Fonte "
                              "que chegou depois do corte é explicativa e fica fora da previsão. Erro medido contra "
                              "a primeira divulgação; revised_mae mostra a revisão. Pesos são premissas externas."}


def _excerpt(old, new):
    if len(old) + len(new) > 60000:
        raise ValueError("Use trechos de comunicados de até 60 mil caracteres no total")
    before, after = old.split(), new.split()
    return [(op, " ".join(before[i:j]), " ".join(after[k:l]))
            for op, i, j, k, l in difflib.SequenceMatcher(None, before, after).get_opcodes() if op != "equal"]


def copom(data):
    """Windows use actual instrument sessions, allowing different calendars, overnight and holiday gaps."""
    window = timedelta(minutes=number(data, "minutes", 30, lo=1, hi=1440))
    calendars = defaultdict(list)
    for rec in rows(data, "sessions", required=True):
        left, right = stamp(rec, "open"), stamp(rec, "close")
        if left >= right:
            raise ValueError("sessions: abertura deve ser anterior ao fechamento")
        calendars[field(rec, "calendar")].append((left, right))
    for intervals in calendars.values():
        intervals.sort()
        if any(a[1] > b[0] for a, b in zip(intervals, intervals[1:])):
            raise ValueError("sessions: sessões sobrepostas no mesmo calendário")

    meetings = {}
    changes = []
    text_budget = 200_000
    for event in rows(data, "meetings", required=True, limit=500):
        uid = field(event, "id")
        announced = stamp(event, "published")
        implied_at = stamp(event, "implied_at")
        if implied_at >= announced:
            raise ValueError("implied_at: a taxa implícita deve anteceder a publicação")
        surprise = (number(event, "decision_pct") - number(event, "implied_pct")) * 100
        unique(meetings, uid, (announced, surprise, field(event, "source")))
        old, new = event.get("previous", ""), event.get("text", "")
        if not isinstance(old, str) or not isinstance(new, str):
            raise ValueError("previous/text: informe os comunicados como texto")
        text_budget -= len(old) + len(new)
        if text_budget < 0:
            raise ValueError("previous/text: até 200 mil caracteres somando todas as reuniões")
        if old and new:
            changes.extend({"meeting": uid, "change": op, "before": before, "after": after}
                           for op, before, after in _excerpt(old, new))

    series = defaultdict(dict)
    for rec in rows(data, "quotes", required=True):
        key = (field(rec, "calendar"), field(rec, "instrument"), field(rec, "type"))
        if key[0] not in calendars or key[2] not in ("rate_pct", "price"):
            raise ValueError("quotes: calendar deve existir em sessions e type ser rate_pct ou price")
        unique(series[key], stamp(rec, "at"), number(rec, "value", lo=1e-12 if key[2] == "price" else -1e6))
    news = [(stamp(r, "at"), field(r, "title")) for r in rows(data, "news", limit=5000)]
    if len(series) * len(meetings) > 5000 or len(meetings) * len(data["quotes"]) > 3_000_000:
        raise ValueError("quotes/meetings: restrinja o estudo a menos eventos ou séries")
    reactions, pool = [], defaultdict(list)
    for mid, (announcement, surprise, source) in meetings.items():
        for (cal, ticker, typ), values in series.items():
            prior = [s for s in calendars[cal] if s[0] < announcement]
            upcoming = [s for s in calendars[cal] if s[1] > announcement]
            result = dict(meeting=mid, source=source, published=announcement.isoformat(),
                          surprise_bp=surprise, instrument=ticker, calendar=cal,
                          unit="bp" if typ == "rate_pct" else "%")
            reactions.append(result)
            if not prior or not upcoming:
                result["status"] = "calendário insuficiente"
                continue
            pre_start, pre_end = prior[-1]
            post_start, post_end = upcoming[0]
            left = max(announcement, post_start)
            right = min(left + window, post_end)
            pre_limit = min(announcement, pre_end)
            before = max((t for t in values if max(pre_start, pre_limit - window) <= t <= pre_limit and
                          t < announcement), default=None)
            after = [t for t in values if left <= t <= right and t > announcement]
            result.update(next_session=left > announcement, window_open=left.isoformat(),
                          window_close=right.isoformat(), before=values.get(before),
                          before_at=before.isoformat() if before else None)
            if not before or not after:
                result["status"] = "sem negócios na janela"
                continue
            closing = max(after)
            competing = [title for t, title in news if before < t <= closing]
            move = ((values[closing] - values[before]) * 100 if typ == "rate_pct"
                    else (values[closing] / values[before] - 1) * 100)
            result.update(status="eventos concorrentes" if competing else "ok",
                          first_trade=min(after).isoformat(), after_at=closing.isoformat(),
                          after=values[closing], reaction=move, other_news=" | ".join(competing))
            if not competing:
                pool[(cal, ticker, typ)].append((surprise, move))
    return {"reactions": reactions, "changes": changes,
            "clean_windows": [_split(c, k, typ, v) for (c, k, typ), v in pool.items()],
            "interpretation": "Associação temporal, sem inferência causal. A surpresa é decisão menos taxa implícita; "
                              "a reação é o movimento observado. Com 3 ou mais janelas limpas, slope_per_bp mede a "
                              "reação por bp de surpresa e intercept a reprecificação sem surpresa. Os resumos "
                              "excluem janelas sem negócios ou com notícias concorrentes. Horários em UTC."}


def _split(cal, instrument, typ, pairs):
    """Least squares of reaction on surprise across clean windows: an association, not a causal estimate."""
    surprises = [s for s, _ in pairs]
    moves = [m for _, m in pairs]
    row = dict(calendar=cal, instrument=instrument, unit="bp" if typ == "rate_pct" else "%", n=len(pairs),
               mean=fmean(moves), mean_surprise_bp=fmean(surprises), slope_per_bp=None, intercept=None)
    xbar, ybar = row["mean_surprise_bp"], row["mean"]
    sxx = sum((x - xbar) ** 2 for x in surprises)
    if len(pairs) >= 3 and sxx > 1e-12:
        slope = sum((x - xbar) * (y - ybar) for x, y in pairs) / sxx
        row.update(slope_per_bp=slope, intercept=ybar - slope * xbar)
    return row
