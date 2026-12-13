// NIM / NIM 2 (worker: nim.py). New-issue monitor: Brazilian public offerings registered at the CVM (Resolution 160:
// debentures, CRI, CRA, notes…), US debt prospectus supplements on SEC EDGAR (424B2, 424B5, FWP) and, as "NIM 2",
// sovereign supply: upcoming and recent US Treasury auctions and the latest Brazilian Treasury auctions.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card, kpi, PALETTE } from "./altdata";
import { money, notesOf } from "./bondkit";
import { catChart } from "./catchart";
import { errorsNote, source, tabs } from "./ratesxkit";

type M = "BR" | "US" | "SOV";
const MARKETS = [["BR", "Brasil (CVM)", "Brazil (CVM)"], ["US", "EUA (SEC)", "US (SEC)"], ["SOV", "Soberanos (leilões)", "Sovereign (auctions)"]] as const;
const bnUsd = (x: number | null | undefined) => (x == null ? "—" : num(x / 1e9, 1));

async function render(v: View) {
  const tails = v.ctx.tails.map((x) => x.toUpperCase());
  let market: M = tails.includes("2") || tails.includes("SOV") ? "SOV" : tails.includes("US") ? "US" : tails.includes("BR") ? "BR" : load<M>("nim:market", "BR");
  let days = load<number>("nim:days", 30);
  let scope = load<string>("nim:scope", "debt");
  let q = "";
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);

  const draw = async () => {
    save("nim:market", market); save("nim:days", days); save("nim:scope", scope);
    const extra: Node[] = [];
    if (market !== "SOV") {
      const d = el("select", { class: "field" }, (market === "US" ? [7, 14, 30, 90] : [7, 30, 90, 180, 365]).map((n) =>
        el("option", { value: String(n), selected: n === days }, `${n} ${t("dias", "days")}`))) as HTMLSelectElement;
      d.addEventListener("change", () => { days = Number(d.value); draw(); });
      extra.push(d);
      if (market === "BR") {
        const s = el("select", { class: "field" }, [["debt", "Dívida", "Debt"], ["all", "Todas", "All"]].map(([id, pt, en]) =>
          el("option", { value: id, selected: id === scope }, t(pt, en)))) as HTMLSelectElement;
        s.addEventListener("change", () => { scope = s.value; draw(); });
        extra.push(s);
      }
      const box = el("input", { class: "field", type: "search", value: q, style: { width: "200px" },
        placeholder: market === "BR" ? t("emissor, papel ou coordenador", "issuer, security or lead") : t("busca EDGAR (padrão \"notes due\")", "EDGAR query (default \"notes due\")") }) as HTMLInputElement;
      box.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") { q = box.value.trim(); draw(); } });
      extra.push(box);
    }
    v.tool.replaceChildren(tabs(MARKETS, market, (m) => { market = m; q = ""; if (m === "US" && days > 90) days = 30; draw(); }), ...extra);
    fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
    try {
      const r: any = await api(`/api/nim?${qs({ market, days: market === "SOV" ? undefined : days, scope: market === "BR" ? scope : undefined, q: q || undefined })}`,
        { signal: v.signal, timeoutMs: 120_000 });
      market === "BR" ? showBR(r) : market === "US" ? showUS(r) : showSOV(r);
      v.status({ source: r.source, ingested: r.ingested_at ?? null, badge: r.fixture ? "fixture" : r.stale ? "stale" : "fresh" });
    } catch (e) {
      fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
    }
  };

  function showBR(r: any) {
    const cols: Col<any>[] = [
      { key: "date", label: t("Registro", "Registered"), fmt: (x) => date(x) },
      { key: "issuer", label: t("Emissor", "Issuer") },
      { key: "security", label: t("Valor mobiliário", "Security") },
      { key: "emission", label: t("Emissão", "Issue no.") },
      { key: "amount", label: t("Valor registrado R$", "Registered BRL"), num: true, fmt: (x) => money(x) },
      { key: "rite", label: t("Rito", "Rite") },
      { key: "audience", label: t("Público-alvo", "Audience") },
      { key: "lead", label: t("Coordenador líder", "Lead manager") },
      { key: "status", label: t("Situação", "Status") },
      { key: "incentivized", label: t("Incentivado", "Tax-exempt") },
      { key: "sustainable", label: t("Sustentável", "Sustainable") },
    ];
    const scols: Col<any>[] = [{ key: "security", label: t("Valor mobiliário", "Security") }, { key: "count", label: "N", num: true },
      { key: "amount", label: t("Valor R$", "Amount BRL"), num: true, fmt: (x) => money(x) }];
    const weeks = r.by_week ?? [];
    fill(out, 
      el("div", { class: "alt-kpis" },
        kpi(t("Ofertas", "Offerings"), num(r.count, 0), `${t("desde", "since")} ${date(r.since)}`),
        kpi(t("Valor registrado", "Registered amount"), `R$ ${money(r.total_amount)}`),
        kpi(t("Maior tipo", "Top type"), r.by_security?.[0]?.security ?? "—", r.by_security?.[0] ? `R$ ${money(r.by_security[0].amount)}` : "")),
      el("div", { class: "bk-grid" },
        card(t("Por tipo", "By type"), table(r.by_security ?? [], scols, { kit: false })),
        weeks.length ? card(t("Por semana (R$ bi)", "By week (BRL bn)"), catChart(weeks.map((w: any) => w.week.slice(5)),
          [{ name: t("Valor registrado", "Registered amount"), color: PALETTE[0], kind: "bar", values: weeks.map((w: any) => w.amount / 1e9) }],
          (x) => num(x, 1), { height: 200 })) : null),
      card(t("Ofertas registradas", "Registered offerings"), el("div", { class: "bk-tbl tall" }, table(r.rows, cols, {}))),
      source(r), ...notesOf(r.notes));
    v.setExport(() => tableExport("nim_br", r.rows, cols));
  }

  function showUS(r: any) {
    const cols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
      { key: "company", label: t("Emissor", "Issuer") },
      { key: "form", label: t("Formulário", "Form") },
      { key: "desc", label: t("Descrição", "Description") },
      { key: "url", label: "", fmt: (x) => (x ? el("a", { href: x, target: "_blank", rel: "noopener noreferrer" }, "↗") : "") },
    ];
    const icols: Col<any>[] = [
      { key: "company", label: t("Emissor", "Issuer") },
      { key: "tickers", label: "Tickers", fmt: (x) => (x ?? []).join(", ") },
      { key: "filings", label: t("Documentos", "Filings"), num: true },
      { key: "forms", label: t("Formulários", "Forms"), fmt: (x) => Object.entries(x ?? {}).map(([k, n]) => `${k} ${n}`).join(" · ") },
      { key: "last", label: t("Último", "Last"), fmt: (x) => date(x) },
    ];
    fill(out, 
      el("div", { class: "alt-kpis" },
        kpi(t("Documentos", "Filings"), num(r.total, 0), `${r.days} ${t("dias", "days")}${r.capped ? t(" (limite da busca)", " (search cap)") : ""}`),
        kpi(t("Emissores", "Issuers"), num(r.issuers?.length, 0), t("na 1ª página", "on the first page")),
        kpi(t("Busca", "Query"), r.q, r.forms.join(", "))),
      card(t("Emissores mais ativos", "Most active issuers"), table(r.issuers ?? [], icols, {})),
      card(t("Suplementos de prospecto", "Prospectus supplements"), el("div", { class: "bk-tbl tall" }, table(r.rows, cols, {}))),
      source(r), ...notesOf(r.notes));
    v.setExport(() => tableExport("nim_us", r.rows, cols));
  }

  function showSOV(r: any) {
    const up: Col<any>[] = [
      { key: "auction_date", label: t("Leilão", "Auction"), fmt: (x) => date(x) },
      { key: "type", label: t("Tipo", "Type") },
      { key: "term", label: t("Prazo", "Term") },
      { key: "reopening", label: t("Reab.", "Reopen"), fmt: (x) => (x ? t("sim", "yes") : "") },
      { key: "offering", label: t("Oferta US$ bi", "Offering US$ bn"), num: true, fmt: (x) => (x == null ? t("a anunciar", "TBA") : bnUsd(x)) },
      { key: "issue_date", label: t("Emissão", "Issue"), fmt: (x) => date(x) },
      { key: "maturity_date", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "cusip", label: "CUSIP" },
    ];
    const rec: Col<any>[] = [
      { key: "auction_date", label: t("Data", "Date"), fmt: (x) => date(x) },
      { key: "type", label: t("Tipo", "Type") },
      { key: "term", label: t("Prazo", "Term") },
      { key: "offering", label: t("Oferta US$ bi", "Offer US$ bn"), num: true, fmt: (x) => bnUsd(x) },
      { key: "btc", label: "BTC", num: true, fmt: (x) => num(x, 2) },
      { key: "high", label: t("Máxima", "High"), num: true, fmt: (x) => num(x, 3) },
      { key: "indirect_pct", label: "Ind %", num: true, fmt: (x) => num(x, 1) },
      { key: "dealers_pct", label: "PD %", num: true, fmt: (x) => num(x, 1) },
    ];
    const br: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
      { key: "title", label: t("Título", "Title") },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "offer", label: t("Oferta", "Offer") },
      { key: "offered", label: t("Ofertado", "Offered"), num: true, fmt: (x) => num(x, 0) },
      { key: "accepted", label: t("Aceito", "Accepted"), num: true, fmt: (x) => num(x, 0) },
      { key: "rate_avg", label: t("Taxa média", "Avg rate"), num: true, fmt: (x) => num(x, 4) },
      { key: "financial_mm", label: t("Financeiro R$ mi", "Volume R$ mm"), num: true, fmt: (x) => num(x, 1) },
    ];
    fill(out, 
      card(t("Treasury: próximos leilões", "Treasury: upcoming auctions"), table(r.us_upcoming ?? [], up, { kit: false })),
      card(t("Treasury: últimos resultados", "Treasury: latest results"), el("div", { class: "bk-tbl" }, table(r.us_recent ?? [], rec, { kit: false }))),
      card(`${t("Tesouro Nacional: último leilão", "Brazil Treasury: latest auction")} · ${date(r.br_last_date)}`, table(r.br_last ?? [], br, { kit: false })),
      errorsNote(r.errors), r.us_source ? source(r.us_source) : null, r.br_source ? source(r.br_source) : null,
      el("div", { class: "alt-note" }, t("Histórico completo e estatísticas de demanda em AUCT.", "Full history and demand statistics in AUCT.")));
    v.setExport(() => tableExport("nim_sov", r.us_upcoming ?? [], up));
  }
  await draw();
}

register({
  name: "NIM", title: ["Monitor de novas emissões", "New issue monitor"], usage: "NIM [BR|US|2]", tails: ["BR", "US", "SOV", "2"],
  examples: ["NIM", "NIM US", "NIM 2"],
  help: [
    "Monitor de novas emissões. Brasil: pedidos de registro de oferta pública na CVM (Resolução 160) — debêntures, CRI, CRA, notas comerciais — por data, com valor registrado, rito, público-alvo e coordenador, totais por tipo e por semana. EUA: suplementos de prospecto de dívida no EDGAR (424B2 de MTN e notas estruturadas, 424B5 de emissões de prateleira, FWP com os termos finais) e os emissores mais ativos; precisa do contato SEC configurado. NIM 2: oferta soberana — próximos leilões e últimos resultados do Treasury e o último leilão do Tesouro Nacional.",
    "New issue monitor. Brazil: public offering registration requests at the CVM (Resolution 160) — debentures, CRI, CRA, commercial notes — by date, with registered amount, rite, audience and lead manager, totals by type and week. US: debt prospectus supplements on EDGAR (424B2 for MTNs and structured notes, 424B5 for shelf takedowns, FWP with final terms) and the most active issuers; needs the SEC contact set. NIM 2: sovereign supply — upcoming Treasury auctions, latest results and Brazil's latest Treasury auction.",
  ],
  render: (v) => render(v),
});
