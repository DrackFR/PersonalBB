// USERS: account administration for installed copies (administrators only; the server checks the role), in four tabs
// (USERS [CHAVES|EVENTOS|VERSAO]):
//   Usuários — license (expiry; set +30/+90/+365 days, a date or no expiry), last access, temporary password, disable,
//              free a computer, and create a user directly (its initial key works as a temporary password);
//   Chaves de ativação — generate N keys of D days (note, purpose, deadline to redeem), shown once with copy buttons,
//              and the list with each key's status and Revogar;
//   Eventos — the account log (sign-ins, refusals, renewals, admin actions);
//   Versão — the version, link and notes the update banner of every installed copy shows.
// Secrets in clear (activation keys, temporary passwords) appear once, right after they are made; the server keeps
// only hashes.
import { day, fieldRow, openModal, session } from "../account";
import { api, post, qs } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { openMenu } from "../menus";
import type { View } from "../types";
import { el, emptyState, loading, showError, table, toast, type Col } from "../ui";

type Tab = "users" | "keys" | "events" | "release";
const TAB_TAILS: Record<string, Tab> = { CHAVES: "keys", KEYS: "keys", EVENTOS: "events", EVENTS: "events", VERSAO: "release", RELEASE: "release" };
const TABS: [Tab, string, string, string][] = [
  ["users", "", "Usuários", "Users"], ["keys", "CHAVES", "Chaves de ativação", "Activation keys"],
  ["events", "EVENTOS", "Eventos", "Events"], ["release", "VERSAO", "Versão", "Release"]];
const DAY_MS = 86400000;

const PURPOSE: Record<string, [string, string]> = { any: ["qualquer", "any"], signup: ["criar conta", "sign-up"], renewal: ["renovação", "renewal"] };
const KEY_STATUS: Record<string, [string, string, string]> = {
  disponivel: ["ok", "disponível", "available"], usada: ["", "usada", "used"], revogada: ["bad", "revogada", "revoked"], vencida: ["warn", "vencida", "expired"],
};
const ACTIONS: Record<string, [string, string]> = {
  login: ["entrar", "sign in"], activate: ["entrar (rota antiga)", "sign in (old route)"], signup: ["criar conta", "sign up"],
  redeem: ["renovar licença", "renew license"], password: ["trocar senha", "change password"], logout: ["sair", "sign out"],
  bootstrap: ["criar administrador", "create administrator"], create: ["criar usuário", "create user"], disable: ["desativar", "disable"],
  enable: ["ativar", "enable"], reset_key: ["nova chave pessoal", "new personal key"], reset_password: ["senha temporária", "temporary password"],
  revoke_device: ["liberar computador", "free computer"], create_keys: ["gerar chaves", "generate keys"], revoke_key: ["revogar chave", "revoke key"],
  set_license: ["definir licença", "set license"], set_release: ["publicar versão", "publish release"], vault_put: ["cofre: salvar", "vault: save"],
  vault_reset: ["cofre: redefinir", "vault: reset"], recover: ["recuperar acesso", "recover access"],
};

const label = (map: Record<string, [string, string]>, k: string | null | undefined) => (k && map[k] ? t(...map[k]) : k ?? "—");
const tag = (cls: string, text: string, title?: string) => el("span", { class: `usr-tag ${cls}`, title }, text);
const errText = (e: unknown) => String((e as Error)?.message ?? e);
const isMe = (username: string) => (session?.username ?? "").toLowerCase() === username.toLowerCase();
const input = (attrs: Record<string, any>) => el("input", { class: "acct-in", ...attrs }) as HTMLInputElement;
const copy = (text: string, what: string) => navigator.clipboard?.writeText(text).then(() => toast(t(`${what} copiado`, `${what} copied`)));

/** Secrets shown once: each with its own copy button, plus "copy all" when there are several. */
function shownOnce(intro: string, rows: [string, string][], warn?: string): HTMLElement {
  return el("div", { class: "usr-shown", role: "status" },
    el("p", { class: "acct-p" }, intro),
    ...rows.map(([what, secret]) => el("div", { class: "usr-secret" }, el("code", {}, secret),
      el("button", { type: "button", class: "acct-btn", onclick: () => copy(secret, what) }, t("Copiar", "Copy")))),
    rows.length > 1 ? el("button", { type: "button", class: "acct-btn primary", onclick: () => copy(rows.map((r) => r[1]).join("\n"), t("Tudo", "All")) },
      t(`Copiar as ${rows.length}`, `Copy all ${rows.length}`)) : null,
    warn ? el("p", { class: "acct-p warn", style: { marginTop: "6px" } }, warn) : null);
}

/** License cell: "sem vencimento", "dd/mm/aaaa (N d)" (warning at ≤ 15 days) or "vencida". */
function licenseCell(expires: string | null): HTMLElement {
  if (!expires) return tag("ok", t("sem vencimento", "no expiry"));
  const left = Math.ceil((Date.parse(expires) - Date.now()) / DAY_MS);
  if (left <= 0) return tag("bad", t(`vencida ${day(expires)}`, `expired ${day(expires)}`));
  return tag(left <= 15 ? "warn" : "", `${day(expires)} (${left} d)`, dateTime(expires));
}

/** The new expiry for "+N days": counted from the current expiry, or from today when it is past or absent. */
const extended = (expires: string | null, days: number) =>
  new Date(Math.max(Date.now(), expires ? Date.parse(expires) : 0) + days * DAY_MS).toISOString();

register({
  name: "USERS",
  title: ["Usuários e chaves", "Users and keys"],
  tails: Object.keys(TAB_TAILS),
  usage: "USERS [CHAVES | EVENTOS | VERSAO]",
  help: [
    "Administração das contas (só administradores). Usuários: licença de cada conta (definir +30/+90/+365 dias, uma data ou sem vencimento), último acesso, senha temporária (encerra as sessões; o cofre de chaves de API da pessoa precisa ser refeito), desativar e liberar computadores; também cria um usuário direto (a chave inicial vale como senha temporária). Chaves de ativação: gere N chaves PBB-XXXXX-XXXXX-XXXXX-XXXXX de D dias, para criar conta, renovar ou ambos, com prazo para resgatar — aparecem uma única vez, copie e envie por um canal privado; a lista mostra a situação de cada uma e permite revogar as não usadas. Eventos: o registro de entradas, recusas e ações. Versão: publica a versão, o link e as notas que o aviso de atualização mostra.",
    "Account administration (administrators only). Users: each account's license (set +30/+90/+365 days, a date or no expiry), last access, temporary password (ends their sessions; their API key vault must be redone), disable and free computers; also creates a user directly (the initial key works as a temporary password). Activation keys: generate N keys PBB-XXXXX-XXXXX-XXXXX-XXXXX of D days, for sign-up, renewal or both, with a deadline to redeem — they show only once, copy them and send them privately; the list shows each key's status and revokes unused ones. Events: the log of sign-ins, refusals and actions. Release: publishes the version, link and notes the update banner shows.",
  ],
  async render(v) {
    const tab = TAB_TAILS[v.ctx.tails[0] ?? ""] ?? "users";
    v.tool.replaceChildren(el("div", { class: "usr-tabs", role: "tablist" }, ...TABS.map(([id, tail, pt, en]) =>
      el("button", { type: "button", role: "tab", class: `usr-tab ${id === tab ? "on" : ""}`, "aria-selected": String(id === tab),
                     onclick: () => v.retail(tail ? [tail] : []) }, t(pt, en)))));
    loading(v, t("servidor de contas", "account server"));
    await { users: usersTab, keys: keysTab, events: eventsTab, release: releaseTab }[tab](v);
  },
});

// ------------------------------------------------------------------ Usuários

async function usersTab(v: View) {
  const shown = el("div");
  const list = el("div");
  const name = input({ placeholder: t("usuário (3–32)", "username (3–32)"), style: { width: "130px" } });
  const display = input({ placeholder: t("nome para exibição", "display name"), style: { width: "150px" } });
  const role = el("select", { class: "acct-in" }, el("option", { value: "user" }, t("usuário", "user")), el("option", { value: "admin" }, "admin")) as HTMLSelectElement;
  const devices = input({ type: "number", min: "1", max: "20", value: "2", style: { width: "56px" } });
  const note = input({ placeholder: t("nota (opcional)", "note (optional)"), style: { width: "160px" } });
  const create = async () => {
    try {
      const r = await post("/api/license/users", { username: name.value.trim(), display_name: display.value.trim() || undefined,
                                                    role: role.value, max_devices: Number(devices.value), note: note.value.trim() || undefined });
      shown.replaceChildren(shownOnce(t(`Senha inicial de ${r.username} (mostrada só agora; ${r.username} escolhe uma senha nova no primeiro acesso):`,
                                        `Initial password for ${r.username} (shown only now; ${r.username} picks a new one at first sign-in):`),
                                      [[t("Senha", "Password"), r.new_key]],
                                      t("Envie usuário e senha por um canal privado.", "Send the username and password privately.")));
      name.value = display.value = note.value = "";
      void paint();
    } catch (e) {
      toast(errText(e));
    }
  };
  const bar = el("div", { class: "usr-bar" },
    fieldRow(t("Novo usuário", "New user"), name), fieldRow(t("Nome", "Name"), display), fieldRow(t("Papel", "Role"), role),
    fieldRow(t("Computadores", "Computers"), devices), fieldRow(t("Nota", "Note"), note),
    el("button", { type: "button", class: "acct-btn primary", onclick: create }, t("Criar usuário", "Create user")));
  v.body.replaceChildren(bar, shown, list);

  async function act(path: string, body: unknown, confirmText?: string): Promise<any> {
    if (confirmText && !confirm(confirmText)) return null;
    try {
      const r = await post(path, body);
      void paint();
      return r;
    } catch (e) {
      toast(errText(e));
      return null;
    }
  }

  const setLicense = (u: any, expires: string | null) => act(`/api/license/users/${u.username}/license`, { expires_at: expires })
    .then((r) => r && toast(t(`Licença de ${u.username}: ${r.license_expires_at ? day(r.license_expires_at) : "sem vencimento"}`,
                              `License of ${u.username}: ${r.license_expires_at ? day(r.license_expires_at) : "no expiry"}`)));

  function pickDate(u: any) {
    const current = u.license_expires_at ? new Date(u.license_expires_at) : new Date(Date.now() + 30 * DAY_MS);
    const d = input({ type: "date", value: current.toISOString().slice(0, 10) });
    let dlg: { close(): void } | null = null;
    // End of the chosen day in Brasília time (UTC−3, no daylight saving since 2019): the license lasts that whole day.
    const save = () => { if (d.value) void setLicense(u, `${d.value}T23:59:59-03:00`).then(() => dlg?.close()); };
    dlg = openModal(t(`Vencimento da licença de ${u.username}`, `License expiry for ${u.username}`),
      el("div", { class: "acct-form" }, fieldRow(t("Válida até o fim do dia", "Valid until the end of"), d),
        el("div", { class: "acct-actions" }, el("button", { type: "button", class: "acct-btn primary", onclick: save }, t("Salvar", "Save")))));
  }

  const licenseMenu = (anchor: HTMLElement, u: any) => openMenu(anchor, [
    ...[30, 90, 365].map((n, i) => ({ label: t(`+${n} dias`, `+${n} days`), head: i === 0 ? t("LICENÇA", "LICENSE") : undefined,
                                      run: () => void setLicense(u, extended(u.license_expires_at, n)) })),
    { label: t("Definir data…", "Set a date…"), run: () => pickDate(u) },
    { label: t("Sem vencimento", "No expiry"), sep: true, run: () => {
      if (confirm(t(`Deixar a licença de ${u.username} sem vencimento?`, `Remove the expiry of ${u.username}'s license?`))) void setLicense(u, null);
    } },
  ], { plain: true });

  const tempPassword = async (u: any) => {
    const r = await act(`/api/license/users/${u.username}/password-reset`, {}, t(
      `Gerar uma senha temporária para ${u.username}? Todas as sessões dele terminam e as chaves de API salvas na conta dele não poderão mais ser lidas (ele precisará salvá-las de novo).`,
      `Issue a temporary password for ${u.username}? All their sessions end and the API keys saved in their account can no longer be read (they will need to save them again).`));
    if (r?.temp_password) shown.replaceChildren(shownOnce(
      t(`Senha temporária de ${u.username} (mostrada só agora; vale para entrar uma vez e trocar):`, `Temporary password for ${u.username} (shown only now; it lets them in once to change it):`),
      [[t("Senha", "Password"), r.temp_password]], t("Envie por um canal privado.", "Send it privately.")));
  };

  async function paint() {
    try {
      const d = await api("/api/license/users", { signal: v.signal });
      if (!d.items.length) return emptyState(v, "Nenhum usuário.", "No users.");
      const cols: Col<any>[] = [
        { key: "username", label: t("Usuário", "Username"), fmt: (x) => el("span", {}, x, isMe(x) ? el("span", { class: "muted" }, t(" (você)", " (you)")) : null) },
        { key: "display_name", label: t("Nome", "Name") },
        { key: "role", label: t("Papel", "Role") },
        { key: "disabled", label: t("Situação", "Status"), raw: (r) => (r.disabled ? 1 : 0) + (r.must_change_password ? 2 : 0),
          fmt: (x, r) => el("span", { style: { display: "inline-flex", gap: "3px" } }, x ? tag("bad", t("desativado", "disabled")) : tag("ok", t("ativo", "active")),
            r.must_change_password ? tag("warn", t("troca de senha", "must change password"), t("Entrou com senha temporária e ainda não trocou", "Signed in with a temporary password and has not changed it yet")) : null) },
        { key: "license_expires_at", label: t("Licença", "License"), raw: (r) => (r.license_expires_at ? Date.parse(r.license_expires_at) : Number.MAX_SAFE_INTEGER),
          fmt: (x) => licenseCell(x) },
        { key: "last_login", label: t("Último acesso", "Last access"), fmt: dateTime },
        { key: "pw_kind", label: t("Acesso", "Sign-in"), fmt: (x) => (x === "password" ? t("senha", "password") : t("chave pessoal", "personal key")),
          title: (r) => (r.key_hint ? t(`Termina em …${r.key_hint}`, `Ends in …${r.key_hint}`) : undefined) },
        { key: "activation_key_hint", label: t("Chave de ativação", "Activation key"), fmt: (x) => (x ? `…${x}` : "—") },
        { key: "devices", label: t("Computadores", "Computers"), raw: (r) => r.devices.filter((x: any) => !x.revoked).length,
          fmt: (_, r) => el("span", {}, ...r.devices.filter((x: any) => !x.revoked).map((x: any) =>
            el("span", { class: "usr-dev usr-tag", title: `${x.device} · ${t("último acesso", "last seen")} ${dateTime(x.last_seen)}` }, x.label || x.device,
              el("a", { href: "#", title: t("Liberar este computador", "Free this computer"), onclick: (e: Event) => { e.preventDefault();
                void act(`/api/license/users/${r.username}/revoke`, { device: x.device }, t(`Desconectar ${r.username} de ${x.label || x.device}?`, `Sign ${r.username} out of ${x.label || x.device}?`)); } }, "×"))),
            el("span", { class: "muted" }, ` / ${r.max_devices}`)) },
        { key: "created_at", label: t("Criado", "Created"), fmt: (x) => day(x) },
        { key: "note", label: t("Nota", "Note") },
        { key: "act", label: "", raw: () => null, fmt: (_, r) => el("span", { class: "usr-acts" },
            el("button", { type: "button", class: "acct-btn", onclick: (e: Event) => licenseMenu(e.currentTarget as HTMLElement, r) }, `${t("Licença", "License")} ▾`),
            isMe(r.username) ? null : el("button", { type: "button", class: "acct-btn", onclick: () => void tempPassword(r) }, t("Senha temporária", "Temporary password")),
            isMe(r.username) ? null : el("button", { type: "button", class: `acct-btn ${r.disabled ? "" : "danger"}`,
              onclick: () => void act(`/api/license/users/${r.username}/disable`, { disabled: !r.disabled }, r.disabled ? undefined : t(`Desativar ${r.username}?`, `Disable ${r.username}?`)) },
              r.disabled ? t("Ativar", "Enable") : t("Desativar", "Disable"))) },
      ];
      list.replaceChildren(table(d.items, cols, { sortable: true }));
      const warn = d.items.filter((u: any) => u.license_expires_at && Date.parse(u.license_expires_at) - Date.now() <= 15 * DAY_MS).length;
      v.status({ source: t("servidor de contas PersonalBB", "PersonalBB account server"), ingested: d.at, badge: warn ? "stale" : "fresh",
                 badgeText: `${d.items.length} ${t("usuários", "users")}${warn ? ` · ${warn} ${t("vencendo/vencidas", "expiring/expired")}` : ""}` });
    } catch (e) {
      showError(v, e);
    }
  }
  await paint();
}

// ------------------------------------------------------------------ Chaves de ativação

async function keysTab(v: View) {
  const shown = el("div");
  const list = el("div");
  const count = input({ type: "number", min: "1", max: "100", value: "1", style: { width: "56px" } });
  const days = input({ type: "number", min: "1", max: "3650", value: "30", style: { width: "64px" } });
  const purpose = el("select", { class: "acct-in" }, ...Object.entries(PURPOSE).map(([k, [pt, en]]) => el("option", { value: k }, t(pt, en)))) as HTMLSelectElement;
  const valid = input({ type: "number", min: "1", max: "3650", placeholder: t("sem prazo", "no deadline"), style: { width: "110px" } });
  const note = input({ placeholder: t("ex.: turma de novembro", "e.g. November group"), style: { width: "180px" } });
  const make = async () => {
    try {
      const r = await post("/api/license/keys", { count: Number(count.value), days: Number(days.value), purpose: purpose.value,
                                                   valid_days: valid.value ? Number(valid.value) : undefined, note: note.value.trim() || undefined });
      const n = r.keys.length;
      shown.replaceChildren(shownOnce(
        t(`${n === 1 ? "Chave gerada" : `${n} chaves geradas`}: ${days.value} dias de licença, ${label(PURPOSE, purpose.value)}${valid.value ? `, resgatar até ${day(r.keys[0].valid_until)}` : ""}. Mostradas só agora:`,
          `${n === 1 ? "Key generated" : `${n} keys generated`}: ${days.value} days of license, ${label(PURPOSE, purpose.value)}${valid.value ? `, redeem by ${day(r.keys[0].valid_until)}` : ""}. Shown only now:`),
        r.keys.map((k: any) => [t("Chave", "Key"), k.key] as [string, string]),
        t("Copie agora e envie cada chave a uma pessoa por um canal privado: cada uma só pode ser usada uma vez.",
          "Copy them now and send each key to one person privately: each works only once.")));
      void paint();
    } catch (e) {
      toast(errText(e));
    }
  };
  v.body.replaceChildren(el("div", { class: "usr-bar" },
    fieldRow(t("Quantidade", "Count"), count), fieldRow(t("Dias de licença", "License days"), days), fieldRow(t("Finalidade", "Purpose"), purpose),
    fieldRow(t("Prazo p/ resgatar (dias)", "Redeem within (days)"), valid), fieldRow(t("Observação", "Note"), note),
    el("button", { type: "button", class: "acct-btn primary", onclick: make }, t("Gerar chaves", "Generate keys"))), shown, list);

  async function paint() {
    try {
      const d = await api("/api/license/keys", { signal: v.signal });
      if (!d.items.length) {
        list.replaceChildren(el("div", { class: "empty" }, t("Nenhuma chave de ativação ainda.", "No activation keys yet.")));
        return v.status({ source: t("servidor de contas PersonalBB", "PersonalBB account server"), ingested: d.at, badge: "fresh", badgeText: "0" });
      }
      const cols: Col<any>[] = [
        { key: "id", label: "#", num: true },
        { key: "hint", label: t("Final", "Ends in"), fmt: (x) => `…${x}` },
        { key: "days", label: t("Dias", "Days"), num: true },
        { key: "purpose", label: t("Finalidade", "Purpose"), fmt: (x) => label(PURPOSE, x) },
        { key: "status", label: t("Situação", "Status"), fmt: (x) => { const [cls, pt, en] = KEY_STATUS[x] ?? ["", x, x]; return tag(cls, t(pt, en)); } },
        { key: "created_at", label: t("Criada", "Created"), fmt: dateTime },
        { key: "valid_until", label: t("Resgatar até", "Redeem by"), fmt: (x) => (x ? day(x) : t("sem prazo", "no deadline")) },
        { key: "redeemed_by", label: t("Usada por", "Used by") },
        { key: "redeemed_at", label: t("Usada em", "Used on"), fmt: dateTime },
        { key: "note", label: t("Observação", "Note") },
        { key: "act", label: "", raw: () => null, fmt: (_, r) => (r.status === "disponivel" ? el("button", { type: "button", class: "acct-btn danger",
            onclick: async () => {
              if (!confirm(t(`Revogar a chave …${r.hint}? Ela deixa de funcionar.`, `Revoke key …${r.hint}? It stops working.`))) return;
              try {
                await post(`/api/license/keys/${r.id}/revoke`, {});
                void paint();
              } catch (e) {
                toast(errText(e));
              }
            } }, t("Revogar", "Revoke")) : null) },
      ];
      list.replaceChildren(table(d.items, cols, { sortable: true }));
      const free = d.items.filter((k: any) => k.status === "disponivel").length;
      v.status({ source: t("servidor de contas PersonalBB", "PersonalBB account server"), ingested: d.at, badge: "fresh",
                 badgeText: `${free} ${t("disponíveis", "available")} / ${d.items.length}` });
    } catch (e) {
      showError(v, e);
    }
  }
  await paint();
}

// ------------------------------------------------------------------ Eventos

async function eventsTab(v: View) {
  const limit = el("select", { class: "acct-in" }, ...[100, 200, 500, 1000].map((n) => el("option", { value: String(n), selected: n === 200 }, String(n)))) as HTMLSelectElement;
  const who = input({ placeholder: t("filtrar usuário", "filter user"), style: { width: "140px" } });
  const fails = el("input", { type: "checkbox" }) as HTMLInputElement;
  const list = el("div");
  let rows: any[] = [];
  let at: string | undefined;
  const show = () => {
    const q = who.value.trim().toLowerCase();
    const items = rows.filter((e) => (!q || (e.username ?? "").toLowerCase().includes(q)) && (!fails.checked || !e.ok));
    list.replaceChildren(items.length ? table(items, [
      { key: "at", label: t("Quando", "When"), fmt: dateTime },
      { key: "username", label: t("Usuário", "Username") },
      { key: "device", label: t("Computador", "Computer") },
      { key: "action", label: t("Ação", "Action"), fmt: (x) => label(ACTIONS, x) },
      { key: "ok", label: t("Resultado", "Result"), raw: (r) => (r.ok ? 1 : 0), fmt: (x) => (x ? tag("ok", "ok") : tag("bad", t("recusado", "refused"))) },
      { key: "reason", label: t("Motivo / detalhe", "Reason / detail") },
    ], { sortable: true }) : el("div", { class: "empty" }, t("Nenhum evento com esses filtros.", "No events match these filters.")));
    v.status({ source: t("servidor de contas PersonalBB", "PersonalBB account server"), ingested: at, badge: "fresh",
               badgeText: `${items.length} ${t("eventos", "events")}${rows.some((e) => !e.ok) ? ` · ${rows.filter((e) => !e.ok).length} ${t("recusas", "refusals")}` : ""}` });
  };
  const paint = async () => {
    try {
      const d = await api(`/api/license/events?${qs({ limit: limit.value })}`, { signal: v.signal });
      rows = d.items;
      at = d.at;
      show();
    } catch (e) {
      showError(v, e);
    }
  };
  limit.onchange = () => void paint();
  who.oninput = show;
  fails.onchange = show;
  v.body.replaceChildren(el("div", { class: "usr-bar" }, fieldRow(t("Últimos", "Last"), limit), fieldRow(t("Usuário", "Username"), who),
    el("label", { class: "acct-row", style: { flexDirection: "row", alignItems: "center", gap: "4px", height: "24px" } }, fails, t("só recusas", "refusals only")),
    el("button", { type: "button", class: "acct-btn", onclick: () => void paint() }, t("Atualizar", "Refresh"))), list);
  await paint();
}

// ------------------------------------------------------------------ Versão

async function releaseTab(v: View) {
  const version = input({ placeholder: "0.2.0", style: { width: "110px" } });
  const url = input({ placeholder: "https://…", style: { width: "100%" } });
  const notes = el("textarea", { class: "acct-in", placeholder: t("o que mudou (aparece no aviso de atualização)", "what changed (shown in the update notice)") }) as HTMLTextAreaElement;
  const current = el("dl", { class: "usr-kv" });
  const publish = async () => {
    if (!confirm(t(`Publicar a versão ${version.value.trim()}? Todos os computadores com uma versão anterior passam a ver o aviso de atualização.`,
                   `Publish version ${version.value.trim()}? Every computer on an older version will see the update notice.`))) return;
    try {
      await post("/api/license/release", { version: version.value.trim(), url: url.value.trim(), notes: notes.value.trim() });
      toast(t(`Versão ${version.value.trim()} publicada`, `Version ${version.value.trim()} published`));
      await paint();
    } catch (e) {
      toast(errText(e));
    }
  };
  const kv = (k: string, val: Node | string) => [el("dt", {}, k), el("dd", {}, val)];
  async function paint() {
    try {
      const d = await api("/api/app/info", { signal: v.signal });
      current.replaceChildren(
        ...kv(t("Publicada", "Published"), d.version ? `${d.version} · ${dateTime(d.published_at)}` : t("nenhuma", "none")),
        ...kv(t("Este computador", "This computer"), el("span", {}, d.local, d.update_available ? " " : null, d.update_available ? tag("warn", t("desatualizado", "out of date")) : null)),
        ...kv(t("Link", "Link"), d.url ? el("a", { href: d.url, target: "_blank", rel: "noopener noreferrer" }, d.url) : "—"),
        ...kv(t("Notas", "Notes"), d.notes ?? "—"));
      if (!version.value) {
        version.value = d.version ?? "";
        url.value = d.url ?? "";
        notes.value = d.notes ?? "";
      }
      v.status({ source: t("servidor de contas PersonalBB", "PersonalBB account server"), badge: "fresh", badgeText: d.version ?? "—" });
    } catch (e) {
      showError(v, e);
    }
  }
  v.body.replaceChildren(el("div", { class: "usr-release" },
    el("p", { class: "acct-p" }, t("A versão publicada aqui aparece como aviso de atualização em todo computador com uma versão anterior, com o link para baixar o instalador.",
                                   "The version published here shows as an update notice on every computer with an older version, with the link to the installer.")),
    current,
    el("div", { class: "acct-form" },
      fieldRow(t("Versão", "Version"), version, t("no formato 1.2.3", "as 1.2.3")),
      fieldRow(t("Link do instalador", "Installer link"), url, t("https:// (página de releases ou o arquivo)", "https:// (releases page or the file)")),
      fieldRow(t("Notas", "Notes"), notes),
      el("div", { class: "acct-actions" }, el("button", { type: "button", class: "acct-btn primary", onclick: publish }, t("Publicar versão", "Publish version"))))));
  await paint();
}
