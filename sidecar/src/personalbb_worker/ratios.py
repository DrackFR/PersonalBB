"""Ratio engine for FIN (statement "RAT"): margins, returns, leverage and liquidity per
period, plus valuation multiples on the latest column from the current market cap.

Inputs are the same as-filed figures FIN shows (CVM DFP/ITR for Brazil, SEC XBRL for the US);
every ratio is computed in-house from them, so a missing account shows as missing
rather than being estimated. Quarterly flows are annualised (×4) for ROE/ROA and
debt/EBIT; valuation uses trailing-12-month earnings (sum of the last 4 quarters, or the
last fiscal year in the annual view).
"""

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
