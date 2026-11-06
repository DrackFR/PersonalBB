import pickle, sys
sys.path.insert(0, "/home/claude/bt/src")
import numpy as np
import pandas as pd

S = pickle.load(open("/home/claude/bt/out/sims.pkl", "rb"))
cdi = S["cdi"]
cdi_r = cdi.pct_change()


def irr(flows):
    """TIR mensal anualizada por bisseção. flows: lista de (t_meses, valor)."""
    lo, hi = -0.99, 1.0
    f = lambda r: sum(v / (1 + r) ** t for t, v in flows)
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(lo) * f(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (1 + mid) ** 12 - 1


def stats(log: pd.DataFrame, end=None, start=None):
    L = log.set_index("date")
    if end is not None:
        L = L.loc[:end]
    r = L.ret.dropna()
    if start is not None:
        r = r.loc[start:]
    c = cdi_r.reindex(r.index)
    n = len(r)
    tw = (1 + r).prod()
    cagr = tw ** (12 / n) - 1
    vol = r.std() * np.sqrt(12)
    ex = r - c
    sharpe = ex.mean() / r.std() * np.sqrt(12) if r.std() > 0 else np.nan
    lvl = (1 + r).cumprod()
    dd = (lvl / lvl.cummax() - 1).min()
    Lf = L.loc[:r.index[-1]] if start is None else L.loc[start:r.index[-1]]
    Lk = L.loc[:r.index[-1]]
    final = Lk.nav_pre.iloc[-1]                       # valor antes do aporte do último mês
    flows = [(i, -a) for i, a in enumerate(Lk.invested.iloc[:-1])] + [(len(Lk) - 1, final)]
    mwr = irr(flows)
    invested = Lk.invested.iloc[:-1].sum()
    return dict(meses=n, cagr=cagr, vol=vol, sharpe=sharpe, maxdd=dd, mwr=mwr, final=final, investido=invested,
                n_medio=Lf.n.mean() if Lf.n.notna().any() else np.nan,
                caixa_medio=Lf.cash.mean(), wmax=Lf.wmax.max() if Lf.wmax.notna().any() else np.nan)


def excess(a: pd.DataFrame, b: pd.DataFrame, end=None):
    ra, rb = a.set_index("date").ret, b.set_index("date").ret
    if end is not None:
        ra, rb = ra.loc[:end], rb.loc[:end]
    d = (ra - rb).dropna()
    te = d.std() * np.sqrt(12)
    t = d.mean() / (d.std() / np.sqrt(len(d)))
    return dict(excesso_aa=d.mean() * 12, te=te, ir=(d.mean() * 12) / te if te else np.nan, t=t, hit=(d > 0).mean())


if __name__ == "__main__":
    allruns = {**{k: v[0] for k, v in S["runs"].items()}, **{k: v[0] for k, v in S["bench"].items()}}
    pd.set_option("display.width", 250)
    for end in [None, pd.Timestamp("2026-09-30")]:
        rows = {k: stats(v, end) for k, v in allruns.items()}
        print("\nATÉ", end or "2026-10-30")
        print(pd.DataFrame(rows).T.to_string(float_format=lambda x: f"{x:,.4f}"))
        ew = S["bench"]["Igual-ponderada do universo"][0]
        print(pd.DataFrame({k: excess(v[0], ew, end) for k, v in S["runs"].items()}).T.to_string(float_format=lambda x: f"{x:,.4f}"))
    for a, b in [("2018-07-01", "2021-12-31"), ("2022-01-01", "2026-09-30")]:
        print("\nSUBPERÍODO", a, b)
        rows = {}
        for k, v in allruns.items():
            r = v.set_index("date").ret.dropna().loc[a:b]
            rows[k] = dict(cagr=(1 + r).prod() ** (12 / len(r)) - 1, vol=r.std() * np.sqrt(12))
        print(pd.DataFrame(rows).T.to_string(float_format=lambda x: f"{x:,.4f}"))
    g = {k: stats(v[1][0]) for k, v in S["grid"].items()}
    print("\nGRADE")
    print(pd.DataFrame(g).T[["cagr", "vol", "sharpe", "maxdd", "n_medio", "caixa_medio"]].sort_values("sharpe").to_string(float_format=lambda x: f"{x:,.4f}"))
