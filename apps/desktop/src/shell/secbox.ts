// The amber box of a screen's crimson bar, as in the terminal: it is a field. A click selects the security; typing lists
// the matching SECURITIES under the bar (symbol | name, what matches in bold); Enter loads the marked one — or, with
// none marked, the one typed — in this panel, which keeps its function and its options. ↑↓ move, ↓ on an untouched box
// (or its caret) lists the recent securities, Esc (or leaving the box) puts the security back. Boxes with a list of their own (ALLQ's
// pairs, CCRV's curves) pass `choices` and `pick`. The panel does the loading: the box only sends "pbb:load-security"
// (panels.ts). Until it is clicked the box is a security like any other: right-click and drag (secactions.ts).
// Styles: screen.css (.fa-sec, .secdd).
import { api } from "../api";
import { QUALIFIERS, looksLikeTicker, lookup, macroId, parse, secLabel, withMarket } from "../command";
import { t } from "../format";
import { history, settings } from "../state";
import { el, toast } from "../ui";
import { fold, matchRecentSecurities } from "./fuzzy";
import { marks, rankChoices, stillMatches } from "./marks";
import { recentSecurities } from "./recents";

export interface SecChoice { id: string; label: string; name: string }
export interface SecBoxOpts {
  /** The security shown (its right-click and drag too). */
  sec?: string;
  /** The text of the box, when it is not the security's label. */
  label?: string;
  cls?: string;
  /** A list of the box's own, instead of the security search ("" = all of it). */
  choices?: (typed: string) => SecChoice[];
  /** Takes what is chosen (or the securities typed) instead of loading it in the panel. */
  pick?: (id: string) => void;
  placeholder?: string;
}
interface SecHit { ticker: string; name?: string; market?: string; desc?: string; desc_en?: string; fixture?: boolean }

const LIMIT = 10, DEBOUNCE_MS = 90, WAIT_MS = 1500;
const answers = new Map<string, SecChoice[]>();
const known = new Map<string, SecChoice>();
/** Markets that the symbol's own key already says ("CDI Index"). */
const IN_LABEL = new Set(["Cripto", "Índice", "Commodity", "Moeda"]);

const labelOf = (id: string) => secLabel(macroId(id) ?? withMarket(id)[0]);

function choiceOf(h: SecHit): SecChoice {
  const name = (h.name || (settings.lang === "en" ? h.desc_en : h.desc) || h.desc || "").trim();
  const where = !h.market || IN_LABEL.has(h.market) ? "" : h.market === "US" ? t("EUA", "U.S.") : h.market;
  const tag = [where, h.fixture ? t("demonstração", "demo") : ""].filter(Boolean).join(", ");
  const c = { id: h.ticker, label: labelOf(h.ticker), name: name && tag && !name.endsWith(`(${tag})`) ? `${name} (${tag})` : name };
  known.set(c.id, c);
  if (known.size > 400) known.delete(known.keys().next().value!);
  return c;
}

/** What to ask the search for: "HON US Equity" is HON.US, "petr4 bz" is PETR4, words of a name stay as typed. */
function termOf(typed: string): string {
  const tk = typed.toUpperCase().split(/\s+/).filter(Boolean);
  if (tk.length > 1 && QUALIFIERS.has(tk[tk.length - 1])) tk.pop();
  const [id, used] = tk.length === 2 ? withMarket(tk[0], tk[1]) : ["", 0];
  return used ? id : tk.join(" ");
}

/** A security typed in full: a B3 code, a market ("HON US"), a suffix or pair, or a macro word. */
function typedInFull(typed: string): boolean {
  const tk = typed.toUpperCase().split(/\s+/);
  return looksLikeTicker(tk[0])
    && (/^[A-Z]{4}\d{1,2}[A-Z]?$/.test(tk[0]) || /[.=-]/.test(tk[0]) || withMarket(tk[0], tk[1])[1] > 0 || macroId(tk[0]) !== undefined);
}

const secOfCmd = (cmd: string) => {
  const p = parse(cmd);
  return p.kind === "fn" && p.explicitSecurity ? p.ctx.security : undefined;
};

/** One box at a time is being typed in. A screen that redraws its bar meanwhile gets the typing back (adopt). */
interface Live {
  box: HTMLElement; input: HTMLInputElement; o: SecBoxOpts; panel: Element | null; list: HTMLElement;
  rows: SecChoice[]; sel: number; dirty: boolean; seq: number; timer: number; ctl: AbortController | null; pending: Promise<void> | null;
}
let live: Live | null = null;

const boxLabel = (o: SecBoxOpts) => o.label ?? (o.sec ? secLabel(o.sec) : "");

export function secBox(o: SecBoxOpts): HTMLElement {
  const label = boxLabel(o);
  const input = el("input", { class: "fa-sec-in", type: "text", size: 1, spellcheck: "false", autocomplete: "off", role: "combobox", value: label, placeholder: o.placeholder,
    "aria-label": t("Ativo", "Security"), "aria-autocomplete": "list", "aria-expanded": "false" }) as HTMLInputElement;
  const box = el("span", { class: `fa-sec ${o.cls ?? ""}`.trim(), "data-sec": o.sec, "data-label": label,
    title: o.placeholder ? undefined : t("Clique e digite outro ativo", "Click and type another security") }, input);
  const caretTip = o.choices ? t("Lista", "List") : t("Ativos recentes", "Recent securities");
  if (!o.placeholder) box.append(el("button", { type: "button", class: "fa-sec-dd", tabindex: "-1", title: caretTip, "aria-label": caretTip, draggable: "false",
    onmousedown: (e: Event) => e.preventDefault(),
    onclick: (e: Event) => {
      e.stopPropagation();
      if (live?.box === box && !live.list.hidden) return end(); // open: the caret closes it
      input.focus();
      if (live?.box !== box || live.dirty) return;
      recentRows(live);
      if (!live.rows.length) toast(t("Nenhum ativo recente", "No recent security"), 1800);
    } }));
  // A click edits; the box keeps the drag and the right-click (the field takes the mouse only while it is typed in).
  box.addEventListener("click", () => { if (document.activeElement !== input) input.focus(); });
  input.addEventListener("focus", () => { if (live?.box !== box) begin(box, input, o); });
  input.addEventListener("blur", () => setTimeout(() => {
    if (live?.box !== box || document.activeElement === input) return;
    if (input.isConnected) end();
    else setTimeout(() => { if (live?.box === box) end(); }, 400); // the bar is being redrawn: adopt() takes over
  }));
  input.addEventListener("input", (e) => {
    if (live?.box !== box || (e as InputEvent).isComposing) return;
    const at = input.selectionStart, up = input.value.toUpperCase();
    if (up !== input.value && up.length === input.value.length) {
      input.value = up;
      input.setSelectionRange(at, at);
    }
    live.dirty = true;
    refresh();
  });
  input.addEventListener("keydown", onKey);
  queueMicrotask(() => adopt(box, input, o));
  return box;
}

function begin(box: HTMLElement, input: HTMLInputElement, o: SecBoxOpts) {
  end();
  const list = el("div", { class: "secdd", id: "secdd", role: "listbox", "aria-label": t("Ativos", "Securities"), hidden: true,
    onmousedown: (e: Event) => e.preventDefault() });
  document.body.append(list);
  live = { box, input, o, list, panel: box.closest(".panel"), rows: [], sel: -1, dirty: false, seq: 0, timer: 0, ctl: null, pending: null };
  input.setAttribute("aria-controls", "secdd");
  box.draggable = false;
  input.select();
  window.addEventListener("resize", end);
}

/** The bar was drawn again while its box was being typed in: the new box goes on from there. */
function adopt(box: HTMLElement, input: HTMLInputElement, o: SecBoxOpts) {
  const x = live;
  if (!x || x.box === box || x.box.isConnected || !box.isConnected || box.closest(".panel") !== x.panel || boxLabel(x.o) !== boxLabel(o)) return;
  const { value, selectionStart, selectionEnd } = x.input;
  Object.assign(x, { box, input, o });
  box.draggable = false;
  input.value = value;
  input.setAttribute("aria-controls", "secdd");
  input.focus();
  input.setSelectionRange(selectionStart, selectionEnd);
  paint();
}

function end() {
  const x = live;
  if (!x) return;
  live = null;
  clearTimeout(x.timer);
  x.ctl?.abort();
  x.list.remove();
  window.removeEventListener("resize", end);
  x.input.value = boxLabel(x.o);
  x.input.setAttribute("aria-expanded", "false");
  x.input.removeAttribute("aria-activedescendant");
  x.input.setSelectionRange(0, 0);
  x.box.removeAttribute("draggable"); // secactions.ts makes it draggable again on hover
  if (document.activeElement === x.input) x.input.blur();
}

const recents = () => recentSecurities(history, secOfCmd);
const recentChoice = (id: string): SecChoice => known.get(id) ?? { id, label: labelOf(id), name: "" };

/** The rows for what is typed: at once from the recent ones and what the search said before, then from its answer. */
function refresh() {
  const x = live;
  if (!x) return;
  const mine = ++x.seq;
  clearTimeout(x.timer);
  x.ctl?.abort();
  x.sel = -1;
  x.pending = null;
  const typed = x.input.value.trim();
  if (!typed) {
    x.rows = [];
    return paint();
  }
  if (x.o.choices) {
    x.rows = rankChoices(typed, x.o.choices(typed)).slice(0, LIMIT);
    return paint();
  }
  const term = termOf(typed);
  const compose = (found: readonly SecChoice[]) => {
    const seen = new Set<string>();
    const all = [...matchRecentSecurities(term, recents(), 3).map(recentChoice), ...found, ...x.rows.filter((c) => stillMatches(typed, c))]
      .filter((c) => !seen.has(c.label) && !!seen.add(c.label));
    return rankChoices(typed, all.map((c) => known.get(c.id) ?? c)).slice(0, LIMIT);
  };
  const ready = answers.get(term);
  x.rows = compose(ready ?? []);
  paint(!ready);
  if (ready) return;
  x.pending = new Promise<void>((done) => {
    x.timer = window.setTimeout(async () => {
      const ctl = (x.ctl = new AbortController());
      try {
        const res = await api<{ items?: SecHit[] }>(`/api/search?q=${encodeURIComponent(term)}`, { signal: ctl.signal });
        const found = (res.items ?? []).map(choiceOf);
        answers.set(term, found);
        if (answers.size > 60) answers.delete(answers.keys().next().value!);
        if (live === x && mine === x.seq) {
          const marked = x.rows[x.sel]?.id;
          x.rows = compose(found);
          x.sel = marked ? x.rows.findIndex((c) => c.id === marked) : -1;
          paint();
        }
      } catch {
        if (live === x && mine === x.seq) paint(); // worker busy or offline: the recent ones are there
      }
      done();
    }, DEBOUNCE_MS);
  });
}

function paint(searching = false) {
  const x = live;
  if (!x) return;
  const typed = x.input.value.trim();
  const open = !!x.rows.length || (x.dirty && !!typed);
  x.list.hidden = !open;
  x.input.setAttribute("aria-expanded", String(open));
  if (!open) return;
  const words = x.dirty ? fold(typed).split(/\s+/).filter(Boolean) : [];
  const bold = (s: string) => marks(s, words, Infinity).map((p) => (p.on ? el("b", {}, p.text) : p.text));
  x.list.replaceChildren(
    el("div", { class: "secdd-h" }, t("ATIVOS", "SECURITIES")),
    ...x.rows.map((c, i) => el("div", { class: "secdd-row", id: `secdd-${i}`, role: "option",
      onmousemove: () => { if (live === x && x.sel !== i) { x.sel = i; mark(); } },
      onmousedown: (e: MouseEvent) => { e.preventDefault(); if (e.button === 0) choose(c); } },
      el("span", { class: "secdd-s" }, ...bold(c.label)), el("span", { class: "secdd-n" }, ...bold(c.name)))),
    ...(x.rows.length ? [] : [el("div", { class: "secdd-no" }, searching ? t("Buscando…", "Searching…") : t("Nenhum ativo encontrado", "No security found"))]));
  place();
  mark();
}

function mark() {
  const x = live;
  if (!x) return;
  x.list.querySelectorAll<HTMLElement>(".secdd-row").forEach((r, i) => {
    r.setAttribute("aria-selected", String(i === x.sel));
    if (i === x.sel) r.scrollIntoView({ block: "nearest" });
  });
  if (x.sel >= 0) x.input.setAttribute("aria-activedescendant", `secdd-${x.sel}`);
  else x.input.removeAttribute("aria-activedescendant");
}

/** Under the bar, from the box to the panel's right edge (a narrow panel lets it past its edge, never past the window's). */
function place() {
  const x = live;
  if (!x) return;
  const at = x.box.getBoundingClientRect(), bar = (x.box.closest(".fa-bar") ?? x.box).getBoundingClientRect();
  const edge = (x.panel ?? document.body).getBoundingClientRect().right;
  const free = Math.max(160, innerWidth - at.left - 4);
  const width = Math.min(free, Math.max(Math.min(edge - at.left - 5, 640), 340));
  const below = innerHeight - bar.bottom - 6, up = below < 170 && bar.top > below; // near the bottom of the window it opens upwards
  Object.assign(x.list.style, { left: `${Math.round(at.left)}px`, width: `${Math.round(width)}px`, top: up ? "auto" : `${Math.round(bar.bottom)}px`,
    bottom: up ? `${Math.round(innerHeight - bar.top)}px` : "auto", maxHeight: `${Math.max(90, Math.round(up ? bar.top - 6 : below))}px` });
}

function onKey(e: KeyboardEvent) {
  const x = live;
  if (!x || e.currentTarget !== x.input || e.isComposing) return;
  if (!["ArrowDown", "ArrowUp", "Enter", "Escape"].includes(e.key)) return;
  e.preventDefault();
  e.stopPropagation();
  if (e.key === "Escape") return end();
  if (e.key === "Enter") return void commit(x);
  if (!x.dirty && !x.rows.length) return recentRows(x);
  if (!x.rows.length) return;
  const step = e.key === "ArrowDown" ? 1 : -1;
  x.sel = x.sel < 0 ? (step > 0 ? 0 : x.rows.length - 1) : (x.sel + step + x.rows.length) % x.rows.length;
  mark();
}

/** An untouched box: what was opened lately (or the box's own list). */
function recentRows(x: Live) {
  x.rows = (x.o.choices ? x.o.choices("") : recents().filter((id) => id !== x.o.sec).map(recentChoice)).slice(0, LIMIT);
  x.sel = x.rows.length ? 0 : -1;
  paint();
}

async function commit(x: Live) {
  const typed = x.input.value.trim();
  if (x.sel >= 0 && x.rows[x.sel]) return choose(x.rows[x.sel]);
  if (!typed || !x.dirty || fold(typed) === fold(boxLabel(x.o))) return end();
  const q = fold(typed).replace(/\s+/g, " ");
  const exact = () => x.rows.find((c) => fold(c.label) === q) ?? x.rows.find((c) => fold(c.label).split(" ")[0] === q);
  const full = !x.o.choices && typedInFull(typed);
  if (!exact() && !full && x.pending) await Promise.race([x.pending, new Promise((r) => setTimeout(r, WAIT_MS))]);
  if (live !== x || x.input.value.trim() !== typed) return; // typed on, or left, while the search answered
  const hit = exact() ?? (full ? undefined : x.rows[0]);
  if (hit) return choose(hit);
  const p = x.o.choices ? null : parse(typed);
  const words = typed.toUpperCase().split(/[\s,]+/).filter(Boolean);
  if (p?.kind === "fn" && p.explicitSecurity && looksLikeTicker(words[0])) return send(typed);
  if (p && x.o.pick && words.length > 1 && words.every(looksLikeTicker)) return send(words.join(" ")); // several at once
  toast(t(`Nenhum ativo encontrado: ${typed}`, `No security found: ${typed}`));
  x.input.select();
}

function choose(c: SecChoice) {
  const x = live;
  if (!x) return;
  send(lookup(c.id) ? macroId(c.id) ?? c.id : c.id, c.label); // a macro word that is also a function's name
}

/** Loads a security in the box's panel (or hands it to the box's owner). The box shows it at once; the panel draws the rest. */
function send(cmd: string, label?: string) {
  const x = live;
  if (!x) return;
  const { box, input, o } = x;
  end();
  if (o.pick) return o.pick(cmd);
  if (label) {
    input.value = label;
    box.dataset.label = label;
  }
  box.dispatchEvent(new CustomEvent<string>("pbb:load-security", { bubbles: true, detail: cmd }));
}
