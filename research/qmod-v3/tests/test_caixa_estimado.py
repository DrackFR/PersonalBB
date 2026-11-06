"""rc6: proveniência do caixa estimado em qmodv3/sim.py (só medição: não muda nenhum número do motor).

Casos com números calculados à mão (atribuição pro rata: caixa é fungível) e um teste de propriedades sobre os
cenários aleatórios de tests/test_propriedades.py: saldos estimados >= 0 e <= saldo da conta, e a mesma simulação
(log, ordens, execuções, contas, IR) com o rastreio ligado e desligado; também no cenário de eventos "50".
Rodar: python3 -I tests/test_caixa_estimado.py  (a partir da pasta v3)."""
import os
import random
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from qmodv3.sim import Market, Params, Sim  # noqa: E402
from test_mecanica import bdays, strat, relaxed, prefill, spend  # noqa: E402
import test_propriedades as tp  # noqa: E402

TESTS = []
TOL = 1e-9


def test(fn):
    TESTS.append(fn)
    return fn


def mercado(n=70, ibov=None, cdi=None, events=()):
    days = bdays(date(2024, 1, 2), n)
    return days, Market(days=days, close={"A": {d: 10.0 for d in days}},
                        ibov=ibov(days) if ibov else {d: 100.0 for d in days},
                        cdi=cdi(days) if cdi else {}, events=list(events))


@test
def credito_estimado_e_compra_parcial():
    """Provento estimado de 100 em K_op, aporte de 1000 (fração estimada 100/1100); a compra executa 109 ações a
    10 com custo de 0,15%: gasto 1091,635, dos quais 100 x 1091,635 / 1100 = 99,2395... vêm do caixa estimado."""
    days = bdays(date(2024, 1, 2), 30)
    ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 1.0, "status": "estimado"}]
    _, m = mercado(30, events=ev)
    s = Sim(m, strat(["A"]), relaxed(aporte=1000.0))
    prefill(s, {"A": 100})
    s.run()
    gasto = spend(109, 10.0)
    parte = 100.0 * gasto / 1100.0
    assert [f[3] for f in s.fills] == [109], s.fills
    r = s.caixa_estimado()
    assert abs(r["creditos_estimados"] - 100.0) < TOL and abs(r["creditos_proventos"] - 100.0) < TOL
    assert abs(r["creditos_estimados_sobre_aportes"] - 0.1) < TOL
    assert abs(r["ordinarias"] - gasto) < TOL and abs(r["ordinarias_caixa_estimado"] - parte) < TOL, r
    assert abs(r["compras_caixa_estimado_frac"] - 100.0 / 1100.0) < TOL
    assert abs(s.Kest["op"] - (100.0 - parte)) < TOL and abs(s.K["op"] - (1100.0 - gasto)) < TOL
    # comprovado com pagamento na data-limite também é crédito estimado; comprovado documentado não é
    for flag, esperado in ((True, 100.0), (False, 0.0)):
        ev2 = [dict(ev[0], status="comprovado", credito_estimado=flag)]
        _, m2 = mercado(30, events=ev2)
        s2 = Sim(m2, strat(["A"]), relaxed(aporte=1000.0))
        prefill(s2, {"A": 100})
        s2.run()
        assert abs(s2.caixa_estimado()["creditos_estimados"] - esperado) < TOL


@test
def transferencia_para_a_reserva():
    """Sem compras (lista vazia). K_op = 100 estimado + aporte 1000; W = 1000 em ações + 1100; T = min(15% x 1000,
    10% x 2100 - 0) = 150. A reserva leva 150 x 100/1100 = 13,6364 de caixa estimado; K_op fica com 86,3636."""
    days = bdays(date(2024, 1, 2), 30)
    ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 1.0, "status": "estimado"}]
    _, m = mercado(30, events=ev)
    s = Sim(m, strat([]), relaxed(aporte=1000.0, reserve_mode="trigger"))
    prefill(s, {"A": 100})
    s.run()
    assert abs(s.K["res"] - 150.0) < TOL and abs(s.K["op"] - 950.0) < TOL
    assert abs(s.Kest["res"] - 150.0 * 100.0 / 1100.0) < TOL, s.Kest
    assert abs(s.Kest["op"] - (100.0 - 150.0 * 100.0 / 1100.0)) < TOL
    assert abs(sum(s.Kest.values()) - 100.0) < TOL                     # transferência conserva o total estimado


@test
def liberacao_para_k_lib_e_compra_extra():
    """K_res = 1000, dos quais 400 de origem estimada. Queda de 20% no 2º fim de mês: episódio, libera 20% de k0 =
    200 para K_lib, levando 400 x 200/1000 = 80 estimados. Compra extra de 19 ações a 10 (gasto 190,285) leva
    80 x 190,285/200 = 76,114 do caixa estimado; K_lib estimado fica 3,886."""
    days = bdays(date(2024, 1, 2), 50)
    _, m = mercado(50, ibov=lambda ds: {d: (100.0 if i <= 21 else 80.0) for i, d in enumerate(ds)})
    s = Sim(m, strat(["A"]), relaxed(aporte=0.0, reserve_mode="trigger"))
    s.K["res"] = 1000.0
    s.Kest["res"] = 400.0
    s.run()
    gasto = spend(19, 10.0)
    assert [(f[3], f[5]) for f in s.fills] == [(19, "lib")], s.fills
    r = s.caixa_estimado()
    assert abs(r["extras"] - gasto) < TOL and abs(r["extras_caixa_estimado"] - 80.0 * gasto / 200.0) < TOL, r
    assert abs(r["extras_frac"] - 0.4) < TOL and r["ordinarias"] == 0.0
    assert abs(s.Kest["lib"] - (80.0 - 80.0 * gasto / 200.0)) < TOL
    assert abs(s.Kest["res"] - 320.0) < TOL and abs(s.K["res"] - 800.0) < TOL


@test
def cdi_mantem_as_fracoes():
    """K_op = 1000 não estimado + 250 estimados creditados no pregão 5; CDI de 0,1% ao dia, 12 pregões. Desde a rc6
    (R2), o saldo de d−1 rende a taxa de d−1 antes dos créditos de d: K_op = 1000 x 1,001^11 + 250 x 1,001^6 e o
    estimado = 250 x 1,001^6; a fração 250 / (1000 x 1,001^5 + 250) não muda com o CDI depois do crédito."""
    days = bdays(date(2024, 1, 2), 12)
    ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 2.5, "status": "estimado"}]
    _, m = mercado(12, cdi=lambda ds: {d: 0.001 for d in ds}, events=ev)
    s = Sim(m, strat([]), relaxed(aporte=0.0))
    prefill(s, {"A": 100})
    s.K["op"] = 1000.0
    s.run()
    assert abs(s.K["op"] - (1000.0 * 1.001 ** 11 + 250.0 * 1.001 ** 6)) < 1e-6
    assert abs(s.Kest["op"] - 250.0 * 1.001 ** 6) < 1e-9
    assert abs(s.Kest["op"] / s.K["op"] - 250.0 / (1000.0 * 1.001 ** 5 + 250.0)) < 1e-12


@test
def drec_estimado_e_fracao_em_W():
    """Entre a data-ex e o pagamento, o provento estimado fica em D^rec estimado: 100 ações x 1,0 = 100 de um W de
    1000 + 100 -> 1/11; depois do pagamento, em K_op estimado (mesma fração). Máximo = 1/11."""
    days = bdays(date(2024, 1, 2), 10)
    ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 1.0, "status": "estimado"}]
    _, m = mercado(10, events=ev)
    s = Sim(m, strat([]), relaxed(aporte=0.0))
    prefill(s, {"A": 100})
    s.run()
    r = s.caixa_estimado()
    assert abs(r["frac_W_max"] - 100.0 / 1100.0) < TOL, r
    assert abs(r["frac_W_media"] - (8 * 100.0 / 1100.0) / 10) < TOL     # 8 dos 10 pregões com o provento
    assert r["drec_estimado"] == 0.0


@test
def cenario_50_e_bloqueado():
    """event_scenario '50': estimado a 50% (base e pess inalterados); evento bloqueado pela trava não credita nada,
    mas marca o mês-posição como afetado."""
    days = bdays(date(2024, 1, 2), 30)
    for scen, esperado in (("base", 100.0), ("50", 50.0), ("pess", 0.0)):
        ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 1.0, "status": "estimado"}]
        _, m = mercado(30, events=ev)
        s = Sim(m, strat([]), relaxed(aporte=0.0, event_scenario=scen))
        prefill(s, {"A": 100})
        s.run()
        assert abs(s.K["op"] - esperado) < TOL, (scen, s.K)
    ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 0.0, "status": "estimado",
           "bloqueado": True, "credito_estimado": True}]
    _, m = mercado(30, events=ev)
    s = Sim(m, strat([]), relaxed(aporte=0.0))
    prefill(s, {"A": 100})
    s.run()
    assert s.K["op"] == 0.0 and not s.drec and s.pm["afetados"] == 1 and s.exposure_estimated() == 1.0


def _estado(s):
    return (s.log, s.fills, s.sent, s.canceled, dict(s.K), dict(s.qty), dict(s.basis), dict(s.tax), s.episodes,
            s.imputed, [x[:4] for x in s.drec], s.flags, s.pm)


def propriedades(seeds=range(40)):
    """Mesma simulação com e sem rastreio; 0 <= estimado <= saldo em todas as contas, todo pregão."""
    falhas, n = [], 0
    for seed in seeds:
        for mode in ("none", "calendar", "trigger"):
            for pause, ev, ex in ((0, "base", "base"), (12, "pess", "pess"), (0, "50", "otim")):
                saidas = []
                for rastreio in (True, False):
                    m, st, sector, extra = tp.scenario(seed)
                    rnd = random.Random(seed * 7 + 1)
                    for e in m.events:                      # data-limite em parte dos comprovados
                        if e["kind"] in ("div", "jcp") and e.get("status") == "comprovado" and rnd.random() < 0.3:
                            e["credito_estimado"] = True
                    s = Sim(m, st, Params(reserve_mode=mode, aporte_pause_months=pause, event_scenario=ev,
                                          exit_scenario=ex, aporte=extra["aporte"], rastreio_caixa=rastreio),
                            sector=sector)
                    s.K["res"] = extra["res0"] if mode != "none" else 0.0
                    viol = []
                    orig = s._day

                    def spy(idx, d, s=s, orig=orig, viol=viol):
                        orig(idx, d)
                        for k in s.K:
                            if s.Kest[k] < -1e-9 or s.Kest[k] > max(s.K[k], 0.0) + 1e-6 * max(1.0, abs(s.K[k])):
                                viol.append((d, k, s.Kest[k], s.K[k]))
                        de = s.drec_estimado()
                        if de < -1e-9 or de > sum(x[2] for x in s.drec) + 1e-6:
                            viol.append((d, "drec", de))
                    s._day = spy
                    s.run()
                    saidas.append(_estado(s))
                    if rastreio:
                        r = s.caixa_estimado()
                        if viol:
                            falhas.append((seed, mode, ev, "saldo estimado fora de [0, saldo]", viol[:2]))
                        if not (0.0 <= r["compras_caixa_estimado_frac"] <= 1.0 + 1e-9 and 0.0 <= r["frac_W_max"]
                                and r["compras_caixa_estimado"] <= r["compras"] + 1e-6):
                            falhas.append((seed, mode, ev, "resumo fora do domínio", r))
                n += 1
                if saidas[0] != saidas[1]:
                    falhas.append((seed, mode, ev, "saída muda com o rastreio"))
    return n, falhas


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
    n, falhas = propriedades()
    for f in falhas[:10]:
        print("FALHA", f)
    print("%d pares de simulações (rastreio ligado/desligado), %d com falha" % (n, len(falhas)))
    sys.exit(0 if ok == len(TESTS) and not falhas else 1)
