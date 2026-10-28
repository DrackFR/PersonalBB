// HELP, LAST, IMPORT (manual COTAHIST drop), STATUS.
import { api, post } from "../api";
import { lookup, registry } from "../command";
import { big, date, t } from "../format";
import { history, settings } from "../state";
import { el, loading, showError, table, toast } from "../ui";
import { register } from "../command";
import { fontAvailable, loadFontFile, resetFont, useSystemFont } from "../fonts";

const visible = () => [...registry.values()].filter((d) => !d.name.includes("."));

register({
  name: "HELP",
  title: ["Ajuda", "Help"],
  usage: "HELP [FUNÇÃO]",
  help: ["Catálogo de funções ou ajuda detalhada de uma função.", "Function catalogue or detailed help for one function."],
  render(v) {
    const target = v.ctx.tails[0] && lookup(v.ctx.tails[0]);
    if (target) {
      v.subtitle(target.name);
      v.body.replaceChildren(el("div", { class: "help" },
        el("h3", {}, `${target.name} — ${t(...target.title)}`),
        el("p", {}, el("code", {}, target.usage)),
        el("p", {}, t(...target.help)),
        target.aliases?.length ? el("p", {}, t("Aliases (com :alias on): ", "Aliases (with :alias on): "), el("code", {}, target.aliases.join(", "))) : null,
        el("p", {}, el("button", { class: "chip", onclick: () => v.run("HELP") }, t("← catálogo", "← catalogue")))));
      return;
    }
    v.body.replaceChildren(el("div", { class: "help" },
      el("h3", {}, t("Gramática", "Grammar")),
      el("p", {}, el("code", {}, "[TICKER [EQ|FX|FUT|IDX|FUND|BOND|MACRO]] FUNÇÃO [tails…]"), " · ", el("code", {}, "FUNÇÃO [TICKER] [tails…]"), " · ", el("code", {}, ":lang pt|en  :tz <IANA>  :alias on|off")),
      el("p", {}, t("Ticker sozinho mantém a função do painel (ou DESC). O ticker digitado é enviado aos outros painéis do mesmo grupo (A–F) que não estejam fixados (⊡).",
                    "A bare ticker keeps the panel's function (or DESC). The typed ticker is broadcast to other unpinned panels in the same group (A–F).")),
      el("h3", {}, t("Teclado", "Keyboard")),
      el("p", {}, "Ctrl+K / F2 / " + t("digitar letras", "type letters") + " → " + t("linha de comando", "command line") + " · Tab " + t("completa", "completes") + " · Esc " + t("limpa / volta ao painel", "clears / back to panel") +
        " · Alt+← " + t("voltar", "back") + " · Ctrl+1–4 " + t("painel", "panel") + " · F1 " + t("ajuda", "help") + " · Ctrl+Shift+E " + t("exportar CSV", "export CSV") + " · Ctrl+C " + t("copia tabela (TSV)", "copies table (TSV)")),
      el("p", {}, t("Shell: ", "Shell: "), el("code", {}, "LAYOUT 2x2|1+2|3x1|1 · GROUP A–F · PIN · BACK · CLEAR")),
      el("h3", {}, t("Funções", "Functions")),
      table(visible().map((d) => ({ name: d.name, title: t(...d.title), usage: d.usage })), [
        { key: "name", label: t("Função", "Function"), fmt: (x) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run(`HELP ${x}`); } }, x) },
        { key: "title", label: t("Descrição", "Description") },
        { key: "usage", label: t("Uso", "Usage"), fmt: (x) => el("code", {}, x) },
      ]),
      el("h3", {}, t("Fontes e limites", "Sources and limits")),
      el("p", {}, t("Dados oficiais: CVM (ODbL), BCB SGS. Cotações: brapi (gratuito ≈3 meses) e arquivos COTAHIST da B3 baixados manualmente (IMPORT) — a B3 proíbe coleta automatizada, por isso nada é raspado. FRED requer chave gratuita. 'DEMO3' é uma companhia fictícia de teste (FIXTURE). Não há dados em tempo real, consenso ou preços avaliados.",
                    "Official data: CVM (ODbL), BCB SGS. Prices: brapi (free ≈3 months) and manually downloaded B3 COTAHIST files (IMPORT) — B3 forbids automated collection, so nothing is scraped. FRED needs a free key. 'DEMO3' is a fictional test company (FIXTURE). No real-time data, consensus or evaluated prices."))));
    v.status({ source: "PersonalBB", base: settings.lang === "en" ? "en-US" : "pt-BR" });
  },
});

register({
  name: "LAST",
  title: ["Histórico de comandos", "Command history"],
  usage: "LAST",
  help: ["Últimos comandos executados; clique para repetir.", "Recent commands; click to rerun."],
  render(v) {
    v.body.replaceChildren(history.length
      ? table(history.map((h, i) => ({ i: i + 1, cmd: h })), [{ key: "i", label: "#", num: true }, { key: "cmd", label: t("Comando", "Command") }],
          { onRow: (r) => v.run(r.cmd) })
      : el("div", { class: "empty" }, t("Sem histórico", "No history")));
  },
});

register({
  name: "IMPORT",
  title: ["Importar COTAHIST (manual)", "Import COTAHIST (manual)"],
  usage: "IMPORT",
  help: [
    "Arraste um arquivo COTAHIST_AAAA.ZIP / COTAHIST_DDDMMAAAA.ZIP (ou .TXT) baixado manualmente do site da B3. O arquivo é lido localmente; o mercado à vista (lote padrão) entra como 'B3 COTAHIST (manual)' e tem prioridade nos gráficos.",
    "Drop a COTAHIST_YYYY.ZIP / COTAHIST_DDMMYYYY.ZIP (or .TXT) file downloaded by hand from B3. It is parsed locally; the round-lot cash market is stored as 'B3 COTAHIST (manual)' and takes priority in charts.",
  ],
  render(v) {
    const input = el("input", { type: "file", accept: ".zip,.txt,.ZIP,.TXT", multiple: true, style: { display: "none" } }) as HTMLInputElement;
    const log = el("div");
    const drop = el("div", { class: "drop", tabindex: "0", onclick: () => input.click(), onkeydown: (e: KeyboardEvent) => e.key === "Enter" && input.click() },
      el("div", { style: { fontSize: "15px", marginBottom: "6px" } }, t("Fonte requer download manual — solte o arquivo aqui", "Source requires manual download — drop the file here")),
      el("div", {}, t("ou clique para escolher · ", "or click to choose · "),
        el("a", { href: "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/",
                  target: "_blank", rel: "noopener noreferrer", onclick: (e: Event) => e.stopPropagation() }, t("abrir página da B3", "open B3 page"))));
    const files = async (list: FileList | null) => {
      for (const f of Array.from(list ?? [])) {
        const row = el("div", { class: "note" }, `${f.name}: ${t("importando…", "importing…")} (${big(f.size)} bytes)`);
        log.prepend(row);
        try {
          const r = await post("/api/import/cotahist", await f.arrayBuffer(), { "X-Filename": f.name });
          row.textContent = `${f.name}: ${r.rows} ${t("linhas", "rows")}, ${r.tickers} tickers, ${date(r.first)} → ${date(r.last)}`;
          toast(t("COTAHIST importado", "COTAHIST imported"));
        } catch (e) {
          row.textContent = `${f.name}: ${(e as Error).message}`;
          row.style.borderLeftColor = "var(--down)";
        }
      }
    };
    input.addEventListener("change", () => files(input.files));
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); files(e.dataTransfer?.files ?? null); });
    v.body.replaceChildren(drop, input, log,
      el("div", { class: "note" }, t("A B3 declara que seus dados não podem ser coletados automaticamente; este terminal só lê arquivos que você mesmo baixou.",
                                     "B3 states its data may not be collected automatically; this terminal only reads files you downloaded yourself.")));
    v.status({ source: "B3 COTAHIST (manual)", badge: "manual", badgeText: "Manual" });
  },
});

register({
  name: "FONTS",
  title: ["Fontes e tema", "Fonts and theme"],
  usage: "FONTS",
  help: [
    "Carregue sua própria fonte (.ttf/.otf/.woff/.woff2) ou use uma fonte instalada no Windows. As fontes proprietárias de terminais comerciais não são distribuídas com o app; se você tiver licença e a fonte instalada, informe o nome. O arquivo fica apenas neste computador. Tema: :theme terminal | slate.",
    "Load your own font (.ttf/.otf/.woff/.woff2) or use a font installed on Windows. Commercial terminals' proprietary fonts are not shipped with the app; if you are licensed and have it installed, enter its name. The file stays on this computer only. Theme: :theme terminal | slate.",
  ],
  render(v) {
    const input = el("input", { type: "file", accept: ".ttf,.otf,.woff,.woff2", style: { display: "none" } }) as HTMLInputElement;
    const sysName = el("input", { placeholder: t("ex.: Bloomberg Fixed Unicode, IBM Plex Mono", "e.g. Bloomberg Fixed Unicode, IBM Plex Mono"), class: "wide",
                                  value: settings.fontSource === "system" ? settings.fontName : "" }) as HTMLInputElement;
    const current = () => settings.fontSource === "default" ? t("padrão (monoespaçada do sistema)", "default (system monospace)")
      : `${settings.fontSource === "file" ? t("arquivo", "file") : t("instalada", "installed")}: ${settings.fontName}`;
    const refresh = () => { toast(t("Fonte aplicada", "Font applied")); v.retail(v.ctx.tails); };
    input.addEventListener("change", async () => {
      const f = input.files?.[0];
      if (!f) return;
      try { await loadFontFile(f); refresh(); } catch { toast(t("Arquivo não é uma fonte válida", "Not a valid font file")); }
    });
    const useSys = async () => {
      const name = sysName.value.trim();
      if (name && !fontAvailable(name)) toast(t(`“${name}” não parece instalada — usando fallback`, `“${name}” does not seem installed — using fallback`));
      await useSystemFont(name);
      refresh();
    };
    const sample = el("div", { style: { fontFamily: "var(--mono)", padding: "8px 12px", fontSize: "15px" } },
      el("div", { style: { color: "var(--text-secondary)" } }, "PETR4 BZ Equity  DESC  FIN  CHART"),
      el("div", {}, "R$ 52,79  ", el("span", { class: "up" }, "▲ +1,24%"), "  ", el("span", { class: "down" }, "▼ −0,87%")),
      el("div", { class: "num" }, "0123456789  1.234.567,89  O0 Il1"));
    v.body.replaceChildren(
      el("dl", { class: "kv" }, el("dt", {}, t("Fonte atual", "Current font")), el("dd", {}, current()),
        el("dt", {}, t("Tema", "Theme")), el("dd", {}, settings.theme)),
      sample,
      el("div", { class: "form" },
        el("button", { class: "btn primary", onclick: () => input.click() }, t("Carregar arquivo de fonte…", "Load font file…")), input,
        el("label", { style: { flex: "1" } }, t("ou nome de fonte instalada", "or installed font name"), sysName),
        el("button", { class: "btn", onclick: useSys }, t("Usar", "Use")),
        el("button", { class: "btn", onclick: async () => { await resetFont(); refresh(); } }, t("Restaurar padrão", "Reset"))),
      el("div", { class: "form" },
        ...(["terminal", "slate"] as const).map((th) => el("button", { class: `chip ${settings.theme === th ? "on" : ""}`, onclick: () => v.run(`:theme ${th}`) }, th))),
      el("div", { class: "note" }, t("Arquivos de fonte comerciais costumam ter licença restrita: carregue apenas fontes que você tem direito de usar.",
                                     "Commercial font files are usually restrictively licensed: load only fonts you are entitled to use.")));
    v.status({ source: t("preferências locais", "local preferences"), badge: "manual", badgeText: "local" });
  },
});

register({
  name: "STATUS",
  title: ["Estado do worker", "Worker status"],
  usage: "STATUS",
  help: ["Modo, diretórios, uso do cache bruto (teto 20 GiB) e contagem de registros.", "Mode, directories, raw cache usage (20 GiB cap) and row counts."],
  async render(v) {
    loading(v, "worker");
    try {
      const s = await api("/api/status", { signal: v.signal });
      const kv = (k: string, val: string) => [el("dt", {}, k), el("dd", {}, val)];
      v.body.replaceChildren(el("dl", { class: "kv" },
        ...kv(t("Modo", "Mode"), s.mode),
        ...kv(t("Dados (cache imutável)", "Data (immutable cache)"), s.data_dir),
        ...kv(t("Estado (sqlite)", "State (sqlite)"), s.state_dir),
        ...kv(t("Cache bruto", "Raw cache"), `${big(s.raw_cache.bytes)}B · ${s.raw_cache.files} ${t("arquivos", "files")} · ${t("teto", "cap")} ${big(s.raw_cache.limit_bytes)}B`),
        ...kv(t("Cadastro", "Registry"), s.universe.tickers + (s.universe.error ? ` (${s.universe.error})` : "")),
        ...Object.entries(s.counts).flatMap(([k, n]) => kv(k, String(n)))));
      v.status({ source: "worker", badge: "fresh", badgeText: "ok" });
    } catch (e) {
      showError(v, e);
    }
  },
});
