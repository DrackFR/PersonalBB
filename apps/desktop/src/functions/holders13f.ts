// HDSI: institutional holders of a US stock from the SEC Form 13F data sets, and each manager's reported portfolio.
// The base (~100 MB per quarter) is downloaded only when the user presses the button (POST /api/13f/build); every GET
// here is read-only.
import { api, post, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { ExportData, View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

function ensureStyle() {
  if (document.getElementById("hdsi-style")) return;
  document.head.append(el("style", { id: "hdsi-style" },
    ".hdsi-build { padding: 12px; display: flex; flex-direction: column; gap: 8px; max-width: 720px; }" +
    ".hdsi-build p { margin: 0; color: var(--text-secondary); line-height: 1.4; }" +
    ".hdsi-bar { height: 6px; background: var(--bg-raised); border: 1px solid var(--border); }" +
    ".hdsi-bar > div { height: 100%; background: var(--accent); width: 0; }" +
    ".hdsi-phase { font-size: 12px; color: var(--text-muted); font-variant-numeric: tabular-nums; }" +
    "table.grid td.hdsi-mgr { cursor: pointer; text-decoration: underline dotted; }" +
    "table.grid tr.hdsi-new td:first-child { font-weight: 600; }" +
    ".hdsi-search { display: flex; flex-direction: column; gap: 4px; }"));
}

const usd = (x: number | null | undefined) => (x == null ? null : `US$ ${big(x)}`);
const shares = (x: number | null | undefined) => (x == null ? null : big(x));
const signed = (x: number | null | undefined) => (x == null ? null : `${x > 0 ? "+" : ""}${big(x)}`);
const chg = (r: any) =>
  r.change === "new" ? t("nova", "new") : r.change === "no_prev_filing" ? t("s/ 13F ant.", "no prior 13F") : signed(r.change_shares);
// the row's own click opens the manager portfolio: keep a click on ↗ from also reaching it (as system.ts does)
const link = (url: string) => el("a", { href: url, target: "_blank", rel: "noopener noreferrer", title: t("Abrir na SEC", "Open at SEC"),
                                        onclick: (e: Event) => e.stopPropagation() }, "↗");
const POLL_MS = 1500;
const HOLDERS_LIMIT = 500;  // the route's maximum; a longer list is flagged "top N of M" (d.truncated)

// Screen generation per view: every screen change bumps it, and a build poller started for an older screen stops
// instead of replacing whatever the user opened since (manager, search, holders) when the build ends.
const gen = new WeakMap<View, number>();
const bump = (v: View) => { const n = (gen.get(v) ?? 0) + 1; gen.set(v, n); return n; };

// Screens without a table must not keep the previous screen's Export/Copy/SNAP. Panel.setExport stores null as
// "nothing to export" (View.setExport is typed non-nullable in types.ts, which is not widened here).
const clearExport = (v: View) => (v.setExport as (fn: (() => ExportData) | null) => void)(null);

register({
  name: "HDSI",
  title: ["Institucionais (13F)", "Institutional holders (13F)"],
  needsSecurity: true,
  usage: "<TICKER> US HDSI",
  examples: ["AAPL US HDSI", "MSFT US HDSI", "NVDA US HDSI"],
  help: [
    "Gestoras institucionais que declaram a ação americana no Formulário 13F da SEC: ranking por valor declarado, com nome e CIK da gestora, ações, valor em US$, % do total declarado pelos institucionais, variação de ações contra o trimestre anterior (nova posição, aumento, redução e quem zerou), valor em puts/calls à parte e marcação de emendas (RESTATEMENT substitui o original; NEW HOLDINGS soma). Clique numa gestora para ver a carteira 13F dela (top posições por valor, emissor, CUSIP, ticker, % da carteira, variação e posições zeradas); a busca acha gestoras pelo nome. O 13F é trimestral, entregue até 45 dias após o fim do trimestre, e cobre só posições compradas em ações listadas nos EUA de gestoras com mais de US$100 milhões — sem vendas a descoberto, sem investidores menores; opções ficam fora das ações e do valor; valores em US$ pelo preço de fim de trimestre. A base vem dos conjuntos de dados 13F da SEC (≈100 MB por trimestre), baixados uma vez quando você clica em \"Baixar base 13F\"; o ticker vira CUSIP pelos arquivos de fails-to-deliver da SEC. Só ações americanas (ex.: AAPL US); para a B3 use HDS e FHLD.",
    "Institutional managers reporting the US stock on SEC Form 13F: ranked by reported value, with manager name and CIK, shares, value in US$, % of the total reported by institutions, share change against the previous quarter (new position, increase, decrease and who sold out), put/call value shown apart and amendment flags (RESTATEMENT replaces the original; NEW HOLDINGS adds). Click a manager to see its 13F portfolio (top positions by value, issuer, CUSIP, ticker, % of portfolio, change and positions sold out); the search finds managers by name. 13F is quarterly, filed up to 45 days after quarter end, and covers only long positions in US-listed equities of managers with over US$100 million — no short positions, no smaller investors; options are excluded from shares and value; values in US$ at quarter-end prices. The base comes from the SEC Form 13F data sets (≈100 MB per quarter), downloaded once when you click \"Download 13F base\"; the ticker is mapped to a CUSIP through the SEC fails-to-deliver files. US stocks only (e.g. AAPL US); for B3 use HDS and FHLD.",
  ],
  async render(v) {
    ensureStyle();
    const sec = v.ctx.security!;
    if (!/\.US$/.test(sec)) {
      return emptyState(v,
        `${sec}: o 13F cobre só ações listadas nos EUA. Para a B3 use HDS (acionistas, CVM) ou FHLD (fundos que detêm a ação).`,
        `${sec}: 13F covers US-listed stocks only. For B3 use HDS (shareholders, CVM) or FHLD (funds holding the stock).`,
        ["AAPL US HDSI", `${sec} HDS`, `FHLD ${sec}`]);
    }
    let cusip = "";
    const search = el("input", { placeholder: t("buscar gestora…", "search manager…"), style: { width: "150px" } }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") void showSearch(v, search.value.trim(), () => void load()); });
    const cusipIn = el("input", { placeholder: "CUSIP", maxlength: "9", style: { width: "90px", textTransform: "uppercase" },
                                  title: t("Força o CUSIP se o ticker for mapeado errado", "Force the CUSIP when the ticker maps wrongly") }) as HTMLInputElement;
    cusipIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { cusip = cusipIn.value.trim().toUpperCase(); void load(); } });
    v.tool.replaceChildren(
      el("button", { class: "chip", onclick: () => void load() }, t("Detentores", "Holders")),
      el("span", { style: { width: "6px" } }), search, cusipIn,
      el("button", { class: "btn", title: t("Procura um conjunto 13F mais novo na SEC e reconstrói a base", "Look for a newer 13F set at the SEC and rebuild the base"),
                     onclick: () => void startBuild(v, { refresh: true }, () => void load()) }, t("Atualizar base", "Update base")));
    const load = async () => {
      const my = bump(v);
      clearExport(v);
      loading(v, "SEC 13F");
      try {
        const d = await api(`/api/13f/holders/${encodeURIComponent(sec)}?${qs({ cusip: cusip || undefined, limit: HOLDERS_LIMIT })}`, { signal: v.signal });
        if (gen.get(v) !== my) return;  // the user opened another screen meanwhile
        if (d.state !== "ready") return renderBuild(v, d, () => void load());
        renderHolders(v, d, (cik) => void showManager(v, cik, () => void load()));
      } catch (e) {
        if (gen.get(v) === my) showError(v, e);
      }
    };
    await load();
  },
});

// ------------------------------------------------------------------ build (download) panel

function progressLine(j: any): string {
  if (!j) return "";
  const parts = [j.phase ?? j.state];
  if (j.bytes_total) parts.push(`${num(j.bytes_done / 1048576, 0)} / ${num(j.bytes_total / 1048576, 0)} MB`);
  else if (j.bytes_done) parts.push(`${num(j.bytes_done / 1048576, 0)} MB`);
  if (j.rows) parts.push(`${big(j.rows)} ${t("linhas", "rows")}`);
  return parts.join(" · ");
}

function renderBuild(v: View, d: any, done: () => void) {
  const my = bump(v);
  clearExport(v);
  v.subtitle(t("Base 13F", "13F base"));
  const running = d.state === "building";
  const failed = !running && d.job?.state === "error";
  const base = d.base ?? null;  // a built base stays in use while a refresh runs or after it failed
  const bar = el("div");
  const phase = el("div", { class: "hdsi-phase" }, progressLine(d.job));
  let intro: (Node | null)[];
  if (base) {
    const per = date(base.latest_period);
    intro = [
      el("p", {}, running
        ? t(`Atualizando a base 13F (trimestre ${per})… A base atual continua disponível em Detentores.`,
            `Updating the 13F base (quarter ${per})… The current base is still available under Holders.`)
        : failed
          ? t(`Falha na atualização — a base anterior (${per}) continua em uso.`, `Update failed — the previous base (${per}) is still in use.`)
          : t(`Base 13F do trimestre ${per}.`, `13F base for quarter ${per}.`)),
      el("div", {}, el("button", { class: "chip", onclick: done }, t("← Detentores", "← Holders"))),
    ];
  } else {
    const prev = el("input", { type: "checkbox", checked: true }) as HTMLInputElement;
    const btn = el("button", { class: "btn", disabled: running ? true : undefined }, t("Baixar base 13F (≈100 MB)", "Download 13F base (≈100 MB)")) as HTMLButtonElement;
    btn.onclick = () => { btn.disabled = true; void startBuild(v, { previous: prev.checked }, done); };
    intro = [
      el("p", {}, t(
        "A base de detentores 13F ainda não está no seu computador. Ela vem dos conjuntos de dados trimestrais do Formulário 13F da SEC (≈100 MB por trimestre, domínio público) e é baixada uma única vez; depois as consultas são locais. Leva alguns minutos.",
        "The 13F holders base is not on this computer yet. It comes from the SEC's quarterly Form 13F data sets (≈100 MB per quarter, public domain) and is downloaded once; queries are local afterwards. It takes a few minutes.")),
      el("label", {}, prev, " ", t("Incluir o trimestre anterior (+≈100 MB) para a coluna de variação", "Include the previous quarter (+≈100 MB) for the change column")),
      el("div", {}, btn),
    ];
  }
  fill(v.body, el("div", { class: "hdsi-build" },
    ...intro,
    running || d.job ? el("div", { class: "hdsi-bar" }, bar) : null,
    phase,
    d.job?.error ? el("div", { class: "err", role: "alert" }, d.job.error) : null));
  const badge = failed || (!running && d.state === "error") ? { badge: "error" as const, badgeText: t("erro", "error") }
    : !base ? { badge: "stale" as const, badgeText: t("sem base", "no base") }
    : sourceBadge(d.source, base.built_at, 60 * 24 * 120);
  v.status({ source: d.source, ingested: base?.built_at ?? null,
             base: base ? t(`base 13F ${date(base.latest_period)}`, `13F base ${date(base.latest_period)}`) : t("base não construída", "base not built"),
             ...badge });
  if (running) void poll(v, bar, phase, done, my);
}

async function startBuild(v: View, body: { refresh?: boolean; previous?: boolean }, done: () => void) {
  const my = bump(v);
  try {
    const d = await post("/api/13f/build", body, {}, { signal: v.signal });
    if (gen.get(v) !== my) return;  // a poller for the running job starts when the build screen is shown again
    renderBuild(v, { ...d, state: "building" }, done);
  } catch (e) {
    if (gen.get(v) !== my) return;
    clearExport(v);
    showError(v, e);
  }
}

async function poll(v: View, bar: HTMLElement, phase: HTMLElement, done: () => void, my: number) {
  const stale = () => v.signal.aborted || gen.get(v) !== my;
  while (!stale()) {
    await new Promise((r) => setTimeout(r, POLL_MS));
    if (stale()) return;
    let s: any;
    try {
      s = await api("/api/13f/status", { signal: v.signal });
    } catch (e) {
      if (stale()) return;
      clearExport(v);
      return showError(v, e);
    }
    if (stale()) return;
    const j = s.job;
    if (j?.bytes_total) bar.style.width = `${Math.min(100, (100 * j.bytes_done) / j.bytes_total)}%`;
    phase.textContent = progressLine(j);
    if (s.state === "building") continue;
    if (j?.state === "error") return renderBuild(v, s, done);
    return done();
  }
}

// ------------------------------------------------------------------ holders

function renderHolders(v: View, d: any, open: (cik: number) => void) {
  bump(v);
  v.subtitle(`${d.issuer ?? d.ticker} · 13F ${date(d.period)}`);
  const rows: any[] = d.rows ?? [];
  const o = d.options ?? {};
  const cols: Col<any>[] = [
    { key: "manager", label: t("Gestora", "Manager"), cls: () => "hdsi-mgr",
      title: (r) => `${r.manager} · CIK ${r.cik}${r.amended ? ` · ${t("emenda", "amended")}: ${r.amendments.join(", ")}` : ""}` },
    { key: "cik", label: "CIK", width: "76px", num: true, fmt: (x) => String(x) },
    { key: "shares", label: t("Ações", "Shares"), num: true, width: "84px", fmt: shares },
    { key: "value_usd", label: t("Valor", "Value"), num: true, width: "96px", fmt: usd },
    { key: "pct_of_reported", label: t("% declarado", "% reported"), num: true, width: "78px", fmt: (x) => (x == null ? null : pct(x, 2)),
      headTitle: t("% do valor total declarado por todas as gestoras 13F", "% of the total value reported by all 13F managers") },
    { key: "change_shares", label: t("Var. ações", "Chg shares"), num: true, width: "86px", raw: (r) => r.change_shares, fmt: (_, r) => chg(r),
      cls: (_, r) => (r.change === "new" || r.change_shares > 0 ? "up" : r.change_shares < 0 ? "down" : ""),
      headTitle: t("Contra o trimestre anterior", "Against the previous quarter") },
    { key: "change_pct", label: t("Var. %", "Chg %"), num: true, width: "64px", fmt: (x) => (x == null ? null : pct(x, 1)) },
    { key: "options", label: "Put / Call", width: "110px", raw: (r) => (r.put_value_usd ?? 0) + (r.call_value_usd ?? 0),
      fmt: (_, r) => (r.put_value_usd || r.call_value_usd ? `${usd(r.put_value_usd) ?? "—"} / ${usd(r.call_value_usd) ?? "—"}` : null),
      headTitle: t("Valor em opções (fora das ações e do valor)", "Value in options (excluded from shares and value)") },
    { key: "filed", label: t("Entregue", "Filed"), width: "84px", fmt: (x, r) => `${date(x)}${r.amended ? " A" : ""}` },
    { key: "link", label: "", width: "26px", fmt: (x) => (x ? link(x) : null) },
  ];
  const exits: any[] = d.exits ?? [];
  const prev = d.previous_period;
  fill(v.body,
    el("div", { class: "chips", style: { padding: "6px 8px" } },
      el("span", { class: "covchip", title: d.cusip_from === "manual" ? t("CUSIP informado", "CUSIP given") : t("CUSIP pelo arquivo de fails-to-deliver da SEC", "CUSIP from the SEC fails-to-deliver file") },
        `CUSIP ${d.cusip}${d.class ? ` · ${d.class}` : ""}`),
      el("span", { class: "covchip" }, `${t("Trimestre", "Quarter")} ${date(d.period)}${prev ? ` · ${t("anterior", "prev.")} ${date(prev)}` : ""}`),
      el("span", { class: "covchip" }, `${num(d.holders, 0)} ${t("gestoras", "managers")}${d.prev_holders != null ? ` (${t("antes", "before")} ${num(d.prev_holders, 0)})` : ""}`),
      el("span", { class: "covchip" }, `${t("Total", "Total")} ${usd(d.total_value_usd)} · ${shares(d.total_shares)} ${t("ações", "sh")}`),
      d.new_holders != null ? el("span", { class: "covchip" }, `${t("Novas", "New")} ${d.new_holders} · ${t("zeraram", "sold out")} ${d.exits_count}`) : null,
      d.truncated ? el("span", { class: "covchip down", title: t("Tabela, ordenação e exportação cobrem só as maiores por valor", "Table, sorting and export cover only the largest by value") },
        t(`top ${rows.length} de ${num(d.holders, 0)}`, `top ${rows.length} of ${num(d.holders, 0)}`)) : null,
      o.put_value_usd || o.call_value_usd ? el("span", { class: "covchip", title: t("Opções ficam fora do ranking", "Options are left out of the ranking") },
        `Puts ${usd(o.put_value_usd)} (${o.put_holders}) · Calls ${usd(o.call_value_usd)} (${o.call_holders})`) : null),
    rows.length ? table(rows, cols, { fit: true, sortable: true, numbered: true, rowClass: (r) => (r.change === "new" ? "hdsi-new" : ""),
                                      onRow: (r) => open(r.cik) })
      : el("div", { class: "empty" }, t("Nenhuma gestora 13F declarou este CUSIP no trimestre", "No 13F manager reported this CUSIP this quarter")),
    exits.length ? el("div", { class: "sect" }, t("Zeraram a posição no trimestre", "Sold out this quarter"),
      d.exits_count > exits.length ? ` · ${t(`maiores ${exits.length} de ${num(d.exits_count, 0)}`, `largest ${exits.length} of ${num(d.exits_count, 0)}`)}` : "") : null,
    exits.length ? table(exits, [
      { key: "manager", label: t("Gestora", "Manager"), cls: () => "hdsi-mgr" },
      { key: "prev_shares", label: t("Ações antes", "Shares before"), num: true, fmt: shares },
      { key: "prev_value_usd", label: t("Valor antes", "Value before"), num: true, fmt: usd }], { fit: true, onRow: (r) => open(r.cik) }) : null,
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.setExport(() => tableExport(`${d.ticker}_13f_${d.period}${d.truncated ? `_top${rows.length}` : ""}`, rows, cols));
  v.status({ source: d.source, published: d.period, ingested: d.built_at,
             base: t("US$ · posições compradas declaradas no 13F", "US$ · long positions reported on 13F"),
             ...sourceBadge(d.source, d.built_at, 60 * 24 * 120) });
}

// ------------------------------------------------------------------ manager portfolio and search

async function showManager(v: View, cik: number, back: () => void) {
  const my = bump(v);
  clearExport(v);
  loading(v, "SEC 13F");
  try {
    const d = await api(`/api/13f/manager/${cik}?${qs({ limit: 200 })}`, { signal: v.signal });
    if (gen.get(v) !== my) return;
    if (d.state !== "ready") return renderBuild(v, d, back);
    v.subtitle(`${d.manager} · 13F ${date(d.period)}`);
    const rows: any[] = d.rows ?? [];
    const cols: Col<any>[] = [
      { key: "ticker", label: "Ticker", width: "70px" },
      { key: "issuer", label: t("Emissor", "Issuer") },
      { key: "class", label: t("Classe", "Class"), width: "70px" },
      { key: "cusip", label: "CUSIP", width: "86px" },
      { key: "shares", label: t("Ações", "Shares"), num: true, width: "84px", fmt: shares },
      { key: "value_usd", label: t("Valor", "Value"), num: true, width: "96px", fmt: usd },
      { key: "pct_of_portfolio", label: t("% carteira", "% port."), num: true, width: "74px", fmt: (x) => (x == null ? null : pct(x, 2)) },
      { key: "change_shares", label: t("Var. ações", "Chg shares"), num: true, width: "86px", fmt: (_, r) => (r.change === "new" ? t("nova", "new") : signed(r.change_shares)),
        cls: (_, r) => (r.change === "new" || r.change_shares > 0 ? "up" : r.change_shares < 0 ? "down" : "") },
      { key: "options", label: "Put / Call", width: "110px", raw: (r) => (r.put_value_usd ?? 0) + (r.call_value_usd ?? 0),
        fmt: (_, r) => (r.put_value_usd || r.call_value_usd ? `${usd(r.put_value_usd) ?? "—"} / ${usd(r.call_value_usd) ?? "—"}` : null) },
    ];
    const sold: any[] = d.sold_out ?? [];
    fill(v.body,
      el("div", { class: "chips", style: { padding: "6px 8px" } },
        el("button", { class: "chip", onclick: back }, t("← Detentores", "← Holders")),
        el("span", { class: "covchip" }, `CIK ${d.cik}`),
        el("span", { class: "covchip" }, `${t("Trimestre", "Quarter")} ${date(d.period)}${d.previous_period ? ` · ${t("anterior", "prev.")} ${date(d.previous_period)}` : ""}`),
        el("span", { class: "covchip" }, `${num(d.positions, 0)} ${t("posições", "positions")} · ${usd(d.total_value_usd)}`),
        d.truncated ? el("span", { class: "covchip down", title: t("Tabela, ordenação e exportação cobrem só as maiores por valor", "Table, sorting and export cover only the largest by value") },
          t(`top ${rows.length} de ${num(d.positions, 0)}`, `top ${rows.length} of ${num(d.positions, 0)}`)) : null,
        ...(d.filings ?? []).map((f: any) => el("a", { class: "covchip", href: f.link, target: "_blank", rel: "noopener noreferrer" },
          `${f.form} ${date(f.filed)}${f.amendment_type ? ` (${f.amendment_type})` : ""} ↗`))),
      table(rows, cols, { fit: true, sortable: true, numbered: true, sec: (r) => (r.ticker ? `${r.ticker}.US` : null),
                          onRow: (r) => { if (r.ticker) v.link(`${r.ticker}.US`); } }),
      sold.length ? el("div", { class: "sect" }, t("Posições zeradas no trimestre", "Positions sold out this quarter")) : null,
      sold.length ? table(sold, [
        { key: "ticker", label: "Ticker", width: "70px" }, { key: "cusip", label: "CUSIP", width: "86px" },
        { key: "prev_shares", label: t("Ações antes", "Shares before"), num: true, fmt: shares },
        { key: "prev_value_usd", label: t("Valor antes", "Value before"), num: true, fmt: usd }], { fit: true }) : null,
      el("div", { class: "note" }, t(
        "Carteira 13F: só posições compradas em ações e opções listadas nos EUA, pelo preço do fim do trimestre; opções fora do valor e do %. Clique numa linha para carregar o ticker nos painéis do grupo.",
        "13F portfolio: long positions in US-listed equities and options only, at quarter-end prices; options excluded from value and %. Click a row to load the ticker into the group's panels.")));
    v.setExport(() => tableExport(`13f_${d.cik}_${d.period}${d.truncated ? `_top${rows.length}` : ""}`, rows, cols));
    v.status({ source: d.source, published: d.filed, ingested: d.built_at, base: t("US$ · carteira declarada", "US$ · reported portfolio"),
               ...sourceBadge(d.source, d.built_at, 60 * 24 * 120) });
  } catch (e) {
    if (gen.get(v) === my) showError(v, e);
  }
}

async function showSearch(v: View, q: string, back: () => void) {
  const my = bump(v);
  clearExport(v);
  loading(v, "SEC 13F");
  try {
    const d = await api(`/api/13f/managers?${qs({ q, limit: 50 })}`, { signal: v.signal });
    if (gen.get(v) !== my) return;
    if (d.state !== "ready") return renderBuild(v, d, back);
    const rows: any[] = d.rows ?? [];
    const cols: Col<any>[] = [
      { key: "manager", label: t("Gestora", "Manager"), cls: () => "hdsi-mgr" },
      { key: "cik", label: "CIK", width: "80px", num: true, fmt: (x) => String(x) },
      { key: "period", label: t("Último trimestre", "Latest quarter"), width: "100px", fmt: (x) => date(x) },
      { key: "positions", label: t("Posições", "Positions"), num: true, width: "80px", fmt: (x) => (x == null ? null : num(x, 0)) },
      { key: "value", label: t("Valor", "Value"), num: true, width: "100px", fmt: usd },
      { key: "filed", label: t("Entregue", "Filed"), width: "90px", fmt: (x) => date(x) },
    ];
    v.subtitle(q ? `${t("Gestoras", "Managers")}: ${q}` : t("Maiores gestoras 13F", "Largest 13F managers"));
    fill(v.body,
      el("div", { class: "chips", style: { padding: "6px 8px" } },
        el("button", { class: "chip", onclick: back }, t("← Detentores", "← Holders")),
        el("span", { class: "covchip" }, `${t("Trimestre", "Quarter")} ${date(d.period)}`)),
      rows.length ? table(rows, cols, { fit: true, sortable: true, onRow: (r) => void showManager(v, r.cik, back) })
        : el("div", { class: "empty" }, t("Nenhuma gestora encontrada", "No manager found")));
    if (rows.length) v.setExport(() => tableExport(`13f_managers_${(q || "top").replace(/[^\w.-]+/g, "_")}_${d.period}`, rows, cols));
  } catch (e) {
    if (gen.get(v) === my) showError(v, e);
  }
}
