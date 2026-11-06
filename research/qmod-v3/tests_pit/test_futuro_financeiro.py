"""Acessor pit.financeiro_ttm (base/financeiro.sqlite, J5 c/d da rc6): coerência com pit.ttm e invariância ao futuro.

    python3 -I tests_pit/test_futuro_financeiro.py [n_datas=10] [semente=20261103]

1. Coerência: em 12 fins de mês, para toda não financeira de U_t com TTM, financeiro_ttm(cd, t, "desp_fin") = o
   desp_fin de pit.ttm (mesmo período, base, método e partes).
2. Futuro: em n fins de mês aleatórios, copia as bases (inclusive financeiro.sqlite), perturba tudo o que é posterior
   a t (perturba de test_futuro.py, mais as linhas de financeiro.sqlite de documentos recebidos em t ou depois) e
   confere que financeiro_ttm(cd, t, item) é idêntico para todo item e toda empresa de U_t.
Usa o acessor anexado a pit.py ou, antes do anexo, o mesmo código de pipeline/pit_financeiro.py. Não calcula retorno.
"""
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, AQUI)
from pit import PIT  # noqa: E402
import pit_financeiro  # noqa: E402
from test_futuro import perturba, DBS, BASE  # noqa: E402

pit_financeiro.instala(PIT)
TMP = os.environ.get("PIT_TMP", "/tmp/claude-0/-home-claude/bfed29d9-3f65-5e4c-9dc3-0b25fac3b0eb/scratchpad")
ITENS = pit_financeiro.FIN_ITENS


def perturba_financeiro(d, t):
    """Copia financeiro.sqlite para d e perturba as linhas de documentos recebidos em t ou depois."""
    dst = os.path.join(d, "financeiro.sqlite")
    shutil.copyfile(os.path.join(BASE, "financeiro.sqlite"), dst)
    c = sqlite3.connect(dst)
    c.execute("ATTACH ? AS f", (os.path.join(d, "fundamentos.sqlite"),))
    cond = ("(dt_receb >= ? OR EXISTS (SELECT 1 FROM f.documento x WHERE x.cd_cvm=documento.cd_cvm AND "
            "x.doc=documento.doc AND x.dt_refer=documento.dt_refer AND x.versao=documento.versao AND x.dt_receb >= ?))")
    n = c.execute("UPDATE documento SET rf=rf*3-7, rec_fin=rec_fin*2+1, desp_fin=desp_fin*2-5, fx=fx*5+1, jp=jp*4+3, "
                  "n_sub=n_sub+2, n_jp=n_jp+1 WHERE " + cond, (t, t)).rowcount
    c.commit()
    c.close()
    return n


def snap(p, t):
    u = p.universo(t, detalhar=False)
    out = {}
    for cd in sorted(k for k, v in u.items() if isinstance(k, int) and v.incluida):
        out[cd] = {it: p.financeiro_ttm(cd, t, it) for it in ITENS}
    return json.dumps(out, sort_keys=True, default=str)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    rnd = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 20261103)
    p = PIT()
    fms = p.fins_de_mes("2018-06-01", "2026-09-30")
    falhas = 0
    tot = iguais = 0
    for t in fms[::9]:
        for cd, m in p.universo(t, detalhar=False).items():
            if not isinstance(cd, int) or not m.incluida:
                continue
            tt = p.ttm(cd, t)
            if not tt or tt.get("_fin") or tt.get("desp_fin") is None:
                continue
            r = p.financeiro_ttm(cd, t, "desp_fin")
            tot += 1
            iguais += bool(r and r["valor"] is not None and abs(r["valor"] - tt["desp_fin"]) <= 1 + 1e-9 * abs(tt["desp_fin"]))
    print("coerência desp_fin: %d/%d empresas-mês iguais a pit.ttm" % (iguais, tot))
    falhas += iguais != tot
    for t in sorted(rnd.sample(fms, n)):
        esperado = snap(p, t)
        d = tempfile.mkdtemp(prefix="fin_futuro_", dir=TMP)
        try:
            for db in DBS:
                shutil.copyfile(os.path.join(BASE, db), os.path.join(d, db))
            alt = perturba(d, t)
            nf = perturba_financeiro(d, t)
            obtido = snap(PIT(base=d), t)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        ok = obtido == esperado
        falhas += not ok
        print("%s %s (%d empresas; %d linhas futuras perturbadas, %d em financeiro.sqlite)" % (
            t, "ok" if ok else "DIFERENTE", len(json.loads(esperado)), sum(alt.values()), nf), flush=True)
    print("%d datas, %d com diferença" % (n, falhas))
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
