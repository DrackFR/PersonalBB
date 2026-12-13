import _isolation  # noqa: F401  (first: pins temp state dirs)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import compfree, config, manifest, mgmt, optionsus
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cboe, fred

NL = chr(10)


class ManifestContractKeyTest(unittest.TestCase):
    """Regression: /api/opta/PETR4 and /api/ostr/PETR4 answered 500 "unhashable type: 'dict'" because their payload has
    a "contract" key holding the option contract size (a dict) and manifest.attach looked it up in FLOWS as a tag."""

    def test_dict_contract_passes_untouched(self):
        p = {"underlying": "PETR4", "contract": {"multiplier": 1.0, "check": "traded_value", "ratio": 1.0, "n": 40}}
        self.assertIs(manifest.attach("/api/opta/PETR4", p), p)
        q = {"contract": ["not", "a", "tag"]}
        self.assertIs(manifest.attach("/api/x", q), q)

    def test_for_response_ignores_a_dict_contract(self):
        self.assertIsNone(manifest.for_response("/api/ostr/PETR4", {"contract": {"multiplier": 100.0}}))


class FredPublicCsvTest(unittest.TestCase):
    def test_no_key_reads_the_public_csv(self):
        csv = NL.join(["observation_date,DGS10", "2026-11-20,4.10", "2026-11-21,.", "2026-11-24,4.05", ""]).encode()
        with mock.patch.object(config, "FRED_API_KEY", ""), mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(fred, "get_bytes", return_value=csv) as g:
            s = fred.series("DGS10", 2)
            fred.series("DGS10", 2)  # cached: one request
        self.assertEqual(g.call_count, 1)
        self.assertIn("id=DGS10", g.call_args[0][0])
        self.assertEqual([o["value"] for o in s["obs"]], [4.10, 4.05])
        self.assertEqual(s["id"], "FRED:DGS10")
        self.assertIn("CSV", s["source"])

    def test_fixtures_mode_still_refuses(self):
        with mock.patch.object(config, "FRED_API_KEY", ""), mock.patch.object(config, "MODE", "fixtures"):
            self.assertRaises(SourceError, fred.series, "DGS10", 1)


# Yahoo option chain answer, reduced (shape of query2 /v7/finance/options, 2026-11-25)
YAHOO = {"optionChain": {"result": [{
    "quote": {"regularMarketPrice": 100.0, "regularMarketTime": 1795636800, "gmtOffSetMilliseconds": -18000000},
    "expirationDates": [1797552000],
    "options": [{"expirationDate": 1797552000,
                 "calls": [{"contractSymbol": "XYZ261218C00100000", "impliedVolatility": 0.3, "bid": 5.0, "ask": 5.5, "lastPrice": 5.2,
                            "volume": 10, "openInterest": 100, "lastTradeDate": 1795636000}],
                 "puts": [{"contractSymbol": "XYZ261218P00100000", "impliedVolatility": 0.00001, "bid": 0, "ask": 0,
                           "openInterest": 3}]}]}]}}


class OptusFallbackTest(unittest.TestCase):
    def test_parse_yahoo_chain(self):
        q, series, exps = optionsus.parse_yahoo_chain(YAHOO, "XYZ")
        self.assertEqual(q["regularMarketPrice"], 100.0)
        self.assertEqual(exps, ["2026-12-18"])
        call = next(s for s in series if s["side"] == "call")
        put = next(s for s in series if s["side"] == "put")
        self.assertEqual((call["strike"], call["expiration"], call["iv_cboe"], call["open_interest"]), (100.0, "2026-12-18", 0.3, 100))
        self.assertIsNone(put["iv_cboe"])  # Yahoo's placeholder IV of a series without quotes is dropped

    def test_greeks_from_the_published_iv(self):
        _, series, _ = optionsus.parse_yahoo_chain(YAHOO, "XYZ")
        optionsus.add_greeks(series, 100.0, "2026-11-25", 0.04, False)
        call = next(s for s in series if s["side"] == "call")
        self.assertGreater(call["delta_cboe"], 0.5)
        self.assertLess(call["delta_cboe"], 0.6)

    def test_raw_chain_falls_back_and_says_why(self):
        fake = {"underlying": "XYZ", "session": "2026-11-25", "series": [], "quote": {}, "source": "Yahoo"}
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(cboe, "raw_chain", side_effect=SourceError("Cboe", "HTTP 403", 403)), \
                mock.patch.object(optionsus, "_yahoo_raw", return_value=fake) as y:
            r = optionsus.raw_chain("XYZ", ["2026-12-18"])
        self.assertEqual(r["source"], "Yahoo")
        self.assertIn("403", r["errors"][0])
        self.assertEqual(y.call_args[0], ("XYZ", ["2026-12-18"]))

    def test_raw_chain_reports_every_provider(self):
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(cboe, "raw_chain", side_effect=SourceError("Cboe", "HTTP 403", 403)), \
                mock.patch.object(optionsus, "_yahoo_raw", side_effect=LookupError("y vazio")), \
                mock.patch.object(optionsus, "_nasdaq_raw", side_effect=LookupError("n vazio")):
            with self.assertRaises(SourceError) as cm:
                optionsus.raw_chain("XYZ")
        self.assertIn("y vazio", str(cm.exception))
        self.assertIn("n vazio", str(cm.exception))

    def test_open_expiries(self):
        raw = {"session": "2026-11-25", "expirations": ["2026-11-20", "2026-12-18", "2027-01-15"], "series": []}
        self.assertEqual(optionsus.open_expiries(raw), ["2026-12-18", "2027-01-15"])


class CompFreeTest(unittest.TestCase):
    def test_rv_cross_currency_and_missing(self):
        rows = {"VOW.DE": {"symbol": "XETR:VOW", "currency": "EUR", "market_cap_basic": 100, "close": 10},
                "F.US": {"symbol": "NYSE:F", "currency": "USD", "market_cap_basic": 60, "close": 12,
                         "Perf.1M": -5, "total_revenue_yoy_growth_ttm": 0, "float_shares_outstanding": 8,
                         "total_shares_outstanding": 10, "price_earnings_ttm": 7, "price_target_average": 18}}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(compfree, "lookup", return_value=(rows, "now", False)), \
                mock.patch.object(compfree, "usd_values", return_value={"VOW.DE": (120, None), "F.US": (60, None)}):
            d = compfree.view("VOW.DE", {"rv": "1", "peers": "F.US,F.US,VOW.DE,MISSING.US"})
            original = compfree.view("VOW.DE", {"peers": "F.US"})
        self.assertEqual(d["missing"], ["MISSING.US"])
        self.assertEqual(len(d["peers"]), 1)
        peer = d["peers"][0]
        self.assertEqual((d["currency"], peer["price"], peer["market_cap"], peer["target_mean"]), ("EUR", 10, 50, 15))
        self.assertEqual((peer["change_1m"], peer["rev_growth"], peer["float_pct"], peer["pe"]), (-.05, 0, .8, 7))
        self.assertIsNone(peer["eps_growth"])
        self.assertEqual(original["peers"][0]["price"], 12)

    def test_ids(self):
        self.assertEqual(compfree.canonical("aapl us"), "AAPL.US")
        self.assertEqual(compfree.canonical("msft", us=True), "MSFT.US")
        self.assertEqual(compfree.canonical("prio3", us=True), "PRIO3")
        self.assertEqual(compfree.canonical("5.hk"), "0005.HK")
        self.assertRaises(ValueError, compfree.canonical, "bad ticker!")
        self.assertEqual(compfree.candidates("PETR4"), ["BMFBOVESPA:PETR4"])
        self.assertEqual(compfree.market_of("PETR4"), "brazil")
        self.assertEqual(compfree.market_of("SAP.DE"), "germany")
        self.assertIsNone(compfree.market_of("XYZ.ZZ"))

    def test_rank_by_market_cap_one_class_per_company(self):
        target = {"symbol": "BMFBOVESPA:PETR4", "market_cap_basic": 500e9, "description": "PETROBRAS"}
        row = lambda s, cap, vol=1e6, rev=1.0: {"symbol": f"BMFBOVESPA:{s}", "market_cap_basic": cap, "volume": vol, "total_revenue_ttm": rev}
        rows = [row("PETR3", 500e9), row("RECV3", 3e9), row("PRIO3", 50e9), row("PRIO4", 50e9, vol=1), row("XOMB34", 400e9),
                row("BRAV3", 6e9, rev=None)]
        ids, n = compfree.rank("PETR4", target, rows, "brazil", 5)
        self.assertEqual(ids, ["PRIO3", "RECV3"])  # PETR3 is the same company, a BDR is foreign, no revenue = not an operating peer
        self.assertEqual(n, 2)


class MgmtTest(unittest.TestCase):
    def test_form_fields(self):
        self.assertEqual(mgmt.title_case("MAGDA MARIA DE REGINA"), "Magda Maria de Regina")
        self.assertEqual(mgmt.title_case("van Gogh"), "van Gogh")
        self.assertEqual(mgmt._s({"x": "linha 1" + chr(7) + "linha 2"}, "x"), "linha 1" + NL + "linha 2")
        self.assertIsNone(mgmt._s({"x": "Não aplicável"}, "x"))
        self.assertEqual(mgmt.position({"Cargo_Eletivo_Ocupado": "19 - Outros Diretores", "Complemento_Cargo_Eletivo_Ocupado": "Diretor Financeiro"}),
                         "Diretor Financeiro")
        self.assertEqual(mgmt.bodies_of("Conselho de Administração"), ["board"])
        self.assertEqual(mgmt._age("1970-06-30", date(2026, 6, 29)), 55)

    def test_pay_rows_mark_the_forecast(self):
        total = [{"Data_Fim_Exercicio_Social": "2025-12-31", "Orgao_Administracao": "Diretoria Estatutária", "Numero_Membros": "9",
                  "Total_Remuneracao_Orgao": "1000.5", "Salario": "600"},
                 {"Data_Fim_Exercicio_Social": "2026-12-31", "Orgao_Administracao": "Diretoria Estatutária", "Total_Remuneracao_Orgao": "1200"}]
        spread = [{"Data_Fim_Exercicio_Social": "2025-12-31", "Orgao_Administracao": "Diretoria Estatutária", "Valor_Maior_Remuneracao": "200"}]
        rows = mgmt.pay_rows(total, spread, "2026-05-30")
        self.assertEqual([r["year_end"] for r in rows], ["2026-12-31", "2025-12-31"])
        self.assertTrue(rows[0]["forecast"])
        self.assertFalse(rows[1]["forecast"])
        self.assertEqual((rows[1]["total"], rows[1]["salary"], rows[1]["highest"], rows[1]["bodies"]), (1000.5, 600, 200, ["executive"]))


if __name__ == "__main__":
    unittest.main()
