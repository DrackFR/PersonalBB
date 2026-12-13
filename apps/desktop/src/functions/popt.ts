// POPT: portfolio optimisation tasks on the PBB-BR1 factor model (worker optask.py, solver qp.py). Layout of the
// reference "Portfolio Optimization" screen: an action strip (Run | Tasks ▾ | Settings | Analyze in TEV | risk model and
// date | Backtest), then Setup | Frontier | Backtest | Trades. Setup edits the task: name and settings, Goals (action,
// field, unit, trade-off), Trade Universes (source, security list, rule), Constraints (field, group, relative, unit,
// min, max, trade-off; long only) and Security Properties (security, relative, unit, min, max, min hold, min trade,
// max trade, lot). The task being edited is kept as a draft on this computer; tasks are saved by name in the worker.
import { api, post } from "../api";
import { register } from "../command";
import { big, date, num, pct, sectorName, signClass, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { cellNum, taskProblems, tickerList, type Constraint, type Goal, type Property, type Task, type Universe } from "../pacore";
import { load, save } from "../state";
import type { View } from "../types";
import { el, table, tableExport, toast, type Col } from "../ui";
import { withBar } from "./actbar";
import { bigStat, hbars, lineChart, SERIES, SLOW_MS, subTabs } from "./pachart";
import { card, findable, groupHead, setExceptions, SUITE_CMDS } from "./portfolio";
import { BENCHES, showProposal } from "./tev";

const DRAFT = "pbb.popt.draft";
const SUBS: [id: string, pt: string, en: string][] = [["SETUP", "Configuração", "Setup"], ["FRONTIER", "Fronteira", "Frontier"], ["BACKTEST", "Back-test", "Backtest"], ["TRADES", "Operações", "Trades"]];
const RULES: [id: string, pt: string, en: string][] = [["trade", "Negociar", "Trade"], ["buy_only", "Só comprar", "Buy only"], ["sell_only", "Só vender", "Sell only"],
  ["hold", "Manter", "Hold"], ["exclude", "Excluir", "Exclude"]];
const CFIELDS: [id: string, pt: string, en: string, unit: string][] = [
  ["trade_size", "Tamanho da operação", "Trade size", "% val."], ["turnover", "Giro (turnover)", "Turnover", "% val."],
  ["sector", "Peso do setor", "Sector weight", "% val."], ["asset_class", "Peso da classe", "Asset class weight", "% val."],
  ["factor", "Exposição a fator", "Factor exposure", "σ"], ["beta", "Beta ex-ante", "Ex-ante beta", "β"],
  ["te", "Risco ativo (TE)", "Active risk (TE)", "% a.a."], ["names", "Número de ativos", "Number of names", "#"]];
const CLASSES: [string, string, string][] = [["br_eq", "Ações BR", "BR equities"], ["fii", "FIIs", "REITs"], ["fund", "ETFs e fundos", "ETFs and funds"],
  ["bdr", "BDRs", "BDRs"], ["us_eq", "Ações EUA", "US equities"]];
const SPECIAL_UNITS: Record<string, string> = { te: "%²/10", risk: "%²/10", beta: "β", turnover: "dec." };

const FALLBACK: Task = {
  name: "", description: "", bench: "IBOV", start: "ledger", cash: 0, long_only: true, cost_bps: 10,
  goals: [{ action: "max", field: "MOM", tradeoff: 1 }, { action: "max", field: "VALUE", tradeoff: 1 }, { action: "min", field: "te", tradeoff: 0.5 }],
  universes: [{ source: "portfolio", rule: "trade", tickers: [] }, { source: "benchmark", rule: "trade", tickers: [] }],
  constraints: [{ field: "trade_size", group: "*", relative: "portfolio", min: null, max: 5, tradeoff: 0 },
    { field: "turnover", group: "*", relative: "portfolio", min: null, max: 20, tradeoff: 2 }],
  properties: [{ security: "*", relative: "benchmark", min: -5, max: 5, min_hold: null, min_trade: null, max_trade: null, lot: 100 }],
};

interface Fields { fields: { id: string; pt: string; en: string; unit: string; group: string }[]; sectors: { id: string; pt: string; en: string }[]; as_of: string }
interface PanelState { task: Task; run?: any; frontier?: any; backtest?: any; fields?: Fields; sub: string; busy?: string; version?: number }
const STATE = new Map<number, PanelState>();

const sp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const fx = (x: number | null | undefined, d = 2) => (x == null ? "—" : num(x, d));
const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));

register({
  name: "POPT",
  title: ["Otimização de carteira", "Portfolio optimization"],
  tails: SUBS.map((s) => s[0]),
  usage: "POPT [SETUP|FRONTIER|BACKTEST|TRADES]",
  help: [
    "Otimização de carteira por tarefas, no modelo de fatores PBB-BR1 (o mesmo do TEV): objetivos (maximizar ou minimizar exposição a um fator de estilo, risco ativo, risco total, beta ou giro, cada um com seu peso), universos de negociação (carteira, índice de referência, outro índice da B3 ou lista; negociar, só comprar, só vender, manter ou excluir), restrições (tamanho de operação, giro, peso de setor ou classe, exposição a fator, beta, TE máximo, número de ativos; rígidas ou com penalidade) e propriedades por ativo (pesos mínimo e máximo, absolutos ou relativos ao índice, posição mínima, operação mínima e máxima, lote). Resolve um problema quadrático convexo (ADMM) e aplica as regras não convexas (número de ativos, posição e operação mínimas) por heurística; mostra o antes e depois (TE, risco, beta, giro, exposições), as operações arredondadas ao lote e a checagem das restrições. Fronteira: a mesma tarefa com aversão ao risco ativo de 0 a 50×. Back-test: a tarefa refeita em cada instantâneo do modelo (≈ mensal, 1 ano) com os dados da época, contra o índice e a carteira inicial parada, com custos. A proposta da última execução de cada tarefa abre no TEV (Analisar no TEV). Tarefas ficam salvas por nome.",
    "Task-based portfolio optimisation on the PBB-BR1 factor model (the same as TEV): goals (maximise or minimise a style factor exposure, active risk, total risk, beta or turnover, each with its trade-off), trade universes (portfolio, benchmark, another B3 index or a list; trade, buy only, sell only, hold or exclude), constraints (trade size, turnover, sector or asset-class weight, factor exposure, beta, maximum TE, number of names; hard or penalised) and security properties (minimum and maximum weights, absolute or relative to the index, minimum holding, minimum and maximum trade, lot). Solves a convex quadratic program (ADMM) and applies the non-convex rules (number of names, minimum holding and trade) by heuristics; shows before and after (TE, risk, beta, turnover, exposures), the trades rounded to lots and the constraint checks. Frontier: the same task with active-risk aversion from 0 to 50×. Back-test: the task re-run at each model snapshot (≈ monthly, 1 year) on that date's data, against the index and the initial portfolio held, with costs. The last run's proposal of each task opens in TEV (Analyze in TEV). Tasks are saved by name.",
  ],
  async render(v) {
    const sub0 = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => SUBS.some((s) => s[0] === x));
    let ps = STATE.get(v.panelId);
    if (!ps) { ps = { task: load<Task>(DRAFT, clone(FALLBACK)), sub: "SETUP" }; STATE.set(v.panelId, ps); }
    if (sub0) ps.sub = sub0;
    v.onDispose(() => save(DRAFT, ps!.task));
    // standalone like the reference's Portfolio Optimization screen (no suite strip); the suite's views are in the
    // related-functions menu and "Analyze in TEV" opens the proposal in the suite
    v.tool.replaceChildren(withBar(v, { title: t("Otimização de carteira", "Portfolio Optimization"), cmds: SUITE_CMDS("POPT") }));
    const ui = new Popt(v, ps);
    ui.mount();
    if (!ps.fields) {
      try {
        ps.fields = await api("/api/popt/fields", { signal: v.signal, timeoutMs: SLOW_MS });
        ui.refresh();
      } catch (e) {
        ui.problem(t(`Modelo de risco indisponível: ${(e as Error).message}`, `Risk model unavailable: ${(e as Error).message}`));
      }
    }
  },
});

class Popt {
  root = el("div", { class: "pa-popt" });
  bar = el("div", { class: "po-head" });
  tabs!: HTMLElement;
  host = el("div", {});
  msg = el("div", {});
  constructor(public v: View, public ps: PanelState) {}

  get task() { return this.ps.task; }
  saveDraft() { save(DRAFT, this.ps.task); }
  problem(text: string) { this.msg.replaceChildren(el("div", { class: "note warn" }, text)); }

  mount() {
    this.tabs = subTabs(SUBS.map(([id, pt, en]) => [id, t(pt, en)]), this.ps.sub, (id) => { this.ps.sub = id; this.show(); });
    this.v.body.replaceChildren(el("div", { class: "pf-page", style: { padding: "0" } }, this.bar, el("div", { style: { padding: "0 var(--pad)" } }, this.tabs), this.msg, this.host));
    this.refresh();
  }

  refresh() { this.drawBar(); this.show(); }

  drawBar() {
    const ps = this.ps, busy = !!ps.busy, k = ps.task;
    const btn = (label: string, title: string, on: (b: HTMLElement) => void, disabled = false) => {
      const b: HTMLElement = el("button", { class: "btn sm", title, disabled: busy || disabled, onclick: () => on(b) }, label);
      return b;
    };
    const benchOpts: [string, string][] = [...BENCHES.map(([c]) => [c, c] as [string, string]), ["NONE", t("Nenhum", "None")]];
    const lineSel = (opts: [string, string][], cur: string, on: (x: string) => void, title: string) => {
      const s = this.sel(opts, cur, (x) => { on(x); this.drawBar(); }, false, "po-t po-tw");
      s.title = title;
      return s;
    };
    this.bar.replaceChildren(
      el("div", { class: "po-bar" },
        el("span", { class: "po-title" }, t("Otimização de carteira", "Portfolio Optimization")),
        btn(busy && ps.busy === "run" ? t("Otimizando…", "Optimizing…") : t("Executar", "Run"), t("Otimiza a tarefa (Ctrl+Enter)", "Optimizes the task (Ctrl+Enter)"), () => this.run(), !ps.fields),
        btn(t("Tarefas ▾", "Tasks ▾"), t("Abrir, salvar, renomear ou apagar tarefas", "Open, save, rename or delete tasks"), (b) => this.tasksMenu(b)),
        btn(t("Configurações ▾", "Settings ▾"), t("Descrição e custos de transação da tarefa", "The task's description and transaction costs"), (b) => this.settingsMenu(b)),
        btn(t("Analisar no TEV", "Analyze in TEV"), t("Abre a proposta da última execução no TEV", "Opens the last run's proposal in TEV"), () => this.analyze(), !ps.run?.saved_proposal),
        el("span", { class: "tb-spacer" }),
        el("span", { class: "po-status" }, k.name ? `${t("Tarefa", "Task")}: ${k.name}${ps.version ? ` · v${ps.version}` : ""}` : t("Tarefa sem nome (rascunho)", "Unnamed task (draft)"))),
      el("div", { class: "po-line" },
        el("span", { class: "po-l" }, "Port"),
        lineSel([["ledger", t("LEDGER — todas as contas", "LEDGER — every account")], ["benchmark", t("Benchmark (réplica)", "Benchmark (replica)")], ["cash", t("Só caixa", "Cash only")]], k.start, (x) => { k.start = x; },
          t("Carteira inicial da otimização", "Starting portfolio of the optimisation")),
        el("span", { class: "po-l" }, "Bmrk"),
        lineSel(benchOpts, k.bench, (x) => { k.bench = x; }, t("Benchmark do risco ativo", "Benchmark of the active risk")),
        el("span", { class: "tb-spacer" }),
        el("span", { class: "po-l" }, t("Modelo de risco", "Risk Model")),
        el("select", { class: "po-model", title: t("Modelo de fatores de ações brasileiras do PersonalBB (o mesmo do TEV)", "PersonalBB's Brazilian equity factor model (the same as TEV)") }, el("option", {}, "PBB-BR1 — " + t("ações BR", "BR equity"))),
        el("span", { class: "po-date", title: t("Data-base do modelo", "Model as-of date") }, ps.fields ? date(ps.fields.as_of) : "…"),
        btn(busy && ps.busy === "backtest" ? t("Back-test…", "Backtest…") : t("Back-test", "Backtest"), t("Refaz a tarefa em cada instantâneo do modelo", "Re-runs the task at each model snapshot"), () => this.backtest(), !ps.fields)));
  }

  settingsMenu(anchor: HTMLElement) {
    const k = this.task;
    openMenu(anchor, [
      { label: t(`Descrição… ${k.description ? `(${k.description.slice(0, 30)})` : ""}`, `Description… ${k.description ? `(${k.description.slice(0, 30)})` : ""}`),
        run: () => { const x = prompt(t("Descrição da tarefa", "Task description"), k.description); if (x != null) { k.description = x; this.saveDraft(); } } },
      { label: t(`Custo de transação: ${num(k.cost_bps, 0)} bps…`, `Transaction cost: ${num(k.cost_bps, 0)} bps…`),
        run: () => { const x = cellNum(prompt(t("Custo por operação (bps)", "Cost per trade (bps)"), String(k.cost_bps)) ?? ""); if (x != null && !Number.isNaN(x)) { k.cost_bps = Math.max(0, x); this.saveDraft(); } } },
      { label: t("Calcular a fronteira", "Compute the frontier"), sep: true, disabled: !this.ps.fields, run: () => this.frontier() },
    ], { plain: true });
  }

  show() {
    const views: Record<string, () => (HTMLElement | null)[]> = {
      SETUP: () => this.setup(), FRONTIER: () => this.frontierView(), BACKTEST: () => this.backtestView(), TRADES: () => this.tradesView(),
    };
    this.tabs.querySelectorAll<HTMLElement>("button").forEach((b) => b.setAttribute("aria-current", b.dataset.id === this.ps.sub ? "page" : "false"));
    this.host.replaceChildren(...(views[this.ps.sub] ?? views.SETUP)().filter((x): x is HTMLElement => !!x));
    const r = this.ps.run;
    setExceptions(this.v, r ? [...Object.entries(r.excluded ?? {}).map(([k, e]) => `${k}: ${e}`), ...(r.checks ?? []).filter((c: any) => !c.ok).map((c: any) => t(`Restrição violada: ${c.field} ${c.group}`, `Constraint violated: ${c.field} ${c.group}`))] : []);
    if (r) {
      const cols = this.tradeCols();
      this.v.setExport(() => tableExport(`popt_${this.task.name || "rascunho"}`, r.trades, cols));
    }
  }

  // ---------------------------------------------------------------- actions
  async withBusy<T>(what: string, fn: () => Promise<T>): Promise<T | undefined> {
    const probs = taskProblems(this.task);
    if (probs.length) { this.problem(probs.map((p) => t(p.pt, p.en)).join(" · ")); return; }
    this.ps.busy = what; this.msg.replaceChildren(); this.drawBar();
    try {
      return await fn();
    } catch (e) {
      this.problem((e as Error).message);
    } finally {
      this.ps.busy = undefined; this.drawBar();
    }
  }

  async run() {
    const r = await this.withBusy("run", () => post("/api/popt/run", { task: this.task, save_as: this.task.name || "rascunho" }, {}, { timeoutMs: SLOW_MS }));
    if (!r) return;
    this.ps.run = r;
    this.ps.sub = this.ps.sub === "SETUP" ? "SETUP" : "TRADES";
    this.saveDraft();
    this.refresh();
    toast(t(`Otimizado: TE ${pct(r.optimal.te, 2)}, giro ${pct(r.optimal.turnover, 1)}`, `Optimized: TE ${pct(r.optimal.te, 2)}, turnover ${pct(r.optimal.turnover, 1)}`));
  }

  async frontier() {
    this.ps.sub = "FRONTIER"; this.show();
    const r = await this.withBusy("frontier", () => post("/api/popt/frontier", { task: this.task, points: 11 }, {}, { timeoutMs: SLOW_MS }));
    if (r) { this.ps.frontier = r; this.show(); }
  }

  async backtest() {
    this.ps.sub = "BACKTEST"; this.show();
    const r = await this.withBusy("backtest", () => post("/api/popt/backtest", { task: this.task }, {}, { timeoutMs: SLOW_MS }));
    if (r) { this.ps.backtest = r; this.show(); }
  }

  analyze() {
    const name = this.ps.run?.saved_proposal;
    if (!name) return;
    showProposal(name);
    this.v.run(`TEV ${this.task.bench !== "NONE" ? this.task.bench : ""}`.trim());
  }

  async tasksMenu(anchor: HTMLElement) {
    let items: any[] = [];
    try { items = (await api("/api/popt/tasks")).items ?? []; } catch { /* offline list: only the local actions */ }
    const m: MenuItem[] = [
      { label: t("Nova tarefa (padrão)", "New task (default)"), run: () => { this.ps.task = clone(FALLBACK); this.ps.run = this.ps.frontier = this.ps.backtest = undefined; this.ps.version = undefined; this.saveDraft(); this.refresh(); } },
      { label: t("Salvar", "Save"), run: () => this.saveTask(this.task.name) },
      { label: t("Salvar como…", "Save as…"), run: () => { const n = prompt(t("Nome da tarefa", "Task name"), this.task.name || ""); if (n) this.saveTask(n); } },
      ...(this.task.name ? [{ label: t(`Apagar "${this.task.name}"`, `Delete "${this.task.name}"`), run: () => this.deleteTask(this.task.name) }] : []),
      ...items.map((it, i): MenuItem => ({ head: i === 0 ? t("Abrir", "Open") : undefined, sep: i === 0, label: `${it.name}${it.description ? ` — ${it.description}` : ""}`,
        checked: it.name === this.task.name, run: () => this.openTask(it.name) })),
    ];
    openMenu(anchor, m, { plain: true });
  }

  async saveTask(name: string) {
    if (!name) { const n = prompt(t("Nome da tarefa", "Task name"), ""); if (!n) return; name = n; }
    try {
      const r: any = await post("/api/popt/task", { task: { ...this.task, name }, name, base_version: this.task.name === name ? this.ps.version : undefined });
      this.task.name = r.name ?? name;
      this.ps.version = r.version;
      this.saveDraft(); this.drawBar();
      toast(t(`Tarefa "${this.task.name}" salva (v${r.version})`, `Task "${this.task.name}" saved (v${r.version})`));
    } catch (e) { toast((e as Error).message); }
  }

  async openTask(name: string) {
    try {
      const r: any = await api(`/api/popt/task/${encodeURIComponent(name)}`);
      this.ps.task = { ...clone(FALLBACK), ...r.payload, name: r.name ?? name };
      this.ps.version = r.version;
      this.ps.run = this.ps.frontier = this.ps.backtest = undefined;
      this.saveDraft(); this.refresh();
    } catch (e) { toast((e as Error).message); }
  }

  async deleteTask(name: string) {
    if (!confirm(t(`Apagar a tarefa "${name}"?`, `Delete task "${name}"?`))) return;
    try { await post(`/api/popt/task/${encodeURIComponent(name)}/delete`, {}); this.task.name = ""; this.ps.version = undefined; this.saveDraft(); this.drawBar(); toast(t("Tarefa apagada", "Task deleted")); }
    catch (e) { toast((e as Error).message); }
  }

  // ---------------------------------------------------------------- Setup
  fieldOpts(): [string, string][] {
    const f = this.ps.fields?.fields ?? [];
    return f.length ? f.map((x) => [x.id, `${t(x.pt, x.en)}${x.group !== "SPECIAL" ? ` (${x.id})` : ""}`])
      : [["te", t("Risco ativo (TE)", "Active risk (TE)")], ["MOM", "MOM"], ["VALUE", "VALUE"]];
  }
  unitOf(field: string) { return SPECIAL_UNITS[field] ?? this.ps.fields?.fields.find((x) => x.id === field)?.unit ?? "σ"; }

  sel(opts: [string, string][], cur: string, on: (x: string) => void, disabled = false, cls = "field") {
    const s = el("select", { class: cls, disabled, onchange: () => { on(s.value); this.saveDraft(); } },
      ...opts.map(([x, l]) => el("option", { value: x, selected: x === cur }, l))) as HTMLSelectElement;
    if (!opts.some(([x]) => x === cur)) s.prepend(el("option", { value: cur, selected: true }, cur));
    return s;
  }
  numIn(cur: number | null, on: (x: number | null) => void, ph = "", disabled = false, cls = "po-n") {
    const i = el("input", { class: cls, type: "text", inputmode: "decimal", placeholder: ph, disabled, value: cur == null || Number.isNaN(cur) ? "" : String(cur),
      oninput: () => { const x = cellNum(i.value); i.classList.toggle("bad", Number.isNaN(x as number)); on(x); this.saveDraft(); } }) as HTMLInputElement;
    return i;
  }
  txtIn(cur: string, on: (x: string) => void, ph = "", disabled = false, cls = "po-tx") {
    const i = el("input", { class: cls, type: "text", placeholder: ph, disabled, value: cur, oninput: () => { on(i.value); this.saveDraft(); } }) as HTMLInputElement;
    return i;
  }
  /** Red ⊗ at the end of a row. */
  del(fn: () => void) {
    return el("button", { class: "po-del", title: t("Remover a linha", "Remove the row"), "aria-label": t("Remover a linha", "Remove the row"), onclick: () => { fn(); this.saveDraft(); this.show(); } }, "⊗");
  }
  /** ✎ at the start of a row: edits its first field. */
  pen() {
    return el("button", { class: "po-pen tg-pen", tabindex: "-1", title: t("Editar a linha", "Edit the row"), "aria-hidden": "true",
      onclick: (e: Event) => (e.currentTarget as HTMLElement).closest("tr")?.querySelector<HTMLElement>("select:not(:disabled), input:not(:disabled)")?.focus() }, "✎");
  }
  /** A numbered section of the reference ("≫ 1. Goals  Add …"): collapsible, Add after the title, `extra` at the right. */
  section(n: number, key: string, title: string, add: (() => void) | null, head: (string | [string, "n"])[], rows: HTMLElement[], extra?: HTMLElement | null, foot?: HTMLElement | null) {
    const closed = new Set(load<string[]>("pbb.popt.closed", []));
    const sec = el("section", { class: `po-sec${closed.has(key) ? " closed" : ""}` });
    const toggle = () => {
      const c = new Set(load<string[]>("pbb.popt.closed", []));
      if (c.has(key)) c.delete(key); else c.add(key);
      save("pbb.popt.closed", [...c]);
      sec.classList.toggle("closed", c.has(key));
    };
    sec.append(
      el("div", { class: "po-sec-h" },
        el("button", { class: "po-chev", "aria-label": t("Recolher / expandir", "Collapse / expand"), onclick: toggle }, "»"),
        el("span", { class: "po-sec-t", onclick: toggle }, `${n}. ${title}`),
        add ? el("button", { class: "btn sm po-add", onclick: () => { add(); this.saveDraft(); this.show(); } }, t("Adicionar", "Add")) : null,
        el("span", { class: "tb-spacer" }), extra ?? null),
      el("table", { class: "grid po-tbl" },
        el("thead", {}, el("tr", {}, el("th", { class: "po-c0" }), ...head.map((h) => (Array.isArray(h) ? el("th", { class: "n" }, h[0]) : el("th", {}, h))), el("th", { class: "po-cx" }))),
        el("tbody", {}, ...rows, ...(foot ? [foot] : []))));
    return sec;
  }

  setup(): (HTMLElement | null)[] {
    const k = this.task;
    const T = "po-t";  // selects that read as orange text (reference), editable in place
    const num = (cur: number | null, on: (x: number | null) => void, ph = "") => el("td", { class: "n" }, this.numIn(cur, on, ph));
    const taskRow = el("div", { class: "po-task" }, el("span", { class: "po-l" }, t("Nome da tarefa", "Task Name")),
      this.txtIn(k.name, (x) => { k.name = x; this.drawBar(); }, t("sem nome — digite um nome e use Tarefas ▾ → Salvar", "unnamed — type a name and use Tasks ▾ → Save"), false, "po-tx po-name"));
    // 1. goals
    const goals = k.goals.map((g: Goal, i) => el("tr", {},
      el("td", { class: "po-c0" }, this.pen()),
      el("td", {}, this.sel([["max", t("Maximizar", "Maximize")], ["min", t("Minimizar", "Minimize")]], g.action, (x) => { g.action = x as Goal["action"]; }, false, T)),
      el("td", {}, this.sel(this.fieldOpts(), g.field, (x) => { g.field = x; this.show(); }, false, T)),
      el("td", { class: "unit" }, this.unitOf(g.field)),
      num(g.tradeoff, (x) => { g.tradeoff = x ?? 0; }, "1"),
      el("td", { class: "po-cx" }, this.del(() => k.goals.splice(i, 1)))));
    // 2. universes
    const srcOpts: [string, string][] = [["portfolio", t("Carteira atual", "Current Portfolio")], ["benchmark", t("Benchmark atual", "Current Benchmark")], ["list", t("Lista de ativos", "Security list")],
      ...BENCHES.map(([c, pt, en]) => [`index:${c}`, `${t("Índice", "Index")} ${t(pt, en)}`] as [string, string])];
    const unis = k.universes.map((u: Universe, i) => el("tr", {},
      el("td", { class: "po-c0" }, this.pen()),
      el("td", {}, this.sel([["fav", t("Favoritos", "Favorites")]], "fav", () => undefined, true, `${T} po-fixed`)),
      el("td", {}, u.source === "list" ? this.txtIn(u.tickers.join(" "), (x) => { u.tickers = tickerList(x); }, "PETR4 VALE3 ITUB4", false, "po-tx po-list")
        : this.sel(srcOpts, u.source, (x) => { u.source = x; this.show(); }, false, T)),
      el("td", {}, this.sel(RULES.map(([id, pt, en]) => [id, t(`Lista de ${pt.toLowerCase()}`, `${en} List`)]), u.rule, (x) => { u.rule = x; }, false, T)),
      el("td", { class: "po-cx" }, u.source === "list" ? el("button", { class: "po-pen", title: t("Trocar a fonte", "Change the source"), onclick: () => { u.source = "portfolio"; this.saveDraft(); this.show(); } }, "↺") : null,
        this.del(() => k.universes.splice(i, 1)))));
    // 3. constraints
    const groupOpts = (c: Constraint): [string, string][] => c.field === "sector" ? [["*", t("(escolha)", "(pick)")], ...(this.ps.fields?.sectors ?? []).map((s) => [s.id, t(s.pt, s.en)] as [string, string])]
      : c.field === "asset_class" ? [["*", t("(escolha)", "(pick)")], ...CLASSES.map(([id, pt, en]) => [id, t(pt, en)] as [string, string])]
      : c.field === "factor" ? (this.ps.fields?.fields ?? []).filter((f) => f.group !== "SPECIAL").map((f) => [f.id, `${f.id} — ${t(f.pt, f.en)}`] as [string, string])
      : [["*", t("Carteira", "Portfolio")]];
    const cons = k.constraints.map((c: Constraint, i) => el("tr", {},
      el("td", { class: "po-c0" }, this.pen()),
      el("td", {}, this.sel(CFIELDS.map(([id, pt, en]) => [id, t(pt, en)]), c.field, (x) => {
        c.field = x; c.group = x === "factor" ? (this.ps.fields?.fields.find((f) => f.group === "STYLE")?.id ?? "MOM") : "*";
        c.relative = ["sector", "asset_class", "factor"].includes(x) ? "benchmark" : "portfolio"; this.show();
      }, false, T)),
      el("td", {}, this.sel(groupOpts(c), c.group, (x) => { c.group = x; }, !["sector", "asset_class", "factor"].includes(c.field), T)),
      el("td", {}, this.sel([["portfolio", t("Carteira inicial", "Init. Portfolio")], ["benchmark", "Benchmark"], ["none", t("Absoluto", "Absolute")]], c.relative, (x) => { c.relative = x; }, false, T)),
      el("td", { class: "unit" }, CFIELDS.find((f) => f[0] === c.field)?.[3] ?? ""),
      num(c.min, (x) => { c.min = x; }), num(c.max, (x) => { c.max = x; }),
      num(c.tradeoff, (x) => { c.tradeoff = x ?? 0; }, "0"),
      el("td", { class: "po-cx" }, this.del(() => k.constraints.splice(i, 1)))));
    const longOnly = this.sel([["long", t("Só comprado", "Long Only")], ["ls", t("Comprado e vendido", "Long / Short")]], k.long_only ? "long" : "ls",
      (x) => { k.long_only = x === "long"; }, false, "field sm po-lo");
    // 4. security properties: the cash row (amount to invest), the rows, then a row that takes codes typed or dropped
    const cashIn = this.numIn(k.cash, (x) => { k.cash = x ?? 0; }, "0", false, "po-n po-cash");
    const cashRow = el("tr", { class: "po-cashrow" },
      el("td", { class: "po-c0" }),
      el("td", {}, el("span", { class: "po-sec-code" }, "BRL"), el("button", { class: "btn sm po-infuse", title: t("Caixa a aplicar na otimização (R$)", "Cash to invest in the optimisation (R$)"), onclick: () => cashIn.focus() }, t("Aportar", "Infuse"))),
      el("td", {}, cashIn), el("td", { class: "unit" }, "R$"),
      el("td", { colspan: "6", class: "po-hint" }, t("caixa a aplicar (R$) — entra como compra na otimização", "cash to invest (R$) — enters the optimisation as buys")), el("td", { class: "po-cx" }));
    const props = k.properties.map((p: Property, i) => el("tr", {},
      el("td", { class: "po-c0" }, this.pen()),
      el("td", {}, this.txtIn(p.security === "*" ? "" : p.security, (x) => { p.security = x.trim().toUpperCase() || "*"; }, t("Padrão para todos", "Default for all"), false, "po-tx po-code")),
      el("td", {}, this.sel([["none", t("Nenhum", "None")], ["benchmark", "Benchmark"]], p.relative, (x) => { p.relative = x; }, false, T)),
      el("td", { class: "unit" }, t("Peso %", "Wgt%")),
      num(p.min, (x) => { p.min = x; }), num(p.max, (x) => { p.max = x; }),
      num(p.min_hold, (x) => { p.min_hold = x; }), num(p.min_trade, (x) => { p.min_trade = x; }),
      num(p.max_trade, (x) => { p.max_trade = x; }),
      num(p.lot, (x) => { p.lot = Math.max(1, Math.round(x ?? 1)); }, "1"),
      el("td", { class: "po-cx" }, this.del(() => k.properties.splice(i, 1)))));
    const addCodes = (text: string) => {
      const codes = tickerList(text).filter((c) => !k.properties.some((p) => p.security === c));
      if (!codes.length) return;
      for (const c of codes) k.properties.push({ security: c, relative: "none", min: 0, max: 10, min_hold: null, min_trade: null, max_trade: null, lot: 100 });
      this.saveDraft(); this.show();
    };
    const newIn = el("input", { class: "po-tx po-new", type: "text", placeholder: t("<Digite ou arraste códigos>", "<Type or drag values>"),
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && !e.ctrlKey) { e.preventDefault(); addCodes((e.currentTarget as HTMLInputElement).value); } },
      onchange: (e: Event) => addCodes((e.currentTarget as HTMLInputElement).value) }) as HTMLInputElement;
    const newRow = el("tr", { class: "po-newrow", ondragover: (e: DragEvent) => e.preventDefault(),
      ondrop: (e: DragEvent) => { e.preventDefault(); addCodes(e.dataTransfer?.getData("text/plain") ?? ""); } },
      el("td", { class: "po-c0" }), el("td", {}, newIn), el("td", { class: "po-hint" }, t("Nenhum", "None")), el("td", { class: "unit" }, t("Peso %", "Wgt%")), el("td", { colspan: "7" }));
    const probs = taskProblems(k);
    const page = el("div", { class: "po-setup" },
      this.ps.run ? this.summary() : null,
      taskRow,
      probs.length ? el("div", { class: "pa-problems" }, probs.map((p) => t(p.pt, p.en)).join(" · ")) : null,
      this.section(1, "goals", t("Objetivos", "Goals"), () => k.goals.push({ action: "max", field: "MOM", tradeoff: 1 }),
        [t("Ação", "Action"), t("Campo", "Field"), t("Unidade", "Unit"), [t("Trade-off", "Trade-Off"), "n"]], goals),
      this.section(2, "unis", t("Universos de negociação", "Trade Universes"), () => k.universes.push({ source: "list", rule: "trade", tickers: [] }),
        [t("Fonte", "Source"), t("Lista de ativos", "Security List"), t("Regra", "Rule")], unis),
      this.section(3, "cons", t("Restrições", "Constraints"), () => k.constraints.push({ field: "sector", group: "*", relative: "benchmark", min: -5, max: 5, tradeoff: 0 }),
        [t("Campo da restrição", "Constraint Field"), t("Grupo", "Constraint Group"), t("Relativo a", "Relative"), t("Unidade", "Unit"), [t("Mín", "Min"), "n"], [t("Máx", "Max"), "n"], [t("Trade-off", "Trade-Off"), "n"]], cons,
        el("span", { class: "po-hx" }, el("button", { class: "btn sm", title: t("Calcula a fronteira risco ativo × objetivos desta tarefa", "Computes this task's active risk × goals frontier"), disabled: !this.ps.fields, onclick: () => this.frontier() }, t("Calcular fronteira", "Run Frontier")), longOnly)),
      this.section(4, "props", t("Propriedades por ativo", "Security Properties"), () => k.properties.push({ security: "", relative: "none", min: 0, max: 10, min_hold: null, min_trade: null, max_trade: null, lot: 100 }),
        [t("Ativo", "Security"), t("Relativo a", "Relative"), t("Unidade", "Unit"), [t("Mín", "Min"), "n"], [t("Máx", "Max"), "n"], [t("Pos. mín", "MinHld"), "n"], [t("Oper. mín", "MinTrd"), "n"], [t("Oper. máx", "MaxTrd"), "n"], [t("Lote", "Lot"), "n"]],
        [cashRow, ...props], null, newRow),
      el("div", { class: "note" }, t("Pesos e limites em % do valor da carteira; exposições a fator em desvios-padrão (σ). A linha \"Padrão para todos\" vale para todos os ativos; uma linha com o código do ativo a sobrepõe. Trade-off 0 numa restrição = rígida; > 0 = pode ser violada pagando esse custo por ponto percentual. Objetivos: o trade-off pondera cada um (máx. soma, mín. subtrai); TE e risco total entram como variância (%²/10). Ctrl+Enter executa.",
        "Weights and limits in % of the portfolio value; factor exposures in standard deviations (σ). The \"Default for all\" row applies to every security; a row with the security's code overrides it. Trade-off 0 on a constraint = hard; > 0 = may be violated at that cost per percentage point. Goals: the trade-off weights each one (max adds, min subtracts); TE and total risk enter as variance (%²/10). Ctrl+Enter runs.")));
    page.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); this.run(); } });
    return [page];
  }

  summary(): HTMLElement {
    const r = this.ps.run;
    const i = r.initial, o = r.optimal;
    const chg = (a: number, b: number, f: (x: number) => string) => `${f(a)} → ${f(b)}`;
    return el("div", { class: "pa-bigs" },
      bigStat(t("Risco ativo (TE)", "Active risk (TE)"), pct(o.te, 2), { foot: chg(i.te, o.te, (x) => pct(x, 2)) }),
      bigStat(t("Risco total", "Total risk"), pct(o.risk, 1), { foot: chg(i.risk, o.risk, (x) => pct(x, 1)) }),
      bigStat("Beta", fx(o.beta), { foot: chg(i.beta, o.beta, (x) => num(x, 2)) }),
      bigStat(t("Giro", "Turnover"), pct(o.turnover, 1), { foot: t(`${r.trades.length} operações`, `${r.trades.length} trades`) }),
      bigStat(t("Ativos", "Names"), String(o.names), { foot: chg(i.names, o.names, String) }),
      bigStat(t("Restrições", "Constraints"), r.checks.every((c: any) => c.ok) ? t("todas ok", "all met") : t(`${r.checks.filter((c: any) => !c.ok).length} violadas`, `${r.checks.filter((c: any) => !c.ok).length} violated`),
        { cls: r.checks.every((c: any) => c.ok) ? "up" : "down", foot: `${r.solver.status} · ${num(r.solver.seconds, 1)} s` }));
  }

  // ---------------------------------------------------------------- Trades
  tradeCols(): Col<any>[] {
    return [
      { key: "ticker", label: t("Ativo", "Security") },
      { key: "side", label: t("Lado", "Side"), fmt: (x) => el("span", { class: x === "BUY" ? "pa-ok" : "pa-bad" }, x === "BUY" ? t("Compra", "Buy") : t("Venda", "Sell")) },
      { key: "w0", label: t("Peso atual", "Current wgt"), num: true, fmt: (x) => pct(x, 2) },
      { key: "w1", label: t("Peso ótimo", "Optimal wgt"), num: true, fmt: (x) => pct(x, 2) },
      { key: "dw", label: "Δ", num: true, fmt: (x) => sp(x, 2), cls: (x) => signClass(x) },
      { key: "w_rounded", label: t("Peso após lote", "Wgt after lot"), num: true, fmt: (x) => pct(x, 2) },
      { key: "price", label: t("Preço (R$)", "Price (R$)"), num: true, fmt: (x) => fx(x) },
      { key: "shares", label: t("Quantidade", "Shares"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), cls: (x) => signClass(x) },
      { key: "value", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => (x == null ? "—" : big(x)), cls: (x) => signClass(x) },
      { key: "lot", label: t("Lote", "Lot"), num: true },
    ];
  }

  tradesView(): (HTMLElement | null)[] {
    const r = this.ps.run;
    if (!r) return [el("div", { class: "pa-empty", style: { padding: "12px var(--pad)" } }, t("Execute a tarefa (▶ Executar) para ver as operações.", "Run the task (▶ Run) to see the trades."))];
    const i = r.initial, o = r.optimal, rd = r.rounded;
    const sumRows = [[t("Inicial", "Initial"), i], [t("Ótima", "Optimal"), o], [t("Após lotes", "After lots"), rd]].map(([l, x]: any) => ({ l, ...x }));
    const scols: Col<any>[] = [
      { key: "l", label: "" }, { key: "te", label: "TE", num: true, fmt: (x) => pct(x, 2) }, { key: "risk", label: t("Risco total", "Total risk"), num: true, fmt: (x) => pct(x, 2) },
      { key: "beta", label: "Beta", num: true, fmt: (x) => fx(x) }, { key: "factor_share", label: t("Fatores % TE", "Factor % TE"), num: true, fmt: (x) => pct(x, 1) },
      { key: "turnover", label: t("Giro", "Turnover"), num: true, fmt: (x) => pct(x, 1) }, { key: "names", label: t("Ativos", "Names"), num: true },
      ...r.task.goals.map((g: any, k: number) => ({ key: `g${k}`, label: `${g.action === "max" ? "↑" : "↓"} ${g.field}`, num: true, raw: (row: any) => row.goals[k]?.value,
        fmt: (_: any, row: any) => fx(row.goals[k]?.value, 3) } as Col<any>)),
    ];
    const ccols: Col<any>[] = [
      { key: "field", label: t("Restrição", "Constraint"), fmt: (x) => t(...((CFIELDS.find((f) => f[0] === x) ?? [x, x, x]).slice(1, 3) as [string, string])) },
      { key: "group", label: t("Grupo", "Group"), fmt: (x) => (x === "*" ? "—" : x) }, { key: "relative", label: t("Relativo", "Relative") },
      { key: "min", label: t("Mín", "Min"), num: true, fmt: (x) => fx(x) }, { key: "max", label: t("Máx", "Max"), num: true, fmt: (x) => fx(x) },
      { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => fx(x) },
      { key: "tradeoff", label: t("Penalidade", "Trade-off"), num: true, fmt: (x) => (x ? fx(x) : t("rígida", "hard")) },
      { key: "ok", label: "", fmt: (x) => el("span", { class: x ? "pa-ok" : "pa-bad" }, x ? "✓" : "✗") },
    ];
    const exp = Object.entries(o.exposures as Record<string, any>).filter(([id]) => (this.ps.fields?.fields.find((f) => f.id === id)?.group ?? "") === "STYLE");
    const wcols: Col<any>[] = [
      { key: "ticker", label: t("Ativo", "Security") },
      { key: "sector", label: t("Setor", "Sector"), raw: (r2) => (Array.isArray(r2.sector) ? r2.sector[1] : r2.sector), fmt: (x) => (Array.isArray(x) ? t(x[1], x[2]) : sectorName(x)) },
      { key: "rule", label: t("Regra", "Rule"), fmt: (x) => t(...((RULES.find((q) => q[0] === x) ?? [x, x, x]).slice(1, 3) as [string, string])) },
      { key: "w0", label: t("Atual", "Current"), num: true, fmt: (x) => pct(x, 2) }, { key: "w1", label: t("Ótimo", "Optimal"), num: true, fmt: (x) => pct(x, 2) },
      { key: "wb", label: "Bmrk", num: true, fmt: (x) => pct(x, 2) },
      { key: "act", label: t("Ativo", "Active"), num: true, raw: (r2) => r2.w1 - r2.wb, fmt: (_, r2) => sp(r2.w1 - r2.wb, 2), cls: (_, r2) => signClass(r2.w1 - r2.wb) },
      { key: "lo", label: t("Mín", "Min"), num: true, fmt: (x) => pct(x, 1) }, { key: "hi", label: t("Máx", "Max"), num: true, fmt: (x) => pct(x, 1) },
    ];
    return [el("div", { class: "pf-page" },
      this.summary(),
      card(t("Antes e depois", "Before and after"), null, table(sumRows, scols)),
      el("div", { class: "pa-row2" },
        card(t("Exposições ativas de estilo: atual → ótima (σ)", "Active style exposures: current → optimal (σ)"), null,
          hbars(exp.map(([id, x]) => ({ label: id, value: x.active, title: `${id}: ${fx(i.exposures[id]?.active)} → ${fx(x.active)}σ` })), (x) => fx(x), { signed: true })),
        card(t("Setores: peso ótimo − benchmark", "Sectors: optimal − benchmark weight"), null,
          hbars(r.sectors.slice(0, 12).map((s: any) => ({ label: t(s.pt, s.en), value: s.w1 - s.wb, title: `${t(s.pt, s.en)}: ${pct(s.w0, 1)} → ${pct(s.w1, 1)} · bmrk ${pct(s.wb, 1)}` })), (x) => sp(x, 1), { signed: true }))),
      card(t(`Operações (${r.trades.length}) — arredondadas ao lote`, `Trades (${r.trades.length}) — rounded to lots`), r.value ? `${t("valor", "value")} R$ ${big(r.value)}` : null,
        findable(table(r.trades, this.tradeCols(), { sortable: true, onRow: (x) => this.v.run(`${x.ticker} DESC`) }))),
      card(t("Checagem das restrições", "Constraint checks"), null, table(r.checks, ccols)),
      card(t("Pesos por ativo", "Weights by security"), null, findable(groupHead(table(r.securities, wcols, { sortable: false }), wcols,
        (k2) => (["w0", "w1", "wb", "act"].includes(k2) ? t("Peso", "Weight") : ["lo", "hi"].includes(k2) ? t("Limites", "Bounds") : null)))),
      el("div", { class: "note" }, [
        t(`Modelo ${r.model.id} de ${date(r.as_of)}; benchmark ${r.bench.name} (${r.bench.included}/${r.bench.n} membros com dados); ${r.n_assets} ativos candidatos; solver ${r.solver.status} em ${r.solver.iter} iterações, ${r.solver.rounds} rodada(s) de heurísticas.`,
          `Model ${r.model.id} of ${date(r.as_of)}; benchmark ${r.bench.name} (${r.bench.included}/${r.bench.n} members with data); ${r.n_assets} candidate assets; solver ${r.solver.status} in ${r.solver.iter} iterations, ${r.solver.rounds} heuristic round(s).`),
        ...(r.notes ?? []),
        r.saved_proposal ? t(`Proposta salva como "${r.saved_proposal}" — abra no TEV.`, `Proposal saved as "${r.saved_proposal}" — open it in TEV.`) : "",
      ].filter(Boolean).join(" ")))];
  }

  // ---------------------------------------------------------------- Frontier
  frontierView(): (HTMLElement | null)[] {
    const f = this.ps.frontier;
    if (this.ps.busy === "frontier") return [el("div", { class: "pa-empty", style: { padding: "12px var(--pad)" } }, t("calculando 11 pontos da fronteira…", "computing 11 frontier points…"))];
    if (!f) return [el("div", { class: "pa-empty", style: { padding: "12px var(--pad)" } }, t("A tarefa refeita com aversão ao risco ativo de 0 a 50×. ", "The task re-run with active-risk aversion from 0 to 50×. "),
      el("button", { class: "btn sm", disabled: !this.ps.fields, onclick: () => this.frontier() }, t("Calcular fronteira", "Run Frontier")))];
    const pts = f.points as any[];
    const chart = lineChart(pts.map((p) => p.te * 100), [{ name: t("Fronteira", "Frontier"), color: SERIES(0), values: pts.map((p) => p.score) }],
      { numericX: true, dots: true, yFmt: (x) => num(x, 2), xFmt: (x) => `${num(Number(x), 1)}%`,
        points: [{ x: f.current.te * 100, y: f.current.score, label: t("atual", "current") }] });
    const cols: Col<any>[] = [
      { key: "mult", label: t("Mult. aversão", "Aversion mult."), num: true, fmt: (x) => `${num(x, 2)}×` },
      { key: "lambda", label: "λ TE", num: true, fmt: (x) => num(x, 3) },
      { key: "te", label: "TE", num: true, fmt: (x) => pct(x, 2) }, { key: "risk", label: t("Risco", "Risk"), num: true, fmt: (x) => pct(x, 1) },
      { key: "beta", label: "Beta", num: true, fmt: (x) => fx(x) }, { key: "turnover", label: t("Giro", "Turnover"), num: true, fmt: (x) => pct(x, 1) },
      { key: "names", label: t("Ativos", "Names"), num: true }, { key: "score", label: t("Pontuação", "Score"), num: true, fmt: (x) => num(x, 3) },
      { key: "status", label: "Solver" },
      { key: "use", label: "", fmt: (_, p) => el("button", { class: "btn sm", title: t("Usa este ponto: objetivo min TE com este λ", "Use this point: goal min TE at this λ"), onclick: (e: Event) => {
        e.stopPropagation();
        const k = this.task;
        k.goals = k.goals.filter((g) => g.field !== "te");
        if (p.lambda > 0) k.goals.push({ action: "min", field: "te", tradeoff: +p.lambda.toFixed(4) });
        this.saveDraft(); this.ps.sub = "SETUP"; this.show();
        toast(t(`Objetivo "min TE" com λ ${num(p.lambda, 3)}`, `Goal "min TE" with λ ${num(p.lambda, 3)}`));
      } }, t("Usar", "Use")) },
    ];
    return [el("div", { class: "pf-page" },
      card(t("Fronteira: risco ativo (TE, %) × pontuação dos objetivos", "Frontier: active risk (TE, %) × goal score"), t(`atual: TE ${pct(f.current.te, 2)}`, `current: TE ${pct(f.current.te, 2)}`), chart),
      card(t("Pontos da fronteira", "Frontier points"), null, table(pts, cols)),
      el("div", { class: "note" }, t("Pontuação = Σ trade-off × valor dos objetivos de exposição (máx. soma, mín. subtrai); TE, risco e giro ficam fora da pontuação. Sem as heurísticas não convexas (número de ativos, mínimos).",
        "Score = Σ trade-off × value of the exposure goals (max adds, min subtracts); TE, risk and turnover are left out of the score. Without the non-convex heuristics (number of names, minimums).")))];
  }

  // ---------------------------------------------------------------- Backtest
  backtestView(): (HTMLElement | null)[] {
    const b = this.ps.backtest;
    if (this.ps.busy === "backtest") return [el("div", { class: "pa-empty", style: { padding: "12px var(--pad)" } }, t("refazendo a tarefa em cada instantâneo do modelo…", "re-running the task at each model snapshot…"))];
    if (!b) return [el("div", { class: "pa-empty", style: { padding: "12px var(--pad)" } }, t("Use \"Back-test\" na barra: a tarefa refeita em cada instantâneo do modelo (≈ mensal, 1 ano).", "Use \"Backtest\" in the bar: the task re-run at each model snapshot (≈ monthly, 1 year)."))];
    const s = b.stats;
    const ser = b.series as any[];
    const strip = el("div", { class: "pa-bigs" },
      bigStat(t("Otimizada", "Optimized"), sp(s.total_opt), { cls: signClass(s.total_opt), foot: t(`custo ${b.cost_bps} bps`, `cost ${b.cost_bps} bps`) }),
      bigStat(b.bench.name, sp(s.total_bench), { cls: signClass(s.total_bench) }),
      bigStat(t("Inicial parada", "Initial held"), sp(s.total_init), { cls: signClass(s.total_init) }),
      bigStat(t("Ativo", "Active"), sp(s.active), { cls: signClass(s.active) }),
      bigStat(t("TE realizado", "Realised TE"), pct(s.te_realized, 2)),
      bigStat("IR", s.ir == null ? "—" : num(s.ir, 2), { foot: t(`acerto ${pct(s.hit_rate, 0)}`, `hit rate ${pct(s.hit_rate, 0)}`) }),
      bigStat(t("Giro médio", "Avg turnover"), pct(s.avg_turnover, 1), { foot: t(`${s.periods} períodos`, `${s.periods} periods`) }));
    const chart = lineChart(ser.map((x) => x.date), [
      { name: t("Otimizada", "Optimized"), color: SERIES(0), values: ser.map((x) => x.opt - 1), width: 2 },
      { name: b.bench.name, color: "var(--pa-bench)", values: ser.map((x) => x.bench - 1) },
      { name: t("Inicial parada", "Initial held"), color: SERIES(1), values: ser.map((x) => x.init - 1), dash: true },
    ], { yFmt: (x) => pct(x, 1), xFmt: (x) => date(String(x)), dots: true, yZero: true });
    const cols: Col<any>[] = [
      { key: "date", label: t("De", "From"), fmt: (x) => date(x) }, { key: "to", label: t("Até", "To"), fmt: (x) => date(x) },
      { key: "ret_opt", label: t("Otimizada", "Optimized"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
      { key: "ret_bench", label: "Bmrk", num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
      { key: "ret_init", label: t("Inicial", "Initial"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
      { key: "active", label: t("Ativo", "Active"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
      { key: "turnover", label: t("Giro", "Turnover"), num: true, fmt: (x) => pct(x, 1) },
      { key: "te_ex_ante", label: t("TE ex-ante", "Ex-ante TE"), num: true, fmt: (x) => pct(x, 2) },
      { key: "names", label: t("Ativos", "Names"), num: true },
      ...(b.periods.some((p: any) => p.error) ? [{ key: "error", label: t("Erro", "Error"), fmt: (x: any) => x ?? "" } as Col<any>] : []),
    ];
    return [el("div", { class: "pf-page" }, strip,
      card(t("Retorno acumulado", "Cumulative return"), null, chart),
      card(t("Períodos", "Periods"), null, table(b.periods, cols)),
      el("div", { class: "note" }, t("A tarefa é refeita em cada instantâneo do modelo com as exposições, covariância e riscos específicos daquela data e mantida até o próximo; retornos pelos preços ajustados; custo = bps × giro × 2. Índice = membros de hoje levados para trás pelo preço. Fora da amostra só no sentido do modelo: o universo e os fundamentos de valor são os de hoje.",
        "The task is re-run at each model snapshot with that date's exposures, covariance and specific risks and held to the next one; returns from adjusted prices; cost = bps × turnover × 2. Index = today's members carried back by price. Out of sample only as far as the model goes: the universe and the value fundamentals are today's.")))];
  }
}
