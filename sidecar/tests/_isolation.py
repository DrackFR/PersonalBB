"""Shared throwaway state/data dirs for tests that touch the sqlite store.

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
# The account key vault stays off in tests: no real Credential Manager/Keychain item, no call with a real session.
# test_vault.py turns it on with fakes.
os.environ["PERSONALBB_VAULT"] = "0"
