"""Casos sintéticos do motor da etapa 0 (etapa0/motor.py), com resultado calculado à mão.

    python3 -I tests_pit/test_etapa0_motor.py

Dados inventados (preços, CDI, eventos): verificam a contabilidade da seção 3 sobre a carteira da v2.1, sem
nenhum dado real. Calendário: dias úteis de jan–mar/2024; 2024-01-25 é dia útil bancário sem pregão.
"""
import os
import sys
import traceback
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "etapa0"))
from motor import Motor, ParamsV21  # noqa: E402

FERIADO_B3 = "2024-01-25"
DIAS = []
d = date(2024, 1, 2)
while d <= date(2024, 3, 29):
    if d.weekday() < 5 and d.isoformat() != FERIADO_B3:
        DIAS.append(d.isoformat())
    d += timedelta(days=1)
FINS = sorted({max(x for x in DIAS if x[:7] == m) for m in {x[:7] for x in DIAS}})


class Fonte:
    """negocios: isin -> {dia: (preço, codbdi)}. empresa: isin -> cd."""

    def __init__(self, negocios, empresa, cdi=0.0, eventos=(), saidas=()):
        self.n, self.e, self.r, self.ev, self.sa = negocios, empresa, cdi, list(eventos), list(saidas)

    def sessoes(self, a, b):
        return [x for x in DIAS if a <= x <= b]

    def fins_de_mes(self, a, b):
        return [x for x in FINS if a <= x <= b]

    def preco(self, isin, d):
        ds = [x for x in self.n.get(isin, {}) if x <= d]
        return (self.n[isin][max(ds)][0], max(ds)) if ds else (None, None)

    def negocio(self, isin, d, compra=False):
        x = self.n.get(isin, {}).get(d)
        if x is None or (compra and x[1] != "02"):
            return None
        return x[0]

    def cdi_taxas(self, a, b):
        out = []
        d = date.fromisoformat(a)
        while d.isoformat() < b:
            if d.weekday() < 5:
                out.append((d.isoformat(), self.r))
            d += timedelta(days=1)
        return out

    def eventos(self):
        return self.ev

    def saidas(self):
        return self.sa

    def empresa(self, isin):
        return self.e.get(isin)


class Sinais:
    def __init__(self, reviews, v=0.5, setor="S"):
        self.rv, self.v, self.s = reviews, v, setor

    def review(self, ano):
        return self.rv

    def V(self, d, c):
        return self.v

    def setor(self, c, d):
        return self.s if not isinstance(self.s, dict) else self.s[c]


def todos(isin, p, cod="02"):
    return {x: (p, cod) for x in DIAS}


def perto(a, b, tol=1e-9):
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


P = ParamsV21(inicio="2024-01-02", fim="2024-03-29", cost=0.001, aporte=1000.0, execucao="secao31")
RV1 = {1: {"ok": True, "S9": 9, "instrumento": "A3"}}


def test_execucao_no_pregao_seguinte():
    """Aporte de R$ 1.000 no fim de jan (31/01); com uma só empresa o alvo é o teto de 25% (water_fill da v2.1) e a
    sobra não passa do teto: compra de R$ 250 no fechamento de 01/02, 250·(1−0,001)/10 ações; R$ 750 ficam no caixa."""
    f = Fonte({"A3": todos("A3", 10.0)}, {"A3": 1})
    m = Motor(f, Sinais(RV1), P)
    m.U, m.S9, m.inst = {1}, {1: 9}, {1: "A3"}
    m.run()
    fill = [x for x in m.fills if x[3] == "compra"][0]
    assert fill[0] == "2024-02-01" and perto(fill[4], 250 * 0.999 / 10)


def test_execucao_principal_fechamento_t():
    """Execução principal da etapa 0 (rc5, padrão): como na v2.1, no fechamento do próprio fim de mês (31/01), a
    R$ 10; sem negócio em t, segue para o pregão seguinte."""
    assert ParamsV21().execucao == "fechamento_t"
    f = Fonte({"A3": todos("A3", 10.0)}, {"A3": 1})
    m = Motor(f, Sinais(RV1), ParamsV21(inicio="2024-01-02", fim="2024-03-29"))
    m.U, m.S9, m.inst = {1}, {1: 9}, {1: "A3"}
    m.run()
    fill = [x for x in m.fills if x[3] == "compra"][0]
    assert fill[0] == "2024-01-31" and perto(fill[4], 250 * 0.999 / 10)
    neg = {"A3": {x: (10.0, "02") for x in DIAS if x != "2024-01-31"}}
    m2 = Motor(Fonte(neg, {"A3": 1}), Sinais(RV1), ParamsV21(inicio="2024-01-02", fim="2024-03-29"))
    m2.U, m2.S9, m2.inst = {1}, {1: 9}, {1: "A3"}
    m2.run()
    assert [x for x in m2.fills if x[3] == "compra"][0][0] == "2024-02-01"


def test_compra_so_no_lote_padrao_e_cancelamento():
    """Só há negócio fora do CODBDI 02 (regime especial): a compra não executa e é cancelada depois de 10 pregões;
    o dinheiro fica no caixa."""
    f = Fonte({"A3": todos("A3", 10.0, "08")}, {"A3": 1})
    m = Motor(f, Sinais(RV1), ParamsV21(inicio="2024-01-02", fim="2024-02-28", execucao="secao31"))
    m.U, m.S9, m.inst = {1}, {1: 9}, {1: "A3"}
    m.run()
    assert not [x for x in m.fills if x[3] == "compra"]
    assert any(c[3] == "sem_negocio" and c[0] == DIAS[DIAS.index("2024-01-31") + 10] for c in m.flags["canceladas"])
    assert perto(m.K, 1000.0)                                   # um aporte (31/01), CDI zero


def test_cdi_com_feriado_b3():
    """Caixa de R$ 1.000 do fim de jan; com CDI diário r, de 24/01 para 26/01 rende dois dias (24 e 25/01)."""
    r = 0.0004
    f = Fonte({}, {}, cdi=r)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-01-24", fim="2024-01-26"))
    m.K = 1000.0
    m.run()
    assert perto(m.K, 1000.0 * (1 + r) ** 2)


def test_provento_a_receber_e_pagamento():
    """JCP comprovado de R$ 1,00 (líquido 0,85) e dividendo estimado de R$ 2,00 (cenário 50%: 1,00) com data-ex em
    05/02 e pagamento em 20/02, sobre 100 ações mantidas: a receber na data-ex, caixa no pagamento."""
    ev = [{"kind": "jcp", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-20", "amount": 1.0, "status": "comprovado"},
          {"kind": "div", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-20", "amount": 2.0, "status": "estimado"}]
    f = Fonte({"A3": todos("A3", 10.0)}, {"A3": 1}, eventos=ev)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-21", cenario_estimados="50"))
    m.pos["A3"] = 100.0
    m.run()
    assert not m.drec and perto(m.K, 100 * 0.85 + 100 * 2.0 * 0.5)         # sem fim de mês no intervalo
    m2 = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-19"))
    m2.pos["A3"] = 100.0
    m2.run()
    assert perto(sum(x[2] for x in m2.drec), 100 * 0.85 + 100 * 2.0) and m2.K == 0.0


def test_saida_documentada():
    """OPA documentada a R$ 12,00 liquidada em 15/02: a posição sai pelo valor documentado (não pelo último preço)."""
    sa = [{"isin": "A3", "cd_cvm": 1, "data": "2024-02-15", "categoria": "sem_cancelamento", "valor_documentado": 12.0}]
    neg = {"A3": {x: (10.0, "02") for x in DIAS if x < "2024-02-15"}}
    f = Fonte(neg, {"A3": 1}, saidas=sa)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-20"))
    m.pos["A3"] = 50.0
    m.inst[1] = "A3"
    m.run()
    assert perto(m.K, 50 * 12.0) and m.pos["A3"] == 0.0 and 1 in m.dead


def test_troca_de_instrumento_sem_venda():
    """Empresa 1 tinha ON (A3); a revisão passa a comprar a unit (A11). A ON não é vendida, e o valor da empresa
    soma os dois ISINs (uma empresa, uma posição)."""
    rv = {1: {"ok": True, "S9": 9, "instrumento": "A11"}}
    f = Fonte({"A3": todos("A3", 10.0), "A11": todos("A11", 30.0)}, {"A3": 1, "A11": 1})
    m = Motor(f, Sinais(rv), ParamsV21(inicio="2024-01-02", fim="2024-02-29"))
    m.pos["A3"] = 10.0
    m.U, m.S9, m.inst = {1}, {1: 9}, {1: "A11"}
    m.run()
    assert m.pos["A3"] == 10.0 and not [x for x in m.fills if x[2] == "A3"]
    assert m.pos.get("A11", 0) > 0
    assert perto(m.H()[1], 10 * 10.0 + m.pos["A11"] * 30.0)


def test_desdobramento_e_venda_pendente():
    """Desdobramento 1:2 em 02/02 sobre 100 ações: 200 ações; venda pendente por suspensão (sem negócio) segue
    pendente e com a quantidade ajustada."""
    ev = [{"kind": "split", "isin": "A3", "ex": "2024-02-02", "factor": 2.0, "status": "comprovado"}]
    neg = {"A3": {x: (10.0, "02") for x in DIAS if x < "2024-01-30"}}
    f = Fonte(neg, {"A3": 1}, eventos=ev)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-01-30", fim="2024-02-09"))
    m.pos["A3"] = 100.0
    m._vende("A3", 100.0, 0, "teste")
    m.run()
    assert m.pos["A3"] == 200.0 and m.ordens and m.ordens[0].qtd == 200.0
    assert perto(m.ult["A3"], 5.0)                              # sem negócio no dia: último preço ÷ fator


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
