"""Termos documentados por pesquisa: base/documentos_eventos.csv (chave = evento.id) e base/documentos_saidas.csv
(chave = cd_cvm, ou ISIN/ticker). Os dois são opcionais: arquivo ausente, vazio, com colunas faltando ou linhas
malformadas não interrompe o build; cada linha lida fica em `documento_ingestao` (arquivo, linha, resultado) e cada
valor aplicado leva `doc_ref` = arquivo:linha.

Regras (rc5): fator documentado + data da B3 + razão de preço em ±15%, ou dois documentos, -> split comprovado;
cisão em ações -> inkind; redução de capital / dividendo extraordinário -> provento em dinheiro; sem_evento -> o
candidato sai (usar_no_sim=0, mantido); confiança baixa -> estimado, nunca comprovado. Saídas: valor_documentado,
merger_shares com relação/adquirente/dinheiro, e data documentada como sessão de saída quando não há DT_CANCEL.
"""
import csv
import datetime
import glob
import os
import re

import eventos_base
from eventos_base import TOL_PRECO, flag_tokens, em_janela

BAIXA = {"baixa", "baixo", "low", "b", "fraca"}
QTD = {"desdobramento", "grupamento", "bonificacao"}


def _arquivo(nome):
    return os.path.join(eventos_base.BASE, nome)


def le_csv(path):
    """[(linha, dict)] tolerante: sem arquivo -> []; BOM, ; ou , como separador; linhas curtas preenchidas com ''."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
            txt = fh.read()
    except OSError:
        return None
    if not txt.strip():
        return []
    try:
        dialeto = csv.Sniffer().sniff(txt[:4096], delimiters=",;\t")
    except csv.Error:
        dialeto = csv.excel
    out = []
    rd = csv.DictReader(txt.splitlines(), dialect=dialeto)
    if not rd.fieldnames:
        return []
    campos = [(f or "").strip().lower() for f in rd.fieldnames]
    rd.fieldnames = campos
    for i, row in enumerate(rd, start=2):
        if row is None:
            continue
        d = {k: (v or "").strip() if isinstance(v, str) else "" for k, v in row.items() if k}
        if not any(d.values()):
            continue
        out.append((i, d))
    return out


def num(s):
    """Número em formato brasileiro ou internacional; '30:1' / '30 para 1' -> 30; '10%' -> 0.10. None se vazio."""
    s = (s or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        return None
    m = re.match(r"^([\d.,]+)(?::|para|x|/)([\d.,]+)$", s, re.I)
    if m:
        a, b = num(m.group(1)), num(m.group(2))
        return a / b if a and b else None
    pc = s.endswith("%")
    s = s.rstrip("%")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return v / 100 if pc else v


_NUM = r"(\d+(?:[.,]\d+)*)"


def relacao(txt, unit=False):
    """Relação em texto livre: '0,18 ação X por ação' -> 0.18; '1 BDR para cada 43,3128 ações' -> 1/43.3128;
    '0.253606 (= 1/3,943112)' -> 0.253606; com vários trechos (';'), o que fala de unit quando o papel é unit."""
    if not txt:
        return None
    v = num(txt)
    if v is not None:
        return v
    segs = [x for x in re.split(r";", txt) if x.strip()]
    if unit:
        segs = [x for x in segs if re.search(r"\bunits?\b", x, re.I)] or segs
    seg = re.sub(r"\([^)]*\)", " ", segs[0])          # parênteses são comentários: '1 BDR (= 1 Class A) para cada 2'
    m = re.search(_NUM + r"[^;]*?para cada\s+" + _NUM, seg, re.I)
    if m:
        a, b = num(m.group(1)), num(m.group(2))
        return a / b if a and b else None
    m = re.search(_NUM, seg)
    return num(m.group(1)) if m else None


def data(s):
    s = (s or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def n_fontes(s):
    return len([x for x in re.split(r"[;|\n]+|\s+e\s+", s or "") if x.strip()])


def fator_orientado(tipo, f):
    """Fator = ações novas por antiga. Grupamento < 1, desdobramento/bonificação > 1 (corrige a orientação dada)."""
    if f is None or f <= 0:
        return None
    if tipo == "grupamento" and f > 1:
        return 1 / f
    if tipo in ("desdobramento", "bonificacao") and f < 1:
        if tipo == "bonificacao" and f < 0.5:
            return 1 + f          # '10%' de bonificação
        return 1 / f
    return f


def _novo(base, **kw):
    r = {"isin": base["isin"], "ticker": base["ticker"], "kind": None, "ex": base["ex"], "pay": None, "value": None,
         "factor": None, "ratio": None, "to_isin": None, "to_ticker": None, "status": None, "c1": 1, "c2": None,
         "c3": 1, "c4": 1, "c5": None, "fontes": "", "nota": "", "deslocado": base.get("deslocado", 0), "usar": 1,
         "r_preco": base.get("r_preco"), "flag": base.get("flag"), "rate_brapi": None, "adj": None, "label": None}
    r.update(kw)
    return r


def aplica(P, papel, eventos, saida, cx, lag, registro, diag):
    log = []
    por_id = {r["id"]: r for r in eventos}
    por_isin = {}
    for r in eventos:
        por_isin.setdefault(r["isin"], []).append(r)
    caixa_dia = {}
    for r in cx:
        caixa_dia[(r["isin"], r["ex"])] = caixa_dia.get((r["isin"], r["ex"]), 0.0) + (r["value"] or 0.0)

    # ------------------------------------------------------------ eventos (documentos_eventos*.csv, em ordem de nome)
    todas = []
    arqs = sorted(glob.glob(_arquivo("documentos_eventos*.csv")))
    diag["doc_eventos_arquivo"] = "; ".join("%s %s" % (os.path.basename(a), "%d linhas" % len(le_csv(a) or []))
                                            for a in arqs) or "ausente"
    for a in arqs:
        nome = os.path.basename(a)
        for ln, d in le_csv(a) or []:
            todas.append((nome, ln, d))
    # o mesmo id em mais de uma linha: só se aplica uma vez; termos divergentes -> nenhuma aplicada (conflito)
    por_doc = {}
    for nome, ln, d in todas:
        por_doc.setdefault((d.get("id") or "").strip() or "%s:%d" % (nome, ln), []).append((nome, ln, d))
    for chave, grupo in por_doc.items():
        com = [(n, l, d) for n, l, d in grupo if assinatura(d)]
        if len(grupo) > 1 and len({assinatura(d) for _, _, d in com}) > 1:
            for n, l, d in grupo:
                log.append((n, l, d.get("id", ""), "conflito", None, "termos divergentes para o mesmo id: %s" % " x ".join(
                    "%s:%d %s" % (n2, l2, assinatura(d2)) for n2, l2, d2 in com)))
            diag.setdefault("doc_conflitos", []).append(chave)
            continue
        usar = com[-1] if com else grupo[-1]
        for n, l, d in grupo:
            if (n, l) != usar[:2]:
                log.append((n, l, d.get("id", ""), "duplicado" if assinatura(d) else "sem_termos_substituido", None,
                            "aplicada %s:%d" % usar[:2]))
        nome, ln, d = usar
        ref = "%s:%d" % (nome, ln)
        try:
            res, eid, det = _evento(P, papel, eventos, por_id, por_isin, caixa_dia, lag, d, ref)
        except Exception as e:                      # linha malformada não derruba o build
            res, eid, det = "erro", None, "%s: %s" % (type(e).__name__, e)
        log.append((nome, ln, d.get("id", ""), res, eid, det))
    segmenta(P, papel, eventos, log)

    # ------------------------------------------------------------ saídas
    nome = "documentos_saidas.csv"
    linhas = le_csv(_arquivo(nome))
    diag["doc_saidas_arquivo"] = "ausente" if linhas is None else "%d linhas" % len(linhas)
    aplica_saidas(P, papel, eventos, saida, lag, linhas or [], nome, log)
    # incorporação pela brapi sem documento: a classe sai por merger_shares
    for s in saida:
        for e in s.get("papeis", []):
            if e["tratamento"] in ("cenario_3.6",) and not e.get("doc_ref"):
                m = [x for x in eventos if x["isin"] == e["isin"] and x["kind"] == "merger_shares" and x.get("usar")]
                if m:
                    e.update(tratamento="merger_shares", relacao=m[0]["ratio"], to_isin=m[0]["to_isin"],
                             sessao_saida=m[0]["ex"], status="estimado" if m[0]["status"] != "comprovado" else "documentado",
                             nota="incorporação pela brapi (%s)" % m[0]["fontes"][:60])
    for _, _, _, res, _, _ in log:
        diag["doc_resultado_" + res] = diag.get("doc_resultado_" + res, 0) + 1
    return log


def assinatura(d):
    """Termos de uma linha (tipo + número principal), ou None se ela não traz termos aplicáveis."""
    tipo = (d.get("tipo") or "").strip().lower()
    if tipo in ("", "nao_encontrado"):
        return None
    if tipo in QTD:
        f = fator_orientado(tipo, num(d.get("fator")) or num(d.get("relacao")))
        return (tipo, round(f, 6)) if f else None
    if tipo in ("reducao_capital_dinheiro", "dividendo_extraordinario"):
        v = num(d.get("dinheiro_por_acao")) or relacao(d.get("dinheiro_por_acao"))
        return (tipo, round(v, 6)) if v else None
    if tipo in ("cisao_em_acoes", "incorporacao"):
        v = relacao(d.get("relacao"))
        return (tipo, round(v, 6)) if v and (d.get("ativo_recebido_isin") or d.get("ativo_recebido_ticker")) else None
    if tipo == "troca_codigo":
        return (tipo, round(num(d.get("fator")) or 1.0, 6))
    return (tipo,)


# ISIN que guarda a história de dois emissores (documentos_eventos_2.csv:2 e .md): a JSL antiga negociou como JSLG3 até
# 17/09/2020 e virou SIMH3 1:1; a JSL nova (logística) negociou como JSLG11 (ISIN BRJSLGA02OR1) e, a partir de
# 11/11/2020, como JSLG3 no ISIN antigo. (início, fim, cd_cvm, ticker para o simulador, sucessor, relação, nota)
SEGMENTOS = {
    "BRJSLGACNOR2": [
        ("2010-04-22", "2020-09-17", 22020, "JSLG3_ANT", "BRSIMHACNOR0", 1.0,
         "JSL antiga (holding do grupo): sucedida por SIMH3 1:1 em 18/09/2020"),
        ("2020-11-11", None, 22020, "JSLG3", None, None,
         "JSL nova (logística), continuação de JSLG11 (BRJSLGA02OR1, fora do papel por ter 42 pregões)")],
}


def segmenta(P, papel, eventos, log):
    """Separa por data a história de um ISIN com dois emissores: eventos do 1º segmento usam o ticker do segmento,
    o segmento antigo vira o sucessor (convert) e o salto da fronteira não é evento de quantidade."""
    for isin, segs in SEGMENTOS.items():
        if isin not in papel:
            continue
        for de, ate, cd, tk, suc, rel, nota in segs:
            for r in eventos:
                if r["isin"] == isin and r["ex"] and de <= r["ex"] <= (ate or "9999"):
                    r["ticker"] = tk
                if r["isin"] == isin and r["ex"] == de and r["kind"] == "split_unknown":
                    r["usar"] = 0
                    r["nota"] += "; fronteira de segmento do ISIN (dois emissores): não é evento de quantidade"
            if suc and ate:
                ex = P.cal.prox_apos(ate)
                pa, _ = P.fech_ate(isin, ate, 5)
                pb, _ = P.fech_apos(suc, ex, 5)
                c5 = int(abs(pa / (rel * pb) - 1) <= TOL_PRECO) if pa and pb else None
                eventos.append({"isin": isin, "ticker": tk, "kind": "convert", "ex": ex, "pay": None, "value": None,
                                "factor": None, "ratio": rel, "to_isin": suc, "to_ticker": P.ticker_em(suc, ex),
                                "status": "comprovado", "c1": 1, "c2": None, "c3": 1, "c4": 1, "c5": c5,
                                "fontes": "doc:documentos_eventos_2.md (JSLG3)", "nota": nota + "; preço antigo / "
                                "sucessor = %s" % ("%.3f" % (pa / pb) if pa and pb else "n/d"), "deslocado": 0, "usar": 1,
                                "r_preco": None, "flag": None, "rate_brapi": None, "adj": None, "label": "SEGMENTO",
                                "chave": "seg|%s|%s" % (isin, ate), "doc_ref": "documentos_eventos_2.csv:2"})
        log.append(("segmentos", 0, isin, "segmentado", None, "; ".join("%s..%s %s" % (s[0], s[1] or "", s[3]) for s in segs)))


def _resolve(P, eventos, por_id, por_isin, d):
    """Evento referido pela linha: pelo id (conferindo o ISIN), senão pelo ISIN/ticker e a data-ex."""
    tipo = (d.get("tipo") or "").lower()
    isin = d.get("isin") or None
    dt = data(d.get("ex_b3")) or data(d.get("data_ex"))
    if not isin and d.get("ticker"):
        isin = P.isin_do_ticker(d["ticker"].upper(), dt or "2026-10-30")
    try:
        i = int(float(d.get("id") or "x"))
    except ValueError:
        i = None
    r = por_id.get(i) if i is not None else None
    if r is not None and (not isin or isin == r["isin"]):
        return r, "id"
    if isin and dt:
        cands = [x for x in por_isin.get(isin, []) if x["ex"] and abs(P.cal.dist(x["ex"], dt)) <= 3]
        if cands:
            pref = ("split_unknown", "split", "convert", "inkind", "merger_shares") if tipo in QTD | {
                "cisao_em_acoes", "troca_codigo", "incorporacao", "sem_evento"} else ("div", "jcp", "split_unknown")
            cands.sort(key=lambda x: (pref.index(x["kind"]) if x["kind"] in pref else 9, abs(P.cal.dist(x["ex"], dt))))
            return cands[0], "isin_data"
        c = P.dm_para(isin, dt, 10) if isin in P.dm else None
        if c:
            base = {"isin": isin, "ticker": c["ticker"], "ex": c["data"], "r_preco": c["r"], "flag": c["flag"],
                    "deslocado": int(c["data"] != dt)}
            return base, "novo"
    return None, "nao_casado"


_UNIV = {}


def classe_do_universo(P, papel, isin, d):
    """O ISIN é, no último fim de mês até d, o papel líquido (sessoes_neg_252 >= 200, vol_medio_63 >= 2e6) de maior
    volume da sua empresa (aproximação da classe negociada da seção 3.2)."""
    if not _UNIV:
        for dr, i, tk, s252, v63 in P.liq:
            if i in papel and (s252 or 0) >= 200 and (v63 or 0) >= 2e6:
                cd = papel[i]["cd_cvm"] or ("emissor", papel[i]["emissor"])
                best = _UNIV.setdefault(dr, {}).get(cd)
                if best is None or v63 > best[1]:
                    _UNIV[dr][cd] = (i, v63)
        _UNIV["_datas"] = sorted(k for k in _UNIV)
    ds = [x for x in _UNIV["_datas"] if x <= (d or "")]
    if not ds or isin not in papel:
        return False
    cd = papel[isin]["cd_cvm"] or ("emissor", papel[isin]["emissor"])
    b = _UNIV[ds[-1]].get(cd)
    return bool(b and b[0] == isin)


def _marca(r, ref, d, extra=""):
    r["doc_ref"] = (r.get("doc_ref") + "; " if r.get("doc_ref") else "") + ref
    cit = (d.get("citacao") or "")[:120]
    r["nota"] = ((r["nota"] + "; ") if r["nota"] else "") + "doc %s (%s, confiança %s)%s%s" % (
        ref, d.get("tipo_fonte") or "fonte", d.get("confianca") or "n/d",
        ("; checagem: " + d["checagem_preco"][:60]) if d.get("checagem_preco") else "", extra)
    if cit:
        r["nota"] += '; "%s"' % cit
    fo = (d.get("fontes") or "")[:200]
    if fo:
        r["fontes"] = (r["fontes"] + "; " if r["fontes"] else "") + "doc:" + fo


def _evento(P, papel, eventos, por_id, por_isin, caixa_dia, lag, d, ref):
    tipo = (d.get("tipo") or "").strip().lower()
    baixa = (d.get("confianca") or "").strip().lower() in BAIXA
    r, como = _resolve(P, eventos, por_id, por_isin, d)
    if r is None:
        return "nao_casado", None, "id/ISIN/data não encontrados"
    if r.get("isin") in SEGMENTOS and r.get("ex") in [x[0] for x in SEGMENTOS[r["isin"]]]:
        r["doc_ref"] = (r.get("doc_ref") + "; " if r.get("doc_ref") else "") + ref
        return "segmento_isin", r.get("id"), "ISIN com dois emissores: ver segmenta()"
    novo_base = como == "novo"
    if novo_base:
        r = dict(r, id=None, kind=None, fontes="", nota="", usar=0)
    dt_doc = data(d.get("ex_b3")) or data(d.get("data_ex"))
    c3 = int(dt_doc is None or abs(P.cal.dist(r["ex"], dt_doc)) <= 3)
    dois = n_fontes(d.get("fontes")) >= 2
    if tipo == "nao_encontrado" or not tipo:
        if not novo_base:
            _marca(r, ref, d)
        return "sem_termos", r.get("id"), "nada aplicado"
    if tipo == "sem_evento":
        if novo_base:
            return "nao_casado", None, "sem_evento sem candidato"
        if baixa and classe_do_universo(P, papel, r["isin"], r["ex"]):
            # rc5: confiança baixa só descarta se o papel não for a classe negociada da empresa no universo
            r["nota"] += "; doc %s: sem_evento com confiança baixa, mas o papel é a classe da empresa no universo " \
                         "nessa data: mantido não reconciliado" % ref
            r["doc_ref"] = (r.get("doc_ref") + "; " if r.get("doc_ref") else "") + ref
            return "mantido_baixa_universo", r["id"], "sem_evento baixa"
        r["usar"] = 0
        r["substituido"] = True
        _marca(r, ref, d, "; documento: não houve evento (candidato descartado)")
        return "descartado", r["id"], "sem_evento"
    if tipo in QTD:
        f = fator_orientado(tipo, num(d.get("fator")) or num(d.get("relacao")))
        if f is None:
            return "invalido", r.get("id"), "fator ausente"
        rp = r.get("r_preco")
        c5 = int(rp is not None and abs(rp * f - 1) <= TOL_PRECO)
        outro_doc = r["kind"] == "split" and r.get("factor") and abs(r["factor"] / f - 1) <= 0.01 and \
            ("brapi" in r["fontes"] or "fre:" in r["fontes"])
        # rc6 (antes da etapa 0): o fator do FRE que eventos_qtd registrou na nota ("FRE documenta fator X") também é
        # segundo documento quando concorda com a linha (ex.: BBRK3 2018, grupamento 10:1 do FRE e do comunicado)
        m_fre = re.search(r"FRE documenta fator ([0-9.eE+-]+)", r.get("nota") or "")
        if not outro_doc and m_fre and "fre:" in (r.get("fontes") or ""):
            try:
                outro_doc = abs(float(m_fre.group(1)) / f - 1) <= 0.01
            except (ValueError, ZeroDivisionError):
                pass
        dinheiro_ignorado = bool(num(d.get("dinheiro_por_acao")))
        ok = c3 and (c5 or dois or outro_doc)
        alvo = r
        if novo_base:
            alvo["chave"] = "doc|%s|%s|%s" % (ref, r["isin"], r["ex"])
            alvo["doc_ref"] = None
            eventos.append(alvo)
        alvo.update(kind="split", factor=f, c4=1, c5=c5, c3=c3, usar=1,
                    c2=int(bool(flag_tokens(r.get("flag")) & {"B", "G", "X"})),
                    status="comprovado" if ok and not baixa else "estimado")
        alvo.pop("substituido", None)
        _marca(alvo, ref, d, "; fator %g; %s" % (f, "razão de preço em ±15%" if c5 else
                                                  "dois documentos" if (dois or outro_doc) else "preço não confere"))
        return "aplicado_" + alvo["status"], alvo.get("id"), "split %g%s" % (
            f, "; AVISO: dinheiro_por_acao de linha de quantidade não é aplicado (use uma linha reducao_capital_dinheiro)"
            if dinheiro_ignorado else "")
    # tipos que viram outro evento: o candidato sai e entra a linha documentada
    novos = []
    st = "estimado" if baixa else "comprovado"
    cash = num(d.get("dinheiro_por_acao"))
    to_isin = d.get("ativo_recebido_isin") or (P.isin_do_ticker(d["ativo_recebido_ticker"].upper(), r["ex"])
                                               if d.get("ativo_recebido_ticker") else None)
    rel = relacao(d.get("relacao"), papel.get(r["isin"], {}).get("classe") == "UNT") or num(d.get("fator"))
    if tipo == "troca_codigo":
        rel = num(d.get("fator")) or rel        # o texto da relação cita tickers ('GOLL4 -> GOLL54')
    pay = (datetime.date.fromisoformat(r["ex"]) + datetime.timedelta(days=lag)).isoformat()
    dcom = data(d.get("data_com"))
    if tipo in ("reducao_capital_dinheiro", "dividendo_extraordinario"):
        if cash is None:
            return "invalido", r.get("id"), "dinheiro_por_acao ausente"
        if r["kind"] in ("div", "jcp") and not novo_base:
            # rc6: o documento traz o valor, não a data: mantém a data documentada da brapi, se houver; senão,
            # data-limite (a do DFC/FRE da estimativa substituída não vale para o valor documentado)
            pd_ = r.get("pay_doc") if (r.get("fontes") or "").startswith("brapi:") else None
            r.update(kind="div", value=cash, status=st if c3 else "estimado", c4=1, usar=1, fontes="", c2=1,
                     pay_doc=pd_, data_limite=None, origem_fre=False)
            if dcom and not r.get("data_com"):
                r["data_com"] = dcom        # rc6: data-com documentada (documentos_pagamento.csv)
            r.pop("substituido", None)
            _marca(r, ref, d, "; %s %.6g/ação" % (tipo, cash))
            return "aplicado_" + r["status"], r["id"], tipo
        iguais = [x for x in por_isin.get(r["isin"], []) if x["kind"] in ("div", "jcp") and x["ex"] == r["ex"]
                  and x.get("value") and abs(x["value"] / cash - 1) <= 0.02]
        if iguais:                                  # o provento já existe (ex.: brapi): só ganha o documento
            x = iguais[0]
            x["status"] = "estimado" if baixa else "comprovado"
            x["usar"] = 1
            x["nota"] = x["nota"].replace("evento de quantidade não documentado na mesma data", "").strip("; ")
            _marca(x, ref, d, "; confirma o valor %.6g/ação (dois documentos)" % cash)
            if not novo_base:
                r["usar"] = 0
                r["substituido"] = True
                _marca(r, ref, d, "; salto explicado pelo provento documentado (%s)" % tipo)
            return "aplicado_" + x["status"], r.get("id"), "%s confirma provento existente" % tipo
        novos.append(_novo(r, kind="div", value=cash, pay=pay, status=st if c3 else "estimado", c2=1,
                           label=tipo.upper(), nota="sem data de pagamento no documento (antes: ex + %d dias)" % lag,
                           pay_doc=None, pay_presumido=pay, data_com=dcom))
    elif tipo == "cisao_em_acoes":
        if not rel or not to_isin:
            return "invalido", r.get("id"), "relação ou papel recebido ausente"
        c5 = None
        pto, _ = P.fech_ate(to_isin, r["ex"], 10)
        c = next((c for c in P.dm.get(r["isin"], []) if c["data"] == r["ex"]), None)
        if pto and c and c["fech_ant"] and c["abertura"]:
            chk = (c["fech_ant"] - c["abertura"] - caixa_dia.get((r["isin"], r["ex"]), 0.0) - (cash or 0)) / (rel * pto)
            c5 = int(abs(chk - 1) <= TOL_PRECO)
        ok = c3 and (c5 or dois)
        novos.append(_novo(r, kind="inkind", ratio=rel, to_isin=to_isin, c5=c5,
                           to_ticker=(d.get("ativo_recebido_ticker") or P.ticker_em(to_isin, r["ex"]) or "").upper() or None,
                           status="comprovado" if ok and not baixa else "estimado", label="CISAO",
                           nota="" if pto else "papel recebido sem preço no COTAHIST na data"))
        if cash:
            novos.append(_novo(r, kind="div", value=cash, pay=pay, status=st, c2=1, label="CISAO_DINHEIRO",
                               pay_doc=None, pay_presumido=pay))
    elif tipo == "troca_codigo":
        to = to_isin or r.get("to_isin")
        if not to:
            return "invalido", r.get("id"), "papel novo ausente"
        if r["kind"] == "convert" and not novo_base:
            rp = r["ratio"] if r.get("status") == "nao_reconciliado" else None     # razão de preço antiga/nova
            r.update(ratio=rel or 1.0, to_isin=to, status=st, c4=1, usar=1)
            r["nota"] = r["nota"].replace(": relação não documentada", " (antes da documentação)")
            extra = ""
            if rp and abs(rp / (rel or 1.0) - 1) > TOL_PRECO:
                r["c5"] = 0
                extra = "; ATENÇÃO: preço antigo / novo = %.3f com relação documentada %g: diluição econômica (o preço " \
                        "cai sem mudança na quantidade), não grupamento (rc5)" % (rp, rel or 1.0)
            _marca(r, ref, d, extra)
            return "aplicado_" + st, r["id"], "convert"
        novos.append(_novo(r, kind="convert", ratio=rel or 1.0, to_isin=to, to_ticker=P.ticker_em(to, r["ex"]),
                           status=st, label="TROCA_CODIGO"))
    elif tipo == "incorporacao":
        if not rel or not to_isin:
            return "invalido", r.get("id"), "relação ou incorporadora ausente"
        novos.append(_novo(r, kind="merger_shares", ratio=rel, to_isin=to_isin, status=st,
                           to_ticker=P.ticker_em(to_isin, r["ex"]), label="INCORPORACAO"))
        if cash:
            novos.append(_novo(r, kind="div", value=cash, pay=pay, status=st, c2=1, label="INCORPORACAO_DINHEIRO",
                               pay_doc=None, pay_presumido=pay))
    else:
        return "tipo_desconhecido", r.get("id"), tipo
    if not novo_base:
        r["usar"] = 0
        r["substituido"] = True
        _marca(r, ref, d, "; substituído por linha documentada (%s)" % tipo)
    for k, x in enumerate(novos):
        x["chave"] = "doc|%s|%s|%s|%d" % (ref, r["isin"], r["ex"], k)
        _marca(x, ref, d)
        eventos.append(x)
    return "aplicado_" + novos[0]["status"], r.get("id"), "%s -> %s" % (tipo, ",".join(x["kind"] for x in novos))


# ======================================================================== saídas documentadas
ISIN_RE = re.compile(r"BR[A-Z0-9]{10}")

# Interpretação explícita das linhas cujo texto livre não basta (chave: cd_cvm). Cada entrada cita o trecho da linha
# do CSV que a justifica; o resto é lido das colunas pelo parser genérico.
INTERPRETA = {
    20842: {"cenario": "MAGG3: duas alternativas (R$19,85 + 0,1998 RHI Magnesita N.V., sem preço na base; ou R$35,56 "
                       "em dinheiro, 1,67x abaixo do fechamento); termos não aplicáveis com clareza (rc5: sem documento)"},
    16306: {"suspenso": "RSID3: suspensão do registro pela CVM, não é saída (rc5: carregado como suspenso, seção 3.6)"},
    24171: {"cenario": "CRFB3: classes de eleição A/B/C; relação final de B e C e opção padrão não encontradas (rc5)"},
    21199: {"cenario": "BPAN4: relação final (ajustes de dez/2025) não lida (rc5)"},
    26085: {"cenario": "BRIT3: relação não encontrada no documento (confiança baixa)"},
    23493: {"cenario": "DMMO3: eleição entre ações da OPCO (não listada, sem preço) e resgate em dinheiro R$1,904; "
                       "padrão não encontrado e a alternativa só em ações não é avaliável (rc5)"},
    12319: {"falencia": "BLUT3/BLUT4: falência sem valor de saída (rc5: regra da seção 3.6 para falência)"},
    25640: {"relacao": 0.9 * 0.762376237623, "dinheiro": 1.15,
            "nota": "AESB3: opção (1) padrão citada na linha ('90% ações Auren + R$1,15 (PADRAO se não houve eleição)'): "
                    "0,9 x 0,762376 = 0,686139 Auren + R$1,15; registradas (2) R$5,77 + 50% e (3) R$11,55"},
    24252: {"nota": "SMLS3: opção 1 (base) da linha; opção 2 (R$18,51 + 0,1650 GOLL4) registrada"},
    25135: {"so_dinheiro": 8.00, "estimado": True,
            "nota": "BOAS3: três opções de mesmo valor nominal (R$8,00); padrão não encontrado; valor documentado R$8,00"},
    26093: {"so_dinheiro": 10.56, "estimado": True,
            "nota": "CLSA3: três opções de mesmo valor (R$10,56); padrão não encontrado; valor documentado R$10,56"},
    20354: {"extra": [("BRLANDACNOR9", 3.32367074)],
            "nota": "TESA3: 0,08588495 SLCE3 + 3,32367074 LAND3 por ação (Fato Relevante de conclusão de 02/08/2021; "
                    "rc6: a dúvida de formatação '3.323.67074' da notícia fica resolvida e a saída deixa de ser estimada)"},
    20494: {"to": "BRIGTICDAM16", "nota": "IGTA3: 0,15964 ON + 0,31929 PN = 0,15964 unit IGTI11 (1 ON + 2 PN)"},
    25755: {"relacao": 0.027304790833, "nota": "MODL3: 0,027304790833 BDR XPBR31 por ação (via 1 PN XP Brasil)"},
    24406: {"dinheiro": 0.0, "nota": "Inter: alternativa padrão = BDRs INBR31 (cash-out com rateio registrado)"},
    2577: {"to": "BRAUREACNOR9", "nota": "CESP: 1,544114302635 ON VTRM/Auren + R$0,40 (0,022434625149 PN resgatáveis "
                                         "x R$17,829582502256), Fato Relevante de 23/03/2022 (rc6: a relação 6,5679 era "
                                         "a de antes do grupamento da VTRM)"},
    22365: {"to": "BRRRRPACNOR5", "nota": "ENAT3: relação 0,809225 do documento (a brapi trazia 0,8050127)"},
}


def _datas(txt):
    return [x for x in re.findall(r"\d{4}-\d{2}-\d{2}", txt or "")]


def _num_txt(txt):
    v = num(txt)
    if v is not None:
        return v
    m = re.search(_NUM, txt or "")
    return num(m.group(1)) if m else None


def _isins_linha(d):
    return set(ISIN_RE.findall(d.get("isin") or "")), {t.strip().upper() for t in re.split(r"[,;/ ]+", d.get("ticker") or "") if t.strip()}


def _gate(P, isin, dult, rel, to, cash, extra):
    """Valor implícito no último pregão do alvo (relação x adquirente + dinheiro) / fechamento do alvo."""
    pa, da = P.fech_ate(isin, dult, 10)
    if not pa:
        return None
    val = cash or 0.0
    for t, r in [(to, rel)] + list(extra or []):
        pb, _ = P.fech_ate(t, da, 5)
        if pb is None:
            pb, _ = P.fech_apos(t, da, 10)
        if pb is None:
            return None
        val += r * pb
    return val / pa


def aplica_saidas(P, papel, eventos, saida, lag, linhas, nome, log):
    por_cd = {}
    for ln, d in linhas:
        try:
            cd = int(float(d.get("cd_cvm") or "x"))
        except ValueError:
            cd = None
        if cd is None:
            isins, tks = _isins_linha(d)
            for s in saida:
                if isins & set((s["isins"] or "").split(",")) or tks & set((s["tickers"] or "").split(",")):
                    cd = s["cd_cvm"]
                    break
        por_cd.setdefault(cd, []).append((ln, d))
    smap = {s["cd_cvm"]: s for s in saida if s["cd_cvm"] is not None}
    for cd, rows in por_cd.items():
        s = smap.get(cd)
        if s is None:
            for ln, d in rows:
                log.append((nome, ln, d.get("cd_cvm") or d.get("ticker", ""), "nao_casado", None, "empresa fora de `saida`"))
            continue
        try:
            _saida_empresa(P, papel, eventos, s, lag, rows, nome, log)
        except Exception as e:                  # noqa: BLE001 - linha ruim não derruba o build
            for ln, d in rows:
                log.append((nome, ln, str(cd), "erro", None, "%s: %s" % (type(e).__name__, e)))


def _saida_empresa(P, papel, eventos, s, lag, rows, nome, log):
    cd = s["cd_cvm"]
    it = INTERPRETA.get(cd, {})
    refs = ["%s:%d" % (nome, ln) for ln, _ in rows]
    s["doc_ref"] = "; ".join(refs)
    d0 = rows[0][1]
    baixa_emp = any((d.get("confianca") or "").strip().lower() in BAIXA for _, d in rows)
    for e in s["papeis"]:
        e["doc_ref"] = s["doc_ref"]
    # casos sem termos aplicáveis
    for chave, trat, st in (("suspenso", "suspenso", "suspenso"), ("cenario", "cenario_3.6", "cenario"),
                            ("falencia", "cenario_3.6", "cenario")):
        if chave in it:
            for e in s["papeis"]:
                e.update(tratamento=trat, status=st, nota=it[chave])
                if chave == "falencia":
                    e["categoria"] = "falencia"
                    if not e["sessao_saida"]:
                        dd = data(d0.get("data_leilao_ou_ultimo_dia"))
                        e["sessao_saida"] = P.cal.em_ou_apos(dd) if dd else None
                if chave == "suspenso":
                    e["sessao_saida"] = None
            if chave == "falencia":
                s["categoria"] = "falencia"
            s["status_doc"] = st
            for ln, d in rows:
                log.append((nome, ln, str(cd), "sem_termos_" + chave, None, it[chave][:80]))
            return
    statuses = []
    for e in s["papeis"]:
        # linha específica da classe (ISIN ou ticker), senão a única linha da empresa
        alvo = None
        for ln, d in rows:
            isins, tks = _isins_linha(d)
            if e["isin"] in isins or (e["ticker"] or "") in tks:
                alvo = (ln, d)
                break
        derivado_unit = False
        if alvo is None:
            alvo = rows[0]
            if len(rows) > 1:
                e["nota"] = "mais de uma linha e nenhuma da classe: usada %s:%d" % (nome, alvo[0])
        ln, d = alvo
        ref = "%s:%d" % (nome, ln)
        e["doc_ref"] = ref
        tipo = (d.get("tipo") or "").strip().lower()
        baixa = (d.get("confianca") or "").strip().lower() in BAIXA
        dult = data(d.get("data_leilao_ou_ultimo_dia")) or e["ultimo_negocio"]
        liq_txt = d.get("data_liquidacao_ou_credito") or ""
        dliq = (_datas(liq_txt) or [None])[0]
        nota = it.get("nota", "")
        if tipo in ("opa_dinheiro", "incorporacao_dinheiro") or "so_dinheiro" in it:
            v = it.get("so_dinheiro", _num_txt(d.get("dinheiro_por_acao")))
            if v is None:
                log.append((nome, ln, str(cd), "invalido", None, "dinheiro_por_acao ausente"))
                continue
            if dliq:
                sess, flag = P.cal.em_ou_apos(dliq), ""
            else:
                base = data(d.get("data_leilao_ou_ultimo_dia")) or e["ultimo_negocio"]
                sess, flag = P.cal.desloc(P.cal.em_ou_apos(base), 2), "liquidação ausente: leilão + 2 pregões (D+2)"
            st = "estimado" if (baixa or it.get("estimado")) else "documentado"
            e.update(tratamento="dinheiro", valor_documentado=v, sessao_saida=sess, status=st,
                     nota="; ".join(x for x in (nota, flag, "OPA: sem trava de preço (prêmio é normal)") if x))
            statuses.append(st)
            log.append((nome, ln, str(cd), "aplicado_" + st, None, "%s %s %.6g" % (e["ticker"], tipo, v)))
            continue
        if tipo in ("incorporacao_acoes", "incorporacao_mista", "troca_por_bdr"):
            rel = it.get("relacao")
            if rel is None:
                rel = relacao(d.get("relacao"), e["classe"] == "UNT")
                if e["classe"] == "UNT" and not re.search(r"\bunits?\b", d.get("relacao") or "", re.I) and \
                        e["isin"] not in _isins_linha(d)[0]:
                    pp = papel.get(e["isin"], {})
                    k = (pp.get("unit_on") or 0) + (pp.get("unit_pn") or 0)
                    if k and rel:
                        rel, derivado_unit = rel * k, True
                    else:
                        rel = None
            to = it.get("to") or (ISIN_RE.findall(d.get("adquirente_isin") or "") or [None])[0]
            if not to and d.get("adquirente_ticker"):
                to = P.isin_do_ticker(re.split(r"[ (]", d["adquirente_ticker"].strip())[0].upper(), dult)
            cash = it.get("dinheiro")
            if cash is None:          # mista: dinheiro_por_acao (dinheiro_adicional às vezes traz o total em R$)
                cash = 0.0 if tipo == "incorporacao_acoes" else (_num_txt(d.get("dinheiro_por_acao")) or
                                                                  _num_txt(d.get("dinheiro_adicional")))
            if not rel or not to:
                e.update(tratamento="cenario_3.6", status="cenario",
                         nota="; ".join(x for x in (nota, "relação ou adquirente não interpretável") if x))
                statuses.append("cenario")
                log.append((nome, ln, str(cd), "invalido", None, "%s: relação/adquirente" % e["ticker"]))
                continue
            extra = it.get("extra", [])
            g = _gate(P, e["isin"], e["ultimo_negocio"], rel, to, cash, extra)
            st = "estimado" if (baixa or it.get("estimado") or g is None or abs(g - 1) > TOL_PRECO or derivado_unit) \
                else "documentado"
            ex = P.cal.prox_apos(e["ultimo_negocio"])
            m = re.search(r"(?:caixa|dinheiro)\D{0,25}(\d{4}-\d{2}-\d{2})", liq_txt, re.I)
            dcash = m.group(1) if m else dliq
            flag = "" if dcash else "data do dinheiro ausente: ex + 2 pregões"
            dcash = dcash or P.cal.desloc(ex, 2)
            for x in [x for x in eventos if x["isin"] == e["isin"] and x["kind"] == "merger_shares" and x.get("usar")]:
                x["usar"] = 0
                x["nota"] += "; substituído por %s" % ref
            base = {"isin": e["isin"], "ticker": e["ticker"], "ex": ex}
            novos = []
            for k, (t, r) in enumerate(extra):          # outro papel recebido no mesmo ato: espécie antes da troca
                novos.append(_novo(base, kind="inkind", ratio=r, to_isin=t, to_ticker=P.ticker_em(t, ex),
                                   status="comprovado" if st == "documentado" else "estimado", label=tipo.upper(),
                                   r_preco=None, flag=None))
            novos.append(_novo(base, kind="merger_shares", ratio=rel, to_isin=to, to_ticker=P.ticker_em(to, ex),
                               c5=None if g is None else int(abs(g - 1) <= TOL_PRECO),
                               status="comprovado" if st == "documentado" else "estimado", label=tipo.upper(),
                               r_preco=None, flag=None))
            if cash:
                # rc6: data do dinheiro documentada (liquidação); referência = último negócio do papel (a data-ex
                # convencional é o pregão seguinte). Sem data: leilão + 2 pregões (seção 3.6), marcado na nota.
                novos.append(_novo(base, kind="div", value=cash, pay=dcash,
                                   status="comprovado" if st == "documentado" else "estimado", c2=None,
                                   label=tipo.upper() + "_DINHEIRO", r_preco=None, flag=None, pay_doc=dcash,
                                   ex_doc=e["ultimo_negocio"], pay_convencao_d2=not bool(m or dliq)))
            gtxt = "valor implícito / fechamento = %s" % ("%.3f" % g if g else "n/d")
            for k, x in enumerate(novos):
                x["chave"] = "doc|%s|%s|%d" % (ref, e["isin"], k)
                x["doc_ref"] = ref
                x["fontes"] = "doc:" + (d.get("fontes") or "")[:200]
                x["nota"] = "; ".join(y for y in (nota, gtxt, flag, "BDR fora do universo: as recebidas são vendidas no "
                                                  "pregão seguinte (seção 3.5)" if tipo == "troca_por_bdr" else "",
                                                  "relação da unit derivada da composição" if derivado_unit else "",
                                                  "confiança baixa" if baixa else "") if y)
                eventos.append(x)
            e.update(tratamento="merger_shares", relacao=rel, to_isin=to, dinheiro=cash, razao_gate=g, status=st,
                     sessao_saida=ex, nota=novos[-1]["nota"] if not cash else novos[-2]["nota"])
            statuses.append(st)
            log.append((nome, ln, str(cd), "aplicado_" + st, None, "%s merger %.6g + %.4g (%s)" % (
                e["ticker"], rel, cash or 0, gtxt)))
            continue
        if tipo == "falencia_liquidacao":
            v = _num_txt(d.get("dinheiro_por_acao"))
            e.update(categoria="falencia", tratamento="dinheiro" if v is not None else "cenario_3.6",
                     valor_documentado=v, status="documentado" if v is not None else "cenario")
            statuses.append(e["status"])
            continue
        e.update(nota="; ".join(x for x in (nota, "tipo '%s' sem termos aplicáveis" % tipo) if x))
        statuses.append(e["status"])
        log.append((nome, ln, str(cd), "sem_termos", None, tipo))
    s["status_doc"] = ("documentado" if statuses and all(x == "documentado" for x in statuses) else
                       "estimado" if any(x in ("documentado", "estimado") for x in statuses) else
                       (statuses[0] if statuses else None))
    if baixa_emp and s["status_doc"] == "documentado":
        s["status_doc"] = "estimado"
