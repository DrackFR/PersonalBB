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

# Connector secrets (BRAPI_TOKEN, FRED_API_KEY, TIINGO_API_KEY, SEC_USER_AGENT, …) are not
# read once at import: `config.BRAPI_TOKEN` resolves through secrets.get() on every access,
# so a key saved from the SOURCES panel or with `setx` takes effect without a restart.
SECRET_NAMES = {"BRAPI_TOKEN", "FRED_API_KEY", "TIINGO_API_KEY", "SEC_USER_AGENT", "COINGECKO_API_KEY", "FINNHUB_API_KEY",
                "AISSTREAM_API_KEY", "OPENSKY_PERMISSION", "OPENSKY_CLIENT_ID", "OPENSKY_CLIENT_SECRET", "ANTHROPIC_API_KEY",
                "BLS_API_KEY", "BEA_API_KEY", "EIA_API_KEY", "POLYGON_API_KEY"}


def __getattr__(name: str):
    if name in SECRET_NAMES:
        from . import secrets
        return secrets.get(name)
    raise AttributeError(name)

# Caps from the blueprint's storage budget (research download cache).
RAW_CACHE_MAX_BYTES = int(os.environ.get("PERSONALBB_RAW_CACHE_GIB", "20")) * 1024**3

DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)
