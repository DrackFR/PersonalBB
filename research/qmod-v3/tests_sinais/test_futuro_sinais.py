"""Invariância ao futuro dos sinais da v3.

    python3 -I tests_sinais/test_futuro_sinais.py [n_datas=10] [semente=20261103]

Para n fins de mês aleatórios do desenvolvimento, com 2 empresas cada (20 pares (empresa, t)): copia as cinco bases
para um diretório temporário, perturba toda linha posterior a t (a mesma função `perturba` de tests_pit/test_futuro.py:
preços, volumes, documentos e TTM, composição do capital, pareceres, FCA/FRE, cadastro, CDI, IPCA, Ibovespa, Tesouro,
eventos e saídas; e base/financeiro.sqlite: linhas dos documentos recebidos em t ou depois) e confere que todos os sinais da empresa em t são idênticos: a ficha inteira (filtro J, métricas,
yields, valuation, MS, estresse, J5 nas quatro variantes, trava de retorno total com o estado reconstruído, volatilidade, insumos) e as grandezas do painel
(percentis de cada métrica, dimensões, Q, V, C, elegibilidade, motivos e participação nas listas todas/40/20).
A trava é reconstruída a partir de t − 6 meses (mesma regra nos dois lados). Não calcula retorno.
"""
import json
import os
import random
import shutil
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, os.path.join(V3, "tests_pit"))
from pit import PIT  # noqa: E402
from test_futuro import perturba, DBS, BASE  # noqa: E402
from qmodv3.sinais import Config, Sinais, selecao  # noqa: E402
from test_futuro_financeiro import perturba_financeiro  # noqa: E402

TMP = os.environ.get("PIT_TMP", "/tmp/claude-0/-home-claude/bfed29d9-3f65-5e4c-9dc3-0b25fac3b0eb/scratchpad")


def snapshot(pit, t, cds):
    y, m = int(t[:4]), int(t[5:7]) - 6
    if m <= 0:
        y, m = y - 1, m + 12
    cfg = Config.completo(trava_origem="%04d-%02d-01" % (y, m))
    S = Sinais(pit, cfg)
    P = S.mes(t, extras=set(cds))
    Ls = {n: selecao(P, set(), cfg, N=n) for n in (None, 40, 20)}
    out = {}
    for cd in cds:
        f = P.fichas[cd]
        out[cd] = {"ficha": f,
                   "ranks": {k: v.get(cd) for k, v in P.ranks.items()},
                   "dims": P.dims.get(cd), "Q": P.Q.get(cd), "V": P.V.get(cd), "C": P.C.get(cd),
                   "E": cd in P.E, "listas": {str(n): cd in L for n, L in Ls.items()},
                   "tamanhos": {str(n): len(L) for n, L in Ls.items()}, "nP": len(P.P), "nE": len(P.E)}
    return json.dumps(out, sort_keys=True, default=str)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 20261103
    rnd = random.Random(seed)
    ref = PIT()
    fms = ref.fins_de_mes("2018-06-01", "2026-09-30")
    datas = sorted(rnd.sample(fms, n))
    falhas, pares = 0, 0
    for t in datas:
        t0 = time.time()
        u = ref.universo(t, detalhar=False)
        inc = sorted(k for k, v in u.items() if isinstance(k, int) and v.incluida)
        cds = rnd.sample(inc, 2)
        esperado = snapshot(ref, t, cds)
        d = tempfile.mkdtemp(prefix="sinais_futuro_", dir=TMP)
        try:
            for db in DBS:
                shutil.copyfile(os.path.join(BASE, db), os.path.join(d, db))
            alt = perturba(d, t)
            alt["financeiro"] = perturba_financeiro(d, t)
            obtido = snapshot(PIT(base=d), t, cds)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        a, b = json.loads(esperado), json.loads(obtido)
        for cd in cds:
            pares += 1
            ok = a[str(cd)] == b[str(cd)]
            print("%s cd=%-6s %s (%d linhas futuras perturbadas, %.0fs)" % (
                t, cd, "ok" if ok else "DIFERENTE", sum(alt.values()), time.time() - t0), flush=True)
            if not ok:
                falhas += 1
                for k in a[str(cd)]:
                    if a[str(cd)][k] != b[str(cd)].get(k):
                        print("     difere em", k, str(a[str(cd)][k])[:300], "->", str(b[str(cd)].get(k))[:300])
    print("%d pares (empresa, t), %d com diferença" % (pares, falhas))
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
