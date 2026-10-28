// USERS: account administration for installed copies (administrators only; the server checks the role).
// Create a user (a random personal key is generated and shown once), reset a key, disable an account and
// free a computer slot. Keys are stored only as hashes on the server.
import { api, post } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { el, emptyState, loading, showError, table, toast, type Col } from "../ui";

function keyBox(username: string, key: string): HTMLElement {
  return el("div", { class: "covchip", style: { display: "block", padding: "8px", margin: "6px 8px", borderColor: "var(--accent)" } },
    el("div", {}, t(`Chave pessoal de ${username} (mostrada só agora — envie por um canal privado):`,
                    `Personal key for ${username} (shown only now — send it privately):`)),
    el("div", { style: { fontFamily: "var(--mono)", fontSize: "16px", color: "var(--field-bg)", margin: "6px 0", userSelect: "all" } }, key),
    el("button", { class: "btn", onclick: () => navigator.clipboard?.writeText(`${username}\n${key}`).then(() => toast(t("Usuário e chave copiados", "Login and key copied"))) },
      t("Copiar usuário e chave", "Copy login and key")));
}

register({
  name: "USERS",
  title: ["Usuários e chaves", "Users and keys"],
  usage: "USERS",
  help: [
    "Administração das contas do PersonalBB instalado: crie um usuário (a chave pessoal XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX é gerada ao acaso e mostrada uma única vez), gere uma nova chave (a antiga deixa de valer em todos os computadores), desative uma conta ou libere um computador. Só administradores. Cada usuário cadastra as próprias chaves de API (brapi, Anthropic…) em SOURCES no próprio computador.",
    "Account administration for installed PersonalBB copies: create a user (the personal key XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX is generated at random and shown once), issue a new key (the old one stops working on every computer), disable an account or free a computer. Administrators only. Each user saves their own API keys (brapi, Anthropic…) in SOURCES on their own computer.",
  ],
  async render(v) {
    loading(v, t("servidor de contas", "account server"));
    const out = el("div");
    const name = el("input", { placeholder: t("usuário (3–32)", "login (3–32)"), style: { width: "130px" } }) as HTMLInputElement;
    const display = el("input", { placeholder: t("nome para exibição", "display name"), style: { width: "150px" } }) as HTMLInputElement;
    const role = el("select", {}, el("option", { value: "user" }, t("usuário", "user")), el("option", { value: "admin" }, "admin")) as HTMLSelectElement;
    const devices = el("input", { type: "number", min: "1", max: "20", value: "2", style: { width: "48px" }, title: t("Computadores permitidos", "Computers allowed") }) as HTMLInputElement;
    const note = el("input", { placeholder: t("nota (opcional)", "note (optional)"), style: { width: "160px" } }) as HTMLInputElement;
    const create = async () => {
      try {
        const r = await post("/api/license/users", { username: name.value.trim(), display_name: display.value.trim() || undefined,
                                                      role: role.value, max_devices: Number(devices.value), note: note.value.trim() || undefined });
        out.replaceChildren(keyBox(r.username, r.new_key));
        name.value = display.value = note.value = "";
        void paint();
      } catch (e) {
        toast(String((e as Error).message));
      }
    };
    v.tool.replaceChildren(name, display, role, el("span", { class: "muted" }, t(" PCs ", " PCs ")), devices, note,
      el("button", { class: "btn primary", onclick: create }, t("Criar usuário", "Create user")));
    const list = el("div");
    v.body.replaceChildren(out, list);

    async function act(path: string, body: unknown, confirmText?: string) {
      if (confirmText && !confirm(confirmText)) return;
      try {
        const r = await post(path, body);
        if (r?.new_key) out.replaceChildren(keyBox(r.username, r.new_key));
        void paint();
      } catch (e) {
        toast(String((e as Error).message));
      }
    }

    async function paint() {
      try {
        const d = await api("/api/license/users", { signal: v.signal });
        if (!d.items.length) return emptyState(v, "Nenhum usuário.", "No users.");
        const cols: Col<any>[] = [
          { key: "username", label: t("Usuário", "Login") },
          { key: "display_name", label: t("Nome", "Name") },
          { key: "role", label: t("Papel", "Role") },
          { key: "disabled", label: t("Situação", "Status"), fmt: (x) => (x ? t("desativado", "disabled") : t("ativo", "active")), cls: (x) => (x ? "down" : "up") },
          { key: "key_hint", label: t("Chave", "Key"), fmt: (x) => `…${x}`, title: () => t("Últimos 4 caracteres da chave atual", "Last 4 characters of the current key") },
          { key: "devices", label: t("Computadores", "Computers"), raw: (r) => r.devices.filter((d: any) => !d.revoked).length,
            fmt: (_, r) => el("span", {}, ...r.devices.filter((d: any) => !d.revoked).map((d: any) =>
              el("span", { class: "covchip", title: `${d.device} · ${t("último acesso", "last seen")} ${dateTime(d.last_seen)}` },
                `${d.label ?? d.device} `,
                el("a", { href: "#", title: t("Liberar este computador", "Free this computer"), onclick: (e: Event) => { e.preventDefault();
                  act(`/api/license/users/${r.username}/revoke`, { device: d.device }, t(`Desconectar ${r.username} de ${d.label ?? d.device}?`, `Sign ${r.username} out of ${d.label ?? d.device}?`)); } }, "×"))),
              el("span", { class: "muted" }, ` / ${r.max_devices}`)) },
          { key: "created_at", label: t("Criado", "Created"), fmt: dateTime },
          { key: "note", label: t("Nota", "Note") },
          { key: "act", label: "", raw: () => null, fmt: (_, r) => el("span", { style: { display: "inline-flex", gap: "4px" } },
              el("button", { class: "chip", onclick: () => act(`/api/license/users/${r.username}/reset`, {},
                t(`Gerar nova chave para ${r.username}? A atual deixa de funcionar em todos os computadores.`, `Issue a new key for ${r.username}? The current one stops working on every computer.`)) },
                t("Nova chave", "New key")),
              el("button", { class: "chip", onclick: () => act(`/api/license/users/${r.username}/disable`, { disabled: !r.disabled },
                r.disabled ? undefined : t(`Desativar ${r.username}?`, `Disable ${r.username}?`)) },
                r.disabled ? t("Ativar", "Enable") : t("Desativar", "Disable"))) },
        ];
        list.replaceChildren(table(d.items, cols, { sortable: true }));
        v.status({ source: t("servidor de contas PersonalBB", "PersonalBB account server"), ingested: d.at, badge: "fresh",
                   badgeText: `${d.items.length} ${t("usuários", "users")}` });
      } catch (e) {
        showError(v, e);
      }
    }
    await paint();
  },
});
