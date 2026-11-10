"""LEAN symbols and their PersonalBB data ids.

A Symbol compares and hashes like its ticker string (case-insensitive), so `data["SPY"]`, `portfolio["SPY"]` and
`portfolio[symbol]` all reach the same entry, as LEAN's implicit string conversion allows.

personalbb_id(ticker, security_type, market) maps a LEAN subscription to the id the worker's price path serves:
  equity, Market.USA (default)     SPY        -> SPY.US          (Tiingo / Polygon / Yahoo fallback)
  equity, B3 shape or Market.BRAZIL PETR4     -> PETR4           (brapi / COTAHIST, dividend-adjusted)
  equity, Yahoo exchange suffix    SAP.DE     -> SAP.DE.YF
  equity, Market.INDIA             RELIANCE   -> RELIANCE.NS.YF
  forex                            EURUSD     -> EURUSD_X.YF     (Yahoo EURUSD=X)
  crypto                           BTCUSD     -> BTC-USD.CRYPTO  (Coinbase / Binance public data)
  index                            SPX        -> IDX_GSPC.YF     (Yahoo ^GSPC); IBOV -> IBOV.IDX
A ticker that already is a PersonalBB id (AAPL.US, BTC-USD.CRYPTO, SAP.DE.YF, CDI.IDX) passes through.
Options, futures, CFDs and custom data have no daily source here: UnsupportedData.
"""

import re

from .enums import Market, SecurityType
from .naming import Pascal

B3_SHAPE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
PBB_SUFFIX = re.compile(r"\.(US|CRYPTO|CR|YF|IDX|CMD|FX|PERP)$")
CRYPTO_QUOTES = ("USDT", "USDC", "BUSD", "USD", "EUR", "GBP", "BRL", "BTC", "ETH", "JPY")
YAHOO_SUFFIXES = {
    "TO", "V", "NE", "CN", "MX", "BA", "SN", "L", "IL", "DE", "F", "BE", "DU", "HM", "HA", "MU", "SG", "PA", "AS", "BR",
    "LS", "IR", "MI", "MC", "SW", "VI", "ST", "OL", "CO", "HE", "IC", "TL", "RG", "VS", "AT", "WA", "PR", "BD", "RO", "IS",
    "T", "HK", "SS", "SZ", "KS", "KQ", "TW", "TWO", "SI", "AX", "NZ", "NS", "BO", "JK", "KL", "BK", "TA", "JO", "SR", "QA",
    "KW", "CA"}
INDEX_MAP = {"SPX": "^GSPC", "GSPC": "^GSPC", "NDX": "^NDX", "DJI": "^DJI", "DJIA": "^DJI", "RUT": "^RUT", "VIX": "^VIX",
             "N225": "^N225", "NIKKEI": "^N225", "FTSE": "^FTSE", "DAX": "^GDAXI", "HSI": "^HSI", "NIFTY50": "^NSEI",
             "NIFTY": "^NSEI", "STOXX50E": "^STOXX50E", "SX5E": "^STOXX50E", "CAC": "^FCHI"}
BR_MARKETS = {Market.BRAZIL, Market.B3, "bmf", "bovespa"}


class UnsupportedData(LookupError):
    """A subscription this engine cannot feed (options, futures, CFDs, custom data, unknown markets)."""


def yahoo_id(sym: str) -> str:
    s = sym.strip().upper()
    if s.startswith("^"):
        s = "IDX_" + s[1:]
    return s.replace("=", "_") + ".YF"


def split_crypto(ticker: str) -> tuple[str, str]:
    s = ticker.upper().replace("/", "").replace("-", "")
    for q in CRYPTO_QUOTES:
        if s.endswith(q) and len(s) > len(q):
            return s[:-len(q)], q
    return s, "USD"


def personalbb_id(ticker: str, security_type=None, market: str | None = None) -> str:
    """The worker id whose daily bars feed this LEAN subscription (see module doc)."""
    t = str(ticker).strip().upper()
    st = SecurityType.EQUITY if security_type is None else int(security_type)
    mk = (market or "").lower()
    if not t:
        raise UnsupportedData("empty ticker")
    if PBB_SUFFIX.search(t):
        return t
    if st in (SecurityType.EQUITY, SecurityType.BASE):
        if mk in BR_MARKETS or B3_SHAPE.match(t):
            return t
        if "." in t and t.rsplit(".", 1)[1] in YAHOO_SUFFIXES:
            return yahoo_id(t)
        if mk in (Market.INDIA, Market.NSE):
            return yahoo_id(f"{t}.NS")
        if mk and mk not in (Market.USA, "", Market.INTERACTIVE_BROKERS):
            raise UnsupportedData(f"equity market {mk!r} has no daily source in PersonalBB")
        return f"{t.replace('.', '-')}.US"
    if st == SecurityType.FOREX:
        pair = t.replace("/", "")
        if not re.fullmatch(r"[A-Z]{6}", pair):
            raise UnsupportedData(f"forex pair {t!r}")
        return yahoo_id(f"{pair}=X")
    if st == SecurityType.CRYPTO:
        base, quote = split_crypto(t)
        if quote in ("USDT", "USDC", "BUSD"):
            quote = "USD"  # stablecoin quotes: the USD pair's history (same price to a fraction of a percent)
        return f"{base}-{quote}.CRYPTO"
    if st == SecurityType.INDEX:
        if t in ("IBOV", "IBOVESPA", "BVSP"):
            return "IBOV.IDX"
        return yahoo_id(INDEX_MAP.get(t, t if t.startswith("^") else "^" + t))
    kind = {SecurityType.OPTION: "options", SecurityType.FUTURE: "futures", SecurityType.CFD: "CFDs",
            SecurityType.FUTURE_OPTION: "future options", SecurityType.INDEX_OPTION: "index options",
            SecurityType.CRYPTO_FUTURE: "crypto futures", SecurityType.COMMODITY: "commodities"}.get(st, "this type")
    raise UnsupportedData(f"{kind} are not supported by the PersonalBB daily engine")


def default_market(security_type) -> str:
    st = int(security_type)
    return {SecurityType.FOREX: Market.OANDA, SecurityType.CRYPTO: Market.COINBASE}.get(st, Market.USA)


class SecurityIdentifier(Pascal):
    def __init__(self, symbol: str, security_type, market: str):
        self.symbol, self.security_type, self.market = symbol, security_type, market
        self.date = None
        self.has_underlying = False

    def __str__(self):
        return f"{self.symbol} {self.market}"

    __repr__ = __str__


class Symbol(Pascal):
    """A ticker with its security type and market; equal to (and hashed as) its upper-case ticker string."""

    def __init__(self, value, security_type=None, market: str | None = None):
        if isinstance(value, Symbol):
            security_type, market, value = value.security_type, value.id.market, value.value
        st = SecurityType.EQUITY if security_type is None else security_type
        object.__setattr__(self, "value", str(value).strip().upper())
        object.__setattr__(self, "security_type", st)
        object.__setattr__(self, "id", SecurityIdentifier(self.value, st, market or default_market(st)))
        object.__setattr__(self, "underlying", None)
        object.__setattr__(self, "has_underlying", False)
        object.__setattr__(self, "is_canonical_", False)

    @staticmethod
    def create(ticker, security_type=None, market=None, alias=None, base_data_type=None):
        return Symbol(ticker, security_type, market)

    @staticmethod
    def create_base(base_type, underlying, market=None):
        return Symbol(f"{underlying}", SecurityType.BASE, market)

    @property
    def ID(self):
        return self.id

    @property
    def Value(self):
        return self.value

    def is_canonical(self):
        return False

    def to_string(self):
        return self.value

    def __eq__(self, other):
        if isinstance(other, Symbol):
            return other.value == self.value
        if isinstance(other, str):
            return other.strip().upper() == self.value
        return NotImplemented

    def __ne__(self, other):
        r = self.__eq__(other)
        return r if r is NotImplemented else not r

    def __hash__(self):
        return hash(self.value)

    def __lt__(self, other):
        return self.value < str(other).upper()

    def __str__(self):
        return self.value

    def __repr__(self):
        return self.value

    def __format__(self, spec):
        return format(self.value, spec)


def key(x):
    """Dictionary key of a symbol-like argument: the Symbol itself, a Security's symbol, or the upper-case ticker
    string (which hashes and compares equal to the stored Symbol)."""
    if isinstance(x, Symbol):
        return x
    sym = getattr(x, "symbol", None)
    if isinstance(sym, Symbol):
        return sym
    return str(x).strip().upper()


def as_symbol(x) -> Symbol:
    k = key(x)
    return k if isinstance(k, Symbol) else Symbol(k)


class CallableList(list):
    """LEAN collections expose Keys / Values as properties; PEP8 code both calls them (.values()) and iterates them
    bare (.values): a list that returns itself when called serves both."""

    def __call__(self):
        return self


class KeyValuePair:
    """What iterating a LEAN dictionary yields (kvp.key / kvp.value); it also stands in for its key (hash, ==,
    str, .symbol) so `for s in portfolio: portfolio[s]` works too."""

    __slots__ = ("key", "value")

    def __init__(self, k, v):
        self.key, self.value = k, v

    Key = property(lambda self: self.key)
    Value = property(lambda self: self.value)
    symbol = property(lambda self: self.key)

    def __getattr__(self, name):
        return getattr(self.key, name)

    def __eq__(self, other):
        return self.key == (other.key if isinstance(other, KeyValuePair) else other)

    def __hash__(self):
        return hash(self.key)

    def __iter__(self):
        return iter((self.key, self.value))

    def __str__(self):
        return str(self.key)

    __repr__ = __str__


class SymbolDict(dict):
    """dict keyed by Symbol that accepts Symbol, str or Security for every lookup. As in LEAN, iteration yields
    key/value pairs and .keys / .values work called or bare."""

    @property
    def keys(self):
        return CallableList(dict.keys(self))

    @property
    def values(self):
        return CallableList(dict.values(self))

    def items(self):
        return list(dict.items(self))

    def __iter__(self):
        return iter([KeyValuePair(k, v) for k, v in dict.items(self)])

    def __getitem__(self, k):
        return dict.__getitem__(self, key(k))

    def __setitem__(self, k, v):
        dict.__setitem__(self, as_symbol(k), v)

    def __contains__(self, k):
        return dict.__contains__(self, key(k))

    def __delitem__(self, k):
        dict.__delitem__(self, key(k))

    def get(self, k, default=None):
        return dict.get(self, key(k), default)

    def contains_key(self, k):
        return dict.__contains__(self, key(k))

    ContainsKey = contains_key

    def try_get_value(self, k):
        v = self.get(k)
        return (v is not None), v

    TryGetValue = try_get_value

    def pop(self, k, *default):
        return dict.pop(self, key(k), *default)

    @property
    def Keys(self):
        return self.keys

    @property
    def Values(self):
        return self.values

    @property
    def Count(self):
        return len(self)

    count = Count
