# REGS — regulatory intelligence

A centralized, structured view of regulatory and policy change across jurisdictions: rules, proposals,
consultations, guidance, enforcement and policy signals from governments, regulators, central banks, legislatures
and international standard setters. It follows the two reference screens of the user request of 2026-12-03 (the
"Government & Regulatory Affairs" home and the regulatory story reader). No vendor branding: the screen is
"Assuntos governamentais e regulatórios / Government & Regulatory Affairs".

| Reference capability | REGS |
|---|---|
| Monitor policy and regulatory change | Home: TOP Regulation News (press), regional updates, Policy Spotlight, open consultations; refreshes every minute; subscriptions with new-item counts |
| Track developments across jurisdictions | Region pages (Brazil, EU & Europe, UK, Americas, APAC, Global); the Tracker matrix (jurisdiction × policy area) |
| Access a range of regulatory resources | Briefing note per item (AI on click, from the official text), the source document (in the app when the licence allows, DOCV when the host is viewable), related items (same docket/reference), press coverage, links to BI / CENB / CAL / DOCS |
| Stay on top of global developments | Headlines from regulators' own feeds plus press stories that name a regulator; Calendar of comment deadlines and effective dates |
| Find relevant regulatory intelligence faster | Archive search with facets (region, jurisdiction, regulator, document type, policy area, stage, year), saved as subscriptions |

## 1. Modules (who writes what)

| File | Content |
|---|---|
| `sidecar/src/personalbb_worker/sources/regulatory_feeds.py` | **Common** (written by the lead): `feed()` builder, row helpers (`row`, `extend`, `day`, `clip`), base parsers (rss / atom / govbr through research_feeds), `download`/`fetch`/`parse` under one net source `SOURCE = "Regulatory feeds"`, the lazily assembled registry (`feeds()`, `by_id()`, `parsers()`), `MIRRORS` (BI feeds copied, not polled), `test()` |
| `sources/regfeeds_br.py` | Brazil feeds + their parsers (CVM conteudo feeds, BCB normativos, SUSEP/PREVIC BNWeb, Receita SIJUT2, Câmara/Senado APIs, gov.br Volto home pages) |
| `sources/regfeeds_eu.py` | EU, UK and Switzerland feeds + parsers (EC press/FISMA/Have your say, EUR-Lex, ESMA, EBA, EIOPA, SSM, SRB, EP ECON, FCA, PRA, HMT/gov.uk, CMA, FINMA) |
| `sources/regfeeds_amer.py` | US, Canada, Mexico feeds + parsers (Federal Register API by agency, SEC rulemaking activity, CFTC, Fed SR letters, OCC bulletins, FDIC FILs, FINRA notices, Treasury/OFAC/FinCEN, Canada Gazette, OSFI, DOF) |
| `sources/regfeeds_apac.py` | APAC + global standard setters (HKMA, SFC, ASIC JSON, APRA, RBA, JFSA, RBI, RBNZ; BCBS, CPMI, FSB, IOSCO, IFRS, IMF). MAS (Solr API) is written as `MAS_FEEDS` but not registered: its site answers automated reads with a bot block |
| `regs_classify.py` | Pure classification: document type, policy areas, stage, importance score, press-story matching, folding and query parsing, the vocabularies with [pt, en] labels |
| `regs.py` | Store (tables), poller thread, BI mirror ingestion, routes (all but the two below), subscriptions, press matching |
| `regs_brief.py` | `POST /api/ai/regs/brief` (AI briefing note) and `GET /api/regs/doc/<key>` (official document text); reads items through `regs.get_item(key)` |
| `apps/desktop/src/functions/regs-types.ts` | Route shapes (written by the lead; the TypeScript contract of this document) |
| `apps/desktop/src/functions/regs-core.ts` | Pure UI logic (tails grammar, query strings, labels, dates, facets, matrix heat, find/highlight ranges) — tested by `apps/desktop/tests/regs.test.ts` |
| `apps/desktop/src/functions/regs.ts` + `regs.css` | `REGS` registration, the home and the pages |
| `apps/desktop/src/functions/regsreader.ts` + `regsreader.css` | The regulatory story reader, the briefing pane, the subscribe dialog |
| tests | `sidecar/tests/test_regulatory_feeds.py` (+ fixtures under `sidecar/tests/fixtures/regs/`), `test_regs_classify.py`, `test_regs.py`, `apps/desktop/tests/regs.test.ts` |

Shared files are wired by the lead only (app.py ROUTE_MODULES and `_start_pollers`, ai_exposure, schema.CATALOGUE,
cloudsync, connectors, sources_inventory + docs/sources.md, docviewer HOSTS + docview.ts VIEWABLE, shell/fncats.ts,
README count, package.json test chain, nextsteps). Sub-agents report the lines they need.

## 2. Feed registry (sources/)

`regulatory_feeds.feed(fid, regulator, publisher, name, url, *, jurisdiction, region=None, parser="rss", poll=180,
licence=COPY, lang="en", type=None, text="none", core=False, deny=None, allow=None, max_age_days=400, cap=60,
method="GET", body=None, headers=None, window=14, note="")`

- `fid`: unique lowercase id `[a-z0-9_]+`, prefixed by regulator (`cvm_legislacao`, `fedreg_sec`, `fca_pubs`).
  It must not be one of `MIRRORS` (those BI feeds are copied from bi_item: never re-list their URLs).
- `regulator`: short code shown in the source column (SEC, CFTC, FED, OCC, FDIC, FINRA, FR, UST, OFAC, FINCEN, CGAZ,
  OSFI, DOF, CVM, BCB, CMN, SUSEP, PREVIC, RFB, CAM, SEN, B3, EC, FISMA, EURLEX, ESMA, EBA, EIOPA, SSM, SRB, EP, FCA,
  PRA, HMT, CMA, FINMA, MAS, HKMA, SFC, ASIC, APRA, JFSA, RBI, RBNZ, BIS, BCBS, FSB, IOSCO, IFRS, IMF…). Items of one
  regulator from several feeds share the code. A Federal Register feed per agency uses the agency's code
  (regulator="SEC" for `fedreg_sec`), with `extra.via = "Federal Register"`.
- `type`: the default document type of the feed's items (`regulatory_feeds.TYPES`), or None to let the classifier
  decide from the words. Parsers set a per-row type when the source says it (FR `type` RULE/PRORULE/NOTICE).
- `text`: `show` (the official text may be shown in the app and sent to the AI brief: public domain, OGL, EU reuse,
  CC BY, gov.br verbatim, Brazilian official acts), `brief` (only read for the AI brief on the user's click),
  `none` (title, link and lead only).
- URL/body placeholders `{year} {prev_year} {today} {today_dmy} {since} {since_dmy}` are filled at fetch time.
- `poll` minutes: 60 for fast, high-value feeds, 180 default, 360–720 for slow ones. `cap` items per read.

Row shape (a research_feeds row + REGS fields), built with `regulatory_feeds.row(feed, title, url, summary, raw_date,
now=now, type=…, ref=…, comment_close=…, effective_on=…, doc_url=…, updated_at=…, significant=…, abstract=…,
extra={…})`:
`{key, feed, kind, title, url, summary, authors, published_at, lang, doc, media, future, cats, type, ref,
comment_close (YYYY-MM-DD), effective_on, doc_url, updated_at, significant, abstract, extra}`.

A parser may set `row["regulator"]` (and `row["jurisdiction"]`) to override the feed's, when one request covers
several agencies (one Federal Register query for SEC, CFTC, FDIC…; regs.py honours the override).

`published_at` is a bare `YYYY-MM-DD` when the source gives a day without a time of day (no time at all, or midnight
in its own zone: `regulatory_feeds.day_only`): stored as midnight UTC it would read as the evening before west of
Greenwich. Everything downstream takes both forms (SQL windows compare strings, `_epoch`, `C._when`, the UI's `clock`,
`stamp` and `whenTitle`). The shared `rss` / `atom` / `govbr` parsers run research_feeds one item at a time so each
item's raw date goes through it too; sources that write their day as an instant are mapped first (European
Parliament and press corner: Brussels midnight in GMT, `regfeeds_eu.brussels_midnight`; MAS: 16:00Z = midnight in
Singapore); a date-only BI mirror (`MIRRORS["fedreg"]["day_only"]`) has its midnight UTC turned back into the day.

Parser signature: `parse_x(feed: dict, text: str, now: datetime | None) -> list[dict]` (pure, never network).
Region modules expose `FEEDS: list[dict]` and `PARSERS: dict[str, callable]` (parser names unique across modules;
prefix them: `br_`, `eu_`, `us_`, `ap_`). They import `from . import regulatory_feeds as R` only inside functions or
at module top (the registry assembles lazily, so there is no cycle).

## 3. Classification (regs_classify.py, pure)

- `TYPE_LABELS`, `AREA_LABELS`, `STAGE_LABELS`: `{id: (pt, en)}`.
  Types: proposal, consultation, final, guidance, enforcement, speech, report, legislation, decision, notice, press.
  Areas: capital, market, disclosure, funds, derivatives, crypto, payments, aml, conduct, esg, tech, accounting,
  insurance, banking, tax, monetary, competition. Stages: open, closed, proposed, adopted, in_force.
- `classify(meta: dict, row: dict) -> {"type": str, "areas": list[str]}`: `meta` holds regulator, jurisdiction,
  type (feed default). Row type wins when set; else title/lead words (EN and PT), else the feed default, else
  "press". Areas from an EN+PT lexicon on title + lead + abstract + `extra.topics`, at most 4, strongest first; a
  regulator's natural area is a weak prior (SUSEP → insurance, FINCEN/OFAC → aml).
- `stage(item: dict, today: date) -> str | None`: comment_close ≥ today → open; consultation/proposal with a past
  close → closed; proposal/consultation/legislation without dates → proposed; final with effective_on > today →
  adopted; final otherwise → in_force; other types → None.
- `importance(item: dict, now: datetime, today: date | None = None) -> (float, list[(pt, en)])` (`today` = the screen's day, as for the stage): regulator tier (SEC/CFTC/FED/ESMA/EC/FCA/PRA/
  CVM/BCB/CMN/BCBS/FSB high), type weight (final 3, proposal/consultation 2.5, legislation 2, decision 2,
  enforcement 1.5, guidance 1.5, report 1, speech 0.6, notice 0.4, press 0.5), `significant` +1.5, open deadline
  within 14 days +1, recency `4·e^(−age_h/48)`; reasons as [pt, en] strings for the spotlight.
- `press_match(title: str, summary: str | None) -> dict | None`: for TOP Regulation News — regulators named
  (code list), regulatory terms (rule, proposal, consultation, guidance, regulator, supervision, fine, penalty, probe,
  ban, antitrust, bill, legislation, sanctions, capital requirements… and PT: regra, norma, resolução, consulta
  pública, regulador, multa, CVM, Banco Central, CMN…); title hits ×3, lead ×1; None below the threshold or without a
  regulatory term (crime, sport and celebrity stories never pass). Returns `{score, regulators, areas}`.
- `fold(text) -> str` (lower case, no accents) and `parse_query(q) -> {"all": [...], "phrases": [...], "none": [...]}`
  (words AND, "quoted phrases", -excluded), `matches(folded_text, parsed) -> bool`.
- `vocab() -> dict` the meta labels (regions/jurisdictions from regulatory_feeds, types, areas, stages).

## 4. Store, poller, routes (regs.py)

Tables (DDL in one module string `SCHEMA`, `_db()` pattern of bi_feed; times ISO UTC with "Z" via
`research_feeds.iso`):

- `regs_item(key TEXT PRIMARY KEY, feed TEXT NOT NULL, origin TEXT NOT NULL /* regs|bi */, regulator TEXT NOT NULL,
  jurisdiction TEXT NOT NULL, region TEXT NOT NULL, type TEXT NOT NULL, areas TEXT NOT NULL DEFAULT '[]', title TEXT
  NOT NULL, url TEXT NOT NULL, summary TEXT, abstract TEXT, lang TEXT, published_at TEXT, first_seen TEXT NOT NULL,
  updated_at TEXT, ref TEXT, comment_close TEXT, effective_on TEXT, doc_url TEXT, significant INTEGER NOT NULL
  DEFAULT 0, extra TEXT NOT NULL DEFAULT (json_object()), folded TEXT NOT NULL DEFAULT '')` + indexes on
  `coalesce(published_at, first_seen)`, regulator, (region, coalesce(published_at, first_seen)) (the home's newest rows of a region and the region pages stop after one page), comment_close, effective_on, feed, ref, first_seen
  (`ix_regs_item_*`, catalogued in `schema.CATALOGUE`). PUBLIC (official notices). (`json_object()` rather than a
  `'{}'` literal: `test_schema_catalogue` runs every module-level DDL string without a "{" and treats one with a
  brace as a template, so a brace would hide `SCHEMA` from the guard.)
  Kept for the archive (no age pruning; a hard cap of 300 000 rows drops the oldest).
- `regs_feed_state(id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, last_polled_at REAL, last_ok TEXT,
  last_error TEXT, last_count INTEGER, fails INTEGER NOT NULL DEFAULT 0, etag TEXT, modified TEXT, watermark TEXT)`.
  Mirror state rows use id `bi:<feed>`. PERSONAL (switches); cloudsync LOCAL.
- `regs_sub(id TEXT PRIMARY KEY, name TEXT NOT NULL, query TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT
  NOT NULL, seen_at TEXT)`. PERSONAL; cloudsync SYNC.

Poller `regs-poller` (daemon thread, no-op in fixtures mode or with the connector off): boot delay 120 s, then every
60 s polls due feeds (poll × 2^fails, ≤ 6 h; core first; ≤ 24 per round; hosts grouped, 4 hosts in parallel, ≥ 1 s
between two requests to one host; `store.close()` at the end of each thread), and mirrors BI rows newer than each
mirror's watermark. Upsert: INSERT OR IGNORE, then UPDATE title/summary/dates/updated_at when a feed re-surfaces an
edited item (first_seen never changes). A link belongs to the feed that saw it first, except that a REGS feed takes
over a row a BI mirror stored (the `fedreg` and `fed_press` mirrors share links with the agency feeds, and the
mirror's copy has no agency, reference, dates or document link; when that reclassifies the row, its first_seen
becomes the takeover time, so a subscription that only matches it now counts it as new). A mirror's publisher is the regulator's full name
(its REGS feeds', else `MIRRORS[...]["publisher"]`), never BI's short label, so a full-name search finds its rows.
`_version` goes up only when rows were inserted, changed or dropped; facet counts and subscription totals are cached
on it (`_cached`), and the `days` window starts on the hour so the cache key holds. `ensure()` starts it from the GET handlers too; `kick()` polls core feeds at
once when the store is empty (the routes then answer `collecting: {done, total}`).

Routes (GET `h(q, *groups)`, POST `h(body, *groups)`; errors as app.py maps them; messages "pt / en"; every handler
with a docstring "Summary.\n\nq: …" for APIDOC). Shapes are the TypeScript interfaces of `regs-types.ts`. home,
items, item and calendar take `today=YYYY-MM-DD`, the screen's day in its time zone (accepted within a day of the UTC
date, else the UTC date): stages, the deadline lists, the importance score and its reasons and the calendar count
from it, so a consultation closing today in Brasília is not "closed" from 21:00 on. GET `/api/regs/subs` and the
POST body take it too (stages of each subscription's newest items).

| Route | Answer | Notes |
|---|---|---|
| GET `/api/regs/meta` | `RegsMeta` | vocabularies; regulators from the registry + mirrors with feed counts, their `aliases` (other publisher names of the same code), and codes only the store has (a parser override such as CMN; feeds 0) |
| GET `/api/regs/home` | `RegsHome` | top = 8 press rows of the last 48 h (72 h when fewer); regions = 3 of the 40 newest each, one per regulator first (a legislature's or a gazette's busy day must not fill a block), newest first; spotlight = best `importance` of the last 7 days, never a consultation whose comment period closed (types final/proposal/consultation/legislation/decision first); deadlines = comment_close ≥ today, soonest, one row per act and date (`_one_per_act`: regulator + reference or folded title + date, the copy published first, so a Federal Register correction does not repeat the original); effective = effective_on in the next 60 days, one row per act and date; subs = personal (dropped for the assistant without permission) |
| GET `/api/regs/items` | `RegsList` | q: region, jur, reg, type, area, stage (comma lists), q (search), from, to (YYYY-MM-DD), days, sort=new\|rank\|close\|effective, limit ≤ 200, offset, facets=1, sub=<id> (personal), refresh=1 (side effect: kick a poll) |
| GET `/api/regs/news` | `RegsNews` | press stories about regulation: hours (default 48, ≤ 168), q, limit ≤ 100 |
| GET `/api/regs/item/<key>` | `RegsDetail` | related: same ref / docket first, then same regulator + area (≤ 8); coverage ≤ 6 press rows |
| GET `/api/regs/doc/<key>` | `RegsDoc` | text of the official document: docviewer hosts through `docsearch.text`; special fetchers for sources whose text is an API (BCB exibenormativo JSON); `show` only for text="show"; `unavailable` with the reason otherwise; cached |
| GET `/api/regs/calendar` | `CalendarAnswer` | back (days, default 14), ahead (default 120), region, area, reg; one row per act and date, as on the home |
| GET `/api/regs/matrix` | `MatrixAnswer` | days (30/90/365), by=jurisdiction\|region, type |
| GET `/api/regs/subs` | `{subs: Sub[]}` | personal |
| GET `/api/regs/feeds` | `FeedsAnswer` | personal (switches) |
| POST `/api/regs/subs` | `{subs: Sub[]}` | `{action: "save", sub: {id?, name, query}}` \| `{action: "delete", id}` \| `{action: "seen", id}` \| `{action: "seen_all"}` |
| POST `/api/regs/feeds/<id>` | `FeedsAnswer` | `{enabled: bool}` (REGS feeds and `bi:` mirrors) |
| POST `/api/regs/poll` | `{started: bool}` | `{feed?: id}` |
| POST `/api/ai/regs/brief` | `BriefAnswer` | `{key, lang: "pt"\|"en", refresh?: bool}`; see §5 |

Python API of regs.py used by regs_brief.py: `get_item(key: str) -> dict | None` returns the `RegItemFull` dict
(every RegItem field incl. licence, text, publisher, feed_name, plus abstract and extra), None when unknown.

Search (`q`): `regs_classify.parse_query` over the `folded` column (title + lead + ref + abstract + regulator +
publisher, folded): every word with `LIKE`, phrases as substrings, `-word` excluded. Facets are counted over the
filtered set (each facet ignoring its own filter, as BI does).

Subscriptions: a saved query (SubQuery). `new` = items matching with `first_seen > seen_at` (or > created_at);
`latest` = 3 newest. Without the assistant's permission (`ai_exposure.history_free()`) the routes ignore the
user's switches and return no subscriptions.

## 5. Briefing note (POST /api/ai/regs/brief)

Like `bi.h_brief` / `aidocs`: cache first (`ai:regs:v1:<key>:<lang>:<sha of the basis text>`), then `ai._key()`
and `ai.require_consent()` (ValueError → `{disabled: reason}`), then `ai.call("regs_brief", …)` on the user's
summary model (`ai.settings()`), max_tokens 6000, JSON-schema output = the `Brief` interface. Basis, in order: the
official document text (text "show" or "brief"; at most 60 000 characters, `truncated` flagged), else the abstract,
else title + lead. The system prompt asks for a neutral regulatory briefing for an investment professional:
Summary (what the regulator did, 2–4 sentences), Context (why, history of the rule, what it replaces), What changes
(bullets), Who is affected (bullets), Key dates (comment deadline, effective/compliance dates, as written in the
text; null when not stated), Next steps; never invent dates or numbers; say "not stated in the source" instead. The
answer carries `basis`, `source`, `model`, `cost`, `note` (ai.NOTE_AI). The UI labels it "✦ IA" and shows the basis.

## 6. UI

`REGS` (aliases `REGU`, `GOVT`), title [Assuntos governamentais e regulatórios, Government & Regulatory Affairs].
Usage: `"REGS [BR|AMER|EU|UK|APAC|GLOBAL|NEWS|CAL|MAP|MY|SRC] [SEARCH <termos>]"`.

Tails grammar (regs-core `parseTails` / `toTails`, tokens arrive upper-cased):
- page: none = home; `BR AMER EU UK APAC GLOBAL` = region page; `NEWS`; `SEARCH <words…>` = archive with q;
  `CAL`; `MAP`; `MY`; `SRC`; `ID:<key>` opens the reader on one item (key lower-cased).
- filters (any page with a list): `R:SEC,ESMA` regulators, `J:US,BR` jurisdictions, `T:PROPOSAL,FINAL` types,
  `A:CRYPTO` areas, `S:OPEN` stage, `D:30` days, `Y:2026` year, `SORT:RANK|NEW|CLOSE|EFFECTIVE`, `SUB:<id>`.

Header: `withBar(v, {title: …})` (crimson bar with Actions / Export / Settings) and a tabs row:
Home · Brazil · EU · UK · Americas · APAC · Global · Calendar · Tracker · Archive · My · Sources (`tabsRow`; pt:
Início · Brasil · UE · Reino Unido · Américas · APAC · Global · Calendário · Mapa · Arquivo · Minhas · Fontes).

Home (the reference layout, `regs-grid` = `minmax(0,68fr) minmax(260px,32fr)`, one column under 780 px):
- Left: section headers "TOP Regulation News  More »", then "Regulatory Updates – Brazil / EU / UK / Americas /
  APAC / Global  More »" (white bold title, muted "More »"); rows `regs-row`: headline (amber `--bb-amber-text`,
  `--font-prose`), source code right-aligned in red (`--down`: outlet code for press, regulator code for REG
  items), time (`clock()` of news-core: HH:MM today, dd/mm before; an item whose feed gives no publication time
  (EUR-Lex, IFRS) shows only the day it was first seen, `itemStamp`), a small chip for open consultations
  ("até 12/12" / "closes 12/12"). Number keys open rows. Press rows open in the NEWS story reader
  (`storyreader.openStory`, body keeps a stable `[data-stories]` child); REG rows open the REGS reader.
- Right: "Policy Spotlight  More »" card (regulator code block, type and stage chips, title, lead, reasons, date);
  "Search Archive" (amber field → `SEARCH <words>`, chips of the most active areas, "More »" = archive);
  "Open for comment" (deadline list with days left); "My subscriptions" (new counts); "Resources" (links to `BI`
  regulation, `CENB`, `CAL`, `DOCS`, `ALRT`, `SOURCES`); "Coverage" (feeds OK / total, regulators, items last 7
  days, as of).
- Status: `v.status({source: "Reguladores (REGS)", ingested: as_of, badge, base})`; refresh every 60 s (8 s while
  collecting); export of the visible rows.
- Navigation between REGS pages (tabs, "More »", facets, chips, home links) goes through `v.run`, so the panel
  history keeps each page and Back returns to it; filter changes inside a page use `v.retail`. Pages hold 89 rows
  (`PAGE_SIZE`): the panel's own menus take 90–92 and the action bar 96–98 of the number keys. Cells, their hover
  (`whenTitle`), the reader band, citations and DOCV bookmark dates all show `itemStamp(it, tz)`: the publication
  time, a source's bare day as it is, or for an undated item the day it was first seen in the display zone
  (`dayOf`); `itemWhen` stays the sort key and the export value. Requests carry `today=` (the screen's day, see §4).
- The reader's marks (`pbb.regs.marks`) and settings (`pbb.regs.reader`) are in `sync.ts` SYNC_KEYS, so they travel
  with the account like the notes they belong to.

Pages: region/archive = list (`table` with Date, Src, Title, Type, Stage, Closes/Effective) + facet column with
counts (click toggles a filter, chips show active filters, "Save as subscription"); NEWS = press list; CAL = two
lists by week (Comment deadlines, Effective dates) with days-to-go; MAP = heat table jurisdiction × area (click →
archive filtered); MY = subscriptions (new count, latest, open, mark seen, delete, edit) and annotated items; SRC =
feeds table (regulator, feed, region, status, last OK, items, licence, on/off switch, poll now). The switch is the
kit's `input.switch` made compact in the table (22 × 12, knob corners follow the theme like the track, `--up` when on,
as in SOURCES): 120 full-size switches read as one solid bar. Licence strings are "pt / en" pairs shown through
`format.bilingual`, so a pt half must not start with a "Label: " prefix the en half does not repeat.

Reader (`regsreader.ts`, opened over the page like the NEWS reader, `.panel.regsr-open` hides toolbar/menu):
- Bar: ◂ Back | "<list>: <document type>" (as the reference's "Top News: Research") | Previous | Next | Send ▾ (newskit `shareItems` + "Copy reference") | Actions ▾ (open on site, open
  document in DOCV when viewable, translate title+lead, copy citation, related search, subscribe) … "n of N".
- Band: `dd/mm/yyyy HH:MM:SS [REG]` + regulator · jurisdiction; A˅ A A˄ text size; ☆ bookmark (DOCV bookmark when
  viewable, else a note); `<Find in Page>` with count, ▲ ▼, ×.
- Left sidebar: Search (related items + press coverage), Annotations (storynotes `notesOf`/`addNote`/`removeNote`).
- Toolbar: Actions ▾ | Comment (note on the item or on the selected text) | Highlight ▾ (colour; saves the selection
  as a quoted note and marks it) | Subscribe (dialog: regulator / area / reference / words of the title → POST
  /api/regs/subs) | − + zoom (75–200 %) ▾ | ⚙ (show briefing first / document first).
- Body: title (white, bold, large), subtitle = lead (amber), metadata strip (type, stage, reference, comment
  deadline, effective date, areas, licence), "✦ Briefing" (Generate / Regenerate; needs-key card without a key;
  Summary: / Context: paragraphs in the reference style, then What changes, Who is affected, Key dates, Next steps,
  basis + cost + model), "Official abstract" (when stored), "Source document" (blocks from `/api/regs/doc/<key>` when
  `show`, else the reason + "Open on site" / "Open in DOCV"), Related, Coverage.

## 7. Tests

- Worker: parser tests on recorded fixtures (`sidecar/tests/fixtures/regs/<feed>.xml|json`, trimmed to a few items),
  registry shape (ids, regions, jurisdictions, parsers, no clash with MIRRORS, every URL https), classifier tables,
  store/routes with a temp DB (handlers called directly; network mocked), subscriptions, the brief with `ai.*`
  mocked (no key → disabled), doc text with `docsearch.text` mocked, `apidoc.audit([regs]) == []`.
- UI: `apps/desktop/tests/regs.test.ts` over regs-core.ts (tails round trip, query strings, deadline text, matrix
  heat, find ranges).
- Live checks only through `scripts/pbb_sandbox.py`; never the real data folders.
