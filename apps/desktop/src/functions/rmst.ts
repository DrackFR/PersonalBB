// RMST — the buyside research tearsheet of one security (docs/rms.md, image 4; worker rmsviews.py
// GET /api/rms/tearsheet/<t>, /api/rms/lifecycle/<t>, /api/rms/weights/<t>).
// Header: Security [amber box] Tearsheet [Buyside EQ: Tearsheet ▾], PEER_GROUP / FACTOR_UNIVERSE drop-downs and More »,
// Refresh | Edit Custom Data Values | Export | Actions at the right; view tabs (Thesis Tracking, Thesis Evolution, KPI
// Updates, Factor Model (1) / (2)) and section tabs (Summary, Notes & Commentary, Factor Model, Analyst Estimates,
// Peer Comparison, ESG & Engagement). The Summary is image 4: Overview & Internal Recommendation (company and research
// key/value grids), Quant, ESG & Valuation (three grids), Investment Thesis (dated, history icon), the Idea Lifecycle
// Chart and the Portfolio Weight chart (rmschart.ts). Every block renders on its own: a section listed in
// tearsheet.errors (or a route that fails) shows its error inline and the rest still draws.
// Tails: <TICKER> RMST
import "./rmsui.css";
import { api, post, qs } from "../api";
import { register, secLabel } from "../command";
import { big, bilingual, date as fmtDate, num, pct, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { pickField } from "../screen";
import { secBox } from "../shell/secbox";
import { load, save, settings } from "../state";
import type { ExportData, View } from "../types";
import { el, loading, showError, toast } from "../ui";
import { lifecycleChart, stagePill, weightChart, type ChartHandle } from "./rmschart";
import * as k from "./rmsview-core";

type N = number | null | undefined;
interface DocSummary {
  id: number; title: string; doc_type?: string | null; template?: string | null; tickers?: string[]; tags?: string[]; owner?: string | null;
  team?: string | null; status?: string | null; pinned?: boolean; doc_date?: string | null; updated_at?: string | null; excerpt?: string | null;
  n_comments?: number | null; n_attachments?: number | null;
}
interface Score { key: string; label: string; value: N; chg_1m: N }
interface Target { key: string; label: string; price: N; exp_return: N; n?: N; source?: string | null }
interface Kpi { id: number; name: string; period?: string | null; expected?: N; actual?: N; consensus?: N; unit?: string | null; comment?: string | null; doc_id?: number | null; surprise?: N }
interface Tear {
  ticker: string; asof?: string | null;
  company?: { name?: string | null; country?: string | null; last?: N; last_date?: string | null; currency?: string | null; mcap?: N; mcap_usd?: N;
              sector?: string | null; industry?: string | null; sub_industry?: string | null; source?: string | null } | null;
  research?: { rec?: string | null; risk_reward?: N; stage?: string | null; theme?: string | null; analyst?: string | null; last_update?: string | null;
               last_model_date?: string | null; init_date?: string | null; conviction?: string | number | null } | null;
  quant?: { universe?: string | null; scores?: Score[]; source?: string | null; note?: string | null;
            pending?: boolean; progress?: { done: number; total: number } | null } | null;
  esg?: { key: string; label: string; value: unknown }[] | null;
  targets?: Target[] | null;
  thesis?: { text?: string | null; as_of?: string | null; author?: string | null; versions?: number | null } | null;
  thesis_history?: { value: unknown; as_of?: string | null; author?: string | null; doc_id?: number | null }[] | null;
  catalysts?: unknown; risks?: unknown;
  peers?: { tickers?: string[]; source?: string | null; name?: string | null } | null;
  notes?: DocSummary[] | null; kpis?: Kpi[] | null;
  errors?: Record<string, string> | null;
  lifecycle?: k.Lifecycle | null; weights?: k.Weights | null;
}
type Company = NonNullable<Tear["company"]>;
type Research = NonNullable<Tear["research"]>;
interface Template { id: string; group?: string; name_pt?: string; name_en?: string; doc_type?: string }

type Page = "summary" | "notes" | "factor" | "estimates" | "peers" | "esg" | "v:tracking" | "v:evolution" | "v:kpi" | "v:fm1" | "v:fm2";
const SECTIONS: [Page, string, string][] = [
  ["summary", "Resumo", "Summary"], ["notes", "Notas e comentários", "Notes & Commentary"], ["factor", "Modelo de fatores", "Factor Model"],
  ["estimates", "Estimativas de analistas", "Analyst Estimates"], ["peers", "Comparação com pares", "Peer Comparison"], ["esg", "ESG e engajamento", "ESG & Engagement"],
];
const VIEWS: [Page, string, string][] = [
  ["v:tracking", "Acompanhamento da tese", "Thesis Tracking"], ["v:evolution", "Evolução da tese", "Thesis Evolution"], ["v:kpi", "Atualizações de KPIs", "KPI Updates"],
  ["v:fm1", "Modelo de fatores (1)", "Factor Model (1)"], ["v:fm2", "Modelo de fatores (2)", "Factor Model (2)"],
];
/** Universes the quant block can score against (rmsviews.quant: a preset or a ticker list): the qrank (PLUTO) B3 indices,
 * and for a US ticker the S&P 500 restricted to its GICS sector (usquant). */
const UNIVERSES: [string, string, string][] = [
  ["IBOV", "Ibovespa", "Ibovespa"], ["IBXL", "IBrX 50", "IBrX 50"], ["IBXX", "IBrX 100", "IBrX 100"],
  ["IDIV", "Dividendos", "Dividends"], ["SMLL", "Small caps", "Small caps"],
  ["S&P 500", "S&P 500 — mesmo setor GICS (ações dos EUA)", "S&P 500 — same GICS sector (US stocks)"],
];
const PAGE_KEY = "pbb.rmst.page";
const ALL_PAGES = [...SECTIONS, ...VIEWS].map((x) => x[0]);

const enc = encodeURIComponent;
const lang = (): k.Lang => (settings.lang === "en" ? "en" : "pt");
const errText = (e: unknown) => bilingual(e instanceof Error ? e.message : String(e));
const isAbort = (e: unknown) => (e as Error)?.name === "AbortError";
const valText = (x: unknown): string => (x == null ? "" : Array.isArray(x) ? x.join(", ") : typeof x === "object" ? k.thesisText(x) : String(x));
const dash = () => el("span", { class: "rms-nan" }, "—");
const docType = (d: string | null | undefined) => (d ? d.replace(/_/g, " ") : "");

type Cell = string | Node | null | undefined | { v: string | Node | null | undefined; cls?: string; title?: string };
/** A key/value grid of image 4: grey sub-header, amber first column, white values. `link(i)` makes row i clickable. */
function kvt(head: string[], rows: Cell[][], o: { widths?: string[]; link?: (i: number) => void; cls?: string } = {}): HTMLTableElement {
  const tbl = el("table", { class: `rmst-kv ${o.cls ?? ""}`.trim() });
  if (o.widths) tbl.append(el("colgroup", {}, ...o.widths.map((w) => el("col", { style: w ? { width: w } : undefined }))));
  tbl.append(el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { title: h || undefined }, h)))));
  tbl.append(el("tbody", {}, ...rows.map((r, i) => {
    const tr = el("tr", { class: o.link ? "link" : "" }, ...r.map((c, j) => {
      const cell = c && typeof c === "object" && "v" in c ? c : { v: c as string | Node | null | undefined };
      const v = cell.v;
      const empty = v == null || v === "";
      return el("td", { class: [j === 0 ? "k" : "", cell.cls ?? ""].filter(Boolean).join(" "), title: cell.title ?? (typeof v === "string" ? v : undefined) }, empty ? (j === 0 ? "" : dash()) : v);
    }));
    if (o.link) { const f = o.link; tr.addEventListener("click", () => f(i)); }
    return tr;
  })));
  return tbl;
}
const signedCell = (x: N, digits = 1): Cell => ({ v: k.signedPct(x, lang(), digits), cls: k.signOf(x) });

register({
  name: "RMST",
  title: ["Tearsheet de pesquisa (RMS)", "Research tearsheet (RMS)"],
  needsSecurity: true,
  usage: "<TICKER> RMST",
  examples: ["NVDA.US RMST", "PETR4 RMST"],
  help: [
    "Tearsheet de pesquisa buyside de um ativo, a partir dos seus campos UD, notas e KPIs (RMS) e dos dados do terminal. Resumo: visão geral e recomendação interna (empresa: nome, país, último preço, moeda, valor de mercado em US$, setor, indústria; visão da pesquisa: recomendação, risco/retorno, estágio da ideia, tema, analista, datas de atualização, do modelo e do início), notas quantitativas com a variação de 1 mês, ESG, preços-alvo base / otimista / pessimista / consenso com o retorno esperado, a tese de investimento datada (o relógio abre a evolução), o gráfico do ciclo da ideia (preço no eixo da direita, índice relativo no da esquerda, alvos em degraus, ícones nas notas, losangos nas mudanças de estágio; passe o mouse para ver os valores na data) e o peso nas carteiras. Abas: Notas e comentários (abre a NOTE; nova nota pelos modelos), Modelo de fatores (FCTR / FSCR), Estimativas de analistas (consenso do Yahoo e as suas estimativas), Comparação com pares (grupo UD_BUYSIDE_EQ_PEER_GROUP), ESG e engajamento (histórico dos campos ESG e notas de engajamento). Visões: acompanhamento da tese (tese contra alvos e checagens por regra, sem IA), evolução da tese (versões com as palavras trocadas), KPIs (esperado, realizado, surpresa; adicione na última linha) e o modelo de fatores em tabela e barras. Editar valores abre o editor de campos (UDF). Exportar imprime a página aberta em fundo claro (salve como PDF) ou baixa as grades em CSV. Ações: nova nota, Perguntar à IA (abre o ASK com o pedido de revisão da tese; a tese é dado pessoal, lida só com “dados pessoais” ligado no ASK), RMSI, CHART. Cada bloco carrega por conta própria: se uma fonte falhar, o bloco mostra o erro e o resto aparece.",
    "Buyside research tearsheet of one security, from your UD fields, notes and KPIs (RMS) and the terminal's data. Summary: overview and internal recommendation (company: name, country, last price, currency, market cap in USD, sector, industry; research view: recommendation, risk/reward, idea stage, theme, analyst, last update, model and initiation dates), quant scores with their 1-month change, ESG, base / bull / bear / consensus targets with the expected return, the dated investment thesis (the clock opens its evolution), the idea lifecycle chart (price on the right axis, the relative index on the left one, targets as steps, icons at notes, diamonds at stage changes; hover for the values at a date) and the portfolio weight. Tabs: Notes & Commentary (opens the NOTE; new note from the templates), Factor Model (FCTR / FSCR), Analyst Estimates (Yahoo consensus and your own estimates), Peer Comparison (the UD_BUYSIDE_EQ_PEER_GROUP group), ESG & Engagement (ESG field history and engagement notes). Views: thesis tracking (thesis against targets and rule checks, no AI), thesis evolution (versions with the changed words), KPI updates (expected, actual, surprise; add one in the last row) and the factor model as a table and as bars. Edit Custom Data Values opens the field editor (UDF). Export prints the open page on a light background (save as PDF) or downloads the grids as CSV. Actions: new note, Ask AI (opens ASK with the thesis-review request; the thesis is personal data, read only with “personal data” on in ASK), RMSI, CHART. Each block loads on its own: if a source fails, the block shows the error and the rest still appears.",
  ],
  async render(v: View) {
    const tk = v.ctx.security!;
    let page: Page = (() => { const p = load<string>(PAGE_KEY, "summary"); return (ALL_PAGES as string[]).includes(p) ? p as Page : "summary"; })();
    let ts: Tear | null = null;
    let peersOverride = "", universeOverride = "";
    let charts: ChartHandle[] = [];
    const cache = new Map<string, Promise<any>>();
    const disposeCharts = () => { charts.forEach((c) => c.dispose()); charts = []; };
    v.onDispose(disposeCharts);
    /** One request per load and key (tabs reopen without asking again; Refresh clears it). */
    const once = <T>(key: string, path: string): Promise<T> => {
      if (!cache.has(key)) {
        const p = api<T>(path, { signal: v.signal });
        p.catch(() => { if (cache.get(key) === p) cache.delete(key); });     // a failure is asked again next time
        cache.set(key, p);
      }
      return cache.get(key)!;
    };
    const lifeP = () => (ts?.lifecycle ? Promise.resolve(ts.lifecycle) : once<k.Lifecycle>("life", `/api/rms/lifecycle/${enc(tk)}`));
    const weightsP = () => (ts?.weights ? Promise.resolve(ts.weights) : once<k.Weights>("weights", `/api/rms/weights/${enc(tk)}`));
    const editValues = (fields?: string[]) =>
      void import("./udfedit").then((m) => m.openFieldEditor(tk, { fields, onSaved: () => void reload(true) }))
        .catch((e) => toast(`UDF: ${errText(e)}`));
    const panelRef = (): string => {
      const p = v.body.closest<HTMLElement>(".panel");
      if (!p) return "";
      p.dataset.askRef ||= `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
      return p.dataset.askRef;
    };

    // ---------------------------------------------------------------- header
    const head = el("div", { class: "fa-head rmst-head" });
    const body = el("div", { class: "rmst-body" });

    const btn = (label: string, run: (a: HTMLElement) => void, title?: string) =>
      el("button", { type: "button", class: "btn sm", title, onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label);
    const menuBtn = (label: string, items: () => MenuItem[] | Promise<MenuItem[]>, title?: string) =>
      btn(label, (a) => void Promise.resolve(items()).then((it) => openMenu(a, it, { plain: true, cls: "fa-menu" })), title);
    const chipDd = (key: string, value: string, items: () => MenuItem[]) => {
      const b: HTMLElement = el("button", { type: "button", class: "rmst-chipdd", "aria-haspopup": "menu", onclick: () => openMenu(b, items(), { plain: true, cls: "fa-menu" }) },
        el("span", {}, `${key}:`), el("b", {}, value), "▾");
      return b;
    };

    function paintHead() {
      const name = ts?.company?.name ?? "";
      const peers = ts?.peers?.tickers ?? [];
      const psrc = ts?.peers?.source ?? "";
      const peerHow = peersOverride || psrc === "query" ? t("escolhidos", "chosen") : /^comps/i.test(psrc) ? t("mesmo setor", "same sector") : "";
      const peerLabel = ts?.peers?.name || (peers.length ? `${peers.length} ${t("pares", "peers")}${peerHow ? ` · ${peerHow}` : ""}` : t("nenhum", "none"));
      const peerUni = peers.length ? [tk, ...peers].join(",") : "";
      const uniName = (u: string) => (u && u === peerUni ? t("Pares", "Peers") : u.length > 24 ? `${u.slice(0, 22)}…` : u);
      const uni = uniName(universeOverride || ts?.quant?.universe || "") || t("padrão", "default");
      const line1 = el("div", { class: "rmst-line" },
        el("span", { class: "rmst-lbl" }, t("Ativo", "Security")), secBox({ sec: tk }),
        el("span", { class: "rmst-lbl" }, "Tearsheet"),
        pickField("Buyside EQ: Tearsheet", () => [
          { label: "Buyside EQ: Tearsheet", checked: true, run: () => {} },
          { label: t("TEAR — folha de uma página", "TEAR — one-page tear sheet"), checked: false, run: () => v.run(`${tk} TEAR`) },
          { label: t("DESC — descrição", "DESC — description"), checked: false, run: () => v.run(`${tk} DESC`) },
        ], "rmst-tpl"),
        el("span", { class: "rmst-btns" },
          btn(`↻ ${t("Atualizar", "Refresh")}`, () => void reload(true), t("Buscar de novo todos os blocos", "Fetch every block again")),
          btn(t("Editar valores personalizados", "Edit Custom Data Values"), () => editValues(), t("Campos UD deste ativo (UDF)", "This security's UD fields (UDF)")),
          menuBtn(`${t("Exportar", "Export")} ▾`, () => [
            { label: t("Imprimir / PDF (página aberta, fundo claro)", "Print / PDF (open page, light background)"), run: () => printPage() },
            { label: t("CSV das grades (chave / valor)", "CSV of the grids (key / value)"), run: () => (v.exportCsv ? v.exportCsv() : toast(t("Use Exportar CSV no menu do painel", "Use Export CSV in the panel menu"))) },
          ]),
          menuBtn(`▤ ${t("Ações", "Actions")}`, () => actionsMenu())));
      const line2 = el("div", { class: "rmst-line" },
        chipDd("PEER_GROUP", peerLabel, () => [
          ...peers.slice(0, 20).map((p, i): MenuItem => ({ label: k.shortLabel(secLabel(p)), head: i === 0 ? t("Pares (clique: RMST)", "Peers (click: RMST)") : undefined, run: () => v.run(`${p} RMST`) })),
          { label: t("Comparação com pares", "Peer Comparison"), sep: true, run: () => go("peers") },
          { label: t("Editar grupo de pares…", "Edit peer group…"), run: () => editValues([k.F.peers]) },
          ...(peersOverride ? [{ label: t("Voltar ao grupo salvo", "Back to the saved group"), run: () => { peersOverride = ""; void reload(true); } }] : []),
        ]),
        chipDd("FACTOR_UNIVERSE", uni, () => [
          { label: t("Padrão (campo / mercado)", "Default (field / market)"), checked: !universeOverride, run: () => { universeOverride = ""; void reload(true); } },
          ...UNIVERSES.map(([code, pt, en], i): MenuItem => ({ label: code === pt ? code : `${code} — ${t(pt, en)}`, head: i === 0 ? t("Índice (PLUTO)", "Index (PLUTO)") : undefined, checked: universeOverride === code, run: () => { universeOverride = code; void reload(true); } })),
          ...(peerUni ? [{ label: t("Pares (PEER_GROUP)", "Peers (PEER_GROUP)"), sep: true, checked: universeOverride === peerUni, run: () => { universeOverride = peerUni; void reload(true); } }] : []),
          { label: t("Editar universo…", "Edit universe…"), sep: true, run: () => editValues([k.F.universe]) },
        ]),
        menuBtn(`${t("Mais", "More")} »`, () => [
          { label: t("RMSI — pipeline de ideias", "RMSI — idea pipeline"), run: () => v.run("RMSI") },
          { label: t("UDF — campos deste ativo", "UDF — this security's fields"), run: () => v.run(`UDF ${tk}`) },
          { label: "CHART", sep: true, run: () => v.run(`${tk} CHART`) },
          { label: "DESC", run: () => v.run(`${tk} DESC`) },
          { label: "ANR", run: () => v.run(`${tk} ANR`) },
          { label: "EST", run: () => v.run(`${tk} EST`) },
          { label: "COMP", run: () => v.run(`${tk} COMP`) },
          { label: "FCTR", run: () => v.run(`${tk} FCTR`) },
          { label: "TEAR", run: () => v.run(`${tk} TEAR`) },
        ]));
      line2.lastElementChild?.classList.add("rmst-more");
      const views = el("div", { class: "rmst-views", role: "tablist" }, ...VIEWS.map(([p, pt, en]) =>
        el("button", { type: "button", role: "tab", class: `rmst-view${page === p ? " on" : ""}`, "aria-selected": String(page === p), onclick: () => go(p) },
          el("span", { class: "ico", "aria-hidden": "true" }, "⁘"), t(pt, en))));
      const secs = el("div", { class: "rmst-secs", role: "tablist" }, ...SECTIONS.map(([p, pt, en]) =>
        el("button", { type: "button", role: "tab", class: `rmst-sec${page === p ? " on" : ""}`, "aria-selected": String(page === p), onclick: () => go(p) }, t(pt, en))));
      head.replaceChildren(line1, line2, views, secs);
      v.subtitle(name || tk);
    }
    const go = (p: Page) => { page = p; save(PAGE_KEY, p); paintHead(); paintPage(); };

    function actionsMenu(): Promise<MenuItem[]> {
      return templatesMenu().then((tpl) => [
        { label: t("Nova nota", "New note"), head: t("Notas", "Notes"), run: () => v.run(`NOTE NEW ${tk}`) },
        ...tpl,
        { label: `✦ ${t("Perguntar à IA (revisar a tese)", "Ask AI (review the thesis)")}`, sep: true, run: () => void askAi() },
        { label: t("Abrir RMSI", "Open RMSI"), sep: true, run: () => v.run("RMSI") },
        { label: t("Abrir CHART", "Open CHART"), run: () => v.run(`${tk} CHART`) },
        { label: t("Editar valores (UDF)…", "Edit values (UDF)…"), run: () => editValues() },
      ]);
    }
    function templatesMenu(): Promise<MenuItem[]> {
      return once<{ templates: Template[] }>("templates", "/api/rms/templates")
        .then((r) => (r.templates ?? []).map((x, i, all): MenuItem => ({
          label: `${t(x.name_pt ?? x.id, x.name_en ?? x.id)}`, head: i === 0 || all[i - 1].group !== x.group ? (x.group ?? t("Modelos", "Templates")) : undefined,
          run: () => v.run(`NOTE NEW ${tk} ${x.id}`) })))
        .catch(() => []);
    }
    async function askAi() {
      const fallback = t(
        `Revise a tese de investimento da minha casa sobre ${tk} no campo UD_BUYSIDE_EQ_THESIS e avalie se ela segue no rumo, à luz das últimas notas, KPIs, estimativas de consenso, notícias e do desempenho do preço desde a data da tese. Liste o que a sustenta, o que a desafia e o que checar em seguida, citando as fontes.`,
        `Review my firm's investment thesis on ${tk} from the UD_BUYSIDE_EQ_THESIS field and evaluate whether it remains on-track given the latest notes, KPI updates, consensus estimates, news and the price performance since the thesis date. List what supports it, what challenges it and what to check next, citing the sources.`);
      let prompts: { label: string; text: string }[] = [];
      try {
        const r: any = await api(`/api/rms/ask/prompts?${qs({ ticker: tk })}`, { signal: v.signal });
        const list: any[] = Array.isArray(r) ? r : r?.prompts ?? r?.items ?? [];
        prompts = list.map((p) => ({
          label: String((settings.lang === "en" ? p.label_en ?? p.title_en : p.label_pt ?? p.title_pt) ?? p.label ?? p.title ?? p.id ?? ""),
          text: String((settings.lang === "en" ? p.prompt_en ?? p.text_en : p.prompt_pt ?? p.text_pt) ?? p.prompt ?? p.text ?? p.question ?? p.body ?? ""),
        })).filter((p) => p.text.trim());
      } catch (e) { if (isAbort(e)) return; /* no prompts route yet: the reference prompt */ }
      const send = (q: string) => {
        const ref = panelRef();
        void import("./ai").then(({ askAboutPanel }) => (ref ? askAboutPanel(q, { kind: "screen", ref, label: `RMST ${tk}` }) : v.run("ASK")))
          .catch((e) => toast(errText(e)));
      };
      if (prompts.length > 1) {
        const anchor = head.querySelector<HTMLElement>(".rmst-btns > :last-child") ?? head;
        openMenu(anchor, prompts.map((p, i) => ({ label: p.label || `${t("Pedido", "Prompt")} ${i + 1}`, head: i === 0 ? t("Perguntar à IA", "Ask AI") : undefined, run: () => send(p.text) })),
          { plain: true, cls: "fa-menu", alignRight: true });
      } else send(prompts[0]?.text || fallback);
    }

    // ---------------------------------------------------------------- blocks
    const blk = (title: string, errKeys: string[], ...kids: (Node | null | false | undefined)[]) => {
      const errs = errKeys.map((x) => ts?.errors?.[x]).filter(Boolean) as string[];
      return el("section", { class: "rmst-blk" }, el("div", { class: "rmst-strip" }, title),
        ...errs.map((e) => el("div", { class: "rms-err", role: "alert" }, bilingual(e))), ...kids.filter(Boolean) as Node[]);
    };
    /** A block whose content arrives later (another route): a slot with a loading line, filled or with its error. */
    const later = <T>(p: Promise<T>, build: (x: T) => Node | Node[], what: string) => {
      const slot = el("div", {}, el("div", { class: "rms-note" }, t(`Carregando ${what}…`, `Loading ${what}…`)));
      p.then((x) => { if (!v.signal.aborted) { const n = build(x); slot.replaceChildren(...(Array.isArray(n) ? n : [n])); } })
        .catch((e) => { if (!isAbort(e)) slot.replaceChildren(el("div", { class: "rms-err", role: "alert" }, `${what.charAt(0).toUpperCase()}${what.slice(1)}: ${errText(e)}`)); });
      return slot;
    };

    const priceDigits = () => { const x = Math.abs(ts?.company?.last ?? 0); return x >= 1000 ? 2 : x > 0 && x < 1 ? 4 : 2; };

    function overview(): HTMLElement {
      const c: Company = ts?.company ?? {}, r: Research = ts?.research ?? {};
      const company = kvt([t("Informações da empresa", "Company Information"), ""], [
        [t("Nome", "Name"), c.name],
        [t("País", "Country"), c.country],
        [t("Último preço", "Last Price"), c.last == null ? null : { v: num(c.last, 4), title: c.last_date ? fmtDate(c.last_date) : undefined }],
        [t("Moeda", "Currency"), c.currency],
        [t("Valor de mercado (US$)", "Market Cap (USD)"), c.mcap_usd == null ? (c.mcap == null ? null : big(c.mcap, 2)) : { v: big(c.mcap_usd, 2), title: num(c.mcap_usd, 0) }],
        [t("Setor", "Sector"), c.sector],
        [t("Indústria", "Industry"), c.industry],
        [t("Subindústria", "sub Industry"), c.sub_industry],
      ], { widths: ["50%", ""] });
      const research = kvt([t("Visão da pesquisa", "Research View"), t("Valor atual", "Current Value")], [
        [t("Recomendação", "Recommendation"), r.rec],
        [t("Risco/retorno", "Risk/Reward Ratio"), r.risk_reward == null ? null : num(r.risk_reward, 2)],
        [t("Estágio da ideia", "Idea Stage"), r.stage ? stagePill(r.stage) : null],
        [t("Tema de investimento", "Investment Theme"), r.theme],
        [t("Analista", "Analyst Name"), r.analyst],
        [t("Última atualização", "Last Update Date"), r.last_update ? fmtDate(r.last_update) : null],
        [t("Último modelo", "Last Model Date"), r.last_model_date ? fmtDate(r.last_model_date) : null],
        [t("Início da cobertura", "Initiation Date"), r.init_date ? fmtDate(r.init_date) : null],
      ], { widths: ["50%", ""] });
      return blk(t("Visão geral e recomendação interna", "Overview & Internal Recommendation"), ["company", "research", "price"], el("div", { class: "rmst-grids" }, company, research));
    }

    const scoresTable = (opts: { bars?: boolean } = {}) => {
      const sc = ts?.quant?.scores ?? [];
      return kvt([t("Notas quantitativas", "Quant Scores"), t("Valor", "Value"), t("Variação 1M", "1M Net Change")],
        sc.length ? sc.map((s) => [s.label, s.value == null ? null : num(s.value, 4), s.chg_1m == null ? null : { v: num(s.chg_1m, 4), cls: opts.bars ? k.signOf(s.chg_1m) : "" }])
          : [[t("Sem notas", "No scores"), null, null]],
        { widths: ["40%", "30%", ""] });
    };
    const targetsTable = () => {
      const tg = ts?.targets ?? [];
      return kvt(["", t("Preço-alvo", "Target Price"), t("Retorno esperado", "Expected Return")],
        (tg.length ? tg : [{ key: "base", label: "Base", price: null, exp_return: null }]).map((x) => [
          { v: x.label, title: [x.source, x.n != null ? `${x.n} ${t("analistas", "analysts")}` : ""].filter(Boolean).join(" · ") || undefined },
          x.price == null ? null : num(x.price, 2),
          x.exp_return == null ? null : pct(x.exp_return, 2),
        ]), { widths: ["34%", "33%", ""] });
    };
    const esgTable = () => {
      const e = ts?.esg ?? [];
      return kvt(["ESG", ""], e.length ? e.map((x) => [x.label, valText(x.value) || null]) : [[t("Sem notas ESG", "No ESG values"), null]], { widths: ["50%", ""] });
    };
    const quantBlock = () => blk(t("Quant, ESG e valuation", "Quant, ESG & Valuation"), ["quant", "esg", "targets", "consensus"],
      el("div", { class: "rmst-grids g3" }, scoresTable(), esgTable(), targetsTable()),
      ts?.quant?.note && !ts.quant.scores?.some((x) => x.value != null)
        ? el("div", { class: "rms-note", title: ts.quant.note }, ts.quant.pending
          ? t(`Montando o universo ${ts.quant.universe ?? ""} em segundo plano (${ts.quant.progress?.done ?? 0}/${ts.quant.progress?.total ?? "?"} nomes) — atualize em instantes.`,
            `Assembling the ${ts.quant.universe ?? ""} universe in the background (${ts.quant.progress?.done ?? 0}/${ts.quant.progress?.total ?? "?"} names) — refresh shortly.`)
          : t(`Sem notas quantitativas para o universo ${ts.quant.universe ?? ""} — método e cobertura em Modelo de fatores.`,
            `No quant scores for the ${ts.quant.universe ?? ""} universe — method and coverage under Factor Model.`)) : null);

    function thesisBlock(full = false): HTMLElement {
      const th: NonNullable<Tear["thesis"]> = ts?.thesis ?? {};
      const text = k.thesisText(th.text);
      const hist = el("button", { type: "button", class: "rmst-hist", title: t("Evolução da tese", "Thesis evolution"), onclick: () => go("v:evolution") }, "⟲");
      const kids: (Node | null)[] = [
        el("div", { class: "rmst-tdate" }, th.as_of ? fmtDate(th.as_of) : t("sem data", "no date"), hist,
          th.author ? el("span", {}, th.author) : null, th.versions ? el("span", {}, `${th.versions} ${t("versões", "versions")}`) : null),
        text ? el("p", { class: "rmst-tx" }, text)
          : el("div", { class: "rms-note" }, t("Sem tese gravada: escreva-a em Editar valores (UD_BUYSIDE_EQ_THESIS) ou numa NOTE.", "No thesis yet: write it in Edit Custom Data Values (UD_BUYSIDE_EQ_THESIS) or in a NOTE.")),
      ];
      if (full) {
        const cat = valText(ts?.catalysts), risks = valText(ts?.risks);
        if (cat) kids.push(el("div", { class: "rmst-tdate" }, t("Catalisadores", "Catalysts")), el("p", { class: "rmst-tx" }, cat));
        if (risks) kids.push(el("div", { class: "rmst-tdate" }, t("Riscos", "Key Risks")), el("p", { class: "rmst-tx" }, risks));
      }
      return blk(t("Tese de investimento", "Investment Thesis"), ["thesis", "thesis_history"], el("div", { class: "rmst-thesis" }, ...kids));
    }

    function lifecycleBlock(): HTMLElement {
      return blk(t("Gráfico do ciclo da ideia", "Idea Lifecycle Chart"), ["lifecycle"], el("div", { class: "rmst-chart" }, later(lifeP(), (d) => {
        const c = lifecycleChart(d, { height: 280, digits: priceDigits(), onNote: (id) => v.run(`NOTE ${id}`) });
        charts.push(c);
        requestAnimationFrame(() => c.redraw());
        return c.el;
      }, t("o gráfico", "the chart"))));
    }
    function weightBlock(): HTMLElement {
      return blk(t("Peso nas carteiras", "Portfolio Weight"), ["weights"], el("div", { class: "rmst-chart" }, later(weightsP(), (d) => {
        const c = weightChart(d, { height: 170 });
        charts.push(c);
        requestAnimationFrame(() => c.redraw());
        return [c.el, ...(d.note || d.source ? [el("div", { class: "rms-note" }, [d.note, d.source].filter(Boolean).join(" · "))] : [])];
      }, t("os pesos", "the weights"))));
    }

    // ---------------------------------------------------------------- pages
    function notesPage(): HTMLElement[] {
      const newBtn = el("button", { type: "button", class: "btn sm", onclick: (e: Event) => {
        const a = e.currentTarget as HTMLElement;
        void templatesMenu().then((tpl) => openMenu(a, [{ label: t("Nota em branco", "Blank note"), run: () => v.run(`NOTE NEW ${tk}`) }, ...tpl], { plain: true, cls: "fa-menu" }));
      } }, t("Nova nota ▾", "New note ▾"));
      const list = (docs: DocSummary[]) => {
        if (!docs.length) return el("div", { class: "rms-note" }, t("Nenhuma nota deste ativo.", "No notes on this security."));
        const sorted = docs.slice().sort((a, b) => String(b.doc_date ?? b.updated_at ?? "").localeCompare(String(a.doc_date ?? a.updated_at ?? "")));
        return kvt([t("Título", "Title"), t("Data", "Date"), t("Tipo", "Type"), t("Autor", "Owner"), t("Status", "Status"), "💬", "📎"],
          sorted.map((d) => [
            { v: `${d.pinned ? "📌 " : ""}${d.title}`, title: d.excerpt ?? d.title },
            d.doc_date ? fmtDate(d.doc_date) : null, docType(d.doc_type), d.owner, d.status,
            d.n_comments ? String(d.n_comments) : null, d.n_attachments ? String(d.n_attachments) : null,
          ]), { widths: ["", "84px", "120px", "110px", "74px", "34px", "34px"], link: (i) => v.run(`NOTE ${sorted[i].id}`), cls: "rmst-list" });
      };
      const merged = once<{ docs: DocSummary[] }>("docs", `/api/rms/docs?${qs({ ticker: tk, limit: 100, sort: "date" })}`)
        .then((r) => {
          const byId = new Map<number, DocSummary>();
          for (const d of ts?.notes ?? []) byId.set(d.id, d);
          for (const d of r.docs ?? []) byId.set(d.id, { ...byId.get(d.id), ...d });
          return [...byId.values()];
        });
      return [
        blk(t("Notas e comentários", "Notes & Commentary"), ["notes"],
          el("div", { class: "rmst-fnl" }, newBtn, el("button", { type: "button", class: "btn sm", onclick: () => v.run("RMS") }, t("Abrir RMS (busca)", "Open RMS (search)"))),
          later(merged.catch((e) => { if (ts?.notes?.length) return ts.notes; throw e; }), list, t("as notas", "the notes"))),
      ];
    }

    function factorPage(): HTMLElement[] {
      const q: NonNullable<Tear["quant"]> = ts?.quant ?? {};
      return [
        blk(t("Modelo de fatores", "Factor Model"), ["quant"],
          el("div", { class: "rmst-grids" }, scoresTable({ bars: true }),
            kvt([t("Método", "Method"), ""], [
              [t("Universo", "Universe"), q.universe || universeOverride],
              [t("Fonte", "Source"), q.source],
              [t("Nota", "Note"), q.note ? { v: q.note, title: q.note } : null],
            ], { widths: ["34%", ""] })),
          q.note ? el("div", { class: "rms-note" }, q.note) : null,
          el("div", { class: "rmst-fnl" },
            el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${tk} FCTR`) }, t("FCTR — exposição a fatores »", "FCTR — factor exposure »")),
            el("button", { type: "button", class: "btn sm", onclick: () => v.run("FSCR") }, t("FSCR — tela de fundamentos »", "FSCR — fundamental screen »")))),
      ];
    }

    function estimatesPage(): HTMLElement[] {
      const cons = (ts?.targets ?? []).filter((x) => x.key === "consensus");
      const yahoo = once<any>("anr", `/api/analyst/${enc(tk)}`);
      const own = once<any>("est", `/api/estimates/${enc(tk)}`);
      const px = (x: N) => (x == null ? null : num(x, 2));
      return [
        blk(t("Preço-alvo de consenso", "Consensus target"), ["targets", "consensus"],
          kvt(["", t("Preço-alvo", "Target Price"), t("Retorno esperado", "Expected Return"), t("Analistas", "Analysts"), t("Fonte", "Source")],
            (cons.length ? cons : [{ key: "consensus", label: t("Consenso", "Consensus"), price: null, exp_return: null } as Target]).map((x) =>
              [x.label, px(x.price), x.exp_return == null ? null : pct(x.exp_return, 2), x.n == null ? null : String(x.n), x.source]),
            { widths: ["22%", "", "", "", ""] })),
        blk(t("Consenso de mercado (Yahoo)", "Market consensus (Yahoo)"), [], later(yahoo, (d) => {
          const r = d?.rec ?? {}, tg = d?.target ?? {};
          const pers = (["q1", "q2", "fy1", "fy2"] as const).map((p) => d?.periods?.[p]).filter(Boolean) as any[];
          return el("div", { class: "rmst-grids" },
            kvt([t("Recomendações", "Ratings"), ""], [
              [t("Recomendação", "Rating"), r.key ? String(r.key).replace(/_/g, " ") : null],
              [t("Média (1–5)", "Mean (1–5)"), r.mean == null ? null : num(r.mean, 2)],
              [t("Compra / Neutro / Venda", "Buy / Hold / Sell"), r.buy == null ? null : `${r.buy} / ${r.hold} / ${r.sell}`],
              [t("Analistas", "Analysts"), r.n == null ? null : String(r.n)],
              [t("Alvo mín. / médio / máx.", "Target low / mean / high"), tg.mean == null ? null : `${px(tg.low) ?? "—"} / ${px(tg.mean)} / ${px(tg.high) ?? "—"}`],
              [t("Potencial", "Upside"), signedCell(tg.upside)],
            ], { widths: ["50%", ""] }),
            kvt([t("Período", "Period"), t("LPA", "EPS"), t("Rev. 30d", "Rev. 30d"), t("Receita", "Revenue"), t("Cresc.", "Growth")],
              pers.length ? pers.map((p) => [p.label, px(p.eps), signedCell(p.eps_rev_30d), p.revenue == null ? null : big(p.revenue, 2), signedCell(p.revenue_growth)])
                : [[t("Sem consenso de estimativas", "No consensus estimates"), null, null, null, null]]));
        }, t("o consenso", "the consensus"))),
        blk(t("Suas estimativas (EST)", "Your estimates (EST)"), [], later(own, (d) => {
          const rows: any[] = d?.current ?? [];
          return rows.length
            ? kvt([t("Métrica", "Metric"), t("Período", "Period"), t("Valor", "Value"), t("Fonte", "Source"), t("Data-base", "As of")],
                rows.slice(0, 30).map((r) => [r.metric, r.period, r.value == null ? null : num(r.value, Math.abs(r.value) < 100 ? 2 : 0), r.source, r.as_of ? fmtDate(r.as_of) : null]))
            : el("div", { class: "rms-note" }, t("Nenhuma estimativa própria. Registre em EST.", "No estimates of your own. Record them in EST."));
        }, t("as estimativas", "the estimates"))),
        el("div", { class: "rmst-fnl" },
          el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${tk} ANR`) }, "ANR »"),
          el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${tk} EST`) }, "EST »"),
          el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${tk} EE`) }, "EE »")),
      ];
    }

    function peersPage(): HTMLElement[] {
      const peers = (peersOverride ? peersOverride.split(",") : ts?.peers?.tickers ?? []).filter(Boolean);
      const all = [tk, ...peers.filter((p) => p !== tk)];
      const p = peers.length ? once<k.Pipeline>(`peers:${all.join(",")}`, `/api/rms/pipeline?${qs({ tickers: all.join(",") })}`) : Promise.resolve({ stages: [] } as k.Pipeline);
      const table = (pl: k.Pipeline) => {
        const by = new Map(k.allRows(pl).map((r) => [r.ticker, r]));
        const tbl = el("table", { class: "grid rmsi-grid rmst-peers" },
          el("thead", {}, el("tr", {}, ...["Ticker", t("Nome", "Name"), t("Último", "Last"), t("Estágio", "Stage"), "Rec", t("Alvo base", "Base PT"),
            t("Retorno esperado", "Exp Return"), t("Var. no estágio", "Px Chg in Stage"), t("Analista", "Analyst")].map((h, i) => el("th", { class: i >= 2 && i !== 8 ? "c" : "" }, h)))),
          el("tbody", {}, ...all.map((x) => {
            const r = by.get(x);
            const td = (content: string | Node, cls = "") => el("td", { class: cls }, content);
            const pc = (val: N) => td(k.signedPct(val, lang()), `c calc ${k.signOf(val)}`);
            const tr = el("tr", { class: `rmsi-row${x === tk ? " sel" : ""}`, "data-sec": x },
              td(k.shortLabel(secLabel(x)), "tk"), td(r?.name ?? "", "nm"), td(k.fmtPx(r?.last, lang()), "c"),
              r?.stage ? stagePill(r.stage, "td") : td(""), td(r?.rec ?? "", "c"), td(k.fmtPx(r?.base_pt, lang()), "c"),
              pc(r?.exp_return), pc(r?.px_chg_in_stage), td(r?.analyst ?? ""));
            tr.addEventListener("click", () => v.link(x));
            tr.addEventListener("dblclick", () => { if (x !== tk) v.run(`${x} RMST`); });
            return tr;
          })));
        tbl.querySelectorAll("td.rms-pill").forEach((n) => n.classList.add("c"));
        return tbl;
      };
      return [
        blk(t("Comparação com pares", "Peer Comparison"), ["peers"],
          el("div", { class: "rmst-fnl" },
            el("span", { class: "rms-hint" }, peers.length ? `${peers.length} ${t("pares", "peers")}${ts?.peers?.source ? ` · ${ts.peers.source}` : ""}` : t("Sem grupo de pares (UD_BUYSIDE_EQ_PEER_GROUP).", "No peer group (UD_BUYSIDE_EQ_PEER_GROUP).")),
            el("button", { type: "button", class: "btn sm", onclick: () => editValues([k.F.peers]) }, t("Editar pares…", "Edit peers…")),
            el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${tk} COMP`) }, t("COMP — comparáveis »", "COMP — comparables »"))),
          later(p, table, t("os pares", "the peers")),
          el("div", { class: "rms-note" }, t("Clique: carrega no grupo do painel · duplo clique: RMST do par · botão direito: funções do ativo.", "Click: load into the panel's group · double-click: the peer's RMST · right-click: the security's functions."))),
      ];
    }

    function esgPage(): HTMLElement[] {
      const hist = once<{ rows: any[] }>("fhist", `/api/rms/fields/${enc(tk)}/history`);
      const eng = once<{ docs: DocSummary[] }>("eng", `/api/rms/docs?${qs({ ticker: tk, type: "engagement", limit: 50 })}`);
      return [
        blk(t("ESG e engajamento", "ESG & Engagement"), ["esg"],
          el("div", { class: "rmst-grids" }, esgTable(),
            later(hist, (r) => {
              const rows = (r.rows ?? []).filter((x: any) => (k.ESG_FIELDS as readonly string[]).includes(x.field))
                .sort((a: any, b: any) => String(b.as_of ?? b.set_at ?? "").localeCompare(String(a.as_of ?? a.set_at ?? "")));
              return kvt([t("Histórico ESG", "ESG history"), t("Valor", "Value"), t("Data", "Date"), t("Autor", "Author")],
                rows.length ? rows.slice(0, 40).map((x: any) => [x.field.replace(/^UD_BUYSIDE_EQ_/, ""), valText(x.value), x.as_of ? fmtDate(x.as_of) : x.set_at ? fmtDate(x.set_at) : null, x.author ?? x.source])
                  : [[t("Sem histórico", "No history"), null, null, null]]);
            }, t("o histórico", "the history"))),
          el("div", { class: "rmst-fnl" },
            el("button", { type: "button", class: "btn sm", onclick: () => editValues(k.ESG_FIELDS.slice()) }, t("Editar ESG…", "Edit ESG…")),
            el("button", { type: "button", class: "btn sm", onclick: () => v.run(`NOTE NEW ${tk}`) }, t("Nova nota de engajamento", "New engagement note")))),
        blk(t("Notas de engajamento", "Engagement notes"), [], later(eng, (r) => {
          const docs = r.docs ?? [];
          return docs.length
            ? kvt([t("Título", "Title"), t("Data", "Date"), t("Autor", "Owner"), "💬"], docs.map((d) => [d.title, d.doc_date ? fmtDate(d.doc_date) : null, d.owner, d.n_comments ? String(d.n_comments) : null]),
                { widths: ["", "84px", "120px", "34px"], link: (i) => v.run(`NOTE ${docs[i].id}`) })
            : el("div", { class: "rms-note" }, t("Nenhuma nota do tipo engajamento.", "No engagement notes."));
        }, t("as notas", "the notes"))),
      ];
    }

    function trackingPage(): HTMLElement[] {
      const checks = k.thesisChecks(ts ?? {}, new Date().toISOString().slice(0, 10));
      const icon = { ok: "✓", warn: "!", bad: "✕", na: "·" } as const;
      const r: Research = ts?.research ?? {};
      return [
        thesisBlock(true),
        blk(t("Tese contra alvos", "Thesis vs targets"), ["targets", "consensus", "research"],
          el("div", { class: "rmst-grids g3" },
            targetsTable(),
            kvt([t("Visão", "View"), ""], [
              [t("Recomendação", "Recommendation"), r.rec],
              [t("Estágio", "Idea Stage"), r.stage ? stagePill(r.stage) : null],
              [t("Convicção", "Conviction"), r.conviction == null ? null : String(r.conviction)],
              [t("Último preço", "Last Price"), ts?.company?.last == null ? null : num(ts.company.last, priceDigits())],
              [t("Risco/retorno", "Risk/Reward"), r.risk_reward == null ? null : num(r.risk_reward, 2)],
            ], { widths: ["50%", ""] }),
            el("div", {}, el("table", { class: "rmst-kv" }, el("thead", {}, el("tr", {}, el("th", {}, t("Checagens (regras, sem IA)", "Checks (rules, no AI)"))))),
              el("ul", { class: "rmst-checks" }, ...checks.map((c) => el("li", {}, el("span", { class: `st ${c.status}` }, icon[c.status]), el("span", {}, t(c.pt, c.en)))))))),
        lifecycleBlock(),
      ];
    }

    function evolutionPage(): HTMLElement[] {
      const hist = (ts?.thesis_history ?? []).slice().sort((a, b) => String(b.as_of ?? "").localeCompare(String(a.as_of ?? "")));
      if (!hist.length && ts?.thesis?.text) hist.push({ value: ts.thesis.text, as_of: ts.thesis.as_of, author: ts.thesis.author, doc_id: null });
      let showDiff = load<boolean>("pbb.rmst.diff", true);
      const tl = el("div", { class: "rmst-tl" });
      const paintTl = () => tl.replaceChildren(...(hist.length ? hist.map((h, i) => {
        const cur = k.thesisText(h.value), prev = hist[i + 1] ? k.thesisText(hist[i + 1].value) : null;
        const ops = prev != null && showDiff ? k.wordDiff(prev, cur) : null;
        const st = ops ? k.diffStats(ops) : null;
        return el("div", { class: `rmst-tlv${i === 0 ? " cur" : ""}` },
          el("div", { class: "rmst-tlh" }, el("b", {}, h.as_of ? fmtDate(h.as_of) : "—"), h.author ? el("span", {}, h.author) : null,
            i === 0 ? el("span", {}, t("atual", "current")) : null,
            st ? el("span", {}, `+${st.added} / −${st.removed} ${t("palavras", "words")}`) : prev == null ? el("span", {}, t("primeira versão", "first version")) : null,
            h.doc_id ? el("span", { class: "rms-link", onclick: () => v.run(`NOTE ${h.doc_id}`) }, `NOTE ${h.doc_id}`) : null),
          el("p", { class: "rmst-diff" }, ...(ops ? ops.map((o) => (o.op === "=" ? o.text : el(o.op === "+" ? "ins" : "del", {}, o.text))) : [cur])));
      }) : [el("div", { class: "rms-note" }, t("Sem versões da tese.", "No thesis versions."))]));
      paintTl();
      const toggle = el("label", { class: "rms-hint" }, el("input", { type: "checkbox", checked: showDiff, onchange: (e: Event) => {
        showDiff = (e.target as HTMLInputElement).checked; save("pbb.rmst.diff", showDiff); paintTl(); } }), ` ${t("Mostrar as palavras trocadas", "Show the changed words")}`);
      return [blk(t("Evolução da tese", "Thesis Evolution"), ["thesis", "thesis_history"], el("div", { class: "rmst-fnl" }, toggle,
        el("span", { class: "rms-hint" }, `${hist.length} ${t("versões", "versions")}`)), tl)];
    }

    function kpiPage(): HTMLElement[] {
      const slot = el("div");
      const draw = (rows: Kpi[], names: string[]) => {
        const f = {
          name: el("input", { class: "field sm", placeholder: t("KPI", "KPI"), list: "rmst-kpi-names" }) as HTMLInputElement,
          period: el("input", { class: "field sm", placeholder: "Q4 26" }) as HTMLInputElement,
          expected: el("input", { class: "field sm num", inputmode: "decimal" }) as HTMLInputElement,
          actual: el("input", { class: "field sm num", inputmode: "decimal" }) as HTMLInputElement,
          consensus: el("input", { class: "field sm num", inputmode: "decimal" }) as HTMLInputElement,
          unit: el("input", { class: "field sm", placeholder: "%, mn…" }) as HTMLInputElement,
          comment: el("input", { class: "field sm" }) as HTMLInputElement,
        };
        const add = async () => {
          if (!f.name.value.trim()) { f.name.focus(); return; }
          const nums = { expected: k.parseNumber(f.expected.value), actual: k.parseNumber(f.actual.value), consensus: k.parseNumber(f.consensus.value) };
          for (const [key, val] of Object.entries(nums)) if (val == null && (f as any)[key].value.trim()) { toast(t("Número inválido", "Invalid number")); (f as any)[key].focus(); return; }
          try {
            await post("/api/rms", { op: "kpi", kpi: { ticker: tk, name: f.name.value.trim(), period: f.period.value.trim() || null, ...nums,
                                                       unit: f.unit.value.trim() || null, comment: f.comment.value.trim() || null } }, {}, { signal: v.signal });
            toast(t("KPI gravado", "KPI saved"), 1500);
            cache.delete("kpi");
            fetchKpi();
          } catch (e) { if (!isAbort(e)) toast(errText(e)); }
        };
        const del = async (r: Kpi) => {
          if (!confirm(t(`Apagar o KPI ${r.name} ${r.period ?? ""}?`, `Delete KPI ${r.name} ${r.period ?? ""}?`))) return;
          try { await post("/api/rms", { op: "kpi_delete", id: r.id }, {}, { signal: v.signal }); cache.delete("kpi"); fetchKpi(); }
          catch (e) { if (!isAbort(e)) toast(errText(e)); }
        };
        const fmt = (x: N, unit?: string | null) => (x == null ? null : `${num(x, Math.abs(x) >= 1000 ? 0 : 2)}${unit && unit !== "%" ? "" : unit === "%" ? "%" : ""}`);
        const tbl = kvt([t("KPI", "KPI"), t("Período", "Period"), t("Esperado", "Expected"), t("Realizado", "Actual"), t("Consenso", "Consensus"), t("Surpresa", "Surprise"),
                         t("Unidade", "Unit"), t("Comentário", "Comment"), ""],
          rows.map((r) => {
            const s = k.kpiSurprise(r);
            const x = el("button", { type: "button", class: "rmst-hist", title: t("Apagar", "Delete"), onclick: (e: Event) => { e.stopPropagation(); void del(r); } }, "✕");
            return [r.name, r.period, fmt(r.expected, r.unit), fmt(r.actual, r.unit), fmt(r.consensus, r.unit), signedCell(s),
                    r.unit, r.doc_id ? el("span", { class: "rms-link", onclick: () => v.run(`NOTE ${r.doc_id}`) }, r.comment || `NOTE ${r.doc_id}`) : r.comment, x];
          }), { widths: ["", "70px", "80px", "80px", "80px", "74px", "60px", "", "62px"] });
        const addBtn = el("button", { type: "button", class: "btn sm primary", onclick: () => void add() }, t("Adicionar", "Add"));
        const addRow = el("tr", { class: "rmst-kpiadd" }, ...[f.name, f.period, f.expected, f.actual, f.consensus].map((i) => el("td", {}, i)),
          el("td", {}), el("td", {}, f.unit), el("td", {}, f.comment), el("td", {}, addBtn));
        addRow.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); void add(); } });
        tbl.tBodies[0].append(addRow);
        slot.replaceChildren(tbl, el("datalist", { id: "rmst-kpi-names" }, ...names.map((n) => el("option", { value: n }))));
        if (!rows.length) slot.append(el("div", { class: "rms-note" }, t("Nenhum KPI ainda: preencha a última linha.", "No KPIs yet: fill in the last row.")));
      };
      const fetchKpi = () => {
        once<{ rows: Kpi[]; names?: string[] }>("kpi", `/api/rms/kpi/${enc(tk)}`)
          .then((r) => { if (!v.signal.aborted) draw(r.rows ?? [], r.names ?? []); })
          .catch((e) => { if (isAbort(e)) return; if (ts?.kpis) draw(ts.kpis, []); slot.prepend(el("div", { class: "rms-err" }, `KPI: ${errText(e)}`)); });
      };
      slot.append(el("div", { class: "rms-note" }, t("Carregando KPIs…", "Loading KPIs…")));
      fetchKpi();
      return [blk(t("Atualizações de KPIs", "KPI Updates"), ["kpis"], slot)];
    }

    function fm2Page(): HTMLElement[] {
      const sc = (ts?.quant?.scores ?? []).filter((s) => s.value != null);
      const max = Math.max(0.5, ...sc.flatMap((s) => [Math.abs(s.value ?? 0), Math.abs((s.value ?? 0) - (s.chg_1m ?? 0))])) * 1.1;
      const at = (x: number) => `${50 + (x / max) * 50}%`;
      const bars = el("div", { class: "rmst-bars" }, ...sc.map((s) => {
        const val = s.value!, prev = s.chg_1m == null ? null : val - s.chg_1m;
        const lo = Math.min(0, val), hi = Math.max(0, val);
        return el("div", { class: "rmst-bar", title: `${s.label}: ${num(val, 4)}${s.chg_1m != null ? ` · 1M ${num(s.chg_1m, 4)}` : ""}` },
          el("span", { class: "k" }, s.label),
          el("span", { class: "tr" },
            prev != null ? el("span", { class: "g", style: { left: at(Math.min(0, prev)), width: `calc(${at(Math.max(0, prev))} - ${at(Math.min(0, prev))})` } }) : null,
            el("span", { class: `b ${val >= 0 ? "up" : "down"}`, style: { left: at(lo), width: `calc(${at(hi)} - ${at(lo)})` } }),
            el("span", { class: "z", style: { left: "50%" } })),
          el("span", { class: "n" }, num(val, 2)), el("span", { class: `n ${k.signOf(s.chg_1m)}` }, s.chg_1m == null ? "" : `${s.chg_1m > 0 ? "+" : ""}${num(s.chg_1m, 2)}`));
      }));
      return [blk(t("Modelo de fatores (2): notas em barras", "Factor Model (2): scores as bars"), ["quant"],
        sc.length ? bars : el("div", { class: "rms-note" }, t("Sem notas quantitativas.", "No quant scores.")),
        el("div", { class: "rms-note" }, t("Barra: nota atual (0 no centro); faixa cinza: a nota de um mês atrás.", "Bar: current score (0 at the centre); grey band: the score a month ago.")),
        ts?.quant?.note ? el("div", { class: "rms-note" }, ts.quant.note) : null)];
    }

    function summaryPage(): HTMLElement[] {
      return [overview(), quantBlock(), thesisBlock(), lifecycleBlock(), weightBlock()];
    }

    function paintPage() {
      disposeCharts();
      if (!ts) return;
      const build: Record<Page, () => HTMLElement[]> = {
        summary: summaryPage, notes: notesPage, factor: factorPage, estimates: estimatesPage, peers: peersPage, esg: esgPage,
        "v:tracking": trackingPage, "v:evolution": evolutionPage, "v:kpi": kpiPage,
        "v:fm1": () => [blk(t("Modelo de fatores (1): notas", "Factor Model (1): scores"), ["quant"], el("div", { class: "rmst-grids" }, scoresTable({ bars: true }),
          kvt([t("Universo", "Universe"), ""], [[t("Universo", "Universe"), ts?.quant?.universe || universeOverride], [t("Fonte", "Source"), ts?.quant?.source]], { widths: ["40%", ""] })),
          ts?.quant?.note ? el("div", { class: "rms-note" }, ts.quant.note) : null)],
        "v:fm2": fm2Page,
      };
      body.replaceChildren(...build[page]());
      if (!body.isConnected) v.body.replaceChildren(body);
    }

    // ---------------------------------------------------------------- export: print / PDF and CSV
    function printPage() {
      const name = ts?.company?.name ?? tk;
      const copy = body.cloneNode(true) as HTMLElement;
      copy.querySelectorAll(".rmsc-tip").forEach((n) => n.remove());
      const root = el("div", { id: "rmst-print-root" },
        el("div", { class: "rmst-strip" }, `${secLabel(tk)} · ${name} · ${t("Tearsheet de pesquisa", "Research tearsheet")} · ${fmtDate(new Date().toISOString())}`), copy);
      document.body.append(root);
      document.body.classList.add("rmst-printing");
      const html = document.documentElement, prev = html.dataset.theme;
      html.dataset.theme = "light";
      const done = () => {
        if (prev === undefined) delete html.dataset.theme; else html.dataset.theme = prev;
        document.body.classList.remove("rmst-printing");
        root.remove();
        window.removeEventListener("afterprint", done);
      };
      window.addEventListener("afterprint", done);
      window.print();
    }
    v.setExport((): ExportData => {
      const rows: (string | number | null)[][] = [];
      const c: Company = ts?.company ?? {}, r: Research = ts?.research ?? {};
      const add = (sec: string, key: string, val: unknown, extra: unknown = null) => rows.push([sec, key, val == null ? null : typeof val === "number" ? val : valText(val), extra == null ? null : typeof extra === "number" ? extra : String(extra)]);
      const ci = "Company Information", rv = "Research View";
      add(ci, "Name", c.name); add(ci, "Country", c.country); add(ci, "Last Price", c.last, c.last_date); add(ci, "Currency", c.currency);
      add(ci, "Market Cap (USD)", c.mcap_usd ?? null); add(ci, "Sector", c.sector); add(ci, "Industry", c.industry); add(ci, "sub Industry", c.sub_industry);
      add(rv, "Recommendation", r.rec); add(rv, "Risk/Reward Ratio", r.risk_reward); add(rv, "Idea Stage", r.stage); add(rv, "Investment Theme", r.theme);
      add(rv, "Analyst Name", r.analyst); add(rv, "Last Update Date", r.last_update); add(rv, "Last Model Date", r.last_model_date); add(rv, "Initiation Date", r.init_date);
      for (const s of ts?.quant?.scores ?? []) add("Quant Scores", s.label, s.value, s.chg_1m);
      for (const e of ts?.esg ?? []) add("ESG", e.label, e.value);
      for (const x of ts?.targets ?? []) add("Targets", x.label, x.price, x.exp_return);
      add("Investment Thesis", ts?.thesis?.as_of ?? "", k.thesisText(ts?.thesis?.text));
      return { name: `rmst_${tk}`, header: [t("Seção", "Section"), t("Campo", "Field"), t("Valor", "Value"), t("Extra (1M / retorno / data)", "Extra (1M / return / date)")], rows };
    });

    // ---------------------------------------------------------------- load
    async function reload(keepPage: boolean) {
      if (!keepPage || !ts) loading(v, "RMS");
      cache.clear();
      try {
        const q = qs({ peers: peersOverride || undefined, universe: universeOverride || undefined });
        ts = await api<Tear>(`/api/rms/tearsheet/${enc(tk)}${q ? `?${q}` : ""}`, { signal: v.signal });
        paintHead();
        v.tool.replaceChildren(head);
        paintPage();
        v.body.replaceChildren(body);
        const errs = Object.keys(ts.errors ?? {});
        v.status({ source: [ts.company?.source, ts.quant?.source, "RMS"].filter(Boolean).join(" · "), ingested: ts.asof ?? new Date().toISOString(),
                   base: ts.company?.currency ? `${t("moeda", "currency")} ${ts.company.currency}` : undefined,
                   badge: errs.length ? "stale" : "fresh", badgeText: errs.length ? t(`parcial (${errs.join(", ")})`, `partial (${errs.join(", ")})`) : t("atual", "fresh") });
      } catch (e) {
        if (isAbort(e)) return;
        if (keepPage && ts) { toast(errText(e)); return; }
        showError(v, e);
      }
    }
    v.tabMenu?.(() => [
      { label: t("Atualizar", "Refresh"), run: () => void reload(true) },
      { label: t("Editar valores personalizados", "Edit Custom Data Values"), run: () => editValues() },
      { label: t("Imprimir / PDF", "Print / PDF"), run: () => printPage() },
      { label: t("Nova nota", "New note"), run: () => v.run(`NOTE NEW ${tk}`) },
    ]);
    await reload(false);
  },
});
