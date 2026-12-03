"""Packs (packs.py), real pip installs that fail or are changed afterwards: import check, files in use, broken and
outdated markers, pip's own hash check.

Split out of test_packs.py (same FakePacks fixture: fake manifest/lock/wheelhouse in temp dirs, the real packs folder is
never written) so that xdist runs these pip-bound tests beside the rest of the suite."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import importlib.metadata
import json
import os
import re
import unittest
from unittest import mock

from personalbb_worker import packs

from test_packs import HAS_PIP, FakePacks, make_wheel, sha


class InstallErrorsTest(FakePacks):
    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_failed_import_check_leaves_nothing(self):
        bad = make_wheel(self.wh, "pbbfakea", "1.0", "raise RuntimeError('boom')\n")  # pip ok, import fails
        lock = (self.tmp / "packs.lock").read_text(encoding="utf-8")
        lock = re.sub(r"(pbbfakea==1.0 --hash=sha256:)[0-9a-f]+", lambda m: m.group(1) + sha(bad), lock)
        (self.tmp / "packs.lock").write_text(lock, encoding="utf-8")
        packs.install("fakea", confirm=True)
        packs.wait(120)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error")
        self.assertIn("import check failed", job["error"])
        self.assertEqual(self.st("fakea")["status"], "error")
        self.assertFalse((self.root / "fakea").exists())

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_pending_removal_when_files_in_use(self):
        self.install("fakea")
        d = self.root / "fakea"
        real = os.replace

        def locked(src, dst):
            if ".trash-" in str(dst):
                raise PermissionError("in use")
            return real(src, dst)
        with mock.patch.object(packs.os, "replace", locked):
            self.assertEqual(packs.remove("fakea", True), {"removed": False, "pending_restart": True})
        self.assertTrue(d.exists())
        self.assertNotEqual(self.st("fakea")["status"], "installed")
        packs.activate()  # what the next worker start does
        self.assertFalse(d.exists())

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_broken_when_dist_info_does_not_match_marker(self):
        self.install("fakea")
        self.assertEqual(self.st("fakea")["status"], "installed")
        mk = self.root / "fakea" / packs.MARKER
        data = json.loads(mk.read_text(encoding="utf-8"))
        data["dists"]["pbbfakea"] = "9.9"
        before = mk.stat().st_mtime_ns
        mk.write_text(json.dumps(data), encoding="utf-8")
        # packs caches the integrity check by the marker's mtime_ns; a rewrite in the same timer tick (coarse on
        # Windows CI runners) keeps it, so move it forward explicitly — a real edit comes later than the install.
        os.utime(mk, ns=(before + 10**9, before + 10**9))
        self.assertEqual(self.st("fakea")["status"], "broken")
        self.assertFalse(packs.available("fakea"))

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_shared_dist_drift_shows_outdated(self):
        self.install("fakea")
        real = importlib.metadata.version
        with mock.patch.object(packs.importlib.metadata, "version", lambda n: "0.9" if n == "pbbshared" else real(n)):
            self.assertEqual(self.st("fakea")["status"], "outdated")
        self.assertEqual(self.st("fakea")["status"], "installed")

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_pip_itself_rejects_a_wheel_changed_after_the_precheck(self):
        w = next(self.wh.glob("pbbfakea-*.whl"))
        w.write_bytes(w.read_bytes() + b"\0")
        with mock.patch.object(packs, "_wheels_ok", lambda wh, e: (True, None)):  # skip our own check: pip must refuse
            packs.install("fakea", confirm=True)
            packs.wait(120)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error")
        self.assertIn("pip exited", job["error"])
        self.assertIn("HASH", "\n".join(job["log"]).upper())
        self.assertFalse((self.root / "fakea").exists())


if __name__ == "__main__":
    unittest.main()
