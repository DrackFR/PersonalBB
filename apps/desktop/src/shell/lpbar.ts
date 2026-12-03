// The Launchpad bar: the whole content of the Launcher window (launcher.ts), which is a window of its own.
// Two rows, as on the terminal: the title row — "09:50:21 Launchpad - View 2 (New view)", ≡ Options, _ and × — light grey
// while the window has the focus and charcoal without it, the part that moves the window; and the dark tool row: Save View,
// Views ▾, the amber <Add Component> field, the worksheet library (folder), undo / redo, the page tabs and +.
// <Add Component> lists the usual components by group while it is empty; typing searches every function (a security may come
// first: "PETR4 GP") and the securities. Choosing one opens it as a window of its own (LpBarHost.add).
// Menus and lists hang below the bar, so the window must grow first: LpBarHost.room().
import "./lpbar.css";
import { api, isTauri } from "../api";
import { registry, lookup, secLabel } from "../command";
import { t } from "../format";
import { openMenu, type MenuItem, type MenuOpts } from "../menus";
import { settings } from "../state";
import { el } from "../ui";
import { rankFunctions } from "./fuzzy";
import { isInternal } from "./internalfn";
import { svgIcon } from "./topbar";

export interface LpBarHost {
  /** "View 2 (New view)". */
  title(): string;
  saveView(): void;
  /** Menus of Views ▾ and ≡ Options (`anchor`: the button, for a group that opens in the menu's place). */
  viewItems(anchor: HTMLElement): MenuItem[];
  optionItems(anchor: HTMLElement): MenuItem[];
  /** Open a command line as a component window; false (the text stays) when it is not one. */
  add(cmd: string): boolean;
  library(): void;
  undo(): void;
  redo(): void;
  canUndo(): boolean;
  canRedo(): boolean;
  pages(): { cur: number; names: string[] };
  openPage(i: number): void;
  addPage(): void;
  pageItems(i: number): MenuItem[];
  minimize(): void;
  close(): void;
  /** Make the window `px` taller than the bar and resolve once it is. */
  room(px: number): Promise<void>;
  /** The note in the title row was clicked. */
  noteClick?(): void;
}

export interface LpBar {
  root: HTMLElement;
  input: HTMLInputElement;
  paint(): void;
  /** A short message in the title row, in place of the title (`ms` 0: until the next one). */
  note(text: string, ms?: number): void;
  /** Ask for a name under the bar (null: cancelled). */
  askText(label: string, initial: string): Promise<string | null>;
  /** Ask a question with buttons; the index of the one pressed (-1: cancelled). */
  askChoice(text: string, buttons: string[]): Promise<number>;
  /** Open a menu under `anchor`, with room for it. */
  menu(anchor: HTMLElement, items: MenuItem[], opts?: MenuOpts): void;
  /** A list, a menu or a question is open under the bar. */
  busy(): boolean;
}

/** Components listed while <Add Component> is empty. */
const GROUPS: { label: [pt: string, en: string]; codes: string[] }[] = [
  { label: ["Monitores", "Monitors"], codes: ["W", "WLIB", "WSL", "WEI", "MMAP"] },
  { label: ["Gráficos", "Charts"], codes: ["GP", "G", "CCRV", "SEAG"] },
  { label: ["Câmbio e juros", "FX and rates"], codes: ["FXIP", "FXFC", "FXFM", "FRD", "ALLQ", "FXCA", "OVML", "WCR", "CRPR", "SDRV"] },
  { label: ["Commodities e documentos", "Commodities and documents"], codes: ["COMM", "CT", "CFVL", "LINE", "DSET", "BNEF", "DS", "DOCV"] },
  { label: ["Notícias e mensagens", "News and messages"], codes: ["FIRS", "TOP", "REGS", "NSE", "BI", "IB"] },
];

interface Hit { code: string; title: string; cmd: string }
type Row = { head: string } | Hit;

interface SecHit { ticker: string; name?: string; desc?: string; desc_en?: string }

function component(code: string): Hit | null {
  const def = registry.get(code) ?? lookup(code) ?? [...registry.values()].find((d) => d.aliases?.includes(code));
  return def && !isInternal(def) ? { code, title: t(...def.title), cmd: code } : null;
}

/** Height of a full list or menu under the bar. */
const DROP = 440;

export function createLpBar(host: LpBarHost): LpBar {
  // ---- title row
  const title = el("span", { class: "lpb-title" });
  const optTx = el("span");
  const optBtn = el("button", { type: "button", class: "lpb-opt", "aria-haspopup": "menu",
                                onclick: () => menu(optBtn, host.optionItems(optBtn), { alignRight: true }) }, svgIcon("menu", 12), optTx);
  const minBtn = el("button", { type: "button", class: "lpb-wb", onclick: () => host.minimize() }, svgIcon("min", 12));
  const closeBtn = el("button", { type: "button", class: "lpb-wb lpb-x", onclick: () => host.close() }, svgIcon("close", 12));
  minBtn.hidden = !isTauri; // a browser pop-up has the browser's own buttons
  const head = el("div", { class: "lpb-head", "data-tauri-drag-region": "deep" }, title, optBtn, minBtn, closeBtn);

  // ---- tool row
  const saveTx = el("span");
  const saveBtn = el("button", { type: "button", class: "lpb-b", onclick: () => host.saveView() }, svgIcon("save", 12), saveTx);
  const viewsTx = el("span");
  const viewsBtn = el("button", { type: "button", class: "lpb-b", "aria-haspopup": "menu", onclick: () => menu(viewsBtn, host.viewItems(viewsBtn)) },
    viewsTx, el("i", { class: "lpb-dd", "aria-hidden": "true" }));
  const input = el("input", { class: "lpb-add", type: "text", spellcheck: "false", autocomplete: "off", role: "combobox", "aria-expanded": "false", "aria-controls": "lpb-ac" }) as HTMLInputElement;
  const libBtn = el("button", { type: "button", class: "lpb-ib", onclick: () => host.library() }, svgIcon("folder", 13));
  const undoBtn = el("button", { type: "button", class: "lpb-ib", onclick: () => host.undo() }, svgIcon("undo", 13)) as HTMLButtonElement;
  const redoBtn = el("button", { type: "button", class: "lpb-ib", onclick: () => host.redo() }, svgIcon("redo", 13)) as HTMLButtonElement;
  const tabs = el("div", { class: "lpb-tabs", role: "tablist" });
  const pageAdd = el("button", { type: "button", class: "lpb-ib lpb-padd", onclick: () => host.addPage() }, svgIcon("plus", 12));
  const sep = () => el("i", { class: "lpb-sep", "aria-hidden": "true" });
  const body = el("div", { class: "lpb-body" }, saveBtn, viewsBtn, input, libBtn, sep(), undoBtn, redoBtn, sep(), tabs, pageAdd);
  const root = el("div", { class: "lpb", role: "toolbar" }, head, body);

  // drag.js stops a mousedown on the title row before any document listener sees it: close what is open here first.
  head.addEventListener("mousedown", (e) => {
    if ((e.target as Element).closest("button")) return;
    closeList();
    document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
  }, true);

  function menu(anchor: HTMLElement, items: MenuItem[], opts: MenuOpts = {}) {
    closeList();
    if (anchor.classList.contains("open")) return openMenu(anchor, items, { plain: true, ...opts }); // toggles it closed
    const rows = items.length + items.filter((it) => it.head).length;
    void host.room(Math.min(DROP, rows * 25 + items.filter((it) => it.sep).length * 10 + 24)).then(() => openMenu(anchor, items, { plain: true, ...opts }));
  }

  // ---- <Add Component>
  const ac = el("ul", { class: "lpb-ac", id: "lpb-ac", role: "listbox", hidden: true });
  document.body.append(ac);
  let rows: Row[] = [];
  let hits: Hit[] = [];
  let sel = -1;
  let seq = 0;
  let secs: { q: string; hits: Hit[] } = { q: "", hits: [] };
  let timer = 0;

  function closeList() {
    clearTimeout(timer);
    ++seq;
    ac.hidden = true;
    sel = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  const typed = () => input.value.trim().toUpperCase();

  function build() {
    const raw = typed();
    rows = [];
    if (!raw) {
      for (const g of GROUPS) {
        const items = g.codes.map(component).filter((x): x is Hit => !!x);
        if (items.length) rows.push({ head: t(...g.label) }, ...items);
      }
    } else {
      const words = raw.split(/\s+/), last = words[words.length - 1], first = words.slice(0, -1).join(" ");
      const ranked = rankFunctions(last, registry.values(), { limit: 12, skip: (d) => isInternal(d) || d.name === "LP" });
      const exact = ranked.some((r) => r.item.name === last || r.item.aliases?.includes(last));
      const fns = ranked.map((r): Hit => ({ code: first ? `${first} ${r.item.name}` : r.item.name, title: t(...r.item.title), cmd: first ? `${first} ${r.item.name}` : r.item.name }));
      const asTyped: Hit = { code: raw, title: t("Abrir em uma janela", "Open in a window"), cmd: raw };
      const list = (first && !exact) || !fns.length ? [asTyped, ...fns] : fns;
      const found = secs.q === raw ? secs.hits : [];
      if (list.length) rows.push({ head: t("Funções", "Functions") }, ...list);
      if (found.length) rows.push({ head: t("Ativos", "Securities") }, ...found);
    }
    hits = rows.filter((r): r is Hit => "cmd" in r);
  }

  async function showList() {
    const mine = ++seq;
    build();
    if (!hits.length) return closeList();
    await host.room(DROP);
    if (mine !== seq || document.activeElement !== input) return;
    paintList();
  }

  function paintList() {
    build();
    sel = Math.min(sel, hits.length - 1);
    let i = -1;
    ac.replaceChildren(...rows.map((r) => {
      if ("head" in r) return el("li", { class: "lpb-ac-cat", role: "presentation" }, r.head);
      const k = ++i;
      return el("li", { role: "option", id: `lpb-o${k}`, class: "", "aria-selected": "false",
        onmousedown: (e: Event) => { e.preventDefault(); add(r.cmd); },
        onmousemove: () => { if (sel !== k) { sel = k; mark(false); } } }, el("b", {}, r.code), el("span", {}, r.title));
    }));
    ac.hidden = false;
    placeList();
    input.setAttribute("aria-expanded", "true");
    mark();
  }

  function placeList() {
    if (ac.hidden) return;
    const r = input.getBoundingClientRect();
    const up = document.body.classList.contains("lp-up");
    const w = Math.min(innerWidth - 8, Math.max(r.width, 340));
    Object.assign(ac.style, { left: `${Math.max(4, Math.min(r.left, innerWidth - w - 4))}px`, width: `${w}px`,
                              top: up ? "auto" : `${r.bottom + 1}px`, bottom: up ? `${innerHeight - r.top + 1}px` : "auto",
                              maxHeight: `${Math.max(80, up ? r.top - 6 : innerHeight - r.bottom - 6)}px` });
  }
  window.addEventListener("resize", placeList);

  function mark(scroll = true) {
    ac.querySelectorAll<HTMLElement>("li[role='option']").forEach((li, k) => {
      li.classList.toggle("on", k === sel);
      li.setAttribute("aria-selected", String(k === sel));
      if (scroll && k === sel) li.scrollIntoView({ block: "nearest" });
    });
    if (sel >= 0) input.setAttribute("aria-activedescendant", `lpb-o${sel}`);
    else input.removeAttribute("aria-activedescendant");
  }

  /** Securities that match what is typed (one word), added under the functions when they come. */
  function findSecs() {
    clearTimeout(timer);
    const q = typed();
    if (q.length < 2 || /\s/.test(q)) return;
    timer = window.setTimeout(async () => {
      try {
        const res = await api<{ items: SecHit[] }>(`/api/search?q=${encodeURIComponent(q)}`);
        secs = { q, hits: res.items.slice(0, 8).map((s) => ({ code: s.ticker, cmd: s.ticker, title: (settings.lang === "en" ? s.desc_en : s.desc) || s.name || secLabel(s.ticker) })) };
        if (typed() === q && !ac.hidden) paintList();
      } catch { /* worker busy or offline: the functions are enough */ }
    }, 160);
  }

  function add(cmd: string) {
    const line = cmd.trim();
    if (!line) return;
    closeList();
    if (host.add(line)) input.value = "";
    else input.select();
  }

  input.addEventListener("input", () => { sel = -1; findSecs(); void showList(); });
  input.addEventListener("mousedown", () => { if (ac.hidden) setTimeout(() => void showList(), 0); });
  input.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== input) closeList(); }, 140));
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (ac.hidden) return void showList();
      if (!hits.length) return;
      sel = sel < 0 ? (e.key === "ArrowDown" ? 0 : hits.length - 1) : (sel + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length;
      mark();
    } else if (e.key === "Tab" && !e.shiftKey && !ac.hidden && hits.length && typed()) {
      e.preventDefault();
      input.value = `${hits[Math.max(0, sel)].cmd} `;
      sel = -1;
      void showList();
    } else if (e.key === "Enter") {
      e.preventDefault();
      add(sel >= 0 && hits[sel] && !ac.hidden ? hits[sel].cmd : input.value);
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (!ac.hidden) closeList();
      else input.value = "";
    }
  });

  // ---- questions under the bar
  let dlg: HTMLElement | null = null;
  let endDlg: (() => void) | null = null;
  async function ask<T>(make: (done: (v: T) => void) => HTMLElement, none: T): Promise<T> {
    endDlg?.();
    closeList();
    await host.room(96);
    return new Promise((ok) => {
      const done = (v: T) => {
        endDlg = null;
        dlg?.remove();
        dlg = null;
        ok(v);
      };
      endDlg = () => done(none);
      dlg = make(done);
      dlg.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(none); } });
      document.body.append(dlg);
      const r = root.getBoundingClientRect();
      if (document.body.classList.contains("lp-up")) dlg.style.bottom = `${innerHeight - r.top + 1}px`;
      else dlg.style.top = `${r.bottom + 1}px`;
      dlg.querySelector<HTMLElement>("input, button")?.focus();
      dlg.querySelector("input")?.select();
    });
  }
  const askText = (label: string, initial: string) => ask<string | null>((done) => {
    const field = el("input", { class: "lpb-field", type: "text", value: initial, maxlength: "40", spellcheck: "false", "aria-label": label }) as HTMLInputElement;
    return el("form", { class: "lpb-dlg", onsubmit: (e: Event) => { e.preventDefault(); done(field.value.trim() || null); } },
      el("label", {}, label), field,
      el("button", { type: "submit", class: "lpb-b" }, "OK"),
      el("button", { type: "button", class: "lpb-b", onclick: () => done(null) }, t("Cancelar", "Cancel")));
  }, null);
  const askChoice = (text: string, buttons: string[]) => ask<number>((done) => el("div", { class: "lpb-dlg", role: "alertdialog", "aria-label": text },
    el("label", {}, text), ...buttons.map((b, i) => el("button", { type: "button", class: "lpb-b", onclick: () => done(i) }, b)),
    el("button", { type: "button", class: "lpb-b", onclick: () => done(-1) }, t("Cancelar", "Cancel"))), -1);

  // ---- title: the clock (settings.tz) and the view, or a note
  let fmt: { key: string; f: Intl.DateTimeFormat } | null = null;
  function clock(): string {
    if (fmt?.key !== settings.tz) {
      const opts = { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" } as const;
      let f: Intl.DateTimeFormat;
      try { f = new Intl.DateTimeFormat("en-GB", { ...opts, timeZone: settings.tz }); } catch { f = new Intl.DateTimeFormat("en-GB", opts); }
      fmt = { key: settings.tz, f };
    }
    return fmt.f.format(new Date());
  }
  let noteTx = "", noteEnd = 0;
  function paintTitle() {
    if (noteTx && noteEnd && Date.now() > noteEnd) noteTx = "";
    title.textContent = noteTx || `${clock()} Launchpad - ${host.title()}`;
    title.classList.toggle("note", !!noteTx);
    title.title = title.textContent;
  }
  title.addEventListener("click", () => { if (noteTx) host.noteClick?.(); });
  function note(text: string, ms = 4000) {
    noteTx = text;
    noteEnd = ms ? Date.now() + ms : 0;
    paintTitle();
  }
  setInterval(paintTitle, 1000);
  const focus = () => document.body.classList.toggle("win-focus", document.hasFocus());
  for (const ev of ["focus", "blur"]) window.addEventListener(ev, focus);
  focus();

  function paint() {
    const tip = (b: HTMLElement, s: string) => { b.title = s; b.setAttribute("aria-label", s); };
    root.setAttribute("aria-label", "Launchpad");
    optTx.textContent = t("Opções", "Options");
    saveTx.textContent = t("Salvar View", "Save View");
    viewsTx.textContent = "Views";
    input.placeholder = t("<Adicionar componente>", "<Add Component>");
    input.setAttribute("aria-label", t("Adicionar componente: função ou comando; Enter abre em uma janela própria", "Add component: function or command; Enter opens it in a window of its own"));
    tip(optBtn, t("Opções do Launchpad", "Launchpad options"));
    tip(minBtn, t("Minimizar", "Minimize"));
    tip(closeBtn, t("Fechar o Launcher (as janelas continuam abertas)", "Close the Launcher (the windows stay open)"));
    tip(saveBtn, t("Salvar a view: as janelas e as páginas", "Save the view: its windows and pages"));
    tip(viewsBtn, t("Views salvas", "Saved views"));
    tip(libBtn, t("Biblioteca de planilhas (WLIB)", "Worksheet library (WLIB)"));
    tip(undoBtn, t("Desfazer", "Undo"));
    tip(redoBtn, t("Refazer", "Redo"));
    tip(pageAdd, t("Nova página", "New page"));
    undoBtn.disabled = !host.canUndo();
    redoBtn.disabled = !host.canRedo();
    const p = host.pages();
    tabs.replaceChildren(...p.names.map((name, i) => el("button", { type: "button", class: `lpb-page${i === p.cur ? " on" : ""}`, role: "tab", "aria-selected": String(i === p.cur),
      title: `${name} · ${t("botão direito: renomear ou excluir", "right-click: rename or delete")}`,
      onclick: () => { if (i !== host.pages().cur) host.openPage(i); },
      oncontextmenu: (e: MouseEvent) => { e.preventDefault(); menu(e.currentTarget as HTMLElement, host.pageItems(i)); } }, name)));
    paintTitle();
  }

  return { root, input, paint, note, askText, askChoice, menu, busy: () => !ac.hidden || !!dlg || !!document.querySelector(".menu") };
}
