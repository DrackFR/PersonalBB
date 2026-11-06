"""Medição das variantes do J5 (só sinais) em todos os fins de mês jun/2018–out/2026.

    python3 -I tests_sinais/construcao_j5.py          # grava tests_sinais/j5_medicao.pkl
    python3 -I tests_sinais/construcao_j5.py relatorio # imprime as tabelas

Para cada variante v (a, b, c, d; fallback para a quando não calculável), roda o painel com Config.completo(j5_base=v)
(J5 e cobertura da D3 com o mesmo denominador) e guarda, por mês: o conjunto eliminado pelo J5, os eliminados por
qualquer sinal, E, e as listas todas/40/20 (evoluindo como no Sim). Da rodada (a) guarda também, por empresa-mês não
financeira de U_t, o sinal e a calculabilidade das quatro variantes (para cobertura e fallback).
"""
import collections
import os
import pickle
import sqlite3
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from pit import PIT  # noqa: E402
from qmodv3.sinais import Config, Sinais, selecao  # noqa: E402

ARQ = os.path.join(AQUI, "j5_medicao.pkl")
NS = (None, 40, 20)
REV = (4, 5, 8, 11)


def roda():
    p = PIT()
    meses = p.fins_de_mes("2018-06-01", "2026-10-31")
    out = {"meses": meses, "var": {}, "det": []}
    for v in "abcd":
        S = Sinais(p, Config.completo(j5_base=v, trava=False))
        listas = {n: set() for n in NS}
        reg = []
        for k, t in enumerate(meses):
            P = S.mes(t, extras=set().union(*listas.values()))
            U = {cd for cd, f in P.fichas.items() if f["no_universo"]}
            nf = {cd for cd in U if not P.fichas[cd]["fin"]}
            j5 = {cd for cd in nf if P.fichas[cd]["J"]["J5"]["sinal"]}
            fb = {cd for cd in nf if "fallback_a" in P.fichas[cd]["J"]["J5"]["flags"]}
            elim = P.elim()
            for n in NS:
                if k == 0 or int(t[5:7]) in REV:
                    listas[n] = selecao(P, listas[n], P.cfg, N=n)
                listas[n] -= elim
            reg.append({"t": t, "U": U, "nf": nf, "j5": j5, "fallback": fb, "elim": elim & U, "E": set(P.E),
                        "L": {n: set(listas[n]) for n in NS}})
            if v == "a":
                for cd in nf:
                    f = P.fichas[cd]
                    out["det"].append((t, cd, f["dt_refer_ttm"], f["ticker"],
                                       {w: (x["calculavel"], x["sinal"], tuple(x["flags"]))
                                        for w, x in f["J"]["J5"]["variantes"].items()}))
            print(v, t, len(nf), len(j5), len(fb), len(P.E), flush=True)
        out["var"][v] = reg
    pickle.dump(out, open(ARQ, "wb"))


def nomes():
    c = sqlite3.connect("file:%s?mode=ro" % os.path.join(V3, "base", "cadastro.sqlite"), uri=True)
    return {cd: (d or "")[:28] for cd, d in c.execute("SELECT cd_cvm, denom_social FROM empresa")}


def relatorio():
    d = pickle.load(open(ARQ, "rb"))
    var, meses = d["var"], d["meses"]
    nm = nomes()
    tick = {}
    for t, cd, _, tk, _ in d["det"]:
        tick[cd] = tk
    anos = sorted({t[:4] for t in meses})
    print("## J5: eliminações por mês (média do ano) e fallback para a)")
    print("| Ano | a | b | c | d | fallback b | fallback c | fallback d |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for a in anos:
        idx = [i for i, t in enumerate(meses) if t[:4] == a]
        m = lambda v, key: sum(len(var[v][i][key]) for i in idx) / len(idx)  # noqa: E731
        print("| %s | %.1f | %.1f | %.1f | %.1f | %.1f | %.1f | %.1f |" % (
            a, m("a", "j5"), m("b", "j5"), m("c", "j5"), m("d", "j5"), m("b", "fallback"), m("c", "fallback"),
            m("d", "fallback")))
    for v in "bcd":
        so_a, so_v = collections.Counter(), collections.Counter()
        for i in range(len(meses)):
            A, B = var["a"][i]["j5"], var[v][i]["j5"]
            for cd in A - B:
                so_a[cd] += 1
            for cd in B - A:
                so_v[cd] += 1
        print("\n## (%s): falham em a) e não em %s) — top 15 por empresa-mês (total %d empresas-mês)" % (v, v, sum(so_a.values())))
        print(", ".join("%s %s (%d)" % (tick.get(cd, cd), nm.get(cd, ""), n) for cd, n in so_a.most_common(15)))
        print("## (%s): falham em %s) e não em a) — top 15 (total %d)" % (v, v, sum(so_v.values())))
        print(", ".join("%s %s (%d)" % (tick.get(cd, cd), nm.get(cd, ""), n) for cd, n in so_v.most_common(15)) or "nenhuma")
    # cobertura por empresa-trimestre (cd, dt_refer do TTM) entre as não financeiras de U_t
    eq = {}
    for t, cd, dref, _, x in d["det"]:
        eq[(cd, dref)] = x
    n = len(eq)
    print("\n## Cobertura: %d empresas-trimestre (não financeiras de U_t, jun/2018–out/2026)" % n)
    for v in "bcd":
        calc = sum(1 for x in eq.values() if x[v][0])
        print("%s) calculável em %.1f%%" % (v, 100 * calc / n))
    fb = collections.Counter(fl for x in eq.values() for fl in x["b"][2])
    print("b) flags:", dict(fb), "| com câmbio/derivativo retirado: %.1f%%; sem subcontas (usa o total): %.1f%%" % (
        100 * fb["fx_removido"] / n, 100 * fb["sem_subcontas"] / n))
    fc = collections.Counter(fl for x in eq.values() for fl in x["c"][2])
    print("c) flags:", dict(fc))
    fd = collections.Counter(fl for x in eq.values() for fl in x["d"][2])
    p = PIT()
    from qmodv3.sinais import Sinais as _S
    S = _S(p, Config.completo(trava=False))
    prim = {}
    for t, cd, dref, _, _ in d["det"]:
        prim.setdefault((cd, dref), t)
    na = 0
    for (cd, dref), t in prim.items():
        r = p.financeiro_ttm(cd, t, "rf")
        na += bool(r and r["valor"] is not None and r["valor"] >= 0)
    print("d) flags:", dict(fd), "| não aplicável (resultado financeiro dos 12 meses >= 0): %d (%.1f%%)" % (na, 100 * na / n))
    print("\n## E e listas: tamanho médio e sobreposição com a) (|X∩A|/|A|, média dos meses)")
    print("| Variante | J5 | elim. total | E | E∩A/A | L todas | ∩A/A | L40 | ∩A/A | L20 | ∩A/A |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for v in "abcd":
        R = var[v]
        A = var["a"]
        mm = lambda f: sum(f(i) for i in range(len(meses))) / len(meses)  # noqa: E731
        ov = lambda g: mm(lambda i: len(g(R[i]) & g(A[i])) / max(1, len(g(A[i]))))  # noqa: E731
        print("| %s | %.1f | %.1f | %.1f | %.3f | %.1f | %.3f | %.1f | %.3f | %.1f | %.3f |" % (
            v, mm(lambda i: len(R[i]["j5"])), mm(lambda i: len(R[i]["elim"])), mm(lambda i: len(R[i]["E"])),
            ov(lambda r: r["E"]), mm(lambda i: len(R[i]["L"][None])), ov(lambda r: r["L"][None]),
            mm(lambda i: len(R[i]["L"][40])), ov(lambda r: r["L"][40]), mm(lambda i: len(R[i]["L"][20])),
            ov(lambda r: r["L"][20])))


if __name__ == "__main__":
    relatorio() if len(sys.argv) > 1 and sys.argv[1] == "relatorio" else roda()
