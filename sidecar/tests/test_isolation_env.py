import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import json
import os
import unittest

from personalbb_worker import config, connectors

import _subproc

# What a developer shell may still export after running the fixtures worker or the installed app's launcher.
HOSTILE = {
    "PERSONALBB_MODE": "fixtures", "PERSONALBB_REQUIRE_LOGIN": "1", "PERSONALBB_AUTH_URL": "https://auth.invalid",
    "PERSONALBB_AUTH_KEY": "sb_publishable_leak", "PERSONALBB_SESSION_SUFFIX": "_LEAK", "BRAPI_TOKEN": "leaked-token",
    "PERSONALBB_STATE_DIR": "/nonexistent/state", "PERSONALBB_VAULT": "1", "PERSONALBB_USER_ENV": "1",
}

PROBE = """
import _isolation, json, os
from personalbb_worker import config, license, secrets
print(json.dumps({"mode": config.MODE, "login": license.required(), "auth_url": license.AUTH_URL,
                  "token_secret": license.TOKEN_SECRET, "brapi": secrets.read_env("BRAPI_TOKEN"),
                  "state_dir": str(config.STATE_DIR), "tmp": _isolation.TMP, "vault": os.environ["PERSONALBB_VAULT"]}))
"""


class IsolationEnvTest(unittest.TestCase):
    def test_this_process_is_pinned(self):
        self.assertEqual(config.MODE, "live")
        for name in _isolation.LEAKY + _isolation.SECRET_ENV:
            self.assertNotIn(name, os.environ)

    def test_hostile_shell_is_neutralised(self):
        env = {k: v for k, v in os.environ.items() if k != "PERSONALBB_TEST_TMP"} | HOSTILE
        # _subproc puts sidecar/src and sidecar/tests on the child's sys.path (`import _isolation` in the probe; the
        # bundled Python ignores PYTHONPATH) and keeps SYSTEMROOT / SYSTEMDRIVE; the hostile variables stay as set above
        out = _subproc.run_python(PROBE, env=env, tests=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(got["mode"], "live")
        self.assertFalse(got["login"])
        self.assertNotEqual(got["auth_url"], HOSTILE["PERSONALBB_AUTH_URL"])
        self.assertFalse(got["token_secret"].endswith("_LEAK"))
        self.assertTrue(got["brapi"] is None, "a BRAPI_TOKEN reached the test process")  # never print the value
        self.assertTrue(got["state_dir"].startswith(got["tmp"]))
        self.assertEqual(got["vault"], "0")

    def test_secret_list_covers_every_known_secret(self):
        names = set(config.SECRET_NAMES)
        for c in connectors.CONNECTORS:
            names.update(n for n in [c.get("secret"), *(x.get("secret") for x in c.get("extra", []))] if n)
        self.assertEqual(names - set(_isolation.SECRET_ENV), set())

    def test_every_test_module_imports_isolation_first(self):
        # A module that imports personalbb_worker before _isolation opens the real %LOCALAPPDATA%\PersonalBB when it
        # is the first one a process loads (a single module run, a parallel worker, a test runner's own order).
        # Standard-library imports may come first; nothing else (the worker, test helpers, third-party) may.
        import ast
        import sys
        from pathlib import Path
        missing = []
        for path in sorted(Path(__file__).parent.glob("test_*.py")):
            for node in ast.parse(path.read_text(encoding="utf-8")).body:
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [(node.module or "").split(".")[0]]
                else:
                    continue
                if "_isolation" in names:
                    break
                if any(n not in sys.stdlib_module_names for n in names):
                    missing.append(path.name)
                    break
            else:
                missing.append(path.name)
        self.assertEqual(missing, [], "these test modules must import _isolation before anything that is not stdlib")


if __name__ == "__main__":
    unittest.main()
