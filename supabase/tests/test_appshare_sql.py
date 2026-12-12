"""PBQuant app sharing (20261212120000_pbb_app_share.sql, docs/pbquant-sharing.md) against a throwaway PostgreSQL
cluster that emulates the Supabase project, in the style of test_auth_sql.py (whose harness it reuses).

Run: python3 -m unittest discover -s supabase/tests -v   (skipped when the PostgreSQL binaries are missing)
"""

import base64
import hashlib
import json
import unittest
from pathlib import Path

try:
    import test_auth_sql as base  # the harness (Linux only: it uses pwd / runuser)
except ImportError:  # pragma: no cover - e.g. Windows
    base = None

ROOT = Path(__file__).resolve().parents[1]
SHARE = ROOT / "migrations" / "20261212120000_pbb_app_share.sql"
BEFORE = sorted(p for p in (ROOT / "migrations").glob("*.sql") if p.name < SHARE.name)

CLUSTER = None


def setUpModule():
    global CLUSTER
    if base is None or not (base.PG_BIN / "initdb").exists() or base._server_prefix() is None:
        raise unittest.SkipTest(f"PostgreSQL binaries not usable here ({base.PG_BIN if base else 'no harness'})")
    CLUSTER = base.Cluster()
    CLUSTER.start()
    CLUSTER.run(base.ROLES)


def tearDownModule():
    if CLUSTER:
        CLUSTER.stop()


def archive(text: str = "app") -> dict:
    raw = (text * 20).encode()
    return {"p_body": base64.b64encode(raw).decode(), "p_sha256": hashlib.sha256(raw).hexdigest(), "p_bytes": len(raw)}


class Case(unittest.TestCase):
    db = "appshare"

    @classmethod
    def setUpClass(cls):
        CLUSTER.create_supabase_db(cls.db)
        for path in BEFORE:
            CLUSTER.apply(path, cls.db)
        CLUSTER.apply(SHARE, cls.db)
        key = cls.call("pbb_bootstrap_admin", p_username="Chefe")["key"]
        cls.admin = cls._login("Chefe", key, "adm")
        cls.users = {}
        for name in ("ana", "bia", "caio", "duda"):
            k = cls.call("pbb_admin_create_user", p_admin="Chefe", p_device=cls.admin["p_device"],
                         p_token=cls.admin["p_token"], p_username=name)["key"]
            cls.users[name] = cls._login(name, k, name)

    @classmethod
    def call(cls, fn: str, role: str = "anon", **params):
        return json.loads(CLUSTER.run(f"set role {role};\n" + base.call_sql(fn, params), db=cls.db))

    @classmethod
    def _login(cls, username: str, secret: str, dev: str) -> dict:
        out = cls.call("pbb_login", p_username=username, p_password=secret, p_device=base.device(dev))
        assert out.get("ok") is True, out
        return {"p_username": username, "p_device": base.device(dev), "p_token": out["token"]}

    def user(self, name: str, fn: str, **params):
        return self.call(fn, **self.users[name], **params)

    def put(self, name: str, recipients, share=None, title="Valuation", text="app"):
        return self.user(name, "pbb_share_put", p_share=share, p_title=title, p_description="d", p_notebook="main.ipynb",
                         p_recipients=recipients, **archive(text))

    # ------------------------------------------------------------------ tests

    def test_owner_and_recipients_only(self):
        out = self.put("ana", ["BIA", "caio", "ana"])
        self.assertTrue(out["ok"], out)
        sid = out["id"]
        self.assertEqual([r["username"] for r in out["recipients"]], ["bia", "caio"])  # the owner is dropped
        got = self.user("bia", "pbb_share_get", p_share=sid)
        self.assertTrue(got["ok"])
        self.assertEqual(base64.b64decode(got["body"]), b"app" * 20)
        self.assertEqual(got["owner"], "ana")
        self.assertTrue(self.user("ana", "pbb_share_get", p_share=sid)["ok"])
        self.assertEqual(self.user("duda", "pbb_share_get", p_share=sid)["code"], "not_found")
        inbox = self.user("bia", "pbb_share_list")["inbox"]
        self.assertEqual([(s["id"], s["fetched_version"]) for s in inbox if s["id"] == sid], [(sid, 1)])
        self.assertNotIn("body", inbox[0])
        self.assertEqual([s for s in self.user("duda", "pbb_share_list")["inbox"] if s["id"] == sid], [])

    def test_update_replaces_recipients_and_bumps_version(self):
        sid = self.put("ana", ["bia", "caio"])["id"]
        out = self.put("ana", ["caio", "duda"], share=sid, text="v2")
        self.assertEqual(out["version"], 2)
        self.assertEqual(self.user("bia", "pbb_share_get", p_share=sid)["code"], "not_found")
        self.assertEqual(base64.b64decode(self.user("duda", "pbb_share_get", p_share=sid)["body"]), b"v2" * 20)
        # someone else cannot overwrite it
        self.assertEqual(self.put("caio", ["ana"], share=sid)["code"], "not_found")

    def test_unknown_and_empty_recipients_are_refused(self):
        out = self.put("ana", ["bia", "ninguem", "x"])
        self.assertEqual(out["code"], "unknown_recipient")
        self.assertEqual(sorted(out["unknown"]), ["ninguem", "x"])
        self.assertEqual(self.put("ana", ["ana"])["code"], "no_recipient")
        with self.assertRaises(base.SqlError) as cm:
            self.put("ana", "bia")
        self.assertEqual(cm.exception.state, "22023")

    def test_revoke_leave_and_delete(self):
        sid = self.put("ana", ["bia", "caio", "duda"])["id"]
        out = self.user("ana", "pbb_share_revoke", p_share=sid, p_recipients=["bia"])
        self.assertEqual([r["username"] for r in out["recipients"]], ["caio", "duda"])
        self.assertEqual(self.user("bia", "pbb_share_get", p_share=sid)["code"], "not_found")
        self.assertTrue(self.user("caio", "pbb_share_revoke", p_share=sid, p_recipients=None)["left"])
        self.assertEqual(self.user("caio", "pbb_share_get", p_share=sid)["code"], "not_found")
        self.assertTrue(self.user("duda", "pbb_share_get", p_share=sid)["ok"])  # a recipient leaving touches only them
        self.assertTrue(self.user("ana", "pbb_share_revoke", p_share=sid, p_recipients=None)["deleted"])
        self.assertEqual(self.user("duda", "pbb_share_get", p_share=sid)["code"], "not_found")

    def test_tables_are_closed_and_only_anon_calls(self):
        for t in ("pbb.app_share", "pbb.app_share_to"):
            with self.assertRaises(base.SqlError):
                CLUSTER.run(f"set role anon;\nselect count(*) from {t};", db=self.db)
        with self.assertRaises(base.SqlError):
            self.call("pbb_share_list", role="authenticated", **self.users["ana"])
        with self.assertRaises(base.SqlError) as cm:
            self.call("pbb_share_list", p_username="ana", p_device=base.device("ana"), p_token="wrong")
        self.assertEqual(cm.exception.state, "28000")

    def test_limits(self):
        with self.assertRaises(base.SqlError):  # the check constraint on the archive hash
            self.user("caio", "pbb_share_put", p_share=None, p_title="t", p_description="", p_notebook="a.ipynb",
                      p_recipients=["bia"], p_body="x" * 32, p_sha256="nothex", p_bytes=10)
        with self.assertRaises(base.SqlError) as cm:
            self.put("caio", [f"user{i:02d}" for i in range(51)])
        self.assertEqual(cm.exception.state, "22023")
