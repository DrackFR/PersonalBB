"""Camada de eventos societários do backtest pré-registrado (seções 3.1, 3.2, 3.4, 3.5, 3.6 e 14.4 da especificação v3).

Uso (idempotente; recria base/eventos.sqlite e base/relatorio_eventos.md):
    python3 -I pipeline/eventos.py

Entradas só-leitura: base/precos.sqlite, base/cadastro.sqlite, base/fundamentos.sqlite, o kv do terminal
(/home/claude/bt/data/personalbb.sqlite, lido por inteiro a cada execução: tickers novos da brapi entram sem mudar código)
e, se existirem, base/documentos_eventos.csv e base/documentos_saidas.csv (termos documentados por pesquisa).
Amostra reservada (jul/2012–mai/2018): só razões de preço nas datas candidatas a evento, para reconciliação; nenhum
retorno é calculado; a base não grava razões de preço nessas datas.

Identificadores: `evento.id` é estável entre execuções. Cada evento tem uma chave de origem (`id_registro.chave`); a
tabela `id_registro` da execução anterior é lida no início e os ids são reaproveitados; eventos novos recebem ids novos.

Mapeamento para qmodv3/sim.py: ver pipeline/eventos_sim.py (carrega_para_sim).
"""
import collections
import datetime
import os
import sqlite3
import sys
import time

sys.dont_write_bytecode = True          # não escreve __pycache__ fora dos caminhos permitidos
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import eventos_base  # noqa: E402
from eventos_base import (DESENV, Precos, load_brapi, em_janela, flag_tokens, mediana)  # noqa: E402
from eventos_papel import build_papel  # noqa: E402
from eventos_qtd import build_qtd  # noqa: E402
from eventos_caixa import (build_caixa_brapi, carrega_totais, marcadores_caixa, estima_agregado, valida,  # noqa: E402
                           resumo_validacao, teste_ajuste, fatores_qtd)
import eventos_momento  # noqa: E402
from eventos_saida import build_saida, build_convert, build_direitos  # noqa: E402
import eventos_docs  # noqa: E402

SCHEMA = """
CREATE TABLE meta (chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE papel (
  isin TEXT PRIMARY KEY, cd_cvm INTEGER, classe TEXT, tipo TEXT, emissor TEXT, tickers TEXT, ticker_ultimo TEXT,
  primeiro_negocio TEXT, ultimo_negocio TEXT, ultimo_negocio_c02 TEXT, sessoes INTEGER, volume REAL,
  volume_desenv REAL, nomres TEXT, fonte_vinculo TEXT, confianca TEXT, score_nome REAL, unit_on INTEGER,
  unit_pn INTEGER, cobertura_brapi INTEGER, nota TEXT);
CREATE TABLE evento (
  id INTEGER PRIMARY KEY, isin TEXT, ticker TEXT, cd_cvm INTEGER, kind TEXT, ex TEXT, pay TEXT,
  value_per_share REAL, factor REAL, ratio REAL, to_isin TEXT, to_ticker TEXT, status TEXT,
  c1_isin INTEGER, c2_especi INTEGER, c3_data INTEGER, c4_documento INTEGER, c5_preco INTEGER,
  data_deslocada INTEGER, usar_no_sim INTEGER, uso_sinal INTEGER, sinal_disponivel_em TEXT, flag_especi TEXT,
  razao_preco REAL, rate_brapi REAL, ajuste_brapi REAL, rotulo TEXT, janela_reservada INTEGER, fontes TEXT,
  doc_ref TEXT, nota TEXT, chave TEXT UNIQUE, pay_presumido TEXT, pagamento TEXT, credito_bloqueado INTEGER);
CREATE TABLE saida (
  chave TEXT PRIMARY KEY, cd_cvm INTEGER, nome TEXT, isins TEXT, tickers TEXT, isin_principal TEXT,
  ticker_principal TEXT, ultimo_negocio TEXT, ultimo_negocio_c02 TEXT, ultimo_fech REAL, dt_cancel TEXT,
  sessao_cancel TEXT, motivo_cancel TEXT, motivo_grupo TEXT, categoria TEXT, sit_emissor TEXT,
  valor_documentado REAL, status TEXT, status_doc TEXT, adquirente_cd INTEGER, adquirente_isin TEXT,
  adquirente_fonte TEXT, relacao REAL, doc_ref TEXT, nota TEXT);
CREATE TABLE saida_papel (
  isin TEXT PRIMARY KEY, cd_cvm INTEGER, ticker TEXT, classe TEXT, ultimo_negocio TEXT, ultimo_fech REAL,
  sessao_saida TEXT, categoria TEXT, tratamento TEXT, valor_documentado REAL, relacao REAL, to_isin TEXT,
  dinheiro REAL, razao_gate REAL, status TEXT, doc_ref TEXT, nota TEXT);
CREATE TABLE papel_segmento (isin TEXT, inicio TEXT, fim TEXT, cd_cvm INTEGER, ticker_sim TEXT, sucessor_isin TEXT,
  relacao REAL, nota TEXT, PRIMARY KEY (isin, inicio));
CREATE TABLE cobertura (
  data_ref TEXT, status TEXT, n INTEGER, frac REAL, n_listado_com_brapi INTEGER, n_listado_sem_brapi INTEGER,
  n_deslistado INTEGER, PRIMARY KEY (data_ref, status));
CREATE TABLE validacao_agregado (metodo TEXT, ano TEXT, n INTEGER, mediana_erro_abs REAL, frac_10 REAL,
  frac_25 REAL, mediana_erro REAL, PRIMARY KEY (metodo, ano));
CREATE TABLE teste_brapi (teste TEXT, grupo TEXT, hipotese TEXT, n INTEGER, mediana_log REAL, mediana_abs_log REAL,
  frac_10 REAL, frac_25 REAL);
CREATE TABLE documento_ingestao (arquivo TEXT, linha INTEGER, id_doc TEXT, resultado TEXT, evento_id INTEGER,
  detalhe TEXT);
CREATE TABLE diagnostico (chave TEXT PRIMARY KEY, valor TEXT);
CREATE INDEX ev_isin ON evento(isin, ex);
CREATE INDEX ev_kind ON evento(kind, status);
"""

STATUS_ORDEM = ["nao_reconciliado_qtd", "estimado_qtd", "estimado_caixa", "imputado", "comprovado", "sem_evento"]
REGISTRO = {}            # chave -> (id, isin, ex, kind), lido da execução anterior


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def le_registro():
    REGISTRO.clear()
    if not os.path.exists(eventos_base.OUT_DB):
        return
    try:
        con = sqlite3.connect("file:%s?mode=ro" % eventos_base.OUT_DB, uri=True)
        for ch, i, isin, ex, kind in con.execute("SELECT chave, id, isin, ex, kind FROM id_registro"):
            REGISTRO[ch] = (i, isin, ex, kind)
        con.close()
    except sqlite3.Error:
        REGISTRO.clear()        # base anterior sem registro: ids atribuídos na ordem (isin, ex, kind), como antes


def atribui_ids(eventos):
    vistos = collections.Counter()
    for r in eventos:
        ch = r.get("chave") or "outro|%s|%s|%s|%s" % (r["isin"], r["ex"], r["kind"], r["fontes"])
        vistos[ch] += 1
        if vistos[ch] > 1:
            ch = "%s#%d" % (ch, vistos[ch])
        r["chave"] = ch
    prox = max([v[0] for v in REGISTRO.values()] + [0]) + 1
    for r in eventos:
        if r["chave"] in REGISTRO:
            r["id"] = REGISTRO[r["chave"]][0]
        else:
            r["id"] = prox
            REGISTRO[r["chave"]] = (prox, r["isin"], r["ex"], r["kind"])
            prox += 1


def main():
    t0 = time.time()
    diag = collections.OrderedDict()
    le_registro()
    P = Precos()
    log("precos", len(P.close), "ISINs")
    papel, excl, emp = build_papel(P)
    log("papel", len(papel))
    B = load_brapi()
    diag["brapi_tickers"] = len(B)
    qtd, outros, qstats, usados = build_qtd(P, papel, B)
    log("qtd", len(qtd))

    # proventos brapi (1ª passada) para explicar saltos em datas com provento documentado grande
    cx, cstats = build_caixa_brapi(P, B, papel, qtd)
    dv = collections.defaultdict(float)
    for r in cx:
        if r["c3"]:
            dv[(r["isin"], r["ex"])] += r["value"]
    keep = []
    for r in qtd:
        if r["kind"] == "split_unknown" and r.get("hint") == "caixa" and (r["isin"], r["ex"]) in dv:
            fa = r["r_preco"]
            c = next((c for c in P.dm[r["isin"]] if c["data"] == r["ex"]), None)
            y = dv[(r["isin"], r["ex"])] / c["fech_ant"] if c and c["fech_ant"] else None
            if y is not None and y < 1 and abs(fa / (1 - y) - 1) <= 0.15:
                qstats["salto_explicado_por_provento"] += 1
                continue
        keep.append(r)
    qtd = keep
    cx, cstats = build_caixa_brapi(P, B, papel, qtd)
    log("caixa brapi", len(cx))

    # estimativa agregada (híbrida: FRE por classe até o exercício 2021; DFC caixa depois e onde não há FRE)
    # rc6: ações em circulação reconciliadas e levadas à data pelos desdobramentos/grupamentos registrados
    fat = fatores_qtd(papel, qtd)
    dfc, fre, capl, acoes = carrega_totais(fat, diag)
    marc = marcadores_caixa(P, papel)
    e_dfc, sobra_dfc = estima_agregado(P, papel, "dfc", 0, dfc, fre, capl, acoes, marc, fatores=fat)
    e_fre, sobra_fre = estima_agregado(P, papel, "fre", 0, dfc, fre, capl, acoes, marc, fatores=fat)
    e_dfc28, _ = estima_agregado(P, papel, "dfc", int(cstats["lag_mediano_dias"]), dfc, fre, capl, acoes, marc,
                                 fatores=fat)
    fy = collections.defaultdict(set)
    for (isin, d) in e_fre:
        fy[isin].add(d[:4])
    hib = {}
    for k, v in e_dfc.items():
        if not (k[1][:4] <= "2021" and k[1][:4] in fy[k[0]]):
            hib[k] = v
    for k, v in e_fre.items():
        if k[1][:4] <= "2021":
            hib[k] = v
    val = {}
    for nome, est in (("dfc", e_dfc), ("dfc_lag", e_dfc28), ("fre", e_fre), ("hibrido", hib)):
        val[nome] = resumo_validacao(valida(P, papel, cx, est, qtd))
    bv = collections.defaultdict(float)
    for r in cx:
        if r["status"] == "comprovado":
            bv[(r["isin"], r["ex"])] += r["value"]
    er = [abs(hib[k][0] - v) / v for k, v in bv.items() if k in hib and v > 0 and not em_janela(k[1])]
    diag["agregado_evento_n"] = len(er)
    diag["agregado_evento_mediana_erro_abs"] = round(mediana(er), 4) if er else None
    diag["agregado_evento_frac_25"] = round(sum(x <= 0.25 for x in er) / len(er), 4) if er else None
    diag["agregado_evento_frac_50"] = round(sum(x <= 0.50 for x in er) / len(er), 4) if er else None
    tb = teste_ajuste(P, B, papel, dfc, capl, acoes)
    log("agregado e testes")

    # marcadores de provento sem brapi: estimativa agregada (estimado) ou sem valor
    cob_ini = {}
    for r in cx:
        cob_ini[r["isin"]] = min(cob_ini.get(r["isin"], "9999"), r["ex"])
    brapi_d = {(r["isin"], r["ex"]) for r in cx}
    lag = int(cstats["lag_mediano_dias"])
    agg_rows = []
    sem_valor = collections.Counter()
    for isin, ms in marc.items():
        for c in ms:
            if (isin, c["data"]) in brapi_d:
                continue
            t = flag_tokens(c["flag"])
            kind = "jcp" if ("J" in t and "D" not in t and "R" not in t) else "div"
            row = {"isin": isin, "ticker": c["ticker"], "kind": kind, "ex": c["data"],
                   "pay": (datetime.date.fromisoformat(c["data"]) + datetime.timedelta(days=lag)).isoformat(),
                   "value": None, "factor": None, "ratio": None, "to_isin": None, "to_ticker": None,
                   "status": "estimado", "c1": 1, "c2": 1, "c3": 1, "c4": 0, "c5": None, "fontes": "cotahist:dismes",
                   "nota": "", "deslocado": 0, "usar": 0, "r_preco": c["r"], "flag": c["flag"], "rate_brapi": None,
                   "adj": None, "label": None, "chave": "cx|dismes|%s|%s" % (isin, c["data"])}
            row["pay_doc"], row["pay_presumido"], row["ex_doc"] = None, row["pay"], c["data"]
            if isin in cob_ini and c["data"] >= cob_ini[isin]:
                row["nota"] = "marcador de provento sem item correspondente na brapi (papel coberto): sem valor"
                sem_valor["orfao_brapi"] += 1
            elif (isin, c["data"]) in hib:
                v, origem, pag_doc, lim = hib[(isin, c["data"])]
                # rc6: pagamento pela data documentada do FRE ou pela data-limite (DFC: último pregão do período);
                # a data antiga (ex + lag) fica como pay_presumido, para a sensibilidade de momento do caixa
                row.update(value=v, usar=1, fontes="cotahist:dismes; agregado:" + origem, pay_doc=pag_doc,
                           ex_doc=c["data"], data_limite=lim, pay_presumido=row["pay"], origem_fre=origem.startswith("fre"),
                           nota="valor por ação estimado: total documentado (%s) / ações em circulação, repartido entre os "
                                "marcadores do período; só contabilidade (uso_sinal=0)" % origem)
                sem_valor["agregado"] += 1
            else:
                row["nota"] = "sem total documentado (DFC/FRE) ou sem ações: sem valor"
                sem_valor["sem_total"] += 1
            agg_rows.append(row)
    conv = build_convert(P, papel)
    dirs = build_direitos(P, papel)
    saida, merger = build_saida(P, papel, emp, outros)
    inkind = build_inkind(P, papel, outros, cx) + build_cisao(P, papel, outros)
    # salto explicado por espécie/incorporação documentada na mesma data: sai o candidato sem documento
    doc_qtd = {(r["isin"], r["ex"]) for r in inkind + merger if r["kind"] in ("inkind", "merger_shares")}
    n0 = len(qtd)
    qtd[:] = [r for r in qtd if not (r["kind"] == "split_unknown" and r["fontes"].startswith("cotahist")
                                     and (r["isin"], r["ex"]) in doc_qtd)]
    qstats["salto_explicado_por_especie_documentada"] += n0 - len(qtd)
    cisao_d = {(r["isin"], r["ex"]) for r in inkind if r["kind"] == "split_unknown"}
    n0 = len(qtd)
    qtd[:] = [r for r in qtd if not (r["kind"] == "split_unknown" and r["fontes"].startswith("cotahist")
                                     and (r["isin"], r["ex"]) in cisao_d)]
    qstats["salto_fundido_com_cisao_brapi"] += n0 - len(qtd)
    log("saida", len(saida))

    eventos = qtd + cx + agg_rows + conv + dirs + merger + inkind
    eventos.sort(key=lambda r: (r["isin"], r["ex"] or "", r["kind"]))
    atribui_ids(eventos)
    # termos documentados por pesquisa (arquivos opcionais; ausentes ou parciais não quebram o build)
    ingest = eventos_docs.aplica(P, papel, eventos, saida, cx, lag, REGISTRO, diag)
    # provento que só não era comprovado por um evento de quantidade sem documento na mesma data, agora resolvido
    ativos_su = {(r["isin"], r["ex"]) for r in eventos if r["kind"] == "split_unknown" and r["usar"]}
    for r in eventos:
        if r["kind"] in ("div", "jcp") and "quantidade não documentado na mesma data" in (r["nota"] or "") \
                and (r["isin"], r["ex"]) not in ativos_su and r["c1"] and r["c2"] and r["c3"] and r["c4"]:
            r["status"] = "comprovado"
            r["nota"] = r["nota"].replace("evento de quantidade não documentado na mesma data",
                                          "evento de quantidade da mesma data resolvido por documento").strip("; ")
    novos = [r for r in eventos if "id" not in r]
    if novos:
        novos.sort(key=lambda r: (r["isin"], r["ex"] or "", r["kind"]))
        atribui_ids(novos)
    # rc6: momento do caixa (data documentada ou data-limite) e trava de plausibilidade dos valores estimados
    eventos_momento.momento_pagamento(P, papel, eventos, dfc, diag)
    eventos_momento.trava_plausibilidade(P, eventos, diag)
    for r in eventos:
        r["cd_cvm"] = papel.get(r["isin"], {}).get("cd_cvm")
        sinal(r)
    cobertura, cobdiag = build_cobertura(P, papel, eventos, cob_ini)
    diag.update(cobdiag)
    for k, v in qstats.items():
        diag["qtd_" + k] = v
    for k, v in cstats.items():
        diag["caixa_" + k] = v
    for k, v in sem_valor.items():
        diag["marcador_" + k] = v
    for k, v in sobra_dfc.items():
        diag["agregado_dfc_" + k] = v
    for k, v in sobra_fre.items():
        diag["agregado_fre_" + k] = v
    em = collections.defaultdict(set)
    for p in papel.values():
        if p["fonte"] == "fca_ticker":
            em[p["emissor"]].add(p["cd_cvm"])
    diag["papel_concordancia_emissor_fca"] = "%d de %d códigos de emissor ligados a uma única empresa" % (
        sum(len(v) == 1 for v in em.values()), len(em))
    for k, v in excl.items():
        diag["papel_excluido_%s_%s" % k] = v
    escreve(papel, eventos, saida, cobertura, val, tb, diag, cob_ini, ingest)
    log("gravado", eventos_base.OUT_DB, "%.0fs" % (time.time() - t0))
    import eventos_sim
    faltas = eventos_sim.confere_saidas(eventos_base.OUT_DB, "2008-01-01", "2026-10-30")
    if faltas:
        raise SystemExit("saídas documentadas fora do delist do simulador: %s" % faltas)
    log("conferência: todas as saídas documentadas em dinheiro chegam ao delist")
    import eventos_relatorio
    eventos_relatorio.relatorio(eventos_base.OUT_DB, eventos_base.OUT_REL)
    log("relatorio", eventos_base.OUT_REL)


def sinal(r):
    """uso_sinal: 1 só para valor por ação documentado (brapi ou documento), disponível para sinal a partir da aprovação
    (brapi `approved`) ou, sem ela, da data-ex. Estimativas agregadas: 0 (totais conhecidos só depois)."""
    r.setdefault("doc_ref", None)
    if r["kind"] in ("div", "jcp") and r["value"] is not None and (
            r["fontes"].startswith("brapi:") or r.get("doc_ref")) and "agregado:" not in r["fontes"]:
        r["uso_sinal"] = 1
        ap = r.get("aprovado")
        r["sinal_disponivel_em"] = ap if ap and ap <= (r["ex"] or ap) else r["ex"]
    else:
        r["uso_sinal"] = 0
        r["sinal_disponivel_em"] = None


def build_cisao(P, papel, outros):
    """brapi 'CIS RED CAP' (cisão com redução de capital): o acionista recebe ações de outra empresa, sem relação nem
    papel documentados. Com queda de preço na data-ex (razão < 0,9), é evento de quantidade não reconciliado."""
    out, vistos = [], set()
    for o in outros:
        if o["label"] != "CIS RED CAP" or not o["isin"] or o["isin"] not in papel or o["date"] < "2008-01-02":
            continue
        ex = P.cal.prox_apos(o["date"])
        c = P.dm_para(o["isin"], ex, 10) if ex else None
        if not c or (o["isin"], c["data"]) in vistos or c["r"] is None or c["r"] >= 0.9:
            continue
        vistos.add((o["isin"], c["data"]))
        out.append({"isin": o["isin"], "ticker": c["ticker"], "kind": "split_unknown", "ex": c["data"], "pay": None,
                    "value": None, "factor": None, "ratio": None, "to_isin": None, "to_ticker": None,
                    "status": "nao_reconciliado", "c1": 1, "c2": int(bool(flag_tokens(c["flag"]))), "c3": 1, "c4": 0,
                    "c5": None, "fontes": "brapi:%s CIS RED CAP; cotahist:dismes" % o["ticker"],
                    "nota": "cisão documentada pela brapi sem papel entregue nem relação; queda de preço %.3f" % c["r"],
                    "deslocado": int(c["data"] != ex), "usar": 1, "r_preco": c["r"], "flag": c["flag"],
                    "rate_brapi": None, "adj": None, "label": "CIS RED CAP",
                    "chave": "cis|%s|%s" % (o["isin"], c["data"])})
    return out


def build_inkind(P, papel, outros, cx):
    """Distribuição em espécie documentada pela brapi (REST CAP ACOES). A brapi não diz qual papel é entregue; o
    único caso (Bradespar, dez/2021) é o exemplo da seção 3.5 (ações VALE3). Relação = fator/100, conferida pelo preço."""
    out = []
    vale = "BRVALEACNOR0"
    vistos = set()
    for o in outros:
        if o["label"] != "REST CAP ACOES" or not o["isin"] or o["isin"] not in papel or (o["isin"], o["date"]) in vistos:
            continue
        vistos.add((o["isin"], o["date"]))
        ex = P.cal.prox_apos(o["date"])
        c = P.dm_para(o["isin"], ex, 10)
        ratio = o["factor"] / 100.0
        pv, _ = P.fech_ate(vale, o["date"], 5)
        chk = None
        if c and pv and c["fech_ant"] and c["abertura"] and not em_janela(ex):
            div = sum(r["value"] for r in cx if r["isin"] == o["isin"] and r["ex"] == c["data"])
            chk = (c["fech_ant"] - c["abertura"] - div) / (ratio * pv)    # salto menos os proventos da mesma data
        ok = chk is not None and abs(chk - 1) <= 0.15
        out.append({"isin": o["isin"], "ticker": P.ticker_em(o["isin"], ex), "kind": "inkind", "ex": c["data"] if c else ex,
                    "pay": None, "value": None, "factor": None, "ratio": ratio, "to_isin": vale,
                    "to_ticker": P.ticker_em(vale, ex),
                    "status": "comprovado" if (ok and c and "C" in flag_tokens(c["flag"])) else "estimado",
                    "c1": 1, "c2": int(bool(c and flag_tokens(c["flag"]))), "c3": int(c is not None), "c4": 1,
                    "c5": int(ok) if chk is not None else None,
                    "fontes": "brapi:%s REST CAP ACOES %g (fator/100); papel entregue pela seção 3.5" % (o["ticker"], o["factor"]),
                    "nota": "(salto na data-ex - proventos da data) / (relação x preço VALE3) = %s" % ("%.3f" % chk if chk else "n/d"),
                    "deslocado": int(bool(c and c["data"] != ex)), "usar": 1, "r_preco": c["r"] if c else None,
                    "flag": c["flag"] if c else None, "rate_brapi": None, "adj": None, "label": "REST CAP ACOES",
                    "chave": "esp|%s|%s" % (o["isin"], o["date"])})
    return out


def fins_de_mes(P):
    out = []
    for a, b in zip(P.cal.days, P.cal.days[1:] + [None]):
        if b is None or a[:7] != b[:7]:
            out.append(a)
    return [d for d in out if "2018-06-01" <= d <= "2026-10-31"]


def build_cobertura(P, papel, eventos, cob_ini):
    """Meses-posição do universo líquido aproximado (sessoes_neg_252 >= 200 e vol_medio_63 >= 2e6) por situação de
    eventos (seção 14.4): afetado se recebeu no mês evento estimado/imputado (inclusive marcador sem valor) ou se teve,
    desde jun/2018, evento de quantidade estimado ou não reconciliado."""
    meses = fins_de_mes(P)
    ms = set(meses)
    liq = collections.defaultdict(list)
    for d, isin, tk, s252, v63 in P.liq:
        if d in ms and isin in papel and (s252 or 0) >= 200 and (v63 or 0) >= 2e6:
            liq[d].append(isin)
    evs = collections.defaultdict(list)
    for r in eventos:
        if r["ex"] and r["isin"] in papel:
            evs[r["isin"]].append(r)
    corte = P.cal.desloc("2026-10-30", -10)
    prev = "2018-05-31"
    rows = []
    diag = {}
    ult = None
    for m in meses:
        cnt = collections.Counter()
        sub = collections.defaultdict(collections.Counter)
        for isin in liq.get(m, []):
            st = "sem_evento"
            no_mes = [r for r in evs[isin] if prev < r["ex"] <= m]
            antes = [r for r in evs[isin] if DESENV[0] <= r["ex"] <= m]
            if any(r["kind"] == "split_unknown" and r["usar"] for r in antes) or \
                    any(r["kind"] == "convert" and r["status"] == "nao_reconciliado" and r["usar"] for r in antes):
                st = "nao_reconciliado_qtd"
            elif any(r["kind"] in ("split", "inkind", "merger_shares", "convert") and r["status"] == "estimado"
                     and r["usar"] for r in antes):
                st = "estimado_qtd"
            elif any(r["status"] == "estimado" and r["kind"] in ("div", "jcp", "rights") and
                     not r.get("substituido") for r in no_mes):
                st = "estimado_caixa"
            elif any(r["kind"] == "div_imputed" for r in no_mes):
                st = "imputado"
            elif any(r["status"] == "comprovado" and r["usar"] for r in no_mes):
                st = "comprovado"
            cnt[st] += 1
            p = papel[isin]
            grp = "deslistado" if p["ultimo"] < corte else ("listado_com_brapi" if isin in cob_ini else "listado_sem_brapi")
            sub[st][grp] += 1
        n = sum(cnt.values())
        for st in STATUS_ORDEM:
            rows.append((m, st, cnt[st], cnt[st] / n if n else None, sub[st]["listado_com_brapi"],
                         sub[st]["listado_sem_brapi"], sub[st]["deslistado"]))
        prev = m
        ult = m
    if ult:
        sem = [papel[i]["ticker_ult"] for i in liq.get(ult, []) if i not in cob_ini]
        diag["liquidos_ultimo_mes"] = len(liq.get(ult, []))
        diag["liquidos_ultimo_mes_sem_brapi"] = len(sem)
    return rows, diag


def escreve(papel, eventos, saida, cobertura, val, tb, diag, cob_ini, ingest):
    out_db = eventos_base.OUT_DB
    tmp = out_db + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    con.execute("INSERT INTO meta VALUES ('gerado_em', ?)", (time.strftime("%Y-%m-%dT%H:%M:%S"),))
    con.execute("INSERT INTO meta VALUES ('janela_reservada', '2012-07-01..2018-05-31: razao_preco gravada NULL')")
    for p in papel.values():
        con.execute("INSERT INTO papel VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            p["isin"], p["cd_cvm"], p["classe"], p["tipo"], p["emissor"], p["tickers"], p["ticker_ult"], p["primeiro"],
            p["ultimo"], p["ultimo_c02"], p["sessoes"], p["volume"], p["volume_desenv"], p["nomres"], p["fonte"],
            p["confianca"], p["score_nome"], p["unit_on"], p["unit_pn"], int(p["isin"] in cob_ini), p["nota"]))
    con.execute("CREATE TABLE id_registro (chave TEXT PRIMARY KEY, id INTEGER UNIQUE, isin TEXT, ex TEXT, kind TEXT, "
                "presente INTEGER)")
    pres = {r["chave"] for r in eventos}
    for ch, (i, isin, ex, kind) in sorted(REGISTRO.items(), key=lambda x: x[1][0]):
        con.execute("INSERT INTO id_registro VALUES (?,?,?,?,?,?)", (ch, i, isin, ex, kind, int(ch in pres)))
    for r in eventos:
        jan = int(em_janela(r["ex"]))
        con.execute("INSERT INTO evento VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            r["id"], r["isin"], r["ticker"], r["cd_cvm"], r["kind"], r["ex"], r["pay"], r["value"], r["factor"],
            r["ratio"], r["to_isin"], r["to_ticker"], r["status"], r["c1"], r["c2"], r["c3"], r["c4"], r["c5"],
            r["deslocado"], r["usar"], r["uso_sinal"], r["sinal_disponivel_em"], r["flag"],
            None if jan else r["r_preco"], r["rate_brapi"], r["adj"], r["label"], jan, r["fontes"], r.get("doc_ref"),
            r["nota"], r["chave"], r.get("pay_presumido"), r.get("pagamento"), int(bool(r.get("credito_bloqueado")))))
    for s in saida:
        con.execute("INSERT INTO saida VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            s["chave"], s["cd_cvm"], s["nome"], s["isins"], s["tickers"], s["isin_principal"], s["ticker_principal"],
            s["ultimo_negocio"], s["ultimo_negocio_c02"], s["ultimo_fech"], s["dt_cancel"], s["sessao_cancel"],
            s["motivo_cancel"], s["motivo_grupo"], s["categoria"], s["sit_emissor"], s["valor_documentado"], s["status"],
            s.get("status_doc"), s["adquirente_cd"], s["adquirente_isin"], s["adquirente_fonte"], s["relacao"],
            s.get("doc_ref"), s["nota"]))
    for isin, segs in eventos_docs.SEGMENTOS.items():
        for seg in segs:
            con.execute("INSERT INTO papel_segmento VALUES (?,?,?,?,?,?,?,?)", (isin,) + tuple(seg))
            if isin in papel:
                con.execute("UPDATE papel SET nota = trim(coalesce(nota,'') || '; ISIN com dois emissores: ver papel_segmento', '; ') "
                            "WHERE isin=?", (isin,))
    vistos = set()
    for s in saida:
        for e in s.get("papeis", []):
            if e["isin"] in vistos:
                continue
            vistos.add(e["isin"])
            con.execute("INSERT INTO saida_papel VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                e["isin"], e["cd_cvm"], e["ticker"], e["classe"], e["ultimo_negocio"], e["ultimo_fech"],
                e["sessao_saida"], e["categoria"], e["tratamento"], e["valor_documentado"], e["relacao"], e["to_isin"],
                e["dinheiro"], e["razao_gate"], e["status"], e["doc_ref"], e["nota"]))
    con.executemany("INSERT INTO cobertura VALUES (?,?,?,?,?,?,?)", cobertura)
    for metodo, (linhas, tot) in val.items():
        for l in linhas + [tot]:
            con.execute("INSERT INTO validacao_agregado VALUES (?,?,?,?,?,?,?)", (metodo,) + tuple(l))
    con.executemany("INSERT INTO teste_brapi VALUES (?,?,?,?,?,?,?,?)", tb)
    con.executemany("INSERT INTO documento_ingestao VALUES (?,?,?,?,?,?)", ingest)
    for k, v in diag.items():
        con.execute("INSERT INTO diagnostico VALUES (?,?)", (k, str(v)))
    con.commit()
    con.close()
    os.replace(tmp, out_db)


if __name__ == "__main__":
    main()
