"""pql.ui — interactive pieces for any notebook or published app (docs/pbquant-lists.md).

    import pql
    campo = pql.ui.ListField("Tickers", kind="equity")      # takes lists dragged from the terminal
    grade = pql.ui.Grid(df, sec="ID", heat={"z": 3})        # sortable, filterable, clickable, rows draggable
    painel = grade.link(lambda linha: grafico(linha), outputs=2)   # charts that follow the selected row
    matriz = pql.ui.Matrix(z, heat=3)                      # a heat map whose cells are clickable
    graf = pql.ui.PlotPane(); graf.on_click(lambda p: …); graf.show(fig)

No new dependency: ipywidgets and plotly come with the pbquant pack, and plotly's FigureWidget is not needed. A click
in the page reaches Python through a hidden ipywidgets Text ("the channel"): the PBQuant extension's script
(pbq/theme/labextension/static/pbqwidgets.js, loaded in JupyterLab and in published apps) writes "verb|arg|n" into it.
Without that script (a plain Jupyter, nbconvert) everything still displays; clicks and drops simply do nothing.

ipywidgets, pandas and plotly are imported only when a widget is built; the HTML helpers (render_table, render_matrix,
heat_color, fmt_value) need none of them and are what the unit tests check.
"""

from __future__ import annotations

import html
import json
import math
import re
from datetime import date, datetime

from . import lists as _lists

__all__ = ["ListField", "Grid", "Matrix", "PlotPane", "link", "heat_color", "fmt_value", "render_table", "render_matrix"]

MAX_ROWS = 500
VERBS = {"drop", "select", "sort", "cell", "click"}


def _widgets():
    try:
        import ipywidgets
    except ImportError:
        raise ImportError("pql.ui needs ipywidgets (part of the pbquant pack: run notebooks in PBQuant Desktop)") from None
    return ipywidgets


def _display(*objs):
    from IPython.display import display
    display(*objs)


# ------------------------------------------------------------------------------------------------ formatting (pure)

def _is_nan(v) -> bool:
    try:
        return v is None or (isinstance(v, float) and math.isnan(v)) or (hasattr(v, "__float__") and math.isnan(float(v)))
    except (TypeError, ValueError):
        return False


def br(x, places: int = 2, suffix: str = "") -> str:
    """1234.5 -> '1.234,50' (Brazilian separators); None or NaN -> '—'."""
    if _is_nan(x):
        return "—"
    s = f"{float(x):,.{places}f}"
    if s.startswith("-") and not s.strip("-0.,"):
        s = s[1:]  # -0.004 shown with 2 places is 0,00, not -0,00
    return s.replace(",", "X").replace(".", ",").replace("X", ".") + suffix


def _big(x) -> str:
    v = float(x)
    for div, unit in ((1e12, " tri"), (1e9, " bi"), (1e6, " mi"), (1e3, " mil")):
        if abs(v) >= div:
            return br(v / div, 2, unit)
    return br(v, 0)


PRESETS = {
    "num0": lambda v: br(v, 0), "num1": lambda v: br(v, 1), "num2": lambda v: br(v, 2), "num3": lambda v: br(v, 3),
    "pct": lambda v: br(100 * float(v), 1, "%"), "pct2": lambda v: br(100 * float(v), 2, "%"),
    "pctpt": lambda v: br(v, 1, "%"), "bp": lambda v: br(v, 0, " bp"), "big": _big, "z": lambda v: br(v, 2),
    "x": lambda v: br(v, 1, "x"),
}


def fmt_value(v, spec=None) -> str:
    """Text of one cell. spec: None (automatic), a preset name (num0…num3, pct, pct2, pctpt, bp, big, z, x),
    a format string ('{:.1f}') or a callable."""
    if _is_nan(v):
        return "—"
    try:
        if callable(spec):
            return str(spec(v))
        if isinstance(spec, str):
            if spec in PRESETS:
                return PRESETS[spec](v)
            return spec.format(v)
    except (TypeError, ValueError):
        return str(v)
    if isinstance(v, bool):
        return "✓" if v else "—"
    if isinstance(v, int) or (hasattr(v, "is_integer") and isinstance(v, float) and v.is_integer() and abs(v) >= 1000):
        return br(v, 0)
    if isinstance(v, float) or type(v).__name__.startswith("float"):
        return br(v, 2)
    if type(v).__name__.startswith("int"):
        return br(v, 0)
    if isinstance(v, (datetime, date)) or type(v).__name__ == "Timestamp":
        return v.strftime("%d/%m/%Y")
    return str(v)


def heat_color(v, span: float = 3.0, mid: float = 0.0, reverse: bool = False) -> str | None:
    """Background of a heat cell: green above `mid`, red below (reverse=True swaps them), stronger up to `span` away.
    None for an empty value."""
    if _is_nan(v):
        return None
    try:
        d = (float(v) - mid) / (span or 1.0)
    except (TypeError, ValueError):
        return None
    d = max(-1.0, min(1.0, d))
    if reverse:
        d = -d
    a = round(0.12 + 0.5 * abs(d), 3) if d else 0.0
    return f"rgba(46,160,67,{a})" if d > 0 else f"rgba(218,54,51,{a})" if d < 0 else None


def _heat_spec(spec, values):
    """{'span', 'mid', 'reverse'} from True, a number (the span) or a dict; span 'auto' = the largest |value - mid|."""
    if spec is None or spec is False:
        return None
    s = {"span": 3.0, "mid": 0.0, "reverse": False}
    if isinstance(spec, dict):
        s.update({k: spec[k] for k in ("span", "mid", "reverse") if k in spec})
    elif isinstance(spec, (int, float)) and not isinstance(spec, bool):
        s["span"] = float(spec)
    elif spec is True:
        s["span"] = "auto"
    if s["span"] == "auto":
        finite = [abs(float(v) - s["mid"]) for v in values if not _is_nan(v) and isinstance(v, (int, float))]
        s["span"] = max(finite) if finite else 1.0
    return s


def _attr(v) -> str:
    return html.escape(str(v), quote=True)


def list_payload(ids: list[str], title: str, source: str = "PBQuant", kind: str = "mixed", names: dict | None = None) -> str:
    """The JSON a list handle drags (the terminal's text/pbb-list; listdrag-core.ts)."""
    items = [{"id": i, **({"name": str(names[i])[:120]} if names and names.get(i) else {})} for i in _lists.parse(ids)]
    return json.dumps({"v": 1, "kind": kind, "source": source[:24], "title": title[:120], "items": items}, ensure_ascii=False)


def render_table(rows: list[dict], columns: list[str], key: str, *, sec: str | None = None, labels: dict | None = None,
                 formats: dict | None = None, heat: dict | None = None, sort: tuple | None = None,
                 selected=None, sortable: bool = True, title: str = "", total: int | None = None,
                 height: str = "420px", kind: str = "mixed", lang: str = "pt") -> str:
    """The HTML of a grid. Rows carry data-key (the key column's text) and, with `sec`, data-sec (draggable)."""
    labels, formats, heat = labels or {}, formats or {}, heat or {}
    specs = {c: _heat_spec(heat.get(c), [r.get(c) for r in rows]) for c in columns if c in heat}
    head = []
    for c in columns:
        arrow = ""
        if sort and sort[0] == c:
            arrow = " ▼" if sort[1] else " ▲"
        num = rows and all(isinstance(r.get(c), (int, float)) or _is_nan(r.get(c)) for r in rows[:50])
        cls = "num" if num else ""
        head.append(f'<th{f" data-col={_q(c)}" if sortable else ""} class="{cls}" title="{_attr(c)}">'
                    f'{html.escape(str(labels.get(c, c)))}{arrow}</th>')
    body = []
    for r in rows:
        k = r.get(key)
        tr = [f'<tr data-key={_q(k)}', f' data-sec={_q(r.get(sec))}' if sec and _lists.clean_id(str(r.get(sec) or "")) else "",
              ' class="pbq-row-on"' if selected is not None and str(k) == str(selected) else "", ">"]
        cells = []
        for c in columns:
            v = r.get(c)
            style = ""
            if specs.get(c):
                bg = heat_color(v, specs[c]["span"], specs[c]["mid"], specs[c]["reverse"])
                style = f' style="background:{bg}"' if bg else ""
            num = isinstance(v, (int, float)) and not isinstance(v, bool)
            cells.append(f'<td class="{"num" if num else ""}"{style}>{html.escape(fmt_value(v, formats.get(c)))}</td>')
        body.append("".join(tr) + "".join(cells) + "</tr>")
    shown = len(rows)
    total = shown if total is None else total
    handle = ""
    if sec:
        ids = [str(r.get(sec)) for r in rows if _lists.clean_id(str(r.get(sec) or ""))]
        if ids:
            names = {str(r.get(sec)): r.get("name") or r.get("Nome") or r.get("NAME") for r in rows}
            tip = ("Arraste a lista inteira para um painel do terminal ou outro campo" if lang == "pt"
                   else "Drag the whole list onto a terminal panel or another field")
            handle = (f'<span class="pbq-listhandle" title="{_attr(tip)}" data-list="{_attr(list_payload(ids, title or "PBQuant", kind=kind, names=names))}">'
                      f'⠿ {len(ids)} {"na lista" if lang == "pt" else "in the list"}</span>')
    count = (f"{shown} de {total} linhas" if lang == "pt" else f"{shown} of {total} rows") if shown != total else \
            (f"{total} linhas" if lang == "pt" else f"{total} rows")
    bar = (f'<div class="pbq-gridbar">{f"<b>{html.escape(title)}</b>" if title else ""}<span class="pbq-gridcount">{count}</span>'
           f'{handle}</div>')
    return (f'{bar}<div class="pbq-gridwrap" tabindex="0" style="max-height:{_attr(height)}"><table class="pbq-gridt">'
            f'<thead><tr>{"".join(head)}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def _q(v) -> str:
    return '"' + _attr("" if v is None else v) + '"'


def render_matrix(values: list[list], rows: list, cols: list, *, fmt=None, heat=3.0, selected: tuple | None = None,
                  title: str = "", corner: str = "", height: str = "520px") -> str:
    """The HTML of a matrix: row labels down the left, column labels on top, cells data-cell="i,j" (clickable)."""
    flat = [v for row in values for v in row]
    spec = _heat_spec(heat, flat)
    head = "".join(f'<th class="num" title="{_attr(c)}">{html.escape(str(c))}</th>' for c in cols)
    body = []
    for i, label in enumerate(rows):
        cells = []
        for j, v in enumerate(values[i]):
            style = ""
            if spec:
                bg = heat_color(v, spec["span"], spec["mid"], spec["reverse"])
                style = f' style="background:{bg}"' if bg else ""
            on = ' class="num pbq-cell-on"' if selected == (i, j) else ' class="num"'
            cells.append(f'<td data-cell="{i},{j}"{on}{style} title="{_attr(f"{label} × {cols[j]}")}">'
                         f'{"" if _is_nan(v) else html.escape(fmt_value(v, fmt))}</td>')
        body.append(f'<tr><th class="pbq-rowhead" title="{_attr(label)}">{html.escape(str(label))}</th>{"".join(cells)}</tr>')
    bar = f'<div class="pbq-gridbar"><b>{html.escape(title)}</b></div>' if title else ""
    return (f'{bar}<div class="pbq-gridwrap pbq-matrix" tabindex="0" style="max-height:{_attr(height)}"><table class="pbq-gridt">'
            f'<thead><tr><th>{html.escape(corner)}</th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def parse_message(text: str) -> tuple[str, str] | None:
    """'verb|arg|n' from the page -> (verb, arg); None for anything else."""
    if not isinstance(text, str) or len(text) > 20000:
        return None
    m = re.fullmatch(r"([a-z]+)\|(.*)\|\d+", text, re.S)
    if not m or m.group(1) not in VERBS:
        return None
    return m.group(1), m.group(2)


def sort_rows(rows: list[dict], col: str, desc: bool) -> list[dict]:
    """Rows by one column; empty values always last, numbers before text."""
    def k(r):
        v = r.get(col)
        if _is_nan(v):
            return (2, 0, "")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return (0, -float(v) if desc else float(v), "")
        return (1, 0, str(v).lower())
    out = sorted(rows, key=k)
    if desc:  # text descending too, empties still last
        nums = [r for r in out if k(r)[0] == 0]
        text = sorted([r for r in out if k(r)[0] == 1], key=lambda r: str(r.get(col)).lower(), reverse=True)
        empty = [r for r in out if k(r)[0] == 2]
        out = nums + text + empty
    return out


def filter_rows(rows: list[dict], columns: list[str], text: str, formats: dict | None = None) -> list[dict]:
    """Rows where every word of `text` appears in some shown cell (case-blind)."""
    words = [w.lower() for w in str(text or "").split() if w]
    if not words:
        return rows
    formats = formats or {}
    out = []
    for r in rows:
        hay = " ".join(fmt_value(r.get(c), formats.get(c)) + " " + str(r.get(c)) for c in columns).lower()
        if all(w in hay for w in words):
            out.append(r)
    return out


# ------------------------------------------------------------------------------------------------ widgets

class _Channel:
    """The hidden text box the page writes clicks into ("verb|arg|n"); handlers by verb."""

    def __init__(self):
        w = _widgets()
        self.widget = w.Text(value="", layout=w.Layout(display="none"), continuous_update=True)
        self.widget.add_class("pbq-chan")
        self.handlers: dict = {}
        self.widget.observe(self._on, names="value")

    def _on(self, change):
        msg = parse_message(change.get("new"))
        if not msg:
            return
        fn = self.handlers.get(msg[0])
        if fn:
            fn(msg[1])


class _Shown:
    """Shared display behaviour: a pql.ui object shows its widget."""

    widget = None

    def _ipython_display_(self):
        _display(self.widget)


def _report(out, exc):
    """An error inside a click handler: shown where the user is looking, not lost in the log."""
    with out:
        print(f"{type(exc).__name__}: {exc}")


class ListField(_Shown):
    """A text box for a list of ids that also takes lists dragged from the terminal (the list handle of EQS, W, MEMB,
    DEB, SRCH, COMB, PORT…) or pasted (one per line, or separated by commas or spaces; a table from Excel keeps its
    first column).

        campo = pql.ui.ListField("Bond List", kind="bond", value="PETR16\\nVALE38", identify=pq)
        campo.ids          -> ['PETR16', 'VALE38']
        campo.on_change(lambda ids: …)
        campo.meta         -> {'source': 'DEB', 'title': 'DEB PETR', 'kind': 'bond', 'count': 2} after a drop

    identify: a pql.Service (or a function ids -> rows of pql.lists.identify) to check every id with the worker after
    each change and show '12 identificados · 1 não encontrado: X' under the box. Ctrl or Shift while dropping appends
    instead of replacing; append=True makes appending the default."""

    def __init__(self, description: str = "Lista", value="", *, kind: str = "equity", rows: int = 6,
                 width: str = "460px", placeholder: str | None = None, identify=None, append: bool = False, lang: str = "pt"):
        w = _widgets()
        self.kind, self.lang, self.meta = kind, lang, {}
        self._callbacks: list = []
        self._identify = identify
        self.checked: list[dict] = []
        ph = placeholder or ("Arraste uma lista do terminal ou cole ids (um por linha)" if lang == "pt"
                             else "Drag a list from the terminal or paste ids (one per line)")
        self.text = w.Textarea(value="\n".join(_lists.parse(value)) if value else "", placeholder=ph, description=description,
                               rows=rows, continuous_update=False, layout=w.Layout(width=width))
        self.clear_button = w.Button(description="Limpar" if lang == "pt" else "Clear", icon="eraser",
                                     layout=w.Layout(width="96px"), tooltip="Esvaziar a lista" if lang == "pt" else "Empty the list")
        self.status = w.HTML(value="")
        self.channel = _Channel()
        self.channel.handlers["drop"] = self._on_drop
        self.clear_button.on_click(lambda _=None: self.clear())
        self.text.observe(self._on_text, names="value")
        self.widget = w.VBox([self.text, w.HBox([self.clear_button, self.status]), self.channel.widget])
        self.widget.add_class("pbq-listfield")
        self.widget.add_class(f"pbq-kind-{re.sub(r'[^a-z]', '', kind) or 'mixed'}")
        if append:
            self.widget.add_class("pbq-append")
        self._refresh()

    @property
    def ids(self) -> list[str]:
        return _lists.parse(self.text.value)

    def set(self, ids, meta: dict | None = None):
        self.meta = dict(meta or {})
        self.text.value = "\n".join(_lists.parse(ids))

    def clear(self):
        self.meta = {}
        self.text.value = ""

    def on_change(self, fn):
        """fn(ids) after every change (a drop, a paste, an edit once the box loses focus, Clear)."""
        self._callbacks.append(fn)
        return fn

    def _on_drop(self, arg):
        try:
            d = json.loads(arg)
        except ValueError:
            return
        if isinstance(d, dict):
            self.meta = {k: d.get(k) for k in ("source", "title", "kind", "count") if k in d}
            self._refresh()

    def _on_text(self, _change):
        self._refresh()
        for fn in list(self._callbacks):
            fn(self.ids)

    def _refresh(self):
        ids = self.ids
        bad = _lists.rejected(self.text.value)
        pt = self.lang == "pt"
        parts = [f"{len(ids)} {'itens' if pt else 'items'}" if len(ids) != 1 else f"1 {'item' if pt else 'item'}"]
        if self.meta.get("source") or self.meta.get("title"):
            src = " · ".join(str(x) for x in (self.meta.get("source"), self.meta.get("title")) if x and x != "?")
            if src:
                parts.append(f"{'de' if pt else 'from'} {html.escape(src)}")
        if bad:
            parts.append(f"<span class='pbq-bad'>{'ignorados' if pt else 'ignored'}: {html.escape(', '.join(bad[:6]))}</span>")
        self.checked = []
        if self._identify is not None and ids:
            try:
                fn = self._identify
                self.checked = fn(ids) if callable(fn) and not hasattr(fn, "execute") else _lists.identify(fn, ids, self.kind)
                parts.append(html.escape(_lists.summary(self.checked, self.lang)))
            except Exception as exc:  # noqa: BLE001 - shown, the field keeps working
                parts.append(f"<span class='pbq-bad'>{html.escape(type(exc).__name__)}: {html.escape(str(exc))[:160]}</span>")
        self.status.value = f"<span class='pbq-liststatus'>{' · '.join(parts)}</span>"

    @property
    def unknown(self) -> list[str]:
        """Ids the last identification did not find."""
        return [r["id"] for r in self.checked if not r.get("ok")]

    @property
    def codes(self) -> list[str]:
        """The ids to ask data with: after identification only the ones found, with ISINs replaced by the code they
        resolve to (bonds), repeats dropped; without identification, the ids as typed."""
        if not self.checked:
            return self.ids
        out: list[str] = []
        for r in self.checked:
            c = r.get("code") or (r["id"] if r.get("ok") else None)
            if r.get("ok") and c and c.upper() not in {x.upper() for x in out}:
                out.append(c)
        return out


def _rows_of(data, key: str | None):
    """(rows, columns, key) from a DataFrame, a list of dicts or a dict of lists."""
    if hasattr(data, "to_dict") and hasattr(data, "columns"):
        df = data
        idx_name = df.index.name or ("ID" if "ID" not in df.columns else "index")
        if key is None or key not in df.columns:
            df = df.reset_index().rename(columns={"index": idx_name} if df.index.name is None else {})
            key = key if key in df.columns else idx_name
        rows = df.to_dict("records")
        cols = [str(c) for c in df.columns]
        rows = [{str(k): _plain(v) for k, v in r.items()} for r in rows]
        return rows, cols, key
    if isinstance(data, dict):
        names = list(data)
        n = max((len(v) for v in data.values()), default=0)
        rows = [{c: (data[c][i] if i < len(data[c]) else None) for c in names} for i in range(n)]
        return rows, names, key or names[0]
    rows = [dict(r) for r in (data or [])]
    cols = list(dict.fromkeys(k for r in rows for k in r))
    return rows, cols, key or (cols[0] if cols else "id")


def _plain(v):
    """numpy scalars -> Python numbers (so formatting and JSON see plain values)."""
    if hasattr(v, "item") and type(v).__module__ == "numpy":
        try:
            return v.item()
        except (TypeError, ValueError):
            return v
    return v


class Grid(_Shown):
    """An interactive table: click a header to sort, type to filter, click a row (or ↑ ↓) to select it; rows with a
    security id drag it to the terminal, and the ⠿ handle drags the whole (filtered) list.

        grade = pql.ui.Grid(df, sec="ID", columns=["Setor", "P/L", "z"], formats={"P/L": "x", "z": "z"},
                            heat={"z": 3}, title="Ações")
        grade.on_select(lambda linha: print(linha["ID"]))
        display(grade.link(desenhar, outputs=3))   # the grid + 3 outputs that follow the selection

    data: a DataFrame (its index becomes a column when it is not a column already), a list of dicts or a dict of
    lists. key: the column that identifies a row (default: the index / first column). heat: {column: span | True |
    {'span', 'mid', 'reverse'}} colours the cells green above mid and red below (reverse swaps)."""

    def __init__(self, data, *, key: str | None = None, columns: list[str] | None = None, labels: dict | None = None,
                 formats: dict | None = None, heat: dict | None = None, sec: str | None = None, title: str = "",
                 height: str = "420px", sort: tuple | None = None, filter: bool = True, max_rows: int = MAX_ROWS,
                 kind: str = "equity", select_first: bool = True, lang: str = "pt"):
        w = _widgets()
        self.labels, self.formats, self.heat, self.sec, self.title = labels or {}, formats or {}, heat or {}, sec, title
        self.height, self.max_rows, self.kind, self.lang = height, max_rows, kind, lang
        self._select_first = select_first
        self._callbacks: list = []
        self.sort_state = sort
        self.selected = None
        self.html = w.HTML(value="")
        self.find = w.Text(placeholder="Filtrar…" if lang == "pt" else "Filter…", continuous_update=True,
                           layout=w.Layout(width="220px", display=None if filter else "none"))
        self.find.observe(lambda _c: self._render(), names="value")
        self.channel = _Channel()
        self.channel.handlers.update(select=self._on_select, sort=self._on_sort)
        self.errors = w.Output()
        self.widget = w.VBox([self.find, self.html, self.channel.widget, self.errors])
        self.widget.add_class("pbq-grid")
        self.update(data, key=key, columns=columns)

    # data
    def update(self, data, *, key: str | None = None, columns: list[str] | None = None, notify: bool = True):
        """New data (same options); the selection is kept when its key is still there, otherwise it moves to the first
        shown row (select_first). With notify, on_select callbacks (and linked outputs) redraw for the new data."""
        rows, cols, k = _rows_of(data, key or getattr(self, "key", None))
        self.rows, self.key = rows, k
        wanted = columns or getattr(self, "_columns_asked", None)
        if columns:
            self._columns_asked = list(columns)
        self.columns = [c for c in (wanted or cols) if c in cols or any(c in r for r in rows)]
        if self.key not in self.columns and wanted is None:
            self.columns.insert(0, self.key)
        keys = {str(r.get(self.key)) for r in rows}
        if self.selected is None or str(self.selected) not in keys:
            vis = self.visible if rows else []
            self.selected = vis[0].get(self.key) if vis and self._select_first else None
        self._render()
        if notify and getattr(self, "_callbacks", None):
            self._notify()
        return self

    @property
    def visible(self) -> list[dict]:
        rows = filter_rows(self.rows, self.columns, self.find.value, self.formats)
        if self.sort_state:
            rows = sort_rows(rows, self.sort_state[0], bool(self.sort_state[1]))
        return rows

    @property
    def selected_row(self) -> dict | None:
        for r in self.rows:
            if str(r.get(self.key)) == str(self.selected):
                return r
        return None

    def ids(self) -> list[str]:
        """Security ids of the shown rows (the `sec` column), in their order."""
        return [str(r.get(self.sec)) for r in self.visible if self.sec and r.get(self.sec)]

    def _render(self):
        rows = self.visible
        self.html.value = render_table(rows[: self.max_rows], self.columns, self.key, sec=self.sec, labels=self.labels,
                                       formats=self.formats, heat=self.heat, sort=self.sort_state, selected=self.selected,
                                       title=self.title, total=len(rows), height=self.height, kind=self.kind, lang=self.lang)

    # interaction
    def on_select(self, fn):
        """fn(row: dict) when a row is selected (also once for the first row of new data, unless select_first=False)."""
        self._callbacks.append(fn)
        return fn

    def select(self, key, notify: bool = True):
        self.selected = key
        self._render()
        if notify:
            self._notify()

    def _notify(self):
        row = self.selected_row
        if row is None:
            return
        for fn in list(self._callbacks):
            try:
                fn(row)
            except Exception as exc:  # noqa: BLE001
                _report(self.errors, exc)

    def _on_select(self, arg):
        if arg == str(self.selected):
            return
        self.selected = next((r.get(self.key) for r in self.rows if str(r.get(self.key)) == arg), None)
        if self.selected is not None:
            self._render()
            self._notify()

    def _on_sort(self, col):
        if col not in self.columns:
            return
        desc = not (self.sort_state and self.sort_state[0] == col and self.sort_state[1])
        num = any(isinstance(r.get(col), (int, float)) for r in self.rows[:50])
        if not (self.sort_state and self.sort_state[0] == col):
            desc = bool(num)  # numbers start with the largest, text with A
        self.sort_state = (col, desc)
        self._render()

    def link(self, render, outputs: int = 1, layout: str = "below"):
        """The grid with `outputs` Output areas that follow the selection: render(row) returns one object per output
        (a plotly figure, a DataFrame, text…; a tuple or list for several). layout 'below' or 'right'."""
        return link(self, render, outputs, layout)


class Matrix(_Shown):
    """A heat-map table whose cells are clickable (a pair matrix, a correlation table…).

        m = pql.ui.Matrix(z_df, heat=3, fmt="z", title="z-score do diferencial A − B")
        m.on_cell(lambda a, b, valor: desenhar_par(a, b))

    data: a square or rectangular DataFrame (index = rows, columns = columns) or (values, row_labels, col_labels)."""

    def __init__(self, data, *, fmt="z", heat=3.0, title: str = "", corner: str = "A \\ B", height: str = "520px"):
        w = _widgets()
        self.fmt, self.heat_spec, self.title, self.corner, self.height = fmt, heat, title, corner, height
        self._callbacks: list = []
        self.selected: tuple | None = None
        self.html = w.HTML(value="")
        self.channel = _Channel()
        self.channel.handlers["cell"] = self._on_cell
        self.errors = w.Output()
        self.widget = w.VBox([self.html, self.channel.widget, self.errors])
        self.widget.add_class("pbq-grid")
        self.update(data)

    def update(self, data, heat=None, *, fmt=None, title: str | None = None, notify: bool = True):
        """New values (and optionally a new heat spec, format or title); the clicked cell is kept when it still exists
        and, with notify, linked outputs redraw for it."""
        if heat is not None:
            self.heat_spec = heat
        if fmt is not None:
            self.fmt = fmt
        if title is not None:
            self.title = title
        if isinstance(data, tuple):
            values, rows, cols = data
        else:
            values, rows, cols = data.to_numpy().tolist(), list(data.index), list(data.columns)
        self.values = [[_plain(v) for v in row] for row in values]
        self.row_labels, self.col_labels = [str(r) for r in rows], [str(c) for c in cols]
        if self.selected and not (self.selected[0] < len(self.row_labels) and self.selected[1] < len(self.col_labels)):
            self.selected = None
        self._render()
        if notify and self.selected and getattr(self, "_callbacks", None):
            self._notify()
        return self

    def _render(self):
        self.html.value = render_matrix(self.values, self.row_labels, self.col_labels, fmt=self.fmt, heat=self.heat_spec,
                                        selected=self.selected, title=self.title, corner=self.corner, height=self.height)

    def on_cell(self, fn):
        """fn(row_label, col_label, value) when a cell is clicked."""
        self._callbacks.append(fn)
        return fn

    def select(self, row_label, col_label, notify: bool = True):
        try:
            i, j = self.row_labels.index(str(row_label)), self.col_labels.index(str(col_label))
        except ValueError:
            return
        self.selected = (i, j)
        self._render()
        if notify:
            self._notify()

    def _on_cell(self, arg):
        m = re.fullmatch(r"(\d+),(\d+)", arg or "")
        if not m:
            return
        i, j = int(m.group(1)), int(m.group(2))
        if i >= len(self.row_labels) or j >= len(self.col_labels):
            return
        self.selected = (i, j)
        self._notify()

    def _notify(self):
        i, j = self.selected
        for fn in list(self._callbacks):
            try:
                fn(self.row_labels[i], self.col_labels[j], self.values[i][j])
            except Exception as exc:  # noqa: BLE001
                _report(self.errors, exc)

    def link(self, render, outputs: int = 1, layout: str = "below"):
        """The matrix with Output areas that follow the clicked cell: render(row_label, col_label, value)."""
        return link(self, render, outputs, layout)


class PlotPane(_Shown):
    """An output area for plotly figures whose points are clickable (no FigureWidget needed).

        g = pql.ui.PlotPane()
        g.on_click(lambda p: print(p["x"], p["y"], p["custom"]))   # p: x, y, z, curve, point, text, custom
        g.show(fig)"""

    def __init__(self):
        w = _widgets()
        self.out = w.Output()
        self.channel = _Channel()
        self.channel.handlers["click"] = self._on_click
        self._callbacks: list = []
        self.errors = w.Output()
        self.widget = w.VBox([self.out, self.channel.widget, self.errors])
        self.widget.add_class("pbq-plotclick")

    def show(self, *objs):
        with self.out:
            self.out.clear_output(wait=True)
            _display(*objs)

    def on_click(self, fn):
        self._callbacks.append(fn)
        return fn

    def _on_click(self, arg):
        try:
            p = json.loads(arg)
        except ValueError:
            return
        if not isinstance(p, dict):
            return
        for fn in list(self._callbacks):
            try:
                fn(p)
            except Exception as exc:  # noqa: BLE001
                _report(self.errors, exc)


def link(source, render, outputs: int = 1, layout: str = "below"):
    """Output areas that follow a Grid's selected row (render(row)) or a Matrix's clicked cell
    (render(row_label, col_label, value)); returns a box with the source and the outputs. The outputs are redrawn at
    once for the current selection."""
    w = _widgets()
    outs = [w.Output() for _ in range(max(1, int(outputs)))]

    def draw(*args):
        try:
            got = render(*args)
        except Exception as exc:  # noqa: BLE001
            for o in outs:
                o.clear_output(wait=True)
            _report(outs[0], exc)
            return
        objs = list(got) if isinstance(got, (list, tuple)) else [got]
        for o, obj in zip(outs, objs + [None] * (len(outs) - len(objs))):
            with o:
                o.clear_output(wait=True)
                if obj is not None:
                    _display(obj)

    if isinstance(source, Matrix):
        source.on_cell(draw)
        if source.selected:
            source._notify()
    else:
        source.on_select(draw)
        if getattr(source, "selected_row", None) is not None:
            draw(source.selected_row)
    side = w.HBox if layout == "right" else w.VBox
    return side([source.widget, w.VBox(outs)])
