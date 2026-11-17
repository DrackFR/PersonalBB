"""Seed a demo ledger (and prices, alerts, news) into a TEST instance's throwaway state, for checking HOME.

    python scripts/seed_demo_ledger.py NAME        # %LOCALAPPDATA%\\PersonalBB-Dev\\state\\test-NAME (+ data\\test-NAME)

Never touches the user's real data: the state and data dirs are always under %LOCALAPPDATA%\\PersonalBB-Dev (the argument
is a plain folder name, not a path), the profile is "test", and sidecar/tests/demo_ledger.py checks the result again and
refuses a ledger that already has entries. Start the test worker with the SAME dirs afterwards (ports 1440-1459 /
18140-18159, PERSONALBB_PROFILE=test), e.g.

    $env:PERSONALBB_STATE_DIR = "$env:LOCALAPPDATA\\PersonalBB-Dev\\state\\test-NAME"
    $env:PERSONALBB_DATA_DIR  = "$env:LOCALAPPDATA\\PersonalBB-Dev\\data\\test-NAME"

and delete both folders when done. The expected totals are listed in the docstring of demo_ledger.py.
"""

import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
DEV_ROOT = LOCAL / "PersonalBB-Dev"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,40}", argv[0]):
        print(__doc__, file=sys.stderr)
        return 2
    state, data = DEV_ROOT / "state" / f"test-{argv[0]}", DEV_ROOT / "data" / f"test-{argv[0]}"
    os.environ["PERSONALBB_STATE_DIR"], os.environ["PERSONALBB_DATA_DIR"] = str(state), str(data)
    os.environ["PERSONALBB_PACKS_DIR"] = str(DEV_ROOT / "packs" / f"test-{argv[0]}")
    os.environ["PERSONALBB_PROFILE"] = "test"
    sys.path[:0] = [str(REPO / "sidecar" / "src"), str(REPO / "sidecar" / "tests")]
    from personalbb_worker import config  # noqa: E402 — after the env vars above

    if "PersonalBB-Dev" not in str(config.STATE_DIR) or config.inside_real_root(config.STATE_DIR) or config.inside_real_root(config.DATA_DIR):
        raise SystemExit(f"refusing: {config.STATE_DIR} is not a PersonalBB-Dev folder")
    print(f"[seed] state={config.STATE_DIR}", file=sys.stderr)
    from demo_ledger import seed  # noqa: E402

    print(seed())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
