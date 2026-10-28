"""Small JSON results cached in the sqlite kv table, with provenance.

`cached(key, ttl, fetch)` returns (data, ingested_at, stale). When the refresh fails and an older copy
exists, that copy is served with stale=True instead of failing the panel (same policy as net.cached_file).
"""

import json
import time

from . import store
from .net import SourceError, now_iso


def cached(key: str, ttl: float, fetch):
    hit = store.kv_get(key)
    old = json.loads(hit) if hit else None
    if old and time.time() - old["epoch"] < ttl:
        return old["data"], old["ingested_at"], False
    try:
        data = fetch()
    except SourceError:
        if old:
            return old["data"], old["ingested_at"], True
        raise
    ingested = now_iso()
    store.kv_set(key, json.dumps({"epoch": time.time(), "ingested_at": ingested, "data": data}, ensure_ascii=False))
    return json.loads(json.dumps(data)), ingested, False  # same shape (tuples → lists) on hits and misses
