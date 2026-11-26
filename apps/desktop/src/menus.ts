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
}

let current: { node: HTMLElement; items: MenuItem[]; anchor: HTMLElement; sel: number } | null = null;

export function closeMenu() {
  if (!current) return;
  current.anchor.classList.remove("open");
  current.node.remove();
  current = null;
}

export function menuOpen() {
  return current !== null;
}

/** The element the open menu hangs from (null when none is open). */
export function menuAnchor(): HTMLElement | null {
  return current?.anchor ?? null;
}

/** Select item n (1-based) of the open menu. Returns false if no such item. */
export function pickMenu(n: number): boolean {
  const it = current?.items[n - 1];
  if (!it || it.disabled) return false;
  closeMenu();
  it.run();
  return true;
}

export function openMenu(anchor: HTMLElement, items: MenuItem[], opts: MenuOpts = {}) {
  const reopen = current?.anchor === anchor;
  closeMenu();
  if (reopen) return;
  const r = anchor.getBoundingClientRect();
  const checks = items.some((it) => it.checked !== undefined);
  const node = el("div", { class: `menu${opts.plain ? " plain" : ""}${opts.cls ? ` ${opts.cls}` : ""}`, role: "menu", style: { left: `${r.left}px`, top: `${r.bottom + 4}px` } });
  items.forEach((it, i) => {
    if (it.sep) node.append(el("hr"));
    if (it.head) node.append(el("p", { class: "mhead" }, it.head));
    node.append(el("div", { role: "menuitem", class: it.disabled ? "dis" : "", "aria-disabled": it.disabled ? "true" : null,
                            onmousemove: () => { if (current?.node === node && current.sel !== i && !it.disabled) markMenu(i, false); },
                            onmousedown: (e: Event) => { e.preventDefault(); pickMenu(i + 1); } },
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
  current = { node, items, anchor, sel: -1 };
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
  if (current && !current.node.contains(e.target as Node) && !current.anchor.contains(e.target as Node)) closeMenu();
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
