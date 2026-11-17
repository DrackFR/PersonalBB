// THEMIS — accounting forensics, an add-on of the KRNS AI family in a tab of its own (addon.css look). Worker forensic.py:
// GET /api/forensic/<ticker> (deterministic: per fiscal year accruals, cash conversion, working capital, capex/D&A,
// intangibles, tax rate, issuance, leverage; restated vs original lines; SCORE's Piotroski / Altman / Beneish; flags with
// explicit thresholds) and POST /api/forensic/ai (optional reading by Claude, on click, the user's key and daily ceiling).
// Every figure in the year table opens its inputs (value, year, CVM account / XBRL concept, older filing it came from).
//   THEMIS <TICKER>
import "./addon.css";
import "./themis.css";
import { api, post } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, legend, lineChart, skeleton, type Line } from "./addonkit";

type Pair = [pt: string, en: string];
type Unit = "pct" | "x" | "days" | "money" | "n";
type Status = "ok" | "missing" | "undefined" | "not_applicable";
type Level = "alert" | "watch" | "info";
interface Input { field: string; period: string; role: string; value: number | null; account?: string | null; origin?: string | null }
interface Cell { v: number | null; status: Status; in: Input[]; missing: { field: string; period: string }[]; undefined?: Pair[]; why?: Pair }
interface Metric { id: string; group: string; unit: Unit; label: Pair; formula: string; cells: Record<string, Cell> }
interface Flag { id: string; rule_id: string; level: Level; rule: Pair; year: string; end: string; values: { k: string; v: number | null; unit: Unit }[]; detail?: string[] }
interface Restated { end: string; label: string; field: string; original: number; restated: number; diff: number; pct: number | null; original_doc: string; restated_doc: string }
interface Scores {
  piotroski: number | null; piotroski_max: number | null; altman_z: number | null; altman_zone: string | null; altman_variant_name?: string;
  beneish_m: number | null; beneish_flag: boolean | null; fiscal_year: number | null; status: string; variant?: string;
}
interface Payload {
  ticker: string; name: string | null; market: "BR" | "US"; currency: string; applicable: boolean;
  sector: { label?: string | null; financial?: boolean; reason?: Pair | null };
  years: { end: string; label: string; fy: number }[]; metrics: Metric[]; groups: Record<string, Pair>; flags: Flag[];
  counts_latest: Record<Level, number>; restated: Restated[]; series: { labels: string[]; ni: (number | null)[]; cfo: (number | null)[]; fcf: (number | null)[] } | null;
  scores: Scores; fields: Record<string, Pair>; value_labels: Record<string, Pair>; rules: Record<string, { level: string; rule: Pair }>;
  method: Pair; limits: Pair[]; caveats: Pair[]; errors: Record<string, string>; source: string; as_of: string | null; computed_at: string;
  cached_at?: string; stale?: boolean; vintage: string;
}
interface AiReading {
  disabled?: string; summary?: string; concerns?: { title: string; why: string; refs: string[] }[]; questions?: string[];
  notes_to_check?: string[]; model?: string; cost?: number | null; cached?: boolean; at?: string; note?: string;
}

const LEVEL: Record<Level, { badge: string; name: Pair }> = {
  alert: { badge: "error", name: ["Alerta", "Alert"] },
  watch: { badge: "warn", name: ["Atenção", "Watch"] },
  info: { badge: "info", name: ["Info", "Info"] },
};
const tp = (p: Pair | null | undefined) => (p ? t(p[0], p[1]) : "");
const split = (s: string) => { const [a, b] = s.split("|"); return t(a, b ?? a); };

function fmt(v: number | null | undefined, unit: Unit, cur = ""): string {
  if (v == null || !Number.isFinite(v)) return "—";
  switch (unit) {
    case "pct": return pct(v, 1);
    case "days": return num(v, 0);
    case "money": return `${cur}${big(v, 1)}`;
    case "n": return num(v, 0);
    default: return num(v, 2);
  }
}

register({
  name: "THEMIS",
  title: ["Themis · forense contábil", "Themis · accounting forensics"],
  ownTab: true,
  usage: "THEMIS <TICKER>",
  examples: ["THEMIS WEGE3", "THEMIS AAPL.US"],
  help: [
    "Themis (KRNS AI) — forense contábil: o lucro reportado merece confiança? Para ações da B3 (DFP da CVM) e dos EUA (10-K, XBRL da SEC), por exercício: acréscimos (Sloan e de balanço, ΔNOA), conversão em caixa (FCO/lucro, FCL/lucro), capital de giro (DSO, DIO, DPO, ciclo de caixa; recebíveis vs receita, estoques vs CPV), capex/depreciação, ágio + intangíveis/ativo, alíquota efetiva, emissão de ações, alavancagem e cobertura de juros; linhas reapresentadas vs o número original; os modelos do SCORE (Piotroski, Altman, Beneish). Alertas com regras e limiares explícitos. Cada número abre seus insumos (conta CVM ou conceito XBRL). Leitura opcional por IA (sua chave Anthropic, dentro do teto diário). Sinais para investigar, não prova de fraude; financeiras: a maior parte das métricas não se aplica.",
    "Themis (KRNS AI) — accounting forensics: do the reported earnings deserve trust? For B3 (CVM DFP) and US (10-K, SEC XBRL) stocks, per fiscal year: accruals (Sloan and balance-sheet, ΔNOA), cash conversion (CFO/NI, FCF/NI), working capital (DSO, DIO, DPO, cash-conversion cycle; receivables vs revenue, inventory vs COGS), capex/D&A, goodwill + intangibles/assets, effective tax rate, share issuance, leverage and interest cover; restated lines vs the original figure; SCORE's models (Piotroski, Altman, Beneish). Flags with explicit rules and thresholds. Every number opens its inputs (CVM account or XBRL concept). Optional AI reading (your Anthropic key, within the daily ceiling). Signals to investigate, not proof of fraud; financials: most metrics do not apply.",
  ],
  async render(v: View) {
    v.subtitle(t("Forense contábil", "Accounting forensics"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const start = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
    const field = el("input", { class: "field thm-tk", value: start, placeholder: "WEGE3 · AAPL.US", "aria-label": "Ticker", spellcheck: "false" }) as HTMLInputElement;
    const run = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Analisar", "▶ Analyse")) as HTMLButtonElement;
    field.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
    const out = el("div", { class: "adn-col" });
    let seq = 0;
    let data: Payload | null = null;

    const load = async (refresh = false) => {
      const tk = field.value.trim().toUpperCase();
      if (!tk) {
        fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: WEGE3, AAPL.US).", "Type a B3 or US ticker (e.g. WEGE3, AAPL.US).")));
        return;
      }
      const my = ++seq;
      run.disabled = true;
      fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Lendo demonstrações…", "Reading statements…"))),
        el("div", { class: "adn-note" }, t("DFP da CVM / 10-K da SEC, até 10 exercícios (a 1ª vez pode levar um minuto).",
                                           "CVM DFP / SEC 10-K, up to 10 fiscal years (the first time can take a minute).")), skeleton()));
      try {
        const d = await api<Payload>(`/api/forensic/${encodeURIComponent(tk)}${refresh ? "?refresh=1" : ""}`, { signal: sig, timeoutMs: 300_000 });
        if (my !== seq) return;
        data = d;
        paint(d);
        v.status({ source: d.source, published: d.as_of, ingested: d.cached_at ?? d.computed_at, badge: d.stale ? "stale" : "fresh",
                   badgeText: d.stale ? t("cache", "cached") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, "Themis")),
          el("div", { class: "err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seq) run.disabled = false;
      }
    };

    const paint = (d: Payload) => {
      const cur = d.currency === "USD" ? "US$ " : d.currency === "BRL" ? "R$ " : "";
      const latest = d.years[0]?.end;
      const metric = (id: string) => d.metrics.find((m) => m.id === id);
      const lv = (id: string) => { const c = latest ? metric(id)?.cells[latest] : undefined; return c?.status === "ok" ? c.v : null; };
      const vlabel = (k: string) => tp(d.value_labels[k]) || k;
      // cells a flag points at (metric id + year) → the strongest level
      const marks = new Map<string, Level>();
      for (const f of d.flags) for (const x of f.values) {
        if (!d.metrics.some((m) => m.id === x.k)) continue;
        const key = `${x.k}|${f.end}`;
        const old = marks.get(key);
        if (!old || (f.level === "alert") || (f.level === "watch" && old === "info")) marks.set(key, f.level);
      }
      const s = d.scores;
      const zoneCls = s.altman_zone === "distress" ? "down" : s.altman_zone === "safe" ? "up" : s.altman_zone === "grey" ? "warn" : "";
      const kpi = (label: string, val: Node | string, sub: string, cls = "") =>
        el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);
      const sl = lv("sloan"), cn = lv("cfo_ni"), cc = lv("ccc");
      const verdict = el("div", { class: "adn-kpis" },
        kpi(t("Acréscimos (Sloan)", "Accruals (Sloan)"), fmt(sl, "pct"), t("(LL − FCO)/ativo médio", "(NI − CFO)/avg assets"), sl != null && sl > 0.05 ? "warn" : ""),
        kpi(t("FCO / lucro", "CFO / NI"), fmt(cn, "x"), t("conversão em caixa", "cash conversion"), cn != null && cn < 0.8 ? "warn" : ""),
        kpi(t("Ciclo de caixa", "Cash cycle"), cc == null ? "—" : `${num(cc, 0)} ${t("d", "d")}`, "DSO + DIO − DPO"),
        kpi("Beneish M", fmt(s.beneish_m, "x"), s.beneish_flag == null ? "" : s.beneish_flag ? t("acima de −1,78", "above −1.78") : t("abaixo de −1,78", "below −1.78"), s.beneish_flag ? "down" : ""),
        kpi("Altman Z", fmt(s.altman_z, "x"), [s.variant, s.altman_zone ? t({ safe: "segura", grey: "cinzenta", distress: "insolvência" }[s.altman_zone] ?? s.altman_zone, s.altman_zone) : ""].filter(Boolean).join(" · "), zoneCls),
        kpi("Piotroski F", s.piotroski == null ? "—" : `${s.piotroski}/${s.piotroski_max}`, s.fiscal_year ? `FY ${s.fiscal_year}` : ""),
        kpi(t("Alertas", "Alerts"), String(d.counts_latest.alert ?? 0), `${d.counts_latest.watch ?? 0} ${t("atenção", "watch")} · ${d.years[0]?.label ?? ""}`, d.counts_latest.alert ? "down" : ""));

      // ---- flags
      const flagRows = d.flags.map((f) => el("tr", { class: f.level === "alert" ? "alert" : "" },
        el("td", {}, el("span", { class: `badge ${LEVEL[f.level].badge}` }, t(...LEVEL[f.level].name))),
        el("td", { class: "lbl" }, f.year),
        el("td", { class: "thm-rule" }, tp(f.rule), ...(f.detail ?? []).map((x) => el("div", { class: "thm-det" }, split(x)))),
        el("td", { class: "thm-vals" }, ...f.values.map((x) => el("span", {}, `${vlabel(x.k)} `, el("b", {}, fmt(x.v, x.unit, cur)))))));
      const flagsCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Alertas", "Flags")), el("span", { class: "adn-fill" }),
          el("span", {}, `${d.flags.filter((f) => f.level === "alert").length} ${t("alertas", "alerts")} · ${d.flags.filter((f) => f.level === "watch").length} ${t("atenção", "watch")} · ${t(`${d.years.length} anos`, `${d.years.length} years`)}`)),
        d.flags.length
          ? el("div", { class: "adn-scroll thm-flags" }, el("table", { class: "grid" },
              el("thead", {}, el("tr", {}, el("th", {}, t("Nível", "Level")), el("th", {}, t("Ano", "Year")), el("th", {}, t("Regra", "Rule")), el("th", {}, t("Valores", "Values")))),
              el("tbody", {}, ...flagRows)))
          : el("div", { class: "empty" }, t("Nenhuma regra disparada.", "No rule tripped.")));

      // ---- chart NI vs CFO vs FCF
      const sr = d.series;
      const lines: Line[] = sr ? [
        { name: t("Lucro líquido", "Net income"), color: "var(--series-1)", values: sr.ni, width: 1.8 },
        { name: t("Caixa operacional", "Operating cash flow"), color: "var(--series-2)", values: sr.cfo },
        { name: t("Fluxo de caixa livre", "Free cash flow"), color: "var(--series-3)", values: sr.fcf, dash: "4 3" },
      ] : [];
      const chartCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Lucro × caixa", "Earnings × cash")), el("span", { class: "adn-fill" }), el("span", {}, d.currency)),
        sr && sr.labels.length > 1 ? [legend(lines), lineChart(sr.labels, lines, (x) => big(x, 1), 200)] : el("div", { class: "empty" }, t("Poucos exercícios para o gráfico.", "Too few years for a chart.")));

      // ---- year table + trace
      const trace = el("div", { class: "thm-trace" }, el("div", { class: "adn-note" }, t("Clique num número para ver seus insumos.", "Click a number to see its inputs.")));
      const showTrace = (m: Metric, y: { end: string; label: string }, c: Cell) => fill(trace,
        el("div", { class: "thm-trace-h" }, el("b", {}, `${tp(m.label)} · ${y.label}`), el("span", { class: "m" }, ` = ${fmt(c.v, m.unit, cur)} · ${m.formula}`)),
        c.in.length ? el("table", { class: "grid" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Insumo", "Input")), el("th", {}, t("Exercício", "Year")), el("th", { class: "n" }, t("Valor", "Value")),
            el("th", {}, t("Conta / conceito", "Account / concept")))),
          el("tbody", {}, ...uniq(c.in).map((i) => el("tr", {},
            el("td", {}, tp(d.fields[i.field]) || i.field), el("td", { class: "lbl" }, i.period),
            el("td", { class: `n ${i.value == null ? "missing" : ""}` }, i.value == null ? "—" : big(i.value, 2)),
            el("td", { class: "lbl" }, [i.account ?? "", i.origin ? ` (${i.origin})` : ""].join(""))))))
          : null,
        c.missing.length ? el("div", { class: "note" }, t("Faltam: ", "Missing: "), c.missing.map((x) => `${tp(d.fields[x.field]) || x.field} (${x.period})`).join(", ")) : null,
        c.undefined?.length ? el("div", { class: "note" }, c.undefined.map(tp).join("; ")) : null,
        c.why ? el("div", { class: "note" }, tp(c.why)) : null);
      const years = d.years;
      let lastGroup = "";
      const body: HTMLElement[] = [];
      for (const m of d.metrics) {
        if (m.group !== lastGroup) {
          lastGroup = m.group;
          body.push(el("tr", { class: "thm-grp" }, el("td", { colspan: String(years.length + 1) }, tp(d.groups[m.group]))));
        }
        body.push(el("tr", {}, el("td", { title: m.formula }, tp(m.label)),
          ...years.map((y) => {
            const c = m.cells[y.end];
            const mk = marks.get(`${m.id}|${y.end}`);
            const txt = !c ? "" : c.status === "ok" ? fmt(c.v, m.unit, m.unit === "money" ? "" : cur)
              : c.status === "not_applicable" ? "n/a" : c.status === "undefined" ? "n/d" : "—";
            const td = el("td", { class: `n thm-c ${c?.status !== "ok" ? "missing" : ""} ${mk ? `thm-${mk}` : ""}`,
                                  title: c?.status === "ok" ? "" : c?.status === "undefined" ? (c.undefined ?? []).map(tp).join("; ") : c?.why ? tp(c.why) : t("insumo ausente", "missing input") }, txt);
            if (c) {
              const pick = () => { for (const x of tbl.querySelectorAll("td.sel")) x.classList.remove("sel"); td.classList.add("sel"); showTrace(m, y, c); };
              td.tabIndex = 0;
              td.addEventListener("click", pick);
              td.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
            }
            return td;
          })));
      }
      const tbl = el("table", { class: "grid thm-years" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Métrica", "Metric")), ...years.map((y) => el("th", { class: "n" }, y.label)))),
        el("tbody", {}, ...body));
      const tableCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Ano a ano", "Year by year")), el("span", { class: "adn-fill" }),
          el("span", {}, `${d.currency} · ${t("vermelho = alerta, amarelo = atenção", "red = alert, amber = watch")}`)),
        el("div", { class: "adn-scroll" }, tbl), trace);

      // ---- restated vs original
      const rsCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Reapresentado × original", "Restated × original")), el("span", { class: "adn-fill" }), el("span", {}, `${d.restated.length} ${t("linhas", "lines")}`)),
        d.restated.length
          ? el("div", { class: "adn-scroll" }, el("table", { class: "grid" },
              el("thead", {}, el("tr", {}, ...[t("Ano", "Year"), t("Linha", "Line"), t("Original", "Original"), t("Em uso", "In use"), "Δ", "Δ %",
                t("Publicado em", "Published in"), t("Reapresentado em", "Restated in")].map((x, i) => el("th", { class: i >= 2 && i <= 5 ? "n" : "" }, x)))),
              el("tbody", {}, ...d.restated.map((r) => el("tr", { class: r.pct != null && Math.abs(r.pct) > 0.05 && (r.field === "ni" || r.field === "cfo") ? "alert" : "" },
                el("td", {}, r.label), el("td", { class: "lbl" }, tp(d.fields[r.field]) || r.field), el("td", { class: "n" }, big(r.original, 2)),
                el("td", { class: "n" }, big(r.restated, 2)), el("td", { class: `n ${r.diff > 0 ? "up" : "down"}` }, big(r.diff, 2)),
                el("td", { class: "n" }, r.pct == null ? "—" : pct(r.pct, 2)), el("td", { class: "lbl" }, r.original_doc), el("td", { class: "lbl" }, r.restated_doc))))))
          : el("div", { class: "empty" }, t("Nenhuma linha reapresentada nos exercícios mostrados (ou a fonte não guarda o número original).",
                                            "No restated line in the years shown (or the source keeps no original figure).")));

      // ---- AI reading
      const aiBox = el("div", {});
      const aiBtn = el("button", { type: "button", class: "btn", onclick: () => readAi() }, t("✦ Leitura por IA", "✦ AI reading")) as HTMLButtonElement;
      const readAi = async () => {
        aiBtn.disabled = true;
        fill(aiBox, skeleton());
        try {
          const r = await post<AiReading>("/api/forensic/ai", { ticker: d.ticker, lang: settings.lang }, {}, { signal: sig, timeoutMs: 180_000 });
          if (data !== d) return;
          paintAi(r);
        } catch (e) {
          if ((e as any)?.name === "AbortError") return;
          fill(aiBox, el("div", { class: "err" }, e instanceof Error ? e.message : String(e)));
        } finally {
          aiBtn.disabled = false;
        }
      };
      const refName = (id: string) => {
        const f = d.flags.find((x) => x.id === id);
        if (f) return `${t(...LEVEL[f.level].name)} · ${f.year} · ${vlabel(f.values[0]?.k ?? f.rule_id)}`;
        const m = metric(id);
        return m ? tp(m.label) : id;
      };
      const paintAi = (r: AiReading) => {
        if (r.disabled) { fill(aiBox, el("div", { class: "note" }, r.disabled)); return; }
        fill(aiBox,
          el("p", { class: "thm-ai-sum" }, r.summary ?? ""),
          r.concerns?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Principais preocupações", "Top concerns")),
            el("ol", { class: "thm-list" }, ...r.concerns.map((c) => el("li", {}, el("b", {}, c.title), " — ", c.why,
              c.refs.length ? el("div", { class: "thm-refs" }, ...c.refs.map((x) => el("span", { class: "pill" }, refName(x)))) : null)))) : null,
          r.questions?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Perguntas para a administração", "Questions for management")),
            el("ul", { class: "thm-list" }, ...r.questions.map((q) => el("li", {}, q)))) : null,
          r.notes_to_check?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("O que conferir nas notas", "What to check in the notes")),
            el("ul", { class: "thm-list" }, ...r.notes_to_check.map((q) => el("li", {}, q)))) : null,
          el("div", { class: "adn-note" }, [r.model, r.cost != null ? `US$ ${num(r.cost, 3)}` : "", r.cached ? t("do cache", "cached") : "", r.at ? date(r.at) : "", r.note ?? ""].filter(Boolean).join(" · ")));
      };
      const aiCard = el("section", { class: "adn-card adn-ai-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Leitura por IA", "AI reading")), el("span", { class: "adn-fill" }), el("span", {}, t("opcional", "optional"))),
        el("div", { class: "adn-row" }, aiBtn, el("span", { class: "adn-note thm-inline" }, t("usa sua chave Anthropic, dentro do teto diário; só os números desta tela são enviados",
                                                                                              "uses your Anthropic key, within the daily ceiling; only the figures on this screen are sent"))),
        aiBox);

      // ---- method and limits
      const errs = Object.entries(d.errors ?? {});
      const methodCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Método e limites", "Method and limits"))),
        el("div", { class: "adn-note" }, tp(d.method)),
        el("ul", { class: "adn-caveats" }, ...[...d.limits, ...d.caveats].map((c) => el("li", {}, tp(c)))),
        el("div", { class: "adn-sub" }, t("Regras", "Rules")),
        el("ul", { class: "adn-caveats" }, ...Object.entries(d.rules).map(([id, r]) => el("li", {}, el("b", {}, `${id} (${LEVEL[r.level as Level] ? t(...LEVEL[r.level as Level].name).toLowerCase() : r.level}) `), tp(r.rule)))),
        errs.length ? el("div", { class: "note warn" }, t("Fontes com falha: ", "Failed sources: "), errs.map(([k, x]) => `${k}: ${x}`).join("; ")) : null,
        el("div", { class: "adn-note" }, `${d.source} · ${t("dados de", "data as of")} ${date(d.as_of)} · ${t("calculado", "computed")} ${date(d.computed_at)}`));

      fill(out,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, `${d.ticker}${d.name ? ` · ${d.name}` : ""}`), el("span", { class: "adn-fill" }),
            el("span", {}, [d.market === "BR" ? "B3 · CVM DFP" : "US · SEC 10-K", d.sector.label ?? ""].filter(Boolean).join(" · "))),
          verdict,
          d.applicable ? null : el("div", { class: "note warn" }, t("Instituição financeira: acréscimos, capital de giro, capex e alavancagem não se aplicam.",
                                                                    "Financial institution: accruals, working capital, capex and leverage do not apply."),
                                   d.sector.reason ? ` (${tp(d.sector.reason)})` : "")),
        el("div", { class: "thm-2" }, flagsCard, chartCard),
        tableCard, rsCard, aiCard, methodCard);
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Themis", ["forense contábil: o lucro merece confiança?", "accounting forensics: do the earnings deserve trust?"], familyNav("THEMIS", v)),
      el("div", { class: "thm-main" },
        el("div", { class: "thm-bar" }, el("span", { class: "adn-lbl thm-inline" }, "Ticker"), field, run,
          el("button", { type: "button", class: "btn", title: t("Refazer sem cache (relê as demonstrações)", "Rebuild without cache (re-reads the statements)"), onclick: () => load(true) }, t("Atualizar", "Refresh")),
          el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn", onclick: () => { const tk = field.value.trim().toUpperCase(); if (tk) v.newTab?.({ fn: "SCORE", security: tk, tails: [] }); } }, "SCORE ›")),
        out)));
    if (start) load();
    else fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: WEGE3, AAPL.US).", "Type a B3 or US ticker (e.g. WEGE3, AAPL.US).")));
  },
});

/** One row per input (a ratio may read the same field twice, e.g. COGS for DIO and DPO). */
function uniq(xs: Input[]): Input[] {
  const seen = new Set<string>();
  return xs.filter((i) => { const k = `${i.field}|${i.role}`; if (seen.has(k)) return false; seen.add(k); return true; });
}
