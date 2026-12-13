# Energy screens: NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM, UNTC

Physical energy prices, energy statistics, power, carbon, production, biofuels, storms and unit conversion, all from
keyless public data. A missing value is null and shows as "—". Computed numbers show in italics.

| Function | Aliases and tab mnemonics | Worker |
| --- | --- | --- |
| `NRGP [PRECOS\|TIPOS\|PRACAS\|BTU\|CRACKS\|SPREADS\|CARVAO\|RVP\|GLOBAL\|BRASIL]` | `CRUD`, `NATG`, `EGAS`, `BTU`, `COAL`, `RVP`, `CRKS`, `CARC` | `energyprices.py` |
| `DOE [PETROLEO\|GAS\|SONDAS\|REFINO\|PARADAS\|CALENDARIO\|BOLETINS\|LNG\|QUEIMA\|MUNDO]` | `BOIL`; `APIS`, `LNG`, `BURN`, `ENST`, `FDM`, `RIG`, `REFO`, `NRGZ` (`BGAS`), `ECO10` | `energystats.py` |
| `NRGF [root]`, `NRGS [root] [from] [to]`, `CLOP`, `SWPP`, `CMBQ`, `NRG`, `OIL` | | `commcurve.py` (`/api/comm/energy`) |
| `ENRG [PETROLEO\|GAS\|ELETRICIDADE] [words]` | | `newsthemes.py` |
| `ELXN [BRASIL\|SPARK\|EUA\|ISO\|VOL\|FLOWS\|ICE\|PARADAS\|LCOE]` | `SPRK`, `UOUT`, `LCOE`, `ISO`, `VOLT`, `FLSW`, `ICE` | `powermarket.py`, `powerflows.py` |
| `CARX [PRECO\|MERCADOS\|VOLUNTARIO\|PAISES\|CDM]` | `ENVR`, `CDM` | `carbonmarket.py` |
| `OPEC` | `OPCA` | `opecmarket.py` |
| `BIOM` | | `biofuels.py` |
| `STORM [EVENTOS\|ATIVOS]`, `[ticker] GCAS [USINAS\|INDUSTRIA] [ISO3\|ALL]` | `STRM` | `stormwatch.py` |
| `EMIS`, `EMNA`, `EMIT` / `<ticker> ESG` / `PVMO` / `NEFW` | | `emissions.py` ([emissions.md](emissions.md)), `esg.py` ([esg.md](esg.md)), `solarpv.py` ([solarpv.md](solarpv.md)), `bnef.py` |
| `UNTC [value] [unit]` | | none (`functions/untc-core.ts`) |

Fetchers and parsers: `sources/energyfeeds.py` and `sources/energymkts.py` (kv keys `nrg:…`); series arithmetic: `energymath.py`.

## Routes

All GET, all public data. Every answer carries `source`, `url`, `ingested_at`, `stale`, `fixture` and, where a part
can fail on its own, `errors`.

| Route | Parameters | Main fields |
| --- | --- | --- |
| `/api/nrgp/spot` | | `rows[]`: id, group, unit, last, date, d/w/m/ytd/y and `_pct`, spark |
| `/api/nrgp/history` | `ids` (comma list), `from` | `series[]`: id, unit, points |
| `/api/nrgp/cracks` | | `rows[]`: id, legs, last, changes, avg, points |
| `/api/nrgp/spreads` | | `rows[]`: id, unit, basis (spot or futures), last, changes, avg, points |
| `/api/nrgp/global` | | `rows[]`: monthly coal, oil, gas and LNG benchmarks |
| `/api/nrgp/brazil` | | `rows[]` (fuel, Brazil average, cheapest and dearest state), `week`, `parity[]` |
| `/api/nrgp/grades` | | `rows[]`: grade, freq (D or M), date, last, brent, diff, chg, api_gravity, sulphur, source, points |
| `/api/nrgp/hubs` | | `regions[]` (gas, power, spark, basis to Henry, history), `world[]` (Henry spot, British SAP, TTF, JKM, NYMEX), `close` |
| `/api/nrgp/btu` | | `rows[]`: fuel, group, price, unit, heat (MMBtu per unit), usd_mmbtu, date, source |
| `/api/nrgp/coal` | | `basins[]` (weekly, US$/short ton and per MMBtu), `api2` (front settlement), `monthly[]` |
| `/api/nrgp/relval` | | `rows[]` (ratio, 1-year average, z-scores, 5-year percentile), `cot[]` (managed-money net, % of open interest) |
| `/api/doe/petroleum` | | `rows[]`: weekly series with chg_w, chg_y, avg5, min5, max5, vs_avg_pct, chg_w_avg5 |
| `/api/doe/series` | `id` | `rows[]`: [date, value, avg5, min5, max5] |
| `/api/doe/gas` | | `rows[]` (storage by region), `balance[]` (monthly) |
| `/api/doe/rigs` | | `rows[]`: total, oil, gas, onshore, offshore |
| `/api/doe/refining` | | `us` (utilisation with band, capacity, inputs), `br` (refineries, total, feed) |
| `/api/doe/calendar` | | `rows[]`: date, time, name, rule, tab, days |
| `/api/doe/outages` | `days` (7–365, default 90) | `rows[]` (refinery reports matched to the EIA list: date, refinery, kind, unit, unit capacity, description), `unmatched[]`, `refineries[]`, `headlines[]`, `capacity_year`; `incidents[]` (status, `offline_bpd`, return), `offline{}`, `turnarounds[]`, `turnaround_filings`, `turnaround_now_bpd` |
| `/api/doe/releases` | | `groups[]` (api, eia, rigs): `rows[]` with last (actual, consensus, previous, surprise), next, points |
| `/api/doe/lng` | | `months[]` [month, Bcf, cargoes], `countries[]`, `terminals[]` (12 months), `cargoes[]`, `last_month` |
| `/api/doe/burn` | | `rows[]`: STEO gas consumption by sector and exports, history and forecast, `forecast_from` |
| `/api/doe/world` | | `oil[]`, `gas[]` (by country, JODI, latest month of each), `balance[]` (STEO world liquids) |
| `/api/comm/energy` | | `rows[]`: curve per root (points, strips m1/m3/m6/m12 and calendar years, spot) |
| `/api/elxn/br` | `months` | `prices[]` (daily PLD by submarket), `system[]` (load, mix, reservoirs, CMO) |
| `/api/elxn/spark` | `hr` (5–15, default 7.0) | `br.rows[]` (plant, CVU, PLD, spread), `us[]`, `eu` |
| `/api/elxn/us` | | `rows[]`: hub peak price, changes, high, low, volume |
| `/api/elxn/outages` | | `nuclear` (NRC), `br` (ONS load interruptions) |
| `/api/elxn/lcoe` | | `world` (IRENA series), `aeo` (static headline values) |
| `/api/elxn/lcoecalc` | `wacc` (6), `life` (30), `gas`, `coal`, `co2`, `tech` with `capex`, `fom`, `vom`, `hr`, `cf` | `rows[]`: technology, inputs, LCOE and its parts (computed) |
| `/api/elxn/iso` | `op` (ALL, CAISO, MISO, ISONE, NYISO, PJM, EU, BR), `day` | `day`, `groups[]` (operator, unit, tz, `hubs[]`: 24 hours, average, on/off-peak, extremes) |
| `/api/elxn/vol` | | `rows[]`: vol30/90/250, percentile, largest move, rolling series (computed) |
| `/api/elxn/avail` | | ONS availability: `date`, `installed`, `unavailable`, `fuels[]`, `plants[]`, `days[]` |
| `/api/flsw/br`, `/us`, `/eu` | `c` (country, for `/eu`) | interchange by link; US balancing authorities; European partner flows ([powerflows.md](powerflows.md)) |
| `/api/carx/price` | | `last`, `points`, `years[]` |
| `/api/carx/countries` | | `rows[]`: CO2 Mt, changes, per capita, priced share |
| `/api/carx/cdm` | | registered, hosts, types, years, issuance, Brazil's projects |
| `/api/carx/markets` | | `rows[]` (every trading system: price local/US$/EUR, date, 12-month change, history), `proxies[]` (listed carbon funds) |
| `/api/carx/voluntary` | | `registry[]`, `scope[]`, `country[]`, `issued_by_year`, `retired_by_year`, `top[]`, `brazil[]`, `tokens[]` |
| `/api/opec` | | `totals[]`, `countries[]` (estimate, JODI, required, gap), `compare` (EIA and JODI by member and month, difference, share of required, member totals), `surveys[] {date, agency, title, url, domain, change_kbd, level_mbd}`, `quota`, `forecast_from` |
| `/api/biom` | | `weekly[]`, `us_monthly[]`, `br`, `parity[]` |
| `/api/biom/credits` | | `cbio` (price, volume, monthly volume-weighted price, retired, stock), `rins[]` (D4, D5, D6 front settlement) |
| `/api/storm` | | `storms[]`, `events[]`, `assets[]` (with `forecast[]`), `forecast[]`, `counts`, `nhc_ok` |
| `/api/gcas` | `layer` (power, industry), `country` (ISO3 or ALL), `fuel` | `summary`, `rows[]` (site, size, coordinates, `events[]`, `forecast[]`), `countries`, `types` |
| `/api/gcas/<ticker>` | | the same for one company's Climate TRACE assets and US facilities |

## Sources

| Source | What | Frequency |
| --- | --- | --- |
| EIA dnav `.xls` | spot prices, weekly petroleum report, gas storage, rigs, refinery utilisation | daily, weekly, monthly |
| EIA `NG.zip` | monthly gas balance | monthly |
| EIA wholesale electricity `.xlsx` | ICE peak prices by hub | every two weeks |
| EIA Monthly Energy Review 10.4a/b | US biodiesel and renewable diesel | monthly |
| EIA STEO 3d | crude production by country, history and forecast | monthly |
| JODI | production reported by countries | monthly |
| Yahoo Finance | TTF, JKM, NYMEX gas futures, EUR/USD | daily |
| World Bank Pink Sheet | coal, LNG, gas benchmarks | monthly |
| EIA Daily Prices page | spot crude and products, next-day gas, power and spark spread for ten US regions (history kept from first use) | daily |
| National Gas open data | British System Average Price, p/kWh | daily |
| EIA coal markets JSON | spot coal by US basin | weekly |
| Alberta Economic Dashboard | Western Canadian Select, WTI | monthly |
| B3 historical series | CBIO trades, retirements and stock (information use only) | daily |
| ICE public product pages | API2 coal and D4/D5/D6 RIN futures settlements (personal use) | daily |
| DOE Natural Gas Imports and Exports Monthly | every US LNG cargo | monthly, about three months late |
| TradingView economic calendar | API, EIA and Baker Hughes weekly figures with consensus (unofficial, personal use) | weekly |
| ECB Survey of Professional Forecasters | oil price assumed by each forecaster | quarterly |
| Dallas Fed Energy Survey | WTI and Henry Hub expected by producers | quarterly |
| CFTC | managed-money positions | weekly |
| ANP open data | pump prices, refinery runs, ethanol and biodiesel | weekly, monthly |
| CCEE, ONS | hourly PLD; load, generation, reservoirs, CMO, CVU, interruptions | daily, weekly |
| NRC | US reactor power status | daily |
| US Coast Guard National Response Center `FOIAFiles/CYyy.xlsx` | every release, fire and upset reported by telephone (REFO keeps refinery reports) | weekly |
| EIA Refinery Capacity Report `refcapYY.xlsx` | capacity of each US refinery by unit | yearly |
| energy-charts | German day-ahead price | daily |
| EEX | EU allowance primary auctions (from 2020) | auction days |
| Our World in Data | CO2 by country, carbon pricing coverage, IRENA LCOE | yearly |
| UNFCCC CDM | projects and issuance | irregular |
| NHC, NASA EONET | cyclones and open natural events | minutes, hours |
| NHC ArcGIS map service | forecast positions of active cyclones | per advisory |
| WRI Global Power Plant Database | plants of 300 MW or more (2021 release, CC BY 4.0) | static |
| CAISO, MISO, ISO-NE, NYISO files; PJM Data Miner (key) | day-ahead price by hub and hour | daily |
| ONS open data | plant availability by hour, subsystem interchange | daily |
| EIA-930 | demand, generation, interchange of US balancing authorities | daily (half-year files) |
| NREL Annual Technology Baseline 2025 | generation costs (values copied into `powermarket.TECHS`) | yearly |
| ICAP Allowance Price Explorer | prices of emissions trading systems | every few months |
| UC Berkeley Voluntary Registry Offsets Database | Verra, Gold Standard, ACR, CAR projects and credits | a few times a year |
| CoinGecko | tokenised carbon credits (BCT, NCT) | daily |

## Computations

* **Cracks** (US$/bbl of crude, product US$/gal × 42): 3-2-1 = (2·gasoline + distillate − 3·crude) / 3;
  2-1-1 = (gasoline + distillate − 2·crude) / 2. Gross: no yields, fuel or freight.
* **Band**: the same week (±4 days) of the five previous years: average, minimum, maximum.
* **Surprise** = actual − consensus of the release. **Basis** = region's gas − Henry Hub the same day.
* **Per MMBtu** = price ÷ heat content (approximate higher heating values, `energyprices.HEAT`).
* **Arbitrage** (`functions/energycalc.ts`): LNG delivered cost = Henry × (1 + fuel %) + liquefaction + freight +
  regasification; liquids margin = price difference − transport. Every cost is an assumption the reader edits.
* **Strips**: simple mean of the listed contract months; a window with an unlisted month names it. 3-2-1 crack swap
  only when the three strips cover the same months.
* **Spark spreads**: Brazil = PLD − CVU of each gas plant; US = hub peak price − heat rate × Henry Hub; Germany =
  day-ahead − TTF/0.50 − (0.202/0.50)·EUA.
* **OPEC gap** = EIA estimate − required production. The estimate is usually an earlier month than the requirement;
  both months are in the row.
* **OPEC sources side by side** (`opecmarket.compare`): last six months before the STEO forecast; members and partners
  with a required production. Difference = EIA − JODI in the newest month with both; "/ required" = newest figure ÷
  required production of the announced month (not OPEC's conformity, which is measured against cut baselines). The
  member total is shown only for months every member has.
* **OPEC press surveys** (`opecmarket.survey_rows`): GDELT headlines of three months that speak of OPEC output and name a
  survey agency (Reuters, Platts, Argus, Bloomberg, Energy Intelligence, "secondary sources") or state a barrels-a-day
  figure; change or level is read from the title (approximate).
* **REFO incidents** (`sources/refinery_events.py`): an NRC report is kept when its object is a refinery, the text says
  "refinery" or the company is a refining one (food, sugar and metal refineries are left out); a later "update to report
  N" replaces N. Unit (FCC, coker, crude, …, flare) and kind (fire, shutdown, upset, maintenance, release) are read from
  the text. The EIA refinery is the one in the same state whose town or company words match; when none or more than one
  fits, the report is listed as unmatched. Unit capacity is the EIA nameplate (calendar day, else stream day).
* **REFO offline volume** (`refinery_events.incidents`): reports of one refinery and unit within 7 days are one
  incident. After a fire or shutdown the whole unit is taken as out, so the figure is the EIA nameplate: an estimated
  upper bound, not a measured volume (upsets count nothing). Return: a later NRC report of the unit starting up, or a
  headline naming the town that says it restarted; a headline with an expected date or length marks it "expected".
  With none of these it counts as offline for 21 days and is "unknown" after that. Lost volume = capacity × days out.
* **REFO planned turnarounds** (`refinery_events.planned`): SEC full-text search for 8-K releases of VLO, MPC, PSX,
  PBF, DINO, DK, CVI and PARR in the last 150 days (two filings per company at most); sentences with "turnaround" or
  "planned maintenance" that carry a timing and name one of the filer's refineries or a unit. Timing, status (planned,
  moved, completed) and length are read from the wording; capacity is the EIA nameplate of the units named. Needs the
  user's SEC contact; without it the rest of REFO still works. Only companies that write about turnarounds in their
  releases appear.
* **UNTC**: volume, mass and energy meet through typical densities and IPCC 2006 net calorific values; crude density
  from API gravity, 141.5 / (API + 131.5) × 0.999016.
* **STORM / GCAS**: great-circle distance from each asset to the last reported position of an event (radius by kind)
  and to each forecast position of a cyclone (300 km; the forecast cone is not used).
* **Volatility**: sample standard deviation of daily log returns × √252 (√365 where a price is published daily);
  returns with a price at or below zero are skipped.
* **LCOE**: (capex·CRF + fixed O&M) / (CF·8.76) + variable O&M + heat rate·(fuel price + emission factor·carbon
  price); CRF = r(1+r)ⁿ / ((1+r)ⁿ − 1). Constant 2023 US$, no tax credits.

## Limits

* Static tables, to be updated by hand: OPEC required production (`opecmarket.QUOTA`, published 2026-11-01), gas
  plants for the Brazilian spark spread (`powermarket.GAS_PLANTS`, reviewed 2026-12-12), EIA AEO2025 LCOE headline
  values, energy assets (`stormwatch.ASSETS`), unit and product factors (`untc-core.ts`).
* Not available free and redistributable: inter-dealer broker quotes, agency crude and LNG assessments (Platts, Argus),
  freight indices, live tanker positions, metered refinery offline volume per unit (IIR, Genscape, Wood Mackenzie;
  REFO estimates it instead; the Texas TCEQ event database fails the TLS handshake and Louisiana DEQ answers 403),
  planned power-unit outage calendars, voluntary carbon prices by project, agency ESG
  ratings, OPEC's own secondary-source average (opec.org, the monthly report and IEA answer 403 to automated clients;
  Nigeria's regulator serves its data through a path its robots.txt disallows), hourly plant gas burn.
* ERCOT (refuses requests from outside the US; its API needs registration) and SPP publish nothing reachable here.
  The NYISO parser follows the documented file and was not checked live (the host did not resolve). PJM needs
  `PJM_API_KEY`.
* TTF and JKM are futures; EUA is the primary auction price; PLD is set a day ahead.
