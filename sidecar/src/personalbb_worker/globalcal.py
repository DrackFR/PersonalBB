"""CAL GLOBAL: the market calendars (TradingView, ForexFactory) merged into the official BR/US calendar of econcal.

Order of authority, per row:
1. Official BR/US rows (IBGE, BCB, Focus, FRED, Fed) stay as they are; a market row for the same release (same
   country and day, time within OFFICIAL_SLACK, title matching OFFICIAL_MATCH[key]) is folded into it and only
   fills what the official sources lack — the consensus (forecast) above all, and prior/actual for releases
   without a series — converted to the official row's unit. The row's source then reads "IBGE + TradingView".
2. TradingView rows for every requested country (its own forecast, actual, unit, agency).
3. ForexFactory (this week only; no actuals) cross-checks TradingView — the same event (same country, time within
   FF_SLACK, similar title) keeps TradingView's values, gains FF's forecast as `xcheck` and the higher importance —
   and is the fallback: FF rows without a TradingView twin (or all of them when TradingView fails) are listed as
   their own rows, labelled ForexFactory.

Both feeds are unofficial: personal use only, nothing is redistributed. TradingView is cached per week (20 min for
the current week — actuals come in —, 3 h ahead, a day for past weeks); ForexFactory for an hour and never polled.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from . import store
from .kvcache import cached
from .net import SourceError
from .sources import forexfactory as ff, tradingview_calendar as tv

FF_TTL = 3600  # ForexFactory rate-limits hard: never more than once an hour
FF_SLACK = 10  # minutes between an FF row and its TradingView twin
OFFICIAL_SLACK = 180  # minutes between an official row and the market row for the same release
# Country groups typed after CAL (EU = euro area and its large members; UK = GB). Single ISO-2 codes also work.
GROUPS = {"EU": ("EU", "DE", "FR", "IT", "ES", "NL"), "UK": ("GB",), "GLOBAL": tv.COUNTRIES + ("WLD",)}
FF_COUNTRIES = {"US", "EU", "DE", "FR", "IT", "ES", "GB", "JP", "CN", "AU", "CA", "NZ", "CH", "WLD"}

# CAL key -> title of the same release in TradingView / ForexFactory (case-insensitive, whole title).
OFFICIAL_MATCH = {
    "BR": {
        "IPCA": r"inflation rate mom", "IPCA15": r"mid-month inflation rate mom( prel)?", "PIB": r"gdp growth rate qoq",
        "PNAD": r"unemployment rate", "PIM": r"industrial production mom", "PMC": r"retail sales mom",
        "PMS": r"services volume mom", "IPP": r"ppi mom", "COPOM": r"interest rate decision",
        "COPOM_ATA": r"copom (meeting )?minutes",
    },
    "US": {
        "PAYROLL": r"non ?farm payrolls|non-farm employment change", "CPI": r"inflation rate mom|cpi m/m",
        "GDP": r"gdp growth rate qoq( adv| 2nd est| 3rd est| final)?|(advance|prelim|final) gdp q/q",
        "PCE": r"core pce price index (mom|m/m)", "PPI": r"ppi (mom|m/m)", "RETAIL": r"retail sales (mom|m/m)",
        "IP": r"industrial production (mom|m/m)", "JOLTS": r"jolts job openings", "ECI": r"employment cost index (qoq|q/q)",
        "TRADE": r"balance of trade|trade balance", "ADP": r"adp (non-farm )?employment change",
        "CLAIMS": r"initial jobless claims|unemployment claims", "HOUSING": r"housing starts",
        "UMICH": r"michigan consumer sentiment( prel| final)?|(prelim |revised )?uom consumer sentiment",
        "FOMC": r"(fed )?interest rate( decision)?|federal funds rate",
    },
}
# Unit of an official value -> how many units of one ("mil" = thousands), to convert K/M/B market values.
UNIT_BASE = {"mil": 1e3, "Δ mil": 1e3, "mil anualiz.": 1e3, "pedidos": 1.0}

_PHRASES = [(r"\bm/m\b", " mom "), (r"\by/y\b", " yoy "), (r"\bq/q\b", " qoq "), (r"non[- ]farm", " nonfarm "),
            (r"federal funds rate|main refinancing rate|official bank rate|(official )?cash rate|overnight rate|policy rate",
             " interest "), (r"\buom\b", " michigan "), (r"\b(\d+)-y\b", r" \1 year "), (r"\bwpi\b", " wholesale prices "),
            (r"crude oil inventories", " crude oil stocks "), (r"economy watchers sentiment|eco watchers survey current", " watchers "),
            (r"federal budget balance|monthly budget statement", " budget "), (r"m2 money (stock|supply)|money supply m2", " m2 "),
            (r"businessnz manufacturing index|business nz pmi", " nz manufacturing pmi ")]
_SYN = {"cpi": "inflation", "payrolls": "employment", "jobless": "unemployment", "hicp": "inflation", "note": "bond",
        "ppi": "producer", "inventories": "stocks", "sentiment": "confidence"}
_STOP = {"of", "the", "and", "rate", "index", "s", "a", "sa", "nsa", "german", "french", "italian", "spanish", "us", "uk",
         "prel", "prelim", "final", "flash", "adv", "advance", "revised", "2nd", "3rd", "est", "change", "decision", "initial",
         "ecb", "fed", "boj", "boe", "rba", "boc", "snb", "rbnz", "pboc", "eia", "prices"}


# ------------------------------------------------------------------ regions

def countries_for(region: str, extra: str | None = None) -> tuple[str, ...]:
    """Country codes behind a region and an optional comma list (CAL GLOBAL, CAL EU, CAL JP,MX…)."""
    region = (region or "ALL").upper()
    base = {"ALL": ("BR", "US"), "BR": ("BR",), "US": ("US",)}.get(region)
    if base is None and region != "GLOBAL":
        raise ValueError(f"região desconhecida: {region} / unknown region: {region}")
    if not extra:
        return base or GROUPS["GLOBAL"]
    out: list[str] = []
    for c in (x.strip().upper() for x in extra.split(",") if x.strip()):
        group = GROUPS.get(c) or ((c,) if c in tv.COUNTRIES or c == "WLD" else None)
        if not group:
            raise ValueError(f"país não coberto: {c} (use {', '.join(['EU', 'UK', *tv.COUNTRIES])}) / country not covered: {c} (use {', '.join(['EU', 'UK', *tv.COUNTRIES])})")
        out += [g for g in group if g not in out]
    return tuple(out)


# ------------------------------------------------------------------ rows -> CAL events (pure)

def _blank(**kw) -> dict:
    return {"time_known": True, "series": None, "cmd": None, "url": None, "ref": None, "detail": None, "key": None,
            "prior": None, "actual": None, "consensus": None, "kind": "release", **kw}


def _tag(v: dict | None, source: str) -> dict | None:
    return {**v, "source": source} if v and v.get("value") is not None else None


def tv_events(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        detail = " · ".join(x for x in (r.get("agency"), r.get("indicator")) if x)
        out.append(_blank(id=r["id"], at=r["at"], date=r["date"], country=r["country"], title=[r["title"], r["title"]],
                          detail=detail or None, ref=r.get("period"), source=tv.SOURCE, importance=r["importance"],
                          url=r.get("url"), prior=_tag(r.get("previous"), tv.SOURCE), consensus=_tag(r.get("forecast"), tv.SOURCE),
                          actual=_tag(r.get("actual"), tv.SOURCE)))
    return out


def ff_events(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append(_blank(id=r["id"], at=r["at"], date=r["date"], time_known=r["at"] is not None, country=r["country"],
                          title=[r["title"], r["title"]], detail=f"ForexFactory · impacto {r['impact']}" if r.get("impact") else None,
                          source=ff.SOURCE, importance=r["importance"], kind="holiday" if r.get("holiday") else "release",
                          url=r.get("url"), prior=_tag(r.get("previous"), ff.SOURCE), consensus=_tag(r.get("forecast"), ff.SOURCE)))
    return out


def tokens(title: str) -> set[str]:
    s = title.lower()
    for pat, rep in _PHRASES:
        s = re.sub(pat, rep, s)
    return {_SYN.get(w, w) for w in re.findall(r"[a-z0-9]+", s)} - _STOP


def similarity(a: str, b: str) -> float:
    x, y = tokens(a), tokens(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _minutes(a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    pa = datetime.fromisoformat(a.replace("Z", "+00:00"))
    pb = datetime.fromisoformat(b.replace("Z", "+00:00"))
    return abs((pa - pb).total_seconds()) / 60


def merge_ff(tv_ev: list[dict], ff_ev: list[dict]) -> list[dict]:
    """TradingView rows with ForexFactory cross-checks, then the FF rows that have no TradingView twin."""
    taken: set[str] = set()
    extra = []
    for f in ff_ev:
        cands = [t for t in tv_ev if t["id"] not in taken and t["country"] == f["country"]
                 and (m := _minutes(t["at"], f["at"])) is not None and m <= FF_SLACK]
        scored = sorted(((similarity(f["title"][1], t["title"][1]), t) for t in cands), key=lambda x: -x[0])
        best = scored[0] if scored else None
        if best and (best[0] >= 0.5 or (len(cands) == 1 and best[0] >= 0.25)):
            t = best[1]
            taken.add(t["id"])
            t["importance"] = max(t["importance"], f["importance"])
            t["source"] = f"{tv.SOURCE} + {ff.SOURCE}"
            if f.get("consensus"):
                t["xcheck"] = {**f["consensus"], "title": f["title"][1]}
                if not t.get("consensus"):
                    t["consensus"] = f["consensus"]
            continue
        extra.append(f)
    return tv_ev + extra


def convert(v: dict | None, official_unit: str | None) -> dict | None:
    """A market value in the unit of the official row (K/M/B into thousands…); its own unit when they differ."""
    if not v or v.get("value") is None:
        return None
    unit, scale = v.get("unit"), v.get("scale")
    if official_unit:
        if official_unit.startswith("%") and unit == "%":
            return {**v, "unit": official_unit}
        if official_unit in UNIT_BASE and unit in (None, "") and (scale in tv.SCALES or scale is None):
            mult = tv.SCALES.get(scale, 1.0) if scale else 1.0
            return {**v, "value": v["value"] * mult / UNIT_BASE[official_unit], "unit": official_unit, "scale": None}
        if official_unit in ("índice",) and not unit and not scale:
            return {**v, "unit": official_unit}
    return dict(v)


def merge_official(official: list[dict], market: list[dict]) -> list[dict]:
    """Fold market rows into the official BR/US rows of the same release; returns the market rows left over."""
    used: set[str] = set()
    for e in official:
        pat = OFFICIAL_MATCH.get(e["country"], {}).get(e.get("key") or "")
        if not pat:
            continue
        rx = re.compile(rf"^(?:{pat})$", re.I)
        best = None
        for m in market:
            if m["id"] in used or m["country"] != e["country"] or not rx.match(m["title"][1]):
                continue
            gap = _minutes(e.get("at"), m.get("at"))
            if m["date"] != e["date"] and gap is None:
                continue
            if gap is not None and gap > OFFICIAL_SLACK:
                continue
            rank = (gap if gap is not None else 0.0, -m["importance"])
            if best is None or rank < best[0]:
                best = (rank, m)
        if not best:
            continue
        m = best[1]
        used.add(m["id"])
        unit = next((x.get("unit") for x in (e.get("actual"), e.get("prior"), e.get("consensus")) if x and x.get("unit")), None)
        filled = []
        for k in ("consensus", "prior", "actual"):
            if e.get(k) is None and m.get(k) is not None:
                e[k] = convert(m[k], unit)
                filled.append(k)
        if m.get("xcheck"):
            e["xcheck"] = convert(m["xcheck"], unit)
        if filled:
            src = m["source"].split(" + ")[0]
            e["source"] = f"{e['source']} + {src}"
        e.setdefault("market_url", m.get("url"))
    return [m for m in market if m["id"] not in used]


# ------------------------------------------------------------------ loading (cached)

def _tv_ttl(mon: date, today: date) -> int:
    sun = mon + timedelta(days=6)
    if mon - timedelta(days=1) <= today <= sun + timedelta(days=1):
        return 20 * 60
    return 3 * 3600 if mon > today else 24 * 3600


def load(countries: tuple[str, ...], start: date, end: date, today: date | None = None) -> tuple[list[dict], dict]:
    """(market events for the countries in [start, end], status per feed) — TradingView merged with ForexFactory."""
    today = today or date.today()
    status: dict[str, dict] = {}
    tv_cs = tuple(sorted(c for c in countries if c in tv.COUNTRIES))
    rows: list[dict] = []
    if tv_cs:
        store.db()
        chunks = tv.weeks(start, end)

        def one(ch):
            mon, sun = ch
            try:
                return cached(f"cal:tv:{mon}:{','.join(tv_cs)}", _tv_ttl(mon, today), lambda: tv.events(mon, sun, tv_cs)), None
            except (SourceError, ValueError) as e:
                return None, str(e)

        with ThreadPoolExecutor(max_workers=3) as pool:
            got = list(pool.map(one, chunks))
        ok = [g for g, _ in got if g]
        for data, _, _ in ok:
            rows += data
        errs = sorted({e for _, e in got if e})
        status[tv.SOURCE] = {"ingested_at": min((g[1] for g in ok), default=None), "stale": any(g[2] for g in ok) or bool(errs),
                             "error": "; ".join(errs) or None}
    tv_ev = tv_events([r for r in rows if start.isoformat() <= r["date"] <= end.isoformat()])
    ff_ev: list[dict] = []
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)  # FF weeks run Sunday–Saturday
    if FF_COUNTRIES & set(countries) and start <= sunday + timedelta(days=13) and end >= sunday:
        store.db()
        try:
            data, ing, stale = cached("cal:ff:thisweek", FF_TTL, lambda: ff.week("thisweek"))
            rows_ff = list(data)
            if end > sunday + timedelta(days=6):
                try:
                    nxt, _, _ = cached("cal:ff:nextweek", FF_TTL, lambda: ff.week("nextweek"))
                    rows_ff += nxt
                except SourceError:
                    pass
            ff_ev = ff_events([r for r in rows_ff if r["country"] in countries and start.isoformat() <= r["date"] <= end.isoformat()])
            status[ff.SOURCE] = {"ingested_at": ing, "stale": stale, "error": None}
        except (SourceError, ValueError) as e:
            status[ff.SOURCE] = {"ingested_at": None, "stale": True, "error": str(e)}
    return merge_ff(tv_ev, ff_ev), status


def enrich(official: list[dict], countries: tuple[str, ...], start: date, end: date, today: date | None = None) -> tuple[list[dict], dict]:
    """Official rows (filled in place where they lack values) plus the market rows that are not the same release."""
    market, status = load(countries, start, end, today)
    rest = merge_official(official, market)
    return official + rest, status
