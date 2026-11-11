// TSCR — technical-condition screen (worker: techscreen.py, GET /api/tscr and /api/tscr/conditions). Over a W list,
// typed tickers or the members of a B3 index: "crossed the 200-day average", "broke out to a new high", "RSI left
// oversold", "abnormal volume", golden/death cross, gaps… with AND/OR and an as-of date (only data up to it). Each
// result says yes / no / — (not enough data, with the reason), the session the event happened and the values that
// show it. Matches become a W list or SALT alerts. Every choice is a tail token, so the panel keeps it:
//   TSCR [IBOV|IBRA|SMLL|<index>|@<W list>|<tickers…>] [<condition>…] [AND|OR] [AAAA-MM-DD] [HITS]
// <condition> = a preset (MA200, BRK52, RSI, VOLX, BRK20, GOLDEN, DEATH, MA200DN, LOW52, RSIOB, ABOVE200, GAP) or a
// token CODE:param:… (XA:CLOSE:SMA200:5, HIGH:252:CLOSE:1, RSIUP:14:30:5, VOL:20:2:1 — catalogue from the worker).
import "./xscr.css";
import "./tscr.css";
import { api, post, qs } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, kvStrip, menuAct, numberKeys, pageTabs, redBar } from "../screen";
import { load } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, toast, type Col } from "../ui";
import { createWatchList, mainListName, resolveListId, watchListTickers } from "./launchpad";

// ---------------------------------------------------------------- catalogue (worker)

interface Param { key: string; type: "line" | "int" | "num" | "enum"; default: string | number; pt: string; en: string;
                  min: number | null; max: number | null; choices: string[] | null }
interface CondDef { code: string; kind: string; event: boolean; pt: string; en: string; params: Param[]; help: { pt: string; en: string } }
interface Preset { key: string; token: string; pt: string; en: string; label: { pt: string; en: string } }
interface Catalogue { conditions: CondDef[]; presets: Preset[]; headline: string[]; max_conditions: number; max_tickers: number }

let catalogue: Promise<Catalogue> | null = null;
const getCatalogue = () => (catalogue ??= api<Catalogue>("/api/tscr/conditions").catch((e) => { catalogue = null; throw e; }));

// ---------------------------------------------------------------- tails

const INDEXES = ["IBOV", "IBRA", "SMLL", "IBXX", "IBXL", "MLCX", "IDIV", "IVBX", "IGCX", "IGCT", "IGNM", "ITAG", "ICO2", "ISEE",
  "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB", "IFIX", "AGFS", "BDRX"];
const MENU_INDEXES: [code: string, pt: string, en: string][] = [
  ["IBOV", "Ibovespa", "Ibovespa"], ["IBRA", "IBrA (Brasil Amplo)", "IBrA (Brazil Broad)"], ["IBXX", "IBrX 100", "IBrX 100"],
  ["IBXL", "IBrX 50", "IBrX 50"], ["SMLL", "Small Cap", "Small Cap"], ["MLCX", "MidLarge Cap", "MidLarge Cap"],
  ["IDIV", "Dividendos", "Dividends"], ["IFIX", "Fundos imobiliários", "Real-estate funds"],
];
const PRESET_KEYS = ["MA200", "BRK52", "RSI", "VOLX", "BRK20", "GOLDEN", "DEATH", "MA200DN", "LOW52", "RSIOB", "ABOVE200", "GAP"];
const CODES = ["XA", "XB", "ABOVE", "BELOW", "HIGH", "LOW", "RSIUP", "RSIDN", "VOL", "VOLZ", "GAPUP", "GAPDN"];
const DEFAULT_CONDS = ["MA200", "BRK52", "RSI", "VOLX"];
const B3 = /^[A-Z]{4}\d{1,2}[A-Z]?$/;
const ID = /^[A-Z0-9][A-Z0-9-]{0,24}\.(US|CRYPTO)$/;
const DAY = /^(?:ASOF=)?(\d{4}-\d{2}-\d{2})$/;
const isCond = (x: string) => x.includes(":") || PRESET_KEYS.includes(x) || CODES.includes(x);

interface Parsed { index: string; list: string | null; tickers: string[]; conds: string[]; logic: "AND" | "OR"; asof: string | null; hits: boolean }

function parseTails(tails: string[]): Parsed {
  const tk = tails.map((x) => x.toUpperCase());
  const at = tk.find((x) => x.startsWith("@"));
  const conds = tk.filter((x) => !x.startsWith("@") && isCond(x));
  const logic = tk.includes("AND") ? "AND" : tk.includes("OR") ? "OR" : (conds.length ? "AND" : "OR");
  const asof = tk.map((x) => DAY.exec(x)?.[1]).find(Boolean) ?? null;
  const typed = tk.filter((x) => !isCond(x) && (B3.test(x) || ID.test(x)));
  return {
    index: tk.find((x) => INDEXES.includes(x)) ?? "IBOV",
    list: at ? at.slice(1) : null,
    tickers: at ? [] : typed,
    conds: conds.length ? conds : DEFAULT_CONDS,
    logic, asof, hits: tk.includes("HITS"),
  };
}

const toTails = (p: Parsed) => [
  ...(p.list != null ? [`@${p.list}`] : p.tickers.length ? p.tickers : [p.index]),
  ...p.conds, p.logic, ...(p.asof ? [p.asof] : []), ...(p.hits ? ["HITS"] : [])];

/** The W lists by name (main list first), read from the W function's own storage. */
function wLists(): string[] {
  const named = Object.keys(load<Record<string, string[]>>("pbb.lists", {}));
  return [mainListName(), ...named.filter((n) => n !== mainListName())];
}

// ---------------------------------------------------------------- formatting

type N = number | null | undefined;
interface Val { pt: string; en: string; v: N; fmt: "px" | "pct" | "int" | "x" | "num" }
interface CondRes { id: string; matched: boolean | null; date: string | null; values: Val[]; reason: { pt: string; en: string } | null;
                   missing: string[]; short_history: boolean; holds: boolean | null }
interface Row { ticker: string; name: string | null; matched?: boolean | null; date?: string | null; bar_date?: string; close?: number;
                sessions?: number; partial?: boolean; missing?: string[]; gaps?: string[]; reverted?: boolean; conds?: CondRes[];
                provisional?: boolean; stale?: boolean; raw_units?: boolean; source?: string; warnings?: string[];
                error?: { pt: string; en: string } }

const fmtVal = (x: Val) => {
  if (x.v == null) return "—";
  switch (x.fmt) {
    case "pct": return `${x.v > 0 ? "+" : ""}${num(x.v * 100, 2)}%`;
    case "int": return big(x.v, 1);
    case "x": return `${num(x.v, 2)}×`;
    case "num": return num(x.v, 1);
    default: return num(x.v, 2);
  }
};
const valsText = (vs: Val[]) => vs.map((x) => `${t(x.pt, x.en)} ${fmtVal(x)}`).join(" · ");
const yesNo = (m: boolean | null | undefined) => (m === true ? t("Sim", "Yes") : m === false ? t("Não", "No") : "—");
const ynCls = (m: boolean | null | undefined) => (m === true ? "tscr-yes scr-up" : m === false ? "tscr-no" : "tscr-unk");

const REVERTED = () => t("revertido: o evento aconteceu, mas o estado já não vale no pregão de referência",
                         "reverted: the event happened, but its state no longer holds on the as-of session");

/** One condition's cell: ✓ + event date (↩ when it has since reversed) / ✗ / — ; the tooltip carries the values or
 *  the reason. */
function condCell(c: CondRes | undefined) {
  if (!c) return "—";
  const rev = c.matched === true && c.holds === false;
  const tip = c.matched == null ? `${c.reason ? t(c.reason.pt, c.reason.en) : ""}\n${valsText(c.values)}`
    : `${valsText(c.values)}${rev ? `\n${REVERTED()}` : ""}`;
  const text = c.matched === true ? `✓ ${c.date ? date(c.date) : ""}${rev ? " ↩" : ""}` : c.matched === false ? "✗" : "—";
  return el("span", { class: rev ? "tscr-rev" : ynCls(c.matched), title: tip.trim() }, text);
}

/** The values behind a result: of the conditions that hold (all of them when none does). */
function justify(r: Row) {
  const cs = r.conds ?? [];
  const shown = cs.filter((c) => c.matched === true);
  return (shown.length ? shown : cs).map((c) =>
    c.matched === null && c.reason ? t(c.reason.pt, c.reason.en) : valsText(c.values)).filter(Boolean).join("  |  ");
}

function flags(r: Row): string {
  return [r.provisional ? t("parcial", "partial") : "", r.stale ? t("defasado", "stale") : "",
          r.partial ? t("incompleto", "incomplete") : "", r.matched === true && r.reverted ? t("revertido", "reverted") : "",
          r.raw_units ? t("bruto", "raw") : "", r.warnings?.length ? t("aviso", "warning") : ""].filter(Boolean).join(" ");
}

/** Tooltip of the flags cell: what is missing, the skipped sessions, the provider's warnings. */
function flagsTip(r: Row): string | undefined {
  const out = [
    r.partial && r.missing?.length ? t(`Faltando: ${r.missing.join(", ")}`, `Missing: ${r.missing.join(", ")}`) : "",
    r.gaps?.length ? t(`Pregões sem fechamento ignorados: ${r.gaps.join(", ")}`, `Sessions without a close skipped: ${r.gaps.join(", ")}`) : "",
    r.matched === true && r.reverted ? REVERTED() : "",
    r.raw_units ? t("Barras do COTAHIST sem ajuste de desdobramentos: um desdobramento aparece como gap, nova mínima ou cruzamento",
                    "COTAHIST bars not restated for splits: a split looks like a gap, a new low or a cross") : "",
    ...(r.warnings ?? []),
  ].filter(Boolean);
  return out.length ? out.join("\n") : undefined;
}

// ---------------------------------------------------------------- condition builder

function condLabel(cat: Catalogue, token: string): string {
  const pr = cat.presets.find((p) => p.key === token);
  if (pr) return t(pr.pt, pr.en);
  const def = cat.conditions.find((c) => c.code === token.split(":")[0]);
  return def ? `${t(def.pt, def.en)} ${token.split(":").slice(1).join(":")}`.trim() : token;
}

/** Inline editor of one condition's parameters; `done(token | null)` (null = remove). */
function editor(cat: Catalogue, token: string, label: { pt: string; en: string } | undefined, done: (tok: string | null) => void, cancel: () => void) {
  const pr = cat.presets.find((p) => p.key === token);
  const full = pr ? pr.token : token;
  const [code, ...vals] = full.split(":");
  const def = cat.conditions.find((c) => c.code === code);
  if (!def) return el("div", { class: "tscr-ed" }, t(`Condição desconhecida: ${token}`, `Unknown condition: ${token}`));
  const lines = def.params.filter((p) => p.type === "line").length;
  const given = lines === 2 && vals.length && !/^(CLOSE|SMA\d+|EMA\d+)$/.test(vals[1] ?? "") && /^(CLOSE|SMA\d+|EMA\d+)$/.test(vals[0]) ? ["CLOSE", ...vals] : vals;
  const inputs = def.params.map((p, i) => {
    const value = String(given[i] ?? p.default);
    if (p.type === "enum") {
      return el("select", { class: "field", "data-k": p.key }, ...(p.choices ?? []).map((c) => el("option", { value: c, selected: c === value }, c)));
    }
    if (p.type === "line") {
      return el("input", { class: "field tscr-line", "data-k": p.key, value, list: "tscr-lines", spellcheck: "false",
                           title: t("CLOSE, SMAn ou EMAn (n de 2 a 400)", "CLOSE, SMAn or EMAn (n from 2 to 400)") });
    }
    return el("input", { class: "field tscr-num", "data-k": p.key, type: "number", value, min: p.min ?? undefined, max: p.max ?? undefined,
                         step: p.type === "int" ? 1 : "any" });
  }) as (HTMLInputElement | HTMLSelectElement)[];
  const apply = () => done([code, ...inputs.map((x) => x.value.trim().toUpperCase())].join(":"));
  const node = el("div", { class: "tscr-ed" },
    el("span", { class: "tscr-edt" }, t(def.pt, def.en)),
    el("datalist", { id: "tscr-lines" }, ...["CLOSE", "SMA20", "SMA50", "SMA100", "SMA200", "EMA9", "EMA21", "EMA50", "EMA200"].map((x) => el("option", { value: x }))),
    ...def.params.map((p, i) => el("label", { class: "tscr-lab" }, el("span", { class: "tscr-k" }, t(p.pt, p.en)), inputs[i])),
    el("button", { class: "btn sm primary", onclick: apply }, t("Aplicar", "Apply")),
    el("button", { class: "btn sm", onclick: () => done(null) }, t("Remover", "Remove")),
    el("button", { class: "btn sm", onclick: cancel }, t("Cancelar", "Cancel")),
    el("span", { class: "tscr-help" }, label ? `${t(label.pt, label.en)} — ` : "", t(def.help.pt, def.help.en)));
  node.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") { e.preventDefault(); apply(); } });
  return node;
}

// ---------------------------------------------------------------- actions

/** A SALT rule for one security when SALT can express the screen natively (a single volume / 52-week condition);
 *  otherwise a technical rule (kind "tech") that SALT evaluates through techscreen.evaluate_rule. */
function saltRule(spec: string, ticker: string): Record<string, unknown> {
  const toks = spec.split(" ").filter(Boolean);
  const conds = toks.filter((x) => x !== "AND" && x !== "OR");
  const note = `TSCR ${conds.join(" ")}`.slice(0, 200);
  if (conds.length === 1) {
    const [code, ...p] = conds[0].split(":");
    if (code === "VOL" && p[0] === "20" && Number(p[1]) > 1) return { kind: "volume", ticker, value: Number(p[1]), note };
    if ((code === "HIGH" || code === "LOW") && p[0] === "252" && p[1] === "CLOSE") {
      return { kind: code === "HIGH" ? "high52" : "low52", ticker, dir: "within", value: 0, note };
    }
  }
  return { kind: "tech", ticker, words: spec, note };
}

async function createAlerts(spec: string, tickers: string[]) {
  if (!tickers.length) { toast(t("Nenhum ativo atende às condições.", "No security meets the conditions.")); return; }
  const native = saltRule(spec, tickers[0]).kind !== "tech";
  const list = tickers.slice(0, 12).join(", ") + (tickers.length > 12 ? "…" : "");
  if (!confirm(t(`Criar ${tickers.length} alerta(s) SALT${native ? "" : " técnico(s)"} (${spec}) para ${list}?`,
                 `Create ${tickers.length} SALT${native ? "" : " technical"} alert(s) (${spec}) for ${list}?`))) return;
  let ok = 0;
  const failed: string[] = [];
  for (const tk of tickers) {
    try {
      await post("/api/salt/rules", { op: "create", rule: saltRule(spec, tk) });
      ok++;
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (!ok && /tipo deve ser um de|kind must be one of/.test(msg)) {
        toast(t("O SALT desta versão ainda não aceita regras técnicas (cruzamentos, IFR, gaps) — só volume e máxima/mínima de 52 semanas.",
                "This version's SALT does not take technical rules yet (crosses, RSI, gaps) — only volume and 52-week high/low."), 7000);
        return;
      }
      failed.push(`${tk}: ${msg}`);
      if (/limite de|at most/.test(msg)) break;
    }
  }
  toast(failed.length
    ? t(`${ok} alerta(s) criado(s); falharam: ${failed.slice(0, 3).join(" · ")}`, `${ok} alert(s) created; failed: ${failed.slice(0, 3).join(" · ")}`)
    : t(`${ok} alerta(s) criado(s) no SALT.`, `${ok} alert(s) created in SALT.`), 6000);
}

function saveAsList(v: View, tickers: string[]) {
  if (!tickers.length) { toast(t("Nenhum ativo atende às condições.", "No security meets the conditions.")); return; }
  const raw = prompt(t(`Nome da nova lista do W (${tickers.length} ativos):`, `Name of the new W list (${tickers.length} securities):`),
                     `TSCR${new Date().toISOString().slice(5, 10).replace("-", "")}`);
  if (raw == null) return;
  // Created through W's own helper (its naming rules and storage) and opened as '@NAME' only: 'W @NAME T1 T2 …' would
  // leave the tickers in the panel's saved tails, which W re-saves on every render, overwriting later edits.
  const { id: name, error } = createWatchList(raw, tickers);
  if (!name) { toast(`${error ?? ""} — ${t("escolha outro nome.", "pick another name.")}`); return; }
  const n = watchListTickers(name).length;
  toast(t(`Lista ${name} criada no W com ${n} ativo(s).`, `List ${name} created in W with ${n} security(ies).`));
  if (v.newTab) v.newTab({ fn: "W", tails: [`@${name}`] }, name);
  else v.run(`W @${name}`);
}

// ---------------------------------------------------------------- pages

function resultsPage(v: View, d: any, p: Parsed): HTMLElement {
  const conds = d.conditions as { id: string; label: { pt: string; en: string } }[];
  const all = d.rows as Row[];
  const rows = p.hits ? all.filter((r) => r.matched === true) : all;
  const cols: Col<Row>[] = [
    { key: "ticker", label: "Ticker", width: "78px" },
    { key: "name", label: t("Nome", "Name"), fmt: (x) => el("span", { class: "tscr-name" }, x ?? "") },
    { key: "matched", label: t("Sinal", "Signal"), width: "58px", raw: (r) => (r.matched === true ? 2 : r.matched == null ? 1 : 0),
      fmt: (x, r) => (r.error ? el("span", { class: "tscr-unk", title: t(r.error.pt, r.error.en) }, t("erro", "error")) : el("span", { class: ynCls(x) }, yesNo(x))),
      headTitle: t(`Combinação ${d.logic === "or" ? "OU" : "E"} das condições; — = sem dados para decidir`, `Conditions combined with ${d.logic.toUpperCase()}; — = not enough data to decide`) },
    { key: "date", label: t("Evento", "Event"), width: "84px", fmt: (x) => (x ? date(x) : "—"),
      headTitle: t("Pregão em que a combinação passou a valer (o evento mais recente)", "Session the combination came true (the latest event)") },
    { key: "close", label: t("Último", "Last"), num: true, width: "72px", fmt: (x) => (x == null ? "—" : num(x, 2)) },
    ...conds.map((c, i): Col<Row> => ({
      key: `c${i}`, label: `C${i + 1}`, width: "92px", headTitle: t(c.label.pt, c.label.en),
      raw: (r) => { const m = r.conds?.[i]?.matched; return m === true ? 2 : m == null ? 1 : 0; },
      fmt: (_x, r) => condCell(r.conds?.[i]),
    })),
    { key: "why", label: t("Valores / motivo", "Values / reason"), fmt: (_x, r) => (r.error ? t(r.error.pt, r.error.en) : justify(r)) },
    { key: "flags", label: t("Obs.", "Flags"), width: "86px", fmt: (_x, r) => flags(r), title: flagsTip,
      headTitle: t("parcial = barra de hoje antes do fechamento; defasado = sem barra no último pregão; incompleto = alguma condição sem dados ou pregão sem fechamento na janela; revertido = o evento aconteceu mas já não vale; bruto = COTAHIST sem ajuste de desdobramentos; aviso = o provedor falhou e foram usados os preços guardados",
                   "partial = today's bar before the close; stale = no bar on the last session; incomplete = some condition without data or a session without a close in the window; reverted = the event happened but no longer holds; raw = COTAHIST not restated for splits; warning = the provider failed and stored prices were used") },
    { key: "bar_date", label: t("Barra", "Bar"), width: "84px", fmt: (x) => (x ? date(x) : "—"), headTitle: t("Pregão avaliado", "Session evaluated") },
  ];
  const legend = el("div", { class: "tscr-legend" }, ...conds.map((c, i) =>
    el("span", { class: "tscr-lg" }, el("b", {}, `C${i + 1}`), ` ${t(c.label.pt, c.label.en)}`)));
  if (!rows.length) {
    return el("div", { class: "tscr-page" }, legend,
      el("div", { class: "note" }, p.hits ? t("Nenhum ativo atende às condições.", "No security meets the conditions.") : t("Sem ativos.", "No securities.")));
  }
  const chart = (tk: string) => (v.newTab ? v.newTab({ fn: "CHART", security: tk, tails: [] }) : v.run(`${tk} CHART`));
  return el("div", { class: "tscr-page" }, legend,
    table(rows, cols, { sortable: true, numbered: true, fit: true, sec: (r) => r.ticker, onRow: (r) => chart(r.ticker),
                        rowClass: (r) => (r.matched === true ? "tscr-hit" : "") }));
}

function notesPage(d: any): HTMLElement {
  const conds = d.conditions as { id: string; need: number; label: { pt: string; en: string } }[];
  return el("div", { class: "tscr-defs" },
    el("div", { class: "tscr-dh" }, t("Condições", "Conditions")),
    ...conds.map((c, i) => el("p", {}, el("b", {}, `C${i + 1} `), `${t(c.label.pt, c.label.en)} — `, el("code", {}, c.id),
      t(` (precisa de ${c.need} pregões)`, ` (needs ${c.need} sessions)`))),
    el("p", {}, t(`Combinação: ${d.logic === "or" ? "OU — basta uma" : "E — todas"}. Texto da regra: `, `Combination: ${d.logic === "or" ? "OR — any one" : "AND — all"}. Rule text: `),
      el("code", {}, d.spec)),
    el("div", { class: "tscr-dh" }, t("Premissas e limitações", "Assumptions and limitations")),
    ...(d.assumptions as { pt: string; en: string }[]).map((n) => el("p", {}, t(n.pt, n.en))),
    d.notes.length ? el("div", { class: "tscr-dh" }, t("Notas desta execução", "Notes on this run")) : null,
    ...(d.notes as { pt: string; en: string }[]).map((n) => el("p", {}, t(n.pt, n.en))),
    el("div", { class: "tscr-dh" }, t("Dados", "Data")),
    el("p", {}, `${d.source}. ${t("Calculado em", "Computed at")} ${d.computed_at} (${d.elapsed_ms} ms).`));
}

// ---------------------------------------------------------------- function

register({
  name: "TSCR",
  title: ["Screen técnico", "Technical screen"],
  aliases: ["TECHSCREEN", "TSCREEN"],
  tails: [...INDEXES, ...PRESET_KEYS, ...CODES, "AND", "OR", "HITS"],
  usage: "TSCR [IBOV|IBRA|SMLL|<índice>|@<lista W>|<tickers…>] [MA200|BRK52|RSI|VOLX|GOLDEN|…|XA:CLOSE:SMA200:5 …] [AND|OR] [AAAA-MM-DD] [HITS]",
  examples: ["TSCR", "TSCR IBOV MA200", "TSCR @PRINCIPAL RSI VOLX AND", "TSCR IBRA GOLDEN 2026-06-30", "TSCR PETR4 VALE3 XA:CLOSE:EMA21:3"],
  help: [
    "Screen técnico sobre uma lista do W, tickers digitados ou os membros de um índice da B3 (IBOV, IBRA, SMLL…; até 150 ativos): busca condições como "
    + "'cruzou a média de 200 dias' (MA200), 'rompeu a máxima' (BRK52 / BRK20), 'IFR saiu da sobrevenda' (RSI) e 'volume anormal' (VOLX), além de cruz dourada/da morte, "
    + "preço acima/abaixo de uma média, nova mínima, IFR saindo da sobrecompra e gaps. Cada condição tem parâmetros editáveis (clique no chip): médias simples ou "
    + "exponenciais de qualquer período, janela de 'em até K pregões', janela da máxima (252 ≈ 52 semanas) pelo fechamento ou pela máxima do dia, nível do IFR, volume "
    + "como múltiplo da média dos N pregões anteriores (o próprio pregão fica fora da média) ou como z-score, gap mínimo em %. Combine com E/OU. A data de referência "
    + "roda o screen como se fosse aquele dia, só com dados até ela. Cada linha diz Sim/Não/— (— = histórico insuficiente ou dado faltando, com o motivo; nunca 'não' "
    + "por falta de dado), a data do evento e os valores que o justificam; clique abre o CHART do ativo. 'Salvar como lista W' cria uma lista com os ativos que atendem; "
    + "'Criar alerta' cria regras no SALT (volume e máxima/mínima de 52 semanas como regras nativas; as demais como regra técnica). Indicadores idênticos aos do CHART "
    + "(mesmas fórmulas, verificadas por vetores de referência). Preços do CHART (brapi/COTAHIST, ajustados por desdobramentos); sem token brapi o histórico gratuito é de "
    + "~3 meses, então MM200 e máximas de 52 semanas ficam '—'.",
    "Technical screen over a W list, typed tickers or the members of a B3 index (IBOV, IBRA, SMLL…; up to 150 securities): finds conditions such as "
    + "'crossed the 200-day average' (MA200), 'broke out to a new high' (BRK52 / BRK20), 'RSI left oversold' (RSI) and 'abnormal volume' (VOLX), plus golden/death "
    + "cross, price above/below an average, new low, RSI leaving overbought and gaps. Every condition has editable parameters (click its chip): simple or exponential "
    + "averages of any period, the 'within K sessions' window, the high's window (252 ≈ 52 weeks) on the close or the day's high, the RSI level, volume as a multiple "
    + "of the average of the N previous sessions (the session itself is not in the average) or as a z-score, the minimum gap in %. Combine with AND/OR. The as-of date "
    + "runs the screen as if it were that day, with data up to it only. Each row says Yes/No/— (— = too little history or missing data, with the reason; never 'no' "
    + "for lack of data), the event date and the values behind it; a click opens the security's CHART. 'Save as W list' creates a list of the securities that match; "
    + "'Create alert' adds SALT rules (volume and 52-week high/low as native rules; the rest as technical rules). Indicators identical to CHART's (same formulas, "
    + "checked with golden vectors). CHART prices (brapi/COTAHIST, split-adjusted); without a brapi token free history is ~3 months, so the 200-day average and "
    + "52-week highs show '—'.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    const go = (q: Partial<Parsed>) => v.retail(toTails({ ...p, ...q }));
    if (p.list != null && !resolveListId(p.list)) {
      return emptyState(v, `Lista @${p.list} não existe no W — crie-a no W ou escolha outro universo.`,
        `List @${p.list} does not exist in W — create it in W or pick another universe.`, ["W", "TSCR IBOV"]);
    }
    const listTickers = p.list != null ? watchListTickers(p.list) : [];
    if (p.list != null && !listTickers.length) {
      return emptyState(v, `Lista @${p.list} vazia.`, `List @${p.list} is empty.`, [`W @${p.list}`, "TSCR IBOV"]);
    }
    let cat: Catalogue;
    try {
      cat = await getCatalogue();
    } catch (e) {
      return showError(v, e);
    }
    if (v.signal.aborted) return;

    // ---- header: red bar, then the condition builder
    let refreshNow = false;
    let lastData: any = null;
    const uniTitle = p.list != null ? `@${p.list}` : p.tickers.length ? p.tickers.slice(0, 4).join(" ") + (p.tickers.length > 4 ? "…" : "") : p.index;
    const uniItems = (): MenuItem[] => [
      ...MENU_INDEXES.map(([c, pt, en], i): MenuItem => ({ label: `${c} — ${t(pt, en)}`, head: i === 0 ? t("Índices (MEMB)", "Indices (MEMB)") : undefined,
                                                     checked: p.list == null && !p.tickers.length && p.index === c,
                                                     run: () => go({ index: c, list: null, tickers: [] }) })),
      ...wLists().map((n, i): MenuItem => ({ label: `@${n}`, sep: i === 0, head: i === 0 ? t("Listas do W", "W lists") : undefined,
                                             checked: p.list != null && resolveListId(p.list) === resolveListId(n), run: () => go({ list: n, tickers: [] }) })),
    ];
    const matchedTickers = () => ((lastData?.rows ?? []) as Row[]).filter((r) => r.matched === true).map((r) => r.ticker);
    const bUni = menuAct(96, t("Universo", "Universe"), uniItems);
    const bList = actBtn(97, t("Salvar como lista W", "Save as W list"), () => saveAsList(v, matchedTickers()));
    const bAlert = actBtn(98, t("Criar alerta", "Create alert"), () => { if (lastData) void createAlerts(lastData.spec, matchedTickers()); });
    const bRef = actBtn(99, t("Atualizar", "Refresh"), () => { refreshNow = true; void paint(); });
    const right = el("span", {}, t(`Screen técnico — ${uniTitle}`, `Technical screen — ${uniTitle}`));

    // ---- the filter rail (reference 12): "Add filter", the conditions as rows (click = parameters), options, Clear + Run
    const edHost = el("div", { class: "tscr-edhost" });
    const setConds = (conds: string[]) => go({ conds: conds.length ? conds : DEFAULT_CONDS });
    const openEditor = (i: number | null, token: string, label?: { pt: string; en: string }) => {
      edHost.replaceChildren(editor(cat, token, label, (tok) => {
        const next = [...p.conds];
        if (tok == null) { if (i != null) next.splice(i, 1); }
        else if (i == null) next.push(tok);
        else next[i] = tok;
        setConds([...new Set(next)]);
      }, () => edHost.replaceChildren()));
      edHost.querySelector<HTMLElement>("input,select")?.focus();
    };
    const labels = () => new Map(((lastData?.conditions ?? []) as { label: { pt: string; en: string } }[]).map((c, i) => [i, c.label]));
    const condRows = el("div", { class: "scn-fl" }, ...p.conds.map((c, i) =>
      el("div", { class: "scn-f tscr-cond" },
        el("div", { class: "scn-fh" }, el("span", { class: "cap" }, `C${i + 1}`),
          el("button", { class: "tscr-ctext", title: t("Editar parâmetros", "Edit parameters"), onclick: () => openEditor(i, c, labels().get(i)) }, condLabel(cat, c)),
          el("button", { class: "ibtn sm", title: t("Remover filtro", "Remove filter"), "aria-label": t("Remover filtro", "Remove filter"),
                         onclick: () => setConds(p.conds.filter((_x, j) => j !== i)) }, "✕")))));
    const addSel = el("select", { class: "field scn-add", title: t("Adicionar filtro", "Add filter"), disabled: p.conds.length >= cat.max_conditions },
      el("option", { value: "" }, `+ ${t("Adicionar filtro", "Add filter")}`),
      el("optgroup", { label: t("Prontas", "Presets") }, ...cat.presets.map((x) =>
        el("option", { value: `p:${x.key}`, disabled: p.conds.includes(x.key) }, `${x.key} — ${t(x.pt, x.en)}`))),
      el("optgroup", { label: t("Personalizada", "Custom") }, ...cat.conditions.map((c) => el("option", { value: `c:${c.code}` }, `${c.code} — ${t(c.pt, c.en)}…`)))) as HTMLSelectElement;
    addSel.onchange = () => {
      const [k, id] = [addSel.value.slice(0, 1), addSel.value.slice(2)];
      addSel.value = "";
      if (k === "p") setConds([...p.conds, id]);
      else if (k === "c") openEditor(null, id);
    };
    const headline = el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Atalhos", "Shortcuts")),
      el("div", { class: "chips" }, ...cat.headline.map((k) => {
        const on = p.conds.includes(k);
        const pr = cat.presets.find((x) => x.key === k);
        return el("button", { class: `chip${on ? " on" : ""}`, title: pr ? `${t(pr.label.pt, pr.label.en)} (${pr.token})` : k,
                              onclick: () => setConds(on ? p.conds.filter((x) => x !== k) : [...p.conds, k]) }, pr ? t(pr.pt, pr.en) : k);
      })));
    const logicChips = el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Combinar", "Combine")),
      el("div", { class: "seg" }, ...(["AND", "OR"] as const).map((x) => el("button", { class: p.logic === x ? "on" : "", "aria-pressed": String(p.logic === x), onclick: () => go({ logic: x }) },
        x === "AND" ? t("E (todas)", "AND (all)") : t("OU (qualquer)", "OR (any)")))));
    const asofIn = el("input", { type: "date", class: "field tscr-date", value: p.asof ?? "", max: new Date().toISOString().slice(0, 10),
      title: t("Rodar como se fosse este dia (só dados até ele); vazio = último pregão", "Run as if it were this day (data up to it only); empty = latest session"),
      onchange: () => go({ asof: asofIn.value || null }) }) as HTMLInputElement;
    const asof = el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Data de referência", "As of")),
      el("div", { class: "scn-f2" }, asofIn, p.asof ? el("button", { class: "btn", onclick: () => go({ asof: null }) }, t("Hoje", "Today")) : null));
    const hitsIn = el("input", { type: "checkbox", class: "switch", checked: p.hits, onchange: () => go({ hits: hitsIn.checked }) }) as HTMLInputElement;
    const hits = el("label", { class: "scn-sw", title: t("Mostrar só os ativos que atendem", "Show only the securities that match") }, hitsIn, t("Só 'Sim'", "Only 'Yes'"));
    const root = el("div", { class: "scn" });
    const rail = el("aside", { class: "scn-rail" },
      el("div", { class: "scn-rh" }, el("span", { class: "cap" }, t("Filtros", "Filters")),
        el("button", { class: "scn-link", onclick: () => root.classList.add("min") }, t("Ocultar", "Hide"))),
      addSel, condRows, edHost,
      el("div", { class: "scn-opts" }, headline, logicChips, asof, hits),
      el("div", { class: "scn-act" },
        el("button", { class: "btn", onclick: () => go({ conds: DEFAULT_CONDS, asof: null, hits: false }),
                       title: t("Volta às condições padrão, sem data de referência", "Back to the default conditions, no as-of date") }, t("Limpar", "Clear")),
        el("button", { class: "btn primary", onclick: () => { refreshNow = false; void paint(); } }, t("Rodar", "Run"))));

    // ---- results side: count + refresh, summary strip, results, bottom bar
    const countEl = el("span", { class: "cap" }, "");
    const refreshIcon = el("button", { class: "ibtn", title: t("Atualizar", "Refresh"), "aria-label": t("Atualizar", "Refresh"),
                                       onclick: () => { refreshNow = true; void paint(); } }, "↻");
    const showRail = el("button", { class: "scn-link scn-show", onclick: () => root.classList.remove("min") }, t("Filtros", "Filters"));
    const strip = el("div", { class: "scn-strip tscr-strip" });
    const res = el("div", { class: "scn-res" });
    const pageEl = el("span", { class: "dim" }, "");
    root.append(rail, el("div", { class: "scn-main" }, el("div", { class: "scn-mh" }, showRail, el("span", { class: "scn-sp" }), countEl, refreshIcon), strip, res,
      el("div", { class: "scn-bar" }, pageEl)));
    v.body.replaceChildren(root);
    const vm = { ...v, body: res } as View;
    v.tool.replaceChildren(head(redBar({ acts: [bUni, bList, bAlert, bRef], right: [right] })));
    numberKeys(v, (n) => {
      const b = ({ 96: bUni, 97: bList, 98: bAlert, 99: bRef } as Record<number, HTMLElement>)[n];
      if (b) { b.click(); return true; }
      return false;
    });

    // ---- the screen
    const paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      loading(vm, t("preços do CHART (brapi/COTAHIST)", "CHART prices (brapi/COTAHIST)"));
      try {
        const tickers = p.list != null ? listTickers : p.tickers;
        const q = qs({ conds: p.conds.join(","), logic: p.logic.toLowerCase(), asof: p.asof ?? undefined,
                       tickers: tickers.length ? tickers.join(",") : undefined, universe: tickers.length ? undefined : p.index,
                       refresh: refresh ? 1 : undefined });
        const d = await api(`/api/tscr?${q}`, { signal: v.signal, timeoutMs: 300_000 });
        if (v.signal.aborted) return;
        lastData = d;
        const u = d.universe;
        if (u.kind === "index") right.textContent = t(`Screen técnico — ${u.name} (${u.count})`, `Technical screen — ${u.name} (${u.count})`);
        const c = d.counts;
        fill(strip, kvStrip([
          [t("Pregão", "Session"), `${date(d.session)}${d.partial ? t(" parcial", " partial") : ""}`],
          d.asof_requested ? [t("Referência", "As of"), date(d.asof_requested)] : null,
          [t("Sim", "Yes"), String(c.matched), c.matched ? "scr-up" : ""],
          [t("Não", "No"), String(c.no)],
          ["—", String(c.unknown)],
          c.errors ? [t("Erros", "Errors"), String(c.errors), "scr-down"] : null,
          [t("Universo", "Universe"), `${u.count}${u.truncated ? t(` de ${u.requested}`, ` of ${u.requested}`) : ""}`, u.truncated ? "scr-down" : ""],
          u.portfolio_date ? [t("Carteira", "Portfolio"), date(u.portfolio_date)] : null,
        ]), d.notes.length ? el("div", { class: "tscr-notes" }, ...(d.notes as { pt: string; en: string }[]).map((n) => el("span", {}, t(n.pt, n.en)))) : null);
        bList.disabled = !c.matched;
        bAlert.disabled = !c.matched;
        const tabs = pageTabs(v, [
          { label: t("Resultados", "Results"), build: () => resultsPage(v, d, p) },
          { label: t("Definições e premissas", "Definitions & assumptions"), build: () => notesPage(d) },
        ], { key: "tscr" });
        fill(res, tabs.el);
        countEl.textContent = `${c.matched} ${t("SIM", "YES")} / ${c.total}`;
        pageEl.textContent = `${p.hits ? c.matched : c.total} ${t("linhas", "rows")}`;
        v.setExport(() => tableExport(`tscr_${(u.code || "list").toLowerCase()}${d.asof_requested ? `_${d.asof_requested}` : ""}`, d.rows as Row[], [
          { key: "ticker", label: "ticker" }, { key: "name", label: "name" },
          { key: "matched", label: "matched", fmt: (x) => (x === true ? "yes" : x === false ? "no" : "") },
          { key: "date", label: "event_date" }, { key: "bar_date", label: "bar_date" }, { key: "close", label: "close" },
          ...(d.conditions as { id: string }[]).map((cd, i): Col<Row> => ({ key: `c${i}`, label: cd.id,
            fmt: (_x, r) => { const cr = r.conds?.[i]; return cr ? `${cr.matched === true ? "yes" : cr.matched === false ? "no" : ""}${cr.date ? ` ${cr.date}` : ""}` : ""; } })),
          { key: "why", label: "values", fmt: (_x, r) => (r.error ? r.error.en : justify(r)) },
          { key: "provisional", label: "provisional" }, { key: "stale", label: "stale" }, { key: "source", label: "source" },
        ]));
        v.status({
          source: d.source,
          base: t(`${c.matched}/${c.total} atendem · ${d.logic === "or" ? "OU" : "E"} · ${d.conditions.length} condição(ões)`,
                  `${c.matched}/${c.total} match · ${d.logic.toUpperCase()} · ${d.conditions.length} condition(s)`),
          event: d.session,
          ingested: d.ingested_at,
          // the data's age (the oldest of the names' newest fetch), never the time of the computation; a partial
          // session only relabels a fresh badge, it never hides a stale one
          ...((b) => (d.partial && b.badge === "fresh" ? { ...b, badgeText: t("pregão parcial", "partial session") } : b))(
            sourceBadge(d.source, d.ingested_at, 15, d.stale)),
        });
      } catch (e) {
        showError(vm, e);
        countEl.textContent = "";
        pageEl.textContent = "";
      }
    };
    await paint();
  },
});
