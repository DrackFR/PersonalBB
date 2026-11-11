// RTN (OB-4.4): command routines — edit, validate, run and browse the history of scripts of terminal commands.
// Worker: routines.py (/api/rtn: grammar, expansion on the B3 calendar, storage, run history). Runner: ../routinerun.ts
// (checks each expanded command against the registry and runs the steps in order). Here: the panel, and the panel
// side of the runner — each command renders in an output card of this panel (a View of its own, like a panel tab),
// the runner waits for its load (render promise, then no aria-busy skeleton left), takes its CSV exporter for EXPORT
// and its error state. Only the last LIVE_CARDS outputs stay live; older ones are disposed (their exporters kept)
// and can be reopened. A routine never runs on its own when a panel or workspace is restored: RTN RUN <name> opens
// it ready to run, the user presses Executar. runRoutine() is the hook for W4-3 workflows.
import "./routines.css";
import { api, post, qs } from "../api";
import { ctxToCommand, register, registry } from "../command";
import { dateTime, t } from "../format";
import { load, save } from "../state";
import type { Ctx, ExportData, StatusInfo, View } from "../types";
import { downloadCsv, el, fill, showError, toast } from "../ui";
import { resolveListId, watchListTickers } from "./launchpad";
import { cardRunRefusal, runRoutineWith, validate, type Expansion, type LineError, type Rendered, type RunDeps, type RunResult,
         type RunStatus, type StepState } from "../routinerun";

const LIVE_CARDS = 3;
const errMsg = (e: unknown) => String((e as Error)?.message ?? e);
const sleep = (ms: number, signal: AbortSignal) => new Promise<void>((resolve, reject) => {
  if (signal.aborted) return reject(new DOMException("aborted", "AbortError"));
  const id = setTimeout(() => { signal.removeEventListener("abort", stop); resolve(); }, ms);
  const stop = () => { clearTimeout(id); reject(new DOMException("aborted", "AbortError")); };
  signal.addEventListener("abort", stop, { once: true });
});

interface RoutineRow {
  id: number; name: string; notes: string | null; lines: number; updated_at: string;
  last_run: RunRow | null; script?: string; runs?: RunRow[];
}
interface RunRow {
  id: number; routine_id: number | null; routine_name: string | null; status: string; started_at: string; ended_at: string | null;
  steps_total: number | null; steps_ok: number | null; steps_error: number | null; args: string[]; exports: string[];
  error: string | null; steps?: StepState[]; script?: string;
}

const STATUS: Record<string, [string, string]> = {
  pending: ["aguardando", "pending"], running: ["rodando", "running"], ok: ["ok", "ok"], error: ["erro", "error"],
  skipped: ["pulado", "skipped"], stopped: ["parado", "stopped"], invalid: ["inválida", "invalid"], abandoned: ["abandonada", "abandoned"],
};
const BADGE: Record<string, string> = { ok: "ok", error: "error", invalid: "error", running: "info" };
const stBadge = (s: string) => el("span", { class: `badge rtn-st rtn-st-${s} ${BADGE[s] ?? ""}`.trim() }, STATUS[s] ? t(...STATUS[s]) : s);
const dur = (a: string, b: string | null) => {
  if (!b) return "—";
  const ms = Date.parse(b) - Date.parse(a);
  return Number.isFinite(ms) ? fmtMs(ms) : "—";
};
const fmtMs = (ms: number | null | undefined) => (ms == null ? "—" : ms < 1000 ? `${ms} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`);

// ------------------------------------------------------------------ output cards (the panel side of the runner)

/** Where a run's command outputs render: a list of cards, the last LIVE_CARDS of them live. */
class OutputHost {
  readonly el = el("div", { class: "rtn-outs" });
  private live: { dispose(): void; card: HTMLElement; reopen(): void }[] = [];
  /** a routine is running in this host: its outputs may not open panels (see cardRunRefusal) */
  private busyRun = false;
  private warned = false;
  constructor(readonly panelId: number, private openTab?: (ctx: Ctx) => void) {}

  get busy() { return this.busyRun; }
  set busy(b: boolean) { this.busyRun = b; this.warned = false; }

  /** View.run of an output card: a function asking to open a command (a row click, or SCREEN.OPEN on its own). */
  private openFromCard(cmd: string) {
    const ua = (navigator as Navigator & { userActivation?: { isActive: boolean } }).userActivation;
    const why = cardRunRefusal(cmd, this.busyRun, ua ? ua.isActive : true);
    if (!why) return openCommand(cmd, undefined, this.openTab);
    if (!this.warned) toast(why, 5000);
    this.warned = true;
  }

  clear() {
    this.live.forEach((c) => c.dispose());
    this.live = [];
    this.el.replaceChildren();
  }

  /** Render `ctx` in a new card; resolves once it has loaded. */
  async render(step: StepState, ctx: Ctx, signal: AbortSignal): Promise<Rendered> {
    const def = registry.get(ctx.fn);
    if (!def) return { error: t(`função desconhecida: ${ctx.fn}`, `unknown function: ${ctx.fn}`) };
    const sub = el("span", { class: "rtn-osub" });
    const stat = el("div", { class: "rtn-ostat" });
    const tool = el("div", { class: "ptool" });
    const body = el("div", { class: "pbody rtn-obody" });
    const cmd = ctxToCommand(ctx);
    const head = el("div", { class: "rtn-ohead" },
      el("b", {}, `${step.n}`), el("span", { class: "rtn-oline" }, `L${step.line}`), el("span", { class: "rtn-ocmd" }, cmd), sub,
      step.loop ? el("span", { class: "rtn-oloop" }, step.loop) : null,
      el("button", { class: "btn sm", title: t("Abrir este comando em um novo painel", "Open this command in a new panel"),
                     onclick: () => openCommand(cmd, ctx, this.openTab) }, t("Abrir ▸", "Open ▸")));
    const card = el("section", { class: "rtn-card" }, head, tool, body, stat);
    this.el.append(card);
    card.scrollIntoView?.({ block: "nearest" });

    let exporter: (() => ExportData) | null = null;
    let badge: StatusInfo["badge"];
    let ctl = new AbortController();
    let disposers: (() => void)[] = [];
    const dispose = () => {
      ctl.abort();
      disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
      disposers = [];
    };
    const onStepAbort = () => ctl.abort();
    signal.addEventListener("abort", onStepAbort, { once: true });
    const mount = (c: Ctx) => {
      dispose();
      ctl = new AbortController();
      const view: View = {
        panelId: this.panelId, ctx: c, body, tool, signal: ctl.signal,
        status: (s) => {
          badge = s.badge;
          stat.textContent = [s.source && `${t("fonte", "source")} ${s.source}`, s.ingested && `${t("ingerido", "ingested")} ${dateTime(s.ingested)}`, s.base, s.badgeText ?? s.badge]
            .filter(Boolean).join(" · ");
        },
        subtitle: (s) => { sub.textContent = s; },
        run: (x) => this.openFromCard(x),
        retail: (tails) => { void mount({ ...c, tails }); },
        link: () => toast(t("Saída de rotina não tem grupo de vínculo — use Abrir ▸", "A routine output has no link group — use Open ▸")),
        setExport: (fn) => { exporter = fn; },
        onDispose: (fn) => { disposers.push(fn); },
      };
      return Promise.resolve(def.render(view));
    };
    const entry = {
      card,
      dispose: () => {
        dispose();
        body.replaceChildren(el("div", { class: "rtn-gone" }, t("Saída liberada para poupar memória.", "Output released to save memory."), " ",
          el("button", { class: "btn sm", onclick: () => { entry.reopen(); } }, t("Reabrir", "Reopen"))));
      },
      reopen: () => {
        void mount(ctx).catch((e) => { if ((e as Error)?.name !== "AbortError") body.replaceChildren(el("div", { class: "err" }, errMsg(e))); });
      },
    };
    this.live.push(entry);
    while (this.live.length > LIVE_CARDS) this.live.shift()!.dispose();
    try {
      await mount(ctx);
      await idle(body, signal);
    } catch (e) {
      if ((e as Error)?.name === "AbortError") throw e;
      body.replaceChildren(el("div", { class: "err" }, errMsg(e)));
      return { exporter, error: errMsg(e) };
    } finally {
      signal.removeEventListener("abort", onStepAbort);
    }
    const err = body.querySelector(".err");
    if (badge === "error" || err) {
      card.classList.add("rtn-card-err");
      return { exporter, error: (err?.textContent ?? "").replace(/\s+/g, " ").trim().slice(0, 300) || t("erro", "error") };
    }
    return { exporter };
  }
}

/** Resolves when the output no longer shows a loading skeleton (functions that load after render() returns). */
function idle(body: HTMLElement, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (signal.aborted) return reject(new DOMException("aborted", "AbortError"));
      if (!body.querySelector('[aria-busy="true"]')) return resolve();
      setTimeout(tick, 150);
    };
    tick();
  });
}

/** Open a command in a new panel of the main window (the shell's open-panel event, shared with ASK); in a popped-out
 *  window, a tab of this panel. */
function openCommand(cmd: string, ctx?: Ctx, openTab?: (ctx: Ctx) => void) {
  const d: { command: string; where: "new"; avoid: number[]; handled?: boolean } = { command: cmd, where: "new", avoid: [] };
  window.dispatchEvent(new CustomEvent("pbb:ask-open", { detail: d }));  // functions/ai.ts ASK_OPEN_EVENT, main.ts listener
  if (d.handled) return;
  if (ctx && openTab) openTab(ctx);
  else toast(t(`Digite ${cmd} na barra de comando`, `Type ${cmd} in the command bar`));
}

// ------------------------------------------------------------------ dependencies and the hook

function lists(names: string[]): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const n of names) if (resolveListId(n)) out[n] = watchListTickers(n);
  return out;
}

const check = (script: string, args: string[], ls: Record<string, string[]>) =>
  post<Expansion>("/api/rtn", { op: "check", script, args, lists: ls });

function deps(host: OutputHost, onUpdate?: RunDeps["onUpdate"]): RunDeps {
  return {
    check, lists,
    render: (step, ctx, signal) => host.render(step, ctx, signal),
    download: (data, meta) => downloadCsv(data, meta),
    // the name goes along with the id: a routine deleted meanwhile is recorded under it (routines.run_op start)
    start: async (info) => (await post<{ id: number }>("/api/rtn/run", { op: "start", routine_id: info.routineId, name: info.name,
                                                                      script: info.script, args: info.args, steps_total: info.total })).id,
    finish: async (id, p) => { await post("/api/rtn/run", { op: "finish", id, ...p }); },
    sleep, now: () => Date.now(), onUpdate,
  };
}

export interface RoutineRunRequest {
  /** a saved routine, by id or name (case-insensitive) … */
  id?: number;
  name?: string;
  /** … or a script to run as is (recorded in the history under `name`) */
  script?: string;
  args?: string[];
  /** where the command outputs render (default: a detached element) */
  host?: HTMLElement;
  signal?: AbortSignal;
  stopOnError?: boolean;
  onUpdate?: (steps: StepState[], status: RunStatus | "running") => void;
}

/** Run a routine and resolve with its result (status ok / error / stopped / invalid, per-step states, exported files).
 *  The hook for W4-3 workflows: same checks, caps and history as the RTN panel, and every run it makes is recorded —
 *  when the history cannot record the start, nothing runs (status invalid). The name of a script run is cleaned to
 *  one line (routinerun.cleanLabel) before it reaches the history or a CSV. */
export async function runRoutine(req: RoutineRunRequest): Promise<RunResult> {
  let { id, name, script } = req;
  if (script === undefined) {
    if (!id && name) {
      const all = await api<{ routines: RoutineRow[] }>("/api/rtn");
      id = all.routines.find((r) => r.name.toUpperCase() === name!.toUpperCase())?.id;
      if (!id) throw new Error(t(`rotina ${name} não existe`, `routine ${name} not found`));
    }
    if (!id) throw new Error(t("informe a rotina", "routine required"));
    const r = await api<RoutineRow>(`/api/rtn/${id}?${qs({ runs: 1 })}`);
    script = r.script ?? "";
    name = r.name;
  }
  const host = new OutputHost(-1);
  req.host?.append(host.el);
  host.busy = true;
  try {
    return await runRoutineWith(deps(host, req.onUpdate), { routineId: id, name, script, args: req.args ?? [], signal: req.signal,
                                                            stopOnError: req.stopOnError, requireHistory: true });
  } finally {
    host.busy = false;
  }
}

// ------------------------------------------------------------------ panel state kept across re-renders

interface LiveRun {
  name: string;
  routineId?: number;
  args: string[];
  steps: StepState[];
  status: RunStatus | "running" | "idle";
  errors: LineError[];
  ctl: AbortController | null;
  host: OutputHost;
  runId: number | null;
  exports: string[];
  started: number;
  /** the RTN render currently showing this run; a panel that moves on to another function stops it */
  view: object | null;
  /** repaints the RTN render currently showing this run (full = the whole run tab) */
  repaint?: (full: boolean) => void;
}
const liveRuns = new Map<number, LiveRun>();

const HELP_PT = "Rotinas de comandos: um roteiro de comandos do terminal, um por linha, executado em sequência, com histórico. " +
  "Gramática — '# comentário' só no início da linha (um '#' no meio do comando faz parte dele); 'SET NOME = valor' (ou DEF) define $NOME; " +
  "$NOME ou ${NOME} usam a variável; $ARGV[0], $ARGV[1]… são os argumentos da execução (campo Argumentos ou RTN RUN nome arg1 arg2), $ARGC a quantidade; " +
  "datas no calendário de pregões da B3 (ISO, AAAA-MM-DD): $HOJE/$TODAY, $DU (último pregão até hoje), $D-1, $D+5 (pregões a partir de hoje), " +
  "$INICIO_MES, $PRIMEIRO_DU_MES, $ULTIMO_DU_MES (do mês corrente), $ULTIMO_DU_MES_ANTERIOR, $INICIO_TRI, $INICIO_ANO, $PRIMEIRO_DU_ANO, " +
  "$ULTIMO_DU_ANO_ANTERIOR, $ULTIMA_SEXTA (sexta-feira do calendário, mesmo feriado); '$$' é um '$' literal. 'FOREACH $T IN (PETR4, VALE3, @LISTA)' … 'END' (ou PARA … EM … FIM) repete o bloco: " +
  "@LISTA expande os tickers da lista do W (também quando vem de uma variável ou argumento: RTN RUN nome @PRINCIPAL), $VAR com vírgulas vira vários itens; até 3 níveis. 'EXPORT LAST CSV nome_${T}_$HOJE' baixa o CSV da saída anterior " +
  "pelo mesmo caminho do botão Exportar dos painéis (LAST = último comando; L12 = última saída da linha 12; FA = última saída da função FA); dois EXPORT não podem dar o mesmo nome de arquivo — dentro de um FOREACH, ponha a variável no nome. " +
  "'WAIT 5' pausa (até 60 s por linha, 300 s por rotina). Qualquer outra linha é um comando como na barra (PETR4 FA, CALC …, SERIES …, ERN @LISTA). " +
  "Palavras em português também valem: DEF, PARA $T EM (…) … FIM, EXPORTAR ULTIMO CSV nome, ESPERAR 5. " +
  "Não rodam em rotinas: configurações (':'), comandos de janela (LAYOUT, CLOSE…), RTN e as funções do assistente (ASK, SEAR). " +
  "Limites: 400 linhas, 300 passos expandidos, 5000 linhas avaliadas (voltas de laço incluídas), 100 itens por FOREACH, 50 exportações, 400 caracteres por comando após a substituição. Validar mostra os erros com o número da linha; Executar roda cada comando " +
  "num cartão deste painel e espera ele carregar (tempo máximo de 90 s por comando), com status, tempo e erro por passo, e o botão Parar. " +
  "Cada execução fica no Histórico (argumentos, início/fim, status por passo, arquivos exportados). As rotinas e o histórico são dados seus e nunca vão para o ASK. " +
  "O nome de uma rotina é uma palavra (letra, depois letras sem acento, números, _ ou -). RTN abre o editor (ROTINAS e ROUTINES com :alias on); RTN nome abre a rotina; RTN RUN nome args… deixa a execução pronta (abrir um espaço de trabalho nunca roda uma rotina sozinho); RTN HIST abre o histórico.";
const HELP_EN = "Command routines: a script of terminal commands, one per line, run in sequence, with a history. " +
  "Grammar — '# comment' only at the start of a line (a '#' inside a command is part of it); 'SET NAME = value' (or DEF) defines $NAME; " +
  "$NAME or ${NAME} use the variable; $ARGV[0], $ARGV[1]… are the run's arguments (Arguments field or RTN RUN name arg1 arg2), $ARGC their count; " +
  "dates on the B3 session calendar (ISO, YYYY-MM-DD): $HOJE/$TODAY, $DU (last session up to today), $D-1, $D+5 (sessions from today), " +
  "$INICIO_MES, $PRIMEIRO_DU_MES, $ULTIMO_DU_MES (this month), $ULTIMO_DU_MES_ANTERIOR, $INICIO_TRI, $INICIO_ANO, $PRIMEIRO_DU_ANO, " +
  "$ULTIMO_DU_ANO_ANTERIOR, $ULTIMA_SEXTA (the calendar Friday, even a holiday) (English aliases: $LAST_BD, $MONTH_START, $FIRST_BD_MONTH, $LAST_BD_MONTH, $LAST_BD_PREV_MONTH, $QUARTER_START, " +
  "$YEAR_START, $FIRST_BD_YEAR, $LAST_BD_PREV_YEAR, $LAST_FRIDAY); '$$' is a literal '$'. 'FOREACH $T IN (PETR4, VALE3, @LIST)' … 'END' repeats the block: " +
  "@LIST expands the tickers of that W list (also when it comes from a variable or an argument: RTN RUN name @MAIN), a $VAR holding commas becomes several items; up to 3 levels. 'EXPORT LAST CSV name_${T}_$TODAY' downloads the CSV " +
  "of an earlier output through the panels' Export path (LAST = last command; L12 = latest output of line 12; FA = latest output of FA); two EXPORTs may not produce the same file name — inside a FOREACH, put the variable in the name. " +
  "'WAIT 5' pauses (up to 60 s per line, 300 s per routine). Any other line is a command as typed in the bar (PETR4 FA, CALC …, SERIES …, ERN @LIST). " +
  "Not allowed in routines: settings (':'), window commands (LAYOUT, CLOSE…), RTN and the assistant's functions (ASK, SEAR). " +
  "Limits: 400 lines, 300 expanded steps, 5000 evaluated lines (loop passes included), 100 items per FOREACH, 50 exports, 400 characters per command after substitution. Validate lists the errors with line numbers; Run renders each command in a card " +
  "of this panel and waits for it to load (at most 90 s per command), with status, time and error per step, and a Stop button. " +
  "Every run goes to the History (arguments, start/end, per-step status, exported files). Routines and their history are your data and never reach ASK. " +
  "A routine name is one word (a letter, then ASCII letters, digits, _ or -). RTN opens the editor (ROTINAS and ROUTINES with :alias on); RTN name opens a routine; RTN RUN name args… gets the run ready (opening a workspace never runs a routine by itself); RTN HIST opens the history.";

const EXAMPLE = `# Fechamento diário — exporta fundamentos e preço da lista
SET INI = $INICIO_ANO
FOREACH $T IN (PETR4, VALE3, @PRINCIPAL)
  $T FA
  EXPORT LAST CSV fa_\${T}_$HOJE
  $T GP
END
`;

register({
  name: "RTN",
  title: ["Rotinas de comandos", "Command routines"],
  usage: "RTN [nome] | RTN RUN <nome> [args…] | RTN HIST",
  examples: ["RTN", "RTN HIST"],
  aliases: ["ROUTINES", "ROTINAS"],
  help: [HELP_PT, HELP_EN],
  async render(v) {
    const tails = v.ctx.tails;
    const live = liveRuns.get(v.panelId);
    // A run survives this panel re-rendering RTN (tab switch, RTN HIST…) but stops when the panel closes or shows
    // another function: no RTN render took it over shortly after this one was disposed.
    const me = {};
    const repaint = (full: boolean) => { if (!v.signal.aborted && tab === "run") (full ? paint() : paintRunTable()); };
    if (live) Object.assign(live, { view: me, repaint });
    v.onDispose(() => setTimeout(() => {
      const lr = liveRuns.get(v.panelId);
      if (lr && lr.view === me) {
        lr.ctl?.abort();
        lr.host.clear();
        liveRuns.delete(v.panelId);
      }
    }, 1500));
    let tab: "edit" | "run" | "hist" = tails[0] === "HIST" ? "hist" : tails[0] === "RUN" ? "run" : live && live.status === "running" ? "run" : load<"edit" | "run" | "hist">("pbb.rtn.tab", "edit");
    const wantName = (tails[0] === "RUN" ? tails[1] : tails[0] === "HIST" || tails[0] === "EDIT" ? tails[1] : tails[0]) ?? "";
    const runArgs = tails[0] === "RUN" ? tails.slice(2) : [];
    // the routine the command line names is opened once per render; later repaints (a click on another routine,
    // + Nova) keep what the user chose
    let wantPending = !!wantName;
    // each paint() bumps this; an async paint that resolves after a newer one started leaves the panel alone
    let paintGen = 0;
    let selId = load<number>("pbb.rtn.sel", 0);
    let routines: RoutineRow[] = [];

    // editor state (kept in the panel's closure; a draft survives tab switches through localStorage)
    let draft = load<{ id: number; name: string; notes: string; script: string; args: string }>(`pbb.rtn.draft.${v.panelId}`, { id: 0, name: "", notes: "", script: "", args: "" });
    const saveDraft = () => save(`pbb.rtn.draft.${v.panelId}`, draft);

    const tabs = el("span", { class: "seg" });
    const paintTabs = () => fill(tabs, ...(([["edit", "Editor", "Editor"], ["run", "Execução", "Run"], ["hist", "Histórico", "History"]] as const)
      .map(([k, pt, en]) => el("button", { class: tab === k ? "on" : "", "aria-pressed": String(tab === k), onclick: () => { tab = k; save("pbb.rtn.tab", k); paintTabs(); paint(); } }, t(pt, en)))));
    paintTabs();
    v.tool.replaceChildren(tabs);
    const root = el("div", { class: "rtn-root" });
    v.body.replaceChildren(root);
    v.subtitle(t("Rotinas", "Routines"));

    const loadList = async () => {
      routines = (await api<{ routines: RoutineRow[] }>("/api/rtn", { signal: v.signal })).routines;
    };

    const openRoutine = async (id: number) => {
      const r = await api<RoutineRow>(`/api/rtn/${id}`, { signal: v.signal });
      selId = r.id;
      save("pbb.rtn.sel", selId);
      draft = { id: r.id, name: r.name, notes: r.notes ?? "", script: r.script ?? "", args: draft.id === r.id ? draft.args : "" };
      saveDraft();
    };

    // ---------------------------------------------------------- run
    const getLive = (): LiveRun => {
      let lr = liveRuns.get(v.panelId);
      if (!lr) {
        lr = { name: "", args: [], steps: [], status: "idle", errors: [], ctl: null, host: new OutputHost(v.panelId, (c) => v.newTab?.(c)), runId: null, exports: [], started: 0, view: null };
        liveRuns.set(v.panelId, lr);
      }
      Object.assign(lr, { view: me, repaint });
      return lr;
    };
    const startRun = async () => {
      const lr = getLive();
      if (lr.status === "running") return toast(t("Uma rotina já está rodando neste painel", "A routine is already running in this panel"));
      const args = draft.args.trim() ? draft.args.trim().split(/\s+/) : [];
      Object.assign(lr, { name: draft.name || t("(sem nome)", "(untitled)"), routineId: draft.id || undefined, args, steps: [], status: "running", errors: [],
                          ctl: new AbortController(), runId: null, exports: [], started: Date.now() });
      lr.host.clear();
      tab = "run";
      save("pbb.rtn.tab", tab);
      paintTabs();
      paint();
      const stopOnError = load<boolean>("pbb.rtn.stopOnError", false);
      // the saved script runs when the draft matches it; otherwise the draft runs as an unsaved script under its name
      lr.host.busy = true;
      try {
        const res = await runRoutineWith(deps(lr.host, (steps, status) => {
          lr.steps = steps;
          lr.status = status;
          lr.repaint?.(false);
        }), { routineId: lr.routineId, name: lr.name, script: draft.script, args, signal: lr.ctl!.signal, stopOnError });
        Object.assign(lr, { status: res.status, errors: res.errors, runId: res.runId, exports: res.exports, ctl: null });
        if (res.status === "invalid") toast(t("Rotina com erros — veja a lista", "Routine has errors — see the list"));
        else if (res.runId === null) {
          const why = res.historyError ?? t("worker indisponível", "worker unavailable");
          toast(t(`A execução não foi gravada no histórico: ${why}`, `The run was not recorded in the history: ${why}`), 6000);
        }
      } catch (e) {
        Object.assign(lr, { status: "invalid", errors: [{ line: 0, message: errMsg(e) }], ctl: null });
      } finally {
        lr.host.busy = false;
      }
      lr.repaint?.(true);
      void loadList().catch(() => {});
    };

    let paintRunTable = () => {};
    const paintRun = () => {
      const lr = getLive();
      const stop = el("button", { class: "btn", disabled: lr.status !== "running", onclick: () => lr.ctl?.abort() }, t("■ Parar", "■ Stop"));
      const again = el("button", { class: "btn primary", disabled: lr.status === "running" || !draft.script.trim(), onclick: () => void startRun() },
        t(`▶ Executar ${draft.name || ""}`.trim(), `▶ Run ${draft.name || ""}`.trim()));
      const soe = el("input", { class: "switch", type: "checkbox", checked: load<boolean>("pbb.rtn.stopOnError", false), onchange: () => save("pbb.rtn.stopOnError", soe.checked) }) as HTMLInputElement;
      const argsIn = el("input", { class: "field rtn-in rtn-args", value: draft.args, placeholder: t("argumentos ($ARGV)", "arguments ($ARGV)"), spellcheck: "false",
                                   oninput: () => { draft.args = argsIn.value; saveDraft(); } }) as HTMLInputElement;
      const head = el("div", { class: "rtn-bar" }, again, stop, argsIn,
        el("label", { class: "rtn-lab" }, soe, t("parar no 1º erro", "stop at 1st error")));
      const summary = el("div", { class: "rtn-sum" });
      const table = el("div", { class: "rtn-steps" });
      paintRunTable = () => {
        const st = lr.steps;
        const done = st.filter((s) => s.status === "ok").length, bad = st.filter((s) => s.status === "error").length;
        fill(summary, lr.status === "idle" ? t("Nenhuma execução neste painel — escolha uma rotina no Editor e Execute.", "No run in this panel yet — pick a routine in the Editor and Run.")
          : el("span", {}, el("b", {}, lr.name), " ", stBadge(lr.status), ` ${done}/${st.length} ok`, bad ? el("span", { class: "down" }, ` · ${bad} ${t("erro(s)", "error(s)")}`) : null,
              lr.args.length ? ` · args: ${lr.args.join(" ")}` : "", lr.exports.length ? ` · ${t("exportados", "exported")}: ${lr.exports.join(", ")}` : "",
              lr.runId ? ` · ${t("execução", "run")} #${lr.runId}` : ""));
        if (lr.errors.length) return fill(table, errorList(lr.errors, null));
        fill(table, st.length ? stepsTable(st) : null);
        if (lr.status !== "running") { stop.disabled = true; again.disabled = !draft.script.trim(); }
      };
      paintRunTable();
      fill(root, el("div", { class: "rtn-run" }, head, summary, table, lr.host.el));
    };

    // ---------------------------------------------------------- editor
    const paintEdit = async (gen: number) => {
      fill(root, el("div", { class: "rtn-pad muted" }, t("Carregando rotinas…", "Loading routines…")));
      const applyWant = wantPending;
      wantPending = false;
      try {
        await loadList();
        if (gen !== paintGen) { wantPending ||= applyWant; return; }
        const want = applyWant && routines.find((r) => r.name.toUpperCase() === wantName.toUpperCase());
        if (want && draft.id !== want.id) await openRoutine(want.id);
        else if (!draft.id && !draft.script && selId && routines.some((r) => r.id === selId)) await openRoutine(selId);
      } catch (e) {
        if (v.signal.aborted || gen !== paintGen) return;
        return showError(v, e);
      }
      if (v.signal.aborted || gen !== paintGen) return;
      const list = el("div", { class: "rtn-list" },
        el("div", { class: "rtn-lhead" }, el("b", {}, t("Rotinas", "Routines")),
          el("button", { class: "btn sm", onclick: () => { draft = { id: 0, name: "", notes: "", script: EXAMPLE, args: "" }; saveDraft(); paint(); } }, t("+ Nova", "+ New"))),
        ...routines.map((r) => el("button", { class: `rtn-item ${r.id === draft.id ? "on" : ""}`, onclick: async () => {
          try { await openRoutine(r.id); paint(); } catch (e) { toast(errMsg(e)); }
        } }, el("span", { class: "rtn-iname" }, r.name), el("span", { class: "rtn-imeta" }, `${r.lines} ${t("linhas", "lines")}`, r.last_run ? stBadge(r.last_run.status) : null))),
        routines.length ? null : el("div", { class: "rtn-pad muted" }, t("Nenhuma rotina salva. + Nova traz um exemplo.", "No saved routine. + New brings an example.")));

      const nameIn = el("input", { class: "field rtn-in rtn-name", value: draft.name, placeholder: t("nome (uma palavra)", "name (one word)"), maxlength: "60",
                                   title: t("Uma palavra: letra, depois letras sem acento, números, _ ou - (RTN nome, RTN RUN nome args…)",
                                            "One word: a letter, then ASCII letters, digits, _ or - (RTN name, RTN RUN name args…)"),
                                   oninput: () => { draft.name = nameIn.value; saveDraft(); } }) as HTMLInputElement;
      const notesIn = el("input", { class: "field rtn-in rtn-notes", value: draft.notes, placeholder: t("notas", "notes"),
                                    oninput: () => { draft.notes = notesIn.value; saveDraft(); } }) as HTMLInputElement;
      const argsIn = el("input", { class: "field rtn-in rtn-args", value: draft.args, placeholder: t("argumentos ($ARGV)", "arguments ($ARGV)"), spellcheck: "false",
                                   oninput: () => { draft.args = argsIn.value; saveDraft(); } }) as HTMLInputElement;
      const gutter = el("pre", { class: "rtn-gutter", "aria-hidden": "true" });
      const ta = el("textarea", { class: "rtn-ta", spellcheck: "false", wrap: "off", "aria-label": t("Roteiro", "Script"),
                                  placeholder: t("# um comando por linha — veja HELP RTN", "# one command per line — see HELP RTN") }) as HTMLTextAreaElement;
      ta.value = draft.script;
      const paintGutter = () => { gutter.textContent = Array.from({ length: Math.max(1, ta.value.split("\n").length) }, (_, i) => String(i + 1)).join("\n"); };
      ta.addEventListener("input", () => { draft.script = ta.value; saveDraft(); paintGutter(); });
      ta.addEventListener("scroll", () => { gutter.scrollTop = ta.scrollTop; });
      ta.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void doValidate(); }
        else if (e.key === "s" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void doSave(); }
        else if (e.key === "Tab" && !e.shiftKey) {
          e.preventDefault();
          ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end");
          ta.dispatchEvent(new Event("input"));
        }
      });
      paintGutter();
      const out = el("div", { class: "rtn-check" });
      const goLine = (line: number) => {
        if (line < 1) return;
        const lines = ta.value.split("\n");
        const start = lines.slice(0, line - 1).reduce((s, x) => s + x.length + 1, 0);
        ta.focus();
        ta.setSelectionRange(start, start + (lines[line - 1]?.length ?? 0));
        ta.scrollTop = Math.max(0, (line - 3) * (parseFloat(getComputedStyle(ta).lineHeight) || 16));
      };
      const doValidate = async () => {
        fill(out, el("span", { class: "muted" }, t("Validando…", "Validating…")));
        try {
          const args = draft.args.trim() ? draft.args.trim().split(/\s+/) : [];
          const res = await validate({ check, lists }, ta.value, args);
          if (v.signal.aborted) return;
          if (!res.ok) return fill(out, errorList(res.errors, goLine));
          const c = res.counts;
          fill(out, el("div", { class: "rtn-ok" }, el("b", { class: "up" }, t("✓ Rotina válida", "✓ Routine is valid")),
            c ? ` — ${c.steps} ${t("passos", "steps")}: ${c.commands} ${t("comandos", "commands")}, ${c.exports} ${t("exportações", "exports")}${c.wait ? `, WAIT ${c.wait} s` : ""}` : "",
            res.lists.length ? ` · ${t("listas", "lists")}: ${res.lists.map((x) => "@" + x).join(", ")}` : ""),
            stepsTable(res.steps.slice(0, 60), true),
            res.steps.length > 60 ? el("div", { class: "muted rtn-pad" }, t(`… e mais ${res.steps.length - 60}`, `… and ${res.steps.length - 60} more`)) : null);
        } catch (e) {
          fill(out, el("div", { class: "err" }, errMsg(e)));
        }
      };
      const doSave = async () => {
        try {
          const res = await post<{ routine: RoutineRow; errors: LineError[] }>("/api/rtn", { op: "save", id: draft.id || undefined, name: nameIn.value, script: ta.value, notes: notesIn.value });
          draft.id = res.routine.id;
          draft.name = res.routine.name;
          selId = draft.id;
          save("pbb.rtn.sel", selId);
          saveDraft();
          toast(res.errors.length ? t("Salva como rascunho — há erros", "Saved as a draft — it has errors") : t("Rotina salva", "Routine saved"));
          await loadList();
          if (!v.signal.aborted) { paint(); }
        } catch (e) {
          // the routine was deleted meanwhile (another RTN panel): keep the text, save it as a new routine next time
          if (draft.id && /was deleted|foi excluída/.test(errMsg(e))) {
            draft = { ...draft, id: 0, script: ta.value, name: nameIn.value, notes: notesIn.value };
            saveDraft();
            toast(t("Esta rotina foi excluída — o texto ficou; Salvar nova a grava de novo", "This routine was deleted — the text is kept; Save new stores it again"), 6000);
            if (!v.signal.aborted) paint();
            return;
          }
          toast(errMsg(e), 6000);
        }
      };
      const doDelete = async () => {
        if (!draft.id || !confirm(t(`Excluir a rotina ${draft.name}? O histórico das execuções fica.`, `Delete routine ${draft.name}? Its run history stays.`))) return;
        try {
          await post("/api/rtn", { op: "delete", id: draft.id });
          draft = { id: 0, name: "", notes: "", script: "", args: "" };
          saveDraft();
          paint();
        } catch (e) {
          toast(errMsg(e));
        }
      };
      const editor = el("div", { class: "rtn-editor" },
        el("div", { class: "rtn-bar" }, nameIn, notesIn),
        el("div", { class: "rtn-code" }, gutter, ta),
        el("div", { class: "rtn-bar" },
          el("button", { class: "btn", title: "Ctrl+Enter", onclick: () => void doValidate() }, t("Validar", "Validate")),
          el("button", { class: "btn", title: "Ctrl+S", onclick: () => void doSave() }, draft.id ? t("Salvar", "Save") : t("Salvar nova", "Save new")),
          el("button", { class: "btn primary", onclick: () => { draft.script = ta.value; saveDraft(); void startRun(); } }, t("▶ Executar", "▶ Run")),
          argsIn,
          draft.id ? el("button", { class: "btn danger", onclick: () => void doDelete() }, t("Excluir", "Delete")) : null,
          el("span", { class: "rtn-hint muted" }, t("HELP RTN: gramática", "HELP RTN: grammar"))),
        out);
      fill(root, el("div", { class: "rtn-split" }, list, editor));
      if (applyWant && !routines.some((r) => r.name.toUpperCase() === wantName.toUpperCase())) {
        fill(out, el("div", { class: "err" }, t(`Rotina ${wantName} não encontrada`, `Routine ${wantName} not found`)));
      }
    };

    // ---------------------------------------------------------- history
    const paintHist = async (gen: number) => {
      const onlyThis = load<boolean>("pbb.rtn.histOnly", false) && draft.id > 0;
      fill(root, el("div", { class: "rtn-pad muted" }, t("Carregando histórico…", "Loading history…")));
      let data: { runs: RunRow[]; total: number };
      try {
        data = await api(`/api/rtn/runs?${qs({ routine: onlyThis ? draft.id : undefined, limit: 200 })}`, { signal: v.signal });
      } catch (e) {
        if (!v.signal.aborted && gen === paintGen) showError(v, e);
        return;
      }
      if (v.signal.aborted || gen !== paintGen) return;
      const detail = el("div", { class: "rtn-hdetail" });
      const showRun = async (id: number) => {
        try {
          const r = await api<RunRow>(`/api/rtn/runs/${id}`, { signal: v.signal });
          fill(detail, el("div", { class: "rtn-sum" }, el("b", {}, `#${r.id} ${r.routine_name ?? ""}`), " ", stBadge(r.status),
            ` · ${dateTime(r.started_at)} · ${dur(r.started_at, r.ended_at)}`, r.args.length ? ` · args: ${r.args.join(" ")}` : "",
            r.exports.length ? ` · ${t("exportados", "exported")}: ${r.exports.join(", ")}` : ""),
            stepsTable(r.steps ?? []),
            r.script ? el("details", { class: "rtn-pad" }, el("summary", {}, t("Roteiro executado", "Script that ran")), el("pre", { class: "rtn-pre" }, r.script)) : null);
        } catch (e) {
          fill(detail, el("div", { class: "err" }, errMsg(e)));
        }
      };
      const only = el("input", { class: "switch", type: "checkbox", checked: onlyThis, disabled: !draft.id, onchange: () => { save("pbb.rtn.histOnly", only.checked); paint(); } }) as HTMLInputElement;
      const clear = el("button", { class: "btn", onclick: async () => {
        const what = onlyThis ? t(`o histórico de ${draft.name}`, `the history of ${draft.name}`) : t("todo o histórico de rotinas", "the whole routine history");
        if (!confirm(t(`Apagar ${what}?`, `Delete ${what}?`))) return;
        try { await post("/api/rtn/run", { op: "clear", routine_id: onlyThis ? draft.id : undefined }); paint(); } catch (e) { toast(errMsg(e)); }
      } }, t("Limpar", "Clear"));
      const rows = data.runs.map((r) => el("tr", { class: "rtn-hrow", tabindex: "0", onclick: () => void showRun(r.id), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") void showRun(r.id); } },
        el("td", { class: "n" }, `#${r.id}`), el("td", {}, r.routine_name ?? "—"), el("td", {}, dateTime(r.started_at)), el("td", { class: "n" }, dur(r.started_at, r.ended_at)),
        el("td", {}, stBadge(r.status)), el("td", { class: "n" }, r.steps_total == null ? "—" : `${r.steps_ok ?? 0}/${r.steps_total}`),
        el("td", { class: "n" }, r.steps_error ? el("span", { class: "down" }, String(r.steps_error)) : "0"),
        el("td", {}, r.args.join(" ")), el("td", {}, r.exports.length ? String(r.exports.length) : "")));
      fill(root, el("div", { class: "rtn-hist" },
        el("div", { class: "rtn-bar" }, el("label", { class: "rtn-lab" }, only, draft.id ? t(`só ${draft.name}`, `only ${draft.name}`) : t("só a rotina aberta", "only the open routine")),
          el("span", { class: "muted" }, t(`${data.runs.length} de ${data.total} execuções`, `${data.runs.length} of ${data.total} runs`)), clear),
        data.runs.length ? el("table", { class: "grid rtn-table" },
          el("thead", {}, el("tr", {}, ...["#", t("Rotina", "Routine"), t("Início", "Start"), t("Duração", "Duration"), "Status", "OK", t("Erros", "Errors"), "Args", "CSV"].map((h, i) => el("th", { class: [0, 3, 5, 6].includes(i) ? "n" : "" }, h)))),
          el("tbody", {}, ...rows)) : el("div", { class: "rtn-pad muted" }, t("Nenhuma execução registrada.", "No run recorded.")),
        detail));
      v.setExport(() => ({ name: "rtn_historico", header: ["id", "rotina", "inicio", "fim", "status", "passos", "ok", "erros", "args", "exportados"],
        rows: data.runs.map((r) => [r.id, r.routine_name, r.started_at, r.ended_at, r.status, r.steps_total, r.steps_ok, r.steps_error, r.args.join(" "), r.exports.join(" ")]) }));
    };

    const paint = () => {
      const gen = ++paintGen;
      paintRunTable = () => {};
      if (tab === "run") return paintRun();
      if (tab === "hist") return void paintHist(gen);
      return void paintEdit(gen);
    };

    // RTN RUN <name> [args]: load the routine and its arguments, ready to run (never on its own)
    if (tails[0] === "RUN" && wantName && !(live && live.status === "running")) {
      try {
        await loadList();
        const r = routines.find((x) => x.name.toUpperCase() === wantName.toUpperCase());
        if (!r) throw new Error(t(`Rotina ${wantName} não encontrada`, `Routine ${wantName} not found`));
        if (draft.id !== r.id || runArgs.length) {
          await openRoutine(r.id);
          draft.args = runArgs.join(" ");
          saveDraft();
        }
        wantPending = false;
      } catch (e) {
        if (!v.signal.aborted) showError(v, e);
        return;
      }
    }
    paint();
  },
});

// ------------------------------------------------------------------ shared pieces

function errorList(errors: LineError[], goLine: ((line: number) => void) | null) {
  return el("div", { class: "rtn-errs", role: "alert" },
    el("b", { class: "down" }, t(`${errors.length} erro(s)`, `${errors.length} error(s)`)),
    el("ul", {}, ...errors.map((e) => el("li", {},
      e.line ? el("button", { class: "rtn-lnk", disabled: !goLine, onclick: () => goLine?.(e.line) }, t(`linha ${e.line}`, `line ${e.line}`)) : null,
      " ", e.message))));
}

function stepsTable(steps: StepState[], preview = false) {
  return el("table", { class: "grid rtn-table" },
    el("thead", {}, el("tr", {}, ...["#", "L", t("Passo", "Step"), "Loop", ...(preview ? [] : ["Status", t("Tempo", "Time"), t("Erro / arquivo", "Error / file")])].map((h, i) => el("th", { class: i < 2 || i === 5 ? "n" : "" }, h)))),
    el("tbody", {}, ...steps.map((s) => el("tr", { class: `rtn-srow rtn-srow-${s.status}` },
      el("td", { class: "n" }, String(s.n)), el("td", { class: "n" }, String(s.line)), el("td", { class: "rtn-stext" }, s.text),
      el("td", { class: "muted" }, s.loop || ""),
      ...(preview ? [] : [el("td", {}, stBadge(s.status)), el("td", { class: "n" }, fmtMs(s.ms)),
                          el("td", { class: s.error ? "down rtn-wrap" : "rtn-wrap" }, s.error ?? s.file ?? "")])))));
}
