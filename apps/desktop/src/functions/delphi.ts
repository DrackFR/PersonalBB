// DELPHI — "descreva o filtro": an AI of the KRNS family, in a tab of its own. Type the screen in plain words ("B3 com
// ROE acima de 15% e dividend yield acima de 6%, por yield"): ✦ Traduzir (the user's Anthropic key, on a click) turns it
// into the spec of an existing screener (worker screenparse.py: POST /api/screenparse) — GEQS (TradingView, ~40 markets
// including B3) or XSCR (SEC XBRL, US filers) — with the reading explained, the parts it could not express listed and
// every criterion editable; ▶ Rodar validates the spec strictly and runs it through that engine's own function
// (POST /api/screenparse/run, no AI). The result opens in GEQS / XSCR with the same criteria (their remembered panel
// state). Ready-made examples run without AI. Catalogue of fields: GET /api/screenparse/catalogue (from the engines' code).
//   DELPHI [texto]
import "./addon.css";
import "./delphi.css";
import { api, post } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { save, settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

type Bi = { pt: string; en: string };
interface Field { key: string; pt: string; en: string; kind: string; unit: string; fmt: string; ops: string[]; meaning?: string }
interface Engine { id: "geqs" | "xscr"; fn: string; pt: string; en: string; source: string; fields: Field[]; ops: Record<string, string[]>;
                   markets?: { id: string; pt: string; en: string }[]; default_period?: string; default_columns?: string[];
                   max_limit: number; limits: Bi }
interface Example extends Bi { id: string; spec: Spec }
interface Catalogue { engines: Engine[]; examples: Example[]; max_criteria: number; max_text: number }
type Spec = Record<string, any>;
interface Row { field: string; op: string; text: string }
interface Ed { engine: "geqs" | "xscr"; market: string; period: string; rows: Row[]; sort: string; desc: boolean; limit: number }

const tb = (x: Bi | null | undefined) => (x ? (settings.lang === "en" ? x.en : x.pt) : "");
const OP_LABEL: Record<string, Bi> = { between: { pt: "entre", en: "between" }, in: { pt: "em", en: "in" }, match: { pt: "contém", en: "contains" },
  ">=": { pt: "≥", en: "≥" }, "<=": { pt: "≤", en: "≤" }, "!=": { pt: "≠", en: "≠" } };
const opLabel = (op: string) => tb(OP_LABEL[op]) || op;

/** A spec value as the text the editor shows (the worker parses it back: 10B, 15%, 2;8, a, b). */
function valText(v: unknown): string {
  if (Array.isArray(v)) return v.length === 2 && v.every((x) => typeof x === "number") ? `${v[0]};${v[1]}` : v.join(", ");
  return v == null ? "" : String(v);
}

function toEd(sp: Spec, cat: Catalogue): Ed {
  const geq = sp.engine !== "xscr";
  const rows: Row[] = ((geq ? sp.filters : sp.where) ?? []).map((r: any) => ({ field: String(geq ? r.field : r.metric), op: String(r.op ?? ">"), text: valText(r.value) }));
  const x = cat.engines.find((e) => e.id === "xscr");
  return { engine: geq ? "geqs" : "xscr", market: geq ? String(sp.market ?? "brazil") : "brazil", period: geq ? (x?.default_period ?? "") : String(sp.period ?? x?.default_period ?? ""),
           rows, sort: String(sp.sort ?? ""), desc: geq ? sp.desc !== false : sp.dir !== "asc", limit: Number(sp.limit) || 100 };
}

function fromEd(e: Ed): Spec {
  return e.engine === "geqs"
    ? { engine: "geqs", market: e.market, filters: e.rows.map((r) => ({ field: r.field, op: r.op, value: r.text })), sort: e.sort || "mkt_cap", desc: e.desc, limit: e.limit }
    : { engine: "xscr", period: e.period, where: e.rows.map((r) => ({ metric: r.field, op: r.op, value: r.text })), sort: e.sort || null,
        dir: e.desc ? "desc" : "asc", limit: e.limit };
}

function fmtVal(v: unknown, fmt: string): string {
  if (v == null || (typeof v === "number" && Number.isNaN(v))) return "—";
  if (typeof v !== "number") return String(v);
  switch (fmt) {
    case "pct100": return `${num(v, 1)}%`;
    case "pct1": return pct(v, 1);
    case "usd": return `US$ ${big(v, 1)}`;
    case "usd2": case "price": case "num": case "rating": return num(v, 2);
    case "x": return `${num(v, 2)}×`;
    case "vol": case "count": return big(v, 1);
    default: return num(v, 2);
  }
}

let catP: Promise<Catalogue> | null = null;
const getCat = (signal: AbortSignal) => (catP ??= api<Catalogue>("/api/screenparse/catalogue", { signal }).catch((e) => { catP = null; throw e; }));

register({
  name: "DELPHI",
  title: ["Delphi · descreva o filtro", "Delphi · describe a screen"],
  ownTab: true,
  usage: "DELPHI [texto]",
  examples: ["DELPHI", "DELPHI B3 com ROE acima de 15% e dividend yield acima de 6%"],
  help: [
    "Delphi (KRNS AI) — descreva o filtro em palavras (ex.: “ações da B3 com ROE acima de 15%, dívida líquida/EBITDA abaixo de 2 e dividend yield acima de 6%, ordenadas pelo yield”): ✦ Traduzir com IA escolhe o motor — GEQS (TradingView, ~40 mercados, inclui a B3: valuation, dividendos, qualidade, crescimento, desempenho) ou XSCR (SEC XBRL, empresas dos EUA, um período civil) — e transforma o texto nos critérios desse motor, só com campos que ele tem de verdade; o que não dá para expressar aparece listado, nunca trocado por outro campo. Os critérios ficam editáveis antes e depois de ▶ Rodar, que valida tudo e roda o próprio motor (sem IA). “Abrir no GEQS/XSCR” leva os mesmos critérios para a tela completa. A tradução usa sua chave Anthropic (modelo barato, sob demanda, dentro do teto diário do ASK); exemplos prontos rodam sem IA.",
    "Delphi (KRNS AI) — describe the screen in words (e.g. “B3 stocks with ROE above 15%, net debt/EBITDA under 2 and dividend yield over 6%, sorted by yield”): ✦ Translate with AI picks the engine — GEQS (TradingView, ~40 markets including B3: valuation, dividends, quality, growth, performance) or XSCR (SEC XBRL, US companies, one calendar period) — and turns the text into that engine's criteria, using only fields it really has; what cannot be expressed is listed, never swapped for another field. The criteria stay editable before and after ▶ Run, which validates everything and runs the engine itself (no AI). “Open in GEQS/XSCR” takes the same criteria to the full screen. The translation uses your Anthropic key (cheap model, on demand, within ASK's daily ceiling); ready-made examples run without AI.",
  ],
  async render(v: View) {
    v.subtitle(t("Descreva o filtro", "Describe a screen"));
    v.tool.replaceChildren();
    const sig = v.signal;
    let cat: Catalogue | null = null;
    let ed: Ed | null = null;
    let seqParse = 0, seqRun = 0;
    let parsing = false, running = false;

    const text = el("textarea", { class: "field adn-wide dlp-text", spellcheck: "false", maxlength: "1000", "aria-label": t("Descreva o filtro", "Describe the screen"),
      placeholder: t("Ex.: ações da B3 com ROE acima de 15%, dívida líquida/EBITDA abaixo de 2 e dividend yield acima de 6%, ordenadas pelo yield",
                     "E.g. B3 stocks with ROE above 15%, net debt/EBITDA under 2 and a dividend yield over 6%, sorted by yield") }) as HTMLTextAreaElement;
    text.value = v.ctx.tails.join(" ");
    const parseOut = el("div");
    const exBox = el("div", { class: "adn-ex" }, skeleton());
    const edBox = el("div");
    const resultBox = el("div", { class: "adn-col" });
    const methodBox = el("div");
    const btnAi = el("button", { type: "button", class: "btn ai", onclick: () => translate() }, t("✦ Traduzir com IA", "✦ Translate with AI")) as HTMLButtonElement;
    text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); translate(); } });

    const engineOf = (id: string | undefined) => cat?.engines.find((x) => x.id === id) ?? null;
    const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
    const aborted = (e: unknown) => (e as any)?.name === "AbortError";

    // ------------------------------------------------------------ AI step
    const translate = async () => {
      if (parsing || !text.value.trim() || !cat) return;
      const my = ++seqParse;
      parsing = true; btnAi.disabled = true;
      fill(parseOut, el("div", { class: "adn-note" }, t("Traduzindo com IA…", "Translating with AI…")));
      try {
        const r = await post<any>("/api/screenparse", { text: text.value, lang: settings.lang === "en" ? "en" : "pt" }, {}, { signal: sig, timeoutMs: 120_000 });
        if (my !== seqParse) return;
        if (r.disabled) { fill(parseOut, el("div", { class: "adn-err" }, t("IA desligada: ", "AI off: "), String(r.disabled))); return; }
        ed = toEd(r.spec, cat);
        paintEd();
        const rej: any[] = r.rejected ?? [];
        const uns: string[] = r.unsupported ?? [];
        fill(parseOut, el("div", { class: "adn-ai" },
          r.explanation ? el("div", {}, el("b", {}, t("Leitura: ", "Reading: ")), String(r.explanation)) : null,
          uns.length || rej.length ? el("div", { class: "dlp-miss" }, el("b", {}, t("Não entrou no filtro:", "Left out of the screen:")),
            el("ul", {}, ...uns.map((u) => el("li", { class: "warn" }, u)), ...rej.map((x) => el("li", { class: "warn" }, tb(x))))) : null,
          ...(r.errors ?? []).map((e: string) => el("div", { class: "adn-err" }, e)),
          ...(r.warnings ?? []).map((w: Bi) => el("div", { class: "warn" }, tb(w))),
          el("div", { class: "m" }, `${r.model ?? ""} · US$ ${num(r.cost ?? 0, 4)}${r.cached ? ` · ${t("do cache", "cached")}` : ""} · ${r.note ?? ""}`)));
        if (r.valid) run();
      } catch (e) {
        if (!aborted(e) && my === seqParse) fill(parseOut, el("div", { class: "adn-err" }, errText(e)));
      } finally {
        if (my === seqParse) { parsing = false; btnAi.disabled = false; }
      }
    };

    // ------------------------------------------------------------ criteria editor
    const paintEd = () => {
      if (!cat) return;
      if (!ed) { fill(edBox, el("div", { class: "adn-note" }, t("Escolha um exemplo ou traduza seu pedido.", "Pick an example or translate your request."))); return; }
      const e = ed;
      const eng = engineOf(e.engine)!;
      const byKey = new Map(eng.fields.map((f) => [f.key, f]));
      const fieldSel = (cur: string, onchange: (k: string) => void, allowEmpty = false) => {
        const s = el("select", { class: "field", "aria-label": t("Campo", "Field"), onchange: () => onchange(s.value) },
          allowEmpty ? el("option", { value: "" }, t("(padrão)", "(default)")) : null,
          !allowEmpty && cur && !byKey.has(cur) ? el("option", { value: cur }, `⚠ ${cur}`) : null,
          ...eng.fields.map((f) => el("option", { value: f.key, title: f.meaning ?? f.unit }, tb(f)))) as HTMLSelectElement;
        s.value = cur;
        return s;
      };
      const rowEl = (r: Row, i: number) => {
        const f = byKey.get(r.field);
        const ops = f?.ops ?? [];
        const opSel = el("select", { class: "field dlp-op", "aria-label": t("Operador", "Operator"), onchange: () => { r.op = opSel.value; } },
          ...(ops.includes(r.op) ? [] : [el("option", { value: r.op }, `⚠ ${r.op}`)]),
          ...ops.map((o) => el("option", { value: o }, opLabel(o)))) as HTMLSelectElement;
        opSel.value = r.op;
        const val = el("input", { class: "field dlp-val", value: r.text, "aria-label": t("Valor", "Value"), oninput: () => { r.text = val.value; },
          onkeydown: (ev: KeyboardEvent) => { if (ev.key === "Enter") run(); },
          placeholder: r.op === "between" ? "2;8" : r.op === "in" ? "a, b" : "" }) as HTMLInputElement;
        return el("div", { class: "dlp-crit" },
          fieldSel(r.field, (k) => { r.field = k; const nf = byKey.get(k); if (nf && !nf.ops.includes(r.op)) r.op = nf.ops[0]; paintEd(); }),
          opSel, val,
          el("button", { type: "button", class: "ibtn sm", title: t("Remover", "Remove"), "aria-label": t("Remover critério", "Remove criterion"),
            onclick: () => { e.rows.splice(i, 1); paintEd(); } }, "✕"),
          el("div", { class: "dlp-unit" }, f ? f.unit : t("campo fora deste motor", "field not in this engine")));
      };
      const engSeg = el("div", { class: "seg sm", role: "group", "aria-label": t("Motor", "Engine") },
        ...cat.engines.map((x) => el("button", { type: "button", "aria-pressed": String(x.id === e.engine), title: tb(x),
          onclick: () => { if (x.id !== e.engine) { e.engine = x.id; e.sort = ""; paintEd(); } } }, x.fn)));
      const where = e.engine === "geqs"
        ? (() => { const s = el("select", { class: "field", "aria-label": t("Mercado", "Market"), onchange: () => { e.market = s.value; } },
            ...(eng.markets ?? []).map((m) => el("option", { value: m.id }, tb(m)))) as HTMLSelectElement; s.value = e.market; return s; })()
        : el("input", { class: "field dlp-per", value: e.period, "aria-label": t("Período", "Period"), title: "CY2024 · CY2024Q3",
            oninput: (ev: Event) => { e.period = (ev.target as HTMLInputElement).value.trim().toUpperCase(); } });
      const lim = el("input", { class: "field dlp-lim", type: "number", min: "1", max: String(eng.max_limit), value: String(e.limit), "aria-label": t("Limite", "Limit"),
        oninput: (ev: Event) => { e.limit = Math.max(1, Math.min(eng.max_limit, Number((ev.target as HTMLInputElement).value) || 100)); } });
      const add = el("select", { class: "field", "aria-label": t("Adicionar critério", "Add criterion"),
        onchange: () => { const k = add.value; const f = byKey.get(k); if (!f) return; e.rows.push({ field: k, op: f.ops[0], text: "" }); paintEd(); } },
        el("option", { value: "" }, t("+ critério…", "+ criterion…")), ...eng.fields.map((f) => el("option", { value: f.key }, tb(f)))) as HTMLSelectElement;
      fill(edBox,
        el("div", { class: "adn-row" }, engSeg, where),
        el("div", { class: "dlp-crits" }, ...e.rows.map(rowEl)),
        el("div", { class: "adn-row" }, add),
        el("div", { class: "adn-row" }, el("span", { class: "m" }, t("Ordenar", "Sort")),
          fieldSel(e.sort, (k) => { e.sort = k; }, true),
          el("div", { class: "seg sm", role: "group", "aria-label": t("Direção", "Direction") },
            ...[[true, t("maior", "high")], [false, t("menor", "low")]].map(([d, l]) => el("button", { type: "button", "aria-pressed": String(e.desc === d),
              onclick: () => { e.desc = d as boolean; paintEd(); } }, `${d ? "↓" : "↑"} ${l}`))),
          el("span", { class: "m" }, t("Limite", "Limit")), lim),
        el("div", { class: "adn-row" },
          el("button", { type: "button", class: "btn primary", disabled: running, onclick: () => run() }, t("▶ Rodar", "▶ Run")),
          el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn ghost", title: t("Abre a tela completa com estes critérios (substitui os critérios guardados lá)",
                                                                      "Opens the full screen with these criteria (replaces the criteria kept there)"),
            onclick: () => openIn() }, `${t("Abrir no", "Open in")} ${eng.fn} ›`)),
        el("div", { class: "adn-note" }, tb(eng.limits)));
    };

    /** GEQS and XSCR take no criteria on the command line: both restore their panel from a remembered state
     *  (pbb.geqs.last / pbb.xscr), so the criteria go there and the screen opens in a new tab. */
    const openIn = () => {
      if (!ed || !cat) return;
      const e = ed;
      if (e.engine === "geqs") {
        const cols = [...new Set([...(engineOf("geqs")?.default_columns ?? []), ...e.rows.map((r) => r.field), ...(e.sort ? [e.sort] : [])])];
        save("pbb.geqs.last", { market: e.market, filters: e.rows.map((r) => ({ field: r.field, op: r.op, value: r.text })), columns: cols,
                                sort: e.sort || "mkt_cap", desc: e.desc, limit: e.limit, include_dr: false });
        v.newTab?.({ fn: "GEQS", tails: [] });
      } else {
        save("pbb.xscr", { conds: e.rows.map((r) => ({ metric: r.field, op: r.op, text: r.text })), sort: e.sort || e.rows[0]?.field || "roe",
                           dir: e.desc ? "desc" : "asc", limit: e.limit });
        v.newTab?.({ fn: "XSCR", tails: [e.period] });
      }
    };

    // ------------------------------------------------------------ run (no AI)
    const card = (title: string, ...kids: any[]) => el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, title)), ...kids);
    const kpi = (label: string, val: string, sub = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", {}, val), sub ? el("small", {}, sub) : null);

    const run = async () => {
      if (!ed) return;
      const my = ++seqRun;
      running = true; paintEd();
      fill(resultBox, card(t("Resultado", "Result"), el("div", { class: "adn-note" }, t("Rodando o filtro…", "Running the screen…")), skeleton()));
      try {
        const r = await post<any>("/api/screenparse/run", { spec: fromEd(ed), lang: settings.lang === "en" ? "en" : "pt" }, {}, { signal: sig, timeoutMs: 300_000 });
        if (my !== seqRun) return;
        ed = toEd(r.spec, cat!);   // the worker's parsed values (10B → 10000000000) back in the editor
        paintResult(r);
        v.status({ source: r.source ?? r.engine, ingested: r.ingested_at, badge: r.stale ? "stale" : "fresh", badgeText: r.stale ? t("cache vencido", "stale cache") : t("calculado", "computed") });
      } catch (e) {
        if (!aborted(e) && my === seqRun) fill(resultBox, card(t("Resultado", "Result"), el("div", { class: "adn-err" }, errText(e))));
      } finally {
        if (my === seqRun) { running = false; paintEd(); }
      }
    };

    const paintResult = (r: any) => {
      const eng = engineOf(r.engine);
      const cols: { key: string; pt: string; en: string; fmt: string }[] = r.columns ?? [];
      const rows: any[] = r.rows ?? [];
      const open = (x: any) => { if (x.id) v.run(`${x.id} DES`); };
      const head = el("tr", {}, el("th", {}, t("Ativo", "Security")), el("th", {}, t("Nome", "Name")),
        ...cols.map((c) => el("th", { class: c.fmt === "text" ? "" : "n" }, tb(c))), el("th", {}, t("Fonte", "Source")));
      const body = rows.map((x) => el("tr", { class: x.id ? "dlp-pick" : "", tabindex: x.id ? "0" : null, title: x.id ? `${x.id} DES` : t("sem id no PersonalBB", "no PersonalBB id"),
          onclick: () => open(x), onkeydown: (ev: KeyboardEvent) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(x); } } },
        el("td", {}, x.label ?? "—"), el("td", { class: "dlp-name" }, x.name ?? "—"),
        ...cols.map((c) => { const val = x.values?.[c.key]; return el("td", { class: `${c.fmt === "text" ? "" : "n"} ${val == null ? "missing" : ""}` }, fmtVal(val, c.fmt)); }),
        el("td", {}, typeof x.url === "string" && /^https?:\/\//.test(x.url)
          ? el("a", { href: x.url, target: "_blank", rel: "noopener noreferrer", onclick: (ev: Event) => ev.stopPropagation() }, "↗") : "")));
      const crit: string[] = r.criteria_text ?? [];
      fill(resultBox,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, `${eng?.fn ?? r.engine}${r.spec?.market ? ` · ${r.spec.market}` : ""}${r.spec?.period ? ` · ${r.spec.period}` : ""}`),
            el("span", { class: "adn-fill" }), el("span", {}, r.computed_at ? date(r.computed_at) : "")),
          el("div", { class: "adn-kpis" },
            kpi(t("Passaram", "Matched"), r.total == null ? "—" : num(r.total, 0)),
            kpi(t("Mostradas", "Shown"), num(r.returned ?? rows.length, 0)),
            kpi(t("Universo", "Universe"), r.universe == null ? "—" : num(r.universe, 0), r.universe == null ? t("a fonte não informa", "not given by the source") : ""),
            kpi(t("Critérios", "Criteria"), num(crit.length, 0))),
          el("div", { class: "adn-sub" }, t("Critérios (todos ao mesmo tempo)", "Criteria (all at once)")),
          el("ul", { class: "adn-conds" }, ...crit.map((c) => el("li", {}, c))),
          ...(r.warnings ?? []).map((w: Bi) => el("div", { class: "warn" }, tb(w))),
          ...(r.notes ?? []).map((n: Bi) => el("div", { class: "adn-note" }, tb(n))),
          rows.length
            ? el("div", { class: "adn-scroll dlp-scroll" }, el("table", { class: "grid dlp-grid" }, el("thead", {}, head), el("tbody", {}, ...body)))
            : el("div", { class: "adn-note" }, t("Nenhuma empresa passou em todos os critérios.", "No company passed every criterion."))),
        (r.caveats ?? []).length ? card(t("Cuidados", "Caveats"), el("ul", { class: "adn-caveats" }, ...(r.caveats as Bi[]).map((c) => el("li", {}, tb(c))))) : null);
      v.setExport(() => ({ name: `delphi_${r.engine}`, header: [t("Ativo", "Security"), t("Nome", "Name"), ...cols.map((c) => tb(c))],
                           rows: rows.map((x) => [x.id ?? x.label, x.name, ...cols.map((c) => x.values?.[c.key] ?? null)]) }));
    };

    const paintMethod = () => {
      if (!cat) return;
      fill(methodBox, card(t("Como funciona", "How it works"),
        el("ul", { class: "adn-caveats" },
          el("li", {}, t("A IA só traduz: recebe sua frase e o catálogo de campos que os motores têm de verdade (gerado do código) e devolve os critérios. Campo inexistente não é trocado por outro: vai para “não entrou no filtro”.",
                         "The AI only translates: it gets your sentence and the catalogue of fields the engines really have (generated from the code) and returns the criteria. A missing field is never swapped for another: it goes to “left out of the screen”.")),
          el("li", {}, t("▶ Rodar não usa IA: valida motor, campos, operadores e valores e chama o próprio GEQS ou XSCR. Dado ausente fica vazio, nunca zero.",
                         "▶ Run uses no AI: it validates engine, fields, operators and values and calls GEQS or XSCR itself. Missing data stays empty, never zero.")),
          el("li", {}, t("Unidades: no GEQS percentuais em pontos (15 = 15%) e dinheiro em US$; no XSCR razões em decimal (0,15 = 15%, ou escreva 15%) e dinheiro em US$. Valores aceitam 10B, 500M, 2;8 (entre).",
                         "Units: GEQS percents in points (15 = 15%) and money in US$; XSCR ratios as decimals (0.15 = 15%, or type 15%) and money in US$. Values accept 10B, 500M, 2;8 (between).")),
          ...cat.engines.map((x) => el("li", {}, el("b", {}, `${x.fn}: `), `${tb(x)} — ${x.source}. ${tb(x.limits)}`)))));
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Delphi", ["descreva o filtro em palavras", "describe a screen in plain words"], familyNav("DELPHI", v)),
      el("div", { class: "adn-body" },
        el("div", { class: "adn-col" },
          card(t("Seu filtro", "Your screen"), text,
            el("div", { class: "adn-row" }, btnAi, el("span", { class: "m" }, "Ctrl+Enter")),
            el("div", { class: "adn-note" }, t("A tradução usa sua chave Anthropic (modelo barato, dentro do teto diário). Você confere e edita antes de rodar.",
                                               "The translation uses your Anthropic key (cheap model, within the daily ceiling). You check and edit it before running.")),
            parseOut),
          card(t("Critérios", "Criteria"), edBox),
          card(t("Exemplos (sem IA)", "Examples (no AI)"), exBox),
          methodBox),
        resultBox)));
    fill(resultBox, card(t("Resultado", "Result"), el("div", { class: "adn-note" }, t("O resultado aparece aqui depois de ▶ Rodar.", "The result shows here after ▶ Run."))));

    try {
      cat = await getCat(sig);
    } catch (e) {
      if (!aborted(e)) fill(edBox, el("div", { class: "adn-err" }, errText(e)));
      return;
    }
    if (sig.aborted) return;
    fill(exBox, ...cat.examples.map((x) => el("button", { type: "button", class: "btn ghost",
      onclick: () => { text.value = tb(x); fill(parseOut); ed = toEd(x.spec, cat!); paintEd(); run(); } }, tb(x))));
    paintEd();
    paintMethod();
  },
});
