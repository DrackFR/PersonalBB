"""Validation for imported, end-of-day research ledgers. No external I/O."""
import math
from datetime import date


def label(row, key, default=None):
    value = row.get(key, default)
    if not isinstance(value, str) or not value.strip() or len(value) > 8192:
        raise ValueError(f"{key}: informe texto não vazio (até 8192 caracteres)")
    return value.strip()


def choice(row, key, options):
    value = label(row, key)
    if value not in options:
        raise ValueError(f"{key}: use {', '.join(options)}")
    return value


def num(row, key, default=None, low=-1e25, high=1e25):
    value = row.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        raise ValueError(f"{key}: informe um número")
    try:
        value = float(value)
    except (ValueError, OverflowError):
        raise ValueError(f"{key}: informe um número decimal") from None
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{key}: valor fora dos limites [{low:g}, {high:g}]")
    return value


def positive(row, key):
    return num(row, key, low=1e-12)


def integer(row, key, low, high):
    value = num(row, key, low=low, high=high)
    if not value.is_integer():
        raise ValueError(f"{key}: use número inteiro")
    return int(value)


def day(row, key="date"):
    value = label(row, key)
    try:
        if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError(f"{key}: use a data AAAA-MM-DD") from None
    return value


def rows(payload, field, optional=False, limit=25000):
    value = payload.get(field, [] if optional else None)
    if not isinstance(value, list) or len(value) > limit or any(not isinstance(r, dict) for r in value):
        raise ValueError(f"{field}: informe até {limit} registros")
    if not optional and not value:
        raise ValueError(f"{field}: informe pelo menos um registro")
    return value


def known(payload, field, cutoff, optional=False, limit=25000):
    """'date' is first availability, not period end. Do not read later rows' economic fields."""
    return sorted((r for r in rows(payload, field, optional, limit) if day(r) <= cutoff),
                  key=lambda r: r["date"])


def unique(index, key):
    if key in index:
        raise ValueError(f"Registro duplicado ou ambíguo: {key}")


def period(payload):
    old, new = day(payload, "start"), day(payload, "as_of")
    if old >= new:
        raise ValueError("start deve ser anterior a as_of")
    return old, new


def blank(row, key):
    """True when an optional field was left out or left empty in the form."""
    return row.get(key) is None or (isinstance(row.get(key), str) and not row[key].strip())


def flag(row, key, default=False):
    value = default if blank(row, key) else row.get(key)
    if type(value) is bool:
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise ValueError(f"{key}: use true ou false")


def optional_num(row, key, **bounds):
    return None if blank(row, key) else num(row, key, **bounds)


def codes(row, key):
    """Comma-separated codes; empty, missing or '-' means none."""
    if blank(row, key):
        return set()
    return {c.strip() for c in label(row, key).split(",") if c.strip() not in ("", "-")}


def sources(row):
    return {"fonte": label(row, "source"), "trecho": label(row, "quote")}
