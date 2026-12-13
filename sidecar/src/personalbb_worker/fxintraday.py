"""Intraday FX fixings computed from one-minute bars (BFIX / FIXI).

Routes (public data):
  GET /api/fxfix/intraday?pair=EURUSD&date=       half-hourly fixings of one UTC day and the named daily fixing times
  GET /api/fxfix/intraday/forwards?pair=&date=&at=HHMM   forward fixings: the spot fix plus forward points by tenor
  GET /api/fxfix/fixi?pair=&date=                 every fixing of a pair side by side: official (central banks) and computed

Method: a computed fixing at time T is the plain average of the closes of the bars that end within 2.5 minutes either
side of T (five one-minute closes; for dates past the one-minute history, the single five-minute close at T). It copies
the shape of a benchmark window (BFIX: 5-minute window every half hour; WM/Refinitiv: 16:00 London) and is NOT either
of them: the input is Yahoo's indicative price (no bid/ask pool, no trade weighting). Named times use local clocks with
daylight saving computed by rule (Europe: last Sunday of March / October; New York: second Sunday of March, first
Sunday of November; Tokyo and Brasília have none). Forward fixings add the forward points of fxrates.forward_curve
(covered parity on free curves, NDF trades where there are any) to the spot fix.

Limits: Yahoo keeps one-minute bars for about 29 days and five-minute bars for about 59; older dates answer with an
error. Nothing is shown for a time without bars."""

import math
from datetime import date, datetime, timedelta, timezone

from . import config
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import yahoo

MINUTE_DAYS, FIVE_DAYS = 28, 58
HALF_WINDOW = 150  # seconds either side of the fixing time
TENORS = [("1W", 7), ("2W", 14), ("1M", 30), ("2M", 61), ("3M", 91), ("6M", 183), ("9M", 274), ("1Y", 365)]
# id -> (label pt, label en, zone, hour, minute, official source that fixes at this time)
NAMED = [
    ("tokyo", "Tóquio 9:55", "Tokyo 9:55", "tokyo", 9, 55, None),
    ("ecb", "BCE 14:15 Frankfurt", "ECB 14:15 Frankfurt", "eu", 14, 15, "ecb"),
    ("ptax", "PTAX ~13:00 Brasília", "PTAX ~13:00 Brasília", "brt", 13, 0, "ptax"),
    ("london4pm", "16:00 Londres (tipo WM/R)", "16:00 London (WM/R-like)", "uk", 16, 0, None),
    ("ny10", "Corte NY 10:00", "NY cut 10:00", "ny", 10, 0, None),
    ("noon", "Meio-dia NY (H.10)", "Noon New York (H.10)", "ny", 12, 0, "fed"),
    ("nyclose", "Fechamento NY 17:00", "NY close 17:00", "ny", 17, 0, None),
]


# ------------------------------------------------------------------ clocks

def _sunday(year: int, month: int, nth: int) -> date:
    """nth Sunday of a month; nth = -1 is the last one."""
    if nth > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def utc_offset(zone: str, day: date) -> int:
    """Hours ahead of UTC of a zone on a date (fixing times are all well after the switch hour)."""
    if zone == "tokyo":
        return 9
    if zone == "brt":
        return -3
    if zone in ("eu", "uk"):
        summer = _sunday(day.year, 3, -1) <= day < _sunday(day.year, 10, -1)
        return (1 if zone == "eu" else 0) + summer
    if zone == "ny":
        return -5 + (_sunday(day.year, 3, 2) <= day < _sunday(day.year, 11, 1))
    raise ValueError(f"zone: {zone}")


def local_to_utc(zone: str, day: date, hour: int, minute: int) -> int:
    base = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
    return int((base - timedelta(hours=utc_offset(zone, day))).timestamp())


def day_start(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


# ------------------------------------------------------------------ bars

def interval_for(day: date, today: date | None = None) -> str:
    age = ((today or date.today()) - day).days
    if age < -1:
        raise ValueError("date: data futura / future date")
    if age <= MINUTE_DAYS:
        return "1m"
    if age <= FIVE_DAYS:
        return "5m"
    raise ValueError(f"o Yahoo só guarda barras curtas por ~{FIVE_DAYS} dias / Yahoo keeps short bars for about {FIVE_DAYS} days")


def check_pair(x: str | None) -> str:
    p = (x or "EURUSD").upper().replace("/", "")
    if len(p) != 6 or not p.isalpha() or p[:3] == p[3:]:
        raise ValueError("pair: AAABBB (ex. EURUSD) / e.g. EURUSD")
    return p


def synthetic_bars(pair: str, day: date) -> list[list]:
    from .sources.cbank_fixings import _USD
    base = _USD.get(pair[:3], 1.0) / _USD.get(pair[3:], 1.0)
    start, out = day_start(day), []
    for i in range(24 * 60):
        out.append([start + 60 * i, base * (1 + 0.002 * math.sin((i + day.toordinal() * 7) / 97))])
    return out


def bars(pair: str, day: date) -> tuple[list[list], str]:
    """([[bar start epoch, close]], interval) of one UTC day."""
    iv = interval_for(day)
    if config.MODE == "fixtures":
        rows = synthetic_bars(pair, day)
        return (rows if iv == "1m" else rows[::5]), iv
    start = day_start(day)

    def fetch():
        sym = f"{pair}=X"
        raw = yahoo._get(f"/v8/finance/chart/{sym.replace('=', '%3D')}",
                         {"period1": start - 600, "period2": start + 86400 + 600, "interval": iv}, sym)
        return [[x["time"], x["close"]] for x in yahoo.parse_intraday(raw, sym) if x.get("close")]

    age = (date.today() - day).days
    rows = cached(f"fxi:fix:{iv}:{pair}:{day.isoformat()}", 120 if age <= 1 else 300 * 86400, fetch)[0]
    return [[int(t), c] for t, c in rows], iv


def fix_at(rows: list[list], step: int, epoch: int) -> tuple[float | None, int]:
    """(average of the closes of bars ending within HALF_WINDOW of `epoch`, how many there were)."""
    window = [c for t, c in rows if epoch - HALF_WINDOW < t + step <= epoch + HALF_WINDOW]
    return (sum(window) / len(window), len(window)) if window else (None, 0)


def half_hours(rows: list[list], step: int, day: date) -> list[dict]:
    start, out = day_start(day), []
    for k in range(48):
        epoch = start + 1800 * k
        v, n = fix_at(rows, step, epoch)
        if v is None:
            continue
        out.append({"epoch": epoch, "utc": f"{k // 2:02d}:{30 * (k % 2):02d}", "value": v, "n": n,
                    "london": _clock("uk", day, epoch), "ny": _clock("ny", day, epoch)})
    return out


def _clock(zone: str, day: date, epoch: int) -> str:
    return (datetime.fromtimestamp(epoch, timezone.utc) + timedelta(hours=utc_offset(zone, day))).strftime("%H:%M")


def _latest_day(x: str | None) -> tuple[date, bool]:
    if x:
        try:
            return date.fromisoformat(x), False
        except ValueError:
            raise ValueError("date: AAAA-MM-DD / YYYY-MM-DD") from None
    d = date.today()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d, True


def _day_with_bars(pair: str, x: str | None) -> tuple[date, list, str]:
    day, walk = _latest_day(x)
    for _ in range(5 if walk else 1):
        rows, iv = bars(pair, day)
        if rows:
            return day, rows, iv
        day -= timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
    raise LookupError(f"sem barras intradiárias de {pair} / no intraday bars for {pair}")


# ------------------------------------------------------------------ official values

def official(pair: str, day: date, sources: list[str], errors: list[str]) -> dict[str, dict]:
    """{source: {date, value}}: each source's value of `day`, or its latest one before it."""
    from . import fxfix
    age = max(7, (date.today() - day).days + 7)
    out = {}
    for s in sources:
        try:
            series = [x for x in fxfix.series_of(fxfix.table(s, age), pair) if x[0] <= day.isoformat()]
        except SourceError as e:
            errors.append(f"{fxfix.meta(s)['name']}: {e}")
            continue
        if series:
            out[s] = {"date": series[-1][0], "value": series[-1][1]}
    return out


def named_fixings(pair: str, day: date, rows: list, iv: str, errors: list[str]) -> list[dict]:
    step = 60 if iv == "1m" else 300
    wanted = [x for x in NAMED if x[0] != "ptax" or "BRL" in (pair[:3], pair[3:])]
    got = official(pair, day, [x[6] for x in wanted if x[6]], errors)
    out = []
    for key, pt, en, zone, hour, minute, src in wanted:
        epoch = local_to_utc(zone, day, hour, minute)
        v, n = fix_at(rows, step, epoch)
        off = got.get(src) if src else None
        same = off if off and off["date"] == day.isoformat() else None
        out.append({"id": key, "label": [pt, en], "epoch": epoch, "utc": datetime.fromtimestamp(epoch, timezone.utc).strftime("%H:%M"),
                    "value": v, "n": n,
                    "official": {"source": src, **same, "diff_bp": (v / same["value"] - 1) * 1e4 if v and same["value"] else None} if same else None})
    return out


# ------------------------------------------------------------------ routes

def intraday(q: dict) -> dict:
    pair = check_pair(q.get("pair"))
    day, rows, iv = _day_with_bars(pair, q.get("date"))
    errors: list[str] = []
    return {"pair": pair, "date": day.isoformat(), "interval": iv, "window_s": 2 * HALF_WINDOW,
            "half_hours": half_hours(rows, 60 if iv == "1m" else 300, day),
            "named": named_fixings(pair, day, rows, iv, errors), "errors": errors,
            "computed": True, "source": "Yahoo Finance", "fetched_at": now_iso(), "fixture": config.MODE == "fixtures"}


def forwards(q: dict) -> dict:
    """Spot fix at `at` (UTC HHMM, default the last half hour with bars) plus forward points at the standard tenors."""
    from . import fxrates
    pair = check_pair(q.get("pair"))
    b, c = fxrates.check_pair(pair)
    mb, mc = fxrates.market_pair(b, c)
    day, rows, iv = _day_with_bars(mb + mc, q.get("date"))
    step = 60 if iv == "1m" else 300
    at = (q.get("at") or "").replace(":", "")
    if at:
        if len(at) != 4 or not at.isdigit() or int(at[:2]) > 23 or int(at[2:]) > 59:
            raise ValueError("at: HHMM (UTC)")
        epoch = day_start(day) + int(at[:2]) * 3600 + int(at[2:]) * 60
    else:
        done = half_hours(rows, step, day)
        if not done:
            raise LookupError("sem fixing no dia / no fixing that day")
        epoch = done[-1]["epoch"]
    spot, _ = fix_at(rows, step, epoch)
    if spot is None:
        raise LookupError("sem barras nesse horário / no bars at that time")
    curve = fxrates.forward_curve(mb, mc, day, spot)
    flip = (mb, mc) != (b, c)
    out_rows = []
    for tenor, days in TENORS:
        f = fxrates.forward_at(curve, spot, days)
        if f is None:
            continue
        outright, s = (1 / f, 1 / spot) if flip else (f, spot)
        kind = next((k[2] for k in curve["knots"] if k[0] >= days), None)
        out_rows.append({"tenor": tenor, "days": days, "outright": outright, "points": outright - s, "kind": kind})
    return {"pair": pair, "date": day.isoformat(), "utc": datetime.fromtimestamp(epoch, timezone.utc).strftime("%H:%M"),
            "spot": 1 / spot if flip else spot, "rows": out_rows, "sources": curve.get("sources") or [],
            "asof": curve.get("asof"), "family": curve.get("family"), "computed": True, "fixture": config.MODE == "fixtures"}


def fixi(q: dict) -> dict:
    """Every fixing of one pair on one date: official ones from each publisher and the computed times."""
    from . import fxfix
    pair = check_pair(q.get("pair"))
    errors: list[str] = []
    day, _ = _latest_day(q.get("date"))
    sources = fxfix.sources_for(pair)
    got = official(pair, day, sources, errors)
    computed: list[dict] = []
    try:
        cday, rows, iv = _day_with_bars(pair, q.get("date") or day.isoformat())
        computed = [{**x, "date": cday.isoformat()} for x in named_fixings(pair, cday, rows, iv, errors)]
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"Yahoo: {e}")
    cells = {s: (v["date"], v["value"]) for s, v in got.items()}
    stats = fxfix.compare(cells)
    official_rows = [{"source": s, **fxfix.meta(s), "date": v["date"], "value": v["value"], "gap_bp": stats["gaps"].get(s)}
                     for s, v in got.items()]
    if not official_rows and not computed:
        raise LookupError("; ".join(errors) or f"sem fixings de {pair} / no fixings for {pair}")
    return {"pair": pair, "date": day.isoformat(), "official": official_rows, "median": stats["median"],
            "median_date": stats["date"], "computed": computed, "errors": errors, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [
    (r"^/api/fxfix/intraday$", intraday),
    (r"^/api/fxfix/intraday/forwards$", forwards),
    (r"^/api/fxfix/fixi$", fixi),
]
ROUTES_POST: list = []
