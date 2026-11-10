"""LEAN fundamentals (Fundamental / FineFundamental) from PersonalBB's point-in-time data.

Sources (read-only use of the worker's modules; nothing here edits them):
  B3   CVM DFP (annual) / ITR (quarterly) open data, parsed here from the same raw zips pitshares/cvm download
       (pitshares._zip): revenue (DRE 3.01), gross profit (3.03), EBIT (3.05), total assets (BPA 1), current assets
       (1.01), cash (1.01.01), current liabilities (BPP 2.01), loans and financing (2.01.04 + 2.02.01), operating cash
       flow (DFC 6.01); consolidated statements, the individual ones when a filer has none; ESCALA_MOEDA applied.
       Net income attributable to the parent and parent equity come from pitshares (pit_fund, the description-based
       picks that also work for banks); outstanding shares and market cap from pitshares.Pit (share counts net of
       treasury, unit fixes, class-level market cap with share events after the filing); the CVM sector from the
       cadastro (pit_company). Every figure is AVAILABLE from its filing's CVM receipt date (DT_RECEB) — never before.
  US   SEC companyfacts (sources.edgar.companyfacts): us-gaap revenue / gross profit / operating income / net income /
       EPS / operating cash flow / dividends per share / assets / current assets / cash / current liabilities / debt /
       equity and dei EntityCommonStockSharesOutstanding, each available from its `filed` date (10-K, 10-Q and
       amendments; a restatement is known only from its own filing date). Sector from the SIC code (submissions).

Point in time: at a cutoff c, each period's value is the latest filing received ≤ c. Flows: twelve_months = the
last fiscal year when it is the latest period, else YTD + last fiscal year − YTD a year before (all known by c),
else the sum of the last four quarters; three_months = the latest quarter (Q4 = year − nine months); older than
460 days → missing. Missing numbers are NaN, as LEAN's (comparisons do not raise); missing texts / dates None.

Mapping (LEAN field → source):
  valuation_ratios.pe_ratio = market cap ÷ TTM net income (parent); pb_ratio = market cap ÷ equity; ps_ratio =
    market cap ÷ TTM revenue; pcf_ratio = market cap ÷ TTM operating cash flow; earning_yield = 1 ÷ PE;
    ev_to_ebit = EV ÷ TTM EBIT (EV = market cap + loans/debt − cash); ev_to_revenue; book_value_per_share;
    sales_per_share; cash_flow_per_share; dividend_yield (US: TTM declared dividends per share ÷ price; B3: NaN);
    ev_to_ebitda NaN (no D&A line is mapped), forward ratios NaN.
  earning_reports.basic_eps / diluted_eps (US: as filed; B3: TTM net income ÷ outstanding shares — an
    approximation), basic_average_shares (outstanding shares), period_ending_date, file_date.
  operation_ratios: roe, roa (TTM net income ÷ equity / assets), gross_margin, operation_margin, net_margin,
    revenue_growth, net_income_growth, operation_income_growth (TTM vs TTM a year earlier), current_ratio,
    total_debt_equity_ratio, long_term_debt_equity_ratio (= total, no split mapped).
  financial_statements.income_statement total_revenue / gross_profit / operating_income / ebit / net_income /
    net_income_common_stockholders; balance_sheet total_assets / current_assets / cash_and_cash_equivalents /
    current_liabilities / total_debt / total_equity / stockholders_equity / ordinary_shares_number / share_issued;
    cash_flow_statement operating_cash_flow / cash_dividends_paid (NaN).
  security_reference.ipo_date = the first session with prices in PersonalBB (a listing proxy, not the IPO).
  company_reference short_name / standard_name / country_id (BRA, USA) / primary_exchange_id (BVMF; NYS / NAS from
    the SEC exchange list) / industry_template_code (B for banks, I insurance, N otherwise); company_profile
    market_cap / enterprise_value / shares_outstanding; asset_classification.morningstar_sector_code from the CVM
    sector text or the SIC code (an approximate mapping); security_reference currency_id / exchange_id.
  Everything else → NaN / None.
"""

import csv
import io
import math
import re
import zipfile
from bisect import bisect_right
from datetime import date, datetime, timedelta

from .naming import Pascal
from .symbols import as_symbol

NAN = float("nan")
MAX_AGE = 460

FLOWS = ("revenue", "gross_profit", "operating_income", "net_income", "eps_basic", "eps_diluted",
         "operating_cash_flow", "dividends_ps")
INSTANTS = ("total_assets", "current_assets", "cash", "current_liabilities", "total_debt", "total_equity", "shares")


class MorningstarSectorCode:
    BASIC_MATERIALS = 101
    CONSUMER_CYCLICAL = 102
    FINANCIAL_SERVICES = 103
    REAL_ESTATE = 104
    CONSUMER_DEFENSIVE = 205
    HEALTHCARE = 206
    UTILITIES = 207
    COMMUNICATION_SERVICES = 308
    ENERGY = 309
    INDUSTRIALS = 310
    TECHNOLOGY = 311
    BasicMaterials, ConsumerCyclical, FinancialServices, RealEstate = 101, 102, 103, 104
    ConsumerDefensive, Healthcare, Utilities, CommunicationServices, Energy, Industrials, Technology = 205, 206, 207, 308, 309, 310, 311


def _fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return NAN
    return v if math.isfinite(v) else NAN


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


def _shift(d: str, days: int) -> str:
    return (date.fromisoformat(d[:10]) + timedelta(days=days)).isoformat()


# ---------------------------------------------------------------- the fact set of one company

class Facts:
    """Point-in-time facts of one company. flows[field] = [(start, end, value, avail)], inst[field] =
    [(end, value, avail)]; avail = the day the figure became public (CVM DT_RECEB / SEC filed)."""

    def __init__(self, market: str, currency: str, name=None, sector_code=None, sector_text=None, exchange=None,
                 template="N", country=None, source=""):
        self.market, self.currency, self.name = market, currency, name
        self.sector_code, self.sector_text, self.exchange, self.template = sector_code, sector_text, exchange, template
        self.country = country or ("BRA" if market == "B3" else "USA")
        self.source = source
        self.flows: dict[str, list] = {}
        self.inst: dict[str, list] = {}
        self.mcap_fn = None   # B3: callable(cutoff, day, price) -> market cap (pitshares), else shares × price

    def add_flow(self, field, start, end, value, avail):
        if value is None or not math.isfinite(value) or not end or not avail:
            return
        self.flows.setdefault(field, []).append((start, end[:10], float(value), avail[:10]))

    def add_inst(self, field, end, value, avail):
        if value is None or not math.isfinite(value) or not end or not avail:
            return
        self.inst.setdefault(field, []).append((end[:10], float(value), avail[:10]))

    # ---- point-in-time lookups
    def inst_at(self, field: str, cutoff: str):
        best = None
        for end, v, av in self.inst.get(field, ()):
            if av > cutoff:
                continue
            if best is None or end > best[0] or (end == best[0] and av >= best[2]):
                best = (end, v, av)
        if best is None or _days(best[0], cutoff) > MAX_AGE:
            return None
        return best

    def _known(self, field: str, cutoff: str) -> dict:
        """{(start, end): (value, avail)} — the latest version known by cutoff."""
        out: dict = {}
        for s, e, v, av in self.flows.get(field, ()):
            if av > cutoff:
                continue
            k = (s, e)
            if k not in out or av >= out[k][1]:
                out[k] = (v, av)
        return out

    @staticmethod
    def _span(s, e) -> int:
        return _days(s, e) if s else 365

    def _ttm_for(self, known: dict, end: str):
        """TTM ending at `end` from known periods: annual; YTD + prior FY − prior YTD; or four quarters."""
        by_end: dict[str, list] = {}
        for (s, e), (v, av) in known.items():
            by_end.setdefault(e, []).append((self._span(s, e), s, v, av))
        here = by_end.get(end)
        if not here:
            return None
        ann = [x for x in here if 330 <= x[0] <= 380]
        if ann:
            x = max(ann, key=lambda x: x[3])
            return x[2], x[3]
        ytd = max(here, key=lambda x: x[0])
        if ytd[1]:
            fy_end = _shift(ytd[1], -1)
            prior_end = _shift(end, -365)
            fy = next((x for e2, xs in by_end.items() if abs(_days(e2, fy_end)) <= 5 for x in xs if 330 <= x[0] <= 380), None)
            prior = next((x for e2, xs in by_end.items() if abs(_days(e2, prior_end)) <= 5 for x in xs
                          if abs(x[0] - ytd[0]) <= 20), None)
            if fy and prior:
                return ytd[2] + fy[2] - prior[2], max(ytd[3], fy[3], prior[3])
        # four consecutive quarters
        qs = sorted(((e2, x) for e2, xs in by_end.items() for x in xs if 80 <= x[0] <= 100 and e2 <= end), key=lambda q: q[0])
        qs = [q for q in qs if _days(q[0], end) < 330]
        if len(qs) >= 4 and qs[-1][0] == end:
            last4 = qs[-4:]
            return sum(q[1][2] for q in last4), max(q[1][3] for q in last4)
        return None

    def flow_at(self, field: str, cutoff: str) -> dict:
        """{twelve_months, three_months, one_year, end, avail, prior_twelve_months} known at cutoff (NaN when missing)."""
        out = {"twelve_months": NAN, "three_months": NAN, "one_year": NAN, "prior_twelve_months": NAN, "end": None, "avail": None}
        known = self._known(field, cutoff)
        if not known:
            return out
        latest = max(e for _, e in known)
        if _days(latest, cutoff) > MAX_AGE:
            return out
        out["end"] = latest
        t = self._ttm_for(known, latest)
        if t:
            out["twelve_months"], out["avail"] = t
        prev = self._ttm_for(known, _nearest_end(known, _shift(latest, -365)))
        if prev:
            out["prior_twelve_months"] = prev[0]
        ann = [(e, v) for (s, e), (v, av) in known.items() if 330 <= self._span(s, e) <= 380 and _days(e, cutoff) <= MAX_AGE]
        if ann:
            out["one_year"] = max(ann)[1]
        q = [(s, e, v) for (s, e), (v, av) in known.items() if e == latest and 80 <= self._span(s, e) <= 100]
        if q:
            out["three_months"] = q[0][2]
        else:
            a = [(s, v) for (s, e), (v, av) in known.items() if e == latest and 330 <= self._span(s, e) <= 380]
            n9 = [v for (s, e), (v, av) in known.items() if abs(_days(e, _shift(latest, -92))) <= 6 and 250 <= self._span(s, e) <= 290]
            if a and n9:
                out["three_months"] = a[0][1] - n9[0]
        if not math.isfinite(out["twelve_months"]) and math.isfinite(out["one_year"]):
            out["twelve_months"] = out["one_year"]
        return out


def _nearest_end(known: dict, target: str) -> str:
    ends = sorted({e for _, e in known})
    if not ends:
        return target
    return min(ends, key=lambda e: abs(_days(e, target)))


# ---------------------------------------------------------------- LEAN object model

class MultiPeriodField(float):
    """A number (its default period) that also answers one_month … ten_years / three_months / twelve_months."""

    _PERIODS = ("one_month", "two_months", "three_months", "six_months", "nine_months", "twelve_months", "one_year",
                "two_years", "three_years", "five_years", "ten_years")

    def __new__(cls, default=NAN, **periods):
        o = float.__new__(cls, _fnum(default))
        o._p = {k: _fnum(v) for k, v in periods.items()}
        return o

    def __getattr__(self, name):
        from .naming import snake
        n = snake(name)
        if n in self._PERIODS:
            return self._p.get(n, NAN)
        if n == "value":
            return float(self)
        if n == "has_value":
            return math.isfinite(float(self))
        raise AttributeError(name)

    def get_period_value(self, period):
        return self._p.get(str(period).lower(), NAN)

    def __repr__(self):
        return repr(float(self))


class _Section(Pascal):
    """Fields mapped here; any other LEAN field name of the section is NaN (a MultiPeriodField) rather than an error."""

    def __init__(self, **values):
        for k, v in values.items():
            object.__setattr__(self, k, v)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        from .naming import snake
        n = snake(name)
        if n in self.__dict__:
            return self.__dict__[n]
        return MultiPeriodField(NAN)


def _ratio(a, b):
    a, b = _fnum(a), _fnum(b)
    if not (math.isfinite(a) and math.isfinite(b)) or b == 0:
        return NAN
    return a / b


def _growth(cur, prev):
    cur, prev = _fnum(cur), _fnum(prev)
    if not (math.isfinite(cur) and math.isfinite(prev)) or prev <= 0:
        return NAN
    return cur / prev - 1


class Fundamental(Pascal):
    """LEAN's Fundamental (also used as CoarseFundamental / FineFundamental). Coarse fields are set at creation;
    the fundamental sections are computed on first access, from data available on the selection date."""

    def __init__(self, symbol, time, price=NAN, volume=0.0, facts: "Facts | None" = None, market_cap=None, raw_price=None,
                 facts_fn=None, has_data=None, first_trade=None):
        self.symbol = as_symbol(symbol)
        self.time = time
        self.end_time = time
        self.price = self.value = _fnum(price)
        self.raw_price = _fnum(raw_price if raw_price is not None else price)
        self.volume = float(volume or 0.0)
        self.dollar_volume = self.raw_price * self.volume if math.isfinite(self.raw_price) else 0.0
        self.market = "brazil" if facts is not None and facts.market == "B3" else "usa"
        self.has_fundamental_data = has_data if has_data is not None else (facts is not None and bool(facts.flows or facts.inst))
        self._first_trade = first_trade
        self._facts_fn = facts_fn  # lazy: a universe's coarse pass never loads filings it does not read
        self.price_factor = 1.0
        self.split_factor = 1.0
        self.price_scale_factor = 1.0
        self.adjusted_price = self.price
        self._facts = facts
        self._mcap_in = market_cap
        self._built = False

    def _cutoff(self) -> str:
        t = self.time
        return (t.date() if isinstance(t, datetime) else t).isoformat()

    def _build(self):
        if self._built:
            return
        self._built = True
        if self._facts is None and self._facts_fn is not None:
            self._facts = self._facts_fn()
            self.market = "brazil" if self._facts is not None and self._facts.market == "B3" else self.market
        f, c = self._facts, self._cutoff()
        n = lambda: MultiPeriodField(NAN)  # noqa: E731
        fl = {k: (f.flow_at(k, c) if f else {"twelve_months": NAN, "three_months": NAN, "one_year": NAN,
                                              "prior_twelve_months": NAN, "end": None, "avail": None}) for k in FLOWS}
        ins = {k: (f.inst_at(k, c) if f else None) for k in INSTANTS}
        iv = {k: (v[1] if v else NAN) for k, v in ins.items()}
        shares = iv["shares"]
        mcap = _fnum(self._mcap_in) if self._mcap_in is not None else NAN
        if not math.isfinite(mcap) and f is not None and f.mcap_fn is not None:
            try:
                mcap = _fnum(f.mcap_fn(c, self.raw_price))
            except Exception:
                mcap = NAN
        if not math.isfinite(mcap) and math.isfinite(shares) and math.isfinite(self.raw_price):
            mcap = shares * self.raw_price
        self.market_cap = mcap
        ni, rev, ebit = fl["net_income"]["twelve_months"], fl["revenue"]["twelve_months"], fl["operating_income"]["twelve_months"]
        ocf = fl["operating_cash_flow"]["twelve_months"]
        eq, assets, cash, debt = iv["total_equity"], iv["total_assets"], iv["cash"], iv["total_debt"]
        ev = mcap + (debt if math.isfinite(debt) else 0.0) - (cash if math.isfinite(cash) else 0.0) if math.isfinite(mcap) else NAN

        def mp(d, default="twelve_months"):
            return MultiPeriodField(d[default], three_months=d["three_months"], twelve_months=d["twelve_months"], one_year=d["one_year"])

        eps_b = fl["eps_basic"]
        if not math.isfinite(eps_b["twelve_months"]) and math.isfinite(ni) and math.isfinite(shares) and shares > 0:
            eps_b = {**eps_b, "twelve_months": ni / shares, "one_year": NAN,
                     "three_months": fl["net_income"]["three_months"] / shares}
        eps_d = fl["eps_diluted"] if math.isfinite(fl["eps_diluted"]["twelve_months"]) else eps_b
        pe = _ratio(mcap, ni) if math.isfinite(ni) and ni > 0 else (_ratio(mcap, ni) if math.isfinite(ni) else NAN)
        dps = fl["dividends_ps"]["twelve_months"]
        self.valuation_ratios = _Section(
            pe_ratio=pe, pb_ratio=_ratio(mcap, eq), ps_ratio=_ratio(mcap, rev), pcf_ratio=_ratio(mcap, ocf),
            earning_yield=_ratio(ni, mcap), book_value_per_share=_ratio(eq, shares), sales_per_share=_ratio(rev, shares),
            cash_flow_per_share=_ratio(ocf, shares), ev_to_ebit=_ratio(ev, ebit), ev_to_revenue=_ratio(ev, rev),
            ev_to_ebitda=NAN, dividend_yield=_ratio(dps, self.raw_price), trailing_dividend_yield=_ratio(dps, self.raw_price),
            payout_ratio=_ratio(dps, eps_b["twelve_months"]), first_year_estimated_eps_growth=NAN, forward_pe_ratio=NAN,
            forward_roa=NAN, forward_roe=NAN, price_change_1m=NAN, enterprise_value=ev)
        self.earning_reports = _Section(
            basic_eps=mp(eps_b), diluted_eps=mp(eps_d), basic_average_shares=MultiPeriodField(shares, three_months=shares, twelve_months=shares),
            diluted_average_shares=MultiPeriodField(shares, three_months=shares, twelve_months=shares),
            period_ending_date=_d(fl["net_income"]["end"] or fl["revenue"]["end"]),
            file_date=_d(fl["net_income"]["avail"] or fl["revenue"]["avail"]), currency_id=f.currency if f else None)
        self.operation_ratios = _Section(
            roe=MultiPeriodField(_ratio(ni, eq), one_year=_ratio(ni, eq), three_months=_ratio(fl["net_income"]["three_months"], eq)),
            roa=MultiPeriodField(_ratio(ni, assets), one_year=_ratio(ni, assets), three_months=_ratio(fl["net_income"]["three_months"], assets)),
            gross_margin=MultiPeriodField(_ratio(fl["gross_profit"]["twelve_months"], rev), one_year=_ratio(fl["gross_profit"]["twelve_months"], rev)),
            operation_margin=MultiPeriodField(_ratio(ebit, rev), one_year=_ratio(ebit, rev)),
            net_margin=MultiPeriodField(_ratio(ni, rev), one_year=_ratio(ni, rev)),
            revenue_growth=MultiPeriodField(_growth(rev, fl["revenue"]["prior_twelve_months"]), one_year=_growth(rev, fl["revenue"]["prior_twelve_months"])),
            net_income_growth=MultiPeriodField(_growth(ni, fl["net_income"]["prior_twelve_months"]), one_year=_growth(ni, fl["net_income"]["prior_twelve_months"])),
            operation_income_growth=MultiPeriodField(_growth(ebit, fl["operating_income"]["prior_twelve_months"]),
                                                     one_year=_growth(ebit, fl["operating_income"]["prior_twelve_months"])),
            current_ratio=MultiPeriodField(_ratio(iv["current_assets"], iv["current_liabilities"])),
            total_debt_equity_ratio=MultiPeriodField(_ratio(debt, eq)), long_term_debt_equity_ratio=MultiPeriodField(_ratio(debt, eq)),
            roic=n())
        self.earning_ratios = _Section(
            diluted_eps_growth=MultiPeriodField(_growth(eps_d["twelve_months"], NAN)),
            equity_per_share_growth=MultiPeriodField(NAN))
        self.financial_statements = _Section(
            income_statement=_Section(total_revenue=mp(fl["revenue"]), gross_profit=mp(fl["gross_profit"]),
                                      operating_income=mp(fl["operating_income"]), ebit=mp(fl["operating_income"]),
                                      net_income=mp(fl["net_income"]), net_income_common_stockholders=mp(fl["net_income"])),
            balance_sheet=_Section(total_assets=MultiPeriodField(assets, three_months=assets, twelve_months=assets),
                                   current_assets=MultiPeriodField(iv["current_assets"]), cash_and_cash_equivalents=MultiPeriodField(cash),
                                   current_liabilities=MultiPeriodField(iv["current_liabilities"]), total_debt=MultiPeriodField(debt),
                                   total_equity=MultiPeriodField(eq, three_months=eq, twelve_months=eq),
                                   stockholders_equity=MultiPeriodField(eq, three_months=eq, twelve_months=eq),
                                   ordinary_shares_number=MultiPeriodField(shares), share_issued=MultiPeriodField(shares)),
            cash_flow_statement=_Section(operating_cash_flow=mp(fl["operating_cash_flow"]), cash_dividends_paid=n()),
            period_ending_date=_d(fl["revenue"]["end"]), file_date=_d(fl["revenue"]["avail"]))
        sec_code = f.sector_code if f else None
        self.asset_classification = _Section(morningstar_sector_code=sec_code if sec_code is not None else 0,
                                             morningstar_industry_group_code=0, morningstar_industry_code=0,
                                             sector_text=f.sector_text if f else None)
        self.company_reference = _Section(short_name=f.name if f else None, standard_name=f.name if f else None,
                                          country_id=f.country if f else None, business_country_id=f.country if f else None,
                                          primary_exchange_id=f.exchange if f else None,
                                          industry_template_code=f.template if f else None, is_reit=False, fiscal_year_end=None)
        self.company_profile = _Section(market_cap=mcap, enterprise_value=ev, shares_outstanding=shares,
                                        headquarter_city=None, headquarter_country=f.country if f else None)
        self.security_reference = _Section(currency_id=f.currency if f else None, exchange_id=f.exchange if f else None,
                                           ipo_date=_d(self._first_trade.isoformat()) if self._first_trade else None,
                                           security_type="ST00000001", is_primary_share=True)

    _LAZY = ("valuation_ratios", "earning_reports", "operation_ratios", "earning_ratios", "financial_statements",
             "asset_classification", "company_reference", "company_profile", "security_reference", "market_cap")

    def __getattr__(self, name):
        from .naming import snake
        n = snake(name)
        if n in Fundamental._LAZY:
            self._build()
            return self.__dict__[n]
        return super().__getattr__(name)

    def __repr__(self):
        return f"{self.symbol} {self.price:.2f}"


CoarseFundamental = FineFundamental = Fundamental


def _d(s):
    return datetime.fromisoformat(s[:10]) if s else None


# ---------------------------------------------------------------- sector mappings (approximate)

BR_SECTORS = [  # (regex on the CVM / B3 sector text, Morningstar code) — first match wins
    (r"petr[oó]leo|combust|carv", 309),
    (r"banc|financ|seguro|previd|cr[eé]dito|interm|arrendamento|capitaliza", 103),
    (r"energia el[eé]tr|saneamento|g[aá]s|[aá]gua|utilidade", 207),
    (r"minera|siderur|metal|qu[ií]mic|papel|celulose|madeira|materiais", 101),
    (r"imobili|constru[cç][aã]o civil|incorpora", 104),
    (r"telecom|comunica|m[ií]dia|editora|gr[aá]fica", 308),
    (r"tecnologia|software|inform[aá]tica", 311),
    (r"sa[uú]de|hospital|farm|medic", 206),
    (r"aliment|bebida|agric|agro|pecu|fumo|higiene|limpeza|com[eé]rcio.*aliment", 205),
    (r"com[eé]rcio|varej|t[eê]xtil|vestu|cal[cç]ado|educa|turismo|hotel|lazer|autom|ve[ií]culo|eletrodom|consumo", 102),
    (r"transport|log[ií]st|m[aá]q|equip|ind[uú]stria|servi[cç]os|engenharia|aeron|naval|ferrovi|rodovi|porto|pe[cç]as", 310),
    (r"emp\. adm|holding|participa", 103),
]


def sector_from_text(text: str | None) -> int | None:
    if not text:
        return None
    t = text.lower()
    t = re.sub(r"^emp\. adm\. part\.\s*-\s*", "", t) or t   # "Emp. Adm. Part. - Máqs., Equip." → the activity
    for rx, code in BR_SECTORS:
        if re.search(rx, t):
            return code
    return None


def sector_from_sic(sic) -> int | None:
    try:
        s = int(sic)
    except (TypeError, ValueError):
        return None
    if 6000 <= s < 6500 or 6700 <= s < 6800:
        return 103
    if 6500 <= s < 6600 or s == 6798:
        return 104
    if 4900 <= s < 5000:
        return 207
    if 4800 <= s < 4900 or 2700 <= s < 2800 or 7810 <= s < 7900:
        return 308
    if 1300 <= s < 1400 or 2900 <= s < 3000:
        return 309
    if 2830 <= s < 2840 or 3840 <= s < 3860 or 8000 <= s < 8100 or 8730 <= s < 8740:
        return 206
    if 3570 <= s < 3580 or 3600 <= s < 3700 or 7370 <= s < 7380 or 3820 <= s < 3830:
        return 311
    if 1000 <= s < 1100 or 1400 <= s < 1500 or 2600 <= s < 2700 or 2800 <= s < 2830 or 2840 <= s < 2900 or 3300 <= s < 3400:
        return 101
    if 2000 <= s < 2200 or 5400 <= s < 5500 or 2840 <= s < 2850:
        return 205
    if 5000 <= s < 6000 or 7000 <= s < 7100 or 3710 <= s < 3720 or 2300 <= s < 2400 or 7900 <= s < 8000:
        return 102
    if 1500 <= s < 1800 or 3400 <= s < 3600 or 3700 <= s < 3800 or 4000 <= s < 4800 or 7300 <= s < 7370 or 8700 <= s < 8730:
        return 310
    return None


# ---------------------------------------------------------------- B3 loader (CVM)

B3_ACCOUNTS = {"DRE": {"3.01": "revenue", "3.03": "gross_profit", "3.05": "operating_income"},
               "BPA": {"1": "total_assets", "1.01": "current_assets", "1.01.01": "cash"},
               "BPP": {"2.01": "current_liabilities", "2.01.04": "debt_st", "2.02.01": "debt_lt"},
               "DFC_MI": {"6.01": "operating_cash_flow"}}
SCHEMA = """CREATE TABLE IF NOT EXISTS algo_cvm_fact (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, dt_receb TEXT NOT NULL,
  field TEXT NOT NULL, dt_ini TEXT NOT NULL DEFAULT '', value REAL, basis TEXT,
  PRIMARY KEY (cd_cvm, doc, dt_refer, versao, field, dt_ini));
CREATE TABLE IF NOT EXISTS algo_cvm_loaded (doc TEXT NOT NULL, year INTEGER NOT NULL, fetched_at TEXT NOT NULL,
  rows INTEGER, PRIMARY KEY (doc, year));"""
SCALE = {"MIL": 1000.0, "UNIDADE": 1.0, "MILHAO": 1e6, "MILHÃO": 1e6}


def _db():
    from .. import store
    conn = store.db()
    conn.executescript(SCHEMA)
    return conn


def _cd(v) -> str:
    try:
        return str(int(v))
    except (TypeError, ValueError):
        return (v or "").strip()


def parse_cvm_zip(z: zipfile.ZipFile, doc: str, year: int) -> list[tuple]:
    """Rows (cd, doc, dt_refer, versao, dt_receb, field, dt_ini, value, basis) of the mapped accounts of one DFP/ITR
    zip, ÚLTIMO columns, consolidated first (individual statements only for filers without consolidated ones)."""
    d = doc.lower()
    names = set(z.namelist())

    def rows(member):
        with z.open(member) as fh:
            yield from csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline=""), delimiter=";")
    received = {}
    idx = f"{d}_cia_aberta_{year}.csv"
    if idx in names:
        for r in rows(idx):
            received[(_cd(r.get("CD_CVM")), r.get("DT_REFER"), int(r.get("VERSAO") or 1))] = (r.get("DT_RECEB") or "")[:10]
    out: dict[tuple, tuple] = {}
    for stmt, accts in B3_ACCOUNTS.items():
        have_con: set = set()
        for basis in ("con", "ind"):
            member = f"{d}_cia_aberta_{stmt}_{basis}_{year}.csv"
            if member not in names:
                continue
            for r in rows(member):
                if (r.get("ORDEM_EXERC") or "").upper() not in ("ÚLTIMO", "ULTIMO"):
                    continue
                acct = (r.get("CD_CONTA") or "").strip()
                field = accts.get(acct)
                if not field:
                    continue
                cd = _cd(r.get("CD_CVM"))
                key_co = (cd, r.get("DT_REFER"))
                if basis == "ind" and key_co in have_con:
                    continue
                if basis == "con":
                    have_con.add(key_co)
                v = int(r.get("VERSAO") or 1)
                rec = received.get((cd, r.get("DT_REFER"), v))
                if not rec:
                    continue
                try:
                    val = float(r.get("VL_CONTA") or "nan") * SCALE.get((r.get("ESCALA_MOEDA") or "UNIDADE").upper(), 1.0)
                except ValueError:
                    continue
                ini = r.get("DT_INI_EXERC") or ""
                out[(cd, doc, r.get("DT_REFER"), v, field, ini)] = (rec, val, basis)
    return [(k[0], k[1], k[2], k[3], v[0], k[4], k[5], v[1], v[2]) for k, v in out.items()]


def ensure_b3(years, notes: list) -> None:
    """Parse (once per downloaded zip) the mapped accounts of the DFP/ITR years, plus pitshares' own load."""
    from .. import pitshares
    ys = sorted(set(years))
    notes.extend(pitshares.ensure(ys))
    conn = _db()
    for y in ys:
        for doc in ("DFP", "ITR"):
            if doc == "ITR" and y < 2011:
                continue
            try:
                path, meta = pitshares._zip(doc, y)
            except Exception as e:
                notes.append(f"CVM {doc} {y}: {e}")
                continue
            done = conn.execute("SELECT fetched_at FROM algo_cvm_loaded WHERE doc=? AND year=?", (doc, y)).fetchone()
            if done and done[0] == meta["fetched_at"]:
                continue
            with zipfile.ZipFile(path) as z:
                rows = parse_cvm_zip(z, doc, y)
            conn.executemany("INSERT OR REPLACE INTO algo_cvm_fact VALUES (?,?,?,?,?,?,?,?,?)", rows)
            conn.execute("INSERT OR REPLACE INTO algo_cvm_loaded VALUES (?,?,?,?)", (doc, y, meta["fetched_at"], len(rows)))
            conn.commit()


def b3_facts(cd: str, book) -> Facts:
    """Facts of one CVM company from algo_cvm_fact + pitshares (net income, equity, shares, sector)."""
    from .. import store
    rows = store.rows("SELECT * FROM algo_cvm_fact WHERE cd_cvm=?", (cd,))
    comp = (book.company.get(cd) or [{}])[-1]
    sector = comp.get("sector")
    name = book.name(cd)
    template = "B" if sector and re.search(r"banc|interm", sector.lower()) else "I" if sector and "seguro" in sector.lower() else "N"
    f = Facts("B3", "BRL", name, sector_from_text(sector), sector, "BVMF", template, source="CVM DFP/ITR")
    debt: dict[tuple, list] = {}
    for r in rows:
        fld, end, av, v = r["field"], r["dt_refer"], r["dt_receb"], r["value"]
        if fld in ("debt_st", "debt_lt"):
            debt.setdefault((end, av), []).append(v)
        elif fld in INSTANTS:
            f.add_inst(fld, end, v, av)
        else:
            f.add_flow(fld, r["dt_ini"] or None, end, v, av)
    for (end, av), vs in debt.items():
        f.add_inst("total_debt", end, sum(vs), av)
    for r in book.fund.get(cd, []):
        eq = r["equity_parent"] if r["equity_parent"] is not None else r["equity"]
        ni = r["ni_parent"] if r["ni_parent"] is not None else r["ni"]
        if eq is not None:
            f.add_inst("total_equity", r["dt_refer"], eq, r["dt_receb"])
        if ni is not None:
            f.add_flow("net_income", r.get("ni_start"), r["dt_refer"], ni, r["dt_receb"])
    # outstanding shares as pitshares reads them, one reading per receipt date
    for av in sorted({r["dt_receb"] for r in book.shares.get(cd, [])}):
        sh = book.shares_asof(cd, av)
        if sh and sh["outstanding"]:
            f.add_inst("shares", sh["dt_refer"], sh["outstanding"], max(av, sh["dt_receb"]))
    return f


# ---------------------------------------------------------------- US loader (SEC companyfacts)

US_CONCEPTS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenuesNetOfInterestExpense"],
    "gross_profit": ["GrossProfit"], "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],
    "eps_basic": ["EarningsPerShareBasic"], "eps_diluted": ["EarningsPerShareDiluted"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities"],
    "dividends_ps": ["CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"],
    "total_assets": ["Assets"], "current_assets": ["AssetsCurrent"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "current_liabilities": ["LiabilitiesCurrent"], "total_debt": ["LongTermDebt", "LongTermDebtNoncurrent", "DebtInstrumentCarryingAmount"],
    "total_equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
}
US_FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "40-F", "10-KT")


def us_facts_from_companyfacts(data: dict, name=None, sic=None, exchanges=None) -> Facts:
    ex = (exchanges or [None])[0]
    exchange = {"NYSE": "NYS", "Nasdaq": "NAS", "NASDAQ": "NAS", "NYSE ARCA": "ASE"}.get(ex or "", ex)
    template = "B" if sic and str(sic).startswith("60") else "I" if sic and str(sic).startswith("63") else "N"
    f = Facts("US", "USD", name or data.get("entityName"), sector_from_sic(sic), None, exchange, template, source="SEC companyfacts")
    gaap = (data.get("facts") or {}).get("us-gaap") or {}
    for field, concepts in US_CONCEPTS.items():
        unit = "USD/shares" if field.startswith("eps") or field == "dividends_ps" else "USD"
        seen: set = set()
        for c in concepts:
            vals = ((gaap.get(c) or {}).get("units") or {}).get(unit) or []
            got = set()
            for x in vals:
                if x.get("form") not in US_FORMS or not x.get("filed") or x.get("val") is None:
                    continue
                k = (x.get("start"), x["end"])
                if k in seen:
                    continue          # a higher-priority concept already reports this period
                got.add(k)
                if field in INSTANTS:
                    f.add_inst(field, x["end"], float(x["val"]), x["filed"])
                else:
                    f.add_flow(field, x.get("start"), x["end"], float(x["val"]), x["filed"])
            seen |= got
    dei = (data.get("facts") or {}).get("dei") or {}
    for x in ((dei.get("EntityCommonStockSharesOutstanding") or {}).get("units") or {}).get("shares") or []:
        if x.get("filed") and x.get("val"):
            f.add_inst("shares", x["end"], float(x["val"]), x["filed"])
    if "shares" not in f.inst:
        for x in ((gaap.get("WeightedAverageNumberOfSharesOutstandingBasic") or {}).get("units") or {}).get("shares") or []:
            if x.get("form") in US_FORMS and x.get("filed") and x.get("val"):
                f.add_inst("shares", x["end"], float(x["val"]), x["filed"])
    return f


def us_facts(ticker: str) -> Facts | None:
    from ..sources import edgar
    row = edgar.lookup(ticker)
    if not row:
        return None
    data, _ = edgar.companyfacts(int(row["cik"]))
    try:
        prof = edgar.profile(int(row["cik"]))
    except Exception:
        prof = {}
    return us_facts_from_companyfacts(data, prof.get("name") or row.get("name"), prof.get("sic"), prof.get("exchanges"))


def split_between(series, d_from: str, d_to: str) -> float:
    """Shares multiplier for splits between two dates from a SeriesData's split_adj column (US Tiingo bars)."""
    sa = getattr(series, "split_adj", None)
    if not sa:
        return 1.0
    i = bisect_right(series.dates, date.fromisoformat(d_from[:10])) - 1
    j = bisect_right(series.dates, date.fromisoformat(d_to[:10])) - 1
    if i < 0 or j < 0:
        return 1.0
    a, b = sa[i] or 1.0, sa[j] or 1.0
    return a / b if b else 1.0
