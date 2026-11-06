"""Teste de invariância ao futuro da camada PIT.

    python3 -I tests_pit/test_futuro.py [n_pares=30] [semente=20261103]

Para cada um de n pares aleatórios (empresa, t) do período de desenvolvimento: copia as cinco bases para um diretório
temporário, perturba toda linha datada depois de t (preços e volumes; documentos recebidos em t ou depois e TTM
disponível em t ou depois; FCA/FRE disponíveis em t ou depois; CDI de t em diante, IPCA divulgado depois de t,
Ibovespa e Tesouro depois de t; eventos com data-ex e saídas depois de t) e confere que todos os acessores em t
devolvem exatamente o mesmo (inclusive os sinais da etapa 0). Não calcula retorno.
"""
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, os.path.join(V3, "etapa0"))
from pit import PIT  # noqa: E402
from sinais import SinaisV21  # noqa: E402

BASE = os.path.join(V3, "base")
DBS = ["precos.sqlite", "fundamentos.sqlite", "cadastro.sqlite", "macro.sqlite", "eventos.sqlite"]
TMP = os.environ.get("PIT_TMP", "/tmp/claude-0/-home-claude/bfed29d9-3f65-5e4c-9dc3-0b25fac3b0eb/scratchpad")


def perturba(d, t):
    """Perturba, na cópia em d, as linhas posteriores a t. Devolve o número de linhas alteradas por tabela."""
    n = {}

    def ex(db, sql, args=(t,)):
        c = sqlite3.connect(os.path.join(d, db))
        cur = c.execute(sql, args)
        n[db + ":" + sql.split()[1]] = n.get(db + ":" + sql.split()[1], 0) + cur.rowcount
        c.commit()
        c.close()
    ex("precos.sqlite", "UPDATE cotacao SET fechamento=fechamento*(1.5+abs(random()%100)/100.0), "
       "abertura=abertura*1.3, voltot=voltot*(2+abs(random()%7)), quatot=quatot*3 WHERE data > ?")
    ex("precos.sqlite", "UPDATE liquidez_mensal SET vol_medio_63=vol_medio_63*5, sessoes_neg_252=252 WHERE data_ref > ?")
    ex("fundamentos.sqlite", "UPDATE item SET valor=valor*1.7+13 WHERE doc_id IN (SELECT id FROM documento WHERE dt_receb >= ?)")
    ex("fundamentos.sqlite", "UPDATE comparativo SET valor=valor*1.9+7 WHERE doc_id IN (SELECT id FROM documento WHERE dt_receb >= ?)")
    ex("fundamentos.sqlite", "UPDATE ttm SET valor=valor*2.1+5 WHERE dt_disp >= ?")
    ex("fundamentos.sqlite", "UPDATE acoes SET qt_on=qt_on*2.3, qt_pn=qt_pn*2.3+1, tes_on=COALESCE(tes_on,0)+11 WHERE dt_receb >= ?")
    ex("fundamentos.sqlite", "UPDATE parecer SET classes_ampliada='adversa', classe_ampliada='adversa', trecho='perturbado' "
       "WHERE dt_receb >= ?")
    ex("fundamentos.sqlite", "UPDATE documento SET tipo_plano='seguradora', meses_periodo=7 WHERE dt_receb >= ?")
    ex("cadastro.sqlite", "UPDATE listagem SET unit_on=7, unit_pn=9, unit_parse='ok', unit_provavel=1 WHERE disponivel_em >= ?")
    ex("cadastro.sqlite", "UPDATE fre_capital_total SET qtd_on=qtd_on*3, qtd_pn=qtd_pn*3+5 WHERE disponivel_em >= ?")
    ex("cadastro.sqlite", "UPDATE fre_tesouraria SET qtd_final=COALESCE(qtd_final,0)*5+100 WHERE dt_receb >= ?")
    ex("cadastro.sqlite", "UPDATE setor_pit SET setor='ZZZ', setor_base='ZZZ' WHERE disp_ini >= ?")
    ex("cadastro.sqlite", "UPDATE sit_emissor_pit SET sit_emissor_norm='FALENCIA' WHERE disp_ini >= ?")
    ex("cadastro.sqlite", "UPDATE fca_geral_pit SET controle_norm='ESTATAL' WHERE disp_ini >= ?")
    ex("cadastro.sqlite", "UPDATE fca_geral SET dt_const='1800-01-01' WHERE disponivel_em >= ?")
    ex("cadastro.sqlite", "UPDATE fre_evento_acoes SET razao_total=razao_total*1.5 WHERE disponivel_em >= ?")
    ex("cadastro.sqlite", "UPDATE empresa SET motivo_cancel='PERTURBADO', motivo_cancel_grupo='DE_OFICIO' WHERE dt_cancel >= ?")
    ex("macro.sqlite", "UPDATE cdi SET taxa=taxa*2 WHERE data >= ?")
    # o IPCA de set/2026 é constante do protocolo (liquidez mínima a preços de set/2026, seções 3.2 e 13.1)
    ex("macro.sqlite", "UPDATE ipca SET indice=indice*1.5 WHERE disponivel_em > ? AND mes <> '2026-09'")
    ex("macro.sqlite", "UPDATE ibov SET nivel=nivel*2 WHERE data > ?")
    ex("macro.sqlite", "UPDATE tesouro_titulos SET taxa_compra=taxa_compra+0.05 WHERE data > ?")
    ex("eventos.sqlite", "UPDATE evento SET value_per_share=value_per_share*3, factor=factor*2, ratio=ratio*2 WHERE ex > ?")
    c = sqlite3.connect(os.path.join(d, "eventos.sqlite"))
    tabs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    c.close()
    if "saida_papel" in tabs:
        ex("eventos.sqlite", "UPDATE saida_papel SET valor_documentado=COALESCE(valor_documentado,1)*2 WHERE sessao_saida > ?")
    ex("eventos.sqlite", "UPDATE saida SET valor_documentado=COALESCE(valor_documentado,1)*2 WHERE sessao_cancel > ?")
    return n


def saidas(p, cd, t):
    return sorted((k, v) for k, v in p.saidas(t).items() if v["cd_cvm"] == cd)


def snapshot(p, cd, t):
    """Tudo o que os acessores devolvem em t para a empresa cd (e o universo inteiro)."""
    u = p.universo(t)
    m = u.get(cd)
    inst = m.instrumento if m else None
    L = p.ultimo_exercicio(cd, t)
    s = SinaisV21(p)
    out = {
        "universo_cd": m, "universo_incluidas": sorted(k for k, v in u.items() if v.incluida and isinstance(k, int)),
        "universo_motivos": sorted((str(k), v.motivo) for k, v in u.items()),
        "n": p.acoes_circulacao(cd, t), "mc": p.mc(cd, t), "ttm": p.ttm(cd, t), "balanco": p.balanco(cd, t),
        "anual": {a: p.anual(cd, a, t) for a in ([L, L - 1, L - 5] if L else [])}, "n_dfp": p.n_dfp(cd, t),
        "j2": p.j2(cd, t), "registro": p.registro(cd, t), "unit": p.unit_composicao(cd, t),
        "unit_hist": p.unit_historico(cd, t), "taxas": p.taxas(t), "ipca": p.ipca(t), "limiar": p.limiar_liquidez(t),
        "cdi": p.cdi_fator(max("2018-06-01", (date.fromisoformat(t) - timedelta(days=45)).isoformat()), t),
        "ibov": p.ibov(t), "preco": p.preco(inst, t) if inst else None,
        "preco_compra": p.preco(inst, t, compra=True) if inst else None,
        "liquidez": [p.liquidez(i, t) for i in sorted(p.isins_cd.get(cd, []))],
        "eventos": [sorted((k, str(v)) for k, v in e.items()) for e in p.eventos_conhecidos(t, cd)],
        "saidas": saidas(p, cd, t),
        "painel": s.painel(t, [cd]),
        "checks": s.checks(cd, t, s.leaders(t)) if m and m.incluida else None,
        "instrumento_v21": s.instrumento(cd, t),
    }
    return json.dumps(out, sort_keys=True, default=str)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 20261103
    rnd = random.Random(seed)
    ref = PIT()
    ses = ref.sessoes("2018-06-01", "2026-09-30")
    pares = []
    while len(pares) < n:
        t = rnd.choice(ses)
        u = [k for k, v in ref.universo(t, detalhar=False).items() if isinstance(k, int)]
        inc = [k for k in u if ref.universo(t, detalhar=False)[k].incluida]
        cd = rnd.choice(inc if rnd.random() < 0.8 else u)
        pares.append((cd, t))
    falhas = 0
    for k, (cd, t) in enumerate(sorted(pares, key=lambda x: x[1])):
        t0 = time.time()
        esperado = snapshot(ref, cd, t)
        d = tempfile.mkdtemp(prefix="pit_futuro_", dir=TMP)
        try:
            for db in DBS:
                shutil.copyfile(os.path.join(BASE, db), os.path.join(d, db))
            alt = perturba(d, t)
            p2 = PIT(base=d)
            obtido = snapshot(p2, cd, t)
            ok = obtido == esperado
            tot = sum(alt.values())
            print("%2d %s cd=%-6s %s  (%d linhas futuras perturbadas, %.0fs)" % (
                k + 1, t, cd, "ok" if ok else "DIFERENTE", tot, time.time() - t0), flush=True)
            if not ok:
                falhas += 1
                a, b = json.loads(esperado), json.loads(obtido)
                for key in a:
                    if a[key] != b.get(key):
                        print("     difere em", key, str(a[key])[:300], "->", str(b.get(key))[:300])
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print("%d pares, %d com diferença" % (len(pares), falhas))
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
