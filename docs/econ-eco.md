# ECO: economic calendar API and method

ECO is the CAL function upgraded to a world economic calendar. It has one row per release, with survey, actual,
prior and revised prior. It adds relevance bars, the reference period, categories, a region and group browser,
built-in calendars and the release history of each indicator, with surprises and standardised surprises.

The worker side has five parts:

| Module | Role |
|---|---|
| `econcal.py` | `GET /api/calendar`: official BR/US rows plus the market feeds, filters, display fields |
| `globalcal.py` | loads, caches and merges the three market feeds (TradingView, ForexFactory, FXStreet) and decorates the rows |
| `sources/fxstreet_calendar.py` | FXStreet client: week of releases, one indicator's history, indicator metadata |
| `ecocal.py` | `GET /api/calendar/regions`, `/api/calendar/presets`, `/api/calendar/event` |
| `surprise.py` (SURP) | point-in-time consensus snapshots; now also keeps the pre-release prior and the revised prior apart |

Every change is additive. Existing fields, routes and defaults are unchanged: `feeds=1` still means TradingView plus
ForexFactory, and FXStreet comes in only with `feeds=all` or `feeds=…,fxs`.

## 1. Sources and their status

| Source | What it brings | Access | Status |
|---|---|---|---|
| IBGE, BCB (Copom, Focus), FRED, Fed | official BR/US rows (they always win) | official APIs, FRED needs `FRED_API_KEY` | official |
| TradingView calendar | ~27 countries; forecast, actual, previous, unit and scale, 3-level importance, category, reference period | keyless, unofficial | personal use, not redistributed |
| ForexFactory | this week only, 13 countries plus World, forecast (cross-check `xcheck`), 3-level impact | keyless, unofficial, rate-limited (cached 1 h, answers HTTP 429 when hit often) | personal use, not redistributed |
| FXStreet calendar (`calendar-api.fxstreet.com`) | ~49 countries, past and future weeks; consensus, actual, previous **and revised**, 4-level volatility, preliminary flag, period date and type, unit and scale, category; per-indicator history back to ~2013 | keyless, unofficial; answers only with the `www.fxstreet.com` Origin/Referer (401 without) | personal use, not redistributed |

Every row says where it comes from. `source` names each feed whose figures the row shows (`"IBGE + TradingView +
FXStreet"`), and every value dict carries its own `source`. The UI must keep both visible. The relevance bars are a
**proxy** (section 4), and the label says so (`relevance_src`).

## 2. `GET /api/calendar` (extended)

Parameters (all optional):

| Param | Values | Notes |
|---|---|---|
| `from`, `to` | `YYYY-MM-DD` | default today−3 … today+21, at most 200 days. Market rows are cut by their UTC day: the CAL screen asks one day more on each side and keeps the rows whose day in the chosen time zone is in its window |
| `region` | `ALL` \| `BR` \| `US` \| `GLOBAL` | unchanged |
| `countries` | comma list of ISO-2 codes and/or group ids | GLOBAL only. Groups: `EU` (legacy: EU, DE, FR, IT, ES, NL), `UK`, `G7`, `G20`, `EU27`, `EA`, `EM`, `BRICS`, regions `AMER`, `EUROPE`, `APAC`, `MEA`, and `WORLD`/`GLOBAL` (every covered country plus `WLD`) |
| `feeds` | `0` \| `1` \| `all` \| `tv,ff,fxs` | `""`/`0` = none (GLOBAL: tv+ff); `1`/`true` = tv+ff (the legacy default); `all`/`2` = tv+ff+fxs; a list picks feeds; unknown feed → 400 |
| `relevance` | `1`–`4` | minimum bars; otherwise 400 |
| `category` | comma list of `cb, auctions, inflation, labor, activity, consumption, housing, trade, energy, fiscal, money, holiday, other` | unknown id → 400 |

The response keeps `from, to, region, countries, events, today, sources, fixture` and adds `feeds` (the feed ids
used). `sources` has one status per source (`ingested_at`, `stale`, `error`). FXStreet appears as `"FXStreet"`.

Outside the official BR/US window (≈ 2 months back and 5 ahead), `sources.janela` is `{"error": null, "note": "…"}`
when feeds are on: the market feeds still cover those weeks, so it is not an error. With feeds off, the old error is
kept.

### New fields on every event

All fields are additive and also present on official rows. Missing data is `null`, never 0.

| Field | Meaning |
|---|---|
| `period_label` | reference period as the calendar prints it: `"Oct"`, `"Nov P"`, `"Nov F"`, `"Q3 A"`, `"Q3 S"`, `"Q3 T"`, `"Nov 27"` (weekly/daily), `"2026"`, `"H1"`; decisions and minutes without a period show the meeting date (`"Dec 9"`) |
| `ref` | reference period text (`"Oct 2026"`, `"Q3 2026"`, `"Nov 27, 2026"`); FRED rows, which have none of their own, now take it from the matched market row |
| `relevance`, `relevance_src` | 1–4 bars and how they were derived (section 4) |
| `category`, `category_src` | PersonalBB category id (section 5) and the feed's own category (`"FXStreet:Labor Market"`, `"TradingView:lbr"`) |
| `currency` | ISO currency of the country (`EUR` for the euro area and its members) |
| `unit`, `scale`, `digits` | display hints: unit (`%`, `$`, `BRL`, `mil`…), K/M/B/T scale, decimals of the row |
| `survey` | `{value, unit, scale, source, text}`: the survey the row shows (section 3) |
| `revised` | `{value, unit, scale, source, text}`: the prior as revised by this release (FXStreet); `null` when unknown |
| `xprior` | the other feed's prior when it differs from the one shown (TradingView's `previous` is already the revised figure after a release) |
| `text` (on `actual`, `consensus`, `prior`, `revised`, `survey`, `xcheck`, `xprior`) | display text: `"-$137.0b"`, `"7.739m"`, `"0.3%"`, `"195k"`, `"12.6b BRL"` |
| `event_key` | key for `/api/calendar/event`: `fxs:<indicator id>` when FXStreet knows the indicator, else the SURP id (`US:CPI`, `US:tv:<slug>`) |
| `event_id`, `fxs_id` | FXStreet indicator id and release id (merged rows) |
| `preliminary`, `tentative`, `speech` | FXStreet flags (`tentative` = time not confirmed) |
| `fxs_ratio_deviation` | FXStreet's own standardised deviation of the release (its method, not ours) |
| `market_title` | on official rows: the title of the market row that was folded in |
| `ticker` | TradingView symbol of the indicator, when known |

`consensus` keeps its old meaning: the official/legacy consensus (Focus, else TradingView's forecast). `survey` is
the new display field.

Display text rules (`globalcal.value_text`):
- Scales print in lower case after the number: `7.739m`.
- A currency symbol goes before the number (`-$137.0b`); a 3-letter code goes after it (`12.6b BRL`).
- `%` units print `%`. BR `mil` values print as `k`, and `pedidos` divided by 1000 as `k`.
- Each row has one `digits` value, the most decimals of its figures (≤ 3; ≤ 2 for official values). A row of small
  unscaled numbers (an index, a rate) has at least one decimal.
- A figure never prints more decimals than it has: `8.6b` next to `9.32b`, not `8.600b`.
- Negative zero prints `0.0%`.

### Merge rules (one row per release)

1. **Official BR/US rows win.** A market row for the same release (same country, same day, time within 180 min,
   title matching `OFFICIAL_MATCH[key]`, which now includes FXStreet's titles) only fills what the official row
   lacks: consensus, prior, actual, revised, converted to the official unit. It also brings `ref`, `period_label`,
   relevance, category, `event_id` and the FXStreet consensus for `survey`.
2. **TradingView rows** for every requested country.
3. **ForexFactory** cross-checks TradingView (same country, ±10 min, similar title) and fills in for it. Its forecast
   becomes `xcheck`, and FF rows without a twin are listed on their own.
4. **FXStreet** (`feeds=all`) is matched against the market rows. The country must be the same, and the time within
   ±10 min (or both all-day on the same date). The score is the title-token similarity, +0.25 for each figure pair
   that agrees and −0.15 for each pair that disagrees. A pair is accepted at ≥ 0.5, or ≥ 0.25 when it is the only
   candidate, and twins are assigned best score first, one each.

   On a twin, FXStreet brings:
   - `revised`;
   - its `previous` as the prior (the prior as first reported). TradingView's differing value goes to `xprior`;
   - its consensus (preferred `survey`);
   - the 4-level relevance;
   - the period with the preliminary flag;
   - the category and the indicator id.

   FXStreet values are rescaled to the twin's K/M/B/T scale and take the twin's currency when they have none.
   Unmatched FXStreet rows are listed on their own (`source: "FXStreet"`).

## 3. Survey preference

`survey` = the first available of **Focus median** (BCB, official BR rows) → **FXStreet consensus** → **TradingView
forecast** → **ForexFactory** (`globalcal.SURVEY_SOURCES`). `survey.source` names the one used. A row with none has
`survey: null` (shown as "—").

## 4. Relevance (1–4 bars, a proxy)

- FXStreet rows and twins use FXStreet's volatility: NONE → 1, LOW → 2, MEDIUM → 3, HIGH → 4.
  `relevance_src = "FXStreet volatility"`.
- Otherwise relevance = the feed's 3-level importance + 1 (TradingView's −1/0/1 already maps to 1–3; FF's
  low/medium/high to 1–3). `relevance_src = "TradingView importance (1–3) + 1"` (or ForexFactory), or `"PersonalBB release table
  (importance 1–3) + 1"` for official rows without a market twin.

These bars are not an official ranking. The "Market Moving" preset is `relevance ≥ 3`.

## 5. Categories

`cb` (central banks: decisions, minutes, speeches, press conferences), `auctions`, `inflation`, `labor`, `activity`,
`consumption`, `housing`, `trade` (trade and capital flows), `energy`, `fiscal` (fiscal and politics), `money`,
`holiday`, `other`. The names are bilingual in `globalcal.CATEGORY_NAMES` and `/api/calendar/presets`.

A row's category is chosen in this order:
1. Official BR/US key (`IPCA` → inflation, `PAYROLL` → labor…).
2. Holiday, then decision or minutes → `cb`.
3. The FXStreet category, else the TradingView category.
4. A central-bank title (rate decision, monetary policy, minutes, press conference, governor, speech/speaks/testifies,
   or a central-bank acronym such as Fed, ECB, BoJ, BoE, Copom) → `cb`.
5. Title keywords.
6. `other`.

## 6. `GET /api/calendar/regions`

No parameters. Returns:
- `tree`: World → Americas / Europe / Asia-Pacific / Middle East & Africa → countries. Each country has
  `{code, name [pt, en], region, currency, feeds [tv, fxs, ff], official […]}`.
- `groups`: G7, G20, EU27, EA, EM, BRICS, each with `codes` and a bilingual `note` naming the members the feeds do not
  cover.
- `countries` (by code), `aliases` (EU, UK, GLOBAL), `feeds`, `unplaced`, `source`, `note`.

Every id is accepted by `/api/calendar?region=GLOBAL&countries=<id>`.

## 7. `GET /api/calendar/presets`

No parameters. These are the built-in calendars as `/api/calendar` queries (`id, name [pt, en], query, path, note,
builtin`):
- `all`: every release.
- `cb`: central banks.
- `auctions`: government bond auctions.
- `market_moving`: relevance ≥ 3.
- `BR`, `US`, `EA`, `G7`.

All of them use `region=GLOBAL&feeds=all`. The response also lists the vocabularies: `categories`, `relevance`
(level names) and `survey_sources`.

## 8. `GET /api/calendar/event` (release history)

| Param | Meaning |
|---|---|
| `key` | a row's `event_key` (`fxs:<uuid>`, or a bare uuid), a SURP id (`US:CPI`, `BR:IPCA`, `US:tv:<slug>`), or any other row id together with `country` and `title` |
| `country`, `title` | ISO-2 (UK → GB) and the English title; used to find the FXStreet indicator when there is no id |
| `series` | linked series id (default: the official series of the release, e.g. `FRED:JTSJOL`, `SGS:433`; Copom → `SGS:432`, FOMC → `FRED:DFEDTARU`) |
| `n` | most recent releases returned (default 120, 1–400) |
| `vint=1` | adds the linked series' revisions (VINT, the last 24) |

How the indicator is found:
1. `fxs:<id>` is used as is.
2. Otherwise the FXStreet weeks of the country from 42 days back to 14 days ahead are searched. An official key uses
   `OFFICIAL_MATCH`; a title uses token similarity ≥ 0.5 (an exact title wins), and the most recent row breaks ties.
3. The SURP tables are read for the indicator, then for `<CC>:<official key>`, then for `<CC>:tv:<slug of title>`.
4. With neither FXStreet nor SURP history the route returns 400 (`LookupError`, bilingual message).

Each row (`rows`, newest first) has these fields:
- `date`, `at`, `period_date`, `period_label` (FXStreet's period; the year of a MONTH / QUARTER period is fixed to the
  latest period start at most 62 days after the release day, so a year-off quarter is corrected and a survey that
  names the coming month, e.g. December released on 24 Nov, keeps its year);
- `survey`, `actual`, `prior`, `revised`, each `{value, unit, scale, source, text}`;
- `fxs_ratio_deviation`, `better`, `sources`;
- `surp`: the SURP snapshot (consensus with source, origin, `captured_at`; first-print actual; pre-release prior
  with `prior_seen_at`; `prior_revised`);
- `surprise`, `surprise_z`, `z_n_prev`, `surprise_reason`.

FXStreet and SURP rows are joined by release day.

The survey of a row is FXStreet's archived consensus, else the SURP snapshot (`"SURP (Focus, snapshot)"`, or its
backfill origin).

- **Surprise** = actual − survey, only when the units agree.
- **Standardised surprise** z = surprise / sd(earlier surprises of the indicator): the sample sd (n−1), only with at
  least `surprise.MIN_N` (8) earlier surprises and sd > 0, with no look-ahead. `null` otherwise, with
  `surprise_reason` saying why.
- `fxs_ratio_deviation` is FXStreet's own standardisation, shown apart and never mixed with z.

Top-level fields:
- `key`, `event_key`, `event_id`, `indicator`, `country`, `title [t, t]`;
- `category`, `category_name`, `category_src`, `unit`, `scale`, `digits`, `period_type`;
- `rise` (POSITIVE = higher is better), `agency`, `agency_url`, `description`;
- `series`, `series_cmd` (`SERIES <id>`), `vintages`;
- `next`: the next scheduled release that is not published yet (date, time, period, consensus, previous), or
  `null`;
- `rows`, `order`, `stats`: `n`, `n_actual`, `n_survey`, `n_revised`, `n_surprise`, `mean_surprise`, `sd_surprise`,
  `beat`, `miss`, `inline`, `min_n`, `first`, `last`;
- `sources` (status per source), `source`, `notes` (bilingual), `ingested_at`, `stale`, `error`.

## 9. SURP: pre-release prior and revised prior

`surprise_release` gains four columns: `prior_seen_at`, `prior_revised`, `prior_revised_unit` and
`prior_revised_seen_at`. They are added at open by `surprise._db()`, with literal `ALTER TABLE … ADD COLUMN`
statements catalogued in `schema.CATALOGUE`.

- Before the cut-off, each capture replaces `prior` and `prior_seen_at`, so the row keeps the last prior seen
  before the release. For FRED-backed US rows, `econcal.attach_values` treats a release dated today whose time `at`
  has not come yet as upcoming (prior = latest observation, no actual), so the morning captures do not store the
  observation from two periods back.
- After the cut-off, `prior` is never overwritten. It is filled only if it was empty, which happens when a release is
  first seen after its cut-off.
- A different prior seen after the cut-off goes to `prior_revised` (+ unit, `prior_revised_seen_at`). So does a
  source's own `revised`. The latest value wins.
- Exception: after the cut-off, a FRED-backed row whose series has not been updated yet (its actual has the same
  period as the previous release's, counted in `stale_actuals`) carries the prior from two periods back. That prior
  is ignored: it neither fills an empty `prior` nor goes to `prior_revised`.

## 10. Caching (kv namespace `cal`, already PUBLIC for ASK)

| Key | TTL |
|---|---|
| `cal:tv:<monday>:<countries>`, `cal:fxs:<monday>:<countries or *>` | 20 min for the current week (actuals come in), 3 h for future weeks, 24 h for past weeks |
| `cal:ff:…` | 1 h (ForexFactory is never polled harder) |
| `cal:fxs:meta:<id>` | 7 days (`fxstreet_calendar.TTL_META`) |
| `cal:fxs:hist:<id>` | 6 h (`fxstreet_calendar.TTL_HISTORY`) |

Weeks are fetched in parallel (3 threads). A failing week or feed only removes its own rows: the other feeds are
still shown, and the failure is reported in `sources` (`error`, `stale`).

## 11. Known limits

- FXStreet, TradingView and ForexFactory are unofficial endpoints and can change without notice. There is no canary
  for FXStreet yet.
- US official rows need `FRED_API_KEY`. Without it the US releases still appear through TradingView and FXStreet,
  labelled as such.
- When two feeds disagree on both title and figures, the same release can show twice (once per feed). Example:
  Michigan 1-year inflation expectations.
- ForexFactory rate-limits (HTTP 429) when it is fetched repeatedly with an empty cache. Its rows are then missing and
  `sources.ForexFactory.error` says so.
- Relevance is a proxy, and categories are PersonalBB's own mapping of the feeds' categories.
