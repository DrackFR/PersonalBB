"""Ratio engine for FIN (statement "RAT"): margins, returns, leverage and liquidity per
period, plus valuation multiples on the latest column from the current market cap.

Inputs are the same as-filed figures FIN shows (CVM DFP/ITR for Brazil, SEC XBRL for the US);
every ratio is computed in-house from them, so a missing account shows as missing
rather than being estimated. Quarterly flows are annualised (×4) for ROE/ROA and
debt/EBIT; valuation uses trailing-12-month earnings (sum of the last 4 quarters, or the
last fiscal year in the annual view).
"""

import re
from datetime import date

# Brazil (CVM account codes, consolidated) — first code that exists wins.
BR = {
    "receita": ("DRE", ["3.01"]), "lucro_bruto": ("DRE", ["3.03"]), "ebit": ("DRE", ["3.05"]), "lucro": ("DRE", ["3.11", "3.09"]),
    "ativo": ("BPA", ["1"]), "ativo_circ": ("BPA", ["1.01"]), "caixa": ("BPA", ["1.01.01"]), "aplic": ("BPA", ["1.01.02"]),
    "passivo_circ": ("BPP", ["2.01"]), "div_cp": ("BPP", ["2.01.04"]), "div_lp": ("BPP", ["2.02.01"]), "pl": ("BPP", ["2.03"]),
}
# US (labels produced by sources.edgar.statement)
US = {
    "receita": ("DRE", ["Revenue"]), "lucro_bruto": ("DRE", ["Gross profit"]), "ebit": ("DRE", ["Operating income"]),
    "lucro": ("DRE", ["Net income"]), "ativo": ("BPA", ["Total assets"]), "ativo_circ": ("BPA", ["Current assets"]),
    "caixa": ("BPA", ["Cash & equivalents"]), "aplic": ("BPA", ["Short-term investments"]),
    "passivo_circ": ("BPP", ["Current liabilities"]), "div_cp": ("BPP", []), "div_lp": ("BPP", ["Long-term debt"]),
    "pl": ("BPP", ["Stockholders' equity"]),
}

ROWS = [  # (code, label pt, label en, unit)
    ("m1", "Margem bruta", "Gross margin", "pct"), ("m2", "Margem EBIT", "EBIT margin", "pct"),
    ("m3", "Margem líquida", "Net margin", "pct"), ("r1", "ROE (anualizado)", "ROE (annualised)", "pct"),
    ("r2", "ROA (anualizado)", "ROA (annualised)", "pct"), ("d1", "Dívida bruta", "Gross debt", "money"),
    ("d2", "Caixa e aplicações", "Cash & investments", "money"), ("d3", "Dívida líquida", "Net debt", "money"),
    ("d4", "Dívida líquida / PL", "Net debt / equity", "x"), ("d5", "Dívida líquida / EBIT (anual.)", "Net debt / EBIT (ann.)", "x"),
    ("l1", "Liquidez corrente", "Current ratio", "x"),
    ("v1", "Valor de mercado", "Market cap", "money"), ("v2", "P/L (12m)", "P/E (TTM)", "x"),
    ("v3", "P/VP", "P/B", "x"), ("v4", "EV/EBIT (12m)", "EV/EBIT (TTM)", "x"),
]


def _value(stmt: dict, keys: list[str], col: str, by_code: bool):
    # Statements label the same period differently (DRE "4T25*" derived vs balance sheet "4T25";
    # US flows carry a start date, instants do not): match columns by their end date.
    end = col.split("|")[-1]
    own = next((c for c in stmt["columns"] if c.split("|")[-1] == end), None)
    if own is None:
        return None
    for k in keys:
        row = next((r for r in stmt["rows"] if (r["code"] if by_code else r["label"].split(" (")[0]) == k), None)
        if row and row["values"].get(own) is not None:
            return row["values"][own]
    return None


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def compute(stmts: dict[str, dict], quarterly: bool, us: bool, market_cap: float | None, scale: float) -> dict:
    """stmts: {"DRE": …, "BPA": …, "BPP": …} in the FIN multi-period shape (same columns)."""
    spec = US if us else BR
    cols = stmts["DRE"]["columns"]
    get = lambda key, col: _value(stmts[spec[key][0]], spec[key][1], col, not us) if spec[key][1] else None
    ann = 4 if quarterly else 1
    out: dict[str, dict] = {code: {} for code, *_ in ROWS}
    for c in cols:
        rec, lb, ebit, ll = get("receita", c), get("lucro_bruto", c), get("ebit", c), get("lucro", c)
        ativo, pl = get("ativo", c), get("pl", c)
        debt_parts = [x for x in (get("div_cp", c), get("div_lp", c)) if x is not None]
        cash_parts = [x for x in (get("caixa", c), get("aplic", c)) if x is not None]
        debt = sum(debt_parts) if debt_parts else None
        cash = sum(cash_parts) if cash_parts else None
        nd = debt - cash if debt is not None and cash is not None else None
        out["m1"][c] = _div(lb, rec)
        out["m2"][c] = _div(ebit, rec)
        out["m3"][c] = _div(ll, rec)
        out["r1"][c] = _div(ll * ann if ll is not None else None, pl)
        out["r2"][c] = _div(ll * ann if ll is not None else None, ativo)
        out["d1"][c], out["d2"][c], out["d3"][c] = debt, cash, nd
        out["d4"][c] = _div(nd, pl)
        out["d5"][c] = _div(nd, ebit * ann if ebit is not None else None)
        out["l1"][c] = _div(get("ativo_circ", c), get("passivo_circ", c))
    # Valuation on the newest column: trailing-12-month earnings, market cap in currency units.
    if cols and market_cap:
        newest = cols[0]
        span = cols[:4] if quarterly else cols[:1]
        ttm = lambda key: (sum(v for v in (get(key, c) for c in span) if v is not None)
                           if len(span) == (4 if quarterly else 1) and all(get(key, c) is not None for c in span) else None)
        ll12, ebit12 = ttm("lucro"), ttm("ebit")
        nd = out["d3"].get(newest)
        mc = market_cap / scale  # into the statement's unit (R$ mil / US$ mi)
        out["v1"][newest] = mc
        out["v2"][newest] = _div(mc, ll12)
        out["v3"][newest] = _div(mc, get("pl", newest))
        out["v4"][newest] = _div(mc + nd, ebit12) if nd is not None else None
    rows = [{"code": code, "label": pt, "label_en": en, "unit": unit, "depth": 1, "values": out[code]}
            for code, pt, en, unit in ROWS if any(v is not None for v in out[code].values())]
    return {"columns": cols, "rows": rows}


# --------------------------------------------------------------------- key stats (FIN statement "KEY")
# The terminal's FA "Key Stats" page from the same as-filed statements: enterprise value, the revenue/profit lines
# with YoY growth and margins, EPS, and cash from operations / capex / free cash flow. EBITDA needs depreciation &
# amortisation, which only the Brazilian cash flow statement itemises; without it the row is EBIT.
KEY_ROWS = [  # (code, label pt, label en, unit, sub) — None: a blank line between groups
    ("k01", "Valor de mercado", "Market capitalization", "money", False),
    ("k02", "- Caixa e aplicações", "- Cash & equivalents", "money", False),
    ("k03", "+ Dívida bruta", "+ Total debt", "money", False),
    ("k04", "Valor da firma (EV)", "Enterprise value", "money", False),
    None,
    ("k05", "Receita líquida", "Revenue", "money", False),
    ("k06", "Crescimento %, a/a", "Growth %, YoY", "pct", True),
    ("k07", "Lucro bruto", "Gross profit", "money", False),
    ("k08", "Margem %", "Margin %", "pct", True),
    ("k09", "EBITDA", "EBITDA", "money", False),
    ("k10", "Margem %", "Margin %", "pct", True),
    ("k11", "EBIT", "EBIT", "money", False),
    ("k12", "Margem %", "Margin %", "pct", True),
    ("k13", "Lucro líquido", "Net income", "money", False),
    ("k14", "Margem %", "Margin %", "pct", True),
    ("k15", "LPA", "EPS", "eps", False),
    ("k16", "Crescimento %, a/a", "Growth %, YoY", "pct", True),
    None,
    ("k17", "Caixa das operações", "Cash from operations", "money", False),
    ("k18", "Investimentos em ativo fixo", "Capital expenditures", "money", False),
    ("k19", "Fluxo de caixa livre", "Free cash flow", "money", False),
]
KEY_BR = {"eps": ("DRE", ["3.99.01.01", "3.99.02.01", "3.99.01", "3.99"]), "cfo": ("DFC_MI", ["6.01"])}
KEY_US = {"eps": ("DRE", ["EPS diluted"]), "cfo": ("DFC_MI", ["Operating cash flow"]), "capex": ("DFC_MI", ["Capex"])}
# CVM cash flow lines are named by each company: capex and D&A are found by their wording.
_CAPEX = re.compile(r"(aquisi|adi[çc]|compra|invest|aplica|pagamento).{0,40}(imobilizad|intang|ativo fixo|propriedade)", re.I)
_DA = re.compile(r"deprecia|amortiza|exaust", re.I)
_NOT = re.compile(r"venda|aliena|recebi|baixa|resgate|arrendamento", re.I)
_NOT_DA = re.compile(r"venda|aliena|recebi|resgate", re.I)


def _own(stmt: dict, col: str):
    end = col.split("|")[-1]
    return next((c for c in stmt.get("columns", []) if c.split("|")[-1] == end), None)


def _match_sum(stmt: dict, col: str, prefix: str, rx: re.Pattern, not_rx: re.Pattern | None = _NOT):
    """Sum of the lines under `prefix` whose label matches rx and not not_rx (outermost matches only, so parents and
    their children are not counted twice)."""
    own = _own(stmt, col)
    if own is None:
        return None
    hits = [r for r in stmt.get("rows", []) if r["code"].startswith(prefix) and rx.search(r["label"])
            and not (not_rx and not_rx.search(r["label"])) and r["values"].get(own) is not None]
    top = [r for r in hits if not any(r["code"].startswith(h["code"] + ".") for h in hits)]
    return sum(r["values"][own] for r in top) if top else None


def _year_before(cols: list[str], col: str):
    """The column one year before `col` (end dates 330–400 days apart: 52/53-week fiscal years drift)."""
    end = date.fromisoformat(col.split("|")[-1])
    for c in cols:
        if 330 <= (end - date.fromisoformat(c.split("|")[-1])).days <= 400:
            return c
    return None


def key_stats(stmts: dict[str, dict], quarterly: bool, us: bool, market_cap: float | None, scale: float, n: int) -> dict:
    """stmts: {"DRE", "BPA", "BPP", "DFC_MI"} in the FIN multi-period shape, fetched with extra older periods so the
    oldest shown column has a year-earlier one to grow from; the result keeps the newest n columns."""
    spec, extra = (US, KEY_US) if us else (BR, KEY_BR)
    all_cols = stmts["DRE"]["columns"]
    cols = all_cols[:n]
    empty = {"columns": [], "rows": []}
    get = lambda key, col: _value(stmts[spec[key][0]], spec[key][1], col, not us) if spec[key][1] else None
    got = lambda key, col: _value(stmts.get(extra[key][0]) or empty, extra[key][1], col, not us)
    dfc = stmts.get("DFC_MI") or empty
    raw: dict[str, dict] = {}
    for c in all_cols:
        cash_parts = [x for x in (get("caixa", c), get("aplic", c)) if x is not None]
        debt_parts = [x for x in (get("div_cp", c), get("div_lp", c)) if x is not None]
        da = None if us else _match_sum(dfc, c, "6.01.01", _DA, _NOT_DA)
        capex = (-got("capex", c) if got("capex", c) is not None else None) if us else _match_sum(dfc, c, "6.02", _CAPEX)
        ebit = get("ebit", c)
        raw[c] = {"rev": get("receita", c), "gp": get("lucro_bruto", c), "ebit": ebit, "ni": get("lucro", c),
                  "ebitda": ebit + abs(da) if ebit is not None and da is not None else None,
                  "eps": got("eps", c), "cash": sum(cash_parts) if cash_parts else None,
                  "debt": sum(debt_parts) if debt_parts else None, "cfo": got("cfo", c), "capex": capex}
    out: dict[str, dict] = {r[0]: {} for r in KEY_ROWS if r}
    growth = lambda key, c: (lambda p: _div(raw[c][key] - raw[p][key], abs(raw[p][key]))
                             if p and raw[c][key] is not None and raw[p][key] is not None else None)(_year_before(all_cols, c))
    for c in cols:
        r = raw[c]
        out["k02"][c], out["k03"][c] = r["cash"], r["debt"]
        out["k05"][c], out["k06"][c] = r["rev"], growth("rev", c)
        out["k07"][c], out["k08"][c] = r["gp"], _div(r["gp"], r["rev"])
        out["k09"][c], out["k10"][c] = r["ebitda"], _div(r["ebitda"], r["rev"])
        out["k11"][c], out["k12"][c] = r["ebit"], _div(r["ebit"], r["rev"])
        out["k13"][c], out["k14"][c] = r["ni"], _div(r["ni"], r["rev"])
        out["k15"][c], out["k16"][c] = r["eps"], growth("eps", c)
        out["k17"][c], out["k18"][c] = r["cfo"], r["capex"]
        out["k19"][c] = r["cfo"] + r["capex"] if r["cfo"] is not None and r["capex"] is not None else None
    if cols and market_cap:  # market value is today's: the newest column only
        newest = cols[0]
        mc = market_cap / scale
        out["k01"][newest] = mc
        cash, debt = raw[newest]["cash"], raw[newest]["debt"]
        out["k04"][newest] = mc - cash + debt if cash is not None and debt is not None else None
    has = lambda code: any(v is not None for v in out[code].values())
    # EBITDA replaces EBIT only when it can be built for every column that has EBIT (CVM quarterly cash flows are
    # year-to-date, so 2T/3T have no D&A): otherwise EBIT stays, and EBITDA shows where it exists.
    full = all(out["k09"].get(c) is not None for c in cols if out["k11"].get(c) is not None)
    drop = ({"k11", "k12"} if full else set()) if has("k09") else {"k09", "k10"}
    rows, gap = [], False
    for spec_row in KEY_ROWS:
        if spec_row is None:
            gap = bool(rows)
            continue
        code, pt, en, unit, sub = spec_row
        if code in drop or not has(code):
            continue
        if gap:
            rows.append({"code": f"sep{len(rows)}", "label": "", "label_en": "", "depth": 1, "values": {}, "sep": True})
            gap = False
        rows.append({"code": code, "label": pt, "label_en": en, "unit": unit, "depth": 1, "values": out[code],
                     **({"sub": True} if sub else {}), **({"decimals": 2} if unit == "eps" else {})})
    return {"columns": cols, "rows": rows}
