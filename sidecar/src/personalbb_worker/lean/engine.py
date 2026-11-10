"""The daily backtest loop behind QCAlgorithm.

Timeline of a session d (times from the primary market's hours; US 09:30–16:00, B3 10:00–17:00):
  pre-open   universe selection, on_securities_changed, scheduled events before the open. Prices = last close.
  open       every security with a bar on d is priced at its OPEN; queued market and market-on-open orders fill at
             that open.
  morning    scheduled events before 12:00: market orders fill immediately at the open price (the only price known).
  afternoon  scheduled events from 12:00 to the close: market orders fill at d's CLOSE (decided before it is known).
  close      the bar of d is revealed (indicators, consolidators); resting limit / stop / stop-limit / trailing /
             limit-if-touched orders are checked against d's high/low (an order already resting at the open may fill
             at a gap open), market-on-close and afternoon orders fill at the close; then on_data(slice), the
             framework (alpha → portfolio construction → risk → execution), events at/after the close and
             on_end_of_day. Market orders placed now fill at the NEXT session's open (fill="open", default, no
             look-ahead) or immediately at this close (fill="close": same-bar close, optimistic).
Securities without a bar on d keep their last price; a security is filled forward (same bar repeated) on a
session where another security of its market traded.

Buying power is checked when an order is placed, at the current price (LEAN's margin model: initial margin =
|value| / leverage; leverage 2 for equities in a margin account, 1 in a cash account and for crypto, 50 for forex).
Orders during warm-up are ignored. Fees per orders.py; slippage only when the strategy sets a slippage model.
Prices are adjusted for splits and dividends (feed.py), so there are no split/dividend events and no cash dividends.
"""

import math
import sys
import time as _time
import traceback
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta

from . import indicators as I
from .data import QuoteBar, Slice, TradeBar
from .enums import (AccountType, OrderDirection, OrderStatus, OrderType, Resolution, SecurityType, TimeInForce)
from .iotime import TimedProvider
from .framework import (EqualWeightingPortfolioConstructionModel, ImmediateExecutionModel, Insight, SecurityChanges,
                        call_model)
from .naming import hook
from .orders import OrderEvent, OrderFee, OrderFeeParameters, OrderTicket, Order, auto_fee_model
from .scheduling import HOURS, Calendar
from .securities import CashAmount, Security, default_leverage, default_lot
from .symbols import Symbol, UnsupportedData, as_symbol, key, personalbb_id

MAX_LOGS = 2000
MAX_ORDERS = 5000
MAX_CHART_POINTS = 4000
MAX_HOLDING_SERIES = 25
NOON = time(12, 0)


class AlgorithmQuit(Exception):
    pass


def _dt(d: date, t: time = time(0, 0)) -> datetime:
    return datetime.combine(d, t)


def _iso(t) -> str:
    return t.isoformat(sep=" ", timespec="minutes") if isinstance(t, datetime) else str(t)


class Backtest:
    def __init__(self, algo, params: dict, provider, progress=None, deadline_s: float | None = 600.0):
        self.algo = algo
        self.p = dict(params or {})
        # data loading is timed apart (iotime.py): the limit counts the strategy's own time, not downloads
        self.provider = provider if isinstance(provider, TimedProvider) else TimedProvider(provider)
        self.progress = progress
        self._t0 = _time.monotonic()
        self.deadline_s = deadline_s or None
        self.fill_mode = (self.p.get("fill") or "open").lower()
        self.fees_mode = (self.p.get("fees") or "auto").lower()
        self.subst = {str(k).upper(): str(v).upper() for k, v in (self.p.get("symbols") or {}).items() if v}
        self.series = {}
        self.data_ids = {}
        self.notes: list[str] = []
        self._noted = set()
        self.logs: list[tuple] = []
        self.logs_dropped = 0
        self.charts: dict[str, dict[str, dict]] = {}
        self.orders: dict[int, Order] = {}
        self.tickets: dict[int, OrderTicket] = {}
        self._next_id = 0
        self.fills: list[dict] = []
        self.trades: list[dict] = []
        self._open_trade: dict[str, dict] = {}
        self.consolidators: dict = {}
        self.indicators: dict = {}
        self.phase = "init"
        self.day: date | None = None
        self.quit_requested = False
        self.cal: list[date] = []
        self._calendar = Calendar([])
        self._pending_added = []
        self._pending_removed = []
        self._universe_members: dict[int, set] = {}
        self.equity_dates: list[str] = []
        self.equity: list[float] = []
        self.cash_series: list[float] = []
        self.weights: dict[str, list] = {}
        self.primary = "US"
        self.status = "running"
        self._options = None             # lean/options_b3.OptionBook once add_option is called
        self._cal_extra: dict = {}       # universe candidates' series: they shape the session calendar
        self._coarse_cache: dict = {}
        self._facts: dict = {}
        self._pool_members: dict = {}
        self._warm_logged = False
        self._warm_done = False

    # ================================================================ logging and charts
    def note(self, msg: str):
        if msg not in self._noted:
            self._noted.add(msg)
            self.notes.append(msg)
            self.log("warn", msg)

    def log(self, level: str, msg: str):
        if len(self.logs) >= MAX_LOGS:
            self.logs_dropped += 1
            if len(self.logs) == MAX_LOGS:
                self.logs.append((_iso(self.algo._time), "warn", "log limit reached: later messages dropped"))
            return
        self.logs.append((_iso(self.algo._time), level, msg[:2000]))

    def plot(self, chart: str, series: str, value: float):
        if not math.isfinite(value):
            return
        s = self.charts.setdefault(chart, {}).setdefault(series, {})
        k = self.day.isoformat() if self.day else self.algo._time.date().isoformat()
        if k in s or len(s) < MAX_CHART_POINTS:
            s[k] = value

    # ================================================================ securities and data
    def data_id(self, ticker: str, st, market) -> str:
        t = str(ticker).upper()
        if t in self.subst:
            return self.subst[t]
        return personalbb_id(t, st, market)

    def add_security(self, ticker, st, resolution, market, leverage):
        algo = self.algo
        sym = ticker if isinstance(ticker, Symbol) else Symbol(ticker, st, market)
        existing = algo.securities.get(sym)
        if existing is not None:
            existing.is_tradable = True
            return existing
        did = self.data_id(sym.value, st, market or sym.id.market)
        if resolution is not None and int(resolution) < int(Resolution.DAILY):
            self.note(f"{sym.value}: {str(resolution).lower()} resolution requested — this engine runs on DAILY bars "
                      "(intraday logic sees one bar per session)")
        series = None
        try:
            series = self.provider.load(did)
        except LookupError as e:
            self.note(f"{sym.value}: no data ({e}) — the security never trades")
        if sym.value != did.split(".")[0] and sym.value in self.subst:
            self.note(f"{sym.value} runs on {did} data (symbol substitution)")
        cur = series.currency if series else "USD"
        lev = leverage if leverage is not None else (algo.universe_settings.leverage or default_leverage(st, algo._account_type))
        sec = Security(sym, st, resolution if resolution is not None else Resolution.DAILY, did, cur, float(lev),
                       default_lot(st))
        sec._market = series.market if series else "US"
        sec._bt = self
        sec.data_source = series.source if series else ""
        sec.name = (series.name if series else None) or sym.value
        algo.securities[sym] = sec
        if series:
            self.series[key(sym)] = series
            self.data_ids[key(sym)] = did
            if self.phase != "init":
                self._rebuild_calendar()
                end = self._visible_end(key(sym))
                if end > 0:   # seeded with its last known bar (LEAN seeds securities added during the run)
                    sec.set_market_price(self._make_bar(key(sym), series, end - 1))
        init = algo._security_initializer
        if init is not None:
            f = hook(init, "initialize") if not callable(init) or hasattr(init, "initialize") else init
            (f or init)(sec)
        self._pending_added.append(sec)
        return sec

    def remove_security(self, symbol, liquidate=True):
        algo = self.algo
        sec = algo.securities.get(symbol)
        if sec is None:
            return False
        if liquidate and sec.holdings.invested:
            algo.liquidate(sec.symbol, "Removed from universe")
        sec.is_tradable = False
        self._pending_removed.append(sec)
        return True

    def _rebuild_calendar(self):
        ds = set()
        for s in list(self.series.values()) + list(self._cal_extra.values()):
            ds.update(s.dates)
        self.cal = sorted(ds)
        self._calendar = Calendar(self.cal)
        self.algo.__dict__["_calendar"] = self._calendar

    def _bar(self, k, d: date, ffill=False):
        s = self.series.get(k)
        if s is None:
            return None
        i = s.index.get(d)
        if i is None:
            if not ffill:
                return None
            j = bisect_right(s.dates, d) - 1
            if j < 0:
                return None
            o = h = lo = c = s.close[j]
            b = TradeBar(_dt(d), self.algo.securities[k].symbol, o, h, lo, c, 0.0)
            b.is_fill_forward = True
            b.end_time = _dt(d, HOURS.get(s.market, HOURS["US"])[1])
            return b
        return self._make_bar(k, s, i)

    def _make_bar(self, k, s, i):
        d = s.dates[i]
        sec = self.algo.securities.get(k)
        b = TradeBar(_dt(d), sec.symbol if sec is not None else as_symbol(k), s.open[i], s.high[i], s.low[i], s.close[i], s.volume[i])
        b.end_time = _dt(d, HOURS.get(s.market, HOURS["US"])[1])
        b.is_fill_forward = False
        return b

    def _visible_end(self, k) -> int:
        """Bars of security k visible now: before today, plus today's once the close has been revealed."""
        s = self.series.get(k)
        if s is None:
            return 0
        if self.day is None:
            d = self.algo._time.date()
            return bisect_left(s.dates, d)
        return bisect_right(s.dates, self.day) if self.phase in ("close", "post") else bisect_left(s.dates, self.day)

    def bars_before(self, symbol, n: int):
        k = key(symbol)
        s = self.series.get(k)
        if s is None:
            sec = self.algo.securities.get(symbol)
            if sec is None:
                self._load_extra(symbol)
                s = self.series.get(k)
            if s is None:
                return []
        end = self._visible_end(k)
        return [self._make_bar(k, s, i) for i in range(max(0, end - int(n)), end)]

    def _load_extra(self, symbol):
        """History of a symbol that is not subscribed (LEAN allows it)."""
        sym = as_symbol(symbol)
        k = key(sym)
        try:
            did = self.data_id(sym.value, sym.security_type, sym.id.market)
            self.series[k] = self.provider.load(did)
        except (LookupError, UnsupportedData) as e:
            self.note(f"history({sym.value}): {e}")

    # ================================================================ options
    def option_book(self):
        if self._options is None:
            from .options_b3 import OptionBook
            self._options = OptionBook(self)
            setb = getattr(self.provider, "set_option_budget", None)
            if setb is not None:
                setb(int(self.p.get("option_requests") or 120))
        return self._options

    def option_settlement(self, sec, usec, q, K, intrinsic, factor, side):
        """Close an expiring option position: physical delivery at the strike (mapped into the adjusted price space by
        `factor`) when ITM and the underlying is subscribed, cash at intrinsic otherwise, worthless when OTM."""
        from .options_b3 import MULT
        algo = self.algo
        kind = "Expired"
        if intrinsic > 0 and usec is not None:
            shares = q * MULT * (1 if side == "call" else -1)
            k_adj = K * factor
            fee = abs(shares) * K * 0.0003
            before = usec.holdings.quantity
            algo.portfolio._adjust_cash(-shares * k_adj - fee)
            realized = usec.holdings.apply_fill(shares, k_adj, fee)
            self._trade_update(usec, before, shares, k_adj, fee, realized)
            self._record_settlement(usec, shares, k_adj, fee, "Assignment" if q < 0 else "OptionExercise")
            kind = "Assignment" if q < 0 else "OptionExercise"
            close_px = 0.0
        elif intrinsic > 0:
            close_px = intrinsic
            kind = "CashSettlement"
        else:
            close_px = 0.0
        before = sec.holdings.quantity
        algo.portfolio._adjust_cash(q * close_px * MULT)
        realized = sec.holdings.apply_fill(-q, close_px, 0.0)
        self._trade_update(sec, before, -q, close_px, 0.0, realized)
        self._record_settlement(sec, -q, close_px, 0.0, kind)
        sec.price = close_px
        sec.is_tradable = False

    def _record_settlement(self, sec, qty, px, fee, kind):
        from .enums import OrderType as OT
        self._next_id += 1
        o = Order(self._next_id, sec.symbol, qty, OT.OPTION_EXERCISE, self.algo._time, kind)
        o.status = OrderStatus.FILLED
        o.price = px
        self.orders[o.id] = o
        self.tickets[o.id] = OrderTicket(o, self)
        self.tickets[o.id].quantity_filled = qty
        self.tickets[o.id].average_fill_price = px
        mult = sec.symbol_properties.contract_multiplier
        self.fills.append({"id": o.id, "time": _iso(self.algo._time), "fill_time": _iso(self.algo._time), "symbol": str(sec.symbol),
                           "type": kind, "quantity": qty, "price": px, "fee": fee, "value": qty * px * mult, "tag": kind,
                           "status": "Filled"})
        ev = self._event(o, OrderStatus.FILLED, px, qty, fee, kind)
        ev.is_assignment = kind == "Assignment"

    # ================================================================ universes and fundamentals
    def pool_name(self, pool=None) -> str:
        p = (pool or self.p.get("universe") or getattr(self.algo.universe_settings, "pool", None) or "").upper()
        if p:
            return p
        cur = (self.p.get("currency") or self.algo._explicit_currency or "").upper()
        return "IBOV" if cur == "BRL" else "US100"

    def provider_series(self, data_id):
        try:
            return self.provider.load(data_id)
        except LookupError:
            return None

    def pool_members(self, pool: str, when) -> list:
        """[(ticker, data_id)] of a candidate pool on a date (cached per month for B3PIT, once for the others)."""
        from . import universes as U
        k = (pool, when.strftime("%Y-%m") if pool == "B3PIT" else "")
        if k in self._pool_members:
            return self._pool_members[k]
        if pool == "US100":
            rows = list(self.provider.pool(pool, when.date().isoformat()))
            self.note("universe US100: a fixed list of today's large US companies — survivorship bias (past members that "
                      "left or were delisted are absent)")
        else:
            rows = list(self.provider.pool(pool, when.date().isoformat()))
            if pool in U.B3_POOLS:
                self.note(f"universe {pool}: B3's composition of TODAY (MEMB) applied to the whole backtest — survivorship "
                          "and look-ahead in membership")
            elif pool == "B3PIT":
                self.note("universe B3PIT: CVM point-in-time listed companies priced from local bars (pitshares); "
                          "delisted names count only where their prices exist locally (COTAHIST)")
        self._pool_members[k] = rows
        return rows

    def universe_candidates(self, pool, when) -> list:
        """Fundamental objects (coarse fields set, fine fields lazy) of the pool's priced members before session `when`."""
        from .universes import coarse_for
        name = self.pool_name(pool)
        ck = (name, when.date())
        if ck in self._coarse_cache:
            return self._coarse_cache[ck]
        out = []
        missing = []
        for t, did in self.pool_members(name, when):
            s = self.provider_series(did)
            if s is None:
                missing.append(t)
                continue
            if did not in self._cal_extra:
                self._cal_extra[did] = s
                if self.phase != "init":
                    self._rebuild_calendar()
            c = coarse_for(self, t, did, when)
            if c is not None:
                out.append(c)
        if missing:
            self.note(f"universe {name}: no prices for {len(missing)} member(s) ({', '.join(missing[:8])}{' …' if len(missing) > 8 else ''})")
        self._coarse_cache = {ck: out}
        return out

    def etf_constituents(self, etf: str, when):
        from . import universes as U
        e = etf.upper().replace(".US", "")
        if e in U.US_ETF_POOL:
            self.note(f"ETF {e}: constituents approximated by the US100 pool, without weights")
            return [(t, None) for t, _ in self.pool_members("US100", when)]
        idx = U.B3_ETF_INDEX.get(e)
        if idx is None:
            return None
        rows = self.provider.etf_weights(idx)
        self.note(f"ETF {e}: constituents and weights of {idx} as published by B3 TODAY (MEMB) — survivorship / look-ahead")
        return rows

    def facts_for(self, ticker: str, data_id: str):
        k = data_id.upper()
        if k not in self._facts:
            try:
                self._facts[k] = self.provider.facts(ticker, data_id, self)
            except Exception as e:  # a source failure leaves the company without fundamentals, not the run
                self.note(f"fundamentals {ticker}: {e}")
                self._facts[k] = None
        return self._facts[k]

    def fundamental_of(self, symbol):
        from .fundamentals import Fundamental
        sym = as_symbol(symbol)
        k = key(sym)
        sec = self.algo.securities.get(sym)
        did = sec.data_id if sec is not None else self.data_id(sym.value, sym.security_type, sym.id.market)
        s = self.provider_series(did)
        t = self.algo._time
        price = raw = float("nan")
        vol = 0.0
        if s is not None:
            end = self._visible_end(k) if k in self.series else bisect_right(s.dates, t.date()) - (0 if self.phase in ("close", "post") else 1)
            i = min(end, len(s.dates)) - 1
            if i >= 0:
                price, raw, vol = s.close[i], s.raw_close[i], s.volume[i]
        return Fundamental(sym, t, price, vol, self.facts_for(sym.value, did), raw_price=raw,
                           first_trade=s.dates[0] if s is not None and s.dates else None)

    # ================================================================ history
    def history(self, *args, **kw):
        from .frame import history_frame
        a = list(args)
        data_type = None
        if a and isinstance(a[0], type):
            data_type = a.pop(0)
        symbols = None
        if a and not isinstance(a[0], (int, timedelta, datetime, date)) or (a and hasattr(a[0], "owner")):
            symbols = a.pop(0)
        symbols = kw.get("symbols", kw.get("tickers", symbols))
        all_slices = symbols is None and data_type is None
        if symbols is None:
            symbols = [s.symbol for s in self.algo.securities.values()]
        single = not isinstance(symbols, (list, tuple, set)) and not hasattr(symbols, "keys")
        if hasattr(symbols, "keys") and not isinstance(symbols, (list, tuple)):
            symbols = list(symbols.keys)
        syms = [symbols] if single else list(symbols)
        span = a.pop(0) if a else kw.get("periods", kw.get("period", kw.get("start")))
        end = a.pop(0) if a and isinstance(a[0], (datetime, date)) else kw.get("end")
        res = a.pop(0) if a else kw.get("resolution")
        if res is not None and hasattr(res, "owner") and int(res) < int(Resolution.DAILY):
            self.note(f"history at {str(res).lower()} resolution served with DAILY bars")
        rows = []
        bars_by_sym = {}
        for sym in syms:
            if isinstance(sym, str) or isinstance(sym, Symbol):
                pass
            k = key(sym)
            if k not in self.series:
                self._load_extra(sym)
            s = self.series.get(k)
            if s is None:
                continue
            vis = self._visible_end(k)
            if isinstance(span, int) and not hasattr(span, "owner"):
                lo, hi = max(0, vis - int(span)), vis
            else:
                now = self.algo._time
                if isinstance(span, timedelta):
                    t0 = now - span
                    lo = bisect_right(s.dates, t0.date())
                    hi = vis
                else:
                    sd = span.date() if isinstance(span, datetime) else span
                    ed = end.date() if isinstance(end, datetime) else end
                    lo = bisect_left(s.dates, sd) if sd else 0
                    hi = min(vis, bisect_right(s.dates, ed)) if ed else vis
            sym_obj = self.algo.securities[k].symbol if k in self.algo.securities else as_symbol(sym)
            bars = [self._make_bar_for(sym_obj, s, i) for i in range(lo, hi)]
            bars_by_sym[k] = bars
            for b in bars:
                rows.append((sym_obj, b.end_time, b.open, b.high, b.low, b.close, b.volume))
        if all_slices:  # history(periods, resolution) over every subscription: LEAN returns Slices
            per = {}
            for bs in bars_by_sym.values():
                for b in bs:
                    per.setdefault(b.end_time, []).append(b)
            return [Slice(t, per[t]) for t in sorted(per)]
        if data_type is not None:
            if single:
                out = bars_by_sym.get(key(symbols), [])
                return [QuoteBar.from_trade(b) for b in out] if issubclass(data_type, QuoteBar) else out
            times = sorted({b.end_time for bs in bars_by_sym.values() for b in bs})
            per = {}
            for bs in bars_by_sym.values():
                for b in bs:
                    per.setdefault(b.end_time, []).append(b)
            from .data import TradeBars
            out = []
            for t in times:
                tb = TradeBars()
                for b in per[t]:
                    tb[b.symbol] = b
                out.append(tb)
            return out
        return history_frame(rows)

    def _make_bar_for(self, sym, s, i):
        d = s.dates[i]
        b = TradeBar(_dt(d), sym, s.open[i], s.high[i], s.low[i], s.close[i], s.volume[i])
        b.end_time = _dt(d, HOURS.get(s.market, HOURS["US"])[1])
        return b

    # ================================================================ indicators
    def register_indicator(self, symbol, ind, resolution, selector):
        if isinstance(resolution, timedelta) and resolution > timedelta(days=1):
            from .consolidators import TradeBarConsolidator
            cons = TradeBarConsolidator(resolution)
            cons.data_consolidated += lambda s, bar: self._feed_one(ind, bar, selector)
            self.consolidators.setdefault(key(symbol), []).append(cons)
            return
        if resolution is not None and hasattr(resolution, "owner") and int(resolution) < int(Resolution.DAILY):
            self.note("indicators on intraday resolution are updated with daily bars")
        self.indicators.setdefault(key(symbol), []).append((ind, selector))

    def unregister_indicator(self, ind):
        for k, lst in self.indicators.items():
            self.indicators[k] = [(i, s) for i, s in lst if i is not ind]

    def _feed_one(self, ind, bar, selector):
        x = selector(bar) if callable(selector) else bar
        if x is None:
            return
        if isinstance(x, (int, float)):
            x = I.IndicatorDataPoint(bar.end_time, float(x), bar.symbol)
        I.drive(ind, x)

    # ================================================================ orders
    def estimate_fee(self, sec, qty) -> float:
        o = Order(0, sec.symbol, qty, OrderType.MARKET, self.algo._time)
        return self._fee(sec, o)

    def _fee(self, sec, o) -> float:
        model = sec.fee_model
        if model is None:
            if self.fees_mode == "zero":
                return 0.0
            model = auto_fee_model(getattr(sec, "_market", "US"))
        f = hook(model, "get_order_fee")
        if f is None:
            return 0.0
        fee = f(OrderFeeParameters(sec, o))
        v = getattr(fee, "value", fee)
        amt = getattr(v, "amount", v)
        try:
            return abs(float(amt))
        except (TypeError, ValueError):
            return 0.0

    def _event(self, o, status, px=0.0, qty=0.0, fee=0.0, msg=""):
        ev = OrderEvent(o.id, o.symbol, self.algo._time, status, o.direction, px, qty, OrderFee(CashAmount(fee)), msg)
        ev.quantity = o.quantity
        ev.limit_price, ev.stop_price = o.limit_price, o.stop_price
        t = self.tickets.get(o.id)
        ev.ticket = t
        if t is not None:
            t.order_events.append(ev)
        from .algorithm import QCAlgorithm
        f = hook(self.algo, "on_order_event", QCAlgorithm)
        if f is not None:
            f(ev)
        ex = self.algo._execution
        g = hook(ex, "on_order_event") if ex is not None else None
        if g is not None:
            g(self.algo, ev)
        return ev

    def _invalid(self, o, msg):
        o.status = OrderStatus.INVALID
        self.log("warn", f"order {o.id} {o.symbol} {o.quantity:g} rejected: {msg}")
        self._event(o, OrderStatus.INVALID, msg=msg)

    def submit(self, o: Order) -> OrderTicket:
        algo = self.algo
        self._next_id += 1
        o.id = self._next_id
        o.time = o.created_time = algo._time
        t = OrderTicket(o, self)
        self.orders[o.id] = o
        self.tickets[o.id] = t
        sec = algo.securities[o.symbol]
        if algo._warming_up:
            o.status = OrderStatus.INVALID
            if not self._warm_logged:
                self._warm_logged = True
                self.log("warn", "orders placed during warm-up are ignored")
            return t
        if o.quantity == 0:
            self._invalid(o, "zero quantity")
            return t
        if not sec.price:
            self._invalid(o, f"{o.symbol} has no price yet (no data before {algo._time:%Y-%m-%d})")
            return t
        if not sec.is_tradable and not sec.holdings.invested:
            self._invalid(o, f"{o.symbol} is not tradable")
            return t
        pending = sum(x.quantity - self.tickets[x.id].quantity_filled for x in self._open_orders(o.symbol) if x.id != o.id)
        held = sec.holdings.quantity + pending
        if int(algo._account_type) == AccountType.CASH and held + o.quantity < -1e-9 and int(sec.type) != SecurityType.FOREX:
            self._invalid(o, "short selling is not allowed in a cash account")
            return t
        lev = max(sec.leverage, 1e-9)
        added = (abs(held + o.quantity) - abs(held)) * sec.price * sec.symbol_properties.contract_multiplier / lev
        if added > 0:
            committed = 0.0
            for x in self._open_orders():
                if x.id == o.id:
                    continue
                s2 = algo.securities[x.symbol]
                h2 = s2.holdings.quantity
                committed += max(0.0, (abs(h2 + x.quantity) - abs(h2)) * s2.price / max(s2.leverage, 1e-9))
            remaining = algo.portfolio.margin_remaining - committed
            if added > remaining * 1.0001 + 1e-6:
                self._invalid(o, f"insufficient buying power (needs {added:,.2f}, has {remaining:,.2f})")
                return t
        o.status = OrderStatus.SUBMITTED
        o._day = self.day
        o._phase = self.phase
        o._hw = None
        self._event(o, OrderStatus.SUBMITTED)
        ph = self.phase
        if o.type == OrderType.MARKET:
            if ph == "am" or (ph in ("close", "post") and self.fill_mode == "close"):
                self._fill(o, sec.price)
            elif ph == "pm":
                o._fill_at, o._min_day = "close", self.day
            elif ph in ("pre", "init", "open"):
                o._fill_at, o._min_day = "open", self.day
            else:
                o._fill_at, o._min_day = "open", self._next_day(self.day)
        elif o.type == OrderType.MARKET_ON_OPEN:
            o._fill_at, o._min_day = "open", (self.day if ph in ("pre", "init") else self._next_day(self.day))
        elif o.type == OrderType.MARKET_ON_CLOSE:
            o._fill_at, o._min_day = "close", (self.day if ph in ("pre", "init", "open", "am", "pm") else self._next_day(self.day))
        else:
            o._fill_at = "rest"
            o._min_day = self.day if ph in ("pre", "init", "open", "am", "pm") else self._next_day(self.day)
            if o.type == OrderType.TRAILING_STOP and o.stop_price is None:
                o.stop_price = self._trail_from(o, sec.price)
        return t

    @staticmethod
    def _trail_from(o, ref):
        amt = o.trailing_amount or 0.0
        if o.quantity < 0:
            return ref * (1 - amt) if o.trailing_as_percentage else ref - amt
        return ref * (1 + amt) if o.trailing_as_percentage else ref + amt

    def _next_day(self, d):
        if d is None:
            return None
        return d + timedelta(days=1)

    def _open_orders(self, symbol=None):
        live = (OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED, OrderStatus.UPDATE_SUBMITTED, OrderStatus.NEW)
        return [o for o in self.orders.values() if o.status in live and (symbol is None or o.symbol == symbol)]

    def cancel(self, oid, tag=""):
        o = self.orders.get(int(oid))
        if o is None or o not in self._open_orders():
            from .orders import OrderResponse
            return OrderResponse(False, "order not open")
        o.status = OrderStatus.CANCELED
        o.canceled_time = self.algo._time
        if tag:
            o.tag = tag
        self._event(o, OrderStatus.CANCELED)
        from .orders import OrderResponse
        return OrderResponse(True)

    def update(self, oid, fields):
        from .orders import OrderResponse
        o = self.orders.get(int(oid))
        if o is None or o not in self._open_orders():
            return OrderResponse(False, "order not open")
        for name in ("quantity", "limit_price", "stop_price", "trigger_price", "trailing_amount", "tag"):
            v = getattr(fields, name, None)
            if v is not None:
                setattr(o, name, float(v) if name != "tag" else v)
        o.last_update_time = self.algo._time
        self._event(o, OrderStatus.UPDATE_SUBMITTED)
        o.status = OrderStatus.SUBMITTED
        return OrderResponse(True)

    def _fill(self, o, px):
        algo = self.algo
        sec = algo.securities[o.symbol]
        t = self.tickets[o.id]
        qty = o.quantity - t.quantity_filled
        if qty == 0:
            o.status = OrderStatus.FILLED
            return
        if sec.slippage_model is not None:
            f = hook(sec.slippage_model, "get_slippage_approximation")
            if f is not None:
                try:
                    slip = float(f(sec, o) or 0.0)
                except Exception:
                    slip = 0.0
                px = px + slip if qty > 0 else px - slip
        saved = sec.price
        sec.price = px
        fee = self._fee(sec, o)
        sec.price = saved
        mult = sec.symbol_properties.contract_multiplier
        h = sec.holdings
        before = h.quantity
        algo.portfolio._adjust_cash(-qty * px * mult - fee)
        realized = h.apply_fill(qty, px, fee)
        t.average_fill_price = (t.average_fill_price * t.quantity_filled + px * qty) / (t.quantity_filled + qty)
        t.quantity_filled += qty
        o.status = OrderStatus.FILLED
        o.last_fill_time = algo._time
        o.price = px
        self._trade_update(sec, before, qty, px, fee, realized)
        if len(self.fills) < MAX_ORDERS:
            self.fills.append({"id": o.id, "time": _iso(o.created_time), "fill_time": _iso(algo._time), "symbol": str(o.symbol),
                               "type": str(o.type), "quantity": qty, "price": px, "fee": fee, "value": qty * px * mult,
                               "tag": o.tag, "status": "Filled"})
        self._event(o, OrderStatus.FILLED, px, qty, fee)

    def _trade_update(self, sec, before, qty, px, fee, realized):
        k = key(sec.symbol)
        after = before + qty
        tr = self._open_trade.get(k)
        if tr is not None:
            tr["fees"] += fee
            tr["pnl"] += realized
        if before == 0 or (tr is None):
            tr = {"symbol": k, "entry_time": _iso(self.algo._time), "direction": 1 if qty > 0 else -1, "entry_qty": 0.0,
                  "entry_value": 0.0, "exit_qty": 0.0, "exit_value": 0.0, "fees": fee if tr is None else 0.0, "pnl": 0.0,
                  "max_qty": 0.0}
            self._open_trade[k] = tr
        if (before >= 0 and qty > 0) or (before <= 0 and qty < 0):
            tr["entry_qty"] += abs(qty)
            tr["entry_value"] += abs(qty) * px
            tr["max_qty"] = max(tr["max_qty"], abs(after))
            return
        closed = min(abs(qty), abs(before))
        tr["exit_qty"] += closed
        tr["exit_value"] += closed * px
        if after == 0 or (before > 0) != (after > 0):
            self._close_trade(k, tr)
            if after != 0:
                self._open_trade[k] = {"symbol": k, "entry_time": _iso(self.algo._time), "direction": 1 if after > 0 else -1,
                                       "entry_qty": abs(after), "entry_value": abs(after) * px, "exit_qty": 0.0,
                                       "exit_value": 0.0, "fees": 0.0, "pnl": 0.0, "max_qty": abs(after)}

    def _close_trade(self, k, tr, open_=False):
        self._open_trade.pop(k, None)
        sec = self.algo.securities[k]
        entry_px = tr["entry_value"] / tr["entry_qty"] if tr["entry_qty"] else 0.0
        if open_:
            exit_px = sec.price
            pnl = tr["pnl"] + (exit_px - sec.holdings.average_price) * sec.holdings.quantity
        else:
            exit_px = tr["exit_value"] / tr["exit_qty"] if tr["exit_qty"] else 0.0
            pnl = tr["pnl"]
        t0 = datetime.fromisoformat(tr["entry_time"])
        self.trades.append({"symbol": k, "direction": "Long" if tr["direction"] > 0 else "Short",
                            "entry_time": tr["entry_time"], "exit_time": _iso(self.algo._time), "quantity": tr["max_qty"],
                            "entry_price": entry_px, "exit_price": exit_px, "pnl": pnl, "fees": tr["fees"],
                            "net": pnl - tr["fees"], "days": (self.algo._time - t0).days, "open": open_,
                            "return": (pnl / (entry_px * tr["max_qty"])) if entry_px and tr["max_qty"] else None})

    # ---- fills by phase
    def _fill_queued(self, d: date, when: str):
        for o in list(self._open_orders()):
            if getattr(o, "_fill_at", None) != when or (o._min_day is not None and o._min_day > d):
                continue
            k = key(o.symbol)
            s = self.series.get(k)
            if s is None or d not in s.index:
                continue
            i = s.index[d]
            self._fill(o, s.open[i] if when == "open" else s.close[i])

    def _fill_resting(self, d: date):
        for o in list(self._open_orders()):
            if getattr(o, "_fill_at", None) != "rest" or (o._min_day is not None and o._min_day > d):
                continue
            k = key(o.symbol)
            s = self.series.get(k)
            if s is None or d not in s.index:
                continue
            i = s.index[d]
            op, hi, lo, cl = s.open[i], s.high[i], s.low[i], s.close[i]
            # resting since before this session's open (placed on an earlier day, or pre-open today): a gap open fills
            gap = o._day is None or o._day < d or (o._day == d and o._phase in ("pre", "init"))
            px = self._resting_price(o, op, hi, lo, cl, gap)
            if px is not None:
                self._fill(o, px)
            elif o.type == OrderType.TRAILING_STOP:
                ref = hi if o.quantity < 0 else lo
                new = self._trail_from(o, ref)
                o.stop_price = max(o.stop_price, new) if o.quantity < 0 else min(o.stop_price, new)

    @staticmethod
    def _resting_price(o, op, hi, lo, cl, gap):
        buy = o.quantity > 0
        L, S = o.limit_price, o.stop_price
        if o.type == OrderType.LIMIT:
            if buy and lo <= L:
                return min(op, L) if gap else L
            if not buy and hi >= L:
                return max(op, L) if gap else L
            return None
        if o.type in (OrderType.STOP_MARKET, OrderType.TRAILING_STOP):
            if buy and hi >= S:
                return max(op, S) if gap else S
            if not buy and lo <= S:
                return min(op, S) if gap else S
            return None
        if o.type == OrderType.STOP_LIMIT:
            if not o.stop_triggered:
                if (buy and hi >= S) or (not buy and lo <= S):
                    o.stop_triggered = True
                else:
                    return None
            if buy:
                cand = max(op, S) if gap else S
                return cand if cand <= L else (L if lo <= L else None)
            cand = min(op, S) if gap else S
            return cand if cand >= L else (L if hi >= L else None)
        if o.type == OrderType.LIMIT_IF_TOUCHED:
            T = o.trigger_price
            if not o.trigger_touched:
                if (buy and lo <= T) or (not buy and hi >= T):
                    o.trigger_touched = True
                else:
                    return None
            if buy and lo <= L:
                return min(op, L) if gap and op <= L else L
            if not buy and hi >= L:
                return max(op, L) if gap and op >= L else L
            return None
        return None

    # ================================================================ insights and framework
    def register_insights(self, insights, source):
        algo = self.algo
        now = algo._time
        for ins in insights:
            if ins is None:
                continue
            ins.generated_time_utc = now
            if ins.source_model is None:
                ins.source_model = source
            if ins.close_time_utc is None:
                if ins.bars and self.cal:
                    j = bisect_right(self.cal, now.date()) - 1 + ins.bars
                    ins.close_time_utc = _dt(self.cal[j], now.time()) if j < len(self.cal) else now + ins.period
                else:
                    ins.close_time_utc = now + ins.period
            sec = algo.securities.get(ins.symbol)
            ins.reference_value = sec.price if sec is not None else 0.0
            algo.insights.add(ins)
        if insights and len(algo.insights_generated):
            from .framework import GeneratedInsightsCollection
            algo.insights_generated(algo, GeneratedInsightsCollection(now, [i for i in insights if i is not None]))

    def _framework_active(self):
        a = self.algo
        return bool(a._alphas or a._pcm or a._universe_models or a._risk or a._execution or a._manual_insights)

    def _framework_step(self, slice_):
        algo = self.algo
        new = []
        for m in algo._alphas:
            r = call_model(m, "update", algo, slice_) or []
            r = [x for x in (r if isinstance(r, (list, tuple)) else list(r)) if x is not None]
            from .framework import _model_name
            self.register_insights(r, _model_name(m))
            new.extend(r)
        new.extend(algo._manual_insights)
        algo._manual_insights.clear()
        pcm = algo._pcm
        if pcm is None:
            if not algo._alphas:
                return
            from .framework import NullPortfolioConstructionModel
            pcm = algo.__dict__.setdefault("_default_pcm", NullPortfolioConstructionModel())
            self.note("no portfolio construction model set: LEAN's default (Null) creates no targets")
        targets = list(call_model(pcm, "create_targets", algo, new) or [])
        targets = [t for t in targets if t is not None]
        for r in algo._risk:
            adj = call_model(r, "manage_risk", algo, targets) or []
            if adj:
                by = {key(t.symbol): t for t in targets}
                for t in adj:
                    by[key(t.symbol)] = t
                targets = list(by.values())
        ex = algo._execution
        if ex is None:
            ex = algo.__dict__.setdefault("_default_execution", ImmediateExecutionModel())
        call_model(ex, "execute", algo, targets)

    def _announce(self):
        if not (self._pending_added or self._pending_removed):
            return
        algo = self.algo
        ch = SecurityChanges(self._pending_added, self._pending_removed)
        self._pending_added, self._pending_removed = [], []
        from .algorithm import QCAlgorithm
        f = hook(algo, "on_securities_changed", QCAlgorithm)
        models = list(algo._alphas) + [algo._pcm, algo._execution] + list(algo._risk)
        for m in models:
            if m is not None:
                call_model(m, "on_securities_changed", algo, ch)
        if f is not None:
            f(ch)

    def _universe(self, when):
        algo = self.algo
        from .universes import DynamicUniverse
        for i, m in enumerate(algo._universe_models):
            dynamic = isinstance(m, DynamicUniverse)
            if dynamic and self.phase == "init":
                m.preload(self, when)  # load the candidates' prices: they shape the session calendar
                continue
            rule = getattr(m, "date_rule", None) or (getattr(algo.universe_settings.schedule, "rule", None) if dynamic else None)
            if dynamic and rule is not None and getattr(m, "_last", None) is not None and not rule.matches(when.date(), self._calendar):
                continue
            f = hook(m, "select_symbols")
            sel = f(algo, when) if f else None
            if sel is None:
                continue
            want = {}
            for s in sel:
                sym = s if isinstance(s, Symbol) else Symbol(str(s))
                want[key(sym)] = sym
            cur = self._universe_members.setdefault(i, set())
            for k, sym in want.items():
                if k not in cur:
                    try:
                        self.add_security(sym, sym.security_type, algo.universe_settings.resolution, sym.id.market,
                                          algo.universe_settings.leverage)
                    except UnsupportedData as e:
                        self.note(f"universe: {sym.value}: {e}")
            for k in sorted(cur - set(want), key=str):  # set order varies by process (hash seed): fills must not (C12)
                self.remove_security(k, liquidate=getattr(m, "liquidate_removed", True))
            self._universe_members[i] = set(want)

    # ================================================================ the run
    def compute_seconds(self) -> float:
        """Seconds since the run started, minus the time spent loading data."""
        return _time.monotonic() - self._t0 - self.provider.io_seconds

    def _check_deadline(self):
        self.provider.check()  # iotime.DataTimeLimit past the data-loading cap
        if self.deadline_s and self.compute_seconds() > self.deadline_s:
            raise TimeoutError("backtest time limit reached")

    def _events_today(self, d):
        out = []
        for i, ev in enumerate(self.algo.schedule.events):
            if not getattr(ev, "enabled", True):
                continue
            try:
                if not ev.date_rule.matches(d, self._calendar):
                    continue
            except Exception as e:
                raise RuntimeError(f"scheduled event {ev.name}: date rule failed: {e}") from e
            tr = ev.time_rule
            tod = getattr(tr, "tod", None)
            if tod is None:
                if getattr(tr, "every", None) is not None:
                    self.note("time_rules.every(...) intraday repetition fires once per session (at the open) on daily bars")
                tod = HOURS.get(self.primary, HOURS["US"])[0]
            out.append((tod, i, ev))
        out.sort(key=lambda x: (x[0], x[1]))
        return out

    def _fire(self, d, tod, ev):
        self.algo._time = _dt(d, tod)
        cb = ev.callback
        if not callable(cb):
            return
        if _arity(cb) >= 2:
            cb(ev.name, self.algo._time)
        else:
            cb()

    def _session(self, d: date, warm: bool):
        algo = self.algo
        self.day = d
        o_t, c_t = HOURS.get(self.primary, HOURS["US"])
        algo._time = _dt(d)
        self.phase = "pre"
        self._universe(algo._time)
        self._announce()
        if self._options is not None:
            self._options.before_session(d)
        evs = self._events_today(d)
        for tod, _, ev in evs:
            if tod < o_t:
                self._fire(d, tod, ev)
        # open
        self.phase = "open"
        algo._time = _dt(d, o_t)
        for k, s in self.series.items():
            i = s.index.get(d)
            sec = algo.securities.get(k)
            if i is not None and sec is not None:
                sec.update_open(s.open[i])
        self._fill_queued(d, "open")
        self.phase = "am"
        for tod, _, ev in evs:
            if o_t <= tod < NOON and tod < c_t:
                self._fire(d, tod, ev)
        self.phase = "pm"
        for tod, _, ev in evs:
            if NOON <= tod < c_t:
                self._fire(d, tod, ev)
        # close: reveal the bars
        self.phase = "close"
        algo._time = _dt(d, c_t)
        slice_ = Slice(algo._time)
        markets_today = {s.market for s in self.series.values() if d in s.index}
        for k, s in list(self.series.items()):
            sec = algo.securities.get(k)
            if sec is None:
                continue
            bar = self._bar(k, d, ffill=(s.market in markets_today and d > s.dates[0] and sec.fill_forward))
            if bar is None:
                continue
            sec.set_market_price(bar)
            sec.local_time = algo._time
            slice_.bars[sec.symbol] = bar
            if int(sec.type) in (SecurityType.FOREX, SecurityType.CRYPTO):
                qb = QuoteBar.from_trade(bar)
                slice_.quote_bars[sec.symbol] = qb
                slice_[sec.symbol] = qb if int(sec.type) == SecurityType.FOREX else bar
            else:
                slice_[sec.symbol] = bar
            for ind, sel in list(self.indicators.get(k, [])):
                self._feed_one(ind, bar, sel)
            for cons in list(self.consolidators.get(k, [])):
                cons.update(bar)
        if self._options is not None and self._options.handles:
            for canon, ch in self._options.chains_for_slice(d).items():
                slice_.option_chains[canon] = ch
        algo.__dict__["current_slice"] = slice_
        self._fill_resting(d)
        self._fill_queued(d, "close")
        if len(slice_) or len(slice_.option_chains):
            from .algorithm import QCAlgorithm
            f = hook(algo, "on_data", QCAlgorithm)
            if f is not None:
                f(slice_)
            if self._framework_active() and not warm:
                self._framework_step(slice_)
        self.phase = "post"
        for tod, _, ev in evs:
            if tod >= c_t:
                self._fire(d, tod, ev)
        algo._time = _dt(d, c_t)
        from .algorithm import QCAlgorithm
        eod = hook(algo, "on_end_of_day", QCAlgorithm)
        if eod is not None and len(slice_):
            if _arity(eod) >= 1:
                for sec in list(algo.securities.values()):
                    if sec.symbol in slice_:
                        eod(sec.symbol)
            else:
                eod()
        if self._options is not None:
            self._options.expire(d)
        for o in self._open_orders():
            if o.time_in_force == TimeInForce.DAY and getattr(o, "_min_day", None) is not None and o._min_day <= d:
                self.cancel(o.id, "day order expired")
        if not warm:
            self._snapshot(d)

    def _snapshot(self, d):
        pf = self.algo.portfolio
        tpv = pf.total_portfolio_value
        self.equity_dates.append(d.isoformat())
        self.equity.append(tpv)
        self.cash_series.append(pf.cash)
        n = len(self.equity_dates)
        for k, sec in dict.items(self.algo.securities):
            w = sec.holdings.holdings_value / tpv if tpv else 0.0
            lst = self.weights.get(str(k))
            if lst is None:
                if w == 0:
                    continue
                lst = self.weights[str(k)] = [0.0] * (n - 1)
            lst.append(w)

    def run(self) -> dict:
        algo = self.algo
        p = self.p
        from .algorithm import QCAlgorithm
        if p.get("start"):
            algo._locked["start"] = True
            algo._start = datetime.fromisoformat(str(p["start"])[:10])
            algo._time = algo._start
        if p.get("end"):
            algo._locked["end"] = True
            algo._end = datetime.fromisoformat(str(p["end"])[:10])
        if p.get("cash") not in (None, ""):
            algo._locked["cash"] = True
            algo.portfolio.set_cash(float(p["cash"]))
        else:
            algo.portfolio.set_cash(100000.0)
        if p.get("parameters"):
            algo.set_parameters(p["parameters"])
        init = hook(algo, "initialize", QCAlgorithm)
        self.phase = "init"
        if init is not None:
            init()
        if algo._requested:
            got = ", ".join(f"{k}={v:%Y-%m-%d}" if isinstance(v, datetime) else f"{k}={v:,.2f}" for k, v in algo._requested.items())
            self.note(f"parameters override the strategy's own settings ({got})")
        self._universe(algo._time)
        if not algo.securities and not self._cal_extra:
            raise UnsupportedData("the strategy subscribes no security in initialize() (add_equity / add_forex / "
                                  "add_crypto or a manual universe)")
        if not self.series and not self._cal_extra:
            raise LookupError("no price data for any of the strategy's securities")
        self._rebuild_calendar()
        self._decide_currency()
        markets = [s.market for s in (list(self.series.values()) or list(self._cal_extra.values()))]
        self.primary = max(set(markets), key=markets.count) if markets else "US"
        last = self.cal[-1]
        # C12: the end the run was given (end parameter or set_end_date), None when open-ended: bars up to it are its
        # inputs (an open-ended run reads every bar, so a new one changes it)
        self.end_explicit = algo._end.date().isoformat() if algo._end else None
        end = algo._end.date() if algo._end else last
        end = min(end, last)
        start = algo._start.date() if algo._start else (end - timedelta(days=365))
        if start >= end and algo._locked.get("start") and not algo._locked.get("end"):
            end = last  # a start chosen after the strategy's own end date: run to the last bar
            self.end_explicit = None
            self.note(f"end date moved to the last bar ({last}): the strategy's own end is before the chosen start")
        if start > last:
            raise LookupError(f"start {start} is after the last bar available ({last})")
        algo._start = _dt(start)
        algo._end = _dt(end)
        i0 = bisect_left(self.cal, start)
        warm_from = i0
        wu = algo._warmup
        if wu is not None:
            if isinstance(wu, timedelta):
                warm_from = bisect_left(self.cal, start - wu)
            else:
                warm_from = max(0, i0 - int(wu))
        days = [d for d in self.cal[warm_from:] if d <= end]
        first_live = start
        if not any(d >= first_live for d in days):
            raise LookupError(f"no price data between {start} and {end} for the strategy's securities "
                              f"(last bar {last})")
        self.bench_id, self.bench = self._load_benchmark()
        n_live = sum(1 for d in days if d >= first_live)
        done = 0
        last_pct = -1
        warming = warm_from < i0
        algo._warming_up = warming
        d = days[0] if days else None
        idx = 0
        while d is not None:
            self._check_deadline()
            if self.quit_requested:
                self.status = "quit"
                break
            warm = d < first_live
            if not warm and not self._warm_done:
                self._warm_done = True
                algo._warming_up = False
                f = hook(algo, "on_warmup_finished", QCAlgorithm)
                if f is not None:
                    f()
            self._session(d, warm)
            if not warm:
                done += 1
                pct = int(100 * done / max(1, n_live))
                if self.progress and pct != last_pct:
                    last_pct = pct
                    self.progress(pct / 100.0)
            idx = bisect_right(self.cal, d)
            d = self.cal[idx] if idx < len(self.cal) and self.cal[idx] <= end else None
        self.phase = "post"
        f = hook(algo, "on_end_of_algorithm", QCAlgorithm)
        if f is not None:
            f()
        if self.status == "running":
            self.status = "completed"
        return self.result()

    def _decide_currency(self):
        algo = self.algo
        pf = algo.portfolio
        want = (self.p.get("currency") or algo._explicit_currency or "").upper() or None
        curs = {sec.quote_currency for k, sec in dict.items(algo.securities) if k in self.series}
        if not curs:  # a dynamic universe only: the candidates' currency
            curs = {s.currency for s in self._cal_extra.values()}
        if want is None:
            if len(curs) == 1:
                want = next(iter(curs))
            else:
                want = pf.account_currency
                if len(curs) > 1:
                    self.note(f"securities in several currencies ({', '.join(sorted(curs))}): prices are used as quoted, "
                              f"with no FX conversion into {want}")
        if want != pf.account_currency:
            cash = pf.cash
            pf.set_account_currency(want)
            pf.cash = cash
            self.note(f"account currency {want} (the securities' currency); starting cash {cash:,.2f} {want}")

    def _load_benchmark(self):
        algo = self.algo
        spec = self.p.get("benchmark") or algo._benchmark
        cur = algo.portfolio.account_currency
        cands = []
        if spec is None:
            cands = ["IBOV.IDX", "BOVA11"] if cur == "BRL" else ["SPY.US"]
        elif callable(spec) and not isinstance(spec, (str, Symbol)):
            vals = []
            for d in self.equity_dates or []:
                vals.append(spec(_dt(date.fromisoformat(d))))
            return ("custom", None)
        elif isinstance(spec, Symbol):
            try:
                cands = [self.data_id(spec.value, spec.security_type, spec.id.market)]
            except UnsupportedData as e:
                self.note(f"benchmark {spec}: {e}")
        elif hasattr(spec, "data_id"):
            cands = [spec.data_id]
        else:
            s = str(spec).upper()
            if "." in s and self.p.get("benchmark"):
                cands = [s]
            else:
                try:
                    cands = [self.data_id(s, SecurityType.EQUITY, None)]
                except UnsupportedData as e:
                    self.note(f"benchmark {s}: {e}")
        for c in cands:
            try:
                return c, self.provider.load(c)
            except LookupError as e:
                self.note(f"benchmark {c} unavailable: {e}")
        return None, None

    # ================================================================ results
    def result(self) -> dict:
        from .. import perfstats
        algo = self.algo
        for k, tr in list(self._open_trade.items()):
            self._close_trade(k, tr, open_=True)
        dates, eq = self.equity_dates, self.equity
        out = {"status": self.status, "algorithm": type(algo).__name__, "name": algo._name,
               "start": algo._start.date().isoformat() if algo._start else None,
               "end": algo._end.date().isoformat() if algo._end else None,
               "cash": eq[0] if eq else algo.portfolio.cash, "final": eq[-1] if eq else algo.portfolio.total_portfolio_value,
               "currency": algo.portfolio.account_currency, "fill": self.fill_mode, "fees": self.fees_mode,
               "primary_market": self.primary}
        out["securities"] = [{"ticker": str(k), "data_id": sec.data_id, "name": getattr(sec, "name", None),
                              "currency": sec.quote_currency, "source": sec.data_source,
                              "asof": self.series[k].asof if k in self.series else None,
                              "bars": len(self.series[k]) if k in self.series else 0, "type": str(sec.type),
                              "substituted": str(k) in self.subst}
                             for k, sec in dict.items(algo.securities)]
        bench = None
        if self.bench is not None and dates:
            b = self.bench
            vals = []
            for d in dates:
                j = bisect_right(b.dates, date.fromisoformat(d)) - 1
                vals.append(b.close[j] if j >= 0 else None)
            first = next((v for v in vals if v), None)
            if first:
                bench = [v / first * eq[0] if v else None for v in vals]
        out["benchmark"] = {"id": self.bench_id, "name": getattr(self.bench, "name", None), "values": bench}
        rf = None
        if algo.portfolio.account_currency == "BRL" and dates:
            try:
                c = self.provider.load("CDI.IDX")
                rf = []
                for d in dates:
                    j = bisect_right(c.dates, date.fromisoformat(d)) - 1
                    rf.append(c.close[j] if j >= 0 else c.close[0])
                out["risk_free"] = "CDI"
            except LookupError as e:
                self.note(f"CDI unavailable for the risk-free rate: {e}")
        if rf is None:
            out["risk_free"] = "0"
        out["dates"] = dates
        out["equity"] = eq
        out["cash_series"] = self.cash_series
        crypto = all(getattr(s, "market", "") == "CRYPTO" for s in self.series.values())
        periods = 365 if crypto else 252
        if len(eq) >= 2 and eq[0] > 0 and all(v > 0 for v in eq):
            out["stats"] = perfstats.summary(dates, eq, rf, bench, periods)
            out["drawdowns"] = perfstats.drawdowns(dates, eq, top=10)
            out["monthly"] = perfstats.monthly(dates, eq)
            out["rolling"] = perfstats.rolling(dates, eq, 126, bench, periods) if len(eq) > 140 else None
            if bench and all(v for v in bench):
                out["bench_stats"] = perfstats.summary(dates, bench, rf, None, periods)
                out["bench_monthly"] = perfstats.monthly(dates, bench)
        elif len(eq) >= 2:
            out["stats"] = {"error": "patrimônio ≤ 0 / equity reached zero or below"}
        peak, dd = -math.inf, []
        for v in eq:
            peak = max(peak, v)
            dd.append(v / peak - 1 if peak > 0 else 0.0)
        out["drawdown"] = dd
        out["orders"] = self.fills
        out["orders_all"] = [{"id": o.id, "time": _iso(o.created_time), "symbol": str(o.symbol), "type": str(o.type),
                              "quantity": o.quantity, "status": str(o.status), "limit": o.limit_price, "stop": o.stop_price,
                              "price": o.price, "tag": o.tag} for o in list(self.orders.values())[:MAX_ORDERS]]
        out["orders_total"] = len(self.orders)
        out["trades"] = self.trades
        closed = [t for t in self.trades if not t["open"]]
        wins = [t for t in closed if t["net"] > 0]
        loss = [t for t in closed if t["net"] <= 0]
        out["trade_stats"] = {
            "total": len(closed), "open": len(self.trades) - len(closed), "wins": len(wins), "losses": len(loss),
            "win_rate": len(wins) / len(closed) if closed else None,
            "avg_win": sum(t["net"] for t in wins) / len(wins) if wins else None,
            "avg_loss": sum(t["net"] for t in loss) / len(loss) if loss else None,
            "profit_factor": (sum(t["net"] for t in wins) / -sum(t["net"] for t in loss)) if loss and sum(t["net"] for t in loss) < 0 else None,
            "avg_days": sum(t["days"] for t in closed) / len(closed) if closed else None,
            "fees": algo.portfolio.total_fees, "orders": len(self.fills),
            "net_profit": (eq[-1] - eq[0]) if eq else 0.0,
        }
        # holdings: the largest average weights, the rest summed
        avg = sorted(self.weights.items(), key=lambda kv: -sum(abs(x) for x in kv[1]) / max(1, len(kv[1])))
        top = dict(avg[:MAX_HOLDING_SERIES])
        rest = avg[MAX_HOLDING_SERIES:]
        hs = {k: [round(x, 5) for x in v] for k, v in top.items()}
        if rest:
            hs["other"] = [round(sum(v[i] for _, v in rest), 5) for i in range(len(dates))]
        hs["cash"] = [round(c / e, 5) if e else 0.0 for c, e in zip(self.cash_series, eq)]
        out["holdings"] = hs
        out["final_holdings"] = [{"symbol": str(k), "quantity": s.holdings.quantity, "average_price": s.holdings.average_price,
                                  "price": s.price, "value": s.holdings.holdings_value,
                                  "unrealized": s.holdings.unrealized_profit}
                                 for k, s in dict.items(algo.securities) if s.holdings.invested]
        out["charts"] = {c: {s: sorted(v.items()) for s, v in ser.items()} for c, ser in self.charts.items()}
        out["logs"] = [{"time": t, "level": lv, "msg": m} for t, lv, m in self.logs]
        out["logs_dropped"] = self.logs_dropped
        out["notes"] = self.notes
        out["runtime_statistics"] = dict(algo._runtime_stats)
        out["summary_statistics"] = dict(algo._summary_stats)
        out["insights"] = len(algo.insights.all)
        req = getattr(self.provider, "option_requests", None)
        if self._options is not None:
            out["options"] = {**self._options.counts, "requests": req() if callable(req) else None,
                              "model_only": self._options.model_only}
        if self._pool_members:
            out["universe_pool"] = sorted({k[0] for k in self._pool_members})
        return out


def _arity(f) -> int:
    """Positional parameters a callback takes (bound methods exclude self); 0 when it cannot be told."""
    import inspect
    try:
        ps = inspect.signature(f).parameters.values()
    except (TypeError, ValueError):
        return 0
    if any(p.kind == p.VAR_POSITIONAL for p in ps):
        return 0
    return sum(1 for p in ps if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty)


def user_traceback(exc: BaseException, filename: str) -> str:
    """The traceback lines that belong to the strategy file (falls back to the last frames)."""
    tb = traceback.extract_tb(exc.__traceback__)
    mine = [f for f in tb if f.filename == filename]
    frames = mine or tb[-3:]
    lines = [f"  line {f.lineno} in {f.name}: {f.line}" for f in frames]
    return "\n".join(lines + [f"{type(exc).__name__}: {exc}"])


__all__ = ["Backtest", "AlgorithmQuit", "user_traceback", "sys", "Insight", "EqualWeightingPortfolioConstructionModel",
           "OrderDirection", "OrderTicket"]
