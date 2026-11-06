"""Gera o relatório (Markdown → PDF via pandoc/xelatex) a partir dos resultados do backtest."""
import hashlib, json, pickle, subprocess, sys
sys.path.insert(0, "/home/claude/bt/src")
import numpy as np
import pandas as pd
from analysis import S, stats, excess

X = json.load(open("/home/claude/bt/out/extra.json"))
rv = pd.read_csv("/home/claude/bt/out/reviews.csv", dtype={"cd": str})
runs = {k: v[0] for k, v in S["runs"].items()}
bench = {k: v[0] for k, v in S["bench"].items()}
K = "v2.1 (α=0,7; V≥0,30)"
ORDER = [K, "Só qualidade (sem valuation)", "Regra v1 (proporcional à nota)", "v2.1 + âncora Graham/Bazin",
         "Igual-ponderada do universo", "Igual-ponderada só das elegíveis", "Igual-ponderada só das não elegíveis",
         "Universo ponderado por valor de mercado", "Ibovespa", "CDI"]
ALL = {**runs, **bench}
SEP = pd.Timestamp("2026-09-30")


def pct(x, d=1, sign=False):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    if abs(x) < 0.5 * 10 ** (-d - 2):
        x = 0.0
    s = f"{x * 100:+.{d}f}" if sign else f"{x * 100:.{d}f}"
    return s.replace(".", ",").replace("-", "−") + "%"


def num(x, d=2, sign=False):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    s = f"{x:+,.{d}f}" if sign else f"{x:,.{d}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".").replace("-", "−")


def brl(x):
    return "R$ " + num(x, 0)


def metrics_table(end):
    rows = ["| Estratégia | CAGR (TWR) | Volatilidade | Sharpe (vs CDI) | Queda máxima | TIR do investidor | Patrimônio final | Nº médio de empresas | Caixa médio |",
            "|------------------|-----:|-----:|-----:|-----:|-----:|------:|-----:|-----:|"]
    for k in ORDER:
        s = stats(ALL[k], end)
        n = "—" if np.isnan(s["n_medio"]) else num(s["n_medio"], 0)
        cx = "—" if k in bench else pct(s["caixa_medio"], 0)
        if k == "Igual-ponderada do universo" and "IGUAL" not in "".join(rows):
            rows.append("| *Comparativos (mesmos aportes)* | | | | | | | | |")
        nm = f"**{k}**" if k == K else k
        rows.append(f"| {nm} | {pct(s['cagr'])} | {pct(s['vol'])} | {num(s['sharpe'])} | {pct(s['maxdd'])} | {pct(s['mwr'])} | {brl(s['final'])} | {n} | {cx} |")
    s0 = stats(ALL[K], end)
    return "\n".join(rows), s0


def excess_table(end):
    ew = bench["Igual-ponderada do universo"]
    ib = bench["Ibovespa"]
    rows = ["| Estratégia | vs igual-ponderada: excesso a.a. | erro de acompanhamento | t | meses melhores | vs Ibovespa: excesso a.a. | t |",
            "|------------------|------:|------:|----:|------:|------:|----:|"]
    for k in ORDER[:4]:
        a, b = excess(runs[k], ew, end), excess(runs[k], ib, end)
        rows.append(f"| {k} | {pct(a['excesso_aa'], 1, True)} | {pct(a['te'])} | {num(a['t'])} | {pct(a['hit'], 0)} | {pct(b['excesso_aa'], 1, True)} | {num(b['t'])} |")
    return "\n".join(rows)


def sub_table():
    per = [("2018-07-01", "2021-12-31", "jul/2018–dez/2021"), ("2022-01-01", "2026-09-30", "jan/2022–set/2026"),
           ("2026-10-01", "2026-10-31", "out/2026")]
    rows = ["| Estratégia | " + " | ".join(p[2] for p in per) + " |", "|--------------|" + "----:|" * len(per)]
    for k in ORDER:
        r = ALL[k].set_index("date").ret.dropna()
        cells = []
        for a, b, lab in per:
            x = r.loc[a:b]
            v = (1 + x).prod() - 1 if lab == "out/2026" else (1 + x).prod() ** (12 / len(x)) - 1
            cells.append(pct(v))
        rows.append(f"| {k} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def annual_table():
    ys = sorted({int(y) for v in X["anual"].values() for y in v})
    rows = ["| Estratégia | " + " | ".join(("2018*" if y == 2018 else "2026*" if y == 2026 else str(y)) for y in ys) + " |",
            "|----------------|" + "---:|" * len(ys)]
    for k in ORDER:
        d = X["anual"][k]
        rows.append(f"| {k} | " + " | ".join(pct(d.get(str(y)), 0) for y in ys) + " |")
    return "\n".join(rows)


def grid_table():
    rows = []
    for name, (cfg, (log, _)) in S["grid"].items():
        s = stats(log)
        rows.append((cfg, s))
    rows.sort(key=lambda r: -r[1]["sharpe"])
    out = ["| # | Forma | α | V mínimo | Teto Graham/Bazin | CAGR | Volatilidade | Sharpe | Queda máxima | Caixa médio |",
           "|---:|---|---:|---:|---|---:|---:|---:|---:|---:|"]
    for i, (c, s) in enumerate(rows, 1):
        mark = " ◀ padrão" if (c.form == "add" and c.alpha == 0.7 and c.vmin == 0.3 and not c.anchor) else ""
        out.append(f"| {i} | {'aditiva' if c.form == 'add' else 'multiplicativa'} | {num(c.alpha, 1) if c.form == 'add' else '—'} | "
                   f"{num(c.vmin, 1)} | {'ligado' if c.anchor else 'desligado'} | {pct(s['cagr'])} | {pct(s['vol'])} | {num(s['sharpe'])}{mark} | {pct(s['maxdd'])} | {pct(s['caixa_medio'], 0)} |")
    ew = stats(bench["Igual-ponderada do universo"])
    return "\n".join(out), len(rows), ew


def criteria_table():
    names = {"roe": "1 · ROE mediano 5 anos > 10%", "dividendos": "2 · Proventos em ≥ 4 de 5 anos",
             "crescimento": "3 · CAGR real 5 anos > 0", "setor_centenario": "4 · Setor centenário",
             "endividamento": "6 · DL/EBITDA < 2 em 5 anos", "blue_chip": "7 · Blue chip",
             "independencia": "9a · Controle não estatal", "lideranca": "10 · Maior receita do setor",
             "idade_empresa": "11 · Fundada há ≥ 30 anos", "ok": "Elegível (S₉ ≥ +1, ≤ 2 sem dado)"}
    out = ["| Critério | Passam (média) | Diferença média de retorno em 12 meses | Revisões com diferença positiva |", "|---|---:|---:|---:|"]
    for r in X["criterios"]:
        sp = "não testável (quase todas passam)" if r["anos"] == 0 else pct(r["spread_medio"], 1, True)
        out.append(f"| {names[r['criterio']]} | {r['passam']} | {sp} | {r['anos_positivos']} de {r['anos']} |")
    fx = ["| Faixa de nota (S₉) | Retorno médio 12m | Mediana 12m | Observações |", "|---|---:|---:|---:|"]
    for r in X["faixas"]:
        fx.append(f"| {r['faixa']} | {pct(r['mean'])} | {pct(r['median'])} | {r['count']} |")
    return "\n".join(out), "\n".join(fx)


def top_table():
    top = json.load(open("/home/claude/bt/out/top.json"))
    out = ["| Ação | Retorno total jun/2018–out/2026 | Elegível em 2018? | Nota S₉ em 2018 |", "|---|---:|---|---:|"]
    for t in top:
        out.append(f"| {t['ticker']} | {num(t['mult'], 1)}× | {'sim' if t['eleg2018'] else 'não'} | {num(t['S9'], 0, True)} |")
    return "\n".join(out)


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


full, s_full = metrics_table(None)
sep, s_sep = metrics_table(SEP)
ex_full, ex_sep = excess_table(None), excess_table(SEP)
grid, n_grid, ew_full = grid_table()
crit, faixas = criteria_table()
vt = X["v_terciles"]
el = X["elegiveis_por_ano"]
gir = X["giro"][K]
s_ib, s_ew, s_cdi = stats(bench["Ibovespa"]), stats(bench["Igual-ponderada do universo"]), stats(bench["CDI"])
s_q, s_v1, s_anc = stats(runs["Só qualidade (sem valuation)"]), stats(runs["Regra v1 (proporcional à nota)"]), stats(runs["v2.1 + âncora Graham/Bazin"])
a_ew = excess(runs[K], bench["Igual-ponderada do universo"])
n_comp = len(set(rv.cd))
files = ["build_fund.py", "market.py", "backtest.py", "run.py", "sims.py", "analysis.py", "extra.py", "charts.py", "report.py", "qv2.py"]
hashes = "\n".join(f"| `{f}` | `{sha('/home/claude/bt/src/' + f)}` |" for f in files)
data_hash = sha("/home/claude/bt/out/fund.csv")

T = open("/home/claude/bt/src/report_template.md").read()
vals = dict(
    FULL=full, SEP=sep, EXFULL=ex_full, EXSEP=ex_sep, SUB=sub_table(), ANNUAL=annual_table(), GRID=grid, NGRID=n_grid,
    CRIT=crit, FAIXAS=faixas, HASHES=hashes, DATAHASH=data_hash, NCOMP=n_comp,
    V_CAGR=pct(s_full["cagr"]), EW_CAGR=pct(s_ew["cagr"]), IB_CAGR=pct(s_ib["cagr"]), CDI_CAGR=pct(s_cdi["cagr"]),
    Q_CAGR=pct(s_q["cagr"]), V1_CAGR=pct(s_v1["cagr"]), ANC_CAGR=pct(s_anc["cagr"]),
    V_SH=num(s_full["sharpe"]), EW_SH=num(s_ew["sharpe"]), IB_SH=num(s_ib["sharpe"]), ANC_SH=num(s_anc["sharpe"]),
    V_DD=pct(s_full["maxdd"]), IB_DD=pct(s_ib["maxdd"]), ANC_DD=pct(s_anc["maxdd"]), ANC_VOL=pct(s_anc["vol"]), V_VOL=pct(s_full["vol"]),
    V_CAGR_SEP=pct(s_sep["cagr"]), EW_CAGR_SEP=pct(stats(bench["Igual-ponderada do universo"], SEP)["cagr"]),
    IB_CAGR_SEP=pct(stats(bench["Ibovespa"], SEP)["cagr"]),
    EX_EW=pct(a_ew["excesso_aa"], 1, True), EX_EW_T=num(a_ew["t"]), EX_HIT=pct(a_ew["hit"], 0),
    VT_SPREAD=pct(vt["spread"], 1, True), VT_T=num(vt["t"]), VT_IC=num(vt["ic"], 3), VT_ICT=num(vt["ic_t"]),
    VT_ALTO=pct(vt["alto"]), VT_BAIXO=pct(vt["baixo"]), VT_MEDIO=pct(vt["medio"]), VT_N=vt["meses"],
    EL0=el["2018"], EL1=el["2026"], NMED=num(gir["n_medio"], 0), WMAX=pct(gir["wmax"]), GIRO=pct(gir["giro_vendas_aa"]),
    ANC_CASH=pct(X["giro"]["v2.1 + âncora Graham/Bazin"]["caixa_medio"], 0), ANC_N=num(X["giro"]["v2.1 + âncora Graham/Bazin"]["n_medio"], 0),
    ANC_EX=pct(excess(runs["v2.1 + âncora Graham/Bazin"], bench["Igual-ponderada do universo"])["excesso_aa"], 1, True),
    Q_EX=pct(excess(runs[K], runs["Só qualidade (sem valuation)"])["excesso_aa"], 1, True),
    Q_EX_T=num(excess(runs[K], runs["Só qualidade (sem valuation)"])["t"]),
    SURV=pct(s_ew["cagr"] - s_ib["cagr"], 1, True), TOP=top_table(),
    ELIG_CAGR=pct(stats(bench["Igual-ponderada só das elegíveis"])["cagr"]),
    INEL_CAGR=pct(stats(bench["Igual-ponderada só das não elegíveis"])["cagr"]),
    CAP_CAGR=pct(stats(bench["Universo ponderado por valor de mercado"])["cagr"]),
)
for k, v in vals.items():
    T = T.replace("{{" + k + "}}", str(v))
assert "{{" not in T, T[T.index("{{"):T.index("{{") + 40]
open("/home/claude/bt/out/relatorio.md", "w").write(T)
print("md ok")
