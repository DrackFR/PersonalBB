"""C08: apps/desktop/src/contracts.gen.ts must match the Python contract declarations (regenerate with
python scripts/gen-contract-types.py), stay type-only, and the declarations must not need the worker's config."""

import _isolation  # noqa: F401  (must precede package import)

import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

from personalbb_worker import contracts  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
TS = REPO / contracts.TS_FILE


class GeneratedTypesTest(unittest.TestCase):
    def test_generated_file_is_up_to_date(self):
        self.assertTrue(TS.exists(), f"{contracts.TS_FILE} missing: run python scripts/gen-contract-types.py")
        have = TS.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(have, contracts.typescript(),
                         f"{contracts.TS_FILE} is out of date with contracts/schemas.py: "
                         "run python scripts/gen-contract-types.py")

    def test_generated_file_is_type_only(self):
        # Nothing of it may reach the JS bundle (boot budget): only interfaces, type aliases and comments.
        depth = 0
        for n, line in enumerate(contracts.typescript().splitlines(), 1):
            s = line.strip()
            if depth == 0 and s and not s.startswith(("//", "/**", "export interface ", "export type ")):
                self.fail(f"line {n} is not a type declaration: {line}")
            depth += s.count("{") - s.count("}")

    def test_every_contract_has_its_types(self):
        ts = contracts.typescript()
        for c in contracts.CONTRACTS:
            self.assertIn(f'"{c.tag}": {c.body.name};', ts)
            # contract and metadata are optional in TypeScript: an older worker answers without them
            head = rf"export interface {c.body.name} \{{\n  /\*\* Contract tag[^\n]*\n  contract\?: \"{re.escape(c.tag)}\";"
            self.assertRegex(ts, re.compile(head))
            self.assertRegex(ts, re.compile(rf"export interface {c.body.name} \{{[^}}]*\n  metadata\?: DataMetadataV1;"))

    def test_declarations_import_without_config(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from personalbb_worker import contracts; "
                "contracts.typescript(); print('personalbb_worker.config' in sys.modules)")
        # SYSTEMDRIVE too, and the temp dir as cwd: without it Windows writes its shell cache to a literal
        # "%SystemDrive%\ProgramData\…" folder under the current directory (the stray dir at the repo root)
        out = subprocess.run([sys.executable, "-I", "-c", code, str(REPO / "sidecar" / "src")], capture_output=True,
                             text=True, timeout=60, cwd=_isolation.TMP,
                             env={"PERSONALBB_STATE_DIR": _isolation.TMP + "/state",
                                  "PERSONALBB_DATA_DIR": _isolation.TMP + "/data",
                                  "PERSONALBB_PROFILE": "test",
                                  "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                                  "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", "C:")})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "False")


if __name__ == "__main__":
    unittest.main()
