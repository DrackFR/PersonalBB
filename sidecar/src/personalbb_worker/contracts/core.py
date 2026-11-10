"""Contract machinery (stdlib only): declared types, compiled validators and the TypeScript emitter.

A contract is a versioned declaration of one JSON response. Declarations are plain Python objects:

    Obj("PriceBarV1", {"date": F(Date()), "close": F(Null(Num(positive=True)))})

- Obj      object with declared fields; undeclared keys are allowed (responses grow additively) but still checked
           for JSON safety. open=True also gives the TypeScript type an index signature.
- F        a field: required unless required=False; doc becomes the TS comment.
- Null(t)  t or null. Absence of a value is null (with a reason elsewhere in the payload), never 0.
- Num      finite number only: NaN and ±Inf are rejected everywhere, also inside undeclared keys, since JSON cannot
           carry them (json.dumps would write the invalid tokens NaN / Infinity). positive / nonneg / integer narrow it.
- Str, Bool, Date (YYYY-MM-DD), Lit (one exact string), Arr, Map (string keys), Any (unknown).

Validation returns a list of messages ("bars[3].close: NaN"); an empty list means the payload conforms. The
TypeScript emitter walks the same declarations, so the UI types cannot drift from what is validated.
"""

import math
import re

MAX_ERRORS = 50  # a broken series yields one message per bar: stop collecting (and checking) after this many

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


class Stop(Exception):
    """Raised inside a check once MAX_ERRORS messages were collected."""


class Errors(list):
    def add(self, path: str, msg: str):
        self.append(f"{path or '$'}: {msg}")
        if len(self) >= MAX_ERRORS:
            raise Stop


def _desc(v) -> str:
    if isinstance(v, float) and not math.isfinite(v):
        return "NaN" if v != v else ("Infinity" if v > 0 else "-Infinity")
    s = repr(v)
    return s if len(s) <= 40 else s[:37] + "..."


def json_safe(v, path: str, errs: Errors):
    """Undeclared content: only JSON types, no non-finite number."""
    t = type(v)
    if t is float:
        if not math.isfinite(v):
            errs.add(path, f"{_desc(v)} is not valid JSON")
    elif t is dict:
        for k, x in v.items():
            if type(k) is not str:
                errs.add(path, f"non-string key {_desc(k)}")
            json_safe(x, f"{path}.{k}", errs)
    elif t is list or t is tuple:
        for i, x in enumerate(v):
            json_safe(x, f"{path}[{i}]", errs)
    elif v is not None and t not in (str, int, bool):
        errs.add(path, f"{type(v).__name__} is not a JSON type")


# ------------------------------------------------------------------ types

class Type:
    def checker(self):
        """A function (value, path, errs) that adds a message for every violation."""
        raise NotImplementedError

    def ts(self, emit) -> str:
        raise NotImplementedError

    def objects(self):
        """Obj declarations reachable from this type (for the emitter)."""
        return []


class Any(Type):
    def checker(self):
        return json_safe

    def ts(self, emit):
        return "unknown"


class Str(Type):
    def __init__(self, enum: tuple | None = None, nonempty: bool = False):
        self.enum, self.nonempty = tuple(enum) if enum else None, nonempty

    def checker(self):
        enum, nonempty = self.enum, self.nonempty

        def check(v, path, errs):
            if type(v) is not str:
                errs.add(path, f"expected string, got {_desc(v)}")
            elif enum and v not in enum:
                errs.add(path, f"{_desc(v)} not in {list(enum)}")
            elif nonempty and not v.strip():
                errs.add(path, "empty string")
        return check

    def ts(self, emit):
        return " | ".join(f'"{e}"' for e in self.enum) if self.enum else "string"


class Lit(Str):
    def __init__(self, value: str):
        super().__init__((value,))


class Date(Type):
    def checker(self):
        def check(v, path, errs):
            if type(v) is not str or not _DATE.match(v):
                errs.add(path, f"expected ISO date YYYY-MM-DD, got {_desc(v)}")
        return check

    def ts(self, emit):
        return "string"


class Bool(Type):
    def checker(self):
        def check(v, path, errs):
            if type(v) is not bool:
                errs.add(path, f"expected boolean, got {_desc(v)}")
        return check

    def ts(self, emit):
        return "boolean"


class Num(Type):
    def __init__(self, positive: bool = False, nonneg: bool = False, integer: bool = False, le: float | None = None):
        self.positive, self.nonneg, self.integer, self.le = positive, nonneg, integer, le

    def checker(self):
        positive, nonneg, integer, le = self.positive, self.nonneg, self.integer, self.le

        def check(v, path, errs):
            t = type(v)
            if t is float:
                if not math.isfinite(v):
                    errs.add(path, f"{_desc(v)} (non-finite numbers are not valid JSON)")
                    return
                if integer and not v.is_integer():
                    errs.add(path, f"expected integer, got {_desc(v)}")
                    return
            elif t is not int:  # bool is not a number here
                errs.add(path, f"expected number, got {_desc(v)}")
                return
            if positive and v <= 0:
                errs.add(path, f"expected > 0, got {_desc(v)} (a missing value is null, not 0)")
            elif nonneg and v < 0:
                errs.add(path, f"expected >= 0, got {_desc(v)}")
            elif le is not None and v > le:
                errs.add(path, f"expected <= {le}, got {_desc(v)}")
        return check

    def ts(self, emit):
        return "number"


class Null(Type):
    def __init__(self, inner: Type):
        self.inner = inner

    def checker(self):
        inner = self.inner.checker()

        def check(v, path, errs):
            if v is not None:
                inner(v, path, errs)
        return check

    def ts(self, emit):
        return f"{self.inner.ts(emit)} | null"

    def objects(self):
        return self.inner.objects()


class Arr(Type):
    def __init__(self, item: Type, ascending: str | bool | None = None):
        """ascending: the key (of object items) whose values must be strictly increasing, or True for the items
        themselves — dated series sorted by date without duplicates (charts reject unsorted or repeated times)."""
        self.item, self.ascending = item, ascending

    def checker(self):
        item, key = self.item.checker(), self.ascending

        def check(v, path, errs):
            if type(v) is not list:
                errs.add(path, f"expected array, got {_desc(v)}")
                return
            prev = None
            for i, x in enumerate(v):
                item(x, f"{path}[{i}]", errs)
                if key is True or (key is not None and type(x) is dict):
                    cur = x if key is True else x.get(key)
                    if prev is not None and cur is not None and type(cur) is type(prev) and not cur > prev:
                        at = f"{path}[{i}]" if key is True else f"{path}[{i}].{key}"
                        errs.add(at, f"{_desc(cur)} after {_desc(prev)}: not strictly ascending")
                    prev = cur if cur is not None else prev
        return check

    def ts(self, emit):
        inner = self.item.ts(emit)
        return f"({inner})[]" if "|" in inner else f"{inner}[]"

    def objects(self):
        return self.item.objects()


class Map(Type):
    def __init__(self, value: Type):
        self.value = value

    def checker(self):
        value = self.value.checker()

        def check(v, path, errs):
            if type(v) is not dict:
                errs.add(path, f"expected object, got {_desc(v)}")
                return
            for k, x in v.items():
                if type(k) is not str:
                    errs.add(path, f"non-string key {_desc(k)}")
                value(x, f"{path}.{k}", errs)
        return check

    def ts(self, emit):
        return f"Record<string, {self.value.ts(emit)}>"

    def objects(self):
        return self.value.objects()


class F:
    """A declared field. ts_optional: required by the validator but optional in TypeScript — fields the worker adds
    to every answer now (contract, metadata) that an older worker's answer lacks."""

    def __init__(self, type_: Type, required: bool = True, doc: str = "", ts_optional: bool = False):
        self.type, self.required, self.doc, self.ts_optional = type_, required, doc, ts_optional


class Obj(Type):
    def __init__(self, name: str, fields: dict, doc: str = "", open: bool = False, checks: tuple = ()):
        """checks: functions (obj, path, errs) for rules across fields (stale ⇒ reason, equal array lengths…)."""
        self.name, self.fields, self.doc, self.open, self.checks = name, dict(fields), doc, open, tuple(checks)
        self._compiled = None

    def checker(self):
        if self._compiled is None:
            self._compiled = self._compile()
        return self._compiled

    def _compile(self):
        fields = [(k, f.required, f.type.checker()) for k, f in self.fields.items()]
        declared = set(self.fields)
        checks = self.checks

        def check(v, path, errs):
            if type(v) is not dict:
                errs.add(path, f"expected object {self.name}, got {_desc(v)}")
                return
            for k, required, chk in fields:
                if k in v:
                    chk(v[k], f"{path}.{k}" if path else k, errs)
                elif required:
                    errs.add(f"{path}.{k}" if path else k, "missing")
            for k, x in v.items():
                if k not in declared:
                    json_safe(x, f"{path}.{k}" if path else str(k), errs)
            for c in checks:
                c(v, path, errs)
        return check

    def ts(self, emit):
        emit(self)
        return self.name

    def objects(self):
        return [self]


class Contract:
    """One versioned response: tag "<name>.v<version>", the route patterns it covers (exactly as registered in
    ROUTES_GET, which is also how ai_exposure classifies them), the declared body and the function that adds the
    metadata the handler does not produce itself (stamp(path, payload, pattern) -> new payload; never mutates).

    Every body gets two framework fields: "contract" (the tag) and, on a degraded response, "contract_violation"."""

    def __init__(self, name: str, version: int, routes: tuple, body: Obj, stamp, doc: str = ""):
        self.name, self.version, self.routes, self.stamp, self.doc = name, version, tuple(routes), stamp, doc
        self.tag = f"{name}.v{version}"
        self.patterns = [re.compile(p) for p in self.routes]
        body.fields = {"contract": F(Lit(self.tag), doc=f"Contract tag of this response ({self.tag}); absent from an "
                                                         "older worker.", ts_optional=True),
                       **body.fields,
                       "contract_violation": F(VIOLATION, required=False,
                                               doc="Present only when the installed app served a response that broke "
                                                   "its contract (fields may be missing; NaN/Inf replaced by null)."),
                       "manifest": F(MANIFEST, required=False, ts_optional=True,
                                     doc="C12 execution manifest (docs/manifests.md): added by the HTTP layer; an "
                                         "in-process answer may carry the handler's recipe instead.")}
        body._compiled = None
        self.body = body

    def match(self, path: str) -> str | None:
        """The route pattern this path belongs to, or None."""
        for p, rx in zip(self.routes, self.patterns):
            if rx.match(path):
                return p
        return None

    def validate(self, payload) -> list[str]:
        return validate(self.body, payload)


MANIFEST = Obj("ExecutionManifestV1", {
    "schema": F(Str(("personalbb.manifest/1", "personalbb.manifest-recipe/1")),
                doc="personalbb.manifest/1 (HTTP answers) or personalbb.manifest-recipe/1 (a handler's recipe)."),
    "kind": F(Str(), required=False),
    "flow": F(Str(), required=False),
    "contract": F(Null(Str()), required=False),
    "engine": F(Map(Any()), required=False, doc="module, app_version, code_sha256 (+ engine_version)."),
    "params": F(Map(Any()), required=False, doc="Request path and query; resolved dates; clock (the day taken as today)."),
    "seed": F(Any(), required=False),
    "inputs": F(Arr(Map(Any())), required=False, doc="name, rows, first, last, sha256 … of each input read."),
    "coverage": F(Map(Any()), required=False),
    "complete": F(Bool(), required=False, doc="false: something read is listed in not_fingerprinted."),
    "not_fingerprinted": F(Arr(Str()), required=False),
    "result_sha256": F(Null(Str()), required=False, doc="SHA-256 of the answer without volatile / age-derived keys."),
    "fingerprint": F(Str(), required=False, doc="SHA-256 of {schema, flow, contract, engine, params, seed, inputs}."),
    "build": F(Map(Any()), required=False, doc="Build id and where it came from (provenance, not fingerprinted)."),
    "computed_at": F(Str(), required=False),
    "error": F(Str(), required=False, doc="The manifest could not be built (the answer is unaffected)."),
}, open=True, doc="Execution manifest of a calculation (C12): what is needed to recompute it.")

VIOLATION = Obj("ContractViolation", {
    "contract": F(Str(), doc="Tag the response was meant to follow."),
    "count": F(Num(integer=True, nonneg=True), doc="Messages found (capped)."),
    "errors": F(Arr(Str()), doc="First messages, e.g. 'bars[3].close: NaN'."),
    "note": F(Str()),
}, doc="Why a response does not follow its contract (installed app only; dev/test profiles fail the request).")


def validate(t: Type, value) -> list[str]:
    errs = Errors()
    try:
        t.checker()(value, "", errs)
    except Stop:
        errs.append(f"… stopped after {MAX_ERRORS} messages")
    return list(errs)


def sanitize(v):
    """A copy with every non-finite number replaced by null (the degraded response of a violation)."""
    t = type(v)
    if isinstance(v, float):  # float subclasses too (numpy.float64): json.dumps writes them as floats
        return v if math.isfinite(v) else None
    if t is dict:
        return {k: sanitize(x) for k, x in v.items()}
    if t is list or t is tuple:
        return [sanitize(x) for x in v]
    return v


# ------------------------------------------------------------------ TypeScript

def _ts_doc(text: str, indent: str) -> list[str]:
    return [f"{indent}/** {text} */"] if text else []


def render_ts(contracts: list, header: str) -> str:
    """TypeScript declarations for every contract: one interface per Obj (in order of first use), a tag union and a
    tag → response map. Type-only output: nothing of it reaches the JS bundle."""
    order: list[Obj] = []
    seen: dict[str, Obj] = {}

    def emit(o: Obj):
        if o.name in seen:
            if seen[o.name] is not o and seen[o.name].fields.keys() != o.fields.keys():
                raise ValueError(f"two different declarations named {o.name}")
            return
        seen[o.name] = o
        for f in o.fields.values():
            f.type.ts(emit)
        order.append(o)

    for c in contracts:
        c.body.ts(emit)
    lines = [header, ""]
    for o in order:
        lines += _ts_doc(o.doc, "")
        lines.append(f"export interface {o.name} {{")
        for k, f in o.fields.items():
            lines += _ts_doc(f.doc, "  ")
            key = k if re.match(r"[A-Za-z_$][A-Za-z0-9_$]*\Z", k) else f'"{k}"'
            lines.append(f"  {key}{'' if f.required and not f.ts_optional else '?'}: {f.type.ts(emit)};")
        if o.open:
            lines.append("  [key: string]: unknown;")
        lines += ["}", ""]
    lines.append("/** Every contract tag the worker can answer with. */")
    lines.append("export type ContractTag = " + " | ".join(f'"{c.tag}"' for c in contracts) + ";")
    lines.append("")
    lines.append("/** Response type of each contract tag. */")
    lines.append("export interface ContractTypes {")
    for c in contracts:
        lines.append(f'  "{c.tag}": {c.body.name};')
    lines += ["}", ""]
    lines.append("/** Route pattern(s) of each contract tag (worker regexes, for reference). */")
    lines.append("export interface ContractRoutes {")
    for c in contracts:
        pats = " | ".join('"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"' for p in c.routes)
        lines.append(f'  "{c.tag}": {pats or "never"};')  # never: an in-process contract (ASK run_sql), no route
    lines += ["}", ""]
    return "\n".join(lines)
