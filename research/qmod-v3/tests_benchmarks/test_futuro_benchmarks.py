"""Invariância ao futuro dos benchmarks: perturbar todo dado posterior ao fim de mês t1 não muda r_{t1} (retorno de t a
t1) da igual-ponderada, da ponderada por valor de mercado, do CDI, do Ibovespa e do IDIV, nem o retorno de nenhuma
empresa-mês.

    python3 -I tests_benchmarks/test_futuro_benchmarks.py

Para cada par (t, t1): copia as cinco bases para um diretório temporário, aplica a perturbação de
tests_pit/test_futuro.py com corte em t1 (preços, eventos com data-ex, saídas, Ibovespa e Tesouro depois de t1; CDI de t1
em diante; documentos e cadastro disponíveis a partir de t1) e ainda IDIV depois de t1 e o dinheiro das incorporações
com saída depois de t1; recalcula o mês com os índices de eventos montados sobre o período inteiro (os dados futuros
perturbados estão carregados) e compara.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, os.path.join(V3, "tests_pit"))
from pit import PIT  # noqa: E402
from qmodv3 import benchmarks as B  # noqa: E402
from test_futuro import perturba, DBS, BASE  # noqa: E402

PARES = [("2019-01-31", "2019-02-28"), ("2021-09-30", "2021-10-29"), ("2024-07-31", "2024-08-30")]
TMP = os.environ.get("PIT_TMP", tempfile.gettempdir())


def mes(p, t, t1):
    f = B.FontePIT(p)
    ds = B.meses(f)
    ind = B._Indices(f, ds[0], ds[-1])
    L = B.painel_mes(f, ind, t, t1, com_mc=True)
    ew = B._agrega(L, "ew")
    cap = B._agrega(L, "cap")
    cdi = B._fator_cdi(f, t, t1) - 1
    ib = f.ibov(t1)[0] / f.ibov(t)[0] - 1
    idv = f.idiv(t1)[0] / f.idiv(t)[0] - 1
    emp = sorted((str(x["cd"]), x["efetivo"], x["r"], x["excluida"], x["flags"], x.get("mc")) for x in L)
    return {"ew": ew, "cap": cap, "cdi": cdi, "ibov": ib, "idiv": idv, "empresas": emp}


def perturba_extra(d, t1):
    c = sqlite3.connect(os.path.join(d, "macro.sqlite"))
    n1 = c.execute("UPDATE idiv SET nivel=nivel*3 WHERE data > ?", (t1,)).rowcount
    c.commit()
    c.close()
    c = sqlite3.connect(os.path.join(d, "eventos.sqlite"))
    n2 = c.execute("UPDATE saida_papel SET dinheiro=COALESCE(dinheiro,0)*5+7, relacao=relacao*3 "
                   "WHERE sessao_saida > ?", (t1,)).rowcount
    c.commit()
    c.close()
    return n1 + n2


def main():
    ref = PIT()
    falhas = 0
    for t, t1 in PARES:
        t0 = time.time()
        B.checa(t, t1)
        esperado = json.dumps(mes(ref, t, t1), sort_keys=True, default=str)
        d = tempfile.mkdtemp(prefix="bench_futuro_", dir=TMP)
        try:
            for db in DBS:
                shutil.copyfile(os.path.join(BASE, db), os.path.join(d, db))
            alt = sum(perturba(d, t1).values()) + perturba_extra(d, t1)
            obtido_d = mes(PIT(base=d), t, t1)
            obtido = json.dumps(obtido_d, sort_keys=True, default=str)
            ok = obtido == esperado
            falhas += not ok
            print("%s -> %s: EW %.6f (n=%d), cap %.6f, CDI %.6f, Ibov %.6f, IDIV %.6f  %s  (%d linhas futuras "
                  "perturbadas, %.0fs)" % (t, t1, obtido_d["ew"][0], obtido_d["ew"][1], obtido_d["cap"][0],
                                           obtido_d["cdi"], obtido_d["ibov"], obtido_d["idiv"],
                                           "ok" if ok else "DIFERENTE", alt, time.time() - t0), flush=True)
            if not ok:
                a, b = json.loads(esperado), json.loads(obtido)
                for k in a:
                    if a[k] != b[k]:
                        print("   difere em", k, str(a[k])[:300], "->", str(b[k])[:300])
        finally:
            shutil.rmtree(d, ignore_errors=True)
    # controle: com o corte em t (dentro do mês), a mesma perturbação precisa mudar o retorno do mês
    t, t1 = PARES[0]
    d = tempfile.mkdtemp(prefix="bench_controle_", dir=TMP)
    try:
        for db in DBS:
            shutil.copyfile(os.path.join(BASE, db), os.path.join(d, db))
        perturba(d, t)
        perturba_extra(d, t)
        a, b = mes(ref, t, t1), mes(PIT(base=d), t, t1)
        mudou = a["ew"][0] != b["ew"][0] and a["cdi"] != b["cdi"] and a["ibov"] != b["ibov"]
        print("controle (corte em %s): EW %.6f -> %.6f, CDI %.6f -> %.6f, Ibov %.6f -> %.6f  %s" % (
            t, a["ew"][0], b["ew"][0], a["cdi"], b["cdi"], a["ibov"], b["ibov"],
            "detectado" if mudou else "NAO DETECTADO"))
        falhas += not mudou
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("%d pares, %d com diferença" % (len(PARES), falhas))
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
