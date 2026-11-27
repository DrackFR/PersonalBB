"""Store mirror (20261127120000_pbb_tsmirror.sql, docs/tsstore-mirror.md) against a throwaway PostgreSQL cluster that
emulates the Supabase project, in the style of test_auth_sql.py (whose harness it reuses).

On top of the accounts emulation it creates the part of Supabase Storage the migration reads: schema `storage`,
`storage.buckets` and `storage.objects` (RLS on, no policies, as for a private bucket) and the bucket `pbb-tsstore`.
An upload through a signed URL is emulated by inserting the object row as the superuser, the way the Storage server
does; the Edge Function's calls are made as `service_role`, the app's as `anon`.

Run: python3 -m unittest discover -s supabase/tests -v   (skipped when the PostgreSQL binaries are missing)
"""

import json
import unittest
from pathlib import Path

try:
    import test_auth_sql as base  # the harness (Linux only: it uses pwd / runuser)
except ImportError:  # pragma: no cover - e.g. Windows
    base = None

ROOT = Path(__file__).resolve().parents[1]
MIRROR = ROOT / "migrations" / "20261127120000_pbb_tsmirror.sql"
MIRROR_DOWN = ROOT / "rollback" / "20261127120000_pbb_tsmirror_down.sql"
BEFORE = sorted(p for p in (ROOT / "migrations").glob("*.sql") if p.name < MIRROR.name)

STORAGE = """
create schema storage;
create table storage.buckets (id text primary key, name text not null, public boolean not null default false);
create table storage.objects (
  id uuid primary key default gen_random_uuid(),
  bucket_id text references storage.buckets(id),
  name text not null,
  owner_id text,
  metadata jsonb,
  created_at timestamptz not null default now(),
  unique (bucket_id, name));
alter table storage.objects enable row level security;
alter table storage.buckets enable row level security;
grant usage on schema storage to postgres, anon, authenticated, service_role;
grant all on storage.objects, storage.buckets to postgres, anon, authenticated, service_role;
insert into storage.buckets (id, name) values ('pbb-tsstore', 'pbb-tsstore');
"""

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


def hexid(n: int) -> str:
    return f"{n:032x}"


def sha(n: int) -> str:
    return f"{n:064x}"


class Case(unittest.TestCase):
    db = "tsmirror"

    @classmethod
    def setUpClass(cls):
        CLUSTER.create_supabase_db(cls.db)
        CLUSTER.run(STORAGE, db=cls.db)
        for path in BEFORE:
            CLUSTER.apply(path, cls.db)
        CLUSTER.apply(MIRROR, cls.db)
        key = cls.call("pbb_bootstrap_admin", p_username="Chefe")["key"]
        cls.admin = cls._login("Chefe", key, "adm")
        cls.users = {}
        for name in ("ana", "bia", "caio"):
            k = cls.call("pbb_admin_create_user", **cls.admin_params(), p_username=name)["key"]
            cls.users[name] = cls._login(name, k, name)

    # ------------------------------------------------------------------ helpers

    @classmethod
    def call(cls, fn: str, role: str = "anon", **params):
        out = CLUSTER.run(f"set role {role};\n" + base.call_sql(fn, params), db=cls.db)
        return json.loads(out)

    @classmethod
    def sql(cls, query: str) -> str:
        return CLUSTER.run(query, db=cls.db)

    @classmethod
    def _login(cls, username: str, secret: str, dev: str) -> dict:
        out = cls.call("pbb_login", p_username=username, p_password=secret, p_device=base.device(dev))
        assert out.get("ok") is True, out
        return {"p_username": username, "p_device": base.device(dev), "p_token": out["token"]}

    @classmethod
    def admin_params(cls) -> dict:
        s = cls.admin
        return {"p_admin": s["p_username"], "p_device": s["p_device"], "p_token": s["p_token"]}

    def user(self, name: str, fn: str, role: str = "anon", **params):
        return self.call(fn, role=role, **self.users[name], **params)

    def raises(self, state: str, fn: str, role: str = "anon", **params):
        with self.assertRaises(base.SqlError) as cm:
            self.call(fn, role=role, **params)
        self.assertEqual(cm.exception.state, state, cm.exception)
        return cm.exception

    def enable(self, name: str, cap: int = 10 ** 6, check: str | None = None) -> str:
        self.call("pbb_admin_ts_set_cap", **self.admin_params(), p_username=name, p_cap_bytes=cap)
        check = check or f"check-tag-of-{name}-key"
        self.assertEqual(self.user(name, "pbb_ts_init", p_key_check=check), {"ok": True})
        return check

    def prefix(self, name: str) -> str:
        return self.sql(f"select a.prefix from pbb.ts_account a join pbb.users u on u.id = a.user_id "
                        f"where u.username = {base.lit(name)}")

    def item(self, n: int, size: int = 100, kind: str = "plain") -> dict:
        return {"id": hexid(n), "kind": kind, "bytes": size, "sha256": sha(n), "meta": json.dumps({"n": n})}

    def put_object(self, name: str, oid: str, size: int) -> None:
        """What the Storage server does when a signed upload arrives (or replaces an object, upsert)."""
        path = f"{self.prefix(name)}/{oid}"
        self.sql(f"insert into storage.objects (bucket_id, name, metadata) values ('pbb-tsstore', {base.lit(path)}, "
                 f"jsonb_build_object('size', {size})) on conflict (bucket_id, name) do update set "
                 f"metadata = excluded.metadata")

    def drop_object(self, name: str, oid: str) -> None:
        self.sql(f"delete from storage.objects where bucket_id = 'pbb-tsstore' and name = "
                 f"{base.lit(self.prefix(name) + '/' + oid)}")

    def store(self, name: str, check: str, *items: dict) -> None:
        out = self.user(name, "pbb_ts_begin", p_key_check=check, p_items=list(items))
        self.assertEqual({i["status"] for i in out["items"]}, {"upload"}, out)
        for it in items:
            self.put_object(name, it["id"], it["bytes"])
        out = self.user(name, "pbb_ts_commit", p_ids=[it["id"] for it in items])
        self.assertEqual({i["status"] for i in out["items"]}, {"stored"}, out)

    def authorize(self, name: str, op: str, ids: list) -> list:
        out = self.call("pbb_ts_authorize", role="service_role", **self.users[name], p_op=op, p_ids=ids)
        self.assertIs(out["ok"], True)
        return out["items"]


class Mirror(Case):
    def test_01_off_until_the_administrator_sets_a_cap(self):
        st = self.user("caio", "pbb_ts_status")
        self.assertEqual((st["enabled"], st["cap_bytes"], st["used_bytes"]), (False, 0, 0))
        out = self.user("caio", "pbb_ts_init", p_key_check="x" * 20)
        self.assertEqual((out["ok"], out["code"]), (False, "not_enabled"))
        out = self.user("caio", "pbb_ts_begin", p_key_check="x" * 20, p_items=[self.item(1)])
        self.assertEqual(out["code"], "not_enabled")
        self.assertEqual(self.sql("select count(*) from pbb.ts_object"), "0")

    def test_upload_commit_list(self):
        check = self.enable("ana")
        self.assertRegex(self.prefix("ana"), r"^[0-9a-f]{32}$")
        used = self.user("ana", "pbb_ts_status")["used_bytes"]
        out = self.user("ana", "pbb_ts_begin", p_key_check=check, p_items=[self.item(10, 300), self.item(11, 200)])
        self.assertEqual([i["status"] for i in out["items"]], ["upload", "upload"])
        self.assertEqual(out["used_bytes"], used + 500)  # reserved bytes count at once
        paths = self.authorize("ana", "upload", [hexid(10), hexid(11)])
        self.assertEqual({p["path"] for p in paths}, {f"{self.prefix('ana')}/{hexid(10)}",
                                                      f"{self.prefix('ana')}/{hexid(11)}"})
        self.assertEqual(self.authorize("ana", "download", [hexid(10)]), [])  # not stored yet
        # commit checks what Storage holds: nothing, then the wrong size, then the right one
        out = self.user("ana", "pbb_ts_commit", p_ids=[hexid(10)])
        self.assertEqual(out["items"][0]["status"], "missing")
        self.put_object("ana", hexid(10), 299)
        self.assertEqual(self.user("ana", "pbb_ts_commit", p_ids=[hexid(10)])["items"][0]["status"], "size_mismatch")
        self.put_object("ana", hexid(10), 300)
        self.assertEqual(self.user("ana", "pbb_ts_commit", p_ids=[hexid(10)])["items"][0]["status"], "stored")
        self.assertEqual(self.user("ana", "pbb_ts_commit", p_ids=[hexid(10)])["items"][0]["status"], "present")
        listed = self.user("ana", "pbb_ts_list", p_since=0)
        mine = [(i["id"], i["state"]) for i in listed["items"] if i["id"] in (hexid(10), hexid(11))]
        self.assertEqual(mine, [(hexid(10), "stored")])  # pending reservations are not listed
        self.assertEqual(json.loads(next(i for i in listed["items"] if i["id"] == hexid(10))["meta"]), {"n": 10})
        again = self.user("ana", "pbb_ts_list", p_since=listed["next"])
        self.assertEqual((again["items"], again["next"], again["more"]), ([], listed["next"], False))
        self.assertEqual(self.authorize("ana", "download", [hexid(10)])[0]["id"], hexid(10))
        self.assertEqual(self.authorize("ana", "upload", [hexid(10)]), [])  # stored objects are immutable
        # an unfinished reservation is begun again with the same content (resume), different content conflicts
        out = self.user("ana", "pbb_ts_begin", p_key_check=check,
                        p_items=[self.item(11, 200), self.item(10, 300), {**self.item(12, 50), "id": hexid(10)}])
        self.assertEqual([i["status"] for i in out["items"]], ["upload", "present", "conflict"])
        self.assertEqual(out["used_bytes"], used + 500)

    def test_caps_of_the_account_and_the_project(self):
        check = self.enable("bia", cap=1000)
        out = self.user("bia", "pbb_ts_begin", p_key_check=check,
                        p_items=[self.item(20, 600), self.item(21, 600), self.item(22, 400)])
        self.assertEqual([i["status"] for i in out["items"]], ["upload", "quota", "upload"])
        self.sql("update pbb.ts_config set max_object_bytes = 100")
        try:
            out = self.user("bia", "pbb_ts_begin", p_key_check=check, p_items=[self.item(23, 101)])
            self.assertEqual(out["items"][0]["status"], "too_large")
        finally:
            self.sql("update pbb.ts_config set max_object_bytes = 104857600")
        self.call("pbb_admin_ts_set_cap", **self.admin_params(), p_username="bia", p_cap_bytes=10 ** 9)
        used = int(self.sql("select pbb.ts_project_used()"))
        self.sql(f"update pbb.ts_config set project_cap_bytes = {used + 50}")
        try:
            out = self.user("bia", "pbb_ts_begin", p_key_check=check, p_items=[self.item(24, 60), self.item(25, 40)])
            self.assertEqual([i["status"] for i in out["items"]], ["quota", "upload"])
            self.assertEqual(self.user("bia", "pbb_ts_status")["project_room_bytes"], 10)
        finally:
            self.sql("update pbb.ts_config set project_cap_bytes = 100000000000")
        # turning the account off keeps what is stored and accepts nothing new
        self.call("pbb_admin_ts_set_cap", **self.admin_params(), p_username="bia", p_cap_bytes=0)
        self.assertEqual(self.user("bia", "pbb_ts_begin", p_key_check=check, p_items=[self.item(26)])["code"],
                         "not_enabled")
        self.assertGreater(int(self.sql("select count(*) from pbb.ts_object o join pbb.users u on u.id = o.user_id "
                                        "where u.username = 'bia'")), 0)
        self.call("pbb_admin_ts_set_cap", **self.admin_params(), p_username="bia", p_cap_bytes=10 ** 6)
        usage = self.call("pbb_admin_ts_usage", **self.admin_params())
        self.assertIn("bia", {a["username"] for a in usage["accounts"]})

    def test_key_tag_is_never_replaced(self):
        check = self.enable("caio")
        out = self.user("caio", "pbb_ts_init", p_key_check="another-key-tag-1234")
        self.assertEqual((out["ok"], out["code"]), (False, "key_mismatch"))
        out = self.user("caio", "pbb_ts_begin", p_key_check="another-key-tag-1234", p_items=[self.item(30)])
        self.assertEqual(out["code"], "key_mismatch")
        self.assertEqual(self.user("caio", "pbb_ts_status")["key_check"], check)

    def test_accounts_are_isolated(self):
        ana, bia = self.enable("ana"), self.enable("bia")
        self.store("ana", ana, self.item(40, 100))
        ids = [hexid(40)]
        for op in ("upload", "download", "purge"):
            self.assertEqual(self.authorize("bia", op, ids), [], op)
        self.assertEqual(self.user("bia", "pbb_ts_commit", p_ids=ids)["items"][0]["status"], "unknown")
        self.assertEqual(self.user("bia", "pbb_ts_mark", p_ids=ids, p_state="superseded")["count"], 0)
        self.assertEqual(self.user("bia", "pbb_ts_retire", p_ids=ids, p_reason="user")["count"], 0)
        self.assertNotIn(hexid(40), {i["id"] for i in self.user("bia", "pbb_ts_list", p_since=0)["items"]})
        self.assertEqual(self.call("pbb_ts_purged", role="service_role", **self.users["bia"], p_ids=ids)["count"], 0)
        # the same id in Bia's account is her own row under her own prefix; it never reaches Ana's object
        self.store("bia", bia, self.item(40, 100))
        self.assertNotEqual(self.prefix("ana"), self.prefix("bia"))
        self.assertEqual(self.authorize("bia", "download", ids)[0]["path"], f"{self.prefix('bia')}/{hexid(40)}")
        self.assertEqual(self.sql(f"select state from pbb.ts_object o join pbb.users u on u.id = o.user_id "
                                  f"where u.username = 'ana' and object_id = {base.lit(hexid(40))}"), "stored")

    def test_retire_grace_purge_and_tombstone(self):
        check = self.enable("ana")
        self.store("ana", check, self.item(50, 70), self.item(51, 30))
        used = self.user("ana", "pbb_ts_status")["used_bytes"]
        self.assertEqual(self.user("ana", "pbb_ts_mark", p_ids=[hexid(50)], p_state="superseded")["count"], 1)
        self.raises("22023", "pbb_ts_retire", **self.users["ana"], p_ids=[hexid(50)], p_reason="because")
        self.assertEqual(self.user("ana", "pbb_ts_retire", p_ids=[hexid(50), hexid(51)],
                                   p_reason="superseded")["count"], 2)
        self.assertEqual(self.user("ana", "pbb_ts_unretire", p_ids=[hexid(51)])["count"], 1)  # undo within grace
        self.assertEqual(self.sql(f"select state from pbb.ts_object where object_id = {base.lit(hexid(51))} "
                                  f"and user_id = (select id from pbb.users where username = 'ana')"), "stored")
        self.assertEqual(self.authorize("ana", "purge", [hexid(50)]), [])  # grace period not over
        self.assertEqual(self.authorize("ana", "download", [hexid(50)])[0]["id"], hexid(50))  # still restorable
        self.sql(f"update pbb.ts_object set retired_at = now() - interval '8 days' where object_id = {base.lit(hexid(50))}")
        self.assertEqual([p["id"] for p in self.authorize("ana", "purge", [hexid(50), hexid(51)])], [hexid(50)])
        # the row becomes a tombstone only once Storage no longer has the object
        purged = lambda: self.call("pbb_ts_purged", role="service_role", **self.users["ana"], p_ids=[hexid(50)])
        self.assertEqual(purged()["count"], 0)
        self.drop_object("ana", hexid(50))
        self.assertEqual(purged()["count"], 1)
        self.assertEqual(self.user("ana", "pbb_ts_status")["used_bytes"], used - 70)
        tomb = [i for i in self.user("ana", "pbb_ts_list", p_since=0)["items"] if i["id"] == hexid(50)]
        self.assertEqual(tomb[0]["state"], "deleted")
        self.assertNotEqual(self.sql("select count(*) from pbb.auth_events where action in ('ts_retire', 'ts_purge', "
                                     "'ts_purged') and username = 'ana'"), "0")

    def test_daily_retirement_limit(self):
        check = self.enable("caio")
        self.store("caio", check, self.item(60), self.item(61), self.item(62))
        self.sql("update pbb.ts_config set retire_daily_max = 2")
        try:
            out = self.user("caio", "pbb_ts_retire", p_ids=[hexid(60), hexid(61), hexid(62)], p_reason="user")
            self.assertEqual((out["ok"], out["code"]), (False, "retire_limit"))
            self.assertEqual(self.sql("select count(*) from pbb.ts_object where state = 'retiring' and user_id = "
                                      "(select id from pbb.users where username = 'caio')"), "0")
        finally:
            self.sql("update pbb.ts_config set retire_daily_max = 200")

    def test_hostile_caller_with_the_publishable_key(self):
        self.enable("ana")
        for fn, params in (("pbb_ts_authorize", {"p_op": "download", "p_ids": [hexid(40)]}),
                           ("pbb_ts_purged", {"p_ids": [hexid(40)]})):
            for role in ("anon", "authenticated"):
                with self.subTest(fn=fn, role=role):
                    self.raises("42501", fn, role=role, **self.users["ana"], **params)
        for table in ("ts_config", "ts_account", "ts_object"):
            with self.subTest(table=table), self.assertRaises(base.SqlError) as cm:
                CLUSTER.run(f"set role anon;\nselect count(*) from pbb.{table};", db=self.db)
            self.assertEqual(cm.exception.state, "42501")
        # a private bucket: anon sees no object rows even though they exist
        self.assertNotEqual(self.sql("select count(*) from storage.objects"), "0")
        self.assertEqual(CLUSTER.run("set role anon;\nselect count(*) from storage.objects;", db=self.db), "0")
        bad = {**self.users["ana"], "p_token": "0" * 64}
        for fn, params in (("pbb_ts_status", {}), ("pbb_ts_init", {"p_key_check": "x" * 20}),
                           ("pbb_ts_begin", {"p_key_check": "x" * 20, "p_items": [self.item(70)]}),
                           ("pbb_ts_commit", {"p_ids": [hexid(70)]}), ("pbb_ts_list", {}),
                           ("pbb_ts_mark", {"p_ids": [hexid(70)], "p_state": "stored"}),
                           ("pbb_ts_retire", {"p_ids": [hexid(70)], "p_reason": "user"}),
                           ("pbb_ts_unretire", {"p_ids": [hexid(70)]})):
            with self.subTest(fn=fn):
                self.raises("28000", fn, **bad, **params)
                self.raises("42501", fn, role="authenticated", **self.users["ana"], **params)
        for fn, params in (("pbb_admin_ts_set_cap", {"p_username": "ana", "p_cap_bytes": 10 ** 12}),
                           ("pbb_admin_ts_usage", {})):
            with self.subTest(fn=fn):
                s = self.users["ana"]
                self.raises("42501", fn, p_admin="ana", p_device=s["p_device"], p_token=s["p_token"], **params)
        for bad_ids in ([], ["../" + "0" * 29], [hexid(1).upper()], [hexid(i) for i in range(65)]):
            with self.subTest(ids=bad_ids):
                self.raises("22023", "pbb_ts_commit", **self.users["ana"], p_ids=bad_ids)

    def test_grants_and_definers(self):
        rows = self.sql(r"""
            select string_agg(format('%s %s %s %s %s %s', p.proname, has_function_privilege('anon', p.oid, 'execute'),
                   has_function_privilege('authenticated', p.oid, 'execute'),
                   has_function_privilege('service_role', p.oid, 'execute'), p.prosecdef,
                   coalesce('search_path=""' = any(p.proconfig), false)), E'\n' order by p.proname)
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'public' and (p.proname like 'pbb\_ts\_%' or p.proname like 'pbb\_admin\_ts\_%')"""
                        ).splitlines()
        self.assertEqual(len(rows), 12)
        for row in rows:
            name = row.split()[0]
            want = " f f t t t" if name in ("pbb_ts_authorize", "pbb_ts_purged") else " t f t t t"
            self.assertTrue(row.endswith(want), row)
        helpers = self.sql(r"""
            select count(*) filter (where has_function_privilege('anon', p.oid, 'execute')
                                       or has_function_privilege('authenticated', p.oid, 'execute')
                                       or not coalesce('search_path=""' = any(p.proconfig), false)) || ' ' || count(*)
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'pbb' and p.proname like 'ts\_%'""")
        self.assertEqual(helpers, "0 7")
        rls = self.sql("select count(*) filter (where not c.relrowsecurity) || ' ' || count(*) from pg_class c "
                       "join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'pbb' and c.relkind = 'r' "
                       "and c.relname like 'ts\\_%'")
        self.assertEqual(rls, "0 3")


class Rollback(Case):
    db = "tsmirror_down"

    @classmethod
    def setUpClass(cls):
        CLUSTER.create_supabase_db(cls.db)
        CLUSTER.run(STORAGE, db=cls.db)
        for path in BEFORE:
            CLUSTER.apply(path, cls.db)

    def test_rollback_removes_exactly_the_mirror(self):
        before = json.loads(self.sql(base.CATALOG_SNAPSHOT))
        CLUSTER.apply(MIRROR, self.db)
        key = self.call("pbb_bootstrap_admin", p_username="root1")["key"]
        type(self).admin = self._login("root1", key, "r")
        type(self).users = {"root1": self.admin}
        self.enable("root1")
        CLUSTER.apply(MIRROR_DOWN, self.db)
        after = json.loads(self.sql(base.CATALOG_SNAPSHOT))
        self.assertEqual(after, before)
        self.assertEqual(self.sql("select count(*) from pg_class where relname = 'ts_seq'"), "0")
        self.assertEqual(self.sql("select count(*) from storage.objects"), "0")  # Storage itself is never touched


if __name__ == "__main__":
    unittest.main()
