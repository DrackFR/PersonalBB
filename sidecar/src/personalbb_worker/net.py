"""HTTP fetching with an on-disk raw cache and provenance metadata.

Every downloaded file is stored once under DATA_DIR/raw/<source>/ next to a
.meta.json recording the URL and fetch time, so panels can show
"fonte · ingerido" honestly and repeated requests do not hit providers.
"""

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import config

USER_AGENT = "PersonalBB/0.1 (private single-user research terminal)"


class SourceError(Exception):
    """A provider could not be reached or returned an error."""

    def __init__(self, source: str, message: str, status: int | None = None):
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _require_online(source: str) -> None:
    if config.MODE == "fixtures":
        raise SourceError(source, "offline (fixtures mode)")


def get_bytes(url: str, source: str, timeout: float = 60) -> bytes:
    _require_online(source)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise SourceError(source, f"HTTP {e.code}", e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(source, f"network error: {e}") from e


def get_json(url: str, source: str, timeout: float = 30):
    return json.loads(get_bytes(url, source, timeout).decode("utf-8"))


def cached_file(url: str, source: str, name: str, ttl_seconds: float) -> tuple[Path, dict]:
    """Return (path, meta) for a raw file, downloading if missing or older than ttl.

    If the refresh fails but a previous copy exists, the stale copy is returned
    with meta["stale"] = True rather than failing the panel.
    """
    folder = config.DATA_DIR / "raw" / source.lower().replace(" ", "_")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    meta_path = folder / (name + ".meta.json")
    meta = json.loads(meta_path.read_text("utf-8")) if meta_path.exists() else None
    fresh = path.exists() and meta and (time.time() - meta.get("fetched_epoch", 0)) < ttl_seconds
    if fresh:
        return path, meta
    try:
        data = get_bytes(url, source, timeout=300)
    except SourceError:
        if path.exists() and meta:
            return path, {**meta, "stale": True}
        raise
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    meta = {"url": url, "source": source, "fetched_at": now_iso(), "fetched_epoch": time.time(), "bytes": len(data)}
    meta_path.write_text(json.dumps(meta), "utf-8")
    return path, meta


def raw_cache_usage() -> dict:
    root = config.DATA_DIR / "raw"
    total = 0
    files = 0
    if root.exists():
        for p in root.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
                files += 1
    return {"bytes": total, "files": files, "limit_bytes": config.RAW_CACHE_MAX_BYTES}
