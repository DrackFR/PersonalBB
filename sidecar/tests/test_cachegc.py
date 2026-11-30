"""cachegc: LRU eviction of the raw cache over the limit with its protections (in flight, recently used, within
TTL, young temp files), leftovers, idle large kv cache rows, superseded brapi quotes, VACUUM, routes and poller."""

import _isolation  # noqa: F401

import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import cachegc, config, kvcache, net, store
from personalbb_worker.sources import brapi

DAY = 86400


def in_thread(fn):
    """Run fn in a new thread (its own store connection) and return its result or raise its exception."""
    out = {}

    def work():
        try:
            out["v"] = fn()
        except BaseException as e:  # noqa: BLE001
            out["e"] = e
        finally:
            conn = getattr(store._local, "conn", None)
            if conn is not None:
                conn.close()

    t = threading.Thread(target=work)
    t.start()
    t.join(30)
    if "e" in out:
        raise out["e"]
    return out["v"]


class RawCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="pbb_gc_"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.now = time.time()
        for p in (mock.patch.object(net, "raw_root", return_value=self.root),
                  mock.patch.object(config, "RAW_CACHE_MAX_BYTES", 1000)):
            p.start()
            self.addCleanup(p.stop)

    def put(self, rel: str, size: int, used_days_ago: float, fetched_days_ago: float | None = None,
            ttl: float | None = 3600, meta: bool = True) -> Path:
        """A cached file of `size` bytes last used N days ago, with a meta.json (fetched N days ago, given ttl)."""
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        if meta:
            fetched = self.now - (used_days_ago if fetched_days_ago is None else fetched_days_ago) * DAY
            m = {"url": "https://x.test", "source": "t", "fetched_epoch": fetched, "bytes": size}
            if ttl is not None:
                m["ttl"] = ttl
            mp = p.with_name(p.name + net.META_SUFFIX)
            mp.write_text(json.dumps(m))
            t = self.now - used_days_ago * DAY
            os.utime(mp, (t, t))
        t = self.now - used_days_ago * DAY
        os.utime(p, (t, t))
        return p

    def names(self) -> set:
        return {p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file()}


class RawEvictionTest(RawCase):
    def test_under_limit_nothing_evicted(self):
        self.put("cvm/a.zip", 300, used_days_ago=40)
        r = cachegc.collect()["raw"]
        self.assertFalse(r["over_limit"])
        self.assertEqual(r["evict"]["files"], 0)
        self.assertIn("cvm/a.zip", self.names())

    def test_lru_until_under_limit(self):
        self.put("cvm/oldest.zip", 400, used_days_ago=90)
        self.put("sec_edgar/old.json", 400, used_days_ago=60)
        self.put("cvm/newer.zip", 400, used_days_ago=10)
        plan = cachegc.plan()
        self.assertTrue(plan["dry_run"])
        self.assertEqual([s["path"] for s in plan["raw"]["evict"]["sample"]], ["cvm/oldest.zip", "sec_edgar/old.json"])
        self.assertEqual(len(self.names()), 6)  # a dry run deletes nothing
        r = cachegc.collect()["raw"]
        self.assertEqual(self.names(), {"cvm/newer.zip", "cvm/newer.zip.meta.json"})
        self.assertFalse(r["still_over_limit"])
        self.assertEqual(r["evict"]["files"], 2)
        self.assertEqual(r["by_source"][0]["source"], "cvm")

    def test_protected_files_survive_over_limit(self):
        self.put("cvm/fresh.zip", 600, used_days_ago=20, fetched_days_ago=20, ttl=30 * DAY)
        self.put("cvm/recent.zip", 600, used_days_ago=0.01, fetched_days_ago=90)
        legacy = self.put("cvm/legacy.zip", 600, used_days_ago=2, fetched_days_ago=2, ttl=None)
        writing = self.put("cvm/writing.zip", 600, used_days_ago=50)
        self.put("cvm/.part.zip.abc.part", 600, used_days_ago=0.001, meta=False)
        with mock.patch.object(net, "file_in_flight", side_effect=lambda p: p == writing):
            r = cachegc.collect()["raw"]
        self.assertEqual(r["evict"]["files"], 0)
        self.assertTrue(r["still_over_limit"])
        self.assertTrue({"cvm/fresh.zip", "cvm/recent.zip", "cvm/legacy.zip", "cvm/writing.zip",
                         "cvm/.part.zip.abc.part"} <= self.names())
        prot = r["protected_bytes"]
        self.assertEqual(prot["writing"], 600 + writing.with_name("writing.zip.meta.json").stat().st_size + 600)
        self.assertGreater(prot["fresh"], 1200)  # fresh.zip by its own ttl, legacy.zip by LEGACY_TTL
        self.assertGreater(prot["recent"], 600)
        self.assertTrue(legacy.exists())

    def test_expired_legacy_and_metaless_files_are_candidates(self):
        self.put("cvm/legacy.zip", 600, used_days_ago=30, ttl=None)
        self.put("cvm/nometa.bin", 600, used_days_ago=30, meta=False)
        with mock.patch.object(config, "RAW_CACHE_MAX_BYTES", 0):
            r = cachegc.collect()["raw"]
        self.assertEqual(r["evict"]["files"], 2)
        self.assertEqual(self.names(), set())

    def test_leftovers_removed_even_under_limit(self):
        self.put("cvm/.a.zip.x1.part", 10, used_days_ago=1, meta=False)
        self.put("cvm/a.zip.part", 10, used_days_ago=1, meta=False)  # the old fixed-name temp file
        orphan = self.root / "cvm" / "gone.zip.meta.json"
        orphan.write_text("{}")
        self.put("cvm/kept.zip", 10, used_days_ago=1)
        r = cachegc.collect()["raw"]
        self.assertEqual(r["leftovers"]["files"], 3)
        self.assertEqual(self.names(), {"cvm/kept.zip", "cvm/kept.zip.meta.json"})

    def test_file_changed_since_scan_is_left_alone(self):
        p = self.put("cvm/a.zip", 2000, used_days_ago=60)
        scan = cachegc._scan(self.now)
        (item,) = cachegc._pick(scan, 1000)
        p.write_bytes(b"y" * 1999)  # re-downloaded meanwhile
        self.assertFalse(cachegc._delete(item))
        self.assertTrue(p.exists())
        p = self.put("cvm/b.zip", 2000, used_days_ago=60)
        (item,) = [f for f in cachegc._pick(cachegc._scan(self.now), 1000) if f.path == p]
        net._mark_used(p)  # read by a panel meanwhile
        self.assertFalse(cachegc._delete(item))
        self.assertTrue(p.exists())

    def test_orphan_meta_kept_if_its_data_reappears(self):
        orphan = self.root / "cvm" / "b.zip.meta.json"
        orphan.parent.mkdir(parents=True)
        orphan.write_text("{}")
        old = self.now - DAY
        os.utime(orphan, (old, old))
        (item,) = cachegc._scan(self.now).leftovers
        (self.root / "cvm" / "b.zip").write_bytes(b"new")
        self.assertFalse(cachegc._delete(item))
        self.assertTrue(orphan.exists())

    def test_user_data_outside_the_raw_cache(self):
        docs = Path(config.DATA_DIR) / "docs"
        docs.mkdir(parents=True, exist_ok=True)
        doc = docs / ("0" * 64 + ".pdf")
        doc.write_bytes(b"%PDF-1.4")
        old = self.now - 400 * DAY
        os.utime(doc, (old, old))
        self.put("cvm/old.zip", 5000, used_days_ago=400)
        docs_report = cachegc.plan()["docs"]
        self.assertFalse(docs_report["collected"])
        self.assertGreaterEqual(docs_report["files"], 1)
        cachegc.collect()
        self.assertTrue(doc.exists())


class KvEvictionTest(unittest.TestCase):
    """Runs every GC in its own thread against a private database so other tests' rows never interfere."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="pbb_gc_db_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.root = tmp / "raw"
        for p in (mock.patch.object(store, "_DB_PATH", tmp / "gc.sqlite"),
                  mock.patch.object(net, "raw_root", return_value=self.root),
                  mock.patch.object(net, "_side_writers", [])):  # other tests' pending stamps stay out of this db
            p.start()
            self.addCleanup(p.stop)
        self.now = time.time()

    def put(self, key: str, size: int, used_days_ago: float | None, record: dict | None = None) -> None:
        def write():
            store.kv_set(key, json.dumps({**(record or {"epoch": self.now}), "data": "x" * size}))
            if used_days_ago is not None:
                conn = store.db()
                kvcache.ensure_access_table(conn)
                conn.execute("INSERT OR REPLACE INTO kv_access(k, at) VALUES (?, ?)", (key, self.now - used_days_ago * DAY))
                conn.commit()
        in_thread(write)

    def keys(self) -> set:
        return in_thread(lambda: {r["k"] for r in store.rows("SELECT k FROM kv")})

    def test_idle_large_rows_evicted_small_recent_and_untracked_kept(self):
        big = cachegc.KV_LARGE_BYTES
        self.put("brapi:PETR4:max:v5", big, used_days_ago=45)
        self.put("macro:fredcsv:DGS10", big, used_days_ago=5)
        self.put("cal:copom", 100, used_days_ago=90)
        self.put("doc:https://www.rad.cvm.gov.br/x", big, used_days_ago=None)  # viewer stamp: never tracked
        self.put("flow:b3:hist", big, used_days_ago=None)  # a local history: never tracked
        self.put("brapi:VALE3:max:v2", 10, used_days_ago=None)
        self.put("brapi:VALE3:3mo", 10, used_days_ago=None)
        plan = in_thread(cachegc.plan)
        self.assertEqual([s["key"] for s in plan["kv"]["idle"]["sample"]], ["brapi:PETR4:max:v5"])
        self.assertEqual(plan["kv"]["superseded"]["keys"], 2)
        self.assertEqual(len(self.keys()), 7)
        r = in_thread(cachegc.collect)
        self.assertEqual((r["kv"]["idle"]["keys"], r["kv"]["superseded"]["keys"]), (1, 2))
        self.assertEqual(self.keys(), {"macro:fredcsv:DGS10", "cal:copom", "doc:https://www.rad.cvm.gov.br/x",
                                       "flow:b3:hist", cachegc.LAST_RUN_KEY})
        tracked = in_thread(lambda: {r["k"] for r in store.rows("SELECT k FROM kv_access")})
        self.assertEqual(tracked, {"macro:fredcsv:DGS10", "cal:copom"})
        self.assertGreater(r["freed_bytes"], big)

    def test_row_used_after_listing_is_kept(self):
        self.put("brapi:ITUB4:max:v5", cachegc.KV_LARGE_BYTES, used_days_ago=45)

        def race():
            with cachegc._connect() as conn:
                cutoff = self.now - cachegc.KV_IDLE_DAYS * DAY
                idle, old = cachegc._kv_candidates(conn, cutoff)
                conn.execute("UPDATE kv_access SET at = ? WHERE k = ?", (self.now, "brapi:ITUB4:max:v5"))
                return cachegc._kv_evict(conn, idle, old, cutoff)

        gone_idle, _ = in_thread(race)
        self.assertEqual(gone_idle, [])
        self.assertIn("brapi:ITUB4:max:v5", self.keys())

    def test_vacuum_when_enough_free_pages(self):
        self.put("brapi:BBAS3:max:v5", 400_000, used_days_ago=60)
        with mock.patch.object(cachegc, "VACUUM_MIN_FREE", 100_000):
            r = in_thread(cachegc.collect)
        self.assertTrue(r["vacuum"]["ran"])
        self.assertLess(r["vacuum"]["db_bytes_after"], r["vacuum"]["db_bytes"])
        conn = sqlite3.connect(store._DB_PATH)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA freelist_count").fetchone()[0], 0)

    def test_big_database_vacuumed_only_on_request(self):
        self.put("brapi:BBSE3:max:v5", 400_000, used_days_ago=60)
        with mock.patch.object(cachegc, "VACUUM_MIN_FREE", 100_000), \
                mock.patch.object(cachegc, "VACUUM_AUTO_MAX_BYTES", 10_000):
            r = in_thread(lambda: cachegc.h_gc_run({}))
            self.assertFalse(r["vacuum"]["ran"])
            self.assertIn("vacuum", r["vacuum"]["reason"])
            self.assertFalse(in_thread(cachegc.plan)["vacuum"]["would_run"])
            r = in_thread(lambda: cachegc.h_gc_run({"vacuum": True}))
        self.assertTrue(r["vacuum"]["ran"])

    def test_untracked_cache_rows_enrolled_then_age_out(self):
        big = cachegc.KV_LARGE_BYTES
        legacy = {"epoch": self.now - 90 * DAY, "ingested_at": "2026-08-01T00:00:00+00:00"}
        self.put("infl:v2:12:2026-08-01", big, used_days_ago=None, record=legacy)
        self.put("brapi:WEGE3:max:v5", big, used_days_ago=None, record={"epoch": self.now - 90 * DAY})
        self.put("flow:b3:hist", big, used_days_ago=None)  # not a cache record: never enrolled
        self.assertEqual(in_thread(cachegc.plan)["kv"]["enrolled"], 2)
        r = in_thread(cachegc.collect)
        self.assertEqual((r["kv"]["enrolled"], r["kv"]["idle"]["keys"]), (2, 0))  # their idle clock starts now
        tracked = in_thread(lambda: {r["k"] for r in store.rows("SELECT k FROM kv_access")})
        self.assertEqual(tracked, {"infl:v2:12:2026-08-01", "brapi:WEGE3:max:v5"})
        with mock.patch.object(cachegc.time, "time", return_value=self.now + 31 * DAY):
            r = in_thread(cachegc.collect)
        self.assertEqual((r["kv"]["enrolled"], r["kv"]["idle"]["keys"]), (0, 2))
        self.assertIn("flow:b3:hist", self.keys())

    def test_use_not_yet_written_protects_the_row(self):
        self.put("brapi:RENT3:max:v5", cachegc.KV_LARGE_BYTES, used_days_ago=45)
        kvcache.forget(["brapi:RENT3:max:v5"])
        kvcache.touch("brapi:RENT3:max:v5")  # pending: the background writer has not run yet
        self.addCleanup(kvcache._access._pending.pop, "brapi:RENT3:max:v5", None)
        r = in_thread(cachegc.collect)
        self.assertEqual(r["kv"]["idle"]["keys"], 0)
        self.assertIn("brapi:RENT3:max:v5", self.keys())

    def test_no_vacuum_below_threshold(self):
        self.put("brapi:BBDC4:max:v5", 40_000, used_days_ago=60)
        r = in_thread(cachegc.collect)
        self.assertFalse(r["vacuum"]["ran"])
        self.assertEqual(r["kv"]["idle"]["keys"], 1)

    def test_last_run_recorded_and_routes(self):
        r = in_thread(lambda: cachegc.h_gc_run({}))
        self.assertFalse(r["dry_run"])
        out = in_thread(lambda: cachegc.h_gc_plan({}))
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["last_run"]["at"], r["at"])
        self.assertIn("poller", out)
        self.assertEqual([p for p, _ in cachegc.ROUTES_GET], [r"^/api/cache/gc$"])
        self.assertEqual([p for p, _ in cachegc.ROUTES_POST], [r"^/api/cache/gc$"])


class PollerTest(unittest.TestCase):
    def test_idempotent_start(self):
        started = []
        with mock.patch.dict(cachegc._poll, {"on": False}), \
                mock.patch.object(cachegc.threading, "Thread",
                                  side_effect=lambda **k: mock.Mock(start=lambda: started.append(k["name"]))):
            cachegc.start_poller()
            cachegc.start_poller()
        self.assertEqual(started, ["cache-gc"])

    def test_superseded_brapi_rule_matches_current_version(self):
        self.assertFalse(brapi.is_superseded_key(brapi.cache_key("PETR4", brapi.DEFAULT_RANGE)))


if __name__ == "__main__":
    unittest.main()
