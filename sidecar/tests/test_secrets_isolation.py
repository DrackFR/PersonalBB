import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import os
import unittest
from unittest import mock

from personalbb_worker import connectors, secrets


class FakeStore:
    """Credential store keyed by full target name, so the prefix in use is visible."""

    def __init__(self, data=None):
        self.data = dict(data or {})
        self.reads = []

    def read(self, name):
        t = secrets._target(name)
        self.reads.append(t)
        return self.data.get(t)


class SecretsIsolationTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore({"PersonalBB/BRAPI_TOKEN": "REAL", "PersonalBB-Dev/BRAPI_TOKEN": "TEST"})
        for p in (mock.patch.object(secrets, "_cred_read", side_effect=self.store.read),
                  mock.patch.object(secrets, "_user_env", return_value="REAL-HKCU")):
            p.start()
            self.addCleanup(p.stop)

    def env(self, **kw):
        p = mock.patch.dict(os.environ, kw)
        p.start()
        self.addCleanup(p.stop)

    def test_profile_test_is_isolated_and_reads_only_the_dev_target(self):
        self.assertTrue(secrets.isolated())
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("TEST", "credential"))
        self.assertEqual(set(self.store.reads), {"PersonalBB-Dev/BRAPI_TOKEN"})

    def test_real_credential_is_never_returned(self):
        del self.store.data["PersonalBB-Dev/BRAPI_TOKEN"]
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("", None))
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "")

    def test_plain_env_and_user_env_are_ignored_only_prefixed_env_counts(self):
        del self.store.data["PersonalBB-Dev/BRAPI_TOKEN"]
        self.env(BRAPI_TOKEN="REAL-ENV")
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("", None))
        self.env(PERSONALBB_TEST_BRAPI_TOKEN="DEVENV")
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("DEVENV", "env"))

    def test_vault_is_not_consulted(self):
        with mock.patch.object(secrets, "_vault_value", return_value="ACCOUNT") as v:
            self.assertEqual(secrets.lookup("BRAPI_TOKEN")[1], "credential")
            v.assert_not_called()

    def test_empty_profile_keeps_the_installed_app_behaviour(self):
        self.env(PERSONALBB_PROFILE="")
        self.assertFalse(secrets.isolated())
        self.assertEqual(secrets._target("X"), "PersonalBB/X")
        with mock.patch.object(secrets, "_vault_value", return_value=None):
            self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("REAL", "credential"))
            del self.store.data["PersonalBB/BRAPI_TOKEN"]
            self.env(BRAPI_TOKEN="ENV")
            self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("ENV", "env"))
        self.assertEqual(secrets.no_key_text("X"), "sem chave")

    def test_dev_profile_is_isolated_too(self):
        self.env(PERSONALBB_PROFILE="dev")
        self.assertEqual(secrets._target("X"), "PersonalBB-Dev/X")

    def test_put_never_goes_to_the_vault_or_the_real_target(self):
        written = []
        with mock.patch.object(secrets, "_cred_write", side_effect=lambda n, v: written.append((secrets._target(n), v))), \
                mock.patch("personalbb_worker.vault.active", return_value=True), \
                mock.patch("personalbb_worker.vault.put_many") as pm:
            secrets.put("BRAPI_TOKEN", "abc")
        pm.assert_not_called()
        self.assertEqual(written, [("PersonalBB-Dev/BRAPI_TOKEN", "abc")])

    def test_missing_key_message_says_test_key(self):
        msg = secrets.no_key_text("FRED_API_KEY")
        self.assertIn("sem chave de teste", msg)
        self.assertIn("PersonalBB-Dev/", msg)
        self.assertIn("PERSONALBB_TEST_FRED_API_KEY", msg)

    def test_live_check_reports_no_test_key_instead_of_using_the_real_one(self):
        del self.store.data["PersonalBB-Dev/BRAPI_TOKEN"]
        with mock.patch.object(secrets, "_vault_value", return_value=None):
            r = connectors.test("fred")
        self.assertFalse(r["ok"])
        self.assertIn("sem chave de teste", r["message"])


if __name__ == "__main__":
    unittest.main()
