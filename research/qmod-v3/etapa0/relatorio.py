"""Relatório da etapa 0 (rc6): métricas das 12 configurações registradas, decomposição dados × regras e comparação com o
backtest original da v2.1 e com os benchmarks da seção 14.3. As métricas são as de `qmodv3/benchmarks.metricas`
(definições do relatório da v2.1). Só lê as saídas de `etapa0/rodar.py simular` e `base/benchmarks_resultado.json`.

    python3 etapa0/relatorio.py            # grava base/relatorio_etapa0.md e base/etapa0_resultado.json
"""
import glob
import json
import os
import pickle
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path[:0] = [AQUI, os.path.join(RAIZ, "pipeline"), RAIZ]
import trava  # noqa: E402
from qmodv3 import benchmarks as B  # noqa: E402

SAIDA = os.path.join(AQUI, "saida")
BASE = os.path.join(RAIZ, "base")

# Backtest original da v2.1 (docs/qmod-backtest-v2.1.pdf, seção 5.1; universo de 114 empresas listadas hoje, brapi)
V21_ORIGINAL = {
    "v2.1 (backtest original)": dict(cagr=0.102, vol=0.218, sharpe=0.15, maxdd=-0.355, tir=0.059, final=128618),
    "Igual-ponderada do universo (original)": dict(cagr=0.129, vol=0.248, sharpe=0.26, maxdd=-0.374, tir=0.072,
                                                   final=135844),
    "Ibovespa (original)": dict(cagr=0.106, vol=0.214, sharpe=0.16, maxdd=-0.370, tir=0.091, final=147547),
    "CDI (original)": dict(cagr=0.094, vol=0.012, sharpe=0.0, maxdd=0.0, tir=0.112, final=161406),
}

ADAPT = ("codigo_periodo_inteiro", "capex_zero", "bancos_v21", "sem_units")
NOME_ADAPT = {"codigo_periodo_inteiro": "(a) código pelos 63 pregões", "capex_zero": "(b) capex ausente fica ausente",
              "bancos_v21": "(c) bancos só pelo lucro", "sem_units": "(d) universo com units"}


def tag(estimados="base", saida="base", execucao="fechamento_t", momento="data_limite", desfeitas=()):
    t = "_".join(["uniao", estimados, saida, execucao, momento] + (["+".join(desfeitas)] if desfeitas else []))
    return os.path.join(SAIDA, "etapa0_%s.pkl" % t)


def configuracoes():
    lit = ADAPT
    out = [("0", "Adaptada (resultado da etapa 0)", tag()),
           ("1", "Literal (v2.1 sem as quatro adaptações)", tag(desfeitas=lit))]
    for i, a in enumerate(ADAPT):
        des = tuple(x for x in ADAPT if x != a)
        out.append((str(2 + i), "Literal + %s" % NOME_ADAPT[a], tag(desfeitas=des)))
    out += [("6", "Adaptada, execução da seção 3.1", tag(execucao="secao31")),
            ("7", "Adaptada, estimados a 50%", tag(estimados="50")),
            ("8", "Adaptada, estimados a zero", tag(estimados="zero")),
            ("9", "Adaptada, pagamento na data presumida", tag(momento="presumido")),
            ("10", "Adaptada, saídas sem documento: pessimista", tag(saida="pess")),
            ("11", "Adaptada, saídas sem documento: otimista", tag(saida="otim"))]
    return out


def _pct(x, d=1):
    return "—" if x is None else (("%." + str(d) + "f%%") % (100 * x)).replace(".", ",")


def main():
    ver = trava.checa_liberacao()
    bj = json.load(open(os.path.join(BASE, "benchmarks_resultado.json"), encoding="utf-8"))
    cdi = [{"t": x["t"], "r": x["r"]} for x in bj["series"]["CDI"]]
    ew = [{"t": x["t"], "r": x["r"]} for x in bj["series"]["EW PIT (base)"]]
    res = {"registro": ver, "configuracoes": {}}
    linhas = []
    for num, nome, arq in configuracoes():
        if not os.path.exists(arq):
            sys.exit("falta a saída da configuração %s (%s): %s" % (num, nome, arq))
        d = pickle.load(open(arq, "rb"))
        assert tuple(d["registro"]) == tuple(ver), (arq, d["registro"], ver)
        m = B.metricas_motor(d["log"], cdi, bench=ew)
        fr = B.fracao_acoes_motor(d["log"])
        L = d["log"]
        r = dict(nome=nome, arquivo=os.path.basename(arq), cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                 maxdd=m["maxdd"], tir=m["tir"], final=m["patrimonio_final"], exc=m["excesso"]["excesso_aa"],
                 exc_t=m["excesso"]["t"], n_medio=sum(x["n"] for x in L) / len(L),
                 caixa_medio=1 - sum(fr.values()) / len(fr), fills=len(d["fills"]),
                 nao_validada=len(d["flags"].get("nao_validada", ())) if hasattr(d["flags"].get("nao_validada", ()), "__len__") else d["flags"].get("nao_validada"),
                 caixa_estimado=d.get("caixa_estimado"), olha_a_frente=d.get("olha_a_frente"),
                 momento_efetivo=d.get("momento_pagamento_efetivo"))
        res["configuracoes"][num] = r
        linhas.append((num, r))
    # decomposição: literal -> + cada adaptação -> adaptada
    c = res["configuracoes"]
    dec = {"original_v21": V21_ORIGINAL["v2.1 (backtest original)"]["cagr"], "literal": c["1"]["cagr"],
           "adaptada": c["0"]["cagr"]}
    dec["efeito_dados"] = dec["literal"] - dec["original_v21"]
    dec["efeito_regras"] = dec["adaptada"] - dec["literal"]
    dec["isoladas"] = {a: c[str(2 + i)]["cagr"] - dec["literal"] for i, a in enumerate(ADAPT)}
    dec["interacao"] = dec["efeito_regras"] - sum(dec["isoladas"].values())
    res["decomposicao_cagr"] = dec
    res["benchmarks"] = bj["metricas"]
    json.dump(res, open(os.path.join(BASE, "etapa0_resultado.json"), "w", encoding="utf-8"), ensure_ascii=False,
              indent=1, default=str)

    w = []
    w.append("# Etapa 0: v2.1 adaptada à base histórica corrigida (resultado)\n")
    w.append("Especificação %s, SHA-256 `%s` (conferido pelo registro). Período jun/2018–out/2026, R$ 1.000 por mês. "
             "Métricas como no relatório da v2.1 (`qmodv3/benchmarks.metricas`). Excesso contra a igual-ponderada "
             "point-in-time (EW), média mensal × 12, com a estatística t.\n" % ver)
    w.append("## Configurações registradas\n")
    w.append("| # | Configuração | CAGR (TWR) | Vol. | Sharpe | Queda máx. | TIR | Patrimônio final | Excesso vs EW (t) "
             "| Empresas (média) | Caixa médio |")
    w.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for num, r in linhas:
        w.append("| %s | %s%s | %s | %s | %s | %s | %s | R$ %s | %s (%s) | %.0f | %s |" % (
            num, r["nome"], " *(olha à frente)*" if r["olha_a_frente"] else "", _pct(r["cagr"]), _pct(r["vol"]),
            ("%.2f" % r["sharpe"]).replace(".", ","), _pct(r["maxdd"]), _pct(r["tir"]),
            "{:,.0f}".format(r["final"]).replace(",", "."), _pct(r["exc"]), ("%.2f" % r["exc_t"]).replace(".", ","),
            r["n_medio"], _pct(r["caixa_medio"])))
    w.append("\n## Decomposição (CAGR)\n")
    w.append("| Passo | CAGR | Diferença |")
    w.append("|---|---:|---:|")
    w.append("| v2.1 original (base antiga, universo de hoje) | %s | — |" % _pct(dec["original_v21"]))
    w.append("| v2.1 literal na base corrigida | %s | %s (dados, eventos, saídas, universo point-in-time) |" % (
        _pct(dec["literal"]), _pct(dec["efeito_dados"], 2)))
    for a in ADAPT:
        w.append("| literal + %s | — | %s |" % (NOME_ADAPT[a], _pct(dec["isoladas"][a], 2)))
    w.append("| interação entre as adaptações | — | %s |" % _pct(dec["interacao"], 2))
    w.append("| **v2.1 adaptada (etapa 0)** | **%s** | %s (regras) |" % (_pct(dec["adaptada"]), _pct(dec["efeito_regras"], 2)))
    w.append("\nA diferença entre a original e a literal mistura a base nova (universo point-in-time com empresas que "
             "saíram, eventos e saídas reconstruídos, preços do COTAHIST) e a execução; nenhuma parte é atribuída só aos "
             "dados.\n")
    w.append("## Benchmarks (mesmos aportes)\n")
    w.append("| Benchmark | CAGR | Vol. | Sharpe | Queda máx. | TIR | Patrimônio final |")
    w.append("|---|---:|---:|---:|---:|---:|---:|")
    for k, m in bj["metricas"].items():
        w.append("| %s | %s | %s | %s | %s | %s | R$ %s |" % (k, _pct(m["cagr"]), _pct(m["vol"]), ("%.2f" % m["sharpe"]).replace(".", ","),
                                                             _pct(m["maxdd"]), _pct(m["tir"]),
                                                             "{:,.0f}".format(m["patrimonio_final"]).replace(",", ".")))
    for k, m in V21_ORIGINAL.items():
        w.append("| %s | %s | %s | %s | %s | %s | R$ %s |" % (k, _pct(m["cagr"]), _pct(m["vol"]), ("%.2f" % m["sharpe"]).replace(".", ","),
                                                             _pct(m["maxdd"]), _pct(m["tir"]),
                                                             "{:,.0f}".format(m["final"]).replace(",", ".")))
    ce = c["0"]["caixa_estimado"] or {}
    w.append("\n## Caixa de proventos estimados (configuração 0)\n")
    w.append("Créditos estimados: R$ %.0f (%s dos aportes; %s dos proventos). Compras financiadas por eles: %s. Fração "
             "máxima do patrimônio: %s." % (ce.get("creditos_estimados", 0), _pct(ce.get("creditos_estimados_sobre_aportes")),
                                            _pct(ce.get("creditos_estimados_sobre_proventos")),
                                            _pct(ce.get("compras_caixa_estimado_frac")), _pct(ce.get("frac_W_max"), 2)))
    open(os.path.join(BASE, "relatorio_etapa0.md"), "w", encoding="utf-8").write("\n".join(w) + "\n")
    print("\n".join(w))


if __name__ == "__main__":
    main()
