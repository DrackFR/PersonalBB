"""Contagem do universo U_t (seção 3.2, rc5) em cada fim de mês do período de desenvolvimento, por motivo.

    python3 -I tests_pit/contagem_universo.py

Grava tests_pit/contagem_universo.csv (um fim de mês por linha) e imprime o resumo por ano (média dos meses).
Não é desempenho: só contagens de empresas por regra.
"""
import csv
import os
import sys
from collections import Counter, defaultdict

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "pipeline"))
from pit import PIT  # noqa: E402

COLS = ["data", "incluidas", "so_por_units", "unit_e_classe_negociada", "excl_sessoes_252", "excl_volume_63",
        "excl_dfp_menos_de_3", "excl_sem_on_pn_unit_propria", "papeis_sem_vinculo", "unit_composicao_desconhecida",
        "vinculo_baixa_confianca", "limiar_rs"]


def main():
    p = PIT()
    linhas = []
    for t in p.fins_de_mes("2018-06-01", "2026-10-31"):
        u = p.universo(t, detalhar=False)
        c = Counter(m.motivo for m in u.values())
        inc = [m for m in u.values() if m.incluida]
        linhas.append({"data": t, "incluidas": len(inc), "so_por_units": sum(m.via_unit for m in inc),
                       "unit_e_classe_negociada": sum(m.grupo_instrumento == "UNT" for m in inc),
                       "excl_sessoes_252": c["sessoes_252"], "excl_volume_63": c["volume_63"],
                       "excl_dfp_menos_de_3": c["dfp_menos_de_3"],
                       "excl_sem_on_pn_unit_propria": c["sem_on_pn_unit_propria"], "papeis_sem_vinculo": c["sem_vinculo"],
                       "unit_composicao_desconhecida": sum("unit_composicao_desconhecida" in m.flags for m in inc),
                       "vinculo_baixa_confianca": sum("vinculo_baixa_confianca" in m.flags for m in inc),
                       "limiar_rs": round(next(iter(inc)).limiar) if inc else None})
    with open(os.path.join(AQUI, "contagem_universo.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(linhas)
    por_ano = defaultdict(list)
    for r in linhas:
        por_ano[r["data"][:4]].append(r)
    print("| ano | meses | incluídas | só por units | unit negociada | excl. 200/252 | excl. volume | excl. <3 DFP | "
          "unit sem composição | limiar (R$ mil, dez) |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for a, rs in sorted(por_ano.items()):
        med = lambda k: sum(r[k] for r in rs) / len(rs)
        print("| %s | %d | %.0f | %.1f | %.1f | %.0f | %.0f | %.1f | %.1f | %.0f |" % (
            a, len(rs), med("incluidas"), med("so_por_units"), med("unit_e_classe_negociada"), med("excl_sessoes_252"),
            med("excl_volume_63"), med("excl_dfp_menos_de_3"), med("unit_composicao_desconhecida"),
            rs[-1]["limiar_rs"] / 1000))
    print("meses:", len(linhas))


if __name__ == "__main__":
    main()
