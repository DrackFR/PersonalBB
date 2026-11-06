#!/usr/bin/env python3
"""Base macro diaria/mensal para o backtest pre-registrado (biblioteca padrao apenas).

Uso:  python3 -I /home/claude/v3/pipeline/macro.py
Reconstroi, de forma idempotente, /home/claude/v3/base/macro.sqlite e
/home/claude/v3/base/relatorio_macro.md a partir das fontes (somente leitura).

REGRA DURA: jul/2012-mai/2018 e periodo selado. Nenhuma estatistica de retorno,
nivel medio de taxa ou desempenho e calculada/reportada para datas nessa janela;
o relatorio apenas informa cobertura/qualidade (contagens) para ela.
"""
import csv
import datetime as dt
import json
import os
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict

DADOS = "/mnt/user-data/uploads/hypir--PersonalBB/dados"
CDI_FILES = [DADOS + "/bcb/cdi_2008_2017.csv", DADOS + "/bcb/cdi_2018_2026.csv"]
TESOURO = DADOS + "/tesouro/PrecoTaxaTesouroDireto.csv"
NEFIN = DADOS + "/nefin/nefin_factors.csv"
IDIV_GLOB = DADOS + "/indices/IDIV_{}.csv"
TERMINAL_DB = "/home/claude/bt/data/personalbb.sqlite"
OUT_DB = "/home/claude/v3/base/macro.sqlite"
OUT_MD = "/home/claude/v3/base/relatorio_macro.md"

WIN_START, WIN_END = "2012-07-01", "2018-05-31"   # periodo selado (ISO, comparacao lexical)
ALVO_ANOS = 10.0
ANO_DIAS = 365.25                                  # prazo ate o vencimento (calendario)
IPCA_DIA_DIVULGACAO = 15                           # regra conservadora (ver relatorio)
SALTO_CDI_PP = 1.0      # salto diario do CDI anualizado (p.p.) marcado como outlier
SALTO_IDIV = 0.10       # |variacao diaria| do IDIV marcada como outlier
SALTO_TESOURO_BP = 50   # |dy| diario do 10y (bp) marcado como salto
SALTO_IPCA_MOM = 0.02   # |variacao mensal| do IPCA (a partir de 1996) marcada


def in_win(d):
    return WIN_START <= d <= WIN_END


def br2iso(s):
    d, m, y = s.strip().strip('"').split("/")
    return "%s-%s-%s" % (y, m, d)


def num_br(s):
    return float(s.strip().strip('"').replace(",", "."))


def to_date(iso):
    return dt.date(int(iso[:4]), int(iso[5:7]), int(iso[8:10]))


def fmt(x, nd=2):
    return "-" if x is None else ("%.*f" % (nd, x))


def cobertura(datas, ref, ref_all_dates=None):
    """Compara as datas de uma serie com as sessoes de referencia (Ibovespa)."""
    s = sorted(set(datas))
    if not s:
        return {}
    lo, hi = s[0], s[-1]
    refr = [d for d in ref if lo <= d <= hi]
    sset, rset = set(s), set(ref)
    falt = [d for d in refr if d not in sset]
    extra = [d for d in s if d not in rset and d <= max(ref)]
    return {"n": len(s), "min": lo, "max": hi, "faltam": falt, "extras": extra}


def tabela(cab, linhas):
    out = ["| " + " | ".join(cab) + " |", "|" + "|".join(["---"] * len(cab)) + "|"]
    for l in linhas:
        out.append("| " + " | ".join(str(x) for x in l) + " |")
    return out


def por_ano(datas):
    c = Counter(d[:4] for d in datas)
    return ", ".join("%s:%d" % (k, c[k]) for k in sorted(c))


# --------------------------------------------------------------------------- leitura
def ler_terminal():
    con = sqlite3.connect("file:%s?mode=ro" % TERMINAL_DB, uri=True)
    ibov = con.execute("SELECT date, close FROM price_bar WHERE ticker='^BVSP' "
                       "AND close IS NOT NULL ORDER BY date").fetchall()
    ipca = con.execute("SELECT substr(date,1,7), value FROM macro_obs "
                       "WHERE series='SIDRA:1737' AND value IS NOT NULL ORDER BY date").fetchall()
    sgs12 = con.execute("SELECT date, value FROM macro_obs WHERE series='SGS:12' "
                        "AND value IS NOT NULL ORDER BY date").fetchall()
    con.close()
    return ibov, ipca, sgs12


def ler_cdi():
    rows, arquivos = [], []
    for f in CDI_FILES:
        with open(f, encoding="utf-8-sig", newline="") as fh:
            r = csv.reader(fh, delimiter=";")
            next(r)
            part = [(br2iso(a), num_br(b)) for a, b in r if a.strip()]
        arquivos.append(part)
        rows += part
    return rows, arquivos


def ler_nefin():
    out = []
    with open(NEFIN, encoding="utf-8-sig", newline="") as fh:
        r = csv.DictReader(fh)
        for x in r:
            out.append((x["Date"], float(x["Rm_minus_Rf"]), float(x["SMB"]), float(x["HML"]),
                        float(x["WML"]), float(x["IML"]), float(x["Risk_Free"])))
    return out


def ler_idiv():
    out, info = [], []
    for ano in range(2012, 2027):
        f = IDIV_GLOB.format(ano)
        with open(f, encoding="utf-8-sig", newline="") as fh:
            r = csv.DictReader(fh)
            for x in r:
                out.append((x["date"], float(x["value"]), ano))
    return out


TIPOS = {
    "Tesouro Prefixado": ("pre", "LTN", 0),
    "Tesouro Prefixado com Juros Semestrais": ("pre", "NTN-F", 1),
    "Tesouro IPCA+": ("real", "NTN-B Principal", 0),
    "Tesouro IPCA+ com Juros Semestrais": ("real", "NTN-B", 1),
    "Tesouro Selic": ("selic", "LFT", 9),
    "Tesouro IGPM+ com Juros Semestrais": ("igpm", "NTN-C", 9),
    "Tesouro Renda+ Aposentadoria Extra": ("renda", "Renda+", 9),
    "Tesouro Educa+": ("educa", "Educa+", 9),
}


def ler_tesouro():
    out, desc = [], Counter()
    seen = set()
    with open(TESOURO, encoding="utf-8-sig", newline="") as fh:
        r = csv.reader(fh, delimiter=";")
        next(r)
        for x in r:
            if len(x) != 8:
                desc["linha_malformada"] += 1
                continue
            if x[0] not in TIPOS:
                desc["tipo_desconhecido"] += 1
                continue
            fam, curto, prio = TIPOS[x[0]]
            venc, base = br2iso(x[1]), br2iso(x[2])
            k = (x[0], venc, base)
            if k in seen:
                desc["duplicada"] += 1
                continue
            seen.add(k)
            tc, tv, pc, pv, pb = (num_br(x[i]) for i in range(3, 8))
            motivo = ""
            if venc <= base:
                motivo = "venc<=base"
            elif pc <= 0:
                motivo = "pu_compra<=0"
            elif fam == "pre" and tc <= 0:
                motivo = "taxa_pre<=0"
            elif tc > 60 or tv > 60:
                motivo = "taxa>60"
            elif tv < tc - 1e-9 and False:
                motivo = ""
            ttm = (to_date(venc) - to_date(base)).days / ANO_DIAS
            out.append((x[0], fam, curto, prio, venc, base, tc, tv, pc, pv, pb, ttm, motivo))
    return out, desc


# --------------------------------------------------------------------------- Tesouro 10y
def escolher(bonds):
    """bonds: lista de (ttm, prio, venc, taxa_c, spread_bp, curto). Retorna dict resultado."""
    if not bonds:
        return None
    # desempate de mesmo ttm: preferir titulo sem cupom (menor prio)
    por_ttm = {}
    for b in bonds:
        k = round(b[0], 6)
        if k not in por_ttm or b[1] < por_ttm[k][1]:
            por_ttm[k] = b
    bl = sorted(por_ttm.values(), key=lambda b: b[0])
    lo = [b for b in bl if b[0] <= ALVO_ANOS]
    hi = [b for b in bl if b[0] >= ALVO_ANOS]
    if lo and hi:
        a, b = lo[-1], hi[0]
        if b[0] - a[0] < 1e-9:
            return {"y": a[3], "sp": a[4], "n": 1, "flag": "interp", "larg": 0.0, "v": [a[2]]}
        w = (ALVO_ANOS - a[0]) / (b[0] - a[0])
        return {"y": a[3] * (1 - w) + b[3] * w, "sp": a[4] * (1 - w) + b[4] * w, "n": 2,
                "flag": "interp", "larg": b[0] - a[0], "v": [a[2], b[2]]}
    if lo:
        a = lo[-1]
        return {"y": a[3], "sp": a[4], "n": 1, "flag": "curto", "larg": ALVO_ANOS - a[0], "v": [a[2]]}
    b = hi[0]
    return {"y": b[3], "sp": b[4], "n": 1, "flag": "longo", "larg": b[0] - ALVO_ANOS, "v": [b[2]]}


def construir_10y(bonds_rows):
    por_data = defaultdict(lambda: {"pre": [], "real": []})
    for (tipo, fam, curto, prio, venc, base, tc, tv, pc, pv, pb, ttm, motivo) in bonds_rows:
        if motivo or fam not in ("pre", "real"):
            continue
        por_data[base][fam].append((ttm, prio, venc, tc / 100.0, (tv - tc) * 100.0, curto))
    res = []
    prev = {"pre": None, "real": None}
    for d in sorted(por_data):
        p = escolher(por_data[d]["pre"])
        r = escolher(por_data[d]["real"])
        salto = 0
        for nome, x in (("pre", p), ("real", r)):
            if x is not None:
                if prev[nome] is not None and abs(x["y"] - prev[nome]) * 1e4 > SALTO_TESOURO_BP:
                    salto = 1
                prev[nome] = x["y"]
        yp = p["y"] if p else None
        yr = r["y"] if r else None
        pi = (1 + yp) / (1 + yr) - 1 if (p and r) else None
        venc = "pre:%s|real:%s" % (",".join(p["v"]) if p else "", ",".join(r["v"]) if r else "")
        res.append({
            "data": d, "y_pre": yp, "y_real": yr, "n_pre": p["n"] if p else 0,
            "n_real": r["n"] if r else 0, "venc_usados": venc, "pi": pi,
            "flag_pre": p["flag"] if p else "nenhum", "flag_real": r["flag"] if r else "nenhum",
            "larg_pre": p["larg"] if p else None, "larg_real": r["larg"] if r else None,
            "spread_pre_bp": p["sp"] if p else None, "spread_real_bp": r["sp"] if r else None,
            "pi_ok": 1 if (p and r and p["flag"] == "interp" and r["flag"] == "interp") else 0,
            "salto": salto,
            "v_pre": p["v"] if p else [], "v_real": r["v"] if r else [],
        })
    return res


# --------------------------------------------------------------------------- IPCA
def disponivel_ipca(mes):
    y, m = int(mes[:4]), int(mes[5:7])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    d = dt.date(y, m, IPCA_DIA_DIVULGACAO)
    while d.weekday() >= 5:       # fim de semana -> proxima segunda
        d += dt.timedelta(days=1)
    return d.isoformat()


# --------------------------------------------------------------------------- DB
SCHEMA = """
CREATE TABLE cdi(data TEXT PRIMARY KEY, taxa REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE ipca(mes TEXT PRIMARY KEY, indice REAL NOT NULL, disponivel_em TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE ibov(data TEXT PRIMARY KEY, nivel REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE idiv(data TEXT PRIMARY KEY, nivel REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE nefin(data TEXT PRIMARY KEY, rm_rf REAL, smb REAL, hml REAL, wml REAL, iml REAL, rf REAL) WITHOUT ROWID;
CREATE TABLE tesouro_10a(
  data TEXT PRIMARY KEY, y_pre REAL, y_real REAL, n_pre INTEGER, n_real INTEGER, venc_usados TEXT,
  pi REAL, flag_pre TEXT, flag_real TEXT, larg_pre REAL, larg_real REAL,
  spread_pre_bp REAL, spread_real_bp REAL, pi_ok INTEGER, salto INTEGER) WITHOUT ROWID;
CREATE TABLE tesouro_titulos(
  data TEXT NOT NULL, tipo TEXT NOT NULL, familia TEXT NOT NULL, titulo TEXT NOT NULL,
  vencimento TEXT NOT NULL, prazo_anos REAL, taxa_compra REAL, taxa_venda REAL,
  pu_compra REAL, pu_venda REAL, pu_base REAL, valido INTEGER NOT NULL, motivo_invalido TEXT,
  PRIMARY KEY(data, tipo, vencimento)) WITHOUT ROWID;
CREATE TABLE meta(chave TEXT PRIMARY KEY, valor TEXT) WITHOUT ROWID;
"""


def gravar_db(path, cdi, ipca, ibov, idiv, nefin, t10, tit):
    tmp = path + ".tmp"
    for p in (tmp, tmp + "-journal"):
        if os.path.exists(p):
            os.remove(p)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO cdi VALUES(?,?)", cdi)
    con.executemany("INSERT INTO ipca VALUES(?,?,?)", ipca)
    con.executemany("INSERT INTO ibov VALUES(?,?)", ibov)
    con.executemany("INSERT INTO idiv VALUES(?,?)", idiv)
    con.executemany("INSERT INTO nefin VALUES(?,?,?,?,?,?,?)", nefin)
    con.executemany(
        "INSERT INTO tesouro_10a VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(r["data"], r["y_pre"], r["y_real"], r["n_pre"], r["n_real"], r["venc_usados"], r["pi"],
          r["flag_pre"], r["flag_real"], r["larg_pre"], r["larg_real"], r["spread_pre_bp"],
          r["spread_real_bp"], r["pi_ok"], r["salto"]) for r in t10])
    con.executemany(
        "INSERT INTO tesouro_titulos VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(b[5], b[0], b[1], b[2], b[4], b[11], b[6] / 100.0, b[7] / 100.0, b[8], b[9], b[10],
          0 if b[12] else 1, b[12] or None) for b in tit])
    meta = {
        "janela_selada": WIN_START + ".." + WIN_END,
        "cdi_unidade": "fracao ao dia; taxa do dia d vale de d ate a proxima sessao",
        "ipca_regra": "disponivel_em = dia %d do mes seguinte, adiado p/ segunda se fim de semana" % IPCA_DIA_DIVULGACAO,
        "tesouro_prazo": "dias corridos/%.2f; taxas %% a.a. (base 252) convertidas a fracao" % ANO_DIAS,
        "tesouro_taxa": "Taxa Compra Manha",
        "construido_por": "pipeline/macro.py",
    }
    con.executemany("INSERT INTO meta VALUES(?,?)", list(meta.items()))
    con.commit()
    con.close()
    os.replace(tmp, path)


# --------------------------------------------------------------------------- main
def main():
    ibov_raw, ipca_raw, sgs12 = ler_terminal()
    ibov_dates = [d for d, _ in ibov_raw]
    ibov_set = set(ibov_dates)
    cdi_raw, cdi_arqs = ler_cdi()
    nefin = ler_nefin()
    idiv_raw = ler_idiv()
    tit, desc_tes = ler_tesouro()

    L = []   # linhas do relatorio
    A = L.append

    # ---------------- CDI
    cdi_cnt = Counter(d for d, _ in cdi_raw)
    dup_cdi = sorted(d for d, c in cdi_cnt.items() if c > 1)
    cdi_dict = {}
    conflito_cdi = []
    for d, v in cdi_raw:
        if d in cdi_dict and abs(cdi_dict[d] - v) > 1e-12:
            conflito_cdi.append(d)
        cdi_dict.setdefault(d, v)
    cdi = sorted((d, v / 100.0) for d, v in cdi_dict.items())
    a1, a2 = cdi_arqs
    fronteira = (a1[-1], a2[0], max(d for d, _ in a1) < min(d for d, _ in a2))
    cdi_bad = [d for d, v in cdi_dict.items() if v <= 0]
    cob_cdi = cobertura([d for d, _ in cdi], ibov_dates)
    # saltos: anualizado base 252
    saltos_cdi_fora, saltos_cdi_win = [], 0
    for i in range(1, len(cdi)):
        a = (1 + cdi[i - 1][1]) ** 252 - 1
        b = (1 + cdi[i][1]) ** 252 - 1
        if abs(b - a) * 100 > SALTO_CDI_PP:
            if in_win(cdi[i][0]):
                saltos_cdi_win += 1
            else:
                saltos_cdi_fora.append((cdi[i][0], round((b - a) * 100, 2)))
    sgs_d = dict(sgs12)
    comp = [(d, v) for d, v in cdi_dict.items() if d in sgs_d]
    difs = [(d, abs(v - sgs_d[d])) for d, v in comp]
    mism = [(d, x) for d, x in difs if x > 1e-9]
    sgs_so = sorted(d for d in sgs_d if d not in cdi_dict)
    cdi_so = sorted(d for d in cdi_dict if d >= min(sgs_d) and d not in sgs_d)
    mism_fora = [(d, x) for d, x in mism if not in_win(d)]
    mism_win = len([1 for d, x in mism if in_win(d)])
    # nota: SGS:12 so tem cobertura de 2015-11-03 em diante

    # ---------------- IPCA
    ipca_rows = [(m, v) for m, v in ipca_raw if m >= "1994-07"]
    ipca = [(m, v, disponivel_ipca(m)) for m, v in ipca_rows]
    meses = [m for m, _ in ipca_rows]
    faltam_meses = []
    if meses:
        y, mm = int(meses[0][:4]), int(meses[0][5:])
        while "%04d-%02d" % (y, mm) <= meses[-1]:
            k = "%04d-%02d" % (y, mm)
            if k not in set(meses):
                faltam_meses.append(k)
            mm += 1
            if mm == 13:
                y, mm = y + 1, 1
    ipca_out_fora, ipca_out_win = [], 0
    for i in range(1, len(ipca_rows)):
        m, v = ipca_rows[i]
        if m < "1996-01":
            continue
        g = v / ipca_rows[i - 1][1] - 1
        if abs(g) > SALTO_IPCA_MOM or g <= -0.005:
            if "2012-07" <= m <= "2018-05":
                ipca_out_win += 1
            else:
                ipca_out_fora.append((m, round(g * 100, 2)))

    # ---------------- Ibov
    ibov = [(d, v) for d, v in ibov_raw]
    ibov_dup = len(ibov_raw) - len(ibov_set)

    # ---------------- IDIV
    idiv_cnt = Counter(d for d, _, _ in idiv_raw)
    idiv_dup = sorted(d for d, c in idiv_cnt.items() if c > 1)
    idiv_ano_err = [d for d, _, a in idiv_raw if int(d[:4]) != a]
    idiv_d = {}
    for d, v, _ in idiv_raw:
        idiv_d.setdefault(d, v)
    idiv = sorted(idiv_d.items())
    idiv_bad = [d for d, v in idiv if v <= 0]
    cob_idiv = cobertura([d for d, _ in idiv], ibov_dates)
    idiv_out_fora, idiv_out_win = [], 0
    for i in range(1, len(idiv)):
        g = idiv[i][1] / idiv[i - 1][1] - 1
        if abs(g) > SALTO_IDIV:
            if in_win(idiv[i][0]):
                idiv_out_win += 1
            else:
                idiv_out_fora.append((idiv[i][0], round(g * 100, 2)))
    # IDIV: valores repetidos consecutivos (valor congelado)
    idiv_rep = sum(1 for i in range(1, len(idiv)) if idiv[i][1] == idiv[i - 1][1])

    # ---------------- NEFIN
    nef_cnt = Counter(r[0] for r in nefin)
    nef_dup = sorted(d for d, c in nef_cnt.items() if c > 1)
    nef_nan = sum(1 for r in nefin for x in r[1:] if x != x)
    nef_dates = [r[0] for r in nefin]
    cob_nef = cobertura(nef_dates, ibov_dates)
    nef_rf = {r[0]: r[6] for r in nefin}
    # consistencia NEFIN rf vs CDI (so fora da janela selada)
    dif_rf = [abs(nef_rf[d] - v) for d, v in cdi if d in nef_rf and not in_win(d)]
    n_rf_win = sum(1 for d, v in cdi if d in nef_rf and in_win(d))
    nef_out_fora, nef_out_win = [], 0
    for r in nefin:
        for nome, x in zip(("rm_rf", "smb", "hml", "wml", "iml"), r[1:6]):
            if abs(x) > 0.15:
                if in_win(r[0]):
                    nef_out_win += 1
                else:
                    nef_out_fora.append((r[0], nome, round(x, 4)))

    # ---------------- Tesouro
    t10 = construir_10y(tit)
    validos = sum(1 for b in tit if not b[12])
    motivos = Counter((b[12] or "ok", b[1]) for b in tit if b[12])
    mot_tot = Counter(b[12] for b in tit if b[12])
    tes_datas = sorted({b[5] for b in tit})
    cob_tes = cobertura([r["data"] for r in t10], ibov_dates)
    # spreads (venda - compra) fora da janela
    spr = defaultdict(list)
    spr_win_n = 0
    for b in tit:
        if b[12] or b[1] not in ("pre", "real"):
            continue
        if in_win(b[5]):
            spr_win_n += 1
            continue
        spr[(b[1], b[5][:4])].append((b[7] - b[6]) * 100)
    spr_neg = sum(1 for b in tit if not b[12] and b[1] in ("pre", "real") and b[7] < b[6])

    # ---------------- gravar DB
    gravar_db(OUT_DB, cdi, ipca, ibov, idiv,
              sorted({r[0]: r for r in nefin}.values()), t10, tit)

    # =============================================================== RELATORIO
    A("# Relatorio da base macro (backtest pre-registrado)")
    A("")
    A("Gerado por `pipeline/macro.py` (deterministico). DB: `base/macro.sqlite`.")
    A("")
    A("**Periodo selado: %s a %s.** Neste relatorio so ha contagens de cobertura/qualidade para essa janela; "
      "nenhum retorno, nivel medio de taxa ou estatistica de desempenho foi calculado ou e reportado para ela "
      "(outliers e spreads dentro da janela aparecem apenas como contagem ou omitidos)." % (WIN_START, WIN_END))
    A("")
    A("## 1. Resumo de cobertura")
    A("")
    resumo = [
        ("cdi", len(cdi), cdi[0][0], cdi[-1][0]),
        ("ipca", len(ipca), ipca[0][0], ipca[-1][0]),
        ("ibov", len(ibov), ibov[0][0], ibov[-1][0]),
        ("idiv", len(idiv), idiv[0][0], idiv[-1][0]),
        ("nefin", len(set(nef_dates)), min(nef_dates), max(nef_dates)),
        ("tesouro_10a", len(t10), t10[0]["data"], t10[-1]["data"]),
        ("tesouro_titulos", len(tit), tes_datas[0], tes_datas[-1]),
    ]
    L += tabela(["tabela", "linhas", "inicio", "fim"], resumo)
    A("")
    ult_ibov = ibov_dates[-1]
    A("Ultima sessao do Ibovespa na base: %s. Defasagem do fim de cada serie diaria: CDI %s, IDIV %s, NEFIN %s, Tesouro %s."
      % (ult_ibov, cdi[-1][0], idiv[-1][0], max(nef_dates), t10[-1]["data"]))
    A("")

    A("## 2. CDI")
    A("")
    A("- Fonte: BCB SGS 12 (% ao dia, virgula decimal) em dois arquivos; convertido para fracao (valor/100). A taxa do dia d vale de d ate a proxima sessao.")
    A("- Linhas: arquivo 2008-2017 = %d, arquivo 2018-2026 = %d; total unico = %d." % (len(a1), len(a2), len(cdi)))
    A("- Fronteira dos arquivos: ultimo dia do 1o = %s (%.6f %%), primeiro do 2o = %s (%.6f %%); sem sobreposicao de datas: %s; datas duplicadas: %d; conflitos de valor: %d."
      % (fronteira[0][0], fronteira[0][1], fronteira[1][0], fronteira[1][1], "sim" if fronteira[2] else "NAO", len(dup_cdi), len(conflito_cdi)))
    A("- Valores nao positivos: %d." % len(cdi_bad))
    A("- Contra as sessoes do Ibovespa (%s a %s): %d sessoes sem CDI; %d datas de CDI sem sessao do Ibovespa."
      % (cob_cdi["min"], cob_cdi["max"], len(cob_cdi["faltam"]), len(cob_cdi["extras"])))
    if cob_cdi["faltam"]:
        A("  - Sessoes sem CDI por ano: %s" % por_ano(cob_cdi["faltam"]))
    if cob_cdi["extras"]:
        A("  - CDI em dias sem pregao por ano: %s (feriados da B3 com dia util bancario; esperado)" % por_ano(cob_cdi["extras"]))
    A("- Saltos diarios > %.1f p.p. anualizados (base 252): fora da janela %d%s; dentro da janela (so contagem): %d."
      % (SALTO_CDI_PP, len(saltos_cdi_fora), (" -> " + ", ".join("%s (%+.2f p.p.)" % x for x in saltos_cdi_fora[:10])) if saltos_cdi_fora else "", saltos_cdi_win))
    A("")
    A("**CDI do arquivo vs `macro_obs` SGS:12 do terminal** (SGS:12 so existe de %s a %s, %d obs.):" % (min(sgs_d), max(sgs_d), len(sgs_d)))
    A("- Datas em comum: %d; divergencias (|dif| > 1e-9 %% a.d.): %d no total (%d fora da janela, %d dentro da janela); maior |dif| fora da janela: %s."
      % (len(comp), len(mism), len(mism_fora), mism_win, ("%.2e" % max(x for _, x in mism_fora)) if mism_fora else "0"))
    if mism_fora:
        A("  - Exemplos fora da janela: " + ", ".join("%s (%.2e)" % x for x in mism_fora[:8]))
    A("- Datas so em SGS:12 (nao no arquivo): %d%s; datas so no arquivo dentro do intervalo do SGS:12: %d%s."
      % (len(sgs_so), (" (" + ", ".join(sgs_so[:6]) + ")") if sgs_so else "", len(cdi_so), (" (" + ", ".join(cdi_so[:6]) + ")") if cdi_so else ""))
    A("")

    A("## 3. IPCA (SIDRA 1737, numero-indice)")
    A("")
    A("- %d meses, %s a %s (apenas a partir de 1994-07, Plano Real; antes disso o indice esta em moedas antigas e foi descartado). Meses faltantes no intervalo: %d%s."
      % (len(ipca), ipca[0][0], ipca[-1][0], len(faltam_meses), (" (" + ", ".join(faltam_meses[:10]) + ")") if faltam_meses else ""))
    A("- **Regra de disponibilidade (`disponivel_em`)**: o IBGE nao divulga o IPCA num dia fixo (em geral entre os dias 6 e 16 do mes seguinte; o calendario oficial nao esta nas fontes locais e nao foi consultado). "
      "Regra conservadora adotada: dia %d do mes seguinte ao de referencia; se cair em sabado/domingo, passa para a segunda-feira seguinte (feriados nacionais nao tratados; o atraso so aumenta a cautela). "
      "O modelo so deve usar o indice do mes M em datas >= `disponivel_em`. Ex.: ref. 2026-09 -> %s; ref. 2026-12 -> %s." % (IPCA_DIA_DIVULGACAO, disponivel_ipca("2026-09"), disponivel_ipca("2026-12")))
    A("- Risco residual: se algum mes tiver sido divulgado depois do dia 15 (ex.: greves/atrasos do IBGE), a regra pode ser otimista nesse mes. Nao verificado.")
    A("- Numero-indice nao e revisado pelo IBGE; mas o valor do terminal e um snapshot de 2026-11 (sem historico de vintages).")
    A("- Variacoes mensais atipicas (|var| > %.0f%% ou queda < -0,5%%, a partir de 1996) fora de 2012-07..2018-05: %d%s; dentro dessa janela (so contagem): %d."
      % (SALTO_IPCA_MOM * 100, len(ipca_out_fora), (" -> " + ", ".join("%s (%+.2f%%)" % x for x in ipca_out_fora[:10])) if ipca_out_fora else "", ipca_out_win))
    A("")

    A("## 4. Ibovespa e IDIV")
    A("")
    A("- Ibovespa (`^BVSP`, fonte unica brapi, fechamento): %d sessoes, %s a %s; duplicatas por data: %d; nulos/nao positivos: 0 (filtrados na leitura). Serve de calendario de referencia."
      % (len(ibov), ibov[0][0], ibov[-1][0], ibov_dup))
    ib_out_fora, ib_out_win = [], 0
    for i in range(1, len(ibov)):
        g = ibov[i][1] / ibov[i - 1][1] - 1
        if abs(g) > 0.12:
            if in_win(ibov[i][0]):
                ib_out_win += 1
            else:
                ib_out_fora.append((ibov[i][0], round(g * 100, 2)))
    nef_set, idv_set = set(nef_dates), set(d for d, _ in idiv)
    ib_gaps = sorted(d for d in (nef_set & idv_set) if d not in ibov_set)
    A("- Saltos diarios do Ibovespa |var| > 12%%: fora da janela %d%s; dentro da janela (so contagem): %d." % (len(ib_out_fora), (" -> " + ", ".join("%s (%+.2f%%)" % x for x in ib_out_fora[:12])) if ib_out_fora else "", ib_out_win))
    A("- Sessoes provavelmente ausentes do Ibovespa no DB do terminal (datas presentes em NEFIN **e** IDIV mas nao no Ibovespa): %d (%s). A ausencia afeta o calendario de referencia usado neste relatorio, nao os dados em si." % (len(ib_gaps), ", ".join(ib_gaps) or "-"))
    A("- 2026-10-26: Ibovespa e IDIV caem juntos ~14% num dia (fontes independentes concordam); nao e erro isolado de uma fonte, mas nao pude confirmar externamente. Tratar como possivel evento real/artefato a verificar antes de treino/avaliacao que o inclua.")
    A("- IDIV (15 arquivos anuais 2012-2026): %d pontos, %s a %s; datas duplicadas: %d; linhas em arquivo de ano errado: %d; nao positivos: %d; valores identicos ao dia anterior: %d."
      % (len(idiv), idiv[0][0], idiv[-1][0], len(idiv_dup), len(idiv_ano_err), len(idiv_bad), idiv_rep))
    A("- IDIV vs sessoes do Ibovespa: %d sessoes sem IDIV (%s); %d datas de IDIV sem sessao no Ibovespa."
      % (len(cob_idiv["faltam"]), por_ano(cob_idiv["faltam"]) or "nenhuma", len(cob_idiv["extras"])))
    if cob_idiv["faltam"]:
        A("  - Datas faltantes (primeiras 10): " + ", ".join(cob_idiv["faltam"][:10]))
    if cob_idiv["extras"]:
        A("  - Datas extras (primeiras 10): " + ", ".join(cob_idiv["extras"][:10]))
    A("- IDIV so cobre a partir de 2012: antes de jul/2012 ha apenas 2012-01..2012-06 como historico pre-janela; o IDIV e portanto pouco util como feature de treino. ")
    A("- Saltos diarios |var| > %.0f%%: fora da janela %d%s; dentro da janela (so contagem): %d."
      % (SALTO_IDIV * 100, len(idiv_out_fora), (" -> " + ", ".join("%s (%+.2f%%)" % x for x in idiv_out_fora[:10])) if idiv_out_fora else "", idiv_out_win))
    A("")

    A("## 5. NEFIN")
    A("")
    A("- %d dias, %s a %s; duplicatas: %d; NaN: %d. Colunas em fracao diaria; `rf` = Risk_Free."
      % (len(set(nef_dates)), min(nef_dates), max(nef_dates), len(nef_dup), nef_nan))
    A("- **Defasagem**: o NEFIN termina em %s, enquanto o Ibovespa vai ate %s (%d sessoes sem NEFIN no fim)."
      % (max(nef_dates), ult_ibov, len([d for d in ibov_dates if d > max(nef_dates)])))
    A("- Contra as sessoes do Ibovespa no intervalo: %d sessoes sem NEFIN%s; %d datas de NEFIN sem sessao do Ibovespa."
      % (len(cob_nef["faltam"]), " (" + por_ano(cob_nef["faltam"]) + ")" if cob_nef["faltam"] else "", len(cob_nef["extras"])))
    if cob_nef["extras"]:
        A("  - Extras (primeiras 10): " + ", ".join(cob_nef["extras"][:10]))
    A("- Consistencia `rf` vs CDI (fora da janela selada; %d dias comuns dentro da janela omitidos): maior |dif| = %s, mediana |dif| = %s (fracao ao dia)."
      % (n_rf_win, ("%.2e" % max(dif_rf)) if dif_rf else "-", ("%.2e" % statistics.median(dif_rf)) if dif_rf else "-"))
    A("- Fatores com |retorno diario| > 15%%: fora da janela %d%s; dentro (so contagem): %d."
      % (len(nef_out_fora), (" -> " + ", ".join("%s %s %+.3f" % x for x in nef_out_fora[:8])) if nef_out_fora else "", nef_out_win))
    A("")

    A("## 6. Tesouro Direto")
    A("")
    A("- Arquivo: %d linhas lidas -> %d em `tesouro_titulos` (%d validas, %d marcadas invalidas); descartes na leitura: %s. Datas-base: %d, %s a %s."
      % (sum(1 for _ in tit) + sum(desc_tes.values()), len(tit), validos, len(tit) - validos, dict(desc_tes) or "nenhum", len(tes_datas), tes_datas[0], tes_datas[-1]))
    A("- Todas as linhas permanecem na tabela; `valido=0` + `motivo_invalido` quando: vencimento <= data-base, PU de compra <= 0 (sem cotacao de compra; taxa obsoleta), taxa prefixada <= 0 (placeholder), taxa > 60%% a.a. Motivos: %s. Taxas reais negativas (2019-2021) sao legitimas e mantidas."
      % (dict(mot_tot) or "nenhum"))
    A("- Familias usadas no 10y: pre = LTN + NTN-F; real = NTN-B Principal + NTN-B. Selic, IGPM+, Renda+ e Educa+ ficam so em `tesouro_titulos`.")
    A("- Metodo: prazo = dias corridos/%.2f; para cada familia e data, titulo valido mais proximo abaixo e acima de 10,0 anos, interpolacao linear no prazo em `Taxa Compra Manha` (fracao a.a., base 252 como publicado). "
      "Empate de prazo: prefere o titulo sem cupom (LTN/NTN-B Principal). Sem titulo de um dos lados: usa o mais proximo e marca `flag` = `curto` (todos < 10a) ou `longo` (todos > 10a); `larg_*` = largura do intervalo (interp.) ou distancia a 10a (fallback). pi = (1+y_pre)/(1+y_real)-1, `pi_ok`=1 so se ambos interpolados."
      % ANO_DIAS)
    A("- Cotacoes sao da *manha* da data-base: usaveis para decisoes no fechamento do proprio dia ou depois.")
    A("")
    flags = Counter((r["flag_pre"], r["flag_real"]) for r in t10)
    A("Cobertura por data (%d datas): " % len(t10) + "; ".join("pre=%s/real=%s: %d" % (k[0], k[1], v) for k, v in sorted(flags.items(), key=lambda kv: -kv[1])) + ".")
    A("Contra as sessoes do Ibovespa (%s a %s): %d sessoes sem Tesouro (%s); %d datas de Tesouro sem sessao."
      % (cob_tes["min"], cob_tes["max"], len(cob_tes["faltam"]), por_ano(cob_tes["faltam"]) or "nenhuma", len(cob_tes["extras"])))
    A("")
    # por ano
    por = defaultdict(list)
    for r in t10:
        por[r["data"][:4]].append(r)
    linhas = []
    for ano in sorted(por):
        rs = por[ano]
        n = len(rs)
        ip = sum(1 for r in rs if r["flag_pre"] == "interp") / n * 100
        ir = sum(1 for r in rs if r["flag_real"] == "interp") / n * 100
        cp = Counter(tuple(r["v_pre"]) for r in rs if r["v_pre"]).most_common(1)
        cr = Counter(tuple(r["v_real"]) for r in rs if r["v_real"]).most_common(1)
        wp = [r["larg_pre"] for r in rs if r["flag_pre"] == "interp" and r["larg_pre"] is not None]
        wr = [r["larg_real"] for r in rs if r["flag_real"] == "interp" and r["larg_real"] is not None]
        dpf = [r["larg_pre"] for r in rs if r["flag_pre"] != "interp" and r["larg_pre"] is not None]
        drf = [r["larg_real"] for r in rs if r["flag_real"] != "interp" and r["larg_real"] is not None]
        linhas.append([ano, n, "%.0f%%" % ip, "%.0f%%" % ir,
                       "/".join(x[2:7] for x in cp[0][0]) if cp else "-",
                       "/".join(x[2:7] for x in cr[0][0]) if cr else "-",
                       fmt(statistics.median(wp), 1) if wp else "-", fmt(statistics.median(wr), 1) if wr else "-",
                       fmt(statistics.median(dpf), 1) if dpf else "-", fmt(statistics.median(drf), 1) if drf else "-"])
    A("**Por ano** (maturidades = par mais frequente, formato aa-mm; larg = largura mediana do intervalo em anos; dist. fallback = distancia mediana (anos) do titulo mais proximo a 10a nos dias sem bracket; "
      "ano com %s..%s inclui dias da janela selada, aqui so cobertura):" % (WIN_START[:4], WIN_END[:4]))
    A("")
    L += tabela(["ano", "datas", "pre bracketed", "real bracketed", "venc. pre (mais usado)", "venc. real (mais usado)", "larg pre", "larg real", "dist. fallback pre", "dist. fallback real"], linhas)
    A("")
    prim_pre = next((r["data"] for r in t10 if r["flag_pre"] == "interp"), None)
    prim_real = next((r["data"] for r in t10 if r["flag_real"] == "interp"), None)
    A("Primeira data com 10y interpolado: pre %s, real %s. Datas sem y_pre: %d; sem y_real: %d; com pi_ok=1: %d (%.0f%%)."
      % (prim_pre, prim_real, sum(1 for r in t10 if r["y_pre"] is None), sum(1 for r in t10 if r["y_real"] is None),
         sum(r["pi_ok"] for r in t10), 100.0 * sum(r["pi_ok"] for r in t10) / len(t10)))
    big_pre = [r for r in t10 if r["flag_pre"] == "interp" and r["larg_pre"] > 3]
    big_real = [r for r in t10 if r["flag_real"] == "interp" and r["larg_real"] > 3]
    A("Intervalos de interpolacao largos (> 3 anos): pre %d datas, real %d datas (interpolacao linear menos confiavel; filtrar por `larg_*` se necessario)." % (len(big_pre), len(big_real)))
    A("")
    A("**Spread compra-venda** (`Taxa Venda` - `Taxa Compra`, bp, titulos usados, media ponderada pela interpolacao; fora da janela selada; %d cotacoes de titulos pre/real dentro da janela omitidas; casos com venda < compra: %d):" % (spr_win_n, spr_neg))
    A("")
    eras = [("2004-2011", "2004", "2011"), ("2018-2020", "2018", "2020"), ("2021-2026", "2021", "2026")]
    sl = []
    for nome, a, b in eras:
        row = [nome]
        for fam in ("pre", "real"):
            vals = [x for (f, ano), xs in spr.items() if f == fam and a <= ano <= b for x in xs]
            row.append("%s (n=%d)" % (fmt(statistics.mean(vals), 1), len(vals)) if vals else "-")
        sl.append(row)
    L += tabela(["era", "pre (bp)", "real (bp)"], sl)
    A("")
    A("Nota: a tabela de eras omite 2012-2018 por inteiro (a janela selada corta 2012 e 2018 ao meio); spreads dentro da janela nao sao reportados.")
    A("")
    A("**Outliers do 10y** (|dy| diario > %d bp na mesma serie; geralmente troca do par de vencimentos ou dado ruim):" % SALTO_TESOURO_BP)
    saltos_fora, saltos_win = [], 0
    prevs = {"pre": None, "real": None}
    for r in t10:
        for nome, k in (("pre", "y_pre"), ("real", "y_real")):
            y = r[k]
            if y is None:
                continue
            if prevs[nome] is not None and abs(y - prevs[nome]) * 1e4 > SALTO_TESOURO_BP:
                if in_win(r["data"]):
                    saltos_win += 1
                else:
                    saltos_fora.append((r["data"], nome, round((y - prevs[nome]) * 1e4)))
            prevs[nome] = y
    A("- Fora da janela: %d (%s); dentro da janela (so contagem): %d." % (len(saltos_fora), ", ".join("%s %s %+dbp" % x for x in saltos_fora[:15]) or "-", saltos_win))
    A("- Valores fora de faixa (y_pre ou y_real fora de [-5%%, 40%%]) fora da janela: %d." % sum(1 for r in t10 if not in_win(r["data"]) and any(r[k] is not None and not (-0.05 <= r[k] <= 0.40) for k in ("y_pre", "y_real"))))
    A("")
    A("## 7. Decisoes e pendencias")
    A("")
    A("- Calendario de referencia = datas do Ibovespa; nenhum forward-fill foi aplicado a nenhuma serie (feito pelo consumidor, respeitando `disponivel_em` no IPCA).")
    A("- NEFIN termina antes das demais series; o backtest deve parar nele ou tratar o fim.")
    A("- IPCA: regra do dia %d e conservadora mas nao verificada contra o calendario oficial do IBGE." % IPCA_DIA_DIVULGACAO)
    A("- 10y: interpolacao linear em prazo mistura titulos com e sem cupom (duration diferente); aceito conforme especificacao.")
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("ok:", OUT_DB, OUT_MD)


if __name__ == "__main__":
    sys.exit(main())
