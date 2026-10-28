"""API keys and other connector secrets.

Lookup order for a name like BRAPI_TOKEN:
  1. Windows Credential Manager, target "PersonalBB/<NAME>" (set from the SOURCES panel;
     encrypted per user by Windows, never written to the repo or the sqlite state)
  2. the process environment
  3. the user's persistent environment (HKCU\\Environment), so a key added with `setx`
     works without restarting the worker

Values are only ever returned to worker code. The HTTP API reports presence and
origin ("credential" / "env"), never the value.
"""

import os
import sys

PREFIX = "PersonalBB/"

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
        if not _advapi.CredReadW(PREFIX + name, _CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
            return None
        try:
            c = p.contents
            return bytes(c.CredentialBlob[: c.CredentialBlobSize]).decode("utf-8")
        finally:
            _advapi.CredFree(p)

    def _cred_write(name: str, value: str) -> None:
        blob = value.encode("utf-8")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        c = _CREDENTIAL(Type=_CRED_TYPE_GENERIC, TargetName=PREFIX + name, CredentialBlobSize=len(blob),
                        CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
                        Persist=_CRED_PERSIST_LOCAL_MACHINE, UserName="PersonalBB")
        if not _advapi.CredWriteW(ctypes.byref(c), 0):
            raise OSError(ctypes.get_last_error(), "CredWriteW failed")

    def _cred_delete(name: str) -> None:
        _advapi.CredDeleteW(PREFIX + name, _CRED_TYPE_GENERIC, 0)

    def _user_env(name: str) -> str | None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                return str(winreg.QueryValueEx(k, name)[0]) or None
        except OSError:
            return None
else:  # non-Windows: environment only
    def _cred_read(name):
        return None

    def _cred_write(name, value):
        raise OSError("secure storage is only implemented for Windows; set an environment variable instead")

    def _cred_delete(name):
        pass

    def _user_env(name):
        return None


def lookup(name: str) -> tuple[str, str | None]:
    """Return (value, origin) with origin in {"credential", "env", None}."""
    v = _cred_read(name)
    if v:
        return v, "credential"
    v = os.environ.get(name) or _user_env(name)
    if v:
        return v, "env"
    return "", None


def get(name: str) -> str:
    return lookup(name)[0]


def put(name: str, value: str) -> None:
    value = (value or "").strip()
    if not value:
        _cred_delete(name)
    else:
        _cred_write(name, value)


def remove(name: str) -> None:
    _cred_delete(name)
