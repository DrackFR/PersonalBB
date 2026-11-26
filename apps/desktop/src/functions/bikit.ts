// What BI's screen (bi.ts) and its pages share: the screen handle, the taxonomy and My BI (one copy for every BI panel), loading and
// error lines, research rows and their menus.
import { api, post } from "../api";
import { bilingual, dateTime, srcText, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { settings } from "../state";
import type { ExportData, StatusInfo, View } from "../types";
import { el, fill, toast } from "../ui";
import { argsOf, calcId, hasPin, seriesCmd, togglePin, type Item, type MyBi, type Pin, type Prefs, type Taxonomy, type TaxNode, type Where } from "./bi-core";
import { rowTime } from "./bnef-core";
import { headlineText, rankItems, verdictOf } from "./newsai";

export const lang = (): "pt" | "en" => (settings.lang === "en" ? "en" : "pt");
export const L = (o: { pt?: string; en?: string } | null | undefined) => (o ? t(o.pt ?? "", o.en ?? o.pt ?? "") : "");
export const errText = (e: unknown) => bilingual(srcText(e instanceof Error ? e.message : String(e)));
export const http = (u: string | null | undefined): u is string => !!u && /^https?:\/\//i.test(u);
export function openUrl(u: string | null | undefined) {
  if (http(u)) window.open(u, "_blank", "noopener");
  else toast(t("Este item não tem link", "This item has no link"));
}
export const copy = (text: string, done = t("Copiado", "Copied")) =>
  void navigator.clipboard?.writeText(text).then(() => toast(done), () => toast(t("Não foi possível copiar", "Could not copy")));

// ------------------------------------------------------------------ shared data

let tax: { data: Taxonomy; at: number } | null = null;
/** The taxonomy when it is already here (so a page change draws the tree at once). */
export const taxonomyNow = () => tax?.data ?? null;
export async function taxonomy(signal: AbortSignal): Promise<Taxonomy> {
  if (tax && Date.now() - tax.at < 10 * 60_000) return tax.data;
  const data = await api<Taxonomy>("/api/bi/taxonomy", { signal });
  tax = { data, at: Date.now() };
  return data;
}

let my: MyBi | null = null;
export const myNow = () => my;
const MY_EVENT = "pbb:bi-my";
function setMy(d: MyBi) {
  my = d;
  window.dispatchEvent(new CustomEvent(MY_EVENT));
}
export const onMy = (v: View, fn: () => void) => {
  window.addEventListener(MY_EVENT, fn);
  v.onDispose(() => window.removeEventListener(MY_EVENT, fn));
};
export async function loadMy(signal?: AbortSignal): Promise<MyBi> {
  const d = await api<MyBi>("/api/bi/my", { signal });
  setMy(d);
  return d;
}
/** Save pins, marks or preferences; every BI panel of this window follows. Failures are shown and thrown. */
export async function saveMy(body: { pins?: Pin[]; save?: string; unsave?: string; prefs?: Prefs | Record<string, unknown> }): Promise<MyBi> {
  try {
    const d = await post<MyBi>("/api/bi/my", body.pins ? { ...body, pins: body.pins.map((p) => ({ kind: p.kind, id: p.id })) } : body);
    setMy(d);
    return d;
  } catch (e) {
    toast(errText(e));
    throw e;
  }
}
export const prefs = (): Prefs => my?.prefs ?? {};
export const isSaved = (it: Item) => (my ? my.saved.some((x) => x.key === it.key) : it.saved);

/** Whether the AI brief can run: key and consent (GET /api/ai/status), read once a minute. */
let ai: { ok: boolean; why: string; at: number } | null = null;
export const aiNow = () => ai;
export async function aiStatus(signal: AbortSignal): Promise<void> {
  if (ai && Date.now() - ai.at < 60_000) return;
  try {
    const s = await api<any>("/api/ai/status", { signal });
    const ok = !!s.key && !!s.consent?.given;
    ai = { ok, why: ok ? "" : s.key ? t("falta aceitar o envio de dados em ASK", "data consent not given in ASK") : t("sem chave de IA", "no AI key"), at: Date.now() };
  } catch (e) {
    if ((e as any)?.name !== "AbortError") ai = { ok: false, why: errText(e), at: Date.now() - 50_000 };
  }
}

// ------------------------------------------------------------------ the screen handle

/** What a BI panel keeps across its page changes. */
export interface PanelState { open: Set<string>; treeTop: number; view: string; region: string; coverage: string; sector: string; seen: boolean }

export interface Episode {
  title: string; url: string; duration_s: number | null; published_at: string | null; show: string; show_name: string; host: string; lang: string;
  summary: string | null; link: string | null;
}
/** What the Actions menu works on: the row clicked or focused last. */
export type Selection = { kind: "item"; rows: Item[]; i: number } | { kind: "series"; id: string; name: string; freq: string } | { kind: "company"; id: string; name: string } | null;

export interface Screen {
  v: View; where: Where; tax: Taxonomy; node: TaxNode | null; st: PanelState;
  /** False once the panel moved on: late answers are dropped. */
  alive(): boolean;
  go(w: Partial<Where>): void;
  status(s: StatusInfo): void;
  setExport(fn: (() => ExportData) | null): void;
  /** Numbered rows of the page ("<n> <GO>"). */
  setNumbers(fn: ((n: number) => boolean) | null): void;
  /** What the refresh timer and Actions → Refresh run (without the loading lines). */
  setRefresh(fn: (() => void) | null): void;
  open(rows: Item[], i: number): void;
  select(x: Selection): void;
  play(e: Episode): void;
  /** Url of the episode playing now. */
  playing(): string | null;
  onPlayer(fn: () => void): void;
  brief(ids: string[], title: string): void;
}

export const nodeName = (s: Screen, id: string | null | undefined) => {
  const n = s.tax.nodes.find((x) => x.id === id);
  return n ? L(n) : id ?? "";
};
export const optName = (o: { id: string; pt: string; en: string }[], id: string) => L(o.find((x) => x.id === id)) || id;

// ------------------------------------------------------------------ loading, errors, sources

export const errLine = (e: unknown, retry: () => void) => el("div", { class: "bi-err", role: "alert" }, errText(e), " ",
  el("button", { type: "button", class: "btn sm", onclick: retry }, t("Tentar de novo", "Retry")));
export const waitLine = (what = "") => el("div", { class: "bi-wait", "aria-busy": "true" }, t("Carregando", "Loading"), what ? ` ${what}` : "", "…");
export const emptyLine = (text: string) => el("div", { class: "bi-empty" }, text);
export const note = (text: string) => el("div", { class: "bi-note" }, text);

const newest = new WeakMap<HTMLElement, number>();
let loads = 0;
/** side: a block beside the page's main answer (its failure shows in place, not in the status line). */
export interface LoadOpts<T> { again?: (d: T) => boolean; everyMs?: number; tries?: number; timeoutMs?: number; side?: boolean }
/** Fetch into `host`: a loading line, then draw(d), or an error line with Retry. While again(d) is true the answer is asked for once
 *  more every few seconds. Returns a quiet reload (no loading line; an error leaves what is on screen and says so in the status). */
export function load<T = any>(s: Screen, host: HTMLElement, path: string | (() => string), what: string, draw: (d: T) => void, o: LoadOpts<T> = {}): () => void {
  let left = o.tries ?? 40;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let drawn = false;
  s.v.onDispose(() => { if (timer) clearTimeout(timer); });
  const run = async (quiet: boolean) => {
    const id = ++loads;
    newest.set(host, id);
    const mine = () => s.alive() && newest.get(host) === id;
    if (timer) clearTimeout(timer);
    if (!quiet) fill(host, waitLine(what));
    try {
      const d = await api<T>(typeof path === "function" ? path() : path, { signal: s.v.signal, timeoutMs: o.timeoutMs ?? 60_000 });
      if (!mine()) return;
      draw(d);
      drawn = true;
      if (o.again?.(d) && left-- > 0) timer = setTimeout(() => { if (mine()) void run(true); }, o.everyMs ?? 5000);
    } catch (e) {
      if ((e as any)?.name === "AbortError" || !mine()) return;
      const kept = quiet && drawn;
      if (!kept) fill(host, errLine(e, () => void run(false)));
      if (!o.side) s.status({ badge: "error", badgeText: kept ? t("atualização falhou", "refresh failed") : t("erro", "error"), source: what, base: errText(e) });
    }
  };
  void run(false);
  return () => void run(drawn);
}

/** "Fonte: … · dado … · lido …" under a block. */
export const srcLine = (o: { source: string; date?: string | null; at?: string | null; stale?: boolean; extra?: string }) => el("div", { class: "bi-src" },
  `${t("Fonte", "Source")}: ${o.source}`, o.date ? ` · ${t("dado", "data")} ${o.date}` : "", o.at ? ` · ${t("lido", "read")} ${dateTime(o.at)}` : "",
  o.stale ? ` · ${t("cópia antiga", "stale copy")}` : "", o.extra ? ` · ${o.extra}` : "");

/** "Key Data | More »" */
export const secHead = (title: string, more?: (() => void) | null, moreText = t("Mais »", "More »")) => el("div", { class: "bi-sh" },
  el("span", {}, more ? `${title} | ` : title), more ? el("button", { type: "button", class: "bi-more", onclick: more }, moreText) : null);

export const seg = (opts: { label: string; on: boolean; run: () => void; title?: string }[], label: string) => el("div", { class: "seg bi-seg", role: "group", "aria-label": label },
  ...opts.map((x) => el("button", { type: "button", class: x.on ? "on" : "", "aria-pressed": String(x.on), title: x.title, onclick: x.run }, x.label)));

/** An amber drop-down with its dark cap (reference #40). */
export const drop = (text: string, items: () => MenuItem[] | Promise<MenuItem[]>, label = "") => el("button", {
  type: "button", class: "bi-drop", title: label ? `${label}: ${text}` : text, "aria-haspopup": "menu",
  onclick: async (e: Event) => {
    const a = e.currentTarget as HTMLElement;
    const list = await items();
    if (a.isConnected) openMenu(a, list, { plain: true });
  },
}, el("span", { class: "bi-drop-tx" }, text), el("span", { class: "bi-drop-arr", "aria-hidden": "true" }, "▾"));

let pointer: HTMLElement | null = null;
/** A menu at the pointer (right-click), or under the row for the keyboard's menu key. */
export function menuAt(e: MouseEvent | KeyboardEvent, items: MenuItem[]) {
  e.preventDefault();
  e.stopPropagation();
  if (!pointer) { pointer = el("span", { class: "bi-ptr" }); document.body.append(pointer); }
  const a = pointer;
  const r = (e.target as HTMLElement).getBoundingClientRect();
  const at = e as MouseEvent;
  a.style.left = `${at.clientX || r.left + 8}px`;
  a.style.top = `${at.clientY || r.bottom}px`;
  openMenu(a, items, { plain: true });
}

// ------------------------------------------------------------------ menus

export const companyMenu = (s: Screen, id: string, name = ""): MenuItem[] => [
  { head: `${id}${name ? ` ${name}` : ""}`, label: t("Descrição (DESC)", "Description (DESC)"), run: () => s.v.run(`${id} DESC`) },
  { label: t("Comparáveis (COMP)", "Comparables (COMP)"), run: () => s.v.run(`${id} COMP`) },
  { label: t("Estimativas (EE)", "Estimates (EE)"), run: () => s.v.run(`${id} EE`) },
  { label: t("Empresas relacionadas (RELS)", "Related companies (RELS)"), run: () => s.v.run(`${id} RELS`) },
  { label: t("Gráfico (CHART)", "Chart (CHART)"), run: () => s.v.run(`${id} CHART`) },
  { label: t("Relatório de IA (RPT)", "AI report (RPT)"), sep: true, run: () => s.v.run(`RPT ${id}`) },
  { label: t("Pesquisa que cita a empresa", "Research that names the company"), run: () => s.go({ node: "", page: "research", view: "all", arg: argsOf({ ticker: id, days: "180" }) }) },
  { label: t("Carregar no grupo do painel", "Load into the panel's group"), run: () => s.v.link(id) },
  { label: t("Copiar código", "Copy code"), run: () => copy(id) },
];

export async function pinToggle(p: Pin) {
  const now = my ?? await loadMy();
  const on = !hasPin(now.pins, p);
  await saveMy({ pins: togglePin(now.pins, p) });
  toast(on ? t("Fixado em My BI", "Pinned to My BI") : t("Removido de My BI", "Removed from My BI"));
}
const quiet = (p: Promise<unknown>) => void p.catch(() => { /* the toast said it */ });
export const pinItem = (p: Pin): MenuItem => ({ label: my && hasPin(my.pins, p) ? t("Remover de My BI", "Remove from My BI") : t("Fixar em My BI", "Pin to My BI"), run: () => quiet(pinToggle(p)) });

export const seriesMenu = (s: Screen, x: { id: string; name: string; freq: string; node?: string | null }, extra: MenuItem[] = []): MenuItem[] => {
  const c = calcId(x.id);
  return [
    { head: x.name, label: t("Abrir a série (SERIES)", "Open the series (SERIES)"), run: () => s.v.run(seriesCmd(x.id, x.freq)) },
    ...extra,
    { label: t("Gráfico na biblioteca de dados", "Chart in the data library"), run: () => s.go({ node: x.node || s.where.node, page: "data", arg: [x.id] }) },
    { label: t("Variação em 12 meses (CALC YOY)", "12-month change (CALC YOY)"), disabled: !c, run: () => s.v.run(`CALC YOY( ${c} ) ${x.freq === "A" || x.freq === "Q" ? "MAX" : "10Y"}`) },
    { label: t("Painel da indústria", "Industry dashboard"), disabled: !x.node, run: () => s.go({ node: x.node ?? "", page: "home" }) },
    { ...pinItem({ kind: "series", id: x.id }), sep: true },
    { label: t("Copiar código da série", "Copy series id"), run: () => copy(x.id) },
  ];
};

export async function toggleSave(it: Item) {
  const on = !isSaved(it);
  await saveMy(on ? { save: it.key } : { unsave: it.key });
  toast(on ? t("Salvo em Meus relatórios salvos", "Saved to My Saved Reports") : t("Removido dos salvos", "Removed from the saved reports"));
}

export const itemMenu = (s: Screen, rows: Item[], i: number): MenuItem[] => {
  const it = rows[i];
  return [
    { head: it.publisher, label: t("Abrir o item", "Open the item"), run: () => s.open(rows, i) },
    { label: t("Abrir no site", "Open on site"), disabled: !http(it.url), run: () => openUrl(it.url) },
    { label: isSaved(it) ? t("Remover dos salvos", "Unsave report") : t("Salvar relatório", "Save report"), run: () => quiet(toggleSave(it)) },
    { label: t("Copiar link", "Copy link"), disabled: !http(it.url), run: () => copy(it.url, t("Link copiado", "Link copied")) },
    { label: t("Copiar título e link", "Copy title and link"), run: () => copy(`${it.title}\n${it.url}`) },
    { label: t(`Mais de ${it.publisher}`, `More from ${it.publisher}`), sep: true, run: () => s.go({ node: "", page: "research", view: "all", arg: argsOf({ feed: it.feed, days: "180" }) }) },
    ...it.nodes.slice(0, 4).map((n): MenuItem => ({ label: `${t("Indústria", "Industry")}: ${nodeName(s, n)}`, run: () => s.go({ node: n, page: "home" }) })),
    ...it.tickers.slice(0, 4).map((tk): MenuItem => ({ label: `${tk} DESC`, run: () => s.v.run(`${tk} DESC`) })),
  ];
};

// ------------------------------------------------------------------ research rows

/** The title as shown: the AI translation when it is on and there is one. */
export const titleNodes = (it: Item) => headlineText(it.title, verdictOf(it.key), { translate: !!prefs().translate });
/** Ask for the translations not here yet (only with the switch of BI's Settings on); redraw as they arrive. */
export function translate(s: Screen, items: Item[], redraw: () => void) {
  if (!prefs().translate || !items.length) return;
  void rankItems(items.map((x) => ({ id: x.key, title: x.title, summary: x.summary, source: x.publisher })), s.v.signal, () => { if (s.alive()) redraw(); });
}

export const tipOf = (s: Screen, it: Item) => [it.title,
  `${it.publisher} · ${optName(s.tax.kinds, it.kind)}${it.published_at ? ` · ${dateTime(it.published_at)}` : ` · ${t("sem data no feed", "no date in the feed")}`}`,
  it.authors.length ? it.authors.slice(0, 4).join(", ") : "", it.outlets > 1 ? t(`${it.outlets} veículos`, `${it.outlets} outlets`) : ""].filter(Boolean).join("\n");

/** One amber row: "14) Title … 09:08" (reference #40); `full` adds the kind and the publisher's code (the research page). */
export function itemRow(s: Screen, rows: Item[], i: number, n: number, o: { time?: boolean; full?: boolean } = {}): HTMLElement {
  const it = rows[i];
  const pick = () => s.select({ kind: "item", rows, i });
  return el("div", {
    class: `bi-row${o.full ? " full" : ""}`, role: "button", tabindex: "0", "data-key": it.key, title: tipOf(s, it),
    onclick: () => { pick(); s.open(rows, i); },
    onkeydown: (e: KeyboardEvent) => rowKey(e, () => { pick(); s.open(rows, i); }, () => { pick(); return itemMenu(s, rows, i); }),
    onfocus: pick,
    oncontextmenu: (e: MouseEvent) => { pick(); menuAt(e, itemMenu(s, rows, i)); },
  },
    el("span", { class: "bi-rn" }, `${n})`),
    el("span", { class: "bi-rt" }, isSaved(it) ? el("span", { class: "bi-star", title: t("Salvo", "Saved") }, "★ ") : null, ...titleNodes(it)),
    o.full ? el("span", { class: "bi-rk" }, optName(s.tax.kinds, it.kind)) : null,
    o.full ? el("span", { class: "bi-rc", title: it.publisher }, it.code) : null,
    o.time === false ? null : el("span", { class: "bi-rtime" }, rowTime(it.published_at, new Date(), settings.tz)));
}

/** A row's keys: Enter / Space opens it, the menu key its menu, ↑ / ↓ the next row. */
export function rowKey(e: KeyboardEvent, open: () => void, menu?: () => MenuItem[]) {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    e.stopPropagation();
    open();
  } else if (menu && (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10"))) menuAt(e, menu());
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    const me = e.currentTarget as HTMLElement;
    const all = [...(me.closest(".bi-main") ?? me.parentElement!).querySelectorAll<HTMLElement>(".bi-row")];
    const to = all[all.indexOf(me) + (e.key === "ArrowDown" ? 1 : -1)];
    if (!to) return;
    e.preventDefault();
    e.stopPropagation();
    to.focus();
  }
}

export const itemsExport = (s: Screen, name: string, rows: Item[]): ExportData => ({
  name,
  header: [t("Data", "Date"), t("Veículo", "Publisher"), t("Tipo", "Kind"), t("Título", "Title"), "Link", "Lead", t("Autores", "Authors"), t("Indústrias", "Industries"), t("Regiões", "Regions"), "Tickers",
           t("Uso", "Use")],
  rows: rows.slice(0, 2000).map((r) => [r.published_at, r.publisher, optName(s.tax.kinds, r.kind), r.title, r.url, r.summary, r.authors.join("; "), r.nodes.map((n) => nodeName(s, n)).join("; "),
    r.regions.join(" "), r.tickers.join(" "), t("título, link e lead; confira a licença do veículo", "title, link and lead; check the publisher's licence")]),
});
