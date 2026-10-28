"""FOCUS: weekly behaviour, report table, Copom path, monthly table, OData filters and fixtures.

No network: rows have the shape of BCB Olinda Expectativas answers (ExpectativasMercadoAnuais,
ExpectativasMercadoSelic, ExpectativaMercadoMensais); values are from the 2026-10-23 survey where quoted."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, focus as F, store
from personalbb_worker.sources import bcb_olinda as O


def _a(ind, ref, d, med, n=100, det=None):
    return {"Indicador": ind, "IndicadorDetalhe": det, "Data": d, "DataReferencia": ref, "Media": med + 0.01, "Mediana": med,
            "DesvioPadrao": 0.2, "Minimo": med - 1, "Maximo": med + 1, "numeroRespondentes": n}


def _weekly_rows(ind, ref, asof, medians, det=None):
    """medians[0] = on asof, medians[k] = k weeks earlier (one survey date per week plus the day before)."""
    d0 = date.fromisoformat(asof)
    out = []
    for k, m in enumerate(medians):
        d = d0 - timedelta(days=7 * k)
        out += [_a(ind, ref, d.isoformat(), m, det=det), _a(ind, ref, (d - timedelta(days=1)).isoformat(), m + 9, det=det)]
    return out


class HelpersTest(unittest.TestCase):
    def test_streak(self):
        self.assertEqual(F.streak([1.0, 1.1, 1.2, 1.2]), {"dir": -1, "n": 2, "capped": False})
        self.assertEqual(F.streak([5, 5, 5, 4]), {"dir": 0, "n": 2, "capped": False})
        self.assertEqual(F.streak([4.001, 4.004, 3.0]), {"dir": 0, "n": 1, "capped": False})  # equal at the report's 2 decimals
        self.assertEqual(F.streak([2.0, 1.0, 0.5, 0.25, None]), {"dir": 1, "n": 3, "capped": False})
        self.assertEqual(F.streak([3, 3, 3]), {"dir": 0, "n": 2, "capped": True})  # unchanged for the whole window
        self.assertEqual(F.streak([None, 1.0]), {"dir": None, "n": 0, "capped": False})

    def test_on_or_before_skips_holidays(self):
        pts = {"2026-10-09": 1.0, "2026-10-13": 2.0}  # 10-12 holiday
        self.assertEqual(F.on_or_before(pts, "2026-10-12"), 1.0)
        self.assertIsNone(F.on_or_before(pts, "2026-10-01"))
        self.assertEqual(F.weekly(pts, date(2026, 10, 16), 1), [2.0, 1.0])


class SummaryTest(unittest.TestCase):
    def test_report_table(self):
        asof = "2026-10-23"
        rows0 = (_weekly_rows("IPCA", "2026", asof, [5.19, 5.22, 5.10, 5.05, 4.99, 4.95])
                 + _weekly_rows("Balança comercial", "2026", asof, [79.8, 79.0], det="Saldo")
                 + _weekly_rows("Balança comercial", "2026", asof, [370.0, 360.0], det="Exportações")
                 + [_a("IPCA", "2026", "2026-10-24", 9.99)])  # after asof: ignored
        rows5 = [_a("IPCA", "2026", asof, 5.2019, n=107)]
        s = F.summary(rows0, rows5, asof)
        self.assertEqual(s["years"], ["2026", "2027", "2028", "2029"])
        ipca = next(r for r in s["rows"] if r["key"] == "IPCA")["cells"]["2026"]
        self.assertEqual((ipca["now"], ipca["w1"], ipca["w4"]), (5.19, 5.22, 4.99))
        self.assertEqual(ipca["streak"], {"dir": -1, "n": 1, "capped": False})
        self.assertEqual((ipca["now5"], ipca["resp5"], ipca["resp"]), (5.2019, 107, 100))
        bc = next(r for r in s["rows"] if r["key"] == "BC")["cells"]["2026"]
        self.assertEqual(bc["now"], 79.8)  # Saldo, not Exportações
        self.assertEqual(next(r for r in s["rows"] if r["key"] == "EXP")["cells"]["2026"]["now"], 370.0)
        self.assertEqual(next(r for r in s["rows"] if r["key"] == "PIB")["cells"], {})

    def test_copom_path_order_and_held_meetings(self):
        asof, w4 = "2026-10-23", "2026-09-25"
        rows = [{"Data": asof, "Reuniao": m, "Mediana": v, "Media": v, "DesvioPadrao": 0.1, "Minimo": v - 1, "Maximo": v + 1,
                 "numeroRespondentes": 105} for m, v in (("R1/2027", 13.0), ("R8/2026", 13.25), ("R7/2026", 13.5))]
        rows += [{**rows[0], "Data": w4, "Mediana": 13.5}, {**rows[0], "Data": w4, "Reuniao": "R6/2026", "Mediana": 13.75}]
        p = F.path(rows)
        self.assertEqual([m["meeting"] for m in p["meetings"]], ["R7/2026", "R8/2026", "R1/2027"])  # R6 already held
        self.assertEqual((p["meetings"][2]["median"], p["meetings"][2]["w4"]), (13.0, 13.5))

    def test_months_sorted_by_year(self):
        rows = [{"Data": "2026-10-23", "DataReferencia": m, "Mediana": v, "Media": v, "DesvioPadrao": 0.1, "Minimo": 0, "Maximo": 1,
                 "numeroRespondentes": 93} for m, v in (("01/2027", 0.513), ("12/2026", 0.58), ("10/2026", 0.28))]
        self.assertEqual([m["month"] for m in F.months(rows)["months"]], ["10/2026", "12/2026", "01/2027"])


class HandlerTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "live")
        self._p.start()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'focus:%'")
        store.db().commit()

    def tearDown(self):
        self._p.stop()

    def test_summary_queries_and_cache(self):
        asof = "2026-10-23"
        rows0 = _weekly_rows("IPCA", "2026", asof, [5.19, 5.22, 5.1, 5.05, 4.99])
        with mock.patch.object(O, "_get", side_effect=[rows0, [_a("IPCA", "2026", asof, 5.2, 107)]]) as g:
            s = F.h_summary({})
            F.h_summary({})
        self.assertEqual(g.call_count, 2)  # base 0 window + base 1 on the survey date; then cached
        f0, f1 = g.call_args_list[0][0][2]["$filter"], g.call_args_list[1][0][2]["$filter"]
        self.assertIn("baseCalculo eq 0", f0)
        self.assertIn(f"Data eq '{asof}' and baseCalculo eq 1", f1)
        self.assertEqual(g.call_args_list[0][0][1], "ExpectativasMercadoAnuais")
        self.assertEqual((s["date"], s["source"], s["stale"]), (asof, O.SOURCE_FOCUS, False))

    def test_history_filters(self):
        obs = [{"Data": "2026-10-23", "Media": 81.3, "Mediana": 79.8, "DesvioPadrao": 13.7, "Minimo": 66.0, "Maximo": 156.7,
                "numeroRespondentes": 39}]
        with mock.patch.object(O, "_get", return_value=obs) as g:
            h = F.h_history({"ref": "2027"}, "bc")
        filt = g.call_args[0][2]["$filter"]
        self.assertEqual(filt, "Indicador eq 'Balança comercial' and DataReferencia eq '2027' and baseCalculo eq 0 "
                               "and IndicadorDetalhe eq 'Saldo'")
        self.assertEqual(g.call_args[0][2]["$orderby"], "Data")
        self.assertEqual((h["key"], h["obs"][0]["median"], h["unit"]), ("BC", 79.8, "US$ bi"))
        self.assertRaises(ValueError, F.h_history, {"ref": "27"}, "IPCA")
        self.assertRaises(ValueError, F.h_history, {}, "XYZ")
        self.assertRaises(ValueError, F.h_monthly, {"ind": "PIB"})
        self.assertRaises(ValueError, F.h_copom, {"base": "5"})


class FixtureTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "fixtures")
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_all_views(self):
        s = F.h_summary({})
        self.assertTrue(s["fixture"])
        main = [r for r in s["rows"] if r["main"]]
        self.assertEqual(len(main), 12)
        self.assertTrue(all(len(r["cells"]) == 4 for r in main))
        self.assertIsNotNone(main[0]["cells"][s["years"][0]]["now5"])
        self.assertEqual(len(F.h_copom({})["meetings"]), 16)
        m = F.h_monthly({"ind": "IPCA"})
        self.assertEqual(len(m["months"]), 24)
        self.assertEqual(set(m["ahead12"]), {"IPCA", "IGP-M"})
        self.assertGreater(len(F.h_history({"ref": "2027"}, "SELIC")["obs"]), 300)


if __name__ == "__main__":
    unittest.main()
