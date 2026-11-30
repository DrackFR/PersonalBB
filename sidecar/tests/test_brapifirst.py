"""brapifirst.prefer: brapi first, the original source on failure; ValueError propagates; the reason is reported."""

import _isolation  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import brapifirst, config
from personalbb_worker.net import SourceError
from personalbb_worker.sources.brapi_pro import TokenMissing


class PreferTest(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_brapi_answers(self):
        out = brapifirst.prefer(lambda: {"v": 1}, lambda: {"v": 2})
        self.assertEqual(out, {"v": 1, "source_used": "brapi"})

    def test_source_error_falls_back_with_reason(self):
        def boom():
            raise SourceError("brapi", "HTTP 500", 500)
        out = brapifirst.prefer(boom, lambda: {"v": 2})
        self.assertEqual(out["v"], 2)
        self.assertEqual(out["source_used"], "fallback")
        self.assertIn("HTTP 500", out["brapi_error"])

    def test_unusable_answer_falls_back(self):
        out = brapifirst.prefer(lambda: {"rows": []}, lambda: {"rows": [1]}, usable=lambda o: bool(o["rows"]))
        self.assertEqual(out["rows"], [1])
        self.assertEqual(out["source_used"], "fallback")

    def test_value_error_is_not_a_brapi_failure(self):
        def bad():
            raise ValueError("ticker inválido")
        fb = mock.Mock(return_value={})
        with self.assertRaises(ValueError):
            brapifirst.prefer(bad, fb)
        fb.assert_not_called()

    def test_no_token_skips_brapi(self):
        primary = mock.Mock(return_value={"v": 1})
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            out = brapifirst.prefer(primary, lambda: {"v": 2})
        primary.assert_not_called()
        self.assertEqual(out["source_used"], "fallback")
        self.assertIn("token", out["brapi_error"])

    def test_no_token_without_fallback_raises_token_missing(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), self.assertRaises(TokenMissing):
            brapifirst.prefer(lambda: {"v": 1}, None)

    def test_fixtures_mode_never_calls_brapi(self):
        primary = mock.Mock(return_value={"v": 1})
        with mock.patch.object(config, "MODE", "fixtures"):
            out = brapifirst.prefer(primary, lambda: {"v": 2}, needs_token=False)
        primary.assert_not_called()
        self.assertEqual(out["v"], 2)

    def test_fallback_failure_carries_brapi_reason(self):
        def b():
            raise SourceError("brapi", "timeout")
        def f():
            raise SourceError("BCB", "HTTP 503", 503)
        with self.assertRaises(SourceError) as cm:
            brapifirst.prefer(b, f)
        self.assertIn("timeout", cm.exception.brapi_error)


class ScopeTest(unittest.TestCase):
    def test_explicit_tickers(self):
        self.assertEqual(brapifirst.scope_tickers({"tickers": "petr4, vale3 PETR4"}), (["PETR4", "VALE3"], "tickers"))

    def test_portfolio_scope(self):
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=["ITUB4"]):
            self.assertEqual(brapifirst.scope_tickers({"scope": "portfolio"}), (["ITUB4"], "portfolio"))
            self.assertEqual(brapifirst.scope_tickers({"tickers": "PORT"}), (["ITUB4"], "portfolio"))

    def test_empty_portfolio_is_an_input_error(self):
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=[]), self.assertRaises(ValueError):
            brapifirst.scope_tickers({"scope": "carteira"})

    def test_nothing_given(self):
        with self.assertRaises(ValueError):
            brapifirst.scope_tickers({})


if __name__ == "__main__":
    unittest.main()
