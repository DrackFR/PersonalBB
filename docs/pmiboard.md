# PMI — purchasing-manager indices (`pmiboard.py`)

UI: `PMI [IND|SERV|COMP]`, click a row for the history (`functions/macroboards.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/pmi` | `{rows[{id,country,title,kind,publisher,actual,previous,consensus,change,surprise,expanding,next_date,trend}], breadth, notes}` |
| `GET /api/pmi/history?id=` | `{title, country, agency, rows[{date,actual,consensus,previous}]}` |

## Source

FXStreet economic calendar (public JSON, the same source as ECO screens). kv `pmi:*`. Fixtures mode: synthetic.

## Limits

Publishers redistribute only some values: a few S&P Global and Caixin releases show no figure. The calendar window
limits the trend; the history route returns up to 240 releases.
