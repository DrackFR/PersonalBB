"""Run Python against a throwaway PersonalBB state, never the user's real one.

    python scripts/pbb_sandbox.py -c "from personalbb_worker import connectors; print(connectors.test('bcb'))"
    python scripts/pbb_sandbox.py path/to/check.py [args…]
    python scripts/pbb_sandbox.py --keep NAME -c "…"     # reuse/keep %LOCALAPPDATA%/PersonalBB-Dev/state/sandbox-NAME

Without it, importing personalbb_worker opens the REAL databases under %LOCALAPPDATA%/PersonalBB/{state,data}
(config.py's defaults, shared with the installed app). This sets PERSONALBB_STATE_DIR / _DATA_DIR / _PACKS_DIR to a
fresh dir under %LOCALAPPDATA%/PersonalBB-Dev before anything is imported, puts sidecar/src on the path, checks
the result, runs the code, and deletes the dir afterwards (unless --keep). Live network calls still happen; Real API keys
are NOT read (profile "test"): only test keys saved under the Credential Manager target "PersonalBB-Dev/<NAME>" or
exported as PERSONALBB_TEST_<NAME>; a live check without one says "sem chave de teste".
"""

import os
import runpy
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEV_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "PersonalBB-Dev"
REAL_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "PersonalBB"


def main(argv: list[str]) -> int:
    keep = None
    if argv[:1] == ["--keep"]:
        keep, argv = argv[1], argv[2:]
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    if keep:
        base = DEV_ROOT / "state" / f"sandbox-{keep}"
        base.mkdir(parents=True, exist_ok=True)
    else:
        (DEV_ROOT / "state").mkdir(parents=True, exist_ok=True)
        base = Path(tempfile.mkdtemp(prefix="sandbox-", dir=DEV_ROOT / "state"))
    os.environ["PERSONALBB_STATE_DIR"] = str(base / "state")
    os.environ["PERSONALBB_DATA_DIR"] = str(base / "data")
    os.environ["PERSONALBB_PACKS_DIR"] = str(base / "packs")  # optional-library packs (packs.py), removed with the sandbox
    # Second line of defence: config.py itself refuses a test profile pointed at the real folder, before any mkdir.
    os.environ["PERSONALBB_PROFILE"] = "test"
    sys.path.insert(0, str(REPO / "sidecar" / "src"))
    from personalbb_worker import config  # noqa: E402 — must come after the env vars above

    real = REAL_ROOT.resolve()
    for d in (config.STATE_DIR, config.DATA_DIR, config.PACKS_DIR):
        if real in Path(d).resolve().parents or Path(d).resolve() == real:
            raise SystemExit(f"refusing: {d} is inside the real PersonalBB folder")
    print(f"[sandbox] state={config.STATE_DIR}", file=sys.stderr)
    try:
        if argv[0] == "-c":
            exec(compile(argv[1], "<sandbox -c>", "exec"), {"__name__": "__main__"})
        else:
            sys.argv = argv
            runpy.run_path(argv[0], run_name="__main__")
    finally:
        if not keep:
            shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
