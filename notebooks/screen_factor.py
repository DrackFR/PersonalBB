# PersonalBB starter notebook (marimo): screen + single-factor sketch.
# Uses the per-company metrics behind EQS (screen_metric, built when EQS runs for
# a year) and the stored daily prices to rank companies by one metric and compare
# next-period returns of the top vs bottom bucket. A sketch, not a backtest:
# no survivorship control, costs or PIT universe beyond the metric's available_at.
import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import sys
    from pathlib import Path

    try:
        _root = Path(__file__).resolve().parents[1]
    except NameError:  # the launcher sets cwd=notebooks/
        _root = Path.cwd().parent
    sys.path.insert(0, str(_root / "sidecar" / "src"))
    import marimo as mo
    from personalbb_worker import research as r
    return mo, r


@app.cell
def _(mo):
    import datetime as _dt

    year = mo.ui.number(start=2010, stop=_dt.date.today().year, value=_dt.date.today().year - 1, label="Exercício / fiscal year")
    year
    return (year,)


@app.cell
def _(mo, r, year):
    universe = r.screen_metrics(year.value)
    metric_names = sorted({k for u in universe for k, v in u.items() if isinstance(v, (int, float))
                           and k not in ("year",)})
    mo.md(f"**{len(universe)}** companhias / companies · métricas / metrics: {', '.join(metric_names) or '— (rode EQS no terminal / run EQS first)'}")
    return metric_names, universe


@app.cell
def _(metric_names, mo):
    metric = mo.ui.dropdown(metric_names or ["—"], value=(metric_names or ["—"])[0], label="Fator / factor")
    expr_min = mo.ui.number(start=0, stop=1e12, value=0, label="receita mínima / min revenue")
    mo.hstack([metric, expr_min])
    return expr_min, metric


@app.cell
def _(expr_min, metric, mo, universe):
    ranked = sorted([u for u in universe if isinstance(u.get(metric.value), (int, float))
                     and (u.get("receita") or 0) >= expr_min.value], key=lambda u: u[metric.value], reverse=True)
    mo.ui.table([{"cd_cvm": u["cd_cvm"], "nome": u["name"], metric.value: u[metric.value],
                  "disponível / available": u.get("available_at")} for u in ranked], selection=None, page_size=25)
    return (ranked,)


@app.cell
def _(mo, r, ranked, year):
    # Top vs bottom quintile: price return over the year after the fiscal year,
    # using the first ticker found for each CVM code that has stored prices.
    def _ticker_for(cd):
        with r.connect() as _c:
            _t = _c.execute("SELECT s.ticker FROM security s JOIN price_bar p ON p.ticker = s.ticker "
                            "WHERE s.cd_cvm=? GROUP BY s.ticker ORDER BY COUNT(*) DESC LIMIT 1", (cd,)).fetchone()
        return _t[0] if _t else None

    def _ret(tk):
        _b = r.prices(tk, start=f"{year.value + 1}-04-01", end=f"{year.value + 2}-03-31")
        return _b[-1]["close"] / _b[0]["close"] - 1 if len(_b) > 20 else None

    _q = max(1, len(ranked) // 5)
    _rows = []
    for _bucket, _names in (("topo / top", ranked[:_q]), ("base / bottom", ranked[-_q:])):
        _rs = [x for x in (_ret(t) for t in (_ticker_for(u["cd_cvm"]) for u in _names) if t) if x is not None]
        _rows.append({"bucket": _bucket, "n": len(_rs),
                      "retorno médio / mean return": f"{sum(_rs) / len(_rs):.2%}" if _rs else "—"})
    mo.vstack([mo.md("Retorno de preço abr/A+1 → mar/A+2 / price return Apr Y+1 → Mar Y+2 (sem proventos / ex-dividends)"),
               mo.ui.table(_rows, selection=None)])
    return


if __name__ == "__main__":
    app.run()
