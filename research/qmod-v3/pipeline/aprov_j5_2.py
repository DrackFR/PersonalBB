"""RODADA 2 (cópia de aprov_j5.py, que segue reproduzível para a rodada 1). Mudanças: regra revisada (arrendamento
incluído; categorias ok | misto_principal | positivo_excluido; hashes abaixo), S3 = misto_principal, semente 20261104,
pastas aprov_j5_textos_2 / aprov_j5_chave_2, relatório aprovacao_j5_2.md, documentos da rodada 1 excluídos do sorteio
e empresas fora da rodada 1 preferidas, rótulos J/P/N/A com instruções v2.

Aprovação J5 -- verificação às cegas da regra de "juros pagos" (juros_linha / documento.jp) nos DFC da CVM.

Regra congelada: `regra_juros` de pipeline/cvm_financeiro.py. O arquivo inteiro e o código-fonte da função
(inspect.getsource) têm o SHA-256 gravado abaixo; `amostra`, `selar` e `pontua` recusam rodar se algum mudar.
Este programa NÃO calcula retorno nem desempenho algum. Não copia a regra (nenhuma expressão dela aparece em
arquivo do leitor).

Uso (python3 -I, só biblioteca padrão):
  python3 -I pipeline/aprov_j5_2.py amostra # sorteia, extrai os textos dos zips, grava textos cegos e a chave
  python3 -I pipeline/aprov_j5_2.py selar    # depois que o leitor gravar rotulos.json: sha256 + hora (antes da chave)
  python3 -I pipeline/aprov_j5_2.py pontua   # só depois de selar: lê a chave e grava base/aprovacao_j5.md

Pastas:
  base/aprov_j5_textos_2/ (o leitor vê só isto): <ID>.txt, visor.txt, instrucoes_leitor.md, amostra_ids.txt e,
                          escrito pelo leitor, rotulos.json
  base/aprov_j5_chave_2/  (o leitor NUNCA vê): chave.json, selo.txt (sha256 da chave), selo_regra.txt,
                          selo_rotulos.txt (gerado por `selar`)

População: DFP e ITR, ordem 'ult', dt_refer de 2017-12-31 a 2026-09-30, plano comercial (não banco/seguradora), na
base contábil que o modelo lê (a de fundamentos.documento.basis, que prefere a consolidada; mais a base individual
dos DFP que financeiro_ttm lê em "base ind" para empresas com ITR individual), com DFC, e empresa `incluida` em
PIT.universo(t) no 1º fim de mês t estritamente posterior a dt_receb.

Estratos (disjuntos, por tipo de documento; precedência S3 > S1 > S2 para a sorteio e para os pesos):
  S3: a regra marcou alguma linha como misto_principal (n = 10);
  S1: n_jp > 0 e fora de S3 (n = 25);
  S2: n_jp = 0 ou jp nulo, fora de S3, e dívida bruta (2.01.04 + 2.02.01 do balanço do documento) > 0 (n = 25).
Os tamanhos "nominais" (sobrepostos) também ficam na chave. Um documento por empresa por estrato: sorteia-se
a empresa (uniforme) e depois um de seus documentos; o peso do documento é (empresas do estrato / n) x (documentos
da empresa no estrato), depois calibrado para que a soma dos pesos seja exatamente o nº de documentos do estrato.
"""
import datetime as dt
import hashlib
import importlib.util
import inspect
import io
import json
import math
import os
import random
import re
import sqlite3
import sys
import unicodedata
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
BASE = os.environ.get("J5_BASE", os.path.join(V3, "base"))      # J5_BASE só para testar com dados sintéticos
DIR_TXT = os.path.join(BASE, "aprov_j5_textos_2")
DIR_CHAVE = os.path.join(BASE, "aprov_j5_chave_2")
REGRA_ARQ = os.path.join(AQUI, "cvm_financeiro.py")
SAIDA_MD = os.path.join(BASE, "aprovacao_j5_2.md")
SHA_ARQUIVO = "d0a347409f707d5b7eb6d922886bb7895cf3ae8653b9ac3945c50fc2c96c2cff"   # cvm_financeiro.py inteiro (rodada 2)
SHA_FUNCAO = "4ecb5f90121418bb13691007154039e41dcd67c21c7ffb9a9ab66f4fb5f617ca"     # inspect.getsource(regra_juros)
SEMENTE = 20261104
DT_INI, DT_FIM = "2017-12-31", "2026-09-30"
PLANO = {"S3": 10, "S1": 25, "S2": 25}                           # por tipo de documento
Z90 = 1.6448536269514722
MARCAS_S3 = ("misto_principal",)
ROTULOS = ("J", "P", "N", "A")
DIR_R1_CHAVE = os.path.join(BASE, "aprov_j5_chave")      # chave da rodada 1 (só para excluir seus documentos)
ZIPS = {"antigo": "/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm",
        "novo": "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"}


# ----------------------------------------------------------------------------------------------- utilidades
def sha_arq(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def sha_txt(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def agora():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def carrega_regra():
    """Importa cvm_financeiro.py (sem executar main) depois de conferir os dois SHA-256; devolve o módulo."""
    h1 = sha_arq(REGRA_ARQ)
    if h1 != SHA_ARQUIVO:
        sys.exit("RECUSADO: cvm_financeiro.py mudou (sha256 %s, esperado %s)" % (h1, SHA_ARQUIVO))
    spec = importlib.util.spec_from_file_location("cvm_financeiro_j5", REGRA_ARQ)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    h2 = sha_txt(inspect.getsource(m.regra_juros))
    if h2 != SHA_FUNCAO:
        sys.exit("RECUSADO: regra_juros mudou (sha256 %s, esperado %s)" % (h2, SHA_FUNCAO))
    return m


def confere_selo_regra():
    """Compara os SHA da chave/selo_regra.txt com os atuais (e com as constantes)."""
    carrega_regra()
    p = os.path.join(DIR_CHAVE, "selo_regra.txt")
    if not os.path.exists(p):
        sys.exit("RECUSADO: falta %s" % p)
    t = open(p, encoding="utf-8").read()
    for h in (SHA_ARQUIVO, SHA_FUNCAO):
        if h not in t:
            sys.exit("RECUSADO: selo_regra.txt não traz o sha256 %s" % h)


def ro(nome):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, nome), uri=True)


def wilson(k, n, z=Z90):
    """Intervalo de Wilson (90%) para k/n; k pode ser fracionário (n efetivo)."""
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def pct(x):
    return "n/d" if x is None or (isinstance(x, float) and math.isnan(x)) else "%.1f%%" % (100 * x)


def taxa(k, n):
    """'k/n = p% [lo%-hi%]' (Wilson 90%)."""
    if n == 0:
        return "0/0 = n/d"
    lo, hi = wilson(k, n)
    return "%d/%d = %s [%s-%s]" % (k, n, pct(k / n), pct(lo), pct(hi))


def fmt_mil(v):
    """R$ mil: inteiro quando for inteiro, senão até 3 casas."""
    x = v / 1000.0
    if abs(x - round(x)) < 1e-6:
        return str(int(round(x)))
    return ("%.3f" % x).rstrip("0").rstrip(".")


def sem_acento(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().upper()


def caminho_zip(kind, ano):
    d = ZIPS["antigo"] if ano <= 2012 else ZIPS["novo"]
    return os.path.join(d, "%s_cia_aberta_%d.zip" % (kind.lower(), ano))


# ----------------------------------------------------------------------------------------------- população
def fins_de_mes_t(p, dt_receb, fins):
    """1º fim de mês (último pregão do mês) estritamente posterior a dt_receb; None se não houver."""
    for t in fins:
        if t > dt_receb:
            return t
    return None


def monta_populacao(m, p):
    fund, fin = ro("fundamentos.sqlite"), ro("financeiro.sqlite")
    funil = {}
    cur = fund.execute(
        "SELECT cd_cvm, doc, dt_refer, versao, dt_receb, basis, tipo_plano FROM documento "
        "WHERE doc IN ('DFP','ITR') AND tem_numeros=1 AND basis IS NOT NULL AND dt_refer>=? AND dt_refer<=?",
        (DT_INI, DT_FIM))
    docs = {}
    for cd, doc, dr, ver, rec, basis, plano in cur:
        docs[(cd, doc, dr, basis)] = dict(cd=cd, doc=doc, dt_refer=dr, versao=ver, dt_receb=rec, basis=basis,
                                          plano=plano, base_ind_forcada=False)
    funil["fundamentos.documento (com números, na janela)"] = len(docs)
    # DFP lido na base individual pelo financeiro_ttm ("base ind" nas partes do TTM), mesmo se o documento é consolidado
    plano_de = {(r["cd"], r["doc"], r["dt_refer"]): r["plano"] for r in docs.values()}
    ant = re.compile(r"FY:DFP (\d{4}-\d\d-\d\d) v(\d+) receb (\S+) base ind")
    forcados = {}
    for cd, partes in fund.execute("SELECT DISTINCT cd_cvm, partes FROM ttm WHERE partes LIKE '%base ind%'"):
        for s in json.loads(partes):
            mm = ant.fullmatch(s)
            if mm and DT_INI <= mm.group(1) <= DT_FIM:
                forcados[(cd, "DFP", mm.group(1), "ind")] = (int(mm.group(2)), mm.group(3))
    n_forc = 0
    for k, (ver, rec) in forcados.items():
        if k not in docs and (k[0], k[1], k[2]) in plano_de:
            docs[k] = dict(cd=k[0], doc="DFP", dt_refer=k[2], versao=ver, dt_receb=rec, basis="ind",
                           plano=plano_de[(k[0], k[1], k[2])], base_ind_forcada=True)
            n_forc += 1
    funil["+ DFP lidos em 'base ind' pelo financeiro_ttm"] = n_forc
    docs = {k: v for k, v in docs.items() if v["plano"] == "comercial"}
    funil["plano comercial (sem banco/seguradora)"] = len(docs)
    # linhas e totais da regra
    res = {}
    for r in fin.execute("SELECT cd_cvm,doc,dt_refer,versao,basis,jp,n_jp,tem_dfc,dt_receb,id_doc FROM documento "
                         "WHERE ordem='ult' AND tipo_periodo='acumulado'"):
        res[(r[0], r[1], r[2], r[3], r[4])] = dict(jp=r[5], n_jp=r[6], tem_dfc=r[7], dt_receb_fin=r[8])
    linhas = {}
    for r in fin.execute("SELECT cd_cvm,doc,dt_refer,versao,basis,cd_conta,ds_conta,valor,regra,usada FROM juros_linha "
                         "WHERE ordem='ult' ORDER BY rowid"):
        linhas.setdefault(r[:5], []).append(dict(cd=r[5], ds=r[6], valor=r[7], regra=r[8], usada=r[9]))
    out, sem_fin, sem_dfc = [], 0, 0
    for k, d in sorted(docs.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3])):
        f = res.get((d["cd"], d["doc"], d["dt_refer"], d["versao"], d["basis"]))
        if f is None:
            sem_fin += 1
            continue
        if not f["tem_dfc"]:
            sem_dfc += 1
            continue
        d = dict(d, jp=f["jp"], n_jp=f["n_jp"] or 0, linhas_regra=linhas.get(
            (d["cd"], d["doc"], d["dt_refer"], d["versao"], d["basis"]), []))
        out.append(d)
    funil["sem linha em financeiro.sqlite"] = sem_fin
    funil["sem DFC (tem_dfc=0)"] = sem_dfc
    funil["com DFC"] = len(out)
    # universo no 1º fim de mês depois de dt_receb
    fins = p.fins_de_mes()
    cache, sel, sem_t, fora = {}, [], 0, 0
    for d in out:
        t = fins_de_mes_t(p, d["dt_receb"], fins)
        if t is None:
            sem_t += 1
            continue
        if t not in cache:
            u = p.universo(t, detalhar=False)
            cache[t] = {cd for cd, mb in u.items() if isinstance(cd, int) and mb["incluida"]}
        if d["cd"] not in cache[t]:
            fora += 1
            continue
        d["t_universo"] = t
        sel.append(d)
    funil["sem fim de mês posterior a dt_receb (recebido depois do último pregão)"] = sem_t
    funil["empresa fora do universo (incluida=False) no mês"] = fora
    funil["população final"] = len(sel)
    return sel, funil


def le_balanco(kind, ano, basis):
    """Dívida bruta (2.01.04 + 2.02.01, só as contas-mãe) por (cd_cvm, dt_refer, versao) na coluna ÚLTIMO, em R$."""
    import csv
    zf = zipfile.ZipFile(caminho_zip(kind, ano))
    nome = "%s_cia_aberta_BPP_%s_%d.csv" % (kind.lower(), basis, ano)
    out = {}
    with zf.open(nome) as f:
        for r in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1", newline=""), delimiter=";"):
            if sem_acento(r["ORDEM_EXERC"]) != "ULTIMO" or r["CD_CONTA"] not in ("2.01.04", "2.02.01"):
                continue
            esc = 1000.0 if sem_acento(r["ESCALA_MOEDA"]) == "MIL" else 1.0
            k = (int(r["CD_CVM"]), r["DT_REFER"], int(r["VERSAO"]))
            out[k] = out.get(k, 0.0) + float(r["VL_CONTA"]) * esc
    return out


def estratifica(pop):
    """Marca cada documento (S1/S2/S3 nominais), calcula a dívida dos sem juros e atribui o estrato disjunto."""
    divida, cache = {}, {}
    for d in pop:
        d["marcas"] = sorted({x["regra"] for x in d["linhas_regra"] if not x["usada"] and x["regra"] in MARCAS_S3})
        d["s1"] = d["n_jp"] > 0
        d["s3"] = bool(d["marcas"])
        d["divida_bruta"] = None
        d["s2"] = False
        if not d["s1"]:
            kk = (d["doc"], int(d["dt_refer"][:4]), d["basis"])
            if kk not in cache:
                cache[kk] = le_balanco(*kk)
            dv = cache[kk].get((d["cd"], d["dt_refer"], d["versao"]))
            d["divida_bruta"] = dv
            d["s2"] = dv is not None and dv > 0
        d["estrato"] = "S3" if d["s3"] else ("S1" if d["s1"] else ("S2" if d["s2"] else None))
    return pop


def carrega_r1():
    """Documentos e empresas da rodada 1 (só chaves de identificação; a chave da rodada 1 já foi pontuada)."""
    p = os.path.join(DIR_R1_CHAVE, "chave.json")
    if not os.path.exists(p):
        sys.exit("falta a chave da rodada 1 (%s)" % p)
    K1 = json.load(open(p, encoding="utf-8"))
    docs = {(d["cd_cvm"], d["doc"], d["dt_refer"], d["basis"]) for d in K1["docs"].values()}
    return docs, {d["cd_cvm"] for d in K1["docs"].values()}, set(K1["docs"])


def sorteia(pop, r1_docs, r1_cds):
    """Sorteia por (tipo de documento, estrato), sem os documentos da rodada 1. Empresas fora da rodada 1 primeiro
    (uniformes entre si); só se faltarem entram empresas da rodada 1 (outros documentos delas). Pesos: por subestrato
    (empresas novas / antigas) = (empresas do subestrato / n sorteado nele) x (documentos da empresa no sorteio),
    calibrados para que a soma seja o nº total de documentos do estrato (inclusive os da rodada 1)."""
    amostra, tam = [], {}
    for doc in ("DFP", "ITR"):
        for est in ("S3", "S1", "S2"):
            cheio = [d for d in pop if d["doc"] == doc and d["estrato"] == est]
            pool = [d for d in cheio if (d["cd"], d["doc"], d["dt_refer"], d["basis"]) not in r1_docs]
            por = {}
            for d in pool:
                por.setdefault(d["cd"], []).append(d)
            novos = sorted(cd for cd in por if cd not in r1_cds)
            antigos = sorted(cd for cd in por if cd in r1_cds)
            rng = random.Random("%d|%s|%s" % (SEMENTE, doc, est))
            rng.shuffle(novos)
            rng.shuffle(antigos)
            n = min(PLANO[est], len(novos) + len(antigos))
            nA = min(n, len(novos))
            nB = n - nA
            esc = []
            for cd, sub in [(c, "nova") for c in novos[:nA]] + [(c, "antiga") for c in antigos[:nB]]:
                ds = sorted(por[cd], key=lambda d: (d["dt_refer"], d["basis"]))
                d = rng.choice(ds)
                d["m_empresa"] = len(ds)
                d["sub_empresa"] = sub
                esc.append(d)
            bruto = [(len(novos) / float(nA) if d["sub_empresa"] == "nova" else len(antigos) / float(nB)) * d["m_empresa"]
                     for d in esc]
            fator = len(cheio) / sum(bruto) if bruto else 1.0       # soma dos pesos = nº de documentos do estrato
            for d, b in zip(esc, bruto):
                d["peso_bruto"] = b
                d["peso"] = b * fator
                d["n_estrato"] = n
            amostra.extend(esc)
            tam[(doc, est)] = dict(N_docs=len(cheio), N_empresas=len({d["cd"] for d in cheio}), n_amostra=len(esc),
                                   pedido=PLANO[est], docs_rodada1_excluidos=len(cheio) - len(pool),
                                   N_docs_sorteio=len(pool), empresas_novas=len(novos), empresas_antigas=len(antigos),
                                   n_novas=nA, n_antigas=nB, soma_pesos=round(sum(d["peso"] for d in esc), 4))
    return amostra, tam


# ----------------------------------------------------------------------------------------------- extração
def le_balanco_linhas(kind, ano, basis, alvo):
    """Linhas 2.01.04* e 2.02.01* (ÚLTIMO) do balanço, na ordem do arquivo, para os documentos de `alvo` = {(cd,dr,ver)}."""
    import csv
    zf = zipfile.ZipFile(caminho_zip(kind, ano))
    nome = "%s_cia_aberta_BPP_%s_%d.csv" % (kind.lower(), basis, ano)
    out = {}
    with zf.open(nome) as f:
        for r in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1", newline=""), delimiter=";"):
            c = r["CD_CONTA"]
            if sem_acento(r["ORDEM_EXERC"]) != "ULTIMO" or not (c.startswith("2.01.04") or c.startswith("2.02.01")):
                continue
            k = (int(r["CD_CVM"]), r["DT_REFER"], int(r["VERSAO"]))
            if k not in alvo:
                continue
            esc = 1000.0 if sem_acento(r["ESCALA_MOEDA"]) == "MIL" else 1.0
            out.setdefault(k, []).append((c, r["DS_CONTA"], float(r["VL_CONTA"]) * esc))
    return out


def extrai_textos(m, amostra):
    """Para cada documento amostrado: linhas 6.01*/6.03* (DFC, MI ou MD), 3.06 e 3.06.02 (DRE), 2.01.04*/2.02.01* (BPP).
    Usa m.le / m.periodos do próprio cvm_financeiro.py; confere m.dfc(linhas) com jp/n_jp gravados."""
    grupos = {}
    for d in amostra:
        grupos.setdefault((d["doc"], int(d["dt_refer"][:4]), d["basis"]), []).append(d)
    for (doc, ano, basis), ds in sorted(grupos.items()):
        zf = zipfile.ZipFile(caminho_zip(doc, ano))
        nomes = set(zf.namelist())
        dfc = {}
        for mt in ("MI", "MD"):
            n = "%s_cia_aberta_DFC_%s_%s_%d.csv" % (doc.lower(), mt, basis, ano)
            if n in nomes:
                dfc.update(m.le(zf, n, ("6.01", "6.03")))
        n = "%s_cia_aberta_DRE_%s_%d.csv" % (doc.lower(), basis, ano)
        dre = m.le(zf, n, ("3.06",)) if n in nomes else {}
        bpp = le_balanco_linhas(doc, ano, basis, {(d["cd"], d["dt_refer"], d["versao"]) for d in ds})
        for d in ds:
            k = (d["cd"], d["dt_refer"], d["versao"], "ult")
            por = dfc.get(k)
            if not por:
                sys.exit("sem DFC nos zips para %s" % (k,))
            acum = [pr for tp, pr in m.periodos(doc, por) if tp == "acumulado"]
            if len(acum) != 1:
                sys.exit("período acumulado ambíguo em %s: %s" % (k, acum))
            L = por[acum[0]]
            d["periodo_dfc"] = list(acum[0])
            d["texto_dfc"] = [(c, v[0], v[2]) for c, v in L.items()]
            chk, _ = m.dfc(L)
            jp_db = d["jp"] or 0.0
            jp_re = chk.get("jp") or 0.0
            if int(chk.get("n_jp") or 0) != d["n_jp"] or abs(jp_re - jp_db) > 1e-6 * max(1.0, abs(jp_db)):
                sys.exit("extração não reproduz jp/n_jp gravado em %s: %s/%s vs %s/%s"
                         % (k, chk.get("jp"), chk.get("n_jp"), d["jp"], d["n_jp"]))
            pd = dre.get(k)
            d["texto_dre"] = []
            if pd:
                ap = [pr for tp, pr in m.periodos(doc, pd) if tp == "acumulado"]
                if len(ap) == 1:
                    d["texto_dre"] = [(c, v[0], v[2]) for c, v in pd[ap[0]].items() if c in ("3.06", "3.06.02")]
            d["texto_bpp"] = bpp.get((d["cd"], d["dt_refer"], d["versao"]), [])


# ----------------------------------------------------------------------------------------------- textos cegos
def limpa(s):
    return re.sub(r"\s+", " ", str(s).replace("|", "/")).strip()


def linha(c, ds, v):
    return "%s | %s | %s" % (c, limpa(ds), fmt_mil(v))


def texto_doc(ID, d):
    L = ["ID: %s" % ID, "DOCUMENTO: %s" % d["doc"], "DATA DE REFERÊNCIA: %s" % d["dt_refer"],
         "Valores em R$ mil, com o sinal do arquivo (saída de caixa = negativo). No ITR, o DFC é o acumulado do ano.",
         "", "[CONTEXTO: RESULTADO FINANCEIRO (DRE) -- não rotular]"]
    L += [linha(*x) for x in d["texto_dre"]] or ["(sem linhas)"]
    L += ["", "[CONTEXTO: EMPRÉSTIMOS E FINANCIAMENTOS (BALANÇO, saldo na data) -- não rotular]"]
    L += [linha(*x) for x in d["texto_bpp"]] or ["(sem linhas)"]
    L += ["", "[DFC: LINHAS 6.01 E 6.03 -- ROTULAR TODAS]"]
    L += [linha(*x) for x in d["texto_dfc"]]
    return "\n".join(L) + "\n"


def parse_texto(path):
    """Lê um <ID>.txt: devolve {'doc', 'dt_refer', 'dfc': [(cd, ds, valor_mil)]} (seção DFC)."""
    out = {"dfc": []}
    sec = None
    for ln in open(path, encoding="utf-8").read().split("\n"):
        if ln.startswith("DOCUMENTO: "):
            out["doc"] = ln[11:].strip()
        elif ln.startswith("DATA DE REFERÊNCIA: "):
            out["dt_refer"] = ln[20:].strip()
        elif ln.startswith("["):
            sec = "dfc" if ln.startswith("[DFC") else "ctx"
        elif sec == "dfc" and " | " in ln:
            c, resto = ln.split(" | ", 1)
            ds, v = resto.rsplit(" | ", 1)
            out["dfc"].append((c.strip(), ds, float(v)))
    return out


INSTRUCOES = """# Instruções ao leitor (v2) -- rotulagem às cegas de linhas do DFC

Você vai ler textos curtos de demonstrações de fluxo de caixa (DFC) de companhias abertas brasileiras e **rotular
cada linha** dos grupos 6.01 (atividades operacionais) e 6.03 (atividades de financiamento). O objetivo é saber, para
cada documento, **quanto a companhia pagou em caixa de juros da dívida**, segundo a definição abaixo. Rotule contra a
**definição**, não contra o que você imagina que algum programa faria.

## Definição: "juros pagos do J5"
**Juros pagos do J5** = juros pagos **em caixa** sobre empréstimos, financiamentos, debêntures, bonds, CRI/CCB/notas
(promissórias, comerciais etc.) e passivos de arrendamento (IFRS 16), **incluindo as linhas que reúnem esses juros com
variação monetária ou cambial, comissões, taxas ou encargos da mesma dívida**. Vale em 6.01 ou em 6.03, em qualquer
nível de detalhe.

## O que você tem e o que não deve fazer
- Leia só os arquivos desta pasta: `visor.txt` (todos os documentos, em ordem de ID) ou os `<ID>.txt` (um por documento).
- Não abra outros arquivos do projeto, não consulte a internet, não tente descobrir qual é a companhia, não leia código
  nem relatórios do pipeline e **nunca** abra a pasta `aprov_j5_chave_2/` nem a `aprov_j5_chave/`. Rotule só pelo texto.
- Não edite os textos. Grave apenas `rotulos.json` nesta pasta (formato abaixo). Rotule cada documento por si; não tente
  adivinhar o desenho da amostra.

## Cada texto traz
1. Tipo do documento (DFP = anual, ITR = trimestral) e data de referência. No ITR o DFC é o acumulado do ano até a data.
2. `[CONTEXTO]` resultado financeiro (3.06 e 3.06.02 da DRE) e empréstimos/financiamentos do balanço (2.01.04, 2.02.01 e
   filhas): **só para você entender a empresa; não são para rotular.**
3. `[DFC: LINHAS 6.01 E 6.03 -- ROTULAR TODAS]`: uma linha por conta, na ordem original, no formato
   `código | descrição | valor`. Valores em R$ mil, com o sinal do arquivo (pagamento = negativo).

## Rótulos (todas as linhas do DFC, sem exceção)
- **J** -- está na definição acima: pagamento em caixa de juros da dívida (inclusive de arrendamento), ainda que a linha
  traga junto variação monetária/cambial, comissões, taxas ou encargos **da mesma dívida**. Uma linha chamada só
  "Juros pagos" ou "Juros líquidos pagos" (e variantes simples) **conta como J**, a menos que o texto mostre que é outra coisa.
- **P** -- a linha **reúne juros com principal** (ex.: "pagamento de empréstimos, principal e juros", "amortização e
  juros"). Por definição fica **fora** do J5: não é J.
- **N** -- **não** é pagamento de juros da dívida: totais e subtotais, lucro e ajustes, variações de ativos e passivos,
  principal/amortização/captação isolados, dividendos e **juros sobre capital próprio (JCP)**, juros **recebidos**,
  juros e encargos **apropriados/provisionados** ou "a pagar" (despesa sem caixa, normalmente nos ajustes ao lucro),
  juros de **parcelamento de tributos**, juros a **fornecedores**, juros ou atualização de **aquisições** de empresas/
  ativos, imposto pago etc.
- **A** -- **realmente indecidível** com o texto que há. Use com parcimônia: se a definição resolve (por exemplo,
  "Juros pagos" simples), não use A. Explique no motivo o que faltou saber.

Regras de bom senso:
- Rotule cada linha pelo que ela diz, olhando também o código (uma filha lê-se à luz da mãe).
- Se uma linha J tem filhas que apenas a detalham, rotule a mãe e as filhas conforme o que cada uma é (as filhas de juros
  também J). **Não some duas vezes** no total (item abaixo).
- O contexto (dívida no balanço, 3.06.02) serve só para calibrar; um documento com dívida e sem nenhuma linha J pode ter
  juros dentro de uma linha P ou em outro grupo do DFC que não aparece aqui; descreva isso em `notes`.
- **Todo J, P ou A precisa de um motivo de uma linha** (em `motivos`).

## Total do documento
`total` = soma dos valores das linhas **J**, em R$ mil, **como número positivo** (soma dos valores absolutos), contando
cada pagamento uma vez (se mãe e filhas são J, conte só a mãe). Se não houver linha J, `total` = 0.

## Anotações (`notes`, texto livre; "" se nada)
Registre quando visível: juros **capitalizados**, juros de **arrendamento** (IFRS 16) incluídos ou separados, valor
positivo em linha de juros, dívida no balanço sem juros no DFC, qualquer dúvida relevante sobre o total.

## Formato de `rotulos.json`
Um objeto JSON com uma chave por ID (todos os IDs de `amostra_ids.txt`):

```json
{
  "a1b2c": {
    "lines":   {"6.01": "N", "6.01.01": "N", "6.01.02.05": "J", "6.03.02": "P"},
    "motivos": {"6.01.02.05": "juros pagos de empréstimos e debêntures, em caixa",
                "6.03.02": "pagamento de principal e juros numa linha só"},
    "total": 1234,
    "notes": ""
  }
}
```
- `lines` tem **todas** as contas do bloco DFC do documento (cada código uma vez) com um de `J`, `P`, `N`, `A`.
- `motivos` tem uma entrada para cada código rotulado J, P ou A.
- `total` é número (R$ mil, >= 0). `notes` é texto.
Quando terminar, avise que o arquivo está pronto; **não** rode nenhum programa.
"""


def grava_textos(amostra, ids):
    os.makedirs(DIR_TXT, exist_ok=True)
    visor = []
    for ID in sorted(ids):
        t = texto_doc(ID, ids[ID])
        open(os.path.join(DIR_TXT, ID + ".txt"), "w", encoding="utf-8").write(t)
        visor.append("################################ %s ################################\n%s" % (ID, t))
    open(os.path.join(DIR_TXT, "visor.txt"), "w", encoding="utf-8").write("\n".join(visor))
    open(os.path.join(DIR_TXT, "amostra_ids.txt"), "w", encoding="utf-8").write("\n".join(sorted(ids)) + "\n")
    open(os.path.join(DIR_TXT, "instrucoes_leitor.md"), "w", encoding="utf-8").write(INSTRUCOES)


def cmd_amostra(args):
    if os.path.exists(os.path.join(DIR_CHAVE, "chave.json")) and "--refazer" not in args:
        sys.exit("já existe chave.json: não refaço a amostra (use --refazer só antes de qualquer leitura)")
    sys.path.insert(0, AQUI)
    m = carrega_regra()
    import pit
    p = pit.PIT()
    pop, funil = monta_populacao(m, p)
    pop = estratifica(pop)
    nominal = {}
    for doc in ("DFP", "ITR"):
        ds = [d for d in pop if d["doc"] == doc]
        for nome, f in (("S1_nominal", lambda d: d["s1"]), ("S2_nominal", lambda d: d["s2"]),
                        ("S3_nominal", lambda d: d["s3"])):
            sel = [d for d in ds if f(d)]
            nominal["%s|%s" % (doc, nome)] = dict(N_docs=len(sel), N_empresas=len({d["cd"] for d in sel}))
        nominal["%s|sobreposicao_S1_S3" % doc] = sum(1 for d in ds if d["s1"] and d["s3"])
        nominal["%s|sobreposicao_S2_S3" % doc] = sum(1 for d in ds if d["s2"] and d["s3"])
        nominal["%s|fora_de_todos(n_jp=0, sem divida bruta)" % doc] = sum(1 for d in ds if d["estrato"] is None)
        nominal["%s|populacao" % doc] = dict(N_docs=len(ds), N_empresas=len({d["cd"] for d in ds}))
    r1_docs, r1_cds, r1_ids = carrega_r1()
    amostra, tam = sorteia(pop, r1_docs, r1_cds)
    extrai_textos(m, amostra)
    rng = random.Random("%d|ids" % SEMENTE)
    rng.shuffle(amostra)
    ids, usados = {}, set(r1_ids)
    for d in amostra:
        while True:
            ID = "%05x" % rng.getrandbits(20)
            if ID not in usados:
                usados.add(ID)
                break
        ids[ID] = d
    grava_textos(amostra, ids)
    chave = dict(
        gerado_em=agora(), semente=SEMENTE, sha_arquivo=SHA_ARQUIVO, sha_funcao=SHA_FUNCAO,
        regra="regra_juros (cvm_financeiro.py); financeiro.sqlite gerado em %s" % ro("financeiro.sqlite").execute(
            "SELECT v FROM meta WHERE k='gerado_em'").fetchone()[0],
        plano_amostra=PLANO, janela=[DT_INI, DT_FIM], funil=funil, nominal=nominal,
        estratos={"%s|%s" % k: v for k, v in tam.items()},
        docs={ID: dict(cd_cvm=d["cd"], doc=d["doc"], dt_refer=d["dt_refer"], versao=d["versao"], basis=d["basis"],
                       dt_receb=d["dt_receb"], t_universo=d["t_universo"], base_ind_forcada=d["base_ind_forcada"],
                       estrato=d["estrato"], s1=d["s1"], s2=d["s2"], s3=d["s3"], marcas=d["marcas"],
                       n_jp=d["n_jp"], jp=d["jp"], divida_bruta=d["divida_bruta"], peso=d["peso"],
                       peso_bruto=d["peso_bruto"],
                       m_empresa=d["m_empresa"], sub_empresa=d["sub_empresa"], n_estrato=d["n_estrato"], periodo_dfc=d["periodo_dfc"],
                       regra_linhas=d["linhas_regra"],
                       linhas_texto=[dict(cd=c, ds=limpa(s), v=v / 1000.0) for c, s, v in d["texto_dfc"]])
              for ID, d in sorted(ids.items())})
    os.makedirs(DIR_CHAVE, exist_ok=True)
    txt = json.dumps(chave, ensure_ascii=False, indent=1, sort_keys=True)
    open(os.path.join(DIR_CHAVE, "chave.json"), "w", encoding="utf-8").write(txt)
    open(os.path.join(DIR_CHAVE, "selo.txt"), "w", encoding="utf-8").write(
        "%s  chave.json  %s\n" % (sha_txt(txt), chave["gerado_em"]))
    open(os.path.join(DIR_CHAVE, "selo_regra.txt"), "w", encoding="utf-8").write(
        "cvm_financeiro.py (arquivo inteiro)  sha256 %s\nregra_juros (inspect.getsource)  sha256 %s\ngerado_em %s\n"
        % (SHA_ARQUIVO, SHA_FUNCAO, chave["gerado_em"]))
    print("amostra: %d documentos" % len(ids))
    for k, v in sorted(tam.items()):
        print(" ", k, v)


# ----------------------------------------------------------------------------------------------- selar
def valida_rotulos(R):
    """Confere rotulos.json só contra os textos (nunca abre a chave). Devolve lista de erros."""
    erros = []
    ids = [x.strip() for x in open(os.path.join(DIR_TXT, "amostra_ids.txt"), encoding="utf-8") if x.strip()]
    for ID in ids:
        if ID not in R:
            erros.append("%s: sem rótulos" % ID)
            continue
        r = R[ID]
        T = parse_texto(os.path.join(DIR_TXT, ID + ".txt"))
        codigos = [c for c, _, _ in T["dfc"]]
        lines, mot = r.get("lines"), r.get("motivos", {})
        if not isinstance(lines, dict):
            erros.append("%s: 'lines' ausente" % ID)
            continue
        for c in codigos:
            if lines.get(c) not in ROTULOS:
                erros.append("%s: linha %s sem rótulo válido (%r)" % (ID, c, lines.get(c)))
            elif lines[c] in ("J", "P", "A") and not str(mot.get(c, "")).strip():
                erros.append("%s: linha %s (%s) sem motivo" % (ID, c, lines[c]))
        for c in lines:
            if c not in codigos:
                erros.append("%s: rótulo para código inexistente %s" % (ID, c))
        if not isinstance(r.get("total"), (int, float)) or isinstance(r.get("total"), bool) or r["total"] < 0:
            erros.append("%s: 'total' inválido (%r)" % (ID, r.get("total")))
        if not isinstance(r.get("notes", ""), str):
            erros.append("%s: 'notes' deve ser texto" % ID)
    for ID in R:
        if ID not in ids:
            erros.append("%s: ID fora da amostra" % ID)
    return erros


def cmd_selar(args):
    carrega_regra()
    p = os.path.join(DIR_TXT, "rotulos.json")
    if not os.path.exists(p):
        sys.exit("falta %s" % p)
    sp = os.path.join(DIR_CHAVE, "selo_rotulos.txt")
    if os.path.exists(sp):
        sys.exit("já selado: %s (não re-selo)" % open(sp).read().strip())
    R = json.load(open(p, encoding="utf-8"))
    erros = valida_rotulos(R)
    if erros:
        print("rotulos.json inválido (%d problemas); corrija antes de selar:" % len(erros))
        for e in erros[:60]:
            print("  ", e)
        sys.exit(1)
    open(sp, "w", encoding="utf-8").write("%s  rotulos.json  selado_em %s\n" % (sha_arq(p), agora()))
    print("selado:", open(sp).read().strip())


# ----------------------------------------------------------------------------------------------- pontua
def ancestrais(c):
    p = c.split(".")
    return [".".join(p[:i]) for i in range(len(p) - 1, 0, -1)]


class Linha:
    pass


def prepara(K, R):
    """Junta chave e rótulos: lista de documentos e de linhas (com 'subordinada' = descendente de linha J)."""
    docs, lins = [], []
    for ID, d in sorted(K["docs"].items()):
        r = R[ID]
        lab = r["lines"]
        rg = {x["cd"]: x for x in d["regra_linhas"]}
        jset = {c for c, v in lab.items() if v == "J"}
        D = dict(ID=ID, cd=d["cd_cvm"], doc=d["doc"], dt_refer=d["dt_refer"], estrato=d["estrato"], peso=d["peso"],
                 n_jp=d["n_jp"], jp_mil=(d["jp"] or 0.0) / 1000.0, jp_nulo=d["jp"] is None, notes=r.get("notes", ""),
                 total=float(r["total"]), s1=d["s1"], s2=d["s2"], s3=d["s3"], marcas=d["marcas"], linhas=[])
        soma = 0.0
        for x in d["linhas_texto"]:
            c = x["cd"]
            L = Linha()
            L.ID, L.cd, L.doc, L.cd_cvm = ID, c, d["doc"], d["cd_cvm"]
            L.ds, L.v = x["ds"], x["v"]
            L.rot = lab[c]
            L.motivo = r.get("motivos", {}).get(c, "")
            y = rg.get(c)
            L.usada = bool(y and y["usada"])
            L.regra = "usada" if L.usada else (y["regra"] if y else "nao_candidata")
            L.sub = any(a in jset for a in ancestrais(c))
            D["linhas"].append(L)
            lins.append(L)
            if L.rot == "J" and not L.sub:
                soma += abs(L.v)
        D["soma_J"] = soma
        D["leitor_acha_J"] = any(L.rot == "J" for L in D["linhas"])
        D["regra_acha"] = d["n_jp"] > 0 and d["jp"] is not None
        docs.append(D)
    return docs, lins


def fv(v):
    return "0" if v == 0 else "%g" % v


def dif_rel(r, x):
    if x == 0:
        return 0.0 if r == 0 else float("inf")
    return abs(r - x) / x


def classe_j5(D):
    r, x = D["jp_mil"], D["total"]
    if x == 0 and r == 0:
        return "ambos_zero"
    if not D["regra_acha"] and x > 0:
        return "aparece"          # regra sem juros, leitor com: a cobertura passa de indefinida/infinita a finita
    if D["regra_acha"] and x == 0:
        return "some"             # regra com juros, leitor sem
    e = dif_rel(r, x)
    if e <= 0.05:
        return "igual_5"
    if e <= 0.20:
        return "moderada_5_20"
    return "material_20"


def n_eff_wilson(pesos, flags):
    """Estimativa ponderada p = sum(w x)/sum(w), com n efetivo de Kish para o intervalo de Wilson."""
    sw = sum(pesos)
    if sw <= 0:
        return None
    p = sum(w for w, f in zip(pesos, flags) if f) / sw
    ne = sw * sw / sum(w * w for w in pesos)
    lo, hi = wilson(p * ne, ne)
    return p, lo, hi, ne


def fmt_pond(pesos, flags):
    r = n_eff_wilson(pesos, flags)
    if r is None:
        return "n/d"
    p, lo, hi, ne = r
    return "%s [%s-%s] (n efetivo %.1f; população est. %.0f)" % (pct(p), pct(lo), pct(hi), ne, sum(pesos))


def contagem(lins_den, lins_ev):
    """Devolve (k_linhas, n_linhas, k_docs, n_docs, k_emp, n_emp) para as linhas do denominador e o subconjunto-evento."""
    ev = set(id(x) for x in lins_ev)
    k = [x for x in lins_den if id(x) in ev]
    return (len(k), len(lins_den), len({x.ID for x in k}), len({x.ID for x in lins_den}),
            len({x.cd_cvm for x in k}), len({x.cd_cvm for x in lins_den}))


def linha_taxa(nome, lins_den, f_ev):
    ev = [x for x in lins_den if f_ev(x)]
    kl, nl, kd, nd, kc, nc = contagem(lins_den, ev)
    return "| %s | %s | %s | %s |" % (nome, taxa(kl, nl), taxa(kd, nd), taxa(kc, nc))


def md_grupo(nome, docs, lins, K, R):
    O = []
    A = O.append
    A("## %s" % nome)
    A("")
    A("Documentos: %d; empresas: %d; linhas rotuladas: %d (das quais %d são filhas de uma linha J e ficam fora das "
      "taxas de linha)." % (len(docs), len({d['cd'] for d in docs}), len(lins), sum(1 for x in lins if x.sub)))
    A("")
    base = [x for x in lins if not x.sub]
    # matriz
    A("### Linhas: regra x leitor")
    A("")
    cab = ["usada", "misto_principal", "positivo_excluido", "nao_candidata"]
    A("| Regra \\ Leitor | J | P | A | N | total |")
    A("|---|---|---|---|---|---|")
    for rg in cab:
        sel = [x for x in base if x.regra == rg]
        A("| %s | %s | %d |" % (rg, " | ".join(str(sum(1 for x in sel if x.rot == r)) for r in ("J", "P", "A", "N")), len(sel)))
    A("| total | %s | %d |" % (" | ".join(str(sum(1 for x in base if x.rot == r)) for r in ("J", "P", "A", "N")), len(base)))
    A("")
    A("Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:")
    A("")
    A("| Taxa | linhas | documentos | empresas |")
    A("|---|---|---|---|")
    usadas = [x for x in base if x.usada]
    A(linha_taxa("Precisão: linha usada pela regra que o leitor rotulou J", usadas, lambda x: x.rot == "J"))
    A(linha_taxa("Linha usada pela regra que o leitor rotulou P", usadas, lambda x: x.rot == "P"))
    A(linha_taxa("Linha usada pela regra que o leitor rotulou A", usadas, lambda x: x.rot == "A"))
    A(linha_taxa("Linha usada pela regra que o leitor rotulou N", usadas, lambda x: x.rot == "N"))
    leitorJ = [x for x in base if x.rot == "J"]
    A(linha_taxa("Cobertura: linha J do leitor que a regra usou", leitorJ, lambda x: x.usada))
    A(linha_taxa("Linha J do leitor que a regra marcou misto_principal", leitorJ,
                 lambda x: x.regra in MARCAS_S3))
    A(linha_taxa("Linha J do leitor que a regra marcou positivo_excluido", leitorJ, lambda x: x.regra == "positivo_excluido"))
    A(linha_taxa("Linha J do leitor que a regra nem examinou", leitorJ, lambda x: x.regra == "nao_candidata"))
    marc = [x for x in base if x.regra in MARCAS_S3]
    A(linha_taxa("Linha marcada pela regra (misto_principal) que o leitor rotulou J", marc, lambda x: x.rot == "J"))
    A(linha_taxa("Linha marcada pela regra (misto_principal) que o leitor rotulou P", marc, lambda x: x.rot == "P"))
    A(linha_taxa("Linha marcada pela regra (misto_principal) que o leitor rotulou N", marc, lambda x: x.rot == "N"))
    A(linha_taxa("Linha marcada pela regra (misto_principal) que o leitor rotulou A", marc, lambda x: x.rot == "A"))
    A("")
    # documentos
    A("### Documentos: jp da regra x total do leitor")
    A("")
    n = len(docs)
    both0 = [d for d in docs if d["total"] == 0 and d["jp_mil"] == 0]
    nz = [d for d in docs if not (d["total"] == 0 and d["jp_mil"] == 0)]
    nz_ids = {d["ID"] for d in nz}
    w5 = [d for d in docs if dif_rel(d["jp_mil"], d["total"]) <= 0.05]
    w20 = [d for d in docs if dif_rel(d["jp_mil"], d["total"]) <= 0.20]
    A("| Medida | documentos | empresas |")
    A("|---|---|---|")

    def lin(nm, ev, den):
        A("| %s | %s | %s |" % (nm, taxa(len(ev), len(den)), taxa(len({d['cd'] for d in ev}), len({d['cd'] for d in den}))))
    lin("Dentro de ±5% do total do leitor (inclui ambos zero)", w5, docs)
    lin("Dentro de ±20% (inclui ambos zero)", w20, docs)
    lin("Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0)", [d for d in w5 if d["ID"] in nz_ids], nz)
    lin("Dentro de ±20%, só documentos com algum valor", [d for d in w20 if d["ID"] in nz_ids], nz)
    nada = [d for d in docs if not d["regra_acha"]]
    lin("Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra)",
        [d for d in nada if d["total"] > 0], nada)
    achou = [d for d in docs if d["regra_acha"]]
    lin("Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra)",
        [d for d in achou if d["total"] == 0], achou)
    lin("Leitor com J e regra sem juros (sobre os docs com J do leitor)",
        [d for d in docs if d["total"] > 0 and not d["regra_acha"]], [d for d in docs if d["total"] > 0])
    A("")
    A("Por estrato da amostra (sem ponderar):")
    A("")
    A("| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |")
    A("|---|---|---|---|---|---|")
    for e in ("S1", "S2", "S3"):
        ds = [d for d in docs if d["estrato"] == e]
        if not ds:
            continue
        A("| %s | %d | %s | %s | %d | %d |" % (
            e, len(ds), taxa(sum(1 for d in ds if dif_rel(d["jp_mil"], d["total"]) <= 0.05), len(ds)),
            taxa(sum(1 for d in ds if dif_rel(d["jp_mil"], d["total"]) <= 0.20), len(ds)),
            sum(1 for d in ds if not d["regra_acha"] and d["total"] > 0),
            sum(1 for d in ds if d["regra_acha"] and d["total"] == 0)))
    A("")
    # ponderado
    A("### Versão ponderada pela população (pesos = tamanho do estrato / amostra)")
    A("")
    pesos = [d["peso"] for d in docs]
    A("Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.")
    A("")
    A("| Medida | estimativa ponderada |")
    A("|---|---|")
    A("| Dentro de ±5%% | %s |" % fmt_pond(pesos, [dif_rel(d["jp_mil"], d["total"]) <= 0.05 for d in docs]))
    A("| Dentro de ±20%% | %s |" % fmt_pond(pesos, [dif_rel(d["jp_mil"], d["total"]) <= 0.20 for d in docs]))
    A("| Regra sem juros e leitor com J (sobre todos os docs) | %s |" % fmt_pond(
        pesos, [(not d["regra_acha"]) and d["total"] > 0 for d in docs]))
    A("| Regra achou linhas e leitor sem J (sobre todos os docs) | %s |" % fmt_pond(
        pesos, [d["regra_acha"] and d["total"] == 0 for d in docs]))
    nd = [d for d in docs if not d["regra_acha"]]
    A("| Falso 'ausente' entre os docs sem juros na regra | %s |" % fmt_pond(
        [d["peso"] for d in nd], [d["total"] > 0 for d in nd]))
    ad = [d for d in docs if d["regra_acha"]]
    A("| Leitor sem J entre os docs com juros na regra | %s |" % fmt_pond(
        [d["peso"] for d in ad], [d["total"] == 0 for d in ad]))
    A("")
    # J5
    A("### Efeito no insumo de cobertura do J5 (juros pagos do documento)")
    A("")
    A("Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com "
      "(cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício "
      "anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.")
    A("")
    cl = {d["ID"]: classe_j5(d) for d in docs}
    nomes = [("ambos_zero", "ambos zero"), ("igual_5", "igual (±5%)"), ("moderada_5_20", "moderada (5-20%)"),
             ("material_20", "material (>20%)"), ("aparece", "material: regra sem juros, leitor com"),
             ("some", "material: regra com juros, leitor sem")]
    A("| Classe | documentos | ponderado |")
    A("|---|---|---|")
    for k, nm in nomes:
        A("| %s | %s | %s |" % (nm, taxa(sum(1 for d in docs if cl[d["ID"]] == k), n),
                                fmt_pond(pesos, [cl[d["ID"]] == k for d in docs])))
    mat = lambda d: cl[d["ID"]] in ("material_20", "aparece", "some")
    A("| **material (soma das três últimas)** | %s | %s |" % (taxa(sum(1 for d in docs if mat(d)), n),
                                                              fmt_pond(pesos, [mat(d) for d in docs])))
    sub = [d for d in docs if mat(d) and d["jp_mil"] < d["total"]]
    A("")
    A("Entre os materiais, a regra subestima os juros (cobertura superestimada) em %d de %d documentos."
      % (len(sub), sum(1 for d in docs if mat(d))))
    A("")
    return O


def cmd_pontua(args):
    confere_selo_regra()
    sr, sk = os.path.join(DIR_CHAVE, "selo_rotulos.txt"), os.path.join(DIR_CHAVE, "selo.txt")
    pr, pk = os.path.join(DIR_TXT, "rotulos.json"), os.path.join(DIR_CHAVE, "chave.json")
    if not os.path.exists(sr):
        sys.exit("RECUSADO: rótulos não selados (rode `selar` antes; a chave só é aberta depois)")
    if not os.path.exists(pr):
        sys.exit("RECUSADO: falta rotulos.json")
    selo = open(sr, encoding="utf-8").read().split()
    if selo[0] != sha_arq(pr):
        sys.exit("RECUSADO: rotulos.json mudou depois de selado")
    # só agora a chave é aberta
    ktxt = open(pk, encoding="utf-8").read()
    if open(sk, encoding="utf-8").read().split()[0] != sha_txt(ktxt):
        sys.exit("RECUSADO: chave.json não confere com selo.txt")
    K = json.loads(ktxt)
    if K["sha_arquivo"] != SHA_ARQUIVO or K["sha_funcao"] != SHA_FUNCAO:
        sys.exit("RECUSADO: a chave foi gerada com outra regra")
    R = json.load(open(pr, encoding="utf-8"))
    faltam = [i for i in K["docs"] if i not in R]
    if faltam:
        sys.exit("RECUSADO: sem rótulos para %s" % faltam[:5])
    docs, lins = prepara(K, R)
    O = []
    A = O.append
    A("# Aprovação J5, rodada 2: juros pagos nos DFC, leitura às cegas")
    A("")
    A("Gerado em %s. Regra congelada: `cvm_financeiro.py` sha256 `%s`; `regra_juros` sha256 `%s`. Rótulos selados: `%s`."
      % (agora(), SHA_ARQUIVO, SHA_FUNCAO, " ".join(selo)))
    A("Nada aqui calcula retorno. Intervalos: Wilson 90%. Valores em R$ mil.")
    A("")
    A("## Amostra e populações")
    A("")
    A("Estratos disjuntos (S3 antes de S1 antes de S2). N = documentos do estrato na população do modelo; "
      "empresas = empresas distintas; a amostra tem uma empresa por estrato.")
    A("")
    A("| Documento | Estrato | N docs | N empresas | n amostra | soma dos pesos |")
    A("|---|---|---|---|---|---|")
    for k, v in sorted(K["estratos"].items()):
        a, b = k.split("|")
        A("| %s | %s | %d | %d | %d | %.1f |" % (a, b, v["N_docs"], v["N_empresas"], v["n_amostra"], v["soma_pesos"]))
    A("")
    A("Tamanhos nominais (sobrepostos) e funil da população: ver `aprov_j5_chave_2/chave.json` (`nominal`, `funil`).")
    A("")
    for nome, f in (("DFP", lambda d: d["doc"] == "DFP"), ("ITR", lambda d: d["doc"] == "ITR"), ("DFP + ITR", lambda d: True)):
        ds = [d for d in docs if f(d)]
        ids = {d["ID"] for d in ds}
        O.extend(md_grupo(nome, ds, [x for x in lins if x.ID in ids], K, R))
    # divergências
    A("## Divergências linha a linha")
    A("")
    A("Linhas fora das filhas de J. Tipos: **regra usou, leitor não J**; **leitor J, regra não usou**; "
      "**leitor P ou A** (listadas à parte).")
    A("")
    A("| ID | Doc | Data | Código | Descrição | Valor | Regra | Leitor | Motivo do leitor |")
    A("|---|---|---|---|---|---|---|---|---|")
    n_div = 0
    for D in docs:
        for x in D["linhas"]:
            if x.sub:
                continue
            if x.usada != (x.rot == "J"):
                n_div += 1
                A("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                    D["ID"], D["doc"], D["dt_refer"], x.cd, x.ds.replace("|", "/"), fv(x.v), x.regra, x.rot,
                    x.motivo.replace("|", "/")))
    A("")
    A("Total de divergências de linha: %d." % n_div)
    A("")
    A("### Linhas P ou A do leitor em que a regra e o leitor concordam em não usar (informativo)")
    A("")
    A("| ID | Código | Descrição | Valor | Regra | Leitor | Motivo |")
    A("|---|---|---|---|---|---|---|")
    for D in docs:
        for x in D["linhas"]:
            if not x.sub and x.rot in ("P", "A") and not x.usada:
                A("| %s | %s | %s | %s | %s | %s | %s |" % (D["ID"], x.cd, x.ds.replace("|", "/"), fv(x.v), x.regra,
                                                           x.rot, x.motivo.replace("|", "/")))
    A("")
    A("## Divergências por documento (mais de 5% de diferença entre jp da regra e total do leitor)")
    A("")
    A("| ID | Doc | Data | Estrato | jp regra | n linhas regra | total leitor | classe J5 | notas do leitor |")
    A("|---|---|---|---|---|---|---|---|---|")
    for D in docs:
        if dif_rel(D["jp_mil"], D["total"]) > 0.05:
            A("| %s | %s | %s | %s | %.0f | %d | %.0f | %s | %s |" % (
                D["ID"], D["doc"], D["dt_refer"], D["estrato"], D["jp_mil"], D["n_jp"], D["total"], classe_j5(D),
                (D["notes"] or "").replace("\n", " ").replace("|", "/")))
    A("")
    A("## Notas do leitor sobre juros capitalizados ou de arrendamento")
    A("")
    for D in docs:
        if re.search(r"capitaliz|arrendamento|leasing|ifrs ?16|locac", D["notes"] or "", re.I):
            A("- %s (%s %s): %s" % (D["ID"], D["doc"], D["dt_refer"], D["notes"].replace("\n", " ")))
    A("")
    A("## Consistência interna do leitor")
    A("")
    inc = [D for D in docs if abs(D["soma_J"] - D["total"]) > max(1.0, 0.005 * max(D["soma_J"], D["total"]))]
    A("Documentos em que o `total` do leitor difere da soma das linhas J (sem filhas de J): %d de %d." % (len(inc), len(docs)))
    A("")
    for D in inc:
        A("- %s: total do leitor %.0f; soma das linhas J %.0f" % (D["ID"], D["total"], D["soma_J"]))
    open(SAIDA_MD, "w", encoding="utf-8").write("\n".join(O) + "\n")
    print("gravado", SAIDA_MD)


def main():
    cmds = {"amostra": cmd_amostra, "selar": cmd_selar, "pontua": cmd_pontua}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[sys.argv[1]](sys.argv[2:])


if __name__ == "__main__":
    main()
