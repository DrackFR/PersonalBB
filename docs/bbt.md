# BBT — US Treasury bills (`bbt.py`)

UI: `BBT` (`BBT US` is the security) (`functions/debtpanels.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/bbt` | `{curve{date,tenors,compare}, bills[{cusip,maturity,days,outstanding_bn,yield_interp,price_interp}], total_bn, results[], upcoming[], sources}` |

## Sources

US Treasury daily bill rates CSV (`sources/rfr_feeds.py`), MSPD outstanding securities and TreasuryDirect auctions
(`sources/treasury_auctions.py`).

## Limits

Per-CUSIP yield and price are interpolated from the curve by days to maturity (computed), not quotes. TreasuryDirect
FedInvest end-of-day prices answer 403 to automated requests and are not used.
