"""Validated, incremental workspace operations (PBB-09 / PBB-10).

ASK (or the UI) proposes a *patch* — 1..12 declarative operations — and never a whole workspace, markup or code. This
module is pure (no database, no network, no model call):

  * normalize_workspace  — a legacy / partial workspace object becomes the v2 shape without losing any field;
  * clean_patch          — structure and command safety of a patch (every problem named, "pt / en");
  * apply_patch          — optimistic-concurrency guard (patch.base_version == workspace.version), then every op is
                           applied to a working copy (all or nothing), the version is bumped and the answer carries a
                           per-op preview plus the exact inverse patch for a 1-click Undo.

Workspace v2 (additive over the UI's ViewDef, which only the UI interprets):

    {schema_version: 2, ws_id, name, version >= 1, goal | None, params: {k: "short text"},
     layout: auto | cols | 1p2 | 2x2 | 3x1 | 1,
     panels: [{uid, command, group: A..F | None, aip_id | None, params: {}}]}   # <= 8 panels; unknown fields are kept

Patch: {base_version, ops: [...], why?}. Operations:

    add_panel      {command | draft: true, group?, at?}
    remove_panel   {uid}
    replace_panel  {uid, command | draft: true, group?}
    reorder_panels {order: [uid, ...]}                       (exact permutation of the current uids)
    update_params  {uid, command?, security?, tails?: [..]}  (the resulting command is validated again)
    set_group      {uid, group}                              (group: A..F or null)
    set_layout     {layout}
    set_goal       {goal?, params?}

A proposed command passes ai.clean_command (no ASK, RTN, shell words, arbitrary text). The inverse patch returned by
apply_patch may restore what the user already had (an ASK or RTN panel the patch removed), so it carries a signature
made with a per-process key: a signed patch is validated by format only and may hold a panel `snapshot`; an unsigned
one (anything a model wrote) never can. After a worker restart an old inverse is therefore treated as unsigned.
"""

import copy
import hashlib
import hmac
import json
import re
import secrets as _pysecrets

from . import ai, aipanels

SCHEMA_VERSION = 2
MAX_OPS = 12
MAX_PANELS = 8
MAX_WHY = 160
MAX_GOAL = 120
MAX_PARAMS = 12
MAX_TAILS = 6
LAYOUTS = ("auto", "cols", "1p2", "2x2", "3x1", "1")
GROUPS = tuple("ABCDEF")
OPS = ("add_panel", "remove_panel", "replace_panel", "reorder_panels", "update_params", "set_group", "set_layout",
       "set_goal")

_UID = re.compile(r"^[A-Za-z0-9_\-]{1,24}$")
_TAIL = re.compile(r"^[A-Za-z0-9.^=_\-/+%,:#]{1,24}$")
_PKEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
_AIP = re.compile(r"(?:^| )AIP ([0-9A-Fa-f]{16})(?: |$)")
_SECLIKE = re.compile(r"^\^|\d|=")
_CORE = ("uid", "command", "group", "aip_id", "params")
_SIGN_KEY = _pysecrets.token_bytes(32)


# ------------------------------------------------------------------ small helpers

def _pair(n: int, name: str, pt: str, en: str | None = None) -> str:
    return f"op {n} ({name}): {pt} / op {n} ({name}): {en or pt}"


def _split(msg: str) -> tuple[str, str]:
    pt, _, en = str(msg).partition(" / ")
    return pt, en or pt


_SAFETY_EN = (
    ("o ASK não abre outro ASK", "ASK does not open another ASK"),
    ("o ASK não abre nem executa rotinas", "ASK does not open or run routines (RTN); the user opens them from the terminal"),
    ("é um comando do shell", "is a shell command, not a function; use a function from the catalogue"),
)


def _command_error(e: ValueError) -> str:
    """A "pt / en" message for ai.clean_command's (Portuguese) refusal."""
    pt = str(e)
    en = next((t for k, t in _SAFETY_EN if k in pt), None)
    if en and pt.split(" ")[0] in ai._SHELL_WORDS:  # "LAYOUT é um comando do shell…"
        en = f"{pt.split(' ')[0]} {en}"
    return f"{pt} / {en or 'invalid command: ' + pt}"


def _command(cmd, names, trusted: bool) -> str:
    """The command normalised, or ValueError ("pt / en"). `trusted` (a signed inverse patch): format only."""
    if not isinstance(cmd, str):
        raise ValueError("command deve ser texto / command must be text")
    if trusted:
        c = re.sub(r"\s+", " ", cmd).strip().upper()
        if not c or len(c) > 120 or c.startswith(":") or not ai._COMMAND_CHARS.match(c) or c.split(" ")[0] in ai._SHELL_WORDS:
            raise ValueError("comando inválido / invalid command")
        return c
    try:
        return ai.clean_command(cmd, names)
    except ValueError as e:
        raise ValueError(_command_error(e)) from None


def _scalar_text(v, n: int) -> str | None:
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        return None
    return ai._CTRL.sub("", str(v)).strip()[:n]


def _clean_group(v):
    if v in (None, ""):
        return None
    s = str(v).strip().upper() if isinstance(v, str) else None
    return s if s in GROUPS else False


def _aip_of(command: str) -> str | None:
    m = _AIP.search(command or "")
    return m.group(1).lower() if m else None


def _looks_security(tok: str) -> bool:
    return bool(_SECLIKE.search(tok))


def _parse(command: str, names) -> tuple[str | None, str, list[str]]:
    """(security, function, tails) of 'PETR4 CHART 3M' / 'CURVE BR'. With the function catalogue the first token is a
    security when it is not a function and the second one is; without it, when it looks like a ticker."""
    toks = command.split(" ")
    if len(toks) >= 2:
        sec = (toks[0] not in names and toks[1] in names) if names else _looks_security(toks[0])
        if sec:
            return toks[0], toks[1], toks[2:]
    return None, toks[0], toks[1:]


def _build(sec: str | None, fn: str, tails: list[str]) -> str:
    return " ".join(([sec] if sec else []) + [fn] + list(tails))


# ------------------------------------------------------------------ workspace normalisation

def _norm_params(v) -> dict:
    out: dict = {}
    if isinstance(v, dict):
        for k, x in v.items():
            s = _scalar_text(x, 80)
            if _PKEY.match(str(k)) and s is not None and len(out) < MAX_PARAMS:
                out[str(k)] = s
    return out


def _legacy_command(p: dict) -> str:
    """The command of a legacy panel: its own, or built from the UI's ctx {fn, security, tails}."""
    cmd = p.get("command")
    if isinstance(cmd, str) and cmd.strip():
        return re.sub(r"\s+", " ", cmd).strip()
    ctx = p.get("ctx") if isinstance(p.get("ctx"), dict) else {}
    fn = ctx.get("fn") or p.get("fn")
    if isinstance(fn, str) and fn.strip():
        tails = [str(t) for t in ctx.get("tails") or [] if isinstance(t, (str, int))]
        sec = ctx.get("security") if isinstance(ctx.get("security"), str) and ctx.get("security") else None
        return _build(sec, fn.strip(), tails)
    return ""


def _norm_panel(raw, uid: str) -> dict:
    p = {"command": raw} if isinstance(raw, str) else dict(raw) if isinstance(raw, dict) else {}
    command = _legacy_command(p)
    g = _clean_group(p.get("group"))
    out = {**copy.deepcopy(p), "uid": uid, "command": command, "group": g or None,
           "aip_id": p.get("aip_id") if isinstance(p.get("aip_id"), str) and p.get("aip_id") else _aip_of(command),
           "params": copy.deepcopy(p["params"]) if isinstance(p.get("params"), dict) else {}}
    if not command and p.get("draft"):
        out["draft"] = True
    return out


def normalize_workspace(raw: dict) -> dict:
    """The v2 shape of a legacy / partial workspace object, a deep copy: missing panel uids get deterministic
    ones (p1, p2… in order), version is >= 1, every field it already had is kept."""
    if not isinstance(raw, dict):
        raise ValueError("workspace deve ser um objeto / workspace must be an object")
    ws = copy.deepcopy(raw)
    panels_in = raw.get("panels") if isinstance(raw.get("panels"), list) else []
    taken: set[str] = set()
    uids: list[str | None] = []
    for p in panels_in:
        u = p.get("uid") if isinstance(p, dict) else None
        if isinstance(u, str) and _UID.match(u) and u not in taken:
            taken.add(u)
            uids.append(u)
        else:
            uids.append(None)
    n, panels = 0, []
    for p, u in zip(panels_in, uids):
        if u is None:
            n += 1
            while f"p{n}" in taken:
                n += 1
            u = f"p{n}"
            taken.add(u)
        panels.append(_norm_panel(p, u))
    name = raw.get("name") if isinstance(raw.get("name"), str) and raw.get("name").strip() else None
    ws_id = next((raw[k] for k in ("ws_id", "id", "key") if isinstance(raw.get(k), (str, int)) and not isinstance(raw.get(k), bool)
                  and str(raw.get(k)).strip()), None)
    v = raw.get("version")
    layout = raw.get("layout")
    if layout not in LAYOUTS:
        if layout not in (None, ""):
            ws["layout_legacy"] = layout
        layout = "auto"
    goal = _scalar_text(raw.get("goal"), MAX_GOAL) if raw.get("goal") not in (None, "") else None
    ws.update({"schema_version": SCHEMA_VERSION, "name": (name or "Workspace").strip()[:80],
               "version": v if isinstance(v, int) and not isinstance(v, bool) and v >= 1 else 1,
               "goal": goal or None, "params": _norm_params(raw.get("params")), "layout": layout, "panels": panels})
    ws["ws_id"] = str(ws_id)[:64] if ws_id is not None else \
        "ws-" + hashlib.sha1(json.dumps([ws["name"], [p["command"] for p in panels]], ensure_ascii=False).encode()).hexdigest()[:10]
    return ws


# ------------------------------------------------------------------ patch validation

def _sig_payload(patch: dict) -> bytes:
    return json.dumps({"base_version": patch.get("base_version"), "ops": patch.get("ops"), "why": patch.get("why")},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _sign(patch: dict) -> str:
    return hmac.new(_SIGN_KEY, _sig_payload(patch), hashlib.sha256).hexdigest()


def _verified(patch) -> bool:
    return isinstance(patch, dict) and isinstance(patch.get("sig"), str) \
        and hmac.compare_digest(patch["sig"], _sign(patch))


def _uid(raw: dict, n: int, name: str, p: list, key: str = "uid", required: bool = True):
    u = raw.get(key)
    if u in (None, ""):
        if required:
            p.append(_pair(n, name, f"{key} é obrigatório", f"{key} is required"))
        return None
    if not isinstance(u, str) or not _UID.match(u):
        p.append(_pair(n, name, f"{key} inválido", f"invalid {key}"))
        return None
    return u


def _group_field(raw: dict, n: int, name: str, p: list, required: bool = False):
    """(present, group) of op["group"]; a problem when it is neither A..F nor empty."""
    if "group" not in raw:
        if required:
            p.append(_pair(n, name, "group é obrigatório (A a F ou null)", "group is required (A to F or null)"))
        return False, None
    g = _clean_group(raw["group"])
    if g is False:
        p.append(_pair(n, name, "group deve ser A a F ou null", "group must be A to F or null"))
        return False, None
    return True, g


def _command_field(raw: dict, n: int, name: str, names, trusted: bool, p: list, out: dict):
    """command XOR draft:true (or, in a signed inverse, a panel snapshot)."""
    snap = raw.get("snapshot")
    if snap is not None:
        if not trusted:
            p.append(_pair(n, name, "campo desconhecido: snapshot", "unknown field: snapshot"))
        elif not isinstance(snap, dict) or snap.get("uid") != raw.get("uid"):
            p.append(_pair(n, name, "snapshot inválido", "invalid snapshot"))
        else:
            out["snapshot"] = copy.deepcopy(snap)
        return
    draft = raw.get("draft")
    if draft not in (None, True, False):
        p.append(_pair(n, name, "draft deve ser true ou false", "draft must be true or false"))
        return
    has_cmd = raw.get("command") not in (None, "")
    if bool(draft) == has_cmd:
        p.append(_pair(n, name, "precisa de exatamente um de command ou draft: true",
                       "needs exactly one of command or draft: true"))
        return
    if has_cmd:
        try:
            out["command"] = _command(raw["command"], names, trusted)
        except ValueError as e:
            pt, en = _split(e)
            p.append(_pair(n, name, f"command: {pt}", f"command: {en}"))
    else:
        out["draft"] = True


def _clean_op(i: int, raw, names, trusted: bool, p: list) -> dict | None:
    n = i + 1
    if not isinstance(raw, dict):
        p.append(f"op {n}: deve ser um objeto / op {n}: must be an object")
        return None
    name = raw.get("op")
    if name not in OPS:
        p.append(f"op {n}: op deve ser um de {', '.join(OPS)} / op {n}: op must be one of {', '.join(OPS)}")
        return None
    out: dict = {"op": name}
    allowed = {"op"}
    if name in ("add_panel", "replace_panel"):
        allowed |= {"command", "draft", "group", "snapshot"}
        if name == "replace_panel":
            allowed |= {"uid", "params"}
            out["uid"] = _uid(raw, n, name, p)
        else:
            allowed |= {"at", "uid", "params", "aip_id"}
            at = raw.get("at")
            if at is not None:
                if isinstance(at, bool) or not isinstance(at, int) or not 0 <= at <= MAX_PANELS:
                    p.append(_pair(n, name, f"at deve ser um inteiro de 0 a {MAX_PANELS}",
                                   f"at must be an integer from 0 to {MAX_PANELS}"))
                else:
                    out["at"] = at
            if raw.get("uid") not in (None, ""):
                out["uid"] = _uid(raw, n, name, p)
            if raw.get("aip_id") not in (None, ""):
                if isinstance(raw["aip_id"], str) and re.fullmatch(r"[0-9a-f]{16}", raw["aip_id"]):
                    out["aip_id"] = raw["aip_id"]
                else:
                    p.append(_pair(n, name, "aip_id inválido", "invalid aip_id"))
        if raw.get("params") not in (None, {}):
            if isinstance(raw["params"], dict) and len(json.dumps(raw["params"], default=str)) <= 2000:
                out["params"] = copy.deepcopy(raw["params"])
            else:
                p.append(_pair(n, name, "params deve ser um objeto pequeno", "params must be a small object"))
        has, g = _group_field(raw, n, name, p)
        if has:
            out["group"] = g
        _command_field(raw, n, name, names, trusted, p, out)
    elif name == "remove_panel":
        allowed |= {"uid"}
        out["uid"] = _uid(raw, n, name, p)
    elif name == "reorder_panels":
        allowed |= {"order"}
        order = raw.get("order")
        if not isinstance(order, list) or not 1 <= len(order) <= MAX_PANELS or \
                not all(isinstance(u, str) and _UID.match(u) for u in order) or len(set(order)) != len(order):
            p.append(_pair(n, name, f"order deve ser uma lista de 1 a {MAX_PANELS} uids distintos",
                           f"order must be a list of 1 to {MAX_PANELS} distinct uids"))
        else:
            out["order"] = list(order)
    elif name == "update_params":
        allowed |= {"uid", "command", "security", "tails"}
        out["uid"] = _uid(raw, n, name, p)
        if not any(k in raw for k in ("command", "security", "tails")):
            p.append(_pair(n, name, "informe command, security ou tails", "give command, security or tails"))
        if raw.get("command") not in (None, ""):
            try:
                out["command"] = _command(raw["command"], names, trusted)
            except ValueError as e:
                pt, en = _split(e)
                p.append(_pair(n, name, f"command: {pt}", f"command: {en}"))
        if "security" in raw:
            try:
                out["security"] = aipanels.clean_security(raw["security"])
            except ValueError as e:
                pt, en = _split(e)
                p.append(_pair(n, name, pt, en))
        if "tails" in raw:
            t = raw["tails"]
            if not isinstance(t, list) or len(t) > MAX_TAILS or not all(isinstance(x, str) and _TAIL.match(x.upper()) for x in t):
                p.append(_pair(n, name, f"tails deve ser uma lista de até {MAX_TAILS} palavras simples",
                               f"tails must be a list of up to {MAX_TAILS} plain words"))
            else:
                out["tails"] = [x.upper() for x in t]
    elif name == "set_group":
        allowed |= {"uid", "group"}
        out["uid"] = _uid(raw, n, name, p)
        has, g = _group_field(raw, n, name, p, required=True)
        if has:
            out["group"] = g
    elif name == "set_layout":
        allowed |= {"layout"}
        if raw.get("layout") not in LAYOUTS:
            p.append(_pair(n, name, f"layout deve ser um de {', '.join(LAYOUTS)}", f"layout must be one of {', '.join(LAYOUTS)}"))
        else:
            out["layout"] = raw["layout"]
    else:  # set_goal
        allowed |= {"goal", "params"}
        if "goal" not in raw and "params" not in raw:
            p.append(_pair(n, name, "informe goal e/ou params", "give goal and/or params"))
        if "goal" in raw:
            g = raw["goal"]
            if g in (None, ""):
                out["goal"] = None
            elif not isinstance(g, str) or len(g.strip()) > MAX_GOAL:
                p.append(_pair(n, name, f"goal deve ser texto de até {MAX_GOAL} caracteres",
                               f"goal must be text of up to {MAX_GOAL} characters"))
            else:
                out["goal"] = ai._CTRL.sub("", g).strip()
        if "params" in raw:
            pr = raw["params"]
            ok = isinstance(pr, dict) and len(pr) <= MAX_PARAMS and all(
                _PKEY.match(str(k)) and _scalar_text(v, 80) is not None and len(str(v)) <= 80 for k, v in pr.items())
            if not ok:
                p.append(_pair(n, name, f"params deve ser um objeto de até {MAX_PARAMS} textos curtos (≤ 80)",
                               f"params must be an object of up to {MAX_PARAMS} short texts (≤ 80)"))
            else:
                out["params"] = {str(k): _scalar_text(v, 80) for k, v in pr.items()}
    extra = sorted(set(raw) - allowed)
    if extra:
        p.append(_pair(n, name, f"campos desconhecidos: {', '.join(map(str, extra[:5]))}",
                       f"unknown fields: {', '.join(map(str, extra[:5]))}"))
    return out


def _clean(patch, names, trusted: bool) -> dict:
    if isinstance(patch, str):
        try:
            patch = json.loads(patch)
        except ValueError:
            raise ValueError("patch não é JSON válido / patch is not valid JSON") from None
    if not isinstance(patch, dict):
        raise ValueError("patch deve ser um objeto {base_version, ops} / patch must be an object {base_version, ops}")
    p: list[str] = []
    bv = patch.get("base_version")
    if isinstance(bv, bool) or not isinstance(bv, int) or bv < 0:
        p.append("base_version deve ser um inteiro >= 0 / base_version must be an integer >= 0")
    out: dict = {"base_version": bv}
    why = patch.get("why")
    if why not in (None, ""):
        if not isinstance(why, str) or len(why.strip()) > MAX_WHY:
            p.append(f"why deve ser texto de até {MAX_WHY} caracteres / why must be text of up to {MAX_WHY} characters")
        else:
            out["why"] = ai._CTRL.sub("", why).strip()
    unknown = sorted(set(patch) - {"base_version", "ops", "why", "sig"})
    if unknown:
        p.append(f"campos desconhecidos: {', '.join(map(str, unknown[:5]))} / unknown fields: {', '.join(map(str, unknown[:5]))}")
    ops_in = patch.get("ops")
    ops: list[dict] = []
    if not isinstance(ops_in, list) or not 1 <= len(ops_in) <= MAX_OPS:
        p.append(f"ops deve ser uma lista de 1 a {MAX_OPS} operações / ops must be a list of 1 to {MAX_OPS} operations")
    else:
        for i, raw in enumerate(ops_in):
            op = _clean_op(i, raw, names, trusted, p)
            if op is not None:
                ops.append(op)
    out["ops"] = ops
    if p:
        raise ValueError(aipanels._join_pairs(dict.fromkeys(p), "; "))
    return out


def clean_patch(patch: dict, names: set[str] | None = None) -> dict:
    """The patch validated and normalised, or ValueError naming every problem ("pt / en"). Commands go through
    ai.clean_command: ASK, RTN, shell words and arbitrary text are refused. A signed inverse patch (apply_patch's
    own) is validated by format only. Whether the uids exist is apply_patch's job (it needs the workspace)."""
    return _clean(patch, names, _verified(patch))


# ------------------------------------------------------------------ applying operations

def _find(w: dict, uid) -> tuple[int, dict]:
    for i, p in enumerate(w["panels"]):
        if p["uid"] == uid:
            return i, p
    raise ValueError(f"painel '{uid}' não existe / panel '{uid}' does not exist")


def _label(p: dict) -> str:
    return p["command"] or "(rascunho / draft)"


def _new_uid(w: dict) -> str:
    used = {p["uid"] for p in w["panels"]}
    n = len(used) + 1
    while f"p{n}" in used:
        n += 1
    return f"p{n}"


def _sync_ctx(p: dict):
    """A legacy panel's ctx follows its command (the UI still reads ctx until it migrates)."""
    if isinstance(p.get("ctx"), dict) and p["command"]:
        sec, fn, tails = _parse(p["command"], None)
        p["ctx"] = {**p["ctx"], "fn": fn, "security": sec, "tails": tails}


def _entry(op: str, pt: str, en: str, before, after) -> dict:
    return {"op": op, "summary_pt": pt, "summary_en": en, "before": before, "after": after}


def _apply_op(w: dict, op: dict, names, trusted: bool) -> tuple[dict, dict]:
    """Apply one cleaned op to the working copy: (preview entry, inverse op). ValueError ("pt / en") when it cannot."""
    name = op["op"]
    panels = w["panels"]
    if name == "add_panel":
        if len(panels) >= MAX_PANELS:
            raise ValueError(f"no máximo {MAX_PANELS} painéis por workspace / at most {MAX_PANELS} panels per workspace")
        uid = op.get("uid") or _new_uid(w)
        if any(p["uid"] == uid for p in panels):
            raise ValueError(f"uid '{uid}' já existe / uid '{uid}' already exists")
        if "snapshot" in op:
            panel = _norm_panel(op["snapshot"], uid)
        else:
            cmd = op.get("command", "")
            panel = {"uid": uid, "command": cmd, "group": op.get("group"), "aip_id": op.get("aip_id") or _aip_of(cmd),
                     "params": copy.deepcopy(op.get("params") or {})}
            if op.get("draft"):
                panel["draft"] = True
        at = len(panels) if op.get("at") is None else min(op["at"], len(panels))
        panels.insert(at, panel)
        return (_entry(name, f"Adicionar painel {_label(panel)}" + (f" (grupo {panel['group']})" if panel["group"] else ""),
                       f"Add panel {_label(panel)}" + (f" (group {panel['group']})" if panel["group"] else ""),
                       None, copy.deepcopy(panel)),
                {"op": "remove_panel", "uid": uid})
    if name == "remove_panel":
        i, old = _find(w, op["uid"])
        panels.pop(i)
        return (_entry(name, f"Remover painel {_label(old)}", f"Remove panel {_label(old)}", copy.deepcopy(old), None),
                {"op": "add_panel", "uid": old["uid"], "at": i, "snapshot": copy.deepcopy(old)})
    if name in ("replace_panel", "update_params"):
        i, old = _find(w, op["uid"])
        new = copy.deepcopy(old)
        if name == "replace_panel":
            if "snapshot" in op:
                new = _norm_panel(op["snapshot"], old["uid"])
            else:
                cmd = op.get("command", "")
                new.pop("draft", None)
                new.update({"command": cmd, "aip_id": op.get("aip_id") or _aip_of(cmd),
                            "params": copy.deepcopy(op.get("params") or {})})
                if "group" in op:
                    new["group"] = op["group"]
                if op.get("draft"):
                    new["draft"] = True
                _sync_ctx(new)
        else:
            base = op.get("command") or old["command"]
            if not base:
                raise ValueError("painel rascunho não tem comando; informe command / draft panel has no command; give command")
            sec, fn, tails = _parse(base, names)
            if "security" in op:
                sec = op["security"]
            if "tails" in op:
                tails = op["tails"]
            cmd = _command(_build(sec, fn, tails), names, trusted)
            new.pop("draft", None)
            new.update({"command": cmd, "aip_id": _aip_of(cmd)})
            _sync_ctx(new)
        panels[i] = new
        verb_pt, verb_en = ("Trocar", "Replace") if name == "replace_panel" else ("Ajustar", "Adjust")
        return (_entry(name, f"{verb_pt} painel {_label(old)} → {_label(new)}", f"{verb_en} panel {_label(old)} → {_label(new)}",
                       copy.deepcopy(old), copy.deepcopy(new)),
                {"op": "replace_panel", "uid": old["uid"], "snapshot": copy.deepcopy(old)})
    if name == "reorder_panels":
        cur = [p["uid"] for p in panels]
        if sorted(cur) != sorted(op["order"]):
            raise ValueError("order deve conter exatamente os uids atuais, sem faltar nem sobrar "
                             f"(atuais: {', '.join(cur)}) / order must contain exactly the current uids, none missing or extra (current: {', '.join(cur)})")
        by = {p["uid"]: p for p in panels}
        w["panels"] = [by[u] for u in op["order"]]
        return (_entry(name, "Reordenar painéis", "Reorder panels", cur, list(op["order"])),
                {"op": "reorder_panels", "order": cur})
    if name == "set_group":
        _, p = _find(w, op["uid"])
        old, p["group"] = p["group"], op["group"]
        g = op["group"] or "—"
        return (_entry(name, f"Painel {_label(p)}: grupo {old or '—'} → {g}", f"Panel {_label(p)}: group {old or '—'} → {g}",
                       old, op["group"]),
                {"op": "set_group", "uid": p["uid"], "group": old})
    if name == "set_layout":
        old, w["layout"] = w["layout"], op["layout"]
        return (_entry(name, f"Layout {old} → {op['layout']}", f"Layout {old} → {op['layout']}", old, op["layout"]),
                {"op": "set_layout", "layout": old})
    # set_goal
    before = {"goal": w.get("goal"), "params": copy.deepcopy(w.get("params") or {})}
    inv: dict = {"op": "set_goal"}
    if "goal" in op:
        inv["goal"] = w.get("goal")
        w["goal"] = op["goal"]
    if "params" in op:
        inv["params"] = copy.deepcopy(w.get("params") or {})
        w["params"] = copy.deepcopy(op["params"])
    after = {"goal": w.get("goal"), "params": copy.deepcopy(w["params"])}
    what = op.get("goal") if "goal" in op else "parâmetros"
    what_en = op.get("goal") if "goal" in op else "parameters"
    return (_entry(name, f"Objetivo: {what or '(vazio)'}", f"Goal: {what_en or '(empty)'}", before, after), inv)


def _conflict(patch_version: int, current: int) -> dict:
    return {"ok": False, "conflict": True, "expected_version": patch_version, "current_version": current,
            "message": "workspace alterado enquanto a resposta era gerada — revise a diferença / "
                       "workspace changed while the answer was generated — revise the diff",
            "suggested_action": "revise_diff"}


def apply_patch(workspace: dict, patch: dict, names: set[str] | None = None) -> dict:
    """Apply a patch to a workspace without touching the input. Returns the conflict answer when
    patch.base_version != workspace.version (nothing applied); else {ok, conflict: False, workspace, preview,
    inverse_patch}, or ValueError naming every operation that could not be applied (all or nothing)."""
    ws = normalize_workspace(workspace)
    trusted = _verified(patch)
    clean = _clean(patch, names, trusted)
    if clean["base_version"] != ws["version"]:
        return _conflict(clean["base_version"], ws["version"])
    w = copy.deepcopy(ws)
    preview: list[dict] = []
    inverse: list[dict] = []
    problems: list[str] = []
    for n, op in enumerate(clean["ops"], 1):
        try:
            entry, inv = _apply_op(w, op, names, trusted)
        except ValueError as e:
            pt, en = _split(e)
            problems.append(_pair(n, op["op"], pt, en))
            continue
        preview.append(entry)
        inverse.append(inv)
    if problems:
        raise ValueError(aipanels._join_pairs(problems, "; "))
    w["version"] = ws["version"] + 1
    inv_patch = {"base_version": w["version"], "ops": inverse[::-1], "why": "desfazer / undo"}
    inv_patch["sig"] = _sign(inv_patch)
    return {"ok": True, "conflict": False, "workspace": w, "preview": preview, "inverse_patch": inv_patch}


# ------------------------------------------------------------------ routes

def _names(body: dict) -> set[str] | None:
    n = body.get("names")
    if isinstance(n, list) and n:
        return {str(x).strip().upper() for x in n[:400] if isinstance(x, str) and 0 < len(x.strip()) <= 24}
    return None


def _run(body: dict) -> dict:
    if not isinstance(body, dict) or "workspace" not in body or "patch" not in body:
        raise ValueError("corpo deve ter workspace e patch / body must have workspace and patch")
    return apply_patch(body["workspace"], body["patch"], _names(body))


def preview(body: dict) -> dict:
    """POST /api/ai/workspace/preview {workspace, patch, names?} → what the patch would do, nothing stored:
    {ok, conflict, workspace, preview, inverse_patch, dry_run: true}, or the conflict answer {ok: false, conflict: true,
    expected_version, current_version, message, suggested_action}. HTTP 400 naming every invalid operation.
    / Valida o patch e mostra o efeito sem guardar nada. / Validate the patch and preview its effect without storing."""
    out = _run(body)
    return {**out, "dry_run": True} if out.get("ok") else out


def apply(body: dict) -> dict:
    """POST /api/ai/workspace/apply {workspace, patch, names?} → {ok, conflict: false, workspace, preview,
    inverse_patch}: the patch applied to the given workspace (version + 1; the caller stores it) with the inverse
    patch for Undo, or the conflict answer when patch.base_version differs from workspace.version (nothing applied).
    / Aplica o patch de forma atômica e devolve o patch inverso para desfazer. / Apply the patch atomically and return the inverse patch for Undo."""
    return _run(body)


ROUTES_GET: list = []
ROUTES_POST = [
    (r"^/api/ai/workspace/preview$", preview),
    (r"^/api/ai/workspace/apply$", apply),
]
