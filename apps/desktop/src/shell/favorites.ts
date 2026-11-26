// Favourite commands with hotkeys (the Bloomberg terminal's "speed keys"): a short list of command lines kept at hand.
// The ☆ button at the right of the command line lists them and adds the active panel's command, followed by one button per
// favourite (Settings › General hides them; ≡ Options › Favorites stays); position n (1–9) also runs on
// Ctrl+Shift+n anywhere in the app; "Gerenciar favoritos…" renames, edits, reorders and deletes them; renderFavorites
// is the body of a FAV function (a panel with the same list).
// Stored in localStorage "pbb.favs" as [{ cmd, label? }] in hotkey order, and read again on every use, so popped-out
// windows and the settings sync (sync.ts reloads after a pull) never work from a stale copy. Until the key exists the
// list is DEFAULT_FAVS (2026-11-11), shown as the command row's shortcut buttons.
import "./favorites.css";
import { openModal, setMsg } from "../account";
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, emptyState, table, toast } from "../ui";

export interface Favorite {
  cmd: string;
  /** Name shown instead of the command (menu, dialog, FAV panel). */
  label?: string;
}

export const FAVS_KEY = "pbb.favs";
/** Fired on window when this window changes the list (an open FAV panel repaints). */
export const FAVS_EVENT = "pbb:favs";
/** Positions 1–9 own Ctrl+Shift+1…9; favourites after the ninth have no hotkey. */
const HOTKEYS = 9;

const clean = (cmd: string) => cmd.trim().replace(/\s+/g, " ");
const same = (a: string, b: string) => clean(a).toUpperCase() === clean(b).toUpperCase();
const hotkey = (i: number) => (i < HOTKEYS ? `Ctrl+Shift+${i + 1}` : null);
const keyNote = (i: number) => (i < HOTKEYS ? ` (${hotkey(i)})` : "");
const nameOf = (f: Favorite) => f.label || f.cmd;

/** 16 px line icons in the top bar's style (topbar.ts svgIcon, whose set has no star). */
const ICONS = {
  star: '<path d="M8 2.6L9.44 6.42L13.52 6.61L10.33 9.16L11.41 13.09L8 10.85L4.59 13.09L5.67 9.16L2.48 6.61L6.56 6.42Z"/>',
  run: '<path d="M5.5 3.8l6.5 4.2-6.5 4.2z"/>',
  up: '<path d="M4 10l4-4 4 4"/>',
  down: '<path d="M4 6l4 4 4-4"/>',
  del: '<path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/>',
};

function icon(name: keyof typeof ICONS, size = 16): HTMLElement {
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false">${ICONS[name]}</svg>`;
  return s;
}

/** The starting set while the user has never stored a list (no "pbb.favs" key): Bloomberg terminal speed-key shortcuts
 *  (top news, live wire, document search, intelligence, movers, chart grid, screener, AI), all registered functions.
 *  Any change (add, edit, reorder, delete — down to an empty list) stores the list, and from then on it is the user's. */
export const DEFAULT_FAVS: readonly Favorite[] = [
  { cmd: "TOP" }, { cmd: "FIRS" }, { cmd: "DS" }, { cmd: "BI" }, { cmd: "MOST" }, { cmd: "CGRID" }, { cmd: "XSCR" }, { cmd: "ASK" },
];

/** The favourites in hotkey order: a fresh copy from storage (the default set when nothing was ever stored),
 *  malformed entries skipped. */
export function favorites(): Favorite[] {
  const raw = load<unknown>(FAVS_KEY, null);
  if (raw === null) return DEFAULT_FAVS.map((f) => ({ ...f }));
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((f) => {
    const cmd = typeof f?.cmd === "string" ? clean(f.cmd) : "";
    const label = typeof f?.label === "string" ? f.label.trim() : "";
    return cmd ? [label ? { cmd, label } : { cmd }] : [];
  });
}

function store(list: Favorite[]) {
  save(FAVS_KEY, list.map((f) => (f.label ? { cmd: f.cmd, label: f.label } : { cmd: f.cmd })));
  dispatchEvent(new CustomEvent(FAVS_EVENT));
}

/** Add a command line at the end of the list; a toast tells its hotkey. False when empty or already a favourite. */
export function addFavorite(cmd: string, label?: string): boolean {
  const c = clean(cmd);
  if (!c) return false;
  const list = favorites();
  const at = list.findIndex((f) => same(f.cmd, c));
  if (at >= 0) {
    toast(t(`“${c}” já está nos favoritos`, `“${c}” is already a favorite`) + keyNote(at));
    return false;
  }
  list.push(label?.trim() ? { cmd: c, label: label.trim() } : { cmd: c });
  store(list);
  toast(t(`“${c}” adicionado aos favoritos`, `“${c}” added to favorites`) + keyNote(list.length - 1));
  return true;
}

/** Ctrl+Shift+1…9 runs favourite 1…9; true when the key was one of these (the caller stops there). Reads e.code, as
 *  Shift turns the digit into a symbol in e.key (and Shift+6 is a dead key on the Brazilian layout). Text fields do
 *  not block it, the command line included — the chord types nothing — but an open dialog does (the favourites
 *  dialog among them), and so does a key a panel already handled. */
export function handleFavoriteKey(e: KeyboardEvent, run: (cmd: string) => void): boolean {
  const m = /^(?:Digit|Numpad)([1-9])$/.exec(e.code);
  if (!m || !e.ctrlKey || !e.shiftKey || e.altKey || e.metaKey) return false;
  if (e.defaultPrevented || document.querySelector(".acct-overlay")) return false;
  e.preventDefault();
  if (e.repeat) return true; // a held chord runs the command once
  const n = Number(m[1]);
  const f = favorites()[n - 1];
  if (f) run(f.cmd);
  else toast(t(`Ctrl+Shift+${n}: nenhum favorito nesta posição — ☆ ao lado da linha de comando`,
               `Ctrl+Shift+${n}: no favorite in this slot — ☆ beside the command line`));
  return true;
}

// ------------------------------------------------------------------ top bar button and menu

/** A menu item plus the grey text at its right (hotkey, command) and its tooltip, which openMenu does not draw. */
type Row = MenuItem & { hint?: string | null; tip?: string | null };

/** The ★ FAV button of the command row (a quiet icon button). `current` is the active panel's command line (null: no
 *  panel or an empty one); `run` runs a command line in the active panel. */
export function favoritesButton(current: () => string | null, run: (cmd: string) => void): HTMLElement {
  // the top bar repaints only its own parts on a language change: the title is set again when the pointer arrives
  const title = (b: HTMLElement) => {
    b.title = t("Favoritos (Ctrl+Shift+1…9)", "Favorites (Ctrl+Shift+1…9)");
    b.setAttribute("aria-label", b.title);
  };
  const btn = el("button", { type: "button", class: "tb-ib fav-btn", "aria-haspopup": "menu",
                             onpointerenter: (e: Event) => title(e.currentTarget as HTMLElement),
                             onclick: (e: Event) => openFavMenu(e.currentTarget as HTMLElement, current, run) },
    icon("star", 14));
  title(btn);
  return btn;
}

/** The centre of the command row: ★ FAV (menu) followed by one small shortcut button per favourite, in hotkey order;
 *  a click runs it in the active panel. Repaints when the list changes here or in another window. */
export function favoritesBar(current: () => string | null, run: (cmd: string) => void): HTMLElement {
  const list = el("div", { class: "fav-bar-list" });
  const root = el("div", { class: "fav-bar", "data-tauri-drag-region": "false" }, favoritesButton(current, run), list);
  const paint = () => {
    root.hidden = settings.favBar === false;
    list.replaceChildren(...favorites().map((f, i) => {
      const tip = [f.label ? f.cmd : null, hotkey(i)].filter(Boolean).join(" · ");
      return el("button", { type: "button", class: "fav-sc", title: tip || null, "data-cmd": f.cmd, onclick: () => run(f.cmd) }, nameOf(f));
    }));
  };
  addEventListener(FAVS_EVENT, paint);
  addEventListener("storage", (e) => { if (e.key === FAVS_KEY || e.key === null) paint(); });
  paint();
  return root;
}

function openFavMenu(anchor: HTMLElement, current: () => string | null, run: (cmd: string) => void) {
  const list = favorites();
  const cur = clean(current() ?? "");
  const at = cur ? list.findIndex((f) => same(f.cmd, cur)) : -1;
  const head = t("FAVORITOS", "FAVORITES");
  const rows: Row[] = list.length
    ? list.map((f, i) => ({ label: nameOf(f), head: i === 0 ? head : undefined, hint: hotkey(i), tip: f.label ? f.cmd : null, run: () => run(f.cmd) }))
    : [{ label: t("Nenhum favorito ainda", "No favorites yet"), head, disabled: true, run: () => {} }];
  rows.push(
    { label: t("★ Adicionar o comando do painel ativo", "★ Add the active panel's command"), sep: true, disabled: !cur || at >= 0,
      hint: !cur ? t("nenhum painel ativo", "no active panel") : at >= 0 ? t("já é favorito", "already a favorite") + keyNote(at) : cur,
      tip: cur || null, run: () => addFavorite(cur) },
    // menu items run on mousedown, whose document handler would close a dialog opened right here
    { label: t("Gerenciar favoritos…", "Manage favorites…"), run: () => setTimeout(() => manageFavorites(run), 0) },
  );
  openMenu(anchor, rows, { plain: true, alignRight: true });
  if (!anchor.classList.contains("open")) return; // the click closed the menu instead (openMenu toggles)
  const node = [...document.querySelectorAll<HTMLElement>("body > .menu")].pop();
  if (!node) return;
  node.classList.add("fav-menu");
  node.querySelectorAll<HTMLElement>("[role=menuitem]").forEach((div, i) => {
    const r = rows[i];
    if (r?.hint) div.append(el("span", { class: "fav-key" }, r.hint));
    if (r?.tip) div.title = r.tip;
  });
  // the hints widen the menu: keep its right edge on the button's, as openMenu placed the narrower one
  const a = anchor.getBoundingClientRect();
  node.style.left = `${Math.max(0, Math.min(a.right, innerWidth - 4) - node.getBoundingClientRect().width)}px`;
}

// ------------------------------------------------------------------ "Gerenciar favoritos" dialog

let dialog: { close(): void } | null = null;

/** Rename, edit the command, reorder (the order is the hotkey order), delete, run and add favourites. Every change is
 *  stored at once, so Esc and × keep it; an emptied command is not stored and comes back when the field is left. */
export function manageFavorites(run: (cmd: string) => void) {
  if (dialog) return;
  const list = favorites();
  const box = el("div", { class: "fav-list", role: "list" });
  const msg = el("div", { class: "acct-msg" });
  const addIn = el("input", { type: "text", class: "acct-in field", spellcheck: "false", autocomplete: "off",
                              placeholder: t("Novo comando (ex.: PETR4 CHART)", "New command (e.g. PETR4 CHART)"),
                              "aria-label": t("Novo favorito", "New favorite") }) as HTMLInputElement;

  function row(f: Favorite, i: number): HTMLElement {
    const label = el("input", { type: "text", class: "acct-in field", value: f.label ?? "", placeholder: f.cmd, spellcheck: "false", autocomplete: "off",
                                "aria-label": t(`Nome do favorito ${i + 1}`, `Favorite ${i + 1} name`),
                                oninput: () => {
                                  const v = label.value.trim();
                                  if (v) f.label = v;
                                  else delete f.label;
                                  store(list);
                                } }) as HTMLInputElement;
    const cmd = el("input", { type: "text", class: "acct-in field", value: f.cmd, spellcheck: "false", autocomplete: "off",
                              "aria-label": t(`Comando do favorito ${i + 1}`, `Favorite ${i + 1} command`),
                              oninput: () => {
                                const v = clean(cmd.value);
                                cmd.classList.toggle("fav-bad", !v);
                                if (!v) return;
                                f.cmd = v;
                                label.placeholder = v;
                                store(list);
                              },
                              onchange: () => { cmd.value = f.cmd; cmd.classList.remove("fav-bad"); } }) as HTMLInputElement;
    const btn = (act: keyof typeof ICONS, title: string, disabled: boolean, onclick: () => void) =>
      el("button", { type: "button", class: `fav-ib fav-${act}`, "data-act": act, title, "aria-label": title, disabled, onclick }, icon(act, 12));
    const move = (to: number, act: "up" | "down") => {
      [list[i], list[to]] = [list[to]!, list[i]!];
      store(list);
      paint(to, act);
    };
    return el("div", { class: "fav-row", role: "listitem" },
      el("kbd", { class: `fav-k${i < HOTKEYS ? "" : " none"}` }, hotkey(i) ?? "—"),
      label, cmd,
      el("span", { class: "fav-acts" },
        btn("run", t("Executar no painel ativo", "Run in the active panel"), false, () => { dialog?.close(); run(f.cmd); }),
        btn("up", t("Subir", "Move up"), i === 0, () => move(i - 1, "up")),
        btn("down", t("Descer", "Move down"), i === list.length - 1, () => move(i + 1, "down")),
        btn("del", t("Excluir", "Delete"), false, () => {
          list.splice(i, 1);
          store(list);
          paint(Math.min(i, list.length - 1), "del");
        })));
  }

  /** Redraw the rows; `focusRow`/`act`: the button to keep focused after a move or delete (the same one, moved). */
  function paint(focusRow = -1, act = "") {
    box.replaceChildren(
      list.length
        ? el("div", { class: "fav-hd", "aria-hidden": "true" },
            el("span", {}, t("Atalho", "Hotkey")), el("span", {}, t("Nome", "Name")), el("span", {}, t("Comando", "Command")), el("span"))
        : el("p", { class: "fav-empty" }, t("Nenhum favorito ainda. Adicione um comando abaixo, ou use ☆ › Adicionar com um painel aberto.",
                                            "No favorites yet. Add a command below, or use ☆ › Add with a panel open.")),
      ...list.map(row));
    if (!act) return;
    const r = focusRow >= 0 ? box.querySelectorAll(".fav-row")[focusRow] : null; // none left: the new-command field
    (r?.querySelector<HTMLElement>(`[data-act="${act}"]:not(:disabled)`) ?? r?.querySelector<HTMLElement>("input:nth-of-type(2)") ?? addIn).focus();
  }

  const add = el("form", { class: "fav-add",
                           onsubmit: (e: Event) => {
                             e.preventDefault();
                             const c = clean(addIn.value);
                             if (!c) return;
                             const at = list.findIndex((f) => same(f.cmd, c));
                             if (at >= 0) return setMsg(msg, t(`“${c}” já é o favorito ${at + 1}`, `“${c}” is already favorite ${at + 1}`), "bad");
                             list.push({ cmd: c });
                             store(list);
                             addIn.value = "";
                             setMsg(msg, "");
                             paint();
                             addIn.focus();
                           } },
    addIn, el("button", { type: "submit", class: "acct-btn btn" }, t("Adicionar", "Add")));

  paint();
  dialog = openModal(t("Favoritos", "Favorites"),
    el("div", { class: "fav-mgr" },
      el("p", { class: "acct-p" }, t("Ctrl+Shift+1…9 executam os nove primeiros de qualquer lugar; a ordem da lista é a dos atalhos.",
                                     "Ctrl+Shift+1…9 run the first nine from anywhere; the list order is the hotkey order.")),
      box, add, msg),
    () => { dialog = null; });
}

// ------------------------------------------------------------------ FAV function

/** Body of a FAV function: the favourites as a numbered list (a click or "<n> <GO>" runs one in this panel) and a
 *  button for the dialog. Repaints when the list changes, here or in another window. */
export function renderFavorites(v: View) {
  const paint = () => {
    v.tool.replaceChildren(el("button", { type: "button", class: "chip", onclick: () => manageFavorites(v.run) }, t("Gerenciar favoritos…", "Manage favorites…")));
    const list = favorites();
    if (!list.length) {
      return emptyState(v, "Nenhum favorito ainda. O botão ☆ ao lado da linha de comando (ou Opções › Favoritos) adiciona o comando do painel ativo; Ctrl+Shift+1…9 executam os nove primeiros.",
                        "No favorites yet. The ☆ button beside the command line (or Options › Favorites) adds the active panel's command; Ctrl+Shift+1…9 run the first nine.");
    }
    v.body.replaceChildren(table(list.map((f, i) => ({ key: hotkey(i) ?? "", name: nameOf(f), cmd: f.cmd })), [
      { key: "key", label: t("Atalho", "Hotkey") },
      { key: "name", label: t("Nome", "Name") },
      { key: "cmd", label: t("Comando", "Command") },
    ], { numbered: true, onRow: (r) => v.run(r.cmd) }));
  };
  const onStorage = (e: StorageEvent) => { if (e.key === FAVS_KEY) paint(); };
  addEventListener(FAVS_EVENT, paint);
  addEventListener("storage", onStorage);
  v.onDispose(() => {
    removeEventListener(FAVS_EVENT, paint);
    removeEventListener("storage", onStorage);
  });
  paint();
}
