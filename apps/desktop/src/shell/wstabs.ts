// The top bar (Moderno look, 2026-12-12): the PersonalBB lockup, one quiet rounded tab per open workspace, "+", the wide
// search with ✦ IA in the middle (topbar.ts `cmd`, passed in as `mid`) and the right-end buttons (`tail`).
// As first written (terminal chrome, 2026-11-24): the first row of the window, a charcoal bar with one square tab per
// open workspace ("screen") — "WEI World Equity Indices ×": the mnemonic of its panel in small bold, then the screen's
// name (the active panel's function on a built-in workspace, the workspace's own name on yours); the active one flush with
// the navigation row below, the others darker blocks —, then `+` to create a new empty workspace, and at the right end of
// the bar the window controls (topbar.ts `right`, passed in as `tail`): collapse to the Launcher and ≡ Options, which holds
// the workspace menu and everything else. On a tab: click opens it, × (on hover
// or when active) closes the tab — never the saved workspace —, a double-click renames it in place, the context menu
// holds the full workspace menu for that tab (it becomes the active one first), and dragging reorders. Overflow
// scrolls sideways (the wheel too). main.ts owns the list (localStorage pbb.tabs) and the workspaces.
// In the Tauri window the strip is the title bar (titlebar.ts mountTitlebarContent): empty space drags the window,
// so the tabs and buttons opt out of the drag region. In a browser it is the first row of #app (#wstabs).
import "./wstabs.css";
import "../design/classic/wstabs.css";
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { THEME_SET } from "../design/theme";
import { settings } from "../state";
import { el } from "../ui";
import { brandLockup } from "./brand";
import { svgIcon, workspaceItems, type TopbarHost, type WorkspaceInfo } from "./topbar";

export interface WsTabsHost extends TopbarHost {
  /** Open tabs, in order (names of workspaces). */
  tabs(): string[];
  /** Store a new order (drag). */
  setTabs(names: string[]): void;
  /** Close a tab (the workspace stays saved); closing the active one opens its neighbour. */
  closeTab(name: string): void;
  /** The `+` menu (new empty workspace / new from a template, tplmenu.ts) under `anchor`; Ctrl+click still creates the
   *  empty one directly. Without it `+` creates an empty workspace. */
  newMenu?(anchor: HTMLElement): void;
  watchWorkspace?(): void | Promise<void>;
  /** Open the active workspace's panels as Launchpad windows. */
  openInWindows?(): void | Promise<void>;
}

export interface WsTabs { root: HTMLElement; paint(): void }

/** Names of screens on the active tab where the function's title is not the terminal's. */
const SCREENS: Record<string, [pt: string, en: string]> = { WEI: ["Índices de ações mundiais", "World Equity Indices"] };

export function createWsTabs(host: WsTabsHost, tail?: HTMLElement, mid?: HTMLElement): WsTabs {
  const list = el("div", { class: "wst-list", role: "tablist", "aria-label": t("Workspaces", "Workspaces") });
  const add = el("button", { type: "button", class: "wst-ib wst-add", "data-tauri-drag-region": "false",
    onclick: (e: MouseEvent) => (host.newMenu && !e.ctrlKey && !e.metaKey ? host.newMenu(e.currentTarget as HTMLElement) : host.newWorkspace()) }, svgIcon("plus", 16));
  const root = el("div", { class: "wst", "data-tauri-drag-region": "deep" }, el("div", { class: "wst-brand" }, brandLockup(16)), list, add,
    el("div", { class: "wst-fill" }), tail ?? null);
  // The search box sits in the middle of this bar in the Moderno theme and in its own row under it, where topbar.ts
  // built it, in the Clássico theme.
  if (mid) {
    const home = mid.parentElement, after = mid.nextSibling, fill2 = el("div", { class: "wst-fill" });
    const dock = () => {
      if (settings.theme === "classic") { fill2.remove(); if (home && mid.parentElement !== home) home.insertBefore(mid, after); }
      else if (mid.parentElement !== root) { root.insertBefore(fill2, tail ?? null); root.insertBefore(mid, fill2); }
    };
    dock();
    addEventListener(THEME_SET, dock);
  }
  let editing: string | null = null;

  // Vertical wheel scrolls the strip sideways when it overflows.
  list.addEventListener("wheel", (e) => {
    if (list.scrollWidth <= list.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
    list.scrollLeft += e.deltaY;
    e.preventDefault();
  }, { passive: false });

  function tab(w: WorkspaceInfo, count: number): HTMLElement {
    const on = w.name === host.current();
    // The screen's name on the active built-in workspace; a workspace of the user keeps its own.
    const nav = on && w.builtin ? host.nav?.() ?? null : null;
    const screen = nav?.fn ? SCREENS[nav.fn] : undefined;
    const name = screen ? t(...screen) : nav?.fn && nav.title ? nav.title : w.label;
    const fn = nav?.fn ?? w.fn;
    const label = el("span", { class: "wst-name" }, name);
    const node = el("div", {
      class: `wst-tab${on ? " on" : ""}`, role: "tab", tabindex: on ? "0" : "-1", "aria-selected": String(on), "data-ws": w.name,
      "data-tauri-drag-region": "false",
      title: `${w.label}${w.builtin && w.edited ? t(" (alterado)", " (edited)") : ""} · ${t("duplo clique: renomear · botão direito: menu", "double-click: rename · right-click: menu")}`,
      onkeydown: (e: KeyboardEvent) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); host.openWorkspace(w.name); }
        else if (e.key === "F2") { e.preventDefault(); rename(w, node, label); }
        else if (e.key === "Delete" && count > 1) { e.preventDefault(); host.closeTab(w.name); }
        else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          const tabs = [...list.querySelectorAll<HTMLElement>(".wst-tab")];
          tabs[(tabs.indexOf(node) + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length]?.focus();
        }
      },
      ondblclick: (e: MouseEvent) => { if (!(e.target as Element).closest(".wst-x")) rename(w, node, label); },
      oncontextmenu: (e: MouseEvent) => {
        e.preventDefault();
        if (w.name !== host.current()) host.openWorkspace(w.name);
        // a 1 px anchor at the pointer: the menu opens where the click was
        const at = el("span", { style: { position: "fixed", left: `${e.clientX}px`, top: `${e.clientY}px`, width: "1px", height: "1px" } });
        document.body.append(at);
        openMenu(at, tabItems(w, count), { plain: true });
        setTimeout(() => at.remove(), 0);
      },
      onpointerdown: (e: PointerEvent) => {
        if (e.button !== 0 || (e.target as Element).closest(".wst-x, input")) return;
        drag(e, node, w);
      },
    },
      w.builtin && w.edited ? el("i", { class: "wst-mod", "aria-hidden": "true" }) : null,
      fn && fn.toUpperCase() !== name.toUpperCase() ? el("b", { class: "wst-fn" }, fn) : null,
      label,
      count > 1 ? el("button", { type: "button", class: "wst-x", tabindex: "-1", "data-tauri-drag-region": "false",
                                 title: t("Fechar a aba (o workspace continua salvo)", "Close the tab (the workspace stays saved)"),
                                 "aria-label": t(`Fechar ${w.label}`, `Close ${w.label}`),
                                 onpointerdown: (e: Event) => e.stopPropagation(),
                                 onclick: (e: Event) => { e.stopPropagation(); host.closeTab(w.name); } }, svgIcon("close", 11)) : null);
    return node;
  }

  /** A tab's own actions, then the workspace menu. */
  function tabItems(w: WorkspaceInfo, count: number): MenuItem[] {
    const names = host.tabs(), i = names.indexOf(w.name);
    const keep = (list: string[]) => host.setTabs(list);
    return [
      { label: t("Fechar a aba", "Close tab"), head: w.label, disabled: count < 2, run: () => host.closeTab(w.name) },
      { label: t("Fechar as outras abas", "Close the other tabs"), disabled: count < 2, run: () => keep([w.name]) },
      { label: t("Fechar as abas à direita", "Close the tabs to the right"), disabled: i < 0 || i >= names.length - 1, run: () => keep(names.slice(0, i + 1)) },
      { label: t("Mover para a esquerda", "Move left"), disabled: i <= 0, run: () => keep(swap(names, i, i - 1)) },
      { label: t("Mover para a direita", "Move right"), disabled: i < 0 || i >= names.length - 1, run: () => keep(swap(names, i, i + 1)) },
      ...(host.openInWindows ? [{ label: t("Abrir em janelas do Launchpad", "Open in Launchpad windows"), sep: true, run: () => void host.openInWindows!() }] : []),
      ...(host.watchWorkspace ? [{ label: t("Vigiar workspace", "Watch workspace"), sep: !host.openInWindows, run: () => void host.watchWorkspace!() }] : []),
      ...workspaceItems(host).map((it, k) => (k === 0 ? { ...it, sep: true } : it)),
    ];
  }
  const swap = (names: string[], a: number, b: number) => { const out = names.slice(); [out[a], out[b]] = [out[b]!, out[a]!]; return out; };

  /** In-place rename (double-click / F2). Built-in workspaces cannot be renamed: "Salvar como…" asks a new name. */
  function rename(w: WorkspaceInfo, node: HTMLElement, label: HTMLElement) {
    if (editing) return;
    if (w.name !== host.current()) host.openWorkspace(w.name);
    if (w.builtin) return host.saveWorkspaceAs();
    const fresh = list.querySelector<HTMLElement>(`.wst-tab[data-ws="${CSS.escape(w.name)}"]`) ?? node;
    const lbl = fresh.querySelector<HTMLElement>(".wst-name") ?? label;
    editing = w.name;
    const input = el("input", { class: "wst-edit", value: w.label, spellcheck: "false", "aria-label": t("Nome do workspace", "Workspace name") }) as HTMLInputElement;
    input.style.width = `${Math.max(6, w.label.length + 1)}ch`;
    let done = false;
    const end = (commit: boolean) => {
      if (done) return;
      done = true;
      editing = null;
      const v = input.value.trim();
      if (commit && v && v !== w.name) host.renameWorkspace(v);
      else paint();
    };
    input.addEventListener("input", () => { input.style.width = `${Math.max(6, input.value.length + 1)}ch`; });
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter") { e.preventDefault(); end(true); }
      else if (e.key === "Escape") { e.preventDefault(); end(false); }
    });
    input.addEventListener("blur", () => end(true));
    lbl.replaceWith(input);
    input.focus();
    input.select();
  }

  /** Drag to reorder: past a 5 px threshold the tab follows the pointer and the others make room; drop stores the order. */
  function drag(e: PointerEvent, node: HTMLElement, w: WorkspaceInfo) {
    const x0 = e.clientX;
    let moving = false;
    const tabs = [...list.querySelectorAll<HTMLElement>(".wst-tab")];
    const rects = tabs.map((n) => n.getBoundingClientRect());
    const from = tabs.indexOf(node);
    let to = from;
    const move = (ev: PointerEvent) => {
      const dx = ev.clientX - x0;
      if (!moving) {
        if (Math.abs(dx) < 5) return;
        moving = true;
        node.setPointerCapture(e.pointerId);
        root.classList.add("dragging");
        node.classList.add("drag");
      }
      const mid = rects[from].left + rects[from].width / 2 + dx;
      to = rects.findIndex((r) => mid < r.left + r.width / 2);
      if (to < 0) to = tabs.length - 1;
      else if (to > from) to -= 1;
      node.style.transform = `translateX(${dx}px)`;
      const shift = rects[from].width + 3; // the 3 px gap of .wst-list
      tabs.forEach((n, i) => {
        if (n === node) return;
        const s = from < to && i > from && i <= to ? -shift : from > to && i >= to && i < from ? shift : 0;
        n.style.transform = s ? `translateX(${s}px)` : "";
      });
    };
    const up = () => {
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      removeEventListener("pointercancel", up);
      if (!moving) return host.openWorkspace(w.name);
      root.classList.remove("dragging");
      tabs.forEach((n) => { n.style.transform = ""; n.classList.remove("drag"); });
      if (to !== from) {
        const names = host.tabs().slice();
        const [it] = names.splice(from, 1);
        names.splice(to, 0, it!);
        host.setTabs(names);
      }
    };
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
    addEventListener("pointercancel", up);
  }

  function paint() {
    if (editing) return;
    const all = new Map(host.workspaces().map((w) => [w.name, w]));
    const names = host.tabs().filter((n) => all.has(n));
    list.replaceChildren(...names.map((n) => tab(all.get(n)!, names.length)));
    add.title = host.newMenu ? t("Novo workspace — vazio ou a partir de um modelo (Ctrl+clique: vazio)", "New workspace — empty or from a template (Ctrl+click: empty)")
      : t("Nova tela (workspace vazio)", "New screen (empty workspace)");
    add.setAttribute("aria-label", add.title);
    list.querySelector<HTMLElement>(".wst-tab.on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  paint();
  return { root, paint };
}
