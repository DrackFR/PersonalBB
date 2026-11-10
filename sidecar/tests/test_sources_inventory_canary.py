"""Canary alerts (C09), offline: sidecar/canary.py turns a failed check into what failed, the likely cause, the fallback the
app uses for that source and what it means for the user. The checks here are injected, so nothing touches the network."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import diag, sources_inventory as si
from personalbb_worker.net import SourceError

CANARY_PATH = Path(__file__).resolve().parents[1] / "canary.py"


def _canary():
    spec = importlib.util.spec_from_file_location("pbb_canary_alerts", CANARY_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _raise(exc):
    def fn():
        raise exc
    return fn


class ClassifyTest(unittest.TestCase):
    def setUp(self):
        self.c = _canary()

    def test_causes(self):
        cases = [
            (SourceError("Kraken", "HTTP 503", 503), "provider_down"),
            (SourceError("FRED", "HTTP 429", 429), "rate_limit"),
            (SourceError("FRED", "HTTP 403", 403), "auth"),
            (SourceError("SEC EDGAR", "HTTP 401", 401), "auth"),
            (SourceError("Binance", "HTTP 451", 451), "blocked"),
            (SourceError("BCB SGS", "HTTP 404", 404), "moved"),
            (SourceError("Coinbase", "network error: [Errno 11001] getaddrinfo failed"), "network"),
            (SourceError("Kraken", "network error: timed out"), "network"),
            (SourceError("Kraken", "fonte temporariamente indisponível"), "provider_down"),
            (SourceError("Kraken", "resposta OHLC sem candles"), "format"),
            (AssertionError("PETR4 sem preço"), "shape"),
            (AssertionError("SGS 432: stale"), "stale"),
            (KeyError("observations"), "format"),
            (ValueError("not enough values to unpack"), "format"),
            (RuntimeError("boom"), "unknown"),
        ]
        for exc, want in cases:
            with self.subTest(exc=repr(exc)):
                cat, cause = self.c.classify(exc)
                self.assertEqual(cat, want)
                self.assertTrue(cause)


class AlertTest(unittest.TestCase):
    def setUp(self):
        self.c = _canary()

    def test_failed_check_carries_what_cause_fallback(self):
        checks = [("kraken", "Kraken (BTC-USD)", None, _raise(SourceError("Kraken", "HTTP 503", 503)))]
        (r,) = self.c.run(checks=checks)
        self.assertEqual(r["status"], "FAIL")
        a = r["alert"]
        self.assertEqual((a["source"], a["category"]), ("kraken", "provider_down"))
        self.assertIn("HTTP 503", a["what"])
        self.assertIn("5xx", a["cause"])
        # only the automatic fallbacks of the candles route (crypto.refresh), per route, never the transitive chain
        self.assertIn("contorno automático: candles USD/EUR/GBP/USDC: Binance;", a["fallback"])
        self.assertIn("candles USDT/CAD/JPY/CHF/AUD: Coinbase Exchange", a["fallback"])
        self.assertNotIn("Coinbase Exchange → Binance", a["fallback"], "Kraken has no 'Coinbase then Binance' fallback")
        self.assertNotIn("alternativas manuais", a["fallback"])
        for part in (r["detail"], a["cause"], a["fallback"], "docs/sources.md"):
            self.assertIn(part, a["text"])

    def test_source_without_fallback_says_so(self):
        checks = [("bcb_sgs", "BCB SGS", None, _raise(AssertionError("Selic meta sem observações numéricas")))]
        (r,) = self.c.run(checks=checks)
        self.assertEqual(r["alert"]["category"], "shape")
        self.assertIn("sem contorno automático", r["alert"]["fallback"])
        self.assertIn("stale", r["alert"]["fallback"], "the BCB entry says a stale cache is served")

    def test_alternatives_are_listed_apart_from_automatic_fallbacks(self):
        (r,) = self.c.run(checks=[("brapi", "brapi (PETR4)", None, _raise(SourceError("brapi", "HTTP 503", 503)))])
        text = r["alert"]["fallback"]
        auto, _, manual = text.partition("alternativas manuais")
        self.assertIn("contorno automático: preços WTI/BRENT: FRED", auto)
        self.assertNotIn("COTAHIST", auto, "a manual alternative is not an automatic fallback")
        self.assertIn("B3 COTAHIST", manual)
        (r,) = self.c.run(checks=[("fred", "FRED", None, _raise(SourceError("FRED", "HTTP 503", 503)))])
        self.assertIn("sem contorno automático", r["alert"]["fallback"])
        self.assertNotIn("brapi", r["alert"]["fallback"].lower(), "brapi is not a fallback of FRED")

    def test_every_canary_check_has_an_alert_context(self):
        c = self.c
        for cid, label, needs, fn in c.CHECKS:
            with self.subTest(check=cid):
                a = c.alert(cid, label, "x", SourceError("S", "HTTP 500", 500))
                self.assertEqual(a["source"], si.CANARY_TO_ENTRY[cid])
                self.assertNotIn("sem entrada no inventário", a["fallback"])

    def test_ok_and_skip_have_no_alert(self):
        checks = [("a", "A", None, lambda: "fine"), ("fred", "FRED", "FRED_API_KEY", _raise(RuntimeError("never called")))]
        with mock.patch.dict(os.environ, {"FRED_API_KEY": "real-key-in-the-shell"}, clear=False):
            os.environ.pop("PERSONALBB_TEST_FRED_API_KEY", None)
            ok, skip = self.c.run(checks=checks)
        self.assertEqual((ok["status"], "alert" in ok), ("OK", False))
        self.assertEqual((skip["status"], "alert" in skip), ("SKIP", False), "a key only in the shell is not a test key")
        self.assertIn("PERSONALBB_TEST_FRED_API_KEY", skip["detail"])

    def test_only_filter_and_exit_summary_unchanged(self):
        checks = [("a", "A", None, lambda: "fine"), ("b", "B", None, _raise(KeyError("x")))]
        res = self.c.run(only={"b"}, checks=checks)
        self.assertEqual([r["id"] for r in res], ["b"])

    def test_secrets_are_redacted_from_detail_and_alert(self):
        secret = "s3cr3t-value-0123456789"
        checks = [("brapi", "brapi (PETR4)", None, _raise(SourceError("brapi", f"HTTP 401 token={secret}", 401)))]
        with mock.patch.object(diag, "secret_values", return_value=[secret]):
            (r,) = self.c.run(checks=checks)
        for text in (r["detail"], r["alert"]["text"]):
            self.assertNotIn(secret, text)

    def test_output_shapes(self):
        checks = [("kraken", "Kraken (BTC-USD)", None, _raise(SourceError("Kraken", "HTTP 503", 503))), ("a", "A", None, lambda: "fine")]
        res = self.c.run(checks=checks)
        table = self.c.table(res)
        self.assertTrue(table.splitlines()[0].startswith("fonte"))
        self.assertIn("ALERTA Kraken (BTC-USD): FALHOU", self.c.alerts_text(res))
        md = self.c.markdown(res)
        self.assertTrue(md.startswith("| fonte | status | ms | detalhe |"), "the table keeps its columns for the workflow's issue body")
        self.assertIn("## Alertas", md)
        self.assertIn("causa provável", md)
        self.assertNotIn("## Alertas", self.c.markdown([res[1]]), "no section without a failure")


class IsolationTest(unittest.TestCase):
    """CLAUDE.md rule 6: a real key must never reach a test run. canary.py copies nothing; the CI workflow exports the
    repository secrets as PERSONALBB_TEST_<NAME> itself."""

    def _isolate_with(self, extra: dict, drop: tuple = ()):
        c = _canary()
        names = ("PERSONALBB_PROFILE", "PERSONALBB_STATE_DIR", "PERSONALBB_DATA_DIR", "CI", "PERSONALBB_CANARY_KEYS",
                 "PERSONALBB_TEST_FRED_API_KEY", "PERSONALBB_TEST_SEC_USER_AGENT", "PERSONALBB_TEST_BRAPI_TOKEN",
                 "FRED_API_KEY", "SEC_USER_AGENT", "BRAPI_TOKEN")
        keep = {k: os.environ.get(k) for k in names}
        try:
            for k in drop:
                os.environ.pop(k, None)
            os.environ.update(extra)
            tmp = c._isolate()
            try:
                return dict(os.environ), os.environ["PERSONALBB_PROFILE"], os.environ["PERSONALBB_STATE_DIR"]
            finally:
                import shutil
                shutil.rmtree(tmp, ignore_errors=True)
        finally:
            for k, v in keep.items():  # _isolate rewrites the isolation variables: put the test run's own back
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_a_plain_key_never_reaches_a_run_whatever_ci_says(self):
        for ci in ("true", "false", "0", "1", ""):
            with self.subTest(CI=ci):
                env, profile, state = self._isolate_with(
                    {"FRED_API_KEY": "fred-real", "SEC_USER_AGENT": "Real Name r@example.com", "BRAPI_TOKEN": "brapi-real",
                     "CI": ci, "PERSONALBB_CANARY_KEYS": "1"},
                    drop=("PERSONALBB_TEST_FRED_API_KEY", "PERSONALBB_TEST_SEC_USER_AGENT", "PERSONALBB_TEST_BRAPI_TOKEN"))
                self.assertEqual(profile, "test")
                self.assertIn("pbb-canary-", state)
                for n in ("FRED_API_KEY", "SEC_USER_AGENT", "BRAPI_TOKEN"):
                    self.assertNotIn(f"PERSONALBB_TEST_{n}", env, f"{n} was copied into the test namespace")

    def test_an_existing_test_key_is_never_overwritten(self):
        env, _, _ = self._isolate_with({"PERSONALBB_TEST_FRED_API_KEY": "the-test-key", "FRED_API_KEY": "fred-real", "CI": "true"})
        self.assertEqual(env["PERSONALBB_TEST_FRED_API_KEY"], "the-test-key")

    def test_the_copy_switch_is_gone_from_the_code(self):
        src = CANARY_PATH.read_text("utf-8")
        self.assertNotIn("CANARY_KEYS", src)
        self.assertNotIn('os.environ.get("CI")', src)
        self.assertNotIn('os.environ[f"PERSONALBB_TEST_', src)

    def test_the_workflow_exports_the_test_names_and_no_plain_key(self):
        wf = CANARY_PATH.parents[1] / ".github" / "workflows" / "canary.yml"
        if not wf.is_file():
            self.skipTest("workflow not in this checkout")
        text = wf.read_text("utf-8")
        for name, secret in (("PERSONALBB_TEST_FRED_API_KEY", "FRED_API_KEY"), ("PERSONALBB_TEST_SEC_USER_AGENT", "SEC_USER_AGENT"),
                             ("PERSONALBB_TEST_BRAPI_TOKEN", "BRAPI_TOKEN")):
            self.assertIn(f"{name}: ${{{{ secrets.{secret} }}}}", text)
        for line in text.splitlines():
            if "secrets." in line and "github.token" not in line:
                self.assertIn("PERSONALBB_TEST_", line, f"a repository secret is exported under a plain name: {line.strip()}")
        self.assertNotIn("PERSONALBB_CANARY_KEYS", text)


if __name__ == "__main__":
    unittest.main()
