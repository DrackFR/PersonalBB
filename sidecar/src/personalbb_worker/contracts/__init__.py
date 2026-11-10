"""Versioned response contracts (C08). Declarations: schemas.py; metadata builders: meta.py; machinery: core.py.
Guide: docs/contracts.md.

The HTTP layer calls respond(path, payload) on every 200 GET answer (app.Handler._run). For a contracted route it adds
"contract" and "metadata", then validates the result against the declaration:

  strict   (PERSONALBB_PROFILE=dev or test: unit tests, scripts/dev.ps1, sandbox runs) — a violation raises
           ContractViolation, so the request fails with HTTP 500 and the message names the field.
  lenient  (installed app, profile unset) — the user still gets the data: the violation is logged to the worker
           console, non-finite numbers become null (json.dumps would write invalid NaN / Infinity) and the response
           carries "contract_violation".
  off      kill switch (PERSONALBB_CONTRACTS=off): the payload passes untouched.
PERSONALBB_CONTRACTS=strict|lenient|off overrides the profile.

Round 2: the ASK tool layer stamps and validates in process too (in_process: api_get / read_panel results of
contracted routes; ask_sql: run_sql results), so the model gets the contract tag and metadata (source, asof, stale).
Other in-process callers (Excel, other modules) still get the handler's usual payload.

dumps() is the JSON encoder of every HTTP answer and ASK stream event: a NaN/±Inf anywhere (contracted or not)
becomes null and is logged, instead of the invalid tokens NaN / Infinity json.dumps writes by default.
"""

import json
import os
import sys
import threading
import urllib.parse

from . import core
from .schemas import CONTRACTS

MODES = ("strict", "lenient", "off")
LOG_FIRST = 20  # log the first violations of each contract, then one in every LOG_EVERY
LOG_EVERY = 100

_counts: dict[str, int] = {}
_lock = threading.Lock()


class ContractViolation(Exception):
    """A response that does not follow its declared contract (strict mode). Not a ValueError: it is a worker bug,
    not a bad request, so the HTTP layer answers 500."""

    def __init__(self, tag: str, errors: list[str]):
        self.tag, self.errors = tag, errors
        super().__init__(f"{tag}: " + "; ".join(errors[:5]) + (f" (+{len(errors) - 5})" if len(errors) > 5 else ""))


def mode() -> str:
    m = (os.environ.get("PERSONALBB_CONTRACTS") or "").strip().lower()
    if m in MODES:
        return m
    from .. import config
    return "strict" if config.PROFILE in ("dev", "test") else "lenient"


def by_tag(tag: str) -> core.Contract:
    return next(c for c in CONTRACTS if c.tag == tag)


def find(path: str) -> tuple[core.Contract, str] | None:
    """(contract, route pattern) for a request path, also when it arrives percent-encoded (%5EBVSP)."""
    for p in dict.fromkeys((path, urllib.parse.unquote(path))):
        for c in CONTRACTS:
            if (pattern := c.match(p)) is not None:
                return c, pattern
    return None


def violations() -> dict[str, int]:
    """Violations counted per contract tag since the worker started."""
    with _lock:
        return dict(_counts)


def _log(tag: str, path: str, errors: list[str], quiet: bool = False):
    with _lock:
        n = _counts[tag] = _counts.get(tag, 0) + 1
    if not quiet and (n <= LOG_FIRST or n % LOG_EVERY == 0):
        print(f"[contract] {tag} violated by {path} (#{n}): " + "; ".join(errors[:5]), file=sys.stderr, flush=True)


def apply(contract: core.Contract, pattern: str, path: str, payload: dict, how: str | None = None) -> dict:
    """Stamp and validate one payload under `contract` (respond() finds the contract by path)."""
    how = how or mode()
    if how == "off":
        return payload
    try:
        out = {**contract.stamp(path, payload, pattern), "contract": contract.tag}
        errors = contract.validate(out)
    except Exception as e:  # a metadata builder failing is a violation too, never a crash of the user's request
        if how == "strict":
            raise
        out, errors = {**payload, "contract": contract.tag}, [f"metadata: {type(e).__name__}: {e}"]
    if not errors:
        return out
    _log(contract.tag, path, errors, quiet=how == "strict")  # strict: the exception carries the message
    if how == "strict":
        raise ContractViolation(contract.tag, errors)
    # Degrade: NaN/Inf become null first, then the metadata is rebuilt from the cleaned payload, so it describes what
    # the user gets (a nulled close counts in missing_values, asof skips it).
    clean = core.sanitize(payload)
    try:
        out = core.sanitize({**contract.stamp(path, clean, pattern), "contract": contract.tag})
        left = contract.validate(out)
    except Exception as e:
        out, left = {**clean, "contract": contract.tag}, [f"metadata: {type(e).__name__}: {e}"]
    out["contract_violation"] = {"contract": contract.tag, "count": len(errors), "errors": errors[:10],
                                 "note": "resposta fora do contrato: NaN/Inf viraram null e os metadados foram refeitos"
                                         + (f"; ainda fora do contrato: {left[0]}" if left else "")}
    return out


TS_FILE = "apps/desktop/src/contracts.gen.ts"  # relative to the repo root
TS_HEADER = ("// GENERATED by scripts/gen-contract-types.py from sidecar/src/personalbb_worker/contracts/schemas.py"
             " — do not edit.\n// Type-only (no runtime code). Guide: docs/contracts.md. "
             "Regenerate: python scripts/gen-contract-types.py")


def typescript() -> str:
    """The content of apps/desktop/src/contracts.gen.ts for the current declarations."""
    return core.render_ts(CONTRACTS, TS_HEADER)


_BY_PATTERN = {p: c for c in CONTRACTS for p in c.routes}


def respond(path: str, payload, pattern: str | None = None):
    """The HTTP answer for `path`: contracted routes get stamped and validated, everything else passes untouched.
    `pattern` is the route pattern the dispatcher matched (app.Handler passes it); without it the path is matched."""
    if type(payload) is not dict:
        return payload
    if pattern is not None:
        c = _BY_PATTERN.get(pattern)
        return payload if c is None else apply(c, pattern, path, payload)
    hit = find(path)
    if hit is None:
        return payload
    return apply(hit[0], hit[1], path, payload)


def in_process_mode() -> str:
    """Validation of in-process results (ASK tools, MCP bridge; lead decision 2026-11-10): lenient in every profile —
    a degraded result is marked (contract_violation, the [Tn] header says DEGRADADO) and logged, the answer goes on —
    except PERSONALBB_PROFILE=test, where the unit tests stay strict. PERSONALBB_CONTRACTS=off switches it off.
    HTTP answers keep mode() (strict in dev and test)."""
    if (os.environ.get("PERSONALBB_CONTRACTS") or "").strip().lower() == "off":
        return "off"
    from .. import config
    return "strict" if config.PROFILE == "test" else "lenient"


def in_process(pattern: str, path: str, payload, how: str | None = None):
    """A handler's result as the ASK tools (and the MCP bridge) hand it on (ai.api_get): a contracted route gets
    stamped and validated, with contract and metadata first so a result trimmed to the tool limit still carries them.
    how: the mode (default in_process_mode()). Uncontracted routes pass untouched."""
    c = _BY_PATTERN.get(pattern)
    if c is None or type(payload) is not dict:
        return payload
    return _head(apply(c, pattern, path, payload, how or in_process_mode()))


def ask_sql(result: dict, tables, how: str | None = None) -> dict:
    """The ASK run_sql result with the tables it read, the ask_sql.v1 tag and its metadata."""
    from .schemas import ASK_SQL
    return _head(apply(ASK_SQL, "", "run_sql", {**result, "tables": sorted({str(t) for t in tables or ()})},
                       how or in_process_mode()))


def _head(out: dict) -> dict:
    head = {k: out[k] for k in ("contract", "metadata", "contract_violation") if k in out}
    return {**head, **{k: v for k, v in out.items() if k not in head}} if head else out


def dumps(payload, where: str = "", compact: bool = False) -> str:
    """JSON text of an answer. Non-finite numbers are not JSON: they become null, the first ones are logged with the
    request path (no query string) and counted under "json" in violations(). compact: no spaces after , and :."""
    sep = (",", ":") if compact else None
    try:
        return json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False, separators=sep)
    except ValueError as e:
        if "JSON compliant" not in str(e):
            raise  # a circular reference: not ours to hide
    _log("json", where.split("?", 1)[0] or "?", ["NaN/Infinity convertido em null (resposta fora do JSON)"])
    return json.dumps(core.sanitize(payload), ensure_ascii=False, default=str, allow_nan=False, separators=sep)
