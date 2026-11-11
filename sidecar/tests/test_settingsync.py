"""Account settings sync (settingsync.py) against the fake accounts server: end-to-end encryption bound to the item
name and separate from the vault, pull/push round trip between two computers, tombstones, limits, unreadable items
after a password reset, and the "off" answers (vault disabled, signed out, locked)."""

import _isolation  # noqa: F401

import base64
import json
import os
import unittest
from unittest import mock

from personalbb_worker import license, secrets, settingsync, vault
from test_license import FAKE, Wire

KEY = "ABCD-EFGH-JKMN-PQRS-TVWXYZ01234"
MASTER = bytes(range(32))


class CryptoTest(unittest.TestCase):
    def test_roundtrip_keeps_value_and_time(self):
        for value in ('{"Main":{"panels":[1,2]}}', "", "ç ☃ " * 1000, None):
            blob = settingsync.seal(MASTER, "pbb.views", value, 1_700_000_000_123)
            self.assertEqual(settingsync.unseal(MASTER, "pbb.views", blob), (value, 1_700_000_000_123))

    def test_ciphertext_hides_the_value(self):
        blob = settingsync.seal(MASTER, "pbb.lists", '{"Bancos":["ITUB4"]}', 1)
        self.assertNotIn("ITUB4", blob)
        self.assertNotIn(b"ITUB4", base64.urlsafe_b64decode(blob.partition(".")[2]))

    def test_bound_to_name_key_and_not_a_vault_item(self):
        blob = settingsync.seal(MASTER, "pbb.views", "x", 1)
        with self.assertRaises(ValueError):
            settingsync.unseal(MASTER, "pbb.lists", blob)
        with self.assertRaises(ValueError):
            settingsync.unseal(bytes(32), "pbb.views", blob)
        with self.assertRaises(ValueError):
            vault.decrypt(MASTER, "pbb.views", blob)
        with self.assertRaises(ValueError):  # and a vault item never opens as a setting
            settingsync.unseal(MASTER, "BRAPI_TOKEN", vault.encrypt(MASTER, "BRAPI_TOKEN", "segredo"))

    def test_lone_surrogate_and_non_ascii_survive(self):
        for value in ("a\ud800b", "ação ✓ 日本", "\U0001f600"):  # second review K13: seal used to raise on the first
            self.assertEqual(settingsync.unseal(MASTER, "pbb.views", settingsync.seal(MASTER, "pbb.views", value, 5)),
                             (value, 5))

    def test_large_json_is_compressed(self):
        views = json.dumps({f"View {i}": {"panels": [{"cmd": "PETR4 GP", "w": 0.5}] * 20} for i in range(500)})
        self.assertGreater(len(views), settingsync.MAX_BLOB)
        self.assertLess(len(settingsync.seal(MASTER, "pbb.views", views, 1)), settingsync.MAX_BLOB)


class OffTest(unittest.TestCase):
    def test_vault_disabled_answers_off_without_network(self):
        with mock.patch.object(license, "rpc", side_effect=AssertionError("no network")):
            self.assertEqual(settingsync.h_get({}), {"enabled": False, "reason": "disabled", "items": [], "unreadable": []})
            out = settingsync.h_post({"items": [{"name": "pbb.views", "value": "{}", "at": 1}]})
        self.assertEqual((out["enabled"], out["reason"], out["ok"]), (False, "disabled", False))


class SyncFlowTest(unittest.TestCase):
    """Two computers of the same account, each with its own secure store, against one fake server."""

    def setUp(self):
        self.local = {}
        self.fake = FAKE.FakeAuth()
        self.fake._new_user("maria", "Maria", "user", KEY, "key")
        self.wire = Wire(self.fake)
        self.patches = [
            # these simulate the installed app (real "PersonalBB/" target, account vault): not an isolated profile
            mock.patch.dict(os.environ, {"PERSONALBB_VAULT": "1", "PERSONALBB_PROFILE": ""}),
            mock.patch.object(secrets, "_cred_read", side_effect=lambda n: self.local.get(n)),
            mock.patch.object(secrets, "_cred_write", side_effect=lambda n, v: self.local.__setitem__(n, v)),
            mock.patch.object(secrets, "_cred_delete", side_effect=lambda n: self.local.pop(n, None)),
            mock.patch.object(secrets, "_user_env", return_value=None),
            mock.patch.object(license, "request_json", side_effect=self.wire),
        ]
        for p in self.patches:
            p.start()
        license._signed_out()
        vault.forget()

    def tearDown(self):
        vault.forget()
        for p in reversed(self.patches):
            p.stop()

    def sign_in(self, password=KEY):
        out = license.h_login({"username": "maria", "password": password})
        self.assertTrue(out["ok"], out)

    def rows(self) -> dict:
        return self.fake.settings.get("maria", {})

    def push(self, *items):
        return settingsync.h_post({"items": [{"name": n, "value": v, "at": at} for n, v, at in items]})

    def test_signed_out_and_locked_are_off(self):
        self.assertEqual(settingsync.h_get({})["reason"], "signed_out")
        self.sign_in()
        vault.forget()  # signed in, but this computer no longer holds the vault key
        self.assertEqual(settingsync.h_get({})["reason"], "locked")
        self.assertEqual(self.push(("pbb.views", "{}", 1))["reason"], "locked")
        self.assertEqual(self.rows(), {})

    def test_push_then_pull_on_another_computer(self):
        self.sign_in()
        self.assertEqual(self.push(("pbb.views", '{"Main":1}', 10), ("pbb.settings", '{"lang":"en"}', 20)),
                         {"enabled": True, "ok": True, "count": 2})
        self.assertNotIn("Main", json.dumps(self.rows()))
        _, args = self.wire.calls[-1]
        self.assertEqual(args["p_username"], "maria")
        self.assertEqual(args["p_device"], license.device_hash())

        self.local.clear()  # the other computer: its own store, signs in with the same account
        license._signed_out()
        self.sign_in()
        out = settingsync.h_get({})
        self.assertTrue(out["enabled"])
        got = {it["name"]: (it["value"], it["at"]) for it in out["items"]}
        self.assertEqual(got, {"pbb.views": ('{"Main":1}', 10), "pbb.settings": ('{"lang":"en"}', 20)})
        self.assertTrue(all(isinstance(it["updated_at"], int) for it in out["items"]))
        self.assertEqual(out["unreadable"], [])

    def test_null_value_is_a_tombstone_that_reaches_the_other_computer(self):
        self.sign_in()
        self.push(("pbb.lists", '{"A":[]}', 1))
        self.push(("pbb.lists", None, 2))
        self.assertIn("pbb.lists", self.rows())
        self.assertEqual(settingsync.h_get({})["items"][0]["value"], None)

    def test_items_are_validated_before_anything_is_sent(self):
        self.sign_in()
        sent = len(self.wire.calls)
        bad = [[{"name": "PBB.Views", "value": "{}", "at": 1}], [{"name": "pbb.views", "value": 3, "at": 1}],
               [{"name": "pbb.views", "value": "{}", "at": "agora"}], [{"name": "pbb.views", "value": "{}"}],
               [{"name": "pbb.views", "value": "{}", "at": True}],
               [{"name": "pbb.a", "value": "1", "at": 1}, {"name": "pbb.a", "value": "2", "at": 1}],
               [{"name": "pbb.big", "value": os.urandom(200_000).hex(), "at": 1}], "pbb.views",
               [{"name": f"pbb.k{i}", "value": "", "at": 1} for i in range(settingsync.MAX_ITEMS + 1)]]
        for items in bad:
            with self.subTest(items=str(items)[:60]), self.assertRaises(ValueError):
                settingsync.h_post({"items": items})
        self.assertEqual(len(self.wire.calls), sent)

    def test_more_than_one_batch_goes_in_several_calls(self):
        self.sign_in()
        n = settingsync.PUT_BATCH + 6
        self.assertEqual(self.push(*[(f"pbb.k{i:03d}", str(i), i) for i in range(n)])["count"], n)
        puts = [a for fn, a in self.wire.calls if fn == "pbb_settings_put"]
        self.assertEqual([len(a["p_items"]) for a in puts], [settingsync.PUT_BATCH, 6])
        self.assertEqual(len(settingsync.h_get({})["items"]), n)

    def test_items_from_another_vault_key_are_reported_unreadable(self):
        self.sign_in()
        self.push(("pbb.views", "{}", 1))
        self.fake.settings["maria"]["pbb.lists"] = {"blob": settingsync.seal(bytes(32), "pbb.lists", "{}", 1),
                                                    "updated_at": self.fake.clock(), "updated_device": "x"}
        out = settingsync.h_get({})
        self.assertEqual([it["name"] for it in out["items"]], ["pbb.views"])
        self.assertEqual(out["unreadable"], ["pbb.lists"])

    def test_invalid_session_is_an_error_without_the_token(self):
        self.sign_in()
        token = license._session()[1]
        secrets.put(license.TOKEN_SECRET, "x" * 64)
        with self.assertRaises(ValueError) as cm:
            settingsync.h_get({})
        self.assertNotIn(token, str(cm.exception))
        self.assertNotIn("x" * 64, str(cm.exception))


if __name__ == "__main__":
    unittest.main()
