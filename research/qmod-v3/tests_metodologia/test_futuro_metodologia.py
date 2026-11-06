"""Teste de perturbação do futuro (aprovação de metodologia, seção 14.10), independente de tests_pit/.

    python3 -I tests_metodologia/test_futuro_metodologia.py [n_datas=12] [semente=141010] [empresas_por_data=4]

Sorteia n datas no desenvolvimento (jun/2018–out/2026): metade fins de mês (pelo menos duas revisões de junho), metade
pregões quaisquer. Em cada data t sorteia empresas (3 do universo e 1 candidata fora dele), copia as cinco bases,
corrompe tudo o que só se soube depois de t (perturba.corrompe) e compara, entre a base original e a corrompida:

- universo U_t inteiro (todas as empresas, com instrumentos, números de cada regra e flags);
- por empresa-alvo: documentos, n_dfp, último exercício, anual (6 exercícios), TTM, balanço, J2, setor, situação,
  controle, fundação, cancelamento, units, ações em circulação, MC, eventos em vigor, saídas lançadas;
- macro em t: IPCA, limiar de liquidez, taxas do Tesouro;
- sinais da etapa 0: revisão (9 checks, S9, ok, instrumento) de todas as empresas de U_t; painel de V nos 26 fins de
  mês até t e V (percentil no setor e no próprio histórico) nesses meses; instrumento da v2.1 das alvo;
- decisões da etapa 0 no fim de mês t (carteira vazia, aporte do mês): alvo (water_fill) e ordens; e a execução na
  convenção da v2.1 (fechamento de t). Na sensibilidade da seção 3.1 só as ordens (a execução é depois de t).

Não calcula retorno, benchmark nem desempenho: a decisão é avaliada num único fim de mês, com carteira vazia.
Saída: tests_metodologia/futuro_metodologia.log (uma linha por par e as diferenças, se houver).
"""
import json
import os
import random
import shutil
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from comum import TMP, copia_bases, diff, norm  # noqa: E402
from perturba import corrompe  # noqa: E402
from pit import PIT  # noqa: E402
from sinais import SinaisV21  # noqa: E402
from motor import Motor, ParamsV21  # noqa: E402

LOG = os.path.join(AQUI, "futuro_metodologia.log")
INI, FIM = "2018-06-29", "2026-10-30"
JANELA_V = 26


class FonteMin:
    """Adaptador mínimo PIT -> motor (independente de etapa0/rodar.py)."""

    def __init__(self, p):
        self.p = p

    def sessoes(self, a, b):
        return self.p.sessoes(a, b)

    def fins_de_mes(self, a, b):
        return self.p.fins_de_mes(a, b)

    def preco(self, isin, d):
        return self.p.preco(isin, d) if isin else (None, None)

    def negocio(self, isin, d, compra=False):
        return self.p.negocio(isin, d, compra) if isin else None

    def cdi_taxas(self, a, b):
        return self.p.cdi_taxas(a, b)

    def eventos(self):
        return self.p.eventos("2008-01-01", "2099-12-31")

    def saidas(self):
        return list(self.p.saidas().values())

    def empresa(self, isin):
        return self.p.empresa_do_isin(isin)


class SinaisStub:
    def __init__(self, so, reviews, V):
        self.so, self.reviews, self.Vd = so, reviews, V

    def review(self, ano):
        return self.reviews.get(ano, {})

    def V(self, d, cd):
        return self.Vd.get((d, cd))

    def setor(self, cd, d):
        return self.so.setor(cd, d)


def junho_ate(p, t):
    js = [d for d in p.fins_de_mes("2018-01-01", t) if d[5:7] == "06"]
    return js[-1] if js else None


def por_empresa(p, cd, t):
    out = {}
    L = p.ultimo_exercicio(cd, t)
    out["documentos"] = [(r["doc"], r["dt_refer"], r["dt_receb"], r["id"]) for r in p.documentos(cd, t)]
    out["n_dfp"] = p.n_dfp(cd, t)
    out["L"] = L
    out["anual"] = {a: p.anual(cd, a, t) for a in range(L - 5, L + 1)} if L else None
    out["ttm"] = p.ttm(cd, t)
    out["ttm_sem_comp"] = p.ttm(cd, t, permite_comparativo=False)
    out["balanco"] = p.balanco(cd, t)
    out["j2"] = p.j2(cd, t)
    out["registro"] = p.registro(cd, t)
    out["unit"] = p.unit_composicao(cd, t)
    out["unit_hist"] = p.unit_historico(cd, t)
    out["acoes"] = p.acoes_circulacao(cd, t)
    out["mc"] = p.mc(cd, t)
    out["eventos"] = [(e["kind"], e["ex"], e.get("isin"), e.get("factor"), e.get("amount"), e.get("ratio"),
                       e.get("status")) for e in p.eventos_conhecidos(t, cd)]
    out["saidas"] = sorted((k, sorted(v.items())) for k, v in p.saidas(t).items() if v["cd_cvm"] == cd)
    out["saida_empresa"] = p.saida_empresa(cd, t)
    return norm(out)


def macro(p, t):
    return norm({"ipca": p.ipca(t), "limiar": p.limiar_liquidez(t), "taxas": p.taxas(t)})


class Avaliador:
    """Calcula tudo o que se compara, numa base. Os painéis da base original ficam em cache entre datas."""

    def __init__(self, p):
        self.p = p
        self.so = SinaisV21(p, "uniao")
        self._painel = {}

    def painel(self, d):
        if d not in self._painel:
            self._painel[d] = self.so.painel(d)
        return self._painel[d]

    def tudo(self, t, alvos, mes_fim):
        p, so = self.p, self.so
        r = {"universo": norm(p.universo(t)), "macro": macro(p, t)}
        r["empresas"] = norm({cd: por_empresa(p, cd, t) for cd in alvos})
        r["instrumento_v21"] = norm({cd: so.instrumento(cd, t) for cd in alvos})
        r["revisao_t"] = norm(so.revisao(t))
        meses = p.fins_de_mes("2013-06-28", t)[-JANELA_V:]      # insumo de sinal (v2.1: histórico desde 2013)
        paineis = []
        for d in meses:
            paineis.extend(self.painel(d))
        V = so.v_scores(paineis)
        r["paineis"] = norm(paineis)
        r["V"] = norm({"%s|%s" % k: v for k, v in V.items()})
        r["proventos_pagos"] = norm({cd: [(e["kind"], e["ex"], e["pay"]) for e in
                                          p.proventos_pagos("2008-01-01", t, cd)] for cd in alvos})
        if mes_fim:
            R = junho_ate(p, t)
            rv = so.revisao(R) if R and R != t else so.revisao(t)
            stub = SinaisStub(so, {int(R[:4]): rv}, V)
            dec = {}
            for modo in ("fechamento_t", "secao31"):
                prm = ParamsV21(inicio=t, fim=p.sessoes(t, None)[min(40, len(p.sessoes(t, None)) - 1)], execucao=modo)
                m = Motor(FonteMin(p), stub, prm)
                m.S9 = {c: x["S9"] for c, x in rv.items()}
                m.U = {c for c, x in rv.items() if x["ok"]}
                m.inst = {c: x["instrumento"] for c, x in rv.items() if x.get("instrumento")}
                m._fim_de_mes(0, t)
                d_ = {"alvo": m.alvo, "ordens": [(o.cd, o.isin, o.lado, o.valor) for o in m.ordens]}
                if modo == "fechamento_t":
                    m._executa(0, t)
                    d_["fills_em_t"] = m.fills
                    d_["pendentes"] = [(o.cd, o.isin, o.valor) for o in m.ordens]
                dec[modo] = d_
            r["decisao"] = norm(dec)
        return r


def sorteia(p, n_datas, semente, k):
    rnd = random.Random(semente)
    fins = p.fins_de_mes(INI, FIM)
    junhos = [d for d in fins if d[5:7] == "06"]
    outros_fins = [d for d in fins if d[5:7] != "06"]
    n_fim = n_datas // 2
    datas = rnd.sample(junhos, 2) + rnd.sample(outros_fins, n_fim - 2)
    sess = [s for s in p.sessoes(INI, FIM) if s not in set(fins)]
    datas += rnd.sample(sess, n_datas - n_fim)
    pares = []
    for t in sorted(datas):
        U = p.universo(t)
        dentro = sorted(cd for cd, m in U.items() if isinstance(cd, int) and m.incluida)
        fora = sorted(cd for cd, m in U.items() if isinstance(cd, int) and not m.incluida)
        alvos = rnd.sample(dentro, min(k - 1, len(dentro))) + rnd.sample(fora, 1)
        pares.append((t, alvos))
    return pares


def main():
    n_datas = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    semente = int(sys.argv[2]) if len(sys.argv) > 2 else 141010
    k = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    orig = PIT()
    av0 = Avaliador(orig)
    pares = sorteia(orig, n_datas, semente, k)
    fins = set(orig.fins_de_mes(INI, FIM))
    os.makedirs(TMP, exist_ok=True)
    log = open(LOG, "w")
    log.write("semente=%d datas=%d pares=%d\n" % (semente, n_datas, sum(len(a) for _, a in pares)))
    falhas, n_pares, aviso = 0, 0, {}
    for t, alvos in pares:
        t0 = time.time()
        d = os.path.join(TMP, "futuro_%s" % t)
        shutil.rmtree(d, ignore_errors=True)
        copia_bases(d)
        prox = orig.proxima_sessao(t)
        nmod = corrompe(d, t, alvos, prox)
        pert = PIT(base=d)
        av1 = Avaliador(pert)
        mes_fim = t in fins
        a, b = av0.tudo(t, alvos, mes_fim), av1.tudo(t, alvos, mes_fim)
        # controle positivo: 25 pregões depois de t a base corrompida tem de diferir (a corrupção é efetiva)
        t_pos = orig.sess[min(orig.sidx[t] + 25, len(orig.sess) - 1)]
        pos = bool(diff(norm(orig.universo(t_pos)), norm(pert.universo(t_pos)), limite=1)) or \
            any(diff(por_empresa(orig, cd, t_pos), por_empresa(pert, cd, t_pos), limite=1) for cd in alvos)
        log.write("%s controle_positivo t+25=%s difere=%s\n" % (t, t_pos, pos))
        falhas += not pos
        for chave in sorted(a):
            dd = diff(a[chave], b[chave])
            if chave == "proventos_pagos":                      # acessor de diagnóstico, fora das decisões
                if dd:
                    aviso.setdefault(chave, []).append((t, dd[:2]))
                continue
            if chave == "empresas":
                for cd in alvos:
                    de = diff(a[chave][str(cd)], b[chave][str(cd)])
                    n_pares += 1
                    st = "ok" if not de else "DIFERENTE"
                    falhas += bool(de)
                    log.write("%s cd=%-6s %s%s\n" % (t, cd, st, "" if not de else " " + json.dumps(de, default=str)[:900]))
            elif dd:
                falhas += 1
                log.write("%s %s DIFERENTE %s\n" % (t, chave, json.dumps(dd, default=str)[:1500]))
        dec = a.get("decisao", {}).get("fechamento_t", {})
        log.write("%s resumo: mes_fim=%s alvos=%s universo=%d incluidas=%d revisao_ok=%d linhas_painel=%d notas_V=%d "
                  "alvo=%d ordens=%d fills_t=%d linhas_corrompidas=%d (%.0fs)\n" % (
                      t, mes_fim, alvos, len(a["universo"]), sum(1 for m in a["universo"].values() if m.get("incluida")),
                      sum(1 for x in a["revisao_t"].values() if x.get("ok")), len(a["paineis"]), len(a["V"]),
                      len(dec.get("alvo", {})), len(dec.get("ordens", [])), len(dec.get("fills_em_t", [])),
                      sum(nmod.values()), time.time() - t0))
        log.write("%s corrupcao: %s\n" % (t, json.dumps(nmod, sort_keys=True)))
        log.flush()
        del pert, av1
        shutil.rmtree(d, ignore_errors=True)
    log.write("TOTAL: %d pares (empresa, data); %d datas; %d diferenças\n" % (n_pares, len(pares), falhas))
    for k_, v in aviso.items():
        log.write("AVISO %s difere em %d datas: %s\n" % (k_, len(v), json.dumps(v, default=str)[:1500]))
    log.close()
    print(open(LOG).read())
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
