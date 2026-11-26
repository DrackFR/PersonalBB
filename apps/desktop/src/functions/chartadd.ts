// What can be put on a chart: the Add Data field (suggestions as one types: securities, fields, macro series, studies,
// events), the "+ Related Data" menu, and the browser behind "Browse Data, Studies, Events, etc". They all end in the same
// place: `add` (an ADD: tail), `study` (a study tail) or `events` (the Key Events key) of the chart.
import { api } from "../api";
import { looksLikeTicker, macroId, secLabel, withMarket } from "../command";
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import type { View } from "../types";
import { el } from "../ui";
import { parseAdd } from "./chart-core";
import { fieldList, relatedOf, type FieldDef, type FieldList } from "./chartdata";
import { EVENT_TYPES } from "./chartdlg";
import { chartDialog, closePopover, popover } from "./charttools";
import { STUDY_DEFS, STUDY_TAILS, studyLabel } from "./studies";

export interface AddHost {
  v: View;
  /** The chart's subject (a security or a series id). */
  id: string;
  add: (id: string, field: string) => void;
  study: (k: string) => void;
  studiesOn: () => string[];
  setEvents: (on: boolean) => void;
  eventsOn: () => boolean;
  eventTypes: () => Record<string, boolean>;
  setEventType: (k: string, on: boolean) => void;
  /** Series already added (their keys "id|field"). */
  has: (id: string, field: string) => boolean;
}
interface SecHit { ticker: string; name?: string; desc?: string; desc_en?: string; market?: string }

const fieldText = (f: FieldDef) => `${f.code} ${f.name.join(" ")} ${f.short.join(" ")}`.toLowerCase();
export const matchFields = (fields: FieldDef[], q: string): FieldDef[] => {
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return fields.filter((f) => words.every((w) => fieldText(f).includes(w)));
};
/** A name with the typed words in bold (the terminal's suggestion lists). */
export function bold(text: string, q: string): (string | HTMLElement)[] {
  const w = q.trim();
  const i = w ? text.toLowerCase().indexOf(w.toLowerCase()) : -1;
  return i < 0 ? [text] : [text.slice(0, i), el("b", {}, text.slice(i, i + w.length)), text.slice(i + w.length)];
}
const tickerOf = (tokens: string[]): { id: string; used: number } | null => {
  if (!tokens[0] || !looksLikeTicker(tokens[0])) return macroId(tokens[0] ?? "") ? { id: macroId(tokens[0])!, used: 1 } : null;
  const [id, used] = withMarket(tokens[0], tokens[1]);
  return { id: macroId(id) ?? id, used: 1 + used };
};

/** Macro series suggestions: the catalogue's worked examples (and whatever "SOURCE:code" is typed). */
let seriesP: Promise<{ id: string; name: string }[]> | null = null;
const seriesExamples = () => (seriesP ??= api<any>("/api/series-catalogue").then((d) => (d.providers ?? []).flatMap((p: any) =>
  (p.examples ?? []).map((e: any) => ({ id: String(e.id).replace("^", "IDX_").replace("=", "_"), name: t(e.pt, e.en) })))).catch(() => { seriesP = null; return []; }));

type Row = { code: string; label: string; sub?: string; head?: string; run: () => void };

/** The amber Add Data field with its list. */
export function addDataField(h: AddHost): HTMLInputElement {
  const inp = el("input", { class: "gp-field gp-add", placeholder: t("Adicionar dados", "Add Data"), spellcheck: "false", autocomplete: "off", role: "combobox", "aria-expanded": "false",
    "aria-label": t("Adicionar dados: ativo, campo, série ou estudo", "Add data: security, field, series or study"),
    title: t("Ativo (VALE3, AAPL US), campo (P/L), série (SGS:432) ou estudo (RSI); Enter adiciona ao gráfico", "Security (VALE3, AAPL US), field (P/E), series (SGS:432) or study (RSI); Enter adds it to the chart") }) as HTMLInputElement;
  const list = el("div", { class: "gp-fields gp-addlist ct-pop-body", role: "listbox" });
  let fields: FieldList | null = null;
  fieldList(h.id).then((x) => { fields = x; }, () => undefined);
  let rows: Row[] = [], sel = -1, seq = 0, timer = 0, ctl: AbortController | null = null;
  const done = (run: () => void) => { closePopover(); inp.value = ""; run(); };
  const paint = () => {
    list.replaceChildren(...rows.flatMap((r, i) => [r.head ? el("strong", {}, r.head) : null,
      el("button", { type: "button", role: "option", "aria-selected": String(i === sel), class: i === sel ? "sel" : "", onclick: () => done(r.run) }, el("code", {}, r.code), el("span", {}, ...bold(r.label, inp.value)),
        r.sub ? el("small", {}, r.sub) : null)]).filter((x): x is HTMLElement => !!x),
      ...(rows.length ? [] : [el("p", {}, inp.value.trim() ? t("Nada encontrado. Enter procura o texto como ativo ou série.", "Nothing found. Enter takes the text as a security or series.") : t("Digite um ativo, campo, série ou estudo.", "Type a security, field, series or study."))]));
    if (!list.isConnected) popover(inp, list);
    inp.setAttribute("aria-expanded", "true");
  };
  const build = (secs: SecHit[], series: { id: string; name: string }[]) => {
    const q = inp.value.trim();
    const out: Row[] = [];
    const put = (head: string, items: Row[]) => { if (items.length) { items[0].head = head; out.push(...items); } };
    put(t("Campos", "Fields"), matchFields(fields?.fields ?? [], q).filter((f) => !h.has(".", f.code)).slice(0, q ? 8 : 12).map((f) => ({ code: f.code, label: t(f.name[0], f.name[1]), run: () => h.add(".", f.code) })));
    put(t("Ativos", "Securities"), secs.slice(0, 8).map((s) => ({ code: secLabel(s.ticker), label: s.name ?? "", sub: s.market, run: () => h.add(macroId(s.ticker) ?? withMarket(s.ticker)[0], "PR005") })));
    const ql = q.toLowerCase();
    put(t("Séries macro", "Macro series"), series.filter((s) => !ql || `${s.id} ${s.name}`.toLowerCase().includes(ql)).slice(0, 5).map((s) => ({ code: s.id, label: s.name, run: () => h.add(s.id, "PR005") })));
    put(t("Estudos", "Studies"), STUDY_TAILS.filter((k) => q && `${k} ${studyLabel(STUDY_DEFS[k])} ${t(STUDY_DEFS[k].pt, STUDY_DEFS[k].en)}`.toLowerCase().includes(ql)).slice(0, 6)
      .map((k) => ({ code: studyLabel(STUDY_DEFS[k]), label: t(STUDY_DEFS[k].pt, STUDY_DEFS[k].en), run: () => h.study(k) })));
    rows = out;
    sel = Math.min(sel, rows.length - 1);
    paint();
  };
  const refresh = () => {
    const q = inp.value.trim(), n = ++seq;
    ctl?.abort();
    clearTimeout(timer);
    build([], []);
    timer = window.setTimeout(async () => {
      ctl = new AbortController();
      const [secs, series] = await Promise.all([
        q.length ? api<{ items: SecHit[] }>(`/api/search?q=${encodeURIComponent(q.toUpperCase())}`, { signal: ctl.signal }).then((d) => d.items ?? [], () => []) : Promise.resolve([]),
        q.length ? seriesExamples() : Promise.resolve([])]);
      if (n === seq && inp.isConnected && document.activeElement === inp) build(secs, series);
    }, 120);
  };
  const enter = () => {
    if (sel >= 0 && rows[sel]) return done(rows[sel].run);
    const p = parseAdd(inp.value, fields?.fields ?? [], STUDY_TAILS, tickerOf);
    if (p?.kind === "field") return done(() => h.add(".", p.code));
    if (p?.kind === "study") return done(() => h.study(p.id));
    if (p?.kind === "series") return done(() => h.add(p.id, "PR005"));
    // Words that are not a security typed in full: the first suggestion.
    if (p?.kind === "sec" && (/^[A-Z]{4}\d{1,2}$|[.:=\-^]/.test(p.id) || inp.value.trim().includes(" ") || !rows.length)) return done(() => h.add(p.id, p.field));
    if (rows[0]) return done(rows[0].run);
  };
  inp.addEventListener("focus", () => { sel = -1; refresh(); });
  inp.addEventListener("input", () => { sel = -1; refresh(); });
  inp.addEventListener("blur", () => setTimeout(() => { if (!list.contains(document.activeElement)) inp.setAttribute("aria-expanded", "false"); }, 100));
  inp.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Escape") { closePopover(); inp.value = ""; inp.blur(); }
    else if (e.key === "Enter") { e.preventDefault(); enter(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!list.isConnected) popover(inp, list);
      sel = rows.length ? (sel + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length : -1;
      paint();
      list.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
    }
  });
  h.v.onDispose(() => { clearTimeout(timer); ctl?.abort(); closePopover(); });
  return inp;
}

/** "+ Related Data ▾": peers and indices, then the fields of the security by group, then the events. */
export async function relatedMenu(anchor: HTMLElement, h: AddHost) {
  const wait = <T>(p: Promise<T>, ms: number) => Promise.race([p.catch(() => null), new Promise<null>((r) => setTimeout(() => r(null), ms))]);
  anchor.classList.add("open");
  const [list, rel] = await Promise.all([wait(fieldList(h.id), 4000), wait(relatedOf(h.id), 2500)]);
  anchor.classList.remove("open");
  if (h.v.signal.aborted || !anchor.isConnected) return;
  const items: MenuItem[] = [];
  const group = (head: string, rows: MenuItem[]) => rows.forEach((r, i) => items.push({ ...r, ...(i ? {} : { head, sep: items.length > 0 }) }));
  const bench = rel?.benchmarks ?? list?.benchmarks ?? [];
  group(t("Índices e referências", "Indices and benchmarks"), bench.map((b) => ({ label: secLabel(b), checked: h.has(b, "PR005"), run: () => h.add(b, "PR005") })));
  if (rel?.peers.length) group(`${t("Pares", "Peers")}${rel.group ? ` · ${rel.group}` : ""}`, rel.peers.slice(0, 8).map((p) => ({ label: secLabel(p), checked: h.has(p, "PR005"), run: () => h.add(p, "PR005") })));
  for (const [g, name] of Object.entries(list?.groups ?? {})) {
    const rows = (list?.fields ?? []).filter((f) => f.group === g && f.code !== "PR005");
    group(t(name[0], name[1]), rows.map((f) => ({ label: `${t(f.name[0], f.name[1])}`, checked: h.has(".", f.code), run: () => h.add(".", f.code) })));
  }
  group(t("Eventos", "Events"), [{ label: t("Eventos no eixo do tempo", "Key events on the time axis"), checked: h.eventsOn(), run: () => h.setEvents(!h.eventsOn()) }]);
  if (!list) items.push({ label: t("Catálogo de campos indisponível (worker)", "Field catalogue unavailable (worker)"), disabled: true, run: () => undefined, sep: true });
  if (items.length) openMenu(anchor, items, { plain: true, cls: "fa-menu" });
}

/** "Browse Data, Studies, Events, etc": a window with the three lists and a search box. */
export async function browseDialog(h: AddHost, tab: "data" | "studies" | "events" = "data") {
  const search = el("input", { class: "gp-field gp-browse-q", placeholder: t("Buscar", "Search"), "aria-label": t("Buscar", "Search"), spellcheck: "false" });
  const host = el("div", { class: "gp-browse-list" });
  const tabs = el("nav", { "aria-label": t("Categorias", "Categories") });
  let list: FieldList | null = null, error = "", secs: SecHit[] = [], series: { id: string; name: string }[] = [];
  let seq = 0;
  const row = (code: string, label: string, sub: string, on: boolean, run: () => void, verb: string) => el("div", { class: "gp-browse-row" }, el("code", {}, code), el("span", { title: sub }, ...bold(label, search.value), sub ? el("small", {}, ` ${sub}`) : null),
    el("button", { type: "button", class: `gp-mini${on ? " on" : ""}`, onclick: run }, verb));
  const add = (id: string, field: string) => { close(); h.add(id, field); };
  const paint = () => {
    tabs.replaceChildren(...([["data", t("Dados", "Data")], ["studies", t("Estudos", "Studies")], ["events", t("Eventos", "Events")]] as const).map(([k, name], i) =>
      el("button", { type: "button", "data-n": 11 + i, "aria-pressed": String(tab === k), onclick: () => { tab = k; paint(); } }, name)));
    const q = search.value.trim(), ql = q.toLowerCase();
    const kids: HTMLElement[] = [];
    if (tab === "data") {
      if (error) kids.push(el("p", { class: "gp-note" }, error));
      for (const [g, name] of Object.entries(list?.groups ?? {})) {
        const rows = matchFields((list?.fields ?? []).filter((f) => f.group === g), q);
        if (rows.length) kids.push(el("h3", {}, t(name[0], name[1])), ...rows.map((f) => row(f.code, t(f.name[0], f.name[1]), t(f.source[0], f.source[1]), h.has(".", f.code), () => add(".", f.code), h.has(".", f.code) ? t("No gráfico", "On chart") : t("Adicionar", "Add"))));
      }
      if (secs.length) kids.push(el("h3", {}, t("Ativos", "Securities")), ...secs.slice(0, 12).map((s) => row(secLabel(s.ticker), s.name ?? "", s.market ?? "", false, () => add(macroId(s.ticker) ?? withMarket(s.ticker)[0], "PR005"), t("Adicionar", "Add"))));
      const ser = series.filter((s) => !ql || `${s.id} ${s.name}`.toLowerCase().includes(ql));
      if (/^[a-z]{2,6}:\S+$/i.test(q)) ser.unshift({ id: q.toUpperCase(), name: t("Série digitada", "Typed series") });
      if (ser.length) kids.push(el("h3", {}, t("Séries macro", "Macro series")), ...ser.slice(0, 30).map((s) => row(s.id, s.name, "", h.has(s.id, "PR005"), () => add(s.id, "PR005"), t("Adicionar", "Add"))),
        el("div", { class: "gp-browse-row" }, el("code"), el("span", {}, t("Mais séries: a busca do ECON", "More series: ECON search")), el("button", { type: "button", class: "gp-mini", onclick: () => { close(); h.v.run(`ECON ${q}`.trim()); } }, "ECON")));
    } else if (tab === "studies") {
      const on = h.studiesOn();
      for (const [g, name] of [["overlay", t("Sobreposição", "Overlays")], ["osc", t("Osciladores", "Oscillators")]] as const) {
        const rows = STUDY_TAILS.filter((k) => STUDY_DEFS[k].group === g && (!ql || `${k} ${studyLabel(STUDY_DEFS[k])} ${t(STUDY_DEFS[k].pt, STUDY_DEFS[k].en)}`.toLowerCase().includes(ql)));
        if (rows.length) kids.push(el("h3", {}, name), ...rows.map((k) => row(studyLabel(STUDY_DEFS[k]), t(STUDY_DEFS[k].pt, STUDY_DEFS[k].en), "", on.includes(k), () => { close(); h.study(k); }, on.includes(k) ? t("Editar…", "Edit…") : t("Adicionar…", "Add…"))));
      }
    } else {
      const types = h.eventTypes();
      kids.push(el("h3", {}, t("Eventos no eixo do tempo", "Events on the time axis")),
        row("●", t("Mostrar eventos", "Show events"), "", h.eventsOn(), () => { h.setEvents(!h.eventsOn()); paint(); }, h.eventsOn() ? t("Ligado", "On") : t("Desligado", "Off")),
        ...EVENT_TYPES.filter(([, , pt, en]) => !ql || `${pt} ${en}`.toLowerCase().includes(ql)).map(([k, letter, pt, en]) => row(letter, t(pt, en), "", !!types[k], () => { h.setEventType(k, !h.eventTypes()[k]); paint(); }, types[k] ? t("Ligado", "On") : t("Desligado", "Off"))));
    }
    host.replaceChildren(...(kids.length ? kids : [el("p", { class: "gp-note" }, list || error ? t("Nada encontrado.", "Nothing found.") : t("Carregando…", "Loading…"))]));
  };
  search.addEventListener("input", () => {
    paint();
    const q = search.value.trim(), n = ++seq;
    if (q.length < 2) { secs = []; return; }
    setTimeout(() => {
      if (n !== seq) return;
      api<{ items: SecHit[] }>(`/api/search?q=${encodeURIComponent(q.toUpperCase())}`, { signal: h.v.signal }).then((d) => { if (n === seq) { secs = d.items ?? []; paint(); } }, () => undefined);
    }, 150);
  });
  const close = chartDialog(h.v, t("Procurar dados, estudos e eventos", "Browse Data, Studies, Events, etc"), el("div", { class: "gp-dialog-grid" }, tabs, el("div", { class: "gp-properties" }, search, host)));
  paint();
  search.focus();
  fieldList(h.id).then((x) => { list = x; paint(); }, (e) => { error = String(e?.message ?? e); paint(); });
  seriesExamples().then((x) => { series = x; paint(); }, () => undefined);
}
