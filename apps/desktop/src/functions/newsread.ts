// The news reading functions: TNI (news search and ranked top stories), STNI (stock top news and suggested searches),
// MNI (most attention by topic), READ (most attention, your reads, read later), NRR (companies and topics by attention),
// NZPD (preferences of these screens), NSEH (search history and search operators), TTS (narration) and GPMR (the chart
// of the security most in the news). Data: /api/newsread/* (worker newsread.py, docs/newsread.md).
// There is no readership data: "attention" is how much the collected press covers a story, and the screens say so.
import { createSeriesMarkers, LineSeries, type SeriesMarker, type Time } from "lightweight-charts";
import { api, post, qs } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { dateTime, num, pct, t } from "../format";
import { numberKeys } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { makeChart } from "./charts";
import { canView, openDoc } from "./docview";
import { narrator, type Narrator } from "./narrate";
import { clock } from "./news-core";
import { newsPrefs } from "./newsai";
import { errText, isAbort, rowCursor } from "./newskit";
import { logged, noteRead, readPrefs, recordNse, recordSearch, saveReadPrefs } from "./newsread-log";
import { openStory } from "./storyreader";
import "./newsread.css";

const PERIODS: [id: string, label: string][] = [["1h", "1H"], ["8h", "8H"], ["1d", "1D"], ["1w", "1W"], ["1m", "1M"]];
const periodIn = (tails: string[], def: string) => tails.map((x) => x.toLowerCase()).find((x) => PERIODS.some(([id]) => id === x)) ?? def;
const tz = () => Intl.DateTimeFormat().resolvedOptions().timeZone;
const prefParams = () => ({ lang: readPrefs().lang, hide: readPrefs().hidden.join("|") });
const get = <T = any>(v: View, path: string, params: Record<string, string | number | undefined>) =>
  api<T>(`${path}?${qs(Object.fromEntries(Object.entries(params).filter(([, x]) => x !== "" && x !== undefined)) as Record<string, string>)}`,
    { signal: v.signal, timeoutMs: 90_000 });

const seg = (label: string, options: [string, string][], current: string, pick: (id: string) => void) =>
  el("div", { class: "seg sm", role: "group", "aria-label": label }, ...options.map(([id, text]) =>
    el("button", { type: "button", "aria-pressed": String(id === current), onclick: () => pick(id) }, text)));
const periodSeg = (current: string, pick: (id: string) => void) => seg(t("Período", "Period"), PERIODS, current, pick);
const link = (v: View, label: string, cmd: string, title?: string) =>
  el("button", { type: "button", class: "nrd-link", title: title ?? cmd, onclick: (e: Event) => { e.stopPropagation(); v.run(cmd); } }, label);
const bar = (tool: View, ...children: (HTMLElement | string | null)[]) => tool.tool.replaceChildren(el("div", { class: "nrd-tool" }, ...children.filter(Boolean) as HTMLElement[]));
const note = (d: { note?: string[]; fixtures?: boolean }) => el("div", { class: "nrd-note" },
  d.note ? t(d.note[0], d.note[1]) : "", d.fixtures ? t(" Modo de demonstração: matérias de exemplo.", " Demonstration mode: sample stories.") : "");
const empty = (text: string) => el("div", { class: "nrd-empty muted" }, text);
const status = (v: View, d: { as_of?: string; fixtures?: boolean }, source = "RSS / BI research store") =>
  v.status({ source, ingested: d.as_of ?? null, badge: d.fixtures ? "fixture" : "fresh" });

function open(v: View, rows: any[], i: number) {
  const s = rows[i];
  if (!s) return;
  noteRead(s);
  if (s.raw && canView(s.url)) openDoc(v, { ...s.raw, link: s.url }, () => v.retail(v.ctx.tails));
  else openStory(v, rows, i, { ...newsPrefs(), min: 0 });
}

async function keepLater(s: any, on: boolean): Promise<boolean> {
  try {
    await post("/api/newsread/later", { story: logged(s), on });
    toast(on ? t("Guardada em Ler depois (READ LATER)", "Saved to Read later (READ LATER)") : t("Retirada de Ler depois", "Removed from Read later"));
    return true;
  } catch (e) {
    toast(errText(e));
    return false;
  }
}

interface ListOpts {
  /** "attention" bars (default) or the reading counts of the personal lists. */
  measure?: "attention" | "reads" | "none";
  player?: Narrator;
  /** Extra button per row (the personal lists remove with it). */
  remove?: { title: string; run: (s: any) => void };
  saved?: Set<string>;
}

/** The numbered story table every list uses; a click (or number + Enter) opens the reader. */
function storyTable(v: View, rows: any[], o: ListOpts = {}): HTMLElement {
  const measure = o.measure ?? "attention";
  const max = Math.max(...rows.map((s) => s.attention ?? 0), 0.001);
  const saved = o.saved ?? new Set<string>();
  const head = [["#", "r"], [t("Manchete", "Headline"), ""], [t("Fonte", "Source"), ""], [t("Ativos", "Securities"), ""],
    ...(measure === "attention" ? [[t("Cobertura", "Coverage"), "r"], [t("Atenção", "Attention"), ""]] : measure === "reads" ? [[t("Leituras", "Reads"), "r"]] : []),
    [t("Quando", "When"), "r"], ["", ""]];
  return el("table", { class: "grid nrd-grid", "data-numbered": "" },
    el("thead", {}, el("tr", {}, ...head.map(([h, c]) => el("th", { class: c }, h)))),
    el("tbody", {}, ...rows.map((s, i) => {
      const star = el("button", { type: "button", class: "nrd-ico", "aria-pressed": String(saved.has(s.key)), title: t("Ler depois", "Read later"), "aria-label": t("Ler depois", "Read later"),
        onclick: async (e: Event) => {
          e.stopPropagation();
          const on = !saved.has(s.key);
          if (!await keepLater(s, on)) return;
          if (on) saved.add(s.key); else saved.delete(s.key);
          star.setAttribute("aria-pressed", String(on));
          star.textContent = on ? "★" : "☆";
        } }, saved.has(s.key) ? "★" : "☆");
      const when = measure === "reads" ? s.last : s.latest ?? s.published_at ?? s.saved;
      return el("tr", { "data-row": "", "data-key": s.key, tabindex: "-1", onclick: () => open(v, rows, i) },
        el("td", { class: "r muted" }, String(i + 1)),
        el("td", { class: "nrd-title", title: s.summary ?? "" }, s.title),
        el("td", { class: "nrd-src" }, s.publisher ?? ""),
        el("td", { class: "nrd-tk" }, ...(s.tickers ?? []).slice(0, 4).map((x: string) => link(v, x, `${x} CHART 1M`))),
        measure === "attention" ? el("td", { class: "r", title: t("veículos · itens", "outlets · items") }, `${s.outlets} · ${s.items}`) : null,
        measure === "attention" ? el("td", { class: "nrd-att", title: num(s.attention, 2) },
          el("span", { class: "nrd-meter", style: { width: `${Math.max(2, Math.round((s.attention / max) * 100))}%` } })) : null,
        measure === "reads" ? el("td", { class: "r" }, String(s.n ?? 1)) : null,
        el("td", { class: "r muted", title: when ? dateTime(when) : "" }, clock(when, tz())),
        el("td", { class: "nrd-acts" },
          o.remove ? el("button", { type: "button", class: "nrd-ico", title: o.remove.title, "aria-label": o.remove.title,
            onclick: (e: Event) => { e.stopPropagation(); o.remove!.run(s); } }, "×") : star,
          o.player ? el("button", { type: "button", class: "nrd-ico", title: t("Ouvir a partir desta", "Listen from this one"), "aria-label": t("Ouvir a partir desta", "Listen from this one"),
            onclick: (e: Event) => { e.stopPropagation(); o.player!.play(i); } }, "▶") : null));
    })));
}

/** A screen's scrolling page with its keyboard cursor and number keys; `rows()` is what the numbers open. */
function page(v: View, rows: () => any[]): HTMLElement {
  const host = el("div", { class: "nrd" });
  v.body.replaceChildren(host);
  rowCursor(v, host);
  numberKeys(v, (n) => (rows()[n - 1] ? (open(v, rows(), n - 1), true) : false));
  return host;
}

const savedKeys = async (v: View): Promise<Set<string>> => {
  try {
    return new Set((await get(v, "/api/newsread/reads", {})).later.map((x: any) => x.key as string));
  } catch {
    return new Set();
  }
};

const exportStories = (v: View, name: string, rows: () => any[]) => v.setExport(() => ({
  name, header: ["#", "title", "publisher", "tickers", "outlets", "items", "attention", "when", "url"],
  rows: rows().map((s, i) => [i + 1, s.title, s.publisher, (s.tickers ?? []).join(" "), s.outlets ?? null, s.items ?? null, s.attention ?? null, s.latest ?? s.last ?? null, s.url ?? null]),
}));

/** A list fed by /api/newsread/top with a player, refreshed every two minutes. */
function attentionList(v: View, o: { params: () => Record<string, string | number | undefined>; name: string; above?: (d: any) => HTMLElement | null; nothing?: string }) {
  let data: any = null;
  let saved = new Set<string>();
  const host = page(v, () => data?.stories ?? []);
  const player = narrator(v, { items: () => data?.stories ?? [] });
  const out = el("div");
  host.append(player.el, out);
  loading(v, "RSS");
  async function paint(first = false) {
    try {
      const [d, keys] = await Promise.all([get(v, "/api/newsread/top", { ...prefParams(), ...o.params() }), first ? savedKeys(v) : Promise.resolve(saved)]);
      data = d;
      saved = keys;
      if (first) v.body.replaceChildren(host);
      fill(out, note(d), o.above?.(d) ?? null, d.stories.length ? storyTable(v, d.stories, { player, saved }) : empty(o.nothing ?? t("Nenhuma matéria nesta janela.", "No story in this window.")));
      status(v, d);
    } catch (e) {
      if (!isAbort(e) && first) showError(v, e);
    }
  }
  void paint(true);
  exportStories(v, o.name, () => data?.stories ?? []);
  v.every(() => 120_000, () => void paint());
}

// ------------------------------------------------------------------ TNI

const quoted = (s: string) => (s.includes(" ") ? `"${s}"` : s);
/** Terms as typed: words, or "quoted phrases". */
const words = (s: string) => [...s.matchAll(/"([^"]+)"|(\S+)/g)].map((m) => (m[1] ?? m[2]).trim()).filter(Boolean);

function parseTni(tails: string[]) {
  const o = { terms: [] as string[], tickers: "", topic: "", outlet: "", period: "1d", sort: "score" };
  for (const raw of tails) {
    const up = raw.toUpperCase();
    if (PERIODS.some(([id]) => id === raw.toLowerCase())) o.period = raw.toLowerCase();
    else if (up.startsWith("TK:")) o.tickers = up.slice(3);
    else if (up.startsWith("T:")) o.topic = raw.slice(2).toLowerCase();
    else if (up.startsWith("O:")) o.outlet = raw.slice(2).replace(/_/g, " ");
    else if (up.startsWith("SORT:")) o.sort = ["time", "attention"].includes(raw.slice(5).toLowerCase()) ? raw.slice(5).toLowerCase() : "score";
    else o.terms.push(raw.replace(/_/g, " "));
  }
  return o;
}
function tniTails(o: ReturnType<typeof parseTni>): string[] {
  const under = (s: string) => s.replace(/\s+/g, "_");
  return [...o.terms.map(under), o.tickers ? `TK:${o.tickers.replace(/\s+/g, "")}` : "", o.topic ? `T:${o.topic}` : "", o.outlet ? `O:${under(o.outlet)}` : "",
    o.period === "1d" ? "" : o.period.toUpperCase(), o.sort === "score" ? "" : `SORT:${o.sort.toUpperCase()}`].filter(Boolean);
}

register({
  name: "TNI",
  title: ["Principais notícias e busca avançada", "Top news and advanced search"],
  usage: "TNI [termos] [TK:PETR4,VALE3] [T:juros] [O:Valor] [1H|8H|1D|1W|1M] [SORT:TIME|ATTENTION]",
  help: [
    "Principais notícias ordenadas e busca avançada no que o terminal coletou: combine termos (todos; a|b = um ou outro; -x = sem; \"frase entre aspas\"), ativos, tema, veículo e período. Sem filtro é a lista das principais: cobertura (veículos e itens sobre o fato) × quanto é recente × peso da fonte. Não há dados de leitura de terceiros. Cada busca fica no histórico (NSEH). ▶ narra a lista.",
    "Ranked top stories and advanced search over what the terminal collected: combine terms (all of them; a|b = either; -x = without; \"quoted phrase\"), securities, topic, outlet and period. With no filter it is the top list: coverage (outlets and items on the story) × recency × source weight. There is no third-party readership data. Each search goes to the history (NSEH). ▶ narrates the list.",
  ],
  render(v) {
    const o = parseTni(v.ctx.tails);
    const go = (change: Partial<typeof o>) => v.retail(tniTails({ ...o, ...change }));
    const terms = el("input", { class: "field sm nrd-q", value: o.terms.map(quoted).join(" "), placeholder: t("termos", "terms"), "aria-label": t("Termos", "Terms"), spellcheck: "false" });
    const tickers = el("input", { class: "field sm nrd-tkin", value: o.tickers, placeholder: t("ativos: PETR4,VALE3", "securities: PETR4,VALE3"), "aria-label": t("Ativos", "Securities"), spellcheck: "false" });
    const topic = el("select", { class: "field sm", "aria-label": t("Tema", "Topic") }, el("option", { value: "" }, t("Todos os temas", "All topics")),
      o.topic ? el("option", { value: o.topic, selected: true }, o.topic) : null);
    const outlet = el("select", { class: "field sm", "aria-label": t("Veículo", "Outlet") }, el("option", { value: "" }, t("Todos os veículos", "All outlets")),
      o.outlet ? el("option", { value: o.outlet, selected: true }, o.outlet) : null);
    const submit = (e: Event) => {
      e.preventDefault();
      const next = { ...o, terms: words(terms.value), tickers: tickers.value.trim().toUpperCase(), topic: topic.value, outlet: outlet.value };
      recordSearch("tni", tniTails(next).join(" "));
      v.retail(tniTails(next));
    };
    for (const x of [terms, tickers]) x.addEventListener("keydown", (e) => { if (e.key !== "Escape") e.stopPropagation(); });
    topic.addEventListener("change", (e) => submit(e));
    outlet.addEventListener("change", (e) => submit(e));
    bar(v, el("form", { class: "nrd-form", onsubmit: submit }, terms, tickers, topic, outlet, el("button", { type: "submit", class: "btn sm primary" }, t("Buscar", "Search"))),
      periodSeg(o.period, (p) => go({ period: p })),
      seg(t("Ordem", "Order"), [["score", t("Destaque", "Top")], ["attention", t("Atenção", "Attention")], ["time", t("Recentes", "Latest")]], o.sort, (s) => go({ sort: s })),
      link(v, "NSEH", "NSEH", t("Histórico de buscas", "Search history")));
    let filled = false;
    attentionList(v, {
      name: "tni",
      params: () => ({ period: o.period, sort: o.sort, q: o.terms.join(";"), tickers: o.tickers, topic: o.topic, only: o.outlet, limit: 80 }),
      above: (d) => {
        if (!filled) {
          filled = true;
          topic.append(...d.topics.filter((x: any) => x.id !== o.topic).map((x: any) => el("option", { value: x.id }, `${x.label} (${x.n})`)));
          outlet.append(...d.publishers.filter((x: any) => x.publisher.toLowerCase() !== o.outlet.toLowerCase()).map((x: any) => el("option", { value: x.publisher }, `${x.publisher} (${x.n})`)));
        }
        return el("div", { class: "nrd-count muted" }, t(`${d.total} matérias; ${d.stories.length} listadas`, `${d.total} stories; ${d.stories.length} listed`));
      },
    });
  },
});

// ------------------------------------------------------------------ MNI

register({
  name: "MNI",
  title: ["Notícias com mais atenção por tema", "Most-covered news by topic"],
  usage: "MNI [tema] [1H|8H|1D|1W|1M]",
  help: [
    "As matérias com mais atenção do mercado em um tema (juros, câmbio, empresas, energia…) no período. \"Atenção\" é a cobertura da imprensa (veículos e itens sobre o fato), com peso menor quanto mais antigo: o terminal não tem dados de leitura de outros usuários. MNI JUROS 1D.",
    "The stories with the most market attention on a topic (rates, FX, companies, energy…) in the period. \"Attention\" is press coverage (outlets and items on the story), weighted down with age: the terminal has no readership data from other users. MNI JUROS 1D.",
  ],
  render(v) {
    const period = periodIn(v.ctx.tails, readPrefs().period);
    const topic = v.ctx.tails.map((x) => x.toLowerCase()).find((x) => !PERIODS.some(([id]) => id === x)) ?? "";
    const go = (tp: string, p: string) => v.retail([tp.toUpperCase(), p.toUpperCase()].filter(Boolean));
    bar(v, periodSeg(period, (p) => go(topic, p)));
    attentionList(v, {
      name: "mni",
      params: () => ({ period, sort: "attention", topic, limit: 30 }),
      above: (d) => el("div", { class: "chips nrd-chips" },
        el("button", { type: "button", class: "chip", "aria-pressed": String(!topic), onclick: () => go("", period) }, t("Todos", "All")),
        ...d.topics.map((x: any) => el("button", { type: "button", class: "chip", "aria-pressed": String(x.id === topic), onclick: () => go(x.id, period) }, `${x.label} ${x.n}`))),
    });
  },
});

// ------------------------------------------------------------------ READ

register({
  name: "READ",
  title: ["Mais cobertas, suas leituras e ler depois", "Most covered, your reads and read later"],
  tails: ["MINE", "LATER", "1H", "8H", "1D", "1W", "1M"],
  usage: "READ [1H|8H|1D|1W|1M] | READ MINE | READ LATER",
  help: [
    "Três listas. Mercado: as 15 matérias com mais atenção do período (cobertura da imprensa — não é contagem de leitores). MINE: o que você abriu neste computador, com quantas vezes. LATER: o que marcou com ☆ para ler depois. As listas pessoais ficam só neste computador e podem ser apagadas aqui ou no NZPD.",
    "Three lists. Market: the 15 most-covered stories of the period (press coverage — not a reader count). MINE: what you opened on this computer, and how often. LATER: what you marked with ☆ to read later. The personal lists stay on this computer only and can be erased here or in NZPD.",
  ],
  render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const tab = tails.includes("MINE") ? "MINE" : tails.includes("LATER") ? "LATER" : "";
    const period = periodIn(tails, readPrefs().period);
    const tabs = seg(t("Lista", "List"), [["", t("Mercado", "Market")], ["MINE", t("Minhas leituras", "My reads")], ["LATER", t("Ler depois", "Read later")]], tab,
      (id) => v.retail(id ? [id] : []));
    if (!tab) {
      bar(v, tabs, periodSeg(period, (p) => v.retail([p.toUpperCase()])));
      attentionList(v, { name: "read", params: () => ({ period, sort: "attention", limit: 15 }) });
      return;
    }
    let rows: any[] = [];
    let order: "last" | "most" = "last";
    const host = page(v, () => rows);
    const player = narrator(v, { items: () => rows });
    const out = el("div");
    host.append(player.el, out);
    const act = async (path: string, body: unknown) => {
      try { await post(path, body); await paint(); } catch (e) { toast(errText(e)); }
    };
    const clearButton = () => el("button", { type: "button", class: "btn sm danger", onclick: () => {
      if (!confirm(tab === "MINE" ? t("Apagar todo o histórico de leitura?", "Erase the whole reading history?") : t("Esvaziar a lista Ler depois?", "Empty the Read later list?"))) return;
      void act(tab === "MINE" ? "/api/newsread/reads/clear" : "/api/newsread/later/clear", {});
    } }, t("Apagar tudo", "Erase all"));
    async function paint() {
      try {
        const d = await get(v, "/api/newsread/reads", {});
        player.stop();
        rows = tab === "LATER" ? d.later : order === "most" ? d.most : d.reads;
        fill(out, el("div", { class: "nrd-row" },
          el("span", { class: "nrd-note" }, t("Pessoal: guardado só neste computador.", "Personal: kept on this computer only."),
            tab === "MINE" && !readPrefs().track ? t(" O registro está desligado (NZPD).", " Recording is off (NZPD).") : ""),
          tab === "MINE" ? seg(t("Ordem", "Order"), [["last", t("Recentes", "Recent")], ["most", t("Mais reabertas", "Most reopened")]], order, (id) => { order = id as "last" | "most"; void paint(); }) : null,
          rows.length ? clearButton() : null),
        rows.length ? storyTable(v, rows, { player, measure: tab === "MINE" ? "reads" : "none",
          remove: tab === "MINE" ? { title: t("Tirar do histórico", "Remove from history"), run: (s) => void act("/api/newsread/reads/delete", { key: s.key }) }
            : { title: t("Tirar de Ler depois", "Remove from Read later"), run: (s) => void act("/api/newsread/later", { story: logged(s), on: false }) } })
          : empty(tab === "MINE" ? t("Nada lido ainda: abra uma matéria em TNI, MNI ou READ.", "Nothing read yet: open a story in TNI, MNI or READ.")
            : t("Nada guardado: marque ☆ em uma matéria.", "Nothing saved: mark a story with ☆.")));
        v.status({ source: t("Neste computador", "This computer") });
      } catch (e) {
        if (!isAbort(e)) showError(v, e);
      }
    }
    bar(v, tabs);
    exportStories(v, tab === "MINE" ? "read-mine" : "read-later", () => rows);
    void paint();
  },
});

// ------------------------------------------------------------------ NRR

register({
  name: "NRR",
  title: ["Empresas e temas com mais atenção", "Companies and topics by attention"],
  tails: ["TOPIC", "1H", "8H", "1D", "1W", "1M"],
  usage: "NRR [TOPIC] [1H|8H|1D|1W|1M]",
  help: [
    "Duas tabelas: as 10 empresas (ou temas) com mais cobertura no período e as 10 em que ela mais cresceu contra o período anterior, cada uma com sua matéria principal. A medida é o tamanho da cobertura (veículos e itens), não leitores. Se o arquivo ainda não cobre o período anterior inteiro, a tela avisa e o crescimento não vale como comparação.",
    "Two tables: the 10 companies (or topics) with the most coverage in the period and the 10 where it grew most against the period before, each with its main story. The measure is the size of the coverage (outlets and items), not readers. While the archive does not yet cover the whole earlier period the screen says so, and the growth is not a fair comparison.",
  ],
  render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const by = tails.includes("TOPIC") ? "topic" : "company";
    const period = periodIn(tails, "1d");
    const go = (b: string, p: string) => v.retail([b === "topic" ? "TOPIC" : "", p.toUpperCase()].filter(Boolean));
    bar(v, seg(t("Agrupar por", "Group by"), [["company", t("Empresas", "Companies")], ["topic", t("Temas", "Topics")]], by, (b) => go(b, period)), periodSeg(period, (p) => go(by, p)));
    let stories: any[] = [];
    const host = page(v, () => stories);
    loading(v, "RSS");
    const name = (r: any) => (by === "company" ? link(v, r.id, `TNI TK:${r.id} ${period.toUpperCase()}`, t(`Notícias de ${r.id}`, `News on ${r.id}`))
      : link(v, r.label, `TNI T:${r.id} ${period.toUpperCase()}`));
    const tableOf = (title: string, rows: any[], offset: number) => el("section", { class: "nrd-col" }, el("div", { class: "sect" }, title),
      rows.length ? el("table", { class: "grid nrd-grid" },
        el("thead", {}, el("tr", {}, el("th", {}, by === "company" ? t("Ativo", "Security") : t("Tema", "Topic")), el("th", { class: "r" }, t("Agora", "Now")),
          el("th", { class: "r" }, t("Antes", "Before")), el("th", { class: "r" }, t("Variação", "Change")), el("th", {}, t("Matéria principal", "Main story")))),
        el("tbody", {}, ...rows.map((r, i) => el("tr", { "data-row": "", "data-key": `${offset}:${r.id}`, tabindex: "-1", onclick: () => open(v, stories, offset + i) },
          el("td", {}, name(r)), el("td", { class: "r" }, num(r.total, 1)), el("td", { class: "r muted" }, num(r.previous, 1)),
          el("td", { class: `r ${r.change > 0 ? "up" : r.change < 0 ? "down" : ""}` }, `${r.change > 0 ? "+" : ""}${num(r.change, 1)}`),
          el("td", { class: "nrd-title", title: `${r.story.publisher} · ${r.n}` }, r.story.title)))))
        : empty(t("Nada nesta janela.", "Nothing in this window.")));
    async function paint(first = false) {
      try {
        const d = await get(v, "/api/newsread/rank", { ...prefParams(), by, period });
        stories = [...d.top, ...d.rising].map((r: any) => r.story);
        if (first) v.body.replaceChildren(host);
        fill(host, note(d), d.base_short ? el("div", { class: "nrd-warn" }, t("O arquivo ainda não cobre o período anterior inteiro: a variação está superestimada.",
          "The archive does not yet cover the whole earlier period: the change is overstated.")) : null,
          el("div", { class: "nrd-cols" }, tableOf(t("Mais cobertura", "Most coverage"), d.top, 0), tableOf(t("Maior aumento", "Largest increase"), d.rising, d.top.length)));
        v.setExport(() => ({ name: "nrr", header: ["list", "id", "now", "before", "change", "story"],
          rows: [...d.top.map((r: any) => ["top", r.id, r.total, r.previous, r.change, r.story.title]), ...d.rising.map((r: any) => ["rising", r.id, r.total, r.previous, r.change, r.story.title])] }));
        status(v, d);
      } catch (e) {
        if (!isAbort(e) && first) showError(v, e);
      }
    }
    void paint(true);
    v.every(() => 180_000, () => void paint());
  },
});

// ------------------------------------------------------------------ STNI

register({
  name: "STNI",
  title: ["Notícias principais por ativo e buscas sugeridas", "Stock top news and suggested searches"],
  tails: ["1H", "8H", "1D", "1W", "1M"],
  usage: "STNI [1H|8H|1D|1W|1M]",
  help: [
    "No alto, buscas sugeridas com os temas que se repetem nas manchetes agora (um clique abre o TNI). Abaixo, as matérias principais agrupadas por ativo, com a variação do dia quando há cotação. A ordem é cobertura × recência × peso da fonte, sem dados de leitura.",
    "At the top, suggested searches from the themes repeating in the headlines now (a click opens TNI). Below, the top stories grouped by security, with the day's price move when there is a quote. The order is coverage × recency × source weight, with no readership data.",
  ],
  render(v) {
    const period = periodIn(v.ctx.tails, "1d");
    bar(v, periodSeg(period, (p) => v.retail([p.toUpperCase()])));
    let flat: any[] = [];
    const host = page(v, () => flat);
    const player = narrator(v, { items: () => flat });
    const suggested = el("div", { class: "chips nrd-chips" });
    const out = el("div");
    host.append(player.el, suggested, out);
    loading(v, "RSS");
    const under = (s: string) => s.replace(/\s+/g, "_");
    async function themes() {
      try {
        const d = await get(v, "/api/top/themes", { edition: "ALL" });
        fill(suggested, el("span", { class: "nrd-k" }, t("Buscas sugeridas", "Suggested searches")),
          ...d.themes.slice(0, 12).map((x: any) => el("button", { type: "button", class: "chip", title: x.headline ?? "",
            onclick: () => v.run(`TNI ${x.terms.map(under).join(" ")}`) }, `${x.label} ${x.events}`)),
          d.themes.length ? null : el("span", { class: "muted" }, t("nenhum tema se repete agora", "no theme repeats now")));
      } catch {
        /* suggestions are an extra: the list stands without them */
      }
    }
    async function quotes(ids: string[], cells: Map<string, HTMLElement>) {
      if (!ids.length) return;
      try {
        const d = await get(v, "/api/quotes", { ids: ids.join(",") });
        for (const r of d.rows) {
          const cell = cells.get(r.id);
          if (!cell) continue;
          cell.textContent = r.pct == null ? "—" : `${num(r.last, 2)}  ${pct(r.pct, 2)}`;
          cell.className = `nrd-px ${r.pct > 0 ? "up" : r.pct < 0 ? "down" : ""}`;
          cell.title = r.error ?? (r.date ? `${t("fechamento ou último de", "close or last of")} ${r.date}` : "");
        }
      } catch {
        for (const c of cells.values()) c.textContent = "—";
      }
    }
    async function paint(first = false) {
      try {
        const d = await get(v, "/api/newsread/stocks", { ...prefParams(), period });
        flat = d.groups.flatMap((g: any) => g.stories);
        if (first) v.body.replaceChildren(host);
        const cells = new Map<string, HTMLElement>();
        let n = 0;
        fill(out, note(d), ...(d.groups.length ? d.groups.map((g: any) => {
          const px = el("span", { class: "nrd-px muted" }, "…");
          cells.set(g.ticker, px);
          return el("section", { class: "nrd-group" },
            el("div", { class: "sect nrd-ghead" }, link(v, g.ticker, `${g.ticker} CHART 1M`), px,
              el("span", { class: "muted" }, t(`${g.n} matérias`, `${g.n} stories`)), link(v, "GPMR", `GPMR ${g.ticker}`), link(v, "TNI", `TNI TK:${g.ticker} ${period.toUpperCase()}`)),
            ...g.stories.map((s: any) => {
              const i = n++;
              return el("div", { class: "nrd-line", "data-row": "", "data-key": `${g.ticker}:${s.key}`, tabindex: "-1", title: s.summary ?? "", onclick: () => open(v, flat, i) },
                el("span", { class: "muted" }, String(i + 1)), el("span", { class: "nrd-title" }, s.title),
                el("span", { class: "muted" }, `${s.publisher}${s.outlets > 1 ? ` +${s.outlets - 1}` : ""}`), el("span", { class: "muted" }, clock(s.latest, tz())));
            }));
        }) : [empty(t("Nenhuma matéria cita um ativo nesta janela.", "No story names a security in this window."))]));
        status(v, d);
        void quotes(d.groups.map((g: any) => g.ticker).slice(0, 40), cells);
      } catch (e) {
        if (!isAbort(e) && first) showError(v, e);
      }
    }
    exportStories(v, "stni", () => flat);
    void paint(true);
    void themes();
    v.every(() => 180_000, () => void paint());
  },
});

// ------------------------------------------------------------------ NZPD

register({
  name: "NZPD",
  title: ["Preferências de notícias", "News preferences"],
  usage: "NZPD",
  help: [
    "Preferências das telas TNI, STNI, MNI, READ, NRR e TTS: período padrão, idioma, veículos que não aparecem, registro do que você lê, velocidade da narração e apagar os históricos. Muda só o que essas telas mostram; a coleta dos feeds é configurada em TOP → Sources.",
    "Preferences of the TNI, STNI, MNI, READ, NRR and TTS screens: default period, language, outlets left out, whether your reading is recorded, narration speed, and erasing the histories. It changes only what these screens show; feed collection is configured in TOP → Sources.",
  ],
  async render(v) {
    bar(v);
    loading(v, "RSS");
    let pubs: { publisher: string; n: number }[] = [];
    try {
      pubs = (await get(v, "/api/newsread/top", { period: "1w", limit: 1 })).publishers;
    } catch (e) {
      if (isAbort(e)) return;
    }
    const p = readPrefs();
    const hidden = new Set(p.hidden);
    const names = [...new Set([...pubs.map((x) => x.publisher), ...hidden])];
    const count = new Map(pubs.map((x) => [x.publisher, x.n]));
    const row = (label: string, control: HTMLElement) => el("div", { class: "nrd-pref" }, el("span", { class: "nrd-k" }, label), control);
    const choose = (label: string, options: [string, string][], current: string, pick: (x: string) => void) => row(label,
      el("select", { class: "field sm", "aria-label": label, onchange: (e: Event) => { pick((e.target as HTMLSelectElement).value); toast(t("Salvo", "Saved")); } },
        ...options.map(([id, text]) => el("option", { value: id, selected: id === current }, text))));
    const check = (label: string, on: boolean, change: (x: boolean) => void) =>
      el("label", { class: "nrd-check" }, el("input", { type: "checkbox", checked: on, onchange: (e: Event) => change((e.target as HTMLInputElement).checked) }), ` ${label}`);
    const erase = (label: string, path: string) => el("button", { type: "button", class: "btn sm danger", onclick: async () => {
      if (!confirm(`${label}?`)) return;
      try { await post(path, {}); toast(t("Apagado", "Erased")); } catch (e) { toast(errText(e)); }
    } }, label);
    v.body.replaceChildren(el("div", { class: "nrd nrd-prefs" },
      el("div", { class: "sect" }, t("Exibição", "Display")),
      choose(t("Período padrão (MNI, READ)", "Default period (MNI, READ)"), PERIODS, p.period, (x) => saveReadPrefs({ period: x as typeof p.period })),
      choose(t("Idioma das matérias", "Story language"), [["", t("Todos", "All")], ["pt", "Português"], ["en", "English"]], p.lang, (x) => saveReadPrefs({ lang: x as typeof p.lang })),
      choose(t("Velocidade da narração", "Narration speed"), [0.75, 1, 1.25, 1.5, 1.75].map((r) => [String(r), `${r}×`] as [string, string]), String(p.rate), (x) => saveReadPrefs({ rate: Number(x) })),
      el("div", { class: "sect" }, t("Veículos listados", "Outlets listed")),
      names.length ? el("div", { class: "nrd-checks" }, ...names.map((name) => check(`${name}${count.has(name) ? ` (${count.get(name)})` : ""}`, !hidden.has(name), (on) => {
        if (on) hidden.delete(name); else hidden.add(name);
        saveReadPrefs({ hidden: [...hidden] });
      }))) : empty(t("Nenhum veículo coletado na última semana.", "No outlet collected in the last week.")),
      el("div", { class: "sect" }, t("Privacidade", "Privacy")),
      el("div", { class: "nrd-pref" }, check(t("Registrar as matérias que eu abro (só neste computador)", "Record the stories I open (on this computer only)"), p.track, (on) => saveReadPrefs({ track: on }))),
      el("div", { class: "nrd-row" }, erase(t("Apagar histórico de leitura", "Erase reading history"), "/api/newsread/reads/clear"),
        erase(t("Esvaziar Ler depois", "Empty Read later"), "/api/newsread/later/clear"), erase(t("Apagar histórico de buscas", "Erase search history"), "/api/newsread/searches/clear"))));
    v.status({ source: t("Neste computador", "This computer") });
  },
});

// ------------------------------------------------------------------ NSEH

const OPERATORS: [string, string, string][] = [
  ["petrobras dividendo", "as duas palavras (prefixo automático: dividend acha dividendos)", "both words (automatic prefix: dividend finds dividends)"],
  ["\"banco central\"", "frase exata", "exact phrase"],
  ["-rumor", "exclui o termo", "leaves the term out"],
  ["selic|copom", "um ou outro", "either one"],
  ["F:NEWS,BI,CVM,SEC,DOC", "tipos de fonte (NSE)", "source kinds (NSE)"],
  ["TK:PETR4", "por ativo (NSE, TNI)", "by security (NSE, TNI)"],
  ["O:Valor", "por veículo (NSE, TNI)", "by outlet (NSE, TNI)"],
  ["D:2026-11-01  U:2026-11-30", "de / até (NSE)", "from / to (NSE)"],
  ["ORD:DATA", "ordem por data (NSE)", "order by date (NSE)"],
  ["T:juros  SORT:TIME", "tema e ordem (TNI)", "topic and order (TNI)"],
];

register({
  name: "NSEH",
  title: ["Histórico de buscas e ajuda da busca", "Search history and search help"],
  usage: "NSEH",
  help: [
    "As buscas de notícias que você fez (um clique repete), guardadas só neste computador, e a tabela dos operadores de busca do NSE e do TNI. A caixa do alto abre o NSE com a busca e a registra.",
    "The news searches you ran (a click runs one again), kept on this computer only, and the table of NSE and TNI search operators. The box at the top opens NSE with the search and records it.",
  ],
  render(v) {
    const q = el("input", { class: "field sm nrd-q", placeholder: t("nova busca no NSE", "new NSE search"), "aria-label": t("Buscar", "Search"), spellcheck: "false" });
    q.addEventListener("keydown", (e) => { if (e.key !== "Escape") e.stopPropagation(); });
    bar(v, el("form", { class: "nrd-form", onsubmit: (e: Event) => {
      e.preventDefault();
      const tails = q.value.trim().split(/\s+/).filter(Boolean);
      if (!tails.length) return;
      recordNse(tails);
      v.run(`NSE ${tails.join(" ")}`);
    } }, q, el("button", { type: "submit", class: "btn sm primary" }, t("Buscar", "Search"))));
    const history = el("div");
    v.body.replaceChildren(el("div", { class: "nrd" }, history, el("div", { class: "sect" }, t("Operadores de busca", "Search operators")),
      el("table", { class: "grid nrd-grid" }, el("tbody", {}, ...OPERATORS.map(([op, pt, en]) => el("tr", {}, el("td", { class: "nrd-op" }, op), el("td", {}, t(pt, en))))))));
    const act = async (path: string, body: unknown) => {
      try { await post(path, body); await paint(); } catch (e) { toast(errText(e)); }
    };
    async function paint() {
      try {
        const d = await get(v, "/api/newsread/searches", {});
        fill(history, el("div", { class: "sect" }, t("Suas buscas", "Your searches")),
          d.searches.length ? el("table", { class: "grid nrd-grid" },
            el("thead", {}, el("tr", {}, el("th", {}, t("Tela", "Screen")), el("th", {}, t("Busca", "Search")), el("th", { class: "r" }, t("Vezes", "Times")), el("th", { class: "r" }, t("Última", "Last")), el("th", {}, ""))),
            el("tbody", {}, ...d.searches.map((s: any) => {
              const run = () => v.run(`${s.kind === "tni" ? "TNI" : "NSE"} ${s.words}`);
              return el("tr", { tabindex: "0", class: "nrd-click", onclick: run, onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") run(); } },
                el("td", {}, s.kind.toUpperCase()), el("td", { class: "nrd-title" }, s.words), el("td", { class: "r" }, String(s.n)), el("td", { class: "r muted" }, dateTime(s.last)),
                el("td", { class: "nrd-acts" }, el("button", { type: "button", class: "nrd-ico", title: t("Apagar", "Delete"), "aria-label": t("Apagar", "Delete"),
                  onclick: (e: Event) => { e.stopPropagation(); void act("/api/newsread/searches/delete", { kind: s.kind, words: s.words }); } }, "×")));
            }))) : empty(t("Nenhuma busca registrada.", "No search recorded.")),
          d.searches.length ? el("div", { class: "nrd-row" }, el("button", { type: "button", class: "btn sm danger", onclick: () => {
            if (confirm(t("Apagar todo o histórico de buscas?", "Erase the whole search history?"))) void act("/api/newsread/searches/clear", {});
          } }, t("Apagar histórico", "Erase history"))) : null);
        v.status({ source: t("Neste computador", "This computer") });
      } catch (e) {
        if (!isAbort(e)) fill(history, el("div", { class: "down" }, errText(e)));
      }
    }
    void paint();
  },
});

// ------------------------------------------------------------------ TTS

register({
  name: "TTS",
  title: ["Narração das notícias", "News narration"],
  tails: ["1H", "8H", "1D", "1W", "1M"],
  usage: "TTS [1H|8H|1D|1W|1M]",
  help: [
    "Lê em voz alta as principais notícias (manchete e lead), com pausar, anterior, próxima e velocidade. Usa só as vozes instaladas no computador (nada é enviado para fora); sem voz no idioma, a tela avisa. O ▶ de cada lista do TNI, MNI, READ e STNI faz o mesmo.",
    "Reads the top stories aloud (headline and lead), with pause, previous, next and speed. It uses only voices installed on the computer (nothing is sent anywhere); without a voice for the language the screen says so. The ▶ of the TNI, MNI, READ and STNI lists does the same.",
  ],
  render(v) {
    const period = periodIn(v.ctx.tails, "8h");
    bar(v, periodSeg(period, (p) => v.retail([p.toUpperCase()])));
    let rows: any[] = [];
    const host = page(v, () => rows);
    const out = el("div");
    const player = narrator(v, {
      items: () => rows,
      onPlay: (i) => out.querySelectorAll("tbody tr").forEach((tr, k) => tr.classList.toggle("nrd-playing", k === i)),
    });
    player.el.classList.add("big");
    host.append(player.el, out);
    loading(v, "RSS");
    void (async () => {
      try {
        const d = await get(v, "/api/newsread/top", { ...prefParams(), period, sort: "score", limit: 20 });
        rows = d.stories;
        v.body.replaceChildren(host);
        player.stop();
        fill(out, note(d), rows.length ? storyTable(v, rows, { player }) : empty(t("Nenhuma matéria nesta janela.", "No story in this window.")));
        status(v, d);
      } catch (e) {
        if (!isAbort(e)) showError(v, e);
      }
    })();
  },
});

// ------------------------------------------------------------------ GPMR

register({
  name: "GPMR",
  title: ["Gráfico do ativo mais noticiado", "Chart of the most-covered security"],
  tails: ["1H", "8H", "1D", "1W", "1M"],
  usage: "GPMR [ativo] [1H|8H|1D|1W|1M]",
  help: [
    "Gráfico de preço do ativo com mais atenção nas notícias do período (ou do ativo pedido), com um marcador em cada dia que teve matéria e o número delas. Abaixo, as matérias. O arquivo de notícias guarda até 60 dias, então não há marcadores antes disso.",
    "Price chart of the security with the most attention in the period's news (or of the one asked), with a marker on each day that had stories and their count. The stories are below. The news archive keeps up to 60 days, so there are no markers before that.",
  ],
  render(v) {
    const period = periodIn(v.ctx.tails, "1d");
    const want = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => !PERIODS.some(([id]) => id === x.toLowerCase())) ?? v.ctx.security ?? "";
    const go = (ticker: string, p: string) => v.retail([ticker, p.toUpperCase()].filter(Boolean));
    let stories: any[] = [];
    const host = page(v, () => stories);
    loading(v, "RSS");
    void (async () => {
      try {
        const d = await get(v, "/api/newsread/gpmr", { period, ticker: want });
        stories = d.stories;
        bar(v, periodSeg(period, (p) => go(want, p)),
          el("div", { class: "chips" }, ...d.candidates.map((c: any) => el("button", { type: "button", class: "chip", "aria-pressed": String(c.ticker === d.ticker),
            title: t(`${c.n} matérias · atenção ${num(c.attention, 1)}`, `${c.n} stories · attention ${num(c.attention, 1)}`), onclick: () => go(c.ticker, period) }, c.ticker))),
          d.ticker ? link(v, t("Abrir no CHART", "Open in CHART"), `${d.ticker} CHART 3M`) : null);
        v.body.replaceChildren(host);
        status(v, d);
        if (!d.ticker) {
          fill(host, note(d), empty(t("Nenhuma matéria da janela cita um ativo.", "No story in the window names a security.")));
          return;
        }
        const box = el("div", { class: "nrd-chart" });
        const list = stories.length ? storyTable(v, stories, { measure: "attention" }) : empty(t("Sem matérias sobre este ativo no arquivo.", "No story on this security in the archive."));
        fill(host, el("div", { class: "nrd-row" }, el("strong", {}, d.ticker),
          el("span", { class: "nrd-note" }, d.picked ? t("o ativo com mais atenção na janela", "the security with the most attention in the window") : t("ativo escolhido", "chosen security"))),
          box, note(d), list);
        exportStories(v, "gpmr", () => stories);
        let bars: { date: string; close: number }[] = [];
        try {
          const px = await get(v, `/api/prices/${encodeURIComponent(d.ticker)}`, { years: 1 });
          bars = (px.bars ?? []).filter((b: any) => b.close != null).slice(-130);
        } catch (e) {
          if (isAbort(e)) return;
          box.replaceChildren(empty(`${t("Sem preços para este ativo", "No prices for this security")}: ${errText(e)}`));
          return;
        }
        if (!bars.length) { box.replaceChildren(empty(t("Sem preços para este ativo.", "No prices for this security."))); return; }
        let chart: ReturnType<typeof makeChart> | null = null;
        let series: any = null, markers: ReturnType<typeof createSeriesMarkers> | null = null;
        const counts = new Map<string, number>();
        for (const [day, x] of Object.entries(d.days as Record<string, { n: number }>)) {
          if (day < bars[0].date) continue;
          const at = bars.find((b) => b.date >= day)?.date ?? bars[bars.length - 1].date; // a weekend's news lands on the next session
          counts.set(at, (counts.get(at) ?? 0) + x.n);
        }
        const colour = () => {
          series.applyOptions({ color: cssVar("--chart-line") });
          markers!.setMarkers([...counts].sort(([a], [b]) => (a < b ? -1 : 1)).map(([time, n]): SeriesMarker<Time> =>
            ({ time: time as Time, position: "aboveBar", shape: "circle", color: cssVar("--warn"), text: String(n) })));
        };
        requestAnimationFrame(() => {
          if (!box.isConnected || v.signal.aborted) return;
          chart = makeChart(v, box);
          series = chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false });
          series.setData(bars.map((b) => ({ time: b.date as Time, value: b.close })));
          markers = createSeriesMarkers(series, []);
          colour();
          chart.timeScale().fitContent();
          v.onDispose(onThemeChange(() => { if (box.isConnected) colour(); }));
        });
      } catch (e) {
        if (!isAbort(e)) showError(v, e);
      }
    })();
  },
});
