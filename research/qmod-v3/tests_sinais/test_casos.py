"""Casos de borda e da emenda rc6 (revisão externa 7). Sintéticos (painel montado à mão + qmodv3.sim com preços
constantes, nenhum retorno) e reais (fichas em 28/06/2019).

    python3 -I tests_sinais/test_casos.py
"""
import math
import os
import sys
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from qmodv3.sim import Sim, Market, Params  # noqa: E402
from qmodv3 import scoring as sc  # noqa: E402
from qmodv3.sinais import (Config, Painel, Sinais, sinais_para_sim, selecao, DIM_NF, V_NF, DIM_FIN, V_FIN,  # noqa: E402
                           configs_etapa, grupos_em, setor_normalizado)

TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


# ------------------------------------------------------------------ painel sintético
def nomes(tab):
    out = []
    for ms in tab.values():
        for mm in ms:
            out += list(mm[0]) if isinstance(mm[0], tuple) else list(mm)
    return out


def ficha(cd, setor="S", macro="demais", fin=False, val=0.5, **kw):
    ms = nomes(DIM_FIN if fin else DIM_NF)
    f = {"cd": cd, "no_universo": True, "elim": False, "elim_motivos": [], "fin": fin, "setor": setor, "macro": macro,
         "m": {n: val for n in ms}, "m_motivo": {}, "vm": {n: val for n in (V_FIN if fin else V_NF)},
         "info_ok": True, "trava_compra": [], "G": False, "MS": 0.5, "mu": 0.2, "stress_ok": True,
         "mc_identificacao": "proprio", "bloqueio8": False, "vol": 0.02, "motivo_universo": None}
    f.update(kw)
    return f


def painel_sint(mods=None, n=20, cfg=None):
    """n empresas iguais exceto pelo valor; 1 e 2 ficam no topo (elegíveis)."""
    fs = {}
    for cd in range(1, n + 1):
        fs[cd] = ficha(cd, val=float(n - cd + 1))
    for cd, kw in (mods or {}).items():
        fs[cd].update(kw)
    return Painel("2024-01-31", fs, cfg or Config.completo())


def bdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def estrat(painel, cfg, L=(1, 2)):
    tk = {cd: "T%d" % cd for cd in painel.fichas}

    def f(d, sim):
        return sinais_para_sim(painel, set(L), cfg, lambda cd: tk[cd], lambda cd: [tk[cd]])
    return f


def mercado(n_days=25, queda=False, start=date(2024, 1, 2), T=("T1", "T2")):
    days = bdays(start, n_days)
    ib = {d: (100.0 if (not queda or i <= 21) else 70.0) for i, d in enumerate(days)}
    return Market(days=days, close={t: {d: 10.0 for d in days} for t in T}, ibov=ib)


def relaxed(**kw):
    base = dict(reserve_mode="none", buy_limit=1.0, band=2.0, sec_limit=1.0, sec_band=2.0)
    base.update(kw)
    return Params(**base)


def compras(s, origem):
    return {x[1] for x in s.sent if x[2] == origem}


# ------------------------------------------------------------------ emenda rc6, item 1: J2c
@test
def j2c_bloqueia_compra_ordinaria():
    cfg = Config.completo()
    P = painel_sint({1: {"trava_compra": ["J2c"]}})
    s = Sim(mercado(), estrat(P, cfg), relaxed()).run()
    assert compras(s, "op") == {"T2"}, s.sent                       # só J2c em T1: sem compra ordinária


@test
def j2c_bloqueia_compra_extra():
    cfg = Config.completo()
    P = painel_sint({1: {"trava_compra": ["J2c"]}})
    s = Sim(mercado(45, queda=True), estrat(P, cfg), relaxed(reserve_mode="trigger", aporte=0.0))
    s.K["res"] = 1_000.0
    s.run()
    assert compras(s, "lib") == {"T2"}, s.sent                      # extra só para T2


@test
def j2c_nao_vende_posicao():
    cfg = Config.completo()
    P = painel_sint({1: {"trava_compra": ["J2c"]}})
    s = Sim(mercado(50, start=date(2024, 3, 1)), estrat(P, cfg), relaxed())   # inclui a revisão de abril
    s.qty["T1"], s.basis["T1"], s.cumf["T1"] = 100, 1000.0, 1.0
    s.qhist["T1"] = [(date(2023, 1, 2), 100, 1.0)]
    s.run()
    assert not [f for f in s.fills if f[1] == "T1" and f[2] == "sell"] and s.qty["T1"] == 100
    assert "T1" in s.L


@test
def j2b_repetida_vende():
    cfg = Config.completo()
    P = painel_sint({1: {"elim": True, "elim_motivos": ["J2b_repetida"]}})
    s = Sim(mercado(25), estrat(P, cfg), relaxed())
    s.qty["T1"], s.basis["T1"], s.cumf["T1"] = 100, 1000.0, 1.0
    s.qhist["T1"] = [(date(2023, 1, 2), 100, 1.0)]
    s.run()
    assert s.qty["T1"] == 0 and 1 not in P.P


# ------------------------------------------------------------------ emenda rc6, item 2: identificação do MC
@test
def mc_hipotese_permite_ordinaria_bloqueia_extra():
    cfg = Config.completo()
    P = painel_sint({1: {"mc_identificacao": "hipotese"}})
    s = Sim(mercado(), estrat(P, cfg), relaxed()).run()
    assert compras(s, "op") == {"T1", "T2"}
    s = Sim(mercado(45, queda=True), estrat(P, cfg), relaxed(reserve_mode="trigger", aporte=0.0))
    s.K["res"] = 1_000.0
    s.run()
    assert compras(s, "lib") == {"T2"}
    cfg7 = Config.completo(ms_extras=False)                          # nem a comparação sem MS compra extra em T1
    s = Sim(mercado(45, queda=True), estrat(P, cfg7), relaxed(reserve_mode="trigger", aporte=0.0))
    s.K["res"] = 1_000.0
    s.run()
    assert compras(s, "lib") == {"T2"}


@test
def mc_nao_identificado_sem_compras_mantem_posicao():
    cfg = Config.completo()
    P = painel_sint({1: {"mc_identificacao": "nao_identificado"}})
    s = Sim(mercado(), estrat(P, cfg), relaxed()).run()
    assert compras(s, "op") == {"T2"}
    s = Sim(mercado(45, queda=True), estrat(P, cfg), relaxed(reserve_mode="trigger", aporte=0.0))
    s.K["res"] = 1_000.0
    s.qty["T1"], s.basis["T1"], s.cumf["T1"] = 10, 100.0, 1.0
    s.qhist["T1"] = [(date(2023, 1, 2), 10, 1.0)]
    s.run()
    assert compras(s, "lib") == {"T2"} and s.qty["T1"] == 10
    assert P.V.get(1) is not None                                     # sinais continuam definidos


@test
def ausente_identificacao_vale_proprio():
    cfg = Config.completo()
    P = painel_sint()
    for f in P.fichas.values():
        f.pop("mc_identificacao")
    sig = sinais_para_sim(P, {1, 2}, cfg, lambda cd: "T%d" % cd, lambda cd: ["T%d" % cd])
    assert sig["V"]["T1"] is not None and "T1" in sig["stress_ok"] and sig["MS"]["T1"] == 0.5


# ------------------------------------------------------------------ experimento 8 e etapa 7
@test
def bloqueio_absoluto_so_ordinaria():
    cfg = Config.completo(bloqueio_absoluto=True)
    P = painel_sint({1: {"bloqueio8": True}, 2: {"bloqueio8": None}})  # bloqueado e inconclusivo
    s = Sim(mercado(T=("T1", "T2", "T3")), estrat(P, cfg, L=(1, 2, 3)), relaxed()).run()
    assert compras(s, "op") == {"T3"}
    s = Sim(mercado(45, queda=True, T=("T1", "T2", "T3")), estrat(P, cfg, L=(1, 2, 3)),
            relaxed(reserve_mode="trigger", aporte=0.0))
    s.K["res"] = 1_000.0
    s.run()
    assert compras(s, "lib") == {"T1", "T2", "T3"}                    # o bloqueio não alcança as extras


@test
def etapa7_sem_ms():
    P = painel_sint({1: {"MS": None}, 2: {"MS": 0.05}})
    s1 = sinais_para_sim(P, {1, 2}, Config.completo(), lambda cd: "T%d" % cd, lambda cd: ["T%d" % cd])
    s7 = sinais_para_sim(P, {1, 2}, Config.completo(ms_extras=False), lambda cd: "T%d" % cd, lambda cd: ["T%d" % cd])
    assert s1["MS"]["T1"] is None and s1["mu"]["T2"] == 0.2
    assert s7["MS"]["T1"] == 0.0 and s7["mu"]["T1"] == -math.inf


# ------------------------------------------------------------------ cobertura de Q e essenciais
@test
def essencial_ausente_invalida_dimensao():
    P = painel_sint({1: {"m": dict(ficha(1)["m"], roic=None), "m_motivo": {"roic": "capital_investido_nao_positivo"}}},
                    cfg=Config.completo())
    assert P.dims[1]["D1"] is None and P.Q.get(1) is None
    assert any(m.startswith("Q_indefinido:D1:essencial_ausente(roic=capital_investido_nao_positivo)")
               for m in P.fichas[1]["exclusao"]), P.fichas[1]["exclusao"]


@test
def essencial_com_alternativa_conta_uma_vez():
    m = dict(ficha(1)["m"], fco_lucro=None, caixa_ebitda_3a=None)
    P = painel_sint({1: {"m": m}})
    assert P.dims[1]["D2"] is not None                                # accruals sozinha: 1 de 2 métricas = metade
    assert abs(P.dims[1]["D2"] - P.ranks["accruals"][1]) < 1e-12


@test
def cobertura_completo_exige_2_de_3():
    m = dict(ficha(1)["m"])
    for k in ("cresc_receita_ps", "emissao"):                          # D4 e D5 sem essencial; só D2 válida
        m[k] = None
    P = painel_sint({1: {"m": m}})
    assert P.Q.get(1) is None
    raw, _ = P.q_para(("D1", "D3"))
    assert raw[1] is not None                                          # na etapa-base Q existe


@test
def fallback_setor_macro_todas():
    fs = {}
    for cd in range(1, 9):
        fs[cd] = ficha(cd, setor="A", macro="demais", val=float(cd))
    for cd in range(9, 16):
        fs[cd] = ficha(cd, setor="B", macro="demais", val=float(cd))
    fs[16] = ficha(16, setor=None, macro=None, val=16.0)
    P = Painel("2024-01-31", fs, Config.completo())
    r = P.ranks["roic"]
    assert abs(r[4] - 3.5 / 8) < 1e-12                                 # setor A (8 com a métrica)
    assert abs(r[10] - 9.5 / 15) < 1e-12                               # setor B tem 7 → macrogrupo (15)
    assert abs(r[16] - 15.5 / 16) < 1e-12                              # sem setor nem macro → todas (16)
    assert P.grupo_rank(4, "roic") == ("setor", "A") and P.grupo_rank(10, "roic") == ("macro", "demais")
    assert P.grupo_rank(16, "roic") == ("todas", None)


@test
def financeiras_so_entre_financeiras():
    fs = {}
    for cd in range(1, 9):
        fs[cd] = ficha(cd, setor="Bancos", macro="financeiras", fin=True, val=float(cd))
    for cd in range(9, 21):
        fs[cd] = ficha(cd, setor="Bancos", macro="financeiras", fin=False, val=float(cd))   # holdings no plano comercial
    P = Painel("2024-01-31", fs, Config.completo())
    assert abs(P.ranks["f_ey"][4] - 3.5 / 8) < 1e-12                   # 8 bancos entre si
    assert set(P.ranks["f_ey"]) == set(range(1, 9)) and set(P.ranks["ey"]) == set(range(9, 21))


@test
def grupo_economico_e_lista_concentrada():
    fs = {cd: ficha(cd, val=float(30 - cd)) for cd in range(1, 30)}
    fs[7617], fs[19348] = ficha(7617, val=40.0), ficha(19348, val=39.0)   # Itaúsa e Itaú
    P = Painel("2024-01-31", fs, Config.completo())
    L = selecao(P, set(), Config.completo())
    assert 7617 in L and 19348 not in L
    L20 = selecao(P, set(), Config.completo(N=20))
    assert len(L20) <= 20 and 19348 not in L20
    assert grupos_em("2019-06-28").get(24295) == "petrobras_br" and grupos_em("2019-07-01").get(24295) is None


@test
def configs_das_etapas():
    c = Config.etapa1()
    e2a = configs_etapa(c, "2a")
    assert e2a[0][1].dims_ativas == ("D1", "D2", "D3") and dict(e2a[1][1].pesos_dim)["D2"] == 0.5
    assert [x[1].N for x in configs_etapa(c, "3b")] == [20, 15, 25]
    assert [round(x[1].etapas[0][0], 2) for x in configs_etapa(c, "6")[1:3]] == [0.10, 0.20]
    assert configs_etapa(c, "7")[0][1].ms_extras is False and configs_etapa(c, "8")[2][1].g_cap_real == 0.08
    assert setor_normalizado("Máqs., Equip., Veíc. e Peças") == "Máquinas, Equipamentos, Veículos e Peças"


# ------------------------------------------------------------------ casos reais (28/06/2019)
_S = {}


def real():
    if not _S:
        from pit import PIT
        S = Sinais(PIT(), Config.completo(trava_origem="2019-01-31"))
        _S["S"], _S["P"] = S, S.mes("2019-06-28")
    return _S["S"], _S["P"]


@test
def real_unit_taesa():
    S, P = real()
    f = P.fichas[20257]
    assert f["grupo_instrumento"] == "UNT" and f["ticker"] == "TAEE11"
    mc = S.p.mc(20257, "2019-06-28")
    assert set(mc["partes"]) <= {"ON", "PN"} and abs(f["mc"] - sum(x["preco"] * x["n"] for x in mc["partes"].values())) < 1e-6


@test
def real_banco_itau():
    S, P = real()
    f = P.fichas[19348]
    assert f["classe"] == "banco" and f["fin"] and all(f["J"][c]["nota"] == "nao_aplicavel" for c in ("J4", "J5", "J6"))
    assert set(f["m"]) == set(nomes(DIM_FIN)) and f["Q"] is not None
    assert P.grupo_rank(19348, "f_roe")[0] in ("setor", "macro")


@test
def real_pl_negativo_gol():
    S, P = real()
    f = P.fichas[19569]
    assert f["J"]["J1"]["sinal"] and 19569 not in P.P and "eliminatorio:J1" in f["exclusao"]


@test
def real_fallback_setor():
    S, P = real()
    peq = [cd for cd in P.P if P.grupo_rank(cd, "roic")[0] == "macro"]
    gr = [cd for cd in P.P if P.grupo_rank(cd, "roic")[0] == "setor"]
    assert peq and gr
    cd = peq[0]
    f = P.fichas[cd]
    pares = [c for c in P.P if P.fichas[c]["macro"] == f["macro"] and P.fichas[c]["m"].get("roic") is not None]
    w = sc.winsorize({c: P.fichas[c]["m"]["roic"] for c in P.P if P.fichas[c]["m"].get("roic") is not None})
    assert abs(P.ranks["roic"][cd] - sc.pct_rank(w[cd], [w[c] for c in pares])) < 1e-12


@test
def real_motivos_de_exclusao():
    S, P = real()
    for cd, f in P.fichas.items():
        assert (cd in P.E) == (not f["exclusao"]), (cd, f["exclusao"])
    assert all(P.Q[cd] >= 0.5 and P.V[cd] is not None for cd in P.E)


def main():
    falhas = 0
    for fn in TESTS:
        try:
            fn()
            print("ok  ", fn.__name__)
        except Exception as e:  # noqa: BLE001
            falhas += 1
            print("FALHA", fn.__name__, type(e).__name__, e)
    print("%d/%d casos passaram" % (len(TESTS) - falhas, len(TESTS)))
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
