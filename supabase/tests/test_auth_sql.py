"""Contas v2 (docs/auth-v2.md) against a throwaway PostgreSQL cluster that emulates the Supabase project.

The cluster gets the Supabase roles (anon, authenticated, service_role), the extensions schema with pgcrypto and the
default privileges Supabase gives the postgres role in public; migrations run as a non-superuser postgres, as on the
hosted project. The migrations already in production are applied first, then a production-like state (bootstrap
administrator, activated computers, vault items) is created with the old functions, then v2. Calls go through the
anon role, as PostgREST does with the publishable key.

Run: python3 -m unittest discover -s supabase/tests -v   (skipped when the PostgreSQL binaries are missing)
"""

import hashlib
import json
import os
import pwd
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

PG_BIN = Path(os.environ.get("PBB_PG_BIN", "/usr/lib/postgresql/16/bin"))
ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "migrations" / "20261102180357_pbb_auth_v2.sql"
ROLLBACK = ROOT / "rollback" / "20261102180357_pbb_auth_v2_down.sql"
LEGACY = sorted(p for p in (ROOT / "migrations").glob("*.sql") if p.name < V2.name)
LATER = sorted(p for p in (ROOT / "migrations").glob("*.sql") if p.name > V2.name)
DATA_SYNC = ROOT / "migrations" / "20261123180000_pbb_data_sync.sql"
KEY_RE = re.compile(r"^PBB(-[0-9ABCDEFGHJKMNPQRSTVWXYZ]{5}){4}$")
PASSWORD = "cavalo correto 42"

ROLES = """
create role postgres login createrole createdb bypassrls;
create role anon nologin noinherit;
create role authenticated nologin noinherit;
create role service_role nologin noinherit bypassrls;
"""

# Per database: what a new Supabase project has before any migration of ours.
SUPABASE_DB = """
alter database {db} owner to postgres;
create schema extensions;
grant usage on schema extensions to postgres, anon, authenticated, service_role;
create extension pgcrypto with schema extensions;
grant all on schema public to postgres;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges for role postgres in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges for role postgres in schema public grant all on functions to anon, authenticated, service_role;
alter default privileges for role postgres in schema public grant all on sequences to anon, authenticated, service_role;
"""

# Everything the rollback must put back as it was: function bodies and grants, columns, indexes, constraints, RLS.
CATALOG_SNAPSHOT = r"""
select json_build_object(
  'functions', (select json_agg(json_build_object('fn', p.oid::regprocedure::text, 'src', md5(p.prosrc),
                  'acl', p.proacl::text, 'definer', p.prosecdef, 'config', p.proconfig) order by p.oid::regprocedure::text)
                  from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                 where n.nspname = 'pbb' or (n.nspname = 'public' and p.proname like 'pbb\_%')),
  'columns', (select json_agg(table_name || '.' || column_name || ':' || data_type || ':' || is_nullable || ':'
                  || coalesce(column_default, '') order by table_name, ordinal_position)
                from information_schema.columns where table_schema = 'pbb'),
  'indexes', (select json_agg(indexdef order by indexname) from pg_indexes where schemaname = 'pbb'),
  'constraints', (select json_agg(conname || ':' || pg_get_constraintdef(c.oid) order by conname)
                    from pg_constraint c join pg_namespace n on n.oid = c.connamespace where n.nspname = 'pbb'),
  'tables', (select json_agg(c.relname || ':' || c.relrowsecurity || ':' || coalesce(c.relacl::text, '') order by c.relname)
               from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'pbb' and c.relkind = 'r'))
"""


class SqlError(Exception):
    def __init__(self, state: str, message: str, detail: str | None):
        super().__init__(f"{state}: {message}")
        self.state, self.message, self.detail = state, message, detail


def device(name: str) -> str:
    return hashlib.sha256(f"test|{name}".encode()).hexdigest()


def lit(value) -> str:
    """SQL literal for a Python value (dict/list become json)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (dict, list)):
        return lit(json.dumps(value)) + "::json"
    return "'" + str(value).replace("'", "''") + "'"


def call_sql(fn: str, params: dict) -> str:
    args = ", ".join(f"{k} => {lit(v)}" for k, v in params.items())
    return f"select public.{fn}({args});"


def _server_prefix() -> list[str] | None:
    """initdb and postgres refuse to run as root: use the postgres OS account then (None = cannot run here)."""
    if os.geteuid() != 0:
        return []
    try:
        pwd.getpwnam("postgres")
    except KeyError:
        return None
    return ["runuser", "-u", "postgres", "--"] if shutil.which("runuser") else None


class Cluster:
    """A temporary PostgreSQL cluster listening only on a Unix socket in its own directory."""

    def __init__(self):
        base = tempfile.gettempdir()
        self.dir = tempfile.mkdtemp(prefix="pbb-sql-", dir=base if len(base) < 60 else "/tmp")  # socket path limit
        self.prefix = _server_prefix()
        if os.geteuid() == 0:
            pw = pwd.getpwnam("postgres")
            os.chown(self.dir, pw.pw_uid, pw.pw_gid)
        self.data = os.path.join(self.dir, "data")

    def _server(self, *args: str) -> None:
        subprocess.run([*self.prefix, *args], check=True, capture_output=True, text=True)

    def start(self) -> None:
        self._server(str(PG_BIN / "initdb"), "-D", self.data, "-A", "trust", "-U", "supabase_admin", "-E", "UTF8",
                     "--locale=C")
        opts = f"-k {self.dir} -p 5432 -c listen_addresses='' -c fsync=off -c max_connections=40"
        self._server(str(PG_BIN / "pg_ctl"), "-D", self.data, "-l", os.path.join(self.dir, "log"), "-o", opts, "-w",
                     "start")

    def stop(self) -> None:
        try:
            self._server(str(PG_BIN / "pg_ctl"), "-D", self.data, "-m", "immediate", "-w", "stop")
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)

    def psql_cmd(self, user: str = "supabase_admin", db: str = "postgres", *extra: str) -> list[str]:
        return [str(PG_BIN / "psql"), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose",
                "-h", self.dir, "-p", "5432", "-U", user, "-d", db, *extra]

    def run(self, sql: str, user: str = "supabase_admin", db: str = "postgres") -> str:
        """Run a script; returns stdout, raises SqlError with SQLSTATE, message and detail of the first error."""
        p = subprocess.run(self.psql_cmd(user, db), input=sql, capture_output=True, text=True,
                           env={**os.environ, "PGCLIENTENCODING": "UTF8", "PGTZ": "UTC"})
        if p.returncode:
            m = re.search(r"ERROR:\s+([0-9A-Z]{5}): (.*)", p.stderr)
            d = re.search(r"DETAIL:\s+(.*)", p.stderr)
            if not m:
                raise RuntimeError(p.stderr)
            raise SqlError(m.group(1), m.group(2).strip(), d.group(1).strip() if d else None)
        return p.stdout.strip()

    def apply(self, path: Path, db: str = "postgres") -> None:
        p = subprocess.run(self.psql_cmd("postgres", db, "-1", "-f", str(path)), capture_output=True, text=True)
        if p.returncode:
            raise RuntimeError(f"{path.name}: {p.stderr}")

    def create_supabase_db(self, db: str) -> None:
        if db != "postgres":
            self.run(f"create database {db};")
        self.run(SUPABASE_DB.format(db=db), db=db)


CLUSTER: Cluster | None = None


def setUpModule():
    global CLUSTER
    if not (PG_BIN / "initdb").exists() or _server_prefix() is None:
        raise unittest.SkipTest(f"PostgreSQL binaries not usable here ({PG_BIN})")
    probe = subprocess.run([str(PG_BIN / "pg_config"), "--sharedir"], capture_output=True, text=True)
    if not (Path(probe.stdout.strip()) / "extension" / "pgcrypto.control").exists():
        raise unittest.SkipTest("pgcrypto is not installed")
    CLUSTER = Cluster()
    CLUSTER.start()
    CLUSTER.run(ROLES)


def tearDownModule():
    if CLUSTER:
        CLUSTER.stop()


class DbCase(unittest.TestCase):
    db = "postgres"

    @classmethod
    def call(cls, fn: str, **params):
        """A pbb_* call as PostgREST makes it with the publishable key (role anon)."""
        out = CLUSTER.run("set role anon;\n" + call_sql(fn, params), db=cls.db)
        return json.loads(out)

    @classmethod
    def sql(cls, query: str) -> str:
        return CLUSTER.run(query, db=cls.db)

    def refused(self, out: dict, code: str) -> dict:
        self.assertIs(out.get("ok"), False, out)
        self.assertEqual(out.get("code"), code, out)
        self.assertTrue(out.get("error"), out)
        return out

    def raises(self, state: str, fn: str, **params) -> SqlError:
        with self.assertRaises(SqlError) as cm:
            self.call(fn, **params)
        self.assertEqual(cm.exception.state, state, cm.exception)
        return cm.exception


class AuthV2(DbCase):
    @classmethod
    def setUpClass(cls):
        CLUSTER.create_supabase_db(cls.db)
        for path in LEGACY:
            CLUSTER.apply(path, cls.db)
        cls._production_state()
        CLUSTER.apply(V2, cls.db)

    @classmethod
    def _production_state(cls):
        """What production looks like today, created with the pre-v2 functions."""
        cls.admin = "Chefe"
        cls.admin_key = cls.call("pbb_bootstrap_admin", p_username=cls.admin, p_display="Administrador")["key"]
        cls.admin_tokens = {}
        for name in ("A1", "A2"):
            out = cls.call("pbb_activate", p_username=cls.admin, p_key=cls.admin_key, p_device=device(name), p_label=name)
            cls.admin_tokens[name] = out["token"]
        cls.legacy = {}
        for user in ("bob", "carla"):
            key = cls.admin_call("pbb_admin_create_user", p_username=user)["key"]
            tokens = {}
            for name in (f"{user}-1", f"{user}-2"):
                tokens[name] = cls.call("pbb_activate", p_username=user, p_key=key, p_device=device(name))["token"]
            cls.call("pbb_vault_put", p_username=user, p_device=device(f"{user}-1"), p_token=tokens[f"{user}-1"],
                     p_check=f"check-tag-{user}-old", p_items=[{"name": "BRAPI_TOKEN", "blob": "c" * 24},
                                                              {"name": "FRED_KEY", "blob": "d" * 24}])
            cls.legacy[user] = {"key": key, "tokens": tokens}
        cls.call("pbb_vault_put", p_username=cls.admin, p_device=device("A2"), p_token=cls.admin_tokens["A2"],
                 p_check="check-tag-admin-0", p_items=[{"name": "ANTHROPIC_KEY", "blob": "e" * 32}])

    # ------------------------------------------------------------------ helpers

    @classmethod
    def admin_call(cls, fn: str, **params):
        """Admin functions with the administrator's session on computer A2 (never re-activated by any test)."""
        return cls.call(fn, p_admin=cls.admin, p_device=device("A2"), p_token=cls.admin_tokens["A2"], **params)

    def new_key(self, days: int = 30, **params) -> str:
        return self.admin_call("pbb_admin_create_keys", p_days=days, **params)["keys"][0]["key"]

    def signup(self, username: str, days: int = 30, password: str = PASSWORD, dev: str | None = None) -> dict:
        out = self.call("pbb_signup", p_username=username, p_password=password, p_activation_key=self.new_key(days),
                        p_device=device(dev or username), p_label="teste", p_display=username.title())
        self.assertIs(out.get("ok"), True, out)
        return out

    def check(self, username: str, token: str, dev: str | None = None) -> dict:
        return self.call("pbb_check", p_username=username, p_device=device(dev or username), p_token=token)

    def key_status(self, hint: str) -> str:
        items = self.admin_call("pbb_admin_list_keys")["items"]
        return next(k["status"] for k in items if k["hint"] == hint)

    def failures(self, username: str) -> int:
        return int(self.sql(f"select count(*) from pbb.auth_events where lower(username) = lower({lit(username)}) "
                            "and not ok"))

    # ------------------------------------------------------------------ existing accounts keep working

    def test_legacy_admin_signs_in_with_old_key(self):
        messy = " " + self.admin_key.lower().replace("-", " - ") + " "
        out = self.call("pbb_activate", p_username="chefe", p_key=messy, p_device=device("A1"), p_label="A1")
        self.assertIs(out["ok"], True, out)
        self.assertEqual((out["username"], out["role"], out["pw_kind"]), ("Chefe", "admin", "key"))
        self.assertIsNone(out["license_expires_at"])
        self.assertIsNone(out["days_left"])
        self.assertIs(out["must_change_password"], False)
        out = self.call("pbb_login", p_username="Chefe", p_password=self.admin_key, p_device=device("A1"))
        self.assertIs(out["ok"], True, out)
        self.assertRegex(out["token"], r"^[0-9a-f]{64}$")
        # The first v2 sign-in moves the pre-v2 cost-10 hash to cost 12; the same key keeps working.
        self.assertEqual(self.sql("select left(key_hash, 7) from pbb.users where username = 'Chefe'"), "$2a$12$")
        self.assertIs(self.call("pbb_login", p_username="Chefe", p_password=self.admin_key, p_device=device("A1"))["ok"],
                      True)

    def test_existing_sessions_survive_upgrade(self):
        info = self.call("pbb_check", p_username="Chefe", p_device=device("A2"), p_token=self.admin_tokens["A2"])
        self.assertEqual((info["ok"], info["role"], info["pw_kind"]), (True, "admin", "key"))
        self.assertIsNone(info["license_expires_at"])
        self.assertIs(info["must_change_password"], False)
        carla = self.legacy["carla"]
        for name, token in carla["tokens"].items():
            self.assertEqual(self.call("pbb_check", p_username="carla", p_device=device(name), p_token=token)["role"],
                             "user")

    def test_vault_opens_after_upgrade(self):
        out = self.call("pbb_vault_get", p_username="Chefe", p_device=device("A2"), p_token=self.admin_tokens["A2"])
        self.assertEqual(out["check"], "check-tag-admin-0")
        self.assertEqual([(i["name"], i["blob"]) for i in out["items"]], [("ANTHROPIC_KEY", "e" * 32)])

    def test_status_announces_signup(self):
        out = self.call("pbb_status")
        self.assertIs(out["has_users"], True)
        self.assertIs(out["signup"], True)

    # ------------------------------------------------------------------ activation keys

    def test_admin_creates_lists_and_revokes_keys(self):
        out = self.admin_call("pbb_admin_create_keys", p_days=90, p_count=3, p_note="lote teste", p_valid_days=10,
                              p_purpose="any")
        keys = out["keys"]
        self.assertEqual(len(keys), 3)
        for k in keys:
            self.assertRegex(k["key"], KEY_RE)
            self.assertEqual((k["hint"], k["days"], k["purpose"]), (k["key"][-4:], 90, "any"))
            self.assertIsNotNone(k["valid_until"])
        # Only the SHA-256 of the normalised key is stored.
        stored = self.sql("select key_hash || ' ' || key_hint from pbb.activation_keys where id = %d" % keys[0]["id"])
        plain = keys[0]["key"].replace("-", "")[3:]
        self.assertEqual(stored, hashlib.sha256(plain.encode()).hexdigest() + " " + plain[-4:])
        listed = {k["id"]: k for k in self.admin_call("pbb_admin_list_keys")["items"]}
        self.assertEqual({listed[k["id"]]["status"] for k in keys}, {"disponivel"})
        self.assertEqual(listed[keys[0]["id"]]["note"], "lote teste")
        self.assertEqual(self.admin_call("pbb_admin_revoke_key", p_key_id=keys[0]["id"]), {"ok": True})
        self.assertEqual(self.key_status(keys[0]["hint"]), "revogada")
        with self.assertRaises(SqlError):
            self.admin_call("pbb_admin_revoke_key", p_key_id=keys[0]["id"])
        for bad in ({"p_days": 0}, {"p_days": 30, "p_count": 101}, {"p_days": 30, "p_purpose": "x"}):
            with self.assertRaises(SqlError) as cm:
                self.admin_call("pbb_admin_create_keys", **bad)
            self.assertEqual(cm.exception.state, "22023")

    def test_key_normalisation(self):
        self.assertEqual(self.sql("select pbb.norm_activation_key(' pbb-abcde fghjk_mnpqr.stvwx ')"),
                         "ABCDEFGHJKMNPQRSTVWX")
        self.assertEqual(self.sql("select pbb.norm_activation_key('PBB-OILo1-00000-00000-00000')"),
                         "01101000000000000000")
        # A key that itself starts with PBB keeps those characters when typed without the prefix.
        self.assertEqual(self.sql("select pbb.norm_activation_key('PBBXY-00000-00000-00000')"), "PBBXY000000000000000")

    def test_signup_with_key_creates_licensed_account(self):
        key = self.new_key(30)
        typed = key.lower().replace("pbb-", "").replace("-", " ")
        out = self.call("pbb_signup", p_username="Carol", p_password=PASSWORD, p_activation_key=typed,
                        p_device=device("carol"), p_label="notebook", p_display="Carol Lima")
        self.assertIs(out["ok"], True, out)
        self.assertEqual((out["username"], out["display_name"], out["role"], out["pw_kind"]),
                         ("Carol", "Carol Lima", "user", "password"))
        self.assertEqual(out["days_left"], 30)
        self.assertIs(out["must_change_password"], False)
        drift = self.sql("select abs(extract(epoch from license_expires_at - (now() + interval '30 days')))::int < 60 "
                         "from pbb.users where username = 'Carol'")
        self.assertEqual(drift, "t")
        self.assertEqual(self.check("Carol", out["token"], "carol")["days_left"], 30)
        self.assertEqual(self.key_status(key[-4:]), "usada")
        listed = next(k for k in self.admin_call("pbb_admin_list_keys")["items"] if k["hint"] == key[-4:])
        self.assertEqual(listed["redeemed_by"], "Carol")
        self.assertEqual(self.sql("select kind || ' ' || days || ' ' || (expires_before is null) from pbb.redemptions r "
                                  "join pbb.users u on u.id = r.user_id where u.username = 'Carol'"), "signup 30 true")
        # The password is compared exactly, and no part of it is kept as a hint.
        self.assertIs(self.call("pbb_login", p_username="carol", p_password=PASSWORD, p_device=device("carol"))["ok"],
                      True)
        self.refused(self.call("pbb_login", p_username="carol", p_password=PASSWORD.upper(), p_device=device("carol")),
                     "bad_credentials")
        self.assertEqual(self.sql("select key_hint from pbb.users where username = 'Carol'"), "")

    def test_key_cannot_be_reused(self):
        key = self.new_key()
        first = self.call("pbb_signup", p_username="dan1", p_password=PASSWORD, p_activation_key=key,
                          p_device=device("dan1"))
        self.assertIs(first["ok"], True, first)
        again = self.call("pbb_signup", p_username="dan2", p_password=PASSWORD, p_activation_key=key,
                          p_device=device("dan2"))
        self.refused(again, "key_used")
        self.assertEqual(self.sql("select count(*) from pbb.users where username = 'dan2'"), "0")

    def test_concurrent_signups_with_one_key(self):
        """Two computers race for the same key: one account is created, the other gets key_used."""
        key = self.new_key()
        key_id = self.sql(f"select id from pbb.activation_keys where key_hash = pbb.activation_key_hash({lit(key)})")
        results = {}

        def race(name):
            results[name] = self.call("pbb_signup", p_username=name, p_password=PASSWORD, p_activation_key=key,
                                      p_device=device(name))

        # A third session holds the key's row lock until both signups are queued on it, then lets them go together.
        with subprocess.Popen(CLUSTER.psql_cmd(db=self.db), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as holder:
            holder.stdin.write(f"begin;\nselect 'held' from pbb.activation_keys where id = {key_id} for update;\n")
            holder.stdin.flush()
            self.assertEqual(holder.stdout.readline().strip(), "held")
            threads = [threading.Thread(target=race, args=(n,)) for n in ("racer1", "racer2")]
            for t in threads:
                t.start()
            deadline = time.time() + 30
            while self.sql("select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
                           "and query like 'select public.pbb_signup%'") != "2":
                self.assertLess(time.time(), deadline, "signups never queued on the key's row lock")
                time.sleep(0.05)
            holder.communicate("commit;\n", timeout=30)
        for t in threads:
            t.join(timeout=30)
        outcomes = sorted(r.get("code") or "ok" for r in results.values())
        self.assertEqual(outcomes, ["key_used", "ok"], results)
        self.assertEqual(self.sql("select count(*) from pbb.users where username like 'racer%'"), "1")
        self.assertEqual(self.sql(f"select count(*) from pbb.redemptions where key_id = {key_id}"), "1")

    def test_unusable_keys_are_refused(self):
        def attempt(key, name):
            return self.call("pbb_signup", p_username=name, p_password=PASSWORD, p_activation_key=key,
                             p_device=device("keys-" + name))

        revoked = self.admin_call("pbb_admin_create_keys", p_days=30)["keys"][0]
        self.admin_call("pbb_admin_revoke_key", p_key_id=revoked["id"])
        self.refused(attempt(revoked["key"], "kr1"), "key_revoked")
        expired = self.admin_call("pbb_admin_create_keys", p_days=30, p_valid_days=1)["keys"][0]
        self.sql(f"update pbb.activation_keys set valid_until = now() - interval '1 second' where id = {expired['id']}")
        self.refused(attempt(expired["key"], "kr2"), "key_expired")
        self.assertEqual(self.key_status(expired["hint"]), "vencida")
        self.refused(attempt("PBB-00000-00000-00000-00000", "kr3"), "invalid_key")
        self.refused(attempt("", "kr4"), "invalid_key")
        renewal_only = self.new_key(30, p_purpose="renewal")
        out = self.refused(attempt(renewal_only, "kr5"), "invalid_key")
        self.assertIn("renovar", out["error"])
        self.assertEqual(self.key_status(renewal_only[-4:]), "disponivel")
        self.assertEqual(self.sql("select count(*) from pbb.users where username like 'kr_'"), "0")
        used = self.new_key()
        attempt(used, "kr6")
        used_id = self.sql(f"select id from pbb.activation_keys where key_hash = pbb.activation_key_hash({lit(used)})")
        with self.assertRaises(SqlError):
            self.admin_call("pbb_admin_revoke_key", p_key_id=int(used_id))

    def test_signup_validates_username_and_password(self):
        key = self.new_key()

        def attempt(username, password, dev="val"):
            return self.call("pbb_signup", p_username=username, p_password=password, p_activation_key=key,
                             p_device=device(dev))

        for bad in ("ab", "nome com espaço", "x" * 33, "ação"):
            self.refused(attempt(bad, PASSWORD), "invalid_username")
        accented = "çãéõ" * 9  # 36 letters, 72 bytes: the bcrypt limit
        for weak in ("curta", accented + "ç", "Valentina99", "aaaaaaaaaaaa", "a" * 73):
            self.refused(attempt("valentina99", weak), "weak_password")
        self.refused(attempt("CHEFE", PASSWORD), "username_taken")
        self.assertEqual(self.key_status(key[-4:]), "disponivel")
        self.refused(self.call("pbb_signup", p_username="val", p_password=PASSWORD, p_activation_key=key,
                               p_device="not-a-device"), "invalid_device")
        self.assertIs(attempt("valentina", accented)["ok"], True)
        self.assertIs(self.call("pbb_login", p_username="valentina", p_password=accented, p_device=device("val"))["ok"],
                      True)

    # ------------------------------------------------------------------ sign-in protections

    def test_wrong_password_gets_the_generic_answer(self):
        self.signup("wanda")
        wrong = self.refused(self.call("pbb_login", p_username="wanda", p_password="errada errada 1",
                                       p_device=device("wanda")), "bad_credentials")
        unknown = self.refused(self.call("pbb_login", p_username="ninguem", p_password=PASSWORD,
                                         p_device=device("wanda")), "bad_credentials")
        self.assertEqual(wrong["error"], unknown["error"])
        self.assertEqual(wrong["error"], "usuário ou senha inválidos")
        self.assertEqual(set(wrong), {"ok", "code", "error"})

    def test_eight_failures_lock_the_account(self):
        self.signup("erin")
        for _ in range(8):
            self.refused(self.call("pbb_login", p_username="erin", p_password="tentativa errada",
                                   p_device=device("erin")), "bad_credentials")
        self.assertEqual(self.failures("erin"), 8)  # the refusals were committed, not rolled back
        self.refused(self.call("pbb_login", p_username="erin", p_password=PASSWORD, p_device=device("erin")), "locked")
        self.refused(self.call("pbb_activate", p_username="ERIN", p_key=PASSWORD, p_device=device("erin")), "locked")
        self.sql("update pbb.auth_events set at = at - interval '16 minutes' where lower(username) = 'erin' and not ok")
        self.assertIs(self.call("pbb_login", p_username="erin", p_password=PASSWORD, p_device=device("erin"))["ok"], True)

    def test_eight_failed_signups_lock_the_computer(self):
        for i in range(8):
            self.refused(self.call("pbb_signup", p_username=f"spam{i}", p_password=PASSWORD,
                                   p_activation_key=f"PBB-{i}0000-00000-00000-00000", p_device=device("spammer")),
                         "invalid_key")
        key = self.new_key()
        self.refused(self.call("pbb_signup", p_username="spam9", p_password=PASSWORD, p_activation_key=key,
                               p_device=device("spammer")), "locked")
        self.assertEqual(self.key_status(key[-4:]), "disponivel")
        ok = self.call("pbb_signup", p_username="spam9", p_password=PASSWORD, p_activation_key=key,
                       p_device=device("other-pc"))
        self.assertIs(ok["ok"], True, ok)

    def test_wrong_secret_costs_the_same_for_every_account(self):
        self.signup("tim")
        # A pre-v2 account whose client stays signed in through pbb_check keeps its cost-10 hash indefinitely.
        key = self.admin_call("pbb_admin_create_user", p_username="velho")["key"]
        self.sql("update pbb.users set key_hash = extensions.crypt(pbb.norm_key(" + lit(key) + "), "
                 "extensions.gen_salt('bf', 10)) where username = 'velho'")

        def elapsed(username):
            out = CLUSTER.run("set role anon;\n\\timing on\n" + call_sql(
                "pbb_login", {"p_username": username, "p_password": "senha errada 123", "p_device": device("tim")}),
                db=self.db)
            return float(re.findall(r"Time: ([0-9.]+) ms", out)[-1])

        names = ("tim", "velho", "fantasma")
        rounds = [{name: elapsed(name) for name in names} for _ in range(5)]  # interleaved: load drift hits all alike
        times = {name: statistics.median(r[name] for r in rounds) for name in names}
        self.assertGreater(min(times.values()), 30, f"bcrypt cost 12 should take tens of milliseconds: {times}")
        self.assertGreater(min(times.values()), 0.85 * max(times.values()), times)
        self.assertEqual(self.sql("select left(key_hash, 7) from pbb.users where username = 'velho'"), "$2a$10$")
        self.assertIs(self.call("pbb_login", p_username="velho", p_password=key, p_device=device("velho"))["ok"], True)

    def test_idle_sessions_expire_after_60_days(self):
        token = self.signup("olga")["token"]
        self.sql("update pbb.devices d set last_seen = now() - interval '59 days' from pbb.users u "
                 "where u.id = d.user_id and u.username = 'olga'")
        self.assertIs(self.check("olga", token)["ok"], True)
        self.sql("update pbb.devices d set last_seen = now() - interval '61 days' from pbb.users u "
                 "where u.id = d.user_id and u.username = 'olga'")
        err = self.raises("28000", "pbb_check", p_username="olga", p_device=device("olga"), p_token=token)
        self.assertEqual((err.message, err.detail), ("sessao invalida", "idle"))

    # ------------------------------------------------------------------ licenses

    def test_expired_license_blocks_sign_in_and_sessions(self):
        token = self.signup("fred")["token"]
        self.sql("update pbb.users set license_expires_at = now() - interval '1 minute' where username = 'fred'")
        for fn, secret in (("pbb_login", {"p_password": PASSWORD}), ("pbb_activate", {"p_key": PASSWORD})):
            out = self.refused(self.call(fn, p_username="fred", p_device=device("fred"), **secret), "license_expired")
            self.assertIsNotNone(out["license_expires_at"])
        err = self.raises("28000", "pbb_check", p_username="fred", p_device=device("fred"), p_token=token)
        self.assertEqual(err.detail, "license_expired")
        self.raises("28000", "pbb_vault_get", p_username="fred", p_device=device("fred"), p_token=token)

    def test_redeem_key_renews_license(self):
        self.signup("gina", days=10)
        out = self.call("pbb_redeem_key", p_username="gina", p_password=PASSWORD, p_activation_key=self.new_key(30),
                        p_device=device("gina"))
        self.assertEqual((out["ok"], out["added_days"], out["days_left"]), (True, 30, 40))
        # Expired: the new days count from now, not from the old expiry.
        self.sql("update pbb.users set license_expires_at = now() - interval '20 days' where username = 'gina'")
        out = self.call("pbb_redeem_key", p_username="gina", p_password=PASSWORD, p_activation_key=self.new_key(5),
                        p_device=device("gina"))
        self.assertEqual((out["added_days"], out["days_left"]), (5, 5))
        self.assertEqual(self.sql("select string_agg(kind || ':' || days, ',' order by r.id) from pbb.redemptions r "
                                  "join pbb.users u on u.id = r.user_id where u.username = 'gina'"),
                         "signup:10,renewal:30,renewal:5")
        self.assertIs(self.call("pbb_login", p_username="gina", p_password=PASSWORD, p_device=device("gina"))["ok"], True)
        signup_only = self.new_key(30, p_purpose="signup")
        self.refused(self.call("pbb_redeem_key", p_username="gina", p_password=PASSWORD, p_activation_key=signup_only,
                               p_device=device("gina")), "invalid_key")
        self.refused(self.call("pbb_redeem_key", p_username="gina", p_password="errada errada", p_activation_key=signup_only,
                               p_device=device("gina")), "bad_credentials")
        self.assertEqual(self.key_status(signup_only[-4:]), "disponivel")

    def test_lifetime_accounts_cannot_redeem(self):
        key = self.new_key(30)
        self.refused(self.call("pbb_redeem_key", p_username="Chefe", p_password=self.admin_key, p_activation_key=key,
                               p_device=device("A1")), "lifetime")
        self.assertEqual(self.key_status(key[-4:]), "disponivel")

    def test_admin_sets_license(self):
        token = self.signup("ivy")["token"]
        out = self.admin_call("pbb_admin_set_license", p_username="IVY", p_expires_at="2030-01-01T00:00:00Z")
        self.assertTrue(out["license_expires_at"].startswith("2030-01-01"))
        self.assertGreater(self.check("ivy", token)["days_left"], 365)
        out = self.admin_call("pbb_admin_set_license", p_username="ivy", p_expires_at=None)
        self.assertIsNone(out["license_expires_at"])
        self.assertIsNone(self.check("ivy", token)["license_expires_at"])
        with self.assertRaises(SqlError) as cm:
            self.admin_call("pbb_admin_set_license", p_username="nao-existe", p_expires_at=None)
        self.assertEqual(cm.exception.state, "22023")

    # ------------------------------------------------------------------ passwords

    def test_change_password_rekeys_vault_atomically(self):
        bob = self.legacy["bob"]
        token, other = bob["tokens"]["bob-1"], bob["tokens"]["bob-2"]
        common = {"p_username": "bob", "p_device": device("bob-1"), "p_token": token}
        new = "uma senha nova 2026"
        vault = {"check": "check-tag-bob-new", "items": [{"name": "BRAPI_TOKEN", "blob": "n" * 30}],
                 "settings": [{"name": "workspaces", "blob": "s" * 40}]}
        # A vault the server rejects aborts the whole change: password, vault and sessions stay as they were.
        broken = {**vault, "items": [{"name": "BRAPI_TOKEN", "blob": "short"}]}
        with self.assertRaises(SqlError):
            self.call("pbb_change_password", **common, p_current=bob["key"], p_new=new, p_vault=broken)
        self.assertEqual(self.call("pbb_vault_get", **common)["check"], "check-tag-bob-old")
        self.refused(self.call("pbb_change_password", **common, p_current="chave errada", p_new=new, p_vault=vault),
                     "bad_credentials")
        self.refused(self.call("pbb_change_password", **common, p_current=bob["key"], p_new="bob", p_vault=vault),
                     "weak_password")
        out = self.call("pbb_change_password", **common, p_current=bob["key"].lower(), p_new=new, p_vault=vault)
        self.assertEqual((out["ok"], out["pw_kind"], out["must_change_password"]), (True, "password", False))
        self.assertNotEqual(out["token"], token)
        self.raises("28000", "pbb_check", **common)
        self.raises("28000", "pbb_check", p_username="bob", p_device=device("bob-2"), p_token=other)
        fresh = {**common, "p_token": out["token"]}
        self.assertEqual(self.call("pbb_check", **fresh)["pw_kind"], "password")
        got = self.call("pbb_vault_get", **fresh)
        self.assertEqual((got["check"], [(i["name"], i["blob"]) for i in got["items"]]),
                         ("check-tag-bob-new", [("BRAPI_TOKEN", "n" * 30)]))
        self.assertEqual([i["name"] for i in self.call("pbb_settings_get", **fresh)["items"]], ["workspaces"])
        self.refused(self.call("pbb_login", p_username="bob", p_password=bob["key"], p_device=device("bob-2")),
                     "bad_credentials")
        self.assertIs(self.call("pbb_login", p_username="bob", p_password=new, p_device=device("bob-2"))["ok"], True)

    def test_admin_reset_password_gives_temporary_password(self):
        first = self.signup("hank")
        mine = {"p_username": "hank", "p_device": device("hank")}
        self.call("pbb_vault_put", **mine, p_token=first["token"], p_check="check-tag-hank-1",
                  p_items=[{"name": "FRED_KEY", "blob": "h" * 20}])
        temp = self.admin_call("pbb_admin_reset_password", p_username="Hank")["temp_password"]
        self.raises("28000", "pbb_check", **mine, p_token=first["token"])
        self.refused(self.call("pbb_login", **mine, p_password=PASSWORD), "bad_credentials")
        out = self.call("pbb_login", **mine, p_password=temp.lower())
        self.assertEqual((out["pw_kind"], out["must_change_password"]), ("key", True))
        out = self.call("pbb_change_password", **mine, p_token=out["token"], p_current=temp, p_new="hank escolheu esta",
                        p_vault=None)
        self.assertIs(out["must_change_password"], False)
        # p_vault null leaves the vault alone (the worker sends null when it cannot open it).
        self.assertEqual(self.call("pbb_vault_get", **mine, p_token=out["token"])["check"], "check-tag-hank-1")

    def test_admin_created_and_recovered_accounts_must_change(self):
        key = self.admin_call("pbb_admin_create_user", p_username="ivo")["key"]
        out = self.call("pbb_login", p_username="ivo", p_password=key, p_device=device("ivo"))
        self.assertEqual((out["pw_kind"], out["must_change_password"], out["license_expires_at"]), ("key", True, None))
        self.sql("insert into pbb.recovery (user_id, code_hash, expires_at) select id, pbb.sha256('codigo-123'), "
                 "now() + interval '1 hour' from pbb.users where username = 'ivo'")
        recovered = self.call("pbb_recover_key", p_username="ivo", p_code="codigo-123")["key"]
        self.raises("28000", "pbb_check", p_username="ivo", p_device=device("ivo"), p_token=out["token"])
        out = self.call("pbb_login", p_username="ivo", p_password=recovered, p_device=device("ivo"))
        self.assertEqual((out["ok"], out["must_change_password"]), (True, True))

    # ------------------------------------------------------------------ settings and release

    def test_settings_get_and_put(self):
        mine = {"p_username": "sara", "p_device": device("sara"), "p_token": self.signup("sara")["token"]}
        self.assertEqual(self.call("pbb_settings_get", **mine)["items"], [])
        out = self.call("pbb_settings_put", **mine, p_items=[{"name": "workspaces", "blob": "w" * 20},
                                                              {"name": "watchlists", "blob": "l" * 20}])
        self.assertEqual(out, {"ok": True, "count": 2})
        self.call("pbb_settings_put", **mine, p_items=[{"name": "workspaces", "blob": "W" * 30},
                                                        {"name": "watchlists", "blob": None}])
        items = self.call("pbb_settings_get", **mine)["items"]
        self.assertEqual([(i["name"], i["blob"]) for i in items], [("workspaces", "W" * 30)])
        with self.assertRaises(SqlError):
            self.call("pbb_settings_put", **mine, p_items=[{"name": "Bad Name", "blob": "x" * 20}])
        with self.assertRaises(SqlError):
            self.call("pbb_settings_put", **mine, p_items={"name": "workspaces"})
        self.raises("28000", "pbb_settings_get", **{**mine, "p_token": "0" * 64})

    def test_app_info_and_release(self):
        before = self.call("pbb_app_info")
        self.assertEqual((before["ok"], before["version"]), (True, None))
        self.admin_call("pbb_admin_set_release", p_version="1.4.0", p_url="https://example.org/PersonalBB-1.4.0.exe",
                        p_notes="Contas v2")
        info = self.call("pbb_app_info")
        self.assertEqual((info["version"], info["url"], info["notes"]),
                         ("1.4.0", "https://example.org/PersonalBB-1.4.0.exe", "Contas v2"))
        self.assertIsNotNone(info["published_at"])
        for bad in ({"p_version": "v1"}, {"p_version": "1.5.0", "p_url": "http://insecure"}):
            with self.assertRaises(SqlError) as cm:
                self.admin_call("pbb_admin_set_release", **bad)
            self.assertEqual(cm.exception.state, "22023")
        self.assertEqual(self.call("pbb_app_info")["version"], "1.4.0")

    # ------------------------------------------------------------------ administration and permissions

    def test_admin_lists_users_and_events(self):
        key = self.new_key(45)
        self.call("pbb_signup", p_username="lia", p_password=PASSWORD, p_activation_key=key, p_device=device("lia"))
        users = {u["username"]: u for u in self.admin_call("pbb_admin_list_users")}
        lia = users["lia"]
        self.assertEqual((lia["pw_kind"], lia["must_change_password"], lia["activation_key_hint"], lia["days_left"]),
                         ("password", False, key[-4:], 45))
        self.assertIsNotNone(lia["last_login"])
        self.assertEqual((users["Chefe"]["pw_kind"], users["Chefe"]["license_expires_at"]), ("key", None))
        events = self.admin_call("pbb_admin_events", p_limit=3)["items"]
        self.assertEqual(len(events), 3)
        self.assertEqual(set(events[0]), {"at", "username", "device", "action", "ok", "reason"})
        self.assertTrue(any(e["action"] == "signup" and e["username"] == "lia" for e in
                            self.admin_call("pbb_admin_events", p_limit=50)["items"]))

    def test_admin_functions_refuse_non_admins(self):
        nora = {"p_admin": "nora", "p_device": device("nora"), "p_token": self.signup("nora")["token"]}
        calls = {"pbb_admin_create_keys": {"p_days": 30}, "pbb_admin_list_keys": {}, "pbb_admin_revoke_key": {"p_key_id": 1},
                 "pbb_admin_set_license": {"p_username": "nora", "p_expires_at": None},
                 "pbb_admin_reset_password": {"p_username": "Chefe"}, "pbb_admin_events": {},
                 "pbb_admin_set_release": {"p_version": "9.9.9"}, "pbb_admin_list_users": {},
                 "pbb_admin_create_user": {"p_username": "intruso"}, "pbb_admin_reset_key": {"p_username": "Chefe"}}
        for fn, params in calls.items():
            with self.subTest(fn=fn):
                self.raises("42501", fn, **nora, **params)
                self.raises("28000", fn, **{**nora, "p_token": "f" * 64}, **params)

    def test_anon_reaches_only_the_entry_points(self):
        tables = self.sql("select string_agg(tablename, ' ') from pg_tables where schemaname = 'pbb'").split()
        self.assertGreaterEqual(len(tables), 10)
        for table in tables:
            with self.subTest(table=table), self.assertRaises(SqlError) as cm:
                CLUSTER.run(f"set role anon;\nselect count(*) from pbb.{table};", db=self.db)
            self.assertEqual(cm.exception.state, "42501")
        for helper in ("pbb.sha256('x')", "pbb.new_activation_key()", "pbb.norm_activation_key('x')",
                       "pbb.reset_secret(gen_random_uuid())", "pbb.locked('Chefe', null)"):
            with self.subTest(helper=helper), self.assertRaises(SqlError) as cm:
                CLUSTER.run(f"set role anon;\nselect {helper};", db=self.db)
            self.assertEqual(cm.exception.state, "42501")
        self.raises("28000", "pbb_admin_list_keys", p_admin="Chefe", p_device=device("A2"), p_token="0" * 64)
        rows = self.sql(r"""
            select string_agg(format('%s %s %s %s %s', p.oid::regprocedure, has_function_privilege('anon', p.oid, 'execute'),
                   has_function_privilege('authenticated', p.oid, 'execute'), p.prosecdef,
                   coalesce('search_path=""' = any(p.proconfig), false)), E'\n')
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'public' and p.proname like 'pbb\_%'""").splitlines()
        self.assertEqual(len(rows), 28)
        for row in rows:
            self.assertTrue(row.endswith(" t f t t"), row)  # anon yes, authenticated no, definer, empty search_path
        helpers = self.sql(r"""
            select count(*) filter (where has_function_privilege('anon', p.oid, 'execute')
                                       or has_function_privilege('authenticated', p.oid, 'execute')
                                       or not coalesce('search_path=""' = any(p.proconfig), false)) || ' ' || count(*)
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'pbb'""")
        self.assertEqual(helpers, "0 24")
        self.assertEqual(self.sql("select has_schema_privilege('anon', 'pbb', 'usage')::text || "
                                  "has_schema_privilege('authenticated', 'pbb', 'usage')::text"), "falsefalse")
        rls = self.sql("select count(*) filter (where not c.relrowsecurity) || ' ' || "
                       "(select count(*) from pg_policies where schemaname = 'pbb') from pg_class c "
                       "join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'pbb' and c.relkind = 'r'")
        self.assertEqual(rls, "0 0")

    def test_pgcrypto_calls_are_schema_qualified(self):
        text = re.sub(r"--[^\n]*", "", V2.read_text())
        self.assertEqual(re.findall(r"(?<!extensions\.)\b(crypt|gen_salt|digest|gen_random_bytes)\(", text), [])


class RollbackV2(DbCase):
    db = "rollback"

    def test_rollback_restores_the_pre_v2_schema(self):
        CLUSTER.create_supabase_db(self.db)
        for path in LEGACY:
            CLUSTER.apply(path, self.db)
        key = self.call("pbb_bootstrap_admin", p_username="root1")["key"]
        before = json.loads(self.sql(CATALOG_SNAPSHOT))
        CLUSTER.apply(V2, self.db)
        root = self.call("pbb_login", p_username="root1", p_password=key, p_device=device("r"))
        self.assertIs(root["ok"], True, root)
        paid = self._licensed_account(root["token"])
        CLUSTER.apply(ROLLBACK, self.db)
        self.assertEqual(json.loads(self.sql(CATALOG_SNAPSHOT)), before)
        # The administrator's hash was moved to cost 12 by the v2 sign-in; the old functions still accept the key.
        self.assertIs(self.call("pbb_activate", p_username="root1", p_key=key, p_device=device("r"))["ok"], True)
        # Without an expiry column a licensed account would have lifetime access: it is disabled, its sessions ended.
        with self.assertRaises(SqlError) as cm:
            self.call("pbb_check", p_username="paga", p_device=device("paga"), p_token=paid["token"])
        self.assertEqual(cm.exception.state, "28000")
        out = self.call("pbb_activate", p_username="paga", p_key=paid["password"], p_device=device("paga"))
        self.assertEqual((out["ok"], out["error"]), (False, "usuario desativado"))
        self.assertEqual(self.sql("select count(*) from pbb.devices d join pbb.users u on u.id = d.user_id "
                                  "where u.username = 'paga' and d.token_hash is not null"), "0")

    def _licensed_account(self, admin_token: str) -> dict:
        """A v2 signup whose license has expired; its password survives norm_key, so the old pbb_activate accepts it."""
        password = "SENHA-FORTE-42"
        key = self.call("pbb_admin_create_keys", p_admin="root1", p_device=device("r"), p_token=admin_token,
                        p_days=1)["keys"][0]["key"]
        out = self.call("pbb_signup", p_username="paga", p_password=password, p_activation_key=key,
                        p_device=device("paga"))
        self.assertIs(out["ok"], True, out)
        self.sql("update pbb.users set license_expires_at = now() - interval '1 day' where username = 'paga'")
        return {"token": out["token"], "password": password}


class DataSync(DbCase):
    """20261123180000_pbb_data_sync (docs/cloud-sync.md): encrypted blobs, versions and head per account."""
    db = "datasync"
    admin_call = AuthV2.__dict__["admin_call"]
    _production_state = AuthV2.__dict__["_production_state"]
    new_key = AuthV2.new_key
    signup = AuthV2.signup

    @classmethod
    def setUpClass(cls):
        CLUSTER.create_supabase_db(cls.db)
        for path in LEGACY:
            CLUSTER.apply(path, cls.db)
        cls._production_state()
        CLUSTER.apply(V2, cls.db)
        for path in LATER:
            CLUSTER.apply(path, cls.db)

    def session(self, name: str) -> dict:
        return {"p_username": name, "p_device": device(name), "p_token": self.signup(name)["token"]}

    @staticmethod
    def bid(i: int) -> str:
        return f"{i:032x}"

    def put(self, me: dict, *ids: int) -> dict:
        return self.call("pbb_data_put", **me, p_blobs=[{"id": self.bid(i), "body": f"d1.body-{i:04d}-xxxxxxxx"} for i in ids])

    def commit(self, me: dict, expected, refs, kind="auto") -> dict:
        return self.call("pbb_data_commit", **me, p_expected=expected, p_kind=kind, p_manifest="d1.manifest-xxxxxxxx",
                         p_refs=[self.bid(i) for i in refs], p_bytes=100, p_label=None)

    def uid(self, name: str) -> str:
        return f"(select id from pbb.users where username = {lit(name)})"

    def test_migration_is_listed_last(self):
        self.assertEqual(LATER[-1], DATA_SYNC)

    def test_init_put_commit_get_and_conflict(self):
        me = self.session("dora")
        st = self.call("pbb_data_state", **me)
        self.assertEqual((st["key_check"], st["head"], st["versions"], st["bytes"]), (None, None, [], 0))
        self.raises("22023", "pbb_data_commit", **me, p_expected=None, p_kind="auto", p_manifest="d1.manifest-xxxxxxxx",
                    p_refs=[], p_bytes=0)
        self.assertEqual(self.call("pbb_data_init", **me, p_key_check="k" * 32)["key_check"], "k" * 32)
        self.assertEqual(self.call("pbb_data_init", **me, p_key_check="z" * 32)["key_check"], "k" * 32)
        self.raises("23514", "pbb_data_init", **{**self.session("ema"), "p_key_check": "bad tag!"})
        self.assertEqual(self.call("pbb_data_missing", **me, p_ids=[self.bid(1), self.bid(2), self.bid(1)])["missing"],
                         [self.bid(1), self.bid(2)])
        self.assertEqual(self.put(me, 1, 2)["count"], 2)
        self.assertEqual(self.put(me, 1)["count"], 0)  # same id = same content: kept as it was
        self.assertEqual(self.call("pbb_data_missing", **me, p_ids=[self.bid(1), self.bid(3)])["missing"], [self.bid(3)])
        self.raises("22023", "pbb_data_commit", **me, p_expected=None, p_kind="auto", p_manifest="d1.manifest-xxxxxxxx",
                    p_refs=[self.bid(3)], p_bytes=0)  # a block that was never uploaded
        out = self.commit(me, None, [1, 2])
        self.assertEqual((out["ok"], out["gen"], out["head"]), (True, 1, 1))
        self.refused(self.commit(me, None, [1]), "conflict")   # based on no head, but the head is 1 now
        side = self.commit(me, 99, [1], kind="side")             # a side version never moves the head
        self.assertEqual((side["gen"], side["head"]), (2, 1))
        out = self.commit(me, 1, [2])
        self.assertEqual((out["gen"], out["head"]), (3, 3))
        got = self.call("pbb_data_get", **me, p_gen=1)
        self.assertEqual((got["ok"], got["gen"], got["kind"], got["manifest"]), (True, 1, "auto", "d1.manifest-xxxxxxxx"))
        self.refused(self.call("pbb_data_get", **me, p_gen=42), "not_found")
        blobs = self.call("pbb_data_blobs", **me, p_ids=[self.bid(2), self.bid(7)])["blobs"]
        self.assertEqual(blobs, [{"id": self.bid(2), "body": "d1.body-0002-xxxxxxxx"}])
        st = self.call("pbb_data_state", **me)
        self.assertEqual((st["head"], [v["gen"] for v in st["versions"]]), (3, [3, 2, 1]))
        self.assertGreater(st["bytes"], 0)

    def test_accounts_do_not_see_each_other(self):
        a, b = self.session("fabi"), self.session("gil")
        self.call("pbb_data_init", **a, p_key_check="a" * 32)
        self.put(a, 11)
        self.commit(a, None, [11])
        self.assertEqual(self.call("pbb_data_state", **b)["versions"], [])
        self.refused(self.call("pbb_data_get", **b, p_gen=1), "not_found")
        self.assertEqual(self.call("pbb_data_blobs", **b, p_ids=[self.bid(11)])["blobs"], [])
        self.assertEqual(self.call("pbb_data_missing", **b, p_ids=[self.bid(11)])["missing"], [self.bid(11)])
        self.raises("28000", "pbb_data_state", **{**a, "p_token": "0" * 64})

    def test_bad_input_is_refused(self):
        me = self.session("hugo")
        self.call("pbb_data_init", **me, p_key_check="h" * 32)
        self.raises("23514", "pbb_data_put", **me, p_blobs=[{"id": "NOT-HEX", "body": "d1.xxxxxxxxxxxxxxxx"}])
        self.raises("22023", "pbb_data_put", **me, p_blobs=[{"id": self.bid(i), "body": "d1.xxxxxxxxxxxxxxxx"}
                                                           for i in range(65)])
        self.raises("22023", "pbb_data_commit", **me, p_expected=None, p_kind="other",
                    p_manifest="d1.manifest-xxxxxxxx", p_refs=[], p_bytes=0)
        self.raises("22023", "pbb_data_blobs", **me, p_ids=[self.bid(i) for i in range(65)])

    def test_retention_keeps_head_and_newest_and_collects_blocks(self):
        me = self.session("iris")
        uid = self.uid("iris")
        self.call("pbb_data_init", **me, p_key_check="i" * 32)
        head = None
        for i in range(1, 9):
            self.put(me, 100 + i)
            head = self.commit(me, head, [100 + i])["gen"]
        gens = f"select string_agg(gen::text, ',' order by gen) from pbb.data_version where user_id = {uid}"
        self.assertEqual(self.sql(gens), "4,5,6,7,8")
        # blocks of dropped versions stay one day (an upload whose commit is on its way), then go
        self.assertEqual(self.sql(f"select count(*) from pbb.data_blob where user_id = {uid}"), "8")
        self.sql(f"update pbb.data_blob set created_at = now() - interval '2 days' where user_id = {uid}")
        self.put(me, 200)
        head = self.commit(me, head, [200])["gen"]
        self.assertEqual(self.sql(gens), "5,6,7,8,9")
        self.assertEqual(self.sql(f"select count(*) from pbb.data_blob where user_id = {uid}"), "5")
        # older days keep their newest version: one per day for 14 days
        self.sql(f"update pbb.data_version set created_at = now() - ((10 - gen) || ' days')::interval "
                 f"where user_id = {uid} and gen < 9")
        self.put(me, 201)
        self.commit(me, head, [201])
        self.assertEqual(self.sql(gens), "5,6,7,8,9,10")

    def test_recovery_and_purge(self):
        me = self.session("joana")
        self.raises("22023", "pbb_data_set_recovery", **me, p_recovery="r" * 40)
        self.call("pbb_data_init", **me, p_key_check="j" * 32)
        self.assertIsNone(self.call("pbb_data_recovery", **me)["recovery"])
        self.call("pbb_data_set_recovery", **me, p_recovery="r" * 40)
        self.assertEqual(self.call("pbb_data_recovery", **me)["recovery"], "r" * 40)
        self.assertIs(self.call("pbb_data_state", **me)["recovery"], True)
        self.put(me, 300)
        self.commit(me, None, [300])
        self.assertEqual(self.call("pbb_data_purge", **me), {"ok": True})
        st = self.call("pbb_data_state", **me)
        self.assertEqual((st["key_check"], st["head"], st["versions"], st["bytes"]), (None, None, [], 0))

    def test_permissions(self):
        rows = self.sql(r"""
            select string_agg(format('%s %s %s %s %s', p.oid::regprocedure, has_function_privilege('anon', p.oid, 'execute'),
                   has_function_privilege('authenticated', p.oid, 'execute'), p.prosecdef,
                   coalesce('search_path=""' = any(p.proconfig), false)), E'\n')
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'public' and p.proname like 'pbb\_data\_%'""").splitlines()
        self.assertEqual(len(rows), 10)
        for row in rows:
            self.assertTrue(row.endswith(" t f t t"), row)
        for table in ("data_meta", "data_blob", "data_version", "data_ref"):
            with self.subTest(table=table), self.assertRaises(SqlError) as cm:
                CLUSTER.run(f"set role anon;\nselect count(*) from pbb.{table};", db=self.db)
            self.assertEqual(cm.exception.state, "42501")
        for helper in ("pbb.data_usage(gen_random_uuid())", "pbb.data_retain(gen_random_uuid())"):
            with self.subTest(helper=helper), self.assertRaises(SqlError) as cm:
                CLUSTER.run(f"set role anon;\nselect {helper};", db=self.db)
            self.assertEqual(cm.exception.state, "42501")
        rls = self.sql(r"select count(*) filter (where not c.relrowsecurity) from pg_class c join pg_namespace n "
                       r"on n.oid = c.relnamespace where n.nspname = 'pbb' and c.relkind = 'r' and c.relname like 'data\_%'")
        self.assertEqual(rls, "0")


if __name__ == "__main__":
    unittest.main()
