// AI watchers (AF-5.4, docs/ai-watchers.md §3): WATCH.
//  * WATCH            — Inbox: what the watchers left (filing digests, scheduled reports and workflows), unread marked.
//  * WATCH SCHED      — Schedules: the saved jobs, "New schedule" (a report for a security, a saved workflow, or a
//                       workspace check — PBB-15: a deterministic diff of a workspace's tickers, no AI unless asked),
//                       Run now, and "Changes" (GET /api/ai/watch/workspace/<id>/diff: what changed, without running).
//  * WATCH SET        — Settings: the Background AI switch (with its declaration), filing digests, today's allowance.
// The tab lives in the tail (WATCH / WATCH SCHED / WATCH SET) so a workspace restores it. Titles and texts that come from
// the worker are model output: untrusted, always text nodes. Nothing here calls a model; every model call is the worker's.
import "./aiwatch.css";
import "./ai.css";
import { api, post, type ApiError } from "../api";
import { register, withMarket } from "../command";
import { dateTime, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { consentLine, icon, isConsentError, needsConsent } from "./ai";
import { openCommand } from "./embed";

// ------------------------------------------------------------------ shapes (contract §2)

type Kind = "digest" | "report" | "workflow" | "note" | "workspace_check";
type SKind = "report" | "workflow" | "workspace_check";
interface Item { id: string; ts: string; kind: Kind; title: string; text: string; security?: string | null; link?: string | null;
                 cost?: number | null; read: boolean; basis?: string | null }
interface Cadence { type: "daily" | "weekly" | "on_filing"; time?: string; weekday?: number }
interface Schedule { id: string; kind: SKind; security?: string | null; workflow_id?: string | null; params?: Record<string, string>;
                     title: string; cadence: Cadence; enabled: boolean; created?: string; last_run?: string | null;
                     last_status?: "ok" | "partial" | "failed" | "skipped" | null; last_note?: string | null; next_run?: string | null;
                     // workspace_check only
                     workspace_id?: string; workspace_name?: string; tickers?: string[]; panel_commands?: string[]; summarize?: boolean;
                     baseline?: string | null; last_check?: { at?: string | null; changes?: number | null; tickers?: number } | null }
interface WsChange { key: string; type: "filing" | "trigger" | "price_move"; ticker: string; id?: number; subject?: string | null;
                     importance?: string | null; change?: number; since?: string; date?: string; command?: string }
interface WsDiff { workspace_id: string; workspace_name?: string; schedule_id?: string | null; prev_at?: string | null; has_changes: boolean;
                   baseline: boolean; changes: WsChange[]; added?: string[]; removed?: string[]; uncovered?: string[]; truncated?: number }
interface WState {
  enabled: boolean; digests: boolean; unread: number; auto_off?: string | null;
  consent?: { given: boolean; at?: string | null; version?: number; required_version?: number };
  allowance?: { cap_usd: number; spent_today: number; reserved_now?: number };
  running?: { schedule: string; since?: string } | null;
}
interface WfParam { name: string; type: string; label?: string; default?: string }
interface Wf { id: string; title: string; description?: string; params: WfParam[]; builtin?: boolean }
interface Ctl { reload(silent: boolean): Promise<void> }
/** What the three tabs share: the worker state, the AI status (general consent), and the panel head. */
interface Shared { v: View; st: WState; ai: any; setUnread(n: number): void; paintHead(): void; refreshState(): Promise<void>; go(tails: string[]): void }

type Tab = "inbox" | "sched" | "set";
const TABS: [Tab, string[], string, string][] = [["inbox", [], "Caixa de entrada", "Inbox"], ["sched", ["SCHED"], "Agendamentos", "Schedules"], ["set", ["SET"], "Ajustes", "Settings"]];

const errMsg = (e: unknown) => String((e as Error)?.message ?? e);
const statusOf = (e: unknown) => (e as ApiError)?.status;
const lang = () => (settings.lang === "en" ? "en" : "pt");
const enc = encodeURIComponent;
const usd = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : `US$ ${num(x, d)}`);
const costText = (x: number | null | undefined) => (x == null || !(x > 0) ? "" : usd(x, x < 0.1 ? 3 : 2));
const MAX_DEFAULT = 10;

/** Persists over re-renders of the panel (the tab switch re-renders). */
let unreadOnly = false;

let aiSt: any = null;
const loadAi = (signal: AbortSignal) => api("/api/ai/status", { signal }).then((s) => (aiSt = s)).catch(() => aiSt);

// ------------------------------------------------------------------ small helpers

const eye = () => {
  const tpl = document.createElement("template");
  tpl.innerHTML = '<svg class="wi-tic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/></svg>';
  return tpl.content.firstElementChild as SVGSVGElement;
};

/** "5 min ago" for the past; the date after a week. */
function ago(iso: string | null | undefined): string {
  if (!iso) return "";
  const ms = Date.now() - Date.parse(iso);
  if (!Number.isFinite(ms)) return "";
  const m = Math.round(ms / 60000);
  if (m < 1) return t("agora", "now");
  if (m < 60) return t(`há ${m} min`, `${m} min ago`);
  const h = Math.round(m / 60);
  if (h < 24) return t(`há ${h} h`, `${h} h ago`);
  const d = Math.round(h / 24);
  return d < 7 ? t(`há ${d} d`, `${d} d ago`) : dateTime(iso);
}
/** "in 3 h" for the future ("due" when it is already past). */
function ahead(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso) - Date.now();
  if (!Number.isFinite(ms)) return "—";
  const m = Math.round(ms / 60000);
  if (m < 1) return t("agora", "due now");
  if (m < 60) return t(`em ${m} min`, `in ${m} min`);
  const h = Math.round(m / 60);
  if (h < 24) return t(`em ${h} h`, `in ${h} h`);
  const d = Math.round(h / 24);
  return d < 7 ? t(`em ${d} d`, `in ${d} d`) : dateTime(iso);
}

// weekday 0..6: Monday = 0 (Python's datetime.weekday(), the worker's side; see "Clarifications (UI)")
const DAYS: [string, string][] = [["segundas", "Mondays"], ["terças", "Tuesdays"], ["quartas", "Wednesdays"], ["quintas", "Thursdays"],
                                  ["sextas", "Fridays"], ["sábados", "Saturdays"], ["domingos", "Sundays"]];
const dayName = (i: number) => t(...(DAYS[i] ?? ["?", "?"]));
function cadenceText(c: Cadence | undefined): string {
  if (!c) return "—";
  if (c.type === "daily") return t(`Todo dia às ${c.time ?? "?"}`, `Every day at ${c.time ?? "?"}`);
  if (c.type === "weekly") return t(`${cap(dayName(c.weekday ?? 0))} às ${c.time ?? "?"}`, `${dayName(c.weekday ?? 0)} at ${c.time ?? "?"}`);
  if (c.type === "on_filing") return t("A cada documento novo (CVM/SEC)", "On each new filing (CVM/SEC)");
  return String(c.type ?? "—");
}
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

const KIND: Record<Kind, { cls: string; label: () => string }> = {
  digest: { cls: "info", label: () => t("resumo", "digest") },
  report: { cls: "manual", label: () => t("relatório", "report") },
  workflow: { cls: "manual", label: () => "workflow" },
  note: { cls: "warn", label: () => t("aviso", "note") },
  workspace_check: { cls: "info", label: () => "workspace" },
};
const kindOf = (k: string) => KIND[(k as Kind) in KIND ? (k as Kind) : "note"];

const RUN: Record<string, { cls: string; label: () => string }> = {
  ok: { cls: "ok", label: () => "ok" },
  partial: { cls: "warn", label: () => t("parcial", "partial") },
  failed: { cls: "error", label: () => t("falhou", "failed") },
  skipped: { cls: "manual", label: () => t("pulado", "skipped") },
};

const FACTS: Record<SKind, () => string> = {
  report: () => t("Um relatório de pesquisa completo é escrito a cada execução e guardado em RPT.", "A full research report is written on each run and kept in RPT."),
  workflow: () => t("O workflow roda como uma conversa do ASK, com as perguntas dele.", "The workflow runs as an ASK conversation, with its own questions."),
  workspace_check: () => t("Compara, sem IA, os documentos do ALRT, os gatilhos do SALT e os últimos fechamentos dos tickers com a checagem anterior. Sem mudança, não custa nada e nada chega na caixa de entrada; com mudanças, chega um item com a lista (uma vez por conjunto de mudanças).",
                           "Compares, without AI, the ALRT filings, SALT triggers and last closes of the tickers with the previous check. No change costs nothing and posts nothing; with changes, one inbox item lists them (once per set of changes)."),
};

function parseSecurity(raw: string): string | null {
  const toks = raw.trim().toUpperCase().split(/\s+/).filter(Boolean);
  return toks.length ? withMarket(toks[0], toks[1])[0] : null;
}

// ------------------------------------------------------------------ the panel

async function screen(v: View, tab: Tab) {
  loading(v, "WATCH");
  let st: WState;
  try {
    [st] = await Promise.all([api<WState>("/api/ai/watch", { signal: v.signal }), loadAi(v.signal)]);
    // Digests and scheduled runs are written in the language the worker has stored: keep it in step with the terminal's.
    if ((st as { lang?: string }).lang && (st as { lang?: string }).lang !== lang()) {
      try { st = await post<WState>("/api/ai/watch", { lang: lang() }, {}, { signal: v.signal }); } catch { /* next visit */ }
    }
  } catch (e) {
    if (v.signal.aborted) return;
    fill(v.tool, eye(), el("b", { class: "wi-tt" }, t("Vigias de IA", "AI watchers")), el("span", { class: "tb-spacer" }));
    if (statusOf(e) === 404) {
      v.body.replaceChildren(el("div", { class: "empty" }, t("Este worker ainda não tem os vigias de IA. Atualize o PersonalBB.", "This worker does not have AI watchers yet. Update PersonalBB.")));
      return;
    }
    return showError(v, e);
  }
  if (v.signal.aborted) return;

  const inboxN = el("span", { class: "n" });
  const S: Shared = {
    v, st, ai: aiSt,
    setUnread(n) { S.st.unread = Math.max(0, n); S.paintHead(); },
    paintHead() {
      const n = S.st.unread;
      fill(v.tool, eye(), el("b", { class: "wi-tt" }, t("Vigias de IA", "AI watchers")),
        n > 0 ? el("span", { class: "badge info wi-unread", title: t(`${n} não lidas`, `${n} unread`) }, String(n)) : null,
        el("span", { class: "tb-spacer" }));
      v.subtitle(n > 0 ? t(`${n} ${n === 1 ? "não lida" : "não lidas"}`, `${n} unread`) : t("nenhuma não lida", "none unread"));
      inboxN.textContent = n > 0 ? String(n) : "";
      inboxN.hidden = n <= 0;
      v.status({ source: "WATCH", base: S.st.enabled ? t("IA em segundo plano ligada", "background AI on") : t("IA em segundo plano desligada", "background AI off"),
                 badge: S.st.enabled ? "fresh" : "manual", badgeText: S.st.enabled ? t("ligada", "on") : t("desligada", "off") });
    },
    async refreshState() {
      try { S.st = await api<WState>("/api/ai/watch", { signal: v.signal }); } catch { /* keep the last state */ }
      S.paintHead();
    },
    go: (tails) => v.retail(tails),
  };

  const tabs = el("div", { class: "tabs wi-tabs", role: "tablist" }, ...TABS.map(([id, tails, pt, en]) =>
    el("button", { type: "button", class: `tab${id === tab ? " on" : ""}`, role: "tab", "aria-selected": String(id === tab), "data-tab": id,
                   onclick: () => { if (id !== tab) v.retail(tails); } }, t(pt, en), id === "inbox" ? inboxN : null)));
  const main = el("div", { class: "wi-main" });
  v.body.replaceChildren(el("div", { class: "wi" }, tabs, main));
  S.paintHead();

  const ctl: Ctl = tab === "inbox" ? inbox(S, main) : tab === "sched" ? schedules(S, main) : settingsTab(S, main);
  await ctl.reload(false);
  if (v.signal.aborted) return;

  // refresh every 60 s while the panel is visible, and when the tab or the window gets focus back
  let last = Date.now();
  const visible = () => document.visibilityState === "visible" && v.body.isConnected && v.body.getClientRects().length > 0;
  const refresh = async () => {
    if (v.signal.aborted || !visible() || Date.now() - last < 2000) return;
    last = Date.now();
    await S.refreshState();
    await ctl.reload(true);
  };
  const timer = setInterval(() => void refresh(), 60_000);
  const onVis = () => { if (document.visibilityState === "visible") void refresh(); };
  window.addEventListener("focus", onVis);
  document.addEventListener("visibilitychange", onVis);
  v.onDispose(() => { clearInterval(timer); window.removeEventListener("focus", onVis); document.removeEventListener("visibilitychange", onVis); });
}

// ------------------------------------------------------------------ Inbox

function inbox(S: Shared, main: HTMLElement): Ctl {
  const v = S.v;
  let items: Item[] = [];
  let failed = "";
  const expanded = new Set<string>();
  const list = el("div", { class: "wi-list" });

  const segBtn = (on: boolean, label: string, click: () => void) =>
    el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), onclick: click }, label);
  const bar = el("div", { class: "wi-bar" });
  const paintBar = () => {
    const markAll = el("button", { class: "btn sm", disabled: S.st.unread <= 0, onclick: () => void readAll() },
      icon("check", "", 1.7), t("Marcar tudo como lido", "Mark all read")) as HTMLButtonElement;
    fill(bar,
      el("div", { class: "seg sm", role: "group", "aria-label": t("Filtro", "Filter") },
        segBtn(!unreadOnly, t("Todas", "All"), () => setFilter(false)),
        segBtn(unreadOnly, `${t("Não lidas", "Unread")}${S.st.unread > 0 ? ` (${S.st.unread})` : ""}`, () => setFilter(true))),
      el("span", { class: "tb-spacer" }),
      markAll,
      el("button", { class: "ibtn", title: t("Atualizar", "Refresh"), "aria-label": t("Atualizar", "Refresh"), onclick: () => void load(false) }, icon("regen", "", 1.6)));
  };
  main.replaceChildren(bar, list);

  async function setFilter(on: boolean) {
    if (unreadOnly === on) return;
    unreadOnly = on;
    paintBar();
    await load(false);
  }

  async function mark(ids: string[] | "all", read: boolean) {
    const d = await post<{ unread: number }>("/api/ai/watch/inbox/read", { ids, read }, {}, { signal: v.signal });
    S.setUnread(d.unread ?? 0);
    paintBar();
  }
  async function readOne(it: Item) {
    if (it.read) return;
    try {
      await mark([it.id], true);
      it.read = true;
      paintList();
    } catch (e) { if (!v.signal.aborted) toast(errMsg(e), 5000); }
  }
  async function readAll() {
    try {
      await mark("all", true);
      for (const it of items) it.read = true;
      if (unreadOnly) await load(true); else paintList();
    } catch (e) { if (!v.signal.aborted) toast(errMsg(e), 5000); }
  }

  function activate(it: Item) {
    if (it.link) openCommand(it.link);
    else if (!expanded.delete(it.id)) expanded.add(it.id);
    if (!it.read) void readOne(it); else if (!it.link) paintList();
  }

  function row(it: Item): HTMLElement {
    const k = kindOf(it.kind);
    const open = expanded.has(it.id);
    const text = el("div", { class: "wi-text" }, it.text ?? "");
    const more = el("button", { type: "button", class: "wi-more", hidden: true, "aria-expanded": String(open),
                                onclick: (e: Event) => { e.stopPropagation(); if (!expanded.delete(it.id)) expanded.add(it.id); paintList(); } },
      icon("caret", "wi-caret", 1.8), open ? t("Mostrar menos", "Show less") : t("Mostrar tudo", "Show all")) as HTMLButtonElement;
    const meta = [it.security ?? "", ago(it.ts), costText(it.cost), it.basis === "headline" ? t("só pelo título", "from the headline") : ""].filter(Boolean).join(" · ");
    const r = el("div", { class: `wi-row${it.read ? "" : " unread"}${open ? " open" : ""}`, "data-id": it.id, "data-kind": it.kind, onclick: () => activate(it) },
      el("div", { class: "wi-row-h" },
        it.read ? el("i", { class: "wi-dot-sp" }) : el("i", { class: "dot info wi-dot", title: t("não lida", "unread") }),
        el("span", { class: `badge ${k.cls} wi-kind` }, k.label()),
        el("button", { type: "button", class: "wi-title", title: it.link ? t(`Abrir ${it.link}`, `Open ${it.link}`) : t("Mostrar o texto", "Show the text"),
                       onclick: (e: Event) => { e.stopPropagation(); activate(it); } }, it.title || "—",
          it.link ? icon("open", "wi-go", 1.6) : null),
        el("span", { class: "wi-meta", title: dateTime(it.ts) }, meta)),
      el("div", { class: "wi-body" }, text, more));
    r.dataset.clamp = "1";
    return r;
  }

  function emptyState(): HTMLElement {
    if (failed) return el("div", { class: "empty" }, el("div", { class: "down" }, failed), el("div", { class: "ex" },
      el("button", { class: "btn sm", onclick: () => void load(false) }, t("Tentar de novo", "Try again"))));
    if (unreadOnly) return el("div", { class: "empty wi-empty" }, el("div", {}, t("Nada novo por aqui.", "Nothing unread.")),
      el("div", { class: "ex" }, el("button", { class: "btn sm", onclick: () => void setFilter(false) }, t("Ver todas", "Show all"))));
    return el("div", { class: "empty wi-empty" },
      el("div", {}, t("A caixa de entrada está vazia.", "The inbox is empty.")),
      el("div", { class: "wi-empty-t" }, t("Aqui chega o que os vigias fazem sozinhos enquanto o PersonalBB está aberto: resumos de documentos novos (CVM e SEC) das empresas da sua lista de alertas, e os relatórios e workflows que você agendar.",
                                           "What the watchers do by themselves while PersonalBB is open lands here: digests of new filings (CVM and SEC) of the companies in your alerts list, and the reports and workflows you schedule.")),
      !S.st.enabled
        ? el("div", { class: "note warn wi-note", role: "note" },
            el("span", {}, t("A IA em segundo plano está desligada: nada chega aqui até você ligá-la em Ajustes.", "Background AI is off: nothing arrives here until you turn it on in Settings.")), " ",
            el("button", { class: "btn sm", onclick: () => S.go(["SET"]) }, icon("settings", "", 1.6), t("Abrir Ajustes", "Open Settings")))
        : el("div", { class: "wi-empty-t" }, t("Ainda nada: os resumos aparecem quando um documento novo sai, e os agendamentos depois da hora marcada.",
                                              "Nothing yet: digests show up when a new filing arrives, and scheduled runs after their time.")));
  }

  function paintList() {
    if (!items.length) { list.replaceChildren(emptyState()); return; }
    list.replaceChildren(...items.map(row));
    // the expander only shows on texts that the 3-line clamp actually cuts (or that are open)
    requestAnimationFrame(() => {
      for (const r of list.querySelectorAll<HTMLElement>(".wi-row")) {
        const text = r.querySelector<HTMLElement>(".wi-text")!, more = r.querySelector<HTMLButtonElement>(".wi-more")!;
        more.hidden = !(r.classList.contains("open") || text.scrollHeight > text.clientHeight + 1);
      }
    });
  }

  async function load(silent: boolean) {
    try {
      const d = await api<{ items: Item[]; unread: number }>(`/api/ai/watch/inbox?${unreadOnly ? "unread=1&" : ""}limit=100`, { signal: v.signal });
      if (v.signal.aborted) return;
      items = d.items ?? [];
      failed = "";
      S.setUnread(d.unread ?? 0);
    } catch (e) {
      if (v.signal.aborted) return;
      if (silent) return;
      items = [];
      failed = errMsg(e);
    }
    paintBar();
    paintList();
  }

  paintBar();
  return { reload: load };
}

// ------------------------------------------------------------------ Schedules

function schedules(S: Shared, main: HTMLElement): Ctl {
  const v = S.v;
  let items: Schedule[] = [];
  let max = MAX_DEFAULT;
  let failed = "";
  let wfs: Wf[] | null = null;
  let formOpen = false;

  const top = el("div", { class: "wi-top" });
  const msg = el("div", { class: "wi-msg", role: "status" });
  const formBox = el("div", { class: "wi-formbox" });
  const tableBox = el("div", { class: "wi-tablebox" });
  main.replaceChildren(top, msg, formBox, tableBox);

  const say = (node: Node | string | null) => { msg.replaceChildren(...(node == null ? [] : [node instanceof Node ? node : el("div", { class: "note warn wi-note" }, node)])); };

  function paintTop() {
    const full = items.length >= max;
    fill(top,
      !S.st.enabled
        ? el("div", { class: "note warn wi-note", role: "note" },
            el("span", {}, t("A IA em segundo plano está desligada: os agendamentos não vão rodar até você ligá-la.", "Background AI is off: schedules will not run until you turn it on.")), " ",
            el("button", { class: "btn sm", onclick: () => S.go(["SET"]) }, icon("settings", "", 1.6), t("Abrir Ajustes", "Open Settings")))
        : null,
      el("div", { class: "wi-bar" },
        el("span", { class: "wi-count" }, `${items.length} ${t("de", "of")} ${max} ${t("agendamentos", "schedules")}`),
        full ? el("span", { class: "wi-limit", role: "status" }, t("Limite atingido: apague um agendamento para criar outro.", "Limit reached: delete a schedule to create another.")) : null,
        el("span", { class: "tb-spacer" }),
        el("button", { class: "btn sm primary", disabled: full || formOpen, onclick: () => { formOpen = true; say(null); paintTop(); paintForm(); } },
          t("Novo agendamento", "New schedule"))));
  }

  // ---- the new-schedule form
  async function ensureWorkflows(): Promise<Wf[]> {
    if (wfs) return wfs;
    const d = await api<{ items?: Wf[]; builtin?: Record<string, Wf[]> }>("/api/ai/workflows", { signal: v.signal });
    wfs = [...(d.builtin?.[lang()] ?? []).map((w) => ({ ...w, builtin: true })), ...(d.items ?? [])].filter((w) => w && w.id);
    return wfs;
  }

  function paintForm() {
    if (!formOpen) { formBox.replaceChildren(); return; }
    let kind: SKind = "report";
    let wf: Wf | null = null;
    const inputs = new Map<string, HTMLInputElement>();

    const err = el("div", { class: "wi-ferr", role: "alert" });
    const sec = el("input", { class: "field wi-sec", maxlength: "24", spellcheck: "false", "aria-label": t("Ativo do relatório", "Security of the report"),
                              placeholder: t("ativo — ex.: WEGE3, AAPL US", "security — e.g. WEGE3, AAPL US") }) as HTMLInputElement;
    const wfSel = el("select", { class: "field wi-wf", "aria-label": "Workflow" }) as HTMLSelectElement;
    const paramsBox = el("div", { class: "wi-params" });
    const wsSlug = (s: string) => s.trim().replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 64);
    const readSavedViews = (): Record<string, any> => {
      try { const x = JSON.parse(localStorage.getItem("pbb.views") || "{}"); return x && typeof x === "object" ? x : {}; } catch { return {}; }
    };
    const wsListId = `wi-ws-${Math.random().toString(36).slice(2, 8)}`;
    const wsList = el("datalist", { id: wsListId }, ...Object.keys(readSavedViews()).map((n) => el("option", { value: n })));
    const wsName = el("input", { class: "field wi-ws", maxlength: "80", spellcheck: "false", list: wsListId, "aria-label": t("Nome do workspace", "Workspace name"),
                                 placeholder: t("workspace — ex.: Bancos", "workspace — e.g. Banks") }) as HTMLInputElement;
    const wsTickers = el("input", { class: "field wi-ws-tk", maxlength: "600", spellcheck: "false", "aria-label": t("Tickers do workspace", "Workspace tickers"),
                                    placeholder: t("tickers — ex.: ITUB4, BBAS3, BBDC4", "tickers — e.g. ITUB4, BBAS3, BBDC4") }) as HTMLInputElement;
    const wsCmds = el("input", { class: "field wi-ws-cmd", maxlength: "600", spellcheck: "false", "aria-label": t("Comandos dos painéis (opcional)", "Panel commands (optional)"),
                                 placeholder: t("painéis (opcional) — ex.: ITUB4 GP; BBAS3 DES", "panels (optional) — e.g. ITUB4 GP; BBAS3 DES") }) as HTMLInputElement;
    const wsAi = el("input", { type: "checkbox", class: "wi-ws-ai" }) as HTMLInputElement;
    const wsBox = el("div", { class: "wi-wsbox" },
      wsList,
      el("div", { class: "wi-frow" }, wsName, wsTickers),
      el("div", { class: "wi-frow" }, wsCmds,
        el("label", { class: "wi-check", title: t("Com mudanças, pede ao modelo mais barato um resumo de 2–3 frases (segundo plano, dentro da reserva). Sem isso a checagem não usa IA.",
                                                   "With changes, asks the cheapest model for a 2–3 sentence summary (background, inside the allowance). Without it the check uses no AI.") },
          wsAi, t("Resumo com IA quando houver mudanças", "AI summary when something changed"))));
    const cadSel = el("select", { class: "field", "aria-label": t("Frequência", "Cadence") },
      el("option", { value: "daily" }, t("Todo dia", "Every day")), el("option", { value: "weekly" }, t("Toda semana", "Every week")),
      el("option", { value: "on_filing" }, t("A cada documento novo (CVM/SEC)", "On each new filing (CVM/SEC)"))) as HTMLSelectElement;
    const dayOpts = el("select", { class: "field", "aria-label": t("Dia da semana", "Weekday") },
      ...DAYS.map((_, i) => el("option", { value: String(i) }, cap(dayName(i))))) as HTMLSelectElement;
    const time = el("input", { class: "field", type: "time", value: "08:30", "aria-label": t("Hora (horário do computador)", "Time (computer's local time)") }) as HTMLInputElement;
    const save = el("button", { class: "btn primary", disabled: items.length >= max }, t("Salvar", "Save")) as HTMLButtonElement;
    const cancel = el("button", { class: "btn", onclick: () => { formOpen = false; paintTop(); paintForm(); } }, t("Cancelar", "Cancel"));

    const kindSeg = el("div", { class: "seg sm", role: "group", "aria-label": t("Tipo", "Kind") });
    const facts = el("div", { class: "wi-facts" });
    const paintKind = () => {
      fill(kindSeg,
        el("button", { type: "button", class: kind === "report" ? "on" : "", "aria-pressed": String(kind === "report"), "data-kind": "report", onclick: () => { kind = "report"; paintKind(); } },
          t("Relatório de um ativo", "Report on a security")),
        el("button", { type: "button", class: kind === "workflow" ? "on" : "", "aria-pressed": String(kind === "workflow"), "data-kind": "workflow", onclick: () => { kind = "workflow"; paintKind(); void loadWf(); } },
          t("Workflow salvo", "Saved workflow")),
        el("button", { type: "button", class: kind === "workspace_check" ? "on" : "", "aria-pressed": String(kind === "workspace_check"), "data-kind": "workspace_check",
                       onclick: () => { kind = "workspace_check"; paintKind(); } },
          t("Checagem de workspace", "Workspace check")));
      sec.hidden = kind !== "report";
      wfSel.hidden = kind !== "workflow";
      paramsBox.hidden = kind !== "workflow";
      wsBox.hidden = kind !== "workspace_check";
      facts.textContent = FACTS[kind]();
      // "on a new filing" only makes sense for a report of a security
      const onFiling = cadSel.querySelector<HTMLOptionElement>('option[value="on_filing"]')!;
      onFiling.disabled = kind !== "report";
      if (kind !== "report" && cadSel.value === "on_filing") cadSel.value = "daily";
      paintCad();
    };
    const paintCad = () => {
      time.hidden = cadSel.value === "on_filing";
      dayOpts.hidden = cadSel.value !== "weekly";
    };
    cadSel.addEventListener("change", paintCad);

    const placeholder = (p: WfParam) => (p.type === "period" ? "1Y" : p.type === "date" ? "AAAA-MM-DD" : p.type === "tickers" ? "VALE3, PETR4" : p.type === "ticker" ? "WEGE3" : "");
    const paintParams = () => {
      inputs.clear();
      if (!wf) { paramsBox.replaceChildren(); return; }
      fill(paramsBox, ...(wf.params ?? []).map((p) => {
        const inp = el("input", { class: "field", value: p.default ?? "", placeholder: placeholder(p), "data-param": p.name }) as HTMLInputElement;
        inputs.set(p.name, inp);
        return el("label", { class: "wi-f" }, el("span", { class: "wi-f-l" }, `$${p.name}${p.label ? ` — ${p.label}` : ""}`), inp);
      }), wf.description ? el("div", { class: "wi-f-d" }, wf.description) : null);
    };
    async function loadWf() {
      if (wfSel.options.length) return;
      try {
        const all = await ensureWorkflows();
        if (v.signal.aborted) return;
        const mine = all.filter((w) => !w.builtin), ready = all.filter((w) => w.builtin);
        const group = (label: string, xs: Wf[]) => xs.length ? el("optgroup", { label }, ...xs.map((w) => el("option", { value: w.id }, w.title))) : null;
        fill(wfSel, group(t("Meus workflows", "My workflows"), mine), group(t("Workflows prontos", "Ready-made workflows"), ready));
        if (!all.length) { err.textContent = t("Nenhum workflow salvo. Crie um em ASK → Workflows.", "No saved workflows. Create one in ASK → Workflows."); return; }
        wf = all.find((w) => w.id === wfSel.value) ?? all[0];
        paintParams();
      } catch (e) { if (!v.signal.aborted) err.textContent = errMsg(e); }
    }
    wfSel.addEventListener("change", () => { wf = (wfs ?? []).find((w) => w.id === wfSel.value) ?? null; paintParams(); });

    save.onclick = async () => {
      err.textContent = "";
      const cadence: Cadence = cadSel.value === "on_filing" ? { type: "on_filing" }
        : cadSel.value === "weekly" ? { type: "weekly", time: time.value, weekday: Number(dayOpts.value) } : { type: "daily", time: time.value };
      if (cadence.type !== "on_filing" && !/^\d{2}:\d{2}$/.test(cadence.time ?? "")) { err.textContent = t("Informe a hora.", "Enter the time."); time.focus(); return; }
      const body: Record<string, unknown> = { kind, cadence, enabled: true };
      if (kind === "report") {
        const s = parseSecurity(sec.value);
        if (!s) { err.textContent = t("Digite um ativo, como WEGE3.", "Type a security, such as WEGE3."); sec.focus(); return; }
        body.security = s;
      } else if (kind === "workspace_check") {
        const name = wsName.value.trim();
        const tks = wsTickers.value.toUpperCase().split(/[\s,;]+/).filter(Boolean);
        if (!name) { err.textContent = t("Dê um nome ao workspace.", "Name the workspace."); wsName.focus(); return; }
        if (!tks.length) { err.textContent = t("Informe ao menos um ticker.", "Give at least one ticker."); wsTickers.focus(); return; }
        const savedViews = readSavedViews();
        const matched = savedViews[name] ?? Object.entries(savedViews).find(([k]) => wsSlug(k) === wsSlug(name))?.[1];
        const rawId = typeof matched?.id === "string" && matched.id ? matched.id : name;
        const wid = wsSlug(rawId);
        if (wid) body.workspace_id = wid;
        body.workspace_name = name;
        body.tickers = tks;
        body.panel_commands = wsCmds.value.split(";").map((x) => x.trim()).filter(Boolean);
        body.summarize = wsAi.checked;
      } else {
        if (!wf) { err.textContent = t("Escolha um workflow.", "Choose a workflow."); return; }
        body.workflow_id = wf.id;
        body.params = Object.fromEntries([...inputs].map(([k, x]) => {
          const p = wf!.params.find((q) => q.name === k);
          return [k, p?.type === "ticker" || p?.type === "tickers" ? x.value.trim().toUpperCase() : x.value.trim()];
        }));
      }
      save.disabled = true;
      try {
        await post<Schedule>("/api/ai/watch/schedules", body, {}, { signal: v.signal });
        formOpen = false;
        paintTop();
        paintForm();
        toast(t("Agendamento salvo", "Schedule saved"));
        await load(true);
      } catch (e) {
        if (v.signal.aborted) return;
        save.disabled = false;
        if (isConsentError(e)) err.replaceChildren(consentLine());
        else err.textContent = errMsg(e);
      }
    };

    paintKind();
    formBox.replaceChildren(el("div", { class: "card wi-form" },
      el("div", { class: "cap" }, t("Novo agendamento", "New schedule")),
      el("div", { class: "wi-frow" }, kindSeg, sec, wfSel),
      paramsBox,
      wsBox,
      el("div", { class: "wi-frow" },
        el("span", { class: "wi-f-l" }, t("Quando", "When")), cadSel, dayOpts, time,
        el("span", { class: "wi-f-d" }, t("Horário do computador. Só roda com o PersonalBB aberto; um horário perdido roda uma vez na próxima abertura (até 36 h depois).",
                                         "Computer's local time. Runs only while PersonalBB is open; a missed slot runs once at the next start (up to 36 h late)."))),
      err,
      facts,
      el("div", { class: "wi-acts" }, save, cancel)));
    sec.focus();
  }

  // ---- the table
  const specOf = (s: Schedule, enabled: boolean) => ({ id: s.id, kind: s.kind, cadence: s.cadence, enabled,
    ...(s.kind === "report" ? { security: s.security }
      : s.kind === "workspace_check" ? { workspace_id: s.workspace_id, workspace_name: s.workspace_name, tickers: s.tickers ?? [],
                                         panel_commands: s.panel_commands ?? [], summarize: !!s.summarize, baseline: s.baseline ?? undefined }
      : { workflow_id: s.workflow_id, params: s.params ?? {} }) });

  /** "Changes": the deterministic diff of a workspace since its last check (nothing runs, nothing is stored, no AI). */
  const diffs = new Map<string, WsDiff | string>();
  async function showDiff(s: Schedule, b: HTMLButtonElement) {
    if (!s.workspace_id) return;
    if (diffs.has(s.id)) { diffs.delete(s.id); paintTable(); return; }
    b.disabled = true;
    try { diffs.set(s.id, await api<WsDiff>(`/api/ai/watch/workspace/${enc(s.workspace_id)}/diff`, { signal: v.signal })); }
    catch (e) { if (v.signal.aborted) return; diffs.set(s.id, errMsg(e)); }
    if (!v.signal.aborted) paintTable();
  }
  const changeText = (c: WsChange): string => c.type === "filing"
    ? t(`documento novo${c.importance === "high" ? " (alta)" : ""}: ${c.subject ?? "—"}`, `new filing${c.importance === "high" ? " (high)" : ""}: ${c.subject ?? "—"}`)
    : c.type === "trigger" ? t(`regra do SALT disparada (#${c.id})`, `SALT rule fired (#${c.id})`)
    : `${c.change != null ? `${c.change > 0 ? "+" : ""}${num(c.change * 100, 1)}%` : "—"} (${c.since ?? "?"} → ${c.date ?? "?"})`;
  function diffRow(s: Schedule, cols: number): HTMLElement | null {
    const d = diffs.get(s.id);
    if (d === undefined) return null;
    const body = typeof d === "string" ? el("div", { class: "note warn wi-note" }, d)
      : el("div", { class: "wi-diff" },
          el("div", { class: "wi-diff-h" },
            el("span", { class: `badge ${d.has_changes ? "info" : "manual"}` }, d.baseline ? t("sem referência", "no baseline") : d.has_changes ? t(`${d.changes.length} mudança(s)`, `${d.changes.length} change(s)`) : t("sem mudanças", "no changes")),
            el("span", { class: "wi-f-d" }, d.prev_at ? t(`desde ${dateTime(d.prev_at)} · sem IA`, `since ${dateTime(d.prev_at)} · no AI`) : t("a primeira execução guarda a referência · sem IA", "the first run records the baseline · no AI"))),
          d.changes.length ? el("ul", { class: "wi-diff-l" }, ...d.changes.map((c) => el("li", {},
            el("span", { class: "tkchip" }, c.ticker), el("span", { class: "wi-diff-t" }, changeText(c)),
            c.command ? el("button", { type: "button", class: "btn ghost sm", onclick: () => openCommand(c.command!) }, c.command) : null))) : null,
          d.uncovered?.length ? el("div", { class: "wi-f-d" }, t(`Sem cotação guardada: ${d.uncovered.join(", ")}`, `No stored quote: ${d.uncovered.join(", ")}`)) : null);
    return el("tr", { class: "wi-diffrow" }, el("td", { colspan: String(cols) }, body));
  }

  function paintTable() {
    if (failed) { fill(tableBox, el("div", { class: "empty" }, el("div", { class: "down" }, failed),
      el("div", { class: "ex" }, el("button", { class: "btn sm", onclick: () => void load(false) }, t("Tentar de novo", "Try again"))))); return; }
    const run = S.st.running;
    const running = run ? el("div", { class: "wi-running", role: "status" }, el("i", { class: "dot info ai-live" }),
      t("Rodando agora: ", "Running now: "), items.find((x) => x.id === run.schedule)?.title ?? run.schedule) : null;
    if (!items.length) {
      fill(tableBox, running, el("div", { class: "empty wi-empty" },
        el("div", {}, t("Nenhum agendamento.", "No schedules.")),
        el("div", { class: "wi-empty-t" }, t("Um agendamento roda sozinho enquanto o PersonalBB está aberto: um relatório de pesquisa de um ativo, ou um workflow seu, todo dia, toda semana ou quando sair um documento novo (só relatórios). O resultado chega na caixa de entrada.",
                                              "A schedule runs by itself while PersonalBB is open: a research report on a security, or one of your workflows, every day, every week or when a new filing arrives (reports only). The result lands in the inbox.")),
        el("div", { class: "ex" }, el("button", { class: "btn sm primary", disabled: formOpen, onclick: () => { formOpen = true; paintTop(); paintForm(); } }, t("Novo agendamento", "New schedule")))));
      return;
    }
    const th = (label: string, cls = "") => el("th", { class: cls }, label);
    const tr = (s: Schedule) => {
      const rs = s.last_status ? RUN[s.last_status] : null;
      const sw = el("input", { class: "switch", type: "checkbox", checked: s.enabled, "aria-label": t(`Ativar ${s.title}`, `Enable ${s.title}`) }) as HTMLInputElement;
      sw.addEventListener("change", async () => {
        sw.disabled = true;
        try { Object.assign(s, await post<Schedule>("/api/ai/watch/schedules", specOf(s, sw.checked), {}, { signal: v.signal })); say(null); }
        catch (e) { if (v.signal.aborted) return; sw.checked = !sw.checked; say(errMsg(e)); }
        finally { sw.disabled = false; if (!v.signal.aborted) paintTable(); }
      });
      const runBtn = el("button", { class: "btn sm", disabled: !!run, title: run ? t("Algo já está rodando", "Something is already running") : t("Rodar agora (conta na reserva de segundo plano)", "Run now (counts against the background allowance)"),
                                    onclick: () => void runNow(s, runBtn as HTMLButtonElement) }, icon("spark", "", 1.5), t("Rodar agora", "Run now")) as HTMLButtonElement;
      const del = el("button", { class: "ibtn sm wi-del", title: t("Apagar", "Delete"), "aria-label": t(`Apagar ${s.title}`, `Delete ${s.title}`),
                                 onclick: () => void remove(s) }, icon("trash", "", 1.6));
      const diffBtn = s.kind === "workspace_check"
        ? el("button", { class: `btn sm${diffs.has(s.id) ? " on" : ""}`, "aria-expanded": String(diffs.has(s.id)),
                         title: t("O que mudou desde a última checagem (não roda nada, sem IA)", "What changed since the last check (runs nothing, no AI)"),
                         onclick: (e: Event) => void showDiff(s, e.currentTarget as HTMLButtonElement) }, t("Mudanças", "Changes")) as HTMLButtonElement
        : null;
      const main = el("tr", { class: s.enabled ? "" : "wi-off", "data-id": s.id },
        el("td", { class: "wi-st", title: s.title }, el("span", {}, s.title)),
        el("td", { class: "lbl" }, cadenceText(s.cadence)),
        el("td", { class: "lbl wi-col-next", title: s.next_run ? dateTime(s.next_run) : "" }, s.enabled ? ahead(s.next_run) : t("pausado", "paused")),
        el("td", { class: "lbl wi-col-last", title: [s.last_run ? dateTime(s.last_run) : "", s.last_note ?? ""].filter(Boolean).join(" · ") },
          s.last_run ? ago(s.last_run) : t("nunca", "never"), " ",
          rs ? el("span", { class: `badge ${rs.cls} wi-run`, title: s.last_note ?? "", "data-status": s.last_status }, rs.label()) : null),
        el("td", { class: "wi-sw" }, sw),
        el("td", { class: "wi-acts-c" }, diffBtn, runBtn, del));
      const extra = diffRow(s, 6);
      return extra ? [main, extra] : [main];
    };
    fill(tableBox, running, el("div", { class: "wi-scroll" }, el("table", { class: "grid wi-tbl" },
      el("thead", {}, el("tr", {}, th(t("Agendamento", "Schedule")), th(t("Quando", "When")), th(t("Próxima", "Next"), "wi-col-next"), th(t("Última", "Last"), "wi-col-last"),
                            th(t("Ativo", "On")), th(""))),
      el("tbody", {}, ...items.flatMap(tr)))));
  }

  async function runNow(s: Schedule, btn: HTMLButtonElement) {
    btn.disabled = true;
    say(null);
    try {
      await post(`/api/ai/watch/schedules/${enc(s.id)}/run`, {}, {}, { signal: v.signal });
      toast(t("Rodando: o resultado chega na caixa de entrada.", "Running: the result will land in the inbox."));
      await S.refreshState();
      await load(true);
    } catch (e) {
      if (v.signal.aborted) return;
      btn.disabled = false;
      say(statusOf(e) === 409
        ? t("Algo já está rodando agora. Espere terminar e tente de novo.", "Something is already running. Wait for it to finish and try again.")
        : isConsentError(e) ? consentLine() : errMsg(e));
    }
  }
  async function remove(s: Schedule) {
    if (!confirm(t(`Apagar o agendamento “${s.title}”? Não dá para desfazer.`, `Delete the schedule “${s.title}”? This cannot be undone.`))) return;
    try {
      await post(`/api/ai/watch/schedules/${enc(s.id)}/delete`, {}, {}, { signal: v.signal });
      items = items.filter((x) => x.id !== s.id);
      say(null);
      paintTop();
      paintTable();
    } catch (e) { if (!v.signal.aborted) say(errMsg(e)); }
  }

  async function load(silent: boolean) {
    try {
      const d = await api<{ items: Schedule[]; max?: number }>("/api/ai/watch/schedules", { signal: v.signal });
      if (v.signal.aborted) return;
      items = d.items ?? [];
      max = d.max ?? MAX_DEFAULT;
      failed = "";
    } catch (e) {
      if (v.signal.aborted) return;
      if (silent) return;
      items = [];
      failed = errMsg(e);
    }
    paintTop();
    paintTable();
  }

  return { reload: load };
}

// ------------------------------------------------------------------ Settings

function settingsTab(S: Shared, main: HTMLElement): Ctl {
  const v = S.v;
  const root = el("div", { class: "wi-set" });
  main.replaceChildren(root);
  let declOpen = false;
  let err: Node | string | null = null;

  const save = async (patch: { enabled?: boolean; digests?: boolean }) => {
    const r = await post<WState>("/api/ai/watch", patch, {}, { signal: v.signal });
    S.st = { ...S.st, ...r };
    S.paintHead();
  };

  const DECL: [string, string][] = [
    ["Os metadados e o texto dos documentos novos (CVM e SEC) das empresas da sua lista de alertas, quando os resumos de documentos estão ligados.",
     "The metadata and text of new filings (CVM and SEC) of the companies in your alerts watch list, when filing digests are on."],
    ["O que cada agendamento que você criar envia: as consultas de dados de um relatório sobre a empresa dele; as perguntas e os dados de um workflow.",
     "Whatever each schedule you create sends: a report's data calls about its company; a workflow's questions and data."],
    ["Tudo vai à Anthropic com a sua própria chave, cobrado a você, dentro da reserva diária de segundo plano (ASK → Ajustes).",
     "Everything goes to Anthropic with your own key, billed to you, inside the daily background allowance (ASK → Settings)."],
    ["Só acontece enquanto o PersonalBB está aberto.", "It happens only while PersonalBB is open."],
    ["Relatórios e resumos nunca leem dados pessoais; um workflow agendado usa a permissão de carteira do ASK como ela estiver na hora de rodar.",
     "Reports and digests never read personal data; a scheduled workflow uses the ASK portfolio permission as it is when it runs."],
    ["Você pode desligar aqui a qualquer momento; desligar retira este consentimento.", "You can turn it off here at any time; turning it off withdraws this consent."],
  ];

  function declaration(): HTMLElement {
    const decErr = el("div", { class: "wi-ferr", role: "alert" });
    const agree = el("button", { class: "btn primary", onclick: async () => {
      agree.disabled = true;
      try { await save({ enabled: true }); declOpen = false; err = null; paint(); }
      catch (e) { if (v.signal.aborted) return; agree.disabled = false; if (isConsentError(e)) decErr.replaceChildren(consentLine()); else decErr.textContent = errMsg(e); }
    } }, t("Concordo, ligar", "I agree, turn on")) as HTMLButtonElement;
    return el("div", { class: "card wi-decl", role: "group", "aria-label": t("Declaração da IA em segundo plano", "Background AI declaration") },
      el("div", { class: "cap" }, t("Antes de ligar: o que a IA em segundo plano envia sozinha", "Before you turn it on: what background AI sends by itself")),
      el("ul", { class: "wi-decl-l" }, ...DECL.map((x) => el("li", {}, t(...x)))),
      decErr,
      el("div", { class: "wi-acts" }, agree, el("button", { class: "btn", onclick: () => { declOpen = false; paint(); } }, t("Cancelar", "Cancel"))));
  }

  const rowOf = (label: string, desc: Node | string | null, ctl: Node | null) => el("div", { class: "wi-srow" },
    el("div", { class: "wi-sl" }, el("span", { class: "wi-st-t" }, label), desc ? el("span", { class: "wi-st-d" }, desc) : null),
    el("div", { class: "wi-sc" }, ctl));

  function paint() {
    const st = S.st;
    const blocked = needsConsent(aiSt);
    const bg = el("input", { class: "switch", type: "checkbox", checked: st.enabled, disabled: blocked, "aria-label": t("IA em segundo plano", "Background AI") }) as HTMLInputElement;
    bg.addEventListener("change", async () => {
      if (bg.checked) { bg.checked = false; declOpen = true; err = null; paint(); return; }
      bg.disabled = true;
      try { await save({ enabled: false }); err = null; } catch (e) { if (v.signal.aborted) return; bg.checked = true; err = errMsg(e); }
      paint();
    });
    const dg = el("input", { class: "switch", type: "checkbox", checked: st.digests, disabled: !st.enabled || blocked, "aria-label": t("Resumos de documentos", "Filing digests") }) as HTMLInputElement;
    dg.addEventListener("change", async () => {
      dg.disabled = true;
      try { await save({ digests: dg.checked }); err = null; } catch (e) { if (v.signal.aborted) return; dg.checked = !dg.checked; err = errMsg(e); }
      paint();
    });

    const al = st.allowance;
    const pct = al && al.cap_usd > 0 ? Math.max(0, Math.min(100, (al.spent_today / al.cap_usd) * 100)) : 0;
    const bar = el("div", { class: `bar-fill l wi-bar-r${pct >= 85 ? " wi-bar-hi" : ""}`, role: "progressbar", "aria-label": t("Gasto de hoje contra a reserva", "Today's spend against the allowance"),
                            "aria-valuenow": pct.toFixed(0) });
    bar.style.setProperty("--fill", `${pct.toFixed(1)}%`);
    const allow = al ? el("div", { class: "wi-allow" },
      el("div", { class: "wi-allow-t" },
        el("b", {}, usd(al.spent_today, 3)), el("span", {}, `${t("de", "of")} ${usd(al.cap_usd)} ${t("gastos hoje", "spent today")}`),
        al.reserved_now ? el("span", { class: "wi-allow-r" }, `· ${t("reservado agora", "reserved now")} ${usd(al.reserved_now, 3)}`) : null),
      bar)
      : el("div", { class: "wi-st-d" }, t("A reserva do dia não está disponível neste worker.", "The daily allowance is not available on this worker."));

    fill(root,
      el("div", { class: "sect" }, t("IA em segundo plano", "Background AI")),
      rowOf(t("Ligar a IA em segundo plano", "Turn on background AI"),
        t("Os vigias leem o que chega e rodam seus agendamentos sem você clicar. Desligada, nada roda sozinho.",
          "The watchers read what arrives and run your schedules without you clicking. Off, nothing runs by itself."),
        blocked ? consentLine() : bg),
      declOpen ? declaration() : null,
      st.enabled && st.consent?.at ? el("div", { class: "wi-st-d wi-consent-at" }, `${t("Consentimento dado em", "Consent given on")} ${dateTime(st.consent.at)}.`) : null,
      rowOf(t("Resumos de documentos novos (CVM e SEC)", "Digests of new filings (CVM and SEC)"),
        t("Duas ou três frases sobre cada documento novo das empresas da sua lista de alertas. Até 20 por dia; documentos com mais de 14 dias não entram.",
          "Two or three sentences on each new filing of the companies in your alerts list. Up to 20 a day; filings older than 14 days are not digested."), dg),
      err ? (err instanceof Node ? err : el("div", { class: "note warn wi-note", role: "alert" }, err)) : null,
      el("div", { class: "sect" }, t("Gasto de hoje em segundo plano", "Today's background spend")),
      allow,
      el("div", { class: "wi-allow-l" }, t("A reserva diária se ajusta em ", "The daily allowance is set in "),
        el("button", { class: "wi-link", type: "button", onclick: () => openCommand("ASK") }, t("ASK → Ajustes", "ASK → Settings")), ". ",
        t("Ao acabar, os vigias param até amanhã e avisam uma vez na caixa de entrada.", "When it is used up, the watchers stop until tomorrow and say so once in the inbox.")),
      st.auto_off ? el("div", { class: "note warn wi-note", role: "note" }, `${t("Neste perfil (teste/desenvolvimento) os vigias não rodam sozinhos", "In this profile (test/development) the watchers do not run by themselves")}: ${st.auto_off}`) : null,
      el("div", { class: "note info wi-note wi-open", role: "note" }, t("Os vigias rodam só enquanto o PersonalBB está aberto.", "Watchers run only while PersonalBB is open.")));
  }

  paint();
  return {
    async reload(silent) {
      await loadAi(v.signal);
      if (v.signal.aborted || (silent && declOpen)) return;
      paint();
    },
  };
}

// ------------------------------------------------------------------ registration

register({
  name: "WATCH",
  title: ["Vigias de IA", "AI watchers"],
  aliases: ["WATCHERS", "AIWATCH"],
  tails: ["SCHED", "SET"],
  usage: "WATCH · WATCH SCHED · WATCH SET",
  examples: ["WATCH", "WATCH SCHED"],
  help: [
    "Vigias de IA: a primeira função de IA que trabalha sem um clique seu, e só enquanto o PersonalBB está aberto. Caixa de entrada (WATCH) mostra o que os vigias deixaram: resumos de documentos novos (CVM e SEC) das empresas da sua lista de alertas, e os relatórios e workflows que você agendou, com marca de não lida; clicar numa linha abre o que ela aponta (um relatório, uma conversa do ASK, os documentos) e a marca como lida; Marcar tudo como lido e o filtro Não lidas ajudam a limpar, e a lista se atualiza a cada minuto. Agendamentos (WATCH SCHED): um relatório de pesquisa de um ativo ou um workflow salvo do ASK, todo dia, toda semana (a hora é a do computador) ou, para relatórios, quando sair um documento novo; até 10, com liga/desliga, Rodar agora e Apagar. Ajustes (WATCH SET): o interruptor da IA em segundo plano, que só liga depois de você ler a declaração do que é enviado sozinho (os documentos novos da sua lista de alertas e o que cada agendamento envia), o interruptor dos resumos de documentos e o gasto de hoje contra a reserva diária, que se ajusta em ASK → Ajustes. Tudo usa a sua própria chave, cobrada a você, dentro da reserva; um horário perdido com o app fechado roda uma vez na próxima abertura (até 36 h depois).",
    "AI watchers: the first AI feature that works without a click of yours, and only while PersonalBB is open. The Inbox (WATCH) shows what the watchers left: digests of new filings (CVM and SEC) of the companies in your alerts list, and the reports and workflows you scheduled, with an unread mark; clicking a row opens what it points to (a report, an ASK conversation, the documents) and marks it read; Mark all read and the Unread filter help clear it, and the list refreshes every minute. Schedules (WATCH SCHED): a research report on a security or a saved ASK workflow, every day, every week (the time is the computer's) or, for reports, when a new filing arrives; up to 10, each with an on/off switch, Run now and Delete. Settings (WATCH SET): the Background AI switch, which turns on only after you read the declaration of what is sent by itself (new filings from your alerts list and whatever each schedule sends), the filing-digests switch, and today's spend against the daily allowance, which is set in ASK → Settings. Everything uses your own key, billed to you, inside the allowance; a slot missed while the app was closed runs once at the next start (up to 36 h late).",
  ],
  async render(v) {
    const tails = (v.ctx.tails ?? []).map((x) => x.toUpperCase());
    return screen(v, tails.includes("SCHED") ? "sched" : tails.includes("SET") ? "set" : "inbox");
  },
});
