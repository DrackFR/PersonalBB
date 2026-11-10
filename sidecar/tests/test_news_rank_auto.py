"""G2 smoke finding D1: under the test profile the news feed's automatic AI ranking (no click) must never spend on a
model, even when a test key exists; PERSONALBB_TEST_AI=1 opts in. Requests without `auto` are unchanged."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import os
import unittest
from unittest import mock

from personalbb_worker import ai  # noqa: I001 — ai first: it imports aidocs and registers its routes
from personalbb_worker import aidocs

ITEMS = [{"id": "n1", "title": "Petrobras anuncia dividendos", "source": "x"}]


class AutoRankInTestProfile(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"PERSONALBB_PROFILE": "test"})
        self.env.start()
        os.environ.pop("PERSONALBB_TEST_AI", None)

    def tearDown(self):
        self.env.stop()

    def test_auto_request_never_calls_the_model(self):
        with mock.patch.object(ai, "_key", return_value="sk-test") as key, mock.patch.object(ai, "call") as call:
            out = aidocs.news_rank({"lang": "pt", "auto": True, "items": ITEMS})
        self.assertEqual(out["disabled"], aidocs.AUTO_AI_OFF)
        self.assertEqual(out["pending"], 1)
        key.assert_not_called()
        call.assert_not_called()

    def test_opt_in_and_manual_requests_reach_the_key_check(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave de teste")):
            with mock.patch.dict(os.environ, {"PERSONALBB_TEST_AI": "1"}):
                opted = aidocs.news_rank({"lang": "pt", "auto": True, "items": ITEMS})
            manual = aidocs.news_rank({"lang": "pt", "items": ITEMS})
        self.assertEqual(opted["disabled"], "sem chave de teste")
        self.assertEqual(manual["disabled"], "sem chave de teste")

    def test_dev_profile_is_unchanged(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_PROFILE": "dev"}), \
                mock.patch.object(ai, "_key", side_effect=ValueError("sem chave de teste")):
            out = aidocs.news_rank({"lang": "pt", "auto": True, "items": ITEMS})
        self.assertEqual(out["disabled"], "sem chave de teste")


if __name__ == "__main__":
    unittest.main()
