"""ALTD: a company's alternative data against what it reports (docs/altd.md section 7, WP5).

Routes (literal routes first, then the <sec> patterns):
  GET  /api/altd/catalog                 providers -> metrics, KPI ids, mapped entities            (PUBLIC)
  GET  /api/altd/capture/status          the daily capture job (altd_capture.status)                (NEVER)
  GET  /api/altd/<sec>                   overview: fiscal calendar, KPIs, datasets, headline nowcast (PUBLIC)
  GET  /api/altd/<sec>/kpi               reported KPI vs one signal per fiscal quarter, stats         (PUBLIC)
  GET  /api/altd/<sec>/qtd               the open quarter so far, per signal                          (PUBLIC)
  GET  /api/altd/<sec>/trend             signals over time (y/y, level, index), by brand              (PUBLIC)
  GET  /api/altd/<sec>/inflection        y/y turning points and momentum per signal                   (PUBLIC)
  POST /api/altd/capture                 run a capture pass now (+ the store-count backfill)
  POST /api/altd/<sec>/manual            a reported KPI or a consensus typed by the user
  POST /api/altd/<sec>/mapping           the user's own entity mapping (null = back to the curated one)

How a quarter is estimated (one signal, one reported KPI):
- Fiscal quarters come from altd_truth.fiscal_periods (52/53-week calendars included); each quarter's signal is the
  per-day level over its own days (altd_model.align: a flow's covered-day mean, the day-weighted mean otherwise) and
  its y/y compares it with the same fiscal quarter a year earlier (fy - 1, same fq: 364 days back in a 52/53-week
  calendar, never a calendar quarter). Both quarters need MIN_COVERAGE of their days. Rank signals are inverted.
  A quarter that either side covers only in part (data published up to some day, a late start, a gap) is compared
  like for like instead (altd_model.same_days_yoy): only its covered days whose day a year earlier is covered too,
  with the open quarter's lag, so the estimate does not jump when a quarter closes before its data is complete.
- sm_modeled is composed per quarter from its aligned parts: (1 + store-count y/y) x (1 + category-spend y/y) - 1
  (category only when the entity maps no store chain), never by averaging monthly growth.
- For a level KPI (revenue) the estimate is put on the reported basis: x (days / days a year earlier), so the extra
  week of a quarter one week longer (53-week year) this year or a year earlier shows (flag weeks53; days_differ for a
  leap day or another calendar). Every signal's quarter y/y is per day (flows, stocks, indexes, ranks and sm_modeled
  alike); only an already published growth is not scaled. Growth KPIs (comps) stay per day.
- The open quarter's raw estimate is the signal's quarter-to-date y/y as of today (altd_model.qtd: the same days a
  year earlier, 364 days back for daily / weekly data, the calendar year for monthly data and for explicit periods
  that span calendar months, including a trailing month-to-date point).
- Monthly and quarterly y/y of a finer flow (dataset cards, trend, inflection): a month or quarter that it, or the
  same period a year earlier, covers only in part (90 % of its days are enough to show it) is compared like for like
  too, its covered days against the same days a year earlier, so data published up to the 28th is not set against a
  whole month.
- A native monthly feed metric compares a trailing partial month with the matching calendar dates a year earlier,
  using the feed's exact period values. Each of the two date ranges needs 90 % coverage.
- estimate_adj = altd_model.adjust(reported, raw, method)["adj"]: strictly out of sample (each quarter uses only the
  pairs before it). Consensus y/y = consensus / reported a year earlier - 1 for revenue; a KPI consensus (manual) is
  already y/y.

Privacy (docs/altd.md section 10): inside a model call without the personal opt-in (ai_exposure.history_free) the
answers use only the curated mapping, leave out manual KPI / consensus rows and the licensed feeds (SMF is
PERSONAL), and never start the store backfill; redact_public is the REDACT backstop (an answer built from the
user's own mapping becomes a stub; any other loses its manual rows and every value an imported feed gave). An
answer is marked synthetic, and its "sources" name a series, only when it shows that series (_Ctx.shown), not when
the series was only built to check availability or rank candidates; the synthetic DEMO feed is the default metric
or the headline only when no other series qualifies.
Everything else follows the worker's conventions: ValueError = bad input, LookupError = unknown security / no data;
a failing dataset becomes a status ("error", "no_mapping", ...) with its reason while the rest is served."""

from __future__ import annotations

import bisect
import hashlib
import json
import sqlite3
import statistics
import threading
import time
import urllib.parse
from calendar import monthrange
from datetime import date, timedelta

from . import altd_entities as ents
from . import altd_model as am
from . import config
from .net import SourceError, now_iso

MEMO_TTL = 120.0          # seconds a built series is reused across requests (overview -> kpi -> trend)
MEMO_ERR_TTL = 60.0       # seconds a failed series build is remembered
MEMO_MAX = 400
MIN_COVERAGE = 0.5        # share of a quarter's days (and of the year-earlier quarter's) a signal must cover
MATCH_DAYS = 10           # reported / consensus period end -> fiscal quarter end
YEARS_DEFAULT, YEARS_MAX = 5, 10
SPARK = 24                # monthly y/y points in a dataset's sparkline
CAPTURING_DAYS = 365      # a series with less history than this (or a backfill still running) is "capturing"
STALE_AFTER = {"D": 10, "W": 24, "M": 80, "Q": 170, "P": 120}  # days after the last point before "stale"
TREND_MAX = 16            # metrics in one trend request
CONS_SANE = (-0.9, 3.0)   # a revenue consensus y/y outside this range is a unit mismatch, not an estimate
INFL_YEARS = 5
INFL_BACK = {"W": (13, 26), "M": (3, 6), "Q": (1, 2)}  # Inflection "~3 / ~6 months ago": points back, by row freq
INFL_BACK_DAYS = (91, 182)  # ... and for a daily row: the last point at or before these days back
INFL_SMOOTH = {"D": 4, "W": 4, "M": 3, "Q": 3}  # Inflection trailing smooth: points, by the row's own freq
FLOW_COVERAGE = 0.9       # coverage for resampled flows and like-for-like monthly feed comparisons
GT_MAX_TERMS = 5

_ORDER = {"D": 0, "W": 1, "M": 2, "Q": 3}
_memo: dict = {}
_memo_lock = threading.Lock()


def _n(pt: str, en: str) -> dict:
    return {"pt": pt, "en": en}


NOTE_ESTIMATE = _n("Estimativa ajustada fora da amostra: cada trimestre usa só os trimestres divulgados antes dele "
                   "(viés médio ou regressão, altd_model.adjust); a diferença é estimativa − reportado.",
                   "Out-of-sample adjusted estimate: each quarter uses only the quarters reported before it (mean "
                   "bias or regression, altd_model.adjust); the difference is estimate − reported.")
NOTE_MODELED = _n("Observed Sales (modelado) = (1 + crescimento a/a da contagem de lojas) × (1 + crescimento a/a do "
                  "gasto da categoria) − 1, composto por trimestre fiscal; não são dados de cartão da empresa.",
                  "Observed Sales (modeled) = (1 + store-count y/y) × (1 + category-spend y/y) − 1, composed per "
                  "fiscal quarter; not the company's own card data.")
NOTE_CATEGORY_ONLY = _n("Sem rede de lojas mapeada: Observed Sales (modelado) = só o gasto da categoria.",
                        "No store chain mapped: Observed Sales (modeled) = category spend only.")
NOTE_STORE_ONLY = _n("Sem painel de categoria: Observed Sales (modelado) = só a contagem de lojas.",
                     "No category panel: Observed Sales (modeled) = store count only.")
NOTE_STORE_FAILED = _n("Contagem de lojas indisponível agora: Observed Sales (modelado) usa só o gasto da categoria.",
                       "Store count unavailable right now: Observed Sales (modeled) uses category spend only.")
NOTE_STORE_SHORT = _n("Contagem de lojas ainda sem um ano de histórico (captura ou preenchimento em andamento): "
                      "Observed Sales (modelado) usa só o gasto da categoria por enquanto.",
                      "Store count without a year of history yet (capture or backfill under way): Observed Sales "
                      "(modeled) uses category spend only for now.")
NOTE_REPORTED_BASIS = _n("Receita: o sinal é comparado por dia e a estimativa vai para a base reportada (× dias do "
                         "trimestre / dias um ano antes), então um trimestre com uma semana a mais (ano de 53 semanas) "
                         "neste ano ou um ano antes mostra essa semana.",
                         "Revenue: the signal is compared per day and the estimate is put on the reported basis "
                         "(× quarter days / days a year earlier), so a quarter one week longer (53-week year) this "
                         "year or a year earlier shows that week.")
NOTE_PUBLIC = _n("Consulta da IA sem dados pessoais: só o mapeamento padrão, sem valores digitados pelo usuário nem "
                 "feeds licenciados.",
                 "Assistant query without personal data: curated mapping only, no values typed by the user and no "
                 "licensed feeds.")
NOTE_GT_TERMS = _n(f"Google Trends: uma consulta por região, com no máximo {GT_MAX_TERMS} termos; os demais "
                   "ficaram de fora.",
                   f"Google Trends: one request per region, with at most {GT_MAX_TERMS} terms; the others were left "
                   "out.")
NOTE_RULE_CURATED = _n("Calendário fiscal pela regra do mapeamento (a regra inferida das datas era aproximada).",
                       "Fiscal calendar from the mapping's rule (the rule inferred from the dates was approximate).")
NOTE_NEXT = _n("Próxima divulgação estimada pela mediana dos atrasos recentes entre fim do trimestre e divulgação "
               "(não confirmada).",
               "Next report estimated from the median of recent delays between quarter end and report (not "
               "confirmed).")
NOTE_CUSTOM = _n("Resposta montada com o mapeamento próprio do usuário para esta empresa (dado pessoal): só aparece "
                 "com os dados pessoais ativados em ASK → Ajustes.",
                 "Answer built from the user's own mapping of this company (personal data): shown only with personal "
                 "data turned on in ASK → Settings.")

FLAGS = {
    "low_coverage": _n("sinal cobre menos da metade do trimestre (ou do mesmo trimestre um ano antes)",
                       "signal covers less than half of the quarter (or of the same quarter a year earlier)"),
    "no_base": _n("sem o mesmo trimestre um ano antes", "no same quarter a year earlier"),
    "weeks53": _n("trimestre com uma semana a mais (ano de 53 semanas) neste ano ou um ano antes",
                  "quarter one week longer (53-week year) this year or a year earlier"),
    "days_differ": _n("trimestre com outro número de dias que um ano antes (dia bissexto ou calendário)",
                      "quarter has another number of days than a year earlier (leap day or calendar)"),
    "derived_q4": _n("4º trimestre derivado (ano − 9 meses)", "Q4 derived (year − 9 months)"),
    "not_reported": _n("trimestre encerrado, ainda não divulgado", "quarter ended, not reported yet"),
    "partial": _n("trimestre em andamento: estimativa até a data", "quarter in progress: estimate to date"),
    "manual": _n("valor digitado pelo usuário", "value typed by the user"),
}


def _flag(fid: str) -> dict:
    return {"id": fid, **FLAGS[fid]}


class _Unavailable(Exception):
    """A metric this security cannot have now: status no_mapping | error, with a bilingual reason."""

    def __init__(self, status: str, pt: str, en: str):
        super().__init__(f"{pt} / {en}")
        self.status, self.pt, self.en = status, pt, en

    @property
    def reason(self) -> list:
        return [self.pt, self.en]


def _split(msg) -> tuple[str, str]:
    s = str(msg or "").strip() or "erro / error"
    if " / " in s:
        pt, en = s.split(" / ", 1)
        return pt, en
    return s, s


def _fail(e: Exception) -> _Unavailable:
    if isinstance(e, _Unavailable):
        return e
    pt, en = _split(e)
    return _Unavailable("error", pt, en)


# ------------------------------------------------------------------ small helpers

def _truth():
    from . import altd_truth  # lazy: SEC / CVM-backed
    return altd_truth


def _today() -> date:
    return _truth()._today()  # one clock with altd_truth (patched in its tests)


def _history_free() -> bool:
    from . import ai_exposure  # lazy: large module
    return ai_exposure.history_free()


def _feed_generation():
    """The imported feeds' state, (smfeeds.generation(), panel file): it changes whenever a feed is created, finished
    or deleted (the DEMO rebuild included). None when the feed store cannot be read (its series then fail on their
    own)."""
    try:
        from . import smfeeds  # lazy: the feeds' own SQLite file (WP6)
        return smfeeds.generation(), str(smfeeds.db_path())
    except Exception:  # noqa: BLE001 — no feed module or state dir: never a reason to fail the other datasets
        return None


def _d(s) -> date:
    return date.fromisoformat(str(s)[:10])


def _r(x, nd: int = 6):
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if v == v and abs(v) != float("inf") else None


def _g(now, then, kind: str):
    """Growth now / then - 1 (inverted for ranks); None unless both are > 0."""
    if now is None or then is None or now <= 0 or then <= 0:
        return None
    return then / now - 1 if kind == "rank" else now / then - 1


def _int(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    raw = q.get(key)
    if raw in (None, ""):
        return default
    try:
        v = int(str(raw).strip())
    except ValueError:
        raise ValueError(f"{key}: inteiro de {lo} a {hi} / {key}: an integer from {lo} to {hi}") from None
    if not lo <= v <= hi:
        raise ValueError(f"{key}: de {lo} a {hi} / {key}: from {lo} to {hi}")
    return v


def _bool(q: dict, key: str, default: bool) -> bool:
    raw = q.get(key)
    if raw in (None, ""):
        return default
    s = str(raw).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{key}: 1 | 0")


def _iso_param(q: dict, key: str) -> str | None:
    raw = str(q.get(key) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        raise ValueError(f"{key}: data AAAA-MM-DD / {key}: a YYYY-MM-DD date") from None


def _memo_get(key, build, ttl: float = MEMO_TTL):
    now = time.monotonic()
    with _memo_lock:
        hit = _memo.get(key)
    if hit is not None:
        at, ok, val = hit
        if now - at < (ttl if ok else MEMO_ERR_TTL):
            if ok:
                return val
            raise _Unavailable(val[0], val[1], val[2])
    try:
        val = build()
    except (_Unavailable, LookupError, ValueError, SourceError) as e:
        u = _fail(e)
        with _memo_lock:
            _memo[key] = (time.monotonic(), False, (u.status, u.pt, u.en))
        raise u from None
    with _memo_lock:
        if len(_memo) >= MEMO_MAX:
            for k in sorted(_memo, key=lambda k: _memo[k][0])[:MEMO_MAX // 4]:
                _memo.pop(k, None)
        _memo[key] = (time.monotonic(), True, val)
    return val


def clear_cache() -> None:
    """Forget the built series (after a mapping or a manual value changes; tests)."""
    with _memo_lock:
        _memo.clear()


def _sum_points(lists: list[list]) -> list[list]:
    """Sum of several [[date, value]] series on the dates all of them have (a missing value gives None)."""
    lists = [lst for lst in lists if lst]
    if not lists:
        return []
    if len(lists) == 1:
        return [[p[0], p[1]] for p in lists[0]]
    maps = [{p[0]: p[1] for p in lst} for lst in lists]
    out = []
    for d in sorted(set(maps[0]).intersection(*maps[1:])):
        vs = [m[d] for m in maps]
        out.append([d, None if any(v is None for v in vs) else float(sum(vs))])
    return out


def _calendar_lag(start: str) -> int:
    d = _d(start)
    try:
        prev = d.replace(year=d.year - 1)
    except ValueError:  # 29 Feb
        prev = d.replace(year=d.year - 1, day=28)
    return (d - prev).days


def _month_aligned(points) -> bool:
    """Whether explicit periods span whole calendar months, with a possible trailing month-to-date point."""
    if not points:
        return False
    for i, p in enumerate(points):
        try:
            a, b = _d(p[2]), _d(p[0])
        except (IndexError, TypeError, ValueError):
            return False
        if a.day != 1 or b < a:
            return False
        trailing_mtd = i == len(points) - 1 and (a.year, a.month) == (b.year, b.month)
        if not trailing_mtd and b.day != monthrange(b.year, b.month)[1]:
            return False
    return True


def _same_days_lag(s: dict, period: dict) -> int:
    """Days back to "the same days a year earlier" of a period (an open quarter, a quarter, month or quarter covered
    only in part): 364 for daily, weekly and other explicit-period data (weekdays line up), the calendar year for
    monthly and quarterly points and for month-aligned explicit periods (months line up: 364 days would bring
    a day of the next month into the base)."""
    if s["freq"] in ("D", "W") or (s["freq"] == "P" and not _month_aligned(s["points"])):
        return 364
    return _calendar_lag(period["start"])


def _match(rows: list[dict], periods: list[dict], key: str = "period_end") -> dict:
    """{period end: row}: each row goes to the fiscal quarter whose end is nearest, within MATCH_DAYS."""
    ends = [_d(p["end"]) for p in periods if p and p.get("end")]
    out: dict = {}
    for r in rows or []:
        try:
            d = _d(r[key])
        except (KeyError, TypeError, ValueError):
            continue
        best = min(ends, key=lambda e: abs((e - d).days), default=None)
        if best is not None and abs((best - d).days) <= MATCH_DAYS:
            out[best.isoformat()] = r
    return out


def _monthly(s: dict) -> list[list]:
    """The series as monthly points (flows summed over >= 90 % covered months, other kinds averaged over >= 50 %)."""
    f, k, pts = s["freq"], s["kind"], s["points"]
    if f == "M":
        return [[p[0], p[1]] for p in pts]
    if f == "Q" or not pts:
        return []
    return am.resample(pts, f, k, "M", min_coverage=FLOW_COVERAGE if k == "flow" else 0.5)


def _period_bounds(end: str, f: str, back: int = 0) -> tuple[str, str]:
    """(first day, last day) of the calendar month (f "M") or quarter (f "Q") that contains end, `back` years
    earlier."""
    d = _d(end)
    m0 = d.month if f == "M" else 3 * ((d.month - 1) // 3) + 1
    a = date(d.year - back, m0, 1)
    n = 1 if f == "M" else 3
    b = date(a.year + (m0 + n - 1) // 12, (m0 + n - 1) % 12 + 1, 1) - timedelta(days=1)
    return a.isoformat(), b.isoformat()


def _like_for_like(s: dict, pts: list, yo: list, f: str) -> list[list]:
    """yo (the y/y of a flow resampled to months or quarters, row by row with pts) with each period that it, or the
    same period a year earlier, covers only in part compared like for like, as the KPI path compares a partly covered
    quarter: its covered days against the same days a year earlier (altd_model.same_days_yoy, the series'
    _same_days_lag), None when fewer than FLOW_COVERAGE of the period's days count. Data published up to the 28th
    is then not set against a whole month a year earlier."""
    if not pts:
        return yo
    cur = [_period_bounds(p[0], f) for p in pts]
    prev = [_period_bounds(p[0], f, 1) for p in pts]
    cov = [r["coverage"] for r in am.align(s["points"], s["freq"], s["kind"],
                                            [{"start": a, "end": b} for a, b in cur + prev])]
    n, out = len(pts), []
    for i, row in enumerate(yo):
        if (cov[i] >= 1 and cov[n + i] >= 1) or not cov[n + i]:
            out.append(row)  # both periods whole (the plain ratio), or nothing a year earlier (no y/y either way)
            continue
        a, b = cur[i]
        same = am.same_days_yoy(s["points"], s["freq"], s["kind"], a, b, _same_days_lag(s, {"start": a}))
        out.append([row[0], same["yoy"] if same["coverage"] >= FLOW_COVERAGE - 1e-9 else None])
    return out


def _partial_feed_month_yoy(s: dict, start: str, end: str) -> float | None:
    """Compare exact monthly feed values over the same dates in both years."""
    if _history_free():
        return None
    gen = s.get("feed_gen")
    if gen is not None and gen != _feed_generation():
        return None
    from . import secondmeasure  # lazy: the feeds' own SQLite file
    prev_start, prev_end = _period_bounds(end, "M", 1)
    prev_end = min(prev_end, prev_start[:8] + end[8:])
    try:
        now, prior = secondmeasure.metric_by_periods(
            s["feed_sec"], s["metric"], [{"start": start, "end": end}, {"start": prev_start, "end": prev_end}])
    except (LookupError, sqlite3.Error):  # the feed may have changed or become unreadable since building the line
        return None
    if gen is not None and gen != _feed_generation():
        return None
    if min(now["coverage"], prior["coverage"]) < FLOW_COVERAGE:
        return None
    return _g(now["value"], prior["value"], s["kind"])


def _point_yoy(s: dict, pts: list, freq: str) -> list[list]:
    if s["kind"] == "growth":
        return pts
    yo = am.yoy_points(pts, freq, s["kind"], window_days=7)
    if s["kind"] == "flow" and freq in ("M", "Q") and freq != s["freq"]:
        return _like_for_like(s, pts, yo, freq)
    if freq == s["freq"] == "M" and s.get("feed_sec") and yo:
        feed_end = str((s.get("feed") or {}).get("last") or "")[:10]
        end = yo[-1][0]
        if end == feed_end:
            start, month_end = _period_bounds(end, "M")
            if end < month_end:
                yo[-1][1] = _partial_feed_month_yoy(s, start, end)
    return yo


def _monthly_yoy(s: dict) -> list[list]:
    return _point_yoy(s, _monthly(s), "M")


def _last_value(points) -> tuple[str | None, float | None]:
    for p in reversed(points or []):
        if p[1] is not None:
            return p[0], p[1]
    return None, None


# ------------------------------------------------------------------ the request context

class _Ctx:
    """One request: the security, its entity (curated only inside a history-free model call), and per-request caches
    of the fiscal calendar, reported KPIs, consensus, series and quarter values."""

    def __init__(self, raw_sec):
        s = urllib.parse.unquote(str(raw_sec or ""))
        self.sec = ents.norm_sec(s)
        if not ents.is_supported(self.sec):
            raise LookupError(f"{self.sec}: ALTD cobre ações dos EUA (.US) e da B3 / "
                              "ALTD covers US (.US) and B3 shares")
        self.public = _history_free()
        self.fixture = config.MODE == "fixtures"
        self.today = _today()
        ent = ents.get(self.sec, curated_only=self.public)
        self.mapped = ent is not None
        if ent is None:
            country = "US" if self.sec.endswith(".US") else "BR"
            ent = {"sec": self.sec, "country": country, "currency": "USD" if country == "US" else "BRL",
                   "custom": False}
        self.ent = ent
        self.custom = bool(ent.get("custom"))
        self.fp = hashlib.sha1(json.dumps(ent, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        self.notes: list = [NOTE_PUBLIC] if self.public else []
        self.sources: dict = {}
        self.synthetic = False
        self._c: dict = {}

    # -- notes and provenance
    def note(self, n) -> None:
        if n and n not in self.notes:
            self.notes.append(n)

    def source(self, s) -> None:
        if isinstance(s, dict) and s.get("id"):
            self.sources.setdefault(str(s["id"]), {k: v for k, v in s.items() if v is not None})

    def sources_list(self) -> list:
        return list(self.sources.values())

    # -- fiscal calendar, KPIs, consensus
    def fiscal(self, years: int = 6) -> dict:
        key = ("fiscal", years)
        if key not in self._c:
            T = _truth()
            fp = T.fiscal_periods(self.sec, years)
            rule = self.ent.get("fiscal")
            if (fp.get("rule") or {}).get("type") == "approx" and isinstance(rule, dict) \
                    and rule.get("type") not in (None, "approx"):
                try:
                    fp = T.fiscal_periods(self.sec, years, rule=rule)
                    fp["notes"] = list(fp.get("notes") or []) + [NOTE_RULE_CURATED]
                except (ValueError, LookupError):
                    pass
            for s in fp.get("sources") or []:
                self.source(s)
            self._c[key] = fp
        return self._c[key]

    def kpi_options(self) -> list[dict]:
        if "kpis" not in self._c:
            lst = [dict(k) for k in _truth().kpis_for(self.sec)]
            if self.public:
                lst = [k for k in lst if k.get("source") != "manual"]
            for k in lst:
                if k.get("source") == "manual":
                    k["manual"] = True
            order = [str(x) for x in self.ent.get("kpis") or []]
            rank = {k: i for i, k in enumerate(order)}
            lst.sort(key=lambda k: rank.get(k["id"], len(order)))
            self._c["kpis"] = lst
        return self._c["kpis"]

    def reported(self, kpi: str, years: int = 6, shown: bool = True) -> dict:
        """The reported KPI (manual rows left out inside a history-free call); its sources join the answer's unless
        shown=False (a KPI only looked at to pick the primary one)."""
        key = ("rep", kpi, years)
        if key not in self._c:
            r = _truth().reported(self.sec, kpi, years)
            rows = [dict(x) for x in r["rows"]]
            if self.public and any(x.get("manual") for x in rows):
                rows = [x for x in rows if not x.get("manual")]
                if r["kpi"]["kind"] != "growth":
                    by = {x.get("label"): x for x in rows}
                    for x in rows:
                        try:
                            fy, fq = str(x.get("label")).split(" Q")
                            prior = by.get(f"{int(fy) - 1} Q{fq}")
                        except ValueError:
                            prior = None
                        x["yoy"] = _g(x.get("value"), prior.get("value"), "level") if prior else None
            self._c[key] = {"kpi": r["kpi"], "rows": rows, "notes": list(r.get("notes") or []),
                            "sources": list(r.get("sources") or [])}
        hit = self._c[key]
        if shown:
            for s in hit["sources"]:
                self.source(s)
        return hit

    def consensus(self, kpi: str) -> dict:
        key = ("cons", kpi)
        if key not in self._c:
            try:
                r = _truth().consensus(self.sec, kpi)
            except (LookupError, ValueError, SourceError) as e:
                self.note(_n(f"Consenso indisponível: {_split(e)[0]}", f"Consensus unavailable: {_split(e)[1]}"))
                r = {"rows": [], "vendor": None, "notes": [], "sources": []}
            rows = [dict(x) for x in r["rows"]]
            if self.public:
                rows = [x for x in rows if not x.get("manual")]
                if not self.mapped and not self.fixture:
                    rows = []  # captured only for the capture universe: here it would show a ticker the user added
            for s in r.get("sources") or []:
                self.source(s)
            for n in r.get("notes") or []:
                self.note(n)
            self._c[key] = {"rows": rows, "vendor": r.get("vendor")}
        return self._c[key]

    # -- series
    def series(self, metric: str, brand_id: str | None = None) -> dict:
        """A built series (memoised across requests). Building one marks nothing: see shown()."""
        key = ("series", metric, brand_id)
        hit = self._c.get(key)
        if isinstance(hit, _Unavailable):
            raise hit
        if hit is None:
            # a feed series is also keyed by the feeds' state: an import, a deletion or a DEMO rebuild is seen at once
            gen = _feed_generation() if metric.startswith("feed_") and not self.public else None
            try:
                hit = _memo_get(("series", self.sec, self.fp, self.fixture, self.public, metric, brand_id,
                                 self.today.isoformat(), gen), lambda: _build(self, metric, brand_id))
            except _Unavailable as e:
                self._c[key] = e
                raise
            self._c[key] = hit
        return hit

    def shown(self, metric: str, brand_id: str | None = None) -> dict:
        """series() for a series the answer shows: its provenance joins "sources" (sm_modeled's also names the store
        count and the category panel it is built from) and a synthetic one (the DEMO feed) marks the answer
        synthetic. Series built only to check availability or to rank candidates (the metric options, the best
        fit) stay out of both, so the SYNTHETIC banner and the sources describe what is on screen."""
        s = self.series(metric, brand_id)
        src = s.get("source")
        if isinstance(src, dict):
            self.source(src)
        if s.get("synthetic"):
            self.synthetic = True
        parts = s.get("parts") or {}
        used = ([("store_count", brand_id)] if parts.get("store") else []) + \
            ([("sm_category", None)] if parts.get("category") else [])
        for part, b in used:
            try:
                self.shown(part, b)
            except _Unavailable:  # rebuilt after its memo expired and failed now: the modeled line still shows
                pass
        return s

    def available(self, metric: str, brand_id: str | None = None) -> tuple[bool, list | None, str]:
        """(usable, reason [pt, en] | None, status): a mapped series without any value yet is not usable."""
        try:
            s = self.series(metric, brand_id)
        except _Unavailable as e:
            return False, e.reason, e.status
        if not s["last"]:
            return False, list(NO_DATA), "capturing"
        return True, None, "ok"

    def metric_ids(self) -> list[str]:
        """The catalogue's metrics this security is shown with: every non-feed metric, and the feed metrics an
        imported feed gives for it (none inside a history-free model call: the feeds are the user's data)."""
        if "metric_ids" not in self._c:
            feeds: list = []
            if not self.public:
                try:
                    from . import secondmeasure  # lazy: the feeds' own SQLite file
                    feeds = secondmeasure.feed_metrics_for(self.sec)
                except Exception:  # noqa: BLE001 — a feed store problem must not hide the other datasets
                    feeds = []
            self._c["metric_ids"] = [m for m in ents.METRICS if not m.startswith("feed_") or m in feeds]
        return self._c["metric_ids"]

    # -- quarter values
    def qyoy(self, metric: str, periods: list[dict], brand_id: str | None = None) -> list[dict]:
        """Per period: {"value": y/y on a per-day basis vs the same fiscal quarter a year earlier (like for like over
        the days both years cover when either quarter is covered only in part), "coverage", "days", "base_days",
        "flags"}; periods = fiscal quarters (all of the model window, oldest first)."""
        key = ("qyoy", metric, brand_id, tuple(p["end"] for p in periods))
        if key in self._c:
            return self._c[key]
        if metric == "sm_modeled":
            s = self.series(metric, brand_id)
            mode = s["parts"]["mode"]
            st = self.qyoy("store_count", periods, brand_id) if mode in ("both", "store") else None
            ca = self.qyoy("sm_category", periods) if mode in ("both", "category") else None
            out = []
            for i in range(len(periods)):
                comps = [x[i] for x in (st, ca) if x is not None]
                vals = [c["value"] for c in comps]
                row = {"value": am.chain_growth(vals) if vals and all(v is not None for v in vals) else None,
                       "coverage": min((c["coverage"] or 0.0) for c in comps) if comps else 0.0,
                       "days": comps[0]["days"] if comps else None,
                       "base_days": comps[0]["base_days"] if comps else None,
                       "flags": sorted({f for c in comps for f in c["flags"]})}
                out.append(row)
            self._c[key] = out
            return out
        s = self.series(metric, brand_id)
        lv = self.qlevels(metric, periods, brand_id)
        idx = {(p.get("fy"), p.get("fq")): i for i, p in enumerate(periods)}
        out = []
        for i, p in enumerate(periods):
            j = idx.get(((p.get("fy") or 0) - 1, p.get("fq")))
            row = {"value": None, "coverage": lv[i]["coverage"], "days": p.get("days"),
                   "base_days": periods[j].get("days") if j is not None else None, "flags": []}
            if j is None:
                row["flags"].append("no_base")
            else:
                cov = min(lv[i]["coverage"] or 0.0, lv[j]["coverage"] or 0.0)
                same = None
                if cov < 1 and lv[i]["coverage"] and s["kind"] != "growth":
                    # covered only in part (data published up to some day, a late start, a gap): the per-day means
                    # of the two quarters would cover different days (a missing December against a covered one),
                    # so compare the covered days with the same days a year earlier, as the open quarter does
                    same = am.same_days_yoy(s["points"], s["freq"], s["kind"], p["start"], p["end"],
                                            _same_days_lag(s, p))
                    cov = same["coverage"]
                row["coverage"] = cov
                if cov < MIN_COVERAGE:
                    if lv[i]["coverage"]:
                        row["flags"].append("low_coverage")
                elif s["kind"] == "growth":
                    row["value"] = lv[i]["value"]
                elif same is not None:
                    row["value"] = same["yoy"]
                else:
                    row["value"] = _g(lv[i]["value"], lv[j]["value"], s["kind"])
            out.append(row)
        self._c[key] = out
        return out

    def qlevels(self, metric: str, periods: list[dict], brand_id: str | None = None) -> list[dict]:
        """Per period: {"value": per-day level (a flow's mean over its covered days; the mean otherwise), "coverage",
        "through"}."""
        s = self.series(metric, brand_id)
        if metric.startswith("feed_"):
            from . import secondmeasure
            fg = s.get("feed_gen")
            if fg is not None and fg != _feed_generation():  # the quarters would come from another feed than the line
                raise _Unavailable("error", *FEED_CHANGED)
            try:
                rows = secondmeasure.metric_by_periods(self.sec, metric, periods)
            except LookupError:  # the feed went away after the series was built
                raise _Unavailable("no_mapping", *NO_FEED) from None
        else:
            rows = am.align(s["points"], s["freq"], s["kind"], periods)
        out = []
        for p, r in zip(periods, rows):
            v, cov = r.get("value"), float(r.get("coverage") or 0.0)
            if v is not None and s["kind"] == "flow":
                days = (_d(p["end"]) - _d(p["start"])).days + 1
                covered = cov * days
                v = v / covered if covered > 0 else None
            out.append({"value": v, "coverage": cov, "through": r.get("through")})
        return out

    def qtd(self, metric: str, period: dict, brand_id: str | None = None) -> dict:
        """The open quarter to date: {"qtd_yoy", "coverage", "through", "cumulative": {"dates", "yoy"}}."""
        key = ("qtd", metric, brand_id, period["end"])
        if key in self._c:
            return self._c[key]
        asof = min(self.today, _d(period["end"])).isoformat()
        if metric == "sm_modeled":
            s = self.series(metric, brand_id)
            mode = s["parts"]["mode"]
            comps = []
            if mode in ("both", "store"):
                comps.append(self.qtd("store_count", period, brand_id))
            if mode in ("both", "category"):
                comps.append(self.qtd("sm_category", period))
            vals = [c["qtd_yoy"] for c in comps]
            cums = [dict(zip(c["cumulative"]["dates"], c["cumulative"]["yoy"])) for c in comps]
            dates = sorted(set(cums[0]).intersection(*cums[1:])) if cums else []
            ys = []
            for d in dates:
                parts = [c[d] for c in cums]
                ys.append(am.chain_growth(parts) if all(x is not None for x in parts) else None)
            thr = [c["through"] for c in comps]
            out = {"qtd_yoy": am.chain_growth(vals) if vals and all(v is not None for v in vals) else None,
                   "coverage": min((c["coverage"] or 0.0) for c in comps) if comps else 0.0,
                   "through": min(thr) if thr and all(thr) else None,
                   "cumulative": {"dates": dates, "yoy": ys}}
            self._c[key] = out
            return out
        s = self.series(metric, brand_id)
        r = am.qtd(s["points"], s["freq"], s["kind"], period["start"], period["end"], asof,
                   lag_days=_same_days_lag(s, period))
        out = {"qtd_yoy": r["qtd_yoy"], "coverage": r["coverage"], "through": r["through"],
               "cumulative": r["cumulative"]}
        self._c[key] = out
        return out


# ------------------------------------------------------------------ series builders

def _series_out(metric: str, freq: str, kind: str, points: list, unit: str, source: dict, **extra) -> dict:
    pts = [[p[0], p[1]] + ([p[2]] if freq == "P" and len(p) > 2 else []) for p in points or []]
    first = next((p[0] for p in pts if p[1] is not None), None)
    last, _ = _last_value(pts)
    out = {"metric": metric, "freq": freq, "kind": kind, "points": pts, "unit": unit, "source": source,
           "first": first, "last": last, "notes": [], "flags": [], "fixture": False, "synthetic": False,
           "stale": False, "captured": False, "backfill": None, "parts": None}
    out.update(extra)
    return out


def _mapping_of(ctx: _Ctx, brand_id: str | None) -> dict:
    if brand_id is None:
        return ctx.ent
    b = ents.brand(ctx.ent, brand_id)
    if b is None:
        raise _Unavailable("no_mapping", f"marca desconhecida: {brand_id}", f"unknown brand: {brand_id}")
    return b


def _parts(ctx: _Ctx, key: str, brand_id: str | None) -> list[dict]:
    m = _mapping_of(ctx, brand_id)
    return ents.parts(m, key) if brand_id is None else ([m] if ents.has_key(m, key) else [])


NO_DATA = ("sem dados ainda: o histórico começa na primeira captura",
           "no data yet: history starts at the first capture")
NO_FEED = ("nenhum feed importado mapeia este ticker", "no imported feed maps this ticker")
PUBLIC_FEED_REASON = ("feed licenciado: dado pessoal (ative os dados pessoais em ASK → Ajustes)",
                      "licensed feed: personal data (turn personal data on in ASK → Settings)")
FEED_CHANGED = ("os feeds importados mudaram durante esta consulta: abra de novo",
                "the imported feeds changed during this request: open it again")
NO_MAP = {
    "atp": ("nenhuma rede de lojas (spider do All the Places) mapeada",
            "no store chain (All the Places spider) mapped"),
    "wiki": ("nenhum artigo da Wikipedia mapeado", "no Wikipedia article mapped"),
    "trends": ("nenhum termo do Google Trends mapeado", "no Google Trends term mapped"),
    "domains": ("nenhum domínio mapeado", "no domain mapped"),
    "apps.ios": ("nenhum app iOS mapeado", "no iOS app mapped"),
    "apps.android": ("nenhum app Android mapeado", "no Android app mapped"),
}


def _build(ctx: _Ctx, metric: str, brand_id: str | None) -> dict:
    meta = ents.METRICS.get(metric)
    if meta is None:
        raise ValueError(f"métrica desconhecida: {metric} / unknown metric: {metric}")
    if brand_id is not None and not meta["brand"]:
        raise _Unavailable("no_mapping", "sem série por marca para esta métrica", "no per-brand series for this metric")
    if metric == "sm_modeled":
        return _build_modeled(ctx, brand_id)
    if metric == "sm_category":
        return _build_category(ctx)
    if metric.startswith("feed_"):
        return _build_feed(ctx, metric)
    key = meta["key"]
    ps = _parts(ctx, key, brand_id)
    if not ps:
        raise _Unavailable("no_mapping", *NO_MAP[key])
    if metric == "store_count":
        return _build_stores(ctx, ps)
    if metric == "wiki_views":
        return _build_wiki(ctx, ps)
    if metric == "gtrends":
        return _build_gtrends(ctx, ps, brand_id)
    if metric == "web_rank":
        return _build_web_rank(ps)
    return _build_app(ctx, metric, ps)


def _build_category(ctx: _Ctx) -> dict:
    from . import spend  # lazy: the category panels (WP3)
    ids = ctx.ent["spend"] if isinstance(ctx.ent.get("spend"), list) else spend.for_ticker(ctx.sec)
    reg = spend.panels()
    cands = [i for i in ids if i in reg and reg[i].get("measure") == "yoy"
             and reg[i].get("kind") in ("flow", "level", "index", "stock")]
    if not cands:
        raise _Unavailable("no_mapping", "nenhum painel de gasto da categoria para este ticker",
                           "no category spending panel for this ticker")
    errors = []
    for k, pid in enumerate(cands[:3]):
        try:
            s = spend.series(pid, years=12)
        except (LookupError, ValueError, SourceError) as e:
            errors.append(e)
            continue
        if not s.get("points"):
            continue
        notes = list(s.get("notes") or [])
        if k:
            notes.insert(0, _n(f"Painel principal indisponível: usando {pid}.",
                               f"Primary panel unavailable: using {pid}."))
        label = s.get("label") or [pid, pid]
        return _series_out("sm_category", s["freq"], s["kind"], s["points"], s.get("unit") or "panel",
                           {"id": f"spend:{pid}", "label": f"{s.get('source') or 'spend'} · {pid}",
                            "url": s.get("url"), "fetched_at": s.get("fetched_at"), "stale": bool(s.get("stale"))},
                           notes=notes, fixture=bool(s.get("fixture")), stale=bool(s.get("stale")),
                           panel={"id": pid, "label": label, "basis": s.get("basis")},
                           nowcast_from=s.get("nowcast_from"))
    if errors:
        raise _fail(errors[0])
    raise _Unavailable("error", "painéis de categoria sem dados", "category panels without data")


def _build_stores(ctx: _Ctx, ps: list[dict]) -> dict:
    from . import altd_capture  # lazy: capture tables (WP4)
    spiders: list[dict] = []
    for p in ps:
        for s in p.get("atp") or []:
            spec = {"spider": s.get("spider") if isinstance(s, dict) else s}
            if isinstance(s, dict) and s.get("country"):
                spec["country"] = s["country"]
            if spec not in spiders:
                spiders.append(spec)
    res = altd_capture.store_counts(spiders)
    bf = res.get("backfill") or {}
    if (bf.get("state") == "missing" and not ctx.public and not res.get("fixture")
            and altd_capture.auto_off() is None):
        try:  # the one-off history backfill (a paced background thread; resumable, idempotent)
            bf = altd_capture.ensure_store_backfill(spiders)
        except (ValueError, LookupError):
            pass
    return _series_out("store_count", "W", "stock", res.get("points") or [], "count",
                       {"id": "alltheplaces", "label": res.get("source") or "All the Places", "url": res.get("url")},
                       notes=list(res.get("notes") or []), flags=(res.get("flags") or [])[-20:],
                       fixture=bool(res.get("fixture")), backfill=bf, since=res.get("since"),
                       spiders=[s["spider"] + (f":{s['country']}" if s.get("country") else "") for s in spiders])


def _build_wiki(ctx: _Ctx, ps: list[dict]) -> dict:
    from .sources import wikiviews  # lazy
    arts = []
    for p in ps:
        w = p.get("wiki") or {}
        lang = "pt" if ctx.ent.get("country") == "BR" and w.get("pt") else (
            "en" if w.get("en") else next((k for k, v in w.items() if v), None))
        if lang and (f"{lang}.wikipedia", w[lang]) not in arts:
            arts.append((f"{lang}.wikipedia", w[lang]))
    lists, fetched, stale, fixture, errors, url, done = [], [], False, False, [], None, []
    for proj, art in arts[:8]:
        try:
            r = wikiviews.daily(art, project=proj)
        except (LookupError, ValueError, SourceError) as e:
            errors.append(e)
            continue
        lists.append(r["points"])
        done.append(f"{proj}:{art}")
        fetched.append(r.get("fetched_at"))
        stale = stale or bool(r.get("stale"))
        fixture = fixture or bool(r.get("fixture"))
        url = url or r.get("url")
    if not lists:
        raise _fail(errors[0]) if errors else _Unavailable("no_mapping", *NO_MAP["wiki"])
    notes = []
    if errors:
        notes.append(_n(f"{len(errors)} artigo(s) sem visualizações ficaram de fora.",
                        f"{len(errors)} article(s) without pageviews were left out."))
    at = min((f for f in fetched if f), default=None)
    return _series_out("wiki_views", "D", "flow", _sum_points(lists), "views",
                       {"id": "wikimedia", "label": "Wikimedia Pageviews", "url": url, "fetched_at": at,
                        "stale": stale}, notes=notes, fixture=fixture, stale=stale, articles=done)


def _gt_terms(m: dict, default_geo: str) -> list[tuple[str, str]]:
    from .sources import gtrends
    out = []
    for t in m.get("trends") or []:
        term, geo = (t.get("term"), t.get("geo")) if isinstance(t, dict) else (t, None)
        try:
            (nt,) = gtrends.norm_terms([term])
            g = gtrends.norm_geo(geo if geo is not None else default_geo)
        except ValueError:
            continue
        if (nt, g) not in out:
            out.append((nt, g))
    return out


def _build_gtrends(ctx: _Ctx, ps: list[dict], brand_id: str | None) -> dict:
    from .sources import gtrends  # lazy
    geo0 = "BR" if ctx.ent.get("country") == "BR" else "US"
    mine = [x for p in ps for x in _gt_terms(p, geo0)]
    if not mine:
        raise _Unavailable("no_mapping", *NO_MAP["trends"])
    geo = mine[0][1]
    other_geo = any(g != geo for _, g in mine)  # one request per region: another region's terms stay out (noted)
    mine = list(dict.fromkeys(t for t, g in mine if g == geo))
    # one request per entity and geo: the entity's and its brands' terms, so brand lines share one 0-100 scale
    pool = []
    for m in [ctx.ent] + [b for b in ctx.ent.get("brands") or [] if isinstance(b, dict)]:
        for t, g in _gt_terms(m, geo0):
            if g == geo and t not in pool:
                pool.append(t)
    if all(t in pool[:GT_MAX_TERMS] for t in mine):
        req = pool[:GT_MAX_TERMS]  # the same request (and cache entry) for the entity and each of its brands
    else:
        req = (mine + [t for t in pool if t not in mine])[:GT_MAX_TERMS]
    use = [t for t in mine if t in req]
    r = gtrends.interest(req, geo=geo)
    pts = r.get("points") or {}
    series = _sum_points([pts.get(t) or [] for t in use])
    notes = list(r.get("notes") or [])
    if len(pool) > GT_MAX_TERMS or len(use) < len(mine) or other_geo:
        notes.append(NOTE_GT_TERMS)
    return _series_out("gtrends", r.get("freq") or "W", "index", series, "index_0_100",
                       {"id": "gtrends", "label": f"Google Trends ({geo or 'WW'})", "url": r.get("url"),
                        "fetched_at": r.get("fetched_at"), "stale": bool(r.get("stale"))},
                       notes=notes, fixture=bool(r.get("fixture")), stale=bool(r.get("stale")),
                       terms=use, geo=geo)


def _build_web_rank(ps: list[dict]) -> dict:
    from . import altd_capture  # lazy
    doms = []
    for p in ps:
        for d in p.get("domains") or []:
            if d not in doms:
                doms.append(d)
    res = altd_capture.web_rank(doms)
    return _series_out("web_rank", "D", "rank", res.get("points") or [], "rank",
                       {"id": "tranco", "label": res.get("source") or "Tranco", "url": res.get("url")},
                       notes=list(res.get("notes") or []), fixture=bool(res.get("fixture")), captured=True,
                       since=res.get("since"), domain=res.get("domain"))


def _apps_spec(ctx: _Ctx, ps: list[dict]) -> dict:
    """The apps of the parts (the entity, or its brands) and the storefronts to read them in. A part without "cc"
    reads its entity's home storefront (br for a BR entity, else us), part by part: the rule altd_capture.universe()
    captures it with, so a brand without cc next to one with cc is still read where it was captured. "pairs" are
    the [iOS id, storefront] of each part (its own ids in its own storefronts, never another part's): app_series
    reads only those, so a brand moved to another storefront leaves no stopped component (its old rows) in the sum."""
    spec: dict = {"ios": [], "android": [], "genre": None, "cc": [], "pairs": []}
    home = ["br"] if str(ctx.ent.get("country") or "").upper() == "BR" else ["us"]
    for p in ps:
        a = p.get("apps") or {}
        ccs = [str(x) for x in a.get("cc") or home]
        for k in ("ios", "android"):
            for x in a.get(k) or []:
                if str(x) not in spec[k]:
                    spec[k].append(str(x))
        for x in ccs:
            if x not in spec["cc"]:
                spec["cc"].append(x)
        for x in a.get("ios") or []:
            for c in ccs:
                if [str(x), c] not in spec["pairs"]:
                    spec["pairs"].append([str(x), c])
        spec["genre"] = spec["genre"] or a.get("genre")
    return spec


def _build_app(ctx: _Ctx, metric: str, ps: list[dict]) -> dict:
    from . import altd_capture  # lazy
    spec = _apps_spec(ctx, ps)
    key = ("apps", json.dumps(spec, sort_keys=True))
    res = ctx._c.get(key)
    if res is None:
        res = ctx._c[key] = altd_capture.app_series(spec)
    s = res.get(metric) or {}
    meta = ents.METRICS[metric]
    return _series_out(metric, s.get("freq") or meta["freq"], s.get("kind") or meta["kind"], s.get("points") or [],
                       s.get("unit") or meta["unit"],
                       {"id": "appstores", "label": res.get("source") or "App stores"},
                       notes=list(res.get("notes") or []), flags=(s.get("flags") or [])[-20:],
                       fixture=bool(res.get("fixture")), captured=True, since=s.get("first") or res.get("since"),
                       chart=s.get("chart"))


def _build_feed(ctx: _Ctx, metric: str) -> dict:
    if ctx.public:
        raise _Unavailable("no_mapping", *PUBLIC_FEED_REASON)
    from . import secondmeasure  # lazy: the feeds' own SQLite file (WP6)
    if metric not in ctx.metric_ids():
        raise _Unavailable("no_mapping", *NO_FEED)
    gen = _feed_generation()
    try:
        s = secondmeasure.metric_series(ctx.sec, metric)
    except LookupError:  # the feed went away since metric_ids() was read
        raise _Unavailable("no_mapping", *NO_FEED) from None
    src = s.get("source") or {}
    pts = s.get("points") or []
    last = str((s.get("feed") or {}).get("last") or "")[:10]
    if s["freq"] == "M" and last:
        # a monthly point (customers, ATV, per customer) of the month the feed ends in is dated by its last covered
        # day, not by a month end the data has not reached (the model reads any date as its whole month)
        pts = [[min(str(p[0])[:10], last)] + list(p[1:]) for p in pts]
    return _series_out(metric, s["freq"], s["kind"], pts, s.get("unit") or "",
                       {"id": src.get("id") or "smf", "label": src.get("label") or "SMF",
                        "fetched_at": src.get("fetched_at")},
                       notes=list(s.get("notes") or []), synthetic=bool(s.get("synthetic")), personal=True,
                       feed=s.get("feed"), provisional_from=s.get("provisional_from"), feed_gen=gen, feed_sec=ctx.sec)


def _build_modeled(ctx: _Ctx, brand_id: str | None) -> dict:
    m = _mapping_of(ctx, brand_id)
    has_store = bool(ents.parts(m, "atp")) if brand_id is None else ents.has_key(m, "atp")
    store = cat = store_s = None
    store_err = cat_err = None
    if has_store:
        try:
            store = store_s = ctx.series("store_count", brand_id)
        except _Unavailable as e:
            store_err = e
        else:
            if not any(p[1] is not None for p in _monthly_yoy(store)):
                store = None  # no year of store history yet (capture or backfill still filling it)
    try:
        cat = ctx.series("sm_category")
    except _Unavailable as e:
        cat_err = e
    notes = [NOTE_MODELED]
    if store is not None and cat is not None:
        mode = "both"
    elif store is not None:
        mode = "store"
        notes.append(NOTE_STORE_ONLY)
    elif cat is not None:
        mode = "category"
        notes.append(NOTE_STORE_SHORT if store_s is not None else NOTE_STORE_FAILED if has_store
                     else NOTE_CATEGORY_ONLY)
    else:
        e = store_err if store_err is not None and store_err.status == "error" else (cat_err or store_err)
        if e is not None and e.status == "error":
            raise e
        raise _Unavailable("no_mapping", "sem rede de lojas nem painel de categoria mapeados",
                           "no store chain and no category panel mapped")
    sy = dict((p[0], p[1]) for p in _monthly_yoy(store)) if store is not None else None
    cy = dict((p[0], p[1]) for p in _monthly_yoy(cat)) if cat is not None else None
    months = sorted(set(sy or {}) | set(cy or {}))
    pts = []
    for d in months:
        parts = [x.get(d) for x in (sy, cy) if x is not None]
        pts.append([d, am.chain_growth(parts) if all(v is not None for v in parts) else None])
    srcs = [x["source"] for x in (store, cat) if x is not None]
    label = " + ".join(str(s.get("label")) for s in srcs)
    return _series_out("sm_modeled", "M", "growth", pts, "pct",
                       {"id": "sm_modeled", "label": f"PersonalBB Second Measure ({label})"},
                       notes=notes, fixture=any(bool(x.get("fixture")) for x in (store, cat) if x),
                       stale=any(bool(x.get("stale")) for x in (store, cat) if x),
                       backfill=(store_s or {}).get("backfill"),
                       parts={"mode": mode, "store": store is not None, "category": cat is not None,
                              "panel": (cat or {}).get("panel")})


# ------------------------------------------------------------------ datasets (overview)

def _status(s: dict, today: date) -> str:
    if s.get("captured") or s["metric"] in ("store_count", "sm_modeled"):
        bf = s.get("backfill") or {}
        if bf and bf.get("state") not in (None, "done"):
            return "capturing"
        if s["metric"] != "sm_modeled" and (not s["first"] or (today - _d(s["first"])).days < CAPTURING_DAYS):
            return "capturing"
    if s.get("stale"):
        return "stale"
    if s["last"] and (today - _d(s["last"])).days > STALE_AFTER.get(s["freq"], 60):
        return "stale"
    return "ok" if s["last"] else ("capturing" if s.get("captured") else "ok")


def _dataset(ctx: _Ctx, metric: str) -> dict:
    meta = ents.METRICS[metric]
    out = {"metric": metric, "provider": meta["provider"], "label": meta["label"], "kind": meta["kind"],
           "freq": meta["freq"], "unit": meta["unit"], "history": meta["history"], "status": "ok", "first": None,
           "last": None, "latest_yoy": None, "spark": [], "source": None, "note": None}
    if metric.startswith("feed_"):
        out["personal"] = True
    try:
        s = ctx.shown(metric)  # every dataset card shows its series
    except _Unavailable as e:
        out.update(status=e.status, note={"pt": e.pt, "en": e.en})
        return out
    yo = _monthly_yoy(s)
    _, latest = _last_value(yo)
    out.update(first=s["first"], last=s["last"], latest_yoy=_r(latest), status=_status(s, ctx.today),
               spark=[[d, _r(v)] for d, v in yo[-SPARK:]], freq=s["freq"], unit=s["unit"],
               source=(s.get("source") or {}).get("label"))
    notes = [n for n in s.get("notes") or [] if isinstance(n, dict)]
    if out["status"] == "capturing":
        since = s.get("since") or s["first"]
        out["note"] = _n(f"capturando desde {since or 'hoje'}: o histórico começa na primeira captura",
                         f"capturing since {since or 'today'}: history starts at the first capture")
        bf = s.get("backfill") or {}
        if bf.get("state") == "running":
            out["note"] = _n(f"histórico do All the Places em preenchimento ({bf.get('done')}/{bf.get('total')} "
                             "execuções)",
                             f"All the Places history being filled ({bf.get('done')}/{bf.get('total')} runs)")
        elif bf.get("state") == "missing":
            out["note"] = _n(f"histórico do All the Places ainda não preenchido ({bf.get('done')}/{bf.get('total')} "
                             "execuções; Capturar agora o inicia)",
                             f"All the Places history not filled yet ({bf.get('done')}/{bf.get('total')} runs; Capture "
                             "now starts it)")
    elif notes:
        out["note"] = notes[-1] if metric == "sm_modeled" and len(notes) > 1 else notes[0]
    if s.get("synthetic"):
        out["synthetic"] = True
    return out


# ------------------------------------------------------------------ KPI table

def _model_years(years: int) -> int:
    return max(6, years + 1)


def _kd_out(kd: dict) -> dict:
    out = {k: kd.get(k) for k in ("id", "label", "kind", "unit", "source")}
    if kd.get("manual"):
        out["manual"] = True
    return out


def _metric_out(ctx: _Ctx, metric: str, brand_id: str | None = None) -> dict:
    meta = ents.METRICS[metric]
    ok, reason, status = ctx.available(metric, brand_id)
    out = {"id": metric, "label": meta["label"], "provider": meta["provider"], "kind": meta["kind"],
           "freq": meta["freq"], "unit": meta["unit"], "history": meta["history"], "available": ok}
    if not ok:
        out["reason"] = reason
        out["status"] = status
    return out


def _metric_reason_note(metric: str, reason) -> dict:
    return _n(f"{metric}: {reason[0]}", f"{metric}: {reason[1]}")


def _kpi_table(ctx: _Ctx, kd: dict, metric: str, years: int, adj: bool = True, method: str = "auto",
               brand_id: str | None = None) -> dict:
    key = ("table", kd["id"], metric, years, adj, method, brand_id)
    if key in ctx._c:
        return ctx._c[key]
    my = _model_years(years)
    fp = ctx.fiscal(my)
    closed = [p for p in fp.get("periods") or [] if p and p.get("start") and p.get("end")]
    open_p = fp.get("open")
    rep = ctx.reported(kd["id"], my)
    rep_by = _match(rep["rows"], closed)
    cons = ctx.consensus(kd["id"])
    cons_by = _match(cons["rows"], closed + ([open_p] if open_p else []))
    by_fq = {(p.get("fy"), p.get("fq")): p for p in closed}
    ok, reason, _ = ctx.available(metric, brand_id)
    level_kpi = kd.get("kind") == "level"
    # every signal's quarter y/y is per day (qyoy: a flow's covered-day mean, the day-weighted mean of a stock, an
    # index or a rank; sm_modeled is composed from those), so a level KPI needs the days ratio whatever the kind:
    # store_count must give what sm_modeled built from it alone gives. Only an already published growth is left.
    per_day = metric == "sm_modeled" or ents.METRICS[metric]["kind"] != "growth"
    sig = None
    if ok:
        try:
            sig = ctx.qyoy(metric, closed, brand_id)
        except _Unavailable as e:  # a feed that changed or went away after its series was built: no row from it
            ok, reason = False, e.reason
    if sig is None:
        sig = [{"value": None, "coverage": None, "flags": []}] * len(closed)

    def length_flag(p, base_p) -> str:
        """A quarter whose length differs from the same quarter a year earlier: weeks53 when either one is the
        quarter one week longer of a 53-week year (altd_truth's weeks53 mark: a 14-week quarter, or a 17-week one in
        a 12/12/12/16-week calendar), else days_differ (a leap day, an approximate calendar) -- never "53-week year"
        for a calendar quarter."""
        return "weeks53" if p.get("weeks53") or (base_p or {}).get("weeks53") else "days_differ"

    def prior_value(p):
        b = by_fq.get(((p.get("fy") or 0) - 1, p.get("fq")))
        r = rep_by.get(b["end"]) if b else None
        return r.get("value") if r else None

    def cons_yoy(p) -> tuple:
        c = cons_by.get(p["end"])
        if not c or c.get("value") is None:
            return None, None, False
        if kd.get("kind") == "growth":
            return c["value"], c["value"], bool(c.get("manual"))
        if level_kpi:
            pv = prior_value(p)
            g = _g(c["value"], pv, "level") if pv else None
            if g is not None and not CONS_SANE[0] < g < CONS_SANE[1]:
                g = None  # consensus and reported values in different units (thousands vs units)
            return g, c["value"], bool(c.get("manual"))
        return None, c["value"], bool(c.get("manual"))

    rows, reported, raw = [], [], []
    for p, sg in zip(closed, sig):
        r = rep_by.get(p["end"])
        est = sg.get("value")
        flags = list(sg.get("flags") or [])
        days_p, base = p.get("days"), sg.get("base_days")
        if days_p and base and days_p != base:
            flags.append(length_flag(p, by_fq.get(((p.get("fy") or 0) - 1, p.get("fq")))))
            if est is not None and level_kpi and per_day:
                est = (1 + est) * days_p / base - 1
        elif p.get("weeks53"):
            flags.append("weeks53")
        if p.get("derived_q4"):
            flags.append("derived_q4")
        if not p.get("reported") and r is None:
            flags.append("not_reported")
        cy, cv, cman = cons_yoy(p)
        manual = bool(r and r.get("manual")) or cman
        if manual:
            flags.append("manual")
        row = {"label": p.get("label"), "fy": p.get("fy"), "fq": p.get("fq"), "start": p["start"], "end": p["end"],
               "days": p.get("days"), "report_date": p.get("report_date") or (r or {}).get("first_seen"),
               "reported": _r((r or {}).get("yoy")), "reported_value": _r((r or {}).get("value"), 4),
               "estimate_raw": _r(est), "estimate_adj": None, "method": None, "consensus": _r(cy),
               "consensus_value": _r(cv, 4), "difference": None, "coverage": _r(sg.get("coverage"), 4),
               "open": False, "flags": [_flag(f) for f in dict.fromkeys(flags) if f in FLAGS], "manual": manual}
        rows.append(row)
        reported.append(row["reported"])
        raw.append(row["estimate_raw"])
    orow = None
    if open_p:
        q = ctx.qtd(metric, open_p, brand_id) if ok else {"qtd_yoy": None, "coverage": None}
        est = q.get("qtd_yoy")
        base_p = by_fq.get(((open_p.get("fy") or 0) - 1, open_p.get("fq")))
        flags = ["partial"]
        if base_p and open_p.get("days") and base_p.get("days") and open_p["days"] != base_p["days"]:
            flags.append(length_flag(open_p, base_p))
            if est is not None and level_kpi and per_day:
                est = (1 + est) * open_p["days"] / base_p["days"] - 1
        cy, cv, cman = cons_yoy(open_p)
        if cman:
            flags.append("manual")
        orow = {"label": open_p.get("label"), "fy": open_p.get("fy"), "fq": open_p.get("fq"),
                "start": open_p["start"], "end": open_p["end"], "days": open_p.get("days"),
                "report_date": open_p.get("report_date"), "reported": None, "reported_value": None,
                "estimate_raw": _r(est), "estimate_adj": None, "method": None, "consensus": _r(cy),
                "consensus_value": _r(cv, 4), "difference": None, "coverage": _r(q.get("coverage"), 4), "open": True,
                "through": q.get("through"), "flags": [_flag(f) for f in flags], "manual": cman}
    # out of sample over the whole model window (+ the open quarter)
    all_rows = rows + ([orow] if orow else [])
    res = am.adjust([x["reported"] for x in all_rows], [x["estimate_raw"] for x in all_rows], method=method)
    for x, a, how in zip(all_rows, res["adj"], res["method"]):
        x["estimate_adj"] = _r(a)
        x["method"] = how if x["estimate_raw"] is not None else None
        e = x["estimate_adj"] if adj else x["estimate_raw"]
        x["difference"] = _r(e - x["reported"]) if e is not None and x["reported"] is not None else None
    show = rows[-years * 4:]
    est_key = "estimate_adj" if adj else "estimate_raw"
    cons_list = [x["consensus"] for x in show]
    stats = am.kpi_stats([x["reported"] for x in show], [x[est_key] for x in show],
                         cons_list if any(c is not None for c in cons_list) else None)
    stats = {k: (_r(v) if isinstance(v, float) else v) for k, v in stats.items()}
    out = {"kpi": kd, "metric": metric, "rows": show, "open": orow, "stats": stats, "available": ok,
           "reason": reason, "vendor": cons.get("vendor"), "notes": list(rep.get("notes") or []),
           "fiscal": fp, "level_basis": level_kpi and per_day}
    ctx._c[key] = out
    return out


def _primary_kpi(ctx: _Ctx) -> dict | None:
    opts = ctx.kpi_options()
    for kd in opts:
        try:
            rows = ctx.reported(kd["id"], 6, shown=False)["rows"]  # the chosen one is shown (and sourced) later
        except (LookupError, ValueError, SourceError):
            continue
        if sum(1 for r in rows if r.get("yoy") is not None) >= 4:
            return kd
    return opts[0] if opts else None


def _best_metric(ctx: _Ctx, kd: dict, years: int = YEARS_DEFAULT) -> tuple[str, dict] | None:
    """The available metric with the best out-of-sample fit to the KPI (the default KPI metric, the overview
    headline, the first QTD row): a real series before a synthetic one (the DEMO feed, chosen only when nothing else
    qualifies, and then shown -- so marked -- like any other), an open-quarter estimate first, then at least 8
    quarters, then the lowest MAE (then the highest correlation)."""
    cands = []
    for m in ctx.metric_ids():
        if not ctx.available(m)[0]:
            continue
        try:
            t = _kpi_table(ctx, kd, m, years)
        except (LookupError, ValueError, SourceError):
            continue
        st = t["stats"]
        if not t["available"] or (st.get("n") or 0) < 4 or st.get("mae") is None:
            continue
        synthetic = bool(ctx.series(m).get("synthetic"))
        has_open = bool(t["open"] and t["open"].get("estimate_adj") is not None)
        cands.append(((synthetic, not has_open, st["n"] < 8, st["mae"], -(st.get("corr") or 0.0)), m, t))
    if not cands:
        return None
    best = min(cands, key=lambda c: c[0])
    return best[1], best[2]


def _resolve_kpi(ctx: _Ctx, kpi) -> dict:
    opts = ctx.kpi_options()
    if not opts:
        raise LookupError(f"{ctx.sec}: sem KPIs / no KPIs")
    if kpi in (None, ""):
        return _primary_kpi(ctx) or opts[0]
    k = str(kpi).strip().lower()
    hit = next((o for o in opts if o["id"] == k), None)
    if hit is None:
        raise ValueError(f"kpi: {k} não disponível para {ctx.sec} ({', '.join(o['id'] for o in opts)}) / kpi: {k} "
                         f"not available for {ctx.sec}")
    return hit


def _resolve_metric(metric) -> str | None:
    if metric in (None, ""):
        return None
    m = str(metric).strip().lower()
    if m not in ents.METRICS:
        raise ValueError(f"metric: {m} desconhecida ({', '.join(ents.METRICS)}) / metric: unknown {m}")
    return m


def _next_report(fp: dict, today: date) -> dict | None:
    periods = fp.get("periods") or []
    lags = sorted((_d(p["report_date"]) - _d(p["end"])).days for p in periods[-8:]
                  if p.get("reported") and p.get("report_date"))
    if not lags:
        return None
    lag = int(statistics.median(lags))
    last = periods[-1] if periods else None
    target = last if last and not last.get("reported") else fp.get("open")
    if not target:
        return None
    est = _d(target["end"]) + timedelta(days=lag)
    return {"date": est.isoformat(), "confirmed": False, "source": "estimate", "period": target.get("label"),
            "basis_days": lag, "overdue": est < today}


# ------------------------------------------------------------------ handlers

def _base(ctx: _Ctx) -> dict:
    # custom_mapping on every answer, not only the overview: redact_public must know which ones the user's own
    # mapping built (kpi, qtd, trend and inflection read their signals from it too)
    return {"sec": ctx.sec, "fixture": ctx.fixture, "custom_mapping": ctx.custom}


def _finish(ctx: _Ctx, out: dict) -> dict:
    out["notes"] = list(ctx.notes)
    out["sources"] = ctx.sources_list()
    out["fixture"] = ctx.fixture
    if ctx.synthetic:
        out["synthetic"] = True
    return out


def h_catalog(q):
    """ALTD: the metric catalogue by provider, the KPI ids and the mapped entities.

    q: (none)"""
    from . import altd_truth
    public = _history_free()
    providers = []
    for pid, p in ents.PROVIDERS.items():
        ms = [{"id": m, **{k: v for k, v in meta.items() if k not in ("provider", "key", "brand")}}
              for m, meta in ents.METRICS.items() if meta["provider"] == pid]
        providers.append({"id": pid, "label": p["label"], "note": p["note"], "metrics": ms})
    kpis = [{"id": k, "label": list(label), "kind": kind, "unit": unit or "currency"}
            for k, (label, kind, unit) in altd_truth.KPI_DEFS.items()]
    entities = []
    for e in ents.all_mappings(curated_only=public):
        row = {"sec": e["sec"], "name": e.get("name"), "country": e.get("country"), "sector": e.get("sector"),
               "brands": [b.get("label") for b in e.get("brands") or [] if isinstance(b, dict)]}
        if e.get("custom"):
            row["custom"] = True
        entities.append(row)
    return {"providers": providers, "kpis": kpis, "entities": entities, "fixture": config.MODE == "fixtures",
            "notes": [NOTE_PUBLIC] if public else [],
            "sources": [{"id": "altd_entities", "label": "PersonalBB ALTD (altd_entities.json)"}]}


def h_capture_status(q):
    """ALTD: state of the daily capture (store counts, Tranco ranks, app counters, consensus snapshots).

    q: (none)"""
    from . import altd_capture
    st = altd_capture.status()
    try:
        u = altd_capture.universe(ents.all_mappings())
        st["universe"] = {"secs": len(u["secs"]), "spiders": len(u["spiders"]), "domains": len(u["domains"]),
                          "ios": sum(len(v) for v in u["ios"].values()), "android": len(u["android"])}
    except Exception as e:  # noqa: BLE001 — the status must answer even with a broken mapping
        st["universe"] = {"error": str(e)}
    st.setdefault("notes", [])
    st.setdefault("sources", [])
    return st


def h_overview(q, sec):
    """ALTD: overview of a company — fiscal calendar, reported KPIs, every dataset with its status and latest y/y,
    the headline nowcast for the open quarter and the entity mapping.

    q: (none)"""
    ctx = _Ctx(sec)
    fp = None
    try:
        fp = ctx.fiscal(6)
    except (LookupError, ValueError, SourceError) as e:
        ctx.note(_n(f"Calendário fiscal indisponível: {_split(e)[0]}", f"Fiscal calendar unavailable: {_split(e)[1]}"))
    kpis = []
    if fp is not None:
        for kd in ctx.kpi_options():
            row = _kd_out(kd)
            try:
                rows = ctx.reported(kd["id"], 6)["rows"]
            except (LookupError, ValueError, SourceError) as e:
                rows = []
                row["error"] = str(e)
            last = next((r for r in reversed(rows) if r.get("value") is not None), None)
            row["latest"] = ({"period": last.get("label"), "end": last.get("period_end"), "value": _r(last["value"], 4),
                              "yoy": _r(last.get("yoy")), **({"manual": True} if last.get("manual") else {})}
                             if last else None)
            kpis.append(row)
    datasets = [_dataset(ctx, m) for m in ctx.metric_ids()]
    headline = None
    if fp is not None:
        kd = _primary_kpi(ctx)
        best = _best_metric(ctx, kd) if kd else None
        if best:
            m, t = best
            o = t["open"] or {}
            last = next((x for x in reversed(t["rows"]) if x["reported"] is not None), None)
            headline = {"kpi": {"id": kd["id"], "label": kd["label"]},
                        "metric": {"id": m, "label": ents.METRICS[m]["label"]},
                        "period": o.get("label"), "estimate_adj": o.get("estimate_adj"),
                        "estimate_raw": o.get("estimate_raw"), "consensus": o.get("consensus"),
                        "reported_last": last["reported"] if last else None,
                        "reported_period": last["label"] if last else None, "coverage": o.get("coverage"),
                        "stats": {k: t["stats"].get(k) for k in ("n", "corr", "r2", "mae", "direction_hit")}}
            if o.get("manual") or (last and last.get("manual")):
                headline["manual"] = True
            ctx.note(NOTE_ESTIMATE)
    out = _base(ctx)
    out.update({"name": ctx.ent.get("name"), "country": ctx.ent.get("country"), "currency": ctx.ent.get("currency"),
                "sector": ctx.ent.get("sector"), "mapped": ctx.mapped,
                "fiscal": fp, "next_report": _next_report(fp, ctx.today) if fp else None,
                "kpis": kpis, "datasets": datasets, "headline": headline, "mapping": ctx.ent,
                "brands": [{"id": b.get("id"), "label": b.get("label")} for b in ctx.ent.get("brands") or []
                           if isinstance(b, dict)],
                "as_of": now_iso()})
    if out["next_report"]:
        ctx.note(NOTE_NEXT)
    for n in ctx.ent.get("notes") or []:
        ctx.note(n)
    return _finish(ctx, out)


def h_kpi(q, sec):
    """ALTD KPI Correlation: a reported KPI against one signal per fiscal quarter (y/y), with the out-of-sample
    adjusted estimate, the consensus, the difference and the fit statistics.

    q: kpi= KPI id (default: the primary KPI); metric= signal id (default: the best fit); adj= 1|0 (default 1:
    difference and statistics use the adjusted estimate); method= auto|bias|ols|none (default auto); years= 1–10
    (default 5)"""
    ctx = _Ctx(sec)
    years = _int(q, "years", YEARS_DEFAULT, 1, YEARS_MAX)
    adj = _bool(q, "adj", True)
    method = str(q.get("method") or "auto").strip().lower()
    if method not in ("auto", "bias", "ols", "none"):
        raise ValueError("method: auto | bias | ols | none")
    kd = _resolve_kpi(ctx, q.get("kpi"))
    metric = _resolve_metric(q.get("metric"))
    if metric is None:
        best = _best_metric(ctx, kd, years)
        metric = best[0] if best else next((m for m in ctx.metric_ids() if ctx.available(m)[0]), "sm_modeled")
    t = _kpi_table(ctx, kd, metric, years, adj=adj, method=method)
    if t["available"]:
        ctx.shown(metric)  # the table's signal; the other metrics were only checked (options) or ranked (best fit)
    ctx.note(NOTE_ESTIMATE)
    if t["level_basis"]:
        ctx.note(NOTE_REPORTED_BASIS)
    if metric == "sm_modeled" and t["available"]:
        for n in ctx.series("sm_modeled").get("notes") or []:
            ctx.note(n)
    for n in t["notes"]:
        ctx.note(n)
    if not t["available"] and t["reason"]:
        ctx.note(_metric_reason_note(metric, t["reason"]))
    vendor = t["vendor"]
    if any(x.get("manual") and x.get("consensus") is not None for x in t["rows"] + ([t["open"]] if t["open"] else [])):
        vendor = f"{vendor} + manual" if vendor else "manual"
    out = _base(ctx)
    out.update({"kpi": _kd_out(kd), "metric": _metric_out(ctx, metric), "adj": adj, "method": method, "years": years,
                "periods": t["rows"], "open": t["open"], "stats": t["stats"],
                "options": {"kpis": [_kd_out(k) for k in ctx.kpi_options()],
                            "metrics": [_metric_out(ctx, m) for m in ctx.metric_ids()]},
                "consensus_source": vendor, "as_of": now_iso()})
    return _finish(ctx, out)


def h_qtd(q, sec):
    """ALTD Quarter-To-Date: the open fiscal quarter so far — each signal's quarter-to-date y/y, its cumulative line,
    the adjusted KPI estimate and the gap to the consensus.

    q: metric= signal listed first (default: all available signals, best fit first); kpi= KPI id (default: the
    primary KPI)"""
    ctx = _Ctx(sec)
    first = _resolve_metric(q.get("metric"))
    fp = ctx.fiscal(6)
    open_p = fp.get("open")
    if not open_p:
        raise LookupError(f"{ctx.sec}: sem trimestre em aberto no calendário fiscal / no open quarter in the fiscal "
                          "calendar")
    kd = _resolve_kpi(ctx, q.get("kpi"))
    order = [m for m in ctx.metric_ids() if ctx.available(m)[0]]
    if first is None:
        best = _best_metric(ctx, kd)
        if best:
            first = best[0]
    if first:
        order = [first] + [m for m in order if m != first]
    t0 = _kpi_table(ctx, kd, order[0] if order else "sm_modeled", YEARS_DEFAULT)  # the consensus is per KPI
    o0 = t0["open"] or {}
    cons = None
    if o0.get("consensus") is not None:
        cons = {"value": o0["consensus"], "level": o0.get("consensus_value"), "source": t0["vendor"], "as_of": None}
        cr = next((r for r in ctx.consensus(kd["id"])["rows"] if _match([r], [open_p])), None)
        if cr:
            cons.update(as_of=cr.get("as_of"), source=cr.get("source") or cons["source"])
            if cr.get("manual"):
                cons["manual"] = True
    metrics, throughs = [], []
    for m in order:
        t = _kpi_table(ctx, kd, m, YEARS_DEFAULT)
        o = t["open"] or {}
        if not t["available"]:
            metrics.append({"id": m, "label": ents.METRICS[m]["label"], "provider": ents.METRICS[m]["provider"],
                            "available": False, "status": t.get("status") or ctx.available(m)[2],
                            "reason": t["reason"], "qtd_yoy": None, "coverage": None, "through": None,
                            "estimate_adj": None, "vs_consensus": None, "cumulative": {"dates": [], "yoy": []}})
            continue
        qt = ctx.qtd(m, open_p)
        ctx.shown(m)
        est = o.get("estimate_adj")
        vs = _r(est - o["consensus"]) if est is not None and o.get("consensus") is not None else None
        if qt.get("through"):
            throughs.append(qt["through"])
        metrics.append({"id": m, "label": ents.METRICS[m]["label"], "provider": ents.METRICS[m]["provider"],
                        "available": True, "qtd_yoy": _r(qt.get("qtd_yoy")), "coverage": _r(qt.get("coverage"), 4),
                        "through": qt.get("through"), "estimate_raw": o.get("estimate_raw"), "estimate_adj": est,
                        "method": o.get("method"), "vs_consensus": vs,
                        "stats": {k: t["stats"].get(k) for k in ("n", "corr", "mae")},
                        "cumulative": {"dates": qt["cumulative"]["dates"],
                                       "yoy": [_r(v) for v in qt["cumulative"]["yoy"]]}})
    total = (_d(open_p["end"]) - _d(open_p["start"])).days + 1
    elapsed = max(0, min(total, (ctx.today - _d(open_p["start"])).days + 1))
    ctx.note(NOTE_ESTIMATE)
    out = _base(ctx)
    out.update({"quarter": {"label": open_p.get("label"), "fy": open_p.get("fy"), "fq": open_p.get("fq"),
                            "start": open_p["start"], "end": open_p["end"], "elapsed_days": elapsed,
                            "total_days": total, "through": max(throughs) if throughs else None},
                "kpi": _kd_out(kd), "consensus": cons, "metrics": metrics, "as_of": now_iso()})
    return _finish(ctx, out)


def _at_period(s: dict, period: str) -> tuple[list, str, bool]:
    """(points, frequency, coarser) of a series at a trend period: finer data is resampled (flows need 90 % of a
    period's days, other kinds half), coarser data stays native."""
    f, k, pts = s["freq"], s["kind"], s["points"]
    mc = FLOW_COVERAGE if k == "flow" else 0.5
    if f == "P":
        target = "W" if period == "D" else period
        return am.resample(pts, "P", k, target, min_coverage=mc), target, period == "D"
    if _ORDER[f] < _ORDER[period]:
        return am.resample(pts, f, k, period, min_coverage=mc), period, False
    return [[p[0], p[1]] for p in pts], f, _ORDER[f] > _ORDER[period]


def _growth_points(s: dict, period: str, growth: str) -> tuple[list, str, bool]:
    """(points, frequency, coarser) at a trend period, with the dataset cards' like-for-like rules for y/y."""
    pts, f, coarse = _at_period(s, period)
    if growth == "yoy":
        pts = _point_yoy(s, pts, f)
    return pts, f, coarse


def _trend_series(ctx: _Ctx, metric: str, brand: dict | None, period: str, growth: str, start, end) -> dict:
    s = ctx.shown(metric, brand.get("id") if brand else None)
    pts, f, coarse = _growth_points(s, period, growth)
    pts = [p for p in pts if (start is None or p[0] >= start) and (end is None or p[0] <= end)]
    if growth == "index" and s["kind"] != "growth":
        pts = am.rebase(pts, 100.0)
    if coarse:
        ctx.note(_n(f"{metric}: frequência nativa {f} (mais grossa que o período pedido)",
                    f"{metric}: native frequency {f} (coarser than the period asked)"))
    meta = ents.METRICS[metric]
    d, v = _last_value(pts)
    unit = "pct" if growth == "yoy" or s["kind"] == "growth" else ("index_100" if growth == "index" else s["unit"])
    out = {"metric": metric, "label": meta["label"], "provider": meta["provider"],
           "brand": {"id": brand.get("id"), "label": brand.get("label")} if brand else None,
           "unit": unit, "kind": "growth" if growth == "yoy" else s["kind"], "freq": f,
           "dates": [p[0] for p in pts], "values": [_r(p[1]) for p in pts],
           "latest": {"date": d, "value": _r(v)} if d else None, "status": _status(s, ctx.today),
           "first": s["first"], "source": (s.get("source") or {}).get("label")}
    if s.get("personal"):
        out["personal"] = True
    return out


def h_trend(q, sec):
    """ALTD Trend Analysis: several signals over time as y/y growth, levels or an index (start = 100), optionally
    one line per brand.

    q: metrics= comma-separated signal ids (default: every available one); growth= yoy|level|index (default yoy);
    period= D|W|M|Q (default M); start= / end= YYYY-MM-DD (default: the whole history to today); breakout=
    none|brand (default none)"""
    ctx = _Ctx(sec)
    growth = str(q.get("growth") or "yoy").strip().lower()
    if growth not in ("yoy", "level", "index"):
        raise ValueError("growth: yoy | level | index")
    period = str(q.get("period") or "M").strip().upper()
    if period not in _ORDER:
        raise ValueError("period: D | W | M | Q")
    breakout = str(q.get("breakout") or "none").strip().lower()
    if breakout not in ("none", "brand"):
        raise ValueError("breakout: none | brand")
    start, end = _iso_param(q, "start"), _iso_param(q, "end")
    if start and end and start > end:
        raise ValueError("start depois de end / start after end")
    raw = [m.strip().lower() for m in str(q.get("metrics") or "").split(",") if m.strip()]
    for m in raw:
        _resolve_metric(m)
    metrics = list(dict.fromkeys(raw)) or [m for m in ctx.metric_ids() if ctx.available(m)[0]]
    if len(metrics) > TREND_MAX:
        raise ValueError(f"metrics: no máximo {TREND_MAX} / metrics: at most {TREND_MAX}")
    brands = [b for b in ctx.ent.get("brands") or [] if isinstance(b, dict) and b.get("id")]
    series, unavailable = [], []
    for m in metrics:
        if m.startswith("feed_") and m not in ctx.metric_ids() and not ctx.public:
            unavailable.append({"metric": m, "status": "no_mapping", "reason": list(NO_FEED)})
            continue
        targets = [None]
        if breakout == "brand" and brands and ents.METRICS[m]["brand"]:
            targets = brands
        for b in targets:
            try:
                series.append(_trend_series(ctx, m, b, period, growth, start, end))
            except _Unavailable as e:
                row = {"metric": m, "status": e.status, "reason": e.reason}
                if b:
                    row["brand"] = {"id": b.get("id"), "label": b.get("label")}
                unavailable.append(row)
    firsts = [s["dates"][0] for s in series if s["dates"]]
    out = _base(ctx)
    out.update({"period": period, "growth": growth, "start": start or (min(firsts) if firsts else None),
                "end": end or ctx.today.isoformat(), "breakout": breakout, "series": series,
                "unavailable": unavailable, "breakouts": ["none", "brand"] if brands else ["none"],
                "brands": [{"id": b.get("id"), "label": b.get("label")} for b in brands]})
    if any(m == "sm_modeled" for m in metrics):
        ctx.note(NOTE_MODELED)
    return _finish(ctx, out)


def _ago(dates: list, vals: list, last: int | None, f: str, k: int) -> tuple:
    """(y/y, ISO date of the point used | None) about 3 (k = 0) or 6 (k = 1) months before the row's last value,
    taken on the row's own frequency whatever period was asked (a monthly row stays monthly in W mode): W rows 13 / 26
    points back, M rows 3 / 6, Q rows 1 / 2, daily rows the last point dated at or before 91 / 182 days earlier."""
    if last is None:
        return None, None
    if f in INFL_BACK:
        i = last - INFL_BACK[f][k]
    else:
        cut = (_d(dates[last]) - timedelta(days=INFL_BACK_DAYS[k])).isoformat()
        i = bisect.bisect_right(dates, cut, 0, last) - 1
    if i < 0 or vals[i] is None:
        return None, None  # no reference date over a missing value: the UI's tooltip names the period it read
    return _r(vals[i]), dates[i]


def h_inflection(q, sec):
    """ALTD Inflection: per signal, the y/y line, its trailing smooth (4 weeks, 3 months or 3 quarters: the row's own
    frequency, whatever the period asked), turning points (peaks / troughs) and the momentum state (accelerating /
    decelerating / stable) over the last five years. yoy_3 / yoy_6 are the y/y about 3 and 6 months before the last
    value on the row's own frequency, ref_3 / ref_6 the dates of those points.

    q: period= W|M (default M); metrics= comma-separated signal ids (default: every available one)"""
    ctx = _Ctx(sec)
    period = str(q.get("period") or "M").strip().upper()
    if period not in ("W", "M"):
        raise ValueError("period: W | M")
    raw = [m.strip().lower() for m in str(q.get("metrics") or "").split(",") if m.strip()]
    for m in raw:
        _resolve_metric(m)
    metrics = list(dict.fromkeys(raw)) or [m for m in ctx.metric_ids() if ctx.available(m)[0]]
    cut = (ctx.today - timedelta(days=366 * INFL_YEARS)).isoformat()
    rows, unavailable = [], []
    for m in metrics:
        try:
            s = ctx.shown(m)
        except _Unavailable as e:
            unavailable.append({"metric": m, "status": e.status, "reason": e.reason})
            continue
        pts, f, _ = _growth_points(s, period, "yoy")
        pts = [p for p in pts if p[0] >= cut]
        dates, vals = [p[0] for p in pts], [p[1] for p in pts]
        # the window follows the row's own frequency (a monthly row stays monthly on the W page), so one series has
        # one smooth, one set of markers and one last inflection on both pages
        inf = am.inflections(dates, vals, smooth=INFL_SMOOTH.get(f, 3), k=0.5)
        idx = [i for i, v in enumerate(vals) if v is not None]
        last = idx[-1] if idx else None
        (y3, ref3), (y6, ref6) = _ago(dates, vals, last, f, 0), _ago(dates, vals, last, f, 1)
        marks = inf.get("markers") or []
        rows.append({"metric": m, "label": ents.METRICS[m]["label"], "provider": ents.METRICS[m]["provider"],
                     "freq": f, "state": inf.get("state"), "yoy_now": _r(vals[last]) if last is not None else None,
                     "yoy_3": y3, "ref_3": ref3, "yoy_6": y6, "ref_6": ref6, "z": _r(inf.get("z")),
                     "slope": _r(inf.get("slope")),
                     "last_inflection": {"date": marks[-1]["date"], "type": marks[-1]["type"]} if marks else None,
                     "dates": dates, "yoy": [_r(v) for v in vals], "smooth": [_r(v) for v in inf.get("smooth") or []],
                     "markers": [{"date": x["date"], "type": x["type"], "value": _r(x.get("value"))} for x in marks],
                     "status": _status(s, ctx.today)})
    out = _base(ctx)
    out.update({"period": period, "metrics": rows, "unavailable": unavailable})
    return _finish(ctx, out)


def p_capture(body):
    """ALTD: run a capture pass now in the background (store counts, Tranco ranks, app counters, consensus) and
    start the one-off All the Places history backfill of the mapped chains.

    body: {"what": "all"|"apps"|"web"|"stores"|"consensus"}"""
    from . import altd_capture
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise ValueError("corpo: objeto JSON / body: a JSON object")
    what = str(body.get("what") or "all").strip().lower()
    res = altd_capture.capture_once(what, wait=False)
    if what in ("all", "stores") and config.MODE != "fixtures":
        try:
            u = altd_capture.universe(ents.all_mappings())
            if u["spiders"]:
                res["backfill"] = altd_capture.ensure_store_backfill([{"spider": s} for s in u["spiders"]])
        except (ValueError, LookupError) as e:
            res["backfill"] = {"error": str(e)}
    clear_cache()
    res.setdefault("notes", [])
    res.setdefault("sources", [])
    res.setdefault("fixture", config.MODE == "fixtures")
    return res


def p_manual(body, sec):
    """ALTD: save (or delete) a reported KPI value or a consensus typed by the user for one fiscal period.

    body: {"kind": "kpi"|"consensus", "kpi", "period_end": YYYY-MM-DD, "value" (growth as a decimal: 0.054 = 5.4 %),
    "unit"?, "note"?, "delete"?}"""
    if not isinstance(body, dict):
        raise ValueError("corpo: objeto JSON / body: a JSON object")
    s = ents.norm_sec(urllib.parse.unquote(str(sec or "")))
    if not ents.is_supported(s):
        raise LookupError(f"{s}: ALTD cobre ações dos EUA (.US) e da B3 / ALTD covers US (.US) and B3 shares")
    res = _truth().record_manual(s, body.get("kind"), body.get("kpi"), body.get("period_end"), value=body.get("value"),
                                 unit=body.get("unit"), note=body.get("note"), delete=bool(body.get("delete")))
    clear_cache()
    return {"ok": bool(res.get("ok")), "deleted": res.get("deleted", 0), "rows": res.get("rows") or [], "sec": s,
            "fixture": config.MODE == "fixtures", "notes": [], "sources": []}


def p_mapping(body, sec):
    """ALTD: save the user's own mapping of a company (sources, brands, KPIs, fiscal rule); null or {} goes back to
    the curated mapping.

    body: {"mapping": {...} | null}"""
    if not isinstance(body, dict) or "mapping" not in body:
        raise ValueError('corpo: {"mapping": {...} | null} / body: {"mapping": {...} | null}')
    s = ents.norm_sec(urllib.parse.unquote(str(sec or "")))
    ent = ents.set_override(s, body["mapping"])
    clear_cache()
    return {"ok": True, "entity": ent, "sec": s, "fixture": config.MODE == "fixtures", "notes": [], "sources": []}


# ------------------------------------------------------------------ assistant backstop (ai_exposure.REDACT)

def _mine(v) -> bool:
    return isinstance(v, dict) and (v.get("manual") is True or v.get("custom") is True or v.get("personal") is True)


def _strip(x):
    if isinstance(x, list):
        return [_strip(v) for v in x if not _mine(v)]
    if isinstance(x, dict):
        return {k: (None if _mine(v) else _strip(v)) for k, v in x.items()}
    return x


_KPI_FLAGS = ("not_reported", "derived_q4", "partial")  # a KPI row's own flags; the others describe its signal
_SIGNAL_KEYS = ("estimate_raw", "estimate_adj", "difference", "method", "coverage", "through")


def _is_feed(x) -> bool:
    return isinstance(x, str) and x.startswith("feed_")


def _feed_row(v) -> bool:
    """A row about one feed metric: a dataset card, a qtd / inflection row, a trend line, an unavailable entry, a
    metric option."""
    return isinstance(v, dict) and (_is_feed(v.get("metric")) or _is_feed(v.get("id")))


def _feed_note(n) -> bool:
    """A note about one feed metric ("feed_sales: ..." -- its native frequency, why it is unavailable)."""
    return isinstance(n, dict) and any(_is_feed(n.get(k)) for k in ("pt", "en"))


def _public_feed_unavailable(row: dict) -> bool:
    """The history-free handler emits this fixed reason before consulting the feed store."""
    return row.get("status") == "no_mapping" and row.get("reason") == list(PUBLIC_FEED_REASON)


def _any_synthetic(x) -> bool:
    if isinstance(x, dict):
        return x.get("synthetic") is True or any(_any_synthetic(v) for v in x.values())
    if isinstance(x, list):
        return any(_any_synthetic(v) for v in x)
    return False


def _kpi_only(row):
    """A KPI table row without its signal: the reported KPI and the consensus stay."""
    if not isinstance(row, dict):
        return row
    r = dict(row)
    for k in _SIGNAL_KEYS:
        if k in r:
            r[k] = None
    r["flags"] = [f for f in r.get("flags") or [] if isinstance(f, dict) and f.get("id") in _KPI_FLAGS]
    return r


def _drop_feeds(out: dict) -> dict:
    """An ALTD answer (a copy: the handler's answer is never changed) without anything an imported feed gave (a
    licensed feed or the synthetic DEMO: the user's own data): the feed metrics' rows, a headline or a KPI table built
    on a feed metric (the reported KPI and the consensus stay, the estimates, stats and the metric go), the feeds'
    sources (smf:<id>), notes about a feed metric, and the values a feed row decided (the QTD's latest day, the
    trend's default start). The history-free handler's fixed unavailability hint survives redaction."""
    out = dict(out)
    for key in ("datasets", "metrics", "series", "unavailable"):
        rows = out.get(key)
        if not isinstance(rows, list) or not any(_feed_row(r) for r in rows):
            continue
        keep = []
        for r in rows:
            if not _feed_row(r):
                keep.append(r)
            elif key == "unavailable" and _public_feed_unavailable(r):
                keep.append(r)
            elif (key == "metrics" and isinstance(out.get("quarter"), dict) and r.get("available") is False
                  and _public_feed_unavailable(r)):
                keep.append({k: r[k] for k in ("id", "label", "provider", "available", "status", "reason") if k in r}
                            | {"qtd_yoy": None, "coverage": None, "through": None, "estimate_adj": None,
                               "vs_consensus": None, "cumulative": {"dates": [], "yoy": []}})
        if key == "series" and out.get("start"):
            firsts = [r["dates"][0] for r in keep if isinstance(r, dict) and r.get("dates")]
            gone = [r["dates"][0] for r in rows if _feed_row(r) and r.get("dates")]
            if out["start"] in gone and out["start"] not in firsts:  # the default start was a feed line's first date
                out["start"] = min(firsts) if firsts else None
        if key == "metrics" and isinstance(out.get("quarter"), dict):  # QTD: through = the latest row's
            thr = [r["through"] for r in keep if isinstance(r, dict) and r.get("through")]
            out["quarter"] = dict(out["quarter"], through=max(thr) if thr else None)
        out[key] = keep
    head = out.get("headline")
    if isinstance(head, dict):
        m = head.get("metric")
        if _is_feed(m.get("id") if isinstance(m, dict) else m):
            out["headline"] = None
    m = out.get("metric")
    hint = None
    if isinstance(m, dict) and _is_feed(m.get("id")) and "periods" in out:  # a KPI table on a feed metric
        stub = None
        if m.get("available") is False and _public_feed_unavailable(m):
            stub = {k: m[k] for k in ("id", "label", "provider", "kind", "freq", "unit", "history",
                                      "available", "reason", "status") if k in m}
            hint = _metric_reason_note(m["id"], PUBLIC_FEED_REASON)
        out.update(metric=stub, stats=None, periods=[_kpi_only(r) for r in out.get("periods") or []],
                   open=_kpi_only(out.get("open")))
    opts = out.get("options")
    if isinstance(opts, dict) and isinstance(opts.get("metrics"), list):
        out["options"] = dict(opts, metrics=[x for x in opts["metrics"] if not _feed_row(x)])
    if isinstance(out.get("sources"), list):
        out["sources"] = [s for s in out["sources"]
                          if not (isinstance(s, dict) and str(s.get("id") or "").startswith("smf:"))]
    if isinstance(out.get("notes"), list):
        out["notes"] = [n for n in out["notes"] if not _feed_note(n) or n == hint]
    return out


def redact_public(out, groups=()):
    """An ALTD answer as the assistant may see it without the personal opt-in (ai_exposure.REDACT backstop; inside
    such a call the handlers already use only the curated mapping and public rows). An answer the user's own mapping
    built (custom_mapping: true; the overview and its kpi / qtd / trend / inflection) becomes a stub: sec, fixture,
    custom_mapping (still true) and a note, since its name, sector, brands, notes, signals, sources and estimates
    all come from that mapping. Otherwise rows and objects the user typed (manual: true) and entries of the user's
    own mappings (custom: true, as in the catalogue) are removed, and so is every value an imported feed gave (SMF is
    personal; _drop_feeds): its rows and lines (personal: true or a feed_* metric), a headline or KPI estimates built
    on it, its sources (smf:<id>) and notes, and the synthetic mark once nothing synthetic is left."""
    if isinstance(out, dict) and out.get("custom_mapping"):
        return {"sec": out.get("sec"), "fixture": out.get("fixture"), "custom_mapping": True, "notes": [NOTE_CUSTOM],
                "sources": []}
    if not isinstance(out, (dict, list)):
        return out
    red = _strip(_drop_feeds(out) if isinstance(out, dict) else out)
    if isinstance(red, dict) and red.get("synthetic") and \
            not _any_synthetic({k: v for k, v in red.items() if k != "synthetic"}):
        red.pop("synthetic")
    return red


ROUTES_GET = [
    (r"^/api/altd/catalog$", h_catalog),
    (r"^/api/altd/capture/status$", h_capture_status),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)/kpi$", h_kpi),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)/qtd$", h_qtd),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)/trend$", h_trend),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)/inflection$", h_inflection),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)$", h_overview),
]
ROUTES_POST = [
    (r"^/api/altd/capture$", p_capture),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)/manual$", p_manual),
    (r"^/api/altd/([A-Za-z0-9._%\-]+)/mapping$", p_mapping),
]
