"""SNAP exports are canonical JSON whose SHA-256 the download reproduces; API reference introspects every route (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import hashlib
import json
import re
import unittest

from personalbb_worker import apidoc, snapshots, store

BODY = {"fn": "w", "security": None, "tails": ["MAIN"], "title": "Monitor", "header": ["Ticker", "Último", "%1D"],
        "rows": [["PETR4", 38.21, -0.012], ["VALE3", 61.5, None], ["DEMO3", 19.65, True]],
        "status": {"source": "brapi", "ingested": "2026-10-28T12:00:00+00:00", "badge": "fresh", "junk": "dropped"},
        "meta": {"sources": ["brapi"]}}


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        snapshots._db().execute("DELETE FROM snapshot")
        store.db().commit()

    def test_hash_reproducible_from_download(self):
        s = snapshots.save(BODY)
        raw = snapshots.h_download({}, str(s["id"]), "json")
        self.assertEqual(hashlib.sha256(raw.body).hexdigest(), s["sha256"])   # sha256sum of the file = the stamp
        self.assertIn("attachment", raw.headers["Content-Disposition"])
        doc = json.loads(raw.body)
        self.assertEqual(doc["schema"], snapshots.SCHEMA)
        self.assertEqual(doc["command"], "W MAIN")
        self.assertEqual(doc["status"], {"source": "brapi", "ingested": "2026-10-28T12:00:00+00:00", "badge": "fresh"})
        self.assertEqual(snapshots.canonical(doc), raw.body)                    # canonical form round-trips
        self.assertTrue(snapshots.h_verify({}, str(s["id"]))["ok"])
        one = snapshots.h_one({}, str(s["id"]))
        self.assertEqual(one["document"]["rows"][0], ["PETR4", 38.21, -0.012])
        csv = snapshots.h_download({}, str(s["id"]), "csv").body.decode("utf-8-sig")
        self.assertIn(f"# sha256 {s['sha256']}", csv)
        self.assertIn("Ticker,Último,%1D\r\nPETR4,38.21,-0.012\r\n", csv)

    def test_tamper_detected_and_delete(self):
        s = snapshots.save(BODY)
        store.db().execute("UPDATE snapshot SET doc = replace(doc, '38.21', '38.22') WHERE id=?", (s["id"],))
        store.db().commit()
        v = snapshots.h_verify({}, str(s["id"]))
        self.assertFalse(v["ok"])
        self.assertNotEqual(v["recomputed"], v["sha256"])
        self.assertEqual(snapshots.delete([s["id"], "x", True])["deleted"], 1)
        self.assertEqual(snapshots.listing()["items"], [])
        with self.assertRaises(LookupError):
            snapshots.h_one({}, str(s["id"]))

    def test_validation(self):
        bad = [
            {**BODY, "fn": "W; DROP"}, {**BODY, "fn": ""}, {**BODY, "security": "PE TR4"},
            {**BODY, "rows": [["PETR4", 1]]},                       # row shorter than the header
            {**BODY, "rows": [["PETR4", {"x": 1}, 1]]},             # nested object cell
            {**BODY, "rows": [["x" * (snapshots.MAX_CELL + 1), 1, 1]]},
            {**BODY, "header": []}, {**BODY, "tails": "W"}, {**BODY, "status": "x"}, {**BODY, "meta": ["x"]}, [],
        ]
        for b in bad:
            with self.assertRaises(ValueError, msg=str(b)[:80]):
                snapshots.save(b)
        s = snapshots.save({**BODY, "rows": [["PETR4", float("inf"), 1]]})  # non-finite numbers become null
        self.assertEqual(snapshots.h_one({}, str(s["id"]))["document"]["rows"], [["PETR4", None, 1]])


class ApiDocTest(unittest.TestCase):
    def test_template(self):
        self.assertEqual(apidoc.template(r"^/api/fin/([A-Za-z0-9.\-]+)$", ["ticker"]), ("/api/fin/{ticker}", "/api/fin/PETR4"))
        self.assertEqual(apidoc.template(r"^/api/doc/raw/([0-9a-f]{64})\.([a-z]+)$", ["sha", "kind"])[0], "/api/doc/raw/{sha}.{kind}")
        self.assertEqual(apidoc.template(r"^/api/x/(\d+)/y$", ["n"])[1], "/api/x/1/y")

    def test_routes_introspection(self):
        r = apidoc.routes()
        by = {(x["method"], x["path"]): x for x in r["routes"]}
        health = by[("GET", "/api/health")]
        self.assertEqual((health["module"], health["handler"]), ("app", "h_health"))
        fin = by[("GET", "/api/fin/{ticker}")]
        self.assertIn("stmt", fin["query"])
        self.assertIn(("POST", "/api/ledger"), by)                      # inline in Handler.do_POST
        self.assertIn(("POST", "/api/ledger/{id}/reverse"), by)
        key = by[("POST", "/api/connectors/{cid}/key")]
        self.assertEqual((key["handler"], key["body"]), ("<lambda>", ["value", "secret"]))
        self.assertIn("connectors.set_key", key["calls"])
        for x in r["routes"]:                                           # every example path is served by its own pattern
            self.assertTrue(re.match(x["pattern"], x["example_path"]), x["pattern"])
        self.assertIn("http://127.0.0.1:1420", r["allowed_origins"])
        self.assertTrue(r["security"]["post"])


if __name__ == "__main__":
    unittest.main()
