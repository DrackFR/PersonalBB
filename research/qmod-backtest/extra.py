"""Análises complementares: poder de cada critério, V, retornos anuais, giro e composição."""
import pickle, sys, json
sys.path.insert(0, "/home/claude/bt/src")
import numpy as np
import pandas as pd
import backtest as B
from analysis import stats, excess, S

D = B.Data()
C = pickle.load(open("/home/claude/bt/out/cache.pkl", "rb"))
rv = pd.read_csv("/home/claude/bt/out/reviews.csv", dtype={"cd": str})
months = S["months"]


def tr(cd, a, b):
    pa, pb = D.price(cd, a), D.price(cd, b)
    if not pa or not pb:
        return np.nan
    dv = D.divs.get(D.tk[cd])
    div = 0.0 if dv is None else dv[(dv.ex > a) & (dv.ex <= b)].net.sum()
    return (pb + div) / pa - 1


res = {}
# 1) spread de retorno 12m (pass - fail) por critério, por revisão
fwd = {}
for y in range(2018, 2026):
    R = [d for d in D.months if d.year == y and d.month == 6][0]
    R2 = [d for d in D.months if d.year == y + 1 and d.month == 6][0]
    for cd in D.tk:
        fwd[(y, cd)] = tr(cd, R, R2)
rv["fwd"] = [fwd.get((y, c), np.nan) for y, c in zip(rv.year, rv.cd)]
rows = []
for c in B.CHECKS + ["ok"]:
    sp = []
    for y, g in rv[rv.year < 2026].groupby("year"):
        g = g.dropna(subset=["fwd"])
        a, b = g[g[c] == True].fwd, g[g[c] == False].fwd
        if len(a) >= 3 and len(b) >= 3:
            sp.append(a.mean() - b.mean())
    rows.append(dict(criterio=c, anos=len(sp), spread_medio=np.mean(sp) if sp else np.nan,
                     anos_positivos=sum(s > 0 for s in sp), passam=f"{(rv[c] == True).mean():.0%}"))
res["criterios"] = rows
# por faixa de nota S9 (elegíveis e não elegíveis)
rv["faixa"] = pd.cut(rv.S9, [-10, -1, 2, 5, 10], labels=["≤ −1", "+1 a +1", "+3 a +5", "+7 a +9"])
rv["faixa"] = pd.cut(rv.S9, [-10, 0, 2, 6, 10], labels=["S ≤ −1", "S = +1", "S = +3 ou +5", "S = +7 ou +9"])
fx = rv[(rv.year < 2026) & (rv.miss <= 2)].groupby("faixa", observed=True).fwd.agg(["mean", "median", "count"])
res["faixas"] = fx.reset_index().to_dict("records")
# 2) V: retorno do mês seguinte por tercil de V, entre elegíveis
V = C["V"]
rows = []
ms = [d for d in months]
for a, b in zip(ms[:-1], ms[1:]):
    y = a.year if a.month >= 6 else a.year - 1
    if y < 2018:
        continue
    el = [cd for cd in D.tk if C["reviews"][y][cd]["ok"] and V.get((a, cd)) is not None]
    if len(el) < 15:
        continue
    vv = pd.Series({cd: V[(a, cd)] for cd in el})
    rr = pd.Series({cd: tr(cd, a, b) for cd in el}).dropna()
    vv = vv.reindex(rr.index)
    q = pd.qcut(vv.rank(method="first"), 3, labels=["baixo", "medio", "alto"])
    m = rr.groupby(q, observed=True).mean()
    ic = vv.corr(rr, method="spearman")
    rows.append(dict(date=a, baixo=m["baixo"], medio=m["medio"], alto=m["alto"], ic=ic))
vt = pd.DataFrame(rows)
res["v_terciles"] = dict(baixo=vt.baixo.mean() * 12, medio=vt.medio.mean() * 12, alto=vt.alto.mean() * 12,
                         spread=(vt.alto - vt.baixo).mean() * 12,
                         t=(vt.alto - vt.baixo).mean() / ((vt.alto - vt.baixo).std() / np.sqrt(len(vt))),
                         ic=vt.ic.mean(), ic_t=vt.ic.mean() / (vt.ic.std() / np.sqrt(len(vt))), meses=len(vt))
# 3) retornos por ano-calendário
allruns = {**{k: v[0] for k, v in S["runs"].items()}, **{k: v[0] for k, v in S["bench"].items()}}
ann = {}
for k, v in allruns.items():
    r = v.set_index("date").ret.dropna()
    ann[k] = r.groupby(r.index.year).apply(lambda x: (1 + x).prod() - 1).to_dict()
res["anual"] = ann
# 4) giro (vendas / patrimônio médio por ano) e nº de empresas
gir = {}
for k, (log, trades) in S["runs"].items():
    L = log.set_index("date")
    sells = -trades[trades.amt < 0].amt.sum()
    yrs = len(L) / 12
    gir[k] = dict(giro_vendas_aa=sells / L.nav_after.mean() / yrs, n_medio=L.n.mean(), n_final=L.n.iloc[-1],
                  caixa_medio=L.cash.mean(), wmax=L.wmax.max(), elegiveis_medio=L.n_U.mean())
res["giro"] = gir
# 5) composição final do v2.1 por setor e maiores posições
log, trades = S["runs"]["v2.1 (α=0,7; V≥0,30)"]
pos = trades.groupby("cd").amt.sum()
units = {}
for r in trades.itertuples():
    pass
res["elegiveis_por_ano"] = rv[rv.ok].groupby("year").size().to_dict()
json.dump(res, open("/home/claude/bt/out/extra.json", "w"), default=str, indent=1, ensure_ascii=False)
pd.set_option("display.width", 200)
print(pd.DataFrame(res["criterios"]).to_string())
print(fx)
print(res["v_terciles"])
print(pd.DataFrame(ann).T.to_string(float_format=lambda x: f"{x:.3f}"))
print(pd.DataFrame(gir).T.to_string(float_format=lambda x: f"{x:.3f}"))
