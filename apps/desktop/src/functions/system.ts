// HELP, LAST, IMPORT (manual COTAHIST drop), STATUS.
import { api, post } from "../api";
import { loadHelp, lookup, registry } from "../command";
import { big, date, t } from "../format";
import { history, settings } from "../state";
import { el, loading, showError, table, toast } from "../ui";
import { register } from "../command";
import "./system.css";
import { applyBodyToAll, fontAvailable, loadFontFile, resetAllFonts, resetFont, roleFont, useSystemFont, type FontRole } from "../fonts";

/** Theme label for FONTS (the :theme values are "dark" / "light"). */
const themeName = (th: "dark" | "light") => (th === "light" ? t("Claro", "Light") : t("Escuro", "Dark"));

const visible = () => [...registry.values()].filter((d) => !d.name.includes("."));

register({
  name: "HELP",
  title: ["Ajuda", "Help"],
  usage: "HELP [FUNÇÃO]",
  help: ["Catálogo de funções ou ajuda detalhada de uma função.", "Function catalogue or detailed help for one function."],
  async render(v) {
    let target = v.ctx.tails[0] && lookup(v.ctx.tails[0]);
    if (target) {
      // The boot registry has only the first sentence of the help of functions not loaded yet: fetch the full texts
      // (one small chunk, once); if that fails the first sentence is shown.
      await loadHelp().catch((e: unknown) => console.warn(e));
      if (v.signal.aborted) return;
      target = lookup(target.name) ?? target;
      v.subtitle(target.name);
      v.body.replaceChildren(el("div", { class: "help sys" },
        el("h3", {}, `${target.name} — ${t(...target.title)}`),
        el("p", {}, el("code", {}, target.usage)),
        el("p", {}, t(...target.help)),
        target.aliases?.length ? el("p", {}, t("Aliases (com :alias on): ", "Aliases (with :alias on): "), el("code", {}, target.aliases.join(", "))) : null,
        el("p", {}, el("button", { class: "btn sm", onclick: () => v.run("HELP") }, t("← catálogo", "← catalogue")))));
      return;
    }
    v.body.replaceChildren(el("div", { class: "help sys" },
      el("h3", {}, t("Gramática", "Grammar")),
      el("p", {}, el("code", {}, "[TICKER [EQ|FX|FUT|IDX|FUND|BOND|MACRO]] FUNÇÃO [tails…]"), " · ", el("code", {}, "FUNÇÃO [TICKER] [tails…]"), " · ", el("code", {}, ":lang pt|en  :tz <IANA>  :alias on|off  :snap on|off")),
      el("p", {}, t("Ticker sozinho mantém a função do painel (ou DESC). O ticker digitado é enviado aos outros painéis do mesmo grupo (A–F) que não estejam fixados (⊡).",
                    "A bare ticker keeps the panel's function (or DESC). The typed ticker is broadcast to other unpinned panels in the same group (A–F).")),
      el("h3", {}, t("Teclado", "Keyboard")),
      el("p", {}, "Ctrl+K / F2 / " + t("digitar letras", "type letters") + " → " + t("linha de comando", "command line") + " · Tab " + t("completa", "completes") + " · Esc " + t("limpa / volta ao painel", "clears / back to panel") +
        " · Alt+← " + t("voltar", "back") + " · Ctrl+1–9 " + t("painel", "panel") + " · F1 " + t("ajuda", "help") + " · Ctrl+Shift+E " + t("exportar CSV", "export CSV") + " · Ctrl+C " + t("copia tabela (TSV)", "copies table (TSV)") +
        " · Ctrl+" + t("roda", "wheel") + " / Ctrl+= / Ctrl+- / Ctrl+0 " + t("zoom do painel", "panel zoom")),
      el("p", {}, t("Teclas de função: depois do ticker, F8 Equity, F10 Index, F11 Curncy e F12 Comdty acrescentam o setor (PETR4 EQUITY, IBOV INDEX, USDBRL CURNCY, BRENT CMDTY) e F9 Govt leva ao BOND; Enter executa. Com a linha vazia abrem o panorama do mercado: MOST, CURVE BR, WEI, CROSS e GLCO.",
                    "Function keys: after a ticker, F8 Equity, F10 Index, F11 Curncy and F12 Comdty add the sector (PETR4 EQUITY, IBOV INDEX, USDBRL CURNCY, BRENT CMDTY) and F9 Govt goes to BOND; Enter runs it. On an empty line they open the market overview: MOST, CURVE BR, WEI, CROSS and GLCO.")),
      el("p", {}, t("Shell: ", "Shell: "), el("code", {}, "LAYOUT 2x2|1+2|3x1|1|AUTO|CASCADE · FLOAT · GROUP A–F · PIN · BACK · CLEAR")),
      el("h3", {}, t("Janelas", "Windows")),
      el("p", {}, t("Cada painel é uma janela livre: arraste pelo cabeçalho, redimensione por qualquer borda ou canto, sobreponha; o clique traz para a frente. Com o encaixe ligado (",
                    "Every panel is a free window: drag it by its header, resize it from any edge or corner, overlap them; a click brings one to the front. With snapping on ("),
        el("code", {}, ":snap on"),
        t(" ou menu do workspace), arraste até uma borda (metade) ou canto (quarto) para encaixar — as janelas encaixadas se reorganizam juntas, a borda entre elas redimensiona as duas, e arrastar uma para fora a solta. Shift ao arrastar: encaixa ao lado de um painel encaixado (bordas) ou troca os dois (meio). Esc cancela.",
          " or the workspace menu), drag to a side (half) or corner (quarter) to snap — snapped windows re-arrange together, the border between two resizes both, and dragging one away frees it. Shift while dragging: snap beside a snapped panel (edges) or swap the two (middle). Esc cancels.")),
      el("p", {}, t("Abas: o + abre uma aba no painel; arraste uma aba para reordenar, para outro painel (ela muda de painel), para a área de trabalho vazia (vira um painel) ou para fora da janela do app (vira uma janela própria); duplo clique renomeia, botão do meio fecha, botão direito tem o resto. Ativos: botão direito em qualquer ticker (W, notícias, cabeçalho do painel…) abre as funções dele; arraste-o para outro painel para carregá-lo ali. Workspaces guardam também as janelas destacadas e o lugar delas em cada monitor; no app instalado, as janelas voltam onde estavam ao reabrir. Janelas independentes (estilo Bloomberg; menu do workspace ou :windows on): cada painel vira uma janela própria, que você espalha pelos monitores, e esta janela vira uma barra fina com a linha de comando — o comando vai para a última janela usada (sem nenhuma, abre uma nova), Ctrl+T abre outra janela e Ctrl+1–9 traz a n-ésima para a frente; desligar traz todas de volta como painéis.",
                    "Tabs: + opens a tab in the panel; drag a tab to reorder, onto another panel (it moves there), onto the empty desktop (it becomes a panel) or out of the app window (a window of its own); double-click renames, middle-click closes, right-click has the rest. Securities: right-click any ticker (W, news, the panel header…) for its functions; drag it onto another panel to load it there. Workspaces also keep the popped-out windows and their place on each monitor; in the installed app the windows come back where they were when it reopens. Independent windows (Bloomberg style; workspace menu or :windows on): every panel becomes a window of its own, to spread over the monitors, and this window becomes a thin bar with the command line — commands go to the window used last (with none, a new one opens), Ctrl+T opens another window and Ctrl+1–9 brings the n-th to the front; turning it off brings them all back as panels.")),
      el("h3", {}, t("Funções", "Functions")),
      el("div", { class: "cmd-list", role: "list" }, ...visible().map((d) =>
        el("a", { href: "#", class: "cmd-row", role: "listitem", onclick: (e: Event) => { e.preventDefault(); v.run(`HELP ${d.name}`); } },
          el("span", { class: "mn" }, d.name), el("span", { class: "tt" }, t(...d.title)), el("span", { class: "us", title: d.usage }, d.usage)))),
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
      el("div", { class: "drop-t" }, t("Fonte requer download manual — solte o arquivo aqui", "Source requires manual download — drop the file here")),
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
          row.className = "note warn";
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
    "Uma fonte por tipo de texto: texto padrão (corpo, tabelas, notícias, rótulos), cabeçalhos (barras de título, cabeçalhos de tabela, menus, seções), números (células numéricas, preços, blocos do GD, GMM, horas do CLOCK), linha de comando e campos, e monoespaçada (SQL do QL, códigos, chaves). Para cada um, use uma fonte instalada no Windows (nome + Usar) ou carregue um arquivo (.ttf/.otf/.woff/.woff2); Padrão volta à fonte do tema — os outros tipos seguem o texto padrão enquanto estiverem em Padrão (Aplicar a todos faz isso de uma vez). As fontes proprietárias de terminais comerciais não são distribuídas com o app; se você tiver licença e a fonte instalada, informe o nome. Os arquivos ficam apenas neste computador. Tema: :theme dark | light (escuro, claro); o botão da lua na barra de cima alterna escuro ↔ claro.",
    "One font per kind of text: default text (body, tables, news, labels), headers (title bars, table headers, menus, sections), numbers (numeric cells, prices, GD tiles, GMM, CLOCK times), command line & fields, and fixed (QL SQL, code, keys). For each, use a font installed on Windows (name + Use) or load a file (.ttf/.otf/.woff/.woff2); Default goes back to the theme font — the other kinds follow default text while on Default (Apply to all does that in one go). Commercial terminals' proprietary fonts are not shipped with the app; if you are licensed and have it installed, enter its name. Files stay on this computer only. Theme: :theme dark | light; the moon button in the top bar toggles dark ↔ light.",
  ],
  render(v) {
    // Every font change re-renders this screen (and the chart panels) through the FONTS_CHANGED event (main.ts).
    const refresh = (quiet = false) => { if (!quiet) toast(t("Fonte aplicada", "Font applied")); };
    const describe = (role: FontRole) => {
      const c = roleFont(role);
      if (c.source === "default") {
        if (role === "body") return t("padrão do tema", "theme default");
        if (role === "fixed") return t("padrão (segue o texto padrão; sem ele, monoespaçada do tema)", "default (follows default text; otherwise the theme's monospace)");
        return t("padrão (igual ao texto padrão)", "default (same as default text)");
      }
      return `${c.source === "file" ? t("arquivo", "file") : t("instalada", "installed")}: ${c.name}`;
    };
    const roles: { role: FontRole; label: string; stack: string; sample: string }[] = [
      { role: "body", label: t("Texto padrão", "Default text"), stack: "var(--sans)",
        sample: t("Petrobras PN · Notícias, tabelas e rótulos", "Petrobras PN · News, tables and labels") },
      { role: "head", label: t("Cabeçalhos", "Headers"), stack: "var(--stack-head)",
        sample: t("PETR4 BZ Equity · Gráfico de preços", "PETR4 BZ Equity · Price chart") },
      { role: "num", label: t("Números", "Numbers"), stack: "var(--stack-num)", sample: "52,20  +1,24%  1.234.567,89  0O 1lI" },
      { role: "cmd", label: t("Linha de comando e campos", "Command line & fields"), stack: "var(--stack-cmd)", sample: "PETR4 CHART YTD VS CDI.IDX" },
      { role: "fixed", label: t("Monoespaçada", "Fixed"), stack: "var(--fixed)", sample: "SELECT ticker, close FROM price_bar" },
    ];
    const row = ({ role, label, stack, sample }: (typeof roles)[number]) => {
      const c = roleFont(role);
      const file = el("input", { type: "file", accept: ".ttf,.otf,.woff,.woff2", style: { display: "none" } }) as HTMLInputElement;
      file.addEventListener("change", async () => {
        const f = file.files?.[0];
        if (!f) return;
        try { await loadFontFile(role, f); refresh(); } catch { toast(t("Arquivo não é uma fonte válida", "Not a valid font file")); }
      });
      const sysName = el("input", { class: "field", placeholder: t("fonte instalada, ex.: Segoe UI, Consolas", "installed font, e.g. Segoe UI, Consolas"),
                                    "aria-label": t("Fonte instalada", "Installed font"), value: c.source === "system" ? c.name : "" }) as HTMLInputElement;
      const useSys = async () => {
        const name = sysName.value.trim();
        // An empty field is not a reset (that is "Padrão"): it would also delete an uploaded file.
        if (!name) return toast(t("Digite o nome de uma fonte instalada", "Type the name of an installed font"));
        const missing = !fontAvailable(name);
        if (missing) toast(t(`“${name}” não parece instalada — usando fallback`, `“${name}” does not seem installed — using fallback`));
        await useSystemFont(role, name);
        refresh(missing); // keep the warning on screen
      };
      sysName.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); useSys(); } });
      return el("div", { class: "sys-row", "data-font-role": role },
        el("div", { class: "sys-l" }, el("b", {}, label), el("span", {}, describe(role)),
          el("div", { class: `sys-sample ${role === "num" ? "num" : ""}`, style: { fontFamily: stack } }, sample)),
        el("div", { class: "sys-c" },
          sysName,
          el("button", { class: "btn", onclick: useSys }, t("Usar", "Use")),
          el("button", { class: "btn primary", onclick: () => file.click() }, t("Carregar arquivo…", "Load file…")), file,
          el("button", { class: "btn", onclick: async () => { await resetFont(role); refresh(); } }, t("Padrão", "Default")),
          role === "body"
            ? el("button", { class: "btn", title: t("Os outros tipos de texto voltam ao padrão e passam a usar a fonte do texto padrão", "The other kinds of text go back to default and follow the default-text font"),
                             onclick: async () => { await applyBodyToAll(); refresh(); } }, t("Aplicar a todos", "Apply to all"))
            : null));
    };
    v.body.replaceChildren(el("div", { class: "sys-page" },
      el("h3", { class: "sys-h" }, t("Tema", "Theme")),
      el("div", { class: "sys-row" },
        el("div", { class: "sys-l" }, el("b", {}, t("Tema", "Theme")), el("span", {}, t("Escuro ou claro; o botão da lua na barra de cima também alterna.", "Dark or light; the moon button in the top bar toggles it too."))),
        el("div", { class: "sys-c" }, el("div", { class: "seg", role: "group", "aria-label": t("Tema", "Theme") },
          ...(["dark", "light"] as const).map((th) => el("button", { type: "button", "aria-pressed": String(settings.theme === th), class: settings.theme === th ? "on" : "",
                                                                      onclick: () => v.run(`:theme ${th}`) }, themeName(th)))))),
      el("h3", { class: "sys-h" }, t("Fontes", "Fonts")),
      ...roles.map(row),
      el("div", { class: "sys-row" },
        el("div", { class: "sys-l" }, el("b", {}, t("Restaurar padrão", "Reset all")), el("span", {}, t("Todos os tipos de texto voltam à fonte do tema.", "Every kind of text goes back to the theme font."))),
        el("div", { class: "sys-c" }, el("button", { class: "btn", onclick: async () => { await resetAllFonts(); refresh(); } }, t("Restaurar padrão", "Reset all")))),
      el("div", { class: "note" }, t("Arquivos de fonte comerciais costumam ter licença restrita: carregue apenas fontes que você tem direito de usar.",
                                     "Commercial font files are usually restrictively licensed: load only fonts you are entitled to use."))));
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
      const row = (label: string, desc: string, val: string) => el("div", { class: "sys-row" },
        el("div", { class: "sys-l" }, el("b", {}, label), el("span", {}, desc)), el("div", { class: "sys-val" }, val));
      v.body.replaceChildren(el("div", { class: "sys-page" },
        el("h3", { class: "sys-h" }, t("Worker", "Worker")),
        row(t("Modo", "Mode"), t("De onde o worker tira os dados.", "Where the worker takes its data from."), s.mode),
        row(t("Dados (cache imutável)", "Data (immutable cache)"), t("Pasta dos dados públicos baixados.", "Folder of the downloaded public data."), s.data_dir),
        row(t("Estado (sqlite)", "State (sqlite)"), t("Pasta do banco com as suas informações.", "Folder of the database with your own records."), s.state_dir),
        row(t("Cache bruto", "Raw cache"), t("Arquivos brutos guardados, com o teto de espaço.", "Stored raw files, with the space cap."),
            `${big(s.raw_cache.bytes)}B · ${s.raw_cache.files} ${t("arquivos", "files")} · ${t("teto", "cap")} ${big(s.raw_cache.limit_bytes)}B`),
        row(t("Cadastro", "Registry"), t("Tickers no cadastro de ativos.", "Tickers in the security registry."), s.universe.tickers + (s.universe.error ? ` (${s.universe.error})` : "")),
        el("h3", { class: "sys-h" }, t("Registros", "Records")),
        el("div", { class: "sys-counts" }, ...Object.entries(s.counts).map(([k, n]) => el("div", { class: "kvt" }, el("span", {}, k), el("span", {}, String(n)))))));
      v.status({ source: "worker", badge: "fresh", badgeText: "ok" });
    } catch (e) {
      showError(v, e);
    }
  },
});
