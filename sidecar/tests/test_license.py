"""Sign-in for installed copies: the API gate, session storage, offline grace and log-off (no network, no
Windows Credential Manager: both are replaced by fakes)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import os
import time
import unittest
from unittest import mock

from personalbb_worker import license, store
from personalbb_worker.net import SourceError


class FakeServer:
    def __init__(self):
        self.users = {"owner": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"}
        self.tokens = {}
        self.calls = []
        self.offline = False

    def __call__(self, fn, **p):
        self.calls.append(fn)
        if self.offline:
            raise SourceError(license.SOURCE, "network error: offline")
        if fn == "pbb_activate":
            if self.users.get(p["p_username"]) != p["p_key"]:
                raise ValueError("usuario ou chave invalidos")
            self.tokens[(p["p_username"], p["p_device"])] = "tok-" + p["p_username"]
            return {"username": p["p_username"], "display_name": None, "role": "admin", "token": "tok-" + p["p_username"]}
        if fn == "pbb_check":
            if self.tokens.get((p["p_username"], p["p_device"])) != p["p_token"]:
                raise ValueError("sessao invalida")
            return {"username": p["p_username"], "role": "admin", "ok": True}
        if fn == "pbb_logout":
            self.tokens.pop((p["p_username"], p["p_device"]), None)
            return {"ok": True}
        if fn == "pbb_bootstrap_admin":
            self.users[p["p_username"]] = "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZZZZZZZZ"
            return {"username": p["p_username"], "key": "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZZZZZZZZ"}
        if fn == "pbb_status":
            return {"has_users": True}
        if fn == "pbb_admin_reset_key":
            new = "NNNN-NNNN-NNNN-NNNN-NNNNNNNNNNN"
            self.users[p["p_username"]] = new
            for k in [k for k in self.tokens if k[0] == p["p_username"]]:
                self.tokens.pop(k)  # every session of that user ends, the admin's own included
            return {"username": p["p_username"], "key": new}
        raise AssertionError(fn)


class LicenseTest(unittest.TestCase):
    def setUp(self):
        self.vault = {}
        self.server = FakeServer()
        self.patches = [
            mock.patch.object(license.secrets, "get", side_effect=lambda n: self.vault.get(n)),
            mock.patch.object(license.secrets, "put", side_effect=lambda n, v: self.vault.__setitem__(n, v) if v else self.vault.pop(n, None)),
            mock.patch.object(license, "rpc", side_effect=self.server),
            mock.patch.dict(os.environ, {"PERSONALBB_REQUIRE_LOGIN": "1"}),
        ]
        for p in self.patches:
            p.start()
        license._state.update(checked=0.0, ok=False, info=None, error=None)
        store.kv_set("license:last", json.dumps({}))

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_gate_and_sign_in(self):
        self.assertTrue(license.allowed("/api/health"))
        self.assertTrue(license.allowed("/api/license/status"))
        self.assertFalse(license.allowed("/api/prices/PETR4"))
        with self.assertRaises(ValueError):
            license.h_activate({"username": "owner", "key": "wrong"})
        st = license.h_activate({"username": "owner", "key": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"})
        self.assertTrue(st["signed_in"])
        self.assertTrue(license.allowed("/api/prices/PETR4"))
        self.assertEqual(self.vault[license.TOKEN_SECRET], "tok-owner")
        self.assertNotIn("AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE", json.dumps(self.vault))  # the key is never stored

    def test_stays_signed_in_across_restarts(self):
        license.h_activate({"username": "owner", "key": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"})
        license._state.update(checked=0.0, ok=False, info=None)  # a fresh worker process
        self.assertTrue(license.check()["signed_in"])
        self.assertIn("pbb_check", self.server.calls)

    def test_offline_grace_and_expiry(self):
        license.h_activate({"username": "owner", "key": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"})
        self.server.offline = True
        license._state.update(checked=0.0, ok=False, info=None)
        self.assertTrue(license.check(force=True)["signed_in"])
        last = json.loads(store.kv_get("license:last"))
        last["ok_at"] = time.time() - (license.OFFLINE_DAYS + 1) * 86400
        store.kv_set("license:last", json.dumps(last))
        license._state.update(checked=0.0, ok=False, info=None)
        st = license.check(force=True)
        self.assertFalse(st["signed_in"])
        self.assertIn("sem conexão", st["error"])

    def test_revoked_session_and_logout(self):
        license.h_activate({"username": "owner", "key": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"})
        self.server.tokens.clear()  # e.g. the admin reset the key
        self.assertFalse(license.check(force=True)["signed_in"])
        self.assertNotIn(license.TOKEN_SECRET, self.vault)
        license.h_activate({"username": "owner", "key": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"})
        st = license.h_logout({})
        self.assertFalse(st["signed_in"])
        self.assertEqual(self.vault, {})
        self.assertFalse(license.allowed("/api/fin/PETR4"))

    def test_new_key_for_yourself_keeps_this_computer_signed_in(self):
        license.h_activate({"username": "owner", "key": "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"})
        out = license.h_user_reset({}, "OWNER")
        self.assertEqual(out["new_key"], "NNNN-NNNN-NNNN-NNNN-NNNNNNNNNNN")
        license._state.update(checked=0.0)
        self.assertTrue(license.check(force=True)["signed_in"])  # the panel can still show the new key

    def test_bootstrap_returns_key_once_and_signs_in(self):
        out = license.h_bootstrap({"username": "eduardo"})
        self.assertEqual(out["new_key"], "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZZZZZZZZ")
        self.assertTrue(out["signed_in"])

    def test_not_required_in_development(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_REQUIRE_LOGIN": ""}):
            self.assertTrue(license.allowed("/api/prices/PETR4"))

    def test_device_hash(self):
        h = license.device_hash()
        self.assertRegex(h, r"^[0-9a-f]{64}$")
        self.assertEqual(h, license.device_hash())


if __name__ == "__main__":
    unittest.main()
