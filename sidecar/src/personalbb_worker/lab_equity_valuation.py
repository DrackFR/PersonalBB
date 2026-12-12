"""Cutoff-aware peer attribution and operating drivers through the terminal FCFF engine."""
from statistics import fmean

from . import dcf
from .lab_equity_common import day, flag, integer, known, label, num, optional_num, period, positive, rows, unique


def peers(p):
    start, end = period(p)
    ticker = label(p, "ticker")
    initial, final = {}, {}
    versions = set()
    for r in known(p, "observations", end):
        name, when = label(r, "ticker"), day(r)
        unique(versions, (name, when))
        versions.add((name, when))
        record = {"ticker": name, "date": when, "price": positive(r, "price"), "eps": num(r, "eps"),
                  "shares": positive(r, "shares"), "segment": label(r, "segment"), "exposure": label(r, "exposure"),
                  "member": flag(r, "member", True), "source": label(r, "source")}
        final[name] = record
        if when <= start:
            initial[name] = record
    if ticker not in initial or not initial[ticker]["member"] or not final[ticker]["member"]:
        raise ValueError("O ativo de referência precisa pertencer às duas carteiras")
    if any(r["date"] <= start and r["member"] for r in final.values()):
        raise ValueError("Envie a segunda fotografia completa. Registre as saídas com member=false")

    def universe(records):
        selected = records[ticker]
        return {k for k, r in records.items() if r["member"] and
                (r["segment"], r["exposure"]) == (selected["segment"], selected["exposure"])}

    # An entrant has no prior classification. Use its observed new classification at admission.
    a, b = universe(initial), universe(final)
    pre_class = universe({k: {**initial.get(k, r), "member": r["member"]} for k, r in final.items()})
    # Departed securities have no new observable quote. Freeze them until the universe leg.
    repriced = {k: {**r, "price": final[k]["price"] if final[k]["member"] else r["price"]} for k, r in initial.items()}
    updated = {k: final[k] if final[k]["member"] else r for k, r in initial.items()}
    steps = [("início", initial, a), ("preço", repriced, a), ("lucro por ação", updated, a),
             ("universo", final, pre_class), ("reclassificação", final, b)]
    table, old = [], None
    for reason, members, basket in steps:
        ey = {k: members[k]["eps"]/members[k]["price"] for k in basket if members[k]["eps"] > 0}
        # Mid-distribution ranking. All ties, including a singleton, produce the neutral 50.
        rank = 100*fmean((float(v < ey[ticker]) + 0.5*(v == ey[ticker])) for v in ey.values()) if ticker in ey else None
        delta = rank-old if old is not None and rank is not None else None
        table.append({"efeito": reason, "n": len(basket), "lucro_positivo": len(ey), "excluídos": len(basket)-len(ey),
                      "percentil_lucro_preço": rank, "contribuição_pp": delta})
        old = rank
    size_s, size_l = positive(p, "small_cap"), positive(p, "large_cap")
    if size_s >= size_l:
        raise ValueError("small_cap deve ser menor que large_cap")
    def classify(r):
        cap = r["price"] * r["shares"]
        size = "pequena" if cap < size_s else "grande" if cap >= size_l else "média"
        style = "prejuízo/zero" if r["eps"] <= 0 else "valor" if r["eps"]/r["price"] >= threshold else "baixo L/P"
        return f"{size} · {style}"

    threshold = positive(p, "value_yield")
    migration = []
    for k in sorted(a | b | pre_class):
        before, after = initial.get(k), final[k]
        migration.append({"ticker": k, "início": classify(before) if k in a else "fora",
                          "fim": classify(after) if k in b else "fora", "fonte_inicial": before["source"] if before else None,
                          "fonte_final": after["source"], "data_inicial": before["date"] if before else None,
                          "data_final": after["date"], "segmento": after["segment"], "exposição": after["exposure"]})
    first, last = table[0]["percentil_lucro_preço"], table[-1]["percentil_lucro_preço"]
    parts = [r["contribuição_pp"] for r in table[1:]]
    total = last-first if first is not None and last is not None else None
    return {"ativo": ticker, "percentil_inicial": first, "percentil_final": last, "variação_pp": total,
            "resíduo_pp": total-sum(parts) if total is not None and None not in parts else None,
            "n_inicial": table[0]["n"], "n_final": table[-1]["n"],
            "prejuízos_excluídos_final": table[-1]["excluídos"], "ponte": table, "migração": migration,
            "regra": "L/P maior tem percentil maior. LPA ≤ 0 é excluído. Saídas mantêm o último valor até a mudança da cesta.",
            "nota": "Percentil de lucro/preço dentro da cesta de mesmo segmento e exposição, em passos: preço, lucro, "
                    "universo (entradas e saídas com a classificação antiga) e reclassificação. Com poucos pares o "
                    "percentil anda em saltos grandes; veja n e excluídos. Sem percentil quando o ativo tem prejuízo."}


def _model(row):
    state = {k: num(row, k, low=0, high=1) for k in ("tax", "da", "capex", "nwc")}
    state.update(wacc=num(row, "wacc", low=0, high=2), g=num(row, "g", low=-0.99, high=1),
                 growth=num(row, "growth", low=-0.99, high=2), debt=num(row, "debt"),
                 shares=positive(row, "shares"), revenue=positive(row, "reported_revenue"),
                 ebit=num(row, "reported_ebit"), date=day(row), source=label(row, "source"))
    if state["wacc"]-state["g"] < 1e-6:
        raise ValueError("WACC precisa superar o crescimento terminal")
    return state


def _price(state, years, growth=None, margin=None):
    drv = {k: [state[k]]*years for k in ("tax", "da", "capex", "nwc")}
    drv["growth"] = [state["growth"] if growth is None else growth]*years
    drv["margin"] = [state["ebit"]/state["revenue"] if margin is None else margin]*years
    proj = dcf.project(state["revenue"], None, drv, years)
    ev = dcf.fcff_value(proj, state["wacc"], state["g"], None, dcf.whole_years(years), False)["ev"]
    per_share = dcf.bridge(ev, state["debt"], 0, 0, state["shares"], None)["per_share"]
    return per_share, proj


def _consolidate(segs):
    revenue, ebit = 0.0, 0.0
    for row in segs.values():
        sales = row["volume"] * row["unit_price"] * row["mix"] * row["fx"] + row["acquired_sales"]
        revenue += sales
        ebit += sales * row["margin"]
    return revenue, ebit


def operating_bridge(p):
    start, end = period(p)
    years = integer(p, "years", 1, 20)
    target = positive(p, "market_price")
    states, segs, contexts = {}, {start: {}, end: {}}, []
    for row in known(p, "models", end):
        when = day(row)
        if when in segs:
            unique(states, when)
            states[when] = _model(row)
    for row in known(p, "segments", end):
        when = day(row)
        if when not in segs:
            continue
        name = label(row, "segment")
        unique(segs[when], name)
        values = {"volume": num(row, "volume", low=0), "unit_price": num(row, "unit_price", low=0),
                  "mix": positive(row, "mix"), "fx": positive(row, "fx"),
                  "acquired_sales": num(row, "acquired_sales", 0), "margin": num(row, "margin", low=-10, high=1)}
        segs[when][name] = values
        revenue, ebit = _consolidate({name: values})
        contexts.append({"data": when, "segmento": name, "receita": revenue, "ebit": ebit, "fonte": label(row, "source")})
    if len(states) != 2 or not segs[start] or segs[start].keys() != segs[end].keys():
        raise ValueError("Envie os dois modelos e o mesmo conjunto de segmentos nos cortes. Use volume zero para aquisições.")
    a, b = states[start], states[end]
    reconciliation = []
    tolerance = num(p, "reconciliation_tolerance", 0.005, low=0, high=1)
    for when in (start, end):
        st = states[when]
        revenue, ebit = _consolidate(segs[when])
        gap = max(abs(st["revenue"]-revenue), abs(st["ebit"]-ebit))
        reconciliation.append({"data": when, "receita_segmentos": revenue, "receita_publicada": st["revenue"],
                               "resíduo_receita": st["revenue"]-revenue, "ebit_segmentos": ebit, "ebit_publicado": st["ebit"],
                               "resíduo_ebit": st["ebit"]-ebit,
                               "estado": "reconcilia" if gap <= tolerance*st["revenue"] else "não reconcilia, confira perímetro",
                               "fonte": st["source"]})
    state = dict(a)
    current = {name: dict(values) for name, values in segs[start].items()}
    value, _ = _price(state, years)
    bridge = [{"componente": "valor inicial", "valor_por_ação": value, "efeito": 0.0}]
    def add(reason):
        if state["revenue"] <= 0:
            raise ValueError("Receita intermediária não positiva. Confira escalas, mix e perímetro")
        price, _ = _price(state, years)
        bridge.append({"componente": reason, "valor_por_ação": price, "efeito": price-bridge[-1]["valor_por_ação"]})
    for key, reason in (("volume", "volume"), ("unit_price", "preço"), ("mix", "mix"), ("fx", "câmbio"),
                        ("acquired_sales", "perímetro"), ("margin", "margem")):
        for name, item in current.items():
            item[key] = segs[end][name][key]
        revenue, ebit = _consolidate(current)
        state.update(revenue=revenue + reconciliation[0]["resíduo_receita"], ebit=ebit + reconciliation[0]["resíduo_ebit"])
        add(reason)
    for fields, desc in ((("revenue", "ebit"), "resíduo das demonstrações"), (("growth",), "crescimento"),
                         (("da", "capex", "nwc"), "reinvestimento"), (("tax",), "tributação"),
                         (("wacc", "g"), "desconto e perpetuidade"), (("debt", "shares"), "dívida e ações")):
        state.update({k: b[k] for k in fields})
        add(desc)
    terminal, projection = _price(b, years)
    compatible = []
    for scenario in rows(p, "grid", limit=100):
        growth = num(scenario, "growth", low=-0.99, high=2)
        # At a fixed growth path FCFF is affine in EBIT margin, including its Gordon residual.
        zero = _price(b, years, growth, 0.0)[0]
        slope = _price(b, years, growth, 1.0)[0]-zero
        margin = (target-zero)/slope if abs(slope) > 1e-12 else None
        viable = margin is not None and 0 <= margin <= 1
        compatible.append({"crescimento": growth, "margem_implícita": margin, "margem_0_a_100": viable,
                           "preço_recalculado": _price(b, years, growth, margin)[0] if viable else None})
    consensus = optional_num(p, "consensus_revenue")
    if consensus is not None and day(p, "consensus_date") > end:
        raise ValueError("Consenso posterior ao corte")
    statements = next(x["efeito"] for x in bridge if x["componente"] == "resíduo das demonstrações")
    return {"ticker": label(p, "ticker"), "unidade": label(p, "unit"), "preço_de_mercado": target,
            "valor_inicial": value, "valor_final": terminal, "resíduo_da_ponte": terminal-value-sum(x["efeito"] for x in bridge),
            "efeito_resíduo_demonstrações": statements,
            "segmentos_reconciliam": all(r["estado"] == "reconcilia" for r in reconciliation),
            "soluções_compatíveis": sum(x["margem_0_a_100"] for x in compatible),
            "nota": "Ponte sequencial: troca um grupo de premissas por vez, na ordem da tabela, então o efeito de cada "
                    "passo depende da ordem. A diferença entre segmentos e demonstrações entra como passo próprio. "
                    "Cada crescimento da grade tem a margem que reproduz o preço de mercado: várias combinações "
                    "explicam a mesma cotação, nenhuma é a resposta.",
            "receita_ano_1_menos_consenso": projection[0]["revenue"]-consensus if consensus is not None else None,
            "ponte": bridge, "soluções": compatible, "conciliação": reconciliation, "segmentos": contexts,
            "projeções": [{"ano": i+1, **r} for i, r in enumerate(projection)]}
