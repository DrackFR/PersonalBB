"""Account key vault: known-answer vectors and tamper resistance of the crypto, lookup order, sync with the fake
accounts server, offline copy, migration and the re-encryption that travels with a password change (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import base64
import copy
import hashlib
import hmac
import os
import unittest
from unittest import mock

from personalbb_worker import license, secrets, settingsync, vault
from test_license import FAKE, Wire

KEY = "ABCD-EFGH-JKMN-PQRS-TVWXYZ01234"
PASSWORD = "Senha Forte ç 2026"
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}

# Pinned from the pre-v2 code: every existing vault depends on these exact bytes.
V1_MASTER = "10bf4f733b52e8cc9cf905e6e22b3a8da5da902d58d2f31d01dde9724e2993a7"
V1_CHECK = "XdK9UBnlReWEgFkRyeNPzAsk_E3i2ZY4"
V1_BLOB = "v1.AAECAwQFBgcICQoLDA0OD0uy6wja-G7UOFR_gCsZRm7HHgbhUStsab_5zbjL5_shyUJ_NEYKzcLett9Eu_Y="
V1_PLAIN = "segredo-123 ç"
V2_MASTER = "cd2bff7d5fc4bcb764f516c881a4ec9cbe9fcf364f89376ec9a85098dba14089"


class KnownAnswerTest(unittest.TestCase):
    def test_personal_key_derivation_is_unchanged(self):
        m = vault.derive(KEY, "Maria")
        self.assertEqual(m.hex(), V1_MASTER)
        self.assertEqual(m, hashlib.scrypt(KEY.encode(), salt=b"personalbb-vault|maria", **SCRYPT))
        self.assertEqual(m, vault.derive(KEY.lower().replace("-", " - "), " MARIA "))  # pbb.norm_key, trimmed user
        self.assertEqual(vault.master_for(KEY, "maria", "key"), m)
        self.assertEqual(vault.check_tag(m), V1_CHECK)

    def test_existing_ciphertext_still_opens_and_encrypts_identically(self):
        m = bytes.fromhex(V1_MASTER)
        self.assertEqual(vault.decrypt(m, "BRAPI_TOKEN", V1_BLOB), V1_PLAIN)
        with mock.patch.object(vault.os, "urandom", return_value=bytes(range(16))):
            self.assertEqual(vault.encrypt(m, "BRAPI_TOKEN", V1_PLAIN), V1_BLOB)

    def test_password_derivation(self):
        m = vault.derive_password(PASSWORD, " Maria")
        self.assertEqual(m, hashlib.scrypt(PASSWORD.encode("utf-8"), salt=b"personalbb-vault-v2|maria", **SCRYPT))
        self.assertEqual(m.hex(), V2_MASTER)
        self.assertEqual(vault.master_for(PASSWORD, "maria", "password"), m)
        self.assertNotEqual(m, vault.derive(PASSWORD, "maria"))
        for other in (PASSWORD.upper(), PASSWORD.replace(" ", ""), " " + PASSWORD):
            self.assertNotEqual(vault.derive_password(other, "maria"), m)  # exact: no normalisation
        self.assertNotEqual(vault.derive_password(PASSWORD, "joao"), m)


class TamperTest(unittest.TestCase):
    def setUp(self):
        self.m = bytes.fromhex(V1_MASTER)
        self.raw = base64.urlsafe_b64decode(V1_BLOB[3:])

    def blob(self, raw: bytes, ver: str = "v1") -> str:
        return ver + "." + base64.urlsafe_b64encode(raw).decode()

    def refused(self, blob: str, name: str = "BRAPI_TOKEN", master: bytes | None = None):
        with self.assertRaises(ValueError):
            vault.decrypt(master or self.m, name, blob)

    def test_every_flipped_byte_is_refused(self):
        for i in range(len(self.raw)):  # nonce (0-15), ciphertext, tag (last 32)
            bad = bytearray(self.raw)
            bad[i] ^= 0x01
            self.refused(self.blob(bytes(bad)))

    def test_truncated_extended_or_malformed_blobs(self):
        self.refused(self.blob(self.raw[:-1]))
        self.refused(self.blob(self.raw + b"\x00"))
        self.refused(self.blob(self.raw[:47]))
        self.refused(self.blob(self.raw, ver="v2"))
        self.refused(V1_BLOB[3:])
        self.refused("")
        self.refused("v1.***not-base64***")

    def test_bound_to_name_and_key(self):
        self.refused(V1_BLOB, name="TIINGO_API_KEY")  # a blob moved to another name
        self.refused(V1_BLOB, master=vault.derive_password(KEY, "maria"))

    def test_roundtrip_with_random_nonce(self):
        a, b = vault.encrypt(self.m, "BRAPI_TOKEN", "x" * 300), vault.encrypt(self.m, "BRAPI_TOKEN", "x" * 300)
        self.assertNotEqual(a, b)
        self.assertNotIn("xxxx", a)
        self.assertEqual(vault.decrypt(self.m, "BRAPI_TOKEN", b), "x" * 300)


class NameBindingTest(unittest.TestCase):
    """docs/vault-crypto-review.md F2: the v1 tag input VERSION|name|nonce+ct has no length prefix, so a name with a
    "|" of its own could take over the first bytes of the nonce. The name check in vault._tag closes it."""

    def setUp(self):
        self.m = bytes.fromhex(V1_MASTER)

    def test_spliced_name_verifies_in_the_raw_construction_but_is_refused(self):
        with mock.patch.object(vault.os, "urandom", return_value=b"X|" + bytes(range(14))):
            blob = vault.encrypt(self.m, "AB", "segredo-de-teste-bem-comprido")
        raw = base64.urlsafe_b64decode(blob[3:])
        nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
        moved = (nonce + ct)[2:]  # what is left after the name swallowed "X|"
        forged = "v1." + base64.urlsafe_b64encode(moved + tag).decode()
        mac_key = hmac.new(self.m, b"mac", hashlib.sha256).digest()
        spliced = hmac.new(mac_key, b"v1|AB|X|" + moved, hashlib.sha256).digest()
        self.assertEqual(spliced, tag)  # the weakness itself: same tag for another (name, nonce, ciphertext)
        with self.assertRaisesRegex(ValueError, "nome inválido"):
            vault.decrypt(self.m, "AB|X", forged)

    def test_names_that_may_be_bound(self):
        for good in ("BRAPI_TOKEN", "AB", "settings|pbb.views", "settings|a-b_c.d"):
            self.assertEqual(vault.decrypt(self.m, good, vault.encrypt(self.m, good, "v")), "v")
        for bad in ("", "A", "A|B", "settings|a|b", "other|pbb.views", "settings|", "A B", "Á_KEY", "A" * 65, "AB\n",
                    None, 7):
            with self.assertRaises(ValueError, msg=repr(bad)):
                vault.encrypt(self.m, bad, "v")
            with self.assertRaises(ValueError, msg=repr(bad)):
                vault.decrypt(self.m, bad, V1_BLOB)

    def test_blob_of_the_wrong_type_is_a_value_error(self):
        for bad in (None, 7, b"v1.AAAA", ["v1.AAAA"], {"blob": 1}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                vault.decrypt(self.m, "BRAPI_TOKEN", bad)


class UntrustedAnswerTest(unittest.TestCase):
    """vault._apply takes whatever the accounts server (or the offline copy) answered without raising."""

    def setUp(self):
        self.m = bytes.fromhex(V1_MASTER)
        self.good = {"name": "BRAPI_TOKEN", "blob": V1_BLOB}

    def tearDown(self):
        with vault._lock:
            vault._state.update(values={}, names=[], loaded_at=0.0, check=None, error=None, mismatch=False)

    def test_malformed_answers_never_raise(self):
        for payload in (None, [], "x", 7, {"items": None}, {"items": "x"}, {"items": {"name": "A"}}, {"check": 7},
                        {"check": V1_CHECK, "items": [None, 7, "x", [], {}, {"name": 7, "blob": "v1.AA"},
                                                      {"name": None}, {"blob": V1_BLOB}]}):
            vault._apply(self.m, payload, None)
            self.assertEqual(vault._state["values"], {}, payload)
            self.assertEqual(vault._state["names"], [], payload)
            self.assertFalse(vault._state["mismatch"], payload)

    def test_junk_items_are_skipped_and_the_real_ones_still_open(self):
        junk = [{"name": "BRAPI_TOKEN|X", "blob": V1_BLOB}, {"name": "settings|pbb.views", "blob": V1_BLOB},
                {"name": "VAULT_KEY", "blob": V1_BLOB}, {"name": "SESSION_TOKEN", "blob": V1_BLOB},
                {"name": "lower_case", "blob": V1_BLOB}, 7, None]
        vault._apply(self.m, {"check": V1_CHECK, "items": junk + [self.good]}, None)
        self.assertEqual(vault._state["values"], {"BRAPI_TOKEN": V1_PLAIN})
        self.assertEqual(vault._state["names"], ["BRAPI_TOKEN"])
        self.assertFalse(vault._state["mismatch"])

    def test_bad_item_under_the_right_key_is_named_and_the_rest_keeps_working(self):
        """Second review K3: one damaged or future-format item must not put the whole vault in the "reset" state."""
        other = vault.encrypt(self.m, "FRED_API_KEY", "f")
        for blob in (None, 7, ["v1.AA"], "v1.AAAA", "", "v2." + V1_BLOB[3:], V1_BLOB[:-6] + "AAAAAA"):
            vault._apply(self.m, {"check": V1_CHECK, "items": [{"name": "BRAPI_TOKEN", "blob": blob},
                                                               {"name": "FRED_API_KEY", "blob": other}]}, None)
            self.assertFalse(vault._state["mismatch"], repr(blob))
            self.assertEqual(vault._state["unreadable"], ["BRAPI_TOKEN"], repr(blob))
            self.assertEqual(vault._state["values"], {"FRED_API_KEY": "f"})
            self.assertEqual(vault._state["names"], ["BRAPI_TOKEN", "FRED_API_KEY"])

    def test_without_a_check_tag_a_failing_item_is_a_mismatch_and_nothing_is_served(self):
        other = vault.encrypt(self.m, "FRED_API_KEY", "f")
        vault._apply(self.m, {"items": [{"name": "BRAPI_TOKEN", "blob": "v1.AAAA"},
                                        {"name": "FRED_API_KEY", "blob": other}]}, None)
        self.assertTrue(vault._state["mismatch"])
        self.assertEqual((vault._state["values"], vault._state["unreadable"]), ({}, []))

    def test_check_that_is_not_encodable_text_does_not_raise(self):
        vault._apply(self.m, {"check": "\ud800", "items": [self.good]}, None)  # second review K9
        self.assertTrue(vault._state["mismatch"])

    def test_answer_from_before_a_sign_out_is_dropped(self):
        """Second review K8: a download that started before forget()/store_master() must not repopulate the state."""
        epoch = vault._state["epoch"]
        with vault._lock:
            vault._state["epoch"] += 1  # what forget() and store_master() do
        vault._apply(self.m, {"check": V1_CHECK, "items": [self.good]}, None, epoch)
        self.assertEqual(vault._state["values"], {})
        vault._apply(self.m, {"check": V1_CHECK, "items": [self.good]}, None, vault._state["epoch"])
        self.assertEqual(vault._state["values"], {"BRAPI_TOKEN": V1_PLAIN})

    def test_wrong_check_opens_nothing_even_with_a_valid_item(self):
        vault._apply(self.m, {"check": "x" * 32, "items": [self.good]}, None)
        self.assertTrue(vault._state["mismatch"])
        self.assertEqual(vault._state["values"], {})

    def test_reencrypt_skips_rows_that_are_not_rows(self):
        new = vault.derive_password(PASSWORD, "maria")
        moved, lost = vault._reencrypt(self.m, new, [None, 7, self.good, {"name": 7, "blob": V1_BLOB},
                                                    {"name": "A|B", "blob": V1_BLOB}], vault.decrypt, vault.encrypt)
        self.assertEqual([m["name"] for m in moved], ["BRAPI_TOKEN"])
        self.assertEqual(vault.decrypt(new, "BRAPI_TOKEN", moved[0]["blob"]), V1_PLAIN)
        self.assertEqual(lost, ["", "A|B"])


class ConstructionTest(unittest.TestCase):
    """Properties the review relies on, checked against a second implementation written here from the description
    in vault.py's docstring (HMAC-SHA256 in counter mode, encrypt-then-MAC), not by calling vault's helpers."""

    def setUp(self):
        self.m = bytes.fromhex(V1_MASTER)

    @staticmethod
    def reference(master: bytes, name: str, blob: str) -> str:
        raw = base64.urlsafe_b64decode(blob.split(".", 1)[1])
        nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
        k_enc = hmac.new(master, b"enc", hashlib.sha256).digest()
        k_mac = hmac.new(master, b"mac", hashlib.sha256).digest()
        assert hmac.new(k_mac, b"v1|" + name.encode() + b"|" + nonce + ct, hashlib.sha256).digest() == tag
        blocks = b"".join(hmac.new(k_enc, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
                          for i in range(len(ct) // 32 + 1))
        return bytes(c ^ k for c, k in zip(ct, blocks)).decode()

    def test_second_implementation_opens_what_vault_writes(self):
        for n in (0, 1, 31, 32, 33, 64, 65, 1000):
            value = "ç" * (n // 2) + "k" * (n % 2)  # n bytes of UTF-8
            blob = vault.encrypt(self.m, "TIINGO_API_KEY", value)
            self.assertEqual(self.reference(self.m, "TIINGO_API_KEY", blob), value)
            self.assertEqual(vault.decrypt(self.m, "TIINGO_API_KEY", blob), value)
            self.assertEqual(len(base64.urlsafe_b64decode(blob[3:])), 16 + n + 32)

    def test_keystream_blocks_are_distinct_and_nonce_bound(self):
        k = vault._sub(self.m, "enc")
        a = vault._stream(k, b"\x00" * 16, 32 * 64)
        blocks = {a[i:i + 32] for i in range(0, len(a), 32)}
        self.assertEqual(len(blocks), 64)
        self.assertEqual(vault._stream(k, b"\x00" * 16, 70), a[:70])  # a shorter request is a prefix
        b = vault._stream(k, b"\x00" * 15 + b"\x01", 32 * 64)
        self.assertFalse(blocks & {b[i:i + 32] for i in range(0, len(b), 32)})

    def test_subkeys_are_separate(self):
        keys = [vault._sub(self.m, "enc"), vault._sub(self.m, "mac"), vault._sub(self.m, "check"),
                settingsync._key(self.m), self.m]
        keys += [vault._sub(settingsync._key(self.m), "enc"), vault._sub(settingsync._key(self.m), "mac")]
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(base64.urlsafe_b64decode(vault.check_tag(self.m)), vault._sub(self.m, "check")[:24])

    def test_scrypt_is_the_rfc_7914_function(self):
        # RFC 7914 section 12, second vector: guards against a hashlib build that is not scrypt as specified.
        out = hashlib.scrypt(b"password", salt=b"NaCl", n=1024, r=8, p=16, dklen=64)
        self.assertEqual(out.hex()[:64], "fdbabe1c9d3472007856e7190d01e9fe7c6ad7cbc8237830e77376634b373162")


class VaultFlowTest(unittest.TestCase):
    """The worker against the fake accounts server, with this computer's secure store as a dict."""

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
        os.environ.pop("BRAPI_TOKEN", None)
        license._signed_out()
        vault.forget()
        self.sign_in()

    def tearDown(self):
        vault.forget()
        for p in reversed(self.patches):
            p.stop()

    def sign_in(self, password=KEY, username="maria"):
        out = license.h_login({"username": username, "password": password})
        self.assertTrue(out["ok"], out)

    def temporary_password(self, username: str) -> str:
        """What USERS → Senha temporária does, from an administrator on another computer."""
        self.fake._new_user("chefe", "Chefe", "admin", "CHEFE-KEY-0000", "key")
        admin = {"p_admin": "chefe", "p_device": "e" * 64}
        admin["p_token"] = self.fake.call("pbb_login", {"p_username": "chefe", "p_password": "CHEFE-KEY-0000",
                                                        "p_device": "e" * 64})["token"]
        return self.fake.call("pbb_admin_reset_password", {**admin, "p_username": username})["temp_password"]

    def server_vault(self) -> dict:
        return self.fake.vaults.get("maria", {"check": None, "items": {}})

    def test_signed_in_without_vault_key_keeps_local_keys(self):
        self.local.pop(vault.KEY_SECRET)
        self.local["BRAPI_TOKEN"] = "local-brapi"
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("local-brapi", "credential"))
        self.assertFalse(vault.active())
        secrets.put("TIINGO_API_KEY", "t1")  # no vault key: saved on this computer
        self.assertEqual(self.local["TIINGO_API_KEY"], "t1")

    def test_migrate_then_account_wins_and_saves_go_to_the_vault(self):
        self.local.update({"BRAPI_TOKEN": "brapi-1", "FRED_API_KEY": "fred-1"})
        self.assertTrue(vault.active())
        out = vault.h_migrate({"delete_local": True})
        self.assertEqual(out["sent"], 2)
        self.assertEqual(sorted(out["deleted_local"]), ["BRAPI_TOKEN", "FRED_API_KEY"])
        self.assertNotIn("BRAPI_TOKEN", self.local)
        self.assertTrue(all("brapi-1" not in b for b in self.server_vault()["items"].values()))  # ciphertext only
        self.assertEqual(secrets.lookup("BRAPI_TOKEN"), ("brapi-1", "account"))
        secrets.put("BRAPI_TOKEN", "brapi-2")  # SOURCES save while the vault is active
        self.assertNotIn("BRAPI_TOKEN", self.local)
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "brapi-2")
        secrets.put("FRED_API_KEY", "")  # empty = delete from the account
        self.assertNotIn("FRED_API_KEY", self.server_vault()["items"])

    def test_another_computer_reads_the_same_keys(self):
        vault.put_many({"TIINGO_API_KEY": "tiingo-9"})
        blobs = dict(self.server_vault()["items"])
        license.h_logout({})  # "Mac": nothing local, signs in with the same personal key
        self.assertEqual(self.local, {})
        self.sign_in()
        self.assertEqual(self.server_vault()["items"], blobs)
        self.assertEqual(secrets.lookup("TIINGO_API_KEY"), ("tiingo-9", "account"))

    def test_password_account_uses_the_v2_key(self):
        self.fake._new_user("joao", "João", "user", PASSWORD, "password")
        license.h_logout({})
        self.sign_in(PASSWORD, "joao")
        self.assertEqual(base64.b64decode(self.local[vault.KEY_SECRET]), vault.derive_password(PASSWORD, "joao"))

    def test_unlock_with_password_or_old_key_and_refusal_shape(self):
        license.h_logout({})
        bad = vault.h_unlock({"username": "maria", "password": "wrong-password"})
        self.assertEqual((bad["ok"], bad["code"]), (False, "bad_credentials"))
        out = vault.h_unlock({"username": "maria", "key": KEY})
        self.assertTrue(out["vault"]["unlocked"])

    def test_change_password_reencrypts_the_vault_in_one_call(self):
        vault.put_many({"BRAPI_TOKEN": "brapi-1", "FRED_API_KEY": "fred-1"})
        new = "Nova senha forte 2026"
        out = license.h_password({"current": KEY, "new": new})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["vault"], {"items": 2, "unreadable": False, "lost": [], "settings": 0, "settings_lost": []})
        changes = [fn for fn in self.wire.names() if fn in ("pbb_vault_put", "pbb_vault_reset", "pbb_change_password")]
        self.assertEqual(changes[-1], "pbb_change_password")
        self.assertEqual(changes.count("pbb_change_password"), 1)
        self.assertEqual(self.wire.names().count("pbb_vault_put"), 1)  # only the first put; the re-key went inline
        master = vault.derive_password(new, "maria")
        stored = self.server_vault()
        self.assertEqual(stored["check"], vault.check_tag(master))
        self.assertEqual(vault.decrypt(master, "BRAPI_TOKEN", stored["items"]["BRAPI_TOKEN"]), "brapi-1")
        self.assertTrue(all("brapi-1" not in b and "fred-1" not in b for b in stored["items"].values()))
        self.assertEqual(base64.b64decode(self.local[vault.KEY_SECRET]), master)
        self.assertEqual(secrets.lookup("FRED_API_KEY"), ("fred-1", "account"))
        license.h_logout({})  # another computer, new password
        self.sign_in(new)
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "brapi-1")

    def test_change_password_carries_the_synced_settings(self):
        vault.put_many({"BRAPI_TOKEN": "brapi-1"})
        settingsync.push([{"name": "pbb.views", "value": '{"a":1}', "at": 1700000000000},
                          {"name": "pbb.theme", "value": None, "at": 1700000000001}])
        new = "Nova senha forte 2026"
        out = license.h_password({"current": KEY, "new": new})
        self.assertEqual((out["vault"]["settings"], out["vault"]["settings_lost"]), (2, []))
        self.assertEqual(self.wire.names().count("pbb_settings_put"), 1)  # the re-key went inline
        pulled = settingsync.pull()
        self.assertEqual(pulled["unreadable"], [])
        self.assertEqual({(i["name"], i["value"], i["at"]) for i in pulled["items"]},
                         {("pbb.views", '{"a":1}', 1700000000000), ("pbb.theme", None, 1700000000001)})
        license.h_logout({})  # another computer, new password
        self.sign_in(new)
        self.assertEqual(len(settingsync.pull()["items"]), 2)

    def test_settings_alone_are_carried_and_a_broken_one_named(self):
        settingsync.push([{"name": "pbb.views", "value": "v", "at": 1}, {"name": "pbb.panels", "value": "p", "at": 2}])
        self.fake.settings["maria"]["pbb.panels"]["blob"] = settingsync.seal(b"x" * 32, "pbb.panels", "p", 2)
        refused = license.h_password({"current": KEY, "new": "Nova senha forte 2026"})
        self.assertEqual((refused["ok"], refused["code"]), (False, "vault_loss"))  # asks before deleting (K4)
        self.assertIn("pbb.panels", refused["error"])
        self.assertEqual(sorted(self.fake.settings["maria"]), ["pbb.panels", "pbb.views"])
        self.sign_in()  # the old secret still works: nothing was changed
        out = license.h_password({"current": KEY, "new": "Nova senha forte 2026", "discard_unreadable": True})
        self.assertEqual(out["vault"], {"items": 0, "unreadable": False, "lost": [], "settings": 1,
                                        "settings_lost": ["pbb.panels"]})
        self.assertEqual([i["name"] for i in settingsync.pull()["items"]], ["pbb.views"])

    def test_unreadable_vault_still_carries_the_settings(self):
        vault.put_many({"BRAPI_TOKEN": "b"})
        before = copy.deepcopy(self.server_vault())
        temp = self.temporary_password("maria")
        self.sign_in(temp)
        settingsync.push([{"name": "pbb.views", "value": "v", "at": 1}])  # written with the temporary password's key
        out = license.h_password({"current": temp, "new": "Nova senha forte 2026"})
        self.assertEqual(out["vault"], {"items": 1, "unreadable": True, "lost": [], "settings": 1, "settings_lost": []})
        self.assertEqual(self.server_vault(), before)  # sent back exactly as stored
        self.assertEqual(settingsync.pull()["items"][0]["value"], "v")

    def test_unreadable_vault_is_reported_and_left_alone(self):
        vault.put_many({"BRAPI_TOKEN": "b"})
        before = copy.deepcopy(self.server_vault())
        temp = self.temporary_password("maria")
        self.sign_in(temp)
        self.assertTrue(license.h_status({})["must_change_password"])
        out = license.h_password({"current": temp, "new": "Nova senha forte 2026"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["vault"], {"items": 1, "unreadable": True, "lost": [], "settings": 0, "settings_lost": []})
        self.assertIsNone(self.wire.calls[-1][1]["p_vault"])
        self.assertEqual(self.server_vault(), before)
        vault.load(force=True)
        self.assertTrue(vault.h_status({})["mismatch"])
        vault.reset()
        vault.put_many({"BRAPI_TOKEN": "c"})
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "c")

    def test_item_failing_its_tag_is_left_out_and_named(self):
        vault.put_many({"BRAPI_TOKEN": "b", "FRED_API_KEY": "f"})
        blob = self.server_vault()["items"]["FRED_API_KEY"]
        self.server_vault()["items"]["FRED_API_KEY"] = blob[:-6] + ("AAAAAA" if not blob.endswith("AAAAAA") else "BBBBBB")
        self.assertEqual(vault.h_status({"refresh": "1"})["unreadable"], ["FRED_API_KEY"])
        self.assertFalse(vault.h_status({})["mismatch"])
        self.assertEqual(secrets.get("BRAPI_TOKEN"), "b")  # the readable key is still served
        refused = license.h_password({"current": KEY, "new": "Nova senha forte 2026"})
        self.assertEqual((refused["ok"], refused["code"]), (False, "vault_loss"))
        self.assertIn("FRED_API_KEY", refused["error"])
        self.assertEqual(sorted(self.server_vault()["items"]), ["BRAPI_TOKEN", "FRED_API_KEY"])  # untouched
        out = license.h_password({"current": KEY, "new": "Nova senha forte 2026", "discard_unreadable": True})
        self.assertEqual(out["vault"], {"items": 1, "unreadable": False, "lost": ["FRED_API_KEY"], "settings": 0,
                                        "settings_lost": []})
        self.assertEqual(sorted(self.server_vault()["items"]), ["BRAPI_TOKEN"])

    def test_saving_again_replaces_an_unreadable_item(self):
        vault.put_many({"FRED_API_KEY": "f"})
        self.server_vault()["items"]["FRED_API_KEY"] = "v9.futuro"
        self.assertEqual(vault.h_status({"refresh": "1"})["unreadable"], ["FRED_API_KEY"])
        vault.put_many({"FRED_API_KEY": "g"})
        self.assertEqual((secrets.get("FRED_API_KEY"), vault.h_status({})["unreadable"]), ("g", []))

    def test_migrate_keeps_the_local_copy_when_the_vault_copy_is_not_that_value(self):
        """Second review K7: a name the server lists is not proof that the key arrived."""
        self.local["FRED_API_KEY"] = "f-local"
        real_put = vault.put_many

        def put_then_damage(items):
            n = real_put(items)
            self.server_vault()["items"]["FRED_API_KEY"] = "v1.AAAA"
            vault.load(force=True)
            return n
        with mock.patch.object(vault, "put_many", side_effect=put_then_damage):
            out = vault.h_migrate({"names": ["FRED_API_KEY"], "delete_local": True})
        self.assertEqual(out["deleted_local"], [])
        self.assertEqual(self.local.get("FRED_API_KEY"), "f-local")

    def test_damaged_stored_key_is_locked_not_a_wrong_key(self):
        vault.put_many({"BRAPI_TOKEN": "b"})
        self.local[vault.KEY_SECRET] = "AAAA"  # 3 bytes: second review K3
        self.assertIsNone(vault._master())
        st = vault.h_status({"refresh": "1"})
        self.assertEqual((st["unlocked"], st["mismatch"]), (False, False))

    def test_new_personal_key_means_mismatch_until_reset(self):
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
        vault.put_many({"BRAPI_TOKEN": "b"})
        self.wire.offline = True
        vault.load(force=True)
        self.assertEqual(vault.peek("BRAPI_TOKEN"), "b")
        self.assertIn("indisponível", vault.h_status({})["error"])

    def test_logout_forgets_the_vault_key(self):
        vault.put_many({"BRAPI_TOKEN": "b"})
        license.h_logout({})
        self.assertNotIn(vault.KEY_SECRET, self.local)
        self.assertIsNone(vault.peek("BRAPI_TOKEN"))

    def test_session_names_never_go_to_the_vault(self):
        with self.assertRaises(ValueError):
            vault.put_many({license.TOKEN_SECRET: "x"})
        secrets.put(license.KIND_SECRET, "key")  # session writes stay local even with the vault active
        self.assertEqual(self.local[license.KIND_SECRET], "key")

    def test_disabled_vault_is_inert(self):
        license.h_logout({})
        with mock.patch.dict(os.environ, {"PERSONALBB_VAULT": "0"}):
            self.sign_in()
            self.assertNotIn(vault.KEY_SECRET, self.local)
            self.assertIsNone(vault.peek("BRAPI_TOKEN"))


if __name__ == "__main__":
    unittest.main()
