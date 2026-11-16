// W formula columns (AF-5.3, contract: docs/ai-columns.md): the "Formula columns" section of W's Columns popover and the
// helpers launchpad.ts uses to show them in the table. A helper module: it registers nothing.
//
// Storage: a list's ticked formula columns live in the same array as its ticked fields ("pbb.watch.cols", per list, in
// the order ticked), as the row key `f_<id>` — so the 14-column limit, the order, renames/moves of the list
// (PER_LIST_KEYS) and sync follow for free. A formula deleted elsewhere is dropped at the next paint.
// Every string from the worker or the model (names, formulas, reasons, field names) is shown as a text node.
import { api, post } from "../api";
import { big, num, pct, t } from "../format";
import { settings } from "../state";
import { el, toast, type Col } from "../ui";
import { consentLine, isConsentError } from "./ai";
import "./wformula.css";

export interface FxColumn { id: string; name: string; formula: string; kind: string; decimals: number; text?: string | null; fields?: string[] }
export interface FxField { key: string; name: string; name_en: string; kind: string }
interface Pv { ticker: string; value: number | null }
interface Check { ok: boolean; formula: string; error?: string; pos?: number | null; nearest?: string[]; preview: Pv[]; fields?: string[] }

export const fxKey = (id: string) => `f_${id}`;
export const isFxKey = (k: string) => /^f_[0-9a-f]{16}$/.test(k);
const KINDS: [string, string, string][] = [["number", "Número", "Number"], ["multiple", "Múltiplo (x)", "Multiple (x)"], ["pct", "Percentual", "Percent"],
  ["money", "Valor", "Amount"], ["price", "Preço", "Price"], ["count", "Contagem", "Count"]];
const numeric = (d: FxField) => !["text", "date", "spark"].includes(d.kind);

/** The saved formula columns, or null when the worker has no such route (older worker): the feature then stays hidden. */
export async function loadFormulas(): Promise<FxColumn[] | null> {
  try {
    const d = await api("/api/monitor/formulas");
    return Array.isArray(d?.items) ? d.items : null;
  } catch {
    return null;
  }
}

/** A value by the column's kind, like a built-in column (a pct value is a fraction, shown ×100, as in the catalogue's pct fields). */
export function fmtFx(kind: string, decimals: number, x: number | null | undefined): string {
  if (x == null || Number.isNaN(x)) return "—";
  const d = Number.isInteger(decimals) ? Math.min(6, Math.max(0, decimals)) : 2;
  switch (kind) {
    case "pct": return pct(x, d);
    case "ratio": case "multiple": return `${num(x, d)}x`;
    case "money": return big(x);
    case "count": return num(x, d);
    default: return num(x, d);
  }
}

/** The formula with its field keys replaced by the catalogue names in the UI language (function names stay). */
export function namedFormula(formula: string, defs: FxField[]): string {
  const by = new Map(defs.map((d) => [d.key, t(d.name, d.name_en)]));
  return formula.replace(/[A-Za-z_]\w*/g, (m, off: number, s: string) => (/^\s*\(/.test(s.slice(off + m.length)) ? m : by.get(m) ?? m));
}

/** Table column of a saved formula: row key f_<id>, formatted by its kind; the header tooltip carries "name = formula". */
export function fxCol(c: FxColumn, defs: FxField[]): Col<any> {
  const named = namedFormula(c.formula, defs);
  return { key: fxKey(c.id), label: c.name, num: true, fmt: (x) => fmtFx(c.kind, c.decimals, x),
           headTitle: `${c.name} = ${c.formula}${named !== c.formula ? `\n= ${named}` : ""}` };
}

/** Adds the small "fx" mark to the headers whose tooltip is one of `titles` — now and whenever the table is rebuilt
 *  (sorting, dragging a column, a new refresh). Returns the function that stops watching. */
export function watchFxHeads(host: HTMLElement, titles: () => Set<string>): () => void {
  const run = () => {
    const set = titles();
    if (!set.size) return;
    host.querySelectorAll("th[title]").forEach((th) => {
      if (set.has(th.getAttribute("title") ?? "") && !th.querySelector(".fx-mark")) th.append(el("span", { class: "fx-mark" }, "fx"));
    });
  };
  const mo = new MutationObserver(run);
  mo.observe(host, { childList: true, subtree: true });
  run();
  return () => mo.disconnect();
}

// ------------------------------------------------------------------ the Columns popover section

export interface FxHost {
  defs: FxField[];            // the catalogue (numeric ones are the usable fields)
  tickers(): string[];        // the list's tickers; the first 30 go to the worker for previews
  isOn(key: string): boolean; // ticked in this list
  canAdd(): boolean;          // room under the 14-column limit
  toggle(key: string, on: boolean): void;
  gone(key: string): void;    // a formula was deleted: drop it from the selection
}

interface Card {
  id?: string; name: string; formula: string; kind: string; decimals: number; text: string; explanation?: string;
  reason?: string; nearest: string[]; editing: boolean; res: Check | null;
}

export function formulaSection(host: FxHost, items: FxColumn[], max = 60): { root: HTMLElement; refresh: () => void } {
  let rows = [...items];
  let card: { c: Card; close: () => void } | null = null;
  let busy: AbortController | null = null;
  const usable = host.defs.filter(numeric);
  const tk = () => host.tickers().slice(0, 30);
  const root = el("div", { class: "colpick-fx" });
  const list = el("div", { class: "fx-list" });
  const notice = el("div", { class: "fx-notice" });
  const cardBox = el("div");
  const count = el("span", { class: "muted" });
  const stop = (e: Event) => e.stopPropagation();

  const paintList = () => {
    count.textContent = `${rows.length}/${max}`;
    list.replaceChildren(...(rows.length ? rows.map((f) => {
      const key = fxKey(f.id);
      const box = el("input", { type: "checkbox" }) as HTMLInputElement;
      box.checked = host.isOn(key);
      box.disabled = !box.checked && !host.canAdd();
      box.addEventListener("change", () => host.toggle(key, box.checked));
      return el("div", { class: "fx-item" },
        el("label", { title: `${f.name} = ${f.formula}` }, box, el("span", { class: "fx-name" }, f.name), el("span", { class: "fx-eq" }, namedFormula(f.formula, host.defs))),
        el("button", { class: "btn ghost sm", onclick: () => openCard({ id: f.id, name: f.name, formula: f.formula, kind: f.kind === "ratio" ? "multiple" : f.kind, decimals: f.decimals, text: f.text ?? "",
                                                                           nearest: [], editing: true, res: null }, true) }, t("Editar", "Edit")),
        el("button", { class: "btn ghost sm danger", onclick: () => remove(f) }, t("Excluir", "Delete")));
    }) : [el("div", { class: "muted fx-empty" }, t("Nenhuma coluna por fórmula ainda: descreva uma abaixo ou escreva a fórmula à mão.",
                                                    "No formula columns yet: describe one below or write the formula by hand."))]));
  };

  const remove = async (f: FxColumn) => {
    if (!confirm(t(`Excluir a coluna ${f.name}?`, `Delete the column ${f.name}?`))) return;
    try {
      await post(`/api/monitor/formulas/${f.id}/delete`, {});
      rows = rows.filter((x) => x.id !== f.id);
      if (card?.c.id === f.id) card.close();
      host.gone(fxKey(f.id));
      paintList();
    } catch (e) {
      toast((e as Error).message);
    }
  };

  // ---- describe a column in words
  const ask = el("input", { class: "field sm", maxlength: "300", spellcheck: "false",
    placeholder: t("Descreva uma coluna, ex.: dívida líquida sobre EBITDA", "Describe a column, e.g. net debt over EBITDA") }) as HTMLInputElement;
  const go = el("button", { class: "btn sm primary", onclick: () => void create() }, t("Criar", "Create"));
  ask.addEventListener("keydown", (e) => { stop(e); if (e.key === "Enter") void create(); });
  const byHand = el("button", { class: "btn ghost sm fx-link", onclick: () => openCard({ name: "", formula: "", kind: "number", decimals: 2, text: "", nearest: [], editing: true, res: null }) },
    t("escrever uma fórmula à mão", "write a formula by hand"));

  const paintBusy = () => {
    go.toggleAttribute("disabled", !!busy);
    if (!busy) return;
    const ctl = busy;
    cardBox.replaceChildren(el("div", { class: "fx-busy muted", role: "status" }, t("escrevendo a fórmula…", "writing the formula…"), " ",
      el("button", { class: "btn sm", onclick: () => { ctl.abort(); } }, t("Cancelar", "Cancel"))));
  };

  const create = async () => {
    const text = ask.value.trim();
    if (!text || busy) return;
    card?.close();
    notice.replaceChildren();
    const ctl = (busy = new AbortController());
    paintBusy();
    try {
      const d = await post("/api/ai/column", { text, lang: settings.lang, tickers: tk() }, {}, { signal: ctl.signal });
      busy = null;
      paintBusy();
      cardBox.replaceChildren();
      if (d?.ok) openCard({ name: String(d.name ?? ""), formula: String(d.formula ?? ""), kind: d.kind === "ratio" ? "multiple" : d.kind ?? "number", decimals: Number.isInteger(d.decimals) ? d.decimals : 2, text,
                            explanation: d.explanation, nearest: [], editing: false, res: { ok: true, formula: String(d.formula ?? ""), preview: d.preview ?? [], fields: d.fields } });
      else openCard({ name: "", formula: "", kind: "number", decimals: 2, text, reason: String(d?.reason ?? t("Não foi possível montar a fórmula.", "The formula could not be built.")),
                      nearest: Array.isArray(d?.nearest) ? d.nearest.map(String) : [], editing: true, res: null });
    } catch (e) {
      busy = null;
      paintBusy();
      cardBox.replaceChildren();
      if (ctl.signal.aborted) return;
      notice.replaceChildren(isConsentError(e) ? consentLine() : el("div", { class: "fx-err" }, (e as Error).message));
    }
  };

  // ---- the draft card: name, formula (shown or edited), format, preview, Save / Edit formula / Cancel
  function openCard(c: Card, check = false) {
    card?.close();
    notice.replaceChildren();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ctl: AbortController | null = null;
    let seq = 0;
    let checking = false;
    let saving = false;
    let problem = "";
    const nameIn = el("input", { class: "field sm", maxlength: "60", value: c.name, spellcheck: "false", placeholder: t("Nome da coluna", "Column name") }) as HTMLInputElement;
    const fin = el("input", { class: "field sm fx-in", value: c.formula, spellcheck: "false", maxlength: "200",
      placeholder: t("ex.: net_debt_ebitda * 2", "e.g. net_debt_ebitda * 2") }) as HTMLInputElement;
    const kindSel = el("select", { class: "dark-select", title: t("Formato", "Format") }, KINDS.map(([k, pt, en]) => el("option", { value: k }, t(pt, en)))) as HTMLSelectElement;
    kindSel.value = KINDS.some(([k]) => k === c.kind) ? c.kind : "number";
    const decSel = el("select", { class: "dark-select", title: t("Casas decimais", "Decimals") }, [0, 1, 2, 3, 4].map((n) => el("option", { value: String(n) }, String(n)))) as HTMLSelectElement;
    decSel.value = String(Math.min(4, Math.max(0, c.decimals)));
    const status = el("div", { class: "fx-status" });
    const nearChip = (k: string) => { const d = usable.find((x) => x.key === k); return el("button", { class: "chip", title: d ? t(d.name, d.name_en) : k, onclick: () => insert(k) }, k); };
    const save = el("button", { class: "btn sm primary", onclick: () => void doSave() }, t("Salvar", "Save")) as HTMLButtonElement;
    const insert = (key: string) => {
      if (!c.editing) { c.name = nameIn.value; c.editing = true; shell(); }
      const i = fin;
      const s = i.selectionStart ?? i.value.length, e = i.selectionEnd ?? s;
      const pre = s > 0 && /[\w)]/.test(i.value[s - 1]) ? " " : "";
      i.value = i.value.slice(0, s) + pre + key + i.value.slice(e);
      i.setSelectionRange(s + pre.length + key.length, s + pre.length + key.length);
      i.focus();
      onInput();
    };
    const paintStatus = () => {
      const r = c.res;
      save.disabled = saving || checking || !r?.ok || !nameIn.value.trim();
      const kids: (Node | string)[] = [];
      if (problem) kids.push(el("div", { class: "fx-err" }, problem));
      if (checking) kids.push(el("div", { class: "muted" }, t("verificando…", "checking…")));
      else if (r && !r.ok) {
        kids.push(el("div", { class: "fx-err" }, r.error ?? t("Fórmula inválida.", "Invalid formula.")));
        if (r.nearest?.length) kids.push(el("div", { class: "fx-near" }, el("span", { class: "muted" }, t("Campos próximos:", "Nearest fields:")), " ", r.nearest.map((k) => nearChip(k))));
      }
      else if (r?.ok) {
        const got = r.preview.filter((p) => p.value != null).length;
        kids.push(el("div", { class: "fx-pvs" }, r.preview.slice(0, 6).map((p) => el("span", { class: "fx-pv" }, el("b", {}, p.ticker), " ",
          fmtFx(kindSel.value, Number(decSel.value), p.value)))),
          el("div", { class: "muted fx-count" }, r.preview.length
            ? t(`${got} de ${r.preview.length} têm valor`, `${got} of ${r.preview.length} have a value`)
            : t("Sem tickers na lista para a prévia", "No tickers in the list to preview")));
      }
      status.replaceChildren(...kids);
    };
    const runCheck = async () => {
      const f = fin.value.trim();
      const my = ++seq;
      ctl?.abort();
      if (!f) { checking = false; c.res = null; paintStatus(); return; }
      ctl = new AbortController();
      checking = true;
      paintStatus();
      try {
        const r = await post("/api/monitor/formulas/check", { formula: f, tickers: tk() }, {}, { signal: ctl.signal });
        if (my !== seq) return;
        if (!r?.ok && Number.isInteger(r?.pos) && document.activeElement === fin) fin.setSelectionRange(r.pos, r.pos);
        c.res = { ok: !!r?.ok, formula: String(r?.formula ?? f), error: r?.error, pos: r?.pos, nearest: Array.isArray(r?.nearest) ? r.nearest.map(String) : [], preview: r?.preview ?? [], fields: r?.fields };
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        c.res = { ok: false, formula: f, error: (e as Error).message, preview: [] };
      }
      checking = false;
      paintStatus();
    };
    const onInput = () => { c.res = null; problem = ""; clearTimeout(timer); timer = setTimeout(() => void runCheck(), 350); checking = !!fin.value.trim(); if (!checking) { ++seq; ctl?.abort(); } paintStatus(); };
    const doSave = async () => {
      if (!c.res?.ok || saving) return;
      saving = true;
      problem = "";
      paintStatus();
      try {
        const col: FxColumn = await post("/api/monitor/formulas", { name: nameIn.value.trim(), formula: c.res.formula, kind: kindSel.value,
          decimals: Number(decSel.value), text: c.text || undefined, id: c.id });
        const at = rows.findIndex((x) => x.id === col.id);
        if (at >= 0) rows[at] = col;
        else rows.push(col);
        const key = fxKey(col.id);
        if (!c.id) {
          if (host.canAdd()) host.toggle(key, true);
          else toast(t("Coluna salva, mas a lista já tem 14 colunas: desmarque uma para mostrá-la.", "Column saved, but the list already has 14 columns: untick one to show it."));
        }
        close();
        paintList();
      } catch (e) {
        saving = false;
        problem = (e as Error).message;
        paintStatus();
      }
    };
    const close = () => { clearTimeout(timer); ctl?.abort(); ++seq; cardBox.replaceChildren(); if (card?.c === c) card = null; };
    fin.addEventListener("input", onInput);
    nameIn.addEventListener("input", paintStatus);
    for (const x of [nameIn, fin]) x.addEventListener("keydown", (e) => { stop(e); if (e.key === "Enter" && !save.disabled) void doSave(); });
    for (const s of [kindSel, decSel]) s.addEventListener("change", paintStatus);

    function shell() {
      const named = namedFormula(c.formula, host.defs);
      const keys = el("details", { class: "fx-keys" }, el("summary", {}, t("Chaves dos campos", "Field keys")),
        el("div", { class: "fx-keylist" }, usable.map((d) => el("button", { class: "chip", title: t(d.name, d.name_en), onclick: () => insert(d.key) }, d.key))));
      cardBox.replaceChildren(el("div", { class: "fx-card" },
        el("div", { class: "fx-row" }, el("span", { class: "cap" }, t("Nome", "Name")), nameIn),
        c.reason ? el("div", { class: "note warn fx-reason" }, c.reason) : null,
        c.nearest.length ? el("div", { class: "fx-near" }, el("span", { class: "muted" }, t("Campos próximos:", "Nearest fields:")), " ",
          c.nearest.map((k) => nearChip(k))) : null,
        el("div", { class: "fx-row" }, el("span", { class: "cap" }, t("Fórmula", "Formula")),
          c.editing ? fin : el("div", { class: "fx-form" }, el("code", {}, c.formula), named !== c.formula ? el("div", { class: "fx-named" }, `= ${named}`) : null)),
        !c.editing && c.explanation ? el("div", { class: "muted fx-expl" }, c.explanation) : null,
        c.editing ? el("div", { class: "muted fx-hint" }, t(
          "Operadores + - * / ^ e parênteses. Funções: ABS(x), MIN(a, b), MAX(a, b), IF(a, b, c) (b quando a > 0), NZ(x, d) (d quando x falta). Dado ausente deixa o resultado ausente.",
          "Operators + - * / ^ and parentheses. Functions: ABS(x), MIN(a, b), MAX(a, b), IF(a, b, c) (b when a > 0), NZ(x, d) (d when x is missing). A missing input makes the result missing.")) : null,
        c.editing ? keys : null,
        el("div", { class: "fx-row" }, el("span", { class: "cap" }, t("Formato", "Format")), el("span", { class: "fx-fmt" }, kindSel, decSel)),
        status,
        el("div", { class: "fx-actions" }, save,
          c.editing ? null : el("button", { class: "btn sm", onclick: () => { c.name = nameIn.value; c.editing = true; shell(); fin.focus(); } }, t("Editar fórmula", "Edit formula")),
          el("button", { class: "btn ghost sm", onclick: close }, t("Cancelar", "Cancel")))));
      paintStatus();
    }
    card = { c, close };
    shell();
    if (check) void runCheck();
    else if (c.editing) fin.focus();
  }

  const refresh = () => paintList();
  root.append(
    el("div", { class: "fx-head" }, el("span", { class: "cap" }, t("Colunas por fórmula", "Formula columns")), count),
    list,
    el("div", { class: "fx-make" }, ask, go, byHand),
    notice, cardBox);
  paintList();
  return { root, refresh };
}
