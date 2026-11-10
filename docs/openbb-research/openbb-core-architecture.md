# OpenBB ODP: core architecture notes (for PersonalBB)

Source read (read-only): `C:\Users\hypir\Desktop\TerminalSources\OpenBB-ODP\openbb_platform\...` (abbrev. `OBB/`).
Licence: Apache-2.0 (root `LICENSE`, `core/pyproject.toml`), so patterns are reusable with attribution.
Caveat: I was told not to touch `C:\Users\hypir\PersonalBB`, so every "how PersonalBB could adopt it" line is based on the brief
(stdlib-only worker, `connectors.py`, `sources/*.py`, `ROUTE_MODULES` in `app.py`, TS functions auto-registered), not on its code.
This ODP copy ships only 17 providers (bls, cboe, cftc, deribit, ecb, eia, famafrench, federal_reserve, finra, fred, government_us, imf, jodi, nasdaq, oecd, sec, tmx):
no yfinance/fmp/polygon and nothing for Brazil, so the value is in the architecture, not the data coverage.

Hard dependency fact: `openbb-core` requires pydantic>=2.12, fastapi, aiohttp, uvicorn, requests, python-dotenv, uuid7, pyjwt, importlib-metadata
(`core/pyproject.toml` 8-22); pandas is an optional extra, and the whole design leans on pydantic. None of it can be copied into a stdlib-only worker;
the *ideas* can.

---------------------------------------------------------------------------------------------------

## 1. Provider / Fetcher pattern

**Files:** `core/openbb_core/provider/abstract/{query_params,data,fetcher,provider,annotated_result}.py`, `provider/{registry,registry_map,query_executor}.py`,
`provider/standard_models/*.py` (181 files), `provider/utils/descriptions.py`.

* **Standard model = one file per dataset** in `standard_models/` (e.g. `equity_historical.py`): a `XxxQueryParams(QueryParams)` + `XxxData(Data)`.
  Common descriptions live in `utils/descriptions.py` (`QUERY_DESCRIPTIONS`, `DATA_DESCRIPTIONS`) so "open/high/low/close/volume" read the same everywhere.
* **Provider model = subclass of the standard model, in the provider package.** E.g. `providers/cboe/openbb_cboe/models/equity_historical.py`:
  `CboeEquityHistoricalQueryParams(EquityHistoricalQueryParams)` adds `interval`, `use_cache`; `CboeEquityHistoricalData(EquityHistoricalData)` adds `calls_volume`...
  **Standard vs extra fields are decided purely by which folder the defining class lives in**: `RegistryMap._extract_info` walks the MRO and compares
  `getfile(child).parent == STANDARD_MODELS_FOLDER` (`registry_map.py` ~180-215). No decorator or flag. Neat, but magic.
* **Fetcher = 3-stage TET pipeline** (`fetcher.py` 35-107):
  ```python
  class CboeEquityHistoricalFetcher(Fetcher[CboeEquityHistoricalQueryParams, list[CboeEquityHistoricalData]]):
      @staticmethod
      def transform_query(params: dict) -> QueryParams: ...          # validate + defaults (e.g. start_date="1950-01-01", multi-symbol -> 720d)
      @staticmethod
      async def aextract_data(query, credentials, **kw) -> Any: ...  # ONLY network I/O; returns raw (list[dict])
      @staticmethod
      def transform_data(query, data, **kw) -> list[Data]: ...       # raw -> typed rows; raise EmptyDataError if empty
  ```
  `fetch_data` = `transform_query -> maybe_coroutine(extract_data) -> transform_data`. `__init_subclass__` forces either `extract_data` or `aextract_data`
  (async wins). Return type generics drive everything: `query_params_type`, `return_type`, `data_type` are read from `__orig_bases__` (`fetcher.py` 114-130).
  `require_credentials = True` class flag (lets a keyless fetcher inside a keyed provider skip the credential check). `AnnotatedResult[T]` lets a fetcher return
  `(result, metadata)`; metadata lands in `OBBject.extra["results_metadata"]`. Streaming fetchers add `stream_data`.
* **`Fetcher.test(params, credentials)` is a built-in conformance harness** (`fetcher.py` 168-305): asserts query type, that `extract_data` returned
  *untransformed* raw rows, that every standard field is present after transform, and that rows are instances of the declared Data type. Providers call it
  from one-line unit tests (`providers/cboe/tests/test_cboe_fetchers.py`: `fetcher.test(params, credentials)`).
* **Aliases (two directions):**
  * `Data.__alias_dict__ = {"volume": "stock_volume"}` maps *standard name -> provider raw key*; the `_use_alias` `model_validator(mode="before")` renames raw keys to
    standard names **before** validation so errors reference standard fields (`abstract/data.py` 88-96). Data also has an `AliasGenerator` (validation camelCase, serialization snake_case).
  * `QueryParams.__alias_dict__` is applied only in `model_dump()`: standard name -> the provider's wire param name (`abstract/query_params.py` 63-70). So the fetcher does
    `query.model_dump()` and gets provider-ready param names.
* **Extra fields:** `ConfigDict(extra="allow", populate_by_name=True)` on both bases - unknown provider fields are kept, not dropped.
* **FieldInfo metadata via `__json_schema_extra__`** on the QueryParams class (per-provider, per-field):
  ```python
  __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True, "x-widget_config": {...}}, "interval": {"choices": ["1m","1d"]}}
  ```
  `RegistryMap._update_json_schema_extra` merges these under the provider key (`registry_map.py` ~110-135) so the merged field says "multiple items allowed for provider(s): cboe".
  `ProviderInterface._create_field` also auto-derives `choices` from a `Literal[...]` annotation (`provider_interface.py` 293-311).
  Units live on Data fields: `json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100}` (`standard_models/ameribor.py` 38): value is stored as a
  decimal fraction, metadata tells the UI to show x100 as percent.
* **Credentials:** `Provider(name="fred", credentials=["api_key"], website=..., instructions="...", deprecated_credentials={"API_FRED_KEY":"fred_api_key"})`
  (`abstract/provider.py`). Names are auto-namespaced `f"{name}_{c}"` -> `fred_api_key`. `QueryExecutor.filter_credentials` (`query_executor.py` 36-60) raises
  `Missing credential 'fred_api_key'. Check <website> to get it.` and passes **only that provider's** credentials into the fetcher (secrets never leak across providers).
* **Provider object = entry-point payload:** `fetcher_dict = {"EquityHistorical": CboeEquityHistoricalFetcher, ...}`; the key is the standard model name.
  Trick in `cboe/__init__.py`/`fred/__init__.py`: `_key("EquityHistorical", "CboeEquityHistorical", EQUITY_INSTALLED)` uses the standard key if the owning router
  extension is installed, else a provider-prefixed key, so the provider still works standalone.
* **How N providers map onto ONE endpoint:** `RegistryMap._get_maps` builds `{model: {"openbb": {QueryParams, Data fields (standard)}, "<provider>": {extra fields}}}`.
  `ProviderInterface` (`provider_interface.py`, singleton) turns that into: a `Literal["fmp","intrinio",...]` `provider` dataclass per model, a *standard params*
  dataclass (shared), an *extra params* dataclass (each extra field tagged `title="provider_a,provider_b"` = which providers accept it), and a merged return schema
  whose results are a pydantic discriminated union `Annotated[Union[Annotated[YFData, Tag("yf")], ...], Discriminator(get_provider)]`.
  Extra params passed for the wrong provider are **dropped with an `OpenBBWarning`** (`app/query.py` 40-62: "Parameter 'x' is not supported by fmp. Available for: ..."),
  not an error. Merged descriptions get ` (provider: fmp,yf)` suffixes (`_merge_fields`, SequenceMatcher > 0.8).
* **User picks `provider=`**: REST `?provider=fmp` (validated by the Literal); Python `obb.equity.price.historical("AAPL", provider="fmp")`. If omitted, generated code calls
  `Container._get_provider(choice, "equity.price.historical", available)` (`app/static/container.py` 94-122): uses `user_settings.defaults.commands["equity.price.historical"]["provider"]`
  as a **priority list**, picks the first provider whose credentials are all populated, else raises `Provider fallback failed. * 'fmp' -> missing credentials * 'x' -> not installed`.
  Per-command default params are also applied from `defaults.commands` (`Container._run` 35-62).
* **Input normalisation on the way in** (`app/static/utils/filters.py`): list -> comma string; if the provider's `multiple_items_allowed` is false, `check_single_item` errors;
  if `choices` declared, each comma item is checked and rejected with "Must be one of: [...]".

## 2. Router / command layer and the "one definition, many surfaces" trick

**Files:** `app/router.py`, `app/command_runner.py`, `app/query.py`, `app/extension_loader.py`, `app/static/package_builder/*`, `api/router/commands.py`, `openbb/__init__.py`.

* A command is ~6 lines (`extensions/equity/openbb_equity/price/price_router.py`):
  ```python
  @router.command(model="EquityHistorical", examples=[APIEx(parameters={"symbol":"AAPL","provider":"fmp"})])
  async def historical(cc: CommandContext, provider_choices: ProviderChoices, standard_params: StandardParams, extra_params: ExtraParams) -> OBBject:
      """Get historical price data ..."""
      return await OBBject.from_query(Query(**locals()))
  ```
  The three placeholder dataclass types are **swapped at import time** by `SignatureInspector.complete` (`router.py` 243-320) for the dataclasses generated for that `model`
  (injected via FastAPI `Depends()`), and the return annotation is replaced by the discriminated-union `OBBject_EquityHistorical`. `validate_signature` raises if a
  model-bound command lacks the 4 expected params; a model name absent from the interface silently skips the route (warning only in DEBUG).
* **Surfaces from the same definitions:**
  1. REST/OpenAPI: `rest_api.py` mounts `api/router/commands.py`, which rebuilds each route signature and wraps it with `CommandRunner` (also `/coverage`, `/system`, `/user`).
  2. Typed Python `obb.equity.price.historical(...)`: **code generation**. `PackageBuilder.build()` (`package_builder/builder.py`) writes `openbb/package/*.py` with real signatures,
     docstrings (`docstring_generator.py`, 1276 lines) and bodies of the form `self._run("/equity/price/historical", **filter_inputs(provider_choices={"provider": self._get_provider(provider, ...)}, standard_params={...}, extra_params=kwargs, info={...}))`.
     Run by `openbb-build` or automatically on `import openbb` when `auto_build()` sees a diff between installed entry points and `assets/reference.json -> info.extensions` (`name@version` strings).
     Concurrency-safe (file lock + SIGTERM cleanup). Generated files are git-ignored; a pre-commit hook `check-generated-files` blocks committing them.
  3. `assets/reference.json` = machine-readable catalogue (paths, params with provider-specific choices/units, return fields, examples, routers) used for docs, Coverage and the MCP server.
  4. MCP server (`extensions/mcp_server`): wraps the FastAPI app; has `--tool-discovery` which hides the whole catalogue behind `available_categories / available_tools / search_tools / call_tool`
     to avoid token bloat; per-route `mcp_config` in `@router.command(mcp_config=...)` (`router.py` 107).
  5. Workspace/widget metadata: `widget_config=` on commands and `x-widget_config` on fields (`router.py` 104, `provider_interface.py` 277) so a UI can render dropdowns etc.
* **`CommandRunner` / `StaticCommandRunner`** (`command_runner.py`): `ParametersBuilder.build` merges args/kwargs by signature, injects `cc: CommandContext` (user+system settings) only if the function asks for it, then
  validates by dynamically creating a pydantic model from the signature (coerces types, `_warn_kwargs` warns "Parameter 'x' not found"). Execution happens inside `warnings.catch_warnings(record=True)`:
  **every Python warning raised anywhere in provider code is captured into `OBBject.warnings`** (`cast_warning`) and optionally re-shown (`preferences.show_warnings`). Then `Metadata(arguments, duration(ns), route, timestamp)`
  is attached at `obbject.extra["metadata"]` (arguments are shrunk: DataFrames -> `{type, columns}`, strings cut to 80 chars; `metadata.py` 36-147). Finally `on_command_output` OBBject extensions run.
* **Discovery via entry points** (`extension_loader.py`): three groups `openbb_core_extension` (a `Router`/`APIRouter`/`FastAPI`), `openbb_provider_extension` (a `Provider`),
  `openbb_obbject_extension` (an `Extension`). Singleton, sorted entry points, `lru_cache`d loaders; a failing extension becomes an `OpenBBWarning` (hard `LoadingError` only when `OPENBB_DEBUG_MODE`).
  Provider `pyproject.toml` has just: `[project.entry-points."openbb_provider_extension"] fred = "openbb_fred:fred_provider"` and `...openbb_core_extension fred = "openbb_fred.fred_router:router"`.
* **Route versioning/deprecation:** `@router.command(deprecated=True, deprecation=OpenBBDeprecationWarning("msg", since=(4,1), expected_removal=(5,0)))` (`router.py` 176-181, `app/deprecation.py`):
  builds "Deprecated in V4.1 to be removed in V5.0" text, stuffed into the OpenAPI summary; the generated Python method emits `warn(..., DeprecationWarning)`.
  Credential renames are handled by `Provider(deprecated_credentials={"API_FRED_KEY": "fred_api_key"})`; `Defaults` accepts the old `routes` key with a warning (`model/defaults.py`).
* **Coverage introspection:** `CommandMap.provider_coverage / command_coverage / commands_model` + `/coverage/*` REST endpoints and `obb.coverage.providers` (`router.py` 400-530, `app/static/coverage.py`).
* **Settings cascade for the API/CLI:** `app/config/loader.py` layers defaults < JSON files < `[tool.openbb]` in pyproject < `~/.openbb_platform/openbb.toml` < project `openbb.toml` < `$OPENBB_CONFIG` < `.env` < real env vars.

## 3. OBBject (`app/model/obbject.py`)

* Pydantic generic container: `results: T | None`, `provider: str`, `warnings: list[{category,message}]`, `chart: Chart`, `extra: dict` (metadata, results_metadata), `id` (uuid7); private `_route`, `_standard_params`, `_extra_params`.
* Converters: `to_dataframe(index="date", sort_by, ascending)` (handles ~10 result shapes, drops all-NaN columns, sorts columns unless the shape is already ordered), `to_df`, `to_polars`, `to_numpy`, `to_dict(orient)`,
  `to_llm()`. **`to_llm()` is only `to_dataframe(index=None).to_json(orient="records", date_format="iso", date_unit="s")`** (`obbject.py` 332-348): flat JSON records, no summarisation, no truncation, no units/provenance.
  `preferences.output_type` (`OBBject|dataframe|polars|numpy|dict|llm`, `model/preferences.py`) makes the Python package return that type directly (`container.py` 56-69).
* OBBject accessors (`model/extension.py`): `Extension(name="charting", on_command_output=..., command_output_paths=[...], immutable=True, results_only=False)`; `obbject_accessor` registers a pandas-style `CachedAccessor` on `OBBject`
  (`obb.equity.price.historical(...).charting.show()`); `on_command_output` extensions auto-run on matching routes (`_trigger_command_output_callbacks`, `command_runner.py` 531-631), working on a clone when `immutable`.
  **Safety gate:** the extension constructor refuses to load unless `system_settings.allow_on_command_output` (and `allow_mutable_extensions` for mutators) are true (env `OPENBB_ALLOW_ON_COMMAND_OUTPUT`), because they run arbitrary code on every result.
* Charting is pluggable behind a Protocol (`app/charting/abstract.py`: `functions()` and `show(render=False)`), resolved by `ChartingManager` from `system_settings.charting_extension`, so interfaces never import `openbb_charting` by name.
  Charts are produced only when `chart=True`; chart failure is downgraded to a warning (`_chart` in `command_runner.py` 259-299).

## 4. Credentials, settings, caching, errors, logging

* **Files:** `~/.openbb_platform/user_settings.json` (credentials / preferences / defaults.commands) and `system_settings.json` (`app/constants.py`). `Credentials` pydantic model is built dynamically from
  provider + obbject-extension credential names (`model/credentials.py` `CredentialsLoader`): `Optional[SecretStr]`, alias = UPPERCASE name; env vars `FRED_API_KEY` (any `*API_KEY`) override the file; `.show()` unmasks.
  **Credentials are plaintext in the JSON** (no OS keychain, no encryption). `SystemService.SYSTEM_SETTINGS_ALLOWED_FIELD_SET` whitelists which keys may be read from the system file (`service/system_service.py`).
  `UserService.write_to_file(..., exclude_defaults=True)` persists only user-changed values.
* **Preferences:** `request_timeout=60`, `show_warnings`, `metadata`, `output_type`, cache/data/export dirs, chart/table style (`model/preferences.py`). `request_timeout` overrides every `amake_request` timeout.
* **Caching:** *not* centralised. `provider/utils/lru.py::ttl_cache` (lru_cache + time-bucket key) is the only core helper. Providers do their own on-disk caching:
  Cboe = `aiohttp_client_cache.SQLiteBackend` with per-URL TTL map, **32 MB cap, swept once per process (delete expired, then oldest-first trim by overshoot ratio, then VACUUM)**, refcounted close (`cboe/utils/helpers.py` 21-300);
  SEC = `diskcache.FanoutCache`, 8 shards, LRU, 8 GB cap, size via `OPENBB_SEC_CACHE_SIZE_LIMIT` (`sec/utils/cache.py`). Every cached endpoint exposes a `use_cache: bool` query param, and tests set it to False.
* **Errors** (`provider/utils/errors.py`, `app/model/abstract/error.py`, `api/exception_handlers.py`): `OpenBBError(Exception)` -> HTTP 400; `EmptyDataError` -> **HTTP 204 (no body)**; `UnauthorizedError(provider_name=...)` -> **502** ("upstream rejected our key", distinct from our own 401);
  pydantic validation of query params -> 422 with `loc` rewritten to `("query", field)`; anything else -> 500 `Unexpected Error -> Class -> msg`. Python-side `@exception_handler` (`static/utils/decorators.py`) rewrites
  tracebacks to the last frame and prefixes `[Error] / [Empty] / [Unexpected Error] / [Data Model] ... [Arg] field -> input: ... -> msg`; `OPENBB_DEBUG_MODE` re-raises raw.
* **Logging/telemetry** (`app/logs/*`): file/stdout/stderr handlers with time-rolling files; each command logs one JSON line (`route`, `input` truncated to 300 chars per value, `error`, `provider`); startup log records
  credentials only as `"defined"/"undefined"`. `logging_suppress=True` by default (off unless enabled). I found no outbound telemetry/analytics in `openbb_core` (the grep hits were unrelated strings).
  HTTP layer redacts: `provider/utils/client.py::obfuscate` masks any query param/header matching `.*key.*|.*token.*|.*auth.*|(c$)` in the response's `request_info` so secrets don't show in exceptions/logs.
* **Env** (`env.py`): `Env` singleton, `OPENBB_DEBUG_MODE`, `OPENBB_AUTO_BUILD`, `OPENBB_ALLOW_*`, loads `~/.openbb_platform/.env`.

## 5. Testing, devtools, scaffolding, CI conformance

* **Unit tests per fetcher with recorded HTTP**: `@pytest.mark.record_http` + `fetcher.test(params, credentials)`; cassettes at `providers/<p>/tests/record/http/test_<p>_fetchers/*.yaml` (VCR format via `pytest-recorder`; devtools lists it).
  A per-provider `vcr_config` fixture filters `User-Agent` and **query-param secrets** (`("api_key","MOCK_API_KEY")`; `providers/tests/utils/credentials_schema.py` maps provider -> secret param + mock value).
  Provider `pyproject.toml [tool.pytest.ini_options]`: `--disable-socket --allow-hosts=127.0.0.1` (no accidental live network), `filterwarnings=["error"]`, markers `record_http`/`integration`, `coverage fail_under = 100`.
  Time is frozen with `time_machine.travel(...)` for date-dependent payloads (Cboe options fixture). Local JSON payload fixtures are used where cassettes are awkward (`tests/data/options_clx.json`).
* **Generators:** `providers/tests/utils/unit_tests_generator.py` creates a test per fetcher with deterministic params (`symbol=AAPL`, `start_date=2023-01-01`, `end_date=2023-06-06`...);
  `extensions/tests/utils/integration_tests_generator.py` + `integration_tests_api_generator.py` emit *API* (live REST on localhost:8000 via a uvicorn thread fixture) and *Python* integration tests parametrised per provider.
* **Conformance tests that fail CI** (the interesting part):
  * `providers/tests/test_provider_fetcher.py`: every provider has `tests/test_<provider>_fetchers.py` and every fetcher class name appears (`FooFetcher()`) in it.
  * `extensions/tests/test_integration_tests_{api,python}.py`: integration tests exist for **every route x every provider**, have all required params, no wrong/outdated params (`check_missing_*`, `check_wrong_*`, `check_outdated_*`).
  * `extensions/tests/test_routers.py`: every `model=` exists in the provider map, every model command has the 4-arg signature + `OBBject` return, **every command has examples** and at least one example uses all required params with valid names.
  * `core/tests/provider/standard_models/`: auto-parametrised across *all 181* standard models: `date_validate` accepts `"2024-01-15"` and `"2024-01-15T10:00"`; `to_upper` validators; descriptions come from the shared dictionaries.
  * `providers/tests/test_provider_field_dupes.py` (currently `skip`ped "need to fix duplicates first"): detects provider-specific fields that appear in >1 provider and should be promoted to the standard model.
  * `core/tests/provider/test_registry_map.py` etc. test the merging machinery with fake providers only (no installed extensions).
  * `.pre-commit-config.yaml`: ruff format/check, `ty` type-check, codespell, `detect-private-key`, `detect-secrets` (baseline), nbstripout, markdownlint, block generated files.
  * CI: one `test-unit-openbb-<provider>.yml` per package (build sdist+wheel -> lint -> test, path-filtered), `test-openbb-core.yml` runs a 3-OS x 5-Python matrix with `OPENBB_ALLOW_*` enabled; `noxfile.py` `-m "not integration"`.
* **devtools** (`extensions/devtools`) is *only a pyproject* that pins dev dependencies (ruff, ty, pytest-recorder, pytest-freezer, pytest-order, tox, codespell...). No code.
* **cookiecutter** (`cookiecutter/openbb_cookiecutter/template/`): `cookiecutter.json` -> generates a package with a provider (`models/equity_historical.py` subclassing the standard model + `models/example.py`), a router,
  router views (charts), an OBBject extension and its `on_command_output`, plus `tests/test_provider.py` (asserts `fetcher_dict == {"EquityHistorical": ..., "Example": ...}` and runs `Fetcher.test`).
  The scaffold's fake `aextract_data` returns hard-coded rows with provider-style short keys (`d,o,h,l,c,v`) mapped via `__alias_dict__`: a runnable example of the alias contract. `examples/` = notebooks.

## 6. Data-quality and request helpers worth noting

* `Data` validators normalise at the edge: `symbol.upper()`, `date_validate` parses `"2024-01-15"` -> `date` and anything with `:` -> `datetime` via `isoparse` (`standard_models/equity_historical.py` 35-61). Dates are real `date`/`datetime`, not strings, in the model.
* `Fetcher.test` asserts extract returns raw (untransformed) and transform returns typed rows with every standard field - catches the "provider returns half-formatted data" class of bug at unit-test time.
* `amake_requests` (`utils/helpers.py` 401-470): `asyncio.gather(..., return_exceptions=True)`; **partial-failure tolerant**: successes are returned; the first exception is raised only if *all* failed; `UnauthorizedError` or
  `raise_for_status` fail fast; `return_exceptions=True` surfaces them per URL. The multi-symbol Cboe historical request uses this to fan out one request per symbol.
* `check_item(item, allowed, threshold)` gives "did you mean 'X'?" via `SequenceMatcher` (`helpers.py` 36-60). Same SequenceMatcher idea merges field descriptions across providers.
* SEC `utils/ratelimit.py`: **pure-stdlib** process-wide limiter: `_reserve_slot()` under a `threading.Lock` using `time.monotonic()` (`_next_available += 1/rps`), env-tunable (`OPENBB_SEC_REQUESTS_PER_SECOND`, default 9 rps vs SEC's 10 rps cap), sync and async variants.
* `client.py`: custom `ClientSession` that sets default Accept/gzip headers and a rotating browser User-Agent (note: for SEC they require a real UA, and PersonalBB already handles that), obfuscates request info.
* Reference data shipped as JSON with update scripts that are stdlib-only (`exchange_data.json` = ISO 10383 MICs, 2272 rows, `_last_updated`/`_source` header; `country_data.json` = ISO 3166 + G7/G20/EU/OECD/BRICS groups; `update_*.py` regenerate them) - `Exchange`/`Country` str subclasses accept MIC/acronym/name and expose `.mic`, `.alpha_2`...
* `safe_fromtimestamp` works around Windows negative-timestamp failure; `filter_by_dates` generic date filter; `run_async` bridges sync/async via `anyio` portal.
* Units convention: store rates as fractions, annotate with `x-unit_measurement` / `x-frontend_multiply` (see 1). Unit-ful metadata is on field schema, not in the values.

## Honest weaknesses seen (so PersonalBB does not copy them)

* Plaintext credentials in JSON; `to_llm()` is naive; caching is per-provider and inconsistent (two different libs); the standard-vs-extra split relies on folder location magic; `_extract_info` / `_merge_fields` / generated signatures are
  very heavy (1.2-1.6k-line modules) and need pydantic + FastAPI introspection; pandas is needed for `Fetcher.test`; the `test_provider_field_dupes` guard is switched off; heavy 100%-coverage rule only works with a big team.

---------------------------------------------------------------------------------------------------

## Ideas -> PersonalBB adoption (effort S/M/L, risk)

Notation: "TET" = transform_query / extract / transform_data. The existing `connectors.py` + `sources/*.py` + route modules are assumed to already do something like TET implicitly.

1. **Standard-model registry: one canonical dataset schema per concept, providers map into it** (OBBject `standard_models/` + `fetcher_dict["EquityHistorical"]`).
   -> A `standard/` module with `@dataclass(frozen=True)` or `TypedDict` per dataset (`EquityHistorical`, `Quote`, `BrazilYieldCurve`, `CompanyFiling`...), each with a tiny `FIELDS = {name: Field(type, unit, description, required)}` table, and `sources/*.py` register
   `REGISTRY["EquityHistorical"]["brapi"] = fetcher`. Route modules ask the registry for "EquityHistorical" + `provider=`. Effort **M** (the schema tables, ~1 week for the 8-10 core datasets). Risk: low-medium; over-standardising Brazil-only data (CVM, B3, BCB SGS) into global models can lose fidelity: keep "extra" fields, as OBB does.

2. **TET contract with per-stage test harness** (`Fetcher.test`). -> A small stdlib `class Fetcher` base (or just a Protocol + `run_contract_test(fetcher, params, recorded_raw)`), asserting: extract returns raw, transform yields rows whose keys cover the standard fields, empty -> `EmptyData`. Effort **S**. Risk: low; pays off immediately in `unittest` suites that already isolate state via `_isolation`.

3. **Alias dicts both directions (`__alias_dict__`)**. -> `SOURCE_ALIASES = {"close": "fechamento", "date": "data"}` in each source, applied *before* validation, plus `PARAM_ALIASES` applied when building the request. Effort **S**. Risk: low; keeps error messages in canonical names, removes ad-hoc renames sprinkled in `sources/*.py`.

4. **Per-provider param metadata (`multiple_items_allowed`, `choices`, units) as plain data** (`__json_schema_extra__`). -> A dict `PARAMS = {"symbol": {"multiple": True}, "interval": {"choices": ["1m","1d"]}}` per source, merged in the registry into a JSON "schema-lite" served at `GET /meta/<dataset>`; the TS command bar and function auto-registration could read it to build provider dropdowns and validate before calling. Effort **M**. Risk: low; the win is a single source of truth feeding UI hints and server-side validation (list -> comma join, reject multi where unsupported, "Must be one of: [...]" like `filters.py`).

5. **Provider declares required credentials + instructions; executor filters creds per provider** (`Provider(credentials=[...], website=..., instructions=...)`, `QueryExecutor.filter_credentials`). -> `Provider` dataclass in `connectors.py` with `credentials=("api_key",)`, `website`, `how_to_get_key`, namespaced `brapi_api_key`; executor passes the fetcher *only* its own keys and returns one standard "missing credential: <name>, get it at <url>" error that the UI turns into a settings deep-link. Also fits PersonalBB's rule 6 (never leak keys). Effort **S**. Risk: low.

6. **Provider priority list with credential-aware fallback** (`Container._get_provider`, `defaults.commands[...]["provider"]`). -> Per-dataset ordered provider list in user settings (`["brapi","yahoo","stooq"]`); the router picks the first whose creds exist and whose last health-check passed, and says exactly why others were skipped ("'fmp' -> missing credentials"). Effort **S-M** (depends on current provider selection logic). Risk: low; add a "no silent fallback unless the user opted in" flag so numbers never switch source unnoticed (data provenance matters for a research terminal).

7. **Provenance envelope (OBBject)**: `{results, provider, warnings:[{category,message}], extra:{metadata:{route,args,duration_ns,timestamp}, results_metadata}}`. -> Make every worker route return `{"results":..., "provider":..., "warnings":[...], "meta":{route, params, duration_ms, fetched_at, cache:"hit|miss|stale", source_url}}`. Wrap route execution in `warnings.catch_warnings(record=True)` to collect provider-code warnings into `warnings`. Effort **M** (touches every route response and TS consumers; can be additive by adding keys). Risk: medium (breaking TS types if done non-additively), but it directly serves "know where this number came from" and the ASK/LLM context.

8. **Standard error taxonomy mapped to HTTP** (`EmptyDataError`->204, `UnauthorizedError`->502, `OpenBBError`->400, validation->422 with `loc`). -> `errors.py` with `EmptyData`, `UpstreamUnauthorized`, `UpstreamRateLimited`, `BadQuery`; one exception handler in the worker's HTTP layer returns `{error_kind, detail, provider}` so the UI can show "empty" vs "check your key" vs "retry" differently. (OBB's own `OpenBBErrorResponse{detail,error_kind}` is the same shape.) Effort **S**. Risk: low.

9. **Partial-failure fan-out helper** (`amake_requests`: gather with `return_exceptions`, return successes, raise only if all fail, fail fast on auth errors). -> stdlib `concurrent.futures.ThreadPoolExecutor` (or `asyncio` if the worker already uses it) helper `fan_out(urls, fetch, max_workers)` returning `(results, errors)` and surfacing per-symbol errors in `warnings`. Effort **S**. Risk: low; makes multi-ticker watchlists degrade gracefully instead of failing the whole panel.

10. **Stdlib rate limiter** (`sec/utils/ratelimit.py`). -> Copy nearly verbatim (Apache-2.0, ~40 lines, no deps): a `RateLimiter(rps)` with `_reserve_slot()` under `threading.Lock`; instantiate one per host in `connectors.py` (SEC 10 rps cap, BCB/CVM/B3 politeness). Env/settings-tunable. Effort **S**. Risk: very low.

11. **Bounded cache with sweep + per-endpoint TTL + `use_cache` param** (Cboe `CACHE_TTL`, `CACHE_MAX_BYTES`, `_sweep`). -> PersonalBB already has SQLite; add a `http_cache(url_key, body, fetched_at, ttl)` table with per-source TTL map, a max-bytes cap and a once-per-process sweep (delete expired, then oldest-first trim, then `VACUUM` only if the user DB is not the target; it must be the cache DB, never the user ledger DB). Expose `cache: hit/miss/stale` in provenance. Effort **M**. Risk: medium: keep the cache in a *separate* file from `personalbb.sqlite` (so a corrupt cache can be deleted without touching the ledger; relevant to the 2026-11-09 incident) and make tests use the isolated dirs.

12. **VCR-style cassettes without third-party packages**. -> A ~80-line `urllib` shim: `PBB_HTTP_MODE=record|replay`, cassettes as JSON under `sidecar/tests/cassettes/<test>.json` keyed by method+URL with query secrets scrubbed (mirror of `vcr_config.filter_query_parameters`); replay raises on unknown requests (mirror of `--disable-socket`). Combine with `connectors.test('bcb')` live checks, which must always go through `pbb_sandbox.py`. Effort **M**. Risk: low-medium; cassette rot (APIs drift), so keep the "record" path in a manual live-check script, not CI.

13. **Conformance tests that scan the registry** (provider has tests; every fetcher covered; every route has an example; every model in router exists; standard-model date validators auto-parametrised). -> Three `unittest` tests: (a) every connector registered in `connectors.py` has a test module/cassette, (b) every route in `ROUTE_MODULES` declares a dataset/model and an example payload that validates against its schema, (c) every `functions/*.ts` command's referenced route exists (a script parsing TS strings is brittle; better to export a JSON of routes from the worker and have a vitest/ts test compare). Effort **M**. Risk: low; this is the cheapest way to stop drift across parallel sessions (BACKLOG model).

14. **Single route/metadata catalogue = `reference.json`** (`ReferenceGenerator`, `/coverage/*`). -> A worker endpoint `GET /meta/catalog` assembled from the registry: datasets, providers, params (choices/multi/units), credentials needed, whether configured. The TS side then auto-registers functions from `functions/*.ts` *and* validates against this; "coverage" view in the UI shows provider x dataset matrix with key status. Effort **M**. Risk: low. Also feeds ASK (LLM tool descriptions) with exact schemas.

15. **Unit/scale metadata on fields** (`x-unit_measurement: percent`, `x-frontend_multiply: 100`; store fractions). -> Add `unit` and `scale` to the `FIELDS` table (`pct_fraction`, `pct_points`, `BRL`, `BRL_thousands`) and normalise at transform time (e.g. BCB SGS reports percent-points; Tesouro Direto yields in %; CVM statements in thousands). Effort **S** for the convention, **M** to retrofit existing sources. Risk: medium: retrofitting changes numbers displayed in existing panels; do it behind per-source flags with unit tests on golden values. High data-quality value for a Brazil+global terminal.

16. **Standardised input validation at the edge** (`symbol` upper-case validator, `date_validate` accepting date or datetime, `check_item` "did you mean"). -> `normalize_symbol(s, market)` (B3 `PETR4.SA` vs `PETR4`, US), `parse_date_or_datetime()` stdlib `datetime.fromisoformat`, and `suggest(item, allowed)` via `difflib.get_close_matches` for typo hints in the command bar. Effort **S**. Risk: low.

17. **Reference data as shipped JSON with a stdlib update script** (`exchange_data.json` ISO 10383 + `update_exchange_data.py`, `country_data.json` with G7/G20/BRICS/OECD groups). -> B3 MIC `BVMF`, country/currency/index-membership tables as versioned JSON with `_last_updated`/`_source`; `scripts/update_*.py` using `urllib`. Enables "country=BR group=BRICS" style queries for macro panels. Effort **S-M**. Risk: low.

18. **Credentials redaction in HTTP logging** (`client.obfuscate` regex `.*key.*|.*token.*|.*auth.*`) and logging "credentials: defined/undefined" only. -> A `redact(url_or_params)` applied wherever the worker logs/raises on request errors (this complements repo CLAUDE.md rule 6). Effort **S**. Risk: very low.

19. **Deprecation mechanism** (`OpenBBDeprecationWarning(since, expected_removal)`, `deprecated_credentials`, `Defaults` accepting old `routes` key with a warning). -> A `deprecated=("route", since, removal)` flag in route-module metadata that adds `meta.warnings` and a TS console notice; settings migration table for renamed keys (important because the installed app shares the user DB/state with dev builds). Effort **S**. Risk: low.

20. **Settings layering** (defaults < file < project file < env). -> PersonalBB already has `PERSONALBB_STATE_DIR`/`_DATA_DIR` env overrides; extend the same precedence to provider keys and preferences (`PERSONALBB_<PROVIDER>_API_KEY` beats stored key) and keep a whitelist of keys readable from the file like `SYSTEM_SETTINGS_ALLOWED_FIELD_SET`. Effort **S**. Risk: low. Do **not** copy plaintext-JSON credential storage; keep whatever PersonalBB does today (OS credential store/encrypted) if present.

21. **Extension discovery by entry points -> "drop a file in `sources/`"**. -> Not needed for stdlib-only embedded Python (no pip packages, no entry points). The equivalent is already `ROUTE_MODULES` plus a `sources/__init__.py` that `pkgutil.iter_modules` auto-imports and registers `PROVIDER = Provider(...)` objects; failing modules become warnings, not crashes (OBB: `LoadingError` only in DEBUG). Effort **S**. Risk: low (guard against import-time network or DB access).

22. **Generated typed client from the single definition** (`openbb-build` static package). -> Use the registry/catalogue (item 14) to *generate TS types and `functions/*.ts` stubs* (`scripts/gen_ts_types.py`), with a "generated, do not edit" header, a drift check in CI (OBB: `check-generated-files` + `auto_build` diff of `name@version`), and a unit test that generated output is current. Effort **L**. Risk: medium (build step + merge conflicts across parallel sessions; keep output deterministic and sorted, don't commit if stale). Defer until items 1, 4, 14 exist.

23. **`to_llm()`-style output for ASK threads** (flat JSON records). -> OBB's version is minimal; PersonalBB can do better: `to_llm(rows, schema, max_rows, units, provenance)` returning compact CSV/markdown or JSON with column units, provider, as-of date, and truncation note, so ASK never sees ambiguous percentages. Effort **S-M**. Risk: low. Lesson from OBB: tell the model *what* the numbers are (unit, currency, provider, fetched_at), not just rows.

24. **MCP-style tool discovery to cut token bloat** (`--tool-discovery`: `available_categories / available_tools / search_tools / call_tool`). -> If/when ASK exposes PersonalBB functions to an LLM, expose 3-4 meta-tools over the catalogue (item 14) instead of dozens of tool schemas. Effort **M**. Risk: low-medium (prompt design/evals).

25. **Gate for code-executing extensions** (`allow_on_command_output`, `allow_mutable_extensions`; extension refuses to load otherwise). -> If PersonalBB ever supports user plugins/scripts, require an explicit settings flag and run mutators on a copy. Effort **S** (policy only). Risk: low; good alignment with the project's safety rules.

26. **Provider-field-dupes guard** (skipped in OBB, but the idea): a test that flags non-standard fields that appear in 2+ providers for the same dataset (candidates to promote). -> 15-line `unittest` over the registry. Effort **S**. Risk: low.

### Things *not* worth copying
* Pydantic-driven generation of FastAPI dependency dataclasses, discriminated unions, signature rewriting (`provider_interface.py`, `router.py` `SignatureInspector`, 1.2-1.6k-line `docstring_generator`/`method_definition`): framework glue that exists to serve OpenAPI/Python-IDE autocompletion; PersonalBB's TS UI + JSON schema-lite can get 80% for 5% of the code.
* Entry-point plugin system and multi-package monorepo with one workflow per provider (OBB's distribution model, not PersonalBB's).
* aiohttp/diskcache/pandas based helpers (use stdlib `urllib`, `sqlite3`, `concurrent.futures`).
* Plaintext `user_settings.json` for keys, rotating fake browser User-Agents.

### Suggested order for PersonalBB (if the owner wants a path)
1. S-tier quick wins: items 2, 3, 5, 8, 9, 10, 16, 18 (no schema changes; each is a small module + tests).
2. Then the data spine: 1 (standard dataset schemas, start with 3 datasets), 4, 7 (additive provenance envelope), 15 (units) on one source (e.g. BCB) as a pilot.
3. Then 14 (catalogue endpoint) + 13 (conformance tests), then 6/11/12, then 22/24 only if the earlier ones proved their value.
