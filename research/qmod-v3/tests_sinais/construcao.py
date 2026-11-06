"""Construção completa dos sinais (só sinais, nenhum retorno) em todos os fins de mês jun/2018–out/2026.

    python3 -I tests_sinais/construcao.py [inicio] [fim]

Config.completo() (todas as dimensões, trava ligada, origem da trava em mai/2017: jan/2017–mai/2018 entram só como
insumo de sinal). Para cada N (todas, 40, 20 e vizinhos 30, 50, 15, 25) a lista evolui como no Sim: montada no
primeiro mês e nas revisões (abr, mai, ago, nov), com as retiradas extraordinárias (sinal eliminatório) todo mês.
Saída: tests_sinais/contagens_sinais.csv (uma linha por mês) e um resumo por ano na saída padrão.
"""
import csv
import os
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from pit import PIT  # noqa: E402
from qmodv3.sinais import Config, Sinais, selecao, contagens  # noqa: E402

NS = (None, 40, 20, 30, 50, 15, 25)
REVISOES = (4, 5, 8, 11)


def main():
    ini = sys.argv[1] if len(sys.argv) > 1 else "2018-06-01"
    fim = sys.argv[2] if len(sys.argv) > 2 else "2026-10-31"
    p = PIT()
    cfg = Config.completo()
    S = Sinais(p, cfg)
    listas = {n: set() for n in NS}
    linhas = []
    for k, t in enumerate(p.fins_de_mes(ini, fim)):
        t0 = time.time()
        extras = set().union(*listas.values())
        P = S.mes(t, extras=extras)
        c = contagens(P)
        elim = P.elim()
        for n in NS:
            if k == 0 or int(t[5:7]) in REVISOES:
                listas[n] = selecao(P, listas[n], cfg, N=n)
            listas[n] -= elim
            c["L_%s" % ("todas" if n is None else n)] = len(listas[n])
        c["seg"] = round(time.time() - t0, 1)
        linhas.append(c)
        print(" ".join("%s=%s" % (x, c[x]) for x in ("t", "universo", "elim", "P", "Q_cfg", "V_def", "E", "MS_def",
                                                       "L_todas", "L_40", "L_20", "G", "G_disparos", "seg")),
              flush=True)
    arq = os.path.join(AQUI, "contagens_sinais.csv")
    with open(arq, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(linhas[0].keys()))
        w.writeheader()
        w.writerows(linhas)
    print("gravado", arq)


if __name__ == "__main__":
    main()
