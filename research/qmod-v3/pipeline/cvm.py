"""Base point-in-time de demonstrações da CVM (DFP anual, ITR trimestral), 2010-2026.

Uso (um comando reconstrói tudo, de forma idempotente):

    python3 -I /home/claude/v3/pipeline/cvm.py            # base + relatório
    python3 -I /home/claude/v3/pipeline/cvm.py --relatorio # só refaz o relatório a partir da base

Regra de disponibilidade: um número só existe para o modelo a partir do DT_RECEB da versão cujos números
estão guardados. Os arquivos anuais da CVM trazem no índice todas as versões de cada documento, mas nos
arquivos de demonstrações só a última versão; portanto guardamos os números da última versão com o DT_RECEB
dessa versão (nunca o da primeira). As versões anteriores ficam listadas em `documento_versao`, sem números.

Entradas (somente leitura, não confiáveis): zips de CSV latin-1 com ';'. São lidos em streaming com
zipfile, nunca extraídos e nunca executados. Só biblioteca padrão; compatível com Python 3.10.
"""
import csv
import datetime as dt
import io
import json
import multiprocessing as mp
import os
import re
import sqlite3
import sys
import time
import unicodedata
import zipfile

# ----------------------------------------------------------------------------------------------------------
# Caminhos
# ----------------------------------------------------------------------------------------------------------
DIR_A = "/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm"
DIR_B = "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"
CAD = os.path.join(DIR_B, "cad_cia_aberta.csv")
BASE_DIR = "/home/claude/v3/base"
DB = os.path.join(BASE_DIR, "fundamentos.sqlite")
REL = os.path.join(BASE_DIR, "relatorio_fundamentos.md")
TERMINAL = "/home/claude/bt/data/personalbb.sqlite"

ANOS_DFP = list(range(2010, 2027))
ANOS_ITR = list(range(2011, 2027))

csv.field_size_limit(1 << 30)


def zip_path(kind, ano):
    d = DIR_A if ano <= 2012 else DIR_B
    return os.path.join(d, "%s_cia_aberta_%d.zip" % (kind, ano))


# ----------------------------------------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------------------------------------
_norm_cache = {}


def norm(s):
    """minúsculas, sem acento, espaços colapsados."""
    r = _norm_cache.get(s)
    if r is None:
        t = unicodedata.normalize("NFKD", s)
        t = "".join(ch for ch in t if not unicodedata.combining(ch))
        t = re.sub(r"[()\[\]]", "", t.lower())
        r = re.sub(r"\s+", " ", t).strip()
        if len(_norm_cache) < 400000:
            _norm_cache[s] = r
    return r


def d2(s):
    return dt.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))


def menos_um_ano(d):
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29/02
        return d.replace(year=d.year - 1, day=28)


def mais_um_ano(d):
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, day=28)


def csv_rows(z, name):
    """Gera (header_index, row) lendo o membro do zip em streaming."""
    with z.open(name) as f:
        t = io.TextIOWrapper(f, encoding="latin-1", newline="")
        r = csv.reader(t, delimiter=";")
        h = next(r)
        yield {c: i for i, c in enumerate(h)}
        for row in r:
            yield row


def level(code):
    return code.count(".") + 1


# ----------------------------------------------------------------------------------------------------------
# Padrões de descrição (sem acento, minúsculas)
# ----------------------------------------------------------------------------------------------------------
P_BANCO_301 = re.compile(r"intermedia")
P_SEGUR_301 = re.compile(r"segur|resseg|previd|capitaliza|premio|receitas das operacoes")
P_EBIT = re.compile(r"^resultado antes do resultado financeiro e dos tributos")
P_RESFIN = re.compile(r"^resultado financeiro")
P_DESPFIN = re.compile(r"despesas? financeira")
P_LUCRO = re.compile(r"^(lucro|prejuizo|resultado)\b.*\bd[oe] (periodo|exercicio)")
P_LUCRO_EXC = re.compile(r"antes|continuad|participac|por acao")
P_CONTROLADORA = re.compile(r"controladora|controlador\b|controladores")
P_NAO_CONTR = re.compile(r"nao[ -]controlador|minoritar|nao controladora")
P_PL = re.compile(r"^patrimonio liquido")
P_INTANG = re.compile(r"^intangive")
P_CAIXA = re.compile(r"caixa|disponib|bancos")
P_APLIC = re.compile(r"aplica|titulos e valores|investimentos? (de curto prazo|financeir)")
P_RESTRITO = re.compile(r"restrit|vinculad")
P_DIVIDA = re.compile(r"emprest|financiament|debent")
P_AC = re.compile(r"^ativo circulante")
P_PC = re.compile(r"^passivo circulante")
P_PNC = re.compile(r"^passivo nao circulante")
P_DA = re.compile(r"deprecia|amortiza|exaust")
# Exclusões da D&A: custos financeiros (captação, empréstimos, debêntures, juros, AVP, variação monetária, custos de
# transação), despesa(s) antecipada(s), deságio (inclusive linhas "ágio e deságio") e prêmio. Linha só de "amortização
# de ágio" (sem deságio) continua na D&A.
P_DA_EXC = re.compile(r"capta|emprest|financiam|debent|juros|valor presente|\bavp\b|despesas? antecipadas?|"
                      r"custos? d[aeo]s? transac|desagio|premio|variac(ao|oes) monetaria|arrendamento mercantil a pagar")
P_CAPEX = re.compile(r"imobiliz|intangiv|ativo fixo|bens do ativo|bens de uso|\bcapex\b|imobilizac|ativo permanente|"
                     r"ativos? tangive")
P_CAPEX_EXC = re.compile(r"venda|vendid|aliena|baixa|recebi|resgat|ganho|reembols|indeniza|sinistro|subvenc|"
                         r"dividend|juros capitaliz|transferencia|reclassifica")
P_CONTRATO = re.compile(r"ativos? (de|do) contrato|ativo financeiro (da|de|do) concess|infraestrutura (da|de) concess|"
                        r"ativos? da concess|"
                        r"concessao.*infraestrutura")
# Ativo (financeiro) indenizável da concessão (ICPC 01): vai para capex_contrato, mesmo quando a linha também cita
# imobilizado/intangível (anotado em `documento.obs`). A exclusão por "indeniza" não se aplica a esse termo.
P_INDENIZAVEL = re.compile(r"ativos? (financeiros? )?indenizave")
# Linha de capex que também cita ativo de contrato / ativo financeiro / infraestrutura em construção: fica no capex
# (contém imobilizado/intangível; mais capex é a escolha conservadora) e é anotada em `documento.obs`.
P_CAPEX_MISTO = re.compile(r"ativos? (de|do|dos) contratos?(?! de concess)|contratua|financeir|infraestrutura|"
                           r"ativos? da concess")
P_DIV = re.compile(r"dividend|juros sobre (o )?capital|juros s/ ?(o )?capital|\bjcp\b|juro sobre capital")
P_DIV_EXC = re.compile(r"recebid|a receber|recebiment")
P_PDD = re.compile(r"liquidacao duvidosa|\bpdd\b|\bpecld\b|\bpcld\b|perdas? (esperadas?|estimadas?|associadas?|"
                   r"com|por|de|em|para) .*credit|perdas? esperadas?|provis\w* (para|de|com) (perdas?|creditos?) .*credit|"
                   r"provis\w* para (operacoes de )?credito|risco de credito|perdas? (no|ao|do) valor recuperavel de "
                   r"(emprestimos|ativos financeiros|operacoes de credito)|impairment de (emprestimos|credito|ativos financeiros)|"
                   # termo de perda/provisão seguido de objeto de crédito, com abreviações ("prov.", "p/", "cred.",
                   # "liq. duvidosa"), "empréstimos", "redução ao valor recuperável de ativos financeiros", "impairment"
                   r"\b(provis\w*|prov|povisao|perdas?|impairment|inadimplencia|reducao)\b.*(credit|\bcreds?\b|emprest|duvid|"
                   r"devedor|arrendamento mercantil|ativos financeiros)")
# Fora do PDD: recuperação de créditos baixados, tributos, juros, ganhos/perdas de mercado, perdas de demais/outros
# ativos ou instrumentos (não crédito), sinistros, subtotais, créditos vinculados (FCVS) e linhas só de reversão ou
# recuperação (começam por "reversão"/"rev."/"recuperação" sem "/": "reversão/provisão" é linha líquida e fica).
P_PDD_EXC = re.compile(r"recupera\w* de creditos baixados|tributos diferidos|imposto|tribut|fiscal|ganh|\bjuros\b|"
                       r"demais ativos|demasis ativos|outros ativos|outros instrumentos|sinistro|produto bancario|"
                       r"vinculad|fcvs|^(revers\w*|rev|recupera\w*)\b(?! ?/)")
# Detector largo, só para diagnosticar o PDD ausente (documento.obs): existe no arquivo alguma linha de perda/provisão
# com objeto de crédito, mesmo fora da regra?
P_PDD_LARGO = re.compile(r"(provis|\bprov\b|perda|impair|inadimpl|recuperav|reducao).*(credit|\bcred|emprest|duvid|devedor|"
                         r"financeir|arrendamento)|duvidos|\bpdd\b|\bpcld\b")
P_DVA_DA = re.compile(r"deprecia|amortiza|exaust")

ITENS_FLUXO = ["receita", "lucro_bruto", "ebit", "desp_fin", "lucro_liq", "lucro_contr", "da", "fco", "capex",
               "capex_contrato", "dividendos_pagos", "dividendos_pagos_nc", "pdd"]
ITENS_SALDO = ["ativo_total", "caixa", "aplic_fin", "caixa_restrito", "divida_cp", "divida_lp", "pl_total", "pl_nc",
               "pl_contr", "intangivel"]


# ----------------------------------------------------------------------------------------------------------
# Mapeamento de contas -> itens padronizados
# Cada mapeador recebe acc: {cd_conta: (ds_norm, ds_original, valor_brl)} de UM período/ordem.
# Devolve {item: (valor, cd_conta, ds_conta)}.
# ----------------------------------------------------------------------------------------------------------
def _sorted_codes(acc):
    return sorted(acc, key=lambda c: [int(x) if x.isdigit() else 0 for x in c.split(".")])


def _children(acc, code, codes=None):
    n = level(code) + 1
    p = code + "."
    return [c for c in (codes or _sorted_codes(acc)) if c.startswith(p) and level(c) == n]


def _topmost(acc, roots, pred, codes):
    """Contas (dentro das raízes, incluindo as próprias raízes) que satisfazem pred e não têm ancestral escolhido."""
    sel = []
    for c in codes:
        if not any(c == r or c.startswith(r + ".") for r in roots):
            continue
        if any(c.startswith(s + ".") for s in sel):
            continue
        dsn, ds, v = acc[c]
        if pred(c, dsn, v):
            sel.append(c)
    return sel


def _soma(acc, sel, sinal=1.0):
    if not sel:
        return None
    v = sum(acc[c][2] for c in sel) * sinal
    return (v, "+".join(sel)[:200], " | ".join(acc[c][1].strip() for c in sel)[:300])


def tipo_plano(dre_ds301, bpp_ds201):
    if dre_ds301 is not None:
        if P_BANCO_301.search(dre_ds301):
            return "banco"
        if P_SEGUR_301.search(dre_ds301) and "venda de bens" not in dre_ds301:
            return "seguradora"
        return "comercial"
    if bpp_ds201 is not None:
        return "banco" if "passivos financeiros" in bpp_ds201 else "comercial"
    return None


def map_balanco(acc, tipo, basis):
    out = {}
    if not acc:
        return out
    codes = _sorted_codes(acc)
    if "1" in acc:
        out["ativo_total"] = (acc["1"][2], "1", acc["1"][1])
    # caixa e aplicações (não financeiras e seguradoras: 1.01 = ativo circulante)
    if tipo != "banco" and "1.01" in acc and P_AC.search(acc["1.01"][0]):
        roots = []
        if "1.01.01" in acc and P_CAIXA.search(acc["1.01.01"][0]):
            out["caixa"] = (acc["1.01.01"][2], "1.01.01", acc["1.01.01"][1])
            roots.append("1.01.01")
        if "1.01.02" in acc and P_APLIC.search(acc["1.01.02"][0]):
            out["aplic_fin"] = (acc["1.01.02"][2], "1.01.02", acc["1.01.02"][1])
            roots.append("1.01.02")
        if roots:
            sel = _topmost(acc, roots, lambda c, d, v: bool(P_RESTRITO.search(d)), codes)
            r = _soma(acc, sel)
            out["caixa_restrito"] = r if r else (0.0, "", "nenhuma linha restrita/vinculada em 1.01.01/1.01.02")
    # dívida
    if tipo != "banco":
        if "2.01" in acc and P_PC.search(acc["2.01"][0]):
            if "2.01.04" in acc and P_DIVIDA.search(acc["2.01.04"][0]):
                out["divida_cp"] = (acc["2.01.04"][2], "2.01.04", acc["2.01.04"][1])
        if "2.02" in acc and P_PNC.search(acc["2.02"][0]):
            if "2.02.01" in acc and P_DIVIDA.search(acc["2.02.01"][0]):
                out["divida_lp"] = (acc["2.02.01"][2], "2.02.01", acc["2.02.01"][1])
    # patrimônio líquido
    pl = [c for c in codes if level(c) == 2 and c.startswith("2.") and P_PL.search(acc[c][0])]
    if pl:
        c = pl[-1]
        out["pl_total"] = (acc[c][2], c, acc[c][1])
        kids = [k for k in codes if k.startswith(c + ".") and level(k) <= level(c) + 1]
        nc = [k for k in kids if P_NAO_CONTR.search(acc[k][0])]
        ctr = [k for k in kids if P_CONTROLADORA.search(acc[k][0]) and not P_NAO_CONTR.search(acc[k][0])]
        if nc:
            out["pl_nc"] = (acc[nc[0]][2], nc[0], acc[nc[0]][1])
        else:
            out["pl_nc"] = (0.0, "", "sem linha de não controladores" + (" (individual)" if basis == "ind" else ""))
        if ctr:
            out["pl_contr"] = (acc[ctr[0]][2], ctr[0], acc[ctr[0]][1])
        else:
            out["pl_contr"] = (out["pl_total"][0] - out["pl_nc"][0], "%s-%s" % (c, out["pl_nc"][1] or "0"),
                               "PL total menos não controladores")
    # intangível (raso primeiro: 1.07/1.08 nos bancos, 1.02.04 nas comerciais)
    it = [c for c in codes if c.startswith("1.") and level(c) in (2, 3) and P_INTANG.search(acc[c][0])]
    if it:
        it.sort(key=lambda c: (level(c), c))
        c = it[0]
        out["intangivel"] = (acc[c][2], c, acc[c][1])
    return out


def map_dre(acc, tipo, basis):
    out = {}
    if not acc:
        return out
    codes = _sorted_codes(acc)
    top = [c for c in codes if level(c) == 2 and c.startswith("3.") and c != "3.99"]
    if tipo != "banco":
        if "3.01" in acc:
            out["receita"] = (acc["3.01"][2], "3.01", acc["3.01"][1])
        if "3.03" in acc and "resultado bruto" in acc["3.03"][0]:
            out["lucro_bruto"] = (acc["3.03"][2], "3.03", acc["3.03"][1])
        e = [c for c in top if P_EBIT.search(acc[c][0])]
        if e:
            out["ebit"] = (acc[e[0]][2], e[0], acc[e[0]][1])
        rf = [c for c in top if P_RESFIN.search(acc[c][0])]
        if rf:
            k = [c for c in _children(acc, rf[0], codes) if P_DESPFIN.search(acc[c][0])]
            if k:
                out["desp_fin"] = (acc[k[0]][2], k[0], acc[k[0]][1])
    lu = [c for c in top if P_LUCRO.search(acc[c][0]) and not P_LUCRO_EXC.search(acc[c][0])]
    if lu:
        c = lu[-1]
        out["lucro_liq"] = (acc[c][2], c, acc[c][1])
        kids = _children(acc, c, codes)
        ctr = [k for k in kids if P_CONTROLADORA.search(acc[k][0]) and not P_NAO_CONTR.search(acc[k][0])]
        if ctr:
            out["lucro_contr"] = (acc[ctr[0]][2], ctr[0], acc[ctr[0]][1])
        else:
            nota = "individual: igual ao lucro do período" if basis == "ind" else "sem divisão: igual ao lucro do período"
            out["lucro_contr"] = (acc[c][2], c, nota)
    if tipo == "banco":
        sel = _topmost(acc, ["3"] + top, lambda c, d, v: c != "3" and level(c) >= 3 and bool(P_PDD.search(d))
                       and not P_PDD_EXC.search(d), codes)
        if not sel:
            # sem linha só de crédito: aceita a linha que junta perdas de crédito e sinistros (Itaú, 3T19), inteira
            sel = _topmost(acc, ["3"] + top, lambda c, d, v: c != "3" and level(c) >= 3 and "sinistro" in d
                           and bool(P_PDD.search(d)) and not P_PDD_EXC.search(d.replace("sinistro", "")), codes)
        r = _soma(acc, sel)
        if r:
            out["pdd"] = r
    return out


def map_dfc(acc, tipo, basis, metodo):
    out = {}
    if not acc:
        return out
    codes = _sorted_codes(acc)
    if "6.01" in acc:
        out["fco"] = (acc["6.01"][2], "6.01", acc["6.01"][1])
    if metodo == "MI":
        sel = _topmost(acc, ["6.01.01"], lambda c, d, v: c != "6.01.01" and bool(P_DA.search(d))
                       and not P_DA_EXC.search(d), codes)
        r = _soma(acc, sel)
        if r:
            out["da"] = r
        if tipo == "banco":
            sel = _topmost(acc, ["6.01.01"], lambda c, d, v: c != "6.01.01" and bool(P_PDD.search(d))
                           and not P_PDD_EXC.search(d), codes)
            r = _soma(acc, sel, -1.0)  # ajuste positivo no FCO = despesa
            if r:
                out["pdd_dfc"] = (r[0], r[1], "DFC (sinal invertido): " + r[2])
    notas = []  # anotações para documento.obs (chave "_notas", retirada antes de gravar os itens)
    if "6.02" in acc:
        sel = _topmost(acc, ["6.02"], lambda c, d, v: c != "6.02" and v <= 0 and bool(P_CAPEX.search(d))
                       and not P_CAPEX_EXC.search(d) and not P_INDENIZAVEL.search(d), codes)
        r = _soma(acc, sel)
        if r:
            out["capex"] = r
            mistos = [c for c in sel if P_CAPEX_MISTO.search(acc[c][0])]
            if mistos:
                notas.append("capex inclui linha mista imobilizado/intangível + ativo de contrato/financeiro: " + "+".join(mistos))
        sel2 = _topmost(acc, ["6.02"], lambda c, d, v: c != "6.02" and v < 0
                        and ((bool(P_CONTRATO.search(d)) and not P_CAPEX.search(d)) or bool(P_INDENIZAVEL.search(d)))
                        and not P_CAPEX_EXC.search(P_INDENIZAVEL.sub(" ", d)), codes)
        r = _soma(acc, sel2)
        out["capex_contrato"] = r if r else (0.0, "", "nenhuma linha de ativo de contrato/concessão")
        ind_mistos = [c for c in sel2 if P_INDENIZAVEL.search(acc[c][0]) and P_CAPEX.search(acc[c][0])]
        if ind_mistos:
            notas.append("capex_contrato inclui linha de ativo indenizável que também cita imobilizado/intangível: "
                         + "+".join(ind_mistos))
    elif any(c.startswith("6.02.") for c in codes):
        notas.append("DFC sem a linha-subtotal 6.02 no arquivo: capex e capex_contrato ausentes")
    if "6.03" not in acc and any(c.startswith("6.03.") for c in codes):
        notas.append("DFC sem a linha-subtotal 6.03 no arquivo: dividendos_pagos ausente")
    if notas:
        out["_notas"] = notas
    if "6.03" in acc:
        pd = lambda c, d, v: c != "6.03" and v < 0 and bool(P_DIV.search(d)) and not P_DIV_EXC.search(d)
        sel = _topmost(acc, ["6.03"], lambda c, d, v: pd(c, d, v) and not P_NAO_CONTR.search(d), codes)
        r = _soma(acc, sel)
        out["dividendos_pagos"] = r if r else (0.0, "", "nenhuma linha de dividendos/JCP pagos")
        sel = _topmost(acc, ["6.03"], lambda c, d, v: pd(c, d, v) and bool(P_NAO_CONTR.search(d)), codes)
        r = _soma(acc, sel)
        out["dividendos_pagos_nc"] = r if r else (0.0, "", "nenhuma linha de dividendos a não controladores")
    return out


def map_dva(acc):
    for c in _sorted_codes(acc):
        if c.startswith("7.") and level(c) == 3 and P_DVA_DA.search(acc[c][0]):
            v = acc[c][2]
            return {"da_dva": (abs(v), c, "DVA (valor absoluto): " + acc[c][1])}
    return {}


# ----------------------------------------------------------------------------------------------------------
# Parecer do auditor
# ----------------------------------------------------------------------------------------------------------
PAD_SPEC = [  # (classe, padrão) exatamente como na especificação
    ("adversa", re.compile(r"opiniao adversa")),
    ("abstencao", re.compile(r"abstencao de opiniao|nao expressamos opiniao")),
    ("ressalva", re.compile(r"com ressalva")),
]
PAD_CONT = (re.compile(r"incerteza relevante"), re.compile(r"continuidade operacional"))
# variantes que NÃO entram na classificação pré-registrada (só em classe_ampliada)
PAD_VAR = [
    ("adversa", re.compile(r"conclusao adversa")),
    ("abstencao", re.compile(r"abstencao de conclusao|nao expressamos (uma )?conclusao")),
]
PAD_CONT_VAR = re.compile(r"incerteza significativa")
# Ordem pelo efeito na especificação (seção 4): adversa, abstenção e continuidade são J2a (eliminatórios); ressalva é
# J2b (trava). Um relatório com ressalva e incerteza relevante sobre continuidade é J2a.
ORDEM_CLASSE = ["adversa", "abstencao", "continuidade", "continuidade_ambigua", "ressalva", "continuidade_terceiro"]
# Efeito: J2a (eliminatório) = adversa, abstencao, continuidade; trava de compras = continuidade_ambigua (alcance
# ambíguo, até revisão) e ressalva (J2b); só alerta na ficha = continuidade_terceiro (controlada, investida, coligada).
EFEITO_CLASSE = {"adversa": "J2a", "abstencao": "J2a", "continuidade": "J2a", "continuidade_ambigua": "trava",
                 "ressalva": "J2b", "continuidade_terceiro": "alerta"}
# Negação imediatamente antes de "incerteza relevante/significativa" ("concluímos que não existe incerteza relevante",
# "a inexistência de incerteza significativa"): a ocorrência não indica incerteza e é ignorada.
NEG_CONT = re.compile(
    r"(inexistencia d[ae]|ausencia d[ae]|nao (existe|existem|existia|ha|havia|identificamos|identificou|identificaram|"
    r"foram identificadas|foi identificada|constatamos)( a existencia d[ae])?( qualquer| nenhuma| alguma)?|nenhuma|"
    r"(deixando|deixou|deixa|deixam|deixaram) de existir a) "
    r"(uma )?$")
# Frases-padrão que contêm os padrões sem indicar modificação (removidas antes da busca em `classe`):
B_FRASE = re.compile(
    # NBC TA 570/700: responsabilidade do auditor (com as variantes "incerteza significativa" e palavras partidas
    # pela extração do texto, como "ex iste")
    r"se (ex ?iste|ex ?istir|ha|houver) (uma )?incerteza (relevante|significativa)|"
    r"se concluirmos (que existe|pela existencia de) (uma )?incerteza (relevante|significativa)|"
    r"concluimos sobre a adequacao do uso|devemos chamar atencao em nosso relatorio|"
    # outras informações, valores comparativos não auditados, revisão de ITR, principais assuntos de auditoria
    r"(qualquer|nenhuma)( outra)? forma de assegur ?acao|forma de conclusao|eficacia dos controles internos|opiniao de auditoria|"
    # título de seção de continuidade sem texto, seguido direto dos principais assuntos de auditoria (modelo vazio)
    r"continuidade operacional ?principais assuntos de auditoria|"
    r"opiniao separada|conclusao separada|nao fomos contratados|fomos contratados somente|"
    # relatórios anteriores ou de outros auditores
    r"emitiram|emitimos|outros auditores|auditores anteriores|auditor antecessor|foram auditad|foram revisad|foram examinad|"
    r"(anteriormente|originalmente) emitid|emitid[oa]s? anteriormente|substitui o (relatorio|anteriormente|originalmente)|"
    r"(relatorio|parecer)( de auditoria)? (foi|foram) emitid|foram por nos (auditad|revisad|examinad)|"
    r"alteramos (este|esse) assunto de incerteza")
JANELA_CONT = 400
# Continuidade de outra entidade (controlada, investida, coligada) não é a da companhia: não conta para o J2a.
ENT_PROPRIA = re.compile(r"\s*(da|de|do)\s+(propria\s+)?(companhia|entidade|empresa|sociedade|instituicao|cooperativa|"
                         r"cia\b|grupo|banco|controladora|organizacao)")
ENT_TERCEIRO = re.compile(r"\s*(da|de|do|das|dos)\s+(sua\s+|suas\s+|seu\s+|seus\s+)?(controlad|investid|coligad|subsidiari|"
                          r"empreendimento controlado|joint venture)")
TERCEIRO_JAN = re.compile(r"\b(da|na|pela|a) investida\b|participacao nao controladora|\b(da|na) coligada\b")
# Quando "continuidade operacional" vem seguida de um nome ("da Renova") ou de pronome ("sua capacidade"), decide o
# último sujeito citado antes da ocorrência: a companhia (própria) ou uma controlada/investida/coligada (terceiro).
SUJ_PROPRIO = re.compile(r"\b(a|da|pela|na) (companhia|entidade|sociedade|controladora)\b|\b(o|do) grupo\b")
SUJ_TERCEIRO = re.compile(r"\b(a|da|pela|na) (controlada|investida|coligada)( em conjunto)?( (direta|indireta))?\b|"
                          r"participacao nao controladora|\bcontrolada em conjunto\b")
RECUO_SUJEITO = 700
_split = re.compile(r"\.(?!\d)")
# Nome de outra entidade depois de "continuidade operacional d[ao]": decide pelo nome. É terceiro se o texto o
# apresentou, nos 2.000 caracteres anteriores, como controlada, investida ou coligada; senão, alcance ambíguo.
ALIAS1 = re.compile(r"\b(controlada|investida|coligada)( em conjunto)?( (direta|indireta))?( nao controlada)?"
                    r"\s+([a-z0-9&\-]+)")
ALIAS2 = re.compile(r"\b(controlada|investida|coligada)[^\"()]{0,80}\(?\s*\"([a-z0-9&\-]+)\"")
RECUO_ALIAS = 2000
PRONOMES = {"sua", "seu", "suas", "seus", "nossa", "nosso"}
# Redação antiga de continuidade, sem "continuidade operacional" (só na leitura ampliada)
CONT_ANTIGA = re.compile(r"capacidade de realizacao (de seus|dos) ativos|continuidade normal d[ao]s (operacoes|negocios)")


# Palavras genéricas que não identificam a companhia quando aparecem depois de "continuidade operacional d[ao]".
NOME_GENERICO = set("""cia companhia sa s/a ltda de do da dos das e em para participacoes participacao holding holdings
    brasil brasileira brasileiro grupo recuperacao judicial extrajudicial industria industrias comercio servicos energia
    energetica eletrica eletricas investimentos empreendimentos imobiliarios imobiliaria incorporacoes incorporadora
    banco bco financeira seguros seguradora sociedade nacional geral gerais minas sao paulo rio janeiro sul norte
    nordeste centro oeste distribuicao transmissao geracao saneamento logistica tecnologia alimentos telecomunicacoes
    construcoes construtora engenharia mineracao siderurgica metalurgica textil agricola agro comercial""".split())


def tokens_nome(denom):
    """Palavras que identificam a companhia no texto do auditor: as não genéricas com 3+ letras e a primeira palavra
    do nome (para nomes curtos, como "Oi")."""
    ws = [w for w in re.split(r"[^a-z0-9]+", norm(denom or "")) if w]
    tk = {w for w in ws if len(w) >= 3 and w not in NOME_GENERICO}
    if ws and ws[0] not in NOME_GENERICO and len(ws[0]) >= 2:
        tk.add(ws[0])
    return tk


NOMEADO = re.compile(r"\s*(da|de|do|das|dos)\s+([a-z0-9][a-z0-9&\-]*)(\s+[a-z0-9][a-z0-9&\-]*)?")


def escopo_continuidade(jan, antes="", nomes=frozenset()):
    """A quem se refere a incerteza sobre continuidade: 'propria' (a companhia ou o grupo), 'terceiro' (controlada,
    investida ou coligada, explicitamente ou pelo sujeito da passagem) ou 'ambiguo' (não dá para dizer).
    `antes` é o texto que precede a ocorrência (até RECUO_SUJEITO caracteres); `nomes`, as palavras do nome da
    companhia (tokens_nome)."""
    fins = [m.end() for m in PAD_CONT[1].finditer(jan)]
    if not fins:
        return None
    nomeados = []
    for e in fins:
        if ENT_PROPRIA.match(jan, e):
            return "propria"
        m = NOMEADO.match(jan, e)
        if m:
            ws = {m.group(2)} | ({m.group(3).strip()} if m.group(3) else set())
            if ws & set(nomes):
                return "propria"
            nomeados.append(m.group(2))
    if any(ENT_TERCEIRO.match(jan, e) for e in fins):
        return "terceiro"
    ult_p = max((m.end() for m in SUJ_PROPRIO.finditer(antes)), default=-1)
    ult_t = max((m.end() for m in SUJ_TERCEIRO.finditer(antes)), default=-1)
    if ult_t > ult_p or (ult_p < 0 and TERCEIRO_JAN.search(jan)):
        return "terceiro"
    if ult_p > ult_t:
        return "propria"
    # sem sujeito identificado: um nome que não é o da companhia deixa o alcance ambíguo; sem nome, é a própria
    return "ambiguo" if [w for w in nomeados if w not in ("sua", "seu", "suas", "seus")] else "propria"


def _busca(t, spec_only, nomes=frozenset()):
    achados = []  # (classe, padrao, pos, spec?)
    pads = PAD_SPEC if spec_only else PAD_SPEC + PAD_VAR
    for cl, p in pads:
        m = p.search(t)
        if m:
            achados.append((cl, m.group(0), m.start(), (cl, p) in PAD_SPEC))
    conts = [PAD_CONT[0]] if spec_only else [PAD_CONT[0], PAD_CONT_VAR]
    por_escopo = {}
    for pc in conts:
        for m in pc.finditer(t):
            if NEG_CONT.search(t[max(0, m.start() - 70):m.start()]):
                continue
            jan = t[max(0, m.start() - JANELA_CONT):m.end() + JANELA_CONT]
            antes = t[max(0, m.start() - RECUO_SUJEITO):m.start()]
            esc = escopo_continuidade(jan, antes, nomes)
            if esc is None and not spec_only and CONT_ANTIGA.search(jan):
                esc = "propria"
            fins = [y.end() for y in PAD_CONT[1].finditer(jan)]
            if esc in ("propria", "ambiguo") and not any(ENT_PROPRIA.match(jan, e) for e in fins):
                noms = [x.group(2) for e in fins if not ENT_TERCEIRO.match(jan, e)
                        for x in [NOMEADO.match(jan, e)] if x and x.group(2) not in PRONOMES]
                if noms and not set(noms) & set(nomes):
                    longo = t[max(0, m.start() - RECUO_ALIAS):m.end() + JANELA_CONT]
                    alias = {x.group(6) for x in ALIAS1.finditer(longo)} | {x.group(2) for x in ALIAS2.finditer(longo)}
                    esc = "terceiro" if all(w in alias for w in noms) else "ambiguo"
            if esc and esc not in por_escopo:
                por_escopo[esc] = (m.group(0) + "+continuidade operacional", m.start(), pc is PAD_CONT[0])
    for esc, cl in (("propria", "continuidade"), ("ambiguo", "continuidade_ambigua"), ("terceiro", "continuidade_terceiro")):
        if esc in por_escopo:
            pad, pos, spec = por_escopo[esc]
            achados.append((cl, pad, pos, spec))
    return achados


def _pick(achados):
    for cl in ORDEM_CLASSE:
        for a in achados:
            if a[0] == cl:
                return a
    return None


def classifica_parecer(txt, denom=None):
    """Três leituras: `literal` (padrões em qualquer ponto do texto e 'incerteza relevante' + 'continuidade
    operacional' em qualquer ponto), `classe` (os mesmos padrões no texto sem as frases-padrão e sem referências a
    relatórios anteriores; continuidade só com os dois termos a até 400 caracteres) e `ampliada` (classe + variantes).
    `denom` é o nome da companhia, usado para saber se a incerteza sobre continuidade é dela ou de outra entidade.
    Devolve também o trecho que justifica a classe ampliada e os trechos de alerta (continuidade de terceiro ou de
    alcance ambíguo)."""
    t = norm(txt)
    nomes = frozenset(tokens_nome(denom))
    lit = []
    for cl, p in PAD_SPEC:
        m = p.search(t)
        if m:
            lit.append((cl, m.group(0), m.start(), True))
    m1 = PAD_CONT[0].search(t)
    if m1 and PAD_CONT[1].search(t):
        lit.append(("continuidade", "incerteza relevante+continuidade operacional", m1.start(), True))
    limpo = " . ".join(f for f in _split.split(t) if not B_FRASE.search(f))
    ach = _busca(limpo, True, nomes)
    amp = _busca(limpo, False, nomes)
    a, b, c = _pick(ach), _pick(amp), _pick(lit)
    classe = a[0] if a else "limpo"
    classe_amp = b[0] if b else "limpo"
    classe_lit = c[0] if c else "limpo"

    def _trecho(x):
        p0 = max(0, x[2] - 250)
        return limpo[p0:x[2] + 250]
    trecho = _trecho(b) if b else (_trecho(a) if a else None)
    alertas = [{"classe": x[0], "trecho": _trecho(x)} for x in amp
               if x[0] in ("continuidade_terceiro", "continuidade_ambigua") and x is not b]
    pads = sorted(set(["%s:%s" % (x[0], x[1]) for x in ach] +
                      ["%s:%s (variante)" % (x[0], x[1]) for x in amp if not x[3]] +
                      ["literal %s:%s" % (x[0], x[1]) for x in lit]))
    achadas = {x[0] for x in amp}
    classes_amp = ",".join(c for c in ORDEM_CLASSE if c in achadas) or None
    return classe, classe_amp, classe_lit, pads, trecho, classes_amp, (json.dumps(alertas, ensure_ascii=False) if alertas else None)


# ----------------------------------------------------------------------------------------------------------
# Processamento de um zip (roda em processo filho)
# ----------------------------------------------------------------------------------------------------------
STMTS = ["BPA", "BPP", "DRE", "DFC_MI", "DFC_MD", "DVA"]


def _ler_stmt(z, names, kind, ano, st, basis, docs_ok, store, intern, stats):
    name = "%s_cia_aberta_%s_%s_%d.csv" % (kind, st, basis, ano)
    if name not in names:
        stats["arquivo_ausente"].append(name)
        return
    it = csv_rows(z, name)
    h = next(it)
    iC, iD, iV = h["CD_CVM"], h["DT_REFER"], h["VERSAO"]
    iO, iF, iCC, iDS, iVL, iE = h["ORDEM_EXERC"], h["DT_FIM_EXERC"], h["CD_CONTA"], h["DS_CONTA"], h["VL_CONTA"], h["ESCALA_MOEDA"]
    iI = h.get("DT_INI_EXERC")
    iM = h.get("MOEDA")
    is_bal = st in ("BPA", "BPP")
    is_dva = st == "DVA"
    for row in it:
        if len(row) < len(h):
            stats["linhas_curtas"] += 1
            continue
        key = (int(row[iC]), row[iD])
        if docs_ok is not None and key not in docs_ok:
            continue
        ult = row[iO] == "ÚLTIMO"
        cc = row[iCC]
        if not ult:
            if row[iO] != "PENÚLTIMO":
                continue
            if is_bal and cc.count(".") > 2:
                continue
            if is_dva:
                continue
        if is_dva and not cc.startswith("7.0"):
            continue
        esc = row[iE]
        try:
            v = float(row[iVL])
        except ValueError:
            stats["valor_invalido"] += 1
            continue
        if esc == "MIL":
            v *= 1000.0
        elif esc != "UNIDADE":
            stats["escala_desconhecida"] += 1
            continue
        if iM is not None and row[iM] != "REAL":
            stats["moeda_nao_real"] += 1
        ds = intern.setdefault(row[iDS], row[iDS])
        cc = intern.setdefault(cc, cc)
        ini = row[iI] if iI is not None else None
        fim = row[iF]
        d = store.setdefault(key, {})
        lst = d.setdefault((st, basis), [])
        lst.append((cc, ds, ult, ini, fim, v, int(row[iV]), esc))


def agrupa_periodos(rows_by, metodo, ult, stats, cd, dt_refer):
    """{(ini, fim): {demonstração: {cd_conta: (ds_norm, ds, valor)}}} das linhas de fluxo (DRE, DFC do método, DVA).
    Conta repetida no mesmo período: fica a primeira (contada em `stats`, se dado)."""
    per = {}
    for st in ("DRE", "DFC_MI" if metodo == "MI" else "DFC_MD", "DVA"):
        for r in rows_by.get(st, []):
            if r[2] != ult or not r[3]:
                continue
            a = per.setdefault((r[3], r[4]), {}).setdefault(st, {})
            if r[0] in a:
                if stats is not None:
                    stats["dup_linhas"] += 1
                    if a[r[0]][2] != r[5]:
                        stats["dup_conflito"] += 1
                        if len(stats["dup_exemplos"]) < 5:
                            stats["dup_exemplos"].append([cd, dt_refer, st, r[0], r[3], r[4], a[r[0]][2], r[5]])
                continue
            a[r[0]] = (norm(r[1]), r[1], r[5])
    return per


def mapeia_periodo(sts, tipo, basis, metodo):
    """Itens de fluxo de um período: DRE + DFC (+ DVA para a D&A sem linha no DFC; DFC para o PDD sem linha na DRE).
    Devolve (itens, anotações para documento.obs)."""
    res = {}
    res.update(map_dre(sts.get("DRE", {}), tipo, basis))
    dfc = sts.get("DFC_MI") or sts.get("DFC_MD") or {}
    res.update(map_dfc(dfc, tipo, basis, metodo))
    dva = map_dva(sts.get("DVA", {})) if "DVA" in sts else {}
    if "da" not in res and dva and (dfc or "DRE" in sts):
        res["da"] = dva["da_dva"]
    if "pdd" not in res and "pdd_dfc" in res:
        res["pdd"] = res["pdd_dfc"]
    res.pop("pdd_dfc", None)
    notas = res.pop("_notas", [])
    return res, notas


def processa_zip(args):
    kind, ano = args
    t0 = time.time()
    path = zip_path(kind, ano)
    z = zipfile.ZipFile(path)
    names = set(z.namelist())
    stats = {"arquivo_ausente": [], "linhas_curtas": 0, "valor_invalido": 0, "escala_desconhecida": 0,
             "moeda_nao_real": 0, "versao_stmt_difere": 0, "parecer_sem_doc": 0, "acoes_sem_doc": 0,
             "dup_linhas": 0, "dup_conflito": 0, "dup_exemplos": []}
    DOC = kind.upper()
    # ---- índice: todas as versões
    versoes = {}  # (cd, dt_refer) -> list of (versao, dt_receb, id_doc, cnpj, denom)
    cnpj2cd = {}
    it = csv_rows(z, "%s_cia_aberta_%d.csv" % (kind, ano))
    h = next(it)
    for row in it:
        cd = int(row[h["CD_CVM"]])
        k = (cd, row[h["DT_REFER"]])
        versoes.setdefault(k, []).append((int(row[h["VERSAO"]]), row[h["DT_RECEB"]], row[h["ID_DOC"]],
                                          row[h["CNPJ_CIA"]], row[h["DENOM_CIA"]]))
        cnpj2cd[(row[h["CNPJ_CIA"]], row[h["DT_REFER"]])] = cd
    # ---- demonstrações: primeiro o consolidado; depois o individual só para quem não tem consolidado
    intern = {}
    store = {}
    for st in STMTS:
        _ler_stmt(z, names, kind, ano, st, "con", None, store, intern, stats)
    con_ok = set()
    for k, d in store.items():
        bpa = d.get(("BPA", "con"), [])
        if any(r[0] == "1" and r[2] and r[5] != 0 for r in bpa):
            con_ok.add(k)
    # descarta consolidado sem ativo total
    for k in list(store):
        if k not in con_ok:
            del store[k]
    # individual: no ITR só para quem não tem consolidado; no DFP para todos (fluxos na base individual para o TTM de
    # quem entrega ITR individual; ver item_outra_base)
    ind_needed = None if DOC == "DFP" else set(versoes) - con_ok
    for st in STMTS:
        _ler_stmt(z, names, kind, ano, st, "ind", ind_needed, store, intern, stats)

    docs, vers_rows, items, comps, alt_items = [], [], [], [], []
    for k, vl in versoes.items():
        cd, dt_refer = k
        vl.sort(key=lambda x: (x[0], x[1]))
        vmax = vl[-1][0]
        receb_vmax = max(x[1] for x in vl if x[0] == vmax)
        receb_all_max = max(x[1] for x in vl)
        obs = []
        dt_receb = receb_vmax
        if receb_all_max > receb_vmax:
            dt_receb = receb_all_max
            obs.append("DT_RECEB da última versão anterior ao de versão mais antiga; usado o maior")
        if len([x for x in vl if x[0] == vmax]) > 1:
            obs.append("versão repetida no índice")
        d = store.get(k, {})
        basis = "con" if k in con_ok else ("ind" if any(b == "ind" for (_, b) in d) else None)
        rows_by = {}
        vers_in_stmt = set()
        if basis:
            for (st, b), lst in d.items():
                if b == basis:
                    rows_by[st] = lst
                    vers_in_stmt.update(r[6] for r in lst)
        if vers_in_stmt and vers_in_stmt != {vmax}:
            stats["versao_stmt_difere"] += 1
            obs.append("versões nas demonstrações %s != última do índice %d" % (sorted(vers_in_stmt), vmax))
        vstore = max(vers_in_stmt) if vers_in_stmt else vmax
        if vstore != vmax:
            dt_receb = max(x[1] for x in vl if x[0] == vstore)
        for (vv, rc, idd, cnpj, den) in vl:
            vers_rows.append((cd, DOC, dt_refer, vv, rc, idd, 1 if (vv == vstore and basis) else 0))
        escalas = sorted(set(r[7] for lst in rows_by.values() for r in lst))
        # tipo de plano
        ds301 = None
        for r in rows_by.get("DRE", []):
            if r[0] == "3.01" and r[2]:
                ds301 = norm(r[1])
                break
        ds201 = None
        for r in rows_by.get("BPP", []):
            if r[0] == "2.01" and r[2]:
                ds201 = norm(r[1])
                break
        tipo = tipo_plano(ds301, ds201)
        metodo = "MI" if "DFC_MI" in rows_by else ("MD" if "DFC_MD" in rows_by else None)

        # períodos de fluxo do ÚLTIMO
        flow_periods = set()
        for st in ("DRE", "DFC_MI", "DFC_MD"):
            for r in rows_by.get(st, []):
                if r[2] and r[3]:
                    flow_periods.add((r[3], r[4]))
        fy_ini = min(p[0] for p in flow_periods) if flow_periods else None
        if DOC == "DFP":
            fy_fim = dt_refer
        else:
            fy_fim = (mais_um_ano(d2(fy_ini)) - dt.timedelta(days=1)).isoformat() if fy_ini else None
        meses = None
        if fy_ini:
            dias = (d2(dt_refer) - d2(fy_ini)).days + 1
            meses = round(dias / 30.4375, 1)

        def kinds_for(ini, fim):
            dias = (d2(fim) - d2(ini)).days + 1
            ks = []
            if ini == fy_ini:
                ks.append("acumulado")
            if DOC == "ITR" and 80 <= dias <= 100:
                ks.append("trimestre")
            if not ks:
                ks.append("outro")
            return ks

        def emit(target, res, kind_list, ini, fim, extra_note=None):
            for item, (v, cc, ds) in res.items():
                for kk in kind_list:
                    target.append((cd, DOC, dt_refer, item, kk, ini, fim, v, cc, ds))

        doc_items = []
        doc_comps = []
        # balanço
        for ult in (True, False):
            acc = {}
            fim_b = None
            for st in ("BPA", "BPP"):
                for r in rows_by.get(st, []):
                    if r[2] == ult:
                        if r[0] in acc:
                            stats["dup_linhas"] += 1
                            if acc[r[0]][2] != r[5]:
                                stats["dup_conflito"] += 1
                                if len(stats["dup_exemplos"]) < 5:
                                    stats["dup_exemplos"].append([cd, dt_refer, r[0], acc[r[0]][2], r[5]])
                            continue
                        acc[r[0]] = (norm(r[1]), r[1], r[5])
                        fim_b = r[4]
            if acc:
                res = map_balanco(acc, tipo, basis)
                if not ult:
                    res.pop("caixa_restrito", None)  # comparativos de balanço guardados só até o 3º nível
                emit(doc_items if ult else doc_comps, res, ["saldo"], None, fim_b)
        # DRE / DFC / DVA por período
        notas_doc = []
        for ult in (True, False):
            per = agrupa_periodos(rows_by, metodo, ult, stats, cd, dt_refer)
            for (ini, fim), sts in per.items():
                res, notas = mapeia_periodo(sts, tipo, basis, metodo)
                if ult:
                    notas_doc += [n for n in notas if n not in notas_doc]
                if not res:
                    continue
                if ult:
                    emit(doc_items, res, kinds_for(ini, fim), ini, fim)
                else:
                    emit(doc_comps, res, ["comparativo"], ini, fim)
        at = [x for x in doc_items if x[3] == "ativo_total"]
        if doc_items and (not at or at[0][7] == 0):
            obs.append("demonstrações vazias (sem ativo total ou ativo total zero): números descartados")
            doc_items, doc_comps = [], []
        elif doc_items:
            obs += notas_doc
            if metodo is None:
                obs.append("DFC ausente no arquivo na base guardada: fco, capex, capex_contrato e dividendos_pagos ausentes")
            if tipo == "banco" and not any(x[3] == "pdd" for x in doc_items):
                cand = sorted({r[0] for st in ("DRE", "DFC_MI", "DFC_MD") for r in rows_by.get(st, [])
                               if r[2] and level(r[0]) >= 3 and (st == "DRE" or r[0].startswith("6.01.01."))
                               and P_PDD_LARGO.search(norm(r[1]))})
                obs.append("pdd ausente: " + ("linha de perda/provisão de crédito fora da regra (reversão, recuperação, "
                                              "ganho, sinistro, juros...): " + "+".join(cand) if cand else
                                              "nenhuma linha de perda/provisão de crédito na DRE nem no DFC do arquivo"))
        # DFP consolidado: fluxos também na base individual, para o TTM de quem entrega ITR individual (seção 6 do
        # relatório). Mesma versão e mesmo DT_RECEB do documento; só o ÚLTIMO; tabela item_outra_base.
        if DOC == "DFP" and basis == "con" and doc_items:
            alt = {st: lst for (st, b), lst in d.items() if b == "ind"}
            if alt:
                vers_alt = set(r[6] for lst in alt.values() for r in lst)
                if vers_alt != {vstore}:
                    obs.append("individual com versão %s != guardada %d: fluxos individuais não gravados"
                               % (sorted(vers_alt), vstore))
                elif any(r[0] == "1" and r[2] and r[5] != 0 for r in alt.get("BPA", [])):
                    ds301a = next((norm(r[1]) for r in alt.get("DRE", []) if r[0] == "3.01" and r[2]), None)
                    ds201a = next((norm(r[1]) for r in alt.get("BPP", []) if r[0] == "2.01" and r[2]), None)
                    tipo_a = tipo_plano(ds301a, ds201a)
                    metodo_a = "MI" if "DFC_MI" in alt else ("MD" if "DFC_MD" in alt else None)
                    ini_a = [r[3] for st in ("DRE", "DFC_MI", "DFC_MD") for r in alt.get(st, []) if r[2] and r[3]]
                    fy_ini_a = min(ini_a) if ini_a else None
                    per = agrupa_periodos(alt, metodo_a, True, None, cd, dt_refer)
                    for (ini, fim), sts in per.items():
                        res, _ = mapeia_periodo(sts, tipo_a, "ind", metodo_a)
                        for item, (v, cc, ds) in res.items():
                            if item in ITENS_FLUXO:
                                alt_items.append((cd, DOC, dt_refer, "ind", tipo_a, item,
                                                  "acumulado" if ini == fy_ini_a else "outro", ini, fim, v, cc, ds))
        items.extend(doc_items)
        comps.extend(doc_comps)
        cnpj, denom = vl[-1][3], vl[-1][4]
        docs.append(dict(cd_cvm=cd, cnpj=cnpj, denom=denom, doc=DOC, dt_refer=dt_refer, versao=vstore,
                         dt_receb=dt_receb, id_doc=[x[2] for x in vl if x[0] == vstore][-1], n_versoes=len(set(x[0] for x in vl)),
                         versao_min=vl[0][0], dt_receb_v1=vl[0][1], dt_ini_exerc=fy_ini, dt_fim_exerc=fy_fim,
                         meses_periodo=meses, basis=basis, tipo_plano=tipo, dfc_metodo=metodo,
                         escala=",".join(escalas) or None, tem_numeros=1 if doc_items else 0,
                         ano_arquivo=ano, obs="; ".join(obs) or None))
    del store

    # ---- composição do capital
    acoes = []
    nm = "%s_cia_aberta_composicao_capital_%d.csv" % (kind, ano)
    vers_index = {(k[0], k[1], x[0]): x[1] for k, vl in versoes.items() for x in vl}
    if nm in names:
        it = csv_rows(z, nm)
        h = next(it)
        for row in it:
            k = (row[h["CNPJ_CIA"]], row[h["DT_REFER"]])
            cd = cnpj2cd.get(k)
            if cd is None:
                stats["acoes_sem_doc"] += 1
                continue
            vv = int(row[h["VERSAO"]])
            rc = vers_index.get((cd, k[1], vv))

            def f(c):
                s = row[h[c]].strip()
                return float(s) if s else None
            on, pn, tot = f("QT_ACAO_ORDIN_CAP_INTEGR"), f("QT_ACAO_PREF_CAP_INTEGR"), f("QT_ACAO_TOTAL_CAP_INTEGR")
            ton, tpn, ttot = f("QT_ACAO_ORDIN_TESOURO"), f("QT_ACAO_PREF_TESOURO"), f("QT_ACAO_TOTAL_TESOURO")
            ob = []
            soma = (on or 0) + (pn or 0)
            if not tot and soma > 0:
                tot = soma
                ob.append("total vazio/zero: ON+PN")
            elif tot and abs(tot - soma) > 0.5:
                ob.append("total != ON+PN")
            tsoma = (ton or 0) + (tpn or 0)
            if not ttot and tsoma > 0:
                ttot = tsoma
                ob.append("tesouraria total vazia/zero: ON+PN")
            if tot and ttot and ttot >= tot:
                ob.append("tesouraria >= total (suspeito)")
            if vv != max(x[0] for x in versoes.get((cd, k[1]), [(vv,)])):
                ob.append("versão diferente da última do índice")
            acoes.append((cd, DOC, k[1], vv, rc, on, pn, tot, ton, tpn, ttot, "; ".join(ob) or None))
    # ---- parecer
    pareceres = []
    nm = "%s_cia_aberta_parecer_%d.csv" % (kind, ano)
    if nm in names:
        it = csv_rows(z, nm)
        h = next(it)
        itp = h.get("TP_RELAT_AUD", h.get("TP_RELAT_ESP"))
        grp = {}
        for row in it:
            k = (row[h["CNPJ_CIA"]], row[h["DT_REFER"]], int(row[h["VERSAO"]]))
            g = grp.setdefault(k, {"txt": [], "tp": set(), "n": 0, "denom": row[h["DENOM_CIA"]] if "DENOM_CIA" in h else None})
            tpd = norm(row[h["TP_PARECER_DECL"]])
            g["n"] += 1
            if ("auditor independente" in tpd and not tpd.startswith("declaracao")) or "revisao especial" in tpd:
                try:
                    num = int(row[h["NUM_ITEM_PARECER_DECL"]] or 0)
                except ValueError:
                    num = 0
                g["txt"].append((num, row[h["TXT_PARECER_DECL"]]))
                if itp is not None and row[itp]:
                    g["tp"].add(row[itp])
        for (cnpj, dref, vv), g in grp.items():
            cd = cnpj2cd.get((cnpj, dref))
            if cd is None:
                stats["parecer_sem_doc"] += 1
                continue
            rc = vers_index.get((cd, dref, vv))
            if g["txt"]:
                txt = " ".join(t for _, t in sorted(g["txt"], key=lambda x: x[0]))
                cl, cla, cll, pads, trecho, clas, alertas = classifica_parecer(txt, g.get("denom"))
                tem = 1
            else:
                cl, cla, cll, pads, trecho, tem, clas, alertas = ("sem_relatorio", "sem_relatorio", "sem_relatorio", [], None, 0,
                                                                  None, None)
            pareceres.append((cd, DOC, dref, vv, rc, tem, ",".join(sorted(g["tp"])) or None, cl, cla, cll,
                              json.dumps(pads, ensure_ascii=False), trecho, clas, alertas))
    z.close()
    stats["segundos"] = round(time.time() - t0, 1)
    return dict(kind=kind, ano=ano, docs=docs, versoes=vers_rows, items=items, comps=comps, acoes=acoes,
                pareceres=pareceres, stats=stats, alt_items=alt_items)


# ----------------------------------------------------------------------------------------------------------
# Banco de dados
# ----------------------------------------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE documento (
  id INTEGER PRIMARY KEY, cd_cvm INTEGER NOT NULL, cnpj TEXT, denom TEXT, doc TEXT NOT NULL, dt_refer TEXT NOT NULL,
  versao INTEGER NOT NULL,          -- versão cujos números estão guardados (a última do índice)
  dt_receb TEXT NOT NULL,           -- DT_RECEB dessa versão = data de disponibilidade dos números
  id_doc TEXT, n_versoes INTEGER, versao_min INTEGER, dt_receb_v1 TEXT,  -- primeira versão (só informativo)
  dt_ini_exerc TEXT, dt_fim_exerc TEXT, meses_periodo REAL,  -- exercício social (ITR: início do acumulado)
  basis TEXT,                       -- con | ind | NULL (sem demonstrações)
  tipo_plano TEXT,                  -- comercial | banco | seguradora (pelo plano de contas)
  dfc_metodo TEXT, escala TEXT, tem_numeros INTEGER, setor_cvm TEXT, ano_arquivo INTEGER, obs TEXT,
  UNIQUE (cd_cvm, doc, dt_refer));
CREATE TABLE documento_versao (
  cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, dt_receb TEXT,
  id_doc TEXT, numeros_no_arquivo INTEGER, PRIMARY KEY (cd_cvm, doc, dt_refer, versao, id_doc));
CREATE TABLE item (
  doc_id INTEGER NOT NULL, cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL,
  item TEXT NOT NULL, tipo_periodo TEXT NOT NULL,   -- saldo | trimestre | acumulado | outro
  dt_ini TEXT, dt_fim TEXT NOT NULL, valor REAL, cd_conta TEXT, ds_conta TEXT);
CREATE TABLE comparativo (            -- colunas PENÚLTIMO (comparativos reapresentados), só para diagnóstico/TTM alternativo
  doc_id INTEGER NOT NULL, cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL,
  item TEXT NOT NULL, tipo_periodo TEXT NOT NULL, dt_ini TEXT, dt_fim TEXT NOT NULL, valor REAL, cd_conta TEXT, ds_conta TEXT);
CREATE TABLE item_outra_base (       -- fluxos do DFP consolidado também na base individual (mesma versão e DT_RECEB),
  doc_id INTEGER NOT NULL, cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL,  -- só para empresas
  basis TEXT NOT NULL, tipo_plano TEXT,                                -- com algum ITR nessa base (TTM, seção 6)
  item TEXT NOT NULL, tipo_periodo TEXT NOT NULL, dt_ini TEXT, dt_fim TEXT NOT NULL, valor REAL, cd_conta TEXT, ds_conta TEXT);
CREATE TABLE ttm (
  cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, item TEXT NOT NULL, valor REAL,
  dt_ini TEXT, dt_fim TEXT, dt_disp TEXT NOT NULL,  -- max DT_RECEB das partes
  metodo TEXT,                      -- dfp | itr_padrao | itr_comparativo
  partes TEXT,
  basis TEXT,                       -- base das partes (uma só por TTM): a do ITR; no 'dfp', a do DFP
  PRIMARY KEY (cd_cvm, doc, dt_refer, item, metodo));
CREATE TABLE acoes (
  cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, dt_receb TEXT,
  qt_on REAL, qt_pn REAL, qt_total REAL, tes_on REAL, tes_pn REAL, tes_total REAL, obs TEXT,
  escala_suspeita INTEGER DEFAULT 0,  -- quantidade ~1000x acima/abaixo da mediana da empresa
  PRIMARY KEY (cd_cvm, doc, dt_refer, versao));
CREATE TABLE parecer (
  cd_cvm INTEGER NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, dt_receb TEXT,
  tem_relatorio INTEGER, tp_relat_cvm TEXT,
  classe TEXT,                      -- padrões pré-registrados no texto sem frases-padrão: adversa > abstencao > ressalva > continuidade > limpo
  classe_ampliada TEXT,             -- classe + variantes (conclusão adversa/abstenção de conclusão/incerteza significativa)
  classe_literal TEXT,              -- padrões pré-registrados em qualquer ponto do texto (inclui frases-padrão)
  padroes TEXT, trecho TEXT,
  classes_ampliada TEXT,            -- todas as classes achadas na leitura ampliada, pela ordem do efeito (J2a antes de J2b)
  alertas TEXT,                     -- JSON: trechos de continuidade de terceiro ou de alcance ambíguo (para a ficha)
  PRIMARY KEY (cd_cvm, doc, dt_refer, versao));
CREATE TABLE diagnostico (k TEXT, v TEXT);
"""


def carrega_setor():
    out = {}
    try:
        with open(CAD, encoding="latin-1", newline="") as f:
            r = csv.reader(f, delimiter=";")
            h = {c: i for i, c in enumerate(next(r))}
            for row in r:
                try:
                    cd = int(row[h["CD_CVM"]])
                except (ValueError, IndexError):
                    continue
                s = row[h["SETOR_ATIV"]].strip()
                if s and (cd not in out or row[h["SIT"]] == "ATIVO"):
                    out[cd] = s
    except OSError:
        pass
    return out


def constroi():
    os.makedirs(BASE_DIR, exist_ok=True)
    jobs = [("itr", a) for a in ANOS_ITR] + [("dfp", a) for a in ANOS_DFP]
    jobs.sort(key=lambda j: -os.path.getsize(zip_path(*j)))
    for j in jobs:
        if not os.path.exists(zip_path(*j)):
            raise SystemExit("arquivo ausente: " + zip_path(*j))
    tmp = DB + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    setor = carrega_setor()
    t0 = time.time()
    results_stats = []
    ctx = mp.get_context("fork")
    nproc = max(1, min(2, os.cpu_count() or 1))
    pend_items, pend_comps = [], []
    doc_ids = {}
    with ctx.Pool(nproc, maxtasksperchild=1) as pool:
        for res in pool.imap_unordered(processa_zip, jobs):
            for d in res["docs"]:
                d["setor_cvm"] = setor.get(d["cd_cvm"])
                cur = con.execute(
                    "INSERT INTO documento (cd_cvm,cnpj,denom,doc,dt_refer,versao,dt_receb,id_doc,n_versoes,versao_min,"
                    "dt_receb_v1,dt_ini_exerc,dt_fim_exerc,meses_periodo,basis,tipo_plano,dfc_metodo,escala,tem_numeros,"
                    "setor_cvm,ano_arquivo,obs) VALUES (:cd_cvm,:cnpj,:denom,:doc,:dt_refer,:versao,:dt_receb,:id_doc,"
                    ":n_versoes,:versao_min,:dt_receb_v1,:dt_ini_exerc,:dt_fim_exerc,:meses_periodo,:basis,:tipo_plano,"
                    ":dfc_metodo,:escala,:tem_numeros,:setor_cvm,:ano_arquivo,:obs)", d)
                doc_ids[(d["cd_cvm"], d["doc"], d["dt_refer"])] = cur.lastrowid
            con.executemany("INSERT OR IGNORE INTO documento_versao VALUES (?,?,?,?,?,?,?)", res["versoes"])
            for tbl, rows in (("item", res["items"]), ("comparativo", res["comps"])):
                con.executemany("INSERT INTO %s VALUES (?,?,?,?,?,?,?,?,?,?,?)" % tbl,
                                ((doc_ids[(r[0], r[1], r[2])],) + r for r in rows))
            con.executemany("INSERT INTO item_outra_base VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            ((doc_ids[(r[0], r[1], r[2])],) + r for r in res["alt_items"]))
            con.executemany("INSERT OR REPLACE INTO acoes (cd_cvm,doc,dt_refer,versao,dt_receb,qt_on,qt_pn,qt_total,"
                            "tes_on,tes_pn,tes_total,obs) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", res["acoes"])
            con.executemany("INSERT OR REPLACE INTO parecer VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", res["pareceres"])
            con.commit()
            st = res["stats"]
            results_stats.append((res["kind"], res["ano"], st))
            print("[%6.0fs] %s %d: %d docs, %d itens, %d comparativos, %d ações, %d pareceres (%.0fs)" % (
                time.time() - t0, res["kind"], res["ano"], len(res["docs"]), len(res["items"]), len(res["comps"]),
                len(res["acoes"]), len(res["pareceres"]), st["segundos"]), flush=True)
    con.execute("CREATE INDEX ix_item ON item (cd_cvm, item, tipo_periodo, dt_fim)")
    con.execute("CREATE INDEX ix_item_doc ON item (doc_id)")
    con.execute("CREATE INDEX ix_comp ON comparativo (cd_cvm, item, dt_fim)")
    con.execute("CREATE INDEX ix_doc ON documento (cd_cvm, doc, dt_refer)")
    # base alternativa só para empresas que entregam algum ITR (com números) nessa base
    con.execute("DELETE FROM item_outra_base WHERE NOT EXISTS (SELECT 1 FROM documento d WHERE d.cd_cvm=item_outra_base.cd_cvm "
                "AND d.doc='ITR' AND d.tem_numeros=1 AND d.basis=item_outra_base.basis)")
    con.execute("CREATE INDEX ix_item_alt ON item_outra_base (cd_cvm, item, basis, dt_fim)")
    for kind, ano, st in sorted(results_stats):
        con.execute("INSERT INTO diagnostico VALUES (?,?)", ("stats_%s_%d" % (kind, ano), json.dumps(st, ensure_ascii=False)))
    marca_escala_acoes(con)
    calcula_ttm(con)
    con.execute("INSERT INTO meta VALUES ('gerado_em', ?)", (dt.datetime.now().isoformat(timespec="seconds"),))
    con.execute("INSERT INTO meta VALUES ('regra', ?)", ("valor disponível a partir de documento.dt_receb (versão cujos "
                                                        "números estão guardados); TTM: dt_disp = max dt_receb das partes",))
    con.commit()
    con.execute("ANALYZE")
    con.close()
    os.replace(tmp, DB)
    print("base gravada em %s (%.0fs)" % (DB, time.time() - t0), flush=True)


def marca_escala_acoes(con):
    """Marca contagens de ações ~1000x menores/maiores que a mediana da própria empresa (ex.: informadas em milhares)."""
    rows = con.execute("SELECT cd_cvm, doc, dt_refer, versao, qt_total FROM acoes WHERE qt_total > 0").fetchall()
    by = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)
    upd = []
    for cd, lst in by.items():
        vals = sorted(x[4] for x in lst)
        med = vals[len(vals) // 2]
        for x in lst:
            ratio = x[4] / med
            if ratio < 1 / 300 or ratio > 300:
                upd.append((cd, x[1], x[2], x[3]))
    con.executemany("UPDATE acoes SET escala_suspeita=1 WHERE cd_cvm=? AND doc=? AND dt_refer=? AND versao=?", upd)


def calcula_ttm(con):
    """X_TTM(q) = X_acum(q) + X_FY(a-1) - X_acum(q, a-1); no 4º trimestre, o DFP. dt_disp = max DT_RECEB das partes.
    Partes com bases diferentes (con/ind) não são combinadas: o TTM do ITR é calculado na base do ITR; quando o DFP
    anterior foi guardado em outra base, usa-se o mesmo DFP na base do ITR (item_outra_base: mesma versão e DT_RECEB)."""
    docs = {}
    for r in con.execute("SELECT id, cd_cvm, doc, dt_refer, versao, dt_receb, basis, dt_ini_exerc, meses_periodo FROM documento "
                         "WHERE tem_numeros=1"):
        docs[r[0]] = r
    vals = {}  # (cd, item) -> list of (doc_id, doc, dt_ini, dt_fim, valor)
    for r in con.execute("SELECT doc_id, cd_cvm, doc, item, dt_ini, dt_fim, valor FROM item WHERE tipo_periodo='acumulado'"):
        if r[3] in ITENS_FLUXO:
            vals.setdefault((r[1], r[3]), []).append((r[0], r[2], r[4], r[5], r[6]))
    fy_alt = {}  # (cd, item, dt_fim, basis) -> (doc_id, valor, dt_ini): DFP de 12 meses na outra base
    for doc_id, cd, item, basis, ini, fim, v in con.execute(
            "SELECT doc_id, cd_cvm, item, basis, dt_ini, dt_fim, valor FROM item_outra_base WHERE doc='DFP' AND "
            "tipo_periodo='acumulado'"):
        if item in ITENS_FLUXO and doc_id in docs and 350 <= (d2(fim) - d2(ini)).days + 1 <= 380:
            fy_alt[(cd, item, fim, basis)] = (doc_id, v, ini)
    comps = {}
    comp_nz = set()  # documentos cujos comparativos de fluxo não estão todos zerados (zerados = não apresentados)
    for r in con.execute("SELECT doc_id, item, dt_ini, dt_fim, valor FROM comparativo WHERE doc='ITR' AND tipo_periodo='comparativo'"):
        comps.setdefault((r[0], r[1]), []).append((r[2], r[3], r[4]))
        if r[4] and r[1] in ("receita", "lucro_liq", "fco", "ebit"):
            comp_nz.add(r[0])
    out = []

    def part(doc_id, tag, basis=None):
        d = docs[doc_id]
        return "%s:%s %s v%d receb %s" % (tag, d[2], d[3], d[4], d[5]) + (" base %s" % basis if basis else "")

    def near(a, b, tol=3):
        return abs((d2(a) - d2(b)).days) <= tol

    for (cd, item), lst in vals.items():
        fy = {}
        ytd = []
        for (doc_id, doc, ini, fim, v) in lst:
            dias = (d2(fim) - d2(ini)).days + 1
            if doc == "DFP":
                if 350 <= dias <= 380:
                    fy[fim] = (doc_id, v, ini)
            else:
                ytd.append((doc_id, ini, fim, v))
        for fim, (doc_id, v, ini) in fy.items():
            d = docs[doc_id]
            out.append((cd, "DFP", d[3], item, v, ini, fim, d[5], "dfp", json.dumps([part(doc_id, "FY")], ensure_ascii=False),
                        d[6]))
        for (doc_id, ini, fim, v) in ytd:
            d = docs[doc_id]
            dias = (d2(fim) - d2(ini)).days + 1
            if dias > 300:
                continue  # acumulado de 12 meses num ITR (mudança de exercício): não é trimestre
            fy_prev_end = (d2(ini) - dt.timedelta(days=1)).isoformat()
            f = fy.get(fy_prev_end)
            fy_base = None  # anotada na parte FY quando o DFP vem da outra base
            if f and docs[f[0]][6] != d[6]:
                f = None
            if not f:
                f = fy_alt.get((cd, item, fy_prev_end, d[6]))
                fy_base = d[6]
            if not f:
                continue
            ini_p, fim_p = menos_um_ano(d2(ini)).isoformat(), menos_um_ano(d2(fim)).isoformat()
            prev = None
            for (doc_id2, ini2, fim2, v2) in ytd:
                if near(ini2, ini_p) and near(fim2, fim_p) and docs[doc_id2][6] == d[6]:
                    prev = (doc_id2, v2)
                    break
            dt_ttm_ini = (menos_um_ano(d2(fim)) + dt.timedelta(days=1)).isoformat()
            if prev:
                val = v + f[1] - prev[1]
                disp = max(d[5], docs[f[0]][5], docs[prev[0]][5])
                partes = [part(doc_id, "YTD"), part(f[0], "FY", fy_base), part(prev[0], "YTD-1")]
                out.append((cd, "ITR", d[3], item, val, dt_ttm_ini, fim, disp, "itr_padrao",
                            json.dumps(partes, ensure_ascii=False), d[6]))
            # alternativa: o acumulado do ano anterior vem do comparativo (PENÚLTIMO) do próprio ITR
            for (ci, cf, cv) in (comps.get((doc_id, item), []) if doc_id in comp_nz else []):
                if near(ci, ini_p) and near(cf, fim_p):
                    val = v + f[1] - cv
                    disp = max(d[5], docs[f[0]][5])
                    partes = [part(doc_id, "YTD"), part(f[0], "FY", fy_base), part(doc_id, "YTD-1 comparativo")]
                    out.append((cd, "ITR", d[3], item, val, dt_ttm_ini, fim, disp, "itr_comparativo",
                                json.dumps(partes, ensure_ascii=False), d[6]))
                    break
    con.executemany("INSERT OR REPLACE INTO ttm VALUES (?,?,?,?,?,?,?,?,?,?,?)", out)
    con.execute("CREATE INDEX ix_ttm ON ttm (cd_cvm, item, dt_disp)")
    con.commit()


# ----------------------------------------------------------------------------------------------------------
# Relatório
# ----------------------------------------------------------------------------------------------------------
def relatorio():
    import cvm_relatorio  # noqa: módulo auxiliar no mesmo diretório
    cvm_relatorio.gera(DB, TERMINAL, REL)


def main(argv):
    sys.dont_write_bytecode = True  # não deixa __pycache__ na pasta compartilhada
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.append(here)  # no fim: nunca sombreia a biblioteca padrão
    if "--relatorio" not in argv:
        constroi()
    relatorio()


if __name__ == "__main__":
    main(sys.argv[1:])
