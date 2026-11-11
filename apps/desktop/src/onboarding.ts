// First-run assistant: shown once to a profile with no connector key (per /api/health "keys") that has not finished or
// dismissed it. Step 1 says what each key unlocks and saves + tests it through the same endpoints as SOURCES; step 2
// opens a starter workspace (a recipe or the main one). Reopened any time with openOnboarding() (HELP).
import { api, post } from "./api";
import { t } from "./format";
import { RECIPES, VIEW_LABELS } from "./panels";
import { load, save } from "./state";
import { el, toast } from "./ui";
import "./onboarding.css";

export interface OnboardingHost {
  openWorkspace(name: string): void;
  run(cmd: string): void;
}

const DONE_KEY = "pbb.onboarding"; // "done" | "dismissed": never shown again on its own

/** The keys worth offering on day one, in order, with what each one unlocks (connector ids from connectors.py). */
const OFFER: { id: string; what: [string, string]; fns: string }[] = [
  { id: "brapi", fns: "W · CHART · DIV · GD",
    what: ["Cotações, histórico, proventos e fundamentos da B3. Sem token o histórico gratuito é de ~3 meses.",
           "B3 quotes, price history, dividends and fundamentals. Without a token the free history is ~3 months."] },
  { id: "fred", fns: "MACRO US · SERIES FRED: · CURVE US",
    what: ["Macro dos EUA: juros, inflação, emprego e milhares de séries do Fed de St. Louis.",
           "US macro: rates, inflation, jobs and thousands of St. Louis Fed series."] },
  { id: "anthropic", fns: "ASK · NEWS ✦ · DOCS ✦",
    what: ["IA sobre os seus dados: perguntas com citação, resumos de documentos e notícias, SQL em linguagem natural (pago por uso, com teto diário).",
           "AI over your data: cited answers, filing and news summaries, natural-language SQL (pay per use, with a daily cap)."] },
  { id: "finnhub", fns: "ERN · CN · NEWS US",
    what: ["EUA: cotação ao vivo, perfil, múltiplos, consenso de analistas e notícias.", "US: live quote, profile, multiples, analyst consensus and news."] },
  { id: "tiingo", fns: "CHART · DIV (US)",
    what: ["EUA: preços diários ajustados e dividendos para gráficos e análises de ativos americanos.", "US: adjusted daily prices and dividends for charts and analytics of US securities."] },
  { id: "edgar", fns: "FIN · DOCS · ALRT (US)",
    what: ["SEC EDGAR: lista de tickers, 10-K/10-Q e 8-K. Não é chave: a SEC exige seu nome e e-mail no cabeçalho.",
           "SEC EDGAR: ticker list, 10-K/10-Q and 8-K. Not a key: the SEC requires your name and e-mail in the request header."] },
  { id: "coingecko", fns: "CRYPTO",
    what: ["Cripto: monitor por valor de mercado e perfil das moedas (opcional; sem chave o limite é baixo).",
           "Crypto: market-cap monitor and coin profiles (optional; without a key the rate limit is low)."] },
];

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
  let step = 0;
  const body = el("div", { class: "onb-body" });
  const stepNo = el("span", { class: "onb-step" });
  const back = el("button", { type: "button", class: "btn onb-btn", onclick: () => go(step - 1) }, t("Voltar", "Back"));
  const next = el("button", { type: "button", class: "btn primary onb-btn", onclick: () => go(step + 1) });
  const sheet = el("div", { class: "onb-sheet", role: "dialog", "aria-modal": "true", "aria-labelledby": "onb-title" },
    el("div", { class: "onb-head" },
      el("h2", { id: "onb-title" }, t("Primeiros passos", "Getting started")), stepNo,
      el("button", { type: "button", class: "ibtn onb-x", title: t("Agora não (Esc)", "Not now (Esc)"), "aria-label": t("Fechar o assistente", "Close the assistant"),
                     onclick: () => finish("dismissed") }, "×")),
    body,
    el("div", { class: "onb-foot" },
      el("button", { type: "button", class: "btn ghost onb-btn link", onclick: () => finish("dismissed") }, t("Agora não", "Not now")),
      el("span", { class: "onb-sp" }), back, next));
  const root = el("div", { class: "onb-overlay" }, sheet);

  function go(n: number) {
    if (n > 1) return finish("done", "Main");
    step = Math.max(0, n);
    stepNo.textContent = t(`${step + 1} de 2`, `${step + 1} of 2`);
    back.hidden = step === 0;
    next.textContent = step === 0 ? t("Próximo", "Next") : t("Abrir o principal", "Open Main");
    body.replaceChildren(...(step === 0 ? connectorsStep() : workspaceStep()));
    body.scrollTop = 0;
    (body.querySelector<HTMLElement>("input, .onb-card") ?? next).focus();
  }

  function finish(how: "done" | "dismissed", workspace?: string) {
    save(DONE_KEY, how);
    close();
    if (workspace) h.openWorkspace(workspace);
    else if (how === "dismissed") toast(t("Assistente fechado — reabra em HELP ou configure as chaves em SOURCES", "Assistant closed — reopen it from HELP or set keys in SOURCES"));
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
    if (e.key === "Escape") { e.preventDefault(); finish("dismissed"); return; }
    if (e.key !== "Tab") return;
    const all = [...sheet.querySelectorAll<HTMLElement>("button, input, a[href], [tabindex='0']")].filter((x) => !x.hidden && x.offsetParent);
    const i = all.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey ? i <= 0 : i === all.length - 1) {
      e.preventDefault();
      all[e.shiftKey ? all.length - 1 : 0]?.focus();
    }
  });

  function workspaceStep(): HTMLElement[] {
    const card = (key: string, label: [string, string], blurb: string, fns: string[]) =>
      el("button", { type: "button", class: "onb-card", onclick: () => finish("done", key) },
        el("b", {}, t(...label)), el("span", { class: "onb-blurb" }, blurb), el("span", { class: "onb-fns" }, fns.join(" · ")));
    return [
      el("p", { class: "onb-lead" }, t("Escolha por onde começar. Cada receita abre painéis ligados no mesmo grupo: um ticker digitado em um deles chega aos outros. Todas ficam no menu de workspaces.",
                                      "Pick where to start. Each recipe opens panels linked in one group: a ticker typed in one of them reaches the others. They all stay in the workspace menu.")),
      el("div", { class: "onb-cards" },
        card("Main", VIEW_LABELS.Main, t("Monitor W, gráfico, painel gráfico e notícias", "W monitor, chart, graphic dashboard and news"), ["W", "CHART", "GD", "NEWS"]),
        ...RECIPES.map((r) => card(r.key, r.label, t(...r.blurb), r.panels.map(([fn]) => fn)))),
    ];
  }

  function connectorsStep(): HTMLElement[] {
    const list = el("div", { class: "onb-conns", "aria-busy": "true" }, el("p", { class: "onb-muted" }, t("Carregando conectores…", "Loading connectors…")));
    api("/api/connectors").then((d: any) => {
      const byId = new Map<string, any>(d.connectors.map((c: any) => [c.id, c]));
      list.removeAttribute("aria-busy");
      list.replaceChildren(...OFFER.filter((o) => byId.has(o.id)).map((o) => connectorRow(byId.get(o.id), o)));
    }).catch((e) => list.replaceChildren(el("p", { class: "onb-err" }, String((e as Error).message ?? e))));
    return [
      el("p", { class: "onb-lead" }, t("O terminal já funciona com dados públicos (CVM, BCB, Tesouro e o COTAHIST da B3 importado à mão). Cada chave abaixo libera mais — todas são opcionais e ficam guardadas cifradas neste computador ou no cofre da sua conta. Dá para fazer isso depois em ",
                                      "The terminal already works on public data (CVM, BCB, Treasury and B3 COTAHIST imported by hand). Each key below unlocks more — all are optional and are stored encrypted on this computer or in your account vault. You can do this later in "),
        el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); close(); h.run("SOURCES"); } }, "SOURCES"), "."),
      list,
    ];
  }

  function connectorRow(c: any, o: (typeof OFFER)[number]): HTMLElement {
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
        el("a", { href: c.url, target: "_blank", rel: "noopener noreferrer" }, c.id === "edgar" ? t("regras da SEC »", "SEC rules »") : t("obter chave »", "get a key »"))),
      el("p", { class: "onb-what" }, t(...o.what)),
      el("div", { class: "onb-conn-in" }, input,
        el("button", { type: "button", class: "btn onb-btn", onclick: saveAndTest }, t("Salvar e testar", "Save and test"))),
      out);
  }

  document.body.append(root);
  isOpen = true;
  go(0);
}
