# US municipal bonds: `muni.py`, `sources/us_state_ratings.py`, `sources/muni_debt.py`

Functions (`functions/muni.ts`):

| Function | What |
| --- | --- |
| `STGO` | state general-obligation ratings from S&P, Moody's and Fitch with a composite |
| `CDRA [issuer]` | dated rating actions: agency headlines, Fitch's last action by state, California reserve draws and defaults, California rating changes by agency |
| `SPLY` | municipal debt outstanding, net issuance and holders |
| `MNPL` | new-issue calendar: California proposed and sold, plus NY, Midwest and Philadelphia calendars |
| `SMUN <issuer\|CUSIP>` | bond search: muni ETF holdings, California issues, Texas local debt, New York authorities |
| `PICK [state] [issuer]` | bonds offered now by one dealer (FMSbonds' public list) |

## Routes (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/muni/ratings` | `q` (state) | `rows [{state, sp, moodys, fitch, fitch_date, composite, composite_label, split, triple_a, rank, …}], count, sp_distribution, aaa_all, recent_actions` |
| `/api/muni/supply` | — | `outstanding_bn, date, outstanding_chg_1y_bn, net_issuance_bn, holders[], history` |
| `/api/muni/actions` | `q` | `headlines [{date, title, url, domain, agencies, action, rating}], fitch[], events[] (California draws / defaults)` |
| `/api/muni/actions?view=changes` | `q` (issuer, county) | `rows [{agency, issuer, from, to, action, notches, from_date, to_date, debt_type, county, id}], total, year[], since, sales` |
| `/api/muni/calendar` | — | `upcoming[] (with state, source), pending[] (sale date past), sold[] (California, 45 days), undated[], coverage[], weeks[], total_30d, deals_30d` |
| `/api/muni/search` | `q` (3+ characters) | `ca {rows}, tx {rows, fiscal_year}, ny {rows}, funds {rows, funds, available, reason}` |
| `/api/muni/offers` | `state`, `q` (description) | `rows [{state, description, coupon, maturity, price, ytm, wcy, to, moodys, sp, qty, mark, years, current_yield, tey, rated}], bands[], states[], total, tax_rate` |

Every answer also carries `source, url, ingested_at, stale, fixture, notes`, and `errors` where one source can fail on
its own.

## Sources and method

- Ratings: Wikipedia "List of U.S. states by credit rating" wikitext through the MediaWiki API (cited to the
  agencies), parsed by cell position; kv cache `muni:state_ratings`, 24 h. Composite = mean notches below AAA across
  the agencies; split = agencies 2+ notches apart.
- Headlines: GDELT DOC API (3 months, US). A title is kept when it names an agency, an action word, a bond or credit
  word and something municipal; agency, action and rating are read from the title, so they are approximate.
- California rating changes: DebtWatch records each agency's rating at every sale. For own-credit debt (general
  obligation, public enterprise, lease / certificate of participation, sales tax) of the last 6 years, a change between
  two successive sales of the same issuer, debt type, repayment source, lien and improvement district is listed with
  both sale dates. For insured sales the underlying rating is read ("AA/A+" = A+); letter-of-credit, short-term and
  split ratings are skipped. The action date itself is not known. About 4,500 sales and 240 changes on 2026-12-12; kv
  `muni:ca:ratingchanges`, 7 days.
- Supply: Fed Financial Accounts Z.1 table L.212 on FRED; quarterly, US$ bn.
- California (calendar, search, events): CDIAC DebtWatch public API (`debtwatch.treasurer.ca.gov/api/dataset/
  {issues|draws}/search`, keyless, the call its own site makes, `PUT`; robots.txt allows everything). A proposed sale is
  reported about 30 days ahead.
- Other calendars (`sources/muni_calendars.py`, 6 h): Ehlers "Upcoming Client Sale Dates" (Minnesota, Wisconsin…;
  robots Crawl-delay 10), Fiscal Advisors "Bond & Note Sales" (New York) and the City of Philadelphia bond calendar
  (month only). On 2026-12-12: 3, 28 and 3 sales. Not used: Grant Street, BondLink and Bernardi (terms forbid robots or
  copying), Ipreo / Parity (login), Oregon's calendar (host does not answer from outside), Kentucky's (blocked).
- Texas: Bond Review Board "local debt outstanding by issuance" on data.texas.gov (`3qmf-seku`, latest fiscal year),
  principal summed by issuer, issuance and pledge.
- New York: state authority new debt on data.ny.gov (`83xh-6x8i`), with CUSIP where the authority reported one; data to
  fiscal year 2024.
- ETF holdings: the latest SEC N-PORT filing of MUB, VTEB, SUB and HYMB (CUSIP, coupon, maturity, par, value). Price =
  value ÷ par at the report date; yield is solved to maturity and ignores calls. Needs the user's SEC contact
  (`SEC_USER_AGENT`); not checked against the live SEC (no test contact), built from the N-PORT schema.

## Dealer offerings (PICK)

`sources/muni_offers.py` reads the printable "Bond Offerings" list of FMSbonds, Inc. (the dealer's public page, served
by its trading platform, no login): about 210 bonds with state, ratings, quantity, coupon, maturity, yield to
maturity, worst-case yield and price (214 on 2026-12-12). One request for the whole list, cached 6 hours (kv
`muni:offers`). The platform publishes no robots.txt and the pages carry no terms about automated reading; the content
is the dealer's (all rights reserved), so it is shown for personal viewing with the dealer's name and a link and is not
redistributed. If the dealer publishes terms that forbid it, remove this reader. Computed here: current yield, the
taxable equivalent at the 37% top bracket (not for AMT bonds) and the median worst-case yield by term.

Not in it: CUSIP, call schedule, and every other dealer. Multi-dealer inventory (MarketAxess, TMC, ICE Bonds,
Bloomberg) needs an account or a licence; EMMA trades refuse automated clients.

## Limits

- No free national list of every muni CUSIP: EMMA (trades, continuing disclosure) refuses automated clients
  and CUSIP Global is paid. SMUN covers the sources above only.
- MNPL is not national: outside California it shows only what two advisors and Philadelphia publish. The complete
  30-day calendar and visible supply (Bond Buyer / Ipreo) are paid.
- The agencies' own action lists need a sign-in or forbid automated reading (KBRA's terms bar robots), so CDRA relies on
  headlines, Fitch's dates and, for California only, the changes visible between sales. Outside California, and for
  California issuers that have not sold bonds since the change, there is no free dated list by agency.
