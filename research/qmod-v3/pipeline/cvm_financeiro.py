"""Resultado financeiro e juros pagos dos DFP/ITR da CVM -> base/financeiro.sqlite (insumo do J5, variantes c e d).

    python3 -I pipeline/cvm_financeiro.py

Só biblioteca padrão; um comando; idempotente (grava num arquivo temporário e o troca no fim). Não altera
`pipeline/cvm.py` nem `fundamentos.sqlite` (só os lê, para a conferência). Nada aqui calcula retorno.

Entrada: os mesmos zips abertos da CVM de `cvm.py` (DIR_A: 2010–2012; DIR_B: 2013–2026): índice do documento
(DT_RECEB, ID_DOC), DRE e DFC (MI e MD), consolidado e individual. Os arquivos trazem só a última versão de cada
documento (relatório de fundamentos, seção 2): é a versão gravada, com o DT_RECEB dela.

Tabelas:
- `documento`: por (cd_cvm, doc, dt_refer, versao, basis, ordem, tipo_periodo), com dt_receb, id_doc, dt_ini, dt_fim:
  rf = resultado financeiro (linha de 2º nível "resultado financeiro"; 3.06 no plano comercial), rec_fin (filha com
  "receita"), desp_fin (filha com "despesa"; 3.06.02), fx (soma das subcontas de câmbio/derivativos retiradas),
  n_sub, misto, jp (juros pagos do DFC, positivo), n_jp, tem_dre, tem_dfc. ordem: ult (ÚLTIMO) | pen (PENÚLTIMO,
  coluna comparativa). tipo_periodo: acumulado (exercício até dt_fim) | trimestre (só DRE do ITR, 80–100 dias).
  Juros pagos só no acumulado (o DFC do ITR só tem o acumulado).
- `subconta`: todas as linhas abaixo da linha de despesas financeiras, com a descrição original, o nível, a classe
  (fx | misto | outro) e se foi retirada na variante b.
- `juros_linha`: toda linha do DFC (6.01/6.03) que a regra examinou como juros pagos, com a descrição, o valor, a regra
  que casou (ok | misto_principal | arrendamento | positivo_excluido) e se foi usada.
- `meta`: geração, entradas, regras e a conferência de desp_fin contra `fundamentos.sqlite` (item desp_fin acumulado).

Regras:
- Variante b (diagnóstico): linhas mais altas sob despesas financeiras com "cambi", "derivativ", "hedge" ou "swap" e
  sem "monetar", "juro" ou "encargo"; linha mista sem filhas fica (misto += 1); com filhas, desce nelas.
- Variante c (juros pagos): linhas mais altas em 6.01.* ou 6.03.* com "pago(s)"/"pagamento(s)" (ou "amortização de
  juros") e "juro" (ou "encargos financeiros", ou "encargo" com empréstimo/financiamento/debênture); fora "a pagar",
  "não pagos", provisão, salários, férias, pagamento baseado em ações, atraso, apropriação, capital próprio/JCP/
  dividendos/recebidos. Marcadas e não usadas: linhas que misturam principal ("principal", "captac", "amortiz" fora de
  "amortização de juros"), arrendamento/locação sem empréstimo/financiamento/debênture, e valores positivos
  (pagamento é saída). jp = −soma dos valores usados.
- Variante d (resultado financeiro): rf.
Escala: MIL × 1000.
"""
import csv
import io
import os
import re
import sqlite3
import sys
import unicodedata
import zipfile
from datetime import date, datetime

AQUI = os.path.dirname(os.path.abspath(__file__))
DIR_A = "/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm"
DIR_B = "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"
BASE_DIR = os.path.join(os.path.dirname(AQUI), "base")
SAIDA = os.path.join(BASE_DIR, "financeiro.sqlite")
FUND = os.path.join(BASE_DIR, "fundamentos.sqlite")
ANOS = range(2010, 2027)

FX = ("cambi", "derivativ", "hedge", "swap")
KEEP = ("monetar", "juro", "encargo")
PAGO = re.compile(r"\bpag(o|os|a|as|amento|amentos)\b|\bliquida(cao|coes|do|dos|da|das)\b|\bquitad")
AMORT_ENC = re.compile(r"amortiza\w*\s+(de\s+|d[aeo]s?\s+)?(juros|encargos)")
NAO_PAGO = ("a pagar", "nao pago", "nao pagos", "provis", "salari", "ferias", "baseado em acoes", "atraso",
            "apropria", "incorr", "a apropriar")
# Dívida financeira e arrendamento (rc6, round 2): o objeto do juro
DIVIDA = ("emprest", "financ", "debent", "bond", "divida", "arrend", "leasing", "cri ", "ccb", "nota promiss",
          "notas promiss", "certificado de receb", "capta", "titulos")
FORA = ("capital proprio", "jcp", "dividend", "receb", "aquisic", "parcelament", "tribut", "impost", "fornecedor")


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s)


def classe_sub(ds):
    fx = any(x in ds for x in FX)
    if fx and any(x in ds for x in KEEP):
        return "misto"
    return "fx" if fx else "outro"


# ===== regra_juros (rc6, round 2) =====
def regra_juros(cd, ds, valor=None):
    """None se a linha não é candidata a juros pagos; senão ok | misto_principal.
    Definição (rc6, decisão do autor): juros pagos em caixa de empréstimos, financiamentos, debêntures, bonds, CRI/CCB
    e passivo de arrendamento (IFRS 16), inclusive linhas que juntam esses juros a variação monetária ou cambial,
    comissões ou encargos da mesma dívida. Fora: linhas que juntam principal (misto_principal, não usadas), juros
    recebidos, JCP, dividendos, provisões e apropriações, parcelamentos de tributos, fornecedores e aquisições.
    Pagamento: palavra de pagamento ("pago", "pagamento", "liquidação", "quitado", "amortização de juros/encargos");
    sem ela, só em 6.03 (financiamento) ou fora dos ajustes de 6.01.01, com valor negativo e objeto de dívida."""
    if not (cd.startswith("6.01") or cd.startswith("6.03")):
        return None
    if any(x in ds for x in NAO_PAGO) or any(x in ds for x in FORA) and not any(
            x in ds for x in ("emprest", "financ", "debent")):
        return None
    juro = "juro" in ds or "encargo" in ds
    if not juro:
        return None
    pago = bool(PAGO.search(ds) or AMORT_ENC.search(ds))
    if not pago:
        ajuste = cd.startswith("6.01.01")
        neg = valor is not None and valor < 0
        if ajuste or not neg or not any(x in ds for x in DIVIDA):
            return None
    elif "encargo" in ds and "juro" not in ds and not any(x in ds for x in DIVIDA) and "financeir" not in ds:
        return None
    if any(x in ds for x in ("principal", "captac")) or (
            "amortiz" in ds and not AMORT_ENC.search(ds)) or re.search(r"(emprestimos|financiamentos|debentures)\s*(,|e)\s*juros", ds):
        return "misto_principal"
    return "ok"
# ===== fim regra_juros =====


def filhos(codes, pai):
    n = pai.count(".") + 1
    return [c for c in codes if c.startswith(pai + ".") and c.count(".") == n]


def dre(linhas):
    """linhas: {cd_conta: (ds_original, ds_norm, valor)} -> (resumo, subcontas)."""
    codes = sorted(linhas)
    out = {"rf": None, "rec_fin": None, "desp_fin": None, "fx": None, "n_sub": 0, "misto": 0}
    subs = []
    rf = next((c for c in codes if c.count(".") == 1 and linhas[c][1].startswith("resultado financeiro")), None)
    if rf is None:
        return out, subs
    out["rf"] = linhas[rf][2]
    fs = filhos(codes, rf)
    rec = next((c for c in fs if "receita" in linhas[c][1]), None)
    df = next((c for c in fs if "despesa" in linhas[c][1]), None)
    out["rec_fin"] = linhas[rec][2] if rec else None
    if df is None:
        return out, subs
    out["desp_fin"] = linhas[df][2]
    out["n_sub"] = len(filhos(codes, df))
    retiradas = set()
    pilha = list(filhos(codes, df))
    while pilha:
        c = pilha.pop()
        cl = classe_sub(linhas[c][1])
        f = filhos(codes, c)
        if cl == "fx":
            retiradas.add(c)
            continue
        if cl == "misto" and not f:
            out["misto"] += 1
        pilha += f
    out["fx"] = sum(linhas[c][2] for c in retiradas)
    for c in codes:
        if c.startswith(df + "."):
            subs.append((c, linhas[c][0], linhas[c][2], c.count("."), classe_sub(linhas[c][1]), int(c in retiradas)))
    return out, subs


def dfc(linhas):
    codes = sorted(linhas)
    jp, n, usados, exam = 0.0, 0, [], []
    for c in codes:
        r = regra_juros(c, linhas[c][1], linhas[c][2])
        if r is None:
            continue
        if any(c.startswith(u + ".") for u in usados):
            continue
        v = linhas[c][2]
        if r == "ok" and v > 0:
            r = "positivo_excluido"
        usada = r == "ok"
        exam.append((c, linhas[c][0], v, r, int(usada)))
        if usada:
            jp += -v
            n += 1
            usados.append(c)
    return {"jp": jp, "n_jp": n}, exam


def le(zf, nome, prefixos):
    """{(cd, dt_refer, versao, ordem): {dt_ini: {cd_conta: (ds, ds_norm, valor)}}}, mais dt_fim por chave."""
    out = {}
    with zf.open(nome) as fh:
        r = csv.reader(io.TextIOWrapper(fh, encoding="latin-1"), delimiter=";")
        h = next(r)
        ix = {k: h.index(k) for k in ("CD_CVM", "DT_REFER", "VERSAO", "ORDEM_EXERC", "DT_INI_EXERC", "DT_FIM_EXERC",
                                      "CD_CONTA", "DS_CONTA", "VL_CONTA", "ESCALA_MOEDA")}
        for row in r:
            c = row[ix["CD_CONTA"]]
            if not c.startswith(prefixos):
                continue
            ordem = "ult" if row[ix["ORDEM_EXERC"]].upper().startswith(("ÚLT", "ULT")) else "pen"
            k = (int(row[ix["CD_CVM"]]), row[ix["DT_REFER"]], int(row[ix["VERSAO"]]), ordem)
            esc = 1000.0 if row[ix["ESCALA_MOEDA"]].upper().startswith("MIL") else 1.0
            ini, fim = row[ix["DT_INI_EXERC"]] or None, row[ix["DT_FIM_EXERC"]]
            d = out.setdefault(k, {}).setdefault((ini, fim), {})
            if c not in d:
                d[c] = (row[ix["DS_CONTA"]], norm(row[ix["DS_CONTA"]]), float(row[ix["VL_CONTA"]]) * esc)
    return out


def indice(zf, nome):
    out = {}
    with zf.open(nome) as fh:
        r = csv.reader(io.TextIOWrapper(fh, encoding="latin-1"), delimiter=";")
        h = next(r)
        ix = {k: h.index(k) for k in ("CD_CVM", "DT_REFER", "VERSAO", "DT_RECEB", "ID_DOC")}
        for row in r:
            out[(int(row[ix["CD_CVM"]]), row[ix["DT_REFER"]], int(row[ix["VERSAO"]]))] = (row[ix["DT_RECEB"]],
                                                                                         row[ix["ID_DOC"]])
    return out


def periodos(doc, por_periodo):
    """[(tipo_periodo, (ini, fim))]: acumulado = maior período; trimestre = o de 80–100 dias (ITR)."""
    if not por_periodo:
        return []
    ks = sorted(por_periodo, key=lambda k: (k[0] or ""))
    out = [("acumulado", ks[0])]
    if doc == "ITR":
        for k in ks:
            if k[0] and k[1]:
                dd = (date.fromisoformat(k[1]) - date.fromisoformat(k[0])).days
                if 80 <= dd <= 100:
                    out.append(("trimestre", k))
                    break
    return out


def main():
    os.makedirs(BASE_DIR, exist_ok=True)
    tmp = SAIDA + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect("file:%s" % tmp, uri=True)
    con.executescript("""
    CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE documento (cd_cvm INT, doc TEXT, dt_refer TEXT, versao INT, dt_receb TEXT, id_doc TEXT, basis TEXT,
        ordem TEXT, tipo_periodo TEXT, dt_ini TEXT, dt_fim TEXT, rf REAL, rec_fin REAL, desp_fin REAL, fx REAL,
        n_sub INT, misto INT, jp REAL, n_jp INT, tem_dre INT, tem_dfc INT,
        PRIMARY KEY (cd_cvm, doc, dt_refer, versao, basis, ordem, tipo_periodo));
    CREATE TABLE subconta (cd_cvm INT, doc TEXT, dt_refer TEXT, versao INT, basis TEXT, ordem TEXT, tipo_periodo TEXT,
        cd_conta TEXT, ds_conta TEXT, valor REAL, nivel INT, classe TEXT, retirada INT);
    CREATE TABLE juros_linha (cd_cvm INT, doc TEXT, dt_refer TEXT, versao INT, basis TEXT, ordem TEXT,
        cd_conta TEXT, ds_conta TEXT, valor REAL, regra TEXT, usada INT);
    """)
    entradas, n = [], 0
    for ano in ANOS:
        for doc in ("dfp", "itr"):
            arq = next((os.path.join(d, "%s_cia_aberta_%d.zip" % (doc, ano)) for d in (DIR_A, DIR_B)
                        if os.path.exists(os.path.join(d, "%s_cia_aberta_%d.zip" % (doc, ano)))), None)
            if arq is None:
                continue
            entradas.append("%s (%d bytes)" % (arq, os.path.getsize(arq)))
            zf = zipfile.ZipFile(arq)
            nomes = set(zf.namelist())
            idx = indice(zf, "%s_cia_aberta_%d.csv" % (doc, ano))
            D = doc.upper()
            for basis in ("con", "ind"):
                nm = "%s_cia_aberta_DRE_%s_%d.csv" % (doc, basis, ano)
                rd = le(zf, nm, ("3.",)) if nm in nomes else {}
                rc = {}
                for met in ("MI", "MD"):
                    nm = "%s_cia_aberta_DFC_%s_%s_%d.csv" % (doc, met, basis, ano)
                    if nm in nomes:
                        for k, v in le(zf, nm, ("6.01", "6.03")).items():
                            rc.setdefault(k, v)
                for k in sorted(set(rd) | set(rc)):
                    cd, dref, ver, ordem = k
                    receb, id_doc = idx.get((cd, dref, ver), (None, None))
                    pdre = periodos(D, rd.get(k, {}))
                    pdfc = periodos("DFP", rc.get(k, {}))           # DFC: só o acumulado
                    fl_dfc, exam = (dfc(rc[k][pdfc[0][1]]) if pdfc else ({"jp": None, "n_jp": 0}, []))
                    if not pdre:
                        pdre = [("acumulado", (None, dref))]
                    for tp, per in pdre:
                        res, subs = dre(rd.get(k, {}).get(per, {}))
                        acum = tp == "acumulado"
                        con.execute("INSERT INTO documento VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    (cd, D, dref, ver, receb, id_doc, basis, ordem, tp, per[0], per[1], res["rf"],
                                     res["rec_fin"], res["desp_fin"], res["fx"], res["n_sub"], res["misto"],
                                     fl_dfc["jp"] if acum and pdfc else None, fl_dfc["n_jp"] if acum else None,
                                     int(per in rd.get(k, {})), int(bool(pdfc))))
                        con.executemany("INSERT INTO subconta VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                        [(cd, D, dref, ver, basis, ordem, tp) + s for s in subs])
                        n += 1
                    con.executemany("INSERT INTO juros_linha VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                    [(cd, D, dref, ver, basis, ordem) + x for x in exam])
            con.commit()
            print(ano, doc, n, flush=True)
    con.execute("CREATE INDEX ix_doc ON documento (cd_cvm, doc, dt_refer)")
    con.execute("CREATE INDEX ix_sub ON subconta (cd_cvm, doc, dt_refer)")
    con.execute("CREATE INDEX ix_jl ON juros_linha (cd_cvm, doc, dt_refer)")
    con.commit()
    # conferência com fundamentos.sqlite (só leitura): desp_fin acumulado, ÚLTIMO, mesma versão e base
    con.execute("ATTACH DATABASE ? AS f", ("file:%s?mode=ro" % FUND,))
    tot, iguais, sem = con.execute(
        "SELECT COUNT(*), SUM(abs(x.desp_fin - i.valor) <= 1 + 1e-9*abs(i.valor)), SUM(x.desp_fin IS NULL) "
        "FROM f.item i JOIN f.documento d ON d.id=i.doc_id LEFT JOIN documento x ON x.cd_cvm=d.cd_cvm AND x.doc=d.doc "
        "AND x.dt_refer=d.dt_refer AND x.versao=d.versao AND x.basis=d.basis AND x.ordem='ult' "
        "AND x.tipo_periodo='acumulado' WHERE i.item='desp_fin' AND i.tipo_periodo='acumulado'").fetchone()
    t16, i16 = con.execute(
        "SELECT COUNT(*), SUM(abs(x.desp_fin - i.valor) <= 1 + 1e-9*abs(i.valor)) FROM f.item i JOIN f.documento d "
        "ON d.id=i.doc_id JOIN documento x ON x.cd_cvm=d.cd_cvm AND x.doc=d.doc AND x.dt_refer=d.dt_refer AND "
        "x.versao=d.versao AND x.basis=d.basis AND x.ordem='ult' AND x.tipo_periodo='acumulado' WHERE "
        "i.item='desp_fin' AND i.tipo_periodo='acumulado' AND d.dt_refer>='2016-01-01' AND d.tipo_plano='comercial'"
    ).fetchone()
    rt, ri = con.execute(
        "SELECT COUNT(*), SUM(x.dt_receb = d.dt_receb) FROM f.documento d JOIN documento x ON x.cd_cvm=d.cd_cvm AND "
        "x.doc=d.doc AND x.dt_refer=d.dt_refer AND x.versao=d.versao AND x.basis=d.basis AND x.ordem='ult' AND "
        "x.tipo_periodo='acumulado'").fetchone()
    conf = ("desp_fin = fundamentos (item desp_fin acumulado, mesma versão e base): %d/%d (%d sem linha aqui); "
            "comercial 2016+: %d/%d; dt_receb igual ao de fundamentos: %d/%d" % (iguais or 0, tot, sem or 0, i16 or 0,
                                                                                t16, ri or 0, rt))
    print(conf)
    con.execute("DETACH DATABASE f")
    meta = {"gerado_em": datetime.now().isoformat(timespec="seconds"), "programa": "pipeline/cvm_financeiro.py",
            "entradas": "\n".join(entradas), "conferencia_desp_fin": conf,
            "regras": __doc__[__doc__.index("Regras:"):].strip(), "linhas_documento": str(n)}
    con.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    con.commit()
    con.close()
    os.replace(tmp, SAIDA)
    print("gravado", SAIDA)


if __name__ == "__main__":
    sys.exit(main())
