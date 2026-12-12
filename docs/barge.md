# BARG: grain barge rates and freight

Worker `barge.py`, source `sources/ams_transport.py` (USDA AMS, agtransport.usda.gov Socrata, no key). UI `barg.ts`.
Command: `BARG [BASE [SOJA|MILHO|SRW|HRW|HRS|SORGO] | BRASIL] [1Y|3Y|5Y]`.

## Routes (all public)

| Route | Returns |
|---|---|
| `GET /api/barg?years=` (1-10, default 4) | `spot`, `fwd1`, `fwd3` (% of tariff), `ton` (US$/short ton), `pnw` (US$/ton), `curve[{name,spot,fwd1,fwd3}]` |
| `GET /api/barg/basis?commodity=&years=` (1-5, default 3) | `commodity`, `commodities`, `unit` (US$/bu), `markets` |
| `GET /api/barg/brazil` | `ocean` (US$/t by route, quarterly), `truck` (US$/t per 100 miles, monthly), `units` |

Series rows: `{name,date,last,prev,change,year_ago,yoy,avg3,vs_avg3,percentile,series:[[date,value]]}`. Envelope:
`errors`, `source`, `url`, `ingested_at`, `stale`, `fixture`.

## Computed here

Change = latest minus previous observation; year ago = observation closest to 52 weeks before (within 10 days);
3-year average = observations within 10 days of the date in each of the three prior years; percentile over the loaded
history. Missing weeks stay blank.

## Limits

The cash basis is collected by AMS from GeoGrain. Brazil port basis is not available free; only AMS's ocean and truck
freight series cover Brazil.
