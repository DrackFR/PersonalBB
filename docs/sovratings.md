# RATC, RATT, CRPR history — sovereign and issuer ratings (`sovratings.py`)

UI: `RATC [30|90|180|365] [ALL]`, `RATT [SP|MOODYS|FITCH]` (`functions/sovrisk.ts`); `CRPR <ISO-2|ticker>`
(`functions/crpr.ts` with `functions/esmaview.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/ratinghist?country=BR` / `?issuer=name` / `?ticker=PETR4.BZ` | `{ratings[], actions[] (with from, notches, documents), ...}` |
| `GET /api/ratingchanges?days=90&set=sovereign\|all` | `{rows[{date,code,label_pt,label_en,value,agency,issuer,country,documents}], days, truncated, ...}` |
| `GET /api/ratingtrends?agency=SP\|MOODYS\|FITCH` | `{years[{year,up,down}], buckets, matrix[{from,n,to{}}], note_pt, note_en}` |

## Source

ESMA European Rating Platform (public Solr register, `sources/esma_ratings.py`), actions of the agencies registered in
the EU since July 2015. kv `esma:*`. Term and currency are not indexed by the register and are filtered here.

## Limits

Only agencies registered or certified in the EU; a rating of an entity outside their EU business may be missing.
"Documents" are the names of the press releases filed with ESMA (the files themselves are not linked). Trends are
computed from the register, not the agencies' own default studies. Ticker search matches the company name (Yahoo).
