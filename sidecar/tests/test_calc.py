"""CALC: parser, frequency alignment, transformations and the handler (series fetch mocked)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import calc as W


def _monthly(start_year: int, values: list[float]) -> W.Series:
    obs = {}
    for i, v in enumerate(values):
        y, m = start_year + i // 12, i % 12 + 1
        obs[f"{y:04d}-{m:02d}-01"] = v
    return W.Series(obs, "M")


class ParserTest(unittest.TestCase):
    def test_precedence_and_ids(self):
        t = W.Parser("SGS:432 - SGS:13522 * 2").parse()
        self.assertEqual(t, ("bin", "-", ("series", "SGS:432"), ("bin", "*", ("series", "SGS:13522"), ("num", 2.0))))
        self.assertEqual(W.Parser("SGS:432-SGS:13522").parse()[1], "-")  # no spaces still subtracts
        self.assertEqual(W.Parser("ma(ipea:Dese_Pnad, 3)").parse(), ("call", "MA", ("series", "IPEA:DESE_PNAD"), [3.0]))
        self.assertEqual(W.Parser("-(IMF:NGDP_RPCH.BRA) ^ 2").parse()[0], "neg")
        self.assertEqual(W.Parser("1,5 * SGS:1").parse()[2], ("num", 1.5))
        self.assertEqual(W.series_ids(W.Parser("YOY(SGS:1) - YOY(FRED:CPIAUCSL)").parse()), ["SGS:1", "FRED:CPIAUCSL"])

    def test_errors(self):
        for bad in ("SGS:1 +", "FOO(SGS:1)", "(SGS:1", "SGS:1 SGS:2", "MA(SGS:1, X)", "$"):
            self.assertRaises(ValueError, lambda b=bad: W.Parser(b).parse())


class TransformTest(unittest.TestCase):
    def test_yoy_acc_ann(self):
        s = _monthly(2024, [1.0] * 24)  # 1% a month
        acc = W.call("ACC", s, [12])
        self.assertAlmostEqual(acc.obs["2024-12-01"], (1.01 ** 12 - 1) * 100)
        self.assertNotIn("2024-11-01", acc.obs)
        self.assertAlmostEqual(W.call("ANN", s, []).obs["2024-01-01"], (1.01 ** 12 - 1) * 100)
        lvl = _monthly(2024, [100 * 1.01 ** i for i in range(24)])
        yoy = W.call("YOY", lvl, [])
        self.assertAlmostEqual(yoy.obs["2025-01-01"], (1.01 ** 12 - 1) * 100)
        self.assertNotIn("2024-12-01", yoy.obs)

    def test_ma_diff_lag_rebase_log(self):
        s = _monthly(2025, [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(W.call("MA", s, [2]).obs, {"2025-02-01": 1.5, "2025-03-01": 2.5, "2025-04-01": 3.5})
        self.assertEqual(W.call("DIFF", s, []).obs["2025-04-01"], 1.0)
        self.assertEqual(W.call("LAG", s, [2]).obs, {"2025-03-01": 1.0, "2025-04-01": 2.0})
        self.assertEqual(W.call("REBASE", s, []).obs["2025-04-01"], 400.0)
        self.assertAlmostEqual(W.call("LOG", s, []).obs["2025-02-01"], math.log(2))
        self.assertRaises(ValueError, W.call, "MA", s, [])

    def test_daily_yoy_uses_nearby_date(self):
        d = W.Series({"2025-10-24": 5.0, "2026-10-26": 5.5}, "D")  # 2025-10-26 was a Sunday
        self.assertAlmostEqual(W.call("YOY", d, []).obs["2026-10-26"], 10.0)
        leap = W.Series({"2023-02-28": 4.0, "2024-02-29": 5.0}, "D")  # 29 Feb looks back to 28 Feb
        self.assertAlmostEqual(W.call("YOY", leap, []).obs["2024-02-29"], 25.0)


class AlignTest(unittest.TestCase):
    def test_daily_minus_monthly_uses_month_end(self):
        daily = W.Series({"2026-08-14": 15.0, "2026-08-31": 14.75, "2026-09-30": 14.5}, "D")
        monthly = W.Series({"2026-08-01": 5.0, "2026-09-01": 4.5}, "M")
        r = W.binary("-", daily, monthly)
        self.assertEqual(r.freq, "M")
        self.assertEqual(r.obs, {"2026-08-01": 9.75, "2026-09-01": 10.0})

    def test_scalars_and_division(self):
        s = W.Series({"2026-01-01": 2.0, "2026-02-01": 0.0}, "M")
        self.assertEqual(W.binary("/", 1.0, s).obs, {"2026-01-01": 0.5})  # 1/0 dropped
        self.assertEqual(W.binary("*", s, 3.0).obs["2026-01-01"], 6.0)
        self.assertEqual(W.evaluate(("neg", ("series", "X")), {"X": s}).obs["2026-01-01"], -2.0)

    def test_ipeadata_mid_month_dates_meet(self):
        a = W.Series({"2026-09-15": 3.0}, "M")
        b = W.Series({"2026-09-01": 1.0}, "M")
        self.assertEqual(W.binary("-", a, b).obs, {"2026-09-01": 2.0})


class HandlerTest(unittest.TestCase):
    def test_real_rate(self):
        today = date.today()
        months = [(today.replace(day=1) - timedelta(days=31 * i)).replace(day=1) for i in range(30)][::-1]
        selic = {"id": "SGS:432", "label": "Selic meta", "unit": "% a.a.", "freq": "D", "source": "BCB SGS", "ingested_at": "x",
                 "obs": [{"date": (m + timedelta(days=27)).isoformat(), "value": 14.0} for m in months]}
        ipca = {"id": "SGS:13522", "label": "IPCA 12 meses", "unit": "%", "freq": "M", "source": "BCB SGS", "ingested_at": "y",
                "obs": [{"date": m.isoformat(), "value": 4.5} for m in months]}
        with mock.patch("personalbb_worker.app._series", side_effect=lambda sid, years: {"SGS:432": selic, "SGS:13522": ipca}[sid]) as f:
            r = W.h_calc({"expr": "sgs:432 - sgs:13522", "years": "2"})
        self.assertEqual(f.call_args_list[0][0][1], 3)  # one extra year of history
        self.assertEqual(r["freq"], "M")
        self.assertTrue(all(o["value"] == 9.5 for o in r["obs"]))
        self.assertLessEqual(len(r["obs"]), 25)
        self.assertEqual([i["id"] for i in r["inputs"]], ["SGS:432", "SGS:13522"])
        self.assertRaises(ValueError, W.h_calc, {"expr": "2 + 2"})
        self.assertRaises(ValueError, W.h_calc, {"expr": ""})


if __name__ == "__main__":
    unittest.main()
