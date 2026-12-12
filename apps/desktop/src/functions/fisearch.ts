// SRCH (fixed-income search with autocomplete) and COMB (bond comparables) over SND + ANBIMA + CVM sector + Tesouro.
// Both screens declare their result as a draggable list (kind "bond"): onto a PBQuant notebook field, W, DEB…
import { listOf } from "../listdrag";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";

function ensureStyle() {
  if (document.getElementById("fis-style")) return;
  document.head.append(el("style", { id: "fis-style" },
    ".fis-box { position: relative; display: inline-flex; } .fis-box input { width: 380px; }" +
    ".fis-sug { position: absolute; top: 100%; left: 0; z-index: 30; min-width: 380px; max-height: 280px; overflow: auto; margin-top: 2px;" +
    " background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--r-sm); box-shadow: 0 6px 18px rgb(0 0 0 / 25%); }" +
    ".fis-sug div { padding: 4px 10px; cursor: pointer; display: flex; justify-content: space-between; gap: 12px; font-size: var(--fs-sm); }" +
    ".fis-sug div span { color: var(--text-secondary); } .fis-sug div.on, .fis-sug div:hover { background: var(--accent-soft); }" +
    ".fis-strip { padding: 8px 8px 4px; display: flex; flex-wrap: wrap; gap: 6px; }" +
    ".fis-sect { margin: 10px 8px 4px; font-weight: 600; color: var(--text-primary); }" +
    ".fis-note { margin: 8px; color: var(--text-secondary); font-size: var(--fs-sm); line-height: 1.45; }"));
}

const chip = (label: string, val: string | null, title?: string) =>
  el("span", { class: "covchip", title }, `${label} `, el("b", {}, val ?? "—"));
const pctOrNull = (x: any, d = 2) => (x == null ? null : `${num(x, d)}%`);
const pp = (x: any, d = 2) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, d)} p.p.`);

/** Query box with suggestions from /api/srch/suggest: ↑ ↓ choose, Tab or click takes one, Enter runs. */
function queryBox(value: string, signal: AbortSignal, run: (q: string) => void): HTMLElement {
  const input = el("input", { value, spellcheck: "false", autocomplete: "off", "aria-autocomplete": "list",
    placeholder: t("ex.: ipca 5-10a incentivada setor:energia", "e.g. ipca 5-10a incentivada setor:energia") }) as HTMLInputElement;
  const list = el("div", { class: "fis-sug", role: "listbox", hidden: true });
  let items: { value: string; label: string }[] = [];
  let on = -1;
  let timer = 0;
  const paint = () => {
    list.replaceChildren(...items.map((s, i) => el("div", { class: i === on ? "on" : "", role: "option",
      onmousedown: (e: MouseEvent) => { e.preventDefault(); take(i); } }, s.value, el("span", {}, s.label))));
    list.hidden = !items.length;
  };
  const take = (i: number) => {
    if (!items[i]) return;
    input.value = items[i].value + " ";
    items = [];
    paint();
    input.focus();
    ask();
  };
  const ask = () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(async () => {
      try {
        const d = await api(`/api/srch/suggest?${qs({ q: input.value })}`, { signal });
        items = d.suggestions ?? [];
        on = -1;
        paint();
      } catch { /* suggestions are optional */ }
    }, 160);
  };
  input.addEventListener("input", ask);
  input.addEventListener("focus", ask);
  input.addEventListener("blur", () => window.setTimeout(() => { items = []; paint(); }, 120));
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && items.length) { on = (on + 1) % items.length; paint(); e.preventDefault(); }
    else if (e.key === "ArrowUp" && items.length) { on = (on - 1 + items.length) % items.length; paint(); e.preventDefault(); }
    else if (e.key === "Tab" && items.length) { take(on < 0 ? 0 : on); e.preventDefault(); }
    else if (e.key === "Escape") { items = []; paint(); }
    else if (e.key === "Enter") {
      if (on >= 0 && items[on]) { take(on); e.preventDefault(); return; }
      items = []; paint(); run(input.value.trim());
    }
  });
  return el("span", { class: "fis-box" }, input, list);
}

const SRCH_HELP_EX = ["SRCH ipca 5-10a incentivada", "SRCH di setor:energia anbima", "SRCH tesouro ipca 10a", "SRCH PETR4"];

register({
  name: "SRCH",
  title: ["Busca de renda fixa", "Fixed-income search"],
  usage: "SRCH [palavras: emissor | código | ISIN | ticker | CNPJ, ipca|di|pre|igpm, 5a | 2-5a, incentivada, anbima, tesouro, todas, setor:x, saldo>N]",
  examples: SRCH_HELP_EX,
  help: [
    "Busca debêntures (arquivo público do SND) com a taxa indicativa ANBIMA do dia, o setor do emissor (cadastro CVM, pelo CNPJ) e, com a palavra tesouro, os títulos do Tesouro Direto à venda. Escreva palavras como no autocompletar: indexador (ipca, di, pre, igpm), prazo até o vencimento (10a = 9 a 11 anos, 5-10a), incentivada (Lei 12.431), anbima (só com taxa ANBIMA), setor:energia, saldo>500 (R$ milhões), todas (inclui vencidas) e o resto como emissor, código, ISIN, ticker da ação ou CNPJ; vários códigos juntos listam exatamente esses títulos. Clique numa linha para os comparáveis (COMB). A lista de resultados arrasta para um caderno do PBQuant, para o W ou outro painel. Rating de crédito não tem fonte gratuita, então não há filtro de grau de investimento.",
    "Searches debentures (the SND public file) with ANBIMA's indicative rate of the day, the issuer's sector (CVM register, by CNPJ) and, with the word tesouro, the Tesouro Direto bonds on sale. Type words as the autocomplete suggests: indexer (ipca, di, pre, igpm), years to maturity (10a = 9 to 11 years, 5-10a), incentivada (Law 12.431), anbima (only with an ANBIMA rate), setor:energia, saldo>500 (R$ million), todas (adds matured) and the rest as issuer, code, ISIN, share ticker or CNPJ; several codes together list exactly those bonds. Click a row for its comparables (COMB). The result list drags onto a PBQuant notebook, W or another panel. Credit ratings have no free source, so there is no investment-grade filter.",
  ],
  async render(v) {
    ensureStyle();
    const query = [v.ctx.security, ...v.ctx.tails].filter(Boolean).join(" ").trim();
    v.tool.replaceChildren(queryBox(query.toLowerCase(), v.signal, (q) => v.retail(q.split(/\s+/).filter(Boolean))));
    if (!query) return emptyState(v, "Escreva uma busca (o campo sugere palavras)", "Type a search (the box suggests words)", SRCH_HELP_EX);
    loading(v, "SND + ANBIMA + CVM");
    try {
      const d = await api(`/api/srch?${qs({ q: query })}`, { signal: v.signal });
      renderSearch(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function filterChips(f: Record<string, any>) {
  const out: HTMLElement[] = [];
  if (f.index) out.push(chip(t("Indexador", "Indexer"), f.index));
  if (f.years) out.push(chip(t("Prazo", "Maturity"), `${num(f.years[0], 0)}–${num(f.years[1], 0)} ${t("anos", "yrs")}`));
  if (f.incent) out.push(chip("12.431", t("sim", "yes")));
  if (f.rated) out.push(chip("ANBIMA", t("com taxa", "rated")));
  if (f.sector) out.push(chip(t("Setor", "Sector"), f.sector));
  if (f.min_out) out.push(chip(t("Saldo >", "Outst. >"), `R$ ${num(f.min_out, 0)} mi`));
  if (f.tesouro) out.push(chip("Tesouro", t("incluído", "included")));
  if (f.all) out.push(chip(t("Situação", "Status"), t("todas", "all")));
  if (f.q) out.push(chip(t("Texto", "Text"), f.q));
  return out;
}

const bondCols = (): Col<any>[] => [
  { key: "code", label: t("Código", "Code"), width: "150px" },
  { key: "issuer", label: t("Emissor", "Issuer") },
  { key: "sector", label: t("Setor (CVM)", "Sector (CVM)"), width: "150px" },
  { key: "indexer", label: t("Remuneração", "Coupon"), width: "120px" },
  { key: "maturity", label: t("Vencimento", "Maturity"), width: "84px", fmt: (x) => date(x) },
  { key: "years", label: t("Anos", "Years"), num: true, width: "52px", fmt: (x) => (x == null ? null : num(x, 1)) },
  { key: "duration", label: "Duration", num: true, width: "64px", fmt: (x) => (x == null ? null : num(x, 2)),
    headTitle: t("Duration ANBIMA em anos (dias úteis ÷ 252)", "ANBIMA duration in years (business days ÷ 252)") },
  { key: "rate", label: t("Taxa", "Rate"), num: true, width: "70px", fmt: (x) => pctOrNull(x),
    headTitle: t("Taxa indicativa ANBIMA (Tesouro: taxa de compra)", "ANBIMA indicative rate (Tesouro: buy rate)") },
];

function renderSearch(v: View, d: any) {
  const rows: any[] = d.rows ?? [];
  const f = d.filters ?? {};
  if (!rows.length) return emptyState(v, "Nenhum título com esses filtros", "No bond matches these filters", SRCH_HELP_EX);
  v.setList?.(() => listOf("SRCH", `SRCH ${d.query ?? ""}`.trim(), rows, (r) => r.code, "bond", (r) => r.issuer));
  const cols: Col<any>[] = [
    ...bondCols(),
    { key: "pu", label: "PU", num: true, width: "80px", fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "outstanding", label: t("Saldo R$", "Outst. R$"), num: true, width: "76px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "incentivized", label: "12.431", width: "46px", fmt: (x) => (x ? t("sim", "yes") : null) },
  ];
  fill(v.body,
    el("div", { class: "fis-strip" }, chip(t("Encontrados", "Found"), `${d.count}${d.truncated ? ` (${t("mostrando", "showing")} ${rows.length})` : ""}`),
      ...filterChips(f), d.anbima_date ? chip("ANBIMA", date(d.anbima_date)) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    table(rows, cols, { fit: true, onRow: (r) => (r.kind === "DEB" ? v.run(`COMB ${r.code}`) : v.run("TD")) }),
    el("div", { class: "fis-note" }, (d.notes ?? []).join(" ")));
  v.subtitle(d.query ?? "");
  v.setExport(() => tableExport(`srch_${(d.query ?? "").replace(/\W+/g, "_")}`, rows, cols));
  v.status({ source: d.source, base: t("clique = comparáveis (COMB) · arraste a lista pelo ícone do painel", "click = comparables (COMB) · drag the list from the panel icon"),
             badge: d.stale ? "stale" : "fresh" });
}

const WINDOWS = [20, 60, 120, 250];

register({
  name: "COMB",
  title: ["Comparáveis de um título", "Bond comparables"],
  tails: WINDOWS.map(String),
  usage: "COMB <código da debênture> [20|60|120|250]",
  examples: ["COMB PETR17", "PETR17 COMB 120"],
  help: [
    "Comparáveis de uma debênture: os outros títulos do mesmo emissor e títulos de outros emissores com o mesmo tipo de indexador e duration parecida (±35%), primeiro os do mesmo setor. Para cada um, a taxa ANBIMA, o diferencial para o alvo (taxa do alvo − taxa do comparável, em p.p.) e as estatísticas desse diferencial no histórico local da ANBIMA (mínimo, máximo, média, desvio, z e número de datas em comum, na janela escolhida). A ANBIMA publica só os últimos 5 dias úteis, então o histórico cresce enquanto o worker lê os arquivos diários. A lista (alvo + emissor + comparáveis) arrasta para um caderno do PBQuant, como o de pares de títulos.",
    "Comparables of a debenture: the issuer's other bonds and bonds of other issuers with the same kind of indexer and a similar duration (±35%), same sector first. For each, the ANBIMA rate, the differential to the target (target rate − comparable rate, in pp) and the statistics of that differential over the local ANBIMA history (min, max, mean, std, z and number of common dates, in the chosen window). ANBIMA publishes only the last 5 business days, so the history grows while the worker reads the daily files. The list (target + issuer + comparables) drags onto a PBQuant notebook, such as the bond pairs one.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const win = Number(tails.find((x) => WINDOWS.includes(Number(x))) ?? 60);
    const code = (v.ctx.security ?? tails.find((x) => !WINDOWS.includes(Number(x))) ?? "").toUpperCase();
    v.tool.replaceChildren(el("span", { class: "chips" },
      ...WINDOWS.map((w) => el("button", { class: `chip ${w === win ? "on" : ""}`, title: t("Datas em comum nas estatísticas", "Common dates in the statistics"),
        onclick: () => v.retail([...(v.ctx.security ? [] : [code]), String(w)]) }, `${w}d`))));
    if (!code) return emptyState(v, "Informe o código de uma debênture", "Give a debenture code", ["COMB PETR17", "SRCH ipca 5-10a"]);
    loading(v, "SND + ANBIMA");
    try {
      const d = await api(`/api/comb/${encodeURIComponent(code)}?${qs({ window: win })}`, { signal: v.signal });
      renderComb(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderComb(v: View, d: any) {
  const tg = d.target ?? {};
  const issuer: any[] = d.issuer ?? [], comps: any[] = d.comparables ?? [];
  v.setList?.(() => listOf("COMB", `COMB ${d.code}`, [tg, ...issuer, ...comps], (r) => r.code, "bond", (r) => r.issuer));
  const histCols: Col<any>[] = [
    { key: "diff", label: t("Dif. hoje", "Diff now"), num: true, width: "84px", fmt: (x) => pp(x), raw: (r) => r.diff, heat: true,
      headTitle: t("Taxa do alvo − taxa do comparável", "Target rate − comparable rate") },
    { key: "h_n", label: t("Datas", "Dates"), num: true, width: "48px", raw: (r) => r.hist?.n, fmt: (_x, r) => r.hist?.n ?? null },
    { key: "h_min", label: "Min", num: true, width: "60px", raw: (r) => r.hist?.min, fmt: (_x, r) => (r.hist?.min == null ? null : num(r.hist.min, 2)) },
    { key: "h_max", label: "Max", num: true, width: "60px", raw: (r) => r.hist?.max, fmt: (_x, r) => (r.hist?.max == null ? null : num(r.hist.max, 2)) },
    { key: "h_mean", label: t("Média", "Mean"), num: true, width: "60px", raw: (r) => r.hist?.mean, fmt: (_x, r) => (r.hist?.mean == null ? null : num(r.hist.mean, 2)) },
    { key: "h_std", label: t("Desvio", "Std"), num: true, width: "60px", raw: (r) => r.hist?.std, fmt: (_x, r) => (r.hist?.std == null ? null : num(r.hist.std, 2)) },
    { key: "h_z", label: "z", num: true, width: "52px", raw: (r) => r.hist?.z, heat: true, fmt: (_x, r) => (r.hist?.z == null ? null : num(r.hist.z, 2)),
      headTitle: t("z do diferencial na janela: positivo = alvo mais barato que o habitual", "z of the differential in the window: positive = target cheaper than usual") },
  ];
  const cols = [...bondCols(), ...histCols];
  const sect = (title: string, rows: any[], empty: string) => [el("div", { class: "fis-sect" }, `${title} (${rows.length})`),
    rows.length ? table(rows, cols, { fit: true, onRow: (r) => v.run(`COMB ${r.code}`) }) : el("div", { class: "fis-note" }, empty)];
  fill(v.body,
    el("div", { class: "fis-strip" }, chip(t("Alvo", "Target"), tg.code), chip(t("Emissor", "Issuer"), tg.issuer ?? null),
      chip(t("Setor", "Sector"), tg.sector ?? null), chip(t("Remuneração", "Coupon"), tg.indexer ?? null),
      chip(t("Vencimento", "Maturity"), tg.maturity ? date(tg.maturity) : null), chip(t("Taxa", "Rate"), pctOrNull(tg.rate)),
      chip("Duration", tg.duration == null ? null : num(tg.duration, 2)),
      chip(t("Histórico ANBIMA", "ANBIMA history"), `${tg.history_days ?? 0} ${t("dias", "days")}`, t("Dias de taxa gravados localmente", "Days of rate stored locally")),
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    ...sect(t("Títulos do mesmo emissor", "Same issuer"), issuer, t("Nenhum outro título ativo do emissor", "No other active bond of the issuer")),
    ...sect(t("Comparáveis (mesmo indexador, duration parecida)", "Comparables (same indexer, similar duration)"), comps,
      t("Nenhum comparável com taxa ANBIMA", "No comparable with an ANBIMA rate")),
    el("div", { class: "fis-note" }, (d.notes ?? []).join(" ")));
  v.subtitle(`${tg.code ?? d.code} · ${tg.issuer ?? ""}`);
  v.setExport(() => tableExport(`comb_${d.code}`, [...issuer, ...comps].map((r) => ({ ...r, h_n: r.hist?.n, h_min: r.hist?.min,
    h_max: r.hist?.max, h_mean: r.hist?.mean, h_std: r.hist?.std, h_z: r.hist?.z })), cols));
  v.status({ source: d.source, base: t(`janela de ${d.window} datas · clique = comparáveis daquele título`, `window of ${d.window} dates · click = that bond's comparables`),
             badge: d.stale ? "stale" : "fresh" });
}
