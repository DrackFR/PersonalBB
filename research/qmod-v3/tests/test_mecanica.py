"""Testes de mecânica da v3.0-rc3 (seção 14.11): casos controlados com resultado esperado calculado à mão.
Rodar: python3 -I tests/test_mecanica.py  (a partir da pasta v3)."""
import math
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from qmodv3 import valuation as va
from qmodv3 import scoring as sc
from qmodv3 import selection as se
from qmodv3.sim import Sim, Market, Params, default_month_ends

# ------------------------------------------------------------------ utilidades


def bdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def flat_market(tickers, n=70, px=10.0, ibov=100.0, start=date(2024, 1, 2), **kw):
    days = bdays(start, n)
    return Market(days=days, close={t: {d: px for d in days} for t in tickers}, ibov={d: ibov for d in days}, **kw)


def strat(L, **kw):
    """Estratégia sintética. L e qualquer campo podem ser funções do dia."""
    def f(d, sim):
        LL = set(L(d) if callable(L) else L)
        s = {"L": LL, "V": {t: 0.5 for t in LL}, "C": {t: 0.5 for t in LL}, "info_ok": set(LL),
             "stress_ok": set(LL), "MS": {t: 0.3 for t in LL}, "mu": {t: 0.2 for t in LL}}
        s.update({k: (v(d) if callable(v) else v) for k, v in kw.items()})
        return s
    return f


def relaxed(**kw):
    """Limites frouxos, para isolar a mecânica testada dos limites de concentração."""
    base = dict(reserve_mode="none", buy_limit=1.0, band=2.0, sec_limit=1.0, sec_band=2.0)
    base.update(kw)
    return Params(**base)


def costs(s):
    return sum(q * px * s.p.cost for (_, _, side, q, px, _) in s.fills if side in ("buy", "sell"))


def spend(q, px, c=0.0015):
    return q * px * (1 + c)


def prefill(s, holdings, px=10.0):
    """Posições iniciais (custo = quantidade × preço)."""
    for t, q in holdings.items():
        s.qty[t], s.basis[t], s.cumf[t] = q, q * px, 1.0
        s.qhist[t] = [(s.days[0] - timedelta(days=365), q, 1.0)]


def daily(sim, fn):
    """Registra fn(sim) ao fim de cada pregão."""
    out, orig = {}, sim._day

    def spy(idx, d):
        orig(idx, d)
        out[d] = fn(sim)
    sim._day = spy
    return out


TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn

# ------------------------------------------------------------------ valuation


@test
def roic_proximo_de_g_e_continuo():
    v1 = va.vc_growth(10, 0.0601, 0.12, 0.06)
    v2 = va.vc_growth(10, 0.06005, 0.12, 0.06)
    assert abs(v1 - 0.2773) < 1e-3 and v2 < v1, (v1, v2)
    assert va.vc_growth(10, 0.06, 0.12, 0.06) is None          # ROIC = g: inconclusivo, sem trocar de cenário
    assert va.vc_growth(10, 0.05, 0.12, 0.06) is None
    assert abs(va.vc_no_growth(10, 0.12) - 83.333) < 1e-2       # cenário sem crescimento só como diagnóstico
    v3 = va.vc_growth(10, 0.0601, 0.12, 0.06, dl=5.0, nc=1.0)
    assert abs(v3 - (v1 - 6.0)) < 1e-12                           # patrimônio = valor operacional − DL − NC
    assert va.vc_growth(10, 0.060001, 0.12, 0.06, dl=5.0, nc=1.0) < -5.99   # ROIC → g: patrimônio → −DL−NC, não zero


@test
def dominio_k_menos_g():
    assert va.vc_growth(10, 0.20, 0.075, 0.06) is None           # WACC − g < 2 p.p.
    assert va.vc_growth(10, 0.20, 0.08, 0.06) is not None
    assert va.vc_growth(10, 0.20, 0.12, 0.10) is not None        # exatamente 2 p.p. (0,12 − 0,10 em ponto flutuante)


@test
def nopat_negativo_inconclusivo():
    assert va.vc_growth(-1, 0.2, 0.12, 0.06) is None
    assert va.margin(100, None) is None
    assert va.reverse_nonfin(-5, 100, 0.12, 0.15, 0.06, 0.04)["caso"] == "inconclusivo"
    assert va.block_absolute(-5, 100, 0.12, 0.15, 0.04) is None


@test
def valuation_reverso_casos():
    r = va.reverse_nonfin(10, 100, 0.12, 0.08, 0.06, 0.04)       # exemplo da revisão 3: não pode aprovar
    assert r["caso"] == "nao_cria_valor" and r["roic_req"] > 0.08, r
    r = va.reverse_nonfin(10, 40, 0.10, 0.20, 0.06, 0.04)        # barata: não pode aparecer como cara
    assert r["caso"] == "sem_crescimento_exigido", r
    r = va.reverse_nonfin(10, 300, 0.14, 0.30, 0.06, 0.04)
    assert r["caso"] == "cria_valor" and 0 < r["g_nom"] < 0.14 and 0 < r["reinvest"] < 1
    assert abs(r["g_real"] - ((1 + r["g_nom"]) / 1.04 - 1)) < 1e-12


@test
def experimento8_continuo_em_roic_igual_wacc():
    w, pi, n = 0.14, 0.045, 10.0
    v0 = n / w
    below = va.block_absolute(n, v0 * 1.001, w, w - 1e-9, pi)
    above = va.block_absolute(n, v0 * 1.001, w, w + 1e-9, pi)
    assert below is True and above is True                        # mesma decisão dos dois lados
    assert va.block_absolute(n, v0 * 0.999, w, w - 1e-9, pi) is False
    assert va.block_absolute(n, v0 * 0.999, w, w + 1e-9, pi) is False
    vcap = n * (1 - 0.1077 / 0.145) / (0.14 - 0.1077)             # ROIC 0,5 p.p. acima do WACC: V_cap = 79,6 > V0 = 71,4
    assert abs(vcap - 79.64) < 0.01 and va.block_absolute(n, 75.0, w, 0.145, pi) is False   # a regra da rc2 bloquearia


@test
def experimento8_equivale_a_g_real_6():
    n, w, roic, pi = 10.0, 0.14, 0.30, 0.045
    gcap = 1.06 * (1 + pi) - 1
    vcap = n * (1 - gcap / roic) / (w - gcap)
    assert va.block_absolute(n, vcap * 0.99, w, roic, pi) is False
    assert va.block_absolute(n, vcap * 1.01, w, roic, pi) is True
    r = va.reverse_nonfin(n, vcap * 1.01, w, roic, 0.06, pi)
    assert r["g_real"] > 0.06


@test
def experimento8_limitador_wacc():
    n, w, roic, pi = 10.0, 0.09, 0.20, 0.045                      # 6% real = 10,77% nominal > WACC − 2 p.p. = 7%
    vcap = n * (1 - 0.07 / roic) / 0.02
    assert abs(vcap - 325.0) < 1e-9
    assert va.block_absolute(n, 330.0, w, roic, pi) is True        # bloqueia acima de V_cap
    r = va.reverse_nonfin(n, 330.0, w, roic, 0.0, pi)
    assert r["caso"] == "cria_valor" and r["g_real"] < 0.06       # ... embora g*_real < 6%: a regra é mais exigente


@test
def estresse_piora_fluxos_negativos():
    ok = va.stress_nonfin(ebitda=100, fco=80, capex=-30, da=20, cash_free=50, debt_st=60, dl=200, lim=4.0)
    assert ok is True                                             # 70 de EBITDA: 200/70 = 2,86; 50 + 40 − 20 = 70 ≥ 60
    neg = va.stress_nonfin(ebitda=-20, fco=-40, capex=-10, da=5, cash_free=100, debt_st=0, dl=-50, lim=4.0)
    assert neg is True                                            # 100 − 60 − 5 = 35 ≥ 0 (FCO −40 vira −60, não −20)
    neg2 = va.stress_nonfin(ebitda=-20, fco=-40, capex=-10, da=5, cash_free=60, debt_st=0, dl=-50, lim=4.0)
    assert neg2 is False                                          # 60 − 60 − 5 < 0; com a fórmula antiga (−20) passaria


@test
def trava_com_beta():
    b16 = (1.6 - 0.33) / 0.67                                     # beta estimado que vira 1,6 após Blume
    assert va.guard_trigger(-0.50, -0.30, b16) is False           # resíduo −12%: explicado pelo beta
    b1 = (1.0 - 0.33) / 0.67
    assert va.guard_trigger(-0.50, -0.30, b1) is True             # resíduo −29%
    assert va.guard_trigger(-0.50, -0.30, 1.2) is True            # Blume: β = 1,134 → resíduo −28,9% ≤ ln(0,75)
    assert abs(va.blume(1.2) - 1.134) < 1e-12                     # sem o ajuste (β = 1,2) o resíduo seria −26,5%


@test
def valuation_financeiras():
    assert abs(va.vc_fin(100, 0.15, 0.14, 0.10) - 125.0) < 1e-9
    assert va.vc_fin(100, 0.15, 0.115, 0.10) is None             # ke − g < 2 p.p.
    assert va.vc_fin(100, 0.10, 0.14, 0.10) is None              # ROE ≤ g
    assert abs(va.vc_fin(100, 0.15, 0.12, 0.10) - 250.0) < 1e-9  # exatamente 2 p.p.
    assert abs(va.vc_fin_no_growth(100, 0.15, 0.14) - 100 * 0.15 / 0.14) < 1e-12
    assert va.block_absolute_fin(150, 100, 0.15, 0.14, 0.10) is False   # ROE* = 16% ≤ 1,5 × 15%
    assert va.block_absolute_fin(400, 100, 0.15, 0.14, 0.10) is True    # ROE* = 26% > 22,5%


@test
def estresse_bancos_seguradoras_e_dado_ausente():
    assert va.stress_bank(pl=58, ativo=1000, pdd_ttm=None, lucro_ttm=1) is False   # perda de 1% do ativo: 4,8%
    assert va.stress_bank(pl=58, ativo=1000, pdd_ttm=-2, lucro_ttm=1) is True      # 58 − 1,32: 5,67%
    assert va.stress_bank(pl=58, ativo=1000, pdd_ttm=2, lucro_ttm=1) is True       # mesmo resultado com o sinal trocado
    assert va.stress_bank(pl=58, ativo=1000, pdd_ttm=-2, lucro_ttm=-1) is False
    assert va.stress_bank(pl=51, ativo=1000, pdd_ttm=-2, lucro_ttm=1) is False     # provisão negativa não vira ganho
    assert va.stress_insurer(110, 1000, 1) is True and va.stress_insurer(90, 1000, 1) is False
    assert va.stress_nonfin(ebitda=100, fco=80, capex=None, da=20, cash_free=50, debt_st=60, dl=200, lim=4.0) is None


# ------------------------------------------------------------------ notas e lista


@test
def cobertura_de_q():
    base = sc.q_raw({"D1": 0.8, "D3": 0.4}, {"D1", "D3"})
    assert abs(base - 0.6) < 1e-12
    full = {"D1", "D2", "D3", "D4", "D5"}
    assert sc.q_raw({"D1": 0.8, "D3": 0.4, "D2": 0.6}, full) is None                  # só 1 de 3
    assert abs(sc.q_raw({"D1": 0.8, "D3": 0.4, "D2": 0.6, "D5": 0.2}, full) - 0.5) < 1e-12
    assert sc.q_raw({"D1": None, "D3": 0.4, "D2": 0.6, "D5": 0.2}, full) is None
    assert sc.dimension({"a": 0.5, "b": None, "c": None}, "a", 3) is None              # cobertura < metade
    assert sc.dimension({"a": None, "b": 0.5, "c": 0.7}, "a", 3) is None               # sem a essencial
    assert abs(sc.dimension({"a": None, "b": 0.7, "c": 0.5}, ("a", "b"), 2) - 0.6) < 1e-12   # alternativa na falta
    assert abs(sc.dimension({"a": 0.9, "b": 0.1, "c": 0.5}, ("a", "b"), 2) - 0.7) < 1e-12    # conta uma vez, a preferida


@test
def percentis_no_setor_e_winsorizacao():
    vals = {k: float(i + 1) for i, k in enumerate("abcdefgh")}
    vals.update(i=100.0, j=200.0)
    group = {k: "s1" for k in "abcdefgh"}
    group.update(i="s2", j="s2")
    w = sc.winsorize(vals)
    assert abs(w["a"] - 1.45) < 1e-12 and abs(w["j"] - 155.0) < 1e-12           # percentis 5 e 95, interpolados
    r = sc.rank_metric(vals, group, {k: "m" for k in vals})
    assert abs(r["a"] - 0.5 / 8) < 1e-12                                         # setor com 8: compara no setor
    assert abs(r["i"] - 0.85) < 1e-12 and abs(r["j"] - 0.95) < 1e-12             # setor com 2: macrogrupo
    big = {"c%02d" % k: float(k) for k in range(40)}               # 40 valores: o corte em p95 empata os 2 maiores
    r = sc.rank_metric(big, {k: "s" for k in big}, {})
    assert r["c38"] == r["c39"] == (38 + 0.5 * 2) / 40
    r = sc.rank_metric({"x": 1.0, "y": 2.0, "z": 3.0}, {}, {})
    assert abs(r["x"] - 0.5 / 3) < 1e-12 and abs(r["z"] - 2.5 / 3) < 1e-12       # sem setor: todas, não um grupo "None"


@test
def lista_com_permanencia():
    Q = {"A": 0.45, "B": 0.45, "C": 0.8, "D": 0.9}
    V = {"A": 0.5, "B": 0.5, "C": 0.5, "D": None}
    L = se.build_list(prev={"A"}, eligible={"B", "C", "D"}, Q=Q, V=V, elim=set())
    assert L == {"A", "C"}                                        # A (0,45) mantida; B (0,45) e D (V indefinido) não entram
    assert se.build_list(prev={"A"}, eligible=set(), Q={"A": 0.45}, V={}, elim=set()) == {"A"}   # V indefinido: fica
    L = se.build_list(prev={"A"}, eligible={"C"}, Q=Q, V=V, elim={"A"})
    assert L == {"C"}
    L = se.build_list(prev={"A"}, eligible={"C"}, Q={"A": 0.39, "C": 0.8}, V=V, elim=set())
    assert L == {"C"}


@test
def lista_concentrada_e_grupo():
    Q = {k: q for k, q in zip("ABCDEF", (0.9, 0.85, 0.8, 0.75, 0.7, 0.42))}
    V = {k: 0.5 for k in "ABCDEF"}
    L = se.build_list(prev={"F"}, eligible=set("ABCDE"), Q=Q, V=V, elim=set(), N=3)
    assert L == {"A", "B", "C"}, L                                # F: posição 6 > 1,75 × 3 = 5,25, sai
    Q["F"] = 0.75                                                 # C de F = 0,65, empata com D; D vem antes (código)
    L = se.build_list(prev={"F"}, eligible=set("ABCDE"), Q=Q, V=V, elim=set(), N=3)
    assert L == {"F", "A", "B"}, L                                # F na posição 5 ≤ 5,25: mantida; completa com A e B
    L = se.build_list(prev=set(), eligible=set("ABCDE"), Q=Q, V=V, elim=set(), N=3, group_of={"A": "g", "B": "g"})
    assert L == {"A", "C"}, L                                     # um por grupo, aplicado depois do preenchimento
    assert se.build_list(prev=set(), eligible=set("ABC"), Q=Q, V=V, elim={"A"}, N=2) == {"B", "C"}


# ------------------------------------------------------------------ simulação
# Calendário sintético (dias úteis desde 2/1/2024, sem feriados): fins de mês nos índices 21 (31/1), 42 (29/2),
# 63 (29/3), 85 (30/4), 108 (31/5) e 128 (28/6). Uma ordem criada no fim de mês executa no índice seguinte.


@test
def calendario_de_teste():
    days = bdays(date(2024, 1, 2), 130)
    me = Sim(Market(days=days, close={}, ibov={}), strat([])).month_ends
    assert sorted(days.index(d) for d in me) == [21, 42, 63, 85, 108, 128]      # 1/7 (último dado) não é fim de mês
    assert days[21] in default_month_ends(days[:22]) and days[20] not in default_month_ends(days[:21])


@test
def reserva_formacao_e_reserva_cheia():
    s = Sim(flat_market(["A"]), strat(["A"]), Params(reserve_mode="trigger")).run()
    assert abs(s.log[0]["T"] - 100.0) < 1e-9                      # W = 1.000 → 10% = 100 < 15% × 1.000
    assert all(r["T"] <= 0.15 * r["C"] + 1e-9 and r["res"] <= 0.10 * r["W"] + 1e-9 for r in s.log)
    s2 = Sim(flat_market(["A"], n=25), strat(["A"]), relaxed(reserve_mode="trigger"))
    s2.K["res"] = 10_000.0                                         # reserva já acima de 10%
    s2.run()
    assert s2.log[0]["T"] == 0.0 and s2.sent[0][3] == 1000.0       # o aporte inteiro vai ao orçamento ordinário


@test
def episodio_etapas_e_fim():
    days = bdays(date(2024, 1, 2), 130)
    path = [(21, 100.0), (42, 82.0), (63, 90.0), (85, 74.0), (108, 82.0), (129, 100.0)]

    def level(i):
        return next(v for k, v in path if i <= k)
    m = Market(days=days, close={}, ibov={d: level(i) for i, d in enumerate(days)})
    s = Sim(m, strat([]), Params(reserve_mode="trigger")).run()
    got = [(r["T"], r["episodio"], round(r["res"], 9), round(r["lib"], 9)) for r in s.log]
    assert got == [(100.0, False, 100.0, 0.0),                    # jan: forma a reserva
                   (0.0, True, 80.0, 20.0),                        # fev, −18%: começa; T = 0 já no mês de início
                   (0.0, True, 80.0, 20.0),                        # mar, repique a −10%: nada
                   (0.0, True, 55.0, 45.0),                        # abr, −26%: 2ª etapa (25% de K0 = 100)
                   (0.0, True, 55.0, 45.0),                        # mai, −18%: 1ª etapa não rearma
                   (150.0, False, 250.0, 0.0)], got                # jun, volta ao pico de origem: fim e devolução
    lv2 = {d: (100.0 if i <= 21 else (60.0 if i <= 42 else 50.0)) for i, d in enumerate(days[:64])}
    s = Sim(Market(days=days[:64], close={}, ibov=lv2), strat([]), Params(reserve_mode="trigger")).run()
    assert [round(r["lib"], 9) for r in s.log] == [0.0, 70.0, 100.0]  # −40%: três etapas no mesmo mês; −50%: a quarta


@test
def ordem_extra_cancelada_fica_em_lib():
    days = bdays(date(2024, 1, 2), 80)
    m = Market(days=days, close={"A": {d: 10.0 for d in days[:43]}, "B": {d: 10.0 for d in days}},
               ibov={d: (100.0 if i <= 21 else 70.0) for i, d in enumerate(days)})
    s = Sim(m, strat(["A", "B"], MS={"A": 0.5}), Params(reserve_mode="trigger", buy_limit=0.6, band=2.0,
                                                        sec_limit=1.0, sec_band=2.0))
    s.K["res"] = 5_000.0
    s.run()
    ext = [x for x in s.sent if x[2] == "lib"]
    assert ext and {x[1] for x in ext} == {"A"}                    # B sem MS: nenhuma compra extra
    op_feb = 2000.0 - 2 * spend(49, 10.0)                          # dois aportes menos as compras de A e B
    wl = 980.0 + op_feb + 2250.0                                   # fev: 2 posições + K_op + K_lib
    planned = op_feb / 2
    assert abs(ext[0][3] - (0.6 * wl - 490.0 - planned)) < 1e-6    # déficit até o peso de crise, menos a ordinária
    assert all(x[1] == "A" for x in s.canceled) and {x[2] for x in s.canceled} == {"op", "lib"}
    assert not [f for f in s.fills if f[5] == "lib"]
    assert abs(s.K["lib"] - 2250.0) < 1e-9 and abs(s.K["res"] - 2750.0) < 1e-9   # K_lib nunca vira K_op
    spent_op = sum(spend(f[3], f[4]) for f in s.fills if f[5] == "op")
    assert abs(s.K["op"] - (3000.0 - spent_op)) < 1e-9


@test
def ordem_ordinaria_cancelada_fica_em_op():
    days = bdays(date(2024, 1, 2), 45)
    m = Market(days=days, close={"A": {d: 10.0 for d in days[:21]}}, ibov={d: 100.0 for d in days})
    s = Sim(m, strat(["A"]), relaxed()).run()
    assert s.fills == [] and abs(s.K["op"] - 2000.0) < 1e-9
    assert s.canceled == [(days[31], "A", "op", 1000.0, "sem_negocio")]   # 10 pregões depois do sinal


@test
def limite_de_cinco_ordens():
    T = list("ABCDEFG")
    s = Sim(flat_market(T, n=25), strat(T), Params(reserve_mode="none"))
    s.K["op"] = 20_000.0
    s.run()
    assert sorted(x[1] for x in s.sent) == list("ABCDE") and all(abs(x[3] - 2100.0) < 1e-6 for x in s.sent)
    assert abs(s.K["op"] - (21_000.0 - 5 * spend(209, 10.0))) < 1e-6   # o resto fica em K_op


@test
def custos_e_arredondamento():
    s = Sim(flat_market(["A"], n=25), strat(["A"]), Params(reserve_mode="none")).run()
    assert s.sent == []                                            # 10% de 1.000 = 100, mas 9 ações valem 90: não envia
    s = Sim(flat_market(["A"], n=25, px=33.0), strat(["A"]), relaxed()).run()
    assert [f[3] for f in s.fills] == [30] and abs(s.K["op"] - (1000.0 - 991.485)) < 1e-9
    days = bdays(date(2024, 1, 2), 25)
    for jump, q in ((34.0, 29), (1200.0, 0)):                       # o preço sobe entre o sinal e a execução
        m = Market(days=days, close={"A": {d: (33.0 if i <= 21 else jump) for i, d in enumerate(days)}},
                   ibov={d: 100.0 for d in days})
        s = Sim(m, strat(["A"]), relaxed()).run()
        assert sum(f[3] for f in s.fills) == q and s.K["op"] >= 0 and not s.flags["caixa_negativo"]
        assert q > 0 or s.canceled[0][4] == "quantidade_zero"


@test
def desdobramento_comprovado_invariante():
    days = bdays(date(2024, 1, 2), 45)
    for factor in (2.0, 1.5):
        ex = days[30]
        m = Market(days=days, close={"A": {d: (20.0 if d < ex else 20.0 / factor) for d in days}},
                   ibov={d: 100.0 for d in days},
                   events=[{"kind": "split", "ticker": "A", "ex": ex, "factor": factor, "status": "comprovado"}])
        s = Sim(m, strat(["A"], V=lambda d: {"A": 0.5 if d < days[22] else 0.0}), relaxed())
        w = daily(s, lambda x: x.W())
        s.run()
        assert s.qty["A"] == math.floor(49 * factor) and abs(w[days[29]] - w[ex]) < 1e-9, (factor, s.qty)
        assert not s.flags["nao_validada"]


@test
def desdobramento_sem_razao_invalida_trajetoria():
    days = bdays(date(2024, 1, 2), 90)
    m = Market(days=days, close={t: {d: 10.0 for d in days} for t in "AB"}, ibov={d: 100.0 for d in days},
               events=[{"kind": "split_unknown", "ticker": "A", "ex": days[30], "status": "estimado"},
                       {"kind": "split_unknown", "ticker": "B", "ex": days[30], "status": "estimado"}])
    s = Sim(m, strat(lambda d: {"A"} if d < days[85] else {"A", "B"}), relaxed()).run()
    assert s.flags["nao_validada"] == [(days[30], "A")]            # só a que estava em carteira invalida a trajetória
    assert s.flags["estimados"] == 1
    assert [x[0] for x in s.sent] == [days[21]] and [f[0] for f in s.fills] == [days[22]]
    assert s.L == {"A", "B"} and s.qty["A"] == 99                 # mantida, sem compras; B entra na lista sem compras


@test
def dividendo_e_jcp():
    days = bdays(date(2024, 1, 2), 60)
    ex, pay = days[30], days[45]
    m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
               events=[{"kind": "jcp", "ticker": "A", "ex": ex, "pay": pay, "amount": 1.0, "status": "comprovado"}])
    s = Sim(m, strat(["A"]), relaxed())
    snap = daily(s, lambda x: (sum(r[2] for r in x.drec), x.K["op"]))
    s.run()
    assert abs(snap[ex][0] - 99 * 0.85) < 1e-9 and snap[days[29]][0] == 0.0   # a receber na data-ex, JCP líquido
    assert abs(s.sent[1][3] - (2000.0 - spend(99, 10.0))) < 1e-9   # D_rec não financia a compra de fevereiro
    assert snap[pay][0] == 0.0 and abs(snap[pay][1] - snap[days[44]][1] - 99 * 0.85) < 1e-9   # caixa no pagamento


@test
def quem_compra_na_data_ex_nao_recebe():
    days = bdays(date(2024, 1, 2), 40)
    m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
               events=[{"kind": "div", "ticker": "A", "ex": days[22], "pay": days[30], "amount": 1.0}])
    s = Sim(m, strat(["A"]), relaxed()).run()
    assert s.fills[0][0] == days[22] and not s.drec
    assert abs(s.K["op"] - (1000.0 - spend(99, 10.0))) < 1e-9     # nenhum provento creditado


@test
def dividendo_imputado_exige_janela():
    days = bdays(date(2024, 1, 2), 160)
    one_buy = {"V": lambda d: {"A": 0.5 if d < days[22] else 0.0}}
    for kw, exp in ((one_buy, 99), ({}, 299)):                      # compras dentro da janela não contam
        m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
                   events=[{"kind": "div_imputed", "ticker": "A", "pay": days[150], "amount": 1.0}])
        s = Sim(m, strat(["A"], **kw), relaxed()).run()
        assert s.flags["imputados"] == 1 and s.imputed[0][2] == exp, (exp, s.imputed)
    m = Market(days=days, close={"B": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
               events=[{"kind": "div_imputed", "ticker": "B", "pay": days[40], "amount": 1.0}])
    s = Sim(m, strat(["B"]), relaxed()).run()
    assert s.qty["B"] > 0 and s.flags["imputados"] == 0            # posição de 1/2, pagamento em 27/2: sem crédito
    m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
               events=[{"kind": "div_imputed", "ticker": "A", "pay": days[150], "amount": 1.0}])
    s = Sim(m, strat(["A"], **one_buy), relaxed(event_scenario="pess")).run()
    assert s.flags["imputados"] == 1 and s.imputed == []           # cenário sem o crédito


@test
def distribuicao_em_especie():
    days = bdays(date(2024, 1, 2), 45)
    ex = days[30]
    one = {"V": lambda d: {"BRAP": 0.5 if d < days[22] else 0.0}}

    def run(ratio=0.5, vale=None, held=0):
        m = Market(days=days, close={"BRAP": {d: 20.0 for d in days},
                                     "VALE": vale or {d: 60.0 for d in days}}, ibov={d: 100.0 for d in days},
                   events=[{"kind": "inkind", "ticker": "BRAP", "ex": ex, "to_ticker": "VALE", "ratio": ratio}])
        s = Sim(m, strat(["BRAP"], **one), relaxed())
        if held:
            prefill(s, {"VALE": held}, 60.0)
        k = daily(s, lambda x: x.K["op"])
        s.run()
        return s, k
    b0 = spend(49, 20.0)
    s, k = run()
    assert [f for f in s.fills if f[1] == "VALE"] == [(days[31], "VALE", "sell", 24, 60.0, "op")]
    assert abs(k[ex] - k[days[29]] - 0.5 * 60.0) < 1e-9            # 49 × 0,5 = 24 ações + 0,5 em dinheiro
    assert abs(s.basis["BRAP"] - b0 * 980.0 / 2450.0) < 1e-9       # custo repartido pelos valores (980 e 1.470)
    s, k = run(vale={d: 60.0 for d in days[35:]})                  # recebida antes de ter preço
    assert [f for f in s.fills if f[1] == "VALE"] == [(days[35], "VALE", "sell", 24, 60.0, "op")]
    assert abs(k[days[35]] - k[days[34]] - 24 * 60.0 * 0.9985 - 30.0) < 1e-9
    s, k = run(ratio=0.01)                                         # 0,49 ação: só a fração, em dinheiro
    assert abs(k[ex] - k[days[29]] - 0.49 * 60.0) < 1e-9 and not [f for f in s.fills if f[1] == "VALE"]
    s, k = run(held=10)                                            # já tinha VALE fora da lista: vende só as recebidas
    assert [f[3] for f in s.fills if f[1] == "VALE"] == [24] and s.qty["VALE"] == 10


@test
def acao_suspensa_venda_pendente():
    days = bdays(date(2024, 1, 2), 90)
    susp = set(days[40:70])
    m = Market(days=days, close={"A": {d: 10.0 for d in days if d not in susp}}, ibov={d: 100.0 for d in days})
    s = Sim(m, strat(["A"], elim=lambda d: {"A"} if d >= days[40] else set()), relaxed())
    h = daily(s, lambda x: x.holdings_value().get("A", 0.0))
    s.run()
    sells = [f for f in s.fills if f[2] == "sell"]
    assert sells == [(days[70], "A", "sell", 99, 10.0, "op")]      # pendente desde 29/2; executa ao voltar
    assert h[days[55]] == 990.0 and s.qty["A"] == 0                # carregada pelo último preço durante a suspensão
    m2 = Market(days=days[:70], close={"A": {d: 10.0 for d in days[:40]}}, ibov={d: 100.0 for d in days[:70]})
    s2 = Sim(m2, strat(["A"]), relaxed()).run()
    assert s2.suspended_at_end() == {"A"}
    W = s2.W()
    assert [round(W - s2.final_W(f), 6) for f in (0.0, 0.5, 1.0)] == [990.0, 495.0, 0.0]


@test
def saida_da_bolsa_por_motivo():
    days = bdays(date(2024, 1, 2), 50)
    for motivo, scen, doc, exp in (("falencia", "base", None, 0.0), ("voluntario", "base", None, 10.0),
                                   ("voluntario", "pess", None, 8.0), ("oficio", "otim", None, 2.5),
                                   ("outros", "pess", None, 5.0), ("voluntario", "pess", 12.0, 12.0)):
        m = Market(days=days, close={"A": {d: 10.0 for d in days[:40]}}, ibov={d: 100.0 for d in days},
                   delist={"A": (days[39], motivo, doc)})
        s = Sim(m, strat(["A"]), relaxed(exit_scenario=scen)).run()
        out = [f for f in s.fills if f[2] == "saida"]
        assert out == [(days[39], "A", "saida", 99, exp, motivo)], (motivo, scen, out)
        if exp == 0.0:
            assert abs(s.tax["carry"] - spend(99, 10.0)) < 1e-9     # perda total vira prejuízo compensável


@test
def limite_obrigatorio_gera_ordem_no_mesmo_mes():
    days = bdays(date(2024, 1, 2), 70)
    m = Market(days=days, close={"A": {d: (10.0 if i < 30 else 100.0) for i, d in enumerate(days)},
                                 "B": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days})
    s = Sim(m, strat(["A", "B"]), relaxed(buy_limit=0.6, band=0.7))
    share = daily(s, lambda x: x.holdings_value().get("A", 0.0) / x.W_lim() if x.W_lim() > 0 else 0.0)
    s.run()
    v = s.flags["violacoes"]
    assert [(x[0], x[1]) for x in v] == [(days[42], "A")] and abs(v[0][3] - 4900 / 6408.53) < 1e-4
    assert [f for f in s.fills if f[2] == "sell"] == [(days[43], "A", "sell", 11, 100.0, "op")]
    assert share[days[43]] <= 0.6                                  # volta ao limite de compra no pregão seguinte


@test
def imposto_isencao_e_compensacao():
    s = Sim(flat_market(["A"], n=5), strat([]), Params())
    for sales, gain, paid, carry in ((25_000, 2_000, 300.0, 0.0),     # tributável
                                     (15_000, 1_000, 300.0, 0.0),     # isento
                                     (30_000, -500, 300.0, 500.0),    # prejuízo acumulado
                                     (10_000, 800, 300.0, 500.0),     # ganho isento não consome o prejuízo
                                     (30_000, 1_500, 450.0, 0.0)):    # compensa 500: 15% de 1.000
        s.tax.update(sales=float(sales), gain=float(gain))
        s._settle_tax()
        assert abs(s.tax["paid"] - paid) < 1e-9 and abs(s.tax["carry"] - carry) < 1e-9, (sales, gain, s.tax)


@test
def ordinaria_e_extra_na_mesma_empresa():
    days = bdays(date(2024, 1, 2), 45)
    m = Market(days=days, close={t: {d: 10.0 for d in days} for t in "AB"},
               ibov={d: (100.0 if i <= 21 else 70.0) for i, d in enumerate(days)})
    s = Sim(m, strat(["A", "B"], MS={"A": 0.5, "B": 0.5}),
            Params(reserve_mode="trigger", buy_limit=0.6, band=2.0, sec_limit=1.0, sec_band=2.0))
    s.K["res"] = 1_000.0
    s.run()
    a_mar1 = sorted((f[5], f[3]) for f in s.fills if f[1] == "A" and f[0] == days[43])
    assert a_mar1 == [("lib", 22), ("op", 50)], a_mar1            # separadas, cada uma debita a sua conta
    lib = sum(spend(f[3], f[4]) for f in s.fills if f[5] == "lib")
    op = sum(spend(f[3], f[4]) for f in s.fills if f[5] == "op")
    assert abs(s.K["lib"] - (450.0 - lib)) < 1e-9 and abs(s.K["op"] - (2000.0 - op)) < 1e-9
    assert abs(s.W() - (3000.0 - costs(s))) < 1e-9                 # patrimônio = aportes + reserva inicial − custos


@test
def estresse_pessoal_igual_nos_tres_modos():
    days = bdays(date(2024, 1, 2), 520)
    me = sorted(default_month_ends(days))
    lv = {d: (70.0 if me[3] <= d < me[17] else 100.0) for d in days}
    seqs = []
    for mode in ("none", "calendar", "trigger"):
        m = Market(days=days, close={t: {d: 10.0 for d in days} for t in "AB"}, ibov=lv)
        s = Sim(m, strat(["A", "B"], MS={"A": 0.5, "B": 0.5}), Params(reserve_mode=mode, aporte_pause_months=12))
        s.run()
        seqs.append([r["C"] for r in s.log])
        assert not s.flags["caixa_negativo"] and not [f for f in s.fills if f[2] != "buy"], mode
        assert all(r["T"] == 0.0 for r in s.log[4:16]), mode        # sem recomposição durante a pausa
    assert seqs[0] == seqs[1] == seqs[2]                           # mesmos fluxos externos em A, B e C
    assert seqs[0][:4] == [1000.0] * 4 and seqs[0][4:16] == [0.0] * 12 and seqs[0][16] == 1000.0


@test
def cdi_nas_contas_de_caixa():
    m = flat_market(["A"], n=25, cdi={d: 0.0004 for d in bdays(date(2024, 1, 2), 25)})
    s = Sim(m, strat([]), Params(reserve_mode="trigger")).run()
    assert abs(s.K["op"] - 900.0 * 1.0004 ** 3) < 1e-9 and abs(s.K["res"] - 100.0 * 1.0004 ** 3) < 1e-9


@test
def cdi_pela_taxa_do_dia_anterior():
    days = bdays(date(2024, 1, 2), 25)
    cdi = {d: (0.001 if i == 21 else 0.0) for i, d in enumerate(days)}
    s = Sim(flat_market(["A"], n=25, cdi=cdi), strat([]), Params(reserve_mode="none")).run()
    assert abs(s.K["op"] - 1000.0 * 1.001) < 1e-9                  # o aporte de 31/1 rende a taxa de 31/1


@test
def pico_desde_t0_pelos_fins_de_mes():
    days = bdays(date(2024, 1, 2), 64)
    lv = {d: (100.0 if i < 21 else 84.0) for i, d in enumerate(days)}
    s = Sim(Market(days=days, close={}, ibov=lv), strat([]), Params(reserve_mode="trigger")).run()
    assert not s.episodes                                          # queda antes de t0 não conta: P^max = IBOV_t0
    lv = {d: (120.0 if i == 30 else 100.0) for i, d in enumerate(days)}
    s = Sim(Market(days=days, close={}, ibov=lv), strat([]), Params(reserve_mode="trigger")).run()
    assert not s.episodes                                          # pico intramês não é pico de referência
    s = Sim(Market(days=days, close={}, ibov=lv), strat([]), Params(reserve_mode="trigger", peak_mode="daily")).run()
    assert s.episodes == [days[42]]                                # sensibilidade com pico diário


@test
def episodio_devolve_excesso_ao_op():
    days = bdays(date(2024, 1, 2), 64)
    lv = {d: (80.0 if 22 <= i <= 42 else 100.0) for i, d in enumerate(days)}
    s = Sim(Market(days=days, close={}, ibov=lv), strat([]), Params(reserve_mode="trigger"))
    s.K["res"] = 5_000.0
    s.run()
    assert [round(r["res"], 9) for r in s.log] == [5000.0, 4000.0, 800.0]   # fim: o que passa de 10% de W sai
    assert abs(s.K["op"] - 7200.0) < 1e-9 and s.K["lib"] == 0.0


@test
def soma_das_distancias_so_nas_cinco():
    T = list("ABCDEFG")
    s = Sim(flat_market(T, n=25), strat(T), relaxed())
    s.K["op"] = 6_000.0
    s.run()
    assert sorted(x[1] for x in s.sent) == list("ABCDE")
    assert all(abs(x[3] - 1400.0) < 1e-6 for x in s.sent)        # 1.000 de distância + 400 de sobra (teto 1,5 × alvo)


@test
def limite_de_compra_do_setor():
    sector = {"X": "S", "Y": "S", "Z": "T", "V": "U"}
    s = Sim(flat_market(list("XYZV"), n=25), strat(list("XYZV")),
            Params(aporte=0.0, reserve_mode="none", buy_limit=1.0, band=2.0, sec_limit=0.30, sec_band=2.0),
            sector=sector)
    prefill(s, {"X": 200})
    s.K["op"] = 10_000.0
    s.run()
    got = {x[1]: round(x[3], 6) for x in s.sent}
    assert got == {"X": 400.0, "Y": 1200.0, "Z": 3600.0, "V": 3600.0}, got   # setor S: 1.600 de espaço, repartido
    assert abs(s.K["op"] - (1200.0 + sum(x[3] for x in s.sent) - sum(spend(f[3], f[4]) for f in s.fills))) < 1e-6


@test
def limite_obrigatorio_do_setor_sem_venda_excessiva():
    sector = {t: "S" for t in ("X", "Y", "Z", "W")}
    C = {"X": 0.3, "Y": 0.5, "Z": 0.7, "W": 0.9}

    def run(hold, op, elim=frozenset()):
        L = [t for t in hold if t not in elim]
        s = Sim(flat_market(list(hold), n=25), strat(L, C=C, elim=set(elim)), Params(aporte=0.0, reserve_mode="none"),
                sector=sector)
        prefill(s, hold)
        s.K["op"] = op
        s.run()
        return sorted((f[1], f[3]) for f in s.fills if f[2] == "sell")
    assert run({"X": 140, "Y": 140, "Z": 140}, 5800.0) == [("X", 120)]           # 42% → 30%, menor C primeiro
    assert run({"X": 200, "Y": 250}, 5500.0) == [("X", 100), ("Y", 150)]         # empresas a 10%: setor já fica em 20%
    assert run({"W": 140, "X": 140, "Y": 140}, 5800.0, {"W"}) == [("W", 140)]     # a venda de W já leva o setor a 28%


@test
def compras_extras_peso_de_crise_escore_e_cinco_ordens():
    names = ["N%02d" % k for k in range(20)]
    MS = {n: 0.20 + 0.05 * k for k, n in enumerate(names)}
    days = bdays(date(2024, 1, 2), 45)

    def run(res):
        m = Market(days=days, close={n: {d: 10.0 for d in days} for n in names},
                   ibov={d: (100.0 if i <= 21 else 70.0) for i, d in enumerate(days)})
        s = Sim(m, strat(names, MS=MS), Params(aporte=0.0, reserve_mode="trigger"))
        prefill(s, {n: 100 for n in names})
        s.K["res"] = res
        s.run()
        return {x[1]: x[3] for x in s.sent if x[2] == "lib"}
    got = run(20_000.0)
    assert sorted(got) == names[15:]                               # 5 ordens extras, as de maior déficit × (1 + MS)
    assert all(abs(v - (0.075 * 29_000.0 - 1000.0)) < 1e-6 for v in got.values())   # peso de crise 1,5 × 5% = 7,5%
    got = run(4_000.0)
    tot = sum(1 + MS[n] for n in names[15:])
    assert all(abs(got[n] - 1800.0 * (1 + MS[n]) / tot) < 1e-6 for n in names[15:])  # proporcional ao escore


@test
def travas_bloqueiam_compras():
    T = list("ABCD")
    s = Sim(flat_market(T, n=25), strat(T, G={"A"}, j2b={"B"}, info_ok={"A", "B", "D"}), relaxed()).run()
    assert {x[1] for x in s.sent} == {"D"}                         # trava, J2b e informação crítica ausente
    days = bdays(date(2024, 1, 2), 45)
    m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: (100.0 if i <= 21 else 70.0)
                                                                       for i, d in enumerate(days)})
    for V, sent in (({}, False), ({"A": 0.1}, True)):             # V indefinido bloqueia; V baixo não (só a ordinária)
        s = Sim(m, strat(["A"], V=V, MS={"A": 0.5}), relaxed(reserve_mode="trigger", aporte=0.0))
        s.K["res"] = 1_000.0
        s.run()
        assert bool([x for x in s.sent if x[2] == "lib"]) is sent, V


@test
def revisao_extraordinaria_so_retira_a_empresa():
    days = bdays(date(2024, 1, 2), 110)
    m = Market(days=days, close={t: {d: 10.0 for d in days} for t in "ABX"}, ibov={d: 100.0 for d in days})

    def L(d):
        return {"A", "X"} if d < days[22] else ({"A", "X", "B"} if d < days[43] else {"X", "B"})
    s = Sim(m, strat(L, elim=lambda d: {"X"} if d >= days[63] else set()), relaxed()).run()
    assert min(x[0] for x in s.sent if x[1] == "B") == days[85]    # B entra na revisão de abril, não em março
    assert [f[0] for f in s.fills if f[1] == "X" and f[2] == "sell"] == [days[64]]
    assert [f[0] for f in s.fills if f[1] == "A" and f[2] == "sell"] == [days[86]]   # A sai só na revisão


@test
def desdobramento_com_venda_pendente_sem_negocio():
    days = bdays(date(2024, 1, 2), 70)
    ex = days[50]
    close = {d: (20.0 if d < ex else 10.0) for i, d in enumerate(days) if not 40 <= i < 60}
    m = Market(days=days, close={"A": close}, ibov={d: 100.0 for d in days},
               events=[{"kind": "split", "ticker": "A", "ex": ex, "factor": 2.0, "status": "comprovado"}])
    s = Sim(m, strat(["A"], elim=lambda d: {"A"} if d >= days[42] else set()), relaxed())
    w = daily(s, lambda x: x.W())
    s.run()
    assert abs(w[days[49]] - w[ex]) < 1e-9                         # sem negócio na data-ex: preço ajustado
    assert [f for f in s.fills if f[2] == "sell"] == [(days[60], "A", "sell", 98, 10.0, "op")]


@test
def saida_lancada_no_cancelamento():
    days = bdays(date(2024, 1, 2), 70)
    m = Market(days=days, close={"A": {d: 10.0 for d in days[:40]}}, ibov={d: 100.0 for d in days},
               delist={"A": (date(2024, 3, 30), "falencia", None)})   # sábado: lançada no pregão seguinte
    s = Sim(m, strat(["A"], elim=lambda d: {"A"} if d >= days[42] else set()), relaxed())
    h = daily(s, lambda x: x.holdings_value().get("A", 0.0))
    s.run()
    assert h[days[63]] == 990.0                                    # suspensa: carregada até o cancelamento
    assert [f for f in s.fills if f[2] != "buy"] == [(days[64], "A", "saida", 99, 0.0, "falencia")]
    assert not [o for o in s.orders if o.ticker == "A"] and "A" in s.dead


@test
def eventos_em_dias_sem_pregao():
    days = bdays(date(2024, 1, 2), 160)
    assert days[29] == date(2024, 2, 12) and days[149] == date(2024, 7, 29)
    m = Market(days=days, close={"A": {d: (20.0 if d < days[29] else 10.0) for d in days}},
               ibov={d: 100.0 for d in days},
               events=[{"kind": "split", "ticker": "A", "ex": date(2024, 2, 10), "factor": 2.0, "status": "comprovado"},
                       {"kind": "div_imputed", "ticker": "A", "pay": date(2024, 7, 27), "amount": 1.0}])
    s = Sim(m, strat(["A"], V=lambda d: {"A": 0.5 if d < days[22] else 0.0}), relaxed())
    w = daily(s, lambda x: x.W())
    s.run()
    assert s.qty["A"] == 98 and abs(w[days[28]] - w[days[29]]) < 1e-9
    assert s.imputed == [(days[149], "A", 98, 98.0)] and s.flags["datas_deslocadas"] == 2


@test
def dividendo_imputado_com_venda_ou_desdobramento_na_janela():
    days = bdays(date(2024, 1, 2), 160)
    one = lambda d: {"A": 0.5 if d < days[22] else 0.0}
    m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
               events=[{"kind": "div_imputed", "ticker": "A", "pay": days[150], "amount": 1.0}])
    s = Sim(m, strat(["A"], V=one, elim=lambda d: {"A"} if d >= days[108] else set()), relaxed()).run()
    assert s.flags["imputados"] == 0 and not s.imputed             # vendida em 3/6, dentro da janela
    m = Market(days=days, close={"A": {d: (10.0 if i < 120 else 5.0) for i, d in enumerate(days)}},
               ibov={d: 100.0 for d in days},
               events=[{"kind": "div_imputed", "ticker": "A", "pay": days[150], "amount": 1.0},
                       {"kind": "split", "ticker": "A", "ex": days[120], "factor": 2.0, "status": "comprovado"}])
    s = Sim(m, strat(["A"], V=one), relaxed()).run()
    assert s.imputed[0][2] == 198                                  # quantidade em ações da data de pagamento


@test
def eventos_na_mesma_data():
    days = bdays(date(2024, 1, 2), 45)
    ex = days[30]
    m = Market(days=days, close={"A": {d: (10.0 if d < ex else 5.0) for d in days}}, ibov={d: 100.0 for d in days},
               events=[{"kind": "split", "ticker": "A", "ex": ex, "factor": 2.0, "status": "comprovado"},
                       {"kind": "div", "ticker": "A", "ex": ex, "pay": days[40], "amount": 1.0}])
    s = Sim(m, strat(["A"]), relaxed())
    dr = daily(s, lambda x: sum(r[2] for r in x.drec))
    s.run()
    assert dr[ex] == 99.0                                          # provento por ação de antes do desdobramento


@test
def direitos_de_subscricao():
    days = bdays(date(2024, 1, 2), 45)
    one = {"V": lambda d: {"A": 0.5 if d < days[22] else 0.0}}
    for status, scen, exp in (("comprovado", "base", 99 * 0.2 * 1.5), ("estimado", "base", 99 * 0.2 * 1.5),
                              ("estimado", "pess", 0.0)):
        m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
                   events=[{"kind": "rights", "ticker": "A", "ex": days[30], "ratio": 0.2, "value": 1.5,
                            "status": status}])
        s = Sim(m, strat(["A"], **one), relaxed(event_scenario=scen))
        k = daily(s, lambda x: x.K["op"])
        s.run()
        assert abs(k[days[30]] - k[days[29]] - exp) < 1e-9, (status, scen)


@test
def troca_de_codigo_e_incorporacao_por_acoes():
    days = bdays(date(2024, 1, 2), 45)
    ex = days[30]
    m = Market(days=days, close={"A": {d: 10.0 for d in days[:30]}, "A2": {d: 10.0 for d in days[30:]}},
               ibov={d: 100.0 for d in days},
               events=[{"kind": "convert", "ticker": "A", "ex": ex, "to_ticker": "A2", "ratio": 1.0}])
    s = Sim(m, strat(["A"], V={"A": 0.5, "A2": 0.5}, info_ok={"A", "A2"}), relaxed())
    w = daily(s, lambda x: x.W())
    s.run()
    assert s.L == {"A2"} and s.qty["A"] == 0 and "A" in s.dead and abs(w[days[29]] - w[ex]) < 1e-9
    assert [x[1] for x in s.sent] == ["A", "A2"]                   # a lista segue o novo código
    m = Market(days=days, close={"A": {d: 10.0 for d in days[:30]}, "B": {d: 20.0 for d in days}},
               ibov={d: 100.0 for d in days},
               events=[{"kind": "merger_shares", "ticker": "A", "ex": ex, "to_ticker": "B", "ratio": 0.5}])
    s = Sim(m, strat(["A"]), relaxed())
    w = daily(s, lambda x: x.W())
    s.run()
    assert abs(w[days[29]] - w[ex]) < 1e-9 and "A" in s.dead       # 49 ações de B + meia ação em dinheiro
    assert [f for f in s.fills if f[1] == "B"] == [(days[31], "B", "sell", 49, 20.0, "op")]
    b0 = spend(99, 10.0)
    gain = 49 * 20.0 * 0.9985 - b0 * 49 / 49.5 + (10.0 - b0 * 0.5 / 49.5)
    assert abs(s.tax["carry"] - max(0.0, -gain)) < 1e-6            # troca sem alienação; só a fração e a venda contam


@test
def exposicao_a_eventos_estimados():
    days = bdays(date(2024, 1, 2), 90)
    m = Market(days=days, close={"A": {d: 10.0 for d in days}, "B": {d: (10.0 if i < 50 else 5.0)
                                                                     for i, d in enumerate(days)}},
               ibov={d: 100.0 for d in days},
               events=[{"kind": "div", "ticker": "A", "ex": days[30], "pay": days[35], "amount": 0.1,
                        "status": "estimado"},
                       {"kind": "split", "ticker": "B", "ex": days[50], "factor": 2.0, "status": "estimado"}])
    s = Sim(m, strat(["A", "B"]), relaxed()).run()
    assert s.pm == {"total": 6, "afetados": 3} and abs(s.exposure_estimated() - 0.5) < 1e-12


@test
def imposto_pelo_valor_bruto():
    s = Sim(flat_market(["A"], n=45), strat(["A"], elim={"A"}), Params(aporte=0.0, reserve_mode="none"))
    prefill(s, {"A": 2001}, 5.0)
    s.run()
    gain = 2001 * 10.0 * 0.9985 - 2001 * 5.0
    assert abs(s.tax["paid"] - 0.15 * gain) < 1e-6                 # 20.010 de alienação, 19.980 líquidos: tributável


@test
def pausa_estendida_por_novo_episodio():
    days = bdays(date(2024, 1, 2), 560)
    me = sorted(default_month_ends(days))
    lv = {d: (70.0 if (me[3] <= d < me[5] or me[8] <= d < me[22]) else 100.0) for d in days}
    s = Sim(Market(days=days, close={}, ibov=lv), strat([]), Params(reserve_mode="trigger", aporte_pause_months=12))
    s.run()
    C = [r["C"] for r in s.log]
    assert s.episodes == [me[3], me[8]] and C[4:21] == [0.0] * 17 and C[21] == 1000.0, C[:24]


@test
def calendario_nao_recompoe_na_pausa():
    days = bdays(date(2024, 1, 2), 300)
    me = sorted(default_month_ends(days))
    lv = {d: (70.0 if d >= me[1] else 100.0) for d in days}
    s = Sim(Market(days=days, close={}, ibov=lv), strat([]), Params(reserve_mode="calendar", aporte_pause_months=12))
    s.K["op"] = 5_000.0
    s.run()
    assert [r["res"] for r in s.log[:2]] == [150.0, 300.0]           # B: transferência normal antes da pausa
    assert all(r["res"] == 300.0 for r in s.log[2:14])               # sem recomposição, nem no rebalanceamento trimestral


@test
def venda_pendente_no_dia_do_cancelamento():
    days = bdays(date(2024, 1, 2), 70)
    close = {d: 10.0 for i, d in enumerate(days) if i < 40 or i == 60}   # volta a negociar no dia do cancelamento
    m = Market(days=days, close={"A": close}, ibov={d: 100.0 for d in days},
               delist={"A": (days[60], "voluntario", None)})
    s = Sim(m, strat(["A"], elim=lambda d: {"A"} if d >= days[42] else set()), relaxed()).run()
    assert [f[2] for f in s.fills if f[1] == "A"] == ["buy", "sell"]     # a venda executa antes do lançamento da saída



@test
def incorporacao_mista_dinheiro_e_ir():
    """10.000 A com custo 100.000; incorporação em 13/02 (pregão 30): 0,25 B (a 20) + R$ 8 por ação A, dinheiro pago em
    16/02 (pregão 33). Ações: 2.500 B = 50.000; dinheiro 80.000. Custo da parte em dinheiro 100.000 x 80/130 =
    61.538,46 (alienação: ganho 18.461,54, vendas 80.000 > 20.000, IR 15% = 2.769,23 no fim de fevereiro); custo das B
    38.461,54 (sem alienação). Até o pagamento os 80.000 ficam em D^rec (W inalterado), depois em K_op."""
    days = bdays(date(2024, 1, 2), 50)
    ex, pg = days[30], days[33]
    close = {"A": {d: 10.0 for d in days if d < ex}, "B": {d: 20.0 for d in days}}
    m = Market(days=days, close=close, ibov={d: 100.0 for d in days},
               events=[{"kind": "merger_shares", "ticker": "A", "ex": ex, "to_ticker": "B", "ratio": 0.25,
                        "status": "comprovado", "cash": 8.0, "cash_pay": pg, "cash_status": "comprovado"}])
    s = Sim(m, strat(["B"], V={}), relaxed(aporte=0.0))
    prefill(s, {"A": 10_000})
    snap = daily(s, lambda x: (x.K["op"], sum(r[2] for r in x.drec), x.W()))
    s.run()
    b_cash = 100_000.0 * 80.0 / 130.0
    assert s.qty.get("A", 0) == 0 and s.qty["B"] == 2_500
    assert abs(s.basis["B"] - (100_000.0 - b_cash)) < 1e-6 and abs(b_cash - 61_538.461538) < 1e-5
    assert snap[ex][0] == 0.0 and abs(snap[ex][1] - 80_000.0) < 1e-9          # a receber até o pagamento
    assert abs(snap[pg][0] - 80_000.0) < 1e-9 and snap[pg][1] == 0.0
    assert abs(snap[ex][2] - 130_000.0) < 1e-9 and abs(snap[days[29]][2] - 100_000.0) < 1e-9
    assert abs(s.tax["paid"] - 0.15 * (80_000.0 - b_cash)) < 1e-6 and abs(s.tax["paid"] - 2_769.230769) < 1e-5
    assert abs(s.K["op"] - (80_000.0 - s.tax["paid"])) < 1e-6 and s.fills == []
    assert s.merger_cash == [(ex, "A", 80_000.0, b_cash)]


@test
def incorporacao_mista_isenta_e_sem_dinheiro():
    """Mesma troca com 1.000 A (custo 10.000): dinheiro 8.000 <= R$ 20.000 de vendas no mês: isento, nenhum IR; o custo
    passa 10.000 x 5/13 = 3.846,15 às 250 B. Sem `cash` (incorporação só em ações): todo o custo vai às B, nada a
    receber."""
    days = bdays(date(2024, 1, 2), 50)
    ex, pg = days[30], days[33]
    for cash, custo_b, k in ((8.0, 10_000.0 * 5.0 / 13.0, 8_000.0), (None, 10_000.0, 0.0)):
        close = {"A": {d: 10.0 for d in days if d < ex}, "B": {d: 20.0 for d in days}}
        ev = {"kind": "merger_shares", "ticker": "A", "ex": ex, "to_ticker": "B", "ratio": 0.25, "status": "comprovado"}
        if cash:
            ev.update(cash=cash, cash_pay=pg)
        m = Market(days=days, close=close, ibov={d: 100.0 for d in days}, events=[ev])
        s = Sim(m, strat(["B"], V={}), relaxed(aporte=0.0))
        prefill(s, {"A": 1_000})
        s.run()
        assert s.qty["B"] == 250 and abs(s.basis["B"] - custo_b) < 1e-6, (cash, s.basis)
        assert s.tax["paid"] == 0.0 and abs(s.K["op"] - k) < 1e-9 and not s.drec


if __name__ == "__main__":
    ok = 0
    for fn in TESTS:
        try:
            fn()
            ok += 1
            print("ok   ", fn.__name__)
        except AssertionError as e:
            print("FALHA", fn.__name__, e)
        except Exception as e:
            print("ERRO ", fn.__name__, type(e).__name__, e)
    print(f"{ok}/{len(TESTS)} casos passaram")
    sys.exit(0 if ok == len(TESTS) else 1)
