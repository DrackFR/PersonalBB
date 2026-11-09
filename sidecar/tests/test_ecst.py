"""ECON: change helpers, country resolution, Ipeadata/BCB/WEO parsing, SERIES dispatch and SGS window cache.

No network: IPEA_META mirrors Ipeadata odata4/Metadados rows (fields as published), CKAN mirrors
dadosabertos.bcb.gov.br package_search results, WEO mirrors IMF DataMapper /api/v1/<indicator>."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import os
import re
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import app, config, ecst, store
from personalbb_worker.sources import bcb


def _m(code, name, freq="Mensal", status="A", base="Macroeconômico", unit="(%)", fnt="IBGE/PIM-PF"):
    return {"SERCODIGO": code, "SERNOME": name, "SERCOMENTARIO": "", "SERATUALIZACAO": "2026-10-02T10:00:00-03:00",
            "BASNOME": base, "FNTSIGLA": fnt, "FNTNOME": "", "FNTURL": "", "PERNOME": freq, "UNINOME": unit, "MULNOME": None,
            "SERSTATUS": status, "TEMCODIGO": 1, "PAICODIGO": "BRA", "SERNUMERICA": True}


IPEA_META = {"value": [
    _m("PAN12_QIIGG12", "Produção industrial - indústria geral - quantum - índice"),
    _m("PIMPF_OLD", "Produção industrial - indústria geral (antiga)", status="I"),
    _m("PRECOS12_IPCA12", "IPCA - geral - índice (dez. 1993 = 100)", unit="-", fnt="IBGE/SNIPC"),
    _m("Dese_Pnad", "Taxa de desemprego (IBGE/Pnad)- INATIVA", freq="Anual", status="I", base="Social"),
]}
CKAN = [{"name": "10844-indice-de-precos-ao-consumidor-amplo-ipca---servicos", "title": "Índice de Preços ao Consumidor-Amplo (IPCA) - Serviços",
         "metadata_modified": "2026-09-08T20:28:55.621825"},
        {"name": "27528-cotistas-imoveis", "title": "Cotistas do segmento imóveis por faixa de crédito"},
        {"name": "ouvidorias-dos-bancos", "title": "Ouvidorias dos bancos - IPCA serviços"}]


def _obs(dates_values):
    return [{"date": d, "value": v} for d, v in dates_values]


class HelpersTest(unittest.TestCase):
    def test_year_ago(self):
        m = _obs([("2025-08-01", 1.0), ("2025-09-01", 2.0), ("2026-08-01", 3.0), ("2026-09-01", 4.0)])
        self.assertEqual(ecst.year_ago(m, "M")["value"], 2.0)
        self.assertIsNone(ecst.year_ago(_obs([("2025-08-01", 1.0), ("2026-09-01", 4.0)]), "M"))  # gap: no same month
        d = _obs([("2025-10-24", 5.0), ("2026-10-26", 6.0)])  # 2025-10-26 was a Sunday
        self.assertEqual(ecst.year_ago(d, "D")["value"], 5.0)
        self.assertEqual(ecst.year_ago(_obs([("2024-01-01", 3.4), ("2025-01-01", 2.3)]), "A")["value"], 3.4)

    def test_change_and_freq(self):
        self.assertAlmostEqual(ecst.change(110.0, 100.0, "pct"), 10.0)
        self.assertAlmostEqual(ecst.change(13.75, 15.0, "pp"), -1.25)
        self.assertIsNone(ecst.change(None, 1.0, "pp"))
        self.assertEqual(ecst.infer_freq(_obs([(f"2026-{m:02d}-01", 1) for m in range(1, 10)])), "M")
        self.assertEqual(ecst.infer_freq(_obs([(f"2026-10-{d:02d}", 1) for d in range(5, 24)])), "D")

    def test_row(self):
        s = {"obs": _obs([(f"{y}-{m:02d}-01", float(y * 100 + m)) for y in (2025, 2026) for m in range(1, 10)]), "unit": "índice",
             "freq": "M", "source": "BCB SGS", "ingested_at": "2026-10-28T00:00:00+00:00"}
        r = ecst.row("SGS:24364", ["IBC-Br", "IBC-Br"], "pct", s)
        self.assertEqual((r["last"]["value"], r["prev"]["value"]), (202609.0, 202608.0))
        self.assertAlmostEqual(r["yoy"], (202609 / 202509 - 1) * 100)
        self.assertEqual(len(r["spark"]), 18)
        self.assertIsNone(r["error"])
        self.assertEqual(ecst.row("X:1", ["x", "x"], "pp", {"obs": [], "error": "HTTP 500"})["error"], "HTTP 500")

    def test_resolve_country(self):
        cs = {"BRA": "Brazil", "ARG": "Argentina", "CHN": "China, People's Republic of", "USA": "United States", **ecst.GROUPS}
        with mock.patch.object(ecst, "countries", return_value=cs):
            self.assertEqual([ecst.resolve_country(x) for x in ("", "BR", "brasil", "USA", "argentina", "China", "mundo", "united states")],
                             ["BRA", "BRA", "BRA", "USA", "ARG", "CHN", "WEOWORLD", "USA"])
            self.assertIsNone(ecst.resolve_country("IPCA serviços"))
            self.assertIsNone(ecst.resolve_country("chin"))


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "live")
        self._p.start()
        path = os.path.join(_TMP, "ipea_meta.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(IPEA_META, f)
        self._f = mock.patch.object(ecst, "cached_file", return_value=(Path(path), {"fetched_epoch": 1.0, "fetched_at": "2026-10-28T00:00:00+00:00"}))
        self._f.start()
        ecst._ipea_mem["epoch"] = None
        store.db().execute("DELETE FROM kv WHERE k LIKE 'ckan:%' OR k LIKE 'sgs-title:%' OR k LIKE 'ipea:%' OR k LIKE 'fredsearch:%'")
        store.db().commit()

    def tearDown(self):
        self._f.stop()
        self._p.stop()

    def test_ipea_search_accents_and_order(self):
        hits = ecst.ipea_search(ecst.norm("producao INDUSTRIAL").split())
        self.assertEqual([h["id"] for h in hits], ["IPEA:PAN12_QIIGG12", "IPEA:PIMPF_OLD"])  # active first
        self.assertEqual(hits[0]["unit"], "(%)")
        self.assertNotIn("_text", hits[0])

    def test_ipea_series_case_and_levels(self):
        vals = {"value": [{"SERCODIGO": "Dese_Pnad", "VALDATA": "2014-01-01T00:00:00-02:00", "VALVALOR": 6.8, "NIVNOME": "Brasil", "TERCODIGO": "1"},
                          {"SERCODIGO": "Dese_Pnad", "VALDATA": "2014-01-01T00:00:00-02:00", "VALVALOR": 9.9, "NIVNOME": "Estados", "TERCODIGO": "33"},
                          {"SERCODIGO": "Dese_Pnad", "VALDATA": f"{date.today().year - 1}-01-01T00:00:00-03:00", "VALVALOR": 6.1, "NIVNOME": "Brasil", "TERCODIGO": "1"}]}
        with mock.patch.object(ecst, "get_json", return_value=vals) as g:
            s = ecst.ipea_series("DESE_PNAD", 20)  # the command line upper-cases ids
        self.assertIn("SERCODIGO='Dese_Pnad'", g.call_args[0][0])
        self.assertEqual(s["id"], "IPEA:Dese_Pnad")
        self.assertEqual([o["value"] for o in s["obs"]], [6.8, 6.1])  # Brasil level only
        self.assertEqual(s["freq"], "A")
        self.assertRaises(LookupError, ecst.ipea_series, "NOPE", 5)

    def test_sgs_search_requires_every_term_and_remembers_titles(self):
        with mock.patch.object(ecst, "get_json", return_value={"result": {"results": CKAN}}):
            hits = ecst.sgs_search("IPCA serviços")
        self.assertEqual([h["id"] for h in hits], ["SGS:10844"])
        self.assertEqual(bcb.meta("10844")[0], "IPCA serviços")  # catalogue label wins
        store.kv_set("sgs-title:99999", "Série buscada")
        self.assertEqual(bcb.meta("99999"), ("Série buscada", "", ""))

    def test_search_merges_sources(self):
        with mock.patch.object(ecst, "get_json", return_value={"result": {"results": CKAN}}), \
                mock.patch.object(config, "FRED_API_KEY", ""), \
                mock.patch("personalbb_worker.globalseries.search", return_value=([], {})):  # test_globalseries covers it
            r = ecst.search("IPCA")
        ids = [x["id"] for x in r["results"]]
        self.assertEqual(ids[0], "SGS:433")  # curated first
        self.assertIn("IPEA:PRECOS12_IPCA12", ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertRaises(ValueError, ecst.search, "  ")


class WeoTest(unittest.TestCase):
    def test_weo_table_and_series(self):
        y = date.today().year
        data = {k: {"values": {k: {"BRA": {str(yy): float(yy - 2000) for yy in range(1980, y + 6)}}}} for k, *_ in ecst.WEO}
        ind = {"indicators": {"NGDP_RPCH": {"source": "World Economic Outlook (October 2026)", "last-modified": "2026-10-08"}}}

        def fake(name, path, ttl=ecst.WEEK):
            meta = {"fetched_at": "2026-10-28T00:00:00+00:00", "fetched_epoch": 1.0}
            if name == "indicators":
                return ind, meta
            if name == "countries":
                return {"countries": {"BRA": {"label": "Brazil"}}}, meta
            return data[name[4:]], meta

        with mock.patch.object(config, "MODE", "live"), mock.patch.object(ecst, "_imf_file", side_effect=fake):
            w = ecst.h_weo({}, "bra")
            s = ecst.imf_series("ngdp_rpch.bra")
            self.assertRaises(LookupError, ecst.h_weo, {}, "XYZ")
            self.assertRaises(ValueError, ecst.imf_series, "NGDP_RPCH")
        self.assertEqual(w["years"][0], str(y - 5))
        self.assertEqual((w["first_projection"], w["vintage"]), (str(y), "World Economic Outlook (October 2026)"))
        self.assertEqual(w["rows"][0]["values"][str(y)], float(y - 2000))
        self.assertEqual((s["id"], s["freq"], s["obs"][-1]["date"]), ("IMF:NGDP_RPCH.BRA", "A", f"{y + 5}-12-31"))


class DispatchTest(unittest.TestCase):
    def test_series_route_and_dispatch(self):
        pat = next(p for p, fn in app.ROUTES_GET if fn is app.h_series)
        for sid in ("IPEA:PRECOS12_IPCA12", "IMF:NGDP_RPCH.BRA", "PTAX:EUR", "SGS:432"):
            self.assertTrue(re.match(pat, f"/api/series/{sid}"), sid)
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(ecst, "ipea_series", return_value={"id": "x"}) as f:
            app._series("IPEA:PRECOS12_IPCA12", 5)
        f.assert_called_once_with("PRECOS12_IPCA12", 5)
        with mock.patch.object(config, "MODE", "live"):
            self.assertRaises(ValueError, app._series, "XYZ:1", 5)

    def test_sgs_cache_tracks_window(self):
        today = date.today()
        rows = [{"data": (today - timedelta(days=30 * i)).strftime("%d/%m/%Y"), "valor": "1.0"} for i in range(3)]
        store.db().execute("DELETE FROM kv WHERE k='sgs:433'")
        store.db().commit()
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(bcb, "get_json", return_value=rows) as g:
            bcb.series("433", 2)
            bcb.series("433", 2)
            self.assertEqual(g.call_count, 1)
            bcb.series("433", 5)  # wider than fetched -> refetch (one call per 10-year window)
            self.assertEqual(g.call_count, 2)
            bcb.series("433", 3)
            self.assertEqual(g.call_count, 2)


class FixtureTest(unittest.TestCase):
    def test_fixture_country_and_search(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = ecst.h_econ({"q": "BR"})
            s = ecst.h_econ({"q": "selic"})
            w = ecst.h_weo({}, "ARG")
        self.assertEqual((r["kind"], r["iso3"]), ("country", "BRA"))
        self.assertEqual(sum(len(g["rows"]) for g in r["groups"]), len(ecst.BR_PANEL))
        self.assertTrue(all(x["source"].startswith("FIXTURE") for g in r["groups"] for x in g["rows"]))
        self.assertEqual(s["kind"], "search")
        self.assertEqual([x["id"] for x in s["results"]], ["SGS:432", "SGS:4189"])
        self.assertTrue(w["fixture"])


if __name__ == "__main__":
    unittest.main()
