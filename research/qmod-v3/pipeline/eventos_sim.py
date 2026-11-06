"""Leitura de base/eventos.sqlite no formato de qmodv3/sim.py (Market.events e Market.delist).

    from eventos_sim import carrega_para_sim
    events, delist = carrega_para_sim(de="2018-06-01", ate="2026-10-30")

Só linhas com usar_no_sim=1 (e, rc6, os proventos estimados retirados pela trava, com amount=0). Datas viram
datetime.date. div/jcp: amount = value_per_share, pay pelo momento_pagamento, credito_estimado; rights: value e ratio;
split: factor; inkind/convert/merger_shares: ratio e to_ticker. Saídas: por classe (tabela saida_papel),
ticker -> (sessão de saída, categoria da seção 3.6, valor documentado ou None). Os BDRs recebidos em troca_por_bdr
precisam estar em Market.close (estão no COTAHIST, fora do `papel`). Empresas sem cancelamento nem saída documentada não entram em delist (ficam suspensas); incorporações
documentadas em ações saem por merger_shares.
"""
import datetime
import sqlite3

from eventos_base import OUT_DB


EXIT_CATS = ("voluntario", "incorporacao", "migracao", "falencia", "liquidacao", "extincao", "oficio", "outros")


def confere_saidas(db=OUT_DB, de="2018-06-01", ate="2026-10-30"):
    """Toda classe de saida_papel com termos documentados em dinheiro chega a delist com a data e o valor documentados.
    Devolve a lista de faltas (vazia = ok)."""
    _, delist = carrega_para_sim(db, de, ate)
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    faltas = []
    for tk, sess, val in con.execute(
            "SELECT ticker, sessao_saida, valor_documentado FROM saida_papel WHERE tratamento='dinheiro' "
            "AND doc_ref IS NOT NULL AND valor_documentado IS NOT NULL AND sessao_saida BETWEEN ? AND ?", (de, ate)):
        got = delist.get(tk)
        if not got or got[0] != _d(sess) or got[2] is None or abs(got[2] - val) > 1e-9:
            faltas.append((tk, sess, val, got))
    con.close()
    return faltas


def _d(s):
    return datetime.date.fromisoformat(s) if s else None


def carrega_para_sim(db=OUT_DB, de="2018-06-01", ate="2026-10-30", cenario_estimados=False,
                     momento_pagamento="data_limite", incluir_bloqueados=True):
    """Eventos e saídas para qmodv3/sim.py (e para pit.py).

    momento_pagamento (rc6): "data_limite" (caso-base) usa a coluna `pay` (data documentada ou, sem ela, a data-limite);
    "presumido" (sensibilidade otimista de momento) usa `pay_presumido` onde existir (ex + 27/30 dias ou a data
    inválida antiga), senão `pay`. Cada provento leva `credito_estimado` = status estimado OU pagamento na data-limite,
    e `pagamento` (documentado | data_limite). incluir_bloqueados: proventos estimados retirados pela trava de
    plausibilidade (credito_bloqueado=1) entram com amount=0.0 e `bloqueado`=True, só para contar como afetados na
    métrica 14.4 (não creditam nada).

    Incorporação mista (ações + dinheiro, seções 3.5 e 3.6): o dinheiro da relação de troca vem no próprio evento
    merger_shares, `cash` (R$ por ação incorporada), `cash_pay` (data documentada do crédito) e `cash_status`, e a linha
    de dinheiro da base (div, rótulo *INCORPORACAO*_DINHEIRO ou TROCA_POR_BDR_DINHEIRO, mesmo ticker e data-ex) NÃO é
    entregue como provento: não é provento, é parte da alienação (seção 11), e entregue duas vezes seria contada em
    dobro. merger_shares sem dinheiro: cash = 0.0."""
    if momento_pagamento not in ("data_limite", "presumido"):
        raise ValueError("momento_pagamento deve ser 'data_limite' ou 'presumido'")
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    cols = {r[1] for r in con.execute("PRAGMA table_info(evento)")}
    rc6 = {"pay_presumido", "pagamento", "credito_bloqueado"} <= cols
    extra = ", pay_presumido, pagamento, credito_bloqueado" if rc6 else ", NULL, NULL, 0"
    filtro = "(usar_no_sim=1 OR credito_bloqueado=1)" if (rc6 and incluir_bloqueados) else "usar_no_sim=1"
    events = []
    dinheiro = {}                                     # (ticker, ex) -> linha de dinheiro da incorporação mista
    for kind, tk, ex, pay, v, f, r, to_tk, st, pp, pg, bl, rot in con.execute(
            "SELECT kind, ticker, ex, pay, value_per_share, factor, ratio, to_ticker, status" + extra +
            ", rotulo FROM evento WHERE " + filtro + " AND ex BETWEEN ? AND ? ORDER BY ex", (de, ate)):
        e = {"kind": kind, "ticker": tk, "ex": _d(ex), "status": st}
        if kind == "div" and _rotulo_dinheiro_troca(rot) and v:
            dinheiro.setdefault((tk, ex), []).append({"cash": v, "cash_pay": _d(pay) or _d(ex), "cash_status": st,
                                                      "evento": e})
        if kind in ("div", "jcp"):
            p = pp if (momento_pagamento == "presumido" and pp) else pay
            e.update(pay=_d(p) or _d(ex), amount=v, pagamento=pg,
                     credito_estimado=(st == "estimado" or pg == "data_limite"))
            if bl:
                e.update(amount=0.0, bloqueado=True)
        elif kind == "rights":
            e.update(value=v, ratio=r)
        elif kind == "split":
            e.update(factor=f)
        elif kind in ("inkind", "convert", "merger_shares"):
            e.update(ratio=r, to_ticker=to_tk)
            if kind == "merger_shares":
                e.update(cash=0.0, cash_pay=None, cash_status=None)
        events.append(e)
    # dinheiro da incorporação mista: vai para o merger_shares do mesmo ticker e data-ex, e sai da lista de proventos
    tira = set()
    for e in events:
        if e["kind"] == "merger_shares":
            ds = dinheiro.get((e["ticker"], e["ex"].isoformat()))
            if ds:
                e.update(cash=sum(x["cash"] for x in ds), cash_pay=max(x["cash_pay"] for x in ds),
                         cash_status="estimado" if any(x["cash_status"] != "comprovado" for x in ds) else "comprovado")
                tira.update(id(x["evento"]) for x in ds)
    events = [e for e in events if id(e) not in tira]
    delist = {}
    # Uma saída por classe (saida_papel), com ou sem DT_CANCEL:
    # - termos em dinheiro documentados: data e valor documentados (status documentado; estimado no caso-base);
    # - estimado com cenario_estimados=True: valor None, para os cenários da seção 3.6 (sensibilidade);
    # - sem termos e com cancelamento: cenários da seção 3.6 na data do cancelamento;
    # - sem termos e sem cancelamento: não entra (carregado como suspenso). Incorporações em ações saem por merger_shares.
    for tk, sess, cat, trat, val, st in con.execute(
            "SELECT ticker, sessao_saida, categoria, tratamento, valor_documentado, status FROM saida_papel "
            "WHERE sessao_saida IS NOT NULL AND tratamento IN ('dinheiro', 'cenario_3.6') AND sessao_saida BETWEEN ? AND ?",
            (de, ate)):
        cat = cat if cat in EXIT_CATS else ("voluntario" if trat == "dinheiro" else "outros")
        if trat == "dinheiro" and st == "estimado" and cenario_estimados:
            val = None
        delist[tk] = (_d(sess), cat, val)
    con.close()
    return events, delist


def _rotulo_dinheiro_troca(rot):
    """Linha de dinheiro da relação de troca (incorporação mista, troca por BDR com dinheiro)."""
    rot = (rot or "").upper()
    return rot.endswith("_DINHEIRO") and ("INCORPORACAO" in rot or "TROCA_POR_BDR" in rot)


def ticker_sim(db=OUT_DB):
    """{isin: [(início, fim, ticker)]} para ISINs com dois emissores (papel_segmento): ao montar Market.close, o
    fechamento do ISIN em [início, fim] vai para esse ticker (ex.: JSLG3 até 17/09/2020 -> 'JSLG3_ANT')."""
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    out = {}
    for isin, a, b, tk in con.execute("SELECT isin, inicio, fim, ticker_sim FROM papel_segmento ORDER BY isin, inicio"):
        out.setdefault(isin, []).append((_d(a), _d(b), tk))
    con.close()
    return out

