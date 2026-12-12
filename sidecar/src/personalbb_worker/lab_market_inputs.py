"""Shared validation for the six market research tools. No implicit local timezone or missing-as-zero."""

from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from statistics import fmean


TINY = 1e-12  # smallest accepted positive quantity, price or scale: keeps every quotient finite


def num(r, key, default=None, *, lo=-1e15, hi=1e15, positive=False):
    raw = r.get(key, default)
    if raw is None or isinstance(raw, (list, dict)):
        raise ValueError(f"{key}: informe um número finito.")
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"{key}: informe um número finito.") from None
    if isinstance(raw, bool) or not isfinite(value) or not lo <= value <= hi or (positive and value < TINY):
        raise ValueError(f"{key}: número fora do intervalo permitido.")
    return value


def integer(r, key, default=None, lo=1, hi=100_000):
    x = num(r, key, default, lo=lo, hi=hi)
    if x != int(x):
        raise ValueError(f"{key}: use um inteiro.")
    return int(x)


def label(r, key, default=None):
    raw = r.get(key, default)
    if not isinstance(raw, str) or not 0 < len(raw.strip()) <= 128:
        raise ValueError(f"{key}: informe texto de até 128 caracteres.")
    return raw.strip()


def choice(r, key, choices, default=None):
    val = label(r, key, default).lower()
    if val not in choices:
        raise ValueError(f"{key}: use {', '.join(choices)}.")
    return val


def flag(r, key, default=False):
    raw = r.get(key, default)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
        return raw.strip().lower() == "true"
    raise ValueError(f"{key}: use true ou false.")


def records(r, key, *, optional=False, limit=10_000):
    values = r.get(key, [] if optional else None)
    if not isinstance(values, list) or len(values) > limit or (not optional and not values):
        raise ValueError(f"{key}: informe uma lista de até {limit} registros.")
    if not all(isinstance(row, dict) for row in values):
        raise ValueError(f"{key}: cada linha deve ser um registro.")
    return values


def when(r, key="time"):
    value = label(r, key)
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if t.tzinfo is not None:
            return t.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    raise ValueError(f"{key}: informe data, hora e fuso ISO, por exemplo 2026-01-20T13:00:00Z.")


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


def check_symbol(data, row):
    for field in ("symbol", "venue", "currency"):
        if field in row and field in data and label(data, field).upper() != label(row, field).upper():
            raise ValueError(f"{field}: não misture instrumentos, moedas ou mercados.")


def average(seq):
    return fmean(seq) if seq else None


def quantile(seq, p, *, presorted=False):
    xs = seq if presorted else sorted(seq)
    x = (len(xs) - 1) * p
    left = int(x)
    return xs[left] + (x - left) * (xs[min(left + 1, len(xs) - 1)] - xs[left])
