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
                "OPENAI_API_KEY",
                "BLS_API_KEY", "BEA_API_KEY", "EIA_API_KEY", "POLYGON_API_KEY", "ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY",
                "FINRA_API_KEY", "FINRA_API_SECRET"}


def __getattr__(name: str):
    if name in SECRET_NAMES:
        from . import secrets
        return secrets.get(name)
    raise AttributeError(name)

# Caps from the blueprint's storage budget (research download cache).
RAW_CACHE_MAX_BYTES = int(os.environ.get("PERSONALBB_RAW_CACHE_GIB", "20")) * 1024**3

# Who is running: "" = the installed app (or a plain source run, as before); "dev" = scripts/dev.ps1 and debug native
# builds; "test" = unit tests (_isolation.py) and scripts/pbb_sandbox.py. A dev/test run never uses the user's real
# folder, so it is refused here, before the mkdir below: nothing is created, no SQLite is opened, no poller starts.
PROFILE = os.environ.get("PERSONALBB_PROFILE", "").strip().lower()
REAL_ROOT = _local / "PersonalBB"

# Optional third-party "packs" (numpy/pandas/…, see packs.py): one pip --target folder per pack under here. Not created
# at import; packs.install() creates it. A dev/test profile without an override defaults to the PersonalBB-Dev tree.
PACKS_DIR = Path(os.environ.get("PERSONALBB_PACKS_DIR") or
                 (_local / ("PersonalBB-Dev" if PROFILE in ("dev", "test") else "PersonalBB") / "packs"))


_DEVICE_PREFIXES = ("\\\\?\\", "\\\\.\\")


def _plain(s: str) -> str:
    r"""Windows aliases of a local path in their plain form: drops the extended-length / device prefix (\\?\, \\.\)
    that Path.resolve() keeps, but only in front of a drive (\\?\C:\...) or UNC\ (\\?\UNC\host\share\...), and maps a
    loopback admin share (\\localhost\C$\...) to its drive. Any other device path (\\?\Volume{GUID}\...,
    \\?\GLOBALROOT\...) is left as it is: stripping its prefix would make it relative to the cwd, while resolve() maps
    it to \\?\C:\... itself."""
    if os.name != "nt":
        return s
    if s[:4] in _DEVICE_PREFIXES:
        rest = s[4:]
        if rest[:4].upper() == "UNC\\":
            s = "\\\\" + rest[4:]
        elif len(rest) >= 2 and "A" <= rest[0].upper() <= "Z" and rest[1] == ":" and rest[2:3] in ("", "\\"):
            s = rest
    if s.startswith("\\\\"):
        host, _, rest = s[2:].partition("\\")
        share, _, tail = rest.partition("\\")
        local = {"localhost", "127.0.0.1", "::1", "[::1]", os.environ.get("COMPUTERNAME", "").lower()} - {""}
        if host.lower() in local and len(share) == 2 and share[0].isalpha() and share[1] == "$":
            s = f"{share[0]}:\\{tail}"
    return s


def _normalised(p: Path) -> str:
    return os.path.normcase(_plain(str(Path(_plain(str(p))).resolve())))


def _parts(p: Path) -> tuple[str, ...]:
    return Path(_normalised(p)).parts


def unresolved_device_path(p: Path) -> bool:
    r"""True when `p` is still a device path (\\?\Volume{GUID}\..., \\?\GLOBALROOT\..., ...) after resolving and
    normalising, i.e. it could not be mapped to a drive or UNC path whose parts can be compared."""
    return os.name == "nt" and _normalised(p)[:4] in _DEVICE_PREFIXES


def _same_folder_as_ancestor(path: Path, root: Path) -> bool:
    """Identity check for aliases the part comparison cannot see (subst drives, other UNC spellings): True when an
    existing ancestor of `path` is the same directory as `root` on disk. Only stats folders, never creates one."""
    try:
        if not root.is_dir():
            return False
        # The path as given (resolve() maps \\?\Volume{GUID}\... and the like natively) and its _plain form.
        starts = {Path(path).resolve(), Path(_plain(str(path))).resolve()}
        for cur in starts:
            for anc in (cur, *cur.parents):
                try:
                    if anc.is_dir() and os.path.samefile(anc, root):
                        return True
                except OSError:
                    continue
    except (OSError, ValueError):
        return False
    return False


def inside_real_root(path: Path, root: Path | None = None) -> bool:
    r"""True when `path` is the real PersonalBB folder or lies under it. Resolved paths are compared part by part
    (case-insensitively on Windows, with \\?\ and loopback-share aliases normalised), so the sibling PersonalBB-Dev
    never matches on its common prefix; when the real folder exists, an on-disk identity check covers other aliases.
    Fails closed: a path that cannot be resolved, or stays a device path the parts cannot be compared for, counts as
    inside."""
    root = REAL_ROOT if root is None else Path(root)
    try:
        if unresolved_device_path(Path(path)):
            return True
        rp = _parts(root)
        return _parts(path)[:len(rp)] == rp or _same_folder_as_ancestor(Path(path), root)
    except (OSError, ValueError):
        return True


def _device_or_error(p: Path) -> bool:
    try:
        return unresolved_device_path(p)
    except (OSError, ValueError):
        return True


def guard_profile() -> None:
    if PROFILE not in ("dev", "test"):
        return
    for name, d in (("PERSONALBB_STATE_DIR", STATE_DIR), ("PERSONALBB_DATA_DIR", DATA_DIR),
                    ("PERSONALBB_PACKS_DIR", PACKS_DIR)):
        if inside_real_root(d):
            where = "is inside" if not _device_or_error(d) else "cannot be told apart from"
            raise SystemExit(f"PersonalBB {PROFILE} profile refused: {name}={d} {where} the real data folder "
                             f"{REAL_ROOT}. Point it at %LOCALAPPDATA%\\PersonalBB-Dev (scripts/dev.ps1 and "
                             f"scripts/pbb_sandbox.py do).")


guard_profile()

DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)
