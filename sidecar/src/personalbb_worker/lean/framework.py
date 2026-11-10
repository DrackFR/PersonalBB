"""The LEAN algorithm framework: insights → portfolio targets → risk → execution, plus universe selection.

At each daily step (after the bar is known) the engine runs every alpha model's update(algorithm, slice), stores
the insights (algorithm.insights), asks the portfolio-construction model for targets, lets the risk model adjust
them and hands them to the execution model, which places market orders (filled per the engine's fill rule).

Implemented: alphas Constant, EmaCross, Macd, Rsi, HistoricalReturns, Composite (same rules as LEAN's Python
models); portfolio construction EqualWeighting, InsightWeighting, ConfidenceWeighted, AccumulativeInsight,
MeanReversion (OLMAR), RiskParity, MeanVarianceOptimization (minimum variance under the insight signs, solved by
projected gradient — an approximation of LEAN's optimizer), Null; execution Immediate (VWAP / StandardDeviation /
Spread behave as Immediate on daily bars); risk MaximumDrawdownPercentPerSecurity, MaximumUnrealizedProfitPercent-
PerSecurity, TrailingStop, MaximumDrawdownPercentPortfolio, Composite, Null; selection Manual, Custom, Scheduled.
Fundamental / coarse / ETF-constituent / sector models need data PersonalBB does not have and raise.
"""

import math
from datetime import timedelta

from .enums import InsightDirection, InsightType, PortfolioBias, Resolution
from .naming import Pascal, hook
from .symbols import as_symbol, key


def resolution_span(resolution) -> timedelta:
    r = Resolution.DAILY if resolution is None else int(resolution)
    return {int(Resolution.TICK): timedelta(seconds=1), int(Resolution.SECOND): timedelta(seconds=1),
            int(Resolution.MINUTE): timedelta(minutes=1), int(Resolution.HOUR): timedelta(hours=1)}.get(r, timedelta(days=1))


# ---------------------------------------------------------------- insights

class InsightScore(Pascal):
    def __init__(self):
        self.direction = 0.0
        self.magnitude = 0.0
        self.is_final_score = False


class Insight(Pascal):
    _next_id = 0

    def __init__(self, symbol, period, type=InsightType.PRICE, direction=InsightDirection.FLAT, magnitude=None,
                 confidence=None, source_model=None, weight=None, tag=""):
        Insight._next_id += 1
        self.id = Insight._next_id
        self.symbol = as_symbol(symbol)
        self.bars = None
        if isinstance(period, timedelta):
            self.period = period
        elif period is None:
            self.period = timedelta(days=1)
        else:  # a number of days
            self.period = timedelta(days=float(period))
        self.type = type
        self.direction = direction
        self.magnitude = magnitude
        self.confidence = confidence
        self.weight = weight
        self.source_model = source_model
        self.tag = tag or ""
        self.generated_time_utc = None
        self.close_time_utc = None
        self.reference_value = 0.0
        self.reference_value_final = 0.0
        self.estimated_value = 0.0
        self.score = InsightScore()
        self.group_id = None
        self.canceled = False

    @staticmethod
    def _make(symbol, a, b, type_, magnitude, confidence, source_model, weight, tag):
        if isinstance(a, timedelta) or (not hasattr(a, "owner") and isinstance(a, (int, float)) and not isinstance(b, int)):
            ins = Insight(symbol, a, type_, b, magnitude, confidence, source_model, weight, tag)
        else:
            # (resolution, bar_count, direction, …) — bar_count sessions of `resolution`
            res, bars = a, int(b)
            direction = magnitude
            magnitude, confidence, source_model, weight = confidence, source_model, weight, None
            ins = Insight(symbol, resolution_span(res) * bars, type_, direction, magnitude, confidence, source_model, weight, tag)
            ins.bars = bars if int(res) == int(Resolution.DAILY) else None
        return ins

    @staticmethod
    def price(symbol, period_or_resolution, direction_or_bars, magnitude=None, confidence=None, source_model=None,
              weight=None, tag=""):
        return Insight._make(symbol, period_or_resolution, direction_or_bars, InsightType.PRICE, magnitude, confidence,
                             source_model, weight, tag)

    @staticmethod
    def volatility(symbol, period_or_resolution, direction_or_bars, magnitude=None, confidence=None, source_model=None,
                   weight=None, tag=""):
        return Insight._make(symbol, period_or_resolution, direction_or_bars, InsightType.VOLATILITY, magnitude,
                             confidence, source_model, weight, tag)

    @staticmethod
    def group(*insights):
        flat = []
        for x in insights:
            flat.extend(x if isinstance(x, (list, tuple)) else [x])
        gid = id(flat)
        for x in flat:
            x.group_id = gid
        return flat

    def is_active(self, utc_time):
        return not self.canceled and self.close_time_utc is not None and utc_time < self.close_time_utc

    def is_expired(self, utc_time):
        return not self.is_active(utc_time)

    def expire(self, utc_time):
        self.close_time_utc = utc_time

    def cancel(self, utc_time):
        self.canceled = True
        self.close_time_utc = utc_time

    def clone(self):
        c = Insight(self.symbol, self.period, self.type, self.direction, self.magnitude, self.confidence,
                    self.source_model, self.weight, self.tag)
        return c

    def __repr__(self):
        return f"Insight({self.symbol} {str(self.direction)} {self.period} gen {self.generated_time_utc})"


class InsightManager(Pascal):
    """algorithm.insights: every emitted insight, with active / expired queries."""

    def __init__(self, algo):
        self._algo = algo
        self.all = []

    def add(self, ins):
        self.all.append(ins)

    def add_range(self, items):
        for x in items:
            self.add(x)

    def __iter__(self):
        return iter(self.all)

    def __len__(self):
        return len(self.all)

    @property
    def count(self):
        return len(self.all)

    @property
    def total_count(self):
        return len(self.all)

    def get_insights(self, filt=None):
        return [i for i in self.all if filt(i)] if callable(filt) else list(self.all)

    def get_active_insights(self, utc_time=None):
        t = utc_time or self._algo.utc_time
        return [i for i in self.all if i.is_active(t)]

    def has_active_insights(self, symbol, utc_time=None):
        t = utc_time or self._algo.utc_time
        return any(i.symbol == symbol and i.is_active(t) for i in self.all)

    def contains_key(self, symbol):
        return any(i.symbol == symbol for i in self.all)

    def __contains__(self, symbol):
        return self.contains_key(symbol)

    def __getitem__(self, symbol):
        return [i for i in self.all if i.symbol == symbol]

    def try_get_value(self, symbol):
        v = self[symbol]
        return bool(v), v

    def _match(self, sel):
        if sel is None:
            return lambda i: True
        if callable(sel):
            return sel
        items = sel if isinstance(sel, (list, tuple, set)) else [sel]
        syms = {key(x) for x in items if not isinstance(x, Insight)}
        ids = {x.id for x in items if isinstance(x, Insight)}
        return lambda i: i.id in ids or i.symbol in syms

    def cancel(self, sel=None):
        t = self._algo.utc_time
        m = self._match(sel)
        for i in self.all:
            if m(i) and i.is_active(t):
                i.cancel(t)

    def expire(self, sel=None):
        t = self._algo.utc_time
        m = self._match(sel)
        for i in self.all:
            if m(i) and i.is_active(t):
                i.expire(t)

    def clear(self, symbols=None):
        m = self._match(symbols)
        self.all = [i for i in self.all if not m(i)]

    def get_next_expiry_time(self):
        t = self._algo.utc_time
        times = [i.close_time_utc for i in self.all if i.is_active(t)]
        return min(times) if times else None

    def remove_expired_insights(self, utc_time):
        pass


InsightCollection = InsightManager


class GeneratedInsightsCollection(Pascal):
    def __init__(self, date_time_utc, insights):
        self.date_time_utc, self.insights = date_time_utc, list(insights)


# ---------------------------------------------------------------- targets

class PortfolioTarget(Pascal):
    def __init__(self, symbol, quantity, tag=""):
        self.symbol = as_symbol(symbol)
        self.quantity = float(quantity)
        self.tag = tag or ""

    @staticmethod
    def percent(algorithm, symbol, percent, return_delta_quantity=False, tag=""):
        q = algorithm._target_quantity(symbol, float(percent))
        if q is None:
            return None
        if return_delta_quantity:
            q -= algorithm.portfolio[symbol].quantity
        return PortfolioTarget(symbol, q, tag)

    Percent = percent

    def __repr__(self):
        return f"{self.symbol}: {self.quantity:g}"


class PortfolioTargetCollection(dict):
    def add(self, t):
        self[key(t.symbol)] = t

    def add_range(self, ts):
        for t in ts:
            self.add(t)

    def remove(self, symbol):
        self.pop(key(symbol), None)

    def clear_fulfilled(self, algorithm):
        for k in list(self.keys()):
            t = self[k]
            if abs(algorithm.portfolio[t.symbol].quantity - t.quantity) < 1e-9:
                del self[k]

    def order_by_margin_impact(self, algorithm):
        return list(self.values())

    @property
    def is_empty(self):
        return len(self) == 0

    def contains_key(self, s):
        return key(s) in self


# ---------------------------------------------------------------- securities changes

class SecurityChanges(Pascal):
    def __init__(self, added=None, removed=None):
        self.added_securities = list(added or [])
        self.removed_securities = list(removed or [])

    @property
    def count(self):
        return len(self.added_securities) + len(self.removed_securities)

    @staticmethod
    def none():
        return SecurityChanges()

    def __repr__(self):
        return f"SecurityChanges(added {[str(s.symbol) for s in self.added_securities]}, removed {[str(s.symbol) for s in self.removed_securities]})"


# ---------------------------------------------------------------- alpha models

class AlphaModel(Pascal):
    name = None

    def update(self, algorithm, data):
        return []

    def on_securities_changed(self, algorithm, changes):
        pass

    def get_model_name(self):
        return self.__dict__.get("name") or type(self).__name__


class NullAlphaModel(AlphaModel):
    pass


class ConstantAlphaModel(AlphaModel):
    def __init__(self, type, direction, period, magnitude=None, confidence=None, weight=None):
        self.type, self.direction, self.period = type, direction, period
        self.magnitude, self.confidence, self.weight = magnitude, confidence, weight
        self.securities = []
        self.insights_time_by_symbol = {}
        self.name = f"ConstantAlphaModel({type},{direction},{period})"

    def update(self, algorithm, data):
        out = []
        for s in self.securities:
            if s.price != 0 and self.should_emit_insight(algorithm.utc_time, s.symbol):
                out.append(Insight(s.symbol, self.period, self.type, self.direction, self.magnitude, self.confidence,
                                   weight=self.weight))
        return out

    def should_emit_insight(self, utc_time, symbol):
        gen = self.insights_time_by_symbol.get(key(symbol))
        if gen is None or utc_time - gen >= self.period:
            self.insights_time_by_symbol[key(symbol)] = utc_time
            return True
        return False

    def on_securities_changed(self, algorithm, changes):
        for a in changes.added_securities:
            if a not in self.securities:
                self.securities.append(a)
        for r in changes.removed_securities:
            if r in self.securities:
                self.securities.remove(r)
            self.insights_time_by_symbol.pop(key(r.symbol), None)


class _PerSymbolAlpha(AlphaModel):
    def __init__(self):
        self.symbol_data = {}

    def on_securities_changed(self, algorithm, changes):
        for a in changes.added_securities:
            if key(a.symbol) not in self.symbol_data:
                self.symbol_data[key(a.symbol)] = self.make(algorithm, a)
        for r in changes.removed_securities:
            self.symbol_data.pop(key(r.symbol), None)


class EmaCrossAlphaModel(_PerSymbolAlpha):
    """UP when the fast EMA crosses above the slow one, DOWN when below (insight period = fast × resolution)."""

    def __init__(self, fast_period=12, slow_period=26, resolution=Resolution.DAILY):
        super().__init__()
        self.fast_period, self.slow_period, self.resolution = fast_period, slow_period, resolution
        self.prediction_interval = resolution_span(resolution) * fast_period
        self.name = f"EmaCrossAlphaModel({fast_period},{slow_period},{resolution})"

    def make(self, algorithm, sec):
        fast = algorithm.ema(sec.symbol, self.fast_period, self.resolution)
        slow = algorithm.ema(sec.symbol, self.slow_period, self.resolution)
        algorithm.warm_up_indicator(sec.symbol, fast, self.resolution)
        algorithm.warm_up_indicator(sec.symbol, slow, self.resolution)
        return {"fast": fast, "slow": slow, "above": None}

    def update(self, algorithm, data):
        out = []
        for k, sd in self.symbol_data.items():
            f, s = sd["fast"], sd["slow"]
            if not (f.is_ready and s.is_ready):
                continue
            above = f.current.value > s.current.value
            if sd["above"] is not None and above != sd["above"]:
                out.append(Insight.price(k, self.prediction_interval, InsightDirection.UP if above else InsightDirection.DOWN))
            sd["above"] = above
        return out


class MacdAlphaModel(_PerSymbolAlpha):
    """Signal / price above +1 % → UP, below −1 % → DOWN, else FLAT; emitted when the direction changes."""

    def __init__(self, fast_period=12, slow_period=26, signal_period=9, moving_average_type=None, resolution=Resolution.DAILY):
        super().__init__()
        from .enums import MovingAverageType
        self.fast, self.slow, self.sig = fast_period, slow_period, signal_period
        self.mat = moving_average_type if moving_average_type is not None else MovingAverageType.EXPONENTIAL
        self.resolution = resolution
        self.insight_period = resolution_span(resolution) * fast_period
        self.bounce_threshold_percent = 0.01
        self.name = f"MacdAlphaModel({fast_period},{slow_period},{signal_period})"

    def make(self, algorithm, sec):
        m = algorithm.macd(sec.symbol, self.fast, self.slow, self.sig, self.mat, self.resolution)
        algorithm.warm_up_indicator(sec.symbol, m, self.resolution)
        return {"macd": m, "sec": sec, "prev": None}

    def update(self, algorithm, data):
        out = []
        for k, sd in self.symbol_data.items():
            m, sec = sd["macd"], sd["sec"]
            if not m.is_ready or sec.price == 0:
                continue
            norm = m.signal.current.value / sec.price
            d = InsightDirection.UP if norm > self.bounce_threshold_percent else \
                InsightDirection.DOWN if norm < -self.bounce_threshold_percent else InsightDirection.FLAT
            if d == sd["prev"]:
                continue
            sd["prev"] = d
            out.append(Insight.price(k, self.insight_period, d))
        return out


class RsiAlphaModel(_PerSymbolAlpha):
    """RSI > 70 → DOWN insight, < 30 → UP, on the transitions (LEAN's tripped-high / tripped-low states)."""

    def __init__(self, period=14, resolution=Resolution.DAILY):
        super().__init__()
        self.period, self.resolution = period, resolution
        self.insight_period = resolution_span(resolution) * period
        self.name = f"RsiAlphaModel({period},{resolution})"

    def make(self, algorithm, sec):
        rsi = algorithm.rsi(sec.symbol, self.period, None, self.resolution)
        algorithm.warm_up_indicator(sec.symbol, rsi, self.resolution)
        return {"rsi": rsi, "state": "MIDDLE"}

    @staticmethod
    def get_state(rsi, prev):
        v = rsi.current.value
        if v > 70:
            return "HIGH"
        if v < 30:
            return "LOW"
        if prev == "LOW" and v > 35:
            return "MIDDLE"
        if prev == "HIGH" and v < 65:
            return "MIDDLE"
        return prev

    def update(self, algorithm, data):
        out = []
        for k, sd in self.symbol_data.items():
            rsi = sd["rsi"]
            prev = sd["state"]
            state = self.get_state(rsi, prev)
            if state != prev and rsi.is_ready:
                if state == "LOW":
                    out.append(Insight.price(k, self.insight_period, InsightDirection.UP))
                elif state == "HIGH":
                    out.append(Insight.price(k, self.insight_period, InsightDirection.DOWN))
            sd["state"] = state
        return out


class HistoricalReturnsAlphaModel(_PerSymbolAlpha):
    """Direction = sign of the lookback return, magnitude = the return; emitted every bar."""

    def __init__(self, lookback=1, resolution=Resolution.DAILY):
        super().__init__()
        self.lookback, self.resolution = lookback, resolution
        self.prediction_interval = resolution_span(resolution) * lookback
        self.name = f"HistoricalReturnsAlphaModel({lookback},{resolution})"

    def make(self, algorithm, sec):
        roc = algorithm.roc(sec.symbol, self.lookback, self.resolution)
        algorithm.warm_up_indicator(sec.symbol, roc, self.resolution)
        return {"roc": roc}

    def update(self, algorithm, data):
        out = []
        for k, sd in self.symbol_data.items():
            roc = sd["roc"]
            if not roc.is_ready or k not in data:
                continue
            v = roc.current.value
            d = InsightDirection.UP if v > 0 else InsightDirection.DOWN if v < 0 else InsightDirection.FLAT
            out.append(Insight.price(k, self.prediction_interval, d, v, None))
        return out


class CompositeAlphaModel(AlphaModel):
    def __init__(self, *models):
        self.models = [m for x in models for m in (x if isinstance(x, (list, tuple)) else [x])]

    def update(self, algorithm, data):
        out = []
        for m in self.models:
            r = call_model(m, "update", algorithm, data) or []
            for i in r:
                if i.source_model is None:
                    i.source_model = _model_name(m)
            out.extend(r)
        return out

    def on_securities_changed(self, algorithm, changes):
        for m in self.models:
            call_model(m, "on_securities_changed", algorithm, changes)

    def add_alpha(self, m):
        self.models.append(m)


def _model_name(m):
    f = getattr(m, "get_model_name", None)
    try:
        return f() if callable(f) else type(m).__name__
    except Exception:
        return type(m).__name__


def call_model(model, name, *args):
    """Call a framework model's method under either spelling (update / Update …)."""
    f = hook(model, name)
    if f is None:
        return None
    return f(*args)


# ---------------------------------------------------------------- portfolio construction

class PortfolioConstructionModel(Pascal):
    """Base: keeps the latest active insight per (symbol, source model); rebalances when insights arrive or expire,
    on security changes, or on the rebalance schedule (timedelta, Resolution or a date rule)."""

    def __init__(self, rebalance=None, portfolio_bias=PortfolioBias.LONG_SHORT, *a, **k):
        if isinstance(rebalance, int) and not hasattr(rebalance, "owner") and portfolio_bias == PortfolioBias.LONG_SHORT and a == ():
            pass
        self._rebalance = rebalance
        self.portfolio_bias = portfolio_bias
        self._next_rebalance = None
        self._removed = []
        self._last_active_ids = None
        self.rebalance_on_insight_changes = True
        self.rebalance_on_security_changes = True
        self._securities_changed = False

    # ---- schedule
    def _due(self, algorithm) -> bool:
        r = self._rebalance
        t = algorithm.utc_time
        if r is None:
            return False
        if callable(r) and not hasattr(r, "matches"):
            nxt = r(t)
            return nxt is not None and nxt <= t
        span = None
        if isinstance(r, timedelta):
            span = r
        elif hasattr(r, "owner"):
            span = resolution_span(r)
        elif hasattr(r, "matches"):
            return r.matches(t.date(), algorithm._calendar)
        if span is None:
            return False
        if self._next_rebalance is None or t >= self._next_rebalance:
            self._next_rebalance = t + span
            return True
        return False

    def is_rebalance_due(self, insights, algorithm_utc):
        return True

    def should_create_target_for_security(self, symbol):
        return True

    def respects_portfolio_bias(self, insight):
        b = int(self.portfolio_bias)
        return b == int(PortfolioBias.LONG_SHORT) or int(insight.direction) == b or int(insight.direction) == 0

    def get_target_insights(self, algorithm):
        t = algorithm.utc_time
        last = {}
        for i in algorithm.insights.all:
            if i.is_active(t):
                last[(key(i.symbol), i.source_model)] = i
        # one insight per symbol: the most recently generated
        per_symbol = {}
        for (sym, _), i in last.items():
            if sym not in per_symbol or (i.generated_time_utc or t) >= (per_symbol[sym].generated_time_utc or t):
                per_symbol[sym] = i
        return list(per_symbol.values())

    def determine_target_percent(self, active_insights):
        return {}

    def create_targets(self, algorithm, insights):
        t = algorithm.utc_time
        active = self.get_target_insights(algorithm)
        ids = frozenset(i.id for i in active)
        changed = ids != self._last_active_ids
        if not (changed or insights or self._securities_changed or self._due(algorithm)):
            return []
        self._last_active_ids = ids
        self._securities_changed = False
        active = [i for i in active if self.should_create_target_for_security(i.symbol)]
        percents = call_model(self, "determine_target_percent", active) or {}
        targets = []
        seen = set()
        for ins, pct in percents.items():
            if not self.respects_portfolio_bias(ins):
                pct = 0.0
            tg = PortfolioTarget.percent(algorithm, ins.symbol, pct)
            if tg is not None:
                targets.append(tg)
                seen.add(key(ins.symbol))
        # flatten positions whose insights are gone
        for sec in algorithm.securities.values():
            k = key(sec.symbol)
            if k not in seen and sec.holdings.invested and not any(i.symbol == k for i in active):
                targets.append(PortfolioTarget(sec.symbol, 0))
        for s in self._removed:
            if key(s) not in seen:
                targets.append(PortfolioTarget(s, 0))
        self._removed = []
        del t
        return targets

    def on_securities_changed(self, algorithm, changes):
        self._securities_changed = True
        for r in changes.removed_securities:
            self._removed.append(r.symbol)
            algorithm.insights.expire(r.symbol)


class NullPortfolioConstructionModel(PortfolioConstructionModel):
    def create_targets(self, algorithm, insights):
        return []


class EqualWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    def determine_target_percent(self, active_insights):
        n = sum(1 for i in active_insights if int(i.direction) != 0 and self.respects_portfolio_bias(i))
        pct = 0.0 if n == 0 else 1.0 / n
        return {i: int(i.direction) * pct if self.respects_portfolio_bias(i) else 0.0 for i in active_insights}


class InsightWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    def get_value(self, insight):
        return abs(insight.weight or 0.0)

    def determine_target_percent(self, active_insights):
        total = sum(self.get_value(i) for i in active_insights)
        scale = 1.0 / total if total > 1 else 1.0
        return {i: int(i.direction) * self.get_value(i) * scale if self.respects_portfolio_bias(i) else 0.0
                for i in active_insights}


class ConfidenceWeightedPortfolioConstructionModel(InsightWeightingPortfolioConstructionModel):
    def get_value(self, insight):
        return abs(insight.confidence or 0.0)


class AccumulativeInsightPortfolioConstructionModel(PortfolioConstructionModel):
    """Each new insight moves the symbol's target by direction × percent (default 3 %), clipped to ±100 %."""

    def __init__(self, rebalance=None, portfolio_bias=PortfolioBias.LONG_SHORT, percent=0.03):
        super().__init__(rebalance, portfolio_bias)
        self.percent = abs(percent)
        self._acc = {}
        self._seen = set()

    def get_target_insights(self, algorithm):
        t = algorithm.utc_time
        return [i for i in algorithm.insights.all if i.is_active(t)]

    def determine_target_percent(self, active_insights):
        out = {}
        for i in active_insights:
            k = key(i.symbol)
            if i.id not in self._seen:
                self._seen.add(i.id)
                self._acc[k] = max(-1.0, min(1.0, self._acc.get(k, 0.0) + int(i.direction) * self.percent))
            out[i] = self._acc[k]
        return out


def _returns_matrix(algorithm, symbols, period):
    rets = []
    for s in symbols:
        closes = algorithm._closes_before(s, period + 1)
        rets.append([b / a - 1 for a, b in zip(closes, closes[1:]) if a])
    n = min((len(r) for r in rets), default=0)
    return [r[-n:] for r in rets], n


def _cov(rets):
    k = len(rets)
    n = len(rets[0]) if rets else 0
    means = [sum(r) / n for r in rets]
    return [[sum((rets[i][t] - means[i]) * (rets[j][t] - means[j]) for t in range(n)) / max(n - 1, 1) for j in range(k)]
            for i in range(k)], means


class RiskParityPortfolioConstructionModel(PortfolioConstructionModel):
    """Equal risk contribution, long only, from the covariance of the last `period` daily returns."""

    def __init__(self, rebalance=None, portfolio_bias=PortfolioBias.LONG, lookback=1, period=252, resolution=Resolution.DAILY, *a):
        super().__init__(rebalance, PortfolioBias.LONG)
        self.period = period

    def determine_target_percent(self, active_insights):
        algo = self._algo_ref
        syms = [i.symbol for i in active_insights]
        if not syms:
            return {}
        rets, n = _returns_matrix(algo, syms, self.period)
        if n < 20:
            return {i: 0.0 for i in active_insights}
        cov, _ = _cov(rets)
        k = len(syms)
        w = [1 / math.sqrt(cov[i][i]) if cov[i][i] > 0 else 0.0 for i in range(k)]
        s = sum(w) or 1.0
        w = [x / s for x in w]
        for _ in range(200):
            sw = [sum(cov[i][j] * w[j] for j in range(k)) for i in range(k)]
            rc = [w[i] * sw[i] for i in range(k)]
            tot = sum(rc) or 1e-12
            new = [w[i] * math.sqrt((tot / k) / rc[i]) if rc[i] > 0 else w[i] for i in range(k)]
            s = sum(new) or 1.0
            new = [x / s for x in new]
            if max(abs(a - b) for a, b in zip(new, w)) < 1e-9:
                w = new
                break
            w = new
        return {ins: w[i] for i, ins in enumerate(active_insights)}

    def create_targets(self, algorithm, insights):
        self._algo_ref = algorithm
        return super().create_targets(algorithm, insights)


class MeanVarianceOptimizationPortfolioConstructionModel(PortfolioConstructionModel):
    """Minimum variance over the last `period` daily returns, weights signed by the insight directions and summing
    (in absolute value) to 1, solved by projected gradient. An approximation of LEAN's optimizer (no target return)."""

    def __init__(self, rebalance=None, portfolio_bias=PortfolioBias.LONG_SHORT, lookback=1, period=63,
                 resolution=Resolution.DAILY, target_return=0.02, optimizer=None, *a):
        super().__init__(rebalance, portfolio_bias)
        self.period = period
        self.optimizer = optimizer

    def determine_target_percent(self, active_insights):
        algo = self._algo_ref
        ins = [i for i in active_insights if int(i.direction) != 0]
        if not ins:
            return {i: 0.0 for i in active_insights}
        rets, n = _returns_matrix(algo, [i.symbol for i in ins], self.period)
        if n < 10:
            return {i: 0.0 for i in active_insights}
        if self.optimizer is not None and hook(self.optimizer, "optimize") is not None:
            w = list(call_model(self.optimizer, "optimize", [list(r) for r in zip(*rets)]) or [])
        else:
            cov, _ = _cov(rets)
            k = len(ins)
            sign = [int(i.direction) for i in ins]
            w = [1.0 / k] * k  # magnitudes
            step = 0.5 / max(max(cov[i][i] for i in range(k)), 1e-12)
            for _ in range(500):
                sw = [sign[i] * w[i] for i in range(k)]
                g = [sign[i] * 2 * sum(cov[i][j] * sw[j] for j in range(k)) for i in range(k)]
                w = _simplex([w[i] - step * g[i] for i in range(k)])
            w = [sign[i] * w[i] for i in range(k)]
        out = {i: 0.0 for i in active_insights}
        for i, x in zip(ins, w):
            out[i] = x
        return out

    def create_targets(self, algorithm, insights):
        self._algo_ref = algorithm
        return super().create_targets(algorithm, insights)


def _simplex(v, z=1.0):
    """Euclidean projection onto {w ≥ 0, Σw = z}."""
    u = sorted(v, reverse=True)
    css, rho, theta = 0.0, -1, 0.0
    for i, x in enumerate(u):
        css += x
        t = (css - z) / (i + 1)
        if x - t > 0:
            rho, theta = i, t
    return [max(x - theta, 0.0) for x in v]


class MeanReversionPortfolioConstructionModel(PortfolioConstructionModel):
    """OLMAR (on-line moving average reversion): price relatives vs a 20-day SMA (or the insight magnitudes),
    step towards the mean-reversion target, projected on the simplex (LEAN's Python model)."""

    def __init__(self, rebalance=Resolution.DAILY, portfolio_bias=PortfolioBias.LONG_SHORT, reversion_threshold=1,
                 window_size=20, resolution=Resolution.DAILY):
        super().__init__(rebalance, portfolio_bias)
        self.reversion_threshold, self.window_size = reversion_threshold, window_size
        self.num_of_assets = 0
        self.weights = []

    def determine_target_percent(self, active_insights):
        algo = self._algo_ref
        n = len(active_insights)
        if n == 0:
            return {}
        if self.num_of_assets != n:
            self.num_of_assets = n
            self.weights = [1.0 / n] * n
        rel = []
        for i in active_insights:
            if i.magnitude is not None:
                rel.append(1 + float(i.magnitude) * int(i.direction))
            else:
                closes = algo._closes_before(i.symbol, self.window_size)
                price = algo.securities[i.symbol].price
                rel.append((sum(closes) / len(closes)) / price if closes and price else 1.0)
        mean = sum(rel) / n
        dev = [r - mean for r in rel]
        norm2 = sum(d * d for d in dev)
        step = 0.0 if norm2 == 0 else max(0.0, (self.reversion_threshold - sum(r * w for r, w in zip(rel, self.weights))) / norm2)
        nxt = [w + step * d for w, d in zip(self.weights, dev)]
        self.weights = _simplex(nxt)
        return {ins: self.weights[k] for k, ins in enumerate(active_insights)}

    def create_targets(self, algorithm, insights):
        self._algo_ref = algorithm
        return super().create_targets(algorithm, insights)


class _NeedsFundamentals:
    def __init__(self, *a, **k):
        raise NotImplementedError(f"{type(self).__name__} needs fundamental / sector data, which PersonalBB's LEAN engine "
                                  "does not provide")


def _sector(algorithm, symbol):
    try:
        f = algorithm._bt.fundamental_of(symbol)
        code = f.asset_classification.morningstar_sector_code
        return int(code) if code else None
    except Exception:
        return None


class SectorWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """Equal weight per Morningstar sector, then equal weight inside the sector (sector from fundamentals.py:
    CVM sector text or SIC code, an approximate mapping); symbols without a sector get no weight."""

    def create_targets(self, algorithm, insights):
        self._algo_ref = algorithm
        return super().create_targets(algorithm, insights)

    def determine_target_percent(self, active_insights):
        algo = self._algo_ref
        by: dict = {}
        for i in active_insights:
            if int(i.direction) == 0 or not self.respects_portfolio_bias(i):
                continue
            s = _sector(algo, i.symbol)
            if s is not None:
                by.setdefault(s, []).append(i)
        out = {i: 0.0 for i in active_insights}
        if not by:
            return out
        per_sector = 1.0 / len(by)
        for lst in by.values():
            for i in lst:
                out[i] = int(i.direction) * per_sector / len(lst)
        return out


class BlackLittermanOptimizationPortfolioConstructionModel(PortfolioConstructionModel):
    def __init__(self, *a, **k):
        raise NotImplementedError("BlackLittermanOptimizationPortfolioConstructionModel is not implemented in "
                                  "PersonalBB's LEAN engine")


# ---------------------------------------------------------------- execution

class ExecutionModel(Pascal):
    def __init__(self, *a, **k):
        self.targets_collection = PortfolioTargetCollection()

    def execute(self, algorithm, targets):
        pass

    def on_securities_changed(self, algorithm, changes):
        pass

    def on_order_event(self, algorithm, order_event):
        pass


class ImmediateExecutionModel(ExecutionModel):
    """Market order for the part of each target not held and not already ordered."""

    def execute(self, algorithm, targets):
        self.targets_collection.add_range(targets or [])
        if self.targets_collection.is_empty:
            return
        for t in list(self.targets_collection.values()):
            sec = algorithm.securities.get(t.symbol)
            if sec is None:
                continue
            open_q = algorithm.transactions.get_open_orders_remaining_quantity(t.symbol)
            q = t.quantity - sec.holdings.quantity - open_q
            q = algorithm._round_lot(sec, q)
            if q != 0:
                algorithm.market_order(t.symbol, q, tag=t.tag)
        self.targets_collection.clear_fulfilled(algorithm)


class NullExecutionModel(ExecutionModel):
    pass


class VolumeWeightedAveragePriceExecutionModel(ImmediateExecutionModel):
    pass


class StandardDeviationExecutionModel(ImmediateExecutionModel):
    pass


class SpreadExecutionModel(ImmediateExecutionModel):
    pass


# ---------------------------------------------------------------- risk

class RiskManagementModel(Pascal):
    def manage_risk(self, algorithm, targets):
        return []

    def on_securities_changed(self, algorithm, changes):
        pass


class NullRiskManagementModel(RiskManagementModel):
    pass


class MaximumDrawdownPercentPerSecurity(RiskManagementModel):
    def __init__(self, maximum_drawdown_percent=0.05):
        self.maximum_drawdown_percent = -abs(maximum_drawdown_percent)

    def manage_risk(self, algorithm, targets):
        out = []
        for sec in algorithm.securities.values():
            h = sec.holdings
            if h.invested and h.unrealized_profit_percent < self.maximum_drawdown_percent:
                algorithm.insights.cancel([sec.symbol])
                out.append(PortfolioTarget(sec.symbol, 0))
        return out


class MaximumUnrealizedProfitPercentPerSecurity(RiskManagementModel):
    def __init__(self, maximum_unrealized_profit_percent=0.05):
        self.maximum_unrealized_profit_percent = abs(maximum_unrealized_profit_percent)

    def manage_risk(self, algorithm, targets):
        out = []
        for sec in algorithm.securities.values():
            h = sec.holdings
            if h.invested and h.unrealized_profit_percent > self.maximum_unrealized_profit_percent:
                algorithm.insights.cancel([sec.symbol])
                out.append(PortfolioTarget(sec.symbol, 0))
        return out


class TrailingStopRiskManagementModel(RiskManagementModel):
    def __init__(self, maximum_drawdown_percent=0.05):
        self.maximum_drawdown_percent = abs(maximum_drawdown_percent)
        self.trailing = {}

    def manage_risk(self, algorithm, targets):
        out = []
        for sec in algorithm.securities.values():
            k = key(sec.symbol)
            h = sec.holdings
            if not h.invested:
                self.trailing.pop(k, None)
                continue
            long_ = h.is_long
            st = self.trailing.get(k)
            if st is None or st[0] != long_:
                st = (long_, h.average_price)
            ext = max(st[1], sec.price) if long_ else min(st[1], sec.price)
            self.trailing[k] = (long_, ext)
            dd = (sec.price / ext - 1) if long_ else (ext / sec.price - 1 if sec.price else 0.0)
            if dd < -self.maximum_drawdown_percent:
                algorithm.insights.cancel([sec.symbol])
                self.trailing.pop(k, None)
                out.append(PortfolioTarget(sec.symbol, 0))
        return out


class MaximumDrawdownPercentPortfolio(RiskManagementModel):
    def __init__(self, maximum_drawdown_percent=0.05, is_trailing=False):
        self.maximum_drawdown_percent = abs(maximum_drawdown_percent)
        self.is_trailing = is_trailing
        self.initialised = False
        self.portfolio_high = 0.0

    def manage_risk(self, algorithm, targets):
        v = algorithm.portfolio.total_portfolio_value
        if not self.initialised:
            self.portfolio_high = v
            self.initialised = True
        if self.is_trailing and v > self.portfolio_high:
            self.portfolio_high = v
            return []
        dd = v / self.portfolio_high - 1 if self.portfolio_high else 0.0
        if dd < -self.maximum_drawdown_percent:
            self.initialised = False
            out = []
            for sec in algorithm.securities.values():
                if sec.holdings.invested:
                    algorithm.insights.cancel([sec.symbol])
                    out.append(PortfolioTarget(sec.symbol, 0))
            return out
        return []


class CompositeRiskManagementModel(RiskManagementModel):
    def __init__(self, *models):
        self.models = [m for x in models for m in (x if isinstance(x, (list, tuple)) else [x])]

    def manage_risk(self, algorithm, targets):
        out = {}
        for m in self.models:
            for t in call_model(m, "manage_risk", algorithm, targets) or []:
                out[key(t.symbol)] = t
        return list(out.values())

    def on_securities_changed(self, algorithm, changes):
        for m in self.models:
            call_model(m, "on_securities_changed", algorithm, changes)

    def add_risk_management(self, m):
        self.models.append(m)


class MaximumSectorExposureRiskManagementModel(RiskManagementModel):
    """Scales down the targets of a Morningstar sector whose absolute weight exceeds the maximum (default 20 %)."""

    def __init__(self, maximum_sector_exposure=0.20):
        self.maximum_sector_exposure = abs(maximum_sector_exposure)

    def manage_risk(self, algorithm, targets):
        tpv = algorithm.portfolio.total_portfolio_value
        if not tpv or not targets:
            return []
        by: dict = {}
        for t in targets:
            s = _sector(algorithm, t.symbol)
            sec = algorithm.securities.get(t.symbol)
            if s is None or sec is None:
                continue
            by.setdefault(s, []).append((t, abs(t.quantity * sec.price) / tpv))
        out = []
        for lst in by.values():
            w = sum(x for _, x in lst)
            if w > self.maximum_sector_exposure:
                k = self.maximum_sector_exposure / w
                for t, _ in lst:
                    out.append(PortfolioTarget(t.symbol, algorithm._round_lot(algorithm.securities[t.symbol], t.quantity * k)))
        return out


# ---------------------------------------------------------------- universe selection

class UniverseSelectionModel(Pascal):
    def create_universes(self, algorithm):
        return []

    def select_symbols(self, algorithm, when):
        return None  # None = no change


class ManualUniverseSelectionModel(UniverseSelectionModel):
    def __init__(self, *symbols):
        flat = []
        for x in symbols:
            flat.extend(x if isinstance(x, (list, tuple, set)) else [x])
        self.symbols = [as_symbol(s) if not hasattr(s, "security_type") else s for s in flat]
        self._done = False

    def select_symbols(self, algorithm, when):
        if self._done:
            return None
        self._done = True
        return self.symbols


class CustomUniverseSelectionModel(UniverseSelectionModel):
    """selector(datetime) -> tickers or symbols, called once a day."""

    def __init__(self, *args):
        a = list(args)
        if a and not isinstance(a[0], str) and not callable(a[0]):
            a.pop(0)  # security type
        self.name = a.pop(0) if a and isinstance(a[0], str) else "custom"
        while a and not callable(a[0]):
            a.pop(0)
        self.selector = a[0] if a else None

    def select(self, algorithm, date):
        return self.selector(date) if self.selector else []

    def select_symbols(self, algorithm, when):
        f = hook(self, "select")
        return list(f(algorithm, when) if f else [])


class ScheduledUniverseSelectionModel(UniverseSelectionModel):
    """selector(datetime) -> symbols, called when the date rule matches."""

    def __init__(self, date_rule, time_rule=None, selector=None, settings=None):
        if selector is None and callable(time_rule):
            selector, time_rule = time_rule, None
        self.date_rule, self.time_rule, self.selector = date_rule, time_rule, selector

    def select_symbols(self, algorithm, when):
        if self.date_rule.matches(when.date(), algorithm._calendar):
            return list(self.selector(when) or [])
        return None


class _FundamentalSelection(UniverseSelectionModel):
    def __init__(self, *a, **k):
        raise NotImplementedError(f"{type(self).__name__} needs coarse/fine fundamental or constituents data, which "
                                  "PersonalBB's LEAN engine does not provide")


class FundamentalUniverseSelectionModel(_FundamentalSelection):
    pass


class CoarseFundamentalUniverseSelectionModel(_FundamentalSelection):
    pass


class FineFundamentalUniverseSelectionModel(_FundamentalSelection):
    pass


class QC500UniverseSelectionModel(_FundamentalSelection):
    pass


class ETFConstituentsUniverseSelectionModel(_FundamentalSelection):
    pass


class OptionUniverseSelectionModel(_FundamentalSelection):
    pass


class FutureUniverseSelectionModel(_FundamentalSelection):
    pass


class EmaCrossUniverseSelectionModel(_FundamentalSelection):
    pass


class UniverseSettings(Pascal):
    def __init__(self, other=None):
        self.resolution = Resolution.DAILY
        self.leverage = None
        self.fill_forward = True
        self.extended_market_hours = False
        self.minimum_time_in_universe = timedelta(days=1)
        self.data_normalization_mode = None
        self.asynchronous = False
        self.schedule = None
        self.pool = None      # PersonalBB extension: candidate pool of dynamic universes (US100, IBOV, B3PIT…)
        if other is not None:
            for k, v in vars(other).items():
                setattr(self, k, v)
