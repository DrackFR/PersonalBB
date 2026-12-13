// CBRT: central banks side by side and one panel per bank (worker cbpanel.py, docs/cbpanel.md).
import { api } from "../api";
import { register } from "../command";
import { bilingual, big, date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { moveText, signed } from "./macrosurv-core";
import { chart, seg, sect, sourceList, statusOf, tile } from "./macrosurv";

const CODES = ["FED", "ECB", "BOE", "BOJ", "BOC", "SNB", "RBA", "PBOC", "CBR", "RBI", "BCB"];
const TAILS: Record<string, string> = {
  US: "FED", FOMC: "FED", FRS: "FED", BCE: "ECB", EU: "ECB", XM: "ECB", GB: "BOE", UK: "BOE", JP: "BOJ", CA: "BOC",
  CH: "SNB", AU: "RBA", CN: "PBOC", RU: "CBR", IN: "RBI", RBOI: "RBI", BR: "BCB", COPOM: "BCB",
};
const bankOf = (tails: string[]) => tails.map((x) => TAILS[x] ?? x).find((x) => CODES.includes(x));
const lang = () => (t("pt", "en") as "pt" | "en");

const pc = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? null : `${num(x, d)}%`);
const assetsText = (a: any) => (a ? `${a.ccy ?? ""} ${big(a.value_bn * 1e9)}`.trim() : null);

function meetingText(r: any): string | null {
  if (!r.next_meeting) return null;
  return `${date(r.next_meeting)}${r.next_approx ? " ≈" : ""}`;
}

// the decision as released can be newer than the BIS series (for the Fed it is the upper limit of the range)
const announcedText = (a: any) => (a ? `${num(a.rate, 2)}%${a.upper_bound ? t(" (teto)", " (upper)") : ""} · ${date(a.date)}` : null);
const assetsSub = (a: any) => (!a ? null : `${a.month}${a.yoy_pct === null ? "" : ` · ${signed(a.yoy_pct, 1)}% ${t("em 12m", "in 12m")}`}${a.proxy ? t(" · aproximado pela pesquisa monetária", " · proxied by the monetary survey") : ""}`);

function toolbar(v: View, current: string | undefined) {
  v.tool.replaceChildren(seg([
    { label: t("Todos", "All"), on: !current, run: () => v.retail([]) },
    ...CODES.map((c) => ({ label: c, on: c === current, run: () => v.retail([c]) })),
  ]));
}

function overview(v: View, d: any) {
  const cols: Col<any>[] = [
    { key: "code", label: t("BC", "Bank"), title: (r) => t(r.name_pt, r.name_en) },
    { key: "rate", label: t("Juro", "Rate"), num: true, fmt: (x) => pc(x), title: (r) => `${t(r.rate_label_pt, r.rate_label_en)} · ${date(r.rate_date)}${r.pending_decision ? " · " + t(`há decisão de ${date(r.pending_decision)} que a série ainda pode não refletir`, `the series may not yet show the decision of ${date(r.pending_decision)}`) : ""}` },
    { key: "pending_decision", label: "", fmt: (x) => (x ? el("span", { class: "badge warn", title: t("A decisão mais recente é posterior ao último dado da série do BIS", "The latest decision is newer than the last BIS observation") }, "!") : "") },
    { key: "announced", label: t("Anunciada", "Announced"), num: true, raw: (r) => r.announced?.rate, fmt: (a) => (a ? el("span", { class: a.newer ? "" : "ms-m" }, `${num(a.rate, 2)}%`) : null), title: (r) => (r.announced ? `${announcedText(r.announced)} · FXStreet` : undefined) },
    { key: "last_move", label: t("Último movimento", "Last move"), num: true, fmt: (m) => moveText(m, lang()), cls: (m) => signClass(m?.bp), raw: (r) => r.last_move?.date },
    { key: "move_date", label: t("Data", "Date"), fmt: (_, r) => date(r.last_move?.date), raw: (r) => r.last_move?.date },
    { key: "chg_12m_bp", label: t("12m (pb)", "12m (bp)"), num: true, fmt: (x) => signed(x, 0), cls: (x) => signClass(x) },
    { key: "cpi", label: t("Inflação a/a", "CPI y/y"), num: true, fmt: (x) => pc(x), title: (r) => `CPI ${r.cpi_month ?? ""}` },
    { key: "target", label: t("Meta", "Target"), num: true, fmt: (x) => (!x ? null : x.mid !== null ? `${num(x.mid, 1)}%` : `${num(x.low, 0)}–${num(x.high, 0)}%`), raw: (r) => r.target?.mid },
    { key: "gap_pp", label: t("Desvio (pp)", "Gap (pp)"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
    { key: "real_rate", label: t("Juro real", "Real rate"), num: true, fmt: (x) => (x === null ? null : el("span", { class: "ms-calc" }, `${num(x, 2)}%`)), headTitle: t("(1+juro)/(1+CPI a/a) − 1, ex-post, calculado aqui", "(1+rate)/(1+CPI y/y) − 1, ex-post, computed here") },
    { key: "assets", label: t("Ativo total", "Total assets"), num: true, fmt: (x) => assetsText(x), raw: (r) => r.assets?.usd_bn, title: (r) => (r.assets ? `${r.assets.month}${r.assets.usd_bn ? ` · US$ ${big(r.assets.usd_bn * 1e9)}` : ""}${r.assets.proxy ? t(" · aproximado (pesquisa monetária do Banco da Rússia)", " · proxy (Bank of Russia monetary survey)") : ""}` : undefined) },
    { key: "next_meeting", label: t("Próxima", "Next"), fmt: (_, r) => meetingText(r) },
  ];
  v.subtitle(t("Juros, inflação e balanço dos bancos centrais", "Central bank rates, inflation and balance sheets"));
  fill(v.body, el("div", { class: "ms" },
    el("div", { class: "ms-scroll" }, table(d.banks, cols, { onRow: (r) => v.retail([r.code]) })),
    el("div", { class: "note" }, (d.notes ?? []).map((n: string) => bilingual(n)).join(" "), " ",
      t(`Metas: tabela estática conferida em ${date(d.targets_as_of)}.`, `Targets: static table checked on ${date(d.targets_as_of)}.`)),
    sourceList(d.sources)));
  v.setExport(() => tableExport("bancos_centrais", d.banks, cols.filter((c) => c.key !== "pending_decision")));
  statusOf(v, "BIS", d.sources, d.fixture, 36 * 60);
}

function panel(v: View, d: any) {
  const b = d.bank;
  v.subtitle(t(b.name_pt, b.name_en));
  const last = b.last_move;
  const tiles = el("div", { class: "kpis sm" },
    tile(t(b.rate_label_pt, b.rate_label_en), pc(b.rate), date(b.rate_date)),
    b.announced ? tile(t("Última decisão anunciada", "Latest announced decision"), announcedText(b.announced), "FXStreet") : null,
    tile(t("Último movimento", "Last move"), moveText(last, lang()), last ? `${date(last.date)} · ${num(last.from, 2)} → ${num(last.to, 2)}%` : null),
    tile(t("Inflação a/a", "CPI y/y"), pc(b.cpi), b.cpi_month ?? null),
    tile(t("Meta", "Target"), !b.target ? null : b.target.mid !== null ? `${num(b.target.mid, 1)}%` : `${num(b.target.low, 0)}–${num(b.target.high, 0)}%`,
      b.target ? `${b.target.measure} · ${t("tabela de", "table of")} ${date(d.targets_as_of)}` : null),
    tile(t("Juro real ex-post", "Ex-post real rate"), pc(b.real_rate), b.gap_pp === null ? null : t(`desvio da meta ${signed(b.gap_pp, 1)} pp`, `gap to target ${signed(b.gap_pp, 1)} pp`), { calc: true }),
    tile(t("Ativo total", "Total assets"), assetsText(b.assets), assetsSub(b.assets), b.assets?.proxy ? { calc: true } : undefined),
    tile(t("Próxima reunião", "Next meeting"), meetingText(b), b.next_approx ? t("data aproximada", "approximate date") : b.last_meeting ? `${t("anterior", "previous")} ${date(b.last_meeting)}` : null));

  const reserves: [string, number | null][] = d.reserves.map((r: any) => [`${r.month}-01`, r.fx_usd_bn]);
  const charts = el("div", { class: "ms-charts" },
    chart(t("Juro básico (datas de mudança)", "Policy rate (change dates)"), d.history, (x) => `${num(x, 2)}%`),
    chart(t("Inflação a/a, 36 meses", "CPI y/y, 36 months"), d.cpi_series.map(([m, x]: [string, number]) => [`${m}-01`, x]), (x) => `${num(x, 1)}%`),
    chart(t(`Ativo total (${b.assets?.ccy ?? ""} bi)`, `Total assets (${b.assets?.ccy ?? ""} bn)`), d.assets_series.map(([m, x]: [string, number]) => [`${m}-01`, x]), (x) => big(x * 1e9)),
    chart(t("Reservas cambiais sem ouro (US$ bi)", "FX reserves excl. gold (US$ bn)"), reserves, (x) => big(x * 1e9)),
    d.base_series?.length ? chart(t("Base monetária (RUB bi)", "Monetary base (RUB bn)"), d.base_series.map(([m, x]: [string, number]) => [`${m}-01`, x]), (x) => big(x * 1e9)) : null);

  const mt = d.meetings;
  const meetings = el("div", { class: "note" },
    mt.error ? bilingual(mt.error)
      : mt.exhausted ? t("O calendário publicado não tem datas futuras.", "The published schedule has no future date.")
        : `${t("Próximas", "Upcoming")}: ${mt.next.map((x: string) => date(x)).join(" · ")}`,
    mt.note ? ` — ${bilingual(mt.note)}` : "", " ",
    mt.source_url ? el("a", { href: mt.source_url, target: "_blank", rel: "noreferrer" }, t("calendário", "calendar")) : null);

  const releases = d.releases.length
    ? el("ul", { class: "ms-links" }, d.releases.map((r: any) => el("li", {},
      el("span", { class: "ms-m" }, `${date(r.date)} · `), r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer" }, r.title) : r.title)))
    : el("div", { class: "note" }, t("Nenhum comunicado de política monetária no feed agora. ", "No monetary policy release in the feed now. "),
      b.page ? el("a", { href: b.page, target: "_blank", rel: "noreferrer" }, t("Abrir a página do banco", "Open the bank's page")) : null);

  fill(v.body, el("div", { class: "ms" },
    b.pending_decision ? el("div", { class: "note warn" }, t(
      `Houve reunião em ${date(b.pending_decision)}, depois do último dado da série do BIS (${date(b.rate_date)}): a taxa acima pode ser a anterior à decisão.`,
      `A meeting took place on ${date(b.pending_decision)}, after the last BIS observation (${date(b.rate_date)}): the rate above may be the one from before it.`)) : null,
    tiles, charts, sect(t("Reuniões", "Meetings")), meetings, sect(t("Últimos comunicados", "Latest releases")), releases,
    el("div", { class: "ms-m ms-links" }, t("Relacionados: ", "Related: "),
      b.code === "FED" || b.code === "BCB" ? el("button", { type: "button", class: "btn sm", onclick: () => v.run(`FOMS ${b.code}`) }, "FOMS") : null, " ",
      el("button", { type: "button", class: "btn sm", onclick: () => v.run(`COUN ${b.area}`) }, `COUN ${b.area}`)),
    sourceList(d.sources)));
  const cols: Col<any>[] = [{ key: "date", label: t("Data", "Date") }, { key: "rate", label: t("Juro (%)", "Rate (%)"), num: true }];
  v.setExport(() => tableExport(`${b.code}_juros`, d.history.map(([day, rate]: [string, number]) => ({ date: day, rate })), cols));
  statusOf(v, "BIS", d.sources, d.fixture, 36 * 60);
}

async function render(v: View, fixed?: string) {
  const code = fixed ?? bankOf(v.ctx.tails);
  toolbar(v, code);
  loading(v, "BIS");
  try {
    if (code) panel(v, await api(`/api/cbrt/${code}`, { signal: v.signal, timeoutMs: 90_000 }));
    else overview(v, await api("/api/cbrt", { signal: v.signal, timeoutMs: 90_000 }));
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "CBRT",
  title: ["Bancos centrais — juros e inflação", "Central banks — rates and inflation"],
  examples: ["CBRT", "CBRT ECB", "BOE", "ECB", "BOJ"],
  usage: "CBRT [FED|ECB|BOE|BOJ|BOC|SNB|RBA|PBOC|CBR|RBI|BCB]",
  help: [
    "Onze bancos centrais lado a lado e um painel para cada um. Juro básico e mudanças, inflação (CPI a/a) e ativo total vêm do BIS, para serem comparáveis; o juro do Fed é o meio da faixa. A última decisão anunciada vem do calendário FXStreet (a série do BIS pode atrasar dias). Rússia: o BIS não tem o ativo total; usa-se a pesquisa monetária do Banco da Rússia (soma dos ativos líquidos, aproximação). Juro real ex-post = (1+juro)/(1+inflação) − 1, calculado aqui (itálico). Metas de inflação são uma tabela estática com data. Reservas: liquidez internacional do FMI. Reuniões: calendário do Fed e do Copom ao vivo; os demais, calendário publicado de 2026/2027; PBoC: datas do LPR pelo calendário FXStreet (aproximadas quando faltam). Comunicados: feed de imprensa de cada banco (PBoC: página inicial em inglês; Banco da Rússia: texto da última decisão em inglês). Um ponto de exclamação marca decisão mais nova que a série do BIS. Atalhos: ECB, BOE, BOJ, BOC, RBA, PBOC, SNB, CBR, RBI (BOE, BOC e RBA sozinhos abrem o banco; com US, o ativo).",
    "Eleven central banks side by side and a panel for each. Policy rate and its changes, inflation (CPI y/y) and total assets come from the BIS so they compare; the Fed rate is the middle of the range. The latest announced decision comes from the FXStreet calendar (the BIS series can trail by days). Russia: the BIS has no total assets; the Bank of Russia's monetary survey is used (sum of net asset items, a proxy). Ex-post real rate = (1+rate)/(1+inflation) − 1, computed here (italics). Inflation targets are a dated static table. Reserves: IMF International Liquidity. Meetings: the Fed calendar and Copom live; the others from their published 2026/2027 schedules; PBoC: LPR dates from the FXStreet calendar (approximate when missing). Releases: each bank's press feed (PBoC: its English home page; Bank of Russia: the latest decision statement in English). An exclamation mark flags a decision newer than the BIS series. Shortcuts: ECB, BOE, BOJ, BOC, RBA, PBOC, SNB, CBR, RBI (BOE, BOC and RBA alone open the bank; with US, the security).",
  ],
  tails: [...CODES, "US", "FOMC", "FRS", "BCE", "EU", "XM", "GB", "UK", "JP", "CA", "CH", "AU", "CN", "RU", "IN", "RBOI", "BR", "COPOM"],
  render: (v) => render(v),
});

register({
  name: "ECB",
  title: ["Banco Central Europeu", "European Central Bank"],
  usage: "ECB",
  help: [
    "Painel do Banco Central Europeu (o mesmo que CBRT ECB): taxa de depósito, inflação, balanço, reservas, reuniões e comunicados.",
    "European Central Bank panel (same as CBRT ECB): deposit rate, inflation, balance sheet, reserves, meetings and releases.",
  ],
  render: (v) => render(v, "ECB"),
});

register({
  name: "BOJ",
  title: ["Banco do Japão", "Bank of Japan"],
  usage: "BOJ",
  help: [
    "Painel do Banco do Japão (o mesmo que CBRT BOJ): juro, inflação, balanço, reservas, reuniões e comunicados.",
    "Bank of Japan panel (same as CBRT BOJ): rate, inflation, balance sheet, reserves, meetings and releases.",
  ],
  render: (v) => render(v, "BOJ"),
});

register({
  name: "PBOC",
  title: ["Banco Popular da China", "People's Bank of China"],
  usage: "PBOC",
  help: [
    "Painel do Banco Popular da China (o mesmo que CBRT PBOC): LPR de 1 ano, inflação, balanço e reservas.",
    "People's Bank of China panel (same as CBRT PBOC): 1-year LPR, inflation, balance sheet and reserves.",
  ],
  render: (v) => render(v, "PBOC"),
});

register({
  name: "SNB",
  title: ["Banco Nacional Suíço", "Swiss National Bank"],
  usage: "SNB",
  help: [
    "Painel do Banco Nacional Suíço (o mesmo que CBRT SNB): taxa de política, inflação, balanço, reservas, reuniões e comunicados.",
    "Swiss National Bank panel (same as CBRT SNB): policy rate, inflation, balance sheet, reserves, meetings and releases.",
  ],
  render: (v) => render(v, "SNB"),
});

register({
  name: "CBR",
  title: ["Banco da Rússia", "Bank of Russia"],
  usage: "CBR",
  help: [
    "Painel do Banco da Rússia (o mesmo que CBRT CBR): taxa básica, inflação, reservas, reuniões e comunicados.",
    "Bank of Russia panel (same as CBRT CBR): key rate, inflation, reserves, meetings and releases.",
  ],
  render: (v) => render(v, "CBR"),
});

register({
  name: "RBI",
  title: ["Banco Central da Índia", "Reserve Bank of India"],
  usage: "RBI",
  help: [
    "Painel do Banco Central da Índia (o mesmo que CBRT RBI): repo rate, inflação, balanço, reservas e comunicados.",
    "Reserve Bank of India panel (same as CBRT RBI): repo rate, inflation, balance sheet, reserves and releases.",
  ],
  render: (v) => render(v, "RBI"),
});

register({
  name: "BOE",
  title: ["Banco da Inglaterra", "Bank of England"],
  usage: "BOE   (ativo: BOE US / BOE US EQUITY)",
  help: [
    "Painel do Banco da Inglaterra (o mesmo que CBRT BOE): Bank Rate, inflação, balanço, reservas, reuniões e comunicados. Como no terminal, BOE sozinho abre a função; o ativo de mesmo código é BOE US.",
    "Bank of England panel (same as CBRT BOE): policy rate, inflation, balance sheet, reserves, meetings and releases. As on the terminal, BOE alone opens the function; the security with the same code is BOE US.",
  ],
  render: (v) => render(v, "BOE"),
});

register({
  name: "BOC",
  title: ["Banco do Canadá", "Bank of Canada"],
  usage: "BOC   (ativo: BOC US / BOC US EQUITY)",
  help: [
    "Painel do Banco do Canadá (o mesmo que CBRT BOC): taxa básica (overnight target), inflação, balanço, reservas, reuniões e comunicados. Como no terminal, BOC sozinho abre a função; o ativo de mesmo código é BOC US.",
    "Bank of Canada panel (same as CBRT BOC): policy rate, inflation, balance sheet, reserves, meetings and releases. As on the terminal, BOC alone opens the function; the security with the same code is BOC US.",
  ],
  render: (v) => render(v, "BOC"),
});

register({
  name: "RBA",
  title: ["Banco da Reserva da Austrália", "Reserve Bank of Australia"],
  usage: "RBA   (ativo: RBA US / RBA US EQUITY)",
  help: [
    "Painel do Banco da Reserva da Austrália (o mesmo que CBRT RBA): cash rate, inflação, balanço, reservas, reuniões e comunicados. Como no terminal, RBA sozinho abre a função; o ativo de mesmo código é RBA US.",
    "Reserve Bank of Australia panel (same as CBRT RBA): policy rate, inflation, balance sheet, reserves, meetings and releases. As on the terminal, RBA alone opens the function; the security with the same code is RBA US.",
  ],
  render: (v) => render(v, "RBA"),
});
