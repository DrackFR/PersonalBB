from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), corporate actions and cash proceeds: corpus/corporate_actions.json. Expected values are
# derived by hand in the JSON (see each case's "derivation"); nothing here calls the function under test to build an
# expectation. Every corpus comparison uses the case's own tolerance (corpus.check). Offline: every source is mocked.

import unittest
from datetime import date
from unittest import mock

from corpus import check, check_all, load
from personalbb_worker import app, ledger, quantdata, store, totalreturn
from personalbb_worker.sources import brapi

CASES = load("corporate_actions")


def _ix(d: dict) -> dict[int, float]:
    return {int(k): v for k, v in d.items()}


class ShareEventsTest(unittest.TestCase):
    def test_ca01_split_restates_raw_closes(self):
        c = CASES["CA-01"]
        i = c["inputs"]
        check_all(self, totalreturn.to_current_units(i["dates"], i["closes"], i["raw"], i["events"]), c["expected"]["closes"], c)

    def test_ca02_reverse_split_bonus_and_non_share_event(self):
        c = CASES["CA-02"]
        i = c["inputs"]
        check_all(self, totalreturn.to_current_units(i["dates"], i["closes"], i["raw"], i["events"]), c["expected"]["closes"], c)
        # bars already in current units (raw False) are never touched
        same = totalreturn.to_current_units(i["dates"], i["closes"], [False] * len(i["dates"]), i["events"])
        self.assertEqual(same, i["closes"])

    def test_ca03_declared_proceeds_restated_to_current_shares(self):
        c = CASES["CA-03"]
        i, e = c["inputs"], c["expected"]
        got = brapi.restate_dividends(i["dividends"], i["events"])
        check_all(self, [g["rate"] for g in got], e["rate"], c)
        self.assertEqual([g.get("rate_declared") for g in got], e["rate_declared"])
        self.assertEqual([g.get("share_factor") for g in got], e["share_factor"])
        # quantdata.restate_divs applies the same rule to index-keyed proceeds (cum date = session before the ex index)
        dates = ["2024-01-31", "2024-02-01", "2024-02-02", "2024-03-04", "2024-03-05", "2024-03-06"]
        out = quantdata.restate_divs(dates, {2: 1.0, 4: 0.8, 5: 0.3}, i["events"])     # ex sessions of CA-03's cum dates
        check_all(self, [out[k] for k in (2, 4, 5)], e["rate"], c)


class TotalReturnTest(unittest.TestCase):
    def _chain(self, c):
        i = c["inputs"]
        return totalreturn.chain(i["closes"], _ix(i["divs"]), _ix(i["splits"]))

    def test_ca04_dividend_reinvested_at_ex_close(self):
        c = CASES["CA-04"]
        pr, tr = self._chain(c)
        check_all(self, pr, c["expected"]["pr"], c, msg="pr")
        check_all(self, tr, c["expected"]["tr"], c, msg="tr")

    def test_ca05_us_split_factor(self):
        c = CASES["CA-05"]
        pr, tr = self._chain(c)
        check_all(self, pr, c["expected"]["pr"], c, msg="pr")
        check_all(self, tr, c["expected"]["tr"], c, msg="tr")

    def test_ca06_jcp_enters_gross_on_the_next_session(self):
        c = CASES["CA-06"]
        i, e = c["inputs"], c["expected"]
        payload = {"bars": [{**b, "source": "brapi"} for b in i["bars"]], "dividends": i["dividends"],
                   "sources": ["brapi"], "security": {"name": "Teste"}, "dividends_status": "fetched"}
        with mock.patch.object(app, "h_prices", return_value=payload):
            rec = totalreturn.record("TEST3")
        self.assertEqual(rec["divs"], _ix(e["divs_by_index"]))
        out = totalreturn.analyse(rec, "MAX", date(2024, 2, 15))
        check(self, out["tr"][-1], e["tr_last_gross"], c)                          # analyse rounds to 6 decimals
        self.assertGreater(abs(out["tr"][-1] - e["tr_last_if_net"]), 1e-3)         # not the net-of-IRRF figure
        self.assertIn("brutos", rec["basis"])                                      # and it says so
        # aux: the documented hand values are their formulas
        self.assertAlmostEqual((98.0 + 2.0) / 100.0 * 99.0 / 98.0, e["tr_last_gross"], delta=1e-12)
        self.assertAlmostEqual((98.0 + 2.0 * (1 - i["irrf_jcp"])) / 100.0 * 99.0 / 98.0, e["tr_last_if_net"], delta=1e-12)

    def test_ca07_dividend_yield_restated_by_later_split(self):
        c = CASES["CA-07"]
        i = c["inputs"]
        got = totalreturn.dy_12m(i["dates"], i["closes"], _ix(i["divs"]), _ix(i["splits"]), date.fromisoformat(i["today"]))
        check(self, got, c["expected"]["dy_12m"], c)


class LedgerAverageCostTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM ledger_txn")
        store.db().commit()

    tearDown = setUp

    def test_ca08_average_cost_through_split_and_reverse_split(self):
        c = CASES["CA-08"]
        for e in c["inputs"]["entries"]:
            ledger.add(dict(e))
        pos = ledger.positions()
        p = next(x for x in pos["positions"] if x["ticker"] == "TEST3")
        for k, w in c["expected"].items():
            check(self, p[k], w, c, msg=k)
        check(self, pos["income"], c["expected"]["income"], c, msg="book income")


if __name__ == "__main__":
    unittest.main()
