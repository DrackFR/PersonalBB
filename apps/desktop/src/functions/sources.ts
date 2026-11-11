// SOURCES: every data connector with its status, key (stored in the account vault — end-to-end encrypted in the
// accounts database — or on this computer: Windows Credential Manager / macOS Keychain; never shown back), live test
// and terms. The "Conta e cofre" block on top signs in (username + password, or the old personal key as the
// password), unlocks the vault and sends this computer's keys to it.
import { passwordField, refusalText, type AuthResult } from "../account";
import { api, post } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { el, loading, showError, toast } from "../ui";

const ORIGIN: Record<string, [string, string]> = { account: ["conta", "account"], credential: ["este computador", "this computer"], env: ["ambiente", "env"] };

const STATE: Record<string, [string, string, string]> = {
  ok: ["up", "OK", "OK"],
  idle: ["muted", "sem chamadas ainda", "no calls yet"],
  needs_key: ["lbl", "precisa de chave", "needs key"],
  error: ["down", "erro", "error"],
  manual: ["muted", "manual", "manual"],
};

register({
  name: "SOURCES",
  title: ["Fontes de dados", "Data sources"],
  aliases: ["CONNECT"],
  usage: "SOURCES",
  help: [
    "Conectores de dados: Brasil (CVM, BCB, brapi, B3), EUA (FRED, SEC EDGAR, Tiingo, Finnhub), cripto (Coinbase, Binance) e global (Anthropic para a IA, adsb.lol/OpenSky para aeronaves, AISStream para navios). Cole a chave no campo laranja e Salvar — ela vai para o Gerenciador de Credenciais do Windows (criptografada por usuário) e nunca volta para a tela. 'Testar' faz uma chamada real. Chaves definidas com setx também são reconhecidas ('env').",
    "Data connectors: Brazil (CVM, BCB, brapi, B3), US (FRED, SEC EDGAR, Tiingo, Finnhub), crypto (Coinbase, Binance) and global (Anthropic for AI, adsb.lol/OpenSky for aircraft, AISStream for vessels). Paste the key in the orange field and Save — it goes to Windows Credential Manager (encrypted per user) and is never shown again. 'Test' makes a real call. Keys set with setx are also recognised ('env').",
  ],
  async render(v) {
    loading(v, "worker");
    let vs: any = null; // /api/vault/status (null when the worker predates the vault)
    try {
      let d: any;
      [d, vs] = await Promise.all([api("/api/connectors", { signal: v.signal }),
                                         api("/api/vault/status", { signal: v.signal }).catch(() => null)]);
      const label: Record<string, [string, string]> = { BR: ["Brasil", "Brazil"], US: ["Estados Unidos", "United States"], CRYPTO: ["Cripto", "Crypto"],
                                                        MACRO: ["Macro global (Banco Mundial, DBnomics, Eurostat, OCDE, BIS)", "Global macro (World Bank, DBnomics, Eurostat, OECD, BIS)"],
                                                        GLOBAL: ["Global (mercados, IA, aeronaves, navios)", "Global (markets, AI, aircraft, vessels)"] };
      // Known regions first, then any other region a connector declares, so no connector is ever left off the page.
      const regions = [...new Set(["BR", "US", "MACRO", "CRYPTO", "GLOBAL", ...d.connectors.map((x: any) => x.region)])];
      const body = el("div");
      if (vs) body.append(vaultBox(vs));
      for (const r of regions) {
        const cs = d.connectors.filter((x: any) => x.region === r);
        if (!cs.length) continue;
        body.append(el("div", { class: "sect" }, label[r] ? t(...label[r]) : r));
        for (const c of cs) body.append(row(c));
      }
      body.append(el("div", { class: "note" }, t(
        "Com o cofre ativo, as chaves ficam na sua conta, cifradas neste computador antes de sair (nem o administrador consegue lê-las), e valem em qualquer computador onde você entrar. Sem cofre, ficam neste computador (Gerenciador de Credenciais do Windows / Keychain do macOS, alvo PersonalBB/<NOME>) ou em variáveis de ambiente. Nada é gravado no repositório. Para remover, salve o campo vazio.",
        "With the vault active, keys live in your account, encrypted on this computer before they leave (not even the administrator can read them), and work on any computer you sign in to. Without it, they stay on this computer (Windows Credential Manager / macOS Keychain, target PersonalBB/<NAME>) or in environment variables. Nothing is written to the repository. To remove, save an empty field.")));
      v.body.replaceChildren(body);
      // Optional Python packs (lazy: packs.ts and its CSS load only here, and nothing when the worker predates /api/packs).
      void import("../packs").then(async (m) => {
        const sec = await m.packsSection(() => v.retail(v.ctx.tails), v.signal);
        if (sec && !v.signal.aborted && body.isConnected) body.append(sec);
      }).catch(() => undefined);
      v.status({ source: "worker", badge: "fresh", badgeText: `${d.connectors.filter((c: any) => c.state === "ok").length} OK` });
    } catch (e) {
      showError(v, e);
    }

    /** Account vault: sign in / unlock, status, send this computer's keys, reset after a password reset. */
    function vaultBox(s: any): HTMLElement {
      const box = el("div", { class: "vault-box", style: { padding: "6px 8px 8px", borderBottom: "1px solid var(--border)" } });
      const head = el("div", { class: "sect" }, t("Conta e cofre de chaves", "Account and key vault"));
      const run = async (fn: () => Promise<any>, ok: string) => {
        try {
          await fn();
          toast(ok);
          v.retail(v.ctx.tails);
        } catch (e) {
          toast(String((e as Error).message));
        }
      };
      if (!s.signed_in || !s.unlocked) {
        const user = el("input", { type: "text", class: "acct-in", autocomplete: "username", spellcheck: "false", style: { width: "160px" },
                                   placeholder: t("usuário", "username"), "aria-label": t("Usuário", "Username") }) as HTMLInputElement;
        user.value = s.username ?? "";
        const pw = passwordField({ autocomplete: "current-password", label: t("Senha", "Password") });
        pw.input.placeholder = t("senha (ou chave pessoal)", "password (or personal key)");
        pw.root.style.width = "260px";
        const unlock = async () => {
          const r = await post<AuthResult>("/api/vault/unlock", { username: user.value.trim(), password: pw.input.value });
          if (!r.ok) throw new Error(refusalText(r));
        };
        const go = () => run(unlock, t("Cofre desbloqueado neste computador", "Vault unlocked on this computer"));
        pw.input.addEventListener("keydown", (e) => e.key === "Enter" && go());
        box.append(head, el("div", { class: "muted", style: { margin: "2px 0 6px" } }, s.signed_in
          ? t("Digite sua senha uma vez para desbloquear o cofre neste computador (a senha não fica guardada; só a chave derivada do cofre).",
              "Type your password once to unlock the vault on this computer (the password is not stored; only the derived vault key).")
          : t("Entre na sua conta para usar as chaves salvas nela em qualquer computador.", "Sign in to your account to use its saved keys on any computer.")),
          el("div", { style: { display: "flex", gap: "6px", alignItems: "flex-start", flexWrap: "wrap" } },
            user, pw.root, el("button", { class: "btn primary", onclick: go }, s.signed_in ? t("Desbloquear", "Unlock") : t("Entrar", "Sign in"))));
        return box;
      }
      if (s.mismatch) {
        box.append(head, el("div", { class: "down", style: { margin: "2px 0 6px" } }, t(
          "O cofre da conta foi cifrado com outra senha (o administrador gerou uma senha temporária). As chaves antigas não podem ser lidas: redefina o cofre e salve as chaves de novo.",
          "The account vault was encrypted with another password (the administrator issued a temporary one). The old keys cannot be read: reset the vault and save the keys again.")),
          el("div", { class: "muted", style: { margin: "0 0 6px" } }, t(
            "Antes de redefinir: se você trocou a senha em outro computador, saia e entre de novo aqui — isso basta. Redefinir apaga as chaves da conta em todos os computadores.",
            "Before resetting: if you changed the password on another computer, sign out and in again here — that is enough. Resetting deletes the account's keys on every computer.")),
          el("button", { class: "btn", onclick: () => confirm(t("Apagar todas as chaves do cofre da conta?", "Delete every key in the account vault?"))
                                                     && run(() => post("/api/vault/reset", {}), t("Cofre redefinido", "Vault reset")) },
             t("Redefinir cofre", "Reset vault")));
        return box;
      }
      const pending = (s.local ?? []).filter((x: any) => !x.in_vault);
      // Items that do not open although the vault key is right (damaged, or written by a newer version): the rest works.
      const unreadable: string[] = s.unreadable ?? [];
      const unreadNote = !unreadable.length ? [] : [el("div", { class: "down", style: { margin: "2px 0 6px" } }, t(
        `Não foi possível ler no cofre: ${unreadable.join(", ")}. As outras chaves funcionam; salve essas de novo (ou atualize o PersonalBB, se foram gravadas por uma versão mais nova). Não é preciso redefinir o cofre.`,
        `Could not read from the vault: ${unreadable.join(", ")}. The other keys work; save these again (or update PersonalBB if a newer version wrote them). No need to reset the vault.`))];
      const del = el("input", { type: "checkbox" }) as HTMLInputElement;
      box.append(head, ...unreadNote,
        el("div", { style: { margin: "2px 0 6px" } },
          el("span", { class: "up" }, `● ${t("Cofre ativo", "Vault active")}`), ` · ${s.username} · `,
          s.names.length ? `${s.names.length} ${t("chaves na conta", "keys in the account")}: ${s.names.join(", ")}` : t("nenhuma chave na conta ainda", "no keys in the account yet"),
          s.error ? el("span", { class: "down" }, ` · ${s.error}`) : null),
        ...(pending.length ? [
          el("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" } },
              el("span", {}, `${t("Neste computador e ainda fora da conta", "On this computer and not yet in the account")}: ${pending.map((x: any) => x.name).join(", ")}`),
              el("button", { class: "btn primary", onclick: () => run(() => post("/api/vault/migrate", { delete_local: del.checked }),
                                                                    t("Chaves enviadas para a conta", "Keys sent to the account")) },
                 t(`Enviar ${pending.length} para a conta`, `Send ${pending.length} to the account`)),
              el("label", { class: "muted" }, del, t(" apagar as cópias deste computador depois", " delete this computer's copies afterwards")))] : []));
      return box;
    }

    function row(c: any): HTMLElement {
      const [cls, pt, en] = STATE[c.state] ?? ["muted", c.state, c.state];
      const out = el("span", { class: "muted", style: { marginLeft: "8px" } });
      const test = async () => {
        out.textContent = t("testando…", "testing…");
        out.className = "muted";
        try {
          const r = await post(`/api/connectors/${c.id}/test`, {});
          out.textContent = r.message;
          out.className = r.ok ? "up" : "down";
        } catch (e) {
          out.textContent = String((e as Error).message);
          out.className = "down";
        }
      };
      // One input per secret: the connector's own key plus any extra ones (e.g. OpenSky's OAuth client id/secret).
      const keyInput = (k: { secret: string; plain?: boolean; hint?: string; key_origin?: string | null }) => {
        const input = el("input", {
          type: k.plain ? "text" : "password", autocomplete: "off", spellcheck: "false", style: { width: "260px" },
          placeholder: k.key_origin ? t(`definida (${ORIGIN[k.key_origin]?.[0] ?? k.key_origin}) — digite para trocar`,
                                        `set (${ORIGIN[k.key_origin]?.[1] ?? k.key_origin}) — type to replace`) : k.hint ?? k.secret,
        }) as HTMLInputElement;
        const saveKey = async () => {
          try {
            await post(`/api/connectors/${c.id}/key`, { value: input.value, secret: k.secret });
            input.value = "";
            toast(vs?.signed_in && vs?.unlocked && !vs?.mismatch ? t("Chave salva no cofre da conta", "Key saved to the account vault")
                                                                 : t("Chave salva neste computador", "Key saved on this computer"));
            v.retail(v.ctx.tails);
          } catch (e) {
            toast(String((e as Error).message));
          }
        };
        input.addEventListener("keydown", (e) => e.key === "Enter" && saveKey());
        return el("span", { style: { display: "inline-flex", gap: "4px", alignItems: "center" } },
          el("span", { class: "muted" }, k.secret), input, el("button", { class: "btn", onclick: saveKey }, t("Salvar", "Save")));
      };
      const keyBox = c.secret
        ? el("span", { style: { display: "inline-flex", gap: "10px", flexWrap: "wrap" } },
            keyInput(c), ...(c.extra ?? []).map((x: any) => keyInput(x)))
        : null;
      const st = c.stats ?? {};
      return el("div", { style: { padding: "4px 8px", borderBottom: "1px solid var(--border)" } },
        el("div", { style: { display: "flex", gap: "10px", alignItems: "baseline", flexWrap: "wrap" } },
          el("span", { class: "lbl", style: { minWidth: "170px", fontWeight: "600" } }, c.name),
          el("span", { class: cls, style: { minWidth: "120px" } }, `● ${t(pt, en)}`),
          el("span", { style: { flex: "1" } }, c.kinds),
          el("a", { href: c.url, target: "_blank", rel: "noopener noreferrer" }, c.secret ? t("obter chave »", "get key »") : t("site »", "site »"))),
        el("div", { style: { display: "flex", gap: "10px", alignItems: "center", flexWrap: "wrap", marginTop: "2px", fontSize: "11.5px" } },
          keyBox,
          el("button", { class: "btn primary", onclick: test }, t("Testar", "Test")),
          el("span", { class: "muted" }, `${t("licença", "licence")}: ${c.licence}`),
          st.calls ? el("span", { class: "muted" }, `${st.calls} ${t("chamadas", "calls")} · ${st.errors} ${t("erros", "errors")}${st.last_ok ? ` · OK ${dateTime(st.last_ok)}` : ""}`) : null,
          st.rows != null ? el("span", { class: "muted" }, `${st.rows} ${t("linhas importadas", "rows imported")}`) : null,
          st.last_error && c.state === "error" ? el("span", { class: "down" }, st.last_error) : null,
          out));
    }
  },
});
