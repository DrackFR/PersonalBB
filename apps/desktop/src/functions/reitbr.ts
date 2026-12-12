// REITBR · REITUS — the listed real estate sector: class medians, the sortable universe with an expression filter, the
// FII yield against the NTN-B real yield, Brazil against the US and the monthly history (the last two: FIIs only).
//   REITBR [CLASSES|UNIVERSO|SPREAD|BRUS|HIST] [class] [expression]      REITUS [CLASSES|UNIVERSO|BRUS] [class]
// Worker fiireit.py (/api/fiireit/sectors|universe|spread) and reitus.py (/api/reitus/sectors|universe|compare). The
// US SEC figures fill a few companies per request, so those screens ask again while `pending` falls.
import "./reit.css";
import { api, qs } from "../api";
import { register } from "../command";
import { bilingual, date, num, pct, t } from "../format";
import type { ExportData, View } from "../types";
import { el, fill, showError, table, type Col } from "../ui";
import { kpiTile, segOf } from "./ownkit";
import { C1, C2, divergingBars, lines } from "./reit-charts";
import { CLASS_CODES, finite, formatGap, formatMetric, gapBars, GAP_KEYS, hasLine, historyGroups, MEDIAN_KEYS, medians, metricLabel,
  monthLabel, parseWhere, pendingText, shouldContinue, spreadSeries, TABS, toTails, US_TABS, type Market, type Row, type Where } from "./reit-core";

const COMPUTED: Record<Market, Set<string>> = { br: new Set(["mcap", "p_ffo", "ffo_yield", "cap_rate", "ltv"]), us: new Set(["p_ffo", "ffo_yield", "cap_rate", "ltv"]) };

const sect = (title: string) => el("div", { class: "sect" }, title);
const note = (text: string, cls = "") => el("div", { class: `note ${cls}`.trim() }, text);
const foot = (text: string) => el("div", { class: "reit-foot" }, text);
const skeleton = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));
const scroll = (node: Node) => el("div", { class: "reit-scroll" }, node);
const clsName = (r: { cls: string; pt?: string; en?: string }) => (r.cls === "ALL" ? t("Todos", "All") : `${t(r.pt ?? r.cls, r.en ?? r.cls)} · ${r.cls}`);

const metricCol = (key: string, market: Market, extra: Partial<Col<any>> = {}): Col<any> => ({
  key, label: metricLabel(key, market), num: true, fmt: (x) => formatMetric(key, x, market), cls: () => (COMPUTED[market].has(key) ? "reit-calc" : ""), ...extra,
});

/** A `.field` select; `items` are [value, label]. */
function select(items: [string, string][], value: string, label: string, run: (x: string) => void): HTMLSelectElement {
  const s = el("select", { class: "field sm", "aria-label": label, title: label }, ...items.map(([k, x]) => el("option", { value: k }, x))) as HTMLSelectElement;
  s.value = value;
  s.addEventListener("change", () => run(s.value));
  return s;
}

const historyNote = (c: { covered: number; total: number; pending: number; ingested_at?: string | null } | undefined) =>
  c ? t(`Histórico de ${c.covered} de ${c.total} FIIs${c.pending ? `, ${c.pending} ainda sem buscar` : ""}${c.ingested_at ? ` · ${date(c.ingested_at)}` : ""}.`,
        `History of ${c.covered} of ${c.total} FIIs${c.pending ? `, ${c.pending} not fetched yet` : ""}${c.ingested_at ? ` · ${date(c.ingested_at)}` : ""}.`) : "";

async function render(v: View, market: Market): Promise<void> {
  const name = market === "br" ? "REITBR" : "REITUS";
  const where = parseWhere(v.ctx.tails, market);
  const sig = v.signal;
  v.subtitle(market === "br" ? t("Setor imobiliário listado · FIIs do Brasil", "Listed real estate · Brazilian FIIs")
    : t("Setor imobiliário listado · REITs dos EUA", "Listed real estate · US REITs"));

  const go = (patch: Partial<Where>) => v.retail(toTails({ ...where, ...patch }));
  const tabs = TABS.filter(([k]) => market === "br" || US_TABS.includes(k));
  const other = (m: Market) => { if (m !== market) v.run(`${m === "br" ? "REITBR" : "REITUS"} ${toTails({ tab: where.tab, cls: where.cls }).join(" ")}`); };
  v.tool.replaceChildren(
    segOf(tabs.map(([k, pt, en]) => ({ label: t(pt, en), on: k === where.tab, run: () => go({ tab: k, cls: k === "UNIVERSO" ? where.cls : [], expr: k === "UNIVERSO" ? where.expr : "" }) }))),
    segOf([{ label: t("Brasil", "Brazil"), on: market === "br", run: () => other("br") }, { label: t("EUA", "US"), on: market === "us", run: () => other("us") }]),
    el("span", { class: "tb-spacer" }),
    el("button", { type: "button", class: "btn", onclick: () => void load(true) }, t("Atualizar", "Refresh")));

  const out = el("div", { class: "reit" });
  v.body.replaceChildren(out);
  const progress = el("div", { class: "note info", role: "status" });
  progress.hidden = true;
  const say = (text: string) => { progress.textContent = text; progress.hidden = !text; };
  let seq = 0;

  const get = <T = any>(path: string) => api<T>(path, { signal: sig, timeoutMs: 300_000 });

  const status = (d: any) => v.status({
    source: d.source, ingested: d.sources?.list?.ingested_at ?? d.fetched_at ?? null,
    base: t("itálico = calculado", "italic = computed"),
    badge: d.fixture ? "fixture" : d.stale ? "stale" : "fresh", badgeText: d.fixture ? "FIXTURE" : d.stale ? t("desatualizado", "stale") : t("atual", "fresh"),
  });
  const errors = (d: any) => [...(d.errors ?? []), ...(d.history_errors ?? [])].slice(0, 4).map((e: string) => note(bilingual(e), "warn"));

  /** Fill the missing SEC records, asking again while the pending count falls; `round` sees every answer. */
  const fillUs = async (my: number, cls: string, round: (u: any) => void | Promise<void>): Promise<void> => {
    const ask = (budget: number) => get(`/api/reitus/universe?${qs({ cls, budget })}`);
    let u = await ask(0);
    let previous: number | null = null;
    for (let n = 0; ; n++) {
      if (my !== seq || sig.aborted) return;
      const more = shouldContinue(u.pending, previous, n);
      say(u.pending ? pendingText(u.computed, u.pending, u.failed) : "");
      await round(u);
      if (!more) return;
      previous = u.pending;
      u = await ask(8);
    }
  };

  // ------------------------------------------------------------------ CLASSES

  const classes = async (my: number) => {
    const paint = (d: any) => {
      const all = (d.sectors as any[]).map((s) => ({ cls: s.cls, pt: s.pt, en: s.en, count: s.count, mcap: s.mcap, mcap_n: s.mcap_n, n: s.n, ...s.median }));
      const rows = all.filter((r) => r.cls !== "ALL");
      const cols: Col<any>[] = [
        { key: "cls", label: t("Classe", "Class"), fmt: (_x, r) => clsName(r) },
        { key: "count", label: t("Nº", "No."), num: true, fmt: (x) => num(x, 0) },
        metricCol("mcap", market),
        ...["p_nav", "dy_12m", "p_ffo", "cap_rate", "vacancy_phys", "ltv"].filter((k) => market === "br" || k !== "vacancy_phys")
          .map((k) => metricCol(k, market, { title: (r) => t(`mediana de ${r.n?.[k] ?? 0} de ${r.count}`, `median of ${r.n?.[k] ?? 0} of ${r.count}`) })),
      ];
      fill(out, progress, ...errors(d),
        rows.length ? scroll(table(rows, cols, { sortable: true, kit: false, onRow: (r) => go({ tab: "UNIVERSO", cls: [r.cls], expr: "" }),
          footer: [{ rows: all.filter((r) => r.cls === "ALL"), rowClass: () => "reit-agg" }] }))
          : note(t("Nenhuma classe com dados.", "No class with data.")),
        foot(t("Valor de mercado: soma da classe. Demais colunas: mediana (passe o mouse para ver quantos entram). Clique na classe para ver os ativos.",
          "Market cap: class total. Other columns: median (hover for how many count). Click a class to see its securities.")),
        market === "us" ? foot(t("P/VPA dos REITs é sobre o patrimônio contábil a custo. FFO, cap rate e LTV vêm da XBRL da SEC.",
          "REIT P/B is on book equity at cost. FFO, cap rate and LTV come from SEC XBRL.")) : null);
      status(d);
      v.setExport((): ExportData => ({ name: `${name.toLowerCase()}_classes`,
        header: [t("Classe", "Class"), t("Nome", "Name"), t("Nº", "No."), metricLabel("mcap", market), ...MEDIAN_KEYS.map((k) => metricLabel(k, market))],
        rows: all.map((r) => [r.cls, t(r.pt, r.en), r.count, r.mcap, ...MEDIAN_KEYS.map((k) => r[k] ?? null)]) }));
    };
    if (market === "br") return paint(await get("/api/fiireit/sectors"));
    let d = await get("/api/reitus/sectors");
    if (my !== seq) return;
    paint(d);
    if (!d.pending) return;
    await fillUs(my, "", async () => {
      d = await get("/api/reitus/sectors");
      if (my === seq) paint(d);
    });
  };

  // ------------------------------------------------------------------ UNIVERSE

  const universe = async (my: number, force: boolean) => {
    const cls = where.cls.join(",");
    let policy = "exclude";
    const input = el("input", { class: "field sm", value: where.expr, size: "34", spellcheck: "false", "aria-label": t("Filtro", "Filter"),
      placeholder: "p_nav < 0.9 and dy_12m > 10%" }) as HTMLInputElement;
    const apply = () => go({ expr: input.value.trim().toLowerCase() });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(); });
    const results = el("div", {}, skeleton());
    const controls = el("div", { class: "reit-chips" },
      select([["", t("Todas as classes", "All classes")], ...CLASS_CODES.map((c) => [c, c] as [string, string])], where.cls[0] ?? "", t("Classe", "Class"),
        (c) => go({ cls: c ? [c] : [] })),
      market === "br" ? input : null,
      market === "br" ? select([["exclude", t("sem dado: excluir", "missing: exclude")], ["fail", t("sem dado: reprovar", "missing: fail")]], policy,
        t("Ativos sem o dado do filtro", "Securities without the filtered figure"), (p) => { policy = p; void ask(false); }) : null,
      market === "br" ? el("button", { type: "button", class: "btn sm primary", onclick: apply }, t("Filtrar", "Filter")) : null);
    fill(out, controls, progress, results);

    const paint = (d: any) => {
      const rows = d.rows as Row[];
      const keys = ["price", "mcap", "p_nav", "dy_12m", "p_ffo", "ffo_yield", "cap_rate", "ltv", ...(market === "br" ? ["vacancy_phys", "n_assets", "investors"] : [])];
      const med = where.cls.length === 1 && rows.length > 1 ? medians(rows) : null;
      fill(results, ...errors(d),
        med ? el("div", { class: "kpis" }, kpiTile(t("Ativos", "Securities"), String(rows.length)), ...MEDIAN_KEYS.filter((k) => market === "br" || k !== "vacancy_phys")
          .map((k) => kpiTile(metricLabel(k, market), formatMetric(k, med[k], market), t("mediana", "median"), { calc: med[k] != null && COMPUTED[market].has(k), missing: med[k] == null }))) : null,
        d.coverage?.length ? el("div", { class: "reit-chips" }, ...d.coverage.map((c: any) => el("span", { class: "covchip", title: t("ativos com o dado do critério", "securities with the figure of the criterion") },
          `${c.criterion}: ${c.available}/${c.total}`)), d.excluded_missing ? el("span", { class: "reit-m" }, t(`${d.excluded_missing} fora por falta de dado`, `${d.excluded_missing} left out for missing data`)) : null) : null,
        rows.length ? scroll(table(rows, [
          { key: "symbol", label: "Ticker" }, { key: "name", label: t("Nome", "Name") }, { key: "cls", label: t("Classe", "Class") },
          ...keys.map((k) => metricCol(k, market)),
        ], { sortable: true, onRow: (r) => v.run(`${r.symbol} REITP`), sec: (r) => (market === "us" ? `${r.symbol}.US` : r.symbol) }))
          : note(t("Nenhum ativo atende ao filtro.", "No security matches the filter.")),
        foot(market === "br"
          ? t(`${d.matches ?? rows.length} de ${d.total ?? rows.length} FIIs. Métricas do filtro: price mcap p_nav dy_12m p_ffo ffo_yield payout cap_rate ltv vacancy_phys delinquency n_assets investors.`,
              `${d.matches ?? rows.length} of ${d.total ?? rows.length} FIIs. Filter metrics: price mcap p_nav dy_12m p_ffo ffo_yield payout cap_rate ltv vacancy_phys delinquency n_assets investors.`)
          : t(`${rows.length} REITs. P/VPA sobre o patrimônio contábil a custo; FFO, cap rate e LTV calculados da XBRL da SEC.`,
              `${rows.length} REITs. P/B on book equity at cost; FFO, cap rate and LTV computed from SEC XBRL.`)));
      status(d);
      v.setExport((): ExportData => ({ name: `${name.toLowerCase()}_universe`,
        header: ["Ticker", t("Nome", "Name"), t("Classe", "Class"), ...keys.map((k) => metricLabel(k, market))],
        rows: rows.map((r) => [r.symbol, r.name, r.cls, ...keys.map((k) => r[k] ?? null)]) }));
    };

    const ask = async (refresh: boolean) => {
      try {
        if (market === "br") {
          const d = await get(`/api/fiireit/universe?${qs({ cls, expr: where.expr, policy, limit: 2000, refresh: refresh ? 1 : "" })}`);
          if (my === seq) paint(d);
        } else {
          await fillUs(my, where.cls[0] ?? "", paint);   // /api/reitus/universe takes one class
        }
      } catch (e) {
        if ((e as any)?.name === "AbortError" || my !== seq) return;
        // a bad expression comes back as a 400: keep the box so it can be fixed
        fill(results, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Não deu para consultar", "Could not query")), bilingual(e instanceof Error ? e.message : String(e))));
      }
    };
    await ask(force);
  };

  // ------------------------------------------------------------------ SPREAD (FII yield − NTN-B real yield)

  const groupSelect = (history: Record<string, any[]>, names: Map<string, string>, group: string, run: (g: string) => void) =>
    select(historyGroups(history, CLASS_CODES).map((g) => [g, names.get(g) ?? (g === "ALL" ? t("Todos", "All") : g)] as [string, string]), group, t("Classe", "Class"), run);

  const fillButton = (my: number, coverage: any, fixture: boolean, path: string, paint: (d: any) => void) => {
    const btn = el("button", { type: "button", class: "btn sm", disabled: fixture || !coverage?.pending,
      title: fixture ? t("modo fixtures", "fixtures mode") : t("Cada clique busca até 6 lotes de 20 FIIs na brapi (conta na sua cota).", "Each click fetches up to 6 batches of 20 FIIs from brapi (counts against your quota)."),
      onclick: async () => {
        btn.disabled = true;
        btn.textContent = t("Buscando…", "Fetching…");
        try {
          const d = await get(`${path}?fill=1`);
          if (my === seq) paint(d);
        } catch (e) {
          if ((e as any)?.name === "AbortError") return;
          btn.textContent = t("Falhou — tentar de novo", "Failed — try again");
          btn.title = bilingual(e instanceof Error ? e.message : String(e));
          btn.disabled = false;
        }
      } }, t("Buscar mais histórico", "Fetch more history")) as HTMLButtonElement;
    return btn;
  };

  const spread = async (my: number) => {
    let group = "ALL";
    const paint = (d: any) => {
      const b = d.benchmark;
      const hist = d.history ?? {};
      const groups = historyGroups(hist, CLASS_CODES);
      if (!groups.includes(group)) group = groups[0] ?? "ALL";
      const names = new Map<string, string>();
      const s = spreadSeries(hist[group]);
      const [dy, ntnb, sp] = s.lines;
      const rate = (x: number) => pct(x, 1);
      const current = (d.current ?? []) as any[];
      fill(out, ...errors(d),
        b ? el("div", { class: "kpis" },
          kpiTile(t("NTN-B real (referência)", "NTN-B real yield (benchmark)"), pct(b.rate, 2), `${b.name} · ${date(b.maturity)} · ${date(b.date)}`, { title: d.benchmark_rule }),
          kpiTile(t("DY 12m mediano", "Median 12m yield"), current[0] ? pct(current[0].dy_12m, 2) : "—", t(`${current[0]?.n ?? 0} FIIs`, `${current[0]?.n ?? 0} FIIs`)),
          kpiTile(t("Spread", "Spread"), current[0]?.spread != null ? `${num(current[0].spread * 100, 2)} pp` : "—", t("DY − NTN-B real", "yield − NTN-B real"), { calc: true, missing: current[0]?.spread == null }))
          : note(t("Sem cotação da NTN-B (Tesouro Direto): não há spread.", "No NTN-B quote (Tesouro Direto): no spread."), "warn"),
        current.length ? sect(t("Hoje, por classe", "Today, by class")) : null,
        current.length ? scroll(table(current, [
          { key: "cls", label: t("Classe", "Class"), fmt: (x) => (x === "ALL" ? t("Todos", "All") : x) },
          { key: "n", label: t("Nº", "No."), num: true, fmt: (x) => num(x, 0) },
          { key: "dy_12m", label: t("DY 12m (mediana)", "12m yield (median)"), num: true, fmt: (x) => pct(x, 2) },
          { key: "spread", label: t("Spread sobre a NTN-B", "Spread over NTN-B"), num: true, cls: () => "reit-calc", fmt: (x) => (x == null ? null : `${num(x * 100, 2)} pp`) },
        ], { sortable: true, kit: false })) : null,
        sect(t("Por mês", "By month")),
        el("div", { class: "reit-chips" }, groups.length ? groupSelect(hist, names, group, (g) => { group = g; paint(d); }) : null,
          fillButton(my, d.history_coverage, !!d.fixture, "/api/fiireit/spread", paint), el("span", { class: "reit-m" }, historyNote(d.history_coverage))),
        hasLine([dy, ntnb]) ? lines(t("DY 12m mediano e NTN-B real", "Median 12m yield and NTN-B real yield"), s.dates.map(monthLabel),
          [{ ...dy, color: C1 }, { ...ntnb, color: C2 }], rate) : note(t("Sem histórico mensal ainda: use “Buscar mais histórico”.", "No monthly history yet: use “Fetch more history”.")),
        finite(sp.values).length > 1 ? lines(t("Spread (DY − NTN-B)", "Spread (yield − NTN-B)"), s.dates.map(monthLabel),
          [{ ...sp, color: C1 }], rate, { height: 110, ref: 0 }) : null,
        foot(t("Spread bruto de imposto: o rendimento de FII é isento para pessoa física, o da NTN-B não. E não é a mesma base: o DY é o que foi pago em 12 meses sobre a cota (nominal); a taxa da NTN-B é real, acima do IPCA.",
          "Gross-of-tax spread: FII distributions are tax-exempt for individuals, the NTN-B is not. The bases also differ: the yield is what was paid in 12 months over the price (nominal); the NTN-B rate is real, above inflation.")),
        d.benchmark_source ? foot(`${t("Referência", "Benchmark")}: ${typeof d.benchmark_source === "string" ? d.benchmark_source : d.benchmark_source.source ?? "Tesouro Direto"}`) : null);
      status(d);
      v.setExport((): ExportData => ({ name: `reitbr_spread_${group}`, header: [t("Data", "Date"), t("DY 12m", "12m yield"), "NTN-B", "Spread", t("Nº de FIIs", "No. of FIIs")],
        rows: [...(hist[group] ?? [])].map((p: any) => [p.date, p.dy_12m, p.ntnb, p.spread, p.n]) }));
    };
    const d = await get("/api/fiireit/spread");
    if (my === seq) paint(d);
  };

  // ------------------------------------------------------------------ BRAZIL × US

  const compare = async (my: number) => {
    let key = "p_nav";
    const paint = (d: any) => {
      const rows = d.rows as any[];
      const bars = gapBars(rows, key);
      const names = new Map(rows.map((r) => [r.cls, clsName(r)]));
      const flat = rows.map((r, i) => ({ cls: r.cls, n_br: r.br?.n ?? null, n_us: r.us?.n ?? null, br: bars[i].br, us: bars[i].us, gap: bars[i].gap }));
      const label = key === "p_nav" ? t("P/VP (BR) · P/VPA custo (EUA)", "P/NAV (BR) · P/B at cost (US)") : metricLabel(key);
      fill(out, progress, ...errors(d),
        d.br_note ? note(bilingual(String(d.br_note)), "warn") : null,
        el("div", { class: "reit-chips" }, ...GAP_KEYS.map((k) => el("button", { type: "button", class: `chip${k === key ? " on" : ""}`, "aria-pressed": String(k === key),
          onclick: () => { key = k; paint(d); } }, metricLabel(k))), el("span", { class: "tb-spacer" }),
          d.us_pending ? el("button", { type: "button", class: "btn sm", onclick: () => void fillCompare() }, t(`Calcular ${d.us_pending} REIT(s) pendente(s) na SEC`, `Compute ${d.us_pending} pending REIT(s) from SEC`)) : null),
        flat.length ? scroll(table(flat, [
          { key: "cls", label: t("Classe", "Class"), fmt: (x) => names.get(x) ?? x },
          { key: "n_br", label: "n BR", num: true, fmt: (x) => num(x, 0) }, { key: "n_us", label: t("n EUA", "n US"), num: true, fmt: (x) => num(x, 0) },
          { key: "br", label: t("Brasil", "Brazil"), num: true, fmt: (x) => formatMetric(key, x) },
          { key: "us", label: t("EUA", "US"), num: true, fmt: (x) => formatMetric(key, x, "us") },
          { key: "gap", label: t("BR − EUA", "BR − US"), num: true, cls: () => "reit-calc", fmt: (x) => formatGap(key, x) },
        ], { sortable: true, kit: false })) : note(t("Sem classes para comparar.", "No class to compare.")),
        divergingBars(`${t("Diferença BR − EUA", "BR − US gap")}: ${label}`,
          bars.filter((b) => b.gap != null).map((b) => ({ label: b.label, value: b.gap, tip: `${names.get(b.cls)}\n${t("Brasil", "Brazil")}: ${formatMetric(key, b.br) ?? "—"}\n${t("EUA", "US")}: ${formatMetric(key, b.us, "us") ?? "—"}\n${t("diferença", "gap")}: ${formatGap(key, b.gap)}` })),
          (x) => formatGap(key, x) ?? ""),
        ...((d.note ? [foot(Array.isArray(d.note) ? t(d.note[0], d.note[1]) : bilingual(d.note))] : [])));
      status(d);
      v.setExport((): ExportData => ({ name: `reit_br_us_${key}`, header: [t("Classe", "Class"), "n BR", t("n EUA", "n US"), t("Brasil", "Brazil"), t("EUA", "US"), t("BR − EUA", "BR − US")],
        rows: flat.map((r) => [r.cls, r.n_br, r.n_us, r.br, r.us, r.gap]) }));
    };
    let d = await get("/api/reitus/compare");
    if (my !== seq) return;
    paint(d);
    const fillCompare = async () => {
      try {
        await fillUs(my, "", async () => {
          d = await get("/api/reitus/compare");
          if (my === seq) paint(d);
        });
      } catch (e) {
        if ((e as any)?.name !== "AbortError") say(bilingual(e instanceof Error ? e.message : String(e)));
      }
    };
  };

  // ------------------------------------------------------------------ HISTORY

  const history = async (my: number) => {
    let group = "ALL";
    const paint = (d: any) => {
      const hist = d.history ?? {};
      const groups = historyGroups(hist, CLASS_CODES);
      if (!groups.includes(group)) group = groups[0] ?? "ALL";
      const names = new Map<string, string>((d.sectors ?? []).map((s: any) => [s.cls, clsName(s)]));
      const pts = [...(hist[group] ?? [])].sort((a: any, b: any) => String(a.date).localeCompare(String(b.date)));
      const labels = pts.map((p: any) => monthLabel(p.date));
      const chart = (title: string, key: string, fmt: (x: number) => string, ref?: number) =>
        lines(title, labels, [{ name: title, values: pts.map((p: any) => p[key] ?? null), color: C1 }], fmt, { ref });
      fill(out, ...errors(d),
        el("div", { class: "reit-chips" }, groups.length ? groupSelect(hist, names, group, (g) => { group = g; paint(d); }) : null,
          fillButton(my, d.history_coverage, !!d.fixture, "/api/fiireit/sectors", paint), el("span", { class: "reit-m" }, historyNote(d.history_coverage))),
        groups.length ? chart(t("P/VP mediano", "Median P/NAV"), "p_nav", (x) => `${num(x, 2)}x`, 1)
          : note(t("Sem histórico mensal ainda: use “Buscar mais histórico”.", "No monthly history yet: use “Fetch more history”.")),
        groups.length ? chart(t("DY 12m mediano", "Median 12m yield"), "dy_12m", (x) => pct(x, 1)) : null,
        foot(t("Mediana mensal dos FIIs da classe hoje (a classificação é a atual, também para o passado).",
          "Monthly median of the FIIs in the class today (the present classification applies to the past too).")));
      status(d);
      v.setExport((): ExportData => ({ name: `reitbr_hist_${group}`, header: [t("Data", "Date"), t("P/VP mediano", "Median P/NAV"), t("DY 12m mediano", "Median 12m yield"), t("Nº de FIIs", "No. of FIIs")],
        rows: pts.map((p: any) => [p.date, p.p_nav, p.dy_12m, p.n]) }));
    };
    const d = await get("/api/fiireit/sectors");
    if (my === seq) paint(d);
  };

  // ------------------------------------------------------------------

  const load = async (force = false): Promise<void> => {
    const my = ++seq;
    say("");
    fill(out, el("div", { class: "note info" }, market === "br"
      ? t("Montando o universo de FIIs (brapi + CVM)… a 1ª vez pode levar alguns minutos.", "Building the FII universe (brapi + CVM)… the first time can take a few minutes.")
      : t("Consultando os REITs (TradingView + SEC)…", "Querying the REITs (TradingView + SEC)…")), skeleton());
    try {
      // "Refresh" re-reads the sources once; every tab then reads the refreshed copy
      if (force && market === "br") await get("/api/fiireit/universe?limit=1&refresh=1");
      if (force && market === "us") await get("/api/reitus/universe?budget=0&refresh=1");
      if (my !== seq) return;
      if (where.tab === "CLASSES") await classes(my);
      else if (where.tab === "UNIVERSO") await universe(my, false);
      else if (where.tab === "SPREAD") await spread(my);
      else if (where.tab === "BRUS") await compare(my);
      else await history(my);
    } catch (e) {
      if (my === seq) showError(v, e);
    }
  };

  await load();
}

register({
  name: "REITBR",
  aliases: ["FIIREIT"],
  title: ["Setor imobiliário: FIIs do Brasil", "Real estate sector: Brazilian FIIs"],
  usage: "REITBR [CLASSES|UNIVERSO|SPREAD|BRUS|HIST] [CLASSE] [filtro]",
  tails: [...TABS.map(([k]) => k), ...CLASS_CODES],
  examples: ["REITBR", "REITBR UNIVERSO RET p_nav < 0.9", "REITBR SPREAD", "REITBR BRUS"],
  help: [
    "Os FIIs como setor imobiliário listado: por classe (logística, lajes, shoppings, residencial, saúde, papel, FOF…) a quantidade, o valor de mercado e as medianas de P/VP, DY 12m, P/FFO, cap rate, vacância e LTV; o universo completo em tabela ordenável, com filtro por expressão como o FIIS; o spread do DY mediano sobre a NTN-B real, mês a mês; Brasil contra os REITs dos EUA por classe; e o histórico mensal de P/VP e DY. Itálico é calculado; o que a fonte não publica fica em branco. O spread é bruto de imposto. Fontes: brapi Pro, informes da CVM, Tesouro Direto e, para os EUA, TradingView e SEC. Não é recomendação.",
    "FIIs as a listed real estate sector: per class (industrial, offices, malls, residential, health care, mortgage, funds of funds…) the count, market cap and medians of P/NAV, 12m yield, P/FFO, cap rate, vacancy and LTV; the whole universe in a sortable table with an expression filter like FIIS; the median yield spread over the NTN-B real yield by month; Brazil against US REITs by class; and the monthly history of P/NAV and yield. Italic is computed; what the source does not publish is blank. The spread is gross of tax. Sources: brapi Pro, CVM reports, Tesouro Direto and, for the US, TradingView and SEC. Not a recommendation.",
  ],
  render: (v: View) => render(v, "br"),
});

register({
  name: "REITUS",
  title: ["Setor imobiliário: REITs dos EUA", "Real estate sector: US REITs"],
  usage: "REITUS [CLASSES|UNIVERSO|BRUS] [CLASSE]",
  tails: ["CLASSES", "UNIVERSO", "BRUS", ...CLASS_CODES],
  examples: ["REITUS", "REITUS UNIVERSO RET", "REITUS UNIVERSO HLT", "REITUS BRUS"],
  help: [
    "Os REITs listados nos EUA com as mesmas métricas dos FIIs: por classe a quantidade, o valor de mercado e as medianas de P/VPA, dividend yield, P/FFO, cap rate e LTV; o universo em tabela ordenável; e a comparação com os FIIs do Brasil. FFO, NOI, cap rate e LTV são calculados da XBRL da SEC, algumas empresas por consulta: a tela repete a consulta enquanto o número de pendentes cai. O P/VPA é sobre o patrimônio contábil a custo. Precisa do contato da SEC configurado. Não é recomendação.",
    "US listed REITs on the same metrics as the FIIs: per class the count, market cap and medians of P/B, dividend yield, P/FFO, cap rate and LTV; the universe in a sortable table; and the comparison with Brazilian FIIs. FFO, NOI, cap rate and LTV are computed from SEC XBRL, a few companies per request: the screen asks again while the pending count falls. P/B is on book equity at cost. Needs the SEC contact set. Not a recommendation.",
  ],
  render: (v: View) => render(v, "us"),
});
