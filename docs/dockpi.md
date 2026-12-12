# KPI · GUID · COV · LITI · IFS: operating data read by the AI

The terminal's own operating data base. Bloomberg's analysts collect operating KPIs by hand (stores, openings,
countries, subscribers, fleet); here the model reads each company's own release once and every item it returns is
checked against the text before it is stored.

| Function | What it shows |
|---|---|
| `KPI <TICKER>` | Operating KPIs with their history, the countries of operation, the reading's takeaways and events |
| `GUID <TICKER>` | Management guidance and targets (metric, period, range, new / reiterated / revised / withdrawn) |
| `COV <TICKER>` | Debt covenants: limit, reported level, test date |
| `LITI <TICKER>` | Contingencies and legal matters: amount and likelihood as the document classifies it |
| `IFS <TICKER>` | The same KPIs across the company's industry peers (`docs/kpisector.md`) |

Worker: `sidecar/src/personalbb_worker/dockpi.py`. Screen: `apps/desktop/src/functions/dockpi.ts`.

## Routes

- `GET /api/dockpi/<ticker>`: the company's documents worth reading (CVM IPE press releases, presentations and
  material facts of this year and last; SEC 10-Q / 10-K / 20-F / 8-K / 6-K), which were read, the merged facts and the
  state of the AI layer (`disabled`, `empty`, `missing`, `running`, `ready`, `error`). Never calls the model.
- `POST /api/dockpi/read {ticker, url?, refresh?}`: reads one document (without `url`, the newest release or
  report). One model call. Returns the stored record, or `{disabled: reason}` without a key or the AI consent.
- `POST /api/dockpi/figures {ticker, url, estimate?, refresh?}`: reads the figures of one PDF already listed (charts,
  maps, infographics). With `estimate` it returns the page count, the model and the cost ceiling without calling it.
- `GET /api/dockpi/industry?key=units`: one KPI across every company read so far.

## What the model returns and what is kept

One call per document on the cheapest configured model (`ai.cheapest_model()`), low effort, a closed JSON schema
(`dockpi.SCHEMA`), feature `kpi_extract` in the AI budget. The document text is sent whole when it fits in 120,000
characters; a longer one sends its first 14,000 characters and the paragraphs and tables that speak of operating
figures, guidance, covenants and contingencies.

Each item carries a `quote`. `dockpi.verify` keeps an item only when:

1. the quote (20 to 400 characters) is in the text that was sent, word for word. Case, accents, punctuation and
   spacing are ignored, because PDF text breaks words and numbers with stray spaces ("1 7 países");
2. for a KPI, the number is stated in the quote itself, read as Brazilian (1.743,5) or US (1,743.5) notation. A KPI
   without such a number is dropped. For guidance, covenants and contingencies the row stays and the unproven number
   becomes empty;
3. an event's place is named somewhere in the document.

Dropped items are counted (`dropped`) and shown on the screen. Numbers are stored as the document writes them, with
the unit string beside them ("R$ bilhão", "academias", "%"); nothing is rescaled or converted.

KPI keys come from a controlled list (`dockpi.KPI_KEYS`: units, units_opened, units_closed, countries, members,
fleet, same_store_sales…; `other` keeps the company's own label). Each KPI has a `basis` (stock, flow, change), a
`scope` (a country, brand or segment, empty for the whole company) and a period (`2026-Q3`, `2026`, `2026-H1`).
`merged` builds one row per indicator, scope and basis with its history across the documents read.

## Figures (opt-in)

The text reading sees only the PDF's text layer, so a number printed only inside a chart (bars of the store count per
quarter, a map of the countries) is missed. `POST /api/dockpi/figures` sends the whole PDF to the model as a document
block (each page goes as its text and as an image), asking only for what figures show: data labels printed on bars
and lines, guidance drawn on a chart, and observations such as the countries painted on a map. Feature `kpi_figures`
in the AI budget, cheapest model, no citations (they cannot be combined with the JSON schema).

`dockpi.verify_figures` keeps an item only when its page exists, a KPI or guidance has a label and a value **printed**
as a data label (a value the model estimated from an axis comes back with `printed: false` and is dropped), and an
observation has its text. Each kept item is marked `checked: "page_text"` when the same number is in that page's text
layer, or `"figure"` when it appears only in the image; the screen shows the second as "read from a figure, not
checked". In the merged history, text always wins: a figure point is used only for a period the text did not give,
and carries `via: "figure"`, the page and the figure title.

Limits: 22 MB and 120 pages per PDF; about 2,600 input tokens per page. A Smart Fit 3Q26 release (84 pages) costs at
most about US$ 0.03 on the cheapest model; a 40-page presentation about US$ 0.02. The screen shows the estimate and
waits for a confirmation before each reading. Records are cached under `dockpi:fig:<sha1 of the url>` and never read
again unless `refresh` is set.

## Spend

The model is called only by `POST /api/dockpi/read` and, on a confirmed click, `POST /api/dockpi/figures`. The screen sends it once by itself, on the first open of a
company that has nothing read (like SPLC), and afterwards only on a click. A document already read is never read
again unless `refresh` is set. Every call passes the daily ceiling, the per-call limit and the consent check of
`ai.call`.

## Storage and exposure

kv namespace `dockpi` (`dockpi:doc:<sha1 of the url>`, `dockpi:fig:<sha1 of the url>`, `dockpi:idx:<TICKER>`, `dockpi:tickers`), classified
`personal` in `ai_exposure.KV` (it lists the companies the user opened). The company route is `public`, the industry
route `personal`.

## Limits

- Scanned PDFs without a text layer cannot be read as text (the record says so and nothing is sent); the figure
  reading still works on them, but then no item can be checked against the page text.
- An 8-K's primary document is its cover page; the release is usually exhibit 99.1, which is not listed yet. For US
  companies the 10-Q / 10-K is the document read by default.
- The check proves that a sentence is in the document and that the number is in the sentence. It does not prove the
  model attached the right label, period or scope to it: the quote is shown beside every item for that reason.
- Units and definitions are each company's own; comparing companies in IFS needs that in mind.
- Fixtures mode shows a synthetic release run through the same check; it never calls the model.
