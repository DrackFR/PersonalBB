# US municipal bonds: `muni.py`, `sources/us_state_ratings.py`, `sources/muni_debt.py`

Functions (`functions/muni.ts`):

| Function | What |
| --- | --- |
| `STGO` | state general-obligation ratings from S&P, Moody's and Fitch with a composite |
| `CDRA [issuer]` | dated rating actions: agency headlines, Fitch's last action by state, California reserve draws and defaults |
| `SPLY` | municipal debt outstanding, net issuance and holders |
| `MNPL` | California new-issue calendar: proposed and recently sold |
| `SMUN <issuer\|CUSIP>` | bond search: muni ETF holdings, California issues, Texas local debt, New York authorities |

## Routes (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/muni/ratings` | `q` (state) | `rows [{state, sp, moodys, fitch, fitch_date, composite, composite_label, split, triple_a, rank, …}], count, sp_distribution, aaa_all, recent_actions` |
| `/api/muni/supply` | — | `outstanding_bn, date, outstanding_chg_1y_bn, net_issuance_bn, holders[], history` |
| `/api/muni/actions` | `q` | `headlines [{date, title, url, domain, agencies, action, rating}], fitch[], events[] (California draws / defaults)` |
| `/api/muni/calendar` | — | `upcoming[], pending[] (sale date past), sold[] (45 days), weeks[], total_30d, deals_30d` |
| `/api/muni/search` | `q` (3+ characters) | `ca {rows}, tx {rows, fiscal_year}, ny {rows}, funds {rows, funds, available, reason}` |

Every answer also carries `source, url, ingested_at, stale, fixture, notes`, and `errors` where one source can fail on
its own.

## Sources and method

- Ratings: Wikipedia "List of U.S. states by credit rating" wikitext through the MediaWiki API (cited to the
  agencies), parsed by cell position; kv cache `muni:state_ratings`, 24 h. Composite = mean notches below AAA across
  the agencies; split = agencies 2+ notches apart.
- Headlines: GDELT DOC API (3 months, US). A title is kept when it names an agency, an action word, a bond or credit
  word and something municipal; agency, action and rating are read from the title, so they are approximate.
- Supply: Fed Financial Accounts Z.1 table L.212 on FRED; quarterly, US$ bn.
- California (calendar, search, events): CDIAC DebtWatch public API (`debtwatch.treasurer.ca.gov/api/dataset/
  {issues|draws}/search`, keyless, the call its own site makes, `PUT`; robots.txt allows everything). A proposed sale is
  reported about 30 days ahead.
- Texas: Bond Review Board "local debt outstanding by issuance" on data.texas.gov (`3qmf-seku`, latest fiscal year),
  principal summed by issuer, issuance and pledge.
- New York: state authority new debt on data.ny.gov (`83xh-6x8i`), with CUSIP where the authority reported one; data to
  fiscal year 2024.
- ETF holdings: the latest SEC N-PORT filing of MUB, VTEB, SUB and HYMB (CUSIP, coupon, maturity, par, value). Price =
  value ÷ par at the report date; yield is solved to maturity and ignores calls. Needs the user's SEC contact
  (`SEC_USER_AGENT`); not checked against the live SEC (no test contact), built from the N-PORT schema.

## Limits

- No free national list of every muni CUSIP: EMMA (trades, offerings, continuing disclosure) refuses automated clients
  and CUSIP Global is paid. SMUN covers the sources above only.
- MNPL is California only; the national 30-day calendar and visible supply (Bond Buyer / Ipreo) are paid.
- The agencies' own action lists need a sign-in or forbid automated reading (KBRA's terms bar robots), so CDRA relies on
  headlines plus Fitch's dates. No dealer offerings (PICK).
