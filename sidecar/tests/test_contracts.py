"""C08 response contracts: declarations, runtime validation (strict in dev/test, lenient in the installed app),
metadata (absence is not zero, stale/partial with a reason, usage rules), and the HTTP hook for flows 1 and 4."""

import _isolation  # noqa: F401  (must precede package import)

import http.client  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai_exposure, app, calc, config, contracts, totalreturn  # noqa: E402
from personalbb_worker.contracts import core, meta, schemas  # noqa: E402

TODAY = date.today()


def days_ago(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def bars(n: int = 30, end: int = 0, close: float = 10.0, source: str = "brapi") -> list[dict]:
    """n consecutive daily bars ending `end` days ago (weekends included: the frequency stays daily)."""
    return [{"date": days_ago(end + n - 1 - i), "open": close, "high": close * 1.01, "low": close * 0.99,
             "close": close + i * 0.1, "adj_close": close + i * 0.1, "volume": 1000, "source": source,
             "ingested_at": "2026-11-10T12:00:00Z"} for i in range(n)]


def br_prices(**over) -> dict:
    p = {"security": {"ticker": "PETR4", "name": "Petrobras", "currency": "BRL", "cd_cvm": "9512"},
         "bars": bars(), "sources": ["brapi"], "dividends": [{"ex_date": days_ago(10), "rate": 0.5, "label": "DIVIDENDO"}],
         "dividends_status": "fetched", "errors": [], "ingested_at": "2026-11-10T12:00:00Z"}
    p.update(over)
    return p


def strict(path: str, payload: dict) -> dict:
    with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "strict"}):
        return contracts.respond(path, payload)


def lenient(path: str, payload: dict) -> dict:
    with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "lenient"}):
        return contracts.respond(path, payload)


class RegistryTest(unittest.TestCase):
    def test_every_contract_route_is_registered_and_classified(self):
        registered = {p for p, _ in app.ROUTES_GET}
        tags = [c.tag for c in contracts.CONTRACTS]
        self.assertEqual(len(tags), len(set(tags)))
        for c in contracts.CONTRACTS:
            for p in c.routes:
                self.assertIn(p, registered, f"{c.tag}: {p} is not a GET route")
                self.assertIsNotNone(ai_exposure.route_class(p), f"{c.tag}: {p} has no ASK class")

    def test_paths_find_their_contract(self):
        self.assertEqual(contracts.find("/api/prices/PETR4")[0].tag, "prices.v1")
        self.assertEqual(contracts.find("/api/tr/%5EBVSP")[0].tag, "total_return.v1")  # percent-encoded id
        self.assertEqual(contracts.find("/api/series/SGS:432")[0].tag, "series.v1")
        self.assertEqual(contracts.find("/api/calc")[0].tag, "calc.v1")
        self.assertEqual(contracts.find("/api/tra")[0].tag, "tra.v1")
        self.assertEqual(contracts.find("/api/fin/PETR4")[0].tag, "fin.v1")  # round 2
        self.assertIsNone(contracts.find("/api/div/PETR4"))  # not contracted

    def test_uncontracted_routes_pass_untouched(self):
        payload = {"x": float("nan")}
        self.assertIs(strict("/api/div/PETR4", payload), payload)
        self.assertEqual(strict("/api/prices/PETR4", [1, 2]), [1, 2])  # not an object: nothing to stamp

    def test_mode_follows_the_profile(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": ""}):
            self.assertEqual(contracts.mode(), "strict")  # _isolation sets PERSONALBB_PROFILE=test
            with mock.patch.object(config, "PROFILE", ""):
                self.assertEqual(contracts.mode(), "lenient")  # installed app
        with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "off"}):
            payload = br_prices()
            self.assertIs(contracts.respond("/api/prices/PETR4", payload), payload)


class CoreTest(unittest.TestCase):
    def test_non_finite_numbers_are_rejected_everywhere(self):
        t = core.Obj("T", {"x": core.F(core.Num()), "xs": core.F(core.Arr(core.Null(core.Num())))})
        self.assertEqual(core.validate(t, {"x": 1, "xs": [1.5, None]}), [])
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertTrue(core.validate(t, {"x": bad, "xs": []}))
            self.assertTrue(core.validate(t, {"x": 1, "xs": [bad]}))
            # an undeclared key is still checked: json.dumps would write the invalid token NaN / Infinity
            errs = core.validate(t, {"x": 1, "xs": [], "extra": {"deep": [bad]}})
            self.assertEqual(len(errs), 1)
            self.assertIn("extra.deep[0]", errs[0])

    def test_types(self):
        num, date_ = core.Num().checker(), core.Date().checker()
        for v, ok in ((1, True), (1.5, True), (True, False), ("1", False), (None, False)):
            errs = core.Errors()
            num(v, "v", errs)
            self.assertEqual(not errs, ok, v)
        for v, ok in (("2026-11-10", True), ("10/11/2026", False), ("2026-11-10T00:00", False), (20261110, False)):
            errs = core.Errors()
            date_(v, "d", errs)
            self.assertEqual(not errs, ok, v)
        errs = core.validate(core.Arr(core.Obj("O", {"date": core.F(core.Date())}), ascending="date"),
                             [{"date": "2026-01-02"}, {"date": "2026-01-02"}, {"date": "2026-01-01"}])
        self.assertEqual(len(errs), 2)  # a repeated and a decreasing date
        self.assertIn("not strictly ascending", errs[0])

    def test_error_collection_is_capped(self):
        errs = core.validate(core.Arr(core.Num()), [float("nan")] * 500)
        self.assertEqual(len(errs), core.MAX_ERRORS + 1)
        self.assertIn("stopped", errs[-1])

    def test_sanitize_replaces_only_non_finite_numbers(self):
        self.assertEqual(core.sanitize({"a": [1.0, float("nan"), None, "x"], "b": float("inf"), "c": 0}),
                         {"a": [1.0, None, None, "x"], "b": None, "c": 0})


class PricesTest(unittest.TestCase):
    PATH = "/api/prices/PETR4"

    def test_valid_br_payload_gets_its_metadata(self):
        out = strict(self.PATH, br_prices())
        m = out["metadata"]
        self.assertEqual(out["contract"], "prices.v1")
        self.assertEqual((m["currency"], m["calendar"], m["frequency"], m["measure"], m["unit"]),
                         ("BRL", "B3", "D", "price", "BRL/share"))
        self.assertEqual(m["adjustment"]["close"], "split_adjusted")
        self.assertEqual(m["adjustment"]["adj_close"], "total_return")
        self.assertEqual(m["asof"], TODAY.isoformat())
        self.assertFalse(m["stale"])
        self.assertFalse(m["partial"])
        self.assertIsNone(m["published_at"])
        self.assertIn("published_at", m["null_reasons"])
        self.assertEqual(m["usage"]["ai_class"], "public")
        self.assertTrue(m["usage"]["export"])
        self.assertEqual(m["usage"]["licences"], [{"source": "brapi", "licence": "termos brapi"}])
        json.dumps(out, allow_nan=False)

    def test_fixture_security_through_the_handler(self):
        out = strict("/api/prices/DEMO3", app.h_prices({}, "DEMO3"))
        self.assertEqual(out["metadata"]["adjustment"]["adj_close"], "total_return")
        self.assertFalse(out["metadata"]["stale"])  # synthetic data is never "old"

    def test_missing_close_is_null_with_a_reason_and_zero_is_rejected(self):
        b = bars()
        b[5]["close"] = None
        out = strict(self.PATH, br_prices(bars=b))
        self.assertEqual(out["metadata"]["missing_values"], 1)
        self.assertTrue(out["metadata"]["missing_reason"])
        b = bars()
        b[5]["close"] = 0
        with self.assertRaises(contracts.ContractViolation) as cm:
            strict(self.PATH, br_prices(bars=b))
        self.assertIn("bars[5].close", str(cm.exception))
        self.assertIn("not 0", str(cm.exception))

    def test_zero_is_allowed_where_prices_can_be_non_positive(self):
        b = bars()
        b[3]["close"] = 0.0  # WTI settled below zero in April 2020
        sec = {"ticker": "WTI.CMD", "currency": "USD", "market": "CMDTY", "unit": "US$/bbl"}
        out = strict("/api/prices/WTI.CMD", br_prices(security=sec, bars=b, sources=["brapi"], dividends=[]))
        self.assertEqual(out["metadata"]["adjustment"]["close"], "as_published")

    def test_a_failed_source_with_fresh_bars_is_a_note_not_stale(self):
        # B1: a .US id without a Tiingo key gets today's bars from the Yahoo/Polygon fallback
        sec = {"ticker": "AAPL.US", "currency": "USD", "market": "US", "class": "EQ"}
        out = strict("/api/prices/AAPL.US", br_prices(security=sec, sources=["Yahoo Finance (não oficial, uso pessoal)"],
                                                       errors=["Tiingo: TIINGO_API_KEY not set"], dividends=[]))
        m = out["metadata"]
        self.assertFalse(m["stale"])
        self.assertIn("fonte: Tiingo: TIINGO_API_KEY not set", m["notes"])

    def test_a_cached_copy_is_stale(self):
        out = strict(self.PATH, br_prices(stale_reason="brapi: falha ao atualizar (HTTP 503); cache de 2026-11-09"))
        self.assertTrue(out["metadata"]["stale"])
        self.assertIn("HTTP 503", out["metadata"]["stale_reason"])
        # the cache marker the price modules write (markets._yf_prices, macroseries) counts as well
        sec = {"ticker": "WTI.CMD", "currency": "USD", "market": "CMDTY", "unit": "US$/bbl"}
        out = strict("/api/prices/WTI.CMD", br_prices(security=sec, errors=["FRED indisponível: servindo cache"], dividends=[]))
        self.assertEqual(out["metadata"]["stale_reason"], "FRED indisponível: servindo cache")
        out = strict("/api/prices/WTI.CMD", br_prices(security=sec, errors=["sem token brapi: CL indisponível"], dividends=[]))
        self.assertFalse(out["metadata"]["stale"])  # FRED fallback delivered

    def test_only_a_served_cache_is_stale(self):
        sec = {"ticker": "WTI.CMD", "currency": "USD", "market": "CMDTY", "unit": "US$/bbl"}
        for msg, stale in (("brapi indisponível: servindo cache", True), ("SGS 1: timeout (servindo cache)", True),
                           ("Yahoo Finance: falha ao atualizar — dados em cache de 2026-11-09", True),
                           ("Yahoo Finance: sem dados em cache", False), ("FRED: HTTP 500", False)):
            m = strict("/api/prices/WTI.CMD", br_prices(security=sec, errors=[msg], dividends=[]))["metadata"]
            self.assertEqual(m["stale"], stale, msg)

    def test_an_old_last_price_is_stale(self):
        out = strict(self.PATH, br_prices(bars=bars(end=20)))
        self.assertTrue(out["metadata"]["stale"])
        self.assertIn(days_ago(20), out["metadata"]["stale_reason"])

    def test_proceeds_not_read_make_the_series_partial(self):
        for status in ("not_fetched", "failed", "unavailable"):
            out = strict(self.PATH, br_prices(dividends=[], dividends_status=status, dividends_note=f"motivo {status}"))
            m = out["metadata"]
            self.assertTrue(m["partial"], status)
            self.assertIn("adj_close = close", m["partial_reason"])
            self.assertIn(f"motivo {status}", m["partial_reason"])
            self.assertEqual(m["adjustment"]["adj_close"], m["adjustment"]["close"])

    def test_cotahist_basis_follows_the_restatement(self):
        b = bars(20, end=10, source=app.cotahist.SOURCE) + bars(10)
        both = sorted({app.cotahist.SOURCE, "brapi"})
        m = strict(self.PATH, br_prices(bars=b, sources=both, cotahist_units="current"))["metadata"]
        self.assertEqual(m["adjustment"]["close"], "split_adjusted")
        self.assertIn("convertido", m["adjustment"]["note"])
        m = strict(self.PATH, br_prices(bars=b, sources=both, cotahist_units="raw"))["metadata"]
        self.assertEqual(m["adjustment"]["close"], "mixed")  # share events unread: the only "mixed" case
        m = strict(self.PATH, br_prices(bars=b[:20], sources=[app.cotahist.SOURCE], cotahist_units="raw"))["metadata"]
        self.assertEqual(m["adjustment"]["close"], "unadjusted")

    def test_zero_open_high_low_become_null_with_a_note(self):
        b = bars()
        b[4]["open"], b[6]["low"] = 0, 0.0
        payload = br_prices(bars=b)
        out = strict(self.PATH, payload)
        self.assertIsNone(out["bars"][4]["open"])
        self.assertIsNone(out["bars"][6]["low"])
        self.assertEqual(payload["bars"][4]["open"], 0)  # the handler's payload is not mutated
        self.assertTrue(any("open/high/low" in n for n in out["metadata"]["notes"]))

    def test_unknown_yahoo_class_gets_no_positivity_rule(self):
        b = bars()
        b[3]["close"] = 0.0
        sec = {"ticker": "CL_F.YF", "symbol": "CL=F", "currency": None, "market": "YF", "class": "EQ", "unresolved": True}
        out = strict("/api/prices/CL_F.YF", br_prices(security=sec, bars=b, sources=["Yahoo Finance"], dividends=[]))
        m = out["metadata"]
        self.assertTrue(any("classe do ativo Yahoo desconhecida" in n for n in m["notes"]))
        self.assertEqual(m["adjustment"]["close"], "as_published")

    def test_yahoo_labels_follow_the_class(self):
        tnx = {"ticker": "IDX_TNX.YF", "symbol": "^TNX", "currency": "USD", "market": "YF", "class": "INDEX"}
        m = strict("/api/prices/IDX_TNX.YF", br_prices(security=tnx, sources=["Yahoo Finance"], dividends=[]))["metadata"]
        self.assertEqual((m["measure"], m["currency"], m["unit"]), ("percent", None, "% a.a."))
        n225 = {"ticker": "IDX_N225.YF", "symbol": "^N225", "currency": "JPY", "market": "YF", "class": "INDEX"}
        m = strict("/api/prices/IDX_N225.YF", br_prices(security=n225, sources=["Yahoo Finance"], dividends=[]))["metadata"]
        self.assertEqual((m["measure"], m["currency"], m["adjustment"]["close"]), ("index", None, "as_published"))
        fx = {"ticker": "EURUSD_X.YF", "symbol": "EURUSD=X", "currency": "USD", "market": "YF", "class": "FX"}
        m = strict("/api/prices/EURUSD_X.YF", br_prices(security=fx, sources=["Yahoo Finance"], dividends=[]))["metadata"]
        self.assertEqual(m["adjustment"]["adj_close"], "unadjusted")
        self.assertNotIn("dividendos", m["adjustment"]["note"])

    def test_index_has_no_currency_and_fx_is_a_price_in_both_routes(self):
        cdi = {"ticker": "CDI.IDX", "currency": "BRL", "market": "INDEX", "unit": "índice (base 100)", "base100": True}
        m = strict("/api/prices/CDI", br_prices(security=cdi, sources=["BCB SGS 12"], dividends=[]))["metadata"]
        self.assertIsNone(m["currency"])
        self.assertIn("sem moeda", m["null_reasons"]["currency"])
        usd = {"ticker": "USDBRL.FX", "currency": "BRL", "market": "FX", "unit": "R$/US$"}
        m = strict("/api/prices/USDBRL", br_prices(security=usd, sources=["BCB SGS 1"], dividends=[]))["metadata"]
        self.assertEqual((m["measure"], m["currency"]), ("price", "BRL"))
        self.assertEqual(meta.measure_of("R$/US$"), m["measure"])  # the SERIES side of the same quote

    def test_no_bars_is_partial_and_asof_explains_itself(self):
        out = strict(self.PATH, br_prices(bars=[], sources=[]))
        m = out["metadata"]
        self.assertTrue(m["partial"])
        self.assertIsNone(m["asof"])
        self.assertTrue(m["null_reasons"]["asof"])

    def test_custom_index_is_personal(self):
        sec = {"ticker": "MINHA.CIX", "currency": "BRL", "market": "CIX", "unit": "pts"}
        out = strict("/api/prices/MINHA.CIX", br_prices(security=sec, sources=["PersonalBB CIX"], dividends=[]))
        self.assertEqual(out["metadata"]["usage"]["ai_class"], "personal")

    def test_personal_use_licence_is_noted_on_export(self):
        sec = {"ticker": "SAP.DE.YF", "currency": "EUR", "market": "YF", "class": "EQ"}
        out = strict("/api/prices/SAP.DE.YF", br_prices(security=sec, sources=["Yahoo Finance (não oficial, uso pessoal)"]))
        u = out["metadata"]["usage"]
        self.assertTrue(u["export"])
        self.assertIn("uso pessoal", u["export_note"])
        self.assertEqual(out["metadata"]["calendar"], "exchange")


class ViolationTest(unittest.TestCase):
    """A deliberately broken payload: loud in dev/test, graceful in the installed app."""

    def broken(self):
        b = bars()
        b[2]["close"] = float("nan")
        b[4]["high"] = float("inf")
        return br_prices(bars=b, extra={"ratio": float("-inf")})

    def test_strict_raises(self):
        with self.assertRaises(contracts.ContractViolation) as cm:
            strict("/api/prices/PETR4", self.broken())
        self.assertEqual(cm.exception.tag, "prices.v1")
        self.assertTrue(any("bars[2].close" in e for e in cm.exception.errors))
        self.assertTrue(any("extra.ratio" in e for e in cm.exception.errors))

    def test_lenient_degrades_and_marks_the_response(self):
        before = contracts.violations().get("prices.v1", 0)
        with mock.patch("sys.stderr"):
            out = lenient("/api/prices/PETR4", self.broken())
        v = out["contract_violation"]
        self.assertEqual(v["contract"], "prices.v1")
        self.assertEqual(v["count"], 3)
        self.assertIsNone(out["bars"][2]["close"])
        self.assertIsNone(out["bars"][4]["high"])
        self.assertIsNone(out["extra"]["ratio"])
        json.dumps(out, allow_nan=False)  # valid JSON again
        self.assertEqual(contracts.violations()["prices.v1"], before + 1)
        # the degraded response still follows the declaration, contract_violation included
        self.assertEqual(contracts.by_tag("prices.v1").validate(out), [])

    def test_lenient_rebuilds_the_metadata_after_nulling(self):
        # B4: the NaN close of the last bar becomes null, so asof moves back and the value counts as missing
        b = bars()
        b[-1]["close"] = float("nan")
        with mock.patch("sys.stderr"):
            out = lenient("/api/prices/PETR4", br_prices(bars=b))
        m = out["metadata"]
        self.assertEqual(m["asof"], b[-2]["date"])
        self.assertEqual(m["missing_values"], 1)
        self.assertTrue(m["missing_reason"])
        self.assertEqual(contracts.by_tag("prices.v1").validate(out), [])

    def test_lenient_survives_a_metadata_builder_crash(self):
        c = contracts.by_tag("series.v1")
        with mock.patch.object(c, "stamp", side_effect=RuntimeError("boom")), mock.patch("sys.stderr"):
            out = lenient("/api/series/SGS:432", {"id": "SGS:432", "obs": [{"date": "2026-01-01", "value": math.nan}]})
            self.assertIn("boom", out["contract_violation"]["errors"][0])
            self.assertIsNone(out["obs"][0]["value"])
            with self.assertRaises(RuntimeError):
                strict("/api/series/SGS:432", {"id": "SGS:432", "obs": []})

    def test_metadata_rules(self):
        m = meta.base(stale=True, partial=True, missing_values=2, currency=None,
                      usage={"export": True, "export_note": None, "ai_class": "public", "licences": []})
        errs = core.validate(schemas.METADATA, m)
        for field in ("stale_reason", "partial_reason", "missing_reason", "currency", "asof"):
            self.assertTrue(any(e.startswith(field) for e in errs), (field, errs))


class TotalReturnTest(unittest.TestCase):
    def rec(self, ticker, kind, currency, n=500, end=0, divs=None, **extra):
        dates = [days_ago(end + n - 1 - i) for i in range(n)]
        return {"ticker": ticker, "dates": dates, "closes": [10 + i * 0.01 for i in range(n)], "divs": divs or {},
                "splits": {}, "sources": ["brapi" if kind == "br" else "Tiingo"], "notes": [], "name": ticker, "kind": kind,
                "basis": "teste", "currency": currency, "errors": [], "ingested_at": "2026-11-10T12:00:00Z", **extra}

    def test_tr_item_is_valid(self):
        a = totalreturn.analyse(self.rec("PETR4", "br", "BRL", divs={100: 0.3}, dividends_status="fetched"), "1Y", TODAY)
        out = strict("/api/tr/PETR4", a)
        self.assertEqual(out["contract"], "total_return.v1")
        self.assertEqual(out["metadata"]["adjustment"]["value"], "total_return")
        self.assertFalse(out["metadata"]["partial"])

    def test_index_currency_is_not_a_different_currency(self):
        # B3: PETR4 vs ^BVSP (the TRA placeholder example)
        items = [totalreturn.analyse(self.rec("PETR4", "br", "BRL", dividends_status="fetched"), "1Y", TODAY),
                 totalreturn.analyse(self.rec("^BVSP", "index", None), "1Y", TODAY)]
        m = strict("/api/tra", {"period": "1Y", "items": items, "errors": {}})["metadata"]
        self.assertEqual(m["currency"], "BRL")
        self.assertNotIn("currency", m["null_reasons"])

    def test_failed_source_with_fresh_prices_is_not_stale(self):
        a = totalreturn.analyse(self.rec("SPY.US", "us", "USD", errors=["Tiingo: TIINGO_API_KEY not set"]), "1Y", TODAY)
        self.assertFalse(strict("/api/tr/SPY.US", a)["metadata"]["stale"])
        a = totalreturn.analyse(self.rec("PETR4", "br", "BRL", stale_reason="brapi: cache"), "1Y", TODAY)
        self.assertEqual(strict("/api/tr/PETR4", a)["metadata"]["stale_reason"], "brapi: cache")

    def test_yahoo_ids_are_their_own_kind(self):
        # B2: SAP.DE.YF was routed to the crypto record (365-day vol, calendar days, 2-day stale rule)
        n = 300
        dates = [days_ago(n - 1 - i) for i in range(n)]
        closes = [100 * (1.01 if i % 2 else 0.99) ** (i % 7) for i in range(n)]
        sec = {"ticker": "SAP.DE.YF", "symbol": "SAP.DE", "name": "SAP", "class": "EQ", "currency": "EUR", "market": "YF",
               "days_per_year": 252}
        p = {"security": sec, "bars": [{"date": d, "close": c} for d, c in zip(dates, closes)], "sources": ["Yahoo Finance"],
             "dividends": [{"ex_date": dates[100], "rate": 2.0}], "errors": [], "ingested_at": "2026-11-10T00:00:00Z"}
        with mock.patch("personalbb_worker.markets.prices", return_value=p):
            rec = totalreturn.record("SAP.DE.YF")
        self.assertEqual((rec["kind"], rec["per_year"], rec["currency"]), ("yf", 252, "EUR"))
        self.assertEqual(rec["divs"], {100: 2.0})
        a = totalreturn.analyse(rec, "MAX", TODAY)
        _, tr = totalreturn.chain(rec["closes"], rec["divs"], {})
        self.assertAlmostEqual(a["metrics"]["vol"], totalreturn.risk(tr, 252)[0])
        self.assertNotAlmostEqual(a["metrics"]["vol"], totalreturn.risk(tr, 365)[0])
        self.assertIsNotNone(a["metrics"]["dy_12m"])
        m = strict("/api/tr/SAP.DE.YF", a)["metadata"]
        self.assertEqual((m["calendar"], m["currency"]), ("exchange", "EUR"))

    def test_tra_flags_mixed_currencies_and_end_dates(self):
        items = [totalreturn.analyse(self.rec("PETR4", "br", "BRL", dividends_status="fetched"), "1Y", TODAY),
                 totalreturn.analyse(self.rec("SPY.US", "us", "USD", end=12), "1Y", TODAY)]
        out = strict("/api/tra", {"period": "1Y", "items": items, "errors": {"XXXX3": "sem histórico"}})
        m = out["metadata"]
        self.assertIsNone(m["currency"])
        self.assertIn("moedas diferentes", m["null_reasons"]["currency"])
        self.assertTrue(m["partial"])
        self.assertIn("XXXX3", m["partial_reason"])
        self.assertIn("últimas datas diferentes", m["partial_reason"])
        self.assertTrue(out["items"][1]["metadata"]["stale"])  # last price 12 days old
        self.assertEqual(out["items"][0]["metadata"]["currency"], "BRL")

    def test_br_without_proceeds_is_partial(self):
        a = totalreturn.analyse(self.rec("PETR4", "br", "BRL", dividends_status="not_fetched"), "1Y", TODAY)
        out = strict("/api/tr/PETR4", a)
        self.assertIn("retorno total = preço", out["metadata"]["partial_reason"])

    def test_length_mismatch_is_a_violation(self):
        a = totalreturn.analyse(self.rec("PETR4", "br", "BRL"), "1Y", TODAY)
        a["tr"] = a["tr"][:-1]  # one value short
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/tr/PETR4", a)


class SeriesTest(unittest.TestCase):
    def sgs(self, **over):
        s = {"id": "SGS:433", "label": "IPCA mensal", "unit": "% a.m.", "freq": "M",
             "obs": [{"date": f"2026-{m:02d}-01", "value": 0.4 + m / 100} for m in range(1, 10)],
             "source": "BCB SGS", "url": "https://www3.bcb.gov.br/sgspub/ (série 433)",
             "ingested_at": "2026-11-10T12:00:00Z", "stale": False, "error": None}
        s.update(over)
        return s

    def test_valid_series(self):
        out = strict("/api/series/SGS:433", self.sgs())
        m = out["metadata"]
        self.assertEqual((m["frequency"], m["measure"], m["calendar"], m["transformation"]), ("M", "percent", "publisher", "none"))
        self.assertIsNone(m["currency"])
        self.assertTrue(m["revision"]["tracked"])
        self.assertEqual(m["asof"], "2026-09-01")
        self.assertEqual(m["usage"]["licences"][0]["licence"], "dados abertos")

    def test_index_is_not_a_rate(self):
        out = strict("/api/series/SGS:24363", self.sgs(id="SGS:24363", unit="índice", label="IBC-Br"))
        self.assertEqual(out["metadata"]["measure"], "index")

    def test_null_value_vs_zero(self):
        obs = self.sgs()["obs"]
        obs[3] = {"date": obs[3]["date"], "value": None}
        obs[4] = {"date": obs[4]["date"], "value": 0.0}  # a 0% month is a value, not a gap
        out = strict("/api/series/SGS:433", self.sgs(obs=obs))
        self.assertEqual(out["metadata"]["missing_values"], 1)
        self.assertTrue(out["metadata"]["missing_reason"])

    def test_stale_and_empty(self):
        out = strict("/api/series/SGS:433", self.sgs(stale=True, error="BCB SGS: timeout"))
        self.assertEqual(out["metadata"]["stale_reason"], "BCB SGS: timeout")
        out = strict("/api/series/SGS:433", self.sgs(obs=[]))
        self.assertTrue(out["metadata"]["partial"])
        self.assertIsNone(out["metadata"]["asof"])

    def test_frequency_inferred_and_daily_not_revised(self):
        obs = [{"date": days_ago(10 - i), "value": 5.0} for i in range(10)]
        out = strict("/api/series/PTAX:EUR", self.sgs(id="PTAX:EUR", freq="", unit="R$/€", obs=obs, source="BCB PTAX"))
        m = out["metadata"]
        self.assertEqual(m["frequency"], "D")
        self.assertEqual(m["currency"], "BRL")
        self.assertFalse(m["revision"]["tracked"])

    def test_projections_do_not_move_asof(self):
        # IMF WEO: values dated after today are projections
        obs = [{"date": f"{y}-12-31", "value": 2.0 + y % 3} for y in range(TODAY.year - 5, TODAY.year + 5)]
        out = strict("/api/series/IMF:NGDP_RPCH.BRA", self.sgs(id="IMF:NGDP_RPCH.BRA", unit="%", freq="A", obs=obs,
                                                             source="IMF WEO"))
        m = out["metadata"]
        self.assertEqual(m["asof"], f"{TODAY.year - 1}-12-31")
        self.assertTrue(any("projeções" in n for n in m["notes"]), m["notes"])

    def test_nan_and_unsorted_observations_fail(self):
        obs = self.sgs()["obs"]
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/series/SGS:433", self.sgs(obs=obs[:2] + [{"date": "2026-03-01", "value": float("nan")}]))
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/series/SGS:433", self.sgs(obs=list(reversed(obs))))


class CalcTest(unittest.TestCase):
    SERIES = {
        "SGS:432": {"id": "SGS:432", "label": "Selic meta", "unit": "% a.a.", "freq": "D", "source": "BCB SGS",
                    "ingested_at": "2026-11-10T12:00:00Z", "stale": False, "error": None,
                    "obs": [{"date": days_ago(400 - i), "value": 10.5} for i in range(0, 400, 1)]},
        "SGS:24363": {"id": "SGS:24363", "label": "IBC-Br", "unit": "índice", "freq": "M", "source": "BCB SGS",
                      "ingested_at": "2026-11-09T12:00:00Z", "stale": True, "error": "BCB SGS: HTTP 500",
                      "obs": [{"date": f"{y}-{m:02d}-01", "value": 140.0 + m}
                              for y in (TODAY.year - 1, TODAY.year) for m in range(1, 13)
                              if f"{y}-{m:02d}-01" <= TODAY.isoformat()]},
    }

    def run_calc(self, expr):
        with mock.patch.object(app, "_series", side_effect=lambda sid, years: self.SERIES[sid]):
            return calc.h_calc({"expr": expr, "years": "1"})

    def test_calc_result_follows_its_contract(self):
        out = strict("/api/calc", self.run_calc("SGS:432 - SGS:24363"))
        m = out["metadata"]
        self.assertEqual(out["contract"], "calc.v1")
        self.assertEqual(m["transformation"], "SGS:432 - SGS:24363")
        self.assertEqual(m["frequency"], "M")
        self.assertTrue(m["stale"])
        self.assertIn("HTTP 500", m["stale_reason"])
        self.assertTrue(any("misturam taxa" in n for n in m["notes"]), m["notes"])
        self.assertTrue(any("alinhadas pela mais baixa" in n for n in m["notes"]), m["notes"])
        self.assertIsNone(m["unit"])
        self.assertTrue(m["null_reasons"]["unit"])

    def test_rates_of_different_periods_are_flagged(self):
        series = {**self.SERIES, "SGS:433": {**self.SERIES["SGS:24363"], "id": "SGS:433", "unit": "% a.m.", "stale": False,
                                              "error": None}}
        with mock.patch.object(app, "_series", side_effect=lambda sid, years: series[sid]):
            out = strict("/api/calc", calc.h_calc({"expr": "SGS:432 - SGS:433", "years": "1"}))
        notes = out["metadata"]["notes"]
        self.assertTrue(any("taxas de períodos diferentes (% a.a., % a.m.)" in n for n in notes), notes)
        self.assertFalse(any("misturam taxa" in n for n in notes), notes)

    def test_frequency_inference_agrees_with_ecst(self):
        from personalbb_worker import ecst
        for step in (1, 7, 30, 91, 365):
            dates = [(TODAY - timedelta(days=step * (20 - i))).isoformat() for i in range(20)]
            self.assertEqual(meta.infer_freq(dates), ecst.infer_freq([{"date": d} for d in dates]), step)
        self.assertIsNone(meta.infer_freq(dates[:2]))

    def test_cix_in_a_formula_is_personal(self):
        out = strict("/api/calc", {**self.run_calc("SGS:432 * 2"), "expr": "CIX:MINHA * 2"})
        self.assertEqual(out["metadata"]["usage"]["ai_class"], "personal")


class PricesHandlerTest(unittest.TestCase):
    """h_prices (B3 path) feeds the contract: cached brapi answers, proceeds read or not, COTAHIST restated to today's
    shares, and the in-process consumers that need the as-traded price (close_raw)."""

    T = "ZZZZ3"

    def setUp(self):
        self.warm = mock.patch.dict(app._warm, {"tickers": "ready"})  # no CVM download to resolve the ticker
        self.warm.start()
        conn = app.store.db()
        conn.execute("DELETE FROM price_bar WHERE ticker=?", (self.T,))
        conn.execute("DELETE FROM kv WHERE k LIKE ?", (f"brapi:{self.T}:%",))
        conn.commit()

    def tearDown(self):
        self.warm.stop()

    def put(self, rows, source):
        conn = app.store.db()
        conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         [(self.T, d, c, c, c, c, 100, None, None, source, "2026-11-10T00:00:00Z") for d, c in rows])
        conn.commit()

    def quote(self, **over):
        q = {"ticker": self.T, "dividends": [], "share_events": [], "ingested_at": "2026-11-10T00:00:00Z"}
        q.update(over)
        return q

    def patched(self, quote, cached=None):
        """brapi mocked: quote() answers `quote` (or raises it), cached_quote() answers `cached` ((data, epoch) or None)."""
        def fetch(t, rng=None):
            if isinstance(quote, Exception):
                raise quote
            return quote
        stack = [mock.patch.object(app.brapi, "quote", side_effect=fetch),
                 mock.patch.object(app.brapi, "cached_quote", return_value=cached),
                 mock.patch.object(app.config, "BRAPI_TOKEN", None, create=True)]
        return stack

    def prices(self, quote, cached=None):
        stack = self.patched(quote, cached)
        live = stack[0].start()
        for p in stack[1:]:
            p.start()
        try:
            out = strict(f"/api/prices/{self.T}", app.h_prices({}, self.T))
        finally:
            for p in stack:
                p.stop()
        self.live_calls = live.call_count
        return out

    # -------------------------------------------------------------- brapi answers

    def test_cached_brapi_answer_is_stale(self):
        self.put([(days_ago(i), 10.0) for i in range(5)], "brapi")
        out = self.prices(self.quote(stale=True, stale_error="brapi: HTTP 503"))
        self.assertIn("HTTP 503", out["stale_reason"])
        self.assertTrue(out["metadata"]["stale"])
        self.assertIn("HTTP 503", out["metadata"]["stale_reason"])

    def test_answer_without_dividends_is_unavailable(self):
        self.put([(days_ago(i), 10.0) for i in range(5)], "brapi")
        q = self.quote()
        del q["dividends"]
        out = self.prices(q)
        self.assertEqual(out["dividends_status"], "unavailable")
        self.assertIn("não trouxe proventos", out["metadata"]["partial_reason"])
        self.assertEqual(self.prices(self.quote())["dividends_status"], "fetched")

    def test_real_ingest_without_dividends_data(self):
        # R2-B2: brapi._ingest writes dividends / share_events only when the answer carries dividendsData
        hist = [{"date": int(datetime.combine(TODAY - timedelta(days=i), datetime.min.time()).timestamp()) + 43200,
                 "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 100} for i in range(5)]
        bare = {"results": [{"symbol": self.T, "historicalDataPrice": hist}]}
        q = app.brapi._ingest(self.T, "3mo", bare)
        self.assertNotIn("dividends", q)
        self.assertNotIn("share_events", q)
        with_data = app.brapi._ingest(self.T, "3mo", {"results": [{**bare["results"][0], "dividendsData": {}}]})
        self.assertEqual((with_data["dividends"], with_data["share_events"]), ([], []))
        self.assertGreaterEqual(int(app.brapi.CACHE_VERSION.lstrip("v")), 4)  # records before v4 always carried the keys
        # through the real quote(): COTAHIST next to brapi bars, no proceeds reported -> unavailable, events unread
        self.put([(days_ago(40 - i), 20.0) for i in range(20)], app.cotahist.SOURCE)
        with mock.patch.object(app.brapi, "get_json", return_value=bare), \
                mock.patch.object(app.config, "BRAPI_TOKEN", None, create=True):
            out = strict(f"/api/prices/{self.T}", app.h_prices({}, self.T))
        self.assertEqual(out["dividends_status"], "unavailable")
        self.assertEqual(out["cotahist_units"], "raw")
        self.assertEqual(out["metadata"]["adjustment"]["close"], "mixed")

    # -------------------------------------------------------------- COTAHIST restated

    def split_history(self):
        """COTAHIST as traded: 20.00 up to the 2-for-1 split's last cum date, 10.00 after; brapi bars at 10.00."""
        cut = days_ago(30)
        self.put([(days_ago(40 - i), 20.0 if days_ago(40 - i) <= cut else 10.0) for i in range(20)], app.cotahist.SOURCE)
        self.put([(days_ago(i), 10.0) for i in range(10)], "brapi")
        return {"date": cut, "factor": 2, "label": "DESDOBRAMENTO"}

    def test_split_inside_cotahist_is_restated_like_tra(self):
        split = self.split_history()
        out = self.prices(self.quote(share_events=[split]))
        closes = [b["close"] for b in out["bars"]]
        self.assertEqual(set(closes), {10.0})  # no jump at the split
        early = out["bars"][0]
        self.assertEqual(early["close_raw"], 20.0)  # as traded, kept
        self.assertNotIn("split_adj", early)  # R2-B1: split_adj keeps its US meaning only
        self.assertEqual(out["cotahist_units"], "current")
        self.assertEqual(out["metadata"]["adjustment"]["close"], "split_adjusted")
        self.assertEqual(out["metadata"]["volume_unit"], "misto: BRL negociado (COTAHIST) e ações (brapi)")
        # TRA reads the same bars: same closes on the same dates, not converted a second time
        with mock.patch.object(app.brapi, "quote", return_value=self.quote(share_events=[split])), \
                mock.patch.object(app.config, "BRAPI_TOKEN", None, create=True):
            rec = totalreturn.record(self.T)
        self.assertEqual(rec["dates"], [b["date"] for b in out["bars"]])
        self.assertEqual(rec["closes"], closes)

    def test_restated_close_must_match_brapi_on_shared_dates(self):
        # R2-B3: brapi's list lacks the split, so the converted COTAHIST close (20.00) disagrees with brapi's (10.00)
        cut = days_ago(30)
        self.put([(days_ago(40 - i), 20.0 if days_ago(40 - i) <= cut else 10.0) for i in range(20)], app.cotahist.SOURCE)
        self.put([(days_ago(i), 10.0) for i in range(36)], "brapi")  # also on COTAHIST dates
        out = self.prices(self.quote(share_events=[]))
        self.assertIn("cotahist_check", out)
        self.assertEqual(out["metadata"]["adjustment"]["close"], "mixed")
        self.assertIn("não confere", out["metadata"]["adjustment"]["note"])
        out = self.prices(self.quote(share_events=[{"date": cut, "factor": 2, "label": "DESDOBRAMENTO"}]))
        self.assertNotIn("cotahist_check", out)  # with the event, both agree
        self.assertEqual(out["metadata"]["adjustment"]["close"], "split_adjusted")

    def test_cross_check_tolerates_brapi_cent_rounding_and_a_single_odd_day(self):
        # an old cheap history restated by 32: 5.00 / 32 = 0.15625, which brapi stores rounded to 0.16 (2.4% off)
        cut = days_ago(30)
        self.put([(days_ago(40 - i), 5.0 if days_ago(40 - i) <= cut else 0.16) for i in range(20)], app.cotahist.SOURCE)
        self.put([(days_ago(i), 0.16) for i in range(36)], "brapi")
        out = self.prices(self.quote(share_events=[{"date": cut, "factor": 32, "label": "DESDOBRAMENTO"}]))
        self.assertNotIn("cotahist_check", out)
        self.assertEqual(out["metadata"]["adjustment"]["close"], "split_adjusted")
        # one mismatching overlap date alone is not enough to call an event missing
        self.put([(days_ago(35), 0.25)], "brapi")
        out = self.prices(self.quote(share_events=[{"date": cut, "factor": 32, "label": "DESDOBRAMENTO"}]))
        self.assertNotIn("cotahist_check", out)

    def test_unread_share_events_fall_back_to_mixed_and_declared_proceeds(self):
        self.split_history()
        ex = days_ago(35)  # a proceed going ex on a raw COTAHIST bar (20.00 as traded)
        q = self.quote(dividends=[{"ex_date": ex, "rate": 0.5, "rate_declared": 1.0, "share_factor": 2.0}])
        del q["share_events"]
        out = self.prices(q)
        self.assertEqual(out["cotahist_units"], "raw")
        self.assertEqual(out["metadata"]["adjustment"]["close"], "mixed")
        first = out["bars"][0]
        self.assertAlmostEqual(first["adj_close"], 20.0 * (1 - 1.0 / 20.0))  # declared 1.00 / as-traded 20.00
        self.assertEqual(out["dividends"][0]["rate"], 0.5)  # the payload keeps brapi's current-share amount

    # -------------------------------------------------------------- fresh COTAHIST: cached proceeds and events

    def fresh_import(self):
        self.put([(days_ago(10 - i), 10.0) for i in range(10)], app.cotahist.SOURCE)  # imported yesterday

    def test_fresh_cotahist_reads_a_recent_cache(self):
        self.fresh_import()
        cached = self.quote(dividends=[{"ex_date": days_ago(5), "rate": 1.0}], ingested_at="2026-11-08T00:00:00Z")
        out = self.prices(RuntimeError("must not be called"), cached=(cached, time.time() - 2 * 86400))
        self.assertEqual(self.live_calls, 0)  # two days old: no request
        self.assertEqual(out["dividends_status"], "fetched")
        self.assertFalse(out["metadata"]["partial"])
        self.assertNotEqual(out["bars"][0]["adj_close"], out["bars"][0]["close"])
        self.assertIn("proventos do cache de 2026-11-08T00:00:00Z", out["metadata"]["notes"])

    def test_fresh_cotahist_refreshes_an_old_cache_for_its_events(self):
        self.fresh_import()
        old = (self.quote(share_events=[], ingested_at="2026-09-01T00:00:00Z"), time.time() - 30 * 86400)
        split = {"date": days_ago(5), "factor": 2, "label": "DESDOBRAMENTO"}
        out = self.prices(self.quote(share_events=[split]), cached=old)
        self.assertEqual(self.live_calls, 1)  # 30 days old: asked again
        self.assertEqual(out["share_events"], [{"date": days_ago(5), "factor": 2.0}])
        self.assertEqual(out["bars"][0]["close_raw"], 10.0)
        # the refresh fails: the old record serves, with a note
        out = self.prices(app.SourceError("brapi", "HTTP 503"), cached=old)
        self.assertIn("eventos do cache de 2026-09-01", out["metadata"]["notes"])
        self.assertEqual(out["dividends_status"], "fetched")

    def test_fresh_cotahist_without_proceeds_is_partial(self):
        self.fresh_import()
        out = self.prices(app.SourceError("brapi", "HTTP 503"))  # nothing cached, and the one fetch fails
        self.assertEqual(self.live_calls, 1)
        self.assertEqual(out["dividends_status"], "failed")
        self.assertTrue(out["metadata"]["partial"])
        self.assertIn("falha na brapi", out["metadata"]["partial_reason"])

    def test_fixtures_mode_reason(self):
        self.put([(days_ago(i), 10.0) for i in range(5)], "brapi")
        with mock.patch.object(app.config, "MODE", "fixtures"):
            p = app.h_prices({}, self.T)
        self.assertEqual(p["dividends_status"], "not_fetched")
        self.assertIn("modo fixtures", p["dividends_note"])

    # -------------------------------------------------------------- consumers that need the as-traded price

    def with_split(self, fn):
        split = self.split_history()
        stack = self.patched(self.quote(share_events=[split]))
        for p in stack:
            p.start()
        try:
            return fn()
        finally:
            for p in stack:
                p.stop()

    def test_optbacktest_nominal_closes_are_as_traded(self):
        from personalbb_worker import optbacktest
        raw = self.with_split(lambda: optbacktest.nominal_closes(self.T))
        self.assertEqual(raw[days_ago(40)], 20.0)  # before the split, as traded
        self.assertEqual(raw[days_ago(25)], 10.0)
        self.assertEqual(raw[days_ago(0)], 10.0)

    def test_ivhist_backfill_spot_is_as_traded(self):
        from personalbb_worker import ivhist
        spots = []

        def chain(u, expiry, on, spot, rate):
            spots.append((on, spot))
            return None, None, None
        with mock.patch.object(ivhist.options, "rate_curve", return_value={}), \
                mock.patch.object(ivhist.options, "risk_free", return_value={"r_cont": 0.1}), \
                mock.patch.object(ivhist, "_past_chain_iv", side_effect=chain):
            self.with_split(lambda: ivhist.backfill(self.T, weeks=6))
        by_day = dict(spots)
        pre = [s for d, s in by_day.items() if d <= days_ago(30)]
        self.assertTrue(pre, spots)
        self.assertEqual(set(pre), {20.0})  # the traded spot, like the past chains' strikes

    def test_lean_feed_raw_close_is_as_traded(self):
        from personalbb_worker.lean import feed
        payload = self.with_split(lambda: app.h_prices({}, self.T))
        s = feed.from_payload(self.T, payload)
        i = s.index[date.fromisoformat(days_ago(40))]
        self.assertAlmostEqual(s.close[i], 10.0)  # today's shares
        self.assertEqual(s.raw_close[i], 20.0)
        self.assertTrue(s.raw_traded[i])  # pitshares applies only the events up to that day
        self.assertIsNone(s.split_adj)  # no US-style factor on B3 bars
        j = s.index[date.fromisoformat(days_ago(0))]
        self.assertEqual((s.raw_close[j], s.raw_traded[j]), (10.0, False))


class HttpHookTest(unittest.TestCase):
    """The hook in app.Handler._run, end to end over loopback."""

    def setUp(self):
        self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=2)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
            r = c.getresponse()
            raw = r.read().decode("utf-8")
            return r.status, json.loads(raw, parse_constant=lambda tok: self.fail(f"invalid JSON token {tok}"))
        finally:
            c.close()

    def broken_routes(self):
        def h(q, ticker):
            b = bars()
            b[0]["close"] = float("nan")
            return br_prices(bars=b)
        return [(r"^/api/prices/([A-Za-z0-9._^=\-]+)$", h), *app.ROUTES_GET]

    def test_contracted_route_is_stamped(self):
        status, body = self.get("/api/prices/DEMO3")
        self.assertEqual(status, 200)
        self.assertEqual(body["contract"], "prices.v1")
        self.assertIn("metadata", body)
        self.assertNotIn("contract_violation", body)

    def test_the_dispatcher_pattern_picks_the_contract(self):
        with mock.patch.object(contracts, "find", side_effect=AssertionError("path re-matched")):
            status, body = self.get("/api/prices/DEMO3")
        self.assertEqual((status, body["contract"]), (200, "prices.v1"))
        self.assertEqual(contracts.respond("/api/div/X", {"a": 1}, r"^/api/div/([A-Za-z0-9._^=\-]+)$"), {"a": 1})

    def test_violation_fails_loudly_in_the_test_profile(self):
        with mock.patch.object(app, "ROUTES_GET", self.broken_routes()), mock.patch("traceback.print_exc"), \
                mock.patch("sys.stderr"):
            status, body = self.get("/api/prices/PETR4")
        self.assertEqual(status, 500)
        self.assertIn("ContractViolation", body["error"])
        self.assertIn("bars[0].close", body["error"])

    def test_violation_degrades_in_the_installed_app(self):
        with mock.patch.object(app, "ROUTES_GET", self.broken_routes()), mock.patch("sys.stderr"), \
                mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": ""}), \
                mock.patch.object(config, "PROFILE", ""):
            status, body = self.get("/api/prices/PETR4")
        self.assertEqual(status, 200)
        self.assertIsNone(body["bars"][0]["close"])
        self.assertEqual(body["contract_violation"]["contract"], "prices.v1")


if __name__ == "__main__":
    unittest.main()
