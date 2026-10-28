# PersonalBB starter notebook (marimo): price chart + returns for one ticker.
# Open from the terminal with `NB` or run: uvx marimo edit notebooks/price_returns.py
# Reads prices through the running worker's API with notebooks/pbb.py, or the local store read-only
# through personalbb_worker.research when the worker is not running (stdlib only; no pandas/plotting
# packages needed: the chart is plain SVG).
import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import math
    import sys
    from pathlib import Path

    try:
        _root = Path(__file__).resolve().parents[1]
    except NameError:  # some runners do not define __file__; the launcher sets cwd=notebooks/
        _root = Path.cwd().parent
    sys.path.insert(0, str(_root / "sidecar" / "src"))
    sys.path.insert(0, str(_root / "notebooks"))
    import marimo as mo
    import pbb  # HTTP client for the running worker (notebooks/pbb.py, stdlib only)
    from personalbb_worker import research as r  # offline fallback + snapshot manifest

    nb_dir = _root / "notebooks"
    return math, mo, nb_dir, pbb, r


@app.cell
def _(mo):
    ticker = mo.ui.text(value="DEMO3", label="Ticker")
    start = mo.ui.text(value="", label="InÃ­cio / start (AAAA-MM-DD)")
    adjusted = mo.ui.checkbox(value=True, label="Ajustado por proventos / adjusted")
    mo.hstack([ticker, start, adjusted])
    return adjusted, start, ticker


@app.cell
def _(adjusted, pbb, r, start, ticker):
    # Through the worker API (same bars the terminal shows, refreshed from brapi/COTAHIST); if the
    # worker is not running, read the local store directly instead.
    try:
        bars = pbb.prices(ticker.value, start=start.value or None)
        via = f"API {pbb.base_url()} (pbb)"
    except pbb.WorkerNotRunning:
        bars = r.prices(ticker.value, start=start.value or None, adjusted=adjusted.value)
        via = "banco local / local store (worker parado / not running)"
    closes = [(b.get("adj_close") if adjusted.value else None) or b["close"] for b in bars if b["close"] is not None]
    return bars, closes, via


@app.cell
def _(bars, closes, mo, via):
    def svg_line(values, w=760, h=220, color="#f2a900"):
        if len(values) < 2:
            return "<em>sem dados / no data</em>"
        lo, hi = min(values), max(values)
        span = (hi - lo) or 1
        pts = " ".join(f"{i / (len(values) - 1) * (w - 4) + 2:.1f},{h - 2 - (v - lo) / span * (h - 4):.1f}"
                       for i, v in enumerate(values))
        return (f'<svg width="{w}" height="{h}" style="background:#111;border:1px solid #333">'
                f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.3"/></svg>')

    _src = sorted({b.get("source") or "—" for b in bars})
    mo.vstack([
        mo.md(f"via {via}"),
        mo.md(f"**{len(bars)}** barras / bars Â· {bars[0]['date'] if bars else 'â€”'} â†’ {bars[-1]['date'] if bars else 'â€”'} "
              f"Â· fonte / source: {', '.join(_src) or 'â€”'}"),
        mo.Html(svg_line(closes)),
    ])
    return (svg_line,)


@app.cell
def _(closes, math, mo):
    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    _n = len(rets)
    _mean = sum(rets) / _n if _n else float("nan")
    _vol = math.sqrt(sum((x - _mean) ** 2 for x in rets) / (_n - 1)) if _n > 1 else float("nan")
    _total = closes[-1] / closes[0] - 1 if len(closes) > 1 else float("nan")
    _ann = (1 + _total) ** (252 / _n) - 1 if _n else float("nan")
    _peak, _mdd = float("-inf"), 0.0
    for _c in closes:
        _peak = max(_peak, _c)
        _mdd = min(_mdd, _c / _peak - 1)
    mo.ui.table([
        {"mÃ©trica / metric": "retorno total / total return", "valor": f"{_total:.2%}"},
        {"mÃ©trica / metric": "retorno anualizado / annualised", "valor": f"{_ann:.2%}"},
        {"mÃ©trica / metric": "vol anualizada / annualised vol", "valor": f"{_vol * math.sqrt(252):.2%}"},
        {"mÃ©trica / metric": "drawdown mÃ¡ximo / max drawdown", "valor": f"{_mdd:.2%}"},
        {"mÃ©trica / metric": "dias / days", "valor": str(_n)},
    ], selection=None)
    return (rets,)


@app.cell
def _(mo, rets):
    # Histogram of daily returns (20 buckets), plain SVG.
    if rets:
        _lo, _hi = min(rets), max(rets)
        _k = 20
        _w = ((_hi - _lo) / _k) or 1
        _counts = [0] * _k
        for _x in rets:
            _counts[min(_k - 1, int((_x - _lo) / _w))] += 1
        _m = max(_counts)
        _bars = "".join(f'<rect x="{i * 30 + 2}" y="{150 - c / _m * 140:.1f}" width="26" height="{c / _m * 140:.1f}" '
                        f'fill="#4aa3df"/>' for i, c in enumerate(_counts))
        _out = mo.vstack([mo.md(f"DistribuiÃ§Ã£o dos retornos diÃ¡rios / daily return histogram "
                                f"({_lo:.1%} â€¦ {_hi:.1%})"),
                          mo.Html(f'<svg width="{_k * 30 + 4}" height="152" style="background:#111">{_bars}</svg>')])
    else:
        _out = mo.md("_sem retornos / no returns_")
    _out
    return


@app.cell
def _(mo):
    # Reproducibility: record what data this run saw (row counts, max ingested_at, git SHA).
    snap = mo.ui.run_button(label="Gravar manifesto / write snapshot manifest")
    snap
    return (snap,)


@app.cell
def _(mo, nb_dir, r, snap):
    mo.stop(not snap.value)
    _m = r.snapshot(nb_dir / "snapshots" / "price_returns.json")
    mo.md(f"manifesto gravado / written: `notebooks/snapshots/price_returns.json` Â· git {_m['git_sha'] or 'â€”'}")
    return


if __name__ == "__main__":
    app.run()
