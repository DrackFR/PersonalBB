# BYFC — bond yield forecasts and term premium (`byfc.py`)

UI: `BYFC` (`functions/macroboards.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/byfc` | `{spot, spf{quarters,years}, sep[], ecb{years}, focus{years}, acm, kw, tp_diff_bp, sources, notes}` |

## Sources

Philadelphia Fed SPF, FOMC projections, ECB staff assumptions (MPD), BCB Focus, NY Fed ACM term premium, Federal
Reserve Kim-Wright series through FRED. A failed source leaves its block out with the error.

## Limits

The two term-premium models differ by construction. Forecasts are medians as published, not consensus of one survey.
