// GEQS — global equity screener on the TradingView scanner (worker: geqs.py, /api/geqs/*). Laid out like the terminal's
// EQS: red action bar (screens, results, save, columns, clear), the market / sort / limit fields, the screening
// criteria as editable rows (field · operator · value) and the results table. Clicking a row opens DES of the security
// with its PersonalBB id (PETR4, AAPL.US, SAP.DE, 7203.T, HSBA.L…). TradingView's endpoint is unofficial: personal use only.
import { api, post } from "../api";
import { register } from "../command";
import { big, num, signClass, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, head, menuAct, redBar } from "../screen";
import { load, save } from "../state";
import { el, fill, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import "./xscr.css";
import "./geqs.css";

type Kind = "text" | "price" | "pct" | "usd" | "ratio" | "num" | "vol" | "rating";
interface Field { key: string; pt: string; en: string; kind: Kind }
interface Crit { field: string; op: string; value: string }
interface Screen { market: string; filters: Crit[]; columns: string[]; sort: string; desc: boolean; limit: number; include_dr: boolean; preset?: string }
interface Preset { id: string; pt: string; en: string; filters: { field: string; op: string; value: unknown }[]; sort: string; desc: boolean; columns: string[] }
interface Meta { markets: { id: string; pt: string; en: string }[]; fields: Field[]; ops: { text: string[]; num: string[] }; presets: Preset[];
                 default_columns: string[]; source: string; licence: string }

const LAST = "pbb.geqs.last";
const LIMITS = [50, 100, 250, 500];
const OP_LABEL: Record<string, [string, string]> = { ">": [">", ">"], ">=": ["≥", "≥"], "<": ["<", "<"], "<=": ["≤", "≤"], "=": ["=", "="],
  "!=": ["≠", "≠"], between: ["entre", "between"], in: ["em (lista)", "in (list)"], match: ["contém", "contains"] };
// Tails typed after GEQS: markets (country codes or TradingView names) and presets.
const MARKET_TAILS: Record<string, string> = { US: "america", EUA: "america", BR: "brazil", CA: "canada", MX: "mexico", AR: "argentina", CL: "chile",
  UK: "uk", GB: "uk", DE: "germany", FR: "france", NL: "netherlands", CH: "switzerland", IT: "italy", ES: "spain", BE: "belgium", PT: "portugal",
  IE: "ireland", AT: "austria", SE: "sweden", NO: "norway", DK: "denmark", FI: "finland", PL: "poland", TR: "turkey", IL: "israel", SA: "ksa",
  ZA: "rsa", JP: "japan", CN: "china", HK: "hongkong", TW: "taiwan", KR: "korea", IN: "india", SG: "singapore", ID: "indonesia", MY: "malaysia",
  TH: "thailand", AU: "australia", NZ: "newzealand", GLOBAL: "global" };
const PRESET_TAILS: Record<string, string> = { VALOR: "value", VALUE: "value", QUALIDADE: "quality", QUALITY: "quality", MOMENTUM: "momentum",
  DIVIDENDOS: "dividend", DIVIDEND: "dividend", SOBREVENDA: "oversold", OVERSOLD: "oversold", GRANDES: "large", LARGE: "large" };

let metaP: Promise<Meta> | null = null;
const meta = () => (metaP ??= api<Meta>("/api/geqs/meta").catch((e) => { metaP = null; throw e; }));

const fromPreset = (p: Preset, market: string, base?: Screen): Screen => ({
  market, preset: p.id, sort: p.sort, desc: p.desc, columns: [...p.columns], limit: base?.limit ?? 100, include_dr: base?.include_dr ?? false,
  filters: p.filters.map((f) => ({ field: f.field, op: f.op, value: Array.isArray(f.value) ? f.value.join(";") : valueText(f.value) })),
});

/** 1e9 -> "1B" so a preset reads as typed. */
function valueText(x: unknown): string {
  if (typeof x !== "number") return String(x ?? "");
  for (const [d, s] of [[1e12, "T"], [1e9, "B"], [1e6, "M"]] as [number, string][]) if (Math.abs(x) >= d && x % (d / 10) === 0) return `${x / d}${s}`;
  return String(x);
}

const SIGNED = /^(chg|perf_)/;
function fmt(f: Field | undefined, x: any, row: any): string {
  if (x == null || x === "") return "—";
  switch (f?.kind) {
    case "text": return String(x);
    case "usd": return `US$ ${big(x)}`;
    case "vol": return big(x);
    case "pct": return SIGNED.test(f.key) ? `${x > 0 ? "+" : ""}${num(x, 2)}%` : `${num(x, 2)}%`;
    case "rating": return row.rating_label ?? num(x, 2);
    case "price": return num(x, Math.abs(x) < 1 ? 4 : 2);
    default: return num(x, 2);
  }
}

register({
  name: "GEQS",
  title: ["Screening global de ações (TradingView)", "Global equity screener (TradingView)"],
  aliases: ["GSCREEN"],
  tails: [...Object.keys(MARKET_TAILS), ...Object.keys(PRESET_TAILS)],
  usage: "GEQS [mercado: US|BR|DE|UK|JP|CN|HK|IN|GLOBAL…] [VALOR|QUALIDADE|MOMENTUM|DIVIDENDOS|SOBREVENDA|GRANDES]",
  examples: ["GEQS", "GEQS JP GRANDES", "GEQS GLOBAL SOBREVENDA", "GEQS BR DIVIDENDOS"],
  help: [
    "Screening de ações de ~40 mercados pelo scanner do TradingView (API não oficial — uso pessoal, não distribuir). Escolha o mercado (ou Global, 19 mercados), parta de uma tela pronta (valor, qualidade, momentum, dividendos, RSI sobrevendido, grandes empresas) e edite os critérios linha a linha — campo, operador (>, ≥, <, ≤, =, ≠, entre, em, contém) e valor (aceita 10B, 2,5 tri, 15%). Valor de mercado, receita e FCL vêm em US$ para todos os mercados; preços na moeda da listagem. Só listagens primárias de ações (DRs/BDRs opcionais). Ordene no servidor (campo de ordenação) ou clicando nos títulos; escolha as colunas em 4) Colunas; salve telas em 3) Salvar. Clique numa linha para abrir a DES do ativo (PETR4, AAPL.US, SAP.DE, 7203.T, HSBA.L…). Resultados em cache por 5 min.",
    "Screens stocks in ~40 markets through TradingView's scanner (unofficial API — personal use, do not redistribute). Pick the market (or Global, 19 markets), start from a preset (value, quality, momentum, dividend, oversold RSI, large caps) and edit the criteria row by row — field, operator (>, ≥, <, ≤, =, ≠, between, in, contains) and value (accepts 10B, 2.5T, 15%). Market cap, revenue and FCF are in US$ for every market; prices in the listing currency. Primary listings of common stock only (DRs optional). Sort on the server (sort field) or by clicking the headers; choose columns in 4) Columns; save screens with 3) Save. Click a row to open the security's DES (PETR4, AAPL.US, SAP.DE, 7203.T, HSBA.L…). Results cached for 5 min.",
  ],
  async render(v) {
    let m: Meta;
    try {
      m = await meta();
    } catch (e) {
      return showError(v, e);
    }
    const fields = new Map(m.fields.map((f) => [f.key, f]));
    const label = (k: string) => { const f = fields.get(k); return f ? t(f.pt, f.en) : k; };
    const marketLabel = (id: string) => { const x = m.markets.find((y) => y.id === id); return x ? t(x.pt, x.en) : id; };
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const tailMarket = tails.map((x) => MARKET_TAILS[x] ?? (m.markets.some((y) => y.id === x.toLowerCase()) ? x.toLowerCase() : undefined)).find(Boolean);
    const tailPreset = m.presets.find((p) => tails.some((x) => PRESET_TAILS[x] === p.id));
    const last = load<Screen | null>(LAST, null);
    let s: Screen = tailPreset ? fromPreset(tailPreset, tailMarket ?? last?.market ?? "america", last ?? undefined)
      : last && !tailMarket ? last : fromPreset(m.presets.find((p) => p.id === "large")!, tailMarket ?? "america", last ?? undefined);
    if (tailMarket) s.market = tailMarket;
    let saved: { name: string; screen: Screen }[] = [];
    let lastRes: any = null;

    const rail = el("aside", { class: "scn-rail" });
    const res = el("div", { class: "scn-res" });
    const countEl = el("span", { class: "cap" }, "");
    const pageEl = el("span", { class: "dim" }, "");
    const nameIn = el("input", { class: "field gq-name", placeholder: t("nome da tela", "screen name"), "aria-label": t("Nome da tela", "Screen name"),
                                 onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") saveScreen(); } }) as HTMLInputElement;

    const apply = (next: Screen, go = true) => { s = next; paint(); if (go) run(); };
    const screensMenu = (): MenuItem[] => [
      ...m.presets.map((p, i): MenuItem => ({ label: t(p.pt, p.en), head: i === 0 ? t("Telas prontas", "Presets") : undefined, checked: s.preset === p.id,
                                              run: () => apply(fromPreset(p, s.market, s)) })),
      ...saved.map((x, i): MenuItem => ({ label: x.name, head: i === 0 ? t("Salvas", "Saved") : undefined, sep: i === 0,
                                          run: () => apply({ ...fromPreset(m.presets[0], x.screen.market ?? s.market, s), ...x.screen, preset: undefined }) })),
      ...saved.map((x, i): MenuItem => ({ label: `${t("Excluir", "Delete")} “${x.name}”`, head: i === 0 ? t("Excluir salva", "Delete saved") : undefined, sep: i === 0,
                                          run: async () => { saved = (await post("/api/geqs/saved/delete", { name: x.name })).screens; } })),
    ];
    const columnsMenu = (): MenuItem[] => m.fields.filter((f) => f.key !== "ticker" && f.key !== "name").map((f) => ({
      label: t(f.pt, f.en), checked: s.columns.includes(f.key),
      run: () => apply({ ...s, columns: s.columns.includes(f.key) ? s.columns.filter((c) => c !== f.key) : [...s.columns, f.key] }, false),
    }));

    // toolbar (once): Screens, Results, Save, Columns, Clear — the same five buttons and number keys as before
    v.tool.replaceChildren(head(
      redBar({ acts: [
        menuAct(1, t("Telas", "Screens"), screensMenu),
        actBtn(2, t("Resultados", "Results"), () => run()),
        actBtn(3, t("Salvar", "Save"), () => { root.classList.remove("min"); nameIn.focus(); nameIn.select(); }),
        menuAct(4, t("Colunas", "Columns"), columnsMenu),
        actBtn(5, t("Limpar", "Clear"), () => apply({ ...s, filters: [], preset: undefined }, false)),
      ], right: [t("Screening global de ações — TradingView", "Global equity screen — TradingView")] })));

    const sel = (cur: string, opts: { v: string; l: string }[], onchange: (v: string) => void, cls = "") => {
      const x = el("select", { class: `field ${cls}`.trim(), onchange: () => onchange(x.value) },
        ...opts.map((o) => el("option", { value: o.v }, o.l))) as HTMLSelectElement;
      x.value = cur;
      return x;
    };

    function critRow(c: Crit, i: number) {
      const f = fields.get(c.field);
      const ops = f?.kind === "text" ? m.ops.text : m.ops.num;
      const set = (patch: Partial<Crit>, go = false) => { s.filters[i] = { ...c, ...patch }; s.preset = undefined; paint(); if (go) run(); };
      const val = el("input", { class: "field gq-val", value: c.value, placeholder: c.op === "between" ? "10;20" : c.op === "in" ? "a, b" : f?.kind === "usd" ? "1B" : "",
        oninput: () => { s.filters[i] = { ...s.filters[i], value: val.value }; s.preset = undefined; },
        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") run(); } }) as HTMLInputElement;
      return el("div", { class: "scn-f" },
        el("div", { class: "scn-fh" }, el("span", { class: "cap" }, String(i + 1)),
          sel(c.field, m.fields.map((x) => ({ v: x.key, l: t(x.pt, x.en) })),
            (k) => { const x = fields.get(k); set({ field: k, op: (x?.kind === "text" ? m.ops.text : m.ops.num).includes(c.op) ? c.op : x?.kind === "text" ? "=" : ">", value: "" }); }, "gq-field"),
          el("button", { class: "ibtn sm", title: t("remover critério", "remove criterion"), "aria-label": t("remover critério", "remove criterion"),
                         onclick: () => { s.filters.splice(i, 1); s.preset = undefined; paint(); } }, "✕")),
        el("div", { class: "scn-f2" }, sel(c.op, ops.map((o) => ({ v: o, l: t(...(OP_LABEL[o] ?? [o, o])) })), (o) => set({ op: o }), "gq-op"), val));
    }

    function paint() {
      const dr = el("input", { type: "checkbox", class: "switch", checked: s.include_dr, onchange: () => apply({ ...s, include_dr: dr.checked }) }) as HTMLInputElement;
      const addSel = el("select", { class: "field scn-add", title: t("Adicionar critério", "Add criterion"),
        onchange: () => { const k = addSel.value; if (!k) return; s.filters.push({ field: k, op: fields.get(k)?.kind === "text" ? "=" : ">", value: "" }); s.preset = undefined; paint(); } },
        el("option", { value: "" }, `+ ${t("Adicionar critério", "Add criterion")}`),
        ...m.fields.map((x) => el("option", { value: x.key }, t(x.pt, x.en)))) as HTMLSelectElement;
      fill(rail,
        el("div", { class: "scn-rh" }, el("span", { class: "cap" }, t("Filtros", "Filters")),
          el("button", { class: "scn-link", onclick: () => root.classList.add("min") }, t("Ocultar", "Hide"))),
        el("div", { class: "scn-opts gq-top" },
          el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Mercado", "Market")),
            sel(s.market, m.markets.map((x) => ({ v: x.id, l: t(x.pt, x.en) })), (id) => apply({ ...s, market: id }), "gq-mkt")),
          el("div", { class: "gq-base" }, t(`Universo: ${marketLabel(s.market)} · listagem primária · ações ordinárias${s.include_dr ? " + DRs" : ""}${s.market === "america" ? " (sem preferenciais)" : ""}`,
                                              `Universe: ${marketLabel(s.market)} · primary listing · common stock${s.include_dr ? " + DRs" : ""}${s.market === "america" ? " (no preferreds)" : ""}`))),
        addSel,
        el("div", { class: "scn-fl" }, ...(s.filters.length ? s.filters.map(critRow) : [el("div", { class: "scn-none" }, t("Escolha um critério acima.", "Select a criterion above."))])),
        el("div", { class: "scn-opts" },
          el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Ordenar por", "Sort by")),
            sel(s.sort, m.fields.filter((f) => f.kind !== "text").map((f) => ({ v: f.key, l: t(f.pt, f.en) })), (k) => apply({ ...s, sort: k })),
            sel(s.desc ? "d" : "a", [{ v: "d", l: t("decrescente", "descending") }, { v: "a", l: t("crescente", "ascending") }], (x) => apply({ ...s, desc: x === "d" }))),
          el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Limite", "Limit")),
            sel(String(s.limit), LIMITS.map((n) => ({ v: String(n), l: String(n) })), (n) => apply({ ...s, limit: Number(n) }))),
          el("label", { class: "scn-sw", title: t("incluir recibos de depósito (ADRs, BDRs)", "include depositary receipts (ADRs, BDRs)") }, dr, "DRs/BDRs"),
          el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Salvar tela", "Save screen")),
            el("div", { class: "scn-f2" }, nameIn, el("button", { class: "btn", onclick: () => saveScreen() }, t("Salvar", "Save"))))),
        el("div", { class: "scn-act" },
          el("button", { class: "btn", onclick: () => apply({ ...s, filters: [], preset: undefined }, false) }, t("Limpar", "Clear")),
          el("button", { class: "btn primary", onclick: () => run() }, t("Resultados", "Run"))));
      const c = lastRes;
      countEl.textContent = c ? `${Number(c.total).toLocaleString()} ${t("AÇÕES", "STOCKS")}` : "";
      pageEl.textContent = c ? `1-${c.rows.length} ${t("de", "of")} ${Number(c.total).toLocaleString()}` : "";
    }

    const root = el("div", { class: "scn" });
    const colsBtn = el("button", { class: "ibtn", title: t("Colunas", "Columns"), "aria-label": t("Colunas", "Columns"),
                                   onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, columnsMenu(), { plain: true, cls: "fa-menu" }) }, "+");
    const showRail = el("button", { class: "scn-link scn-show", onclick: () => root.classList.remove("min") }, t("Filtros", "Filters"));
    root.append(rail, el("div", { class: "scn-main" },
      el("div", { class: "scn-mh" }, showRail, el("span", { class: "scn-sp" }), countEl,
        el("button", { class: "ibtn", title: t("Resultados", "Results"), "aria-label": t("Atualizar", "Refresh"), onclick: () => run() }, "↻"), colsBtn),
      res, el("div", { class: "scn-bar" }, pageEl)));
    v.body.replaceChildren(root);

    async function saveScreen() {
      const name = nameIn.value.trim();
      if (!name) { nameIn.focus(); return; }
      try {
        saved = (await post("/api/geqs/saved", { name, screen: s })).screens;
        nameIn.value = "";
        nameIn.placeholder = t(`“${name}” salva`, `“${name}” saved`);
      } catch (e) {
        showErrorIn(e);
      }
    }

    function showErrorIn(e: unknown) {
      if ((e as any)?.name === "AbortError") return;
      fill(res, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha no screening", "Screen failed")),
        el("div", {}, e instanceof Error ? e.message : String(e))));
      v.status({ source: m.source, badge: "error", badgeText: t("erro", "error") });
    }

    let seq = 0;
    async function run() {
      const my = ++seq;
      save(LAST, s);
      fill(res, el("div", { class: "muted gq-wait" }, t(`Consultando TradingView (${marketLabel(s.market)})…`, `Querying TradingView (${marketLabel(s.market)})…`)));
      try {
        const d = await post("/api/geqs/scan", { ...s, filters: s.filters.filter((c) => c.value.trim() !== "") }, {}, { signal: v.signal });
        if (my !== seq) return;
        lastRes = d;
        countEl.textContent = `${Number(d.total).toLocaleString()} ${t("AÇÕES", "STOCKS")}`;
        pageEl.textContent = `1-${d.rows.length} ${t("de", "of")} ${Number(d.total).toLocaleString()}`;
        const show = d.columns.filter((k: string) => k === "ticker" || k === "name" || s.columns.includes(k) || k === s.sort || s.filters.some((c) => c.field === k));
        const cols: Col<any>[] = show.map((k: string): Col<any> => {
          const f = fields.get(k);
          const numeric = !!f && f.kind !== "text" && f.kind !== "rating";
          return {
            key: k, label: label(k), num: numeric || f?.kind === "rating",
            fmt: (x, r) => (k === "ticker" ? el("span", { class: r.id ? "gq-tk" : "gq-tk muted" }, String(x ?? r.tv)) : fmt(f, x, r)),
            cls: (x) => (f?.kind === "rating" ? signClass(x) : f && SIGNED.test(k) ? signClass(x) : k === "name" ? "gq-nm" : ""),
            title: k === "ticker" ? (r) => `${r.tv}${r.id ? ` → ${r.id}` : t(" — sem id no PersonalBB (abre o TradingView)", " — no PersonalBB id (opens TradingView)")}` : undefined,
            raw: f?.kind === "rating" ? (r) => r.rating : undefined,
          };
        });
        const empty = (d.empty_fields as string[]).map(label);
        fill(res,
          d.rows.length ? table(d.rows, cols, { sortable: true, numbered: true, sec: (r) => r.id,
                                               onRow: (r) => (r.id ? v.run(`${r.id} DES`) : window.open(r.url, "_blank", "noopener")) })
            : el("div", { class: "empty" }, t("Nenhuma ação atende aos critérios", "No stock meets the criteria")),
          empty.length ? el("div", { class: "note" }, t(`Sem dados em todas as linhas: ${empty.join(", ")} — o TradingView pode ter renomeado o campo.`,
                                                         `No data on any row: ${empty.join(", ")} — TradingView may have renamed the field.`)) : null,
          el("div", { class: "note" }, t("Valor de mercado, receita e FCL em US$; preços na moeda da listagem. Rating técnico = Recommend.All do TradingView (médias + osciladores). Fonte não oficial — uso pessoal.",
                                         "Market cap, revenue and FCF in US$; prices in the listing currency. Technical rating = TradingView's Recommend.All (moving averages + oscillators). Unofficial source — personal use.")));
        v.setExport(() => tableExport(`geqs_${s.market}`, d.rows, cols));
        v.status({ source: `${d.source} (${t("não oficial", "unofficial")})`, ingested: d.ingested_at,
                   base: `${d.rows.length} / ${d.total} · ${marketLabel(s.market)}`, ...sourceBadge(d.source, d.ingested_at, 5, d.stale) });
      } catch (e) {
        if (my === seq) showErrorIn(e);
      }
    }

    paint();
    run();
    api("/api/geqs/saved", { signal: v.signal }).then((r) => { saved = r.screens ?? []; }, () => undefined);
  },
});
