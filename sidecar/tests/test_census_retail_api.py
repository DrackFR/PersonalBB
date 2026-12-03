from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

# sources/census_retail.py public API used by other modules (ALTD spend.py): monthly() and meta(), plus WMA's
# US.SPEND fallback when the PersonalBB Second Measure module has no feed (LookupError) or serves the DEMO feed.
# No network: levels() / _adjusted() are patched.

import types
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import wma_datasets as D
from personalbb_worker.sources import census_retail as C

T = C.TOTAL


def _series(first_year: int, last: str, base: float) -> dict[str, float]:
    out, y, m = {}, first_year, 1
    while f"{y:04d}-{m:02d}" <= last:
        out[f"{y:04d}-{m:02d}-01"] = base + len(out)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


DATA = {T: _series(2010, "2026-10", 500.0), "441": _series(2010, "2026-10", 100.0), "4411": _series(2010, "2026-10", 50.0),
        "4411,4412": _series(2010, "2026-10", 60.0), "44111": _series(2010, "2026-10", 30.0),
        "722": _series(2010, "2026-09", 80.0), "7225": _series(2010, "2026-09", 70.0)}
LABELS = {T: "Retail and food services sales, total", "441": "Motor vehicle and parts dealers", "4411": "Automobile dealers",
          "4411,4412": "Automobile and other motor vehicle dealers", "44111": "New car dealers",
          "722": "Food services and drinking places", "7225": "Restaurants and other eating places"}


class MonthlyMetaTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(C, "levels", return_value=(DATA, {"advance": "2026-10-01"}))
        p.start()
        self.addCleanup(p.stop)
        m = mock.patch.dict(C._mem, {"labels": LABELS}, clear=False)
        m.start()
        self.addCleanup(m.stop)

    def test_monthly_shape_window_and_unknown(self):
        got = C.monthly([T, "722", "4411,4412", "nope"], years=2)
        self.assertEqual(set(got), {T, "722", "4411,4412", "nope"})
        self.assertEqual(got[T][0][0], "2024-11")            # two years back from the newest month of the total
        self.assertEqual(got[T][-1][0], "2026-10")
        self.assertEqual(len(got[T]), 24)
        self.assertEqual(got["722"][-1][0], "2026-09")        # a code keeps its own last month
        self.assertTrue(all(isinstance(r, list) and len(r) == 2 and len(r[0]) == 7 for r in got[T]))
        self.assertEqual(got["nope"], [])                     # unknown code: empty, never zeros
        self.assertEqual([r[0] for r in got[T]], sorted(r[0] for r in got[T]))

    def test_monthly_all_codes_and_no_window(self):
        got = C.monthly(None, years=0)
        self.assertEqual(set(got), set(DATA))
        self.assertEqual(got[T][0][0], "2010-01")

    def test_monthly_adjusted_reads_the_adjusted_block(self):
        with mock.patch.object(C, "_adjusted", return_value={T: {"2026-09-01": 1.0}}) as adj:
            got = C.monthly([T], adjusted=True, years=1)
        adj.assert_called_once()
        self.assertEqual(got, {T: [["2026-09", 1.0]]})

    def test_meta_tree(self):
        m = C.meta()
        self.assertEqual(m[T], {"label": LABELS[T], "level": 0, "parent": None})
        self.assertEqual(m["441"]["parent"], T)
        self.assertEqual(m["4411,4412"]["parent"], "441")
        self.assertEqual(m["4411"]["parent"], "4411,4412")    # a member of a Census group sits under the group
        self.assertEqual(m["44111"]["parent"], "4411")
        self.assertEqual(m["44111"]["level"], 4)
        self.assertEqual(m["7225"]["parent"], "722")
        self.assertEqual(C.meta(["nope"]), {"nope": {"label": None, "level": None, "parent": None}})


class SpendFallbackTest(unittest.TestCase):
    def _monthly_stub(self, group):
        return {"family": "levels", "freq": "M", "notes": [["proxy", "proxy"]], "group": group}

    def test_lookup_error_falls_back_to_the_census_proxy(self):
        def spend_index(group_by, tier, start):
            raise LookupError("no panel feed")
        sm = types.SimpleNamespace(spend_index=spend_index)
        with mock.patch.object(D, "second_measure", return_value=sm), \
                mock.patch.object(D, "load_spend_monthly", side_effect=self._monthly_stub) as mon:
            out = D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "sector"})
        mon.assert_called_once_with("sector")
        self.assertEqual(out["freq"], "M")
        self.assertIn("Second Measure", out["notes"][0][1])

    def test_key_error_is_a_bug_and_propagates(self):
        def spend_index(group_by, tier, start):
            raise KeyError("id")
        sm = types.SimpleNamespace(spend_index=spend_index)
        with mock.patch.object(D, "second_measure", return_value=sm):
            with self.assertRaises(KeyError):
                D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "sector"})

    def test_synthetic_feed_is_flagged_demo(self):
        d0 = date.today() - timedelta(days=5)
        days = [(d0 + timedelta(days=k)).isoformat() for k in range(5)]
        ans = {"synthetic": True, "nodes": [{"id": "T", "parent": None, "label": ["Total", "Total"]}],
               "daily": {"T": [[d, 1.0, False] for d in days]},
               "notes": [{"pt": "O único feed importado é o DEMO sintético.", "en": "The only imported feed is the synthetic DEMO."}]}
        sm = types.SimpleNamespace(spend_index=lambda g, t, s: ans)
        with mock.patch.object(D, "second_measure", return_value=sm):
            out = D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "sector"})
        self.assertTrue(out["synthetic"])
        self.assertEqual(out["notes"][0][1], "The only imported feed is the synthetic DEMO.")
        no_notes = {**ans, "notes": []}
        with mock.patch.object(D, "second_measure", return_value=types.SimpleNamespace(spend_index=lambda g, t, s: no_notes)):
            out = D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "sector"})
        self.assertTrue(out["notes"][0][1].startswith("DEMO"))


if __name__ == "__main__":
    unittest.main()
