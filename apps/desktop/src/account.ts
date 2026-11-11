// The signed-in user's account (accounts v2, docs/auth-v2.md). The worker keeps the session (license.py); this module
// holds its last status and everything the terminal shows about it once signed in: the account part of the user menu
// (license line, Alterar senha, Renovar licença, Sair), the banner when 15 days or less are left, and the
// change-password / renew-license dialogs. It also provides the form parts login.ts builds the sign-in screens from:
// password field (show/hide, Caps Lock warning), strength meter, activation-key field and the text for each refusal
// code the server returns.
import "./account.css";
import { api, post } from "./api";
import { t } from "./format";
import type { MenuItem } from "./menus";
import { settings } from "./state";
import { el, toast } from "./ui";

/** GET /api/license/status (license.py _view). */
export interface Session {
  required: boolean; signed_in: boolean; username?: string | null; display_name?: string | null; role?: string | null;
  pw_kind?: "key" | "password" | null; must_change_password?: boolean;
  license_expires_at?: string | null; days_left?: number | null; license_warning?: boolean; license_expired?: boolean;
  error?: string | null; code?: string | null; username_hint?: string | null; offline?: boolean; offline_until?: number | null;
  device: string; device_label: string; server?: string | null; server_has_users?: boolean | null; signup?: boolean | null;
}

/** What the vault did during a password change (vault.rekey). */
export interface VaultReport { items: number; unreadable: boolean; lost: string[]; settings?: number; settings_lost?: string[] }

/** Answer of the sign-in flows: {ok: false, error, code} on a refusal, else the new status (plus extras). */
export type AuthResult = Partial<Session> & {
  ok: boolean; error?: string | null; code?: string | null; new_key?: string; added_days?: number | null; vault?: VaultReport;
};

/** Fired on window whenever the session status is re-read (sign-in state, license, password). */
export const SESSION_EVENT = "pbb:session";
export let session: Session | null = null;

/** Re-read the session status; `force` makes the worker ask the accounts server now instead of answering from its
 *  memory (after a failed check it waits a minute before asking again). */
export async function refreshSession(force = false): Promise<Session> {
  session = await api<Session>(`/api/license/status${force ? "?refresh=1" : ""}`);
  dispatchEvent(new CustomEvent(SESSION_EVENT));
  return session;
}

export async function signOut() {
  if (!confirm(t("Sair desta conta neste computador? Você precisará da senha para entrar de novo.",
                 "Sign out of this account on this computer? You will need your password to sign in again."))) return;
  try {
    await post("/api/license/logout", {});
  } finally {
    location.reload();
  }
}

// ------------------------------------------------------------------ refusal codes (license.py / the pbb_* SQL)

const REFUSAL: Record<string, [string, string]> = {
  bad_credentials: ["Usuário ou senha inválidos.", "Wrong username or password."],
  locked: ["Muitas tentativas seguidas. Aguarde 15 minutos e tente de novo.", "Too many attempts. Wait 15 minutes and try again."],
  disabled: ["Esta conta está desativada. Fale com o administrador.", "This account is disabled. Contact the administrator."],
  device_limit: ["Esta conta já está em uso no número máximo de computadores. Peça ao administrador para liberar um (USERS).",
                 "This account is already used on its maximum number of computers. Ask the administrator to free one (USERS)."],
  license_expired: ["Sua licença venceu. Informe uma nova chave de ativação para renovar.", "Your license has expired. Enter a new activation key to renew it."],
  invalid_key: ["Chave de ativação inválida (ou de outra finalidade: criar conta × renovar).", "Invalid activation key (or meant for something else: sign-up × renewal)."],
  key_used: ["Esta chave de ativação já foi usada.", "This activation key has already been used."],
  key_revoked: ["Esta chave de ativação foi revogada pelo administrador.", "This activation key was revoked by the administrator."],
  key_expired: ["O prazo para usar esta chave terminou. Peça outra ao administrador.", "This key can no longer be redeemed. Ask the administrator for another."],
  username_taken: ["Este nome de usuário já existe. Escolha outro.", "This username is taken. Choose another."],
  weak_password: ["A senha não atende às regras: de 10 a 72 caracteres, diferente do usuário e não um único caractere repetido.",
                  "The password breaks the rules: 10 to 72 characters, not your username, not one repeated character."],
  invalid_username: ["Usuário: de 3 a 32 caracteres — letras, números, ponto, _ ou -.", "Username: 3 to 32 characters — letters, digits, dot, _ or -."],
  lifetime: ["Esta conta não tem vencimento: não precisa ser renovada.", "This account does not expire: it needs no renewal."],
  session_ended: ["Sua sessão neste computador terminou (senha alterada em outro computador, computador liberado pelo administrador, 60 dias sem uso ou licença vencida). Entre de novo.",
                  "Your session on this computer ended (password changed on another computer, computer freed by the administrator, 60 days unused or license expired). Sign in again."],
  offline: ["Sem conexão com o servidor de contas. Verifique a internet e tente de novo.", "No connection to the account server. Check the internet connection and try again."],
};

/** Text for a refusal: by code when known, else the worker's own message. */
export function refusalText(r: { error?: string | null; code?: string | null }): string {
  const known = r.code ? REFUSAL[r.code] : undefined;
  return known ? t(...known) : r.error || t("Não foi possível concluir.", "Could not complete.");
}

export const errorText = (e: unknown) => String((e as Error)?.message ?? e);

// ------------------------------------------------------------------ password rules and strength

export interface PasswordCheck { ok: boolean; score: 0 | 1 | 2 | 3 | 4; rules: { text: string; ok: boolean }[] }

const WEAK_PARTS = /(0123|1234|2345|3456|4567|5678|6789|abcd|qwer|asdf|senha|password|personalbb|admin)/;

/** The server's rules (10–72 bytes, not the username, not one repeated character) plus an entropy estimate for
 *  the meter. Only the rules block; the score just informs. */
export function checkPassword(pw: string, username = ""): PasswordCheck {
  const bytes = new TextEncoder().encode(pw).length;
  const rules = [
    { text: t("de 10 a 72 caracteres", "10 to 72 characters"), ok: bytes >= 10 && bytes <= 72 },
    { text: t("diferente do nome de usuário", "not your username"), ok: !username || pw.toLowerCase() !== username.toLowerCase() },
    { text: t("não é um único caractere repetido", "not one repeated character"), ok: new Set(pw).size > 1 },
  ];
  const ok = rules.every((r) => r.ok);
  if (!ok) return { ok, score: 0, rules };
  const pool = (/[a-z]/.test(pw) ? 26 : 0) + (/[A-Z]/.test(pw) ? 26 : 0) + (/\d/.test(pw) ? 10 : 0) + (/[^A-Za-z0-9]/.test(pw) ? 33 : 0);
  const lower = pw.toLowerCase();
  let bits = [...pw].length * Math.log2(Math.max(pool, 2));
  if (/(.)\1\1/.test(pw)) bits -= 10;
  if (WEAK_PARTS.test(lower)) bits -= 15;
  if (username && lower.includes(username.toLowerCase())) bits -= 15;
  return { ok, score: bits < 40 ? 1 : bits < 60 ? 2 : bits < 80 ? 3 : 4, rules };
}

const STRENGTH: [string, string][] = [["", ""], ["fraca", "weak"], ["razoável", "fair"], ["boa", "good"], ["forte", "strong"]];

/** Four-segment meter with the rules under it; `update` returns the check for the form to use. */
export function strengthMeter(): { root: HTMLElement; update(pw: string, username: string): PasswordCheck } {
  const bars = [0, 1, 2, 3].map(() => el("i"));
  const label = el("span", { class: "acct-meter-l" });
  const rules = el("ul", { class: "acct-rules" });
  const root = el("div", { class: "acct-strength" }, el("div", { class: "acct-meter", "data-score": "0" }, el("span", { class: "acct-meter-bar" }, ...bars), label), rules);
  const update = (pw: string, username: string) => {
    const c = checkPassword(pw, username);
    (root.firstElementChild as HTMLElement).dataset.score = String(pw ? c.score : 0);
    label.textContent = pw ? (c.ok ? t(`Força: ${STRENGTH[c.score][0]}`, `Strength: ${STRENGTH[c.score][1]}`) : t("Não atende às regras", "Breaks the rules")) : "";
    rules.replaceChildren(...c.rules.map((r) => el("li", { class: pw ? (r.ok ? "ok" : "bad") : "" }, r.text)));
    return c;
  };
  update("", "");
  return { root, update };
}

// ------------------------------------------------------------------ form parts

const EYE = '<path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>';
const EYE_OFF = '<path d="M2 2l12 12M6.6 3.7A6.6 6.6 0 0 1 8 3.5c4.1 0 6.5 4.5 6.5 4.5a11 11 0 0 1-1.8 2.3M10.1 12.1a6.2 6.2 0 0 1-2.1.4C3.9 12.5 1.5 8 1.5 8a11.4 11.4 0 0 1 2.6-3M6.6 6.6a2 2 0 0 0 2.8 2.8"/>';
const icon = (paths: string) => {
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
  return s;
};

/** Password input with a show/hide button and a Caps Lock warning under it. */
export function passwordField(opts: { autocomplete: "current-password" | "new-password"; label: string; cls?: string; value?: string }) {
  const input = el("input", { type: "password", class: `${opts.cls ?? "acct-in"} field`, autocomplete: opts.autocomplete, spellcheck: "false",
                              "aria-label": opts.label, value: opts.value ?? "" }) as HTMLInputElement;
  const eye = el("button", { type: "button", class: "acct-eye", tabindex: "-1" }) as HTMLButtonElement;
  const paintEye = () => {
    const shown = input.type === "text";
    eye.replaceChildren(icon(shown ? EYE_OFF : EYE));
    eye.title = shown ? t("Ocultar senha", "Hide password") : t("Mostrar senha", "Show password");
    eye.setAttribute("aria-label", eye.title);
    eye.setAttribute("aria-pressed", String(shown));
  };
  eye.onclick = () => { input.type = input.type === "password" ? "text" : "password"; paintEye(); input.focus(); };
  paintEye();
  const caps = el("div", { class: "acct-caps", hidden: true, role: "status" }, t("Caps Lock está ativado", "Caps Lock is on"));
  const capsState = (e: KeyboardEvent) => { caps.hidden = !e.getModifierState?.("CapsLock"); };
  input.addEventListener("keydown", capsState);
  input.addEventListener("keyup", capsState);
  input.addEventListener("blur", () => { caps.hidden = true; });
  return { root: el("div", { class: "acct-pwf" }, el("div", { class: "acct-pw" }, input, eye), caps), input };
}

const CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";

/** The 20 characters of an activation key grouped as XXXXX-XXXXX-XXXXX-XXXXX (the PBB- prefix is shown apart).
 *  Same normalisation as the server: upper case, O→0, I/L→1, other separators dropped, a pasted PBB- prefix removed. */
export function formatActivationKey(raw: string): string {
  let s = raw.toUpperCase().replace(/O/g, "0").replace(/[IL]/g, "1").replace(/[^0-9A-Z]/g, "");
  if (s.length > 20 && s.startsWith("PBB")) s = s.slice(3);
  s = [...s].filter((c) => CROCKFORD.includes(c)).join("").slice(0, 20);
  return s.match(/.{1,5}/g)?.join("-") ?? "";
}

/** Activation key input: fixed "PBB-" prefix, formatted as it is typed or pasted. */
export function activationKeyField(cls = "acct-in") {
  const input = el("input", { class: `${cls} field acct-key-in`, autocomplete: "off", spellcheck: "false", inputmode: "text",
                              placeholder: "XXXXX-XXXXX-XXXXX-XXXXX", "aria-label": t("Chave de ativação", "Activation key") }) as HTMLInputElement;
  input.addEventListener("input", () => {
    const atEnd = input.selectionStart === input.value.length;
    input.value = formatActivationKey(input.value);
    if (atEnd) input.setSelectionRange(input.value.length, input.value.length);
  });
  return {
    root: el("div", { class: "acct-key" }, el("span", { class: "acct-key-pfx" }, "PBB-"), input),
    input,
    complete: () => input.value.replace(/-/g, "").length === 20,
    value: () => `PBB-${input.value}`,
  };
}

/** A label + control row. */
export const fieldRow = (label: string, control: HTMLElement, hint?: string, cls = "acct-label") =>
  el("label", { class: "acct-row" }, el("span", { class: cls }, label), control, hint ? el("span", { class: "acct-hint" }, hint) : null);

export function setMsg(msg: HTMLElement, text: string, kind: "bad" | "ok" | "" = "") {
  msg.textContent = text;
  msg.classList.toggle("bad", kind === "bad");
  msg.classList.toggle("ok", kind === "ok");
}

/** What to tell the user after a password change, when the vault or the synced settings could not follow it entirely. */
export function vaultNotice(v?: VaultReport): string | null {
  const notes: string[] = [];
  if (v?.unreadable) notes.push(t(
    "As chaves de API salvas na sua conta foram cifradas com a senha anterior e não puderam ser lidas (a senha foi redefinida pelo administrador). Em SOURCES, redefina o cofre e salve as chaves de novo.",
    "The API keys saved in your account were encrypted with the previous password and could not be read (the administrator reset it). In SOURCES, reset the vault and save the keys again."));
  else if (v?.lost.length) notes.push(t(`Estas chaves de API não puderam ser lidas e foram descartadas: ${v.lost.join(", ")}. Salve-as de novo em SOURCES.`,
                                        `These API keys could not be read and were dropped: ${v.lost.join(", ")}. Save them again in SOURCES.`));
  if (v?.settings_lost?.length) notes.push(t(
    `Estas preferências sincronizadas não puderam ser lidas e foram descartadas: ${v.settings_lost.join(", ")}.`,
    `These synced preferences could not be read and were dropped: ${v.settings_lost.join(", ")}.`));
  return notes.length ? notes.join(" ") : null;
}

// ------------------------------------------------------------------ change password / renew license forms

/** Change-password form (user menu dialog, and the forced change after a temporary password). */
export function changePasswordForm(opts: { forced?: boolean; cls?: string; onDone(r: AuthResult): void }): HTMLElement {
  const username = session?.username ?? "";
  const legacy = session?.pw_kind !== "password";
  const cur = passwordField({ autocomplete: "current-password", cls: opts.cls, label: t("Senha atual", "Current password") });
  const pw1 = passwordField({ autocomplete: "new-password", cls: opts.cls, label: t("Nova senha", "New password") });
  const pw2 = passwordField({ autocomplete: "new-password", cls: opts.cls, label: t("Confirme a nova senha", "Confirm the new password") });
  const meter = strengthMeter();
  const msg = el("div", { class: "acct-msg", role: "alert" });
  const btn = el("button", { type: "submit", class: "acct-btn btn primary" }, t("Alterar senha", "Change password")) as HTMLButtonElement;
  pw1.input.addEventListener("input", () => meter.update(pw1.input.value, username));
  const fail = (text: string, field: HTMLInputElement) => { setMsg(msg, text, "bad"); field.focus(); };
  const submit = async (e: Event) => {
    e.preventDefault();
    const check = meter.update(pw1.input.value, username);
    if (!cur.input.value) return fail(t("Informe a senha atual.", "Enter your current password."), cur.input);
    if (!check.ok) return fail(refusalText({ code: "weak_password" }), pw1.input);
    if (pw1.input.value !== pw2.input.value) return fail(t("A confirmação não confere com a nova senha.", "The confirmation does not match."), pw2.input);
    if (pw1.input.value === cur.input.value) return fail(t("A nova senha deve ser diferente da atual.", "The new password must differ from the current one."), pw1.input);
    btn.disabled = true;
    setMsg(msg, t("Alterando a senha e cifrando de novo o cofre…", "Changing the password and re-encrypting the vault…"));
    try {
      const body = { current: cur.input.value, new: pw1.input.value };
      let r = await post<AuthResult>("/api/license/password", body);
      // The worker asks before a password change deletes vault items or synced settings it could not read.
      if (!r.ok && r.code === "vault_loss" && window.confirm(
        `${r.error ?? ""}\n\n${t("Trocar a senha mesmo assim e apagar esses itens da conta?", "Change the password anyway and delete those items from the account?")}`))
        r = await post<AuthResult>("/api/license/password", { ...body, discard_unreadable: true });
      if (!r.ok) {
        setMsg(msg, r.code === "bad_credentials" ? t("Senha atual incorreta.", "Wrong current password.") : refusalText(r), "bad");
        btn.disabled = false;
        return;
      }
      opts.onDone(r);
    } catch (err) {
      setMsg(msg, errorText(err), "bad");
      btn.disabled = false;
    }
  };
  return el("form", { class: "acct-form", onsubmit: submit },
    el("p", { class: "acct-p" }, opts.forced
      ? t("Você entrou com uma senha temporária. Escolha uma senha nova para continuar; ela vale em todos os seus computadores.",
          "You signed in with a temporary password. Choose a new one to continue; it works on all your computers.")
      : t("A nova senha passa a valer em todos os seus computadores; os outros precisarão entrar de novo. As chaves de API do cofre seguem a nova senha.",
          "The new password applies to all your computers; the others will need to sign in again. The API keys in the vault follow the new password.")),
    fieldRow(opts.forced ? t("Senha temporária", "Temporary password") : legacy ? t("Senha atual (ou chave pessoal)", "Current password (or personal key)") : t("Senha atual", "Current password"), cur.root),
    fieldRow(t("Nova senha", "New password"), pw1.root),
    meter.root,
    fieldRow(t("Confirme a nova senha", "Confirm the new password"), pw2.root),
    el("div", { class: "acct-actions" }, btn), msg);
}

/** Renew-license form: username + password + a new activation key (pbb_redeem_key). */
export function renewForm(opts: { username?: string; password?: string; lockUser?: boolean; submit: string; cls?: string;
                                  intro?: string; onDone(r: AuthResult): void }): HTMLElement {
  const user = el("input", { class: `${opts.cls ?? "acct-in"} field`, autocomplete: "username", spellcheck: "false", value: opts.username ?? "",
                             readonly: opts.lockUser ? true : undefined, "aria-label": t("Nome de usuário", "Username") }) as HTMLInputElement;
  const pw = passwordField({ autocomplete: "current-password", cls: opts.cls, value: opts.password, label: t("Senha", "Password") });
  const key = activationKeyField(opts.cls);
  const msg = el("div", { class: "acct-msg", role: "alert" });
  const btn = el("button", { type: "submit", class: "acct-btn btn primary" }, opts.submit) as HTMLButtonElement;
  const fail = (text: string, field: HTMLInputElement) => { setMsg(msg, text, "bad"); field.focus(); };
  const submit = async (e: Event) => {
    e.preventDefault();
    if (!user.value.trim() || !pw.input.value) return fail(t("Informe usuário e senha.", "Enter username and password."), user.value ? pw.input : user);
    if (!key.complete()) return fail(t("A chave tem 20 caracteres: PBB-XXXXX-XXXXX-XXXXX-XXXXX.", "The key has 20 characters: PBB-XXXXX-XXXXX-XXXXX-XXXXX."), key.input);
    btn.disabled = true;
    setMsg(msg, t("Verificando a chave…", "Checking the key…"));
    try {
      const r = await post<AuthResult>("/api/license/redeem", { username: user.value.trim(), password: pw.input.value, activation_key: key.value() });
      if (!r.ok) {
        setMsg(msg, refusalText(r), "bad");
        btn.disabled = false;
        return;
      }
      opts.onDone(r);
    } catch (err) {
      setMsg(msg, errorText(err), "bad");
      btn.disabled = false;
    }
  };
  const form = el("form", { class: "acct-form", onsubmit: submit },
    opts.intro ? el("p", { class: "acct-p" }, opts.intro) : null,
    fieldRow(t("Nome de usuário", "Username"), user),
    fieldRow(t("Senha", "Password"), pw.root),
    fieldRow(t("Nova chave de ativação", "New activation key"), key.root, t("Os dias da chave somam ao que resta da licença.", "The key's days are added to what is left of the license.")),
    el("div", { class: "acct-actions" }, btn), msg);
  queueMicrotask(() => (user.value ? (pw.input.value ? key.input : pw.input) : user).focus());
  return form;
}

// ------------------------------------------------------------------ dialogs

/** Modal dialog over the terminal: Esc, the × or a click outside close it. */
export function openModal(title: string, body: HTMLElement, onClose?: () => void): { close(): void } {
  const prev = document.activeElement as HTMLElement | null;
  const close = () => {
    overlay.remove();
    removeEventListener("keydown", onKey, true);
    onClose?.();
    prev?.focus?.();
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    close();
  };
  const dialog = el("div", { class: "acct-modal", role: "dialog", "aria-modal": "true", "aria-label": title },
    el("div", { class: "acct-mh" }, el("span", {}, title),
      el("button", { type: "button", class: "acct-x", title: t("Fechar", "Close"), "aria-label": t("Fechar", "Close"), onclick: () => close() }, "×")),
    el("div", { class: "acct-mb" }, body));
  const overlay = el("div", { class: "acct-overlay", onmousedown: (e: MouseEvent) => { if (e.target === overlay) close(); } }, dialog);
  addEventListener("keydown", onKey, true);
  document.body.append(overlay);
  queueMicrotask(() => (dialog.querySelector("input:not([readonly])") as HTMLElement | null)?.focus());
  return { close };
}

export function openChangePassword() {
  let dlg: { close(): void } | null = null;
  const form = changePasswordForm({
    onDone: (r) => {
      void refreshSession();
      const notice = vaultNotice(r.vault);
      if (!notice) {
        dlg?.close();
        toast(t("Senha alterada", "Password changed"));
        return;
      }
      form.replaceWith(el("div", { class: "acct-form" },
        el("p", { class: "acct-p ok" }, t("Senha alterada.", "Password changed.")),
        el("p", { class: "acct-p warn" }, notice),
        el("div", { class: "acct-actions" }, el("button", { type: "button", class: "acct-btn btn primary", onclick: () => dlg?.close() }, t("Entendi", "OK")))));
    },
  });
  dlg = openModal(t("Alterar senha", "Change password"), form);
}

export function openRenewLicense() {
  let dlg: { close(): void } | null = null;
  const s = session;
  dlg = openModal(t("Renovar licença", "Renew license"), renewForm({
    username: s?.username ?? "", lockUser: true, submit: t("Renovar", "Renew"),
    intro: licenseLine(s) + ". " + t("Informe sua senha e a nova chave de ativação que o administrador lhe enviou.",
                                      "Enter your password and the new activation key the administrator sent you."),
    onDone: async (r) => {
      await refreshSession().catch(() => null);
      dlg?.close();
      toast(t(`Licença renovada: +${r.added_days ?? "?"} dias. ${licenseLine()}`, `License renewed: +${r.added_days ?? "?"} days. ${licenseLine()}`), 6000);
    },
  }));
}

// ------------------------------------------------------------------ license line, banner, user menu

/** dd/mm/aaaa (English: yyyy-mm-dd) in the terminal's time zone. */
export function day(iso: string | number | null | undefined): string {
  if (iso == null || iso === "") return "—";
  const d = new Date(typeof iso === "number" ? iso * 1000 : iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return new Intl.DateTimeFormat(settings.lang === "en" ? "en-CA" : "pt-BR",
    { timeZone: settings.tz, day: "2-digit", month: "2-digit", year: "numeric" }).format(d);
}

const daysWord = (n: number) => t(n === 1 ? "1 dia" : `${n} dias`, n === 1 ? "1 day" : `${n} days`);

/** "Licença válida até dd/mm/aaaa (N dias)", "Licença sem vencimento" or "Licença vencida em dd/mm/aaaa". */
export function licenseLine(s: Session | null = session): string {
  if (!s?.signed_in) return "";
  if (!s.license_expires_at) return t("Licença sem vencimento", "License without expiry");
  if (s.license_expired) return t(`Licença vencida em ${day(s.license_expires_at)}`, `License expired on ${day(s.license_expires_at)}`);
  return t(`Licença válida até ${day(s.license_expires_at)} (${daysWord(s.days_left ?? 0)})`,
           `License valid until ${day(s.license_expires_at)} (${daysWord(s.days_left ?? 0)})`);
}

/** Something about the account that needs attention (avatar dot tooltip), or null. */
export function accountAlert(s: Session | null = session): string | null {
  if (!s?.signed_in) return null;
  if (s.must_change_password) return t("Troca de senha pendente", "Password change pending");
  if (s.license_warning) return licenseLine(s);
  if (s.offline) return t(`Sem conexão com o servidor de contas — funcionando offline até ${day(s.offline_until)}`,
                          `No connection to the account server — working offline until ${day(s.offline_until)}`);
  return null;
}

/** Account items of the user menu (after the app's own items): license line, Alterar senha, Renovar licença, Sair. */
export function accountMenuItems(): MenuItem[] {
  const s = session;
  if (!s?.signed_in) return [];
  return [
    { label: licenseLine(s), disabled: true, sep: true, head: t("CONTA", "ACCOUNT"), run: () => {} },
    { label: t("Alterar senha", "Change password"), run: openChangePassword },
    ...(s.license_expires_at ? [{ label: t("Renovar licença", "Renew license"), run: openRenewLicense }] : []),
    { label: t("Sair", "Sign out"), run: () => void signOut() },
  ];
}

const BANNER_KEY = "pbb.licenseBanner";
const RECHECK_MS = 15 * 60 * 1000;

function bannerDismissed(s: Session): boolean {
  try {
    return localStorage.getItem(BANNER_KEY) === `${new Date().toDateString()}|${s.days_left}`;
  } catch {
    return false;
  }
}

function paintBanner(bar: HTMLElement) {
  const s = session;
  const show = !!s?.signed_in && !!s.license_warning && !bannerDismissed(s);
  bar.hidden = !show;
  if (!show || !s) return;
  const n = s.days_left ?? 0;
  bar.replaceChildren(
    el("span", { class: "acct-banner-t" }, n === 0
      ? t(`Sua licença vence hoje (${day(s.license_expires_at)}).`, `Your license expires today (${day(s.license_expires_at)}).`)
      : t(`Sua licença vence em ${daysWord(n)} (${day(s.license_expires_at)}).`, `Your license expires in ${daysWord(n)} (${day(s.license_expires_at)}).`)),
    el("button", { type: "button", class: "acct-btn btn primary", onclick: openRenewLicense }, t("Renovar licença", "Renew license")),
    el("button", { type: "button", class: "acct-btn btn", title: t("Lembrar amanhã", "Remind me tomorrow"), onclick: () => {
      try { localStorage.setItem(BANNER_KEY, `${new Date().toDateString()}|${s.days_left}`); } catch { /* per-viewer convenience only */ }
      bar.hidden = true;
    } }, t("Agora não", "Not now")));
}

/** Start the account chrome once the terminal is up: the license banner above the panels (repainted on every
 *  session change) and a periodic re-read of the status, so a license that expires (or a password changed on
 *  another computer) mid-session brings the sign-in screen back. */
export function startAccount() {
  const bar = el("div", { class: "acct-banner", role: "status", hidden: true });
  const grid = document.getElementById("grid");
  grid?.parentElement?.insertBefore(bar, grid);
  const paint = () => paintBanner(bar);
  addEventListener(SESSION_EVENT, paint);
  paint();
  setInterval(async () => {
    const s = await refreshSession().catch(() => null);
    if (s?.required && (!s.signed_in || s.must_change_password)) location.reload();
  }, RECHECK_MS);
}
