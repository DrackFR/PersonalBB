// G (My Graphs & Maps): the library of saved charts, as on the terminal — the amber table with its filter row, the numbered
// sidebar (View / Communities / Tags). The graphs are the user's (pbb.graphs). "Shared" holds graphs read from a file that
// was exported here or on another computer: each file is a community (its name). "Examples" are templates of this app, shown
// as such: nothing is put in the library until it is added.
import { parse, register, secLabel } from "../command";
import { date, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import { load, save } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import { addTail, dropStarters, graphPeriod, graphSecCount, graphType, importGraphs, nextGraphId, type GraphRec, type GraphType } from "./chart-core";
import "./graphlib.css";

type Graph = GraphRec;
const GRAPH_STORE = "pbb.graphs", TAG_STORE = "pbb.graph.tags", MIGRATED = "pbb.graphs.v2";

/** Templates of the Examples view: real charts of the app, not the user's graphs. */
const EXAMPLES: Omit<Graph, "id">[] = [
  { title: "Daily with TA", security: "PETR4", tails: ["1Y", "MA"], tags: ["Brazil"] },
  { title: "Historical Spread", security: "VALE3", tails: ["1Y", "VS", "PETR4", "PX", "SPREAD"], tags: ["Brazil"] },
  { title: "P/E with deviation bands", security: "PETR4", tails: ["5Y", "LINE", "FIELD:PE_RATIO", "DEV:MAIN"], tags: ["Valuation"] },
  { title: "Relative performance", security: "AAPL.US", tails: ["1Y", "VS", "MSFT.US", "B100", "DEV:MAIN"], tags: ["US Equity"] },
  { title: "Energy benchmarks", security: "WTI.CMD", tails: ["1Y", "VS", "BRENT.CMD", "PX"], tags: ["Energy"] },
  { title: "Market and rates", security: "IBOV.IDX", tails: ["2Y", "VS", "CDI.IDX", "B100"], tags: ["Brazil"] },
  { title: "US gas storage", security: "EIA:NGSTORAGE", tails: ["5Y", "MTN"], tags: ["Energy"] },
];

/** The library. The first read of this version drops the six sample graphs older ones put there by themselves. */
function graphs(): Graph[] {
  const list = load<Graph[]>(GRAPH_STORE, []);
  if (load(MIGRATED, false)) return list;
  const kept = dropStarters(list);
  save(MIGRATED, true);
  if (kept.length !== list.length) save(GRAPH_STORE, kept);
  return kept;
}
const write = (list: Graph[]) => save(GRAPH_STORE, list);
export const findGraph = (id: number) => graphs().find((g) => g.id === id && !g.trashed);

export function saveChartGraph(security: string, tails: string[], title: string, tags: string[] = []): Graph {
  const list = graphs();
  const graph: Graph = { id: nextGraphId(list), security, title: title.trim(), tails: tails.filter((x) => !x.startsWith("GRAPH:")), tags };
  write([...list, graph]);
  return graph;
}
/** Saves an open graph back (96) Actions → Save G n). */
export const updateChartGraph = (id: number, patch: Pick<Graph, "security" | "tails">) =>
  write(graphs().map((g) => (g.id === id ? { ...g, ...patch, tails: patch.tails.filter((x) => !x.startsWith("GRAPH:")) } : g)));

const command = (g: Pick<Graph, "security" | "tails">, id?: number) => [...(g.security.includes(":") ? ["SERIES", g.security] : [g.security, "CHART"]), ...g.tails, ...(id ? [`GRAPH:${id}`] : [])].join(" ");
function openGraph(v: View, graph: Graph) {
  write(graphs().map((g) => (g.id === graph.id ? { ...g, viewed: new Date().toISOString() } : g)));
  v.run(command(graph, graph.id));
}

/** The pencil at the right end of a row (12 px, in the text colour). */
function pencil(): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "12");
  svg.setAttribute("height", "12");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M10.5 2.5l3 3-8 8H2.5v-3z");
  path.setAttribute("fill", "currentColor");
  svg.append(path);
  return svg;
}

const COLS: [pt: string, en: string][] = [["G nº", "G #"], ["Título do gráfico", "Graph Title"], ["Tipo", "Type"],
  ["Visto em", "Last Viewed"], ["Nº de ativos", "Sec Count"], ["Período", "Period"], ["Etiquetas", "Tags"]];
const TYPES: Record<GraphType, [pt: string, en: string]> = { Standard: ["Padrão", "Standard"], Spread: ["Spread", "Spread"], Ratio: ["Razão", "Ratio"], Normalized: ["Normalizado", "Normalized"],
  Intraday: ["Intradiário", "Intraday"], Candles: ["Candles", "Candles"], Multi: ["Vários ativos", "Multi-security"] };
/** "Today 12:14" on the day itself, the date on the others. */
const viewedAt = (at: string) => {
  const d = new Date(at);
  return d.toDateString() === new Date().toDateString()
    ? `${t("Hoje", "Today")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}` : date(at);
};
const typeName = (g: Graph) => t(...TYPES[graphType(g.tails)]);
const fields = (g: Graph) => {
  const p = graphPeriod(g.tails);
  return [g.id ? String(g.id) : "", g.title, typeName(g), g.viewed ? viewedAt(g.viewed) : "—", String(graphSecCount(g.tails)), t(p.pt, p.en), g.tags.join(", ")];
};

/** Kinds of graph the form can build, as tails over a main security and the others. */
const WIZARD: [key: string, pt: string, en: string, needs: number, tails: (others: string[]) => string[]][] = [
  ["standard", "Padrão", "Standard", 1, (o) => o.map((x) => addTail(x))],
  ["multi", "Vários ativos normalizados", "Normalised multi-security", 2, (o) => ["VS", o[0], "B100", "LINE", ...o.slice(1).map((x) => addTail(x))]],
  ["ratio", "Razão entre dois", "Ratio of two", 2, (o) => ["VS", o[0], "PX", "LINE", "SHOWRATIO", ...o.slice(1).map((x) => addTail(x))]],
  ["spread", "Spread entre dois", "Spread of two", 2, (o) => ["VS", o[0], "PX", "LINE", "SPREAD", "SHOWRATIO", ...o.slice(1).map((x) => addTail(x))]],
  ["candles", "Candles", "Candles", 1, (o) => ["CANDLE", "6M", ...o.map((x) => addTail(x))]],
  ["intraday", "Intradiário", "Intraday", 1, (o) => ["5MIN", "5D", ...o.map((x) => addTail(x))]],
  ["pe", "P/L com desvios", "P/E with deviation bands", 1, (o) => ["FIELD:PE_RATIO", "5Y", "LINE", "DEV:MAIN", ...o.map((x) => addTail(x, "PE_RATIO"))]],
];
/** Screens that are graphs of their own kind: opened, not saved here. */
const OTHER: [pt: string, en: string, cmd: (sec: string) => string][] = [["Sazonalidade (SEAS)", "Seasonality (SEAS)", (s) => `${s} SEAS`], ["Curva de juros (CURVE)", "Yield curve (CURVE)", () => "CURVE"], ["Dispersão (REG)", "Scatter / regression (REG)", () => "REG"]];

function download(name: string, data: unknown) {
  const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], { type: "application/json" })), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

register({
  name: "G",
  title: ["Meus gráficos e mapas", "My Graphs & Maps"],
  usage: "G [graph number]",
  examples: ["G", "G 1"],
  help: ["Gerencie gráficos salvos ou abra um pelo número, como G 1. O lápis edita título, ativos e etiquetas (o resto do gráfico fica como foi salvo); o botão direito numa linha abre, duplica, etiqueta, exporta ou apaga; 3) Modo em lote age sobre vários. Compartilhar = exportar um arquivo .json e importá-lo noutro computador: cada arquivo aparece em Comunidades. Exemplos são modelos: 'Adicionar' copia um para a sua biblioteca.",
         "Manage saved charts or open one by number, such as G 1. The pencil edits title, securities and tags (the rest of the chart stays as saved); a right-click on a row opens, duplicates, tags, exports or deletes; 3) Bulk Mode acts on several. Sharing = export a .json file and import it on another computer: each file shows under Communities. Examples are templates: 'Add' copies one into your library."],
  render(v) {
    const number = v.ctx.tails[0];
    const direct = /^\d+$/.test(number ?? "") ? findGraph(Number(number)) : undefined;
    if (direct) return openGraph(v, direct);

    let view: "mine" | "shared" | "trash" | "examples" | "favorite" | "all" = "mine";
    let tag = "";
    let pack = "";
    let bulk = false;
    let sortBy = 0;
    let ascending = true;
    const selected = new Set<number>();
    const filters = COLS.map(() => "");
    let shown: Graph[] = [];
    const keys = new Map<number, () => void>();
    const button = (label: string, onclick: () => void, active = false) => el("button", { type: "button", class: active ? "on" : "", onclick }, label);
    const nav = el("nav", { class: "gl-nav", "aria-label": t("Coleções de gráficos", "Graph collections") });
    const tableBody = el("tbody");
    const sortButtons = COLS.map((label, i) => button(t(...label), () => {
      ascending = sortBy === i ? !ascending : true;
      sortBy = i;
      paint();
    }));
    const all = el("input", { type: "checkbox", hidden: true, "aria-label": t("Selecionar todos", "Select all"), onclick: (e: Event) => e.stopPropagation(), onchange: () => {
      for (const g of shown) if (all.checked) selected.add(g.id); else selected.delete(g.id);
      paintTable();
    } });
    const header = el("tr", {}, el("th", { class: "gl-no", "aria-label": t("Tecla", "Key") }),
      ...sortButtons.map((b, i) => el("th", { scope: "col", class: `${i === 3 || i === 4 ? "n" : ""}${i ? "" : " gl-allcell"}` }, ...(i ? [b] : [all, b]))),
      el("th", { scope: "col", "aria-label": t("Editar", "Edit") }), el("th", { scope: "col", "aria-label": t("Favorito", "Star") }));
    const setFilter = (i: number, value: string) => { filters[i] = value.trim().toLocaleLowerCase(); paintTable(); };
    const tagFilter: HTMLSelectElement = el("select", { "aria-label": t("Filtrar etiquetas", "Filter tags"), onchange: () => setFilter(6, tagFilter.value) });
    const typeFilter: HTMLSelectElement = el("select", { "aria-label": t("Filtrar tipo", "Filter type"), onchange: () => setFilter(2, typeFilter.value) },
      el("option", { value: "" }, ""), ...Object.values(TYPES).map((x) => el("option", { value: t(...x) }, t(...x))));
    const filterRow = el("tr", { class: "gl-filters" }, el("td", { class: "gl-no" }), ...COLS.map((label, i) => el("td", {}, i === 2 ? typeFilter : i === 6 ? tagFilter
      : el("input", { type: "text", spellcheck: false, "aria-label": `${t("Filtrar", "Filter")} ${t(...label)}`,
        onkeydown: (e: KeyboardEvent) => e.stopPropagation(), oninput: (e: Event) => setFilter(i, (e.target as HTMLInputElement).value) }))), el("td"), el("td"));
    const table = el("table", { class: "gl-grid" }, el("colgroup", {}, ...["n", "id", "ti", "ty", "vi", "se", "pe", "ta", "ic", "ic"].map((c) => el("col", { class: `gl-c-${c}` }))), el("thead", {}, header, filterRow), tableBody);

    // ---- edits of one or several graphs
    const allTags = () => [...new Set([...load<string[]>(TAG_STORE, []), ...graphs().filter((g) => !g.trashed).flatMap((g) => g.tags)])].sort();
    const patch = (ids: Set<number>, f: (g: Graph) => Graph | null) => {
      write(graphs().flatMap((g) => { if (!ids.has(g.id)) return [g]; const n = f(g); return n ? [n] : []; }));
      paint();
    };
    const duplicate = (ids: Set<number>) => {
      const list = graphs();
      let id = nextGraphId(list);
      write([...list, ...list.filter((g) => ids.has(g.id)).map((g) => ({ ...g, id: id++, title: `${g.title} (${t("cópia", "copy")})`.slice(0, 100), viewed: undefined, favorite: false, pack: undefined, trashed: false }))]);
      selected.clear();
      paint();
    };
    const exportGraphs = (ids: Set<number>) => {
      const list = graphs().filter((g) => ids.has(g.id));
      if (list.length) download(list.length === 1 ? `graph-${list[0].id}.json` : `graphs-${list.length}.json`, { app: "PersonalBB", kind: "graphs", graphs: list.map(({ title, security, tails, tags }) => ({ title, security, tails, tags })) });
    };
    const destroy = (ids: Set<number>, what: string) => {
      if (!ids.size || !confirm(t(`Excluir ${what} para sempre?`, `Delete ${what} for good?`))) return;
      patch(ids, () => null);
      selected.clear();
    };
    const tagItems = (ids: Set<number>): MenuItem[] => {
      const mine = graphs().filter((g) => ids.has(g.id));
      return [...allTags().map((x, i): MenuItem => { const on = mine.length > 0 && mine.every((g) => g.tags.includes(x)); return { label: x, checked: on, ...(i ? {} : { head: t("Etiquetas", "Tags") }),
        run: () => patch(ids, (g) => ({ ...g, tags: on ? g.tags.filter((y) => y !== x) : [...new Set([...g.tags, x])] })) }; }),
        { label: t("Nova etiqueta…", "New tag…"), sep: true, run: () => newTag((x) => patch(ids, (g) => ({ ...g, tags: [...new Set([...g.tags, x])] }))) }];
    };
    const trashed = (ids: Set<number>, x: boolean) => { patch(ids, (g) => ({ ...g, trashed: x })); selected.clear(); paint(); };
    const addExample = (g: Omit<Graph, "id">) => { const x = saveChartGraph(g.security, g.tails, g.title, g.tags); toast(t(`G ${x.id} adicionado`, `G ${x.id} added`)); return x; };
    const file = el("input", { type: "file", accept: "application/json,.json", hidden: true, onchange: async () => {
      const f = file.files?.[0];
      file.value = "";
      if (!f) return;
      try {
        const raw = JSON.parse(await f.text());
        const name = (typeof raw?.name === "string" && raw.name) || f.name.replace(/\.json$/i, "");
        const got = importGraphs(raw, graphs(), name.slice(0, 40));
        if (!got.length) throw new Error();
        write([...graphs(), ...got]);
        toast(t(`${got.length} gráfico(s) de "${name}"`, `${got.length} graph(s) from "${name}"`));
        view = "shared"; pack = name.slice(0, 40); tag = "";
        paint();
      } catch { toast(t("O arquivo não tem gráficos exportados daqui", "The file has no graphs exported from here")); }
    } });

    const createBtn = actBtn(1, t("Criar gráfico", "Create Graph"), () => edit());
    const actionsBtn = menuAct(2, t("Ações", "Actions"), () => {
      const n = selected.size, none = !n, hint = none ? t(" (3) Modo em lote e marque linhas)", " (3) Bulk Mode and tick rows)") : ` (${n})`;
      const trash = graphs().filter((g) => g.trashed);
      return [
        { label: t("Importar arquivo…", "Import a file…"), run: () => file.click() },
        { label: t("Exportar tudo o que está na lista", "Export everything in the list"), disabled: !shown.some((g) => g.id), run: () => exportGraphs(new Set(shown.map((g) => g.id))) },
        { label: t("Gráficos favoritos", "Starred graphs"), run: () => { view = "favorite"; tag = ""; pack = ""; paint(); } },
        { label: t("Etiquetar selecionados…", "Tag selected…") + hint, sep: true, disabled: none, run: () => setTimeout(() => openMenu(actionsBtn, tagItems(new Set(selected)), { plain: true, cls: "fa-menu" })) },
        { label: t("Favoritar selecionados", "Star selected") + hint, disabled: none, run: () => patch(new Set(selected), (g) => ({ ...g, favorite: true })) },
        { label: t("Duplicar selecionados", "Duplicate selected") + hint, disabled: none, run: () => duplicate(new Set(selected)) },
        { label: t("Exportar selecionados (.json)", "Export selected (.json)") + hint, disabled: none, run: () => exportGraphs(new Set(selected)) },
        { label: t("Mover selecionados para a lixeira", "Move selected to trash") + hint, sep: true, disabled: none || view === "trash", run: () => trashed(new Set(selected), true) },
        { label: t("Restaurar selecionados", "Restore selected") + hint, disabled: none || view !== "trash", run: () => trashed(new Set(selected), false) },
        { label: t("Excluir selecionados para sempre", "Delete selected for good") + hint, disabled: none, run: () => destroy(new Set(selected), t(`${n} gráfico(s)`, `${n} graph(s)`)) },
        { label: t(`Esvaziar a lixeira (${trash.length})`, `Empty the trash (${trash.length})`), disabled: !trash.length, run: () => destroy(new Set(trash.map((g) => g.id)), t(`${trash.length} gráfico(s) da lixeira`, `${trash.length} graph(s) of the trash`)) },
        { label: t("Renumerar a partir de 1", "Renumber from 1"), disabled: !graphs().length, run: () => {
          if (!confirm(t("Renumerar todos os gráficos na ordem atual (G 1, G 2…)?", "Renumber every graph in its current order (G 1, G 2…)?"))) return;
          write([...graphs()].sort((a, b) => a.id - b.id).map((g, i) => ({ ...g, id: i + 1 })));
          selected.clear();
          paint();
        } },
      ];
    });
    const bulkBtn = actBtn(3, t("Modo em lote", "Bulk Mode"), () => {
      bulk = !bulk;
      selected.clear();
      bulkBtn.classList.toggle("open", bulk);
      bulkBtn.setAttribute("aria-pressed", String(bulk));
      paint();
    });
    v.tool.replaceChildren(head(
      el("div", { class: "scr-hint gl-hint", role: "status" }, number ? t(`O gráfico G ${number} não existe`, `Graph G ${number} is unavailable`)
        : t("1 <GO> para criar um gráfico novo", "1 <GO> to Create New Graph")),
      redBar({ acts: [createBtn, actionsBtn, bulkBtn], right: [t("Meus gráficos e mapas", "My Graphs & Maps")] })));
    const editHost = el("div", { class: "gl-form", hidden: true });

    /** Securities typed, one after the other: "PETR4, AAPL US, SGS:432". Null when one is not a security. */
    const readSecs = (text: string): string[] | null => {
      const out: string[] = [];
      for (const part of text.split(/[,;]+/).map((x) => x.trim()).filter(Boolean)) {
        if (/^[A-Z]{2,6}:\S+$/i.test(part)) { out.push(part.toUpperCase()); continue; }
        const c = parse(`CHART ${part}`);
        if (c.kind !== "fn" || !c.ctx.security || c.ctx.tails.length) return null;
        out.push(c.ctx.security);
      }
      return out;
    };
    function edit(graph?: Graph) {
      const title = el("input", { required: true, value: graph?.title ?? "", maxlength: 100, placeholder: t("Título do gráfico", "Graph title"), "aria-label": t("Título do gráfico", "Graph title") });
      const security = el("input", { required: true, class: "gl-secs", value: graph?.security ?? "", placeholder: graph ? "Ticker" : t("Ativos: PETR4, VALE3", "Securities: PETR4, VALE3"), "aria-label": t("Ativos", "Securities") });
      const kind = el("select", { "aria-label": t("Tipo", "Type") }, ...WIZARD.map(([k, pt, en]) => el("option", { value: k }, t(pt, en))), ...OTHER.map(([pt, en], i) => el("option", { value: `go:${i}` }, t(pt, en))));
      const tags = el("input", { value: graph?.tags.join(", ") ?? "", placeholder: t("Etiquetas, separadas por vírgula", "Tags, comma separated"), "aria-label": t("Etiquetas", "Tags") });
      const error = el("span", { role: "status" });
      kind.addEventListener("change", () => { const go = kind.value.startsWith("go:"); title.required = tags.disabled = false; title.hidden = tags.hidden = go; title.required = !go; });
      const form = el("form", { onsubmit: (e: SubmitEvent) => {
        e.preventDefault();
        const secs = readSecs(security.value);
        if (!secs?.length) { error.textContent = t("Um dos textos não é um ativo (separe por vírgula).", "One of the texts is not a security (separate with commas)."); return; }
        if (!graph && kind.value.startsWith("go:")) return v.run(OTHER[Number(kind.value.slice(3))][2](secs[0]));
        if (!title.value.trim()) { error.textContent = t("Dê um título.", "Give a title."); return; }
        const list = [...new Set(tags.value.split(",").map((x) => x.trim()).filter(Boolean))];
        if (graph) {
          if (secs.length > 1) { error.textContent = t("Ao editar, um ativo: os outros estão no próprio gráfico.", "When editing, one security: the others are on the chart itself."); return; }
          patch(new Set([graph.id]), (g) => ({ ...g, title: title.value.trim(), security: secs[0], tags: list }));
          editHost.hidden = true;
          return;
        }
        const w = WIZARD.find((x) => x[0] === kind.value)!;
        if (secs.length < w[3]) { error.textContent = t("Este tipo pede dois ativos ou mais.", "This type takes two securities or more."); return; }
        openGraph(v, saveChartGraph(secs[0], w[4](secs.slice(1)), title.value, list));
      } }, title, security, ...(graph ? [] : [kind]), tags, el("button", { type: "submit", class: "on" }, graph ? t("Salvar", "Save") : t("Criar e abrir", "Create and open")),
      button(t("Cancelar", "Cancel"), () => { editHost.hidden = true; }), error);
      editHost.replaceChildren(form);
      editHost.hidden = false;
      title.focus();
    }
    /** A small form over the table that asks for one name. */
    function ask(label: string, value: string, ok: string, done: (x: string) => void) {
      const input = el("input", { placeholder: label, "aria-label": label, required: true, maxlength: 50, value });
      editHost.replaceChildren(el("form", { onsubmit: (e: SubmitEvent) => {
        e.preventDefault();
        const x = input.value.trim();
        if (!x) return;
        editHost.hidden = true;
        done(x);
      } }, input, el("button", { type: "submit", class: "on" }, ok), button(t("Cancelar", "Cancel"), () => { editHost.hidden = true; })));
      editHost.hidden = false;
      input.focus();
      input.select();
    }
    const newTag = (then?: (x: string) => void) => ask(t("Nome da etiqueta", "Tag name"), "", t("Criar etiqueta", "Create tag"), (x) => {
      save(TAG_STORE, [...new Set([...allTags(), x])]);
      then?.(x);
      paint();
    });
    const tagMenu = (anchor: HTMLElement, x: string) => openMenu(anchor, [
      { label: t("Renomear…", "Rename…"), run: () => ask(t("Nome da etiqueta", "Tag name"), x, t("Renomear", "Rename"), (y) => {
        save(TAG_STORE, [...new Set(load<string[]>(TAG_STORE, []).map((z) => (z === x ? y : z)))]);
        write(graphs().map((g) => (g.tags.includes(x) ? { ...g, tags: [...new Set(g.tags.map((z) => (z === x ? y : z)))] } : g)));
        if (tag === x) tag = y;
        paint();
      }) },
      { label: t("Excluir etiqueta", "Delete tag"), run: () => {
        save(TAG_STORE, load<string[]>(TAG_STORE, []).filter((z) => z !== x));
        write(graphs().map((g) => (g.tags.includes(x) ? { ...g, tags: g.tags.filter((z) => z !== x) } : g)));
        if (tag === x) tag = "";
        paint();
      } },
      ...(selected.size ? [{ label: t(`Pôr nos ${selected.size} selecionados`, `Put on the ${selected.size} selected`), run: () => patch(new Set(selected), (g) => ({ ...g, tags: [...new Set([...g.tags, x])] })) }] : []),
    ], { plain: true, cls: "fa-menu" });
    const rowMenu = (anchor: HTMLElement, g: Graph) => {
      const one = new Set([g.id]);
      openMenu(anchor, view === "examples" ? [{ label: t("Abrir", "Open"), run: () => v.run(command(g)) }, { label: t("Adicionar aos meus gráficos", "Add to my graphs"), run: () => { addExample(g); view = "mine"; paint(); } }] : [
        { label: t("Abrir", "Open"), disabled: !!g.trashed, run: () => openGraph(v, g) },
        { label: t("Copiar comando", "Copy command"), run: () => void navigator.clipboard?.writeText(`G ${g.id}`).then(() => toast(`G ${g.id}`)) },
        { label: t("Editar…", "Edit…"), disabled: !!g.trashed, run: () => edit(g) },
        { label: g.favorite ? t("Tirar dos favoritos", "Unstar") : t("Favoritar", "Star"), run: () => patch(one, (x) => ({ ...x, favorite: !x.favorite })) },
        { label: t("Duplicar", "Duplicate"), run: () => duplicate(one) },
        { label: t("Exportar (.json)", "Export (.json)"), run: () => exportGraphs(one) },
        ...(g.pack ? [{ label: t("Copiar para os meus", "Copy to mine"), run: () => duplicate(one) }] : []),
        g.trashed ? { label: t("Restaurar", "Restore"), sep: true, run: () => trashed(one, false) } : { label: t("Mover para a lixeira", "Move to trash"), sep: true, run: () => trashed(one, true) },
        { label: t("Excluir para sempre", "Delete for good"), run: () => destroy(one, `G ${g.id}`) },
        ...(g.trashed ? [] : tagItems(one).map((x, i) => (i ? x : { ...x, sep: true }))),
      ], { plain: true, cls: "fa-menu" });
    };
    const at = el("span", { style: { position: "fixed", width: "0", height: "0", pointerEvents: "none" } });
    document.body.append(at);
    v.onDispose(() => at.remove());

    const inView = (g: Graph) => (view === "trash" ? !!g.trashed : !g.trashed && (view === "all" ? true : view === "mine" ? !g.pack : view === "shared" ? !!g.pack : !!g.favorite));
    function paintTable() {
      const source: Graph[] = view === "examples" ? EXAMPLES.map((g) => ({ ...g, id: 0 })) : graphs().filter(inView);
      const rows = source.filter((g) => (!pack || g.pack === pack) && (!tag || (tag === "untagged" ? !g.tags.length : g.tags.includes(tag))) &&
          fields(g).every((x, i) => x.toLocaleLowerCase().includes(filters[i]))).sort((a, b) => (ascending ? 1 : -1) * (sortBy === 0 ? a.id - b.id : sortBy === 3
        ? (a.viewed ?? "").localeCompare(b.viewed ?? "") : sortBy === 4 ? graphSecCount(a.tails) - graphSecCount(b.tails) : sortBy === 5 ? graphPeriod(a.tails).mins - graphPeriod(b.tails).mins : fields(a)[sortBy].localeCompare(fields(b)[sortBy])));
      shown = rows;
      all.hidden = !bulk || view === "examples";
      all.checked = rows.length > 0 && rows.every((g) => selected.has(g.id));
      sortButtons.forEach((b, i) => {
        b.textContent = `${i === sortBy ? ascending ? "↑" : "↓" : ""}${t(...COLS[i])}`;
        b.parentElement?.setAttribute("aria-sort", i === sortBy ? ascending ? "ascending" : "descending" : "none");
      });
      const example = view === "examples";
      tableBody.replaceChildren(...rows.map((g, row) => {
        const open = () => (example ? v.run(command(g)) : openGraph(v, g));
        const id = el("td", { class: "gl-id" }, example ? t("modelo", "template") : `G ${g.id}`);
        if (bulk && !example) id.prepend(el("input", { type: "checkbox", checked: selected.has(g.id), "aria-label": `${t("Selecionar", "Select")} G ${g.id}`,
          onchange: (e: Event) => { if ((e.target as HTMLInputElement).checked) selected.add(g.id); else selected.delete(g.id); all.checked = rows.every((x) => selected.has(x.id)); } }));
        return el("tr", { class: g.trashed ? "" : "gl-go", title: command(g), onclick: (e: Event) => {
          if (!g.trashed && !(e.target as HTMLElement).closest("button, input")) open();
        }, oncontextmenu: (e: MouseEvent) => { e.preventDefault(); Object.assign(at.style, { left: `${e.clientX}px`, top: `${e.clientY}px` }); rowMenu(at, g); } },
        el("td", { class: "gl-no", "aria-hidden": "true" }, `${11 + row})`), id, el("td", {}, g.trashed ? g.title : button(g.title, open)),
          ...fields(g).slice(2).map((x, i) => el("td", { class: i === 1 || i === 2 ? "n" : "", title: i === 2 ? secLabel(g.security) : undefined }, x)),
          el("td", { class: "gl-ic" }, g.trashed ? null : example ? el("button", { type: "button", title: t("Adicionar aos meus gráficos", "Add to my graphs"), "aria-label": `${t("Adicionar", "Add")} ${g.title}`, onclick: () => { addExample(g); } }, "+")
            : el("button", { type: "button", title: t("Editar", "Edit"), "aria-label": `${t("Editar", "Edit")} ${g.title}`, onclick: () => edit(g) }, pencil())),
          el("td", { class: "gl-ic" }, example ? null : el("button", { type: "button", class: g.favorite ? "on" : "", title: t("Favorito", "Star"), "aria-label": `${t("Favorito", "Star")} ${g.title}`,
            "aria-pressed": String(!!g.favorite), onclick: () => patch(new Set([g.id]), (x) => ({ ...x, favorite: !x.favorite })) }, g.favorite ? "★" : "☆")));
      }));
      if (!rows.length) {
        const none = !graphs().some((g) => !g.trashed);
        tableBody.append(el("tr", {}, el("td", { colspan: 10, class: "gl-empty" }, view === "shared" && !graphs().some((g) => g.pack) ? t("Nenhum gráfico compartilhado: importe um arquivo (2) Ações).", "No shared graphs: import a file (2) Actions).")
          : view === "mine" && none ? t("Nenhum gráfico salvo. 1 <GO> cria um; num gráfico, 96) Ações → Salvar gráfico. Exemplos, à esquerda, são modelos.", "No saved graphs. 1 <GO> creates one; on a chart, 96) Actions → Save graph. Examples, at the left, are templates.")
          : t("Nenhum gráfico nesta vista.", "No graphs match this view."))));
      }
    }

    function paint() {
      const list = graphs().filter((g) => !g.trashed);
      const tags = allTags();
      const packs = [...new Set(list.flatMap((g) => (g.pack ? [g.pack] : [])))].sort();
      const counts = view === "examples" ? EXAMPLES : view === "trash" ? graphs().filter((g) => g.trashed) : list.filter((g) => inView(g) && (!pack || g.pack === pack));
      const tagNames = ["", ...tags];
      tagFilter.replaceChildren(...tagNames.map((x) => el("option", { value: x }, x)));
      tagFilter.value = tagNames.find((x) => x.toLocaleLowerCase() === filters[6]) ?? "";
      keys.clear();
      let n = 61;
      /** A numbered line of the sidebar ("61) My Graphs & Maps"). */
      const item = (label: string, run: () => void, on: boolean, menu?: (a: HTMLElement) => void) => {
        const key = n++;
        keys.set(key, run);
        return el("button", { type: "button", class: `gl-it${on ? " on" : ""}`, onclick: run, oncontextmenu: menu ? (e: MouseEvent) => { e.preventDefault(); menu(e.currentTarget as HTMLElement); } : undefined },
          el("span", { class: "gl-n", "aria-hidden": "true" }, `${key})`), el("span", { class: "gl-l" }, label));
      };
      const tagItem = (key: string, label: string, count: number) => el("button", { type: "button", class: `gl-it${tag === key ? " on" : ""}`, title: key && key !== "untagged" ? t("Botão direito: renomear, excluir", "Right-click: rename, delete") : undefined,
        onclick: () => { tag = key; selected.clear(); paint(); }, oncontextmenu: key && key !== "untagged" ? (e: MouseEvent) => { e.preventDefault(); tagMenu(e.currentTarget as HTMLElement, key); } : undefined }, el("span", { class: "gl-l" }, `(${count}) ${label}`));
      const go = (key: typeof view, p = "") => { view = key; pack = p; tag = ""; selected.clear(); paint(); };
      const views: [key: typeof view, label: string][] = [["mine", t("Meus gráficos e mapas", "My Graphs & Maps")],
        ["shared", t("Gráficos e mapas compartilhados", "Shared Graphs & Maps")], ["trash", t("Lixeira", "Trashcan")]];
      if (view === "favorite") views.push(["favorite", t("Favoritos", "Starred")]);
      const dropPack = (p: string) => (a: HTMLElement) => openMenu(a, [
        { label: t("Copiar tudo para os meus", "Copy all to mine"), run: () => duplicate(new Set(graphs().filter((g) => g.pack === p).map((g) => g.id))) },
        { label: t("Remover esta comunidade", "Remove this community"), run: () => destroy(new Set(graphs().filter((g) => g.pack === p).map((g) => g.id)), `"${p}"`) }], { plain: true, cls: "fa-menu" });
      nav.replaceChildren(el("div", { class: "gl-sec" }, t("Vista", "View")),
        el("div", { class: "gl-list" }, ...views.map(([key, label]) => item(label, () => go(key), view === key && !pack))),
        el("div", { class: "gl-sec" }, t("Comunidades", "Communities")),
        el("div", { class: "gl-list" }, item(t("Todos os gráficos e mapas", "All Graphs & Maps"), () => go("all"), view === "all"), ...packs.map((key) => item(key, () => go("shared", key), key === pack, dropPack(key))),
          item(t("Exemplos (modelos do app)", "Examples (app templates)"), () => go("examples"), view === "examples")),
        el("div", { class: "gl-sec" }, t("Etiquetas", "Tags")),
        el("button", { type: "button", class: "gl-new", onclick: () => newTag() }, t("<Criar etiqueta>", "<Create New Tag>")),
        el("div", { class: "gl-list" }, tagItem("", t("Todos os gráficos e mapas", "All Graphs & Maps"), counts.length),
          tagItem("untagged", t("Sem etiqueta", "Untagged"), counts.filter((g) => !g.tags.length).length),
          ...tags.map((key) => tagItem(key, key, counts.filter((g) => g.tags.includes(key)).length))));
      paintTable();
    }

    v.body.replaceChildren(el("div", { class: "gl" }, editHost, file, el("div", { class: "gl-content" }, nav, el("div", { class: "gl-table" }, table))));
    paint();
    numberKeys(v, (n) => {
      // A menu opens after numberKeys has closed the menus of the number just typed.
      if (n >= 1 && n <= 3) { setTimeout(() => [createBtn, actionsBtn, bulkBtn][n - 1].click()); return true; }
      const graph = n >= 11 && n < 61 ? shown[n - 11] : undefined;
      if (graph && !graph.trashed) { if (view === "examples") v.run(command(graph)); else openGraph(v, graph); return true; }
      const run = keys.get(n);
      if (run) { run(); return true; }
      return false;
    });
    v.status({ source: t("biblioteca local", "local library"), base: t(`${graphs().filter((g) => !g.trashed).length} gráfico(s)`, `${graphs().filter((g) => !g.trashed).length} graph(s)`) });
  },
});
