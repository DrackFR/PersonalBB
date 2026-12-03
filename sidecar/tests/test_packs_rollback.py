"""Packs (packs.py), a reinstall whose final move fails rolls back to the previous pack (two real pip installs).

Split out of test_packs.py (same FakePacks fixture: fake manifest/lock/wheelhouse in temp dirs, the real packs folder is
never written) so that xdist runs these pip-bound tests beside the rest of the suite."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import os
import unittest
from unittest import mock

from personalbb_worker import packs

from test_packs import HAS_PIP, FakePacks


class RollbackTest(FakePacks):
    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_rollback_restores_the_previous_pack(self):
        self.install("fakea")
        before = sorted(p.name for p in (self.root / "fakea").iterdir())
        real = os.replace

        def flaky(src, dst):
            if ".tmp-" in str(src) and str(dst).endswith("fakea"):
                raise PermissionError("disk full")
            return real(src, dst)
        with mock.patch.object(packs.os, "replace", flaky):
            packs.install("fakea", confirm=True)
            packs.wait(120)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error", list(job["log"]))
        self.assertEqual(sorted(p.name for p in (self.root / "fakea").iterdir()), before)
        self.assertEqual(self.st("fakea")["status"], "installed")
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".") and p.name != packs.LOCK_NAME], [])


if __name__ == "__main__":
    unittest.main()
