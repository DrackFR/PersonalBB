// "Conectar IA" (SEN-3): the one place where the user connects the assistant — pick the provider (Anthropic or
// OpenAI), paste its API key, choose the model and agree to what is sent. Opened by the ✦ IA button of the top bar
// while no key is stored, by the "AI is not connected" cards (aiKeyCard) and from ASK → Ajustes.
//
// Worker contract (ai.py): GET /api/ai/status → { provider, providers: [{ id, label, active, connector, secret, key,
// consent: { given }, models: [{ id, label, price: [in, out, cached] }], model, fast_model, prices_checked,
// web_search }] }; POST /api/connectors/<id>/key { value, secret } and /test; POST /api/ai/settings { provider, model |
// openai_model, openai_fast_model }; POST /api/ai/consent { accept, provider }. The key goes from the field straight
// to the worker (Windows Credential Manager / the account vault): it is never kept in the page, logged or echoed —
// the status only says whether one is stored.
import "./aiconnect.css";
import "../needskey.css";
import { api, post } from "../api";
import { num, t } from "../format";
import { el, fill, toast } from "../ui";
import { openExternal } from "../update";
import { brandMark } from "./brand";

/** Dispatched on `window` after the dialog saved a provider (key stored, settings and consent written). */
export const AI_CONNECTED = "personalbb:ai-connected";

export interface AiConnectOptions {
  /** Called after the provider was connected (key stored and tested, settings saved). */
  onDone?: () => void;
  /** Provider to open on; default: the active one. */
  provider?: string;
}

interface Model { id: string; label: string; price: [number, number, number] }
interface Provider {
  id: string; label: string; active: boolean; connector: string; secret: string; key: boolean;
  consent: { given: boolean }; models: Model[]; model: string; fast_model: string; prices_checked?: string;
  web_search?: boolean;
}
interface Status { provider?: string; providers?: Provider[]; settings?: { budget_usd?: number }; spent_today?: number }

const INFO: Record<string, { maker: string; family: string; keys: string; hint: string; blurb: [string, string] }> = {
  anthropic: { maker: "Anthropic", family: "Claude", keys: "https://console.anthropic.com/settings/keys", hint: "sk-ant-…",
    blurb: ["Claude. Inclui busca na web (opcional) nas respostas.", "Claude. Includes optional web search in answers."] },
  openai: { maker: "OpenAI", family: "GPT", keys: "https://platform.openai.com/api-keys", hint: "sk-…",
    blurb: ["GPT. As mesmas funções de IA; sem busca na web e sem SEAR.", "GPT. The same AI features; no web search and no SEAR."] },
};

const KEY_ICON = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5.5" cy="10.5" r="2.5"/><path d="M7.4 8.6 13 3m-2 2 1.8 1.8M9.5 6.5l1.5 1.5"/></svg>';
const SPARK = '<svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M8 1.2 9.5 6l4.8 1.5L9.5 9 8 13.8 6.5 9 1.7 7.5 6.5 6z"/></svg>';

const usd = (v: number) => num(v, v < 1 ? 2 : 0);
const price = (m: Model) => `US$ ${usd(m.price[0])} / ${usd(m.price[1])}`;
const message = (e: unknown) => String((e as Error)?.message ?? e);
const icon = (cls: string, svg: string) => { const s = el("span", { class: cls }); s.innerHTML = svg; return s; };

let open: { root: HTMLElement; shut: () => void } | null = null;

/** Open the "Conectar IA" dialog (one at a time: a second call brings the open one forward). */
export function openAiConnect(opts: AiConnectOptions = {}): void {
  if (open) { open.root.querySelector<HTMLElement>("input, button")?.focus(); return; }
  const body = el("div", { class: "aic-body" }, el("div", { class: "aic-wait", role: "status" }, t("Carregando…", "Loading…")));
  const foot = el("div", { class: "aic-foot" });
  const close = el("button", { type: "button", class: "ibtn aic-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"),
    onclick: () => shut() }, "✕");
  const win = el("div", { class: "aic-win", role: "dialog", "aria-modal": "true", "aria-labelledby": "aic-title" },
    el("div", { class: "aic-head" }, el("span", { class: "aic-mark" }, brandMark(18)),
      el("span", { class: "aic-title", id: "aic-title" }, t("Conectar IA", "Connect AI")), close),
    body, foot);
  const overlay = el("div", { class: "aic-overlay" }, win);
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); shut(); }
  };
  const before = document.activeElement as HTMLElement | null;
  function shut() {
    document.removeEventListener("keydown", onKey, true);
    overlay.remove();
    open = null;
    before?.focus?.();
  }
  overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) shut(); });
  document.addEventListener("keydown", onKey, true);
  document.body.append(overlay);
  open = { root: win, shut };
  close.focus();

  void api<Status>("/api/ai/status").then((st) => {
    if (open?.root !== win) return;
    const list = st.providers ?? [];
    if (!list.length) {
      body.replaceChildren(el("div", { class: "note warn" }, t("Este worker ainda não oferece a escolha de provedor: atualize o PersonalBB.",
                                                                 "This worker does not offer the provider choice yet: update PersonalBB.")));
      return;
    }
    form(list, st, opts, body, foot, shut);
  }).catch((e) => {
    if (open?.root !== win) return;
    body.replaceChildren(el("div", { class: "note warn", role: "alert" }, t("Não foi possível ler o estado da IA: ", "Could not read the AI status: "), message(e)));
  });
}

function form(list: Provider[], st: Status, opts: AiConnectOptions, body: HTMLElement, foot: HTMLElement, shut: () => void): void {
  let cur = list.find((p) => p.id === opts.provider) ?? list.find((p) => p.active) ?? list[0];
  // What the user picked per provider, so switching back and forth keeps it.
  const picked = new Map<string, { model: string; fast: string }>(list.map((p) => [p.id, { model: p.model, fast: p.fast_model }]));
  const tabs = el("div", { class: "aic-providers", role: "radiogroup", "aria-label": t("Provedor de IA", "AI provider") });
  const pane = el("div", { class: "aic-pane" });
  const out = el("div", { class: "aic-out", role: "status" });
  const go = el("button", { type: "button", class: "btn primary lg aic-go" });
  const cancel = el("button", { type: "button", class: "btn lg", onclick: () => shut() }, t("Cancelar", "Cancel"));
  const budget = st.settings?.budget_usd;
  const spend = budget != null
    ? el("span", { class: "aic-spend" }, t(`Teto diário US$ ${num(budget, 2)} · hoje US$ ${num(st.spent_today ?? 0, 2)}`,
                                            `Daily ceiling US$ ${num(budget, 2)} · today US$ ${num(st.spent_today ?? 0, 2)}`))
    : null;
  let keyInput: HTMLInputElement | null = null;
  let agree: HTMLInputElement | null = null;
  let busy = false;

  const say = (text: string, cls = "muted") => { out.textContent = text; out.className = `aic-out ${cls}`; };
  const maker = (p: Provider) => INFO[p.id]?.maker ?? p.label;

  function paintTabs() {
    tabs.replaceChildren(...list.map((p) => {
      const on = p === cur;
      const state = p.key ? (p.active ? t("em uso", "in use") : t("chave salva", "key saved")) : t("sem chave", "no key");
      return el("button", { type: "button", role: "radio", "aria-checked": String(on), class: `aic-prov${on ? " on" : ""}`,
        onclick: () => { if (busy || p === cur) return; cur = p; paintTabs(); paintPane(); } },
        el("span", { class: "aic-prov-n" }, maker(p)),
        el("span", { class: "aic-prov-f" }, INFO[p.id]?.family ?? ""),
        el("span", { class: `aic-prov-s${p.key ? " ok" : ""}` }, el("i", { class: "aic-dot" }), state));
    }));
  }

  function paintPane() {
    const info = INFO[cur.id];
    const mine = picked.get(cur.id)!;
    say("");
    keyInput = el("input", { class: "field aic-key", type: "password", autocomplete: "off", spellcheck: "false", "aria-label": cur.secret,
      placeholder: cur.key ? t("chave salva — digite para trocar", "key saved — type to replace") : info?.hint ?? cur.secret,
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") void connect(); },
      oninput: () => paintGo() });
    const get = info ? el("button", { type: "button", class: "aic-link", onclick: () => void openExternal(info.keys) },
      t(`Criar chave na ${info.maker} ↗`, `Get a key at ${info.maker} ↗`)) : null;
    const models = el("div", { class: "aic-models", role: "radiogroup", "aria-label": t("Modelo", "Model") },
      ...cur.models.map((m) => {
        const on = m.id === mine.model;
        return el("button", { type: "button", role: "radio", "aria-checked": String(on), class: `aic-model${on ? " on" : ""}`,
          onclick: () => {
            if (busy || on) return;
            mine.model = m.id;
            for (const b of models.children) {
              const hit = (b as HTMLElement).dataset.id === m.id;
              b.classList.toggle("on", hit);
              b.setAttribute("aria-checked", String(hit));
            }
          }, "data-id": m.id },
          el("i", { class: "aic-radio" }), el("span", { class: "aic-model-n" }, m.label), el("span", { class: "aic-model-p" }, price(m)));
      }));
    const fast = cur.id === "openai"
      ? el("label", { class: "aic-fast" }, el("span", {}, t("Modelo rápido (tarefas curtas)", "Fast model (short tasks)")),
          el("select", { class: "field", onchange: (e: Event) => { mine.fast = (e.target as HTMLSelectElement).value; } },
            ...cur.models.map((m) => el("option", { value: m.id, selected: m.id === mine.fast }, `${m.label} · ${price(m)}`))))
      : null;
    agree = null;
    const consent = cur.consent.given
      ? el("div", { class: "aic-consent done" }, el("i", { class: "aic-dot" }),
          t(`Você já concordou em enviar dados à ${maker(cur)}.`, `You already agreed to send data to ${maker(cur)}.`))
      : el("label", { class: "aic-consent" },
          (agree = el("input", { type: "checkbox", onchange: () => paintGo() })),
          el("span", {}, t(`Concordo em enviar à ${maker(cur)}, com a minha chave, as minhas perguntas, o contexto dos painéis e os dados de mercado que o assistente consultar. A carteira e outros dados pessoais só vão se eu permitir em ASK → Ajustes. Chaves e dados da conta nunca são enviados.`,
                           `I agree to send ${maker(cur)}, with my key, my questions, the context of the panels and the market data the assistant reads. My portfolio and other personal data go only if I allow it in ASK → Settings. Keys and account data are never sent.`)));
    fill(pane,
      el("p", { class: "aic-blurb" }, info ? t(...info.blurb) : cur.label),
      el("div", { class: "aic-sec" }, el("span", { class: "aic-cap" }, t("Chave da API", "API key")), get),
      el("div", { class: "aic-keyrow" }, icon("aic-keyico", KEY_ICON), keyInput),
      el("p", { class: "aic-note" }, t("Fica só neste computador (Gerenciador de Credenciais do Windows ou o cofre da sua conta) e só é enviada ao próprio provedor.",
                                        "It stays on this computer (Windows Credential Manager or your account vault) and is sent only to the provider itself.")),
      el("div", { class: "aic-sec" }, el("span", { class: "aic-cap" }, t("Modelo", "Model")),
        el("span", { class: "aic-unit" }, t("US$ por milhão de tokens · entrada / saída", "US$ per million tokens · input / output"))),
      models, fast, consent, out);
    paintGo();
  }

  function paintGo() {
    const typed = !!keyInput?.value.trim();
    const hasKey = cur.key || typed;
    const agreed = cur.consent.given || !!agree?.checked;
    go.disabled = busy || !hasKey || !agreed;
    go.textContent = cur.active && cur.key && !typed ? t("Salvar", "Save") : t("Conectar e usar", "Connect and use");
    go.title = !hasKey ? t("Cole a chave da API", "Paste the API key") : !agreed ? t("Marque a caixa de concordância", "Tick the agreement box") : "";
  }

  async function connect() {
    if (go.disabled || !keyInput) return;
    const p = cur;
    const mine = picked.get(p.id)!;
    const field = keyInput;
    const typed = field.value.trim();
    busy = true;
    go.disabled = cancel.disabled = true;
    try {
      if (typed) {
        say(t("Salvando a chave…", "Saving the key…"));
        await post(`/api/connectors/${p.connector}/key`, { value: typed, secret: p.secret });
        field.value = "";
        p.key = true;
        say(t("Testando a chave…", "Testing the key…"));
        const r = await post(`/api/connectors/${p.connector}/test`, {});
        if (!r?.ok) throw new Error(String(r?.message ?? t("a chave não foi aceita", "the key was not accepted")));
      }
      say(t("Salvando…", "Saving…"));
      await post("/api/ai/settings", p.id === "openai"
        ? { provider: p.id, openai_model: mine.model, openai_fast_model: mine.fast }
        : { provider: p.id, model: mine.model });
      if (!p.consent.given && agree?.checked) {
        await post("/api/ai/consent", { accept: true, provider: p.id });
        p.consent = { given: true };
      }
      window.dispatchEvent(new CustomEvent(AI_CONNECTED, { detail: { provider: p.id } }));
      toast(t(`IA conectada: ${maker(p)}`, `AI connected: ${maker(p)}`));
      shut();
      opts.onDone?.();
    } catch (e) {
      busy = false;
      cancel.disabled = false;
      paintTabs();
      paintGo();
      say(message(e), "down");
    }
  }

  go.onclick = () => void connect();
  body.replaceChildren(
    el("p", { class: "aic-lead" }, t("Escolha quem responde no PersonalBB. Você usa a sua própria chave e paga o provedor pelo uso; o PersonalBB limita o gasto diário.",
                                      "Choose who answers in PersonalBB. You use your own key and pay the provider per use; PersonalBB caps the daily spend.")),
    tabs, pane);
  foot.replaceChildren(spend ?? el("span", {}), el("span", { class: "aic-fill" }), cancel, go);
  paintTabs();
  paintPane();
  (keyInput as HTMLInputElement | null)?.focus();
}

export interface AiKeyCardOpts {
  /** One line under the title: what connecting unlocks. */
  why?: string;
  /** Inline chip instead of a block (status lines, toolbars). */
  compact?: boolean;
  /** Extra class (placement in the caller's layout). */
  class?: string;
  /** Called after the provider was connected (e.g. re-render the caller). */
  onDone?: () => void;
}

/** The "AI is not connected" card: the look of needsKeyCard, but its button opens this dialog instead of SOURCES. */
export function aiKeyCard(opts: AiKeyCardOpts = {}): HTMLElement {
  const go = el("button", { type: "button", class: opts.compact ? "nk-go compact" : "btn sm nk-go",
    onclick: () => openAiConnect({ onDone: opts.onDone }) }, t("Conectar IA", "Connect AI"));
  return el("div", { class: `nk${opts.compact ? " compact" : ""}${opts.class ? ` ${opts.class}` : ""}`, role: "status" },
    icon("nk-ico", SPARK),
    el("div", { class: "nk-txt" },
      el("b", {}, t("A IA não está conectada", "AI is not connected")),
      opts.compact ? null : el("span", { class: "nk-why" },
        opts.why ?? t("Conecte a sua chave da Anthropic ou da OpenAI.", "Connect your Anthropic or OpenAI key."))),
    go);
}
