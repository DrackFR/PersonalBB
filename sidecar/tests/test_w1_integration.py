"""Roadmap wave 1 wiring: SCREEN gets SCORE's metrics from the same CVM DFP zips (same numbers as SCORE, partial
without the previous year's zip, never zero), and the ASK exposure rules of the new routes (FFLD saved cases are
personal, SCORE / OPTA refresh is a side effect)."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import json
import os
import unittest
import zipfile
from unittest import mock

from personalbb_worker import ai_exposure as X
from personalbb_worker import app, store
from personalbb_worker.sources import cvm
from test_fscores import Y22, Y23, Y24, cvm_year

HEAD = ("CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;"
        "CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA")


def dfp_zip(year: int, cur: dict, prev: dict) -> str:
    """A minimal CVM DFP zip for one company (CD_CVM 1234): index + DRE/BPA/BPP/DFC_MI, ÚLTIMO and PENÚLTIMO."""
    rows = cvm_year("ÚLTIMO", f"{year}-12-31", cur) + cvm_year("PENÚLTIMO", f"{year - 1}-12-31", prev)
    path = os.path.join(_TMP, f"w1_dfp_cia_aberta_{year}.zip")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"dfp_cia_aberta_{year}.csv",
                   f"CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;DT_RECEB\nx;{year}-12-31;1;ACME;001234;{year + 1}-03-10\n"
                   .encode("latin-1"))
        for stmt in ("DRE", "BPA", "BPP", "DFC_MI"):
            lines = [HEAD] + [f"x;{year}-12-31;1;ACME;001234;g;REAL;{r['escala']};{r['ordem']};{r['dt_ini'] or ''};"
                              f"{r['dt_fim']};{r['cd_conta']};{r['ds_conta']};{r['value']!r};S"
                              for r in rows if r["statement"] == stmt]
            z.writestr(f"dfp_cia_aberta_{stmt}_con_{year}.csv", "\n".join(lines).encode("latin-1"))
    return path


class ScreenScoreMetricsTest(unittest.TestCase):
    def build(self, zips: dict) -> dict:
        def doc_zip(doc, year):
            if year not in zips:
                raise OSError(f"DFP {year} unavailable")
            return zips[year], {"fetched_at": f"t{len(zips)}"}
        store.db().execute("DELETE FROM screen_metric")
        store.kv_set("screen:v4:2024", "")
        with mock.patch.object(cvm, "_doc_zip", side_effect=doc_zip):
            cvm.build_screen_metrics(2024)
        row = store.one("SELECT metrics_json FROM screen_metric WHERE year=2024 AND cd_cvm='1234'")
        return json.loads(row["metrics_json"])

    def test_same_numbers_as_score_and_partial_without_previous_zip(self):
        z24 = dfp_zip(2024, Y24, Y23)
        z23 = dfp_zip(2023, Y23, dict(Y23, **Y22))
        m = self.build({2024: z24, 2023: z23})
        self.assertEqual((m["piotroski"], m["piotroski_max"]), (9, 9))
        self.assertAlmostEqual(m["altman_z"], 6.64275, places=5)       # Z''-EMS, as SCORE's ScreenHelperTest
        self.assertAlmostEqual(m["beneish_m"], -2.386113, places=5)
        self.assertEqual(m["beneish_flag"], 0.0)
        self.assertAlmostEqual(m["roe"], 80 / 560)                       # the existing metrics are untouched
        m = self.build({2024: z24})                                      # no DFP 2023: ΔROA, ΔLEVER, ΔTURN missing
        self.assertEqual((m["piotroski"], m["piotroski_max"]), (6, 6))
        self.assertIsNotNone(m["altman_z"])

    def test_scores_failure_leaves_them_missing_not_zero(self):
        z24 = dfp_zip(2024, Y24, Y23)
        from personalbb_worker import fscores
        with mock.patch.object(fscores, "screen_metrics", side_effect=RuntimeError("odd statements")):
            m = self.build({2024: z24})
        for k in fscores.SCREEN_KEYS:
            self.assertIsNone(m[k], k)
        self.assertAlmostEqual(m["receita"], 1000.0)


class ExposureTest(unittest.TestCase):
    FFLD = r"^/api/ffld/([A-Za-z0-9.\-]+)$"

    def test_new_routes_are_registered_and_classified(self):
        patterns = {p for p, _ in app.ROUTES_GET}
        for p in (r"^/api/cftc/screen$", r"^/api/fscore/([A-Za-z0-9.\-]+)/summary$", r"^/api/tscr$",
                  r"^/api/opta/([A-Za-z0-9.]+)$", self.FFLD):
            self.assertIn(p, patterns)
            self.assertIsNotNone(X.route_class(p), p)
        self.assertEqual(X.resolve("/api/fscore/WEGE3/summary", app.ROUTES_GET)[0], r"^/api/fscore/([A-Za-z0-9.\-]+)/summary$")

    def test_ffld_saved_cases_are_personal(self):
        self.assertIsNone(X.route_reason(self.FFLD, {}, False, ("WEGE3",)))
        for on in ("1", "true", "SIM", " on "):
            self.assertIn("cases=1", X.route_reason(self.FFLD, {"cases": on}, False, ("WEGE3",)))
        self.assertIsNone(X.route_reason(self.FFLD, {"cases": "1"}, True, ("WEGE3",)))
        self.assertTrue(X.listed(self.FFLD, False))

    def test_refresh_is_a_side_effect(self):
        fs, opta = r"^/api/fscore/([A-Za-z0-9.\-]+)$", r"^/api/opta/([A-Za-z0-9.]+)$"
        self.assertIsNotNone(X.route_reason(fs, {"refresh": "1"}, True, ("AAPL.US",)))
        self.assertIsNone(X.route_reason(fs, {}, False, ("AAPL.US",)))
        self.assertIsNotNone(X.route_reason(opta, {"refresh": "1"}, True, ("PETR4",)))
        self.assertIsNone(X.route_reason(opta, {"expiry": "all"}, False, ("PETR4",)))
        self.assertEqual(X.kv_class("fscore:v1:WEGE3:auto:1"), X.PUBLIC)


if __name__ == "__main__":
    unittest.main()
