"""WACC: cost of capital calculator (CAPM cost of equity + after-tax cost of debt).

    Ke   = rf + β × ERP + CRP
    Kd'  = Kd × (1 − t)
    WACC = E/(E+D) × Ke + D/(E+D) × Kd'
    real = (1 + nominal) / (1 + π) − 1, π = implied inflation (default: breakeven of the two rf inputs)

Every input has a default with its source and can be overridden (query params, % a.a. unless noted):
  rf    Brazil: DI1 pre rate interpolated at 10 years (2520 DU, flat-forward on the B3 settlement curve);
        US: Treasury 10-year par yield. Both are nominal, local currency.
  infl  π for the real figures: breakeven of rf against the real rate (Brazil: NTN-B nearest to 10 years,
        Tesouro Direto buy rate; US: 10-year TIPS par yield).
  beta  OLS beta of weekly returns over 2 years vs Ibovespa (US: SPY), as BETA computes it; the
        Blume-adjusted value (0.67 β + 0.33) is reported alongside, not used by default.
  erp   equity risk premium — a conventional 5.0% placeholder, not a market estimate; edit it.
  crp   country risk premium — 0 by default: a local-currency rf (DI1) already prices Brazil risk;
        add CRP only when rf is a USD risk-free rate.
  kd    pre-tax cost of debt. Brazil: financial expenses of the last DFP (the "despesas financeiras"
        sub-account when the company splits out FX variation, else DRE 3.06.02) ÷ average gross debt
        (BPP 2.01.04 + 2.02.01, start and end of the year). US: interest expense ÷ average debt from
        SEC XBRL. Financial expenses include more than interest, so this is an approximation; when the
        result is missing or implausible (outside 1–40% a.a.) the default is rf + 2.0 p.p., flagged.
  tax   34% Brazil (IRPJ 25% + CSLL 9%), 21% US (federal statutory; state taxes not included).
  e, d  equity and debt values (currency units): market cap (brapi / Finnhub) and net debt (gross
        debt − cash and financial investments) from the latest quarterly balance sheet; debt=gross
        uses gross debt. Book debt stands in for market value of debt. Net cash counts as D = 0.
Banks and insurers: WACC does not fit funding-is-the-business companies; D defaults to 0 (WACC = Ke).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import json
import time
from datetime import date

from . import store
from .net import now_iso

DEFAULT_ERP = 5.0
DEFAULT_SPREAD = 2.0
TAX = {"BR": 34.0, "US": 21.0}
KD_RANGE = (1.0, 40.0)
TTL = 6 * 3600
_FINANCIAL = ("banco", "bancos", "intermedia", "segurad", "previdência", "previdencia", "seguros")


# ------------------------------------------------------------------ pure math

def real_rate(nominal: float | None, infl: float | None) -> float | None:
    if nominal is None or infl is None:
        return None
    return ((1 + nominal / 100) / (1 + infl / 100) - 1) * 100


def compute(rf, beta, erp, crp, kd, tax, equity, debt, infl) -> dict:
    """All rates in % a.a.; equity/debt in currency units. Missing inputs give None outputs, never zeros."""
    ke = rf + beta * erp + (crp or 0) if None not in (rf, beta, erp) else None
    kd_at = kd * (1 - tax / 100) if None not in (kd, tax) else None
    d = max(debt, 0.0) if debt is not None else None
    if equity is not None and d is not None and equity + d > 0:
        we, wd = equity / (equity + d), d / (equity + d)
    else:
        we = wd = None
    if we is not None and ke is not None and (wd == 0 or kd_at is not None):
        wacc = we * ke + (wd * kd_at if wd else 0.0)
    else:
        wacc = None
    return {"ke": ke, "kd_after_tax": kd_at, "we": we, "wd": wd, "d_e": d / equity if d is not None and equity else None,
            "wacc": wacc, "ke_real": real_rate(ke, infl), "kd_after_tax_real": real_rate(kd_at, infl),
            "wacc_real": real_rate(wacc, infl), "beta_premium": beta * erp if None not in (beta, erp) else None}


def implied_kd(interest: float | None, debt_end: float | None, debt_start: float | None) -> float | None:
    """|financial expense| ÷ average gross debt, in %; None when either side is missing or debt is 0."""
    debts = [x for x in (debt_end, debt_start) if x is not None]
    if interest is None or not debts:
        return None
    avg = sum(debts) / len(debts)
    return abs(interest) / avg * 100 if avg > 0 else None


def _num(v) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"valor inválido: {v}")


# ------------------------------------------------------------------ default inputs (network)

def _inp(value, source, when=None, note=None, **extra) -> dict:
    return {"value": value, "source": source, "date": when, "note": note, **extra}


def _rates_br(out: dict, errors: dict) -> None:
    from . import curves, futures
    try:
        c = curves.br_curve()
        vertices = [(r["du"], r["rate"] / 100) for r in c["di"]]
        if not vertices:
            raise LookupError("curva DI1 vazia")
        du = min(2520, vertices[-1][0])
        rf = futures.interp_flat_forward(vertices, du)
        out["rf"] = _inp(rf * 100 if rf is not None else None,
                         f"B3 DI1 pré, {du / 252:.1f} anos ({du} DU, flat-forward)", c.get("date"),
                         None if du == 2520 else "curva DI1 não chega a 10 anos: usado o último vértice")
        ntnb = [t for t in c["titles"] if t["kind"] == "NTN-B" and t.get("rate") is not None]
        if ntnb:
            b = min(ntnb, key=lambda t: abs(t["years"] - du / 252))
            out["rf_real"] = _inp(b["rate"], f"Tesouro Direto NTN-B {b['maturity'][:4]} (taxa de compra, IPCA+)", c.get("td_date"))
            if rf is not None:
                out["infl"] = _inp(curves.breakeven(rf * 100, b["rate"]), "inflação implícita: DI1 10a vs NTN-B", c.get("date"))
    except Exception as e:
        errors["rf"] = str(e)


def _rates_us(out: dict, errors: dict) -> None:
    from . import curves
    try:
        c = curves.us_curve()
        ten = next((x for x in c["tenors"] if x["years"] == 10), None)
        if not ten or ten.get("now") is None:
            raise LookupError("sem taxa de 10 anos na curva do Treasury")
        out["rf"] = _inp(ten["now"], "US Treasury 10 anos (par yield)", c.get("date"))
        if ten.get("real") is not None:
            out["rf_real"] = _inp(ten["real"], "TIPS 10 anos (par real yield)", c.get("real_date") or c.get("date"))
            out["infl"] = _inp(ten.get("bei") if ten.get("bei") is not None else ten["now"] - ten["real"],
                               "breakeven 10 anos (Treasury − TIPS)", c.get("date"))
    except Exception as e:
        errors["rf"] = str(e)


def _beta(ticker: str, out: dict, errors: dict) -> None:
    from . import stats_api
    try:
        b = stats_api.h_beta({"period": "2Y", "freq": "W"}, ticker)
        if b.get("beta_raw") is None:
            raise LookupError("histórico insuficiente para o beta")
        out["beta"] = _inp(b["beta_raw"], f"BETA vs {b['bench_label']}, semanal, 2 anos (MQO)", now_iso()[:10],
                           f"ajustado (Blume) {b['beta_adj']:.2f} · R² {b['r2']:.2f} · n={b['n']}" if b.get("beta_adj") is not None else None,
                           beta_adj=b.get("beta_adj"), r2=b.get("r2"), se=b.get("se_beta"), n=b.get("n"), bench=b["bench"])
    except Exception as e:
        errors["beta"] = str(e)


def _col_value(stmt: dict, codes: list[str], col: str) -> float | None:
    for code in codes:
        row = next((r for r in stmt["rows"] if r["code"] == code), None)
        if row and row["values"].get(col) is not None:
            return row["values"][col]
    return None


def _sum(*xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def br_interest(dre: dict, col: str) -> tuple[float | None, str]:
    """Financial expenses of one DRE column: the 'despesas financeiras'/'juros' sub-account of 3.06.02 when the
    company splits FX variation out (Petrobras, Rumo), else 3.06.02 itself."""
    subs = [r for r in dre["rows"] if r["code"].startswith("3.06.02.") and r["code"].count(".") == 3]
    for r in subs:
        label = (r["label"] or "").lower()
        if ("despesas financeiras" in label or "juros" in label) and r["values"].get(col):
            return r["values"][col], f"{r['code']} {r['label']}"
    v = _col_value(dre, ["3.06.02"], col)
    return v, "3.06.02 Despesas Financeiras"


def _fin_br(ticker: str, out: dict, errors: dict, extra: dict) -> None:
    from . import app
    # Capital structure: latest balance sheet (quarterly view; the newest column may be a DFP year end).
    try:
        bpp = app.h_fin({"doc": "ITR", "stmt": "BPP", "depth": "3"}, ticker)
        bpa = app.h_fin({"doc": "ITR", "stmt": "BPA", "depth": "3"}, ticker)
        col = bpp["columns"][0]
        scale = 1000.0 if bpp.get("escala") == "MIL" else 1.0
        gross = _sum(_col_value(bpp, ["2.01.04"], col), _col_value(bpp, ["2.02.01"], col))
        acol = next((c for c in bpa["columns"] if c.split("|")[-1] == col.split("|")[-1]), None)
        cash = _sum(_col_value(bpa, ["1.01.01"], acol), _col_value(bpa, ["1.01.02"], acol)) if acol else None
        extra["balance"] = {"date": col.split("|")[-1], "label": col.split("|")[0], "gross_debt": gross * scale if gross is not None else None,
                            "cash": cash * scale if cash is not None else None,
                            "net_debt": (gross - cash) * scale if gross is not None and cash is not None else None,
                            "source": "CVM ITR/DFP — BPP 2.01.04 + 2.02.01; BPA 1.01.01 + 1.01.02", "available_at": bpp.get("available_at")}
    except Exception as e:
        errors["d"] = str(e)
    # Cost of debt: last fiscal year.
    try:
        dre = app.h_fin({"doc": "DFP", "stmt": "DRE", "depth": "4"}, ticker)
        bpp_y = app.h_fin({"doc": "DFP", "stmt": "BPP", "depth": "3"}, ticker)
        col = dre["columns"][0]
        interest, account = br_interest(dre, col)
        cols = [c for c in bpp_y["columns"]]
        debt_end = _sum(_col_value(bpp_y, ["2.01.04"], cols[0]), _col_value(bpp_y, ["2.02.01"], cols[0])) if cols else None
        debt_start = _sum(_col_value(bpp_y, ["2.01.04"], cols[1]), _col_value(bpp_y, ["2.02.01"], cols[1])) if len(cols) > 1 else None
        extra["kd_calc"] = {"period": col.split("|")[0], "interest": interest, "account": account, "debt_end": debt_end,
                            "debt_start": debt_start, "unit": dre.get("escala"), "kd": implied_kd(interest, debt_end, debt_start),
                            "source": "CVM DFP"}
    except Exception as e:
        errors["kd"] = str(e)


def _fact(gaap: dict, concepts: list[str], flow: bool, fresh_after: str | None) -> tuple[float | None, str | None, str | None]:
    """Latest 10-K value of the first concept with a value ending on/after fresh_after -> (value, end, concept)."""
    for c in concepts:
        pts = [x for x in ((gaap.get(c) or {}).get("units") or {}).get("USD", []) if x.get("form") == "10-K"
               and (not flow or (x.get("start") and (date.fromisoformat(x["end"]) - date.fromisoformat(x["start"])).days > 300))]
        if not pts:
            continue
        p = max(pts, key=lambda x: (x["end"], x.get("filed", "")))
        if fresh_after and p["end"] < fresh_after:
            continue
        return float(p["val"]), p["end"], c
    return None, None, None


def us_debt(gaap: dict) -> dict:
    """Debt, cash and interest from SEC XBRL companyfacts (latest 10-K; concepts older than the latest fiscal year are skipped)."""
    ends = [x["end"] for c in ("Assets", "Liabilities") for x in ((gaap.get(c) or {}).get("units") or {}).get("USD", [])
            if x.get("form") == "10-K"]
    fy_end = max(ends) if ends else None
    fresh = fy_end
    lt, end, c1 = _fact(gaap, ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"], False, fresh)
    lt_cur, _, _ = _fact(gaap, ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"], False, fresh)
    if lt is None:
        lt, end, c1 = _fact(gaap, ["LongTermDebt"], False, fresh)
        lt_cur = None
    cp, _, _ = _fact(gaap, ["CommercialPaper", "ShortTermBorrowings"], False, fresh)
    gross = _sum(lt, lt_cur, cp) if lt is not None else None
    cash = _sum(_fact(gaap, ["CashAndCashEquivalentsAtCarryingValue"], False, fresh)[0],
                _fact(gaap, ["MarketableSecuritiesCurrent", "ShortTermInvestments"], False, fresh)[0])
    interest, i_end, ic = _fact(gaap, ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"], True, fresh)
    prev_lt = None
    if lt is not None and c1:
        pts = sorted({x["end"]: x["val"] for x in gaap[c1]["units"]["USD"] if x.get("form") == "10-K" and x["end"] < end}.items())
        prev_lt = float(pts[-1][1]) if pts else None
    return {"date": fy_end, "gross_debt": gross, "cash": cash, "net_debt": gross - cash if gross is not None and cash is not None else None,
            "interest": interest, "interest_concept": ic,
            "kd": implied_kd(interest, lt + (lt_cur or 0) if lt is not None else None, prev_lt + (lt_cur or 0) if prev_lt is not None else None),
            "source": "SEC XBRL companyfacts (10-K)"}


def _fin_us(r, out: dict, errors: dict, extra: dict) -> None:
    from .sources import edgar
    try:
        row = edgar.lookup(r.symbol)
        if not row:
            raise LookupError("ticker fora da lista da SEC")
        facts, _ = edgar.companyfacts(int(row["cik"]))
        d = us_debt((facts.get("facts") or {}).get("us-gaap") or {})
        extra["balance"] = {k: d[k] for k in ("date", "gross_debt", "cash", "net_debt", "source")}
        extra["kd_calc"] = {"period": d["date"], "interest": d["interest"], "account": d["interest_concept"], "kd": d["kd"],
                            "unit": "USD", "source": d["source"]}
        if d["gross_debt"] is None:
            errors["d"] = "dívida não encontrada no XBRL do último 10-K — informe d="
    except Exception as e:
        errors["d"] = str(e)


def defaults(ticker: str) -> dict:
    """Default inputs (with sources) for a ticker; network-heavy, cached 6 h (5 min when something failed)."""
    from . import app, markets
    t = ticker.upper()
    r = markets.route(t)
    if r is not None and r.market != "US":
        raise ValueError(f"{t}: WACC cobre ações brasileiras e americanas")
    market = "US" if r else "BR"
    out, errors, extra = {}, {}, {}
    (_rates_us if r else _rates_br)(out, errors)
    _beta(t, out, errors)
    name = sector = currency = None
    try:
        view = app.h_security({}, t)
        q = view.get("quote") or {}
        mcap = view.get("market_cap") or q.get("market_cap")
        sec = view.get("security") or {}
        co = view.get("company") or {}
        name, sector, currency = sec.get("name") or co.get("name"), co.get("sector") or co.get("industry"), sec.get("currency")
        if mcap:
            out["e"] = _inp(float(mcap), "valor de mercado (brapi)" if market == "BR" else "valor de mercado (Finnhub)",
                            (q.get("time") or "")[:10] or None, price=q.get("price"))
        else:
            errors["e"] = "valor de mercado indisponível — informe e="
    except Exception as e:
        errors["e"] = str(e)
    (_fin_us if r else _fin_br)(r if r else t, out, errors, extra)
    financial = any(k in (sector or "").lower() for k in _FINANCIAL)
    return {"ticker": t, "market": market, "name": name, "sector": sector, "currency": currency or ("USD" if r else "BRL"),
            "financial": financial, "inputs": out, "errors": errors, **extra, "computed_at": now_iso()}


def _cached_defaults(ticker: str, force: bool) -> dict:
    key = f"wacc:defaults:{ticker.upper()}"
    hit = store.kv_get(key)
    if hit and not force:
        c = json.loads(hit)
        if time.time() - c["epoch"] < (TTL if not c["data"]["errors"] else 300):
            return c["data"]
    data = defaults(ticker)
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}, ensure_ascii=False))
    return data


# ------------------------------------------------------------------ assemble

PARAMS = ("rf", "beta", "erp", "crp", "kd", "tax", "infl", "e", "d")


def wacc(ticker: str, q: dict | None = None, base: dict | None = None) -> dict:
    """Inputs = defaults overridden by query params; returns every input (value, default, source) and the result."""
    q = q or {}
    base = base if base is not None else _cached_defaults(ticker, q.get("refresh") == "1")
    market = base["market"]
    basis = (q.get("debt") or "net").lower()
    if basis not in ("net", "gross"):
        raise ValueError("debt deve ser net ou gross")
    di = base["inputs"]
    bal = base.get("balance") or {}
    kc = base.get("kd_calc") or {}
    notes = []
    rf_d = (di.get("rf") or {}).get("value")
    # Defaults that depend on other defaults.
    kd_d, kd_src, kd_note = kc.get("kd"), f"{kc.get('account') or 'despesa financeira'} ÷ dívida bruta média ({kc.get('period') or '—'})", None
    if kd_d is None or not (KD_RANGE[0] <= kd_d <= KD_RANGE[1]):
        kd_note = (f"implícito {kd_d:.1f}% fora da faixa plausível" if kd_d is not None else "sem dados para o implícito") + \
                  f"; padrão = rf + {DEFAULT_SPREAD:.1f} p.p."
        kd_d, kd_src = (rf_d + DEFAULT_SPREAD if rf_d is not None else None), f"rf + {DEFAULT_SPREAD:.1f} p.p. (convencional)"
    debt_key = "net_debt" if basis == "net" else "gross_debt"
    d_d = bal.get(debt_key)
    d_src = ("dívida líquida" if basis == "net" else "dívida bruta") + f" — {bal.get('source') or '—'}"
    if base.get("financial"):
        d_d, d_src = 0.0, "banco/seguradora: D = 0 (WACC = Ke)"
        notes.append("Instituições financeiras: dívida é matéria-prima, não estrutura de capital — use Ke (D = 0 por padrão).")
    defaults_ = {
        "rf": di.get("rf") or _inp(None, "indisponível"),
        "beta": di.get("beta") or _inp(None, "indisponível"),
        "erp": _inp(DEFAULT_ERP, "convencional (não é estimativa de mercado) — edite"),
        "crp": _inp(0.0, "0: rf local já embute o risco-país" if market == "BR" else "0 (EUA)"),
        "kd": _inp(kd_d, kd_src, None, kd_note),
        "tax": _inp(TAX[market], "IRPJ 25% + CSLL 9%" if market == "BR" else "federal 21% (sem impostos estaduais)"),
        "infl": di.get("infl") or _inp(None, "indisponível"),
        "e": di.get("e") or _inp(None, "indisponível"),
        "d": _inp(d_d, d_src, bal.get("date")),
    }
    inputs, missing = {}, []
    for k in PARAMS:
        d = defaults_[k]
        v = _num(q.get(k))
        inputs[k] = {**d, "default": d["value"], "value": v if v is not None else d["value"], "edited": v is not None}
        if inputs[k]["value"] is None and k != "infl":
            missing.append(k)
    v = {k: inputs[k]["value"] for k in PARAMS}
    if v["d"] is not None and v["d"] < 0:
        notes.append("Caixa líquido (dívida líquida negativa): D = 0 na estrutura de capital.")
    res = compute(v["rf"], v["beta"], v["erp"], v["crp"], v["kd"], v["tax"], v["e"], v["d"], v["infl"])
    if market == "BR" and (v["crp"] or 0) > 0 and not inputs["rf"]["edited"]:
        notes.append("CRP somado a um rf local (DI1) conta o risco-país duas vezes; use CRP só com rf em dólar.")
    notes.append("Taxas nominais em moeda local; reais = (1 + nominal) ÷ (1 + inflação implícita) − 1.")
    notes.append("Dívida a valor contábil no lugar do valor de mercado; Kd implícito inclui despesas financeiras além de juros.")
    return {"ticker": base["ticker"], "market": market, "name": base.get("name"), "sector": base.get("sector"),
            "currency": base.get("currency"), "financial": base.get("financial"), "debt_basis": basis,
            "inputs": inputs, "extra": {"rf_real": di.get("rf_real"), "balance": bal or None, "kd_calc": kc or None},
            "result": res, "missing": missing, "errors": base.get("errors") or {}, "notes": notes,
            "computed_at": base.get("computed_at"), "as_of": date.today().isoformat()}


def h_wacc(q, ticker):
    return wacc(ticker, q)


ROUTES_GET = [
    (r"^/api/wacc/([A-Za-z0-9.\-]+)$", h_wacc),
]
