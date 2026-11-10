"""Daily bars for the engine, through the worker's own price path (the CHART route), never from the network directly.

Bars are adjusted for splits and cash proceeds: each bar's open/high/low/close is multiplied by adj_close/close of
the same bar (as rulebt does), so holding the security earns its total return and no split/dividend events are
needed. Volume is left as traded.

  DirectProvider  in-process: app.h_prices (the worker itself, the live check, the catalogue scan)
  HttpProvider    from a child process: GET {worker}/api/prices/<id> on the loopback worker
  StaticProvider  tests: bars given in memory
Every provider caches per run and returns SeriesData or raises LookupError with the source's message.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date


class SeriesData:
    def __init__(self, sec_id: str, dates: list[date], o, h, lo, c, v, currency="USD", name=None, source="", market="US"):
        self.id = sec_id
        self.dates = dates
        self.open, self.high, self.low, self.close, self.volume = o, h, lo, c, v
        self.currency = currency or "USD"
        self.name = name
        self.source = source
        self.market = market
        self.index = {d: i for i, d in enumerate(dates)}
        self.raw_close = list(c)      # as-traded / as-restated closes (market caps); set by from_payload
        self.raw_traded = [False] * len(c)  # B3: raw_close[i] is as traded (a restated COTAHIST bar's close_raw)
        self.split_adj = None         # US: product of the splits after each bar (Tiingo), for share counts

    @property
    def asof(self):
        return self.dates[-1].isoformat() if self.dates else None

    def __len__(self):
        return len(self.dates)


def market_of(sec_id: str) -> str:
    s = sec_id.upper()
    if s.endswith(".US"):
        return "US"
    if s.endswith(".CRYPTO") or s.endswith(".CR"):
        return "CRYPTO"
    if s.endswith("_X.YF") or s.endswith(".FX"):
        return "FX"
    if s.endswith(".YF"):
        return "YF"
    if s.endswith(".IDX") or s.endswith(".CMD"):
        return "INDEX"
    return "B3"


def from_payload(sec_id: str, d: dict) -> SeriesData:
    """SeriesData from an /api/prices payload (bars with adj_close)."""
    sec = d.get("security") or {}
    rows = {}
    for b in d.get("bars") or []:
        c = b.get("close")
        if not c or c <= 0:
            continue
        adj = b.get("adj_close") or c
        f = adj / c
        o = b.get("open") or c
        hi = b.get("high") or max(o, c)
        lo = b.get("low") or min(o, c)
        # scale to the adjusted close; keep the bar's shape consistent (open/high/low inside a sane range)
        o, hi, lo = o * f, hi * f, lo * f
        ca = adj
        if not (ca / 3 < o < ca * 3):
            o = ca
        hi, lo = max(hi, o, ca), min(lo, o, ca)
        # B3 COTAHIST bars come restated to today's shares: close_raw is the as-traded close (split_adj is US-only)
        rows[b["date"][:10]] = (o, hi, lo, ca, float(b.get("volume") or 0.0), float(b.get("close_raw") or c),
                                float(b.get("split_adj") or 1.0), bool(b.get("close_raw")))
    ds = sorted(rows)
    if not ds:
        errs = "; ".join(d.get("errors") or [])
        raise LookupError(f"{sec_id}: sem histórico de preços / no price history{(' — ' + errs) if errs else ''}")
    vals = [rows[x] for x in ds]
    cur = sec.get("currency") or ("BRL" if market_of(sec_id) == "B3" else "USD")
    s = SeriesData(sec_id, [date.fromisoformat(x) for x in ds], [v[0] for v in vals], [v[1] for v in vals],
                   [v[2] for v in vals], [v[3] for v in vals], [v[4] for v in vals], cur, sec.get("name"),
                   " + ".join(d.get("sources") or []), market_of(sec_id))
    s.raw_close = [v[5] for v in vals]
    s.raw_traded = [v[7] for v in vals]
    if any(v[6] != 1.0 for v in vals):
        s.split_adj = [v[6] for v in vals]
    return s


class Provider:
    def __init__(self):
        self._cache: dict[str, SeriesData] = {}
        self._fail: dict[str, str] = {}

    def load(self, sec_id: str) -> SeriesData:
        k = sec_id.upper()
        if k in self._cache:
            return self._cache[k]
        if k in self._fail:
            raise LookupError(self._fail[k])
        try:
            s = self._load(k)
        except LookupError as e:
            self._fail[k] = str(e)
            raise
        except Exception as e:  # source errors, HTTP errors: one message
            self._fail[k] = f"{k}: {e}"
            raise LookupError(self._fail[k]) from e
        self._cache[k] = s
        return s

    def _load(self, sec_id):  # pragma: no cover - abstract
        raise NotImplementedError

    # universes and fundamentals (DirectProvider reads the worker's data; StaticProvider serves test dicts)
    def facts(self, ticker, data_id, bt=None):
        return None

    def pool(self, name, day):
        if name == "US100":
            from .universes import US100
            return [(t, f"{t}.US") for t in US100]
        raise LookupError(f"universe {name}: not available from this data provider")

    def etf_weights(self, index):
        return None

    def option_expirations(self, underlying):
        raise LookupError("option data is not available from this data provider")

    option_chain = option_history = option_expirations

    def risk_free(self, on):
        return 0.10


class DirectProvider(Provider):
    _b3_ready = False

    def __init__(self):
        super().__init__()
        self._events: dict = {}

    def pool(self, name, day):
        if name == "US100":
            return Provider.pool(self, name, day)
        if name == "B3PIT":
            from .. import pitshares
            pitshares.ensure(pitshares.years_for(day, day))
            return [(r["ticker"], r["ticker"]) for r in pitshares.universe_asof(day)["rows"]]
        from .. import members
        return [(r["ticker"], r["ticker"]) for r in members.members(name)["rows"] if r.get("ticker")]

    def etf_weights(self, index):
        from .. import members
        return [(r["ticker"], r["weight"]) for r in members.members(index)["rows"] if r.get("ticker")]

    def _ensure_b3(self, bt):
        if self._b3_ready:
            return
        from .. import pitshares
        from . import fundamentals as F
        a = bt.algo if bt is not None else None
        start = (a._start.date().isoformat() if a is not None and a._start else (bt.p.get("start") if bt else None)) or "2015-01-01"
        end = (a._end.date().isoformat() if a is not None and a._end else (bt.p.get("end") if bt else None)) or date.today().isoformat()
        notes = []
        F.ensure_b3(pitshares.years_for(start, end), notes)
        for n in notes[:5]:
            if bt is not None:
                bt.note(f"CVM: {n}")
        DirectProvider._b3_ready = True

    _budget = None

    def set_option_budget(self, limit):
        from ..sources import brapi_options_hist as H
        self._budget = H.Budget(limit)

    def _opt(self, fn, *args):
        from ..sources import brapi_options_hist as H
        from .options_b3 import BudgetSpent
        if self._budget is None:
            self.set_option_budget(120)
        try:
            return fn(*args, budget=self._budget)
        except H.BudgetExceeded as e:
            raise BudgetSpent(str(e)) from None

    def option_requests(self):
        return self._budget.as_dict() if self._budget is not None else None

    def option_expirations(self, underlying):
        from ..sources import brapi_options_hist as H
        k = ("exp", underlying)
        if k not in self._events:
            self._events[k] = self._opt(H.expirations, underlying)
        return self._events[k]

    def option_chain(self, underlying, expiration, on):
        from ..sources import brapi_options_hist as H
        return self._opt(H.chain, underlying, expiration, on)

    def option_history(self, symbol, expiration, start, strike=None):
        from ..sources import brapi_options_hist as H
        from ..sources import brapi_options_hist as _h
        r = self._opt(lambda *a, budget: _h.series_history(symbol, expiration, start, expiration, strike=strike, budget=budget))
        return [{"date": b.get("date"), "close": b.get("close") or b.get("option_price"),
                 "underlying_price": b.get("underlying_price")} for b in r.get("bars") or []]

    def risk_free(self, on):
        if "rf_curve" not in self._events:
            from .. import options as OM
            self._events["rf_curve"] = OM.rate_curve()
        from .. import options as OM
        return OM.risk_free(None, on, self._events["rf_curve"])["annual"]

    def events_of(self, t):
        """Corporate events of a B3 ticker (brapi; public so the run's TimedProvider times the download)."""
        if t not in self._events:
            from .. import pitshares
            self._events[t] = pitshares.events_of(t)
        return self._events[t]

    def facts(self, ticker, data_id, bt=None):
        from bisect import bisect_right
        from . import fundamentals as F
        mk = market_of(data_id)
        if mk == "B3":
            from .. import pitshares
            self._ensure_b3(bt)
            book = pitshares.pit()
            cd = book.cd_of(ticker)
            if not cd:
                return None
            f = F.b3_facts(cd, book)

            prov = bt.provider if bt is not None else self  # through the timed proxy: events_of may download

            def mcap(cutoff, _price, cd=cd, book=book, prov=prov):
                def price_of(t):
                    s = self._cache.get(t.upper())
                    if s is None:
                        return None
                    i = bisect_right(s.dates, date.fromisoformat(cutoff)) - 1
                    # raw=True: an as-traded close (pitshares applies only the events up to price_day)
                    return (s.raw_close[i], prov.events_of(t.upper()), s.raw_traded[i]) if i >= 0 else None
                r = book.market_cap(cd, cutoff, cutoff, price_of)
                return r["value"] if r else float("nan")
            f.mcap_fn = mcap
            return f
        if mk == "US":
            f = F.us_facts(data_id[:-3].replace("-", "."))
            if f is None:
                return None
            series = self._cache.get(data_id.upper())

            def mcap(cutoff, price, f=f, series=series):
                sh = f.inst_at("shares", cutoff)
                if not sh or price is None or price != price:
                    return float("nan")
                return sh[1] * price * (F.split_between(series, sh[0], cutoff) if series is not None else 1.0)
            f.mcap_fn = mcap
            return f
        return None

    def _load(self, sec_id):
        from ..app import h_prices  # lazy: app imports the feature modules
        years = "40" if sec_id.endswith((".IDX", ".FX", ".CMD")) else ""
        return from_payload(sec_id, h_prices({"years": years} if years else {}, sec_id))


class HttpProvider(Provider):
    def __init__(self, base_url: str, timeout: float = 120.0):
        super().__init__()
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    def _load(self, sec_id):
        q = "?years=40" if sec_id.endswith((".IDX", ".FX", ".CMD")) else ""
        url = f"{self.base}/api/prices/{urllib.parse.quote(sec_id)}{q}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as r:
                d = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error")
            except Exception:
                msg = None
            raise LookupError(f"{sec_id}: {msg or e}") from None
        return from_payload(sec_id, d)


class StaticProvider(Provider):
    """bars: {id: [(iso date, open, high, low, close, volume), …]}; currency per id optional."""

    def __init__(self, bars: dict, currency: dict | None = None, facts: dict | None = None, pools: dict | None = None,
                 etfs: dict | None = None):
        super().__init__()
        self.bars = {k.upper(): v for k, v in bars.items()}
        self.currency = {k.upper(): v for k, v in (currency or {}).items()}
        self.facts_map = {k.upper(): v for k, v in (facts or {}).items()}
        self.pools = pools or {}
        self.etfs = etfs or {}
        self.options = {}     # tests: {"expirations": {u: [...]}, "chains": {(u, exp, on): [series…]}, "history": {code: [...]}}

    def facts(self, ticker, data_id, bt=None):
        return self.facts_map.get(data_id.upper())

    def pool(self, name, day):
        if name not in self.pools:
            return Provider.pool(self, name, day)
        return self.pools[name]

    def etf_weights(self, index):
        return self.etfs.get(index)

    def option_expirations(self, underlying):
        return self.options.get("expirations", {}).get(underlying, [])

    def option_chain(self, underlying, expiration, on):
        ch = self.options.get("chains", {})
        best = max((k for k in ch if k[0] == underlying and k[1] == expiration and k[2] <= on), default=None, key=lambda k: k[2])
        return {"series": ch[best]} if best else None

    def option_history(self, symbol, expiration, start, strike=None):
        return [r for r in self.options.get("history", {}).get(symbol, []) if r["date"] >= start]

    def _load(self, sec_id):
        rows = self.bars.get(sec_id)
        if not rows:
            raise LookupError(f"{sec_id}: no test data")
        rows = sorted(rows)
        cur = self.currency.get(sec_id) or ("BRL" if market_of(sec_id) == "B3" else "USD")
        return SeriesData(sec_id, [date.fromisoformat(r[0]) for r in rows], [r[1] for r in rows], [r[2] for r in rows],
                          [r[3] for r in rows], [r[4] for r in rows], [r[5] for r in rows], cur, sec_id, "test",
                          market_of(sec_id))


class SyntheticProvider(Provider):
    """Deterministic random-walk bars for ANY id (seeded by the id): the catalogue's offline dry run uses it to tell
    "the engine lacks something this strategy needs" apart from "the data source has no history for it"."""

    def __init__(self, start: str = "2015-01-02", end: str = "2025-12-31"):
        super().__init__()
        self.start, self.end = date.fromisoformat(start), date.fromisoformat(end)

    def _load(self, sec_id):
        import hashlib
        import math
        import random
        from datetime import timedelta
        seed = int(hashlib.sha256(sec_id.encode()).hexdigest()[:8], 16)
        r = random.Random(seed)
        crypto = market_of(sec_id) == "CRYPTO"
        p = 20 + seed % 200
        ds, o, h, lo, c, v = [], [], [], [], [], []
        d = self.start
        while d <= self.end:
            if crypto or d.weekday() < 5:
                op = p * math.exp(r.gauss(0, 0.004))
                p = op * math.exp(r.gauss(0.0003, 0.013))
                ds.append(d)
                o.append(op)
                h.append(max(op, p) * (1 + abs(r.gauss(0, 0.004))))
                lo.append(min(op, p) * (1 - abs(r.gauss(0, 0.004))))
                c.append(p)
                v.append(float(1_000_000 + seed % 1000))
            d += timedelta(days=1)
        cur = "BRL" if market_of(sec_id) in ("B3", "INDEX") and not sec_id.endswith("YF") else "USD"
        return SeriesData(sec_id, ds, o, h, lo, c, v, cur, sec_id, "synthetic", market_of(sec_id))


def _synthetic_facts(sec_id: str):
    """Deterministic quarterly filings (available 40 days after each quarter end) for the offline dry run."""
    import hashlib
    from datetime import timedelta
    from . import fundamentals as F
    seed = int(hashlib.sha256(("f" + sec_id).encode()).hexdigest()[:8], 16)
    b3 = market_of(sec_id) == "B3"
    f = F.Facts("B3" if b3 else "US", "BRL" if b3 else "USD", sec_id, [101, 102, 103, 205, 206, 207, 308, 309, 310, 311][seed % 10],
                None, "BVMF" if b3 else "NYS", source="synthetic")
    rev0, margin = 1e9 * (1 + seed % 50), 0.05 + (seed % 20) / 100
    for y in range(2012, 2027):
        for q in range(4):
            end = date(y, 3 * q + 3, 28)
            start_q = date(y, 3 * q + 1, 1)
            if end > date(2026, 9, 30):
                break
            g = 1 + 0.01 * ((seed >> (q + y % 7)) % 5)
            rev = rev0 * g ** ((y - 2012) * 4 + q) / 4
            av = (end + timedelta(days=40)).isoformat()
            f.add_flow("revenue", start_q.isoformat(), end.isoformat(), rev, av)
            f.add_flow("net_income", start_q.isoformat(), end.isoformat(), rev * margin, av)
            f.add_flow("operating_income", start_q.isoformat(), end.isoformat(), rev * margin * 1.4, av)
            f.add_inst("total_equity", end.isoformat(), rev * 6, av)
            f.add_inst("total_assets", end.isoformat(), rev * 15, av)
            f.add_inst("cash", end.isoformat(), rev, av)
            f.add_inst("total_debt", end.isoformat(), rev * 3, av)
            f.add_inst("shares", end.isoformat(), 1e8 * (1 + seed % 9), av)
    return f


def _synthetic_pool(name: str):
    from .universes import US100
    if name == "US100":
        return [(t, f"{t}.US") for t in US100]
    return [(t, t) for t in ("PETR4", "VALE3", "ITUB4", "BBDC4", "ABEV3", "WEGE3", "BBAS3", "B3SA3", "RENT3", "SUZB3",
                             "ELET3", "EQTL3", "RADL3", "PRIO3", "VIVT3", "GGBR4", "RAIL3", "JBSS3", "CSAN3", "LREN3")]


SyntheticProvider.facts = lambda self, ticker, data_id, bt=None: _synthetic_facts(data_id.upper())
SyntheticProvider.pool = lambda self, name, day: _synthetic_pool(name)
SyntheticProvider.etf_weights = lambda self, index: [(t, 0.05) for t, _ in _synthetic_pool(index)]
