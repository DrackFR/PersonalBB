"""Child Python probes that behave the same under the system Python and the bundled one.

Several tests start a child interpreter that imports personalbb_worker (a fresh process is the only way to see import-time
behaviour: config.py binds its paths once, the schema probe, the two-process budget race…). Two things differ between
interpreters on Windows:

* The bundled embeddable Python (apps/desktop/src-tauri/python/python.exe, 3.13) has a ``python313._pth`` file. It
  switches on isolated mode: PYTHONPATH is ignored, and neither the current directory nor the script's directory is put on
  sys.path. A child that relied on ``env["PYTHONPATH"]`` cannot import personalbb_worker or _isolation there. These helpers
  put sidecar/src (and sidecar/tests when the probe imports _isolation) on sys.path from inside the child, the way
  test_contracts_gen.py does, so the same probe text runs under both interpreters. PYTHONPATH is left to the caller: it
  is harmless on the system Python and the isolation tests set it on purpose.
* A child started without SYSTEMROOT / SYSTEMDRIVE makes Windows write its shell cache to a literal
  "%SystemDrive%\\ProgramData\\…" folder under the current directory (a stray directory at the repo root). Both variables
  are therefore always forwarded, and the child's cwd defaults to the tests' throwaway directory, never the repo.

Nothing here touches the isolation: the child's PERSONALBB_* variables are exactly what the caller passes (or this
process's, already pinned by _isolation), and the helpers never read or print any key.
"""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # sidecar/tests
SRC = HERE.parent / "src"                       # sidecar/src (the personalbb_worker package's parent)

PIPE = subprocess.PIPE  # for popen_python callers

# Variables a Windows child needs even with an otherwise minimal environment.
_WINDOWS_VARS = ("SYSTEMROOT", "SYSTEMDRIVE")


def child_env(env: dict | None = None, **extra: str) -> dict:
    """A copy of `env` (default: this process's environment) plus `extra`, with SYSTEMROOT and SYSTEMDRIVE present on
    Windows (taken from this process, SystemDrive defaulting to C:)."""
    out = dict(os.environ if env is None else env)
    out.update(extra)
    if os.name == "nt":
        for name in _WINDOWS_VARS:
            if not out.get(name):
                out[name] = os.environ.get(name) or ("C:" if name == "SYSTEMDRIVE" else "")
    return out


def bootstrap(code: str, *, tests: bool = False) -> str:
    """`code` preceded by the sys.path inserts that make personalbb_worker (and, with tests=True, the test helper
    modules such as _isolation) importable whatever the interpreter does with PYTHONPATH."""
    paths = [str(SRC)] + ([str(HERE)] if tests else [])
    return f"import sys; sys.path[0:0] = {paths!r}\n{code}"


def _cwd(cwd) -> str:
    if cwd is not None:
        return str(cwd)
    tmp = os.environ.get("PERSONALBB_TEST_TMP")  # set by _isolation; a literal temp dir, never the repo or the real folder
    if not tmp:
        raise RuntimeError("import _isolation before _subproc: the child needs the tests' throwaway directory as cwd")
    return tmp


def run_python(code: str, *args: str, env: dict | None = None, cwd=None, tests: bool = False,
               timeout: float = 120, **kw) -> subprocess.CompletedProcess:
    """Run `code` in a child of sys.executable and return the CompletedProcess (stdout and stderr captured as text).
    `args` arrive as sys.argv[1:]."""
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run([sys.executable, "-c", bootstrap(code, tests=tests), *args], env=child_env(env),
                          cwd=_cwd(cwd), timeout=timeout, **kw)


def popen_python(code: str, *args: str, env: dict | None = None, cwd=None, tests: bool = False,
                 **kw) -> subprocess.Popen:
    """Like run_python, but start the child and return the Popen (for probes that talk over stdin / stdout)."""
    kw.setdefault("text", True)
    return subprocess.Popen([sys.executable, "-c", bootstrap(code, tests=tests), *args], env=child_env(env),
                            cwd=_cwd(cwd), **kw)
