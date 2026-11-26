"""ASK exposure policy, round 3 (G2 privacy review of 31b87c6): the watch lists must not reach ASK without the opt-in,
nor the MCP bridge, through the NSE index — the ALRT log, the SEC submissions ALRT re-fetched per watched US ticker,
nse_state, the documents the viewer fetched (ERN fetches every W-list company's calendar), and an index built before
the fix, before anything rebuilt it (or written by an older worker) — nor through the viewer's stamps (kv doc:,
/api/doc) and RATG/TRNS AI readings; a model call without the opt-in reads and writes no viewer history and sees no
ERN AI extraction (/api/doc, ERN, ERNM, MCP included).
BRDTH / DVDCAL caches are personal; NEWS drops the user's source toggles; forced refreshes of BRDTH and NSE stats are
side-effect jobs. Synthetic rows only, no network, no model."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import hashlib
import json
import sqlite3
import threading
import unittest
import urllib.parse
from datetime import date
from unittest import mock

from personalbb_worker import ai, ai_exposure as X, alerts, config, docviewer, events, mcp, newsfeed, nse, store

CVM_KEY = "CVM:WLQ-1:1"
SEC_KEY = "SEC:WLQ-0000099999-26-000001"
DOC_URL = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=WLQDOC-7"
DOC_HTML = (b"<html><head><title>Calendario de Eventos Corporativos Wlqzcorp</title></head><body><p>Calendario anual da "
            b"Wlqzcorp: assembleia em abril.</p></body></html>")
DOC_SHA = hashlib.sha256(DOC_HTML).hexdigest()


def _leaks(x) -> bool:
    s = json.dumps(x, ensure_ascii=False, default=str).lower()
    return "wlq" in s or "99999" in s


def _in_thread(fn):
    """Run fn on a new thread (its own store connection, as the worker's boot thread has)."""
    err = []

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001
            err.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join(60)
    if err:
        raise err[0]


class NseWatchList(unittest.TestCase):
    def setUp(self):
        alerts._db()
        nse._db()
        conn = store.db()
        conn.execute("INSERT OR REPLACE INTO alert_watch(ticker, market, added_at) VALUES "
                     "('WLQZ3','CVM','2026-11-10'), ('WLQU.US','SEC','2026-11-10')")
        cols = ("key, entity, ticker, company, source, category, type, subject, filed, filed_date, link, version, importance, "
                "first_seen_at")
        conn.execute(f"INSERT OR REPLACE INTO alert_item({cols}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (CVM_KEY, "CVM:99777", "WLQZ3", "WLQZCORP S.A.", "CVM", "Fato Relevante", "", "Fato relevante da Wlqzcorp",
                      "2026-11-01T10:00:00Z", "2026-11-01",
                      "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=WLQ-1", "1", "high", "2026-11-01"))
        conn.execute(f"INSERT OR REPLACE INTO alert_item({cols}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (SEC_KEY, "SEC:99999", "WLQU.US", "WLQU HOLDINGS", "SEC", "8-K", "8-K", "Fato item 2.02 Results of operations",
                      "2026-11-02T10:00:00Z", "2026-11-02", "https://www.sec.gov/Archives/edgar/data/99999/x/wlqu8k.htm", "1",
                      "high", "2026-11-02"))
        conn.commit()
        # the submissions file where ALRT's cached_file used to put it for a watched US ticker
        self.sub = config.DATA_DIR / "raw" / "sec_edgar" / "submissions_99999.json"
        self.sub.parent.mkdir(parents=True, exist_ok=True)
        self.sub.write_text(json.dumps({
            "cik": "99999", "name": "WLQU HOLDINGS", "tickers": ["WLQU"],
            "filings": {"recent": {"form": ["10-K"], "filingDate": ["2026-10-01"], "accessionNumber": ["0000099999-26-000009"],
                                   "primaryDocument": ["wlqu10k.htm"], "items": [""],
                                   "primaryDocDescription": ["Fato annual report"], "reportDate": [""]}}}), "utf-8")
        # a calendar the viewer fetched (as ERN does for every W-list company), stamped like docviewer.fetch
        (config.DATA_DIR / "docs").mkdir(parents=True, exist_ok=True)
        (config.DATA_DIR / "docs" / f"{DOC_SHA}.html").write_bytes(DOC_HTML)
        store.kv_set(f"doc:{DOC_URL}", json.dumps({
            "url": DOC_URL, "source": "CVM", "sha256": DOC_SHA, "kind": "html", "size": len(DOC_HTML),
            "fetched_at": "2026-11-03T09:00:00+00:00", "checked_at": "2026-11-04T09:00:00+00:00",
            "first_sha256": DOC_SHA, "changed": False}))
        nse.refresh(force=True)

    def tearDown(self):
        self.sub.unlink(missing_ok=True)
        conn = store.db()
        conn.execute("DELETE FROM alert_item WHERE key IN (?, ?)", (CVM_KEY, SEC_KEY))
        conn.execute("DELETE FROM alert_watch WHERE ticker IN ('WLQZ3', 'WLQU.US')")
        conn.execute("DELETE FROM kv WHERE k=?", (f"doc:{DOC_URL}",))
        conn.commit()
        _in_thread(nse.boot)  # a test that left a stale index behind: dropped like at worker boot
        nse.refresh(force=True)

    # ---------------------------------------------------------------- the current index

    def test_public_index_tables_hold_no_watch_list(self):
        self.assertIsNone(store.one("SELECT 1 AS x FROM nse_doc WHERE key IN (?, ?) OR tickers LIKE '%WLQ%' "
                                    "OR title LIKE '%Wlq%' OR link LIKE '%/99999/%' OR source='doc'", (CVM_KEY, SEC_KEY)))
        self.assertIsNone(store.one("SELECT 1 AS x FROM nse_state WHERE src LIKE 'sec:%' OR src LIKE '%99999%'"))
        for sql in ("SELECT * FROM nse_doc", "SELECT * FROM nse_doc WHERE source IN ('sec', 'doc')"):
            self.assertFalse(_leaks(ai.run_sql(sql, 300, False)), sql)
        try:
            fts = ai.run_sql("SELECT title, body, tags FROM nse_fts", 300, False)
        except ValueError as e:  # whatever QL does with the FTS table, it is not a policy refusal
            self.assertNotIsInstance(e, PermissionError)
        else:
            self.assertFalse(_leaks(fts))
        for table in ("nse_state", "nse_pdoc", "nse_pfts", "nse_pfts_data"):
            with self.assertRaises(PermissionError, msg=table):
                ai.run_sql(f"SELECT * FROM {table}", 10, False)
        self.assertEqual(X.table_class("nse_state"), X.NEVER)

    def test_api_nse_without_permission_never_shows_the_personal_partition(self):
        for path in ("/api/nse?q=fato", "/api/nse?q=fato&personal=1", "/api/nse?q=wlqzcorp&personal=1",
                     "/api/nse?q=results&source=sec&personal=1", "/api/nse?q=fato&ticker=WLQU&personal=1",
                     "/api/nse?q=calendario&source=doc", "/api/nse?q=calendario&source=doc&personal=1"):
            out = ai.api_get(path, False, True)
            self.assertNotIn("personal", out, path)
            self.assertNotIn("personal", out["stats"], path)
            self.assertFalse(_leaks(out["items"]), path)
            self.assertFalse(_leaks({k: v for k, v in out.items() if k not in ("query", "terms")}), path)  # bar its own query
        for path in ("/api/nse/stats", "/api/nse/stats?personal=1"):
            out = ai.api_get(path, False, True)
            self.assertNotIn("personal", out, path)
            self.assertEqual(next(s for s in out["sources"] if s["id"] == "doc")["docs"], 0)
        # the public part is the same whether the personal partition was asked for or not (no count or page trace)
        a = nse.h_search({"q": "fato"})
        b = nse.h_search({"q": "fato", "personal": "1"})
        self.assertEqual((a["total"], a["items"]), (b["total"], b["items"]))

    def test_without_permission_the_personal_query_never_runs(self):
        for allow, expect in ((False, False), (True, True)):
            with mock.patch.object(nse, "search", wraps=nse.search) as spy, \
                    mock.patch.object(nse, "stats", wraps=nse.stats) as st:
                ai.api_get("/api/nse?q=fato&personal=1", allow, True)
                ai.api_get("/api/nse/stats?personal=1", allow, True)
            self.assertEqual(spy.call_args.kwargs["personal"], expect)
            self.assertIn(mock.call(personal=expect), st.call_args_list)
            self.assertEqual(X.strip_query(r"^/api/nse$", {"q": "x", "personal": "1"}, allow),
                             {"q": "x", "personal": "1"} if allow else {"q": "x"})

    def test_mcp_news_search_never_shows_the_personal_partition(self):
        self.assertIn("news_search", [p["tool"] for p in mcp.catalogue()["pinned"]])  # still a pinned, public tool
        for path in ("/api/nse?q=fato&personal=1", "/api/nse?q=wlqu&personal=1", "/api/nse?q=calendario&source=doc",
                     "/api/nse?q=calendario&source=doc&personal=1"):
            out = mcp.h_get({"path": path})
            self.assertTrue(out["ok"])
            d = json.loads(out["text"])
            self.assertNotIn("personal", d, path)
            self.assertFalse(_leaks({k: v for k, v in d.items() if k not in ("query", "terms")}), path)

    def test_the_user_still_finds_them(self):
        ui = nse.h_search({"q": "fato", "personal": "1"})  # the NSE panel asks for personal=1
        got = {i["key"]: i for i in ui["personal"]["items"]}
        self.assertEqual(set(got), {CVM_KEY, SEC_KEY})
        self.assertEqual(ui["personal"]["total"], 2)
        self.assertTrue(all(i["alert"] and i["personal"] for i in got.values()))
        self.assertEqual(got[SEC_KEY]["tickers"], ["WLQU.US"])
        self.assertEqual(got[CVM_KEY]["source"], "cvm")
        self.assertEqual(nse.h_search({"q": "fato", "personal": "1", "source": "sec"})["personal"]["total"], 1)
        self.assertEqual(nse.h_search({"q": "fato", "personal": "1", "ticker": "WLQU"})["personal"]["total"], 1)
        self.assertNotIn("personal", nse.h_search({"q": "fato", "personal": "1", "offset": "100"}))  # first page only
        self.assertNotIn("personal", nse.h_search({"q": "fato"}))
        docs = nse.h_search({"q": "calendario", "source": "doc", "personal": "1"})["personal"]["items"]
        self.assertEqual([(i["key"], i["source"], i["alert"]) for i in docs], [(f"doc:{DOC_URL}", "doc", False)])
        self.assertEqual(nse.h_stats({"personal": "1"})["personal"].get("doc"), 1)
        # ASK with the user's permission
        out = ai.api_get("/api/nse?q=fato&personal=1", True, True)
        self.assertEqual({i["key"] for i in out["personal"]["items"]}, {CVM_KEY, SEC_KEY})
        keys = {r[0] for r in ai.run_sql("SELECT key FROM nse_pdoc", 300, True)["rows"]}
        self.assertTrue({CVM_KEY, SEC_KEY, f"doc:{DOC_URL}"} <= keys)

    def test_the_partition_mirrors_the_alert_log_and_the_viewer(self):
        store.db().execute("UPDATE alert_item SET hidden=1 WHERE key=?", (CVM_KEY,))
        store.db().execute("DELETE FROM kv WHERE k=?", (f"doc:{DOC_URL}",))
        store.db().commit()
        nse.refresh(force=True)
        self.assertEqual({i["key"] for i in nse.h_search({"q": "fato", "personal": "1"})["personal"]["items"]}, {SEC_KEY})
        self.assertIsNone(store.one("SELECT 1 AS x FROM nse_pdoc WHERE key IN (?, ?)", (CVM_KEY, f"doc:{DOC_URL}")))

    # ---------------------------------------------------------------- an index built before the fix

    def _make_v1(self):
        """The database as the previous version left it: watch-list rows in the public tables, index version 1."""
        conn = store.db()
        conn.execute("INSERT OR REPLACE INTO nse_doc(key, source, date, title, body, tags, link, tickers, sig) VALUES "
                     "('SEC:WLQ-legacy', 'sec', '2026-01-01', 'Legacy WLQU 8-K', '', 'WLQU', 'x', ' WLQU.US ', 's'), "
                     "('CVM:WLQ-legacy:1', 'cvm', '2026-01-01', 'Fato Wlqzcorp', '', 'WLQZ3', 'y', ' WLQZ3 ', 's')")
        conn.execute("INSERT OR REPLACE INTO nse_state(src, version, indexed_at, n) VALUES ('sec:submissions_99999.json', 'v', 't', 1)")
        conn.execute("UPDATE nse_state SET version='1' WHERE src='_index'")
        conn.commit()

    def _assert_stale_index_is_not_served(self):
        self.assertFalse(nse.index_current())
        for sql in ("SELECT key, tickers FROM nse_doc", "SELECT * FROM nse_fts_data", "SELECT * FROM nse_state",
                    "SELECT title FROM nse_fts"):
            try:
                out = ai.run_sql(sql, 50, False)
            except PermissionError as e:
                if "nse_state" not in sql:  # nse_state is never-class anyway
                    self.assertIn("versão antiga", str(e), sql)
                continue
            self.fail(f"served from a stale index: {sql} -> {out}")
        self.assertIn("versão antiga", X.table_reason("nse_doc"))
        self.assertFalse(X.table_allowed("nse_doc", True))  # not even with the opt-in
        from personalbb_worker import aidocs, ql
        listing = aidocs.sql_schema_text(ql.schema(counts=False), True)
        self.assertNotIn("nse_doc(", listing)  # the plain-language SQL schema does not name it either

    def test_a_stale_index_is_refused_before_any_nse_call_and_dropped_at_boot(self):
        self._make_v1()
        self._assert_stale_index_is_not_served()
        _in_thread(nse.boot)  # worker boot, writable database: dropped now (the rebuild stays lazy)
        self.assertTrue(nse.index_current())
        rows = ai.run_sql("SELECT key, tickers FROM nse_doc", 300, False)
        self.assertFalse(_leaks(rows))
        self.assertIsNone(store.one("SELECT 1 AS x FROM nse_state WHERE src LIKE 'sec:%'"))
        nse.refresh(force=True)
        self.assertEqual(nse.h_search({"q": "fato", "personal": "1"})["personal"]["total"], 2)  # rebuilt from the log

    def test_a_stale_index_on_a_read_only_database_stays_refused(self):
        self._make_v1()
        path = store._DB_PATH.as_posix()

        def ro_boot():
            ro = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            ro.row_factory = sqlite3.Row
            try:
                with mock.patch.object(nse.store, "db", return_value=ro):
                    nse.boot()  # cannot drop: logged, boot goes on
            finally:
                ro.close()
        _in_thread(ro_boot)
        self.assertIn("readonly", (nse._state["last_error"] or "").lower().replace(" ", "").replace("-", ""))
        self._assert_stale_index_is_not_served()
        nse._ready.clear()  # ids of closed connections: a new one may get the same address and look already created
        with mock.patch.object(nse, "_create", side_effect=sqlite3.OperationalError("disk I/O error")):
            _in_thread(nse.boot)  # any other failure: same
        self._assert_stale_index_is_not_served()


class ViewerHistory(unittest.TestCase):
    """The document viewer's stamps say what the user read and when: kv doc: and /api/doc's history fields."""

    def setUp(self):
        (config.DATA_DIR / "docs").mkdir(parents=True, exist_ok=True)
        (config.DATA_DIR / "docs" / f"{DOC_SHA}.html").write_bytes(DOC_HTML)
        store.kv_set(f"doc:{DOC_URL}", json.dumps({
            "url": DOC_URL, "source": "CVM", "sha256": DOC_SHA, "kind": "html", "size": len(DOC_HTML),
            "fetched_at": "2026-11-03T09:00:00+00:00", "checked_at": "2026-11-04T09:00:00+00:00",
            "first_sha256": DOC_SHA, "changed": False}))

    def tearDown(self):
        store.db().execute("DELETE FROM kv WHERE k=?", (f"doc:{DOC_URL}",))
        store.db().commit()

    def test_doc_stamps_are_personal_in_kv(self):
        sql = "SELECT k FROM kv_public WHERE k LIKE 'doc:%'"
        self.assertEqual(ai.run_sql(sql, 300, False)["rows"], [])
        self.assertIn(f"doc:{DOC_URL}", [r[0] for r in ai.run_sql(sql, 300, True)["rows"]])
        for k in ("doc:https://x", "ern:cal:3:abc", "ern:calai:best:abc", "ern:calai:3:m:abc", "ipe:ai:2:rating:https://x"):
            self.assertEqual(X.kv_class(k), X.PERSONAL, k)

    def test_api_doc_drops_the_history_fields_without_permission(self):
        path = "/api/doc?url=" + urllib.parse.quote(DOC_URL, safe="")
        with mock.patch.object(docviewer, "get_bytes", return_value=DOC_HTML):  # history-free: downloaded now (offline here)
            out = ai.api_get(path, False, True)
        self.assertEqual((out["sha256"], out["kind"]), (DOC_SHA, "html"))
        for k in ("fetched_at", "checked_at", "first_sha256", "changed"):
            self.assertNotIn(k, out)
        self.assertEqual(ai.api_get(path, True, True)["fetched_at"], "2026-11-03T09:00:00+00:00")

    def test_ratg_trns_drop_the_users_ai_readings(self):
        for pattern in (r"^/api/ratg/([A-Za-z0-9.\-]+)$", r"^/api/trns/([A-Za-z0-9.\-]+)$"):
            out = {"items": [{"link": "a", "ai": {"generated_at": "2026-11-01", "model": "m"}}, {"link": "b", "ai": None}],
                   "counts": {}}
            red = X.redact(pattern, out, False)
            self.assertEqual([i["ai"] for i in red["items"]], [None, None])
            self.assertEqual(X.redact(pattern, out, True), out)


class CachesAndToggles(unittest.TestCase):
    def test_brdth_and_dvdcal_kv_need_permission(self):
        rows = {"brdth:zzprobe": json.dumps({"ZZW1": {"full": 1}}), "dvdcal:ZZW1": "{}", "sgs:432": "1|2|3"}
        for k, v in rows.items():
            store.kv_set(k, v)
        try:
            def keys(allow):
                sql = "SELECT k FROM kv_public WHERE k IN (%s)" % ",".join(f"'{k}'" for k in rows)
                return {r[0] for r in ai.run_sql(sql, 300, allow)["rows"]}
            self.assertEqual(keys(False), {"sgs:432"})
            self.assertEqual(keys(True), set(rows))
            self.assertEqual(X.kv_class("brdth:state"), X.PERSONAL)
            self.assertEqual(X.kv_class("dvdcal:PETR4"), X.PERSONAL)
        finally:
            for k in rows:
                store.db().execute("DELETE FROM kv WHERE k=?", (k,))
            store.db().commit()

    def test_news_drops_the_source_toggles_without_permission(self):
        newsfeed._db()
        sid = newsfeed.SOURCES[0][0]
        newsfeed.set_enabled(sid, False)
        try:
            out = ai.api_get("/api/news", False, True)
            self.assertTrue(out["sources"])
            for s in out["sources"]:
                self.assertEqual([k for k in s if k in ("enabled", "last_ok", "last_error", "last_count", "last_polled_at")], [])
            self.assertEqual(out["publishers"], sorted({s[1] for s in newsfeed.SOURCES}))  # the catalogue, not the toggles
            mine = ai.api_get("/api/news", True, True)
            self.assertFalse(next(s for s in mine["sources"] if s["id"] == sid)["enabled"])
            pub = newsfeed.SOURCE_BY_ID[sid][1]
            if sum(1 for s in newsfeed.SOURCES if s[1] == pub) == 1:  # the UI's list follows the toggles
                self.assertNotIn(pub, mine["publishers"])
        finally:
            newsfeed.set_enabled(sid, True)

    def test_news_redact_leaves_other_shapes_alone(self):
        f = X.REDACT[r"^/api/news$"]
        other = {"items": [{"subject": "x"}], "meta": {"source": "Finnhub"}}
        self.assertEqual(f(other), other)

    def test_forced_refreshes_are_side_effect_jobs(self):
        for pattern in (r"^/api/breadth$", r"^/api/nse/stats$"):
            for allow in (False, True):
                self.assertIn("efeito colateral", X.route_reason(pattern, {"refresh": "1"}, allow) or "", pattern)
                self.assertIsNone(X.route_reason(pattern, {}, allow), pattern)
                self.assertIsNone(X.route_reason(pattern, {"refresh": "0"}, allow), pattern)
        with self.assertRaises(PermissionError):
            ai.api_get("/api/nse/stats?refresh=1", True)

    def test_strip_entries_are_registered_routes(self):
        from personalbb_worker import app
        registered = {p for p, _ in app.ROUTES_GET}
        self.assertEqual([p for p in X.STRIP_UNLESS_PERSONAL if p not in registered], [])


class AlrtCacheFile(unittest.TestCase):
    def test_alrt_keeps_its_own_submissions_file(self):
        seen = []

        def fake_cached_file(url, source, name, ttl, headers=None):
            seen.append(name)
            raise alerts.SourceError(source, "offline (test)")
        alerts._db()
        store.db().execute("INSERT OR REPLACE INTO alert_watch(ticker, market, added_at) VALUES ('ZZAL.US','SEC','t')")
        store.db().commit()
        try:
            with mock.patch.object(alerts, "cached_file", fake_cached_file), \
                    mock.patch.object(alerts, "_cik", return_value={"cik": 424242, "name": "ZZAL"}), \
                    mock.patch.object(alerts.edgar, "_headers", return_value={}):
                alerts.scan_sec(force=True)
        finally:
            store.db().execute("DELETE FROM alert_watch WHERE ticker='ZZAL.US'")
            store.db().commit()
        self.assertIn("alrt_submissions_424242.json", seen)
        self.assertNotIn("submissions_424242.json", seen)


class OlderWorkers(unittest.TestCase):
    """Round 3 (a): a worker from before the fix must not write the NSE index again — read-only when it knows the
    schema_capability check (MIN_WRITER), and its rows recognised by content when it is older than that."""

    def setUp(self):
        nse._db()

    def tearDown(self):
        _in_thread(nse.boot)

    def test_nse_v1_workers_open_the_database_read_only(self):
        from personalbb_worker import schema
        self.assertEqual(schema.MIN_WRITER["nse"], 2)
        self.assertLessEqual(schema.MIN_WRITER["nse"], schema.CAPABILITIES["nse"])  # this worker never locks itself out
        rows = {n: (v, mw) for n, (v, mw, _) in schema.wanted_rows("t").items()}
        self.assertEqual(rows["nse"], (schema.CAPABILITIES["nse"], 2))
        steps = 10 ** 6  # the central version is not what this test is about
        self.assertTrue(schema.assess(0, steps, schema.APPLICATION_ID, rows)["writable"])
        with mock.patch.dict(schema.CAPABILITIES, {"nse": 1}):  # a worker of the 31b87c6 era
            older = schema.assess(0, steps, schema.APPLICATION_ID, rows)
        self.assertFalse(older["writable"])
        self.assertEqual(older["state"], "newer")
        self.assertTrue(any("nse" in r for r in older["reasons"]))

    def test_rows_only_an_older_version_writes_make_the_index_stale(self):
        cases = ("INSERT INTO nse_doc(key, source, date, title, body, tags, link, tickers, sig) VALUES "
                 "('doc:https://x/WLQ', 'doc', '2026-01-01', 'Calendario Wlqzcorp', '', '', 'https://x/WLQ', ' WLQZ3 ', 's')",
                 "INSERT INTO nse_doc(key, source, date, title, body, tags, link, tickers, sig) VALUES "
                 "('SEC:WLQ-old', 'sec', '2026-01-01', 'WLQU 8-K', '', '', 'y', ' WLQU.US ', 's')",
                 "INSERT INTO nse_state(src, version, indexed_at, n) VALUES ('alert', '7', 't', 1)",
                 "INSERT INTO nse_state(src, version, indexed_at, n) VALUES ('sec:submissions_99999.json', 'v', 't', 1)")
        for sql in cases:
            store.db().execute(sql)
            store.db().commit()
            self.assertEqual(store.one("SELECT version FROM nse_state WHERE src='_index'")["version"], nse.INDEX_VERSION)
            self.assertFalse(nse.index_current(), sql)  # the version row says current: the content says otherwise
            with self.assertRaises(PermissionError, msg=sql):
                ai.run_sql("SELECT key, tickers FROM nse_doc", 50, False)
            _in_thread(nse.boot)  # dropped at boot
            self.assertTrue(nse.index_current(), sql)
            self.assertFalse(_leaks(ai.run_sql("SELECT key, tickers, title FROM nse_doc", 300, False)), sql)
        store.db().execute(cases[0])  # written while this worker runs: the next refresh starts over
        store.db().commit()
        nse.refresh(force=True)
        self.assertTrue(nse.index_current())
        self.assertIsNone(store.one("SELECT 1 AS x FROM nse_doc WHERE source='doc'"))

    def test_search_drops_rows_an_older_worker_writes_while_this_one_runs(self):
        # this connection was already checked (setUp): an older worker beside this one writes its rows afterwards
        store.db().execute("INSERT INTO nse_doc(key, source, date, title, body, tags, link, tickers, sig) VALUES "
                           "('SEC:WLQ-late', 'sec', '2026-01-01', 'Wlqzcorp 8-K', '', '', 'y', ' WLQU.US ', 's')")
        store.db().commit()
        out = nse.search("Wlqzcorp", auto_refresh=False)
        self.assertEqual(out["total"], 0)
        self.assertFalse(_leaks(out["items"]))  # (the query itself echoes the search term)
        self.assertTrue(nse.index_current())
        store.db().execute("INSERT INTO nse_state(src, version, indexed_at, n) VALUES ('alert', '7', 't', 1)")
        store.db().commit()
        self.assertNotIn("sec", {s["id"] for s in nse.stats()["sources"] if s["docs"]})
        self.assertTrue(nse.index_current())  # stats() dropped it too


CAL_URL = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=WLQCAL-1"
CAL_HTML = b"<html><body><p>Wlqzcorp: documento sem datas legiveis.</p></body></html>"
CAL_SHA = hashlib.sha256(CAL_HTML).hexdigest()
AI_EVENT = {"date": "2099-03-15", "kind": "DFP", "label": "Resultado 4T (extraido por IA)"}


class HistoryFree(unittest.TestCase):
    """Round 3 (c) + F1: without the user's permission a model / MCP call neither reads nor writes the viewer cache and
    history, nor sees the AI extractions the user ran in ERN."""

    def setUp(self):
        (config.DATA_DIR / "docs").mkdir(parents=True, exist_ok=True)
        for sha, body in ((DOC_SHA, DOC_HTML), (CAL_SHA, CAL_HTML)):
            (config.DATA_DIR / "docs" / f"{sha}.html").write_bytes(body)
        self.stamps = {}
        for url, sha, body in ((DOC_URL, DOC_SHA, DOC_HTML), (CAL_URL, CAL_SHA, CAL_HTML)):
            self.stamps[url] = json.dumps({"url": url, "source": "CVM", "sha256": sha, "kind": "html", "size": len(body),
                                           "fetched_at": "2026-11-03T09:00:00+00:00", "checked_at": "2026-11-04T09:00:00+00:00",
                                           "first_sha256": sha, "changed": False})
            store.kv_set(f"doc:{url}", self.stamps[url])
        # the user ran ERN's "Extrair com IA" on the calendar (the text has no readable dates)
        store.kv_set(f"ern:calai:best:{CAL_SHA}", json.dumps({"events": [AI_EVENT], "reference_year": 2099, "model": "m"}))
        self.served = []

        def fake_get_bytes(url, source, timeout=60, headers=None):
            self.served.append(url)
            return {DOC_URL: DOC_HTML, CAL_URL: CAL_HTML}.get(url, b"<html><body>novo documento</body></html>")
        p = mock.patch.object(docviewer, "get_bytes", fake_get_bytes)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'doc:https://www.rad.cvm.gov.br/%WLQ%' OR k LIKE 'ern:cal%' "
                     "OR k LIKE 'doc:https://www.rad.cvm.gov.br/%NOVO%'")
        conn.commit()

    def _history(self):
        files = sorted(p.name for p in (config.DATA_DIR / "docs").iterdir())
        kv = store.rows("SELECT k, v FROM kv WHERE k LIKE 'doc:%' OR k LIKE 'ern:cal%' ORDER BY k")
        return files, [(r["k"], r["v"]) for r in kv]

    def test_api_doc_without_permission_reads_and_writes_no_history(self):
        before = self._history()
        new_url = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=NOVO-1"
        for url in (DOC_URL, new_url):  # cached or not: always downloaded now (no cache hit), never stored
            path = "/api/doc?url=" + urllib.parse.quote(url, safe="")
            out = ai.api_get(path, False, True)
            self.assertEqual(self.served[-1], url)
            self.assertTrue(out.get("transient"))
            for k in ("fetched_at", "checked_at", "first_sha256", "changed"):
                self.assertNotIn(k, out)
            mcp_out = mcp.h_get({"path": path})
            self.assertTrue(mcp_out["ok"])
            self.assertEqual(self.served[-1], url)
        self.assertEqual(len(self.served), 4)
        self.assertEqual(self._history(), before)
        nse.refresh(force=True)
        self.assertIsNone(store.one("SELECT 1 AS x FROM nse_pdoc WHERE key LIKE '%NOVO-1%'"))
        # with the user's permission (and in the UI): the viewer as before — the cached stamp, no download
        n = len(self.served)
        self.assertEqual(ai.api_get("/api/doc?url=" + urllib.parse.quote(DOC_URL, safe=""), True, True)["fetched_at"],
                         "2026-11-03T09:00:00+00:00")
        self.assertEqual(docviewer.h_doc({"url": DOC_URL})["fetched_at"], "2026-11-03T09:00:00+00:00")
        self.assertEqual(len(self.served), n)
        self.assertFalse(X.history_free())  # only inside a model call

    def test_read_calendar_skips_the_users_ai_extraction(self):
        filing = {"link": CAL_URL, "ref_year": 2099}
        before = self._history()
        with X.model_call(False):
            res = events.read_calendar(filing)
        self.assertEqual((res["status"], res["events"], res["fetched_at"]), ("sem texto", [], None))
        self.assertNotIn("IA", res.get("parser") or "")
        self.assertEqual(self._history(), before)  # no viewer stamp, no ern:cal parse cache written
        mine = events.read_calendar(filing)  # the UI / ASK with permission: the user's extraction
        self.assertEqual(mine["status"], "ia")
        self.assertEqual(mine["events"], [AI_EVENT])

    def _ern_mocks(self):
        today = date.today()
        filing = {"link": CAL_URL, "ref_year": today.year, "version": 1, "delivered": f"{today.year}-01-10",
                  "protocol": "WLQCAL-1"}
        sec = {"ticker": "ZZWL3", "name": "Wlqzcorp", "market": "BR", "cd_cvm": "99777", "id": "BR:ZZWL3"}
        return [mock.patch.object(events, "_security", return_value=sec),
                mock.patch.object(events, "calendar_filings", return_value={"99777": [filing]}),
                mock.patch.object(events.cvm_events, "deliveries", return_value={}),
                mock.patch.object(events.cvm_events, "ipe", return_value={}),
                mock.patch.object(events, "b3_releases", return_value=[]),
                mock.patch.object(events, "_panel", side_effect=LookupError("sem preços (teste)"))]

    def test_ern_answers_for_the_model_show_no_ai_extraction(self):
        for p in self._ern_mocks():
            p.start()
            self.addCleanup(p.stop)
        before = self._history()
        for out in (ai.api_get("/api/ern/ZZWL3", False, True), json.loads(mcp.h_get({"path": "/api/ern/ZZWL3"})["text"])):
            cal = out["calendars"]
            self.assertEqual([c["status"] for c in cal], ["sem texto"])
            self.assertFalse(any("IA" in (c.get("parser") or "") for c in cal))
            self.assertNotIn("2099-03-15", json.dumps(out))
        for out in (ai.api_get("/api/ern?tickers=ZZWL3", False, True),
                    json.loads(mcp.h_get({"path": "/api/ern?tickers=ZZWL3"})["text"])):
            self.assertIn("Extrair com IA", out["warnings"]["ZZWL3"])  # as if no extraction had been run
            self.assertNotIn("2099-03-15", json.dumps(out))
        self.assertEqual(self._history(), before)  # the calendars were downloaded in the thread pool, never stored
        self.assertGreaterEqual(self.served.count(CAL_URL), 4)
        mine = ai.api_get("/api/ern/ZZWL3", True, True)  # with permission: the user's extraction, from the cache
        self.assertEqual([c["status"] for c in mine["calendars"]], ["ia"])
        self.assertNotIn("ZZWL3", ai.api_get("/api/ern?tickers=ZZWL3", True, True).get("warnings") or {})

    def test_ernm_reaches_ern_history_free(self):
        seen = []

        def spy(q, ticker):
            seen.append(X.history_free())
            raise LookupError("parado aqui (teste)")
        with mock.patch.object(events, "h_ern_ticker", spy):
            for call in (lambda: ai.api_get("/api/ernm/ZZWL3", False, True),
                         lambda: mcp.h_get({"path": "/api/ernm/ZZWL3"}),
                         lambda: ai.api_get("/api/ernm/ZZWL3", True, True)):
                with self.assertRaises(LookupError):
                    call()
        self.assertEqual(seen, [True, True, False])


if __name__ == "__main__":
    unittest.main()
