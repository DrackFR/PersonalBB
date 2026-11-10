"""B3 equity options for LEAN algorithms: add_option / option chains / greeks / contract orders / expiry.

Data (DirectProvider; read-only use of sources.brapi_options_hist and options.py):
  expirations  brapi Pro v2/options/expirations (one request per underlying, cached 24 h)
  chains       brapi Pro v2/options/chain?date=… — the archive of the series TRADED in the 10 sessions to that date,
               each with its own last close, closing bid/ask and volume; a past chain is cached forever. A chain is
               read when an expiry enters the filter window and then every `refresh` sessions (default 10), not
               every day, to spare the quota; between snapshots each contract is priced by Black-Scholes at the
               implied vol of its last real quote (sticky strike) with the day's spot and time to expiry.
  contracts    once a contract is held or ordered, its own daily closes (v2/options/analytics/history, one request,
               cached forever once expired) price it; sessions without a trade use Black-Scholes at the last IV.
  model        European Black-Scholes, T = business days to expiry / 252, r = CDI/Selic (options.risk_free), q = 0;
               greeks from options.greeks; IV from options.implied_vol on the quote. Every run has a request
               budget (param option_requests, default 120); past it the run continues on the model and says so.
Prices: option prices and strikes are NOMINAL (B3 adjusts listed strikes for dividends); the underlying in the
engine is dividend-adjusted, so a strike delivered at exercise is mapped into the adjusted space by that day's
adjusted / nominal close ratio.
Orders: contract quantity in LEAN units (1 = one lot of 100 options: contract multiplier 100). Fills at the option's
daily close of the fill session (no intraday option data): an order decided at a close fills at the next session's
close (fill="open") or at this close (fill="close"). Fees: B3 option tariffs 0.134 % of the premium; exercise and
assignment billed as a spot trade (0.03 % of strike × shares).
Expiry (B3: third Friday; Monday until April 2021): at the close of the expiry session an ITM option (intrinsic >
0 against the nominal close) is exercised / assigned — physical delivery of the underlying at the strike when the
underlying is subscribed, else cash-settled at intrinsic; OTM options expire worthless. No early exercise.
US options stay unsupported: there is no free option price history.
"""

import math
from bisect import bisect_right
from datetime import date, datetime, timedelta

from .data import TradeBar
from .enums import OptionRight, OptionStyle, SecurityType
from .naming import Pascal
from .symbols import B3_SHAPE, Symbol, SymbolDict, UnsupportedData, as_symbol, key

MULT = 100.0
REFRESH = 10
DEFAULT_BUDGET = 120


class OptionSymbolId(Pascal):
    def __init__(self, sym, underlying, strike, expiry, right):
        self.symbol, self.market, self.security_type = sym, "brazil", SecurityType.OPTION
        self.strike_price, self.date, self.option_right, self.option_style = strike, expiry, right, OptionStyle.AMERICAN
        self.underlying = underlying


def option_symbol(code: str, underlying: Symbol, strike: float, expiry: datetime, right) -> Symbol:
    s = Symbol(code, SecurityType.OPTION, "brazil")
    object.__setattr__(s, "underlying", underlying)
    object.__setattr__(s, "has_underlying", True)
    object.__setattr__(s, "id", OptionSymbolId(code, underlying, strike, expiry, right))
    return s


class Greeks(Pascal):
    def __init__(self, g: dict | None = None):
        g = g or {}
        self.delta, self.gamma, self.vega = g.get("delta", 0.0), g.get("gamma", 0.0), g.get("vega_pp", 0.0)
        self.theta, self.rho = g.get("theta_du", 0.0), g.get("rho_pp", 0.0)
        self.theta_per_day = self.theta
        self.lambda_ = 0.0


class OptionContract(Pascal):
    def __init__(self, symbol, underlying_symbol, strike, expiry, right, price, bid, ask, volume, iv, greeks, spot, time,
                 source):
        self.symbol, self.underlying_symbol = symbol, underlying_symbol
        self.strike, self.expiry, self.right, self.style = strike, expiry, right, OptionStyle.AMERICAN
        self.last_price = self.price = price
        self.bid_price, self.ask_price = bid or price, ask or price
        self.volume, self.open_interest = volume or 0.0, 0.0
        self.implied_volatility = iv if iv is not None else 0.0
        self.greeks = greeks
        self.theoretical_price = price
        self.underlying_last_price = spot
        self.time = time
        self.mark_source = source       # "market" (a trade that session) or "model"
        self.id = symbol.id

    def __repr__(self):
        return f"{self.symbol} K={self.strike:g} {self.expiry:%Y-%m-%d} {self.last_price:.2f}"


class OptionChain(Pascal):
    def __init__(self, canonical, underlying, contracts, time):
        self.symbol, self.underlying, self.time = canonical, underlying, time
        self.contracts = SymbolDict()
        for c in contracts:
            self.contracts[c.symbol] = c
        self._list = list(contracts)

    def __iter__(self):
        return iter(self._list)

    def __len__(self):
        return len(self._list)

    def __bool__(self):
        return bool(self._list)

    @property
    def filtered_contracts(self):
        return [c.symbol for c in self._list]


class OptionChains(SymbolDict):
    pass


class OptionFilterUniverse(Pascal):
    """The filter LEAN strategies chain: strikes(-n, n) · expiration(min, max) · calls_only · puts_only ·
    include_weeklys · front_month · standards_only · contracts(fn)."""

    def __init__(self):
        self.lo, self.hi = -10, 10
        self.exp_lo, self.exp_hi = 0, 35
        self.calls = self.puts = True
        self.weeklys = False
        self.front = False
        self.fn = None

    def strikes(self, lo, hi):
        self.lo, self.hi = int(lo), int(hi)
        return self

    def expiration(self, lo, hi):
        f = lambda x: x.days if isinstance(x, timedelta) else int(x)  # noqa: E731
        self.exp_lo, self.exp_hi = f(lo), f(hi)
        return self

    def calls_only(self):
        self.puts = False
        return self

    def puts_only(self):
        self.calls = False
        return self

    def include_weeklys(self):
        self.weeklys = True
        return self

    def weeklys_only(self):
        self.weeklys = True
        return self

    def standards_only(self):
        self.weeklys = False
        return self

    def front_month(self):
        self.front = True
        return self

    def back_month(self):
        return self

    def back_months(self):
        return self

    def only_apply_filter_at_market_open(self):
        return self

    def contracts(self, fn):
        self.fn = fn
        return self

    def delta(self, *a):
        return self

    def implied_volatility(self, *a):
        return self

    def __call__(self, *a):
        return self


class OptionSecurityHandle(Pascal):
    """What add_option returns: .symbol (canonical) and set_filter(...)."""

    def __init__(self, bt, underlying_sec, canonical):
        self._bt, self.underlying, self.symbol = bt, underlying_sec, canonical
        self.filter = OptionFilterUniverse()
        self.price_model = None

    def set_filter(self, *args):
        f = OptionFilterUniverse()
        if args and callable(args[0]):
            r = args[0](f)
            self.filter = r if isinstance(r, OptionFilterUniverse) else f
        elif len(args) >= 4:
            f.strikes(args[0], args[1]).expiration(args[2], args[3])
            self.filter = f
        elif len(args) == 2:
            f.expiration(args[0], args[1])
            self.filter = f
        return self.filter

    def set_price_model(self, m):
        self.price_model = m

    def set_option_assignment_model(self, *a):
        pass

    def set_data_normalization_mode(self, *a):
        pass

    def set_fill_model(self, *a):
        pass

    def set_fee_model(self, *a):
        pass

    def set_leverage(self, *a):
        pass

    @property
    def price(self):
        return self.underlying.price


class OptionPriceModels:
    @staticmethod
    def black_scholes():
        return "black_scholes"

    @staticmethod
    def crank_nicolson_fd():
        return "black_scholes"

    @staticmethod
    def binomial_cox_ross_rubinstein():
        return "black_scholes"

    BlackScholes = black_scholes


class B3OptionFeeModel:
    """B3 equity-option tariffs for individuals: 0.134 % of the premium (negociação + liquidação + registro)."""
    RATE = 0.00134

    def get_order_fee(self, parameters):
        from .orders import OrderFee
        from .securities import CashAmount
        o, s = parameters.order, parameters.security
        return OrderFee(CashAmount(abs(o.quantity) * s.price * MULT * self.RATE, "BRL"))


class OptionBook:
    """Per-run option state of one backtest: chains by canonical symbol, contract series, request budget."""

    def __init__(self, bt):
        self.bt = bt
        self.handles: dict[str, OptionSecurityHandle] = {}
        self.snapshots: dict[tuple, dict] = {}          # (underlying, expiry) -> {"day": d, "series": [...], "iv": {...}}
        self.histories: dict[str, dict] = {}            # contract code -> {date: (close, nominal spot)}
        self.meta: dict[str, dict] = {}                 # contract code -> {underlying, strike, expiry, side}
        self.last_iv: dict[str, float] = {}
        self.sessions_since: dict[tuple, int] = {}
        self.model_only = False
        self.counts = {"chains": 0, "histories": 0, "model_marks": 0, "market_marks": 0}

    # ---- subscription
    def add_option(self, underlying_ticker: str, resolution=None):
        bt = self.bt
        u = str(underlying_ticker).upper()
        did = bt.data_id(u, SecurityType.EQUITY, None)
        if not B3_SHAPE.match(did):
            raise UnsupportedData(f"options on {u} ({did}): only B3 equity options are supported (no free history of US "
                                  "option prices)")
        sec = bt.algo.securities.get(u) or bt.add_security(u, SecurityType.EQUITY, resolution, None, None)
        canonical = Symbol(f"?{u}", SecurityType.OPTION, "brazil")
        object.__setattr__(canonical, "underlying", sec.symbol)
        h = OptionSecurityHandle(bt, sec, canonical)
        self.handles[key(canonical)] = h
        bt.note(f"options on {u}: B3 chains from brapi Pro (traded series), Black-Scholes between snapshots; fills at "
                "the option's daily close; physical exercise at expiry (lean/options_b3.py)")
        return h

    def underlying_data(self, under_key, d: date):
        s = self.bt.series.get(under_key)
        if s is None:
            return None
        i = bisect_right(s.dates, d) - 1
        if i < 0:
            return None
        return s.close[i], s.raw_close[i]        # adjusted, nominal

    def rate(self, d: date) -> float:
        try:
            return self.bt.provider.risk_free(d.isoformat())
        except Exception:
            return 0.10

    # ---- chain of a session
    def chain_for(self, h: OptionSecurityHandle, d: date):
        bt = self.bt
        u = h.underlying.symbol.value
        uk = key(h.underlying.symbol)
        und = self.underlying_data(uk, d)
        if und is None:
            return None
        adj, nominal = und
        f = h.filter
        try:
            exps = bt.provider.option_expirations(u)
        except Exception as e:
            bt.note(f"options {u}: expirations unavailable ({e})")
            return None
        from .. import options as OM
        cands = [e for e in exps if f.exp_lo <= (date.fromisoformat(e) - d).days <= f.exp_hi]
        if not f.weeklys:
            monthly = _monthly_set(exps)
            cands = [e for e in cands if e in monthly]
        if f.front and cands:
            cands = cands[:1]
        contracts = []
        r_annual = self.rate(d)
        r = math.log1p(r_annual)
        for e in cands:
            snap = self._snapshot(u, e, d)
            if not snap:
                continue
            exp_d = date.fromisoformat(e)
            du, T = OM.year_fraction(d, exp_d)
            T = max(T, 1 / 252)
            rows = [s for s in snap["series"] if s.get("strike") and s.get("side") in ("call", "put")
                    and ((s["side"] == "call" and f.calls) or (s["side"] == "put" and f.puts))]
            strikes = sorted({s["strike"] for s in rows})
            if not strikes:
                continue
            atm = min(range(len(strikes)), key=lambda i: abs(strikes[i] - nominal))
            keep = set(strikes[max(0, atm + f.lo):atm + f.hi + 1])
            for s in rows:
                if s["strike"] not in keep:
                    continue
                c = self._contract(h, s, e, d, nominal, T, r)
                if c is not None:
                    contracts.append(c)
        if f.fn is not None:
            try:
                picked = f.fn([c.symbol for c in contracts])
                keepk = {key(x) for x in picked}
                contracts = [c for c in contracts if key(c.symbol) in keepk]
            except Exception:
                pass
        underlying_bar = bt.algo.securities[uk]
        return OptionChain(h.symbol, underlying_bar, contracts, datetime.combine(d, datetime.min.time()))

    def _snapshot(self, u, e, d: date):
        k = (u, e)
        snap = self.snapshots.get(k)
        n = self.sessions_since.get(k, 0)
        if snap is None or (n >= REFRESH and not self.model_only):
            try:
                fresh = None if self.model_only else self.bt.provider.option_chain(u, e, d.isoformat())
            except BudgetSpent:
                self.model_only = True
                self.bt.note("option request budget spent: later chains and marks come from the Black-Scholes model")
                fresh = None
            except Exception as ex:
                self.bt.note(f"options {u} {e}: chain unavailable ({ex})")
                fresh = None
            if fresh and fresh.get("series"):
                self.counts["chains"] += 1
                snap = {"day": d, "series": fresh["series"]}
                self.snapshots[k] = snap
                self.sessions_since[k] = 0
                return snap
            if snap is None:
                return None
        self.sessions_since[k] = n + 1
        return snap

    def _contract(self, h, s, e, d: date, nominal, T, r):
        from .. import options as OM
        code = s["symbol"]
        side = s["side"]
        K = float(s["strike"])
        right = OptionRight.CALL if side == "call" else OptionRight.PUT
        exp_dt = datetime.combine(date.fromisoformat(e), datetime.min.time())
        sym = option_symbol(code, h.underlying.symbol, K, exp_dt, right)
        self.meta.setdefault(code, {"underlying": key(h.underlying.symbol), "strike": K, "expiry": e, "side": side,
                                    "symbol": sym})
        price, src = self.mark(code, d, nominal, T, r)
        if price is None and s.get("close") and s.get("quote_date") == d.isoformat():
            price, src = float(s["close"]), "market"
        if price is None:
            return None
        iv, _ = OM.implied_vol(price, nominal, K, T, r, side)
        g = OM.greeks(nominal, K, T, r, iv, side) if iv else {}
        return OptionContract(sym, h.underlying.symbol, K, exp_dt, right, price, s.get("bid"), s.get("ask"), s.get("volume"),
                              iv, Greeks(g), nominal, datetime.combine(d, datetime.min.time()), src)

    # ---- marking one contract on a day
    def mark(self, code: str, d: date, nominal: float, T: float, r: float):
        """(price, "market" | "model") of a contract on session d: its own trade that day, a chain quote that day,
        else Black-Scholes at the IV of its last real price (or of the underlying's 21-day realised vol)."""
        from .. import options as OM
        m = self.meta.get(code)
        if m is None:
            return None, None
        hist = self.histories.get(code)
        if hist and d.isoformat() in hist:
            px = hist[d.isoformat()][0]
            self.counts["market_marks"] += 1
            iv, _ = OM.implied_vol(px, nominal, m["strike"], T, r, m["side"])
            if iv:
                self.last_iv[code] = iv
            return px, "market"
        for (u, e), snap in self.snapshots.items():
            if e == m["expiry"] and snap["day"] == d:
                for s in snap["series"]:
                    if s["symbol"] == code and s.get("close") and s.get("quote_date") == d.isoformat():
                        px = float(s["close"])
                        iv, _ = OM.implied_vol(px, nominal, m["strike"], T, r, m["side"])
                        if iv:
                            self.last_iv[code] = iv
                        self.counts["market_marks"] += 1
                        return px, "market"
        sigma = self.last_iv.get(code)
        if sigma is None:
            # IV of the last snapshot quote of this contract
            for (u, e), snap in self.snapshots.items():
                if e != m["expiry"]:
                    continue
                for s in snap["series"]:
                    if s["symbol"] == code and s.get("close"):
                        und = self.underlying_data(m["underlying"], snap["day"])
                        if und:
                            _, T0 = OM.year_fraction(snap["day"], date.fromisoformat(e))
                            sigma, _ = OM.implied_vol(float(s["close"]), und[1], m["strike"], max(T0, 1 / 252), r, m["side"])
            if sigma is None:
                sigma = self.realised_vol(m["underlying"], d)
            if sigma:
                self.last_iv[code] = sigma
        if not sigma:
            return None, None
        self.counts["model_marks"] += 1
        return OM.bs_price(nominal, m["strike"], T, r, sigma, m["side"]), "model"

    def realised_vol(self, uk, d: date, n=21):
        s = self.bt.series.get(uk)
        if s is None:
            return None
        i = bisect_right(s.dates, d) - 1
        if i < n:
            return None
        rets = [math.log(s.close[j] / s.close[j - 1]) for j in range(i - n + 1, i + 1) if s.close[j - 1] > 0]
        if len(rets) < 5:
            return None
        m = sum(rets) / len(rets)
        return math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1) * 252)

    # ---- contracts as securities
    def ensure_contract_security(self, symbol):
        """Subscribe a contract (on its first order / add_option_contract): its own history becomes its price series."""
        bt = self.bt
        code = str(key(symbol))
        if code in bt.algo.securities:
            return bt.algo.securities[code]
        m = self.meta.get(code)
        if m is None:
            raise UnsupportedData(f"{code}: not a contract of any chain seen (add_option and read the chain first)")
        from .securities import Security
        sec = Security(m["symbol"], SecurityType.OPTION, None, code, "BRL", 1.0, 1.0)
        sec.symbol_properties.contract_multiplier = MULT
        sec._market = "B3"
        sec._bt = bt
        sec.fee_model = B3OptionFeeModel()
        sec.underlying = bt.algo.securities[m["underlying"]]
        sec.data_source = "brapi Pro options + Black-Scholes"
        bt.algo.securities[m["symbol"]] = sec
        if not self.model_only and code not in self.histories:
            start = (bt.day or bt.algo._time.date()).isoformat()
            try:
                rows = bt.provider.option_history(code, m["expiry"], start, m["strike"])
                self.histories[code] = {r["date"]: (r["close"], r.get("underlying_price")) for r in rows if r.get("close")}
                self.counts["histories"] += 1
            except BudgetSpent:
                self.model_only = True
                bt.note("option request budget spent: contract marks come from the Black-Scholes model")
            except Exception as e:
                bt.note(f"{code}: no history ({e}); marked by Black-Scholes")
        self.refresh_series(sec, bt.day or bt.algo._time.date())
        s = bt.series.get(code)
        if s is not None and s.dates:
            bar = TradeBar(datetime.combine(s.dates[-1], datetime.min.time()), sec.symbol, s.close[-1], s.close[-1],
                           s.close[-1], s.close[-1], 0.0)
            sec.set_market_price(bar)
        bt._pending_added.append(sec)
        return sec

    def refresh_series(self, sec, through: date):
        """(Re)build the contract's daily price series from its first session to `through`, market or model."""
        from .. import options as OM
        from .feed import SeriesData
        bt = self.bt
        code = str(key(sec.symbol))
        m = self.meta[code]
        old = bt.series.get(code)
        dates = list(old.dates) if old else []
        closes = list(old.close) if old else []
        und = bt.series.get(m["underlying"])
        if und is None:
            return
        exp = date.fromisoformat(m["expiry"])
        start = dates[-1] + timedelta(days=1) if dates else (bt.day or through)
        r = math.log1p(self.rate(through))
        for dd in und.dates[bisect_right(und.dates, start - timedelta(days=1)):]:
            if dd > through or dd > exp:
                break
            i = und.index[dd]
            _, T = OM.year_fraction(dd, exp)
            px, src = self.mark(code, dd, und.raw_close[i], max(T, 0.0), r)
            if px is None:
                continue
            dates.append(dd)
            closes.append(float(px))
        if not dates:
            return
        s = SeriesData(code, dates, closes, closes, closes, closes, [0.0] * len(dates), "BRL", code, "brapi/BS", "B3")
        bt.series[code] = s
        bt.data_ids[code] = code

    def before_session(self, d: date):
        """Extend every subscribed contract's series to session d (so fills and marks see today's price)."""
        for code in list(self.meta):
            sec = self.bt.algo.securities.get(code)
            if sec is not None and int(sec.type) == SecurityType.OPTION and (not self.bt.series.get(code) or self.bt.series[code].dates[-1] < d):
                if d <= date.fromisoformat(self.meta[code]["expiry"]):
                    self.refresh_series(sec, d)

    def chains_for_slice(self, d: date) -> dict:
        out = {}
        for k, h in self.handles.items():
            ch = self.chain_for(h, d)
            if ch is not None:
                out[h.symbol] = ch
        return out

    def expire(self, d: date):
        """Exercise / assignment / worthless expiry of contracts expiring on session d (after its close)."""
        bt = self.bt
        algo = bt.algo
        for code, m in list(self.meta.items()):
            if m["expiry"] != d.isoformat():
                continue
            sec = algo.securities.get(code)
            if sec is None or not sec.holdings.invested:
                continue
            q = sec.holdings.quantity
            und = self.underlying_data(m["underlying"], d)
            if und is None:
                continue
            adj, nominal = und
            K = m["strike"]
            intrinsic = max(0.0, nominal - K) if m["side"] == "call" else max(0.0, K - nominal)
            usec = algo.securities.get(m["underlying"])
            bt.option_settlement(sec, usec, q, K, intrinsic, adj / nominal if nominal else 1.0, m["side"])


class BudgetSpent(LookupError):
    pass


def _monthly_set(listed: list[str]) -> set:
    """The monthly expiries among the listed dates (third Friday from May 2021, third Monday before)."""
    from ..sources.brapi_options_hist import monthly_expiry
    out = set()
    for ym in sorted({e[:7] for e in listed}):
        m = monthly_expiry(listed, int(ym[:4]), int(ym[5:7]))
        if m:
            out.add(m)
    return out
