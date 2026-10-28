"""FIN multi-period view: the year asked for caps the columns even when newer years are already stored."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import store
from personalbb_worker.sources import cvm


def _fact(doc, dt_refer, value):
    return ("99999", doc, "BPA", dt_refer, 1, "ÚLTIMO", None, dt_refer, "1", "Ativo Total", value, "MIL", "REAL",
            dt_refer, "test", "2026-10-28")


class PeriodsYearTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM fundamental_fact WHERE cd_cvm='99999'")
        conn.executemany("INSERT INTO fundamental_fact VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            _fact("ITR", d, i) for i, d in enumerate(["2023-06-30", "2024-03-31", "2024-06-30", "2025-03-31", "2026-06-30"])
        ] + [_fact("DFP", d, 10 + i) for i, d in enumerate(["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"])])
        conn.commit()

    def test_year_caps_quarters_and_years(self):
        with mock.patch.object(cvm, "load_facts", side_effect=RuntimeError("offline")):
            q = cvm.periods("99999", "ITR", "BPA", 2024)
            a = cvm.periods("99999", "DFP", "BPA", 2023)
            latest = cvm.periods("99999", "ITR", "BPA", 2026)
        self.assertEqual([c.split("|")[0] for c in q["columns"]], ["4T24", "2T24", "1T24", "4T23", "2T23", "4T22"])
        self.assertEqual([c.split("|")[0] for c in a["columns"]], ["FY 2023", "FY 2022"])
        self.assertEqual(latest["columns"][0].split("|")[0], "2T26")


if __name__ == "__main__":
    unittest.main()
