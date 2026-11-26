// CFVL — commodity fair values: the futures-based swaps matrix. Each cell is the average of listed futures over the pricing
// days of a tenor (worker commcurve.py /api/comm/fairvalues), spreads and cracks are computed from those averages; no model.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, toast } from "../ui";
import { popover } from "./charttools";
import { addDays } from "./commcore";
import { keyed, unitText } from "./commcmds";
import "./cfvl.css";

interface Cell { v: number; p: number | null; main: string; sec: string | null; legs: [string, number][] }
interface ColSpec { id: string; label: string; unit: string; cur: string | null; dec: number; roots: string[] }
interface TenorRow { sec: "M" | "Q" | "Y"; pt: string; en: string; partial: boolean; cells: Record<string, Cell> }
interface Move { col: string; label: string; pt: string; en: string; ticker: string; sec: string | null; pct: number; prev: number; cur: number; unit: string }
interface Matrix {
  family: string; pt: string; en: string; tenor: string; fx: string; fx_rates: { EURUSD?: number | null; USDBRL?: number | null; date?: string | null }; asOf: string; requested: string | null;
  cols: ColSpec[]; rows: TenorRow[]; empty: string[]; insights: { up: Move[]; down: Move[] }; errors: Record<string, string>;
  families: { id: string; pt: string; en: string }[]; strips: { root: string; asOf: string; source: string; pt: string; en: string }[];
  source: string; fixture: boolean; ingested_at: string | null; stale: boolean; method: { pt: string; en: string };
}
const FAMILIES: [string, string, string][] = [["OIL", "Petróleo e derivados", "Crude & Products"], ["GAS", "Gás natural", "Natural Gas"], ["METALS", "Metais", "Metals"],
  ["GRAINS", "Grãos e oleaginosas", "Grains & Oilseeds"], ["SOFTS", "Softs", "Softs"], ["LIVESTOCK", "Pecuária e laticínios", "Livestock & Dairy"], ["B3", "Agrícolas B3", "B3 Agriculture"]];
const TENORS = ["specific", "rolling", "hybrid"] as const;
type Tenor = typeof TENORS[number];
const FXS = ["DEFAULT", "USD", "EUR", "BRL"];
interface Prefs { tenor: Tenor; fx: string; months: number; quarters: number; years: number; hidden: Record<string, string[]>; order: Record<string, string[]>; recent: string[]; insights: boolean }
const prefs = (): Prefs => ({ tenor: "specific", fx: "DEFAULT", months: 10, quarters: 5, years: 3, hidden: {}, order: {}, recent: [], insights: true, ...load<Partial<Prefs>>("pbb.cfvl", {}) });
const SECTIONS = { M: ["Mensal", "Monthly"], Q: ["Trimestral", "Quarterly"], Y: ["Anual", "Yearly"] } as const;

register({
  name: "CFVL",
  title: ["Valores justos de commodities", "Commodity Fair Values"],
  usage: "CFVL [OIL|GAS|METALS|GRAINS|SOFTS|LIVESTOCK|B3|WTI|BRENT|NG|…] [SPECIFIC|ROLLING|HYBRID] [USD|EUR|BRL]",
  tails: ["OIL", "GAS", "METALS", "GRAINS", "SOFTS", "LIVESTOCK", "B3", "SPECIFIC", "ROLLING", "HYBRID", "USD", "EUR", "BRL", "WTI", "BRENT", "NG", "COPPER", "CCM", "SOY", "BGI"],
  examples: ["CFVL", "CFVL GAS", "CFVL METALS ROLLING", "CFVL GRAINS BRL"],
  help: ["Matriz de swaps implícitos nos futuros: para cada prazo (mês, trimestre, ano, ou janelas móveis), a média do contrato de referência nos dias úteis, com spreads e cracks nas unidades certas. Sem modelo: só preços de contratos listados. Branco = mudou desde a última atualização. Embaixo, as maiores variações do dia.",
    "Futures-implied swap matrix: for each tenor (month, quarter, year, or rolling windows), the average of the reference contract over the business days, with spreads and cracks in the right units. No model: prices of listed contracts only. White = changed since the last refresh. Below, the day's largest moves."],
  async render(v) {
    await renderMatrix(v);
  },
});

async function renderMatrix(v: View) {
  const p = prefs();
  const tails = v.ctx.tails;
  const asked = tails.find((x) => !TENORS.includes(x.toLowerCase() as Tenor) && !FXS.includes(x) && !/^\d{4}-\d{2}-\d{2}$/.test(x)) ?? "OIL";
  const tenor: Tenor = TENORS.find((x) => tails.includes(x.toUpperCase())) ?? p.tenor;
  const fx = FXS.find((x) => tails.includes(x)) ?? p.fx;
  const day = tails.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)) ?? "";
  const keep = (o: Partial<Prefs>) => { Object.assign(p, o); save("pbb.cfvl", p); };
  const go = (o: { family?: string; tenor?: Tenor; fx?: string; day?: string }) => {
    if (o.tenor) keep({ tenor: o.tenor });
    if (o.fx) keep({ fx: o.fx });
    const f = o.family ?? d?.family ?? asked, dd = o.day ?? day;
    v.retail([f, (o.tenor ?? tenor).toUpperCase(), ...((o.fx ?? fx) === "DEFAULT" ? [] : [o.fx ?? fx]), ...(dd ? [dd] : [])]);
  };
  let d: Matrix | null = null;
  let before = new Map<string, number>();
  let changed = new Set<string>();
  const famName = (id: string) => { const f = FAMILIES.find(([k]) => k === id); return f ? t(f[1], f[2]) : id; };
  const today = new Date().toISOString().slice(0, 10);

  function paintHead() {
    const radios = el("div", { class: "cfvl-radios", role: "radiogroup", "aria-label": t("Tipo de prazo", "Tenor Type") }, el("span", {}, t("Tipo de prazo:", "Tenor Type:")),
      ...([["specific", "Calendário", "Specific"], ["rolling", "Móvel", "Rolling"], ["hybrid", "Híbrido", "Hybrid"]] as const).map(([k, pt, en]) =>
        el("label", { title: k === "specific" ? t("Meses, trimestres e anos civis", "Calendar months, quarters and years") : k === "rolling" ? t("Janelas a partir de hoje (1M, 2M… 1T, 1A)", "Windows from today (1M, 2M… 1Q, 1Y)")
          : t("Meses civis; trimestres e anos móveis", "Calendar months; rolling quarters and years") },
          el("input", { type: "radio", name: `cfvl-tenor-${v.panelId}`, checked: tenor === k, onchange: () => go({ tenor: k }) }), t(pt, en))));
    const fxPick = pickField(fx === "DEFAULT" ? "Default" : fx, () => FXS.map((x) => ({ label: x === "DEFAULT" ? t("Padrão (moeda de cada contrato)", "Default (each contract's currency)") : x, checked: x === fx, run: () => go({ fx: x }) })), "cfvl-fx");
    const pricing = el("input", { class: "bb-amber-input", type: "date", value: day || today, min: addDays(today, -365), max: today, "aria-label": t("Data-base", "Pricing date"),
      title: t("Ajustes daquele pregão (até um ano atrás)", "Settlements of that session (up to a year back)"), onchange: () => { if (pricing.value && pricing.checkValidity()) go({ day: pricing.value === today ? "" : pricing.value }); } });
    pricing.addEventListener("keydown", (e) => e.stopPropagation());
    const tenBtn: HTMLElement = el("button", { type: "button", onclick: () => popover(tenBtn, tenorsBody()) }, t("Editar prazos", "Edit Tenors"));
    const fold = el("button", { type: "button", title: t("Insights de preço", "Pricing Insights"), "aria-label": t("Mostrar / ocultar insights", "Show / hide insights"), onclick: () => { keep({ insights: !p.insights }); paintHead(); paint(); } }, p.insights ? "»" : "«");
    v.tool.replaceChildren(el("div", { class: "cfvl-head" },
      redBar({
        box: el("button", { type: "button", class: "cfvl-box", title: t("Escolher a família", "Choose the family"), onclick: () => browse.click() }, d ? (d.family === "OIL" ? t("Swaps sobre futuros", "Futures Based Swaps") : `${t("Swaps", "Swaps")}: ${famName(d.family)}`) : famName(asked)),
        acts: [browse, recent(), keyed(97, menuAct(null, t("Editar", "Edit"), editMenu)), keyed(98, menuAct(null, t("Compartilhar", "Share"), () => [
          { label: t("Copiar o comando deste painel", "Copy this panel's command"), run: copyLink },
          { label: t("Copiar a tabela (TSV)", "Copy the table (TSV)"), run: copyTable }])),
        keyed(99, actBtn(null, t("Exportar", "Export"), () => v.exportCsv?.()))],
        right: [t("Valores justos de commodities", "Commodity Fair Values")],
      }),
      el("div", { class: "cfvl-bar" }, el("div", { class: "seg" }, tenBtn, fold), radios, el("span", { class: "cfvl-l" }, "FX:"), fxPick, el("span", { class: "cfvl-l" }, t("Data:", "Date:")), pricing)));
    function recent() {
      return keyed(96, menuAct(null, t("Recentes", "Recent"), () => p.recent.length ? p.recent.map((cmd) => ({ label: cmd, run: () => v.run(cmd) })) : [{ label: t("Nada ainda", "Nothing yet"), run: () => undefined, disabled: true }]));
    }
    function copyTable() {
      const x = exported();
      void copy([x.header, ...x.rows].map((r) => r.join("\t")).join("\n"), t("Tabela copiada", "Table copied"));
    }
  }
  const browse = keyed(95, menuAct(null, t("Procurar", "Browse"), () => FAMILIES.map(([id, pt, en], i) => ({ label: t(pt, en), checked: id === d?.family, ...(i ? {} : { head: t("FAMÍLIAS", "FAMILIES") }), run: () => go({ family: id }) })), false));
  const command = () => ["CFVL", d?.family ?? asked, tenor.toUpperCase(), ...(fx === "DEFAULT" ? [] : [fx]), ...(day ? [day] : [])].join(" ");
  async function copy(text: string, said: string) {
    try { await navigator.clipboard.writeText(text); toast(said); } catch { toast(t("A área de transferência não está disponível", "The clipboard is not available")); }
  }
  function copyLink() { void copy(command(), t(`Copiado: ${command()}`, `Copied: ${command()}`)); }
  const columns = (): ColSpec[] => {
    if (!d) return [];
    const order = p.order[d.family] ?? [], hidden = new Set(p.hidden[d.family] ?? []);
    const at = (id: string) => { const i = order.indexOf(id); return i < 0 ? 1e3 + d!.cols.findIndex((c) => c.id === id) : i; };
    return d.cols.filter((c) => !hidden.has(c.id)).sort((a, b) => at(a.id) - at(b.id));
  };
  function editMenu(): MenuItem[] {
    if (!d) return [];
    const fam = d.family, hidden = new Set(p.hidden[fam] ?? []);
    return [...d.cols.map((c, i): MenuItem => ({ label: `${c.label}  (${unitText(c.unit)})`, checked: !hidden.has(c.id), ...(i ? {} : { head: t("COLUNAS (arraste o cabeçalho para mover)", "COLUMNS (drag a header to move)") }), run: () => {
      if (hidden.has(c.id)) hidden.delete(c.id); else hidden.add(c.id);
      keep({ hidden: { ...p.hidden, [fam]: [...hidden] } });
      paint();
    } })), { label: t("Colunas padrão", "Default columns"), sep: true, run: () => { keep({ hidden: { ...p.hidden, [fam]: [] }, order: { ...p.order, [fam]: [] } }); paint(); } }];
  }
  function tenorsBody() {
    const row = (key: "months" | "quarters" | "years", label: string, max: number) => el("label", { class: "ct-row" }, el("span", { class: "ct-lbl" }, label),
      el("input", { class: "bb-amber-input", type: "number", min: 0, max, value: p[key], style: { width: "7ch" }, onkeydown: (e: KeyboardEvent) => e.stopPropagation(), onchange: (e: Event) => {
        const i = e.target as HTMLInputElement;
        if (i.checkValidity() && Number.isInteger(i.valueAsNumber)) { keep({ [key]: i.valueAsNumber }); void refresh(false); }
      } }));
    return el("div", { class: "ct-pop-body" }, row("months", t("Meses", "Months"), 36), row("quarters", t("Trimestres", "Quarters"), 12), row("years", t("Anos", "Years"), 6));
  }
  const content = el("div", { class: "cfvl-workspace" });
  v.body.replaceChildren(content);
  paintHead();
  loading(v, "Yahoo · ICE · B3");
  numberKeys(v, (n) => {
    const b = n >= 95 && n <= 99 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (b) { setTimeout(() => b.click()); return true; }
    const tr = v.body.querySelector<HTMLElement>(`tr[data-n="${n}"]`);
    tr?.click();
    return !!tr;
  });

  const unitLine = (c: ColSpec) => `${c.label} · ${unitText(c.unit)} · ${c.roots.join(", ")}`;
  function cellTitle(c: ColSpec, r: TenorRow, x: Cell) {
    return [`${c.label} ${t(r.pt, r.en)}: ${num(x.v, c.dec)} ${unitText(c.unit)}`, x.p == null ? "" : `${t("Ajuste anterior", "Previous settlement")}: ${num(x.p, c.dec)}`,
      x.legs.length ? `${c.roots[0]}: ${x.legs.map(([s, w]) => `${s} ${num(w * 100, 0)}%`).join(" + ")}` : "", x.sec ? `${t("clique", "click")}: ${x.sec} GP` : ""].filter(Boolean).join("\n");
  }
  function paint() {
    if (!d) return;
    const cols = columns();
    let n = 1;
    const rows: HTMLElement[] = [];
    for (const sec of ["M", "Q", "Y"] as const) {
      const mine = d.rows.filter((r) => r.sec === sec);
      if (!mine.length) continue;
      n++; // the section line takes a number, as on the terminal (1) Monthly, 2) …)
      rows.push(el("tr", { class: "cfvl-sec" }, el("td", {}), el("th", { colspan: cols.length + 1, scope: "colgroup" }, t(SECTIONS[sec][0], SECTIONS[sec][1]))));
      for (const r of mine) {
        const k = n++;
        const main = cols.map((c) => r.cells[c.id]).find((x) => x?.sec);
        rows.push(el("tr", { "data-n": k, class: main ? "cfvl-go" : "", "data-sec": main?.sec ?? undefined, onclick: () => { if (main?.sec) v.run(`${main.sec} GP`); } },
          el("td", { class: "cfvl-n" }, `${k})`), el("th", { scope: "row", title: r.partial ? t("Meses restantes do trimestre", "Remaining months of the quarter") : undefined }, `${t(r.pt, r.en)}${r.partial ? "*" : ""}`),
          ...cols.map((c) => {
            const x = r.cells[c.id];
            return el("td", { class: `n${x && changed.has(`${r.en}|${c.id}`) ? " cfvl-new" : ""}${x ? "" : " missing"}`, title: x ? cellTitle(c, r, x) : t("Falta contrato listado em algum dia do prazo", "A day of the tenor has no listed contract"),
              onclick: (e: Event) => { if (x?.sec) { e.stopPropagation(); v.run(`${x.sec} GP`); } } }, x ? num(x.v, c.dec) : "—");
          })));
      }
    }
    let drag: string | null = null;
    const ths = cols.map((c) => el("th", { class: "n", scope: "col", title: unitLine(c), draggable: "true", "data-col": c.id,
      ondragstart: (e: DragEvent) => { drag = c.id; e.dataTransfer?.setData("text/plain", c.label); },
      ondragover: (e: DragEvent) => { if (drag) e.preventDefault(); },
      ondrop: (e: DragEvent) => {
        e.preventDefault();
        if (!drag || drag === c.id) return;
        const ids = cols.map((x) => x.id).filter((x) => x !== drag);
        ids.splice(ids.indexOf(c.id) + (cols.findIndex((x) => x.id === drag) < cols.findIndex((x) => x.id === c.id) ? 1 : 0), 0, drag);
        drag = null;
        keep({ order: { ...p.order, [d!.family]: ids } });
        paint();
      } }, c.label));
    const errs = Object.entries(d.errors);
    fill(content,
      el("div", { class: "cfvl-grid" }, el("table", { class: "grid cfvl-tbl" }, el("thead", {}, el("tr", {}, el("th", {}), el("th", { scope: "col" }, t("Prazo", "Tenor")), ...ths)), el("tbody", {}, ...rows))),
      errs.length ? el("div", { class: "cfvl-err", role: "alert" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · "), " ", el("button", { type: "button", class: "btn sm", onclick: () => void refresh(false) }, t("Tentar de novo", "Retry"))) : null,
      p.insights ? insightsBox(d) : null,
      el("div", { class: "cfvl-foot" }, t(d.method.pt, d.method.en), d.fx !== "DEFAULT" || d.fx_rates.EURUSD ? ` FX (Yahoo ${d.fx_rates.date ? date(d.fx_rates.date) : "—"}): EURUSD ${num(d.fx_rates.EURUSD, 4)} · USDBRL ${num(d.fx_rates.USDBRL, 4)}.` : "",
        ` ${t("Unidades", "Units")}: ${cols.map((c) => `${c.label} ${unitText(c.unit)}`).join("; ")}.`));
    v.setExport(exported);
    v.subtitle(`${t(d.pt, d.en)} · ${day ? date(d.asOf) : t("com atraso", "delayed")}`);
    v.status({ source: d.source, event: d.asOf, ingested: d.ingested_at, base: t("implícito nos futuros, sem modelo", "futures-implied, no model"),
      ...(d.fixture ? { badge: "fixture" as const } : sourceBadge(d.source, d.ingested_at, day ? 60 * 24 : 15, d.stale)) });
  }
  function insightsBox(m: Matrix) {
    const part = (title: string, line: string, list: Move[]) => el("div", { class: "cfvl-ins" },
      el("div", { class: "cfvl-ins-h" }, el("b", {}, title), el("span", {}, line)),
      list.length ? el("table", { class: "grid cfvl-tbl" }, el("thead", {}, el("tr", {}, ...[t("Coluna", "Column"), t("Prazo", "Tenor"), "Ticker", t("Variação %", "Percent Change"), t("Valor anterior", "Previous Value"), t("Valor atual", "Current Value")]
        .map((h, i) => el("th", { class: i > 2 ? "n" : "", scope: "col", title: i === 2 ? t("Contrato com mais peso (1ª perna)", "Contract with the largest weight (1st leg)") : undefined }, h)))),
      el("tbody", {}, ...list.map((x) => {
        const dec = m.cols.find((c) => c.id === x.col)?.dec ?? 2;
        return el("tr", { class: x.sec ? "cfvl-go" : "", "data-sec": x.sec ?? undefined, title: x.sec ? `${x.sec} GP` : undefined, onclick: () => { if (x.sec) v.run(`${x.sec} GP`); } },
          el("td", {}, x.label), el("td", {}, t(x.pt, x.en)), el("td", {}, x.ticker), el("td", { class: "n" }, num(x.pct * 100, 2)), el("td", { class: "n" }, `${num(x.prev, dec)} ${unitText(x.unit)}`), el("td", { class: "n" }, `${num(x.cur, dec)} ${unitText(x.unit)}`));
      }))) : el("div", { class: "empty" }, t("Sem variação com ajuste anterior", "No move with a previous settlement")));
    return el("section", { class: "cfvl-insights" }, el("div", { class: "cfvl-ins-t" }, t("Insights de preço", "Pricing Insights")),
      part(t("Maiores altas hoje", "Price Up Most Today"), t("As maiores altas em % desde o ajuste anterior:", "The largest % increase in prices so far today are:"), m.insights.up),
      part(t("Maiores quedas hoje", "Price Down Most Today"), t("As maiores quedas em % desde o ajuste anterior:", "The largest % decrease in prices so far today are:"), m.insights.down));
  }
  function exported() {
    const cols = columns();
    return { name: `cfvl_${d?.family ?? asked}_${tenor}_${d?.asOf ?? ""}`, header: ["section", "tenor", ...cols.flatMap((c) => [`${c.label} (${c.unit})`, `${c.label} prev`])],
      rows: (d?.rows ?? []).map((r) => [SECTIONS[r.sec][1], r.en, ...cols.flatMap((c) => [r.cells[c.id]?.v ?? null, r.cells[c.id]?.p ?? null])]) };
  }
  async function refresh(first: boolean) {
    let next: Matrix;
    try {
      next = await api<Matrix>(`/api/comm/fairvalues?${qs({ family: asked, tenor, fx: fx === "DEFAULT" ? undefined : fx, date: day || undefined, months: p.months, quarters: p.quarters, years: p.years })}`,
        { signal: v.signal, timeoutMs: 90_000 });
    } catch (e) {
      if (first && !v.signal.aborted) { showError(v, e); v.status({ source: "Yahoo · ICE", badge: "error" }); }
      return;
    }
    if (v.signal.aborted) return;
    const now = new Map(next.rows.flatMap((r) => Object.entries(r.cells).map(([k, x]): [string, number] => [`${r.en}|${k}`, x.v])));
    changed = new Set(before.size ? [...now].filter(([k, x]) => before.has(k) && before.get(k) !== x).map(([k]) => k) : []);
    before = now;
    d = next;
    if (first) {
      paintHead();
      const cmd = command();
      keep({ recent: [cmd, ...p.recent.filter((x) => x !== cmd)].slice(0, 10) });
    }
    if (!next.cols.some((c) => !next.empty.includes(c.id))) {
      return emptyState(v, `${t(next.pt, next.en)}: nenhum prazo com contratos listados. ${Object.values(next.errors).join(" · ")}`, `${t(next.pt, next.en)}: no tenor with listed contracts. ${Object.values(next.errors).join(" · ")}`, ["CFVL OIL", "SOURCES"]);
    }
    if (!content.isConnected) v.body.replaceChildren(content);
    paint();
  }
  await refresh(true);
  if (day) return;
  const timer = setInterval(() => { if (!document.hidden && !v.tool.querySelector(":focus")) void refresh(false); }, 60_000);
  v.onDispose(() => clearInterval(timer));
}
