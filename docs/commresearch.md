# CRR, FMV, CPLY, BBAR, IHC: commodity research

Worker `commresearch.py` + `sources/commsupply.py`; UI `commresearch.ts` (+ `commresearch-core.ts`, `.css`), `ihc.ts`;
tests `sidecar/tests/test_commresearch.py`, `apps/desktop/tests/commresearch.test.ts`.

| Command | What it shows |
|---|---|
| `CRR [1D\|1S\|1M\|3M\|YTD\|1A]` | commodities ranked by price return |
| `FMV [period]` | what moved the Bloomberg Commodity Index: estimated weight × return per component |
| `CPLY <commodity>` | price, seasonality, producers and exporters, exposed companies |
| `BBAR [commodity]` | analysis, data and papers of the BI research library, links to recurring official publications |
| `IHC [ticker\|commodity]` | exposure, revenue shares (docs/commexp.md) and the reading material about them |

## Routes (ai_exposure: public)

- `GET /api/commresearch/returns` → `{rows[{symbol,group,group_en,pt,en,unit,last,date,r1d,r1w,r1m,r3m,r1y,ytd,
  source}], errors, source, as_of, fixture}`.
- `GET /api/commresearch/movers` → `{periods{r1d..ytd:{rows[{name,symbol,proxy,target,weight,ret,contribution,date}],
  sum,coverage,index}}, index_date, base_date, weights_source, weights_url, errors, source, as_of, fixture}`.
- `GET /api/commresearch/playbook/<KEY>` → `{key,pt,en,price,history,seasonality,supply{tables,source,url,
  ingested_at,stale},keys,errors,fixture}`.

IHC and BBAR read existing routes only (`/api/agex`, `/api/agex/shares`, `/api/bi/research`, `/api/news`).

## Sources

Yahoo continuous futures (delayed), Westmetall LME cash settlements, USGS Mineral Commodity Summaries, USDA PSD,
Our World in Data (CC BY 4.0), BCOM 2026 target weights (published by Bloomberg).

## Limits

- Returns are of the front-contract price: no roll yield.
- FMV weights are an estimate (2026 targets drifted by price); gas oil uses heating oil; the DJP ETN stands in for the
  index level (Yahoo serves no BCOM series). `BCOM_TARGETS_2026` must be replaced each January.
- USGS URL and attribute names are tied to the 2026 release.
- BBAR is public sources only; Bloomberg Intelligence analysis is not available. The library fills when BI collects.
