// HDS (shareholders: CVM FRE / SEC 13D-13G), MEMB (B3 index members and weights) and WACC (cost of capital).
import { listOf } from "../listdrag";
import { api, apiContract, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { ownBar, ownCard, ownCards, ownHead, ownSect, ownTable, ownTabs, segOf, type CardRow } from "./ownkit";
import "./ownership.css";

const p2 = (x: number | null | undefined, d = 2) => (x == null ? null : pct(x, d));
const r2 = (x: number | null | undefined, d = 2) => (x == null ? null : `${num(x, d)}%`); // values already in %
const link = (url: string, label = "↗") =>
  el("a", { href: url, target: "_blank", rel: "noopener noreferrer", title: t("Abrir na fonte", "Open at source") }, label);

// ------------------------------------------------------------------ HDS

const KIND_PT: Record<string, () => string> = {
  government: () => t("governo", "government"), foreign: () => t("estrangeiro", "foreign"), person: () => t("pessoa física", "individual"),
  fund: () => t("fundo", "fund"), company: () => t("empresa", "company"),
};

const YEARS = Array.from({ length: 6 }, (_, i) => String(new Date().getFullYear() - i));

register({
  name: "HDS",
  title: ["Acionistas", "Shareholders"],
  needsSecurity: true,
  // Tails only keep the parser from reading a tail as a ticker, which a year never is: listing YEARS here would tie
  // the metadata to the build date (scripts/fn-meta.mjs then loads the module at boot).
  tails: ["ALL"],
  aliases: ["OWN"],
  usage: "<TICKER> HDS [ALL] [ano]",
  help: [
    "Brasil: estrutura acionária do Formulário de Referência (FRE, item 15) — a versão mais recente pela brapi v2 primeiro (com o controle final e as participações da empresa; etiqueta brapi/CVM), os dados abertos da CVM quando a brapi falha e sempre que um ano é pedido — controladores e titulares de 5% ou mais de uma espécie, com quantidade e % de ON, PN e total, marcação de controlador e de acordo de acionistas, data da última alteração de cada acionista; ALL mostra a cadeia completa (acionistas dos acionistas). Mostra também ações em circulação (free float) por espécie, número de acionistas PF/PJ/institucionais e capital integralizado. Ponto no tempo: ano de referência, versão do FRE e data de recebimento pela CVM; um ano na linha (ex.: 2024) mostra o FRE daquele ano. Os dados abertos trazem só a versão mais recente de cada ano. EUA (ex.: AAPL US): beneficiários com mais de 5% pelos Schedule 13D/13G estruturados da SEC (desde dez/2024), último documento de cada declarante nos últimos 3 anos; a lista completa de institucionais (13F) está em HDSI.",
    "Brazil: shareholder structure from the Reference Form (FRE, item 15) — the latest version from brapi v2 first (with the ultimate controllers and the company's stakes; brapi/CVM tag), CVM open data when brapi fails and whenever a year is asked — controllers and holders of 5% or more of a class, with ON, PN and total quantity and %, controller and shareholder-agreement flags and each holder's last-change date; ALL shows the full chain (holders of holders). Also shows shares in free float by class, number of individual/corporate/institutional holders and paid-in capital. Point in time: reference year, FRE version and CVM receipt date; a year on the line (e.g. 2024) shows that year's FRE. Open data carries only the latest version of each year. US (e.g. AAPL US): beneficial owners above 5% from SEC structured Schedule 13D/13G filings (since Dec 2024), latest filing per reporting person over 3 years; the full institutional (13F) list is in HDSI.",
  ],
  async render(v) {
    const all = v.ctx.tails.includes("ALL");
    const year = v.ctx.tails.find((x) => YEARS.includes(x));
    const us = /\.US$/.test(v.ctx.security!);
    const keep = (extra: string[]) => v.retail([...v.ctx.tails.filter((x) => x !== "ALL" && !YEARS.includes(x)), ...extra]);
    v.tool.replaceChildren(ownTabs(v, "HDS"), ...(us ? [] : [
      el("span", { class: "tb-sep" }),
      segOf([{ label: t("Último", "Latest"), on: !year, run: () => keep(all ? ["ALL"] : []) },
             ...YEARS.slice(1).map((y) => ({ label: y, on: year === y, run: () => keep([...(all ? ["ALL"] : []), y]) }))]),
    ]));
    loading(v, us ? "SEC EDGAR" : t("CVM (Formulário de Referência)", "CVM (Reference Form)"));
    try {
      const d = await api(`/api/holders/${v.ctx.security}?${qs({ year })}`, { signal: v.signal });
      if (d.market === "US") renderUsHolders(v, d);
      else renderBrHolders(v, d, all, (a) => keep([...(a ? ["ALL"] : []), ...(year ? [year] : [])]));
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderBrHolders(v: View, d: any, all: boolean, setAll: (all: boolean) => void) {
  v.subtitle(d.name ?? d.ticker);
  const s = d.summary ?? {};
  const ff = s.free_float ?? {};
  const cls: string | null = d.share_class; // "ON" | "PN" | "UNIT"
  const rows: any[] = (d.rows ?? []).filter((r: any) => all || r.depth === 0);
  if (!rows.length) return emptyState(v, "Sem posição acionária no FRE", "No shareholder position in the FRE");
  const mark = (c: string) => (cls === c ? "own-cls" : "");
  const who = (r: any) => [r.person === "PF" ? t("Pessoa física", "Individual") : r.person === "PJ" ? t("Pessoa jurídica", "Entity") : null,
    r.nationality, r.foreign ? t("residente no exterior", "foreign resident") : null,
    r.controller ? t("controlador", "controller") : null, r.agreement ? t("acordo de acionistas", "shareholder agreement") : null,
    r.depth > 0 ? t(`nível ${r.depth} da cadeia (participação na empresa acima)`, `chain level ${r.depth} (stake in the entity above)`) : null]
    .filter(Boolean).join(" · ");
  const cols: Col<any>[] = [
    { key: "name", label: t("Acionista", "Holder"), fmt: (x, r) => `${r.depth ? "  ".repeat(r.depth) + "└ " : ""}${x}`, title: (r) => `${r.name}\n${who(r)}` },
    { key: "flags", label: "", width: "44px", raw: (r) => [r.controller ? "C" : "", r.agreement ? "A" : "", r.foreign ? "E" : ""].join(""),
      fmt: (_, r) => [r.controller ? "C" : "", r.agreement ? "A" : "", r.foreign ? "E" : ""].join(" ") || null,
      headTitle: t("C = controlador · A = acordo de acionistas · E = residente no exterior", "C = controller · A = shareholder agreement · E = foreign resident") },
    { key: "on_pct", label: "ON %", num: true, width: "70px", fmt: (x) => p2(x), cls: () => mark("ON") },
    { key: "pn_pct", label: "PN %", num: true, width: "70px", fmt: (x) => p2(x), cls: () => mark("PN") },
    { key: "total_pct", label: t("Total %", "Total %"), num: true, width: "72px", fmt: (x) => p2(x), cls: () => mark("UNIT") },
    { key: "on_qty", label: t("Ações ON", "ON shares"), num: true, width: "84px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "pn_qty", label: t("Ações PN", "PN shares"), num: true, width: "84px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "updated", label: t("Alterado em", "Changed"), width: "84px", fmt: (x) => (x ? date(x) : null),
      headTitle: t("Data da última alteração informada para o acionista", "Date of the holder's last reported change") },
  ];
  const rowClass = (r: any) => [r.depth > 0 ? "own-sub" : "", r.kind !== "holder" ? "own-rest" : "", r.controller && r.depth === 0 ? "own-ctrl" : ""].join(" ");
  const ffRows = [
    { name: t("Ações em circulação (free float)", "Free float (shares outstanding)"), on_pct: ff.on_pct, pn_pct: ff.pn_pct, total_pct: ff.total_pct,
      on_qty: ff.on_qty, pn_qty: ff.pn_qty },
    { name: t("Controladores (diretos)", "Controllers (direct)"), on_pct: s.controllers_on_pct, pn_pct: s.controllers_pn_pct, total_pct: s.controllers_total_pct },
    { name: s.capital?.computed ? t("Ações (soma do FRE, calculado)", "Shares (FRE sum, computed)") : t("Capital integralizado (ações)", "Paid-in capital (shares)"), on_qty: s.capital?.on, pn_qty: s.capital?.pn,
      total_pct: null, updated: s.capital?.approved },
  ].map((r) => ({ depth: 0, kind: "summary", ...r }));
  const versions: any[] = d.versions ?? [];
  const others = s.controllers_total_pct != null && ff.total_pct != null ? 1 - s.controllers_total_pct - ff.total_pct : null;
  fill(v.body,
    ownHead(d.ticker, d.name, [
      ["FRE", `${d.year} · v${d.version}`], [t("Recebido pela CVM", "Received by CVM"), date(d.received)],
      cls ? [t("Espécie", "Class"), cls] : null,
      ff.holders_pf != null ? [t("Acionistas", "Holders"), `PF ${num(ff.holders_pf, 0)} · PJ ${num(ff.holders_pj, 0)} · ${t("instit.", "instit.")} ${num(ff.holders_institutional, 0)}`] : null,
      d.source_used ? [t("Fonte", "Source"), el("span", { class: `badge ${d.source_used === "brapi" ? "info" : "warn"}`,
        title: d.source_used === "brapi" ? t("brapi v2 (Formulário de Referência da CVM lido pela brapi)", "brapi v2 (CVM Reference Form read by brapi)")
          : `${t("brapi indisponível, dados abertos da CVM", "brapi unavailable, CVM open data")}: ${d.brapi_error ?? ""}` }, d.source_used === "brapi" ? "brapi" : "CVM")] : null]),
    ...(d.errors ?? []).map((e: string) => el("div", { class: "note warn" }, e)),
    ownBar(t("Estrutura acionária", "Register"), t("conforme o FRE", "as reported"), [
      { label: t("Controladores", "Controllers"), value: s.controllers_total_pct, color: "var(--series-3)" },
      { label: "Free float", value: ff.total_pct, color: "var(--series-1)" },
      { label: t("Outros", "Other"), value: others != null && others > 0.005 ? others : null, color: "var(--series-5)" }], (x) => p2(x, 2) ?? "—"),
    ownCards(
      ownCard(t("Controle", "Control"), [[t("Controladores", "Controllers"), p2(s.controllers_total_pct)], ["ON", p2(s.controllers_on_pct)], ["PN", p2(s.controllers_pn_pct)]]),
      ownCard("Free float", [["ON", p2(ff.on_pct)], ["PN", p2(ff.pn_pct)], [t("Total", "Total"), p2(ff.total_pct)]],
        t("ações em circulação", "shares outstanding")),
      ownCard(s.capital?.computed ? t("Ações (soma do FRE)", "Shares (FRE sum)") : t("Capital integralizado", "Paid-in capital"), [[t("Ações ON", "ON shares"), s.capital?.on == null ? null : big(s.capital.on)],
        [t("Ações PN", "PN shares"), s.capital?.pn == null ? null : big(s.capital.pn)], [t("Aprovado em", "Approved"), s.capital?.approved ? date(s.capital.approved) : null]],
        s.capital?.computed ? t("calculado", "computed") : null),
      (d.ultimate_controllers ?? []).length ? ownCard(t("Controle final", "Ultimate control"), (d.ultimate_controllers as any[]).slice(0, 4).map((u): CardRow =>
        [u.name ?? "—", u.symbol ?? KIND_PT[u.kind]?.() ?? u.kind ?? null]), "brapi") : null,
      (d.stakes ?? []).length ? ownCard(t("Participações da empresa", "Company's stakes"), (d.stakes as any[]).slice(0, 5).map((x): CardRow =>
        [x.company?.symbol ?? x.company?.name ?? "—", x.totalPercent == null ? null : `${r2(x.totalPercent)}${x.isController ? " · C" : ""}`, "", x.company?.name]), "brapi") : null),
    ownSect(t("Maiores acionistas", "Largest holders"), el("div", { class: "chips" },
      segOf([{ label: t("Diretos", "Direct"), on: !all, run: () => setAll(false) },
             { label: t("Cadeia completa", "Full chain"), on: all, run: () => setAll(true),
               title: t("Inclui os acionistas dos acionistas (cadeia de controle)", "Includes holders of holders (control chain)") }]),
      d.link ? el("button", { class: "btn sm", title: versions.map((x) => `v${x.version} · ${t("recebido", "received")} ${date(x.received)}`).join("\n") || undefined,
        onclick: () => window.open(d.link, "_blank", "noopener") }, t("Abrir FRE ↗", "Open FRE ↗")) : null,
      el("button", { class: "btn sm", title: t("Rede de participações (brapi v2): quem detém quem, para cima e para baixo", "Ownership network (brapi v2): who holds whom, up and down"),
        onclick: () => v.run(`${d.ticker} OWNN`) }, t("Rede ↗", "Network ↗")))),
    ownTable(table(rows, cols, { fit: true, rowClass })),
    ownSect(t("Resumo", "Summary")),
    ownTable(table(ffRows, cols, { fit: true, rowClass: () => "own-total" })),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.setExport(() => tableExport(`${d.ticker}_acionistas_fre${d.year}`, d.rows ?? [], [{ key: "depth", label: t("Nível", "Level") }, ...cols]));
  v.status({ source: `${d.source} · FRE ${d.year} v${d.version}`, published: d.received, ingested: d.ingested_at,
             base: t("% das ações em circulação de cada espécie", "% of each class outstanding"), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

function renderUsHolders(v: View, d: any) {
  v.subtitle(d.name ?? d.ticker);
  const rows: any[] = d.rows ?? [];
  const cols: Col<any>[] = [
    { key: "name", label: t("Declarante", "Reporting person"), title: (r) => `${r.name}${r.joint > 1 ? ` · ${t("declaração conjunta", "joint filing")} (${r.joint})` : ""}` },
    { key: "pct", label: t("% da classe", "% of class"), num: true, width: "84px", fmt: (x) => p2(x) },
    { key: "shares", label: t("Ações", "Shares"), num: true, width: "90px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "type", label: t("Tipo", "Type"), width: "50px",
      headTitle: t("Tipo do declarante na SEC (IA = gestor, IN = pessoa física, HC = holding, BD = corretora…)", "SEC reporting-person type (IA = adviser, IN = individual, HC = holding co., BD = broker-dealer…)") },
    { key: "form", label: t("Documento", "Form"), width: "112px" },
    { key: "event_date", label: t("Evento", "Event"), width: "84px", fmt: (x) => (x ? date(x) : null) },
    { key: "filed", label: t("Entregue", "Filed"), width: "84px", fmt: (x) => (x ? date(x) : null) },
    { key: "class", label: t("Classe", "Class") },
    { key: "link", label: "", width: "28px", fmt: (x) => (x ? link(x) : null) },
  ];
  const legacy: any[] = d.legacy ?? [];
  fill(v.body,
    ownHead(d.ticker, d.name, [[t("Declarantes acima de 5%", "Reporters above 5%"), String(rows.filter((r) => r.above_5).length)],
      [t("Documentos lidos", "Filings read"), d.filings_read == null ? null : String(d.filings_read)], d.as_of ? [t("Mais recente", "Latest"), date(d.as_of)] : null]),
    ...(d.errors ?? []).map((e: string) => el("div", { class: "note warn", title: e }, t("Falha ao ler um documento", "Failed to read a filing"))),
    ownSect(t("Beneficiários (Schedule 13D/13G)", "Beneficial owners (Schedule 13D/13G)")),
    rows.length ? ownTable(table(rows, cols, { fit: true, sortable: true, rowClass: (r) => (r.above_5 ? "" : "own-rest") }))
      : el("div", { class: "empty" }, t("Nenhum Schedule 13D/13G estruturado nos últimos 3 anos", "No structured Schedule 13D/13G in the last 3 years")),
    legacy.length ? ownSect(t("Documentos anteriores (texto livre, não lidos)", "Earlier filings (free text, not parsed)")) : null,
    legacy.length ? ownTable(table(legacy, [
      { key: "filed", label: t("Entregue", "Filed"), fmt: (x) => date(x) }, { key: "form", label: t("Documento", "Form") },
      { key: "link", label: "", fmt: (x) => link(x) }])) : null,
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.setExport(() => tableExport(`${d.ticker}_13d13g`, rows, cols));
  v.status({ source: d.source, published: d.as_of, ingested: d.ingested_at, base: t("% da classe na data do evento", "% of class at event date"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

// ------------------------------------------------------------------ MEMB

const MAIN_INDEXES = ["IBOV", "IBXX", "IBXL", "SMLL", "IDIV", "IFIX", "MLCX", "IBRA"];

register({
  name: "MEMB",
  title: ["Composição de índices", "Index members"],
  tails: [...MAIN_INDEXES, "SETOR"],
  usage: "MEMB [IBOV|IBXX|IBXL|SMLL|IDIV|IFIX|…] [SETOR]",
  help: [
    "Carteira do dia de um índice da B3 (padrão Ibovespa): ticker, empresa, tipo da ação, quantidade teórica, peso (% publicado pela B3) e setor/subsetor da classificação B3. SETOR agrupa os pesos por setor. Clique num ticker para carregá-lo nos painéis do mesmo grupo. Outros índices: IBXX (IBrX 100), IBXL (IBrX 50), SMLL, MLCX, IBRA, IDIV, IFIX, IGCX, ITAG, ICO2, ISEE, IFNC, IMAT, INDX, ICON, IEEX, UTIL, IMOB, AGFS, BDRX, IVBX. Os pesos mudam com os preços; as quantidades mudam nos rebalanceamentos quadrimestrais e em eventos societários. Cache de algumas horas; fonte: B3 (carteira do dia).",
    "Portfolio of the day of a B3 index (default Ibovespa): ticker, company, share type, theoretical quantity, weight (% published by B3) and B3 sector/subsector. SETOR groups weights by sector. Click a ticker to load it into the panels of the same group. Other indices: IBXX (IBrX 100), IBXL (IBrX 50), SMLL, MLCX, IBRA, IDIV, IFIX, IGCX, ITAG, ICO2, ISEE, IFNC, IMAT, INDX, ICON, IEEX, UTIL, IMOB, AGFS, BDRX, IVBX. Weights move with prices; quantities change at the four-monthly rebalances and on corporate events. Cached for a few hours; source: B3 (portfolio of the day).",
  ],
  examples: ["MEMB IBOV", "MEMB SMLL", "MEMB IBXX SETOR"],
  async render(v) {
    const tails = v.ctx.tails;
    const index = tails.find((x) => x !== "SETOR") ?? "IBOV";
    const bySector = tails.includes("SETOR");
    const go = (idx: string, sec = bySector) => v.retail([idx, ...(sec ? ["SETOR"] : [])]);
    const other = el("input", { class: "field sm", placeholder: t("outro índice (ITAG…)", "other index (ITAG…)"), style: { width: "130px", textTransform: "uppercase" } }) as HTMLInputElement;
    other.addEventListener("keydown", (e) => { if (e.key === "Enter" && other.value.trim()) go(other.value.trim().toUpperCase()); });
    const load = async (refresh = false) => {
      loading(v, "B3");
      try {
        const d = await api(`/api/members/${encodeURIComponent(index)}?${qs({ refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        renderMembers(v, d, bySector);
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(
      segOf(MAIN_INDEXES.map((x) => ({ label: x, on: x === index, run: () => go(x) }))),
      el("span", { class: "tb-gap" }), other,
      el("span", { class: "tb-sep" }),
      el("button", { class: `chip ${bySector ? "on" : ""}`, onclick: () => go(index, !bySector) }, t("Por setor", "By sector")),
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a B3", "Bypass cache and query B3") }, t("Atualizar", "Refresh")));
    await load();
  },
});

function renderMembers(v: View, d: any, bySector: boolean) {
  v.subtitle(`${d.name} (${d.index})`);
  const rows: any[] = d.rows ?? [];
  if (!rows.length) return emptyState(v, "Carteira vazia", "Empty portfolio", ["MEMB IBOV"]);
  v.setList?.(() => listOf("MEMB", t(`Membros ${d.index}`, `${d.index} members`), rows, (r) => r.ticker, "equity", (r) => r.company ?? r.name));
  const tickerLink = (x: string) => el("a", { href: "#", class: "own-name", title: t("Carregar no grupo de painéis", "Load into the panel group"),
                                              onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(x); } }, x);
  const cols: Col<any>[] = [
    { key: "rank", label: "#", num: true, width: "38px" },
    { key: "ticker", label: "Ticker", width: "70px", fmt: (x) => tickerLink(x) , raw: (r) => r.ticker },
    { key: "name", label: t("Empresa", "Company"), width: "150px" },
    { key: "type", label: t("Tipo", "Type"), width: "90px" },
    { key: "qty", label: t("Qtde. teórica", "Theor. qty"), num: true, width: "96px", fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "weight", label: t("Peso", "Weight"), num: true, width: "70px", fmt: (x) => p2(x, 3) },
    { key: "sector", label: t("Setor", "Sector") },
    { key: "subsector", label: t("Subsetor", "Subsector") },
  ];
  const secCols: Col<any>[] = [
    { key: "sector", label: t("Setor", "Sector") },
    { key: "count", label: t("Ativos", "Members"), num: true, width: "70px" },
    { key: "weight", label: t("Peso", "Weight"), num: true, width: "80px", fmt: (x) => p2(x, 2) },
  ];
  const effN = d.hhi ? 1 / d.hhi : null;
  fill(v.body,
    ownHead(d.index, d.name, [[t("Carteira de", "Portfolio of"), date(d.date)], [t("Ativos", "Members"), String(d.count)], ["Top 10", p2(d.top10_weight)],
      effN != null ? [t("Nº efetivo", "Effective N"), num(effN, 1), t("Calculado: 1 ÷ Σ peso² (Herfindahl)", "Computed: 1 ÷ Σ weight² (Herfindahl)")] : null]),
    Math.abs((d.total_weight ?? 1) - 1) > 0.002 ? el("div", { class: "note warn" }, `${t("Soma dos pesos", "Sum of weights")}: ${p2(d.total_weight)}`) : null,
    bySector ? ownSect(t("Setores", "Sectors")) : null,
    bySector ? ownTable(table(d.sectors ?? [], secCols, { sortable: true, fit: true })) : null,
    ownSect(t("Ativos", "Members")),
    ownTable(table(rows, cols, { sortable: true, fit: true, onRow: (r) => v.link(r.ticker) })),
    el("div", { class: "note" }, d.basis ?? ""));
  v.setExport(() => tableExport(`${d.index}_carteira_${d.date ?? ""}`, rows, cols));
  v.status({ source: d.source, published: d.date, ingested: d.ingested_at, base: t("peso B3 da carteira do dia", "B3 weight, portfolio of the day"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
}

// ------------------------------------------------------------------ WACC

interface Field { key: string; pt: string; en: string; scale?: number; digits: number }
/** Today's date in the user's time zone (toISOString is UTC: after 21:00 in Brazil it is already tomorrow). */
const localDay = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const WBASIS: Record<string, [string, string]> = {
  historical: ["histórico", "historical"], current: ["atual", "current"], convention: ["convenção", "convention"],
  user: ["premissa sua", "your assumption"], missing: ["sem dado", "no data"],
};
const FIELDS: Field[] = [
  { key: "rf", pt: "rf (% a.a.)", en: "rf (% p.a.)", digits: 2 },
  { key: "beta", pt: "Beta", en: "Beta", digits: 2 },
  { key: "erp", pt: "Prêmio de risco (ERP %)", en: "Equity risk premium (ERP %)", digits: 2 },
  { key: "crp", pt: "Risco-país (CRP %)", en: "Country risk (CRP %)", digits: 2 },
  { key: "kd", pt: "Kd antes do IR (%)", en: "Pre-tax Kd (%)", digits: 2 },
  { key: "tax", pt: "Alíquota IR (%)", en: "Tax rate (%)", digits: 1 },
  { key: "infl", pt: "Inflação implícita (%)", en: "Implied inflation (%)", digits: 2 },
  { key: "e", pt: "E — valor de mercado (bi)", en: "E — market cap (bn)", scale: 1e9, digits: 2 },
  { key: "d", pt: "D — dívida (bi)", en: "D — debt (bn)", scale: 1e9, digits: 2 },
];

register({
  name: "WACC",
  title: ["Custo de capital (WACC)", "Cost of capital (WACC)"],
  needsSecurity: true,
  usage: "<TICKER> WACC",
  help: [
    "Calculadora de custo de capital: Ke pelo CAPM (rf + β × ERP + CRP), Kd após IR, pesos de capital próprio e de terceiros e WACC, nominal e real. Todos os insumos aparecem com a fonte e podem ser editados (Enter recalcula): rf = DI1 pré interpolado em 10 anos (EUA: Treasury 10 anos); beta = BETA semanal de 2 anos vs Ibovespa (EUA: SPY); ERP = 5,0% convencional, não é estimativa de mercado; CRP = 0 porque o rf local já embute o risco-país (use CRP só com rf em dólar); Kd = despesas financeiras ÷ dívida bruta média do último DFP (aproximação; fora de 1–40% usa rf + 2 p.p.); IR 34% (EUA 21% federal); E = valor de mercado; D = dívida líquida do último balanço (ou bruta). Real = (1 + nominal) ÷ (1 + inflação implícita DI1 × NTN-B) − 1. Bancos e seguradoras: D = 0 (WACC = Ke).",
    "Cost-of-capital calculator: CAPM Ke (rf + β × ERP + CRP), after-tax Kd, equity and debt weights and WACC, nominal and real. Every input is shown with its source and is editable (Enter recalculates): rf = DI1 pre rate interpolated at 10 years (US: 10-year Treasury); beta = weekly 2-year BETA vs Ibovespa (US: SPY); ERP = conventional 5.0%, not a market estimate; CRP = 0 since a local rf already prices country risk (use CRP only with a USD rf); Kd = financial expenses ÷ average gross debt from the latest DFP (approximation; outside 1–40% uses rf + 2 pp); tax 34% (US 21% federal); E = market cap; D = net debt from the latest balance sheet (or gross). Real = (1 + nominal) ÷ (1 + DI1 × NTN-B implied inflation) − 1. Banks and insurers: D = 0 (WACC = Ke).",
  ],
  async render(v) {
    const params: Record<string, string> = {};
    let basis = "net";
    // As of a past date every default is the value of that day (no data after it); hybrid fills gaps with today's, marked.
    const asofIn = el("input", { type: "date", class: "field sm", max: localDay(), style: { width: "130px" },
      title: t("Data-base: insumos como eram nesse dia. Vazio = hoje.", "As of: inputs as they were that day. Empty = today.") }) as HTMLInputElement;
    const hybridIn = el("input", { type: "checkbox", class: "switch", disabled: true,
      title: t("Híbrido: insumo sem dado na data usa o valor atual, marcado", "Hybrid: an input with no data on the date uses today's value, marked") }) as HTMLInputElement;
    const run = async (refresh = false) => {
      if (!v.body.querySelector(".own-form")) loading(v, t("curvas, BETA, FIN e cotação", "curves, BETA, FIN and quote"));
      try {
        const d: any = await apiContract("wacc.v1", `/api/wacc/${v.ctx.security}?${qs({ ...params, debt: basis, refresh: refresh ? 1 : undefined,
          asof: asofIn.value || undefined, mode: asofIn.value && hybridIn.checked ? "hybrid" : undefined })}`, { signal: v.signal });
        renderWacc(v, d, params, (b) => { basis = b; void run(); }, () => void run());
      } catch (e) {
        showError(v, e);
      }
    };
    asofIn.addEventListener("change", () => { hybridIn.disabled = !asofIn.value; void run(); });
    hybridIn.addEventListener("change", () => void run());
    v.tool.replaceChildren(
      el("label", {}, t("Data-base", "As of"), asofIn), el("label", {}, t("Híbrido", "Hybrid"), hybridIn),
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn", onclick: () => { for (const k of Object.keys(params)) delete params[k]; basis = "net"; void run(); } },
        t("Restaurar padrões", "Reset defaults")),
      el("button", { class: "btn", onclick: () => void run(true), title: t("Recalcular os padrões (curvas, beta, balanço)", "Recompute defaults (curves, beta, balance sheet)") },
        t("Atualizar", "Refresh")));
    await run();
  },
});

function renderWacc(v: View, d: any, params: Record<string, string>, setBasis: (b: string) => void, rerun: () => void) {
  v.subtitle(d.name ?? d.ticker);
  const inp = d.inputs;
  const res = d.result;
  const cur = d.currency === "USD" ? "US$" : "R$";
  const form = el("div", { class: "form own-form" },
    ...FIELDS.map((f) => {
      const x = inp[f.key];
      const plain = (n: number | null) => (n == null ? "" : String(Number((n / (f.scale ?? 1)).toFixed(f.digits))));
      const box = el("input", { value: x.edited ? plain(x.value) : "", placeholder: x.default == null ? t("informe", "enter") : plain(x.default),
                                class: `field sm own-w${x.edited ? " own-edited" : ""}`,
                                title: [x.source, x.date ? date(x.date) : null, x.note].filter(Boolean).join(" · ") }) as HTMLInputElement;
      const commit = () => {
        const raw = box.value.trim().replace(/\s/g, "");
        if (!raw) delete params[f.key];
        else {
          // "1234.5", "1234,5" or pt-BR "1.234,5"; big values entered in billions.
          const n = Number(raw.includes(",") ? (raw.includes(".") ? raw.replace(/\./g, "") : raw).replace(",", ".") : raw);
          if (!Number.isFinite(n)) return box.setCustomValidity(t("número inválido", "invalid number"));
          params[f.key] = String(n * (f.scale ?? 1));
        }
        rerun();
      };
      box.addEventListener("keydown", (e) => { if (e.key === "Enter") commit(); });
      box.addEventListener("change", commit);
      return el("label", {}, `${t(f.pt, f.en)}${f.scale ? ` ${cur}` : ""}`, box,
        el("span", { class: "src", title: [x.source, x.note].filter(Boolean).join(" · ") }, x.edited ? t("editado", "edited") : x.source));
    }),
    el("label", {}, t("Base da dívida", "Debt basis"),
      el("select", { class: "field sm", onchange: (e: Event) => setBasis((e.target as HTMLSelectElement).value) },
        el("option", { value: "net", selected: d.debt_basis === "net" }, t("líquida", "net")),
        el("option", { value: "gross", selected: d.debt_basis === "gross" }, t("bruta", "gross")))));

  const val = (k: string) => inp[k].value;
  const f2 = (x: number | null | undefined, dg = 2) => (x == null ? "—" : num(x, dg));
  const formulas = el("div", {},
    el("div", { class: "own-formula" }, `Ke = rf + β × ERP + CRP = ${f2(val("rf"))} + ${f2(val("beta"))} × ${f2(val("erp"))} + ${f2(val("crp"))} = `,
      el("b", {}, r2(res.ke) ?? "—")),
    el("div", { class: "own-formula" }, `Kd × (1 − t) = ${f2(val("kd"))} × (1 − ${f2(val("tax"), 1)}%) = `, el("b", {}, r2(res.kd_after_tax) ?? "—")),
    el("div", { class: "own-formula" }, `WACC = ${p2(res.we, 1) ?? "—"} × Ke + ${p2(res.wd, 1) ?? "—"} × Kd' = `, el("b", {}, r2(res.wacc) ?? "—"),
      res.wacc_real != null ? `  ·  ${t("real", "real")} ${r2(res.wacc_real)}` : ""));

  const outRows = [
    { item: t("Ke (CAPM)", "Ke (CAPM)"), nominal: res.ke, real: res.ke_real },
    { item: t("Kd após IR", "After-tax Kd"), nominal: res.kd_after_tax, real: res.kd_after_tax_real },
    { item: "WACC", nominal: res.wacc, real: res.wacc_real, total: true },
  ];
  const outCols: Col<any>[] = [
    { key: "item", label: "" },
    { key: "nominal", label: t("Nominal (% a.a.)", "Nominal (% p.a.)"), num: true, fmt: (x) => r2(x) },
    { key: "real", label: t("Real (% a.a.)", "Real (% p.a.)"), num: true, fmt: (x) => r2(x) },
  ];
  const wRows = [
    { item: t("Peso do capital próprio E/(D+E)", "Equity weight E/(D+E)"), v: p2(res.we, 1) },
    { item: t("Peso da dívida D/(D+E)", "Debt weight D/(D+E)"), v: p2(res.wd, 1) },
    { item: "D/E", v: res.d_e == null ? null : num(res.d_e, 2) },
    { item: t("β × ERP", "β × ERP"), v: r2(res.beta_premium) },
  ];
  const srcRows = FIELDS.map((f) => ({ ...inp[f.key], key: f.key, label: t(f.pt, f.en), scale: f.scale, digits: f.digits }));
  const fmtIn = (x: any, r: any) => (x == null ? null : r.scale ? `${cur} ${big(x)}` : num(x, r.digits));
  const srcCols: Col<any>[] = [
    { key: "label", label: t("Insumo", "Input"), width: "180px" },
    { key: "value", label: t("Usado", "Used"), num: true, width: "100px", fmt: fmtIn, cls: (_, r) => (r.edited ? "own-cls" : "") },
    { key: "default", label: t("Padrão", "Default"), num: true, width: "100px", fmt: fmtIn },
    { key: "source", label: t("Fonte do padrão", "Default source") },
    { key: "date", label: t("Data", "Date"), width: "84px", fmt: (x) => (x ? date(x) : null) },
    { key: "basis", label: t("Base", "Basis"), width: "90px", cls: (_, r) => (r.hybrid || r.basis === "missing" ? "down" : ""),
      fmt: (x, r) => (x == null ? null : `${WBASIS[x] ? t(WBASIS[x][0], WBASIS[x][1]) : x}${r.hybrid ? t(" · HÍBRIDO", " · HYBRID") : ""}`) },
    { key: "note", label: t("Obs.", "Note") },
  ];
  const kc = d.extra?.kd_calc;
  const bal = d.extra?.balance;
  const rfReal = d.extra?.rf_real;
  const errs = Object.entries(d.errors ?? {});
  const tipOf = (x: any) => [x?.source, x?.date ? date(x.date) : null].filter(Boolean).join(" · ") || undefined;
  fill(v.body,
    ownHead(d.ticker, d.name, [d.sector ? [t("Setor", "Sector"), d.sector] : null,
      rfReal?.value != null ? [t("rf real", "real rf"), r2(rfReal.value)] : null,
      inp.beta?.beta_adj != null ? [t("β ajustado", "adj. β"), num(inp.beta.beta_adj, 2)] : null,
      d.asof ? [d.mode === "hybrid" ? t("HÍBRIDO", "HYBRID") : t("Histórico", "Historical"), date(d.asof)] : null,
      d.financial ? [t("Financeira", "Financial"), t("D = 0", "D = 0")] : null]),
    d.mode === "hybrid" && d.asof ? el("div", { class: "note warn" }, t(`Dados atuais em: ${d.coverage?.hybrid?.join(", ")}`, `Current data in: ${d.coverage?.hybrid?.join(", ")}`)) : null,
    d.coverage?.status === "incomplete" ? el("div", { class: "note warn" }, `${t("Cobertura incompleta", "Incomplete coverage")}: ${d.coverage.missing.join(", ")}`) : null,
    d.missing?.length ? el("div", { class: "note warn" }, `${t("Faltam", "Missing")}: ${d.missing.join(", ")}`) : null,
    ...errs.map(([k, e]) => el("div", { class: "note warn", title: String(e) }, `${k}: ${t("falhou", "failed")}`)),
    ownCards(
      ownCard("WACC", [[t("Nominal", "Nominal"), r2(res.wacc)], [t("Real", "Real"), r2(res.wacc_real)]]),
      ownCard(t("Custo do capital", "Cost of capital"), [["Ke (CAPM)", r2(res.ke), "", tipOf(inp.rf)], [t("Kd após IR", "After-tax Kd"), r2(res.kd_after_tax)],
        ["β × ERP", r2(res.beta_premium)]]),
      ownCard(t("Estrutura de capital", "Capital structure"), wRows.map((r) => [r.item, r.v] as [string, string | null]))),
    ownSect(t("Insumos (Enter recalcula)", "Inputs (Enter recalculates)")),
    form, formulas,
    ownSect(t("Resultado", "Result")),
    ownTable(table(outRows, outCols, { rowClass: (r) => (r.total ? "own-total" : "") })),
    ownSect(t("Insumos e fontes", "Inputs and sources")),
    ownTable(table(srcRows, srcCols, { fit: true })),
    kc || bal ? el("dl", { class: "kv" },
      bal ? [el("dt", {}, t("Balanço", "Balance sheet")), el("dd", {},
        `${bal.label ?? ""} ${date(bal.date)} · ${t("dívida bruta", "gross debt")} ${cur} ${big(bal.gross_debt)} · ${t("caixa", "cash")} ${cur} ${big(bal.cash)} · ${t("líquida", "net")} ${cur} ${big(bal.net_debt)}`)] : null,
      kc ? [el("dt", {}, t("Kd implícito", "Implied Kd")), el("dd", {},
        `${kc.period ?? ""}: ${kc.account ?? "—"} ${kc.interest == null ? "—" : big(Math.abs(kc.interest))} ÷ ${t("dívida média", "avg. debt")} ` +
        `${big(kc.debt_end != null && kc.debt_start != null ? (kc.debt_end + kc.debt_start) / 2 : kc.debt_end)}${kc.unit === "MIL" ? t(" (R$ mil)", " (R$ thousand)") : ""} = ${r2(kc.kd) ?? "—"}`)] : null) : null,
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.setExport(() => {  // set with the render: the table and its manifest always come from the same answer
    const main = tableExport(`${d.ticker}_wacc`, srcRows, srcCols);
    return { ...main, rows: [...main.rows, ...outRows.map((r) => [r.item, r.nominal, r.real, "", "", ""])] };
  }, { manifests: [d.manifest] });
  v.status({ source: [inp.rf?.source, inp.beta?.source].filter(Boolean).join(" · "), published: inp.rf?.date, ingested: d.computed_at,
             base: t("CAPM · nominal e real", "CAPM · nominal and real"), badge: "fresh", badgeText: t("calculado", "computed") });
}
