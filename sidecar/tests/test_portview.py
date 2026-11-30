"""portview: PORT Visão geral / HOME Carteira hoje parts — caching by positions signature, per-source failures,
events merge, news counts, derivatives expiry inference, the income gate (offline, every source mocked)."""

import _isolation  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import app, debentures, dvdcal, events, funds2, portview, store

TODAY = date.today()
D = lambda n: (TODAY + timedelta(days=n)).isoformat()  # noqa: E731
POS = {"PETR4": {"qty": 100.0, "currency": "BRL"}, "HGLG11": {"qty": 10.0, "currency": "BRL"}}


def _clear():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'portview:%'")
    store.db().commit()


class Base(unittest.TestCase):
    def setUp(self):
        _clear()
        p = mock.patch.object(portview, "_net_positions", return_value=dict(POS))
        self.pos = p.start()
        self.addCleanup(p.stop)


class RouteTest(Base):
    def test_bad_part(self):
        with self.assertRaises(ValueError):
            portview.h_portview({"part": "nope"})

    def test_empty_ledger(self):
        self.pos.return_value = {}
        self.assertEqual(portview.h_portview({"part": "look"}), {"part": "look", "empty": True})

    def test_cached_by_positions_signature(self):
        calls = []

        def look(q):
            calls.append(1)
            return {"value": 1000.0, "n": 2, "companies": [{"name": "Petrobras", "symbol": "PETR4", "weight": 0.6, "x": 1}],
                    "concentration": {"hhi": 0.4}, "holdings": [{"weight": 0.7}, {"weight": 0.3}], "coverage": {"resolved": 0.9},
                    "source_used": "brapi"}
        with mock.patch.object(funds2, "lookthrough", side_effect=look):
            a = portview.h_portview({"part": "look"})
            b = portview.h_portview({"part": "look"})
            self.assertEqual(len(calls), 1)                         # second open served from kv
            self.pos.return_value = {**POS, "VALE3": {"qty": 5.0, "currency": "BRL"}}
            portview.h_portview({"part": "look"})
            self.assertEqual(len(calls), 2)                         # a trade changes the signature
            portview.h_portview({"part": "look", "refresh": "1"})
            self.assertEqual(len(calls), 3)
        self.assertEqual(a["companies"][0], b["companies"][0])
        self.assertNotIn("x", a["companies"][0])                    # trimmed to the kept fields
        self.assertAlmostEqual(a["direct_concentration"]["hhi"], 0.58)
        self.assertEqual(a["part"], "look")


    def test_locked_kv_write_still_answers(self):
        import sqlite3
        from personalbb_worker import kvcache
        with mock.patch.object(funds2, "lookthrough", return_value={"companies": [], "holdings": []}),                 mock.patch.object(kvcache.store, "kv_set", side_effect=sqlite3.OperationalError("database is locked")):
            d = portview.h_portview({"part": "look"})
        self.assertEqual(d["companies"], [])
        self.assertFalse(d["stale"])


class EventsTest(Base):
    def test_merge_sorted_and_one_source_failing(self):
        ern = {"rows": [{"date": D(5), "ticker": "PETR4", "kind": "ITR", "period": "3T 2026", "status": "oficial", "source": "brapi"}],
               "errors": {}, "source_used": "brapi"}
        cal = {"rows": [{"ticker": "HGLG11", "ex_date": D(2), "pay_date": D(9), "label": "RENDIMENTO", "rate": 1.1, "status": "com_futura",
                         "receivable": 11.0, "currency": "BRL"},
                        {"ticker": "PETR4", "ex_date": D(-20), "pay_date": D(-3), "rate": 0.5, "status": "pago"}],
               "receivable": 11.0, "errors": []}
        with mock.patch.object(events, "h_ern", return_value=ern), mock.patch.object(dvdcal, "calendar", return_value=cal):
            d = portview.h_portview({"part": "events", "days": "30"})
        self.assertEqual([(x["type"], x["ticker"]) for x in d["items"]], [("ex", "HGLG11"), ("earnings", "PETR4"), ("pay", "HGLG11")])
        self.assertEqual(d["counts"], {"earnings": 1, "ex": 1, "pay": 1})
        self.assertEqual(d["items"][0]["days"], 2)
        _clear()
        with mock.patch.object(events, "h_ern", side_effect=RuntimeError("CVM fora")), mock.patch.object(dvdcal, "calendar", return_value=cal):
            d = portview.h_portview({"part": "events"})
        self.assertEqual(d["earnings"]["error"], "CVM fora")
        self.assertEqual(d["counts"]["pay"], 1)


class NewsTest(Base):
    def test_counts_by_importance_and_top(self):
        groups = [{"id": str(i), "title": f"s{i}", "importance": i % 5 + 1, "published_at": f"2026-11-2{i % 9}T10:00:00Z"} for i in range(12)]
        groups.append({"key": "legacy", "title": "sem nota", "alert": True})
        with mock.patch.object(app, "h_news", return_value={"groups": groups, "source_used": "brapi"}):
            d = portview.h_portview({"part": "news"})
        self.assertEqual(d["total"], 13)
        self.assertEqual(d["rated"], 12)
        self.assertEqual(d["by_importance"]["5"], 2)
        self.assertEqual(d["high"], 4)                              # importance 4 and 5
        self.assertEqual(d["top"][0]["importance"], 5)
        self.assertLessEqual(len(d["top"]), portview.TOP_NEWS)


class IncomeAndDerivsTest(Base):
    def test_income_skipped_for_stocks_only(self):
        self.pos.return_value = {"PETR4": {"qty": 1.0, "currency": "BRL"}}
        with mock.patch.object(debentures, "h_income_portfolio") as inc:
            d = portview.h_portview({"part": "income"})
        inc.assert_not_called()
        self.assertTrue(d["none"])

    def test_income_summary(self):
        rows = [{"symbol": "HGLG11", "kind": "FII", "dy": 0.09, "dividend": {"pay_date": D(10), "rate": 1.1}, "source": "brapi"},
                {"symbol": "TESOURO-IPCA-2035", "kind": "Tesouro Direto", "maturity": "2035-05-15", "rate": 0.07, "source": "brapi"}]
        with mock.patch.object(debentures, "h_income_portfolio", return_value={"rows": rows, "errors": []}):
            d = portview.h_portview({"part": "income"})
        self.assertEqual(d["kinds"], {"FII": 1, "Tesouro Direto": 1})
        self.assertEqual(d["next_distributions"][0]["symbol"], "HGLG11")
        self.assertEqual(d["next_maturities"][0]["symbol"], "TESOURO-IPCA-2035")

    def test_derivatives_from_codes(self):
        self.pos.return_value = {"PETR4": {"qty": 100.0, "currency": "BRL"}, "PETRA300": {"qty": -100.0, "currency": "BRL"},
                                 "DI1F35": {"qty": 2.0, "currency": "BRL"}, "AAPL.US": {"qty": 1.0, "currency": "USD"}}
        d = portview.h_portview({"part": "derivs", "days": "400"})
        got = {r["ticker"]: r for r in d["rows"]}
        self.assertEqual(set(got), {"PETRA300", "DI1F35"})
        self.assertEqual((got["PETRA300"]["kind"], got["PETRA300"]["side"], got["PETRA300"]["position"]), ("option", "call", "short"))
        self.assertTrue(got["PETRA300"]["expiry"] >= TODAY.isoformat())
        self.assertTrue(got["DI1F35"]["expiry"].startswith("2035-01"))
        self.assertEqual(d["rows"][0]["ticker"], "PETRA300")          # nearest expiry first

    def test_no_derivatives(self):
        d = portview.h_portview({"part": "derivs"})
        self.assertTrue(d["none"])


class MixTest(Base):
    def test_currency_and_class(self):
        book = {"empty": False, "value": 1000.0, "rows": [
            {"ticker": "PETR4", "mv": 600.0, "ccy": "BRL", "asset_class": "br_eq", "currency": "BRL"},
            {"ticker": "AAPL34", "mv": 400.0, "ccy": "USD", "asset_class": "bdr", "currency": "BRL"}],
            "fx_note": None, "unpriced": [], "excluded": []}
        with mock.patch.object(funds2, "_book", return_value=book):
            d = portview.h_portview({"part": "mix"})
        self.assertEqual([(b["id"], round(b["weight"], 2)) for b in d["by_currency"]], [("BRL", 0.6), ("USD", 0.4)])
        self.assertEqual(d["listing"][0]["id"], "BRL")
        self.assertEqual(d["by_class"][1]["pt"], "BDRs")


class DvdcalTest(unittest.TestCase):
    def test_declared_amount_passes_through(self):
        items = [{"ex_date": D(5), "pay_date": D(20), "rate": 0.5, "rate_declared": 1.0, "share_factor": 2.0, "rate_basis": "brapi"}]
        rows, _ = dvdcal.ticker_rows("ABCD3", items, None, None, TODAY, 10, 30)
        self.assertEqual((rows[0]["rate"], rows[0]["rate_declared"], rows[0]["rate_basis"]), (0.5, 1.0, "brapi"))

    def test_fii_without_div_proceeds_uses_v2(self):
        from personalbb_worker.sources import brapi_fii
        v2 = {"items": [{"ex_date": D(3), "pay_date": D(10), "label": "RENDIMENTO", "rate": 1.1}], "stale": False}
        with mock.patch.object(app, "h_div", return_value={"items": [], "security": {"name": "HGLG"}, "source": "brapi"}), \
                mock.patch.object(brapi_fii, "dividends", return_value=v2):
            d = dvdcal._fetch("HGLG11")
        self.assertEqual((d["source"], d["items"][0]["rate"]), ("brapi v2 FII", 1.1))
        with mock.patch.object(app, "h_div", return_value={"items": [], "security": {}, "source": "brapi"}), \
                mock.patch.object(brapi_fii, "dividends") as v2call:
            dvdcal._fetch("PETR4")
        v2call.assert_not_called()

    def test_portfolio_scope(self):
        from personalbb_worker import brapifirst
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=["ABCD3"]), \
                mock.patch.object(dvdcal, "calendar", return_value={"rows": []}) as cal:
            d = dvdcal.h_dvdcal({"scope": "portfolio"})
        cal.assert_called_once()
        self.assertEqual(cal.call_args[0][0], ["ABCD3"])
        self.assertEqual(d["scope"], "portfolio")
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=[]):
            self.assertTrue(dvdcal.h_dvdcal({"tickers": "PORT"})["empty"])


if __name__ == "__main__":
    unittest.main()
