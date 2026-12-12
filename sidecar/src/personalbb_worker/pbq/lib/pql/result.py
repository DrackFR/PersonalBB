"""Results: one ItemResult per requested item, gathered in a Response."""

from __future__ import annotations

from .calc import pd

_SIMPLE = (str, int, float, bool, type(None))


class ItemResult:
    """The result of one requested item.

    .name    the label given in the request
    .kind    'point' (one value per ID) or 'series' (one value per ID and DATE)
    .rows()  plain list of dicts {ID, [DATE], <name>, extra columns…} (no pandas needed)
    .df()    pandas DataFrame indexed by ID (series: DATE is a column, datetime64)
    .errors  {ID: message} for the securities that failed
    .meta    source, ingested_at, routes, parameters… (as the worker reported them)
    """

    def __init__(self, name: str, kind: str, rows: list[dict], errors: dict, meta: dict, expression: str,
                 extra: list | None = None):
        self.name, self.kind, self._rows = name, kind, rows
        self.errors, self.meta, self.expression = errors, meta, expression
        self._display_unit = ('', None)
        self.extra = list(extra or [])

    def rows(self) -> list[dict]:
        return [dict(r) for r in self._rows]

    def __len__(self):
        return len(self._rows)

    def __iter__(self):
        return iter(self.rows())

    def df(self):
        P = pd()
        cols = ["ID"] + (["DATE"] if self.kind == "series" else []) + [self.name] + self.extra
        frame = P.DataFrame(self._rows, columns=cols)
        if self.kind == "series":
            frame["DATE"] = P.to_datetime(frame["DATE"])
        frame = frame.set_index("ID")
        frame.attrs.update({k: v for k, v in self.meta.items() if isinstance(v, _SIMPLE)})
        frame.attrs["errors"] = dict(self.errors)
        return _with_units(frame, [self])

    def __repr__(self):
        err = f", {len(self.errors)} errors" if self.errors else ""
        return f"<ItemResult {self.name!r}: {self.kind}, {len(self._rows)} rows{err}>"


class Response(list):
    """A list of ItemResult in request order; also indexable by label (res['P/L']).

    .ids     the resolved universe
    .errors  {label: {ID: message}} for items with failures
    .meta    the universe's metadata and the request text
    .df()    all items side by side (combined_df)
    """

    def __init__(self, results, ids: list, meta: dict):
        super().__init__(results)
        self.ids, self.meta = list(ids), meta

    def __getitem__(self, key):
        if isinstance(key, str):
            for r in self:
                if r.name == key:
                    return r
            raise KeyError(f"no item labelled {key!r} (labels: {', '.join(r.name for r in self)})")
        return super().__getitem__(key)

    @property
    def errors(self) -> dict:
        return {r.name: r.errors for r in self if r.errors}

    def df(self):
        return combined_df(self)

    def __repr__(self):
        return f"<Response {len(self.ids)} ids: " + ", ".join(repr(r) for r in self) + ">"


def _with_units(frame, items):
    # attrs propagate through arithmetic (e.g. roe * 100), which would mislabel derived data.
    object.__setattr__(frame, "_pbq_units", {r.name: r._display_unit for r in items})
    return frame


def combined_df(res):
    """All items of a Response side by side.

    Only point items: one row per ID, one column per item. With series items: one row per (ID, DATE) present in any
    series (outer join), point items repeated on every date of their ID. Index: ID; DATE is a column."""
    P = pd()
    items = list(res)
    if not items:
        return P.DataFrame()
    series = [r for r in items if r.kind == "series"]
    points = [r for r in items if r.kind != "series"]
    if not series:
        frames = [r.df()[[r.name]] for r in points]
        out = P.concat(frames, axis=1, join="outer")
        out.index.name = "ID"
        return _with_units(out, items)
    out = None
    for r in series:
        f = r.df().reset_index()[["ID", "DATE", r.name]]
        out = f if out is None else out.merge(f, on=["ID", "DATE"], how="outer")
    for r in points:  # repeated on every date of the ID; an ID with no series row keeps one row with DATE = NaT
        f = r.df().reset_index()[["ID", r.name]]
        out = out.merge(f, on="ID", how="outer")
    out = out.sort_values(["ID", "DATE"], na_position="last").set_index("ID")
    return _with_units(out, items)
