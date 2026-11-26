// A small window over the panel's screen (kit classes .bb-modal) for DS and DOCV: settings, alerts, date range, open a
// document. Esc or × closes it; the panel closes it when it moves on. Keys typed in it stay in it.
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import "./docdialog.css";

export interface DialogAction { label: string; primary?: boolean; run: () => void | false | Promise<void | false>; disabled?: boolean }

export interface Dialog { body: HTMLElement; close: () => void; error: (text: string) => void }

export function docDialog(v: View, title: string, content: (Node | string | null)[], actions: DialogAction[] = []): Dialog {
  const back = document.activeElement as HTMLElement | null;
  const err = el("div", { class: "dd-err down", role: "alert", hidden: true });
  const body = el("div", { class: "bb-modal-body dd-body" }, ...content);
  const close = () => {
    document.removeEventListener("keydown", onKey, true);
    root.remove();
    if (back?.isConnected) back.focus({ preventScroll: true });
  };
  const error = (text: string) => { err.textContent = text; err.hidden = !text; };
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Escape" || e.isComposing || document.querySelector(".menu")) return;
    e.preventDefault();
    e.stopPropagation();
    close();
  };
  const foot = actions.length ? el("div", { class: "bb-modal-foot" }, ...actions.map((a) => el("button", {
    type: "button", class: `bb-modal-btn${a.primary ? " primary" : ""}`, disabled: a.disabled,
    onclick: async (e: Event) => {
      const b = e.currentTarget as HTMLButtonElement;
      b.disabled = true;
      error("");
      try {
        if ((await a.run()) !== false) close();
      } catch (x) {
        error(String((x as Error)?.message ?? x));
      } finally {
        b.disabled = false;
      }
    },
  }, a.label))) : null;
  const box = el("div", { class: "bb-modal dd-modal", role: "dialog", "aria-modal": "true", "aria-label": title },
    el("div", { class: "bb-modal-bar" }, el("span", {}, title),
      el("button", { type: "button", class: "bb-modal-x", title: t("Fechar", "Close"), "aria-label": t("Fechar", "Close"), onclick: close }, "×")),
    body, err, foot);
  const root = el("div", { class: "bb-modal-backdrop dd-backdrop" }, box);
  root.addEventListener("mousedown", (e) => { if (e.target === root) close(); });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Escape") return;
    if (e.key === "Enter" && (e.target as HTMLElement).tagName === "INPUT" && (e.target as HTMLInputElement).type !== "checkbox") foot?.querySelector<HTMLElement>(".primary")?.click();
    e.stopPropagation();
  });
  document.body.append(root);
  document.addEventListener("keydown", onKey, true);
  v.onDispose(close);
  setTimeout(() => (box.querySelector<HTMLElement>("input:not([type=checkbox]), textarea, select, .bb-modal-btn.primary") ?? box.querySelector<HTMLElement>("button"))?.focus(), 0);
  return { body, close, error };
}

export const field = (label: string, control: Node, hint?: string) =>
  el("label", { class: "dd-field" }, el("span", { class: "dd-lbl" }, label), control, hint ? el("span", { class: "dd-hint" }, hint) : null);

export const input = (value: string, attrs: Record<string, unknown> = {}) =>
  el("input", { class: "field sm dd-in", type: "text", spellcheck: "false", value, ...attrs }) as HTMLInputElement;

export function select(value: string, options: [string, string][]): HTMLSelectElement {
  const s = el("select", { class: "field sm dd-in" }, ...options.map(([v, l]) => el("option", { value: v, selected: v === value }, l))) as HTMLSelectElement;
  s.value = value;
  return s;
}

export function check(label: string, on: boolean): { row: HTMLElement; box: HTMLInputElement } {
  const box = el("input", { type: "checkbox", checked: on }) as HTMLInputElement;
  return { row: el("label", { class: "dd-check" }, box, " ", label), box };
}
