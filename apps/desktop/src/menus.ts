// Dropdown menus (look: design/kit.css .menu). Items can be picked with the mouse, the arrow keys (Home / End, Enter; →
// opens a "▸" group, ← goes back from one) or by typing the item number in the command line; numbered menus show that
// number as a key hint at the right of each item. The keys belong to the open menu, whatever has the focus, except an input
// whose own list is open (aria-expanded) and a number typed in the command line.
// The top bar's menus (workspaces, HIST, theme, user) use the plain look: no numbers, a check column, an optional
// section title above an item and a colour swatch (panel link groups); numbers still pick their items.
import { menuKey, nextRow } from "./menus-core";
import { el } from "./ui";

export interface MenuItem {
  label: string;
  run: () => void;
  sep?: boolean;
  /** Plain menus: a check mark column (true = ✓, false = blank). */
  checked?: boolean;
  /** Small section title drawn above this item (after the separator, when both are set). */
  head?: string;
  /** Colour swatch before the label (CSS colour). */
  swatch?: string;
  submenu?: MenuItem[];
  /** Shown greyed out; picking it does nothing. */
  disabled?: boolean;
}

export interface MenuOpts {
  /** No item numbers (top bar menus). */
  plain?: boolean;
  /** Right-align the menu with its anchor (anchors at the right edge of the window). */
  alignRight?: boolean;
  /** Extra class on the menu (a function's own look: FIN's red drop-downs). */
  cls?: string;
  gap?: number;
}

interface MenuState { opts: MenuOpts; node: HTMLElement; items: MenuItem[]; anchor: HTMLElement; sel: number; parent?: MenuState }
let current: MenuState | null = null;

function backMenu() {
  if (!current) return;
  current.anchor.classList.remove("open");
  current.node.remove();
  current = current.parent ?? null;
}

export function closeMenu() {
  while (current) backMenu();
}

export function menuOpen() {
  return current !== null;
}

/** The element the open menu hangs from (null when none is open). */
export function menuAnchor(): HTMLElement | null {
  let root = current;
  while (root?.parent) root = root.parent;
  return root?.anchor ?? null;
}

/** Select item n (1-based) of the open menu. Returns false if no such item. */
export function pickMenu(n: number): boolean {
  const it = current?.items[n - 1];
  if (!it || it.disabled) return false;
  if (it.submenu && current) {
    markMenu(n - 1);
    buildMenu(rowsOf()[n - 1], it.submenu, { plain: true, cls: current.opts.cls }, current);
    return true;
  }
  closeMenu();
  it.run();
  return true;
}

export function openMenu(anchor: HTMLElement, items: MenuItem[], opts: MenuOpts = {}) {
  const reopen = menuAnchor() === anchor;
  closeMenu();
  if (reopen) return;
  buildMenu(anchor, items, opts);
}

function buildMenu(anchor: HTMLElement, items: MenuItem[], opts: MenuOpts, parent?: MenuState) {
  const r = anchor.getBoundingClientRect();
  const checks = items.some((it) => it.checked !== undefined);
  const node = el("div", { class: `menu${opts.plain ? " plain" : ""}${opts.cls ? ` ${opts.cls}` : ""}`, role: "menu", style: { left: `${r.left}px`, top: `${r.bottom + (opts.gap ?? 4)}px` } });
  const state = { opts, node, items, anchor, sel: -1, parent };
  const activate = () => { while (current && current !== state) backMenu(); };
  items.forEach((it, i) => {
    if (it.sep) node.append(el("hr"));
    if (it.head) node.append(el("p", { class: "mhead" }, it.head));
    node.append(el("div", { role: "menuitem", class: it.disabled ? "dis" : "", "aria-disabled": it.disabled ? "true" : null,
                            "aria-haspopup": it.submenu ? "menu" : null,
                            onmouseenter: () => {
                              if (it.disabled || current?.parent === state && state.sel === i) return;
                              activate();
                              markMenu(i, false);
                              if (it.submenu) pickMenu(i + 1);
                            },
                            onmousedown: (e: Event) => { e.preventDefault(); activate(); pickMenu(i + 1); } },
      // the item's number: a muted key hint drawn at the right (kit.css .menu .no); "<n> <GO>" still picks it
      opts.plain ? null : el("span", { class: "no" }, String(i + 1)),
      checks ? el("span", { class: "ck" }, it.checked ? "✓" : "") : null,
      it.swatch ? el("span", { class: "sw", style: { background: it.swatch } }) : null,
      el("span", { class: "tx" }, it.label)));
  });
  document.body.append(node);
  // The custom window title bar (Tauri) is drawn above every menu: keep menus below it, scrolling when too tall.
  const minTop = document.getElementById("titlebar")?.getBoundingClientRect().bottom ?? 0;
  node.style.maxHeight = `${innerHeight - minTop - 4}px`;
  node.style.overflowY = "auto";
  if (opts.alignRight) node.style.left = `${Math.max(0, r.right - node.getBoundingClientRect().width)}px`;
  const over = node.getBoundingClientRect();
  if (over.right > innerWidth) node.style.left = `${Math.max(0, innerWidth - over.width - 4)}px`;
  if (over.bottom > innerHeight) node.style.top = `${Math.max(minTop, r.top - over.height)}px`;
  anchor.classList.add("open");
  if (parent) {
    node.style.left = `${r.right + over.width > innerWidth ? Math.max(0, r.left - over.width) : r.right - 1}px`;
    node.style.top = `${Math.max(minTop, Math.min(r.top, innerHeight - over.height - 4))}px`;
  }
  current = state;
}

const rowsOf = () => (current ? [...current.node.querySelectorAll<HTMLElement>("[role=menuitem]")] : []);

/** Light row `i` (-1: none); the keyboard also scrolls to it. */
function markMenu(i: number, scroll = true) {
  if (!current) return;
  current.sel = i;
  rowsOf().forEach((r, k) => {
    r.classList.toggle("sel", k === i);
    if (k === i && scroll) r.scrollIntoView({ block: "nearest" });
  });
}

/** Move the mark by `delta` rows (disabled ones are skipped, the ends wrap); ±Infinity: the last / first row. */
export function moveMenu(delta: number) {
  if (!current) return;
  markMenu(nextRow(current.items.map((it) => !!it.disabled), current.sel, delta));
}

/** Run the marked row. False when none is marked. */
export function enterMenu(): boolean {
  if (!current || current.sel < 0) return false;
  return pickMenu(current.sel + 1);
}

document.addEventListener("mousedown", (e) => {
  // anchors may hold icons: a press anywhere inside the anchor is left to its click handler (openMenu toggles)
  for (let m = current; m; m = m.parent ?? null) if (m.node.contains(e.target as Node) || m.anchor.contains(e.target as Node)) return;
  closeMenu();
});

// Esc closes the open menu before anything under it (a popover, a window, the search) takes the key.
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !current || e.isComposing) return;
  e.preventDefault();
  e.stopPropagation();
  const { anchor } = current;
  closeMenu();
  if (document.activeElement === document.body && anchor.isConnected) anchor.focus();
}, true);

document.addEventListener("keydown", (e) => {
  if (!current || e.isComposing || e.defaultPrevented) return;
  if (e.key === "ArrowLeft" && current.parent) { e.preventDefault(); e.stopPropagation(); return backMenu(); }
  if (e.key === "ArrowRight" && current.items[current.sel]?.submenu) { e.preventDefault(); e.stopPropagation(); enterMenu(); moveMenu(1); return; }
  const a = document.activeElement;
  const field = a instanceof HTMLInputElement || a instanceof HTMLTextAreaElement ? a : null;
  const act = menuKey(e, { labels: current.items.map((it) => it.label), sel: current.sel,
    field: field ? { value: field.value, expanded: field.getAttribute("aria-expanded") === "true", inMenu: current.node.contains(field) } : null });
  if (!act) return;
  e.preventDefault();
  e.stopPropagation();
  if (act.kind === "move") return moveMenu(act.delta);
  if (act.kind === "pick") { pickMenu(act.index + 1); return; }
  enterMenu();
}, true);
