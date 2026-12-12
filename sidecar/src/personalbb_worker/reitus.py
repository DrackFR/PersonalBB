"""US listed REITs with the same metric contract as the Brazilian FIIs (fiireit.py), so both sit in one table.

Universe: the US equity and mortgage REITs of US_REITS (a static, documented list with their GICS sub-industry) plus
the S&P 500 members Wikipedia puts in a REIT sub-industry (which override the static entry). Class = reitclass.

Two layers, so that a GET never makes hundreds of SEC calls:

  quotes        ONE TradingView screener request for the whole list (price, market cap, dividend yield, P/B, total
                debt, total assets, EV). Cached QUOTE_TTL; every row has these at once.
  fundamentals  one SEC companyfacts request PER COMPANY (FFO, dividends per share, NOI, book value, debt…), exact
                trailing twelve months from the year-to-date facts. Computed lazily: a universe request fills at most
                `budget` companies (default BUDGET, largest first, the rest reported as `pending`), a company view
                computes its own. Stored per ticker in kv `reitus:sec:<SYM>` for FUND_TTL.

SEC XBRL frames are not used on purpose: they give only ~91-day and ~365-day facts, while a 10-Q reports depreciation
(the largest FFO term) year to date, and covering the concepts and periods would take ~60 all-filer downloads.

FFO here is NAREIT-like and approximate: net income available to common + depreciation & amortisation - gains on
property sales + impairments. Companies publish their own FFO and AFFO in 8-K releases (not in XBRL); AFFO, occupancy,
area, rent per area and number of holders stay None. NAV per share is BOOK equity per share, so p_nav is price to
book. Mortgage REITs get no FFO / NOI / cap rate. Missing is None, never 0. See docs/reitus.md.
"""
from __future__ import annotations

import importlib
import json
import statistics
import time
from datetime import date, timedelta

from . import config, reitclass, store
from .net import SourceError, now_iso
from .sources import edgar
from .sources import tradingview_scanner as tvs

QUOTE_TTL = 3600
FUND_TTL = 7 * 86400
ERROR_TTL = 3600
GICS_TTL = 7 * 86400
BUDGET = 8
MAX_BUDGET = 25
QUOTE_KEY = "reitus:quotes"

LABEL_TV = "TradingView Screener"
LABEL_SEC = "SEC XBRL (10-K/10-Q)"

# Contract (shared with fiireit.py): every row carries all of these keys.
KEYS = ("symbol", "name", "cls", "cls_label", "currency", "price", "mcap", "nav_ps", "p_nav", "dy_12m",
        "dist_ps_ttm", "ffo_ps_ttm", "affo_ps_ttm", "p_ffo", "ffo_yield", "payout", "ev", "debt", "assets", "ltv",
        "noi_ttm", "cap_rate", "vacancy_phys", "vacancy_fin", "delinquency", "area_m2", "rent_m2",
        "top_asset_share", "n_assets", "investors", "as_of")
MEDIAN_KEYS = ("p_nav", "dy_12m", "p_ffo", "ffo_yield", "ltv", "cap_rate", "vacancy_phys")
GAP_KEYS = ("p_nav", "dy_12m", "p_ffo", "cap_rate", "ltv")


def _group(sub: str, tickers: str) -> dict[str, str]:
    return {t: sub for t in tickers.split()}


# GICS sub-industry of the larger US-listed REITs (static, hand-kept; S&P 500 members are refreshed from Wikipedia).
# A ticker the screener no longer lists (acquired, renamed) simply drops out.
US_REITS: dict[str, str] = {
    **_group("Industrial REITs", "PLD REXR FR EGP STAG TRNO LINE COLD LXP ILPT"),
    **_group("Office REITs", "BXP ARE VNO SLG KRC DEI CUZ HIW PDM JBGS BDN HPP DEA CDP PSTL OPI"),
    **_group("Retail REITs", "O SPG KIM REG FRT BRX KRG NNN ADC MAC PECO SKT AKR UE IVT NTST EPRT FCPT GTY CURB BFS "
                             "CBL ALX SITC PINE WHLR"),
    **_group("Residential REITs", "AVB EQR VMRK ESS MAA UDR CPT INVH AMH SUI ELS IRT NXRT CSR AIV UMH BRT"),
    **_group("Hotel & Resort REITs", "HST RHP APLE PK DRH SHO PEB XHR RLJ INN CLDT"),
    **_group("Health Care REITs", "WELL VTR DOC OHI AHR SBRA CTRE NHI LTC HR MPW MPT DHC GMRE CHCT UHT SMA"),
    **_group("Data Center REITs", "EQIX DLR"),
    **_group("Self-Storage REITs", "PSA EXR CUBE NSA SELF"),
    **_group("Telecom Tower REITs", "AMT CCI SBAC"),
    **_group("Timber REITs", "WY RYN PCH"),
    **_group("Mortgage REITs", "NLY AGNC STWD BXMT RITM ABR ARR ORC MFA CIM PMT IVR DX LADR KREF TRTX FBRT ACRE EFC "
                               "RWT ADAM RC ARI SEVN GPMT MITT CHMI ACR BRSP CMTG NREF AOMR TWO REFI"),
    **_group("Diversified REITs", "WPC BNL GNL AAT CTO ALEX OLP GOOD SVC ESRT NXDT"),
    **_group("Other Specialized REITs", "VICI GLPI IRM LAMR EPR IIPR FPI LAND OUT SAFE NLCP"),
}


def class_of(sub: str | None) -> str:
    return reitclass.classify(sub)


# ------------------------------------------------------------------ universe and quotes

def _gics_reits() -> dict[str, str]:
    """{ticker: sub} of the S&P 500 REIT members (Wikipedia, cached); {} when it cannot be read."""
    if config.MODE == "fixtures":
        return {}
    try:
        hit = json.loads(store.kv_get("reitus:gics") or "null")
    except ValueError:
        hit = None
    if hit and time.time() - hit["epoch"] < GICS_TTL:
        return hit["map"]
    from .sources import wikipedia_gics
    try:
        m = {s: v["sub"] for s, v in wikipedia_gics.fetch().items() if "REIT" in (v.get("sub") or "")}
    except SourceError:
        return (hit or {}).get("map") or {}
    store.kv_set("reitus:gics", json.dumps({"epoch": time.time(), "map": m}))
    return m


def universe_map() -> dict[str, str]:
    return {**US_REITS, **_gics_reits()}


TV_COLUMNS = ["name", "description", "close", "currency", "market_cap_basic", "dividends_yield_current",
              "dps_common_stock_prim_issue_ttm", "price_book_fq", "total_debt_fq", "total_assets_fq",
              "enterprise_value_current", "industry", "exchange"]


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def parse_quote(r: dict) -> dict:
    """One screener row -> flat quote (percent yield -> fraction)."""
    y = _num(r.get("dividends_yield_current"))
    return {"symbol": (r.get("name") or "").upper(), "name": r.get("description"), "currency": r.get("currency"),
            "price": _num(r.get("close")), "mcap": _num(r.get("market_cap_basic")),
            "dy": y / 100 if y is not None else None, "dps": _num(r.get("dps_common_stock_prim_issue_ttm")),
            "pb": _num(r.get("price_book_fq")), "debt": _num(r.get("total_debt_fq")),
            "assets": _num(r.get("total_assets_fq")), "ev": _num(r.get("enterprise_value_current")),
            "industry": r.get("industry"), "exchange": r.get("exchange")}


def _scan(symbols: list[str]) -> list[dict]:
    _, rows = tvs.scan("america", TV_COLUMNS, [{"left": "name", "operation": "in_range", "right": symbols}],
                       limit=len(symbols) + 50, usd=False)
    out: dict[str, dict] = {}
    for q in (parse_quote(r) for r in rows):
        # the screener also lists OTC twins of a ticker: keep the exchange listing
        if q["symbol"] and (q["symbol"] not in out or out[q["symbol"]]["exchange"] == "OTC"):
            out[q["symbol"]] = q
    return list(out.values())


def quotes(force: bool = False) -> dict:
    """{"quotes": {sym: quote}, "fetched_at", "stale"}: the whole universe in one request."""
    if config.MODE == "fixtures":
        return {"quotes": {q["symbol"]: q for q in fixture_quotes()}, "fetched_at": FIXTURE_STAMP, "stale": False}
    try:
        hit = json.loads(store.kv_get(QUOTE_KEY) or "null")
    except ValueError:
        hit = None
    if hit and not force and time.time() - hit["epoch"] < QUOTE_TTL:
        return {"quotes": hit["quotes"], "fetched_at": hit["fetched_at"], "stale": False}
    try:
        rows = _scan(sorted(universe_map()))
        if not rows:
            raise SourceError(tvs.SOURCE, "nenhum REIT devolvido / no REIT returned")
    except SourceError:
        if not hit:
            raise
        return {"quotes": hit["quotes"], "fetched_at": hit["fetched_at"], "stale": True}
    rec = {"epoch": time.time(), "fetched_at": now_iso(), "quotes": {q["symbol"]: q for q in rows}}
    store.kv_set(QUOTE_KEY, json.dumps(rec))
    return {"quotes": rec["quotes"], "fetched_at": rec["fetched_at"], "stale": False}


# ------------------------------------------------------------------ XBRL

FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A", "10-KT", "10-QT", "20-F", "40-F")

NET_INCOME = ("NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLoss")
DEPRECIATION = ("DepreciationAndAmortization", "DepreciationDepletionAndAmortization",
                "DepreciationAmortizationAndAccretionNet", "Depreciation")
GAINS = ("GainLossOnSaleOfProperties", "GainsLossesOnSalesOfInvestmentRealEstate",
         "GainLossOnDispositionOfRealEstate", "GainLossOnDispositionOfAssets1", "GainLossOnSaleOfPropertyPlantEquipment")
IMPAIRMENT = ("ImpairmentOfRealEstate", "AssetImpairmentCharges")
DPS = ("CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid")
RENT = ("OperatingLeaseLeaseIncome", "OperatingLeasesIncomeStatementLeaseRevenue", "Revenues")
OPEX = ("DirectCostsOfLeasedAndRentedPropertyOrEquipment",)
DILUTED = ("WeightedAverageNumberOfDilutedSharesOutstanding",)
EQUITY = ("StockholdersEquity",)
ASSETS = ("Assets",)
CASH = ("CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents")
DEBT_TOTAL = ("DebtLongtermAndShorttermCombinedAmount", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
              "LongTermDebt")
# when no total is tagged: the first group with any value at the latest date is summed
DEBT_PARTS = (("UnsecuredDebt", "SecuredDebt"), ("NotesPayable", "LineOfCredit"),
              ("LongTermDebtNoncurrent", "LongTermDebtCurrent"))
REPO = ("SecuritiesSoldUnderAgreementsToRepurchase",)


def _facts(gaap: dict, concept: str, unit: str) -> list[dict]:
    return [f for f in ((gaap.get(concept) or {}).get("units") or {}).get(unit) or []
            if f.get("form") in FORMS and f.get("end") and _num(f.get("val")) is not None]


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def _durations(gaap: dict, concepts: tuple, unit: str) -> tuple[dict[tuple[str, str], float], str | None]:
    """{(start, end): value} merged over the concepts (for one period the first concept in order wins, and within a
    concept the latest filing), and the concept of the newest period."""
    out: dict[tuple[str, str], float] = {}
    newest: tuple[str, str] | None = None
    for c in concepts:
        best: dict[tuple[str, str], tuple[str, float]] = {}
        for f in _facts(gaap, c, unit):
            if not f.get("start"):
                continue
            k = (f["start"], f["end"])
            if k not in best or (f.get("filed") or "") >= best[k][0]:
                best[k] = (f.get("filed") or "", float(f["val"]))
        for k, (_, v) in best.items():
            if k not in out:
                out[k] = v
                if newest is None or k[1] > newest[0]:
                    newest = (k[1], c)
    return out, newest[1] if newest else None


def _days(k: tuple[str, str]) -> int:
    return (_d(k[1]) - _d(k[0])).days


def ttm(periods: dict[tuple[str, str], float]) -> tuple[float | None, str | None, str | None]:
    """(value, end, basis) of the trailing twelve months of an additive flow. basis: "ytd" = last fiscal year + this
    year's year-to-date - last year's same year-to-date; "fy" = the last fiscal year; "4q" = four quarters."""
    if not periods:
        return None, None, None
    annual = [k for k in periods if 350 <= _days(k) <= 380]
    if annual:
        fy = max(annual, key=lambda k: k[1])
        end_fy = _d(fy[1])
        ytd = [k for k in periods if abs((_d(k[0]) - end_fy).days - 1) <= 7 and _d(k[1]) > end_fy and _days(k) <= 290]
        if not ytd:
            if any(_d(k[1]) > end_fy + timedelta(days=100) for k in periods):  # newer data that is not year to date
                q = _four_quarters(periods)
                if q[0] is not None:
                    return q
            return periods[fy], fy[1], "fy"
        cur = max(ytd, key=lambda k: k[1])
        target = _d(cur[1]) - timedelta(days=365)
        prior = [k for k in periods if abs((_d(k[0]) - _d(fy[0])).days) <= 7 and abs((_d(k[1]) - target).days) <= 10]
        if prior:
            return periods[fy] + periods[cur] - periods[prior[0]], cur[1], "ytd"
    q = _four_quarters(periods)
    if q[0] is not None:
        return q
    if annual:
        fy = max(annual, key=lambda k: k[1])
        return periods[fy], fy[1], "fy"
    return None, None, None


def _four_quarters(periods: dict) -> tuple[float | None, str | None, str | None]:
    qs = sorted((k for k in periods if 80 <= _days(k) <= 100), key=lambda k: k[1], reverse=True)
    if len(qs) < 4:
        return None, None, None
    chain = [qs[0]]
    for k in qs[1:]:
        if abs((_d(chain[-1][0]) - _d(k[1])).days - 1) <= 7:
            chain.append(k)
        if len(chain) == 4:
            return sum(periods[k] for k in chain), chain[0][1], "4q"
    return None, None, None


def _instants(gaap: dict, concept: str, unit: str = "USD") -> dict[str, float]:
    best: dict[str, tuple[str, float]] = {}
    for f in _facts(gaap, concept, unit):
        if f.get("start"):
            continue
        if f["end"] not in best or (f.get("filed") or "") >= best[f["end"]][0]:
            best[f["end"]] = (f.get("filed") or "", float(f["val"]))
    return {end: v for end, (_, v) in best.items()}


def _latest(gaap: dict, concepts: tuple, unit: str = "USD", since: str | None = None) -> tuple[float | None, str | None]:
    """(value, end) of the newest instant over the concepts; at the same date the first concept wins."""
    best: tuple[str, float] | None = None
    for c in concepts:
        got = _instants(gaap, c, unit)
        if not got:
            continue
        end = max(got)
        if best is None or end > best[0]:
            best = (end, got[end])
    if best is None or (since and best[0] < since):
        return None, None
    return best[1], best[0]


def _debt(gaap: dict, since: str | None, mortgage: bool) -> tuple[float | None, str | None, str | None]:
    """(debt, end, how). A total concept at the latest balance date; else the sum of the first tagged component pair.
    Mortgage REITs also owe repurchase agreements, added on top."""
    total, end = _latest(gaap, DEBT_TOTAL, since=since)
    how = "total" if total is not None else None
    if total is None:
        for group in DEBT_PARTS:
            vals = [_latest(gaap, (c,), since=since) for c in group]
            vals = [v for v in vals if v[0] is not None]
            if vals:
                end = max(v[1] for v in vals)
                total, how = sum(v[0] for v in vals if v[1] == end), "+".join(group)
                break
    if mortgage:
        repo, repo_end = _latest(gaap, REPO, since=since)
        if repo is not None:
            total, end, how = (total or 0) + repo, max(end or repo_end, repo_end), f"{how or ''}+repo".lstrip("+")
    return total, end, how


def fundamentals(facts: dict, mortgage: bool = False) -> dict:
    """The accounting inputs of one company from its companyfacts JSON (pure)."""
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    dei = (facts.get("facts") or {}).get("dei") or {}
    out: dict = {"concepts": {}}

    def flow(key, concepts, unit="USD"):
        periods, concept = _durations(gaap, concepts, unit)
        value, end, basis = ttm(periods)
        out[key] = value
        if value is not None:
            out["concepts"][key] = {"concept": concept, "end": end, "basis": basis}
        return value, end

    ni, ni_end = flow("net_income", NET_INCOME)
    da, da_end = flow("da", DEPRECIATION)
    gains, gains_end = flow("gains", GAINS)
    imp, imp_end = flow("impairment", IMPAIRMENT)
    flow("dps", DPS, "USD/shares")
    rent, rent_end = flow("rent", RENT)
    opex, opex_end = flow("opex", OPEX)
    end = max((e for e in (ni_end, da_end) if e), default=None)
    out["period_end"] = end
    # a term whose last report is much older than the income statement is an abandoned tag, not a current value
    old = (_d(end) - timedelta(days=400)).isoformat() if end else None
    for key, e in (("da", da_end), ("gains", gains_end), ("impairment", imp_end), ("rent", rent_end), ("opex", opex_end)):
        if old and e and e < old:
            out[key] = None
            out["concepts"].pop(key, None)
    ffo = None
    if not mortgage and out["net_income"] is not None and out["da"] is not None:
        ffo = out["net_income"] + out["da"] - (out["gains"] or 0) + (out["impairment"] or 0)
    out["ffo"] = ffo
    out["noi"] = out["rent"] - out["opex"] if not mortgage and out["rent"] is not None and out["opex"] is not None else None

    since = (_d(end) - timedelta(days=200)).isoformat() if end else None
    out["equity"], out["balance_end"] = _latest(gaap, EQUITY, since=since)
    out["assets"], _ = _latest(gaap, ASSETS, since=since)
    out["cash"], _ = _latest(gaap, CASH, since=since)
    out["debt"], _, out["debt_how"] = _debt(gaap, since, mortgage)

    diluted, _ = _durations(gaap, DILUTED, "shares")
    short = sorted((k for k in diluted if _days(k) <= 100), key=lambda k: k[1])
    any_ = sorted(diluted, key=lambda k: (k[1], -_days(k)))
    out["diluted_shares"] = diluted[short[-1]] if short and short[-1][1] >= (since or "") else (diluted[any_[-1]] if any_ else None)
    shares, _ = _latest(dei, ("EntityCommonStockSharesOutstanding",), "shares", since=since)
    if shares is None:
        shares, _ = _latest(gaap, ("CommonStockSharesOutstanding",), "shares", since=since)
    out["shares"] = shares if shares is not None else out["diluted_shares"]
    return out


# ------------------------------------------------------------------ one company

def _fund_key(symbol: str) -> str:
    return f"reitus:sec:{symbol}"


def stored(symbol: str) -> dict | None:
    """The stored fundamentals record of a ticker while it is current (a failure is kept ERROR_TTL)."""
    try:
        rec = json.loads(store.kv_get(_fund_key(symbol)) or "null")
    except ValueError:
        return None
    if not rec:
        return None
    return rec if time.time() - rec["epoch"] < (ERROR_TTL if rec.get("error") else FUND_TTL) else None


def compute(symbol: str, cls: str, force: bool = False) -> dict:
    """{"fund": …, "at"} or {"error": …}: one companyfacts read, stored."""
    if config.MODE == "fixtures":
        facts = fixture_facts(symbol)
        if facts is None:
            return {"error": "modo fixtures: sem dados SEC deste REIT / fixtures mode: no SEC data for this REIT"}
        return {"fund": fundamentals(facts, cls == "MTG"), "at": FIXTURE_STAMP}
    old = None if force else stored(symbol)
    if old:
        return old
    try:
        edgar._headers()
    except SourceError as e:
        return {"error": str(e)}  # not stored: setting the SEC contact fixes it at once
    try:
        sec = edgar.lookup(symbol)
        if not sec:
            raise LookupError("sem CIK na SEC / no CIK at the SEC")
        facts, meta = edgar.companyfacts(sec["cik"])
        rec = {"fund": fundamentals(facts, cls == "MTG"), "cik": sec["cik"], "at": meta.get("fetched_at"), "epoch": time.time()}
    except (SourceError, LookupError, ValueError, KeyError) as e:
        rec = {"error": str(e), "epoch": time.time()}
    store.kv_set(_fund_key(symbol), json.dumps(rec))
    return rec


def row(symbol: str, sub: str | None, q: dict | None, sec: dict | None, quote_at: str | None) -> dict:
    """Merge a quote and the SEC fundamentals into the shared contract (pure)."""
    q = q or {}
    cls = class_of(sub)
    out = {k: None for k in KEYS}
    out.update(symbol=symbol, name=q.get("name"), cls=cls, cls_label=reitclass.label(cls, "en"),
               currency=q.get("currency") or "USD", price=q.get("price"), mcap=q.get("mcap"))
    method: dict[str, dict] = {}
    qdate = (quote_at or "")[:10] or None

    def put(key, value, source, approx=False, note=None):
        if value is None:
            return
        out[key] = value
        method[key] = {"source": source, "approx": approx, "note": note}

    tv = f"{LABEL_TV} {qdate or ''}".strip()
    for key in ("price", "mcap"):
        put(key, out[key], tv)
    f = (sec or {}).get("fund") or {}
    price, mcap = out["price"], out["mcap"]
    end = f.get("period_end")
    sl = f"{LABEL_SEC} · {end}" if end else LABEL_SEC

    mortgage = cls == "MTG"
    # balance sheet: the filing first, the screener as fallback
    debt = f.get("debt")
    put("debt", debt, sl, True, f"dívida: {f.get('debt_how')} / debt: {f.get('debt_how')}")
    if debt is None:
        put("debt", q.get("debt"), tv, True, "dívida total do screener / screener total debt")
    put("assets", f.get("assets"), sl)
    if out["assets"] is None:
        put("assets", q.get("assets"), tv, True)
    if out["debt"] is not None and out["assets"]:
        put("ltv", out["debt"] / out["assets"], "computed", True, "dívida ÷ ativo contábil / debt ÷ book assets")
    if mcap is not None and out["debt"] is not None and f.get("cash") is not None:
        put("ev", mcap + out["debt"] - f["cash"], "computed", True, "valor de mercado + dívida − caixa (sem preferenciais) / market cap + debt − cash (no preferred)")
    else:
        put("ev", q.get("ev"), tv, True)

    equity, shares = f.get("equity"), f.get("shares")
    if equity is not None and equity > 0 and shares:
        put("nav_ps", equity / shares, sl, True, "patrimônio CONTÁBIL por ação, não NAV a mercado / BOOK equity per share, not market NAV")
        if price is not None:
            put("p_nav", price / out["nav_ps"], "computed", True, "preço ÷ valor contábil (P/VPA) / price ÷ book (P/B)")
    elif q.get("pb") is not None and q["pb"] > 0:
        put("p_nav", q["pb"], tv, True, "P/VPA contábil do screener / screener price to book")
        if price is not None:
            put("nav_ps", price / q["pb"], tv, True, "preço ÷ P/VPA contábil / price ÷ price-to-book")

    dps = f.get("dps")
    if dps is not None:
        put("dist_ps_ttm", dps, sl, False, "dividendos por ação declarados em 12 meses / dividends per share declared over 12 months")
        if price:
            put("dy_12m", dps / price, "computed", True, "dividendos 12m ÷ preço / 12m dividends ÷ price")
    else:
        put("dist_ps_ttm", q.get("dps"), tv, True)
    if out["dy_12m"] is None:
        put("dy_12m", q.get("dy"), tv, True, "dividend yield do screener / screener dividend yield")

    ffo, diluted = f.get("ffo"), f.get("diluted_shares")
    if ffo is not None and diluted:
        parts = [n for n, k in (("ganhos com venda", "gains"), ("impairment", "impairment")) if f.get(k) is None]
        note = ("lucro + D&A − ganhos com venda + impairments (tipo NAREIT, aproximado; a empresa publica o próprio FFO no 8-K) / "
                "net income + D&A − sale gains + impairments (NAREIT-like, approximate; the company publishes its own FFO in an 8-K)")
        if parts:
            note += f" · sem tag XBRL de {', '.join(parts)} / no XBRL tag for some of these terms"
        put("ffo_ps_ttm", ffo / diluted, sl, True, note)
        if price and out["ffo_ps_ttm"] > 0:
            put("p_ffo", price / out["ffo_ps_ttm"], "computed", True)
            put("ffo_yield", out["ffo_ps_ttm"] / price, "computed", True)
        if out["dist_ps_ttm"] is not None and out["ffo_ps_ttm"] > 0:
            put("payout", out["dist_ps_ttm"] / out["ffo_ps_ttm"], "computed", True, "dividendos ÷ FFO / dividends ÷ FFO")

    if f.get("noi") is not None and not mortgage:
        put("noi_ttm", f["noi"], sl, True, "receita de aluguéis − custo direto dos imóveis / rental revenue − direct property costs")
        if out["ev"] and out["ev"] > 0:
            put("cap_rate", out["noi_ttm"] / out["ev"], "computed", True, "NOI 12m ÷ EV (cap rate implícito) / 12m NOI ÷ EV (implied cap rate)")

    out["as_of"] = end or qdate
    # the same extras fiireit rows carry
    return {**out, "cls_label_pt": reitclass.label(cls, "pt"), "gics": sub or reitclass.gics(cls), "method": method}


# ------------------------------------------------------------------ universe / sectors / compare

def _budget(value) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return BUDGET
    return max(0, min(n, MAX_BUDGET))


def universe(cls: str | None = None, budget: int = BUDGET, force: bool = False) -> dict:
    """Every REIT of the list the screener quotes, largest first. Fills up to `budget` missing SEC records."""
    subs = universe_map()
    got = quotes(force)
    qs = got["quotes"]
    syms = [s for s in subs if s in qs]
    if cls:
        cls = cls.upper()
        if cls not in reitclass.CLASSES:
            raise ValueError(f"classe desconhecida: {cls} / unknown class: {cls}")
        syms = [s for s in syms if class_of(subs[s]) == cls]
    syms.sort(key=lambda s: -(qs[s].get("mcap") or 0))
    records = {s: (compute(s, class_of(subs[s])) if config.MODE == "fixtures" else stored(s)) for s in syms}
    errors: list[str] = []
    todo = [s for s in syms if not records[s]]
    if config.MODE != "fixtures" and budget and todo:
        try:
            edgar._headers()  # without the SEC contact nothing can be read: say it once
        except SourceError as e:
            errors.append(str(e))
        else:
            for s in todo[:budget]:
                records[s] = compute(s, class_of(subs[s]))
                if records[s].get("error"):
                    errors.append(f"{s}: {records[s]['error']}")
    rows = [row(s, subs[s], qs[s], records[s], got["fetched_at"]) for s in syms]
    pending = sum(1 for s in syms if not records[s])
    return {"rows": rows, "n": len(rows), "computed": sum(1 for s in syms if records[s] and records[s].get("fund")),
            "pending": pending, "failed": sum(1 for s in syms if records[s] and records[s].get("error")),
            "cls": cls, "errors": errors[:10], "source": f"{LABEL_TV} · {LABEL_SEC}", "fetched_at": got["fetched_at"],
            "stale": got["stale"], "fixture": config.MODE == "fixtures", "keys": list(KEYS),
            "note": ["FFO, NOI e cap rate vêm da XBRL da SEC, calculados aos poucos: 'pending' é quantas empresas ainda faltam.",
                     "FFO, NOI and cap rate come from SEC XBRL, filled a few at a time: 'pending' is how many are still missing."]}


def _median(rows: list[dict], key: str):
    xs = [r[key] for r in rows if r.get(key) is not None]
    return statistics.median(xs) if xs else None


def _aggregate(rows: list[dict]) -> dict:
    """The figures of one group, in fiireit.aggregate's shape: count, total market cap, medians and how many values
    each median has."""
    caps = [r["mcap"] for r in rows if r.get("mcap") is not None]
    return {"count": len(rows), "mcap": sum(caps) if caps else None, "mcap_n": len(caps),
            "median": {k: _median(rows, k) for k in MEDIAN_KEYS},
            "n": {k: sum(1 for r in rows if r.get(k) is not None) for k in MEDIAN_KEYS}}


def sectors_of(rows: list[dict]) -> list[dict]:
    """One line per class with REITs, largest total market cap first, then ALL (as fiireit.sectors)."""
    out = []
    for code, (pt, en, gics) in reitclass.CLASSES.items():
        group = [r for r in rows if r.get("cls") == code]
        if group:
            out.append({"cls": code, "pt": pt, "en": en, "gics": gics, **_aggregate(group)})
    out.sort(key=lambda a: -(a["mcap"] or 0))
    return out + [{"cls": "ALL", "pt": "Todos os REITs", "en": "All REITs", "gics": "Real Estate", **_aggregate(rows)}]


def sectors(budget: int = 0) -> dict:
    """Class medians of the US REITs from what is already stored (budget=0: no SEC call)."""
    u = universe(budget=budget)
    return {"sectors": sectors_of(u["rows"]), "keys": list(MEDIAN_KEYS), "total": u["n"], "computed": u["computed"],
            "pending": u["pending"], "currency": "USD", "source": u["source"], "fetched_at": u["fetched_at"],
            "stale": u["stale"], "errors": u["errors"], "fixture": u["fixture"]}


def _side(r: dict) -> dict:
    """A sector line of either module as flat figures: n (funds), mcap and the medians."""
    med = r.get("median") if isinstance(r.get("median"), dict) else r
    return {"n": r.get("count"), "mcap": r.get("mcap"), **{k: med.get(k) for k in MEDIAN_KEYS}}


def compare(rows_br: list[dict], rows_us: list[dict]) -> list[dict]:
    """Class by class (ALL last), the medians of Brazil and the US side by side with the Brazil - US gap of GAP_KEYS.
    The inputs are sector lines (sectors_of / fiireit.sectors); a missing median on either side gives no gap."""
    br = {r.get("cls"): _side(r) for r in rows_br or [] if r.get("cls")}
    us = {r.get("cls"): _side(r) for r in rows_us or [] if r.get("cls")}
    order = [*reitclass.CLASSES, "ALL"]
    out = []
    for code in sorted(set(br) | set(us), key=lambda c: order.index(c) if c in order else len(order)):
        b, u = br.get(code), us.get(code)
        gap = {}
        for k in GAP_KEYS:
            x, y = (b or {}).get(k), (u or {}).get(k)
            gap[k] = x - y if x is not None and y is not None else None
        pt, en = ("Todos", "All") if code == "ALL" else (reitclass.label(code), reitclass.label(code, "en"))
        out.append({"cls": code, "pt": pt, "en": en, "br": b, "us": u, "gap": gap})
    return out


def _br_sectors() -> tuple[list[dict], str | None]:
    """fiireit.sectors, when the module exists: its rows (or {"rows"|"sectors": [...]})."""
    try:
        mod = importlib.import_module(".fiireit", __package__)
        fn = mod.sectors
    except (ImportError, AttributeError):
        return [], "lado Brasil indisponível (fiireit) / Brazil side unavailable (fiireit)"
    try:
        got = fn()
    except Exception as e:  # a provider error, a missing token: the US side still shows
        return [], f"lado Brasil: {e} / Brazil side: {e}"
    if isinstance(got, dict):
        got = got.get("sectors") or got.get("rows") or []
    return [r for r in got if isinstance(r, dict)], None


def comparison(budget: int = 0) -> dict:
    us = sectors(budget)
    br, note = _br_sectors()
    return {"rows": compare(br, us["sectors"]), "br": bool(br), "br_note": note, "gap": "BR − US", "us_pending": us["pending"],
            "source": us["source"], "fetched_at": us["fetched_at"], "stale": us["stale"], "errors": us["errors"],
            "note": ["Medianas por classe. Moedas diferentes (R$ e US$): compare múltiplos e taxas, não valores. "
                     "O P/VP dos FIIs é sobre o patrimônio da CVM (imóveis a valor justo); o dos REITs é contábil a custo.",
                     "Class medians. Different currencies (BRL and USD): compare multiples and rates, not amounts. "
                     "A FII's P/NAV uses the CVM equity (buildings at fair value); a REIT's is book value at cost."]}


def detail(symbol: str, force: bool = False) -> dict:
    """One REIT: the contract row plus the accounting inputs it was computed from."""
    symbol = str(symbol or "").strip().upper()
    subs = universe_map()
    got = quotes()
    q = got["quotes"].get(symbol)
    if q is None and config.MODE != "fixtures":
        q = next(iter(_scan([symbol])), None)
        if q and "Real Estate Investment Trust" not in (q.get("industry") or ""):
            q = None
    if symbol not in subs and not q:
        raise LookupError(f"{symbol}: não é um REIT dos EUA conhecido / {symbol}: not a known US REIT")
    sub = subs.get(symbol)
    sec = compute(symbol, class_of(sub), force)
    out = row(symbol, sub, q, sec, got["fetched_at"])
    return {**out, "gics_sub": sub, "inputs": sec.get("fund"), "sec_error": sec.get("error"),
            "sec_fetched_at": sec.get("at"), "quote_fetched_at": got["fetched_at"], "stale": got["stale"],
            "source": f"{LABEL_TV} · {LABEL_SEC}", "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ fixtures (FICTIONAL numbers)

FIXTURE_STAMP = "2026-11-10T12:00:00+00:00"
# symbol: (name, price, shares mi, net income, D&A, gains, rent, opex, debt, assets, equity, cash, dps a year) in US$ mi
_FIX = {
    "PLD": ("Demo Logistics REIT (fictício)", 120.0, 950, 3200, 2500, 700, 8000, 2000, 33000, 95000, 56000, 1200, 4.00),
    "O": ("Demo Net Lease REIT (fictício)", 58.0, 900, 900, 2300, 100, 5000, 350, 27000, 68000, 39000, 400, 3.20),
    "EQR": ("Demo Apartments REIT (fictício)", 68.0, 380, 1000, 950, 300, 3000, 1050, 8000, 21000, 11000, 70, 2.70),
    "AMT": ("Demo Towers REIT (fictício)", 190.0, 467, 2500, 2000, 0, 10000, 2500, 40000, 62000, 3900, 2000, 6.80),
    "NLY": ("Demo Mortgage REIT (fictício)", 20.0, 600, 1100, 0, 0, 0, 0, 90000, 105000, 12000, 1500, 2.80),
}


def fixture_quotes() -> list[dict]:
    out = []
    for s, (name, px, shares, *_, debt, assets, equity, cash, dps) in _FIX.items():
        mcap = px * shares * 1e6
        out.append({"symbol": s, "name": name, "currency": "USD", "price": px, "mcap": mcap, "dy": dps / px, "dps": dps,
                    "pb": mcap / (equity * 1e6), "debt": debt * 1e6, "assets": assets * 1e6,
                    "ev": mcap + (debt - cash) * 1e6, "industry": "Real Estate Investment Trusts", "exchange": "NYSE"})
    return out


def fixture_facts(symbol: str) -> dict | None:
    """Synthetic companyfacts: FY2025, this year's and last year's nine months, and the Sep-2026 balance sheet."""
    if symbol not in _FIX:
        return None
    _, _, shares, ni, da, gains, rent, opex, debt, assets, equity, cash, dps = _FIX[symbol]
    flows = (("2025-01-01", "2025-12-31", "10-K", 1.0), ("2025-01-01", "2025-09-30", "10-Q", 0.74),
             ("2026-01-01", "2026-09-30", "10-Q", 0.78))

    def flow(value, unit="USD"):
        k = 1 if unit == "USD/shares" else 1e6
        return {"units": {unit: [{"start": a, "end": b, "form": f, "filed": b, "val": value * s * k} for a, b, f, s in flows]}}

    def point(value, unit="USD"):
        return {"units": {unit: [{"end": "2026-09-30", "form": "10-Q", "filed": "2026-10-28", "val": value * 1e6}]}}

    gaap = {"NetIncomeLoss": flow(ni), "CommonStockDividendsPerShareDeclared": flow(dps, "USD/shares"),
            "Assets": point(assets), "StockholdersEquity": point(equity), "CashAndCashEquivalentsAtCarryingValue": point(cash),
            "LongTermDebt": point(debt),
            "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
                {"start": "2026-07-01", "end": "2026-09-30", "form": "10-Q", "filed": "2026-10-28", "val": shares * 1e6}]}}}
    if da:
        gaap["DepreciationAndAmortization"] = flow(da)
    if gains:
        gaap["GainLossOnSaleOfProperties"] = flow(gains)
    if rent:
        gaap["OperatingLeaseLeaseIncome"] = flow(rent)
        gaap["DirectCostsOfLeasedAndRentedPropertyOrEquipment"] = flow(opex)
    return {"facts": {"us-gaap": gaap, "dei": {"EntityCommonStockSharesOutstanding": point(shares, "shares")}}}


# ------------------------------------------------------------------ routes

def h_universe(q):
    """US REITs with the FII metric contract; SEC figures fill a few companies per request (budget=0: none)."""
    return universe(q.get("cls"), _budget(q.get("budget", BUDGET)), force=q.get("refresh") == "1")


def h_sectors(q):
    return sectors(_budget(q.get("budget", 0)))


def h_compare(q):
    """Brazilian FII class medians against US REIT class medians."""
    return comparison(_budget(q.get("budget", 0)))


def h_symbol(q, symbol):
    return detail(symbol, force=q.get("refresh") == "1")


ROUTES_GET = [
    (r"^/api/reitus/universe$", h_universe),
    (r"^/api/reitus/sectors$", h_sectors),
    (r"^/api/reitus/compare$", h_compare),
    (r"^/api/reitus/([A-Za-z0-9.\-]{1,10})$", h_symbol),
]
