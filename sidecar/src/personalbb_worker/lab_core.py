"""Point-in-time inputs and reproducible research. All functions are local and deterministic."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import random
import statistics


def stamp(value):
    if not isinstance(value, str):
        raise ValueError("Informe data ISO com hora e fuso.")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("A hora precisa de fuso explícito, como -03:00 ou Z.")
    return dt.astimezone(timezone.utc)


def day(value):
    return date.fromisoformat(str(value)).isoformat()


def num(v):
    if isinstance(v, bool) or not math.isfinite(float(v)):
        raise ValueError("Valor numérico finito obrigatório.")
    return float(v)


def label(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Campo de texto obrigatório.")
    return value.strip()


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def records(rows):
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Forneça uma tabela não vazia.")
    return rows


def universe(p):
    """A dated basket, never a backfill from today's members. Multiple revisions per stable instrument."""
    at = day(p["date"])
    index = label(p["index"]).upper()
    basis = p["basis"]
    if basis not in ("official", "reconstructed", "custom"):
        raise ValueError("basis: official, reconstructed ou custom")
    chosen = {}
    for r in records(p["members"]):
        if day(r["published"]) > at or day(r["start"]) > at:
            continue
        uid = label(r["instrument"])
        order = (r["start"], r["published"])
        if uid in chosen:
            if chosen[uid][0] == order and chosen[uid][1] != r:
                raise ValueError(f"Conflito de versões para {uid}.")
            if chosen[uid][0] >= order:
                continue
        chosen[uid] = order, r
    result = []
    for uid, (_, r) in chosen.items():
        if r.get("end") and day(r["end"]) <= at:
            continue
        if r.get("status") == "removed":
            continue
        w = None if r.get("weight") in ("", None) else num(r["weight"])
        if w is not None and not 0 <= w <= 1:
            raise ValueError("Pesos em frações de 0 a 1.")
        result.append(dict(instrument=uid, ticker=label(r["ticker"]).upper(), weight=w, published=r["published"],
                           start=r["start"], source=label(r["source"])))
    if not result:
        raise ValueError("Carteira indisponível na data. Não foi usada a carteira atual.")
    if len({r["ticker"] for r in result}) != len(result):
        raise ValueError("Código associado a dois instrumentos simultaneamente.")
    total = math.fsum(r["weight"] or 0 for r in result)
    if basis == "official" and (any(r["weight"] is None for r in result) or abs(total - 1) > .002):
        raise ValueError("Composição declarada oficial sem pesos completos. Use custom para uma amostra.")
    result.sort(key=lambda r: r["ticker"])
    name = index if basis == "official" else f"{index} · " + ("reconstruído por liquidez" if basis == "reconstructed" else "personalizado")
    return dict(index=index, name=name, date=at, basis=basis, count=len(result), weight=total, rows=result,
                fingerprint=digest(result), source=" / ".join(sorted({r["source"] for r in result})),
                provenance="Declaração do importador. Vigência [start, end). Corte ao fim do dia.")


def audit(p):
    cutoff = stamp(p["cutoff"])
    ttl = num(p.get("max_age_seconds", 900))
    tolerance = num(p.get("tolerance", 0))
    if ttl < 0 or tolerance < 0:
        raise ValueError("Idade e tolerância não podem ser negativas.")
    grouped, later, future = defaultdict(list), defaultdict(int), 0
    for r in records(p["observations"]):
        captured = stamp(r["captured"])
        published = stamp(r["published"]) if r.get("published") else None
        if published and captured < published:
            raise ValueError("Captura anterior à publicação.")
        key = (label(r["ticker"]).upper(), label(r["field"]), day(r["period"]), label(r["source"]))
        if key[2] > cutoff.date().isoformat():
            future += 1
        elif captured > cutoff or (published and published > cutoff):
            later[key] += 1  # known only after the cutoff: never used, but reported
        else:
            grouped[key].append((captured, published, r))
    rows, by = [], defaultdict(list)
    for (ticker, field, period, source), versions in sorted(grouped.items()):
        versions.sort(key=lambda v: v[0])
        captured, published, r = versions[-1]
        if any(a[0] == b[0] and a[2] != b[2] for a,b in zip(versions, versions[1:])):
            raise ValueError("Versões conflitantes da mesma fonte e horário.")
        market_time = stamp(r["observed"]) if r.get("observed") else None
        if market_time and market_time > captured:
            raise ValueError("Observação posterior à captura.")
        age = (cutoff - (market_time or published or captured)).total_seconds()
        previous = num(versions[-2][2]["value"]) if len(versions) > 1 else None
        row = dict(ticker=ticker, field=field, period=period, value=num(r["value"]), previous=previous,
                   source=source, unit=label(r["unit"]), adjustment=label(r["adjustment"]),
                   published=r.get("published"), captured=r["captured"], observed=r.get("observed"),
                   age_seconds=age, version=digest(r), revised=previous is not None and previous != num(r["value"]))
        by[ticker, field, period].append(row)
        rows.append(row)
    for group in by.values():
        mismatch = len({(r["unit"], r["adjustment"]) for r in group}) > 1
        delta = max(r["value"] for r in group) - min(r["value"] for r in group)
        for r in group:
            issues = []
            if mismatch:
                issues.append("unidade ou ajuste incompatível")
            elif delta > tolerance:
                issues.append("divergência entre fontes")
            r["readable"] = True
            r["historical"] = not issues
            if not r["published"]:
                issues.append("apenas primeira captura conhecida")
            if r["age_seconds"] > ttl:
                issues.append("fonte atrasada")
            if not r["observed"]:
                issues.append("sem relógio de mercado")
            r["intraday"] = not issues
            if r["revised"]:
                issues.append("valor revisado antes do corte")
            r["diagnostics"] = " · ".join(issues) or "OK"
    fingerprint = digest(rows)  # what was known at the cutoff: rows that arrive later never change it
    for r in rows:
        r["later_versions"] = n = later[r["ticker"], r["field"], r["period"], r["source"]]
        if n:
            r["diagnostics"] = " · ".join(([] if r["diagnostics"] == "OK" else [r["diagnostics"]]) + ["revisão posterior ao corte, não usada"])
    unseen = sum(n for k, n in later.items() if k not in grouped)
    return dict(cutoff=p["cutoff"], count=len(rows), rows=rows, fingerprint=fingerprint,
                after_cutoff=sum(later.values()), unknown_at_cutoff=unseen, future_periods=future,
                note="Linhas posteriores ao corte ficam fora do resultado e são contadas aqui. Nenhum valor é substituído.")


def experiment(p):
    """Preregistration uses a sealed series and a fixed block length. No tuning on the reserved portion."""
    cutoff = day(p["holdout_from"])
    for k in ("hypothesis", "universe", "rule", "origin"):
        label(p[k])
    fee = num(p["bps"]) / 10000
    block, seed = int(p["block"]), int(p["seed"])
    if fee < 0 or not 1 <= block <= 365:
        raise ValueError("Custo negativo ou bloco fora de 1–365.")
    returns = records(p["returns"])
    if len(returns) > 20000:
        raise ValueError("Limite de 20.000 observações por tentativa.")
    dates = [day(r["date"]) for r in returns]
    if dates != sorted(set(dates)):
        raise ValueError("Datas devem ser únicas e crescentes.")
    part = p.get("partition", "development")
    if part not in ("development", "holdout"):
        raise ValueError("Partição desconhecida.")
    xs = []
    for r in returns:
        if (day(r["date"]) >= cutoff) == (part == "holdout"):
            turnover = num(r["turnover"])
            if turnover < 0:
                raise ValueError("Giro deve ser não negativo.")
            xs.append(num(r["gross"]) - fee * turnover)
    if not xs:
        raise ValueError("Sem observações nesta partição.")
    n = len(xs)
    out = dict(partition=part, n=n, mean_net=statistics.fmean(xs), block=block, seed=seed,
               sample_sha256=digest(xs), interval_95=None)
    if n >= max(4, block * 2):
        # Circular moving-block bootstrap, prefix sums keep the work bounded.
        sums = [0.0]
        for x in xs + xs[:block]:
            sums.append(sums[-1]+x)
        rng = random.Random(seed)
        draws = []
        for _ in range(500):
            total = 0
            for pos in range(0, n, block):
                start = rng.randrange(n)
                total += sums[start+min(block, n-pos)] - sums[start]
            draws.append(total/n)
        draws.sort()
        out["interval_95"] = [draws[12], draws[487]]
    else:
        out["note"] = "Poucas observações para o intervalo por blocos."
    return out


def calibration(p):
    """Score only the last forecast before each outcome at the specified horizon."""
    events = defaultdict(list)
    for r in records(p["forecasts"]):
        when = stamp(r["issued"])
        due = stamp(r["due"])
        if when >= due:
            raise ValueError("A previsão precisa anteceder o prazo.")
        prob, low, high = (num(r[k]) for k in ("probability", "low", "high"))
        if not 0 <= prob <= 1 or low > high:
            raise ValueError("Probabilidade 0–1 e intervalo em ordem crescente.")
        label(r["reason"])
        events[label(r["event"])].append((when,r))
    outcomes = {}
    for r in p.get("outcomes", []):
        event = label(r["event"])
        if event in outcomes:
            raise ValueError("Uma primeira publicação por evento.")
        outcomes[event] = (stamp(r["published"]),num(r["value"]))
    bins = defaultdict(list)
    scored = []
    for event, versions in events.items():
        if len({(stamp(r["due"]),num(r["threshold"])) for _,r in versions}) != 1:
            raise ValueError("Mude o código do evento ao mudar a regra de resolução.")
        if len({dt for dt,_ in versions}) != len(versions):
            raise ValueError("Revisões do mesmo evento no mesmo instante.")
        versions.sort(key=lambda v:v[0])
        if event not in outcomes:
            continue
        published, value = outcomes[event]
        if versions[-1][0] >= published:
            raise ValueError("Revisão após a divulgação.")
        r = versions[-1][1]
        prob, first = num(r["probability"]), num(versions[0][1]["probability"])
        y = int(value > num(r["threshold"]))
        b = min(9,int(prob*10))
        bins[b].append((prob,y))
        base = None if r.get("baseline") in (None,"") else num(r["baseline"])
        if base is not None and not 0 <= base <= 1:
            raise ValueError("Referência deve ser uma probabilidade.")
        scored.append(dict(event=event, issued=r["issued"], actual=value, hit=y, probability=prob, brier=(prob-y)**2,
                           baseline_brier=(base-y)**2 if base is not None else None,
                           covered=num(r["low"]) <= value <= num(r["high"]), versions=len(versions),
                           first_probability=first, first_brier=(first-y)**2))
    paired = [r for r in scored if r["baseline_brier"] is not None]
    return dict(n=len(scored), pending=len(events)-len(scored), scores=scored,
                brier=statistics.fmean(r["brier"] for r in scored) if scored else None,
                first_brier=statistics.fmean(r["first_brier"] for r in scored) if scored else None,
                coverage=statistics.fmean(r["covered"] for r in scored) if scored else None,
                paired_n=len(paired), paired_brier_gain=statistics.fmean(r["baseline_brier"]-r["brier"] for r in paired) if paired else None,
                calibration=[dict(bin=f"{b*10}–{b*10+10}%",n=len(v), confidence=statistics.fmean(x[0] for x in v),
                                  frequency=statistics.fmean(x[1] for x in v)) for b,v in sorted(bins.items())],
                note="Última previsão antes do prazo e da publicação. Amostras pequenas são inconclusivas.")


def study(p):
    at = day(p["date"])
    rows = [{"date":day(r["date"]), "value":num(r["value"])} for r in records(p["series"]) if day(r["date"]) <= at]
    if not rows or len({r["date"] for r in rows}) != len(rows):
        raise ValueError("Histórico vazio ou duplicado antes do corte.")
    rows.sort(key=lambda r:r["date"])
    documents = [dict(date=day(d["published"]), text=label(d["text"])) for d in p.get("documents",[])
                 if day(d["published"]) <= at]
    return {"date":at, "series":rows, "documents":documents,
            "question":"Qual a probabilidade de a próxima observação superar a última? Registre tese, contraponto e invalidação."}


def reveal(p,answer):
    prior = study(p)
    later = [(day(r["date"]),num(r["value"])) for r in p["series"] if day(r["date"])>prior["date"]]
    if not later or len({r[0] for r in later}) != len(later):
        raise ValueError("Inclua observações futuras únicas no caso.")
    dt,value = min(later)
    prob=num(answer["probability"])
    if not 0 <= prob <= 1:
        raise ValueError("Probabilidade de 0 a 1.")
    for k in ("thesis","counter","invalidation"):
        label(answer[k])
    y = int(value>prior["series"][-1]["value"])
    return dict(**prior, outcome=dt, actual=value, higher=y, probability=prob, brier=(prob-y)**2,
                response=answer, feedback="Revise dado, modelo, execução e acaso separadamente.")


def tool(title,description,example,run):
    return dict(title=title,description=description,example=example,run=run)


TOOLS = {
    "01":tool("Universo histórico", "Vigência por identificador estável. Datas ISO, end exclusivo ou vazio, pesos em fração. Use official só para arquivo integral do índice. reconstructed é uma cesta por liquidez.",
              {"index":"IBOV","date":"2024-06-28","basis":"custom","members":[
                  dict(instrument="A",ticker="AZUL3",start="2021-01-01",end="2024-08-01",published="2020-12-31",weight=.4,source="Exemplo"),
                  dict(instrument="B",ticker="TEST4",start="2021-01-01",end="",published="2020-12-31",weight=.6,source="Exemplo")]},universe),
    "02":tool("Auditoria de observações", "Horários ISO com fuso. Uma linha por versão de cada campo. Tolerância absoluta na unidade do dado. Captura sem publicação é elegível só a partir da captura.",
              dict(cutoff="2024-06-28T20:00:00Z",max_age_seconds=900,tolerance=.05,observations=[
                  dict(ticker="TEST4",field="px_last",period="2024-06-28",value=v,unit="BRL",adjustment="raw",source=s,
                       observed=f"2024-06-28T{t}:00Z",published=f"2024-06-28T{t}:03Z",captured=f"2024-06-28T{t}:06Z")
                  for v,s,t in [(20,"A","18:00"),(21,"A","19:55"),(21.15,"B","19:25")]]),audit),
    "03":tool("Experimentos e reserva", "Cada projeto é uma família. Registre retornos brutos em frações e giro por período, custo em pontos-base. Congele antes de abrir a reserva. A abertura gera registro permanente.",
              dict(hypothesis="Momento relativo positivo", universe="IBOV · cesta congelada",rule="12-1; tercil superior",origin="LAB",
                   seed=42,block=2,bps=8,holdout_from="2024-07-01",
                   returns=[dict(date=f"2024-{i:02d}-01",gross=v,turnover=.3) for i,v in enumerate([.03,-.04,.01,.02,-.01,.03,.01,-.02,.05,-.03,.01,.02],1)]),experiment),
    "06":tool("Estudo às cegas", "Prepare um caso com datas ISO. Salve e sorteie sem título nem ativo. Remova pistas do texto original. O assistente não é consultado.",
              dict(date="2024-03-01", series=[dict(date=f"2024-0{i}-01",value=v) for i,v in enumerate([101,108,104,99],1)],
                   documents=[dict(published="2024-02-12",text="A administração ampliou o orçamento de investimento.")]), study),
    "08":tool("Calibração das previsões", "Evento binário se realizado > threshold. Probabilidades de 0 a 1, intervalo na unidade do indicador, horários ISO com fuso. Acrescente revisões com novo issued e o mesmo event.",
              dict(forecasts=[dict(event="Empresa A · 1T",issued="2024-04-01T15:00:00Z",due="2024-05-02T14:00:00Z",
                                   probability=.65,low=90,high=120,threshold=100,baseline=.5,reason="Crescimento de volume")],
                   outcomes=[dict(event="Empresa A · 1T",published="2024-05-02T15:00:00Z",value=106)]),calibration)
}
