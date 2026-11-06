"""Contagens do J5 da rc6 (c com limite pela bruta e inconclusivo) contra a regra registrada na rc5 (a), em todos os
fins de mês jun/2018-out/2026. Só sinais; nenhum retorno. Uso: python3 tests_sinais/contagem_j5_rc6.py"""
import collections, os, sys
from dataclasses import replace
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pipeline"))
from qmodv3 import sinais as S
import pit
P = pit.PIT()
cfgs = {"c_rc6": S.Config.completo() if hasattr(S.Config, "completo") else S.Config()}
cfgs["a_rc5"] = replace(cfgs["c_rc6"], j5_base="a", j5_regra="medicao")
assert cfgs["c_rc6"].j5_base == "c" and cfgs["c_rc6"].j5_regra == "rc6"
res = {k: {} for k in cfgs}
for nome, cfg in cfgs.items():
    sg = S.Sinais(P, cfg)
    prev = {40: set(), 20: set()}
    for t in P.fins_de_mes("2018-06-01", "2026-10-31"):
        pn = sg.mes(t)
        est = collections.Counter()
        for cd, f in pn.fichas.items():
            j5 = (f.get("J") or {}).get("J5") or {}
            if "sinal" in j5 and "nota" not in j5:
                est["elimina" if j5["sinal"] else (j5.get("estado") or "nao_elimina")] += 1
        L = {}
        for N in (40, 20):
            L[N] = set(S.selecao(pn, prev[N], cfg, N=N)); prev[N] = L[N]
        res[nome][t] = dict(est=est, E=set(pn.E), L40=L[40], L20=L[20])
    print(nome, "ok", flush=True)
anos = collections.defaultdict(lambda: collections.defaultdict(list))
for t in res["c_rc6"]:
    a, c = res["a_rc5"][t], res["c_rc6"][t]
    y = t[:4]
    for k in ("elimina", "inconclusivo", "inconclusivo_sem_ebit", "limite_bruta_aprova", "sem_divida", "juros_pagos"):
        anos[y][k].append(c["est"].get(k, 0))
    anos[y]["elimina_a"].append(a["est"].get("elimina", 0))
    for k in ("E", "L40", "L20"):
        u = a[k] | c[k]
        anos[y]["ov_" + k].append(len(a[k] & c[k]) / len(u) if u else 1.0)
print("ano | J5 elimina (a, rc5) | J5 elimina (c, rc6) | inconclusivo (trava) | limite pela bruta aprova | sem dívida | sobreposição E | L40 | L20")
for y in sorted(anos):
    d = anos[y]; m = lambda k: sum(d[k]) / len(d[k])
    print("%s | %.1f | %.1f | %.1f | %.1f | %.1f | %.2f | %.2f | %.2f" % (y, m("elimina_a"), m("elimina"),
          m("inconclusivo") + m("inconclusivo_sem_ebit"), m("limite_bruta_aprova"), m("sem_divida"), m("ov_E"), m("ov_L40"), m("ov_L20")))
