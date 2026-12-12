"""MRGC: merger simulation — accretion / dilution of a hypothetical acquisition of one listed company by another.

    GET /api/mrgc/<ACQUIRER>/<TARGET>

Company figures come from the terminal's own data: dcf's base (CVM DFP/ITR or SEC XBRL: trailing-12-month revenue,
EBITDA, net income, net debt, share count), dcf's last price and the FX history chartfields.fx_asof serves. A figure
that cannot be had is None with a reason; every one of them can be typed over (a_<field> = acquirer, t_<field> =
target, in currency units / shares).

Formulas (all money in the acquirer's currency; target figures × fx = acquirer units per 1 target unit;
s / c / d = stock / cash / new-debt shares of the consideration; t = tax rate; φ = synergy share in year 1):

    offer price     = target price × (1 + premium)                (target currency)
    equity value E  = offer price × target shares × fx
    enterprise value= E + target net debt × fx
    fees F          = fees% × E
    refinanced R    = max(target net debt × fx, 0) if refinance else 0
    cash-like need  = (1 − s) × E + F + R, split cash : new debt as c : d (all debt when c = d = 0)  → C, D
    new shares N    = s × E ÷ acquirer price;  exchange ratio = N ÷ target shares
    ownership       = N ÷ (acquirer shares + N)
    NI pro forma    = NI_A + NI_T + (1 − t) × (φ × synergies − kd × D − cash_rate × C + target_kd × R)
    accretion %     = (NI_PF ÷ (shares_A + N)) ÷ (NI_A ÷ shares_A) − 1
    break-even S*   = (EPS_A × (shares_A + N) − NI_A − NI_T − (1 − t) × (−kd D − cash_rate C + target_kd R))
                      ÷ ((1 − t) × φ)                                   (run-rate, pre-tax)
    PF net debt     = ND_A + ND_T + D + C − R;  PF EBITDA = EBITDA_A + EBITDA_T + φ × synergies
"""

import math
from datetime import date, timedelta

from . import config
from .net import now_iso

# Stated conventions, % a year, by the market of the company that pays or owes. Not market estimates: edit them.
KD = {"BR": 14.0, "US": 6.0}          # pre-tax cost of debt
CASH_RATE = {"BR": 11.0, "US": 4.0}   # pre-tax interest foregone on cash spent
CURRENCY_MARKET = {"BRL": "BR", "USD": "US"}
PREMIUM, STOCK, PHASE, FEES = 30.0, 50.0, 50.0, 2.0

MONEY_FIELDS = ("price", "shares", "revenue", "ebitda", "net_income", "net_debt", "cash")
RANGES = {"premium": (-50, 500), "stock": (0, 100), "cash": (0, 100), "debt": (0, 100), "kd": (0, 100),
          "tax": (0, 60), "phase": (0, 100), "fees": (0, 20), "cash_rate": (0, 100), "target_kd": (0, 100)}


def msg(pt: str, en: str) -> list[str]:
    return [pt, en]


def _err(pt: str, en: str) -> ValueError:
    return ValueError(f"{pt} / {en}")


def _num(v, name: str) -> float | None:
    if v is None or str(v).strip() == "":
        return None
    try:
        x = float(str(v).strip().replace(",", "."))
    except ValueError:
        raise _err(f"{name}: valor inválido ({v})", f"{name}: invalid value ({v})")
    if not math.isfinite(x):
        raise _err(f"{name}: valor inválido ({v})", f"{name}: invalid value ({v})")
    return x


def _div(a, b):
    return a / b if a is not None and b is not None and b != 0 else None


def _mul(a, b):
    return a * b if a is not None and b is not None else None


def _add(*xs):
    return None if any(x is None for x in xs) else sum(xs)


# ------------------------------------------------------------------ assumptions

def assumptions(q: dict, acquirer_market: str = "BR", target_market: str = "BR") -> dict:
    """Validated assumptions from the query, with the stated defaults (percentages in %)."""
    from .wacc import statutory_tax
    given = {k: _num(q.get(k), k) for k in RANGES}
    for k, v in given.items():
        lo, hi = RANGES[k]
        if v is not None and not lo <= v <= hi:
            raise _err(f"{k} deve estar entre {lo} e {hi}", f"{k} must be between {lo} and {hi}")
    stock = STOCK if given["stock"] is None else given["stock"]
    cash = 0.0 if given["cash"] is None else given["cash"]
    debt = max(100.0 - stock - cash, 0.0) if given["debt"] is None else given["debt"]
    if abs(stock + cash + debt - 100.0) > 0.01:
        raise _err(f"ações + caixa + dívida nova deve somar 100% (soma {stock + cash + debt:g}%)",
                   f"stock + cash + new debt must add up to 100% (got {stock + cash + debt:g}%)")
    flag = str(q.get("refinance") or "0").strip().lower()
    if flag not in ("0", "1", "true", "false"):
        raise _err("refinance deve ser 0 ou 1", "refinance must be 0 or 1")
    fx = _num(q.get("fx"), "fx")
    if fx is not None and fx <= 0:
        raise _err("fx deve ser positivo", "fx must be positive")
    defaults = {"premium": PREMIUM, "kd": KD[acquirer_market], "tax": statutory_tax(acquirer_market)[0],
                "phase": PHASE, "fees": FEES, "cash_rate": CASH_RATE[acquirer_market], "target_kd": KD[target_market]}
    out = {k: (d if given[k] is None else given[k]) for k, d in defaults.items()}
    out.update(stock=stock, cash=cash, debt=debt, synergies=_num(q.get("synergies"), "synergies") or 0.0,
               refinance=flag in ("1", "true"), fx=fx)
    return out


# ------------------------------------------------------------------ pure simulation

def _core(acq: dict, tgt: dict, a: dict) -> dict:
    """One scenario, no tables. acq / tgt: {currency, price, shares, revenue, ebitda, net_income, net_debt, cash}."""
    reasons: dict[str, list[str]] = {}
    same = acq.get("currency") == tgt.get("currency")
    fx = 1.0 if same else a.get("fx")

    def need(name: str, value, **inputs):
        gone = [k.replace("__", ".") for k, v in inputs.items() if v is None]
        if value is None and name not in reasons:
            what = ", ".join(gone) or "-"
            reasons[name] = msg(f"falta: {what}", f"missing: {what}")
        return value

    s, c, d = a["stock"] / 100, a["cash"] / 100, a["debt"] / 100
    tax, phase = a["tax"] / 100, a["phase"] / 100
    syn = a["synergies"]
    ni_a, sh_a, p_a = acq.get("net_income"), acq.get("shares"), acq.get("price")
    ni_t, sh_t, p_t = _mul(tgt.get("net_income"), fx), tgt.get("shares"), tgt.get("price")
    nd_a, nd_t = acq.get("net_debt"), _mul(tgt.get("net_debt"), fx)
    rev_t, ebitda_t = _mul(tgt.get("revenue"), fx), _mul(tgt.get("ebitda"), fx)

    offer = _mul(p_t, 1 + a["premium"] / 100)
    equity = need("equity_value", _mul(_mul(offer, sh_t), fx), target__price=p_t, target__shares=sh_t, fx=fx)
    ev = need("enterprise_value", _add(equity, nd_t), equity_value=equity, target__net_debt=nd_t)
    fees = _mul(equity, a["fees"] / 100)
    refin = (None if nd_t is None else max(nd_t, 0.0)) if a["refinance"] else 0.0
    funded = _add(_mul(equity, 1 - s), fees, refin)
    cash_part = c / (c + d) if c + d > 0 else 0.0
    cash_used = _mul(funded, cash_part)
    new_debt = _add(funded, -cash_used if cash_used is not None else None)
    stock_value = _mul(equity, s)
    new_shares = 0.0 if s == 0 else _div(stock_value, p_a)
    need("new_shares", new_shares, equity_value=equity, acquirer__price=p_a)
    sh_pf = _add(sh_a, new_shares)

    interest = None
    if new_debt is not None and cash_used is not None and refin is not None:
        interest = -a["kd"] / 100 * new_debt - a["cash_rate"] / 100 * cash_used + a["target_kd"] / 100 * refin
    adj = _mul(_add(phase * syn, interest), 1 - tax)
    ni_pf = need("net_income_pf", _add(ni_a, ni_t, adj), acquirer__net_income=ni_a, target__net_income=ni_t,
                 financing=adj, fx=fx)
    eps_before = need("eps_before", _div(ni_a, sh_a), acquirer__net_income=ni_a, acquirer__shares=sh_a)
    eps_after = need("eps_after", _div(ni_pf, sh_pf), net_income_pf=ni_pf, shares_pf=sh_pf)
    accretion_ps = _add(eps_after, -eps_before if eps_before is not None else None)
    accretion = None
    if eps_before is not None and eps_before <= 0:
        reasons["accretion_pct"] = msg("LPA da compradora ≤ 0: variação percentual sem sentido",
                                       "acquirer EPS ≤ 0: a percentage change is meaningless")
    elif accretion_ps is not None:
        accretion = accretion_ps / eps_before * 100
    else:
        need("accretion_pct", None, eps_before=eps_before, eps_after=eps_after)

    breakeven = None
    if phase == 0 or tax >= 1:
        reasons["breakeven_synergies"] = msg("nenhuma sinergia no ano 1 (0% faseado)",
                                             "no synergies in year 1 (0% phased)")
    else:
        required = None
        if None not in (eps_before, sh_pf, ni_a, ni_t, interest):
            required = (eps_before * sh_pf - ni_a - ni_t - (1 - tax) * interest) / ((1 - tax) * phase)
        breakeven = need("breakeven_synergies", required, eps_before=eps_before, shares_pf=sh_pf,
                         target__net_income=ni_t, financing=interest)

    nd_pf = need("net_debt_pf", _add(nd_a, nd_t, funded, -refin if refin is not None else None),
                 acquirer__net_debt=nd_a, target__net_debt=nd_t, financing=funded)
    ebitda_pf = _add(acq.get("ebitda"), ebitda_t, phase * syn)
    need("ebitda_pf", ebitda_pf, acquirer__ebitda=acq.get("ebitda"), target__ebitda=ebitda_t)

    def multiple(name: str, value, base, label_pt: str, label_en: str):
        if value is None or base is None:
            gone = [x for x, v in (("valor/value", value), (f"{label_pt}/{label_en}", base)) if v is None]
            reasons[name] = msg(f"falta: {', '.join(gone)}", f"missing: {', '.join(gone)}")
            return None
        if base <= 0:
            reasons[name] = msg(f"{label_pt} ≤ 0: múltiplo sem sentido", f"{label_en} ≤ 0: the multiple is meaningless")
            return None
        return value / base

    def multiples(prefix: str, eq, firm, rev, ebitda, ni):
        return {"ev_ebitda": multiple(f"{prefix}.ev_ebitda", firm, ebitda, "EBITDA", "EBITDA"),
                "pe": multiple(f"{prefix}.pe", eq, ni, "lucro", "earnings"),
                "ev_sales": multiple(f"{prefix}.ev_sales", firm, rev, "receita", "revenue")}

    equity_a = _mul(p_a, sh_a)
    lev_pf = None
    if nd_pf is not None and ebitda_pf is not None:
        lev_pf = multiple("leverage_pf", nd_pf, ebitda_pf, "EBITDA", "EBITDA")
    lev_a = None
    if nd_a is not None and acq.get("ebitda") is not None:
        lev_a = multiple("leverage_acquirer", nd_a, acq.get("ebitda"), "EBITDA", "EBITDA")

    def row(code, a_v, t_v, combined):
        adjustment = None
        if combined is not None and a_v is not None:
            adjustment = combined - a_v - (t_v or 0.0)
        return {"code": code, "acquirer": a_v, "target": t_v, "adjustment": adjustment, "combined": combined}

    rev_a, ebitda_a = acq.get("revenue"), acq.get("ebitda")
    pro_forma = [
        row("revenue", rev_a, rev_t, _add(rev_a, rev_t)),
        row("ebitda", ebitda_a, ebitda_t, ebitda_pf),
        row("net_income", ni_a, ni_t, ni_pf),
        row("shares", sh_a, None, sh_pf),
        row("net_debt", nd_a, nd_t, nd_pf),
        {"code": "eps", "acquirer": eps_before, "target": None, "adjustment": accretion_ps, "combined": eps_after},
    ]
    cash_have = acq.get("cash")
    return {
        "fx": fx, "offer_price": offer, "offer_price_acquirer": _mul(offer, fx), "equity_value": equity,
        "enterprise_value": ev, "fees": fees, "new_debt": new_debt, "cash_used": cash_used, "refinanced": refin,
        "stock_value": stock_value, "new_shares": new_shares, "shares_pf": sh_pf,
        "exchange_ratio": _div(new_shares, sh_t), "exchange_ratio_all_stock": _div(_mul(offer, fx), p_a),
        "ownership_target": _mul(_div(new_shares, sh_pf), 100), "ownership_acquirer": _mul(_div(sh_a, sh_pf), 100),
        "multiples_paid": multiples("paid", equity, ev, rev_t, ebitda_t, ni_t),
        "multiples_acquirer": multiples("acquirer", equity_a, _add(equity_a, nd_a), rev_a, ebitda_a, ni_a),
        "uses": [{"code": "equity", "value": equity}, {"code": "refinance", "value": refin}, {"code": "fees", "value": fees}],
        "sources": [{"code": "stock", "value": stock_value}, {"code": "debt", "value": new_debt},
                    {"code": "cash", "value": cash_used}],
        "uses_total": _add(equity, refin, fees), "sources_total": _add(stock_value, new_debt, cash_used),
        "pro_forma": pro_forma, "net_income_pf": ni_pf, "eps_before": eps_before, "eps_after": eps_after,
        "accretion_ps": accretion_ps, "accretion_pct": accretion,
        "breakeven_synergies": breakeven, "breakeven_synergies_year1": _mul(breakeven, phase),
        "net_debt_pf": nd_pf, "ebitda_pf": ebitda_pf, "leverage_pf": lev_pf, "leverage_acquirer": lev_a,
        "cash_short": cash_used is not None and cash_have is not None and cash_used > cash_have + 0.5,
        "reasons": reasons,
    }


def _axis(values) -> list[float]:
    return sorted({round(float(v), 6) for v in values})


def _grid(acq, tgt, a, rows: tuple[str, list[float]], cols: tuple[str, list[float]]) -> dict:
    def cell(r, c):
        x = dict(a)
        for key, v in ((rows[0], r), (cols[0], c)):
            x[key] = v
            if key == "stock":  # the rest keeps the base cash : new debt proportion (all debt for an all-stock base)
                rest = a["cash"] + a["debt"]
                x["cash"] = (100 - v) * a["cash"] / rest if rest else 0.0
                x["debt"] = 100 - v - x["cash"]
        return _core(acq, tgt, x)["accretion_pct"]
    return {"row": rows[0], "col": cols[0], "rows": rows[1], "cols": cols[1],
            "cells": [[cell(r, c) for c in cols[1]] for r in rows[1]]}


NOTES = [
    msg("Ágio (goodwill) e a amortização de intangíveis da alocação do preço de compra NÃO são modelados.",
        "Goodwill and the amortisation of purchase-price-allocation intangibles are NOT modelled."),
    msg("Base: lucro dos últimos 12 meses reportados, sem projeção; o “ano 1” é essa base mais os ajustes.",
        "Base: reported trailing-12-month earnings, no forecast; “year 1” is that base plus the adjustments."),
    msg("Taxas de emissão da dívida não são amortizadas; as taxas da transação entram só nas fontes e usos.",
        "Financing fees are not amortised; transaction fees appear only in sources and uses."),
    msg("Sem participações minoritárias, ações em tesouraria a mais, opções/conversíveis, contábeis de arrendamento ou impostos diferidos da operação.",
        "No minority interests, additional treasury shares, options/convertibles, lease accounting or deal deferred taxes."),
    msg("Refinanciar: a dívida líquida da alvo (se positiva) vira dívida nova/caixa ao kd da compradora, e o juro antigo sai do lucro ao kd da alvo (premissa).",
        "Refinancing: the target's net debt (if positive) becomes new debt/cash at the acquirer's kd, and its old interest leaves earnings at the target's kd (assumption)."),
    msg("Juros novos, juros perdidos sobre o caixa e sinergias são tributados à mesma alíquota.",
        "New interest, foregone interest on cash and synergies are taxed at the same rate."),
]


def simulate(acquirer: dict, target: dict, a: dict) -> dict:
    """Pure: the scenario `a` (see assumptions(); a["fx"] = acquirer units per target unit) plus the two sensitivities."""
    out = _core(acquirer, target, a)
    prem = _axis(max(a["premium"] + k, RANGES["premium"][0]) for k in (-20, -10, 0, 10, 20))
    out["sensitivity_premium_stock"] = _grid(acquirer, target, a, ("premium", prem),
                                             ("stock", _axis([0, 25, 50, 75, 100, a["stock"]])))
    rev_t = _mul(target.get("revenue"), out["fx"])
    syn = a["synergies"]
    steps = [0.0, syn]
    if rev_t is not None and rev_t > 0:
        steps += [rev_t * k / 100 for k in (1, 2.5, 5, 10)]
    elif syn:
        steps += [syn / 2, syn * 1.5, syn * 2]
    kds = _axis(max(a["kd"] + k, 0.0) for k in (-4, -2, 0, 2, 4))
    out["sensitivity_synergies_kd"] = _grid(acquirer, target, a, ("synergies", _axis(steps)), ("kd", kds))
    out["notes"] = NOTES
    return out


# ------------------------------------------------------------------ company data

def _blank(ticker: str, market: str, currency: str) -> dict:
    return {"ticker": ticker, "name": None, "market": market, "currency": currency, "period": None, "period_end": None,
            "price_date": None, "price_source": None, "source": None, "tax_rate": None, "reasons": {}, "overridden": [],
            **{k: None for k in MONEY_FIELDS}}


def _demo(ticker, currency, price, shares, revenue, ebitda, ni, net_debt, cash) -> dict:
    return {**_blank(ticker, CURRENCY_MARKET[currency], currency), "name": f"{ticker} (fictícia / synthetic)",
            "price": price, "shares": shares, "revenue": revenue, "ebitda": ebitda, "net_income": ni,
            "net_debt": net_debt, "cash": cash, "tax_rate": 0.25, "period": "LTM", "period_end": "2026-09-30",
            "price_date": "2026-09-30", "price_source": "fixtures", "source": "fixtures"}


# fixtures mode: a synthetic set, never real companies
DEMO = {
    "DEMO3": _demo("DEMO3", "BRL", 25.0, 400e6, 8_000e6, 1_600e6, 700e6, 2_000e6, 1_200e6),
    "DEMO4": _demo("DEMO4", "BRL", 12.0, 250e6, 3_000e6, 600e6, 220e6, 500e6, 300e6),
    "DEMOUS": _demo("DEMOUS", "USD", 40.0, 50e6, 900e6, 210e6, 110e6, 150e6, 80e6),
}
DEMO_FX = {("USD", "BRL"): 5.0, ("BRL", "USD"): 0.2}


def load(ticker: str, force: bool = False) -> dict:
    """One company's inputs from the terminal's data; what cannot be had stays None with a reason."""
    t = ticker.upper()
    if config.MODE == "fixtures":
        if t not in DEMO:
            raise LookupError(f"modo fixtures: só {', '.join(DEMO)} / fixtures mode: {', '.join(DEMO)} only")
        return {**DEMO[t], "reasons": {}, "overridden": []}
    from . import dcf, markets
    route = markets.route(t)
    if route is not None and route.market != "US":
        raise _err(f"{t}: MRGC cobre ações brasileiras e americanas", f"{t}: MRGC covers Brazilian and US stocks")
    market = "US" if route else "BR"
    out = _blank(t, market, "USD" if route else "BRL")
    failures = {}
    base = px = None
    try:
        base = dcf._cached_base(t, dcf.HIST_YEARS, None, force)
    except Exception as e:
        failures["statements"] = str(e)
    try:
        px = dcf._price(t, None)
    except Exception as e:
        failures["price"] = str(e)
    if base is None and px is None:
        raise LookupError(f"{t}: {failures['statements']}")
    if px:
        out.update(price=px.get("price"), price_date=px.get("date"), price_source=px.get("source"))
    else:
        out["reasons"]["price"] = msg(failures["price"], failures["price"])
    if base is None:
        why = msg(failures["statements"], failures["statements"])
        out["reasons"].update({k: why for k in MONEY_FIELDS if k != "price"})
        return out
    annual = base.get("annual") or []
    ref = base.get("ltm") or (annual[-1] if annual else {})
    bal = base.get("balance") or {}
    out.update(name=base.get("name"), currency=base.get("currency") or out["currency"], period=ref.get("label"),
               period_end=ref.get("end"), source=" · ".join(base.get("sources") or []),
               revenue=ref.get("revenue"), ebitda=ref.get("ebitda"), net_income=ref.get("ni"),
               net_debt=bal.get("net_debt"), cash=bal.get("cash"), tax_rate=ref.get("tax_rate"))
    shares = (base.get("shares") or {}).get("shares")
    if shares and market == "BR":
        shares *= dcf.share_scale(shares, (px or {}).get("market_cap"), (px or {}).get("price"))[0]
        try:  # the price of a unit ("11") buys several shares: count units, not shares
            from .chartfields import _unit_shares
            shares /= _unit_shares(t)
        except Exception as e:
            shares, out["reasons"]["shares"] = None, msg(str(e), str(e))
    out["shares"] = shares
    if base.get("financial"):
        why = msg("instituição financeira: EBITDA e dívida líquida não se aplicam",
                  "financial institution: EBITDA and net debt do not apply")
        out.update(ebitda=None, net_debt=None)
        out["reasons"].update(ebitda=why, net_debt=why)
    for k in MONEY_FIELDS:
        if out[k] is None and k not in out["reasons"]:
            out["reasons"][k] = msg("não encontrado nas demonstrações", "not found in the filings")
    return out


def apply_overrides(company: dict, q: dict, prefix: str) -> dict:
    out = {**company, "reasons": dict(company["reasons"]), "overridden": []}
    for k in MONEY_FIELDS:
        v = _num(q.get(f"{prefix}_{k}"), f"{prefix}_{k}")
        if v is None:
            continue
        if k in ("price", "shares") and v <= 0:
            raise _err(f"{prefix}_{k} deve ser positivo", f"{prefix}_{k} must be positive")
        out[k] = v
        out["overridden"].append(k)
        out["reasons"].pop(k, None)
    return out


def fx_rate(src: str, dst: str) -> tuple[float | None, str, list[str] | None]:
    """(units of dst per unit of src, source, reason when None) — the FX history the charts use."""
    if src == dst:
        return 1.0, "-", None
    if config.MODE == "fixtures":
        r = DEMO_FX.get((src, dst))
        return r, "fixtures", None if r else msg("sem câmbio nos fixtures", "no FX in the fixtures")
    try:
        from .chartfields import fx_asof
        today = date.today()
        r = fx_asof(src, dst, (today - timedelta(days=30)).isoformat())(today.isoformat())
        if not r:
            raise LookupError(f"sem câmbio {src}/{dst} / no {src}/{dst} rate")
        return r, f"{src}/{dst} (PTAX / Yahoo)", None
    except Exception as e:
        return None, "-", msg(str(e), str(e))


def h_mrgc(q, acquirer, target):
    q = q or {}
    if acquirer.upper() == target.upper():
        raise _err("compradora e alvo são a mesma empresa", "acquirer and target are the same company")
    assumptions(q)  # reject a bad parameter before any download
    force = q.get("refresh") == "1"
    acq = apply_overrides(load(acquirer, force), q, "a")
    tgt = apply_overrides(load(target, force), q, "t")
    a = assumptions(q, acq["market"], tgt["market"])
    rate, fx_source, fx_reason = (a["fx"], "user", None) if a["fx"] else fx_rate(tgt["currency"], acq["currency"])
    a["fx"] = rate
    return {"acquirer": acq, "target": tgt, "assumptions": a,
            "fx": {"rate": rate, "from": tgt["currency"], "to": acq["currency"], "source": fx_source, "reason": fx_reason},
            "result": simulate(acq, tgt, a), "computed_at": now_iso()}


ROUTES_GET = [(r"^/api/mrgc/([A-Za-z0-9._^=\-]+)/([A-Za-z0-9._^=\-]+)$", h_mrgc)]
