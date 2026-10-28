"""fundamental_fact keeps the 3-month and year-to-date ITR columns apart, and old databases migrate."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import sqlite3  # noqa: E402
import unittest  # noqa: E402

from personalbb_worker import research, store  # noqa: E402

CD = "999001"
INSERT = "INSERT OR REPLACE INTO fundamental_fact VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"

OLD_FACT_TABLE = """
CREATE TABLE fundamental_fact (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, statement TEXT NOT NULL,
  dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, ordem TEXT NOT NULL,
  dt_ini TEXT, dt_fim TEXT, cd_conta TEXT NOT NULL, ds_conta TEXT,
  value REAL, escala TEXT, moeda TEXT, available_at TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (cd_cvm, doc, statement, dt_refer, versao, ordem, cd_conta)
);
CREATE TABLE fact_loaded (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, year INTEGER NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (cd_cvm, doc, year)
);
"""


def _row(dt_ini, value, cd_conta="3.01", stmt="DRE", dt_fim="2025-06-30"):
    return (CD, "ITR", stmt, "2025-06-30", 1, "ÚLTIMO", dt_ini, dt_fim, cd_conta, "Receita", value,
            "MIL", "REAL", "2025-08-10", "CVM ITR", "t")


class FactKeyTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (CD,))
        store.db().execute("DELETE FROM security WHERE cd_cvm=?", (CD,))
        store.db().commit()

    def _values(self, cd_conta="3.01"):
        rows = store.rows("SELECT dt_ini, value FROM fundamental_fact WHERE cd_cvm=? AND cd_conta=?", (CD, cd_conta))
        return sorted(((r["dt_ini"], r["value"]) for r in rows), key=lambda x: x[0] or "")

    def test_three_month_and_ytd_columns_coexist(self):
        conn = store.db()
        conn.executemany(INSERT, [_row("2025-04-01", 300.0), _row("2025-01-01", 500.0)])
        conn.commit()
        self.assertEqual(self._values(), [("2025-01-01", 500.0), ("2025-04-01", 300.0)])

    def test_reload_replaces_same_column(self):
        conn = store.db()
        conn.executemany(INSERT, [_row("2025-04-01", 300.0), _row("2025-04-01", 310.0)])
        conn.commit()
        self.assertEqual(self._values(), [("2025-04-01", 310.0)])

    def test_reload_replaces_balance_line_with_null_dt_ini(self):
        conn = store.db()
        conn.executemany(INSERT, [_row(None, 1.0, "1.01", "BPA"), _row(None, 2.0, "1.01", "BPA")])
        conn.commit()
        self.assertEqual(self._values("1.01"), [(None, 2.0)])

    def test_research_latest_only_keeps_both_periods(self):
        conn = store.db()
        conn.execute("INSERT INTO security(id, ticker, cd_cvm, source, ingested_at) VALUES (?,?,?,?,?)",
                     ("BR:KEYT3", "KEYT3", CD, "t", "t"))
        conn.executemany(INSERT, [_row("2025-04-01", 300.0), _row("2025-01-01", 500.0)])
        conn.commit()
        got = sorted(r["value"] for r in research.facts("KEYT3", statement="DRE") if r["cd_conta"] == "3.01")
        self.assertEqual(got, [300.0, 500.0])


class MigrationTest(unittest.TestCase):
    def test_old_primary_key_is_migrated(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(OLD_FACT_TABLE)
        conn.execute(INSERT, _row("2025-01-01", 500.0))
        conn.execute("INSERT INTO fact_loaded VALUES (?,?,?,?)", (CD, "ITR", 2025, "t"))
        conn.commit()

        store._migrate(conn)
        conn.executescript(store.SCHEMA)

        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='fundamental_fact'").fetchone()[0]
        self.assertNotIn("PRIMARY KEY", sql)
        self.assertEqual(conn.execute("SELECT value FROM fundamental_fact").fetchall(), [(500.0,)])
        # Loaded filings are forgotten so the missing columns get re-parsed from the raw zips.
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_loaded").fetchone()[0], 0)
        # The other column of the same account can now be stored next to it.
        conn.execute(INSERT, _row("2025-04-01", 300.0))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM fundamental_fact").fetchone()[0], 2)

    def test_migration_is_noop_on_current_schema(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(store.SCHEMA)
        conn.execute(INSERT, _row("2025-01-01", 500.0))
        conn.execute("INSERT INTO fact_loaded VALUES (?,?,?,?)", (CD, "ITR", 2025, "t"))
        store._migrate(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_loaded").fetchone()[0], 1)

    def test_migration_is_noop_on_empty_database(self):
        conn = sqlite3.connect(":memory:")
        store._migrate(conn)
        conn.executescript(store.SCHEMA)
        self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='ux_fundamental_fact'").fetchone())


if __name__ == "__main__":
    unittest.main()
