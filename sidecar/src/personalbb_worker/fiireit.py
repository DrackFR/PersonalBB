"""FII as listed real estate (REIT convention): class, corporate indicators and valuation metrics per FII, for the
whole universe, sector aggregates, and the FII yield spread over the NTN-B. Contract: docs/fiireit.md.

Bloomberg reclassified Brazilian FIIs in Dec 2026 to the international convention for listed real-estate
companies / REITs. This module gives every FII the metrics a US REIT gets (reitus.py builds the same keys for US
REITs), so both fit one comparison table:

  class      reitclass.classify(segmentoAtuacao, segmentType) (pt/en label, GICS-style sub-industry).
  FFO        no NAREIT standard exists for FIIs; here (approximation, per quarter, CVM informe trimestral, accrual
             basis): net result of the quarter − fair-value adjustments (investment properties, securities,
             liquidity investments) − result of investment-property sales (sale revenue + cost of the property
             sold). FIIs carry properties at fair value and do not depreciate them, so removing the revaluation
             plays the role NAREIT's depreciation add-back plays for a US REIT.
  AFFO       cash-basis net result of the quarter (the "_Financeiro" column CVM uses for the 95 % payout rule:
             no straight-lining, no non-cash items, maintenance already expensed) − cash result of investment-
             property sales. Approximation (no capex line is filed separately).
  TTM        the fund's last 4 filed quarters; per-unit figures divide each quarter by that quarter's units
             (Quantidade_Cotas_Emitidas) and add them up, so issuance during the year is handled.
  EV         market cap (price × units of the latest monthly informe) + debt − liquid assets.
  debt       obligations for property acquisitions + securitisation obligations (CRI issued by the fund).
  cash       cash + government and private bonds + fixed-income funds (liquid assets of the monthly informe).
  LTV        debt ÷ total assets (monthly informe).
  NOI        rental income + property expenses + other property income/expenses (accrual, TTM); None for funds
             without rental income.
  cap rate   NOI TTM ÷ market-implied value of the buildings held directly = EV − (CRI + LCI + FII units + stakes
             in real-estate SPEs, whose income is not rent): the market's cap rate on the buildings, comparable with
             a US REIT's implied cap rate on EV. Only for funds with >= 25 % of assets in buildings (never MTG / FOF).
  payout     declared distributions TTM ÷ FFO TTM (fund level, CVM, the same ratio reitus uses; distributions are
             filed semester-to-date and unrolled into quarters here).
A blank line of a filed informe is a zero (CVM leaves zero lines blank); a fund without the informe gets None,
never 0. Every value's source, approximation flag and note are in `method`.

Universe strategy (no background job, GET never fans out per fund): one brapi /fii/list call (all ~480 FIIs,
price / NAV / P/NAV / DY / investors, cached 12 h by brapi_fii) + two yearly CVM quarterly zips + two yearly CVM
monthly zips (shared with FIIM; parsed once a day into kv by sources/cvm_fii_trim.py) give every metric for every
fund, and the profile route reads the same cached inputs (no per-fund call). The monthly class-median history needs brapi /fii/indicators/history for every fund: it is fetched in batches of
BATCH symbols, at most FILL_BUDGET batches per request and only when the request asks (fill=1), and kept in kv
(fiireit:ih:v1:<hash>, 24 h); the response says how much of the universe it covers.

Spread benchmark: the NTN-B (Tesouro IPCA+ com Juros Semestrais) whose maturity is closest to 5 years, buy rate
(Tesouro Transparente, keyless; month-end quote for the history). FII yields are tax-exempt for individuals and
the NTN-B is not: the spread is gross.
"""

import hashlib
import json
import re
import statistics
import time
from bisect import bisect_right
from datetime import date, timedelta

from . import config, fixtures, kvcache, reitclass, screen, store
from .cvmfunds import fii_ticker
from .net import SourceError
from .sources import brapi_fii, cvm_fii_trim as trim
from .sources import cvm_funds

CONTRACT = ("symbol", "name", "cls", "cls_label", "currency", "price", "mcap", "nav_ps", "p_nav", "dy_12m",
            "dist_ps_ttm", "ffo_ps_ttm", "affo_ps_ttm", "p_ffo", "ffo_yield", "payout", "ev", "debt", "assets", "ltv",
            "noi_ttm", "cap_rate", "vacancy_phys", "vacancy_fin", "delinquency", "area_m2", "rent_m2",
            "top_asset_share", "n_assets", "investors", "as_of")
MTG_KEYS = ("cri_share", "idx_mix", "avg_spread", "cri_ltv", "cri_duration")
TEXT_KEYS = {"symbol", "name", "cls", "cls_label", "currency", "as_of", "idx_mix"}
NUMERIC = tuple(k for k in CONTRACT + MTG_KEYS if k not in TEXT_KEYS)
SERIES_KEYS = {"p_nav": "p_vp", "dy_12m": "dy_12m", "nav_ps": "nav_per_share", "price": "price"}
AGG_KEYS = ("p_nav", "dy_12m", "p_ffo", "ffo_yield", "cap_rate", "vacancy_phys", "ltv")  # same as reitus
HIST_KEYS = ("p_nav", "dy_12m")
STALE_DAYS = 270          # a TTM window ending more than ~3 quarters ago is reported, flagged stale
BATCH = 20                # symbols per /fii/indicators/history call
FILL_BUDGET = 6           # history batches fetched per request (fill=1)
PANEL_TTL = 24 * 3600
PANEL_YEARS = 5
PROPERTY_SHARE = 0.25    # cap rate only for funds with at least this share of assets in buildings held directly
BENCH_TENOR = 5.0
_memo: dict = {}

M = lambda source, approx, note: {"source": source, "approx": approx, "note": note}  # noqa: E731
BRAPI, CVM_Q, CVM_M = "brapi Pro /fii/list", "CVM informe trimestral de FII", "CVM informe mensal de FII"
METHOD = {
    "symbol": M(BRAPI, False, "B3 ticker"),
    "name": M(BRAPI, False, "fund name"),
    "cls": M("reitclass.classify + holdings", False, "class from segmentoAtuacao / segmentType, then CRI+LCI or FII "
             "units >= 50 % of assets (monthly informe) make it MTG / FOF (cls_basis, cls_segment; docs/fiireit.md)"),
    "cls_label": M("reitclass", False, "English label (cls_label_pt: Portuguese); gics: GICS-style sub-industry"),
    "currency": M("-", False, "BRL"),
    "price": M(BRAPI, False, "price of brapi's FII list"),
    "mcap": M(f"{BRAPI} × {CVM_M}", True, "price × units (Cotas_Emitidas) of the latest monthly informe"),
    "nav_ps": M(BRAPI, False, "NAV per unit (navPerShare, from the CVM monthly informe)"),
    "p_nav": M(BRAPI, False, "priceToNav (computed as price ÷ NAV when brapi leaves it blank)"),
    "dy_12m": M(BRAPI, False, "dividendYield12m: distributions of 12 months ÷ price"),
    "dist_ps_ttm": M(CVM_Q, True, "Rendimentos_Declarados (semester-to-date, unrolled) per quarter ÷ that quarter's "
                     "units, summed over the TTM window (same window as FFO)"),
    "ffo_ps_ttm": M(CVM_Q, True, "FFO = net result − fair-value adjustments − property-sale result (accrual); no "
                    "NAREIT standard for FIIs"),
    "affo_ps_ttm": M(CVM_Q, True, "AFFO = cash-basis net result − cash result of property sales"),
    "p_ffo": M("computed", True, "price ÷ FFO per unit TTM (None when FFO ≤ 0)"),
    "ffo_yield": M("computed", True, "FFO per unit TTM ÷ price"),
    "payout": M(CVM_Q, True, "declared distributions TTM ÷ FFO TTM, fund level, as reitus (None when FFO ≤ 0); the "
                "cash basis CVM's 95 % rule uses is affo_ps_ttm"),
    "ev": M("computed", True, "market cap + debt − liquid assets"),
    "debt": M(CVM_M, False, "Obrigacoes_Aquisicao_Imoveis + Obrigacoes_Securitizacao_Recebiveis (blank = 0 in a "
              "filed informe)"),
    "assets": M(CVM_M, False, "Valor_Ativo (total assets)"),
    "ltv": M("computed", False, "debt ÷ total assets"),
    "noi_ttm": M(CVM_Q, True, "rental income + property expenses + other property items, accrual, TTM (None "
                 "without rental income)"),
    "cap_rate": M("computed", True, "NOI TTM ÷ (EV − CRI − LCI − FII units − SPE stakes): market-implied cap rate "
                  "on the buildings held directly; None below 25 % of assets in buildings and for MTG / FOF"),
    "vacancy_phys": M(CVM_Q, False, "area-weighted vacancy of finished rental buildings, latest quarter; blank when "
                      "the filing looks like occupancy (periods.quality)"),
    "vacancy_fin": M("-", True, "financial vacancy is not filed with CVM nor given by brapi: always None"),
    "delinquency": M(CVM_Q, False, "delinquency of finished rental buildings weighted by revenue share, latest "
                     "quarter; blank above 50 % (paid share filed as delinquency, periods.quality)"),
    "area_m2": M(CVM_Q, False, "gross area of finished rental buildings, latest quarter"),
    "rent_m2": M("computed", True, "rental income TTM ÷ 12 ÷ leased area (area × (1 − vacancy)), R$/m²/month"),
    "top_asset_share": M(CVM_Q, False, "largest building's share of the fund's revenue, latest quarter"),
    "n_assets": M(CVM_Q, False, "buildings in the quarterly informe; financial assets for MTG and FOF"),
    "investors": M(BRAPI, False, "totalInvestors"),
    "as_of": M(CVM_Q, False, "end of the latest filed quarter (as reitus: latest fundamentals period), else the "
               "market-data date; periods holds every window"),
    "cri_share": M(CVM_M, False, "(CRI + CRI_CRA) ÷ total assets"),
    "idx_mix": M("-", True, "CRI indexers are not in the CVM files nor in brapi's portfolio: None"),
    "avg_spread": M("-", True, "CRI rates are not in the CVM files nor in brapi's portfolio: None"),
    "cri_ltv": M("-", True, "LTV of the CRIs' collateral is not published in structured data: None"),
    "cri_duration": M("-", True, "CRI maturities are not in the CVM files and brapi's portfolio leaves them blank "
                      "(checked Dec 2026): None"),
}


# ------------------------------------------------------------------ small helpers

def _f(v):
    return brapi_fii._num(v)


def _div(a, b):
    a, b = _f(a), _f(b)
    return a / b if a is not None and b else None


def _median(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _z(v):
    """A blank line of a filed informe is a zero."""
    return 0.0 if v is None else v


def _today() -> date:  # patched in tests
    return date.today()


# ------------------------------------------------------------------ per-quarter results (pure)

def quarter_result(r: dict) -> dict:
    """FFO, AFFO and NOI of one filed quarter (see the module docstring). None when the line they rest on is blank."""
    net, cash = r.get("net_income"), r.get("net_cash")
    fv = _z(r.get("fv_property")) + _z(r.get("fv_securities")) + _z(r.get("fv_liquidity"))
    sale = _z(r.get("sale_revenue")) + _z(r.get("sale_cost"))
    sale_cash = _z(r.get("sale_revenue_cash")) + _z(r.get("sale_cost_cash"))
    rent = r.get("rent")
    has_rent = rent is not None and rent > 0
    return {"net_income": net, "fair_value": fv if net is not None else None,
            "sale_gain": sale if net is not None else None,
            "ffo": net - fv - sale if net is not None else None,
            "affo": cash - sale_cash if cash is not None else None,
            "rent": rent if has_rent else None,
            "noi": rent + _z(r.get("prop_expenses")) + _z(r.get("prop_other")) if has_rent else None}


def distributions(qs: dict, q: str) -> float | None:
    """Distributions declared in quarter q: Rendimentos_Declarados is semester-to-date, so Q2 and Q4 subtract the
    quarter before. None when a needed filing is missing or the difference is negative (not cumulative as filed)."""
    r = qs.get(q)
    if not r or r.get("dist_std") is None:
        return None
    if q[-1] in "13":
        return r["dist_std"]
    prev = qs.get(trim.prev_quarter(q))
    if not prev or prev.get("dist_std") is None:
        return None
    d = r["dist_std"] - prev["dist_std"]
    return d if d >= -1e-6 else None


def quarter_rows(qs: dict, fallback_shares=None, n: int | None = None) -> list[dict]:
    """Filed quarters (net result present), oldest first, with results and per-unit figures."""
    out = []
    for q in sorted(qs):
        r = qs[q]
        if r.get("net_income") is None:
            continue
        res = quarter_result(r)
        shares = r.get("shares") or _f(fallback_shares)
        dist = distributions(qs, q)
        out.append({"quarter": q, "period_end": trim.quarter_end(q), "delivered": r.get("delivered"), **res,
                    "distributions": dist, "shares": shares,
                    "ffo_ps": _div(res["ffo"], shares), "affo_ps": _div(res["affo"], shares),
                    "dist_ps": _div(dist, shares), "payout": _div(dist, res["ffo"]) if (res["ffo"] or 0) > 0 else None})
    return out[-n:] if n else out


def ttm(rows: list[dict], today: date | None = None) -> dict:
    """Sums over the last 4 consecutive filed quarters; None for a sum with any quarter missing."""
    if not rows:
        return {"window": None, "quarters": 0, "stale": None}
    last = rows[-1]["quarter"]
    want = [last]
    for _ in range(3):
        want.append(trim.prev_quarter(want[-1]))
    by_q = {r["quarter"]: r for r in rows}
    win = [by_q.get(q) for q in reversed(want)]
    have = [r for r in win if r]

    def total(k):
        vals = [r.get(k) if r else None for r in win]
        return sum(vals) if all(v is not None for v in vals) else None
    end = date.fromisoformat(trim.quarter_end(last))
    out = {k: total(k) for k in ("ffo", "affo", "noi", "rent", "distributions", "ffo_ps", "affo_ps", "dist_ps",
                                 "net_income")}
    return {**out, "window": [want[-1], last], "quarters": len(have),
            "stale": ((today or _today()) - end).days > STALE_DAYS}


# ------------------------------------------------------------------ one fund (pure)

HOLDING_SHARE = 0.5   # CRI + LCI (or FII units) at or above this share of total assets decide MTG (or FOF)


def refine_class(seg_cls: str, segment_type: str | None, m: dict) -> tuple[str, str]:
    """(class, basis). reitclass lets a named segment win, but brapi files 'Multicategoria' / 'Logística' for many
    paper and fund-of-funds FIIs (KNCR11, KNIP11, MXRF11, HFOF11…). What the fund holds decides first: CRI + LCI
    >= HOLDING_SHARE of total assets -> MTG, FII units >= HOLDING_SHARE -> FOF (monthly informe); without a
    filed balance, type papel / fof wins over a generic segment (DIV / OTH); otherwise the segment class stays."""
    assets = m.get("assets") if m.get("balance_filed") else None
    if assets and assets > 0:
        if (_z(m.get("cri")) + _z(m.get("lci"))) / assets >= HOLDING_SHARE:
            return "MTG", "assets"
        if _z(m.get("fii_units")) / assets >= HOLDING_SHARE:
            return "FOF", "assets"
        return seg_cls, "segment"
    t = reitclass._norm(segment_type)
    if seg_cls in ("DIV", "OTH") and t in ("papel", "fof"):
        return ("MTG" if t == "papel" else "FOF"), "type"
    return seg_cls, "segment"


def metrics(f: dict, qf: dict | None, mf: dict | None, as_of: str | None = None, today: date | None = None) -> dict:
    """Contract row of one FII from its brapi list row `f`, CVM quarterly fund `qf` and monthly balance `mf`;
    `as_of` = date of the market data (row as_of when no quarter is filed; periods.market)."""
    m = mf or {}
    seg_cls = reitclass.classify(f.get("segment"), f.get("segment_type"))
    cls, basis = refine_class(seg_cls, f.get("segment_type"), m)
    price, nav = f.get("price"), f.get("nav_per_share")
    filed = bool(m.get("balance_filed"))
    shares = m.get("shares")
    qrows = quarter_rows((qf or {}).get("q") or {}, shares)
    t = ttm(qrows, today)
    latest = qf["q"][max(qf["q"])] if qf and qf.get("q") else {}
    mcap = price * shares if price is not None and shares else None
    debt = (_z(m.get("property_obligations")) + _z(m.get("securitization"))) if filed else None
    cash = (_z(m.get("cash")) + _z(m.get("gov_bonds")) + _z(m.get("private_bonds"))
            + _z(m.get("fixed_income_funds"))) if filed else None
    ev = mcap + debt - cash if None not in (mcap, debt, cash) else None
    assets = m.get("assets")
    # implied value of the buildings held directly: EV less what earns no rent line (CRI, LCI, FII units, SPE stakes)
    other = (_z(m.get("cri")) + _z(m.get("lci")) + _z(m.get("fii_units")) + _z(m.get("re_companies"))) if filed else None
    direct = _div(m.get("real_estate"), assets) if filed else None
    implied_property = (ev - other if ev is not None and other is not None and direct is not None
                        and direct >= PROPERTY_SHARE and cls not in ("MTG", "FOF") else None)
    noi = t.get("noi")
    vac = latest.get("vacancy")
    area = latest.get("area")
    leased = area * (1 - vac) if area and vac is not None else None
    paper = cls in ("MTG", "FOF")
    ffo_ps = t.get("ffo_ps")
    row = {
        "symbol": f["symbol"], "name": f.get("name"), "cls": cls, "cls_label": reitclass.label(cls, "en"),
        "cls_label_pt": reitclass.label(cls, "pt"), "gics": reitclass.gics(cls), "cls_basis": basis,
        "cls_segment": seg_cls, "currency": "BRL",
        "segment": f.get("segment"), "segment_type": f.get("segment_type"), "cnpj": f.get("cnpj"),
        "price": price, "mcap": mcap, "nav_ps": nav,
        "p_nav": f.get("p_vp") if f.get("p_vp") is not None else _div(price, nav),
        "dy_12m": f.get("dy_12m"), "dist_ps_ttm": t.get("dist_ps"), "ffo_ps_ttm": ffo_ps,
        "affo_ps_ttm": t.get("affo_ps"),
        "p_ffo": price / ffo_ps if price is not None and ffo_ps and ffo_ps > 0 else None,
        "ffo_yield": _div(ffo_ps, price),
        "payout": t["distributions"] / t["ffo"] if t.get("distributions") is not None and (t.get("ffo") or 0) > 0 else None,
        "ev": ev, "debt": debt, "assets": assets, "ltv": _div(debt, assets),
        "noi_ttm": noi,
        "cap_rate": noi / implied_property if noi is not None and implied_property and implied_property > 0 else None,
        "vacancy_phys": vac, "vacancy_fin": None, "delinquency": latest.get("delinquency"),
        "area_m2": area,
        "rent_m2": t["rent"] / 12 / leased if t.get("rent") is not None and leased and leased > 0 else None,
        "top_asset_share": latest.get("top_share"),
        "n_assets": (latest.get("n_financial") if paper else latest.get("n_properties")) if latest else None,
        "investors": f.get("investors"),
        "as_of": trim.quarter_end(t["window"][1]) if t["window"] else as_of,
        "periods": {"market": as_of, "ttm": t["window"], "quarters": t["quarters"], "stale": t["stale"],
                    "latest_quarter": max(qf["q"]) if qf and qf.get("q") else None,
                    "balance": m.get("ref"), "balance_delivered": m.get("delivered"),
                    "quality": latest.get("quality")},
    }
    # mortgage keys on every row (uniform columns), filled for MTG only
    row.update(dict.fromkeys(MTG_KEYS))
    if cls == "MTG":
        row["cri_share"] = _div(m.get("cri"), assets) if filed else None
    return row


def method_for(row: dict) -> dict:
    """METHOD with the periods of this row in the notes."""
    p = row.get("periods") or {}
    win = "–".join(p["ttm"]) if p.get("ttm") else "no filed quarter"
    out = {}
    for k in CONTRACT + (MTG_KEYS if row.get("cls") == "MTG" else ()):
        e = dict(METHOD[k])
        if e["source"] == CVM_Q or k in ("ffo_ps_ttm", "affo_ps_ttm", "p_ffo", "ffo_yield", "payout", "noi_ttm",
                                         "cap_rate", "rent_m2"):
            e["note"] += f" · TTM {win}" + (" (stale)" if p.get("stale") else "")
        if e["source"] == CVM_M or k in ("mcap", "ev", "ltv", "cap_rate", "cri_share"):
            e["note"] += f" · informe {p.get('balance') or '—'}"
        out[k] = e
    return out


# ------------------------------------------------------------------ inputs + universe

def _index(funds: dict) -> tuple[dict, dict]:
    """CVM funds by CNPJ digits and by ticker (from the ISIN; the latest/largest fund wins a shared code)."""
    by_ticker = {}
    for cnpj, f in funds.items():
        t = fii_ticker(f.get("isin"))
        if t:
            by_ticker.setdefault(t, cnpj)
    return funds, by_ticker


def _pick(cnpj: str | None, symbol: str, funds: dict, by_ticker: dict) -> str | None:
    """CNPJ (digits) of the CVM fund matching a brapi row: by CNPJ, else by the ticker derived from the ISIN."""
    d = cvm_funds.digits(cnpj)
    if d and d in funds:
        return d
    c = by_ticker.get(symbol[:4] + "11")
    return c if c in funds else None


def inputs(force: bool = False) -> dict:
    """brapi list + CVM quarterly + CVM monthly, each with provenance; a CVM failure leaves those metrics None."""
    errors, sources = [], {}
    if config.MODE == "fixtures":
        lst = {"fiis": brapi_fii.fixture_list(), "source": fixtures.SOURCE, "ingested_at": None, "stale": False}
    else:
        lst = brapi_fii.fii_list(force)  # TokenMissing / SourceError without a cached copy propagate
    sources["list"] = {"source": lst["source"], "ingested_at": lst["ingested_at"], "stale": lst["stale"]}
    out = {"list": lst["fiis"], "quarterly": {}, "monthly": {}}
    for name, fn in (("quarterly", trim.quarterly), ("monthly", trim.monthly)):
        try:
            r = fn(force)
        except SourceError as e:
            errors.append(f"{name}: {e}")
            continue
        out[name] = r["funds"]
        sources[name] = r["files"]
        errors += [f"{name}: {e}" for e in r["errors"]]
    as_of = (lst.get("ingested_at") or "")[:10] or _today().isoformat()
    stale = lst["stale"] or any(x.get("stale") for k in ("quarterly", "monthly") for x in sources.get(k) or [])
    return {**out, "errors": errors, "sources": sources, "as_of": as_of, "stale": stale,
            "fixture": config.MODE == "fixtures"}


def universe_rows(force: bool = False) -> dict:
    """Contract rows for every FII of the brapi list (memoised on the inputs' stamps)."""
    inp = inputs(force)
    stamp = json.dumps([inp["sources"], inp["as_of"], config.MODE], sort_keys=True, default=str)
    if not force and _memo.get("stamp") == stamp and "inp" in _memo:
        return _memo["data"]
    qfunds, qt = _index(inp["quarterly"])
    mfunds, mt = _index(inp["monthly"])
    rows = []
    for f in inp["list"]:
        if not f.get("symbol"):
            continue
        qc, mc = _pick(f.get("cnpj"), f["symbol"], qfunds, qt), _pick(f.get("cnpj"), f["symbol"], mfunds, mt)
        rows.append(metrics(f, qfunds.get(qc), mfunds.get(mc), inp["as_of"]))
    data = {"rows": rows, "errors": inp["errors"], "sources": inp["sources"], "as_of": inp["as_of"],
            "stale": inp["stale"], "fixture": inp["fixture"],
            "source": fixtures.SOURCE if inp["fixture"] else f"{brapi_fii.SOURCE} + {trim.SOURCE}"}
    _memo.update(stamp=stamp, data=data, inp=inp)
    return data


def _sort(rows: list[dict], sort: str | None) -> list[dict]:
    if not sort:
        return rows
    key = sort.lstrip("-").lower()
    have = sorted((r for r in rows if r.get(key) is not None), key=lambda r: r["symbol"])
    have.sort(key=lambda r: r[key].lower() if isinstance(r[key], str) else r[key], reverse=sort.startswith("-"))
    return have + [r for r in rows if r.get(key) is None]


def screen_rows(rows: list[dict], expr: str, policy: str = "exclude") -> dict:
    """screen.py grammar (as FIIS) over the numeric contract keys (e.g. 'p_nav < 0.9 and dy_12m > 10%')."""
    if policy not in ("exclude", "fail"):
        raise ValueError("policy deve ser exclude ou fail / policy must be exclude or fail")
    p = screen.Parser(screen.tokenize(expr))
    tree = p.parse()
    unknown = screen.names(tree) - set(NUMERIC)
    if unknown:
        raise ValueError(f"métrica desconhecida: {', '.join(sorted(unknown))}. Disponíveis: {', '.join(NUMERIC)} / "
                         f"unknown metric: {', '.join(sorted(unknown))}. Available: {', '.join(NUMERIC)}")
    coverage = [{"criterion": node[4], "available": sum(1 for r in rows if all(r.get(x) is not None for x in screen.names(node))),
                 "total": len(rows)} for node in p.comparisons]
    out, excluded = [], 0
    for r in rows:
        try:
            ok = screen.evaluate(tree, r, policy)
        except screen.Missing:
            if policy == "exclude":
                excluded += 1
                continue
            ok = False
        if ok:
            out.append(r)
    return {"rows": out, "coverage": coverage, "excluded_missing": excluded}


def _meta(u: dict) -> dict:
    return {k: u[k] for k in ("errors", "sources", "as_of", "stale", "fixture", "source")}


def universe(cls: str | None = None, expr: str | None = None, policy: str = "exclude", sort: str | None = "-mcap",
             limit: int = 500, force: bool = False) -> dict:
    u = universe_rows(force)
    rows = u["rows"]
    if cls:
        want = {c.strip().upper() for c in cls.split(",") if c.strip()}
        bad = want - set(reitclass.CLASSES)
        if bad:
            raise ValueError(f"classe desconhecida: {', '.join(sorted(bad))} / unknown class: {', '.join(sorted(bad))}")
        rows = [r for r in rows if r["cls"] in want]
    scr = screen_rows(rows, expr, policy) if expr and expr.strip() else {"rows": rows, "coverage": [], "excluded_missing": 0}
    out = _sort(scr["rows"], sort)
    lim = max(1, min(int(limit), 2000))
    return {"rows": out[:lim], "matches": len(out), "universe": len(rows), "total": len(u["rows"]),
            "coverage": scr["coverage"], "excluded_missing": scr["excluded_missing"], "expr": expr or None,
            "policy": policy, "sort": sort, "cls": cls or None, "keys": list(CONTRACT), "mtg_keys": list(MTG_KEYS),
            "numeric": list(NUMERIC), "method": METHOD, **_meta(u)}


# ------------------------------------------------------------------ classes + sector aggregates

def classes(force: bool = False) -> dict:
    u = universe_rows(force)
    count: dict[str, int] = {}
    pairs: dict[tuple, dict] = {}
    for r in u["rows"]:
        count[r["cls"]] = count.get(r["cls"], 0) + 1
        k = (r.get("segment"), r.get("segment_type"))
        pairs.setdefault(k, {"segment": k[0], "segment_type": k[1], "cls": r["cls"], "n": 0})["n"] += 1
    return {"classes": [{**c, "count": count.get(c["code"], 0)} for c in reitclass.table()],
            "mapping": sorted(pairs.values(), key=lambda p: (-p["n"], p["segment"] or "")), **_meta(u)}


def aggregate(rows: list[dict]) -> dict:
    caps = [r["mcap"] for r in rows if r.get("mcap") is not None]
    return {"count": len(rows), "mcap": sum(caps) if caps else None, "mcap_n": len(caps),
            "median": {k: _median(r.get(k) for r in rows) for k in AGG_KEYS},
            "n": {k: sum(1 for r in rows if r.get(k) is not None) for k in AGG_KEYS}}


def aggregates(rows: list[dict]) -> list[dict]:
    """One line per class with funds, then ALL."""
    out = []
    for code, (pt, en, gics) in reitclass.CLASSES.items():
        sub = [r for r in rows if r["cls"] == code]
        if sub:
            out.append({"cls": code, "pt": pt, "en": en, "gics": gics, **aggregate(sub)})
    out.sort(key=lambda a: -(a["mcap"] or 0))
    return out + [{"cls": "ALL", "pt": "Todos os FIIs", "en": "All FIIs", "gics": "Real Estate", **aggregate(rows)}]


# ------------------------------------------------------------------ monthly history panel (brapi, bounded)

def _chunks(symbols: list[str]) -> list[list[str]]:
    s = sorted(set(symbols))
    return [s[i:i + BATCH] for i in range(0, len(s), BATCH)]


def _chunk_key(chunk: list[str]) -> str:
    return "fiireit:ih:v1:" + hashlib.sha1(",".join(chunk).encode()).hexdigest()[:16]


def parse_history_batch(payload: dict) -> dict[str, list]:
    """/fii/indicators/history with several symbols -> {symbol: [[date, p_vp, dy_12m, nav, price], …]} oldest first."""
    by: dict[str, list] = {}
    for h in (payload or {}).get("history") or []:
        if isinstance(h, dict) and h.get("symbol"):
            by.setdefault(h["symbol"].upper(), []).append(h)
    out = {}
    for sym, items in by.items():
        rows = brapi_fii.parse_indicators_history(items)
        out[sym] = [[r["date"], r["p_vp"], r["dy_12m"], r["nav_per_share"], r["price"]] for r in rows]
    return out


def panel(symbols: list[str], fill: bool = False, force: bool = False) -> dict:
    """Monthly P/NAV, DY 12m, NAV, price of `symbols`. Reads kv batches; with fill, fetches up to FILL_BUDGET missing
    or expired batches (never more), so one request makes at most FILL_BUDGET brapi calls."""
    if config.MODE == "fixtures":
        series = {}
        for s in symbols:
            try:
                rows = brapi_fii.fixture_indicators_history(s)
            except LookupError:
                continue
            series[s] = [[r["date"], r["p_vp"], r["dy_12m"], r["nav_per_share"], r["price"]] for r in rows]
        return {"series": series, "covered": len(series), "total": len(symbols), "pending": 0, "fetched": 0,
                "errors": [], "ingested_at": None, "batch": BATCH, "budget": FILL_BUDGET}
    series, errors, pending, fetched, stamps = {}, [], 0, 0, []
    start = (_today() - timedelta(days=365 * PANEL_YEARS + 31)).isoformat()
    for chunk in _chunks(symbols):
        key = _chunk_key(chunk)
        hit = store.kv_get(key)
        rec = None
        try:
            rec = json.loads(hit) if hit else None
        except ValueError:
            rec = None
        fresh = rec is not None and not force and time.time() - rec.get("epoch", 0) < PANEL_TTL
        if not fresh and fill and fetched < FILL_BUDGET and config.BRAPI_TOKEN:
            def fetch(chunk=chunk):
                from .sources.brapi_pro import _get
                return parse_history_batch(_get("v2/fii/indicators/history",
                                                {"symbols": ",".join(chunk), "startDate": start, "sortOrder": "asc"},
                                                brapi_fii.SOURCE))
            try:
                data, at, _stale = kvcache.cached(key, 0, fetch)
                fetched += 1
                series.update(data)
                stamps.append(at)
                continue
            except (SourceError, LookupError) as e:
                errors.append(str(e))
        if rec is not None:
            series.update(rec.get("data") or {})
            stamps.append(rec.get("ingested_at"))
            kvcache.touch(key)
        else:
            pending += 1
    if fill and not config.BRAPI_TOKEN:
        errors.append(brapi_fii.TOKEN_MISSING)
    stamps = [s for s in stamps if s]
    return {"series": series, "covered": len(series), "total": len(symbols), "pending": pending, "fetched": fetched,
            "errors": errors, "ingested_at": min(stamps) if stamps else None, "batch": BATCH, "budget": FILL_BUDGET}


def class_history(rows: list[dict], series: dict) -> dict:
    """{cls|'ALL': [{date, p_nav, dy_12m, n}]}: monthly medians over the funds with a value that month."""
    cls_of = {r["symbol"]: r["cls"] for r in rows}
    acc: dict[str, dict[str, dict[str, list]]] = {}
    for sym, pts in series.items():
        c = cls_of.get(sym)
        if not c:
            continue
        for d, pvp, dy, _nav, _px in pts:
            for g in (c, "ALL"):
                b = acc.setdefault(g, {}).setdefault(d, {"p_nav": [], "dy_12m": []})
                if pvp is not None:
                    b["p_nav"].append(pvp)
                if dy is not None:
                    b["dy_12m"].append(dy)
    return {g: [{"date": d, "p_nav": _median(b["p_nav"]), "dy_12m": _median(b["dy_12m"]),
                 "n": max(len(b["p_nav"]), len(b["dy_12m"]))} for d, b in sorted(by_d.items())]
            for g, by_d in acc.items()}


def sectors(fill: bool = False, force: bool = False) -> dict:
    u = universe_rows(force)
    p = panel([r["symbol"] for r in u["rows"]], fill, force)
    return {"sectors": aggregates(u["rows"]), "history": class_history(u["rows"], p["series"]),
            "history_coverage": {k: p[k] for k in ("covered", "total", "pending", "fetched", "batch", "budget",
                                                   "ingested_at")},
            "history_errors": p["errors"], "keys": list(AGG_KEYS), **_meta(u)}


# ------------------------------------------------------------------ NTN-B spread

def bench_index(titles: dict) -> list[tuple]:
    """[(title, sorted dates)] of the NTN-B (juros semestrais); NTN-B Principal only when no NTN-B is in the file."""
    for kinds in (("NTN-B",), ("NTN-B-P",)):
        idx = [(t, sorted(t["rows"])) for t in titles.values() if t.get("kind") in kinds]
        if idx:
            return idx
    return []


def real_yield(idx: list[tuple], day: str, max_age: int = 7) -> dict | None:
    """Buy rate (% p.a., IPCA+) of the live title closest to BENCH_TENOR years, last quote within max_age days."""
    lo = (date.fromisoformat(day) - timedelta(days=max_age)).isoformat()
    best = None
    for t, dates in idx:
        if t["maturity"] <= day:
            continue
        i = bisect_right(dates, day) - 1
        if i < 0 or dates[i] < lo:
            continue
        rate = t["rows"][dates[i]][0]
        if rate is None:
            continue
        tenor = (date.fromisoformat(t["maturity"]) - date.fromisoformat(dates[i])).days / 365.25
        cand = {"date": dates[i], "rate": rate / 100, "name": t["name"], "maturity": t["maturity"], "tenor": tenor}
        if best is None or (cand["date"], -abs(tenor - BENCH_TENOR)) > (best["date"], -abs(best["tenor"] - BENCH_TENOR)):
            best = cand
    return best


def _month_end(d: str) -> str:
    y, m = int(d[:4]), int(d[5:7])
    end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return min(end, _today()).isoformat()


def spread_view(rows: list[dict], hist: dict, titles: dict) -> dict:
    """Current median DY 12m (all and per class) − NTN-B real yield, and the monthly history."""
    idx = bench_index(titles)
    now = real_yield(idx, _today().isoformat())
    by_cls: dict[str, list] = {}
    for r in rows:
        by_cls.setdefault(r["cls"], []).append(r.get("dy_12m"))
    by_cls["ALL"] = [r.get("dy_12m") for r in rows]
    current = []
    for c, ys in by_cls.items():
        med = _median(ys)
        current.append({"cls": c, "dy_12m": med, "n": sum(1 for y in ys if y is not None),
                        "spread": med - now["rate"] if med is not None and now else None})
    current.sort(key=lambda x: (x["cls"] != "ALL", -(x["n"])))
    history = {}
    for g, pts in hist.items():
        out = []
        for p in pts:
            b = real_yield(idx, _month_end(p["date"]))
            out.append({"date": p["date"], "dy_12m": p["dy_12m"], "n": p["n"], "ntnb": b["rate"] if b else None,
                        "ntnb_title": b["name"] + " " + b["maturity"][:4] if b else None,
                        "spread": p["dy_12m"] - b["rate"] if b and p["dy_12m"] is not None else None})
        history[g] = out
    return {"benchmark": now, "benchmark_rule": f"NTN-B (Tesouro IPCA+ com Juros Semestrais) closest to {BENCH_TENOR:g} "
                                                f"years, buy rate; month-end quote for the history",
            "current": current, "history": history}


def spread(fill: bool = False, force: bool = False) -> dict:
    from .sources import tesouro_transparente as td
    u = universe_rows(force)
    p = panel([r["symbol"] for r in u["rows"]], fill, force)
    errors = list(u["errors"])
    try:
        t = td.titles()
        titles, tmeta = t["titles"], t["meta"]
    except SourceError as e:
        titles, tmeta = {}, {"source": td.SOURCE, "error": str(e)}
        errors.append(f"NTN-B: {e}")
    out = spread_view(u["rows"], class_history(u["rows"], p["series"]), titles)
    return {**out, "history_coverage": {k: p[k] for k in ("covered", "total", "pending", "fetched", "ingested_at")},
            "history_errors": p["errors"], "benchmark_source": tmeta, **_meta(u), "errors": errors,
            "note": "FII yields are tax-exempt for individuals, the NTN-B is not: gross spread"}


# ------------------------------------------------------------------ profile + adapters

def _check(symbol: str) -> str:
    symbol = (symbol or "").upper()
    if not fii_symbol(symbol):
        raise ValueError(f"{symbol} não parece um ticker de FII (ex.: HGLG11) / {symbol} does not look like a FII ticker (e.g. HGLG11)")
    return symbol


def fii_symbol(s: str) -> bool:
    return bool(re.match(r"^[A-Z]{4}1[1-5][A-Z]?$", s or ""))


def profile(symbol: str, force: bool = False, n_peers: int = 15) -> dict:
    """Full profile: contract metrics + method, quarterly FFO history (8 quarters), class peers with the same metrics."""
    symbol = _check(symbol)
    u = universe_rows(force)
    row = next((r for r in u["rows"] if r["symbol"] == symbol), None)
    if row is None:
        raise LookupError(f"{symbol}: FII fora da lista da brapi / {symbol}: FII not in brapi's list")
    inp = _memo["inp"]  # the inputs universe_rows just used
    qfunds, qt = _index(inp["quarterly"])
    mfunds, mt = _index(inp["monthly"])
    qc = _pick(row.get("cnpj"), symbol, qfunds, qt)
    qf, mf = qfunds.get(qc), mfunds.get(_pick(row.get("cnpj"), symbol, mfunds, mt))
    hist = quarter_rows((qf or {}).get("q") or {}, (mf or {}).get("shares"), 8)
    peers = [r for r in u["rows"] if r["cls"] == row["cls"] and r["symbol"] != symbol]
    peers = _sort(peers, "-mcap")
    keys = [k for k in CONTRACT + (MTG_KEYS if row["cls"] == "MTG" else ()) if k not in TEXT_KEYS]
    med = {k: _median(r.get(k) for r in peers) for k in keys}
    return {"symbol": symbol, "metrics": row, "method": method_for(row), "ffo_history": hist,
            "cvm": {"cnpj": cvm_funds.fmt_cnpj(qc) if qc else None, "name": (qf or {}).get("name"), "segment_cvm": (qf or {}).get("segment")},
            "peers": {"cls": row["cls"], "count": len(peers), "rows": peers[:n_peers], "median": med},
            **_meta(u)}


def fields_for(symbol: str) -> dict:
    """Contract keys of one FII (for gfields / screen / comps), from the cached universe; {} when unknown."""
    symbol = (symbol or "").upper()
    row = next((r for r in universe_rows()["rows"] if r["symbol"] == symbol), None)
    if not row:
        return {}
    return {k: row.get(k) for k in CONTRACT + (MTG_KEYS if row["cls"] == "MTG" else ())}


def series_for(symbol: str, key: str) -> list[dict]:
    """Monthly [{date, value}] of p_nav, dy_12m, nav_ps or price (brapi /fii/indicators/history, cached 12 h)."""
    symbol = _check(symbol)
    if key not in SERIES_KEYS:
        raise ValueError(f"série desconhecida: {key}. Disponíveis: {', '.join(SERIES_KEYS)} / unknown series: {key}")
    field = SERIES_KEYS[key]
    if config.MODE == "fixtures" or symbol in {r[0] for r in brapi_fii._FIX}:
        rows = brapi_fii.fixture_indicators_history(symbol)
    else:
        rows = brapi_fii.indicators_history(symbol)["rows"]
    return [{"date": r["date"], "value": r[field]} for r in rows if r.get(field) is not None]


# ------------------------------------------------------------------ routes

def _force(q) -> bool:
    return q.get("refresh") == "1"


def h_classes(q):
    return classes(_force(q))


def h_universe(q):
    return universe(q.get("cls"), q.get("expr"), q.get("policy") or "exclude", q.get("sort") or "-mcap",
                    int(q.get("limit") or 500), _force(q))


def h_sectors(q):
    return sectors(q.get("fill") == "1", _force(q))


def h_spread(q):
    return spread(q.get("fill") == "1", _force(q))


def h_profile(q, symbol):
    return profile(symbol, _force(q))


ROUTES_GET = [
    (r"^/api/fiireit/classes$", h_classes),
    (r"^/api/fiireit/universe$", h_universe),
    (r"^/api/fiireit/sectors$", h_sectors),
    (r"^/api/fiireit/spread$", h_spread),
    (r"^/api/fiireit/([A-Za-z]{4}\d{2}[A-Za-z]?)$", h_profile),
]
