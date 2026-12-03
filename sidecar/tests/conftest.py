"""pytest glue for the unittest suite (sidecar/pytest.ini). Not needed by `python -m unittest`.

Isolation (CLAUDE.md section 1): every process that runs tests must import `_isolation` before any test module
imports personalbb_worker. Under pytest that is guaranteed here, whatever module a worker happens to load first.

With pytest-xdist the controller process never imports test modules, and it must NOT import `_isolation` either:
`_isolation` exports PERSONALBB_TEST_TMP, the workers would inherit it and all share one sqlite dir (which the
controller would then delete at exit). So the controller skips it and every worker makes its own temp dir. Child
processes started by a test still inherit their worker's dir, as under unittest.
"""

import os
import unittest

import pytest


@pytest.fixture(scope="module", autouse=True)
def _unittest_module_cleanups():
    """Run unittest.addModuleCleanup callbacks after each module, as `python -m unittest` does (pytest calls
    setUpModule/tearDownModule but not the module cleanups, so a patch started in setUpModule would leak into every
    later module of the same process)."""
    yield
    unittest.case.doModuleCleanups()


def _is_xdist_controller(config) -> bool:
    if hasattr(config, "workerinput"):
        return False
    n = getattr(config.option, "numprocesses", None)
    return bool(n) and n != "0"


def pytest_configure(config):
    if _is_xdist_controller(config):
        # A value inherited from the caller's shell would make every worker share (and race on) one dir.
        os.environ.pop("PERSONALBB_TEST_TMP", None)
        return
    import _isolation  # noqa: F401  (pins state/data/packs dirs, PROFILE=test, strips leaked keys)
