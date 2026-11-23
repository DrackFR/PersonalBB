// Goal-first assistant (PBB-04A): shown once to a profile with no connector key (per /api/health "keys") that has not
// finished or dismissed it. Step 1 asks the goal (or "continue without keys"); step 2 shows what already works with no
// key plus only the optional connectors that goal can use (AI apart, off until enabled) and saves + tests a key through
// the same endpoints as SOURCES; step 3 opens a starter workspace, real public ones tagged apart from the DEMO3 (FIXTURE)
// demo. The state machine, catalogue and telemetry are in onboarding-logic.ts. Reopened any time with openOnboarding() (HELP).
import { api, post } from "./api";
import { t } from "./format";
import { VIEW_LABELS } from "./panels";
import { load, save, settings } from "./state";
import { el, toast } from "./ui";
import {
  GOAL_DEFS, GOALS, aiConnector, aiNote, complete, connectorsForGoal, continueWithoutKeys, continueWithoutKeysLabel, dataBadge,
  dismiss, emitOnboardingTrace, initialState, markKeySaved, nextStep, prevStep, publicModeNote, publicSourcesForGoal,
  recommendedStarter, selectGoal, skip, startersForGoal, traceOf,
  type ConnectorInfo, type OnboardingGoal, type OnboardingState, type Pair, type Starter,
} from "./onboarding-logic";
import "./onboarding.css";

export interface OnboardingHost {
  openWorkspace(name: string): void;
  run(cmd: string): void;
}

const DONE_KEY = "pbb.onboarding"; // "done" | "dismissed": never shown again on its own
const tp = (p: Pair) => t(p[0], p[1]);
const lang = () => (settings.lang === "en" ? "en" : "pt");

let host: OnboardingHost | null = null;
let isOpen = false;

/** Show the assistant once: when no connector key is set and the profile has not finished or dismissed it. Returns
 *  whether it opened. Also keeps `h` for openOnboarding(). */
export async function maybeShowOnboarding(h: OnboardingHost): Promise<boolean> {
  host = h;
  if (load<string | null>(DONE_KEY, null)) return false;
  const health = await api<{ keys?: Record<string, boolean> }>("/api/health").catch(() => null);
  const keys = health?.keys;
  if (!keys || Object.values(keys).some(Boolean)) return false;
  openOnboarding();
  return true;
}

/** Open the assistant (HELP, or the first run). Needs the host given to maybeShowOnboarding (main.ts calls it at start). */
export function openOnboarding() {
  if (!host || isOpen) return;
  const h = host;
  const restore = document.activeElement;
  let st: OnboardingState = initialState();
  let connectors: Promise<Map<string, any>> | null = null; // one /api/connectors call per opening
  const body = el("div", { class: "onb-body" });
  const stepNo = el("span", { class: "onb-step", "aria-live": "polite" });
  const back = el("button", { type: "button", class: "btn onb-btn", onclick: () => move(prevStep(st)) }, t("Voltar", "Back"));
  const next = el("button", { type: "button", class: "btn primary onb-btn", onclick: onNext });
  const sheet = el("div", { class: "onb-sheet", role: "dialog", "aria-modal": "true", "aria-labelledby": "onb-title" },
    el("div", { class: "onb-head" },
      el("h2", { id: "onb-title" }, t("Primeiros passos", "Getting started")), stepNo,
      el("button", { type: "button", class: "ibtn onb-x", title: t("Agora não (Esc)", "Not now (Esc)"), "aria-label": t("Fechar o assistente", "Close the assistant"),
                     onclick: () => finish(dismiss(st)) }, "×")),
    body,
    el("div", { class: "onb-foot" },
      el("button", { type: "button", class: "btn ghost onb-btn link", onclick: () => finish(skip(st)) }, t("Agora não", "Not now")),
      el("span", { class: "onb-sp" }), back, next));
  const root = el("div", { class: "onb-overlay" }, sheet);

  /** Apply a transition: trace it, close the dialog when it ended, redraw otherwise. */
  function move(n: OnboardingState) {
    if (n === st) return;
    st = n;
    emitOnboardingTrace(traceOf(st));
    if (st.status !== "open") return finish(st, true);
    render();
  }

  function onNext() {
    if (st.step === 3 && st.goal) move(complete(st, recommendedStarter(st.goal).id));
    else move(nextStep(st));
  }

  function render() {
    stepNo.textContent = t(`${st.step} de 3`, `${st.step} of 3`);
    back.hidden = st.step === 1;
    next.hidden = false;
    next.disabled = false;
    if (st.step === 1) { next.textContent = t("Próximo", "Next"); next.disabled = !st.goal; }
    else if (st.step === 2) next.textContent = t("Próximo", "Next");
    else next.textContent = t("Abrir o recomendado", "Open the recommended one");
    body.replaceChildren(...(st.step === 1 ? goalStep() : st.step === 2 ? keysStep(st.goal!) : workspaceStep(st.goal!)));
    body.scrollTop = 0;
    (body.querySelector<HTMLElement>(".onb-card[aria-pressed='true'], .onb-card, input") ?? next).focus();
  }

  /** Close the dialog. `traced`: the transition already emitted its event. */
  function finish(final: OnboardingState, traced = false) {
    if (final.status === "open") return;
    if (!traced) { st = final; emitOnboardingTrace(traceOf(st)); }
    save(DONE_KEY, final.status);
    close();
    const c = final.choice;
    if (c) {
      if (c.workspace) h.openWorkspace(c.workspace);
      if (c.command) h.run(c.command);
    } else toast(t("Assistente fechado — reabra em HELP ou configure as chaves em SOURCES", "Assistant closed — reopen it from HELP or set keys in SOURCES"));
  }

  function close() {
    root.remove();
    isOpen = false;
    if (restore instanceof HTMLElement && restore.isConnected) restore.focus();
  }

  // Keys stay inside the dialog: Esc closes it, Tab cycles through its controls, and the shell's "type anywhere to
  // start a command" never sees them.
  sheet.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Escape") { e.preventDefault(); finish(dismiss(st)); return; }
    if (e.key !== "Tab") return;
    const all = [...sheet.querySelectorAll<HTMLElement>("button:not(:disabled), input, a[href], [tabindex='0']")].filter((x) => !x.hidden && x.offsetParent);
    const i = all.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey ? i <= 0 : i === all.length - 1) {
      e.preventDefault();
      all[e.shiftKey ? all.length - 1 : 0]?.focus();
    }
  });

  const badge = (kind: "public" | "personal" | "demo") => {
    const b = dataBadge(kind, lang());
    return el("span", { class: `onb-tag ${b.tone}` }, b.text);
  };

  // ---- step 1: the goal ------------------------------------------------------------------------------------------
  function goalStep(): HTMLElement[] {
    const card = (g: OnboardingGoal) => {
      const d = GOAL_DEFS[g];
      return el("button", { type: "button", class: "onb-card", "aria-pressed": String(st.goal === g), onclick: () => move(selectGoal(st, g)) },
        el("b", {}, tp(d.title)), el("span", { class: "onb-blurb" }, tp(d.blurb)));
    };
    return [
      el("p", { class: "onb-lead" }, t("O que você quer fazer primeiro? Isso escolhe as fontes e o workspace inicial — dá para mudar tudo depois.",
                                      "What do you want to do first? This picks the sources and the starter workspace — you can change everything later.")),
      el("div", { class: "onb-cards", role: "group", "aria-label": t("Objetivo inicial", "Initial goal") }, ...GOALS.map(card)),
      el("div", { class: "onb-nokeys" },
        el("button", { type: "button", class: "btn primary onb-cta", onclick: () => move(continueWithoutKeys(st)) }, continueWithoutKeysLabel(lang())),
        el("p", { class: "onb-note" }, publicModeNote(lang()))),
    ];
  }

  // ---- step 2: sources and optional keys for the goal ------------------------------------------------------------
  function keysStep(goal: OnboardingGoal): HTMLElement[] {
    const pub = publicSourcesForGoal(goal);
    const dataList = el("div", { class: "onb-conns", "aria-busy": "true" }, el("p", { class: "onb-muted" }, t("Carregando conectores…", "Loading connectors…")));
    const aiList = el("div", { class: "onb-conns" });
    connectors ??= api("/api/connectors").then((d: any) => new Map<string, any>(d.connectors.map((c: any) => [c.id, c])));
    connectors.then((byId) => {
      dataList.removeAttribute("aria-busy");
      const rows = connectorsForGoal(goal).filter((o) => byId.has(o.id)).map((o) => connectorRow(byId.get(o.id), o));
      dataList.replaceChildren(...(rows.length ? rows : [el("p", { class: "onb-muted" }, t("Nenhum conector opcional disponível.", "No optional connector available."))]));
      const ai = aiConnector();
      if (byId.has(ai.id)) aiList.replaceChildren(connectorRow(byId.get(ai.id), ai));
    }).catch((e) => {
      connectors = null;
      dataList.removeAttribute("aria-busy");
      dataList.replaceChildren(el("p", { class: "onb-err" }, String((e as Error).message ?? e)));
    });
    return [
      el("h3", { class: "onb-sec" }, t("Já funciona, sem nenhuma chave", "Already works, with no key")),
      el("ul", { class: "onb-pub" }, ...pub.map((s) =>
        el("li", {}, el("b", {}, s.name), badge("public"),
          el("span", { class: "onb-fns" }, s.fns),
          el("span", { class: "onb-blurb" }, tp(s.covers) + (s.setup === "manual-import" ? t(" (importação manual)", " (manual import)") : ""))))),
      el("h3", { class: "onb-sec" }, t(`Chaves opcionais para: ${tp(GOAL_DEFS[goal].title)}`, `Optional keys for: ${tp(GOAL_DEFS[goal].title)}`)),
      el("p", { class: "onb-lead" }, t("Cada chave libera mais dados — todas são opcionais e ficam guardadas cifradas neste computador ou no cofre da sua conta. Dá para fazer isso depois em ",
                                      "Each key unlocks more data — all are optional and stored encrypted on this computer or in your account vault. You can do this later in "),
        el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); close(); h.run("SOURCES"); } }, "SOURCES"), "."),
      dataList,
      el("h3", { class: "onb-sec" }, t("IA (ASK) — opcional", "AI (ASK) — optional")),
      el("p", { class: "onb-note" }, aiNote(lang())),
      aiList,
    ];
  }

  function connectorRow(c: any, o: ConnectorInfo): HTMLElement {
    const inputId = `onb-key-${c.id}`;
    const state = el("span", { class: `onb-state ${c.key_origin ? "ok" : ""}` }, c.key_origin ? t("definida", "set") : t("não definida", "not set"));
    const out = el("div", { class: "onb-out", role: "status" });
    const input = el("input", { id: inputId, class: "field", type: c.plain ? "text" : "password", autocomplete: "off", spellcheck: "false",
                                placeholder: c.hint ?? c.secret }) as HTMLInputElement;
    const saveAndTest = async () => {
      if (!input.value.trim()) { out.className = "onb-out bad"; out.textContent = t("Cole a chave primeiro.", "Paste the key first."); input.focus(); return; }
      out.className = "onb-out";
      out.textContent = t("salvando e testando…", "saving and testing…");
      try {
        await post(`/api/connectors/${c.id}/key`, { value: input.value, secret: c.secret });
        input.value = "";
        state.className = "onb-state ok";
        state.textContent = t("definida", "set");
        st = markKeySaved(st);
        const r = await post(`/api/connectors/${c.id}/test`, {});
        out.className = `onb-out ${r.ok ? "ok" : "bad"}`;
        out.textContent = r.ok ? `${t("OK", "OK")} — ${r.message}` : r.message;
      } catch (e) {
        out.className = "onb-out bad";
        out.textContent = String((e as Error).message ?? e);
      }
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") void saveAndTest(); });
    return el("div", { class: "onb-conn" },
      el("div", { class: "onb-conn-h" },
        el("label", { for: inputId }, c.name), state,
        el("span", { class: "onb-fns" }, o.fns),
        el("a", { href: c.url, target: "_blank", rel: "noopener noreferrer" }, o.kind === "identity" ? t("regras da SEC »", "SEC rules »") : t("obter chave »", "get a key »"))),
      el("p", { class: "onb-what" }, tp(o.what)),
      el("div", { class: "onb-conn-in" }, input,
        el("button", { type: "button", class: "btn onb-btn", onclick: saveAndTest }, t("Salvar e testar", "Save and test"))),
      out);
  }

  // ---- step 3: the starter workspace -----------------------------------------------------------------------------
  function workspaceStep(goal: OnboardingGoal): HTMLElement[] {
    const card = (s: Starter, i: number) => {
      const label = s.label ?? VIEW_LABELS[s.workspace ?? s.id] ?? [s.id, s.id];
      return el("button", { type: "button", class: `onb-card${s.data === "demo" ? " demo" : ""}`, onclick: () => move(complete(st, s.id)) },
        el("b", {}, tp(label)), badge(s.data),
        i === 0 ? el("span", { class: "onb-rec" }, t("recomendado", "recommended")) : null,
        el("span", { class: "onb-blurb" }, tp(s.blurb)), el("span", { class: "onb-fns" }, s.fns.join(" · ")));
    };
    return [
      el("p", { class: "onb-lead" }, t("Escolha por onde começar. Cada workspace abre painéis ligados: um ticker digitado em um deles chega aos outros. Todos ficam no menu de workspaces.",
                                      "Pick where to start. Each workspace opens linked panels: a ticker typed in one of them reaches the others. They all stay in the workspace menu.")),
      el("div", { class: "onb-cards", role: "group", "aria-label": t("Workspace inicial", "Starter workspace") }, ...startersForGoal(goal).map(card)),
      el("p", { class: "onb-note" }, publicModeNote(lang())),
    ];
  }

  document.body.append(root);
  isOpen = true;
  emitOnboardingTrace(traceOf(st));
  render();
}
