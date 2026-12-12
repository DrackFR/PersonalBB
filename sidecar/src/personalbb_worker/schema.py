"""Catalogue of the state database schema, and the compatibility check between a database and this worker.

The schema of personalbb.sqlite is not created in one place: store.SCHEMA holds the central tables and the ordered
store.MIGRATIONS, and some forty modules create their own tables, indexes, triggers and columns on first use
(`... IF NOT EXISTS`, `ALTER TABLE ... ADD COLUMN`). CATALOGUE lists every one of those objects with the module
that creates it, so that

* PRAGMA user_version (the central MIGRATIONS) is no longer the only description of the schema: each module has a
  capability version (CAPABILITIES, the highest `since` of its objects), recorded in the database's
  schema_capability table by every worker that writes to it;
* test_schema_catalogue fails when a DDL statement appears in the source that is not catalogued here (or when an
  entry goes stale), and when the catalogue and ai_exposure.TABLES disagree.

Compatibility (docs/schema-compat.md). store opens the database read-only — and the worker writes nothing at all into
it — when it was written by a newer schema than this worker's:

* user_version is above len(store.MIGRATIONS): a central step this worker does not know re-keyed or rewrote tables;
* a capability row has min_writer above this worker's version of that capability (0 when the module is unknown here):
  the newer module declared that older code must not write next to its change;
* application_id is set and is not PersonalBB's, or the capability rows cannot be read.

A new module, table, index or added column is additive: older workers simply do not touch it, so it only bumps the
owner's capability version (an entry with `since`) and leaves MIN_WRITER alone. A change older code would get wrong
(a re-key, a column whose meaning changed, rows older code must not write) also sets MIN_WRITER[owner] to the new
version. Only stdlib; no import of the worker's modules, so store can import this one.
"""

from typing import NamedTuple

APPLICATION_ID = 0x50424231  # "PBB1" in PRAGMA application_id: the file is a PersonalBB state database
CAPABILITY_TABLE = "schema_capability"


class Obj(NamedTuple):
    kind: str          # table | virtual | shadow | index | trigger | column | temp | transient | memory
    owner: str         # module (dotted, under personalbb_worker) whose code creates it
    table: str         # the table it belongs to (itself for a table)
    since: int = 1     # owner's capability version that introduced it
    also: tuple = ()   # other modules that run the same CREATE ... IF NOT EXISTS
    optional: bool = False  # may be absent from a database even after its owner ran (e.g. an FTS5 shadow table)


def _tables(owner: str, *names: str, **kw) -> dict:
    return {n: Obj("table", owner, n, **kw) for n in names}


def _on(kind: str, owner: str, table: str, *names: str, **kw) -> dict:
    return {n: Obj(kind, owner, table, **kw) for n in names}


# Kinds stored in the state database file (what sqlite_master of personalbb.sqlite can list).
STATE_KINDS = ("table", "virtual", "shadow", "index", "trigger")

CATALOGUE: dict[str, Obj] = {
    # store.py — the central SCHEMA and MIGRATIONS
    **_tables("store", "security", "company", "fundamental_fact", "fact_loaded", "price_bar", "macro_obs",
              "screen_metric", "ledger_txn", "kv", CAPABILITY_TABLE),
    **_on("index", "store", "security", "ix_security_ticker", "ix_security_cvm"),
    **_on("index", "store", "fundamental_fact", "ux_fundamental_fact"),
    "fundamental_fact_old": Obj("transient", "store", "fundamental_fact"),  # only inside _m1_fact_key's transaction
    # the assistant (ai.py, aidocs.py)
    **_tables("ai", "ai_usage", "ai_conv"),
    **_on("index", "ai", "ai_usage", "ix_ai_usage_day"),
    "ai_conv.fncat": Obj("column", "ai", "ai_conv", since=2),
    **_tables("aidocs", "news_ai"),
    "news_ai.src": Obj("column", "aidocs", "news_ai", since=2),
    **_tables("aiworkflows", "ai_workflow"),  # the user's saved ASK workflows (W4-3)
    **_tables("aipanels", "ai_panel", "ai_panel_version"),  # AF-3: the user's saved AI panels (AIP) and previous specs
    **_tables("aimemory", "ai_memory"),  # AF-5.1: the user's ASK memory notes
    "ai_memory.scope": Obj("column", "aimemory", "ai_memory", since=2),  # Wave 4A: scoped ASK memory
    **_tables("aireports", "ai_report"),  # AF-5.2: the user's research reports (docs/ai-reports.md)
    **_tables("aicolumns", "monitor_formula"),  # AF-5.3: the user's W formula columns (docs/ai-columns.md)
    **_tables("aiwatch", "ai_inbox", "ai_schedule"),  # AF-5.4: AI watchers' inbox and schedules (docs/ai-watchers.md)
    "ai_schedule.last_run_slot": Obj("column", "aiwatch", "ai_schedule", since=2),  # PBB-15: catch-up slot dedupe
    "ai_schedule.state_json": Obj("column", "aiwatch", "ai_schedule", since=2),     # PBB-15: workspace diff baseline
    "ai_inbox.dedupe_key": Obj("column", "aiwatch", "ai_inbox", since=2),           # PBB-15: inbox dedupe key
    **_tables("aibudget", "ai_reservation"),  # C14: each model call's hold on the daily AI ceiling (docs/ask-cost.md)
    **_on("index", "aibudget", "ai_reservation", "ix_ai_reservation_state"),
    **_tables("aitrace", "ai_task_event"),  # PBB-01: local, content-free task telemetry events
    **_on("index", "aitrace", "ai_task_event", "ix_ai_task_event_run", "ix_ai_task_event_day"),
    # AF-5.0: run ceilings, feature classes, the basis of an estimate (nullable, additive: older workers write NULL)
    **{f"ai_reservation.{c}": Obj("column", "aibudget", "ai_reservation", since=2)
       for c in ("run_id", "feature_class", "basis")},
    **{f"ai_usage.{c}": Obj("column", "aibudget", "ai_usage", since=2) for c in ("run_id", "feature_class")},
    # routines.py — RTN command routines and their run history (W4-4)
    **_tables("routines", "routine", "routine_run"),
    **_on("index", "routines", "routine_run", "ix_routine_run_routine"),
    # user-authored data
    **_tables("aircraft", "air_watch", "air_track"),
    **_on("index", "aircraft", "air_track", "ix_air_track_ts", "ix_air_track_cs"),
    **_tables("alerts", "alert_watch", "alert_item"),
    **_on("index", "alerts", "alert_item", "ix_alert_item_entity"),
    **_tables("dcf", "dcf_case"),
    **_tables("decisions", "decision"),
    **_on("index", "decisions", "decision", "ix_decision_ticker", "ix_decision_thesis"),
    **_tables("drawings", "chart_drawing"),
    **_tables("paper", "paper_order"),
    **_on("index", "paper", "paper_order", "ix_paper_order_ticker"),
    **_tables("salt", "salt_rule", "salt_trigger"),
    **_on("index", "salt", "salt_trigger", "ix_salt_trigger_day"),
    **_tables("snapshots", "snapshot"),
    **_tables("thesis", "thesis"),
    **_on("index", "thesis", "thesis", "ix_thesis_ticker"),
    **_tables("thesis", "thesis_review", since=2),
    **_on("index", "thesis", "thesis_review", "ix_thesis_review_thesis", since=2),
    # namedcases.NamedCases(table) instances: the DDL is in namedcases.py, the table name in the owner
    **_tables("customindex", "cix_def", also=("namedcases",)),
    **_tables("plan", "plan_case", also=("namedcases",)),
    **_tables("optask", "opt_task", also=("namedcases",)),
    **_tables("ivhist", "ivhist_b3", "ivhist_watch"),
    **_tables("newsfeed", "news_source_state", "news_item"),
    **_on("index", "newsfeed", "news_item", "ix_news_item_when", "ix_news_item_cluster"),
    **_tables("newsfeed", "news_item_image", since=2),  # TOP Spotlight: the picture URL the feed gave for an item
    # bi_feed.py — BI: public research items (title, link, lead) and the state / on-off switch of each feed
    **_tables("bi_feed", "bi_item", "bi_feed_state"),
    **_on("index", "bi_feed", "bi_item", "ix_bi_item_when", "ix_bi_item_feed"),
    "bi_item.image_url": Obj("column", "bi_feed", "bi_item", since=2),  # TOP Spotlight: the picture URL the feed gave for an item
    **_tables("regs", "regs_item", "regs_feed_state", "regs_sub"),
    **_on("index", "regs", "regs_item", "ix_regs_item_when", "ix_regs_item_regulator", "ix_regs_item_region_when",
          "ix_regs_item_close", "ix_regs_item_effective", "ix_regs_item_feed", "ix_regs_item_ref", "ix_regs_item_seen"),
    # caches and public data
    **_tables("kvcache", "kv_access"),
    **_tables("cvmfunds", "cvmf_loaded", "cvmf_cda_pos", "cvmf_cda_fund", "cvmf_cda_agg", "cvmf_flow", "cvmf_reg",
              "cvmf_fii"),
    **_on("index", "cvmfunds", "cvmf_cda_agg", "ix_cvmf_cda_agg_isin"),
    **_on("index", "cvmfunds", "cvmf_flow", "ix_cvmf_flow_cnpj"),
    **_tables("debentures", "anbima_deb"),
    **_tables("estimates", "estimate"),
    **_on("index", "estimates", "estimate", "ix_estimate_key", "ix_estimate_sup"),
    **_tables("lean.fundamentals", "algo_cvm_fact", "algo_cvm_loaded"),
    **_tables("lending", "lending_open", "lending_rate"),
    **_tables("mna", "mna_filing", "mna_doc"),
    **_on("index", "mna", "mna_filing", "ix_mna_filing_filed"),
    **_on("index", "mna", "mna_doc", "ix_mna_doc_adsh"),
    **_tables("nse", "nse_doc", "nse_state"),
    **_on("index", "nse", "nse_doc", "ix_nse_doc_src", "ix_nse_doc_link"),
    "nse_fts": Obj("virtual", "nse", "nse_fts"),  # FTS5, external content (nse_doc); only where FTS5 is available
    **_on("shadow", "nse", "nse_fts", "nse_fts_data", "nse_fts_idx", "nse_fts_docsize", "nse_fts_config"),
    "nse_fts_content": Obj("shadow", "nse", "nse_fts", optional=True),  # only for FTS5 tables without content=
    **_on("trigger", "nse", "nse_doc", "nse_doc_ai", "nse_doc_ad", "nse_doc_au"),
    # 2: the personal partition (ALRT log, viewer documents: out of the public index); an older index is rebuilt once
    **_tables("nse", "nse_pdoc", since=2),
    "nse_pfts": Obj("virtual", "nse", "nse_pfts", since=2),  # FTS5, external content (nse_pdoc)
    **_on("shadow", "nse", "nse_pfts", "nse_pfts_data", "nse_pfts_idx", "nse_pfts_docsize", "nse_pfts_config", since=2),
    **_on("trigger", "nse", "nse_pdoc", "nse_pdoc_ai", "nse_pdoc_ad", "nse_pdoc_au", since=2),
    "t": Obj("memory", "nse", "t", also=("rms",)),  # nse/rms.fts_available(): an FTS5 probe on an in-memory database
    # rms.py — RMS research store (docs/rms.md): documents, versions, attachments, comments, custom data fields and
    # their history, KPI log, saved searches; rms_fts is a standalone FTS5 index (rowid = doc id), only where FTS5 is
    # available
    **_tables("rms", "rms_doc", "rms_doc_ticker", "rms_doc_version", "rms_attachment", "rms_comment", "rms_field_def",
              "rms_field_value", "rms_kpi", "rms_search"),
    **_on("index", "rms", "rms_doc", "ix_rms_doc_date", "ix_rms_doc_sha"),
    **_on("index", "rms", "rms_doc_ticker", "ix_rms_doc_ticker_t"),
    **_on("index", "rms", "rms_attachment", "ix_rms_attachment_doc"),
    **_on("index", "rms", "rms_comment", "ix_rms_comment_doc"),
    **_on("index", "rms", "rms_field_value", "ix_rms_field_value", "ix_rms_field_value_f"),
    **_on("index", "rms", "rms_kpi", "ix_rms_kpi_ticker"),
    "rms_fts": Obj("virtual", "rms", "rms_fts"),
    **_on("shadow", "rms", "rms_fts", "rms_fts_data", "rms_fts_idx", "rms_fts_content", "rms_fts_docsize",
          "rms_fts_config"),
    # allocation.py — ALOC model portfolios (docs/target-allocation.md)
    **_tables("allocation", "alloc_model", "alloc_sleeve", "alloc_member", "alloc_tag", "alloc_target_log"),
    **_on("index", "allocation", "alloc_sleeve", "ix_alloc_sleeve_model"),
    **_on("index", "allocation", "alloc_target_log", "ix_alloc_target_log"),
    # usquant.py — daily quant-score snapshots of each assembled universe (RMST Quant "1M chg")
    **_tables("usquant", "rms_quant_snap"),
    **_on("index", "usquant", "rms_quant_snap", "ix_rms_quant_snap_t"),
    # thirteenf.py — 13F data sets in their own re-downloadable cache file (DATA_DIR/sec13f/thirteenf.sqlite), never in
    # the state database ("memory" = outside personalbb.sqlite)
    **_on("memory", "thirteenf", "f13_meta", "f13_meta"), **_on("memory", "thirteenf", "f13_dataset", "f13_dataset"),
    **_on("memory", "thirteenf", "f13_submission", "f13_submission", "f13_submission_cik", "f13_submission_period"),
    **_on("memory", "thirteenf", "f13_holding", "f13_holding", "f13_holding_cusip", "f13_holding_sub"),
    **_on("memory", "thirteenf", "f13_issuer", "f13_issuer"), **_on("memory", "thirteenf", "f13_ftd", "f13_ftd", "f13_ftd_skey"),
    **_on("memory", "thirteenf", "f13_agg", "f13_agg"),  # scratch table, only during a build
    # nport.py — one re-downloadable DuckDB cache file per SEC release, outside the state database
    "nport_filings": Obj("memory", "nport", "nport_filings"),
    # tsmirror.py (PL-2) — the store mirror's own file STATE_DIR/tsmirror.sqlite (settings, outbox / remote list, log)
    **_on("memory", "tsmirror", "mirror_setting", "mirror_setting", "mirror_log"),
    **_on("memory", "tsmirror", "mirror_object", "mirror_object", "ix_mirror_object_path"),
    # lab.py: the research lab's versions, in STATE_DIR/lab.sqlite (a file of its own; the assistant's SQL never opens it)
    **_on("memory", "lab", "lab_blob", "lab_blob"), **_on("memory", "lab", "lab_run", "lab_run", "lab_run_project"),
    "nport_holdings": Obj("memory", "nport", "nport_holdings"),
    "nport_holding_ids": Obj("memory", "nport", "nport_holding_ids"),
    **_tables("pitshares", "pit_shares", "pit_fund", "pit_company", "pit_listing", "pit_loaded"),
    **_tables("vintages", "vintage_obs", "vintage_capture"),
    # surprise.py — point-in-time consensus snapshots: captured over time, NOT re-downloadable (kept in backups)
    **_tables("surprise", "surprise_release", "surprise_consensus"),
    **_on("index", "surprise", "surprise_release", "ix_surprise_release_ind"),
    # datawire.py — FIRS Data Wire stories (regenerable from public sources) and the generators' run state
    **_tables("datawire", "datawire_story", "datawire_state"),
    **_on("index", "datawire", "datawire_story", "ix_datawire_seen", "ix_datawire_ticker"),
    # briefing.py — BRIEF morning-brief editions (archive)
    **_tables("briefing", "brief_edition"),
    **_on("index", "briefing", "brief_edition", "ix_brief_edition_day"),
    # socialfeed.py — NTRD social labels / mention snapshots (public universe, 30-day retention)
    **_tables("socialfeed", "social_msg", "social_mention", "social_poll"),
    **_on("index", "socialfeed", "social_msg", "ix_social_msg_symbol_at"),
    # CAL (ECO): the prior as first seen and its later revision (surprise.ADDED_COLUMNS)
    **{f"surprise_release.{c}": Obj("column", "surprise", "surprise_release", since=2)
       for c in ("prior_seen_at", "prior_revised", "prior_revised_unit", "prior_revised_seen_at")},
    "surprise_release.relevance": Obj("column", "surprise", "surprise_release", since=3),
    # krnsx.py — KRNS reading archive: lexicon scores of central-bank texts, captured over time (the feeds drop old items)
    **_tables("krnsx", "krns_reading"),
    **_on("index", "krnsx", "krns_reading", "ix_krns_reading_bank"),
    # wave 2: PHEME's archive of scored headlines, HERMES's delivered briefs
    **_tables("sentiment", "sentiment_item", "sentiment_tag"),
    **_on("index", "sentiment", "sentiment_item", "ix_sentiment_item_day"),
    **_on("index", "sentiment", "sentiment_tag", "ix_sentiment_tag_key"),
    **_tables("hermes", "hermes_brief"),
    **_on("index", "hermes", "hermes_brief", "ix_hermes_brief_day"),
    **_tables("debate", "ai_debate"),  # ATHENA: stored investment-committee debates (model output, like ai_report)
    **_tables("sources.b3_bdi", "bdi_raw"),
    **_tables("sources.brapi_fii", "brapi_fii_list", "brapi_fii_data"),
    **_tables("sources.brapi_funds", "brapi_fund_list", "brapi_fund_data"),
    **_tables("sources.brapi_funds2", "brapi_funds2_cache"),
    **_tables("sources.brapi_futures", "brapi_fut_snapshot", "brapi_fut_bar"),
    **_tables("sources.brapi_insiders", "brapi_insider"),
    **_tables("sources.brapi_options", "brapi_opt_raw", "brapi_opt_capture"),
    **_on("index", "sources.brapi_options", "brapi_opt_capture", "ix_brapi_opt_capture_u"),
    **_tables("sources.brapi_options_hist", "brapi_opt_hist", "brapi_opt_hist_usage"),
    **_tables("sources.brapi_pro", "brapi_pro_quote", "brapi_pro_list"),
    **_tables("sources.brapi_stocks", "brapi_v2_stock", "brapi_v2_doc"),
    **_tables("sources.brapi_tesouro", "brapi_td_title", "brapi_td_price", "brapi_td_fetch"),
    **_tables("sources.edgar", "us_security"),
    **_tables("sources.tiingo", "tiingo_extra", also=("markets",)),
    **_tables("sources.brapi", "brapi_bar_raw"),  # brapi v2 includeRaw: as-traded daily prices (Pro)
    **_tables("brapitickers", "brapi_ticker_cache"),  # brapi v2 tickers / resolve / renames / coverage / dictionary
    # altd_truth.py (ALTD) — 8-K KPIs read on demand plus the user's manual entries, and point-in-time consensus
    # snapshots captured over time (NOT re-downloadable: kept in backups)
    **_tables("altd_truth", "altd_kpi", "altd_consensus"),
    # altd_capture.py (ALTD) — daily captures of app charts / counters, Tranco ranks and All the Places counts: history
    # that starts with the capture (kept in backups)
    **_tables("altd_capture", "altd_app_rank", "altd_app_stat", "altd_web_rank", "altd_store_count", "altd_atp_run"),
    **_on("index", "altd_capture", "altd_app_rank", "ix_altd_app_rank_app"),
    **_on("index", "altd_capture", "altd_app_stat", "ix_altd_app_stat_app"),
    **_on("index", "altd_capture", "altd_store_count", "ix_altd_store_count_spider"),
    # ql.py: a TEMP table of its own read-only connection, never stored in the file
    "kv_public": Obj("temp", "ql", "kv_public", also=("aidocs",)),
}

# Modules whose DDL names its table through a placeholder (an f-string): what they create is listed above under the
# module that supplies the name. The source test refuses a placeholder in DDL anywhere else.
DYNAMIC_DDL = {
    "namedcases": "one table per NamedCases(...) instance, named by it (cix_def, plan_case, opt_task)",
    "ql": "the TEMP table kv_public (ql.KV_VIEW), on ql's own read-only connection",
    "aidocs": "an empty TEMP kv_public stand-in (ql.KV_VIEW) on a ql connection, to prepare the model's SQL",
}

# Modules whose DDL is for a SQLite file of their own, never personalbb.sqlite: the catalogue tests neither require
# their DDL here nor run it against the state database. A module declares it with one line of its own,
#     OWN_DATABASE = "<file, relative to DATA_DIR or STATE_DIR>"   # schema.py: DDL here is for that file
# or is listed here (until it does).
OWN_DATABASES = {
    "thirteenf": "DATA_DIR/sec13f/thirteenf.sqlite (13F build database)",
}

# Capability "schema" is the format of the schema_capability rows themselves.
FORMAT = 1
CAPABILITIES: dict[str, int] = {"schema": FORMAT}
for _o in CATALOGUE.values():
    CAPABILITIES[_o.owner] = max(CAPABILITIES.get(_o.owner, 0), _o.since)
del _o

# owner -> the oldest version of that owner's code that may still write a database this worker has written to.
# Raise it only together with a non-additive change (see the docstring). Changes so far:
#   nse 2 — an nse v1 worker indexes the ALRT log, the watched tickers' SEC submissions and the viewer documents into
#           the public NSE tables (the watch list and reading history, readable by the assistant): it must not write.
#   surprise 2 — surprise_release.prior is now the pre-release prior, frozen after the release cut-off (later values
#           go to prior_revised); a surprise v1 worker overwrites it with the revised figure on every capture.
MIN_WRITER: dict[str, int] = {"nse": 2, "surprise": 2}


def state_objects() -> dict[str, Obj]:
    """Catalogued objects that live in the database file."""
    return {n: o for n, o in CATALOGUE.items() if o.kind in STATE_KINDS}


def state_tables() -> set[str]:
    return {n for n, o in CATALOGUE.items() if o.kind in ("table", "virtual", "shadow")}


def wanted_rows(now: str) -> dict[str, tuple[int, int, str]]:
    """The schema_capability rows this worker writes: name -> (version, min_writer, updated_at)."""
    return {n: (v, MIN_WRITER.get(n, 0), now) for n, v in CAPABILITIES.items()}


class Unreadable(str):
    """In place of the capability rows when they could not be read (a table in another format, say): the reason."""


def raises_min_writer(stored: dict[str, tuple[int, int]] | None) -> bool:
    """Whether recording this worker would raise a min_writer: a non-additive module change is about to land, so
    store backs the database up first."""
    stored = stored or {}
    return any(mw > stored.get(n, (0, 0))[1] for n, mw in MIN_WRITER.items())


def merge(stored: dict[str, tuple[int, int]] | None, now: str) -> dict[str, tuple[int, int, str]]:
    """Rows to upsert so the record covers this worker too: a version or min_writer is only ever raised (an older,
    compatible worker keeps what a newer one recorded). Empty when nothing changes."""
    stored = stored or {}
    out = {}
    for name, (version, min_writer, at) in wanted_rows(now).items():
        old = stored.get(name)
        if old is None or version > old[0] or min_writer > old[1]:
            out[name] = (max(version, old[0] if old else 0), max(min_writer, old[1] if old else 0), at)
    return out


def assess(user_version: int, central_steps: int, application_id: int, rows) -> dict:
    """Whether this worker may write a database with these header values and schema_capability rows (None when the
    table does not exist: a database last written by a worker older than this check)."""
    reasons, state = [], "ok"
    newer: dict[str, list[int]] = {}
    if application_id not in (0, APPLICATION_ID):
        state = "foreign"
        reasons.append(f"application_id {application_id:#010x} is not PersonalBB's ({APPLICATION_ID:#010x})")
    if user_version > central_steps:
        state = "newer"
        reasons.append(f"central schema v{user_version} is newer than this worker's v{central_steps}")
    try:
        if isinstance(rows, Unreadable):
            raise ValueError(rows)
        caps = {str(n): (int(v), int(mw)) for n, (v, mw) in (rows or {}).items()}
    except (TypeError, ValueError) as e:
        caps, rows = {}, None
        state = "unreadable"
        reasons.append(f"the {CAPABILITY_TABLE} rows cannot be read ({e})")
    for name, (version, min_writer) in sorted(caps.items()):
        mine = CAPABILITIES.get(name, 0)
        if version > mine:
            newer[name] = [version, mine]
        if min_writer > mine:
            state = "newer" if state == "ok" else state
            reasons.append(f"capability {name} v{version} needs a writer at v{min_writer} or later; this worker has "
                           f"v{mine}" + ("" if mine else " (unknown module)"))
    return {"writable": not reasons, "state": state, "reasons": reasons, "newer_capabilities": newer,
            "database": {"user_version": user_version, "application_id": application_id,
                         "capabilities": {n: {"version": v, "min_writer": mw} for n, (v, mw) in sorted(caps.items())}
                         if rows is not None else None}}


_MESSAGES = {
    "newer": "O banco de dados foi gravado por uma versão mais nova do PersonalBB. Para proteger seus dados, esta "
             "versão o abriu somente para leitura: nada será gravado ou alterado. Atualize o PersonalBB para a versão "
             "mais recente para voltar a editar.",
    "foreign": "O arquivo de estado não é um banco do PersonalBB. Ele foi aberto somente para leitura e nada será "
               "gravado nele.",
    "unreadable": "O registro de compatibilidade do banco de dados não pôde ser lido. Ele foi aberto somente para "
                  "leitura e nada será gravado; veja docs/schema-compat.md.",
    "backup_failed": "Não foi possível fazer o backup exigido antes de atualizar o esquema do banco de dados. Nada foi "
                     "alterado e o banco foi aberto somente para leitura. Libere espaço em disco e reabra o PersonalBB.",
    "migration_failed": "A atualização do esquema do banco de dados falhou e foi desfeita: o banco continua na versão "
                        "anterior, intacto, e foi aberto somente para leitura. Feche e reabra o PersonalBB para tentar "
                        "de novo; se o erro continuar, veja docs/recovery.md.",
    "damaged": "O banco de dados de estado parece danificado e não foi aberto, para não perder o que ainda pode ser "
               "recuperado: nada foi lido, apagado ou alterado. Feche o PersonalBB (todas as janelas) e siga "
               "docs/recovery.md para restaurar um backup.",
}


def message(state: str, pre_migration: list[str] | None = None) -> str | None:
    """User-facing text (pt-BR, for the UI) of a state other than "ok". `pre_migration`: pre-migration folders this
    worker could open writable, newest first (the newest is named for a "newer" database)."""
    if state == "ok":
        return None
    text = _MESSAGES.get(state, _MESSAGES["unreadable"])
    if state == "newer" and pre_migration:
        text += (f" Para continuar nesta versão, restaure o backup state\\backups\\{pre_migration[0]} (perde o que foi "
                 f"gravado depois dele; docs/recovery.md).")
    return text
