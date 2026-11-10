"""Generate apps/desktop/src/contracts.gen.ts from the worker's contract declarations (C08, docs/contracts.md).

    python scripts/gen-contract-types.py           # write the file
    python scripts/gen-contract-types.py --check   # exit 1 when the file is out of date (CI / pre-commit)

The declarations are pure Python (personalbb_worker.contracts: core + schemas) and never import config.py, so no
state is opened. As a second line of defence (repo CLAUDE.md section 1) the state/data dirs and the test profile are
pointed at a throwaway PersonalBB-Dev dir before the import, and the run refuses if config got imported anyway.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEV_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "PersonalBB-Dev"


def main(argv: list[str]) -> int:
    check = "--check" in argv
    (DEV_ROOT / "state").mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="gen-contracts-", dir=DEV_ROOT / "state"))
    try:
        os.environ["PERSONALBB_STATE_DIR"] = str(tmp / "state")
        os.environ["PERSONALBB_DATA_DIR"] = str(tmp / "data")
        os.environ["PERSONALBB_PROFILE"] = "test"
        sys.path.insert(0, str(REPO / "sidecar" / "src"))
        from personalbb_worker import contracts  # noqa: E402 — after the env vars above

        if "personalbb_worker.config" in sys.modules:
            raise SystemExit("refusing: the contract declarations imported config.py (keep them pure)")
        target = REPO / contracts.TS_FILE
        want = contracts.typescript()
        have = target.read_text(encoding="utf-8").replace("\r\n", "\n") if target.exists() else None
        if check:
            if have != want:
                print(f"{contracts.TS_FILE} is out of date: run python scripts/gen-contract-types.py", file=sys.stderr)
                return 1
            print(f"{contracts.TS_FILE} is up to date")
            return 0
        if have != want:
            target.write_text(want, encoding="utf-8", newline="\n")
            print(f"wrote {contracts.TS_FILE} ({len(want)} bytes, {len(contracts.CONTRACTS)} contracts)")
        else:
            print(f"{contracts.TS_FILE} unchanged")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
