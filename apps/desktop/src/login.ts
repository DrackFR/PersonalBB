// Sign-in screens for installed copies (accounts v2, docs/auth-v2.md), shown before the terminal while the worker
// requires sign-in (PERSONALBB_REQUIRE_LOGIN, set by the installed app) and this computer has no usable session:
//   * Entrar: username + password — an account from before v2 types its personal key as the password;
//   * Criar conta, in 2 steps: (1) username, name, password + confirmation with a strength meter; (2) the activation
//     key PBB-XXXXX-XXXXX-XXXXX-XXXXX the administrator sent;
//   * licença vencida: renew with a new activation key (username and password kept from the attempt), then enter;
//   * troca obrigatória: a new password after signing in with a temporary one (must_change_password);
//   * first run of the whole system: create the administrator (shows its personal key once).
// The worker keeps the session (token in Windows Credential Manager); "Sair" signs out. A development checkout (worker
// without PERSONALBB_REQUIRE_LOGIN) never shows these screens. Look: shell/login.css (a centred card on the desk colour).
import "./shell/login.css";
import { post } from "./api";
import {
  activationKeyField, changePasswordForm, errorText, fieldRow, passwordField, refreshSession, refusalText, renewForm, setMsg,
  strengthMeter, vaultNotice, type AuthResult, type Session,
} from "./account";
import { t } from "./format";
import { saveSettings, settings } from "./state";
import { el, toast } from "./ui";

export { session, signOut, type Session } from "./account";

const VERSION = "0.1.0";
const USERNAME_RE = /^[A-Za-z0-9._-]{3,32}$/;

type Screen = "signin" | "signup1" | "signup2" | "expired" | "forced" | "bootstrap";

/** What the user typed, kept while switching screens (and across a language switch); gone with the page reload. */
const draft = { username: "", display: "", password: "", screen: "signin" as Screen };

/** Resolves when the app may start: signed in (no pending password change), sign-in not required, or the worker is
 *  unreachable (the app then shows its usual "worker offline" state). Otherwise shows the sign-in screen and never
 *  resolves: entering reloads the page. */
export async function licenseGate(): Promise<void> {
  let s: Session;
  try {
    s = await refreshSession();
  } catch {
    return;
  }
  if (!s.required || (s.signed_in && !s.must_change_password)) return;
  openScreen(s);
  await new Promise<never>(() => {});
}

function openScreen(s: Session) {
  draft.username = draft.username || s.username || s.username_hint || "";
  draft.screen = s.signed_in ? "forced" : s.server_has_users === false ? "bootstrap" : s.code === "license_expired" ? "expired" : "signin";
  showLogin(s);
}

/** No answer from the accounts server: the status may be the worker's cached failure, so ask the server now. */
const unreachable = (s: Session) => s.code === "offline" || s.server_has_users === null;

/** Why this computer is not signed in, from the status code (translated); empty when there is nothing to say. */
const statusText = (s: Session) => (s.code && s.code !== "license_expired") || (!s.code && s.error) ? refusalText(s) : "";

function keyBar(handlers: Record<string, () => void>) {
  // Colour-coded key strip, as on a terminal keyboard: red = cancel/connection, green = navigation/action.
  const keys: [string, string, string, string][] = [
    ["CANC", "down", "Esc", "CANC"], ["AJUDA", "go", "F1", "HELP"], ["MENU", "go", "", "MENU"], ["PG ▲", "go", "", "PG ▲"],
    ["PG ▼", "go", "", "PG ▼"], ["GO", "go", "Enter", "GO"], ["TAB", "neutral", "Tab", "TAB"], ["CONN", "down", "", "CONN"],
    ["PADR", "down", "", "DFLT"]];
  return el("div", { class: "lg-keys" }, ...keys.map(([pt, kind, hint, en]) =>
    el("button", { class: `lg-key ${kind}`, title: hint, tabindex: "-1", onclick: () => handlers[pt]?.() }, t(pt, en))));
}

/** Show what is wrong under the form and put the cursor where it can be fixed. */
const fail = (msg: HTMLElement, text: string, field: HTMLInputElement) => {
  setMsg(msg, text, "bad");
  field.focus();
};

const enterTerminal = (msg: HTMLElement) => {
  setMsg(msg, t("Conectado. Abrindo o terminal…", "Signed in. Opening the terminal…"), "ok");
  setTimeout(() => location.reload(), 400);
};

function showLogin(s: Session) {
  document.body.classList.add("login-open");
  document.body.querySelector(".lg-wrap")?.remove();
  const card = el("div", { class: "lg-card" });
  const side = el("div", { class: "lg-side" });
  const sideText = (pt: string, en: string) => side.replaceChildren(el("p", {}, t(pt, en)));
  const canSignUp = s.signup !== false;

  const go = (screen: Screen) => {
    draft.screen = screen;
    paint();
  };
  const form = () => card.querySelector("form");
  const inputs = () => [...card.querySelectorAll<HTMLInputElement>("input:not([readonly])")];
  const focusFirst = () => queueMicrotask(() => (inputs().find((i) => !i.value) ?? inputs()[0])?.focus());

  const tabs = (on: "signin" | "signup") => canSignUp ? el("div", { class: "lg-tabs", role: "tablist" },
    el("button", { type: "button", role: "tab", class: `lg-tab ${on === "signin" ? "on" : ""}`, "aria-selected": String(on === "signin"),
                   onclick: () => go("signin") }, t("Entrar", "Sign in")),
    el("button", { type: "button", role: "tab", class: `lg-tab ${on === "signup" ? "on" : ""}`, "aria-selected": String(on === "signup"),
                   onclick: () => go("signup1") }, t("Criar conta", "Create account"))) : null;
  const userInput = () => {
    const u = el("input", { class: "lg-in field", autocomplete: "username", spellcheck: "false", "aria-label": t("Nome de usuário", "Username"),
                            value: draft.username }) as HTMLInputElement;
    u.addEventListener("input", () => { draft.username = u.value.trim(); });
    return u;
  };
  const link = (text: string, run: () => void) =>
    el("a", { class: "lg-link", href: "#", onclick: (e: Event) => { e.preventDefault(); run(); } }, text);
  const retryLink = () => unreachable(s) ? link(`↻ ${t("Tentar de novo", "Retry")}`, retry) : null;
  async function retry() {
    const msg = card.querySelector<HTMLElement>(".lg-msg, .acct-msg");
    if (msg) setMsg(msg, t("Conectando ao servidor de contas…", "Connecting to the account server…"));
    try {
      const fresh = await refreshSession(true);
      if (fresh.signed_in && !fresh.must_change_password) return location.reload();
      openScreen(fresh);
    } catch (err) {
      if (msg) setMsg(msg, errorText(err), "bad");
    }
  }

  // ---------------------------------------------------------------- Entrar
  function signin() {
    const user = userInput();
    const pw = passwordField({ autocomplete: "current-password", cls: "lg-in", label: t("Senha", "Password") });
    const msg = el("div", { class: "lg-msg", role: "alert" }, statusText(s));
    const btn = el("button", { type: "submit", class: "lg-btn btn primary" }, t("Entrar", "Sign in")) as HTMLButtonElement;
    const submit = async (e: Event) => {
      e.preventDefault();
      if (!user.value.trim()) return fail(msg, t("Informe o nome de usuário.", "Enter your username."), user);
      if (!pw.input.value) return fail(msg, t("Informe a senha.", "Enter your password."), pw.input);
      btn.disabled = true;
      setMsg(msg, t("Verificando…", "Checking…"));
      try {
        const r = await post<AuthResult>("/api/license/login", { username: user.value.trim(), password: pw.input.value });
        if (r.ok && r.must_change_password) return go("forced");
        if (r.ok) return enterTerminal(msg);
        if (r.code === "license_expired") {
          draft.password = pw.input.value;
          return go("expired");
        }
        setMsg(msg, refusalText(r), "bad");
      } catch (err) {
        setMsg(msg, errorText(err), "bad");
      }
      btn.disabled = false;
    };
    card.replaceChildren(tabs("signin") ?? "",
      el("form", { class: "lg-form", onsubmit: submit },
        fieldRow(t("Nome de usuário", "Username"), user, undefined, "lg-label"),
        fieldRow(t("Senha", "Password"), pw.root, t("Conta antiga? Digite sua chave pessoal no campo senha.", "Older account? Type your personal key as the password."), "lg-label"),
        btn, msg),
      retryLink() ?? "",
      link(t("Esqueceu a senha?", "Forgot your password?"), forgot),
      el("div", { class: "lg-links" },
        link(`☎ ${t("Contato e dispositivo", "Contact & device")}`, contact),
        canSignUp ? link(`👤 ${t("Tenho uma chave de ativação: criar conta", "I have an activation key: create an account")}`, () => go("signup1")) : null));
    help();
  }

  // ---------------------------------------------------------------- Criar conta, passo 1
  function signup1() {
    const user = userInput();
    const display = el("input", { class: "lg-in field", autocomplete: "name", value: draft.display, "aria-label": t("Nome para exibição", "Display name") }) as HTMLInputElement;
    const pw1 = passwordField({ autocomplete: "new-password", cls: "lg-in", value: draft.password, label: t("Senha", "Password") });
    const pw2 = passwordField({ autocomplete: "new-password", cls: "lg-in", value: draft.password, label: t("Confirme a senha", "Confirm the password") });
    const meter = strengthMeter();
    const msg = el("div", { class: "lg-msg", role: "alert" });
    const repaint = () => meter.update(pw1.input.value, user.value.trim());
    pw1.input.addEventListener("input", repaint);
    user.addEventListener("input", repaint);
    repaint();
    const submit = (e: Event) => {
      e.preventDefault();
      const name = user.value.trim();
      if (!USERNAME_RE.test(name)) return fail(msg, refusalText({ code: "invalid_username" }), user);
      if (!meter.update(pw1.input.value, name).ok) return fail(msg, refusalText({ code: "weak_password" }), pw1.input);
      if (pw1.input.value !== pw2.input.value) return fail(msg, t("A confirmação não confere com a senha.", "The confirmation does not match."), pw2.input);
      Object.assign(draft, { username: name, display: display.value.trim(), password: pw1.input.value });
      go("signup2");
    };
    card.replaceChildren(tabs("signup") ?? "",
      el("div", { class: "lg-step" }, t("Passo 1 de 2 · seus dados", "Step 1 of 2 · your details")),
      el("form", { class: "lg-form", onsubmit: submit },
        fieldRow(t("Nome de usuário", "Username"), user, t("3 a 32 caracteres: letras, números, ponto, _ ou -", "3 to 32 characters: letters, digits, dot, _ or -"), "lg-label"),
        fieldRow(t("Nome para exibição", "Display name"), display, t("opcional", "optional"), "lg-label"),
        fieldRow(t("Senha", "Password"), pw1.root, undefined, "lg-label"),
        meter.root,
        fieldRow(t("Confirme a senha", "Confirm the password"), pw2.root, undefined, "lg-label"),
        el("button", { type: "submit", class: "lg-btn btn primary" }, t("Continuar", "Continue")), msg));
    sideText("Escolha um nome de usuário e uma senha só sua: ela vale em todos os seus computadores e também protege as chaves de API que você salvar na conta (o administrador não consegue lê-las). Uma frase longa é mais forte e mais fácil de lembrar do que uma senha curta cheia de símbolos.",
             "Choose a username and a password of your own: it works on all your computers and also protects the API keys you save in the account (not even the administrator can read them). A long phrase is stronger and easier to remember than a short password full of symbols.");
  }

  // ---------------------------------------------------------------- Criar conta, passo 2
  function signup2() {
    const key = activationKeyField("lg-in");
    const msg = el("div", { class: "lg-msg", role: "alert" });
    const btn = el("button", { type: "submit", class: "lg-btn btn primary" }, t("Criar conta", "Create account")) as HTMLButtonElement;
    const submit = async (e: Event) => {
      e.preventDefault();
      if (!key.complete()) return fail(msg, t("A chave tem 20 caracteres: PBB-XXXXX-XXXXX-XXXXX-XXXXX.", "The key has 20 characters: PBB-XXXXX-XXXXX-XXXXX-XXXXX."), key.input);
      btn.disabled = true;
      setMsg(msg, t("Criando a conta…", "Creating the account…"));
      try {
        const r = await post<AuthResult>("/api/license/signup", { username: draft.username, password: draft.password,
                                                                  display_name: draft.display || undefined, activation_key: key.value() });
        if (r.ok) return enterTerminal(msg);
        if (r.code === "username_taken" || r.code === "invalid_username" || r.code === "weak_password") {
          go("signup1");
          return setMsg(card.querySelector(".lg-msg")!, refusalText(r), "bad");
        }
        setMsg(msg, refusalText(r), "bad");
      } catch (err) {
        setMsg(msg, errorText(err), "bad");
      }
      btn.disabled = false;
    };
    card.replaceChildren(tabs("signup") ?? "",
      el("div", { class: "lg-step" }, t("Passo 2 de 2 · chave de ativação", "Step 2 of 2 · activation key")),
      el("form", { class: "lg-form", onsubmit: submit },
        el("p", { class: "lg-p" }, t(`Conta “${draft.username}”. Informe a chave de ativação que o administrador lhe enviou; ela define por quantos dias a licença vale e só pode ser usada uma vez.`,
                                     `Account “${draft.username}”. Enter the activation key the administrator sent you; it sets how many days the license lasts and works only once.`)),
        fieldRow(t("Chave de ativação", "Activation key"), key.root, undefined, "lg-label"),
        el("div", { class: "lg-actions" },
          el("button", { type: "button", class: "lg-btn btn lg-btn-2", onclick: () => go("signup1") }, `← ${t("Voltar", "Back")}`), btn),
        msg));
    sideText("Não tem uma chave? Peça ao administrador (função USERS → Chaves de ativação). A chave fica vinculada à sua conta; para renovar a licença depois, você usará uma chave nova.",
             "No key? Ask the administrator (USERS function → Activation keys). The key is tied to your account; to renew the license later you will use a new key.");
  }

  // ---------------------------------------------------------------- licença vencida
  function expired() {
    card.replaceChildren(
      el("div", { class: "lg-h2" }, t("Licença vencida", "License expired")),
      renewForm({
        username: draft.username, password: draft.password, lockUser: !!draft.username, cls: "lg-in",
        submit: t("Renovar e entrar", "Renew and sign in"),
        intro: t("A licença desta conta venceu. Informe uma nova chave de ativação: os dias contam a partir de hoje e você entra em seguida.",
                 "This account's license has expired. Enter a new activation key: its days count from today and you sign in right after."),
        onDone: (r) => {
          if (r.ok && r.signed_in && r.must_change_password) return go("forced");
          if (r.ok && r.signed_in) {
            toast(t(`Licença renovada: +${r.added_days ?? "?"} dias`, `License renewed: +${r.added_days ?? "?"} days`));
            return enterTerminal(card.querySelector(".acct-msg")!);
          }
          setMsg(card.querySelector(".acct-msg")!, refusalText(r), "bad");
        },
      }),
      retryLink() ?? "",
      link(`← ${t("Entrar com outra conta", "Sign in with another account")}`, () => { draft.password = ""; go("signin"); }));
    sideText("Peça uma chave de renovação ao administrador (USERS → Chaves de ativação). Suas chaves de API, workspaces e preferências continuam onde estavam.",
             "Ask the administrator for a renewal key (USERS → Activation keys). Your API keys, workspaces and preferences stay where they were.");
  }

  // ---------------------------------------------------------------- troca obrigatória de senha
  function forced() {
    card.replaceChildren(
      el("div", { class: "lg-h2" }, t("Troque sua senha", "Change your password")),
      changePasswordForm({
        forced: true, cls: "lg-in",
        onDone: (r) => {
          const notice = vaultNotice(r.vault);
          if (!notice) return enterTerminal(card.querySelector(".acct-msg")!);
          card.replaceChildren(el("div", { class: "lg-h2" }, t("Senha alterada", "Password changed")),
            el("p", { class: "lg-warn" }, notice),
            el("button", { type: "button", class: "lg-btn btn primary", onclick: () => location.reload() }, t("Abrir o terminal", "Open the terminal")));
        },
      }),
      link(`← ${t("Sair desta conta", "Sign out of this account")}`, async () => {
        await post("/api/license/logout", {}).catch(() => null);
        location.reload();
      }));
    sideText("A senha que você digitou foi gerada pelo administrador e só serve para entrar uma vez. A nova senha é só sua; o administrador não a vê.",
             "The password you typed was generated by the administrator and only lets you in once. The new password is yours alone; the administrator never sees it.");
  }

  // ---------------------------------------------------------------- primeiro acesso ao sistema
  function bootstrap() {
    const name = userInput();
    const display = el("input", { class: "lg-in field", placeholder: t("opcional", "optional"), "aria-label": t("Nome para exibição", "Display name") }) as HTMLInputElement;
    const msg = el("div", { class: "lg-msg", role: "alert" });
    const submit = async (e: Event) => {
      e.preventDefault();
      if (!USERNAME_RE.test(name.value.trim())) return fail(msg, refusalText({ code: "invalid_username" }), name);
      try {
        const r = await post<AuthResult>("/api/license/bootstrap", { username: name.value.trim(), display_name: display.value.trim() || undefined });
        if (!r.ok || !r.new_key) return setMsg(msg, refusalText(r), "bad");
        const key = r.new_key;
        card.replaceChildren(
          el("div", { class: "lg-h2" }, t("Administrador criado", "Administrator created")),
          el("p", { class: "lg-p" }, t("Este computador já está conectado. Sua chave pessoal (mostrada só agora) — use-a como senha para entrar em outros computadores, ou troque-a por uma senha no menu do usuário → Alterar senha:",
                                       "This computer is signed in. Your personal key (shown only now) — use it as the password on other computers, or replace it with a password in the user menu → Change password:")),
          el("div", { class: "lg-newkey" }, key),
          el("button", { type: "button", class: "lg-btn btn lg-btn-2", onclick: () => navigator.clipboard?.writeText(key).then(() => toast(t("Chave copiada", "Key copied"))) }, t("Copiar", "Copy")),
          el("p", { class: "lg-warn" }, t("Guarde-a num gerenciador de senhas: ela não será mostrada de novo.", "Keep it in a password manager: it will not be shown again.")),
          el("button", { type: "button", class: "lg-btn btn primary", onclick: () => location.reload() }, t("Abrir o terminal", "Open the terminal")));
      } catch (err) {
        setMsg(msg, errorText(err), "bad");
      }
    };
    card.replaceChildren(
      el("div", { class: "lg-h2" }, t("Primeiro acesso: criar o administrador", "First use: create the administrator")),
      el("form", { class: "lg-form", onsubmit: submit },
        fieldRow(t("Nome de usuário", "Username"), name, t("3 a 32 caracteres: letras, números, ponto, _ ou -", "3 to 32 characters: letters, digits, dot, _ or -"), "lg-label"),
        fieldRow(t("Nome para exibição", "Display name"), display, undefined, "lg-label"),
        el("button", { type: "submit", class: "lg-btn btn primary" }, t("Criar administrador", "Create administrator")), msg));
    sideText("Nenhuma conta existe ainda no servidor. A primeira conta é a do administrador, que depois gera as chaves de ativação para os outros usuários em USERS. Isto só funciona enquanto não existe nenhum usuário.",
             "No account exists on the server yet. The first account is the administrator's, who then generates activation keys for the other users in USERS. This only works while no user exists.");
  }

  const help = () => sideText(
    "Entre com seu nome de usuário e sua senha. Você só precisa fazer isso uma vez neste computador; para sair, use o menu do usuário (canto superior direito) → Sair. Contas criadas antes das senhas continuam entrando com a chave pessoal no campo senha.",
    "Sign in with your username and password. You only do this once on this computer; to sign out, use the user menu (top right) → Sign out. Accounts created before passwords keep signing in with their personal key in the password field.");
  const forgot = () => sideText(
    "Peça ao administrador uma senha temporária (USERS → Senha temporária). Ao entrar com ela, você escolhe uma senha nova. As chaves de API salvas na conta precisarão ser cadastradas de novo, porque eram cifradas com a senha antiga.",
    "Ask the administrator for a temporary password (USERS → Temporary password). When you sign in with it you choose a new password. The API keys saved in the account will need to be saved again, as they were encrypted with the old password.");
  const contact = () => sideText(
    `Servidor de contas: ${s.server ?? "—"}. Este computador: ${s.device_label} (dispositivo ${s.device}). Cada conta pode usar um número limitado de computadores; o administrador libera computadores em USERS.`,
    `Account server: ${s.server ?? "—"}. This computer: ${s.device_label} (device ${s.device}). Each account may use a limited number of computers; the administrator frees computers in USERS.`);

  const SCREENS: Record<Screen, () => void> = { signin, signup1, signup2, expired, forced, bootstrap };
  function paint() {
    SCREENS[draft.screen]();
    if (draft.screen === "expired" && s.code === "license_expired" && unreachable(s))
      setMsg(card.querySelector(".acct-msg")!, t("Sem conexão com o servidor de contas: conecte-se à internet para renovar a licença.",
                                                 "No connection to the account server: connect to the internet to renew the license."), "bad");
    focusFirst();
  }

  const langs: [string, "pt" | "en"][] = [["Português", "pt"], ["English", "en"]];
  const relang = (code: "pt" | "en") => { settings.lang = code; saveSettings(); showLogin(s); };
  const wrap = el("div", { class: "lg-wrap", role: "dialog", "aria-label": "PersonalBB login" },
    el("div", { class: "lg-title" }, `PERSONALBB: ${t("Entrar", "Login")}`),
    keyBar({ CANC: () => { inputs().forEach((i) => { i.value = ""; }); focusFirst(); }, AJUDA: help, MENU: help,
             GO: () => form()?.requestSubmit(), CONN: contact, PADR: () => relang("pt"),
             TAB: () => { const list = inputs(); list[(list.indexOf(document.activeElement as HTMLInputElement) + 1) % list.length]?.focus(); } }),
    el("div", { class: "lg-body" },
      el("div", { class: "lg-left" }, el("div", { class: "lg-brand" }, "PersonalBB"), card),
      el("div", { class: "lg-right" },
        el("div", { class: "lg-h" }, t("Idioma das funções e da análise:", "Language for analytics functions:")),
        el("div", { class: "lg-langs" }, ...langs.map(([label, code]) =>
          el("button", { class: `lg-lang ${settings.lang === code ? "on" : ""}`, onclick: () => relang(code) }, settings.lang === code ? `✔ ${label}` : label))),
        el("div", { class: "lg-h", style: { marginTop: "28px" } },
          t("Você fica conectado neste computador até escolher Sair.", "You stay signed in on this computer until you choose Sign out.")),
        side)),
    el("div", { class: "lg-foot" },
      el("div", { class: "lg-ids" }, `${t("Dispositivo", "Device")} ${s.device} | ${t("Versão", "Version")} ${VERSION} | ${s.device_label}`),
      el("div", { class: "lg-legal" }, t(
        "PersonalBB é um terminal pessoal de pesquisa. Os dados vêm de fontes públicas e das chaves de API cadastradas por cada usuário; nada aqui é recomendação de investimento.",
        "PersonalBB is a personal research terminal. Data comes from public sources and from the API keys each user saves; nothing here is investment advice."))));
  document.body.append(wrap);
  paint();
}
