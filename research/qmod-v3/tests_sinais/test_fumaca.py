"""Teste de fumaça da integração (3 meses, jan–mar/2019). Os insumos de Sim vêm de monta_mercado (calendário,
eventos, saídas, CDI, Ibovespa e fins de mês reais, truncados em 3 meses), mas os fechamentos são substituídos por um
valor sintético constante (R$ 10) antes de rodar: nada do resultado depende de preço real e nenhum patrimônio,
retorno ou desempenho é calculado ou impresso. Confere só a mecânica: a trava da amostra reservada, as chaves por
ISIN, o contrato strategy(dia, sim), a lista e o limite de ordens, contas não negativas.

    python3 -I tests_sinais/test_fumaca.py
"""
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
import trava  # noqa: E402
from pit import PIT  # noqa: E402
from qmodv3.sim import Sim  # noqa: E402
from qmodv3.sinais import Config, monta_mercado, estrategia, params_sim, selecao  # noqa: E402


def main():
    p = PIT()
    try:
        monta_mercado(p, "2018-03-01", "2018-06-29")
        raise SystemExit("ERRO: a trava da amostra reservada não disparou")
    except trava.AmostraReservada:
        print("ok   trava.checa_janela recusa intervalo que cruza a amostra reservada")
    m = monta_mercado(p, "2019-01-02", "2019-03-29")
    assert len(m.month_ends) == 3 and len(m.days) > 55
    assert all(k in p.papel or k in p.isins_destino() for k in m.close)
    assert all(e["ticker"] in m.close or e["ticker"] not in p.papel for e in m.events)
    n_px = sum(len(v) for v in m.close.values())
    for k in m.close:                                    # preços sintéticos: nada depende do preço real
        m.close[k] = {d: 10.0 for d in m.close[k]}
    print("ok   monta_mercado: %d pregões, %d ISINs com negócio (%d fechamentos substituídos), %d eventos, %d saídas, "
          "CDI em %d pregões" % (len(m.days), len(m.close), n_px, len(m.events), len(m.delist), len(m.cdi)))
    cfg = Config.etapa1()
    strat = estrategia(cfg, p)
    s = Sim(m, strat, params_sim(cfg), sector={})
    s.run()
    P = strat.ultimo_painel
    L_cd = selecao(P, {p.empresa_do_isin(i) for i in s.L}, cfg)
    assert s.L and {p.empresa_do_isin(i) for i in s.L} <= set(P.fichas)
    assert not s.flags["caixa_negativo"]
    por_mes = {}
    for d, i, origem, a, motivo in s.sent:
        por_mes.setdefault((d, origem), []).append(i)
        assert p.empresa_do_isin(i) in L_cd | {p.empresa_do_isin(x) for x in s.L}
    assert all(len(v) <= 5 for v in por_mes.values())
    assert all(s.sector.get(i) for i in s.L)
    print("ok   Sim.run com estrategia(etapa1): lista de %d empresas, %d ordens enviadas em %d fins de mês (<= 5 por "
          "mês e conta), %d execuções, nenhuma conta negativa, setor PIT em todas as posições" % (
              len(s.L), len(s.sent), len({d for d, _ in por_mes}), len(s.fills)))
    print("fumaça: ok (nenhum retorno calculado)")


if __name__ == "__main__":
    main()
