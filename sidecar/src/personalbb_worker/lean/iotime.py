"""Data-loading time, kept apart from the backtest's time limit.

A strategy's first run of the day may have to download a lot before it can trade: SEC companyfacts and prices for
a 100-company universe, CVM filings, B3 option chains. That is network time, not the strategy's computing time, so
it must not eat the backtest limit (300 s by default): on a cold cache the Greenblatt magic formula used to die at
the limit while still downloading, and the same run took a few seconds once the files were cached.

TimedProvider wraps the run's data provider and measures every call into it (prices, universes, fundamentals,
options, risk-free rate). The engine subtracts that time from its own clock; data loading has its own, longer cap
(PERSONALBB_ALGO_DATA_LIMIT, default 1800 s). The parent process reads `snapshot()` through the child's heartbeat
to keep its kill timer in step and to show what is being loaded.
"""

import os
import threading
import time as _time

DATA_LIMIT = float(os.environ.get("PERSONALBB_ALGO_DATA_LIMIT", "1800"))  # 0 = no cap
SHOW_AFTER = 0.5  # a call shows as "loading" only once it has taken this long (cache hits stay "running")

# provider attributes that are bookkeeping, not data loading: passed through untimed
_UNTIMED = frozenset({"set_option_budget", "option_requests"})


class DataTimeLimit(BaseException):
    """Data loading went past its cap. A BaseException so a strategy's (or the engine's) `except Exception` around a
    data call cannot swallow it and carry on without data; runner.classify_error reports it as a timeout."""


def allowed_io(io_seconds: float, limit: float | None = None) -> float:
    """Data seconds the parent adds to the backtest limit before killing the child (0 = no cap, as in the child)."""
    limit = DATA_LIMIT if limit is None else limit
    return io_seconds if not limit else min(io_seconds, limit)


def _label(name: str, args) -> str:
    first = args[0] if args else ""
    if name == "load":
        return f"preços / prices {first}"
    if name == "facts":
        return f"fundamentos / fundamentals {args[1] if len(args) > 1 else first}"
    if name in ("pool", "etf_weights"):
        return f"universo / universe {first}"
    if name.startswith("option"):
        return f"opções / options {first}"
    if name == "risk_free":
        return "taxa livre de risco / risk-free rate"
    return name


class TimedProvider:
    """Proxy around a feed.Provider: every public method call is timed; attributes pass through."""

    def __init__(self, inner, data_limit_s: float | None = None):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_lock", threading.Lock())
        object.__setattr__(self, "data_limit", DATA_LIMIT if data_limit_s is None else data_limit_s)
        object.__setattr__(self, "_done", 0.0)        # seconds spent in finished calls
        object.__setattr__(self, "_since", None)      # monotonic start of the outermost call in progress
        object.__setattr__(self, "_depth", 0)
        object.__setattr__(self, "_what", "")
        object.__setattr__(self, "calls", 0)

    @property
    def inner(self):
        return self._inner

    @property
    def io_seconds(self) -> float:
        """Data-loading seconds so far, including a call still in progress."""
        with self._lock:
            return self._done + ((_time.monotonic() - self._since) if self._since is not None else 0.0)

    @property
    def over_limit(self) -> bool:
        return bool(self.data_limit) and self.io_seconds > self.data_limit

    def snapshot(self) -> dict:
        with self._lock:
            cur = (_time.monotonic() - self._since) if self._since is not None else 0.0
            busy = cur >= SHOW_AFTER
            return {"io": round(self._done + cur, 2), "busy": busy, "what": self._what if busy else "", "calls": self.calls}

    def check(self):
        if self.over_limit:
            raise DataTimeLimit(f"data loading time limit reached ({self.data_limit:.0f} s of downloads)")

    def __getattr__(self, name):
        if name == "_inner":  # copy / pickle look attributes up before __init__ ran
            raise AttributeError(name)
        attr = getattr(self._inner, name)
        if name.startswith("_") or name in _UNTIMED or not callable(attr):
            return attr

        def timed(*args, **kw):
            self.check()
            with self._lock:
                outer = self._depth == 0
                self._depth += 1
                if outer:
                    self._since = _time.monotonic()
                    self._what = _label(name, args)
                    self.__dict__["calls"] = self.calls + 1
            try:
                return attr(*args, **kw)
            finally:
                with self._lock:
                    self._depth -= 1
                    if self._depth == 0 and self._since is not None:
                        self._done += _time.monotonic() - self._since
                        self._since = None

        return timed

    def __setattr__(self, name, value):
        if name in ("_done", "_since", "_depth", "_what", "calls"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._inner, name, value)
