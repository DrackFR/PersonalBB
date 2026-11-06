import itertools, json, pickle, sys, time
sys.path.insert(0, "/home/claude/bt/src")
import numpy as np
import pandas as pd
import backtest as B
from dataclasses import replace

t0 = time.time()
D = B.Data()
C = pickle.load(open("/home/claude/bt/out/cache.pkl", "rb"))
P, V, reviews = C["P"], C["V"], C["reviews"]
months = [d for d in D.months if B.START <= d <= B.END]
cdi_lvl = B.cdi_index(D, months)

runs = {}
base = B.Cfg()
main = {
    "v2.1 (α=0,7; V≥0,30)": base,
    "Só qualidade (sem valuation)": replace(base, name="q", use_v=False),
    "Regra v1 (proporcional à nota)": replace(base, name="v1", rule="v1"),
    "v2.1 + âncora Graham/Bazin": replace(base, name="anc", anchor=True),
}
for k, cfg in main.items():
    runs[k] = B.simulate(D, cfg, V, P, reviews)
    print(k, round(time.time() - t0), "s", flush=True)
def review_year(d):
    return d.year if d.month >= 6 else d.year - 1
elig = lambda d: {cd for cd, r in reviews[review_year(d)].items() if r["ok"]}
inel = lambda d: {cd for cd, r in reviews[review_year(d)].items() if not r["ok"] and r["L"] is not None}
idx = {
    "Igual-ponderada do universo": B.ew_index(D, months),
    "Igual-ponderada só das elegíveis": B.ew_index(D, months, elig),
    "Igual-ponderada só das não elegíveis": B.ew_index(D, months, inel),
    "Universo ponderado por valor de mercado": B.ew_index(D, months, None, "cap"),
    "Ibovespa": D.ibov,
    "CDI": cdi_lvl,
}
bench = {k: (B.simulate_index(v, months), None) for k, v in idx.items()}

grid = []
for a, vm, anc, form in itertools.product([0.5, 0.7, 1.0], [0.0, 0.3, 0.5], [False, True], ["add"]):
    grid.append(replace(base, name=f"add a={a} vmin={vm} anc={anc}", alpha=a, vmin=vm, anchor=anc, form=form))
for vm, anc in itertools.product([0.0, 0.3, 0.5], [False, True]):
    grid.append(replace(base, name=f"mult vmin={vm} anc={anc}", form="mult", vmin=vm, anchor=anc))
grid_res = {}
for cfg in grid:
    grid_res[cfg.name] = (cfg, B.simulate(D, cfg, V, P, reviews))
print("grade", len(grid), round(time.time() - t0), "s", flush=True)
pickle.dump(dict(runs=runs, bench=bench, grid=grid_res, months=months, cdi=cdi_lvl, idx=idx),
            open("/home/claude/bt/out/sims.pkl", "wb"))
print("ok", round(time.time() - t0), "s")
