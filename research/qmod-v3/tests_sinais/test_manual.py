"""Casos conferidos à mão com dados reais: cada valor esperado é recalculado a partir das linhas brutas das bases
(SQL direto em fundamentos/precos/macro/eventos, sem pit nem sinais), com a conta escrita, e comparado com a ficha
de qmodv3.sinais. Só sinais: nenhum retorno.

    python3 -I tests_sinais/test_manual.py

Exceção declarada: no caso D4 da Vale, as ações em circulação de cada exercício vêm de pit.acoes_circulacao (a
reconciliação de N é da camada PIT e tem testes próprios em tests_pit); receita e IPCA vêm das bases brutas.
"""
import datetime
import math
import os
import sqlite3
import statistics
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from pit import PIT  # noqa: E402
from qmodv3.sinais import Config, Sinais  # noqa: E402

BASE = os.path.join(V3, "base")


def ro(n):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, n + ".sqlite"), uri=True)


FUND, PREC, MACRO, EV, FIN = ro("fundamentos"), ro("precos"), ro("macro"), ro("eventos"), ro("financeiro")
TAX = 0.34
CASOS, FALHAS = [], []


def caso(fn):
    CASOS.append(fn)
    return fn


def confere(nome, obtido, esperado, conta, tol=1e-9):
    ok = (obtido is None and esperado is None) or (
        obtido is not None and esperado is not None and abs(obtido - esperado) <= tol * max(1.0, abs(esperado)))
    print("   %-4s %-34s %s\n        = %r ; sinais: %r" % ("ok" if ok else "ERRO", nome, conta, esperado, obtido))
    if not ok:
        FALHAS.append(nome)


# ---------------------------------------------------------------- leitura bruta
def doc(cd, tipo, dref, t, basis=None):
    rs = FUND.execute("SELECT id, basis, dt_receb FROM documento WHERE cd_cvm=? AND doc=? AND dt_refer=? AND dt_receb<? "
                      "AND tem_numeros=1", (cd, tipo, dref, t)).fetchall()
    if basis:
        rs = [r for r in rs if r[1] == basis] or rs
    rs.sort(key=lambda r: (r[1] == "con", r[2]))
    return rs[-1][0] if rs else None


def it(doc_id, item, tipo):
    r = FUND.execute("SELECT i.valor FROM item i JOIN documento d ON d.id=i.doc_id WHERE i.doc_id=? AND i.item=? AND "
                     "i.tipo_periodo=? AND i.dt_fim=d.dt_refer", (doc_id, item, tipo)).fetchone()
    return r[0] if r else None


def saldo(cd, tipo, dref, t, item, basis=None):
    return it(doc(cd, tipo, dref, t, basis), item, "saldo")


def acum(cd, tipo, dref, t, item, basis=None):
    return it(doc(cd, tipo, dref, t, basis), item, "acumulado")


def ttm_raw(cd, dref, item, basis):
    r = FUND.execute("SELECT valor FROM ttm WHERE cd_cvm=? AND dt_refer=? AND item=? AND basis=? AND metodo IN "
                     "('dfp','itr_padrao') ORDER BY metodo", (cd, dref, item, basis)).fetchone()
    return r[0] if r else None


def ic(cd, tipo, dref, t, basis=None):
    g = lambda k: saldo(cd, tipo, dref, t, k, basis) or 0.0  # noqa: E731
    return g("pl_total") + g("divida_cp") + g("divida_lp") - g("caixa") - g("aplic_fin")


def dl(cd, tipo, dref, t, basis=None):
    g = lambda k: saldo(cd, tipo, dref, t, k, basis) or 0.0  # noqa: E731
    return g("divida_cp") + g("divida_lp") - g("caixa") - g("aplic_fin")


def fech(isin, data):
    return PREC.execute("SELECT fechamento FROM cotacao WHERE isin=? AND data=?", (isin, data)).fetchone()[0]


def ipca(mes):
    return MACRO.execute("SELECT indice FROM ipca WHERE mes=?", (mes,)).fetchone()[0]


def taxa_10a(t, familias):
    d = MACRO.execute("SELECT MAX(data) FROM tesouro_titulos WHERE data<=? AND valido=1 AND titulo IN (%s)"
                      % ",".join("?" * len(familias)), (t,) + familias).fetchone()[0]
    td = datetime.date.fromisoformat(t)
    alvo = td.replace(year=td.year + 10)
    best = None
    for tit, venc, tx in MACRO.execute("SELECT titulo, vencimento, taxa_compra FROM tesouro_titulos WHERE data=? AND "
                                       "valido=1 AND taxa_compra IS NOT NULL AND titulo IN (%s)" % ",".join("?" * len(familias)),
                                       (d,) + familias):
        k = (abs((datetime.date.fromisoformat(venc) - alvo).days), 0 if tit in ("LTN", "NTN-B Principal") else 1, venc)
        if best is None or k < best[0]:
            best = (k, tx, tit, venc)
    return best[1], best[2], best[3]


p = PIT()
S = Sinais(p, Config.completo(trava_origem="2021-01-29", j5_base="d"))    # J5 d) (complementar na rc6; o padrão c tem test_j5_rc6 e test_j5_manual)
S_A = Sinais(p, Config.completo(trava_origem="2021-01-29", j5_base="a"))


# ---------------------------------------------------------------- casos
@caso
def weg_roic_2019():
    """WEG (5410), t = 28/06/2019: D1 ROIC^TTM e lucro bruto/ativo, com o TTM refeito das partes."""
    cd, t = 5410, "2019-06-28"
    f = S.ficha(cd, t)
    ytd = acum(cd, "ITR", "2019-03-31", t, "ebit")
    fy = acum(cd, "DFP", "2018-12-31", t, "ebit")
    ytd1 = acum(cd, "ITR", "2018-03-31", t, "ebit")
    ebit = ytd + fy - ytd1
    confere("EBIT TTM (ITR 1T19 + DFP18 − ITR 1T18)", f["insumos"]["nf"]["ebit"], ebit,
            "%.0f + %.0f − %.0f" % (ytd, fy, ytd1))
    i1, i0 = ic(cd, "ITR", "2019-03-31", t), ic(cd, "ITR", "2018-03-31", t)
    confere("D1 ROIC TTM", f["m"]["roic"], ebit * (1 - TAX) / ((i1 + i0) / 2),
            "%.0f × 0,66 / ((%.0f + %.0f)/2)  [IC = PL + dívida CP + LP − caixa − aplicações]" % (ebit, i1, i0))
    lb = acum(cd, "ITR", "2019-03-31", t, "lucro_bruto") + acum(cd, "DFP", "2018-12-31", t, "lucro_bruto") - \
        acum(cd, "ITR", "2018-03-31", t, "lucro_bruto")
    at = saldo(cd, "ITR", "2019-03-31", t, "ativo_total")
    confere("D1 lucro bruto TTM / ativo", f["m"]["lb_ativo"], lb / at, "%.0f / %.0f" % (lb, at))


@caso
def taesa_d3_2019():
    """Taesa (20257, unit TAEE11, regulada), t = 28/06/2019: D3 e J4 com limite de 5,5."""
    cd, t = 20257, "2019-06-28"
    f = S.ficha(cd, t)
    dref = f["dt_refer_ttm"]
    b = f["insumos"]["nf"]
    basis = FUND.execute("SELECT basis FROM documento WHERE cd_cvm=? AND doc='ITR' AND dt_refer=?", (cd, dref)).fetchone()[0]
    ebit, da = ttm_raw(cd, dref, "ebit", basis), ttm_raw(cd, dref, "da", basis)
    d = dl(cd, "ITR", dref, t, basis)
    confere("D3 DL/EBITDA", f["m"]["dl_ebitda"], d / (ebit + abs(da)), "%.0f / (%.0f + |%.0f|)" % (d, ebit, da))
    df = ttm_raw(cd, dref, "desp_fin", basis)
    fa = S_A.ficha(cd, t)
    confere("D3 cobertura, J5 a): EBIT/|3.06.02| (teto 20)", fa["m"]["cobertura"], min(ebit / abs(df), 20),
            "min(%.0f / %.0f, 20)" % (ebit, abs(df)))
    # J5 d) (análise complementar na rc6): resultado financeiro 3.06 dos 12 meses, refeito das partes em base/financeiro.sqlite
    rf_p = []
    for doc_, dr_, ordem in (("ITR", dref, "ult"), ("DFP", "2018-12-31", "ult"), ("ITR", "2018-03-31", "ult")):
        rf_p.append(FIN.execute("SELECT rf FROM documento WHERE cd_cvm=? AND doc=? AND dt_refer=? AND basis=? AND "
                                "ordem=? AND tipo_periodo='acumulado' ORDER BY versao DESC", (cd, doc_, dr_, basis, ordem)
                                ).fetchone()[0])
    rf = rf_p[0] + rf_p[1] - rf_p[2]
    confere("D3 cobertura, J5 d): EBIT/|3.06| (teto 20)", f["m"]["cobertura"], min(ebit / abs(rf), 20),
            "rf = %.0f + %.0f − %.0f = %.0f; min(%.0f / %.0f, 20)" % (rf_p[0], rf_p[1], rf_p[2], rf, ebit, abs(rf)))
    g = lambda k: saldo(cd, "ITR", dref, t, k, basis) or 0.0  # noqa: E731
    cl = g("caixa") + g("aplic_fin") - g("caixa_restrito")
    fco = ttm_raw(cd, dref, "fco", basis)
    confere("D3 (caixa livre + FCO)/dívida CP (teto 5)", f["m"]["liquidez_cp"], min((cl + fco) / g("divida_cp"), 5),
            "min((%.0f + %.0f) / %.0f, 5)" % (cl, fco, g("divida_cp")))
    confere("J4 limite (regulada)", f["J"]["J4"]["limite"], 5.5, "setor Energia Elétrica")
    print("   instrumento negociado:", f["ticker"], f["grupo_instrumento"], "| MC soma só ON e PN:", f["mc_flags"])


@caso
def weg_v_2021():
    """WEG, t = 30/06/2021: valor de mercado com o desdobramento de 2:1 (data-ex 28/04/2021) e os yields de V."""
    cd, t = 5410, "2021-06-30"
    f = S.ficha(cd, t)
    on, tes = FUND.execute("SELECT qt_on, tes_on FROM acoes WHERE cd_cvm=5410 AND doc='ITR' AND dt_refer='2021-03-31'").fetchone()
    fat = EV.execute("SELECT factor FROM evento WHERE ticker='WEGE3' AND kind='split' AND ex='2021-04-28'").fetchone()[0]
    px = fech("BRWEGEACNOR0", t)
    mc = px * (on - tes) * fat
    confere("MC", f["mc"], mc, "%.2f × (%.0f − %.0f) × %.1f" % (px, on, tes, fat))
    dref, bs = "2021-03-31", "con"
    lu = ttm_raw(cd, dref, "lucro_contr", bs)
    confere("V: EY", f["vm"]["ey"], lu / mc, "%.0f / %.0f" % (lu, mc))
    dv = -ttm_raw(cd, dref, "dividendos_pagos", bs)
    confere("V: proventos TTM (DFC) / MC", f["vm"]["dy"], dv / mc, "%.0f / %.0f" % (dv, mc))
    ebit = ttm_raw(cd, dref, "ebit", bs)
    d, nc = dl(cd, "ITR", dref, t), saldo(cd, "ITR", dref, t, "pl_nc")
    confere("V: EBIT/EV", f["vm"]["ebit_ev"], ebit / (mc + d + nc), "%.0f / (%.0f + %.0f + %.0f)" % (ebit, mc, d, nc))
    cf = []
    for a in (2018, 2019, 2020):
        r = "%d-12-31" % a
        x = acum(cd, "DFP", r, t, "fco") + acum(cd, "DFP", r, t, "capex") + (acum(cd, "DFP", r, t, "capex_contrato") or 0)
        cf.append(x)
    confere("V: caixa após investimentos 3a / MC", f["vm"]["cf3_mc"], sum(cf) / 3 / mc,
            "mean(%s) / %.0f" % (", ".join("%.0f" % x for x in cf), mc))


@caso
def weg_vc_2021():
    """WEG, t = 30/06/2021: taxas, WACC, NOPAT normalizado, ROIC normalizado, VCᵍ, VC⁰ e MS (seção 6.3)."""
    cd, t = 5410, "2021-06-30"
    f = S.ficha(cd, t)
    ypre, tp, vp = taxa_10a(t, ("LTN", "NTN-F"))
    yreal, tr, vr = taxa_10a(t, ("NTN-B", "NTN-B Principal"))
    pi = (1 + ypre) / (1 + yreal) - 1
    g = 1.02 * (1 + pi) - 1
    ke, kd = ypre + 0.05, ypre + 0.02
    print("   pré %s %s = %.4f; real %s %s = %.4f; π = %.5f; g = %.5f" % (tp, vp, ypre, tr, vr, yreal, pi, g))
    margens, rois = [], []
    for a in range(2016, 2021):
        r, r0 = "%d-12-31" % a, "%d-12-31" % (a - 1)
        e, rec = acum(cd, "DFP", r, t, "ebit"), acum(cd, "DFP", r, t, "receita")
        margens.append(e / rec)
        rois.append(e * 0.66 / ((ic(cd, "DFP", r, t) + ic(cd, "DFP", r0, t)) / 2))
    dref = "2021-03-31"
    rec_ttm = ttm_raw(cd, dref, "receita", "con")
    nopat_n = statistics.mean(margens) * rec_ttm * 0.66
    roic_n = statistics.median(rois)
    pl = saldo(cd, "ITR", dref, t, "pl_total")
    d = dl(cd, "ITR", dref, t)
    nc = saldo(cd, "ITR", dref, t, "pl_nc")
    D = max(d, 0.0)
    w = ke * pl / (pl + D) + kd * 0.66 * D / (pl + D)
    confere("NOPAT normalizado", f["val"]["nopat_norm"], nopat_n,
            "mean(margens 2016–20 = %s) × %.0f × 0,66" % (", ".join("%.4f" % x for x in margens), rec_ttm))
    confere("ROIC normalizado (mediana 5a)", f["val"]["roic_norm"], roic_n, "median(%s)" % ", ".join("%.4f" % x for x in rois))
    confere("WACC", f["val"]["wacc"], w, "%.4f·%.0f/(%.0f+%.0f) + %.4f·0,66·%.0f/(...)" % (ke, pl, pl, D, kd, D))
    vcg = nopat_n * (1 - g / roic_n) / (w - g) - d - nc
    confere("VCᵍ", f["val"]["VCg"], vcg, "%.0f·(1 − %.5f/%.5f)/(%.5f − %.5f) − %.0f − %.0f" % (nopat_n, g, roic_n, w, g, d, nc))
    confere("VC⁰", f["val"]["VC0"], nopat_n / w - d - nc, "%.0f/%.5f − %.0f − %.0f" % (nopat_n, w, d, nc))
    confere("MS = 1 − MC/VCᵍ", f["MS"], 1 - f["mc"] / vcg, "1 − %.0f / %.0f" % (f["mc"], vcg))


@caso
def bb_banco_2021():
    """Banco do Brasil (1023, plano de banco), t = 30/06/2021: D1 ROE, D3 PL/ativo, V das financeiras, VCᵍ e MS."""
    cd, t = 1023, "2021-06-30"
    f = S.ficha(cd, t)
    assert f["classe"] == "banco" and f["J"]["J4"]["nota"] == "nao_aplicavel"
    dref, bb = f["dt_refer_balanco"], f["insumos"]["nf"]
    basis = p.balanco(cd, t)["_basis"]
    tb = FUND.execute("SELECT basis FROM ttm WHERE cd_cvm=? AND dt_refer=? AND item='lucro_contr' AND metodo IN "
                      "('dfp','itr_padrao')", (cd, f["dt_refer_ttm"])).fetchall()
    tbasis = p.ttm(cd, t)["_basis"]
    lu = ttm_raw(cd, f["dt_refer_ttm"], "lucro_contr", tbasis)
    plc = saldo(cd, "ITR", dref, t, "pl_contr", basis)
    plc0 = saldo(cd, "ITR", "2020-03-31", t, "pl_contr", basis)
    confere("D1 ROE TTM", f["m"]["f_roe"], lu / ((plc + plc0) / 2), "%.0f / ((%.0f + %.0f)/2)" % (lu, plc, plc0))
    pl, at = saldo(cd, "ITR", dref, t, "pl_total", basis), saldo(cd, "ITR", dref, t, "ativo_total", basis)
    confere("D3 PL/ativo", f["m"]["f_pl_ativo"], pl / at, "%.0f / %.0f" % (pl, at))
    on, tes = FUND.execute("SELECT qt_on, tes_on FROM acoes WHERE cd_cvm=1023 AND dt_refer=? AND doc='ITR'", (dref,)).fetchone()
    px = fech("BRBBASACNOR3", t)
    mc = px * (on - tes)
    confere("MC", f["mc"], mc, "%.2f × (%.0f − %.0f)" % (px, on, tes))
    confere("V: EY", f["vm"]["f_ey"], lu / mc, "%.0f / %.0f" % (lu, mc))
    confere("V: PL/MC", f["vm"]["f_pl_mc"], plc / mc, "%.0f / %.0f" % (plc, mc))
    dv = -ttm_raw(cd, f["dt_refer_ttm"], "dividendos_pagos", tbasis)
    confere("V: proventos TTM (DFC)/MC", f["vm"]["f_dy"], dv / mc, "%.0f / %.0f" % (dv, mc))
    roes = []
    for a in range(2016, 2021):
        r, r0 = "%d-12-31" % a, "%d-12-31" % (a - 1)
        ldfp = acum(cd, "DFP", r, t, "lucro_contr")
        roes.append(ldfp / ((saldo(cd, "DFP", r, t, "pl_contr") + saldo(cd, "DFP", r0, t, "pl_contr")) / 2))
    ypre, _, _ = taxa_10a(t, ("LTN", "NTN-F"))
    yreal, _, _ = taxa_10a(t, ("NTN-B", "NTN-B Principal"))
    g = 1.02 * (1 + ypre) / (1 + yreal) - 1
    ke = ypre + 0.05
    rn = statistics.median(roes)
    vcg = plc * (rn - g) / (ke - g)
    confere("ROE normalizado (mediana 5a)", f["val"]["roe_norm"], rn, "median(%s)" % ", ".join("%.4f" % x for x in roes))
    confere("VCᵍ financeira", f["val"]["VCg"], vcg, "%.0f·(%.5f − %.5f)/(%.5f − %.5f)" % (plc, rn, g, ke, g))
    confere("MS", f["MS"], 1 - mc / vcg, "1 − %.0f/%.0f" % (mc, vcg))
    pdd = ttm_raw(cd, f["dt_refer_ttm"], "pdd", tbasis)
    ok = (pl - 0.66 * abs(pdd)) / at >= 0.05 and lu > 0
    confere("estresse bancário (1 = aprova)", 1.0 if f["stress_ok"] else 0.0, 1.0 if ok else 0.0,
            "(%.0f − 0,66·|%.0f|)/%.0f = %.4f ≥ 5%% e lucro > 0" % (pl, pdd, at, (pl - 0.66 * abs(pdd)) / at))


@caso
def itau_banco_2019():
    """Itaú Unibanco (19348), t = 28/06/2019: D1 ROE (TTM na base do ITR) e J7."""
    cd, t = 19348, "2019-06-28"
    f = S.ficha(cd, t)
    bal = p.balanco(cd, t)
    tb = p.ttm(cd, t)["_basis"]
    lu = ttm_raw(cd, f["dt_refer_ttm"], "lucro_contr", tb)
    plc = saldo(cd, "ITR", bal["_dt_refer"], t, "pl_contr", bal["_basis"])
    plc0 = saldo(cd, "ITR", "2018-03-31", t, "pl_contr", bal["_basis"])
    confere("D1 ROE TTM", f["m"]["f_roe"], lu / ((plc + plc0) / 2), "%.0f / ((%.0f + %.0f)/2)" % (lu, plc, plc0))
    pl, at = saldo(cd, "ITR", bal["_dt_refer"], t, "pl_total", bal["_basis"]), \
        saldo(cd, "ITR", bal["_dt_refer"], t, "ativo_total", bal["_basis"])
    confere("J7: PL/ativo (sinal se < 5%)", 1.0 if f["J"]["J7"]["sinal"] else 0.0, 1.0 if (pl / at < 0.05 or lu < 0) else 0.0,
            "%.0f / %.0f = %.4f; lucro %.0f" % (pl, at, pl / at, lu))


@caso
def vale_d4_2024():
    """Vale (4170), t = 28/06/2024: D4 mediana do crescimento real anual da receita por ação."""
    cd, t = 4170, "2024-06-28"
    f = S.ficha(cd, t)
    rps, refs = {}, {}
    for a in range(2016, 2024):
        r = "%d-12-31" % a
        rec = acum(cd, "DFP", r, t, "receita")
        dr = FUND.execute("SELECT dt_receb FROM documento WHERE cd_cvm=? AND doc='DFP' AND dt_refer=? AND tem_numeros=1",
                          (cd, r)).fetchone()[0]
        d1 = (datetime.date.fromisoformat(dr) + datetime.timedelta(days=1)).isoformat()
        n = p.acoes_circulacao(cd, d1)
        rps[a] = rec / (n["on"] + n["pn"])
        refs[a] = (rec, n["on"] + n["pn"])
    taxas = []
    for a in range(2017, 2024):
        x = (rps[a] / rps[a - 1]) / (ipca("%d-12" % a) / ipca("%d-12" % (a - 1))) - 1
        taxas.append(x)
        print("      %d: (%.0f/%.0f)/(%.0f/%.0f) ÷ (IPCA %.2f/%.2f) − 1 = %.4f" % (
            a, refs[a][0], refs[a][1], refs[a - 1][0], refs[a - 1][1], ipca("%d-12" % a), ipca("%d-12" % (a - 1)), x))
    confere("D4 cresc. real receita/ação (mediana)", f["m"]["cresc_receita_ps"], statistics.median(taxas),
            "median(%s)" % ", ".join("%.4f" % x for x in taxas))


@caso
def gol_j1_2019():
    """Gol (19569), t = 28/06/2019: J1 (PL dos controladores ≤ 0)."""
    cd, t = 19569, "2019-06-28"
    f = S.ficha(cd, t)
    plc = saldo(cd, "ITR", f["dt_refer_balanco"], t, "pl_contr")
    confere("J1 PL controladores", f["J"]["J1"]["pl_contr"], plc, "ITR %s: %.0f ≤ 0 → J1" % (f["dt_refer_balanco"], plc))
    assert f["J"]["J1"]["sinal"] is True and "J1" in f["elim_motivos"]


@caso
def petrobras_j3_2019():
    """Petrobras (9512), t = 28/06/2019: J3 (prejuízo em ≥ 2 dos 3 últimos exercícios)."""
    cd, t = 9512, "2019-06-28"
    f = S.ficha(cd, t)
    ls = [acum(cd, "DFP", "%d-12-31" % a, t, "lucro_contr") for a in (2018, 2017, 2016)]
    n = sum(1 for x in ls if x < 0)
    confere("J3 exercícios com prejuízo", float(sum(1 for x in f["J"]["J3"]["lucros"] if x < 0)), float(n),
            "lucros 2018/17/16 = %s" % ", ".join("%.0f" % x for x in ls))
    assert f["J"]["J3"]["sinal"] is (n >= 2)


@caso
def klabin_j5_2019():
    """Klabin (12653), t = 28/06/2019: J5 a) (rc5), cobertura EBIT/|despesa financeira| < 1."""
    cd, t = 12653, "2019-06-28"
    f = S_A.ficha(cd, t)                                   # variante a) (regra registrada na rc5)
    dref = f["dt_refer_ttm"]
    ebit, df = ttm_raw(cd, dref, "ebit", "con"), ttm_raw(cd, dref, "desp_fin", "con")
    confere("J5 cobertura", f["J"]["J5"]["ebit"] / abs(f["J"]["J5"]["desp_fin"]), ebit / abs(df),
            "%.0f / |%.0f| < 1 → J5" % (ebit, df))
    assert f["J"]["J5"]["sinal"] is (ebit / abs(df) < 1)


@caso
def weg_trava_2021():
    """WEGE3, t = 30/06/2021: série de retorno total (dividendos e JCP comprovados reinvestidos na data-ex, valor bruto;
    desdobramento 2:1 de 28/04/2021), β (252 pregões terminando 63 antes de t), Blume, R63 e o resíduo ε da trava."""
    t, isin = "2021-06-30", "BRWEGEACNOR0"
    f = S.ficha(5410, t)
    ses = [r[0] for r in PREC.execute("SELECT data FROM pregao ORDER BY data")]
    j = ses.index(t)
    px = dict(PREC.execute("SELECT data, fechamento FROM cotacao WHERE isin=? AND data BETWEEN ? AND ?",
                           (isin, ses[j - 64 - 252], t)))
    ib0 = dict(MACRO.execute("SELECT data, nivel FROM ibov WHERE data BETWEEN ? AND ?", (ses[j - 64 - 252], t)))
    ib = {}
    for s_ in ses[j - 64 - 252:j + 1]:                 # 3 pregões ausentes da fonte: repete o fechamento anterior
        ib[s_] = ib0.get(s_, ib.get(ses[ses.index(s_) - 1]))
    split = {r[0]: r[1] for r in EV.execute("SELECT ex, factor FROM evento WHERE ticker='WEGE3' AND kind='split' "
                                            "AND usar_no_sim=1")}
    prov, est = {}, []
    for ex, v, st in EV.execute("SELECT ex, value_per_share, status FROM evento WHERE ticker='WEGE3' AND usar_no_sim=1 "
                                "AND kind IN ('div','jcp') AND ex BETWEEN ? AND ?", (ses[j - 64 - 252], t)):
        if st == "comprovado":
            prov[ex] = prov.get(ex, 0.0) + v
        else:
            est.append(ex)
    print("   proventos comprovados na janela (data-ex: R$/ação):", ", ".join("%s: %.5f" % kv for kv in sorted(prov.items())),
          "| estimados (sem ajuste):", est or "nenhum")

    def passo(a, b):                                    # ln((P_b·f + D)/P_a)
        return math.log((px[b] * split.get(b, 1.0) + prov.get(b, 0.0)) / px[a])
    xs, ys = [], []
    for k in range(j - 63 - 251, j - 63 + 1):
        a, b = ses[k - 1], ses[k]
        if a in px and b in px:
            xs.append(math.log(ib[b] / ib[a]))
            ys.append(passo(a, b))
    mx, my = statistics.mean(xs), statistics.mean(ys)
    bh = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    confere("β̂ (MQO diário, %d pares, retorno total)" % len(xs), f["trava"]["beta_hat"], bh, "Σ(x−x̄)(y−ȳ)/Σ(x−x̄)²")
    beta = 0.67 * bh + 0.33
    confere("β Blume", f["trava"]["beta"], beta, "0,67 × %.5f + 0,33" % bh)
    ri, contas = 0.0, []
    for k in range(j - 62, j + 1):                      # todos os pregões têm negócio de WEGE3
        a, b = ses[k - 1], ses[k]
        ri += passo(a, b)
        if b in split or b in prov:
            contas.append("%s: ln((%.2f×%.1f + %.5f)/%.2f)" % (b, px[b], split.get(b, 1.0), prov.get(b, 0.0), px[a]))
    rm = math.log(ib[t] / ib[ses[j - 63]])
    confere("ln(1+R63) retorno total", f["trava"]["ln_ri"], ri,
            "Σ passos de %s a %s; passos com evento: %s" % (ses[j - 63], t, "; ".join(contas)))
    confere("ε = ln(1+Ri) − β ln(1+Rm)", f["trava"]["eps"], ri - beta * rm, "%.5f − %.5f × %.5f" % (ri, beta, rm))
    confere("disparo (1 = ε ≤ ln 0,75)", 1.0 if f["trava"]["dispara"] else 0.0,
            1.0 if ri - beta * rm <= math.log(0.75) else 0.0, "%.4f vs %.4f" % (ri - beta * rm, math.log(0.75)))
    confere("proventos estimados na janela de 63 (marcados)", float(f["trava"]["proventos_estimados_r63"]),
            float(sum(1 for e in est if ses[j - 63] < e <= t)), "contagem")


def main():
    for fn in CASOS:
        print("%s — %s" % (fn.__name__, fn.__doc__.split("\n")[0]))
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            FALHAS.append(fn.__name__)
            print("   ERRO", type(e).__name__, e)
    n = sum(1 for _ in CASOS)
    print("%d casos (8 empresas), %d conferências com falha: %s" % (n, len(FALHAS), FALHAS))
    sys.exit(1 if FALHAS else 0)


if __name__ == "__main__":
    main()
