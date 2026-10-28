// Numbered dropdown menus ("90) Actions ▾"). Items can be picked with the
// mouse, arrow keys + Enter, or by typing the item number in the command line.
import { el } from "./ui";

export interface MenuItem {
  label: string;
  run: () => void;
  sep?: boolean;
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

/** Select item n (1-based) of the open menu. Returns false if no such item. */
export function pickMenu(n: number): boolean {
  const it = current?.items[n - 1];
  if (!it) return false;
  closeMenu();
  it.run();
  return true;
}

export function openMenu(anchor: HTMLElement, items: MenuItem[]) {
  const reopen = current?.anchor === anchor;
  closeMenu();
  if (reopen) return;
  const r = anchor.getBoundingClientRect();
  const node = el("div", { class: "menu", role: "menu", style: { left: `${r.left}px`, top: `${r.bottom}px` } });
  items.forEach((it, i) => {
    if (it.sep) node.append(el("hr"));
    node.append(el("div", { role: "menuitem", onmousedown: (e: Event) => { e.preventDefault(); pickMenu(i + 1); } },
      el("span", { class: "no" }, `${i + 1})`), el("span", { class: "tx" }, it.label)));
  });
  document.body.append(node);
  const over = node.getBoundingClientRect();
  if (over.right > innerWidth) node.style.left = `${Math.max(0, innerWidth - over.width - 4)}px`;
  if (over.bottom > innerHeight) node.style.top = `${Math.max(0, r.top - over.height)}px`;
  anchor.classList.add("open");
  current = { node, items, anchor, sel: -1 };
}

export function moveMenu(delta: number) {
  if (!current) return;
  const rows = [...current.node.querySelectorAll<HTMLElement>("[role=menuitem]")];
  current.sel = (current.sel + delta + rows.length) % rows.length;
  rows.forEach((r, i) => r.classList.toggle("sel", i === current!.sel));
}

export function enterMenu(): boolean {
  if (!current || current.sel < 0) return false;
  return pickMenu(current.sel + 1);
}

document.addEventListener("mousedown", (e) => {
  if (current && !current.node.contains(e.target as Node) && e.target !== current.anchor) closeMenu();
});
