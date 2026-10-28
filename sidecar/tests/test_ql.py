"""QL console: read-only by construction — writes, ATTACH/PRAGMA, multi-statements and the kv table are refused (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import ql, store


def _count(table: str) -> int:
    return store.one(f"SELECT COUNT(*) AS n FROM {table}")["n"]


class QlTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("CREATE TABLE IF NOT EXISTS ql_probe (n INTEGER, s TEXT)")
        conn.execute("DELETE FROM ql_probe")
        conn.executemany("INSERT INTO ql_probe VALUES (?, ?)", [(i, f"row {i}") for i in range(20)])
        conn.execute("DELETE FROM kv WHERE k LIKE 'qltest:%' OR k LIKE 'qltest_%'")
        conn.executemany("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", [
            ("qltest:cache", '{"a": 1}'), ("qltest_token", "abc"), ("qltest:API_KEY", "abc"),
            ("qltest:url", "https://example.com/q?token=abc"), ("qltest:password", "x")])
        conn.commit()

    def test_select_and_limit(self):
        r = ql.run("SELECT n, s FROM ql_probe ORDER BY n", limit=5)
        self.assertEqual(r["columns"], ["n", "s"])
        self.assertEqual(r["rows"][0], [0, "row 0"])
        self.assertEqual(r["row_count"], 5)
        self.assertTrue(r["truncated"])
        self.assertFalse(ql.run("SELECT count(*) FROM ql_probe")["truncated"])
        # comments, CTEs and a trailing semicolon (+ comment) are fine
        r = ql.run("-- top\nWITH x AS (SELECT n FROM ql_probe WHERE n < 3) /* c */ SELECT sum(n) AS t FROM x; -- end")
        self.assertEqual(r["rows"], [[3]])
        self.assertEqual(ql.run("SELECT ';' AS semi, replace('a-b', '-', ';') AS r")["rows"], [[";", "a;b"]])

    def test_rejects_writes_and_admin_statements(self):
        before = _count("ql_probe")
        for sql in ["INSERT INTO ql_probe VALUES (99, 'x')", "UPDATE ql_probe SET n = 0", "DELETE FROM ql_probe",
                    "DROP TABLE ql_probe", "CREATE TABLE z (a)", "ALTER TABLE ql_probe ADD COLUMN c", "ATTACH 'x.db' AS x",
                    "DETACH x", "PRAGMA query_only=OFF", "PRAGMA writable_schema=ON", "VACUUM", "BEGIN", "REPLACE INTO ql_probe VALUES (1, 'x')",
                    "WITH x AS (SELECT 1) DELETE FROM ql_probe", "WITH x AS (SELECT 1) INSERT INTO ql_probe SELECT 1, 'x'",
                    "SELECT * FROM pragma_table_info('ql_probe')", "SELECT load_extension('evil')", "EXPLAIN SELECT 1", ""]:
            with self.assertRaises(ValueError, msg=sql):
                ql.run(sql)
        self.assertEqual(_count("ql_probe"), before)

    def test_rejects_multiple_statements(self):
        for sql in ["SELECT 1; SELECT 2", "SELECT 1; DROP TABLE ql_probe", "SELECT 1;; DELETE FROM ql_probe", "SELECT 1; /* x */ SELECT 2",
                    "SELECT 'a'; ATTACH 'x' AS y"]:
            with self.assertRaises(ValueError, msg=sql):
                ql.run(sql)
        self.assertEqual(_count("ql_probe"), 20)

    def test_engine_layers_hold_without_the_text_check(self):
        """Even if the statement check were bypassed, the authorizer and the read-only connection refuse."""
        with mock.patch.object(ql, "check_sql", side_effect=lambda s: s):
            for sql in ["ATTACH 'x.db' AS x", "PRAGMA query_only=OFF", "INSERT INTO ql_probe VALUES (1, 'x')",
                        "DELETE FROM ql_probe", "CREATE TEMP TABLE t (a)", "SELECT * FROM kv"]:
                with self.assertRaises(ValueError, msg=sql):
                    ql.run(sql)
        self.assertEqual(_count("ql_probe"), 20)

    def test_kv_only_through_filtered_copy(self):
        for sql in ["SELECT * FROM kv", "SELECT * FROM main.kv", "SELECT k FROM (SELECT * FROM kv) AS kv_public",
                    "WITH kv_public AS (SELECT * FROM kv) SELECT * FROM kv_public", "SELECT (SELECT v FROM kv LIMIT 1)"]:
            with self.assertRaises(ValueError, msg=sql):
                ql.run(sql)
        keys = {r[0] for r in ql.run("SELECT k FROM kv_public WHERE k LIKE 'qltest%'")["rows"]}
        self.assertEqual(keys, {"qltest:cache"})  # token/api key/password keys and a token= value are left out

    def test_secret_values_redacted(self):
        store.db().execute("INSERT INTO ql_probe VALUES (100, 'prefix SuperSecretValue123 suffix')")
        store.db().commit()
        with mock.patch.object(ql, "_secret_values", return_value=["SuperSecretValue123"]):
            r = ql.run("SELECT s FROM ql_probe WHERE n = 100")
        self.assertEqual(r["rows"], [["[redacted]"]])
        self.assertEqual(r["redacted_cells"], 1)

    def test_timeout_and_size_limits(self):
        with mock.patch.object(ql, "TIMEOUT_S", 0.3):
            with self.assertRaises(ValueError):
                ql.run("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r")
        with self.assertRaises(ValueError):
            ql.run("SELECT randomblob(200000000)")
        long = ql.run("SELECT printf('%.*c', 9000, 'x') AS s")
        self.assertEqual(len(long["rows"][0][0]), ql.CELL_MAX + 1)  # cut, with an ellipsis
        self.assertEqual(long["truncated_cells"], 1)

    def test_schema_marks_kv_blocked(self):
        s = ql.schema()
        by = {t["name"]: t for t in s["tables"]}
        self.assertTrue(by["kv"]["blocked"])
        self.assertIsNone(by["kv"]["rows"])
        self.assertIn("kv_public", by)
        self.assertEqual(by["ql_probe"]["rows"], 20)
        self.assertEqual([c["name"] for c in by["ql_probe"]["columns"]], ["n", "s"])
        self.assertTrue(s["read_only"])


if __name__ == "__main__":
    unittest.main()
