# CAPS — capability catalogue, availability resolver, intent retriever

PBB-02 / PBB-03 / PBB-04, with the PBB-18 temporality tags. Code: `sidecar/src/personalbb_worker/capabilities.py`.
Tests: `sidecar/tests/test_capabilities.py`. Stdlib only, no embeddings, no network.

The module **adds no route registration and no privacy rule of its own**. It reads the registries that already exist:

| Registry | Used for |
|---|---|
| `app.ROUTES_GET` + `apidoc.describe` | every GET route, its template, parameters and summary (auto-discovery) |
| `ai_exposure.route_class` / `PUBLIC_WHEN` / `SIDE_EFFECT_WHEN` | `privacy_class`, `public_when`, `side_effect_queries`, read **at call time** |
| `contracts.CONTRACTS` | `contract_tag`, `contract_version` |
| `connectors.CONNECTORS` + `secrets.lookup` | which connector needs a key; only the key's *presence* is checked, never its value |
| `sources_inventory.INVENTORY` | delay kind of each source (`delayed_data`) |
| `packs.available` | `missing_pack` |
| `net.STATS`, `connectors.disabled()` | `source_down` (circuit open, ≥ `BREAKER_THRESHOLD` failures in a row, switched off in SOURCES) |
| `fields.catalogue()` | FLDS field names and definitions as extra retrieval text |

## 1. Catalogue (PBB-02)

`catalogue()` returns one record per capability: the hand-written `ENRICHED` entries first (company analysis,
start of day, thesis & portfolio, quant & temporal), then **one `auto_discovered` record for every other GET route**,
so the whole API is listed and its coverage declared. `GET /api/capabilities` serves it (filters `flow`, `q`,
`coverage`) together with the freshness report.

Every record has these fields:

| Field | Meaning |
|---|---|
| `id` | stable slug: `cap.<flow>.<name>` (enriched), `cap.auto.<path>` (auto-discovered) |
| `route_pattern`, `route_template`, `command`, `aliases` | exact `ROUTES_GET` pattern, readable template, terminal mnemonic (`None` when auto-discovered) |
| `contract_tag`, `contract_version` | from `contracts.CONTRACTS`, else `None` |
| `coverage_status` | `enriched` \| `auto_discovered` |
| `problem`, `limitations` | `{pt, en}` |
| `inputs` | `[{name, required, type, description: {pt, en}}]` |
| `markets` | `BR`, `US`, `GLOBAL`, `CRYPTO` |
| `frequency`, `units`, `return_basis` | `D`, `intraday`, `Q/A`, `event`, `on_demand`…; units; `total_return` \| `price_only` \| `twr` \| `mwr` \| `n/a` |
| `temporality`, `temporality_modes` | see §2; modes give the class a parameter switches to (DCF `asof`, BENCH `mode`) |
| `outputs`, `examples`, `keywords` | key output fields; commands / API calls; plain PT + EN words and concepts |
| `dependencies` | `{connectors, packs, sources}` (ids of `connectors.CONNECTORS`, `packs.json`, `sources_inventory`) |
| `privacy_class`, `public_when`, `side_effect_queries` | from `ai_exposure`, never hardcoded |
| `requires` | resolver hints: keys, paid plans, history limits, packs, intraday support, primary connectors |
| `alternatives` | `[{to, when: [states], difference: {pt, en}}]` |

`check_catalogue_freshness() -> list[str]` (empty = current; a test asserts it) checks every enriched entry: the
route still exists in `app.ROUTES_GET`; the privacy class it was written for (`declared_privacy`) still equals
`ai_exposure.route_class`; its contract (`declared_contract`) still equals `contracts.CONTRACTS`; connector, source
and pack ids exist; vocabularies are valid; every alternative points to an enriched capability and has a pt/en
`difference`. The `declared_*` values are only used to detect drift: the served `privacy_class` and contract are
always the live ones.

**When you add a route**, it shows as `auto_discovered` with no change here. To enrich it, add a `_cap(...)` entry
and run `test_capabilities`.

## 2. Temporality classes (PBB-18)

| Class | Meaning | Examples |
|---|---|---|
| `point_in_time` | only what was known on the date asked | DCF with `asof` (`cap.company.dcf_asof`), VINT, SURP |
| `current_snapshot` | today's view of the latest data | DESC, FIN, COMP, DCF without `asof`, quotes |
| `in_sample_descriptive` | model fitted on the whole sample: describes, does not forecast | REGM, RMAP, FACT, REG, SDIAG, RISK, PERF stats |
| `out_of_sample_test` | evaluated on data the estimate did not see | RBT (IS × OOS split, walk-forward), BTST, BENCH |
| `approximate_reconstructed` | rebuilt with stated simplifications | ATTR (today's Ibovespa carried back, no cash/flows) |

Auto-discovered records carry `temporality: null` (not declared).

## 3. Availability (PBB-03)

`resolve_availability(cap_ids=None, *, allow_portfolio=None, market=None, horizon_days=None, need_intraday=False,
check_local=True)` → `{can_run, partial, blocked, alternatives, allow_portfolio, rules, …}`. Each item has `status`
(its most severe reason) and `issues: [{reason, severity: block|partial|note, detail: {pt, en}, connector?, pack?,
unlocks?}]`.

| State | When | Severity |
|---|---|---|
| `available` | nothing blocking or partial | — |
| `missing_key` | a connector key is absent; names the connector and the part it unlocks | block if essential for the market asked |
| `missing_permission` | `personal` route without `allow_portfolio`, or a `never` / unclassified route | partial when `PUBLIC_WHEN` leaves a public variant |
| `provider_plan` | the feature needs a paid plan (brapi Pro, the user's FactSet licence); the plan cannot be verified locally | partial |
| `source_down` | circuit open, repeated failures or connector switched off | block for a primary connector (per market) |
| `delayed_data` | a source is delayed / end-of-day / scheduled (`sources_inventory`) or the capability notes a lag | note; partial with `need_intraday` |
| `short_history` | `horizon_days` > what is available (brapi keyless ~3 months on B3, local DI curve ~1 year) | partial |
| `missing_pack` | an optional pack is not installed (`analysis` for REG; SDIAG extras) | block if essential |
| `unsupported` | unknown id, market not covered, intraday asked of a daily function | block |

**Permission boundary.** `allow_portfolio=None` reads `ai.settings()["allow_portfolio"]`; an explicit value can
only narrow it (`True` with the setting off stays off), and a failing settings read counts as off. The HTTP routes
never take it from the request.

**Alternatives** are offered only when they are not themselves blocked, are judged *without* the intraday
requirement, and always carry `difference: {pt, en}` — e.g. PTAX is the BCB closing fixing, not an intraday price;
an ETF is a proxy, not the original index; a daily close is not today's move. Every answer carries
`rules.missing_is_not_zero`: missing data is null, never 0.

## 4. Intent retrieval (PBB-04)

`retrieve(query, *, allow_portfolio=None, limit=8, expand=False, check_local=True, market=None)` →
`{selected, unavailable, can_expand, total_matches, concepts, …}`.

- Text is accent-folded and case-folded; PT/EN stop-words dropped; simple plural folding (`teses` → `tese`).
- Each capability is indexed with weights: command/aliases 4, keywords 3, problem 1.5, outputs 1, FLDS fields 0.75,
  examples 0.5; a keyword phrase found verbatim in the query adds 4 (`fluxo de caixa descontado`).
- Synonym expansion (×0.6, only where the synonym names the function): `dólar` → fx/ptax/usd/câmbio; `juros` →
  curve/wirp/swap/macro/di1/selic; `exportadoras` → screen/comp/fin/fx/commodities; `resultados` → ern/em/ee/fin/clio;
  `risco` → risk/vol/garch/beta/var; `tese` → thesis/argos/deci/invalidação; and the EN equivalents.
- Possessives (`meu`, `minhas`, `my`) give personal capabilities a small boost; auto-discovered records score ×0.5.
- Selection is greedy by concept: for each concept, in query order, the runnable capability that answers *that*
  concept best; then the rest by total score, up to `limit` (`expand=True`: 3 × limit).
- `unavailable` lists the relevant capabilities that cannot run now, with their issues and alternatives — so ASK can
  say why instead of silently dropping them.

## 5. HTTP routes

| Route | Class (`EXPOSURE`) | What |
|---|---|---|
| `GET /api/capabilities` | public | catalogue + freshness; `flow`, `q`, `coverage` |
| `GET /api/capabilities/retrieve` | public | intent matches for `q` (`limit`, `expand`); runs with `allow_portfolio=False` and `check_local=False`: no key, plan, pack or source state, never personal data |
| `GET /api/capabilities/check` | never | live availability for the UI (`ids`, `market`, `horizon_days`, `intraday`); reads keys (presence only) and the ASK setting |

Wiring (lead integrator): append `"capabilities"` to `app.ROUTE_MODULES` and copy `capabilities.EXPOSURE` into
`ai_exposure.ROUTES["capabilities"]`; `test_capabilities` then also checks that the two agree.

## Descoberta brapi v2

ASK associa os comandos TKRS, BFLD, SEGM, OWNN, FDMT, LOOK, FCOMP, CROWD, ICOMP, FSCR, FUTOPT e BRMFX às rotas regidas por EXPOSURE. O índice consulta termos em portuguàs e inglàs e inclui os filtros de NEWS, ERN, INS, EQS, TD, DEB e FIIS. As consultas com escopo de carteira seguem a opção de privacidade do ASK.
