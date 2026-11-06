"""Motor da etapa 0 (rc6): proveniência do caixa estimado, B1 (CDI antes dos pagamentos do dia), 10 tentativas no
`fechamento_t` e `sem_units`. Dados sintéticos, conta à mão; nenhum dado real, nenhum retorno.

    python3 -I tests_pit/test_rc6_motor.py
"""
import os
import sys
import traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "etapa0"))
from test_etapa0_motor import DIAS, Fonte, Sinais, todos, perto  # noqa: E402
from motor import Motor, ParamsV21, Ordem  # noqa: E402

RV1 = {1: {"ok": True, "S9": 9, "instrumento": "A3"}}


def passo(m, d, ant=None):
    """Um pregão como em Motor.run, sem fim de mês."""
    idx = m.dias.index(d)
    m._eventos(idx, d)
    m._pagamentos(d)
    if ant is not None:
        for _, r in m.f.cdi_taxas(ant, d):
            m._rende(r)
    m._credita()
    m._executa(idx, d)


def test_prov_debito_pro_rata():
    """K = 300 (aporte) e dividendo estimado de R$ 1,00 × 100 ações pago em 07/02 (data-ex 05/02): K = 400, dos quais
    100 estimados (25%). Compra de R$ 200 em 08/02: sai 25% da parte estimada, 50; ficam 50 estimados em K = 200.
    Segunda compra de R$ 100 em 09/02: 25% de 100 = 25; compras financiadas = 75 de 300 (25%)."""
    ev = [{"kind": "div", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-07", "amount": 1.0, "status": "estimado",
           "credito_estimado": True}]
    f = Fonte({"A3": todos("A3", 10.0)}, {"A3": 1}, eventos=ev)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-29", execucao="secao31"))
    m.pos["A3"] = 100.0
    m.K = 300.0
    ant = None
    for d in ("2024-02-05", "2024-02-06", "2024-02-07"):
        passo(m, d, ant)
        ant = d
    assert perto(m.K, 400.0) and perto(m.prov["K_est"], 100.0)
    m.ordens.append(Ordem(1, "A3", "compra", valor=200.0, criada=m.dias.index("2024-02-07")))
    passo(m, "2024-02-08", ant)
    assert perto(m.K, 200.0) and perto(m.prov["K_est"], 50.0) and perto(m.prov["compras_est"], 50.0)
    m.ordens.append(Ordem(1, "A3", "compra", valor=100.0, criada=m.dias.index("2024-02-08")))
    passo(m, "2024-02-09", "2024-02-08")
    pv = m.proveniencia_estimados()
    assert perto(pv["compras_caixa_estimado"], 75.0) and perto(pv["compras"], 300.0) and perto(pv["compras_caixa_estimado_frac"], 0.25)
    assert perto(m.prov["K_est"], 25.0) and perto(m.K, 100.0)


def test_prov_cdi_mantem_proporcoes_e_b1():
    """K = 100 não estimado; dividendo estimado de R$ 100 pago em 07/02. CDI de 1% ao dia útil bancário.
    B1: em 07/02 o pagamento não rende o CDI de 06/02 (K = 100·1,01² + 100 a partir de 05/02... conta: K(05/02) = 100,
    K(06/02) = 101, K(07/02) = 101·1,01 + 100 = 202,01). Em 08/02: K = 202,01·1,01 = 204,0301 e a parte estimada
    100·1,01 = 101: a proporção 100/202,01 se mantém."""
    ev = [{"kind": "div", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-07", "amount": 1.0, "status": "estimado",
           "credito_estimado": True}]
    f = Fonte({"A3": todos("A3", 10.0)}, {"A3": 1}, cdi=0.01, eventos=ev)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-29"))
    m.pos["A3"] = 100.0
    m.K = 100.0
    ant = None
    for d in ("2024-02-05", "2024-02-06", "2024-02-07"):
        passo(m, d, ant)
        ant = d
    assert perto(m.K, 101 * 1.01 + 100.0) and perto(m.prov["K_est"], 100.0)
    passo(m, "2024-02-08", ant)
    assert perto(m.K, (101 * 1.01 + 100.0) * 1.01) and perto(m.prov["K_est"], 101.0)
    assert perto(m.prov["K_est"] / m.K, 100.0 / 202.01)


def test_prov_relatorio_run():
    """run de 02/01 a 29/03 sem compras (sem revisão), 100 ações a R$ 10 e R$ 10.000 iniciais em caixa (a posição fica
    abaixo dos 35% da venda por concentração), aporte de R$ 1.000 nos fins de mês (31/01, 29/02, 29/03): dividendo
    estimado de R$ 1,00 (data-ex 05/02, pagamento 20/02) e JCP comprovado de R$ 1,00 (líquido 0,85, mesmas datas).
    Créditos estimados no caixa = 100; proventos pagos = 185; aportes = 3.000; sem compras.
    Fração de W estimada (caixa + a receber), no fim de cada pregão: 0 até 02/02; 100/12.185 de 05/02 (a receber) a
    28/02 (W = 1.000 + 10.000 + 1.000 + 185); 100/13.185 de 29/02 a 28/03; 100/14.185 em 29/03."""
    ev = [{"kind": "div", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-20", "amount": 1.0, "status": "estimado",
           "credito_estimado": True},
          {"kind": "jcp", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-20", "amount": 1.0, "status": "comprovado",
           "credito_estimado": False}]
    f = Fonte({"A3": todos("A3", 10.0)}, {"A3": 1}, eventos=ev)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-01-02", fim="2024-03-29"))
    m.pos["A3"] = 100.0
    m.K = 10000.0
    m.run()
    assert not m.fills
    pv = m.caixa_estimado()
    assert perto(pv["creditos_estimados"], 100.0) and perto(pv["creditos_proventos"], 185.0) and perto(pv["aportes"], 3000.0)
    assert perto(pv["creditos_estimados_sobre_aportes"], 100 / 3000)
    assert perto(pv["creditos_estimados_sobre_proventos"], 100 / 185)
    assert pv["compras"] == 0.0 and pv["compras_caixa_estimado_frac"] == 0.0
    esp = [0.0 if d < "2024-02-05" else 100 / 12185 if d < "2024-02-29" else 100 / 13185 if d < "2024-03-29"
           else 100 / 14185 for d in DIAS]
    assert len(m.prov["frac_W"]) == len(DIAS) and all(perto(x[1], y) for x, y in zip(m.prov["frac_W"], esp))
    assert perto(pv["frac_W_max"], 100 / 12185) and pv["frac_W_max_data"] == "2024-02-05"
    assert perto(pv["frac_W_media"], sum(esp) / len(esp))


def test_prov_campo_ausente_usa_status():
    """Sem `credito_estimado` no evento (carregador antigo), vale o status: estimado -> estimado."""
    ev = [{"kind": "div", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-05", "amount": 1.0, "status": "estimado"}]
    m = Motor(Fonte({"A3": todos("A3", 10.0)}, {"A3": 1}, eventos=ev), Sinais({}),
              ParamsV21(inicio="2024-02-01", fim="2024-02-29"))
    m.pos["A3"] = 10.0
    passo(m, "2024-02-05")
    assert perto(m.prov["K_est"], 10.0)


def _cenario_rico(rastrear):
    """Duas empresas, compras todo mês, proventos estimados e comprovados, desdobramento, CDI, execução padrão."""
    ev = [{"kind": "div", "isin": "A3", "ex": "2024-02-05", "pay": "2024-02-20", "amount": 0.7, "status": "estimado",
           "credito_estimado": True},
          {"kind": "jcp", "isin": "B3", "ex": "2024-02-12", "pay": "2024-03-05", "amount": 0.4, "status": "comprovado",
           "credito_estimado": True},
          {"kind": "div", "isin": "B3", "ex": "2024-03-01", "pay": "2024-03-04", "amount": 0.2, "status": "comprovado"},
          {"kind": "split", "isin": "A3", "ex": "2024-03-11", "factor": 2.0, "status": "comprovado"}]
    neg = {"A3": {d: ((10.0 if d < "2024-03-11" else 5.2) + 0.01 * i, "02") for i, d in enumerate(DIAS)},
           "B3": {d: (20.0 - 0.02 * i, "02") for i, d in enumerate(DIAS) if i % 7}}
    rv = {1: {"ok": True, "S9": 7, "instrumento": "A3"}, 2: {"ok": True, "S9": 5, "instrumento": "B3"}}
    f = Fonte(neg, {"A3": 1, "B3": 2}, cdi=0.0004, eventos=ev)
    m = Motor(f, Sinais(rv, setor={1: "S1", 2: "S2"}), ParamsV21(inicio="2024-01-02", fim="2024-03-29",
                                                                rastrear_estimados=rastrear))
    m.U, m.S9, m.inst = {1, 2}, {1: 7, 2: 5}, {1: "A3", 2: "B3"}
    m.pos["A3"] = 50.0
    return m.run()


def test_rastreamento_nao_muda_o_motor():
    a, b = _cenario_rico(True), _cenario_rico(False)
    assert a.fills and a.log
    assert (a.log, a.fills, a.flags, a.pos, a.K, a.drec, a.ult) == (b.log, b.fills, b.flags, b.pos, b.K, b.drec, b.ult)
    assert a.prov["cred_est"] > 0 and b.prov["cred_est"] == 0.0


def test_fechamento_t_dez_tentativas():
    """fechamento_t: compra criada em 31/01 sem negócio no CODBDI 02: tentativas de 31/01 até o 9º pregão seguinte
    (10 no total) e cancelamento nele; negócio só no 10º pregão seguinte não executa."""
    i0 = DIAS.index("2024-01-31")
    neg = {"A3": {DIAS[i0 + 10]: (10.0, "02")}}
    m = Motor(Fonte(neg, {"A3": 1}), Sinais({}), ParamsV21(inicio="2024-01-02", fim="2024-03-29"))
    m.K = 1000.0
    m.ordens.append(Ordem(1, "A3", "compra", valor=500.0, criada=i0))
    for k in range(0, 11):
        m._executa(i0 + k, DIAS[i0 + k])
    assert not m.fills and not m.ordens
    c = [x for x in m.flags["canceladas"] if x[3] == "sem_negocio"]
    assert len(c) == 1 and c[0][0] == DIAS[i0 + 9]
    neg = {"A3": {DIAS[i0 + 9]: (10.0, "02")}}                       # negócio na 10ª tentativa: executa
    m = Motor(Fonte(neg, {"A3": 1}), Sinais({}), ParamsV21(inicio="2024-01-02", fim="2024-03-29"))
    m.K = 1000.0
    m.ordens.append(Ordem(1, "A3", "compra", valor=500.0, criada=i0))
    for k in range(0, 10):
        m._executa(i0 + k, DIAS[i0 + k])
    assert m.fills and m.fills[0][0] == DIAS[i0 + 9]


def test_sem_units_nao_compra_unit():
    """sem_units: o instrumento da empresa é uma unit -> nenhuma ordem de compra."""
    class F(Fonte):
        def e_unit(self, isin):
            return isin.endswith("11")
    f = F({"A11": todos("A11", 30.0)}, {"A11": 1})
    rv = {1: {"ok": True, "S9": 9, "instrumento": "A11"}}
    for sem, esperado in ((False, True), (True, False)):
        m = Motor(f, Sinais(rv), ParamsV21(inicio="2024-01-02", fim="2024-02-29", sem_units=sem))
        m.U, m.S9, m.inst = {1}, {1: 9}, {1: "A11"}
        m.run()
        assert bool([x for x in m.fills if x[3] == "compra"]) == esperado, sem



def test_incorporacao_mista_credita_dinheiro():
    """100 A3 incorporadas em 05/02: 0,5 B3 (a 20) + R$ 3,00 por ação, dinheiro documentado em 08/02. Em 05/02: 50 B3,
    A3 zerada, R$ 300 a receber (W = 50 x 20 + 300 = 1.300, igual a 100 x 13 antes); K = 0 até 08/02, quando K = 300.
    O dinheiro não sai como provento da lista (vem no próprio merger_shares, como carrega_para_sim entrega). A data do
    crédito pode chegar como date (pit só converte ex e pay)."""
    from datetime import date as _date
    for pay in ("2024-02-08", _date(2024, 2, 8)):
        ev = [{"kind": "merger_shares", "isin": "A3", "ex": "2024-02-05", "to_isin": "B3", "ratio": 0.5,
               "status": "comprovado", "cash": 3.0, "cash_pay": pay, "cash_status": "comprovado"}]
        neg = {"A3": {x: (13.0, "02") for x in DIAS if x < "2024-02-05"}, "B3": todos("B3", 20.0)}
        f = Fonte(neg, {"A3": 1, "B3": 2}, eventos=ev)
        m = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-29", execucao="secao31"))
        m.pos["A3"] = 100.0
        m.alvo = {2: 1.0}                                   # a incorporadora está no alvo: as B3 não são vendidas
        ant = None
        for d in ("2024-02-01", "2024-02-02", "2024-02-05"):
            m.ult["A3"] = 13.0
            passo(m, d, ant)
            ant = d
        assert perto(m.pos["B3"], 50.0) and m.pos["A3"] == 0.0 and perto(m.K, 0.0)
        assert len(m.drec) == 1 and perto(m.drec[0][2], 300.0) and m.drec[0][1] == "2024-02-08"
        assert perto(m.W(), 1300.0)
        for d in ("2024-02-06", "2024-02-07", "2024-02-08"):
            passo(m, d, ant)
            ant = d
        assert perto(m.K, 300.0) and not m.drec and perto(m.W(), 1300.0)


def test_incorporacao_so_em_acoes_sem_dinheiro():
    """Sem `cash` (ou cash = 0): nada a receber; só a troca de ações."""
    ev = [{"kind": "merger_shares", "isin": "A3", "ex": "2024-02-05", "to_isin": "B3", "ratio": 0.5,
           "status": "comprovado", "cash": 0.0, "cash_pay": None}]
    f = Fonte({"A3": todos("A3", 10.0), "B3": todos("B3", 20.0)}, {"A3": 1, "B3": 2}, eventos=ev)
    m = Motor(f, Sinais({}), ParamsV21(inicio="2024-02-01", fim="2024-02-29", execucao="secao31"))
    m.pos["A3"] = 100.0
    m.alvo = {2: 1.0}
    passo(m, "2024-02-05")
    assert perto(m.pos["B3"], 50.0) and not m.drec and m.K == 0.0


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
