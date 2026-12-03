# FEDS and BECO: Fed sentiment tracker and the PersonalBB Economics hub, API and method

**FEDS** reads Federal Reserve communication and scores it with PersonalBB's own lexicon. It covers FOMC
statements, FOMC minutes, Board speeches and congressional testimony, and builds:

- a hawkish/dovish score for each document;
- a rolling index;
- a per-speaker table;
- a sentence-by-sentence view with every matched phrase, for highlighting.

**BECO** is the "PersonalBB Economics" hub. It shows:

- the latest in-house indicators;
- the high-relevance releases of the next 7 days;
- recent surprises;
- the directory of economics functions.

The source is public and keyless: federalreserve.gov pages, RSS feeds and the JSON lists the site's own archive pages
read. Every answer says "Calculado pelo PersonalBB com dados do Federal Reserve / Computed by PersonalBB using data from the
Federal Reserve" (`attribution`) and names its source. Scores are a model and are labelled as one (`model: true`, `method`). A
document that has not been read yet has a `null` score and is counted as pending, never as zero.

| Module | Role |
|---|---|
| `fedsent_lexicon.py` | pure, stdlib: the phrase rules, subjects and direction words, negation / intensity handling, sentence and document scoring (`VERSION = "feds-lex-2"`) |
| `sources/fedfeeds.py` | federalreserve.gov: lists (FOMC calendar page, historical pages, RSS feeds, JSON archives), the article parser (`html.parser`), URL checks, caching |
| `fedsent.py` | the four routes, the score cache, the background download, the index / speaker / headline maths and the BECO hub |
| reused, unchanged | `kvcache.cached`, `net.get_bytes`, `nowcast.h_nowcast`, `econcal.h_calendar`, `surprise.h_overview`, `sources/fred.public_many` (GDPNow), `ecfc.recession_prob` + `ecfc.resolve` |

## 1. Routes

### `GET /api/econ/fedsent`

The index, the documents and the speakers for a period. It reads only what is cached: the lists are fetched when they
are older than their TTL, but a document's text is downloaded only with `backfill=1`.

| Parameter | Values | Default |
|---|---|---|
| `from`, `to` | `YYYY-MM-DD`; at most 6 × 366 days; nothing before 2006-01-01 | two years before `to`; today |
| `kind` | `statement`, `minutes`, `speech`, `testimony`, `all`, or a comma list | `all` |
| `window` | rolling window of the index in days, 7–730 | 90 |
| `min_hits` | matched cues a document needs to enter the index, 1–50 | 3 |
| `backfill` | `1` downloads, in the background, the documents of the period that are not cached yet (a side effect: see §6) | off |

The answer:

```
{
  from, to, kinds: [...], window_days, min_hits,
  index: [{date, score, kind, rolling, n_window, speaker, url}],   // oldest first; documents with in_index
  documents: [{date, kind, kind_label: [pt, en], title, speaker, role, location, url, meeting, date_estimated,
               scored, score, hawk, dove, words, net_per_1000, hits, topics: {policy|inflation|labor|growth|balance_sheet: score|null},
               top_phrases: [{text, polarity: hawk|dove, weight}], in_index}],   // newest first
  by_speaker: [{speaker, role, n, mean, last_date, last_score, last_url}],      // speeches and testimony in the index
  headline: {value, n, value_3m_ago, n_3m_ago, date_3m_ago, change_3m, window_days,
            last: {date, kind, score, speaker, url}, last_statement: {date, score, url}},
  counts: {listed, scored, in_index, pending, no_signal},
  pending, status: ready | loading | partial,
  backfill: {state: idle|running|done|off, done, failed, queued, readers, started_at, ended_at, last_error},
  method: {pt, en}, lexicon_version, attribution: [pt, en], source, source_url,
  ingested_at, stale, errors: {list name: message}, error, fixture
}
```

Notes on the fields:

- **`score`** is `null` in two cases: the document is pending (`scored: false`), or it was read and nothing matched
  (`hits: 0`).
- **`no_signal`** counts the documents that were read but have fewer than `min_hits` cues, such as a
  bank-supervision speech or an opening remark. Those documents are listed but stay out of the index.
- **`rolling`** is the mean score of every index point in the `window` days up to that point's date, that point
  included. `n_window` is the number of points in that window.
- **`headline`**:
  - `value` is the rolling value at `min(today, to)`.
  - `value_3m_ago` is the same calculation 91 days earlier (`date_3m_ago`), and `change_3m = value − value_3m_ago`.
  - `last` is the newest document in the index; `last_statement` is the newest statement.
- **`status`**:
  - `ready`: every listed document is scored.
  - `loading`: a backfill is running, so poll until `ready`.
  - `partial`: some documents are pending and no backfill is running.
- **Dates:**
  - A statement is dated by its URL, which is the last day of the meeting.
  - Minutes are dated by the "Released …" note on the calendar page, or by the press-release date in the feed.
    When neither exists, the date is the meeting plus 21 days, with `date_estimated: true`.
  - `meeting` is the meeting date.
- **`errors`** names each list that failed, for example `"FOMC 2019"` or `"speech JSON"`. The other lists still
  answer, and the last good copy of the failed list is used when there is one (`stale: true`).

### `GET /api/econ/fedsent/doc?url=`

One document, scored sentence by sentence, for the reader panel. `url` must be a federalreserve.gov statement,
minutes, speech or testimony page; anything else is a 400. The page is downloaded on first use and then cached for good.

```
{
  url, kind, kind_label, date (null for minutes: see the list), meeting, date_text, title, speaker, role, location,
  score, hawk, dove, words, net_per_1000, hits, topics: {topic: {hawk, dove, score}},
  top_phrases: [{text, polarity, weight, n}],               // 12 strongest, summed over the document
  sentences: [{i, text, h, hawk, dove, score, matches: [
      {start, end, text, polarity, weight, base, topic, rule, kind: phrase|pair, negated, intensity, modifier,
       subject?, cue?}]}],                                   // start/end index into `text`
  lexicon_version, method, attribution, source, ingested_at, stale
}
```

Headings (`h: true`, for example "Staff Review of the Economic Situation") are listed but neither scored nor counted
in `words`.

### `GET /api/econ/fedsent/lexicon`

The lexicon itself, for the method panel:

- `version`, `topics`, `method`;
- `phrases: [{rule, topic, polarity, weight, pattern}]`;
- `subjects: [{pattern, topic, up: hawk|dove}]` and `ignored` (the false friends);
- `up`, `down`, `negators`, `amplifiers`, `softeners`;
- `windows: {after, before, negation}` and `multipliers: {amplify, soften}`.

### `GET /api/econ/beco`

The hub. Each block runs in its own thread, and the route waits for them for at most `HUB_BUDGET` = 2.6 s. A block
that is still running answers `{status: "loading"}` and keeps warming its cache, so the next call has it. This is
measured live in §7: the first cold call took 2.6 s, and later calls take about 10 ms. A block that fails answers
`{status: "error", error}`; the other blocks are not affected.

| Parameter | Values | Default |
|---|---|---|
| `backfill` | `1` also starts the FEDS download for the hub's window, the last 455 days (`HUB_FEDS_DAYS` = 365 + the 90-day window, a side effect) | off |

```
{
  title: ["PersonalBB Economics", "PersonalBB Economics"], today, generated_at,
  indicators: [fedsent, nowcast_br, nowcast_us, recession?],     // the same objects as below, in display order
  fedsent:    {status, fn: "FEDS", label, unit, model: true, value, n, value_3m_ago, n_3m_ago, date_3m_ago, change_3m,
               window_days, last, last_statement,
               pending, scored, building, note, source, ingested_at, stale, error},
  nowcast_br: {status, fn: "NOWC", label, unit, model: true, month, mom, lo, hi, coverage, months: [...], quarter, qoq,
               gdp_qoq, gdp_lo, gdp_hi, last_print, low_coverage_months, note, errors, source, ingested_at, stale},
  nowcast_us: {status, id: "FRED:GDPNOW", label ("third-party model"), unit, model: true, quarter, value, prev_quarter,
               source, url, ingested_at, stale},
  recession?: {status, fn: "ECFC", country: "US", label, unit, value (%), kind: model|survey|market, horizon, source, url,
               as_of, definition, alternatives, model},
  calendar:   {status, fn: "CAL", label, days: 7, countries, events: [{id, at, date, time_known, country, title,
               importance, kind, ref, consensus, prior, source, cmd, url}], n, source, ingested_at, stale, error},
  surprises:  {status, fn: "SURP", label, rows: [{indicator, country, title_pt, title_en, date, release_at, ref, importance,
               actual, actual_unit, prior, consensus, consensus_source, s, z, n_prev}], formula, capture_start, note, error},
  directory:  [{fn, title: [pt, en], what: [pt, en]}],          // WMA, ECFC, ECTR, CAL, ECST, SURP, WIRP, NOWC, FOCUS,
                                                                  // INFL, CENB, FEDS, CALC, VINT
  attribution, loading: [block names still loading], fixture
}
```

The blocks:

- **FEDS:** the headline over the hub's 455 days. That window covers BECO's 12-month chart with its 90-day rolling
  line complete from the chart's first day. Without `backfill` it reads only cached documents. When none is
  cached, the block is `empty` with a note to open FEDS.
  - `building: true` while the background download is still reading the window. The headline can already be `ok`
    from the first documents read, so BECO keeps polling (up to 120 polls, 2.5 s apart, instead of 30), re-reads its
    12-month index on each poll and once more when the download ends, and the card says "reading Fed documents… (N
    pending)".
- **IBC-Br nowcast:** from `nowcast.h_nowcast`, cached for 3 h under `beco:nowcast:br:v2`. The headline month is the
  latest month whose indicators carry at least 50 % of the factor's weight (`HUB_MIN_COVERAGE`).
  - Months below that threshold stay in `months` and are named in `low_coverage_months`, with a note. Example: a
    month resting on one survey, with coverage 0.15.
  - The quarter's figures still include those months, and the note says so.
- **US nowcast:** the Atlanta Fed GDPNow through FRED's public CSV, labelled "third-party model". It is not a
  PersonalBB model.
- **Recession probability:** only when ECFC exposes `recession_prob(c)` and `resolve(country)`, as it does now. The
  value comes from ECFC's helper for the US:
  - the NY Fed yield-curve probit;
  - otherwise the SPF survey or a prediction market, with `kind` saying which.

  When ECFC does not expose the helper, the block is left out of the answer.
- **Calendar:** `econcal.h_calendar` for the next 7 days, for US, BR, EU, UK, JP, CN and CA. It keeps
  importance ≥ 3 and the events not past yet, at most 25. Cached for 20 min under the fixed key `beco:cal:v2`
  (`HUB_CAL_KEY`). The payload carries its `day`, and a copy from an earlier day is refetched at once. One key, not a
  key per day, so no dead row is left behind each day.
  The source errors are passed on in `error`; for example, the US official rows need `FRED_API_KEY`.
- **Surprises:** `surprise.h_overview(days=30)`, the 12 newest rows. When nothing has been captured, the block is
  `empty` and its note says that capture runs while the app is open.

## 2. Method: the lexicon (`fedsent_lexicon.py`)

It is a dictionary method, written for this product and kept in the open: every rule is listed by
`/api/econ/fedsent/lexicon`, and every match is returned with its offsets.

**Two kinds of rules**, matched on the lower-cased sentence with word boundaries:

1. **Phrases** (`PHRASES`, 42 rules) carry a fixed side and weight. The policy-rate rules weigh 2.0 and the
   others 1.0–1.5.

   | Topic | Hawkish examples | Dovish examples |
   |---|---|---|
   | Policy rate | "raise the target range", "additional firming", "ongoing increases in the target range", "higher for longer", "premature to cut", "does not expect it will be appropriate to reduce the target range", "rate cuts would be premature", "too accommodative" | "lower the target range", "further easing", "rate cuts", "less restrictive", "patient", "overly restrictive" |
   | Inflation | "upside risks to inflation", "expectations … unanchored", "lack of further progress" | "disinflation", "progress toward 2 percent", "downside risks to inflation" |
   | Labour | "labor shortages" | "downside risks to employment", "risks to employment have risen" |
   | Growth | "overheating" | "recession", "downturn", "slowdown" (0.5) |
   | Balance sheet | "reducing its holdings", "runoff", "taper purchases" | "slow the pace of runoff" (also "of balance sheet runoff"), "asset purchases" |

2. **Topic × direction pairs** combine a subject with a direction word near it in the same clause. The subject decides
   what "up" means:

   | Subject | Examples | "Up" reads as |
   |---|---|---|
   | Inflation | inflation, price pressures, core PCE prices | hawkish |
   | Labour demand | job gains, payrolls, wage growth, labor market | hawkish |
   | Growth | economic activity, consumer spending, GDP | hawkish |
   | Unemployment and slack | unemployment, the unemployment rate, slack | dovish |

   The direction words are `UP` ("elevated", "rose", "strong", "tight", "solid") and `DOWN` ("eased", "slowed",
   "softened", "weak", "moderated"). The direction word may sit up to 6 words after the subject or 3 words before it.

   Some subjects are listed only so that they are ignored: productivity, credit or revenue growth, asset and house
   prices, "price stability", "maximum employment", uncertainty, interest and mortgage rates, the target range.

**Clause rules**

- The clause stops at `;`, `:`, a dash or a bracket, and the negation scope also stops at a comma.
- A subject takes its nearest direction word, plus a second one after a contrast word: in "has eased over the past
  year **but** remains elevated", "eased" counts dovish and "elevated" hawkish.
- A direction word right before another subject belongs to that subject: in "…, low unemployment, solid consumer
  spending", "solid" goes with spending.
- A subject's first direction word is not looked for past a comma that opens a new clause (", and", ", but",
  ", while", ", whereas", ", as", ", which", ", reflecting", ", with") or past a comma right before the word. In "the
  unemployment rate remained at 4.1 percent, and higher tariffs…", "higher" is not read as unemployment rising. In
  "…demand imbalances related to the pandemic, higher food and energy prices", "higher" goes with energy prices
  (inflation), not with demand (growth). An aside that closes with a comma before the word is skipped: "Job gains,
  as reported by the BLS, have slowed" still reads labor down. A direction word inside the aside stops the search, so
  "Inflation, which had been high, has eased" gives no pair.
- Where phrases overlap, the longest one counts, and a pair never reuses the words of a phrase.

**Modifiers**

- **Negation** within the 4 words before a cue, or between a subject and its direction word, flips the side.
  - Negators: not, no, never, without, lack, less, hardly, n't, "yet to"…
  - Examples: "has not come down" (hawkish), "no longer elevated" (dovish), "lack of further progress" (hawkish).
  - Exception 1, goal clauses: "ensure … do not intensify" and "make sure expectations do not become unanchored" keep
    the cue's side, because a goal verb sits within 8 words (`PREVENT`).
  - Exception 2: "not sufficiently restrictive" stays hawkish (`NO_FLIP`).
  - Exception 3, emphatic collocations: a negator followed by "doubt", "question", "only", "hesitate" or "rule out"
    does not negate (`EMPHATIC_NEXT`, `EMPHATIC_NEXT2`). So "we will not hesitate to raise rates", "I would not rule
    out further rate increases", "there is no doubt that inflation remains too high", "little doubt" and "not only
    has inflation remained high" all stay hawkish. "We are not going to raise rates" still flips to dovish.
- **Intensity:** ×1.5 for amplifiers ("significantly", "well above", "sharply"); ×0.5 for softeners ("somewhat",
  "slightly", "a little", "edged").

**Scores**

- Sentence and document: `score = (hawk − dove) / (hawk + dove)`, from −1 (dovish only) to +1 (hawkish only); `null`
  when nothing matched.
- `net_per_1000 = (hawk − dove) × 1000 / words`, which keeps the size of the tilt.
- `topics` repeats the score per topic.
- `top_phrases` sums the weights per matched text.

**Limitations.** The method reads wording, not intent:

- It can misread irony, quotes of other people's views and hypotheticals ("if inflation were to rise…").
- It can misread long minutes paragraphs that describe several participants' opposite views. The minutes score is the
  balance of those views.
- Dissents count as written. For example, "preferred to raise the target range" scores hawkish in a statement that
  held rates.
- All kinds have the same weight in the index. Filter with `kind=` to see statements only.
- A bank-supervision or payments speech has few or no cues. `min_hits` keeps such documents out of the index rather
  than letting one word decide their score.
- KRNS's own lexicon (`krnsx.py`, for Fed, ECB and Copom statements) is a separate, older reader. FEDS does not change it.

`lexicon_version` changes whenever a rule changes. Scores are cached per version (`fedsent:sum:<version>:<url>`), so a
new version re-scores the cached texts without downloading them again.

- A request spends at most `RESCORE_BUDGET` = 1.5 s on scoring.
- The rest of the documents go to the background readers in cache-only mode (`start_backfill(urls, download=False)`),
  and the answer says `status: "loading"`. This happens without `backfill=1`, because nothing is downloaded.

Live, with 244 cached documents: the first answer after a version change took 1.65 s with 29 documents scored, the
readers scored the other 215 in 8.4 s, and no document was downloaded.

## 3. Lists and documents (`sources/fedfeeds.py`)

**FOMC statements and minutes**

- The calendar page (`/monetarypolicy/fomccalendars.htm`) holds the meetings of about the last five years. Each meeting
  has a statement link (`monetaryYYYYMMDDa.htm`) and a minutes link with its "(Released Month D, YYYY)" note.
  - A release note is taken only when it falls 1–90 days after the meeting, so a neighbouring meeting's note is never
    used.
  - "Longer-Run Goals" statements (`…b.htm`) and implementation notes (`…a1.htm`) are left out.
- Older years come from `/monetarypolicy/fomchistoricalYYYY.htm`. Only the links titled "Statement" are kept there,
  because that page links other press releases too.
- The monetary-policy RSS feed (`/feeds/press_monetary.xml`) adds what is newer than the cached calendar page. A minutes
  press release is mapped to its minutes page through the meeting date in its title. Discount-rate minutes and other
  releases are left out.

**Speeches and testimony**

- The RSS feeds (`/feeds/speeches.xml`, `/feeds/testimony.xml`) give the 15 newest items each, but name only the
  speaker's surname.
- The archive JSON (`/json/ne-speeches.json`, `/json/ne-testimony.json`) has every item since 2006, with the title and
  full name ("Vice Chair for Supervision Michelle W. Bowman") and the venue. The cached list keeps every item since
  `OLDEST_YEAR` = 2006, the same limit as `from=`, so an older period gets its speeches and testimony too.
- `split_speaker` separates the name from the role. The longest title wins: "Vice Chairman for Supervision and Chair
  of the Financial Stability Board Randal K. Quarles" and "Chair Pro Tempore Jerome H. Powell" give "Randal K. Quarles"
  and "Jerome H. Powell", so each person stays one row in the speakers table.
- The RSS surnames are mapped to the archive's full names.

**Document pages**

- The article (`#article` up to `#lastUpdate`) is read with `html.parser` into paragraphs. A bold lead followed by
  `<br>` becomes a heading.
- These parts are dropped:
  - share menus and `<sup>` footnote markers;
  - the "For media inquiries" and "Implementation Note issued" lines;
  - "Watch Live" and "Related Content";
  - everything after the footnotes rule (`<hr>`);
  - in minutes, the Attendance list.
- The page's own title, speaker line, location and date are kept.
- A minutes press-release URL is followed to the minutes page.
- A page that yields no paragraphs is an error (502), not an empty document.
- `check_url` accepts only `www.federalreserve.gov` paths of the four document shapes, which blocks SSRF and path
  tricks.

**Caching** (kv, namespace `fedsent`, public data):

| Key | TTL |
|---|---|
| `fedsent:list:calendar`, `fedsent:list:rss:{monetary,speech,testimony}` | 3 h (`TTL`) |
| `fedsent:list:json:v2:{speech,testimony}` (v2: every item since 2006; v1 kept 7 years) | 12 h (`ARCHIVE_TTL`) |
| `fedsent:list:hist:<year>` | 30 days (`HIST_TTL`) |
| `fedsent:doc:v1:<url>` (paragraphs, title, speaker, location) | 10 years (`DOC_TTL`): a published document does not change |
| `fedsent:sum:<lexicon version>:<url>` (scores, no sentences) | 10 years |

The hub keeps `beco:nowcast:br:v2` for 3 h and `beco:cal:v2` for 20 min. When a list fetch fails, the last copy
is served with `stale: true`, as `kvcache.cached` does everywhere.

## 4. Background download

`backfill=1` queues the listed documents that are not scored yet, newest first and at most 900 at a time.

- Up to 3 daemon readers fetch them, with a 0.25 s pause between pages; each reader closes its store connection at the
  end.
- Each page is parsed, cached and scored, and the scores are cached too.
- A failed page is counted (`failed`, `last_error`) and is not queued again for 10 minutes.
- In fixtures mode nothing is downloaded (`state: "off"`).

The same readers also do the cache-only re-scoring after a lexicon change (§2). That mode never touches the network
and has no pause.

A full two-year backfill (244 pages) took 44–45 s live.

## 5. Tests

`sidecar/tests/test_fedsent.py`, 37 tests, with the network patched. The pages are trimmed copies of real
federalreserve.gov answers: the calendar, a historical year, RSS, the JSON archive, a statement with its unclosed
`releaseTime` paragraph, minutes and a speech. The tests cover:

- **Lexicon:** pairs per topic, negation, goal clauses, `NO_FLIP`, intensity, longest phrase, policy and balance-sheet
  phrases ("pace of balance sheet runoff"), the verbatim 2022 and 2024 standing guidance, emphatic negators ("not
  hesitate", "no doubt", "not rule out"), a new clause after a comma, false friends, contrast and coordination,
  offsets, document maths, sentence split.
- **Parsers:** release-note dates (and the estimate when the note is missing), historical pages, RSS including
  `&#39;`, archive and speaker roles (long titles such as "Chair Pro Tempore"), the minutes title, `check_url`, and the statement, minutes and speech pages.
- **Assembly:**
  - the catalogue merge and per-year errors, speeches from before the last 7 years;
  - the read-only answer (everything pending, `null` scores), then `backfill=1` (`ready`);
  - no-signal counts and `min_hits`;
  - the rolling index, speakers, headline, kind filter and validation;
  - failed pages, fixtures mode, the doc and lexicon routes;
  - re-scoring after a lexicon version change without downloads, past the request budget too;
  - `side_effect_query`.
- **Hub:** blocks and directory, the time budget with a slow block and a failing block, the recession block with and
  without the ECFC helper, `building` while the download reads and the hub's 455-day window, the calendar's single kv
  row refetched on a new day.
- **Wiring:** skipped until the routes and kv namespaces are classified in `ai_exposure`.

`apps/desktop/tests/beco-core.test.ts` covers the screen's pure helpers, including `hubWaiting`, `pollCap` and
`fedReload` (BECO keeps polling and re-reads the 12-month index while `building` is true).

## 6. Wiring (shared files, added by the lead)

- **`app.py`:** `ROUTE_MODULES` already lists `"fedsent"`.
- **`ai_exposure.py`:**
  - `ROUTES["fedsent"]` holds the four patterns, all `PUBLIC`: they are public Fed texts and public macro data, with
    nothing from the user.
  - `SIDE_EFFECT_WHEN` holds `^/api/econ/fedsent$` and `^/api/econ/beco$` when `backfill` is not empty and not `0`,
    because that starts a download job.
  - `KV` gets `"fedsent"` and `"beco"`, both `PUBLIC`.
- **`sources_inventory.py`:** a new entry, `fed_communications`, for `sources/fedfeeds.py`. Then regenerate
  `docs/sources.md`.
- **No other registry changes:**
  - no new table, so nothing for `schema.CATALOGUE`;
  - no contracted flow, so nothing for `manifest.FLOWS`;
  - no CPU lane: the routes read cached scores, and after a lexicon change a request scores for at most 1.5 s
    before the background readers take over.

## 7. Live check (sandbox, 2026-12-03)

The check ran through `scripts/pbb_sandbox.py`, with throwaway state, against federalreserve.gov, FRED's public CSV
and the calendar sources. The scores below were made with lexicon `feds-lex-1`, before the review fixes of `feds-lex-2`
(standing guidance, emphatic negators, new-clause commas, "pace of balance sheet runoff"). The hub then read 200 days. The saved outputs are in the session scratchpad, `econ/api/beco/*.json`.

**Catalogue, last 2 years:** 244 documents in 1.6 s (17 statements, 16 minutes, 202 speeches, 9 testimonies), no list
errors.

**Single documents:**

| Document | Score | Hawk / dove | Words | Notes |
|---|---|---|---|---|
| Statement of 2026-10-28 | 1.0 | 6 / 0 | 174 | 5 cues: the dissents' "raise the target range…", "economic activity is expanding", "inflation remains elevated", "investment is robust" |
| Minutes released 2026-11-18 | 0.559 | 76 / 21.5 | 5,175 | 88 cues |
| Cook, 2026-11-20 | 0.828 | 42.5 / 4 | 2,665 | 40 cues |
| Bowman (supervision) and Waller (opening remarks) | `null` | 0 / 0 | n/a | no cue, so out of the index |

**Backfill and the 2-year answer**

- The backfill read 239 pages in 44 s, with none failed.
- The 2-year answer then took 0.02 s: 161 documents in the index and 83 without signal.
- Headline: rolling 90-day value 0.53 (n = 19), against 0.50 three months earlier, a change of +0.03.

**Statements over the 2 years:**

| Period | Score |
|---|---|
| 2024-12 | −0.25 |
| 2025-01 to 2025-06 | +0.64 to +1.0 |
| 2025-07 | 0.08 |
| 2025-09 to 2025-12 (the cutting cycle) | −0.48 to −0.6 |
| 2026-01 and 2026-03 | −0.33 |
| 2026-04 | 0.0 |
| 2026-06 to 2026-10 | +1.0 |

**All documents, quarterly mean score:**

| Quarter | Mean |
|---|---|
| 2025Q3 | −0.13 |
| 2025Q4 | −0.11 |
| 2026Q1 | −0.04 |
| 2026Q2 | +0.24 |
| 2026Q3 | +0.52 |
| 2026Q4 | +0.52 |

**Hub**

- The first, cold call took 2.68 s, with `nowcast_br` and `calendar` still loading. The second call took 0.21 s with
  every block ready.
- FEDS: 0.53, with a 3-month change of +0.03.
- IBC-Br nowcast: 2026-10 at +0.27 % m/m (coverage 0.52). 2026-11 is flagged as low coverage. 2026Q4 is +2.18 % q/q.
- GDPNow: 2026Q4 at 3.10 % SAAR.
- Recession probability from ECFC: 12.42 % (NY Fed yield-curve model, horizon 2027-10).
- Calendar: 20 events (ISM services, payrolls, unemployment, Michigan, Ivey PMI, China exports…). Its `error` names
  FRED_API_KEY missing for the US official rows and a ForexFactory HTTP 429.
- Surprises: empty, because the sandbox has no captures.
