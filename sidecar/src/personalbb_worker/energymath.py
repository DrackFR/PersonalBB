"""Pure series arithmetic shared by the energy screens (no I/O). Missing values stay None, never 0."""

from bisect import bisect_right
from datetime import date, timedelta


def pairs(obs: dict) -> list[tuple[str, float]]:
    """Sorted (ISO day or month, value) pairs without blanks."""
    return sorted((k, v) for k, v in obs.items() if v is not None)


def at_or_before(keys: list[str], rows: list, day: str):
    i = bisect_right(keys, day)
    return rows[i - 1] if i else None


def _pct(a: float, b: float) -> float | None:
    return (a / b - 1) * 100 if b and b > 0 else None


def changes(obs: dict) -> dict:
    """Last value of a daily or weekly series with changes against the previous observation, 1 week, 1 month, the last
    observation of the previous year and 1 year: {last, date, d, d_pct, w, w_pct, m, …}."""
    rows = pairs(obs)
    out = {"last": None, "date": None}
    for k in ("d", "w", "m", "ytd", "y"):
        out[k] = out[k + "_pct"] = None
    if not rows:
        return out
    keys = [k for k, _ in rows]
    day, last = rows[-1]
    out.update(last=last, date=day)
    d = date.fromisoformat(day)
    refs = {"d": rows[-2] if len(rows) > 1 else None,
            "w": at_or_before(keys, rows, (d - timedelta(days=7)).isoformat()),
            "m": at_or_before(keys, rows, (d - timedelta(days=30)).isoformat()),
            "ytd": at_or_before(keys, rows, f"{d.year - 1}-12-31"),
            "y": at_or_before(keys, rows, (d - timedelta(days=365)).isoformat())}
    for k, ref in refs.items():
        if ref:
            out[k] = round(last - ref[1], 6)
            out[k + "_pct"] = _pct(last, ref[1])
    return out


def band5(obs: dict, day: str, years: int = 5, window: int = 4) -> dict:
    """Average, minimum and maximum of the same calendar week in each of the `years` previous years (the observation
    closest to the same day, at most `window` days away): {avg, min, max, n}."""
    rows = pairs(obs)
    keys = [k for k, _ in rows]
    d = date.fromisoformat(day)
    found = []
    for back in range(1, years + 1):
        try:
            target = d.replace(year=d.year - back)
        except ValueError:  # 29 February
            target = d.replace(year=d.year - back, day=28)
        i = bisect_right(keys, target.isoformat())
        near = [rows[j] for j in (i - 1, i) if 0 <= j < len(rows)]
        near = [(abs((date.fromisoformat(k) - target).days), v) for k, v in near]
        near = [x for x in near if x[0] <= window]
        if near:
            found.append(min(near)[1])
    if not found:
        return {"avg": None, "min": None, "max": None, "n": 0}
    return {"avg": sum(found) / len(found), "min": min(found), "max": max(found), "n": len(found)}


def combine(series: list[dict], fn) -> dict:
    """{day: fn(*values)} on the days every series has."""
    if not series:
        return {}
    days = set(series[0])
    for s in series[1:]:
        days &= set(s)
    out = {}
    for d in sorted(days):
        vals = [s[d] for s in series]
        if all(v is not None for v in vals):
            x = fn(*vals)
            if x is not None:
                out[d] = x
    return out


def points(obs: dict, since: str = "", digits: int = 4) -> list:
    return [[k, round(v, digits)] for k, v in pairs(obs) if k >= since]


def thin(rows: list, limit: int = 800) -> list:
    """Every n-th point (the last one kept) so a long series stays light to draw."""
    if len(rows) <= limit:
        return rows
    step = len(rows) // limit + 1
    out = rows[::step]
    if out[-1] != rows[-1]:
        out.append(rows[-1])
    return out


def months_back(n: int, today: date | None = None) -> str:
    """YYYY-MM of `n` months before today's month."""
    t = today or date.today()
    y, m = divmod(t.year * 12 + t.month - 1 - n, 12)
    return f"{y}-{m + 1:02d}"
