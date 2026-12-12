"""Shared PBQuant apps (pbq_share.py) against the fake accounts server: two simulated computers (one state folder and
one secure store each) — the owner publishes and shares an app, the recipient lists and receives it as a project
that stays "received" until accepted, a new version updates the same project (snapshot first, back to received),
removed colleagues and strangers get nothing, a tampered archive is refused, and dev/test profiles never reach the
real accounts server."""

import _isolation  # noqa: F401

import base64
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import ai_exposure, config, license, pbq_projects as pp, pbq_share, secrets
from test_license import FAKE, Wire

PASSWORD = "cavalo correto 42"


def notebook(text: str) -> str:
    nb = pp.empty_notebook()
    nb["cells"][0]["source"] = [text]
    return json.dumps(nb)


class ShareFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_isolation.TMP))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FAKE.FakeAuth()
        for name in ("ana", "bia", "caio"):
            self.fake._new_user(name, name.title(), "user", PASSWORD, "password")
        self.wire = Wire(self.fake)
        self.computers = {name: {"local": {}, "state": self.tmp / name} for name in ("ana", "bia", "caio")}
        for c in self.computers.values():
            c["state"].mkdir()
        self.local = {}
        self.state = mock.patch.object(config, "STATE_DIR", self.computers["ana"]["state"])
        patches = [
            mock.patch.dict(os.environ, {"PERSONALBB_PROFILE": ""}),
            mock.patch.object(secrets, "_cred_read", side_effect=lambda n: self.local.get(n)),
            mock.patch.object(secrets, "_cred_write", side_effect=lambda n, v: self.local.__setitem__(n, v)),
            mock.patch.object(secrets, "_cred_delete", side_effect=lambda n: self.local.pop(n, None)),
            mock.patch.object(secrets, "_user_env", return_value=None),
            mock.patch.object(license, "request_json", side_effect=self.wire),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.current = None
        for name in ("ana", "bia", "caio"):
            self.on(name)
            out = license.h_login({"username": name, "password": PASSWORD})
            self.assertTrue(out["ok"], out)
        self.addCleanup(self._stop_state)
        self.addCleanup(license._signed_out)

    def _stop_state(self):
        if self.current:
            self.state.stop()

    def on(self, name: str):
        """Switch to that person's computer: its secure store and its state folder."""
        if self.current:
            self.computers[self.current]["local"] = dict(self.local)
            self.state.stop()
        self.local.clear()
        self.local.update(self.computers[name]["local"])
        self.state = mock.patch.object(config, "STATE_DIR", self.computers[name]["state"])
        self.state.start()
        self.current = name

    def publish(self, text="print('v1')") -> str:
        pp.new_project("Valuation")
        (pp.projects_dir() / "Valuation" / "main.ipynb").write_text(notebook(text), encoding="utf-8")
        meta = pp._load_meta()
        meta["Valuation"]["main"] = "main.ipynb"
        pp._save_meta(meta)
        return pp.publish("Valuation", "main.ipynb", "Valuation app", "Múltiplos")["app"]["id"]

    # ---------------------------------------------------------------- tests

    def test_share_receive_accept_update(self):
        self.on("ana")
        app = self.publish()
        out = pbq_share.h_send({"app": app, "recipients": "bia, @caio ana"})
        sid = out["share"]["id"]
        self.assertEqual([r["username"] for r in out["share"]["recipients"]], ["bia", "caio"])
        self.assertIn("end-to-end", out["note"])
        mine = pbq_share.h_list({})["mine"]
        self.assertEqual([(s["id"], s["app"]) for s in mine], [(sid, app)])

        self.on("bia")
        inbox = pbq_share.h_list({})["inbox"]
        self.assertEqual([(s["id"], s["owner"], s["title"], s["project"], s["update"]) for s in inbox],
                         [(sid, "ana", "Valuation app", None, False)])
        got = pbq_share.h_receive({"id": sid})
        pid = got["project"]["id"]
        self.assertTrue(got["project"]["received"])  # someone else's code: not runnable until accepted
        self.assertFalse(got["updated"])
        self.assertIn("v1", (pp.projects_dir() / pid / "main.ipynb").read_text(encoding="utf-8"))
        self.assertEqual(got["project"]["main"], "main.ipynb")
        pp.accept_project(pid)
        pp.publish(pid)
        st = pbq_share.h_list({})["inbox"][0]
        self.assertEqual((st["project"], st["installed_version"], st["update"]), (pid, 1, False))

        # a new version from the owner, same share; caio is dropped
        self.on("ana")
        (pp.projects_dir() / "Valuation" / "main.ipynb").write_text(notebook("print('v2')"), encoding="utf-8")
        pp.publish("Valuation")
        out = pbq_share.h_send({"app": app, "recipients": ["bia"]})
        self.assertEqual((out["share"]["id"], out["share"]["version"]), (sid, 2))

        self.on("bia")
        st = pbq_share.h_list({})["inbox"][0]
        self.assertTrue(st["update"])
        got = pbq_share.h_receive({"id": sid})
        self.assertTrue(got["updated"])
        self.assertEqual(got["project"]["id"], pid)  # same project, not a copy
        self.assertTrue(got["project"]["received"])  # changed code is accepted again
        self.assertIn("v2", (pp.projects_dir() / pid / "main.ipynb").read_text(encoding="utf-8"))
        self.assertEqual(len(pp.snapshots(pid)["snapshots"]), 1)  # the accepted v1 is kept

        self.on("caio")
        self.assertEqual(pbq_share.h_list({})["inbox"], [])
        with self.assertRaises(pbq_share.Refusal) as cm:
            pbq_share.h_receive({"id": sid})
        self.assertEqual(cm.exception.payload["code"], "not_found")

    def test_unknown_recipient_names_come_back(self):
        self.on("ana")
        app = self.publish()
        with self.assertRaises(pbq_share.Refusal) as cm:
            pbq_share.send(app, ["bia", "ninguem"])
        self.assertEqual((cm.exception.payload["code"], cm.exception.payload["unknown"]), ("unknown_recipient", ["ninguem"]))
        with self.assertRaises(ValueError):
            pbq_share.send(app, ["a b"])
        with self.assertRaises(ValueError):
            pbq_share.send(app, [])
        with self.assertRaises(LookupError):
            pbq_share.send("nao-existe", ["bia"])

    def test_withdraw_and_leave(self):
        self.on("ana")
        app = self.publish()
        sid = pbq_share.send(app, ["bia", "caio"])["share"]["id"]
        self.assertEqual([r["username"] for r in pbq_share.revoke(sid, "caio")["recipients"]], ["bia"])
        self.on("bia")
        self.assertTrue(pbq_share.revoke(sid)["left"])
        self.assertEqual(pbq_share.listing()["inbox"], [])
        self.on("ana")
        self.assertTrue(pbq_share.revoke(sid)["deleted"])
        self.assertEqual(pbq_share.listing()["mine"], [])
        # sharing the app again starts a new share (the old id is forgotten)
        self.assertNotEqual(pbq_share.send(app, ["bia"])["share"]["id"], sid)

    def test_tampered_archive_is_refused(self):
        self.on("ana")
        app = self.publish()
        sid = pbq_share.send(app, ["bia"])["share"]["id"]
        share = self.fake.shares[sid]
        raw = bytearray(base64.b64decode(share["body"]))
        raw[-5] ^= 1
        share["body"] = base64.b64encode(bytes(raw)).decode()
        self.on("bia")
        with self.assertRaises(ValueError) as cm:
            pbq_share.receive(sid)
        self.assertIn("SHA-256", str(cm.exception))
        self.assertEqual(pp.list_projects()["projects"], [])

    def test_signed_out_and_isolated_profiles(self):
        self.on("ana")
        n = len(self.wire.calls)
        with mock.patch.object(license, "_session", return_value=(None, None)):
            with self.assertRaises(pbq_share.Unavailable) as cm:
                pbq_share.listing()
        self.assertEqual(cm.exception.payload["reason"], "signed_out")
        with mock.patch.dict(os.environ, {"PERSONALBB_PROFILE": "test"}), \
                mock.patch.object(license, "AUTH_URL", "https://" + pbq_share.REAL_AUTH_HOST):
            with self.assertRaises(pbq_share.Unavailable) as cm:
                pbq_share.listing()
        self.assertEqual(cm.exception.payload["reason"], "isolated")
        self.assertEqual(len(self.wire.calls), n)  # neither reached the server

    def test_bad_ids(self):
        for bad in (None, "x", "../etc", 5):
            with self.assertRaises(ValueError):
                pbq_share.receive(bad)

    def test_route_is_never_for_the_assistant(self):
        self.assertEqual(ai_exposure.route_class(r"^/api/pbq/shares$"), ai_exposure.NEVER)


if __name__ == "__main__":
    unittest.main()
