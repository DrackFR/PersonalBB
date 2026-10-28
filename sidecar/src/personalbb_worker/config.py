"""Runtime configuration from environment variables (see .env.example)."""

import os
from pathlib import Path

_local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))

MODE = os.environ.get("PERSONALBB_MODE", "live").lower()  # live | fixtures
# Immutable download cache shared by all worktrees (raw source files).
DATA_DIR = Path(os.environ.get("PERSONALBB_DATA_DIR", _local / "PersonalBB" / "data"))
# Mutable state (sqlite: ledger, parsed facts, imported prices). One per worktree in dev.
STATE_DIR = Path(os.environ.get("PERSONALBB_STATE_DIR", _local / "PersonalBB" / "state"))
HOST = os.environ.get("PERSONALBB_HOST", "127.0.0.1")
PORT = int(os.environ.get("PERSONALBB_PORT", "18100"))

BRAPI_TOKEN = os.environ.get("BRAPI_TOKEN", "")
FRED_API_KEY = os.environ.get("FRED_API_KEY", "")

# Caps from the blueprint's storage budget (research download cache).
RAW_CACHE_MAX_BYTES = int(os.environ.get("PERSONALBB_RAW_CACHE_GIB", "20")) * 1024**3

DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)
