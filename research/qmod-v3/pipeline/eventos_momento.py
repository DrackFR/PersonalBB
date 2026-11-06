"""rc6: momento do caixa dos proventos em dinheiro e trava de plausibilidade dos valores estimados.

Regra A (data de pagamento, em ordem de prioridade):
1. Data documentada: `pay_date` da brapi, `dt_pagamento` do FRE do total que originou a estimativa, data de documento
   (liquidação de OPA/incorporação) ou de base/documentos_pagamento.csv (pesquisa, com link). Vale se não for anterior à
   data-ex documentada (para o FRE, também até 400 dias depois da data-ex). Se a data-ex registrada pela B3 vier depois
   (papel sem negócio, data-ex deslocada), o crédito é na data-ex: nada entra em K^op antes de a posição ter direito.
   Data documentada inválida: marcada na nota e regra 2.
2. Sem data documentada: data-limite, a última data que os documentos sustentam. Estimativa pelo DFC do ano Y: último
   pregão do período do DFC (o DFC registra o caixa pago no período). Demais: último pregão do exercício social
   SEGUINTE ao da data-ex (JCP e dividendos declarados no fim do exercício podem ser pagos no exercício seguinte).
   Data-limite depois do fim dos dados: a própria data (o provento fica em D^rec até o fim).
3. A data antiga presumida (ex + 27 ou ex + 30 dias, ou a pay_date inválida) fica em `pay_presumido`, para a
   sensibilidade de momento.
Coluna `pagamento` in {documentado, data_limite}; a classe de valor (`status`) não muda.

Trava de plausibilidade (valores estimados por total agregado, `agregado:` em fontes, usar=1): valor por evento >
15% do fechamento anterior à data-ex, ou soma estimada do ISIN no ano (dos eventos que passaram na primeira regra) >
30% do fechamento médio do ano -> não creditado (usar_no_sim=0, credito_bloqueado=1, motivo na nota). O evento
continua `estimado` e conta como afetado na métrica 14.4 (eventos_sim o entrega ao simulador com valor zero).
Amostra reservada (jul/2012-mai/2018): o fechamento médio usa só pregões fora da janela; ano todo na janela -> média
dos fechamentos anteriores às datas-ex do ano (datas candidatas), marcado.
"""
import collections
import csv
import datetime
import os

from eventos_base import BASE, em_janela

LIM_EVENTO, LIM_ANO = 0.15, 0.30
FRE_MAX_DIAS = 400
DOC_PAGAMENTO = os.path.join(BASE, "documentos_pagamento.csv")
REMOVIDOS = []            # (ticker, ex, valor, fechamento, rendimento, motivo, origem) da última execução


def _d(s):
    return datetime.date.fromisoformat(s[:10])


def _mais_dias(s, n):
    return (_d(s) + datetime.timedelta(days=n)).isoformat()


def le_doc_pagamento(path=DOC_PAGAMENTO):
    """{(ticker, data-com): linha} de base/documentos_pagamento.csv (ausente: vazio)."""
    if not os.path.exists(path):
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for d in csv.DictReader(f):
            out[((d.get("ticker") or "").strip().upper(), (d.get("data_com") or "").strip())] = d
    return out


def _fim_exercicio(dfc, cd):
    """mm-dd do fim do exercício social da empresa (o mais frequente nos DFP); padrão 12-31."""
    c = collections.Counter(v[2][5:10] for (c2, _), v in dfc.items() if c2 == cd and v[2])
    return c.most_common(1)[0][0] if c else "12-31"


def limite_exercicio_seguinte(P, ex, md):
    """Data-limite no fim do exercício social seguinte ao da data-ex (exercício terminando em md = 'mm-dd')."""
    y = int(ex[:4])
    fim = "%d-%s" % (y, md)
    if fim < ex:
        fim = "%d-%s" % (y + 1, md)
    fim = "%d-%s" % (int(fim[:4]) + 1, md)
    return _sessao_ate(P, fim)


def _sessao_ate(P, d):
    """R1: primeiro pregão >= último dia útil bancário <= d (o documento sustenta pagamento até esse dia)."""
    return P.cal.limite_pagamento(d)


def momento_pagamento(P, papel, eventos, dfc, diag):
    docs = le_doc_pagamento()
    usados = set()
    cnt = collections.Counter()
    md_cache = {}
    for r in eventos:
        if r["kind"] not in ("div", "jcp") or not r.get("ex"):
            continue
        if "pay_doc" not in r:
            # linha sem origem marcada (não deveria haver): a data gravada é tratada como documentada, contada
            r["pay_doc"], r["pay_presumido"] = r.get("pay"), None
            cnt["sem_origem_marcada"] += 1
        ex = r["ex"]
        ex_doc = r.get("ex_doc") or ex
        pay_doc = r.get("pay_doc")
        nota = []
        lim_doc = None
        tk = (r.get("ticker") or "").upper()
        dk = docs.get((tk, r.get("data_com") or "")) if r.get("data_com") else None
        if dk is not None and not pay_doc:
            usados.add((tk, r["data_com"]))
            st = (dk.get("status") or "").strip()
            link = (dk.get("link") or "").strip()
            if st == "documentado" and dk.get("pagamento"):
                pay_doc = dk["pagamento"].strip()
                nota.append("pagamento documentado por pesquisa: %s (%s)" % (pay_doc, link))
                cnt["pesquisa_documentado"] += 1
            elif st == "limite_documentado" and dk.get("pagamento"):
                lim_doc = dk["pagamento"].strip()
                nota.append("documento só fixa prazo: pagamento até %s (%s)" % (lim_doc, link))
                cnt["pesquisa_limite_documentado"] += 1
            else:
                nota.append("pesquisa sem data de pagamento (%s)" % link if link else "pesquisa sem data de pagamento")
                cnt["pesquisa_sem_data"] += 1
        valido = bool(pay_doc)
        if pay_doc and pay_doc < ex_doc:
            valido = False
            nota.append("data de pagamento documentada %s anterior à data-ex %s: não usada" % (pay_doc, ex_doc))
            cnt["documentada_antes_da_ex"] += 1
        elif pay_doc and r.get("origem_fre") and (_d(pay_doc) - _d(ex)).days > FRE_MAX_DIAS:
            valido = False
            nota.append("dt_pagamento do FRE %s mais de %d dias depois da data-ex: não usada" % (pay_doc, FRE_MAX_DIAS))
            cnt["fre_mais_de_400_dias"] += 1
        if r.get("pay_invalido"):
            cnt["brapi_" + r["pay_invalido"]] += 1
        if valido:
            r["pagamento"] = "documentado"
            if pay_doc < ex:
                r["pay"] = ex
                nota.append("pagamento documentado %s antes da data-ex registrada %s (sem negócio ou data-ex "
                            "convencional): crédito na data-ex" % (pay_doc, ex))
                cnt["documentada_antes_da_ex_deslocada_credito_na_ex"] += 1
            else:
                r["pay"] = pay_doc
            if r.get("pay_convencao_d2"):
                nota.append("data do dinheiro sem documento: convenção da seção 3.6 (+2 pregões)")
                cnt["convencao_d2"] += 1
        else:
            r["pagamento"] = "data_limite"
            if r.get("pay_presumido") is None:
                r["pay_presumido"] = pay_doc or r.get("pay")
            if lim_doc:
                lim = _sessao_ate(P, lim_doc)
                tipo = "prazo documentado"
            elif r.get("data_limite"):
                lim = r["data_limite"]
                tipo = "fim do período do DFC"
            else:
                cd = papel.get(r["isin"], {}).get("cd_cvm")
                if cd not in md_cache:
                    md_cache[cd] = _fim_exercicio(dfc, cd)
                lim = limite_exercicio_seguinte(P, ex, md_cache[cd])
                tipo = "fim do exercício seguinte"
            r["pay"] = max(lim, ex)
            nota.append("pagamento na data-limite (%s): %s" % (tipo, r["pay"]))
            cnt["data_limite_" + tipo.replace(" ", "_")] += 1
        if nota:
            r["nota"] = "; ".join(x for x in [(r.get("nota") or "").strip("; ")] + nota if x)
    nao_usadas = sorted(set(docs) - usados)
    for k, v in cnt.items():
        diag["pagamento_" + k] = v
    diag["pagamento_doc_pesquisa_linhas"] = len(docs)
    if nao_usadas:
        diag["pagamento_doc_pesquisa_nao_aplicadas"] = "; ".join("%s %s" % k for k in nao_usadas)
    return cnt


def _media_ano(P, isin, ano, fallback):
    vals = [v for d, v in P.close.get(isin, {}).items() if d[:4] == ano and not em_janela(d) and v]
    if vals:
        return sum(vals) / len(vals), False
    fb = [x for x in fallback if x]
    return (sum(fb) / len(fb), True) if fb else (None, False)


def trava_plausibilidade(P, eventos, diag):
    REMOVIDOS.clear()
    cand = [r for r in eventos if r["kind"] in ("div", "jcp") and r.get("usar") and r.get("value") is not None
            and "agregado:" in (r.get("fontes") or "")]
    cnt = collections.Counter()
    px = {}
    for r in cand:
        ant = P.cal.desloc(r["ex"], -1)
        p, _ = P.fech_ate(r["isin"], ant, max_sess=10) if ant else (None, None)
        px[id(r)] = p
    vivos = collections.defaultdict(list)
    for r in cand:
        p = px[id(r)]
        y = r["value"] / p if p else None
        if y is not None and y > LIM_EVENTO:
            _bloqueia(r, "valor estimado %.1f%% do fechamento anterior (%.4g / %.4g) > %d%%" % (
                100 * y, r["value"], p, 100 * LIM_EVENTO), y, p)
            cnt["evento"] += 1
            continue
        if y is None:
            cnt["sem_fechamento_anterior"] += 1
        vivos[(r["isin"], r["ex"][:4])].append(r)
    for (isin, ano), rs in vivos.items():
        soma = sum(r["value"] for r in rs)
        media, fb = _media_ano(P, isin, ano, [px[id(r)] for r in rs])
        if not media:
            continue
        if soma / media > LIM_ANO:
            for r in rs:
                p = px[id(r)]
                _bloqueia(r, "soma estimada do ano %s %.1f%% do fechamento médio (%.4g / %.4g%s) > %d%%" % (
                    ano, 100 * soma / media, soma, media, "; média nas datas-ex, ano na janela" if fb else "",
                    100 * LIM_ANO), r["value"] / p if p else None, p)
                cnt["ano"] += 1
    diag["trava_candidatos"] = len(cand)
    diag["trava_removidos_evento"] = cnt["evento"]
    diag["trava_removidos_ano"] = cnt["ano"]
    diag["trava_sem_fechamento_anterior"] = cnt["sem_fechamento_anterior"]
    return cnt


def _bloqueia(r, motivo, y, p):
    r["usar"] = 0
    r["credito_bloqueado"] = 1
    r["nota"] = "; ".join(x for x in ((r.get("nota") or "").strip("; "), "trava de plausibilidade rc6: " + motivo +
                                      ": não creditado (conta como afetado na 14.4)") if x)
    REMOVIDOS.append((r.get("ticker"), r["ex"], r["value"], p, y, motivo, (r.get("fontes") or "").split("agregado:")[-1]))
