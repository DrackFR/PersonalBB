# OTC: emerging-market monitor

Worker `fxem.py`, UI `fxem.ts`. Keyless (Yahoo, BIS, DTCC, central-bank fixings).

`GET /api/fxem?region=ALL|LATAM|EMEA|ASIA&date=` (public): `rows[{region,ccy,pair,country,spot,changes,vol,policy,
three,ten,ndf yield,fixing}]`, `errors`, `fixture`.

Spot and moves are Yahoo daily closes (indicative over-the-counter price), except Colombia (official TRM) and Peru
(BCRP interbank series PD04638PD), whose Yahoo series jumps between two levels for days; `spot_source` names it.
Volatility is 22 daily log returns annualised. A one-day jump over 1.5% that reverses the next day is dropped.

Limits: no dealer bid/ask; TRM is dated the day it applies to (set from the previous day's trades); missing
figures are empty.
