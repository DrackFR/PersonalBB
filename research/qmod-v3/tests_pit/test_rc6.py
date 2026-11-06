"""Casos da emenda rc6 na camada PIT: identificação do valor de mercado (`pit.mc`), N do FRE (Bradesco 2016, Vale
2018–2019), `proventos_pagos` (B2) e a liberação da simulação pelo registro (trava).

    python3 -I tests_pit/test_rc6.py

Dados reais conferidos por SQL cru; casos sintéticos com a conta à mão. Nenhum retorno é calculado.
"""
import hashlib
import math
import os
import sqlite3
import sys
import tempfile
import traceback
from array import array
from collections import defaultdict

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, os.path.join(V3, "etapa0"))
import pit as pitmod  # noqa: E402
from pit import PIT, _desconta_tesouraria  # noqa: E402
import trava  # noqa: E402

BASE = os.path.join(V3, "base")
P = PIT()


def ro(nome):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, nome), uri=True)


def perto(a, b, tol=1e-9):
    return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def ultimo(isin, t):
    return ro("precos.sqlite").execute("SELECT fechamento, data FROM cotacao WHERE isin=? AND data<=? ORDER BY data DESC "
                                       "LIMIT 1", (isin, t)).fetchone()


def negociou_21(isin, t):
    ses = P.sessoes(None, t)[-21:]
    return ro("precos.sqlite").execute("SELECT COUNT(*) FROM cotacao WHERE isin=? AND data BETWEEN ? AND ?",
                                       (isin, ses[0], ses[-1])).fetchone()[0] > 0


# ====================================================================== MC, dados reais
def test_mc_schulz_2024():
    """Schulz (14664) em 28/06/2024: SHUL3 (ON, 43% das ações) não negocia desde 12/09/2022 (R$ 27,94); a rc5 usava esse
    preço defasado (MC R$ 5,49 bi). rc6: sem unit, hipótese de preço igual por ação pela SHUL4 (R$ 5,99 em 28/06):
    MC = 5,99·(N_ON + N_PN) ≈ R$ 2,14 bi, 'hipotese'; sensibilidade 0,8/1,25 na ON e o último preço próprio (= rc5)."""
    t = "2024-06-28"
    r = P.mc(14664, t)
    n = P.acoes_circulacao(14664, t)
    p_on, d_on = ultimo("BRSHULACNOR7", t)
    p_pn, d_pn = ultimo("BRSHULACNPR4", t)
    assert (p_on, d_on) == (27.94, "2022-09-12") and (p_pn, d_pn) == (5.99, t) and not negociou_21("BRSHULACNOR7", t)
    assert r["identificacao"] == "hipotese" and r["partes"]["ON"]["fonte"] == "hipotese"
    assert r["partes"]["ON"]["hipotese_de"] == "outra_classe"
    assert perto(r["mc"], p_pn * (n["on"] + n["pn"]))
    assert perto(r["frac_hipotese"], n["on"] / (n["on"] + n["pn"])) and r["frac_hipotese"] > 0.4
    assert perto(r["sens"]["mc_0.8"], 0.8 * p_pn * n["on"] + p_pn * n["pn"])
    assert perto(r["sens"]["mc_1.25"], 1.25 * p_pn * n["on"] + p_pn * n["pn"])
    assert perto(r["sens"]["mc_ultimo_proprio"], p_on * n["on"] + p_pn * n["pn"])        # o MC da rc5
    print("    Schulz 28/06/2024: rc5 R$ %.3f bi (SHUL3 a 27,94 de 2022) -> rc6 R$ %.3f bi (hipótese, %.0f%% das ações)"
          % (r["sens"]["mc_ultimo_proprio"] / 1e9, r["mc"] / 1e9, 100 * r["frac_hipotese"]))


def test_mc_brbi11_2023():
    """BR Partners (25860) em 30/06/2023: só a unit BRBI11 (1 ON + 2 PN, FCA disponível em 15/05/2023) é listada; ON e
    PN nunca negociaram. Sem outra classe, sem residual: hipótese pela unit, P = P(BRBI11)/3 nas duas classes, 100% das
    ações; sem último preço próprio."""
    t = "2023-06-30"
    r = P.mc(25860, t)
    n = P.acoes_circulacao(25860, t)
    pu, du = ultimo("BRBRBICDAM10", t)
    comp = P.unit_composicao(25860, t)
    assert (comp["estado"], comp["on"], comp["pn"]) == ("ok", 1, 2) and du == t
    assert not [i for i in P.isins_cd[25860] if P.papel[i]["grupo"] in ("ON", "PN")]
    assert r["identificacao"] == "hipotese" and r["frac_hipotese"] == 1.0
    for g in ("ON", "PN"):
        assert r["partes"][g]["fonte"] == "hipotese" and r["partes"][g]["hipotese_de"] == "unit"
        assert perto(r["partes"][g]["preco"], pu / 3)
    assert perto(r["mc"], pu / 3 * (n["on"] + n["pn"]))
    assert r["sens"]["mc_ultimo_proprio"] is None and perto(r["sens"]["mc_0.8"], 0.8 * r["mc"])
    assert set(r["partes"]) == {"ON", "PN"}                                           # a unit não duplica


def test_mc_abcb_on_nunca_negociada():
    """ABC Brasil (20958) em 30/06/2023: a ON nunca foi listada (só ABCB4). Hipótese pela PN (51% das ações na ON),
    sem último preço próprio."""
    t = "2023-06-30"
    r = P.mc(20958, t)
    n = P.acoes_circulacao(20958, t)
    p_pn, d = ultimo("BRABCBACNPR4", t)
    assert [P.papel[i]["grupo"] for i in P.isins_cd[20958]] == ["PN"]
    assert r["identificacao"] == "hipotese" and "classe_nunca_negociada_on" in r["flags"]
    assert r["partes"]["ON"]["isin"] is None and r["partes"]["ON"]["ultimo_proprio"] is None
    assert perto(r["mc"], p_pn * (n["on"] + n["pn"])) and r["sens"]["mc_ultimo_proprio"] is None
    assert perto(r["frac_hipotese"], n["on"] / (n["on"] + n["pn"]))


def test_mc_nao_identificado_cesp():
    """CESP (2577) em 29/04/2022: último negócio de ON, PNA e PNB em 25/03/2022 (incorporação), mais de 21 pregões antes;
    nenhuma unit. 'nao_identificado': MC pelo último preço próprio, só para relato; o sinal da etapa 0 trata como ausente."""
    t = "2022-04-29"
    for i in P.isins_cd[2577]:
        assert not negociou_21(i, t)
    r = P.mc(2577, t)
    assert r["identificacao"] == "nao_identificado" and "mc_nao_identificado" in r["flags"]
    n = P.acoes_circulacao(2577, t)
    p_on = ultimo(r["partes"]["ON"]["isin"], t)[0]
    p_pn = ultimo(r["partes"]["PN"]["isin"], t)[0]
    assert perto(r["mc"], p_on * n["on"] + p_pn * n["pn"]) and r["sens"] is None and r["frac_hipotese"] == 0.0
    from sinais import SinaisV21
    assert SinaisV21(P).mcap(2577, t) is None


# ====================================================================== MC sintético (residual)
class PITSint(PIT):
    """PIT sem bases: 30 pregões, empresa 1 com ON (X3), PN (X4) e unit X11 (1 ON + 2 PN). Séries no formato de
    _carrega_precos (todos os negócios no CODBDI 02). N fixado."""

    def __init__(self, series, n_on, n_pn, comp=(1, 2)):
        self.sess = ["2030-01-%02d" % (k + 1) for k in range(30)]
        self.sidx = {d: i for i, d in enumerate(self.sess)}
        self.papel = {"X3": {"grupo": "ON", "cd_cvm": 1}, "X4": {"grupo": "PN", "cd_cvm": 1},
                      "X11": {"grupo": "UNT", "cd_cvm": 1}}
        self.isins_cd = {1: ["X3", "X4", "X11"]}
        self._cache = defaultdict(dict)
        self._px = {}
        for isin, neg in series.items():
            ks = sorted(neg)
            s = {"i": array("i", ks), "p": array("d", [neg[k][0] for k in ks]),
                 "v": array("d", [neg[k][1] for k in ks]), "c02": bytearray([1] * len(ks)),
                 "i02": array("i", ks), "vcum02": array("d", [0.0])}
            for k in ks:
                s["vcum02"].append(s["vcum02"][-1] + neg[k][1])
            self._px[isin] = s
        self._n = {"on": float(n_on), "pn": float(n_pn), "flags": []}
        self._comp = comp

    def acoes_circulacao(self, cd, t):
        return dict(self._n)

    def unit_propria(self, isin, t):
        return True, {"estado": "ok", "on": self._comp[0], "pn": self._comp[1]}, "ok"


T = "2030-01-30"                                                     # índice 29; janela de 21: índices 9..29


def cenario(p_unit, vol_unit=2e5, n_on=300, n_pn=700, fim=29):
    on = {2: (50.0, 1e5)}                                             # ON: um negócio em 03/01 (defasado)
    pn = {k: (10.0, 1e6) for k in range(0, fim + 1)}
    if fim >= 29:
        pn[29] = (10.5, 1e6)
    un = {k: (p_unit, vol_unit) for k in range(5, min(fim, 26) + 1)}  # unit: último negócio em 27/01 (índice 26)
    if fim < 9:
        on, pn, un = {2: (50.0, 1e5)}, {2: (10.0, 1e6)}, {2: (p_unit, vol_unit)}
    return PITSint({"X3": on, "X4": pn, "X11": un}, n_on, n_pn)


def test_residual_sintetico():
    """Residual válido: no pregão mais recente com unit e PN (27/01: unit 31, PN 10; a PN de 30/01, 10,5, não entra),
    P_ON = (31 − 2·10)/1 = 11, entre 5 e 20. MC = 11·300 + 10,5·700 = 10.650, 'residual'. O último preço da ON (50)
    não é usado."""
    r = cenario(31.0).mc(1, T)
    on = r["partes"]["ON"]
    assert on["fonte"] == "residual" and on["data_preco"] == "2030-01-27" and perto(on["preco"], 11.0)
    assert on["residual"]["preco_unit"] == 31.0 and on["residual"]["preco_outra"] == 10.0
    assert r["identificacao"] == "residual" and r["frac_hipotese"] == 0.0 and r["sens"] is None
    assert perto(r["mc"], 11 * 300 + 10.5 * 700) and r["incerto"]
    for pu, px in ((40.0, 20.0), (25.0, 5.0)):                      # bordas inclusivas: 2× e 0,5× P_PN
        x = cenario(pu).mc(1, T)
        assert x["identificacao"] == "residual" and perto(x["partes"]["ON"]["preco"], px), (pu, x["partes"]["ON"])


def test_residual_rejeitado_e_hipotese():
    """Residual fora de [0,5; 2]·P_PN ou não positivo: rejeitado. Hipótese de preço igual por ação pelo instrumento
    negociado de maior volume.
    - unit 51: P_ON = 31 > 20; PN (R$ 30 mi em 63 pregões) > unit (R$ 4,4 mi): P_ON = P_PN(30/01) = 10,5.
      MC = 10,5·1.000 = 10.500; 30% das ações; sens: 0,8 -> 2.520 + 7.350 = 9.870; 1,25 -> 3.937,5 + 7.350 = 11.287,5;
      último próprio (ON a 50) -> 15.000 + 7.350 = 22.350.
    - unit 18: P_ON = −2: rejeitado, mesma hipótese.
    - unit 51 com volume maior que o da PN: P_ON = 51/3 = 17. MC = 17·300 + 10,5·700 = 12.450."""
    for pu in (51.0, 18.0):
        r = cenario(pu).mc(1, T)
        on = r["partes"]["ON"]
        assert ("residual_rejeitado_on" in r["flags"]) and on["fonte"] == "hipotese" and on["hipotese_de"] == "outra_classe"
        assert perto(on["residual_rejeitado"]["preco"], pu - 20.0)
        assert r["identificacao"] == "hipotese" and perto(r["frac_hipotese"], 0.3) and perto(r["mc"], 10500.0)
        assert perto(r["sens"]["mc_0.8"], 9870.0) and perto(r["sens"]["mc_1.25"], 11287.5)
        assert perto(r["sens"]["mc_ultimo_proprio"], 22350.0)
    r = cenario(51.0, vol_unit=5e6).mc(1, T)
    assert r["partes"]["ON"]["hipotese_de"] == "unit" and perto(r["partes"]["ON"]["preco"], 17.0)
    assert perto(r["mc"], 12450.0)


def test_hipotese_menor_5pct():
    """ON com 4% das ações pela hipótese (40 de 1.000): identificação 'proprio', marcada 'hipotese_menor_5pct';
    MC = 10,5·1.000; sensibilidade calculada mesmo assim."""
    r = cenario(51.0, n_on=40, n_pn=960).mc(1, T)
    assert r["identificacao"] == "proprio" and "hipotese_menor_5pct" in r["flags"]
    assert perto(r["frac_hipotese"], 0.04) and perto(r["mc"], 10500.0) and r["sens"] is not None
    r5 = cenario(51.0, n_on=50, n_pn=950).mc(1, T)                    # exatamente 5%: 'hipotese'
    assert r5["identificacao"] == "hipotese"


def test_nao_identificado_sintetico():
    """Nenhum negócio nos 21 pregões (todos os papéis só em 03/01): 'nao_identificado'; MC pelo último preço próprio,
    50·300 + 10·700 = 22.000, marcado; a etapa 0 trata o MC como ausente."""
    p = cenario(31.0, fim=2)
    r = p.mc(1, T)
    assert r["identificacao"] == "nao_identificado" and "mc_nao_identificado" in r["flags"]
    assert perto(r["mc"], 22000.0) and r["frac_hipotese"] == 0.0 and r["sens"] is None
    assert {x["fonte"] for x in r["partes"].values()} == {"ultimo_proprio"}
    from sinais import SinaisV21
    assert SinaisV21(p).mcap(1, T) is None


# ====================================================================== N do FRE
def test_bradesco_bonificacao_2016_fora_do_fre():
    """Bradesco (906): o FRE recebido em 18/05/2016 traz capital aprovado em 10/03/2016 com 2.524.364.555 ON, a
    quantidade de antes da bonificação de 10% aprovada em 10/03/2016 (FRE do evento: ON antes 2.524.364.555, depois
    2.776.801.011) e com data-ex em 18/04/2016. A bonificação não está no capital: N de jun/2016 = leitura × 1,1
    (a rc5 dava ~10% a menos). As leituras de 2015 e 2017 seguem com o evento contido."""
    c = ro("cadastro.sqlite")
    q = c.execute("SELECT qtd_on, qtd_pn FROM fre_capital_total WHERE cd_cvm=906 AND tipo_capital='Capital Integralizado' "
                  "AND primeira_obs=1 AND disponivel_em='2016-05-18'").fetchone()
    ev = c.execute("SELECT on_antes, on_depois, total_antes FROM v_evento_acoes_unico WHERE cd_cvm=906 AND "
                   "data_aprovacao='2016-03-10'").fetchone()
    assert q[0] == ev[0] and perto(q[0] + q[1], ev[2], 1e-6)
    lt = next(x for x in P._leituras_n(906) if x["disp"] == "2016-05-18")
    assert [i[2] for i in P._fre_incluidos(906, lt)] == [False]
    a = P.acoes_circulacao(906, "2016-06-30")
    assert a["disp"] == "2016-05-18" and "evento_fora_do_fre" in a["flags"]
    assert perto(a["on"], lt["on"] * 1.1, 1e-6) and perto(a["pn"], lt["pn"] * 1.1, 1e-6)
    velho = PIT(carregar_precos=False)
    velho.fre_por_quantidade = False
    b = velho.acoes_circulacao(906, "2016-06-30")
    assert perto((a["on"] + a["pn"]) / (b["on"] + b["pn"]), 1.1, 1e-6)
    for t in ("2016-03-31", "2017-06-30", "2019-06-28"):              # sem mudança fora de mai/2016–abr/2017
        x, y = P.acoes_circulacao(906, t), velho.acoes_circulacao(906, t)
        assert perto(x["on"] + x["pn"], y["on"] + y["pn"]), t


def test_cadeia_de_eventos_na_mesma_aprovacao():
    """Mahle (8575), FRE de 19/04/2012: grupamento 1:100 e desdobramento 300:1 aprovados em 10/04/2012; o capital
    (128.308.500) é o 'depois' da cadeia: contido (como na rc5)."""
    lt = next(x for x in P._leituras_n(8575) if x["disp"] == "2012-04-19")
    assert lt["cap_total"] == 128308500.0 and all(i[2] for i in P._fre_incluidos(8575, lt))


def test_vale_tesouraria_sem_n_negativo():
    """Vale (4170), FRE de 25/04/2018 e 14/05/2019: capital de 5.284.474.770 ON e 12 PN (golden shares); a tesouraria
    do fim do exercício traz 59.405.792 PNA (convertidas em ON em 2017) e 31.535.402 ON. A rc5 dava PN = −59,4 mi.
    Correção: a tesouraria que não cabe na classe vai para a outra: ON = 5.284.474.770 − 31.535.402 − 59.405.792 =
    5.193.533.576; PN = 12. Nenhuma leitura de N de nenhuma empresa tem classe negativa."""
    for disp in ("2018-04-25", "2019-05-14"):
        lt = next(x for x in P._leituras_n(4170) if x["disp"] == disp)
        assert lt["on"] == 5284474770.0 - 31535402.0 - 59405792.0 and lt["pn"] == 12.0
        assert "tesouraria_reatribuida" in lt["flags"]
    a = P.acoes_circulacao(4170, "2019-06-28")
    assert a["on"] == 5193533576.0 and a["pn"] == 12.0
    cds = set(P.capital) | set(P.tesouraria) | {r[0] for r in ro("fundamentos.sqlite").execute(
        "SELECT DISTINCT cd_cvm FROM acoes")}
    neg = [(cd, x["disp"]) for cd in cds for x in P._leituras_n(cd) if x["on"] < 0 or x["pn"] < 0]
    assert neg == [], neg[:5]


def test_escala_x1000_emae_eter_merc():
    """Erros de ×1000 em N (achados pela camada de eventos), corrigidos pela âncora de P/VPA e pela nova base na escala
    certa. Quantidades conferidas contra as linhas cruas (FRE em unidades; composição do capital em milhares):
    - EMAE (16993): o FRE de 2011 vem 1000× maior (36,9 bi de ações) e era a base; o FRE de 2012 (36.947.084) era
      multiplicado por 1000 para concordar com ela, e as composições de 2020+ (36.947 mil) viravam nova base sem ×1000.
    - Eternit (5762) e Mercantil (8540): aumento de capital (×1,63 e ×1,53) descarta a composição; a seguinte concorda
      com ela e virava nova base em milhares (51.666 e 18.010 ações).
    Correção: 51.666.000, 18.010.000 e 36.947.000 ações; P/VPA plausível."""
    c = ro("cadastro.sqlite")
    q = c.execute("SELECT qtd_on + qtd_pn FROM fre_capital_total WHERE cd_cvm=16993 AND tipo_capital='Capital Integralizado' "
                  "AND primeira_obs=1 AND disponivel_em='2012-05-03'").fetchone()[0]
    assert q == 36947084.0
    f = ro("fundamentos.sqlite")
    casos = ((16993, "2019-06-28", 36947084.0), (16993, "2021-06-30", None), (5762, "2021-06-30", None),
             (8540, "2021-06-30", None), (8540, "2025-06-30", None))
    for cd, t, esperado in casos:
        n = P.acoes_circulacao(cd, t)
        tot = n["on"] + n["pn"]
        if esperado is None:                                     # composição em milhares × 1000
            r = f.execute("SELECT qt_on + qt_pn - COALESCE(tes_on,0) - COALESCE(tes_pn,0) FROM acoes WHERE cd_cvm=? AND "
                          "dt_receb=?", (cd, n["disp"])).fetchone()[0]
            assert r < 1e6 and perto(tot, r * 1000), (cd, t, tot, r)
        else:
            assert perto(tot, esperado), (cd, t, tot)
        m = P.mc(cd, t)
        b = P.balanco(cd, t)
        pl = b.get("pl_contr") or b.get("pl_total")
        if pl and pl > 0:
            assert abs(math.log10(m["mc"] / pl)) < 1.5, (cd, t, m["mc"] / pl)
    lt0 = P._leituras_n(16993)[0]
    assert lt0["disp"] == "2011-05-03" and "escala_ancora_div1000" in P._ancora(16993, dict(lt0))["flags"]


def test_desconta_tesouraria_a_mao():
    fl = []
    assert _desconta_tesouraria(1000, 12, 30, 59, fl) == (911, 12) and fl == ["tesouraria_reatribuida"]
    fl = []
    assert _desconta_tesouraria(1000, 0, 1200, 0, fl) == (1000, 0) and fl == ["tesouraria_descartada"]
    fl = []
    # ON: 200 em tesouraria não cabem nem na ON (100) nem na PN (50 − 80): descartados; PN: 80 > 50 cabem na ON
    assert _desconta_tesouraria(100, 50, 200, 80, fl) == (20, 50) and fl == ["tesouraria_descartada",
                                                                             "tesouraria_reatribuida"]
    fl = []
    assert _desconta_tesouraria(100, 50, 300, 120, fl) == (100, 50) and fl == ["tesouraria_descartada"] * 2
    fl = []
    assert _desconta_tesouraria(100, 50, 10, 5, fl) == (90, 45) and fl == []


# ====================================================================== B2 e trava
def test_proventos_pagos_so_depois_da_ex():
    """B2: um provento com pagamento <= t e data-ex > t não aparece em t (na base de eventos de 03/11 01:26 não há mais
    pagamento anterior à data-ex; o caso da revisão, PCAR3 JCP com data-ex 23/10/2018 e pagamento 25/05/2018, vai
    sintético). Aparece a partir da data-ex."""
    t = "2018-06-29"
    assert [e for e in P.proventos_pagos("2018-01-01", t) if e["ex"] > t] == []

    class X:
        _ev = {"lista": [{"kind": "jcp", "ticker": "PCAR3", "ex": "2018-10-23", "pay": "2018-05-25", "cd_cvm": 16101},
                         {"kind": "div", "ticker": "Y3", "ex": "2018-05-02", "pay": "2018-05-25", "cd_cvm": 1}]}
    assert [e["ticker"] for e in PIT.proventos_pagos(X(), "2018-01-01", t)] == ["Y3"]
    assert [e["ticker"] for e in PIT.proventos_pagos(X(), "2018-01-01", "2018-10-23")] == ["PCAR3", "Y3"]


def test_trava_hash_registrado():
    """Hash do modelo final: 64 hexadecimais e presente na seção 'Pré-registro 2'; 'x' ou um hash fora dela não
    liberam a amostra reservada."""
    from datetime import date
    h = "ab" * 32
    d = tempfile.mkdtemp(prefix="trava_", dir=os.environ.get("PIT_TMP", "/tmp"))
    reg = os.path.join(d, "reg.md")
    open(reg, "w").write("# R\n\n## Pré-registro 1\n\nhash %s\n\n## Pré-registro 2: modelo final\n\n*Pendente.*\n" % ("cd" * 32))
    a, b = date(2013, 1, 1), date(2014, 1, 1)
    for hh in ("x", None, "cd" * 32, h):
        try:
            trava.checa_janela(a, b, hh, registro=reg)
        except trava.AmostraReservada:
            continue
        raise AssertionError("liberou com %r" % hh)
    open(reg, "w").write("# R\n\n## Pré-registro 2: modelo final\n\n| SHA-256 | `%s` |\n" % h)
    assert trava.checa_janela(a, b, h, registro=reg) and trava.checa_janela(a, b, h.upper(), registro=reg)
    assert trava.checa_janela(date(2019, 1, 1), date(2020, 1, 1))     # desenvolvimento: sem hash


def test_liberacao_pelo_registro():
    """checa_liberacao: o registro real está em 3.0-rc5 -> recusa. Em cópias: rc6 com o SHA-256 do arquivo -> libera;
    rc6 com outro hash -> recusa; rc5 com o hash certo -> recusa; 3.0 final -> libera."""
    try:
        trava.checa_liberacao()
    except trava.NaoLiberado as e:
        assert "rc5" in str(e) or "SHA-256" in str(e)
    else:
        ver, _ = trava.versao_em_vigor()
        assert trava._versao(ver) >= trava.VERSAO_MINIMA
    d = tempfile.mkdtemp(prefix="trava_", dir=os.environ.get("PIT_TMP", "/tmp"))
    esp = os.path.join(d, "espec.md")
    open(esp, "w").write("especificação de teste\n")
    h = hashlib.sha256(open(esp, "rb").read()).hexdigest()
    reg = os.path.join(d, "reg.md")

    def registro(ver, hh):
        open(reg, "w").write("# P\n\n## Pré-registro 1\n\n### Versão em vigor: %s\n\n| Item | Valor |\n|---|---|\n"
                             "| Documento | `docs/x.md`, versão %s |\n| SHA-256 | `%s` |\n\n### Histórico\n\n"
                             "| 3.0-rc5 | `%s` |\n" % (ver, ver, hh, "0" * 64))
    registro("3.0-rc6", h)
    assert trava.checa_liberacao(reg, esp) == ("3.0-rc6", h)
    registro("3.0", h)
    assert trava.checa_liberacao(reg, esp)[0] == "3.0"
    for ver, hh in (("3.0-rc6", "f" * 64), ("3.0-rc5", h), ("3.0-rc6", "x")):
        registro(ver, hh)
        try:
            trava.checa_liberacao(reg, esp)
        except trava.NaoLiberado:
            continue
        raise AssertionError("liberou com %s %s" % (ver, hh))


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
