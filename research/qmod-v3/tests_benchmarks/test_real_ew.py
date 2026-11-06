"""Conferência da igual-ponderada point-in-time com dados reais em 3 fins de mês, com a aritmética impressa para 3
empresas em cada um (uma sem evento, uma com provento e uma com desdobramento ou um 2º provento).

    python3 -I tests_benchmarks/test_real_ew.py

A conta de conferência é independente do módulo: fechamentos lidos direto de base/precos.sqlite (último fechamento até
a data, qualquer CODBDI) e só os eventos de pit.eventos (valores por ação). Confere também que o retorno do mês da série
EW é a média simples dos retornos das empresas na média. Período de desenvolvimento (trava.checa_janela).
"""
import os
import sqlite3
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from pit import PIT  # noqa: E402
from qmodv3 import benchmarks as B  # noqa: E402

MESES = [("2019-06-28", "2019-07-31"), ("2022-04-29", "2022-05-31"), ("2025-07-31", "2025-08-29")]
DB = sqlite3.connect("file:%s?mode=ro" % os.path.join(V3, "base", "precos.sqlite"), uri=True)


def fech(isin, d):
    r = DB.execute("SELECT fechamento, data FROM cotacao WHERE isin=? AND data<=? AND fechamento>0 "
                   "ORDER BY data DESC LIMIT 1", (isin, d)).fetchone()
    return (r[0], r[1]) if r else (None, None)


def confere(p, isin, t, t1, evs):
    """Conta à mão: q0 = 1/P0; no dia de cada evento (ordem: proventos, depois desdobramentos), provento × q
    (JCP × 0,85) reinvestido no fechamento do dia; r = q·P1 − 1. Devolve (r, linhas impressas)."""
    P0, d0 = fech(isin, t)
    q = 1.0 / P0
    linhas = ["    P0 = %.4f (%s), q0 = 1/P0 = %.8f" % (P0, d0, q)]
    dias = sorted({p.sessao_em_ou_depois(e["ex"]) for e in evs})
    for d in dias:
        do_dia = [e for e in evs if p.sessao_em_ou_depois(e["ex"]) == d]
        caixa = 0.0
        for e in do_dia:
            if e["kind"] in ("div", "jcp"):
                v = q * e["amount"] * (0.85 if e["kind"] == "jcp" else 1.0)
                caixa += v
                linhas.append("    %s %s %s R$ %.6f/ação (%s) x q %.8f%s = %.8f" % (
                    d, e["ticker"], e["kind"], e["amount"], e["status"], q, " x 0,85" if e["kind"] == "jcp" else "", v))
        for e in do_dia:
            if e["kind"] == "split":
                linhas.append("    %s desdobramento x %.6f: q %.8f -> %.8f" % (d, e["factor"], q, q * e["factor"]))
                q *= e["factor"]
        if caixa:
            pd, dd = fech(isin, d)
            linhas.append("    reinveste %.8f a %.4f (%s): q %.8f -> %.8f" % (caixa, pd, dd, q, q + caixa / pd))
            q += caixa / pd
    P1, d1 = fech(isin, t1)
    r = q * P1 - 1
    linhas.append("    P1 = %.4f (%s): r = q x P1 - 1 = %.8f x %.4f - 1 = %.6f" % (P1, d1, q, P1, r))
    return r, linhas


def main():
    p = PIT()
    f = B.FontePIT(p)
    ds = B.meses(f)
    ind = B._Indices(f, ds[0], ds[-1])
    ew = {x["t"]: x for x in B.benchmark_ew(f, inicio=ds[0], fim=MESES[-1][1])}
    falhas = 0
    for t, t1 in MESES:
        B.checa(t, t1)
        L = B.painel_mes(f, ind, t, t1)
        na = [x for x in L if x["r"] is not None]
        media = sum(x["r"] for x in na) / len(na)
        ok_media = abs(media - ew[t1]["r"]) < 1e-12
        print("%s -> %s: %d membros, %d na média, média simples = %.6f; série EW r = %.6f %s" % (
            t, t1, len(L), len(na), media, ew[t1]["r"], "ok" if ok_media else "DIFERENTE"))
        falhas += not ok_media
        de = B._iso(B._dt(t).fromordinal(B._dt(t).toordinal() + 1))
        simples = []
        for x in na:
            if x["efetivo"] != x["instrumento"]:
                continue
            evs = [e for e in p.eventos(de, t1) if e.get("isin") == x["instrumento"]]
            if any(e["kind"] not in ("div", "jcp", "split") for e in evs):
                continue
            simples.append((x, evs))
        escolha = []
        for cond in (lambda ev: not ev, lambda ev: any(e["kind"] in ("div", "jcp") for e in ev),
                     lambda ev: any(e["kind"] == "split" for e in ev),
                     lambda ev: sum(e["kind"] in ("div", "jcp") for e in ev) >= 1):
            c = next((s for s in simples if cond(s[1]) and s not in escolha), None)
            if c and len(escolha) < 3:
                escolha.append(c)
        for x, evs in escolha:
            r, linhas = confere(p, x["instrumento"], t, t1, evs)
            ok = abs(r - x["r"]) < 1e-10
            falhas += not ok
            print("  %s (cd %s, %s): módulo r = %.6f, conta à mão r = %.6f %s" % (
                x["ticker"], x["cd"], x["instrumento"], x["r"], r, "ok" if ok else "DIFERENTE"))
            print("\n".join(linhas))
    print("falhas:", falhas)
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
