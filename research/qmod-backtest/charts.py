import json, pickle, sys
sys.path.insert(0, "/home/claude/bt/src")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np
import matplotlib.ticker as mt
import pandas as pd

OUT = "/home/claude/bt/out/fig"
import os; os.makedirs(OUT, exist_ok=True)
S = pickle.load(open("/home/claude/bt/out/sims.pkl", "rb"))
X = json.load(open("/home/claude/bt/out/extra.json"))

SURF, INK, INK2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#8a8984", "#e4e3df"
C1, C2, C3, C4 = "#2a78d6", "#eb6834", "#1baf7a", "#eda100"
plt.rcParams.update({"font.family": "Inter", "font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.facecolor": SURF, "figure.facecolor": SURF,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
                     "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False})


def twr(log):
    r = log.set_index("date").ret.fillna(0.0)
    return (1 + r).cumprod()


def label_end(ax, s, text, color, dy=0):
    ax.annotate(text, (s.index[-1], s.iloc[-1]), xytext=(6, dy), textcoords="offset points", va="center",
                fontsize=8.5, color=INK, fontweight="medium")


runs = {k: v[0] for k, v in S["runs"].items()}
bench = {k: v[0] for k, v in S["bench"].items()}
K = "v2.1 (α=0,7; V≥0,30)"

# 1) crescimento de R$ 1 (TWR)
fig, ax = plt.subplots(figsize=(7.2, 3.6))
series = [(twr(runs[K]), "Modelo v2.1", C1), (twr(bench["Igual-ponderada do universo"]), "Igual-ponderada (mesmo universo)", C2),
          (twr(bench["Ibovespa"]), "Ibovespa", C3)]
br = lambda v: f"{v:.2f}".replace(".", ",")
for s, n, c in series:
    ax.plot(s.index, s.values, color=c, lw=2, label=f"{n} (R$ {br(s.iloc[-1])})")
cd = twr(bench["CDI"])
ax.plot(cd.index, cd.values, color=MUTED, lw=1.5, ls=(0, (4, 3)), label=f"CDI (R$ {br(cd.iloc[-1])})")
ax.axhline(1, color=INK2, lw=0.8)
ax.set_ylabel("Valor de R$ 1 (retorno ponderado no tempo)")
ax.legend(loc="upper left", ncol=2, fontsize=8)
ax.axvline(pd.Timestamp("2026-10-26"), color=MUTED, lw=0.8, ls=":")
ax.text(pd.Timestamp("2026-10-26"), ax.get_ylim()[0] + 0.03, "26/10/2026 ", ha="right", fontsize=7, color=MUTED)
ax.set_xlim(series[0][0].index[0], series[0][0].index[-1] + pd.Timedelta(days=20))
fig.tight_layout(); fig.savefig(f"{OUT}/curva.png", dpi=220); plt.close(fig)

# 2) variantes do modelo
fig, ax = plt.subplots(figsize=(7.2, 3.3))
var = [(K, "v2.1", C1), ("Só qualidade (sem valuation)", "Só qualidade", C2), ("Regra v1 (proporcional à nota)", "Regra v1", C3),
       ("v2.1 + âncora Graham/Bazin", "v2.1 + Graham/Bazin", C4)]
for k, n, c in var:
    s = twr(runs[k]); ax.plot(s.index, s.values, color=c, lw=2, label=f"{n} (R$ {s.iloc[-1]:.2f})".replace(".", ","))
ax.axhline(1, color=INK2, lw=0.8)
ax.set_ylabel("Valor de R$ 1 (TWR)")
ax.legend(loc="upper left", fontsize=8, ncol=2)
fig.tight_layout(); fig.savefig(f"{OUT}/variantes.png", dpi=220); plt.close(fig)

# 3) drawdown
fig, ax = plt.subplots(figsize=(7.2, 2.8))
for log, n, c in [(runs[K], "Modelo v2.1", C1), (bench["Ibovespa"], "Ibovespa", C3), (runs["v2.1 + âncora Graham/Bazin"], "v2.1 + Graham/Bazin", C4)]:
    s = twr(log); dd = s / s.cummax() - 1
    ax.plot(dd.index, dd.values * 100, color=c, lw=1.8, label=n)
ax.axhline(0, color=INK2, lw=0.8)
ax.set_ylabel("Queda desde o pico (%)")
ax.legend(loc="lower left", fontsize=8, ncol=3)
fig.tight_layout(); fig.savefig(f"{OUT}/drawdown.png", dpi=220); plt.close(fig)

# 4) spread por critério
names = {"roe": "1 · ROE > 10%", "dividendos": "2 · Dividendos 4 de 5 anos", "crescimento": "3 · Crescimento real",
         "endividamento": "6 · DL/EBITDA < 2", "blue_chip": "7 · Blue chip", "independencia": "9a · Não estatal",
         "lideranca": "10 · Líder do setor", "idade_empresa": "11 · Mais de 30 anos", "ok": "Elegível (S ≥ +1)"}
cr = [r for r in X["criterios"] if r["criterio"] in names]
cr = sorted(cr, key=lambda r: r["spread_medio"])
fig, ax = plt.subplots(figsize=(7.2, 3.2))
y = np.arange(len(cr))
vals = [r["spread_medio"] * 100 for r in cr]
ax.barh(y, vals, color=C1, height=0.55)
for i, (v, r) in enumerate(zip(vals, cr)):
    ax.text(v + (0.6 if v >= 0 else -0.6), i, (f"{v:+.1f}".replace(".", ",").replace("-", "−") + f" p.p.  ({r['anos_positivos']} de {r['anos']} anos positivos)"),
            va="center", ha="left" if v >= 0 else "right", fontsize=7.5, color=INK)
ax.set_yticks(y, [names[r["criterio"]] for r in cr])
ax.axvline(0, color=INK2, lw=0.9)
ax.set_xlabel("Retorno 12 meses: quem passa − quem não passa (média de 8 revisões, p.p.)")
ax.set_xlim(min(vals) - 17, max(vals) + 17)
ax.grid(axis="y", visible=False)
ax.xaxis.set_major_formatter(mt.FuncFormatter(lambda v, _: f"{v:+.0f}".replace("-", "−") if v else "0"))
fig.tight_layout(); fig.savefig(f"{OUT}/criterios.png", dpi=220); plt.close(fig)
print("ok")
