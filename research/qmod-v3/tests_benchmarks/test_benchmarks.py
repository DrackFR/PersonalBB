"""Casos sintéticos dos benchmarks (qmodv3/benchmarks.py), com o resultado calculado à mão.

    python3 -I tests_benchmarks/test_benchmarks.py

Dados inventados. Calendário: dias úteis de jan–mar/2024; 2024-01-25 é dia útil bancário sem pregão (rende CDI);
fins de mês 2024-01-31, 2024-02-29 e 2024-03-28 (29/03 é feriado). CDI de 0,05% por dia útil bancário.
"""
import math
import os
import sys
import traceback
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from qmodv3 import benchmarks as B  # noqa: E402
import trava  # noqa: E402

FERIADO_B3 = {"2024-01-25", "2024-03-29"}
FERIADO_BANCARIO = {"2024-03-29"}
DIAS, BANC = [], []
d = date(2024, 1, 2)
while d <= date(2024, 3, 29):
    if d.weekday() < 5:
        if d.isoformat() not in FERIADO_B3:
            DIAS.append(d.isoformat())
        if d.isoformat() not in FERIADO_BANCARIO:
            BANC.append(d.isoformat())
    d += timedelta(days=1)
FINS = sorted({max(x for x in DIAS if x[:7] == m) for m in {x[:7] for x in DIAS}})
T0, T1, T2 = FINS
CDI = 0.0005


def bancarios(a, b):
    return [x for x in BANC if a <= x < b]


class Fonte:
    """precos: isin -> {dia: fechamento}; universo: t -> {cd: dict}; mc: (cd, t) -> dict; eventos com isin."""

    def __init__(self, precos, universo, eventos=(), saidas=None, mc=None, dinheiro=None, ibov=None, idiv=None):
        self.px, self.u, self.ev = precos, universo, list(eventos)
        self.sa, self.m, self.din = saidas or {}, mc or {}, dinheiro or {}
        self.ib, self.idv = ibov or {}, idiv or {}

    def sessoes(self, a, b):
        return [x for x in DIAS if a <= x <= b]

    def fins_de_mes(self, a, b):
        return [x for x in FINS if a <= x <= b]

    def sessao_em_ou_depois(self, t):
        return next((x for x in DIAS if x >= t), None)

    def universo(self, t, detalhar=False):
        return self.u.get(t, {})

    def preco(self, isin, t):
        ds = [x for x in self.px.get(isin, {}) if x <= t]
        return (self.px[isin][max(ds)], max(ds)) if ds else (None, None)

    def negocio(self, isin, d, compra=False):
        return self.px.get(isin, {}).get(d)

    def mc(self, cd, t):
        return self.m.get((cd, t))

    def eventos(self, de, ate):
        return [e for e in self.ev if de <= e["ex"] <= ate]

    def saidas(self, t=None):
        return self.sa

    def cdi_taxas(self, a, b):
        return [(x, CDI) for x in bancarios(a, b)]

    def dinheiro_incorporacao(self, isin, ex):
        return self.din.get(isin, (0.0, "sem_linha"))

    def ibov(self, d):
        return self.ib[d], False

    def idiv(self, d):
        return self.idv[d], False


def membro(isin, cd=None):
    return {"incluida": True, "instrumento": isin, "ticker": isin, "grupo_instrumento": "ON"}


def ret_mes(f, isin, t=T0, t1=T1, cen="base"):
    ind = B._Indices(f, FINS[0], FINS[-1])
    return B.retorno_empresa(f, ind, isin, t, t1, cen)


def perto(a, b, tol=1e-12):
    return a is not None and b is not None and abs(a - b) <= tol


CASOS = []


def caso(fn):
    CASOS.append(fn)
    return fn


@caso
def desdobramento_na_data_ex():
    """A: 10 em t; desdobramento 1:2 com data-ex num sábado (10/02 -> 12/02); 6 em t1. r = 2·6/10 − 1 = 0,2."""
    f = Fonte({"A": {T0: 10.0, "2024-02-09": 10.4, "2024-02-12": 5.3, T1: 6.0}}, {},
              [{"kind": "split", "ex": "2024-02-10", "isin": "A", "factor": 2.0, "status": "comprovado"}])
    r = ret_mes(f, "A")
    assert perto(r["r"], 0.2), r
    assert "desdobramento" in r["flags"]


@caso
def dividendo_reinvestido_na_data_ex():
    """B: 20 em t; dividendo de 1,00 com data-ex 13/02 (fechamento 19); 21 em t1. r = (21/20)(1 + 1/19) − 1."""
    px = {"B": {T0: 20.0, "2024-02-12": 20.0, "2024-02-13": 19.0, T1: 21.0}}
    ev = [{"kind": "div", "ex": "2024-02-13", "isin": "B", "amount": 1.0, "status": "comprovado", "pay": "2024-03-20"}]
    r = ret_mes(Fonte(px, {}, ev), "B")
    assert perto(r["r"], 21 / 20 * (1 + 1 / 19) - 1), r
    # estimado: cenários base (100%), 50% e zero
    ev_est = [dict(ev[0], status="estimado")]
    f = Fonte(px, {}, ev_est)
    assert perto(ret_mes(f, "B", cen="base")["r"], 21 / 20 * (1 + 1 / 19) - 1)
    assert perto(ret_mes(f, "B", cen="50")["r"], 21 / 20 * (1 + 0.5 / 19) - 1)
    assert perto(ret_mes(f, "B", cen="zero")["r"], 21 / 20 - 1)
    assert "evento_estimado" in ret_mes(f, "B")["flags"]
    # comprovado não muda com o cenário
    assert perto(ret_mes(Fonte(px, {}, ev), "B", cen="zero")["r"], 21 / 20 * (1 + 1 / 19) - 1)
    # data de pagamento não importa (reinvestido na data-ex)
    ev_pay = [dict(ev[0], pay="2024-02-14")]
    assert perto(ret_mes(Fonte(px, {}, ev_pay), "B")["r"], 21 / 20 * (1 + 1 / 19) - 1)


@caso
def jcp_liquido_de_15():
    """JCP de 1,00 -> 0,85 reinvestido: r = (21/20)(1 + 0,85/19) − 1."""
    px = {"B": {T0: 20.0, "2024-02-13": 19.0, T1: 21.0}}
    ev = [{"kind": "jcp", "ex": "2024-02-13", "isin": "B", "amount": 1.0, "status": "comprovado"}]
    r = ret_mes(Fonte(px, {}, ev), "B")
    assert perto(r["r"], 21 / 20 * (1 + 0.85 / 19) - 1), r


@caso
def provento_e_desdobramento_no_mesmo_dia():
    """Provento por ação de antes do desdobramento, reinvestido no fechamento depois dele: 10 em t; 15/02: dividendo
    1,00 e desdobramento 1:2, fechamento 4,5; 5 em t1. r = (0,2 + 0,1/4,5)·5 − 1."""
    px = {"A": {T0: 10.0, "2024-02-15": 4.5, T1: 5.0}}
    ev = [{"kind": "split", "ex": "2024-02-15", "isin": "A", "factor": 2.0, "status": "comprovado"},
          {"kind": "div", "ex": "2024-02-15", "isin": "A", "amount": 1.0, "status": "comprovado"}]
    r = ret_mes(Fonte(px, {}, ev), "A")
    assert perto(r["r"], (0.2 + 0.1 / 4.5) * 5 - 1), r


@caso
def dividendo_sem_negocio_na_data_ex():
    """Sem negócio na data-ex, reinveste pelo último preço (marcado)."""
    px = {"B": {T0: 20.0, "2024-02-12": 19.5, T1: 21.0}}
    ev = [{"kind": "div", "ex": "2024-02-13", "isin": "B", "amount": 1.0, "status": "comprovado"}]
    r = ret_mes(Fonte(px, {}, ev), "B")
    assert perto(r["r"], 21 / 20 * (1 + 1 / 19.5) - 1), r
    assert "reinvestido_ultimo_preco" in r["flags"]


@caso
def saida_com_cdi_ate_o_fim_do_mes():
    """C: 10 em t; OPA documentada a 12,00 em 20/02; caixa rende CDI em [20/02, 29/02): 7 dias.
    r = 1,2·1,0005^7 − 1. Sem documento: falência -> −1; 'outros' -> último preço (9,5) em CDI."""
    px = {"C": {T0: 10.0, "2024-02-19": 9.5}}
    assert len(bancarios("2024-02-20", T1)) == 7
    sa = {"C": {"isin": "C", "data": "2024-02-20", "categoria": "voluntario", "valor_documentado": 12.0}}
    r = ret_mes(Fonte(px, {}, saidas=sa), "C")
    assert perto(r["r"], 1.2 * (1 + CDI) ** 7 - 1), r
    assert "saida_documentada" in r["flags"]
    sa2 = {"C": dict(sa["C"], categoria="falencia", valor_documentado=None)}
    assert perto(ret_mes(Fonte(px, {}, saidas=sa2), "C")["r"], -1.0)
    sa3 = {"C": dict(sa["C"], categoria="outros", valor_documentado=None)}
    assert perto(ret_mes(Fonte(px, {}, saidas=sa3), "C")["r"], 0.95 * (1 + CDI) ** 7 - 1)


@caso
def incorporacao_em_acoes_com_dinheiro():
    """D: 30 em t; 14/02 incorporada por E: 0,5 E + R$ 4,00 por ação. E paga dividendo de 1,00 em 21/02 (fechamento
    48) e fecha t1 a 50. O dinheiro rende CDI em [14/02, 29/02): 11 dias.
    r = [0,5·(1 + 1/48)·50 + 4·1,0005^11]/30 − 1."""
    assert len(bancarios("2024-02-14", T1)) == 11
    px = {"D": {T0: 30.0, "2024-02-13": 29.0}, "E": {T0: 50.0, "2024-02-14": 51.0, "2024-02-21": 48.0, T1: 50.0}}
    ev = [{"kind": "merger_shares", "ex": "2024-02-14", "isin": "D", "to_isin": "E", "ratio": 0.5,
           "status": "comprovado", "cash": 4.0, "cash_pay": "2024-02-16"},
          {"kind": "div", "ex": "2024-02-21", "isin": "E", "amount": 1.0, "status": "comprovado"}]
    f = Fonte(px, {}, ev, dinheiro={"D": (4.0, None)})
    r = ret_mes(f, "D")
    esp = (0.5 * (1 + 1 / 48) * 50 + 4 * (1 + CDI) ** 11) / 30 - 1
    assert perto(r["r"], esp), (r, esp)
    assert "incorporacao" in r["flags"] and "dinheiro_difere_saida_papel" not in r["flags"]
    # o dinheiro vem do evento (pit.eventos/eventos_sim); saida_papel só confere: valor diferente só marca
    r2 = ret_mes(Fonte(px, {}, ev, dinheiro={"D": (9.0, None)}), "D")
    assert perto(r2["r"], esp) and "dinheiro_difere_saida_papel" in r2["flags"]


@caso
def especie_e_troca_de_codigo():
    """Espécie: A 10 em t; 09/02 recebe 0,5 X por ação e fica com A; A 8,2 e X 4,4 em t1: r = 0,82 + 0,22 − 1 = 0,04.
    Troca de código A -> A2 na razão 1 em 16/02; A2 9 em t1: r = 0,9 − 1."""
    px = {"A": {T0: 10.0, "2024-02-09": 8.0, T1: 8.2}, "X": {"2024-02-09": 4.0, T1: 4.4}}
    ev = [{"kind": "inkind", "ex": "2024-02-09", "isin": "A", "to_isin": "X", "ratio": 0.5, "status": "comprovado"}]
    assert perto(ret_mes(Fonte(px, {}, ev), "A")["r"], 0.04)
    px2 = {"A": {T0: 10.0, "2024-02-15": 9.5}, "A2": {"2024-02-16": 9.6, T1: 9.0}}
    ev2 = [{"kind": "convert", "ex": "2024-02-16", "isin": "A", "to_isin": "A2", "ratio": 1.0, "status": "comprovado"}]
    assert perto(ret_mes(Fonte(px2, {}, ev2), "A")["r"], -0.1)


@caso
def quantidade_estimada_na_sensibilidade():
    """Espécie estimada: entra no caso-base (marcada) e sai da média na sensibilidade excluir_qtd_estimada."""
    px = {"A": {T0: 10.0, "2024-02-09": 8.0, T1: 8.2}, "X": {"2024-02-09": 4.0, T1: 4.4}}
    ev = [{"kind": "inkind", "ex": "2024-02-09", "isin": "A", "to_isin": "X", "ratio": 0.5, "status": "estimado"}]
    f = Fonte(px, {}, ev)
    r = ret_mes(f, "A")
    assert perto(r["r"], 0.04) and "quantidade_estimada" in r["flags"]
    ind = B._Indices(f, FINS[0], FINS[-1])
    r2 = B.retorno_empresa(f, ind, "A", T0, T1, excluir_qtd_estimada=True)
    assert r2["r"] is None and r2["excluida"] == "quantidade_estimada"


@caso
def suspensa_pelo_ultimo_preco():
    """Sem negócio desde 05/02: avaliada a 11 em t1 (marcada)."""
    px = {"S": {T0: 10.0, "2024-02-05": 11.0}}
    r = ret_mes(Fonte(px, {}), "S")
    assert perto(r["r"], 0.1) and "ultimo_preco_em_t1" in r["flags"], r


def _fonte_universo():
    """Três empresas em t: 1 (+20%), 2 (−10%), 3 (desdobramento não reconciliado em 12/02, fora da média). Valor de
    mercado em t: 300, 100 (sob hipótese), 50; empresa 4 (+50%) com valor de mercado não identificado."""
    px = {"P1": {T0: 10.0, T1: 12.0, T2: 12.0}, "P2": {T0: 10.0, T1: 9.0, T2: 9.0},
          "P3": {T0: 10.0, "2024-02-12": 5.0, T1: 5.0, T2: 5.0}, "P4": {T0: 10.0, T1: 15.0, T2: 15.0}}
    u = {t: {1: membro("P1"), 2: membro("P2"), 3: membro("P3"), 4: membro("P4")} for t in FINS}
    ev = [{"kind": "split_unknown", "ex": "2024-02-12", "isin": "P3", "status": "nao_reconciliado"}]
    mc = {}
    for t in FINS:
        mc[(1, t)] = {"mc": 300.0, "identificacao": "proprio"}
        mc[(2, t)] = {"mc": 100.0, "identificacao": "hipotese"}
        mc[(3, t)] = {"mc": 50.0, "identificacao": "proprio"}
        mc[(4, t)] = {"mc": 999.0, "identificacao": "nao_identificado"}
    return Fonte(px, u, ev, mc=mc)


@caso
def nao_reconciliado_fora_da_media_e_pesos():
    """EW de fev: (0,2 − 0,1 + 0,5)/3 = 0,2 (empresa 3 fora, contada). Cap: (0,2·300 − 0,1·100)/400 = 0,125 (empresa
    4 fora por valor de mercado não identificado, contada; 1 sob hipótese). Mar: tudo parado, r = 0."""
    f = _fonte_universo()
    ew = B.benchmark_ew(f, inicio=T0, fim=T2)
    assert perto(ew[1]["r"], 0.2), ew[1]
    assert ew[1]["n"] == 3 and ew[1]["flags"]["excl_nao_reconciliado"] == 1 and ew[1]["flags"]["membros"] == 4
    assert perto(ew[2]["r"], 0.0)
    cap = B.benchmark_cap(f, inicio=T0, fim=T2)
    assert perto(cap[1]["r"], 0.125), cap[1]
    assert cap[1]["n"] == 2 and cap[1]["flags"]["excl_mc_nao_identificado"] == 1 and cap[1]["flags"]["mc_hipotese"] == 1


@caso
def instrumento_extinto_antes_de_t():
    """Em t1 o universo ainda traz o papel antigo: troca de código antes de t1 -> segue o novo ISIN; incorporação ou saída
    antes de t1 -> fora da média de mar, contadas."""
    px = {"OLD": {T0: 10.0, "2024-02-14": 10.0}, "NEW": {"2024-02-15": 10.0, T1: 10.0, T2: 11.0},
          "M": {T0: 10.0, "2024-02-14": 10.0}, "Q": {T0: 5.0, T1: 5.0, T2: 5.0}, "Z": {T0: 5.0, "2024-02-14": 5.0}}
    u = {T1: {1: membro("OLD"), 2: membro("M"), 3: membro("Q"), 4: membro("Z")}}
    ev = [{"kind": "convert", "ex": "2024-02-15", "isin": "OLD", "to_isin": "NEW", "ratio": 1.0, "status": "comprovado"},
          {"kind": "merger_shares", "ex": "2024-02-15", "isin": "M", "to_isin": "Q", "ratio": 2.0,
           "status": "comprovado"}]
    sa = {"Z": {"isin": "Z", "data": "2024-02-20", "categoria": "voluntario", "valor_documentado": 6.0}}
    f = Fonte(px, u, ev, saidas=sa)
    ind = B._Indices(f, T0, T2)
    L = {x["cd"]: x for x in B.painel_mes(f, ind, T1, T2)}
    assert L[1]["efetivo"] == "NEW" and perto(L[1]["r"], 0.1) and "troca_de_codigo_antes_de_t" in L[1]["flags"]
    assert L[2]["r"] is None and L[2]["excluida"] == "incorporada_antes_de_t"
    assert L[4]["r"] is None and L[4]["excluida"] == "saida_antes_de_t"
    r, n, c = B._agrega(list(L.values()), "ew")
    assert n == 2 and perto(r, 0.05), (r, n, c)


@caso
def cdi_e_indices():
    """CDI de jan->fev: [31/01, 29/02) = 21 dias úteis bancários; fev->mar: [29/02, 28/03) = 20 dias. Índices: nível
    100 -> 110 -> 99: r = 0,10 e −0,10."""
    assert len(bancarios(T0, T1)) == 21 and len(bancarios(T1, T2)) == 20
    lv = {T0: 100.0, T1: 110.0, T2: 99.0}
    f = Fonte({}, {}, ibov=lv, idiv=lv)
    c = B.benchmark_cdi(f, inicio=T0, fim=T2)
    assert perto(c[1]["r"], (1 + CDI) ** 21 - 1) and perto(c[2]["r"], (1 + CDI) ** 20 - 1)
    for nome in ("ibov", "idiv"):
        s = B.benchmark_indice(f, nome, inicio=T0, fim=T2)
        assert perto(s[1]["r"], 0.1) and perto(s[2]["r"], -0.1)


@caso
def fluxos_e_tir():
    """r = 1% ao mês: W_0 = 1000, W_1 = 2010, W_2 = 3030,1; NAV⁻_2 = 2030,1; TIR mensal 1% -> 1,01^12 − 1."""
    s = B._serie_patrimonio([T0, T1, T2], [None, 0.01, 0.01])
    assert perto(s[0]["W"], 1000) and perto(s[1]["W"], 2010) and perto(s[2]["W"], 3030.1, 1e-9)
    assert perto(s[2]["W_pre"], 2030.1, 1e-9) and perto(s[1]["W_pre"], 1010)
    cdi = B._serie_patrimonio([T0, T1, T2], [None, 0.0, 0.0])
    m = B.metricas(s, cdi)
    assert perto(m["tir"], 1.01 ** 12 - 1, 1e-9), m["tir"]
    assert perto(m["patrimonio_final"], 2030.1, 1e-9) and perto(m["patrimonio_final_pos_aporte"], 3030.1, 1e-9)
    assert m["investido"] == 2000 and m["investido_total"] == 3000


@caso
def formulas_das_metricas():
    """r = (0,10; −0,20; 0,05), CDI 1% ao mês. CAGR = (1,1·0,8·1,05)^(12/3) − 1; vol = dp·√12; Sharpe = média(r − c)/dp
    ·√12; queda máxima 0,88/1,1 − 1 = −0,2; com r = (−0,10; 0,05), −0,10 (base 1 antes do 1º mês)."""
    ds = ["2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30"]
    r = [None, 0.10, -0.20, 0.05]
    s = B._serie_patrimonio(ds, r)
    c = B._serie_patrimonio(ds, [None, 0.01, 0.01, 0.01])
    m = B.metricas(s, c)
    x = r[1:]
    mu = sum(x) / 3
    sd = math.sqrt(sum((a - mu) ** 2 for a in x) / 2)
    assert perto(m["cagr"], (1.1 * 0.8 * 1.05) ** 4 - 1)
    assert perto(m["vol"], sd * math.sqrt(12))
    assert perto(m["sharpe"], (mu - 0.01) / sd * math.sqrt(12))
    assert perto(m["maxdd"], 0.88 / 1.1 - 1)
    s2 = B._serie_patrimonio(ds[:3], [None, -0.10, 0.05])
    assert perto(B.metricas(s2, c[:3])["maxdd"], -0.10)
    zero = B._serie_patrimonio(ds, [None, 0.0, 0.0, 0.0])
    e = B.metricas(s, c, bench=zero)["excesso"]
    assert perto(e["excesso_aa"], mu * 12) and perto(e["t"], mu / (sd / math.sqrt(3)))
    # TIR conferida pelo valor presente nulo
    fl = [(0, -1000), (1, -1000), (2, -1000), (3, s[3]["W_pre"])]
    i = (1 + m["tir"]) ** (1 / 12) - 1
    assert abs(sum(v / (1 + i) ** t for t, v in fl)) < 1e-6


@caso
def metricas_do_motor():
    """Log do motor: W depois do aporte. W = 1000, 2100, 2890 -> NAV⁻ = 1100, 1890 -> r = 0,10 e −0,10."""
    log = [{"data": T0, "W": 1000.0, "K": 1000.0, "drec": 0.0, "aporte": 1000.0},
           {"data": T1, "W": 2100.0, "K": 1000.0, "drec": 0.0, "aporte": 1000.0},
           {"data": T2, "W": 2890.0, "K": 1100.0, "drec": 90.0, "aporte": 1000.0}]
    s = B.serie_motor(log)
    assert s[0]["r"] is None and perto(s[1]["r"], 0.10) and perto(s[2]["r"], -0.10)
    ref = B._serie_patrimonio([T0, T1, T2], [None, 0.10, -0.10])
    assert all(perto(a["W"], b["W"], 1e-9) for a, b in zip(s, ref))
    c = B._serie_patrimonio([T0, T1, T2], [None, 0.0, 0.0])
    m1, m2 = B.metricas_motor(log, c), B.metricas(ref, c)
    assert all(perto(m1[k], m2[k], 1e-9) for k in ("cagr", "vol", "sharpe", "maxdd", "tir", "patrimonio_final"))
    fr = B.fracao_acoes_motor(log)
    assert perto(fr[T2], (2890 - 1100 - 90) / 2890)


@caso
def exposicao_e_mistura_estatica():
    """f(t0) = 0,6, f(t1) = 0,8; EW (0,10; −0,05); CDI 1%: D = (0,064; −0,038). Mistura estática f̄ = 0,7:
    (0,073; −0,032)."""
    ds = [T0, T1, T2]
    ew = B._serie_patrimonio(ds, [None, 0.10, -0.05])
    cdi = B._serie_patrimonio(ds, [None, 0.01, 0.01])
    D = B.benchmark_exposicao(ew, cdi, {T0: 0.6, T1: 0.8})
    assert perto(D[1]["r"], 0.064) and perto(D[2]["r"], -0.038)
    assert perto(D[2]["W"], (1000 * 1.064 + 1000) * 0.962 + 1000, 1e-9)
    M = B.mistura_estatica(ew, cdi, frac={T0: 0.6, T1: 0.8})
    assert perto(M[1]["r"], 0.073) and perto(M[2]["r"], -0.032) and perto(M[1]["flags"]["f_medio"], 0.7)
    M2 = B.mistura_estatica(ew, cdi, f_medio=1.0)
    assert perto(M2[1]["r"], 0.10) and perto(M2[2]["r"], -0.05)


@caso
def trava_da_amostra_reservada():
    """Qualquer intervalo que cruze jul/2012–mai/2018 levanta AmostraReservada (benchmarks e métricas)."""
    try:
        B.checa("2017-12-29", "2018-07-31")
        raise AssertionError("não travou")
    except trava.AmostraReservada:
        pass
    s = B._serie_patrimonio(["2018-05-31", "2018-06-29"], [None, 0.01])
    try:
        B.metricas(s, s)
        raise AssertionError("não travou")
    except trava.AmostraReservada:
        pass
    B.checa(B.INICIO, B.FIM)


@caso
def calendario_igual_ao_motor():
    """Início, fim e aporte iguais aos de etapa0/motor.py (ParamsV21), lidos do código-fonte sem importar o motor."""
    import re
    src = open(os.path.join(V3, "etapa0", "motor.py"), encoding="utf-8").read()
    ini = re.search(r'inicio: str = "([0-9-]+)"', src).group(1)
    fim = re.search(r'fim: str = "([0-9-]+)"', src).group(1)
    ap = float(re.search(r"aporte: float = ([0-9.]+)", src).group(1))
    assert (ini, fim, ap) == (B.INICIO, B.FIM, B.APORTE), (ini, fim, ap)


def main():
    ok = 0
    for fn in CASOS:
        try:
            fn()
            ok += 1
            print("ok   ", fn.__name__)
        except Exception:
            print("FALHA", fn.__name__)
            traceback.print_exc()
    print("%d/%d casos passaram" % (ok, len(CASOS)))
    sys.exit(0 if ok == len(CASOS) else 1)


if __name__ == "__main__":
    main()
