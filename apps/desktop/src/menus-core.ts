// The keyboard of an open drop-down menu (menus.ts), without a DOM: which row the arrows reach and which keys the menu takes.

/** The row `delta` steps from `sel` (-1: none marked) over the rows that are not disabled, wrapping at the ends; ±Infinity
 *  is the last / first one. -1 when every row is disabled. */
export function nextRow(disabled: readonly boolean[], sel: number, delta: number): number {
  const free = disabled.flatMap((d, i) => (d ? [] : [i]));
  if (!free.length) return -1;
  if (delta === Infinity) return free[free.length - 1];
  if (delta === -Infinity) return free[0];
  const step = delta < 0 ? -1 : 1;
  let at = sel;
  for (let k = Math.abs(delta); k > 0; k--) {
    // the next free row in that direction, else the one at the other end
    const ahead = step > 0 ? free.find((i) => i > at) : [...free].reverse().find((i) => i < at);
    at = at < 0 ? (step > 0 ? free[0] : free[free.length - 1]) : ahead ?? (step > 0 ? free[0] : free[free.length - 1]);
  }
  return at;
}

export interface MenuKeyState {
  labels: readonly string[];
  sel: number;
  /** The focused text field, when there is one: its text, whether a list of its own is open, whether the menu holds it. */
  field: { value: string; expanded: boolean; inMenu: boolean } | null;
}
export type MenuAct = { kind: "move"; delta: number } | { kind: "enter" } | { kind: "pick"; index: number } | null;

type Key = Pick<KeyboardEvent, "key" | "ctrlKey" | "altKey" | "metaKey" | "shiftKey">;

/** What a key does to the open menu; null leaves it to whatever has the focus. */
export function menuKey(e: Key, s: MenuKeyState): MenuAct {
  if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey || s.field?.expanded || s.field?.inMenu) return null;
  switch (e.key) {
    case "ArrowDown": return { kind: "move", delta: 1 };
    case "ArrowUp": return { kind: "move", delta: -1 };
    case "PageDown": return { kind: "move", delta: s.sel < 0 ? 1 : Math.min(8, s.labels.length - 1 - s.sel) || 1 };
    case "PageUp": return { kind: "move", delta: s.sel < 0 ? -1 : -(Math.min(8, s.sel) || 1) };
    case "Home": return s.field?.value ? null : { kind: "move", delta: -Infinity };
    case "End": return s.field?.value ? null : { kind: "move", delta: Infinity };
    // a number typed in the command line is "<n> <GO>" for this menu: the line runs it
    case "Enter": return s.sel >= 0 && !/^\s*\d+\s*$/.test(s.field?.value ?? "") ? { kind: "enter" } : null;
    case "ArrowRight": return !s.field?.value && s.sel >= 0 && s.labels[s.sel]?.trimEnd().endsWith("▸") ? { kind: "enter" } : null;
    case "ArrowLeft": {
      const back = s.field?.value ? -1 : s.labels.findIndex((l) => l.startsWith("◂"));
      return back >= 0 ? { kind: "pick", index: back } : null;
    }
    default: return null;
  }
}
