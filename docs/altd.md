# ALTD and PersonalBB Second Measure: design contract (phase 1)

This is the contract the phase-1 modules are built against: module map, Python APIs between modules, routes and
their JSON shapes, tables, classes for the assistant (ASK) and the honesty rules. The feasibility study, the source
choices and the later phases are in `docs/altd-plan.md`. User request of 2026-12-03 (BACKLOG section "ALTD").

## 0. Ground rules

- **No company-level card data is free** (Bloomberg Second Measure, Consumer Edge/Earnest, Facteus, YipitData,
  M Science are paid). PersonalBB Second Measure is therefore an engine and a data model: it builds *modeled*
  company signals from free public panels and digital traces, nowcasts reported KPIs with a bias-adjusted estimate,
  and analyses a licensed panel feed when the user imports one. Every series says what it is (`kind`, `basis`,
  `notes`): "modeled" is labelled modeled, store counts are never called traffic, ranks are never called visits,
  a synthetic DEMO feed is marked `synthetic: true`. An ALTD answer is synthetic, and its `sources` name a series,
  only when it shows that series (KPI: the chosen metric; QTD: the available rows; trend / inflection: the returned
  rows; overview: the dataset cards).
- **Stdlib only.** No new dependency in phase 1 (CLAUDE.md §3). `numpy` happens to be installed on the dev PC; do
  not use it.
- Every outbound request goes through `net.*` (pacing `net.MIN_INTERVAL.setdefault(SOURCE, ...)`, retries, breaker,
  fixtures guard, SOURCES off switch). Each `sources/*.py` has `SOURCE`, constants for TTL / pacing, a pure `parse()`,
  and a `config.MODE == "fixtures"` branch **before** any network call that returns deterministic synthetic data in
  the live shape with `fixture: True`.
- Errors: `ValueError` = bad input (400), `LookupError` = unknown id / no data (400 with message), `SourceError` =
  provider failure (502, stale cache served by `kvcache.cached` when it exists). Messages are bilingual:
  `"texto em português / English text"`.
- Every GET answer (and the ALTD POST answers) carries `fixture` (bool), `notes: [{"pt", "en"}]` and provenance
  (`sources: [{"id", "label", "url"?, "fetched_at"?, "stale"?}]`), like the rest of the worker; the SMF POST answers
  have the small shapes of §8 (`{"ok", ...}`).
- Dates are ISO `YYYY-MM-DD`; growth is a decimal (`0.152` = 15.2 %); money in units of the currency (not millions)
  unless `unit` says otherwise.
- Never use the top-level keys `contract` or `manifest` in a payload (`manifest.attach` reacts to them).

## 1. Module map (phase 1)

Worker, `sidecar/src/personalbb_worker/` (all new files):

| File | Package | Role |
|---|---|---|
| `altd_model.py` | WP1 | pure math: series alignment to fiscal periods, YoY, estimate adjustment, statistics, QTD, inflections |
| `altd_truth.py` | WP2 | fiscal periods, reported KPIs (XBRL revenue, 8-K KPIs, manual), consensus snapshots and capture |
| `sources/kpi8k.py` | WP2 | 8-K item 2.02 releases, EX-99.1 text, per-ticker KPI extractors |
| `sources/tv_estimates.py` | WP2 | TradingView revenue / EPS history with estimates (only if `tradingview_scanner.py` has no reusable call) |
| `spend.py` | WP3 | Second Measure category panels: catalogue, series, heatmap, income cohorts (`/api/spend/...`) |
| `sources/carts.py` | WP3 | Chicago Fed CARTS weekly + monthly retail nowcast |
| `sources/stone_ivs.py` | WP3 | Stone Índice do Varejo (Brazil, card + Pix by activity) |
| `sources/sidra_pmc.py` | WP3 | IBGE SIDRA PMC by activity (tables 8882 / 8883) |
| `sources/nyfed_ehi.py` | WP3 | NY Fed Economic Heterogeneity Indicators: spending by income cohort |
| `sources/bcb_pix.py` | WP3 | BCB Olinda Pix P2B by receiver CNAE section |
| `sources/tranco.py` | WP4 | Tranco rank history per domain |
| `sources/gtrends.py` | WP4 | Google Trends (unofficial web API, paced, canary) |
| `sources/appstores.py` | WP4 | iTunes RSS charts, iTunes lookup, Google Play details page |
| `sources/alltheplaces.py` | WP4 | All the Places runs and per-spider counts |
| `sources/wikiviews.py` | WP4 | Wikimedia per-article pageviews over long ranges (daily / monthly), same SOURCE as `wikimedia.py` |
| `altd_capture.py` | WP4 | capture tables + daily poller + readers of the captured / fetched digital series |
| `altd_entities.json` | WP5 | curated ticker → mappings (categories, domains, apps, spiders, wiki, trends, brands, KPIs, fiscal rule) |
| `altd_entities.py` | WP5 | entity registry (curated + user overrides), metric catalogue |
| `altd.py` | WP5 | `/api/altd/...` routes assembling everything |
| `smfeeds.py` | WP6 | licensed panel feed import, observed metrics, cohorts, product mix (`/api/smf/...`), own SQLite file |
| `secondmeasure.py` | WP6 | public facade: `spend_index()` hook for WMA (econ session), feed metrics for ALTD |
| `smf_price_points.json`, `smf_mcc.json` | WP6 | seed price points (Netflix US/BR), MCC → NAICS sector / channel crosswalk |

UI, `apps/desktop/src/functions/`: `altd.ts`, `altd.css`, `altd-core.ts` (WP7); `smf.ts`, `smf.css`, `smf-core.ts`
(WP8). Tests: `apps/desktop/tests/altd.test.ts`, `smf.test.ts`; `sidecar/tests/test_altd_model.py`,
`test_altd_truth.py`, `test_kpi8k.py`, `test_spend.py`, `test_altd_capture.py`, `test_altd.py`, `test_smfeeds.py`.

Shared files are wired by the lead only (app.py ROUTE_MODULES and `_start_pollers`, ai_exposure, schema CATALOGUE,
sources_inventory + docs/sources.md, connectors, canaries, `sidecar/canary.py`, README, fncats.ts, package.json,
nextsteps.ts, altdata.ts alias). Packages report the exact lines.

## 2. Series model (shared by every package)

A **series** is `{"freq": F, "kind": K, "points": [[end_date, value], ...]}`:

- `freq`: `D` (one day), `W` (seven days ending on `end_date`), `M` (calendar month; `end_date` = last day of the
  month), `Q` (a calendar quarter ending on `end_date`), `P` (an explicit period: points are
  `[end_date, value, start_date]`).
- A point covers the days `(previous period end, end_date]` of its own frequency, never more.
- `kind` decides how values are combined over days:
  - `flow`: additive (sales, pageviews, installs, ratings added). A point's value is spread evenly over its days.
  - `level`: an average state (index level, average ticket). Combined by a day-weighted mean.
  - `stock`: a count at a moment (store count). Combined by a day-weighted mean.
  - `rank`: an ordinal rank (lower is better). Combined by a day-weighted mean; its growth is
    `rank(t − 364 d) / rank(t) − 1`, so a rising popularity is positive.
  - `index`: a 0–100 relative index (Google Trends). Like `level`.
  - `growth`: already a growth rate (a published y/y). Combined by a day-weighted mean; never re-differenced.
- Values are `float` or `None` (missing, never 0). Points are ascending with unique dates.

## 3. `altd_model.py` (WP1, pure, no I/O, no worker imports)

```python
def month_end(ym: str) -> str                                   # "2026-02" -> "2026-02-28"
def daily_expand(points, freq: str, kind: str) -> dict[str, float]
    # day -> value: flow = value / days covered; others = value. P points use their own start.
def period_value(points, freq, kind, start: str, end: str) -> dict
    # {"value": float|None, "coverage": 0..1 (share of days in [start, end] with data), "days": int, "through": str|None}
    # flow -> sum of covered days scaled to nothing (raw sum; coverage reported, never extrapolated);
    # level/stock/rank/index/growth -> mean over covered days.
def align(points, freq, kind, periods: list[dict]) -> list[dict]
    # periods = [{"label", "start", "end", ...}] -> [{"label", "start", "end", "value", "coverage", "through"}]
def yoy(values: list, lag: int, kind: str = "flow") -> list
    # by index: values[i] / values[i - lag] - 1 when both > 0; kind "rank" -> values[i - lag] / values[i] - 1;
    # kind "growth" -> values unchanged (already growth).
def yoy_points(points, freq, kind, window_days: int = 7) -> list[list]
    # D: trailing `window_days` window (sum for flow, mean otherwise) vs the same window 364 days earlier;
    # W and P: the point's value vs the series over its own days shifted 364 days back (D's completeness rule), not
    # a point dated exactly 364 days earlier; M: vs the same month a year earlier; Q: vs 4 quarters earlier.
def resample(points, freq_from: str, kind: str, freq_to: str, min_coverage: float = 0.9) -> list[list]
    # D -> W (weeks ending Sunday), D/W -> M (month ends), D/W/M -> Q (calendar quarter ends); a target period is
    # emitted only when coverage >= min_coverage (flows are summed over covered days, never scaled up).
def rebase(points, base: float = 100.0) -> list[list]           # first non-missing, non-zero value = base
def adjust(reported: list, raw: list, method: str = "auto", min_n: int = 4, window: int = 8) -> dict
    # Out of sample: the estimate for index i uses only pairs j < i where both values exist.
    #   none: adj = raw.
    #   bias: adj_i = raw_i + mean(reported_j - raw_j) over the last `window` pairs; needs >= min_n pairs, else raw.
    #   ols:  reported = a + b * raw fitted on all earlier pairs; needs >= 8 pairs, else falls back to bias.
    #   auto: ols when >= 8 earlier pairs and the fit has b > 0 and r2 >= 0.3, else bias when >= min_n, else none.
    # -> {"adj": [...], "method": ["none"|"bias"|"ols", ...], "params": [{"a", "b", "r2", "n"} | {"bias", "n"} | None]}
def pearson(xs, ys) -> float|None
def ols(xs, ys) -> dict|None                                      # {"a", "b", "r2", "n", "se"}; None below 3 pairs
def kpi_stats(reported, est, consensus=None) -> dict
    # over indices where reported and est exist: n, corr, r2 (= corr ** 2), mae, rmse, bias (mean est - reported),
    # direction_hit (share of consecutive pairs where sign(Δest) == sign(Δreported), ties excluded) and n_direction;
    # with consensus: consensus_n, consensus_hit (share where sign(est - consensus) == sign(reported - consensus)),
    # consensus_mae (|consensus - reported| mean) for comparison. Missing -> None, never 0.
def qtd(points, freq, kind, start: str, end: str, asof: str, lag_days: int = 364) -> dict
    # through = min(asof, last covered day in [start, end]); value = period_value(start, through);
    # ly = period_value(start - lag, through - lag); qtd_yoy = value / ly - 1 (rank kind inverted);
    # coverage = days(start..through) / days(start..end);
    # cumulative = {"dates": [...], "yoy": [...]}: for every day d in start..through the same ratio over start..d.
    # -> {"value", "ly", "qtd_yoy", "coverage", "through", "cumulative"}
def same_days_yoy(points, freq, kind, start: str, end: str, lag_days: int = 364) -> dict
    # like for like: only the days of [start, end] that are covered and whose day lag_days earlier is covered too;
    # value / ly = raw sum (flow) or mean over those days; yoy = value / ly - 1 (rank inverted; growth: the mean of
    # the window's covered days, ly None); coverage = days counted / days in the window.
    # -> {"value", "ly", "yoy", "coverage", "days", "through"}
def inflections(dates: list[str], values: list, smooth: int = 3, k: float = 0.5) -> dict
    # trailing moving average (no look-ahead) of `values`; turning points of the smoothed line where its slope
    # changes sign and the swing since the previous turning point is >= k * stdev of the smoothed differences.
    # -> {"smooth": [...], "markers": [{"date", "type": "peak"|"trough", "value"}],
    #     "state": "accelerating"|"decelerating"|"stable", "slope": float|None,
    #     "z": (last - mean of the previous 12) / stdev of the previous 12, or None}
def chain_growth(*growths) -> float|None                          # (1+g1)(1+g2)... - 1; any None -> None
def composite(parts: list[tuple[float|None, float]]) -> float|None  # weighted mean of available parts, reweighted
```

The fiscal-calendar helpers live in `altd_truth` (§4) and the store-count cleaner in `altd_capture` (§6), so the
three packages can be built independently.

## 4. `altd_truth.py` + `sources/kpi8k.py` (WP2)

```python
# fiscal-calendar helpers (pure)
def fiscal_quarters(ends: list[str]) -> list[dict]
    # sorted quarter end dates -> [{"start", "end", "days"}]; start = previous end + 1 day; the first one gets
    # start = end - 90 days (13 weeks) and "approx_start": True.
def infer_fiscal_rule(ends: list[str], fy_ends: list[str] | None = None) -> dict
    # Quarters come from facts of 12 to 17 weeks (80-125 days), so `weeks` can be [12, 12, 12, 16] (Costco,
    # Domino's) or [16, 12, 12, 12] (Kroger). The rule is inferred from the last 16 quarter ends plus every filed
    # fiscal-year end back to the last calendar change. A nearest_weekday year end is anchored on a month's last day
    # when that fits (Tuesday nearest Dec 31: Cheesecake Factory, BJ's; Sunday nearest Jan 31: Home Depot).
    # {"type": "calendar"} | {"type": "month_end", "months": [m1..m4]} (non-December calendar-month quarters, WMT)
    # | {"type": "last_weekday", "weekday": 0-6 (Mon=0), "months": [m1..m4], "weeks"?: [13, 13, 13, 13]}
    #   (WING: the fiscal YEAR ends on the last Saturday of December; its quarters are 13 weeks each counted from the
    #   previous year end, so Q1 2023 ended on April 1, not on the last Saturday of March)
    # | {"type": "nearest_weekday", "weekday": w, "months": [...], "anchor_day": d}  (SBUX: the year ends on the
    #   Sunday closest to Sep 30; quarters as above, the 53rd week falling in Q4)
    # | {"type": "approx", "days": 91}  (an unrecognised calendar)
    # `months` are the quarter-end months in fiscal order, year-end month last (nominal for the weekday rules).
    # Rule fields are integers (months: four distinct months 1-12 in fiscal order, each 3 months after the previous,
    # e.g. [3, 6, 9, 12] or [4, 7, 10, 1], never [3, 3, 3, 3]; weekday 0-6, anchor_day 1-31, weeks 1-52 adding up to
    # 52; approx days 80-125), else ValueError (400 on POST /mapping).
def project_ends(last_end: str, rule: dict, n: int) -> list[str]  # the next n quarter ends after last_end
def fiscal_label(fy: int, fq: int) -> str                         # "2026 Q3"

def fiscal_periods(sec: str, years: int = 6, rule: dict | None = None) -> dict
    # {"sec", "currency", "source", "rule", "periods": [Period], "open": Period|None, "next": Period|None}
    # Period = {"label": "2026 Q3", "fy", "fq", "start", "end", "days", "reported": bool,
    #           "report_date": str|None, "report_time": "bmo"|"amc"|"dmh"|None, "derived_q4": bool, "weeks53": bool}
    # US: quarter ends from SEC XBRL (reuse edgar / earnmatrix / ernnote: start/end of the 12- to 17-week duration facts,
    # Q4 = FY - 9M), report dates from the item 2.02 8-Ks (kpi8k.releases: the SEC submissions index, older pages included). BR: calendar quarters, report dates
    # from events.b3_releases. The open quarter and the next one are projected with project_ends (above) from
    # `rule` (entity JSON) or infer_fiscal_rule. "open" is the quarter containing today.
def kpis_for(sec: str) -> list[dict]
    # [{"id", "label": [pt, en], "kind": "level"|"growth"|"stock", "unit": "usd"|"brl"|"pct"|"count", "source"}]
def reported(sec: str, kpi: str, years: int = 6) -> dict
    # {"kpi": {...}, "rows": [{"period_end", "value", "yoy", "first_value", "first_seen", "source": "xbrl"|"cvm"|"8k"|"manual",
    #   "doc_url", "sentence", "manual": bool}]}
    # revenue: XBRL quarterly revenue per fiscal quarter (US), CVM 3.01 (BR); yoy vs the same fiscal quarter a year
    # earlier. 8-K KPIs come from table altd_kpi (filled on demand by the extractor, cached per accession in kv
    # altd:kpi8k:<SEC>); each release's KPI rows commit in one rolled-back transaction (_tx), and the batch's 8-K read
    # marks commit in a following _tx (_tx ends any transaction left open on entry);
    # a manual row replaces the extracted value of the fiscal quarter whose end is nearest its date (within
    # MATCH_DAYS = 10 days; the last saved wins) and carries manual=True. In a history-free model call (ASK without the
    # personal opt-in) 8-K releases are read in memory only (the newest MAX_FETCH; no altd:kpi8k: mark, no altd_kpi
    # row) and manual rows are left out; kpis_for then answers as for a ticker never opened.
def consensus(sec: str, kpi: str = "revenue") -> dict
    # {"rows": [{"period_end", "value", "n", "low", "high", "source", "as_of", "origin"}], "current": row|None}
    # For each fiscal period: the last snapshot taken strictly before report_date (point in time);
    # TradingView history rows (origin "tv_history", as published after the fact) fill older quarters;
    # origin "manual" for user entries. Revenue consensus is in money; growth consensus = value / prior-year actual - 1
    # is computed by the caller (altd.py). A history-free call leaves manual entries out before picking.
def capture_consensus(secs: list[str]) -> dict                    # one snapshot per sec per UTC day (Yahoo + TradingView)
    # a TradingView history row that collides with a capture taken earlier the same day waits for the next day; a
    # failed write is rolled back and stops only that security; tickers outside the curated file are asked from Yahoo
    # directly (no yf:qs: / eeg:snap: kv). Vendor periods are mapped to the SEC fiscal quarters by position, never by
    # label: TradingView's last reported quarter (fiscal_period_end_fq, a month end) is the fiscal end within 31 days
    # of it (VENDOR_DAYS) and a row k quarters away the fiscal end nearest that end + k x 91.3 days (within
    # DRIFT_DAYS = 45), so a quarter missing from the list leaves only its own row unmatched; when the anchor's own
    # quarter is missing, rows match their nominal month-end grid within MATCH_DAYS. Yahoo's 0q / +1q endDate goes to
    # the not-yet-reported quarter ending in that month or within 31 days of it, one row per quarter. This covers
    # 12/12/12/16 (Costco, Domino's) and 16/12/12/12 (CAVA, Kroger) calendars, whose quarter ends sit up to ~35 days
    # from a 3-month grid.
def record_manual(sec, kind: "kpi"|"consensus", kpi, period_end, value, unit, note=None, delete=False) -> dict
    # delete=True removes the manual values dated within MATCH_DAYS of period_end. A write that fails (a locked
    # database, a bad value) is rolled back and raises; the request thread's connection never stays inside a
    # transaction.
```

Tables (state database, `CREATE TABLE IF NOT EXISTS` in the module, created by a zero-argument `_db()`):

- `altd_kpi(sec, kpi, period_end, value, unit, source, accession, doc_url, sentence, extractor, first_seen,
  updated_at, PRIMARY KEY (sec, kpi, period_end, source))`
- `altd_consensus(sec, kpi, period_end, source, as_of, value, n, low, high, origin,
  PRIMARY KEY (sec, kpi, period_end, source, as_of))`

KPI ids: `revenue`, `sws_growth` (system-wide sales growth), `sss_dom` / `sss_intl` (same-store sales),
`comps_global`, `comps_us`, `comps_na`, `comps_china`, `comps_intl`, `comps_iom` / `comps_idl` (McDonald's
International Operated / Developmental Licensed markets), `comps_us_exfuel` (Walmart U.S.), `comps`
(generic), `units` (store count, kind stock). Extractors at least for WING, SBUX, WMT, CMG, MCD plus a generic
"same store / comparable sales" rule; every extracted value keeps its sentence, accession and extractor version.

## 5. `spend.py` + category sources (WP3) — the Second Measure category panels

Panel ids: `US.FRED.<id>` (FRED mirrors of Census retail through the existing `sources/fred.py`, keyless CSV
fallback), `US.CENSUS.<naics>` (only when the econ session's module `personalbb_worker.sources.census_retail` exists:
found lazily with `importlib.util.find_spec`; API agreed on 2026-12-03:
`monthly(codes=None, adjusted=False, years=10) -> {code: [["YYYY-MM", value]]}` oldest first, in USD millions, NAICS
codes as Census writes them ("44X72", "441", "4541", "722"), an unknown code or a missing SA series gives `[]`; and
`meta(codes=None) -> {code: {label, level, parent}}`; `levels() -> (series, {advance, mrts_last, fetched_at, stale})`
(after a not-adjusted `monthly()` succeeds, spend reads `fetched_at` / `stale` of the `US.CENSUS` panels from
`levels()[1]` — download time of the MRTS / MARTS files, and whether an old copy is served because census.gov failed;
a module without `levels()`, or a call that fails, gives `fetched_at` None, `stale` False); until it lands the FRED
mirrors serve; spend calls `monthly([code], adjusted=False, years=12)` (`spend.FRED_YEARS`: ten years, the base year
of the first y/y and the publication lag), and a `monthly()` that raises anything but `SourceError`, or answers
anything but a dict (`None`, `[]` and `""` included), is reported as a provider error (`SourceError` "Census") of the
`US.CENSUS` panels only; a dict whose code maps to `[]` is no data (`LookupError`)), `US.CARTS.W`,
`US.CARTS.M`, `US.VISA.<id>` (FRED Visa Spending Momentum), `BR.STONE.<activity>`, `BR.PMC.<code>`,
`BR.PIX.<section>` (cached in `spend:pix:v1`; both full re-reads and incremental refreshes start from the cached
months and read chunks oldest first: an empty chunk keeps any cached months in its range so a trimmed history never
freezes, is accepted before any month with data and for the single-month newest chunk `[last..last]`, and otherwise
raises `SourceError` when it starts before the last complete month; an entire refresh receiving zero P2B months
outside a single-month `[last..last]` read also raises `SourceError` so an outage never renews freshness, and a first
read with no months stores nothing), `COHORT.EHI.<sector>.<band>`.

```python
def catalog() -> dict
def series(panel_id: str, years: int = 10) -> dict
    # {"id", "label": [pt, en], "region", "freq", "kind", "basis": "survey"|"card"|"card_nowcast"|"payments"|"receipts",
    #  "unit", "points": [[end, value]], "source", "url", "fetched_at", "stale", "fixture", "notes": [...]}
def for_ticker(sec: str) -> list[str]                             # static map ticker -> panel ids (primary first)
```

Routes (all PUBLIC):

- `GET /api/spend/catalog` → `{"regions": [{"id", "label"}], "panels": [{"id", "region", "label", "basis", "freq",
  "unit", "tickers": [...], "source"}], "cohorts": [{"id", "label", "sectors": [...], "bands": [...], "band_def"}]}`
- `GET /api/spend/series?ids=a,b&growth=yoy|level&years=5` → `{"series": [series(...) with "values" = growth or
  level points], "errors": [{"id", "error"}]}`
- `GET /api/spend/heatmap?region=US|BR&months=13` → `{"region", "months": ["YYYY-MM"...], "rows": [{"id", "label",
  "yoy": [...], "latest", "basis", "tickers"}], "sources", "notes"}`
- `GET /api/spend/cohorts?sector=retail|food|gas&real=0|1` → `{"band_def", "series": [{"band": "low"|"middle"|"high",
  "label", "points": [[end, yoy]]}], "source", "through", "notes"}`

## 6. Digital and store signals (WP4)

```python
# sources/wikiviews.py
def daily(article: str, project: str = "en.wikipedia", start: str = ..., end: str = ...) -> dict   # {"points", ...}
def monthly(article, project, start, end) -> dict
# sources/gtrends.py
def interest(terms: list[str], geo: str = "US", timeframe: str = "today 5-y") -> dict
    # {"freq": "W"|"D", "points": {term: [[end, value]]}, "anchor": term, "fetched_at", "stale"}; 24 h cache,
    # one request at a time, >= 8 s apart, back off on 429 (SourceError -> stale copy).
# sources/tranco.py
def ranks(domain: str) -> dict                                    # {"points": [[date, rank]], "in_list": bool}
# sources/alltheplaces.py
def latest_run() -> dict; def run_results(run_id) -> dict; def spider_stats(run_id, spider) -> dict
# sources/appstores.py
def ios_chart(cc, chart="topfree"|"topgrossing", genre=None) -> list; def ios_lookup(ids, cc) -> dict
def play_details(package, gl="us") -> dict

# altd_capture.py
def web_rank(domains: list[str]) -> dict          # {"points": [[date, rank]], "per_domain": {...}, "since"}
def store_counts(spiders: list[dict]) -> dict     # spiders = [{"spider", "country"?}] ->
    # {"points": weekly [[finish_date, count]] (sum over spiders), "flags": [...], "per_spider": {...},
    #  "backfill": {"state": "done"|"running"|"missing", "done", "total"}}
    # for a country, the runs before 2025-03-22 (spider total only) = total x the country's median share in the first
    # 4 valid runs with the split; flag {"type": "no_country_split", "country", "first", "through", "share",
    # "share_runs", "note"} (share null: no split run to measure it, totals as they are). A run's errors
    # (log_count/ERROR, the spider's) are weighed against the spider total, also for a country.
def ensure_store_backfill(spiders: list[dict]) -> dict   # starts the one-off history backfill in a thread
    # a run before 2025-03-22 is one _results.json with every spider: the backfill stores the rows of every spider of
    # the capture universe from it, so an entity opened later only reads its per-spider stats files
def app_series(apps: dict) -> dict
    # apps = {"ios": [ids], "android": [packages], "genre": id, "cc": ["us"], "pairs"?: [[id, cc]]} ->
    # {"ios_ratings": series, "android_installs": series, "ios_rank": series, "since": first capture date}
    # `pairs` are the iOS [app id, storefront] components read; altd._apps_spec gives each part's own ids in its own
    # storefronts. Without `pairs`, every id is read in every storefront of `cc`. Flows are summed on the days every
    # component has a value. A component whose last flow is more than 10 days (STOPPED_DAYS) older than the newest
    # component's is left out of the whole line and flagged {"type": "stopped", "component", "last", "note"}.
    # `components` lists the components summed.
def capture_once(what: str = "all") -> dict; def start_poller(); def status() -> dict
def clean_stock(points, max_jump: float = 0.05) -> dict
    # store counts: a zero or a move > max_jump that reverses at the next point is replaced by the previous value
    # and flagged; a move that holds for 2+ points is kept and flagged "level_shift".
    # -> {"points": [...], "flags": [{"date", "type": "zero"|"spike"|"level_shift", "from", "to"}]}
def counter_flows(points, max_mult: float = 5.0) -> dict
    # cumulative counters (installs, ratings) -> daily flows: diff of consecutive captures spread over the days
    # between them; a negative diff (reset) -> None; a flow above max_mult x the trailing 28-day median is kept,
    # winsorized to that bound and flagged. -> {"points": [[date, flow]], "flags": [...]}
```

Capture tables (state database): `altd_app_rank`, `altd_app_stat`, `altd_web_rank`, `altd_store_count`,
`altd_atp_run`. The poller runs once a day, does nothing in fixtures mode and under the `test`/`dev` profiles unless
`PERSONALBB_TEST_ALTD_CAPTURE=1` (pattern of `tsstore.auto_off`). The capture universe comes from
`altd_entities.all_mappings()` (WP5), imported lazily inside `capture_once`. Apps without `"cc"` are captured in
their entity's home storefront (`br` for a BR entity, else `us`; Play `gl` = the first storefront), the one
`altd._apps_spec` reads them from, part by part (an entity built from several brands reads each brand where it was
captured, and only there: each brand's own `[app, storefront]` pairs, so a brand moved to another storefront does not
blank the entity line).

## 7. `altd_entities.py` + `altd.py` (WP5)

```python
# altd_entities.py
def get(sec: str) -> dict | None      # merged curated + override, keys as in altd_entities.json, plus "custom": bool
def all_mappings() -> list[dict]      # every mapped entity (capture universe)
def set_override(sec: str, mapping: dict | None) -> dict
METRICS: dict[str, dict]              # the catalogue below
```

Entity JSON (one object per security id as the UI sends it: `WING.US`, `SBUX.US`, `MGLU3`):
`{"name", "country", "currency", "sector", "cik"?, "fiscal": rule?, "kpis": [ids], "spend": [panel ids],
"atp": [{"spider", "country"?}], "domains": [...], "wiki": {"en"?, "pt"?}, "trends": [{"term", "geo"}],
"apps": {"ios": [...], "android": [...], "genre"?, "cc": [...]}, "brands": [{"id", "label", ...same keys}],
"notes": [{"pt", "en"}]}`. For `spend`, absent means the ticker's category panels (`spend.for_ticker`); a list, even
empty, replaces them. For `trends`, a term saved without `geo` gets the mapping's own `country`, else the security's
(B3 gives `BR`, `.US` gives `US`); a brand's term gets the brand's `country`, else its entity's. Google Trends is read
with one request per region (at most 5 terms, `GT_MAX_TERMS`); terms of a region other than the line's first term's are
left out of that line and noted: `"Google Trends: one request per region, with at most 5 terms; the others were left
out."`

Metric catalogue (phase 1):

| id | provider | label (en) | kind | freq | built from |
|---|---|---|---|---|---|
| `sm_modeled` | `sm` | Observed Sales (modeled) | growth | M | (1 + store-count y/y) × (1 + category spend y/y) − 1; category only when no store mapping |
| `sm_category` | `sm` | Category spend | flow | M/W | the entity's primary spend panel |
| `feed_sales`, `feed_transactions`, `feed_customers`, `feed_atv`, `feed_tpc`, `feed_spc` | `feeds` | Observed Sales / Transactions / Customers, Average Transaction Value, Transactions per Customer, Sales per Customer | flow / level | D / P | `secondmeasure.metric_*` when an imported feed maps the ticker |
| `store_count` | `store` | Store count (All the Places) | stock | W | `altd_capture.store_counts` |
| `wiki_views` | `web` | Wikipedia pageviews | flow | D | `sources/wikiviews.py` |
| `gtrends` | `web` | Google Trends interest | index | W | `sources/gtrends.py` |
| `web_rank` | `web` | Tranco popularity rank | rank | D | `altd_capture.web_rank` |
| `ios_ratings` | `apps` | iOS rating flow | flow | D | captured |
| `android_installs` | `apps` | Android installs (flow) | flow | D | captured |
| `ios_rank` | `apps` | App Store category rank | rank | D | captured |

At fiscal-quarter level `sm_modeled` is composed from the aligned parts (mean store count y/y and day-weighted
category y/y over the same fiscal quarter), never by averaging monthly growth.

Feeds in ALTD: feed series are memoised together with `smfeeds.generation()`, so an import, a deletion or a DEMO
rebuild shows on the next request. If a feed is gone when its quarters are read, the metric is unavailable:
`no_mapping` `"no imported feed maps this ticker"`, or `error` `"the imported feeds changed during this request: open
it again"` when it changed mid-request. Never an HTTP 500. A monthly feed point (`feed_customers`, `feed_atv`,
`feed_tpc`, `feed_spc`) for the month the feed ends in is dated by the feed's last covered day (e.g. `2026-11-29`),
not by the month end. In the overview, trend and inflection, the trailing partial point of a native monthly licensed
feed compares month-to-date values over the same calendar dates a year apart (with the prior end capped at month-end)
via `secondmeasure.metric_by_periods`; the y/y point is null if either range covers less than 90 % (`FLOW_COVERAGE`)
of its days, while full months use the plain monthly ratio.

Monthly and quarterly y/y of a finer flow (a dataset card's `latest_yoy` and `spark`, trend `period=M|Q` with
`growth=yoy`, inflection rows): a month or quarter shows once the flow covers at least 90 % of its days
(`FLOW_COVERAGE`). If it, or the same period a year earlier, is covered only in part, it is compared like for like:
`same_days_yoy` over its covered days, with the KPI path's lag. It is null when fewer than 90 % of its days count.
Example: a daily feed published up to the 29th of a 30-day month gives 29 days against the same 29 days a year earlier.

The default KPI metric (`/kpi` without `metric`), the overview `headline` and the first QTD row are the best
out-of-sample fit among the available metrics. A synthetic series (the DEMO feed) is chosen only when no other series
qualifies, and the answer is then marked `synthetic`.

Routes (`ROUTES_GET` order matters: the literal routes come before the `<sec>` patterns):

- `GET /api/altd/catalog` (PUBLIC) → `{"providers": [{"id", "label", "note", "metrics": [{"id", "label", "kind",
  "freq", "unit", "basis", "history": "backfilled"|"captured"|"on_demand", "invert": bool}]}], "kpis": [{"id",
  "label", "kind", "unit"}], "entities": [{"sec", "name", "country", "sector"}]}`
- `GET /api/altd/capture/status` (NEVER, job state) and `POST /api/altd/capture` `{"what"?}`.
- `GET /api/altd/<sec>` (PUBLIC) overview →
  `{"sec", "name", "country", "currency", "mapped", "custom_mapping", "fiscal": fiscal_periods(...),
  "next_report": {"date", "confirmed": false, "source": "estimate", "period", "basis_days", "overdue"}|null, "kpis":
  [{"id", "label", "kind", "unit", "latest": {"period",
  "value", "yoy"}|null}], "datasets": [{"metric", "provider", "label", "status": "ok"|"capturing"|"no_mapping"|
  "error"|"stale", "first", "last", "latest_yoy", "spark": [...], "source", "note"}], "headline": {"kpi", "metric",
  "period", "estimate_adj", "consensus", "reported_last"}|null, "mapping": {...}, "brands": [{"id", "label"}],
  "notes", "sources", "fixture", "as_of"}`. `next_report` is an estimate: the open (or last unreported) quarter's end
  plus the median report lag of the last reported quarters (`basis_days`); `overdue` once that date has passed.
- `GET /api/altd/<sec>/kpi?kpi=&metric=&adj=1&method=auto&years=5` (PUBLIC) →
  `{"sec", "kpi": {...}, "metric": {...}, "adj": bool, "periods": [{"label", "fy", "fq", "start", "end",
  "report_date", "reported", "estimate_raw", "estimate_adj", "method", "consensus", "difference", "coverage",
  "open": bool, "flags": [...]}], "open": {...same row for the open quarter}|null, "stats": kpi_stats(...),
  "options": {"kpis": [...], "metrics": [{"id", "label", "provider", "available": bool, "reason"?}]},
  "consensus_source", "notes", "sources", "fixture", "as_of"}`.
  `reported`, `estimate_*`, `consensus` and `difference` (= estimate_adj − reported, or estimate_raw when adj=0) are
  y/y decimals. Rows of manual KPIs or manual consensus carry `"manual": true`. A closed quarter covered only in
  part, on either side, is compared like for like (`same_days_yoy`, the same lag as the open quarter: 364 days for
  D / W data and for P data whose points are not whole calendar months, the calendar year for M / Q data and for P data
  whose points span whole calendar months with an optional trailing month-to-date row, such as a vendor's monthly or
  quarterly aggregates); its coverage
  is the share of days counted, and `MIN_COVERAGE` (0.5)
  still applies. For a level KPI (revenue) every signal except an already published growth goes on the reported
  basis (× days / days a year earlier), `sm_modeled` included. Length flags: `weeks53` only for altd_truth's weeks53
  mark (this year or a year earlier): a quarter one week longer in a 53-week year (a 14-week quarter, or a 17-week one
  in a 12/12/12/16-week calendar such as COST's). Flag text: "quarter one week longer (53-week year) this year or a
  year earlier" / "trimestre com uma semana a mais (ano de 53 semanas) neste ano ou um ano antes"; the reported-basis
  note says the same. `days_differ` for any other length difference (a leap day, an approximate
  calendar). The kpi, qtd, trend and inflection answers also carry `custom_mapping` (see §10).
- `GET /api/altd/<sec>/qtd?metric=` (PUBLIC) → `{"sec", "quarter": {"label", "start", "end", "elapsed_days",
  "total_days", "through"}, "kpi", "consensus": {"value", "source", "as_of"}|null, "metrics": [{"id", "label",
  "provider", "qtd_yoy", "coverage", "through", "estimate_adj", "vs_consensus", "cumulative": {"dates", "yoy"}}],
  "notes", "sources", "fixture"}`
- `GET /api/altd/<sec>/trend?metrics=a,b&growth=yoy|level|index&period=D|W|M&start=&end=&breakout=none|brand`
  (PUBLIC) → `{"sec", "period", "growth", "start", "end", "series": [{"metric", "label", "provider", "brand",
  "unit", "kind", "freq", "dates", "values", "latest"}], "unavailable": [{"metric", "reason": [pt, en], "brand"?:
  {"id", "label"}}], "breakouts", "notes", "sources", "fixture"}` (`brand` on an unavailable entry: that brand's own
  gap, with `breakout=brand`)
- `GET /api/altd/<sec>/inflection?period=M` (PUBLIC) → `{"sec", "period", "metrics": [{"metric", "label",
  "provider", "freq", "state", "yoy_now", "yoy_3", "ref_3", "yoy_6", "ref_6", "z", "slope", "last_inflection":
  {"date", "type"}|null, "dates", "yoy", "smooth", "markers", "status"}], "notes", "sources", "fixture"}`.
  `yoy_3` / `yoy_6` are the y/y about 3 and 6 months before the row's last value on the row's own frequency (W 13 / 26
  points back, M 3 / 6, Q 1 / 2, D the last point at or before 91 / 182 days back), whatever the requested period;
  `ref_3` / `ref_6` are the ISO dates of the points used, null when there is no point that far back or that point
  has no y/y value. `smooth` is the trailing mean over the row's own frequency (W 4 points, M 3, Q 3, D 4), whatever
  the requested period, so a monthly row has the same `smooth`, `markers`, `last_inflection`, `state` and `slope` on
  the W and M pages.
- `POST /api/altd/<sec>/manual` `{"kind": "kpi"|"consensus", "kpi", "period_end", "value", "unit"?, "note"?,
  "delete"?}` → `{"ok", "rows"}`
- `POST /api/altd/<sec>/mapping` `{"mapping": {...}|null}` → `{"ok", "entity"}`

## 8. Licensed panel feeds (WP6): `smfeeds.py`, `secondmeasure.py`

Own SQLite file `config.STATE_DIR / "smf" / "panel.sqlite"` (`OWN_DATABASE = "smf/panel.sqlite"`, personal data,
never `personalbb.sqlite`). It is not in the daily backup (`backup.databases()` lists only the files directly in
`state/`): a feed can be imported again from the vendor's file, but plan prices the user typed (`POST
/api/smf/prices`, origin `user`) live only there. Canonical import schema (CSV or CSV.GZ, stdlib `csv` + `gzip`; Parquet needs the user's
approval of pyarrow and is not in phase 1):

- `panel_txn` (one row per transaction; * required): `source*`, `panel_member_id*`, `txn_date*`, `amount*` (+
  purchase, − refund), `currency*`, `merchant_raw*`; optional `txn_id`, `posted_date`, `merchant_brand`,
  `parent_company`, `ticker`, `mcc`, `channel` (online|in_store|unknown), `card_type`, `member_country`,
  `member_state`, `member_zip3`, `income_band`, `income_min`, `income_max`, `age_band`, `weight`.
- `panel_member` (optional): `panel_member_id*`, `first_seen`, `last_seen`, `income_band`, `income_min`,
  `income_max`, `age_band`, `member_state`, `member_zip3`, `weight`.
- `panel_agg` (vendor aggregates, long format): `source*`, `period_type*` (D|W|M|Q), `period_start*` or `period_end`
  (a file with only the end, "week ending", gets the start derived: W six days back, M the 1st, Q three months back),
  `entity_type*`, `entity_id`, `entity_name*`, `ticker`, `metric*` (sales|transactions|customers|avg_ticket|
  sales_per_customer|transactions_per_customer|new_customers|retention|share_of_wallet), `value*`, `unit`,
  `currency`, dimensions `income_band`, `age_band`, `geo_level`, `geo_code`, `channel`, `card_type`,
  `panel_normalized`, `as_of`. A dimension cell `All` / `Total` / `*` / `Todos` / `Grand Total` (any case, and the
  like) marks the total row, never a band; an Excel subtotal such as `Online Total` stays a group of its own; a vendor
  row goes to the app period of its middle day; a row without `period_end` lasts one vendor period (`end_from_start`),
  for Observed, Cohorts and ALTD and for the first / last of the feed and of its brands (a monthly file through
  December ends on the 31st). In a wide file a metric cell that is no number (`NaN`, `NA`, `#DIV/0!`) leaves out that
  metric only: the row's other metrics are kept, the report counts the cells left out in `skipped` (`{reason: cells}`)
  with `skipped_examples` (`{reason: [lines]}`) and a note; a row is rejected (`bad_value`) only when none of its
  metrics reads.
- A manifest per import: `vendor`, `product`, `schema_version`, `delivered_at`, `timezone`, `amount_sign`,
  `column_map`, `income_band_map` (`{label: [min, max]}`), `license_note`, `date_format` (automatic when absent:
  the first 20,000 rows decide DD/MM vs MM/DD, from a day above 12 or monthly / quarterly starts on the 1st; when they
  hold slash dates that do not decide, the date cells of the following rows are read too, writing nothing, until one
  decides, and the report says at which line; an import still undecided stops (400, nothing kept) at the first date only
  valid as DD/MM/YYYY or at an ambiguous `01/MM/YYYY` monthly / quarterly period start when the scan saw no slash
  monthly / quarterly start whose first field differs from 1; the ambiguity error names both readings), `decimal` (`","`: a dot only
  groups thousands, `1.234` = 1234 and `12.34` is rejected; automatic when absent: the number cells of the first 20,000
  rows decide when they read only one way — `1.234,56`, `12,34`, `0,5` -> `","`; `1,234.56`, `12.34` -> `"."`; both
  seen -> undecided, read as before; the choice is kept in the feed's manifest and noted in the report, and cells that
  read either way (`1.234`) bring only a warning note; NaN and infinities are rejected rows, `bad_amount` / `bad_value`).

Metrics on transaction-level data per brand and period: sales, transactions, customers (distinct members), ATV =
sales / transactions, transactions per customer, sales per customer, active panel members (members with any
transaction in the period), `sales_norm` = sales per 1,000 active members; y/y of each. Tenure inferred from purchases
gets a grace at both edges of the feed: a member first seen within it of the feed's first day counts from day one, and
one last seen within it of the last day counts through it. The grace is `secondmeasure.GRACE_GAPS` (5) × the median of the
members' mean gap between purchase days, kept between `GRACE_DAYS` (60) and `GRACE_MAX` (183); it is computed once per
feed and the normalisation note names the first and last grace windows whose panel size is inferred. Dates a `panel_member` file gives are used as they are, without grace, for
the members it lists (a listed member without a transaction and without `last_seen` keeps the grace at the end; a file
date equal to the member's first or last purchase counts as the file's only when the file lists every member with a
transaction and dates that edge for all of them, otherwise the grace applies). The import records what the file gave in
the feed's manifest as `members_file` `{file, members, first_seen, last_seen, unlisted}`; it is set by the import only,
never taken from the request. Cohort dimensions:
`income_band`, `channel`, `new_returning` (new = first transaction at the brand after ≥ 6 months of panel tenure
without one).

Product mix (Netflix-style): select the brand's rows; new sign-ups only; candidate amounts = the plan price in force
on the transaction date (seed table, `audience` new) plus k extra members; times (1 + state sales tax) when the
state is known, else a 0.5 % tolerance; exact match within $0.01 = classified, several = `ambiguous`, none =
`unclassified`; per period share by plan with n and the unclassified share.

Routes (all PERSONAL: the user's imported data):

- `GET /api/smf/feeds` → `{"feeds": [{"id", "name", "vendor", "kind": "txn"|"agg", "synthetic", "imported_at",
  "rows", "members", "first", "last", "period_types": ["D"|"W"|"M"|"Q", ...]|null, "brands": [{"brand", "ticker",
  "rows", "period_types": [...]|null}], "license_note"}]}` (`period_types` is ordered D, W, M, Q for aggregates feeds
  and null for transaction feeds; the `feed` in `POST /api/smf/import` carries it too).
- `POST /api/smf/import/preview` `{"path", "delimiter"?, "encoding"?}` → `{"file", "delimiter", "columns", "sample",
  "suggested": {canonical: column}, "suggested_members", "date_format_guess": "DD/MM/YYYY"|"MM/DD/YYYY"|null,
  "decimal_guess": ","|"."|null, "kind_guess", "fields", "required"}` (`date_format_guess` also scans
  `suggested_members` `first_seen`/`last_seen` for unambiguous dates when the file has no transaction/aggregate date
  column).
- `POST /api/smf/import` `{"path", "name", "vendor", "kind", "column_map", "manifest"?, "delimiter"?, "members_path"?,
  "members_column_map"?}` → `{"ok", "feed", "report": {"read", "inserted", "rejected", "reasons": {...}, "examples":
  {...}, "skipped": {reason: cells}, "skipped_examples": {reason: [lines]}, "notes": [...]}}`. The main file is read
  with `delimiter`, else `manifest.delimiter`, else sniffed. The optional member file (`panel_member`, transaction
  feeds) is read with `delimiter`, else sniffed from its own header, and with the manifest's `encoding`, `decimal` and
  `income_band_map`; `members_column_map` needs `panel_member_id`. If the main file establishes a date order, the
  member file uses it and a date valid only in the opposite order returns 400 naming the member file; otherwise the
  importer scans mapped `first_seen`/`last_seen` cells for unambiguous (`day > 12`) dates, and names the member file
  in the report with the detected order or the `MM/DD/YYYY` warning for undecided slash dates. The UI sends the
  top-level `delimiter` only when both files use it.
- `POST /api/smf/demo` `{}` → creates the synthetic DEMO feed (name starts with "DEMO", `synthetic: true`).
- `POST /api/smf/feeds/<id>/delete` (on a feed still importing: stops that import, which ends with 400 "import
  cancelled: the feed was deleted" and leaves no rows)
- `GET /api/smf/brands?feed=` → `{"brands": [{"brand", "ticker", "rows", "sales", "first", "last", "period_types"}]}`
- `GET /api/smf/observed?feed=&brand=&period=W|M|Q&breakout=none|income_band|channel|new_returning` →
  `{"feed", "brand", "period", "periods": [{"start", "end", "label"}], "metrics": {"sales": [...],
  "transactions": [...], "customers": [...], "atv": [...], "tpc": [...], "spc": [...], "members": [...],
  "sales_norm": [...]}, "yoy": {same keys}, "breakout": {"dim", "groups": [{"key", "metrics": {...}, "yoy": {...}}]}
  |null, "synthetic", "notes"}`
- `GET /api/smf/mix?feed=&brand=&period=Q&country=US` → `{"periods": [...], "plans": [{"plan", "shares": [...],
  "n": [...]}], "unclassified": [...], "ambiguous": [...], "n_new": [...], "price_table": [...], "synthetic",
  "notes"}`
- `GET /api/smf/cohorts?feed=&brand=&dim=income_band&period=Q` → `{"periods": [...], "series": [{"cohort",
  "yoy": [...], "sales_norm": [...], "members": [...]}], "synthetic", "notes"}`
- `GET /api/smf/prices?merchant=&country=` and `POST /api/smf/prices` (add / delete a row).

`secondmeasure.py` (public Python facade, no routes):

```python
def spend_index(group_by: str = "sector", tier: str | None = None, start: str | None = None) -> dict
    # for the econ session's WMA dataset: {"title", "source", "ingested_at", "stale", "tiers", "tier",
    #  "nodes": [{"id", "parent", "label", "naics", "channel"}], "daily": {node_id: [[date, value, provisional]]},
    #  "unit": "usd_panel_normalized", "synthetic": bool, "feed": {...}}; root = total, children sum to parent.
    # group_by "channel" gives the channel tree. No feed with data -> LookupError ("no panel feed").
def feed_metrics_for(sec: str) -> list[str]                       # feed_* metric ids available for a ticker
def metric_series(sec: str, metric: str) -> dict                  # daily flow series (sales, transactions)
def metric_by_periods(sec: str, metric: str, periods: list[dict]) -> list[dict]   # exact per-period values
```

## 9. UI (WP7 `ALTD`, WP8 `SMF`)

- `ALTD` (needsSecurity, e.g. `WING US Equity ALTD`): tabs Overview, Quarter-To-Date, KPI Correlation, Trend
  Analysis, Inflection (`pageTabs`, key `altd`). KPI Correlation: Reported KPI select, vs Data Source select,
  Consensus check box, Estimate Adjustment check box with a "?" explanation, Growth select (Year-over-Year),
  2Y / 3Y / 5Y / Max (8 / 12 / 20 / all quarters); line pane (reported, estimate, consensus with markers) over a
  histogram pane of the difference (positive / negative colours); legend with the latest values; a transposed table
  (fiscal periods as columns grouped by fiscal year; rows: period end, estimate, reported, difference, consensus);
  statistics cards. Trend Analysis: the provider → metric check-box tree (unavailable metrics disabled with the
  reason; a brand's own gap with Break out by brand is listed in the Unavailable note with the brand and disables
  the metric only when no brand has a line of it), Break out by, Growth, Period, 6M / 1Y / 3Y / 5Y / Max and date
  inputs, multi-line chart. Inflection: state, y/y now, ~3 months ago, ~6 months ago (same labels in W and M mode;
  the tooltip names the period read), z, last inflection. KPI Correlation axes: values × 100 without a unit, % in
  the sub-header, p.p. in the difference pane's label. Edit mapping: an unmapped company starts from the entity
  template without a `spend` key (the category panels stay automatic, `spend.for_ticker`, until a `spend` list is
  given; an empty list turns them off; the editor says so in a note), `apps.cc` from the country (BR → br, otherwise
  us); Save stays disabled until the text changes.
- `SMF` (PersonalBB Second Measure — data feeds; aliases `SMDF`, `PBSM`): tabs Panels (category spend heatmap and
  charts, income cohorts), Feeds (list, import with preview and column mapping, DEMO), Observed, Product Mix
  (100 % stacked bars per quarter), Cohorts. A synthetic feed shows a permanent warning banner. On an aggregates
  feed Product Mix explains that it needs a transaction feed, Cohorts shows the vendor's sales y/y without member
  columns, and Observed offers no New vs returning breakout. The import form pre-selects the date order and the decimal
  separator the main preview read (`date_format_guess`, `decimal_guess`; automatic when null). For a transaction feed it
  takes an optional member file (`panel_member`), sent as `members_path` + `members_column_map`: its own path and
  preview, and a column map over the preview's `fields.member` with `panel_member_id` required; the member preview's
  `date_format_guess` is shown without pre-selecting `Dates` while automatic and the main guess is null, and warns when
  it contradicts `Dates` or the main preview's guess. On an aggregates feed, Observed and Cohorts offer the periods the
  selected brand's rows come in (`period_types`, W included, plus W, M and Q when it has daily rows, falling back to
  the feed-level `period_types`), opening on the first of Q, M, W without overwriting a saved preference. Where the
  brand lacks rows of the requested type (or lacks daily-summable totals/cohort rows for that type), Observed sums
  daily sales/transactions and Cohorts sums daily band sales (returning `source_period`), with per-series partial
  coverage suppressing y/y on truncated periods. On an aggregates feed, Observed leaves
  out the Active members tile and column, and leaves out the Sales per 1k members chip, tile and column unless the
  answer has values. A request the worker refuses (400/404, e.g. a period the brand's rows do not come in) shows the
  worker's message in the page, and the toolbar stays. An empty y/y chart says the feed needs more than a year of data
  only when the metric has values but no y/y yet; otherwise it says the feed has no such values (Observed) or no
  cohorts for the period (Cohorts).

## 10. Assistant (ASK) classes

- `/api/altd/catalog`, `/api/altd/<sec>`, `/kpi`, `/qtd`, `/trend`, `/inflection`: PUBLIC, through `REDACT`
  (`altd.redact_public`) unless the personal opt-in is on: an answer built from the user's own mapping
  (`custom_mapping: true`: the overview and its kpi / qtd / trend / inflection) becomes a stub `{sec, fixture,
  custom_mapping: true, notes: [the bilingual personal-mapping note], sources: []}`; otherwise rows with `manual: true`
  and custom catalogue entries are removed, and so is every value an imported feed gave (SMF is PERSONAL). That means
  the `feed_*` rows of `datasets`, of `metrics` (QTD, inflection), of `series` and of `unavailable`. In a KPI answer
  whose metric is `feed_*`, the reported KPI and the consensus stay; `metric`, `stats` and each period's and the open
  row's `estimate_raw`, `estimate_adj`, `difference`, `method`, `coverage` and `through` become null, and only the
  `not_reported` / `derived_q4` / `partial` flags stay. An overview `headline` whose metric is `feed_*` becomes null.
  Also removed: `feed_*` entries of `options.metrics`, sources whose id starts with `smf:`, and notes about a `feed_*`
  metric. When a history-free query explicitly requests a licensed-feed metric, redaction retains the fixed bilingual
  ASK settings hint in the unavailable KPI stub and note, the unavailable QTD row, or the trend/inflection unavailable
  entry (independent of whether any feed is installed). Values a feed row decided are recomputed (QTD `quarter.through`, the trend's `start` when it was a dropped
  feed line's first date). `synthetic` is dropped once nothing synthetic is left. The handler's answer itself is not
  changed. `/api/altd/capture/status`: NEVER.
- `/api/spend/*`: PUBLIC.
- `/api/smf/*`: PERSONAL.
- Tables: `altd_kpi`, `altd_consensus` PERSONAL (they follow the user's tickers and hold manual entries); capture
  tables PERSONAL (their universe includes user-added tickers); kv caches of public data PUBLIC; the consensus
  capture writes none for tickers outside the curated file (Yahoo is asked without `yf:qs:` / `eeg:snap:`), and a
  history-free call writes no `altd:kpi8k:` mark (PERSONAL) and no `altd_kpi` row. The kv namespaces `altd`,
  `wikiviews`, `gtrends`, `tranco` and `appstores` are PERSONAL (their keys name the user's tickers, articles,
  terms, domains, apps and storefronts); `alltheplaces` is PUBLIC.
