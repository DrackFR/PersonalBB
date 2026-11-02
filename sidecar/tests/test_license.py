"""Accounts v2 in the worker (docs/auth-v2.md): sign-in with password or old personal key, sign-up with an activation
key, license expiry and renewal, forced password change, offline grace, the API gate and the admin routes.

The server is scripts/fake-auth-server.py (the same in-memory fake used for manual UI tests), reached through a
stand-in for net.request_json that behaves like PostgREST: refusals as {"ok": false, ...}, raised errors as HTTP 4xx.
Windows Credential Manager is replaced by a dict."""

from _isolation import TMP as _TMP  # noqa: F401

import importlib.util
import json
import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from personalbb_worker import __version__, license, store
from personalbb_worker.net import SourceError

KEY = "AAAA-BBBB-CCCC-DDDD-EEEEEEEEEEE"
DAY = 86400


def load_fake():
    path = Path(__file__).resolve().parents[2] / "scripts" / "fake-auth-server.py"
    spec = importlib.util.spec_from_file_location("fake_auth_server", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


FAKE = load_fake()


class Wire:
    """request_json stand-in: routes /rest/v1/rpc/<fn> to the fake and records each call; `offline` drops them."""

    def __init__(self, fake):
        self.fake, self.offline, self.calls = fake, False, []

    def __call__(self, url, source, headers=None, data=None, timeout=30, json_body=None):
        fn = url.rsplit("/", 1)[1]
        self.calls.append((fn, dict(json_body or {})))
        if self.offline:
            raise SourceError(source, "network error: offline")
        try:
            return self.fake.call(fn, json_body or {}), {}
        except FAKE.RpcError as e:
            err = SourceError(source, f"HTTP {e.status}", e.status)
            err.detail = e.message
            raise err from None

    def names(self) -> list[str]:
        return [fn for fn, _ in self.calls]


def iso_in(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


class AuthCase(unittest.TestCase):
    """A fake server with a legacy administrator ("owner", personal key) and a fresh worker state."""

    def setUp(self):
        self.store = {}
        self.fake = FAKE.FakeAuth()
        self.fake._new_user("owner", "Owner", "admin", KEY, "key")
        self.wire = Wire(self.fake)
        self.patches = [
            mock.patch.object(license.secrets, "get", side_effect=lambda n: self.store.get(n)),
            mock.patch.object(license.secrets, "put",
                              side_effect=lambda n, v: self.store.__setitem__(n, v) if v else self.store.pop(n, None)),
            mock.patch.object(license, "request_json", side_effect=self.wire),
            mock.patch.dict(os.environ, {"PERSONALBB_REQUIRE_LOGIN": "1"}),
        ]
        for p in self.patches:
            p.start()
        license._signed_out()
        license._state["checked"] = 0.0
        store.kv_set(license.LAST_KV, json.dumps({}))

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def restart(self):
        """A new worker process: same stored session, empty memory."""
        license._signed_out()
        license._state["checked"] = 0.0

    def login(self, username="owner", password=KEY):
        out = license.h_login({"username": username, "password": password})
        self.assertTrue(out["ok"], out)
        return out

    def keys(self, days=30, count=1, purpose="any", valid_days=None):
        out = license.h_create_keys({"days": days, "count": count, "purpose": purpose, "valid_days": valid_days})
        return [k["key"] for k in out["keys"]]

    def add_user(self, username, password, days=None):
        self.fake._new_user(username, username.title(), "user", password, "password",
                            expires=None if days is None else time.time() + days * DAY)


class SignInTest(AuthCase):
    def test_gate_and_legacy_personal_key(self):
        self.assertTrue(license.allowed("/api/health"))
        self.assertTrue(license.allowed("/api/license/status"))
        self.assertTrue(license.allowed("/api/app/info"))
        self.assertFalse(license.allowed("/api/prices/PETR4"))
        bad = license.h_login({"username": "owner", "password": "wrong-password"})
        self.assertEqual((bad["ok"], bad["code"]), (False, "bad_credentials"))
        st = self.login("OWNER", KEY.lower().replace("-", " - "))  # old keys still compare normalised
        self.assertTrue(st["signed_in"])
        self.assertEqual((st["username"], st["pw_kind"], st["license_expires_at"]), ("owner", "key", None))
        self.assertTrue(license.allowed("/api/prices/PETR4"))
        self.assertEqual(self.store[license.KIND_SECRET], "key")
        token = self.store[license.TOKEN_SECRET]
        self.assertNotIn(KEY, json.dumps(self.store))  # the secret itself is never stored
        self.assertNotIn(token, json.dumps(license.h_status({})))
        self.assertNotIn(token, store.kv_get(license.LAST_KV))

    def test_activate_is_the_old_route_with_key(self):
        st = license.h_activate({"username": "owner", "key": KEY})
        self.assertTrue(st["signed_in"])
        self.assertEqual(self.wire.names()[-1], "pbb_login")

    def test_password_compares_exactly(self):
        self.add_user("maria", "Senha-Forte-2026")
        for wrong in ("senha-forte-2026", " Senha-Forte-2026", "SENHA-FORTE-2026"):
            self.assertEqual(license.h_login({"username": "maria", "password": wrong})["code"], "bad_credentials")
        self.assertEqual(self.login("maria", "Senha-Forte-2026")["pw_kind"], "password")

    def test_stays_signed_in_across_restarts_and_rechecks_rarely(self):
        self.login()
        self.restart()
        self.assertTrue(license.check()["signed_in"])
        n = len(self.wire.calls)
        license.check()
        self.assertEqual(len(self.wire.calls), n)  # within RECHECK_S: no call
        self.assertEqual(self.wire.names()[-1], "pbb_check")

    def test_lockout_after_eight_failures(self):
        for _ in range(8):
            license.h_login({"username": "owner", "password": "wrong-password"})
        out = license.h_login({"username": "owner", "password": KEY})
        self.assertEqual(out["code"], "locked")

    def test_device_limit(self):
        self.fake.users["owner"]["max_devices"] = 1
        self.login()
        with mock.patch.object(license, "device_hash", return_value="b" * 64):
            out = license.h_login({"username": "owner", "password": KEY})
        self.assertEqual(out["code"], "device_limit")

    def test_revoked_session_and_logout(self):
        self.login()
        for d in self.fake.devices.values():
            d["token_hash"] = None  # e.g. the admin freed this computer
        self.assertFalse(license.check(force=True)["signed_in"])
        self.assertNotIn(license.TOKEN_SECRET, self.store)
        self.login()
        st = license.h_logout({})
        self.assertFalse(st["signed_in"])
        self.assertEqual(self.store, {})
        self.assertFalse(license.allowed("/api/fin/PETR4"))

    def test_bootstrap_returns_key_once_and_signs_in(self):
        self.fake.users.clear()
        st = license.h_status({})
        self.assertEqual((st["server_has_users"], st["signup"]), (False, True))
        out = license.h_bootstrap({"username": "eduardo", "display_name": "Eduardo"})
        self.assertRegex(out["new_key"], r"^[0-9A-Z]{4}(-[0-9A-Z]{4}){3}-[0-9A-Z]{11}$")
        self.assertTrue(out["signed_in"])
        self.assertEqual((out["role"], out["pw_kind"], out["must_change_password"]), ("admin", "key", False))

    def test_not_required_in_development(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_REQUIRE_LOGIN": ""}):
            self.assertTrue(license.allowed("/api/prices/PETR4"))

    def test_device_hash(self):
        h = license.device_hash()
        self.assertRegex(h, r"^[0-9a-f]{64}$")
        self.assertEqual(h, license.device_hash())


class SignupAndLicenseTest(AuthCase):
    def setUp(self):
        super().setUp()
        self.login()  # the administrator generates activation keys

    def signup(self, username, password, key, display="Nova Pessoa"):
        return license.h_signup({"username": username, "password": password, "display_name": display,
                                 "activation_key": key})

    def test_signup_with_activation_key(self):
        signup_key, = self.keys(days=30, purpose="signup")
        license.h_logout({})
        before = len(self.wire.calls)
        self.assertEqual(self.signup("x", "Senha-Forte-2026", signup_key)["code"], "invalid_username")
        self.assertEqual(self.signup("ana", "aaaaaaaaaaaa", signup_key)["code"], "weak_password")
        self.assertEqual(self.signup("ana", "curta", signup_key)["code"], "weak_password")
        self.assertEqual(self.signup("ana.paula", "ANA.PAULA", signup_key)["code"], "weak_password")
        self.assertEqual(len(self.wire.calls), before)  # the same rules as the server, checked before any call
        self.assertEqual(self.signup("ana", "Senha-Forte-2026", "PBB-AAAAA-BBBBB-CCCCC-DDDDD")["code"], "invalid_key")
        self.assertEqual(self.signup("owner", "Senha-Forte-2026", signup_key)["code"], "username_taken")
        # typed in lower case, with O/I/L and without the prefix: the server normalises it (Crockford)
        loose = signup_key[4:].lower().replace("0", "o").replace("1", "l")
        st = self.signup("ana", "Senha-Forte-2026", loose)
        self.assertTrue(st["ok"], st)
        self.assertEqual((st["username"], st["display_name"], st["pw_kind"]), ("ana", "Nova Pessoa", "password"))
        self.assertEqual((st["days_left"], st["license_warning"], st["license_expired"]), (30, False, False))
        license.h_logout({})
        self.assertEqual(self.signup("bia", "Senha-Forte-2026", signup_key)["code"], "key_used")

    def test_warning_when_fifteen_days_or_less(self):
        self.add_user("maria", "maria-senha-2026", days=5)
        st = self.login("maria", "maria-senha-2026")
        self.assertEqual((st["days_left"], st["license_warning"]), (5, True))
        self.assertTrue(license.allowed("/api/prices/PETR4"))

    def test_expired_license_is_refused_then_renewed_from_the_login_screen(self):
        self.add_user("joao", "joao-senha-2026", days=-3)
        signup_only, = self.keys(days=30, purpose="signup")
        renewal, = self.keys(days=90, purpose="renewal")
        license.h_logout({})
        out = license.h_login({"username": "joao", "password": "joao-senha-2026"})
        self.assertEqual((out["ok"], out["code"]), (False, "license_expired"))
        bad = license.h_redeem({"username": "joao", "password": "joao-senha-2026", "activation_key": signup_only})
        self.assertEqual(bad["code"], "invalid_key")
        st = license.h_redeem({"username": "joao", "password": "joao-senha-2026", "activation_key": renewal})
        self.assertTrue(st["signed_in"], st)  # renewing from the expired screen also signs in
        self.assertEqual((st["username"], st["added_days"], st["days_left"]), ("joao", 90, 90))  # counted from today

    def test_renewal_adds_to_the_days_left(self):
        self.add_user("maria", "maria-senha-2026", days=10)
        renewal, = self.keys(days=90)
        self.login("maria", "maria-senha-2026")
        st = license.h_redeem({"username": "maria", "password": "maria-senha-2026", "activation_key": renewal})
        self.assertEqual((st["username"], st["days_left"], st["license_warning"]), ("maria", 100, False))

    def test_lifetime_account_does_not_spend_the_key(self):
        key, = self.keys(days=30)
        out = license.h_redeem({"username": "owner", "password": KEY, "activation_key": key})
        self.assertEqual(out["code"], "lifetime")
        self.assertEqual(license.h_keys({})["items"][0]["status"], "disponivel")

    def test_renewing_someone_else_keeps_this_session(self):
        self.add_user("maria", "maria-senha-2026", days=1)
        key, = self.keys(days=30)
        st = license.h_redeem({"username": "maria", "password": "maria-senha-2026", "activation_key": key})
        self.assertEqual((st["username"], st["added_days"]), ("owner", 30))

    def test_license_expiring_during_a_session_signs_out_with_a_hint(self):
        self.add_user("maria", "maria-senha-2026", days=2)
        self.login("maria", "maria-senha-2026")
        past = iso_in(-0.01)
        self.fake.users["maria"]["license_expires_at"] = time.time() - 60
        license._state["info"]["license_expires_at"] = past  # the worker's last answer, now past its expiry
        store.kv_set(license.LAST_KV, json.dumps({**json.loads(store.kv_get(license.LAST_KV)),
                                                  "license_expires_at": past}))
        self.assertFalse(license.allowed("/api/prices/PETR4"))  # no waiting for the 6-hour recheck
        st = license.h_status({})
        self.assertEqual((st["signed_in"], st["code"], st["username_hint"]), (False, "license_expired", "maria"))

    def test_session_refused_by_the_server_asks_to_sign_in_again(self):
        self.add_user("maria", "maria-senha-2026")  # lifetime: the worker knows of no expiry
        self.login("maria", "maria-senha-2026")
        self.fake.users["maria"]["license_expires_at"] = time.time() - 60  # the administrator set a past date
        st = license.check(force=True)
        self.assertEqual((st["signed_in"], st["code"], st["username_hint"]), (False, "session_ended", "maria"))
        self.assertEqual(license.h_status({})["code"], "session_ended")  # kept after the session is gone
        out = license.h_login({"username": "maria", "password": "maria-senha-2026"})
        self.assertEqual((out["ok"], out["code"]), (False, "license_expired"))  # the renewal screen follows
        self.wire.offline = True
        self.assertEqual(license.h_status({})["code"], "offline")  # no server: say so, it is what can be acted on


class OfflineTest(AuthCase):
    def go_offline(self):
        self.wire.offline = True
        self.restart()

    def edit_last(self, **changes):
        store.kv_set(license.LAST_KV, json.dumps({**json.loads(store.kv_get(license.LAST_KV)), **changes}))

    def test_offline_grace_for_thirty_days(self):
        self.login()
        self.go_offline()
        st = license.check(force=True)
        self.assertTrue(st["signed_in"] and st["offline"])
        self.edit_last(ok_at=time.time() - (license.OFFLINE_DAYS + 1) * DAY)
        st = license.check(force=True)
        self.assertEqual((st["signed_in"], st["code"], st["username_hint"]), (False, "offline", "owner"))
        self.assertIn("sem conexão", st["error"])
        st = license.h_status({"refresh": "1"})
        self.assertEqual((st["code"], st["server_has_users"]), ("offline", None))

    def test_offline_never_past_the_license_expiry(self):
        self.add_user("maria", "maria-senha-2026", days=40)
        self.login("maria", "maria-senha-2026")
        last = json.loads(store.kv_get(license.LAST_KV))
        self.assertAlmostEqual(license._view()["offline_until"], last["ok_at"] + license.OFFLINE_DAYS * DAY, delta=5)
        self.edit_last(license_expires_at=iso_in(3))
        self.assertAlmostEqual(license._view()["offline_until"], time.time() + 3 * DAY, delta=5)
        self.go_offline()
        self.assertTrue(license.check(force=True)["signed_in"])
        self.edit_last(license_expires_at=iso_in(-0.01))
        st = license.check(force=True)
        self.assertEqual((st["signed_in"], st["code"]), (False, "license_expired"))
        self.assertIn(license.TOKEN_SECRET, self.store)  # offline: nothing is thrown away, the server decides later

    def test_failed_check_is_not_repeated_on_every_request(self):
        self.login()
        self.edit_last(ok_at=time.time() - (license.OFFLINE_DAYS + 1) * DAY)
        self.go_offline()
        self.wire.calls.clear()
        for path in ("/api/quote", "/api/series", "/api/news"):
            self.assertFalse(license.allowed(path))
        self.assertEqual(self.wire.names(), ["pbb_check"])
        self.assertFalse(license.check()["signed_in"])
        self.assertEqual(len(self.wire.calls), 1)
        license.h_status({"refresh": "1"})  # "Tentar de novo" on the sign-in screen
        self.assertEqual(self.wire.names().count("pbb_check"), 2)
        self.wire.offline = False
        license._state["retry_at"] = time.time() - 1  # the back-off has passed and the server is back
        self.assertTrue(license.allowed("/api/quote"))


class PasswordChangeTest(AuthCase):
    def test_temporary_key_forces_a_password_change(self):
        self.login()
        temp = license.h_create_user({"username": "novato", "display_name": "Novato"})["new_key"]
        license.h_logout({})
        st = self.login("novato", temp)
        self.assertTrue(st["must_change_password"])
        self.assertFalse(license.allowed("/api/prices/PETR4"))  # nothing but the account routes until changed
        self.assertTrue(license.allowed("/api/license/password"))
        bad = license.h_password({"current": "not-the-key", "new": "Nova-Senha-2026"})
        self.assertEqual(bad["code"], "bad_credentials")
        self.assertEqual(license.h_password({"current": temp, "new": "1111111111"})["code"], "weak_password")
        self.assertEqual(license.h_password({"current": temp, "new": temp})["code"], "weak_password")
        old_token = self.store[license.TOKEN_SECRET]
        st = license.h_password({"current": temp, "new": "Nova-Senha-2026"})
        self.assertTrue(st["ok"], st)
        self.assertEqual((st["pw_kind"], st["must_change_password"]), ("password", False))
        self.assertNotEqual(self.store[license.TOKEN_SECRET], old_token)
        self.assertEqual(self.store[license.KIND_SECRET], "password")
        self.assertTrue(license.allowed("/api/prices/PETR4"))
        self.restart()
        self.assertTrue(license.check()["signed_in"])  # the new token is the one stored
        license.h_logout({})
        self.assertEqual(license.h_login({"username": "novato", "password": temp})["code"], "bad_credentials")
        self.login("novato", "Nova-Senha-2026")

    def test_password_change_ends_the_other_computers(self):
        self.add_user("maria", "maria-senha-2026", days=90)
        other = "c" * 64
        with mock.patch.object(license, "device_hash", return_value=other):
            self.login("maria", "maria-senha-2026")
            other_token = self.store[license.TOKEN_SECRET]
        self.login("maria", "maria-senha-2026")
        self.assertTrue(license.h_password({"current": "maria-senha-2026", "new": "Outra-Senha-2026"})["ok"])
        with self.assertRaises(FAKE.RpcError):
            self.fake.call("pbb_check", {"p_username": "maria", "p_device": other, "p_token": other_token})

    def test_change_password_sends_the_vault_in_the_same_call(self):
        self.login()
        license.h_password({"current": KEY, "new": "Nova-Senha-2026"})
        fn, params = self.wire.calls[-1]
        self.assertEqual(fn, "pbb_change_password")
        self.assertIn("p_vault", params)
        self.assertIsNone(params["p_vault"])  # empty vault: nothing to carry over


class AdminTest(AuthCase):
    def setUp(self):
        super().setUp()
        self.add_user("maria", "maria-senha-2026", days=20)
        self.login()

    def test_users_list_has_license_fields(self):
        rows = {u["username"]: u for u in license.h_users({})["items"]}
        self.assertEqual(rows["owner"]["pw_kind"], "key")
        self.assertIsNone(rows["owner"]["license_expires_at"])
        self.assertIsNotNone(rows["owner"]["last_login"])
        self.assertIsNotNone(rows["maria"]["license_expires_at"])

    def test_set_license(self):
        out = license.h_user_license({"expires_at": iso_in(30)}, "maria")
        self.assertIsNotNone(out["license_expires_at"])
        self.assertIsNone(license.h_user_license({"expires_at": None}, "maria")["license_expires_at"])
        with self.assertRaises(ValueError):
            license.h_user_license({"expires_at": "31/12/2026"}, "maria")
        license.h_user_license({"expires_at": iso_in(7)}, "owner")  # own license: the status follows at once
        self.assertEqual(license.h_status({})["days_left"], 7)

    def test_temporary_password(self):
        temp = license.h_user_password_reset({}, "maria")["temp_password"]
        with self.assertRaises(ValueError):
            license.h_user_password_reset({}, "OWNER")  # your own account: Alterar senha
        license.h_logout({})
        st = self.login("maria", temp.lower())
        self.assertTrue(st["must_change_password"])

    def test_activation_keys(self):
        keys = self.keys(days=60, count=3, purpose="signup", valid_days=10)
        self.assertEqual(len(set(keys)), 3)
        for k in keys:
            self.assertRegex(k, r"^PBB(-[0-9A-HJKMNP-TV-Z]{5}){4}$")
        items = license.h_keys({})["items"]
        self.assertEqual([i["status"] for i in items], ["disponivel"] * 3)
        self.assertNotIn(keys[0], json.dumps(items))  # the key in clear is shown only once
        license.h_key_revoke({}, str(items[0]["id"]))
        self.assertEqual(license.h_keys({})["items"][0]["status"], "revogada")
        with self.assertRaises(ValueError):
            license.h_create_keys({"days": 0})
        with self.assertRaises(ValueError):
            license.h_create_keys({"days": 30, "purpose": "gift"})

    def test_used_key_cannot_be_revoked(self):
        key, = self.keys(days=30)
        license.h_redeem({"username": "maria", "password": "maria-senha-2026", "activation_key": key})
        used = license.h_keys({})["items"][0]
        self.assertEqual((used["status"], used["redeemed_by"]), ("usada", "maria"))
        with self.assertRaises(ValueError):
            license.h_key_revoke({}, str(used["id"]))

    def test_events_release_and_app_info(self):
        actions = [e["action"] for e in license.h_events({"limit": "50"})["items"]]
        self.assertIn("login", actions)
        with self.assertRaises(ValueError):
            license.h_release({"version": "nova", "url": "https://x.example"})
        with self.assertRaises(ValueError):
            license.h_release({"version": "9.9.9", "url": "http://x.example"})
        license.h_release({"version": "9.9.9", "url": "https://x.example/9.9.9", "notes": "Contas v2"})
        info = license.h_app_info({})
        self.assertEqual((info["local"], info["version"], info["update_available"]), (__version__, "9.9.9", True))
        self.fake.release["url"] = "javascript:alert(1)"
        self.assertIsNone(license.h_app_info({})["url"])

    def test_admin_routes_need_an_administrator(self):
        license.h_logout({})
        self.login("maria", "maria-senha-2026")
        with self.assertRaises(ValueError):
            license.h_users({})
        license.h_logout({})
        with self.assertRaises(ValueError):
            license.h_keys({})

    def test_new_key_for_yourself_keeps_this_computer_signed_in(self):
        out = license.h_user_reset({}, "OWNER")
        self.assertRegex(out["new_key"], r"^[0-9A-Z]{4}-")
        license._state["checked"] = 0.0
        self.assertTrue(license.check(force=True)["signed_in"])  # the panel can still show the new key


class VersionTest(unittest.TestCase):
    def test_version_order(self):
        v = license._version
        self.assertTrue(v("0.2.0") > v("0.1.0") and v("1.10") > v("1.9.9"))
        self.assertEqual(v("1.2"), v("1.2.0"))
        self.assertEqual(v("1.2.0-beta+7"), v("1.2.0"))


if __name__ == "__main__":
    unittest.main()
