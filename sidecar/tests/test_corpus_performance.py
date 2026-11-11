from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), TWR with cash flows and MWR: corpus/performance.json. Values by hand in the JSON.

import unittest
from datetime import date, datetime
from unittest import mock

from corpus import check, check_all, fixture, load
from personalbb_worker import ledger, performance, stats_api, store, totalreturn
from personalbb_worker.sources import bcb

CASES = load("performance")


def _book(case: dict) -> dict:
    i = case["inputs"]
    days = [date.fromisoformat(d) for d in i["days"]]
    on = {t: performance.carry_forward(c) for t, c in i["closes"].items()}
    return performance.book([dict(e) for e in i["entries"]], days, lambda t, d: on[t](d) if t in on else None)


class ChainTest(unittest.TestCase):
    def test_flows_are_not_return(self):
        for c in (CASES["TWR-CHAIN"], CASES["TWR-FLOWS-ONLY"]):
            check_all(self, performance.chain(c["inputs"]["values"], c["inputs"]["flows"]), c["expected"]["index"], c)


class BookTest(unittest.TestCase):
    def test_carteira_and_conta_modes(self):
        for c, mode in ((CASES["TWR-BOOK-CARTEIRA"], "carteira"), (CASES["TWR-BOOK-CONTA"], "conta")):
            b = _book(c)
            self.assertEqual(b["mode"], mode)
            check_all(self, b["values"], c["expected"]["values"], c, msg="values")
            check_all(self, b["flows"], c["expected"]["flows"], c, msg="flows")
            check(self, performance.chain(b["values"], b["flows"])[-1] - 1, c["expected"]["twr"], c, msg="twr")

    def test_split_restates_earlier_trades(self):
        c = CASES["TWR-SPLIT-RESTATE"]
        b = _book(c)
        check_all(self, b["values"], c["expected"]["values"], c, msg="values")
        check(self, performance.chain(b["values"], b["flows"])[-1] - 1, c["expected"]["twr"], c, msg="twr")


class MwrTest(unittest.TestCase):
    def _flows(self, rows):
        return [(date.fromisoformat(d), v) for d, v in rows]

    def test_closed_cases(self):
        c = CASES["MWR-XIRR"]
        for x in c["inputs"]["cases"]:
            got = ledger.xirr(self._flows(x["flows"]))
            if x["irr"] is None:
                self.assertIsNone(got)
            else:
                check(self, got, x["irr"], c, msg=x["flows"])

    def test_excel_documentation_example(self):
        c = CASES["MWR-EXCEL-XIRR"]
        check(self, ledger.xirr(self._flows(c["inputs"]["flows"])), c["expected"]["irr"], c)
        # the case is the table Microsoft publishes (fetched 2026-11-10, fixture microsoft_xirr)
        doc = fixture("microsoft_xirr")
        table = [[datetime.strptime(d, "%d-%b-%y").date().isoformat(), float(v.replace(",", ""))] for v, d in doc["table"]]
        self.assertEqual(table, c["inputs"]["flows"])
        self.assertIn(f"({c['expected']['irr']} or 37.34%)", doc["description"])
        # and an independent bisection of the Actual/365 present value agrees with the published figure
        flows = self._flows(c["inputs"]["flows"])
        lo, hi = 0.0, 1.0
        for _ in range(200):
            mid = (lo + hi) / 2
            pv = sum(v / (1 + mid) ** ((d - flows[0][0]).days / 365) for d, v in flows)
            lo, hi = (mid, hi) if pv > 0 else (lo, mid)
        check(self, lo, c["expected"]["irr"], c, msg="independent bisection")

    def test_mwr_depends_on_timing_twr_does_not(self):
        # Same two daily returns (+10%, -10%); 1000 added before the bad day. TWR ignores the flow; MWR weights it.
        c = CASES["MWR-XIRR"]
        twr = performance.chain([1000.0, 1100.0, 1890.0], [1000.0, 0.0, 1000.0])[-1] - 1
        check(self, twr, 1.1 * 0.9 - 1, c, msg="twr")
        mwr = ledger.xirr(self._flows([["2021-01-01", -1000.0], ["2022-01-01", -1000.0], ["2023-01-01", 1890.0]]))
        # hand: 1000 x^2 + 1000 x = 1890 with x = 1 + r -> x = (-1 + sqrt(1 + 4 x 1.89)) / 2, r = -0.03713
        check(self, mwr, (-1 + (1 + 4 * 1.89) ** 0.5) / 2 - 1, c, msg="mwr")
        self.assertLess(mwr, twr)


class _Today(date):
    @classmethod
    def today(cls):
        return cls(2024, 3, 7)


class HPerfTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM ledger_txn")
        store.db().commit()

    tearDown = setUp

    def test_end_to_end_twr_and_cdi(self):
        c = CASES["TWR-HPERF-E2E"]
        book = CASES["TWR-BOOK-CARTEIRA"]["inputs"]
        for e in book["entries"]:
            ledger.add({k: e[k] for k in ("trade_date", "kind", "ticker", "qty", "price", "amount", "currency")})
        closes = book["closes"]["TEST3"]
        obs = [{"date": d, "value": c["inputs"]["cdi_daily_pct"]} for d in book["days"]]
        with mock.patch.object(performance, "date", _Today), \
                mock.patch.object(totalreturn, "record", return_value={"dates": sorted(closes), "closes": [closes[d] for d in sorted(closes)]}), \
                mock.patch.object(bcb, "series", return_value={"obs": obs}), \
                mock.patch.object(stats_api, "closes", return_value=({d: 100.0 for d in book["days"]}, "test")), \
                mock.patch.object(stats_api, "label", return_value="Ibovespa"):
            out = performance.h_perf({})
        m = out["metrics"]
        cdi = 1.0004 ** 3 - 1
        self.assertEqual(out["mode"], "carteira")
        self.assertEqual(out["dates"], book["days"])
        check(self, m["twr"], c["expected"]["twr"], c, msg="twr")
        check(self, m["cdi"], cdi, c, msg="cdi")
        check(self, m["pct_cdi"] * cdi, 0.18, c, msg="pct_cdi x cdi")          # %CDI is ~150: compare its numerator
        check(self, m["bench"], 0.0, c, msg="bench")


if __name__ == "__main__":
    unittest.main()
