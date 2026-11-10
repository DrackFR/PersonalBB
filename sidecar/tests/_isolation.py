"""Shared throwaway state/data dirs for tests that touch the sqlite store, and an environment pinned so the suite
gives the same result whatever the caller's shell exports.

config.py and store.py bind their paths at first import, so every test module
must import this BEFORE importing personalbb_worker. The first import wins;
later imports reuse the same directory. Cleaned up at interpreter exit.
"""

import atexit
import os
import shutil
import tempfile

if "PERSONALBB_TEST_TMP" not in os.environ:
    os.environ["PERSONALBB_TEST_TMP"] = tempfile.mkdtemp(prefix="personalbb_test_")
    atexit.register(shutil.rmtree, os.environ["PERSONALBB_TEST_TMP"], ignore_errors=True)

TMP = os.environ["PERSONALBB_TEST_TMP"]
os.environ["PERSONALBB_STATE_DIR"] = os.path.join(TMP, "state")
os.environ["PERSONALBB_DATA_DIR"] = os.path.join(TMP, "data")
# config.py refuses a test profile whose state/data dir is inside the real %LOCALAPPDATA%\PersonalBB.
os.environ["PERSONALBB_PROFILE"] = "test"
# The account key vault stays off in tests: no real Credential Manager/Keychain item, no call with a real session.
# test_vault.py turns it on with fakes.
os.environ["PERSONALBB_VAULT"] = "0"
# Keys saved with `setx` live in HKCU\Environment, which popping os.environ below cannot reach: secrets.py skips it.
os.environ["PERSONALBB_USER_ENV"] = "0"

# A developer shell often still has the fixtures worker's PERSONALBB_MODE=fixtures, or the installed app's sign-in
# settings: tests assume live mode (the ones about fixtures mode patch config.MODE) and no sign-in gate.
os.environ["PERSONALBB_MODE"] = "live"
LEAKY = (
    "PERSONALBB_REQUIRE_LOGIN", "PERSONALBB_AUTH_URL", "PERSONALBB_AUTH_KEY", "PERSONALBB_SESSION_SUFFIX",
    "PERSONALBB_URL", "PERSONALBB_WORKER_URL", "PERSONALBB_HTTP_THREADS", "PERSONALBB_BRAPI_QUOTA",
    "PERSONALBB_RAW_CACHE_GIB", "PERSONALBB_NOTEBOOK_DIR", "PERSONALBB_NB_WITH", "PERSONALBB_AIR_TRAIL_HOURS",
)
# Connector keys in the process environment (secrets.py lookup step 3); test_isolation_env checks this list
# against config.SECRET_NAMES and the connector registry.
SECRET_ENV = (
    "BRAPI_TOKEN", "FRED_API_KEY", "TIINGO_API_KEY", "SEC_USER_AGENT", "COINGECKO_API_KEY", "FINNHUB_API_KEY",
    "AISSTREAM_API_KEY", "OPENSKY_PERMISSION", "OPENSKY_CLIENT_ID", "OPENSKY_CLIENT_SECRET", "ANTHROPIC_API_KEY",
    "BLS_API_KEY", "BEA_API_KEY", "EIA_API_KEY", "POLYGON_API_KEY",
    "FACTSET_USERNAME_SERIAL", "FACTSET_API_KEY",
)
for _name in LEAKY + SECRET_ENV:
    os.environ.pop(_name, None)
