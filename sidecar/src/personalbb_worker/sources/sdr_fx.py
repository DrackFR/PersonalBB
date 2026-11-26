"""DTCC swap data repository, public dissemination (CFTC, keyless): the trades the FX screens use.

End-of-day cumulative files per asset class, published the next morning (UTC):
https://kgc0418-tdw-data-0.s3.amazonaws.com/cftc/eod/CFTC_CUMULATIVE_{RATES|FOREX}_YYYY_MM_DD.zip — one CSV of 110
columns inside (checked 2026-11-25: RATES 1.7 MB / 27k rows, FOREX 2.6-4 MB / 60-115k rows; files back to 2024-11).
A day without a session answers 403 or 404.

Only new trades count (Action type NEWT); identifiers later cancelled (EROR) are dropped. Each file is read once as a
stream and reduced:

  RATES  -> spot-starting fixed/floating swaps by currency and floating index, and cross-currency basis swaps, by tenor:
            median rate, lowest / highest, number of trades. Packages are left out.
  FOREX  -> NDF outrights by pair and expiry (median, lo, hi, last trade per venue) and one row per vanilla option.

A notional ending in '+' is capped by the dissemination rules: the real one is larger.
"""

import csv
import io
import math
import re
import statistics
import zipfile
from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError
from . import dtcc_sdr

SOURCE = dtcc_sdr.SOURCE
PAGE = "https://pddata.dtcc.com/ppd/cftcdashboard"
DATASET = {"RATES": "rates", "FOREX": "fx"}  # names of the shared downloader (sources/dtcc_sdr.py)
FIRST = date(2024, 11, 22)      # oldest file seen (checked 2026-11-25)
MISS_TTL = 2 * 3600             # a file not published yet is asked again after this long
KEEP_TTL = 400 * 86400          # a published file does not change
# calendar days -> label of the standard maturities; a swap counts when its length is within 2 days or 2%
TENORS = [(7, "1W"), (14, "2W"), (30, "1M"), (61, "2M"), (91, "3M"), (122, "4M"), (152, "5M"), (183, "6M"), (274, "9M"),
          (365, "1Y"), (548, "18M"), (730, "2Y"), (1096, "3Y"), (1461, "4Y"), (1826, "5Y"), (2557, "7Y"), (3652, "10Y")]
_NUM = re.compile(r"[^0-9.\-eE]")


def number(x: str | None) -> float | None:
    """'14,631,900', '1,000,000+' -> float; None for blanks and text."""
    s = _NUM.sub("", x or "")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def day(x: str | None) -> date | None:
    try:
        return date.fromisoformat((x or "")[:10])
    except ValueError:
        return None


def tenor_of(days: int) -> str | None:
    n, label = min(TENORS, key=lambda t: abs(t[0] - days))
    return label if abs(n - days) <= max(2, 0.02 * n) else None


class _Rows:
    """The CSV as dicts of the wanted columns only (DictReader over 110 columns is several times slower)."""

    def __init__(self, text, want: tuple[str, ...]):
        self.reader = csv.reader(text)
        head = next(self.reader, None) or []
        missing = [c for c in want if c not in head]
        if missing:
            raise SourceError(SOURCE, f"colunas ausentes no arquivo: {', '.join(missing[:3])} / columns missing from the file: {', '.join(missing[:3])}")
        self.idx = [(c, head.index(c)) for c in want]

    def __iter__(self):
        for r in self.reader:
            if r:
                yield {c: r[i] if i < len(r) else "" for c, i in self.idx}


ID, ORIG, ACTION = "Dissemination Identifier", "Original Dissemination Identifier", "Action type"
_RATES = (ID, ORIG, ACTION, "Execution Timestamp", "Effective Date", "Expiration Date", "UPI FISN", "UPI Underlier Name", "Package indicator",
          "Fixed rate-Leg 1", "Fixed rate-Leg 2", "Spread-Leg 1", "Spread-Leg 2", "Notional currency-Leg 1", "Notional currency-Leg 2")
_FOREX = (ID, ORIG, ACTION, "Execution Timestamp", "Expiration Date", "UPI FISN", "Package indicator", "Platform identifier",
          "Notional amount-Leg 1", "Notional amount-Leg 2", "Notional currency-Leg 1", "Notional currency-Leg 2", "Exchange rate",
          "Exchange rate basis", "Call currency", "Put currency", "Strike Price", "Option Premium Amount", "Option Premium Currency")


def _stat(v: list[float]) -> dict:
    return {"mid": round(statistics.median(v), 6), "lo": round(min(v), 6), "hi": round(max(v), 6), "n": len(v)}


def reduce_rates(text, since: date | None = None) -> dict:
    """{"ois": {ccy: {index: {tenor: {"mid","lo","hi","n"}}}}, "xccy": {ccy: {tenor: {...bp}}}} — rates in %, as quoted."""
    swaps: dict[str, tuple] = {}
    basis: dict[str, tuple] = {}
    for r in _Rows(text, _RATES):
        if r[ACTION] == "EROR":
            swaps.pop(r[ORIG], None)
            basis.pop(r[ORIG], None)
            continue
        f = r["UPI FISN"]
        if r[ACTION] != "NEWT" or not f.startswith("NA/Swap"):
            continue
        ex, ef, en = day(r["Execution Timestamp"]), day(r["Effective Date"]), day(r["Expiration Date"])
        if not (ex and ef and en) or not 0 <= (ef - ex).days <= 6 or (since and ex < since):
            continue
        t = tenor_of((en - ef).days)
        if not t:
            continue
        if f.startswith("NA/Swap Flt Flt"):
            c1, c2 = r["Notional currency-Leg 1"], r["Notional currency-Leg 2"]
            if c1 == c2 or "USD" not in (c1, c2):
                continue
            s1, s2 = number(r["Spread-Leg 1"]) or 0.0, number(r["Spread-Leg 2"]) or 0.0
            if abs(s1) > 0.02 or abs(s2) > 0.02 or (s1 and s2):
                continue
            # the spread as paid over the non-dollar floating leg (a spread on the dollar leg changes sign)
            leg = c1 if s1 else c2
            s = s1 or s2
            basis[r[ID]] = (c2 if c1 == "USD" else c1, t, 1e4 * (-s if leg == "USD" else s))
        elif f.startswith(("NA/Swap OIS", "NA/Swap Fxd Flt")) and r["Package indicator"].upper() != "TRUE":
            v = number(r["Fixed rate-Leg 1"])
            v = v if v is not None else number(r["Fixed rate-Leg 2"])
            if v is not None and -0.05 < v < 1:
                swaps[r[ID]] = (f[-3:], r["UPI Underlier Name"], t, v * 100)
    ois: dict = {}
    for c, u, t, v in swaps.values():
        ois.setdefault(c, {}).setdefault(u, {}).setdefault(t, []).append(v)
    xc: dict = {}
    for c, t, v in basis.values():
        xc.setdefault(c, {}).setdefault(t, []).append(v)
    return {"ois": {c: {u: {t: _stat(v) for t, v in ts.items()} for u, ts in us.items()} for c, us in ois.items()},
            "xccy": {c: {t: _stat(v) for t, v in ts.items()} for c, ts in xc.items()}}


def pair_of_basis(basis: str) -> tuple[str, str] | None:
    m = re.fullmatch(r"([A-Z]{3})/([A-Z]{3})", (basis or "").strip())
    return (m.group(1), m.group(2)) if m and m.group(1) != m.group(2) else None


def reduce_forex(text, since: date | None = None) -> dict:
    """{"ndf": {"USDBRL": {expiry: {"mid","lo","hi","n","usd","last": [[venue, time, rate]…],
    "hours": {"13": [median, n]}}}}, "options": [[…]]}. Trades executed before `since` (reported late) are left out.

    An option row: [time, c1, c2, n1, n2, call ccy, put ccy, strike, premium, premium ccy, expiry, venue, package 0/1]."""
    ndf: dict[str, tuple] = {}
    opts: dict[str, list] = {}
    for r in _Rows(text, _FOREX):
        if r[ACTION] == "EROR":
            ndf.pop(r[ORIG], None)
            opts.pop(r[ORIG], None)
            continue
        ex = day(r["Execution Timestamp"])
        if r[ACTION] != "NEWT" or not ex or (since and ex < since):
            continue
        f = r["UPI FISN"]
        if f.startswith("NA/Fwd NDF"):
            p, x, en = pair_of_basis(r["Exchange rate basis"]), number(r["Exchange rate"]), day(r["Expiration Date"])
            if p and x and x > 0 and en:
                n1, n2 = number(r["Notional amount-Leg 1"]) or 0.0, number(r["Notional amount-Leg 2"]) or 0.0
                usd = n1 if r["Notional currency-Leg 1"] == "USD" else n2 if r["Notional currency-Leg 2"] == "USD" else 0.0
                ndf[r[ID]] = (p[0] + p[1], en.isoformat(), x, usd, r["Platform identifier"], r["Execution Timestamp"])
        elif f.startswith(("NA/O Van", "NA/O NDO")):
            n1, n2, k, prem = (number(r[c]) for c in ("Notional amount-Leg 1", "Notional amount-Leg 2", "Strike Price", "Option Premium Amount"))
            en, pc = day(r["Expiration Date"]), r["Option Premium Currency"]
            if en and n1 and n2 and k and prem and prem > 0 and pc and (r["Call currency"] or r["Put currency"]):
                opts[r[ID]] = [r["Execution Timestamp"], r["Notional currency-Leg 1"], r["Notional currency-Leg 2"], n1, n2, r["Call currency"],
                               r["Put currency"], k, prem, pc, en.isoformat(), r["Platform identifier"], int(r["Package indicator"].upper() == "TRUE")]
    by: dict = {}
    for p, en, x, usd, venue, at in ndf.values():
        by.setdefault(p, {}).setdefault(en, []).append((x, usd, venue, at))
    out: dict = {}
    for p, exps in by.items():
        for en, v in exps.items():
            med = statistics.median(x[0] for x in v)
            ok = [x for x in v if abs(x[0] / med - 1) < 0.03]  # fat-finger and inverted rates
            if not ok:
                continue
            last: dict = {}
            for x, _, venue, at in ok:
                if venue not in last or at > last[venue][0]:
                    last[venue] = (at, x)
            xs = [x[0] for x in ok]
            hours: dict = {}
            for x, _, _, at in ok if len(ok) >= 5 else ():
                hours.setdefault(at[11:13], []).append(x)
            out.setdefault(p, {})[en] = {"mid": statistics.median(xs), "lo": min(xs), "hi": max(xs), "n": len(xs), "usd": round(sum(x[1] for x in ok)),
                                         "last": sorted(([k or "—", a, x] for k, (a, x) in last.items()), key=lambda z: z[1], reverse=True)[:8],
                                         "hours": {h: [statistics.median(v), len(v)] for h, v in sorted(hours.items())}}
    return {"ndf": out, "options": sorted(opts.values())}


REDUCE = {"RATES": reduce_rates, "FOREX": reduce_forex}


def _load(asset: str, d: date):
    """Reduced file of one day, or None when there was no session (or the file is not out yet)."""
    blob = dtcc_sdr.fetch(dtcc_sdr.file_url(DATASET[asset], d))  # only the reduced result is kept; None = no such file
    if blob is None:
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z, z.open(z.namelist()[0]) as f:
            return REDUCE[asset](io.TextIOWrapper(f, "utf-8", errors="replace", newline=""), d - timedelta(days=1))
    except (zipfile.BadZipFile, IndexError) as e:
        raise SourceError(SOURCE, f"arquivo {asset} de {d} ilegível / {asset} file of {d} unreadable") from e


def eod(asset: str, d: date) -> dict | None:
    """One session of RATES or FOREX, reduced and kept ({"date", …}); None without a session."""
    if d < FIRST or d > date.today() or d.weekday() == 6:
        return None
    key = f"sdrfx2:{asset}:{d.isoformat()}"
    # a miss is kept only for a while (the file may still come); a hit for good
    hit, ingested, _ = cached(key, KEEP_TTL, lambda: {"miss": True} if (x := _load(asset, d)) is None else x)
    if hit.get("miss"):
        if d < date.today() - timedelta(days=5):
            return None
        hit, ingested, _ = cached(key, MISS_TTL, lambda: {"miss": True} if (x := _load(asset, d)) is None else x)
        if hit.get("miss"):
            return None
    return {**hit, "date": d.isoformat(), "ingested_at": ingested, "source": SOURCE, "url": PAGE}


def latest(asset: str, on_or_before: date, sessions: int = 1, back: int = 8) -> list[dict]:
    """The last `sessions` published sessions on or before a date, newest first."""
    out, d = [], min(on_or_before, date.today())
    for _ in range(back):
        hit = eod(asset, d)
        if hit:
            out.append(hit)
            if len(out) >= sessions:
                break
        d -= timedelta(days=1)
    return out
