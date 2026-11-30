"""ERN — results calendar (B3 first, plus US) — and EVTS — event study with the market model.

ERN
  Official B3 dates come from each company's "Calendário de Eventos Corporativos" (CVM IPE), a form the CVM
  system renders as a PDF with real text: it is fetched once through the document viewer (stored by SHA-256)
  and read with the standard-library PDF reader (sources/cvm_events.py), so it costs nothing. When a calendar
  has no readable text, POST /api/ern/<ticker>/extract asks the AI layer for the dates — opt-in, cost estimate
  first, cached per document and model. Periods without an official date get an estimate: last year's actual
  delivery (DT_RECEB of the same ITR/DFP period) plus 52 weeks, rolled to a business day, labelled
  "estimado". Past releases are the first DT_RECEB of each ITR/DFP (or a press release filed on the same day
  or the day before), with the price reaction on day 0 / +1 / +3 / +5 against the Ibovespa. US: Finnhub
  earnings calendar and EPS surprises; past releases from SEC 8-K item 2.02, whose acceptance time sets day 0.

Timing rule: a release after the close counts on the next session (day 0 = first session after the filing
date). CVM files (IPE, ITR, DFP) carry a date but no time of day, so B3 releases follow a convention — after
the close by default (`timing=amc`); `timing=bmo` puts day 0 on the filing date itself. SEC acceptance times
(UTC, converted to New York time) give amc / bmo / during-market per release.

EVTS
  Market model R_i = α + β·R_m + ε estimated over sessions [−250, −30] before day 0 (only days with trades on
  consecutive sessions), abnormal returns AR = R_i − α − β·R_m, CAR over [−1,+1], [0,+5], [−5,+20] and an
  optional custom window. Aggregation across events: mean CAR, cross-sectional t, Patell Z and BMP
  (Boehmer–Musumeci–Poulsen) t on standardised CARs (forecast-error corrected variance), % positive with a
  sign test, and the average CAR path for the chart. Events: IPE Fato Relevante / Comunicado ao Mercado,
  results releases, dividend ex-dates and dates typed by the user.
"""

import bisect
import contextvars
import json
import math
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import ai, ai_exposure, aidocs, config, docviewer, markets, store
from .calendar_br import is_business_day
from .net import SourceError, now_iso
from .sources import cvm_events

PARSER_VERSION = "v1"
EST = (-250, -30)
MIN_EST = 100
WINDOWS = [(-1, 1), (0, 5), (-5, 20)]
HORIZONS = (0, 1, 3, 5)
RESULT_KINDS = ("ITR", "DFP", "CALL", "EARN")
KIND_PT = {"ITR": "ITR (trimestral)", "DFP": "DFP (anual)", "CALL": "Apresentação de resultados", "AGO": "AGO",
           "AGE": "AGE", "FRE": "Formulário de Referência", "CBGC": "Informe de governança", "REUNIAO": "Reunião com analistas",
           "EN": "Versão em inglês", "OUTRO": "Outro", "EARN": "Resultado (EUA)"}
TIMING_PT = {"amc": "após o fechamento → dia 0 = pregão seguinte", "bmo": "antes da abertura → dia 0 = o próprio pregão",
             "dmh": "durante o pregão → dia 0 = o próprio pregão"}
EVENT_TYPES = {"FR": "Fato Relevante", "CM": "Comunicado ao Mercado", "RES": "Divulgação de resultados",
               "DIV": "Data ex de proventos", "USER": "Datas informadas"}
SURVIVORSHIP = ("Viés de sobrevivência: só entram os tickers informados, negociados hoje; companhias deslistadas, "
                "incorporadas ou que trocaram de código ficam de fora, e eventos que levaram a uma saída da bolsa não aparecem.")


# ================================================================== statistics (pure)

def ols(xs: list[float], ys: list[float]) -> dict:
    """y = α + β·x by least squares; s2 = residual variance with n − 2 degrees of freedom."""
    n = len(xs)
    if n < 3:
        raise ValueError("poucos pontos para a regressão / too few points for the regression")
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        raise ValueError("retorno de mercado sem variação na janela de estimação / market return has no variation in the estimation window")
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = sxy / sxx
    alpha = my - beta * mx
    ssr = sum((y - alpha - beta * x) ** 2 for x, y in zip(xs, ys))
    syy = sum((y - my) ** 2 for y in ys)
    return {"n": n, "alpha": alpha, "beta": beta, "s2": ssr / (n - 2), "mx": mx, "sxx": sxx,
            "r2": 1 - ssr / syy if syy > 0 else None}


def car_variance(fit: dict, rm_window: list[float]) -> float:
    """Variance of a CAR over L event days under the market model, with the estimation-error terms:
    σ²·[L + L²/T + (ΣRm − L·R̄m)²/Sxx]  (Campbell, Lo & MacKinlay, ch. 4)."""
    L, T = len(rm_window), fit["n"]
    return fit["s2"] * (L + L * L / T + (sum(rm_window) - L * fit["mx"]) ** 2 / fit["sxx"])


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1 + aa / c if abs(1 + aa / c) > 1e-300 else 1e-300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1 + aa / c if abs(1 + aa / c) > 1e-300 else 1e-300
        de = d * c
        h *= de
        if abs(de - 1) < 3e-14:
            break
    return h


def _ibeta(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def p_t(t: float | None, df: int) -> float | None:
    """Two-sided p-value of Student's t with df degrees of freedom."""
    if t is None or df < 1 or not math.isfinite(t):
        return None
    return _ibeta(df / 2, 0.5, df / (df + t * t))


def p_norm(z: float | None) -> float | None:
    return None if z is None or not math.isfinite(z) else math.erfc(abs(z) / math.sqrt(2))


def aggregate(cars: list[float], variances: list[float], est_n: list[int]) -> dict:
    """Cross-sectional statistics of event CARs: mean, t (cross-sectional), Patell Z, BMP t, % positive, sign test."""
    n = len(cars)
    out = {"n": n, "mean": None, "median": None, "sd": None, "t": None, "p": None, "patell_z": None, "patell_p": None,
           "bmp_t": None, "bmp_p": None, "pos": None, "sign_z": None, "sign_p": None}
    if not n:
        return out
    mean = sum(cars) / n
    out.update(mean=mean, median=statistics.median(cars), pos=sum(1 for c in cars if c > 0) / n)
    if n >= 2:
        sd = statistics.stdev(cars)
        out["sd"] = sd
        if sd > 0:
            out["t"] = mean / (sd / math.sqrt(n))
            out["p"] = p_t(out["t"], n - 1)
    scar = [c / math.sqrt(v) for c, v in zip(cars, variances) if v and v > 0]
    adj = [(t - 2) / (t - 4) for t in est_n if t > 4]
    if scar and len(adj) == len(scar):
        out["patell_z"] = sum(scar) / math.sqrt(sum(adj))
        out["patell_p"] = p_norm(out["patell_z"])
        if len(scar) >= 2:
            sds = statistics.stdev(scar)
            if sds > 0:
                out["bmp_t"] = (sum(scar) / len(scar)) / (sds / math.sqrt(len(scar)))
                out["bmp_p"] = p_t(out["bmp_t"], len(scar) - 1)
    pos = sum(1 for c in cars if c > 0)
    out["sign_z"] = (pos - 0.5 * n) / math.sqrt(0.25 * n)
    out["sign_p"] = p_norm(out["sign_z"])
    return out


# ================================================================== prices aligned on the benchmark's sessions

class Panel:
    """A security's closes on its benchmark's session calendar (from the security's first close on).

    p: close or None when the security did not trade that session; pf: forward-filled close; rs/rm: daily
    returns of the security (from pf, so 0 on a session without trades and the catch-up on the next trade)
    and of the benchmark; clean[i]: the security traded on sessions i−1 and i (used for estimation)."""

    def __init__(self, stock: dict[str, float], bench: dict[str, float]):
        first = min(stock) if stock else None
        self.dates = [d for d in sorted(bench) if first is not None and d >= first and bench[d]]
        self.p = [stock.get(d) or None for d in self.dates]
        self.m = [bench[d] for d in self.dates]
        self.pf, last = [], None
        for v in self.p:
            last = v if v is not None else last
            self.pf.append(last)
        n = len(self.dates)
        self.rs = [None] + [self.pf[i] / self.pf[i - 1] - 1 if self.pf[i] and self.pf[i - 1] else None for i in range(1, n)]
        self.rm = [None] + [self.m[i] / self.m[i - 1] - 1 for i in range(1, n)]
        self.clean = [False] + [self.p[i] is not None and self.p[i - 1] is not None for i in range(1, n)]

    def day0(self, when: str, timing: str) -> int | None:
        """Index of event day 0: the first session after `when` for after-close events (amc), else the first
        session on or after it."""
        i = bisect.bisect_right(self.dates, when) if timing == "amc" else bisect.bisect_left(self.dates, when)
        return i if i < len(self.dates) else None

    def fit(self, k0: int, est: tuple[int, int] = EST, min_obs: int = MIN_EST) -> tuple[dict | None, str | None]:
        lo, hi = max(1, k0 + est[0]), k0 + est[1]
        idx = [i for i in range(lo, hi + 1) if 0 < i < len(self.dates) and self.clean[i]]
        if len(idx) < min_obs:
            return None, f"estimação curta ({len(idx)} pregões com negócio; mínimo {min_obs})"
        try:
            return ols([self.rm[i] for i in idx], [self.rs[i] for i in idx]), None
        except ValueError as e:
            return None, str(e)

    def ar(self, k0: int, k: int, fit: dict) -> float | None:
        i = k0 + k
        if i < 1 or i >= len(self.dates) or self.rs[i] is None:
            return None
        return self.rs[i] - fit["alpha"] - fit["beta"] * self.rm[i]

    def car(self, k0: int, lo: int, hi: int, fit: dict) -> tuple[float | None, float | None]:
        """(CAR over [lo, hi], its variance) or (None, None) when the window runs past the data."""
        if k0 + lo < 1 or k0 + hi >= len(self.dates):
            return None, None
        ars = [self.ar(k0, k, fit) for k in range(lo, hi + 1)]
        if any(a is None for a in ars):
            return None, None
        return sum(ars), car_variance(fit, [self.rm[k0 + k] for k in range(lo, hi + 1)])

    def reaction(self, k0: int, horizons=HORIZONS) -> dict:
        """Raw and benchmark returns from the close before day 0 to the close of day h, and the excess."""
        out: dict = {"d0": self.dates[k0], "base": self.dates[k0 - 1] if k0 >= 1 else None}
        if k0 < 1 or self.pf[k0 - 1] is None:
            return out
        for h in horizons:
            i = k0 + h
            if i >= len(self.dates) or self.pf[i] is None:
                out[f"r{h}"] = out[f"b{h}"] = out[f"x{h}"] = None
                continue
            r = self.pf[i] / self.pf[k0 - 1] - 1
            b = self.m[i] / self.m[k0 - 1] - 1
            out.update({f"r{h}": r, f"b{h}": b, f"x{h}": r - b})
        return out


def _bench_for(ticker: str) -> str:
    r = markets.route(ticker)
    return "^BVSP" if r is None or r.market in markets.MACRO else "SPY.US" if r.market == "US" else "BTC-USD.CRYPTO"


def _closes(ticker: str, cache: dict) -> tuple[dict[str, float], str]:
    if ticker not in cache:
        from . import stats_api  # lazy: stats_api imports app lazily too
        try:
            cache[ticker] = stats_api.closes(ticker)
        except Exception as e:
            if ticker == "^BVSP":  # no brapi token / index unavailable: the Ibovespa ETF stands in
                cache[ticker] = (stats_api.closes("BOVA11")[0], f"BOVA11 (sem ^BVSP: {e})")
            else:
                raise
    return cache[ticker]


def _panel(ticker: str, cache: dict) -> tuple[Panel, str, str]:
    bench = _bench_for(ticker)
    s, src = _closes(ticker, cache)
    b, bsrc = _closes(bench, cache)
    if bench == "^BVSP":
        label = "BOVA11" if bsrc.startswith("BOVA11") else "Ibovespa"
    else:
        label = bench.split(".")[0]
    return Panel(s, b), label, src


# ================================================================== security resolution

def _security(ticker: str) -> dict:
    """{ticker, market (BR|US), name, cd_cvm | cik, symbol}."""
    t = ticker.upper().strip()
    r = markets.route(t)
    if r is not None:
        if r.market != "US":
            raise ValueError(f"{t}: ERN/EVTS cobrem ações da B3 e dos EUA / {t}: ERN/EVTS cover B3 and US stocks")
        sec = markets.security(r)
        return {"ticker": r.id, "market": "US", "symbol": r.symbol, "name": sec.get("name"), "cik": sec.get("cik")}
    from .app import resolve  # lazy: app imports this module
    sec = resolve(t)
    return {"ticker": sec["ticker"], "market": "BR", "name": sec.get("name"), "cd_cvm": sec.get("cd_cvm"),
            "unresolved": sec.get("unresolved", False)}


def _tickers(q: dict, limit: int = 40) -> list[str]:
    raw = [x for x in re.split(r"[,\s;]+", (q.get("tickers") or "").upper()) if x]
    out = []
    for x in raw:
        if x not in out:
            out.append(x)
    if len(out) > limit:
        raise ValueError(f"no máximo {limit} tickers por consulta / at most {limit} tickers per query")
    return out


# ================================================================== B3: calendars, deliveries, releases

def _cal_key(sha: str) -> str:
    return f"ern:cal:{PARSER_VERSION}:{sha}"


def _ai_best_key(sha: str) -> str:
    return f"ern:calai:best:{sha}"


def calendar_filings(cd_cvms, today: date | None = None) -> dict[str, list[dict]]:
    """Latest calendar filing per reference year for each company (IPE files of last, this and next year)."""
    today = today or date.today()
    rows: dict[str, list[dict]] = {}
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            got = cvm_events.ipe(cd_cvms, y)
        except SourceError:
            continue
        for cd, rs in got.items():
            rows.setdefault(cd, []).extend(r for r in rs if r["category"] == cvm_events.CALENDAR)
    out: dict[str, list[dict]] = {}
    for cd, rs in rows.items():
        best: dict[str, dict] = {}
        for r in rs:
            ry = (r["reference"] or r["delivered"])[:4]
            key = (int(r["version"] or 1), r["delivered"], r["protocol"])
            if ry not in best or key > best[ry]["_k"]:
                best[ry] = {**r, "_k": key, "ref_year": int(ry)}
        out[cd] = [{k: v for k, v in b.items() if k != "_k"} for b in sorted(best.values(), key=lambda b: b["ref_year"])]
    return out


def read_calendar(filing: dict) -> dict:
    """Parsed calendar for one filing: fetched through the document viewer, read from the PDF text (cached per
    SHA-256), or — when the PDF has no readable text — the AI extraction if one was run for that document.

    For the model without the user's permission (ai_exposure.history_free): the document is downloaded and parsed now,
    with no cache read or written (viewer, ern:cal) and no AI extraction (ern:calai: the user ran it) — the answer is
    the same whatever the user read or extracted before."""
    if ai_exposure.history_free():
        stamp, data = docviewer.fetch_transient(filing["link"])
        parsed = _parse_calendar(stamp["kind"], data)
        return {**parsed, "sha": stamp["sha256"], "kind": stamp["kind"],
                "status": "ok" if parsed.get("events") else "sem texto", "fetched_at": None}
    stamp = docviewer.fetch(filing["link"])
    sha, kind = stamp["sha256"], stamp["kind"]
    hit = store.kv_get(_cal_key(sha))
    if hit:
        parsed = json.loads(hit)
    else:
        parsed = _parse_calendar(kind, (docviewer._folder() / f"{sha}.{kind}").read_bytes())
        store.kv_set(_cal_key(sha), json.dumps(parsed, ensure_ascii=False))
    status = "ok" if parsed.get("events") else "sem texto"
    if not parsed.get("events"):
        ai_hit = store.kv_get(_ai_best_key(sha))
        if ai_hit:
            a = json.loads(ai_hit)
            parsed = {**parsed, "events": a["events"], "reference_year": a.get("reference_year") or parsed.get("reference_year"),
                      "parser": f"IA ({a.get('model')})"}
            status = "ia"
    return {**parsed, "sha": sha, "kind": kind, "status": status, "fetched_at": stamp.get("fetched_at")}


def _parse_calendar(kind: str, data: bytes) -> dict:
    if kind == "pdf":
        parsed = cvm_events.calendar_from_pdf(data)
    elif kind in ("html", "txt", "xml"):
        text = aidocs.html_text(data) if kind != "txt" else data.decode("utf-8", "replace")
        items = [(1, -float(i), 0.0, ln) for i, ln in enumerate(text.splitlines())]
        parsed = cvm_events.parse_calendar(items)
    else:
        parsed = {"events": [], "reference_year": None, "company": None, "changes": []}
    parsed["parser"] = "pdftext" if kind == "pdf" else kind
    return parsed


def _calendars(cd_cvms, today: date) -> dict[str, list[dict]]:
    """{cd_cvm: [filing + parsed calendar]} — documents fetched in parallel (first time only)."""
    filings = calendar_filings(cd_cvms, today)
    jobs = [(cd, f) for cd, fs in filings.items() for f in fs if f["ref_year"] >= today.year - 1]

    def one(job):
        cd, f = job
        try:
            return cd, {**f, **read_calendar(f)}
        except Exception as e:
            return cd, {**f, "status": "erro", "error": str(e), "events": []}

    out: dict[str, list[dict]] = {cd: [] for cd in filings}
    if config.MODE == "fixtures":
        return out
    with ThreadPoolExecutor(max_workers=4) as pool:
        # each job runs in a copy of this context: ai_exposure.history_free (a model call) reaches read_calendar
        for fut in [pool.submit(contextvars.copy_context().run, one, job) for job in jobs]:
            cd, c = fut.result()
            out[cd].append(c)
    return out


def b3_releases(cd: str, first_year: int, last_year: int, ipe_rows: list[dict] | None = None) -> list[dict]:
    """Past ITR/DFP releases delivered from first_year to last_year: first DT_RECEB of each period; a press release
    (IPE "Dados Econômico-Financeiros") filed the same day or the day before moves the release date earlier and
    becomes the linked document."""
    dels = cvm_events.deliveries({cd}, first_year, last_year).get(cd, [])
    press = [r for r in (ipe_rows or []) if r["category"].startswith("Dados Econ")]
    out = []
    for d in dels:
        filed = d["filed"]
        lo = (date.fromisoformat(filed) - timedelta(days=1)).isoformat()
        cands = [r for r in press if lo <= r["delivered"] <= filed and ("Press" in r["type"] or "Demonstra" in r["type"])]
        pr = sorted((r for r in cands if "Press" in r["type"]), key=lambda r: r["delivered"])
        dfs = sorted((r for r in cands if "Demonstra" in r["type"]), key=lambda r: r["delivered"])
        release = min([filed] + [r["delivered"] for r in pr])
        doc = (pr or dfs or [None])[0]
        out.append({**d, "kind": d["doc"], "period_end": d["dt_refer"], "period": cvm_events.qlabel(d["dt_refer"]),
                    "release": release, "early_press": release < filed, "link": doc["link"] if doc else None,
                    "doc_title": (doc["subject"] or doc["type"]) if doc else None})
    return out


def _roll(d: date) -> date:
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def estimate_dates(deliveries: list[dict], today: date, horizon_days: int, official: set[tuple[str, str]],
                   overdue_days: int = 10) -> list[dict]:
    """Periods with no delivery yet and no official date: same period one year earlier + 52 weeks (keeps the
    weekday), rolled forward to a business day. Kept when within [today − overdue_days, today + horizon]."""
    done = {(d["doc"], d["dt_refer"]) for d in deliveries}
    out = []
    for d in deliveries:
        try:
            ref = date.fromisoformat(d["dt_refer"])
            nxt = ref.replace(year=ref.year + 1).isoformat()
        except ValueError:  # 29 Feb
            nxt = date(ref.year + 1, ref.month, 28).isoformat()
        if (d["doc"], nxt) in done or (d["doc"], nxt) in official:
            continue
        est = _roll(date.fromisoformat(d["filed"]) + timedelta(days=364))
        if today - timedelta(days=overdue_days) <= est <= today + timedelta(days=horizon_days):
            out.append({"kind": d["doc"], "period_end": nxt, "period": cvm_events.qlabel(nxt), "date": est.isoformat(),
                        "status": "estimado", "basis": f"{d['doc']} {cvm_events.qlabel(d['dt_refer'])} entregue em {d['filed']} + 52 semanas",
                        "overdue": est < today})
    return out


def _b3_upcoming(cd: str, cals: list[dict], dels: list[dict], today: date, horizon: int, kinds) -> tuple[list[dict], list[dict]]:
    """(upcoming events, calendar summaries) for one company."""
    end = today + timedelta(days=horizon)
    done = {(d["doc"], d["dt_refer"]): d for d in dels}
    official: dict[tuple, dict] = {}
    summaries = []
    for c in sorted(cals, key=lambda c: (c.get("ref_year") or 0, c.get("delivered") or "")):
        summaries.append({"ref_year": c.get("ref_year"), "version": c.get("version"), "delivered": c.get("delivered"),
                          "link": c.get("link"), "sha": c.get("sha"), "kind": c.get("kind"), "status": c.get("status"),
                          "parser": c.get("parser"), "events": len(c.get("events") or []), "error": c.get("error"),
                          "changes": c.get("changes") or []})
        for e in c.get("events") or []:
            key = (e["kind"], e.get("period_end") or "", e.get("label") or "")
            official[key] = {**e, "status": "oficial", "source": f"Calendário {c.get('ref_year')} v{c.get('version')} "
                             f"(entregue {c.get('delivered')})", "link": c.get("link")}
    out = []
    for (kind, pend, _), e in official.items():
        if kind not in kinds:
            continue
        checkable = kind in ("ITR", "DFP") and pend
        if checkable and (kind, pend) in done:
            continue  # already delivered
        d = date.fromisoformat(e["date"])
        # A past ITR/DFP date with no delivery yet stays listed for 10 days as overdue; other kinds cannot be checked.
        if (today - timedelta(days=10) if checkable else today) <= d <= end:
            out.append({**e, "overdue": d < today})
    official_periods = {(k, p) for (k, p, _) in official if k in ("ITR", "DFP") and p}
    if "ITR" in kinds or "DFP" in kinds:
        out += [e for e in estimate_dates(dels, today, horizon, official_periods) if e["kind"] in kinds]
    return out, summaries


# ================================================================== US: Finnhub + SEC 8-K item 2.02

def _us_dst(d: date) -> bool:
    second_sun_mar = date(d.year, 3, 8 + (6 - date(d.year, 3, 8).weekday()) % 7)
    first_sun_nov = date(d.year, 11, 1 + (6 - date(d.year, 11, 1).weekday()) % 7)
    return second_sun_mar <= d < first_sun_nov


def ny_time(acceptance_utc: str) -> tuple[str, str, str]:
    """SEC acceptanceDateTime (UTC) -> (New York date, HH:MM, timing amc|bmo|dmh)."""
    dt = datetime.fromisoformat(acceptance_utc.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone(timezone.utc) + timedelta(hours=-4 if _us_dst(dt.date()) else -5)
    hm = local.hour * 60 + local.minute
    timing = "bmo" if hm < 9 * 60 + 30 else "amc" if hm >= 16 * 60 else "dmh"
    return local.date().isoformat(), f"{local:%H:%M}", timing


def us_releases(cik: int, since: str) -> list[dict]:
    from .sources import edgar
    s, _ = edgar.submissions(int(cik))
    r = (s.get("filings") or {}).get("recent") or {}
    out = []
    for i, form in enumerate(r.get("form") or []):
        if form != "8-K" or "2.02" not in (r.get("items") or [""] * (i + 1))[i]:
            continue
        acc = (r.get("acceptanceDateTime") or [""] * (i + 1))[i]
        if not acc:
            continue
        day, hm, timing = ny_time(acc)
        if day < since:
            continue
        doc = r["primaryDocument"][i]
        link = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{r['accessionNumber'][i].replace('-', '')}/{doc}" if doc else None
        out.append({"kind": "EARN", "release": day, "time": hm, "timing": timing, "link": link, "doc_title": "8-K item 2.02"})
    return sorted(out, key=lambda x: x["release"])


def _finnhub(path: str, params: dict, ttl: float):
    from .sources import finnhub
    return finnhub._get(path, params, ttl)


def _us_period(release: str) -> str:
    """Calendar quarter end at least 7 days before the release (fiscal quarters that end mid-month are approximate)."""
    d = date.fromisoformat(release) - timedelta(days=7)
    q = (d.month - 1) // 3
    end = date(d.year, 3 * q, {3: 31, 6: 30, 9: 30, 12: 31}[3 * q]) if q else date(d.year - 1, 12, 31)
    return end.isoformat()


# ================================================================== ERN handlers

def _kinds(q: dict) -> tuple[str, ...]:
    if q.get("kinds"):
        return tuple(k.strip().upper() for k in q["kinds"].split(",") if k.strip())
    # "EN" (English versions, same dates as the originals) only on request
    return tuple(k for k in KIND_PT if k != "EN") if q.get("all") in ("1", "true") else RESULT_KINDS


def h_ern(q: dict) -> dict:
    from . import brapifirst
    from .sources import brapi_news

    portfolio = not brapi_news.public_scope(q)
    if portfolio:
        tickers = brapifirst.scope_tickers({**q, "tickers": q.get("symbols") or q.get("tickers")})[0]
    else:
        tickers = _tickers({**q, "tickers": q.get("symbols") or q.get("tickers")})
    legacy = {**q, "tickers": ",".join(tickers)}
    def fallback():
        if not portfolio:
            return _legacy_ern(legacy)
        parts = [_legacy_ern({**legacy, "tickers": ",".join(tickers[i:i + 40])})
                 for i in range(0, len(tickers), 40)]
        out = {**parts[0]}
        out["rows"] = sorted((r for part in parts for r in part["rows"]),
                             key=lambda r: (r["date"], r["ticker"], r["kind"]))
        for key in ("last", "errors", "warnings"):
            out[key] = {k: v for part in parts for k, v in part[key].items()}
        return out

    international = [t for t in tickers if markets.route(t)]
    domestic = [t for t in tickers if t not in international]
    if q.get("today") or q.get("all") in ("1", "true") or (international and not domestic):
        return fallback()
    today = date.today()
    days = max(1, min(int(q.get("days") or 90), 400))
    params = {**q, "symbols": ",".join(tickers), "from": q.get("from") or today.isoformat(),
              "to": q.get("to") or (today + timedelta(days=days)).isoformat()}

    def primary():
        batches = [domestic[i:i + 20] for i in range(0, len(domestic), 20)] or [[]]
        results = {}
        for symbols in batches:
            page = int(q.get("page") or 1)
            while True:
                data = brapi_news.request("stocks/earnings-calendar",
                                          {**params, "symbols": ",".join(symbols), "page": page}, brapi_news.EARNINGS)
                results.update((event["id"], event) for event in data["results"])
                if q.get("page") or q.get("limit") or not data["pagination"]["hasMore"]:
                    break
                page += 1
        data = {**data, "results": list(results.values())}
        rows, last = [], {}
        kinds = _kinds(q)
        for event in data["results"]:
            kind = "DFP" if event["fiscalPeriod"] == "FY" else "ITR"
            links = event.get("links") or {}
            events = [(kind, event["date"]), ("CALL", event.get("callDate"))]
            for ticker in event["tickers"] or [event["issuerCode"]]:
                if tickers and ticker not in tickers:
                    continue
                period = f'{event["fiscalPeriod"]} {event["fiscalYear"]}'
                if event.get("reportedDate") and event["reportedDate"] > (last.get(ticker, {}).get("date") or ""):
                    last[ticker] = {"date": event["reportedDate"], "period": period, "kind": kind}
                for event_kind, day in events:
                    if event_kind in kinds and day and params["from"] <= day <= params["to"]:
                        rows.append({"ticker": ticker, "name": event["companyName"], "market": "BR",
                                     "kind": event_kind, "date": day, "period": period,
                                     "days": (date.fromisoformat(day) - today).days, "source": "brapi",
                                     "status": "estimado" if event["dateStatus"] == "estimated" else "oficial",
                                     "overdue": event["status"] == "overdue",
                                     "link": links.get("document") or links.get("calendar")})
        auxiliary = {"errors": {}, "warnings": {}, "notes": []}
        if international:
            auxiliary = _legacy_ern({**legacy, "tickers": ",".join(international)})
            rows.extend(auxiliary["rows"])
            last.update(auxiliary["last"])
        rows.sort(key=lambda r: (r["date"], r["ticker"], r["kind"]))
        return {**data, "today": today.isoformat(), "days": days, "kinds": list(kinds), "rows": rows,
                "last": last, "errors": auxiliary["errors"], "warnings": auxiliary["warnings"], "kind_names": KIND_PT,
                "generated_at": data.get("requestedAt") or now_iso(), "notes": auxiliary["notes"]}

    return brapifirst.prefer(primary, fallback, what="earnings calendar",
                             usable=lambda out: bool(out["results"]) or any(q.get(k) for k in brapi_news.EARNINGS))


def _legacy_ern(q: dict) -> dict:
    """GET /api/ern?tickers=PETR4,VALE3,AAPL.US&days=90[&kinds=ITR,DFP,CALL|&all=1] — upcoming results dates."""
    tickers = _tickers(q)
    if not tickers:
        raise ValueError("informe tickers (a interface manda as listas do W) / provide tickers (the UI sends the lists from W)")
    days = max(1, min(int(q.get("days") or 90), 400))
    kinds = _kinds(q)
    today = date.fromisoformat(q["today"]) if q.get("today") else date.today()
    secs, errors, warnings = {}, {}, {}
    for t in tickers:
        try:
            secs[t] = _security(t)
        except Exception as e:
            errors[t] = str(e)
    br = {t: s for t, s in secs.items() if s["market"] == "BR"}
    for t, s in list(br.items()):
        if not s.get("cd_cvm"):
            errors[t] = "sem código CVM (não é companhia aberta brasileira ou cadastro indisponível)"
            del br[t]
    cds = {s["cd_cvm"] for s in br.values()}
    rows, last = [], {}
    if cds:
        cals = _calendars(cds, today)
        dels = cvm_events.deliveries(cds, today.year - 1, today.year)
        for t, s in br.items():
            cd = s["cd_cvm"]
            up, summ = _b3_upcoming(cd, cals.get(cd, []), dels.get(cd, []), today, days, kinds)
            rows += [{**e, "ticker": t, "name": s.get("name"), "market": "BR",
                      "days": (date.fromisoformat(e["date"]) - today).days} for e in up]
            if dels.get(cd):
                ld = max(dels[cd], key=lambda d: d["filed"])
                last[t] = {"date": ld["filed"], "period": cvm_events.qlabel(ld["dt_refer"]), "kind": ld["doc"]}
            if not summ:
                warnings[t] = "sem Calendário de Eventos Corporativos no IPE recente — só datas estimadas"
            elif all(c["status"] not in ("ok", "ia") for c in summ):
                warnings[t] = "calendário sem texto legível — use 'Extrair com IA' em ERN " + t
    for t, s in secs.items():
        if s["market"] != "US":
            continue
        try:
            up, lr = _us_upcoming(s, today, days)
            rows += [{**e, "ticker": t, "name": s.get("name"), "market": "US",
                      "days": (date.fromisoformat(e["date"]) - today).days} for e in up]
            if lr:
                last[t] = lr
        except Exception as e:
            errors[t] = str(e)
    rows.sort(key=lambda r: (r["date"], r["ticker"], r["kind"]))
    return {"today": today.isoformat(), "days": days, "kinds": list(kinds), "rows": rows, "last": last, "errors": errors,
            "warnings": warnings, "kind_names": KIND_PT, "generated_at": now_iso(),
            "notes": ["Datas oficiais: Calendário de Eventos Corporativos (CVM IPE), lido do PDF do formulário.",
                      "Estimado: entrega do mesmo período no ano anterior (DT_RECEB) + 52 semanas, no dia útil seguinte se cair em feriado.",
                      "EUA: Finnhub (calendário de resultados); sem chave, estimado pelas datas dos 8-K item 2.02."]}


def _us_upcoming(s: dict, today: date, days: int) -> tuple[list[dict], dict | None]:
    end = today + timedelta(days=days)
    out, err = [], None
    if config.FINNHUB_API_KEY:
        try:
            cal = _finnhub("/calendar/earnings", {"symbol": s["symbol"], "from": today.isoformat(), "to": end.isoformat()}, 6 * 3600)
            for e in (cal or {}).get("earningsCalendar") or []:
                if not e.get("date"):
                    continue
                out.append({"kind": "EARN", "date": e["date"], "status": "finnhub", "hour": e.get("hour") or None,
                            "period": f"Q{e.get('quarter')} {e.get('year')}" if e.get("quarter") else None,
                            "eps_est": e.get("epsEstimate"), "rev_est": e.get("revenueEstimate"),
                            "source": "Finnhub", "overdue": False})
        except SourceError as e:
            err = str(e)
    rel = us_releases(s["cik"], (today - timedelta(days=500)).isoformat()) if s.get("cik") else []
    if not out:
        for r in rel:
            est = _roll(date.fromisoformat(r["release"]) + timedelta(days=364))
            if today <= est <= end:
                out.append({"kind": "EARN", "date": est.isoformat(), "status": "estimado", "hour": r["timing"],
                            "basis": f"8-K item 2.02 de {r['release']} + 52 semanas", "source": "SEC EDGAR",
                            "overdue": False, "note": err})
    last = {"date": rel[-1]["release"], "period": None, "kind": "EARN", "time": rel[-1]["time"]} if rel else None
    return out, last


def h_ern_ticker(q: dict, ticker: str) -> dict:
    """GET /api/ern/<ticker>?years=5&timing=amc|bmo&days=180 — upcoming dates, calendars and past releases with
    the price reaction on day 0/+1/+3/+5 against the benchmark."""
    s = _security(ticker)
    today = date.fromisoformat(q["today"]) if q.get("today") else date.today()
    years = max(1, min(int(q.get("years") or 5), 10))
    days = max(1, min(int(q.get("days") or 180), 400))
    timing_q = (q.get("timing") or "").lower() or None
    if timing_q and timing_q not in TIMING_PT:
        raise ValueError("timing ∈ amc, bmo, dmh")
    out = {"ticker": s["ticker"], "name": s.get("name"), "market": s["market"], "today": today.isoformat(),
           "years": years, "kind_names": KIND_PT, "timing_names": TIMING_PT, "notes": [], "errors": []}
    first = today.year - years + 1
    if s["market"] == "BR":
        cd = s.get("cd_cvm")
        if not cd:
            raise LookupError(f"{s['ticker']} sem código CVM (não é companhia aberta brasileira ou cadastro indisponível) / {s['ticker']} has no CVM code (not a Brazilian listed company or registry unavailable)")
        out["cd_cvm"] = cd
        cals = _calendars({cd}, today).get(cd, [])
        ipe_rows = []
        for y in range(first, today.year + 1):
            try:
                ipe_rows += cvm_events.ipe({cd}, y).get(cd, [])
            except SourceError as e:
                out["errors"].append(f"IPE {y}: {e}")
        rel = [r for r in b3_releases(cd, first, today.year, ipe_rows) if r["release"] >= f"{first}-01-01"]
        up, summ = _b3_upcoming(cd, cals, cvm_events.deliveries({cd}, today.year - 1, today.year).get(cd, []), today, days,
                                tuple(k for k in KIND_PT if k != "EN"))
        out["upcoming"] = sorted(({**e, "days": (date.fromisoformat(e["date"]) - today).days} for e in up), key=lambda e: e["date"])
        out["calendars"] = summ
        timing = timing_q or "amc"
        for r in rel:
            r["timing"] = timing
        out["timing"] = timing
        out["notes"] += ["Arquivos da CVM (IPE, ITR, DFP) só têm a data da entrega, sem hora: a regra de dia 0 é uma convenção "
                         f"— {TIMING_PT[timing]}. A janela −1/+1 da EVTS cobre os dois casos.",
                         "Data de divulgação = primeira entrega (DT_RECEB, versão 1) do ITR/DFP, ou o press-release do mesmo "
                         "dia ou da véspera quando houver."]
    else:
        if not s.get("cik"):
            raise LookupError(f"{s['ticker']}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {s['ticker']}: CIK not found (set SEC_USER_AGENT in SOURCES)")
        rel = us_releases(s["cik"], f"{first}-01-01")
        for r in rel:
            r["period_end"] = _us_period(r["release"])
            r["period"] = r["period_end"][:7]
            if timing_q:
                r["timing"] = timing_q
        up, _ = _us_upcoming(s, today, days)
        out["upcoming"] = [{**e, "days": (date.fromisoformat(e["date"]) - today).days} for e in up]
        out["calendars"] = []
        out["timing"] = timing_q or "sec"
        if config.FINNHUB_API_KEY:
            try:
                surprises = _finnhub("/stock/earnings", {"symbol": s["symbol"]}, 6 * 3600) or []
                for sp in surprises:
                    per = sp.get("period")
                    if not per:
                        continue
                    m = min(rel, key=lambda r: abs((date.fromisoformat(r["release"]) - date.fromisoformat(per)).days - 30), default=None)
                    if m and 5 <= (date.fromisoformat(m["release"]) - date.fromisoformat(per)).days <= 100:
                        m.update(eps_actual=sp.get("actual"), eps_est=sp.get("estimate"), surprise_pct=sp.get("surprisePercent"),
                                 period=f"Q{sp.get('quarter')} {sp.get('year')}", period_end=per)
            except SourceError as e:
                out["errors"].append(str(e))
        out["notes"] += ["Divulgações passadas: 8-K item 2.02 da SEC; o horário de aceitação (convertido para Nova York) define "
                         "o dia 0 — após 16:00 conta no pregão seguinte, antes de 9:30 no próprio dia.",
                         "Surpresa de LPA (últimos 4 trimestres) e próximas datas: Finnhub."]
    # price reaction
    cache: dict = {}
    try:
        pan, blabel, src = _panel(s["ticker"], cache)
        out["bench"], out["price_source"] = blabel, src
    except Exception as e:
        pan = None
        out["errors"].append(f"preços: {e}")
    hist = []
    for r in rel:
        row = {k: v for k, v in r.items() if k not in ("id_doc",)}
        if pan is not None:
            k0 = pan.day0(r["release"], r["timing"])
            if k0 is not None and k0 >= 1:
                row.update(pan.reaction(k0))
                kf = bisect.bisect_left(pan.dates, r["release"])
                if r["timing"] == "amc" and kf < len(pan.dates) and pan.dates[kf] == r["release"] and kf >= 1 and pan.pf[kf - 1]:
                    rf = pan.pf[kf] / pan.pf[kf - 1] - 1
                    row["x_filing"] = rf - (pan.m[kf] / pan.m[kf - 1] - 1)
        hist.append(row)
    hist.sort(key=lambda r: r["release"], reverse=True)
    out["history"] = hist
    out["stats"] = _ern_stats(hist)
    return out


def _ern_stats(hist: list[dict]) -> dict:
    st = {}
    for h in HORIZONS:
        xs = [r[f"x{h}"] for r in hist if r.get(f"x{h}") is not None]
        st[f"x{h}"] = {"n": len(xs), "mean": sum(xs) / len(xs) if xs else None,
                       "mean_abs": sum(abs(x) for x in xs) / len(xs) if xs else None,
                       "pos": sum(1 for x in xs if x > 0) / len(xs) if xs else None}
    pairs = [(r["x_filing"], r["x0"]) for r in hist if r.get("x_filing") is not None and r.get("x0") is not None]
    st["pre_share"] = sum(1 for a, b in pairs if abs(a) > abs(b)) / len(pairs) if pairs else None
    st["pre_n"] = len(pairs)
    lags = [(date.fromisoformat(r["release"]) - date.fromisoformat(r["period_end"])).days for r in hist
            if r.get("period_end") and r.get("release")]
    st["lag_median"] = statistics.median(lags) if lags else None
    return st


# ------------------------------------------------------------------ AI extraction (opt-in)

CAL_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["reference_year", "events"],
    "properties": {
        "reference_year": {"type": "integer"},
        "events": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["kind", "period_end", "date", "label"],
            "properties": {
                "kind": {"type": "string", "enum": ["DFP", "ITR", "CALL", "AGO", "AGE", "FRE", "CBGC", "REUNIAO", "EN", "OUTRO"]},
                "period_end": {"type": "string"}, "date": {"type": "string"}, "label": {"type": "string"}}}}}}
CAL_PROMPT = """Este documento é o "Calendário Anual de Eventos Corporativos" de uma companhia aberta brasileira (CVM).
Liste cada data programada como um evento:
- kind: DFP (demonstrações financeiras anuais), ITR (informações trimestrais), CALL (apresentação pública / teleconferência de resultados), AGO, AGE, FRE (formulário de referência), CBGC (informe do código de governança), REUNIAO (reunião pública com analistas), EN (versões traduzidas para o inglês), OUTRO;
- period_end: fim do período a que o resultado se refere em AAAA-MM-DD (ex.: 3º trimestre de 2026 → 2026-09-30; exercício findo em 31/12/2025 → 2025-12-31), ou "" quando não se aplica;
- date: a data programada em AAAA-MM-DD;
- label: o texto da linha, resumido.
reference_year: o ano de referência do calendário. Use só o que está no documento; ignore a seção "Alterações efetuadas"."""


def _ai_key(sha: str, model: str) -> str:
    return f"ern:calai:{PARSER_VERSION}:{model}:{sha}"


def h_extract(body: dict, ticker: str) -> dict:
    """POST /api/ern/<ticker>/extract {link?, confirm?, model?} — AI reading of a calendar document.

    Without confirm: the cost estimate only (token count, no tokens spent). With confirm: one Messages call with a
    JSON-schema answer, cached per document SHA-256 and model (a cached answer is returned at no cost)."""
    s = _security(ticker)
    if s["market"] != "BR" or not s.get("cd_cvm"):
        raise ValueError("extração por IA só para calendários da CVM (ações da B3) / AI extraction only for CVM calendars (B3 stocks)")
    today = date.today()
    filings = calendar_filings({s["cd_cvm"]}, today).get(s["cd_cvm"], [])
    link = body.get("link")
    if link:
        if not any(f["link"] == link for f in filings):
            raise ValueError("documento não é um Calendário de Eventos Corporativos desta companhia / document is not a Corporate Events Calendar of this company")
        filing = next(f for f in filings if f["link"] == link)
    else:
        if not filings:
            raise LookupError(f"{s['ticker']} sem Calendário de Eventos Corporativos no IPE recente / {s['ticker']} has no Corporate Events Calendar in recent IPE filings")
        filing = min(filings, key=lambda f: abs(f["ref_year"] - today.year))
    stamp = docviewer.fetch(filing["link"])
    sha, kind = stamp["sha256"], stamp["kind"]
    st = ai.settings()
    model = body.get("model") or st["model"]
    if model not in ai.PRICES:
        raise ValueError(f"modelo desconhecido: {model} / unknown model: {model}")
    base = {"ticker": s["ticker"], "sha": sha, "kind": kind, "link": filing["link"], "ref_year": filing["ref_year"],
            "version": filing["version"], "model": model}
    hit = store.kv_get(_ai_key(sha, model))
    if hit and not body.get("refresh"):
        return {**base, **json.loads(hit), "cached": True, "cost": 0.0}
    block, info = aidocs._doc(sha, kind, f"Calendário de eventos {s['ticker']} {filing['ref_year']}")
    block.pop("citations", None)  # structured output and citations do not mix
    messages = [{"role": "user", "content": [block, {"type": "text", "text": CAL_PROMPT}]}]
    if not body.get("confirm"):
        n = ai.count_tokens({"model": model, "messages": messages})
        return {**base, **info, "estimate": True, "tokens": n, "est_usd": aidocs._price_estimate(model, n, 1500),
                "cached": False, "spent_today": round(ai.spent(), 4), "budget_usd": st["budget_usd"]}
    req = {**ai.base_body(model, "low", 8000), "messages": messages}
    req["output_config"] = {**req["output_config"], "format": {"type": "json_schema", "schema": CAL_SCHEMA}}
    msg = ai.call("ern_calendar", req, ref=sha)
    if msg.get("stop_reason") == "refusal":
        raise ValueError("o modelo recusou ler este documento / the model refused to read this document")
    try:
        d = json.loads(ai.text_of(msg))
    except ValueError:
        raise ValueError("a IA não devolveu JSON válido / the AI did not return valid JSON") from None
    events = []
    for e in d.get("events") or []:
        when = e.get("date") or ""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", when):
            continue
        pend = e.get("period_end") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.get("period_end") or "") else None
        events.append({"kind": e.get("kind") or "OUTRO", "period_end": pend, "period": cvm_events.qlabel(pend) if pend else None,
                       "date": when, "label": (e.get("label") or "")[:200], "section": None})
    res = {"events": events, "reference_year": d.get("reference_year"), "generated_at": now_iso(),
           "model_used": msg.get("model"), "note": ai.NOTE_AI}
    store.kv_set(_ai_key(sha, model), json.dumps(res, ensure_ascii=False))
    store.kv_set(_ai_best_key(sha), json.dumps({**res, "model": model}, ensure_ascii=False))
    return {**base, **res, "cached": False, "cost": round(msg["_cost"], 4)}


# ================================================================== EVTS

def _pair(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*\[?\s*([+-]?\d+)\s*[,:;]\s*([+-]?\d+)\s*\]?\s*", text or "")
    if not m:
        raise ValueError("janela no formato inicio,fim (ex.: -2,10) / window in the format start,end (e.g. -2,10)")
    lo, hi = int(m.group(1)), int(m.group(2))
    if lo > hi:
        raise ValueError("janela inválida: início depois do fim / invalid window: start after end")
    return lo, hi


def _window(text: str | None) -> tuple[int, int] | None:
    """Custom event window, e.g. "-2,10" → (−2, 10)."""
    if not text:
        return None
    lo, hi = _pair(text)
    if hi - lo > 120 or lo < -120 or hi > 250:
        raise ValueError("janela do evento de até 120 pregões, entre −120 e +250 / event window of up to 120 sessions, between −120 and +250")
    return lo, hi


def _est_window(text: str | None) -> tuple[int, int]:
    if not text:
        return EST
    lo, hi = _pair(text)
    if lo < -1500 or hi - lo < 40:
        raise ValueError("janela de estimação com pelo menos 40 pregões, a no máximo 1500 do evento / estimation window of at least 40 sessions, at most 1500 before the event")
    return lo, hi


def wlabel(w: tuple[int, int]) -> str:
    return f"[{w[0]:+d},{w[1]:+d}]".replace("+0,", "0,").replace(",+0]", ",0]")


def _events_for(sec: dict, types: list[str], since: str, until: str, user: dict[str, list[str]], ipe_rows: list[dict],
                dividends: list[dict]) -> list[dict]:
    """Raw events (before day-0 mapping) of one security."""
    out = []
    us = sec["market"] == "US"
    for t in types:
        if t in ("FR", "CM") and not us:
            cat = EVENT_TYPES[t]
            for r in ipe_rows:
                # Re-filings ("RE - Reapresentação…") correct an earlier document: not a new event.
                if r["category"] == cat and since <= r["delivered"] <= until and not r.get("presentation", "").startswith("RE"):
                    out.append({"type": t, "date": r["delivered"], "timing": None, "subject": r["subject"] or r["type"] or cat,
                                "link": r["link"]})
        elif t == "RES":
            if us:
                rel = us_releases(sec["cik"], since) if sec.get("cik") else []
                out += [{"type": t, "date": r["release"], "timing": r["timing"], "subject": f"8-K 2.02 {r['time']} NY",
                         "link": r["link"]} for r in rel if r["release"] <= until]
            elif sec.get("cd_cvm"):
                for r in b3_releases(sec["cd_cvm"], int(since[:4]), int(until[:4]), ipe_rows):
                    if since <= r["release"] <= until:
                        out.append({"type": t, "date": r["release"], "timing": None,
                                    "subject": f"{r['kind']} {r['period']}" + (" (press-release na véspera)" if r["early_press"] else ""),
                                    "link": r["link"]})
        elif t == "DIV":
            for dv in dividends:
                d = dv.get("ex_date") or ""
                if since <= d <= until:
                    # brapi's date is the last day with rights (ex day = next session); Tiingo's is the ex day itself
                    out.append({"type": t, "date": d, "timing": "bmo" if us else "amc",
                                "subject": f"{dv.get('label') or 'provento'} {dv.get('rate')}", "link": None})
        elif t == "USER":
            for d in user.get(sec["ticker"], []) + user.get("*", []):
                out.append({"type": t, "date": d, "timing": None, "subject": "data informada", "link": None})
    return out


def run_study(per_ticker: dict[str, tuple[Panel, list[dict]]], windows: list[tuple[int, int]], est: tuple[int, int],
              gap: int, timing: str, path: tuple[int, int], min_obs: int = MIN_EST) -> dict:
    """Event study over prepared panels and raw events: day-0 mapping, merging of nearby events, market-model fit,
    CARs, aggregation and the average path. Pure (no I/O)."""
    rows, kept = [], []
    merged_n = dropped_n = 0
    for ticker, (pan, evs) in per_ticker.items():
        mapped = []
        for e in evs:
            tm = e.get("timing") or timing
            k0 = pan.day0(e["date"], tm)
            if k0 is None:
                rows.append({**e, "ticker": ticker, "timing": tm, "status": "descartado", "reason": "sem pregão depois da data"})
                dropped_n += 1
                continue
            mapped.append((k0, {**e, "timing": tm}))
        mapped.sort(key=lambda x: (x[0], x[1]["date"]))
        groups: list[list] = []
        for k0, e in mapped:
            if groups and k0 - groups[-1][0] <= gap:
                groups[-1][1].append(e)  # same day 0, or within `gap` sessions of the group's first event
                merged_n += 1
            else:
                groups.append([k0, [e]])
        ks = [g[0] for g in groups]
        for k0, es in groups:
            e = es[0]
            row = {"ticker": ticker, "type": e["type"], "date": e["date"], "timing": e["timing"], "d0": pan.dates[k0],
                   "subject": " · ".join(dict.fromkeys(x["subject"] for x in es if x.get("subject")))[:300],
                   "link": next((x["link"] for x in es if x.get("link")), None), "n_docs": len(es),
                   "merged": sorted({x["date"] for x in es[1:]})}
            if pan.p[k0] is None:
                rows.append({**row, "status": "descartado", "reason": "sem negócio no dia 0"})
                dropped_n += 1
                continue
            fit, why = pan.fit(k0, est, min_obs)
            if fit is None:
                rows.append({**row, "status": "descartado", "reason": why})
                dropped_n += 1
                continue
            span = max(w[1] for w in windows)
            row.update(alpha=fit["alpha"], beta=fit["beta"], sigma=math.sqrt(fit["s2"]), r2=fit["r2"], n_est=fit["n"],
                       overlap=sum(1 for k in ks if k != k0 and -span <= k - k0 <= span),
                       no_trade=sum(1 for i in range(max(0, k0 + min(w[0] for w in windows)), min(len(pan.p), k0 + span + 1))
                                    if pan.p[i] is None))
            cars = {}
            for w in windows:
                c, v = pan.car(k0, w[0], w[1], fit)
                cars[wlabel(w)] = {"car": c, "var": v, "scar": c / math.sqrt(v) if c is not None and v else None}
            row["cars"] = cars
            row["path"] = [pan.ar(k0, k, fit) for k in range(path[0], path[1] + 1)]
            row["status"] = "ok"
            rows.append(row)
            kept.append(row)
    agg = []
    for w in windows:
        lab = wlabel(w)
        ok = [r for r in kept if r["cars"][lab]["car"] is not None]
        a = aggregate([r["cars"][lab]["car"] for r in ok], [r["cars"][lab]["var"] for r in ok], [r["n_est"] for r in ok])
        agg.append({"window": lab, "lo": w[0], "hi": w[1], **a})
    pts = []
    ks = list(range(path[0], path[1] + 1))
    for j, k in enumerate(ks):
        ars = [r["path"][j] for r in kept if r["path"][j] is not None]
        cum = [sum(r["path"][: j + 1]) for r in kept if all(x is not None for x in r["path"][: j + 1])]
        sd = statistics.stdev(cum) if len(cum) >= 2 else None
        pts.append({"k": k, "aar": sum(ars) / len(ars) if ars else None, "caar": sum(cum) / len(cum) if cum else None,
                    "se": sd / math.sqrt(len(cum)) if sd is not None else None, "n": len(cum)})
    by_ticker = {}
    for r in kept:
        b = by_ticker.setdefault(r["ticker"], {"ticker": r["ticker"], "n": 0, "cars": []})
        b["n"] += 1
        c = r["cars"][wlabel(windows[0])]["car"]
        if c is not None:
            b["cars"].append(c)
    tick_rows = [{"ticker": b["ticker"], "n": b["n"], "mean": sum(b["cars"]) / len(b["cars"]) if b["cars"] else None,
                  "pos": sum(1 for c in b["cars"] if c > 0) / len(b["cars"]) if b["cars"] else None}
                 for b in by_ticker.values()]
    d0s: dict[str, set] = {}
    for r in kept:
        d0s.setdefault(r["d0"], set()).add(r["ticker"])
    clustered = sum(len(v) for v in d0s.values() if len(v) > 1)
    for r in rows:
        r.pop("path", None)
    return {"events": rows, "aggregate": agg, "path": pts, "by_ticker": tick_rows, "n_kept": len(kept),
            "n_merged": merged_n, "n_dropped": dropped_n, "clustered": clustered}


def h_evts(q: dict) -> dict:
    """GET /api/evts?tickers=…&type=FR|CM|RES|DIV|USER[,…]&from=&to=&win=-2,10&est=-250,-30&gap=5&timing=amc&dates=…"""
    tickers = _tickers(q, 30)
    if not tickers:
        raise ValueError("informe tickers / provide tickers")
    types = [t.strip().upper() for t in (q.get("type") or "FR").split(",") if t.strip()]
    bad = [t for t in types if t not in EVENT_TYPES]
    if bad:
        raise ValueError(f"tipo de evento ∈ {', '.join(EVENT_TYPES)} / event type ∈ {', '.join(EVENT_TYPES)}")
    today = date.today()
    until = q.get("to") or today.isoformat()
    since = q.get("from") or (date.fromisoformat(until) - timedelta(days=3 * 365)).isoformat()
    for d in (since, until):
        date.fromisoformat(d)
    custom = _window(q.get("win"))
    est = _est_window(q.get("est"))
    windows = list(WINDOWS) + ([custom] if custom and custom not in WINDOWS else [])
    if est[1] >= min(w[0] for w in windows):
        raise ValueError("a janela de estimação precisa terminar antes da janela do evento / the estimation window must end before the event window")
    gap = max(0, min(int(q.get("gap") if q.get("gap") not in (None, "") else 5), 60))
    timing = (q.get("timing") or "amc").lower()
    if timing not in TIMING_PT:
        raise ValueError("timing ∈ amc, bmo, dmh")
    min_obs = max(30, min(int(q.get("min_est") or MIN_EST), 240))
    user: dict[str, list[str]] = {}
    for tok in re.split(r"[,\s;]+", q.get("dates") or ""):
        if not tok:
            continue
        tk, _, d = tok.rpartition(":")
        date.fromisoformat(d)
        user.setdefault(tk.upper() or "*", []).append(d)
    if "USER" in types and not user:
        raise ValueError("informe as datas em dates= (AAAA-MM-DD ou TICKER:AAAA-MM-DD) / provide dates in dates= (YYYY-MM-DD or TICKER:YYYY-MM-DD)")
    path = (max(-30, min(w[0] for w in windows)), min(60, max(w[1] for w in windows)))
    secs, errors = {}, {}
    for t in tickers:
        try:
            secs[t] = _security(t)
        except Exception as e:
            errors[t] = str(e)
    cds = {s["cd_cvm"] for s in secs.values() if s["market"] == "BR" and s.get("cd_cvm")}
    ipe_rows: dict[str, list[dict]] = {}
    if cds and any(t in types for t in ("FR", "CM", "RES")):
        ipe_rows = cvm_events.ipe_range(cds, int(since[:4]), int(until[:4]))
    cache: dict = {}
    prepared: dict[str, tuple[Panel, list[dict]]] = {}
    bench_labels, price_src = {}, {}
    for t, s in secs.items():
        try:
            pan, blabel, src = _panel(s["ticker"], cache)
            divs = []
            if "DIV" in types:
                if s["market"] == "US":
                    divs = markets.prices(markets.route(s["ticker"]))["dividends"]
                else:
                    from .app import h_prices
                    divs = h_prices({}, s["ticker"]).get("dividends") or []
            evs = _events_for(s, types, since, until, user, ipe_rows.get(s.get("cd_cvm"), []), divs)
            if s["market"] == "BR" and not s.get("cd_cvm") and any(x in types for x in ("FR", "CM", "RES")):
                errors[t] = "sem código CVM: só DIV/USER"
            elif s["market"] == "US" and set(types) <= {"FR", "CM"}:
                errors[t] = "Fato Relevante / Comunicado são documentos da CVM — para os EUA use RES, DIV ou USER"
            prepared[s["ticker"]] = (pan, evs)
            bench_labels[s["ticker"]], price_src[s["ticker"]] = blabel, src
        except Exception as e:
            errors[t] = str(e)
    if sum(len(evs) for _, evs in prepared.values()) > 3000:
        raise ValueError("eventos demais (> 3000) — reduza o período, os tickers ou os tipos / too many events (> 3000) — narrow the period, tickers or types")
    res = run_study(prepared, windows, est, gap, timing, path, min_obs)
    notes = [
        f"Modelo de mercado: R = α + β·R_bench estimado nos pregões [{est[0]}, {est[1]}] antes do dia 0 (mínimo {min_obs} "
        "pregões com negócio em dias seguidos); benchmark Ibovespa para a B3 e SPY para os EUA; fechamentos ajustados por proventos.",
        f"Dia 0: {TIMING_PT[timing]} (as datas da CVM não têm hora). Datas ex (DIV): dia 0 = primeiro pregão sem direito. "
        "Resultados dos EUA: o horário do 8-K decide.",
        f"Eventos do mesmo ticker a até {gap} pregões de um evento anterior são agrupados nele ({res['n_merged']} agrupados); "
        "a coluna 'sobrep.' conta outros eventos dentro da janela mais longa.",
        "Testes: t transversal (CARs independentes), Patell Z e BMP t sobre CARs padronizados pela variância de previsão; "
        "teste do sinal contra 50%. Eventos em datas comuns a vários tickers são correlacionados e inflam as estatísticas"
        + (f" ({res['clustered']} eventos em datas compartilhadas)." if res["clustered"] else "."),
        "Dias sem negócio: o preço anterior é repetido (retorno 0) e a variação aparece no pregão seguinte; eventos sem negócio "
        "no dia 0 ou com menos pregões de estimação que o mínimo são descartados (motivo na tabela).",
        SURVIVORSHIP,
    ]
    return {"tickers": list(secs), "types": types, "type_names": EVENT_TYPES, "from": since, "to": until,
            "windows": [wlabel(w) for w in windows], "custom": wlabel(custom) if custom else None, "est": list(est), "gap": gap,
            "timing": timing, "path_range": list(path), "bench": bench_labels, "price_source": price_src,
            "errors": errors, "notes": notes, "generated_at": now_iso(), **res}


ROUTES_GET = [
    (r"^/api/ern$", h_ern),
    (r"^/api/ern/([A-Za-z0-9.\-]+)$", h_ern_ticker),
    (r"^/api/evts$", h_evts),
]
ROUTES_POST = [
    (r"^/api/ern/([A-Za-z0-9.\-]+)/extract$", h_extract),
]
