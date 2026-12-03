"""PL-2 store mirror (tsmirror.py, docs/tsstore-mirror.md) against a local fake of the Supabase side.

FakeSupabase is one HTTP server on 127.0.0.1 that plays PostgREST (the pbb_ts_* and pbb_vault_* functions, with the
rules of supabase/migrations/20261127120000_pbb_tsmirror.sql), the Edge Function pbb-tsstore and the Storage signed
URLs. The worker reaches it through its real code path (license.rpc, net). FakeStore follows the PL-1 contract in
memory; ContractStore is checked on a small real tree on disk. Nothing here touches a real account or project."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import base64  # noqa: E402
import hashlib  # noqa: E402
import http.server  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import secrets as pysecrets  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
import urllib.parse  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import config, license, net, tsmirror, vault  # noqa: E402

PREFIX_RE = re.compile(r"^[0-9a-f]{32}$")


def dev(name: str) -> str:
    return hashlib.sha256(f"tsmirror-test|{name}".encode()).hexdigest()


# ---------------------------------------------------------------------- the server side, faked

class FakeSupabase:
    """Server rules of the migration, in memory. Accounts: {username: {...}}; objects keyed by (user, id)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.users: dict = {}
        self.objects: dict = {}      # (user, id) -> row
        self.storage: dict = {}      # path -> bytes
        self.tokens: dict = {}       # signed-URL token -> (op, path, expires)
        self.config = {"bucket": "pbb-tsstore", "project_cap": 10 ** 9, "max_object": 10 ** 8, "upload_ttl": 3600,
                       "download_ttl": 600, "grace_days": 7, "daily_max": 200}
        self.seq = 0
        self.clock = 0.0             # added to time.time(): tests move the server's time forward
        self.calls: dict = {}
        self.fail_put: set = set()   # object ids whose next PUT fails (HTTP 400)
        self.short_put: set = set()  # object ids whose next PUT keeps only half the bytes
        self.corrupt: set = set()    # object ids served with one byte flipped
        self.audit: list = []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        srv.daemon_threads = True
        self.server = srv
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def now(self) -> float:
        return time.time() + self.clock

    # ------------------------------------------------------------------ accounts

    def add_user(self, username: str, cap: int | None, devices: tuple = ()):
        with self.lock:
            u = self.users.setdefault(username, {"cap": cap, "prefix": None, "key_check": None, "devices": {},
                                                 "vault": {"check": None, "items": {}}})
            u["cap"] = cap
            for d in devices:
                u["devices"][dev(d)] = pysecrets.token_hex(32)
            return u

    def token(self, username: str, device_name: str) -> str:
        return self.users[username]["devices"][dev(device_name)]

    def _session(self, p) -> str:
        u = self.users.get(p.get("p_username"))
        if not u or u["devices"].get(p.get("p_device")) != p.get("p_token"):
            raise PermissionError("sessao invalida")
        return p["p_username"]

    def _used(self, user=None) -> int:
        return sum(o["bytes"] for (uu, _), o in self.objects.items() if o["state"] != "deleted"
                   and (user is None or uu == user))

    def _refusal(self, user, check):
        u = self.users[user]
        if not u["cap"]:
            return {"ok": False, "code": "not_enabled", "error": "nao habilitada"}
        if not u["key_check"]:
            return {"ok": False, "code": "not_initialised", "error": "nao iniciada"}
        if u["key_check"] != check:
            return {"ok": False, "code": "key_mismatch", "error": "outra chave"}
        return None

    def _next(self) -> int:
        self.seq += 1
        return self.seq

    @staticmethod
    def _ids(p, name="p_ids"):
        ids = p.get(name)
        if not isinstance(ids, list) or not 1 <= len(ids) <= 64 or not all(isinstance(i, str) and PREFIX_RE.match(i)
                                                                            for i in ids):
            raise ValueError("lista de objetos invalida")
        return ids

    def rpc(self, fn: str, p: dict):
        with self.lock:
            self.calls[fn] = self.calls.get(fn, 0) + 1
            user = self._session(p)
            u = self.users[user]
            if fn == "pbb_vault_get":
                return {"check": u["vault"]["check"],
                        "items": [{"name": n, "blob": b} for n, b in sorted(u["vault"]["items"].items())]}
            if fn == "pbb_vault_put":
                if u["vault"]["check"] is None:
                    u["vault"]["check"] = p["p_check"]
                elif u["vault"]["check"] != p["p_check"]:
                    raise ValueError("cofre cifrado com outra chave pessoal: redefina o cofre")
                for it in p["p_items"]:
                    u["vault"]["items"][it["name"]] = it["blob"]
                return {"ok": True, "count": len(p["p_items"])}
            if fn == "pbb_ts_status":
                counts: dict = {}
                for (uu, _), o in self.objects.items():
                    if uu == user:
                        counts[o["state"]] = counts.get(o["state"], 0) + 1
                return {"ok": True, "enabled": bool(u["cap"]), "initialised": u["key_check"] is not None,
                        "key_check": u["key_check"], "cap_bytes": u["cap"] or 0, "used_bytes": self._used(user),
                        "project_room_bytes": max(self.config["project_cap"] - self._used(), 0), "counts": counts,
                        "retire_grace_days": self.config["grace_days"]}
            if fn == "pbb_ts_init":
                if not u["cap"]:
                    return self._refusal(user, p["p_key_check"])
                u["prefix"] = u["prefix"] or pysecrets.token_hex(16)
                if u["key_check"] is None:
                    u["key_check"] = p["p_key_check"]
                elif u["key_check"] != p["p_key_check"]:
                    return self._refusal(user, p["p_key_check"])
                return {"ok": True}
            if fn == "pbb_ts_begin":
                r = self._refusal(user, p["p_key_check"])
                if r:
                    return r
                room = min(u["cap"] - self._used(user), self.config["project_cap"] - self._used())
                out = []
                for it in p["p_items"]:
                    cur = self.objects.get((user, it["id"]))
                    if cur:
                        if cur["sha256"] != it["sha256"] or cur["bytes"] != it["bytes"] or cur["kind"] != it["kind"] \
                                or cur["state"] in ("retiring", "deleted"):
                            st = "conflict"
                        elif cur["state"] == "pending":
                            cur["pending_until"] = self.now() + self.config["upload_ttl"]
                            st = "upload"
                        else:
                            st = "present"
                    elif it["bytes"] > self.config["max_object"]:
                        st = "too_large"
                    elif it["bytes"] > room:
                        st = "quota"
                    else:
                        self.objects[(user, it["id"])] = {
                            "id": it["id"], "kind": it["kind"], "bytes": it["bytes"], "sha256": it["sha256"],
                            "meta": it["meta"], "state": "pending", "seq": self._next(),
                            "pending_until": self.now() + self.config["upload_ttl"], "retired_at": None,
                            "retired_from": None}
                        room -= it["bytes"]
                        st = "upload"
                    out.append({"id": it["id"], "status": st})
                return {"ok": True, "items": out, "used_bytes": self._used(user), "cap_bytes": u["cap"]}
            if fn == "pbb_ts_commit":
                out = []
                for i in self._ids(p):
                    cur = self.objects.get((user, i))
                    if cur is None:
                        st = "unknown"
                    elif cur["state"] != "pending":
                        st = "present" if cur["state"] in ("stored", "superseded") else "conflict"
                    else:
                        data = self.storage.get(f"{u['prefix']}/{i}")
                        if data is None:
                            st = "missing"
                        elif len(data) != cur["bytes"]:
                            st = "size_mismatch"
                        else:
                            cur.update(state="stored", seq=self._next())
                            st = "stored"
                    out.append({"id": i, "status": st})
                return {"ok": True, "items": out}
            if fn == "pbb_ts_list":
                since, lim = int(p.get("p_since") or 0), min(max(int(p.get("p_limit") or 500), 1), 1000)
                rows = sorted((o for (uu, _), o in self.objects.items()
                               if uu == user and o["state"] != "pending" and o["seq"] > since), key=lambda o: o["seq"])
                page = rows[:lim]
                return {"ok": True, "items": [{k: o[k] for k in ("id", "kind", "bytes", "sha256", "meta", "state",
                                                                 "seq")} for o in page],
                        "next": page[-1]["seq"] if page else since, "more": len(rows) > lim}
            if fn == "pbb_ts_mark":
                n = 0
                for i in self._ids(p):
                    cur = self.objects.get((user, i))
                    if cur and cur["state"] in ("stored", "superseded") and cur["state"] != p["p_state"]:
                        cur.update(state=p["p_state"], seq=self._next())
                        n += 1
                return {"ok": True, "count": n}
            if fn == "pbb_ts_retire":
                ids = self._ids(p)
                recent = sum(1 for (uu, _), o in self.objects.items()
                             if uu == user and o["retired_at"] and o["retired_at"] > self.now() - 86400)
                hits = [self.objects[(user, i)] for i in ids if (user, i) in self.objects
                        and self.objects[(user, i)]["state"] in ("pending", "stored", "superseded")]
                if recent + len(hits) > self.config["daily_max"]:
                    return {"ok": False, "code": "retire_limit", "error": "limite diario"}
                for o in hits:
                    o.update(retired_from=o["state"], state="retiring", retired_at=self.now(), seq=self._next())
                self.audit.append(("retire", user, len(hits), p["p_reason"]))
                return {"ok": True, "count": len(hits)}
            raise ValueError(f"funcao desconhecida {fn}")

    def function(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            self.calls["fn:" + str(body.get("op"))] = self.calls.get("fn:" + str(body.get("op")), 0) + 1
            p = {"p_username": body.get("username"), "p_device": body.get("device"), "p_token": body.get("token")}
            try:
                user = self._session(p)
                ids = self._ids(body, "ids")
            except PermissionError:
                return 401, {"ok": False, "code": "session", "error": "sessao invalida"}
            except ValueError:
                return 400, {"ok": False, "code": "bad_request", "error": "bad"}
            u, op = self.users[user], body.get("op")
            ok = []
            for i in ids:
                o = self.objects.get((user, i))
                if o is None or u["prefix"] is None:
                    continue
                if op == "upload" and o["state"] == "pending" and o["pending_until"] > self.now():
                    ok.append(i)
                elif op == "download" and o["state"] in ("stored", "superseded", "retiring"):
                    ok.append(i)
                elif op == "purge" and o["state"] == "retiring" and (
                        o["retired_from"] == "pending" or o["retired_at"] < self.now() - self.config["grace_days"] * 86400):
                    ok.append(i)
            if op == "purge":
                n = 0
                for i in ok:
                    self.storage.pop(f"{u['prefix']}/{i}", None)
                    self.objects[(user, i)].update(state="deleted", seq=self._next())
                    n += 1
                self.audit.append(("purge", user, n))
                return 200, {"ok": True, "count": n}
            out = []
            for i in ok:
                tok = pysecrets.token_hex(16)
                self.tokens[tok] = (op, f"{u['prefix']}/{i}", i)
                kind = "upload/sign" if op == "upload" else "sign"
                out.append({"id": i, "url": f"{self.url}/storage/v1/object/{kind}/{self.config['bucket']}/"
                                            f"{u['prefix']}/{i}?token={tok}"})
            return 200, {"ok": True, "items": out}

    def _handler(self):
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, raw: bytes | None = None):
                data = raw if raw is not None else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/octet-stream" if raw is not None else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self) -> bytes:
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def _signed(self, op):
                u = urllib.parse.urlsplit(self.path)
                tok = urllib.parse.parse_qs(u.query).get("token", [""])[0]
                hit = fake.tokens.get(tok)
                path = u.path.split(f"/{fake.config['bucket']}/", 1)[-1]
                return hit if hit and hit[0] == op and hit[1] == path else None

            def do_POST(self):
                body = json.loads(self._body() or b"{}")
                if self.path.startswith("/rest/v1/rpc/"):
                    if self.headers.get("apikey") != license.AUTH_KEY:
                        return self._send(401, {"message": "no apikey"})
                    try:
                        return self._send(200, fake.rpc(self.path.rsplit("/", 1)[-1], body))
                    except PermissionError as e:
                        return self._send(401, {"code": "28000", "message": str(e)})
                    except (ValueError, KeyError, TypeError) as e:
                        return self._send(400, {"code": "22023", "message": str(e)})
                if self.path == "/functions/v1/pbb-tsstore":
                    code, out = fake.function(body)
                    return self._send(code, out)
                self._send(404, {"message": "no route"})

            def do_PUT(self):
                hit = self._signed("upload")
                data = self._body()
                if not hit:
                    return self._send(403, {"message": "bad token"})
                oid = hit[2]
                with fake.lock:
                    if oid in fake.fail_put:
                        fake.fail_put.discard(oid)
                        return self._send(400, {"message": "upload interrompido"})
                    if oid in fake.short_put:
                        fake.short_put.discard(oid)
                        data = data[:len(data) // 2]
                    fake.storage[hit[1]] = data
                self._send(200, {"Key": hit[1]})

            def do_GET(self):
                hit = self._signed("download")
                if not hit or hit[1] not in fake.storage:
                    return self._send(404, {"message": "not found"})
                data = fake.storage[hit[1]]
                if hit[2] in fake.corrupt:
                    data = bytes([data[0] ^ 1]) + data[1:]
                self._send(200, None, raw=data)

        return H


# ---------------------------------------------------------------------- the local side

class FakeStore:
    """The PL-1 contract in memory, with a change log as cursor."""

    def __init__(self, datasets: dict | None = None):
        self.parts: dict = {}   # path -> (row, data)
        self.log: list = []     # paths in change order
        self.datasets = datasets if datasets is not None else {
            "ivhist": {"id": "ivhist", "personal": 1}, "b3_trades": {"id": "b3_trades", "personal": 0}}

    def add(self, dataset: str, day: str, data: bytes, part: str = "", state: str = "closed") -> dict:
        y, m = day[:4], day[5:7]
        path = f"{dataset}/{y}/{m}/{dataset}-{day}{part}.csv"
        row = {"path": path, "dataset": dataset, "day": day, "state": state, "format": "csv", "bytes": len(data),
               "rows": data.count(b"\n"), "sha256": hashlib.sha256(data).hexdigest(), "min_ts": f"{day}T00:00:00Z",
               "max_ts": f"{day}T23:59:59Z", "closed_at": "2026-11-27T00:00:00Z", "schema_version": 1}
        self.parts[path] = (row, data)
        self.log.append(path)
        return row

    def set_state(self, path: str, state: str) -> None:
        self.parts[path][0]["state"] = state
        self.log.append(path)

    def changed_since(self, cursor, limit=500):
        start = int(cursor or 0)
        chunk = self.log[start:start + limit]
        rows = [dict(self.parts[p][0]) for p in chunk if self.parts[p][0]["state"] != "open"]
        return rows, str(start + len(chunk))

    def read_partition(self, path):
        return self.parts[path][1]

    def partition(self, path):
        return dict(self.parts[path][0]) if path in self.parts else None

    def register_partition(self, row, data):
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("sha256 mismatch")
        have = self.parts.get(row["path"])
        if have and have[0]["state"] == "closed" and have[0]["sha256"] != row["sha256"]:
            raise ValueError("another closed version")
        self.parts[row["path"]] = (dict(row), data)
        self.log.append(row["path"])

    def dataset(self, dataset_id):
        return self.datasets.get(dataset_id)

    def bytes_by_dataset(self):
        out: dict = {}
        for row, _ in self.parts.values():
            if row["state"] == "closed":
                out[row["dataset"]] = out.get(row["dataset"], 0) + row["bytes"]
        return out


class TestAccount(tsmirror.Account):
    """The real rpc / Edge Function path, with the session, vault key and local key store faked."""

    def __init__(self, fake: FakeSupabase, username: str, device_name: str, master: bytes | None):
        self.fake, self.username, self.device_name, self.master = fake, username, device_name, master
        self.keys: dict = {}

    def session(self):
        return self.username, dev(self.device_name), self.fake.token(self.username, self.device_name)

    def vault_master(self):
        return self.master

    def read_key(self):
        return self.keys.get("k")

    def write_key(self, value):
        self.keys["k"] = value


MASTER = hashlib.sha256(b"vault master of ana").digest()


class MirrorCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSupabase()
        self.addCleanup(self.fake.close)
        patches = [mock.patch.object(license, "AUTH_URL", self.fake.url),
                   mock.patch.object(license, "AUTH_KEY", "sb_publishable_test"),
                   mock.patch.object(net, "_sleep", lambda s: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        net.reset_disabled()
        self.tmp = tempfile.mkdtemp(dir=_TMP)
        self.fake.add_user("ana", cap=10 ** 7, devices=("pc1", "pc2"))
        self.fake.add_user("bia", cap=10 ** 7, devices=("pcb",))

    def mirror(self, store: FakeStore, device_name="pc1", user="ana", master=MASTER, name=None) -> tsmirror.Mirror:
        acc = TestAccount(self.fake, user, device_name, master)
        m = tsmirror.Mirror(Path(self.tmp) / f"{name or device_name}.sqlite", store=store, account=acc)
        self.addCleanup(m.close)
        m.set_setting("enabled", 1)
        return m

    def store_with(self, n_public=2, n_personal=2) -> FakeStore:
        s = FakeStore()
        for i in range(n_public):
            s.add("b3_trades", f"2026-11-{10 + i:02d}", f"ts,price\n{i},10.{i}\n".encode() * 50)
        for i in range(n_personal):
            s.add("ivhist", f"2026-11-{10 + i:02d}", f"ts,ticker,iv\n{i},PETR4,0.3{i}\n".encode() * 40)
        return s

    def ana_objects(self, user="ana"):
        return {i: o for (u, i), o in self.fake.objects.items() if u == user}


class Upload(MirrorCase):
    def test_round_trip_is_idempotent_and_seals_personal_datasets(self):
        store = self.store_with()
        m = self.mirror(store)
        out = m.run("sync", m.sync)
        self.assertEqual((out["uploaded"], out["errors"], out["stopped"]), (4, 0, None), out)
        objs = self.ana_objects()
        self.assertEqual(sorted(o["state"] for o in objs.values()), ["stored"] * 4)
        prefix = self.fake.users["ana"]["prefix"]
        self.assertRegex(prefix, PREFIX_RE)
        for oid, o in objs.items():
            stored = self.fake.storage[f"{prefix}/{oid}"]
            self.assertEqual(hashlib.sha256(stored).hexdigest(), o["sha256"])
            if o["kind"] == "sealed":
                # neither the contents, nor the path, nor the ticker are readable by the server
                self.assertTrue(stored.startswith(tsmirror.MAGIC))
                self.assertNotIn(b"PETR4", stored)
                self.assertNotIn("ivhist", o["meta"])
                self.assertTrue(o["meta"].startswith("m1."))
            else:
                meta = json.loads(o["meta"])
                self.assertEqual(store.read_partition(meta["path"]), stored)
                self.assertRegex(meta["tag"], r"^[0-9a-f]{64}$")
        self.assertEqual(sorted(o["kind"] for o in objs.values()), ["plain", "plain", "sealed", "sealed"])
        # nothing left to do: a second pass reserves and uploads nothing
        begins = self.fake.calls.get("pbb_ts_begin", 0)
        out = m.run("sync", m.sync)
        self.assertEqual(out["uploaded"], 0)
        self.assertEqual(self.fake.calls.get("pbb_ts_begin", 0), begins)
        # the key went to the vault, encrypted with the vault key; the account records only its tag
        items = self.fake.users["ana"]["vault"]["items"]
        self.assertIn(tsmirror.VAULT_ITEM, items)
        key = vault.decrypt(MASTER, tsmirror.VAULT_ITEM, items[tsmirror.VAULT_ITEM])
        self.assertEqual(key, m.account.keys["k"])
        self.assertEqual(self.fake.users["ana"]["key_check"], tsmirror.key_check(base64.b64decode(key)))

    def test_interrupted_upload_resumes(self):
        store = self.store_with(n_public=2, n_personal=1)
        m = self.mirror(store)
        # first pass: the second object's PUT fails, the third keeps only half its bytes
        real_rpc = self.fake.rpc

        def rpc(fn, p):
            out = real_rpc(fn, p)
            if fn == "pbb_ts_begin":
                ids = [it["id"] for it in out["items"]]
                self.fake.fail_put.add(ids[1])
                self.fake.short_put.add(ids[2])
            return out

        with mock.patch.object(self.fake, "rpc", rpc):
            out = m.run("sync", m.sync)
        self.assertEqual(out["uploaded"], 1, out)
        self.assertEqual(out["errors"], 2, out)
        states = sorted(o["state"] for o in self.ana_objects().values())
        self.assertEqual(states, ["pending", "pending", "stored"])
        used_before = self.fake._used("ana")
        self.assertEqual(m.status()["pending"], 2)
        # next pass: same reservations (no conflict, no double counting), uploaded again, committed
        out = m.run("sync", m.sync)
        self.assertEqual((out["uploaded"], out["errors"]), (2, 0), out)
        self.assertEqual(sorted(o["state"] for o in self.ana_objects().values()), ["stored"] * 3)
        self.assertEqual(self.fake._used("ana"), used_before)
        self.assertEqual(m.status()["pending"], 0)

    def test_hard_limit_stops_uploading_and_deletes_nothing(self):
        store = self.store_with(n_public=4, n_personal=0)
        m = self.mirror(store)
        size = len(store.read_partition(next(iter(store.parts))))
        m.set_setting("hard_bytes", size * 2 + 1)
        out = m.run("sync", m.sync)
        self.assertEqual((out["uploaded"], out["stopped"]), (2, "hard_limit"), out)
        self.assertEqual(len(self.ana_objects()), 2)
        self.assertTrue(any(w.startswith("soft_limit") for w in m.status()["warnings"]))
        # the account's cap on the server is a second stop: lower it under what the client would allow
        m.set_setting("hard_bytes", 10 ** 9)
        self.fake.users["ana"]["cap"] = size * 3 + 1
        out = m.run("sync", m.sync)
        self.assertEqual((out["uploaded"], out["stopped"]), (1, "server_cap"), out)
        # and the project's cap over all accounts is enforced by the server itself (the client does not see it)
        self.fake.users["ana"]["cap"] = 10 ** 9
        self.fake.config["project_cap"] = self.fake._used() + 10
        out = m.run("sync", m.sync)
        self.assertEqual((out["uploaded"], out["stopped"]), (0, "quota"), out)
        self.assertEqual(sorted(o["state"] for o in self.ana_objects().values()), ["stored"] * 3)
        self.assertNotIn("pbb_ts_retire", self.fake.calls)
        self.assertEqual(self.fake.audit, [])
        self.assertEqual(m.status()["pending"], 1)

    def test_each_pass_holds_a_bounded_number_of_bytes(self):
        store = self.store_with(n_public=3, n_personal=0)
        m = self.mirror(store)
        m.set_setting("tick_bytes", len(store.read_partition(next(iter(store.parts)))) + 1)
        for expected in (1, 1, 1, 0):
            out = m.run("sync", m.sync)
            self.assertEqual(out["uploaded"], expected, out)
        self.assertEqual(sorted(o["state"] for o in self.ana_objects().values()), ["stored"] * 3)

    def test_off_until_enabled_signed_in_and_allowed(self):
        store = self.store_with(1, 0)
        m = self.mirror(store)
        m.set_setting("enabled", 0)
        self.assertEqual(m.run("sync", m.sync)["code"], "disabled")
        m.set_setting("enabled", 1)
        self.fake.users["ana"]["cap"] = None
        self.assertEqual(m.run("sync", m.sync)["code"], "not_enabled")
        self.fake.users["ana"]["cap"] = 10 ** 6
        with mock.patch.object(m.account, "session", lambda: None):
            self.assertEqual(m.run("sync", m.sync)["code"], "signed_out")
        # a test/dev profile never talks to the production project
        with mock.patch.object(license, "AUTH_URL", tsmirror.PRODUCTION_URL):
            self.assertEqual(config.PROFILE, "test")
            self.assertEqual(m.run("sync", m.sync)["code"], "profile")
        self.assertEqual(self.ana_objects(), {})
        self.assertEqual(m.run("sync", m.sync)["uploaded"], 1)

    def test_poller_does_not_start_under_the_test_profile(self):
        with mock.patch.object(threading, "Thread") as t:
            tsmirror.start_poller()
        t.assert_not_called()

    def test_other_account_on_the_same_computer_is_refused(self):
        store = self.store_with(1, 0)
        m = self.mirror(store)
        m.run("sync", m.sync)
        m.account.username, m.account.device_name = "bia", "pcb"
        self.assertEqual(m.run("sync", m.sync)["code"], "other_account")
        self.assertEqual(self.ana_objects("bia"), {})

    def test_key_mismatch_stops(self):
        store = self.store_with(1, 0)
        m1 = self.mirror(store)
        m1.run("sync", m1.sync)
        # another computer with its own (different) key and no vault access cannot write into the mirror
        m2 = self.mirror(self.store_with(2, 0), device_name="pc2", master=None)
        m2.account.keys["k"] = base64.b64encode(os.urandom(32)).decode()
        self.assertEqual(m2.run("sync", m2.sync)["code"], "locked")
        m2.account.master = hashlib.sha256(b"another vault").digest()
        self.assertEqual(m2.run("sync", m2.sync)["code"], "key_missing")
        self.assertEqual(len(self.ana_objects()), 1)


class Restore(MirrorCase):
    def test_round_trip_on_a_new_computer(self):
        src = self.store_with(n_public=2, n_personal=2)
        m1 = self.mirror(src)
        m1.run("sync", m1.sync)
        # a new computer: empty store, no local key, same account and vault password
        dst = FakeStore()
        m2 = self.mirror(dst, device_name="pc2")
        self.assertNotIn("k", m2.account.keys)
        out = m2.run("restore", m2.restore)
        self.assertEqual((out["restored"], out["rejected"]), (4, 0), out)
        self.assertEqual(m2.account.keys["k"], m1.account.keys["k"])  # the key came from the vault
        for path, (row, data) in src.parts.items():
            got_row, got = dst.parts[path]
            self.assertEqual(got, data)
            self.assertEqual({k: got_row[k] for k in tsmirror.META_KEYS}, {k: row[k] for k in tsmirror.META_KEYS})
            self.assertEqual(got_row["state"], "closed")
        # a second restore downloads nothing; the restored computer uploads nothing back
        self.assertEqual(m2.run("restore", m2.restore)["wanted"], 0)
        self.assertEqual(m2.run("sync", m2.sync)["uploaded"], 0)

    def test_corrupted_download_is_rejected(self):
        src = self.store_with(n_public=1, n_personal=1)
        m1 = self.mirror(src)
        m1.run("sync", m1.sync)
        self.fake.corrupt.update(self.ana_objects())
        dst = FakeStore()
        m2 = self.mirror(dst, device_name="pc2")
        out = m2.run("restore", m2.restore)
        self.assertEqual((out["restored"], out["rejected"]), (0, 2), out)
        self.assertEqual(dst.parts, {})
        self.assertEqual(len(m2.status()["errors"]), 2)
        # a sealed object whose stored hash was "fixed" by the server still fails its tag
        sealed = next(i for i, o in self.ana_objects().items() if o["kind"] == "sealed")
        prefix = self.fake.users["ana"]["prefix"]
        blob = bytearray(self.fake.storage[f"{prefix}/{sealed}"])
        blob[len(tsmirror.MAGIC) + 20] ^= 1
        self.fake.storage[f"{prefix}/{sealed}"] = bytes(blob)
        self.fake.objects[("ana", sealed)]["sha256"] = hashlib.sha256(blob).hexdigest()
        self.fake.corrupt.clear()
        m3 = self.mirror(FakeStore(), device_name="pc2", name="pc2b")
        out = m3.run("restore", m3.restore)
        self.assertEqual((out["restored"], out["rejected"]), (1, 1), out)
        self.assertIn("does not match the mirror key", m3.status()["errors"][0]["error"])

    def test_never_overwrites_another_local_version(self):
        src = self.store_with(n_public=1, n_personal=0)
        m1 = self.mirror(src)
        m1.run("sync", m1.sync)
        dst = FakeStore()
        path = next(iter(src.parts))
        dst.add("b3_trades", "2026-11-10", b"ts,price\nlocal,1\n")
        self.assertEqual(dst.partition(path)["state"], "closed")
        m2 = self.mirror(dst, device_name="pc2")
        out = m2.run("restore", m2.restore)
        self.assertEqual((out["restored"], out["conflicts"]), (0, 1), out)
        self.assertEqual(dst.read_partition(path), b"ts,price\nlocal,1\n")


class Deletion(MirrorCase):
    def test_empty_local_store_does_not_delete_remote(self):
        store = self.store_with()
        m = self.mirror(store)
        m.run("sync", m.sync)
        before = {k: dict(v) for k, v in self.fake.objects.items()}
        m._store = FakeStore()  # the local store "suddenly looks empty" (deleted folder, wrong drive, new install)
        out = m.run("sync", m.sync)
        self.assertEqual(out["uploaded"], 0)
        self.assertTrue(any(w.startswith("local_empty") for w in m.status()["warnings"]))
        out = m.run("prune", lambda: m.prune(dry_run=False))
        self.assertEqual((out["ok"], out["code"]), (False, "local_empty"))
        self.assertEqual(self.fake.objects, before)
        self.assertEqual(len(self.fake.storage), 4)
        for fn in ("pbb_ts_retire", "pbb_ts_mark"):
            self.assertNotIn(fn, self.fake.calls)
        self.assertNotIn("fn:purge", self.fake.calls)

    def test_prune_needs_positive_evidence_a_grace_period_and_an_explicit_call(self):
        store = self.store_with(n_public=4, n_personal=0)
        m = self.mirror(store)
        m.run("sync", m.sync)
        old = sorted(store.parts)[0]
        old_sha = store.partition(old)["sha256"]
        # a correction: the old version is superseded, a new version closes under a new part name
        store.set_state(old, "superseded")
        store.add("b3_trades", "2026-11-10", b"ts,price\n0,10.05\n" * 50, part="-1")
        dropped = sorted(store.parts)[2]
        store.set_state(dropped, "dropped")
        out = m.run("sync", m.sync)
        self.assertEqual(out["uploaded"], 1)
        oid = tsmirror.object_id(base64.b64decode(m.account.keys["k"]), old, old_sha)
        self.assertEqual(self.fake.objects[("ana", oid)]["state"], "superseded")  # marked, not deleted
        self.assertNotIn("pbb_ts_retire", self.fake.calls)  # the background pass never retires
        dry = m.run("prune", m.prune)
        self.assertEqual([c["path"] for c in dry["candidates"]], [old])  # dropped needs the user's opt-in
        self.assertEqual(dry["retired"], 0)
        out = m.run("prune", lambda: m.prune(dry_run=False))
        self.assertEqual((out["ok"], out["retired"], out["purged"]), (True, 1, 0), out)
        self.assertEqual(self.fake.objects[("ana", oid)]["state"], "retiring")
        self.assertIn(f"{self.fake.users['ana']['prefix']}/{oid}", self.fake.storage)  # still there, restorable
        self.fake.clock = 8 * 86400  # past the 7-day grace period
        out = m.run("prune", lambda: m.prune(dry_run=False))
        self.assertEqual(out["purged"], 1, out)
        self.assertEqual(self.fake.objects[("ana", oid)]["state"], "deleted")
        self.assertNotIn(f"{self.fake.users['ana']['prefix']}/{oid}", self.fake.storage)
        self.assertEqual(len([o for o in self.ana_objects().values() if o["state"] == "stored"]), 4)
        actions = [e["action"] for e in m.status()["log"]]
        self.assertIn("prune_retire", actions)
        self.assertIn("prune_purge", actions)
        # dropped partitions only once the user allowed it
        m.set_setting("prune_dropped", 1)
        dry = m.run("prune", m.prune)
        self.assertEqual([c["path"] for c in dry["candidates"]], [dropped])

    def test_prune_refuses_a_large_fraction(self):
        store = self.store_with(n_public=4, n_personal=0)
        m = self.mirror(store)
        m.run("sync", m.sync)
        for p in sorted(store.parts)[:3]:
            store.set_state(p, "superseded")
        store.add("b3_trades", "2026-12-01", b"x\n" * 10)
        out = m.run("prune", lambda: m.prune(dry_run=False))
        self.assertEqual((out["ok"], out["code"]), (False, "too_many"), out)
        self.assertNotIn("pbb_ts_retire", self.fake.calls)


class Isolation(MirrorCase):
    def test_accounts_never_reach_each_other(self):
        m_ana = self.mirror(self.store_with(1, 1))
        m_ana.run("sync", m_ana.sync)
        m_bia = self.mirror(self.store_with(1, 0), device_name="pcb", user="bia",
                            master=hashlib.sha256(b"bia").digest())
        m_bia.run("sync", m_bia.sync)
        self.assertNotEqual(self.fake.users["ana"]["prefix"], self.fake.users["bia"]["prefix"])
        ana_ids = list(self.ana_objects())
        sess = {"username": "bia", "device": dev("pcb"), "token": self.fake.token("bia", "pcb")}
        for op in ("download", "upload", "purge"):
            out = m_bia.account.function({"op": op, **sess, "ids": ana_ids})
            self.assertEqual(out.get("items", []), [], op)
            self.assertEqual(out.get("count", 0), 0, op)
        # Bia's list holds only her own object; Ana's session token does not open Bia's account
        self.assertEqual(len(m_bia.account.rpc("pbb_ts_list", p_username="bia", p_device=dev("pcb"),
                                               p_token=sess["token"])["items"]), 1)
        with self.assertRaises(ValueError):
            m_bia.account.rpc("pbb_ts_list", p_username="bia", p_device=dev("pcb"),
                              p_token=self.fake.token("ana", "pc1"))


class Crypto(unittest.TestCase):
    def test_seal_is_deterministic_and_bound_to_its_object(self):
        key = os.urandom(32)
        data = os.urandom(5000)
        a, b = tsmirror.seal(key, "a" * 32, data), tsmirror.seal(key, "a" * 32, data)
        self.assertEqual(a, b)
        self.assertEqual(tsmirror.unseal(key, "a" * 32, a), data)
        for bad in (lambda: tsmirror.unseal(key, "b" * 32, a), lambda: tsmirror.unseal(os.urandom(32), "a" * 32, a),
                    lambda: tsmirror.unseal(key, "a" * 32, a[:-1] + bytes([a[-1] ^ 1]))):
            with self.assertRaises(ValueError):
                bad()
        meta = {"path": "x/2026/11/x-2026-11-27.csv", "sha256": "0" * 64}
        text = tsmirror.seal_meta(key, "a" * 32, meta)
        self.assertEqual(tsmirror.open_meta(key, "a" * 32, "sealed", text), meta)
        with self.assertRaises(ValueError):
            tsmirror.open_meta(key, "b" * 32, "sealed", text)
        plain = tsmirror.plain_meta(key, "a" * 32, meta)
        self.assertEqual(tsmirror.open_meta(key, "a" * 32, "plain", plain), meta)
        forged = json.loads(plain)
        forged["sha256"] = "1" * 64  # the server swaps an object and its hash together: the tag no longer matches
        for bad in (lambda: tsmirror.open_meta(key, "a" * 32, "plain", json.dumps(forged)),
                    lambda: tsmirror.open_meta(key, "b" * 32, "plain", plain),
                    lambda: tsmirror.open_meta(key, "a" * 32, "plain", json.dumps(meta)),
                    lambda: tsmirror.open_meta(key, "a" * 32, "other", plain)):
            with self.assertRaises(ValueError):
                bad()
        with self.assertRaises(ValueError):  # a path the server could use to escape the store root
            evil = {**meta, "path": "../../evil"}
            tsmirror.open_meta(key, "a" * 32, "plain", tsmirror.plain_meta(key, "a" * 32, evil))
        self.assertEqual(tsmirror.unseal(key, "c" * 32, tsmirror.seal(key, "c" * 32, b"")), b"")


class ContractStoreOnDisk(unittest.TestCase):
    """ContractStore over a tiny real tree that follows the PL-1 contract."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=_TMP)) / "tsstore"
        (self.root / "b3_trades" / "2026" / "11").mkdir(parents=True)
        self.data = b"ts,price\n1,10.0\n"
        path = "b3_trades/2026/11/b3_trades-2026-11-26.csv"
        (self.root / Path(path)).write_bytes(self.data)
        c = sqlite3.connect(self.root / "catalogue.sqlite")
        c.executescript("""
            CREATE TABLE partition (path TEXT PRIMARY KEY, dataset TEXT, day TEXT, state TEXT, format TEXT,
              bytes INTEGER, rows INTEGER, sha256 TEXT, min_ts TEXT, max_ts TEXT, closed_at TEXT, schema_version INTEGER);
            CREATE TABLE dataset (id TEXT PRIMARY KEY, title TEXT, schema_version INTEGER, retention TEXT,
              sources TEXT, personal INTEGER);
        """)
        c.execute("INSERT INTO dataset VALUES ('b3_trades', 'B3 trades', 1, '5y', 'b3', 0)")
        c.execute("INSERT INTO partition VALUES (?, 'b3_trades', '2026-11-26', 'closed', 'csv', ?, 1, ?, NULL, NULL, "
                  "NULL, 1)", (path, len(self.data), hashlib.sha256(self.data).hexdigest()))
        c.execute("INSERT INTO partition VALUES ('b3_trades/2026/11/b3_trades-2026-11-27.csv', 'b3_trades', "
                  "'2026-11-27', 'open', 'csv', 0, 0, NULL, NULL, NULL, NULL, 1)")
        c.commit()
        c.close()
        self.path = path

    def test_reads_lists_and_registers(self):
        s = tsmirror.ContractStore(self.root)
        rows, cursor = s.changed_since(None)
        self.assertEqual(([r["path"] for r in rows], cursor), ([self.path], None))  # open partitions are not listed
        self.assertEqual(s.read_partition(self.path), self.data)
        self.assertEqual(s.dataset("b3_trades")["personal"], 0)
        self.assertEqual(s.bytes_by_dataset(), {"b3_trades": len(self.data)})
        new = b"ts,price\n2,11.0\n"
        row = {"path": "b3_trades/2026/10/b3_trades-2026-10-01.csv", "dataset": "b3_trades", "day": "2026-10-01",
               "state": "closed", "format": "csv", "bytes": len(new), "rows": 1,
               "sha256": hashlib.sha256(new).hexdigest(), "schema_version": 1}
        s.register_partition(row, new)
        self.assertEqual(s.read_partition(row["path"]), new)
        self.assertEqual(s.partition(row["path"])["state"], "closed")
        with self.assertRaises(ValueError):
            s.register_partition({**row, "path": self.path}, new)  # another closed version is never overwritten
        with self.assertRaises(ValueError):
            s.register_partition({**row, "sha256": "0" * 64}, new)
        with self.assertRaises(ValueError):
            s.read_partition("../outside.csv")
        self.assertEqual(s.read_partition(self.path), self.data)

    def test_a_missing_store_is_empty_not_an_error(self):
        s = tsmirror.ContractStore(self.root.parent / "nowhere")
        self.assertEqual(s.changed_since(None), ([], None))
        self.assertEqual(s.bytes_by_dataset(), {})
        self.assertIsNone(s.partition("a/b.csv"))


if __name__ == "__main__":
    unittest.main()
