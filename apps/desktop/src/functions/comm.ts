// COMM — commodity product catalog: listed products (worker commcurve.py /api/comm/products: Yahoo and ICE futures, B3, the
// CFTC's list of commodity contracts) and spreads computed from real legs, narrowed by facets, words or a question.
import { api } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, boxHead, menuAct, numberKeys, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, toast } from "../ui";
import { FACETS, counts, emptyQuery, findProduct, fromTails, parseQuestion, relatedQuestion, search, toTails, toggle, type FacetKey, type Facets, type Product, type Query } from "./commcore";
import { keyed, rootCommands, unitText } from "./commcmds";
import "./comm.css";

interface Catalog { items: Product[]; facets: Facets; cot_date: string | null; b3: boolean; errors: Record<string, string>; source: string; ingested_at: string | null; asOf: string | null; loading?: { ice?: number } }
const FACET_NAMES: Record<FacetKey, [string, string]> = { cls: ["Classe do produto", "Product Class"], type: ["Tipo de contrato", "Contract Type"], src: ["Fonte", "Source"], loc: ["Local", "Location"], spread: ["Spread", "Spread"] };
const ORDER: FacetKey[] = ["cls", "type", "src", "loc", "spread"];
const COLS = ["last", "chg", "unit", "exchange", "oi"] as const;
type ColKey = typeof COLS[number];
interface Prefs { cols: ColKey[]; rows: number; filters: boolean }
const prefs = (): Prefs => ({ cols: ["last", "chg", "unit", "exchange"], rows: 100, filters: true, ...load<Partial<Prefs>>("pbb.comm", {}) });
interface Saved { name: string; tails: string[] }
const SHOWN = 5; // values of a facet before "More…"
/** Searches that are always there. */
const BUILTIN: [pt: string, en: string, tails: string[]][] = [
  ["Spreads de petróleo nos EUA", "Oil spreads located in the US", ["CLS:CRUDE", "TYPE:SPREAD", "LOC:US"]], ["Cracks de derivados", "Product cracks", ["CLS:PRODUCTS", "SPREAD:PRODUCT"]],
  ["Gás natural: bases locais", "Natural gas basis", ["CLS:GAS", "SPREAD:LOCATION"]], ["Energia elétrica EUA", "US electricity", ["CLS:POWER"]], ["Carbono", "Carbon allowances", ["CLS:CARBON"]],
  ["Metais preciosos", "Precious metals", ["CLS:PRECIOUS"]], ["Agrícolas da B3", "B3 agriculture", ["SRC:B3"]], ["Spreads calculados", "Computed spreads", ["SRC:CALC"]]];

let memo: { at: number; d: Catalog } | null = null;

register({
  name: "COMM",
  title: ["Catálogo de commodities", "Commodity Product Catalog"],
  usage: "COMM [WTI|BRENT|NG|…] [CLS:CRUDE TYPE:SPREAD LOC:US SRC:NYMEX Q:<palavra> FAV]",
  tails: ["WTI", "BRENT", "NG", "COPPER", "GOLD", "CCM", "SOY", "BGI", "FAV"],
  examples: ["COMM", "COMM CLS:CRUDE TYPE:SPREAD LOC:US", "COMM SRC:B3", "COMM FAV"],
  help: ["Catálogo de produtos: futuros listados (Yahoo, ICE, B3), contratos de commodities do relatório da CFTC e spreads calculados de pernas reais. Filtre por classe, tipo, bolsa, local e spread, digite palavras ou uma pergunta, marque favoritos com a estrela e guarde buscas. Produto sem cotação gratuita mostra —.",
    "Product catalog: listed futures (Yahoo, ICE, B3), the commodity contracts of the CFTC report and spreads computed from real legs. Filter by class, type, exchange, location and spread, type words or a question, star favourites and save searches. A product with no free quote shows —."],
  async render(v) {
    if (memo && Date.now() - memo.at < 60_000) return renderCatalog(v, memo.d);
    loading(v, "Yahoo · ICE · CFTC");
    try {
      const d = await api<Catalog>("/api/comm/products", { signal: v.signal, timeoutMs: 90_000 });
      memo = { at: Date.now(), d };
      renderCatalog(v, d);
    } catch (e) { if (!v.signal.aborted) showError(v, e); }
  },
});

function renderCatalog(v: View, first: Catalog) {
  let d = first;
  const p = prefs();
  let stars = new Set(load<string[]>("pbb.comm.stars", []));
  let saved = load<Saved[]>("pbb.comm.searches", []);
  const lang = settings.lang === "en" ? "en" : "pt";
  const label = (f: FacetKey, k: string) => { const l = d.facets[f][k]; return l ? t(l.pt, l.en) : k; };
  const start = fromTails(v.ctx.tails, d.facets);
  let q: Query = start.query;
  let picked: string | null = null;
  for (const raw of start.rest) {
    const hit = findProduct(d.items, raw);
    if (hit) picked = hit.id;
    else q = { ...q, text: [q.text, raw].filter(Boolean).join(" ") };
  }
  const open = new Set<string>(["cls", "type", "src", "loc", "spread", ...FACETS.flatMap((f) => (q.pick[f] ?? []).map((k) => `${f}:${d.facets[f][k]?.parent ?? ""}`))]);
  const more = new Set<string>();
  let limit = p.rows;
  let visible: Product[] = [];

  // ---- head
  const input = el("input", { class: "comm-q", type: "text", spellcheck: "false", autocomplete: "off", value: q.text, "aria-label": t("Buscar produtos", "Search products"),
    placeholder: t("Refine os resultados com critérios de busca ou faça uma pergunta.", "Narrow the results by adding search criteria or asking a question.") }) as HTMLInputElement;
  input.addEventListener("input", () => { q = { ...q, text: input.value }; limit = p.rows; draw(); });
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter" && input.value.trim()) ask(input.value);
    if (e.key === "Backspace" && !input.value) { const c = chips().at(-1); if (c) { c.off(); } }
    if (e.key === "Escape") { q = emptyQuery(); input.value = ""; draw(); }
  });
  const chipBox = el("span", { class: "comm-chips" });
  const related = el("div", { class: "comm-related", hidden: true });
  const exportBtn = keyed(96, actBtn(null, t("Exportar", "Export"), () => v.exportCsv?.()));
  const copyLink = async () => {
    const cmd = ["COMM", ...toTails(q)].join(" ");
    try { await navigator.clipboard.writeText(cmd); toast(t(`Copiado: ${cmd}`, `Copied: ${cmd}`)); } catch { toast(t("A área de transferência não está disponível", "The clipboard is not available")); }
  };
  v.tool.replaceChildren(el("div", { class: "comm-head" },
    redBar({ acts: [keyed(95, actBtn(null, t("Copiar link da busca", "Copy Search Link"), () => void copyLink())), exportBtn, keyed(97, menuAct(null, t("Ajustes", "Settings"), settingsMenu, false)), keyed(98, menuAct(null, t("Ver buscas", "Browse Searches"), searchesMenu, false))],
      right: [t("Catálogo de commodities", "Commodity Product Catalog")] }),
    el("div", { class: "comm-qbar", onclick: () => input.focus() }, chipBox, input), related));
  numberKeys(v, (n) => {
    const b = n >= 95 && n <= 98 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (b) { setTimeout(() => b.click()); return true; }
    if (n < 1 || n > Math.min(visible.length, limit)) return false;
    picked = visible[n - 1].id;
    draw();
    return true;
  });

  function ask(text: string) {
    q = parseQuestion(text, d.facets, { ...q, text: "" });
    input.value = q.text;
    limit = p.rows;
    draw();
  }
  function chips() {
    const out: { text: string; off: () => void }[] = [];
    for (const f of ORDER) for (const k of q.pick[f] ?? []) out.push({ text: `${t(FACET_NAMES[f][0], FACET_NAMES[f][1])}: ${label(f, k)}`, off: () => { q = toggle(q, d.facets, f, k); draw(); } });
    if (q.fav) out.push({ text: t("Favoritos", "Favorites"), off: () => { q = { ...q, fav: false }; draw(); } });
    return out;
  }
  function settingsMenu(): MenuItem[] {
    const names: Record<ColKey, string> = { last: t("Último", "Last"), chg: t("Variação %", "Change %"), unit: t("Unidade", "Unit"), exchange: t("Bolsa / fonte", "Exchange / source"), oi: t("Contratos em aberto (CFTC)", "Open interest (CFTC)") };
    const put = (o: Partial<Prefs>) => { Object.assign(p, o); save("pbb.comm", p); limit = p.rows; draw(); };
    return [...COLS.map((c, i): MenuItem => ({ label: names[c], checked: p.cols.includes(c), ...(i ? {} : { head: t("COLUNAS", "COLUMNS") }), run: () => put({ cols: COLS.filter((x) => (x === c ? !p.cols.includes(c) : p.cols.includes(x))) }) })),
      ...[50, 100, 500].map((n, i): MenuItem => ({ label: t(`${n} linhas por página`, `${n} rows per page`), checked: p.rows === n, ...(i ? {} : { sep: true, head: t("LINHAS", "ROWS") }), run: () => put({ rows: n }) })),
      { label: t("Mostrar produtos inativos", "Show inactive products"), sep: true, checked: q.inactive, run: () => { q = { ...q, inactive: !q.inactive }; draw(); } },
      { label: t("Só favoritos", "Favorites only"), checked: q.fav, run: () => { q = { ...q, fav: !q.fav }; draw(); } }];
  }
  function searchesMenu(): MenuItem[] {
    const apply = (tails: string[]) => { const r = fromTails(tails, d.facets); q = r.query; input.value = q.text; limit = p.rows; draw(); };
    const here = toTails(q);
    const name = [...chips().map((c) => c.text.replace(/^[^:]+: /, "")), q.text].filter(Boolean).join(" · ");
    const put = (x: Saved[]) => { saved = x; save("pbb.comm.searches", x); };
    return [{ label: t("Guardar esta busca", "Save this search"), disabled: !here.length, run: () => { put([{ name, tails: here }, ...saved.filter((s) => s.tails.join(" ") !== here.join(" "))].slice(0, 30)); toast(t(`Busca guardada: ${name}`, `Search saved: ${name}`)); } },
      { label: t("Limpar a busca", "Clear the search"), disabled: !here.length, run: () => apply([]) },
      ...saved.map((s, i): MenuItem => ({ label: s.name, ...(i ? {} : { sep: true, head: t("MINHAS BUSCAS", "MY SEARCHES") }), run: () => apply(s.tails) })),
      ...(saved.length ? [{ label: t("Apagar uma busca…", "Delete a search…"), run: () => {
        const b = v.tool.querySelector<HTMLElement>('.fa-bar [data-n="98"]');
        if (b) setTimeout(() => openMenu(b, saved.map((s) => ({ label: `× ${s.name}`, run: () => put(saved.filter((x) => x !== s)) })), { plain: true, cls: "fa-menu" }));
      } }] : []),
      ...BUILTIN.map(([pt, en, tails], i): MenuItem => ({ label: t(pt, en), ...(i ? {} : { sep: true, head: t("SUGERIDAS", "SUGGESTED") }), run: () => apply(tails) }))];
  }

  // ---- body
  const aside = el("div", { class: "comm-filters" }), grid = el("div", { class: "comm-grid" }), count = el("div", { class: "comm-count", role: "status" });
  const detail = el("aside", { class: "comm-detail", "aria-label": t("Detalhe do produto", "Product detail") });
  v.body.replaceChildren(el("div", { class: "comm-workspace" }, el("div", { class: "comm-main" }, aside, el("div", { class: "comm-list" }, grid, count), detail),
    el("footer", { class: "bb-suggested-bar" }, el("span", { class: "lbl" }, t("Funções sugeridas", "Suggested Functions")),
      ...([["CCRV", t("Curvas", "Curves")], ["CT", t("Contratos", "Contracts")], ["CFVL", t("Valores justos", "Fair values")], ["GLCO", t("Monitor", "Monitor")], ["COTR", t("Posições", "Positions")]] as const)
        .map(([code, text]) => el("button", { type: "button", onclick: () => v.run(code) }, el("b", {}, code), el("span", {}, text))))));

  function paintFilters() {
    const body: HTMLElement[] = [];
    for (const f of ORDER) {
      const c = counts(d.items, q, d.facets, stars, f), labels = d.facets[f];
      const isOpen = open.has(f);
      body.push(el("button", { type: "button", class: "comm-fh", "aria-expanded": String(isOpen), onclick: () => { if (isOpen) open.delete(f); else open.add(f); paintFilters(); } }, el("i", {}, isOpen ? "▾" : "▸"), t(FACET_NAMES[f][0], FACET_NAMES[f][1])));
      if (!isOpen) continue;
      const kids = (parent: string | null) => Object.keys(labels).filter((k) => (labels[k].parent ?? null) === parent && ((c.get(k) ?? 0) > 0 || q.pick[f]?.includes(k))).sort((a, b) => (c.get(b) ?? 0) - (c.get(a) ?? 0));
      const line = (k: string, depth: number) => {
        const under = kids(k), key = `${f}:${k}`, on = !!q.pick[f]?.includes(k), some = !on && Object.keys(labels).some((x) => labels[x].parent === k && q.pick[f]?.includes(x));
        const box = el("input", { type: "checkbox", checked: on, "aria-label": label(f, k), onchange: () => { q = toggle(q, d.facets, f, k); limit = p.rows; draw(); } }) as HTMLInputElement;
        box.indeterminate = some;
        body.push(el("div", { class: `comm-fv d${depth}${on ? " on" : ""}` }, box,
          under.length ? el("button", { type: "button", class: "comm-tw", "aria-label": t("Abrir / fechar", "Expand / collapse"), onclick: () => { if (open.has(key)) open.delete(key); else open.add(key); paintFilters(); } }, open.has(key) ? "▾" : "▸") : el("span", { class: "comm-tw" }),
          el("button", { type: "button", class: "comm-fl", title: label(f, k), onclick: () => box.click() }, label(f, k)), el("span", { class: "comm-fc" }, num(c.get(k) ?? 0, 0))));
        if (open.has(key)) for (const x of under) line(x, depth + 1);
      };
      const top = kids(null), shown = more.has(f) ? top : top.slice(0, SHOWN);
      for (const k of shown) line(k, 0);
      if (top.length > SHOWN) body.push(el("button", { type: "button", class: "comm-more", onclick: () => { if (more.has(f)) more.delete(f); else more.add(f); paintFilters(); } }, more.has(f) ? t("Menos…", "Less…") : t("Mais…", "More...")));
      if (!top.length) body.push(el("div", { class: "comm-none" }, "—"));
    }
    aside.classList.toggle("fold", !p.filters);
    fill(aside, el("button", { type: "button", class: "comm-hide", onclick: () => { p.filters = !p.filters; save("pbb.comm", p); paintFilters(); } }, el("span", {}, p.filters ? t("Ocultar filtros", "Hide Filters") : ""), el("b", {}, p.filters ? "«" : "»")),
      p.filters ? el("div", { class: "comm-fbody" }, ...body) : null);
  }
  const star = (id: string) => { if (stars.has(id)) stars.delete(id); else stars.add(id); stars = new Set(stars); save("pbb.comm.stars", [...stars]); draw(); };
  const px = (x: number | null) => (x == null ? "—" : num(x, Math.abs(x) < 10 ? 4 : 2));
  const why = (r: Product) => (r.note ? t(r.note[0], r.note[1]) : t("Sem cotação gratuita", "No free quote"));
  const where = (r: Product) => [r.contract, r.date && date(r.date), r.stale ? t("preço antigo", "old price") : null, r.source].filter(Boolean).join(" · ");

  function draw() {
    if (v.signal.aborted) return;
    visible = search(d.items, q, d.facets, stars);
    const cs = chips();
    chipBox.replaceChildren(...cs.map((c) => el("span", { class: "comm-chip" }, c.text, el("button", { type: "button", "aria-label": t("Tirar", "Remove"), onclick: (e: Event) => { e.stopPropagation(); c.off(); } }, "×"))));
    input.placeholder = cs.length ? "" : t("Refine os resultados com critérios de busca ou faça uma pergunta.", "Narrow the results by adding search criteria or asking a question.");
    const rq = cs.length ? relatedQuestion(d.items, q, d.facets, stars, lang) : null;
    related.hidden = !rq;
    if (rq) fill(related, el("span", {}, t("Busca relacionada", "Related Search")), el("button", { type: "button", onclick: () => ask(`${q.text} ${rq}`) }, `"${rq}"`));
    (exportBtn as HTMLButtonElement).disabled = !visible.length;
    paintFilters();
    if (picked && !visible.some((x) => x.id === picked) && !d.items.some((x) => x.id === picked)) picked = null;
    const heads: Record<ColKey, string> = { last: t("Último", "Last"), chg: t("Var. %", "Chg %"), unit: t("Unidade", "Unit"), exchange: t("Bolsa / fonte", "Exchange / source"), oi: t("Em aberto", "Open int.") };
    const rows = visible.slice(0, limit);
    fill(grid, rows.length ? el("table", { class: "grid comm-tbl" },
      el("thead", {}, el("tr", {}, el("th", {}), el("th", { class: "comm-st" }, el("button", { type: "button", class: q.fav ? "on" : "", title: t("Só favoritos", "Favorites only"), "aria-pressed": String(q.fav), onclick: () => { q = { ...q, fav: !q.fav }; draw(); } }, "★")),
        el("th", { scope: "col" }, t("Produto", "Product")), ...p.cols.map((c) => el("th", { scope: "col", class: c === "last" || c === "chg" || c === "oi" ? "n" : "" }, heads[c])))),
      el("tbody", {}, ...rows.map((r, i) => el("tr", { class: r.id === picked ? "comm-picked" : "", "data-sec": r.sec ?? undefined, onclick: () => { picked = picked === r.id ? null : r.id; draw(); } },
        el("td", { class: "comm-n" }, `${i + 1})`),
        el("td", { class: "comm-st" }, el("button", { type: "button", class: stars.has(r.id) ? "on" : "", title: t("Favorito", "Favorite"), "aria-pressed": String(stars.has(r.id)), onclick: (e: Event) => { e.stopPropagation(); star(r.id); } }, stars.has(r.id) ? "★" : "☆")),
        el("td", { class: "comm-product", title: t(r.pt, r.en) }, t(r.pt, r.en)),
        ...p.cols.map((c) => c === "last" ? el("td", { class: `n comm-px${r.stale ? " stale" : ""}`, title: r.last == null ? why(r) : where(r) }, px(r.last))
          : c === "chg" ? el("td", { class: `n ${signClass(r.pct)}` }, r.pct == null ? "—" : `${r.pct > 0 ? "+" : ""}${pct(r.pct, 2)}`)
          : c === "unit" ? el("td", {}, r.unit ? unitText(r.unit) : "—") : c === "exchange" ? el("td", { title: r.source ?? undefined }, r.exchange || "—") : el("td", { class: "n" }, r.oi ? big(r.oi, 0) : "—"))))))
      : el("div", { class: "empty" }, q.fav && !stars.size ? t("Nenhum favorito: marque a estrela de um produto.", "No favorites: star a product.") : t("Nenhum produto para esta busca.", "No product for this search."),
        " ", el("button", { type: "button", class: "btn sm", onclick: () => { q = emptyQuery(); input.value = ""; draw(); } }, t("Limpar a busca", "Clear the search"))));
    const word = (on: boolean, text: string, run: () => void) => el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), onclick: run }, text);
    const errs = Object.entries(d.errors);
    fill(count, t(`Cerca de ${num(visible.length, 0)} resultados (Produto: `, `Approximately ${num(visible.length, 0)} Results (Product: `), word(true, t("Ativo", "Active"), () => { q = { ...q, inactive: false }; draw(); }), ", ",
      word(q.inactive, t("Inativo", "Inactive"), () => { q = { ...q, inactive: !q.inactive }; draw(); }), ")",
      visible.length > limit ? el("button", { type: "button", class: "comm-next", onclick: () => { limit += p.rows; draw(); } }, t(`mostrar mais ${Math.min(p.rows, visible.length - limit)}`, `show ${Math.min(p.rows, visible.length - limit)} more`)) : null,
      errs.length ? el("span", { class: "comm-err", role: "alert" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · "), " ", el("button", { type: "button", onclick: () => void refresh(true) }, t("Tentar de novo", "Retry"))) : null,
      d.b3 ? null : el("span", { class: "comm-err" }, t("B3: sem token brapi (SOURCES)", "B3: no brapi token (SOURCES)")),
      d.loading?.ice ? el("span", { class: "comm-load", role: "status" }, t(`ICE: lendo ${num(d.loading.ice, 0)} cotações em segundo plano`, `ICE: reading ${num(d.loading.ice, 0)} quotes in the background`)) : null);
    const sel = d.items.find((x) => x.id === picked);
    detail.hidden = !sel;
    if (sel) paintDetail(sel);
  }

  function paintDetail(r: Product) {
    const rows: [string, string | null][] = [[t("Classe", "Class"), [r.cls, d.facets.cls[r.cls]?.parent].filter(Boolean).reverse().map((k) => label("cls", k!)).join(" › ")],
      [t("Tipo", "Type"), `${label("type", r.type)}${r.spread ? ` · ${label("spread", r.spread)}` : ""}`], [t("Fonte", "Source"), r.exchange], [t("Local", "Location"), label("loc", r.loc)],
      [t("Último", "Last"), r.last == null ? why(r) : `${px(r.last)}${r.pct == null ? "" : ` (${r.pct > 0 ? "+" : ""}${pct(r.pct, 2)})`}${r.stale ? ` — ${t("preço antigo", "old price")}` : ""}`],
      [t("Data / contrato", "Date / contract"), [r.date && date(r.date), r.contract].filter(Boolean).join(" · ") || null], [t("Unidade", "Quote unit"), r.unit && unitText(r.unit)], [t("Tamanho", "Contract size"), r.size],
      [t("Variação mínima", "Tick"), r.tick == null ? null : String(r.tick)], [t("Liquidação", "Settlement"), r.settle === "physical" ? t("física", "physical") : r.settle === "cash" ? t("financeira", "cash") : null],
      [t("Meses listados", "Listed months"), r.cyc ?? null], [t("Contratos em aberto", "Open interest"), r.oi ? `${num(r.oi, 0)} (CFTC ${date(d.cot_date)})` : null], [t("Preço de", "Price from"), r.source]];
    const b3 = r.src === "B3", family = !!r.curve && !["FOREST", "INDEX"].includes(r.cls);
    const cmds = rootCommands(v, { root: r.curve, sec: r.sec, cot: r.cot, b3, family });
    fill(detail, boxHead(null, t(r.pt, r.en)), el("dl", { class: "kv" }, ...rows.filter(([, x]) => x).flatMap(([k, x]) => [el("dt", {}, k), el("dd", {}, x!)])),
      r.legs ? el("div", { class: "comm-legs" }, boxHead(null, t("Pernas", "Legs")), ...r.legs.map((l) => el("button", { type: "button", disabled: !l.sec, title: l.sec ? `${l.sec} GP` : undefined, onclick: () => { if (l.sec) v.run(`${l.sec} GP`); } },
        `${l.weight > 0 ? "+" : "−"}${num(Math.abs(l.weight), 3)} × ${l.root} ${l.month}`)), ...[...new Set(r.legs.map((l) => l.root))].map((x) => el("button", { type: "button", onclick: () => v.run(`CCRV ${x}`) }, el("strong", {}, "CCRV"), ` ${x}`))) : null,
      el("div", { class: "comm-links" }, ...cmds.map((m) => el("button", { type: "button", class: "btn sm ghost", onclick: m.run }, el("strong", {}, m.label.split("  ")[0]), ` ${m.label.split("  ")[1]}`)),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`NSE ${t(r.pt, r.en).replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter((x) => x.length > 2 && !/^(future|futuro)$/i.test(x)).slice(0, 3).join(" ")}`) }, el("strong", {}, "NSE"), ` ${t("Notícias", "News")}`)));
  }

  v.setExport(() => ({ name: `comm_${toTails(q).join("_").replace(/[^A-Za-z0-9_]+/g, "-") || "all"}`,
    header: ["product", "class", "type", "spread", "exchange", "location", "unit", "size", "last", "change_pct", "date", "contract", "open_interest", "source"],
    rows: visible.map((r) => [t(r.pt, r.en), label("cls", r.cls), label("type", r.type), r.spread && label("spread", r.spread), r.exchange, label("loc", r.loc), r.unit, r.size, r.last, r.pct == null ? null : r.pct * 100, r.date, r.contract, r.oi, r.source]) }));
  const status = () => v.status({ source: d.source, event: d.asOf, ingested: d.ingested_at, base: t(`CFTC ${date(d.cot_date)} · cotações com atraso`, `CFTC ${date(d.cot_date)} · delayed quotes`), ...sourceBadge(d.source, d.ingested_at, 15) });
  async function refresh(force: boolean) {
    try {
      const next = await api<Catalog>("/api/comm/products", { signal: v.signal, timeoutMs: 90_000 });
      if (v.signal.aborted) return;
      d = next;
      memo = { at: Date.now(), d };
    } catch (e) {
      if (force && !v.signal.aborted) toast(e instanceof Error ? e.message : String(e));
      return;
    }
    draw();
    status();
    soon();
  }
  /** While ICE quotes are still being read in the background, look again in 20 s instead of waiting for the minute. */
  let pending: ReturnType<typeof setTimeout> | null = null;
  function soon() {
    if (pending || !d.loading?.ice || v.signal.aborted) return;
    pending = setTimeout(() => { pending = null; if (!v.signal.aborted) void refresh(false); }, 20_000);
    v.signal.addEventListener("abort", () => { if (pending) clearTimeout(pending); }, { once: true });
  }
  draw();
  status();
  soon();
  v.every(60_000, () => refresh(false), { when: () => document.activeElement !== input });
}
