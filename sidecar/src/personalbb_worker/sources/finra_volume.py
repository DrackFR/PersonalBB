"""FINRA Reg SHO daily off-exchange short-sale volume files."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
import math
import re

from .. import config, net

SOURCE = "FINRA Reg SHO"
URL = "https://cdn.finra.org/equity/regsho/daily/{venue}shvol{day}.txt"
VENUES = ("CNMS", "FNSQ", "FNQC", "FNYX", "FORF")
TTL = 7 * 86400


def _symbol(value):
    return re.sub(r"[\s/-]+", ".", value.strip().upper())


def parse_file(text: str, day: date) -> dict:
    lines = iter(text.lstrip("\ufeff").splitlines())
    header = next(lines, "").lower().replace(" ", "").strip()
    if header.rstrip("|") != "date|symbol|shortvolume|shortexemptvolume|totalvolume|market":
        raise net.SourceError(SOURCE, "formato Reg SHO inválido / invalid Reg SHO file header")
    out = {}
    for line in lines:
        fields = line.split("|")
        if len(fields) < 6 or fields[0] != day.strftime("%Y%m%d"):
            continue
        try:
            short, exempt, total = map(float, fields[2:5])
        except ValueError:
            continue
        symbol = _symbol(fields[1])
        if symbol and 0 <= exempt <= short <= total and 0 < total < math.inf:
            out[symbol] = {"date": day.isoformat(), "short": short, "exempt": exempt, "total": total,
                           "market": fields[5], "ratio": short / total}
    return out


@lru_cache(maxsize=64)
def _parsed(path, stamp, day):
    return parse_file(path.read_text(encoding="utf-8"), day)


def _day(venue, day):
    ymd = day.strftime("%Y%m%d")
    try:
        path, meta = net.cached_file(URL.format(venue=venue, day=ymd), SOURCE, f"{venue}-{ymd}.txt", TTL)
        return _parsed(path, meta["fetched_at"], day), meta
    except net.SourceError as exc:
        if exc.status in (403, 404):  # The CDN can deny a key that does not exist.
            return None, {}
        raise


def averages(rows: list[dict]) -> list[dict]:
    """Means over 20 observations of the security in the selected facility."""
    result = []
    for i, row in enumerate(rows):
        window = rows[i - 19:i + 1] if i >= 19 else []
        result.append({**row, **{f"{key}_20": sum(x[key] for x in window) / 20 if window else None
                                for key in ("short", "exempt", "total", "ratio")}})
    return result


def history(symbol: str, venue: str, end: date | None = None, sessions: int = 30) -> dict:
    if venue not in VENUES:
        raise ValueError(f"venue ∈ {', '.join(VENUES)}")
    end = end or date.today()
    symbol = _symbol(symbol)
    days = [end - timedelta(days=i) for i in range((sessions + 19) * 8 // 5 + 4)]
    days = [day for day in days if day.weekday() < 5]
    rows, metas, gaps = [], [], []
    if config.MODE == "fixtures":
        rows = [{"date": d.isoformat(), "short": 45 + i, "exempt": 5, "total": 200 + i,
                 "market": "Q", "ratio": (45 + i) / (200 + i)} for i, d in enumerate(reversed(days))]
    else:
        # Fetch recent data first. Stop once the visible window and its moving-average warmup are covered.
        with ThreadPoolExecutor(max_workers=6) as pool:
            for offset in range(0, len(days), 6):
                batch = days[offset:offset + 6]
                jobs = [pool.submit(_day, venue, day) for day in batch]
                for day, job in zip(batch, jobs):
                    try:
                        records, meta = job.result()
                    except net.SourceError:
                        gaps.append(day.isoformat())
                        continue
                    if records and symbol in records:
                        rows.append(records[symbol])
                        metas.append(meta)
                if len(rows) >= sessions + 19:
                    break
        rows.reverse()
    result = averages(rows)[-sessions:]
    return {"symbol": symbol, "venue": venue, "history": result, "latest": result[-1] if result else None,
            "failed_days": gaps, "source": "PersonalBB fixtures" if config.MODE == "fixtures" else SOURCE,
            "ingested_at": max((m["fetched_at"] for m in metas), default=None),
            "stale": any(m.get("stale") for m in metas)}
