"""LEAN's two Python spellings: the engine is written in snake_case (the current LEAN API) and every object also
answers to the PascalCase names of the older API (SetHoldings, Portfolio, IsReady, Current.Value…).

`Pascal` is a mixin: an attribute that is not found is retried as its snake_case form, looked up on the class first
(so `self.SMA(...)` still reaches the method when an algorithm stored an indicator in `self.sma`). `hook(obj, name)`
returns the callback a user class overrides under either spelling (initialize / Initialize, on_data / OnData…).
`DualEnum` builds constant holders that answer DAILY and Daily alike.
"""

import re
from functools import lru_cache

_A = re.compile(r"([A-Z]+)([A-Z][a-z])")
_B = re.compile(r"([a-z0-9])([A-Z])")


@lru_cache(maxsize=4096)
def snake(name: str) -> str:
    """SetHoldings -> set_holdings, IsReady -> is_ready, SMA -> sma, OnEndOfDay -> on_end_of_day, BB -> bb."""
    if not name or name.startswith("_") or name.islower():
        return name
    s = _A.sub(r"\1_\2", name)
    s = _B.sub(r"\1_\2", s)
    return s.lower()


def resolve(obj, name: str):
    """The snake_case attribute behind a PascalCase name, or AttributeError."""
    alt = snake(name)
    if alt == name:
        raise AttributeError(name)
    cls_attr = getattr(type(obj), alt, None)
    if cls_attr is not None:
        get = getattr(cls_attr, "__get__", None)
        return get(obj, type(obj)) if get is not None else cls_attr
    try:
        return object.__getattribute__(obj, alt)
    except AttributeError:
        raise AttributeError(f"{type(obj).__name__} has no attribute {name!r}") from None


class Pascal:
    """Mixin: unknown attributes are retried in snake_case; assignments to a PascalCase property land on it too."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return resolve(self, name)

    def __setattr__(self, name, value):
        if name[:1].isupper():
            alt = snake(name)
            if alt != name and isinstance(getattr(type(self), alt, None), property):
                name = alt
        object.__setattr__(self, name, value)


def hook(obj, name: str, base=None):
    """The method a subclass overrides for `name` (snake) or its PascalCase twin; None when neither is overridden
    relative to `base` (the engine's own class, whose default is a no-op)."""
    pascal = "".join(p[:1].upper() + p[1:] for p in name.split("_"))
    cls = type(obj)
    for n in (name, pascal):
        f = getattr(cls, n, None)
        if f is None:
            continue
        if base is not None and getattr(base, n, None) is f:
            continue
        return getattr(obj, n)
    return None


class _EnumMeta(type):
    def __getattr__(cls, name):
        alt = snake(name).upper()
        d = type.__getattribute__(cls, "__dict__")
        if alt in d:
            return d[alt]
        raise AttributeError(f"{cls.__name__}.{name}")

    def __iter__(cls):
        return iter(v for k, v in vars(cls).items() if k.isupper())


class EnumValue(int):
    """An int with a name (str() = the LEAN name, comparable and hashable as the int)."""

    def __new__(cls, value: int, name: str, owner: str):
        o = int.__new__(cls, value)
        o.name, o.owner = name, owner
        return o

    def __str__(self):
        return "".join(p.capitalize() for p in self.name.split("_"))

    def __repr__(self):
        return f"{self.owner}.{self.name}"

    @property
    def value(self):
        return int(self)


def dual_enum(name: str, members: list[str], start: int = 0):
    """class Name with UPPER_SNAKE constants (EnumValue) that also answer PascalCase: Resolution.DAILY == Resolution.Daily."""
    ns = {m: EnumValue(start + i, m, name) for i, m in enumerate(members)}
    return _EnumMeta(name, (), ns)
