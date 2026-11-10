r"""Start the PersonalBB MCP bridge (stdio) from a source checkout.

    claude mcp add personalbb -- python <repo>/scripts/pbb_mcp.py

It only puts sidecar/src on sys.path and runs personalbb_worker.mcp_server.main(). The bridge imports nothing else
from the worker (never config, so it never opens or creates the user's data folders): it is a read-only HTTP client
of the running PersonalBB app (PERSONALBB_WORKER_URL, default http://127.0.0.1:18100). See docs/mcp.md.
Installed app: "<install folder>\python\python.exe" -m personalbb_worker.mcp_server does the same.
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "sidecar" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from personalbb_worker import mcp_server  # noqa: E402

if __name__ == "__main__":
    sys.exit(mcp_server.main())
