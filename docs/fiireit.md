# FII as listed real estate (REIT convention): `fiireit.py`

In December 2026 Bloomberg reclassified Brazilian FIIs to the international convention for listed real-estate
companies and REITs. FIIs are no longer analysed only with fund tools: they get corporate indicators, valuation
metrics and real-estate sector tools, and they are compared with other listed real estate (US REITs). `fiireit.py`
does the same in PersonalBB on data the worker already reads (brapi Pro FII endpoints, CVM open data, Tesouro
Transparente). `reitus.py` (docs/reitus.md) fills the same keys for US REITs, so both fit one table.

Worker core only: the screens come later (see "What remains for the UI").

## Routes (all GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/fiireit/classes` | `refresh` | `classes`: `reitclass.table()` + `count` of FIIs per class; `mapping`: each brapi (segment, type) pair with its class and `n` |
| `/api/fiireit/universe` | `cls` (codes, comma-separated), `expr` (screen grammar over the numeric keys, e.g. `p_nav < 0.9 and dy_12m > 10%`), `policy` (`exclude`/`fail`), `sort` (key, `-` = descending; default `-mcap`), `limit` (default 500, max 2000), `refresh` | `rows` (contract rows), `matches`, `universe`, `total`, `coverage`, `excluded_missing`, `keys`, `mtg_keys`, `numeric`, `method` (definitions) |
| `/api/fiireit/sectors` | `fill`, `refresh` | `sectors`: per class (largest market cap first, then `ALL`) `cls, pt, en, gics, count, mcap` (sum), `mcap_n`, `median{p_nav, dy_12m, p_ffo, ffo_yield, cap_rate, vacancy_phys, ltv}`, `n{…}`; `history`: `{cls or ALL: [{date, p_nav, dy_12m, n}]}` monthly medians; `history_coverage` |
| `/api/fiireit/spread` | `fill`, `refresh` | `benchmark` `{date, rate, name, maturity, tenor}`, `current` `[{cls, dy_12m, n, spread}]` (`ALL` first), `history` `{cls: [{date, dy_12m, n, ntnb, ntnb_title, spread}]}`, `history_coverage`, `benchmark_source` |
| `/api/fiireit/<SYMBOL>` | `refresh` | `metrics` (contract row), `method` (per key, with the periods of this fund), `ffo_history` (last 8 filed quarters), `peers` `{cls, count, rows (15 by market cap), median}`, `cvm {cnpj, name, segment_cvm}` |

Every response carries `errors`, `sources` (brapi list + CVM files with `ingested_at` / `stale`), `as_of`, `stale`,
`fixture`, `source`. `fill=1` lets the request fetch history batches from brapi (paid; at most `FILL_BUDGET` = 6
calls of `BATCH` = 20 funds); without it the history shows what is cached. `refresh=1` re-downloads the list and the
CVM files. Both are network work: `SIDE_EFFECT_WHEN` candidates.

Adapters for later wiring (pure Python, no route): `fiireit.fields_for(symbol) -> {contract keys}` (MTG keys added
for mortgage FIIs; `{}` for an unknown symbol) and `fiireit.series_for(symbol, key) -> [{date, value}]` for `p_nav`,
`dy_12m`, `nav_ps`, `price` (monthly, brapi `/fii/indicators/history`), so `HGLG11 GFLD PNAV` can be wired in
`gfields`. `fiireit.sectors()` is what `reitus.compare` reads.

## Contract row

Keys shared with `reitus`: `symbol, name, cls, cls_label, currency ("BRL"), price, mcap, nav_ps, p_nav, dy_12m,
dist_ps_ttm, ffo_ps_ttm, affo_ps_ttm, p_ffo, ffo_yield, payout, ev, debt, assets, ltv, noi_ttm, cap_rate,
vacancy_phys, vacancy_fin, delinquency, area_m2, rent_m2, top_asset_share, n_assets, investors, as_of`, plus the
mortgage keys `cri_share, idx_mix, avg_spread, cri_ltv, cri_duration` on every row (filled for MTG only).
Extra keys: `cls_label_pt`, `gics`, `cls_basis` (`segment` | `assets` | `type`), `cls_segment` (what
`reitclass.classify` alone says), `segment`, `segment_type`, `cnpj`, and `periods {market, ttm [first, last
quarter], quarters, stale, latest_quarter, balance (YYYY-MM), balance_delivered, quality}`.

Ratios are fractions; money in R$; per-unit values in R$ per unit. Missing is `null`, never 0. A blank line of a
filed CVM informe is zero (CVM leaves zero lines blank): a fund with a filed balance and no debt lines has `debt 0`;
a fund without the informe has `debt null`.

| Key | Source | Definition |
| --- | --- | --- |
| `price`, `nav_ps`, `p_nav`, `dy_12m`, `investors` | brapi `/fii/list` | as provided (`p_nav` = price ÷ NAV when brapi leaves it blank) |
| `mcap` | brapi × CVM monthly | price × `Cotas_Emitidas` of the latest monthly informe |
| `ffo_ps_ttm` | CVM quarterly | **FFO** per quarter = net result (accrual, `Resultado_Trimestral_Liquido_Contabil`) − fair-value adjustments (investment properties, securities, liquidity investments) − result of investment-property sales (sale revenue + cost). Per unit = each quarter ÷ that quarter's units (`Quantidade_Cotas_Emitidas`), summed over the fund's last 4 filed quarters |
| `affo_ps_ttm` | CVM quarterly | **AFFO** per quarter = cash-basis net result (`Resultado_Trimestral_Liquido_Financeiro`, the basis of the 95 % payout rule) − cash result of property sales |
| `dist_ps_ttm` | CVM quarterly | `Rendimentos_Declarados` is semester-to-date: Q1, Q3 as filed; Q2 = Q2 − Q1, Q4 = Q4 − Q3 (null when the earlier quarter is missing or the difference is negative); per unit as FFO |
| `p_ffo`, `ffo_yield` | computed | price ÷ FFO per unit (null when FFO ≤ 0); FFO per unit ÷ price |
| `payout` | CVM quarterly | distributions TTM ÷ FFO TTM, fund level (as reitus; null when FFO ≤ 0) |
| `debt` | CVM monthly | `Obrigacoes_Aquisicao_Imoveis` + `Obrigacoes_Securitizacao_Recebiveis` (CRI issued by the fund) |
| `ev` | computed | market cap + debt − liquid assets (`Disponibilidades` + `Titulos_Publicos` + `Titulos_Privados` + `Fundos_Renda_Fixa`) |
| `assets`, `ltv` | CVM monthly | `Valor_Ativo`; debt ÷ total assets |
| `noi_ttm` | CVM quarterly | rental income + property expenses + other property items (accrual), TTM; null without rental income |
| `cap_rate` | computed | NOI TTM ÷ market-implied value of the buildings held directly = EV − (CRI + LCI + FII units + stakes in real-estate SPEs, whose income is not rent). Null below 25 % of assets in buildings and for MTG / FOF. reitus uses NOI ÷ EV: the same for a company that holds only buildings |
| `vacancy_phys` | CVM quarterly | area-weighted vacancy of the finished rental buildings, latest quarter |
| `delinquency` | CVM quarterly | revenue-share-weighted delinquency of those buildings |
| `area_m2`, `top_asset_share`, `n_assets` | CVM quarterly | gross area of finished rental buildings; largest building's share of revenue; buildings (financial assets for MTG / FOF) |
| `rent_m2` | computed | rental income TTM ÷ 12 ÷ leased area (area × (1 − vacancy)), R$/m²/month |
| `vacancy_fin` | — | financial vacancy is not filed with CVM nor given by brapi: always null |
| `cri_share` | CVM monthly | (`CRI` + `CRI_CRA`) ÷ total assets |
| `idx_mix`, `avg_spread`, `cri_ltv`, `cri_duration` | — | CRI indexers, rates, collateral LTV and maturities are not in the CVM files, and brapi's portfolio leaves maturities blank (checked Dec 2026): null |
| `as_of` | CVM / brapi | end of the latest filed quarter (as reitus: latest fundamentals period), else the market-data date |

There is no NAREIT standard for FIIs; FFO and AFFO here are documented approximations (`method[key].approx`). FIIs
carry buildings at fair value and do not depreciate them: removing the revaluation plays the role NAREIT's
depreciation add-back plays for a US REIT. AFFO has no separate capex line: FIIs expense maintenance
(`Despesa_Manutencao_Investimento`), which the cash result already includes.

### Data quality guards (CVM filing errors seen in the 2026 files)

- Vacancy: when the buildings reporting a vacancy ≥ 80 % still carry over half of the fund's revenue share, the fund
  filed occupancy in the vacancy column (e.g. HSML11 0.97, XPML11 1.0): `vacancy_phys` null, `periods.quality`
  `["vacancy_suspect"]`.
- Delinquency above 50 % (a paid share filed as delinquency, e.g. ANCR11 0.96): null, `delinquency_suspect`.
- Percent columns above 1 are read as percentages (12.5 → 0.125); above 100 they are errors (null).
- Per-fund outliers remain where the filing itself is wrong (units, revaluations): the sector medians are robust to
  them, single rows show them as filed.

## Classes (reitclass + holdings)

`reitclass.classify(segmentoAtuacao, segmentType)` gives the property class; the named segment wins. brapi files
`Multicategoria` (or `Logística`, `Escritórios`) for many paper and fund-of-funds FIIs (KNCR11, KNIP11, VGIR11,
MXRF11, HFOF11…), so `fiireit.refine_class` lets the holdings decide first: CRI + LCI ≥ 50 % of total assets → MTG,
FII units ≥ 50 % → FOF (latest monthly informe; `cls_basis = "assets"`); without a filed balance, type `papel` /
`fof` wins over a generic segment (DIV / OTH; `cls_basis = "type"`); otherwise the segment class stays.
`cls_segment` keeps `reitclass`'s own answer. On 2026-12-12 (478 FIIs) this moved 145 funds; the classes were
DIV 127, MTG 83, FOF 65, OFF 44, OTH 42, IND 38, RET 37, RES 31, HLT 9, HOT 2.

| Code | pt | en | GICS-style | brapi segment / type → class |
| --- | --- | --- | --- | --- |
| IND | Logístico e industrial | Industrial & logistics | Industrial REITs | Logística, galpões, industrial |
| OFF | Lajes corporativas | Office | Office REITs | Escritórios, lajes, corporativo |
| RET | Shoppings e varejo | Retail | Retail REITs | Shoppings, Varejo, renda urbana |
| RES | Residencial | Residential | Residential REITs | Residencial |
| HOT | Hotéis | Hotel & resort | Hotel & Resort REITs | Hotel, hospedagem, resort |
| HLT | Saúde e hospitais | Health care | Health Care REITs | Hospital, saúde |
| EDU | Educacional | Education | Other Specialized REITs | Educacional, ensino |
| AGR | Agro e terras | Farmland & agribusiness | Other Specialized REITs | Agro, terras |
| DC | Data centers | Data centers | Data Center REITs | Data center |
| STO | Autoarmazenagem | Self-storage | Self-Storage REITs | Self storage, autoarmazenagem |
| TWR | Torres e infraestrutura | Towers & infrastructure | Telecom Tower REITs | Torres, infraestrutura |
| TIM | Florestas | Timber | Timber REITs | Florestal |
| BNK | Agências bancárias | Bank branches (net lease) | Other Specialized REITs | Agências bancárias |
| MTG | Papel (recebíveis imobiliários) | Mortgage REIT | Mortgage REITs | Títulos e Val. Mob., recebíveis, CRI, papel; type `papel`; CRI + LCI ≥ 50 % of assets |
| DEV | Desenvolvimento | Development | Real Estate Development | Desenvolvimento, incorporação |
| DIV | Híbrido / diversificado | Diversified | Diversified REITs | Híbrido, Multicategoria, misto; type `hibrido` |
| FOF | Fundo de fundos | Fund of REITs | Fund of REITs | Fundo de fundos; type `fof`; FII units ≥ 50 % of assets |
| OTH | Outros | Other | Other Specialized REITs | anything else (`tijolo` with an unknown segment, no segment) |

## Sources and caches

| Data | Source | Calls | Cache |
| --- | --- | --- | --- |
| price, NAV, P/NAV, DY 12m, investors, segment, type, CNPJ | brapi Pro `/fii/list` (`brapi_fii.fii_list`) | 1 for every FII | sqlite `brapi_fii_list`, 12 h |
| quarterly results, buildings, financial assets | CVM `FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_YYYY.zip` (`sources/cvm_fii_trim.py`) | current + previous year | raw zip in the download cache; parsed in kv `cvmtrim:v2:q:<year>`, 24 h |
| balance (assets, units, cash, CRI, debt lines) | CVM `FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_YYYY.zip` (same download as FIIM) | current + previous year | kv `cvmtrim:v2:m:<year>`, 24 h |
| monthly P/NAV, DY 12m, NAV, price of every FII | brapi Pro `/fii/indicators/history`, 20 symbols per call, 5 years | ≤ 6 per request with `fill=1` (24 calls fill ~480 funds) | kv `fiireit:ih:v1:<hash>`, 24 h |
| NTN-B real yield | Tesouro Transparente `PrecoTaxaTesouroDireto.csv` (`sources/tesouro_transparente.py`) | 1 | download cache, 12 h |

The universe never makes a per-fund call: one list call and four yearly CVM files give every metric for every fund
(the profile route reads the same cached inputs). FIIs are matched to CVM by CNPJ, else by the ticker derived from
the ISIN (`BRHGLGCTF004` → `HGLG11`). A failed CVM file leaves its metrics null and is listed in `errors`; a failed
refresh serves the previous copy (`stale`).

Coverage on 2026-12-12 (478 FIIs in the list): price 454, market cap 437, FFO 447, payout 320, debt 466, NOI 191,
cap rate 158, vacancy 201 (16 filings blanked by the guards).

## Spread over the NTN-B

Benchmark: the NTN-B (Tesouro IPCA+ com Juros Semestrais) whose maturity is closest to 5 years, buy rate (IPCA+ real
yield), last quote within 7 days (NTN-B Principal only when the file has no NTN-B). `current`: median brapi DY 12m
(all FIIs and per class) − the benchmark today. `history`: monthly median DY 12m of the history panel − the
benchmark quoted at that month's end. FII distributions are tax-exempt for individuals and NTN-B coupons are not:
the spread is gross. The DY is nominal and the NTN-B is a real yield, as the market quotes this spread.

## Limits

- FFO / AFFO are approximations (no NAREIT standard in Brazil); the CVM income statement is what the administrator
  filed, unaudited until the yearly DFIN. Quarterly filings arrive up to ~45 days after the quarter.
- `mcap` uses the units of the latest monthly informe; an issuance after it shows next month.
- Class-median history covers only the funds whose history batch is cached (`history_coverage`); a fresh install
  needs four `fill=1` requests to cover the universe.
- No financial vacancy, CRI indexers, rates, collateral LTV or maturities in structured public data.
- Funds holding buildings through SPEs (`re_companies`) report that income as dividends, not rent: their NOI and cap
  rate cover only the buildings held directly.

## Screens (apps/desktop/src/functions/reit*.ts)

- `<TICKER> REITP` (and the REIT tab of `<FII> FII`): class, valuation (approximate values in italics with the
  `method` note), operations, mortgage block, quarterly FFO chart, class peers with median and percentile, and the
  facts the AI read from the latest management report (fiidocs, on click).
- `REITBR [CLASSES|UNIVERSO|SPREAD|BRUS|HIST]` (alias `FIIREIT`) and `REITUS [CLASSES|UNIVERSO|BRUS]`.
- `BI REITN`, `BI RETRN`, `BI OFCRN`, `BI APTRN`, `BI HLCRN` open `REITUS` on the matching class (functions/reit-bi.ts).
  `BI REALA` is Asia-Pacific real estate: no free source, it stays on the generic BI page.
- `<FII> GFLD PB|DY|NAVPS`: brapi's monthly indicator history through `series_for` (gfields.py `FII_SERIES`).
- Not wired yet: `fields_for` inside SCREEN and COMP (COMP of an FII links to REITP instead).
