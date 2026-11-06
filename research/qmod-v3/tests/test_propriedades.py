"""Propriedades da contabilidade da v3.0-rc3 em cenários aleatórios com sementes fixas.

Em cada simulação: nenhuma conta de caixa negativa; nenhuma quantidade negativa; o razão de caixa
(aportes − compras + vendas + saídas + caixa de eventos + proventos pagos, inclusive o dinheiro das incorporações
mistas + CDI − IR) fecha com a soma das contas;
K_lib só existe durante episódios do modo com gatilhos; K_res é zero sem reserva; a exposição a eventos estimados
fica entre 0 e 1. Os cenários misturam todos os tipos de evento, suspensões, saídas da bolsa, quedas do índice,
datas sem pregão e a pausa de aportes.
Rodar: python -I tests/test_propriedades.py
"""
import math
import os
import random
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from qmodv3.sim import EXIT, Market, Params, Sim  # noqa: E402


def bdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def scenario(seed):
    rnd = random.Random(seed)
    n = rnd.randint(300, 520)
    days = bdays(date(2024, 1, 2), n)
    tick = ["T%02d" % k for k in range(rnd.randint(5, 10))]
    sector = {t: rnd.choice(["S1", "S2", "S3", None]) for t in tick}
    close = {}
    for t in tick:
        px, ser, susp = rnd.uniform(5, 50), {}, set()
        if rnd.random() < 0.3:
            a = rnd.randrange(n)
            susp = set(days[a:a + rnd.randint(5, 60)])
        for d in days:
            px *= math.exp(rnd.gauss(0, 0.02))
            if d not in susp:
                ser[d] = round(px, 2)
        close[t] = ser
    lvl, ibov, crash = 100.0, {}, rnd.randrange(n // 3, n)
    for i, d in enumerate(days):
        lvl *= math.exp(rnd.gauss(-0.012 if crash <= i < crash + 40 else 0.0004, 0.012))
        ibov[d] = lvl
    cdi = {d: rnd.uniform(0.0002, 0.0005) for d in days}
    events, delist = [], {}
    for t in tick:
        for _ in range(rnd.randint(0, 4)):
            ex = days[rnd.randrange(30, n)] + timedelta(days=rnd.choice([0, 0, 0, 1, 2]))
            kind = rnd.choice(["div", "jcp", "split", "split_unknown", "div_imputed", "rights", "inkind"])
            status = rnd.choice(["comprovado", "estimado"])
            if kind in ("div", "jcp"):
                events.append({"kind": kind, "ticker": t, "ex": ex, "pay": ex + timedelta(days=rnd.randint(0, 60)),
                               "amount": rnd.uniform(0.05, 1.0), "status": status})
            elif kind == "split":
                f = rnd.choice([2.0, 0.5, 1.5, 3.0, 0.1])
                events.append({"kind": kind, "ticker": t, "ex": ex, "factor": f, "status": status})
                for d in close[t]:
                    if d >= ex:
                        close[t][d] = close[t][d] / f
            elif kind == "split_unknown":
                events.append({"kind": kind, "ticker": t, "ex": ex, "status": "estimado"})
            elif kind == "div_imputed":
                events.append({"kind": kind, "ticker": t, "pay": ex, "amount": rnd.uniform(0.05, 1.0)})
            elif kind == "rights":
                events.append({"kind": kind, "ticker": t, "ex": ex, "ratio": rnd.uniform(0.05, 0.5),
                               "value": rnd.uniform(0.0, 2.0), "status": status})
            else:
                events.append({"kind": kind, "ticker": t, "ex": ex, "to_ticker": rnd.choice([x for x in tick if x != t]),
                               "ratio": rnd.uniform(0.01, 1.0), "status": status})
        if rnd.random() < 0.2:
            cancel = days[rnd.randrange(60, n)]
            last = cancel - timedelta(days=rnd.randint(0, 40))
            close[t] = {d: p for d, p in close[t].items() if d <= last}
            delist[t] = (cancel, rnd.choice(sorted(EXIT)), rnd.choice([None, None, rnd.uniform(1, 30)]))
    if rnd.random() < 0.5:                                           # troca de código
        t = rnd.choice(tick)
        ex = days[rnd.randrange(30, n)]
        close[t + "N"] = {d: p for d, p in close[t].items() if d >= ex}
        close[t] = {d: p for d, p in close[t].items() if d < ex}
        sector[t + "N"] = sector[t]
        events.append({"kind": "convert", "ticker": t, "ex": ex, "to_ticker": t + "N", "ratio": 1.0})
    if rnd.random() < 0.5:                                           # incorporação por ações
        t, to = rnd.sample(tick, 2)
        ex = days[rnd.randrange(30, n)]
        close[t] = {d: p for d, p in close[t].items() if d < ex}
        ev = {"kind": "merger_shares", "ticker": t, "ex": ex, "to_ticker": to, "ratio": rnd.uniform(0.2, 2.0)}
        r2 = random.Random(seed * 7919 + 13)                         # gerador próprio: o resto do cenário não muda
        if r2.random() < 0.6:                                        # incorporação mista: dinheiro na data documentada
            ev.update(cash=r2.uniform(0.5, 20.0), cash_pay=ex + timedelta(days=r2.choice([0, 0, 3, 10, 45])),
                      cash_status=r2.choice(["comprovado", "estimado"]))
        events.append(ev)
    names = sorted(close)

    def strategy(d, sim):
        r = random.Random(seed * 1_000_003 + d.toordinal())
        L = {t for t in names if r.random() < 0.6}
        return {"L": L, "V": {t: r.choice([None, r.random()]) for t in names}, "C": {t: r.random() for t in names},
                "elim": {t for t in names if r.random() < 0.03}, "j2b": {t for t in names if r.random() < 0.03},
                "G": {t for t in names if r.random() < 0.03}, "info_ok": {t for t in names if r.random() < 0.95},
                "stress_ok": {t for t in names if r.random() < 0.8},
                "MS": {t: (None if r.random() < 0.15 else r.uniform(-0.1, 0.9)) for t in names},
                "mu": {t: 0.2 for t in names}}
    extra = {"aporte": rnd.choice([1000.0, 10000.0, 40000.0]), "res0": rnd.choice([0.0, 0.0, 50000.0])}
    return Market(days=days, close=close, ibov=ibov, cdi=cdi, events=events, delist=delist), strategy, sector, extra


class LedgerSim(Sim):
    """Mede, sem alterar a lógica, o caixa que entra por eventos, proventos e CDI."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.ev_cash = self.paid = self.cdi_int = 0.0
        self._kpay = 0.0

    def _events(self, idx, d):
        k0 = sum(self.K.values())
        super()._events(idx, d)
        self.ev_cash += sum(self.K.values()) - k0

    def _day(self, idx, d):
        self._k_dia = sum(self.K.values())                         # saldo no fim de d−1
        super()._day(idx, d)

    def _settle_pending_inkind(self, idx, d):
        k0 = sum(self.K.values())
        self.cdi_int += k0 - self._k_dia                           # rc6 (R2): o CDI rende antes dos créditos de d
        super()._settle_pending_inkind(idx, d)
        self.ev_cash += sum(self.K.values()) - k0

    def _payments(self, d):
        k0 = sum(self.K.values())
        super()._payments(d)
        self.paid += sum(self.K.values()) - k0
        self._kpay = sum(self.K.values())



def check(seed, mode, pause, ev, ex):
    m, st, sector, extra = scenario(seed)
    s = LedgerSim(m, st, Params(reserve_mode=mode, aporte_pause_months=pause, event_scenario=ev, exit_scenario=ex,
                                aporte=extra["aporte"]), sector=sector)
    res0 = extra["res0"] if mode != "none" else 0.0                # sem reserva (A), não há saldo de reserva
    s.K["res"] = res0
    s.injected = res0                                              # saldo inicial entra no razão como aporte
    s.run()
    c = s.p.cost
    buys = sum(q * px * (1 + c) for (_, _, side, q, px, _) in s.fills if side == "buy")
    sells = sum(q * px * (1 - c) for (_, _, side, q, px, _) in s.fills if side == "sell")
    exits = sum(q * px for (_, _, side, q, px, _) in s.fills if side == "saida")
    ledger = s.injected - buys + sells + exits + s.ev_cash + s.paid + s.cdi_int - s.tax["paid"]
    errs = []
    if abs(ledger - sum(s.K.values())) > 1e-6 * max(1.0, s.injected):
        errs.append("razão de caixa: %.6f vs %.6f" % (ledger, sum(s.K.values())))
    if s.flags["caixa_negativo"]:
        errs.append("caixa negativo %s" % (s.flags["caixa_negativo"][:2],))
    if any(q < 0 for q in s.qty.values()):
        errs.append("quantidade negativa")
    for r in s.log:
        if mode != "trigger" and r["lib"] != 0.0:
            errs.append("K_lib fora do modo com gatilhos")
            break
        if mode == "trigger" and not r["episodio"] and abs(r["lib"]) > 1e-9:
            errs.append("K_lib fora de episódio")
            break
        if mode == "none" and r["res"] != 0.0:
            errs.append("K_res sem reserva")
            break
    if not 0.0 <= s.exposure_estimated() <= 1.0 or not math.isfinite(s.W()):
        errs.append("métrica fora do domínio")
    return errs, s


if __name__ == "__main__":
    bad, runs = 0, 0
    cov = dict.fromkeys(["compras", "extras", "vendas", "saidas", "episodios", "violacoes", "ir_pago", "imputados",
                         "nao_validadas", "datas_deslocadas", "canceladas", "incorporacoes_mistas"], 0)
    for seed in range(60):
        for mode in ("none", "calendar", "trigger"):
            for pause, ev, ex in ((0, "base", "base"), (12, "pess", "pess")):
                errs, s = check(seed, mode, pause, ev, ex)
                runs += 1
                cov["compras"] += sum(1 for f in s.fills if f[2] == "buy")
                cov["extras"] += sum(1 for f in s.fills if f[2] == "buy" and f[5] == "lib")
                cov["vendas"] += sum(1 for f in s.fills if f[2] == "sell")
                cov["saidas"] += sum(1 for f in s.fills if f[2] == "saida")
                cov["episodios"] += len(s.episodes)
                cov["violacoes"] += len(s.flags["violacoes"])
                cov["ir_pago"] += s.tax["paid"] > 0
                cov["imputados"] += s.flags["imputados"]
                cov["nao_validadas"] += len(s.flags["nao_validada"])
                cov["datas_deslocadas"] += s.flags["datas_deslocadas"]
                cov["canceladas"] += len(s.canceled)
                cov["incorporacoes_mistas"] += len(s.merger_cash)
                if errs:
                    bad += 1
                    print("FALHA semente %d modo %s pausa %d: %s" % (seed, mode, pause, "; ".join(errs)))
    print("cobertura:", ", ".join("%s %d" % kv for kv in cov.items()))
    print("%d simulações, %d com falha" % (runs, bad))
    sys.exit(1 if bad else 0)
