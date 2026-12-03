# RMS — research management (contract, 2026-12-03)

User request 2026-12-03: replicate four research-management reference screens (idea-stage pipeline, research
notebook with document search, AI thesis review over custom fields, buyside tearsheet) and their claims
(centralised research captured from existing tools, AI over the firm's own research, research enriched with
terminal data, Office collaboration). The four reference screenshots were attached to the request (not kept in the
repo); layout and density follow them as closely as the design system allows:

| # | Claim | Reference screen | Function |
|---|---|---|---|
| 1 | Generate alpha — research inside front-office workflows | idea-stage pipeline grid (`UD_BUYSIDE_EQ_IDEA_STAGE` groups) | `RMSI` idea pipeline |
| 2 | Surface insights faster — indexed, structured research | research notebook: boolean search, filter strip, Documents/Trends | `RMS` hub (Notebook tab) + `NOTE` |
| 3 | Develop ideas with AI — grounded in the user's research | AI review of the thesis field vs consensus, earnings and news | ASK + `/api/rms/pack/<t>` + workflow |
| 4 | Collaborate — tearsheet, Office round-trip | Buyside EQ tearsheet (overview, quant/ESG/valuation, thesis, lifecycle chart) | `RMST` tearsheet, `UDF`, import/export |

Everything RMS stores is **personal** (ai_exposure PERSONAL; ASK reads it only with the "personal data" opt-in).
Exception: the two raw-byte routes (`/api/rms/attachments/(\d+)`, `/api/rms/docs/(\d+)/export`) are **NEVER** — they
return file bytes, not data the model can read; ASK gets the same content as text through `/api/rms/docs/(\d+)` and
`/api/rms/attachments/(\d+)/text` (PERSONAL: the attachment's metadata and its extracted text, paged).
No new dependencies (stdlib only: zipfile + xml.etree for Office, email for .eml, existing pdftext for PDF).

## Modules and owners

| File | Owner | What |
|---|---|---|
| `sidecar/src/personalbb_worker/rms.py` | lead skeleton → RMS-1 agent | schema, field defs/values (history), documents CRUD, versions, attachments, comments, KPI, saved searches + alerts, templates, data snapshot, ticker detection; `POST /api/rms` |
| `sidecar/src/personalbb_worker/rmssearch.py` | RMS-2a agent | boolean search, synonyms, filters, facets, matches, excerpts, trends |
| `sidecar/src/personalbb_worker/rmsoffice.py` | RMS-2b agent | import (.docx .eml .mht/.mhtml .html .pdf .pptx .xlsx .md .txt .csv), inbox folder, export (.docx .md .html), Excel text route + VBA |
| `sidecar/src/personalbb_worker/rmsviews.py` | RMS-3 agent | idea pipeline, tearsheet, lifecycle chart, portfolio weights, quant scores, missed opportunities |
| `sidecar/src/personalbb_worker/rmsask.py` | RMS-5 agent | thesis pack for ASK, built-in ASK workflows/prompts over RMS |
| `apps/desktop/src/functions/rms.ts` (+ `rms.css`, `rms-core.ts`) | UI-1 agent | `RMS` hub |
| `apps/desktop/src/functions/note.ts` (+ `note.css`), `udf.ts` (+ `udfedit.ts`) | UI-2 agent | `NOTE` editor/viewer, `UDF` field manager + "Edit Custom Data Values" dialog |
| `apps/desktop/src/functions/rmsi.ts`, `rmst.ts` (+ css, `rmschart.ts`) | UI-3 agent | `RMSI` pipeline grid, `RMST` tearsheet |

Shared files (app.py ROUTE_MODULES, ai_exposure.py, schema.py, aiworkflows.py / ai.py, tokens.css, command.ts,
README, BACKLOG) are edited **only by the lead**; agents report the wiring lines they need.

## Storage (rms.py — already in place)

Tables (created lazily by `rms._db()`): `rms_doc`, `rms_doc_ticker`, `rms_doc_version`, `rms_attachment`,
`rms_comment`, `rms_field_def`, `rms_field_value`, `rms_kpi`, `rms_search`, `rms_fts` (FTS5: title, body, tickers,
tags, extra = attachment text, stamp UNINDEXED; rowid = doc id; maintained by `rms.reindex(doc_id)` after every write).
Read the DDL in `rms.SCHEMA`. Attachment bytes live in `config.STATE_DIR / "rms" / "files" / <sha256>`; the inbox folder
is `config.STATE_DIR / "rms" / "inbox"` (imported files move to `inbox/imported/`, failures to `inbox/failed/`).

Cloud sync (`cloudsync.py`): every `rms_*` table except `rms_fts` is in `SYNC_TABLES` (the user's own research);
`rms_fts` is in `LOCAL_TABLES`. A synced version replaces whole rows without `reindex()`, so `rms_fts.stamp` records
what each row was built from (`updated_at|attachments count:newest id`) and `rms.ensure_index()` — run by every
search and trends call — re-indexes documents whose stamp differs, adds missing rows and drops orphans (a no-op
otherwise: one join over `rms_doc`; the 5 000-document search test stays ~0.2 s with it). An index from before the stamp column is dropped by `rms._db()` and
rebuilt by the next search. Attachment *files* travel too (manifest key `bins`, since 2026-12-03): the bytes in
`STATE_DIR/rms/files/<sha256>` are cut into 2 MB encrypted pages (`{b, i, n, d}`), newest attachment first, up to
64 MB per version (`cloudsync.BIN_BUDGET`; the rest is counted in `bins_skipped` and keeps only its metadata and
text). A page's id is the HMAC of its content, so a file is uploaded once and unchanged files cost nothing on later
versions. Applying writes only missing files whose bytes match their sha256 and never deletes one; the plain local
copy in `backups/cloud/` keeps the tables only. A file outside the budget or not yet synced answers 404 "file of
attachment missing" on `GET /api/rms/attachments/<id>`; its text stays readable through `.../text`.

Helpers other modules use (do not change their signatures):
`rms.db()`, `rms.field_defs()`, `rms.field_def(f)`, `rms.coerce(defn, v)`, `rms.field_current(ticker, fields=None)`,
`rms.field_history(ticker, field=None)`, `rms.since_current(ticker, field)`, `rms.tickers_with(field)`,
`rms.field_set(ticker, values, as_of=None, author=None, doc_id=None, source="manual", comment=None)`,
`rms.create_doc(doc, prices_fn=None)`, `rms.get_doc(id)`, `rms.summary(row)`, `rms.docs_for(ticker, limit)`,
`rms.reindex(id)`, `rms.price_path(ticker, prices_fn=None)` (= thesis.price_path: `{last, date, source, bars:
[(date, close, adj_close)]}`), `rms.close_on(bars, day)`, `rms.today()`. Constants: `F_STAGE`, `F_REC`, `F_TARGET`,
`F_BULL`, `F_BEAR`, `F_THESIS`, `F_THEME`, `F_ANALYST`, `F_INIT_DATE`, `F_MODEL_DATE`, `F_CONVICTION`,
`F_CATALYSTS`, `F_RISKS`, `F_ESG_*`, `F_PEERS`, `F_UNIVERSE`, `STAGES`, `STAGE_ORDER`, `RECS`, `REC_SIGN`,
`DOC_TYPES`, `STATUSES`.

Cross-module Python functions (written in parallel; import them lazily inside functions and soft-fail on
ImportError/AttributeError until the other agent's file lands):
- `rms.attach(doc_id, name, data: bytes, mime=None, text=None) -> dict` (RMS-1): stores the bytes, the attachment
  row and its text (when `text` is None it calls `rmsoffice.extract`), reindexes.
- `rms.update_doc(doc_id, doc, base_version=None, prices_fn=None) -> dict`, `rms.detect(text) -> list[dict]`,
  `rms.snapshot(ticker, prices_fn=None) -> dict` (RMS-1).
- `rmsoffice.extract(name: str, data: bytes) -> {title, body (markdown), text (plain), doc_date|None, owner|None,
  doc_type|None, attachments: [{name, mime, data}], meta: {}}` (RMS-2b); raises ValueError for an unsupported or
  unreadable file.
- `rmssearch.search(params: dict) -> dict` (RMS-2a): `params` = the query names of `GET /api/rms/search` (strings),
  plus `after_id` (only docs with id > after_id, for alerts) and `ids_only` (return `{ids, total}`).
- `rmsviews.pipeline_rows(tickers=None, prices_fn=None) -> list[Row]` (RMS-3), used by rmsask.

Field mnemonics: `UD_BUYSIDE_EQ_IDEA_STAGE`, `…_REC`, `…_TARGET_PX` (base), `…_BULL_TARGET`, `…_BEAR_TARGET`,
`…_THESIS`, `…_THEME`, `…_ANALYST`, `…_INIT_DATE`, `…_LAST_MODEL_DATE`, `…_CONVICTION`, `…_CATALYSTS`, `…_RISKS`,
`…_ESG_INTERNAL`, `…_ESG_MSCI`, `…_ESG_SUSTAINALYTICS`, `…_ESG_SCORE`, `…_PEER_GROUP` (tickers), `…_FACTOR_UNIVERSE`.
User fields: any `UD_<SET>_<NAME>` (regex `rms.FIELD_RE`), kinds `rms.KINDS`.

Stages (order, colour token): IDEA 1 `--stage-idea`, WIP 2 `--stage-wip` (lilac), ACTIVE 3 `--stage-active` (green),
APPROVED 4 `--stage-approved`, INVESTED 5 `--stage-invested` (yellow), EXITED 6 `--stage-exited`, PASSED 7
`--stage-passed`. The pill is a solid fill with black text in both themes (as in image 1). Recommendations: Buy, Add,
Hold, Reduce, Sell.

## Shapes

**DocSummary** (`rms.summary`): `{id, title, doc_type, template, tickers[], tags[], topics[], team, owner, community,
status, pinned, source, source_name, doc_date, created_at, updated_at, version, excerpt}` (+ `n_comments`,
`n_attachments` in lists from RMS-1).
**Doc** (`rms.get_doc`): DocSummary + `{body, snapshot, fields_set, source_sha, attachments[{id,name,mime,size,sha256,
created_at}], comments[{id,doc_id,parent_id,author,body,quote,resolved,created_at,updated_at}], versions[{version,
title,saved_at}]}`.
**snapshot**: `{TICKER: {name, currency, price, price_date, source, fields: {FIELD: value}}}` frozen at save time.
**fields_set**: `[{ticker, field, old, new, id}]` — field changes published with the document.

Errors: `ValueError` → 400 `{error}`; `LookupError` → 404 (app.py's handler maps them). Text is bilingual
"pt / en" like the rest of the worker.

## Routes

All GET routes are reads and PERSONAL, except the two raw-byte routes (NEVER, see above). The only writes they make are caches: market data fetched for a view, and the tearsheet's US quant assembly (background) with its daily score snapshot (`rms_quant_snap`).
POST routes take a JSON body `{op, ...}`.

### rms.py (RMS-1)
- `GET /api/rms/docs?ticker=&type=&tag=&owner=&team=&status=&source=&limit=50&offset=0&sort=date|updated|title`
  → `{docs: DocSummary[], total}` (archived only with `status=archived`; drafts included).
- `GET /api/rms/docs/(\d+)` → Doc.
- `GET /api/rms/docs/(\d+)/versions/(\d+)` → `{doc_id, version, title, body, doc_type, tickers, tags, saved_at}`.
- `GET /api/rms/attachments/(\d+)` → raw bytes (docviewer.Raw style, `Content-Disposition: attachment`).
- `GET /api/rms/attachments/(\d+)/text?offset=0&limit=20000` → `{id, doc_id, doc_title, name, mime, size, sha256,
  created_at, has_file, text, offset, text_chars, truncated, next_offset, note}`: the text extracted when the file was
  attached (what the search indexes), paged (limit ≤ 200 000), never the bytes; `has_file` says whether the file is on
  this computer.
- `GET /api/rms/templates` → `{templates: [{id, group: "BUYSIDE EQ"|"EQ EVAL"|"NOTE", name_pt, name_en, doc_type,
  title_pattern, body, fields: [FIELD], tags[]}]}`. Title patterns use `{name}` (company name), `{ticker}`, `{q}`
  ("Q1 26"), `{date}` — e.g. "{name}: Recommendation Update", "{ticker} - {q} Recommendation Update",
  "Company Model: {NAME}", "{name}: Thesis Note", "{ticker} New Idea Note".
- `GET /api/rms/fields/defs` → `{defs: FieldDef[], stages, recs}`.
- `GET /api/rms/fields/([A-Za-z0-9.\-^=]+)` → `{ticker, current: {FIELD: {value, as_of, set_at, author, doc_id,
  source, id}}, defs}`.
- `GET /api/rms/fields/([A-Za-z0-9.\-^=]+)/history?field=` → `{ticker, rows: [...]}`.
- `GET /api/rms/kpi/([A-Za-z0-9.\-^=]+)` → `{ticker, rows: [{id, name, period, expected, actual, consensus, unit,
  comment, doc_id, surprise}], names[]}`.
- `GET /api/rms/searches` → `{searches: [{id, name, query, alert, new_count}]}`.
- `GET /api/rms/alerts` → `{alerts: [{search_id, name, new: DocSummary[]}], total_new}` (docs with id > last_doc_id
  matching the saved query; uses rmssearch.search).
- `GET /api/rms/meta` → `{counts: {docs, drafts, tickers, fields}, teams[], owners[], communities[], tags[{tag,n}],
  topics[{topic,n}], types[{doc_type,n,label_pt,label_en}], sources[], tickers[{ticker,n}], recent: DocSummary[10],
  inbox: {path, pending}, defaults: {owner, team}}`.
- `GET /api/rms/snapshot/([A-Za-z0-9.\-^=]+)` → `{ticker, name, currency, price, price_date, chg_1d, chg_ytd, mcap,
  pe, ev_ebitda, div_yield, consensus_target, n_analysts, fields: {...}, source, asof}` (soft: missing parts null +
  `errors`) — the data block the editor inserts ("Powered by data").
- `POST /api/rms` ops: `create {doc}`, `update {id, doc, base_version?}` (409-style `ValueError` "conflito" when
  base_version ≠ version), `delete {id}`, `archive {id, archived}`, `pin {id, pinned}`, `duplicate {id}`,
  `restore_version {id, version}`, `comment {id, body, quote?, parent_id?}`, `comment_edit {comment_id, body}`,
  `comment_resolve {comment_id, resolved}`, `comment_delete {comment_id}`, `attach {id, name, mime?, base64}`,
  `detach {attachment_id}`, `fields {ticker, values{}, as_of?, doc_id?, comment?}`, `field_undo {value_id}`,
  `field_def {def}`, `field_def_delete {field}` (user fields only, refuses with values unless `force`),
  `kpi {kpi}`, `kpi_delete {id}`, `search_save {search}`, `search_delete {id}`, `alerts_seen {id?}`,
  `detect {text}` → `{tickers: [{ticker, name, how}]}`, `defaults {owner?, team?}` (kv `rms.defaults`).
  `create`/`update` accept `doc.fields: {TICKER: {FIELD: value}}` — applied through `field_set(…, doc_id=id,
  source="note", as_of=doc_date)` when status is published, recorded in `fields_set`; and freeze `snapshot`
  for the doc's tickers (price via `price_path`, soft-failing).

### rmssearch.py (RMS-2a)
- `GET /api/rms/search?q=&tickers=A,B&match=any|all&types=&teams=&owners=&tags=&communities=&topics=&industries=&
  sectors=&templates=&annotations=any|comments|attachments|none&sources=&status=&from=&to=&synonyms=1&details=0&
  sort=relevance|date|matches&limit=100&offset=0` → `{query: {q, parsed, terms[], synonyms: [{term, adds[]}],
  n_synonyms, engine: "fts5"|"like"}, total, docs: [DocSummary + {matches, score, excerpts?: [{text, hl: [[s,e]]}],
  industry, sector}], facets: {type, team, owner, tag, community, topic, industry, sector, ticker, template,
  source: {value: n}}}`. Query language: words, "quoted phrases", `and`/`or`/`not` (also `AND`/`OR`/`NOT`/`-word`),
  parentheses, prefix `word*`, field filters `ticker:NVDA`, `tag:ai`, `type:earnings`, `owner:`, `team:`; plain
  spaces = AND. `matches` = number of query-term hits in the doc (title+body+attachments). Synonym expansion on by
  default (built-in finance groups PT/EN + user groups). Industry/sector come from the security cache.
- `GET /api/rms/trends?<same filters>&by=month|week|quarter&span=24` → `{buckets: [{period, n, docs?}],
  by_ticker: [{ticker, n}], by_tag, by_type, by_owner, terms: [{term, n}]}`.
- `GET /api/rms/synonyms` → `{builtin: [[...]], user: [[...]]}`; `POST /api/rms/search {op: "synonyms", groups}`.

### rmsoffice.py (RMS-2b)
- `POST /api/rms/upload` (app.py inline route, raw body up to the worker's upload limit, header `X-Filename` =
  URL-encoded file name, optional query `?tickers=&tags=&team=&type=&owner=`; `?doc_id=N[&mime=]` attaches the file
  to document N instead → `{attachment, doc}`) — what the RMS drop zone and NOTE's attach button send, one file per
  request — and
  `POST /api/rms/office {op: "import", files: [{name, base64}], defaults: {...}}` → `{ok, created: DocSummary[],
  duplicates: [{name, doc_id}], failed: [{name, error}]}` (dedupe by sha256 of the bytes). Original file kept as an
  attachment; text extracted to the body as markdown (headings, lists, tables kept where the format has them);
  .eml → title = subject, owner = from, doc_date = Date header, doc_type email, attachments of the e-mail imported as
  attachments; tickers detected in title/body (`rms` `detect`).
- `POST /api/rms/office {op: "inbox_scan"}` → same result for every file in the inbox folder; `{op:
  "inbox_open"}` is NOT provided (the UI shows the path).
- `GET /api/rms/inbox` → `{path, pending: [{name, size, modified}], imported_count, failed: [{name, error}]}`.
- `GET /api/rms/docs/(\d+)/export?format=docx|md|html|txt` → raw file (Content-Disposition with a safe file name).
- `GET /api/rms/xl?ticker=&field=` → `text/plain` current value (Excel `WEBSERVICE`, `PBB_UD()` in
  `excel/PersonalBB.bas` — new VBA functions go in a new file `excel/PersonalBB_RMS.bas`).

### rmsviews.py (RMS-3)
- `GET /api/rms/pipeline?stages=&tickers=&analyst=&theme=` → `{field: F_STAGE, asof, stages: [{value, order, label,
  color, count, rows: Row[]}], totals: {ideas, invested}, errors: {}}`. Empty stages are listed with count 0 (the UI
  hides them). Row: `{ticker, name, flag, currency, last, last_date, stage, stage_since, days_in_stage,
  px_at_stage, px_chg_in_stage, rec, rec_since, px_at_rec, px_chg_since_rec, base_pt, bull_pt, bear_pt, exp_return,
  bull_return, bear_return, risk_reward, theme, analyst, conviction, weight, last_note: {id, title, doc_date} | null,
  n_notes, error?}`. `exp_return = base_pt/last − 1`; `risk_reward = (base_pt − last)/(last − bear_pt)`;
  `px_chg_in_stage = last / close_on(stage_since) − 1` (price only); `flag` = "d" when the last close is older than
  the last session (delayed / end of day), "S" when the ticker is in the ledger holdings (held), else "".
- `GET /api/rms/tearsheet/([A-Za-z0-9.\-^=]+)?peers=&universe=` → `{ticker, asof, company: {name, country, last,
  last_date, currency, mcap, mcap_usd, sector, industry, sub_industry, source}, research: {rec, risk_reward, stage,
  theme, analyst, last_update, last_model_date, init_date, conviction}, quant: {universe, scores: [{key: triage|
  value|quality|momentum|revision, label, value, chg_1m}], source, note}, esg: [{key, label, value}], targets:
  [{key: base|bull|bear|consensus, label, price, exp_return, n?, source?}], thesis: {text, as_of, author, versions},
  thesis_history: [{value, as_of, author, doc_id}], catalysts, risks, peers: {tickers[], source}, notes:
  DocSummary[], kpis: [...], errors: {section: msg}}`.
  **Company (US):** `usprofile.py` (keyless: Yahoo quoteSummary profile + Wikipedia S&P 500 GICS) gives name, GICS
  sector / sub-industry (Yahoo's sector for non-members), industry, country, currency and market cap without the SEC
  user agent; the SEC list / SIC and Finnhub only fill what is still missing. US names the quote feed lacks (RMSI,
  peers) come from Yahoo's chart meta (`usprofile.names`, 24 h cache).
  **Quant:** B3 = qrank (PLUTO) on IBOV/IBXL/IBXX/IDIV/SMLL or a list; US = `usquant.py`, the same method (winsorised
  sector z-scores, 18 metrics in five pillars) on the peer group or `universe=S&P 500` (the ticker's GICS sector;
  default for a US ticker without a peer group), assembled in the background and cached 12 h (the block says
  "assembling (k/N)" meanwhile). `chg_1m` = today's score minus the newest daily snapshot 28–45 days older
  (`rms_quant_snap`, kept 400 days, local to this computer); a US universe without one is re-scored as of 21 sessions
  ago (`chg_1m_basis: "reconstructed"`, quality has no point-in-time data → null); B3 shows "—" with a note until a month
  of snapshots exists.
- `GET /api/rms/lifecycle/([A-Za-z0-9.\-^=]+)?from=&index=` → `{ticker, from, index: {ticker, name}, price:
  [[date, close]], index_series: [[date, close]], lines: {base: [[date, v]], bull: [...], bear: [...]} (step series
  from the field history, null gaps before the first value), markers: [{date, kind: note|stage|rec|target, label,
  doc_id?, value?}], last: {price, index, base, bull, bear}}` (default from = 1 year before today, index = Ibovespa
  for B3 tickers, S&P 500 otherwise).
- `GET /api/rms/weights/([A-Za-z0-9.\-^=]+)?from=` → `{ticker, portfolios: [{key, name, series: [[date, weight_pct]],
  last}], source, note}` (ledger holdings; target allocation if the user has one).
- `GET /api/rms/missed?days=365` → `{rows: [{ticker, name, stage, since, days, px_at, last, move, max_move,
  rec_at, base_pt_at, hit_target, reason}], note}` — ideas passed / never acted on and how the price moved since.

### rmsask.py (RMS-5)
- `GET /api/rms/pack/([A-Za-z0-9.\-^=]+)?months=3` → everything ASK needs to review a thesis in one call: thesis
  text + history, rec / targets / stage with dates, latest notes (excerpts, ids), KPI log, consensus (ANR), last
  four reported quarters (revenue, EPS, margins where the terminal has them), news headlines of the window, price
  performance since the thesis date and vs the index, each block with source and as-of.
- Built-in ASK workflows (definitions + prompt text) for "Review my thesis on <TICKER> (UD_BUYSIDE_EQ_THESIS)",
  "Compare my ideas in stage X", "What changed in my research on <TICKER>", reported as wiring lines.

## UI

- `RMS` hub (image 2): top menu row `Create Note | Create Research (BUYSIDE EQ) ▾ | Create Research (EQ EVAL) ▾ |
  Analytics & Reporting ▾ | Other ▾`; tab row `Notebook | Watchlist | Holdings | Factor Model | Estimates | Factor
  Scores | Missed Opportunities | Order Modeling & Rebalance | Portfolio Analytics | Model Portfolios`; link row
  `DS Document Search & Analytics`. Notebook: `Search Criteria` amber field + `Securities/Lists` (Match Any/All, chips
  for Holdings, watch lists, stages, tickers), filter strip (`N Synonyms ▾`, `Publishing Teams ▾`, `RMS Owners ▾`,
  `Tags ▾`, `Communities ▾`, `Pages ▾` (templates), `Industries ▾`, `Annotations ▾`, `Topics ▾`, `More Filters »`,
  `Alert`, clear ⊗), `Documents | Trends` tabs, `Create Note`, `Templates ▾`, `Show Details` checkbox, table
  `Title | Security | Matches | Document Type` (+ Date, Owner hidden columns), amber security column, lime/white titles,
  drafts dimmed. Drag & drop files to import. Tabs other than Notebook and Missed Opportunities open the existing
  function in a new tab: W, PORT, FCTR, EST, FSCR, Order Modeling & Rebalance = `ALOC REBAL` (trades to bring
  the LEDGER back to a model), Portfolio Analytics = PERF, Model Portfolios = `ALOC` (target allocation,
  docs/target-allocation.md). The RMST portfolio-weight chart adds each model's target as a dashed step line.
- `NOTE [id|NEW] [ticker] [template]`: editor + reader. Header fields (title, type, tickers, tags, team, owner,
  date, status), markdown body with a toolbar (B, I, H, list, table, link, "Insert data" → snapshot block, "Insert
  chart" link), right rail "Fields" (set UD fields of the primary ticker with the publish), attachments, comments,
  versions, export (.docx/.md/.html), "Send by e-mail" (mailto with the text), "Ask AI".
- `UDF [ticker]`: field definitions (add/edit user fields) and per-ticker values with history; exports
  `openFieldEditor(ticker)` (udfedit.ts) used by RMST "Edit Custom Data Values".
- `RMSI [stage…]` (image 1): grid grouped by stage, collapsible groups `▸ 1. IDEA (26)`, header row
  `UD_BUYSIDE_EQ_IDEA_STAGE`, columns `Ticker | flag | Company Name | Last Price | Idea Stage | Days in Stage | Px Chg
  in Stage | Rec | Px Chg Since Rec | Base PT | Exp Return`, sortable, coloured pills, green/red numbers, dark-blue
  tint on the computed columns as in the image.
- `RMST <ticker>` (image 4): security + tearsheet template pickers, PEER_GROUP / FACTOR_UNIVERSE chips, `Refresh |
  Edit Custom Data Values | Export | Actions`; view tabs `Thesis Tracking | Thesis Evolution | KPI Updates | Factor
  Model (1) | Factor Model (2)`; section tabs `Summary | Notes & Commentary | Factor Model | Analyst Estimates | Peer
  Comparison | ESG & Engagement`. Summary = Overview & Internal Recommendation (two key/value grids), Quant, ESG &
  Valuation (three grids), Investment Thesis (dated, history icon), Idea Lifecycle Chart (price, relative index on
  its own left axis, base/bear/bull step lines, note and stage markers, right-axis value tags), Portfolio Weight chart.
