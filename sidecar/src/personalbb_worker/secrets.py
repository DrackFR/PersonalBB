"""API keys and other connector secrets.

Lookup order for a name like BRAPI_TOKEN:
  1. the account vault (vault.py: the signed-in user's keys from the accounts database, decrypted in memory)
  2. this computer's secure store, target "PersonalBB/<NAME>": Windows Credential Manager (encrypted per user by
     Windows) or the macOS Keychain; never written to the repo or the sqlite state
  3. the process environment
  4. on Windows, the user's persistent environment (HKCU\\Environment), so a key added with `setx`
     works without restarting the worker

Isolated runs (PERSONALBB_PROFILE=dev|test: scripts/dev.ps1, test workers, pbb_sandbox.py, the unit tests) never read
the user's real keys. Step 1 is off there, step 2 uses the separate target "PersonalBB-Dev/<NAME>" (a developer
saves test keys there), step 3 reads only PERSONALBB_TEST_<NAME> (a plain BRAPI_TOKEN may be the real key that
`setx` put in every process), step 4 is skipped. No test key = "sem chave de teste".

Values are only ever returned to worker code. The HTTP API reports presence and
origin ("account" / "credential" / "env"), never the value. While the vault is active, SOURCES saves to it.
"""

import os
import subprocess
import sys

PREFIX = "PersonalBB/"
DEV_PREFIX = "PersonalBB-Dev/"  # credential target prefix of isolated (dev/test) runs: test keys only
TEST_ENV_PREFIX = "PERSONALBB_TEST_"  # the only environment variables an isolated run reads


def isolated() -> bool:
    """True for a dev/test profile (scripts/dev.ps1, test workers, pbb_sandbox, unit tests). Read from the
    environment on every call: secrets.py must not import config (which opens folders)."""
    return os.environ.get("PERSONALBB_PROFILE", "").strip().lower() in ("dev", "test")


def _target(name: str) -> str:
    return (DEV_PREFIX if isolated() else PREFIX) + name


def no_key_text(name: str = "") -> str:
    """Wording for a live check that found no key."""
    if not isolated():
        return "sem chave"
    return (f"sem chave de teste — salve {name or '<NOME>'} no alvo {DEV_PREFIX}<NOME> do Gerenciador de Credenciais "
            f"ou exporte {TEST_ENV_PREFIX}{name or '<NOME>'} (as chaves reais do usuário não são lidas)")

if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes as wt
    import winreg

    class _CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR), ("Comment", wt.LPWSTR),
            ("LastWritten", wt.FILETIME), ("CredentialBlobSize", wt.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wt.DWORD),
            ("AttributeCount", wt.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wt.LPWSTR),
            ("UserName", wt.LPWSTR),
        ]

    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    _advapi.CredReadW.restype = wt.BOOL
    _advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wt.DWORD]
    _advapi.CredWriteW.restype = wt.BOOL
    _advapi.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    _advapi.CredDeleteW.restype = wt.BOOL
    _advapi.CredFree.argtypes = [ctypes.c_void_p]
    _CRED_TYPE_GENERIC = 1
    _CRED_PERSIST_LOCAL_MACHINE = 2

    def _cred_read(name: str) -> str | None:
        p = ctypes.POINTER(_CREDENTIAL)()
        if not _advapi.CredReadW(_target(name), _CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
            return None
        try:
            c = p.contents
            return bytes(c.CredentialBlob[: c.CredentialBlobSize]).decode("utf-8")
        finally:
            _advapi.CredFree(p)

    def _cred_write(name: str, value: str) -> None:
        blob = value.encode("utf-8")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        c = _CREDENTIAL(Type=_CRED_TYPE_GENERIC, TargetName=_target(name), CredentialBlobSize=len(blob),
                        CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
                        Persist=_CRED_PERSIST_LOCAL_MACHINE, UserName="PersonalBB")
        if not _advapi.CredWriteW(ctypes.byref(c), 0):
            raise OSError(ctypes.get_last_error(), "CredWriteW failed")

    def _cred_delete(name: str) -> None:
        _advapi.CredDeleteW(_target(name), _CRED_TYPE_GENERIC, 0)

    def _user_env(name: str) -> str | None:
        if os.environ.get("PERSONALBB_USER_ENV") == "0":
            return None  # the test suite: a key set with `setx` on this computer must not reach the tests
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                return str(winreg.QueryValueEx(k, name)[0]) or None
        except OSError:
            return None
elif sys.platform == "darwin":  # macOS Keychain through the `security` tool (login keychain, generic password)
    def _security(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["/usr/bin/security", *args], capture_output=True, text=True, timeout=15)

    def _cred_read(name: str) -> str | None:
        r = _security("find-generic-password", "-s", _target(name), "-a", "PersonalBB", "-w")
        return r.stdout.rstrip("\n") or None if r.returncode == 0 else None

    def _cred_write(name: str, value: str) -> None:
        # -U updates an existing item. The value is passed as an argument, briefly visible to this user's processes.
        r = _security("add-generic-password", "-U", "-s", _target(name), "-a", "PersonalBB", "-w", value)
        if r.returncode != 0:
            raise OSError(r.returncode, f"Keychain: {r.stderr.strip()[:200]}")

    def _cred_delete(name: str) -> None:
        _security("delete-generic-password", "-s", _target(name), "-a", "PersonalBB")

    def _user_env(name):
        return None
else:  # other systems: environment only
    def _cred_read(name):
        return None

    def _cred_write(name, value):
        raise OSError("secure storage is only implemented for Windows and macOS; set an environment variable instead")

    def _cred_delete(name):
        pass

    def _user_env(name):
        return None


def read_local(name: str) -> str | None:
    """This computer's secure store only (no vault, no environment)."""
    return _cred_read(name)


def write_local(name: str, value: str) -> None:
    _cred_write(name, value)


def delete_local(name: str) -> None:
    _cred_delete(name)


def read_env(name: str) -> str | None:
    if isolated():
        return os.environ.get(TEST_ENV_PREFIX + name) or None
    return os.environ.get(name) or _user_env(name)


def _vault_value(name: str) -> str | None:
    try:
        from . import vault
        return vault.peek(name)
    except Exception:
        return None  # the vault never blocks a local key


def lookup(name: str) -> tuple[str, str | None]:
    """Return (value, origin) with origin in {"account", "credential", "env", None}."""
    v = None if isolated() else _vault_value(name)
    if v:
        return v, "account"
    v = _cred_read(name)
    if v:
        return v, "credential"
    v = read_env(name)
    if v:
        return v, "env"
    return "", None


def get(name: str) -> str:
    return lookup(name)[0]


def put(name: str, value: str) -> None:
    """Save a key: to the account vault while it is active, else to this computer's secure store."""
    value = (value or "").strip()
    from . import vault
    if not isolated() and not name.startswith(vault.LOCAL_ONLY) and vault.active():
        vault.put_many({name: value})
        return
    if not value:
        _cred_delete(name)
    else:
        _cred_write(name, value)


def remove(name: str) -> None:
    _cred_delete(name)
