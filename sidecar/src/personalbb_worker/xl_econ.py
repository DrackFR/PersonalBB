"""XL economics: economic releases and surprises (ECO:…) and SERIES metadata behind /api/xl/bdp|bdh|bds.

Securities
  ECO:BR:IPCA · ECO:US:CPI             an official CAL release (keys of econcal.BR_RELEASES / US_RELEASES, COPOM, FOMC)
  ECO:US:TV:NONFARM-PAYROLLS           a market-calendar row (TradingView / ForexFactory title), any covered country
  ECO:BR · ECO:US · ECO:ALL · ECO:GLOBAL · ECO:EU · ECO:JP    a country or region (ECO_CALENDAR, ECO_INDICATORS)

Where the values come from (nothing here calls a provider; free sources only):
  releases   SURP's store (surprise.history: the consensus captured BEFORE each release, the first actual, s and z),
             completed from CAL (econcal.h_calendar with the market feeds) when the store has no row for the
             indicator, or no upcoming one. A row that comes only from CAL has no standardised surprise.
  survey     the consensus SURP compares with: Focus → TradingView → ForexFactory (one figure, the source's median
             or forecast; the free sources publish no contributor list).
  surprise   actual − survey, only when the units agree; z = surprise ÷ sample sd of the indicator's EARLIER
             surprises (surprise.MIN_N of them at least).
  revised    what the NEXT release of the same indicator says this one was: its revised prior when SURP or the
             calendar has one (`prior_revised`, the event's `revised`), else its prior (equal to the actual = not
             revised); blank for the latest release and when the next release is more than 1.6 typical gaps away.
  metadata   the series payload of /api/series (label, unit, source, frequency), FRED's series record when the free
             FRED key is set (seasonal adjustment, last update, release dates), Ipeadata's catalogue (last update).
"""

import re
import threading
import time
from datetime import date, datetime, timedelta, timezone

from . import config
from .xl import XLError, parse_date

ECO = "ECO"
REGIONS = ("ALL", "BR", "US", "GLOBAL")
CAL_BACK, CAL_AHEAD = 60, 120  # days of CAL read for an indicator the store does not have (CAL itself holds −60 / +150)
LIST_DAYS = 30                 # days around today read from CAL to list the indicators of other countries
CAL_TTL = 120                  # seconds one CAL window is reused: a universe asks for it once per indicator
USAGE = ("use ECO:<país>:<indicador> (ECO:BR:IPCA, ECO:US:CPI, ECO:US:TV:<título>); a lista vem de BDS ECO_INDICATORS"
         " / use ECO:<country>:<indicator> (ECO:BR:IPCA, ECO:US:CPI, ECO:US:TV:<title>); BDS ECO_INDICATORS lists them")
REGION_ONLY = ("pede país ou região: ECO:BR, ECO:US, ECO:ALL, ECO:GLOBAL, ECO:EU, ECO:JP…"
               " / takes a country or region: ECO:BR, ECO:US, ECO:ALL, ECO:GLOBAL, ECO:EU, ECO:JP…")
SOURCES = "SURP + CAL (IBGE, BCB, Focus, FRED, Fed, TradingView, ForexFactory)"

# field id -> key of _field
FIELDS = {
    "ECO_NAME": "name", "ECO_COUNTRY": "country", "ECO_RELEASE_DT": "date", "ECO_RELEASE_TIME": "time",
    "ECO_RELEASE_LOCAL": "local", "ECO_PERIOD": "period", "ECO_SURVEY": "survey", "ECO_SURVEY_SOURCE": "survey_source",
    "ECO_ACTUAL": "actual", "ECO_PRIOR": "prior", "ECO_REVISED": "revised", "ECO_SURPRISE": "surprise",
    "ECO_SURPRISE_Z": "z", "ECO_RELEVANCE": "relevance", "ECO_UNIT": "unit",
    "ECO_NEXT_DT": "date", "ECO_NEXT_TIME": "time", "ECO_NEXT_LOCAL": "local", "ECO_NEXT_PERIOD": "period",
    "ECO_NEXT_SURVEY": "survey",
}
STATIC = ("ECO_NAME", "ECO_COUNTRY", "ECO_RELEVANCE", "ECO_UNIT")  # known before the first release
REL_COLS = ["date", "time_utc", "time_local", "period", "survey", "actual", "prior", "revised", "surprise", "surprise_z",
            "unit", "survey_source", "relevance"]
CAL_COLS = ["date", "time_utc", "time_local", "country", "indicator", "event", "period", "relevance", "survey", "actual",
            "prior", "surprise", "surprise_z", "unit", "kind", "source"]
IND_COLS = ["indicator", "country", "name", "name_en", "relevance", "series", "releases", "with_survey", "first", "last"]


# ------------------------------------------------------------------ ids, time (pure)

def parse(sec: str) -> tuple[str, str | None]:
    """ECO:BR → ("BR", None); ECO:BR:IPCA → ("BR", "BR:IPCA"); ECO:US:TV:NONFARM-PAYROLLS → ("US", "US:tv:nonfarm-payrolls")."""
    parts = (sec or "").upper().split(":")
    if parts[0] != ECO or len(parts) < 2 or not parts[1]:
        raise XLError(USAGE)
    cc = parts[1]
    if len(parts) == 2:
        return cc, None
    if parts[2] == "TV":
        slug = ":".join(parts[3:]).lower()
        if not slug:
            raise XLError(USAGE)
        return cc, f"{cc}:tv:{slug}"
    return cc, f"{cc}:{':'.join(parts[2:])}"


def sec_of(indicator: str) -> str:
    """SURP's indicator id as an XL security: BR:IPCA → ECO:BR:IPCA; US:tv:x-y → ECO:US:TV:X-Y."""
    return f"{ECO}:{indicator.upper()}"


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _utc(s: str | None) -> str | None:
    return _parse(s).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if s else None


def _local(s: str | None) -> str | None:
    """A UTC stamp as wall-clock time of this computer (YYYY-MM-DD HH:MM)."""
    return _parse(s).astimezone().strftime("%Y-%m-%d %H:%M") if s else None


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def countries(cc: str) -> tuple[str, ...]:
    from . import globalcal
    return globalcal.countries_for(cc) if cc in ("ALL", "BR", "US") else globalcal.countries_for("GLOBAL", None if cc == "GLOBAL" else cc)


_cal_lock = threading.Lock()
_cal_memo: dict = {}  # (mode, region, from, to) -> [lock, epoch, answer]


def calendar(cc: str, start: date, end: date) -> dict:
    """CAL with the market feeds for a country or region. The answer is shared for CAL_TTL seconds (read-only):
    the items of a universe each ask for the same window, and building it costs seconds even with warm caches."""
    from . import econcal
    key = (config.MODE, cc, start.isoformat(), end.isoformat())
    with _cal_lock:
        for k in [k for k, v in _cal_memo.items() if time.time() - v[1] > CAL_TTL and k != key]:
            del _cal_memo[k]
        slot = _cal_memo.setdefault(key, [threading.Lock(), 0.0, None])
    with slot[0]:
        if slot[2] is None or time.time() - slot[1] > CAL_TTL:
            q = {"region": cc} if cc in REGIONS else {"region": "GLOBAL", "countries": cc}
            slot[2] = econcal.h_calendar({"from": key[2], "to": key[3], **q, "feeds": "1"})
            slot[1] = time.time()
        return slot[2]


# ------------------------------------------------------------------ releases of one indicator

def event_row(e: dict) -> dict:
    """A CAL event in the shape of a SURP release row (surprise.history), without the standardised surprise."""
    from . import surprise
    title = e.get("title") or ["", ""]
    if isinstance(title, str):
        title = [title, title]
    a, p, rev = e.get("actual") or {}, e.get("prior") or {}, e.get("revised") or {}
    cons = None
    for v in (e.get("consensus"), e.get("xcheck")):
        if v and _num(v.get("value")) is not None:
            cons = {"value": _num(v["value"]), "unit": surprise.unit_of(v),
                    "source": str(v.get("source") or e.get("source") or "?").split(" + ")[0]}
            break
    row = {"rid": surprise.release_id(e), "indicator": surprise.indicator_id(e), "country": e["country"],
           "title_pt": title[0], "title_en": title[1], "date": e["date"], "release_at": _utc(e.get("at")),
           "cutoff_at": surprise.cutoff_at(e), "ref": e.get("ref"), "importance": e.get("importance"), "relevance": _relevance(e),
           "actual": _num(a.get("value")), "actual_unit": surprise.unit_of(a), "actual_period": a.get("period"),
           "prior": _num(p.get("value")), "prior_unit": surprise.unit_of(p), "prior_revised": _num(rev.get("value")),
           "prior_revised_unit": surprise.unit_of(rev), "consensus": cons, "kind": e.get("kind"),
           "source": e.get("source"), "origin": "cal", "s": None, "z": None}
    if row["actual"] is not None and cons and surprise.units_agree(row["actual_unit"], cons["unit"]):
        row["s"] = round(row["actual"] - cons["value"], 10)
    return row


def add_revised(rows: list[dict]) -> None:
    """rows oldest first: `revised` of a release = the next one's revised prior, else its prior (module docstring).
    SURP keeps the two apart (`prior` = the one seen before the release, `prior_revised` = a later, different one);
    rows of a store that has no `prior_revised` yet only have the first."""
    from . import surprise
    days = [date.fromisoformat(r["date"]) for r in rows]
    gaps = sorted((b - a).days for a, b in zip(days, days[1:]) if b > a)
    limit = 1.6 * gaps[len(gaps) // 2] if len(gaps) >= 3 else 100
    for i, r in enumerate(rows):
        r["revised"] = None
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if not nxt or r.get("actual") is None or (days[i + 1] - days[i]).days > limit:
            continue
        for value, unit in ((nxt.get("prior_revised"), nxt.get("prior_revised_unit")), (nxt.get("prior"), nxt.get("prior_unit"))):
            if value is not None and surprise.units_agree(unit, r.get("actual_unit")):
                r["revised"] = value
                break


def releases(indicator: str, cc: str, future: bool = False, now: datetime | None = None) -> list[dict]:
    """Releases of one indicator, oldest first: SURP's store, completed from CAL when the store has no row for it
    (or, with future=True, no upcoming one)."""
    from . import surprise
    now = now or surprise.now_utc()
    rows = [{**r, "origin": "surp"} for r in surprise.history(surprise._db(), indicator)]
    if not rows or (future and not any(_parse(r["cutoff_at"]) > now for r in rows)):
        today = date.today()
        try:  # always the same window, so every indicator of a country shares one CAL answer
            cal = calendar(cc, today - timedelta(days=CAL_BACK), today + timedelta(days=CAL_AHEAD))
        except Exception:
            if not rows:
                raise
            cal = {"events": []}  # the stored releases still answer; only the upcoming one is unknown
        have = {r["rid"] for r in rows}
        for e in cal["events"]:
            if e.get("kind") in surprise.KINDS and e.get("date") and e.get("country") and surprise.indicator_id(e) == indicator:
                x = event_row(e)
                if x["rid"] not in have and (not rows or _parse(x["cutoff_at"]) > now):
                    have.add(x["rid"])  # with a stored history, CAL only adds what is still to come
                    rows.append(x)
        rows.sort(key=lambda r: r.get("release_at") or r["cutoff_at"])
    if not rows and indicator in official(("US",)) and not config.FRED_API_KEY:
        raise XLError(f"{sec_of(indicator)}: a agenda oficial dos EUA precisa da chave gratuita do FRED (SOURCES); sem ela use os "
                      "indicadores ECO:US:TV:… (BDS ECO_INDICATORS, sec = ECO:US)"
                      f" / {sec_of(indicator)}: the official US schedule needs the free FRED key (SOURCES); without it use the "
                      "ECO:US:TV:… indicators (BDS ECO_INDICATORS, sec = ECO:US)")
    if not rows:
        raise XLError(f"sem divulgações de {sec_of(indicator)} no SURP nem no calendário (lista: BDS ECO_INDICATORS)"
                      f" / no releases of {sec_of(indicator)} in SURP or in the calendar (list: BDS ECO_INDICATORS)")
    add_revised(rows)
    return rows


def _relevance(r: dict):
    if r.get("relevance") is not None:
        return r["relevance"]
    importance = r.get("importance")
    return importance + 1 if importance is not None else None


def _field(r: dict, key: str, q: dict):
    c = r.get("consensus") or {}
    if key == "name":
        pt, en = r.get("title_pt"), r.get("title_en")
        return (en or pt) if (q.get("lang") or "").lower() == "en" else (pt or en)
    if key == "time":
        return r.get("release_at")
    if key == "local":
        return _local(r.get("release_at"))
    if key == "period":
        return r.get("ref") or r.get("actual_period")
    if key == "survey":
        return c.get("value")
    if key == "survey_source":
        return c.get("source")
    if key == "surprise":
        return None if r.get("s") is None else round(r["s"], 10)
    if key == "relevance":
        return _relevance(r)
    if key == "unit":
        return r.get("actual_unit") or c.get("unit") or r.get("prior_unit")
    return r.get(key)  # country, date, actual, prior, revised, z


def point(rows: list[dict], fid: str, q: dict, now: datetime | None = None):
    """One field of the latest release that has an actual (asof= caps its date), or of the next scheduled one
    (ECO_NEXT_*)."""
    from . import surprise
    now = now or surprise.now_utc()
    upcoming = next((r for r in rows if _parse(r["cutoff_at"]) > now), None)
    if fid.startswith("ECO_NEXT_"):
        return _field(upcoming, FIELDS[fid], q) if upcoming else None
    asof = parse_date(q.get("asof"))
    past = [r for r in rows if _parse(r["cutoff_at"]) <= now and (asof is None or r["date"] <= asof.isoformat())]
    r = ([x for x in past if x.get("actual") is not None] or past or [None])[-1]
    if r is None:
        r = (upcoming or rows[0]) if fid in STATIC and asof is None else None
    return _field(r, FIELDS[fid], q) if r else None


def history(rows: list[dict], fid: str, q: dict) -> dict:
    """{release date: value} for a BDH field."""
    return {r["date"]: _field(r, FIELDS[fid], q) for r in rows}


# ------------------------------------------------------------------ bulk tables

def _window(q: dict, back: int, ahead: int) -> tuple[date, date]:
    today = date.today()
    start = parse_date(q.get("start"), today) or today - timedelta(days=back)
    end = parse_date(q.get("end"), today) or today + timedelta(days=ahead)
    if start > end:
        raise XLError(f"start {start} depois de end {end} / start {start} after end {end}")
    return start, end


def _min_relevance(q: dict) -> int:
    raw = str(q.get("relevance") or "").strip()
    if not raw:
        return 0
    if raw not in ("1", "2", "3", "4"):
        raise XLError("relevance ∈ 1 2 3 4 (mínimo; 4 = alta) / relevance ∈ 1 2 3 4 (minimum; 4 = high)")
    return int(raw)


def _region(q: dict, fid: str) -> str:
    raw = " ".join(str(q.get("sec") or "ALL").split()).upper()
    cc, ind = parse(raw if raw.startswith(f"{ECO}:") else f"{ECO}:{raw}")
    if ind:
        raise XLError(f"{fid} {REGION_ONLY}")
    return cc


def bds_releases(q: dict) -> tuple[str, list, list, dict]:
    raw = " ".join(str(q.get("sec") or "").split()).upper()
    cc, ind = parse(raw if raw.startswith(f"{ECO}:") else f"{ECO}:{raw}")
    if not ind:
        raise XLError(f"ECO_RELEASES pede um indicador / ECO_RELEASES takes an indicator — {USAGE}")
    rows = releases(ind, cc, future=True)
    start, end = parse_date(q.get("start")), parse_date(q.get("end"))
    keep = [r for r in rows if (start is None or r["date"] >= start.isoformat()) and (end is None or r["date"] <= end.isoformat())]
    keys = ("date", "time", "local", "period", "survey", "actual", "prior", "revised", "surprise", "z", "unit",
            "survey_source", "relevance")
    last = rows[-1]
    meta = {"indicator": sec_of(ind), "country": last["country"], "name": last.get("title_pt"), "name_en": last.get("title_en"),
            "source": SOURCES, "from_calendar_only": sum(1 for r in keep if r["origin"] == "cal")}
    return sec_of(ind), REL_COLS, [[_field(r, k, q) for k in keys] for r in keep], meta


def _stored(start: date, end: date) -> dict[str, dict]:
    """SURP rows (with s and z) of every indicator that has a release in the window, by release id."""
    from . import surprise
    conn = surprise._db()
    s, e = start.isoformat(), end.isoformat()
    inds = [r["indicator"] for r in conn.execute("SELECT DISTINCT indicator FROM surprise_release WHERE date>=? AND date<=?", (s, e))]
    return {r["rid"]: r for ind in inds for r in surprise.history(conn, ind) if s <= r["date"] <= e}


def bds_calendar(q: dict) -> tuple[str, list, list, dict]:
    from . import surprise
    cc = _region(q, "ECO_CALENDAR")
    start, end = _window(q, 3, 21)
    floor = _min_relevance(q)
    everything = str(q.get("all") or "").strip().lower() in ("1", "true", "yes", "sim")
    cal = calendar(cc, start, end)
    stored = _stored(start, end)
    out = []
    for e in cal["events"]:
        if not e.get("date") or not e.get("country") or (not everything and e.get("kind") not in surprise.KINDS):
            continue
        relevance = _relevance(e)
        if (relevance or 0) < floor:
            continue
        x = event_row(e)
        st = stored.get(x["rid"]) or {}
        c = st.get("consensus") or x["consensus"] or {}
        actual = st.get("actual") if st.get("actual") is not None else x["actual"]
        s = st.get("s") if st.get("s") is not None else x["s"]
        s = None if s is None else round(s, 10)
        out.append([x["date"], x["release_at"], _local(x["release_at"]), x["country"], sec_of(x["indicator"]),
                    _field(x, "name", q), x.get("ref") or x.get("actual_period"), relevance, c.get("value"), actual,
                    x["prior"], s, st.get("z"), x["actual_unit"] or c.get("unit") or x["prior_unit"], x.get("kind"),
                    x.get("source")])
    errors = {k: v["error"] for k, v in (cal.get("sources") or {}).items() if v.get("error")}
    meta = {"from": start.isoformat(), "to": end.isoformat(), "countries": cal.get("countries"), "source": SOURCES,
            "source_errors": errors, "fixture": bool(cal.get("fixture"))}
    return f"{ECO}:{cc}", CAL_COLS, out, meta


def official(cs: tuple[str, ...]) -> dict[str, dict]:
    """The releases CAL builds from official sources, by indicator id."""
    from . import econcal
    out = {}
    if "BR" in cs:
        for key, pt, en, imp, series, _focus in econcal.BR_RELEASES.values():
            out[f"BR:{key}"] = {"country": "BR", "name": pt, "name_en": en, "relevance": imp + 1, "series": series}
        out["BR:COPOM"] = {"country": "BR", "name": "Copom — decisão da Selic", "name_en": "Copom rate decision",
                           "relevance": 4, "series": "SGS:432"}
    if "US" in cs:
        for key, pt, en, imp, _hhmm, series, _tr in econcal.US_RELEASES.values():
            out[f"US:{key}"] = {"country": "US", "name": pt, "name_en": en, "relevance": imp + 1, "series": series}
        out["US:FOMC"] = {"country": "US", "name": "FOMC — decisão de juros", "name_en": "FOMC rate decision",
                          "relevance": 4, "series": "FRED:DFEDTARU"}
    return out


def bds_indicators(q: dict) -> tuple[str, list, list, dict]:
    """Indicators of a country or region: CAL's official releases, what SURP has recorded and, for countries other
    than Brazil and the US, the market-calendar rows of the days around today."""
    from . import surprise
    cc = _region(q, "ECO_INDICATORS")
    cs = countries(cc)
    floor = _min_relevance(q)
    out = {k: {**v, "releases": 0, "with_survey": 0, "first": None, "last": None} for k, v in official(cs).items()}
    conn = surprise._db()
    sql = ("SELECT r.indicator, MAX(r.country) AS country, MAX(r.title_pt) AS title_pt, MAX(r.title_en) AS title_en, COUNT(*) AS n, "
           "MIN(r.date) AS first, MAX(r.date) AS last, COALESCE(MAX(r.relevance), MAX(r.importance)+1) AS relevance, "
           "SUM(EXISTS(SELECT 1 FROM surprise_consensus c WHERE c.rid=r.rid)) AS n_consensus FROM surprise_release r "
           f"WHERE r.country IN ({','.join('?' * len(cs))}) GROUP BY r.indicator")
    for r in conn.execute(sql, cs):
        row = out.setdefault(r["indicator"], {"country": r["country"], "name": r["title_pt"], "name_en": r["title_en"],
                                              "relevance": None, "series": None})
        row.update(releases=r["n"], with_survey=r["n_consensus"] or 0, first=r["first"], last=r["last"])
        if r["relevance"] is not None:
            row["relevance"] = r["relevance"]
    note = None
    if any(c not in ("BR", "US") for c in cs):
        today = date.today()
        try:
            for e in calendar(cc, today - timedelta(days=LIST_DAYS), today + timedelta(days=LIST_DAYS))["events"]:
                if e.get("kind") in surprise.KINDS and e.get("date") and e.get("country") in cs:
                    x = event_row(e)
                    if x["consensus"] or x["actual"] is not None or x["prior"] is not None:
                        row = out.setdefault(x["indicator"], {"country": x["country"], "name": x["title_pt"], "name_en": x["title_en"],
                                                              "relevance": x["relevance"], "series": None, "releases": 0,
                                                              "with_survey": 0, "first": None, "last": None})
                        row["relevance"] = max(row["relevance"] or 0, x["relevance"] or 0) or None
                        row["first"] = min(row["first"] or x["date"], x["date"])
                        row["last"] = max(row["last"] or x["date"], x["date"])
        except Exception as e:  # the official and stored indicators still answer
            if not out:
                raise
            note = re.sub(r"\s+", " ", str(e))[:240]
    rows = [[sec_of(k), v["country"], v["name"], v["name_en"], v["relevance"], v["series"], v["releases"], v["with_survey"],
             v["first"], v["last"]] for k, v in out.items() if (v["relevance"] or 0) >= floor]
    rows.sort(key=lambda r: (r[1], -(r[4] or 0), r[0]))
    return f"{ECO}:{cc}", IND_COLS, rows, {"countries": list(cs), "source": SOURCES, "calendar_error": note}


def bds(fid: str, q: dict) -> tuple[str, list, list, dict]:
    return {"ECO_RELEASES": bds_releases, "ECO_CALENDAR": bds_calendar, "ECO_INDICATORS": bds_indicators}[fid](q)


# ------------------------------------------------------------------ series metadata

_SA = re.compile(r"dessazonaliz|com ajuste sazonal|ajustad[oa]s? sazonalmente|sazonalmente ajustad|seasonally adjusted", re.I)
_NSA = re.compile(r"sem ajuste sazonal|n[aã]o dessazonaliz|not seasonally adjusted|\bnsa\b", re.I)
_FREQ = {"D": "D", "W": "W", "BW": "BW", "M": "M", "Q": "Q", "SA": "S", "S": "S", "A": "A", "Y": "A",
         "DIARIA": "D", "DAILY": "D", "SEMANAL": "W", "WEEKLY": "W", "MENSAL": "M", "MONTHLY": "M", "TRIMESTRAL": "Q",
         "QUARTERLY": "Q", "SEMESTRAL": "S", "ANUAL": "A", "ANNUAL": "A", "YEARLY": "A"}
NO_FRED_KEY = ("precisa da chave gratuita do FRED (SOURCES) / needs the free FRED key (SOURCES)")


def infer_freq(dates: list[str]) -> str | None:
    """D, W, M, Q, S or A from the median gap of the last observations (None with fewer than 3)."""
    if len(dates) < 3:
        return None
    tail = [date.fromisoformat(d) for d in dates[-13:]]
    gaps = sorted((b - a).days for a, b in zip(tail, tail[1:]))
    g = gaps[len(gaps) // 2]
    return "D" if g <= 4 else "W" if g <= 10 else "M" if g <= 31 else "Q" if g <= 92 else "S" if g <= 190 else "A"


def seasonal(label: str | None) -> str | None:
    """SA / NSA when the series name says so."""
    if _NSA.search(label or ""):
        return "NSA"
    return "SA" if _SA.search(label or "") else None


def fred_info(code: str) -> dict:
    """FRED's record of a series (title, frequency_short, seasonal_adjustment_short, last_updated…); key required."""
    from . import vintages
    from .kvcache import cached
    rec, _, _ = cached(f"xl:fred-info:{code}", 6 * 3600, lambda: (vintages._fred("series", series_id=code).get("seriess") or [{}])[0])
    return rec or {}


def fred_next_release(code: str, today: date) -> str | None:
    from . import econcal, vintages
    from .kvcache import cached
    rid, _, _ = cached(f"xl:fred-release:{code}", 7 * 86400,
                       lambda: ((vintages._fred("series/release", series_id=code).get("releases") or [{}])[0]).get("id"))
    if rid is None:
        return None
    dates, _, _ = cached(f"xl:fred-dates:{rid}", 6 * 3600, lambda: econcal._fred_dates(int(rid), today, today + timedelta(days=200)))
    return next((d for d in dates if d >= today.isoformat()), None)


def indicator_of(sid: str) -> str | None:
    """The CAL release that publishes a series (SGS:433 → BR:IPCA, FRED:CPIAUCSL → US:CPI)."""
    return next((k for k, v in official(("BR", "US")).items() if v["series"] == sid), None)


def next_release(sid: str) -> str | None:
    from . import surprise
    ind = indicator_of(sid)
    if ind:
        try:
            now = surprise.now_utc()
            nxt = next((r for r in releases(ind, ind.split(":")[0], future=True, now=now) if _parse(r["cutoff_at"]) > now), None)
        except XLError:
            nxt = None
        if nxt:
            return nxt["date"]
    if sid.startswith("FRED:") and config.FRED_API_KEY and config.MODE != "fixtures":
        return fred_next_release(sid[5:], date.today())
    return None


def series_point(sec, fid: str):
    """SERIES_* fields of a macro series (sec: xl.Sec of kind "ser")."""
    s = sec.series()
    src, code = sec.id.split(":", 1)
    fred = src == "FRED" and config.MODE != "fixtures"
    if fid == "SERIES_SOURCE":
        return s.get("source")
    if fid == "SERIES_FETCHED_AT":
        return s.get("ingested_at")
    if fid == "SERIES_FREQ":
        raw = s.get("freq")
        if not raw and fred and config.FRED_API_KEY:
            try:
                raw = fred_info(code).get("frequency_short")
            except Exception:
                raw = None
        if raw:
            return _FREQ.get(_ascii(raw).upper(), str(raw).upper())
        return infer_freq([o["date"] for o in s.get("obs") or [] if o.get("value") is not None])
    if fid == "SERIES_SA":
        if fred:
            if not config.FRED_API_KEY:
                raise XLError(f"{fid} de {sec.id} {NO_FRED_KEY}")
            return fred_info(code).get("seasonal_adjustment_short") or None
        return seasonal(s.get("label"))
    if fid == "SERIES_LAST_UPDATE":
        if fred:
            if not config.FRED_API_KEY:
                raise XLError(f"{fid} de {sec.id} {NO_FRED_KEY}")
            return (fred_info(code).get("last_updated") or "")[:10] or None
        if src == "IPEA":
            from . import ecst
            hit = next((r for r in ecst.ipea_catalog() if r["code"].upper() == code), None)
            return hit.get("updated") if hit else None
        return next((str(s[k])[:10] for k in ("updated", "last_updated", "indexed_at") if s.get(k)), None)
    if fid == "SERIES_NEXT_RELEASE":
        return next_release(sec.id)
    raise XLError(f"{fid} não disponível para {sec.id} / {fid} not available for {sec.id}")


def _ascii(s) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c)).strip()
