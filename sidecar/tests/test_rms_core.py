"""RMS core (rms.py): documents, versions, fields published with notes, comments, attachments, KPI log, saved
searches and alerts, templates, ticker detection, data snapshot, meta — offline, with a stand-in price path."""

from _isolation import TMP as _TMP  # noqa: F401

import base64
import hashlib
import json
import os
import re
import shutil
import sys
import time
import types
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, rms, store

TODAY = "2026-01-20"
SEARCH_MOD = "personalbb_worker.rmssearch"
OFFICE_MOD = "personalbb_worker.rmsoffice"


class Prices:
    """prices_fn stand-in: 60 daily bars ending TODAY (close 10 + 0.1·i, last 16); .fail makes every ticker raise."""

    def __init__(self, last=16.0):
        self.last, self.fail, self.calls = last, False, 0

    def __call__(self, ticker):
        self.calls += 1
        if self.fail:
            raise LookupError("sem preços")
        end = date.fromisoformat(TODAY)
        bars = [{"date": (end - timedelta(days=59 - i)).isoformat(), "close": round(10 + 0.1 * i, 4)} for i in range(59)]
        bars.append({"date": TODAY, "close": self.last})
        return {"security": {"ticker": ticker}, "bars": bars, "sources": ["test"]}


class Base(unittest.TestCase):
    def setUp(self):
        self.p = Prices()
        conn = rms.db()
        for tbl in ("rms_doc", "rms_doc_ticker", "rms_doc_version", "rms_attachment", "rms_comment", "rms_field_value",
                    "rms_kpi", "rms_search"):
            conn.execute(f"DELETE FROM {tbl}")
        conn.execute("DELETE FROM rms_field_def WHERE builtin=0")
        if rms.fts_available():
            conn.execute("DELETE FROM rms_fts")
        conn.execute("DELETE FROM kv WHERE k=? OR k LIKE 'yf:qs:PETR4.SA:%'", (rms.DEFAULTS_KEY,))
        conn.execute("DELETE FROM security WHERE source='rms-test' OR ticker IN ('PETR4','PETR3','ITUB4','ITUB3','VALE3')")
        conn.execute("DELETE FROM company WHERE source='rms-test' OR cd_cvm IN ('9512','19348','4170')")
        conn.commit()
        shutil.rmtree(rms.files_dir(), ignore_errors=True)
        rms._name_idx.update(at=0.0, n=-1)
        def no_network(t, prices_fn=None):  # the worker's own price path is never used here (offline tests)
            if prices_fn is None:
                raise AssertionError(f"price_path({t}) without a stand-in prices_fn")
            return real_price_path(t, prices_fn)

        real_price_path = rms.price_path
        for p in (mock.patch.object(rms, "today", return_value=TODAY), mock.patch.dict(sys.modules, {SEARCH_MOD: None}),
                  mock.patch.object(rms, "price_path", side_effect=no_network)):
            p.start()
            self.addCleanup(p.stop)

    def mk(self, **kw):
        doc = {"title": "Petrobras: Thesis Note", "body": "## Tese\nMargem de refino alta.", "doc_type": "thesis",
               "tickers": "petr4", "tags": ["oil", "#Value"], **kw}
        return rms.create_doc(doc, self.p)


class DocumentTest(Base):
    def test_create_defaults_get_and_list(self):
        rms.op({"op": "defaults", "owner": "Ana", "team": "Equities BR"})
        d = self.mk(tickers="petr4, vale3")
        self.assertEqual(d["tickers"], ["PETR4", "VALE3"])
        self.assertEqual(d["tags"], ["oil", "value"])
        self.assertEqual((d["owner"], d["team"], d["status"], d["version"], d["doc_date"]),
                         ("Ana", "Equities BR", "published", 1, TODAY))
        self.assertEqual(d["comments"], [])
        self.assertEqual(d["versions"], [])
        self.assertIn("Margem de refino", d["excerpt"])
        other = rms.create_doc({"title": "Ideia nova", "doc_type": "new_idea", "tickers": ["NVDA.US"], "status": "draft",
                                "owner": "Bia"}, self.p)
        self.assertEqual(other["owner"], "Bia")
        rms.add_comment(d["id"], "boa")
        lst = rms.list_docs()
        self.assertEqual(lst["total"], 2)
        by_id = {x["id"]: x for x in lst["docs"]}
        self.assertEqual(by_id[d["id"]]["n_comments"], 1)
        self.assertEqual(by_id[d["id"]]["n_attachments"], 0)
        self.assertEqual([x["id"] for x in rms.list_docs(ticker="vale3")["docs"]], [d["id"]])
        self.assertEqual([x["id"] for x in rms.list_docs(tag="value")["docs"]], [d["id"]])
        self.assertEqual([x["id"] for x in rms.list_docs(doc_type="new_idea")["docs"]], [other["id"]])
        self.assertEqual([x["id"] for x in rms.list_docs(status="draft")["docs"]], [other["id"]])
        self.assertEqual([x["id"] for x in rms.list_docs(owner="bia")["docs"]], [other["id"]])
        self.assertEqual([x["id"] for x in rms.list_docs(q="refino")["docs"]], [d["id"]])
        self.assertEqual([x["title"] for x in rms.list_docs(sort="title")["docs"]], ["Ideia nova", "Petrobras: Thesis Note"])
        self.assertEqual(rms.list_docs(limit=1, offset=1)["total"], 2)
        self.assertEqual(len(rms.list_docs(limit=1, offset=1)["docs"]), 1)
        with self.assertRaises(ValueError):
            rms.list_docs(sort="price")
        h = rms.h_docs({"ticker": "PETR4", "limit": "10"})
        self.assertEqual(h["total"], 1)

    def test_validation_and_caps(self):
        bad = [{"title": " "}, {"doc_type": "memo"}, {"status": "live"}, {"tickers": "petr4!"},
               {"tickers": [f"T{i}X" for i in range(31)]}, {"tags": [f"t{i}" for i in range(21)]},
               {"body": "x" * (rms.MAX_BODY + 1)}, {"doc_date": "2026-13-01"}, {"fields": {"PETR4": {"UD_NOPE_X": 1}}},
               {"fields": {"PETR4": {rms.F_REC: "Strong Buy"}}}, {"fields": ["x"]}]
        for b in bad:
            with self.subTest(b=b), self.assertRaises(ValueError):
                self.mk(**b)
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM rms_doc")["n"], 0)
        # an imported document is trimmed, not refused
        d = self.mk(source="import:docx", body="y" * (rms.MAX_BODY + 10), tickers=[f"T{i}X" for i in range(35)] + ["bad tick"])
        self.assertEqual(len(d["body"]), rms.MAX_BODY)
        self.assertEqual(len(d["tickers"]), rms.MAX_TICKERS)
        with self.assertRaises(rms.NotFound) as cm:
            rms.get_doc(999999)
        self.assertEqual(cm.exception.status, 404)
        self.assertIsInstance(cm.exception, LookupError)

    def test_update_versions_conflict_and_restore(self):
        d = self.mk()
        u = rms.update_doc(d["id"], {"body": "## Tese\nNova versão."}, base_version=1, prices_fn=self.p)
        self.assertEqual(u["version"], 2)
        self.assertEqual([v["version"] for v in u["versions"]], [1])
        self.assertEqual(u["title"], d["title"])  # keys not given are kept
        self.assertEqual(rms.get_version(d["id"], 1)["body"], "## Tese\nMargem de refino alta.")
        self.assertTrue(rms.get_version(d["id"], 2)["current"])
        with self.assertRaises(rms.NotFound):
            rms.get_version(d["id"], 7)
        with self.assertRaises(ValueError) as cm:
            rms.update_doc(d["id"], {"body": "stale edit"}, base_version=1)
        self.assertTrue(str(cm.exception).startswith("conflito / conflict"))
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(cm.exception.payload["version"], 2)
        # nothing changed: no new version
        same = rms.update_doc(d["id"], {"body": "## Tese\nNova versão."}, base_version=2)
        self.assertEqual(same["version"], 2)
        # metadata only: version goes up, no text version saved
        meta = rms.update_doc(d["id"], {"team": "Macro"})
        self.assertEqual((meta["version"], len(meta["versions"])), (3, 1))
        r = rms.op({"op": "restore_version", "id": d["id"], "version": 1}, self.p)["doc"]
        self.assertEqual(r["body"], "## Tese\nMargem de refino alta.")
        self.assertEqual(r["version"], 4)
        self.assertEqual([v["version"] for v in r["versions"]], [3, 1])
        self.assertEqual(rms.h_version({}, str(d["id"]), "3")["body"], "## Tese\nNova versão.")
        # the ticker index and the search index follow every write
        rms.update_doc(d["id"], {"tickers": ["VALE3"]})
        self.assertEqual([x["ticker"] for x in store.rows("SELECT ticker FROM rms_doc_ticker WHERE doc_id=?", (d["id"],))],
                         ["VALE3"])
        if rms.fts_available():
            hit = store.one("SELECT rowid FROM rms_fts WHERE rms_fts MATCH ?", ("refino",))
            self.assertEqual(hit["rowid"], d["id"])

    @unittest.skipUnless(rms.fts_available(), "SQLite without FTS5")
    def test_index_follows_rows_replaced_behind_the_module(self):
        """A cloud-sync version or a restore replaces rms_doc rows without reindex(): ensure_index() (run by every
        search) re-indexes what changed, adds missing rows, drops rows of deleted documents, and is a no-op after."""
        a = self.mk(body="## Tese\nMargem de refino alta.")
        b = self.mk(body="## Tese\nMinério em alta.")
        self.assertEqual(rms.ensure_index(), 0)
        conn = rms.db()
        with conn:  # what applying another computer's version does: whole rows, other updated_at, no reindex()
            conn.execute("UPDATE rms_doc SET body=?, updated_at=? WHERE id=?",
                         ("## Tese\nDividendos extraordinários.", "2099-01-01T00:00:00+00:00", a["id"]))
            conn.execute("DELETE FROM rms_doc WHERE id=?", (b["id"],))
            cur = conn.execute("INSERT INTO rms_doc (title, body, doc_type, tickers, tags, topics, status, doc_date, "
                               "created_at, updated_at) VALUES ('Synced', 'Capex de celulose', 'note', '[]', '[]', '[]', "
                               "'published', ?, ?, ?)", (TODAY, "2099-01-01T00:00:00+00:00", "2099-01-01T00:00:00+00:00"))
        c_id = cur.lastrowid
        match = lambda q: [r["rowid"] for r in store.rows("SELECT rowid FROM rms_fts WHERE rms_fts MATCH ?", (q,))]
        self.assertEqual(match("refino"), [a["id"]])  # stale before the check
        self.assertEqual(rms.ensure_index(), 3)  # a changed, c missing, b orphaned
        self.assertEqual(match("refino"), [])
        self.assertEqual(match("dividendos"), [a["id"]])
        self.assertEqual(match("celulose"), [c_id])
        self.assertEqual(match("minerio"), [])
        self.assertEqual(rms.ensure_index(), 0)
        # an attachment row arriving the same way changes the document's stamp too
        with conn:
            conn.execute("INSERT INTO rms_attachment (doc_id, name, mime, size, sha256, text, created_at) "
                         "VALUES (?, 'a.txt', 'text/plain', 3, ?, 'debentures incentivadas', ?)",
                         (c_id, "0" * 64, "2099-01-01T00:00:00+00:00"))
        self.assertEqual(rms.ensure_index(), 1)
        self.assertEqual(match("debentures"), [c_id])
        # the search route runs the check itself
        with conn:
            conn.execute("UPDATE rms_doc SET title='Synced', body='Fusão no varejo', updated_at=? WHERE id=?",
                         ("2099-02-01T00:00:00+00:00", c_id))
        with mock.patch.dict(sys.modules):  # Base blocks the search module for the other tests: import it here
            sys.modules.pop(SEARCH_MOD, None)
            import importlib
            rmssearch = importlib.import_module(SEARCH_MOD)
            self.assertEqual([x["id"] for x in rmssearch.search({"q": "varejo"})["docs"]], [c_id])

    @unittest.skipUnless(rms.fts_available(), "SQLite without FTS5")
    def test_index_without_stamp_column_is_rebuilt(self):
        d = self.mk(body="## Tese\nMargem de refino alta.")
        conn = rms.db()
        conn.executescript("DROP TABLE rms_fts; CREATE VIRTUAL TABLE rms_fts USING fts5(title, body, tickers, tags, "
                           "extra, tokenize='unicode61 remove_diacritics 2');")
        rms._ready.discard(id(conn))
        rms.db()
        self.assertIn("stamp", [r[1] for r in conn.execute("PRAGMA table_info(rms_fts)").fetchall()])
        self.assertEqual(rms.ensure_index(), 1)
        self.assertEqual([r["rowid"] for r in store.rows("SELECT rowid FROM rms_fts WHERE rms_fts MATCH ?", ("refino",))],
                         [d["id"]])

    def test_delete_archive_pin_duplicate(self):
        d = self.mk(fields={"PETR4": {rms.F_REC: "Buy"}})
        rms.update_doc(d["id"], {"body": "v2"})
        rms.add_comment(d["id"], "c1")
        rms.attach(d["id"], "model.xlsx", b"bytes-1", text="sheet")
        k = rms.kpi_save({"ticker": "PETR4", "name": "Refining margin", "period": "Q4 25", "expected": 10, "doc_id": d["id"]})
        other = self.mk(title="Outra")
        self.assertEqual(rms.list_docs()["docs"][0]["id"], other["id"])  # newest first (same date, higher id)
        rms.pin_doc(d["id"], True)
        self.assertEqual(rms.list_docs()["docs"][0]["id"], d["id"])  # pinned first
        dup = rms.duplicate_doc(d["id"], self.p)
        self.assertEqual((dup["status"], dup["title"], dup["fields_set"]), ("draft", "Petrobras: Thesis Note (cópia)", []))
        self.assertEqual([a["sha256"] for a in dup["attachments"]], [hashlib.sha256(b"bytes-1").hexdigest()])
        a = rms.archive_doc(other["id"], True)
        self.assertEqual(a["status"], "archived")
        self.assertNotIn(other["id"], [x["id"] for x in rms.list_docs()["docs"]])
        self.assertEqual([x["id"] for x in rms.list_docs(status="archived")["docs"]], [other["id"]])
        self.assertEqual(rms.archive_doc(other["id"], False)["status"], "published")
        out = rms.op({"op": "delete", "id": d["id"]})
        self.assertEqual(out, {"ok": True, "deleted": d["id"]})
        for tbl in ("rms_doc_ticker", "rms_doc_version", "rms_comment", "rms_attachment"):
            self.assertEqual(store.one(f"SELECT COUNT(*) AS n FROM {tbl} WHERE doc_id=?", (d["id"],))["n"], 0, tbl)
        self.assertEqual(rms.field_current("PETR4")[rms.F_REC]["doc_id"], None)  # the value stays, unlinked
        self.assertIsNone(store.one("SELECT doc_id FROM rms_kpi WHERE id=?", (k["id"],))["doc_id"])
        self.assertTrue((rms.files_dir() / hashlib.sha256(b"bytes-1").hexdigest()).exists())  # the copy still uses it
        rms.delete_doc(dup["id"])
        self.assertFalse((rms.files_dir() / hashlib.sha256(b"bytes-1").hexdigest()).exists())
        with self.assertRaises(rms.NotFound):
            rms.delete_doc(d["id"])


class FieldsTest(Base):
    def test_builtin_defs_come_back_after_the_table_is_replaced(self):
        # a cloud-sync version or a restore swaps rms_field_def after _db() seeded this connection
        conn = rms.db()
        with conn:
            conn.execute("DELETE FROM rms_field_def")
        self.assertEqual(rms.field_def(rms.F_TARGET)["field"], rms.F_TARGET)
        self.assertIsNone(rms.field_def("UD_NOT_A_FIELD"))
        with conn:
            conn.execute("DELETE FROM rms_field_def")
        self.assertLessEqual(rms.BUILTIN, {d["field"] for d in rms.field_defs()})
        with conn:
            conn.execute("DELETE FROM rms_field_def")
        rms.field_set("PETR4", {rms.F_TARGET: 40})
        self.assertEqual(rms.field_current("PETR4")[rms.F_TARGET]["value"], 40.0)

    def test_published_doc_sets_fields(self):
        d = self.mk(doc_date="2026-01-15", owner="Ana",
                    fields={"PETR4": {rms.F_REC: "buy", rms.F_TARGET: "45,5"}, "VALE3": {rms.F_STAGE: "idea"}})
        self.assertIn("VALE3", d["tickers"])  # a field's ticker joins the document
        cur = rms.field_current("PETR4")
        self.assertEqual((cur[rms.F_REC]["value"], cur[rms.F_TARGET]["value"]), ("Buy", 45.5))
        self.assertEqual((cur[rms.F_REC]["source"], cur[rms.F_REC]["doc_id"], cur[rms.F_REC]["as_of"], cur[rms.F_REC]["author"]),
                         ("note", d["id"], "2026-01-15", "Ana"))
        fs = {(e["ticker"], e["field"]): e for e in d["fields_set"]}
        self.assertEqual(set(fs), {("PETR4", rms.F_REC), ("PETR4", rms.F_TARGET), ("VALE3", rms.F_STAGE)})
        self.assertEqual((fs[("PETR4", rms.F_REC)]["old"], fs[("PETR4", rms.F_REC)]["new"]), (None, "Buy"))
        self.assertTrue(all(e.get("id") and not e.get("pending") for e in d["fields_set"]))
        # same values again: nothing new recorded
        u = rms.update_doc(d["id"], {"fields": {"PETR4": {rms.F_REC: "Buy"}}})
        self.assertEqual(len(u["fields_set"]), 3)
        self.assertEqual(len(rms.field_history("PETR4", rms.F_REC)), 1)

    def test_draft_keeps_fields_pending_until_published(self):
        d = self.mk(status="draft", fields={"PETR4": {rms.F_REC: "Hold", rms.F_TARGET: 30}})
        self.assertEqual(rms.field_current("PETR4"), {})
        self.assertTrue(all(e["pending"] for e in d["fields_set"]))
        d = rms.update_doc(d["id"], {"fields": {"PETR4": {rms.F_TARGET: 32}}})  # merged per field while a draft
        pend = {e["field"]: e["new"] for e in d["fields_set"]}
        self.assertEqual(pend, {rms.F_REC: "Hold", rms.F_TARGET: 32.0})
        p = rms.update_doc(d["id"], {"status": "published", "doc_date": "2026-01-18"}, prices_fn=self.p)
        cur = rms.field_current("PETR4")
        self.assertEqual((cur[rms.F_REC]["value"], cur[rms.F_TARGET]["value"], cur[rms.F_TARGET]["as_of"]),
                         ("Hold", 32.0, "2026-01-18"))
        self.assertFalse(any(e.get("pending") for e in p["fields_set"]))
        self.assertEqual(len(p["fields_set"]), 2)

    def test_field_set_skip_equal_since_current_and_undo(self):
        r1 = rms.field_set("petr4", {rms.F_STAGE: "IDEA"}, as_of="2025-10-01")
        r2 = rms.field_set("PETR4", {rms.F_STAGE: "idea"}, as_of="2025-11-01")
        self.assertEqual((len(r1["changed"]), r2["skipped"]), (1, [rms.F_STAGE]))
        rms.field_set("PETR4", {rms.F_STAGE: "WIP"}, as_of="2025-12-01")
        s = rms.since_current("PETR4", rms.F_STAGE)
        self.assertEqual((s["value"], s["since"]), ("WIP", "2025-12-01"))
        out = rms.op({"op": "fields", "ticker": "PETR4", "values": {rms.F_STAGE: "ACTIVE"}, "as_of": "2026-01-02"})
        self.assertEqual(out["current"][rms.F_STAGE]["value"], "ACTIVE")
        undo = rms.op({"op": "field_undo", "value_id": out["changed"][0]["id"]})
        self.assertEqual(undo["current"][rms.F_STAGE]["value"], "WIP")
        self.assertEqual(rms.tickers_with(rms.F_STAGE), ["PETR4"])
        with self.assertRaises(rms.NotFound):
            rms.field_undo(out["changed"][0]["id"])
        h = rms.h_field_history({"field": rms.F_STAGE.lower()}, "petr4")
        self.assertEqual([r["value"] for r in h["rows"]], ["IDEA", "WIP"])
        self.assertIn(rms.F_STAGE, rms.h_fields({}, "PETR4")["current"])
        with self.assertRaises(ValueError):
            rms.field_set("PETR4", {rms.F_INIT_DATE: "ontem"})

    def test_user_field_definitions(self):
        f = "UD_MY_SECTOR_VIEW"
        d = rms.op({"op": "field_def", "def": {"field": f.lower(), "label_en": "Sector view", "kind": "enum",
                                               "options": ["Overweight", {"value": "Underweight", "color": "down"}]}})["def"]
        self.assertEqual((d["field"], d["label_pt"], d["builtin"]), (f, "Sector view", False))
        self.assertEqual([o["value"] for o in d["options"]], ["Overweight", "Underweight"])
        rms.field_set("PETR4", {f: "overweight"})
        self.assertEqual(rms.field_current("PETR4")[f]["value"], "Overweight")
        rms.field_def_save({"field": f, "label_pt": "Visão setorial"})  # label change keeps the kind
        self.assertEqual(rms.field_def(f)["label_pt"], "Visão setorial")
        for bad in ({"field": f, "kind": "number"}, {"field": rms.F_REC, "label_en": "x"}, {"field": "UD_x", "label_en": "x"},
                    {"field": "UD_A_B", "label_en": "x", "kind": "enum", "options": []},
                    {"field": "UD_A_B", "label_en": "x", "kind": "blob"}, {"field": "UD_A_B"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rms.field_def_save(bad)
        with self.assertRaises(ValueError):
            rms.field_def_delete(f)  # has values
        with self.assertRaises(ValueError):
            rms.field_def_delete(rms.F_REC)
        out = rms.op({"op": "field_def_delete", "field": f, "force": True})
        self.assertEqual((out["deleted"], out["values_deleted"]), (f, 1))
        self.assertIsNone(rms.field_def(f))
        defs = rms.h_field_defs({})
        self.assertEqual([s["value"] for s in defs["stages"]][:2], ["IDEA", "WIP"])
        self.assertEqual(rms.h_fields.__name__, "h_fields")
        self.assertIs(next(fn for rx, fn in rms.ROUTES_GET if re.match(rx, "/api/rms/fields/defs")), rms.h_field_defs)


class CommentAttachmentTest(Base):
    def test_comment_threads(self):
        d = self.mk()
        other = self.mk(title="x")
        c1 = rms.op({"op": "comment", "id": d["id"], "body": "Rever a margem", "quote": "Margem de refino"})["comment"]
        c2 = rms.op({"op": "comment", "id": d["id"], "body": "ok", "parent_id": c1["id"]})["comment"]
        c3 = rms.op({"op": "comment", "id": d["id"], "body": "sub", "parent_id": c2["id"]})["comment"]
        self.assertEqual((c2["parent_id"], c1["resolved"]), (c1["id"], False))
        with self.assertRaises(ValueError):
            rms.add_comment(other["id"], "x", parent_id=c1["id"])
        with self.assertRaises(ValueError):
            rms.add_comment(d["id"], "  ")
        r = rms.op({"op": "comment_resolve", "comment_id": c1["id"], "resolved": True})
        self.assertTrue(r["comment"]["resolved"])
        e = rms.op({"op": "comment_edit", "comment_id": c2["id"], "body": "ok, feito"})
        self.assertEqual(e["comment"]["body"], "ok, feito")
        self.assertEqual(len(rms.get_doc(d["id"])["comments"]), 3)
        x = rms.op({"op": "comment_delete", "comment_id": c2["id"]})
        self.assertEqual(sorted(x["deleted"]), sorted([c2["id"], c3["id"]]))
        self.assertEqual([c["id"] for c in x["comments"]], [c1["id"]])
        with self.assertRaises(rms.NotFound):
            rms.edit_comment(c3["id"], "x")

    def test_attachments_on_disk_dedupe_and_download(self):
        d = self.mk()
        other = self.mk(title="Outra")
        data = b"%PDF-1.4 fake pdf bytes"
        sha = hashlib.sha256(data).hexdigest()
        a = rms.attach(d["id"], "C:\\docs\\Relatório 3T25.pdf", data, "application/pdf", text="EBITDA recorde no trimestre")
        path = rms.files_dir() / sha
        self.assertTrue(str(path).startswith(str(config.STATE_DIR)))
        real = os.path.normcase(os.path.realpath(_TMP))
        self.assertTrue(os.path.normcase(os.path.realpath(path)).startswith(real))  # isolated, never the real folder
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual((a["name"], a["size"], a["sha256"], a["dedup"]), ("Relatório 3T25.pdf", len(data), sha, False))
        again = rms.attach(d["id"], "copy.pdf", data)
        self.assertEqual((again["id"], again["dedup"]), (a["id"], True))
        b = rms.op({"op": "attach", "id": other["id"], "name": "r.pdf", "base64": base64.b64encode(data).decode()})["attachment"]
        self.assertNotEqual(b["id"], a["id"])
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM rms_attachment WHERE sha256=?", (sha,))["n"], 2)
        if rms.fts_available():
            self.assertEqual(store.one("SELECT rowid FROM rms_fts WHERE rms_fts MATCH ?", ("recorde",))["rowid"], d["id"])
        raw = rms.h_attachment({}, str(a["id"]))
        from personalbb_worker.docviewer import Raw
        self.assertIsInstance(raw, Raw)
        self.assertEqual((raw.body, raw.content_type), (data, "application/pdf"))
        self.assertTrue(raw.headers["Content-Disposition"].startswith('attachment; filename="Relat_rio 3T25.pdf"'))
        self.assertIn("filename*=UTF-8''Relat%C3%B3rio%203T25.pdf", raw.headers["Content-Disposition"])
        rms.op({"op": "detach", "attachment_id": a["id"]})
        self.assertTrue(path.exists())  # still used by the other document
        rms.detach(b["id"])
        self.assertFalse(path.exists())
        with self.assertRaises(rms.NotFound):
            rms.h_attachment({}, str(a["id"]))
        with self.assertRaises(ValueError):
            rms.attach(d["id"], "empty.txt", b"")
        with mock.patch.object(rms, "MAX_ATTACHMENT", 10), self.assertRaises(ValueError):
            rms.attach(d["id"], "big.bin", b"x" * 11)

    def test_attachment_text_through_rmsoffice_softly(self):
        d = self.mk()
        fake = types.ModuleType(OFFICE_MOD)
        fake.extract = lambda name, data: {"text": f"texto de {name}"}
        with mock.patch.dict(sys.modules, {OFFICE_MOD: fake}):
            rms.attach(d["id"], "nota.docx", b"PK fake docx")
        self.assertEqual(store.one("SELECT text FROM rms_attachment WHERE doc_id=?", (d["id"],))["text"], "texto de nota.docx")
        broken = types.ModuleType(OFFICE_MOD)
        broken.extract = mock.Mock(side_effect=ValueError("ilegível"))
        with mock.patch.dict(sys.modules, {OFFICE_MOD: broken}):
            a = rms.attach(d["id"], "x.bin", b"\x00\x01")
        self.assertEqual(a["text_chars"], 0)
        with mock.patch.dict(sys.modules, {OFFICE_MOD: None}):
            a = rms.attach(d["id"], "y.bin", b"\x00\x02")
        self.assertFalse(a["dedup"])

    def test_attachment_text_route_pages_without_bytes(self):
        d = self.mk()
        a = rms.attach(d["id"], "carta.txt", b"raw bytes", "text/plain", text="abcdefghij" * 3)
        t = rms.h_attachment_text({"limit": "12"}, str(a["id"]))
        self.assertEqual((t["name"], t["doc_id"], t["doc_title"], t["mime"]), ("carta.txt", d["id"], d["title"], "text/plain"))
        self.assertEqual((t["text"], t["offset"], t["text_chars"], t["truncated"], t["next_offset"]),
                         ("abcdefghijab", 0, 30, True, 12))
        self.assertTrue(t["has_file"])
        self.assertIsNone(t["note"])
        last = rms.h_attachment_text({"offset": "24", "limit": "12"}, str(a["id"]))
        self.assertEqual((last["text"], last["truncated"], last["next_offset"]), ("efghij", False, None))
        self.assertNotIn("data", t)
        empty = rms.attach(d["id"], "foto.png", b"\x89PNG", "image/png", text="")
        (rms.files_dir() / empty["sha256"]).unlink()   # the row came from another computer without its file
        e = rms.attachment_text(empty["id"])
        self.assertEqual((e["text"], e["text_chars"], e["has_file"]), ("", 0, False))
        self.assertTrue(e["note"])
        with self.assertRaises(rms.NotFound):
            rms.attachment_text(999999)


class KpiSearchTest(Base):
    def test_kpi_surprise(self):
        k1 = rms.op({"op": "kpi", "kpi": {"ticker": "petr4", "name": "Lifting cost", "period": "Q3 25", "expected": "100",
                                          "actual": 110, "unit": "USD/bbl"}})["kpi"]
        self.assertAlmostEqual(k1["surprise"], 0.1)
        k2 = rms.kpi_save({"ticker": "PETR4", "name": "FCF", "period": "Q3 25", "expected": -50, "actual": -40})
        self.assertAlmostEqual(k2["surprise"], 0.2)
        k3 = rms.kpi_save({"ticker": "PETR4", "name": "FCF", "period": "Q4 25", "expected": 0, "actual": 3})
        self.assertIsNone(k3["surprise"])
        k1 = rms.kpi_save({"id": k1["id"], "actual": 90})
        self.assertAlmostEqual(k1["surprise"], -0.1)
        self.assertEqual(k1["unit"], "USD/bbl")
        out = rms.h_kpi({}, "PETR4")
        self.assertEqual(out["names"], ["FCF", "Lifting cost"])
        self.assertEqual(len(out["rows"]), 3)
        rms.op({"op": "kpi_delete", "id": k3["id"]})
        self.assertEqual(len(rms.kpis("PETR4")["rows"]), 2)
        for bad in ({"ticker": "PETR4", "name": "", "period": "Q1"}, {"ticker": "PETR4", "name": "x", "period": "Q1",
                                                                       "actual": "abc"}, {"ticker": "", "name": "x", "period": "Q1"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rms.kpi_save(bad)
        with self.assertRaises(rms.NotFound):
            rms.kpi_save({"id": 99999, "name": "x"})

    def test_alerts_without_rmssearch(self):
        old = self.mk(body="margem antiga")
        s = rms.op({"op": "search_save", "search": {"name": "Margens", "query": {"q": "margem -antiga", "tickers": "PETR4"},
                                                    "alert": True}})["search"]
        self.assertEqual(s["last_doc_id"], old["id"])
        quiet = rms.search_save({"name": "Sem alerta", "query": "petróleo"})
        self.assertFalse(quiet["alert"])
        self.assertEqual(rms.alerts()["total_new"], 0)
        new = self.mk(body="A margem subiu")
        self.mk(body="Sem relação", title="Outro")
        self.mk(body="margem de VALE", tickers="VALE3")
        al = rms.h_alerts({})
        self.assertEqual(al["total_new"], 1)
        self.assertEqual([d["id"] for d in al["alerts"][0]["new"]], [new["id"]])
        self.assertEqual(al["alerts"][0]["engine"], "like")
        ss = {x["name"]: x for x in rms.h_searches({})["searches"]}
        self.assertEqual((ss["Margens"]["new_count"], ss["Sem alerta"]["new_count"]), (1, None))
        rms.op({"op": "alerts_seen", "id": s["id"]})
        self.assertEqual(rms.alerts()["total_new"], 0)
        rms.op({"op": "search_delete", "id": quiet["id"]})
        self.assertEqual([x["name"] for x in rms.searches()["searches"]], ["Margens"])
        with self.assertRaises(ValueError):
            rms.search_save({"name": "vazia", "query": {}})

    def test_alerts_with_rmssearch(self):
        s = rms.search_save({"name": "AI", "query": {"q": "ai", "synonyms": 1}, "alert": True})
        d = self.mk(title="AI capex")
        calls = []

        def search(params):
            calls.append(params)
            return {"total": 1, "docs": [{**rms.summary(store.one("SELECT * FROM rms_doc WHERE id=?", (d["id"],))),
                                          "matches": 3}]}

        fake = types.ModuleType(SEARCH_MOD)
        fake.search = search
        with mock.patch.dict(sys.modules, {SEARCH_MOD: fake}):
            al = rms.alerts()
        self.assertEqual(al["total_new"], 1)
        self.assertEqual(al["alerts"][0]["engine"], "rmssearch")
        self.assertEqual(al["alerts"][0]["new"][0]["matches"], 3)
        self.assertEqual(calls[0]["after_id"], s["last_doc_id"])
        self.assertEqual((calls[0]["q"], calls[0]["synonyms"], calls[0]["sort"]), ("ai", "1", "date"))
        seen = rms.alerts_seen()
        self.assertEqual((seen["updated"], seen["last_doc_id"]), (1, d["id"]))


class TemplatesDetectTest(Base):
    def test_templates_shape(self):
        t = rms.h_templates({})["templates"]
        ids = [x["id"] for x in t]
        self.assertEqual(len(ids), len(set(ids)))
        groups = {}
        for x in t:
            groups.setdefault(x["group"], []).append(x["name_en"])
            self.assertIn(x["doc_type"], rms.DOC_TYPES)
            self.assertTrue(set(x["fields"]) <= rms.BUILTIN, x["id"])
            self.assertTrue(set(x["defaults"]) <= set(x["fields"]), x["id"])
            self.assertTrue(x["name_pt"] and x["title_pattern"])
            self.assertNotIn("{{", x["body"])
        self.assertEqual(groups["BUYSIDE EQ"], ["New Idea", "Thesis Note", "Initiation", "Recommendation Update",
                                                "Earnings Update", "Event Driven", "Company Model"])
        self.assertEqual(groups["EQ EVAL"], ["KPI Update", "Management Meeting", "ESG Engagement", "Risk Review",
                                             "Post-mortem"])
        self.assertEqual(groups["NOTE"], ["Blank", "Meeting", "Call", "Price Update"])
        by = {x["name_en"]: x for x in t}
        self.assertEqual(by["Recommendation Update"]["title_pattern"], "{name}: Recommendation Update")
        self.assertEqual(by["Recommendation Update"]["fields"], [rms.F_REC, rms.F_TARGET, rms.F_BULL, rms.F_BEAR])
        self.assertEqual(by["Company Model"]["title_pattern"], "Company Model: {NAME}")
        self.assertIn(rms.F_MODEL_DATE, by["Company Model"]["fields"])
        self.assertEqual(by["New Idea"]["title_pattern"], "{ticker} New Idea Note")
        self.assertEqual(by["New Idea"]["defaults"], {rms.F_STAGE: "IDEA"})
        self.assertTrue({rms.F_INIT_DATE, rms.F_REC, rms.F_TARGET, rms.F_BULL, rms.F_BEAR, rms.F_THESIS, rms.F_THEME,
                         rms.F_ANALYST} <= set(by["Initiation"]["fields"]))
        self.assertIn("{q}", by["Earnings Update"]["title_pattern"])
        for name in ("Thesis Note", "Initiation", "Recommendation Update", "New Idea"):
            body = by[name]["body"]
            self.assertIn("| Bull |", body, name)
            self.assertIn("| Bear |", body, name)
        t[0]["fields"].append("X")  # callers get copies
        self.assertNotIn("X", rms.templates()[0]["fields"])

    def test_detect(self):
        conn = store.db()
        rows = [("BR:ITUB4", "ITUB4", "ITAU UNIBANCO HOLDING S.A.", "19348"), ("BR:ITUB3", "ITUB3", "ITAU UNIBANCO HOLDING S.A.", "19348"),
                ("BR:VALE3", "VALE3", "VALE", "4170"), ("BR:PETR4", "PETR4", "PETROBRAS", "9512"),
                ("BR:PETR3", "PETR3", "PETROBRAS", "9512")]
        conn.executemany("INSERT OR REPLACE INTO security (id, ticker, name, cd_cvm, source, ingested_at) "
                         "VALUES (?,?,?,?,'rms-test','x')", rows)
        conn.commit()
        self.mk(tickers=["NVDA.US"], title="NVDA idea")
        text = ("Comprei $nvda e $PETR4 ontem. AAPL US Equity e SAP GR subiram; PETR4 BZ caiu. Units TAEE11 e IFRS16 "
                "não é ticker. Falamos com o Itaú Unibanco sobre crédito. Vale lembrar o Natal. A Vale reportou bem. "
                "NVDA beat again and THE US economy grew.")
        got = rms.detect(text)
        by = {g["ticker"]: g for g in got}
        self.assertEqual(by["NVDA.US"]["how"], "cashtag")
        self.assertEqual(by["PETR4"]["how"], "cashtag")
        self.assertEqual(by["PETR4"]["name"], "PETROBRAS")
        self.assertEqual(by["AAPL.US"]["how"], "exchange")
        self.assertEqual(by["SAP.DE.YF"]["how"], "exchange")
        self.assertEqual(by["TAEE11"]["how"], "b3")
        self.assertNotIn("IFRS16", by)
        self.assertNotIn("THE.US", by)
        self.assertEqual((by["ITUB4"]["how"], by["ITUB4"]["name"]), ("name", "ITAU UNIBANCO HOLDING S.A."))
        self.assertNotIn("ITUB3", by)
        self.assertEqual(by["VALE3"]["how"], "name")  # "A Vale reportou", not "Vale lembrar"
        self.assertLess(text.index("A Vale"), len(text))
        self.assertEqual([g["ticker"] for g in got][:2], ["NVDA.US", "PETR4"])  # order of first mention
        self.assertEqual(rms.detect("Vale lembrar que o mercado caiu."), [])
        self.assertEqual(rms.op({"op": "detect", "text": "veja $petr4"})["tickers"][0]["ticker"], "PETR4")
        known = rms.detect("NVDA beat again")
        self.assertEqual(known, [{"ticker": "NVDA.US", "name": None, "how": "ticker"}])


class SnapshotMetaTest(Base):
    def _cache(self):
        conn = store.db()
        conn.execute("INSERT OR REPLACE INTO security (id, ticker, name, cd_cvm, currency, source, ingested_at) "
                     "VALUES ('BR:PETR4','PETR4','PETROBRAS','9512','BRL','rms-test','x')")
        conn.execute("INSERT OR REPLACE INTO company (cd_cvm, name, trade_name, sector, source, ingested_at) "
                     "VALUES ('9512','PETROLEO BRASILEIRO S.A. PETROBRAS','PETROBRAS','Petróleo e Gás','rms-test','x')")
        conn.commit()
        from personalbb_worker import ee
        rec = {"epoch": time.time(), "ingested_at": "2026-01-19T10:00:00+00:00", "data": {
            "summaryDetail": {"trailingPE": {"raw": 5.2}, "marketCap": {"raw": 5e11}, "dividendYield": {"raw": 0.12}},
            "defaultKeyStatistics": {"enterpriseToEbitda": {"raw": 3.1}},
            "financialData": {"targetMeanPrice": {"raw": 45.0}, "numberOfAnalystOpinions": {"raw": 12}}}}
        store.kv_set(f"yf:qs:PETR4.SA:{','.join(ee.MODULES)}", json.dumps(rec))

    def test_snapshot_soft_parts(self):
        self._cache()
        rms.field_set("PETR4", {rms.F_REC: "Buy", rms.F_TARGET: 50})
        s = rms.snapshot("petr4", self.p)
        self.assertEqual((s["ticker"], s["name"], s["currency"], s["sector"]), ("PETR4", "PETROBRAS", "BRL", "Petróleo e Gás"))
        self.assertEqual((s["price"], s["price_date"]), (16.0, TODAY))
        self.assertAlmostEqual(s["chg_1d"], 16.0 / 15.8 - 1)
        self.assertAlmostEqual(s["chg_ytd"], 16.0 / 13.9 - 1)  # last close of 2025 (2025-12-31, i = 39)
        self.assertEqual((s["pe"], s["ev_ebitda"], s["div_yield"], s["mcap"]), (5.2, 3.1, 0.12, 5e11))
        self.assertEqual((s["consensus_target"], s["n_analysts"]), (45.0, 12))
        self.assertEqual(s["fields"], {rms.F_REC: "Buy", rms.F_TARGET: 50.0})
        self.assertIn("test", s["source"])
        self.assertIn("Yahoo", s["source"])
        self.assertEqual(s["errors"], {})
        self.p.fail = True
        bare = rms.snapshot("VALE3", self.p)
        self.assertIsNone(bare["price"])
        self.assertIn("price", bare["errors"])
        self.assertIn("fundamentals", bare["errors"])
        self.assertEqual(bare["currency"], "BRL")

    def test_snapshot_frozen_on_save_and_soft_failure(self):
        self._cache()
        d = self.mk(tickers="PETR4, VALE3", fields={"PETR4": {rms.F_REC: "Add"}})
        snap = d["snapshot"]
        self.assertEqual(set(snap), {"PETR4", "VALE3"})
        self.assertEqual((snap["PETR4"]["price"], snap["PETR4"]["name"]), (16.0, "PETROBRAS"))
        self.assertEqual(snap["PETR4"]["fields"], {rms.F_REC: "Add"})  # frozen after the note's own fields
        self.assertEqual(set(rms.FROZEN_KEYS) - set(snap["PETR4"]), set())
        self.p.fail = True
        d2 = self.mk(title="sem preço")
        self.assertIsNone(d2["snapshot"]["PETR4"]["price"])
        self.assertIn("price", d2["snapshot"]["PETR4"]["errors"])
        with mock.patch.object(rms, "snapshot", side_effect=RuntimeError("boom")):
            d3 = self.mk(title="snapshot quebrado")
        self.assertIn("error", d3["snapshot"]["PETR4"])
        with mock.patch.object(rms, "SNAPSHOT_TIMEOUT", 0.2), \
                mock.patch.object(rms, "snapshot", side_effect=lambda *a, **k: time.sleep(2)):
            t0 = time.time()
            d4 = self.mk(title="lento")
            self.assertLess(time.time() - t0, 1.5)
        self.assertEqual(d4["snapshot"]["PETR4"], {"error": "tempo esgotado / timed out"})
        d5 = self.mk(title="sem snapshot", snapshot=False)
        self.assertIsNone(d5["snapshot"])
        self.p.fail = False
        u = rms.update_doc(d5["id"], {"tickers": "PETR4, ITUB4"}, prices_fn=self.p)  # new tickers get theirs
        self.assertEqual(set(u["snapshot"]), {"PETR4", "ITUB4"})

    def test_meta(self):
        rms.set_defaults(owner="Ana")
        self.mk(tags="oil, value")
        self.mk(title="Rascunho", status="draft", doc_type="new_idea", tickers="VALE3", tags="value", team="BR")
        a = self.mk(title="Arquivado")
        rms.archive_doc(a["id"])
        rms.field_set("PETR4", {rms.F_REC: "Buy", rms.F_STAGE: "IDEA"})
        (rms.inbox_dir()).mkdir(parents=True, exist_ok=True)
        (rms.inbox_dir() / "nota.docx").write_bytes(b"x")
        (rms.inbox_dir() / "~$nota.docx").write_bytes(b"x")
        try:
            m = rms.h_meta({})
        finally:
            shutil.rmtree(rms.inbox_dir(), ignore_errors=True)
        self.assertEqual(m["counts"], {"docs": 2, "drafts": 1, "archived": 1, "tickers": 2, "fields": 2})
        self.assertEqual(m["tags"], [{"tag": "value", "n": 2}, {"tag": "oil", "n": 1}])
        self.assertEqual(m["teams"], ["BR"])
        self.assertEqual(m["owners"], ["Ana"])
        types_ = {t["doc_type"]: t for t in m["types"]}
        self.assertEqual(set(types_), set(rms.DOC_TYPES))
        self.assertEqual((types_["thesis"]["n"], types_["new_idea"]["n"], types_["thesis"]["label_en"]), (1, 1, "Thesis Note"))
        self.assertEqual(m["tickers"], [{"ticker": "PETR4", "n": 1}, {"ticker": "VALE3", "n": 1}])
        self.assertEqual(len(m["recent"]), 2)
        self.assertEqual(m["inbox"]["pending"], 1)
        self.assertTrue(m["inbox"]["path"].startswith(str(config.STATE_DIR)))
        self.assertEqual(m["defaults"], {"owner": "Ana", "team": None})
        self.assertEqual(m["sources"], ["manual"])


class OpTest(Base):
    def test_dispatch_and_errors(self):
        d = rms.op({"op": "create", "doc": {"title": "Via op", "tickers": ["PETR4"]}}, self.p)["doc"]
        u = rms.op({"op": "update", "id": d["id"], "doc": {"title": "Via op 2"}, "base_version": d["version"]}, self.p)["doc"]
        self.assertEqual((u["title"], u["version"]), ("Via op 2", 2))
        self.assertTrue(rms.op({"op": "pin", "id": d["id"], "pinned": True})["doc"]["pinned"])
        self.assertEqual(rms.op({"op": "duplicate", "id": d["id"]}, self.p)["doc"]["status"], "draft")
        for bad in ({"op": "nope"}, {}, {"op": "update", "id": "x", "doc": {}}, {"op": "attach", "id": d["id"], "name": "a",
                                                                                  "base64": "@@@"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rms.op(bad)
        with self.assertRaises(ValueError):
            rms.op([])
        with self.assertRaises(rms.NotFound):
            rms.op({"op": "update", "id": 424242, "doc": {"title": "x"}})
        self.assertEqual(rms.op({"op": "defaults", "team": "Global"})["defaults"], {"owner": None, "team": "Global"})
        self.assertEqual(rms.h_doc({}, str(d["id"]))["id"], d["id"])
        paths = [rx for rx, _ in rms.ROUTES_GET]
        for p in ("/api/rms/docs", "/api/rms/docs/1", "/api/rms/docs/1/versions/2", "/api/rms/attachments/3",
                  "/api/rms/templates", "/api/rms/fields/defs", "/api/rms/fields/PETR4", "/api/rms/fields/NVDA.US/history",
                  "/api/rms/kpi/PETR4", "/api/rms/searches", "/api/rms/alerts", "/api/rms/meta",
                  "/api/rms/snapshot/^BVSP"):
            self.assertTrue(any(re.match(rx, p) for rx in paths), p)
        self.assertTrue(re.match(rms.ROUTES_POST[0][0], "/api/rms"))
        for _rx, fn in rms.ROUTES_GET:
            self.assertTrue((fn.__doc__ or "").strip(), fn.__name__)


if __name__ == "__main__":
    unittest.main()
