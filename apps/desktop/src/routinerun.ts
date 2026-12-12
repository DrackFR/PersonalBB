// RTN routine runner (OB-4.4), client side. The worker (routines.py) owns the grammar: it parses a routine, expands
// variables, $ARGV, B3-calendar dates and FOREACH loops, and returns a flat list of steps (POST /api/rtn {op: check}).
// This module checks each expanded command against the command bar's parser and function registry, then runs the
// steps one after the other through injected dependencies — render a command and wait for its load, download a
// CSV export, wait — with per-step status and timing, a stop signal, a per-step timeout and the run recorded in the
// worker's history (POST /api/rtn/run). No DOM here (functions/routines.ts supplies the panel side), so the runner is
// testable in Node (tests/routines.test.ts). No code runs but terminal commands: settings (':'), shell words
// (LAYOUT, CLOSE…), RTN itself and the assistant's paid functions are refused at check time.
import { parse, registry } from "./command";
import type { Ctx, ExportData } from "./types";

export type StepKind = "cmd" | "export" | "wait";
export type StepStatus = "pending" | "running" | "ok" | "error" | "skipped" | "stopped";
export type RunStatus = "ok" | "error" | "stopped" | "invalid";

export interface Step {
  n: number;
  line: number;
  kind: StepKind;
  src: string;
  text: string;
  loop: string;
  ref?: string;
  format?: string;
  name?: string;
  seconds?: number;
}

export interface LineError { line: number; message: string }

export interface Expansion {
  ok: boolean;
  errors: LineError[];
  steps: Step[];
  lists: string[];
  /** '@NAME' lists the expansion needed but was not sent (named through a variable or an argument) */
  missing_lists?: string[];
  vars?: Record<string, string>;
  dates?: Record<string, string>;
  counts?: { steps: number; commands: number; exports: number; wait: number };
}

export interface StepState extends Step {
  status: StepStatus;
  ms?: number;
  error?: string;
  /** exported file (EXPORT steps) */
  file?: string;
  /** the parsed command (cmd steps) */
  ctx?: Ctx;
}

/** What rendering one command produced: its CSV exporter (if the function offers one) or an error message. */
export interface Rendered { exporter?: (() => ExportData) | null; error?: string | null }

export interface RunDeps {
  /** POST /api/rtn {op: check, script, args, lists}. */
  check(script: string, args: string[], lists: Record<string, string[]>): Promise<Expansion>;
  /** W list tickers by name (W '@NAME'); a missing list is left out (the worker reports it with its line). */
  lists(names: string[]): Record<string, string[]>;
  /** Render a command and resolve once it has loaded; reject or return {error} on failure. Must honour `signal`. */
  render(step: StepState, ctx: Ctx, signal: AbortSignal): Promise<Rendered>;
  /** Download a CSV through the terminal's export path (ui.downloadCsv). */
  download(data: ExportData, meta: string[]): void;
  /** History: returns the run id, or null when the worker could not record it (the run goes on). */
  start(info: { routineId?: number; name?: string; script: string; args: string[]; total: number }): Promise<number | null>;
  finish(id: number, payload: { status: Exclude<RunStatus, "invalid">; steps: HistoryStep[]; exports: string[]; error?: string }): Promise<void>;
  sleep(ms: number, signal: AbortSignal): Promise<void>;
  now(): number;
  onUpdate?(steps: StepState[], status: RunStatus | "running"): void;
}

export interface RunOptions {
  routineId?: number;
  name?: string;
  script: string;
  args?: string[];
  signal?: AbortSignal;
  /** stop at the first failed step (default: go on and report it) */
  stopOnError?: boolean;
  /** per command, ms (default STEP_TIMEOUT_MS) */
  stepTimeoutMs?: number;
  /** refuse to run when the history cannot record the start (the W4-3 hook: every run it makes is recorded) */
  requireHistory?: boolean;
}

export interface RunResult {
  runId: number | null;
  status: RunStatus;
  errors: LineError[];
  steps: StepState[];
  exports: string[];
  /** why the history could not record the run (runId null) */
  historyError?: string;
}

export const STEP_TIMEOUT_MS = 90_000;
/** Functions a routine may not call: itself (recursion) and the assistant (each call is billed to the user's key). */
export const BLOCKED = new Set(["RTN", "ASK", "SEAR"]);
const msg = (pt: string, en: string) => `${pt} / ${en}`;
const errText = (e: unknown) => String((e as Error)?.message ?? e);
const isAbort = (e: unknown) => (e as Error)?.name === "AbortError";

/** '@NAME' W lists named in FOREACH lines (upper case) — the same rule as routines.list_refs: only FOREACH items,
 *  so a command such as 'ERN @LIST' keeps its own '@' meaning. */
export function listRefs(script: string): string[] {
  const out: string[] = [];
  for (const raw of script.split(/\r\n|\r|\n/)) {
    const m = /^\s*(?:FOREACH|PARA)\s+\$?[A-Za-z_]\w*\s+(?:IN|EM)\s+(.+)$/i.exec(raw);
    if (!m) continue;
    let items = m[1].trim();
    if (items.startsWith("(") && items.endsWith(")")) items = items.slice(1, -1);
    for (const it of items.split(",")) {
      const s = it.trim();
      if (s.startsWith("@") && s.length > 1 && !out.includes(s.slice(1).toUpperCase())) out.push(s.slice(1).toUpperCase());
    }
  }
  return out;
}

/** Check every expanded step against the command parser and the registry; errors carry the source line. Fills
 *  step.ctx for the commands. */
export function checkSteps(steps: StepState[]): LineError[] {
  const errors: LineError[] = [];
  const add = (line: number, m: string) => {
    if (!errors.some((e) => e.line === line && e.message === m)) errors.push({ line, message: m });
  };
  const seenFns = new Set<string>();
  for (const s of steps) {
    if (s.kind === "export") {
      const ref = s.ref ?? "LAST";
      if (ref !== "LAST" && !/^L\d+$/.test(ref) && !seenFns.has(ref)) {
        add(s.line, msg(`EXPORT ${ref}: nenhum comando ${ref} antes desta linha`, `EXPORT ${ref}: no ${ref} command before this line`));
      }
      continue;
    }
    if (s.kind !== "cmd") continue;
    const p = parse(s.text);
    if (p.kind === "setting") { add(s.line, msg("rotinas não alteram configurações (':')", "routines do not change settings (':')")); continue; }
    if (p.kind === "shell") { add(s.line, msg(`${p.name} age nas janelas e não roda em rotinas`, `${p.name} acts on the windows and does not run in routines`)); continue; }
    if (p.kind === "error") { add(s.line, p.message || msg("comando inválido", "invalid command")); continue; }
    const fn = p.ctx.fn;
    if (BLOCKED.has(fn)) {
      add(s.line, fn === "RTN" ? msg("uma rotina não chama RTN", "a routine does not call RTN")
        : msg(`${fn} usa o assistente (pago) e não roda em rotinas`, `${fn} uses the (paid) assistant and does not run in routines`));
      continue;
    }
    const def = registry.get(fn);
    if (!def) { add(s.line, msg(`função desconhecida: ${fn}`, `unknown function: ${fn}`)); continue; }
    if (def.needsSecurity && !p.ctx.security) { add(s.line, msg(`${fn} precisa de um ativo (ex.: PETR4 ${fn})`, `${fn} needs a security (e.g. PETR4 ${fn})`)); continue; }
    s.ctx = p.ctx;
    seenFns.add(fn);
  }
  return errors.sort((a, b) => a.line - b.line);
}

/** A command an output card's function asks to open (View.run): null when it may open in a new panel, else why
 *  not. Never while a routine runs (a function such as SCREEN.OPEN calls run() from its render: the routine would open
 *  main-window panels outside the runner), never without a user gesture, and never what a routine may not run. */
export function cardRunRefusal(text: string, busy: boolean, userActive: boolean): string | null {
  if (busy) return msg("uma saída de rotina não abre painéis enquanto a rotina roda — use Abrir ▸ depois",
                       "a routine output does not open panels while the routine runs — use Open ▸ afterwards");
  if (!userActive) return msg("uma saída de rotina só abre painéis com um clique", "a routine output opens panels only on a click");
  const p = parse(text);
  if (p.kind === "setting") return msg("rotinas não alteram configurações (':')", "routines do not change settings (':')");
  if (p.kind === "shell") return msg(`${p.name} age nas janelas`, `${p.name} acts on the windows`);
  if (p.kind === "error") return p.message || msg("comando inválido", "invalid command");
  if (BLOCKED.has(p.ctx.fn)) return msg(`${p.ctx.fn} não abre a partir de uma rotina`, `${p.ctx.fn} does not open from a routine`);
  return null;
}

/** A routine name as it may appear in a CSV comment line or a message: one line, no control characters, capped. */
export function cleanLabel(name: string | undefined): string {
  return (name ?? "").replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 60);
}

/** Expand (worker) and check (registry) a routine without running it. A W list named through a variable or an
 *  argument ('FOREACH $T IN ($ARGV[0])' with '@PRINCIPAL') is only known after the expansion: the worker returns it in
 *  missing_lists and the check runs once more with its tickers. */
export async function validate(deps: Pick<RunDeps, "check" | "lists">, script: string, args: string[] = []): Promise<Omit<Expansion, "steps"> & { steps: StepState[] }> {
  const sent = deps.lists(listRefs(script));
  let exp = await deps.check(script, args, sent);
  const more = (exp.missing_lists ?? []).filter((x) => !(x in sent));
  if (!exp.ok && more.length) {
    const extra = deps.lists(more);
    if (Object.keys(extra).length) exp = await deps.check(script, args, { ...sent, ...extra });
  }
  const steps: StepState[] = (exp.steps ?? []).map((s) => ({ ...s, status: "pending" as StepStatus }));
  const errors = exp.ok ? checkSteps(steps) : exp.errors;
  return { ...exp, ok: !errors.length, errors, steps: errors.length ? [] : steps };
}

interface Output { n: number; fn: string; ok: boolean; exporter?: (() => ExportData) | null }

function withTimeout<T>(p: Promise<T>, ms: number, ctl: AbortController): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const t = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error(msg(`tempo esgotado (${Math.round(ms / 1000)} s)`, `timed out (${Math.round(ms / 1000)} s)`)));
      ctl.abort();  // after the reject: the race reports the timeout, not the render's AbortError
    }, ms);
  });
  return Promise.race([p, t]).finally(() => clearTimeout(timer));
}

/** Run a routine: validate, record the start, run each step in order, record the end. Never throws for a step's
 *  failure (it is reported in the result); throws only when the worker cannot expand the routine at all. */
export async function runRoutineWith(deps: RunDeps, opts: RunOptions): Promise<RunResult> {
  const args = opts.args ?? [];
  const signal = opts.signal ?? new AbortController().signal;
  const v = await validate(deps, opts.script, args);
  if (!v.ok) {
    deps.onUpdate?.([], "invalid");
    return { runId: null, status: "invalid", errors: v.errors, steps: [], exports: [] };
  }
  const steps = v.steps;
  const exports: string[] = [];
  const label = cleanLabel(opts.name);
  let runId: number | null = null;
  let historyError: string | undefined;
  try {
    runId = await deps.start({ routineId: opts.routineId, name: label || undefined, script: opts.script, args, total: steps.length });
  } catch (e) {
    runId = null;  // history unavailable: the panel's run goes on and says it was not recorded
    historyError = errText(e).slice(0, 300);
  }
  if (runId === null && opts.requireHistory) {
    const message = msg(`o histórico não registrou a execução — nada rodou (${historyError ?? "sem id"})`,
                        `the history did not record the run — nothing ran (${historyError ?? "no id"})`);
    deps.onUpdate?.([], "invalid");
    return { runId: null, status: "invalid", errors: [{ line: 0, message }], steps: [], exports: [], historyError };
  }
  const update = () => deps.onUpdate?.(steps, "running");
  update();
  const byLine = new Map<number, Output>();
  const byFn = new Map<string, Output>();
  let last: Output | undefined;
  let failed = false;
  let stopped = false;
  for (const s of steps) {
    if (signal.aborted) { stopped = true; break; }
    if (failed && opts.stopOnError) break;
    s.status = "running";
    update();
    const t0 = deps.now();
    try {
      if (s.kind === "cmd") {
        const ctl = new AbortController();
        const onAbort = () => ctl.abort();
        signal.addEventListener("abort", onAbort, { once: true });
        try {
          const r = await withTimeout(deps.render(s, s.ctx!, ctl.signal), opts.stepTimeoutMs ?? STEP_TIMEOUT_MS, ctl);
          const out: Output = { n: s.n, fn: s.ctx!.fn, ok: !r?.error, exporter: r?.exporter ?? null };
          byLine.set(s.line, out);
          byFn.set(out.fn, out);
          last = out;
          if (r?.error) throw new Error(r.error);
        } catch (e) {
          if (!byLine.has(s.line) || byLine.get(s.line)!.n !== s.n) {
            const out: Output = { n: s.n, fn: s.ctx!.fn, ok: false };
            byLine.set(s.line, out);
            byFn.set(out.fn, out);
            last = out;
          }
          throw e;
        } finally {
          signal.removeEventListener("abort", onAbort);
        }
      } else if (s.kind === "export") {
        const ref = s.ref ?? "LAST";
        const m = /^L(\d+)$/.exec(ref);
        const src = ref === "LAST" ? last : m ? byLine.get(Number(m[1])) : byFn.get(ref);
        if (!src) throw new Error(msg(`nada para exportar (${ref} ainda não rodou)`, `nothing to export (${ref} has not run)`));
        if (!src.ok) throw new Error(msg(`o passo ${src.n} (${ref}) falhou: nada para exportar`, `step ${src.n} (${ref}) failed: nothing to export`));
        if (!src.exporter) throw new Error(msg(`${src.fn} não oferece exportação CSV`, `${src.fn} has no CSV export`));
        const data = src.exporter();
        const file = `${s.name}.csv`;
        deps.download({ ...data, name: s.name! }, [`PersonalBB RTN ${label}`.trim(), `${src.fn} (passo ${src.n})`, `exportado ${new Date(deps.now()).toISOString()}`]);
        s.file = file;
        exports.push(file);
      } else {
        await deps.sleep(Math.round((s.seconds ?? 0) * 1000), signal);
      }
      s.status = "ok";
    } catch (e) {
      if (signal.aborted && (isAbort(e) || s.kind === "wait" || s.kind === "cmd")) {
        s.status = "stopped";
        stopped = true;
      } else {
        s.status = "error";
        s.error = errText(e).slice(0, 500);
        failed = true;
      }
    }
    s.ms = Math.max(0, Math.round(deps.now() - t0));
    update();
    if (stopped) break;
  }
  for (const s of steps) if (s.status === "pending") s.status = stopped ? "stopped" : "skipped";
  const status: RunResult["status"] = stopped ? "stopped" : failed ? "error" : "ok";
  if (runId !== null) {
    try {
      await deps.finish(runId, { status, steps: historySteps(steps), exports });
    } catch {
      /* the run happened; only its record is incomplete (shown as abandoned later) */
    }
  }
  deps.onUpdate?.(steps, status);
  return { runId, status, errors: [], steps, exports, historyError };
}

/** The step fields the worker keeps in the history (routines.run_op finish). */
export interface HistoryStep {
  n: number; line: number; kind: StepKind; text: string; status: StepStatus; ms: number | null; loop: string | null;
  error: string | null; file: string | null;
}
export function historySteps(steps: StepState[]): HistoryStep[] {
  return steps.map((s) => ({ n: s.n, line: s.line, kind: s.kind, text: s.text, status: s.status, ms: s.ms ?? null,
                             loop: s.loop || null, error: s.error ?? null, file: s.file ?? null }));
}
