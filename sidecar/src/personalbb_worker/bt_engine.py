"""BT: single-security rules, execution, parameter sweeps and block-bootstrap scenarios."""

import hashlib
import json
import math
import random
import threading
import uuid
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from statistics import fmean, pstdev

from . import admission, config, fixtures, kvcache, rulebt, store, techind
from .net import SourceError


DEFAULT_SETTINGS = {
    "initial_capital": 100_000.0, "side": "LONG", "exec": "OPEN", "sizing": "PCT_EQUITY",
    "size_value": 100.0, "vol_target_pct": 15.0, "cost_bps": 5.0, "slip_bps": 5.0,
    "borrow_pa": 0.0, "stop_loss_pct": None, "take_profit_pct": None,
    "trailing_stop_pct": None, "max_hold_bars": None,
}
RULE_DEFAULTS = {
    "sma_cross": {"fast": 50, "slow": 200},
    "ema_cross": {"fast": 12, "slow": 26},
    "ma_lagged": {"period": 50, "lag": 5, "ma_type": "SMA"},
    "price_vs_ma": {"period": 200, "ma_type": "SMA"},
    "rsi": {"period": 14, "low": 30.0, "high": 70.0},
    "macd": {"fast": 12, "slow": 26, "signal": 9},
    "bollinger": {"period": 20, "k": 2.0, "mode": "reversion"},
    "donchian": {"period": 20},
    "keltner": {"period": 20, "atr_period": 10, "mult": 2.0},
    "supertrend": {"period": 10, "mult": 3.0},
    "roc": {"period": 20, "threshold": 0.0},
    "zscore": {"period": 20, "entry_z": -1.5, "exit_z": 0.0},
    "vol_filter": {"period": 20, "max_vol_pct": 35.0},
    "regime_hmm": {"k": 4},
    "bench_rel": {"benchmark": "SPY.US", "period": 63},
}
PRESETS = (
    ("sma_lagged", "Lagged Moving Average", "Média móvel defasada", "Trend",
     "Compare the 50-bar simple moving average with its value five bars earlier.",
     "Compara a média móvel simples de 50 barras com seu valor cinco barras antes.",
     ("ma_lagged",), ("roc_ma", "vol_3m", "drawdown")),
    ("sma_cross", "Dual Moving Average", "Cruzamento de médias", "Trend",
     "Follow the direction of the 50/200 simple moving average spread.",
     "Segue a direção do diferencial entre as médias simples de 50 e 200 barras.",
     ("sma_cross",), ("roc_ma", "drawdown")),
    ("ema_cross", "Dual Exponential Moving Average", "Cruzamento de médias exponenciais", "Trend",
     "Follow the direction of the 12/26 exponential moving average spread.",
     "Segue a direção do diferencial entre as médias exponenciais de 12 e 26 barras.",
     ("ema_cross",), ("roc_ma", "drawdown")),
    ("rsi_reversion", "RSI Reversal", "Reversão por IFR", "Mean Reversion",
     "Go long below RSI 30 or short above RSI 70, and exit at RSI 50.",
     "Compra abaixo de IFR 30 ou vende acima de IFR 70, com saída em IFR 50.",
     ("rsi",), ("rsi_14", "drawdown")),
    ("donchian_breakout", "Donchian Breakout", "Rompimento de Donchian", "Breakout",
     "Follow breaks of the prior 20-bar price channel.",
     "Segue rompimentos do canal de preços das 20 barras anteriores.",
     ("donchian",), ("drawdown", "exposure")),
    ("bollinger_reversion", "Bollinger Reversion", "Reversão por bandas de Bollinger", "Mean Reversion",
     "Fade moves outside the bands and exit at the midpoint.",
     "Opera contra movimentos fora das bandas e sai na média central.",
     ("bollinger",), ("vol_3m", "drawdown")),
    ("supertrend", "Supertrend", "Supertendência", "Trend",
     "Follow the direction of the ATR-based Supertrend.",
     "Segue a direção da Supertendência calculada pelo ATR.",
     ("supertrend",), ("vol_3m", "drawdown")),
    ("vol_momentum", "Volatility-Screened Momentum", "Momento com filtro de volatilidade", "Momentum",
     "Use 20-bar momentum while annualized volatility is at or below 35%.",
     "Usa o momento de 20 barras enquanto a volatilidade anualizada for de até 35%.",
     ("roc", "vol_filter"), ("vol_3m", "exposure")),
)
SAVED_KEY = "bt_saved:list"
_saved_lock = threading.Lock()


def _choice(value, options, name):
    if not isinstance(value, str) or value.upper() not in options:
        raise ValueError(f"Invalid {name}; expected one of {', '.join(options)}")
    return value.upper()


def _number(value, name, low, high, *, whole=False):
    if not techind.is_num(value) or not low <= value <= high or (whole and value != int(value)):
        raise ValueError(f"Invalid {name}; expected {'an integer' if whole else 'a number'} in [{low}, {high}]")
    return int(value) if whole else float(value)


def _ticker(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
        raise ValueError("A ticker is required")
    return value.strip().upper()


def _date(value, name):
    if not isinstance(value, str):
        raise ValueError(f"{name} must use YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} must use YYYY-MM-DD") from None
    if parsed.isoformat() != value:
        raise ValueError(f"{name} must use YYYY-MM-DD")
    return value


def _list(body, key, limit):
    values = body.get(key, [])
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"{key} must be an array of up to {limit} entries")
    return values


def _valid_rule(rule):
    return (rule.get("fast", 0) < rule.get("slow", 1)
            and rule.get("low", 0) < rule.get("high", 100)
            and rule.get("entry_z", -1) < rule.get("exit_z", 0))


def _rules(body):
    rules = []
    for raw in _list(body, "rules", 32):
        if not isinstance(raw, dict) or not isinstance(raw.get("kind"), str) or raw["kind"] not in RULE_DEFAULTS:
            raise ValueError("Unknown strategy rule")
        kind = raw["kind"]
        rule = {"kind": kind}
        for name, default in RULE_DEFAULTS[kind].items():
            value = raw.get(name, default)
            if name == "ma_type":
                value = _choice(value, ("SMA", "EMA"), name)
            elif name == "mode":
                value = _choice(value, ("REVERSION", "BREAKOUT"), name).lower()
            elif name == "benchmark":
                value = _ticker(value)
            elif kind == "regime_hmm":
                value = _number(value, name, 2, 6, whole=True)
            elif isinstance(default, int):
                value = _number(value, name, 1, 2_520, whole=True)
            elif name in ("low", "high"):
                value = _number(value, name, 0, 100)
            elif name in ("k", "mult", "max_vol_pct"):
                value = _number(value, name, 0.01, 1_000)
            else:
                value = _number(value, name, -1_000, 1_000)
            rule[name] = value
        if not _valid_rule(rule):
            raise ValueError(f"Invalid threshold or period ordering for {kind}")
        rules.append(rule)
    return rules


def _settings(body):
    raw = body.get("settings", {})
    if not isinstance(raw, dict):
        raise ValueError("settings must be an object")
    s = {key: raw.get(key, default) for key, default in DEFAULT_SETTINGS.items()}
    s["side"] = _choice(s["side"], ("LONG", "SHORT", "LS"), "side")
    s["exec"] = _choice(s["exec"], ("OPEN", "CLOSE"), "exec")
    s["sizing"] = _choice(s["sizing"], ("PCT_EQUITY", "FIXED", "VOL_TARGET"), "sizing")
    s["initial_capital"] = _number(s["initial_capital"], "initial_capital", 0.01, 1e15)
    for key in ("size_value", "vol_target_pct", "cost_bps", "slip_bps", "borrow_pa"):
        limit = 1e15 if key == "size_value" and s["sizing"] == "FIXED" else 1_000
        s[key] = _number(s[key], key, 0, limit)
    for key in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct", "max_hold_bars"):
        if s[key] is not None:
            s[key] = _number(s[key], key, 1 if key == "max_hold_bars" else 0.01,
                             100 if key in ("stop_loss_pct", "trailing_stop_pct") else 10_000,
                             whole=key == "max_hold_bars")
    return s


@dataclass
class PriceHistory:
    bars: list[dict]
    source: str
    ingested_at: str | None = None
    fixture: bool = False


def _load_daily(ticker):
    fixture = config.MODE == "fixtures" or ticker == fixtures.TICKER
    if fixture:
        rows = fixtures.bars(days=4_000)
        if ticker == fixtures.TICKER:
            from .app import adjusted
            rows = adjusted(rows, fixtures.dividends())
        else:
            # Give synthetic benchmarks distinct returns while preserving the OHLC range and calendar.
            phase = sum((i + 1) * ord(char) for i, char in enumerate(ticker))
            for i, bar in enumerate(rows):
                scale = math.exp(0.00015 * (phase % 7 - 3) * i + 0.08 * math.sin(i / 43 + phase))
                for key in ("open", "high", "low", "close"):
                    bar[key] *= scale
        source, stamp = fixtures.SOURCE, None
    elif ticker.startswith("^"):
        _, _, _, source, _, _ = rulebt._bars(ticker)
        rows = store.rows("SELECT date, open, high, low, close, volume, ingested_at FROM price_bar "
                          "WHERE ticker=? ORDER BY date", (ticker,))
        stamp = max((row["ingested_at"] for row in rows if row["ingested_at"]), default=None)
    else:
        from .app import h_prices
        payload = h_prices({}, ticker)
        rows = payload.get("bars") or []
        source = " + ".join(payload.get("sources") or [])
        stamp = payload.get("ingested_at")
    bars = {}
    for raw in rows:
        row = dict(raw)
        close = row.get("close")
        if not techind.is_num(close) or close <= 0:
            continue
        adj = row.get("adj_close")
        adj = float(adj) if techind.is_num(adj) and adj > 0 else float(close)
        factor = adj / close
        bar = {"date": row["date"], "close": adj}
        for key in ("open", "high", "low"):
            value = row.get(key)
            if not (techind.is_num(value) and value > 0):
                bar[key] = None
            elif value == close:
                # value * (adj / close) can round one ulp away from adj, leaving high < close (or low > close).
                bar[key] = adj
            else:
                bar[key] = float(value) * factor
        bar["volume"] = row.get("volume")
        bars[row["date"]] = bar
    if not bars:
        raise ValueError(f"No daily bars available for {ticker}")
    return PriceHistory([bars[d] for d in sorted(bars)], source, stamp, fixture)


def _weekly(bars):
    def week_key(bar):
        return date.fromisoformat(bar["date"]).isocalendar()[:2]

    out = []
    for _, group in groupby(bars, week_key):
        week = list(group)
        highs = [b["high"] for b in week if b["high"] is not None]
        lows = [b["low"] for b in week if b["low"] is not None]
        volumes = [b["volume"] for b in week if b["volume"] is not None]
        out.append({"date": week[-1]["date"], "open_date": week[0]["date"], "open": week[0]["open"],
                    "close": week[-1]["close"], "high": max(highs, default=None), "low": min(lows, default=None),
                    "volume": sum(volumes) if volumes else None})
    return out


def _asof(bars, dates):
    keys = [bar["date"] for bar in bars]
    values = []
    for day in dates:
        i = bisect_right(keys, day) - 1
        values.append(bars[i]["close"] if i >= 0 else None)
    return values


class Backtest:
    """One price window with reusable indicator and benchmark inputs for a sweep."""

    def __init__(self, body):
        self.ticker = _ticker(body.get("ticker"))
        self.settings = _settings(body)
        self.rules = _rules(body)
        self.logic = _choice(body.get("logic", "AND"), ("AND", "OR"), "logic")
        self.title = body.get("title") or self.ticker
        if not isinstance(self.title, str):
            raise ValueError("title must be a string")
        self.freq = _choice(body.get("freq") or body.get("settings", {}).get("freq") or "DAILY",
                            ("DAILY", "WEEKLY"), "freq")
        raw_settings = body.get("settings", {})
        start = body.get("start") or raw_settings.get("start")
        end = body.get("end") or raw_settings.get("end")
        start = _date(start, "start") if start else None
        end = _date(end, "end") if end else None
        if start and end and start > end:
            raise ValueError("start must be on or before end")
        self.panels = list(dict.fromkeys(_choice(name, ("ROC_MA", "VOL_3M", "RSI_14", "DRAWDOWN", "EXPOSURE"),
                                                "sub_panels").lower() for name in _list(body, "sub_panels", 5)))
        self.benchmarks = list(dict.fromkeys(_ticker(t) for t in _list(body, "benchmarks", 16)))
        self.token = admission.current_token()
        self.token.check()
        self.history = _load_daily(self.ticker)
        full = self.history.bars
        if self.freq == "WEEKLY":
            full = _weekly(full)
        self.bars = [bar for bar in full if end is None or bar["date"] <= end]
        self.first = next((i for i, b in enumerate(self.bars)
                           if start is None or b.get("open_date", b["date"]) >= start), len(self.bars))
        if len(self.bars) - self.first < 2:
            raise ValueError("The backtest needs at least two bars in the requested period")
        self.dates = [b["date"] for b in self.bars]
        self.c = [b["close"] for b in self.bars]
        self.h = [b["high"] for b in self.bars]
        self.l = [b["low"] for b in self.bars]
        self.ann = 52 if self.freq == "WEEKLY" else 252
        self.returns = [None] + [b / a - 1 for a, b in zip(self.c, self.c[1:])]
        self.series = {}
        self.factors = {}
        self.aligned = {self.ticker: self.c}
        self.notes = []
        self.input_notes = []
        for ticker in dict.fromkeys(self.benchmarks + [r["benchmark"] for r in self.rules if r["kind"] == "bench_rel"]):
            if ticker in self.aligned or ticker == "BH":
                continue
            self.token.check()
            try:
                other = _load_daily(ticker)
            except (SourceError, ValueError, LookupError, OSError):
                self.input_notes.append(f"No benchmark data available for {ticker}.")
            else:
                self.aligned[ticker] = _asof(other.bars, self.dates)
                if other.fixture and not self.history.fixture:
                    self.input_notes.append(f"{ticker} uses synthetic benchmark prices.")

    def indicator(self, name, *args):
        key = (name, *args)
        if key not in self.series:
            if name == "vol":
                scale = 100 * math.sqrt(self.ann)
                values = [None if v is None else v * scale for v in techind.stdev(self.returns, args[0])]
            else:
                values = getattr(techind, name)(self.c, *args)
            self.series[key] = values
        return self.series[key]

    def factor(self, rule):
        key = tuple(rule.items())
        if key not in self.factors:
            self.factors[key] = _factor(self, rule)
        return self.factors[key]

    def signals(self, rules):
        factors = [self.factor(rule)[0] for rule in rules]
        if not factors:
            return [1] * len(self.c)
        out = []
        for values in zip(*factors):
            if self.logic == "AND" and None in values:
                out.append(0)
                continue
            directional = [value for value in values if value not in (None, 2)]
            if self.logic == "AND":
                out.append(directional[0] if directional and all(v == directional[0] for v in directional)
                           else (1 if not directional else 0))
            else:
                long, short = 1 in values, -1 in values
                out.append(int(long) - int(short) if directional else int(2 in values))
        return out


def _compare(left, right):
    return [None if a is None or b is None else (1 if a > b else (-1 if a < b else 0))
            for a, b in zip(left, right)]


def _lag(values, bars):
    return [None] * min(bars, len(values)) + values[:max(0, len(values) - bars)]


def _thresholds(values, up, down, *, midpoint=None, revert=False):
    """Hold a breakout until the opposite break, or a reversion until its midpoint."""
    out = []
    direction = 0
    for i, (x, upper, lower) in enumerate(zip(values, up, down)):
        if x is None or upper is None or lower is None:
            out.append(None)
            continue
        if x > upper:
            direction = -1 if revert else 1
        elif x < lower:
            direction = 1 if revert else -1
        elif revert:
            mid = midpoint[i]
            if (direction == 1 and x >= mid) or (direction == -1 and x <= mid):
                direction = 0
        out.append(direction)
    return out


def _factor(bt, rule):
    """Return directions, chart overlays and the active moving average, if any."""
    kind = rule["kind"]
    n = rule.get("period")
    c = bt.c
    ma = None
    overlays = []
    if kind in ("sma_cross", "ema_cross", "price_vs_ma", "ma_lagged"):
        average = rule.get("ma_type", kind[:3]).lower()
        prefix = "SMAVG" if average == "sma" else "EMAVG"
        period = rule.get("fast", n)
        ma = bt.indicator(average, period)
        overlays.append((f"{prefix} ({period})", "primary", ma))
        if kind == "ma_lagged":
            lagged = _lag(ma, rule["lag"])
            signal = _compare(ma, lagged)
            overlays.append(("MA Lagged", "secondary", lagged))
        elif kind == "price_vs_ma":
            signal = _compare(c, ma)
        else:
            slow = bt.indicator(average, rule["slow"])
            signal = _compare(ma, slow)
            overlays.append((f"{prefix} ({rule['slow']})", "secondary", slow))
    elif kind in ("rsi", "zscore"):
        if kind == "rsi":
            values = bt.indicator("rsi", n)
            upper, lower = rule["high"], rule["low"]
            middle = (upper + lower) / 2
        else:
            avg = bt.indicator("sma", n)
            sigma = bt.indicator("stdev", n)
            values = [None if m is None else (x - m) / s if s else 0.0 for x, m, s in zip(c, avg, sigma)]
            lower, middle = rule["entry_z"], rule["exit_z"]
            upper = 2 * middle - lower
        signal = _thresholds(values, [upper] * len(c), [lower] * len(c),
                             midpoint=[middle] * len(c), revert=True)
    elif kind == "macd":
        macd = bt.indicator("macd", rule["fast"], rule["slow"], rule["signal"])
        signal = _compare(macd["macd"], macd["signal"])
    elif kind in ("bollinger", "donchian", "keltner"):
        if kind == "bollinger":
            bands = bt.indicator("bollinger", n, rule["k"])
        elif kind == "donchian":
            bands = {key: _lag(values, 1) for key, values in techind.donchian(bt.h, bt.l, n).items()}
        else:
            bands = techind.keltner(bt.h, bt.l, c, n, rule["atr_period"], rule["mult"])
        upper, middle, lower = (bands[key] for key in ("upper", "mid", "lower"))
        signal = _thresholds(c, upper, lower, midpoint=middle, revert=rule.get("mode") == "reversion")
        ma = middle
        overlays.extend((f"{kind.title()} {label}", role, values) for label, role, values in
                        (("Upper", "secondary", upper), ("Middle", "primary", middle), ("Lower", "secondary", lower)))
    elif kind == "supertrend":
        trend = techind.supertrend(bt.h, bt.l, c, n, rule["mult"])
        signal = trend["trend"]
        overlays.append(("Supertrend", "primary", trend["line"]))
    elif kind == "roc":
        signal = _compare(bt.indicator("roc", n), [rule["threshold"]] * len(c))
    elif kind == "vol_filter":
        signal = [None if v is None else (2 if v <= rule["max_vol_pct"] else 0)
                  for v in bt.indicator("vol", n)]
    elif kind == "regime_hmm":
        # The fallback also covers each pre-fit bar so extending the window cannot rewrite past signals.
        signal = _compare(bt.indicator("roc", 63), [0] * len(c))
        first_fit = rulebt.MIN_FIT - 1
        if len(c) > first_fit:
            returns = rulebt.log_returns(c)
            refits = rulebt.refit_points(bt.dates, first_fit)
            for start, end in zip(refits, refits[1:] + [len(c)]):
                bt.token.check()
                # An ill-conditioned later fit must not discard any earlier filtered signals.
                left = max(0, start - rulebt.MAX_FIT)
                try:
                    states, _ = rulebt.hmm_states(returns[left:end], rule["k"], "EXPANDING",
                                                 start - left, bt.dates[left:end])
                except ValueError:
                    bt.notes.append("An HMM fit failed. Its segment uses 63-bar momentum.")
                    continue
                for i, state in enumerate(states):
                    if state is not None:
                        signal[left + i] = 1 if state == "alta" or state.startswith("lateral") else -1
            bt.notes.append("HMM uses 63-bar momentum before its first expanding fit.")
        else:
            bt.notes.append("HMM needs at least 500 bars. The rule uses 63-bar momentum.")
    else:
        bench = bt.aligned.get(rule["benchmark"])
        if bench is None:
            signal = [None] * len(c)
        else:
            signal = _compare(bt.indicator("roc", n), techind.roc(bench, n))
    return signal, overlays, ma


@dataclass
class Position:
    id: int
    side: int
    index: int
    bar_open: bool
    entry: float
    qty: float
    costs: float
    best: float
    mae: float = 0.0
    mfe: float = 0.0

    def observe(self, low, high):
        a, b = (self.side * (value / self.entry - 1) * 100 for value in (low, high))
        self.mae = min(self.mae, a, b)
        self.mfe = max(self.mfe, a, b)
        self.best = max(self.best, high) if self.side > 0 else min(self.best, low)

    def triggers(self, settings):
        stop = settings["stop_loss_pct"]
        trailing = settings["trailing_stop_pct"]
        target = settings["take_profit_pct"]
        levels = []
        if stop is not None:
            levels.append((self.entry * (1 - self.side * stop / 100), "stop_loss"))
        if trailing is not None:
            levels.append((self.best * (1 - self.side * trailing / 100), "trailing_stop"))
        protective = max(levels, key=lambda p: self.side * p[0]) if levels else (None, None)
        profit = None if target is None else self.entry * (1 + self.side * target / 100)
        return *protective, profit

    def record(self, i, price, dates, reason, *, is_open=False):
        notional = self.qty * self.entry
        gross = self.side * self.qty * (price - self.entry)
        net = gross - self.costs
        return {"id": self.id, "side": "LONG" if self.side > 0 else "SHORT",
                "entry_date": dates[self.index], "entry_price": self.entry,
                "exit_date": None if is_open else dates[i], "exit_price": None if is_open else price,
                "bars": i - self.index, "qty": self.qty, "gross_pnl": gross, "costs": self.costs,
                "net_pnl": net, "pct_pnl": 100 * net / notional, "mae_pct": self.mae, "mfe_pct": self.mfe,
                "reason": reason, "open": is_open}


def _simulate(bt, signals, *, details=False):
    s = bt.settings
    cost = (s["cost_bps"] + s["slip_bps"]) / 10_000
    borrow = s["borrow_pa"] / (100 * bt.ann)
    capital = s["initial_capital"]
    sizing_vol = bt.indicator("vol", 20) if s["sizing"] == "VOL_TARGET" else None
    cash = {1: 0.0, -1: 0.0}
    curves = {1: [], -1: [], 0: []}
    active = {1: 0, -1: 0, 0: 0}
    exposure, trades, markers = [], [], []
    position = None
    next_id = 1
    missing_opens = 0
    bankrupt = False

    def equity(price):
        value = capital + cash[1] + cash[-1]
        if position is not None:
            value += position.side * position.qty * price
        return value

    def close(i, price, reason):
        nonlocal position
        fee = position.qty * price * cost
        position.costs += fee
        cash[position.side] += position.side * position.qty * price - fee
        trade = position.record(i, price, bt.dates, reason)
        trades.append(trade)
        if details:
            markers.append({"trade_id": position.id, "date": bt.dates[i], "price": price,
                            "side": trade["side"], "action": "EXIT", "pnl": trade["net_pnl"],
                            "pct_pnl": trade["pct_pnl"], "reason": reason})
        position = None

    def order(i, target, price, at_open, held):
        nonlocal position, next_id
        if position is not None:
            if position.side == target:
                return
            close(i, price, "signal")
        if not target or bankrupt:
            return
        nav = equity(price)
        if nav <= 0:
            return
        if s["sizing"] == "FIXED":
            notional = s["size_value"]
        elif s["sizing"] == "VOL_TARGET":
            vol = sizing_vol[i - 1] if i else None
            notional = nav * min(s["size_value"] / 100, s["vol_target_pct"] / vol) if vol else 0
        else:
            notional = nav * s["size_value"] / 100
        if notional <= 0:
            return
        fee = notional * cost
        cash[target] -= target * notional + fee
        position = Position(next_id, target, i, at_open, price, notional / price, fee, price)
        next_id += 1
        held.add(target)
        if details:
            markers.append({"trade_id": position.id, "date": bt.dates[i], "price": price,
                            "side": "LONG" if target > 0 else "SHORT", "action": "ENTRY",
                            "pnl": None, "pct_pnl": None, "reason": "signal"})

    for i in range(bt.first, len(bt.bars)):
        if i % 256 == 0:
            bt.token.check()
        bar = bt.bars[i]
        op, cl = bar["open"], bar["close"]
        target = signals[i - 1] if i else 0
        if (target > 0 and s["side"] == "SHORT") or (target < 0 and s["side"] == "LONG"):
            target = 0
        held = {position.side} if position else set()
        risk_exit = False

        if position and position.side < 0 and borrow:
            fee = position.qty * bt.c[i - 1] * borrow
            position.costs += fee
            cash[-1] -= fee
        if position and op is not None:
            stop, reason, profit = position.triggers(s)
            position.observe(op, op)
            if stop is not None and position.side * (op - stop) <= 0:
                close(i, op, reason)
                risk_exit = True
            elif profit is not None and position.side * (op - profit) >= 0:
                close(i, op, "take_profit")
                risk_exit = True

        at_open = s["exec"] == "OPEN" and op is not None
        if at_open and not risk_exit:
            order(i, target, op, True, held)
        if position:
            # The trailing level is based on prior bars (or entry on this bar). A gap check
            # observes the open for excursions, but the open must not tighten the intrabar trail.
            stop, reason, profit = position.triggers(s) if position.index == i or op is None else (stop, reason, profit)
            high = max(v for v in (bar["high"], op, cl) if v is not None)
            low = min(v for v in (bar["low"], op, cl) if v is not None)
            adverse, favorable = (low, high) if position.side > 0 else (high, low)
            if stop is not None and position.side * (adverse - stop) <= 0:
                position.observe(stop, stop)
                close(i, stop, reason)
                risk_exit = True
            elif profit is not None and position.side * (favorable - profit) >= 0:
                position.observe(profit, profit)
                close(i, profit, "take_profit")
                risk_exit = True
            else:
                position.observe(low, high)
                completed = i - position.index + int(position.bar_open)
                if s["max_hold_bars"] is not None and completed >= s["max_hold_bars"]:
                    close(i, cl, "max_hold")
                    risk_exit = True

        if not at_open and not risk_exit:
            if s["exec"] == "OPEN" and target != (position.side if position else 0):
                missing_opens += 1
            order(i, target, cl, False, held)
        if equity(cl) <= 0:
            bankrupt = True
            if position:
                close(i, cl, "equity_depleted")

        for side in (1, -1):
            marked = position.side * position.qty * cl if position and position.side == side else 0.0
            curves[side].append(capital + cash[side] + marked)
            active[side] += side in held
        nav = equity(cl)
        curves[0].append(nav)
        active[0] += bool(held)
        if details:
            exposure.append(100 * position.side * position.qty * cl / nav if position and nav > 0 else 0.0)

    if position:
        trades.append(position.record(len(bt.bars) - 1, bt.c[-1], bt.dates, "end_of_period", is_open=True))
    return curves, trades, markers, exposure, active, missing_opens


def _period_returns(curve, capital):
    returns = []
    previous = capital
    for value in curve:
        returns.append(value / previous - 1 if previous > 0 else 0.0)
        previous = value
    return returns


def _ratio(a, b):
    return a / b if b else 0.0


def _cagr(value, years):
    if not years:
        return 0.0
    if value <= 0:
        return -100.0
    growth = math.log(value) / years
    # Overflowing annualizations are undefined at this precision, even for finite observed returns.
    return 100 * math.expm1(growth) if growth < 700 else None


def _drawdowns(curve, base):
    peak = base
    out = []
    for balance in curve:
        peak = max(peak, balance)
        out.append(100 * (balance / peak - 1))
    return out


def _drawdown_details(drawdowns, curve, base, dates):
    trough = min(range(len(drawdowns)), key=drawdowns.__getitem__)
    peak = -1
    recovery = None
    bottom = base
    bottom_i = -1
    increase = increase_length = 0
    for i, (dd, value) in enumerate(zip(drawdowns, curve)):
        if i <= trough and dd == 0:
            peak = i
        if i > trough and dd == 0 and recovery is None:
            recovery = i
        if value < bottom:
            bottom, bottom_i = value, i
        elif bottom > 0:
            gain = 100 * (value / bottom - 1)
            if gain > increase:
                increase, increase_length = gain, i - bottom_i
    severity = -drawdowns[trough]
    return {
        "max_dd_length": trough - peak if severity else 0,
        "recover_from_max_dd": dates[recovery] if severity and recovery is not None else None,
        "max_dd_recover_period": (recovery - trough if recovery is not None else None) if severity else 0,
        "max_increase_pct": increase,
        "max_increase_length": increase_length,
    }


def _performance(curve, capital, ann, years):
    r = _period_returns(curve, capital)
    average, volatility = fmean(r), pstdev(r)
    downside = math.sqrt(fmean(min(x, 0) ** 2 for x in r))
    drawdowns = _drawdowns(curve, capital)
    cagr = _cagr(curve[-1] / capital, years)
    max_dd = max(0.0, -min(drawdowns))
    return {"total_return_pct": 100 * (curve[-1] / capital - 1), "cagr_pct": cagr,
            "sharpe": _ratio(average, volatility) * math.sqrt(ann),
            "sortino": _ratio(average, downside) * math.sqrt(ann),
            "calmar": _ratio(cagr, max_dd) if cagr is not None else None,
            "ann_vol_pct": 100 * volatility * math.sqrt(ann), "max_dd_pct": max_dd}, r, drawdowns


def _years(dates, ann, *, initial_bar=False):
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    return days / 365.25 + (1 / ann if initial_bar else 0)


def _stats(bt, simulation):
    curves, trades, _, _, active, _ = simulation
    base = bt.settings["initial_capital"]
    dates = bt.dates[bt.first:]
    years = _years(dates, bt.ann, initial_bar=True)
    summary, additional = {}, {}
    for side, label in ((1, "long"), (-1, "short"), (0, "total")):
        curve = curves[side]
        stats, returns, drawdowns = _performance(curve, base, bt.ann, years)
        ledger = trades if not side else [t for t in trades if t["side"] == label.upper()]
        closed = [t for t in ledger if not t["open"]]
        net = [t["net_pnl"] for t in closed]
        wins = [v for v in net if v > 0]
        losses = [v for v in net if v < 0]
        total_win, total_loss = sum(wins), sum(losses)
        for key, value in {
            "trades": len(closed), "wins": len(wins), "losses": len(losses),
            "pnl": curve[-1] - base, "pct_pnl": stats["total_return_pct"],
        }.items():
            summary.setdefault(key, {})[label] = value
        stats.update(_drawdown_details(drawdowns, curve, base, dates))
        stats.update(avg_pnl=_ratio(sum(net), len(net)), total_wins=total_win, total_losses=total_loss,
                     avg_win=_ratio(total_win, len(wins)), avg_loss=_ratio(total_loss, len(losses)),
                     max_win=max(wins, default=0.0), max_loss=min(losses, default=0.0), num_bars=len(curve),
                     avg_duration=_ratio(sum(t["bars"] for t in closed), len(closed)),
                     profit_factor=total_win / -total_loss if total_loss else (None if total_win else 0.0),
                     max_return_pct=100 * max(returns), min_return_pct=100 * min(returns),
                     win_ratio_pct=100 * _ratio(len(wins), len(net)), loss_ratio_pct=100 * _ratio(len(losses), len(net)),
                     exposure_pct=100 * active[side] / len(curve), total_costs=sum(t["costs"] for t in ledger))
        for key, value in stats.items():
            additional.setdefault(key, {})[label] = value
    return {"summary": summary, "additional": additional}


def _benchmarks(bt, curve, notes):
    items = []
    dates = bt.dates[bt.first:]
    for key in ["BH"] + [b for b in bt.benchmarks if b != "BH"]:
        values = bt.c if key == "BH" else bt.aligned.get(key)
        if values is None:
            continue
        values = values[bt.first:]
        first = next((i for i, v in enumerate(values) if v is not None), len(values))
        if first >= len(values) - 1:
            notes.append(f"Insufficient overlapping benchmark prices for {key}.")
            continue
        base = values[first]
        pct = [None] * first + [100 * (v / base - 1) for v in values[first:]]
        cagr = _cagr(values[-1] / base, _years(dates[first:], bt.ann))
        # Compare return intervals shared by both series. The benchmark starts at its first observed close.
        b = _period_returns(values[first + 1:], base)
        a = _period_returns(curve[first + 1:], curve[first])
        av, bv = fmean(a), fmean(b)
        beta = _ratio(sum((x - av) * (y - bv) for x, y in zip(a, b)), sum((y - bv) ** 2 for y in b))
        active = [x - y for x, y in zip(a, b)]
        items.append({"id": key, "label": "Buy & Hold" if key == "BH" else key, "pct": pct,
                      "total_return_pct": pct[-1], "cagr_pct": cagr,
                      "sharpe": math.sqrt(bt.ann) * _ratio(bv, pstdev(b)),
                      "max_dd_pct": max(0.0, -min(_drawdowns(values[first:], base))),
                      "alpha_pct": 100 * bt.ann * (av - beta * bv), "beta": beta,
                      "info_ratio": math.sqrt(bt.ann) * _ratio(fmean(active), pstdev(active))})
    return items


def _panels(bt, ma, drawdown, exposure):
    out = []
    for key in bt.panels:
        refs = [0]
        if key == "roc_ma":
            label = "ROC of MA"
            values = techind.roc(ma if ma is not None else bt.indicator("sma", 50), 1)[bt.first:]
        elif key == "vol_3m":
            label = "63-bar Annualized Volatility"
            values = bt.indicator("vol", 63)[bt.first:]
            refs = []
        elif key == "rsi_14":
            label = "RSI (14)"
            values = bt.indicator("rsi", 14)[bt.first:]
            refs = [30, 70]
        elif key == "drawdown":
            label, values = "Drawdown", drawdown
        else:
            label, values = "Exposure", exposure
        out.append({"id": key, "label": label, "unit": "" if key == "rsi_14" else "%",
                    "values": values, "ref_lines": refs})
    return out


def _run(bt):
    simulation = _simulate(bt, bt.signals(bt.rules), details=True)
    curves, trades, markers, exposure, _, missing_opens = simulation
    capital = bt.settings["initial_capital"]
    curve = curves[0]
    drawdown = _drawdowns(curve, capital)
    notes = bt.input_notes + bt.notes
    if missing_opens:
        notes.append(f"{missing_opens} signal orders used the close because the open was missing.")
    if bt.history.fixture:
        notes.append("Prices are synthetic fixtures.")
    if bt.settings["sizing"] == "VOL_TARGET":
        notes.append("Volatility targeting sizes each entry using 20-bar trailing volatility and size_value as a cap.")
    if any(bt.settings[key] is not None for key in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct")):
        notes.append("Gap exits fill at the open. When both intrabar levels are touched, the protective stop fills first.")
    dates = bt.dates[bt.first:]
    pnl = [v - capital for v in curve]
    overlays = []
    ma = None
    for i, rule in enumerate(bt.rules):
        _, lines, average = bt.factor(rule)
        if ma is None:
            ma = average
        for j, (label, role, values) in enumerate(lines):
            overlays.append({"id": f"{rule['kind']}_{i}_{j}", "label": label, "color_role": role,
                             "values": values[bt.first:]})
    benchmarks = _benchmarks(bt, curve, notes)
    if len(benchmarks) > 1:
        notes.append("Benchmark returns use each series' trading currency.")
    return {"ticker": bt.ticker, "title": bt.title,
            "period": {"start": dates[0], "end": dates[-1], "freq": bt.freq, "bars": len(dates)},
            "bars": [{k: b[k] for k in ("date", "open", "high", "low", "close", "volume")} for b in bt.bars[bt.first:]],
            "overlays": overlays, "trade_markers": markers,
            "pnl_curve": {"dates": dates, "pnl": pnl, "pct": [100 * p / capital for p in pnl], "drawdown_pct": drawdown,
                          "exposure": exposure, "benchmarks": benchmarks},
            "sub_panels": _panels(bt, ma, drawdown, exposure), "stats": _stats(bt, simulation),
            "trades": trades, "notes": list(dict.fromkeys(notes)), "source": bt.history.source,
            "ingested_at": bt.history.ingested_at, "fixture": bt.history.fixture}


OBJECTIVES = {
    "sharpe": "sharpe", "sortino": "sortino", "calmar": "calmar", "cagr": "cagr_pct", "cagr_pct": "cagr_pct",
    "return": "total_return_pct", "total_return": "total_return_pct", "total_return_pct": "total_return_pct",
    "pnl": "pnl", "win_ratio_pct": "win_ratio_pct", "max_dd_pct": "max_dd_pct", "min_dd": "max_dd_pct",
    "profit_factor": "profit_factor",
}
POINT_METRICS = ("total_return_pct", "cagr_pct", "sharpe", "sortino", "calmar", "max_dd_pct", "ann_vol_pct")


def _sweep_values(rule, key, value):
    if rule["kind"] == "regime_hmm":
        return list(range(2, 7))
    if key == "ma_type":
        return ["SMA", "EMA"]
    if key == "mode":
        return ["reversion", "breakout"]
    if isinstance(value, int):
        # Explore familiar lookbacks first, then nearby periods. Dense single-parameter strategies can
        # still fill the trial budget without repeating the same rule.
        ends = (max(1, value // 4), min(2520, max(300, value * 3)))
        anchors = [max(1, min(2520, round(value * scale))) for scale in (0.5, 0.75, 1.25, 1.5, 2)]
        near = sorted(range(ends[0], ends[1] + 1), key=lambda candidate: abs(candidate - value))
        return list(dict.fromkeys([value, *anchors, *near]))
    if key in ("low", "high"):
        return list(dict.fromkeys([value, *range(10, 95, 5)]))
    if key in ("k", "mult"):
        return list(dict.fromkeys([value, *(x / 4 for x in range(1, 25))]))
    if key == "max_vol_pct":
        return list(dict.fromkeys([value, *range(5, 105, 5)]))
    if key == "threshold":
        return list(dict.fromkeys([value, *(x / 2 for x in range(-20, 21))]))
    if key in ("entry_z", "exit_z"):
        return list(dict.fromkeys([value, *(x / 4 for x in range(-16, 13))]))
    return []


def _trial_rules(rules, limit, token):
    yield rules
    if limit == 1:
        return
    axes = [(i, key, choices) for i, rule in enumerate(rules) for key, value in rule.items()
            if key not in ("kind", "benchmark") and (choices := _sweep_values(rule, key, value))]
    if not axes:
        return
    base = tuple(rules[i][key] for i, key, _ in axes)
    seen = {base}
    count = 1
    rng = random.Random(42)
    # Test per-axis changes first, then local combinations. Fall back to denser alternatives
    # when a single axis or ordering constraints leave the local grid short of the budget.
    for attempt in range(limit * 40):
        if attempt % 64 == 0:
            token.check()
        if attempt < 5 * len(axes):
            j = attempt % len(axes)
            i, key, choices = axes[j]
            variants = [v for v in choices if v != rules[i][key]]
            if attempt // len(axes) >= len(variants):
                continue
            values = list(base)
            values[j] = variants[attempt // len(axes)]
        elif len(axes) == 1:
            values = axes[0][2][attempt - 5:attempt - 4]
            if not values:
                return
        else:
            width = 11 if attempt < limit * 3 else None
            values = [rng.choice(choices[:width]) for _, _, choices in axes]
        coordinate = tuple(values)
        if coordinate in seen:
            continue
        seen.add(coordinate)
        trial = [dict(rule) for rule in rules]
        for (i, key, _), value in zip(axes, values):
            trial[i][key] = value
        if all(map(_valid_rule, trial)):
            yield trial
            count += 1
            if count >= limit:
                return


def _point(bt, index, rules, simulation):
    curves, trades, *_ = simulation
    base = bt.settings["initial_capital"]
    metrics, _, _ = _performance(curves[0], base, bt.ann, _years(bt.dates[bt.first:], bt.ann, initial_bar=True))
    closed = [trade for trade in trades if not trade["open"]]
    params, changes = {}, []
    for i, (rule, original) in enumerate(zip(rules, bt.rules)):
        for key, value in rule.items():
            if key == "kind":
                continue
            label = key if len(rules) == 1 else f"{i + 1}.{key}"
            params[label] = value
            if value != original[key]:
                changes.append(f"{label}={value}")
    return {"id": f"trial_{index + 1}", "label": ", ".join(changes) if changes else "Base strategy",
            "params": params, "rules": rules, **{key: metrics[key] for key in POINT_METRICS},
            "win_ratio_pct": 100 * _ratio(sum(t["net_pnl"] > 0 for t in closed), len(closed)),
            "trades": len(closed), "avg_duration": _ratio(sum(t["bars"] for t in closed), len(closed)),
            "pnl": curves[0][-1] - base, "pareto": False}


def _pareto(points, token):
    coordinates = [(p["total_return_pct"], p["sharpe"], -p["max_dd_pct"]) for p in points]
    ordered = sorted(set(coordinates), reverse=True)
    frontier = set()
    for j, point in enumerate(ordered):
        if j % 32 == 0:
            token.check()
        # In descending lexicographic order a later point cannot dominate an earlier one.
        if not any(other[1] >= point[1] and other[2] >= point[2] for other in frontier):
            frontier.add(point)
    for point, coordinate in zip(points, coordinates):
        point["pareto"] = coordinate in frontier


QUANTILES = (("p5", 0.05), ("p25", 0.25), ("p50", 0.50), ("p75", 0.75), ("p95", 0.95))


def _quantiles(values):
    ordered = sorted(values)
    n = len(ordered) - 1
    out = {}
    for key, q in QUANTILES:
        index = q * n
        lo = math.floor(index)
        out[key] = ordered[lo] + (ordered[math.ceil(index)] - ordered[lo]) * (index - lo)
    return out


def _histogram(values, bins=24):
    lo, hi = min(values), max(values)
    if lo == hi:
        pad = max(1, abs(lo) * 0.01)
        lo, hi = lo - pad, hi + pad
    step = (hi - lo) / bins
    edges = [lo + i * step for i in range(bins)] + [hi]
    counts = [0] * bins
    for value in values:
        counts[min(bins - 1, bisect_right(edges, value) - 1)] += 1
    return {"edges": edges, "counts": counts}


def _monte_carlo(returns, bh_returns, years, scenarios, seed, token):
    """Sample paired strategy/BH returns in circular 21-bar blocks to retain shared market shocks."""
    horizon = len(returns)
    block = 21
    marks = [round(horizon * i / min(horizon, 40)) for i in range(min(horizon, 40) + 1)]
    fan_samples = [[] for _ in marks]
    final, worst, cagr = [], [], []
    losses = beat = 0
    rng = random.Random(seed)
    # Repeated input makes the wraparound a slice and works for paths shorter than one block.
    growth = [max(0.0, 1 + r) for r in returns] * (1 + math.ceil(block / horizon))
    benchmark = [1 + r for r in bh_returns] * (1 + math.ceil(block / horizon))
    for i in range(scenarios):
        if i % 16 == 0:
            token.check()
        balance = bh_balance = peak = 1.0
        mdd = 0.0
        step, next_mark = 0, 1
        fan_samples[0].append(0.0)
        while step < horizon:
            start = rng.randrange(horizon)
            end = start + min(block, horizon - step)
            for j in range(start, end):
                balance *= growth[j]
                bh_balance *= benchmark[j]
                peak = max(peak, balance)
                mdd = max(mdd, 1 - balance / peak)
                step += 1
                if step == marks[next_mark]:
                    fan_samples[next_mark].append(100 * (balance - 1))
                    next_mark += 1
        final.append(100 * (balance - 1))
        worst.append(100 * mdd)
        cagr.append(_cagr(balance, years))
        losses += balance < 1
        beat += balance > bh_balance
    samples = [_quantiles(values) for values in fan_samples]
    defined_cagr = [value for value in cagr if value is not None]
    cagr_percentiles = _quantiles(defined_cagr) if len(defined_cagr) == scenarios else dict.fromkeys(key for key, _ in QUANTILES)
    return {"scenarios": scenarios, "block": block, "seed": seed, "cagr_pct": cagr_percentiles,
            "max_dd_pct": _quantiles(worst), "final_return_pct": _quantiles(final),
            "prob_loss_pct": 100 * losses / scenarios, "prob_beat_bh_pct": 100 * beat / scenarios,
            "fan": {"step_labels": marks, **{key: [sample[key] for sample in samples] for key, _ in QUANTILES}},
            "hist_return": _histogram(final), "hist_mdd": _histogram(worst)}


def h_presets(_query):
    return {"presets": [
        {"id": key, "name": name, "name_pt": pt, "category": category, "description": desc, "description_pt": desc_pt,
         "rules": [{"kind": kind, **RULE_DEFAULTS[kind]} for kind in kinds],
         "logic": "AND", "settings": dict(DEFAULT_SETTINGS), "sub_panels": list(panels)}
        for key, name, pt, category, desc, desc_pt, kinds, panels in PRESETS
    ]}


def _saved():
    items = json.loads(store.kv_get(SAVED_KEY) or "[]")
    if not isinstance(items, list):
        raise ValueError("Saved strategies must be an array")
    return items


def h_strategies(_query):
    return {"items": _saved()}


def h_strategies_post(body):
    action = _choice(body.get("action"), ("SAVE", "DELETE"), "action")
    # Protect the read/modify/write in the worker, where the HTTP handlers run on separate threads.
    with _saved_lock:
        items = _saved()
        if action == "SAVE":
            strategy = body.get("strategy")
            if not isinstance(strategy, dict):
                raise ValueError("strategy must be an object")
            key = strategy.get("id") or body.get("id") or uuid.uuid4().hex
            if not isinstance(key, str):
                raise ValueError("id must be a string")
            item = {**strategy, "id": key}
            index = next((i for i, existing in enumerate(items) if existing["id"] == key), len(items))
            items[index:index + 1] = [item]
        else:
            key = body.get("id")
            if not isinstance(key, str) or not key:
                raise ValueError("id is required for delete")
            items = [item for item in items if item["id"] != key]
        store.kv_set(SAVED_KEY, json.dumps(items, ensure_ascii=False, allow_nan=False))
    return {"ok": True, "items": items}


def h_run(body):
    bt = Backtest(body)
    # Key all effective data, including historical corrections and as-of benchmark observations.
    payload = (bt.ticker, bt.title, bt.freq, bt.first, bt.settings, bt.rules, bt.logic, bt.panels, bt.benchmarks,
               bt.bars, bt.aligned, bt.input_notes, bt.history.source, bt.history.ingested_at, bt.history.fixture)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    result, stamp, _ = kvcache.cached(f"bt_run:v1:{digest}", rulebt.CACHE_TTL, lambda: _run(bt))
    if result["ingested_at"] is None:
        result["ingested_at"] = stamp
    return result


def h_optimize(body):
    objective = _choice(body.get("objective") or "sharpe", tuple(key.upper() for key in OBJECTIVES), "objective").lower()
    max_trials = _number(body.get("max_trials", 250), "max_trials", 1, 1e9, whole=True)
    scenarios = _number(body.get("mc_scenarios", 1000), "mc_scenarios", 1, 1e9, whole=True)
    seed = _number(body.get("seed", 42), "seed", -2**53 + 1, 2**53 - 1, whole=True)
    bt = Backtest(body)
    key = OBJECTIVES[objective]
    multiplier = -1 if key == "max_dd_pct" else 1
    points = []
    best = best_curve = None
    best_score = -math.inf
    for i, rules in enumerate(_trial_rules(bt.rules, min(max_trials, 600), bt.token)):
        bt.token.check()
        simulation = _simulate(bt, bt.signals(rules))
        point = _point(bt, i, rules, simulation)
        points.append(point)
        if key == "profit_factor":
            net = [trade["net_pnl"] for trade in simulation[1] if not trade["open"]]
            wins, losses = sum(v for v in net if v > 0), -sum(v for v in net if v < 0)
            score = wins / losses if losses else (math.inf if wins else 0.0)
        else:
            value = point[key]
            score = multiplier * value if value is not None else -math.inf
        if best is None or score > best_score:
            best, best_curve = point, simulation[0][0]
            best_score = score
    _pareto(points, bt.token)
    benchmarks = _benchmarks(bt, best_curve, bt.input_notes)
    paths = _monte_carlo(_period_returns(best_curve, bt.settings["initial_capital"]),
                         _period_returns(bt.c[bt.first:], bt.c[bt.first]), _years(bt.dates[bt.first:], bt.ann, initial_bar=True),
                         min(scenarios, 5000), seed, bt.token)
    return {"ticker": bt.ticker, "objective": objective, "trials_run": len(points), "mc_scenarios": paths["scenarios"],
            "points": points, "best": best, "benchmarks": benchmarks, "monte_carlo": paths}


ROUTES_GET = [(r"^/api/bt/presets$", h_presets), (r"^/api/bt/strategies$", h_strategies)]
ROUTES_POST = [(r"^/api/bt/run$", h_run), (r"^/api/bt/optimize$", h_optimize), (r"^/api/bt/strategies$", h_strategies_post)]
