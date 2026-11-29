// SPLC — supply chain map of a company (worker splc.py): customers, suppliers, partners, competitors, investors and
// investees, with the value of each link where a filing discloses one, read as a Sankey, a table, a 3D network, a
// chord diagram, a tree, a world map or by sector. The free layers (SEC XBRL customer concentration of the company and of
// the filers that name it, 13F, 13D/G, CVM FRE, TradingView industry peers) build in the background on the first open;
// then the screen asks the worker for the AI reading of the filings (POST /api/splc/ai: the user's key, cheapest model,
// within the daily AI ceiling, cached per set of filings), every relationship of which quotes its source word for word.
import "./splc.css";
import { api, post } from "../api";
import { ctxToCommand, register } from "../command";
import { onThemeChange } from "../design/theme";
import { dateTime, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import type { View } from "../types";
import { el, fill, showError, toast } from "../ui";
import * as C from "./splc-core";
import * as V from "./splc-views";

type ViewKey = "SANKEY" | "TABLE" | "NETWORK" | "CHORD" | "TREE" | "MAP" | "SECTORS";
const VIEWS: [ViewKey, string, string][] = [
  ["SANKEY", "SANKEY", "SANKEY"], ["TABLE", "TABELA", "TABLE"], ["NETWORK", "3D", "3D"], ["CHORD", "CORDAS", "CHORD"],
  ["TREE", "ÁRVORE", "TREE"], ["MAP", "MAPA", "MAP"], ["SECTORS", "SETORES", "SECTORS"],
];
const ALIAS: Record<string, ViewKey> = { TABELA: "TABLE", "3D": "NETWORK", REDE: "NETWORK", CORDAS: "CHORD", ARVORE: "TREE", "ÁRVORE": "TREE",
                                         LEGACY: "TREE", MAPA: "MAP", SETORES: "SECTORS", HELIO: "SECTORS" };
const VIEW_KEY = "pbb.splc.view", FILTER_KEY = "pbb.splc.filter";
const STEPS: Record<string, [string, string]> = {
  queued: ["na fila", "queued"], profile: ["cadastro da empresa", "company profile"], market: ["dados de mercado", "market data"],
  xbrl: ["XBRL do relatório anual", "annual report XBRL"], search: ["busca no EDGAR por quem cita a empresa", "EDGAR search for filers naming the company"],
  reverse: ["XBRL das contrapartes", "counterparties' XBRL"], holders: ["13F e 13D/G", "13F and 13D/G"], fre: ["Formulário de Referência (CVM)", "Reference Form (CVM)"],
  peers: ["pares de indústria", "industry peers"], enrich: ["setor, país e valor de mercado", "sector, country and market cap"],
};
/** Companies whose AI reading this window already asked for (one automatic attempt each). */
const aiAsked = new Set<string>();

register({
  name: "SPLC",
  title: ["Cadeia de suprimentos", "Supply chain"],
  needsSecurity: true,
  tails: ["SANKEY", "TABLE", "TABELA", "NETWORK", "3D", "CHORD", "CORDAS", "TREE", "ARVORE", "MAP", "MAPA", "SECTORS", "SETORES"],
  usage: "<TICKER> SPLC [SANKEY|TABLE|3D|CHORD|TREE|MAP|SECTORS]",
  examples: ["NVDA US SPLC", "PETR4 SPLC", "CRUS US SPLC TABLE"],
  help: [
    "Cadeia de suprimentos: clientes, fornecedores, parceiros, concorrentes, investidores e investidas de uma empresa, com o valor de cada relação quando um documento o divulga (nunca uma estimativa). Fontes gratuitas: a concentração de clientes (e fornecedores) que a empresa marca no XBRL do 10-K/20-F (% da receita × receita do mesmo período e segmento; clientes não nomeados aparecem como tal); a varredura reversa — a busca do EDGAR acha os relatórios anuais que citam a empresa e o XBRL de cada um diz quanto da receita dele vem dela (o que a torna cliente dele: ele é fornecedor); 13F (participações e maiores detentores, com a base HDSI construída) ou 13D/13G; para a B3, o Formulário de Referência da CVM (participações, partes relacionadas com o montante e a posição contratual, controladores); e os pares da mesma indústria no TradingView (marcados como par de indústria). Na primeira abertura a IA lê o relatório anual e os trechos de outros filings que citam a empresa e acrescenta relações nomeadas — cada uma com uma citação conferida palavra por palavra no texto; usa a sua chave Anthropic (modelo mais barato) dentro do teto diário e fica em cache por conjunto de documentos. Vistas: Sankey, tabela (com as evidências), rede 3D (duplo clique traz a cadeia de uma contraparte), cordas, árvore, mapa-múndi (país-sede) e setores. Filtros: quantas por categoria e valor mínimo. Clique = cartão com as fontes; duplo clique = a cadeia da contraparte; botão direito = funções do ativo. A primeira montagem leva de 10 a 60 segundos; depois fica em cache por uma semana.",
    "Supply chain: a company's customers, suppliers, partners, competitors, investors and investees, with the value of each relationship where a filing discloses one (never an estimate). Free sources: the customer (and supplier) concentration the company tags in its 10-K/20-F XBRL (% of revenue × the revenue of the same period and segment; unnamed customers show as such); the reverse scan — EDGAR's full-text search finds the annual reports that name the company and each one's XBRL says how much of its revenue comes from it (which makes the filer a supplier); 13F (stakes and largest holders, with the HDSI database built) or 13D/13G; for B3 companies, CVM's Reference Form (stakes, related-party deals with their amount and contractual side, controllers); and same-industry peers from TradingView (marked as industry peers). On the first open the AI reads the annual report and the passages of other filings that name the company and adds named relationships — each with a quote checked word for word against the text; it uses your Anthropic key (cheapest model) within the daily ceiling and is cached per set of documents. Views: Sankey, table (with the evidence), 3D network (double-click pulls in a counterparty's own chain), chord, tree, world map (HQ country) and sectors. Filters: how many per category and a minimum value. Click = a card with the sources; double-click = the counterparty's chain; right-click = the security's functions. The first build takes 10 to 60 seconds; it is then cached for a week.",
  ],
  render: (v: View) => renderSplc(v),
});

function loadFilter(): C.Filter {
  try {
    const s = JSON.parse(localStorage.getItem(FILTER_KEY) ?? "null");
    if (s && typeof s === "object") {
      return { perRole: C.PER_ROLE.includes(s.perRole) ? s.perRole : C.DEFAULT_FILTER.perRole, minValue: C.MIN_VALUES.includes(s.minValue) ? s.minValue : 0,
               roles: Array.isArray(s.roles) ? C.ROLES.filter((r) => s.roles.includes(r)) : [...C.ROLES], unnamed: s.unnamed !== false, peers: s.peers !== false };
    }
  } catch { /* storage off or bad JSON */ }
  return { ...C.DEFAULT_FILTER, roles: [...C.ROLES] };
}

async function renderSplc(v: View) {
  const sec = v.ctx.security!;
  const tails = v.ctx.tails.map((x) => x.toUpperCase());
  const fromTail = tails.map((x) => ALIAS[x] ?? (VIEWS.some((w) => w[0] === x) ? (x as ViewKey) : null)).find(Boolean) ?? null;
  let view: ViewKey = fromTail ?? "SANKEY";
  if (!fromTail) { try { const s = localStorage.getItem(VIEW_KEY) as ViewKey | null; if (s && VIEWS.some((w) => w[0] === s)) view = s; } catch { /* storage off */ } }
  let f = loadFilter();
  let p: C.Payload | null = null;
  let all: C.Row[] = [];
  let dispose: (() => void) | null = null;
  let tableRole: C.Role | null = null;
  let aiBusy = false;
  let seq = 0, paintSeq = 0;
  let timer = 0;

  const stage = el("div", { class: "splc-stage" });
  const tipEl = el("div", { class: "splc-tip", role: "tooltip" });
  tipEl.hidden = true;
  const cardEl = el("div", { class: "splc-card" });
  cardEl.hidden = true;
  const hintEl = el("div", { class: "splc-hint" });
  const main = el("div", { class: "splc-main" }, stage, tipEl, cardEl);
  const root = el("div", { class: "splc" }, main, hintEl);
  fill(v.body, root);

  const saveFilter = () => { try { localStorage.setItem(FILTER_KEY, JSON.stringify(f)); } catch { /* storage off */ } };
  const setView = (k: ViewKey, role: C.Role | null = null) => {
    view = k;
    tableRole = role;
    try { localStorage.setItem(VIEW_KEY, k); } catch { /* storage off */ }
    paintHead();
    paint();
  };

  // ---- tip and card
  const place = (node: HTMLElement, x: number, y: number) => {
    const r = main.getBoundingClientRect();
    const w = node.offsetWidth, hh = node.offsetHeight;
    node.style.left = `${Math.max(4, Math.min(r.width - w - 4, x + 14))}px`;
    node.style.top = `${Math.max(4, Math.min(r.height - hh - 4, y + 14))}px`;
  };
  const tip = (e: MouseEvent | null, rows?: C.Row[] | null, title?: string) => {
    if (!e || (!rows?.length && !title)) { tipEl.hidden = true; return; }
    const first = rows?.[0];
    const lines = (rows ?? []).slice(0, title ? 8 : 4).map((r) => el("div", { class: "ln" },
      el("i", { class: "dot", style: { background: V.roleVar(r.role) } }),
      title ? el("span", {}, `${r.n.name ?? r.node} · `) : null, V.roleName(r.role),
      r.value_usd ? el("b", {}, ` ${C.usd(r.value_usd)}`) : null, r.pct != null ? el("span", {}, ` · ${V.pctOf(r)}`) : null,
      el("span", { class: "muted" }, ` · ${(r.bases ?? [r.basis]).map(V.basisName).join(" + ")}`)));
    const quote = !title ? first?.evidence.find((x) => x.quote)?.quote : null;
    fill(tipEl, el("div", { class: "hd" }, title ?? first?.n.name ?? first?.node ?? ""),
      !title && first ? el("div", { class: "muted" }, [first.n.sector, first.n.country, first.n.mcap_usd ? `${t("Valor de mercado", "Mkt cap")} ${C.usd(first.n.mcap_usd)}` : null].filter(Boolean).join(" · ")) : null,
      ...lines, (rows?.length ?? 0) > lines.length ? el("div", { class: "muted" }, `+${(rows?.length ?? 0) - lines.length}`) : null,
      quote ? el("div", { class: "q" }, `“${V.cut(quote, 220)}”`) : null,
      !title && first ? el("div", { class: "muted" }, t("clique: fontes · duplo clique: cadeia dela", "click: sources · double-click: its chain")) : null);
    tipEl.hidden = false;
    const r = main.getBoundingClientRect();
    place(tipEl, e.clientX - r.left, e.clientY - r.top);
  };
  const closeCard = () => { cardEl.hidden = true; cardEl.replaceChildren(); };
  const card = (rows: C.Row[], at?: { x: number; y: number }) => {
    if (!rows.length) return;
    tipEl.hidden = true;
    fill(cardEl, V.evidenceCard(host(), rows, true, closeCard));
    cardEl.hidden = false;
    place(cardEl, at?.x ?? 40, at?.y ?? 40);
  };
  main.addEventListener("click", (e) => { if (!cardEl.hidden && !cardEl.contains(e.target as Node)) closeCard(); });
  const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !cardEl.hidden && root.isConnected) closeCard(); };
  window.addEventListener("keydown", onKey);
  v.onDispose(() => window.removeEventListener("keydown", onKey));

  const open = (r: C.Row) => {
    const s = C.uiSec(r.n.ticker);
    if (!s) { toast(t(`${r.n.name ?? r.node}: sem ativo listado para abrir`, `${r.n.name ?? r.node}: no listed security to open`)); return; }
    v.run(ctxToCommand({ fn: "SPLC", security: s, tails: view !== "SANKEY" ? [view] : [] }));
  };
  const host = (): V.Host => ({
    v, p: p!, target: p!.target!, all, rows: C.applyFilter(all, f), f, stage, tip, card, open,
    openTable: (role) => setView("TABLE", role ?? null), hint: (s) => { hintEl.textContent = s; },
  });

  // ---- header: red bar, view tabs, the control line (role legend, per-role and minimum value pickers, AI state)
  const aiChip = (): HTMLElement => {
    const a = p?.ai;
    if (aiBusy || a?.state === "running") return el("span", { class: "splc-ai busy", title: t("A IA está lendo os filings da empresa e de quem a cita", "The AI is reading the filings of the company and of those naming it") }, t("✦ IA lendo os filings…", "✦ AI reading the filings…"));
    if (!a) return el("span");
    if (a.state === "ready") {
      const note = Array.isArray(a.note) ? t(a.note[0], a.note[1]) : a.note ?? "";
      return el("button", { type: "button", class: "splc-ai ok", title: `${note}\n${t("Modelo", "Model")}: ${a.model ?? "—"} · ${a.sources ?? 0} ${t("fontes", "sources")} · ${a.dropped ?? 0} ${t("descartadas (citação não encontrada)", "dropped (quote not found)")}${a.cost != null ? ` · US$ ${a.cost.toFixed(3)}` : ""}${a.at ? ` · ${dateTime(a.at)}` : ""}`,
                         onclick: () => runAi(true) }, t(`✦ IA: ${a.kept ?? 0} relações`, `✦ AI: ${a.kept ?? 0} links`));
    }
    if (a.state === "disabled") return el("button", { type: "button", class: "splc-ai off", title: a.reason ?? "", onclick: () => toast(a.reason ?? "", 6000) }, t("✦ IA desligada", "✦ AI off"));
    if (a.state === "error") return el("button", { type: "button", class: "splc-ai err", title: `${a.error ?? ""}\n${t("Clique para tentar de novo", "Click to try again")}`, onclick: () => runAi(true) }, t("✦ IA: falhou", "✦ AI: failed"));
    return el("button", { type: "button", class: "splc-ai", title: t("Ler os filings com a IA", "Read the filings with the AI"), onclick: () => runAi(false) }, t("✦ Ler com IA", "✦ Read with AI"));
  };
  const legend = () => {
    const counts = p?.counts;
    return el("div", { class: "splc-legend" }, ...C.ROLES.filter((r) => (counts?.[r] ?? 0) > 0 || f.roles.includes(r) === false).map((r) => {
      const on = f.roles.includes(r);
      return el("button", { type: "button", class: `splc-lg${on ? "" : " off"}`, "aria-pressed": String(on), title: t("Mostrar / ocultar", "Show / hide"),
                            onclick: () => { f.roles = on ? f.roles.filter((x) => x !== r) : C.ROLES.filter((x) => x === r || f.roles.includes(x)); saveFilter(); paintHead(); paint(); } },
        el("i", { class: "dot", style: { background: V.roleVar(r) } }), `${V.roleName(r)} ${counts?.[r] ?? 0}`);
    }));
  };
  const perText = (n: number) => (n ? t(`${n}/cat`, `${n}/cat`) : t("todas", "all"));
  const minText = (x: number) => (x ? `≥ ${C.usd(x)}` : t("qualquer valor", "every value"));
  const filterItems = (): MenuItem[] => [
    ...C.PER_ROLE.map((n, i) => ({ label: perText(n), checked: f.perRole === n, head: i ? undefined : t("POR CATEGORIA", "PER CATEGORY"), run: () => { f.perRole = n; saveFilter(); paintHead(); paint(); } })),
    ...C.MIN_VALUES.map((x, i) => ({ label: minText(x), checked: f.minValue === x, sep: i === 0, head: i ? undefined : t("VALOR MÍNIMO", "MINIMUM VALUE"), run: () => { f.minValue = x; saveFilter(); paintHead(); paint(); } })),
    { label: t("Contrapartes não nomeadas", "Unnamed counterparties"), checked: f.unnamed, sep: true, run: () => { f.unnamed = !f.unnamed; saveFilter(); paint(); } },
    { label: t("Pares de indústria (TradingView)", "Industry peers (TradingView)"), checked: f.peers, run: () => { f.peers = !f.peers; saveFilter(); paint(); } },
  ];
  const paintHead = () => {
    const shown = p ? C.applyFilter(all, f).length : 0;
    v.tool.replaceChildren(head(
      redBar({ sec, acts: [
        menuAct(94, t("Vistas", "Views"), () => VIEWS.map(([k, pt, en]) => ({ label: t(pt, en), checked: view === k, run: () => setView(k) }))),
        menuAct(95, t("Filtros", "Filters"), filterItems),
        menuAct(96, t("Ações", "Actions"), () => [
          { label: t("Reconstruir as camadas gratuitas", "Rebuild the free layers"), run: () => void load(true) },
          { label: t("Ler de novo com a IA", "Read again with the AI"), disabled: !p || p.ai?.state === "disabled", run: () => runAi(true) },
          { label: t("Exportar CSV", "Export CSV"), sep: true, run: () => v.exportCsv?.() },
          { label: t("Fontes e notas", "Sources and notes"), run: () => showNotes() },
        ]),
        actBtn(97, t("Detentores | HDS", "Holders | HDS"), () => v.run(`${sec} HDS`)),
      ], right: [t("Cadeia de suprimentos", "Supply Chain")] }),
      tabsRow(VIEWS.map(([k, pt, en], i) => ({ label: t(pt, en), on: view === k, n: i + 1, run: () => setView(k) }))),
      el("div", { class: "fa-line splc-ctl" }, p ? legend() : null, el("span", { class: "tb-spacer" }),
        pickField(perText(f.perRole), () => filterItems().slice(0, C.PER_ROLE.length), "splc-pick"),
        pickField(minText(f.minValue), () => filterItems().slice(C.PER_ROLE.length, C.PER_ROLE.length + C.MIN_VALUES.length), "splc-pick"),
        p ? aiChip() : null,
        p ? el("span", { class: "splc-count", title: t(`${p.valued ?? 0} com valor divulgado`, `${p.valued ?? 0} with a disclosed value`) },
          t(`Relações: ${shown}${shown !== all.length ? ` de ${all.length}` : ""}`, `Relationships: ${shown}${shown !== all.length ? ` of ${all.length}` : ""}`)) : null,
        el("button", { type: "button", class: "btn sm ghost splc-info", title: t("Fontes e notas", "Sources and notes"), onclick: () => showNotes() }, "ⓘ"))));
  };
  numberKeys(v, (n) => {
    if (n >= 1 && n <= VIEWS.length) { setView(VIEWS[n - 1][0]); return true; }
    const b = n >= 94 && n <= 97 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (!b) return false;
    setTimeout(() => b.click());
    return true;
  });

  const showNotes = () => {
    if (!p) return;
    const notes = (p.notes ?? []).map((x) => el("li", {}, t(x[0], x[1])));
    const errs = (p.errors ?? []).map((x) => el("li", { class: "muted" }, x));
    const aiNote = p.ai?.note ? (Array.isArray(p.ai.note) ? t(p.ai.note[0], p.ai.note[1]) : p.ai.note) : null;
    fill(cardEl, el("div", { class: "splc-card-in" },
      el("div", { class: "splc-chead" }, el("b", {}, t("Fontes e notas", "Sources and notes")), el("span", { class: "tb-spacer" }),
        el("button", { type: "button", class: "btn sm ghost", onclick: closeCard }, "×")),
      el("div", { class: "splc-cmeta" }, t("Valores: divulgados ou derivados de um documento (% × receita, 13F, FRE), em US$; sem número, sem valor — nunca uma estimativa.",
                                            "Values: disclosed or derived from a filing (% × revenue, 13F, FRE), in US$; no number, no value — never an estimate.")),
      el("ul", {}, ...notes, aiNote ? el("li", {}, aiNote) : null),
      p.target?.filing?.url ? el("div", {}, t("Relatório anual: ", "Annual report: "), el("a", { href: p.target.filing.url, target: "_blank", rel: "noopener noreferrer" }, `${p.target.filing.form ?? ""} ${p.target.filing.filed ?? ""}`)) : null,
      errs.length ? el("div", { class: "sect" }, t("Avisos das fontes", "Source warnings")) : null, errs.length ? el("ul", {}, ...errs) : null,
      el("div", { class: "muted" }, `${t("Montada em", "Built")} ${dateTime(p.built_at)}${p.stale ? t(" · desatualizada, reconstruindo", " · stale, rebuilding") : ""}`)));
    cardEl.hidden = false;
    place(cardEl, main.getBoundingClientRect().width - 460, 8);
  };

  // ---- body
  const building = (d: C.Payload) => {
    dispose?.();
    dispose = null;
    const b = d.building ?? {};
    const step = STEPS[b.step ?? "queued"] ?? [b.step ?? "", b.step ?? ""];
    const frac = b.total ? (b.done ?? 0) / b.total : null;
    stage.replaceChildren(el("div", { class: "splc-build" },
      el("div", { class: "hd" }, t(`Montando a cadeia de ${d.ticker}…`, `Building ${d.ticker}'s chain…`)),
      el("div", {}, t(step[0], step[1]), b.total ? ` · ${b.done ?? 0}/${b.total}` : ""),
      el("div", { class: "bar" }, el("i", { style: { width: frac != null ? `${Math.round(frac * 100)}%` : "35%" }, class: frac == null ? "ind" : "" })),
      el("div", { class: "muted" }, t("Primeira abertura: SEC EDGAR (XBRL da empresa e de quem a cita), 13F/13D-G ou CVM FRE, pares do TradingView — 10 a 60 s; depois fica em cache por uma semana.",
                                      "First open: SEC EDGAR (the company's XBRL and that of filers naming it), 13F/13D-G or CVM FRE, TradingView peers — 10 to 60 s; then cached for a week."))));
    hintEl.textContent = "";
  };
  const paint = () => {
    if (!p?.target) return;
    const my = ++paintSeq;
    dispose?.();
    dispose = null;
    closeCard();
    tipEl.hidden = true;
    stage.replaceChildren();
    const h = host();
    if (view === "NETWORK" || view === "SECTORS") {
      stage.append(el("div", { class: "splc-build" }, el("div", { class: "muted" }, t("Carregando o 3D…", "Loading 3D…"))));
      import("./splc-3d").then((m) => {
        if (my !== paintSeq || !root.isConnected) return;
        stage.replaceChildren();
        try {
          dispose = view === "NETWORK" ? m.network(h) : m.sectors(h);
        } catch (e) {
          stage.replaceChildren(el("div", { class: "err" }, t("3D indisponível neste computador (WebGL): ", "3D unavailable on this computer (WebGL): "), String(e)));
        }
      }).catch((e) => { if (my === paintSeq) stage.replaceChildren(el("div", { class: "err" }, String(e))); });
      return;
    }
    dispose = view === "SANKEY" ? V.sankey(h) : view === "CHORD" ? V.chord(h) : view === "TREE" ? V.tree(h) : view === "MAP" ? V.map(h)
      : V.tableView(h, { role: tableRole });
  };
  v.onDispose(() => { dispose?.(); dispose = null; clearTimeout(timer); });
  const stopTheme = onThemeChange(() => paint());
  v.onDispose(stopTheme);
  // SVG views lay out at the stage's size: lay out again when it changes a lot
  let lastW = 0, lastH = 0, rt = 0;
  const ro = new ResizeObserver(() => {
    const r = stage.getBoundingClientRect();
    if (!lastW) { lastW = r.width; lastH = r.height; return; }
    if (Math.abs(r.width - lastW) / lastW < 0.15 && Math.abs(r.height - lastH) / (lastH || 1) < 0.15) return;
    lastW = r.width; lastH = r.height;
    clearTimeout(rt);
    rt = window.setTimeout(() => { if (view !== "NETWORK" && view !== "SECTORS") paint(); }, 250);
  });
  ro.observe(stage);
  v.onDispose(() => { ro.disconnect(); clearTimeout(rt); });

  // ---- data
  const schedule = (ms: number) => { clearTimeout(timer); timer = window.setTimeout(() => void load(false), ms); };
  const load = async (refresh: boolean) => {
    const my = ++seq;
    try {
      const d = await api<C.Payload>(`/api/splc/${encodeURIComponent(sec)}${refresh ? "?refresh=1" : ""}`, { signal: v.signal, timeoutMs: 90_000 });
      if (my !== seq) return;
      if (d.state !== "ready" || !d.links) {
        building(d);
        paintHead();
        schedule(2500);
        return;
      }
      const changed = !p || p.built_at !== d.built_at || p.ai?.state !== d.ai?.state || (p.links?.length ?? 0) !== d.links.length;
      p = d;
      all = C.rowsOf(d);
      v.subtitle(`${d.target?.display ?? d.target?.name ?? sec}`);
      v.status({ source: `SEC EDGAR · ${d.target?.market === "BR" ? "CVM · " : ""}TradingView${d.ai?.state === "ready" ? t(" · IA", " · AI") : ""}`, ingested: d.built_at,
                 badge: d.fixture ? "fixture" : d.stale ? "stale" : "fresh", badgeText: d.fixture ? "FIXTURE" : d.stale ? t("reconstruindo", "rebuilding") : t("cache 7 d", "cached 7 d") });
      v.setExport(() => ({
        name: `SPLC ${sec}`,
        header: ["counterparty", "ticker", "role", "value_usd", "pct", "pct_of", "sector", "industry", "country", "mcap_usd", "sources", "as_of", "about", "evidence"],
        rows: all.map((r) => [r.n.name ?? r.node, r.n.ticker, r.role, r.value_usd, r.pct, r.pct_of, r.n.sector, r.n.industry, r.n.country, r.n.mcap_usd,
                              (r.bases ?? [r.basis]).join("+"), r.period, r.what, r.evidence.map((x) => x.url ?? x.label).filter(Boolean).join(" | ")]),
      }));
      paintHead();
      if (changed) paint();
      if (d.building) schedule(5000);
      if (d.build_error) toast(t(`Reconstrução falhou: ${d.build_error}`, `Rebuild failed: ${d.build_error}`), 6000);
      if (d.ai?.state === "missing" && !aiAsked.has(sec) && !d.fixture) runAi(false);
      if (d.ai?.state === "running") schedule(5000);
    } catch (e) {
      if (my !== seq || (e as any)?.name === "AbortError") return;
      if (p) toast(e instanceof Error ? e.message : String(e), 6000);
      else showError(v, e);
    }
  };
  const runAi = (force: boolean) => {
    if (aiBusy || !p) return;
    aiAsked.add(sec);
    aiBusy = true;
    paintHead();
    post<any>("/api/splc/ai", { ticker: sec, refresh: force }, {}, { signal: v.signal, timeoutMs: 300_000 })
      .then((r) => { if (r?.disabled) toast(r.disabled, 6000); })
      .catch((e) => { if ((e as any)?.name !== "AbortError") toast(t(`IA: ${e instanceof Error ? e.message : e}`, `AI: ${e instanceof Error ? e.message : e}`), 7000); })
      .finally(() => { aiBusy = false; if (!v.signal.aborted) void load(false); });
  };

  paintHead();
  stage.append(el("div", { class: "splc-build" }, el("div", { class: "muted" }, t("Carregando…", "Loading…"))));
  await load(false);
}
