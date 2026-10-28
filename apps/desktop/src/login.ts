// Sign-in screen for installed copies: username + personal key (XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX), asked once per
// computer. The worker keeps the session (token in Windows Credential Manager); "Sair" signs out. A development
// checkout (worker without PERSONALBB_REQUIRE_LOGIN) never shows this screen.
import { api, post } from "./api";
import { t } from "./format";
import { saveSettings, settings } from "./state";
import { el, toast } from "./ui";

export interface Session {
  required: boolean; signed_in: boolean; username?: string; display_name?: string; role?: string;
  error?: string | null; device: string; device_label: string; server?: string; server_has_users?: boolean | null;
}

export let session: Session | null = null;
const VERSION = "0.1.0";
const KEY_RE = /^[0-9A-HJKMNP-TV-Z]{4}(-[0-9A-HJKMNP-TV-Z]{4}){3}-[0-9A-HJKMNP-TV-Z]{11}$/;

/** Upper-case, keep only key characters and insert the dashes: XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX. */
export function formatKey(raw: string): string {
  const s = raw.toUpperCase().replace(/[^0-9A-Z]/g, "").replace(/[ILOU]/g, (c) => ({ I: "1", L: "1", O: "0", U: "V" })[c]!).slice(0, 27);
  return [s.slice(0, 4), s.slice(4, 8), s.slice(8, 12), s.slice(12, 16), s.slice(16)].filter(Boolean).join("-");
}

/** Resolves when the app may start: signed in, sign-in not required, or the worker is unreachable (the app then
 *  shows its usual "worker offline" state). Otherwise shows the sign-in screen and never resolves: a successful
 *  sign-in reloads the page. */
export async function licenseGate(): Promise<void> {
  try {
    session = await api<Session>("/api/license/status");
  } catch {
    return;
  }
  if (!session.required || session.signed_in) return;
  showLogin(session);
  await new Promise<never>(() => {});
}

export async function signOut() {
  if (!confirm(t("Sair desta conta neste computador? Você precisará da chave para entrar de novo.",
                 "Sign out of this account on this computer? You will need your key to sign in again."))) return;
  try {
    await post("/api/license/logout", {});
  } finally {
    location.reload();
  }
}

function keyBar(handlers: Record<string, () => void>) {
  // Colour-coded key strip, as on a terminal keyboard: red = cancel/connection, green = navigation/action.
  const keys: [string, string, string, string][] = [
    ["CANC", "down", "Esc", "CANC"], ["AJUDA", "go", "F1", "HELP"], ["MENU", "go", "", "MENU"], ["PG ▲", "go", "", "PG ▲"],
    ["PG ▼", "go", "", "PG ▼"], ["GO", "go", "Enter", "GO"], ["TAB", "neutral", "Tab", "TAB"], ["CONN", "down", "", "CONN"],
    ["PADR", "down", "", "DFLT"]];
  return el("div", { class: "lg-keys" }, ...keys.map(([pt, kind, hint, en]) =>
    el("button", { class: `lg-key ${kind}`, title: hint, tabindex: "-1", onclick: () => handlers[pt]?.() }, t(pt, en))));
}

function showLogin(s: Session) {
  document.body.classList.add("login-open");
  const user = el("input", { class: "lg-in", autocomplete: "username", spellcheck: "false", "aria-label": "usuario" }) as HTMLInputElement;
  const key = el("input", { class: "lg-in", autocomplete: "off", spellcheck: "false", type: "password", "aria-label": "chave",
                            placeholder: "XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX" }) as HTMLInputElement;
  const msg = el("div", { class: "lg-msg" }, s.error ?? "");
  const btn = el("button", { class: "lg-btn" }, t("Entrar", "Login")) as HTMLButtonElement;
  const show = el("label", { class: "lg-show" }, el("input", { type: "checkbox", onchange: (e: Event) => { key.type = (e.target as HTMLInputElement).checked ? "text" : "password"; } }),
    t(" mostrar", " show"));
  key.addEventListener("input", () => {
    const pos = key.selectionStart === key.value.length;
    key.value = formatKey(key.value);
    if (pos) key.setSelectionRange(key.value.length, key.value.length);
  });
  const submit = async () => {
    msg.className = "lg-msg";
    if (!user.value.trim()) { msg.textContent = t("Informe o nome de usuário.", "Enter your login name."); user.focus(); return; }
    if (!KEY_RE.test(key.value)) { msg.textContent = t("A chave tem o formato XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX.", "The key looks like XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX."); key.focus(); return; }
    btn.disabled = true;
    msg.textContent = t("Verificando…", "Checking…");
    try {
      await post("/api/license/activate", { username: user.value.trim(), key: key.value });
      msg.className = "lg-msg ok";
      msg.textContent = t("Conectado. Abrindo o terminal…", "Signed in. Opening the terminal…");
      setTimeout(() => location.reload(), 400);
    } catch (e) {
      msg.className = "lg-msg bad";
      msg.textContent = String((e as Error).message);
      btn.disabled = false;
    }
  };
  btn.onclick = submit;
  for (const inp of [user, key]) inp.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });

  const side = el("div", { class: "lg-side" });
  const sideText = (pt: string, en: string) => side.replaceChildren(el("p", {}, t(pt, en)));
  const langs: [string, "pt" | "en", boolean][] = [["Português", "pt", true], ["English", "en", true]];
  const langBox = el("div", { class: "lg-langs" }, ...langs.map(([label, code]) =>
    el("button", { class: `lg-lang ${settings.lang === code ? "on" : ""}`,
                   onclick: () => { settings.lang = code; saveSettings(); document.body.querySelector(".lg-wrap")?.remove(); showLogin(s); } },
      settings.lang === code ? `✔ ${label}` : label)));

  const firstRun = s.server_has_users === false;
  const help = () => sideText(
    "Entre com o nome de usuário e a chave pessoal que o administrador lhe passou. Você só precisa fazer isso uma vez neste computador; para sair, use o menu do usuário (canto superior direito) → Sair. Suas chaves de API (brapi, Anthropic…) ficam neste computador e cada usuário cadastra as suas em SOURCES.",
    "Sign in with the login name and personal key the administrator gave you. You only do this once on this computer; to sign out, use the user menu (top right) → Sign out. Your API keys (brapi, Anthropic…) stay on this computer and each user saves their own in SOURCES.");
  const forgot = () => sideText(
    "Peça ao administrador uma nova chave (função USERS → Nova chave). A chave antiga deixa de funcionar em todos os computadores.",
    "Ask the administrator for a new key (USERS function → New key). The old key stops working on every computer.");
  const newUser = () => firstRun ? bootstrap() : sideText(
    "Novos usuários são criados pelo administrador na função USERS, que gera a chave pessoal. Peça seu usuário e sua chave a ele.",
    "New users are created by the administrator in the USERS function, which generates the personal key. Ask them for your login name and key.");
  const contact = () => sideText(
    `Servidor de contas: ${s.server ?? "—"}. Este computador: ${s.device_label} (dispositivo ${s.device}). Cada usuário pode usar um número limitado de computadores; o administrador libera dispositivos em USERS.`,
    `Account server: ${s.server ?? "—"}. This computer: ${s.device_label} (device ${s.device}). Each user may use a limited number of computers; the administrator frees devices in USERS.`);

  function bootstrap() {
    const name = el("input", { class: "lg-in", placeholder: t("ex.: eduardo", "e.g. eduardo") }) as HTMLInputElement;
    const display = el("input", { class: "lg-in", placeholder: t("nome para exibição (opcional)", "display name (optional)") }) as HTMLInputElement;
    const out = el("div");
    const go = async () => {
      try {
        const r = await post("/api/license/bootstrap", { username: name.value.trim(), display_name: display.value.trim() || undefined });
        out.replaceChildren(
          el("p", {}, t("Administrador criado e este computador já está conectado. Sua chave pessoal (mostrada só agora):",
                        "Administrator created and this computer is signed in. Your personal key (shown only now):")),
          el("div", { class: "lg-newkey" }, r.new_key),
          el("button", { class: "lg-btn", onclick: () => navigator.clipboard?.writeText(r.new_key).then(() => toast(t("Chave copiada", "Key copied"))) }, t("Copiar", "Copy")),
          el("p", { class: "lg-warn" }, t("Guarde-a num gerenciador de senhas: ela não será mostrada de novo e é necessária em outros computadores.",
                                          "Keep it in a password manager: it will not be shown again and you need it on other computers.")),
          el("button", { class: "lg-btn", onclick: () => location.reload() }, t("Abrir o terminal", "Open the terminal")));
      } catch (e) {
        out.replaceChildren(el("div", { class: "lg-msg bad" }, String((e as Error).message)));
      }
    };
    side.replaceChildren(el("p", {}, t("Primeiro acesso ao sistema: crie o administrador. Só funciona enquanto não existe nenhum usuário.",
                                       "First use of the system: create the administrator. Only works while no user exists.")),
      el("div", { class: "lg-label" }, t("Nome de usuário (3–32: letras, números . _ -)", "Login name (3–32: letters, digits . _ -)")), name,
      el("div", { class: "lg-label" }, t("Nome para exibição", "Display name")), display,
      el("button", { class: "lg-btn", onclick: go }, t("Criar administrador", "Create administrator")), out);
    name.focus();
  }

  const wrap = el("div", { class: "lg-wrap", role: "dialog", "aria-label": "PersonalBB login" },
    el("div", { class: "lg-title" }, `PERSONALBB: ${t("Entrar", "Login")}`),
    keyBar({ CANC: () => { user.value = ""; key.value = ""; msg.textContent = ""; user.focus(); }, AJUDA: help, MENU: help,
             GO: submit, TAB: () => (document.activeElement === user ? key : user).focus(), CONN: contact,
             PADR: () => { settings.lang = "pt"; saveSettings(); wrap.remove(); showLogin(s); } }),
    el("div", { class: "lg-body" },
      el("div", { class: "lg-left" },
        el("div", { class: "lg-brand" }, "PersonalBB"),
        el("div", { class: "lg-box" },
          el("div", { class: "lg-label" }, t("Nome de usuário", "Login Name")), user,
          el("div", { class: "lg-label" }, t("Chave pessoal", "Personal Key")), key, show),
        btn, msg,
        el("a", { class: "lg-link", href: "#", onclick: (e: Event) => { e.preventDefault(); forgot(); } }, t("Esqueceu o usuário ou a chave?", "Forgot Login Name or Key?")),
        el("div", { class: "lg-box lg-links" },
          el("a", { class: "lg-link", href: "#", onclick: (e: Event) => { e.preventDefault(); contact(); } }, "☎ ", t("Contato e dispositivo", "Contact & device")),
          el("a", { class: "lg-link", href: "#", onclick: (e: Event) => { e.preventDefault(); newUser(); } }, "👤 ",
            firstRun ? t("Primeiro acesso: criar administrador", "First use: create administrator") : t("Criar novo usuário", "Create a New Login")))),
      el("div", { class: "lg-right" },
        el("div", { class: "lg-h" }, t("Idioma das funções e da análise:", "Language for analytics functions:")), langBox,
        el("div", { class: "lg-h", style: { marginTop: "28px" } },
          t("Você fica conectado neste computador até escolher Sair.", "You stay signed in on this computer until you choose Sign out.")),
        side)),
    el("div", { class: "lg-foot" },
      el("div", { class: "lg-ids" }, `${t("Dispositivo", "Device")} ${s.device} | ${t("Versão", "Version")} ${VERSION} | ${s.device_label}`),
      el("div", { class: "lg-legal" }, t(
        "PersonalBB é um terminal pessoal de pesquisa. Os dados vêm de fontes públicas e das chaves de API cadastradas por cada usuário neste computador; nada aqui é recomendação de investimento.",
        "PersonalBB is a personal research terminal. Data comes from public sources and from the API keys each user saves on this computer; nothing here is investment advice."))));
  document.body.append(wrap);
  if (firstRun) bootstrap();
  else help();
  (firstRun ? null : user)?.focus();
}
