"""Company guidance, analyst revisions, corporate transactions and issuance cohorts."""
import re
from datetime import date
from math import exp, log
from statistics import fmean, pstdev

from .lab_equity_common import blank, choice, day, flag, integer, known, label, num, period, positive, sources, unique

# Explicit Brazilian forms only. Ambiguous scales, English notation and multiple ranges require review.
_SCALE = r"(%|(?:milhões|bilhões|mil)\b)?"
_RANGE = re.compile(
    r"\b(?:entre|de)\s+(?:R\$\s*)?(-?\d+(?:[.,]\d+)?)\s*" + _SCALE + r"\s+"
    r"(?:a|e|até)\s+(?:R\$\s*)?(-?\d+(?:[.,]\d+)?)\s*" + _SCALE + r"(?![\d.,]\d)",
    re.I,
)


def _range(row, unit):
    if not blank(row, "low") or not blank(row, "high"):
        bounds = num(row, "low"), num(row, "high")
        method = "manual"
    else:
        matches = list(_RANGE.finditer(label(row, "quote")))
        if len(matches) != 1:
            raise ValueError("low/high: informe a faixa manualmente quando o trecho for ambíguo ou não tiver faixa")
        left, a, right, b = matches[0].groups()
        scale = (b or a or "").lower()
        # Whole words only: 'mil' (thousands) must not pass as 'milhões'.
        if (a and b and a.lower() != b.lower()) or (scale and scale not in re.findall(r"%|\w+", unit.lower())):
            raise ValueError("unit: escala do trecho diverge da unidade declarada, revise low e high")
        if any("." in v and len(v.rsplit(".", 1)[-1]) == 3 for v in (left, right)):
            raise ValueError("low/high: separador ambíguo no trecho, informe a faixa manualmente")
        bounds = tuple(num({"valor": v.replace(",", ".")}, "valor") for v in (left, right))
        method = "extração do trecho"
    if bounds[0] > bounds[1]:
        raise ValueError("low deve ser menor ou igual a high")
    return bounds[0], bounds[1], method


def guidance(p):
    cutoff = day(p, "as_of")
    history, alerts, latest, seen = [], [], {}, set()
    for r in known(p, "events", cutoff):
        key = label(r, "id")
        when = day(r)
        unique(seen, (key, when))
        seen.add((key, when))
        event = choice(r, "event", ("issue", "confirm", "revise", "withdraw", "actual"))
        prev = latest.get(key)
        closed = prev is not None and prev["evento"] in ("withdraw", "actual")
        # After a withdrawal only the realised figure may still be recorded (for reference, never scored).
        late_actual = closed and prev["evento"] == "withdraw" and event == "actual"
        if (prev is None) != (event == "issue") or closed and not late_actual:
            raise ValueError(f"{key}: início ou continuidade inválida para {event}")
        meta = {k: label(r, k, prev[k] if prev else None)
                for k in ("ticker", "metric", "segment", "period", "unit", "thesis")}
        if prev and any(prev[k] != v for k, v in meta.items()):
            raise ValueError("Mudança de escopo. Use outro id para uma nova série de metas")
        rec = {"id": key, "data": when, "evento": event, **meta, "executivo": label(r, "speaker"),
               **sources(r), "mínimo": None, "máximo": None, "realizado": None, "desvio_da_faixa": None,
               "avaliação": "pendente", "método": "referência anterior"}
        if event == "withdraw":
            rec.update(avaliação="retirada", método="sem faixa ativa")
        elif late_actual:
            rec.update(realizado=num(r, "actual"), avaliação="retirada, sem avaliação", método="sem faixa ativa")
        else:
            if event in ("issue", "revise") or event == "confirm" and not (blank(r, "low") and blank(r, "high")):
                lo, hi, method = _range(r, meta["unit"])
                if event == "confirm" and (lo, hi) != (prev["mínimo"], prev["máximo"]):
                    raise ValueError("A confirmação alterou a faixa. Registre revise")
                rec.update(mínimo=lo, máximo=hi, método=method)
            else:
                rec.update(mínimo=prev["mínimo"], máximo=prev["máximo"])
            if event == "actual":
                value = num(r, "actual")
                rec["realizado"] = value
                rec["avaliação"] = "revisar perímetro"
                if flag(r, "comparable"):
                    diff = value - max(rec["mínimo"], min(rec["máximo"], value))
                    rec["desvio_da_faixa"] = diff
                    rec["avaliação"] = "abaixo" if diff < 0 else "acima" if diff > 0 else "dentro"
        if event in ("revise", "withdraw") or event == "actual" and not late_actual and rec["avaliação"] != "dentro":
            alerts.append({"tese": meta["thesis"], "id": key, "data": when, "evento": event,
                           "avaliação": rec["avaliação"], "fonte": rec["fonte"], "trecho": rec["trecho"]})
        history.append(rec)
        latest[key] = rec
    current = list(latest.values())
    return {"corte": cutoff, "séries": len(current),
            "ativas": sum(r["evento"] in ("issue", "confirm", "revise") for r in current),
            "retiradas": sum(r["evento"] == "withdraw" or r["avaliação"] == "retirada, sem avaliação" for r in current),
            "avaliadas": sum(r["desvio_da_faixa"] is not None for r in current),
            "metas": current, "alertas": alerts, "histórico": history,
            "nota": "Só entram eventos com data até o corte, então a consulta anterior a uma revisão mostra a faixa "
                    "antiga. Metas retiradas não viram erro de previsão. O desvio só é calculado com comparable=true, "
                    "depois de conferir perímetro e métrica ajustada. Cada linha traz a fonte e o trecho original."}


def revisions(p):
    start, end = period(p)
    scope = {k: label(p, k) for k in ("ticker", "metric", "segment", "period", "horizon", "unit")}
    episodes, base, final, dates = [], {}, {}, set()
    first, restated = None, 0
    for row in known(p, "events", end):
        if any(k in row and row[k] != v for k, v in scope.items()):
            raise ValueError("Use a mesma empresa, métrica, segmento, período, horizonte e unidade")
        when, kind, src = day(row), choice(row, "event", ("estimate", "withdraw", "actual")), label(row, "source")
        if kind == "actual":
            value = num(row, "value")  # later restatements are validated but never replace the first figure
            if first is None:
                first = {"data": when, "realizado": value, "fonte": src}
            else:
                restated += 1
            continue
        house = label(row, "house")
        analyst = label(row, "analyst")
        key = house, analyst
        unique(dates, (key, when))
        dates.add((key, when))
        before = final.get(key)
        value = num(row, "value") if kind == "estimate" else None
        if value is None:
            if before is None:
                raise ValueError(f"Retirada sem estimativa ativa de {house}/{analyst}")
            del final[key]
        else:
            final[key] = value
        if when <= start:
            if value is None:
                base.pop(key, None)
            else:
                base[key] = value
        episodes.append({"data": when, "casa": house, "analista": analyst, "evento": kind, "anterior": before,
                         "estimativa": value, "fonte": src})
    if first:
        # Conservative cut. Only use forecasts known before the first report, even if later restated.
        if start >= first["data"]:
            raise ValueError("O corte inicial precisa anteceder o primeiro resultado")
        final = {}
        for e in episodes:
            if e["data"] >= first["data"]:
                break
            key = e["casa"], e["analista"]
            if e["estimativa"] is None:
                final.pop(key, None)
            else:
                final[key] = e["estimativa"]
        episodes = [e for e in episodes if e["data"] < first["data"]]
    paired = base.keys() & final.keys()
    changes = []
    for k in sorted(base.keys() | final.keys()):
        changes.append({"casa": k[0], "analista": k[1], "início": base.get(k), "fim": final.get(k),
                        "grupo": "pareado" if k in paired else "entrada" if k in final else "saída",
                        "revisão": final[k]-base[k] if k in paired else None,
                        "erro_assinado": final[k]-first["realizado"] if first and k in final else None})
    pair_move = fmean(final[k]-base[k] for k in paired) if paired else None
    total = fmean(final.values())-fmean(base.values()) if final and base else None
    def stats(name, x):
        return {"corte": name, "n": len(x), "consenso": fmean(x.values()) if x else None,
                "dispersão": pstdev(x.values()) if len(x) > 1 else None}
    return {**scope, "início": start, "fim": end, "pareados": len(paired), "revisão_pareada": pair_move,
            "mudança_total": total, "efeito_composição": total-pair_move if pair_move is not None else None,
            "primeiro_resultado": first, "viés_do_grupo": fmean(final.values()) - first["realizado"] if first and final else None,
            "republicações_ignoradas": restated,
            "consenso": [stats("início", base), stats("fim pré-resultado" if first else "fim", final)],
            "analistas": changes, "episódios": episodes,
            "nota": "Revisão pareada usa só quem tinha estimativa no início e no fim (mesma casa e analista). "
                    "Entradas e saídas aparecem no efeito de composição, nunca como revisão. Com resultado publicado, "
                    "o fim é a véspera da primeira divulgação e republicações posteriores são ignoradas."}


_TERMS = (("cash", 0), ("ratio", 0), ("adjustment", None), ("dividend", 0))


def _terms(row, prev, when):
    """Announce needs cash and ratio (adjustment and dividend default to zero, and are echoed in the result).
    An amendment keeps every term it leaves empty, instead of resetting it to zero."""
    terms = {}
    for key, low in _TERMS:
        if prev is not None and blank(row, key):
            terms[key] = prev[key]
        elif prev is None and key in ("adjustment", "dividend") and blank(row, key):
            terms[key] = 0.0
        else:
            terms[key] = num(row, key, low=-1e25 if low is None else low)
    expected = prev["expected_date"] if prev is not None and blank(row, "expected_date") else day(row, "expected_date")
    terms.update(expected_date=expected, terms_date=when)
    if expected < when or terms["cash"] + terms["ratio"] <= 0:
        raise ValueError("Termos sem contraprestação ou com prazo inválido")
    return terms


def _annualised(value, target, start, end):
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    if days < 1 or value <= 0:
        return None
    power = log(value / target) * 365 / days
    return exp(power) - 1 if power < 50 else None  # avoids an overflow on a one-day horizon


def mergers(p):
    cutoff = day(p, "as_of")
    timeline, terms, dates = [], None, set()
    status = "open"
    for r in known(p, "events", cutoff):
        when = day(r)
        kind = choice(r, "event", ("announce", "amend", "approval", "condition", "break", "close"))
        if (terms is None) != (kind == "announce") or status != "open":
            raise ValueError("Eventos devem iniciar com announce e terminar no fechamento ou ruptura")
        if kind in ("announce", "amend"):
            unique(dates, when)
            dates.add(when)
            terms = _terms(r, terms, when)
        if kind in ("break", "close"):
            status = kind
        timeline.append({"data": when, "evento": kind, **sources(r), **terms})
    if terms is None:
        return {"estado": "sem anúncio até o corte", "fatos": [], "cenários": []}
    quote = day(p, "quote_date")
    if quote > cutoff:
        raise ValueError("quote_date: cotação posterior ao corte")
    target, buyer = positive(p, "target_price"), num(p, "buyer_price", low=0)
    if terms["ratio"] > 0 and buyer == 0:
        raise ValueError("buyer_price: informe o preço da adquirente")
    def price(b):
        return terms["cash"] + terms["ratio"] * b + terms["adjustment"] + terms["dividend"]
    value = price(buyer)
    out = {"estado": status, "alvo": label(p, "target"), "adquirente": label(p, "buyer"), "moeda": label(p, "currency"),
           "termos_vigentes_desde": terms["terms_date"], "data_da_cotação": quote,
           "dinheiro": terms["cash"], "parcela_em_ações": terms["ratio"] * buyer, "ajuste": terms["adjustment"],
           "dividendo": terms["dividend"], "contraprestação_a_mercado": value,
           "spread_bruto": value / target - 1, "conclusão_prevista": terms["expected_date"],
           "aviso": "Cotação anterior aos termos vigentes" if quote < terms["terms_date"] else None,
           "fatos": timeline, "cenários": [], "versões_de_cenário": [],
           "nota": "Contraprestação = dinheiro + relação de troca × preço da adquirente + ajuste + dividendo, por ação-alvo. "
                   "Fatos vêm de documentos datados. Cenários são hipóteses do usuário, valem só se datados depois dos "
                   "termos vigentes, e versões antigas ficam no histórico. Retornos sem custo de capital nem impostos."}
    if status != "open":
        return out
    hypotheses, versions = {}, []
    for r in known(p, "scenarios", cutoff):
        name = choice(r, "case", ("close", "delay", "break"))
        when = day(r)
        versions.append({"hipótese": name, "versão": when, "premissa": label(r, "note"),
                         "situação": "termos anteriores" if when < terms["terms_date"] else "vigente"})
        if when < terms["terms_date"]:
            continue
        if name in hypotheses and when == day(hypotheses[name]):
            raise ValueError("scenarios: duas versões do mesmo cenário na mesma data")
        if name in hypotheses:
            next(v for v in reversed(versions[:-1]) if v["hipótese"] == name and v["situação"] == "vigente")[
                "situação"] = "substituída"
        hypotheses[name] = r
    out["versões_de_cenário"] = versions
    for name in ("close", "delay", "break"):
        if name not in hypotheses:
            out["cenários"].append({"hipótese": name, "versão": None, "resolução": None, "premissa": None,
                                    "estado": "atualize a hipótese para os termos vigentes", "valor": None,
                                    "retorno_simples": None, "retorno_anualizado": None})
            continue
        a = hypotheses[name]
        target_date = day(a, "resolution")
        if name == "delay" and target_date <= terms["expected_date"]:
            raise ValueError("resolution: o atraso precisa terminar depois da data prevista nos termos")
        scenario = {"hipótese": name, "versão": day(a), "resolução": target_date, "premissa": label(a, "note")}
        if target_date < cutoff:
            out["cenários"].append({**scenario, "estado": "data vencida, atualize a hipótese", "valor": None,
                                    "retorno_simples": None, "retorno_anualizado": None})
            continue
        result = num(a, "break_price", low=0) if name == "break" else price(num(a, "buyer_price", low=0))
        out["cenários"].append({**scenario, "estado": "vigente", "valor": result, "retorno_simples": result/target-1,
                                "retorno_anualizado": _annualised(result, target, quote, target_date)})
    return out


def offerings(p):
    cutoff = day(p, "as_of")
    year = integer(p, "year", 1900, 9999)
    deals, timeline, seen = {}, [], set()
    for r in known(p, "events", cutoff):
        deal, when = label(r, "id"), day(r)
        kind = choice(r, "event", ("file", "amend", "price", "withdraw", "debut"))
        unique(seen, (deal, when, kind))
        seen.add((deal, when, kind))
        src = label(r, "source")
        if kind == "file":
            unique(deals, deal)
            deals[deal] = {"id": deal, "tipo": choice(r, "type", ("IPO", "follow_on")), "ticker": label(r, "ticker"),
                           "protocolo": when, "fonte_protocolo": src, "coordenadores": label(r, "managers"),
                           "mínimo": None, "máximo": None, "preço": None, "preço_vs_faixa": None, "adicional": None,
                           "lockup": None, "fonte_preço": None, "retirada": None, "fonte_retirada": None,
                           "estreia": None, "fonte_estreia": None, "retorno_estreia": None,
                           "base_ajustada": None, "base_índice": None}
        if deal not in deals:
            raise ValueError(f"events: protocolo (file) ausente para {deal}")
        item = deals[deal]
        if item["retirada"] or item["estreia"]:
            raise ValueError(f"events: evento de {deal} após retirada ou estreia")
        if kind in ("file", "amend"):
            if item["preço"] is not None:
                raise ValueError(f"events: {deal} já precificada, a faixa não muda mais")
            item.update(mínimo=positive(r, "low"), máximo=positive(r, "high"))
            if kind == "amend" and not blank(r, "managers"):
                item["coordenadores"] = label(r, "managers")
            if item["mínimo"] > item["máximo"]:
                raise ValueError(f"low/high: faixa inválida em {deal}")
        if kind == "price":
            if item["preço"] is not None:
                raise ValueError(f"events: preço final duplicado em {deal}")
            final = positive(r, "price")
            item.update(preço=final, adicional=num(r, "extra_shares", low=0),
                        lockup=integer(r, "lockup_days", 0, 3650), fonte_preço=src,
                        preço_vs_faixa="abaixo" if final < item["mínimo"] else "acima" if final > item["máximo"]
                        else "dentro")
        if kind == "withdraw":
            item.update(retirada=when, fonte_retirada=src)
        if kind == "debut":
            if item["preço"] is None:
                raise ValueError(f"events: estreia de {deal} sem precificação")
            # The debut return uses the unadjusted close; the curve uses the adjusted series from this base.
            item.update(estreia=when, fonte_estreia=src, base_ajustada=positive(r, "adjusted_close"),
                        base_índice=positive(r, "benchmark"), retorno_estreia=positive(r, "close")/item["preço"]-1)
        timeline.append({"id": deal, "data": when, "evento": kind, "fonte": src,
                         "mínimo": item["mínimo"], "máximo": item["máximo"], "preço": item["preço"]})
    cohort = {k: v for k, v in deals.items() if int(v["protocolo"][:4]) == year}
    curve, buckets, observed, last = [], {}, set(), {}
    for r in known(p, "prices", cutoff, optional=True):
        deal = label(r, "id")
        if deal not in deals:
            raise ValueError(f"prices: {deal} não tem protocolo em events")
        if deal not in cohort:
            continue
        item, when = cohort[deal], day(r)
        if not item["estreia"] or when <= item["estreia"]:
            raise ValueError(f"prices: {deal} precisa de estreia anterior à observação de {when}")
        session = integer(r, "session", 1, 100000)
        unique(observed, (deal, when))
        observed.add((deal, when))
        if session <= last.get(deal, 0):
            raise ValueError(f"prices: sessões de {deal} fora de ordem")
        last[deal] = session
        stock, index = positive(r, "adjusted_close")/item["base_ajustada"]-1, positive(r, "benchmark")/item["base_índice"]-1
        curve.append({"id": deal, "data": when, "sessão": session, "ativo": stock, "índice": index,
                      "excesso": stock-index, "fonte": label(r, "source")})
        buckets.setdefault(session, []).append(stock-index)
    filed = len(cohort)
    withdrawn = sum(bool(r["retirada"]) for r in cohort.values())
    debut = sum(bool(r["estreia"]) for r in cohort.values())
    return {"ano_do_protocolo": year, "corte": cutoff, "ofertas": filed, "retiradas": withdrawn,
            "precificadas": sum(r["preço"] is not None for r in cohort.values()), "estreias": debut,
            "em_andamento": filed - withdrawn - debut, "taxa_de_retirada": withdrawn/filed if filed else None,
            "curva": [{"sessão": s, "observações": len(v), "estreias": debut, "excesso_médio": fmean(v)}
                      for s, v in sorted(buckets.items())],
            "negócios": list(cohort.values()), "retornos": curve, "histórico": [e for e in timeline if e["id"] in cohort],
            "nota": "Coorte pelo ano do protocolo. O funil conta todas as ofertas protocoladas, inclusive retiradas. "
                    "A curva usa só estreias: observações é quem já tinha aquela sessão no corte, estreias é o total. "
                    "Excesso = retorno ajustado desde o fechamento da estreia menos o benchmark no mesmo período. "
                    "Cada data traz a fonte do evento que a registrou."}
