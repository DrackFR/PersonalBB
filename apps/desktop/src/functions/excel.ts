// XL (alias EXCEL): Excel formula builder over the worker's /api/xl routes (BDP / BDH / BDS in the Bloomberg sense).
// Builds the same request in three forms: built-in WEBSERVICE, the PersonalBB.bas VBA add-in (PBDP/PBDH/PBDS) and
// Power Query, with copy buttons and a live preview of exactly the text Excel will receive.
import "./ai.css";
import { API_BASE, api } from "../api";
import { register } from "../command";
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";

// Panel-local styles (XL has no stylesheet of its own; the code blocks and section headings are ai.css' .ai-code /
// .ai-set-h, after reference 8). Tokens only.
function ensureStyle() {
  if (document.getElementById("xl-style")) return;
  document.head.append(el("style", { id: "xl-style" },
    ".xl-wrap { max-width: 1100px; padding: 0 16px 16px; }" +
    ".xl-form { padding: 10px 0 6px; } .xl-form input.xl-fld { min-width: 230px; } .xl-form input.xl-sec { width: 130px; } .xl-form input.xl-date { width: 100px; }" +
    ".xl-form select { max-width: 230px; } .xl-pick { display: flex; gap: 4px; }" +
    ".xl-desc { margin: 2px 0 6px; color: var(--text-muted); font-size: var(--fs-sm); line-height: 1.5; } .xl-desc b { color: var(--mnemonic); font-weight: 500; }" +
    ".xl-h span { margin-left: 8px; color: var(--text-muted); font-size: var(--fs-sm); text-decoration: none; display: inline-block; }" +
    ".xl-prev { padding: 6px 8px; border: 1px solid var(--border); border-radius: var(--r-sm); background: var(--bg-sunken); color: var(--text-primary);" +
    " font-family: var(--mono); overflow: auto; max-height: 280px; user-select: text; }" +
    ".xl-prev table { border-collapse: collapse; } .xl-prev td, .xl-prev th { padding: 0 14px 0 0; text-align: left; white-space: nowrap; }" +
    ".xl-prev th { color: var(--text-muted); font-weight: 400; } .xl-prev td.n { text-align: right; font-variant-numeric: tabular-nums; }" +
    ".xl-prev .xl-more { color: var(--text-muted); padding-top: 2px; }" +
    ".xl-big { display: inline-flex; align-items: baseline; gap: 6px; margin-right: 22px; color: var(--text-primary); font-size: var(--fs-lg); }" +
    " .xl-big small { color: var(--text-muted); font-size: var(--fs-xs); letter-spacing: var(--ls-caps); }" +
    ".xl-na { color: var(--down); }" +
    ".xl-steps { margin: 4px 0 4px 20px; padding: 0; color: var(--text-muted); font-size: var(--fs-sm); line-height: 1.6; } .xl-steps b { color: var(--text-primary); font-weight: 500; }" +
    ".xl-steps a { color: var(--accent); }"));
}

interface Fld {
  id: string; aliases: string[]; bdp: boolean; bdh: boolean; bds: boolean; kinds: string[]; markets: string; unit: string;
  name: string; name_en: string; flds: string; params: string[]; group: string; views?: string[];
}
interface Catalogue { items: Fld[]; total: number; base_url: string; unsupported: [string, string][] }
type Mode = "BDP" | "BDH" | "BDS";
type Lang = "en" | "pt";
interface Prefs { lang: Lang; dec: "." | "," }

const MODES: Mode[] = ["BDP", "BDH", "BDS"];
const PERS: [string, string, string][] = [["D", "diária", "daily"], ["W", "semanal", "weekly"], ["M", "mensal", "monthly"],
  ["Q", "trimestral", "quarterly"], ["Y", "anual", "yearly"]];
const TR_PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y", "MAX"];
const GLOBAL_BDS = new Set(["FOCUS_TABLE", "FOCUS_COPOM", "DI1_CURVE", "TD_CURVE"]);
const DEFAULT_FLD: Record<Mode, string> = { BDP: "PX_LAST", BDH: "PX_LAST", BDS: "DVD_HIST" };
const PREFS_KEY = "pbb.xl";

/** Excel function names and argument separator by display language (pt-BR uses ";"). */
const NAMES = {
  en: { ws: "WEBSERVICE", nv: "NUMBERVALUE", v: "VALUE", split: "TEXTSPLIT", ch: "CHAR", ife: "IFERROR", if: "IF", s: "," },
  pt: { ws: "SERVIÇOWEB", nv: "VALORNUMÉRICO", v: "VALOR", split: "DIVIDIRTEXTO", ch: "CARACT", ife: "SEERRO", if: "SE", s: ";" },
};

let catalogue: Promise<Catalogue> | null = null;
const getCatalogue = () => (catalogue ??= api<Catalogue>("/api/xl/flds?fmt=json").catch((e) => { catalogue = null; throw e; }));

/** Same classification as xl.classify (only used to pick fields and overrides here; the worker decides). */
function kindOf(sec: string): string {
  const s = sec.trim().toUpperCase();
  if (s.startsWith("FOCUS:")) return "foc";
  if (s.startsWith("ECO:")) return "eco";
  if (s.includes(":")) return "ser";
  if (s.startsWith("^")) return "idx";
  if (/\.US$|\sUS(\s+EQUITY)?$/.test(s)) return "us";
  if (/\.(CRYPTO|CR)$/.test(s) || /^[A-Z0-9]{2,6}-[A-Z]{3,4}$/.test(s)) return "cr";
  return "br";
}

/** Query-string value: percent-encoded, but ":" and "," stay readable (both are legal in a query). */
const enc = (s: string) => encodeURIComponent(s).replace(/%3A/gi, ":").replace(/%2C/gi, ",");
/** Excel string literal. */
const xs = (s: string) => `"${s.replace(/"/g, '""')}"`;
/** Power Query M string literal (same quoting rule as Excel). */
const mq = xs;
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const NUM = /^-?\d+(\.\d+)?$/;

function copyBtn(get: () => string) {
  return el("button", { class: "btn sm", title: t("Copiar para a área de transferência", "Copy to clipboard"),
    onclick: () => navigator.clipboard?.writeText(get()).then(() => toast(t("Copiado", "Copied")), () => toast(t("Não foi possível copiar", "Could not copy"))) },
  t("Copiar", "Copy"));
}

function codeRow(text: string) {
  const pre = el("pre", {}, text);
  return el("div", { class: "ai-code" }, pre, copyBtn(() => pre.textContent ?? ""));
}

register({
  name: "XL",
  title: ["Fórmulas para Excel", "Excel formulas"],
  needsSecurity: true,
  aliases: ["EXCEL"],
  tails: ["BDP", "BDH", "BDS"],
  usage: "<TICKER> XL [BDP|BDH|BDS] [CAMPO]",
  examples: ["PETR4 XL", "VALE3 XL BDH PX_LAST", "AAPL US XL", "PETR4 XL BDS DVD_HIST", "XL BDS ECO_WMA"],
  help: [
    "Gerador de fórmulas para levar dados do PersonalBB ao Excel para Windows, no estilo BDP/BDH/BDS: um valor, histórico com coluna de data (D/S/M/T/A) ou tabela (proventos, membros de índice, Focus, curva DI1, Tesouro, índices FIN). Mostra a mesma consulta em três formas, com botão de copiar: WEBSERVICE nativo (com VALORNUMÉRICO ou dec=, para Excel em português), as funções PBDP/PBDH/PBDS do suplemento VBA PersonalBB.bas (baixe aqui; importe com Alt+F11 → Arquivo → Importar e salve como .xlam) e Power Query (Dados → Da Web) com o código M pronto. A prévia mostra exatamente o texto que o Excel recebe. Ativos: tickers B3, AAPL US, BTC-USD, ^BVSP, séries macro (SGS:432, PTAX:USD) e Focus (FOCUS:IPCA). Só funciona no computador que roda o worker (127.0.0.1); nada muda nas configurações de segurança do Excel.",
    "Formula builder that brings PersonalBB data into Excel for Windows, BDP/BDH/BDS style: one value, history with a date column (D/W/M/Q/Y) or a table (distributions, index members, Focus, DI1 curve, Tesouro, FIN ratios). Shows the same request in three forms, each with a copy button: built-in WEBSERVICE (with NUMBERVALUE or dec=, for comma-decimal Excel), the PBDP/PBDH/PBDS functions of the PersonalBB.bas VBA add-in (download here; import with Alt+F11 → File → Import and save as .xlam) and Power Query (Data → From Web) with ready M code. The preview shows exactly the text Excel receives. Securities: B3 tickers, AAPL US, BTC-USD, ^BVSP, macro series (SGS:432, PTAX:USD) and Focus (FOCUS:IPCA). Works only on the computer running the worker (127.0.0.1); no Excel security setting is changed.",
  ],
  async render(v) {
    ensureStyle();
    loading(v, t("catálogo de campos do Excel", "Excel field catalogue"));
    let cat: Catalogue;
    try {
      cat = await getCatalogue();
    } catch (e) {
      showError(v, e);
      return;
    }
    if (v.signal.aborted) return;
    builder(v, cat);
  },
});

function builder(v: View, cat: Catalogue) {
  const byId = new Map(cat.items.map((f) => [f.id, f]));
  const alias = new Map(cat.items.flatMap((f) => f.aliases.map((a) => [a, f.id] as [string, string])));
  const resolve = (x: string) => byId.get(x) ?? byId.get(alias.get(x) ?? "");
  const prefs = load<Prefs>(PREFS_KEY, { lang: "pt", dec: "." });
  const tails = v.ctx.tails.map((x) => x.toUpperCase());

  // ---- state (initial values from the panel security and the command tails)
  const st = {
    mode: (tails.find((x) => MODES.includes(x as Mode)) as Mode | undefined) ?? "BDP",
    sec: tails.find((x) => x.includes(":")) ?? v.ctx.security ?? "PETR4",
    fld: "",
    start: "-1Y", end: "", per: "D", period: "1Y", doc: "DFP", ref: String(new Date().getFullYear()), base: "0",
  };
  const tailFld = tails.map(resolve).find(Boolean);
  if (tailFld) {
    st.fld = tailFld.id;
    if (!tails.some((x) => MODES.includes(x as Mode))) st.mode = tailFld.bdp ? "BDP" : tailFld.bdh ? "BDH" : "BDS";
  }
  if (!st.fld) st.fld = DEFAULT_FLD[st.mode];
  if (st.fld === "INDX_MEMBERS") st.sec = "IBOV";

  const fields = () => st.fld.split(",").map((x) => x.trim().toUpperCase()).filter(Boolean);
  const defs = () => fields().map(resolve).filter((f): f is Fld => !!f);
  const dataset = () => {
    const field = defs()[0];
    return st.mode === "BDS" && field?.views ? field : undefined;
  };
  const datasetParams = new Map<string, { query: string; view: string }>();
  const isGlobal = () => st.mode === "BDS" && (dataset() || GLOBAL_BDS.has(defs()[0]?.id ?? ""));
  const has = (p: string) => defs().some((f) => f.params.includes(p));

  /** The request path. csv: the Power Query URL (dot decimal); preview: what the panel shows (BDP with a header row). */
  function query(opts: { csv?: boolean; preview?: boolean } = {}): string {
    const q: [string, string][] = [];
    if (!isGlobal()) q.push(["sec", st.sec.trim().toUpperCase()]);
    q.push(["fld", fields().join(",")]);
    if (st.mode === "BDH") {
      q.push(["start", st.start.trim()]);
      if (st.end.trim()) q.push(["end", st.end.trim()]);
      if (st.per !== "D") q.push(["per", st.per]);
    }
    for (const [k, val] of overrides()) q.push([k, val]);
    if (opts.csv) q.push(["fmt", "csv"]);
    if ((opts.csv || opts.preview) && st.mode === "BDP") q.push(["hdr", "1"]);
    if (!opts.csv && !opts.preview && prefs.dec === ",") q.push(["dec", ","]);
    return `/api/xl/${st.mode.toLowerCase()}?` + q.filter(([, val]) => val !== "").map(([k, val]) => `${k}=${enc(val)}`).join("&");
  }
  function overrides(): [string, string][] {
    const out: [string, string][] = [];
    if (st.mode === "BDP" && has("period") && st.period !== "1Y") out.push(["period", st.period]);
    if (st.mode !== "BDS" && kindOf(st.sec) === "foc") {
      out.push(["ref", st.ref]);
      if (st.base !== "0") out.push(["base", st.base]);
    }
    if (st.mode === "BDS" && defs()[0]?.id === "FOCUS_COPOM" && st.base !== "0") out.push(["base", st.base]);
    if (has("doc") && st.doc !== "DFP") out.push(["doc", st.doc]);
    const field = dataset();
    const options = field && datasetParams.get(field.id);
    if (field && options) {
      for (const pair of options.query.split(/[&;]/)) {
        const i = pair.indexOf("=");
        const key = pair.slice(0, i).trim();
        const value = pair.slice(i + 1).trim();
        if (i > 0 && value && key !== "view" && field.params.includes(key)) out.push([key, value]);
      }
      if (options.view) out.push(["view", options.view]);
    }
    return out;
  }
  const overrideText = () => overrides().map(([k, val]) => `${k}=${val}`).join("&");

  // ---- toolbar: mode, Excel language, decimal separator, add-in download
  const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
    el("button", { class: `chip ${on ? "on" : ""}`, onclick, title }, label);
  const paintTool = () => v.tool.replaceChildren(
    ...MODES.map((m) => chip(m, st.mode === m, () => setMode(m), {
      BDP: t("Um valor (ou uma linha com vários campos)", "One value (or one row for several fields)"),
      BDH: t("Histórico com coluna de data", "History with a date column"),
      BDS: t("Tabela (proventos, membros, Focus, curvas…)", "Table (distributions, members, Focus, curves…)"),
    }[m])),
    el("span", { class: "tb-sep" }),
    chip("Excel EN", prefs.lang === "en", () => setPref({ lang: "en" }), t("Nomes de funções em inglês, separador ,", "English function names, , separator")),
    chip("Excel PT-BR", prefs.lang === "pt", () => setPref({ lang: "pt" }), t("Nomes em português (SERVIÇOWEB…), separador ;", "Portuguese names (SERVIÇOWEB…), ; separator")),
    el("span", { class: "tb-sep" }),
    chip(t("decimal .", "decimal ."), prefs.dec === ".", () => setPref({ dec: "." }), t("Worker escreve 52.91; a fórmula usa VALORNUMÉRICO(…;\".\") — vale em qualquer idioma", "Worker writes 52.91; the formula uses NUMBERVALUE(…,\".\") — works in any locale")),
    chip(t("decimal ,", "decimal ,"), prefs.dec === ",", () => setPref({ dec: "," }), t("dec=, : worker escreve 52,91 para VALOR()/-- num Excel com vírgula decimal", "dec=, : worker writes 52,91 for VALUE()/-- in a comma-decimal Excel")),
    el("span", { class: "tb-sep" }),
    el("a", { href: `${API_BASE}/api/xl/addin.bas`, download: "PersonalBB.bas", class: "btn sm",
              title: t("Módulo VBA com PBDP/PBDH/PBDS (porta deste worker já configurada)", "VBA module with PBDP/PBDH/PBDS (this worker's port already set)") },
       t("Baixar PersonalBB.bas", "Download PersonalBB.bas")),
  );
  const setPref = (p: Partial<Prefs>) => { Object.assign(prefs, p); save(PREFS_KEY, prefs); paintTool(); paintFormulas(); };
  function setMode(m: Mode) {
    const wasIndex = st.fld === "INDX_MEMBERS";
    st.mode = m;
    const ok = defs().filter((f) => f[m.toLowerCase() as "bdp" | "bdh" | "bds"]);
    st.fld = m === "BDS" ? (ok[0]?.id ?? DEFAULT_FLD.BDS) : (ok.map((f) => f.id).join(",") || DEFAULT_FLD[m]);
    if (st.fld === "INDX_MEMBERS") st.sec = "IBOV";
    else if (wasIndex && v.ctx.security) st.sec = v.ctx.security;
    paintTool();
    paintForm();
    refresh(true);
  }

  // ---- form
  const form = el("div", { class: "form xl-form" });
  const desc = el("div", { class: "xl-desc" });
  const prev = el("div", { class: "xl-prev" });
  const prevHead = el("div", { class: "ai-set-h xl-h" }, t("Prévia", "Preview"));
  const formulas = el("div");
  let previewText = "";

  const inp = (value: string, cls: string, title: string, onInput: (x: string) => void, placeholder = "") => {
    const i = el("input", { value, class: cls, title, placeholder, spellcheck: "false" }) as HTMLInputElement;
    i.addEventListener("input", () => { onInput(i.value); paintFormulas(); refresh(false); });
    i.addEventListener("keydown", (e) => { if (e.key === "Enter") refresh(true); });
    return i;
  };
  const sel = (opts: [string, string][], value: string, onChange: (x: string) => void, title = "") => {
    const s = el("select", { title }, opts.map(([val, label]) => el("option", { value: val, selected: val === value }, label))) as HTMLSelectElement;
    s.addEventListener("change", () => { onChange(s.value); paintFormulas(); refresh(true); });
    return s;
  };
  const label = (text: string, ...kids: Node[]) => el("label", {}, text, ...kids);

  function paintForm() {
    const kind = kindOf(st.sec);
    const key = st.mode.toLowerCase() as "bdp" | "bdh" | "bds";
    const usable = cat.items.filter((f) => f[key] && (f.kinds.includes("global") || f.kinds.includes(kind)));
    const groups = new Map<string, Fld[]>();
    for (const f of usable) groups.set(f.group, [...(groups.get(f.group) ?? []), f]);
    const picker = el("select", { title: t("Escolher campo (substitui)", "Pick a field (replaces)") },
      el("option", { value: "" }, t("— campos —", "— fields —")),
      ...[...groups.entries()].map(([g, fs]) => el("optgroup", { label: g },
        ...fs.map((f) => el("option", { value: f.id }, `${f.id} · ${t(f.name, f.name_en).split(" — ")[0]}`))))) as HTMLSelectElement;
    const fldInput = inp(st.fld, "xl-fld", t("Campos separados por vírgula (BDP/BDH)", "Comma-separated fields (BDP/BDH)"), (x) => {
      const before = dataset()?.id;
      st.fld = x.toUpperCase();
      paintDesc();
      if (dataset()?.id !== before) setTimeout(() => {
        paintForm();
        form.querySelector<HTMLInputElement>(".xl-fld")?.focus();
      }, 0);
    });
    picker.addEventListener("change", () => {
      if (!picker.value) return;
      if (picker.value === "INDX_MEMBERS") st.sec = "IBOV";
      else if (st.fld === "INDX_MEMBERS" && v.ctx.security) st.sec = v.ctx.security;
      st.fld = picker.value;
      paintForm();
      refresh(true);
    });
    const add = st.mode !== "BDS" ? el("button", { class: "btn", title: t("Acrescentar o campo escolhido", "Append the picked field"), onclick: () => {
      if (!picker.value || fields().includes(picker.value)) return;
      st.fld = [...fields(), picker.value].join(",");
      paintForm();
      refresh(true);
    } }, "+") : null;
    const secInput = inp(st.sec, "xl-sec", t("PETR4, AAPL US, BTC-USD, ^BVSP, SGS:432, PTAX:USD, FOCUS:IPCA; INDX_MEMBERS: IBOV, SMLL…",
      "PETR4, AAPL US, BTC-USD, ^BVSP, SGS:432, PTAX:USD, FOCUS:IPCA; INDX_MEMBERS: IBOV, SMLL…"), (x) => {
      const before = kindOf(st.sec);
      st.sec = x;
      if (kindOf(x) !== before) setTimeout(() => { paintForm(); (form.querySelector(".xl-sec") as HTMLInputElement | null)?.focus(); }, 0);
    });
    const kids: Node[] = [];
    if (!isGlobal()) kids.push(label(st.fld === "INDX_MEMBERS" ? t("Índice", "Index") : t("Ativo", "Security"), secInput));
    kids.push(label(t("Campo(s)", "Field(s)"), el("span", { class: "xl-pick" }, fldInput, picker, add)));
    const field = dataset();
    if (field?.views) {
      const options = datasetParams.get(field.id) ?? { query: "", view: "" };
      datasetParams.set(field.id, options);
      const keys = field.params.filter((key) => key !== "view");
      if (keys.length) {
        const hint = keys.join(", ");
        const example = field.id === "ECO_WMA" ? "ds=BR.IPCA&tr=yoy" : keys.map((key) => `${key}=…`).slice(0, 2).join("&");
        kids.push(label(t("Parâmetros", "Parameters"), inp(options.query, "xl-fld", hint, (x) => { options.query = x; }, example)));
      }
      if (field.views.length > 1) kids.push(label(t("Tabela", "Table"),
        sel(field.views.map((view, i) => [i ? view : "", view]), options.view, (view) => { options.view = view; })));
    }
    if (st.mode === "BDH") {
      kids.push(label(t("Início", "Start"), inp(st.start, "xl-date", t("2024-01-01, 20240101, -1Y, -6M, -30D, YTD", "2024-01-01, 20240101, -1Y, -6M, -30D, YTD"), (x) => { st.start = x; }, "-1Y")));
      kids.push(label(t("Fim", "End"), inp(st.end, "xl-date", t("vazio = hoje", "empty = today"), (x) => { st.end = x; }, t("hoje", "today"))));
      kids.push(label(t("Periodicidade", "Period"), sel(PERS.map(([k, pt, en]) => [k, `${k} · ${t(pt, en)}`]), st.per, (x) => { st.per = x; })));
    }
    if (st.mode === "BDP" && has("period")) kids.push(label(t("Janela (period)", "Window (period)"), sel(TR_PERIODS.map((p) => [p, p]), st.period, (x) => { st.period = x; })));
    if (has("doc")) kids.push(label("doc", sel([["DFP", t("DFP · anual", "DFP · annual")], ["ITR", t("ITR · trimestral", "ITR · quarterly")]], st.doc, (x) => { st.doc = x; })));
    if (st.mode !== "BDS" && kindOf(st.sec) === "foc") {
      kids.push(label(t("Ano (ref)", "Year (ref)"), inp(st.ref, "xl-date", t("Ano de referência da expectativa", "Reference year of the expectation"), (x) => { st.ref = x.trim(); })));
    }
    if ((st.mode !== "BDS" && kindOf(st.sec) === "foc") || defs()[0]?.id === "FOCUS_COPOM") {
      kids.push(label(t("Base", "Base"), sel([["0", t("0 · 30 dias", "0 · 30 days")], ["1", t("1 · 5 dias úteis", "1 · 5 business days")]], st.base, (x) => { st.base = x; })));
    }
    kids.push(el("button", { class: "btn primary", onclick: () => refresh(true) }, t("Atualizar prévia", "Refresh preview")));
    fill(form, ...kids);
    paintDesc();
    paintFormulas();
  }

  function paintDesc() {
    const ds = defs();
    const unknown = fields().filter((x) => !resolve(x));
    fill(desc,
      ...ds.map((f) => el("div", {}, el("b", {}, f.id), ` ${t(f.name, f.name_en)} · ${f.unit} · ${f.markets}`,
        f.aliases.length ? el("span", {}, ` · ${t("aliases", "aliases")}: ${f.aliases.join(", ")}`) : null)),
      unknown.length ? el("div", { class: "xl-na" }, `${t("Campo desconhecido", "Unknown field")}: ${unknown.join(", ")}`) : null);
  }

  // ---- formulas
  function paintFormulas() {
    const N = NAMES[prefs.lang];
    const S = N.s;
    const url = cat.base_url + query();
    const ws = `${N.ws}(${xs(url)})`;
    // NUMBERVALUE("") is 0, so empty cells (missing data) are kept empty instead of turning into zeros.
    const conv = (x: string) => (prefs.dec === "," ? `${N.ife}(--${x}${S}${x})`
      : `${N.if}(${x}=""${S}""${S}${N.ife}(${N.nv}(${x}${S}"."${S}",")${S}${x}))`);
    const isText = defs().length === 1 && defs()[0].unit.startsWith("texto");
    let wsFormula: string;
    if (st.mode === "BDP" && fields().length <= 1) {
      wsFormula = isText ? `=${ws}` : prefs.dec === "," ? `=${N.v}(${ws})` : `=${N.nv}(${ws}${S}"."${S}",")`;
    } else {
      const split = st.mode === "BDP" ? `${N.split}(${ws}${S}${N.ch}(9))` : `${N.split}(${ws}${S}${N.ch}(9)${S}${N.ch}(10))`;
      wsFormula = `=LET(t${S}${split}${S}${conv("t")})`;
    }
    const ov = overrideText();
    const sec = dataset() ? "ECO" : isGlobal() ? "" : st.sec.trim().toUpperCase();
    const fld = fields().join(",");
    let vba: string;
    if (st.mode === "BDP") vba = `=PBDP(${xs(sec)}${S}${xs(fld)}${ov ? S + xs(ov) : ""})`;
    else if (st.mode === "BDH") {
      vba = `=PBDH(${xs(sec)}${S}${xs(fld)}${S}${xs(st.start.trim())}${S}${st.end.trim() ? xs(st.end.trim()) : ""}${S}${xs(st.per)}`
        + `${ov ? `${S}1${S}${xs(ov)}` : ""})`;
    } else vba = `=PBDS(${xs(sec)}${S}${xs(fld)}${ov ? `${S}1${S}${xs(ov)}` : ""})`;
    const csvUrl = cat.base_url + query({ csv: true });
    fill(formulas,
      el("div", { class: "ai-set-h xl-h" }, t("1 · WEBSERVICE nativo", "1 · Built-in WEBSERVICE"),
        el("span", {}, t("Excel 2013+ para Windows, sem suplemento", "Excel 2013+ for Windows, no add-in"))),
      codeRow(wsFormula),
      el("div", { class: "xl-desc" }, st.mode === "BDP" && fields().length <= 1
        ? t("Recalcule com Ctrl+Alt+F9. Datas voltam como número de série: formate a célula como data.",
            "Recalculate with Ctrl+Alt+F9. Dates come back as serial numbers: format the cell as a date.")
        : t(`${N.split}/LET exigem Excel 365 (a tabela se espalha). Resposta limitada a 32 767 caracteres (≈1 500 linhas diárias): use W/M ou Power Query para mais. Formate a coluna de datas como data.`,
            `${N.split}/LET need Excel 365 (the table spills). Responses are limited to 32,767 characters (≈1,500 daily rows): use W/M or Power Query for more. Format the date column as a date.`)),
      el("div", { class: "ai-set-h xl-h" }, t("2 · Suplemento VBA", "2 · VBA add-in"), el("span", {}, "PBDP · PBDH · PBDS · PBFLDS")),
      codeRow(vba),
      el("ol", { class: "xl-steps" },
        el("li", {}, el("a", { href: `${API_BASE}/api/xl/addin.bas`, download: "PersonalBB.bas" }, t("Baixe PersonalBB.bas", "Download PersonalBB.bas")),
          t(" (já aponta para a porta deste worker).", " (already points at this worker's port).")),
        el("li", {}, t("No Excel: ", "In Excel: "), el("b", {}, "Alt+F11"), t(" → Arquivo → Importar arquivo… → PersonalBB.bas.", " → File → Import File… → PersonalBB.bas.")),
        el("li", {}, t("Arquivo → Salvar como → ", "File → Save As → "), el("b", {}, t("Suplemento do Excel (*.xlam)", "Excel Add-in (*.xlam)")),
          t("; depois Arquivo → Opções → Suplementos → Ir… e marque PersonalBB.", "; then File → Options → Add-ins → Go… and tick PersonalBB.")),
        el("li", {}, t("Tabelas se espalham no Excel 365; em versões antigas selecione a área e confirme com Ctrl+Shift+Enter. Macro PBRefresh (Alt+F8) limpa o cache de 60 s.",
          "Tables spill in Excel 365; in older versions select the range and confirm with Ctrl+Shift+Enter. Macro PBRefresh (Alt+F8) clears the 60 s cache."))),
      el("div", { class: "ai-set-h xl-h" }, t("3 · Power Query", "3 · Power Query"), el("span", {}, t("Dados → Obter dados → Da Web (escolha Anônimo)", "Data → Get Data → From Web (choose Anonymous)"))),
      codeRow(csvUrl),
      codeRow(mCode(csvUrl)),
      el("div", { class: "xl-desc" }, t("Ou Dados → Obter dados → Consulta nula → Editor avançado e cole o código M. A cultura \"en-US\" lê o ponto decimal em qualquer Windows.",
        "Or Data → Get Data → Blank Query → Advanced Editor and paste the M code. The \"en-US\" culture reads the dot decimal on any Windows.")),
      el("div", { class: "ai-set-h xl-h" }, t("Não suportado", "Not supported")),
      el("ul", { class: "xl-steps" }, ...cat.unsupported.map(([pt, en]) => el("li", {}, t(pt, en)))),
    );
  }

  /** M code with column types read from the preview (ISO dates → date, numbers → number, else text). */
  function mCode(csvUrl: string): string {
    const rows = previewText.startsWith("#N/A") ? [] : previewText.split("\n").map((l) => l.split("\t"));
    const head = rows.length > 1 ? rows[0] : st.mode === "BDS" ? [] : [...(st.mode === "BDH" ? ["date"] : []), ...fields()];
    const typeOf = (j: number) => {
      const vals = rows.slice(1).map((r) => r[j] ?? "").filter((x) => x !== "");
      if (!vals.length) return head[j] === "date" ? "type date" : "type number";
      if (vals.every((x) => ISO.test(x))) return "type date";
      if (vals.every((x) => NUM.test(x))) return "type number";
      return "type text";
    };
    const types = head.map((c, j) => `{${mq(c)}, ${typeOf(j)}}`).join(", ");
    return [
      "let",
      `    Fonte = Csv.Document(Web.Contents(${mq(csvUrl)}), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),`,
      "    Tabela = Table.PromoteHeaders(Fonte, [PromoteAllScalars = true])" + (types ? "," : ""),
      ...(types ? [`    Tipos = Table.TransformColumnTypes(Tabela, {${types}}, "en-US")`] : []),
      "in",
      types ? "    Tipos" : "    Tabela",
    ].join("\n");
  }

  // ---- live preview (the exact text Excel gets, with a header row)
  let timer: number | undefined;
  let inflight: AbortController | null = null;
  v.onDispose(() => { clearTimeout(timer); inflight?.abort(); });
  function refresh(now: boolean) {
    clearTimeout(timer);
    timer = window.setTimeout(runPreview, now ? 0 : 500);
  }
  async function runPreview() {
    if (!fields().length || (!isGlobal() && !st.sec.trim())) return;
    inflight?.abort();
    const ctl = new AbortController();
    inflight = ctl;
    v.signal.addEventListener("abort", () => ctl.abort(), { once: true });
    const path = query({ preview: true });
    prev.replaceChildren(el("span", { class: "muted" }, t("consultando…", "fetching…")));
    const t0 = performance.now();
    try {
      const res = await fetch(API_BASE + path, { signal: ctl.signal });
      const text = await res.text();
      if (ctl.signal.aborted) return;
      previewText = res.ok ? text : `#N/A HTTP ${res.status}: ${text.slice(0, 200)}`;
      showPreview(previewText, Math.round(performance.now() - t0));
      paintFormulas(); // Power Query column types follow the preview
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
      previewText = "";
      prev.replaceChildren(el("div", { class: "xl-na" }, t("Worker indisponível", "Worker unavailable"), ` — ${(e as Error)?.message ?? e}`));
      v.status({ badge: "error", badgeText: t("erro", "error") });
    }
  }

  function showPreview(text: string, ms: number) {
    const ok = !text.startsWith("#N/A");
    const lines = text.split("\n").map((l) => l.split("\t"));
    if (!ok) {
      prev.replaceChildren(el("div", { class: "xl-na" }, text));
    } else if (st.mode === "BDP" && lines.length === 2) {
      prev.replaceChildren(...lines[0].map((h, j) => el("span", { class: "xl-big" }, el("small", {}, h),
        el("span", { class: (lines[1][j] ?? "").startsWith("#N/A") ? "xl-na" : "" }, lines[1][j] ?? ""))));
    } else {
      const max = 15;
      const body = lines.slice(1, max + 1);
      fill(prev,
        el("table", {},
          el("tr", {}, ...lines[0].map((h) => el("th", {}, h))),
          ...body.map((r) => el("tr", {}, ...r.map((c) => el("td", { class: NUM.test(c) ? "n" : "" }, c))))),
        lines.length - 1 > max ? el("div", { class: "xl-more" }, t(`… ${lines.length - 1} linhas no total`, `… ${lines.length - 1} rows in total`)) : null);
    }
    prevHead.replaceChildren(t("Prévia", "Preview"), el("span", {},
      `${ok ? (st.mode === "BDP" ? "" : `${Math.max(0, lines.length - 1)} ${t("linhas", "rows")} · `) : ""}${text.length} ${t("caracteres", "characters")} · ${ms} ms`));
    v.setExport(() => ({ name: `xl_${st.mode.toLowerCase()}_${(isGlobal() ? fields()[0] : st.sec).replace(/[^A-Za-z0-9]+/g, "_")}`,
      header: ok ? lines[0] : ["erro"], rows: ok ? lines.slice(1) : [[text]] }));
    v.status({ source: t("worker local · /api/xl", "local worker · /api/xl"), base: cat.base_url,
      badge: ok ? "fresh" : "error", badgeText: ok ? st.mode : "#N/A" });
  }

  v.subtitle(t("BDP · BDH · BDS no Excel", "BDP · BDH · BDS in Excel"));
  paintTool();
  fill(v.body, el("div", { class: "xl-wrap" }, form, desc, prevHead, prev, formulas));
  paintForm();
  refresh(true);
}
