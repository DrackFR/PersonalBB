// PLUTO — quantamental stock ranking, an AI of the KRNS family in a panel (tab) of its own (addon.css look). Worker
// qrank.py (/api/qrank): one sector-relative composite over a preset B3 index — quality, value, momentum, estimate
// revisions and low risk — with every raw metric, its z-score, date and source. Deterministic; the ✦ note
// (/api/qrank/ai) only explains a row on request. Layout after reference 12 (equity screener): filter rail on the left,
// results table on the right.
import "./addon.css";
import "./pluto.css";
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import { settings } from "../state";
import type { ExportData, View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

const PRESETS = ["IBOV", "IBXL", "IBXX", "IDIV", "SMLL"];
const PILLARS: [string, string, [string, string]][] = [
  ["quality", "q", ["Qualidade", "Quality"]], ["value", "v", ["Valor", "Value"]], ["momentum", "m", ["Momento", "Momentum"]],
  ["revisions", "r", ["Revisões", "Revisions"]], ["lowrisk", "l", ["Baixo risco", "Low risk"]],
];
const SHORT: Record<string, [string, string]> = { quality: ["QUAL", "QUAL"], value: ["VAL", "VAL"], momentum: ["MOM", "MOM"], revisions: ["REV", "REV"], lowrisk: ["RISCO", "RISK"] };
// How each raw metric is printed: share (%), multiple, plain number.
const FMT: Record<string, "pct" | "x" | "n"> = {
  piotroski: "pct", roe: "pct", roic: "pct", gpa: "pct", accruals: "pct", ey: "pct", ebit_ev: "pct", bp: "x", dy: "pct",
  mom_12_1: "pct", mom_6_1: "pct", eps_rev_90d: "pct", eps_rev_30d: "pct", rev_breadth: "n", vol_1y: "pct", beta: "n",
};
const REASON: Record<string, [string, string]> = {
  coverage: ["cobertura insuficiente", "insufficient coverage"], class: ["outra classe da mesma empresa", "other share class of the company"],
  cap: ["acima do limite do universo", "beyond the universe cap"],
};
const fmtV = (k: string, v: number | null | undefined) => (v == null ? "—" : FMT[k] === "pct" ? pct(v, 1) : FMT[k] === "x" ? `${num(v, 2)}×` : num(v, 2));
const zTxt = (z: number | null | undefined) => (z == null ? "—" : `${z > 0 ? "+" : ""}${num(z, 2)}`);

/** A heat cell for a z-score: tinted by sign, intensity by size (|z| = 2 is full), the figure on top. */
function heat(z: number | null | undefined, extra: Record<string, any> = {}) {
  if (z == null) return el("td", { class: "n missing", ...extra }, "—");
  const a = Math.round(Math.min(1, Math.abs(z) / 2) * 60);
  return el("td", { class: `n pl-heat ${z >= 0 ? "pos" : "neg"}`, style: `--a: ${a}%`, ...extra }, zTxt(z));
}

register({
  name: "PLUTO",
  title: ["Pluto · ranking quantamental", "Pluto · quantamental ranking"],
  ownTab: true,
  tails: PRESETS,
  usage: "PLUTO [IBOV|IBXL|IBXX|IDIV|SMLL]",
  examples: ["PLUTO", "PLUTO SMLL"],
  help: [
    "Pluto (KRNS AI) — ranking quantamental: um composto relativo ao setor sobre os membros de um índice da B3 (IBOV, IBXL, IBXX, IDIV, SMLL), juntando cinco pilares — qualidade (Piotroski F, ROE, ROIC, lucro bruto/ativo, accruals), valor (E/P, EBIT/EV, B/P, dividend yield), momento (retorno total 12-1 e 6-1 meses), revisões (LPA de consenso FY1 em 30 e 90 dias, altas − baixas; Yahoo) e baixo risco (volatilidade de 1 ano, beta semanal de 2 anos ao Ibovespa). Cada métrica é winsorizada (percentis 5 e 95), vira z-score dentro do setor B3 (setor pequeno usa o universo) e o pilar é a média dos z-scores disponíveis; o composto é a média ponderada dos pilares disponíveis com os pesos renormalizados, exigindo 60% do peso. Sem imputação: dado ausente aparece como ausente. Clique numa linha para ver cada métrica com data e fonte, abrir SCORE, COMP ou FACT e pedir a nota ✦ da IA (opcional, só com os números da linha). Ranking de triagem: sem backtest; não é o modelo quantamental pré-registrado nem recomendação.",
    "Pluto (KRNS AI) — quantamental ranking: one sector-relative composite over the members of a B3 index (IBOV, IBXL, IBXX, IDIV, SMLL), combining five pillars — quality (Piotroski F, ROE, ROIC, gross profit/assets, accruals), value (E/P, EBIT/EV, B/P, dividend yield), momentum (12-1 and 6-1 month total return), revisions (FY1 consensus EPS over 30 and 90 days, ups − downs; Yahoo) and low risk (1-year volatility, 2-year weekly beta to the Ibovespa). Each metric is winsorised (5th/95th percentiles), turned into a z-score within its B3 sector (a small sector uses the universe) and a pillar is the mean of the available z-scores; the composite is the weighted mean of the available pillars with the weights renormalised, requiring 60% of the weight. No imputation: missing data shows as missing. Click a row for every metric with its date and source, to open SCORE, COMP or FACT and to ask for the ✦ AI note (optional, from that row's numbers only). A screening rank: no back-test; not the pre-registered quantamental model and not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Ranking quantamental", "Quantamental ranking"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const uni0 = PRESETS.find((p) => v.ctx.tails.includes(p)) ?? "IBOV";
    const st: { d: any; sort: string; dir: 1 | -1; sel: string | null; sector: string; ai: Record<string, any>; busy: Set<string>; usedWeights?: any } =
      { d: null, sort: "rank", dir: 1, sel: null, sector: "", ai: {}, busy: new Set() };

    const universe = el("select", { class: "field", "aria-label": t("Universo", "Universe") },
      ...PRESETS.map((p) => el("option", { value: p, selected: p === uni0 }, p))) as HTMLSelectElement;
    const wIn: Record<string, HTMLInputElement> = {};
    for (const [id, , name] of PILLARS) wIn[id] = el("input", { class: "field num", type: "number", min: "0", max: "100", step: "0.5", value: "1", "aria-label": t(...name) }) as HTMLInputElement;
    const neutral = el("input", { class: "switch", type: "checkbox", checked: true, "aria-label": t("Neutro por setor", "Sector-neutral") }) as HTMLInputElement;
    const sector = el("select", { class: "field", "aria-label": t("Setor", "Sector"), onchange: () => { st.sector = sector.value; paintTable(); } },
      el("option", { value: "" }, t("Todos os setores", "All sectors"))) as HTMLSelectElement;
    const run = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Ranquear", "▶ Rank")) as HTMLButtonElement;
    const reset = el("button", { type: "button", class: "btn sm", onclick: () => { for (const i of Object.values(wIn)) i.value = "1"; } }, t("Pesos iguais", "Equal weights"));
    const csv = el("button", { type: "button", class: "btn sm", disabled: true, onclick: () => v.exportCsv?.() }, "CSV");
    const kpis = el("div", { class: "adn-kpis" });
    const table = el("div", { class: "adn-scroll pl-table" });
    const extra = el("div", { class: "adn-col" });
    const head = el("div", { class: "adn-h" }, el("b", {}, t("Ranking", "Ranking")), el("span", { class: "adn-fill" }), el("span", { class: "pl-count" }), csv);
    let seq = 0;

    const weights = () => PILLARS.map(([id]) => {
      const x = Number(wIn[id].value);
      return Number.isFinite(x) && x >= 0 ? x : 0;
    }).join(",");

    const load = async () => {
      const my = ++seq;
      const usedW = weights();
      run.disabled = true;
      fill(kpis);
      fill(extra);
      fill(table, el("div", { class: "adn-note" }, t("Montando o universo: carteira do dia, preços, DFP da CVM e consenso (a 1ª vez leva 1–3 minutos; depois fica em cache).",
                                                    "Assembling the universe: portfolio of the day, prices, CVM DFP and consensus (the first time takes 1–3 minutes; cached afterwards).")), skeleton());
      try {
        const d = await api(`/api/qrank?${qs({ universe: universe.value, weights: usedW, sector_neutral: neutral.checked ? 1 : 0 })}`, { signal: sig, timeoutMs: 600_000 });
        if (my !== seq) return;
        st.d = d;
        st.ai = {};          // notes explain one ranking: a new one starts without them
        st.usedWeights = usedW;
        if (st.sel && !d.rows.some((r: any) => r.ticker === st.sel)) st.sel = null;
        const keep = st.sector;
        fill(sector, el("option", { value: "" }, t("Todos os setores", "All sectors")),
          ...d.sectors.map((s: any) => el("option", { value: s.id, selected: s.id === keep }, t(s.pt, s.en))));
        if (!d.sectors.some((s: any) => s.id === keep)) st.sector = "";
        paint();
        v.status({ source: `${d.index?.source ?? "B3"} · CVM DFP · brapi · Yahoo`, ingested: d.computed_at, badge: d.stale ? "stale" : "fresh",
                   badgeText: d.stale ? t("cache", "cached") : d.partial ? t("parcial", "partial") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(table, el("div", { class: "err" }, e instanceof Error ? e.message : String(e)));
      } finally {
        if (my === seq) run.disabled = false;
      }
    };

    const kpi = (label: string, val: string, sub = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", {}, val), sub ? el("small", {}, sub) : null);

    const paint = () => {
      const d = st.d;
      const c = d.counts;
      const f = d.vintage?.fundamentals ?? {};
      fill(kpis,
        kpi(t("Universo", "Universe"), String(c.universe), `${d.index?.name ?? d.universe} · ${c.members ?? "—"} ${t("membros", "members")}`),
        kpi(t("Ranqueadas", "Ranked"), String(c.ranked), `${c.dropped} ${t("fora", "dropped")}`),
        kpi(t("Cobertura mediana", "Median coverage"), pct(d.median_coverage, 0), `${t("métricas", "metrics")} ${pct(d.median_metric_share, 0)}`),
        kpi(t("Dados", "Data"), f.year ? `DFP ${f.year}` : "—", `${t("preços", "prices")} ${date(d.vintage?.prices)}${d.consensus_truncated ? t(" · consenso parcial", " · partial consensus") : ""}`));
      csv.disabled = false;
      v.setExport(exportData);
      paintTable();
      paintExtra();
    };

    const sortVal = (r: any, k: string): number | string | null => {
      if (k === "ticker" || k === "name") return r[k] ?? "";
      if (k === "sector") return t(r.sector.pt, r.sector.en);
      if (k === "rank" || k === "composite" || k === "coverage") return r[k];
      return r.pillars[k]?.score ?? null;
    };
    const rowsShown = () => {
      const rs = (st.d.rows as any[]).filter((r) => !st.sector || r.sector.id === st.sector);
      return rs.sort((a, b) => {
        const x = sortVal(a, st.sort), y = sortVal(b, st.sort);
        if (x == null && y == null) return a.rank - b.rank;
        if (x == null) return 1;
        if (y == null) return -1;
        const c = typeof x === "string" ? x.localeCompare(y as string) : (x as number) - (y as number);
        return c * st.dir || a.rank - b.rank;
      });
    };

    const th = (key: string, label: string, n = false, title?: string) => el("th", {
      class: `sortable${n ? " n" : ""}`, title, "aria-sort": st.sort === key ? (st.dir === 1 ? "ascending" : "descending") : null,
      onclick: () => {
        if (st.sort === key) st.dir = st.dir === 1 ? -1 : 1;
        else { st.sort = key; st.dir = key === "rank" || key === "ticker" || key === "name" || key === "sector" ? 1 : -1; }
        paintTable();
      },
    }, label);

    const paintTable = () => {
      const d = st.d;
      if (!d) return;
      const rs = rowsShown();
      const maxC = Math.max(...d.rows.map((r: any) => Math.abs(r.composite)), 1e-9);
      head.querySelector(".pl-count")!.textContent = `${rs.length} / ${d.rows.length}`;
      const body: HTMLElement[] = [];
      for (const r of rs) {
        const open = st.sel === r.ticker;
        body.push(el("tr", { class: open ? "sel" : "", tabindex: "0", "aria-expanded": open ? "true" : "false",
                              onclick: () => toggle(r.ticker), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(r.ticker); } } },
          el("td", { class: "n" }, String(r.rank)),
          el("td", { class: "pl-tk" }, r.ticker),
          el("td", { class: "lbl pl-name", title: r.name ?? "" }, r.name ?? ""),
          el("td", { class: "lbl" }, t(r.sector.pt, r.sector.en)),
          el("td", { class: `n bar-fill l ${r.composite >= 0 ? "up" : "down"}`, style: `--fill: ${Math.round((Math.abs(r.composite) / maxC) * 100)}%` }, zTxt(r.composite)),
          ...PILLARS.map(([id]) => heat(r.pillars[id].score, { title: `${r.pillars[id].n}/${r.pillars[id].of} ${t("métricas", "metrics")}` })),
          el("td", { class: "n" }, String(r.decile)),
          el("td", { class: `n${r.coverage < 0.999 ? " muted" : ""}`, title: `${r.metrics_n}/${r.metrics_of} ${t("métricas", "metrics")}` }, pct(r.coverage, 0))));
        if (open) body.push(el("tr", { class: "pl-detail" }, el("td", { colspan: String(6 + PILLARS.length + 1) }, detail(r))));
      }
      fill(table, el("table", { class: "grid pl-grid" },
        el("thead", {}, el("tr", {},
          th("rank", "#", true), th("ticker", t("Ativo", "Ticker")), th("name", t("Nome", "Name")), th("sector", t("Setor", "Sector")),
          th("composite", t("Composto", "Composite"), true, t("média ponderada dos pilares (z)", "weighted mean of the pillars (z)")),
          ...PILLARS.map(([id, , n]) => th(id, t(...SHORT[id]), true, t(...n))),
          el("th", { class: "n", title: t("1 = décimo superior", "1 = top tenth") }, t("Decil", "Decile")),
          th("coverage", t("Cobert.", "Cover."), true, t("parcela do peso com pilar disponível", "share of the weight with an available pillar")))),
        el("tbody", {}, ...body)));
      if (!rs.length) table.append(el("div", { class: "empty" }, t("Nenhuma ação neste filtro.", "No stock in this filter.")));
    };

    const toggle = (tk: string) => {
      st.sel = st.sel === tk ? null : tk;
      paintTable();
    };

    const detail = (r: any) => {
      const d = st.d;
      const groups = PILLARS.map(([id, , n]) => {
        const ms = d.metrics.filter((m: any) => m.pillar === id);
        const p = r.pillars[id];
        return [
          el("tr", { class: "pl-pil" }, el("td", {}, t(...n)), el("td", { class: "n" }, ""), heat(p.score),
            el("td", { class: "lbl", colspan: "2" }, `${p.n}/${p.of} ${t("métricas", "metrics")}${p.score == null && p.of ? t(" · pilar ausente", " · pillar missing") : ""}`)),
          ...ms.map((m: any) => {
            const x = r.metrics[m.key];
            const na = x.status === "na";
            return el("tr", {},
              el("td", { class: "lbl pl-ind", title: m.direction < 0 ? t("menor é melhor", "lower is better") : "" }, `${t(m.pt, m.en)}${m.direction < 0 ? " ↓" : ""}`),
              el("td", { class: `n${x.v == null ? " missing" : ""}` }, na ? t("n/a", "n/a") : fmtV(m.key, x.v)),
              heat(na ? null : x.z),
              el("td", { class: "lbl" }, x.v == null ? "" : date(x.date)),
              el("td", { class: `lbl pl-src${x.v == null ? " muted" : ""}`, title: x.src ?? x.why ?? "" }, x.v == null ? (x.why ?? t("ausente", "missing")) : (x.src ?? "")));
          }),
        ];
      }).flat();
      const note = st.ai[r.ticker];
      const busy = st.busy.has(r.ticker);
      return el("div", { class: "pl-drawer" },
        el("div", { class: "adn-row" },
          el("b", {}, `${r.ticker} · ${r.name ?? ""}`),
          el("span", { class: "m" }, `${t("posição", "rank")} ${r.rank}/${d.rows.length} · ${t("percentil", "percentile")} ${pct(r.pct, 0)} · ${t("decil", "decile")} ${r.decile}`),
          r.financial ? el("span", { class: "badge info" }, t("financeira", "financial")) : null,
          el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn sm", onclick: (e: Event) => { e.stopPropagation(); v.newTab?.({ fn: "SCORE", security: r.ticker, tails: [] }); } }, "SCORE ›"),
          el("button", { type: "button", class: "btn sm", onclick: (e: Event) => { e.stopPropagation(); v.newTab?.({ fn: "COMP", security: r.ticker, tails: [] }); } }, "COMP ›"),
          el("button", { type: "button", class: "btn sm", onclick: (e: Event) => { e.stopPropagation(); v.newTab?.({ fn: "FACT", tails: [] }); } }, "FACT ›"),
          el("button", { type: "button", class: "btn sm pl-ai", disabled: busy, onclick: (e: Event) => { e.stopPropagation(); readAi(r.ticker); } },
            busy ? t("✦ lendo…", "✦ reading…") : t("✦ Nota da IA", "✦ AI note"))),
        note ? aiBlock(note) : null,
        el("table", { class: "grid pl-metrics" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Métrica", "Metric")), el("th", { class: "n" }, t("Valor", "Value")), el("th", { class: "n" }, "z"),
            el("th", {}, t("Data", "Date")), el("th", {}, t("Fonte / motivo", "Source / reason")))),
          el("tbody", {}, ...groups)));
    };

    const readAi = async (tk: string) => {
      if (st.busy.has(tk)) return;
      st.busy.add(tk);
      delete st.ai[tk];
      paintTable();
      const d0 = st.d, at = seq;   // the ranking on screen: the note is about it (its weights, not edited inputs)
      const fresh = () => st.d === d0 && seq === at && !sig.aborted;
      try {
        const r = await post("/api/qrank/ai", { ticker: tk, universe: st.d.universe, lang: settings.lang, weights: st.usedWeights ?? weights(),
                                               sector_neutral: st.d.sector_neutral ? 1 : 0 }, {}, { signal: sig, timeoutMs: 120_000 });
        if (fresh()) st.ai[tk] = r.disabled ? { error: r.disabled } : r;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        if (fresh()) st.ai[tk] = { error: e instanceof Error ? e.message : String(e) };
      } finally {
        st.busy.delete(tk);
      }
      if (fresh()) paintTable();
    };
    const aiBlock = (r: any) => r.error ? el("div", { class: "adn-ai" }, el("b", {}, t("✦ IA ", "✦ AI ")), el("span", { class: "warn" }, r.error))
      : el("div", { class: "adn-ai" },
        el("div", {}, el("b", {}, t("✦ IA ", "✦ AI ")), r.summary, el("small", { class: "m" }, ` · ${r.model}${r.cached ? t(" · cache", " · cached") : ""}`)),
        r.drivers?.length ? el("div", {}, el("span", { class: "up" }, "▲ "), r.drivers.join(" · ")) : null,
        r.drags?.length ? el("div", {}, el("span", { class: "down" }, "▼ "), r.drags.join(" · ")) : null,
        r.gaps?.length ? el("div", { class: "m" }, `${t("Lacunas", "Gaps")}: ${r.gaps.join(" · ")}`) : null,
        el("small", { class: "m" }, r.note ?? ""));

    const paintExtra = () => {
      const d = st.d;
      const fb = Object.entries(d.sector_fallback ?? {}) as [string, string[]][];
      const mName = (k: string) => { const m = d.metrics.find((x: any) => x.key === k); return m ? t(m.pt, m.en) : k; };
      const sName = (id: string) => { const s = d.sectors.find((x: any) => x.id === id); return s ? t(s.pt, s.en) : id; };
      fill(extra,
        d.dropped.length ? el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Fora do ranking", "Not ranked")), el("span", { class: "adn-fill" }), el("span", {}, String(d.dropped.length))),
          el("div", { class: "pl-drop" }, ...d.dropped.map((x: any) => el("span", { title: x.kept ? `→ ${x.kept}` : x.coverage != null ? pct(x.coverage, 0) : "" },
            el("b", {}, x.ticker), ` ${t(...(REASON[x.reason] ?? [x.reason, x.reason]))}${x.reason === "coverage" ? ` (${pct(x.coverage, 0)})` : ""}`)))) : null,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Método e cuidados", "Method and caveats"))),
          el("div", { class: "adn-note" }, t(d.method[0], d.method[1])),
          el("div", { class: "adn-note" }, t(`Winsorização em p${d.winsor.pct[0] * 100}/p${d.winsor.pct[1] * 100}; setor com menos de ${d.rules.min_sector} valores usa o universo; métrica com menos de ${d.rules.min_metric} valores não pontua.`,
                                             `Winsorised at p${d.winsor.pct[0] * 100}/p${d.winsor.pct[1] * 100}; a sector with fewer than ${d.rules.min_sector} values uses the universe; a metric with fewer than ${d.rules.min_metric} values is not scored.`)),
          fb.length ? el("div", { class: "adn-note" }, t("Setores comparados ao universo: ", "Sectors scored against the universe: "),
            fb.map(([k, ss]) => `${mName(k)} (${ss.map(sName).join(", ")})`).join("; ")) : null,
          d.unscored.length ? el("div", { class: "adn-note" }, t("Métricas sem dados suficientes: ", "Metrics without enough data: "), d.unscored.map(mName).join(", ")) : null,
          el("ul", { class: "adn-caveats" },
            ...d.caveats.map((c: [string, string]) => el("li", {}, t(c[0], c[1]))),
            ...d.unavailable.map((u: any) => el("li", {}, t(u.pt, u.en))),
            ...d.notes.map((n: string) => el("li", {}, n))),
          el("div", { class: "adn-note" }, `${t("calculado", "computed")} ${date(d.computed_at)} · ${t("DFP recebidas até", "DFPs received by")} ${date(d.vintage?.fundamentals?.received_max)} · ${t("carteira de", "portfolio of")} ${date(d.vintage?.members)}`)));
    };

    const exportData = (): ExportData => {
      const d = st.d;
      const keys: string[] = d.metrics.map((m: any) => m.key);
      return {
        name: `PLUTO_${d.universe}`,
        header: ["rank", "ticker", "name", "sector", "composite", "decile", "percentile", "coverage", ...PILLARS.map(([id]) => id), ...keys, ...keys.map((k) => `${k}_z`)],
        rows: rowsShown().map((r: any) => [r.rank, r.ticker, r.name, r.sector.en, r.composite, r.decile, r.pct, r.coverage,
          ...PILLARS.map(([id]) => r.pillars[id].score), ...keys.map((k) => r.metrics[k].v), ...keys.map((k) => r.metrics[k].z)]),
      };
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Pluto", ["ranking quantamental relativo ao setor, com cada dado à vista", "sector-relative quantamental rank, every input shown"], familyNav("PLUTO", v)),
      el("div", { class: "adn-body pl-body" },
        el("div", { class: "adn-col" },
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Universo", "Universe"))),
            el("label", {}, el("span", { class: "adn-lbl" }, t("Índice B3 (carteira do dia)", "B3 index (portfolio of the day)")), universe),
            el("label", { class: "pl-sw" }, neutral, el("span", {}, t("Neutro por setor", "Sector-neutral"))),
            el("label", {}, el("span", { class: "adn-lbl" }, t("Filtrar setor", "Filter sector")), sector)),
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Pesos dos pilares", "Pillar weights")), el("span", { class: "adn-fill" }), reset),
            ...PILLARS.map(([id, , n]) => el("label", { class: "pl-w" }, el("span", {}, t(...n)), wIn[id])),
            el("div", { class: "adn-note" }, t("Renormalizados sobre os pilares disponíveis de cada ação.", "Renormalised over each stock's available pillars.")),
            el("div", { class: "adn-row" }, run))),
        el("div", { class: "adn-col" },
          kpis,
          el("section", { class: "adn-card pl-card" }, head, table),
          extra))));
    load();
  },
});
