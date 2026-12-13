# PGEO: geographic and product composition of revenue

Worker `secsegments.py`; UI `pgeo.ts` (+ `pgeo.css`); tests `sidecar/tests/test_secsegments.py`. Command:
`<TICKER> PGEO`.

Reads the XBRL instance and label linkbase of the newest 10-K, 20-F or 40-F on SEC EDGAR: revenue and non-current
assets by geography, revenue by product, revenue and operating income by business segment, this fiscal year and the one
before. B3 companies with a US ADR are read through it (`ADRS`). Needs the SEC contact (`SEC_USER_AGENT`).

## Route (ai_exposure: public)

`GET /api/pgeo/<ticker>` → `{available, ticker, name, form, period_end, filed, currency, total, geography, products,
segments, assets, url, source, fixture}`, or `{available:false, reason}`. Parsed reports are cached in kv
`sec:segments:<cik>:<accession>`.

## Limits

- Only what the company tags with the standard axes; members are the company's own (no common region scheme).
- Overlapping aggregates are removed only when the arithmetic identifies them; otherwise the view says `overlapping`.
- A B3 company without an ADR answers `available: false` (CVM filings have no structured geographic breakdown).
- "Operational composition" is the revenue, operating income and assets above; no headcount or plant list.
