"""AI panels (AF-3, docs/ai-panels.md): screens ASK assembles from a declarative spec, saved and refreshed without AI.

The model never writes markup or code: it writes a spec (title, optional security, 1–12 blocks of type kpi, chart,
table, text or function), each data block bound to a GET route of this worker or a read-only SQL query. This module

  * validates the spec (clean_spec: structure only, every problem named);
  * resolves it (resolve): each distinct binding runs once, in parallel (capped like ASK's tool pool), through
    ai.api_get / ai.run_sql — the exposure policy, the portfolio opt-in from ASK settings and the side-effect refusal
    apply on every resolve, refreshes of saved panels included — then each block's rows are found by a path and
    checked with ai.clean_chart / ai.clean_table rules. A block that fails carries {error, reason} and the rest of
    the panel still resolves;
  * stores what the user saves (ai_panel, previous specs in ai_panel_version; class never for the assistant) and
    serves the routes the AIP function and ASK's canvas use (versions and restore included: a restore is a new
    version, history is never lost).

PBB-11 / PBB-12: kpi, chart and table blocks carry the contract's data-quality facts (`quality`); analytical text
blocks dated with generated_at / based_on_asof say when the data is newer than the text (narrative_stale); a refresh
never costs a model call (panel.refresh_cost_usd 0.0, redoing the analysis is a separate ASK turn); migrate_spec
upgrades legacy specs and refuses newer ones; a saved panel's block whose route was removed is "contract_removed".

`build_panel` (ASK's output tool, ai.py) calls build(): a spec that does not validate or resolve goes back to the model
with what was found at each path, so it can correct it. Nothing is saved by the model.
"""

import json
import math
import re
import threading
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import ai, ai_exposure, store
from .net import SourceError, now_iso

SPEC_VERSION = 1
MAX_BLOCKS = 12
MAX_BINDINGS = 8          # distinct data sources per panel
MAX_PANELS = 200          # saved panels
MAX_VERSIONS = 20         # previous specs kept per panel
MAX_SPEC_CHARS = 16_000   # a cleaned spec's JSON (it also goes into an ASK question's context when attached)
MAX_SQL = 2_000
MAX_SQL_ROWS = 2_000      # a chart's limit (ai.MAX_CHART_ROWS)
DEFAULT_SQL_ROWS = 300
POOL = 4                  # parallel bindings, as ASK's tool pool
TYPES = ("kpi", "chart", "table", "text", "function")
DEFAULT_W = {"kpi": 3, "chart": 6, "table": 6, "text": 12, "function": 6}
HEIGHTS = ("s", "m", "l")
KPI_FORMATS = ("number", "percent", "text", "date")
REASONS = ("personal", "refused", "not_found", "shape", "failed", "contract_removed", "incompatible_version")
SEC = "{SEC}"
_ISO_WHEN = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEC_SQL = re.compile(r"[:@$]sec\b", re.I)

_ID = re.compile(r"^[0-9a-f]{16}$")
_BLOCK_ID = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_TICKER = re.compile(r"^[A-Z0-9^][A-Z0-9.:^=_\-]{0,23}$")
_INT = re.compile(r"^-?\d{1,9}$")
_NOT_EMBEDDABLE = {"AIP"}   # a panel inside a panel

_lock = threading.Lock()
_ready = False


class ShapeError(ValueError):
    """A path or key that does not fit the data (reason "shape"); the message names what is there."""


class IncompatibleSpecError(ValueError):
    """A saved spec written by a newer version of the app (v > SPEC_VERSION): never guessed at, never resolved."""
    code = "incompatible_version"


def migrate_spec(raw_spec) -> tuple[dict, list[str]]:
    """(spec, notes) for a stored spec before it is cleaned and resolved. v == 1 comes back as is, no notes; a legacy
    spec without `v` (it has `blocks`) is migrated additively to v1 with a note; v above SPEC_VERSION raises
    IncompatibleSpecError (code "incompatible_version"), any other `v` or shape a plain ValueError."""
    if isinstance(raw_spec, str):
        try:
            raw_spec = json.loads(raw_spec)
        except ValueError:
            raise ValueError("spec não é JSON válido / spec is not valid JSON") from None
    if not isinstance(raw_spec, dict):
        raise ValueError("spec deve ser um objeto {v, title, blocks} / spec must be an object {v, title, blocks}")
    if "v" not in raw_spec:
        if not isinstance(raw_spec.get("blocks"), list):
            raise ValueError("spec sem v e sem blocks: não dá para migrar / spec without v and without blocks: cannot migrate")
        return {**raw_spec, "v": SPEC_VERSION}, [
            f"spec sem versão (anterior à v1): migrada para v{SPEC_VERSION} / spec without a version (pre-v1): migrated to v{SPEC_VERSION}"]
    v = raw_spec["v"]
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValueError(f"v inválido ({ai._text(v, 20)}) / invalid v ({ai._text(v, 20)})")
    if v > SPEC_VERSION:
        raise IncompatibleSpecError(f"versão de especificação incompatível (v{v} > v{SPEC_VERSION}) / "
                                    f"incompatible spec version (v{v} > v{SPEC_VERSION})")
    return raw_spec, []


# ------------------------------------------------------------------ storage

def _db():
    global _ready
    conn = store.db()
    if not _ready:
        with _lock:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS ai_panel (
              id TEXT PRIMARY KEY, title TEXT NOT NULL, spec TEXT NOT NULL, version INTEGER NOT NULL,
              created TEXT NOT NULL, updated TEXT NOT NULL, conv_id TEXT);
            CREATE TABLE IF NOT EXISTS ai_panel_version (
              panel_id TEXT NOT NULL, version INTEGER NOT NULL, spec TEXT NOT NULL, saved TEXT NOT NULL,
              PRIMARY KEY (panel_id, version));
            """)
            conn.commit()
            _ready = True
    return conn


# ------------------------------------------------------------------ spec validation

def _clip_json(x) -> int:
    return len(json.dumps(x, ensure_ascii=False, separators=(",", ":")))


def clean_security(v) -> str | None:
    """A ticker for {SEC} / :sec (upper case), None when empty; ValueError when it is not ticker-like."""
    if v in (None, ""):
        return None
    s = str(v).strip().upper()
    if not _TICKER.match(s):
        raise ValueError(f"security '{ai._text(s, 30)}' não parece um ticker / security '{ai._text(s, 30)}' does not look like a ticker")
    return s


def _str(v, n: int, what: str, problems: list, required: bool = False) -> str:
    """Plain text ≤ n characters; over-long or non-text values are problems (reported to the model)."""
    if v is None or v == "":
        if required:
            problems.append(f"{what} é obrigatório / {what} is required")
        return ""
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        problems.append(f"{what} deve ser texto / {what} must be text")
        return ""
    s = ai._CTRL.sub("", str(v)).strip()
    if len(s) > n:
        problems.append(f"{what} longo demais ({len(s)} > {n} caracteres) / {what} too long ({len(s)} > {n} characters)")
        return s[:n]
    if required and not s:
        problems.append(f"{what} é obrigatório / {what} is required")
    return s


def _path(v, what: str, problems: list, required: bool = False) -> str:
    """A path: dotted keys and integer indexes ('bars', 'items.-1', 'data.0.points'); '' = the whole value."""
    if v is None or v == "":
        if required:
            problems.append(f"{what} é obrigatório (chave ou caminho na linha) / {what} is required (key or path in the row)")
        return ""
    if not isinstance(v, str):
        problems.append(f"{what} deve ser um texto (caminho com pontos) / {what} must be a text (dotted path)")
        return ""
    s = v.strip()
    if len(s) > 120 or ai._CTRL.search(s) or any(not seg for seg in s.split(".")):
        problems.append(f"{what}: caminho inválido '{ai._text(s, 60)}' (chaves e índices separados por '.') / {what}: invalid path '{ai._text(s, 60)}' (keys and indexes separated by '.')")
        return ""
    return s


def _key(v, what: str, problems: list) -> str:
    if not isinstance(v, str) or not v.strip():
        problems.append(f"{what} deve ser um texto não vazio (chave da linha) / {what} must be a non-empty text (row key)")
        return ""
    k = ai._CTRL.sub("", v).strip()
    if len(k) > 40:
        problems.append(f"{what} longo demais (máx. 40 caracteres) / {what} too long (max. 40 characters)")
    return k[:40]


def _int(v, lo: int, hi: int, what: str, problems: list):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        problems.append(f"{what} deve ser um inteiro de {lo} a {hi} / {what} must be an integer from {lo} to {hi}")
        return None
    return v


def _check_command(cmd: str, names) -> str:
    """A function block's command: ai.clean_command with {SEC} standing in for a ticker; AIP is refused."""
    norm = re.sub(r"\s+", " ", cmd).strip().upper()  # "{sec}" → "{SEC}"
    c = ai.clean_command(norm.replace(SEC, "PETR4"), names)
    if any(t in _NOT_EMBEDDABLE for t in c.split(" ")[:3]):
        raise ValueError("um painel não embute outro painel (AIP) / a panel does not embed another panel (AIP)")
    return norm


def _clean_source(src, where: str, problems: list) -> dict | None:
    if not isinstance(src, dict):
        problems.append(f"{where}: source deve ser {{route, rows}} ou {{sql, limit}} / {where}: source must be {{route, rows}} or {{sql, limit}}")
        return None
    has_route, has_sql = src.get("route") not in (None, ""), src.get("sql") not in (None, "")
    if has_route == has_sql:
        problems.append(f"{where}: source precisa de exatamente um de route ou sql / {where}: source needs exactly one of route or sql")
        return None
    if has_route:
        r = src.get("route")
        if not isinstance(r, str) or not r.strip().startswith("/api/") or len(r) > 300 or ai._CTRL.search(r) \
                or " " in r.strip():
            problems.append(f"{where}: route deve ser um caminho GET '/api/…' (≤ 300 caracteres, sem espaços) / {where}: route must be a GET path '/api/…' (≤ 300 characters, no spaces)")
            return None
        r = r.strip()
        try:
            ai_exposure.normalize(r.replace(SEC, "PETR4"))
        except ValueError as e:
            problems.append(f"{where}: route inválida ({e}) / {where}: invalid route ({e})")
            return None
        out = {"route": r, "rows": _path(src.get("rows"), f"{where}: rows", problems)}
        extra = sorted(set(src) - {"route", "rows"})
    else:
        q = src.get("sql")
        if not isinstance(q, str) or not q.strip():
            problems.append(f"{where}: sql deve ser um texto SELECT / {where}: sql must be a SELECT text")
            return None
        q = q.strip()
        if len(q) > MAX_SQL:
            problems.append(f"{where}: sql longo demais (máx. {MAX_SQL} caracteres) / {where}: sql too long (max. {MAX_SQL} characters)")
            return None
        lim = _int(src.get("limit"), 1, MAX_SQL_ROWS, f"{where}: limit", problems)
        out = {"sql": q, "limit": lim or DEFAULT_SQL_ROWS}
        extra = sorted(set(src) - {"sql", "limit"})
    if extra:
        problems.append(f"{where}: campos desconhecidos em source: {', '.join(map(str, extra[:5]))} / {where}: unknown fields in source: {', '.join(map(str, extra[:5]))}")
    return out


def _binding_key(src: dict) -> str:
    return json.dumps({"route": src["route"]} if "route" in src else {"sql": src["sql"], "limit": src["limit"]},
                      sort_keys=True, ensure_ascii=False)


def clean_spec(spec, names: set[str] | None = None) -> dict:
    """The spec validated and normalised (defaults filled: w, h, kpi format, sql limit), or ValueError naming every
    problem found. Structure only: whether the data fits the paths is resolve()'s job. `names`: the conversation's
    function names (build_panel), so a function block must name a known function."""
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            raise ValueError("spec não é JSON válido / spec is not valid JSON") from None
    if not isinstance(spec, dict):
        raise ValueError("spec deve ser um objeto {v, title, blocks} / spec must be an object {v, title, blocks}")
    p: list[str] = []
    v = spec.get("v", SPEC_VERSION)
    if v != SPEC_VERSION:
        p.append(f"v deve ser {SPEC_VERSION} / v must be {SPEC_VERSION}")
    out: dict = {"v": SPEC_VERSION, "title": _str(spec.get("title"), 80, "title", p, required=True)}
    desc = _str(spec.get("description"), 240, "description", p)
    if desc:
        out["description"] = desc
    try:
        sec = clean_security(spec.get("security"))
    except ValueError as e:
        p.append(str(e))
        sec = None
    if sec:
        out["security"] = sec
    unknown = sorted(set(spec) - {"v", "title", "description", "security", "blocks"})
    if unknown:
        p.append(f"campos desconhecidos: {', '.join(map(str, unknown[:6]))} / unknown fields: {', '.join(map(str, unknown[:6]))}")
    blocks_in = spec.get("blocks")
    if not isinstance(blocks_in, list) or not blocks_in:
        p.append(f"blocks deve ser uma lista de 1 a {MAX_BLOCKS} blocos / blocks must be a list of 1 to {MAX_BLOCKS} blocks")
        blocks_in = []
    elif len(blocks_in) > MAX_BLOCKS:
        p.append(f"no máximo {MAX_BLOCKS} blocos (recebi {len(blocks_in)}) / at most {MAX_BLOCKS} blocks (received {len(blocks_in)})")
        blocks_in = blocks_in[:MAX_BLOCKS]
    blocks, ids, bindings = [], set(), set()
    for i, b in enumerate(blocks_in):
        where = f"bloco {i + 1}"
        if not isinstance(b, dict):
            p.append(f"{where}: deve ser um objeto / {where}: must be an object")
            continue
        bid = b.get("id")
        if not isinstance(bid, str) or not _BLOCK_ID.match(bid):
            p.append(f"{where}: id deve casar [a-z][a-z0-9_]{{0,23}} / {where}: id must match [a-z][a-z0-9_]{{0,23}}")
            bid = f"b{i + 1}"
        elif bid in ids:
            p.append(f"{where}: id '{bid}' repetido / {where}: id '{bid}' repeated")
        else:
            where = f"bloco '{bid}'"
        ids.add(bid)
        typ = b.get("type")
        if typ not in TYPES:
            p.append(f"{where}: type deve ser um de {', '.join(TYPES)} / {where}: type must be one of {', '.join(TYPES)}")
            continue
        blk: dict = {"id": bid, "type": typ}
        title = _str(b.get("title"), 80, f"{where}: title", p)
        if title:
            blk["title"] = title
        w = _int(b.get("w"), 2, 12, f"{where}: w", p)
        blk["w"] = w or DEFAULT_W[typ]
        if typ not in ("kpi", "text"):
            h = b.get("h") or "m"
            if h not in HEIGHTS:
                p.append(f"{where}: h deve ser s, m ou l / {where}: h must be s, m or l")
                h = "m"
            blk["h"] = h
        common = {"id", "type", "title", "w", "h"}
        if typ in ("kpi", "chart", "table"):
            src = _clean_source(b.get("source"), where, p)
            if src:
                blk["source"] = src
                bindings.add(_binding_key(src))
        if typ == "kpi":
            blk["label"] = _str(b.get("label"), 40, f"{where}: label", p)
            blk["value"] = _path(b.get("value"), f"{where}: value", p, required=True)
            fmt = b.get("format") or {}
            if not isinstance(fmt, dict):
                p.append(f"{where}: format deve ser um objeto {{type, decimals, unit}} / {where}: format must be an object {{type, decimals, unit}}")
                fmt = {}
            ftype = fmt.get("type") or "number"
            if ftype not in KPI_FORMATS:
                p.append(f"{where}: format.type deve ser um de {', '.join(KPI_FORMATS)} / {where}: format.type must be one of {', '.join(KPI_FORMATS)}")
                ftype = "number"
            f2 = {"type": ftype}
            dec = _int(fmt.get("decimals"), 0, 8, f"{where}: format.decimals", p)
            if dec is not None:
                f2["decimals"] = dec
            unit = _str(fmt.get("unit"), 12, f"{where}: format.unit", p)
            if unit:
                f2["unit"] = unit
            scale = _scale(fmt.get("scale"), f"{where}: format.scale", p)
            if scale is not None:
                f2["scale"] = scale
            blk["format"] = f2
            if b.get("delta") not in (None, ""):
                blk["delta"] = _path(b.get("delta"), f"{where}: delta", p)
            extra = set(b) - common - {"source", "label", "value", "format", "delta"}
        elif typ == "chart":
            ct = b.get("chart_type")
            if ct not in ai.CHART_TYPES:
                p.append(f"{where}: chart_type deve ser um de {', '.join(ai.CHART_TYPES)} / {where}: chart_type must be one of {', '.join(ai.CHART_TYPES)}")
            blk["chart_type"] = ct if ct in ai.CHART_TYPES else "line"
            blk["x"] = _key(b.get("x"), f"{where}: x", p)
            ys = b.get("y")
            if isinstance(ys, str):
                ys = [ys]
            if not isinstance(ys, list) or not ys or len(ys) > ai.MAX_SERIES:
                p.append(f"{where}: y deve ser uma lista de 1 a {ai.MAX_SERIES} chaves / {where}: y must be a list of 1 to {ai.MAX_SERIES} keys")
                ys = []
            y_keys: list[str] = []
            for y in ys:
                k = _key(y, f"{where}: y", p)
                if k and k == blk["x"]:
                    p.append(f"{where}: x não pode estar também em y / {where}: x cannot also be in y")
                elif k and k not in y_keys:
                    y_keys.append(k)
            blk["y"] = y_keys
            units = _str(b.get("units"), 24, f"{where}: units", p)
            if units:
                blk["units"] = units
            tail = _int(b.get("tail"), 1, ai.MAX_CHART_ROWS, f"{where}: tail", p)
            if tail:
                blk["tail"] = tail
            scale = _scale(b.get("scale"), f"{where}: scale", p)
            if scale is not None:
                blk["scale"] = scale
            extra = set(b) - common - {"source", "chart_type", "x", "y", "units", "tail", "scale"}
        elif typ == "table":
            cols_in = b.get("columns")
            if not isinstance(cols_in, list) or not cols_in or len(cols_in) > ai.MAX_COLUMNS:
                p.append(f"{where}: columns deve ser uma lista de 1 a {ai.MAX_COLUMNS} colunas / {where}: columns must be a list of 1 to {ai.MAX_COLUMNS} columns")
                cols_in = []
            cols: list[dict] = []
            for c in cols_in:
                if not isinstance(c, dict):
                    p.append(f"{where}: cada coluna deve ser um objeto {{key, label, type}} / {where}: each column must be an object {{key, label, type}}")
                    continue
                key = _key(c.get("key"), f"{where}: columns.key", p)
                if key and any(x["key"] == key for x in cols):
                    p.append(f"{where}: coluna repetida '{key}' / {where}: repeated column '{key}'")
                    continue
                ctype = c.get("type") or "text"
                if ctype not in ai.COLUMN_TYPES:
                    p.append(f"{where}: coluna {key}: type deve ser um de {', '.join(ai.COLUMN_TYPES)} / {where}: column {key}: type must be one of {', '.join(ai.COLUMN_TYPES)}")
                    ctype = "text"
                col = {"key": key, "label": _str(c.get("label"), 40, f"{where}: coluna {key}: label", p) or key,
                       "type": ctype}
                dec = _int(c.get("decimals"), 0, 8, f"{where}: coluna {key}: decimals", p)
                if dec is not None and ctype in ("number", "percent"):
                    col["decimals"] = dec
                unit = _str(c.get("unit"), 12, f"{where}: coluna {key}: unit", p)
                if unit:
                    col["unit"] = unit
                scale = _scale(c.get("scale"), f"{where}: coluna {key}: scale", p)
                if scale is not None and ctype in ("number", "percent"):
                    col["scale"] = scale
                cols.append(col)
            blk["columns"] = cols
            sort = b.get("sort")
            if sort not in (None, {}):
                if not isinstance(sort, dict):
                    p.append(f"{where}: sort deve ser {{key, dir}} / {where}: sort must be {{key, dir}}")
                else:
                    sk = _key(sort.get("key"), f"{where}: sort.key", p)
                    sd = sort.get("dir") or "desc"
                    if sd not in ("asc", "desc"):
                        p.append(f"{where}: sort.dir deve ser asc ou desc / {where}: sort.dir must be asc or desc")
                        sd = "desc"
                    if sk:
                        blk["sort"] = {"key": sk, "dir": sd}
            lim = _int(b.get("limit"), 1, ai.MAX_TABLE_ROWS, f"{where}: limit", p)
            if lim:
                blk["limit"] = lim
            extra = set(b) - common - {"source", "columns", "sort", "limit"}
        elif typ == "text":
            md = b.get("markdown")
            if not isinstance(md, str) or not md.strip():
                p.append(f"{where}: markdown deve ser um texto não vazio / {where}: markdown must be a non-empty text")
                md = ""
            md = ai._CTRL.sub("", md.replace("\r\n", "\n")).strip()
            if len(md) > 2000:
                p.append(f"{where}: markdown longo demais ({len(md)} > 2000 caracteres) / {where}: markdown too long ({len(md)} > 2000 characters)")
            blk["markdown"] = md[:2000]
            for key, n in (("generated_at", 40), ("based_on_asof", 20)):  # dated analytical text (staleness at resolve)
                val = _str(b.get(key), n, f"{where}: {key}", p)
                if val and not _ISO_WHEN.match(val):
                    p.append(f"{where}: {key} deve ser uma data ISO (AAAA-MM-DD ou AAAA-MM-DDTHH:MM:SSZ) / "
                             f"{where}: {key} must be an ISO date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ)")
                elif val:
                    blk[key] = val
            extra = set(b) - common - {"markdown", "generated_at", "based_on_asof"}
        else:  # function
            cmd = b.get("command")
            try:
                blk["command"] = _check_command(str(cmd or ""), names)
            except ValueError as e:
                p.append(f"{where}: command: {e}")
                blk["command"] = ""
            extra = set(b) - common - {"command"}
        if extra:
            p.append(f"{where}: campos desconhecidos para {typ}: {', '.join(sorted(map(str, extra))[:5])} / {where}: unknown fields for {typ}: {', '.join(sorted(map(str, extra))[:5])}")
        blocks.append(blk)
    if len(bindings) > MAX_BINDINGS:
        p.append(f"no máximo {MAX_BINDINGS} fontes de dados distintas por painel (há {len(bindings)}); "
                 f"reuse a mesma route em vários blocos / at most {MAX_BINDINGS} distinct data sources per panel ({len(bindings)} found); reuse the same route in several blocks")
    out["blocks"] = blocks
    if not p and _clip_json(out) > MAX_SPEC_CHARS:
        p.append(f"spec grande demais (máx. {MAX_SPEC_CHARS} caracteres em JSON) / spec too large (max. {MAX_SPEC_CHARS} characters of JSON)")
    if p:
        raise ValueError(_join_pairs(dict.fromkeys(p), "; "))
    return out


# ------------------------------------------------------------------ paths and rows

def _kind(v) -> str:
    if isinstance(v, dict):
        return f"objeto{{{len(v)}}}"
    if isinstance(v, list):
        inner = _kind(v[0]).split("{")[0].split("[")[0] if v else ""
        return f"lista[{len(v)}{' ' + inner if inner else ''}]"
    if isinstance(v, bool):
        return "booleano"
    if isinstance(v, (int, float)):
        return "número"
    if isinstance(v, str):
        return "texto"
    return "null" if v is None else type(v).__name__


def describe(v, n: int = 400) -> str:
    """What is at a place in the answer, for the model: an object's keys with their kinds, a list's size and its
    first item, or the type found. Clipped to n characters."""
    if isinstance(v, dict):
        keys = list(v)
        s = "chaves: " + ", ".join(f"{k} ({_kind(v[k])})" for k in keys[:25]) + (f" +{len(keys) - 25}" if len(keys) > 25 else "")
    elif isinstance(v, list):
        s = f"lista de {len(v)} itens" + (f"; o primeiro: {describe(v[0], n // 2)}" if v else "")
    else:
        s = f"um valor {_kind(v)}"
    return s if len(s) <= n else s[:n - 1] + "…"


def extract(obj, path: str, what: str = "rows"):
    """The value at a dotted path: keys of objects, integer indexes of lists (negative from the end); '' = obj.
    ShapeError naming what exists where the path stops fitting."""
    cur, trail = obj, []
    for seg in path.split(".") if path else []:
        here = ".".join(trail) or "a raiz da resposta"
        if isinstance(cur, dict):
            if seg not in cur:
                raise ShapeError(f"{what} '{path}': não há '{seg}' em {here}; {describe(cur)} / {what} '{path}': there is no '{seg}' in {here}; {describe(cur)}")
            cur = cur[seg]
        elif isinstance(cur, list):
            if not _INT.match(seg):
                raise ShapeError(f"{what} '{path}': em {here} há uma lista de {len(cur)} itens; use um índice "
                                 f"(0, -1…), não '{seg}' / {what} '{path}': at {here} there is a list of {len(cur)} items; use an index (0, -1…), not '{seg}'")
            i = int(seg)
            if not -len(cur) <= i < len(cur):
                raise ShapeError(f"{what} '{path}': índice {i} fora da lista de {len(cur)} itens em {here} / {what} '{path}': index {i} out of the list of {len(cur)} items at {here}")
            cur = cur[i]
        else:
            raise ShapeError(f"{what} '{path}': em {here} há {_kind(cur)}, não um objeto ou lista / {what} '{path}': at {here} there is {_kind(cur)}, not an object or list")
        trail.append(seg)
    return cur


def _scalar(v) -> bool:
    return not isinstance(v, (dict, list))


def to_rows(value, path: str) -> list[dict]:
    """Rows for a chart or table: a list of objects as is, or an object of lists zipped column-wise (the lists of
    plain values that share the longest length; other keys are left out). ShapeError otherwise."""
    at = f"rows '{path}'" if path else "a resposta inteira (rows vazio)"
    if isinstance(value, list):
        if not value:
            raise ShapeError(f"{at}: lista vazia (sem linhas) / {at}: empty list (no rows)")
        objs = [r for r in value if isinstance(r, dict)]
        if not objs:
            raise ShapeError(f"{at}: lista de {len(value)} itens que não são objetos ({describe(value)}); "
                             f"aponte para uma lista de objetos ou um objeto de listas / {at}: list of {len(value)} items that are not objects ({describe(value)}); point to a list of objects or an object of lists")
        return objs
    if isinstance(value, dict):
        cols = {k: v for k, v in value.items() if isinstance(v, list) and v and all(_scalar(x) for x in v[:50])}
        if cols:
            n = max(len(v) for v in cols.values())
            keys = [k for k, v in cols.items() if len(v) == n]
            return [{k: value[k][i] for k in keys} for i in range(n)]
        lists = [f"{k} ({_kind(v)})" for k, v in value.items() if isinstance(v, list)]
        more = f". Listas aqui: {', '.join(lists[:6])}" if lists else ""
        more_en = f". Lists here: {', '.join(lists[:6])}" if lists else ""
        raise ShapeError(f"{at}: é um objeto, não uma lista de linhas; {describe(value)}{more}"
                         f" / {at}: is an object, not a list of rows; {describe(value)}{more_en}")
    raise ShapeError(f"{at}: {describe(value)}, não uma lista de linhas / {at}: {describe(value)}, not a list of rows")


def _scale(v, where: str, p: list[str]) -> float | None:
    """An optional multiplier applied to a block's numbers before they are shown (0.0839 with scale 100 → 8.39 for a
    percent). None when absent or 1; a problem is appended to p when it is not a finite non-zero number."""
    if v is None or (v == 1 and not isinstance(v, bool)):
        return None
    n = _num(v)
    if n is None or n == 0 or not 1e-12 <= abs(n) <= 1e12:
        p.append(f"{where} deve ser um número finito diferente de zero (multiplicador, ex.: 100 para fração → %) / {where} must be a finite non-zero number (multiplier, e.g. 100 for fraction → %)")
        return None
    return n


def _scaled(v, scale):
    return v * scale if scale and v is not None else v


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        return v if math.isfinite(float(v)) else None
    except OverflowError:
        return None


def _missing_key(rows: list[dict], key: str, what: str) -> str:
    ks = ', '.join(list(rows[0])[:25])
    return (f"{what} '{key}' não existe nas linhas; chaves da primeira linha: {ks} / "
            f"{what} '{key}' does not exist in the rows; first row keys: {ks}")


# ------------------------------------------------------------------ resolve

def _apply_sec(text: str, sec: str | None, quote: bool = False) -> str:
    if SEC not in text:
        return text
    if not sec:
        raise LookupError("este painel usa {SEC} e precisa de um ativo (security) / this panel uses {SEC} and needs a security")
    return text.replace(SEC, urllib.parse.quote(sec, safe=":^=._-") if quote else sec)


def _err(msg: str, reason: str) -> dict:
    from .manifest import redact  # an OSError may name a local path: never to the model or the UI
    return {"error": redact(str(msg))[:600], "reason": reason}


def _quality(out, md: dict | None = None) -> dict | None:
    """The data-quality facts of a contracted answer (its `metadata` and `contract` tag, C08) in the shape blocks carry:
    {stale, stale_reason, partial, partial_reason, missing_values, currency, unit, asof, contract}; None when the
    answer states none (an uncontracted route)."""
    if md is None:
        md = out.get("metadata") if isinstance(out, dict) and isinstance(out.get("metadata"), dict) else None
    if not md:
        return None

    def txt(k: str, n: int = 200):
        v = md.get(k)
        return ai._text(v, n) or None if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None

    mv = md.get("missing_values")
    tag = out.get("contract") if isinstance(out, dict) else None
    return {"stale": bool(md.get("stale")), "stale_reason": txt("stale_reason"),
            "partial": bool(md.get("partial")), "partial_reason": txt("partial_reason"),
            "missing_values": mv if isinstance(mv, int) and not isinstance(mv, bool) else None,
            "currency": txt("currency", 12), "unit": txt("unit", 40), "asof": txt("asof", 40),
            "contract": ai._text(tag, 60) or None if isinstance(tag, str) else None}


def _route_exists(path: str) -> bool:
    """Does any registered GET route (any letter case: that one is a permission matter) match the path?"""
    from . import app
    try:
        norm, _q = ai_exposure.normalize(path)
    except ValueError:
        return True  # an invalid path is the validator's business, not a removed contract
    return ai_exposure.resolve(norm, app.ROUTES_GET) is not None or \
        ai_exposure.resolve_any_case(norm, app.ROUTES_GET) is not None


def _removed(route: str) -> dict:
    shown = route.split("?", 1)[0][:80]
    return {"ok": False, **_err(f"a fonte '{shown}' não existe mais neste app / the source '{shown}' no longer exists in this app",
                                "contract_removed"),
            "repair_hint": {"pt": "Esta fonte de dados foi removida ou renomeada. Edite o bloco para apontar para outra fonte "
                                  "ou use 'Refazer análise com IA'; os demais blocos continuam funcionando.",
                            "en": "This data source was removed or renamed. Edit the block to point to another source "
                                  "or use 'Redo AI analysis'; the other blocks keep working."}}


def _run_binding(src: dict, sec: str | None, allow_portfolio: bool, saved: bool = False) -> dict:
    """{ok, data, src, asof, personal, quality} or {ok: False, error, reason} for one binding, through the same gate as
    ASK. `saved`: the panel is a saved one, so a route that no longer exists is reason "contract_removed" (with a
    repair_hint) rather than the plain "not_found" of a draft being written."""
    try:
        if "route" in src:
            path = _apply_sec(src["route"], sec, quote=True)
            if saved and not _route_exists(path):
                return _removed(path)
            try:
                out = ai.api_get(path, allow_portfolio, contract=True)
            except PermissionError as e:
                personal = not allow_portfolio and ai.route_allowed(path, {}, True) is None
                return {"ok": False, **_err(str(e) if not personal else
                                            "precisa da permissão de acesso à carteira (ASK → Ajustes)",
                                            "personal" if personal else "refused")}
            spec = ai.open_spec(path)
            label, asof = ai.provenance(out)
            s = {"route": spec["route"], "command": spec["command"], "personal": spec["personal"], "label": label} \
                if spec else None
            quality = _quality(out)
            if quality and quality["asof"]:
                asof = quality["asof"]  # the contract's declared as-of wins
            return {"ok": True, "data": out, "src": s, "asof": asof, "personal": bool(spec and spec["personal"]),
                    "quality": quality}
        if _SEC_SQL.search(src["sql"]) and not sec:
            raise LookupError("esta consulta usa :sec e o painel não tem um ativo (security) / this query uses :sec and the panel has no security")
        try:
            out = ai.run_sql(src["sql"], src["limit"], allow_portfolio, params={"sec": sec}, max_rows=MAX_SQL_ROWS)
        except PermissionError as e:
            personal = not allow_portfolio and "dados pessoais" in str(e)
            return {"ok": False, **_err("precisa da permissão de acesso à carteira (ASK → Ajustes): " + str(e)
                                        if personal else str(e), "personal" if personal else "refused")}
        cols = out.get("columns") or []
        rows = [dict(zip(cols, r)) for r in out.get("rows") or []]
        personal = any(ai_exposure.table_class(t) == ai_exposure.PERSONAL for t in out.get("tables") or [])
        md = out.get("metadata") if isinstance(out.get("metadata"), dict) else {}
        return {"ok": True, "data": rows, "asof": md.get("asof"), "personal": personal, "quality": _quality(out, md),
                "src": {"route": None, "command": None, "personal": personal, "label": "cache local (QL)"}}
    except LookupError as e:
        return {"ok": False, **_err(e, "not_found")}
    except (ValueError, SourceError) as e:
        return {"ok": False, **_err(e, "failed")}
    except Exception as e:  # noqa: BLE001 — one failing source must not take the panel down
        return {"ok": False, **_err(f"{type(e).__name__}: {e}", "failed")}


def _kpi(blk: dict, res: dict) -> dict:
    src = blk["source"]
    row = extract(res["data"], src.get("rows") or "", "rows")
    if isinstance(row, list):
        if not row:
            raise ShapeError(f"rows '{src.get('rows') or ''}': lista vazia / rows '{src.get('rows') or ''}': empty list")
        row = row[-1]
    value = extract(row, blk["value"], "value")
    if isinstance(value, (dict, list)):
        raise ShapeError(f"value '{blk['value']}': {describe(value)}; aponte para um número ou texto / value '{blk['value']}': {describe(value)}; point to a number or text")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        value = ai._text(value, 80) if value is not None else None
    else:
        value = _scaled(_num(value), blk["format"].get("scale"))
    delta = None
    if blk.get("delta"):
        delta = _scaled(_num(extract(row, blk["delta"], "delta")), blk["format"].get("scale"))
    out = {"value": value, "delta": delta, "asof": ai._text(res.get("asof"), 40) or None, "source": res.get("src")}
    return _with_quality(out, res)


def _with_quality(out: dict, res: dict) -> dict:
    """The binding's contract facts on a resolved kpi / chart / table (none when its route states none), and the
    block-level as-of when the binding has one."""
    if res.get("quality"):
        out["quality"] = dict(res["quality"])
    if "asof" not in out and res.get("asof"):
        out["asof"] = ai._text(res["asof"], 40) or None
    return out


def _chart(blk: dict, res: dict, sec: str | None) -> dict:
    src = blk["source"]
    rows = to_rows(extract(res["data"], src.get("rows") or "", "rows") if "route" in src else res["data"],
                   src.get("rows") or "")
    x = blk["x"]
    if not any(x in r for r in rows):
        raise ShapeError(_missing_key(rows, x, "x"))
    for y in blk["y"]:
        if not any(y in r for r in rows):
            raise ShapeError(_missing_key(rows, y, "y"))
    data = [{x: r[x], **{y: _scaled(_num(r.get(y)), blk.get("scale")) for y in blk["y"]}} for r in rows if r.get(x) is not None]
    data = data[-(blk.get("tail") or ai.MAX_CHART_ROWS):]
    try:
        out = ai.clean_chart({"type": blk["chart_type"], "title": _apply_sec(blk.get("title") or "", sec),
                              "units": blk.get("units") or "", "x_key": x, "y_keys": blk["y"], "data": data})
    except ValueError as e:
        pt, _, en = str(e).partition(" / ")  # e is a "pt / en" pair (or plain text)
        ks = ', '.join(list(rows[0])[:25])
        raise ShapeError(f"{pt}; chaves da primeira linha: {ks} / {en or pt}; first row keys: {ks}") from None
    if res.get("src"):
        out["source"] = res["src"]
    return _with_quality(out, res)


def _sort_rows(rows: list[dict], key: str, desc: bool) -> list[dict]:
    have = [r for r in rows if r.get(key) is not None and not (isinstance(r.get(key), float) and math.isnan(r[key]))]
    none = [r for r in rows if r not in have]
    nums = [r for r in have if _num(r[key]) is not None]
    text = [r for r in have if _num(r[key]) is None]
    nums.sort(key=lambda r: r[key], reverse=desc)
    text.sort(key=lambda r: str(r[key]), reverse=desc)
    return nums + text + none


def _table(blk: dict, res: dict, sec: str | None) -> dict:
    src = blk["source"]
    rows = to_rows(extract(res["data"], src.get("rows") or "", "rows") if "route" in src else res["data"],
                   src.get("rows") or "")
    for c in blk["columns"]:
        if not any(c["key"] in r for r in rows):
            raise ShapeError(_missing_key(rows, c["key"], "coluna"))
    if blk.get("sort"):
        if not any(blk["sort"]["key"] in r for r in rows):
            raise ShapeError(_missing_key(rows, blk["sort"]["key"], "sort.key"))
        rows = _sort_rows(rows, blk["sort"]["key"], blk["sort"]["dir"] == "desc")
    rows = rows[:blk.get("limit") or ai.MAX_TABLE_ROWS]
    clean = []
    for r in rows:
        row = {}
        for c in blk["columns"]:
            v = r.get(c["key"])
            if c["type"] in ("number", "percent"):
                row[c["key"]] = _scaled(_num(v), c.get("scale"))
            elif isinstance(v, (dict, list)):
                row[c["key"]] = json.dumps(v, ensure_ascii=False, default=str)[:200]
            else:
                row[c["key"]] = v
        clean.append(row)
    try:
        out = ai.clean_table({"title": _apply_sec(blk.get("title") or "", sec),
                              "columns": [{k: v for k, v in c.items() if k != "scale"} for c in blk["columns"]], "rows": clean})
    except ValueError as e:
        raise ShapeError(str(e)) from None
    if res.get("src"):
        out["source"] = res["src"]
    return _with_quality(out, res)


def _block(blk: dict, results: dict, sec: str | None) -> dict:
    typ = blk["type"]
    try:
        if typ == "text":
            return {"markdown": blk["markdown"]}
        if typ == "function":
            if not blk.get("command"):
                return _err("comando inválido / invalid command", "shape")
            return {"command": ai.clean_command(_apply_sec(blk["command"], sec))}
        res = results.get(_binding_key(blk["source"]))
        if res is None or not res.get("ok"):
            return {k: res[k] for k in ("error", "reason", "repair_hint") if k in res} if res else _err("fonte não resolvida / source not resolved", "failed")
        if typ == "kpi":
            return _kpi(blk, res)
        return _chart(blk, res, sec) if typ == "chart" else _table(blk, res, sec)
    except ShapeError as e:
        return _err(e, "shape")
    except LookupError as e:
        return _err(e, "not_found")
    except ValueError as e:
        return _err(e, "shape")


def _date10(v) -> str | None:
    """YYYY-MM-DD of an ISO date or datetime text; None when it is not one (a quarter label, free text)."""
    s = str(v or "").strip()[:10]
    return s if _ISO_DATE.match(s) else None


def _narrative(blk: dict, newest: str | None) -> dict:
    """The dating of an analytical text block against the newest data as-of of the same resolve: stale when the data
    is newer than the date the text was based on (based_on_asof, else the day it was generated). The text is never
    presented as newly computed: a stale one carries the note that points to "Redo AI analysis"."""
    gen, based = blk.get("generated_at"), blk.get("based_on_asof")
    ref = _date10(based) or _date10(gen)
    stale = bool(newest and ref and newest > ref)
    out = {"generated_at": gen or None, "based_on_asof": based or None, "narrative_stale": stale}
    if stale:
        when = gen or based
        out["narrative_note"] = (
            f"Texto analítico gerado em {when}; dados atualizados posteriormente ({newest}) — use 'Refazer análise com IA' para atualizar / "
            f"Analytical text generated on {when}; data refreshed later ({newest}) — use 'Redo AI analysis' to update")
    return out


def resolve(spec, *, security=None, allow_portfolio: bool, panel: dict | None = None,
            names: set[str] | None = None) -> dict:
    """{panel: {id, version, saved, title, security, personal, resolved_at, data_asof, refresh_cost_usd,
    ai_redo_available}, spec, blocks: {id: BlockData}} — each distinct binding fetched once through ai.api_get /
    ai.run_sql (policy and opt-in checked now), in parallel. `security` overrides the spec's ({SEC}, :sec); `panel` =
    {id, version} of a saved panel (None for a draft). Refreshing never calls a model (refresh_cost_usd 0.0); a block
    whose route no longer exists in a saved panel is reason "contract_removed" and the others still resolve. Kpi,
    chart and table blocks carry `quality` (the contract's stale / partial / missing facts) when their route has a
    contract; text blocks dated with generated_at / based_on_asof carry narrative_stale."""
    spec = clean_spec(spec, names)
    sec = clean_security(security) or spec.get("security")
    panel = panel or {}
    saved = bool(panel.get("id"))
    srcs: dict[str, dict] = {}
    for b in spec["blocks"]:
        if b.get("source"):
            srcs.setdefault(_binding_key(b["source"]), b["source"])
    keys = list(srcs)
    with ThreadPoolExecutor(max_workers=POOL) as pool:
        done = list(pool.map(lambda k: _run_binding(srcs[k], sec, allow_portfolio, saved), keys))
    results = dict(zip(keys, done))
    blocks = {b["id"]: _block(b, results, sec) for b in spec["blocks"]}
    newest = max((d for d in (_date10(x.get("asof") or (x.get("quality") or {}).get("asof"))
                              for x in blocks.values() if isinstance(x, dict) and not x.get("error")) if d), default=None)
    for b in spec["blocks"]:
        if b["type"] == "text" and (b.get("generated_at") or b.get("based_on_asof")):
            blocks[b["id"]] = {**blocks[b["id"]], **_narrative(b, newest)}
    personal = any(r.get("personal") or r.get("reason") == "personal" for r in done)
    try:
        title = _apply_sec(spec["title"], sec)
    except LookupError:
        title = spec["title"]
    meta = {"id": panel.get("id"), "version": panel.get("version"), "saved": saved, "title": title,
            "security": sec, "personal": personal, "data_asof": newest,
            "refresh_cost_usd": 0.0, "ai_redo_available": True,  # refresh = data only; redoing the analysis is a separate, paid ASK turn
            "resolved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return {"panel": meta, "spec": spec, "blocks": blocks}


def _join_pairs(items, sep: str, pt_prefix: str = "", en_prefix: str = "") -> str:
    """One "pt / en" message from several "pt / en" items (an item without " / " goes into both halves)."""
    pt, en = [], []
    for it in items:
        a, _, b = str(it).partition(" / ")
        pt.append(a)
        en.append(b or a)
    return pt_prefix + sep.join(pt) + " / " + en_prefix + sep.join(en)


def problems(result: dict) -> list[str]:
    """The blocks the model should fix: every error except "personal" (the opt-in is the user's choice; that block
    shows the note and the panel still stands)."""
    out = []
    for bid, d in result["blocks"].items():
        if isinstance(d, dict) and d.get("error") and d.get("reason") != "personal":
            pt, _, en = d["error"].partition(" / ")  # the block's error is a "pt / en" pair (or plain text)
            out.append(f"bloco '{bid}' ({d['reason']}): {pt[:400]} / block '{bid}' ({d['reason']}): {(en or pt)[:400]}")
    return out


def build(inp, allow_portfolio: bool, names: set[str] | None = None) -> dict:
    """build_panel (ASK): {kind: "panel", draft, panel, spec, blocks}, or ValueError with every problem (structure,
    then each block that did not resolve, with what was found there) for the model to correct."""
    spec = inp.get("spec") if isinstance(inp, dict) and "spec" in inp else inp
    try:
        clean = clean_spec(spec, names)
    except ValueError as e:
        pt, _, en = str(e).partition(" / ")  # e is a "pt / en" pair (or plain text)
        raise ValueError(f"spec inválida: {pt} / invalid spec: {en or pt}") from None
    res = resolve(clean, allow_portfolio=allow_portfolio, names=names)
    bad = problems(res)
    if bad:
        raise ValueError(_join_pairs(bad, " | ", "o painel não resolveu — ", "the panel did not resolve — "))
    return {"kind": "panel", "draft": uuid.uuid4().hex[:16], **res}


# ------------------------------------------------------------------ saved panels (routes)

def _row(pid: str):
    if not isinstance(pid, str) or not _ID.match(pid):
        raise LookupError("painel não encontrado / panel not found")
    r = _db().execute("SELECT * FROM ai_panel WHERE id=?", (pid,)).fetchone()
    if not r:
        raise LookupError("painel não encontrado / panel not found")
    return r


def listing(q: dict | None = None) -> dict:
    """GET /api/aipanel → {items: [{id, title, description, blocks, version, updated, security}]}, newest first:
    the user's saved AI panels (the AIP library)."""
    items = []
    for r in _db().execute("SELECT id, title, spec, version, updated FROM ai_panel ORDER BY updated DESC, id"):
        spec = json.loads(r["spec"])
        items.append({"id": r["id"], "title": r["title"], "description": spec.get("description") or "",
                      "blocks": len(spec.get("blocks") or []), "version": r["version"], "updated": r["updated"],
                      "security": spec.get("security")})
    return {"items": items, "max": MAX_PANELS}


def get(q: dict, panel_id: str) -> dict:
    """GET /api/aipanel/<id> → {id, title, version, created, updated, spec}: one saved AI panel's definition."""
    r = _row(panel_id)
    return {"id": r["id"], "title": r["title"], "version": r["version"], "created": r["created"],
            "updated": r["updated"], "spec": json.loads(r["spec"])}


def _incompatible(r, e: IncompatibleSpecError) -> dict:
    """The answer for a saved panel written by a newer app version: HTTP 200 with panel.error and no blocks, so the UI
    explains it instead of guessing; the stored spec is untouched (and nothing is resolved)."""
    return {"panel": {"id": r["id"], "version": r["version"], "saved": True, "title": r["title"], "security": None,
                      "personal": False, "data_asof": None, "refresh_cost_usd": 0.0, "ai_redo_available": True,
                      "resolved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "error": str(e), "reason": e.code,
                      "repair_hint": {"pt": "Este painel foi salvo por uma versão mais nova do app. Atualize o app, ou peça ao ASK para refazer o painel.",
                                      "en": "This panel was saved by a newer version of the app. Update the app, or ask ASK to rebuild the panel."}},
            "spec": json.loads(r["spec"]), "blocks": {}}


def data(q: dict, panel_id: str) -> dict:
    """GET /api/aipanel/<id>/data?sec=VALE3 → the saved panel resolved now (blocks with their data or an error each);
    sec replaces the panel's security. Every source passes ASK's exposure policy and portfolio opt-in again. A refresh
    costs nothing (panel.refresh_cost_usd 0.0); a block whose route was removed is reason "contract_removed" with a
    repair_hint while the others resolve; a spec from a newer app is panel.reason "incompatible_version" with no
    blocks; panel.migration lists what a legacy spec needed."""
    r = _row(panel_id)
    try:
        spec, notes = migrate_spec(r["spec"])
    except IncompatibleSpecError as e:
        return _incompatible(r, e)
    out = resolve(spec, security=(q or {}).get("sec") or None,
                  allow_portfolio=ai.settings()["allow_portfolio"], panel={"id": r["id"], "version": r["version"]})
    if notes:
        out["panel"]["migration"] = notes
    return out


class Gone(LookupError):
    """HTTP 404 {error} (app.Handler sends `status` / `payload` of a LookupError that carries them)."""

    def __init__(self, msg: str):
        super().__init__(msg)
        self.status, self.payload = 404, {"error": msg}


def draft_spec(conv_id: str, draft_id: str) -> dict:
    """The spec of build_panel draft `draft_id` kept in conversation `conv_id`'s transcript outputs; Gone when
    either is missing."""
    if not (isinstance(conv_id, str) and _ID.match(conv_id) and isinstance(draft_id, str) and _ID.match(draft_id)):
        raise Gone("rascunho não encontrado / draft not found")
    r = ai._db().execute("SELECT transcript FROM ai_conv WHERE id=?", (conv_id,)).fetchone()
    if not r:
        raise Gone("conversa não encontrada (apagada?): salve o painel pela Biblioteca (AIP) ou peça de novo ao ASK / conversation not found (deleted?): save the panel from the Library (AIP) or ask ASK again")
    for turn in reversed(json.loads(r["transcript"] or "[]")):
        for o in reversed(turn.get("outputs") or [] if isinstance(turn, dict) else []):
            if isinstance(o, dict) and o.get("kind") == "panel" and o.get("draft") == draft_id and o.get("spec"):
                return o["spec"]
    raise Gone("rascunho não encontrado nesta conversa / draft not found in this conversation")


def draft_data(q: dict, conv_id: str, draft_id: str) -> dict:
    """GET /api/aipanel/draft/<conv>/<draft>/data?sec=VALE3 → an unsaved build_panel draft resolved now, read from
    its conversation (AF-4 workspaces hold it as 'AIP DRAFT <conv> <draft>'); panel.draft and panel.conv added. HTTP 404
    when the conversation or the draft is gone. Sources pass ASK's exposure policy and portfolio opt-in again."""
    spec, notes = migrate_spec(draft_spec(conv_id, draft_id))
    out = resolve(spec, security=(q or {}).get("sec") or None, allow_portfolio=ai.settings()["allow_portfolio"])
    out["panel"]["draft"], out["panel"]["conv"] = draft_id, conv_id
    if notes:
        out["panel"]["migration"] = notes
    return out


def render(body: dict) -> dict:
    """POST /api/aipanel/render {spec, security?} → the resolve result of an unsaved spec (drafts, previews)."""
    body = body or {}
    return resolve(body.get("spec"), security=body.get("security") or None,
                   allow_portfolio=ai.settings()["allow_portfolio"])


def save(body: dict) -> dict:
    """POST /api/aipanel {spec, id?, conv_id?} → {id, version}: a new panel, or a new version of `id` (its previous
    spec is kept in ai_panel_version, the last 20). At most 200 panels."""
    body = body or {}
    spec = clean_spec(body.get("spec"))
    pid = body.get("id")
    conv = body.get("conv_id") if isinstance(body.get("conv_id"), str) and _ID.match(body.get("conv_id") or "") else None
    text = json.dumps(spec, ensure_ascii=False)
    now = now_iso()
    with _lock:
        conn = _db()
        if pid not in (None, ""):
            old = _row(pid)
            ver = old["version"] + 1
            conn.execute("INSERT OR REPLACE INTO ai_panel_version (panel_id, version, spec, saved) VALUES (?,?,?,?)",
                         (pid, old["version"], old["spec"], old["updated"]))
            conn.execute("DELETE FROM ai_panel_version WHERE panel_id=? AND version<=?", (pid, ver - 1 - MAX_VERSIONS))
            conn.execute("UPDATE ai_panel SET title=?, spec=?, version=?, updated=?, conv_id=coalesce(?, conv_id) "
                         "WHERE id=?", (spec["title"], text, ver, now, conv, pid))
        else:
            if conn.execute("SELECT count(*) FROM ai_panel").fetchone()[0] >= MAX_PANELS:
                raise ValueError(f"no máximo {MAX_PANELS} painéis salvos; apague algum antes / at most {MAX_PANELS} saved panels; delete one first")
            pid, ver = uuid.uuid4().hex[:16], 1
            conn.execute("INSERT INTO ai_panel (id, title, spec, version, created, updated, conv_id) VALUES (?,?,?,?,?,?,?)",
                         (pid, spec["title"], text, ver, now, now, conv))
        conn.commit()
    return {"id": pid, "version": ver}


def delete(body: dict, panel_id: str) -> dict:
    """POST /api/aipanel/<id>/delete → {ok: true}: the panel and its previous versions."""
    _row(panel_id)
    with _lock:
        conn = _db()
        conn.execute("DELETE FROM ai_panel_version WHERE panel_id=?", (panel_id,))
        conn.execute("DELETE FROM ai_panel WHERE id=?", (panel_id,))
        conn.commit()
    return {"ok": True}


def versions(pid: str) -> list[dict]:
    """Previous versions of a saved panel, newest first: [{version, saved, spec}] (kept for "Save as new version")."""
    _row(pid)
    return [{"version": r["version"], "saved": r["saved"], "spec": json.loads(r["spec"])} for r in _db().execute(
        "SELECT version, saved, spec FROM ai_panel_version WHERE panel_id=? ORDER BY version DESC", (pid,))]


def versions_get(q: dict, panel_id: str) -> dict:
    """GET /api/aipanel/<id>/versions → {id, items: [{version, saved, spec}]}: the previous specs of a saved panel,
    newest first (the last 20); the current one is GET /api/aipanel/<id>."""
    return {"id": panel_id, "items": versions(panel_id)}


def restore(body: dict, panel_id: str) -> dict:
    """POST /api/aipanel/<id>/restore {version} → {id, version, restored_from}: a previous version's spec saved as a NEW
    version (the current spec goes into the history first, so nothing is ever lost). 404 when that version is not kept."""
    ver = (body or {}).get("version")
    if isinstance(ver, str) and ver.isdigit():
        ver = int(ver)
    if isinstance(ver, bool) or not isinstance(ver, int):
        raise ValueError("version deve ser um inteiro / version must be an integer")
    found = next((v for v in versions(panel_id) if v["version"] == ver), None)
    if found is None:
        raise Gone(f"versão {ver} não encontrada (guardamos as últimas {MAX_VERSIONS}) / version {ver} not found (the last {MAX_VERSIONS} are kept)")
    new = save({"id": panel_id, "spec": found["spec"]})
    return {"id": panel_id, "version": new["version"], "restored_from": ver}


ROUTES_GET = [
    (r"^/api/aipanel$", listing),
    (r"^/api/aipanel/([0-9a-f]{16})$", get),
    (r"^/api/aipanel/([0-9a-f]{16})/data$", data),
    (r"^/api/aipanel/([0-9a-f]{16})/versions$", versions_get),
    (r"^/api/aipanel/draft/([0-9a-f]{16})/([0-9a-f]{16})/data$", draft_data),
]
ROUTES_POST = [
    (r"^/api/aipanel$", save),
    (r"^/api/aipanel/render$", render),
    (r"^/api/aipanel/([0-9a-f]{16})/delete$", delete),
    (r"^/api/aipanel/([0-9a-f]{16})/restore$", restore),
]
