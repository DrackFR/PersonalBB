"""Service: the entry point (pq = pql.Service()), with pq.data, pq.func and pq.univ."""

from __future__ import annotations

from datetime import date

from . import calc, catalog
from .dates import DateRange
from .errors import QueryError
from .fetch import Fetcher
from .display import display_unit
from .model import DataItem, Func, ListUniverse, Request, RouteUniverse
from .result import ItemResult, Response
from .transport import HttpTransport


class _ItemFactory:
    """pq.data.<name>: call it with parameters to get a data item (pq.data.px_last(dates=...))."""

    def __init__(self, name: str):
        self._name = name
        spec = catalog.items()[name]
        self.__name__ = name
        self.__doc__ = catalog.help_text(name)
        self.spec = spec

    def __call__(self, **params) -> DataItem:
        return DataItem(self._name, params)

    def __repr__(self):
        return f"<pql data item {self._name}: {self.spec['title'][1]} ({self.spec['kind']})>"


class DataNamespace:
    """Data items of the catalogue: pq.data.px_last(), pq.data.pe_ratio(period='quarterly')…
    Tab completion lists them; help(pq.data.px_last) shows the catalogue text."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name not in catalog.items():
            raise AttributeError(f"no data item {name!r}{catalog.suggest(name, catalog.items())} "
                                 f"(pql.search('...') finds items)")
        f = _ItemFactory(name)
        setattr(self, name, f)
        return f

    def __dir__(self):
        return sorted(catalog.items())

    def __repr__(self):
        return f"<pql data items: {len(catalog.items())} (dir(pq.data), pql.search('…'))>"


class FuncNamespace:
    """Functions: pq.func.range(...) for dates; calculations computed with pandas after the fetch."""

    @staticmethod
    def range(start="-1y", end="0d") -> DateRange:
        """A date range: ISO dates or relative dates ('-90d', '-6m', '-1y', '0d' = today)."""
        return DateRange(start, end)

    def __getattr__(self, name):
        if name.startswith("__") or name not in calc.PUBLIC:
            raise AttributeError(f"no function {name!r}{catalog.suggest(name, calc.PUBLIC)}")

        def f(*args, **kwargs):
            return Func(name, list(args), kwargs)
        f.__name__ = name
        f.__doc__ = catalog.help_text(name) if name in catalog.functions() else name
        return f

    def __dir__(self):
        return sorted(["range"] + calc.PUBLIC)


class UnivNamespace:
    """Universes: members, list, series, eco, tesouro, debentures, curve, funds, portfolio."""

    def __init__(self, svc):
        self._svc = svc

    def list(self, ids) -> ListUniverse:
        """Securities by id: B3 tickers (PETR4), AAPL.US, ^BVSP, SGS:432, PTAX:USD, Tesouro symbols, debenture codes."""
        return ListUniverse(ids)

    def series(self, ids) -> ListUniverse:
        """Macro series ids as the worker names them: SGS:432, FRED:DGS10, IPEA:…, PTAX:USD, ECB:USD, FOCUS:IPCA."""
        return ListUniverse(ids, "series")

    def eco(self, where="ALL", relevance: int | None = None):
        """Economic indicators (ids ECO:BR:IPCA, ECO:US:CPI…). where = a country ('BR', 'US', 'JP'…), a region
        ('ALL' = Brazil + US, 'GLOBAL', 'EU', 'UK') or indicator ids (['BR:IPCA', 'US:CPI']); relevance = minimum
        relevance, 1 to 4."""
        if not isinstance(where, str) or ":" in where:
            ids = where.replace(";", ",").split(",") if isinstance(where, str) else list(where)
            ids = [str(i).strip().upper() for i in ids if str(i).strip()]
            if any(":" not in i for i in ids):
                raise QueryError("eco(): indicator ids look like 'BR:IPCA' or 'ECO:US:CPI' (pq.univ.eco('BR') lists them)")
            return ListUniverse([i if i.startswith("ECO:") else f"ECO:{i}" for i in ids], "eco")
        code = where.strip().upper() or "ALL"
        if relevance is not None and relevance not in (1, 2, 3, 4):
            raise QueryError("eco(): relevance is 1 to 4 (the minimum relevance)")
        args = (code, *((("relevance", relevance),) if relevance else ()))
        return RouteUniverse("eco", args, "/api/xl/bds", {"sec": f"ECO:{code}", "fld": "ECO_INDICATORS", "fmt": "json",
                                                          "relevance": relevance}, None, "indicator", columns=True)

    def funds(self, cnpjs) -> ListUniverse:
        """Funds by CNPJ (14 digits, punctuation allowed: it is removed)."""
        if isinstance(cnpjs, str):
            cnpjs = cnpjs.replace(";", ",").split(",")
        return ListUniverse(["".join(ch for ch in str(c) if ch.isdigit()) for c in cnpjs], "funds")

    def members(self, index: str = "IBOV", *, asof=None, basis="official", version=None, observations=None) -> RouteUniverse:
        """Members of a B3 index today (B3 'carteira do dia'): IBOV, IBXX, IBXL, SMLL, IDIV, IFIX…"""
        code = str(index).strip().upper().lstrip("^")
        if asof is not None:
            from .frozen import Snapshot
            opts = dict(asof=str(asof), basis=basis, version=version, observations=observations)
            args = (code, *((k, v) for k, v in opts.items() if v is not None))
            return Snapshot("members", args, "/api/lab", dict(action="snapshot", index=code, **opts), "rows", "ticker")
        if basis != "official" or version is not None or observations is not None:
            raise QueryError("Historical members require asof")
        return RouteUniverse("members", (code,), f"/api/members/{code}", {}, "rows", "ticker")

    def tesouro(self, kind: str | None = None, indexer: str | None = None) -> RouteUniverse:
        """Tesouro Direto bonds on sale; kind = LTN, NTN-F, LFT, NTN-B, NTN-B-P…; indexer = prefixado, ipca, selic."""
        args = tuple((k, v) for k, v in (("kind", kind), ("indexer", indexer)) if v)
        return RouteUniverse("tesouro", args, "/api/tesouro", {}, "titles", "symbol",
                             where={"kind": kind, "indexer": indexer})

    def debentures(self, q: str = "", index: str | None = None, all: bool = False) -> RouteUniverse:
        """Debentures by issuer name, code, share ticker or CNPJ (q); index = DI, IPCA…; all=True includes matured.
        At most 300 codes (the worker's search limit)."""
        args = tuple((k, v) for k, v in (("q", q), ("index", index), ("all", True if all else None)) if v)
        return RouteUniverse("debentures", args, "/api/deb",
                             {"q": q or None, "index": index, "all": "1" if all else None}, "rows", "code")

    def curve(self, name: str = "DI1") -> RouteUniverse:
        """Points of a Brazilian curve today: 'DI1' (DI futures, B3) or 'TD' (Tesouro Direto titles)."""
        n = str(name).upper()
        fld = {"DI1": "DI1_CURVE", "DI": "DI1_CURVE", "TD": "TD_CURVE", "TESOURO": "TD_CURVE"}.get(n)
        if fld is None:
            raise QueryError("curve() takes 'DI1' or 'TD'")
        return RouteUniverse("curve", (n,), "/api/xl/bds", {"fld": fld, "fmt": "json"}, None, "symbol", columns=True)

    def portfolio(self) -> RouteUniverse:
        """Tickers of the open positions in your ledger (LEDG)."""
        return RouteUniverse("portfolio", (), "/api/ledger", {}, "positions", "ticker")

    def __dir__(self):
        return ["curve", "debentures", "eco", "funds", "list", "members", "portfolio", "series", "tesouro"]


class Service:
    """pql entry point.

        pq = pql.Service()                     # worker at PERSONALBB_URL
        pq = pql.Service(url="http://127.0.0.1:18100", timeout=120)

    transport: any object with get(path, query, timeout) -> decoded JSON (tests pass a fake one).
    max_workers: parallel calls per request (default 8)."""

    def __init__(self, url: str | None = None, timeout: float | None = None, transport=None, max_workers: int = 8):
        self.transport = transport or HttpTransport(url, timeout)
        self.timeout = timeout if timeout is not None else getattr(self.transport, "timeout", None)
        self.max_workers = max(1, int(max_workers))
        self.data = DataNamespace()
        self.func = FuncNamespace()
        self.univ = UnivNamespace(self)

    def __repr__(self):
        return f"<pql.Service {getattr(self.transport, 'url', self.transport)!r}>"

    # -------------------------------------------------------------- queries
    def parse(self, text: str) -> Request:
        """A query string -> Request (raises QueryError with the position of the problem)."""
        from .parser import parse
        return parse(self, text)

    def lab(self, tool, input, project="Geral", save=False):
        """Run a local LAB tool. LAB 03 always records attempts in the specified family."""
        if str(tool).zfill(2) == "03":
            input = dict(input, origin="PBQuant")
        return self.transport.post("/api/lab", dict(action="run", tool=tool, input=input,
                                                     project=project, save=save), self.timeout)

    def open_holdout(self, version):
        """Record another opening of the frozen LAB 03 experiment."""
        return self.transport.post("/api/lab", dict(action="holdout", tool="03", id=version), self.timeout)

    def _fetch(self, leaves, ids, meta, today=None):
        if "frozen" in meta:
            from .frozen import fetch
            return fetch(leaves, ids, meta["frozen"])
        return Fetcher(self, today).run(list(leaves.values()), ids)

    def execute(self, request, today: date | None = None) -> Response:
        """Run a Request (or a query string) and return a Response."""
        if isinstance(request, str):
            request = self.parse(request)
        if not isinstance(request, Request):
            raise QueryError("execute() takes a pql.Request or a query string")
        ids, umeta = request.universe.resolve(self)
        bound = [(label, e.bind(request.with_params)) for label, e in request.items]
        if any(e.has_functions() for _, e in bound):
            calc.pd()  # clear error now if pandas is missing
        leaves = {}
        for _, e in bound:
            for leaf in e.leaves():
                leaf.mode()  # validates dates= against the item
                leaves.setdefault(leaf.key(), leaf)
        data = self._fetch(leaves, ids, umeta, today) if ids else \
            {k: _empty(v) for k, v in leaves.items()}
        results = []
        for label, e in bound:
            result = self._result(label, e, data, ids)
            result._display_unit = display_unit(e)
            results.append(result)
        meta = {**umeta, "request": repr(request), "count": len(ids)}
        return Response(results, ids, meta)

    def _result(self, label, e, data, ids) -> ItemResult:
        if isinstance(e, DataItem):
            d = data[e.key()]
            rows = [{**{k: v for k, v in r.items() if k != "value"}, label: r.get("value")} for r in d.rows]
            return ItemResult(label, d.mode, rows, dict(d.errors), dict(d.meta), repr(e), d.extra)
        value = calc.evaluate(e, data)
        rows = calc.to_rows(value, label)
        kind = "series" if rows and "DATE" in rows[0] else "point"
        errors, metas = {}, []
        for leaf in e.leaves():
            d = data[leaf.key()]
            for sid, msg in d.errors.items():
                errors.setdefault(sid, f"{leaf.name}: {msg}")
            metas.append(d.meta)
        return ItemResult(label, kind, rows, errors, {"expression": repr(e), "items": metas}, repr(e))

    def _filter_ids(self, ids: list, cond, meta) -> tuple[list, dict]:
        """Ids where the point condition is true (filter conditions keep their items' own parameters)."""
        if not ids:
            return [], {}
        e = cond.bind({})
        if e.kind() == "series":
            raise QueryError("a universe filter needs a point condition (one value per security); "
                             "reduce a series first, e.g. last(px_last(dates=range(-5d, 0d))) > 10")
        calc.pd()
        leaves = {}
        for leaf in e.leaves():
            leaves.setdefault(leaf.key(), leaf)
        data = self._fetch(leaves, ids, meta)
        value = calc.evaluate(e, data)
        keep = set()
        for sid, v in value.items():
            if v is True or (v is not None and not _isna(v) and bool(v)):
                keep.add(sid)
        errors = {}
        for d in data.values():
            for sid, msg in d.errors.items():
                errors.setdefault(sid, f"{d.item.name}: {msg}")
        return [i for i in ids if i in keep], errors


def _isna(v) -> bool:
    try:
        return bool(calc.pd().isna(v))
    except (TypeError, ValueError):
        return False


def _empty(item):
    from .fetch import ItemData
    return ItemData(item, item.mode())
