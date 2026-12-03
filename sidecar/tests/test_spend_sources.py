"""ALTD WP3 category sources: Chicago Fed CARTS, Stone IVS, IBGE SIDRA PMC, BCB Pix by CNAE, NY Fed EHI. Pure parsers
on small inline samples (rows copied from the live files of 2026-12-03), the fixtures branches, the canary checks and
the cache plumbing. No network: every test runs with net._send patched to fail."""

from _isolation import TMP as _TMP  # noqa: F401

import io
import json
import time
import unittest
import zipfile
from datetime import date
from unittest import mock
from xml.sax.saxutils import escape

from personalbb_worker import config, net, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import bcb_olinda, bcb_pix, carts, fred, nyfed_ehi, sidra_pmc, stone_ivs


def _no_network(*a, **k):
    raise AssertionError("network call in a unit test")


def _drop_kv(*keys):
    for k in keys:
        store.db().execute("DELETE FROM kv WHERE k=?", (k,))
    store.db().commit()


class _Offline(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(net, "_send", _no_network)
        p.start()
        self.addCleanup(p.stop)

    def fixtures_mode(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)


# ------------------------------------------------------------------ CARTS

CARTS_CSV = """﻿Date,Weekly Index of Retail Trade,MRTS & MARTS,Projection for MARTS
08/07/2026,598092.197582438,,
08/14/2026,599834.489057207,599797,
08/21/2026,596804.291804308,,
08/28/2026,604457.021556048,,
09/07/2026,605595.639624939,,
09/14/2026,603933.479325993,605188,
09/21/2026,605071.401090703,,
09/28/2026,606151.479958365,,
10/07/2026,608417.764445312,,
10/14/2026,607390.258702752,,610947.025996795
10/21/2026,612049.083575759,,
10/28/2026,615930.997263357,,
"""
MANIFEST = {"data": {"cartsPdf": "https://api.data.chicagofed.org/CARTS/carts.pdf",
                     "retailAndFoodServicesSalesExAutoCsvCsv": "https://api.data.chicagofed.org/CARTS/retail-and-food-services-sales-ex-auto-csv.csv",
                     "retailAndFoodServicesPricesExAutoCsvCsv": "https://api.data.chicagofed.org/CARTS/retail-and-food-services-prices-ex-auto-csv.csv"}}


def _weeks(n: int, start=(2024, 1), level=500000.0) -> list:
    out, (y, m) = [], start
    while len(out) < n:
        for d in carts.WEEK_DAYS:
            out.append([f"{y:04d}-{m:02d}-{d:02d}", level])
            level += 100.0
        y, m = y + (m == 12), m % 12 + 1
    return out[:n]


class CartsTest(_Offline):
    def test_sales_url_from_manifest(self):
        self.assertEqual(carts.sales_url(MANIFEST), MANIFEST["data"]["retailAndFoodServicesSalesExAutoCsvCsv"])
        renamed = {"data": {"x": "https://api.data.chicagofed.org/CARTS/retail-and-food-services-sales-ex-auto-csv.csv"}}
        self.assertTrue(carts.sales_url(renamed).endswith("sales-ex-auto-csv.csv"))
        for bad in (None, [], {"data": []}, {"data": {"cartsPdf": "https://x/carts.pdf"}}):
            self.assertIsNone(carts.sales_url(bad))

    def test_parse_sales(self):
        got = carts.parse_sales(CARTS_CSV)
        self.assertEqual(len(got["weekly"]), 12)
        self.assertEqual(got["weekly"][0], ["2026-08-07", 598092.197582438])
        self.assertEqual(got["weekly"][-1][0], "2026-10-28")
        self.assertEqual(got["census"], {"2026-08": 599797.0, "2026-09": 605188.0})
        self.assertEqual(got["projection"], {"2026-10": 610947.025996795})

    def test_parse_sales_rejects_a_changed_file(self):
        with self.assertRaises(SourceError):
            carts.parse_sales("")
        with self.assertRaises(SourceError):
            carts.parse_sales("Week,Value\n10/07/2026,1\n")
        with self.assertRaises(SourceError):
            carts.parse_sales("Date,Weekly Index of Retail Trade\nnot a date,1\n")

    def test_monthly_prefers_census_then_projection(self):
        got = carts.parse_sales(CARTS_CSV)
        monthly, nowcast_from = carts.monthly_from(got["weekly"], got["census"], got["projection"])
        self.assertEqual(monthly, [["2026-08-31", 599797.0], ["2026-09-30", 605188.0], ["2026-10-31", 610947.026]])
        self.assertEqual(nowcast_from, "2026-10-31")
        # the published Census level is the mean of the month's four weeks (checked on the live file)
        sep = [v for d, v in got["weekly"] if d.startswith("2026-09")]
        self.assertAlmostEqual(sum(sep) / 4, 605188.0, places=0)

    def test_monthly_from_fred_weeks_only(self):
        weekly = _weeks(9)  # Jan and Feb complete, one week of March
        monthly, nowcast_from = carts.monthly_from(weekly)
        self.assertEqual([d for d, _ in monthly], ["2024-01-31", "2024-02-29"])
        self.assertEqual(monthly[0][1], 500150.0)
        self.assertEqual(nowcast_from, "2024-02-29")

    def test_check(self):
        weekly = _weeks(60)
        monthly, _ = carts.monthly_from(weekly)
        self.assertIn("60 semanas", carts.check({"weekly": weekly, "monthly": monthly}))
        with self.assertRaises(AssertionError):
            carts.check({"weekly": weekly[:20], "monthly": monthly})
        with self.assertRaises(AssertionError):
            carts.check({"weekly": weekly[::-1], "monthly": monthly})
        shifted = [[d[:8] + f"{int(d[8:]) + 1:02d}", v] for d, v in weekly]  # weeks ending on the 8th/15th/...
        with self.assertRaisesRegex(AssertionError, "7/14/21/28"):
            carts.check({"weekly": shifted, "monthly": monthly})
        with self.assertRaises(AssertionError):
            carts.check({"weekly": weekly, "monthly": []})

    def test_primary_reads_the_manifest_link(self):
        with mock.patch.object(net, "get_json", return_value=MANIFEST) as gj, \
                mock.patch.object(net, "get_bytes", return_value=CARTS_CSV.encode("utf-8")) as gb:
            got = carts._primary()
        gj.assert_called_once()
        self.assertEqual(gb.call_args[0][0], MANIFEST["data"]["retailAndFoodServicesSalesExAutoCsvCsv"])
        self.assertEqual(got["origin"], "chicagofed")
        self.assertEqual(got["nowcast_from"], "2026-10-31")

    def test_primary_survives_a_broken_manifest(self):
        with mock.patch.object(net, "get_json", side_effect=SourceError(carts.SOURCE, "HTTP 500")), \
                mock.patch.object(net, "get_bytes", return_value=CARTS_CSV.encode("utf-8")) as gb:
            got = carts._primary()
        self.assertEqual(gb.call_args[0][0], carts.SALES_CSV)
        self.assertEqual(got["url"], carts.SALES_CSV)

    def test_falls_back_to_fred(self):
        obs = [{"date": d, "value": v} for d, v in _weeks(8)]
        with mock.patch.object(carts, "_primary", side_effect=SourceError(carts.SOURCE, "HTTP 404")), \
                mock.patch.object(fred, "series", return_value={"obs": obs, "error": None}):
            got = carts._fetch()
        self.assertEqual(got["origin"], "fred")
        self.assertEqual(got["url"], carts.FRED_URL)
        self.assertIn("HTTP 404", got["fallback_reason"])
        self.assertEqual(len(got["monthly"]), 2)
        with mock.patch.object(carts, "_primary", side_effect=SourceError(carts.SOURCE, "HTTP 404")), \
                mock.patch.object(fred, "series", return_value={"obs": [], "error": "down"}):
            with self.assertRaises(SourceError):
                carts._fetch()

    def test_data_through_the_cache(self):
        _drop_kv(carts.KEY)
        self.addCleanup(_drop_kv, carts.KEY)
        live = {"weekly": [["2026-10-28", 1.0]], "monthly": [["2026-10-31", 1.0]], "nowcast_from": None,
                "origin": "chicagofed", "url": carts.SALES_CSV}
        with mock.patch.object(carts, "_fetch", return_value=live):
            got = carts.data()
        self.assertEqual(got["source"], "Chicago Fed CARTS")
        self.assertFalse(got["fixture"])
        self.assertFalse(got["stale"])
        with mock.patch.object(carts, "_fetch", side_effect=AssertionError("cached copy expected")):
            self.assertEqual(carts.data()["weekly"], [["2026-10-28", 1.0]])

    def test_an_old_fred_copy_is_never_stored_as_fresh(self):
        """The Chicago Fed file and FRED both down: fred.series answers with its own old copy (stale=True, keyless or
        keyed). CARTS serves its previous record as stale rather than storing that copy as fresh over a newer one."""
        _drop_kv(carts.KEY)
        self.addCleanup(_drop_kv, carts.KEY)
        weekly = _weeks(60)
        monthly, nowcast_from = carts.monthly_from(weekly)
        newer = {"weekly": weekly, "monthly": monthly, "nowcast_from": nowcast_from, "origin": "chicagofed",
                 "url": carts.SALES_CSV}
        store.kv_set(carts.KEY, json.dumps({"epoch": time.time() - carts.TTL - 60,
                                            "ingested_at": "2026-12-02T10:00:00+00:00", "data": newer}))
        old_fred = {"obs": [{"date": d, "value": v} for d, v in _weeks(20)], "stale": True, "error": "URLError offline"}
        with mock.patch.object(carts, "_primary", side_effect=SourceError(carts.SOURCE, "URLError offline")), \
                mock.patch.object(fred, "series", return_value=old_fred):
            got = carts.data()
            self.assertEqual((got["origin"], got["stale"]), ("chicagofed", True))
            self.assertEqual(got["weekly"][-1], weekly[-1])
            self.assertEqual(got["fetched_at"], "2026-12-02T10:00:00+00:00")
            self.assertEqual(json.loads(store.kv_get(carts.KEY))["data"]["origin"], "chicagofed")  # not overwritten
            _drop_kv(carts.KEY)  # no copy of our own: the failure shows, not an old copy labelled fresh
            with self.assertRaisesRegex(SourceError, "FRED"):
                carts.data()

    def test_fixtures(self):
        self.fixtures_mode()
        got = carts.data()
        self.assertTrue(got["fixture"])
        self.assertTrue(all(int(d[8:]) in carts.WEEK_DAYS for d, _ in got["weekly"]))
        self.assertTrue(got["monthly"])
        self.assertIn("semanas", carts.check(got))


# ------------------------------------------------------------------ Stone IVS

STONE_PAGE = """
<a href="https://conteudo.stone.com.br/wp-content/uploads/2026/11/dataset_de_divulgacao_outubro_2026.csv">Outubro</a>
<a href='/wp-content/uploads/2026/10/dataset_de_divulgacao_setembro_2026-1.csv'>Setembro</a>
<a href="https://conteudo.stone.com.br/wp-content/uploads/2026/11/indice-abrasel-stone-outubro-2026.csv">Abrasel</a>
<a href="https://conteudo.stone.com.br/wp-content/uploads/2026/11/outro-arquivo.csv">x</a>
<a href="https://conteudo.stone.com.br/wp-content/uploads/2026/11/dataset_de_divulgacao_brumario_2026.csv">x</a>
"""
STONE_CSV = """mes,indice_stone,indice_stone_yoy_change,indice_stone_seasonally_adj,indice_stone_seasonally_adj_mom_change,uf / país,setor de atividade,tipo,região
2025-10-01,54.7,2.5,58.6,1.2,Brasil,"tecidos, vestuário e calçados",físico,Brasil
2026-10-01,51.8,-5.3,55.7,-0.3,Brasil,"tecidos, vestuário e calçados",físico,Brasil
2025-10-01,83.4,2.7,82.3,0.9,Brasil,geral restrito,físico,Brasil
2026-10-01,88.3,5.9,87.1,0.5,Brasil,geral restrito,físico,Brasil
2026-10-01,70.0,1.0,70.0,0.1,Pernambuco,geral restrito,físico,Nordeste
2026-10-01,10.0,1.0,10.0,0.1,Brasil,setor novo,físico,Brasil
"""
ABRASEL_CSV = """mes;indice_stone;indice_stone_yoy_change;indice_stone_seasonally_adj;indice_stone_seasonally_adj_mom_change;uf / país;setor de atividade;região
2022-01-01;90,5;-7,1;97,2;-5,9;Brasil;abrasel;Brasil
2022-02-01;84,1;-0,4;102,5;5,5;Brasil;abrasel;Brasil
2022-03-01;89,9;31,5;102,9;0,4;Brasil;abrasel;Brasil
"""


class StoneTest(_Offline):
    def test_find_links(self):
        got = stone_ivs.find_links(STONE_PAGE)
        self.assertEqual([ym for ym, _ in got["ivs"]], ["2026-09", "2026-10"])
        self.assertEqual(got["ivs"][0][1],
                         "https://conteudo.stone.com.br/wp-content/uploads/2026/10/dataset_de_divulgacao_setembro_2026-1.csv")
        self.assertEqual(got["abrasel"], [["2026-10", "https://conteudo.stone.com.br/wp-content/uploads/2026/11/indice-abrasel-stone-outubro-2026.csv"]])
        self.assertEqual(stone_ivs.find_links(""), {"ivs": [], "abrasel": []})

    def test_guess_links(self):
        got = stone_ivs.guess_links(date(2026, 12, 3))
        self.assertEqual(got["ivs"][0], ["2026-11", f"{stone_ivs.UPLOADS}/2026/12/dataset_de_divulgacao_novembro_2026.csv"])
        self.assertEqual(got["ivs"][1], ["2026-10", f"{stone_ivs.UPLOADS}/2026/11/dataset_de_divulgacao_outubro_2026.csv"])
        self.assertEqual(got["abrasel"][1][1], f"{stone_ivs.UPLOADS}/2026/11/indice-abrasel-stone-outubro-2026.csv")
        jan = stone_ivs.guess_links(date(2027, 1, 10))
        self.assertEqual(jan["ivs"][0], ["2026-12", f"{stone_ivs.UPLOADS}/2027/01/dataset_de_divulgacao_dezembro_2026.csv"])

    def test_parse_comma_file(self):
        got = stone_ivs.parse(STONE_CSV)
        self.assertEqual(set(got), {"vestuario", "geral_restrito"})
        self.assertEqual(got["vestuario"]["points"], [["2025-10-31", 54.7], ["2026-10-31", 51.8]])
        self.assertEqual(got["vestuario"]["yoy"], [["2025-10-31", 0.025], ["2026-10-31", -0.053]])
        self.assertEqual(got["geral_restrito"]["points"][-1], ["2026-10-31", 88.3])  # the state row is not Brazil

    def test_parse_semicolon_file(self):
        got = stone_ivs.parse(ABRASEL_CSV)
        self.assertEqual(got["restaurantes"]["points"], [["2022-01-31", 90.5], ["2022-02-28", 84.1], ["2022-03-31", 89.9]])
        self.assertEqual([v for _, v in got["restaurantes"]["yoy"]], [-0.071, -0.004, 0.315])

    def test_parse_reads_the_decimal_mark_of_each_value(self):
        """The delimiter does not decide the decimal mark: a ';' file with dot decimals is not read 10 times too large,
        and a ',' file with quoted decimal commas does not lose its values."""
        got = stone_ivs.parse(ABRASEL_CSV.replace(",", "."))  # the same Abrasel rows written with dot decimals
        self.assertEqual(got["restaurantes"]["points"], [["2022-01-31", 90.5], ["2022-02-28", 84.1], ["2022-03-31", 89.9]])
        self.assertEqual([v for _, v in got["restaurantes"]["yoy"]], [-0.071, -0.004, 0.315])
        quoted = stone_ivs.parse(STONE_CSV.replace("2025-10-01,54.7,2.5,", '2025-10-01,"54,7","2,5",'))
        self.assertEqual(quoted["vestuario"]["points"][0], ["2025-10-31", 54.7])
        self.assertEqual(quoted["vestuario"]["yoy"][0], ["2025-10-31", 0.025])

    def test_parse_rejects_changed_files(self):
        with self.assertRaises(SourceError):
            stone_ivs.parse("")
        with self.assertRaises(SourceError):
            stone_ivs.parse("mes,valor\n2026-10-01,1\n")
        with self.assertRaises(SourceError):
            stone_ivs.parse(STONE_CSV.replace("Brasil,", "Ceará,"))

    def test_check(self):
        acts = {s: {"points": [["2026-10-31", 1.0]], "yoy": []} for s in stone_ivs.IVS_SLUGS}
        links = stone_ivs.find_links(STONE_PAGE)
        self.assertIn("até 2026-10", stone_ivs.check(links, acts, date(2026, 12, 3)))
        with self.assertRaises(AssertionError):
            stone_ivs.check({"ivs": []}, acts, date(2026, 12, 3))
        with self.assertRaises(AssertionError):
            stone_ivs.check(links, {k: v for k, v in acts.items() if k != "farmacia"}, date(2026, 12, 3))
        with self.assertRaises(AssertionError):
            stone_ivs.check(links, acts, date(2027, 3, 1))

    def test_fetch_from_the_page(self):
        def get_bytes(url, source, *a, **k):
            if url == stone_ivs.PAGE:
                return STONE_PAGE.encode()
            if "abrasel" in url:
                return ABRASEL_CSV.encode()
            if "outubro" in url:
                return STONE_CSV.encode()
            raise SourceError(source, "HTTP 404")
        with mock.patch.object(net, "get_bytes", side_effect=get_bytes):
            got = stone_ivs._fetch()
        self.assertEqual(got["discovered"], "page")
        self.assertIn("outubro", got["files"]["ivs"])
        self.assertIn("restaurantes", got["activities"])
        self.assertEqual(got["through"], "2026-10")
        self.assertEqual(got["errors"], [])

    def test_fetch_guesses_when_the_page_fails(self):
        _drop_kv(stone_ivs.KEY)  # no previous restaurants series to keep

        def get_bytes(url, source, *a, **k):
            if url == stone_ivs.PAGE:
                raise SourceError(source, "HTTP 503")
            if "dataset_de_divulgacao" in url:
                return STONE_CSV.encode()
            raise SourceError(source, "HTTP 404")
        with mock.patch.object(net, "get_bytes", side_effect=get_bytes):
            got = stone_ivs._fetch()
        self.assertEqual(got["discovered"], "guess")
        self.assertTrue(any("HTTP 503" in e for e in got["errors"]))
        self.assertTrue(any("Abrasel" in e for e in got["errors"]))
        self.assertNotIn("restaurantes", got["activities"])

    def test_a_failed_abrasel_download_keeps_the_previous_restaurants(self):
        """The IVS file downloads but Abrasel-Stone fails: the cached restaurants series is kept with the time it was
        downloaded (spend serves it as stale) instead of being dropped from a record stored as fresh for 12 h."""
        _drop_kv(stone_ivs.KEY)
        self.addCleanup(_drop_kv, stone_ivs.KEY)
        rest = {"points": [["2025-09-30", 90.0], ["2026-09-30", 92.0]], "yoy": [["2026-09-30", 0.022]]}
        old = {"activities": {"geral_restrito": {"points": [["2026-09-30", 87.0]], "yoy": []}, "restaurantes": rest},
               "files": {"ivs": "u1", "abrasel": "u2"}, "through": "2026-09", "discovered": "page", "errors": []}

        def expired(data, ingested_at):
            store.kv_set(stone_ivs.KEY, json.dumps({"epoch": time.time() - stone_ivs.TTL - 60,
                                                    "ingested_at": ingested_at, "data": data}))

        def get_bytes(url, source, *a, **k):
            if url == stone_ivs.PAGE:
                return STONE_PAGE.encode()
            if "dataset_de_divulgacao" in url:
                return STONE_CSV.encode()
            raise SourceError(source, "HTTP 503")  # both Abrasel-Stone candidates
        expired(old, "2026-11-01T10:00:00+00:00")
        with mock.patch.object(net, "get_bytes", side_effect=get_bytes):
            got = stone_ivs.data()
        self.assertFalse(got["stale"])  # the IVS activities are fresh
        self.assertEqual(got["activities"]["geral_restrito"]["points"][-1], ["2026-10-31", 88.3])
        self.assertEqual(got["activities"]["restaurantes"], rest)
        self.assertEqual(got["kept"], {"restaurantes": "2026-11-01T10:00:00+00:00"})
        self.assertEqual(got["files"]["abrasel"], "u2")
        self.assertTrue(any("HTTP 503" in e for e in got["errors"]))
        # still failing at the next refresh: the series keeps the time it was really downloaded
        expired(json.loads(store.kv_get(stone_ivs.KEY))["data"], "2026-12-03T10:00:00+00:00")
        with mock.patch.object(net, "get_bytes", side_effect=get_bytes):
            self.assertEqual(stone_ivs.data()["kept"], {"restaurantes": "2026-11-01T10:00:00+00:00"})

        def back(url, source, *a, **k):  # Abrasel-Stone answers again: its new series replaces the kept one
            return ABRASEL_CSV.encode() if "abrasel" in url else get_bytes(url, source)
        expired(json.loads(store.kv_get(stone_ivs.KEY))["data"], "2026-12-03T10:00:00+00:00")
        with mock.patch.object(net, "get_bytes", side_effect=back):
            got = stone_ivs.data()
        self.assertEqual(got["kept"], {})
        self.assertEqual(got["activities"]["restaurantes"]["points"][0], ["2022-01-31", 90.5])

    def test_fixtures(self):
        self.fixtures_mode()
        got = stone_ivs.data()
        self.assertTrue(got["fixture"])
        self.assertEqual(set(got["activities"]), set(stone_ivs.ACTIVITIES))
        yoy = [v for _, v in got["activities"]["vestuario"]["yoy"]]
        self.assertTrue(yoy and all(abs(v) < 0.5 for v in yoy))


# ------------------------------------------------------------------ SIDRA PMC

H8880 = {"NC": "Nível Territorial (Código)", "NN": "Nível Territorial", "MC": "Unidade de Medida (Código)",
         "MN": "Unidade de Medida", "V": "Valor", "D1C": "Brasil (Código)", "D1N": "Brasil", "D2C": "Variável (Código)",
         "D2N": "Variável", "D3C": "Mês (Código)", "D3N": "Mês", "D4C": "Tipos de índice (Código)", "D4N": "Tipos de índice"}
H8882 = {**H8880, "D5C": "Atividades (Código)", "D5N": "Atividades"}


def _sidra(v, var, ym, act=None):
    row = {"NC": "1", "NN": "Brasil", "MC": "30", "MN": "Número-índice", "V": v, "D1C": "1", "D1N": "Brasil",
           "D2C": var, "D2N": "PMC", "D3C": ym, "D3N": ym, "D4C": "56734", "D4N": "Índice de volume de vendas"}
    if act:
        row.update({"D5C": act, "D5N": act})
    return row


class PmcTest(_Offline):
    def test_url(self):
        self.assertEqual(sidra_pmc.url("8880", 2),
                         "https://apisidra.ibge.gov.br/values/t/8880/n1/all/v/7169,11709/p/last%202/c11046/56734")
        self.assertTrue(sidra_pmc.url("8882").endswith("/p/last%20132/c11046/56734/c85/all"))
        self.assertTrue(sidra_pmc.url("8883").endswith("/c11046/56736/c85/103159,2762,56741"))

    def test_parse_total(self):
        rows = [H8880, _sidra("100.50000", "7169", "202508"), _sidra("101.20000", "7169", "202509"),
                _sidra("2.8", "11709", "202508"), _sidra("1.7", "11709", "202509")]
        got = sidra_pmc.parse(rows, "8880")
        self.assertEqual(got, {"TOTAL": {"points": [["2025-08-31", 100.5], ["2025-09-30", 101.2]],
                                         "yoy": [["2025-08-31", 0.028], ["2025-09-30", 0.017]]}})

    def test_parse_activities_and_missing_cells(self):
        rows = [H8882, _sidra("114.11331", "7169", "202509", "90671"), _sidra("-", "7169", "202509", "90673"),
                _sidra("5.3", "11709", "202509", "90671"), _sidra("...", "11709", "202509", "90673"),
                _sidra("abc", "7169", "202508", "90673")]
        got = sidra_pmc.parse(rows, "8882")
        self.assertEqual(got["90671"], {"points": [["2025-09-30", 114.11331]], "yoy": [["2025-09-30", 0.053]]})
        self.assertEqual(got["90673"]["points"], [["2025-08-31", None], ["2025-09-30", None]])
        self.assertEqual(got["90673"]["yoy"], [])

    def test_parse_rejects_bad_answers(self):
        for bad in ([], [H8880], {"erro": 1}, [{"V": "Valor"}, {"V": "1"}]):
            with self.assertRaises(SourceError):
                sidra_pmc.parse(bad, "8880")
        with self.assertRaises(SourceError):
            sidra_pmc.parse([H8880, {"V": "1", "D3C": "bad"}], "8880")

    def test_series_through_the_cache(self):
        key = "spend:pmc:8880:v1"
        _drop_kv(key)
        self.addCleanup(_drop_kv, key)
        rows = [H8880, _sidra("100.5", "7169", "202509"), _sidra("1.7", "11709", "202509")]
        with mock.patch.object(net, "get_json", return_value=rows) as gj:
            got = sidra_pmc.series("TOTAL")
        self.assertIn("/t/8880/", gj.call_args[0][0])
        self.assertEqual(got["points"], [["2025-09-30", 100.5]])
        self.assertEqual(got["source"], "IBGE PMC (SIDRA 8880)")
        self.assertFalse(got["fixture"])
        with self.assertRaises(LookupError):
            sidra_pmc.series("99999")

    def test_non_json_answer_is_a_provider_failure(self):
        key = "spend:pmc:8881:v1"
        _drop_kv(key)
        with mock.patch.object(net, "get_json", side_effect=ValueError("Expecting value")):
            with self.assertRaises(SourceError):
                sidra_pmc.table_data("8881")

    def test_fixtures(self):
        self.fixtures_mode()
        got = sidra_pmc.series("90673")
        self.assertTrue(got["fixture"])
        dates = [d for d, _ in got["points"]]
        self.assertEqual(dates, sorted(set(dates)))
        self.assertTrue(all(abs(v) < 0.5 for _, v in got["yoy"]))


# ------------------------------------------------------------------ BCB Pix

def _pix_rows(first: str, last: str) -> list:
    rows, ym = [], first
    while ym <= last:
        am = int(ym.replace("-", ""))
        rows += [{"AnoMes": am, "cnssecao": "G - Comercio, reparacao de veiculos automotores e motocicletas",
                  "qtlanliq": 10, "vllanliq": 1000.5},
                 {"AnoMes": am, "cnssecao": "G - Comercio, reparacao de veiculos automotores e motocicletas",
                  "qtlanliq": 5, "vllanliq": 500.25},
                 {"AnoMes": am, "cnssecao": "I - Alojamento e alimentacao", "qtlanliq": 3, "vllanliq": 300.0},
                 {"AnoMes": am, "cnssecao": "Pessoa fisica", "qtlanliq": 1, "vllanliq": 10.0}]
        ym = bcb_pix.shift(ym, 1)
    return rows


class PixTest(_Offline):
    def test_helpers(self):
        self.assertEqual(bcb_pix.section_of("G - Comercio, reparacao de veiculos"), "G")
        self.assertEqual(bcb_pix.section_of("I-Alojamento"), "I")
        self.assertEqual(bcb_pix.section_of("Pessoa fisica"), "PF")
        self.assertIsNone(bcb_pix.section_of("Nao informado"))
        self.assertIsNone(bcb_pix.section_of(None))
        self.assertEqual(bcb_pix.shift("2020-11", 2), "2021-01")
        self.assertEqual(bcb_pix.shift("2021-01", -1), "2020-12")
        self.assertEqual(bcb_pix.month_end("2024-02"), "2024-02-29")
        self.assertEqual(bcb_pix.last_complete(date(2026, 1, 15)), "2025-12")
        self.assertEqual(bcb_pix.chunks("2020-11", "2021-12", 6),
                         [("2020-11", "2021-04"), ("2021-05", "2021-10"), ("2021-11", "2021-12")])
        self.assertEqual(bcb_pix.chunks("2021-01", "2020-12"), [])

    def test_aggregate(self):
        rows = _pix_rows("2025-09", "2025-10") + [
            {"AnoMes": 202510, "naturezarel": "P2P", "cnssecao": "G - Comercio", "qtlanliq": 99, "vllanliq": 9e9},
            {"AnoMes": 202511, "cnssecao": "G - Comercio", "qtlanliq": 1, "vllanliq": 1.0},
            {"AnoMes": "bad", "cnssecao": "G - Comercio", "qtlanliq": 1, "vllanliq": 1.0}, "not a row"]
        got = bcb_pix.aggregate(rows, "2025-09", "2025-10")
        self.assertEqual(sorted(got), ["2025-09", "2025-10"])
        self.assertEqual(got["2025-10"]["G"], [1500.75, 15])
        self.assertEqual(got["2025-10"]["I"], [300.0, 3])
        self.assertEqual(got["2025-10"]["PF"], [10.0, 1])

    def test_series_total_and_section(self):
        got = {"months": {"2025-09": {"G": [10.0, 1], "I": [5.0, 2]}, "2025-10": {"I": [6.0, 3]}},
               "provisional": "2025-10", "fetched_at": "2025-11-05T00:00:00+00:00", "stale": False, "fixture": False,
               "source": "BCB", "url": bcb_pix.PAGE}
        total = bcb_pix.series("TOTAL", got)
        self.assertEqual(total["points"], [["2025-09-30", 15.0], ["2025-10-31", 6.0]])
        self.assertEqual(total["counts"], [["2025-09-30", 3], ["2025-10-31", 3]])
        self.assertEqual(total["provisional_from"], "2025-10-31")
        self.assertEqual(bcb_pix.series("g", got)["points"], [["2025-09-30", 10.0], ["2025-10-31", None]])
        with self.assertRaises(LookupError):
            bcb_pix.series("Z", got)
        with self.assertRaises(LookupError):
            bcb_pix.series("Q", got)

    def test_full_then_incremental_fetch(self):
        calls = []

        def rows(a, b):
            calls.append((a, b))
            return _pix_rows(a, b)
        with mock.patch.object(bcb_pix, "_rows", side_effect=rows), \
                mock.patch.object(bcb_pix, "_previous", return_value=None), \
                mock.patch.object(bcb_pix, "last_complete", return_value="2021-08"):
            full = bcb_pix._fetch()
        self.assertEqual(calls, [("2020-11", "2021-04"), ("2021-05", "2021-08")])
        self.assertEqual(min(full["months"]), "2020-11")
        self.assertEqual(max(full["months"]), "2021-08")
        old = {"months": {**full["months"], "2021-08": {"G": [1.0, 1]}}, "full_epoch": time.time()}
        calls.clear()
        with mock.patch.object(bcb_pix, "_rows", side_effect=rows), \
                mock.patch.object(bcb_pix, "_previous", return_value=old), \
                mock.patch.object(bcb_pix, "last_complete", return_value="2021-09"):
            inc = bcb_pix._fetch()
        self.assertEqual(calls, [("2021-06", "2021-09")])  # the last REFETCH_MONTHS months again, plus the new one
        self.assertEqual(inc["months"]["2021-08"]["G"], [1500.75, 15])  # re-read, not the old value
        self.assertEqual(inc["months"]["2020-11"], full["months"]["2020-11"])
        self.assertEqual(inc["full_epoch"], old["full_epoch"])
        calls.clear()
        with mock.patch.object(bcb_pix, "_rows", side_effect=rows), \
                mock.patch.object(bcb_pix, "_previous", return_value={**old, "full_epoch": time.time() - bcb_pix.FULL_EVERY - 5}), \
                mock.patch.object(bcb_pix, "last_complete", return_value="2021-09"):
            bcb_pix._fetch()
        self.assertEqual(calls[0][0], bcb_pix.FIRST)  # a month later the whole history is read again

    def test_fetch_never_drops_months_on_an_empty_answer(self):
        """Unified empty-chunk rule in _fetch: cached months in an empty chunk are kept (no error); leading empty
        chunks before any data are accepted; a single-month newest chunk [last..last] may be empty; any other empty
        chunk starting before last raises SourceError."""
        old = {"months": {bcb_pix.shift("2020-11", k): {"G": [1.0, 1]} for k in range(10)},  # 2020-11 .. 2021-08
               "full_epoch": time.time()}

        def fetch(prev, last, rows):
            with mock.patch.object(bcb_pix, "_rows", side_effect=rows), \
                    mock.patch.object(bcb_pix, "_previous", return_value=prev), \
                    mock.patch.object(bcb_pix, "last_complete", return_value=last):
                return bcb_pix._fetch()
        got = fetch(old, "2021-09", lambda a, b: _pix_rows(a, min(b, "2021-08")))  # 2021-09 not published yet
        self.assertEqual((min(got["months"]), max(got["months"])), ("2020-11", "2021-08"))
        self.assertEqual(got["months"]["2021-08"]["G"], [1500.75, 15])
        got = fetch(old, "2021-09", lambda a, b: _pix_rows("2021-09", "2021-09"))  # only the new month came back
        self.assertEqual(sorted(got["months"]), [bcb_pix.shift("2020-11", k) for k in range(11)])
        self.assertEqual(got["months"]["2021-07"], {"G": [1.0, 1]})  # kept, not dropped
        # cached old chunk empty while newer chunk has data -> cached months kept, no drop, no error
        got = fetch({**old, "full_epoch": 1.0}, "2021-09",
                    lambda a, b: [] if a <= "2021-02" <= b else _pix_rows(a, b))
        self.assertEqual(sorted(got["months"]), [bcb_pix.shift("2020-11", k) for k in range(11)])
        self.assertEqual(got["months"]["2021-02"], {"G": [1.0, 1]})
        # total outage (zero P2B months returned across the entire refresh) -> SourceError so stale cache is served
        for case, prev in (("incremental", old), ("full re-read", {**old, "full_epoch": 1.0})):
            with self.subTest(case), self.assertRaisesRegex(SourceError, "no P2B month"):
                fetch(prev, "2021-09", lambda a, b: [])
        got = fetch(None, "2021-05", lambda a, b: [] if a == "2021-05" else _pix_rows(a, b))  # first read, [last..last]
        self.assertEqual(max(got["months"]), "2021-04")
        # leading empty chunk on first read: accepted (history starts later)
        got = fetch(None, "2021-09", lambda a, b: [] if a == "2020-11" else _pix_rows(a, b))
        self.assertEqual((min(got["months"]), max(got["months"])), ("2021-05", "2021-09"))
        # uncached empty chunk after data and starting before last: SourceError
        for case, prev, last, empty_fn in (
                ("first read middle", None, "2022-04", lambda a, b: a == "2021-05"),
                ("first read newest multi-month", None, "2021-09", lambda a, b: a == "2021-05"),
                ("full re-read uncached newest", {**old, "full_epoch": 1.0}, "2022-04", lambda a, b: a == "2021-11")):
            with self.subTest(case), self.assertRaisesRegex(SourceError, "no P2B month"):
                fetch(prev, last, lambda a, b, f=empty_fn: [] if f(a, b) else _pix_rows(a, b))

    def test_an_empty_olinda_answer_serves_the_cached_sums_stale(self):
        """Olinda answering 200 with "value": [] for an uncached chunk starting before last (e.g. BCB reloading the
        dataset while new months are due): neither incremental refresh nor full re-read stores a shortened history as
        fresh; kvcache serves the previous sums as stale. An empty chunk that already has cached months keeps them
        without freezing the history."""
        _drop_kv(bcb_pix.KEY)
        self.addCleanup(_drop_kv, bcb_pix.KEY)
        empty = set()

        def olinda(service, function, params, source):
            a, b = params["@Database"].strip("'"), params["$filter"].rsplit(" ", 1)[1]
            a, b = f"{a[:4]}-{a[4:]}", f"{b[:4]}-{b[4:]}"
            return [] if (a, b) in empty else _pix_rows(a, b)

        def expire(full=False):  # the record as it is 13 h later (and a month later for the full re-read)
            rec = json.loads(store.kv_get(bcb_pix.KEY))
            rec["epoch"] -= bcb_pix.TTL + 3600
            if full:
                rec["data"]["full_epoch"] = time.time() - bcb_pix.FULL_EVERY - 60
            store.kv_set(bcb_pix.KEY, json.dumps(rec))
        base = [bcb_pix.shift("2020-11", k) for k in range(18)]   # 2020-11 .. 2022-04
        every = [bcb_pix.shift("2020-11", k) for k in range(24)]  # 2020-11 .. 2022-10
        with mock.patch.object(bcb_olinda, "_get", side_effect=olinda):
            with mock.patch.object(bcb_pix, "last_complete", return_value="2022-04"):
                got = bcb_pix.data()
                self.assertEqual((sorted(got["months"]), got["stale"]), (base, False))
            with mock.patch.object(bcb_pix, "last_complete", return_value="2022-10"):
                expire()
                empty.add(("2022-08", "2022-10"))  # uncached newest multi-month chunk of incremental refresh
                got = bcb_pix.data()
                self.assertEqual((sorted(got["months"]), got["provisional"], got["stale"]), (base, "2022-04", True))
                self.assertEqual(bcb_pix.series("G", got)["points"][-1], ["2022-04-30", 1500.75])
                empty.clear()
                empty.add(("2022-05", "2022-10"))  # uncached newest multi-month chunk of full re-read
                expire(full=True)
                got = bcb_pix.data()
                self.assertEqual((sorted(got["months"]), got["stale"]), (base, True))
                empty.clear()
                empty.add(("2021-05", "2021-10"))  # cached old chunk empty on full re-read: kept, new months arrive
                got = bcb_pix.data()
                self.assertEqual((sorted(got["months"]), got["stale"]), (every, False))
                self.assertGreater(bcb_pix._previous()["full_epoch"], time.time() - 60)

    def test_old_months_withdrawn_never_freezes_history(self):
        """vf_pix_trim: if Olinda stops serving old months for good (e.g. keeps a rolling window from 2021-11), the
        30-day full re-read keeps the cached 2020-11..2021-10 months, advances full_epoch, stays fresh, and subsequent
        refreshes continue adding new months."""
        _drop_kv(bcb_pix.KEY)
        self.addCleanup(_drop_kv, bcb_pix.KEY)
        served_from = ["2020-11"]
        calls = []

        def olinda(service, function, params, source):
            a, b = params["@Database"].strip("'"), params["$filter"].rsplit(" ", 1)[1]
            a, b = f"{a[:4]}-{a[4:]}", f"{b[:4]}-{b[4:]}"
            calls.append((a, b))
            lo = max(a, served_from[0])
            return _pix_rows(lo, b) if lo <= b else []

        def age(full=False):
            rec = json.loads(store.kv_get(bcb_pix.KEY))
            rec["epoch"] = time.time() - (bcb_pix.TTL + 3600)
            if full:
                rec["data"]["full_epoch"] = time.time() - bcb_pix.FULL_EVERY - 60
            store.kv_set(bcb_pix.KEY, json.dumps(rec))

        with mock.patch.object(bcb_olinda, "_get", side_effect=olinda):
            with mock.patch.object(bcb_pix, "last_complete", return_value="2026-10"):
                got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2020-11", "2026-10", False))
            served_from[0] = "2021-11"  # Olinda withdraws 2020-11..2021-10 permanently
            for day, last in ((31, "2026-11"), (32, "2026-11"), (62, "2026-12"), (93, "2027-01")):
                age(full=(day == 31))
                calls.clear()
                with mock.patch.object(bcb_pix, "last_complete", return_value=last):
                    got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2020-11", last, False))
                self.assertGreater(bcb_pix._previous()["full_epoch"], time.time() - 60)
                if day > 31:
                    self.assertEqual(len(calls), 1)  # incremental, not stuck retrying full re-read

    def test_first_read_empty_chunks(self):
        """vf_pix_first_read: on a first read (or full re-read over an older record), a newest multi-month chunk
        answering empty raises SourceError (nothing stored on first read; stale old record served otherwise), whereas
        a leading empty chunk before any data is accepted."""
        _drop_kv(bcb_pix.KEY)
        self.addCleanup(_drop_kv, bcb_pix.KEY)
        empty = {("2026-05", "2026-10")}

        def olinda(service, function, params, source):
            a, b = params["@Database"].strip("'"), params["$filter"].rsplit(" ", 1)[1]
            a, b = f"{a[:4]}-{a[4:]}", f"{b[:4]}-{b[4:]}"
            return [] if (a, b) in empty else _pix_rows(a, b)

        with mock.patch.object(bcb_olinda, "_get", side_effect=olinda), \
                mock.patch.object(bcb_pix, "last_complete", return_value="2026-10"):
            with self.assertRaisesRegex(SourceError, "no P2B month"):
                bcb_pix.data()
            self.assertIsNone(store.kv_get(bcb_pix.KEY))  # nothing stored on failed first read
            # cached record ending 2026-03, full re-read, newest 6-month chunk empty -> served stale, not shortened fresh
            old_months = bcb_pix.aggregate(_pix_rows("2020-11", "2026-03"), "2020-11", "2026-03")
            store.kv_set(bcb_pix.KEY, json.dumps({
                "epoch": time.time() - (bcb_pix.TTL + 3600), "ingested_at": "2026-04-01T00:00:00+00:00",
                "data": {"months": old_months, "full_epoch": time.time() - bcb_pix.FULL_EVERY - 60},
            }))
            got = bcb_pix.data()
            self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2020-11", "2026-03", True))
        # leading empty chunk on first read (and on a later full re-read) is accepted
        _drop_kv(bcb_pix.KEY)
        empty.clear()
        empty.add(("2020-11", "2021-04"))
        with mock.patch.object(bcb_olinda, "_get", side_effect=olinda):
            with mock.patch.object(bcb_pix, "last_complete", return_value="2022-04"):
                got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2021-05", "2022-04", False))
            rec = json.loads(store.kv_get(bcb_pix.KEY))
            rec["epoch"] -= bcb_pix.TTL + 3600
            rec["data"]["full_epoch"] = time.time() - bcb_pix.FULL_EVERY - 60
            store.kv_set(bcb_pix.KEY, json.dumps(rec))
            with mock.patch.object(bcb_pix, "last_complete", return_value="2022-05"):
                got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2021-05", "2022-05", False))

    def test_empty_refresh_outage_does_not_renew_freshness(self):
        """vf3-truth: when Olinda returns zero P2B months across an entire incremental or full refresh, kvcache must
        serve the previous record as stale without advancing fetched_at or full_epoch."""
        _drop_kv(bcb_pix.KEY)
        self.addCleanup(_drop_kv, bcb_pix.KEY)
        outage = [False]

        def olinda(service, function, params, source):
            if outage[0]:
                return []
            a, b = params["@Database"].strip("'"), params["$filter"].rsplit(" ", 1)[1]
            return _pix_rows(f"{a[:4]}-{a[4:]}", f"{b[:4]}-{b[4:]}")

        with mock.patch.object(bcb_olinda, "_get", side_effect=olinda):
            with mock.patch.object(bcb_pix, "last_complete", return_value="2026-10"):
                got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2020-11", "2026-10", False))
            old_rec = json.loads(store.kv_get(bcb_pix.KEY))
            old_rec["epoch"] = time.time() - (bcb_pix.TTL + 3600)
            old_epoch = old_rec["epoch"]
            old_full = old_rec["data"]["full_epoch"]
            store.kv_set(bcb_pix.KEY, json.dumps(old_rec))
            outage[0] = True
            # Incremental refresh where chunk (2026-08..2026-12) overlaps cached months: must serve stale
            with mock.patch.object(bcb_pix, "last_complete", return_value="2026-12"):
                got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2020-11", "2026-10", True))
            rec_after_inc = json.loads(store.kv_get(bcb_pix.KEY))
            self.assertEqual(rec_after_inc["epoch"], old_epoch)
            # Full refresh where every chunk overlaps cached months: must serve stale without advancing full_epoch
            old_rec["data"]["full_epoch"] = time.time() - bcb_pix.FULL_EVERY - 60
            expired_full = old_rec["data"]["full_epoch"]
            store.kv_set(bcb_pix.KEY, json.dumps(old_rec))
            with mock.patch.object(bcb_pix, "last_complete", return_value="2026-11"):
                got = bcb_pix.data()
                self.assertEqual((min(got["months"]), max(got["months"]), got["stale"]), ("2020-11", "2026-10", True))
            rec_after_full = json.loads(store.kv_get(bcb_pix.KEY))
            self.assertEqual(rec_after_full["data"]["full_epoch"], expired_full)
            self.assertEqual(old_full > expired_full, True)

    def test_cache_record_feeds_the_next_refresh(self):
        _drop_kv(bcb_pix.KEY)
        self.addCleanup(_drop_kv, bcb_pix.KEY)
        with mock.patch.object(bcb_pix, "_rows", side_effect=_pix_rows), \
                mock.patch.object(bcb_pix, "last_complete", return_value="2021-02"):
            got = bcb_pix.data()
        self.assertEqual(sorted(got["months"]), ["2020-11", "2020-12", "2021-01", "2021-02"])
        self.assertEqual(got["provisional"], "2021-02")
        prev = bcb_pix._previous()
        self.assertEqual(sorted(prev["months"]), sorted(got["months"]))
        self.assertTrue(prev["full_epoch"])

    def test_data_drops_a_running_month(self):
        rec = {"months": {"2025-10": {"G": [1.0, 1]}, "2025-11": {"G": [2.0, 1]}}, "full_epoch": 1.0}
        with mock.patch.object(bcb_pix, "cached", return_value=(rec, "2025-11-20T00:00:00+00:00", False)), \
                mock.patch.object(bcb_pix, "last_complete", return_value="2025-10"):
            got = bcb_pix.data()
        self.assertEqual(list(got["months"]), ["2025-10"])
        self.assertEqual(got["provisional"], "2025-10")
        self.assertFalse(got["fixture"])

    def test_bad_olinda_answers(self):
        for err in (ValueError("not json"), KeyError("value"), TypeError("x")):
            with mock.patch.object(bcb_olinda, "_get", side_effect=err):
                with self.assertRaises(SourceError):
                    bcb_pix._rows("2025-01", "2025-06")
        with mock.patch.object(bcb_olinda, "_get", return_value={"odata": 1}):
            with self.assertRaises(SourceError):
                bcb_pix._rows("2025-01", "2025-06")
        with mock.patch.object(bcb_olinda, "_get", return_value=[]) as g:
            bcb_pix._rows("2025-01", "2025-06")
        params = g.call_args[0][2]
        self.assertEqual(params["@Database"], "'202501'")
        self.assertEqual(params["$filter"], "naturezarel eq 'P2B' and AnoMes le 202506")

    def test_fixtures(self):
        self.fixtures_mode()
        got = bcb_pix.data()
        self.assertTrue(got["fixture"])
        self.assertEqual(min(got["months"]), bcb_pix.FIRST)
        self.assertEqual(got["provisional"], bcb_pix.last_complete())
        self.assertTrue(bcb_pix.series("G")["points"][-1][1] > 0)


# ------------------------------------------------------------------ NY Fed EHI

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _xlsx(sheets: dict) -> bytes:
    """A minimal .xlsx: {sheet name: [(ref, value)]}; strings go to sharedStrings, '#…' becomes an error cell."""
    strings: list[str] = []

    def sidx(s):
        if s not in strings:
            strings.append(s)
        return strings.index(s)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        entries, rels = [], []
        for i, (name, cells) in enumerate(sheets.items(), 1):
            cs = []
            for ref, v in cells:
                if isinstance(v, str) and v.startswith("#"):
                    cs.append(f'<c r="{ref}" t="e"><v>{v}</v></c>')
                elif isinstance(v, str):
                    cs.append(f'<c r="{ref}" t="s"><v>{sidx(v)}</v></c>')
                else:
                    cs.append(f'<c r="{ref}"><v>{v}</v></c>')
            z.writestr(f"xl/worksheets/sheet{i}.xml",
                       f'<worksheet xmlns="{_NS_MAIN}"><sheetData><row>{"".join(cs)}</row></sheetData></worksheet>')
            entries.append(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>')
            rels.append(f'<Relationship Id="rId{i}" Type="{_NS_REL}/worksheet" Target="worksheets/sheet{i}.xml"/>')
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_REL}"><sheets>{"".join(entries)}</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(rels)}</Relationships>')
        z.writestr("xl/sharedStrings.xml",
                   f'<sst xmlns="{_NS_MAIN}">' + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings) + "</sst>")
    return buf.getvalue()


EHI_HEAD = [("C2", "NEW YORK FED  ECONOMIC RESEARCH"), ("A6", "Date"), ("B6", "Low Income (<$40k), year-over-year"),
            ("C6", "Middle Income ($40k-$125k), year-over-year"), ("D6", "High Income ($125k+), year-over-year"),
            ("E6", "No college, year-over-year")]
EHI_ROWS = [("A7", 46174), ("B7", 3.52834348408817), ("C7", 5.32331289894001), ("D7", 6.5673195307608), ("E7", 6.75),
            ("A8", 46204), ("B8", "#N/A"), ("C8", 4.4503451734617903), ("D8", 5.3844105733526497),
            ("A9", 46235), ("B9", 2.1298386771106701), ("C9", 3.1390873157030401), ("D9", 3.51308194083588)]


class EhiTest(_Offline):
    def workbook(self):
        return _xlsx({"EHIs": [("D2", "Economic Heterogeneity Indicators")],
                      "Retail Spending (nominal)": EHI_HEAD + EHI_ROWS,
                      "Gas Spending (real)": EHI_HEAD + EHI_ROWS[:4]})

    def test_sheet_cells(self):
        got = nyfed_ehi.sheet_cells(self.workbook(), lambda n: n.startswith("Retail"))
        self.assertEqual(list(got), ["Retail Spending (nominal)"])
        cells = got["Retail Spending (nominal)"]
        self.assertEqual(cells[(5, 0)], "Date")
        self.assertEqual(cells[(6, 0)], 46174.0)
        self.assertNotIn((7, 1), cells)  # #N/A error cell

    def test_parse(self):
        got = nyfed_ehi.parse(self.workbook())
        self.assertEqual(set(got), {"retail.nominal", "gas.real"})
        self.assertEqual(got["retail.nominal"]["low"], [["2026-06-30", 0.035283], ["2026-07-31", None], ["2026-08-31", 0.021298]])
        self.assertEqual(got["retail.nominal"]["high"][-1], ["2026-08-31", 0.035131])
        self.assertEqual(got["gas.real"]["middle"], [["2026-06-30", 0.053233]])

    def test_parse_rejects_changed_files(self):
        with self.assertRaises(SourceError):
            nyfed_ehi.parse(b"not a zip")
        with self.assertRaises(SourceError):
            nyfed_ehi.parse(_xlsx({"Other": [("A1", "x")]}))
        no_band = [c for c in EHI_HEAD if c[0] != "D6"] + EHI_ROWS
        with self.assertRaises(SourceError):
            nyfed_ehi.parse(_xlsx({"Retail Spending (real)": no_band}))
        with self.assertRaises(SourceError):
            nyfed_ehi.parse(_xlsx({"Retail Spending (real)": EHI_ROWS}))

    def test_sheet_names_and_dates(self):
        self.assertEqual(nyfed_ehi._sheet_key("FoodBev Spending (real)"), "food.real")
        self.assertEqual(nyfed_ehi._sheet_key(" Gas  Spending (nominal) "), "gas.nominal")
        self.assertIsNone(nyfed_ehi._sheet_key("Retail Spending"))
        self.assertIsNone(nyfed_ehi._sheet_key("Earnings by Demographic (real)"))
        self.assertEqual(nyfed_ehi._as_date(43831.0), date(2020, 1, 1))
        self.assertEqual(nyfed_ehi._as_date("2026-08-01"), date(2026, 8, 1))
        self.assertEqual(nyfed_ehi._as_date("Aug-2026"), date(2026, 8, 1))
        self.assertIsNone(nyfed_ehi._as_date(5.0))
        self.assertIsNone(nyfed_ehi._as_date("Note: source Numerator"))

    def test_cohort(self):
        parsed = nyfed_ehi.parse(self.workbook())
        got = nyfed_ehi.cohort("retail", False, (parsed, "2026-12-03T00:00:00+00:00", False, False))
        self.assertEqual([s["band"] for s in got["series"]], ["low", "middle", "high"])
        self.assertEqual(got["through"], "2026-08-31")
        self.assertEqual(got["band_def"], nyfed_ehi.BAND_DEF)
        self.assertEqual(got["series"][0]["label"], ["Renda baixa (< US$ 40 mil)", "Low income (<$40k)"])
        with self.assertRaises(LookupError):
            nyfed_ehi.cohort("food", True, (parsed, None, False, False))
        with self.assertRaises(ValueError):
            nyfed_ehi.cohort("cars", False, (parsed, None, False, False))

    def test_check(self):
        parsed = {f"{s}.{m}": {b: [["2026-08-31", 0.02]] for b in nyfed_ehi.BANDS}
                  for s in nyfed_ehi.SECTORS for m in ("nominal", "real")}
        self.assertIn("2026-08", nyfed_ehi.check(parsed, date(2026, 12, 3)))
        with self.assertRaises(AssertionError):
            nyfed_ehi.check(parsed, date(2027, 6, 1))
        with self.assertRaises(AssertionError):
            nyfed_ehi.check({k: v for k, v in parsed.items() if k != "gas.real"}, date(2026, 12, 3))

    def test_download_through_the_cache(self):
        _drop_kv(nyfed_ehi.KEY)
        self.addCleanup(_drop_kv, nyfed_ehi.KEY)
        with mock.patch.object(net, "get_bytes", return_value=self.workbook()) as gb:
            got = nyfed_ehi.cohort("retail", False)
        self.assertEqual(gb.call_args[0][0], nyfed_ehi.URL)
        self.assertFalse(got["fixture"])
        self.assertEqual(json.loads(json.dumps(got))["series"][1]["points"][0], ["2026-06-30", 0.053233])

    def test_fixtures(self):
        self.fixtures_mode()
        got = nyfed_ehi.cohort("gas", True)
        self.assertTrue(got["fixture"])
        self.assertEqual(len(got["series"]), 3)
        self.assertTrue(all(s["points"] for s in got["series"]))
        self.assertTrue(nyfed_ehi.check(nyfed_ehi.data()[0]))


class ContractTest(unittest.TestCase):
    def test_every_source_module_has_the_section_0_names(self):
        """docs/altd.md section 0: SOURCE, TTL constant, a pure parse() and a live test() for the canary / connector."""
        for mod in (carts, stone_ivs, sidra_pmc, nyfed_ehi, bcb_pix):
            with self.subTest(module=mod.__name__):
                self.assertTrue(isinstance(mod.SOURCE, str) and mod.SOURCE)
                self.assertIsInstance(mod.TTL, int)
                self.assertTrue(callable(mod.parse) and callable(mod.test))
        self.assertIs(carts.parse, carts.parse_sales)
        self.assertIs(bcb_pix.parse, bcb_pix.aggregate)


if __name__ == "__main__":
    unittest.main()
