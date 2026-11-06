"""Backtest point-in-time do modelo quantamental v2.1 (versão automatizável) e dos comparativos."""
import math, sys
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
import numpy as np
import pandas as pd

sys.path.insert(0, "/home/claude/bt/src")
import market as M
from qv2 import water_fill

START, END = pd.Timestamp("2018-06-29"), pd.Timestamp("2026-10-30")
HIST_START = pd.Timestamp("2013-06-28")
CHECKS = ["roe", "dividendos", "crescimento", "setor_centenario", "endividamento", "blue_chip",
          "independencia", "lideranca", "idade_empresa"]  # 9 automatizáveis (5 e 8 são manuais)


@dataclass(frozen=True)
class Cfg:
    name: str = "v2.1"
    rule: str = "v2"            # v2 | v1
    alpha: float = 0.7
    vmin: float = 0.30
    anchor: bool = False
    form: str = "add"           # add | mult
    use_v: bool = True          # False = só qualidade
    cap_emp: float = 0.25
    cap_set: float = 0.40
    folga: float = 0.50
    trim: float = 0.35
    cost: float = 0.001
    aporte: float = 1000.0
    roe_min: float = 0.10
    r_real: float = 0.06
    premio: float = 0.04


# ----------------------------------------------------------------------------------------- dados

class Data:
    def __init__(self):
        m = M.load("/home/claude/bt/data/personalbb.sqlite", "/home/claude/bt/data/cad_cia_aberta.csv")
        self.m = m
        close, fvol = m["close"], m["fvol"]
        # um ticker por empresa: maior volume financeiro médio, sem units quando há ON/PN
        self.tk = {}
        for cd, c in m["comp"].items():
            ts = [t for t in c["tickers"] if not t.endswith("11")] or c["tickers"]
            ts = [t for t in ts if close[t].loc[HIST_START:].notna().sum() > 60]
            if ts:
                self.tk[cd] = max(ts, key=lambda t: fvol[t].loc[HIST_START:].mean())
        self.comp = {cd: m["comp"][cd] for cd in self.tk}
        tks = [self.tk[cd] for cd in self.tk]
        close = close[tks].where(close[tks] > 0)                      # preço zero = dado ruim (BGIP4 2021)
        events = m["events"].copy()
        # Eventos que o brapi não ajustou (detectados: salto de preço ≈ 1/fator de ações do FRE, fator redondo,
        # dia sem queda de mercado e sem evento no brapi a ±10 dias). Ajusta o histórico anterior.
        self.fixes = [("EGIE3", "2018-12-12", 1.25), ("EZTC3", "2019-04-29", 1.2), ("SLCE3", "2019-05-02", 2.0),
                      ("POMO4", "2024-03-08", 1.2)]
        for t, dt, f in self.fixes:
            if t in close.columns:
                close.loc[close.index < pd.Timestamp(dt), t] /= f
                events = pd.concat([events, pd.DataFrame([(t, pd.Timestamp(dt), f)], columns=events.columns)])
        self.close = close.ffill(limit=10)
        self.ev = {t: g for t, g in events.groupby("ticker")}
        # volume do brapi está na base de ações da época; o preço, na base atual -> volume financeiro = vol x preço da época.
        # A liquidez do check 7 soma todas as classes da empresa (ON, PN e units).
        all_t = [t for cd in self.tk for t in m["comp"][cd]["tickers"]]
        fv = fvol[all_t].copy()
        for t in all_t:
            g = self.ev.get(t)
            if g is None:
                continue
            mult = pd.Series(1.0, index=fv.index)
            for e in g.itertuples(index=False):
                mult[mult.index < e.date] *= e.factor
            fv[t] = fv[t] * mult
        self.fvol_cd = pd.DataFrame({cd: fv[m["comp"][cd]["tickers"]].sum(axis=1, min_count=1) for cd in self.tk})
        self.fvol = fv[tks]
        d = m["divs"].copy()
        # restituição de capital da Bradespar em ações da Vale (2021-12-16): vira distribuição em dinheiro equivalente
        for t in ("BRAP3", "BRAP4"):
            if t in close.columns:
                p0 = close[t].loc[:"2021-12-16"].dropna().iloc[-1]
                p1 = close[t].loc["2021-12-17":].dropna().iloc[0]
                # p0 - p1 inclui o provento com data-ex em 16/12 (já creditado): desconta para não contar em dobro
                div16 = d[(d.ticker == t) & (d.ex == pd.Timestamp("2021-12-16"))].rate.sum()
                d = pd.concat([d, pd.DataFrame([(t, pd.Timestamp("2021-12-17"), p0 - p1 - div16, "RESTITUICAO")], columns=d.columns)])
        d["net"] = np.where(d.label.str.upper().str.contains("JCP|JUROS"), d.rate * 0.85, d.rate)
        self.divs = {t: g.sort_values("ex") for t, g in d.groupby("ticker")}
        self.sh = {cd: g for cd, g in m["shares"].groupby("cd_cvm")}
        self.cdi, self.ipca, self.ibov = m["cdi"], m["ipca"], m["ibov"]
        f = pd.read_csv("/home/claude/bt/out/fund.csv", dtype={"cd_cvm": str}, parse_dates=["avail"])
        f = f.sort_values(["cd_cvm", "fy", "avail"])
        self.fund = defaultdict(dict)           # cd -> fy -> lista de (avail, row) por avail crescente
        for r in f.itertuples(index=False):
            self.fund[r.cd_cvm].setdefault(r.fy, []).append(r)
        self.sector_all = m["sector_all"]
        days = self.close.loc[HIST_START:END].index
        self.months = pd.Series(days, index=days).groupby([days.year, days.month]).last().tolist()

    def f(self, cd, fy, d):
        """Leitura do exercício fy conhecida em d (a mais antiga já disponível)."""
        for r in self.fund.get(cd, {}).get(fy, []):
            if r.avail <= d:
                return r
        return None

    def last_fy(self, cd, d):
        fys = [fy for fy, rs in self.fund.get(cd, {}).items() if rs[0].avail <= d]
        return max(fys) if fys else None

    def price(self, cd, d):
        s = self.close[self.tk[cd]].loc[:d]
        return None if s.empty or pd.isna(s.iloc[-1]) else float(s.iloc[-1])

    def mcap(self, cd, d):
        p = self.price(cd, d)
        if p is None or cd not in self.sh:
            return None
        s = M.shares_cur_basis(self.sh[cd], self.ev.get(self.tk[cd]), d)
        return None if s is None else p * s

    def ipca_dec(self, y):
        s = self.ipca.loc[f"{y}-12-01":f"{y}-12-31"]
        return None if s.empty else float(s.iloc[0])


# ----------------------------------------------------------------------------------------- checks

def checks(D: Data, cd, R, cfg: Cfg, rev_leader):
    L = D.last_fy(cd, R)
    out = dict.fromkeys(CHECKS)
    if L is None:
        return out, None
    F = {t: D.f(cd, t, R) for t in range(L - 5, L + 1)}
    fin = bool(F[L].fin)
    # 1 ROE
    roes, ok_eq = [], True
    for t in range(L - 4, L + 1):
        a, b = F.get(t), F.get(t - 1)
        if a is None or pd.isna(a.ni_parent) or pd.isna(a.eq_parent):
            roes = None
            break
        eq = a.eq_parent if (b is None or pd.isna(b.eq_parent)) else (a.eq_parent + b.eq_parent) / 2
        ok_eq &= a.eq_parent > 0
        roes.append(a.ni_parent / eq if eq > 0 else -1)
    out["roe"] = None if roes is None else bool(ok_eq and np.median(roes) > cfg.roe_min)
    # 2 dividendos: anos-calendário L-4..L com pelo menos um provento
    t = D.tk[cd]
    first_px = D.close[t].first_valid_index()
    if first_px is None or first_px > pd.Timestamp(f"{L-4}-01-31"):
        out["dividendos"] = None
    else:
        dv = D.divs.get(t)
        yrs = set() if dv is None else set(dv[(dv.ex <= R)].ex.dt.year)
        out["dividendos"] = sum(y in yrs for y in range(L - 4, L + 1)) >= 4
    # 3 crescimento real (CAGR > 0 em receita ou lucro)
    a, b = F.get(L), F.get(L - 5)
    i1, i0 = D.ipca_dec(L), D.ipca_dec(L - 5)
    if a is None or b is None or not i1 or not i0:
        out["crescimento"] = None
    else:
        g = []
        if pd.notna(a.rev) and pd.notna(b.rev) and b.rev > 0 and a.rev > 0:
            g.append((a.rev / b.rev) / (i1 / i0) > 1)
        if pd.notna(a.ni_parent) and pd.notna(b.ni_parent) and b.ni_parent > 0 and a.ni_parent > 0:
            g.append((a.ni_parent / b.ni_parent) / (i1 / i0) > 1)
        out["crescimento"] = any(g) if g else (False if pd.notna(a.rev) else None)
    # 4 setor centenário
    out["setor_centenario"] = D.comp[cd]["sector"] not in M.NOT_CENTENARY
    # 6 DL/EBITDA < 2 em todos os 5 anos (não financeiras)
    if fin:
        out["endividamento"] = None
    else:
        res = []
        for t_ in range(L - 4, L + 1):
            x = F.get(t_)
            if x is None or pd.isna(x.ebit) or pd.isna(x.debt) or pd.isna(x.cash):
                res = None
                break
            dl, ebitda = x.debt - x.cash, x.ebit + (0 if pd.isna(x.da) else x.da)
            res.append(dl <= 0 or (ebitda > 0 and dl / ebitda < 2))
        out["endividamento"] = None if res is None else all(res)
    # 7 blue chip
    mc = D.mcap(cd, R)
    fv = D.fvol_cd[cd].loc[:R].tail(63)
    out["blue_chip"] = None if mc is None or fv.notna().sum() < 40 else bool(mc >= 10e9 and fv.mean() >= 50e6)
    # 9 independência: só a parte de controle estatal é reconstruível
    st = M.STATE.get(cd, "x")
    estatal = st is None or (st != "x" and R < pd.Timestamp(st))
    out["independencia"] = not estatal
    # 10 liderança: maior receita do setor CVM entre todas as companhias (exercício L)
    out["lideranca"] = None if a is None or pd.isna(a.rev) else bool(rev_leader.get(D.comp[cd]["sector"]) == cd)
    # 11 idade
    dc = D.comp[cd]["dt_const"]
    out["idade_empresa"] = None if not dc else pd.Timestamp(dc) <= R - pd.DateOffset(years=30)
    return out, L


def leaders(D: Data, R):
    """Maior receita por setor CVM considerando todas as companhias com DFP do último exercício disponível."""
    best = {}
    for cd, fys in D.fund.items():
        L = D.last_fy(cd, R)
        if L is None or L < R.year - 2:
            continue
        r = D.f(cd, L, R)
        if r is None or pd.isna(r.rev):
            continue
        s = D.sector_all.get(cd, "Sem setor")
        if s not in best or r.rev > best[s][1]:
            best[s] = (cd, r.rev)
    return {s: v[0] for s, v in best.items()}


# ----------------------------------------------------------------------------------------- valuation

def metrics_panel(D: Data):
    rows = []
    for d in D.months:
        for cd in D.tk:
            mc = D.mcap(cd, d)
            L = D.last_fy(cd, d)
            if mc is None or L is None or mc <= 0:
                continue
            x = D.f(cd, L, d)
            r = dict(date=d, cd=cd, fin=int(x.fin), mcap=mc)
            r["ey"] = x.ni_parent / mc if pd.notna(x.ni_parent) else np.nan
            if x.fin:
                r["by"] = x.eq_parent / mc if pd.notna(x.eq_parent) else np.nan
                dv = D.divs.get(D.tk[cd])
                p = D.price(cd, d)
                r["dy"] = (dv[(dv.ex > d - pd.Timedelta(days=365)) & (dv.ex <= d)].rate.sum() / p) if (dv is not None and p) else np.nan
            else:
                ev = mc + x.debt - x.cash if pd.notna(x.debt) else np.nan
                r["ebit_ev"] = x.ebit / ev if (pd.notna(ev) and ev > 0 and pd.notna(x.ebit)) else np.nan
                r["fcfy"] = (x.fco + x.capex) / mc if (pd.notna(x.fco) and pd.notna(x.capex)) else np.nan
            # insumos da âncora (Graham*/Bazin*), em termos de valor de mercado
            ni3 = [D.f(cd, t, d) for t in (L - 2, L - 1, L)]
            ni3 = [z.ni_parent for z in ni3 if z is not None and pd.notna(z.ni_parent)]
            r["ni3"] = np.mean(ni3) if len(ni3) == 3 else np.nan
            r["eq"] = x.eq_parent
            dv = D.divs.get(D.tk[cd])
            p = D.price(cd, d)
            if dv is not None and p:
                y0 = d.year - 5
                r["dpa5"] = dv[(dv.ex.dt.year >= y0) & (dv.ex.dt.year < d.year)].rate.sum() / 5
                r["px"] = p
            rows.append(r)
    return pd.DataFrame(rows)


def v_scores(P: pd.DataFrame, D: Data):
    """V por (data, empresa): média por métrica de (percentil entre pares + percentil no próprio histórico)/2."""
    P = P.copy()
    P["sector"] = P.cd.map(lambda c: D.comp[c]["sector"])
    mets = {0: ["ey", "ebit_ev", "fcfy"], 1: ["ey", "by", "dy"]}
    out = {}
    hist = {}  # (cd, m) -> lista de valores mensais anteriores
    for d, g in P.groupby("date", sort=True):
        for fin, gg in g.groupby("fin"):
            for m in mets[fin]:
                vals = gg[["cd", "sector", m]].dropna()
                if vals.empty:
                    continue
                by_sec = vals.groupby("sector")[m].apply(list).to_dict()
                allv = vals[m].tolist()
                for cd, sec, v in vals.itertuples(index=False):
                    peers = by_sec[sec] if len(by_sec[sec]) >= 5 else allv
                    cs = (sum(u < v for u in peers) + 0.5 * sum(u == v for u in peers)) / len(peers)
                    h = hist.get((cd, m), [])[-60:]
                    parts = [cs]
                    if len(h) >= 24:
                        parts.append((sum(u < v for u in h) + 0.5 * sum(u == v for u in h)) / len(h))
                    out.setdefault((d, cd), []).append(sum(parts) / len(parts))
                    hist.setdefault((cd, m), []).append(v)
    return {k: (sum(v) / len(v) if len(v) >= 2 else None) for k, v in out.items()}


# ----------------------------------------------------------------------------------------- simulação

def simulate(D: Data, cfg: Cfg, V: dict, P: pd.DataFrame, reviews: dict):
    px = D.close
    months = [d for d in D.months if START <= d <= END]
    Pi = P.set_index(["date", "cd"])
    units = defaultdict(float)
    cash = 0.0
    out_count = defaultdict(int)
    U, S9 = set(), {}
    log, trades = [], []
    prev = None
    nav_after_prev = None
    for d in months:
        # 1) carregamento: CDI sobre o caixa e proventos com data-ex no mês
        if prev is not None:
            r = D.cdi.loc[(D.cdi.index > prev) & (D.cdi.index <= d)]
            cash *= float(np.prod(1 + r.values))
            for cd, u in list(units.items()):
                if u <= 0:
                    continue
                dv = D.divs.get(D.tk[cd])
                if dv is not None:
                    cash += u * dv[(dv.ex > prev) & (dv.ex <= d)].net.sum()
        prices = {cd: D.price(cd, d) for cd in D.tk}
        val = lambda: {cd: u * prices[cd] for cd, u in units.items() if u > 0 and prices[cd]}
        nav_pre = sum(val().values()) + cash
        # 2) revisão anual (junho)
        if d.month == 6:
            rv = reviews[d.year]
            S9 = {cd: x["S9"] for cd, x in rv.items()}
            U = {cd for cd, x in rv.items() if x["ok"]}
            for cd in list(units):
                if units[cd] > 0 and cd not in U:
                    out_count[cd] += 1
                    if out_count[cd] >= 2 and prices[cd]:
                        amt = units[cd] * prices[cd]
                        cash += amt * (1 - cfg.cost)
                        trades.append((d, cd, -amt))
                        units[cd] = 0.0
                else:
                    out_count[cd] = 0
        cash += cfg.aporte
        H = val()
        W = sum(H.values()) + cash
        sector = {cd: D.comp[cd]["sector"] for cd in D.tk}
        buy = {}
        if cfg.rule == "v1":
            pos = {cd: max(0, S9.get(cd, -9)) for cd in U if prices[cd]}
            tot = sum(pos.values())
            if tot > 0:
                buy = {cd: cash * s / tot for cd, s in pos.items() if s > 0}
            target = {}
        else:
            Vd = {cd: V.get((d, cd)) for cd in U}
            T = {}
            for cd in U:
                if not prices[cd]:
                    continue
                q = max(0, S9[cd]) / 9
                v = Vd[cd] if (cfg.use_v and Vd[cd] is not None) else (0.0 if cfg.use_v else 0.0)
                if not cfg.use_v:
                    T[cd] = q
                elif cfg.form == "mult":
                    T[cd] = q * (0.5 + v)
                else:
                    T[cd] = cfg.alpha * q + (1 - cfg.alpha) * v
            target = water_fill(T, {k: cfg.cap_emp for k in T}, {k: sector[k] for k in T},
                                {g: cfg.cap_set for g in {sector[k] for k in T}}, 1.0) if T else {}
            # venda por concentração
            for cd, h in H.items():
                if W > 0 and h / W > cfg.trim:
                    amt = h - cfg.cap_emp * W
                    units[cd] -= amt / prices[cd]
                    cash += amt * (1 - cfg.cost)
                    trades.append((d, cd, -amt))
            H = val()
            # filtro de compra
            def can_buy(cd):
                if not cfg.use_v:
                    return True
                v = Vd.get(cd)
                if v is None or v < cfg.vmin:
                    return False
                if cfg.anchor and (d, cd) in Pi.index:
                    row = Pi.loc[(d, cd)]
                    k = 1.5 / (cfg.r_real + cfg.premio)
                    tetos = []
                    ni3, eq, dpa5, px_, mc_ = row["ni3"], row["eq"], row.get("dpa5"), row.get("px"), row["mcap"]
                    if pd.notna(ni3) and pd.notna(eq) and ni3 > 0 and eq > 0:
                        tetos.append(math.sqrt(k * ni3 * eq))                         # em valor de mercado
                    if pd.notna(dpa5) and dpa5 > 0 and pd.notna(px_):
                        tetos.append(dpa5 / max(0.06, cfg.r_real) / px_ * mc_)
                    if tetos and mc_ > max(tetos):
                        return False
                return True
            gap = {cd: max(0.0, target[cd] * W - H.get(cd, 0.0)) for cd in target if target[cd] > 0 and can_buy(cd)}
            for g in {sector[k] for k in gap}:
                room = max(0.0, cfg.cap_set * W - sum(h for c, h in H.items() if sector[c] == g))
                ks = [k for k in gap if sector[k] == g]
                sg = sum(gap[k] for k in ks)
                if sg > room:
                    for k in ks:
                        gap[k] *= room / sg
            sgap = sum(gap.values())
            buy = {k: (cash * g / sgap if sgap > cash else g) for k, g in gap.items()}
            left = cash - sum(buy.values())
            if left > 1e-6 and buy:
                lim = {k: max(0.0, min(cfg.cap_emp, target[k] * (1 + cfg.folga)) * W - H.get(k, 0) - buy[k]) for k in buy}
                capg = {}
                for g in {sector[k] for k in buy}:
                    occ = sum(h for c, h in H.items() if sector[c] == g) + sum(b for k, b in buy.items() if sector[k] == g)
                    capg[g] = max(0.0, cfg.cap_set * W - occ)
                extra = water_fill({k: target[k] for k in buy}, lim, {k: sector[k] for k in buy}, capg, left)
                buy = {k: buy[k] + extra[k] for k in buy}
        for cd, amt in buy.items():
            if amt <= 0:
                continue
            units[cd] += amt * (1 - cfg.cost) / prices[cd]
            cash -= amt
            trades.append((d, cd, amt))
        Hn = val()
        nav_after = sum(Hn.values()) + cash
        wmax = max(Hn.values()) / nav_after if Hn else 0.0
        ret = None if nav_after_prev in (None, 0) else (nav_after - cfg.aporte) / nav_after_prev - 1   # inclui custos do mês
        log.append(dict(date=d, nav_pre=nav_pre, nav_after=nav_after, ret=ret, cash=cash / nav_after,
                        n=len(Hn), wmax=wmax, n_U=len(U), invested=cfg.aporte))
        nav_after_prev = nav_after
        prev = d
    return pd.DataFrame(log), pd.DataFrame(trades, columns=["date", "cd", "amt"])


def simulate_index(levels: pd.Series, months, aporte=1000.0, name=""):
    lv = levels.reindex(levels.index.union(months)).ffill().loc[months]
    units, log, prev_after = 0.0, [], None
    for d, p in lv.items():
        nav_pre = units * p
        ret = None if prev_after in (None, 0) else nav_pre / prev_after - 1
        units += aporte / p
        log.append(dict(date=d, nav_pre=nav_pre, nav_after=units * p, ret=ret, cash=0.0, n=None, wmax=None,
                        n_U=None, invested=aporte))
        prev_after = units * p
    return pd.DataFrame(log)


def ew_index(D: Data, months, members=None, weight="ew"):
    """Índice de retorno total rebalanceado mensalmente do universo (ou de members(data) -> conjunto de empresas).
    weight='ew' pesos iguais; 'cap' pesos pelo valor de mercado no início do mês."""
    lvl, out = 1.0, [1.0]
    for a, b in zip(months[:-1], months[1:]):
        cds = D.tk.keys() if members is None else members(a)
        rs, ws = [], []
        for cd in cds:
            pa, pb = D.price(cd, a), D.price(cd, b)
            if not pa or not pb or D.close[D.tk[cd]].loc[a:b].notna().sum() == 0:
                continue
            w = 1.0
            if weight == "cap":
                w = D.mcap(cd, a)
                if not w:
                    continue
            dv = D.divs.get(D.tk[cd])
            div = 0.0 if dv is None else dv[(dv.ex > a) & (dv.ex <= b)].net.sum()
            rs.append((pb + div) / pa - 1)
            ws.append(w)
        lvl *= 1 + (float(np.average(rs, weights=ws)) if rs else 0.0)
        out.append(lvl)
    return pd.Series(out, index=months)


def cdi_index(D: Data, months):
    c = (1 + D.cdi).cumprod()
    return c.reindex(c.index.union(months)).ffill().loc[months]
