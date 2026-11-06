"""Aprovação de dados J2, 3ª rodada (seção 14.10): verificação independente da REGRA FINAL, em amostra nova lida às cegas.

Regra congelada: classifica_parecer de pipeline/congelado/cvm_regra_j2_final.py (SHA-256 dffe8879...cfc9, = cvm.py em 2/11),
e bloco do parecer em cvm.py com SHA-256 47ae54f0...4e95; ambos conferidos a cada uso.
Ferramental copiado (sem importar nem alterar) de aprov_j2_2.py: extração do texto nos zips, visor, selo, Wilson.
Mudanças: relevância pelo mapa ISIN->empresa de eventos.sqlite.papel; estratos pelo efeito de classes_ampliada
(J2a / trava / J2b / alerta / limpo) e por documento (DFP/ITR); rótulos (a)-(f); visor que nunca omite nem trunca frase
com termo de modificação. Não calcula retorno nem desempenho algum.

Uso (python3 -I, stdlib):
  python3 -I aprov_j2_3.py contagens        # população relevante por estrato (sem olhar a amostra)
  python3 -I aprov_j2_3.py amostra          # sorteia; grava textos com IDs aleatórios e a chave (não abrir)
  python3 -I aprov_j2_3.py ver ID [ID ...]  # visor (registra o encurtamento em leitura_log.json)
  python3 -I aprov_j2_3.py selar            # sha256 + hora de rotulos.json (antes de abrir a chave)
  python3 -I aprov_j2_3.py pontua           # só depois de selar

Arquivos em base/aprov_j2_textos_3/: <ID>.txt, amostra_ids.txt, chave.json, populacao.json, rotulos.json, selo.txt,
leitura_log.json, tabelas.md; e base/aprovacao_j2_3.csv.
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
OUT = os.path.join(BASE, "aprov_j2_textos_3")
CSV_ANT = [os.path.join(BASE, "aprovacao_j2.csv"), os.path.join(BASE, "aprovacao_j2_2.csv")]  # 150 já lidos
ZIP_ANTIGO = "/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm"
ZIP_NOVO = "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"
SHA_REGRA = "dffe88790678f2ee4a0cf15a2fc0e78c7f62604c93c23a64c7d479554cf3cfc9"  # cvm.py inteiro em 2/11 = cópia congelada
CONGELADO = os.path.join(AQUI, "congelado", "cvm_regra_j2_final.py")
SHA_BLOCO = "47ae54f04762d3953739f17b51963a28f559617474155018f8f4d4a8e53f4e95"  # "# Parecer do auditor".."# Processamento de um zip"
SEMENTE = 20261104
J2A = {"adversa", "abstencao", "continuidade"}
# (doc, estrato) -> n; None = censo
PLANO = {("DFP", "J2a/continuidade"): None, ("ITR", "J2a/continuidade"): 30, ("ITR", "J2a/abstencao"): None,
         ("DFP", "J2a/adversa"): None, ("ITR", "J2a/adversa"): None, ("DFP", "J2a/abstencao"): None,
         ("DFP", "trava"): None, ("ITR", "trava"): None,
         ("DFP", "J2b"): 5, ("ITR", "J2b"): 5, ("DFP", "alerta"): 6, ("ITR", "alerta"): 6,
         ("DFP", "limpo"): 10, ("ITR", "limpo"): 10}
csv.field_size_limit(1 << 30)


def _sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def _confere_regra():
    """A regra é a cópia congelada (arquivo inteiro, SHA_REGRA) e o bloco do parecer em cvm.py (SHA_BLOCO), porque
    cvm.py pode mudar fora do bloco (mapeamentos de demonstrações)."""
    h = _sha(CONGELADO)
    if h != SHA_REGRA:
        sys.exit("cópia congelada mudou (%s): parar" % h)
    t = open(os.path.join(AQUI, "cvm.py"), encoding="utf-8").read()
    b = t[t.index("# Parecer do auditor"):t.index("# Processamento de um zip")]
    hb = hashlib.sha256(b.encode("utf-8")).hexdigest()
    if hb != SHA_BLOCO:
        sys.exit("bloco do parecer em cvm.py mudou (%s): parar" % hb)


def _cvm():
    _confere_regra()
    spec = importlib.util.spec_from_file_location("cvm_mod", CONGELADO)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ro(nome):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, nome), uri=True)


def efeito_regra(classes):
    s = set((classes or "").split(",")) - {""}
    if s & J2A:
        return "J2a"
    if "continuidade_ambigua" in s:
        return "trava"
    if "ressalva" in s:
        return "J2b"
    if "continuidade_terceiro" in s:
        return "alerta"
    return "limpo"


def estrato(classe_ampliada, classes):
    e = efeito_regra(classes)
    return "J2a/" + classe_ampliada if e == "J2a" else e


# ------------------------------------------------------------------------------------------------ relevância
def _mais12m(d):
    a = dt.date.fromisoformat(d)
    try:
        return a.replace(year=a.year + 1).isoformat()
    except ValueError:
        return a.replace(year=a.year + 1, day=28).isoformat()


def meses_liquidos():
    isin2cd = dict(ro("eventos.sqlite").execute("SELECT isin, cd_cvm FROM papel WHERE cd_cvm IS NOT NULL"))
    liq = {}
    for d, i in ro("precos.sqlite").execute(
            "SELECT data_ref, isin FROM liquidez_mensal WHERE sessoes_neg_252 >= 200 AND vol_medio_63 >= 2e6"):
        if i in isin2cd:
            liq.setdefault(isin2cd[i], []).append(d)
    return liq


def relevante(liq, cd, dt_receb):
    ini = dt_receb[:10]
    fim = _mais12m(ini)
    return any(ini <= m <= fim for m in liq.get(cd, ()))


# ------------------------------------------------------------------------------- texto (copiado de aprov_j2_2.py)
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
def _ja_lidos():
    ja = set()
    for p in CSV_ANT:
        with open(p, encoding="utf-8") as f:
            for x in csv.DictReader(f, delimiter=";"):
                ja.add((int(x["cd_cvm"]), x["doc"], x["dt_refer"], int(x["versao"])))
    return ja


def _candidatos():
    rows = ro("fundamentos.sqlite").execute(
        "SELECT cd_cvm, doc, dt_refer, versao, dt_receb, classe_ampliada, classes_ampliada FROM parecer "
        "WHERE tem_relatorio = 1 ORDER BY cd_cvm, doc, dt_refer, versao").fetchall()
    liq = meses_liquidos()
    ja = _ja_lidos()
    cand = {}
    for r in rows:
        if tuple(r[:4]) in ja or not relevante(liq, r[0], r[4] or r[2]):
            continue
        cand.setdefault((r[1], estrato(r[5], r[6])), []).append(r)
    return cand, len(ja)


def contagens():
    cand, nja = _candidatos()
    print("já lidos excluídos: %d" % nja)
    for k in sorted(cand):
        print("%s %s: %d relatórios, %d empresas" % (k[0], k[1], len(cand[k]), len({r[0] for r in cand[k]})))


def amostra():
    if os.path.exists(os.path.join(OUT, "chave.json")):
        sys.exit("chave.json já existe: a amostra é sorteada uma vez só")
    os.makedirs(OUT, exist_ok=True)
    cand, _ = _candidatos()
    for k in cand:
        if k not in PLANO:
            sys.exit("estrato sem plano: %s" % (k,))
    rng = random.Random(SEMENTE)
    sel, log, pop = [], [], {}
    for k in sorted(PLANO):
        pool = list(cand.get(k, []))
        pop["%s %s" % k] = len(pool)
        if not pool:
            continue
        n = PLANO[k]
        if n is None or n >= len(pool):
            esc = pool
        else:
            rng.shuffle(pool)
            esc = []
            for r in pool:  # 1º passe: no máximo uma por empresa
                if len(esc) < n and r[0] not in {e[0] for e in esc}:
                    esc.append(r)
            for r in pool:  # 2º passe só se faltar empresa
                if len(esc) < n and r not in esc:
                    esc.append(r)
        log.append("%s %s: população %d (%d empresas); %s %d (%d empresas)" % (
            k[0], k[1], len(pool), len({r[0] for r in pool}), "censo" if len(esc) == len(pool) else "sorteados",
            len(esc), len({r[0] for r in esc})))
        sel += [(k, r) for r in esc]
    tx = textos({tuple(r[:4]) for _, r in sel})
    cv = _cvm()
    ids, chave, diverg = set(), {}, 0
    rng.shuffle(sel)
    for k, r in sel:
        while True:
            i = "T%05d" % rng.randrange(100000)
            if i not in ids:
                ids.add(i)
                break
        den, t = tx.get(tuple(r[:4]), (None, None))
        if t is None:
            sys.exit("texto não encontrado para um sorteado")
        _, cla, _, _, _, clas, _ = cv.classifica_parecer(t, den)
        dv = (cla != r[5]) or ((clas or None) != (r[6] or None))
        diverg += dv
        with open(os.path.join(OUT, i + ".txt"), "w", encoding="utf-8") as f:
            f.write(t)
        chave[i] = dict(cd_cvm=r[0], denom=den, doc=r[1], dt_refer=r[2], versao=r[3], dt_receb=r[4],
                        estrato="%s %s" % k, classe_ampliada=r[5], classes_ampliada=r[6], reclass_diverge=dv)
    with open(os.path.join(OUT, "chave.json"), "w", encoding="utf-8") as f:
        json.dump(dict(semente=SEMENTE, regra_sha256=SHA_REGRA, estratos=log, chave=chave), f, ensure_ascii=False,
                  indent=1)
    with open(os.path.join(OUT, "populacao.json"), "w", encoding="utf-8") as f:
        json.dump(pop, f, indent=1, ensure_ascii=False)
    with open(os.path.join(OUT, "amostra_ids.txt"), "w") as f:
        f.write("\n".join(sorted(ids)) + "\n")
    print("\n".join(log))
    print("sorteados: %d; reclassificação do texto extraído diverge da base em %d" % (len(sel), diverg))


# ------------------------------------------------------------------- visor (copiado de aprov_j2_2.py, endurecido)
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
# termos que impedem omissão E truncamento (a lista exigida, mais variantes de opinião/limitação)
NUNCA = ["ressalv", "advers", "absten", "incerteza", "continuidade", "enfase", "nao expressamos"]
MANTER = NUNCA + ["nao fomos capazes", "nao obtivemos", "limitac", "duvida", "exceto", "nao emitimos",
                  "nao nos foi possivel", "nao apresentam", "nao representam", "nao refletem"]
# frases longas sem termo acima entram truncadas em 60 car. (nenhuma é omitida fora de OMITIR)


def ver(i, reg):
    cv = _cvm()
    t = open(os.path.join(OUT, i + ".txt"), encoding="utf-8").read()
    fr = [f for f in re.split(r"(?<=[.;:])\s*(?=[A-ZÀ-Ú(])", t) if f.strip()]
    out, omit, n_omit, c_omit, c_trunc = [], 0, 0, 0, 0
    for f in fr:
        n = cv.norm(f)
        if any(p in n for p in OMITIR) and not any(m in n for m in NUNCA + MANTER):
            omit += 1
            n_omit += 1
            c_omit += len(f)
            continue
        if omit:
            out.append("   [..%d frases-padrão omitidas..]" % omit)
            omit = 0
        f = f.strip()
        if len(f) > 120 and not any(m in n for m in MANTER):
            c_trunc += len(f) - 60
            f = f[:60] + " [..+%d car.]" % (len(f) - 60)
        out.append(f)
    if omit:
        out.append("   [..%d frases-padrão omitidas..]" % omit)
    reg[i] = dict(car=len(t), frases_omitidas=n_omit, car_omitidos=c_omit, car_truncados=c_trunc)
    print("== %s (%d car.)\n%s\n" % (i, len(t), "\n".join(out)))


# --------------------------------------------------------------------------------------------------- selo
def selar():
    p = os.path.join(OUT, "rotulos.json")
    ids = open(os.path.join(OUT, "amostra_ids.txt")).read().split()
    rot = json.load(open(p, encoding="utf-8"))
    if set(rot) != set(ids):
        sys.exit("rótulos incompletos: faltam %s" % sorted(set(ids) - set(rot)))
    for i, r in rot.items():
        for t in "abcdef":
            if r.get(t) and len(r[t]) > 200:
                sys.exit("citação > 200 car. em %s/%s" % (i, t))
    if os.path.exists(os.path.join(OUT, "selo.txt")):
        sys.exit("já selado")
    s = "rotulos.json sha256 %s selado em %s\n" % (_sha(p), dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    open(os.path.join(OUT, "selo.txt"), "w").write(s)
    print(s)


# ---------------------------------------------------------------------------------------------------- pontuação
Z90 = 1.6448536269514722
TIPOS = [("adversa", "a"), ("abstencao", "b"), ("continuidade", "d")]


def wilson(k, n, z=Z90):
    if n == 0:
        return "n/d (0/0)"
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return "%d/%d = %.1f%% [%.1f; %.1f]" % (k, n, 100 * p, 100 * max(0, c - h), 100 * min(1, c + h))


def wc(sub, f):
    """taxa de Wilson com nº de empresas no denominador e no numerador"""
    num = [x for x in sub if f(x)]
    return "%s; empresas %d de %d" % (wilson(len(num), len(sub)), len({x["k"]["cd_cvm"] for x in num}),
                                     len({x["k"]["cd_cvm"] for x in sub}))


def efeito_leitura(r):
    if r.get("a") or r.get("b") or r.get("d"):
        return "J2a"
    if r.get("f"):
        return "ambíguo"
    if r.get("c"):
        return "J2b"
    if r.get("e"):
        return "alerta"
    return "limpo"


def _ponderado(L, pop, num, den, rng, sims=20000):
    """Taxa na população relevante = soma_s N_s*p_s(num) / soma_s N_s*p_s(den), por estrato; censo é exato.
    IC 90% por simulação Beta-Jeffreys nos estratos sorteados (num e den na mesma proporção dentro do estrato)."""
    ks = []
    for e in sorted({x["k"]["estrato"] for x in L}):
        sub = [x for x in L if x["k"]["estrato"] == e and den(x)]
        if not sub:
            continue
        N = pop[e] * len(sub) / sum(1 for x in L if x["k"]["estrato"] == e)  # N_s estimado com den verdadeiro
        k = sum(num(x) for x in sub)
        censo = sum(1 for x in L if x["k"]["estrato"] == e) == pop[e]
        ks.append((N, k, len(sub), censo))
    W = sum(N for N, _, _, _ in ks)
    if W == 0:
        return "n/d"
    pt = sum(N * k / n for N, k, n, _ in ks) / W
    dr = sorted(sum(N * (k / n if c else rng.betavariate(k + .5, n - k + .5)) for N, k, n, c in ks) / W
                for _ in range(sims))
    lo = 0.0 if sum(k for _, k, _, _ in ks) == 0 else dr[int(.05 * sims)]
    return "%.1f%% [%.1f; %.1f] (N≈%.0f)" % (100 * pt, 100 * lo, 100 * dr[int(.95 * sims)], W)


def _bloco(L, pop, titulo, rng):
    out = []
    p = out.append
    ER = ["J2a", "trava", "J2b", "alerta", "limpo"]
    EL = ["J2a", "ambíguo", "J2b", "alerta", "limpo"]
    p("\n### %s: %d relatórios, %d empresas\n" % (titulo, len(L), len({x["k"]["cd_cvm"] for x in L})))
    p("| regra \\ leitura | " + " | ".join(EL) + " | total |\n|---" * 1 + "|---" * (len(EL) + 1) + "|")
    for a in ER:
        cel = [sum(1 for x in L if x["ef_r"] == a and x["ef_l"] == b) for b in EL]
        p("| %s | %s | %d |" % (a, " | ".join(map(str, cel)), sum(cel)))
    ra = [x for x in L if x["ef_r"] == "J2a" and x["ef_l"] != "ambíguo"]
    la = [x for x in L if x["ef_l"] == "J2a"]
    amb = [x for x in L if x["ef_l"] == "ambíguo"]
    p("\n- leituras ambíguas (f sem a/b/d), fora de acertos e erros: %d (regra: %s)" % (
        len(amb), ", ".join("%s %s" % (x["id"], x["ef_r"]) for x in amb) or "-"))
    p("- **eliminações falsas** (regra J2a, leitura sem a/b/d): %s" % wc(ra, lambda x: x["ef_l"] != "J2a"))
    p("- **eliminações perdidas** (leitura a/b/d, regra não J2a): %s" % wc(la, lambda x: x["ef_r"] != "J2a"))
    for t, l in TIPOS:
        rt = [x for x in ra if t in x["regra"]]
        lt = [x for x in la if x["r"].get(l)]
        p("  - %s: falsa eliminação %s | perdida %s | tipo divergente (regra %s, leitura sem %s): %s" % (
            t, wc(rt, lambda x: x["ef_l"] != "J2a"), wc(lt, lambda x: x["ef_r"] != "J2a"), t, l,
            wc(rt, lambda x: not x["r"].get(l))))
    nl = [x for x in L if x["ef_r"] != "J2a" and x["ef_l"] != "ambíguo"]
    p("- regra não J2a com leitura J2a: %s" % wc(nl, lambda x: x["ef_l"] == "J2a"))
    for e in ["trava", "J2b", "alerta", "limpo"]:
        s = [x for x in L if x["ef_r"] == e]
        if s:
            p("- regra %s: efeito igual ao da leitura %s" % (e, wc(s, lambda x: x["ef_l"] == x["ef_r"])))
    p("- concordância de efeito (5 classes; ambíguo só concorda com trava): %s" % wc(
        L, lambda x: x["ef_r"] == x["ef_l"] or (x["ef_r"], x["ef_l"]) == ("trava", "ambíguo")))
    p("\nPonderado pela população relevante (censo exato; sorteados por Beta-Jeffreys, IC 90%):")
    p("- eliminações falsas: %s" % _ponderado(L, pop, lambda x: x["ef_l"] != "J2a",
                                              lambda x: x["ef_r"] == "J2a" and x["ef_l"] != "ambíguo", rng))
    p("- regra não J2a com leitura J2a: %s" % _ponderado(L, pop, lambda x: x["ef_l"] == "J2a",
                                                         lambda x: x["ef_r"] != "J2a" and x["ef_l"] != "ambíguo", rng))
    est = {}
    for e in {x["k"]["estrato"] for x in L}:
        s = [x for x in L if x["k"]["estrato"] == e]
        est[e] = (pop[e], sum(x["ef_l"] == "J2a" for x in s) / len(s), s[0]["ef_r"])
    perd = sum(N * q for N, q, er in est.values() if er != "J2a")
    tot = perd + sum(N * q for N, q, er in est.values() if er == "J2a")
    p("- eliminações perdidas estimadas: %.1f de %.1f J2a da leitura estimados (%.1f%%)" % (
        perd, tot, 100 * perd / tot if tot else 0))
    return out


def pontua():
    _confere_regra()
    selo = open(os.path.join(OUT, "selo.txt")).read().split()
    if _sha(os.path.join(OUT, "rotulos.json")) != selo[2]:
        sys.exit("rotulos.json mudou depois do selo")
    rot = json.load(open(os.path.join(OUT, "rotulos.json"), encoding="utf-8"))
    ck = json.load(open(os.path.join(OUT, "chave.json"), encoding="utf-8"))
    ch = ck["chave"]
    pop = json.load(open(os.path.join(OUT, "populacao.json"), encoding="utf-8"))
    if set(rot) != set(ch):
        sys.exit("rótulos incompletos")
    L, linhas = [], []
    for i in sorted(ch):
        k, r = ch[i], rot[i]
        regra = set((k["classes_ampliada"] or "").split(",")) - {""}
        x = dict(id=i, k=k, r=r, regra=regra, ef_r=efeito_regra(k["classes_ampliada"]), ef_l=efeito_leitura(r))
        L.append(x)
        linhas.append([i, k["cd_cvm"], k["denom"], k["doc"], k["dt_refer"], k["versao"], k["dt_receb"], k["estrato"],
                       k["classe_ampliada"], k["classes_ampliada"] or ""] +
                      sum([[int(bool(r.get(t))), r.get(t) or ""] for t in "abcdef"], []) +
                      [x["ef_r"], x["ef_l"], "acerto" if x["ef_r"] == x["ef_l"] else "%s->%s" % (x["ef_r"], x["ef_l"]),
                       r.get("nota", "")])
    with open(os.path.join(BASE, "aprovacao_j2_3.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "cd_cvm", "denom", "doc", "dt_refer", "versao", "dt_receb", "estrato", "classe_ampliada",
                    "classes_ampliada"] + sum([["lido_" + t, "trecho_" + t] for t in "abcdef"], []) +
                   ["efeito_regra", "efeito_leitura", "resultado", "nota"])
        w.writerows(linhas)
    rng = random.Random(SEMENTE)
    out = [open(os.path.join(OUT, "selo.txt")).read().strip(), "\n## Amostra\n"]
    out += ["- " + s for s in ck["estratos"]]
    out.append("- reclassificação do texto extraído diverge da base em %d de %d" % (
        sum(v["reclass_diverge"] for v in ch.values()), len(ch)))
    for doc in ["DFP", "ITR"]:
        out += _bloco([x for x in L if x["k"]["doc"] == doc], pop, doc, rng)
    out += _bloco(L, pop, "DFP + ITR", rng)
    out.append("\n## Divergências (efeito ou tipo)\n")
    for x in L:
        lt = {t for t, l in TIPOS if x["r"].get(l)} | ({"ressalva"} if x["r"].get("c") else set())
        rt = x["regra"] & (J2A | {"ressalva"})
        if x["ef_r"] != x["ef_l"] or lt != rt or (("continuidade_terceiro" in x["regra"]) != bool(x["r"].get("e"))):
            q = next((x["r"][t] for t in "abdfce" if x["r"].get(t)), "") or x["r"].get("nota", "")
            out.append("- %s %s %s %s v%s [%s]: regra {%s} -> %s; leitura {%s} -> %s. \"%s\" Nota: %s" % (
                x["id"], x["k"]["denom"], x["k"]["doc"], x["k"]["dt_refer"], x["k"]["versao"], x["k"]["estrato"],
                ",".join(sorted(x["regra"])), x["ef_r"], ",".join(t for t in "abcdef" if x["r"].get(t)), x["ef_l"],
                q, x["r"].get("nota", "")))
    lg = os.path.join(OUT, "leitura_log.json")
    if os.path.exists(lg):
        reg = json.load(open(lg))
        car = sum(v["car"] for v in reg.values())
        co = sum(v["car_omitidos"] for v in reg.values())
        ct = sum(v["car_truncados"] for v in reg.values())
        out.append("\n## Encurtamento na leitura\n\n- %d relatórios, %d car.; frases-padrão omitidas %d (%d car., %.1f%%); "
                   "truncamento de frases longas sem termo de modificação/opinião: %d car. (%.1f%%); total não lido "
                   "%.1f%%" % (len(reg), car, sum(v["frases_omitidas"] for v in reg.values()), co, 100 * co / car, ct,
                              100 * ct / car, 100 * (co + ct) / car))
    txt = "\n".join(out)
    with open(os.path.join(OUT, "tabelas.md"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)


# ------------------------------------------------------------------------- alcance das correções propostas (não pontua)
def _proposta(cv):
    """Aplica EM MEMÓRIA, sobre a cópia congelada carregada, as mudanças propostas em aprovacao_j2_3.md (P1-P4). Não
    altera arquivo algum e não é usada para pontuar a amostra: serve só para medir quantos relatórios da população
    relevante mudariam de efeito."""
    # P1: relatório anterior e incerteza que deixou de existir ou foi rebaixada a ênfase
    cv.NEG_CONT = re.compile(cv.NEG_CONT.pattern.replace(
        r"|nenhuma) ", r"|nenhuma|(deixando|deixou|deixa|deixam|deixaram) de existir a) "))
    cv.B_FRASE = re.compile(cv.B_FRASE.pattern + r"|(relatorio|parecer)( de auditoria)? (foi|foram) emitid|"
                            r"foram por nos (auditad|revisad|examinad)|alteramos (este|esse) assunto de incerteza")
    # P2: nome depois de "continuidade operacional da" que o texto apresentou como controlada/investida/coligada
    alias1 = re.compile(r"\b(controlada|investida|coligada)( em conjunto)?( (direta|indireta))?( nao controlada)?"
                        r"\s+([a-z0-9&\-]+)")
    alias2 = re.compile(r"\b(controlada|investida|coligada)[^\"()]{0,80}\(?\s*\"([a-z0-9&\-]+)\"")
    # P3: redação antiga de continuidade sem "continuidade operacional"
    cont_antiga = re.compile(r"capacidade de realizacao (de seus|dos) ativos|continuidade normal d[ao]s (operacoes|negocios)")
    RECUO_ALIAS = 2000
    PRONOMES = {"sua", "seu", "suas", "seus", "nossa", "nosso"}

    def busca(t, spec_only, nomes=frozenset()):
        achados = []
        for cl, p in (cv.PAD_SPEC if spec_only else cv.PAD_SPEC + cv.PAD_VAR):
            m = p.search(t)
            if m:
                achados.append((cl, m.group(0), m.start(), (cl, p) in cv.PAD_SPEC))
        por_escopo = {}
        for pc in ([cv.PAD_CONT[0]] if spec_only else [cv.PAD_CONT[0], cv.PAD_CONT_VAR]):
            for m in pc.finditer(t):
                if cv.NEG_CONT.search(t[max(0, m.start() - 70):m.start()]):
                    continue
                jan = t[max(0, m.start() - cv.JANELA_CONT):m.end() + cv.JANELA_CONT]
                antes = t[max(0, m.start() - cv.RECUO_SUJEITO):m.start()]
                esc = cv.escopo_continuidade(jan, antes, nomes)
                if esc is None and not spec_only and cont_antiga.search(jan):
                    esc = "propria"
                fins = [y.end() for y in cv.PAD_CONT[1].finditer(jan)]
                if esc in ("propria", "ambiguo") and not any(cv.ENT_PROPRIA.match(jan, e) for e in fins):
                    # nomes (não pronomes, não "controlada"/"investida") logo após "continuidade operacional d[ao]"
                    noms = [x.group(2) for e in fins if not cv.ENT_TERCEIRO.match(jan, e)
                            for x in [cv.NOMEADO.match(jan, e)] if x and x.group(2) not in PRONOMES]
                    if noms and not set(noms) & set(nomes):
                        longo = t[max(0, m.start() - RECUO_ALIAS):m.end() + cv.JANELA_CONT]
                        alias = {x.group(6) for x in alias1.finditer(longo)} | {x.group(2) for x in alias2.finditer(longo)}
                        esc = "terceiro" if all(w in alias for w in noms) else "ambiguo"
                if esc and esc not in por_escopo:
                    por_escopo[esc] = (m.group(0) + "+continuidade operacional", m.start(), pc is cv.PAD_CONT[0])
        for esc, cl in (("propria", "continuidade"), ("ambiguo", "continuidade_ambigua"),
                        ("terceiro", "continuidade_terceiro")):
            if esc in por_escopo:
                pad, pos, spec = por_escopo[esc]
                achados.append((cl, pad, pos, spec))
        return achados
    cv._busca = busca
    return cv


def alcance():
    """Quantos relatórios da população relevante (inclusive os 253 já lidos) mudariam de efeito com a proposta."""
    cand, _ = _candidatos()
    ja = _ja_lidos()
    rows = ro("fundamentos.sqlite").execute(
        "SELECT cd_cvm, doc, dt_refer, versao, dt_receb, classe_ampliada, classes_ampliada FROM parecer "
        "WHERE tem_relatorio = 1").fetchall()
    liq = meses_liquidos()
    rel = [r for r in rows if relevante(liq, r[0], r[4] or r[2])]
    tx = textos({tuple(r[:4]) for r in rel})
    cv0 = _cvm()
    cv1 = _proposta(_cvm())
    mud = {}
    for r in rel:
        den, t = tx.get(tuple(r[:4]), (None, None))
        if t is None:
            continue
        a = cv0.classifica_parecer(t, den)[5]
        b = cv1.classifica_parecer(t, den)[5]
        ea, eb = efeito_regra(a), efeito_regra(b)
        if ea != eb:
            mud.setdefault((r[1], ea, eb), []).append((r[0], den, r[2], tuple(r[:4]) in ja))
    for k in sorted(mud):
        v = mud[k]
        print("%s %s -> %s: %d relatórios, %d empresas (%d dos 150 das rodadas 1-2)" % (k[0], k[1], k[2], len(v), len({x[0] for x in v}),
                                                                       sum(x[3] for x in v)))
        for cd in sorted({x[0] for x in v}):
            ds = sorted(x[2] for x in v if x[0] == cd)
            print("   %s %s: %d (%s a %s)" % (cd, next(x[1] for x in v if x[0] == cd), len(ds), ds[0], ds[-1]))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "ver":
        lg = os.path.join(OUT, "leitura_log.json")
        reg = json.load(open(lg)) if os.path.exists(lg) else {}
        for i in a[1:]:
            ver(i, reg)
        json.dump(reg, open(lg, "w"), indent=0)
    else:
        {"contagens": contagens, "amostra": amostra, "selar": selar, "pontua": pontua, "alcance": alcance}[a[0]]()
