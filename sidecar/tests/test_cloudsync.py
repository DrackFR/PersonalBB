"""Personal data in the account (cloudsync.py) against the fake accounts server: table classification guard, the
data-key encryption, and the one-machine-at-a-time flow between two simulated computers — first upload, pull on a
new computer, push after a change, pull of the other computer's change, conflict and both resolutions, restore of an
older version, the data key surviving a password change (vault) and a vault reset (recovery code), the database
bound to its account, and versions written by a newer PersonalBB refused."""

import _isolation  # noqa: F401

import base64
import gzip
import json
import os
import shutil
import sqlite3
import unittest
import zlib
from unittest import mock

from personalbb_worker import ai_exposure, cloudsync, config, license, schema, secrets, store, vault
from test_license import FAKE, Wire

PASSWORD = "cavalo correto 42"


class ClassificationTest(unittest.TestCase):
    def test_every_personal_or_private_table_is_classified(self):
        tables = {n for n, o in schema.CATALOGUE.items() if o.kind in ("table", "virtual")}
        open_ = [n for n in tables if ai_exposure.TABLES.get(n) != ai_exposure.PUBLIC
                 and n not in cloudsync.SYNC_TABLES and n not in cloudsync.LOCAL_TABLES]
        self.assertEqual(open_, [], "classify these tables in cloudsync.SYNC_TABLES or LOCAL_TABLES")

    def test_lists_name_catalogued_tables_only_and_do_not_overlap(self):
        tables = {n for n, o in schema.CATALOGUE.items() if o.kind in ("table", "virtual")}
        self.assertEqual([t for t in cloudsync.SYNC_TABLES if t not in tables], [])
        self.assertEqual([t for t in cloudsync.LOCAL_TABLES if t not in tables], [])
        self.assertEqual(set(cloudsync.SYNC_TABLES) & set(cloudsync.LOCAL_TABLES), set())
        self.assertEqual(len(set(cloudsync.SYNC_TABLES)), len(cloudsync.SYNC_TABLES))
        self.assertEqual([t for t in cloudsync.SYNC_TABLES if ai_exposure.TABLES.get(t) == ai_exposure.PUBLIC], [])

    def test_status_route_is_never_for_the_assistant(self):
        self.assertEqual(ai_exposure.route_class(r"^/api/cloud/status$"), ai_exposure.NEVER)


class CryptoTest(unittest.TestCase):
    DK = bytes(range(32))

    def test_roundtrip_and_tamper(self):
        plain = ("ação ✓ " * 5000).encode()
        blob = cloudsync.seal(self.DK, "manifest", plain)
        self.assertEqual(cloudsync.unseal(self.DK, "manifest", blob), plain)
        self.assertNotIn(b"a\xc3\xa7", base64.urlsafe_b64decode(blob[3:]))
        raw = bytearray(base64.urlsafe_b64decode(blob[3:]))
        for i in (0, 20, len(raw) - 1):
            bad = bytearray(raw)
            bad[i] ^= 1
            with self.assertRaises(ValueError):
                cloudsync.unseal(self.DK, "manifest", "d1." + base64.urlsafe_b64encode(bytes(bad)).decode())
        for args in ((bytes(32), "manifest", blob), (self.DK, "recovery", blob), (self.DK, "manifest", blob[:-8]),
                     (self.DK, "manifest", None), (self.DK, "manifest", "v1." + blob[3:])):
            with self.assertRaises(ValueError):
                cloudsync.unseal(*args)
        self.assertEqual(cloudsync.unseal(self.DK, "manifest", cloudsync.seal(self.DK, "manifest", b"")), b"")

    def test_ids_are_keyed_and_stable(self):
        self.assertEqual(cloudsync.blob_id(self.DK, b"x"), cloudsync.blob_id(self.DK, b"x"))
        self.assertNotEqual(cloudsync.blob_id(self.DK, b"x"), cloudsync.blob_id(bytes(32), b"x"))
        self.assertRegex(cloudsync.blob_id(self.DK, b"x"), r"^[0-9a-f]{32}$")
        self.assertRegex(cloudsync.key_check(self.DK), r"^[A-Za-z0-9_-]{32}$")

    def test_recovery_code(self):
        code = cloudsync.new_recovery_code()
        self.assertRegex(code, r"^([0-9A-HJKMNP-TV-Z]{5}-){4}[0-9A-HJKMNP-TV-Z]{5}$")
        k = cloudsync._recovery_key(code, "Maria")
        self.assertEqual(k, cloudsync._recovery_key(code.lower().replace("-", " "), "maria"))
        with self.assertRaises(ValueError):
            cloudsync._norm_code("ABC")

    def test_ddl_is_made_idempotent_and_only_create_statements_run(self):
        conn = sqlite3.connect(":memory:")
        ddl = ["CREATE TABLE x (a INTEGER PRIMARY KEY, b TEXT)", "CREATE INDEX ix_x_b ON x(b)",
               "CREATE TRIGGER tx AFTER INSERT ON x BEGIN SELECT 1; END"]
        cloudsync._create_from_ddl(conn, "x", ddl)
        cloudsync._create_from_ddl(conn, "x", ddl)
        self.assertEqual(sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master")), ["ix_x_b", "tx", "x"])
        with self.assertRaises(ValueError):
            cloudsync._create_from_ddl(conn, "x", ["DROP TABLE x"])


class FlowTest(unittest.TestCase):
    """Computers are simulated on the one test database: "switching" saves this computer's local state (secure store,
    kv state, its data) and puts the other's in place."""

    def setUp(self):
        self.local = {}
        self.fake = FAKE.FakeAuth()
        self.fake._new_user("maria", "Maria", "user", PASSWORD, "password")
        self.wire = Wire(self.fake)
        self.patches = [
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
        self.wipe()
        cloudsync._mem.clear()

    def tearDown(self):
        self.wipe()
        vault.forget()
        cloudsync._mem.clear()
        for p in reversed(self.patches):
            p.stop()

    # ---------------------------------------------------------------- helpers

    def wipe(self):
        """This computer as new: no synced rows, no cloud state, no strategy files."""
        conn = store.db()
        for t in cloudsync.SYNC_TABLES:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
                conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM kv WHERE k LIKE 'cloud:%'")
        conn.execute("DELETE FROM kv WHERE k IN (%s)" % ",".join("?" * len(cloudsync.KV_KEYS)), cloudsync.KV_KEYS)
        conn.commit()
        d = config.STATE_DIR / "algos"
        if d.is_dir():
            for p in d.glob("*.py"):
                p.unlink()

    def sign_in(self, password=PASSWORD, username="maria"):
        out = license.h_login({"username": username, "password": password})
        self.assertTrue(out["ok"], out)

    def add_txn(self, ticker, qty=1.0):
        store.db().execute("INSERT INTO ledger_txn (trade_date, account, kind, ticker, qty, price, amount, created_at) "
                           "VALUES ('2026-11-20', 'XP', 'BUY', ?, ?, 10, ?, '2026-11-20T10:00:00')", (ticker, qty, -10 * qty))
        store.db().commit()

    def tickers(self):
        return sorted(r["ticker"] for r in store.rows("SELECT ticker FROM ledger_txn"))

    def computer(self):
        """Everything that differs between two computers, to put back later."""
        return {"local": dict(self.local), "kv": store.rows("SELECT k, v FROM kv WHERE k LIKE 'cloud:%'"),
                "ledger": store.rows("SELECT * FROM ledger_txn"),
                "saved": store.kv_get("geqs:saved"),
                "files": {p.name: p.read_text(encoding="utf-8") for p in (config.STATE_DIR / "algos").glob("*.py")}}

    def switch_to(self, c):
        self.wipe()
        self.local.clear()
        self.local.update(c["local"])
        conn = store.db()
        for r in c["kv"]:
            conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (r["k"], r["v"]))
        for r in c["ledger"]:
            conn.execute(f"INSERT INTO ledger_txn ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", list(r.values()))
        if c["saved"] is not None:
            conn.execute("INSERT INTO kv(k, v) VALUES ('geqs:saved', ?)", (c["saved"],))
        conn.commit()
        for name, text in c["files"].items():
            (config.STATE_DIR / "algos" / name).write_text(text, encoding="utf-8")
        cloudsync._mem.clear()
        vault.invalidate()

    def server(self):
        return self.fake.data["maria"]

    def settle(self):
        """Two ticks: a change is uploaded once it stayed the same for one tick."""
        cloudsync.tick()
        return cloudsync.tick()

    # ---------------------------------------------------------------- tests

    def test_isolated_profile_never_talks_to_the_real_account(self):
        self.sign_in()
        with mock.patch.dict(os.environ, {"PERSONALBB_PROFILE": "dev"}),                 mock.patch.object(license, "AUTH_URL", "https://" + cloudsync.REAL_AUTH_HOST):
            self.assertEqual(cloudsync.h_status({})["reason"], "isolated")
            self.assertEqual(cloudsync.h_enable({})["code"], "isolated")
        self.assertNotIn("maria", self.fake.data)

    def test_off_until_turned_on_and_needs_a_session(self):
        self.assertEqual(cloudsync.h_status({})["reason"], "signed_out")
        self.sign_in()
        st = cloudsync.h_status({})
        self.assertEqual((st["enabled"], st["reason"]), (False, "off"))
        self.assertEqual(cloudsync.tick()["reason"], "off")
        self.assertNotIn("maria", self.fake.data)

    def _rms_doc(self):
        from personalbb_worker import rms
        shutil.rmtree(rms.files_dir(), ignore_errors=True)
        with mock.patch.object(rms, "FREEZE_ON_SAVE", False):
            return rms, rms.create_doc({"title": "Nota", "body": "texto", "doc_type": "note"})

    def test_attachment_files_travel_in_chunks(self):
        rms, d = self._rms_doc()
        big = os.urandom(cloudsync.BIN_CHUNK * 2 + 123)  # three chunks
        a1 = rms.attach(d["id"], "modelo.bin", big, "application/octet-stream", text="")
        a2 = rms.attach(d["id"], "nota.txt", b"relatorio trimestral", "text/plain", text="relatorio trimestral")
        self.sign_in()
        st = cloudsync.enable()
        self.assertEqual((st["head"], st["base"]), (1, 1), st)
        self.assertNotIn("relatorio", json.dumps({k: v for k, v in self.server().items() if k != "meta"}, default=str))
        a = self.computer()

        # computer B: empty, no attachment files; turning on brings the rows and the files
        self.local.clear()
        self.wipe()
        shutil.rmtree(rms.files_dir())
        license._signed_out()
        self.sign_in()
        st = cloudsync.enable()
        self.assertEqual((st["base"], st["applied_gen"]), (1, 1), st)
        self.assertEqual((rms.files_dir() / a1["sha256"]).read_bytes(), big)
        self.assertEqual(rms.attachment_bytes(a2["id"])[1], b"relatorio trimestral")
        self.assertTrue(rms.attachment_text(a2["id"])["has_file"])

        # nothing changed on B: its digest equals the version's, so no new upload
        put_before = self.wire.names().count("pbb_data_put")
        self.settle()
        self.assertEqual(self.wire.names().count("pbb_data_put"), put_before)
        self.assertIsNotNone(a)

    def test_attachment_budget_damage_and_local_copy(self):
        rms, d = self._rms_doc()
        dk = b"k" * 32
        old = rms.attach(d["id"], "a.txt", b"x" * 10, "text/plain", text="")
        mid = rms.attach(d["id"], "b.txt", b"y" * 10, "text/plain", text="")
        new = rms.attach(d["id"], "c.txt", b"z" * 10, "text/plain", text="")
        rel = lambda a: f"{cloudsync.BIN_DIR}/{a['sha256']}"
        with mock.patch.object(cloudsync, "BIN_BUDGET", 25):  # room for the two newest
            snap = cloudsync.collect(dk)
        self.assertEqual(set(snap.manifest["bins"]), {rel(new), rel(mid)})
        self.assertEqual(snap.bins_skipped, 1)
        st = {}
        with mock.patch.object(cloudsync, "_forget_server"):
            cloudsync._committed(st, {"gen": 7}, snap)
        self.assertEqual((st["base_gen"], st["files_skipped"]), (7, 1))  # shown by the SOURCES card (cloud.ts)
        with_bins = snap.digest()
        # a file whose bytes no longer match its name is never uploaded
        (rms.files_dir() / new["sha256"]).write_bytes(b"damaged")
        snap = cloudsync.collect(dk)
        self.assertEqual(set(snap.manifest["bins"]), {rel(old), rel(mid)})
        self.assertNotEqual(snap.digest(), with_bins)
        # the plain local copy keeps the list but not the bytes (they stay in place on apply)
        path = cloudsync._save_local_copy(snap, "test")
        with gzip.open(path, "rb") as f:
            copy = json.loads(f.read())
        self.assertEqual(set(copy["manifest"]["bins"]), {rel(old), rel(mid)})
        self.assertFalse(set(copy["pages"]) & set(cloudsync._bin_ids(snap.manifest)))
        # applying: only well-formed chunks whose bytes match the name are written; nothing is deleted
        target = rms.files_dir() / old["sha256"]
        target.unlink()
        pages = {bid: json.loads(zlib.decompress(snap.pages[bid])) for bid in cloudsync._bin_ids(snap.manifest)}
        bad = {k: [dict(pages[i], d=base64.b64encode(b"other").decode()) for i in v] for k, v in snap.manifest["bins"].items()}
        cloudsync._apply_bins(snap.manifest["bins"], {i: p for (k, ids), ps in zip(snap.manifest["bins"].items(),
                                                                                   bad.values()) for i, p in zip(ids, ps)})
        self.assertFalse(target.exists())
        cloudsync._apply_bins(snap.manifest["bins"], pages)
        self.assertEqual(target.read_bytes(), b"x" * 10)
        self.assertTrue((rms.files_dir() / new["sha256"]).exists())  # not in the version, still not deleted

    def test_two_computers_one_at_a_time(self):
        # computer A: data, sign in, turn on -> first version
        self.add_txn("PETR4")
        store.kv_set("geqs:saved", '{"Value":{"pe":"<10"}}')
        algos = config.STATE_DIR / "algos"
        algos.mkdir(parents=True, exist_ok=True)
        (algos / "MyStrategy.py").write_text("class MyStrategy: pass\n", encoding="utf-8")
        self.sign_in()
        st = cloudsync.enable()
        self.assertTrue(st["enabled"], st)
        self.assertEqual((st["head"], st["base"]), (1, 1))
        dump = json.dumps({k: v for k, v in self.server().items() if k != "meta"}, default=str)
        for secret in ("PETR4", "MyStrategy", "Value", "<10"):
            self.assertNotIn(secret, dump)
        self.assertIn(cloudsync.VAULT_ITEM, self.fake.vaults["maria"]["items"])
        a = self.computer()

        # computer B: new, empty; signs in, turns on -> receives A's data
        self.local.clear()
        self.wipe()
        (algos / "Other.py").unlink(missing_ok=True)
        license._signed_out()
        self.sign_in()
        st = cloudsync.enable()
        self.assertEqual((st["base"], st["applied_gen"]), (1, 1), st)
        self.assertEqual(self.tickers(), ["PETR4"])
        self.assertEqual(store.kv_get("geqs:saved"), '{"Value":{"pe":"<10"}}')
        self.assertEqual((algos / "MyStrategy.py").read_text(encoding="utf-8"), "class MyStrategy: pass\n")

        # B changes -> uploaded once stable; only the changed page travels
        self.add_txn("VALE3")
        put_before = self.wire.names().count("pbb_data_put")
        first = cloudsync.tick()
        self.assertEqual(first["head"], 1)  # changed during this tick: not uploaded yet
        st = cloudsync.tick()
        self.assertEqual((st["head"], st["base"]), (2, 2), st)
        self.assertEqual(self.wire.names().count("pbb_data_put"), put_before + 1)
        last_put = [args for fn, args in self.wire.calls if fn == "pbb_data_put"][-1]
        self.assertEqual(len(last_put["p_blobs"]), 1)
        b = self.computer()

        # back on A (still at version 1, unchanged): pulls B's change. Both simulated computers share one device id,
        # so B's sign-in ended A's session: A signs in again.
        self.switch_to(a)
        license._signed_out()
        self.sign_in()
        st = cloudsync.tick()
        self.assertEqual((st["base"], st["applied_gen"], st["conflict"]), (2, 2, None), st)
        self.assertEqual(self.tickers(), ["PETR4", "VALE3"])
        self.assertIsNotNone(b)

    def test_conflict_keep_remote_saves_this_computer_as_side_version(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        a = self.computer()
        self.add_txn("ITUB4")                 # "B" moves the head
        self.settle()
        self.switch_to(a)
        self.add_txn("BBDC4")                 # A changed too, offline
        st = cloudsync.tick()
        self.assertEqual(st["conflict"]["kind"], "both", st)
        self.assertEqual(sorted(self.tickers()), ["BBDC4", "PETR4"])  # nothing applied or uploaded
        self.assertEqual(cloudsync.tick()["head"], 2)
        st = cloudsync.resolve("remote")
        self.assertIsNone(st["conflict"])
        self.assertEqual(self.tickers(), ["ITUB4", "PETR4"])
        sides = [v for v in st["versions"] if v["kind"] == "side"]
        self.assertEqual(len(sides), 1)
        with gzip.open(st["last_copy"]) as f:
            copy = json.loads(f.read())
        self.assertIn("BBDC4", json.dumps(copy["pages"]))
        # the side version holds A's data: restoring it brings BBDC4 back and makes it the head
        st = cloudsync.restore(sides[0]["gen"])
        self.assertEqual(self.tickers(), ["BBDC4", "PETR4"])
        self.assertEqual(st["versions"][0]["kind"], "restore")
        self.assertEqual(st["head"], st["base"])

    def test_conflict_keep_local_becomes_head(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        a = self.computer()
        self.add_txn("ITUB4")
        self.settle()
        self.switch_to(a)
        self.add_txn("BBDC4")
        self.assertIsNotNone(cloudsync.tick()["conflict"])
        st = cloudsync.resolve("local")
        self.assertEqual((st["head"], st["base"], st["conflict"]), (3, 3, None))
        self.assertEqual(self.tickers(), ["BBDC4", "PETR4"])

    def test_new_computer_with_its_own_data_asks_first(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        self.local.pop(cloudsync.KEY_SECRET)
        self.wipe()
        self.add_txn("WEGE3")  # this computer already had a ledger of its own
        st = cloudsync.enable()
        self.assertEqual(st["conflict"]["kind"], "first", st)
        self.assertEqual(self.tickers(), ["WEGE3"])

    def test_password_change_keeps_the_data_key_reachable(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        out = license.h_password({"current": PASSWORD, "new": "outra senha boa 7"})
        self.assertTrue(out["ok"], out)
        self.local.clear()   # a new computer with the new password
        self.wipe()
        license._signed_out()
        self.sign_in("outra senha boa 7")
        st = cloudsync.enable()
        self.assertEqual(self.tickers(), ["PETR4"], st)

    def test_recovery_code_after_vault_reset(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        code = cloudsync.h_recovery({})["code"]
        self.assertTrue(cloudsync.status(refresh=True)["recovery"])
        sess = {"p_username": "maria", "p_device": license.device_hash(), "p_token": license._session()[1]}
        self.fake.pbb_vault_reset(**sess)    # the vault (and the data key in it) is gone
        self.local.pop(cloudsync.KEY_SECRET)  # and this is a new computer
        self.wipe()
        out = cloudsync.h_enable({})
        self.assertEqual(out["code"], "need_key", out)
        with self.assertRaisesRegex(ValueError, "incorreto"):
            cloudsync.recover(cloudsync.new_recovery_code())
        st = cloudsync.recover(code)
        self.assertEqual(self.tickers(), ["PETR4"], st)
        self.assertIn(cloudsync.VAULT_ITEM, self.fake.vaults["maria"]["items"])  # put back in the vault

    def test_database_is_bound_to_its_account(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        self.fake._new_user("joao", "João", "user", PASSWORD, "password")
        license._signed_out()
        self.sign_in(username="joao")
        out = cloudsync.h_enable({})
        self.assertEqual(out["code"], "owner", out)
        self.assertEqual(cloudsync.h_sync({})["reason"], "off")
        self.assertNotIn("joao", self.fake.data)

    def test_newer_version_is_refused_and_nothing_changes(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        dk = cloudsync._local_key()
        snap = cloudsync.collect(dk)
        snap.manifest["tables"]["ledger_txn"]["cols"] = snap.manifest["tables"]["ledger_txn"]["cols"] + ["new_col"]
        sess = cloudsync._session()
        cloudsync._upload(sess, dk, snap, 1, "auto")
        self.add_txn("VALE3")
        cloudsync._load_state("maria")
        st = cloudsync.tick()
        self.assertIn("conflict", st)  # dirty + moved head = conflict, never a silent apply
        with self.assertRaisesRegex(ValueError, "mais novo"):
            cloudsync.resolve("remote")
        self.assertEqual(self.tickers(), ["PETR4", "VALE3"])

    def test_purge_removes_account_data_and_key_only(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        st = cloudsync.h_purge({"confirm": "APAGAR"})
        self.assertFalse(st["enabled"])
        self.assertNotIn("maria", self.fake.data)
        self.assertNotIn(cloudsync.VAULT_ITEM, self.fake.vaults["maria"]["items"])
        self.assertNotIn(cloudsync.KEY_SECRET, self.local)
        self.assertEqual(self.tickers(), ["PETR4"])
        with self.assertRaises(ValueError):
            cloudsync.h_purge({})

    def test_tampered_block_is_refused(self):
        self.add_txn("PETR4")
        self.sign_in()
        cloudsync.enable()
        blobs = self.server()["blobs"]
        bid = next(iter(blobs))
        other = next(b for b in blobs if b != bid) if len(blobs) > 1 else None
        if other:
            blobs[bid]["body"] = blobs[other]["body"]  # a block served under another id
        else:
            blobs[bid]["body"] = blobs[bid]["body"][:-4] + "AAAA"
        dk = cloudsync._local_key()
        with self.assertRaises((ValueError, zlib.error)):
            cloudsync._download(cloudsync._session(), dk, 1)


if __name__ == "__main__":
    unittest.main()
