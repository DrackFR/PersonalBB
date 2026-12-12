"""Contract headroom and nominal local-currency credit return attribution."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date
from math import fsum

from .calendar_br import business_days
from .lab_equity_common import blank, choice, codes, day, flag, integer, known, label, num, optional_num, period, positive, rows, sources, unique


_PUBLISHED_TOLERANCE = 0.005  # published ratios usually carry two decimals


def covenants(p):
    cutoff, tested = day(p, "as_of"), day(p, "tested")
    if cutoff < tested:
        raise ValueError("tested: o teste não pode ser posterior ao corte")
    versions, ledger, later, seen = {}, [], [], set()
    for r in known(p, "clauses", cutoff):
        effective = day(r, "effective")
        name = label(r, "id")
        unique(seen, (name, effective, day(r)))
        seen.add((name, effective, day(r)))
        if not blank(r, "published_ratio"):
            raise ValueError("published_ratio: informe o teste publicado na linha de financials do relatório")
        formula = choice(r, "formula", ("net_debt_ebitda", "interest_cover", "debt_ebitda"))
        clause = {"id": name, "publicação": day(r), "vigência": effective, "fórmula": formula,
                  "limite": num(r, "limit"), "periodicidade": label(r, "frequency"),
                  "exceções": label(r, "exceptions"), "garantias": label(r, "guarantee"),
                  "ajustes_exigidos": ", ".join(sorted(codes(r, "required"))) or "-",
                  "revisada": flag(r, "confirmed"), **sources(r)}
        # An amendment published or effective after the test date never rewrites the rule of that test.
        if effective > tested or day(r) > tested:
            later.append({**clause, "motivo": "vigência posterior ao teste" if effective > tested
                          else "publicado depois do teste"})
            continue
        ledger.append(clause)
        if name not in versions or effective >= versions[name][0]["vigência"]:
            versions[name] = clause, r
    base = {"emissor": label(p, "issuer"), "data": tested, "regras": ledger, "posteriores_ao_teste": later}
    if not versions:
        return {**base, "estado": "nenhuma regra vigente no teste", "testes": []}
    snapshots = [r for r in known(p, "financials", cutoff) if day(r, "tested") == tested]
    if not snapshots:
        return {**base, "estado": "dados financeiros indisponíveis no corte", "testes": []}
    snap = snapshots[-1]
    if len(snapshots) > 1 and day(snapshots[-2]) == day(snap):
        raise ValueError("financials: duas versões de demonstrações para o mesmo dia")
    ebitda, cash, debt = num(snap, "ebitda"), num(snap, "cash", low=0), num(snap, "debt", low=0)
    interest, floating = num(snap, "interest", low=0), num(snap, "floating", low=0)
    if floating > debt:
        raise ValueError("floating: dívida flutuante maior que a dívida total")
    published = optional_num(snap, "published_ratio")
    published_id = None
    if published is not None:
        published_id = label(snap, "published_id") if not blank(snap, "published_id") else (
            next(iter(versions)) if len(versions) == 1 else None)
        if published_id not in versions:
            raise ValueError("published_id: informe o id da cláusula do teste publicado")
    adjustments = {}
    for adj in known(p, "adjustments", cutoff, optional=True):
        if day(adj, "tested") != tested:
            continue
        code = label(adj, "code")
        if code in adjustments and adjustments[code]["date"] == day(adj):
            raise ValueError(f"adjustments: ajuste duplicado {code}")
        adjustments[code] = {"date": day(adj), "field": choice(adj, "field", ("debt", "ebitda", "interest")),
                             "value": num(adj, "value"), "source": label(adj, "source"), "code": code}
    due, maturities = 0.0, []
    for mat in known(p, "maturities", cutoff, optional=True):
        when, amount = day(mat, "due"), num(mat, "amount", low=0)
        if when > tested:
            maturities.append({"data": when, "valor": amount, "fonte": label(mat, "source")})
            if (date.fromisoformat(when)-date.fromisoformat(tested)).days <= 365:
                due += amount
    if due > debt + 1e-8:
        raise ValueError("maturities: vencimentos dos próximos 365 dias excedem o principal informado")
    results = []
    stress = num(p, "ebitda_shock", low=-1, high=10)
    shift = num(p, "cdi_bp", low=-10000, high=100000) / 10000
    rollover = num(p, "refinance", low=0, high=1)
    refi_premium = num(p, "refi_bp", 0, low=-10000, high=100000) / 10000
    cash_needed = due*(1-rollover)
    for clause, row in versions.values():
        needed = codes(row, "required")
        missing = needed-adjustments.keys()
        delta = defaultdict(float)
        for code in sorted(needed & adjustments.keys()):
            delta[adjustments[code]["field"]] += adjustments[code]["value"]
        for scenario in ("publicado", "estresse"):
            test = scenario == "estresse"
            payment = min(cash, cash_needed) if test else 0
            den = ebitda*(1+stress if test else 1)+delta["ebitda"]
            gross = debt-payment+delta["debt"]
            cost = interest+delta["interest"]+(floating*shift+due*rollover*refi_premium if test else 0)
            cover = clause["fórmula"] == "interest_cover"
            numerator = den if cover else gross-(cash-payment if clause["fórmula"] == "net_debt_ebitda" else 0)
            denominator = cost if cover else den
            reason = None
            if not clause["revisada"]:
                reason = "revisão humana pendente"
            elif missing:
                reason = "ajustes ausentes: " + ", ".join(sorted(missing))
            elif denominator <= 0:
                reason = "denominador contratual não positivo"
            elif test and cash_needed > cash + 1e-8:
                reason = "insuficiência de caixa no cenário"
            value = numerator/denominator if not reason else None
            headroom = None if reason else (value-clause["limite"] if cover else clause["limite"]-value)
            compare = published if not test and clause["id"] == published_id else None
            gap = value-compare if compare is not None and value is not None else None
            results.append({"id": clause["id"], "cenário": scenario, "regra": clause["vigência"],
                            "fórmula": clause["fórmula"], "razão": value, "limite": clause["limite"],
                            "sentido": "mínimo" if cover else "máximo", "folga": headroom,
                            "estado": "indeterminado" if reason else "dentro" if headroom >= 0 else "fora",
                            "motivo": reason, "ajustes_aplicados": ", ".join(sorted(needed & adjustments.keys())) or "-",
                            "publicado": compare, "diferença_publicada": gap,
                            "fonte": clause["fonte"], "trecho": clause["trecho"]})
    def summary(name):
        states = [r["estado"] for r in results if r["cenário"] == name]
        return "indeterminado" if "indeterminado" in states else "fora" if "fora" in states else "dentro"
    checked = [r for r in results if r["publicado"] is not None]
    return {**base, "estado": summary("publicado"), "estado_estresse": summary("estresse"),
            "reproduz_publicado": (None if not checked or checked[0]["diferença_publicada"] is None
                                   else abs(checked[0]["diferença_publicada"]) <= _PUBLISHED_TOLERANCE + 1e-12),
            "fonte_financeira": label(snap, "source"), "testes": results,
            "ajustes": list(adjustments.values()), "vencimentos": maturities, "vencimento_365d": due,
            "lacuna_caixa": max(0.0, cash_needed-cash) if maturities else None,
            "alerta": "Comparação aritmética. Confira exceções, carências e garantias no documento.",
            "nota": "Usa a regra vigente na data do teste, publicada até essa data; aditivos posteriores aparecem à "
                    "parte e não reescrevem o teste. Falta de ajuste exigido ou de revisão humana dá indeterminado. "
                    f"O teste publicado (financials) confere com tolerância de {_PUBLISHED_TOLERANCE}."}


def _curve(points):
    if not points:
        raise ValueError("Curva sem vértices")
    nodes = sorted(points)
    def rate(du):
        k = bisect_left(nodes, du)
        if k >= len(nodes):
            raise ValueError(f"Curva termina em {nodes[-1]} DU e o fluxo exige {du} DU")
        hi = nodes[k]
        if not k or du == hi:
            return points[hi]
        lo = nodes[k-1]
        return points[lo]+(points[hi]-points[lo])*(du-lo)/(hi-lo)
    return rate


def _instrument(row, cashflows, t0, t1, curve0, curve1):
    code = label(row, "id")
    if not cashflows:
        raise ValueError(f"Sem fluxos para {code}")
    z0, z1 = (num(row, k, low=-5000, high=100000)/10000 for k in ("spread_start_bp", "spread_end_bp"))
    quote_date = date.fromisoformat(day(row, "quote_date"))
    if quote_date > t0:
        raise ValueError("Cotação inicial posterior à data de avaliação")
    components, detail = defaultdict(list), []
    elapsed = business_days(t0, t1)
    def pv(amount, rate, du):
        if rate <= -1:
            raise ValueError(f"{code}: taxa de desconto menor ou igual a -100%")
        try:
            factor = (1+rate)**(du/252)
        except OverflowError:
            factor = float("inf")
        if not 1e-250 < factor < 1e250:
            raise ValueError(f"{code}: taxa e prazo fora da faixa numérica")
        return amount/factor
    rebuild = _schedule(row, code, cashflows, t0)
    terminal = None
    for f in sorted(cashflows, key=day):
        when = date.fromisoformat(day(f))
        if when <= t0 or when == terminal or (when-t0).days > 36525:
            raise ValueError("Fluxos devem ser únicos por dia e posteriores ao início (limite de 100 anos)")
        terminal = when
        coupon, principal = num(f, "coupon", low=0), num(f, "principal", low=0)
        loss = num(f, "loss", 0, low=0)
        total = coupon+principal
        if total <= 0 or loss > total:
            raise ValueError("Fluxo não positivo ou perda maior que o fluxo")
        start_du = business_days(t0, when)
        end_du = max(0, start_du-elapsed)
        y0 = curve0(start_du)+z0
        initial = pv(total, y0, start_du)
        unchanged = pv(total, y0, end_du)
        roll = pv(total, curve0(end_du)+z0, end_du)
        y1 = curve1(end_du)
        rates = pv(total, y1+z0, end_du)
        spread = pv(total, y1+z1, end_du)
        final = pv(total-loss, y1+z1, end_du)
        for key, amount in (("inicial", initial), ("carregamento", unchanged-initial), ("rolagem", roll-unchanged),
                            ("curva", rates-roll), ("spread", spread-rates), ("crédito", final-spread),
                            ("caixa" if when <= t1 else "final", final), ("duration", initial*start_du/252/(1+y0))):
            components[key].append(amount)
        expected = rebuild["coupons"].get(when) if rebuild else None
        detail.append({"id": code, "data": when.isoformat(), "juros": coupon, "amortização": principal, "perda": loss,
                       "juros_reconstruído": expected, "diferença_juros": coupon-expected if expected is not None else None,
                       "DU_início": start_du, "DU_fim": end_du, "VP_inicial": initial, "VP_horizonte": final,
                       "destino": "caixa" if when <= t1 else "saldo"})
    sums = {k: fsum(v) for k, v in components.items()}
    first = sums["inicial"]
    if first < 1e-12:
        raise ValueError("Preço teórico inicial insuficiente para medir o retorno")
    end_price, paid = sums.get("final", 0.0), sums.get("caixa", 0.0)
    delta = end_price+paid-first
    legs = {k: sums[k]/first for k in ("carregamento", "rolagem", "curva", "spread", "crédito")}
    quote = optional_num(row, "quote")
    if quote is not None and quote <= 0:
        raise ValueError("Cotação inicial não positiva")
    return {"id": code, "indexador": label(row, "indexer"), "opção": label(row, "option"),
            "fonte": label(row, "source"), "cotação": quote, "idade_dias": (t0-quote_date).days,
            "vencimento_du": business_days(t0, terminal), "duration_mod": sums["duration"]/first,
            "PU_inicial": first, "PU_final": end_price, "caixa": paid, "retorno": delta/first, **legs,
            "resíduo": delta/first-fsum(legs.values()), "desvio_cotação": first-quote if quote is not None else None,
            "fluxo_conferido": rebuild["ok"] if rebuild else None,
            "conferência_fluxo": rebuild["status"] if rebuild else "não pedida",
            "saldo_não_amortizado": rebuild["balance"] if rebuild else None}, detail


def _schedule(row, code, cashflows, t0):
    """Optional check of a fixed-rate (pré) debenture: coupon = outstanding × [(1+rate)^(DU/252) − 1] between
    payment dates, outstanding reduced by each amortisation. Returns None when face/coupon_rate are not given."""
    fields = ("face", "coupon_rate", "accrual_start")
    if all(blank(row, k) for k in fields):
        return None
    if any(blank(row, k) for k in fields):
        raise ValueError(f"{code}: informe face, coupon_rate e accrual_start juntos para reconstruir o fluxo")
    if label(row, "indexer").lower() not in ("pré", "pre", "prefixado"):
        return {"coupons": {}, "balance": None, "ok": None, "status": "indisponível fora do pré"}
    face, rate = positive(row, "face"), num(row, "coupon_rate", low=-0.5, high=5)
    accrual = date.fromisoformat(day(row, "accrual_start"))
    if accrual > t0:
        raise ValueError(f"{code}: accrual_start posterior ao início")
    balance, previous, coupons, ok = face, accrual, {}, True
    tolerance = 1e-6*face  # flows are usually published with six or more decimals per unit
    for f in sorted(cashflows, key=day):
        when = date.fromisoformat(day(f))
        expected = balance*((1+rate)**(business_days(previous, when)/252)-1)
        coupons[when] = expected
        ok = ok and abs(num(f, "coupon", low=0)-expected) <= tolerance
        balance -= num(f, "principal", low=0)
        previous = when
    if balance < -tolerance:
        raise ValueError(f"{code}: amortizações somam mais que face")
    ok = ok and abs(balance) <= tolerance
    return {"coupons": coupons, "balance": balance, "ok": ok, "status": "conferido" if ok else "divergente"}


def credit(p):
    start, end = period(p)
    t0, t1 = date.fromisoformat(start), date.fromisoformat(end)
    if (t1-t0).days > 36525:
        raise ValueError("Limite de horizonte de 100 anos")
    c0, c1 = {}, {}
    for node in rows(p, "curve", limit=1000):
        du = integer(node, "du", 0, 36525)
        unique(c0, du)
        c0[du] = num(node, "start_rate", low=-0.5, high=5)
        c1[du] = num(node, "end_rate", low=-0.5, high=5)
    curve0, curve1 = _curve(c0), _curve(c1)
    legs = defaultdict(list)
    for f in rows(p, "cashflows", limit=3000):
        legs[label(f, "id")].append(f)
    indexed, detail = {}, []
    for r in rows(p, "instruments", limit=150):
        code = label(r, "id")
        unique(indexed, code)
        summary, entries = _instrument(r, legs.pop(code, []), t0, t1, curve0, curve1)
        indexed[code] = summary
        detail.extend(entries)
    if legs:
        raise ValueError("Há fluxos sem instrumento correspondente")
    anchor = label(p, "reference")
    if anchor not in indexed:
        raise ValueError("Referência não informada em instruments")
    base = indexed[anchor]
    tol_du = integer(p, "tenor_tolerance_du", 0, 36525)
    tol_dur = num(p, "duration_tolerance", low=0)
    for x in indexed.values():
        x["comparável"] = (x["indexador"] == base["indexador"] and x["opção"] == base["opção"] and
                           abs(x["vencimento_du"]-base["vencimento_du"]) <= tol_du and
                           abs(x["duration_mod"]-base["duration_mod"]) <= tol_dur)
        x["excesso"] = x["retorno"]-base["retorno"] if x["comparável"] else None
    return {"referência": anchor, "retorno_referência": base["retorno"], "horizonte_DU": business_days(t0, t1),
            "comparáveis": sum(x["comparável"] for x in indexed.values()) - 1,
            "títulos": list(indexed.values()), "fluxos": detail, "fonte_curva": label(p, "curve_source"),
            "nota": "Retorno no horizonte = (PU final + caixa recebido) / PU inicial − 1, decomposto em sequência: "
                    "carregamento (mesma taxa, menos prazo), rolagem na curva inicial, mudança da curva, spread e perdas. "
                    "O resíduo publicado é o que sobra da soma. Excesso só contra títulos com mesmo indexador, opção, "
                    "prazo e duration dentro das tolerâncias.",
            "regra": "DU/252, juros efetivos, caixa sem reinvestimento. Fluxos nominais importados, incluindo opções no cenário. "
                     "Preços teóricos indicativos, sem oferta de execução."}
