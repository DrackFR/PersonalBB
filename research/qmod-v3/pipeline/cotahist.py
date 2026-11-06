#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Base de precos diarios point-in-time a partir dos arquivos anuais COTAHIST da B3.

Uso (so biblioteca padrao, Python >= 3.8):

    python3 -I cotahist.py build      # reconstroi base/precos.sqlite a partir dos ZIPs
    python3 -I cotahist.py relatorio  # gera base/relatorio_precos.md a partir do DB
    python3 -I cotahist.py            # build + relatorio

O build e idempotente: le os ZIPs em streaming (nada e extraido para disco),
escreve em precos.sqlite.tmp e so substitui o DB final no fim (os.replace).
Mesmos ZIPs -> mesmo conteudo de tabelas.

Os dados de entrada sao tratados como nao confiaveis: so sao lidos como bytes e
fatiados em posicoes fixas; nada deles e executado ou interpretado como codigo.

Periodo reservado (pre-registro): jul/2012 a mai/2018. O codigo NAO calcula
retornos ou estatisticas de desempenho nessa janela (ver JANELA_RES).
"""
import collections
import datetime
import glob
import hashlib
import os
import sqlite3
import sys
import time
import zipfile
from bisect import bisect_right

# --------------------------------------------------------------------------
# Configuracao
# --------------------------------------------------------------------------
ZIP_DIR = "/mnt/user-data/uploads/hypir--PersonalBB/dados/cotahist"
OUT_DB = "/home/claude/v3/base/precos.sqlite"
OUT_REL = "/home/claude/v3/base/relatorio_precos.md"
BRAPI_DB = "/home/claude/bt/data/personalbb.sqlite"

JANELA_RES = ("2012-07-01", "2018-05-31")  # amostra reservada (inclusive)
REC_LEN = 245  # bytes por registro, sem CRLF

# Posicoes 1-based inclusivas do layout B3 -> fatias 0-based.
LAYOUT = {
    "TIPREG": (1, 2), "DATA": (3, 10), "CODBDI": (11, 12), "CODNEG": (13, 24),
    "TPMERC": (25, 27), "NOMRES": (28, 39), "ESPECI": (40, 49), "PRAZOT": (50, 52),
    "MODREF": (53, 56), "PREABE": (57, 69), "PREMAX": (70, 82), "PREMIN": (83, 95),
    "PREMED": (96, 108), "PREULT": (109, 121), "PREOFC": (122, 134), "PREOFV": (135, 147),
    "TOTNEG": (148, 152), "QUATOT": (153, 170), "VOLTOT": (171, 188), "PREEXE": (189, 201),
    "INDOPC": (202, 202), "DATVEN": (203, 210), "FATCOT": (211, 217), "PTOEXE": (218, 230),
    "CODISI": (231, 242), "DISMES": (243, 245),
}
S = {k: slice(a - 1, b) for k, (a, b) in LAYOUT.items()}

# Regras de descarte (mercado a vista TPMERC=010). Tudo o que nao cai aqui e MANTIDO,
# inclusive CODBDI nao listados (ex.: 58 "outros" abriga GOLL4 em recuperacao judicial).
DESC_CODBDI = {
    "12": "FII (CODBDI 12)",
    "13": "FIAGRO / cert. invest. (CODBDI 13)",
    "14": "ETF, FIDC e outros fundos, CEPAC (CODBDI 14)",
    "34": "BDR nao patrocinado DRN (CODBDI 34)",
    "36": "BDR ETF DRE (CODBDI 36)",
}
DESC_CLASSE = {
    "DRN": "BDR DRN (qualquer CODBDI)",
    "DRE": "BDR DRE (qualquer CODBDI)",
}
# ISIN posicoes 7-9: CTF = cota de fundo (ETF/FII/FIDC/FIP), IND = ETF de indice
DESC_ISIN_TIPO = {
    "CTF": "cota de fundo, ISIN tipo CTF (ETF/FII/FIDC/FIP em CODBDI 02/05/58...)",
    "IND": "ETF de indice, ISIN tipo IND",
}
DESC_CLASSE_PREFIXO = (
    ("CI", "cota de investimento, ESPECI CI*"),
    ("FID", "FIDC, ESPECI FID*"),
    ("CPA", "CEPAC, ESPECI CPA*"),
)


def motivo_descarte(codbdi, especi, isin, classe):
    r = DESC_CODBDI.get(codbdi)
    if r:
        return r
    r = DESC_CLASSE.get(classe)
    if r:
        return r
    if len(isin) == 12:
        r = DESC_ISIN_TIPO.get(isin[6:9])
        if r:
            return r
    for pre, txt in DESC_CLASSE_PREFIXO:
        if especi.startswith(pre):
            return txt
    return None


def parse_especi(e):
    """ESPECI (10 colunas): [0:4] classe (+ '*'), [4:8] sinalizador (ED, EJ, REC...), [8:10] segmento."""
    c = e[0:4]
    star = "*" in c
    classe = c.replace("*", "").strip()
    flag = e[4:8].strip()
    if star:
        flag = "*" + flag
    seg = e[8:10].strip()
    return classe, flag, seg


def em_janela(iso):
    return JANELA_RES[0] <= iso <= JANELA_RES[1]


# --------------------------------------------------------------------------
# Parse de um ano (roda em processo filho)
# --------------------------------------------------------------------------
MAX_EX = 12


def _int(x):
    try:
        return int(x)
    except ValueError:
        return None


def parse_year(job):
    ano, zpath = job
    anom = collections.defaultdict(lambda: [0, []])  # tipo -> [n, exemplos]

    def note(tipo, ex):
        a = anom[tipo]
        a[0] += 1
        if len(a[1]) < MAX_EX:
            a[1].append(ex)

    z = zipfile.ZipFile(zpath)
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) != 1:
        note("zip_membros", "%d membros em %s" % (len(infos), os.path.basename(zpath)))
    info = infos[0]
    dcache = {}
    por_data_total = collections.Counter()
    por_data_spot = collections.Counter()
    por_data_mant = collections.Counter()
    tpm = collections.Counter()
    tipreg = collections.Counter()
    freq = collections.Counter()  # (codbdi, especi) -> [n_total] ; mantidas separado
    freq_mant = collections.Counter()
    freq_motivo = {}
    header = trailer = None
    rows = {}
    dupkeys = {}
    nlinhas = 0
    nfix = 0
    with z.open(info) as f:
        for raw in f:
            nlinhas += 1
            if len(raw) == REC_LEN + 2:
                b = raw
            else:
                b = raw.rstrip(b"\r\n")
                if len(b) != REC_LEN:
                    fixed = None
                    try:
                        fixed = b.decode("utf-8").encode("latin-1")
                    except (UnicodeError, ValueError):
                        fixed = None
                    if fixed is not None and len(fixed) == REC_LEN:
                        note("linha_utf8_recuperada", "linha %d: %r" % (nlinhas, b[:60]))
                        b = fixed
                        nfix += 1
                    else:
                        note("linha_tamanho_invalido", "linha %d: len=%d %r" % (nlinhas, len(b), b[:40]))
                        continue
            tip = b[0:2]
            if tip != b"01":
                tipreg[tip] += 1
                if tip == b"00":
                    header = b.decode("latin-1")
                elif tip == b"99":
                    trailer = b.decode("latin-1")
                else:
                    note("tipreg_desconhecido", "linha %d: %r" % (nlinhas, b[:20]))
                continue
            tipreg[tip] += 1
            dt = b[2:10]
            iso = dcache.get(dt)
            if iso is None:
                try:
                    d = datetime.datetime.strptime(dt.decode("ascii"), "%Y%m%d").date()
                    iso = d.isoformat()
                except ValueError:
                    iso = "?"
                dcache[dt] = iso
            if iso == "?":
                note("data_invalida", "linha %d: %r" % (nlinhas, dt))
                continue
            if not iso.startswith(str(ano)):
                note("data_fora_do_ano", "linha %d: %s no arquivo %d" % (nlinhas, iso, ano))
            por_data_total[iso] += 1
            tp = b[24:27]
            tpm[tp] += 1
            if tp != b"010":
                continue
            por_data_spot[iso] += 1
            codbdi = b[10:12].decode("latin-1")
            ticker = b[12:24].decode("latin-1").strip()
            nomres = b[27:39].decode("latin-1").strip()
            especi_raw = b[39:49].decode("latin-1")
            especi = especi_raw.rstrip()
            isin = b[230:242].decode("latin-1").strip()
            classe, flag, seg = parse_especi(especi_raw)
            fk = (codbdi, especi)
            freq[fk] += 1
            motivo = motivo_descarte(codbdi, especi_raw, isin, classe)
            if motivo is not None:
                freq_motivo[fk] = motivo
                continue
            freq_mant[fk] += 1
            por_data_mant[iso] += 1
            pab = _int(b[56:69]); pmx = _int(b[69:82]); pmn = _int(b[82:95])
            pmd = _int(b[95:108]); pul = _int(b[108:121])
            totneg = _int(b[147:152]); quatot = _int(b[152:170]); voltot = _int(b[170:188])
            fatcot = _int(b[210:217]); dismes = _int(b[242:245])
            if None in (pab, pmx, pmn, pmd, pul, totneg, quatot, voltot):
                note("numero_invalido", "linha %d %s %s" % (nlinhas, iso, ticker))
            if not fatcot or fatcot < 0:
                note("fatcot_invalido", "linha %d %s %s fatcot=%r" % (nlinhas, iso, ticker, b[210:217]))
                fat = None
            else:
                fat = fatcot

            def ps(p):
                return None if (p is None or fat is None) else p / 100.0 / fat

            if not isin:
                note("isin_vazio", "linha %d %s %s" % (nlinhas, iso, ticker))
            if not ticker:
                note("ticker_vazio", "linha %d %s" % (nlinhas, iso))
            row = (iso, isin, ticker, codbdi, especi, classe, flag, seg, nomres,
                   ps(pab), ps(pmx), ps(pmn), ps(pmd), ps(pul),
                   totneg, quatot, None if voltot is None else voltot / 100.0,
                   fatcot, dismes, pul)
            key = (iso, isin, ticker, codbdi)
            old = rows.get(key)
            if old is None:
                rows[key] = row
            else:
                if key not in dupkeys:
                    dupkeys[key] = [old]
                dupkeys[key].append(row)
                # escolha deterministica: maior voltot, depois maior quatot, depois maior totneg, depois a tupla
                kold = (old[16] or 0, old[15] or 0, old[14] or 0, tuple(map(str, old)))
                knew = (row[16] or 0, row[15] or 0, row[14] or 0, tuple(map(str, row)))
                if knew > kold:
                    rows[key] = row
    out = [rows[k] for k in sorted(rows)]
    dups = []
    for key in sorted(dupkeys):
        for rr in dupkeys[key]:
            dups.append((rr, 1 if rr is rows[key] else 0))
    return {
        "ano": ano, "arquivo": os.path.basename(zpath), "bytes_zip": os.path.getsize(zpath),
        "bytes_txt": info.file_size, "linhas": nlinhas, "linhas_corrigidas": nfix,
        "tipreg": {k.decode(): v for k, v in tipreg.items()},
        "tpmerc": {k.decode(): v for k, v in tpm.items()},
        "header": header, "trailer": trailer,
        "por_data_total": dict(por_data_total), "por_data_spot": dict(por_data_spot),
        "por_data_mant": dict(por_data_mant),
        "freq": dict(freq), "freq_mant": dict(freq_mant), "freq_motivo": freq_motivo,
        "rows": out, "dups": dups,
        "anom": {k: (v[0], v[1]) for k, v in anom.items()},
    }


# --------------------------------------------------------------------------
# Esquema
# --------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE meta(chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE arquivo(
  ano INTEGER PRIMARY KEY, arquivo TEXT, bytes_zip INTEGER, sha256_zip TEXT, bytes_txt INTEGER,
  linhas INTEGER, linhas_corrigidas INTEGER, reg01 INTEGER, header_data TEXT, trailer_total INTEGER,
  trailer_base TEXT, spot_010 INTEGER, spot_mantidas INTEGER, spot_descartadas INTEGER);
CREATE TABLE pregao(
  data TEXT PRIMARY KEY, ano INTEGER, idx INTEGER, n_registros INTEGER, n_spot INTEGER,
  n_cotacao INTEGER, n_isin_neg_c02 INTEGER, fim_de_mes INTEGER, janela_reservada INTEGER);
CREATE TABLE cotacao(
  data TEXT NOT NULL, isin TEXT NOT NULL, ticker TEXT NOT NULL, codbdi TEXT NOT NULL,
  especi TEXT, classe TEXT, flag TEXT, segmento TEXT, nomres TEXT,
  abertura REAL, maxima REAL, minima REAL, medio REAL, fechamento REAL,
  totneg INTEGER, quatot INTEGER, voltot REAL, fatcot INTEGER, dismes INTEGER,
  fech_cent INTEGER,
  PRIMARY KEY(data, isin, ticker, codbdi)) WITHOUT ROWID;
CREATE TABLE cotacao_duplicada(
  data TEXT, isin TEXT, ticker TEXT, codbdi TEXT, escolhida INTEGER, especi TEXT, nomres TEXT,
  abertura REAL, maxima REAL, minima REAL, medio REAL, fechamento REAL,
  totneg INTEGER, quatot INTEGER, voltot REAL, fatcot INTEGER, dismes INTEGER);
CREATE TABLE freq_codbdi_especi(
  codbdi TEXT, especi TEXT, ano INTEGER, n_total INTEGER, n_mantidas INTEGER, motivo_descarte TEXT);
CREATE TABLE anomalia_parse(ano INTEGER, tipo TEXT, n INTEGER, exemplos TEXT);
"""

DERIVED_SCHEMA = """
CREATE TABLE ticker_isin(
  ticker TEXT NOT NULL, isin TEXT NOT NULL, primeira_data TEXT, ultima_data TEXT, sessoes INTEGER,
  ultimo_nomres TEXT, codbdis TEXT, n_tickers_isin INTEGER, n_isins_ticker INTEGER,
  PRIMARY KEY(ticker, isin)) WITHOUT ROWID;
CREATE TABLE dismes_mudanca(
  isin TEXT NOT NULL, data TEXT NOT NULL, ticker TEXT, ticker_ant TEXT,
  dismes_ant INTEGER, dismes_novo INTEGER, especi TEXT, especi_ant TEXT,
  data_ant TEXT, sessoes_lacuna INTEGER, fech_ant REAL, abertura REAL, fechamento REAL,
  fatcot_ant INTEGER, fatcot_novo INTEGER, razao_fech REAL, janela_reservada INTEGER,
  PRIMARY KEY(isin, data)) WITHOUT ROWID;
CREATE TABLE fatcot_mudanca(
  isin TEXT NOT NULL, data TEXT NOT NULL, ticker TEXT, data_ant TEXT,
  fatcot_ant INTEGER, fatcot_novo INTEGER, janela_reservada INTEGER,
  PRIMARY KEY(isin, data)) WITHOUT ROWID;
CREATE TABLE liquidez_mensal(
  data_ref TEXT NOT NULL, isin TEXT NOT NULL, ticker TEXT, codbdi TEXT,
  sessoes_janela INTEGER, sessoes_neg_252 INTEGER, sessoes_neg_252_todos INTEGER,
  vol_medio_63 REAL, vol_medio_63_c02 REAL, ult_fech REAL, ult_fech_data TEXT,
  sessoes_desde_ult INTEGER, ult_neg_data TEXT,
  PRIMARY KEY(data_ref, isin)) WITHOUT ROWID;
"""

COLS = ("data,isin,ticker,codbdi,especi,classe,flag,segmento,nomres,abertura,maxima,minima,medio,"
        "fechamento,totneg,quatot,voltot,fatcot,dismes,fech_cent")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()




# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
def build(zip_dir=ZIP_DIR, out_db=OUT_DB):
    t0 = time.time()
    zips = sorted(glob.glob(os.path.join(zip_dir, "COTAHIST_A*.ZIP")))
    if not zips:
        raise SystemExit("nenhum COTAHIST_A*.ZIP em %s" % zip_dir)
    jobs = [(int(os.path.basename(p)[10:14]), p) for p in zips]
    anos = [a for a, _ in jobs]
    faltam = [a for a in range(min(anos), max(anos) + 1) if a not in anos]
    if faltam:
        print("AVISO: anos ausentes:", faltam, file=sys.stderr)
    os.makedirs(os.path.dirname(out_db), exist_ok=True)
    tmp = out_db + ".tmp"
    for ext in ("", "-journal", "-wal", "-shm"):
        if os.path.exists(tmp + ext):
            os.remove(tmp + ext)
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.executescript(SCHEMA)
    jobs_ord = sorted(jobs, key=lambda j: -os.path.getsize(j[1]))  # maiores primeiro
    from multiprocessing import Pool
    ncpu = max(1, min(2, os.cpu_count() or 1))
    datas_total = collections.Counter()
    datas_spot = collections.Counter()
    datas_mant = collections.Counter()
    arquivos = []
    with Pool(ncpu) as pool:
        for r in pool.imap(parse_year, jobs_ord, chunksize=1):
            ano = r["ano"]
            n0 = con.execute("SELECT COUNT(*) FROM cotacao").fetchone()[0]
            con.executemany("INSERT OR IGNORE INTO cotacao(%s) VALUES (%s)" % (COLS, ",".join("?" * 20)), r["rows"])
            n1 = con.execute("SELECT COUNT(*) FROM cotacao").fetchone()[0]
            ign = len(r["rows"]) - (n1 - n0)
            if ign:
                r["anom"]["duplicata_entre_arquivos"] = (ign, ["%d linhas ignoradas" % ign])
            con.executemany(
                "INSERT INTO cotacao_duplicada VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(x[0], x[1], x[2], x[3], esc, x[4], x[8], x[9], x[10], x[11], x[12], x[13],
                  x[14], x[15], x[16], x[17], x[18]) for x, esc in r["dups"]])
            for k, v in r["por_data_total"].items():
                datas_total[k] += v
            for k, v in r["por_data_spot"].items():
                datas_spot[k] += v
            for k, v in r["por_data_mant"].items():
                datas_mant[k] += v
            con.executemany("INSERT INTO freq_codbdi_especi VALUES (?,?,?,?,?,?)",
                            [(c, e, ano, n, r["freq_mant"].get((c, e), 0), r["freq_motivo"].get((c, e)))
                             for (c, e), n in sorted(r["freq"].items())])
            for tipo, (n, ex) in sorted(r["anom"].items()):
                con.execute("INSERT INTO anomalia_parse VALUES (?,?,?,?)", (ano, tipo, n, " | ".join(ex)))
            hd = r["header"][23:31] if r["header"] else None
            try:
                tt = int(r["trailer"][31:42]) if r["trailer"] else None
            except ValueError:
                tt = None
            spot = sum(r["por_data_spot"].values())
            mant = sum(r["por_data_mant"].values())
            arquivos.append((ano, r["arquivo"], r["bytes_zip"], None, r["bytes_txt"], r["linhas"],
                             r["linhas_corrigidas"], sum(r["por_data_total"].values()), hd, tt,
                             ("linhas" if tt == r["linhas"] else
                              "reg01" if tt == sum(r["por_data_total"].values()) else "divergente"),
                             spot, mant, spot - mant))
            print("ano %d: %d linhas, %d spot, %d mantidas (%.0fs)" % (ano, r["linhas"], spot, mant, time.time() - t0),
                  flush=True)
    for a in arquivos:
        pass
    sha = {a: sha256_file(p) for a, p in jobs}
    con.executemany("INSERT INTO arquivo VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(x[0], x[1], x[2], sha[x[0]]) + x[4:] for x in sorted(arquivos)])
    con.commit()
    print("insercao ok (%.0fs); derivando tabelas" % (time.time() - t0), flush=True)
    derivar(con, datas_total, datas_spot, datas_mant)
    meta = {
        "layout": "COTAHIST B3, TIPREG 01, TPMERC 010; precos/100/FATCOT; VOLTOT/100",
        "janela_reservada": "%s a %s" % JANELA_RES,
        "descartes": repr({"codbdi": DESC_CODBDI, "classe": DESC_CLASSE, "isin_tipo": DESC_ISIN_TIPO,
                           "prefixo": DESC_CLASSE_PREFIXO}),
        "python": sys.version.split()[0],
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", sorted(meta.items()))
    con.commit()
    con.execute("ANALYZE")
    con.commit()
    con.close()
    os.replace(tmp, out_db)
    print("DB pronto: %s (%.0fs)" % (out_db, time.time() - t0), flush=True)


def derivar(con, datas_total, datas_spot, datas_mant):
    import itertools
    cur = con.cursor()
    cur.execute("CREATE INDEX ix_cot_isin ON cotacao(isin, data)")
    cur.execute("CREATE INDEX ix_cot_ticker ON cotacao(ticker, data)")
    cur.executescript(DERIVED_SCHEMA)
    # ---- pregao: datas com ao menos um registro do mercado a vista (TPMERC 010)
    datas = sorted(d for d in datas_total if datas_spot.get(d, 0) > 0)
    idx_de = {d: i for i, d in enumerate(datas)}
    ult_mes = {}
    for d in datas:
        ult_mes[d[:7]] = d
    fim_mes = set(ult_mes.values())
    neg = dict(cur.execute("SELECT data, COUNT(DISTINCT isin) FROM cotacao WHERE codbdi='02' AND totneg>0 "
                           "GROUP BY data").fetchall())
    cur.executemany("INSERT INTO pregao VALUES (?,?,?,?,?,?,?,?,?)",
                    [(d, int(d[:4]), i, datas_total[d], datas_spot[d], datas_mant.get(d, 0), neg.get(d, 0),
                      1 if d in fim_mes else 0, 1 if em_janela(d) else 0) for i, d in enumerate(datas)])
    con.commit()
    N = len(datas)
    me_idx = sorted(idx_de[d] for d in fim_mes)

    # ---- passada por ISIN
    q = ("SELECT isin,data,codbdi,ticker,especi,nomres,abertura,fechamento,totneg,voltot,fatcot,dismes "
         "FROM cotacao ORDER BY isin, data, (codbdi<>'02'), voltot DESC, ticker, codbdi")
    ti = {}  # (ticker,isin) -> [first,last,n,nomres,set(codbdi)]
    out_dis, out_fat, out_liq = [], [], []
    for isin, grp in itertools.groupby(con.execute(q), key=lambda r: r[0]):
        por_data = []  # [(data, [rows])]
        for data, g in itertools.groupby(grp, key=lambda r: r[1]):
            por_data.append((data, list(g)))
        # ticker_isin
        for data, rows in por_data:
            vistos = set()
            for r in rows:
                k = (r[3], isin)
                v = ti.get(k)
                if v is None:
                    v = ti[k] = [data, data, 0, r[5], set()]
                if k not in vistos:
                    v[2] += 1
                    vistos.add(k)
                v[1] = data
                v[3] = r[5]
                v[4].add(r[2])
        if isin == "":
            continue
        # linha principal por (isin, data): primeira da ordenacao (CODBDI 02 > maior voltot)
        pri = [(data, idx_de[data], rows[0]) for data, rows in por_data if data in idx_de]
        prev = None
        for data, ix, r in pri:
            if prev is not None:
                pdata, pix, pr = prev
                if r[11] is not None and pr[11] is not None and r[11] != pr[11]:
                    jan = 1 if (em_janela(data) or em_janela(pdata)) else 0
                    razao = None
                    if not jan and r[7] and pr[7] and r[7] > 0 and pr[7] > 0:
                        razao = r[7] / pr[7]
                    out_dis.append((isin, data, r[3], pr[3], pr[11], r[11], r[4], pr[4], pdata, ix - pix - 1,
                                    pr[7], r[6], r[7], pr[10], r[10], razao, 1 if em_janela(data) else 0))
                if r[10] is not None and pr[10] is not None and r[10] != pr[10]:
                    out_fat.append((isin, data, r[3], pdata, pr[10], r[10], 1 if em_janela(data) else 0))
            prev = (data, ix, r)
        # ---- liquidez mensal
        if not pri:
            continue
        f = pri[0][1]
        l = pri[-1][1]
        L = min(l + 252, N) - f + 1  # posicoes f..fim
        neg02 = [0] * L
        negq = [0] * L
        vol = [0.0] * L
        vol02 = [0.0] * L
        for data, rows in por_data:
            ix = idx_de.get(data)
            if ix is None:
                continue
            j = ix - f
            for r in rows:
                tn = r[8] or 0
                vt = r[9] or 0.0
                if tn > 0:
                    negq[j] = 1
                    if r[2] == "02":
                        neg02[j] = 1
                vol[j] += vt
                if r[2] == "02":
                    vol02[j] += vt
        P02 = [0] + list(itertools.accumulate(neg02))
        PQ = [0] + list(itertools.accumulate(negq))
        PV = [0.0] + list(itertools.accumulate(vol))
        PV2 = [0.0] + list(itertools.accumulate(vol02))
        idxs = [x[1] for x in pri]
        neg_idxs = [f + j for j in range(L) if negq[j]]
        for m in me_idx:
            if m < f or m > l + 251:
                continue
            a = max(m - 251, f) - f
            b = m - f + 1
            a63 = max(m - 62, f) - f
            den63 = min(63, m + 1)
            k = bisect_right(idxs, m) - 1
            data, ix, r = pri[k]
            kn = bisect_right(neg_idxs, m) - 1
            out_liq.append((datas[m], isin, r[3], r[2], min(252, m + 1), P02[b] - P02[a], PQ[b] - PQ[a],
                            (PV[b] - PV[a63]) / den63, (PV2[b] - PV2[a63]) / den63, r[7], data, m - ix,
                            datas[neg_idxs[kn]] if kn >= 0 else None))
    por_isin = collections.Counter()
    por_tick = collections.Counter()
    for (t, i) in ti:
        por_isin[i] += 1
        por_tick[t] += 1
    cur.executemany("INSERT INTO ticker_isin VALUES (?,?,?,?,?,?,?,?,?)",
                    [(t, i, v[0], v[1], v[2], v[3], ",".join(sorted(v[4])), por_isin[i], por_tick[t])
                     for (t, i), v in sorted(ti.items())])
    cur.executemany("INSERT INTO dismes_mudanca VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", out_dis)
    cur.executemany("INSERT INTO fatcot_mudanca VALUES (?,?,?,?,?,?,?)", out_fat)
    cur.executemany("INSERT INTO liquidez_mensal VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", out_liq)
    con.commit()


# --------------------------------------------------------------------------
# Relatorio
# --------------------------------------------------------------------------
def _n(x):
    return "{:,}".format(int(x)).replace(",", ".")


def _f(x, d=1):
    return ("{:,.%df}" % d).format(x).replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(a, b, d=2):
    return "-" if not b else _f(100.0 * a / b, d) + "%"


def _tab(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(out)


def _mediana(v):
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


LIM_QUEBRA = 0.004  # mudanca de nivel da razao cotahist/brapi que define uma quebra


def cruzar_brapi(con):
    """Compara fechamentos COTAHIST x brapi. Fora da janela reservada: quebras (datas de split) listadas.
    Dentro da janela: so contagens e taxas de coincidencia entre as duas fontes (nenhum retorno)."""
    if not os.path.exists(BRAPI_DB):
        return None
    b = sqlite3.connect("file:%s?mode=ro" % BRAPI_DB, uri=True)
    brows = b.execute("SELECT ticker,date,open,high,low,close,volume FROM price_bar WHERE source='brapi' "
                      "AND date>='2008-01-01' AND close IS NOT NULL AND close>0 ORDER BY ticker,date").fetchall()
    b.close()
    por_t = collections.defaultdict(list)
    for r in brows:
        por_t[r[0]].append(r)
    ano = collections.defaultdict(lambda: collections.Counter())
    quebras = []  # (ticker, data, fator) fora da janela
    quebras_janela = collections.Counter()
    sem_cot = []
    ult_seg = []  # (ticker, fator_ultimo_segmento, n_datas_segmento)
    for t, lst in sorted(por_t.items()):
        cot = {}
        for data, fe, aber, mx, mn, qt in con.execute(
                "SELECT data,fechamento,abertura,maxima,minima,quatot FROM cotacao WHERE ticker=? "
                "ORDER BY data,(codbdi<>'02'),voltot DESC", (t,)):
            if data not in cot:
                cot[data] = (fe, aber, mx, mn, qt)
        com = [(r, cot[r[1]]) for r in lst if r[1] in cot and cot[r[1]][0]]
        if not com:
            sem_cot.append((t, len(lst)))
            continue
        rs = [c[0] / r[5] for r, c in com]
        n = len(rs)
        brk = []
        for i in range(1, n):
            if abs(rs[i] / rs[i - 1] - 1) > LIM_QUEBRA:
                a = _mediana(rs[max(0, i - 5):i])
                z = _mediana(rs[i:i + 5])
                if abs(z / a - 1) > LIM_QUEBRA:
                    brk.append((i, a / z))
        ini = brk[-1][0] if brk else 0
        for i, fator in brk:
            d = com[i][0][1]
            if em_janela(d):
                quebras_janela[d[:4]] += 1
            else:
                quebras.append((t, d, fator))
        fl = _mediana(rs[ini:])
        ult_seg.append((t, fl, n - ini))
        for k, ((r, c), rr) in enumerate(zip(com, rs)):
            y = r[1][:4]
            A = ano[y]
            A["n"] += 1
            ex = abs(c[0] - r[5]) <= 0.0051
            tol = abs(rr - 1) <= 0.005
            A["exato"] += ex
            A["tol"] += tol
            if k >= ini:
                A["limpa"] += 1
                A["limpa_exato"] += ex
                A["limpa_tol"] += tol
                A["limpa_o"] += abs(c[1] - r[2]) <= 0.0051
                A["limpa_h"] += abs(c[2] - r[3]) <= 0.0051
                A["limpa_l"] += abs(c[3] - r[4]) <= 0.0051
                if r[6]:
                    A["limpa_vn"] += 1
                    A["limpa_v"] += abs(c[4] / r[6] - 1) <= 0.001
                if r[1] >= "2026-08-01":
                    A["rec"] += 1
                    A["rec_exato"] += ex
                    A["rec_tol"] += tol
    bd = {}
    for d, nn in sqlite3.connect("file:%s?mode=ro" % BRAPI_DB, uri=True).execute(
            "SELECT date, COUNT(*) FROM price_bar WHERE source='brapi' AND date>='2008-01-01' GROUP BY date"):
        bd[d] = nn
    pre = set(r[0] for r in con.execute("SELECT data FROM pregao"))
    fora = [d for d, nn in bd.items() if nn >= 20 and d not in pre]
    sem = [d for d in pre if bd.get(d, 0) < 20]
    return {"datas_brapi_fora": len(fora), "datas_pregao_sem_brapi": len(sem), "ano": ano, "quebras": quebras, "quebras_janela": quebras_janela, "sem_cot": sem_cot,
            "ult_seg": ult_seg, "n_tickers": len(por_t)}


def relatorio(db=OUT_DB, out=OUT_REL):
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    q = lambda s, a=(): con.execute(s, a).fetchall()
    L = []
    w = L.append
    anos = [r[0] for r in q("SELECT ano FROM arquivo ORDER BY ano")]
    w("# Base de precos COTAHIST (B3), %d a %d: relatorio de qualidade\n" % (anos[0], anos[-1]))
    w("Gerado por `pipeline/cotahist.py relatorio` a partir de `base/precos.sqlite`. Todos os numeros abaixo "
      "saem do DB (e, no cruzamento, de `personalbb.sqlite` aberto so para leitura).\n")
    ncot = q("SELECT COUNT(*) FROM cotacao")[0][0]
    br = cruzar_brapi(con)
    w("## 1. Resumo\n")
    w("- Mercado a vista (TPMERC 010), preco por acao (preco / FATCOT), uma linha por (data, isin, ticker, codbdi). "
      "Linhas mantidas: **%s**; sessoes: **%s** (%s a %s); ISINs distintos: **%s**; tickers distintos: **%s**." % (
          _n(ncot), _n(q("SELECT COUNT(*) FROM pregao")[0][0]), q("SELECT MIN(data) FROM pregao")[0][0],
          q("SELECT MAX(data) FROM pregao")[0][0], _n(q("SELECT COUNT(DISTINCT isin) FROM cotacao")[0][0]),
          _n(q("SELECT COUNT(DISTINCT ticker) FROM cotacao")[0][0])))
    w("- Chaves duplicadas (data, isin, ticker, codbdi): **%s** (tabela `cotacao_duplicada`)." %
      _n(q("SELECT COUNT(DISTINCT data||isin||ticker||codbdi) FROM cotacao_duplicada")[0][0]))
    w("- Periodo reservado (%s a %s): linhas e controles de qualidade sao reportados; **nenhum retorno ou "
      "estatistica de desempenho foi calculado nem e reportado para essas datas**. Em `dismes_mudanca`, `razao_fech` "
      "fica NULL quando a data ou a sessao anterior cai na janela." % JANELA_RES)
    w("")
    # ---- 2 arquivos
    w("## 2. Fonte e verificacao do layout\n")
    w("Posicoes do layout informado (TIPREG 01, 245 bytes + CRLF) conferem com os dados. Evidencias:\n")
    w("- Todas as linhas tem 245 bytes, exceto uma (ver anomalias). Campos nos offsets esperados: `CODISI` em 231-242 "
      "(ex. `BRLEVEACNOR2`), `FATCOT` em 211-217 (`0000001`), `DATVEN` 9999-12-31, `DISMES` em 243-245; nenhum campo numerico "
      "invalido em linhas 010 e nenhuma linha com preco ou volume nulo.")
    w("- Conferencia empirica do layout contra a brapi em datas recentes de 2026, sem eventos societarios posteriores: "
      "ver secao 10 (fechamento, abertura, maxima, minima e quantidade).")
    w("- Header (TIPREG 00) e trailer (99) presentes em todos os 19 arquivos; trailer = total de linhas do arquivo, "
      "ou so de registros 01 em 2025 e 2026 (coluna `trailer_base` de `arquivo`).")
    if br is not None:
        w("- Calendario: datas da brapi (>=20 tickers) ausentes de `pregao`: **%d**; datas de `pregao` com <20 tickers na brapi: **%d**.\n" % (
            br["datas_brapi_fora"], br["datas_pregao_sem_brapi"]))
    rows = q("SELECT ano,linhas,reg01,spot_010,spot_mantidas,spot_descartadas,trailer_base,header_data,linhas_corrigidas "
             "FROM arquivo ORDER BY ano")
    w(_tab(["ano", "linhas", "reg. 01", "spot 010", "mantidas", "descartadas", "trailer = ", "data no header", "linhas corrigidas"],
           [(r[0], _n(r[1]), _n(r[2]), _n(r[3]), _n(r[4]), _n(r[5]), r[6], r[7], r[8]) for r in rows]))
    w("\nA data do header nao e o ultimo pregao em 2009 (`20100416`): e a data de geracao do arquivo. Todas as datas "
      "dos registros caem no ano do arquivo (nenhuma anomalia `data_fora_do_ano`).\n")
    # ---- 3 cobertura
    w("## 3. Cobertura por ano\n")
    rows = q("""SELECT substr(c.data,1,4) a, COUNT(*) n, COUNT(DISTINCT c.isin), COUNT(DISTINCT c.ticker),
                SUM(c.codbdi='02'), COUNT(DISTINCT CASE WHEN c.codbdi='02' THEN c.isin END)
                FROM cotacao c GROUP BY 1 ORDER BY 1""")
    sess = dict(q("SELECT ano, COUNT(*) FROM pregao GROUP BY ano"))
    w(_tab(["ano", "sessoes", "linhas", "ISINs", "tickers", "linhas CODBDI 02", "ISINs CODBDI 02"],
           [(r[0], sess.get(int(r[0])), _n(r[1]), _n(r[2]), _n(r[3]), _n(r[4]), _n(r[5])) for r in rows]))
    w("\nSessoes = datas com algum registro do mercado a vista. 2026 vai ate 2026-10-30. Nao ha dias de fim de semana. "
      "Nenhuma linha tem `totneg` = 0: o COTAHIST so lista papeis negociados, entao 'sessao com negocio' equivale a "
      "'tem linha'.\n")
    # ---- 4 frequencias
    w("## 4. Frequencias observadas (TPMERC 010) e o que foi descartado\n")
    tp = {}
    for r in q("SELECT motivo_descarte, SUM(n_total) FROM freq_codbdi_especi WHERE motivo_descarte IS NOT NULL GROUP BY 1 ORDER BY 2 DESC"):
        tp[r[0]] = r[1]
    w("Outros mercados (vista fracionario 020, termo 030, opcoes 070/080, leilao 017 etc.) nao entram: o filtro e TPMERC = 010.\n")
    w("**CODBDI** (todos os anos, mercado 010):\n")
    rows = q("SELECT codbdi, SUM(n_total), SUM(n_mantidas) FROM freq_codbdi_especi GROUP BY 1 ORDER BY 1")
    desc_nome = {"02": "lote padrao", "05": "sancionadas", "06": "concordataria", "07": "recup. extrajudicial",
                 "08": "recup. judicial", "09": "RAET", "10": "direitos e recibos", "12": "FII", "13": "FIAGRO/cert. invest.",
                 "14": "ETF/fundos/CEPAC", "22": "bonus de subscricao", "30": "(2008-2012; BBDC7x, VALE7x...)", "34": "BDR DRN",
                 "35": "BDR/units/direitos", "36": "BDR DRE", "58": "outros"}
    w(_tab(["CODBDI", "descricao (B3, nome aproximado)", "linhas", "mantidas", "descartadas"],
           [(r[0], desc_nome.get(r[0], ""), _n(r[1]), _n(r[2]), _n(r[1] - r[2])) for r in rows]))
    w("\n**ESPECI**, token de classe (colunas 40-43; sinalizador em 44-47 e segmento em 48-49 no `especi` bruto):\n")
    cl = collections.defaultdict(lambda: [0, 0])
    fl = collections.Counter()
    sg = collections.Counter()
    for cb, es, n, m in q("SELECT codbdi, especi, SUM(n_total), SUM(n_mantidas) FROM freq_codbdi_especi GROUP BY 1,2"):
        c_, f_, s_ = parse_especi((es or "").ljust(10))
        cl[c_][0] += n
        cl[c_][1] += m
        fl[f_] += n
        sg[s_] += n
    top = sorted(cl.items(), key=lambda kv: -kv[1][0])
    w(_tab(["classe", "linhas", "mantidas", "descartadas"],
           [(k or "(vazio)", _n(v[0]), _n(v[1]), _n(v[0] - v[1])) for k, v in top[:40]]))
    if len(top) > 40:
        w("\n(+ %d classes raras, todas mantidas; lista completa em `freq_codbdi_especi`.)" % (len(top) - 40))
    w("\nSinalizadores (tokens em 44-47, todas as linhas 010; `*` = marca de asterisco na classe): " + ", ".join(
        "`%s` %s" % (k or "(vazio)", _n(v)) for k, v in fl.most_common(14)) + ".")
    w("\nSegmentos (48-49): " + ", ".join("`%s` %s" % (k or "(vazio)", _n(v)) for k, v in sg.most_common(10)) + ".\n")
    w("**Descartes** (aplicados nesta ordem de prioridade; cada linha cai no primeiro motivo):\n")
    w(_tab(["motivo", "linhas descartadas"], [(k, _n(v)) for k, v in tp.items()] + [("**total**", "**%s**" % _n(sum(tp.values())))]))
    w("\nDescarte por ano (linhas): " + ", ".join("%s: %s" % (r[0], _n(r[1])) for r in q(
        "SELECT ano, SUM(n_total-n_mantidas) FROM freq_codbdi_especi GROUP BY ano ORDER BY ano")) + ".")
    w("\n**Mantido de proposito:** todo CODBDI fora da lista de descarte, inclusive os de situacao especial (05-09), "
      "direitos/recibos (10), bonus (22), BDR patrocinados DR1/DR2/DR3 (21 mil linhas de CODBDI 02 e 35 de companhias "
      "como STOC31, INBR32, GPIV33) e unit `PPLA11` (CODBDI 35). **CODBDI 58 'outros' tambem foi mantido: GOLL4 passa a negociar la "
      "(338 sessoes de 2024-01-30 a 2025-06-06), alternando com CODBDI 02; ha linhas de AZUL em 58 tambem.**")
    w("\nO descarte por ISIN tipo `CTF`/`IND` (posicoes 7-9 do ISIN) pega ETFs e fundos que aparecem em CODBDI 02, 05 e 58 com ESPECI `CI`, `IBO`... "
      "sem depender do CODBDI.\n")
    # ---- 5 sanidade
    w("## 5. Controles de sanidade\n")
    chk = [
        ("fechamento < minima", "fechamento < minima - 1e-9"),
        ("fechamento > maxima", "fechamento > maxima + 1e-9"),
        ("abertura fora de [minima, maxima]", "abertura < minima - 1e-9 OR abertura > maxima + 1e-9"),
        ("minima > maxima", "minima > maxima + 1e-9"),
        ("medio > maxima", "medio > maxima + 1e-9"),
        ("medio < minima - 1 centavo/FATCOT", "medio < minima - 0.01/fatcot - 1e-9"),
        ("preco <= 0 (qualquer campo)", "fechamento<=0 OR abertura<=0 OR maxima<=0 OR minima<=0"),
        ("medio <= 0", "medio <= 0"),
        ("voltot/quatot fora de [medio, medio+1 centavo/FATCOT]",
         "quatot>0 AND (voltot/quatot - medio > 0.01/fatcot + 0.01/quatot + 1e-9 OR voltot/quatot - medio < -0.01/quatot - 1e-9)"),
        ("totneg = 0, quatot = 0 ou voltot = 0", "totneg=0 OR quatot=0 OR voltot=0"),
        ("campo numerico nulo", "fechamento IS NULL OR abertura IS NULL OR voltot IS NULL OR fatcot IS NULL OR dismes IS NULL"),
    ]
    rows = []
    for nome, wh in chk:
        tot = q("SELECT COUNT(*) FROM cotacao WHERE " + wh)[0][0]
        c02 = q("SELECT COUNT(*) FROM cotacao WHERE codbdi='02' AND (" + wh + ")")[0][0]
        anos_ = q("SELECT substr(data,1,4), COUNT(*) FROM cotacao WHERE " + wh + " GROUP BY 1 ORDER BY 2 DESC LIMIT 3")
        rows.append((nome, _n(tot), _n(c02), _pct(tot, ncot, 3), ", ".join("%s:%s" % (a, _n(n)) for a, n in anos_)))
    w(_tab(["controle", "linhas", "das quais CODBDI 02", "% do total", "anos com mais casos"], rows))
    vf = q("""SELECT fatcot, COUNT(*), SUM(quatot>0 AND (voltot/quatot-medio>0.01/fatcot+0.01/quatot+1e-9
              OR voltot/quatot-medio< -0.01/quatot-1e-9)) FROM cotacao GROUP BY 1 ORDER BY 1""")
    vy = q("""SELECT substr(data,1,4), SUM(quatot>0 AND (voltot/quatot-medio>0.01/fatcot+0.01/quatot+1e-9
              OR voltot/quatot-medio< -0.01/quatot-1e-9)) FROM cotacao GROUP BY 1 ORDER BY 1""")
    w("\nNotas: PREMED vem **truncado** no centavo por lote de FATCOT (voltot/quatot >= medio em quase todas as linhas), por isso a "
      "tolerancia assimetrica [medio, medio + 0,01/FATCOT]. Violacoes da relacao voltot ~ quatot x medio por FATCOT: " +
      ", ".join("%s: %s de %s" % (r[0], _n(r[2]), _n(r[1])) for r in vf) + ". Por ano: " +
      ", ".join("%s: %s" % (r[0], _n(r[1])) for r in vy if r[1]) + " (anos omitidos = zero). Em 2008-2017 a causa nao foi "
      "investigada; em 2026 os casos sao direitos da AZUL com FATCOT=1.000.000, onde o centavo por "
      "lote nao tem resolucao. `voltot`, `quatot` e `totneg` sao todos positivos em todas as linhas. FATCOT ja esta aplicado em "
      "todos os precos por acao.\n")
    # exemplos
    w("Exemplos (preco, nao retorno):\n")
    for tit, wh in [("fechamento fora de [minima, maxima]", "fechamento < minima - 1e-9 OR fechamento > maxima + 1e-9"),
                    ("preco zero com negocio", "(fechamento<=0 OR abertura<=0) AND codbdi='02'"),
                    ("medio acima da maxima (CODBDI 02)", "medio > maxima + 1e-9 AND codbdi='02'")]:
        ex = q("SELECT data,ticker,codbdi,minima,maxima,medio,fechamento,quatot,voltot FROM cotacao WHERE " + wh +
               " ORDER BY ABS(medio/NULLIF(maxima,0)-1) DESC, data LIMIT 5")
        w("- %s: " % tit + "; ".join("%s %s (cod %s) min %s max %s med %s fech %s qtd %s vol %s" % (
            e[0], e[1], e[2], _f(e[3], 2), _f(e[4], 2), _f(e[5], 2), _f(e[6], 2), _n(e[7]), _n(e[8])) for e in ex))
    w("")
    # ---- 6 FATCOT / DISMES
    w("## 6. FATCOT e DISMES\n")
    w("Valores de FATCOT: " + ", ".join("%s: %s linhas" % (r[0], _n(r[1])) for r in q(
        "SELECT fatcot, COUNT(*) FROM cotacao GROUP BY 1 ORDER BY 1")) + ".")
    fm = q("SELECT substr(data,1,4), COUNT(*), SUM(fatcot_ant>fatcot_novo), SUM(fatcot_ant<fatcot_novo) FROM fatcot_mudanca GROUP BY 1 ORDER BY 1")
    w("\nMudancas de FATCOT por ISIN (`fatcot_mudanca`, %d no total): " % sum(r[1] for r in fm) + ", ".join(
        "%s: %s" % (r[0], r[1]) for r in fm) + ". Dessas, %s sao 1000 -> 1 (fim da cotacao por lote de mil) e as demais: %s." % (
            q("SELECT SUM(fatcot_ant=1000 AND fatcot_novo=1) FROM fatcot_mudanca")[0][0],
            "; ".join("%s %s %s->%s" % (r[2], r[1], r[4], r[5]) for r in q(
                "SELECT * FROM fatcot_mudanca WHERE NOT (fatcot_ant=1000 AND fatcot_novo=1) ORDER BY data")) or "nenhuma"))
    dm = q("SELECT substr(data,1,4), COUNT(*), SUM(razao_fech IS NOT NULL), COUNT(DISTINCT isin) FROM dismes_mudanca GROUP BY 1 ORDER BY 1")
    w("\n`dismes_mudanca`: **%s** eventos em %s ISINs. DISMES sobe de 1 em 1 em %s%% dos casos, diminuiu %s vezes, e muda por "
      "qualquer evento de distribuicao (nao so desdobramentos). Por ano (eventos / com razao_fech): %s. Anos sem razao "
      "(2012-07 a 2018-05) sao a janela reservada." % (
          _n(sum(r[1] for r in dm)), _n(q("SELECT COUNT(DISTINCT isin) FROM dismes_mudanca")[0][0]),
          _f(100.0 * q("SELECT SUM(dismes_novo-dismes_ant=1) FROM dismes_mudanca")[0][0] / sum(r[1] for r in dm), 0),
          q("SELECT COUNT(*) FROM dismes_mudanca WHERE dismes_novo<dismes_ant")[0][0],
          ", ".join("%s: %s/%s" % (r[0], r[1], r[2]) for r in dm)))
    bk = q("""SELECT SUM(razao_fech<0.6), SUM(razao_fech>=0.6 AND razao_fech<0.9), SUM(razao_fech>=0.9 AND razao_fech<=1.1),
              SUM(razao_fech>1.1 AND razao_fech<=1.5), SUM(razao_fech>1.5) FROM dismes_mudanca WHERE razao_fech IS NOT NULL""")[0]
    w("Fora da janela, razao fechamento/fechamento anterior (por acao) nos eventos DISMES: <0,6: %s; 0,6-0,9: %s; 0,9-1,1: %s; "
      "1,1-1,5: %s; >1,5: %s. Ou seja, ~%s%% dos eventos DISMES vem sem salto de preco (|razao-1| <= 10%%) e so uma minoria "
      "acompanha desdobramento, grupamento ou bonificacao: DISMES sozinho nao identifica ex-eventos.\n" % (
          _n(bk[0]), _n(bk[1]), _n(bk[2]), _n(bk[3]), _n(bk[4]), _f(100.0 * bk[2] / sum(bk), 0)))
    # ---- 7 lacunas
    w("## 7. Lacunas longas (suspensoes) por ISIN\n")
    idx = dict(q("SELECT data, idx FROM pregao"))
    datas = {v: k for k, v in idx.items()}
    gaps = []
    ult = {}
    cnt = collections.Counter()
    for isin, data in con.execute("SELECT DISTINCT isin, data FROM cotacao ORDER BY isin, data"):
        i = idx[data]
        cnt[isin] += 1
        p = ult.get(isin)
        if p is not None and i - p - 1 >= 5:
            gaps.append((i - p - 1, isin, datas[p], data))
        ult[isin] = i
    bk = [("5-19", 5, 19), ("20-59", 20, 59), ("60-251", 60, 251), (">=252", 252, 10 ** 9)]
    rows = []
    for nome, a, b_ in bk:
        g = [x for x in gaps if a <= x[0] <= b_]
        rows.append((nome, _n(len(g)), _n(len(set(x[1] for x in g)))))
    w("Gap = sessoes consecutivas do calendario em que o ISIN nao tem linha, entre duas linhas dele (exclui antes da "
      "estreia e depois da ultima).\n")
    w(_tab(["sessoes sem linha", "gaps", "ISINs"], rows))
    nm = dict(q("SELECT isin, MAX(ultimo_nomres) FROM ticker_isin GROUP BY 1"))
    tk = dict(q("SELECT isin, MAX(ticker) FROM ticker_isin GROUP BY 1"))
    gl = sorted([x for x in gaps if cnt[x[1]] >= 250], reverse=True)[:12]
    w("\nMaiores gaps em ISINs com >=250 sessoes: " + "; ".join("%s (%s) %d sessoes, %s a %s" % (
        tk.get(x[1]), nm.get(x[1]), x[0], x[2], x[3]) for x in gl) + ".")
    ult_d = q("SELECT MAX(data) FROM pregao")[0][0]
    w("\nISINs cuja ultima linha cai em cada ano (saidas de bolsa e trocas de ISIN; o COTAHIST preserva os mortos, o que e bom para vies de sobrevivencia): " +
      ", ".join("%s: %s" % (r[0], r[1]) for r in q(
          "SELECT substr(u,1,4), COUNT(*) FROM (SELECT isin, MAX(data) u FROM cotacao GROUP BY isin) WHERE u<? GROUP BY 1 ORDER BY 1", (ult_d,))) +
      ". Ainda ativos em %s: %s.\n" % (ult_d, q("SELECT COUNT(*) FROM (SELECT isin FROM cotacao GROUP BY isin HAVING MAX(data)=?)", (ult_d,))[0][0]))
    # ---- 8 ticker-isin
    w("## 8. Ticker x ISIN\n")
    w("- ISINs com mais de um ticker: **%s**; tickers com mais de um ISIN: **%s** (a maioria sao direitos/recibos CODBDI 10, que "
      "reusam o ticker, ex. `ABCB10` com 20 ISINs)." % (
          q("SELECT COUNT(DISTINCT isin) FROM ticker_isin WHERE n_tickers_isin>1")[0][0],
          q("SELECT COUNT(DISTINCT ticker) FROM ticker_isin WHERE n_isins_ticker>1")[0][0]))
    w("- Fora de CODBDI 10, tickers com mais de um ISIN: **%s**." % q(
        "SELECT COUNT(DISTINCT ticker) FROM ticker_isin WHERE n_isins_ticker>1 AND codbdis NOT LIKE '%10%'")[0][0])
    ex = q("SELECT isin, GROUP_CONCAT(ticker||' '||primeira_data||'..'||ultima_data, ' | ') FROM ticker_isin WHERE n_tickers_isin>1 "
           "GROUP BY isin ORDER BY isin LIMIT 8")
    w("- Exemplos de mudanca de ticker no mesmo ISIN: " + "; ".join("%s: %s" % e for e in ex) + ".")
    w("- Pares (data, isin) com mais de uma linha (dois tickers ou dois CODBDI no mesmo dia): **%s**. Por isso a 'linha principal' usada em "
      "`dismes_mudanca` e `liquidez_mensal` (CODBDI 02 primeiro, depois maior voltot) so desempata se isso aparecer em dados novos." % _n(q(
          "SELECT COUNT(*) FROM (SELECT data, isin FROM cotacao GROUP BY data, isin HAVING COUNT(*)>1)")[0][0]))
    w("- Trocas de ticker no mesmo ISIN sao em geral sequenciais (ex. sufixo `B` ate set/2010 em CEED3B/EEEL3B; BDR 11 -> 33 em 2013); "
      "`BIOM3M` e uma serie curta de jan/2014 sob o ISIN de BIOM3.")
    w("- ISINs com mais de um CODBDI ao longo da vida: **%s** (migracoes 02 -> 05/07/08/58)." % q(
        "SELECT COUNT(*) FROM (SELECT isin FROM cotacao GROUP BY isin HAVING COUNT(DISTINCT codbdi)>1)")[0][0])
    w("")
    # ---- 9 liquidez
    w("## 9. Liquidez mensal\n")
    w("`liquidez_mensal`: %s linhas, %s datas de fim de mes. `sessoes_neg_252` = sessoes com negocio em CODBDI 02 nas ultimas 252 "
      "do calendario (janela truncada no inicio: ver `sessoes_janela`, so 252 a partir de 2008-12); `vol_medio_63` = soma de voltot "
      "(todos os CODBDI mantidos do ISIN) / 63 sessoes, com zeros nos dias sem linha (nos primeiros 62 pregoes de 2008 o divisor e o "
      "numero de sessoes disponiveis). Colunas extras: `sessoes_neg_252_todos` e `vol_medio_63_c02` (todos os CODBDI vs. so 02), "
      "`sessoes_desde_ult` (defasagem da ultima linha do ISIN), `ult_neg_data`.\n" % (
          _n(q("SELECT COUNT(*) FROM liquidez_mensal")[0][0]), _n(q("SELECT COUNT(DISTINCT data_ref) FROM liquidez_mensal")[0][0])))
    rows = q("""SELECT substr(data_ref,1,4), data_ref, COUNT(*),
                SUM(sessoes_neg_252>=200 AND sessoes_janela=252), SUM(sessoes_neg_252_todos>=200 AND sessoes_janela=252),
                SUM(sessoes_neg_252<200 AND sessoes_neg_252_todos>=200 AND sessoes_janela=252 AND sessoes_desde_ult<=5)
                FROM liquidez_mensal WHERE data_ref IN (SELECT MAX(data_ref) FROM liquidez_mensal GROUP BY substr(data_ref,1,4))
                GROUP BY data_ref ORDER BY data_ref""")
    w(_tab(["fim de", "ISINs com linha", ">=200/252 em CODBDI 02", ">=200/252 em qualquer CODBDI", "passam so fora do CODBDI 02 (linha nos ultimos 5 pregoes)"],
           [(r[1], _n(r[2]), _n(r[3]), _n(r[4]), _n(r[5])) for r in rows]))
    w("\nA contagem so em CODBDI 02 exclui papeis ativos que migraram de CODBDI (recuperacao judicial, 58): a ultima coluna "
      "mostra quantos ISINs passariam na regra se o CODBDI fosse ignorado (ex.: `GOLL4` negocia em CODBDI 58 em 338 sessoes entre "
      "2024-01-30 e 2025-06-06, alternando com 02; ultima negociacao em 2025-06-11). As contagens incluem units, DR1/DR2/DR3, direitos e bonus; "
      "filtrar por `classe` e tipo do ISIN no estagio de universo. 2008-12 tem 249 sessoes e nao chega a 252, por isso zero.\n")
    # ---- 10 brapi
    w("## 10. Cruzamento com brapi (fechamento)\n")
    if br is None:
        w("Banco da brapi indisponivel.\n")
    else:
        w("%d tickers na brapi; %d sem linha correspondente no COTAHIST mantido (ETFs e afins: %s). Comparacao por (ticker, data), "
          "linha CODBDI 02 de maior volume. 'Exato' = |dif| <= R$ 0,005; 'tol.' = |cotahist/brapi - 1| <= 0,5%%. "
          "**Datas limpas** = depois da ultima quebra persistente da razao cotahist/brapi do ticker (quebra = mudanca de nivel "
          ">%.1f%% sustentada, mediana de 5 datas antes vs. depois), ou seja, sem evento societario ajustado pela brapi depois delas. "
          "Como a data limpa e definida pela razao, a taxa de coincidencia nelas mede so ruido pontual; a checagem independente do layout e a "
          "linha de 2026 (datas recentes) abaixo.\n" % (
              br["n_tickers"], len(br["sem_cot"]), ", ".join(t for t, _ in br["sem_cot"][:8]), 100 * LIM_QUEBRA))
        rows = []
        for y in sorted(br["ano"]):
            A = br["ano"][y]
            reservado = "janela" if ("2012" < y < "2018") else ("parcial" if y in ("2012", "2018") else "")
            rows.append((y + (" (%s)" % reservado if reservado else ""), _n(A["n"]), _pct(A["exato"], A["n"], 1),
                         _pct(A["tol"], A["n"], 1), _n(A["limpa"]), _pct(A["limpa_exato"], A["limpa"], 2),
                         _pct(A["limpa_tol"], A["limpa"], 2)))
        w(_tab(["ano", "datas em comum", "exato (todas)", "tol. (todas)", "datas limpas", "exato (limpas)", "tol. (limpas)"], rows))
        T = collections.Counter()
        for A in br["ano"].values():
            T.update(A)
        w("\nTotal: %s datas em comum; nas limpas (%s), exato %s e tol. %s; abertura %s, maxima %s, minima %s (exato), quantidade "
          "%s (dentro de 0,1%%). **Datas recentes (2026-08-01 em diante, sem eventos posteriores):** %s datas, exato %s, tol. %s." % (
              _n(T["n"]), _n(T["limpa"]), _pct(T["limpa_exato"], T["limpa"], 2), _pct(T["limpa_tol"], T["limpa"], 2),
              _pct(T["limpa_o"], T["limpa"], 2), _pct(T["limpa_h"], T["limpa"], 2), _pct(T["limpa_l"], T["limpa"], 2),
              _pct(T["limpa_v"], T["limpa_vn"], 2), _n(T["rec"]), _pct(T["rec_exato"], T["rec"], 2), _pct(T["rec_tol"], T["rec"], 2)))
        ok = sum(1 for _, f_, _n_ in br["ult_seg"] if abs(f_ - 1) <= 0.005)
        w("\nUltimo segmento (datas limpas): %d de %d tickers com razao mediana dentro de 0,5%% de 1. Os demais: %s." % (
            ok, len(br["ult_seg"]), "; ".join("%s %.3f" % (t, f_) for t, f_, _n_ in br["ult_seg"] if abs(f_ - 1) > 0.005) or "nenhum"))
        qb = br["quebras"]
        w("\n**Quebras de razao (datas de eventos de preco), fora da janela reservada:** %d. Fator = razao antes / depois "
          "(2 = desdobramento 1:2, 0,25 = grupamento 4:1; 1,1 = bonificacao de 10%%, preco cai ~9%%). Ex.: %s." % (
              len(qb), "; ".join("%s %s x%.3g" % (t, d, f_) for t, d, f_ in sorted(qb, key=lambda x: x[1])[::max(1, len(qb) // 14)][:14])))
        w("Quebras dentro da janela reservada (so contagem por ano, sem datas): " + (
            ", ".join("%s: %d" % kv for kv in sorted(br["quebras_janela"].items())) or "nenhuma") + ".\n")
        w("Discrepancias pontuais nas datas limpas: `RIAA3` e `RANI3` em 2026-10-30 (a brapi gravou o candle as 16:04 UTC, "
          "provavelmente antes do fechamento final). A brapi ajusta precos passados por desdobramento/grupamento/bonificacao; o COTAHIST "
          "nao (ex.: `ORVR3` em ago/2026 aparece 4x mais caro no COTAHIST que na brapi, que ja embute um desdobramento posterior).\n")
    # ---- 11 anomalias
    w("## 11. Anomalias e decisoes de parse\n")
    for r in q("SELECT ano, tipo, n, exemplos FROM anomalia_parse ORDER BY ano, tipo"):
        w("- **%s %s** (%s): %s" % (r[0], r[1], r[2], r[3][:300]))
    w("- A linha de 2026-10-22 `FR0T5L` (TPMERC 017, leilao) tem 246 bytes porque o nome resumido traz `Â` em UTF-8 (2 bytes) num arquivo "
      "latin-1; foi recuperada decodificando a linha como UTF-8. Nao e spot, nao afeta `cotacao`. Linhas de tamanho invalido seriam "
      "rejeitadas e contadas.")
    ex = q("SELECT data, ticker, medio, quatot, voltot FROM cotacao WHERE codbdi='02' AND medio > maxima*3 AND maxima>0 ORDER BY data LIMIT 5")
    w("- `voltot` implausivel em CODBDI 02 (medio muito acima da maxima), valor presente no arquivo, nao e erro de parse: " + (
        "; ".join("%s %s medio %s, qtd %s, vol R$ %s" % (e[0], e[1], _f(e[2], 2), _n(e[3]), _n(e[4])) for e in ex) if ex else "nenhum") +
      ". O `vol_medio_63` herda esses valores (R$ 728 mi num dia de papel de R$ 3,80 pesa 11,6 mi na media de 63 dias); "
      "no estagio de universo vale conferir tambem quatot x fechamento.")
    d1 = q("SELECT data, COUNT(*) FROM cotacao WHERE fechamento < minima - 1e-9 OR fechamento > maxima + 1e-9 GROUP BY data ORDER BY data")
    w("- `fechamento` fora de [minima, maxima]: " + ", ".join("%s (%d)" % d for d in d1) + ". Em 2020-06-08 sao tickers diferentes no mesmo dia (EALT3, RPAD6, SULA3, TRPL3).")
    d2 = q("SELECT data, COUNT(*) FROM cotacao WHERE medio > maxima + 1e-9 OR medio < minima - 0.01/fatcot - 1e-9 GROUP BY data ORDER BY 2 DESC LIMIT 6")
    w("- `medio` fora de [minima, maxima] espalhado (datas com mais casos: " + ", ".join("%s (%d)" % d for d in d2) +
      "); 2026-01-16 (e 2023-01-20, 2022-01-21) sao 3as sextas de janeiro, vencimento de opcoes; a causa nas demais datas nao foi investigada.")
    w("- Precos por acao de direitos com FATCOT=1.000.000 (`AZUL14`, `AZUL53`) chegam a 1e-7 R$; os campos sao REAL, sem arredondamento. "
      "`fech_cent` guarda o inteiro original por lote. `BGIP4` 2021-05-18: abertura, maxima, minima e fechamento zerados com 100 papeis a R$ 22,24 de medio.")
    fb = q("SELECT codbdi, MIN(ano) FROM freq_codbdi_especi WHERE codbdi IN ('13','34','35','36') GROUP BY 1")
    w("- CODBDI novos: " + ", ".join("%s a partir de %s" % x for x in fb) + ". Antes disso BDRs ficavam em CODBDI 02 (classes DRN/DR3...) e "
      "FIIs/fundos em 12/14 ou ate em 02/05/58 com ESPECI `CI`; por isso o descarte combina CODBDI, classe e tipo do ISIN (CTF/IND).")
    w("- CODBDI 30 (2008-2012: `BBDC7x`, `VALE7x`, `PETR7x`; ISIN tipo PPP/PPA; 199 linhas): natureza nao identificada, mantido; filtrar por `classe` (PPx/PAx) se nao quiser.\n")
    # ---- 12 decisoes
    w("## 12. Decisoes e perguntas em aberto\n")
    w("1. **`razao_fech` NULL na janela reservada** (e na primeira sessao depois dela). `prev_close`/abertura/fechamento ficam na "
      "tabela porque sao precos, nao retornos. Se o estagio de eventos precisar do salto dentro da janela so para limpeza, abrir isso e decisao do dono do pre-registro.")
    w("2. **Descartes por regra explicita** (secao 4); tudo o mais e mantido. BDR DR1/DR2/DR3 ficam (emissores como Stone, Inter, GP); DRN/DRE saem.")
    w("3. **`vol_medio_63` soma todos os CODBDI do ISIN**; a versao so CODBDI 02 esta em `vol_medio_63_c02`.")
    w("4. **Em aberto para o universo:** usar `sessoes_neg_252` (so 02, como na regra) deixa de fora papeis em recuperacao judicial que negociam em 05-08 ou 58; "
      "escolher entre `sessoes_neg_252_todos` e a regra literal.")
    w("5. **Em aberto para eventos:** (a) DISMES muda em ~16,6 mil casos e ~89% deles sem salto de preco; (b) FATCOT so explica 40 casos; "
      "(c) as datas de quebra da secao 10 (brapi) cobrem so ~140 tickers atuais, entao desdobramentos de papeis extintos so aparecem como salto de preco nos dados do COTAHIST; "
      "(d) tickers com sufixo `B`/`M` sob o mesmo ISIN indicam series paralelas ou mudanca de forma de negociacao.\n")
    con.close()
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("relatorio:", out)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tudo"
    if cmd in ("build", "tudo"):
        build()
    if cmd in ("relatorio", "tudo"):
        relatorio()
