"""Casos conferidos à mão da camada PIT (pipeline/pit.py) e da contabilidade de eventos do motor da etapa 0.

    python3 -I tests_pit/test_pit.py

Cada caso recalcula o esperado direto das tabelas (SQL cru, sem passar pela camada PIT) ou à mão, e compara.
Nenhum caso calcula retorno: só datas de disponibilidade, contagens, quantidades, valores de mercado e taxas.
"""
import math
import os
import sqlite3
import sys
import traceback
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, os.path.join(V3, "etapa0"))
from pit import PIT  # noqa: E402

BASE = os.path.join(V3, "base")
P = PIT()


def ro(nome):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, nome), uri=True)


def mais1(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def perto(a, b, tol=1e-9):
    return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(a), abs(b))


# ---------------------------------------------------------------- D+1
def test_d1_cvm():
    """ITR 2024-06-30 do Itaú (19348): não existe no próprio DT_RECEB, existe no dia seguinte (TTM, balanço, J2)."""
    receb = ro("fundamentos.sqlite").execute(
        "SELECT dt_receb FROM documento WHERE cd_cvm=19348 AND doc='ITR' AND dt_refer='2024-06-30'").fetchone()[0]
    assert receb == "2024-08-06"
    assert P.ttm(19348, receb)["_dt_refer"] == "2024-03-31"
    assert P.ttm(19348, mais1(receb))["_dt_refer"] == "2024-06-30"
    assert P.balanco(19348, receb)["_dt_refer"] == "2024-03-31"
    assert P.balanco(19348, mais1(receb))["_dt_refer"] == "2024-06-30"
    assert P.j2(19348, receb)["dt_refer"] == "2024-03-31"
    assert P.j2(19348, mais1(receb))["dt_refer"] == "2024-06-30"
    dfp = ro("fundamentos.sqlite").execute(
        "SELECT dt_receb FROM documento WHERE cd_cvm=19348 AND doc='DFP' AND dt_refer='2023-12-31'").fetchone()[0]
    assert P.n_dfp(19348, mais1(dfp)) == P.n_dfp(19348, dfp) + 1


def test_d1_fca_fre():
    """FCA: controle da Eletrobras (2437) muda no documento recebido em 2022-12-20 (vale a partir de 12-21).
    FRE: a leitura de capital do Itaú recebida em 2019-05-02 só vale a partir de 2019-05-03."""
    c = ro("cadastro.sqlite")
    ini = c.execute("SELECT disp_ini, controle_norm FROM fca_geral_pit WHERE cd_cvm=2437 ORDER BY disp_ini DESC LIMIT 1").fetchone()
    assert ini == ("2022-12-20", "PRIVADO_HOLDING")
    assert P.controle(2437, "2022-12-20")["controle"] == "ESTATAL_HOLDING"
    assert P.controle(2437, "2022-12-21")["controle"] == "PRIVADO_HOLDING"
    assert P.setor(2437, "2022-12-20")["holding"] == 0 and P.setor(2437, "2022-12-21")["holding"] == 1
    assert P.acoes_circulacao(19348, "2019-05-02")["disp"] != "2019-05-02"
    assert P.acoes_circulacao(19348, "2019-05-03")["disp"] == "2019-05-02"


# ---------------------------------------------------------------- IPCA
def test_ipca_datacao():
    """IPCA de mai/2019 vale a partir de 17/06/2019: o dia 15 caiu num sábado, passa para a segunda-feira."""
    assert date(2019, 6, 15).weekday() == 5
    disp = ro("macro.sqlite").execute("SELECT disponivel_em FROM ipca WHERE mes='2019-05'").fetchone()[0]
    assert disp == "2019-06-17"
    assert P.ipca("2019-06-14")["mes"] == "2019-04"
    assert P.ipca("2019-06-16")["mes"] == "2019-04"
    assert P.ipca("2019-06-17")["mes"] == "2019-05"
    i19 = ro("macro.sqlite").execute("SELECT indice FROM ipca WHERE mes='2019-05'").fetchone()[0]
    i26 = ro("macro.sqlite").execute("SELECT indice FROM ipca WHERE mes='2026-09'").fetchone()[0]
    assert perto(P.limiar_liquidez("2019-06-28"), 2e6 * i19 / i26)


# ---------------------------------------------------------------- CDI
def test_cdi_feriado_b3():
    """25/01/2019 (aniversário de São Paulo): sem pregão, com CDI. Saldo de 24/01 até 28/01 rende 24/01 e 25/01."""
    assert "2019-01-25" not in P.sidx and "2019-01-24" in P.sidx and "2019-01-28" in P.sidx
    m = ro("macro.sqlite")
    r24 = m.execute("SELECT taxa FROM cdi WHERE data='2019-01-24'").fetchone()[0]
    r25 = m.execute("SELECT taxa FROM cdi WHERE data='2019-01-25'").fetchone()[0]
    assert m.execute("SELECT COUNT(*) FROM cdi WHERE data IN ('2019-01-26','2019-01-27')").fetchone()[0] == 0
    assert perto(P.cdi_fator("2019-01-24", "2019-01-28"), (1 + r24) * (1 + r25), 1e-14)
    assert P.proxima_sessao("2019-01-24") == "2019-01-28"


# ---------------------------------------------------------------- taxas de 10 anos
def test_taxa_vencimento_mais_proximo():
    """28/06/2019: alvo 28/06/2029. Prefixado mais próximo: NTN-F 01/01/2029 (178 dias); real: NTN-B 15/08/2026
    (1.048 dias; a NTN-B 2035 fica a 2.148). Sem interpolação."""
    r = P.taxas("2019-06-28")
    assert (r["pre"]["titulo"], r["pre"]["vencimento"], r["pre"]["taxa"]) == ("NTN-F", "2029-01-01", 0.0751)
    assert (r["real"]["titulo"], r["real"]["vencimento"]) == ("NTN-B", "2026-08-15")
    assert perto(r["real"]["taxa"], 0.0321)
    pi = 1.0751 / 1.0321 - 1
    assert perto(r["pi"], pi) and perto(r["g"], 1.02 * (1 + pi) - 1)
    # sem interpolação: onde a base tem vencimentos dos dois lados de 10 anos, o 10a interpolado difere
    i = ro("macro.sqlite").execute("SELECT y_pre, flag_pre FROM tesouro_10a WHERE data='2020-06-30'").fetchone()
    assert i[1] not in ("curto", "longo") and P.taxas("2020-06-30")["y_pre"] != i[0]


def test_taxa_empate_e_sem_cotacao():
    """15/05/2025: alvo 15/05/2035; NTN-B e NTN-B Principal vencem em 15/05/2035 (empate) -> sem cupom.
    Sábado 29/06/2019: vale a cotação de 28/06."""
    m = ro("macro.sqlite")
    tits = {r[0] for r in m.execute("SELECT titulo FROM tesouro_titulos WHERE data='2025-05-15' AND vencimento='2035-05-15' AND valido=1")}
    assert {"NTN-B", "NTN-B Principal"} <= tits
    r = P.taxas("2025-05-15")
    assert r["real"]["titulo"] == "NTN-B Principal" and r["real"]["distancia_dias"] == 0
    tx = m.execute("SELECT taxa_compra FROM tesouro_titulos WHERE data='2025-05-15' AND vencimento='2035-05-15' AND titulo='NTN-B Principal'").fetchone()[0]
    assert perto(r["y_real"], tx)
    s = P.taxas("2019-06-29")
    assert s["pre"]["data_cotacao"] == "2019-06-28" and s["pre"]["defasada"] and s["y_pre"] == 0.0751


# ---------------------------------------------------------------- universo com units
def _sessoes_c02(isin, t, n):
    ses = P.sessoes(None, t)[-n:]
    c = ro("precos.sqlite")
    return c.execute("SELECT COUNT(*), COALESCE(SUM(voltot),0) FROM cotacao WHERE isin=? AND codbdi='02' AND data BETWEEN ? AND ?",
                     (isin, ses[0], ses[-1])).fetchone()


def test_universo_units_jun2019():
    """jun/2019 (seção 1.8, ponto 6): BPAC3/BPAC5 com 155/175 pregões em 252; ON e PN da Taesa com menos de R$ 1 mi
    por dia. Ambas entram só pelas units (BPAC11, TAEE11), que são a classe negociada."""
    t = "2019-06-28"
    u = P.universo(t)
    assert _sessoes_c02("BRBPACACNOR7", t, 252)[0] == 155 and _sessoes_c02("BRBPACACNPA0", t, 252)[0] == 175
    for isin in ("BRTAEEACNOR9", "BRTAEEACNPR6"):
        assert _sessoes_c02(isin, t, 63)[1] / 63 < 1e6
    for cd, isin, tk in ((22616, "BRBPACUNT006", "BPAC11"), (20257, "BRTAEECDAM10", "TAEE11")):
        m = u[cd]
        assert m.incluida and m.via_unit and m.instrumento == isin and m.ticker == tk, (cd, m)
        n, v = _sessoes_c02(isin, t, 252)[0], _sessoes_c02(isin, t, 63)[1]
        assert n >= 200
        tot = sum(_sessoes_c02(i, t, 63)[1] for i in P.isins_cd[cd]) / 63
        assert perto(m.vol_medio_63, tot, 1e-9) and tot >= m.limiar
    # sem as units, BPAC falha na regra 1 (nenhuma ON/PN com 200 pregões)
    acoes = [x for x in u[22616]["instrumentos"] if x["grupo"] in ("ON", "PN")]
    assert max(x["sessoes_252"] for x in acoes) < 200
    assert P.unit_composicao(20257, t)["estado"] == "ok" and (P.unit_composicao(20257, t)["on"], P.unit_composicao(20257, t)["pn"]) == (1, 2)
    assert P.unit_composicao(22616, t)["estado"] in ("vazio", "nao_parseado")       # composição só legível em 2021
    assert "unit_composicao_desconhecida" in u[22616].flags
    assert P.unit_composicao(22616, "2021-06-30")["on"] == 1 and P.unit_composicao(22616, "2021-06-30")["pn"] == 2


# ---------------------------------------------------------------- N antes e depois de 2020
def test_n_fre_tesouraria_e_composicao():
    """Banco do Brasil (1023). jun/2019: FRE (capital integralizado ON − tesouraria do fim de 2017 informada no FRE).
    jun/2021: composição do capital do último ITR/DFP recebido (ações − tesouraria)."""
    c, f = ro("cadastro.sqlite"), ro("fundamentos.sqlite")
    cap = c.execute("SELECT qtd_on, disponivel_em FROM fre_capital_total WHERE cd_cvm=1023 AND tipo_capital='Capital Integralizado' "
                    "AND primeira_obs=1 AND disponivel_em < '2019-06-28' ORDER BY disponivel_em DESC LIMIT 1").fetchone()
    tes = c.execute("SELECT SUM(qtd_final) FROM v_tesouraria_fim_exercicio WHERE cd_cvm=1023 AND dt_fim_exercicio='2017-12-31' "
                    "AND classe_norm='ON' AND disponivel_em < '2019-06-28' AND versao_n = (SELECT MAX(versao_n) FROM "
                    "v_tesouraria_fim_exercicio WHERE cd_cvm=1023 AND dt_fim_exercicio='2017-12-31' AND classe_norm='ON' "
                    "AND disponivel_em < '2019-06-28')").fetchone()[0]
    assert tes and tes > 0
    n = P.acoes_circulacao(1023, "2019-06-28")
    assert n["fonte"] == "fre" and perto(n["on"], cap[0] - tes) and n["pn"] == 0
    q = f.execute("SELECT qt_on - tes_on FROM acoes WHERE cd_cvm=1023 AND dt_receb < '2021-06-30' ORDER BY dt_receb DESC LIMIT 1").fetchone()[0]
    n2 = P.acoes_circulacao(1023, "2021-06-30")
    assert n2["fonte"] == "composicao" and perto(n2["on"], q)


def test_n_escala_e_evento():
    """Itaú (19348): bonificação de 50% com data-ex 21/11/2018 aplicada à leitura do FRE de 2018 a partir da data-ex;
    composição de 2020+ informada em milhares (corrigida ×1000 contra a leitura anterior, marcada)."""
    a = P.acoes_circulacao(19348, "2018-11-20")
    b = P.acoes_circulacao(19348, "2018-11-21")
    assert a["fator_on"] == 1.0 and perto(b["on"], a["on"] * 1.5) and perto(b["pn"], a["pn"] * 1.5)
    c = P.acoes_circulacao(19348, "2024-06-28")
    q = ro("fundamentos.sqlite").execute("SELECT qt_on - tes_on FROM acoes WHERE cd_cvm=19348 AND dt_receb < '2024-06-28' "
                                         "ORDER BY dt_receb DESC LIMIT 1").fetchone()[0]
    assert "escala_x1000" in c["flags"] and perto(c["on"], q * 1000)


# ---------------------------------------------------------------- MC com componente pouco negociada
def test_mc_componente_fina():
    """Iguatemi (8672) em 30/06/2022: a PN não negociou nos 21 pregões (IGTI4 só estreia em set/2022). rc6: o residual
    da unit IGTI11 (1 ON + 2 PN) no pregão de 30/06 dá P_PN = (P_unit − P_ON)/2 = (17,99 − 2,31)/2 = 7,84, mais de 2 vezes
    P_ON: rejeitado. Hipótese de preço igual por ação pelo instrumento negociado (a unit, de maior volume): P(IGTI11)/3.
    MC = P(IGTI3)·N_ON + P(IGTI11)/3·N_PN (o mesmo número da rc5, agora 'hipotese', com 29% das ações)."""
    t = "2022-06-30"
    r = P.mc(8672, t)
    c = ro("precos.sqlite")
    p_on = c.execute("SELECT fechamento FROM cotacao WHERE isin='BRIGTIACNOR8' AND data<=? ORDER BY data DESC LIMIT 1", (t,)).fetchone()[0]
    p_u = c.execute("SELECT fechamento FROM cotacao WHERE isin='BRIGTICDAM16' AND data<=? ORDER BY data DESC LIMIT 1", (t,)).fetchone()[0]
    comp = P.unit_composicao(8672, t)
    assert (comp["on"], comp["pn"]) == (1, 2)
    n = P.acoes_circulacao(8672, t)
    assert r["incerto"] and "preco_hipotese_unit_pn" in r["flags"] and "residual_rejeitado_pn" in r["flags"]
    rr = r["partes"]["PN"]["residual_rejeitado"]
    assert rr["data"] == t and perto(rr["preco"], (p_u - p_on) / 2) and rr["preco"] > 2 * p_on
    assert r["identificacao"] == "hipotese" and perto(r["frac_hipotese"], n["pn"] / (n["on"] + n["pn"]))
    assert perto(r["mc"], p_on * n["on"] + p_u / 3 * n["pn"])
    # sem duplicar: a unit não entra como terceira parcela
    assert set(r["partes"]) == {"ON", "PN"}


# ---------------------------------------------------------------- J2
def test_j2_classes():
    casos = [(20184, "2019-03-31", "j2a"), (23434, "2019-03-31", "j2a"), (14613, "2019-03-31", "j2a"),
             (9415, "2019-09-30", "trava_j2c"), (19577, "2019-03-31", "j2b"), (23000, "2019-03-31", "alerta"),
             (19011, "2019-03-31", "j2a")]
    f = ro("fundamentos.sqlite")
    for cd, dref, efeito in casos:
        receb, cls = f.execute("SELECT dt_receb, classes_ampliada FROM parecer WHERE cd_cvm=? AND doc='ITR' AND dt_refer=?",
                               (cd, dref)).fetchone()
        j = P.j2(cd, mais1(receb))
        assert j["dt_refer"] == dref, (cd, j["dt_refer"])
        assert j[efeito], (cd, efeito, j)
        assert j["classes"] == cls.split(",")
        if efeito == "j2a":
            assert not j["j2b"]                                  # J2a prevalece sobre a ressalva
        if efeito == "alerta":
            assert not j["j2a"] and not j["trava_j2c"] and not j["j2b"]
        assert P.j2(cd, receb) is None or P.j2(cd, receb)["dt_refer"] != dref


# ---------------------------------------------------------------- saída documentada sem DT_CANCEL
def test_saida_documentada_sem_cancelamento():
    """OPAs em dinheiro documentadas, sem DT_CANCEL: Eletropaulo (ELPL3, liquidação em 2019-11-25, R$ 49,39) e Cielo
    (CIEL3, liquidação em 2024-08-16, R$ 5,82, quando o termo estiver na base). Lançadas na data documentada pelo
    valor documentado; até a véspera não existem; o cadastro não tem cancelamento."""
    e = sqlite3.connect("file:%s?mode=ro" % P.eventos_db, uri=True)
    casos = [("BRELPLACNOR9", "ELPL3"), ("BRCIELACNOR3", "CIEL3")]
    n = 0
    for isin, tk in casos:
        row = e.execute("SELECT sessao_saida, valor_documentado, tratamento, status, cd_cvm FROM saida_papel WHERE isin=?",
                        (isin,)).fetchone()
        if not row or row[2] != "dinheiro" or row[3] != "documentado":
            print("    %s ainda sem termo documentado na base: caso pulado" % tk)
            continue
        cad = ro("cadastro.sqlite").execute("SELECT dt_cancel FROM empresa WHERE cd_cvm=?", (row[4],)).fetchone()[0]
        assert cad is None
        s = P.saidas(row[0])
        assert isin in s and s[isin]["valor_documentado"] == row[1] and s[isin]["data"] == row[0], (tk, s.get(isin))
        assert isin not in P.saidas((date.fromisoformat(row[0]) - timedelta(days=1)).isoformat())
        assert P.cancelamento(row[4], "2026-10-30") is None
        n += 1
        print("    %s: saída em %s a R$ %.2f" % (tk, row[0], row[1]))
    assert n >= 1


# ---------------------------------------------------------------- motor: avaliação no dia do evento
def test_avaliacao_no_dia_do_evento():
    """ITUB4: bonificação de 50% com data-ex 21/11/2018. Posição de 100 ações no fim de 20/11 vira 150 na abertura de
    21/11 e é avaliada a 150 × fechamento cru de 21/11 (sem ajuste)."""
    from motor import Motor, ParamsV21
    from rodar import FontePIT

    class S:
        def review(self, a):
            return {}

        def V(self, d, c):
            return None

        def setor(self, c, d):
            return "x"
    isin = "BRITUBACNPR1"
    m = Motor(FontePIT(P), S(), ParamsV21(inicio="2018-11-19", fim="2018-11-23"))
    ev = [e for e in m.ev_ex.get("2018-11-21", []) if e["isin"] == isin]
    assert len(ev) == 1 and ev[0]["kind"] == "split" and ev[0]["factor"] == 1.5
    m.pos[isin] = 100.0
    m.ult[isin] = P.preco(isin, "2018-11-20")[0]
    m.ult[isin] = P.preco(isin, "2018-11-21")[0]
    m._eventos(2, "2018-11-21")
    px = ro("precos.sqlite").execute("SELECT fechamento FROM cotacao WHERE isin=? AND data='2018-11-21'", (isin,)).fetchone()[0]
    assert m.pos[isin] == 150.0
    assert perto(m.H()[19348], 150 * px)


# ---------------------------------------------------------------- eventos com ISIN e empresa
def test_eventos_isin():
    ev = P.eventos("2018-11-21", "2018-11-21", 19348)
    assert {e["isin"] for e in ev if e["kind"] == "split"} == {"BRITUBACNOR4", "BRITUBACNPR1"}
    assert all(e["cd_cvm"] == 19348 for e in ev)


# ---------------------------------------------------------------- capex dos sinais (rc5) e TTM dos bancos
def test_capex_com_contrato_e_ttm_bancos():
    """Copel (14311), 30/06/2023: capex dos sinais = capex (imobilizado/intangível) + capex_contrato (CPC 47/ICPC 01),
    conferido contra as linhas cruas do TTM; marcado. TTM do lucro dos controladores existe para Itaú, Bradesco e BB
    em 2021–2024, com uma base por período."""
    t = "2023-06-30"
    x = P.ttm(14311, t)
    f = ro("fundamentos.sqlite")
    rows = dict(f.execute("SELECT item, valor FROM ttm WHERE cd_cvm=14311 AND doc=? AND dt_refer=? AND metodo=? "
                          "AND item IN ('capex','capex_contrato')", (x["_doc"], x["_dt_refer"], x["_metodo"]["capex"])).fetchall())
    assert rows["capex_contrato"] != 0 and perto(x["capex"], rows["capex"] + rows["capex_contrato"])
    assert x["capex_imobilizado"] == rows["capex"] and "capex_contrato" in x["_flags"]
    a = P.anual(14311, 2022, t)
    assert perto(a["capex"], (a["capex_imobilizado"] or 0) + a["capex_contrato"])
    for cd in (19348, 906, 1023):
        for d in ("2021-06-30", "2022-12-29", "2024-09-30"):
            y = P.ttm(cd, d)
            assert y["lucro_contr"] is not None and y["_basis"] in ("con", "ind"), (cd, d)
            n = f.execute("SELECT COUNT(DISTINCT basis) FROM ttm WHERE cd_cvm=? AND doc=? AND dt_refer=?",
                          (cd, y["_doc"], y["_dt_refer"])).fetchone()[0]
            assert n == 1


# ---------------------------------------------------------------- etapa 0: bancos e controle estatal (rc5)
def test_etapa0_bancos_e_estatal():
    """Revisão de jun/2019. Itaú (banco, sem receita na base): check 3 pelo lucro dos controladores (2018 contra 2013,
    deflacionado pelo IPCA de dezembro) e check 10 pelo maior lucro entre os bancos do setor (Itaú > Bradesco > BB em
    2018). Controle estatal: CESP (2577) estatal até 19/10/2018; Telebrás (11258) estatal; Vale não."""
    from sinais import SinaisV21
    s = SinaisV21(P)
    R = "2019-06-28"
    ch, L = s.checks(19348, R, s.leaders(R))
    a, b = s.f(19348, 2018, R), s.f(19348, 2013, R)
    i1, i0 = P.ipca_mes("2018-12"), P.ipca_mes("2013-12")
    assert a.banco and a.rev is None and L == 2018
    assert ch["crescimento"] == ((a.ni_parent / b.ni_parent) / (i1 / i0) > 1) == True
    lucros = {cd: s.f(cd, 2018, R).ni_parent for cd in (19348, 906, 1023)}       # Itaú, Bradesco, BB
    assert max(lucros, key=lucros.get) == 19348 and ch["lideranca"] is True
    from sinais import STATE_V21
    assert STATE_V21[2577] == "2018-10-19" and 26620 not in STATE_V21 and STATE_V21[11258] is None
    assert s.estatal(2577, "2018-06-29")
    assert s.estatal(11258, "2020-06-30") and not s.estatal(4170, "2020-06-30")


# ---------------------------------------------------------------- trava
def test_trava():
    import trava
    try:
        P.cdi_fator("2017-01-02", "2017-02-01")
    except trava.AmostraReservada:
        pass
    else:
        raise AssertionError("cdi_fator dentro da amostra reservada deveria ser bloqueado")
    try:
        P.serie_ibov("2018-05-01", "2018-07-01")
    except trava.AmostraReservada:
        pass
    else:
        raise AssertionError("série do Ibovespa cruzando a amostra reservada deveria ser bloqueada")
    nivel, marcado = P.ibov("2020-11-20")
    assert marcado and nivel == ro("macro.sqlite").execute("SELECT nivel FROM ibov WHERE data<'2020-11-20' ORDER BY data DESC LIMIT 1").fetchone()[0]


TESTES = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    ok = 0
    for fn in TESTES:
        try:
            fn()
            print("ok  ", fn.__name__)
            ok += 1
        except Exception:
            print("FALHA", fn.__name__)
            traceback.print_exc()
    print("%d/%d casos passaram" % (ok, len(TESTES)))
    sys.exit(0 if ok == len(TESTES) else 1)
