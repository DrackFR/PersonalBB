"""Account key vault: end-to-end encryption, lookup order, sync with a fake server, offline copy, migration (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import os
import unittest
from unittest import mock

from personalbb_worker import license, secrets, vault
from personalbb_worker.net import SourceError

KEY = "ABCD-EFGH-JKMN-PQRS-TVWXYZ01234"


class FakeServer:
    """pbb_vault_* RPCs over a dict, with the same check-tag rule as the SQL functions."""

    def __init__(self):
        self.check, self.items, self.down = None, {}, False

    def __call__(self, fn, **p):
        if self.down:
            raise SourceError("PersonalBB contas", "offline")
        if fn == "pbb_vault_get":
            return {"check": self.check, "items": [{"name": n, "blob": b} for n, b in sorted(self.items.items())]}
        if fn == "pbb_vault_put":
            if self.check is None:
                self.check = p["p_check"]
            elif self.check != p["p_check"]:
                raise ValueError("cofre cifrado com outra chave pessoal: redefina o cofre")
            for it in p["p_items"]:
                if it["blob"] is None:
                    self.items.pop(it["name"], None)
                else:
                    self.items[it["name"]] = it["blob"]
            return {"ok": True, "count": len(p["p_items"])}
        if fn == "pbb_vault_reset":
            self.check, self.items = None, {}
            return {"ok": True}
        if fn == "pbb_check":
            return {"username": p["p_username"], "display_name": None, "role": "user", "ok": True}
        if fn == "pbb_logout":
            return {"ok": True}
        raise AssertionError(fn)


class CryptoTest(unittest.TestCase):
    def test_roundtrip_tamper_and_name_binding(self):
        m = vault.derive(KEY, "maria")
        blob = vault.encrypt(m, "BRAPI_TOKEN", "segredo-123")
        self.assertNotIn("segredo", blob)
        self.assertEqual(vault.decrypt(m, "BRAPI_TOKEN", blob), "segredo-123")
        self.assertNotEqual(vault.encrypt(m, "BRAPI_TOKEN", "segredo-123"), blob)  # random nonce
        with self.assertRaises(ValueError):
            vault.decrypt(m, "TIINGO_API_KEY", blob)  # a blob moved to another name is refused
        raw = blob[:-4] + ("AAAA" if not blob.endswith("AAAA") else "BBBB")
        with self.assertRaises(ValueError):
            vault.decrypt(m, "BRAPI_TOKEN", raw)

    def test_key_depends_on_personal_key_and_user(self):
        a = vault.derive(KEY, "maria")
        self.assertEqual(a, vault.derive(KEY.lower().replace("-", " - "), "MARIA"))  # same normalisation as the server
        self.assertNotEqual(a, vault.derive(KEY, "joao"))
        self.assertNotEqual(vault.check_tag(a), vault.check_tag(vault.derive("ZZZZ" + KEY[4:], "maria")))


class VaultFlowTest(unittest.TestCase):
    def setUp(self):
        self.local, self.server = {}, FakeServer()
        self.patches = [
            mock.patch.dict(os.environ, {"PERSONALBB_VAULT": "1"}),
            mock.patch.object(secrets, "_cred_read", side_effect=lambda n: self.local.get(n)),
            mock.patch.object(secrets, "_cred_write", side_effect=lambda n, v: self.local.__setitem__(n, v)),
            mock.patch.object(secrets, "_cred_delete", side_effect=lambda n: self.local.pop(n, None)),
            mock.patch.object(secrets, "_user_env", return_value=None),
            mock.patch.object(license, "rpc", side_effect=self.server),
        ]
        for p in self.patches:
            p.start()
        os.environ.pop("BRAPI_TOKEN", None)
        self.local.update({license.USER_SECRET: "maria", license.TOKEN_SECRET: "tok"})
        vault.forget()

    def tearDown(self):
        vault.forget()
        for p in reversed(self.patches):
            p.stop()

    def test_signed_in_without_vault_key_keeps_local_keys(self):
        self.local["BRAPI_TOKEN"] = "local-brapi"
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("local-brapi", "credential"))
        self.assertFalse(vault.active())
        secrets.put("TIINGO_API_KEY", "t1")  # no vault key: saved on this computer
        self.assertEqual(self.local["TIINGO_API_KEY"], "t1")

    def test_migrate_then_account_wins_and_saves_go_to_the_vault(self):
        self.local.update({"BRAPI_TOKEN": "brapi-1", "FRED_API_KEY": "fred-1"})
        vault.remember_key(KEY, "maria")
        self.assertTrue(vault.active())
        out = vault.h_migrate({"delete_local": True})
        self.assertEqual(out["sent"], 2)
        self.assertEqual(sorted(out["deleted_local"]), ["BRAPI_TOKEN", "FRED_API_KEY"])
        self.assertNotIn("BRAPI_TOKEN", self.local)
        self.assertTrue(all("brapi-1" not in b for b in self.server.items.values()))  # server sees ciphertext only
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("brapi-1", "account"))
        secrets.put("BRAPI_TOKEN", "brapi-2")  # SOURCES save while the vault is active
        self.assertNotIn("BRAPI_TOKEN", self.local)
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "brapi-2")
        secrets.put("FRED_API_KEY", "")  # empty = delete from the account
        self.assertNotIn("FRED_API_KEY", self.server.items)

    def test_another_computer_reads_the_same_keys(self):
        vault.remember_key(KEY, "maria")
        vault.put_many({"TIINGO_API_KEY": "tiingo-9"})
        blobs = dict(self.server.items)
        vault.forget()  # "Mac": nothing local, signs in with the same personal key
        self.local.update({license.USER_SECRET: "maria", license.TOKEN_SECRET: "tok2"})
        vault.remember_key(KEY, "maria")
        self.assertEqual(self.server.items, blobs)
        self.assertEqual(secrets.lookup("TIINGO_API_KEY"), ("tiingo-9", "account"))

    def test_new_personal_key_means_mismatch_until_reset(self):
        vault.remember_key(KEY, "maria")
        vault.put_many({"BRAPI_TOKEN": "b"})
        vault.remember_key("ZZZZ" + KEY[4:], "maria")  # admin issued a new key; user signed in with it
        vault.load(force=True)
        self.assertTrue(vault.h_status({})["mismatch"])
        self.assertIsNone(vault.peek("BRAPI_TOKEN"))
        with self.assertRaises(ValueError):
            vault.put_many({"BRAPI_TOKEN": "c"})
        vault.reset()
        vault.put_many({"BRAPI_TOKEN": "c"})
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "c")

    def test_offline_uses_the_last_downloaded_copy(self):
        vault.remember_key(KEY, "maria")
        vault.put_many({"BRAPI_TOKEN": "b"})
        self.server.down = True
        vault.load(force=True)
        self.assertEqual(vault.peek("BRAPI_TOKEN"), "b")
        self.assertIn("indisponível", vault.h_status({})["error"])

    def test_logout_forgets_the_vault_key(self):
        vault.remember_key(KEY, "maria")
        vault.put_many({"BRAPI_TOKEN": "b"})
        license.h_logout({})
        self.assertNotIn(vault.KEY_SECRET, self.local)
        self.assertIsNone(vault.peek("BRAPI_TOKEN"))

    def test_session_names_never_go_to_the_vault(self):
        vault.remember_key(KEY, "maria")
        with self.assertRaises(ValueError):
            vault.put_many({license.TOKEN_SECRET: "x"})
        secrets.put(license.USER_SECRET, "maria")  # session writes stay local even with the vault active
        self.assertEqual(self.local[license.USER_SECRET], "maria")

    def test_disabled_vault_is_inert(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_VAULT": "0"}):
            vault.remember_key(KEY, "maria")
            self.assertNotIn(vault.KEY_SECRET, self.local)
            self.assertIsNone(vault.peek("BRAPI_TOKEN"))


if __name__ == "__main__":
    unittest.main()
