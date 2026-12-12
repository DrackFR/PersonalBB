# AGEX: company exposure to commodities

Worker `commexp.py`; UI `agex.ts`. Command: `AGEX [commodity] | AGEX <TICKER>`, aliases `CRR`, `IHC`.

## Route (public)

`GET /api/agex?commodity=&ticker=` returns `{companies[{ticker,name,exposures[{commodity,role}]}], roles, commodities
[{key,pt,en,crop,companies}], prices{key:{series,price,unit,month,change_1y}}, price_source, as_of, errors, fixture}`.

Roles: `producer`, `processor` (margin), `consumer` (cost), `volume` (logistics, inputs).

## Limits

The map is written by hand from each company's business (reviewed 2026-12) and carries **no revenue share**: the
structured CVM filings have no revenue-by-commodity field. `SEGM` and `FIN` show the company's numbers. Prices are World
Bank Pink Sheet monthly averages; commodities without a series there show none. Tickers need review when B3 changes them.
