"""BONDRV: spread statistics, differences of series, most-active ranking and the routes in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import bondrv, config


def daily(values, start="2025-01-01"):
    d0 = date.fromisoformat(start)
    return [((d0 + timedelta(days=i)).isoformat(), v) for i, v in enumerate(values)]


class Pure(unittest.TestCase):
    def test_stats(self):
        pts = daily([1.0 + 0.001 * i for i in range(400)])
        s = bondrv.stats(pts)
        self.assertAlmostEqual(s["last"], (1.0 + 0.399) * 100)
        self.assertAlmostEqual(s["chg_1w"], 0.7, places=6)              # 7 days × 0.1 bp
        self.assertAlmostEqual(s["chg_1y"], 36.5, places=6)
        self.assertEqual(s["pct_window"], 100.0)                        # last = max of the window
        self.assertGreater(s["z_window"], 1.5)
        self.assertEqual(bondrv.stats([]), {"last": None, "date": None})
        short = bondrv.stats(daily([1.0] * 5))
        self.assertIsNone(short["pct_window"])

    def test_diff_and_monthly(self):
        a = daily([2.0, 2.1, 2.2, 2.3])
        b = [("2025-01-02", 1.0)]
        self.assertEqual(bondrv.diff_series(a, b), [("2025-01-02", 1.1), ("2025-01-03", 1.2000000000000002), ("2025-01-04", 1.2999999999999998)])
        m = bondrv.monthly_mean([("2025-01-02", 1.0), ("2025-01-20", 3.0), ("2025-02-03", 5.0)])
        self.assertEqual(m, [("2025-01-01", 2.0), ("2025-02-01", 5.0)])
        self.assertEqual(bondrv.value_at(a, "2025-01-02"), 2.1)
        self.assertIsNone(bondrv.value_at(a, "2024-12-31"))

    def test_thin_and_z(self):
        pts = daily(list(range(1000)))
        t = bondrv.thin(pts, 100)
        self.assertLessEqual(len(t), 101)
        self.assertEqual(t[-1], pts[-1])
        z = bondrv.zscores([1.0, 2.0, 3.0, None])
        self.assertAlmostEqual(z[1], 0.0)
        self.assertIsNone(z[3])
        self.assertEqual(bondrv.zscores([1.0, None]), [None, None])

    def test_rank_active_and_snd_parse(self):
        from personalbb_worker.sources import snd_trades
        text = ("Mercado Secundário de Debêntures - Gerado em 12/12/2026 21:56:38\n\n"
                "Data\tEmissor\tCódigo do Ativo\tISIN\tQuantidade\tNúmero de Negócios\tPU Mínimo\tPU Médio\tPU Máximo\t% PU da Curva\n"
                "12/11/2026\tAURA ALMAS MINERACAO S.A.\tAALM12\tBRAALMDBS017\t778\t2\t1.028,901695\t1.028,917129\t1.028,932562\t101,32\n"
                "12/11/2026\tAEGEA\tAEGP19\tBRAEGPDBS079\t2300\t8\t661,328754\t661,328754\t661,328754\t97,70\n")
        rows = snd_trades.parse(text, "2026-12-11")
        self.assertEqual([r["code"] for r in rows], ["AALM12", "AEGP19"])
        self.assertAlmostEqual(rows[0]["pu_avg"], 1028.917129)
        self.assertEqual(rows[1]["trades"], 8)
        self.assertAlmostEqual(rows[1]["volume"], 2300 * 661.328754)
        items, totals = bondrv.rank_active(rows, {"AEGP19": {"rate": 7.1, "index_label": "IPCA + 7%"}})
        self.assertEqual([x["code"] for x in items], ["AEGP19", "AALM12"])
        self.assertEqual(items[0]["rate"], 7.1)
        self.assertEqual(items[0]["rank_trades"], 1)
        self.assertEqual(totals["trades"], 10)
        self.assertAlmostEqual(totals["top10_share"], 100.0)


class Routes(unittest.TestCase):
    def test_fixture_routes(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            us = bondrv.h_credit({"market": "US", "ids": "BAMLH0A0HYM2"})
            self.assertEqual(len(us["rows"]), len(bondrv.CREDIT))
            self.assertEqual(len(us["diffs"]), len(bondrv.DIFFS))
            self.assertEqual(list(us["history"]), ["BAMLH0A0HYM2"])
            self.assertTrue(us["fixture"])
            br = bondrv.h_credit({"market": "BR"})
            self.assertTrue(br["rows"])
            di = next(r for r in br["rows"] if r["family"] == "di_spread")
            self.assertAlmostEqual(di["spread_bp"], di["rate"] * 100)
            ipca = next(r for r in br["rows"] if r["family"] == "ipca")
            self.assertEqual(ipca["benchmark"], "NTN-B")
            self.assertIsNotNone(ipca["spread_bp"])
            m = bondrv.h_money({"years": "2"})
            self.assertEqual([s["id"] for s in m["series"]], ["CP_TBILL", "SOFR_TBILL", "EFFR_SOFR", "EURIBOR_ESTR", "CDI_SELIC"])
            self.assertTrue(all(s["points"] for s in m["series"]))
            a = bondrv.h_active({"market": "BR"})
            self.assertEqual(a["items"][0]["code"], "CCCC13")
            for bad in ({"market": "XX"},):
                with self.assertRaises(ValueError):
                    bondrv.h_credit(bad)
                with self.assertRaises(ValueError):
                    bondrv.h_active(bad)
            with self.assertRaises(ValueError):
                bondrv.h_money({"years": "x"})


if __name__ == "__main__":
    unittest.main()
