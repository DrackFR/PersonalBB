# DCF and WACC as of a date (point in time)

User decision, 2026-11-10 (plan task C07, audit finding A05): **a DCF with `asof` is fully historical by default.**
Every input is taken as it was on that day, and nothing dated after it is used. Hybrid mode exists only as an explicit
opt-in and is flagged everywhere it shows.

"Available on asof" means **known by the end of that day**: a filing received, a fact filed or a close printed on
`asof` itself counts (`date <= asof`). An `asof` after today is refused (400).

## Parameters

| Where | Parameter | Meaning |
|---|---|---|
| `GET /api/dcf/{T}/calc`, `GET /api/dcf/{T}` | `asof=YYYY-MM-DD` (flat or inside `a=`) | value the company as of that day |
| same | `mode=historical` (default) \| `hybrid` | `hybrid`: inputs with no value on `asof` fall back to today's value, each one marked |
| `GET /api/wacc/{T}` | `asof`, `mode` | the same, for the WACC calculator on its own |
| UI `DCF` / `WACC` | toolbar "Data-base" (date; the max is today in the user's time zone) and "Híbrido" | an empty date means today's data |

## What "as of" means for each input

| Input | Historical value (asof) | Code |
|---|---|---|
| Statements (history, LTM, balance sheet) | **BR:** periods with `dt_refer <= asof`; per period, the highest version with a CVM receipt date (DT_RECEB) `<= asof`. A version without a receipt date is never used as of a date: it is listed in `pit.undated_excluded`. A version restated after asof is ignored; when only the restated version is in the data, the year is missing. **US:** facts with `filed <= asof`; facts without `filed` are ignored. | `dcf._pit_versions`, `dcf.br_periods`, `wacc.filed_by` |
| Shares | **BR:** the CVM capital composition of a filing (doc, period, version) received by asof, then put into the units of the as-traded price (× the share events between the count's period end and the price's day). Its unit (units or thousands) is checked by price × shares ÷ book equity: within 0.05–50 it is used as is; below 0.05, and with ×1000 landing within 0.2–20, it is scaled ×1000 and flagged (a real P/B of about 0.03 is not scaled); anything else, or no positive equity, makes it `unverified` (`unverified_reason` "unit"). With no price on the date it is `unverified` with reason "price_missing". A current price in hybrid mode is not used for this check. The share events used (date, type, factor) show in `pit.components.shares.events`. **US:** the dei cover-page count filed by asof. | `dcf._br_shares`, `dcf._br_shares_asof`, `dcf.verify_share_scale` |
| Price | The close on or before asof. **BR:** as traded that day. brapi restates closes to current-share units, so the close is multiplied by the factors of the share events (DESDOBRAMENTO, GRUPAMENTO, BONIFICACAO) whose last cum date is on or after the bar. COTAHIST closes are as traded: when `app.h_prices` restates them to current shares (`cotahist_units` "current"), the as-traded close in `close_raw` is used; older payloads carry it in `close`. The events used show in `pit.components.price.events`. A restated close × factors above R$ 500 (an event missing from brapi's list), or no event list at all, means no price. **Older than 31 days → no price.** | `dcf._price`, `dcf.as_traded` |
| rf | **US:** 10-year Treasury par yield on the last date ≤ asof (Treasury yearly file). **BR:** the DI1 10-year vertex (2520 DU) of the stored settlements ≤ asof. **Older than 31 days → missing.** | `wacc._rates_us_asof`, `wacc._rates_br_asof` |
| Implied inflation | **US:** Treasury − TIPS at 10 years, same date. **BR:** not available as of a past date (no NTN-B history). Optional. | same |
| Beta | Weekly OLS over the 2-year window ending at asof, closes ≤ asof only; **at least 52 weekly returns**, otherwise missing. | `wacc.beta_asof` |
| E | The as-traded close × the share count in the same units. Inherits the price's 31-day rule. | `wacc.defaults_asof` |
| D (net/gross), Kd | Balance sheet and last fiscal year from the filings available by asof. **BR:** BPP 2.01.04 + 2.02.01, BPA 1.01.01 + 1.01.02, DRE 3.06.02. **US:** 10-K XBRL filed by asof. | `wacc._fin_br_asof`, `wacc._fin_us` |
| Tax (WACC and the NOPAT tax fallback) | Statutory rate as known on asof. **US:** 35% before the TCJA was enacted on 2017-12-22, 21% from that day. **BR:** 34%. Dated with the law's date. | `wacc.statutory_tax` |
| ERP, CRP | Conventions (5.0%, 0), undated. | `wacc.wacc` |
| Terminal g | The implied inflation of the date (basis of `infl`; current in hybrid), or the fixed convention. | `dcf.point_in_time` |
| Exit multiple | EV/EBITDA at the date's price (dated with the price), or the 8x convention. | same |

Every input in the WACC and DCF answers carries `value`, `date`, `source` and `basis`:
- `historical`: dated on or before asof.
- `current`: today's data. Either there is no asof, or it is a hybrid fallback, which also carries `hybrid: true`.
- `convention`: an undated rule.
- `user`: typed by the user ("premissa do usuário").
- `missing`.

A value dated after asof that reaches the assembler is refused (`future_refused`) and treated as missing. This
applies to a WACC input, a balance sheet or a share count. A filing without a receipt date, received after asof, or
for a period ending after it makes the request fail.

## Coverage and the "no silent today" rule

`pit.coverage` (DCF) and `coverage.status` (WACC) are `complete` or `incomplete`; `missing` names the components.

The required set is:
- the statements;
- net debt (FCFF) or book equity (RIM);
- a share count whose unit could be checked;
- the price;
- unless the user typed the WACC or Ke, every WACC component: `rf, beta, erp, crp, kd, tax, e, d`. `kd` is required
  only when D > 0. RIM requires only the Ke parts.

`infl` is optional (`optional_missing`). Without it, the default terminal g is the fixed convention.

minorities / nonop absent from the filings: 0 with basis convention and the note 'zero assumido (não reportado)'.

**What happens when coverage is incomplete:**
- No valuation number is produced while the discount rate lacks a component: the WACC/Ke is `null`, `valuation` is
  `null`, and a warning says what is missing and how to fill it.
- **A missing price suppresses the whole valuation.** E (price × shares), and so the WACC, is missing too. The same
  goes for an unverifiable share count.
- If the user types the WACC, a missing price only removes the upside, and coverage still says incomplete.
- No dated filing left as of the date: the request fails with "cobertura incompleta: nenhuma demonstração recebida
  até …", which lists the undated filings that were excluded.
- To complete a valuation, the user either types the component (then `basis: "user"`), or asks for `mode=hybrid`.

Other lists in the answer:
- `stale`: market inputs (rf, beta, E, price) dated 11–31 days before asof. They are still used, and flagged.
- `too_old`: rf, E or price older than 31 days. They are missing.
- `unverified`: a share count whose unit could not be checked.
- `share_scale`: `ok`, `scaled` or `unverified`.

## Hybrid

Hybrid applies only with `mode=hybrid`, and only to components with no historical value:
- WACC: rf, beta, E, infl, D, Kd.
- DCF: price, shares.

Each filled component keeps its own (current) date and source, with `basis: "current"` and `hybrid: true`. The answer
reports the mode actually used as `mode: "hybrid"`. A hybrid request that needed no fallback reports `historical`,
and `mode_requested` keeps the request. Statements never fall back. In the UI a red "HÍBRIDO @ date" chip lists the
current components.

## Saved cases

The `dcf_case` table is unchanged.
- `assumptions_json` keeps `asof` and `mode` when the user set them, so reopening the case recomputes as of the same
  date.
- `summary_json` gains additive keys (`dcf.case_record`): `asof`, `mode`, `valuation_date`, `coverage`, `missing`,
  `hybrid`, `inputs` (value/date/source/basis per component), `price_date`, `filings` (label, doc, period, version,
  available_at) and `restore` (`{asof, mode}`).
- A case saved without asof is a current-data valuation. Reopening it recomputes on today's data. Setting the date to
  `restore.asof` *approximates* that day: point-in-time data instead of the live quote it used. The UI says so.
- Cases saved before this change have no `restore`. The UI says they recompute on today's data and shows their
  `computed_at`.

## Cache keys

- DCF: `dcf:base:v3:{T}:{hist}:{asof}` and `dcf:px:v3:{T}:{asof}`.
- WACC: `wacc:defaults:{T}` (current) and `wacc:defaults:{T}:asof:{asof}` (historical).

## Tests

`sidecar/tests/test_dcf_asof.py` covers:
- **US invariance:** a later 10-K, a restatement, a 10-Q, a share count, prices ×3 and rf +500 bp, all after asof,
  give a byte-identical historical answer. Facts without `filed` are ignored.
- **Brazil, end to end with CVM facts in the test store:**
  - an undated restatement, and an undated future DFP with a typed WACC (the reviewer's cases B and C), change nothing;
  - with no dated filing left, the request is refused;
  - a 2:1 split after asof changes nothing;
  - a share count reported in thousands is scaled;
  - an unverifiable share unit makes coverage incomplete;
  - a price older than 31 days is missing.
- **Rules:** inputs older than 31 days, beta with fewer than 52 weeks, TCJA on 2017-12-22 for both the WACC and the
  NOPAT fallback, g and exit components.
- **Behaviour:** missing history → incomplete with no number; user assumptions; hybrid only on request and marked;
  future dates refused; cache keys; saved-case record.

## Known limits

- **Brazil rf:** rf as of a date depends on the DI1 settlements the app has stored (CURVE BR backfills about one
  year). Older dates have no rf, so coverage is incomplete unless the user types rf or uses hybrid. There is no
  historical implied inflation for Brazil.
- **Undated CVM versions:** they are excluded rather than estimated (the optional "estimated" basis is not
  implemented).
- **Share-unit check:** a genuine P/B below 0.05 is never scaled unless ×1000 lands in 0.2–20 (then it would be read as a count in thousands). The EPS cross-check (DRE earnings per share vs net income) is not implemented.
- **Beta:** uses adjusted closes up to asof. The adjustment factors only involve events between the two dates of
  each return.
- **US prices:** they need no conversion. The US layer stores raw (as-traded) closes: Tiingo, Polygon and Yahoo
  are un-adjusted (`markets._us_fallback`), so they pair with the dei count as filed.
- **Historical market cap:** it is close × filed share count, not a vendor market-cap series.
- **Not done yet (backlog):** the current SIC/sector deciding FCFF vs RIM; the hybrid Kd preference; making hybrid
  cases reproducible.
