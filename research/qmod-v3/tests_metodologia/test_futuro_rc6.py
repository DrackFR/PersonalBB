"""Perturbação do futuro dirigida às mudanças da rc6 (aprovação de metodologia), independente de tests_sinais/.

    python3 -I tests_metodologia/test_futuro_rc6.py

Datas e empresas escolhidas por categoria (não ao acaso), para cobrir o que a rc6 mudou:
- J5 (qmodv3/sinais.py, _j5_rc6): juros pagos, elimina, inconclusivo (trava de compras), limite pela bruta, sem dívida;
- trava de confirmação (G) com a série de retorno total com proventos comprovados;
- valor de mercado (pit.mc): hipótese, não identificado; N: âncora P/VPA, tesouraria reatribuída.
Em cada data: instantâneo das bases (financeiro.sqlite copiado uma vez, porque está sendo reconstruído), cópia
corrompida por perturba.corrompe (inclui financeiro.sqlite e as quantidades antes/depois dos eventos do FRE) e
comparação da ficha v3 inteira (J, J5 com variantes e estado, trava, estado da trava reconstruído, MC e sua
identificação, insumos), das notas do painel, de financeiro_ttm (rf, fx, jp, desp_fin), do resíduo da trava e dos
acessores PIT da empresa. Saída: tests_metodologia/futuro_rc6.log. Não calcula retorno.
"""
import json
import os
import shutil
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from comum import BASE, DBS, TMP, diff, norm  # noqa: E402
from perturba import corrompe  # noqa: E402
from test_futuro_metodologia import por_empresa  # noqa: E402

sys.path.insert(0, os.path.dirname(AQUI))
from pit import PIT  # noqa: E402
from qmodv3.sinais import Config, Sinais  # noqa: E402

LOG = os.path.join(AQUI, "futuro_rc6.log")
SCR = "/tmp/claude-0/-home-claude/bfed29d9-3f65-5e4c-9dc3-0b25fac3b0eb/scratchpad/met"
DATAS = ("2019-09-30", "2021-03-31", "2022-11-30", "2024-08-30", "2026-02-27")
COTA = {"J5_juros_pagos": 1, "J5_elimina": 1, "J5_inconclusivo": 1, "J5_limite_bruta_aprova": 1, "J5_sem_divida": 1,
        "G": 2, "mc_hipotese": 1, "mc_nao_identificado": 1, "escala_ancora_x1000": 1, "escala_ancora_div1000": 1,
        "tesouraria_reatribuida": 1}


def instantaneo(destino, fonte_dir=BASE):
    os.makedirs(destino, exist_ok=True)
    for db in DBS:
        alvo = os.path.join(destino, db)
        if os.path.lexists(alvo):
            os.remove(alvo)
        if db == "financeiro.sqlite":
            shutil.copyfile(os.path.join(fonte_dir, db), alvo)
        else:
            os.symlink(os.path.realpath(os.path.join(fonte_dir, db)), alvo)


def copia(origem, destino):
    shutil.rmtree(destino, ignore_errors=True)
    os.makedirs(destino)
    for db in DBS:
        shutil.copyfile(os.path.realpath(os.path.join(origem, db)), os.path.join(destino, db))


def foto(p, t, cds):
    y, m = int(t[:4]), int(t[5:7]) - 6
    if m <= 0:
        y, m = y - 1, m + 12
    S = Sinais(p, Config.completo(trava_origem="%04d-%02d-01" % (y, m)))
    P = S.mes(t, extras=set(cds))
    out = {}
    for cd in cds:
        f = P.fichas[cd]
        tt = p.ttm(cd, t)
        out[cd] = {"ficha": f, "Q": P.Q.get(cd), "V": P.V.get(cd), "C": P.C.get(cd), "E": cd in P.E,
                   "ranks": {k: v.get(cd) for k, v in P.ranks.items()},
                   "fin": {it: p.financeiro_ttm(cd, t, it) for it in ("rf", "fx", "jp", "desp_fin")},
                   "j5_den": S.j5_denominadores(cd, t, tt, (tt or {}).get("desp_fin")) if tt else None,
                   "residuo": S.residuo(f.get("instrumento"), t) if f.get("instrumento") else None,
                   "pit": por_empresa(p, cd, t)}
    return json.loads(json.dumps(norm(out), sort_keys=True, default=str))


def main():
    cat = {}
    for arq in ("j5cat.json", "cat_rc6.json"):
        cat.update(json.load(open(os.path.join(SCR, arq))))
    snap = os.path.join(TMP, "rc6_instantaneo")
    shutil.rmtree(snap, ignore_errors=True)
    instantaneo(snap)
    ref = PIT(base=snap)
    log = open(LOG, "w")
    pares = falhas = 0
    cobertos = {}
    for t in DATAS:
        t0 = time.time()
        cds = []
        for k, n in COTA.items():
            ks = sorted({cd for tt, cd in cat.get(k, []) if tt == t} - set(cds))
            if ks:
                cds += ks[:n]
                cobertos[k] = cobertos.get(k, 0) + min(n, len(ks))
        a = foto(ref, t, cds)
        d = os.path.join(TMP, "rc6_futuro_%s" % t)
        copia(snap, d)
        nmod = corrompe(d, t, cds, ref.proxima_sessao(t))
        b = foto(PIT(base=d), t, cds)
        pos_t = ref.sess[min(ref.sidx[t] + 25, len(ref.sess) - 1)]
        positivo = foto(PIT(base=d), pos_t, cds[:2]) != foto(ref, pos_t, cds[:2])
        for cd in cds:
            pares += 1
            dd = diff(a[str(cd)], b[str(cd)])
            falhas += bool(dd)
            log.write("%s cd=%-6s %s%s\n" % (t, cd, "ok" if not dd else "DIFERENTE",
                                             "" if not dd else " " + json.dumps(dd, default=str)[:1200]))
        log.write("%s resumo: %d empresas, controle positivo em %s difere=%s, %d linhas corrompidas (%.0fs)\n" % (
            t, len(cds), pos_t, positivo, sum(nmod.values()), time.time() - t0))
        falhas += not positivo
        log.flush()
        shutil.rmtree(d, ignore_errors=True)
    log.write("categorias cobertas (pares): %s\n" % json.dumps(cobertos, sort_keys=True))
    log.write("TOTAL: %d pares (empresa, data); %d diferenças\n" % (pares, falhas))
    log.close()
    shutil.rmtree(snap, ignore_errors=True)
    print(open(LOG).read())
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
