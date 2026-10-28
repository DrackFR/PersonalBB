// SOURCES: every data connector with its status, key (stored in Windows
// Credential Manager by the worker — never shown back), live test and terms.
import { api, post } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { el, loading, showError, toast } from "../ui";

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
    try {
      const d = await api("/api/connectors", { signal: v.signal });
      const label: Record<string, [string, string]> = { BR: ["Brasil", "Brazil"], US: ["Estados Unidos", "United States"], CRYPTO: ["Cripto", "Crypto"],
                                                        GLOBAL: ["Global (IA, aeronaves, navios)", "Global (AI, aircraft, vessels)"] };
      // Known regions first, then any other region a connector declares, so no connector is ever left off the page.
      const regions = [...new Set(["BR", "US", "CRYPTO", "GLOBAL", ...d.connectors.map((x: any) => x.region)])];
      const body = el("div");
      for (const r of regions) {
        const cs = d.connectors.filter((x: any) => x.region === r);
        if (!cs.length) continue;
        body.append(el("div", { class: "sect" }, label[r] ? t(...label[r]) : r));
        for (const c of cs) body.append(row(c));
      }
      body.append(el("div", { class: "note" }, t(
        "Chaves ficam no Gerenciador de Credenciais do Windows (alvo PersonalBB/<NOME>) ou em variáveis de ambiente. Nada é gravado no repositório nem no banco local. Para remover, salve o campo vazio.",
        "Keys live in Windows Credential Manager (target PersonalBB/<NAME>) or environment variables. Nothing is written to the repository or the local database. To remove, save an empty field.")));
      v.body.replaceChildren(body);
      v.status({ source: "worker", badge: "fresh", badgeText: `${d.connectors.filter((c: any) => c.state === "ok").length} OK` });
    } catch (e) {
      showError(v, e);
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
          placeholder: k.key_origin ? t(`definida (${k.key_origin}) — digite para trocar`, `set (${k.key_origin}) — type to replace`) : k.hint ?? k.secret,
        }) as HTMLInputElement;
        const saveKey = async () => {
          try {
            await post(`/api/connectors/${c.id}/key`, { value: input.value, secret: k.secret });
            input.value = "";
            toast(t("Chave salva no Gerenciador de Credenciais", "Key saved to Credential Manager"));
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
      return el("div", { style: { padding: "4px 8px", borderBottom: "1px solid #1a1a1a" } },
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
