# XECR: emerging-currency forecasts, and the bank publications behind FXFC

Workers `fxecr.py` and `sources/fxbanks.py`, UI `fxem.ts` (XECR) and `fxfc.ts`.

`GET /api/fxecr?region=ALL|ASIA|EMEA|LATAM|MIDEAST&date=` (public): `horizons`, `rows[{pair,region,spot,median,n,change,
sources[{id,kind,...,values}]}]`, `publications[]`, `errors`.

Publications: ING THINK "FX Talking" (four monthly articles; 1M/3M/6M/12M from the article date) and Scotiabank
Economics "Foreign Exchange Outlook" (monthly PDF; quarter-ends and year-ends). Surveys (BCB Focus, BCRA REM) and
official assumptions (OECD, IMF) come from `fxfc.contributors`. ING values between its horizons are linear from the
article's spot and flagged `interpolated`. Scotiabank's publication day is approximated as the 5th of the file's month.

Limits: two banks only, not a contributor panel; others sit behind investor disclaimers or forbid automated reading.
A layout change at either publisher shows as an error for that source.
