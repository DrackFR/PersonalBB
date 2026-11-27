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
| Shares | **BR:** the CVM capital composition of a filing (doc, period, version) received by asof, then put into the units of the as-traded price (× the share events between the count's period end and the price's day). Its unit (units or thousands) is checked two ways with data of the date. (1) Price × shares ÷ book equity: within 0.05–50 it is used as is; below 0.05, and with ×1000 landing within 0.2–20, it is thousands (a real P/B of about 0.03 is not scaled); anything else, or no positive equity, says nothing. (2) The count the filing itself implies: net income of the parent ÷ basic earnings per share (DRE 3.99.01.xx, year-to-date column of the same filing; a range when ON and PN earn differently): the filed count within ×/÷ 3 of it is units, the same after ×1000 is thousands, anything else says nothing (EPS per lot of a thousand, EPS below R$ 0.005, signs that differ). Both agree, or only one has an opinion → that answer (`unit_check.basis` "pb+eps", "pb" or "eps": zero/negative-equity names and a tiny P/B are settled by EPS); neither → `unverified` (`unverified_reason` "unit"); they disagree → `unverified` ("unit_conflict"). With no price on the date it is `unverified` ("price_missing"); with an as-traded (COTAHIST) close but no list of share events, "events_missing". **An unverified count is not used:** no per-share value, no market cap, no EV/EBITDA default; the field asks for the user's number (`inputs.shares.filed` shows the filed one). A current price or market cap in hybrid mode never converts or rescales a filed count. The share events used (date, type, factor) show in `pit.components.shares.events`, the check in `pit.components.shares.unit_check`. **US:** the dei cover-page count filed by asof, × the splits that took effect between the count's own day and the close's day (ex-date in (count day, price day]). | `dcf._br_shares`, `dcf.shares_asof`, `dcf.verify_share_scale`, `dcf.eps_shares`, `dcf.eps_scale` |
| Price | The close on or before asof. **BR:** as traded that day. brapi restates closes to current-share units, so the close is multiplied by the factors of the share events (DESDOBRAMENTO, GRUPAMENTO, BONIFICACAO) whose last cum date is on or after the bar. COTAHIST closes are as traded: when `app.h_prices` restates them to current shares (`cotahist_units` "current"), the as-traded close in `close_raw` is used; older payloads carry it in `close`. Only the events the stored bar can carry are undone: those with a last cum date before the day the bar was fetched (`price_bar.ingested_at`) — a bar kept from an older download (free brapi plan) is not restated for a later split, and no bar is for an event brapi lists ahead of its date. The events used show in `pit.components.price.events`. A restated close × factors above R$ 500 (an event missing from brapi's list), or no event list at all, means no price. **US:** the raw close (Tiingo/Polygon/Yahoo closes are stored as traded); a later split is never read. **Older than 31 days → no price.** | `dcf._price`, `dcf.as_traded` |
| rf | **US:** 10-year Treasury par yield on the last date ≤ asof (Treasury yearly file). **BR:** stored DI1 10-year settlement (2520 DU) within 31 days. Otherwise, the latest Tesouro Direto LTN/NTN-F buy quote within seven calendar days, choosing the maturity closest to ten years on that observation date. Before the nominal file starts on 2004-12-31, the dated SGS 1178 Selic overnight rate is annualized. | `wacc._rates_us_asof`, `wacc._rates_br_asof` |
| Implied inflation | **US:** Treasury − TIPS at 10 years, same date. **BR:** compounded nominal/real spread when an NTN-B or NTN-B Principal buy quote exists on the same day and its remaining maturity is within two years of the nominal rate’s tenor. Optional. | same |
| Beta | Weekly OLS over the 2-year window ending at asof; **at least 52 weekly returns**, otherwise missing. The closes are adjusted as they could be on asof (`wacc.closes_asof`), not the adjusted series served today: **BR** closes × (1 − D/P) of the proceeds with last cum date ≤ asof only, never rounded; **US** raw closes in the shares of asof (`split_adj` of the bar ÷ that of the last bar ≤ asof) and the dividends gone ex by asof; an index (^BVSP) as it is. As-traded COTAHIST bars are taken to brapi's units with the share-event list; without the list, a daily move beyond −45% / +80% (a split) means no beta. | `wacc.closes_asof`, `wacc.back_adjusted`, `wacc.beta_asof` |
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
- the statements — all of them: a statement the CVM had received by asof whose numbers are no longer in the data
  (CVM's files keep the last version only, so a filing restated after asof loses the figures of the day) is listed
  in `pit.superseded` and makes coverage incomplete (`missing` has "filings"); the valuation uses what is left. The
  same goes for a share count whose composição row now belongs to a later version. The check reads the yearly index
  of each CVM zip, which names every version with its receipt date;
- net debt (FCFF) or book equity (RIM);
- a share count whose unit could be checked;
- the price;
- unless the user typed the WACC or Ke, every WACC component: `rf, beta, erp, crp, kd, tax, e, d`. `kd` is required
  only when D > 0. RIM requires only the Ke parts.

`infl` is optional (`optional_missing`). Without it, the default terminal g is the fixed convention.

minorities / nonop absent from the filings: 0 with basis convention and the note 'zero assumido (não reportado)'.

**FCFF or RIM as of a date** (`dcf.classify_asof`; `pit.classification` and the component `pit.components.model`).
Today's CVM sector and today's SEC SIC code are never read in historical mode — neither register keeps a history, so
they are current values. The model is an input like the others:

1. **A dated register entry** (`basis: "asof"`): the sector of the last Formulário Cadastral (FCA) version CVM had
   received by asof (`dcf.br_sector_asof`; the FCA is refiled when the register changes and each version has its
   receipt date). It is read only from the yearly FCA zips already in the raw cache (pitshares downloads them for
   the listings); the DCF downloads nothing for it. The bank / insurer form of the as-of statements also makes the
   company financial. The dated sector is the `sector` shown. **US:** the stored SEC data (submissions,
   companyfacts) has only today's SIC, so there is no dated entry.
2. **The as-of statements' own evidence** (`basis: "statements"`, dated with the filing). **BR** (`dcf.br_evidence`):
   the CVM form the company files — financial institutions ("Receitas da Intermediação Financeira") or insurers →
   RIM; commercial/industrial ("Receita de Venda de Bens e/ou Serviços") → FCFF, unless at least half of its EBIT is
   equity-method income (a holding: the form does not settle it). **US** (`dcf.us_evidence`, facts filed by asof,
   last fiscal year end): a classified balance sheet (current assets and liabilities) with no bank/insurer account →
   FCFF; an unclassified one with bank/insurer accounts (Deposits, InterestExpenseDeposits, NoninterestExpense,
   ProvisionForLoanAndLeaseLosses, PremiumsEarnedNet, PolicyholderBenefitsAndClaimsIncurredNet) and no inventory or
   cost of sales → RIM; anything else is not settled.
3. **Neither decides** (`basis: "missing"`): coverage is incomplete, `missing` has "model", **no number is computed**
   (`valuation` null, no projection, scenarios or sensitivity), and a warning asks for `model=fcff` or `model=rim`.
   A `model=` in the request is always honoured and marked as the user's (`basis: "user"`, "model" in `pit.user`).
4. **Hybrid** (`mode=hybrid`) fills only this gap with today's label, marked like every hybrid input (`basis:
   "current"`, `hybrid: true`, today's date, source "setor do cadastro CVM de hoje: …" / "SIC de hoje: …"). The WACC
   as of the date keeps the historical base, so a cached as-of WACC never carries today's label.

Without `asof` nothing changes: the bank form or today's sector / SIC 6000–6499 decides.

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
- DCF: price, shares, model (FCFF or RIM, when no dated evidence decides).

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

- DCF: `dcf:base:v4:{T}:{hist}:{asof}` and `dcf:px:v3:{T}:{asof}`.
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

`sidecar/tests/test_dcf_vintage.py` is the temporal proof (65 tests). A synthetic world is a list of dated records;
a snapshot renders what every source would serve on a given day (brapi closes restated to that day's shares, the
dividends paid by then, CVM zips with the last version of each filing and the index of all versions, SEC
companyfacts with the filings made by then, raw US closes with `split_adj`).
- **Invariance (BR and US):** the DCF as of 2021-06-30 on the snapshot of that day and on the snapshot of
  2024-12-30 is the same answer byte for byte — after a later annual filing, a restatement of FY 2020, a quarter
  ending on asof but published later, prices ×3, a split and a reverse split, dividends, +500 bp, new index points
  and a new sector label / SIC code (a bank, an insurer, a retailer: the model does not move). The one thing that
  may differ is the list of later share events a restated close was converted with; sector, model, model reason and
  `pit.classification` are compared like every value. No date after asof appears anywhere in the answer; today's sources
  are never called. Also around the split's last cum day / ex-date, the filing's receipt day and a pre-TCJA date.
- **Converse:** with rf, the price, the share count, the index history, the event list or every dated statement
  taken away at T (newer data and sentinel "today" values being available), coverage is incomplete, there is no
  number, and no sentinel value is in the answer.
- **Hybrid:** each fallback carries its own date and source and is the only thing marked; today's price or market
  cap does not convert or rescale a filed count.
- **The detector detects:** injected look-aheads (statements ignoring the receipt date, the restated version, the
  latest close, a restated close left as is, a later share count, the latest rate, the adjusted series served
  today, a beta window past asof; US facts filed later, the latest Treasury rate) each make the comparison fail or
  are refused by the guard.
- **Classification:** each branch — a dated FCA sector (and each version from its receipt day), the statement
  forms (commercial, bank, insurer; US classified / bank-like), a holding or an unrecognised form asking for
  `model=` with no number, an explicit `model=` marked as the user's, hybrid using today's label marked, a hybrid
  run leaving nothing behind for a historical one, and no change without `asof`.
- **Restatements:** a fresh install after the restatement says FY 2020 is superseded and never shows a restated
  number; a history with a missing year has no two-year "growth".
- **Share unit by EPS**, **bars from an older download / events listed ahead**, **vendor rounding** (cent-rounded
  restated closes, a 3:1 split and a 10% bonus: same declared inputs, values within the rounding).
- **Independent arithmetic:** beta, WACC, FCFF, terminal value, bridge and value per share recomputed from the
  fixture's definitions without any function of the product (agreement to 1e-9).

## Known limits

- **Brazil rf:** Tesouro Direto history is sparse in the first years of the archive. The fallback can use a shorter
  government bond, with its quoted maturity and remaining tenor identified in WACC. Before 2004-12-31, the
  overnight Selic fallback does not supply a breakeven. Dates without a qualifying market observation still need a
  user-supplied rate or hybrid mode.
- **Undated CVM versions:** they are excluded rather than estimated (the optional "estimated" basis is not
  implemented).
- **Share-unit check:** without usable EPS in the count's filing, a genuine P/B below 0.05 is never scaled unless
  ×1000 lands in 0.2–20. The EPS check was validated on fixtures only, not yet against a sweep of real CVM filings
  (EPS per lot of a thousand, EPS restated for a split between period end and filing).
- **Share counts before 2020 (BR):** the DFP/ITR composição do capital file starts in 2020 (pitshares uses the FRE
  for earlier years; the DCF does not read it yet), so earlier as-of dates have no count: incomplete.
- **Beta:** brapi rounds its restated closes to the cent, so after a later split that is not a power of two the
  as-of beta agrees only within that rounding (`BrRoundingTest`). Bars of mixed vintage (free brapi plan) are
  converted for the price, not for the beta window. The US series uses `split_adj` ratios (exact with no later
  split, one ulp otherwise).
- **US prices:** raw (as-traded) closes: Tiingo, Polygon and Yahoo are stored un-adjusted (`markets._us_fallback`).
  A cover-page count dated before the first stored bar cannot be checked for splits in between.
- **Historical market cap:** it is close × filed share count, not a vendor market-cap series.
- **Ticker → company:** `app.resolve` / `edgar.lookup` map today's ticker; a ticker reused by another company is
  not detected as of a date.
- **FCFF vs RIM as of a date:** the statement-form rules were checked on fixtures, not on a sweep of real filings:
  the insurer form is recognised by its top line ("Receitas das Operações" / prêmios / seguros) plus a claims line
  ("sinistros"), and a form the rules do not know asks for `model=` (the safe side). In historical mode some names
  get a model that differs from today's automatic one, or are asked: holdings whose EBIT is mostly equity income
  (insurer and bank holdings filing the commercial form) are asked unless a cached FCA dates their sector; US names
  under SIC 6000–6499 with a classified balance sheet (insurance brokers, exchanges) are valued by FCFF; US
  companies with an unclassified balance sheet and no bank/insurer accounts (asset managers, some REITs and
  holdings) and manufacturers with a finance arm are asked. A dated SIC would need each filing's header (not stored).
- **Not done yet (backlog):** the hybrid Kd preference; making hybrid cases reproducible; the DCF "Consenso" seed
  in the UI fills today's estimates as user assumptions also when a date is set.
