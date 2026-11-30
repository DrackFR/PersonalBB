"""INDEX / CMDTY / FX ids (macroseries): routing, CDI/IPCA accumulation, FRED CSV, fallbacks and refusals (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import calendar
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import app, config, intraday, macroseries, markets, stats_api, store, totalreturn
from personalbb_worker.net import SourceError


def _clear():  # only this module's series: other test modules seed macro_obs at import time (SGS:433, SIDRA…)
    store.db().execute("DELETE FROM kv WHERE k LIKE 'macro:%' OR k IN ('sgs:12', 'sgs:1')")
    store.db().execute("DELETE FROM macro_obs WHERE series IN ('SGS:12', 'SGS:1')")
    store.db().commit()


def _sgs_rows(n: int, value: str, step: int = 1):
    d0 = date.today() - timedelta(days=step * (n - 1) + 1)
    return [{"data": (d0 + timedelta(days=step * i)).strftime("%d/%m/%Y"), "valor": value} for i in range(n)]


class RouteTest(unittest.TestCase):
    def test_aliases_and_suffixes(self):
        cases = {"CDI": "CDI.IDX", "cdi": "CDI.IDX", "CDI.IDX": "CDI.IDX", "CDI INDEX": "CDI.IDX", "selic": "SELIC.IDX",
                 "IPCA": "IPCA.IDX", "IBOV": "IBOV.IDX", "IBOVESPA.INDEX": "IBOV.IDX",
                 "BRENT": "BRENT.CMD", "OIL": "BRENT.CMD", "CO1": "BRENT.CMD", "BRENT CMDTY": "BRENT.CMD", "oil.cmd": "BRENT.CMD",
                 "WTI": "WTI.CMD", "CL1": "WTI.CMD", "GOLD": "GOLD.CMD",
                 "USDBRL": "USDBRL.FX", "DOLAR": "USDBRL.FX", "PTAX": "USDBRL.FX", "USDBRL CURNCY": "USDBRL.FX", "EURBRL": "EURBRL.FX"}
        for raw, sid in cases.items():
            r = markets.route(raw)
            self.assertIsNotNone(r, raw)
            self.assertEqual(r.id, sid, raw)
            self.assertEqual(r.market, {"IDX": "INDEX", "CMD": "CMDTY", "FX": "FX"}[sid.split(".")[1]])
            self.assertTrue(markets.is_macro(r))

    def test_equities_untouched(self):
        for raw in ("PETR4", "BOVA11", "^BVSP", "SGS:432", "GOLD11"):
            self.assertIsNone(markets.route(raw), raw)
        self.assertEqual(markets.route("AAPL.US").market, "US")
        self.assertEqual(markets.route("BTC-USD.CRYPTO").market, "CRYPTO")
        self.assertIsNone(macroseries.lookup("CDI.I"))  # half-typed suffix: not a macro id yet

    def test_wrong_market_or_unknown_is_refused(self):
        r = markets.route("XYZ.FX")
        self.assertEqual((r.market, r.id), ("FX", "XYZ.FX"))
        self.assertTrue(markets.security(r)["unresolved"])
        with self.assertRaisesRegex(LookupError, "desconhecido"):
            markets.prices(r)
        self.assertEqual(markets.route("CDI.FX").id, "CDI.FX")  # CDI is an index, not a currency
        self.assertIn("quote_error", markets.security_view(r))


class MathTest(unittest.TestCase):
    def test_cdi_compounding(self):
        obs = [("2025-01-02", 0.05), ("2025-01-03", 0.05), ("2025-01-06", 0.05), ("2025-01-07", 0.05)]
        out = macroseries.accumulate(obs)
        self.assertEqual(out[0], ("2025-01-02", 100.0))
        self.assertAlmostEqual(out[-1][1], 100 * 1.0005 ** 3, places=6)  # last day's rate accrues into the next one
        self.assertEqual(len(macroseries.accumulate([("2025-01-02", 0.05), ("2025-01-03", None), ("2025-01-06", 0.05)])), 2)

    def test_ipca_monthly(self):
        out = macroseries.accumulate_monthly([("2024-01-01", 0.42), ("2024-02-01", 0.83)])
        self.assertEqual(out[0], ("2023-12-31", 100.0))
        self.assertEqual(out[1][0], "2024-01-31")
        self.assertEqual(out[2][0], "2024-02-29")
        self.assertAlmostEqual(out[2][1], 100 * 1.0042 * 1.0083, places=6)

    def test_fred_csv(self):
        text = "observation_date,DCOILBRENTEU\n1987-05-20,18.63\n1987-05-21,.\n1987-05-22,\n1987-05-25,18.60\n"
        self.assertEqual(macroseries.parse_fred_csv(text), [("1987-05-20", 18.63), ("1987-05-25", 18.6)])
        self.assertEqual(macroseries.parse_fred_csv("DATE,X\n2020-01-02,1.5\n"), [("2020-01-02", 1.5)])


class PricesTest(unittest.TestCase):
    def setUp(self):
        # These cases exercise the original providers with mocked responses.
        self.enterContext(mock.patch.object(config, "BRAPI_TOKEN", ""))
        _clear()

    def test_cdi_prices_shape_and_closes(self):
        with mock.patch("personalbb_worker.sources.bcb.get_json", return_value=_sgs_rows(5, "0.05")):
            p = app.h_prices({}, "CDI")
            c, src = stats_api.closes("CDI.IDX")
        self.assertEqual(p["security"]["ticker"], "CDI.IDX")
        self.assertEqual(p["security"]["market"], "INDEX")
        b = p["bars"]
        self.assertEqual(len(b), 5)
        self.assertEqual(b[0]["close"], 100.0)
        self.assertAlmostEqual(b[-1]["close"], 100 * 1.0005 ** 4, places=6)
        self.assertEqual(set(b[0]), {"date", "open", "high", "low", "close", "adj_close", "volume", "source", "ingested_at"})
        self.assertIsNone(b[0]["volume"])
        self.assertEqual(p["dividends"], [])
        self.assertEqual(src, "BCB SGS 12")
        self.assertEqual(len(c), 5)

    def test_ptax_level_and_quote(self):
        rows = _sgs_rows(3, "5.10")
        rows[-1]["valor"] = "5.61"
        with mock.patch("personalbb_worker.sources.bcb.get_json", return_value=rows):
            v = app.h_security({}, "USDBRL.FX")
        self.assertEqual(v["quote"]["price"], 5.61)
        self.assertAlmostEqual(v["quote"]["change_pct"], (5.61 / 5.10 - 1) * 100)
        self.assertEqual(v["quote"]["currency"], "BRL")
        self.assertEqual(v["security"]["unit"], "R$/US$")

    def test_brent_falls_back_to_fred_without_token(self):
        csv = "observation_date,DCOILBRENTEU\n" + "".join(f"{(date.today() - timedelta(days=i)).isoformat()},{80 + i}\n" for i in (3, 2, 1))
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(macroseries, "get_bytes", return_value=csv.encode()):
            p = markets.prices(markets.route("OIL"))
        self.assertEqual([b["close"] for b in p["bars"]], [83.0, 82.0, 81.0])
        self.assertEqual(p["sources"], ["FRED DCOILBRENTEU (EIA spot)"])
        self.assertTrue(any("token brapi" in e for e in p["errors"]))

    def test_brent_brapi_failure_falls_back(self):
        csv = f"DATE,DCOILBRENTEU\n{date.today().isoformat()},90\n"
        with mock.patch.object(config, "BRAPI_TOKEN", "x"), \
                mock.patch.object(macroseries, "get_json", side_effect=SourceError("brapi", "HTTP 500", 500)), \
                mock.patch.object(macroseries, "get_bytes", return_value=csv.encode()):
            p = macroseries.prices("BRENT.CMD")
        self.assertEqual(p["bars"][-1]["close"], 90.0)
        self.assertIn("brapi: HTTP 500", p["errors"])

    def test_gold_needs_token(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), self.assertRaisesRegex(LookupError, "token brapi"):
            macroseries.prices("GOLD.CMD")

    def test_ibov_needs_token(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), self.assertRaisesRegex(LookupError, "token brapi"):
            app.h_prices({}, "IBOV")

    def test_ibov_latest_bar_refreshes_on_the_stock_cadence(self):
        # stats_api.closes only refetches the full ^BVSP history every 6 h; the 5d quote (15-min cache) moves today's bar.
        from personalbb_worker.sources import brapi
        today = date.today()
        old = (today - timedelta(days=1)).isoformat()
        db = store.db()
        db.execute("DELETE FROM price_bar WHERE ticker='^BVSP'")
        db.execute("DELETE FROM kv WHERE k LIKE 'brapi:^BVSP:%'")
        db.executemany("INSERT INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       [("^BVSP", old, 1, 1, 1, 130000.0, None, None, None, "brapi", "2000-01-01T00:00:00+00:00"),
                        ("^BVSP", today.isoformat(), 1, 1, 1, 131000.0, None, None, None, "brapi", "2000-01-01T00:00:00+00:00")])
        db.commit()
        epoch = calendar.timegm(today.timetuple()) + 15 * 3600  # 12:00 BRT
        payload = {"results": [{"historicalDataPrice": [{"date": epoch, "open": 1, "high": 1, "low": 1, "close": 132500.0}]}]}
        try:
            with mock.patch.object(config, "BRAPI_TOKEN", "x"), mock.patch.object(stats_api, "closes") as full, \
                    mock.patch.object(brapi, "get_json", return_value=payload) as g:
                p = macroseries.prices("IBOV.IDX")
                macroseries.prices("IBOV.IDX")  # second call inside 15 min: served from the brapi quote cache
            full.assert_called_with("^BVSP")
            self.assertEqual(g.call_count, 1)
            self.assertIn("range=5d", g.call_args[0][0])
            self.assertEqual([b["close"] for b in p["bars"][-2:]], [130000.0, 132500.0])
            self.assertGreater(p["bars"][-1]["ingested_at"], "2026")
            self.assertEqual(p["errors"], [])
            # brapi down and nothing cached: the stored bars are still served, with one error line.
            db.execute("DELETE FROM kv WHERE k LIKE 'brapi:^BVSP:%'")
            db.commit()
            with mock.patch.object(config, "BRAPI_TOKEN", "x"), \
                    mock.patch.object(stats_api, "closes", side_effect=SourceError("brapi", "HTTP 500", 500)), \
                    mock.patch.object(brapi, "get_json", side_effect=SourceError("brapi", "HTTP 500", 500)):
                p = macroseries.prices("IBOV.IDX")
            self.assertEqual(p["bars"][-1]["close"], 132500.0)
            self.assertEqual(len(p["errors"]), 1)
            self.assertIn("HTTP 500", p["errors"][0])
        finally:
            db.execute("DELETE FROM price_bar WHERE ticker='^BVSP'")
            db.execute("DELETE FROM kv WHERE k LIKE 'brapi:^BVSP:%'")
            db.commit()

    def test_tra_kind(self):
        with mock.patch("personalbb_worker.sources.bcb.get_json", return_value=_sgs_rows(30, "0.05")):
            a = totalreturn.h_tr({"period": "MAX"}, "CDI")
        self.assertEqual(a["kind"], "index")
        self.assertAlmostEqual(a["metrics"]["tr"], 1.0005 ** 29 - 1, places=9)


class ReviewFixesTest(unittest.TestCase):
    def test_brapi_history_one_bar_per_day(self):
        day = 1_761_696_000  # 2025-10-29 00:00 UTC
        rows = macroseries.dedupe_days([{"date": day + 3600, "open": None, "high": 2, "low": 1, "close": 1.5},
                                        {"date": day, "open": 1, "high": 2, "low": 1, "close": 1.4},
                                        {"date": day - 86400, "open": 1, "close": 1.3}, {"date": day - 2 * 86400, "close": None}])
        self.assertEqual(rows, [["2025-10-28", 1, None, None, 1.3], ["2025-10-29", None, 2, 1, 1.5]])

    def test_des_without_token_renders_reason(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            v = app.h_security({}, "GOLD")
        self.assertIsNone(v["quote"])
        self.assertIn("token brapi", v["quote_error"])

    def test_bench_and_excel_kind(self):
        from personalbb_worker import events, xl
        for sid in ("CDI", "BRENT.CMD", "USDBRL.FX"):
            self.assertEqual(stats_api.default_bench(sid), "^BVSP")
            self.assertEqual(events._bench_for(sid), "^BVSP")
            self.assertEqual(xl.classify(sid), "idx")
        self.assertEqual(xl.classify("BTC-USD.CRYPTO"), "cr")

    def test_commodity_currency_is_usd(self):
        csv = "DATE,DCOILBRENTEU\n" + "".join(f"{(date.today() - timedelta(days=i)).isoformat()},{80 + i}\n" for i in (3, 2, 1))
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(macroseries, "get_bytes", return_value=csv.encode()):
            rec = totalreturn.record("BRENT")
        self.assertEqual((rec["kind"], rec["currency"]), ("cmdty", "USD"))


class SearchTest(unittest.TestCase):
    def test_search_terms(self):
        ids = lambda t: [x["ticker"] for x in macroseries.search(t)]
        self.assertIn("CDI.IDX", ids("cdi"))
        self.assertEqual(set(ids("petróleo")), {"BRENT.CMD", "WTI.CMD"})
        self.assertIn("BRENT.CMD", ids("brent"))
        self.assertIn("USDBRL.FX", ids("dolar"))
        self.assertEqual(ids("x"), [])

    def test_search_endpoint_suffix(self):
        self.assertEqual(app.h_search({"q": "brent.cmd"})["items"][0]["ticker"], "BRENT.CMD")


class RefusalTest(unittest.TestCase):
    def test_equity_functions_refuse(self):
        for fn in (lambda: app.h_fin({}, "CDI"), lambda: app.h_div({}, "BRENT.CMD"), lambda: app.h_docs({}, "USDBRL")):
            with self.assertRaisesRegex(LookupError, "não se aplica"):
                fn()

    def test_intraday_refuses(self):
        with self.assertRaisesRegex(LookupError, "intraday não disponível"):
            intraday.bars("CDI.IDX", "5m", "1d")

    def test_other_functions_refuse(self):
        from personalbb_worker import dcf, holders, relsec, wacc
        for fn in (lambda: holders.holders("BRENT.CMD"), lambda: dcf.build_base("CDI.IDX"),
                   lambda: wacc.defaults("USDBRL.FX"), lambda: relsec.h_rels({}, "IBOV.IDX")):
            with self.assertRaises((LookupError, ValueError)):
                fn()



class SgsIncrementalTest(unittest.TestCase):
    def test_expired_cache_refetches_only_recent_tail(self):
        import time as _t
        from datetime import date, timedelta
        from personalbb_worker import store
        from personalbb_worker.sources import bcb
        today = date.today()
        rows = [{"data": (today - timedelta(days=i)).strftime("%d/%m/%Y"), "valor": "0.05"} for i in range(1, 6)]
        store.db().execute("DELETE FROM kv WHERE k='sgs:99912'")
        store.db().execute("DELETE FROM macro_obs WHERE series='SGS:99912'")
        store.db().commit()
        with mock.patch.object(bcb, "get_json", return_value=rows) as g:
            bcb.series("99912", 10)
            self.assertIn(f"dataInicial={(today - timedelta(days=3650)).strftime('%d/%m/%Y')}", g.call_args[0][0])
            with mock.patch.object(bcb.time, "time", return_value=_t.time() + bcb.TTL + 1):
                s = bcb.series("99912", 10)
        self.assertEqual(g.call_count, 2)
        since = (today - timedelta(days=1) - timedelta(days=100)).strftime("%d/%m/%Y")
        self.assertIn(f"dataInicial={since}", g.call_args[0][0])  # tail only
        self.assertEqual(store.kv_get("sgs:99912").split("|")[2], "10")  # still covers 10 years
        self.assertEqual(len(s["obs"]), 5)


if __name__ == "__main__":
    unittest.main()
