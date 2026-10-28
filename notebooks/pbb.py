"""pbb — small stdlib client for the local PersonalBB worker API (notebooks and scripts).

    import pbb
    pbb.prices("PETR4", start="2024-01-01")              # list of dicts (date, open, high, low, close, adj_close, …)
    pbb.prices("PETR4", start="2024-01-01", df=True)     # pandas DataFrame indexed by date (needs pandas)
    pbb.series("SGS:432", years=5).to_df()               # any result list converts later too
    pbb.fin("PETR4", "annual")                           # DRE, one row per account, one key per period
    pbb.fin("PETR4", "quarterly", stmt="BPA")
    pbb.ratios("PETR4")                                  # margins, ROE, leverage, valuation (FIN RAT)
    pbb.comp("PETR4")                                    # target + peers with multiples (COMP)
    pbb.bdh("PETR4", "PX_LAST,PX_VOLUME", "2024-01-01", "2024-12-31", per="W")
    pbb.bdp("PETR4", "PX_LAST,COMP_PE")                  # one row
    pbb.ql("SELECT ticker, COUNT(*) AS n FROM price_bar GROUP BY ticker", limit=50)
    pbb.vint("SGS:433", asof="2024-06-30")               # the series as it was known on that day
    pbb.get("/api/obt/PETR4", strategy="covered_call", mode="market")   # any route, raw JSON

Every helper returns a `Rows` list of plain dicts (`.meta` keeps source / ingested_at / errors of the
answer; `.to_df()` builds a DataFrame). `df=True` returns the DataFrame directly. pandas is imported
only then, so the client itself runs on a bare Python 3.10+.

The worker must be running (the terminal starts it; NB notebooks inherit its environment). Base URL:
PERSONALBB_URL, else PERSONALBB_WORKER_URL, else http://127.0.0.1:$PERSONALBB_PORT (default 18100).
The worker only answers loopback addresses. Errors raise WorkerNotRunning (nothing listening) or
PBBError with the worker's own message and HTTP status (4xx: bad request / unknown ticker; 502: a data
provider failed). Timeout: `pbb.TIMEOUT` seconds (60) or `timeout=` per call — a first OBT market run
or a long brapi history can take a minute or two.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

__all__ = ["Client", "Rows", "PBBError", "WorkerNotRunning", "base_url", "health", "get", "prices", "series", "fin",
           "ratios", "comp", "bdh", "bdp", "ql", "vint", "TIMEOUT"]

DEFAULT_PORT = 18100
TIMEOUT = 60.0
PERIODS = {"annual": "DFP", "a": "DFP", "y": "DFP", "dfp": "DFP", "quarterly": "ITR", "q": "ITR", "itr": "ITR"}


class PBBError(Exception):
    """The worker answered with an error (status = HTTP code, or None for transport problems)."""

    def __init__(self, message: str, status: int | None = None, path: str | None = None, payload=None):
        super().__init__(message)
        self.status, self.path, self.payload = status, path, payload


class WorkerNotRunning(PBBError):
    """Nothing is listening at the base URL."""


def base_url() -> str:
    url = os.environ.get("PERSONALBB_URL") or os.environ.get("PERSONALBB_WORKER_URL")
    if url:
        return url.rstrip("/")
    return f"http://127.0.0.1:{os.environ.get('PERSONALBB_PORT') or DEFAULT_PORT}"


class Rows(list):
    """A list of dicts with the answer's metadata in `.meta` and a pandas conversion."""

    def __init__(self, rows=(), meta: dict | None = None):
        super().__init__(rows)
        self.meta = meta or {}

    def to_df(self, index: str | None = "date"):
        """pandas DataFrame (ImportError with a hint when pandas is missing). `index` = column to
        use as the index when present ("date" parsed to datetime); None keeps a RangeIndex."""
        try:
            import pandas as pd
        except ImportError as e:  # pragma: no cover - depends on the environment
            raise ImportError("pandas não está instalado neste Python / pandas is not installed "
                              "(pip install pandas, ou use as listas de dicts)") from e
        df = pd.DataFrame(list(self))
        if index and index in df.columns:
            if index == "date":
                df[index] = pd.to_datetime(df[index], errors="coerce")
            df = df.set_index(index)
        df.attrs.update({k: v for k, v in self.meta.items() if isinstance(v, (str, int, float, bool, type(None)))})
        return df

    def __repr__(self):
        head = list.__repr__(self[:5])[:-1] + (", …]" if len(self) > 5 else "]")
        return f"Rows({len(self)} rows: {head})"


def _clean(q: dict) -> dict:
    out = {}
    for k, v in q.items():
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            v = "1" if v else "0"
        elif isinstance(v, (list, tuple)):
            v = ",".join(str(x) for x in v)
        out[k] = str(v)
    return out


def _table(columns: list, rows: list) -> list[dict]:
    return [dict(zip(columns, r)) for r in rows]


def _meta(d: dict, drop=()) -> dict:
    keep = ("source", "sources", "ingested_at", "stale", "errors", "error", "label", "unit", "freq", "security", "id",
            "sec", "fields", "start", "end", "per", "kind", "escala", "moeda", "doc", "stmt", "columns", "asof",
            "vintage", "truncated", "row_count", "note", "price_source", "count")
    return {k: d[k] for k in keep if k in d and k not in drop}


def _col_label(key: str, col_meta: dict | None = None) -> str:
    """FIN column keys look like "DFP|2024|2024-12-31…": keep the period end date when there is one."""
    if "|" in key:
        parts = [p for p in key.split("|") if len(p) >= 10 and p[4] == "-" and p[7] == "-"]
        if parts:
            return parts[-1][:10]
    return key


def _statement_rows(d: dict) -> Rows:
    cols = d.get("columns") or []
    labels = {c: _col_label(c) for c in cols}
    out = []
    for r in d.get("rows") or []:
        row = {k: v for k, v in r.items() if k != "values" and not isinstance(v, (dict, list))}
        vals = r.get("values") or {}
        for c in cols:
            row[labels[c]] = vals.get(c)
        out.append(row)
    return Rows(out, _meta(d))


class Client:
    def __init__(self, url: str | None = None, timeout: float | None = None):
        self.url = (url or base_url()).rstrip("/")
        self.timeout = timeout

    # ---------------------------------------------------------------- transport
    def get(self, path: str, timeout: float | None = None, **q):
        """GET a worker route and return the decoded JSON. `path` may omit the "/api/" prefix."""
        if not path.startswith("/"):
            path = "/api/" + path
        query = urllib.parse.urlencode(_clean(q))
        url = f"{self.url}{path}" + (f"?{query}" if query else "")
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "pbb/1 (PersonalBB notebook client)"})
        t = timeout if timeout is not None else (self.timeout if self.timeout is not None else TIMEOUT)
        try:
            with urllib.request.urlopen(req, timeout=t) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            body = e.read(65536)
            e.close()
            try:
                payload = json.loads(body.decode("utf-8"))
                msg = payload.get("error") if isinstance(payload, dict) else None
            except (ValueError, UnicodeDecodeError):
                payload, msg = None, body.decode("utf-8", "replace")[:300]
            raise PBBError(f"HTTP {e.code} em {path}: {msg or e.reason}", e.code, path, payload) from None
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise PBBError(f"tempo esgotado ({t:g} s) em {path} / timed out; use timeout=", None, path) from None
            if isinstance(reason, ConnectionRefusedError) or "refused" in str(reason).lower() or "10061" in str(reason):
                raise WorkerNotRunning(f"worker do PersonalBB não está rodando em {self.url} (abra o terminal ou "
                                       f"defina PERSONALBB_URL) / worker not running", None, path) from None
            raise PBBError(f"falha de rede em {path}: {reason}", None, path) from None
        except (TimeoutError, socket.timeout):
            raise PBBError(f"tempo esgotado ({t:g} s) em {path} / timed out; use timeout=", None, path) from None
        if "json" not in ctype and not raw.lstrip()[:1] in (b"{", b"["):
            return raw.decode("utf-8", "replace")
        return json.loads(raw.decode("utf-8"))

    @staticmethod
    def _out(rows: Rows, df: bool):
        return rows.to_df() if df else rows

    # ---------------------------------------------------------------- data helpers
    def health(self) -> dict:
        return self.get("/api/health")

    def prices(self, ticker: str, start: str | None = None, end: str | None = None, df: bool = False, **q):
        """Daily bars (adj_close = back-adjusted for cash dividends). start/end: ISO dates, inclusive."""
        d = self.get(f"/api/prices/{urllib.parse.quote(ticker.upper())}", **q)
        bars = [b for b in d.get("bars") or [] if (not start or b["date"] >= start) and (not end or b["date"] <= end)]
        meta = _meta(d)
        if isinstance(meta.get("security"), dict):
            meta["security"] = meta["security"].get("ticker") or meta["security"].get("name")
        return self._out(Rows(bars, meta), df)

    def series(self, id: str, years: int = 5, df: bool = False):
        """Macro / market series by id (e.g. SGS:432, FRED:DGS10): [{date, value}]."""
        d = self.get(f"/api/series/{urllib.parse.quote(id, safe=':')}", years=years)
        return self._out(Rows(d.get("obs") or [], _meta(d)), df)

    def fin(self, ticker: str, period: str = "annual", stmt: str = "DRE", df: bool = False, **q):
        """Financial statement as the FIN panel shows it: period annual|quarterly (DFP|ITR),
        stmt DRE|BPA|BPP|DFC_MI|DVA… One dict per account with one key per period end."""
        doc = PERIODS.get(str(period).lower(), str(period).upper())
        d = self.get(f"/api/fin/{urllib.parse.quote(ticker.upper())}", doc=doc, stmt=stmt.upper(), **q)
        return self._out(_statement_rows(d), df)

    def ratios(self, ticker: str, period: str = "annual", df: bool = False, **q):
        """FIN RAT: margins, returns, leverage, liquidity and (newest column) valuation."""
        return self.fin(ticker, period, "RAT", df=df, **q)

    def comp(self, ticker: str, peers: str | list | None = None, n: int | None = None, df: bool = False):
        """Comparable companies: the target first, then its peers, with multiples."""
        d = self.get(f"/api/comps/{urllib.parse.quote(ticker.upper())}", peers=peers, n=n)
        rows = Rows(d.get("rows") or [], {**_meta(d), "median": d.get("median"), "mean": d.get("mean")})
        return rows.to_df(index=None) if df else rows

    def bdh(self, sec: str, fields, start: str | None = None, end: str | None = None, per: str = "D",
            df: bool = False, **q):
        """Historical fields (Excel BDH): one dict per date. fields: "PX_LAST,PX_VOLUME" or a list."""
        d = self.get("/api/xl/bdh", sec=sec, fld=fields, start=start, end=end, per=per, fmt="json", **q)
        return self._out(Rows(_table(d.get("columns") or [], d.get("rows") or []), _meta(d, drop=("columns",))), df)

    def bdp(self, sec: str, fields, df: bool = False, **q):
        """Current fields (Excel BDP): one row {sec, FIELD: value…}; per-field failures in .meta["errors"]."""
        d = self.get("/api/xl/bdp", sec=sec, fld=fields, fmt="json", **q)
        rows = Rows([{"sec": d.get("sec"), **(d.get("values") or {})}], _meta(d))
        return rows.to_df(index=None) if df else rows

    def ql(self, sql: str, limit: int = 1000, df: bool = False):
        """Read-only SQL over the local store (QL console rules)."""
        d = self.get("/api/ql", sql=sql, limit=limit)
        rows = Rows(_table(d.get("columns") or [], d.get("rows") or []), _meta(d, drop=("columns",)))
        return rows.to_df(index=None) if df else rows

    def vint(self, id: str, asof: str | None = None, years: int | None = None, df: bool = False):
        """Vintages (point-in-time macro): with asof, the observations known that day; without, the
        revision table (first print vs latest per date)."""
        sid = urllib.parse.quote(id, safe=":")
        if asof:
            d = self.get(f"/api/vint/{sid}/asof", date=asof, years=years)
            return self._out(Rows(d.get("obs") or [], _meta(d)), df)
        d = self.get(f"/api/vint/{sid}", years=years)
        return self._out(Rows(d.get("revisions") or [], _meta(d)), df)


_default: Client | None = None


def _client() -> Client:
    global _default
    if _default is None or _default.url != base_url():
        _default = Client()
    return _default


def health() -> dict:
    return _client().health()


def get(path: str, timeout: float | None = None, **q):
    """Any worker route, raw JSON: get("/api/obt/PETR4", strategy="covered_call") or get("obt/PETR4", …)."""
    return _client().get(path, timeout=timeout, **q)


def prices(ticker, start=None, end=None, df=False, **q):
    return _client().prices(ticker, start, end, df, **q)


def series(id, years=5, df=False):
    return _client().series(id, years, df)


def fin(ticker, period="annual", stmt="DRE", df=False, **q):
    return _client().fin(ticker, period, stmt, df, **q)


def ratios(ticker, period="annual", df=False, **q):
    return _client().ratios(ticker, period, df, **q)


def comp(ticker, peers=None, n=None, df=False):
    return _client().comp(ticker, peers, n, df)


def bdh(sec, fields, start=None, end=None, per="D", df=False, **q):
    return _client().bdh(sec, fields, start, end, per, df, **q)


def bdp(sec, fields, df=False, **q):
    return _client().bdp(sec, fields, df, **q)


def ql(sql, limit=1000, df=False):
    return _client().ql(sql, limit, df)


def vint(id, asof=None, years=None, df=False):
    return _client().vint(id, asof, years, df)
