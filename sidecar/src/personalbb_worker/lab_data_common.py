"""Validation shared by the data lab. No persistence, time defaults or hidden fetches."""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation


def rows(obj, key, *, required=False, limit=50000):
    records = obj.get(key, [])
    if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
        raise ValueError(f"{key}: informe uma tabela de registros")
    if len(records) > limit or (required and not records):
        raise ValueError(f"{key}: informe de {int(required)} a {limit} registros")
    return records


def field(obj, key):
    value = obj.get(key)
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
        raise ValueError(f"{key}: campo obrigatório")
    return str(value).strip()


def flag(obj, key, default=False):
    value = obj.get(key, default)
    if str(value).lower() not in ("true", "false", "1", "0"):
        raise ValueError(f"{key}: esperado true ou false")
    return str(value).lower() in ("true", "1")


def number(obj, key, default=None, *, lo=-1e18, hi=1e18):
    x = obj.get(key)
    if x in (None, ""):
        x = default
    try:
        if isinstance(x, bool):
            raise ValueError
        value = float(x)
        if math.isfinite(value) and lo <= value <= hi:
            return value
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError(f"{key}: use um número entre {lo:g} e {hi:g}")


def decimal_br(value, key):
    """Exact decimal from a Brazilian or plain number. Floats (e.g. LEDGER REAL columns) keep 8 decimals."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"{key}: número inválido")
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or abs(value) > 1e15:
            raise ValueError(f"{key}: número inválido")
        exact = Decimal(repr(value))
        return exact.quantize(Decimal("1e-8")) if exact.as_tuple().exponent < -8 else exact
    s = str(value).strip()
    if "," in s and re.fullmatch(r"[-+]?(?:\d+|\d{1,3}(?:\.\d{3})+),\d+", s):
        s = s.replace(".", "").replace(",", ".")
    if not re.fullmatch(r"[-+]?\d{1,19}(?:\.\d{1,12})?", s):
        raise ValueError(f"{key}: número inválido")
    try:
        return Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"{key}: número inválido") from exc


def day(obj, key):
    s = field(obj, key)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return date.fromisoformat(s)
        except ValueError:
            pass
    raise ValueError(f"{key}: use AAAA-MM-DD")


def stamp(obj, key):
    s = field(obj, key)
    try:
        ts = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if ts.tzinfo is not None and "T" in s:
            return ts.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        pass
    raise ValueError(f"{key}: data e hora ISO com fuso obrigatório, ex. 2026-03-10T18:00:00-03:00")


def month(obj, key="month"):
    s = field(obj, key)
    if re.fullmatch(r"\d{2}/\d{4}", s):
        s = s[3:] + "-" + s[:2]
    return day({"month": s + "-01"}, "month").isoformat()[:7]


def effective(obj, at, known):
    """Closed-open validity with a separate (inclusive) availability cutoff."""
    start = day(obj, "from")
    end = day(obj, "until") if obj.get("until") else None
    if end and end <= start:
        raise ValueError("until deve ser posterior a from")
    return start <= at and (end is None or at < end) and day(obj, "known") <= known


def unique(mapping, key, value):
    if key in mapping:
        raise ValueError(f"Identificador repetido ou vigências sobrepostas: {key}")
    mapping[key] = value


def text(obj, key, limit):
    """Optional pasted text, bounded. Missing = empty."""
    value = obj.get(key, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key}: informe texto")
    if len(value) > limit:
        raise ValueError(f"{key}: texto acima de {limit:,} caracteres".replace(",", "."))
    return value


def finite(result, path="resultado"):
    """Results must survive json.dumps(allow_nan=False): refuse NaN/inf with a short, named message."""
    stack = [(path, result)]
    while stack:
        where, value = stack.pop()
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{where}: valor fora da escala numérica. Confira unidades e magnitudes")
        if isinstance(value, dict):
            stack.extend((f"{where}.{k}", v) for k, v in value.items())
        elif isinstance(value, (list, tuple)):
            stack.extend((where, v) for v in value)
    return result
