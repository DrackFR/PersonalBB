"""PVMO: the statistics, InfoLink's weekly spot page and the route (solarpv.py, sources/pvspot.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, net, solarpv as P
from personalbb_worker.sources import pvspot


class Parsers(unittest.TestCase):
    def test_eia_annual_and_monthly_blocks(self):
        wb = {"t": {1: {1: 2023.0, 2: 33000.0, 3: 1.0, 4: 0.33}, 2: {1: 2024.0}, 3: {1: "January", 2: 2500.0, 3: 1.0, 4: 0.3}}}
        got = P.parse_eia(wb)
        self.assertEqual(got["annual"], [["2023", 0.33, 33.0]])
        self.assertEqual(got["monthly"], [["2024-01", 0.3, 2.5]])

    def test_eia_year_without_an_annual_row_is_summed_from_its_twelve_months(self):
        rows = {1: {1: 2022.0}}
        rows.update({i + 2: {1: m.title(), 2: 100.0, 3: 30.0 if i < 6 else 50.0, 4: 0.3} for i, m in enumerate(P.MONTHS)})
        got = P.parse_eia({"t": rows})
        self.assertEqual((got["annual"], got["derived"]), ([["2022", 0.4, 1.2]], ["2022"]))
        series = next(s for s in P.build(got, [], [], [])["series"] if s["id"] == "eia_a")
        self.assertTrue(series["computed"])

    def test_comex_price_per_kg(self):
        got = P.parse_comex({"data": {"list": [{"year": "2026", "monthNumber": "03", "metricFOB": "2000000", "metricKG": "1000000"}]}})
        self.assertEqual(got, [["2026-03", 2.0, 2.0, 1.0]])
        with self.assertRaises(net.SourceError):
            P.parse_comex({"oops": 1})

    def test_comtrade_world_row_only(self):
        rows = {"data": [{"partnerCode": 0, "motCode": 0, "customsCode": "C00", "partner2Code": 0, "primaryValue": 4e9, "netWgt": 2e9}]}
        self.assertEqual(P.parse_comtrade(rows, 2025), ["2025", 2.0, 4.0, 2000.0])
        self.assertIsNone(P.parse_comtrade({"data": []}, 2025))

    def test_estimated_price_per_watt_is_marked_computed(self):
        got = P.build(None, [["2025-01", 3.0, 1.0, 1.0], ["2026-01", 2.0, 1.0, 1.0]], [], [])
        wp = next(s for s in got["series"] if s["id"] == "br_wp")
        self.assertTrue(wp["computed"])
        self.assertEqual(wp["last"], round(2.0 / P.WATTS_PER_KG, 4))
        self.assertAlmostEqual(wp["y_pct"], -33.333, places=1)


PAGE = """<div class="date light">December 09, 2026</div>
<script type="application/json" id="trend-1">{"points":[["2026-09-09",26.7,11,18.5]]}</script>
<table><caption><strong class="h2">Polysilicon</strong><small>（kg）</small></caption>
<tr><th>Item</th><th>High</th><th>Low</th><th>Average price</th><th>Change(%)</th><th>Change($)</th></tr>
<tr><td>Polysilicon Price - Mono-grade polysilicon (USD)</td><td>26.7</td><td>12.0</td><td>18.5</td><td>--</td><td>--</td></tr>
<tr><td>US made (USD)</td><td>\U0001f512</td><td>\U0001f512</td><td>\U0001f512</td><td>\U0001f512</td><td>\U0001f512</td></tr></table>
<table><caption><strong class="h2">N Type Module</strong><small>（W）</small></caption>
<tr><td>182*182-210mm/210mm Mono TOPCon Module (USD)</td><td>0.500</td><td>0.100</td><td>0.112</td><td>-1.8</td><td>-0.002</td></tr>
<tr><td>TOPCon Module - Ground-mounted project</td><td>0.730</td><td>0.650</td><td>0.705</td><td>--</td><td>--</td></tr></table>"""


class Spot(unittest.TestCase):
    def test_only_the_visible_rows_of_the_visible_tables(self):
        got = pvspot.parse(PAGE)
        self.assertEqual(got["date"], "2026-12-09")
        self.assertEqual([(r["stage"], r["unit"], r["currency"], r["avg"]) for r in got["rows"]],
                         [("Polysilicon", "kg", "USD", 18.5), ("N Type Module", "W", "USD", 0.112), ("N Type Module", "W", "RMB", 0.705)])
        self.assertEqual(got["rows"][0]["item"], "Mono-grade polysilicon (USD)")
        self.assertIsNone(got["rows"][0]["chg_pct"])
        self.assertEqual(got["rows"][1]["chg_pct"], -1.8)

    def test_a_page_without_a_date_or_rows_is_an_error(self):
        for bad in ("<html></html>", '<div class="date">December 09, 2026</div>'):
            with self.assertRaises(net.SourceError):
                pvspot.parse(bad)

    def test_history_keeps_one_value_per_week(self):
        store: dict = {}
        with mock.patch.object(pvspot.store, "kv_get", side_effect=store.get), \
                mock.patch.object(pvspot.store, "kv_set", side_effect=store.__setitem__):
            pvspot.remember({"date": "2026-12-02", "rows": [{"item": "x", "avg": 1.0}]})
            pvspot.remember({"date": "2026-12-09", "rows": [{"item": "x", "avg": 2.0}]})
            got = pvspot.remember({"date": "2026-12-09", "rows": [{"item": "x", "avg": 2.0}]})
        self.assertEqual(got["x"], [["2026-12-02", 1.0], ["2026-12-09", 2.0]])

    def test_a_failing_spot_page_leaves_the_block_empty(self):
        errors: list = []
        with mock.patch.object(P.pvspot, "spot", side_effect=net.SourceError("InfoLink", "fora do ar")):
            self.assertIsNone(P.spot_block(errors))
        self.assertTrue(errors)


class Route(unittest.TestCase):
    def test_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            got = P.h_pvmo({})
        self.assertTrue(got["fixture"] and got["series"] and got["imports_br"])
        self.assertEqual([h["id"] for h in got["spot"]["headlines"]], ["poly", "wafer", "cell", "module"])


if __name__ == "__main__":
    unittest.main()
