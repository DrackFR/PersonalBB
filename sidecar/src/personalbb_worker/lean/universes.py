"""LEAN dynamic universes on PersonalBB data: add_universe(coarse[, fine]), add_universe(fundamental_selector),
self.universe.etf(...), self.universe.top / dollar_volume.top / qc_500, and the framework selection models
(Fundamental / CoarseFundamental / FineFundamental / ETFConstituents / QC500 / EmaCross universe selection).

Candidate pools (the run parameter `universe`, default from the account currency):
  US100   a fixed list of ~100 large US companies that PersonalBB can price (S&P 100-style, as listed in 2025).
          SURVIVORSHIP BIAS: today's large caps are applied to the past; delisted names are absent.
  IBOV / IBXX / IBXL / IBRA / SMLL / IDIV / …  members of a B3 index from MEMB (B3's carteira do dia, i.e. TODAY's
          composition): survivorship and look-ahead in membership — the past index held other names.
  B3PIT   pitshares' point-in-time universe: companies registered at CVM and listed on each date (FCA), priced
          from local bars (price_bar, COTAHIST included), ranked by mean traded value over the 92 days to the date.
          Free of survivorship only as far as delisted prices exist locally (import COTAHIST for that).
Coarse data at a selection on session d (LEAN selects at midnight): the last close (as traded / as restated) and
volume of d−1, dollar_volume = close × volume; fine / fundamental fields from filings received by d−1
(fundamentals.py). ETF constituents: B3 ETFs map to their index (BOVA11 → IBOV, SMAL11 → SMLL, BRAX11 → IBXX,
PIBB11 → IBXL, DIVO11 → IDIV, FIND11 → IFNC, MATB11 → IMAT, ISUS11 → ISEE, ECOO11 → ICO2) with B3's weights of today;
SPY / IVV / VOO map to US100 without weights (approximation, logged); other ETFs are unsupported.
Securities leaving a dynamic universe stay subscribed while they are held (as in LEAN); they are not liquidated.
"""

import math
from datetime import date, datetime, timedelta

from .fundamentals import Fundamental, MorningstarSectorCode
from .naming import Pascal, hook
from .symbols import Symbol, as_symbol, key

US100 = ("AAPL MSFT NVDA AMZN GOOGL META BRK-B AVGO TSLA JPM LLY V UNH XOM MA JNJ PG HD COST ABBV WMT NFLX BAC KO CRM "
         "CVX MRK ORCL AMD PEP ADBE TMO LIN ACN MCD CSCO ABT WFC DHR DIS INTU QCOM TXN IBM AMGN CAT VZ PM GE NOW ISRG "
         "NEE CMCSA SPGI UNP RTX PFE HON GS LOW T BKNG UBER AXP AMAT ELV COP MS PLD BLK SYK TJX VRTX LMT DE C MDT "
         "CB ADP BMY REGN MMC SCHW GILD ADI SBUX MDLZ PANW LRCX CI MU SO ZTS BA MO DUK CL SHW ICE EQIX TGT USB").split()
B3_ETF_INDEX = {"BOVA11": "IBOV", "BOVB11": "IBOV", "BOVV11": "IBOV", "BOVX11": "IBOV", "SMAL11": "SMLL",
                "BRAX11": "IBXX", "PIBB11": "IBXL", "DIVO11": "IDIV", "FIND11": "IFNC", "MATB11": "IMAT",
                "ISUS11": "ISEE", "ECOO11": "ICO2", "IBOV": "IBOV"}
US_ETF_POOL = {"SPY": "US100", "IVV": "US100", "VOO": "US100", "SPLG": "US100", "OEF": "US100"}
B3_POOLS = {"IBOV", "IBXX", "IBXL", "IBRA", "SMLL", "MLCX", "IDIV", "IVBX", "IGCX", "IGCT", "IGNM", "ITAG", "ICO2",
            "ISEE", "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB"}


class _Unchanged:
    def __repr__(self):
        return "Universe.Unchanged"


class Universe:
    UNCHANGED = Unchanged = _Unchanged()
    SELECTED = Selected = None
    ENERGY = 309

    def __init__(self, model):
        self._model = model
        self.symbol = Symbol(f"UNIVERSE-{id(model) % 100000}")
        self.data_type = Fundamental
        self.members = {}

    @property
    def selected(self):
        return list(getattr(self._model, "_last", None) or [])

    @staticmethod
    def etf(symbol, universe_settings=None, universe_filter_func=None, **kw):
        return ETFUniverse(symbol, universe_filter_func or kw.get("selector"))

    ETF = etf


class ETFConstituentData(Pascal):
    def __init__(self, symbol, weight, time):
        self.symbol = as_symbol(symbol)
        self.weight = weight
        self.shares_held = None
        self.market_value = None
        self.last_update = time
        self.time = self.end_time = time


class UniverseHelper(Pascal):
    """algorithm.universe: etf(...), top(n), dollar_volume.top(n), qc_500."""

    def __init__(self, algo):
        self._algo = algo

    def etf(self, symbol, universe_settings=None, universe_filter_func=None, **kw):
        return ETFUniverse(symbol, universe_filter_func if callable(universe_filter_func) else
                           (universe_settings if callable(universe_settings) else kw.get("selector")))

    def top(self, n):
        return CoarseUniverse(lambda coarse: [c.symbol for c in sorted(coarse, key=lambda c: -c.dollar_volume)[:int(n)]])

    @property
    def dollar_volume(self):
        return self

    @property
    def qc_500(self):
        return CoarseUniverse(lambda coarse: [c.symbol for c in coarse], pool="US100", label="QC500 → US100")

    @property
    def unchanged(self):
        return Universe.UNCHANGED


def _call(f, *args):
    return f(*args) if callable(f) else None


class DynamicUniverse(Pascal):
    """A selection run before every session; engine._universe calls select_symbols(algo, when)."""
    liquidate_removed = False

    def __init__(self, pool=None, label=""):
        self.pool = pool
        self.label = label
        self._last = None

    def select_symbols(self, algo, when):
        bt = algo._bt
        out = self._select_impl(algo, when, bt)
        if out is None or out is Universe.UNCHANGED:
            return None
        syms = [as_symbol(x) if not isinstance(x, Symbol) else x for x in out]
        self._last = syms
        return syms

    def _select_impl(self, algo, when, bt):  # pragma: no cover - abstract
        return None

    def preload(self, bt, when):
        bt.universe_candidates(self.pool, when)


class CoarseUniverse(DynamicUniverse):
    """add_universe(coarse) / add_universe(coarse, fine) / add_universe(fundamental_selector)."""

    def __init__(self, coarse, fine=None, pool=None, label=""):
        super().__init__(pool, label)
        self.coarse, self.fine = coarse, fine

    def _select_impl(self, algo, when, bt):
        cands = bt.universe_candidates(self.pool, when)
        r = _call(self.coarse, cands)
        if r is None or r is Universe.UNCHANGED:
            return r
        syms = [x.symbol if isinstance(x, Fundamental) else x for x in r]
        if self.fine is None:
            return syms
        keep = {key(s) for s in syms}
        fine = [c for c in cands if key(c.symbol) in keep]
        r2 = _call(self.fine, fine)
        if r2 is None or r2 is Universe.UNCHANGED:
            return r2
        return [x.symbol if isinstance(x, Fundamental) else x for x in r2]


class ETFUniverse(DynamicUniverse):
    def __init__(self, etf, selector=None):
        super().__init__(None, f"ETF {etf}")
        self.etf = str(getattr(etf, "value", etf)).upper()
        self.selector = selector

    def preload(self, bt, when):
        from .symbols import personalbb_id
        for t, _ in bt.etf_constituents(self.etf, when) or []:
            did = personalbb_id(t)
            s = bt.provider_series(did)
            if s is not None:
                bt._cal_extra[did] = s

    def _select_impl(self, algo, when, bt):
        rows = bt.etf_constituents(self.etf, when)
        if rows is None:
            from .symbols import UnsupportedData
            raise UnsupportedData(f"ETF constituents of {self.etf} are not available (B3 index ETFs, and SPY/IVV/VOO as US100)")
        data = [ETFConstituentData(t, w, when) for t, w in rows]
        if self.selector is None:
            return [d.symbol for d in data]
        r = self.selector(data)
        if r is None or r is Universe.UNCHANGED:
            return r
        return [x.symbol if isinstance(x, ETFConstituentData) else x for x in r]


# ---------------------------------------------------------------- framework selection models

class FundamentalUniverseSelectionModel(DynamicUniverse):
    """LEAN's base: override select(algorithm, fundamental) (new API) or select_coarse / select_fine (old API), or
    pass a selector function."""

    def __init__(self, *args, **kw):
        super().__init__(kw.get("pool"))
        a = [x for x in args if callable(x)]
        self._selector = a[0] if a else None
        self.filter_fine_data = bool(args[0]) if args and isinstance(args[0], bool) else True

    def _select_impl(self, algo, when, bt):
        cands = bt.universe_candidates(self.pool, when)
        if self._selector is not None:
            r = self._selector(cands)
        else:
            new = hook(self, "select", FundamentalUniverseSelectionModel)
            if new is not None:
                r = new(algo, cands)
            else:
                c = hook(self, "select_coarse", FundamentalUniverseSelectionModel)
                f = hook(self, "select_fine", FundamentalUniverseSelectionModel)
                r = c(algo, cands) if c else [x.symbol for x in cands]
                if r is not None and r is not Universe.UNCHANGED and f is not None and self.filter_fine_data:
                    keep = {key(x.symbol if isinstance(x, Fundamental) else x) for x in r}
                    r = f(algo, [x for x in cands if key(x.symbol) in keep])
        if r is None or r is Universe.UNCHANGED:
            return r
        return [x.symbol if isinstance(x, Fundamental) else x for x in r]

    def select_coarse(self, algorithm, coarse):
        return [c.symbol for c in coarse]

    def select_fine(self, algorithm, fine):
        return [f.symbol for f in fine]


class CoarseFundamentalUniverseSelectionModel(FundamentalUniverseSelectionModel):
    def __init__(self, coarse_selector=None, universe_settings=None, *a):
        super().__init__(coarse_selector)


class FineFundamentalUniverseSelectionModel(FundamentalUniverseSelectionModel):
    def __init__(self, coarse_selector=None, fine_selector=None, universe_settings=None, *a):
        super().__init__()
        self._coarse, self._fine = coarse_selector, fine_selector

    def _select_impl(self, algo, when, bt):
        return CoarseUniverse(self._coarse, self._fine, self.pool)._select_impl(algo, when, bt)


class QC500UniverseSelectionModel(FundamentalUniverseSelectionModel):
    """LEAN's QC500 (top 500 US by dollar volume with sector caps) → here simply the US100 pool (logged)."""

    def __init__(self, *a, **k):
        super().__init__(pool="US100")


class ETFConstituentsUniverseSelectionModel(DynamicUniverse):
    def __init__(self, etf_symbol, universe_settings=None, universe_filter_func=None, *a):
        super().__init__()
        self._u = ETFUniverse(etf_symbol, universe_filter_func if callable(universe_filter_func) else
                              (universe_settings if callable(universe_settings) else None))

    def _select_impl(self, algo, when, bt):
        return self._u._select_impl(algo, when, bt)

    def preload(self, bt, when):
        self._u.preload(bt, when)


class EmaCrossUniverseSelectionModel(DynamicUniverse):
    """Coarse prices: the `universe_count` symbols with the largest (fast EMA − slow EMA) / slow EMA among those with
    fast > slow (LEAN's model, fast 100 / slow 300 on daily closes)."""

    def __init__(self, fast_period=100, slow_period=300, universe_count=500, universe_settings=None):
        super().__init__()
        self.fast, self.slow, self.count = fast_period, slow_period, universe_count
        self.ema = {}

    def _select_impl(self, algo, when, bt):
        from .indicators import ExponentialMovingAverage
        cands = bt.universe_candidates(self.pool, when)
        scored = []
        for c in cands:
            k = key(c.symbol)
            if k not in self.ema:
                f, s = ExponentialMovingAverage(self.fast), ExponentialMovingAverage(self.slow)
                for b in bt.bars_before(c.symbol, self.slow):
                    f.update(b.end_time, b.close)
                    s.update(b.end_time, b.close)
                self.ema[k] = (f, s, when)
            f, s, last = self.ema[k]
            if last != when and math.isfinite(c.price):
                f.update(when, c.price)
                s.update(when, c.price)
                self.ema[k] = (f, s, when)
            if f.is_ready and s.is_ready and f.current.value > s.current.value and s.current.value:
                scored.append(((f.current.value - s.current.value) / s.current.value, c.symbol))
        scored.sort(key=lambda x: -x[0])
        return [s for _, s in scored[:self.count]]


def coarse_for(bt, ticker: str, data_id: str, when: datetime) -> Fundamental | None:
    """The Fundamental of one candidate at a selection made before session `when` (data of the previous session)."""
    s = bt.provider_series(data_id)
    if s is None or not s.dates:
        return None
    from bisect import bisect_left
    d = when.date() if isinstance(when, datetime) else when
    i = bisect_left(s.dates, d) - 1
    if i < 0 or (d - s.dates[i]).days > 10:
        return None
    prev = s.dates[i]
    f = Fundamental(Symbol(ticker), datetime.combine(prev, datetime.min.time()), s.close[i], s.volume[i], None,
                    raw_price=s.raw_close[i], facts_fn=lambda: bt.facts_for(ticker, data_id), has_data=True,
                    first_trade=s.dates[0])
    f.market = "brazil" if s.market == "B3" else "usa"
    return f


__all__ = ["Universe", "UniverseHelper", "ETFConstituentData", "CoarseUniverse", "ETFUniverse",
           "FundamentalUniverseSelectionModel", "CoarseFundamentalUniverseSelectionModel",
           "FineFundamentalUniverseSelectionModel", "QC500UniverseSelectionModel", "ETFConstituentsUniverseSelectionModel",
           "EmaCrossUniverseSelectionModel", "MorningstarSectorCode", "US100", "timedelta", "date"]
