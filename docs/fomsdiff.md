# FOMS — statements, votes, projections (`fomsdiff.py`)

UI: `FOMS [DIFF|VOTES|DOTS] [FED|BCB] [A=YYYY-MM-DD B=YYYY-MM-DD]`, alias `FOMV` (`functions/foms.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/foms?bank=FED\|BCB` | `{bank, statements[{date,title,url,meeting,selic}]}` |
| `GET /api/foms/diff?bank=&a=&b=` | `{a, b, items[{kind: same\|changed\|added\|removed, text, old?, ops?}], stats, dates}` |
| `GET /api/foms/votes?bank=&n=2..40` | `{meetings[{date,decision,count,named_for,dissents}], members[], roster, errors[]}` |
| `GET /api/foms/dots` | `{table{years,variables}, dots{years,rows}, dot_median, date, url}` |

## Method

* FOMC texts: federalreserve.gov statements listed on the calendar page (cached documents shared with FEDS).
  Copom texts: BCB site API.
* Diff (computed, no model): sentences aligned with difflib; unmatched ones paired by word overlap and compared word
  by word.
* Votes: read from the vote paragraph. Dissent direction is hawkish/dovish by the preferred rate against the decision,
  `other` when the text does not say. `ROSTER_2026` is a static table of the Fed's membership page (2026-12-12).
* Projections: Table 1 and the dot plot of the latest SEP (`sources/fedsep.py`).

## Limits

* Later statements give only the count and dissenters: `named_for` stays empty (nothing is inferred).
* A wording change in the vote paragraph would leave votes blank for that meeting.
