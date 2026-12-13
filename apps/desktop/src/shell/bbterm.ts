// The terminal's title line on a panel: its own back / forward, security field, function picker, options and help, restyled
// by bbterm.css, plus "Related Functions Menu" and "Message". Every panel of the main window has it under Clássico; DESC and CHART keep
// it in both themes (terminalChrome).
import { api } from "../api";
import { secLabel } from "../command";
import { setDeskGap } from "../desktop";
import { isClassic, THEME_SET } from "../design/theme";
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import "./bbterm.css";

const SVG = "http://www.w3.org/2000/svg";
function glyph(box: string, d: string, cls: string): SVGSVGElement {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", box);
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}

/** "ALPHABET INC-CL A" reads "ALPHABET INC-A Equity" on the title line. */
export const titleName = (name: string, key = "Equity") => `${name.toUpperCase().replace(/-CL /, "-").replace(/\.$/, "")} ${key}`;

/** Screens that take the terminal's look in both themes. */
const OWN = ["des-term", "gp-term", "fxip-term", "anr-term"];
/** The mnemonic the title line shows where the terminal's differs from the function's. */
export const MNEMONIC: Record<string, string> = { DESC: "DES", CHART: "GP", SERIES: "GP" };

/** Under Clássico every panel of the main window has the line. A popped-out or Launchpad window (body.solo) keeps the rows
 *  it has of its own (the navigation row, or the title row that is the window's). */
const SOLO = new URLSearchParams(location.search).has("solo");
export const terminalFrames = () => isClassic() && !SOLO;
const paintClass = (panel: Element) => panel.classList.toggle("bbterm", terminalFrames() || OWN.some((c) => panel.classList.contains(c)));
// The panels sit under the tab strip as the terminal's windows: 2 px apart under Clássico, the desk's 8 px under Moderno.
const deskGap = () => setDeskGap(terminalFrames() ? 2 : 8);
deskGap();
window.addEventListener(THEME_SET, () => { deskGap(); document.querySelectorAll(".panel").forEach(paintClass); });

/* Where the keyboard is, as the terminal shows it on its tab strip: light grey while it is on the command line (typing,
   or right after a function opened, when the next keys go to the command line), dark grey once the user clicks into the
   screen. html.kbd-cmd; the colours are in bbterm.css. */
const CMD_LINE = ".pw-cmd, #cmd, .tb-cmd-row, .wst";
export function keyboardOnCommandLine(on: boolean): void {
  document.documentElement.classList.toggle("kbd-cmd", on);
}
document.addEventListener("focusin", (e) => {
  const t = e.target as Element | null;
  if (t?.closest?.(CMD_LINE)) keyboardOnCommandLine(true);
  else if (t?.closest?.("input, textarea, select, [contenteditable]")) keyboardOnCommandLine(false);
}, true);
document.addEventListener("pointerdown", (e) => {
  const t = e.target as Element | null;
  if (t?.closest?.(".panel") && !t.closest(CMD_LINE)) keyboardOnCommandLine(false);
}, true);
keyboardOnCommandLine(true);

/** Company names, asked once per security (a failed request is asked again). */
const names = new Map<string, Promise<string | null>>();
function nameOf(sec: string): Promise<string | null> {
  let name = names.get(sec);
  if (!name) {
    name = api<{ company?: { name?: string }; security?: { name?: string }; quote?: { name?: string } }>(`/api/security/${sec}`)
      .then((d) => d.company?.name ?? d.security?.name ?? d.quote?.name ?? null)
      .catch(() => { names.delete(sec); return null; });
    names.set(sec, name);
  }
  return name;
}

/** "ALPHABET INC-A Equity" once the name is known (`repaint` runs then), the security's label until then. */
const known = new Map<string, string>();
/** Window event: a security's name became known from a screen (main.ts paints the tabs again). */
export const SEC_TITLE = "pbb:sec-title";
export function secTitle(sec: string, repaint: () => void): string {
  const label = secLabel(sec);
  const key = / (Equity|Index|Comdty|Curncy|Crypto)$/.exec(label)?.[1];
  if (!key) return label;
  const n = known.get(sec);
  if (n) return n;
  void nameOf(sec).then((x) => { if (x && !known.has(sec)) { known.set(sec, titleName(x, key)); repaint(); } });
  return label;
}

/** The two keys of the line the panel does not have of its own, and `paint` for each time the line is drawn again. */
export function terminalFrame(panel: HTMLElement, title: HTMLElement, message: () => void): { paint: (fn: string | null, sec: string | null) => void } {
  const rel = el("button", { type: "button", class: "dt-rel", "data-tauri-drag-region": "false",
    onclick: (e: Event) => { e.stopPropagation(); (e.currentTarget as HTMLElement).dispatchEvent(new CustomEvent("pbb:related", { bubbles: true })); } },
    el("span"), glyph("0 0 10 12", "M1 1l4 4 4-4M1 6l4 4 4-4", "dt-chev"));
  const msg = el("button", { type: "button", class: "dt-msg", "data-tauri-drag-region": "false", onclick: (e: Event) => { e.stopPropagation(); message(); } },
    glyph("0 0 18 16", "M0 0h18v2.2L9 9 0 2.2zM0 4.8l9 6.8 9-6.8V16H0z", "dt-env"), el("span"));
  title.append(rel, msg);
  let shown = "";
  return { paint: (fn, sec) => {
    paintClass(panel);
    // a function that just opened leaves the keyboard on the command line
    const now = `${fn}|${sec}`;
    if (now !== shown) { if (shown && panel.classList.contains("active")) keyboardOnCommandLine(true); shown = now; }
    (rel.firstElementChild as HTMLElement).textContent = t("Menu de funções relacionadas", "Related Functions Menu");
    (msg.lastElementChild as HTMLElement).textContent = t("Mensagem", "Message");
    panel.style.setProperty("--bbt-fn", `"${fn ? MNEMONIC[fn] ?? fn : t("Função", "Function")} ▾"`);
    const box = title.querySelector<HTMLElement>(".psec .fa-sec");
    if (!box || !sec) return;
    const key = / (Equity|Index|Comdty|Curncy|Crypto)$/.exec(secLabel(sec))?.[1];
    if (!key) return; // a macro series keeps its id
    void nameOf(sec).then((n) => { if (n && box.isConnected) box.dataset.name = titleName(n, key); });
  } };
}

/** A screen with the terminal's look in both themes. `cls`: its class on the panel; `key`: the security's yellow key. */
export function terminalChrome(v: View, o: { cls: string; key?: string }): { name: (n: string) => void } {
  const panel = v.header?.closest<HTMLElement>(".panel") ?? null;
  if (!panel) return { name: () => {} };
  panel.classList.add("bbterm", o.cls);
  v.onDispose(() => { panel.classList.remove(o.cls); paintClass(panel); });
  return { name: (n) => {
    const box = panel.querySelector<HTMLElement>(":scope > .ptitle .psec .fa-sec");
    if (!box) return;
    box.dataset.name = titleName(n, o.key);
    // the screen's tab takes the name too (secTitle)
    const sec = box.dataset.sec;
    if (sec && known.get(sec) !== box.dataset.name) { known.set(sec, box.dataset.name); window.dispatchEvent(new CustomEvent(SEC_TITLE)); }
  } };
}
