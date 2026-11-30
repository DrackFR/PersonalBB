// FCOMP: composition of a fund or ETF (brapi /api/v2/funds/holdings; CVM monthly portfolio). Views: look-through
// (default: fund units opened down to the final assets), tree (one level at a time, drill down with a click, back
// with the breadcrumb) and direct (as filed). Summary by asset class, country and sector; resolved %, unresolved parts;
// the manager's own composition when published. A click on an asset gives the fund's position in it month by month
// (/api/v2/funds/holdings/history). FCOMP CARTEIRA: every fund / ETF held in the LEDGER. Worker: funds2.py.
import { api, qs } from "../api";
import { register } from "../command";
import { date, sectorName, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { lineChart } from "./fii";
import { ASSET_CLASSES, card, carteiraChip, chip, className, count, digits, fmtCnpj, inPortfolio, isCnpj, kpi, mix, money, note, pc, reasonText, srcTag, status } from "./fundkit";

const VIEWS: [tail: string, view: string, pt: string, en: string][] = [
  ["", "lookthrough", "Look-through", "Look-through"], ["ARVORE", "tree", "Árvore", "Tree"], ["DIRETO", "direct", "Como entregue", "As filed"]];
const VIEW_TAILS = VIEWS.map((x) => x[0]).filter(Boolean);
const MONTH = /^\d{4}-\d{2}$/;

register({
  name: "FCOMP",
  aliases: ["HOLDINGS", "FHOLDINGS"],
  title: ["Composição de fundo / ETF (look-through)", "Fund / ETF holdings (look-through)"],
  tails: [...VIEW_TAILS, "CARTEIRA"],
  usage: "FCOMP <TICKER|CNPJ> [ARVORE|DIRETO] [AAAA-MM]   ·   FCOMP CARTEIRA   ex.: FCOMP BOVA11 · FCOMP IVVB11 ARVORE",
  examples: ["FCOMP BOVA11", "FCOMP IVVB11 ARVORE", "FCOMP WRLD11", "FCOMP CARTEIRA"],
  help: [
    "Composição de um fundo ou ETF num mês, pela carteira mensal entregue à CVM (brapi /api/v2/funds/holdings): cada ativo com o peso no patrimônio, o valor e a quantidade, e o resumo por classe de ativo, país e setor. Look-through (padrão): as cotas de outros fundos, ETFs do exterior e BDRs de ETF viram os ativos desses fundos, proporcionais ao peso, até 5 níveis; o mesmo ativo por vários caminhos vira uma linha (os 3 maiores caminhos no tooltip). ÁRVORE: um nível por vez — clique num fundo para abri-lo, o caminho no topo volta. DIRETO: a carteira como o fundo entrega. Mostra quanto do fundo chegou aos ativos finais e as partes que não abrem (confidenciais, sem carteira, pequenas demais), a carteira mais antiga usada e, quando a gestora publica, a composição do próprio site (outra data e outra fonte). AAAA-MM escolhe o mês (os meses com carteira aparecem como chips). Clique num ativo para ver a posição do fundo nele mês a mês. Aceita ticker ou CNPJ (fundos sem ticker). FCOMP CARTEIRA: os fundos e ETFs da sua carteira.",
    "Holdings of a fund or ETF in a month, from the monthly portfolio filed with CVM (brapi /api/v2/funds/holdings): each asset with its weight in net assets, value and quantity, and the summary by asset class, country and sector. Look-through (default): units of other funds, foreign ETFs and ETF BDRs become those funds' assets, in proportion to their weight, up to 5 levels; the same asset through several paths becomes one line (the 3 largest paths in the tooltip). ARVORE: one level at a time — click a fund to open it, the path at the top goes back. DIRETO: the portfolio as the fund files it. Shows how much of the fund reached final assets and the parts that do not open (confidential, no portfolio, too small), the oldest portfolio used and, when the manager publishes it, the composition from its own site (another date and source). YYYY-MM picks the month (months with a portfolio show as chips). Click an asset for the fund's position in it month by month. Takes a ticker or a CNPJ (funds without a ticker). FCOMP CARTEIRA: the funds and ETFs of your portfolio.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const port = inPortfolio(v);
    const cnpj = [v.ctx.security ?? "", ...tails].find((x) => isCnpj(x));
    const tick = tails.find((x) => /^[A-Z0-9]{4}\d{1,2}[A-Z]?$/.test(x) && !VIEW_TAILS.includes(x));
    const ident = cnpj ? digits(cnpj) : tick ?? v.ctx.security ?? "";
    if (!port && !ident) return emptyState(v, "Informe o ticker ou CNPJ de um fundo / ETF", "Enter a fund / ETF ticker or CNPJ", ["FCOMP BOVA11", "FCOMP CARTEIRA"]);
    const viewTail = VIEWS.find(([tl]) => tl && tails.includes(tl)) ?? VIEWS[0];
    const month = tails.find((x) => MONTH.test(x));
    const state = { path: [] as string[], assetClass: "", page: 1 };
    const keep = (drop: string[], add: string[]) => v.retail([...tails.filter((x) => !drop.includes(x)), ...add]);
    const cls = el("select", { title: t("Filtrar a lista por classe de ativo (o resumo usa a carteira toda)", "Filter the list by asset class (the summary uses the whole portfolio)") },
      el("option", { value: "" }, t("todas as classes", "all classes")), ASSET_CLASSES.map((c) => el("option", { value: c }, className(c)))) as HTMLSelectElement;
    cls.addEventListener("change", () => { state.assetClass = cls.value; state.page = 1; load(); });
    v.tool.replaceChildren(carteiraChip(v),
      el("span", { class: "fd-gap" }), ...VIEWS.map(([tl, , pt, en]) => chip(t(pt, en), tl === viewTail[0], () => keep(VIEW_TAILS, tl ? [tl] : []))),
      el("span", { class: "fd-gap" }), cls,
      el("button", { class: "btn sm", onclick: () => v.run(port ? "LOOK" : `LOOK ${ident}:100%`) }, "LOOK"));

    async function load() {
      loading(v, "brapi — /api/v2/funds/holdings");
      const params: Record<string, any> = { view: viewTail[1], referenceDate: month, assetClass: state.assetClass || undefined,
        limit: port ? 25 : 200, page: state.page, path: state.path.length ? state.path.join("/") : undefined };
      if (port) params.scope = "portfolio";
      else if (cnpj) params.cnpjs = ident;
      else params.symbols = ident;
      try {
        const d = await api(`/api/fundsv2/holdings?${qs(params)}`, { signal: v.signal, timeoutMs: 120_000 });
        const funds: any[] = d.data?.funds ?? [];
        if (!funds.length) return emptyState(v, port ? "Nenhum fundo da carteira com composição na brapi" : `Sem carteira na CVM para ${ident} no período`,
          port ? "No fund of the portfolio with holdings at brapi" : `No CVM portfolio for ${ident} in the period`, ["FCOMP BOVA11"]);
        draw(v, d, funds, { port, month, keep, state, reload: load, viewTail: viewTail[1] });
      } catch (e) {
        showError(v, e);
      }
    }
    await load();
  },
});

interface Ctl { port: boolean; month?: string; keep: (drop: string[], add: string[]) => void; state: { path: string[]; assetClass: string; page: number };
  reload: () => void; viewTail: string }

function draw(v: View, d: any, funds: any[], c: Ctl) {
  const one = funds[0];
  v.subtitle(c.port ? t("Fundos da carteira", "Portfolio funds") : `${one.symbol ?? fmtCnpj(one.cnpj)} · ${one.name ?? ""}`);
  const blocks = funds.map((f) => fundBlock(v, f, c));
  fill(v.body, el("div", { class: "fd-root" },
    el("div", { class: "fk-head" }, el("span", {}, t("Fonte", "Source"), srcTag(d)),
      c.port ? el("span", {}, t(`${funds.length} fundo(s) da carteira`, `${funds.length} portfolio fund(s)`)) : null,
      d.portfolio?.truncated ? el("span", { class: "fd-warn" }, t("só os 20 primeiros", "first 20 only")) : null),
    !c.port && one.available_dates?.length ? el("div", { class: "fk-crumb" }, el("span", {}, t("Mês:", "Month:")),
      ...one.available_dates.slice(0, 13).map((x: string) => chip(x.slice(0, 7), (c.month ?? one.reference_date?.slice(0, 7)) === x.slice(0, 7),
        () => c.keep([...one.available_dates.map((y: string) => y.slice(0, 7))], x === one.available_dates[0] ? [] : [x.slice(0, 7)])))) : null,
    ...blocks,
    note("Carteira mensal entregue à CVM (sai com meses de atraso: veja a data de cada fundo). Posições confidenciais não aparecem na lista; entram no resumo. Pesos em % do patrimônio; valores a pagar e posições vendidas são negativos.",
      "Monthly portfolio filed with CVM (months late: see each fund's date). Confidential positions are not listed; they enter the summary. Weights in % of net assets; payables and short positions are negative.")));
  v.setExport(() => tableExport(`fcomp_${one.symbol ?? one.cnpj}`, one.holdings ?? [], holdCols(c.viewTail)));
  status(v, d, `${t("carteira CVM", "CVM portfolio")} ${one.reference_date ?? ""}`, one.reference_date);
}

function holdCols(view: string): Col<any>[] {
  const paths = (r: any) => (r.paths ?? []).map((p: any) => `${(p.via ?? []).map((x: any) => x.symbol ?? x.name).join(" → ") || t("direto", "direct")}: ${pc(p.weight, 3)}`).join("\n");
  return [
    { key: "name", label: t("Ativo", "Asset"), title: (r) => [r.name, r.isin, r.asset_type, r.node?.reason ? reasonText(r.node.reason) : null, paths(r)].filter(Boolean).join("\n"),
      fmt: (x, r) => (r.node?.expandable && view === "tree" ? el("span", { class: "fk-open" }, `▸ ${x ?? r.symbol ?? "—"}`) : x ?? r.symbol ?? "—") },
    { key: "symbol", label: "Ticker", fmt: (x, r) => x ?? (r.cnpj ? fmtCnpj(r.cnpj) : "—") },
    { key: "asset_class", label: t("Classe", "Class"), fmt: (x) => className(x) },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x) => (x ? sectorName(x) : "—") },
    { key: "country", label: t("País", "Country"), fmt: (x) => x ?? "—" },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 2) },
    ...(view === "tree" ? [{ key: "weight_in_parent", label: t("No nível", "In level"), num: true, fmt: (x: any) => pc(x, 2),
      headTitle: t("Peso no fundo aberto no caminho", "Weight in the fund opened in the path") } as Col<any>] : []),
    { key: "market_value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) },
    { key: "quantity", label: t("Qtd.", "Qty"), num: true, fmt: (x) => count(x) },
    ...(view === "lookthrough" ? [{ key: "via", label: t("Via", "Via"), fmt: (x: any, r: any) => x?.symbol ?? x?.name ?? (r.paths_count > 1 ? `${r.paths_count} ${t("caminhos", "paths")}` : "—"), title: paths } as Col<any>] : []),
    { key: "maturity_date", label: t("Venc.", "Maturity"), fmt: (x) => (x ? date(x) : "") },
  ];
}

function fundBlock(v: View, f: any, c: Ctl): HTMLElement {
  const s = f.summary ?? {};
  const rows: any[] = f.holdings ?? [];
  const cols = holdCols(c.viewTail);
  const histBox = el("div", {});
  const path: any[] = f.tree?.path ?? [];
  const crumb = c.viewTail === "tree" && !c.port ? el("div", { class: "fk-crumb" }, ...path.flatMap((n: any, i: number) => [
    i ? el("span", {}, "›") : null,
    el("button", { disabled: i === path.length - 1 ? true : undefined, onclick: () => { c.state.path = path.slice(1, i + 1).map((x: any) => x.id); c.state.page = 1; c.reload(); } },
      `${n.symbol ?? n.name ?? n.id}${i ? ` (${pc(n.weight, 2)})` : ""}`)])) : null;
  const onRow = (r: any) => {
    if (c.viewTail === "tree" && r.node?.expandable && r.node.id) {
      c.state.path = [...c.state.path, r.node.id];
      c.state.page = 1;
      return c.reload();
    }
    if (!r.symbol && !r.cnpj) return;
    history(v, histBox, f, r);
  };
  const pag = f.pagination ?? {};
  const ic = f.issuer_composition;
  return el("div", { class: "fd-root", style: { position: "static", padding: 0, overflow: "visible" } },
    el("div", { class: "fk-head" }, el("b", {}, f.symbol ?? fmtCnpj(f.cnpj)), el("span", {}, f.name ?? ""),
      el("span", {}, `${t("carteira de", "portfolio as of")} `, el("b", {}, date(f.reference_date))),
      f.source?.url ? el("a", { href: f.source.url, target: "_blank", rel: "noopener" }, f.source.name ?? "CVM") : null,
      c.port ? el("button", { class: "btn sm", onclick: () => v.run(`FCOMP ${f.symbol ?? f.cnpj}`) }, t("Abrir", "Open")) : null),
    crumb,
    el("div", { class: "kpis sm fd-kpis" },
      kpi(t("Patrimônio", "Net assets"), money(f.net_assets)),
      kpi(t("Posições", "Holdings"), count(s.holdings_count)),
      kpi(t("Top 10", "Top 10"), pc(s.top10_weight, 1)),
      s.resolved != null ? kpi(t("Aberto", "Resolved"), pc(s.resolved, 1), t("chegou aos ativos finais", "reached final assets")) : null,
      s.confidential_weight ? kpi(t("Confidencial", "Confidential"), pc(s.confidential_weight, 2), s.confidential_until ? `${t("até", "until")} ${date(s.confidential_until)}` : null, "down") : null,
      s.oldest_reference_date && s.oldest_reference_date !== f.reference_date ? kpi(t("Carteira mais antiga", "Oldest portfolio"), date(s.oldest_reference_date)) : null),
    el("div", { class: "fd-cols" },
      card(t("Classe de ativo", "Asset class"), mix((s.asset_classes ?? []).map((x: any) => ({ label: className(x.asset_class), value: x.weight, title: `${className(x.asset_class)}: ${pc(x.weight, 2)} · ${money(x.market_value)}` })))),
      (s.sectors ?? []).length ? card(t("Setor", "Sector"), mix((s.sectors ?? []).slice(0, 12).map((x: any) => ({ label: sectorName(x.sector), value: x.weight }))),
        s.sector_coverage != null ? note(`Cobertura de setor: ${pc(s.sector_coverage, 0)} das ações e BDRs.`, `Sector coverage: ${pc(s.sector_coverage, 0)} of equities and BDRs.`) : null) : null,
      (s.countries ?? []).length ? card(t("País", "Country"), mix((s.countries ?? []).slice(0, 10).map((x: any) => ({ label: x.country_name ?? x.country, value: x.weight })))) : null),
    card(t(`Ativos${c.viewTail === "tree" ? " · clique num fundo (▸) para abrir" : ""} · clique num ativo para o histórico da posição`,
      `Assets${c.viewTail === "tree" ? " · click a fund (▸) to open it" : ""} · click an asset for the position history`),
      table(c.port ? rows.slice(0, 25) : rows, cols, { sortable: true, rowClass: (r) => (r.node?.expandable && c.viewTail === "tree" ? "fk-click" : ""), onRow, sec: (r) => r.symbol ?? null }),
      !c.port && (pag.has_next_page || (pag.page ?? 1) > 1) ? el("div", { class: "fk-crumb" },
        el("button", { disabled: (pag.page ?? 1) <= 1 ? true : undefined, onclick: () => { c.state.page = Math.max(1, (pag.page ?? 1) - 1); c.reload(); } }, t("‹ anterior", "‹ previous")),
        el("span", {}, `${t("página", "page")} ${pag.page ?? 1} / ${pag.total_pages ?? "?"} · ${count(pag.total_items)} ${t("ativos", "assets")}`),
        el("button", { disabled: pag.has_next_page ? undefined : true, onclick: () => { c.state.page = (pag.page ?? 1) + 1; c.reload(); } }, t("próxima ›", "next ›"))) : null),
    histBox,
    (s.unresolved ?? []).length ? card(t("Partes que não abrem", "Parts that do not open"), table(s.unresolved, [
      { key: "name", label: t("Parte", "Part"), fmt: (x, r) => x ?? r.symbol ?? r.id },
      { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 3) },
      { key: "reason", label: t("Motivo", "Reason"), fmt: (x) => reasonText(x) },
    ])) : null,
    (f.look_through?.funds ?? []).length ? card(t("Fundos abertos no look-through", "Funds opened in the look-through"), table(f.look_through.funds, [
      { key: "name", label: t("Fundo", "Fund"), fmt: (x, r) => r.symbol ?? x ?? r.id, title: (r) => r.name ?? "" },
      { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 2) },
      { key: "reference_date", label: t("Carteira de", "As of"), fmt: (x) => date(x) },
      { key: "holdings_count", label: t("Posições", "Holdings"), num: true, fmt: (x) => count(x) },
      { key: "source", label: t("Fonte", "Source"), fmt: (x) => x?.name ?? "—" },
    ], { sortable: true })) : null,
    ic ? card(t(`Composição publicada pela gestora (${date(ic.reference_date)})`, `Composition published by the manager (${date(ic.reference_date)})`),
      table(ic.top_holdings ?? [], [
        { key: "rank", label: "#", num: true },
        { key: "name", label: t("Ativo", "Asset") },
        { key: "symbol", label: "Ticker", fmt: (x) => x ?? "—" },
        { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 2) },
      ]), ic.source?.url ? el("a", { href: ic.source.url, target: "_blank", rel: "noopener", class: "fd-note" }, t("Página da gestora", "Manager's page")) : null) : null);
}

async function history(v: View, box: HTMLElement, f: any, r: any) {
  fill(box, card(t("Carregando o histórico…", "Loading the history…")));
  const params: Record<string, any> = f.symbol ? { symbol: f.symbol } : { cnpj: f.cnpj };
  if (r.symbol) params.asset = r.symbol;
  else params.assetCnpj = r.cnpj;
  try {
    const d = await api(`/api/fundsv2/holdings/history?${qs({ ...params, sortOrder: "asc" })}`, { signal: v.signal });
    const h: any[] = (d.data?.history ?? []).slice().sort((a: any, b: any) => String(a.reference_date).localeCompare(String(b.reference_date)));
    if (!h.length) return fill(box, card(t("Sem histórico para esta posição", "No history for this position")));
    fill(box, card(t(`${f.symbol ?? fmtCnpj(f.cnpj)} em ${r.symbol ?? r.name}: peso no patrimônio, mês a mês`, `${f.symbol ?? fmtCnpj(f.cnpj)} in ${r.symbol ?? r.name}: weight in net assets, month by month`),
      el("div", { class: "fd-chart" }, lineChart(h.map((x) => ({ label: date(x.reference_date), value: x.weight })), (y) => pc(y, 1))),
      table([...h].reverse(), [
        { key: "reference_date", label: t("Mês", "Month"), fmt: (x) => date(x) },
        { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 2) },
        { key: "market_value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) },
        { key: "quantity", label: t("Qtd.", "Qty"), num: true, fmt: (x) => count(x) },
        { key: "net_assets", label: t("PL do fundo", "Fund net assets"), num: true, fmt: (x) => money(x) },
      ]),
      note("Só posição direta (o ativo detido por outro fundo não entra); um mês com zeros = o fundo entregou a carteira sem o ativo.",
        "Direct position only (the asset held through another fund is not included); a month of zeros = the fund filed without the asset.")));
  } catch (e) {
    fill(box, card(t("Histórico indisponível", "History unavailable"), el("div", { class: "fd-note fd-err" }, e instanceof Error ? e.message : String(e))));
  }
}
