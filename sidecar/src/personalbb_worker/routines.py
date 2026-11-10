"""RTN: command routines (OB-4.4) — a saved script of terminal commands, run in order by the UI, with a run history.

A routine is plain text, one terminal command per line (the command bar's language). The worker owns the grammar
(parse + expansion, so the UI, tests and later the W4-3 workflows share one implementation) and the storage; the UI
(apps/desktop/src/routinerun.ts) checks each expanded command against the function registry and runs it.

Grammar (keywords in English or Portuguese, any case):

  # comment                 '#' only as the first non-blank character; a '#' anywhere else is part of the line
                            (OpenBB's parser drops every line containing '#': not copied)
  SET NAME = value          (DEF) defines $NAME; the value is expanded when the line runs
  FOREACH $T IN (a, b, @L)  (PARA) … END (FIM): repeats the body for each item; items are split on commas, '$VAR'
                            becomes its value (commas split it too), and an item that reads '@LIST' — typed, or from
                            a variable or a run argument — expands to the tickers of that W list
  EXPORT <ref> CSV <name>   (EXPORTAR) downloads the CSV export of an earlier output: ref = LAST/ULTIMO (the last
                            command), L<n> (the latest output of source line n) or a function code (its latest output)
  WAIT <seconds>            (ESPERAR) pause, at most MAX_WAIT s per line and MAX_TOTAL_WAIT s per run
  anything else             a terminal command (CALC …, SERIES …, PETR4 FA, ERN @LIST…), after substitution

Substitution: $NAME / ${NAME} (variables, case-insensitive), $ARGV[n] (0-based run arguments), $ARGC, and the date
keywords of DATE_KEYS on the B3 session calendar (futures.is_trading_day: national holidays, Dec 24 and the year's
last business day closed), as ISO dates; $D-n / $D+n move n B3 sessions from today. '$$' is a literal '$'; a '$' not
followed by a name stays as typed. Settings (':' lines) are refused; the UI also refuses shell words and RTN itself.

Hard caps (the expansion fails rather than truncating): MAX_SCRIPT_LINES lines, MAX_STEPS expanded steps,
MAX_OPS evaluated lines in all (so a loop body of SET lines alone cannot spin), MAX_ITEMS items per FOREACH,
MAX_DEPTH nested loops, MAX_EXPORTS exports, MAX_LINE characters per command after substitution. Two EXPORTs may not
produce the same file name (inside a FOREACH, put the loop variable in the name).

Routine names are one command-bar token (NAME_RULE: a letter, then letters, digits, '_' or '-'; not RUN/HIST/EDIT),
so 'RTN <name>' and 'RTN RUN <name> args…' address them.

Storage: routine (the scripts) and routine_run (one row per run: arguments, the script that ran, start/end,
per-step status and timing, exported file names). Both are the user's own automation and its log — exported file
names, W list contents expanded into steps, arguments — and classified NEVER for ASK in ai_exposure (like the other
side-effect jobs): the assistant neither reads nor composes routines.

Routes: GET /api/rtn (list), GET /api/rtn/<id> (one routine + its last runs), GET /api/rtn/runs (history),
GET /api/rtn/runs/<id> (one run with its steps); POST /api/rtn {op: check|save|delete}, POST /api/rtn/run
{op: start|finish|delete|clear}.
"""

import json
import re
from datetime import date, timedelta

from . import store
from .net import now_iso

MAX_SCRIPT_CHARS = 20_000
MAX_SCRIPT_LINES = 400
MAX_LINE = 400
MAX_STEPS = 300
MAX_OPS = 5000  # script lines evaluated during one expansion, loop passes included
MAX_ITEMS = 100
MAX_DEPTH = 3
MAX_WAIT = 60.0
MAX_TOTAL_WAIT = 300.0
MAX_EXPORTS = 50
MAX_ARGS = 20
MAX_ARG_LEN = 200
MAX_VARS = 50
MAX_VALUE = 500
MAX_ROUTINES = 200
MAX_RUNS = 1000
MAX_NAME = 60
MAX_NOTES = 2000
MAX_LISTS = 30
MAX_ERRORS = 50
STALE_RUN_HOURS = 6  # a run still "running" after this long is shown as abandoned (the window closed mid-run)

KEYWORDS = {"SET": "SET", "DEF": "SET", "FOREACH": "FOREACH", "PARA": "FOREACH", "END": "END", "FIM": "END",
            "EXPORT": "EXPORT", "EXPORTAR": "EXPORT", "WAIT": "WAIT", "ESPERAR": "WAIT"}
FORMATS = ("CSV",)
RUN_STATUS = ("running", "ok", "error", "stopped")
STEP_STATUS = ("pending", "running", "ok", "error", "skipped", "stopped")
STEP_KINDS = ("cmd", "export", "wait")

# date keyword -> (pt description, en description); values from date_values()
DATE_KEYS = {
    "HOJE": ("hoje (data do calendário, Brasília)", "today (calendar date, Brasília)"),
    "TODAY": ("= HOJE", "= HOJE"),
    "DU": ("último pregão B3 até hoje (hoje, se for pregão)", "last B3 session up to today (today if it is one)"),
    "ULTIMO_DU": ("= DU", "= DU"),
    "LAST_BD": ("= DU", "= DU"),
    "INICIO_MES": ("1º dia do mês corrente", "first calendar day of this month"),
    "MONTH_START": ("= INICIO_MES", "= INICIO_MES"),
    "PRIMEIRO_DU_MES": ("1º pregão do mês corrente", "first B3 session of this month"),
    "FIRST_BD_MONTH": ("= PRIMEIRO_DU_MES", "= PRIMEIRO_DU_MES"),
    "ULTIMO_DU_MES": ("último pregão do mês corrente (pode ser futuro)", "last B3 session of this month (may be ahead)"),
    "LAST_BD_MONTH": ("= ULTIMO_DU_MES", "= ULTIMO_DU_MES"),
    "ULTIMO_DU_MES_ANTERIOR": ("último pregão do mês anterior", "last B3 session of the previous month"),
    "LAST_BD_PREV_MONTH": ("= ULTIMO_DU_MES_ANTERIOR", "= ULTIMO_DU_MES_ANTERIOR"),
    "INICIO_TRI": ("1º dia do trimestre corrente", "first calendar day of this quarter"),
    "QUARTER_START": ("= INICIO_TRI", "= INICIO_TRI"),
    "INICIO_ANO": ("1º de janeiro do ano corrente", "January 1 of this year"),
    "YEAR_START": ("= INICIO_ANO", "= INICIO_ANO"),
    "PRIMEIRO_DU_ANO": ("1º pregão do ano corrente", "first B3 session of this year"),
    "FIRST_BD_YEAR": ("= PRIMEIRO_DU_ANO", "= PRIMEIRO_DU_ANO"),
    "ULTIMO_DU_ANO_ANTERIOR": ("último pregão do ano anterior", "last B3 session of the previous year"),
    "LAST_BD_PREV_YEAR": ("= ULTIMO_DU_ANO_ANTERIOR", "= ULTIMO_DU_ANO_ANTERIOR"),
    "ULTIMA_SEXTA": ("sexta-feira mais recente antes de hoje (data do calendário: pode ser feriado sem pregão)",
                     "most recent Friday before today (calendar date: may be a holiday without a session)"),
    "LAST_FRIDAY": ("= ULTIMA_SEXTA", "= ULTIMA_SEXTA"),
}
RESERVED = set(DATE_KEYS) | {"ARGV", "ARGC", "D"}

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ARGV_IDX = re.compile(r"\[(\d{1,2})\]")
_OFFSET = re.compile(r"([+-])(\d{1,3})")
_SET = re.compile(r"^(?:SET|DEF)\s+\$?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", re.I | re.S)
_FOREACH = re.compile(r"^(?:FOREACH|PARA)\s+\$?([A-Za-z_][A-Za-z0-9_]*)\s+(?:IN|EM)\s+(.+)$", re.I | re.S)
_EXPORT = re.compile(r"^(?:EXPORT|EXPORTAR)\s+(\S+)\s+(\S+)\s+(.+)$", re.I | re.S)
_WAIT = re.compile(r"^(?:WAIT|ESPERAR)\s+(\S+)\s*$", re.I)
_REF_LINE = re.compile(r"^L(\d{1,3})$")
_REF_FN = re.compile(r"^[A-Z][A-Z0-9]{0,11}$")
_FILE_BAD = re.compile(r"[^A-Za-z0-9_.\-]+")
_LIST_NAME = re.compile(r"^[^\s,()@$]{1,40}$")
NAME_RULE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,59}$")
RESERVED_NAMES = {"RUN", "HIST", "EDIT"}


class RoutineError(ValueError):
    pass


# ---------------------------------------------------------------- dates (B3 sessions)

def _session(d: date) -> bool:
    from .futures import is_trading_day
    return is_trading_day(d)


def _back_to_session(d: date) -> date:
    while not _session(d):
        d -= timedelta(days=1)
    return d


def _fwd_to_session(d: date) -> date:
    while not _session(d):
        d += timedelta(days=1)
    return d


def shift_sessions(d: date, n: int) -> date:
    """n B3 sessions from d (n < 0 backwards); from a non-session day, -1 is the session before it."""
    from .futures import add_trading_days
    return add_trading_days(d, n) if n else d


def date_values(today: str | date | None = None) -> dict[str, str]:
    """Every DATE_KEYS keyword as an ISO date, relative to `today` (default: today in Brasília)."""
    if today is None:
        from .salt import today_brt
        today = today_brt()
    d = date.fromisoformat(today) if isinstance(today, str) else today
    month1 = d.replace(day=1)
    next_month1 = (month1 + timedelta(days=32)).replace(day=1)
    q1 = d.replace(month=3 * ((d.month - 1) // 3) + 1, day=1)
    fri = d - timedelta(days=(d.weekday() - 4) % 7 or 7)
    v = {
        "HOJE": d, "DU": _back_to_session(d), "INICIO_MES": month1, "PRIMEIRO_DU_MES": _fwd_to_session(month1),
        "ULTIMO_DU_MES": _back_to_session(next_month1 - timedelta(days=1)),
        "ULTIMO_DU_MES_ANTERIOR": _back_to_session(month1 - timedelta(days=1)),
        "INICIO_TRI": q1, "INICIO_ANO": d.replace(month=1, day=1),
        "PRIMEIRO_DU_ANO": _fwd_to_session(d.replace(month=1, day=1)),
        "ULTIMO_DU_ANO_ANTERIOR": _back_to_session(date(d.year - 1, 12, 31)), "ULTIMA_SEXTA": fri,
    }
    alias = {"TODAY": "HOJE", "ULTIMO_DU": "DU", "LAST_BD": "DU", "MONTH_START": "INICIO_MES",
             "FIRST_BD_MONTH": "PRIMEIRO_DU_MES", "LAST_BD_MONTH": "ULTIMO_DU_MES",
             "LAST_BD_PREV_MONTH": "ULTIMO_DU_MES_ANTERIOR", "QUARTER_START": "INICIO_TRI", "YEAR_START": "INICIO_ANO",
             "FIRST_BD_YEAR": "PRIMEIRO_DU_ANO", "LAST_BD_PREV_YEAR": "ULTIMO_DU_ANO_ANTERIOR",
             "LAST_FRIDAY": "ULTIMA_SEXTA"}
    out = {k: x.isoformat() for k, x in v.items()}
    out.update({a: out[k] for a, k in alias.items()})
    assert set(out) == set(DATE_KEYS)
    return out


# ---------------------------------------------------------------- parse

def _lines(script) -> list[str]:
    if not isinstance(script, str):
        raise RoutineError("script deve ser texto / script must be text")
    if len(script) > MAX_SCRIPT_CHARS:
        raise RoutineError(f"script longo demais (máx. {MAX_SCRIPT_CHARS} caracteres) / script too long "
                           f"(max {MAX_SCRIPT_CHARS} characters)")
    lines = script.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > MAX_SCRIPT_LINES:
        raise RoutineError(f"script com mais de {MAX_SCRIPT_LINES} linhas / more than {MAX_SCRIPT_LINES} lines")
    return lines


def _err(errors: list, line: int, pt: str, en: str) -> None:
    e = {"line": line, "message": f"{pt} / {en}"}
    if e not in errors and len(errors) < MAX_ERRORS:
        errors.append(e)


def parse(script) -> tuple[list[dict], list[dict]]:
    """(statement tree, errors). Statements: {kind: cmd|set|foreach|export|wait, line (1-based), text, …};
    foreach carries a body. Errors: [{line, message}] (message bilingual). Structural checks only; names, arguments
    and lists are checked by expand()."""
    errors: list[dict] = []
    root: list[dict] = []
    stack: list[tuple[dict | None, list]] = [(None, root)]
    for i, raw in enumerate(_lines(script), 1):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if len(s) > MAX_LINE:
            _err(errors, i, f"linha longa demais (máx. {MAX_LINE})", f"line too long (max {MAX_LINE})")
            continue
        if any(ord(c) < 32 and c != "\t" for c in s):
            _err(errors, i, "caractere de controle na linha", "control character in the line")
            continue
        head = s.split(None, 1)[0].upper()
        kw = KEYWORDS.get(head)
        body = stack[-1][1]
        if kw == "SET":
            m = _SET.match(s)
            if not m:
                _err(errors, i, "use SET NOME = valor", "use SET NAME = value")
                continue
            name = m.group(1).upper()
            if name in RESERVED:
                _err(errors, i, f"${name} é reservado", f"${name} is reserved")
                continue
            body.append({"kind": "set", "line": i, "text": s, "name": name, "value": m.group(2).strip()})
        elif kw == "FOREACH":
            m = _FOREACH.match(s)
            if not m:
                _err(errors, i, "use FOREACH $T IN (A, B, @LISTA)", "use FOREACH $T IN (A, B, @LIST)")
                continue
            name, items = m.group(1).upper(), m.group(2).strip()
            if name in RESERVED:
                _err(errors, i, f"${name} é reservado", f"${name} is reserved")
            if items.startswith("("):
                if not items.endswith(")"):
                    _err(errors, i, "falta ')' na lista do FOREACH", "missing ')' in the FOREACH list")
                    continue
                items = items[1:-1]
            if len(stack) > MAX_DEPTH:
                _err(errors, i, f"no máximo {MAX_DEPTH} FOREACH aninhados", f"at most {MAX_DEPTH} nested FOREACH")
            node = {"kind": "foreach", "line": i, "text": s, "name": name, "items": items, "body": []}
            body.append(node)
            stack.append((node, node["body"]))
        elif kw == "END":
            if s.upper() not in ("END", "FIM", "END FOREACH", "ENDFOREACH"):
                _err(errors, i, "END não leva argumentos", "END takes no arguments")
            if len(stack) == 1:
                _err(errors, i, "END sem FOREACH", "END without FOREACH")
                continue
            node, b = stack.pop()
            if not b:
                _err(errors, node["line"], "FOREACH sem comandos", "FOREACH with an empty body")
        elif kw == "EXPORT":
            m = _EXPORT.match(s)
            if not m:
                _err(errors, i, "use EXPORT LAST CSV nome", "use EXPORT LAST CSV name")
                continue
            ref, fmt, name = m.group(1).upper(), m.group(2).upper(), m.group(3).strip()
            if fmt not in FORMATS:
                _err(errors, i, f"formato {fmt}: só CSV", f"format {fmt}: CSV only")
                continue
            if ref in ("ULTIMO", "ÚLTIMO"):
                ref = "LAST"
            if ref != "LAST" and not _REF_LINE.match(ref) and not _REF_FN.match(ref):
                _err(errors, i, "referência: LAST, L<linha> ou o código da função",
                     "reference: LAST, L<line> or the function code")
                continue
            body.append({"kind": "export", "line": i, "text": s, "ref": ref, "format": fmt, "name": name})
        elif kw == "WAIT":
            m = _WAIT.match(s)
            secs = None
            if m:
                try:
                    secs = float(m.group(1).replace(",", "."))
                except ValueError:
                    secs = None
            if secs is None or not (0 < secs <= MAX_WAIT):
                _err(errors, i, f"use WAIT <segundos>, de 0 a {MAX_WAIT:g}", f"use WAIT <seconds>, 0 to {MAX_WAIT:g}")
                continue
            body.append({"kind": "wait", "line": i, "text": s, "seconds": secs})
        else:
            if s.startswith(":"):
                _err(errors, i, "rotinas não alteram configurações (':')", "routines do not change settings (':')")
                continue
            body.append({"kind": "cmd", "line": i, "text": s})
    while len(stack) > 1:
        node, _ = stack.pop()
        _err(errors, node["line"], "FOREACH sem END", "FOREACH without END")
    # EXPORT L<n> must name an earlier command line
    cmd_lines = {st["line"] for st in _walk(root) if st["kind"] == "cmd"}
    for st in _walk(root):
        if st["kind"] == "export" and (m := _REF_LINE.match(st["ref"])):
            n = int(m.group(1))
            if n not in cmd_lines or n >= st["line"]:
                _err(errors, st["line"], f"L{n} não é uma linha de comando anterior", f"L{n} is not an earlier command line")
    errors.sort(key=lambda e: e["line"])
    return root, errors


def _walk(nodes):
    for n in nodes:
        yield n
        if n["kind"] == "foreach":
            yield from _walk(n["body"])


def list_refs(script) -> list[str]:
    """W list names ('@NAME', upper case) the FOREACH lines of a script name — the UI sends their tickers."""
    try:
        tree, _ = parse(script)
    except RoutineError:
        return []
    out = []
    for n in _walk(tree):
        if n["kind"] == "foreach":
            for it in n["items"].split(","):
                it = it.strip()
                if it.startswith("@") and it[1:].upper() not in out:
                    out.append(it[1:].upper())
    return out


# ---------------------------------------------------------------- expand

class _Ctx:
    def __init__(self, args, lists, dates, errors):
        self.vars: dict[str, str] = {}
        self.args, self.lists, self.dates, self.errors = args, lists, dates, errors
        self.steps: list[dict] = []
        self.wait = 0.0
        self.exports = 0
        self.export_names: dict[str, int] = {}  # file name (lower case) -> line of the EXPORT that first produced it
        self.missing_lists: list[str] = []
        self.ops = 0
        self.full = False

    def tick(self, line: int) -> bool:
        """Count one evaluated line; False (and the expansion stops with an error) past MAX_OPS."""
        self.ops += 1
        if self.ops > MAX_OPS:
            if not self.full:
                _err(self.errors, line, f"a rotina avalia mais de {MAX_OPS} linhas (voltas de laço demais)",
                     f"the routine evaluates more than {MAX_OPS} lines (too many loop passes)")
            self.full = True
            return False
        return True

    def sub(self, text: str, line: int) -> str | None:
        """Expand $… in text; None (and an error) when a name is unknown."""
        out, i, ok = [], 0, True
        while i < len(text):
            c = text[i]
            if c != "$":
                out.append(c)
                i += 1
                continue
            if text.startswith("$$", i):
                out.append("$")
                i += 2
                continue
            braced = text.startswith("${", i)
            j = i + 2 if braced else i + 1
            m = _NAME.match(text, j)
            if not m:
                out.append("$")
                i += 1
                continue
            name, k = m.group(0).upper(), m.end()
            val = None
            if name == "ARGV":
                a = _ARGV_IDX.match(text, k)
                if not a:
                    _err(self.errors, line, "use $ARGV[n]", "use $ARGV[n]")
                    ok = False
                else:
                    k = a.end()
                    n = int(a.group(1))
                    if n >= len(self.args):
                        _err(self.errors, line, f"$ARGV[{n}] não informado (a rotina recebeu {len(self.args)} argumento(s))",
                             f"$ARGV[{n}] missing (the routine got {len(self.args)} argument(s))")
                        ok = False
                    else:
                        val = self.args[n]
            elif name == "ARGC":
                val = str(len(self.args))
            elif name == "D":
                o = _OFFSET.match(text, k)
                if not o:
                    _err(self.errors, line, "use $D-1 ou $D+2 (pregões a partir de hoje)", "use $D-1 or $D+2 (B3 sessions from today)")
                    ok = False
                else:
                    k = o.end()
                    n = int(o.group(2)) * (-1 if o.group(1) == "-" else 1)
                    val = shift_sessions(date.fromisoformat(self.dates["HOJE"]), n).isoformat()
            elif name in self.dates:
                val = self.dates[name]
            elif name in self.vars:
                val = self.vars[name]
            else:
                _err(self.errors, line, f"variável ${name} não definida (use SET {name} = …)",
                     f"variable ${name} is not defined (use SET {name} = …)")
                ok = False
            if braced:
                if not text.startswith("}", k):
                    _err(self.errors, line, "falta '}' em ${…}", "missing '}' in ${…}")
                    ok = False
                else:
                    k += 1
            out.append(val or "")
            i = k
        return "".join(out) if ok else None

    def add(self, step: dict) -> bool:
        if len(self.steps) >= MAX_STEPS:
            if not self.full:
                _err(self.errors, step["line"], f"a rotina passa de {MAX_STEPS} passos (limite)",
                     f"the routine exceeds {MAX_STEPS} steps (limit)")
            self.full = True
            return False
        step["n"] = len(self.steps) + 1
        self.steps.append(step)
        return True


def _items(ctx: _Ctx, node: dict) -> list[str]:
    """The FOREACH items: each comma-separated part is substituted and split on commas again; a piece reading '@NAME'
    — typed, or coming from a variable or a run argument — becomes the tickers of that W list."""
    line = node["line"]
    out: list[str] = []
    for raw in node["items"].split(","):
        raw = raw.strip()
        if not raw:
            continue
        v = ctx.sub(raw, line)
        if v is None:
            continue
        for piece in v.split(","):
            piece = piece.strip()
            if not piece:
                continue
            if piece.startswith("@"):
                name = piece[1:].strip().upper()
                if not _LIST_NAME.match(name):
                    _err(ctx.errors, line, f"nome de lista inválido: {piece}", f"invalid list name: {piece}")
                    continue
                if name not in ctx.lists:
                    if name not in ctx.missing_lists:
                        ctx.missing_lists.append(name)
                    _err(ctx.errors, line, f"lista @{name} não existe no W", f"W list @{name} not found")
                    continue
                vals = ctx.lists[name]
            else:
                vals = [piece]
            for x in vals:
                x = str(x).strip()
                if len(x) > MAX_ARG_LEN:
                    _err(ctx.errors, line, f"item longo demais (máx. {MAX_ARG_LEN})", f"item too long (max {MAX_ARG_LEN})")
                    continue
                if x and x not in out:
                    out.append(x)
    if not out and not any(e["line"] == line for e in ctx.errors):
        _err(ctx.errors, line, "FOREACH sem itens", "FOREACH with no items")
    if len(out) > MAX_ITEMS:
        _err(ctx.errors, line, f"FOREACH com {len(out)} itens (máx. {MAX_ITEMS})", f"FOREACH with {len(out)} items (max {MAX_ITEMS})")
        return []
    return out


def _run(ctx: _Ctx, nodes: list[dict], loop: list[str], seen_cmd: list[bool]) -> None:
    for n in nodes:
        if ctx.full:
            return
        k, line = n["kind"], n["line"]
        if not ctx.tick(line):
            return
        if k == "set":
            v = ctx.sub(n["value"], line)
            if v is None:
                continue
            if len(v) > MAX_VALUE:
                _err(ctx.errors, line, f"valor longo demais (máx. {MAX_VALUE})", f"value too long (max {MAX_VALUE})")
                continue
            if n["name"] not in ctx.vars and len(ctx.vars) >= MAX_VARS:
                _err(ctx.errors, line, f"no máximo {MAX_VARS} variáveis", f"at most {MAX_VARS} variables")
                continue
            ctx.vars[n["name"]] = v
        elif k == "foreach":
            for it in _items(ctx, n):
                ctx.vars[n["name"]] = it
                _run(ctx, n["body"], [*loop, f"{n['name']}={it}"], seen_cmd)
                if ctx.full:
                    return
        elif k == "cmd":
            seen_cmd[0] = True  # even when it fails below: EXPORT LAST then reports nothing more
            v = ctx.sub(n["text"], line)
            if v is None:
                continue
            v = " ".join(v.split())
            if not v:
                _err(ctx.errors, line, "comando vazio após substituição", "empty command after substitution")
                continue
            if v.startswith(":"):
                _err(ctx.errors, line, "rotinas não alteram configurações (':')", "routines do not change settings (':')")
                continue
            if len(v) > MAX_LINE:
                _err(ctx.errors, line, f"comando longo demais após a substituição (máx. {MAX_LINE})",
                     f"command too long after substitution (max {MAX_LINE})")
                continue
            ctx.add({"kind": "cmd", "line": line, "src": n["text"], "text": v, "loop": " ".join(loop)})
        elif k == "export":
            if n["ref"] == "LAST" and not seen_cmd[0]:
                _err(ctx.errors, line, "EXPORT LAST antes de qualquer comando", "EXPORT LAST before any command")
                continue
            name = ctx.sub(n["name"], line)
            if name is None:
                continue
            if len(name) > MAX_LINE:
                _err(ctx.errors, line, f"nome de arquivo longo demais (máx. {MAX_LINE})", f"file name too long (max {MAX_LINE})")
                continue
            clean = _FILE_BAD.sub("_", name).strip("._-")[:80]
            if clean.lower().endswith(".csv"):
                clean = clean[:-4].rstrip("._-")
            if not clean:
                _err(ctx.errors, line, "nome de arquivo vazio", "empty file name")
                continue
            first = ctx.export_names.get(clean.lower())
            if first is not None:
                hint = "${T}"
                _err(ctx.errors, line, f"{clean}.csv já é exportado pela linha {first} — dentro de um FOREACH, ponha a "
                     f"variável no nome (ex.: {clean}_{hint})", f"{clean}.csv is already exported by line {first} — "
                     f"inside a FOREACH, put the variable in the name (e.g. {clean}_{hint})")
                continue
            ctx.export_names[clean.lower()] = line
            ctx.exports += 1
            if ctx.exports > MAX_EXPORTS:
                _err(ctx.errors, line, f"mais de {MAX_EXPORTS} exportações", f"more than {MAX_EXPORTS} exports")
                ctx.full = True
                return
            ctx.add({"kind": "export", "line": line, "src": n["text"], "text": f"EXPORT {n['ref']} CSV {clean}",
                     "ref": n["ref"], "format": n["format"], "name": clean, "loop": " ".join(loop)})
        elif k == "wait":
            ctx.wait += n["seconds"]
            if ctx.wait > MAX_TOTAL_WAIT:
                _err(ctx.errors, line, f"WAIT soma mais de {MAX_TOTAL_WAIT:g} s na rotina",
                     f"WAITs add up to more than {MAX_TOTAL_WAIT:g} s")
                ctx.full = True
                return
            ctx.add({"kind": "wait", "line": line, "src": n["text"], "text": f"WAIT {n['seconds']:g}",
                     "seconds": n["seconds"], "loop": " ".join(loop)})


def _clean_args(args) -> list[str]:
    if args in (None, ""):
        return []
    if isinstance(args, str):
        args = args.split()
    if not isinstance(args, list):
        raise RoutineError("args: lista de textos / list of strings")
    if len(args) > MAX_ARGS:
        raise RoutineError(f"no máximo {MAX_ARGS} argumentos / at most {MAX_ARGS} arguments")
    out = []
    for a in args:
        s = str(a).strip()
        if len(s) > MAX_ARG_LEN or any(ord(c) < 32 for c in s):
            raise RoutineError("argumento inválido / invalid argument")
        out.append(s)
    return out


def _clean_lists(lists) -> dict[str, list[str]]:
    if lists in (None, ""):
        return {}
    if not isinstance(lists, dict) or len(lists) > MAX_LISTS:
        raise RoutineError(f"lists: objeto {{NOME: [tickers]}} (até {MAX_LISTS}) / object {{NAME: [tickers]}} (up to {MAX_LISTS})")
    out = {}
    for k, v in lists.items():
        if not isinstance(v, list):
            raise RoutineError(f"lista {k}: lista de tickers / list of tickers")
        out[str(k).strip().lstrip("@").upper()] = [str(x).strip().upper() for x in v[:500] if str(x).strip()][:500]
    return out


def expand(script, args=None, lists=None, today: str | None = None) -> dict:
    """Parse and expand a routine. {ok, errors: [{line, message}], steps: [{n, line, kind, src, text, loop, …}],
    lists: the @names it reads, vars, dates, counts}. Never raises for script content (errors list them), only for
    malformed arguments (RoutineError)."""
    args_l = _clean_args(args)
    lists_d = _clean_lists(lists)
    try:
        tree, errors = parse(script)
    except RoutineError as e:
        return {"ok": False, "errors": [{"line": 0, "message": str(e)}], "steps": [], "lists": []}
    dates = date_values(today)
    ctx = _Ctx(args_l, lists_d, dates, errors)
    if not errors:
        _run(ctx, tree, [], [False])
    errors.sort(key=lambda e: e["line"])
    steps = ctx.steps if not errors else []
    return {"ok": not errors, "errors": errors, "steps": steps, "lists": list_refs(script),
            "missing_lists": ctx.missing_lists, "vars": ctx.vars,
            "dates": dates, "counts": {"steps": len(steps), "commands": sum(s["kind"] == "cmd" for s in steps),
                                       "exports": sum(s["kind"] == "export" for s in steps), "wait": ctx.wait},
            "limits": limits()}


def limits() -> dict:
    return {"script_lines": MAX_SCRIPT_LINES, "steps": MAX_STEPS, "items": MAX_ITEMS, "depth": MAX_DEPTH,
            "wait": MAX_WAIT, "total_wait": MAX_TOTAL_WAIT, "exports": MAX_EXPORTS, "args": MAX_ARGS}


# ---------------------------------------------------------------- storage

_ready: set[int] = set()


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS routine (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE, script TEXT NOT NULL,
          notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS routine_run (
          id INTEGER PRIMARY KEY AUTOINCREMENT, routine_id INTEGER, routine_name TEXT, args TEXT, script TEXT,
          status TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, steps_total INTEGER, steps_ok INTEGER,
          steps_error INTEGER, steps TEXT, exports TEXT, error TEXT);
        CREATE INDEX IF NOT EXISTS ix_routine_run_routine ON routine_run(routine_id, id);
        """)
        _ready.add(id(conn))
    return conn


def _name(x) -> str:
    """A saved routine's name: one command-bar token (RTN <name>, RTN RUN <name> args…), see NAME_RULE."""
    s = str(x or "").strip()
    if not s:
        raise RoutineError("informe o nome / name is required")
    if not NAME_RULE.match(s) or s.upper() in RESERVED_NAMES:
        raise RoutineError(f"nome inválido: uma palavra de até {MAX_NAME} caracteres começando por letra (letras sem "
                           f"acento, números, _ ou -; não RUN, HIST nem EDIT) / invalid name: one word of up to {MAX_NAME} "
                           f"characters starting with a letter (ASCII letters, digits, _ or -; not RUN, HIST or EDIT)")
    return s


def _label(x) -> str:
    """The name an unsaved script's run is recorded under: free text on one line, capped."""
    s = re.sub(r"\s+", " ", "".join(c if ord(c) >= 32 else " " for c in str(x or ""))).strip()[:MAX_NAME]
    return s or "(sem nome)"


def _int(x, what="id") -> int:
    try:
        v = int(x)
    except (TypeError, ValueError):
        raise RoutineError(f"{what} inválido / invalid {what}") from None
    if v <= 0:
        raise RoutineError(f"{what} inválido / invalid {what}")
    return v


def _routine(rid) -> dict:
    _db()
    r = store.one("SELECT * FROM routine WHERE id=?", (_int(rid),))
    if not r:
        raise LookupError(f"rotina {rid} não existe / routine {rid} not found")
    return r


def find(ref) -> dict:
    """A routine by id or by name (case-insensitive) — the hook the UI's runRoutine and W4-3 workflows use."""
    _db()
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        try:
            return _routine(ref)
        except LookupError:
            if isinstance(ref, int):
                raise
    key = str(ref or "").strip()
    r = store.one("SELECT * FROM routine WHERE name=?", (key,)) if key else None
    if not r:
        raise LookupError(f"rotina {ref} não existe / routine {ref} not found")
    return r


def _stale(started_at: str) -> bool:
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(started_at)
    except (TypeError, ValueError):
        return False
    return (datetime.now(timezone.utc) - t).total_seconds() > STALE_RUN_HOURS * 3600


def _run_row(r: dict, full: bool = False) -> dict:
    o = {k: r[k] for k in ("id", "routine_id", "routine_name", "status", "started_at", "ended_at", "steps_total",
                           "steps_ok", "steps_error", "error")}
    o["args"] = json.loads(r["args"] or "[]")
    o["exports"] = json.loads(r["exports"] or "[]")
    if o["status"] == "running" and _stale(r["started_at"]):
        o["status"] = "abandoned"
    if full:
        o["steps"] = json.loads(r["steps"] or "[]")
        o["script"] = r["script"]
    return o


def _summary(r: dict) -> dict:
    last = store.one("SELECT * FROM routine_run WHERE routine_id=? ORDER BY id DESC LIMIT 1", (r["id"],))
    tree_lines = sum(1 for x in (r["script"] or "").split("\n") if x.strip() and not x.strip().startswith("#"))
    return {"id": r["id"], "name": r["name"], "notes": r["notes"], "lines": tree_lines, "created_at": r["created_at"],
            "updated_at": r["updated_at"], "last_run": _run_row(last) if last else None}


def listing() -> dict:
    _db()
    items = [_summary(r) for r in store.rows("SELECT * FROM routine ORDER BY name COLLATE NOCASE")]
    return {"routines": items, "count": len(items), "limits": limits(),
            "dates": date_values(), "keywords": sorted(KEYWORDS), "date_keys": DATE_KEYS}


def detail(rid, runs: int = 20) -> dict:
    r = _routine(rid)
    out = _summary(r)
    out["script"] = r["script"]
    out["runs"] = [_run_row(x) for x in store.rows("SELECT * FROM routine_run WHERE routine_id=? ORDER BY id DESC LIMIT ?",
                                                   (r["id"], max(1, min(runs, 200))))]
    return out


def runs(routine_id: int = 0, limit: int = 50) -> dict:
    _db()
    lim = max(1, min(int(limit or 50), 500))
    if routine_id:
        rows = store.rows("SELECT * FROM routine_run WHERE routine_id=? ORDER BY id DESC LIMIT ?", (routine_id, lim))
    else:
        rows = store.rows("SELECT * FROM routine_run ORDER BY id DESC LIMIT ?", (lim,))
    if routine_id:
        total = store.one("SELECT COUNT(*) AS n FROM routine_run WHERE routine_id=?", (routine_id,))["n"]
    else:
        total = store.one("SELECT COUNT(*) AS n FROM routine_run")["n"]
    return {"runs": [_run_row(r) for r in rows], "count": len(rows), "total": total}


def run_detail(run_id) -> dict:
    _db()
    r = store.one("SELECT * FROM routine_run WHERE id=?", (_int(run_id),))
    if not r:
        raise LookupError(f"execução {run_id} não existe / run {run_id} not found")
    return _run_row(r, full=True)


def op(body) -> dict:
    """POST /api/rtn: {op: check, script, args?, lists?} | {op: save, id?, name, script, notes?} | {op: delete, id}."""
    if not isinstance(body, dict):
        raise RoutineError("corpo deve ser um objeto JSON / body must be a JSON object")
    kind = str(body.get("op") or "").lower()
    if kind == "check":
        script = body.get("script")
        if script is None and body.get("id") is not None:
            script = _routine(body["id"])["script"]
        return expand(script if script is not None else "", body.get("args"), body.get("lists"), body.get("today"))
    conn = _db()
    now = now_iso()
    if kind == "save":
        name = _name(body.get("name"))
        script = body.get("script")
        _lines(script)  # type and size caps
        notes = str(body.get("notes") or "").strip()[:MAX_NOTES] or None
        _, errors = parse(script)
        rid = body.get("id")
        clash = store.one("SELECT id FROM routine WHERE name=?", (name,))
        if rid:
            try:
                old = _routine(rid)
            except LookupError:
                raise LookupError(f"rotina {rid} foi excluída — salve como nova / routine {rid} was deleted — "
                                  f"save it as a new one") from None
            if clash and clash["id"] != old["id"]:
                raise RoutineError(f"já existe uma rotina {name} / a routine named {name} exists")
            with conn:
                conn.execute("UPDATE routine SET name=?, script=?, notes=?, updated_at=? WHERE id=?",
                             (name, script, notes, now, old["id"]))
            rid = old["id"]
        else:
            if clash:
                raise RoutineError(f"já existe uma rotina {name} / a routine named {name} exists")
            if store.one("SELECT COUNT(*) AS n FROM routine")["n"] >= MAX_ROUTINES:
                raise RoutineError(f"no máximo {MAX_ROUTINES} rotinas / at most {MAX_ROUTINES} routines")
            with conn:
                rid = conn.execute("INSERT INTO routine(name, script, notes, created_at, updated_at) VALUES (?,?,?,?,?)",
                                   (name, script, notes, now, now)).lastrowid
        return {"ok": True, "routine": detail(rid), "errors": errors}
    if kind == "delete":
        r = _routine(body.get("id"))
        with conn:
            conn.execute("DELETE FROM routine WHERE id=?", (r["id"],))
        return {"ok": True, "deleted": r["id"]}
    raise RoutineError("op ∈ check, save, delete")


def _clean_steps(steps) -> list[dict]:
    if steps in (None, ""):
        return []
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise RoutineError(f"steps: lista de até {MAX_STEPS} / list of up to {MAX_STEPS}")
    out = []
    for s in steps:
        if not isinstance(s, dict):
            raise RoutineError("steps: objetos / objects")
        status = str(s.get("status") or "pending")
        kind = str(s.get("kind") or "cmd")
        if status not in STEP_STATUS or kind not in STEP_KINDS:
            raise RoutineError(f"step: status ∈ {', '.join(STEP_STATUS)}, kind ∈ {', '.join(STEP_KINDS)}")
        ms = s.get("ms")
        try:
            ms = None if ms is None else max(0, min(int(ms), 86_400_000))
        except (TypeError, ValueError):
            ms = None
        line = s.get("line")
        o = {"n": _int(s.get("n") or len(out) + 1, "n"), "line": line if isinstance(line, int) and 0 <= line <= MAX_SCRIPT_LINES else 0,
             "kind": kind, "status": status, "text": str(s.get("text") or "")[:MAX_LINE], "ms": ms,
             "loop": str(s.get("loop") or "")[:200] or None, "error": str(s.get("error") or "")[:500] or None}
        if s.get("file"):
            o["file"] = str(s["file"])[:100]
        out.append(o)
    return out


def _clean_exports(x) -> list[str]:
    if x in (None, ""):
        return []
    if not isinstance(x, list) or len(x) > MAX_EXPORTS:
        raise RoutineError(f"exports: até {MAX_EXPORTS} nomes / up to {MAX_EXPORTS} names")
    return [str(f)[:100] for f in x]


def _prune(conn) -> None:
    n = store.one("SELECT COUNT(*) AS n FROM routine_run")["n"]
    if n > MAX_RUNS:
        conn.execute("DELETE FROM routine_run WHERE id IN (SELECT id FROM routine_run ORDER BY id LIMIT ?)", (n - MAX_RUNS,))


def run_op(body) -> dict:
    """POST /api/rtn/run: {op: start, routine_id?, name?, args?, script?} → {id};
    {op: finish, id, status: ok|error|stopped, steps: [{n, line, kind, text, status, ms, loop, error, file}],
    exports: [names], error?}; {op: delete, id}; {op: clear, routine_id?} (the whole history without one)."""
    if not isinstance(body, dict):
        raise RoutineError("corpo deve ser um objeto JSON / body must be a JSON object")
    kind = str(body.get("op") or "").lower()
    conn = _db()
    now = now_iso()
    if kind == "start":
        rid, name, script = None, None, body.get("script")
        r = None
        if body.get("routine_id"):
            try:
                r = _routine(body["routine_id"])
            except LookupError:
                if script is None:
                    raise
                # deleted meanwhile (another panel): the script that runs is recorded under the name sent
        if r:
            rid, name = r["id"], r["name"]
            script = r["script"] if script is None else script
        else:
            name = _label(body.get("name"))
        if script is None:
            script = ""
        _lines(script)
        args = _clean_args(body.get("args"))
        total = body.get("steps_total")
        total = int(total) if isinstance(total, int) and 0 <= total <= MAX_STEPS else None
        with conn:
            run_id = conn.execute(
                "INSERT INTO routine_run(routine_id, routine_name, args, script, status, started_at, steps_total) "
                "VALUES (?,?,?,?,?,?,?)",
                (rid, name, json.dumps(args, ensure_ascii=False), script, "running", now, total)).lastrowid
            _prune(conn)
        return {"ok": True, "id": run_id}
    if kind == "finish":
        r = store.one("SELECT * FROM routine_run WHERE id=?", (_int(body.get("id")),))
        if not r:
            raise LookupError("execução não existe / run not found")
        if r["status"] != "running":
            raise RoutineError("execução já encerrada / run already finished")
        status = str(body.get("status") or "")
        if status not in RUN_STATUS or status == "running":
            raise RoutineError("status ∈ ok, error, stopped")
        steps = _clean_steps(body.get("steps"))
        exports = _clean_exports(body.get("exports"))
        with conn:
            conn.execute(
                "UPDATE routine_run SET status=?, ended_at=?, steps_total=?, steps_ok=?, steps_error=?, steps=?, exports=?, "
                "error=? WHERE id=?",
                (status, now, len(steps), sum(s["status"] == "ok" for s in steps), sum(s["status"] == "error" for s in steps),
                 json.dumps(steps, ensure_ascii=False), json.dumps(exports, ensure_ascii=False),
                 str(body.get("error") or "")[:500] or None, r["id"]))
        return {"ok": True, "run": run_detail(r["id"])}
    if kind == "delete":
        rid = _int(body.get("id"))
        with conn:
            n = conn.execute("DELETE FROM routine_run WHERE id=?", (rid,)).rowcount
        return {"ok": True, "deleted": n}
    if kind == "clear":
        with conn:
            if body.get("routine_id"):
                n = conn.execute("DELETE FROM routine_run WHERE routine_id=?", (_int(body["routine_id"]),)).rowcount
            else:
                n = conn.execute("DELETE FROM routine_run").rowcount
        return {"ok": True, "deleted": n}
    raise RoutineError("op ∈ start, finish, delete, clear")


# ---------------------------------------------------------------- routes

def _q(q, k):
    return (q.get(k) or "").strip()


def h_list(q):
    """Saved routines (name, line count, last run), the limits, the grammar's keywords and today's date keywords."""
    return listing()


def h_detail(q, rid):
    """One routine: its script and its last runs. q: runs= how many runs (default 20, max 200)"""
    n = _q(q, "runs")
    return detail(rid, int(n) if n.isdigit() else 20)


def h_runs(q):
    """Run history, newest first. q: routine= routine id; limit= 1–500 (default 50)"""
    rid, lim = _q(q, "routine"), _q(q, "limit")
    return runs(int(rid) if rid.isdigit() else 0, int(lim) if lim.isdigit() else 50)


def h_run(q, run_id):
    """One run: arguments, the script that ran, per-step status and timing, exported files."""
    return run_detail(run_id)


ROUTES_GET = [(r"^/api/rtn$", h_list), (r"^/api/rtn/runs$", h_runs), (r"^/api/rtn/runs/(\d+)$", h_run),
              (r"^/api/rtn/(\d+)$", h_detail)]
ROUTES_POST = [(r"^/api/rtn$", lambda body: op(body)), (r"^/api/rtn/run$", lambda body: run_op(body))]
