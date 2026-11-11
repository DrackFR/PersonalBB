// WSL — the library of ready workspaces and sample screens, in the layout of the terminal's Worksheet Sample Library:
// "<Back> to Return", the red Export bar, a category list with counts on the left, the amber search bar and cards
// (a schematic of the screens, "n: name", what it is for, its functions as tags, "PersonalBB"). A card opens its
// workspace (recipes, built-in workspaces) or its screen.
import { register, registry } from "../command";
import { t } from "../format";
import { RECIPES, VIEWS, VIEW_LABELS } from "../panels";
import { backHint, head, menuAct, redBar } from "../screen";
import { downloadCsv, el } from "../ui";
import "./wsl.css";

interface Card { n: number; title: string; blurb: string; fns: string[]; cats: string[]; open: () => void; layout?: string }

const CATS: [group: string | null, key: string, pt: string, en: string][] = [
  [null, "feat", "Destaques", "Featured"], [null, "all", "Todos os modelos", "All Sample Worksheets"],
  ["area", "eq", "Ações", "Equity"], ["area", "fi", "Renda fixa", "Fixed Income"], ["area", "fx", "Câmbio", "FX"],
  ["area", "cmd", "Commodities", "Commodities"], ["area", "der", "Derivativos", "Derivatives"], ["area", "eco", "Econômico", "Economic"],
  ["area", "fund", "Fundos/ETF", "Funds/ETF"], ["area", "port", "Carteira", "Portfolio"], ["area", "oth", "Outros", "Other"],
  ["reg", "br", "Brasil", "Brazil"], ["reg", "us", "EUA", "Americas"], ["reg", "gl", "Global", "Global"],
  ["thm", "mon", "Monitoramento", "Monitoring"], ["thm", "idea", "Geração de ideias", "Idea Generation"],
  ["thm", "surv", "Vigilância de mercado", "Market Surveillance"], ["thm", "news", "Notícias e eventos", "News & Events"], ["thm", "quant", "Quant", "Quant"],
];
const GROUPS: Record<string, [string, string]> = { area: ["Áreas de interesse", "Areas of Interest"], reg: ["Regional", "Regional"], thm: ["Temático", "Thematic"] };

/** Recipe / workspace categories by their functions. */
const RECIPE_CATS: Record<string, string[]> = {
  "recipe:company": ["eq", "br", "idea"], "recipe:portfolio": ["port", "mon"], "recipe:macro": ["eco", "br", "gl", "mon"],
  "recipe:flow": ["fx", "eco", "br", "surv"], "recipe:credit": ["fi", "br"], "recipe:quant": ["eq", "quant", "idea"], "recipe:options": ["der", "eq", "br"],
  Main: ["eq", "mon", "news", "br"], "Sec Analysis": ["eq", "br", "idea"], Macro: ["eco", "fi", "br"],
};
/** Sample screens: [command, pt, en, what it is for (pt, en), categories]. Only functions this build has are shown. */
const SCREENS: [string, string, string, string, string, string[]][] = [
  ["PETR4 FIN", "Análise financeira", "Financial analysis", "Destaques, DRE, balanço, fluxo de caixa e indicadores como arquivados", "Key stats, statements and ratios as filed", ["eq", "br"]],
  ["PETR4 DESC", "Descrição do ativo", "Security description", "Perfil, múltiplos, proventos e informações corporativas", "Profile, multiples, dividends and corporate info", ["eq", "br"]],
  ["TOP", "Principais notícias", "Top news", "As matérias mais relevantes segundo a IA, por tema", "The stories the AI rates most relevant, by theme", ["news", "br"]],
  ["SEAR", "Pesquisa com IA", "AI search", "Uma pergunta vira uma página com tabelas, funções e referências", "A question becomes a page of tables, functions and references", ["idea", "oth"]],
  ["W", "Monitor de ativos", "Security monitor", "Listas e grupos com cotações, variações e sparklines", "Lists and groups with quotes, changes and sparklines", ["eq", "mon"]],
  ["CURVE BR", "Curva de juros", "Yield curve", "A curva prefixada e real do Brasil", "Brazil's nominal and real curves", ["fi", "eco", "br"]],
  ["GMM", "Monitor global", "Global monitor", "Índices, juros, moedas e commodities do mundo", "World indices, rates, FX and commodities", ["gl", "mon", "eco"]],
  ["FOCUS", "Boletim Focus", "Focus survey", "Expectativas de mercado do BCB", "BCB market expectations", ["eco", "br"]],
  ["DVDCAL", "Agenda de proventos", "Dividend calendar", "Dividendos e JCP do Ibovespa, yield em 12 meses", "Ibovespa dividends and JCP, 12-month yield", ["eq", "idea", "br"]],
  ["OPT PETR4", "Grade de opções", "Option chain", "Opções listadas com gregas", "Listed options with greeks", ["der", "br"]],
  ["DEB", "Debêntures", "Debentures", "Mercado secundário de debêntures", "Secondary debenture market", ["fi", "br"]],
  ["USD", "Dólar", "US dollar", "O real e o dólar no mundo", "The real and the dollar worldwide", ["fx", "gl"]],
  ["CRYPTO", "Cripto", "Crypto", "Mercado de criptoativos", "Crypto market", ["oth", "gl", "mon"]],
  ["FACT", "Fatores", "Factors", "Retornos de fatores de risco", "Risk factor returns", ["quant", "eq"]],
  ["ALRT", "Alertas", "Alerts", "Regras de alerta de preço e notícia", "Price and news alert rules", ["surv", "mon"]],
  ["FUNDS", "Fundos listados", "Listed funds", "FI-Infra, FIAGRO, FIDC e FIP: lista e screening (requer BRAPI_TOKEN)", "FI-Infra, FIAGRO, FIDC and FIP: list and screen (needs BRAPI_TOKEN)", ["fund", "br"]],
];

/** The card's picture: a schematic of its screens (red bars, the function name, grey lines), never data. */
function thumb(fns: string[], layout = "1") {
  const cells = fns.slice(0, 6).map((fn) => el("div", { class: "wsl-p" }, el("div", { class: "wsl-pb" }), el("div", { class: "wsl-pn" }, fn),
    ...Array.from({ length: 5 }, (_, i) => el("div", { class: "wsl-pl", style: { width: `${92 - ((i * 17 + fn.length * 7) % 40)}%` } }))));
  return el("div", { class: `wsl-th l${fns.length <= 1 ? "1" : layout === "1p2" ? "1p2" : fns.length <= 4 ? "4" : "6"}` }, ...cells);
}

register({
  name: "WSL",
  title: ["Biblioteca de modelos", "Sample library"],
  usage: "WSL",
  help: [
    "Biblioteca de workspaces prontos e telas de exemplo, no leiaute do terminal: categorias à esquerda (áreas, regiões, temas) com a contagem, busca no campo no topo e cartões com o esquema das telas, a finalidade e as funções. Um cartão abre o workspace (painéis ligados no grupo A) ou a tela.",
    "Library of ready workspaces and sample screens, in the terminal's layout: categories on the left (areas, regions, themes) with counts, search in the field at the top, and cards with a sketch of the screens, what they are for and their functions. A card opens the workspace (panels linked in group A) or the screen.",
  ],
  render(v) {
    let cat = "feat";
    let q = "";
    const cards: Card[] = [];
    let n = 0;
    for (const r of RECIPES) cards.push({ n: ++n, title: t(...r.label), blurb: t(...r.blurb), fns: r.panels.map(([fn]) => fn), cats: ["feat", ...(RECIPE_CATS[r.key] ?? ["oth"])],
      layout: r.panels.length === 3 ? "1p2" : undefined, open: () => window.dispatchEvent(new CustomEvent("pbb:workspace", { detail: r.key })) });
    for (const [key, view] of Object.entries(VIEWS)) {
      if (key.startsWith("recipe:")) continue;
      cards.push({ n: ++n, title: t(...(VIEW_LABELS[key] ?? [key, key])), blurb: t("Workspace pronto do terminal", "Built-in workspace"), fns: view.panels.map((p) => p.ctx?.fn ?? "—"),
        cats: ["feat", ...(RECIPE_CATS[key] ?? ["oth"])], open: () => window.dispatchEvent(new CustomEvent("pbb:workspace", { detail: key })) });
    }
    for (const [cmd, pt, en, bpt, ben, cats] of SCREENS) {
      const fn = cmd.split(" ").find((x) => registry.has(x));
      if (!fn) continue;
      cards.push({ n: ++n, title: t(pt, en), blurb: t(bpt, ben), fns: [fn], cats, open: () => v.run(cmd) });
    }
    const visible = () => cards.filter((c) => (cat === "all" || c.cats.includes(cat)) &&
      (!q || `${c.title} ${c.blurb} ${c.fns.join(" ")}`.toLowerCase().includes(q)));
    const nav = el("nav", { class: "wsl-nav" });
    const grid = el("div", { class: "wsl-grid" });
    const search = el("input", { class: "field lg wsl-q", placeholder: t("Buscar em todos os modelos", "Search All Sample Worksheets"), spellcheck: "false" }) as HTMLInputElement;
    search.addEventListener("input", () => { q = search.value.trim().toLowerCase(); if (q) cat = "all"; paint(); });
    search.addEventListener("keydown", (e) => e.stopPropagation());
    const count = (k: string) => (k === "all" ? cards.length : cards.filter((c) => c.cats.includes(k)).length);
    function paint() {
      let group: string | null = null;
      nav.replaceChildren(...CATS.flatMap(([g, k, pt, en]) => {
        const out: HTMLElement[] = [];
        if (g && g !== group) { group = g; out.push(el("div", { class: "wsl-g" }, t(...GROUPS[g]))); }
        out.push(el("div", { class: `wsl-c${g ? " sub" : ""}${k === cat ? " on" : ""}`, role: "button", onclick: () => { cat = k; q = ""; search.value = ""; paint(); } },
          el("span", {}, t(pt, en)), el("span", { class: "wsl-cn" }, String(count(k)))));
        return out;
      }));
      grid.replaceChildren(...visible().map((c) => el("div", { class: "wsl-card", role: "button", tabindex: "0", onclick: c.open,
        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") c.open(); }, title: t("Abrir", "Open") },
        thumb(c.fns, c.layout),
        el("div", { class: "wsl-t" }, `${c.n}: ${c.title}`),
        el("div", { class: "wsl-b" }, c.blurb),
        el("div", { class: "wsl-tags" }, c.fns.join(", ")),
        el("div", { class: "wsl-f" }, el("span", { class: "pill wsl-a" }, el("span", { class: "dot" }), " PERSONALBB"), el("span", { class: "wsl-d" }, c.cats.includes("feat") ? t("workspace", "workspace") : t("tela", "screen"))))));
      v.setExport(() => ({ name: "WSL", header: ["n", "nome", "funcoes", "descricao"], rows: visible().map((c) => [c.n, c.title, c.fns.join(" "), c.blurb]) }));
    }
    v.tool.replaceChildren(head(backHint(), redBar({ acts: [menuAct(null, t("Exportar", "Export"), () => [
      { label: "Excel (.csv)", run: () => downloadCsv({ name: "WSL", header: ["n", "nome", "funcoes", "descricao"], rows: visible().map((c) => [c.n, c.title, c.fns.join(" "), c.blurb]) }) },
    ])] })));
    paint();
    v.body.replaceChildren(el("div", { class: "wsl-wrap" }, nav, el("div", { class: "wsl-main" }, search, grid)));
    v.status({ source: "PersonalBB", base: `${cards.length} ${t("modelos", "samples")}` });
  },
});
