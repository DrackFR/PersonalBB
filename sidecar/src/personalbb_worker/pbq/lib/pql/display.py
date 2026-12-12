"""PBQuant notebook HTML. Leave pandas values, text output and serialization alone."""

from functools import partial
import math

from .fetch import native_currency
from .model import DataItem, Func

_SYMBOLS = {"BRL": "R$", "USD": "US$", "EUR": "€"}
_SEPARATORS = str.maketrans(".,", ",.")
_SCALES = ((1e12, " tri"), (1e9, " bi"), (1e6, " mi"))


def display_unit(expr):
    """Only propagate units through operations whose output unit is known."""
    if isinstance(expr, DataItem):
        return expr.spec.get("unit", ""), expr.params.get("currency")
    if isinstance(expr, Func):
        if expr.name in ("pct_chg", "pct_diff"):
            return "percent", None
        if expr.name in ("rolling", "group"):
            stat = expr.args[2] if len(expr.args) > 2 else expr.kwargs.get("stat", "mean")
            if str(stat).lower() in ("mean", "median", "sum", "min", "max", "std"):
                return display_unit(expr.args[0])
        if expr.name in ("avg", "median", "std", "min", "max", "sum", "first", "last", "net_chg",
                         "diff", "shift", "groupavg", "groupmedian", "groupsum", "dropna", "abs"):
            return display_unit(expr.args[0])
    return "", None


def _number(value, unit="", prefix=""):
    if not math.isfinite(value):
        return str(value)
    suffix = ""
    if unit.startswith("fraction"):
        value *= 100
        suffix = "%"
    elif unit.startswith(("%", "percent")):
        suffix = "%"
    elif unit == "currency units" or unit == "BRL":
        for divisor, label in _SCALES:
            if abs(value) >= divisor:
                value /= divisor
                suffix = label
                break
    decimals = 2
    if value and abs(value) < 0.01:
        decimals = 1 - math.floor(math.log10(abs(value)))
    elif not (prefix or suffix or unit in ("currency", "currency units", "multiple", "BRL per bond", "price")):
        decimals = 0 if isinstance(value, int) else 6
    text = f"{value:,.{decimals}f}"
    if decimals > 2:
        text = text.rstrip("0").rstrip(".")
    return prefix + text.translate(_SEPARATORS) + suffix


def notebook_html(frame):
    import pandas as pd

    options = pd.options.display
    if (type(frame) is not pd.DataFrame or not options.notebook_repr_html or options.float_format is not None
            or not frame.columns.is_unique or isinstance(frame.columns, pd.MultiIndex) or frame._info_repr()):
        return frame._repr_html_()
    units = vars(frame).get("_pbq_units", {})
    formats = {}
    currencies = None
    for name, dtype in frame.dtypes.items():
        unit, currency = units.get(name, ("", None))
        if not (pd.api.types.is_float_dtype(dtype) or (unit and pd.api.types.is_integer_dtype(dtype))):
            continue
        if unit.startswith("currency of the security"):
            unit = "currency" if currency else "price"
        if unit.startswith("BRL"):
            currency = "BRL"
        elif unit in ("currency units", "currency", "currency per share") and not currency:
            if currencies is None:
                currencies = {native_currency(str(i)) for i in frame.index.unique() if i != "(all)"}
            if len(currencies) == 1:
                currency = next(iter(currencies))
        prefix = _SYMBOLS[currency] + " " if currency in _SYMBOLS else ""
        formats[name] = partial(_number, unit=unit, prefix=prefix)
    if not formats:
        return frame._repr_html_()
    limit = options.max_rows
    if limit and len(frame) > limit and options.min_rows:
        limit = min(limit, options.min_rows)
    return frame.to_html(notebook=True, formatters=formats, max_rows=limit, max_cols=options.max_columns,
                         show_dimensions=options.show_dimensions)
