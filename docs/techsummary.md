# TECH, STDY, PDF: technical panel, study catalogue, personal defaults

## TECH (`<TICKER> TECH`)

Worker `techsummary.py`, UI `tech.ts`, tests `sidecar/tests/test_techsummary.py`. The common indicators on 15-minute,
1-hour, daily and weekly bars with a mechanical buy / sell / neutral reading (rules in the module docstring).

`GET /api/techsummary/<ticker>` (ai_exposure: public) → `{ticker, frames[{key,pt,en,date,source,reason,last,bars,
values{id:{value,signal}}, groups{ma,osc:{buy,sell,neutral}}}], indicators[{id,pt,en,group}], errors, fixture}`.

Limits: intraday bars are delayed and short (Yahoo / brapi / the CHART source); series without intraday data show daily
and weekly; close-only series have no high/low indicators; readings are not advice.

## STDY (`[<TICKER>] STDY [SOBRE|OSC|MODELOS]`)

UI only (`stdy.ts`): every study of `studyregistry.ts` with what it measures (`gedu-core.ts`), buttons to open it on
the chart, in GEDU or in TDEF, and the registered modelling screens. No route.

## PDF (`PDF`)

UI only (`pdfprefs.ts`): language, time zone, keys, aliases, favorites bar, startup, table density, tick flash and the
CHART defaults, editable in place, CSV export. Writes the same stores as Settings and the chart defaults dialog. No
route. It is Bloomberg's "Personal Defaults", not a PDF file exporter.
