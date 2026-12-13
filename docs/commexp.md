# AGEX: company exposure to commodities

Worker `commexp.py`; UI `agex.ts` (+ `commexp-core.ts`), tests `sidecar/tests/test_commexp.py`,
`apps/desktop/tests/commexp.test.ts`. Command: `AGEX [commodity] | AGEX <TICKER>`. `CRR` and `IHC`, former aliases,
are functions of their own (docs/commresearch.md).

## Routes (ai_exposure: public)

- `GET /api/agex?commodity=&ticker=` returns `{companies[{ticker,name,market: BR|US,exposures[{commodity,role}]}],
  roles, commodities[{key,pt,en,crop,companies}], prices{key:{series,price,unit,month,change_1y}}, price_source, as_of,
  errors, fixture}`.
- `GET /api/agex/shares?tickers=VALE3,XOM` (at most 20) returns `{results{ticker:{source, basis, fiscal_year,
  period_end, currency, url, lines[{label,activity,value,share,commodities}], by_commodity{key:share}, covered,
  shared[]}}, errors, fixture, max}`.

Roles: `producer`, `processor` (margin), `consumer` (cost), `volume` (logistics, inputs).

## Revenue shares

B3: brapi's revenue-sources (the financial statements' segment note classified by activity; needs the user's brapi
token), each activity mapped to commodities by `ACTIVITY_COMMODITIES`. US (and any non-B3 ticker): the product lines of
the latest SEC annual report (`secsegments`, needs `SEC_USER_AGENT`), matched by the words of `LINE_WORDS`. A line that
names several commodities (grains, oil and gas) counts for each and is listed in `shared`, so shares can add up to more
than 100 %. Lines naming none are not attributed; nothing is estimated. It is a share of **revenue**: no public source
gives cost exposure, so consumers (role `consumer`) usually show no share.

## Limits

The exposure map (B3 and US companies) is written by hand from each company's business (reviewed 2026-12). Prices are
World Bank Pink Sheet monthly averages; commodities without a series there show none. Tickers need review when they
change.
