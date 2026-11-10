"""aidocs.nl_sql schema prompt: only tables ai_exposure lets the assistant read."""
from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import json
import re
import unittest
from unittest import mock

from personalbb_worker import ai, ai_exposure as X, aidocs, ql, store


def _listed(text: str) -> set[str]:
    return {m.group(1).lower() for m in re.finditer(r"^(\w+)\(", text, re.M)}


class NlSqlSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.db()  # fresh isolated database with every store table
        # a table nobody classified, and a never-class one
        c = store.db()
        c.execute("CREATE TABLE IF NOT EXISTS zz_unclassified (secret_col TEXT)")
        c.execute("CREATE VIEW IF NOT EXISTS zz_view AS SELECT secret_col AS view_col FROM zz_unclassified")
        try:
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS zz_fts USING fts5(fts_col)")
        except Exception:  # SQLite built without FTS5
            pass
        c.commit()
        cls.sch = ql.schema(counts=False)
        cls.names = {t["name"].lower() for t in cls.sch["tables"]}

    @classmethod
    def tearDownClass(cls):
        c = store.db()
        for stmt in ("DROP VIEW IF EXISTS zz_view", "DROP TABLE IF EXISTS zz_fts", "DROP TABLE IF EXISTS zz_unclassified"):
            c.execute(stmt)
        c.commit()

    def test_fixture_has_each_class(self):
        cls = {X.table_class(n) for n in self.names}
        self.assertIn(None, cls)
        self.assertIn(X.PUBLIC, cls)
        self.assertIn(X.PERSONAL, cls)

    def test_no_never_or_unclassified(self):
        for allow in (False, True):
            got = _listed(aidocs.sql_schema_text(self.sch, allow))
            for n in got:
                self.assertTrue(X.table_allowed(n, allow), n)
            for n in self.names:
                if X.table_class(n) in (None, X.NEVER):
                    self.assertNotIn(n, got, n)
            self.assertNotIn("zz_unclassified", got)
            self.assertNotIn("secret_col", aidocs.sql_schema_text(self.sch, allow))

    def test_public_listed_personal_only_with_optin(self):
        off = _listed(aidocs.sql_schema_text(self.sch, False))
        on = _listed(aidocs.sql_schema_text(self.sch, True))
        pub = {n for n in self.names if X.table_class(n) == X.PUBLIC}
        pers = {n for n in self.names if X.table_class(n) == X.PERSONAL}
        self.assertTrue(pub and pers)
        self.assertTrue(pub <= off and pub <= on)
        self.assertFalse(pers & off)
        self.assertTrue(pers <= on)

    def test_nl_sql_prompt_follows_optin_setting(self):
        seen = {}

        def fake_call(kind, req):
            seen["system"] = req["system"][0]["text"]
            seen["req"] = json.dumps(req, ensure_ascii=False).lower()
            return {"content": [{"type": "text", "text": '{"sql":"SELECT 1","explanation":"x"}'}],
                    "_cost": 0.0, "model": "m"}

        try:
            for allow in (False, True):
                ai.save_settings({"allow_portfolio": allow})
                with mock.patch.object(ai, "call", fake_call), mock.patch.object(ai, "text_of",
                                                                                 lambda m: m["content"][0]["text"]):
                    aidocs.nl_sql({"question": "qualquer"})
                got = _listed(seen["system"].split("Schema:\n", 1)[1])
                self.assertEqual("ledger_txn" in got, allow)
                # nowhere in the whole request (instructions, examples, hints), not only the schema block
                self.assertEqual("ledger_txn" in seen["req"], allow)
                for name in ("kv_access", "ai_usage", "zz_unclassified", "secret_col", "zz_view", "view_col",
                             "zz_fts", "fts_col"):
                    self.assertNotIn(name, seen["req"], name)
        finally:
            ai.save_settings({"allow_portfolio": False})

    def _ask(self, sql: str, allow: bool) -> dict:
        ai.save_settings({"allow_portfolio": allow})
        text = json.dumps({"sql": sql, "explanation": "x"})
        fake = lambda kind, req: {"content": [{"type": "text", "text": text}], "_cost": 0.0, "model": "m"}  # noqa: E731
        try:
            with mock.patch.object(ai, "call", fake), mock.patch.object(ai, "text_of", lambda m: m["content"][0]["text"]):
                return aidocs.nl_sql({"question": "q"})
        finally:
            ai.save_settings({"allow_portfolio": False})

    def test_outside_schema_warning(self):
        pub = next(n for n in sorted(self.names) if X.table_class(n) == X.PUBLIC)
        never = next(n for n in sorted(self.names) if X.table_class(n) == X.NEVER and n not in ai.OWN_TABLES)
        r = self._ask("SELECT * FROM ledger_txn", False)
        self.assertEqual(r["outside_schema"], [{"table": "ledger_txn", "class": "personal"}])
        self.assertTrue(r["sql"])  # warning only: the SQL is still returned
        self.assertEqual(self._ask("SELECT * FROM ledger_txn", True)["outside_schema"], [])
        self.assertEqual(self._ask(f"SELECT * FROM {pub}", False)["outside_schema"], [])
        got = self._ask(f"SELECT * FROM {never}", True)["outside_schema"]
        self.assertEqual(got, [{"table": never, "class": "never"}])
        got = self._ask("SELECT * FROM zz_unclassified", False)["outside_schema"]
        self.assertEqual(got, [{"table": "zz_unclassified", "class": "unclassified"}])
        # subquery / CTE reads count too
        got = self._ask("WITH a AS (SELECT * FROM ledger_txn) SELECT * FROM a", False)["outside_schema"]
        self.assertEqual([o["table"] for o in got], ["ledger_txn"])

    def test_outside_schema_kv_ownTables_and_functions(self):
        pub = next(n for n in sorted(self.names) if X.table_class(n) == X.PUBLIC)
        got = self._ask("SELECT * FROM kv_public, ledger_txn", False)["outside_schema"]
        self.assertEqual([o["table"] for o in got], ["ledger_txn"])
        for t in ("ai_conv", "ai_usage"):
            self.assertEqual(self._ask(f"SELECT * FROM {t}", True)["outside_schema"], [{"table": t, "class": "never"}])
        got = self._ask(f"SELECT * FROM {pub}, json_each('[1]')", False)["outside_schema"]
        self.assertEqual(got, [])

    def test_outside_schema_invalid_sql(self):
        r = self._ask("DELETE FROM ledger_txn", False)
        self.assertTrue(r["invalid"])
        self.assertEqual(r["outside_schema"], [])
        self.assertEqual(self._ask("SELECT * FROM no_such_table_xyz", False)["outside_schema"], [])


if __name__ == "__main__":
    unittest.main()
