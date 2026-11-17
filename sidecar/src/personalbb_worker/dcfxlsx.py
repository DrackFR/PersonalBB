"""DCF case → Excel model with live formulas (GET /api/dcf/<ticker>/xlsx?<the parameters of /api/dcf/<ticker>/calc>).

The workbook is the same model dcf.py computes, written as formulas over the inputs, so the user can change any
assumption in Excel / LibreOffice and see the value move:

  Assumptions  every input dcf.calc used: settings (terminal method, mid-year, valuation date, base period), the cost
               of capital built from its components (or the rate itself when the user typed it), terminal growth, exit
               multiple, the equity bridge, the per-year drivers and the selected scenario's shifts, the grid steps.
               Yellow fill = an assumption to edit; blue font = a hard-coded number (data from a source, with the
               source and date beside it); black = formula.
  FCF          (FCFF model) history in blue, then the projection: revenue → EBIT → NOPAT → D&A, capex, ΔNWC → FCFF,
               the timing of each period (fraction still ahead of the valuation date, mid-year point), discount factor
               and present value.
  RI           (residual-income model, banks / insurers) book value → net income → dividends → residual income → PV.
  Valuation    sum of PVs, terminal value (Gordon and exit multiple; the selected one), EV → equity → per share →
               upside, implied multiples, and the app's own result beside it as a check.
  Sensitivity  WACC × g and WACC × exit multiple (Ke × g for banks); each cell is a closed-form formula of the model
               (not a data table), so the grid stays live.
  Notes        sources, filings and dates, method, differences from the app, "not a recommendation", generator.

Pure: build(d) takes the dict dcf.calc / dcf.evaluate returns; only h_xlsx does I/O (through dcf.calc).
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone

from . import __version__, dcf
from .docviewer import Raw
from .xlsxw import Formula as F
from .xlsxw import Style, Workbook, abs_cell, cell, excel_date, ref

XLSX_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# File content colours (not UI tokens).
BLUE = "0000FF"
YELLOW = "FFFF99"
HEAD_FILL = "D9E1F2"
SECTION = "1F3864"
TAB_INPUT, TAB_MODEL, TAB_OUT, TAB_NOTES = "FFC000", "4472C4", "70AD47", "A5A5A5"

FMT_MONEY = '#,##0;(#,##0);"-"'
FMT_PS = "#,##0.00;(#,##0.00)"
FMT_PCT = "0.00%"
FMT_MULT = '0.00"x"'
FMT_DATE = "yyyy-mm-dd"
FMT_FRAC = "0.0000"
FMT_NUM = "0.00"

S_TEXT = Style()
S_TITLE = Style(bold=True, size=14)
S_SUB = Style(italic=True, color="595959")
S_HEAD = Style(bold=True, fill=HEAD_FILL, border="bottom", halign="center")
S_HEAD_L = S_HEAD.but(halign="left")
S_SECTION = Style(bold=True, color=SECTION)
S_LABEL = Style(indent=1)
S_LABEL_B = Style(bold=True)
S_NOTE = Style(italic=True, color="595959")
S_WRAP = Style(wrap=True, valign="top")

DRIVER_LABELS = {
    "growth": ("Crescimento da receita", "Revenue growth"),
    "margin": ("Margem EBIT", "EBIT margin"),
    "da": ("D&A (% da receita)", "D&A (% of revenue)"),
    "capex": ("Capex (% da receita)", "Capex (% of revenue)"),
    "nwc": ("Capital de giro (% da receita)", "Working capital (% of revenue)"),
    "tax": ("Alíquota de IR sobre o EBIT", "Tax rate on EBIT"),
    "roe": ("ROE", "ROE"),
    "payout": ("Payout (dividendos + JCP + recompras)", "Payout (dividends + buybacks)"),
}


def _f(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _pct(x):
    x = _f(x)
    return x / 100 if x is not None else None


class _Ctx:
    def __init__(self, d: dict, lang: str):
        self.d, self.en = d, lang == "en"
        self.created = datetime.now(timezone.utc).replace(microsecond=0)

    def L(self, pt: str, en: str) -> str:
        return en if self.en else pt

    def M(self, pair) -> str:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            return str(pair[1] if self.en else pair[0])
        return str(pair)


def _style(kind: str, fmt: str) -> Style:
    """kind: assumption (yellow fill, blue font) | data (blue font) | formula (black)."""
    if kind == "assumption":
        return Style(num_fmt=fmt, fill=YELLOW, color=BLUE)
    if kind == "data":
        return Style(num_fmt=fmt, color=BLUE)
    return Style(num_fmt=fmt)


class _Inputs:
    """The Assumptions sheet, written top-down: A label · B value · C unit · D source · E date."""
    SHEET = "Assumptions"

    def __init__(self, wb: Workbook, c: _Ctx):
        self.c = c
        self.s = wb.add_sheet(self.SHEET, TAB_INPUT)
        self.row = 1
        for col, w in ((1, 46), (2, 16), (3, 12), (4, 70), (5, 12)):
            self.s.width(col, w)

    def text(self, value: str, style: Style = S_TEXT, col: int = 1):
        self.s.set(self.row, col, value, style)
        self.row += 1

    def blank(self, k: int = 1):
        self.row += k

    def section(self, title: str):
        self.blank()
        self.s.set(self.row, 1, title, S_SECTION)
        self.row += 1

    def header(self):
        c = self.c
        for col, h in enumerate((c.L("Item", "Item"), c.L("Valor", "Value"), c.L("Unidade", "Unit"),
                                 c.L("Fonte", "Source"), c.L("Data", "Date")), 1):
            self.s.set(self.row, col, h, S_HEAD if col in (2, 3, 5) else S_HEAD_L)
        self.row += 1

    def put(self, label: str, value, fmt: str, kind: str, unit: str = "", source: str | None = None,
            when: str | None = None) -> str:
        """One input or formula row; returns the absolute cross-sheet reference of the value cell."""
        r = self.row
        self.s.set(r, 1, label, S_LABEL)
        if value is None:
            raise LookupError(f"premissa sem valor: {label} / assumption without a value: {label}")
        self.s.set(r, 2, value, _style(kind, fmt))
        if unit:
            self.s.set(r, 3, unit, S_NOTE)
        if source:
            self.s.set(r, 4, str(source), S_NOTE)
        if when:
            self.s.set(r, 5, str(when)[:10], S_NOTE)
        self.row += 1
        return ref(self.SHEET, r, 2, True, True)


def _src(x: dict | None, c: _Ctx) -> tuple[str, str | None, str]:
    """(source, date, kind) of an input record of dcf (value/source/date/edited)."""
    x = x or {}
    if x.get("edited"):
        return c.L("premissa do usuário", "user assumption"), None, "assumption"
    return str(x.get("source") or "—") + (f" ({x['note']})" if x.get("note") else ""), x.get("date"), "data"


def _scenario_label(c: _Ctx, s: str) -> str:
    return {"bear": c.L("pessimista", "bear"), "base": c.L("base", "base"), "bull": c.L("otimista", "bull")}.get(s, s)


def _head(wb: Workbook, ws_name: str, title: str, sub: str, tab: str):
    s = wb.add_sheet(ws_name, tab)
    s.set(1, 1, title, S_TITLE)
    s.set(2, 1, sub, S_SUB)
    return s


# ------------------------------------------------------------------ FCFF

def _wacc_block(I: _Inputs, c: _Ctx, d: dict, rate_key: str) -> str:
    """Cost-of-capital rows; returns the reference of the rate before the scenario shift (WACC, or Ke for RIM)."""
    sc = d.get("inputs") or {}
    rate = sc.get(rate_key) or {}
    w = d.get("wacc") or {}
    comp = (w.get("inputs") or {})
    val = lambda k: _f((comp.get(k) or {}).get("value"))  # noqa: E731
    target = _f(rate.get("value"))
    if target is None:
        raise LookupError(f"{rate_key} indisponível / {rate_key} unavailable")
    parts = ("rf", "beta", "erp", "crp") + (("kd", "tax", "e", "d") if rate_key == "wacc" else ())
    v = {k: val(k) for k in parts}
    v["crp"] = v.get("crp") or 0.0
    formula_ok = not rate.get("edited") and None not in (v["rf"], v["beta"], v["erp"])
    if formula_ok and rate_key == "wacc":
        e, dd = v["e"], v["d"]
        if e is None or dd is None or e + max(dd, 0) <= 0 or (max(dd, 0) > 0 and None in (v["kd"], v["tax"])):
            formula_ok = False
        else:
            ke = v["rf"] / 100 + v["beta"] * (v["erp"] / 100) + v["crp"] / 100
            dpos = max(dd, 0.0)
            kd_at = (v["kd"] or 0) / 100 * (1 - (v["tax"] or 0) / 100)
            formula_ok = math.isclose(e / (e + dpos) * ke + dpos / (e + dpos) * kd_at, target / 100, rel_tol=1e-9, abs_tol=1e-12)
    elif formula_ok:
        formula_ok = math.isclose(v["rf"] / 100 + v["beta"] * (v["erp"] / 100) + v["crp"] / 100, target / 100,
                                  rel_tol=1e-9, abs_tol=1e-12)
    if not formula_ok:
        s, when, kind = _src(rate, c)
        label = "WACC" if rate_key == "wacc" else c.L("Custo do capital próprio (Ke)", "Cost of equity (Ke)")
        return I.put(label, target / 100, FMT_PCT, kind, "% a.a.", s, when)
    names = {"rf": (c.L("Taxa livre de risco (rf)", "Risk-free rate (rf)"), FMT_PCT, "%"),
             "beta": ("Beta", FMT_NUM, "x"),
             "erp": (c.L("Prêmio de risco de mercado (ERP)", "Equity risk premium (ERP)"), FMT_PCT, "%"),
             "crp": (c.L("Prêmio de risco-país (CRP)", "Country risk premium (CRP)"), FMT_PCT, "%"),
             "kd": (c.L("Custo da dívida antes do IR (Kd)", "Pre-tax cost of debt (Kd)"), FMT_PCT, "%"),
             "tax": (c.L("Alíquota marginal (benefício fiscal da dívida)", "Marginal tax rate (debt shield)"), FMT_PCT, "%"),
             "e": (c.L("Valor de mercado do patrimônio (E)", "Market value of equity (E)"), FMT_MONEY, d.get("currency") or ""),
             "d": (c.L("Dívida (D)", "Debt (D)"), FMT_MONEY, d.get("currency") or "")}
    R = {}
    for k in parts:
        x = comp.get(k) or {}
        value = v[k]
        if value is None:  # kd / tax with no debt: not used
            value = 0.0
        if k not in ("beta", "e", "d"):
            value = value / 100
        s, when, kind = _src(x, c)
        if k == "crp" and _f(x.get("value")) is None:
            s, when, kind = c.L("não informado: 0", "not provided: 0"), None, "assumption"
        R[k] = I.put(names[k][0], value, names[k][1], kind, names[k][2], s, when)
    ke = I.put(c.L("Custo do capital próprio Ke = rf + β × ERP + CRP", "Cost of equity Ke = rf + β × ERP + CRP"),
               F(f"{R['rf']}+{R['beta']}*{R['erp']}+{R['crp']}"), FMT_PCT, "formula", "%")
    if rate_key != "wacc":
        return ke
    kd_at = I.put(c.L("Kd após IR = Kd × (1 − t)", "After-tax Kd = Kd × (1 − t)"), F(f"{R['kd']}*(1-{R['tax']})"), FMT_PCT, "formula", "%")
    we = I.put(c.L("Peso do patrimônio E / (E + D)", "Equity weight E / (E + D)"),
               F(f"{R['e']}/({R['e']}+MAX({R['d']},0))"), FMT_PCT, "formula", "%")
    wd = I.put(c.L("Peso da dívida D / (E + D)", "Debt weight D / (E + D)"),
               F(f"MAX({R['d']},0)/({R['e']}+MAX({R['d']},0))"), FMT_PCT, "formula", "%")
    return I.put(c.L("WACC = We × Ke + Wd × Kd após IR", "WACC = We × Ke + Wd × after-tax Kd"),
                 F(f"{we}*{ke}+{wd}*{kd_at}"), FMT_PCT, "formula", "%")


def _per_year_block(I: _Inputs, c: _Ctx, d: dict, keys: tuple, labels: list[str], shift: dict) -> dict[str, tuple[int, int]]:
    """Per-year drivers: A label · B scenario shift · C unit · D source of the default · F… the base path (fractions).
    Returns key → (row, first year column)."""
    n = len(labels)
    s, r = I.s, I.row
    y0 = 6
    for col, h in ((1, c.L("Premissa por ano", "Driver by year")), (2, c.L("Choque do cenário", "Scenario shift")),
                   (3, c.L("Unidade", "Unit")), (4, c.L("Fonte do padrão", "Default's source"))):
        s.set(r, col, h, S_HEAD if col in (2, 3) else S_HEAD_L)
    for j, lab in enumerate(labels):
        s.set(r, y0 + j, lab, S_HEAD)
        s.width(y0 + j, 12)
    out = {}
    for k in keys:
        r += 1
        drv = (d.get("drivers") or {}).get(k) or {}
        vals = drv.get("values")
        if not vals or len(vals) != n or any(_f(x) is None for x in vals):
            raise LookupError(f"premissa {k} incompleta / assumption {k} incomplete")
        s.set(r, 1, c.L(*DRIVER_LABELS[k]), S_LABEL)
        s.set(r, 2, (_f(shift.get(k)) or 0.0) / 100, _style("assumption", FMT_PCT))
        s.set(r, 3, "%", S_NOTE)
        s.set(r, 4, c.L("premissa do usuário", "user assumption") if drv.get("edited") else str(drv.get("source") or "—"), S_NOTE)
        for j, x in enumerate(vals):
            s.set(r, y0 + j, x / 100, _style("assumption", FMT_PCT))
        out[k] = (r, y0)
    I.row = r + 1
    return out


def _shift_row(I: _Inputs, c: _Ctx, label: str, base_ref: str, shift_val, fmt: str, unit: str, scen: str, name_used: str):
    sh = I.put(c.L(f"Choque do cenário {scen} em {label}", f"{scen} scenario shift to {label}"),
               (_f(shift_val) or 0.0) / (100 if fmt == FMT_PCT else 1), fmt, "assumption", unit)
    used = I.put(c.L(f"{label} usado", f"{label} used"), F(f"{base_ref}+{sh}"), fmt, "formula", unit)
    I.s.wb.define_name(name_used, used)
    return used


def _bridge_inputs(I: _Inputs, c: _Ctx, d: dict, keys: tuple) -> dict[str, str]:
    sc = d.get("inputs") or {}
    cur = d.get("currency") or ""
    meta = {"net_debt": (c.L("Dívida líquida (com arrendamentos)", "Net debt (incl. leases)"), FMT_MONEY, cur, "NetDebt"),
            "minorities": (c.L("Participação de não controladores", "Non-controlling interests"), FMT_MONEY, cur, "Minorities"),
            "nonop": (c.L("Ativos não operacionais (caixa de longo prazo)", "Non-operating assets (long-term cash-like)"), FMT_MONEY, cur, "NonOperating"),
            "equity": (c.L("Patrimônio líquido dos controladores (PL0)", "Shareholders' equity (BV0)"), FMT_MONEY, cur, "BookEquity"),
            "shares": (c.L("Ações (total, sem tesouraria)", "Shares (total, ex-treasury)"), "#,##0", c.L("ações", "shares"), "Shares"),
            "price": (c.L("Preço da ação", "Share price"), FMT_PS, cur, "SharePrice")}
    out = {}
    for k in keys:
        x = sc.get(k) or {}
        s, when, kind = _src(x, c)
        lab, fmt, unit, name = meta[k]
        out[k] = I.put(lab, _f(x.get("value")), fmt, kind, unit, s, when)
        I.s.wb.define_name(name, out[k])
    return out


def _history_entry(d: dict) -> dict:
    st = d.get("settings") or {}
    for p in reversed(d.get("history") or []):
        if p.get("label") == st.get("base_label") and p.get("end") == st.get("base_end"):
            return p
    raise LookupError("período-base não encontrado no histórico / base period not found in the history")


def _build_fcff(wb: Workbook, c: _Ctx, d: dict) -> dict:
    st, sc, val = d["settings"], d.get("inputs") or {}, d["valuation"]
    n, scen, cur = int(st["years"]), st.get("scenario") or "base", d.get("currency") or ""
    shift = (d.get("shifts") or {}).get(scen) or {}
    proj = d.get("projection") or []
    labels = [p["label"] for p in proj]
    if len(labels) != n:
        raise LookupError("projeção incompleta / incomplete projection")
    b0 = _history_entry(d)
    base_end = date.fromisoformat(st["base_end"])
    valdate = date.fromisoformat((d.get("basis") or {}).get("valuation_date") or date.today().isoformat())
    scen_l = _scenario_label(c, scen)

    # ---------------------------------------------------------------- Assumptions
    I = _Inputs(wb, c)
    I.text(f"{d.get('ticker')} — {d.get('name') or ''}".strip(" —"), S_TITLE)
    I.text(c.L(f"Modelo FCFF descontado ao WACC · cenário {scen_l} · moeda {cur} (valores em unidades monetárias)",
               f"FCFF model discounted at the WACC · {scen_l} scenario · currency {cur} (values in currency units)"), S_SUB)
    I.text(c.L("Fundo amarelo = premissa editável · fonte azul = número digitado (dado de fonte, com fonte e data) · preto = fórmula",
               "Yellow fill = editable assumption · blue font = hard-coded number (sourced data, with source and date) · black = formula"), S_NOTE)
    I.section(c.L("Configuração", "Settings"))
    I.header()
    method = I.put(c.L('Valor terminal ("gordon" ou "exit")', 'Terminal value ("gordon" or "exit")'), st.get("tv") or "gordon",
                   "General", "assumption", "", c.L("gordon = perpetuidade; exit = EV/EBITDA × EBITDA do último ano",
                                                    "gordon = perpetuity; exit = EV/EBITDA × final-year EBITDA"))
    mid = I.put(c.L("Convenção de meio do ano", "Mid-year convention"), bool(st.get("mid")), "General", "assumption", "",
                c.L("VERDADEIRO = fluxos no meio do período ainda por vir", "TRUE = flows in the middle of the part of the period ahead"))
    vd = I.put(c.L("Data da avaliação", "Valuation date"), excel_date(valdate), FMT_DATE, "data", "",
               c.L("data-base (asof)" if (d.get("basis") or {}).get("asof") else "dia do cálculo",
                   "as-of date" if (d.get("basis") or {}).get("asof") else "day of the calculation"))
    be = I.put(c.L("Fim do período-base", "Base period end"), excel_date(base_end), FMT_DATE, "data", "",
               f"{b0.get('label')} ({b0.get('doc') or b0.get('kind') or ''})".strip(), b0.get("available_at"))
    rev0 = I.put(c.L("Receita do período-base", "Base-period revenue"), _f(b0.get("revenue")), FMT_MONEY, "data", cur,
                 f"{b0.get('label')} · {b0.get('doc') or ''}".strip(" ·"), b0.get("available_at"))
    nwc0_val = _f(b0.get("nwc"))
    nwc0_row = I.row
    if nwc0_val is not None:
        nwc0 = I.put(c.L("Capital de giro operacional do período-base", "Base-period operating working capital"), nwc0_val,
                     FMT_MONEY, "data", cur, f"{b0.get('label')} · {b0.get('doc') or ''}".strip(" ·"), b0.get("available_at"))
    else:
        nwc0 = None  # written below, once the year-1 driver cell is known
        I.row += 1

    I.section(c.L("Custo de capital", "Cost of capital"))
    I.header()
    w_base = _wacc_block(I, c, d, "wacc")
    w_used = _shift_row(I, c, "WACC", w_base, shift.get("wacc"), FMT_PCT, "%", scen_l, "WACC")

    I.section(c.L("Perpetuidade", "Terminal value"))
    I.header()
    s_g, w_g, k_g = _src(sc.get("g"), c)
    g_base = I.put(c.L("Crescimento na perpetuidade (g)", "Terminal growth (g)"), _pct((sc.get("g") or {}).get("value")),
                   FMT_PCT, "assumption", "%", s_g, w_g)
    g_used = _shift_row(I, c, "g", g_base, shift.get("g"), FMT_PCT, "%", scen_l, "TerminalGrowth")
    s_x, w_x, _ = _src(sc.get("exit"), c)
    x_base = I.put(c.L("Múltiplo de saída EV/EBITDA", "Exit EV/EBITDA multiple"), _f((sc.get("exit") or {}).get("value")),
                   FMT_MULT, "assumption", "x", s_x, w_x)
    x_used = _shift_row(I, c, c.L("múltiplo de saída", "exit multiple"), x_base, shift.get("exit"), FMT_MULT, "x", scen_l, "ExitMultiple")

    I.section(c.L("Ponte para o patrimônio", "Equity bridge"))
    I.header()
    B = _bridge_inputs(I, c, d, ("net_debt", "minorities", "nonop", "shares", "price"))

    I.section(c.L("Grades de sensibilidade (passo)", "Sensitivity grids (step)"))
    I.header()
    sens = d.get("sensitivity") or {}
    wg_rows = (sens.get("wacc_g") or {}).get("rows") or []
    wg_cols = (sens.get("wacc_g") or {}).get("cols") or []
    wx_cols = (sens.get("wacc_exit") or {}).get("cols") or []
    step_w = (wg_rows[1] - wg_rows[0]) if len(wg_rows) > 1 else 1.0
    step_g = (wg_cols[1] - wg_cols[0]) if len(wg_cols) > 1 else 0.5
    xm = _f(val.get("exit"))
    step_x = (wx_cols[1] - wx_cols[0]) if len(wx_cols) > 1 else (1.0 if (xm or 0) >= 6 else 0.5)
    sw = I.put(c.L("Passo do WACC", "WACC step"), step_w / 100, FMT_PCT, "assumption", "p.p.")
    sg = I.put(c.L("Passo do g", "g step"), step_g / 100, FMT_PCT, "assumption", "p.p.")
    sx = I.put(c.L("Passo do múltiplo", "Multiple step"), step_x, FMT_MULT, "assumption", "x")

    I.section(c.L("Premissas operacionais (frações; o cenário soma o choque a cada ano)",
                  "Operating drivers (fractions; the scenario adds its shift to every year)"))
    D = _per_year_block(I, c, d, dcf.DRIVERS, labels, shift)
    if nwc0 is None:
        r_n, c_n = D["nwc"]
        I.s.set(nwc0_row, 1, c.L("Capital de giro do período-base (não reportado: receita × % do ano 1)",
                                 "Base-period working capital (not reported: revenue × year-1 %)"), S_LABEL)
        I.s.set(nwc0_row, 2, F(f"{rev0}*({abs_cell(r_n, c_n)}+{abs_cell(r_n, 2)})"), _style("formula", FMT_MONEY))
        nwc0 = ref(_Inputs.SHEET, nwc0_row, 2, True, True)
    I.s.freeze(1, 2)

    # ---------------------------------------------------------------- FCF
    hist = d.get("history") or []
    fs = _head(wb, "FCF", c.L(f"{d.get('ticker')} — fluxo de caixa livre da firma (FCFF)", f"{d.get('ticker')} — free cash flow to the firm (FCFF)"),
               c.L(f"Histórico em azul (demonstrações); projeção = fórmulas sobre Assumptions · {cur}",
                   f"History in blue (filings); projection = formulas over Assumptions · {cur}"), TAB_MODEL)
    H = len(hist)
    pc0 = 2 + H
    cols = [pc0 + j for j in range(n)]
    fs.width(1, 40)
    for col in range(2, pc0 + n):
        fs.width(col, 14)
    R = dict(head=4, end=5, frac=6, tend=7, t=8, growth=10, rev=11, margin=12, ebit=13, tax=14, taxes=15, nopat=16,
             da_pct=17, da=18, capex_pct=19, capex=20, nwc_pct=21, nwc=22, dnwc=23, fcff=24, ebitda=25,
             df=27, counted=28, pv=29)
    rowlab = {
        "end": c.L("Fim do período", "Period end"),
        "frac": c.L("Fração do período ainda por vir", "Fraction of the period still ahead"),
        "tend": c.L("Anos até o fim do período", "Years to the period end"),
        "t": c.L("Momento do desconto (anos)", "Discount point (years)"),
        "growth": c.L("Crescimento da receita", "Revenue growth"), "rev": c.L("Receita", "Revenue"),
        "margin": c.L("Margem EBIT", "EBIT margin"), "ebit": "EBIT", "tax": c.L("Alíquota de IR", "Tax rate"),
        "taxes": c.L("IR sobre o EBIT", "Taxes on EBIT"), "nopat": "NOPAT = EBIT × (1 − t)",
        "da_pct": c.L("D&A % da receita", "D&A % of revenue"), "da": "D&A",
        "capex_pct": c.L("Capex % da receita", "Capex % of revenue"), "capex": "Capex",
        "nwc_pct": c.L("Capital de giro % da receita", "Working capital % of revenue"),
        "nwc": c.L("Capital de giro operacional", "Operating working capital"), "dnwc": "Δ " + c.L("capital de giro", "working capital"),
        "fcff": "FCFF = NOPAT + D&A − capex − ΔNWC", "ebitda": "EBITDA",
        "df": c.L("Fator de desconto (1 + WACC)^−t", "Discount factor (1 + WACC)^−t"),
        "counted": c.L("FCFF que conta (× fração)", "FCFF counted (× fraction)"), "pv": c.L("Valor presente do FCFF", "Present value of FCFF"),
    }
    fs.set(R["head"], 1, c.L("Linha", "Line"), S_HEAD_L)
    for k, lab in rowlab.items():
        fs.set(R[k], 1, lab, S_LABEL_B if k in ("rev", "ebit", "nopat", "fcff", "pv") else S_LABEL)
    fs.set(R["df"] - 1, 1, c.L("Desconto", "Discounting"), S_SECTION)
    fs.set(R["growth"] - 1, 1, c.L("Operação", "Operations"), S_SECTION)
    # history (blue, hard-coded from the filings)
    hist_fields = {"rev": ("revenue", FMT_MONEY, 1), "growth": ("growth", FMT_PCT, 100), "margin": ("margin", FMT_PCT, 100),
                   "ebit": ("ebit", FMT_MONEY, 1), "tax": ("tax_rate", FMT_PCT, 100), "nopat": ("nopat", FMT_MONEY, 1),
                   "da_pct": ("da_pct", FMT_PCT, 100), "da": ("da", FMT_MONEY, 1), "capex_pct": ("capex_pct", FMT_PCT, 100),
                   "capex": ("capex", FMT_MONEY, 1), "nwc_pct": ("nwc_pct", FMT_PCT, 100), "nwc": ("nwc", FMT_MONEY, 1),
                   "dnwc": ("dnwc", FMT_MONEY, 1), "fcff": ("fcff", FMT_MONEY, 1), "ebitda": ("ebitda", FMT_MONEY, 1)}
    for j, p in enumerate(hist):
        col = 2 + j
        is_base = p is b0
        fs.set(R["head"], col, f"{p.get('label')}" + (c.L(" (base)", " (base)") if is_base else ""), S_HEAD)
        try:
            fs.set(R["end"], col, excel_date(date.fromisoformat(str(p.get("end"))[:10])), _style("data", FMT_DATE))
        except ValueError:
            pass
        for k, (field, fmt, div) in hist_fields.items():
            x = _f(p.get(field))
            if x is not None:
                fs.set(R[k], col, x / div, _style("data", fmt))
    # projection (formulas)
    a_col = lambda k, j: abs_cell(D[k][0], D[k][1] + j)  # noqa: E731
    a_shift = lambda k: abs_cell(D[k][0], 2)  # noqa: E731
    A = lambda a1: f"{_Inputs.SHEET}!{a1}"  # noqa: E731
    for j, col in enumerate(cols):
        x = lambda k, cc=col: cell(R[k], cc)  # noqa: E731
        prev = lambda k, cc=col: cell(R[k], cc - 1)  # noqa: E731
        fs.set(R["head"], col, labels[j], S_HEAD)
        fs.set(R["end"], col, F(f"EDATE({be},{12 * (j + 1)})"), _style("formula", FMT_DATE))
        start = be if j == 0 else prev("end")
        fs.set(R["frac"], col, F(f"MIN(1,MAX(0,({x('end')}-{vd})/MAX(1,{x('end')}-{start})))"), _style("formula", FMT_FRAC))
        fs.set(R["tend"], col, F(x("frac") if j == 0 else f"{prev('tend')}+{x('frac')}"), _style("formula", FMT_FRAC))
        fs.set(R["t"], col, F(f"{x('tend')}-IF({mid},{x('frac')}/2,0)"), _style("formula", FMT_FRAC))
        for k, row_k in (("growth", "growth"), ("margin", "margin"), ("tax", "tax"), ("da", "da_pct"), ("capex", "capex_pct"),
                         ("nwc", "nwc_pct")):
            fs.set(R[row_k], col, F(f"{A(a_col(k, j))}+{A(a_shift(k))}"), _style("formula", FMT_PCT))
        fs.set(R["rev"], col, F(f"{rev0 if j == 0 else prev('rev')}*(1+{x('growth')})"), _style("formula", FMT_MONEY))
        fs.set(R["ebit"], col, F(f"{x('rev')}*{x('margin')}"), _style("formula", FMT_MONEY))
        fs.set(R["taxes"], col, F(f"{x('ebit')}*{x('tax')}"), _style("formula", FMT_MONEY))
        fs.set(R["nopat"], col, F(f"{x('ebit')}*(1-{x('tax')})"), _style("formula", FMT_MONEY))
        fs.set(R["da"], col, F(f"{x('rev')}*{x('da_pct')}"), _style("formula", FMT_MONEY))
        fs.set(R["capex"], col, F(f"{x('rev')}*{x('capex_pct')}"), _style("formula", FMT_MONEY))
        fs.set(R["nwc"], col, F(f"{x('rev')}*{x('nwc_pct')}"), _style("formula", FMT_MONEY))
        fs.set(R["dnwc"], col, F(f"{x('nwc')}-{nwc0 if j == 0 else prev('nwc')}"), _style("formula", FMT_MONEY))
        fs.set(R["fcff"], col, F(f"{x('nopat')}+{x('da')}-{x('capex')}-{x('dnwc')}"), Style(num_fmt=FMT_MONEY, bold=True, border="top"))
        fs.set(R["ebitda"], col, F(f"{x('ebit')}+{x('da')}"), _style("formula", FMT_MONEY))
        fs.set(R["df"], col, F(f"(1+{w_used})^-{x('t')}"), _style("formula", FMT_FRAC))
        fs.set(R["counted"], col, F(f"{x('fcff')}*{x('frac')}"), _style("formula", FMT_MONEY))
        fs.set(R["pv"], col, F(f"{x('fcff')}*{x('frac')}*{x('df')}"), Style(num_fmt=FMT_MONEY, bold=True))
    fs.freeze(R["head"] + 1, 2)
    last, first = cols[-1], cols[0]
    FC = lambda k, col, a=True: ref("FCF", R[k], col, a, a)  # noqa: E731

    # ---------------------------------------------------------------- Valuation
    vs = _head(wb, "Valuation", c.L(f"{d.get('ticker')} — avaliação", f"{d.get('ticker')} — valuation"),
               c.L(f"Cenário {scen_l} · {cur}", f"{scen_l} scenario · {cur}"), TAB_OUT)
    vs.width(1, 52)
    vs.width(2, 18)
    vs.width(3, 60)
    V: dict[str, str] = {}
    vr = [4]

    def vrow(key, label, formula, fmt, note="", bold=False, kind="formula"):
        r = vr[0]
        vs.set(r, 1, label, S_LABEL_B if bold else S_LABEL)
        vs.set(r, 2, formula, _style(kind, fmt) if kind != "formula" else Style(num_fmt=fmt, bold=bold, border="top" if bold else None))
        if note:
            vs.set(r, 3, note, S_NOTE)
        V[key] = cell(r, 2)
        vr[0] += 1

    vs.set(3, 1, c.L("Valor da firma", "Enterprise value"), S_SECTION)
    vrow("sum_pv", c.L("Soma do VP dos FCFF projetados", "Sum of PV of projected FCFF"), F(f"SUM({FC('pv', first)}:{cell(R['pv'], last, True, True)})"), FMT_MONEY)
    vrow("w", "WACC", F(w_used), FMT_PCT)
    vrow("g", c.L("Crescimento na perpetuidade (g)", "Terminal growth (g)"), F(g_used), FMT_PCT)
    vrow("x", c.L("Múltiplo de saída EV/EBITDA", "Exit EV/EBITDA multiple"), F(x_used), FMT_MULT)
    vrow("fcf_n", c.L("FCFF do último ano projetado", "Final projected year FCFF"), F(FC("fcff", last)), FMT_MONEY)
    vrow("fcf_n1", c.L("FCFF do ano N+1 = FCFF_N × (1 + g)", "Year N+1 FCFF = FCFF_N × (1 + g)"), F(f"{V['fcf_n']}*(1+{V['g']})"), FMT_MONEY)
    vrow("half", c.L("Ajuste de meio do ano (1 + WACC)^0,5", "Mid-year adjustment (1 + WACC)^0.5"), F(f"IF({mid},(1+{V['w']})^0.5,1)"), FMT_FRAC,
         c.L("a perpetuidade de Gordon também recebe fluxos no meio do ano; o múltiplo de saída não",
             "the Gordon perpetuity's flows are mid-year too; the exit multiple's are not"))
    vrow("tv_g", c.L("Valor terminal — Gordon = FCFF_N+1 / (WACC − g)", "Terminal value — Gordon = FCFF_N+1 / (WACC − g)"),
         F(f"IF({V['w']}>{V['g']},{V['fcf_n1']}/({V['w']}-{V['g']})*{V['half']},NA())"), FMT_MONEY,
         c.L("#N/D quando WACC ≤ g", "#N/A when WACC ≤ g"))
    vrow("ebitda_n", c.L("EBITDA do último ano projetado", "Final projected year EBITDA"), F(FC("ebitda", last)), FMT_MONEY)
    vrow("tv_x", c.L("Valor terminal — múltiplo de saída × EBITDA_N", "Terminal value — exit multiple × EBITDA_N"),
         F(f"{V['ebitda_n']}*{V['x']}"), FMT_MONEY)
    vrow("method", c.L("Método do valor terminal", "Terminal value method"), F(method), "General")
    vrow("tv", c.L("Valor terminal usado", "Terminal value used"), F(f"IF({V['method']}=\"exit\",{V['tv_x']},{V['tv_g']})"), FMT_MONEY)
    vrow("t_n", c.L("Anos até o fim do último período", "Years to the end of the final period"), F(FC("tend", last)), FMT_FRAC)
    vrow("pv_tv", c.L("VP do valor terminal", "PV of terminal value"), F(f"{V['tv']}*(1+{V['w']})^-{V['t_n']}"), FMT_MONEY)
    vrow("ev", c.L("Valor da firma (EV)", "Enterprise value (EV)"), F(f"{V['sum_pv']}+{V['pv_tv']}"), FMT_MONEY, bold=True)
    vrow("tv_pct", c.L("Peso do valor terminal no EV", "Terminal value share of EV"), F(f"{V['pv_tv']}/{V['ev']}"), FMT_PCT,
         c.L("acima de 75%: o resultado depende mais da perpetuidade", "above 75%: the result rests on the perpetuity"))
    vr[0] += 1
    vs.set(vr[0], 1, c.L("Ponte para o patrimônio", "Equity bridge"), S_SECTION)
    vr[0] += 1
    vrow("nd", c.L("(−) Dívida líquida", "(−) Net debt"), F(B["net_debt"]), FMT_MONEY)
    vrow("mi", c.L("(−) Não controladores", "(−) Non-controlling interests"), F(B["minorities"]), FMT_MONEY)
    vrow("no", c.L("(+) Ativos não operacionais", "(+) Non-operating assets"), F(B["nonop"]), FMT_MONEY)
    vrow("equity", c.L("Valor do patrimônio", "Equity value"), F(f"{V['ev']}-{V['nd']}-{V['mi']}+{V['no']}"), FMT_MONEY, bold=True)
    vrow("shares", c.L("Ações", "Shares"), F(B["shares"]), "#,##0")
    vrow("ps", c.L("Valor por ação", "Value per share"), F(f"{V['equity']}/{V['shares']}"), FMT_PS, bold=True)
    vrow("price", c.L("Preço", "Price"), F(B["price"]), FMT_PS)
    vrow("upside", c.L("Potencial vs preço", "Upside vs price"), F(f"{V['ps']}/{V['price']}-1"), FMT_PCT, bold=True)
    vr[0] += 1
    vs.set(vr[0], 1, c.L("Múltiplos implícitos", "Implied multiples"), S_SECTION)
    vr[0] += 1
    vrow("ev_ebitda_fwd", c.L("EV / EBITDA do ano 1", "EV / year-1 EBITDA"), F(f"{V['ev']}/{FC('ebitda', first)}"), FMT_MULT)
    vrow("gordon_exit", c.L("Múltiplo de saída implícito no Gordon", "Exit multiple implied by Gordon"), F(f"{V['tv_g']}/{V['ebitda_n']}"), FMT_MULT)
    vrow("exit_g", c.L("g implícito no múltiplo de saída", "g implied by the exit multiple"),
         F(f"({V['tv_x']}*{V['w']}-{V['fcf_n']}*{V['half']})/({V['tv_x']}+{V['fcf_n']}*{V['half']})"), FMT_PCT)
    vr[0] += 1
    vs.set(vr[0], 1, c.L("Conferência com o app", "Check against the app"), S_SECTION)
    vr[0] += 1
    vrow("app_ps", c.L("Valor por ação calculado pelo app", "Value per share computed by the app"), _f(val.get("per_share")),
         FMT_PS, c.L("número do PersonalBB no momento da exportação (não entra no modelo)", "PersonalBB's figure at export time (not used by the model)"),
         kind="data")
    vrow("diff", c.L("Diferença (planilha − app)", "Difference (workbook − app)"), F(f"{V['ps']}-{V['app_ps']}"), FMT_PS,
         c.L("zero enquanto as premissas não forem alteradas", "zero until an assumption is changed"))
    for name, key in (("EnterpriseValue", "ev"), ("EquityValue", "equity"), ("ValuePerShare", "ps")):
        wb.define_name(name, f"Valuation!{abs_cell(*_rc(V[key]))}")

    # ---------------------------------------------------------------- Sensitivity
    ss = _head(wb, "Sensitivity", c.L(f"{d.get('ticker')} — sensibilidade do valor por ação", f"{d.get('ticker')} — value per share sensitivity"),
               c.L("Cada célula é a fórmula fechada do modelo (não é tabela de dados): muda com as premissas",
                   "Each cell is the model's closed-form formula (not a data table): it moves with the assumptions"), TAB_OUT)
    ss.width(1, 4)
    ss.width(2, 16)
    for col in range(3, 8):
        ss.width(col, 14)
    pv_sum = lambda wcell: "+".join(f"{FC('counted', col)}*(1+{wcell})^-{FC('t', col)}" for col in cols)  # noqa: E731
    bridge = f"-{B['net_debt']}-{B['minorities']}+{B['nonop']}"
    grids = {}

    def grid(top: int, title: str, col_label: str, col_formula, col_fmt: str, cell_formula, key: str):
        ss.set(top, 2, title, S_SECTION)
        ss.set(top + 1, 2, f"WACC ↓ · {col_label} →", S_HEAD)
        for k in range(-2, 3):
            ss.set(top + 1, 5 + k, F(col_formula(k)), Style(num_fmt=col_fmt, bold=True, fill=HEAD_FILL, halign="center"))
            ss.set(top + 4 + k, 2, F(f"{w_used}+({k})*{sw}"), Style(num_fmt=FMT_PCT, bold=True, fill=HEAD_FILL))
        for i in range(5):
            for j in range(5):
                r, cc = top + 2 + i, 3 + j
                ss.set(r, cc, F(cell_formula(cell(r, 2, abs_col=True), cell(top + 1, cc, abs_row=True))),
                       Style(num_fmt=FMT_PS, bold=(i == 2 and j == 2), border="thin" if (i == 2 and j == 2) else None))
        grids[key] = (top + 2, 3, top + 1)

    grid(4, c.L("WACC × g (Gordon)", "WACC × g (Gordon)"), "g", lambda k: f"{g_used}+({k})*{sg}", FMT_PCT,
         lambda w, g: (f"IF({w}>{g},({pv_sum(w)}+{FC('fcff', last)}*(1+{g})/({w}-{g})*IF({mid},(1+{w})^0.5,1)"
                       f"*(1+{w})^-{FC('tend', last)}{bridge})/{B['shares']},\"n/a\")"), "wacc_g")
    grid(13, c.L("WACC × múltiplo de saída", "WACC × exit multiple"), c.L("múltiplo", "multiple"),
         lambda k: f"{x_used}+({k})*{sx}", FMT_MULT,
         lambda w, x: (f"IF({x}>0,({pv_sum(w)}+{FC('ebitda', last)}*{x}*(1+{w})^-{FC('tend', last)}{bridge})"
                       f"/{B['shares']},\"n/a\")"), "wacc_exit")
    ss.set(21, 2, c.L("n/a: WACC ≤ g (perpetuidade indefinida) ou múltiplo ≤ 0. Centro da grade = premissas atuais do cenário.",
                      "n/a: WACC ≤ g (perpetuity undefined) or multiple ≤ 0. Grid centre = the scenario's current assumptions."), S_NOTE)

    _notes(wb, c, d, [
        c.L("Grades: o app deixa em branco as células com WACC ≤ g e omite colunas com múltiplo ≤ 0; aqui elas mostram n/a.",
            "Grids: the app leaves cells with WACC ≤ g blank and drops columns with a multiple ≤ 0; here they show n/a."),
        c.L("Datas dos períodos: EDATE(fim do período-base; 12 × ano), como o app (29/02 vira 28/02).",
            "Period dates: EDATE(base period end, 12 × year), as in the app (29 Feb becomes 28 Feb)."),
        c.L("O DCF reverso do app (crescimento ou margem implícitos no preço) é uma busca numérica; no Excel use Atingir Meta "
            "(Dados → Teste de Hipóteses) sobre Valuation!ValuePerShare.",
            "The app's reverse DCF (growth or margin implied by the price) is a numerical search; in Excel use Goal Seek "
            "(Data → What-If Analysis) on Valuation!ValuePerShare."),
        c.L("Os cenários pessimista/otimista do app são o mesmo modelo com outros choques: troque os choques na aba Assumptions.",
            "The app's bear/bull scenarios are the same model with other shifts: change the shifts on the Assumptions sheet."),
    ])
    return {"grids": grids, "valuation": V, "fcf_cols": cols, "fcf_rows": R}


def _rc(a1: str) -> tuple[int, int]:
    from .xlsxw import parse_cell
    return parse_cell(a1)


# ------------------------------------------------------------------ residual income (banks / insurers)

def _build_rim(wb: Workbook, c: _Ctx, d: dict) -> dict:
    st, sc, val = d["settings"], d.get("inputs") or {}, d["valuation"]
    n, scen, cur = int(st["years"]), st.get("scenario") or "base", d.get("currency") or ""
    shift = (d.get("shifts") or {}).get(scen) or {}
    labels = [p["label"] for p in d.get("projection") or []]
    if len(labels) != n:
        raise LookupError("projeção incompleta / incomplete projection")
    scen_l = _scenario_label(c, scen)

    I = _Inputs(wb, c)
    I.text(f"{d.get('ticker')} — {d.get('name') or ''}".strip(" —"), S_TITLE)
    I.text(c.L(f"Lucro residual (ROE − Ke sobre o patrimônio) e DDM de Gordon · cenário {scen_l} · moeda {cur}",
               f"Residual income (ROE − Ke on book equity) and Gordon DDM · {scen_l} scenario · currency {cur}"), S_SUB)
    I.text(c.L("Fundo amarelo = premissa editável · fonte azul = número digitado (dado de fonte, com fonte e data) · preto = fórmula",
               "Yellow fill = editable assumption · blue font = hard-coded number (sourced data, with source and date) · black = formula"), S_NOTE)
    I.section(c.L("Custo do capital próprio", "Cost of equity"))
    I.header()
    ke_base = _wacc_block(I, c, d, "ke")
    ke = _shift_row(I, c, "Ke", ke_base, shift.get("ke"), FMT_PCT, "%", scen_l, "CostOfEquity")
    I.section(c.L("Perpetuidade", "Terminal value"))
    I.header()
    s_g, w_g, _ = _src(sc.get("g"), c)
    g_base = I.put(c.L("Crescimento na perpetuidade (g)", "Terminal growth (g)"), _pct((sc.get("g") or {}).get("value")),
                   FMT_PCT, "assumption", "%", s_g, w_g)
    g = _shift_row(I, c, "g", g_base, shift.get("g"), FMT_PCT, "%", scen_l, "TerminalGrowth")
    I.section(c.L("Patrimônio e mercado", "Book equity and market"))
    I.header()
    B = _bridge_inputs(I, c, d, ("equity", "shares", "price"))
    I.section(c.L("Grade de sensibilidade (passo)", "Sensitivity grid (step)"))
    I.header()
    sens = (d.get("sensitivity") or {}).get("ke_g") or {}
    rows_, cols_ = sens.get("rows") or [], sens.get("cols") or []
    sk = I.put(c.L("Passo do Ke", "Ke step"), ((rows_[1] - rows_[0]) if len(rows_) > 1 else 1.0) / 100, FMT_PCT, "assumption", "p.p.")
    sg = I.put(c.L("Passo do g", "g step"), ((cols_[1] - cols_[0]) if len(cols_) > 1 else 0.5) / 100, FMT_PCT, "assumption", "p.p.")
    I.section(c.L("Premissas por ano (frações; o cenário soma o choque a cada ano)", "Drivers by year (fractions; the scenario adds its shift to every year)"))
    D = _per_year_block(I, c, d, dcf.FIN_DRIVERS, labels, shift)
    I.s.freeze(1, 2)

    rs = _head(wb, "RI", c.L(f"{d.get('ticker')} — lucro residual", f"{d.get('ticker')} — residual income"),
               c.L(f"Anos inteiros a partir do último balanço; fluxos no fim de cada ano · {cur}",
                   f"Whole years from the latest balance sheet; end-of-year flows · {cur}"), TAB_MODEL)
    rs.width(1, 44)
    R = dict(head=4, year=5, roe=6, payout=7, bv=8, ni=9, div=10, ri=11, df=12, pv=13, bv_end=14, pv_div=15)
    lab = {"year": c.L("Ano", "Year"), "roe": "ROE", "payout": c.L("Payout (limitado a 0–100%)", "Payout (capped to 0–100%)"),
           "bv": c.L("Patrimônio inicial", "Opening book equity"), "ni": c.L("Lucro = ROE × PL inicial", "Net income = ROE × opening equity"),
           "div": c.L("Distribuições = lucro × payout", "Distributions = net income × payout"),
           "ri": c.L("Lucro residual = lucro − Ke × PL inicial", "Residual income = NI − Ke × opening equity"),
           "df": c.L("Fator de desconto (1 + Ke)^−ano", "Discount factor (1 + Ke)^−year"),
           "pv": c.L("VP do lucro residual", "PV of residual income"), "bv_end": c.L("Patrimônio final", "Closing book equity"),
           "pv_div": c.L("VP das distribuições", "PV of distributions")}
    rs.set(R["head"], 1, c.L("Linha", "Line"), S_HEAD_L)
    for k, t in lab.items():
        rs.set(R[k], 1, t, S_LABEL_B if k in ("ri", "pv") else S_LABEL)
    cols = [2 + j for j in range(n)]
    A = lambda a1: f"{_Inputs.SHEET}!{a1}"  # noqa: E731
    for j, col in enumerate(cols):
        rs.width(col, 14)
        x = lambda k, cc=col: cell(R[k], cc)  # noqa: E731
        prev = lambda k, cc=col: cell(R[k], cc - 1)  # noqa: E731
        rs.set(R["head"], col, labels[j], S_HEAD)
        rs.set(R["year"], col, F("1" if j == 0 else f"{prev('year')}+1"), _style("formula", "0"))
        rs.set(R["roe"], col, F(f"{A(abs_cell(D['roe'][0], D['roe'][1] + j))}+{A(abs_cell(D['roe'][0], 2))}"), _style("formula", FMT_PCT))
        rs.set(R["payout"], col, F(f"MIN(1,MAX(0,{A(abs_cell(D['payout'][0], D['payout'][1] + j))}+{A(abs_cell(D['payout'][0], 2))}))"),
               _style("formula", FMT_PCT))
        rs.set(R["bv"], col, F(B["equity"] if j == 0 else prev("bv_end")), _style("formula", FMT_MONEY))
        rs.set(R["ni"], col, F(f"{x('roe')}*{x('bv')}"), _style("formula", FMT_MONEY))
        rs.set(R["div"], col, F(f"{x('ni')}*{x('payout')}"), _style("formula", FMT_MONEY))
        rs.set(R["ri"], col, F(f"{x('ni')}-{ke}*{x('bv')}"), Style(num_fmt=FMT_MONEY, bold=True))
        rs.set(R["df"], col, F(f"(1+{ke})^-{x('year')}"), _style("formula", FMT_FRAC))
        rs.set(R["pv"], col, F(f"{x('ri')}*{x('df')}"), Style(num_fmt=FMT_MONEY, bold=True))
        rs.set(R["bv_end"], col, F(f"{x('bv')}+{x('ni')}-{x('div')}"), _style("formula", FMT_MONEY))
        rs.set(R["pv_div"], col, F(f"{x('div')}*{x('df')}"), _style("formula", FMT_MONEY))
    rs.freeze(R["head"] + 1, 2)
    first, last = cols[0], cols[-1]
    RC = lambda k, col: ref("RI", R[k], col, True, True)  # noqa: E731

    vs = _head(wb, "Valuation", c.L(f"{d.get('ticker')} — avaliação", f"{d.get('ticker')} — valuation"),
               c.L(f"Cenário {scen_l} · {cur}", f"{scen_l} scenario · {cur}"), TAB_OUT)
    vs.width(1, 56)
    vs.width(2, 18)
    vs.width(3, 60)
    V: dict[str, str] = {}
    vr = [4]

    def vrow(key, label, formula, fmt, note="", bold=False, kind="formula"):
        r = vr[0]
        vs.set(r, 1, label, S_LABEL_B if bold else S_LABEL)
        st_ = _style(kind, fmt) if kind != "formula" else Style(num_fmt=fmt, bold=bold, border="top" if bold else None)
        vs.set(r, 2, formula, st_)
        if note:
            vs.set(r, 3, note, S_NOTE)
        V[key] = cell(r, 2)
        vr[0] += 1

    vs.set(3, 1, c.L("Lucro residual", "Residual income"), S_SECTION)
    vrow("bv0", c.L("Patrimônio atual (PL0)", "Current book equity (BV0)"), F(B["equity"]), FMT_MONEY)
    vrow("sum_pv", c.L("Soma do VP do lucro residual", "Sum of PV of residual income"), F(f"SUM({RC('pv', first)}:{cell(R['pv'], last, True, True)})"), FMT_MONEY)
    vrow("ke", "Ke", F(ke), FMT_PCT)
    vrow("g", "g", F(g), FMT_PCT)
    vrow("tv", c.L("Valor terminal = (ROE_N − Ke) × PL_N / (Ke − g)", "Terminal value = (ROE_N − Ke) × BV_N / (Ke − g)"),
         F(f"IF({V['ke']}>{V['g']},({RC('roe', last)}-{V['ke']})*{RC('bv_end', last)}/({V['ke']}-{V['g']}),NA())"), FMT_MONEY,
         c.L("#N/D quando Ke ≤ g", "#N/A when Ke ≤ g"))
    vrow("pv_tv", c.L("VP do valor terminal", "PV of terminal value"), F(f"{V['tv']}*{RC('df', last)}"), FMT_MONEY)
    vrow("value", c.L("Valor do patrimônio = PL0 + Σ VP + VP do VT", "Equity value = BV0 + Σ PV + PV of TV"),
         F(f"{V['bv0']}+{V['sum_pv']}+{V['pv_tv']}"), FMT_MONEY, bold=True)
    vrow("tv_pct", c.L("Peso do valor terminal", "Terminal value share"), F(f"{V['pv_tv']}/{V['value']}"), FMT_PCT)
    vrow("shares", c.L("Ações", "Shares"), F(B["shares"]), "#,##0")
    vrow("ps", c.L("Valor por ação", "Value per share"), F(f"{V['value']}/{V['shares']}"), FMT_PS, bold=True)
    vrow("price", c.L("Preço", "Price"), F(B["price"]), FMT_PS)
    vrow("upside", c.L("Potencial vs preço", "Upside vs price"), F(f"{V['ps']}/{V['price']}-1"), FMT_PCT, bold=True)
    vrow("sust_g", c.L("Crescimento sustentável ROE_N × (1 − payout_N)", "Sustainable growth ROE_N × (1 − payout_N)"),
         F(f"{RC('roe', last)}*(1-{RC('payout', last)})"), FMT_PCT, c.L("lucro residual e DDM só coincidem quando g é igual a este",
                                                                       "residual income and DDM only agree when g equals this"))
    vr[0] += 1
    vs.set(vr[0], 1, c.L("DDM de Gordon", "Gordon DDM"), S_SECTION)
    vr[0] += 1
    vrow("d1", c.L("D1 = PL0 × ROE_1 × payout_1", "D1 = BV0 × ROE_1 × payout_1"), F(f"{V['bv0']}*{RC('roe', first)}*{RC('payout', first)}"), FMT_MONEY)
    vrow("ddm", c.L("Valor DDM = D1 / (Ke − g)", "DDM value = D1 / (Ke − g)"), F(f"IF({V['ke']}>{V['g']},{V['d1']}/({V['ke']}-{V['g']}),NA())"), FMT_MONEY)
    vrow("ddm_ps", c.L("Valor por ação (DDM)", "Value per share (DDM)"), F(f"{V['ddm']}/{V['shares']}"), FMT_PS)
    vr[0] += 1
    vs.set(vr[0], 1, c.L("Conferência com o app", "Check against the app"), S_SECTION)
    vr[0] += 1
    vrow("app_ps", c.L("Valor por ação calculado pelo app", "Value per share computed by the app"), _f(val.get("per_share")), FMT_PS,
         c.L("número do PersonalBB no momento da exportação (não entra no modelo)", "PersonalBB's figure at export time (not used by the model)"),
         kind="data")
    vrow("diff", c.L("Diferença (planilha − app)", "Difference (workbook − app)"), F(f"{V['ps']}-{V['app_ps']}"), FMT_PS)
    for name, key in (("EquityValue", "value"), ("ValuePerShare", "ps")):
        wb.define_name(name, f"Valuation!{abs_cell(*_rc(V[key]))}")

    ss = _head(wb, "Sensitivity", c.L(f"{d.get('ticker')} — sensibilidade do valor por ação", f"{d.get('ticker')} — value per share sensitivity"),
               c.L("Cada célula é a fórmula fechada do modelo (não é tabela de dados): muda com as premissas",
                   "Each cell is the model's closed-form formula (not a data table): it moves with the assumptions"), TAB_OUT)
    ss.width(1, 4)
    ss.width(2, 16)
    for col in range(3, 8):
        ss.width(col, 14)
    top = 4
    ss.set(top, 2, "Ke × g", S_SECTION)
    ss.set(top + 1, 2, "Ke ↓ · g →", S_HEAD)
    for k in range(-2, 3):
        ss.set(top + 1, 5 + k, F(f"{g}+({k})*{sg}"), Style(num_fmt=FMT_PCT, bold=True, fill=HEAD_FILL, halign="center"))
        ss.set(top + 4 + k, 2, F(f"{ke}+({k})*{sk}"), Style(num_fmt=FMT_PCT, bold=True, fill=HEAD_FILL))
    for i in range(5):
        for j in range(5):
            r, cc = top + 2 + i, 3 + j
            kc, gc = cell(r, 2, abs_col=True), cell(top + 1, cc, abs_row=True)
            pv = "+".join(f"({RC('roe', col)}-{kc})*{RC('bv', col)}*(1+{kc})^-{RC('year', col)}" for col in cols)
            ss.set(r, cc, F(f"IF({kc}>{gc},({B['equity']}+{pv}+({RC('roe', last)}-{kc})*{RC('bv_end', last)}/({kc}-{gc})"
                            f"*(1+{kc})^-{RC('year', last)})/{B['shares']},\"n/a\")"),
                   Style(num_fmt=FMT_PS, bold=(i == 2 and j == 2), border="thin" if (i == 2 and j == 2) else None))
    ss.set(top + 8, 2, c.L("n/a: Ke ≤ g (perpetuidade indefinida). Centro da grade = premissas atuais do cenário.",
                           "n/a: Ke ≤ g (perpetuity undefined). Grid centre = the scenario's current assumptions."), S_NOTE)
    _notes(wb, c, d, [
        c.L("A grade Ke × ROE do app (choque igual em todos os anos) não está aqui: o patrimônio de cada ano depende do ROE, e a "
            "fórmula fechada ficaria aninhada; mude o choque de ROE na aba Assumptions para ver o efeito.",
            "The app's Ke × ROE grid (the same shift in every year) is not here: each year's book equity depends on ROE and the "
            "closed form would nest; change the ROE shift on the Assumptions sheet to see the effect."),
        c.L("O DCF reverso do app (ROE implícito no preço) é uma busca numérica; no Excel use Atingir Meta sobre Valuation!ValuePerShare.",
            "The app's reverse DCF (ROE implied by the price) is a numerical search; in Excel use Goal Seek on Valuation!ValuePerShare."),
    ])
    return {"grids": {"ke_g": (top + 2, 3, top + 1)}, "valuation": V}


# ------------------------------------------------------------------ Notes

def _notes(wb: Workbook, c: _Ctx, d: dict, diffs: list[str]):
    s = wb.add_sheet("Notes", TAB_NOTES)
    s.width(1, 130)
    rows: list[tuple[str, Style]] = []
    add = lambda t, st=S_WRAP: rows.append((t, st))  # noqa: E731
    b = d.get("basis") or {}
    pit = d.get("pit") or {}
    add(c.L(f"{d.get('ticker')} — notas do modelo", f"{d.get('ticker')} — model notes"), S_TITLE)
    add(c.L("Não é recomendação de investimento. Modelo gerado a partir de premissas e de dados públicos; confira antes de usar.",
            "Not an investment recommendation. Model generated from assumptions and public data; check before relying on it."), S_LABEL_B)
    add("")
    add(c.L("Método", "Method"), S_SECTION)
    add(c.M(d.get("model_reason") or ""))
    if d.get("model") == "rim":
        add(c.L("Valor = PL0 + Σ (ROE_t − Ke) × PL_{t−1} / (1 + Ke)^t + (ROE_N − Ke) × PL_N / (Ke − g) / (1 + Ke)^N; "
                "PL_t = PL_{t−1} + lucro × (1 − payout). DDM: D1 / (Ke − g).",
                "Value = BV0 + Σ (ROE_t − Ke) × BV_{t−1} / (1 + Ke)^t + (ROE_N − Ke) × BV_N / (Ke − g) / (1 + Ke)^N; "
                "BV_t = BV_{t−1} + NI × (1 − payout). DDM: D1 / (Ke − g)."))
    else:
        add(c.L("FCFF = EBIT × (1 − t) + D&A − capex − Δ capital de giro; cada ano conta a fração ainda por vir na data da avaliação "
                "e é descontado do meio dessa fração (convenção de meio do ano) ou do fim. Valor terminal de Gordon "
                "FCFF_N × (1 + g) / (WACC − g) × (1 + WACC)^0,5 com meio do ano, ou EV/EBITDA × EBITDA_N, descontado do fim do último "
                "período. EV − dívida líquida − não controladores + ativos não operacionais = patrimônio ÷ ações.",
                "FCFF = EBIT × (1 − t) + D&A − capex − Δ working capital; each year counts the fraction still ahead of the valuation "
                "date and is discounted from the middle of that fraction (mid-year convention) or its end. Gordon terminal value "
                "FCFF_N × (1 + g) / (WACC − g) × (1 + WACC)^0.5 with mid-year, or EV/EBITDA × EBITDA_N, discounted from the end "
                "of the final period. EV − net debt − non-controlling interests + non-operating assets = equity ÷ shares."))
    add("")
    add(c.L("Fontes e safra dos dados", "Sources and data vintage"), S_SECTION)
    for src in b.get("sources") or []:
        add(f"• {src}")
    for f in b.get("filings") or []:
        add("• " + " · ".join(str(x) for x in (f.get("label"), f.get("doc"), f.get("dt_refer") and c.L(f"período {f.get('dt_refer')}", f"period {f.get('dt_refer')}"),
                                                f.get("available_at") and c.L(f"disponível em {f.get('available_at')}", f"available {f.get('available_at')}")) if x))
    price = b.get("price") or {}
    add(c.L(f"Data da avaliação: {b.get('valuation_date')}", f"Valuation date: {b.get('valuation_date')}")
        + (c.L(f" · data-base (asof) {pit.get('asof')}, modo {pit.get('mode')}", f" · as of {pit.get('asof')}, mode {pit.get('mode')}") if pit.get("asof") else "")
        + (c.L(f" · cobertura {pit.get('coverage')}", f" · coverage {pit.get('coverage')}") if pit.get("coverage") else ""))
    if price:
        add(c.L(f"Preço: {price.get('price')} em {price.get('date')} ({price.get('source')})",
                f"Price: {price.get('price')} on {price.get('date')} ({price.get('source')})"))
    if d.get("built_at"):
        add(c.L(f"Histórico montado em {d.get('built_at')}; calculado em {d.get('computed_at')}",
                f"History built {d.get('built_at')}; computed {d.get('computed_at')}"))
    msgs = [c.M(x) for x in (d.get("warnings") or [])] + [c.M(x) for x in (d.get("notes") or [])]
    if msgs:
        add("")
        add(c.L("Avisos e observações do app", "App warnings and notes"), S_SECTION)
        for m in msgs:
            add(f"• {m}")
    add("")
    add(c.L("Diferenças em relação ao app", "Differences from the app"), S_SECTION)
    add(c.L("Mesmas fórmulas do dcf.py (Python; as grades e o DCF reverso podem rodar no núcleo Rust, que dá o mesmo resultado). "
            "Com as premissas exportadas, Valuation mostra o valor por ação do app ao lado e a diferença.",
            "Same formulas as dcf.py (Python; the grids and the reverse DCF may run in the Rust kernel, which gives the same result). "
            "With the exported assumptions, Valuation shows the app's value per share beside it and the difference."))
    for t in diffs:
        add(f"• {t}")
    add("")
    add(c.L("Convenção de cores: fundo amarelo = premissa; fonte azul = número digitado; preto = fórmula. As fórmulas são "
            "calculadas ao abrir (Excel / LibreOffice).",
            "Colour convention: yellow fill = assumption; blue font = hard-coded number; black = formula. Formulas are computed "
            "when the file is opened (Excel / LibreOffice)."))
    when = c.created.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    add(c.L(f"Gerado pelo PersonalBB {__version__} em {when}.", f"Generated by PersonalBB {__version__} on {when}."), S_NOTE)
    for i, (t, st) in enumerate(rows, 1):
        if t:
            s.set(i, 1, t, st)


# ------------------------------------------------------------------ entry points

def build(d: dict, lang: str = "pt", created: datetime | None = None) -> bytes:
    """The workbook (bytes) of a dcf.calc / dcf.evaluate result."""
    return build_workbook(d, lang, created)[0].save()


def build_workbook(d: dict, lang: str = "pt", created: datetime | None = None) -> tuple[Workbook, dict]:
    if d.get("model") not in ("fcff", "rim"):
        raise LookupError("modelo não determinado: escolha FCFF ou lucro residual antes de exportar / model not determined: choose FCFF or residual income before exporting")
    if not d.get("valuation"):
        miss = ", ".join(d.get("missing") or []) or "—"
        raise LookupError(f"sem avaliação para exportar (faltam: {miss}) / no valuation to export (missing: {miss})")
    c = _Ctx(d, "en" if str(lang).lower().startswith("en") else "pt")
    c.created = created or datetime.now(timezone.utc).replace(microsecond=0)
    wb = Workbook(title=c.L(f"Modelo DCF — {d.get('ticker')}", f"DCF model — {d.get('ticker')}"), creator="PersonalBB",
                  subject=c.L("Fluxo de caixa descontado", "Discounted cash flow"),
                  description=c.L("Não é recomendação de investimento.", "Not an investment recommendation."),
                  created=c.created,
                  application=f"PersonalBB {__version__}")
    layout = _build_rim(wb, c, d) if d["model"] == "rim" else _build_fcff(wb, c, d)
    return wb, layout


def filename(ticker: str) -> str:
    return f"dcf_model_{re.sub(r'[^A-Za-z0-9.-]+', '_', ticker.upper())}.xlsx"


def h_xlsx(q, ticker):
    d = dcf.calc(ticker, q)
    data = build(d, q.get("lang") or "pt")
    return Raw(data, XLSX_CT, {"Content-Disposition": f'attachment; filename="{filename(ticker)}"', "Cache-Control": "no-store"})


ROUTES_GET = [
    (r"^/api/dcf/([A-Za-z0-9.\-]+)/xlsx$", h_xlsx),
]
