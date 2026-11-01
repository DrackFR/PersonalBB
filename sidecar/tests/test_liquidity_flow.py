"""LIQ / FLOW: financial volume, ADTV, liquidation horizon, net liquidity, B3 investor participation parsing (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker import flow, liquidity as L


class VolumeTest(unittest.TestCase):
    def test_fin_value_by_source(self):
        self.assertEqual(L.fin_value({"volume": 1_000_000.0, "close": 10.0, "source": "B3 COTAHIST"}), 1_000_000.0)
        self.assertEqual(L.fin_value({"volume": 1000, "close": 10.0, "source": "brapi"}), 10_000.0)
        self.assertIsNone(L.fin_value({"volume": None, "close": 10.0, "source": "brapi"}))

    def test_adtv_and_rvol(self):
        bars = [{"date": f"2026-01-{i + 1:02d}", "close": 10.0, "volume": 100.0, "source": "brapi"} for i in range(25)]
        bars[-1]["volume"] = 300.0
        st = L.adtv_stats(bars)
        self.assertAlmostEqual(st["adtv20"], (19 * 1000 + 3000) / 20)
        self.assertAlmostEqual(st["rvol"], 3.0)
        self.assertEqual(st["sessions20"], 20)

    def test_rolling_mean_needs_window(self):
        r = L.rolling_mean([1.0, 2.0, 3.0, 4.0], 3)
        self.assertEqual(r[:2], [None, None])
        self.assertAlmostEqual(r[2], 2.0)
        self.assertAlmostEqual(r[3], 3.0)

    def test_days_and_profile(self):
        self.assertAlmostEqual(L.days_to_liquidate(1000.0, 1000.0, 0.2), 5.0)
        self.assertIsNone(L.days_to_liquidate(1000.0, None, 0.2))
        pos = [{"value": 1000.0, "adtv20": 1000.0}, {"value": 1000.0, "adtv20": None}]
        prof = {p["sessions"]: p["share"] for p in L.profile(pos, 0.2)}
        self.assertAlmostEqual(prof[1], 0.1)    # 200 of 2000
        self.assertAlmostEqual(prof[5], 0.5)    # first position fully sold, the one without volume never
        self.assertAlmostEqual(prof[20], 0.5)


class GlobalTest(unittest.TestCase):
    def test_net_liquidity_asof(self):
        walcl = [("2026-10-21", 6_750_000.0), ("2026-10-28", 6_745_000.0)]
        tga = [("2026-10-21", 950_000.0), ("2026-10-28", 1_000_000.0)]
        rrp = [("2026-10-20", 1.0), ("2026-10-27", 0.5)]          # no print on the Wednesday: last one before
        net = L.net_liquidity(walcl, tga, rrp)
        self.assertEqual([n["date"] for n in net], ["2026-10-21", "2026-10-28"])
        self.assertAlmostEqual(net[-1]["net"], 6745.0 - 1000.0 - 0.5)

    def test_asof_gap(self):
        self.assertEqual(L.asof_join(["2026-03-01"], [("2026-01-01", 1.0)]), [None])

    def test_yoy_and_change(self):
        obs = [(f"2025-{m:02d}-01", 100.0) for m in range(1, 13)] + [("2026-01-01", 110.0)]
        self.assertAlmostEqual(L.yoy(obs, 12)[-1][1], 0.10)
        a, r = L.change_at(obs, 365)
        self.assertAlmostEqual(a, 10.0)
        self.assertAlmostEqual(r, 0.10)


class B3MarketParseTest(unittest.TestCase):
    def test_average_chart(self):
        rows = [{"RptDt": "2025-10-01T00:00:00", "LastPric": 22096.22}, {"RptDt": "2026-09-01T00:00:00", "LastPric": 33266.01},
                {"RptDt": "2026-10-30T00:00:00", "LastPric": 60897.5}]
        months, mtd = L.parse_average_chart(rows)
        self.assertEqual(months, [("2025-10", 22096.22), ("2026-09", 33266.01)])
        self.assertEqual(mtd, ("2026-10-30", 60897.5))

    def test_op_summary_and_averages(self):
        p = L.parse_op_summary([{"TckrSymb": "TOTAL A VISTA ", "NmbrTradesDay": 5, "ValueInThousand": 38555165.81, "Part2": 74.55}])
        self.assertAlmostEqual(p["TOTAL A VISTA"]["value"], 38_555_165_810.0)
        av = L.parse_daily_avg([{"TckrSymb": "M�s anterior", "VlmTradedDay": 33266.01, "NmbrTradesDay": 1},
                                {"TckrSymb": "Dia", "VlmTradedDay": 51381.41, "NmbrTradesDay": 2}])
        self.assertEqual([a["key"] for a in av], ["prev_month", "day"])   # a mis-encoded accent still matches
        self.assertEqual(L.parse_daily_avg([{"TckrSymb": "Mês", "VlmTradedDay": 1.0}])[0]["key"], "month")


class FlowParseTest(unittest.TestCase):
    ROWS = [["Institucionais", 302791587, 12.77, 314847911, 13.28, None],
            ["Institui��es Financeiras", 23433696, 0.99, 24450135, 1.03, None],
            ["Investidor Estrangeiro", 736420614, 31.07, 727835583, 30.71, None],
            ["Investidores Individuais", 116313051, 4.91, 108639369, 4.58, None],
            ["Outros", 6137504, 0.26, 9323455, 0.39, None]]

    def test_daily_table(self):
        p = flow.parse_daily(self.ROWS)
        self.assertEqual(set(p), {"institutional", "financial", "foreign", "individual", "other"})
        self.assertAlmostEqual(p["foreign"]["buy"] - p["foreign"]["sell"], 8_585_031_000.0)

    def test_cutoff_and_month(self):
        self.assertEqual(flow.cutoff_of(["Dados acumulados do in�cio do m�s at� o dia 28/10/2026."]), "2026-10-28")
        txt = ["Total de dados acumulados (Compras + Vendas) por tipo de Mercado do m�s anterior  (Setembro)."]
        self.assertEqual(flow.month_of(txt, "2026-10-05"), "2026-09")
        self.assertEqual(flow.month_of(["... (Dezembro)."], "2027-01-04"), "2026-12")
        self.assertEqual(flow.month_of(["... (Mar�o)."], "2026-04-02"), "2026-03")

    def test_monthly_table(self):
        cols = ["TckrSymb", "VistaRS", "VistaPart", "TermRS", "TermPart", "GeneralTotalRS", "GeneralTotalPart"]
        p = flow.parse_monthly(cols, [["Investidor Estrangeiro", 745195902476, 63, 148751304, 4, 863474991694, 62]])
        self.assertEqual(p["foreign"]["cash"], {"value": 745195902476.0, "share": 63})
        self.assertEqual(p["foreign"]["total"]["share"], 62)

    def test_daily_flows_difference_within_month(self):
        snap = lambda b, s: {"foreign": {"buy": b, "sell": s}}  # noqa: E731
        f = flow.daily_flows({"2026-09-30": snap(100.0, 90.0), "2026-10-01": snap(10.0, 12.0), "2026-10-02": snap(25.0, 20.0)})
        self.assertEqual([x["foreign_net"] for x in f], [10.0, -2.0, 7.0])   # 10-02: (25−10) − (20−12)
        self.assertTrue(f[1]["mtd_start"])
        self.assertEqual(f[1]["since"], "2026-10-01")
        self.assertEqual(f[2]["since"], "2026-10-02")

    def test_resample_and_rolling(self):
        obs = [("2026-01-05", 1.0), ("2026-01-06", 2.0), ("2026-02-02", 3.0)]
        self.assertEqual(flow.resample(obs, "M"), [("2026-01", 3.0, 2), ("2026-02", 3.0, 1)])
        self.assertEqual(flow.resample(obs, "W")[0], ("2026-01-05", 3.0, 2))
        self.assertEqual(flow.rolling_sum([("a", 1.0, 1), ("b", 2.0, 1), ("c", 3.0, 1)], 2), [("b", 3.0), ("c", 5.0)])


if __name__ == "__main__":
    unittest.main()
