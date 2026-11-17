// A command that could not be parsed ("PETR4 XYZ") is answered right under the command line: a small message attached to
// the bar that clears on the next keystroke, Escape, focus leaving the line or after a few seconds. When the parser has a
// guess ("Did you mean DESC?") the guess is a button that runs it. Without a mounted bar (pop-out, early boot) it falls
// back to a toast.
import "./cmderror.css";
import { t } from "../format";
import { el, toast } from "../ui";

let bar: { input: HTMLInputElement; box: HTMLElement; run: (cmd: string) => void } | null = null;
let msgEl: HTMLElement | null = null;
let timer = 0;

export function clearCommandError() {
  clearTimeout(timer);
  msgEl?.remove();
  msgEl = null;
}

/** Wire the command line: `run` executes a suggested command. */
export function installCommandError(input: HTMLInputElement, run: (cmd: string) => void) {
  const box = (input.closest(".tb-cmd") as HTMLElement | null) ?? input.parentElement;
  if (!box) return;
  bar = { input, box, run };
  input.addEventListener("input", clearCommandError);
  input.addEventListener("blur", () => setTimeout(() => { if (!msgEl?.matches(":hover")) clearCommandError(); }, 150));
  input.addEventListener("keydown", (e) => { if (e.key === "Escape") clearCommandError(); });
}

export function showCommandError(message: string, suggest?: string) {
  if (!bar || !bar.box.isConnected) return toast(message);
  clearCommandError();
  const { box, input, run } = bar;
  msgEl = el("div", { class: "cmd-err", role: "alert" },
    el("span", { class: "cmd-err-tx" }, message),
    suggest ? el("button", { type: "button", class: "cmd-err-go", title: t("Executar", "Run"),
                             onclick: () => { clearCommandError(); input.value = suggest; run(suggest); } }, suggest) : null);
  box.append(msgEl);
  timer = window.setTimeout(clearCommandError, 8000);
}
