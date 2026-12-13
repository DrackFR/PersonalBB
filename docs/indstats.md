# IFS AIR / AUTO / RETAIL: industry statistics

Worker `indstats.py` + `sources/industry.py`; UI `indstats.ts` (+ `indstats-core.ts`, `indstats.css`), opened by
`ifs.ts`. Tests `sidecar/tests/test_indstats.py`, `apps/desktop/tests/indstats.test.ts`.

| Page | Blocks | Source |
|---|---|---|
| `IFS AIR` | US passengers, on-time share, cargo ton-miles; Brazil domestic RPK, ASK, load factor, passengers, share by airline | BTS (data.bts.gov), ANAC |
| `IFS AUTO` | US light and heavy vehicle sales; Brazil sales, production, exports; EU registrations by country and power source | BTS (BEA figures), ANFAVEA / Fenabrave via BCB SGS, ACEA press releases |
| `IFS RETAIL` | US retail sales by kind of business (seasonally adjusted); Brazil retail volume index | Census MRTS, IBGE PMC |

## Route (ai_exposure: public)

`GET /api/indstats/(air|auto|retail)`: blocks `{id, pt, en, source, url, series[{id,pt,en,unit_pt,unit_en,points,
last,date,change,yoy}], error?}`. A source that fails leaves its block with `error` and the others served.

## Limits

- ACEA figures are read from the PDF text layer; a row that cannot be split safely is `None`, and months published
  under another file name are skipped (each release also carries the year-before month).
- US vehicle sales are BEA figures as BTS republishes them, so they lag BEA's own release.
- TSA daily checkpoint counts are not included: tsa.gov refuses automated clients.
- No carrier-level US data and no unit sales by manufacturer.
