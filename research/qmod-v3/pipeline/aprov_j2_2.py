"""Aprovação de dados J2, segunda rodada (seção 14.10): erro do classificador REVISADO, em amostra nova lida às cegas.

Reaproveita (copiado, sem importar nem alterar) o ferramental de aprov_j2.py: relevância, extração do texto nos zips,
visor de leitura e Wilson. Não calcula retorno nem desempenho algum.

Uso (python3 -I, stdlib):
  python3 -I aprov_j2_2.py contagens        # tamanhos dos estratos na população (sem olhar a amostra)
  python3 -I aprov_j2_2.py amostra          # sorteia 95 relatórios novos; grava textos com IDs aleatórios e a chave
  python3 -I aprov_j2_2.py ver ID [ID ...]  # visor de leitura (registra o quanto foi encurtado em leitura_log.json)
  python3 -I aprov_j2_2.py selar            # sha256 + hora de rotulos.json (antes de abrir a chave)
  python3 -I aprov_j2_2.py pontua           # só depois de selar: junta rótulos e chave, calcula as taxas

Arquivos em base/aprov_j2_textos_2/:
  <ID>.txt, amostra_ids.txt, chave.json [NÃO abrir antes de selar], populacao.json, rotulos.json, selo.txt,
  leitura_log.json, tabelas.md; e base/aprovacao_j2_2.csv.
"""
import csv
import datetime as dt
import hashlib
import importlib.util
import io
import json
import math
import os
import random
import re
import sqlite3
import sys
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
BASE = os.path.join(V3, "base")
OUT = os.path.join(BASE, "aprov_j2_textos_2")
CSV_1 = os.path.join(BASE, "aprovacao_j2.csv")  # 55 relatórios da primeira rodada (excluídos)
ZIP_ANTIGO = "/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm"
ZIP_NOVO = "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"
SEMENTE = 20261103
CLASSES = ("adversa", "abstencao", "continuidade", "ressalva", "limpo")
csv.field_size_limit(1 << 30)


def plano(n_rel_adversa):
    """(classe, período) -> n. Adversa: todos os relevantes se < 8 (senão 8). J2a = 50: >= 10 abstenção, resto
    continuidade, ~1/3 com dt_refer <= 2015. J2b 15 e limpos 30, também ~1/3 até 2015."""
    na = min(8, n_rel_adversa["ate2015"] + n_rel_adversa["pos2015"])
    a_ate = min(n_rel_adversa["ate2015"], round(na / 3))
    p = {("adversa", "ate2015"): a_ate, ("adversa", "pos2015"): na - a_ate,
         ("abstencao", "ate2015"): 4, ("abstencao", "pos2015"): 6}
    nc = 50 - na - 10
    c_ate = max(0, 17 - a_ate - 4)
    p[("continuidade", "ate2015")] = c_ate
    p[("continuidade", "pos2015")] = nc - c_ate
    p[("ressalva", "ate2015")], p[("ressalva", "pos2015")] = 5, 10
    p[("limpo", "ate2015")], p[("limpo", "pos2015")] = 10, 20
    return p


# ------------------------------------------------------------------------------------------- (copiado de aprov_j2.py)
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


def meses_liquidos():
    cad = ro("cadastro.sqlite")
    ti = cad.execute("SELECT ticker, cd_cvm, valido_de, fim_provavel FROM ticker_intervalo "
                     "WHERE ticker IS NOT NULL AND cd_cvm IS NOT NULL").fetchall()
    por_ticker, raizes = {}, {}
    for tk, cd, de, ate in ti:
        por_ticker.setdefault(tk, []).append((cd, de or "0000", ate or "9999"))
        raizes.setdefault(tk[:4], set()).add(cd)
    pre = ro("precos.sqlite")
    liq = {}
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


def textos(chaves):
    cv = _cvm()
    por_zip = {}
    for k in chaves:
        por_zip.setdefault((k[1].lower(), int(k[2][:4])), set()).add(k)
    res = {}
    for (kind, ano), ks in sorted(por_zip.items()):
        z = zipfile.ZipFile(zip_path(kind, ano))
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


# ------------------------------------------------------------------------------------------------- população
def _primeira_rodada():
    with open(CSV_1, encoding="utf-8") as f:
        r = csv.DictReader(f, delimiter=";")
        return {(int(x["cd_cvm"]), x["doc"], x["dt_refer"], int(x["versao"])) for x in r}


def _candidatos():
    con = ro("fundamentos.sqlite")
    rows = con.execute("SELECT cd_cvm, doc, dt_refer, versao, dt_receb, classe_ampliada, classes_ampliada "
                       "FROM parecer WHERE tem_relatorio = 1 ORDER BY cd_cvm, doc, dt_refer, versao").fetchall()
    liq = meses_liquidos()
    ja = _primeira_rodada()
    cand, pop = {}, {}
    for r in rows:
        if r[5] not in CLASSES:
            continue
        per = "ate2015" if r[2] <= "2015-12-31" else "pos2015"
        rel = relevante(liq, r[0], r[4] or r[2])
        if rel:
            pop[(r[5], per)] = pop.get((r[5], per), 0) + 1
        if tuple(r[:4]) in ja:
            continue
        cand.setdefault((r[5], per), []).append((r, rel))
    return cand, pop


def contagens():
    cand, pop = _candidatos()
    for est in sorted(cand):
        pool = cand[est]
        rel = [r for r, x in pool if x]
        print("%s/%s: candidatos novos %d, relevantes %d (empresas %d; DFP %d, ITR %d); população relevante %d" % (
            est[0], est[1], len(pool), len(rel), len({r[0] for r in rel}), sum(r[1] == "DFP" for r in rel),
            sum(r[1] == "ITR" for r in rel), pop.get(est, 0)))


def amostra():
    if os.path.exists(os.path.join(OUT, "chave.json")):
        sys.exit("chave.json já existe: a amostra é sorteada uma vez só")
    os.makedirs(OUT, exist_ok=True)
    cand, pop = _candidatos()
    nra = {per: sum(1 for _, x in cand.get(("adversa", per), []) if x) for per in ("ate2015", "pos2015")}
    N = plano(nra)
    rng = random.Random(SEMENTE)
    sel, log = [], []
    for cl in CLASSES:
        usados_cd = set()  # no máximo um relatório por empresa dentro do estrato (classe), quando possível
        for per in ("ate2015", "pos2015"):
            n = N[(cl, per)]
            pool = list(cand.get((cl, per), []))
            rng.shuffle(pool)
            alvo = {"DFP": (n + 1) // 2, "ITR": n // 2}
            esc = []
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
            log.append("%s/%s: alvo %d; candidatos novos %d (relevantes %d); sorteados %d (relevantes %d; DFP %d, "
                       "ITR %d; empresas %d)" % (
                           cl, per, n, len(pool), sum(1 for _, x in pool if x), len(esc), sum(1 for e in esc if e[1]),
                           sum(1 for e in esc if e[0][1] == "DFP"), sum(1 for e in esc if e[0][1] == "ITR"),
                           len({e[0][0] for e in esc})))
            for r, rel in esc:
                usados_cd.add(r[0])
                sel.append(((cl, per), r, rel))
    tx = textos({tuple(s[1][:4]) for s in sel})
    cv = _cvm()
    ids, chave, diverg = set(), {}, 0
    for est, r, rel in sel:
        while True:
            i = "S%05d" % rng.randrange(100000)
            if i not in ids:
                ids.add(i)
                break
        den, t = tx.get(tuple(r[:4]), (None, None))
        if t is None:
            sys.exit("texto não encontrado para um sorteado")
        _, cla, _, _, _, clas = cv.classifica_parecer(t)
        diverg += (cla != r[5]) or (clas != r[6])
        with open(os.path.join(OUT, i + ".txt"), "w", encoding="utf-8") as f:
            f.write(t)
        chave[i] = dict(cd_cvm=r[0], denom=den, doc=r[1], dt_refer=r[2], versao=r[3], dt_receb=r[4],
                        estrato="%s/%s" % est, relevante=rel, classe_ampliada=r[5], classes_ampliada=r[6])
    with open(os.path.join(OUT, "chave.json"), "w", encoding="utf-8") as f:
        json.dump(dict(semente=SEMENTE, estratos=log, chave=chave), f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "populacao.json"), "w", encoding="utf-8") as f:
        json.dump({"%s/%s" % k: v for k, v in sorted(pop.items())}, f, indent=1)
    with open(os.path.join(OUT, "amostra_ids.txt"), "w") as f:
        f.write("\n".join(sorted(ids)) + "\n")
    print("\n".join(log))
    print("sorteados: %d; reclassificação do texto extraído diverge da base em %d" % (len(sel), diverg))


# --------------------------------------------------------------------------- visor (copiado de aprov_j2.py + registro)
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


def ver(i, reg):
    cv = _cvm()
    t = open(os.path.join(OUT, i + ".txt"), encoding="utf-8").read()
    fr = [f for f in re.split(r"(?<=[.;:])\s*(?=[A-ZÀ-Ú(])", t) if f.strip()]
    out, omit, n_omit, c_omit, c_trunc = [], 0, 0, 0, 0
    for f in fr:
        n = cv.norm(f)
        drop = any(p in n for p in OMITIR) and not any(m in n for m in MANTER)
        drop = drop or (any(p in n for p in OMITIR_CONT) and "existe incerteza relevante" not in n.replace("se existe incerteza relevante", ""))
        if drop:
            omit += 1
            n_omit += 1
            c_omit += len(f)
        else:
            if omit:
                out.append("   [..%d frases-padrão omitidas..]" % omit)
                omit = 0
            f = f.strip()
            if len(f) > 130 and not any(m in n for m in MANTER + ["opiniao", "conclusao", "base para", "distorc"]):
                c_trunc += len(f) - 90
                f = f[:90] + " [..+%d car.]" % (len(f) - 90)
            out.append(f)
    if omit:
        out.append("   [..%d frases-padrão omitidas..]" % omit)
    reg[i] = dict(car=len(t), frases_omitidas=n_omit, car_omitidos=c_omit, car_truncados=c_trunc)
    print("== %s (%d caracteres)\n%s\n" % (i, len(t), "\n".join(out)))


# --------------------------------------------------------------------------------------------------- selo
def _sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def selar():
    p = os.path.join(OUT, "rotulos.json")
    ids = open(os.path.join(OUT, "amostra_ids.txt")).read().split()
    rot = json.load(open(p, encoding="utf-8"))
    if set(rot) != set(ids):
        sys.exit("rótulos incompletos: faltam %s" % sorted(set(ids) - set(rot)))
    s = "rotulos.json sha256 %s selado em %s\n" % (_sha(p), dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if os.path.exists(os.path.join(OUT, "selo.txt")):
        sys.exit("já selado")
    open(os.path.join(OUT, "selo.txt"), "w").write(s)
    print(s)


# ---------------------------------------------------------------------------------------------------- pontuação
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


def _ponderado(L, pop, estratos, num, rng, sims=20000):
    """Taxa na população relevante: média das taxas por estrato pesadas por N_estrato. Intervalo 90% por simulação
    (p_s ~ Beta(k+1/2, n-k+1/2), Jeffreys, independente por estrato)."""
    ks = []
    for e in estratos:
        sub = [x for x in L if x["k"]["estrato"] == e]
        if sub:
            ks.append((pop.get(e, 0), sum(num(x) for x in sub), len(sub)))
    W = sum(w for w, _, _ in ks)
    pt = sum(w * k / n for w, k, n in ks) / W
    draws = sorted(sum(w * rng.betavariate(k + .5, n - k + .5) for w, k, n in ks) / W for _ in range(sims))
    lo = 0.0 if sum(k for _, k, _ in ks) == 0 else draws[int(.05 * sims)]  # sem erro algum: limite inferior 0
    return "%.1f%% [%.1f; %.1f] (N=%d)" % (100 * pt, 100 * lo, 100 * draws[int(.95 * sims)], W)


def pontua():
    selo = open(os.path.join(OUT, "selo.txt")).read().split()
    if _sha(os.path.join(OUT, "rotulos.json")) != selo[2]:
        sys.exit("rotulos.json mudou depois do selo")
    rot = json.load(open(os.path.join(OUT, "rotulos.json"), encoding="utf-8"))
    ch = json.load(open(os.path.join(OUT, "chave.json"), encoding="utf-8"))["chave"]
    pop = json.load(open(os.path.join(OUT, "populacao.json")))
    if set(rot) != set(ch):
        sys.exit("rótulos incompletos")
    linhas, L = [], []
    nome_res = {("J2a", "limpo"): "falsa eliminação", ("J2a", "J2b"): "troca J2b->J2a (falsa eliminação)",
                ("J2b", "limpo"): "falsa trava", ("J2b", "J2a"): "troca J2a->J2b (eliminação perdida)",
                ("limpo", "J2a"): "eliminação perdida", ("limpo", "J2b"): "trava perdida"}
    for i in sorted(ch):
        k, r = ch[i], rot[i]
        regra = set((k["classes_ampliada"] or "").split(",")) - {""}
        leit = {TIPO[t] for t in "abcd" if r[t]}
        ef_r, ef_l = efeito(regra), efeito(leit)
        res = "acerto" if ef_r == ef_l else nome_res[(ef_r, ef_l)]
        L.append(dict(id=i, k=k, r=r, regra=regra, leit=leit, ef_r=ef_r, ef_l=ef_l, res=res))
        linhas.append([i, k["cd_cvm"], k["denom"], k["doc"], k["dt_refer"], k["versao"], k["estrato"],
                       int(bool(k["relevante"])), k["classe_ampliada"], k["classes_ampliada"] or ""] +
                      sum([[int(bool(r[t])), r[t][1] if r[t] else ""] for t in "abcd"], []) +
                      [r.get("terceiro") or "", int(bool(r.get("ambiguo"))), ef_r, ef_l, res, r.get("nota", "")])
    with open(os.path.join(BASE, "aprovacao_j2_2.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "cd_cvm", "denom", "doc", "dt_refer", "versao", "estrato", "relevante", "classe_ampliada",
                    "classes_ampliada", "lido_adversa", "trecho_adversa", "lido_abstencao", "trecho_abstencao",
                    "lido_ressalva", "trecho_ressalva", "lido_continuidade", "trecho_continuidade", "terceiro",
                    "ambiguo", "efeito_regra", "efeito_leitura", "resultado", "nota"])
        w.writerows(linhas)
    out = []
    p = out.append
    p(open(os.path.join(OUT, "selo.txt")).read().strip())
    p("\n## Amostra\n")
    for s in json.load(open(os.path.join(OUT, "chave.json"), encoding="utf-8"))["estratos"]:
        p("- " + s)
    p("- população relevante por estrato: " + ", ".join("%s %d" % kv for kv in sorted(pop.items())))
    p("\n## Efeito J2 (linhas = regra classes_ampliada, colunas = leitura)\n")
    p("| regra \\ leitura | J2a | J2b | limpo | total |\n|---|---|---|---|---|")
    for a in ["J2a", "J2b", "limpo"]:
        cel = [sum(1 for x in L if x["ef_r"] == a and x["ef_l"] == b) for b in ["J2a", "J2b", "limpo"]]
        p("| %s | %d | %d | %d | %d |" % (a, *cel, sum(cel)))
    ra = [x for x in L if x["ef_r"] == "J2a"]
    la = [x for x in L if x["ef_l"] == "J2a"]
    rb = [x for x in L if x["ef_r"] == "J2b"]
    rl = [x for x in L if x["ef_r"] == "limpo"]
    p("\n- eliminações falsas (regra J2a, leitura não J2a): %s" % wilson(sum(x["ef_l"] != "J2a" for x in ra), len(ra)))
    p("  - leitura limpa: %d; leitura J2b (troca J2b->J2a): %d" % (
        sum(x["ef_l"] == "limpo" for x in ra), sum(x["ef_l"] == "J2b" for x in ra)))
    p("- eliminações perdidas entre as J2a da leitura: %s" % wilson(sum(x["ef_r"] != "J2a" for x in la), len(la)))
    p("- amostra limpa: leitura J2a %s; leitura J2a ou J2b %s" % (
        wilson(sum(x["ef_l"] == "J2a" for x in rl), len(rl)), wilson(sum(x["ef_l"] != "limpo" for x in rl), len(rl))))
    p("- regra J2b: leitura J2a (troca J2a->J2b) %s; leitura limpa (falsa trava) %s" % (
        wilson(sum(x["ef_l"] == "J2a" for x in rb), len(rb)), wilson(sum(x["ef_l"] == "limpo" for x in rb), len(rb))))
    p("- concordância de efeito: %s" % wilson(sum(x["ef_r"] == x["ef_l"] for x in L), len(L)))
    p("\n## Por tipo (toda a amostra)\n\n| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |\n|---|---|---|")
    for t in ["adversa", "abstencao", "continuidade", "ressalva"]:
        rp = [x for x in L if t in x["regra"]]
        lp = [x for x in L if t in x["leit"]]
        p("| %s | %s | %s |" % (t, wilson(sum(t not in x["leit"] for x in rp), len(rp)),
                                 wilson(sum(t not in x["regra"] for x in lp), len(lp))))
    p("\n## Por estrato: efeito igual ao da leitura\n")
    for est in sorted({x["k"]["estrato"] for x in L}):
        sub = [x for x in L if x["k"]["estrato"] == est]
        p("- %s: %s" % (est, wilson(sum(x["ef_r"] == x["ef_l"] for x in sub), len(sub))))
    rng = random.Random(SEMENTE)
    ests_a = ["%s/%s" % (c, e) for c in ("adversa", "abstencao", "continuidade") for e in ("ate2015", "pos2015")]
    ests_b = ["ressalva/ate2015", "ressalva/pos2015"]
    ests_l = ["limpo/ate2015", "limpo/pos2015"]
    p("\n## Ponderado pelos tamanhos dos estratos na população relevante (IC 90% por simulação Beta-Jeffreys)\n")
    p("- eliminações falsas entre as J2a da regra: %s" % _ponderado(L, pop, ests_a, lambda x: x["ef_l"] != "J2a", rng))
    p("- regra J2b com leitura J2a: %s" % _ponderado(L, pop, ests_b, lambda x: x["ef_l"] == "J2a", rng))
    p("- regra limpa com leitura J2a: %s" % _ponderado(L, pop, ests_l, lambda x: x["ef_l"] == "J2a", rng))
    p("- regra limpa com leitura J2a ou J2b: %s" % _ponderado(L, pop, ests_l, lambda x: x["ef_l"] != "limpo", rng))
    # eliminações perdidas na população: J2a da leitura fora da regra J2a / J2a da leitura total (estimados)
    def est_n(ests, f):
        tot = 0.0
        for e in ests:
            sub = [x for x in L if x["k"]["estrato"] == e]
            if sub:
                tot += pop.get(e, 0) * sum(f(x) for x in sub) / len(sub)
        return tot
    ver_a_r = est_n(ests_a, lambda x: x["ef_l"] == "J2a")
    perd = est_n(ests_b + ests_l, lambda x: x["ef_l"] == "J2a")
    p("- eliminações perdidas estimadas na população: %.0f de %.0f J2a lidos estimados = %.1f%%" % (
        perd, ver_a_r + perd, 100 * perd / (ver_a_r + perd) if ver_a_r + perd else 0))
    p("\n## Erros e divergências de tipo\n")
    for x in L:
        if x["ef_r"] != x["ef_l"] or x["regra"] != x["leit"]:
            p("- %s %s %s %s [%s]: regra {%s} / leitura {%s}: %s. Nota: %s" % (
                x["id"], x["k"]["denom"], x["k"]["doc"], x["k"]["dt_refer"], x["k"]["estrato"],
                ",".join(sorted(x["regra"])), ",".join(sorted(x["leit"])), x["res"], x["r"].get("nota", "")))
    p("\n## Continuidade de terceiro (anotada, fora do J2a pela política)\n")
    for x in L:
        if x["r"].get("terceiro"):
            p("- %s %s %s: regra {%s}: %s" % (x["id"], x["k"]["denom"], x["k"]["dt_refer"],
                                              ",".join(sorted(x["regra"])), x["r"]["terceiro"]))
    lg = os.path.join(OUT, "leitura_log.json")
    if os.path.exists(lg):
        reg = json.load(open(lg))
        car = sum(v["car"] for v in reg.values())
        p("\n## Encurtamento na leitura\n\n- %d relatórios, %d caracteres; frases-padrão omitidas %d (%d car., %.1f%%); "
          "frases longas sem termo de modificação truncadas: %d car. (%.1f%%)" % (
              len(reg), car, sum(v["frases_omitidas"] for v in reg.values()), sum(v["car_omitidos"] for v in reg.values()),
              100 * sum(v["car_omitidos"] for v in reg.values()) / car, sum(v["car_truncados"] for v in reg.values()),
              100 * sum(v["car_truncados"] for v in reg.values()) / car))
    txt = "\n".join(out)
    with open(os.path.join(OUT, "tabelas.md"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "ver":
        lg = os.path.join(OUT, "leitura_log.json")
        reg = json.load(open(lg)) if os.path.exists(lg) else {}
        for i in a[1:]:
            ver(i, reg)
        json.dump(reg, open(lg, "w"), indent=0)
    else:
        {"contagens": contagens, "amostra": amostra, "selar": selar, "pontua": pontua}[a[0]]()
