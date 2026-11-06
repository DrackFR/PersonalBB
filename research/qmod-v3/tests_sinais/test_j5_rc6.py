"""J5 da rc6 (decisão do autor: juros pagos, com ressalvas). Casos sintéticos com a conta à mão, mais a propagação para
a trava de compras e a cobertura da D3. Uso: python3 tests_sinais/test_j5_rc6.py"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from qmodv3 import sinais as S  # noqa: E402

cfg = S.Config()
assert cfg.j5_base == "c" and cfg.j5_regra == "rc6", (cfg.j5_base, cfg.j5_regra)
eu = SimpleNamespace(cfg=cfg)
f = S.Sinais._j5_rc6


def var(jp=None, jp_calc=True, bruta=None):
    return {"c": {"den": jp, "calculavel": jp is not None and jp_calc, "flags": []},
            "a": {"den": None if bruta is None else abs(bruta), "calculavel": bruta is not None, "flags": []}}


casos = [
    # nome, ebit, var, nf, (sinal, estado, inconclusivo)
    ("juros pagos: 150/100 = 1,5 >= 1 não elimina", 150.0, var(jp=100.0, bruta=400.0), {"divida_cp": 50, "divida_lp": 950},
     (False, "juros_pagos", False)),
    ("juros pagos: 80/100 = 0,8 < 1 elimina", 80.0, var(jp=100.0, bruta=90.0), {"divida_cp": 50, "divida_lp": 950},
     (True, "juros_pagos", False)),
    ("sem linha de juros; limite pela bruta 300/200 = 1,5: não dispara", 300.0, var(jp=None, bruta=200.0),
     {"divida_cp": 10, "divida_lp": 90}, (False, "limite_bruta_aprova", False)),
    ("sem linha de juros; bruta 150/200 = 0,75: inconclusivo (trava, sem venda)", 150.0, var(jp=None, bruta=200.0),
     {"divida_cp": 10, "divida_lp": 90}, (None, "inconclusivo", True)),
    ("juros pagos zero com dívida (carência): limite pela bruta 50/100 = 0,5: inconclusivo", 50.0,
     var(jp=0.0, bruta=100.0), {"divida_cp": 0, "divida_lp": 500}, (None, "inconclusivo", True)),
    ("juros pagos zero com dívida e bruta zero (o buraco da 3.06.02): inconclusivo", 500.0, var(jp=0.0, bruta=0.0),
     {"divida_cp": 100, "divida_lp": 0}, (None, "inconclusivo", True)),
    ("sem dívida bruta e sem juros pagos: não aplicável", 10.0, var(jp=None, bruta=5.0), {"divida_cp": 0, "divida_lp": 0},
     (False, "sem_divida", False)),
    ("EBIT ausente: inconclusivo, nunca aprovação", None, var(jp=100.0, bruta=100.0), {"divida_cp": 1, "divida_lp": 1},
     (None, "inconclusivo_sem_ebit", True)),
    ("juros pagos com EBIT negativo: −20/100 < 1 elimina", -20.0, var(jp=100.0, bruta=100.0),
     {"divida_cp": 1, "divida_lp": 1}, (True, "juros_pagos", False)),
]
falhas = []
for nome, ebit, v, nf, (s_, est, inc) in casos:
    usada, e = f(eu, ebit, v, nf)
    ok = e["sinal"] == s_ and e["estado"] == est and bool(e.get("inconclusivo")) == inc
    print("%s  %s -> sinal=%s estado=%s inconclusivo=%s usada=%s" % ("ok  " if ok else "FALHA", nome, e["sinal"],
                                                                     e["estado"], bool(e.get("inconclusivo")), usada))
    if not ok:
        falhas.append(nome)

# Dados reais: estados do J5 rc6, propagação para a trava de compras e cobertura da D3 ausente no limite/inconclusivo
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pipeline"))
import pit  # noqa: E402

P = pit.PIT()
sg = S.Sinais(P, cfg)
estados = {}
checados = 0
for t in ("2020-12-30", "2023-06-30"):
    pn = sg.mes(t)
    for cd, fi in pn.fichas.items():
        j5 = (fi.get("J") or {}).get("J5") or {}
        if "estado" not in j5:
            continue
        est = j5.get("estado")
        estados[est] = estados.get(est, 0) + 1
        checados += 1
        if j5.get("inconclusivo") and "J5_inconclusivo" not in fi.get("trava_compra", []):
            falhas.append("trava ausente %s %s" % (cd, t))
        if j5.get("inconclusivo") and fi.get("elim") and fi.get("elim_motivos") == ["J5"]:
            falhas.append("inconclusivo eliminou %s %s" % (cd, t))
        cob = (fi.get("m") or {}).get("cobertura")
        if est in ("limite_bruta_aprova", "inconclusivo", "inconclusivo_sem_ebit") and cob is not None:
            falhas.append("cobertura presente no %s: %s %s = %s" % (est, cd, t, cob))
print("dados reais (2 fins de mês): %d empresas; estados %s" % (checados, estados))
print("%d casos sintéticos; falhas: %s" % (len(casos), falhas))
sys.exit(1 if falhas else 0)
