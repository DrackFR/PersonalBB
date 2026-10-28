# PersonalBB starter notebook (marimo): point-in-time fundamentals for one company.
# facts(..., as_of=D) only shows CVM rows whose available_at (DT_RECEB) <= D and,
# per line item, the latest version known at D — what you could have known then.
# Facts are loaded into the store when FA/DESC is opened in the terminal (live mode).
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
    company = mo.ui.text(value="PETR4", label="Ticker ou código CVM / ticker or CVM code")
    stmt = mo.ui.dropdown(["DRE", "BPA", "BPP", "DFC_MI"], value="DRE", label="Demonstração / statement")
    doc = mo.ui.dropdown(["DFP", "ITR"], value="DFP", label="Documento / filing")
    as_of = mo.ui.text(value="", label="Conhecido em / as of (AAAA-MM-DD, vazio = hoje)")
    mo.hstack([company, stmt, doc, as_of])
    return as_of, company, doc, stmt


@app.cell
def _(as_of, company, doc, mo, r, stmt):
    try:
        rows = r.facts(company.value, statement=stmt.value, doc=doc.value, as_of=as_of.value or None)
        _err = None
    except LookupError as e:
        rows, _err = [], str(e)
    mo.md(f"**{len(rows)}** linhas / rows" + (f" · ⚠ {_err}" if _err else ""))
    return (rows,)


@app.cell
def _(mo, rows):
    # Wide view: one row per account, one column per reference date (current-period ordem only).
    _cur = [x for x in rows if (x.get("ordem") or "").upper().startswith("ÚLTIMO") or x.get("ordem") == "ULTIMO"] or rows
    _dates = sorted({x["dt_refer"] for x in _cur})
    _wide = {}
    for _x in _cur:
        _k = (_x["cd_conta"], _x["ds_conta"])
        _wide.setdefault(_k, {"conta": _x["cd_conta"], "descrição": _x["ds_conta"]})[_x["dt_refer"]] = _x["value"]
    _table = sorted(_wide.values(), key=lambda d: [int(p) if p.isdigit() else p for p in d["conta"].split(".")])
    mo.vstack([mo.md(f"Datas de referência / reference dates: {', '.join(_dates) or '—'}"),
               mo.ui.table([t for t in _table if t["conta"].count(".") <= 2], selection=None, page_size=40)])
    return


@app.cell
def _(as_of, company, doc, mo, r, stmt):
    # Restatement check: compare what was known at as_of with what is known today.
    if as_of.value:
        try:
            _then = {(x["dt_refer"], x["cd_conta"]): x["value"] for x in
                     r.facts(company.value, statement=stmt.value, doc=doc.value, as_of=as_of.value)}
            _now = {(x["dt_refer"], x["cd_conta"]): x["value"] for x in
                    r.facts(company.value, statement=stmt.value, doc=doc.value)}
            _diff = [{"dt_refer": k[0], "conta": k[1], "então / then": v, "hoje / now": _now.get(k)}
                     for k, v in _then.items() if _now.get(k) != v]
            _out = mo.vstack([mo.md(f"Reapresentações desde / restated since {as_of.value}: **{len(_diff)}**"),
                              mo.ui.table(_diff, selection=None) if _diff else mo.md("_nenhuma / none_")])
        except LookupError as e:
            _out = mo.md(f"⚠ {e}")
    else:
        _out = mo.md("_Preencha 'as of' para ver reapresentações / fill 'as of' to see restatements_")
    _out
    return


if __name__ == "__main__":
    app.run()
