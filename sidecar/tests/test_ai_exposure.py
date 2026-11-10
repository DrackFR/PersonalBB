"""ASK exposure policy (ai_exposure.py): every GET route and sqlite table classified, unclassified refused, personal
data only with the user's permission, encoded paths and SQL tricks cannot get around it. No network, no model."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import ai, ai_exposure as X, app, apidoc, dcf, store

PKG = Path(ai.__file__).resolve().parent
SECRET = "SYNTHETIC_PRIVATE_PROBE_C02"

# A fresh state dir in a child process: import every worker module, run every schema it declares, list the tables.
_SCHEMA_PROBE = r"""
import importlib, json, os, pkgutil, re, sys
from pathlib import Path
state = Path(os.environ["PERSONALBB_STATE_DIR"]).resolve()
assert Path(os.environ["PERSONALBB_TEST_TMP"]).resolve() in state.parents, state
from personalbb_worker import config, store
assert Path(config.STATE_DIR).resolve() == state, config.STATE_DIR
from personalbb_worker.namedcases import NamedCases
names = []
for sub in ("", ".sources", ".lean"):
    pkg = importlib.import_module("personalbb_worker" + sub)
    names += [f"personalbb_worker{sub}.{m.name}" for m in pkgutil.iter_modules(pkg.__path__)
              if not m.ispkg and m.name != "__main__"]
errors, conn = [], store.db()
for name in names:
    try:
        mod = importlib.import_module(name)
    except Exception as e:  # a module that cannot import here declares no table we could create
        errors.append(f"import {name}: {e!r}")
        continue
    for attr, v in list(vars(mod).items()):
        if attr.startswith("__"):
            continue
        try:
            if isinstance(v, str) and re.search(r"CREATE\s+(VIRTUAL\s+)?TABLE", v, re.I) and "{" not in v:
                conn.executescript(v)
            elif isinstance(v, NamedCases):
                v._db()
            elif attr in ("_db", "_rank_db") and callable(v) and getattr(v, "__module__", "") == name:
                v()
        except Exception as e:
            errors.append(f"{name}.{attr}: {e!r}")
conn.commit()
import sqlite3
rows = sqlite3.connect(store._DB_PATH).execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
print(json.dumps({"tables": sorted(r[0] for r in rows), "errors": errors}))
"""

# Tables named in DDL that never land in the state database.
# Tables outside the state database: nse.fts_available()'s in-memory FTS5 probe and the 13F cache file (thirteenf)
_NOT_STATE_TABLES = {"t"} | {f"f13_{n}" for n in ("meta", "dataset", "submission", "holding", "issuer", "ftd", "agg")}


def _source_tables() -> set[str]:
    """Every table name a CREATE TABLE in the worker's source declares, plus every NamedCases table."""
    out = set()
    ddl = re.compile(r"CREATE\s+(?:TEMP\s+|TEMPORARY\s+|VIRTUAL\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?(?!IF\s+NOT\b)([A-Za-z_]\w*)", re.I)
    named = re.compile(r"NamedCases\(\s*[\"']([A-Za-z_]\w*)[\"']")
    for f in PKG.rglob("*.py"):
        if {"strategies", "examples"} & set(f.relative_to(PKG).parts):
            continue  # LEAN algorithm scripts: they run in the engine and create no worker table
        text = f.read_text(encoding="utf-8")
        out |= {m.group(1) for m in ddl.finditer(text)} | {m.group(1) for m in named.finditer(text)}
    return out - _NOT_STATE_TABLES


class EverythingClassified(unittest.TestCase):
    def test_every_registered_get_route_has_a_class(self):
        missing = []
        for name in app.ROUTE_MODULES:
            for pattern, _ in getattr(app._provider(name), "ROUTES_GET", ()):
                cls = X.ROUTES.get(name, {}).get(pattern)
                if cls not in X.CLASSES:
                    missing.append(f"{name}: {pattern}")
        self.assertEqual(missing, [], "classify these GET routes in ai_exposure.ROUTES")

    def test_no_stale_route_entries(self):
        registered = {p for p, _ in app.ROUTES_GET}
        stale = [p for routes in X.ROUTES.values() for p in routes if p not in registered]
        self.assertEqual(stale, [], "ai_exposure.ROUTES lists patterns no module registers")
        for p in X.PUBLIC_WHEN:
            self.assertEqual(X.route_class(p), X.PERSONAL, p)  # exceptions only narrow a personal route

    def test_every_table_in_the_source_has_a_class(self):
        names = _source_tables()
        self.assertTrue({"ledger_txn", "dcf_case", "plan_case", "cix_def", "paper_order", "thesis"} <= names, names)
        self.assertEqual(sorted(n for n in names if X.table_class(n) is None), [],
                         "classify these tables in ai_exposure.TABLES")

    def test_every_table_of_a_fresh_database_has_a_class(self):
        state = Path(_TMP) / "exposure-schema-probe" / "state"
        env = {**os.environ, "PERSONALBB_STATE_DIR": str(state), "PERSONALBB_DATA_DIR": str(state.parent / "data"),
               "PYTHONPATH": str(PKG.parent) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        res = subprocess.run([sys.executable, "-c", _SCHEMA_PROBE], env=env, capture_output=True, text=True,
                             timeout=300, cwd=str(PKG.parent))
        self.assertEqual(res.returncode, 0, res.stderr[-3000:])
        out = json.loads(res.stdout.strip().splitlines()[-1])
        tables = set(out["tables"])
        # the probe really created the module schemas (store, lazily created ones, NamedCases)
        self.assertTrue({"ledger_txn", "dcf_case", "plan_case", "cix_def", "paper_order", "thesis", "decision",
                         "chart_drawing", "ai_conv", "kv"} <= tables, (tables, out["errors"]))
        self.assertEqual(sorted(t for t in tables if X.table_class(t) is None), [],
                         "classify these tables in ai_exposure.TABLES")

    def test_required_personal_and_never(self):
        for t in ("ledger_txn", "thesis", "decision", "chart_drawing", "alert_watch", "salt_rule", "snapshot",
                  "dcf_case", "plan_case", "cix_def", "paper_order", "air_watch", "ivhist_watch", "ivhist_b3"):
            self.assertEqual(X.table_class(t), X.PERSONAL, t)
        for t in ("kv", "ai_conv", "ai_usage", "kv_access"):
            self.assertEqual(X.table_class(t), X.NEVER, t)


class RoutePolicy(unittest.TestCase):
    PERSONAL_PATHS = ("/api/dcf/DEMO3/cases", "/api/plan/saved", "/api/cix/saved", "/api/cix/calc/MYIDX",
                      "/api/cix/levels/MYIDX", "/api/paper", "/api/algo/jobs", "/api/algo/job/abcdef0123456789",
                      "/api/algo/catalogue", "/api/algo/strategy?id=u:Mine", "/api/geqs/saved", "/api/tese",
                      "/api/deci/1", "/api/drawings/PETR4", "/api/snapshots/1", "/api/air/watch", "/api/dvdcal",
                      "/api/nefin?ticker=PORT", "/api/ledger", "/api/salt", "/api/alerts", "/api/hivg/PETR4")
    NEVER_PATHS = ("/api/ql?sql=SELECT%201", "/api/ql/schema", "/api/connectors", "/api/ai/conv", "/api/health",
                   "/api/status", "/api/settings/sync", "/api/vault/status", "/api/license/keys", "/api/diag",
                   "/api/backup", "/api/cache/gc", "/api/_routes", "/api/nb", "/api/factset/forward",
                   "/api/hivg/PETR4/backfill", "/api/hivg/PETR4?snapshot=1", "/api/app/info",
                   "/api/ffld/WEGE3?refresh=1", "/api/ffld/WEGE3?cases=1&refresh=1", "/api/opta/PETR4?refresh=1",
                   "/api/fscore/WEGE3?refresh=1")

    def test_personal_routes_need_permission(self):
        for p in self.PERSONAL_PATHS:
            why = ai.route_allowed(p, {}, False)
            self.assertIsNotNone(why, p)
            self.assertIn("Ajustes", why, p)
            self.assertIsNone(ai.route_allowed(p, {}, True), p)

    def test_never_routes_stay_closed(self):
        for p in self.NEVER_PATHS:
            for allow in (False, True):
                self.assertIsNotNone(ai.route_allowed(p, {}, allow), (p, allow))

    def test_public_routes_and_query_exceptions(self):
        for p in ("/api/fin/PETR4", "/api/dcf/PETR4", "/api/dcf/PETR4/calc", "/api/series/SGS:432", "/api/news",
                  "/api/nefin", "/api/nefin?ticker=PETR4", "/api/algo/strategy?id=b:BasicTemplateAlgorithm",
                  "/api/portopt?tickers=PETR4,VALE3", "/api/vtgt?tickers=PETR4:30,VALE3", "/api/markets/hours",
                  "/api/hivg/SPY.US", "/api/hivg", "/api/ffld/WEGE3", "/api/ffld/WEGE3?refresh=0",
                  "/api/opta/PETR4"):
            self.assertIsNone(ai.route_allowed(p, {}, False), p)
        for p in ("/api/portopt", "/api/portopt?tickers=,,,", "/api/portopt?tickers=%20", "/api/btst?tickers=PETR4&method=CURRENT",
                  "/api/vtgt?tickers=ledger", "/api/nefin?ticker=port", "/api/algo/strategy?id=U:Mine"):
            self.assertIsNotNone(ai.route_allowed(p, {}, False), p)

    def test_unclassified_route_is_refused(self):
        hit = []
        routes = [(r"^/api/zz-new-feature$", lambda q: hit.append(1) or {"secret": SECRET})] + app.ROUTES_GET
        with mock.patch.object(app, "ROUTES_GET", routes):
            for allow in (False, True):
                why = ai.route_allowed("/api/zz-new-feature", {}, allow)
                self.assertIn("sem classificação", why or "")
                with self.assertRaises(PermissionError):
                    ai.api_get("/api/zz-new-feature", allow)
        self.assertEqual(hit, [])

    def test_post_only_and_unknown_paths_are_not_served(self):
        for p in ("/api/ledger/1/reverse", "/api/ai/ask", "/api/nope"):
            self.assertIsNotNone(ai.route_allowed(p, {}, True), p)

    def test_catalogue_lists_only_what_the_setting_allows(self):
        items = [{"method": "GET", "pattern": p, "path": p, "module": "m", "query": [], "summary": "s"}
                 for p, _ in app.ROUTES_GET]
        with mock.patch.object(apidoc, "routes", return_value={"routes": items}):
            closed, opened = ai._catalogue(False), ai._catalogue(True)
        for pat in (r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$", r"^/api/plan/saved$", r"^/api/cix/saved$", r"^/api/paper$",
                    r"^/api/algo/jobs$", r"^/api/ledger$"):
            self.assertNotIn(f"- {pat} ", closed)
            self.assertIn(f"- {pat} ", opened)
        for pat in (r"^/api/ql$", r"^/api/connectors$", r"^/api/ai/conv$", r"^/api/factset/forward$"):
            self.assertNotIn(f"- {pat} ", closed)
            self.assertNotIn(f"- {pat} ", opened)
        self.assertIn(r"- ^/api/fin/([A-Za-z0-9._^=\-]+)$ ", closed)
        self.assertIn(r"- ^/api/portopt$ ", closed)  # listed: allowed with explicit tickers


class EncodedPaths(unittest.TestCase):
    """Spellings of a personal route: each is refused (PermissionError) or rejected (ValueError) — never served."""

    def setUp(self):
        self.calls = []
        spy = lambda name: (lambda q, *g: self.calls.append(name) or {"leak": SECRET})  # noqa: E731
        routes = [(p, spy(p) if X.route_class(p) != X.PUBLIC else fn) for p, fn in app.ROUTES_GET]
        self.patch = mock.patch.object(app, "ROUTES_GET", routes)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.assertEqual(self.calls, [], "a non-public handler ran")

    def _refused(self, path):
        with self.assertRaises((PermissionError, ValueError, LookupError)) as cm:
            ai.api_get(path, False)
        return cm.exception

    def test_encodings_and_segments(self):
        refused = ("/api/dcf/DEMO3%2Fcases", "/api/dcf/DEMO3%2fcases", "/api/dcf/DEMO3/cases/", "/api/dcf//DEMO3//cases",
                   "/api//ledger", "/api/ledger/", "/api/%6Cedger", "/api/%6c%65dger", "/API/LEDGER", "/api/Ledger",
                   "/api/PLAN/saved", "/api/plan/SAVED", "/api/ledger#frag", " /api/ledger ", "/api/paper?x=1",
                   "/api/cix/saved?path=/api/fin/PETR4")
        for p in refused:
            self.assertIsInstance(self._refused(p), PermissionError, p)
        rejected = ("/api/./ledger", "/api/fin/../ledger", "/api/fin/%2e%2e/ledger", "/api/fin/.%2E/ledger",
                    "/api/%256Cedger", "/api/dcf/DEMO3%252Fcases", "/api/fin/PETR4%3F/api/ledger",
                    "/api/fin/PETR4%23/api/ledger", "/api/ledger%00", "/api/dcf/DEMO3/cases%0A", "/api/led%20ger",
                    "/api\\ledger", "//evil.example/api/ledger", "https://evil.example/api/ledger", "api/ledger",
                    "%2Fapi%2Fledger", "/api/%ff%fe")
        for p in rejected:
            self.assertIsInstance(self._refused(p), ValueError, p)

    def test_query_string_does_not_change_the_route(self):
        self.assertEqual(X.normalize("/api/markets/hours?next=/api/ledger&x=%2Fapi%2Fledger")[0], "/api/markets/hours")
        self.assertIsNone(ai.route_allowed("/api/markets/hours?next=/api/ledger", {}, False))
        out = ai.api_get("/api/markets/hours?next=/api/ledger", False)
        self.assertNotIn(SECRET, json.dumps(out, default=str))


class ToolsWithSyntheticData(unittest.TestCase):
    """The audit probe (A02): a synthetic DCF case read through the tools that feed the model."""

    def setUp(self):
        conn = dcf._db()
        conn.execute("INSERT INTO dcf_case (ticker, name, version, assumptions_json, created_at) VALUES (?,?,?,?,?)",
                     ("DEMO3", SECRET, 1, json.dumps({"probe": SECRET}), "2026-11-09"))
        conn.commit()
        from personalbb_worker import alerts, customindex, decisions, drawings, kvcache, paper, plan, salt, snapshots, thesis
        for make in (plan.cases._db, customindex.cases._db, paper._db, ai._db, thesis._db, decisions._db, drawings._db,
                     snapshots._db, salt._db, alerts._db):
            make()
        store.db().execute(kvcache.ACCESS_TABLE)
        for k, v in (("geqs:saved", SECRET), ("alerts:cvm", SECRET), ("algo:v1:abc", SECRET), ("ai:settings", "{}"),
                     ("zzunknown:x", SECRET), ("vtgt:res:v1:x", SECRET), ("sgs:432", "1|2|3")):
            store.kv_set(k, v)

    def tearDown(self):
        conn = store.db()
        conn.execute("DELETE FROM dcf_case WHERE name=?", (SECRET,))
        for k in ("geqs:saved", "alerts:cvm", "algo:v1:abc", "zzunknown:x", "vtgt:res:v1:x", "sgs:432"):
            conn.execute("DELETE FROM kv WHERE k=?", (k,))
        conn.execute("DROP TABLE IF EXISTS zz_unclassified_probe")
        conn.commit()

    def test_api_get_and_exec_tool(self):
        with self.assertRaises(PermissionError):
            ai.api_get("/api/dcf/DEMO3/cases", False)
        res, ev = ai._exec_tool({"name": "api_get", "id": "t1", "input": {"path": "/api/dcf/DEMO3/cases"}},
                                {"allow_portfolio": False}, 1)
        self.assertTrue(res.get("is_error"))
        self.assertNotIn(SECRET, json.dumps(res))
        self.assertFalse(ev["ok"])
        self.assertIn(SECRET, json.dumps(ai.api_get("/api/dcf/DEMO3/cases", True)))  # with the user's permission

    def test_sql_refuses_personal_tables_by_any_spelling(self):
        tricks = ("SELECT * FROM dcf_case", "SELECT count(*) FROM dcf_case", 'SELECT name FROM "DCF_CASE"',
                  "SELECT name FROM main.dcf_case", "SELECT name FROM [dcf_case]",
                  "WITH c AS (SELECT name FROM dcf_case) SELECT * FROM c",
                  "SELECT (SELECT name FROM dcf_case LIMIT 1) AS x",
                  "SELECT 1 WHERE EXISTS (SELECT 1 FROM dcf_case WHERE name LIKE 'SYN%')",
                  "SELECT x FROM (SELECT assumptions_json AS x FROM dcf_case)",
                  "SELECT name FROM price_bar JOIN dcf_case ON 1=1",
                  "SELECT ticker FROM price_bar UNION SELECT name FROM dcf_case")
        for sql in tricks:
            with self.assertRaises(PermissionError, msg=sql) as cm:
                ai.run_sql(sql, 10, False)
            self.assertIn("dcf_case", str(cm.exception).lower(), sql)
        for t in ("plan_case", "cix_def", "paper_order", "ledger_txn", "thesis", "decision", "chart_drawing",
                  "snapshot", "salt_rule", "alert_watch"):
            store.db().execute(f"SELECT 1 FROM {t} LIMIT 0")  # the table exists here
            with self.assertRaises(PermissionError, msg=t):
                ai.run_sql(f"SELECT * FROM {t}", 10, False)
        with self.assertRaises((PermissionError, ValueError)):  # PRAGMA table functions stay denied
            ai.run_sql("SELECT name FROM pragma_table_info('dcf_case')", 10, False)
        schema = ai.run_sql("SELECT name, sql FROM sqlite_master WHERE name='dcf_case'", 10, False)
        self.assertNotIn(SECRET, json.dumps(schema))  # the schema is public, the rows are not
        out = ai.run_sql("SELECT name FROM dcf_case", 10, True)
        self.assertIn(SECRET, json.dumps(out))  # with the user's permission
        self.assertEqual(ai.run_sql("SELECT 1 AS one", 10, False)["rows"], [[1]])
        self.assertEqual(ai.run_sql("SELECT count(*) FROM price_bar", 10, False)["row_count"], 1)

    def test_sql_never_and_unclassified(self):
        store.db().execute("CREATE TABLE IF NOT EXISTS zz_unclassified_probe (x)")
        store.db().execute("INSERT INTO zz_unclassified_probe VALUES (?)", (SECRET,))
        store.db().commit()
        for allow in (False, True):
            with self.assertRaises(PermissionError) as cm:
                ai.run_sql("SELECT x FROM zz_unclassified_probe", 10, allow)
            self.assertIn("sem classificação", str(cm.exception))
            for t in ("ai_conv", "ai_usage", "kv_access"):
                with self.assertRaises(PermissionError, msg=(t, allow)):
                    ai.run_sql(f"SELECT * FROM {t}", 10, allow)
            with self.assertRaises((PermissionError, ValueError)):
                ai.run_sql("SELECT * FROM kv", 10, allow)

    def test_kv_public_keeps_only_allowed_namespaces(self):
        def keys(allow):
            names = ("geqs:saved", "alerts:cvm", "algo:v1:abc", "vtgt:res:v1:x", "ai:settings", "zzunknown:x", "sgs:432")
            out = ai.run_sql("SELECT k FROM kv_public WHERE k IN (%s)" % ",".join(f"'{k}'" for k in names), 300, allow)
            return {r[0] for r in out["rows"]}
        closed, opened = keys(False), keys(True)
        self.assertIn("sgs:432", closed)
        for k in ("geqs:saved", "alerts:cvm", "algo:v1:abc", "vtgt:res:v1:x"):
            self.assertNotIn(k, closed)
            self.assertIn(k, opened)
        for k in ("ai:settings", "zzunknown:x"):
            self.assertNotIn(k, closed)
            self.assertNotIn(k, opened)
        with self.assertRaises(ValueError):  # the key filter is not callable from the statement
            ai.run_sql("SELECT pbb_kv_key_ok(k) FROM kv_public", 10, False)
        from personalbb_worker import ql  # the user's own QL console keeps the plain filter
        self.assertIn("geqs:saved", {r[0] for r in ql.run("SELECT k FROM kv_public WHERE k='geqs:saved'")["rows"]})

    def test_full_text_tables_follow_plain_ql(self):
        from personalbb_worker import nse, ql
        if not nse.fts_available():
            self.skipTest("SQLite build without FTS5")
        nse._db()
        self.assertEqual(ai.run_sql("SELECT count(*) FROM nse_doc", 10, False)["row_count"], 1)
        sql = "SELECT count(*) FROM nse_fts WHERE nse_fts MATCH 'petrobras'"
        try:  # whatever QL itself does with an FTS5 MATCH, the exposure policy (shadow tables classified) adds no refusal
            plain = ql.run(sql, 10)["rows"]
        except ValueError:
            plain = None
        if plain is None:
            with self.assertRaises(ValueError) as cm:
                ai.run_sql(sql, 10, False)
            self.assertNotIsInstance(cm.exception, PermissionError)
        else:
            self.assertEqual(ai.run_sql(sql, 10, False)["rows"], plain)


class Normalize(unittest.TestCase):
    def test_canonical_form(self):
        self.assertEqual(X.normalize("/api//dcf/PETR4/cases/?a=1&b=%2F"), ("/api/dcf/PETR4/cases", {"a": "1", "b": "/"}))
        self.assertEqual(X.normalize("/api/series/SGS%3A432")[0], "/api/series/SGS:432")
        self.assertEqual(X.normalize("/api/security/%5EBVSP")[0], "/api/security/^BVSP")

    def test_kv_namespaces(self):
        self.assertEqual(X.kv_class("geqs:saved"), X.PERSONAL)
        self.assertEqual(X.kv_class("geqs:abc123"), X.PUBLIC)
        self.assertEqual(X.kv_class("geqs"), X.PUBLIC)
        self.assertEqual(X.kv_class("geqssaved"), None)
        self.assertEqual(X.kv_class("ai:docsum:x"), X.NEVER)
        self.assertIsNone(X.kv_class("nonsense:1"))


if __name__ == "__main__":
    unittest.main()
