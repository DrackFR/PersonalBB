"""Simulador da v3.0-rc3: contas, reserva e episódios, ordens com conta de origem, execução com suspensão,
eventos (comprovados, estimados, imputados), saídas da bolsa, limites mensais e IR. Só biblioteca padrão.

Seções da especificação: 3.1 (execução), 3.5–3.6 (eventos e saídas), 9 (contas, limites, compras), 10 (vendas),
11 (IR), 14.4 (exposição a eventos estimados) e 14.8 (estresse pessoal). Os sinais (lista, notas, filtros) vêm de
uma estratégia externa: strategy(dia, sim) -> dict (ver o docstring de run).
"""
import bisect
import math
from dataclasses import dataclass, field
from datetime import timedelta


@dataclass
class Params:
    aporte: float = 1000.0
    rho: float = 0.15
    res_target: float = 0.10
    tiers: tuple = ((0.15, 0.20), (0.25, 0.25), (0.35, 0.25), (0.45, 0.30))   # o 1º limiar é o início do episódio
    reserve_mode: str = "trigger"          # none (A) | calendar (B) | trigger (C)
    peak_mode: str = "month"               # month: pico e queda pelos fechamentos de fim de mês; daily: sensibilidade
    cost: float = 0.0015
    min_order: float = 100.0
    max_ord: int = 5
    max_ext: int = 5
    exec_window: int = 10
    buy_limit: float = 0.10
    band: float = 0.15
    sec_limit: float = 0.30
    sec_band: float = 0.40
    crisis_mult: float = 1.5
    leftover_mult: float = 1.5
    v_min: float = 0.20
    jcp_tax: float = 0.15
    cgt: float = 0.15
    exempt: float = 20000.0
    review_months: tuple = (4, 5, 8, 11)
    exit_scenario: str = "base"            # base | pess | otim (seção 3.6)
    event_scenario: str = "base"           # base | 50: valores estimados a 50% | pess: estimados sem crédito (seção 3.5)
    imput_window: int = 90
    aporte_pause_months: int = 0           # 12 no cenário de estresse pessoal (seção 14.8)
    rastreio_caixa: bool = True            # rc6: proveniência do caixa estimado (só mede; não muda nenhum número)


# motivo de saída -> fração do último preço em (base, pessimista, otimista), seção 3.6.
# Com termos documentados, vale o valor documentado em todos os cenários.
EXIT = {"voluntario": (1.0, 0.8, 1.0), "incorporacao": (1.0, 0.8, 1.0), "migracao": (1.0, 0.8, 1.0),
        "falencia": (0.0, 0.0, 0.25), "liquidacao": (0.0, 0.0, 0.25), "extincao": (0.0, 0.0, 0.25),
        "oficio": (0.0, 0.0, 0.25), "outros": (1.0, 0.5, 1.0)}
SCEN = {"base": 0, "pess": 1, "otim": 2}
# eventos na mesma data: proventos por ação antes do evento, depois espécie, quantidade e troca de código
PRIO = {"div": 0, "jcp": 0, "rights": 0, "inkind": 1, "split": 2, "split_unknown": 2, "convert": 3,
        "merger_shares": 3}
QTY_KINDS = ("split", "split_unknown", "inkind", "convert", "merger_shares")


def default_month_ends(days):
    """Último pregão de cada mês. O último dia dos dados só conta se não restar dia útil no mês dele."""
    out = set()
    for a, b in zip(days, days[1:] + [None]):
        if b is not None:
            if (a.year, a.month) != (b.year, b.month):
                out.add(a)
            continue
        d, rest = a + timedelta(days=1), False
        while d.month == a.month:
            if d.weekday() < 5:
                rest = True
                break
            d += timedelta(days=1)
        if not rest:
            out.add(a)
    return out


@dataclass
class Market:
    days: list                              # pregões ordenados (datetime.date)
    close: dict                             # ticker -> {dia: preço cru}; dia ausente = sem negócio
    ibov: dict                              # dia -> nível do índice
    cdi: dict = field(default_factory=dict)     # dia -> taxa diária do SGS 12 (vale de d para o pregão seguinte)
    events: list = field(default_factory=list)  # dicts (kind, ticker, ex/pay, amount/factor/ratio, status, ...)
    delist: dict = field(default_factory=dict)  # ticker -> (data do cancelamento do registro, motivo, valor documentado ou None)
    month_ends: set = None                  # None: último pregão de cada mês pelo calendário (default_month_ends)


@dataclass
class Order:
    ticker: str
    side: str            # buy | sell
    origin: str          # op | lib  (compras); vendas creditam op
    budget: float = 0.0  # compras são ordens por valor: a quantidade sai do preço de execução
    qty: int = 0
    created: int = 0     # índice do pregão de criação
    reason: str = ""


class Sim:
    def __init__(self, market, strategy, params=None, sector=None):
        self.m, self.strategy, self.p = market, strategy, params or Params()
        self.sector = sector or {}
        self.days = list(market.days)
        self.qty, self.basis = {}, {}
        self.cumf = {}                       # fator acumulado de desdobramentos (quantidades comparáveis)
        self.qhist = {}                      # ticker -> [(dia, quantidade, fator acumulado)]
        self.K = {"op": 0.0, "res": 0.0, "lib": 0.0}
        self.drec = []                       # [ticker, pagamento, valor líquido, status, crédito estimado]
        self.merger_cash = []                # incorporações mistas: (data-ex, ticker, dinheiro, custo alienado)
        self.orders = []
        self.last = {}
        self.L = set()
        self.no_buy = set()                  # evento de quantidade não reconciliado: sem compras (seção 3.5)
        self.dead = set()                    # saíram da bolsa ou foram incorporadas
        self.pending_inkind = []             # espécie entregue antes de o papel recebido ter preço
        self.ep = {"active": False, "peak": None, "k0": 0.0, "done": set()}
        self.episodes = []
        self.pmax = None
        self.pause_left = 0
        self.injected = 0.0
        self.tax = {"sales": 0.0, "gain": 0.0, "carry": 0.0, "paid": 0.0}
        self.flags = {"nao_validada": [], "estimados": 0, "imputados": 0, "violacoes": [], "caixa_negativo": [],
                      "datas_deslocadas": 0}
        self.pm = {"total": 0, "afetados": 0}   # meses-posição (seção 14.4)
        self.est_month, self.est_qty = set(), set()
        self.log, self.fills, self.sent, self.canceled, self.imputed = [], [], [], [], []
        # rc6: parte de cada conta de caixa vinda de créditos estimados (valor estimado ou pagamento na data-limite),
        # atribuída pro rata (caixa é fungível); só medição, nenhum número do motor depende disso
        self.Kest = {"op": 0.0, "res": 0.0, "lib": 0.0}
        self.prov = {"cred_est": 0.0, "cred_prov": 0.0, "compras": {"op": 0.0, "lib": 0.0},
                     "compras_est": {"op": 0.0, "lib": 0.0}, "frac_max": 0.0, "frac_soma": 0.0, "frac_n": 0,
                     "frac_data_max": None}
        self.month_ends = set(market.month_ends) if market.month_ends is not None else default_month_ends(self.days)
        self.t0 = min(self.month_ends) if self.month_ends else None
        self.ev_ex, self.ev_pay = {}, {}
        for e in market.events:
            key = "pay" if e["kind"] == "div_imputed" else "ex"
            s = self._session(e[key])
            if s is None:
                continue                                     # depois do fim dos dados
            if s != e[key]:
                self.flags["datas_deslocadas"] += 1          # data sem pregão: primeiro pregão seguinte, marcado
            (self.ev_pay if key == "pay" else self.ev_ex).setdefault(s, []).append(e)
        for lst in self.ev_ex.values():
            lst.sort(key=lambda e: PRIO.get(e["kind"], 9))
        self.delist_on = {}
        for t, (dt, motivo, doc) in market.delist.items():
            s = self._session(dt)
            if s is not None:
                self.delist_on.setdefault(s, []).append((t, motivo, doc))

    def _session(self, d):
        i = bisect.bisect_left(self.days, d)
        return self.days[i] if i < len(self.days) else None

    # ------------------------------------------------------------------ valores
    def price(self, t):
        return self.last.get(t)

    def holdings_value(self):
        return {t: q * self.last[t] for t, q in self.qty.items() if q > 0 and self.last.get(t)}

    def W(self):
        return sum(self.holdings_value().values()) + sum(self.K.values()) + sum(x[2] for x in self.drec)

    def W_lim(self):
        return self.W() - self.K["res"]

    def _sec(self, t):
        s = self.sector.get(t)
        return s if s is not None else ("?", t)       # sem setor conhecido: setor próprio, não agrega

    def sector_sums(self, H):
        s = {}
        for t, v in H.items():
            k = self._sec(t)
            s[k] = s.get(k, 0.0) + v
        return s

    def suspended_at_end(self):
        """Posições sem negócio nos últimos exec_window pregões dos dados (seção 3.6)."""
        tail = self.days[-self.p.exec_window:]
        return {t for t, q in self.qty.items() if q > 0 and not any(d in self.m.close.get(t, {}) for d in tail)}

    def final_W(self, frac_suspended=1.0):
        """Patrimônio final com as posições suspensas avaliadas a 0%, 50% ou 100% do último preço."""
        W = self.W()
        for t in self.suspended_at_end():
            W -= (1 - frac_suspended) * self.qty[t] * self.last[t]
        return W

    def exposure_estimated(self):
        """Fração dos meses-posição afetados por eventos estimados (seção 14.4)."""
        return self.pm["afetados"] / self.pm["total"] if self.pm["total"] else 0.0

    # ------------------------------------------------------------------ proveniência do caixa (rc6)
    def _est_debito(self, acc, amt):
        """Parte estimada de um débito de amt na conta acc, pro rata ao saldo antes do débito (chamar ANTES de
        debitar). Tira essa parte de Kest[acc] e a devolve (para uma transferência levar ao destino)."""
        if not self.p.rastreio_caixa or amt <= 0:
            return 0.0
        k, e = self.K[acc], self.Kest[acc]
        if e <= 0:
            return 0.0
        part = e if (k <= 0 or amt >= k) else e * amt / k
        self.Kest[acc] = e - part
        return part

    def _est_transfere(self, src, dst, amt):
        """Transferência entre contas (chamar ANTES de mexer em K): a parte estimada vai junto."""
        part = self._est_debito(src, amt)
        if self.p.rastreio_caixa:
            self.Kest[dst] += part

    def _est_credito(self, v, est, provento=True):
        if not self.p.rastreio_caixa:
            return
        if provento:
            self.prov["cred_prov"] += v
        if est:
            self.Kest["op"] += v
            self.prov["cred_est"] += v

    def drec_estimado(self):
        return sum(x[2] for x in self.drec if len(x) > 4 and x[4])

    def _est_medida(self, d):
        W = self.W()
        if W <= 0:
            return
        f = (sum(self.Kest.values()) + self.drec_estimado()) / W
        pv = self.prov
        pv["frac_soma"] += f
        pv["frac_n"] += 1
        if f > pv["frac_max"]:
            pv["frac_max"], pv["frac_data_max"] = f, d

    def caixa_estimado(self):
        """Resumo da proveniência do caixa estimado (rc6): créditos estimados (valor estimado ou pagamento na
        data-limite), razão para aportes e para todos os proventos creditados, compras executadas financiadas por caixa
        estimado (soma e % das compras, ordinárias e extras) e fração máxima e média de (caixa estimado + D^rec
        estimado) em W, medida no fim de cada pregão."""
        pv = self.prov
        tot = pv["compras"]["op"] + pv["compras"]["lib"]
        est = pv["compras_est"]["op"] + pv["compras_est"]["lib"]
        div = lambda a, b: a / b if b else 0.0
        return {"creditos_estimados": pv["cred_est"], "aportes": self.injected,
                "creditos_estimados_sobre_aportes": div(pv["cred_est"], self.injected),
                "creditos_proventos": pv["cred_prov"],
                "creditos_estimados_sobre_proventos": div(pv["cred_est"], pv["cred_prov"]),
                "compras": tot, "compras_caixa_estimado": est, "compras_caixa_estimado_frac": div(est, tot),
                "ordinarias": pv["compras"]["op"], "ordinarias_caixa_estimado": pv["compras_est"]["op"],
                "ordinarias_frac": div(pv["compras_est"]["op"], pv["compras"]["op"]),
                "extras": pv["compras"]["lib"], "extras_caixa_estimado": pv["compras_est"]["lib"],
                "extras_frac": div(pv["compras_est"]["lib"], pv["compras"]["lib"]),
                "frac_W_max": pv["frac_max"], "frac_W_max_data": pv["frac_data_max"],
                "frac_W_media": div(pv["frac_soma"], pv["frac_n"]),
                "saldo_estimado": dict(self.Kest), "drec_estimado": self.drec_estimado()}

    def _setq(self, t, q, d):
        self.qty[t] = q
        self.qhist.setdefault(t, []).append((d, q, self.cumf.get(t, 1.0)))
        if q <= 0:
            self.est_qty.discard(t)

    def _min_qty(self, t, start, end):
        """Menor quantidade mantida em [start, end), em ações da data de pagamento (ajustada por desdobramentos)."""
        f_end = self.cumf.get(t, 1.0)
        h = self.qhist.get(t, [])
        q0 = 0.0
        for dd, q, f in h:
            if dd < start:
                q0 = q * f_end / f
        m = q0
        for dd, q, f in h:
            if start <= dd < end:
                m = min(m, q * f_end / f)
        return math.floor(m + 1e-9)

    def _mark_estimated(self, t, e):
        if e.get("status") == "estimado" or e["kind"] in ("div_imputed", "split_unknown"):
            self.flags["estimados"] += 1
            self.est_month.add(t)
            if e["kind"] in QTY_KINDS:
                self.est_qty.add(t)

    def _realize(self, proceeds, basis_part, est=False):
        """Alienação fora de ordem (frações, direitos): entra no IR do mês."""
        self._est_credito(proceeds, est, provento=False)
        self.K["op"] += proceeds
        self.tax["sales"] += proceeds
        self.tax["gain"] += proceeds - basis_part

    # ------------------------------------------------------------------ dia
    def run(self):
        """Signals esperados da estratégia (dict): L (set, lista proposta; usada no início e nas revisões trimestrais),
        elim, j2b, G, info_ok, stress_ok (sets), V, C, MS, mu (dicts), weights (dict opcional; padrão = pesos iguais)."""
        for idx, d in enumerate(self.days):
            self._day(idx, d)
            if d in self.month_ends:
                self._month_end(idx, d)
        return self

    def _day(self, idx, d):
        for t, series in self.m.close.items():
            if d in series:
                self.last[t] = series[d]
        # R2 (rc6): o saldo de d−1 rende a taxa de d−1 ANTES dos créditos de d (seção 9.1: D^rec não rende)
        r = self.m.cdi.get(self.days[idx - 1], 0.0) if idx > 0 else 0.0
        for k in self.K:
            self.K[k] *= 1 + r
            if self.p.rastreio_caixa:
                self.Kest[k] *= 1 + r                        # o CDI mantém as frações
        self._settle_pending_inkind(idx, d)
        self._events(idx, d)
        self._payments(d)
        self._execute(idx, d)
        self._delistings(d)
        lvl = self.m.ibov.get(d)
        if self.p.peak_mode == "daily" and lvl is not None and self.t0 is not None and d >= self.t0:
            self.pmax = lvl if self.pmax is None else max(self.pmax, lvl)
        for k, v in self.K.items():
            if v < -1e-6:
                self.flags["caixa_negativo"].append((d, k, v))
        if self.p.rastreio_caixa:
            self._est_medida(d)

    def _events(self, idx, d):
        for e in self.ev_ex.get(d, []):
            t, q, kind = e["ticker"], self.qty.get(e["ticker"], 0), e["kind"]
            if q > 0:
                self._mark_estimated(t, e)
            if kind == "split":
                f = e["factor"]
                self.cumf[t] = self.cumf.get(t, 1.0) * f
                if q > 0:
                    new = q * f
                    whole = math.floor(new + 1e-9)
                    px = self.m.close.get(t, {}).get(d) or (self.last[t] / f if self.last.get(t) else None)
                    b = self.basis.get(t, 0.0)
                    self._setq(t, whole, d)
                    if new - whole > 1e-9 and px:                # leilão de frações: alienação com custo proporcional
                        bf = b * (new - whole) / new
                        self.basis[t] = b - bf
                        self._realize((new - whole) * px, bf)
                    for o in self.orders:
                        if o.ticker == t and o.side == "sell":
                            o.qty = math.floor(o.qty * f + 1e-9)
                if d not in self.m.close.get(t, {}) and self.last.get(t):
                    self.last[t] = self.last[t] / f
            elif kind == "split_unknown":
                self.no_buy.add(t)                                   # a empresa não recebe compras
                for o in [o for o in self.orders if o.ticker == t and o.side == "buy"]:
                    self.orders.remove(o)
                    self.canceled.append((d, t, o.origin, o.budget, "evento_nao_reconciliado"))
                if q > 0:
                    self.flags["nao_validada"].append((d, t))
            elif kind in ("div", "jcp"):
                if q > 0 and not (e.get("status") == "estimado" and self.p.event_scenario == "pess") \
                        and not e.get("bloqueado"):
                    net = e["amount"] * (1 - self.p.jcp_tax if kind == "jcp" else 1.0)
                    if e.get("status") == "estimado" and self.p.event_scenario == "50":
                        net *= 0.5                                   # cenário intermediário: estimados a 50%
                    est = e.get("credito_estimado", e.get("status") == "estimado")
                    self.drec.append([t, e["pay"], q * net, e.get("status", "comprovado"), bool(est)])
            elif kind == "rights":                                   # direitos vendidos; custo zero
                if q > 0:
                    v = 0.0 if (e.get("status") == "estimado" and self.p.event_scenario == "pess") else e["value"]
                    if v > 0:
                        self._realize(q * e["ratio"] * v, 0.0, est=e.get("status") == "estimado")
            elif kind == "inkind":
                if q > 0:
                    item = {"t": t, "to": e["to_ticker"], "q": q, "exact": q * e["ratio"],
                            "pt": self.m.close.get(t, {}).get(d) or self.last.get(t), "d": d}
                    item["rq"] = math.floor(item["exact"] + 1e-9)
                    to = item["to"]
                    if e.get("status") == "estimado":
                        self.est_qty.add(to)
                    if item["rq"] > 0:
                        self._setq(to, self.qty.get(to, 0) + item["rq"], d)
                        if to not in self.L:                         # vende só as recebidas
                            self._sell(to, item["rq"], idx, "em_especie", add=True)
                    pto = self.m.close.get(to, {}).get(d) or self.last.get(to) or e.get("ref_price")
                    if pto:
                        self._inkind_basis(item, pto)
                    else:
                        self.pending_inkind.append(item)             # custo repartido no primeiro preço
            elif kind in ("convert", "merger_shares"):
                to, ratio = e["to_ticker"], e.get("ratio", 1.0)
                if q > 0:
                    exact = q * ratio
                    rq = math.floor(exact + 1e-9)
                    b = self.basis.get(t, 0.0)
                    pto = self.m.close.get(to, {}).get(d) or self.last.get(to) or \
                        (self.last[t] / ratio if self.last.get(t) else None)
                    self._setq(t, 0, d)
                    self.basis[t] = 0.0
                    cv = q * (e.get("cash") or 0.0) if kind == "merger_shares" else 0.0
                    if cv > 0:
                        # incorporação mista (seções 3.5, 3.6 e 11): a parte em ações não é alienação (o custo passa às
                        # ações recebidas); a parte em dinheiro é alienação com custo proporcional aos valores na
                        # data-ex, no IR do mês do evento; o caixa entra em D^rec e vai a K_op na data documentada
                        sv = exact * pto if pto else 0.0
                        b_cash = b * cv / (cv + sv)
                        b -= b_cash
                        self.tax["sales"] += cv
                        self.tax["gain"] += cv - b_cash
                        self.drec.append([t, e.get("cash_pay") or d, cv, e.get("cash_status") or e.get("status", "comprovado"),
                                          (e.get("cash_status") or e.get("status")) == "estimado"])
                        self.merger_cash.append((d, t, cv, b_cash))
                    bf = b * (exact - rq) / exact if exact > 0 else 0.0
                    self.cumf.setdefault(to, 1.0)
                    self._setq(to, self.qty.get(to, 0) + rq, d)
                    self.basis[to] = self.basis.get(to, 0.0) + b - bf  # troca de ações não é alienação
                    if pto:
                        self.last.setdefault(to, pto)
                        if exact - rq > 1e-9:
                            self._realize((exact - rq) * pto, bf)
                    if e.get("status") == "estimado":
                        self.est_qty.add(to)
                    for o in self.orders:
                        if o.ticker == t and o.side == "sell":
                            o.ticker, o.qty = to, math.floor(o.qty * ratio + 1e-9)
                for o in [o for o in self.orders if o.ticker == t and o.side == "buy"]:
                    self.orders.remove(o)
                    self.canceled.append((d, t, o.origin, o.budget, kind))
                if kind == "convert":
                    if t in self.L:
                        self.L.discard(t)
                        self.L.add(to)
                    self.dead.add(t)
                else:
                    self.dead.add(t)
                    self.L.discard(t)
                    if q > 0 and to not in self.L:
                        self._sell(to, math.floor(q * ratio + 1e-9), idx, "incorporacao", add=True)

    def _inkind_basis(self, item, pto):
        t, to, exact, rq = item["t"], item["to"], item["exact"], item["rq"]
        b = self.basis.get(t, 0.0)
        vr, vo = exact * pto, item["q"] * (item["pt"] or 0.0)
        b_to = b * vr / (vr + vo) if vr + vo > 0 else 0.0     # custo total conservado
        bf = b_to * (exact - rq) / exact if exact > 0 else 0.0
        self.basis[t] = b - b_to
        self.basis[to] = self.basis.get(to, 0.0) + b_to - bf
        self.last.setdefault(to, pto)
        if exact - rq > 1e-9:
            self._realize((exact - rq) * pto, bf)              # frações em dinheiro, mesmo abaixo de 1 ação

    def _settle_pending_inkind(self, idx, d):
        keep = []
        for item in self.pending_inkind:
            px = self.m.close.get(item["to"], {}).get(d)
            if px:
                self._inkind_basis(item, px)
            else:
                keep.append(item)
        self.pending_inkind = keep

    def _payments(self, d):
        keep = []
        for x in self.drec:
            if x[1] <= d:
                self._est_credito(x[2], len(x) > 4 and x[4])
                self.K["op"] += x[2]
            else:
                keep.append(x)
        self.drec = keep
        for e in self.ev_pay.get(d, []):                    # dividendo sem data-ex comprovada: imputação
            t = e["ticker"]
            q = self._min_qty(t, e["pay"] - timedelta(days=self.p.imput_window), e["pay"])
            if q > 0:
                self._mark_estimated(t, e)
                self.flags["imputados"] += 1
                if self.p.event_scenario == "pess":
                    continue                                 # cenário sem o crédito
                net = e["amount"] * (1 - self.p.jcp_tax if e.get("jcp") else 1.0)
                if self.p.event_scenario == "50":
                    net *= 0.5                               # cenário intermediário: imputados a 50%
                self._est_credito(q * net, True)             # valor e data inferidos
                self.K["op"] += q * net
                self.imputed.append((d, t, q, q * net))

    def _execute(self, idx, d):
        c = self.p.cost
        keep = []
        for o in self.orders:
            if o.created >= idx:
                keep.append(o)
                continue
            px = self.m.close.get(o.ticker, {}).get(d)
            if px is None:
                if o.side == "buy" and idx - o.created >= self.p.exec_window:
                    self.canceled.append((d, o.ticker, o.origin, o.budget, "sem_negocio"))
                    continue                                 # nada foi debitado: o dinheiro fica na origem
                keep.append(o)
                continue
            if o.side == "buy":
                budget = min(o.budget, max(0.0, self.K[o.origin]))
                q = math.floor(budget / (px * (1 + c)))
                if q <= 0:
                    self.canceled.append((d, o.ticker, o.origin, o.budget, "quantidade_zero"))
                    continue
                spend = q * px * (1 + c)
                if self.p.rastreio_caixa:
                    self.prov["compras"][o.origin] += spend
                    self.prov["compras_est"][o.origin] += self._est_debito(o.origin, spend)
                self.K[o.origin] -= spend
                self.cumf.setdefault(o.ticker, 1.0)
                self._setq(o.ticker, self.qty.get(o.ticker, 0) + q, d)
                self.basis[o.ticker] = self.basis.get(o.ticker, 0.0) + spend
                self.fills.append((d, o.ticker, "buy", q, px, o.origin))
            else:
                have = self.qty.get(o.ticker, 0)
                q = min(o.qty, have)
                if q <= 0:
                    continue
                proceeds = q * px * (1 - c)
                bps = self.basis.get(o.ticker, 0.0) / have
                self.K["op"] += proceeds
                self.tax["sales"] += q * px                  # isenção pelo valor bruto de alienação
                self.tax["gain"] += proceeds - bps * q
                self.basis[o.ticker] = self.basis.get(o.ticker, 0.0) - bps * q
                self._setq(o.ticker, have - q, d)
                self.fills.append((d, o.ticker, "sell", q, px, "op"))
        self.orders = keep

    def _delistings(self, d):
        for t, motivo, doc_value in self.delist_on.get(d, []):
            q = self.qty.get(t, 0)
            for o in [o for o in self.orders if o.ticker == t]:
                self.orders.remove(o)
                if o.side == "buy":
                    self.canceled.append((d, t, o.origin, o.budget, "saida_da_bolsa"))
            if q > 0:
                ref = self.last.get(t, 0.0)
                vps = doc_value if doc_value is not None else ref * EXIT.get(motivo, EXIT["outros"])[SCEN[self.p.exit_scenario]]
                proceeds = q * vps
                self.K["op"] += proceeds
                self.tax["sales"] += proceeds
                self.tax["gain"] += proceeds - self.basis.get(t, 0.0)
                self.basis[t] = 0.0
                self._setq(t, 0, d)
                self.fills.append((d, t, "saida", q, vps, motivo))
            self.L.discard(t)
            self.dead.add(t)

    # ------------------------------------------------------------------ ordens
    def _sell(self, t, q, idx, reason, add=False):
        q = int(q)
        if q <= 0:
            return
        for o in self.orders:
            if o.ticker == t and o.side == "sell":
                o.qty = o.qty + q if add else max(o.qty, q)
                return
        self.orders.append(Order(t, "sell", "op", qty=q, created=idx, reason=reason))

    def _send_buy(self, t, a, origin, idx, reason):
        """Ordem por valor. Só é enviada se a quantidade inteira estimada ao preço de t, com custo, vale ≥ mínimo."""
        px = self.last.get(t)
        if not px or a <= 0:
            return False
        if math.floor(a / (px * (1 + self.p.cost))) * px < self.p.min_order:
            return False
        self.orders.append(Order(t, "buy", origin, budget=a, created=idx, reason=reason))
        self.sent.append((self.days[idx], t, origin, a, reason))
        return True

    # ------------------------------------------------------------------ fim de mês
    def _month_end(self, idx, d):
        p = self.p
        first = not self.log
        # 1) aporte (zero nos meses de pausa do estresse pessoal) e IR das vendas executadas no mês
        paused = self.pause_left > 0
        C = 0.0 if paused else p.aporte
        if paused:
            self.pause_left -= 1
        self.K["op"] += C
        self.injected += C
        self._settle_tax()
        # 2) estado do episódio com IBOV_t, em todos os modos; só o modo com gatilhos mexe na reserva (seção 9.5)
        lvl = self.m.ibov.get(d)
        if p.peak_mode == "month" and lvl is not None:
            self.pmax = lvl if self.pmax is None else max(self.pmax, lvl)
        self._episodes(d)
        # 3) transferência para a reserva (sem recomposição nos meses de pausa)
        T = 0.0
        if (p.reserve_mode == "calendar" or (p.reserve_mode == "trigger" and not self.ep["active"])) and not paused:
            T = min(p.rho * C, max(0.0, p.res_target * self.W() - self.K["res"]))
        self._est_transfere("op", "res", T)
        self.K["res"] += T
        self.K["op"] -= T
        if p.reserve_mode == "calendar" and d.month in (3, 6, 9, 12):
            target = p.res_target * self.W()
            if self.K["res"] > target:
                self._est_transfere("res", "op", self.K["res"] - target)
                self.K["op"] += self.K["res"] - target
                self.K["res"] = target
            elif not paused:
                mv = min(max(0.0, self.K["op"]), target - self.K["res"])
                self._est_transfere("op", "res", mv)
                self.K["op"] -= mv
                self.K["res"] += mv
        # 4) sinais e vendas; a lista muda só no início e nas revisões trimestrais (seções 8 e 10)
        sig = self.strategy(d, self)
        review = d.month in p.review_months
        elim = set(sig.get("elim", set()))
        if (review or first) and sig.get("L") is not None:
            self.L = set(sig["L"])
        self.L -= elim
        self.L -= self.dead
        planned_sell = {}
        for o in self.orders:
            if o.side == "sell":
                planned_sell[o.ticker] = planned_sell.get(o.ticker, 0) + o.qty
        for t, q in list(self.qty.items()):
            if q <= 0:
                continue
            if t in elim:
                self._sell(t, q, idx, "eliminatorio")
                planned_sell[t] = q
            elif review and t not in self.L:
                self._sell(t, q, idx, "saiu_da_lista")
                planned_sell[t] = q
        self._mandatory_limits(idx, d, sig, planned_sell)
        # 5–11) compras ordinárias e extras
        planned = self._ordinary(idx, sig)
        self._extra(idx, sig, planned)
        # exposição a eventos estimados (meses-posição)
        for t, q in self.qty.items():
            if q > 0:
                self.pm["total"] += 1
                if t in self.est_month or t in self.est_qty:
                    self.pm["afetados"] += 1
        self.est_month = set()
        self.log.append({"date": d, "W": self.W(), "op": self.K["op"], "res": self.K["res"], "lib": self.K["lib"],
                         "drec": sum(x[2] for x in self.drec), "n": sum(1 for q in self.qty.values() if q > 0),
                         "episodio": self.ep["active"], "T": T, "C": C})

    def _settle_tax(self):
        """Prejuízo de qualquer mês é acumulado; ganho de mês isento não consome o prejuízo acumulado."""
        net = self.tax["gain"]
        if net < 0:
            self.tax["carry"] += -net
        elif self.tax["sales"] > self.p.exempt and net > 0:
            base = max(0.0, net - self.tax["carry"])
            self.tax["carry"] = max(0.0, self.tax["carry"] - net)
            due = self.p.cgt * base
            self._est_debito("op", due)
            self.K["op"] -= due
            self.tax["paid"] += due
        self.tax["sales"], self.tax["gain"] = 0.0, 0.0

    def _episodes(self, d):
        lvl = self.m.ibov.get(d)
        if lvl is None or self.pmax is None:
            return
        ep, p = self.ep, self.p
        trig = p.reserve_mode == "trigger"
        if ep["active"] and lvl >= ep["peak"]:
            if trig:
                if p.rastreio_caixa:
                    self.Kest["res"] += self.Kest["lib"]
                    self.Kest["lib"] = 0.0
                self.K["res"] += self.K["lib"]
                self.K["lib"] = 0.0
                excess = self.K["res"] - p.res_target * self.W()
                if excess > 0:
                    self._est_transfere("res", "op", excess)
                    self.K["res"] -= excess
                    self.K["op"] += excess
            self.ep = {"active": False, "peak": None, "k0": 0.0, "done": set()}
            return
        D = 1 - lvl / self.pmax
        if not ep["active"] and D >= p.tiers[0][0]:
            self.ep = ep = {"active": True, "peak": self.pmax, "k0": self.K["res"], "done": set()}
            self.episodes.append(d)
            if p.aporte_pause_months:
                self.pause_left = max(self.pause_left, p.aporte_pause_months)
        if ep["active"] and trig:
            Dp = 1 - lvl / ep["peak"]
            for k, (thr, frac) in enumerate(p.tiers):
                if Dp >= thr and k not in ep["done"]:
                    rel = min(frac * ep["k0"], self.K["res"])
                    self._est_transfere("res", "lib", rel)
                    self.K["res"] -= rel
                    self.K["lib"] += rel
                    ep["done"].add(k)

    def _mandatory_limits(self, idx, d, sig, planned_sell):
        """Violações medidas nas posições de t; a correção desconta as vendas já pedidas (seção 9.3)."""
        H = self.holdings_value()
        Wl = self.W_lim()
        if Wl <= 0:
            return
        for t, h in H.items():
            if h / Wl > self.p.band:
                self.flags["violacoes"].append((d, t, "empresa", h / Wl))
                need = math.ceil((h - self.p.buy_limit * Wl) / self.last[t] - 1e-9)
                q = min(self.qty[t], max(planned_sell.get(t, 0), need))
                planned_sell[t] = q
                self._sell(t, q, idx, "limite_empresa")
        C = sig.get("C", {})
        for s, tot in self.sector_sums(H).items():
            if isinstance(s, tuple) or tot / Wl <= self.p.sec_band:
                continue
            self.flags["violacoes"].append((d, s, "setor", tot / Wl))
            names = [t for t in H if self.sector.get(t) == s]
            need = sum((self.qty[t] - planned_sell.get(t, 0)) * self.last[t] for t in names) - self.p.sec_limit * Wl
            for t in sorted(names, key=lambda t: (C.get(t) if C.get(t) is not None else -1.0, t)):
                if need <= 0:
                    break
                avail = self.qty[t] - planned_sell.get(t, 0)
                if avail <= 0:
                    continue
                add = min(avail, math.ceil(need / self.last[t] - 1e-9))
                planned_sell[t] = planned_sell.get(t, 0) + add
                self._sell(t, planned_sell[t], idx, "limite_setor")
                need -= add * self.last[t]

    def _targets(self, sig):
        if not self.L:
            return {}
        w = sig.get("weights")
        if w:
            tot = sum(w.get(t, 0.0) for t in self.L)
            return {t: w.get(t, 0.0) / tot for t in self.L} if tot > 0 else {}
        return {t: 1.0 / len(self.L) for t in self.L}

    def _blocked(self, sig):
        return (set(sig.get("elim", set())) | set(sig.get("j2b", set())) | set(sig.get("G", set()))
                | self.no_buy | self.dead)

    def _ordinary(self, idx, sig):
        """Σg soma só as 5 maiores distâncias: o aporte vai para elas, até os tetos (seções 9.4 e 9.7)."""
        p, A = self.p, max(0.0, self.K["op"])
        H, Wl = self.holdings_value(), self.W_lim()
        S = self.sector_sums(H)
        tw = self._targets(sig)
        V = sig.get("V", {})
        blocked = self._blocked(sig)
        info = sig.get("info_ok")
        gaps = {}
        for t, w in tw.items():
            v = V.get(t)
            if t in blocked or v is None or v < p.v_min or (info is not None and t not in info) or not self.last.get(t):
                continue
            h = H.get(t, 0.0)
            if h >= p.buy_limit * Wl or S.get(self._sec(t), 0.0) >= p.sec_limit * Wl:
                continue
            g = min(max(0.0, w * Wl - h), p.buy_limit * Wl - h)
            if g > 0:
                gaps[t] = g
        room = {s: max(0.0, p.sec_limit * Wl - S.get(s, 0.0)) for s in {self._sec(t) for t in gaps}}
        for s in room:                                       # espaço do setor: redução proporcional, antes das 5
            ks = [t for t in gaps if self._sec(t) == s]
            tot = sum(gaps[t] for t in ks)
            if tot > room[s]:
                for t in ks:
                    gaps[t] *= room[s] / tot
        chosen = [t for t in sorted(gaps, key=lambda t: (-gaps[t], t)) if gaps[t] > 0][:p.max_ord]
        G = sum(gaps[t] for t in chosen)
        alloc = {}
        if G > 0:
            if G >= A:
                alloc = {t: A * gaps[t] / G for t in chosen}
            else:
                alloc = {t: gaps[t] for t in chosen}
                left = A - G
                cap = {t: max(0.0, min(p.buy_limit, p.leftover_mult * tw[t]) * Wl - H.get(t, 0.0) - alloc[t])
                       for t in chosen}
                sroom = {s: room[s] - sum(alloc[t] for t in chosen if self._sec(t) == s) for s in room}
                for _ in range(50):                          # sobra proporcional ao alvo, com tetos de empresa e setor
                    live = [t for t in chosen if cap[t] > 1e-9 and sroom[self._sec(t)] > 1e-9]
                    if left <= 1e-9 or not live:
                        break
                    wsum = sum(tw[t] for t in live)
                    step = {t: min(cap[t], left * tw[t] / wsum) for t in live}
                    for s in {self._sec(t) for t in live}:
                        tot = sum(v for t, v in step.items() if self._sec(t) == s)
                        if tot > sroom[s]:
                            for t in step:
                                if self._sec(t) == s:
                                    step[t] *= sroom[s] / tot
                    for t, v in step.items():
                        alloc[t] += v
                        cap[t] -= v
                        sroom[self._sec(t)] -= v
                    left -= sum(step.values())
        planned = {}
        for t, a in alloc.items():
            if self._send_buy(t, a, "op", idx, "ordinaria"):
                planned[t] = a
        return planned

    def _extra(self, idx, sig, planned):
        p, avail = self.p, max(0.0, self.K["lib"])
        if avail <= 0:
            return
        H, Wl = self.holdings_value(), self.W_lim()
        S = self.sector_sums(H)
        tw = self._targets(sig)
        MS, mu, V = sig.get("MS", {}), sig.get("mu", {}), sig.get("V", {})
        ok = set(sig.get("stress_ok", set()))
        blocked = self._blocked(sig)
        info = sig.get("info_ok")
        deficit = {}
        for t, w in tw.items():
            ms = MS.get(t)
            if t in blocked or t not in ok or ms is None or ms < mu.get(t, 0.20) or not self.last.get(t):
                continue
            if V.get(t) is None or (info is not None and t not in info):
                continue
            d_ = min(p.crisis_mult * w, p.buy_limit) * Wl - H.get(t, 0.0) - planned.get(t, 0.0)
            if d_ > 0:
                deficit[t] = d_
        for s in {self._sec(t) for t in deficit}:
            room = max(0.0, p.sec_limit * Wl - S.get(s, 0.0) - sum(v for t, v in planned.items() if self._sec(t) == s))
            ks = [t for t in deficit if self._sec(t) == s]
            tot = sum(deficit[t] for t in ks)
            if tot > room:
                for t in ks:
                    deficit[t] *= room / tot
        score = {t: deficit[t] * (1 + MS[t]) for t in deficit if deficit[t] > 0}
        chosen = sorted(score, key=lambda t: (-score[t], t))[:p.max_ext]
        budget = min(avail, sum(deficit[t] for t in chosen))
        alloc = {t: 0.0 for t in chosen}
        cap = {t: deficit[t] for t in chosen}
        left = budget
        for _ in range(50):                                  # proporcional ao escore, com teto no déficit
            live = [t for t in chosen if cap[t] > 1e-9]
            if left <= 1e-9 or not live:
                break
            ssum = sum(score[t] for t in live)
            step = {t: min(cap[t], left * score[t] / ssum) for t in live}
            for t, v in step.items():
                alloc[t] += v
                cap[t] -= v
            left -= sum(step.values())
        for t, a in alloc.items():
            self._send_buy(t, a, "lib", idx, "extra")
