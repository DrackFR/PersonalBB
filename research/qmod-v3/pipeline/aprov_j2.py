"""Aprovação de dados J2 (seção 14.10): erro do classificador de parecer medido por leitura cega.

Uso (python3 -I, stdlib, 3.10):
  python3 -I aprov_j2.py amostra   # sorteia 55 relatórios, grava textos com IDs aleatórios e a chave separada
  python3 -I aprov_j2.py pontua    # (só depois de gravar os rótulos) junta rótulos e chave, calcula as taxas

Arquivos (todos em base/aprov_j2_textos/ salvo os dois finais):
  <ID>.txt          texto do relatório, sem nenhuma classe
  amostra_ids.txt   lista dos IDs (ordem alfabética)
  chave.json        ID -> (cd_cvm, doc, dt_refer, versao, estrato, classes)  [NÃO abrir antes de rotular]
  rotulos.json      rótulos da leitura manual (escritos à mão)
  base/aprovacao_j2.csv, tabelas impressas para base/aprovacao_j2.md
"""
import csv
import datetime as dt
import importlib.util
import io
import json
import math
import os
import random
import sqlite3
import sys
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
BASE = os.path.join(V3, "base")
OUT = os.path.join(BASE, "aprov_j2_textos")
ZIP_ANTIGO = "/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm"
ZIP_NOVO = "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"
SEMENTE = 20261102
N_ESTRATO = {  # (classe efetiva ampliada, período) -> n ; período "ate2015" = dt_refer <= 2015-12-31
    ("adversa", "ate2015"): 2, ("adversa", "pos2015"): 3,
    ("abstencao", "ate2015"): 3, ("abstencao", "pos2015"): 6,
    ("continuidade", "ate2015"): 4, ("continuidade", "pos2015"): 12,
    ("ressalva", "ate2015"): 3, ("ressalva", "pos2015"): 7,
    ("limpo", "ate2015"): 4, ("limpo", "pos2015"): 11,
}
csv.field_size_limit(1 << 30)


def _cvm():
    spec = importlib.util.spec_from_file_location("cvm_mod", os.path.join(AQUI, "cvm.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ro(nome):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, nome), uri=True)


def zip_path(kind, ano):
    d = ZIP_ANTIGO if ano <= 2012 else ZIP_NOVO
    return os.path.join(d, "%s_cia_aberta_%d.zip" % (kind, ano))


def _rows(z, nome):
    with z.open(nome) as f:
        r = csv.reader(io.TextIOWrapper(f, encoding="latin-1", newline=""), delimiter=";")
        h = next(r)
        ix = {c: i for i, c in enumerate(h)}
        for row in r:
            yield ix, row


def _mais12m(d):
    a = dt.date.fromisoformat(d)
    try:
        return a.replace(year=a.year + 1).isoformat()
    except ValueError:
        return a.replace(year=a.year + 1, day=28).isoformat()


# ---------------------------------------------------------------------------------------------------------------
# Relevância: ação com sessoes_neg_252 >= 200 e vol_medio_63 >= 2e6 em até 12 meses após dt_receb
# ---------------------------------------------------------------------------------------------------------------
def meses_liquidos():
    cad = ro("cadastro.sqlite")
    ti = cad.execute("SELECT ticker, cd_cvm, valido_de, fim_provavel FROM ticker_intervalo "
                     "WHERE ticker IS NOT NULL AND cd_cvm IS NOT NULL").fetchall()
    por_ticker, raizes = {}, {}
    for tk, cd, de, ate in ti:
        por_ticker.setdefault(tk, []).append((cd, de or "0000", ate or "9999"))
        raizes.setdefault(tk[:4], set()).add(cd)
    pre = ro("precos.sqlite")
    liq = {}  # cd_cvm -> lista de data_ref
    for data_ref, isin, tk in pre.execute(
            "SELECT data_ref, isin, ticker FROM liquidez_mensal WHERE sessoes_neg_252 >= 200 AND vol_medio_63 >= 2e6 "
            "AND substr(isin,7,3) IN ('ACN','CDA')"):
        cds = set()
        if data_ref >= "2018-01-01":
            for cd, de, ate in por_ticker.get(tk, []):
                if de <= data_ref <= ate:
                    cds.add(cd)
        else:
            cds = raizes.get(isin[2:6], set())
        for cd in cds:
            liq.setdefault(cd, []).append(data_ref)
    return liq


def relevante(liq, cd, dt_receb):
    fim = _mais12m(dt_receb[:10])
    return any(dt_receb[:10] < m <= fim for m in liq.get(cd, ()))


# ---------------------------------------------------------------------------------------------------------------
# Texto do relatório nos zips originais
# ---------------------------------------------------------------------------------------------------------------
def textos(chaves):
    """chaves: set de (cd_cvm, doc, dt_refer, versao) -> {chave: (denom, texto)}"""
    cv = _cvm()
    por_zip = {}
    for k in chaves:
        por_zip.setdefault((k[1].lower(), int(k[2][:4])), set()).add(k)
    res = {}
    for (kind, ano), ks in sorted(por_zip.items()):
        p = zip_path(kind, ano)
        z = zipfile.ZipFile(p)
        cnpj2cd = {}
        for ix, row in _rows(z, "%s_cia_aberta_%d.csv" % (kind, ano)):
            cnpj2cd[(row[ix["CNPJ_CIA"]], row[ix["DT_REFER"]])] = (int(row[ix["CD_CVM"]]), row[ix["DENOM_CIA"]])
        grp = {}
        for ix, row in _rows(z, "%s_cia_aberta_parecer_%d.csv" % (kind, ano)):
            cdd = cnpj2cd.get((row[ix["CNPJ_CIA"]], row[ix["DT_REFER"]]))
            if cdd is None:
                continue
            k = (cdd[0], kind.upper(), row[ix["DT_REFER"]], int(row[ix["VERSAO"]]))
            if k not in ks:
                continue
            tpd = cv.norm(row[ix["TP_PARECER_DECL"]])
            if ("auditor independente" in tpd and not tpd.startswith("declaracao")) or "revisao especial" in tpd:
                try:
                    num = int(row[ix["NUM_ITEM_PARECER_DECL"]] or 0)
                except ValueError:
                    num = 0
                grp.setdefault(k, (cdd[1], []))[1].append((num, row[ix["TXT_PARECER_DECL"]]))
        z.close()
        for k, (den, its) in grp.items():
            res[k] = (den, " ".join(t for _, t in sorted(its, key=lambda x: x[0])))
    return res


# ---------------------------------------------------------------------------------------------------------------
# Fase 1: amostra cega
# ---------------------------------------------------------------------------------------------------------------
def amostra():
    if os.path.exists(os.path.join(OUT, "chave.json")):
        sys.exit("chave.json já existe: a amostra é sorteada uma vez só")
    os.makedirs(OUT, exist_ok=True)
    con = ro("fundamentos.sqlite")
    cols = [r[1] for r in con.execute("PRAGMA table_info(parecer)")]
    if "classes_ampliada" not in cols:
        sys.exit("parecer sem classes_ampliada: base ainda não reconstruída")
    rows = con.execute("SELECT cd_cvm, doc, dt_refer, versao, dt_receb, classe_ampliada, classes_ampliada, classe, "
                       "classe_literal FROM parecer WHERE tem_relatorio = 1 ORDER BY cd_cvm, doc, dt_refer, versao"
                       ).fetchall()
    liq = meses_liquidos()
    rng = random.Random(SEMENTE)
    cand = {}
    for r in rows:
        cl = r[5]
        if cl not in ("adversa", "abstencao", "continuidade", "ressalva", "limpo"):
            continue
        per = "ate2015" if r[2] <= "2015-12-31" else "pos2015"
        rel = relevante(liq, r[0], r[4] or r[2])
        cand.setdefault((cl, per), []).append((r, rel))
    usados_cd, sel, log = set(), [], []
    for est in sorted(N_ESTRATO):
        n = N_ESTRATO[est]
        pool = cand.get(est, [])
        rng.shuffle(pool)
        alvo = {"DFP": (n + 1) // 2, "ITR": n // 2}
        esc = []
        # passes: (só relevantes, empresa nova, respeita DFP/ITR) relaxados nesta ordem
        for so_rel, nova, mix in [(1, 1, 1), (1, 1, 0), (1, 0, 0), (0, 1, 1), (0, 1, 0), (0, 0, 0)]:
            for r, rel in pool:
                if len(esc) >= n:
                    break
                if r in [e[0] for e in esc] or (so_rel and not rel):
                    continue
                if nova and (r[0] in usados_cd or r[0] in [e[0][0] for e in esc]):
                    continue
                if mix and sum(1 for e in esc if e[0][1] == r[1]) >= alvo[r[1]]:
                    continue
                esc.append((r, rel))
        n_rel = sum(1 for e in esc if e[1])
        log.append("%s/%s: candidatos %d (relevantes %d), sorteados %d (relevantes %d; DFP %d, ITR %d)" % (
            est[0], est[1], len(pool), sum(1 for _, x in pool if x), len(esc), n_rel,
            sum(1 for e in esc if e[0][1] == "DFP"), sum(1 for e in esc if e[0][1] == "ITR")))
        for r, rel in esc:
            usados_cd.add(r[0])
            sel.append((est, r, rel))
    tx = textos({tuple(s[1][:4]) for s in sel})
    cv = _cvm()
    ids = set()
    chave, divergencias = {}, 0
    for est, r, rel in sel:
        while True:
            i = "R%05d" % rng.randrange(100000)
            if i not in ids:
                ids.add(i)
                break
        den, t = tx.get(tuple(r[:4]), (None, None))
        if t is None:
            sys.exit("texto não encontrado para um sorteado")
        cl, cla, cll, _, _, clas = cv.classifica_parecer(t)
        divergencias += (cla != r[5]) or (clas != r[6]) or (cl != r[7]) or (cll != r[8])
        with open(os.path.join(OUT, i + ".txt"), "w", encoding="utf-8") as f:
            f.write(t)
        chave[i] = dict(cd_cvm=r[0], denom=den, doc=r[1], dt_refer=r[2], versao=r[3], dt_receb=r[4],
                        estrato="%s/%s" % est, relevante=rel, classe_ampliada=r[5], classes_ampliada=r[6],
                        classe=r[7], classe_literal=r[8])
    with open(os.path.join(OUT, "chave.json"), "w", encoding="utf-8") as f:
        json.dump(dict(semente=SEMENTE, estratos=log, chave=chave), f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "amostra_ids.txt"), "w") as f:
        f.write("\n".join(sorted(ids)) + "\n")
    print("\n".join(log))
    print("sorteados: %d; textos gravados: %d; reclassificação do texto extraído diverge da base em %d" % (
        len(sel), len(ids), divergencias))


# ---------------------------------------------------------------------------------------------------------------
# Leitura: visão do texto sem as frases-padrão de responsabilidade (lista do leitor, independente do classificador).
# Uma frase só é omitida se casar com um padrão abaixo E não contiver termo de modificação (MANTER).
# ---------------------------------------------------------------------------------------------------------------
OMITIR = [
    "nossos objetivos sao obter seguranca razoavel", "seguranca razoavel e um alto nivel",
    "as distorcoes podem ser decorrentes de fraude ou erro", "como parte da auditoria realizada de acordo com",
    "como parte de uma auditoria realizada", "identificamos e avaliamos os riscos de distorcao",
    "o risco de nao deteccao de distorcao relevante", "obtemos entendimento dos controles internos",
    "avaliamos a adequacao das politicas contabeis", "avaliamos a apresentacao geral",
    "obtemos evidencia de auditoria apropriada e suficiente referente as informacoes financeiras das entidades",
    "comunicamo-nos com os", "fornecemos tambem aos responsaveis", "dos assuntos que foram objeto de comunicacao",
    "somos responsaveis pela direcao, supervisao", "permanecemos como os unicos responsaveis",
    "exercemos julgamento profissional", "a administracao e responsavel pela elaboracao",
    "a administracao da companhia e responsavel pela elaboracao", "a administracao e responsavel pelos controles internos",
    "a administracao da companhia e responsavel por essas outras informacoes", "a administracao e responsavel por essas outras informacoes",
    "a administracao e responsavel pela avaliacao da capacidade", "os responsaveis pela governanca",
    "em conexao com a auditoria das demonstracoes", "nossa opiniao sobre as demonstracoes financeiras individuais e consolidadas nao abrange",
    "nossa opiniao sobre as demonstracoes financeiras nao abrange", "somos requeridos a comunicar tal fato",
    "nao temos nada a relatar", "conduzimos nossa auditoria de acordo com", "nossas responsabilidades, em conformidade",
    "somos independentes em relacao", "cumprimos com as demais responsabilidades eticas",
    "uma revisao de informacoes intermediarias consiste", "o alcance de uma revisao e significativamente menor",
    "conduzimos nossa revisao de acordo com", "nossa responsabilidade e a de expressar uma",
    "uma auditoria envolve a execucao de procedimentos", "os procedimentos selecionados dependem do julgamento",
    "nessas avaliacoes de riscos, o auditor considera", "uma auditoria inclui, tambem, a avaliacao",
    "acreditamos que a evidencia de auditoria obtida e suficiente e apropriada para fundamentar nossa opiniao.",
    "essas normas requerem o cumprimento de exigencias eticas",
]
OMITIR_CONT = ["concluimos sobre a adequacao do uso", "se concluirmos que existe incerteza", "eventos ou condicoes futuras podem levar",
               "nossas conclusoes estao fundamentadas", "na elaboracao das demonstracoes", "na elaboracao das informacoes"]
MANTER = ["ressalv", "advers", "absten", "nao expressamos", "nao fomos capazes", "nao obtivemos", "limitac", "enfase",
          "incerteza", "duvida significativa", "continuidade"]


def ver(i):
    cv = _cvm()
    t = open(os.path.join(OUT, i + ".txt"), encoding="utf-8").read()
    fr = [f for f in __import__("re").split(r"(?<=[.;:])\s*(?=[A-ZÀ-Ú(])", t) if f.strip()]
    out, omit = [], 0
    for f in fr:
        n = cv.norm(f)
        drop = any(p in n for p in OMITIR) and not any(m in n for m in MANTER)
        drop = drop or (any(p in n for p in OMITIR_CONT) and "existe incerteza relevante" not in n.replace("se existe incerteza relevante", ""))
        if drop:
            omit += 1
        else:
            if omit:
                out.append("   [..%d frases-padrão omitidas..]" % omit)
                omit = 0
            f = f.strip()
            if len(f) > 130 and not any(m in n for m in MANTER + ["opiniao", "conclusao", "base para", "distorc"]):
                f = f[:90] + " [..+%d car.]" % (len(f) - 90)  # frase longa sem termo de modificação (ex.: procedimentos de PAA)
            out.append(f)
    if omit:
        out.append("   [..%d frases-padrão omitidas..]" % omit)
    print("== %s (%d caracteres)\n%s\n" % (i, len(t), "\n".join(out)))


# ---------------------------------------------------------------------------------------------------------------
# Fase 3: pontuação (só depois de rotulos.json completo)
# ---------------------------------------------------------------------------------------------------------------
Z90 = 1.6448536269514722
TIPO = {"a": "adversa", "b": "abstencao", "c": "ressalva", "d": "continuidade"}
J2A = {"adversa", "abstencao", "continuidade"}


def wilson(k, n, z=Z90):
    if n == 0:
        return "n/d (0/0)"
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return "%d/%d = %.1f%% [%.1f; %.1f]" % (k, n, 100 * p, 100 * max(0, c - h), 100 * min(1, c + h))


def efeito(classes):
    s = set(classes)
    return "J2a" if s & J2A else ("J2b" if "ressalva" in s else "limpo")


def pontua():
    rot = json.load(open(os.path.join(OUT, "rotulos.json"), encoding="utf-8"))
    ch = json.load(open(os.path.join(OUT, "chave.json"), encoding="utf-8"))["chave"]
    if set(rot) != set(ch):
        sys.exit("rótulos incompletos")
    linhas, L = [], []
    for i in sorted(ch):
        k, r = ch[i], rot[i]
        regra = set((k["classes_ampliada"] or "").split(",")) - {""}
        leit = {TIPO[t] for t in "abcd" if r[t]}
        leit_alt = leit | ({"continuidade"} if r.get("d_alt") else set())
        ef_r, ef_l = efeito(regra), efeito(leit)
        res = "acerto" if ef_r == ef_l else {
            ("J2a", "limpo"): "falsa eliminação", ("J2a", "J2b"): "troca J2b->J2a (falsa eliminação)",
            ("J2b", "limpo"): "falsa trava", ("J2b", "J2a"): "troca J2a->J2b (eliminação perdida)",
            ("limpo", "J2a"): "eliminação perdida", ("limpo", "J2b"): "trava perdida"}[(ef_r, ef_l)]
        L.append(dict(id=i, k=k, r=r, regra=regra, leit=leit, leit_alt=leit_alt, ef_r=ef_r, ef_l=ef_l,
                      ef_l_alt=efeito(leit_alt), ef_c=efeito({k["classe"]}), ef_lit=efeito({k["classe_literal"]}),
                      sinal=k["classe_ampliada"] != "limpo"))
        linhas.append([i, k["cd_cvm"], k["denom"], k["doc"], k["dt_refer"], k["versao"], k["estrato"],
                       int(bool(k["relevante"])), k["classe_ampliada"], k["classes_ampliada"] or "", k["classe"],
                       k["classe_literal"]] +
                      sum([[int(bool(r[t])), r[t][1] if r[t] else ""] for t in "abcd"], []) +
                      [int(bool(r.get("ambiguo"))), ef_r, ef_l, res, r.get("nota", "")])
    with open(os.path.join(BASE, "aprovacao_j2.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "cd_cvm", "denom", "doc", "dt_refer", "versao", "estrato", "relevante", "classe_ampliada",
                    "classes_ampliada", "classe", "classe_literal", "lido_adversa", "trecho_adversa", "lido_abstencao",
                    "trecho_abstencao", "lido_ressalva", "trecho_ressalva", "lido_continuidade", "trecho_continuidade",
                    "ambiguo", "efeito_regra", "efeito_leitura", "resultado", "nota"])
        w.writerows(linhas)
    out = []
    p = out.append
    p("## Por tipo (regra = classes_ampliada)")
    for nome, sub in [("sinalizados (40)", [x for x in L if x["sinal"]]), ("limpos (15)", [x for x in L if not x["sinal"]])]:
        p("\n### Amostra %s\n\n| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |\n|---|---|---|" % nome)
        for t in ["adversa", "abstencao", "continuidade", "ressalva"]:
            rp = [x for x in sub if t in x["regra"]]
            lp = [x for x in sub if t in x["leit"]]
            p("| %s | %s | %s |" % (t, wilson(sum(t not in x["leit"] for x in rp), len(rp)),
                                     wilson(sum(t not in x["regra"] for x in lp), len(lp))))
    p("\n## Efeito J2 (linhas = regra, colunas = leitura)\n")
    for rot_, chave in [("classe_ampliada", "ef_r"), ("classe", "ef_c"), ("classe_literal", "ef_lit")]:
        p("\n### %s\n\n| regra \\ leitura | J2a | J2b | limpo | total |\n|---|---|---|---|---|" % rot_)
        for a in ["J2a", "J2b", "limpo"]:
            cel = [sum(1 for x in L if x[chave] == a and x["ef_l"] == b) for b in ["J2a", "J2b", "limpo"]]
            p("| %s | %d | %d | %d | %d |" % (a, *cel, sum(cel)))
        ra = [x for x in L if x[chave] == "J2a"]
        la = [x for x in L if x["ef_l"] == "J2a"]
        p("\n- eliminações falsas (regra J2a, leitura não J2a): %s" % wilson(sum(x["ef_l"] != "J2a" for x in ra), len(ra)))
        p("  - das quais regra J2a com leitura limpa: %d; com leitura J2b (troca): %d" % (
            sum(x["ef_l"] == "limpo" for x in ra), sum(x["ef_l"] == "J2b" for x in ra)))
        p("- eliminações perdidas (leitura J2a, regra não J2a): %s" % wilson(sum(x[chave] != "J2a" for x in la), len(la)))
        rb = [x for x in L if x[chave] == "J2b"]
        p("- regra J2b com leitura J2a (troca J2a->J2b): %s" % wilson(sum(x["ef_l"] == "J2a" for x in rb), len(rb)))
        rl = [x for x in L if x[chave] == "limpo"]
        p("- regra limpa com leitura J2a ou J2b: %s" % wilson(sum(x["ef_l"] != "limpo" for x in rl), len(rl)))
        p("- concordância de efeito: %s" % wilson(sum(x[chave] == x["ef_l"] for x in L), len(L)))
    p("\n## Por estrato (classe efetiva ampliada): efeito igual ao da leitura\n")
    for est in sorted({x["k"]["estrato"] for x in L}):
        sub = [x for x in L if x["k"]["estrato"] == est]
        p("- %s: %s" % (est, wilson(sum(x["ef_r"] == x["ef_l"] for x in sub), len(sub))))
    alt = [x for x in L if x["ef_l_alt"] != x["ef_l"]]
    p("\n## Sensibilidade: continuidade de controlada/investida contada como (d): muda %d rótulo(s) de efeito: %s" % (
        len(alt), ", ".join("%s %s->%s (regra %s)" % (x["id"], x["ef_l"], x["ef_l_alt"], x["ef_r"]) for x in alt)))
    ra = [x for x in L if x["ef_r"] == "J2a"]
    p("- eliminações falsas nessa leitura: %s" % wilson(sum(x["ef_l_alt"] != "J2a" for x in ra), len(ra)))
    p("\n## Divergências\n")
    for x in L:
        if x["ef_r"] != x["ef_l"] or x["regra"] != x["leit"]:
            p("- %s %s %s %s: regra {%s} / leitura {%s}" % (x["id"], x["k"]["denom"], x["k"]["doc"], x["k"]["dt_refer"],
                                                         ",".join(sorted(x["regra"])), ",".join(sorted(x["leit"]))))
    txt = "\n".join(out)
    with open(os.path.join(OUT, "tabelas.md"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "ver":
        for i in a[1:]:
            ver(i)
    else:
        {"amostra": amostra, "pontua": pontua}[a[0]]()
