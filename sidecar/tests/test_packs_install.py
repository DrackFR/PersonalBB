"""Packs (packs.py), real pip installs from the fake wheelhouse: install, reinstall, dependency order, removal.

Split out of test_packs.py (same FakePacks fixture: fake manifest/lock/wheelhouse in temp dirs, the real packs folder is
never written) so that xdist runs these pip-bound tests beside the rest of the suite."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import json
import unittest

from personalbb_worker import packs

from test_packs import HAS_PIP, FakePacks


class InstallEndToEndTest(FakePacks):
    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_install_end_to_end_then_remove(self):
        self.install("fakea")
        s = self.st("fakea")
        self.assertEqual(s["status"], "installed")
        self.assertEqual(s["dists"][0]["installed"], "1.0")
        self.assertIsNotNone(s["disk_mb"])
        self.assertEqual(s["job"]["state"], "done")
        marker = json.loads((self.root / "fakea" / packs.MARKER).read_text(encoding="utf-8"))
        self.assertEqual(marker["dists"], {"pbbfakea": "1.0", "pbbshared": "1.0"})
        self.assertRegex(marker["lock_sha256"], r"^[0-9a-f]{64}$")
        packs.require("fakea")
        import pbbfakea
        self.assertEqual(pbbfakea.X, 1)
        self.assertIn(str(self.packs_dir), pbbfakea.__file__)
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".") and p.name != packs.LOCK_NAME],
                         [], "no temp/old leftovers")
        self.install("fakea")  # over an existing folder
        self.assertEqual(self.st("fakea")["status"], "installed")
        self.assertEqual(packs.remove("fakea", True), {"removed": True, "cleanup_pending": False})
        self.assertEqual(self.st("fakea")["status"], "missing")
        self.assertFalse((self.root / "fakea").exists())

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_dependency_order(self):
        with self.assertRaisesRegex(ValueError, "fakea"):
            packs.install("fakeb", confirm=True)
        self.install("fakea")
        self.install("fakeb")
        import pbbfakeb
        self.assertEqual(pbbfakeb.Y, 2)
        with self.assertRaisesRegex(ValueError, "fakeb"):
            packs.remove("fakea", True)
        packs.remove("fakeb", True)
        packs.remove("fakea", True)


if __name__ == "__main__":
    unittest.main()
