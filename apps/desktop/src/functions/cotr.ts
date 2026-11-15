// COTR — Commitment of Traders (reference: the user's "COT" capture, 2026-11-11). Who is long and who is short every
// futures market in the CFTC's weekly legacy futures-only report (worker: cotscreen.py, GET /api/cftc/cot and
// /api/cftc/cot/<code>). Left: every contract of the latest report, filtered by category (All, FX, Energy, Metals,
// Rates, Ags, Other) or searched, with the speculators' and commercials' net. Right: the chosen contract's net of
// speculators (non-commercial), commercials and retail (non-reportable) with the week's change, the long / short /
// spread breakdown with each class's long share and the open interest, and 52 weeks of the three nets as lines.
// The code COT is the multi-asset quote table (quotes.ts), hence COTR. Tails: COTR [FX|ENERGY|METALS|RATES|AGS|OTHER]
// [<CFTC code>]. The chosen contract, category and the hidden list are remembered per user (localStorage).
import "./cotr.css";
import { api } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { load, save } from "../state";
import type { ExportData, View } from "../types";
import { el, fill, loading, showError, sourceBadge, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";

type N = number | null | undefined;
interface Item {
  code: string; label: string; pt: string | null; en: string | null; known: boolean; exchange: string; cftc_name: string;
  cat: string; oi: N; spec: N; comm: N; retail: N; spec_chg: N; comm_chg: N; retail_chg: N;
}
interface Klass { key: string; pt: string; en: string; long: N; short: N; spread: N; net: N; chg: N; chg_pct: N; long_share: N }
interface Detail {
  code: string; label: string; pt: string | null; en: string | null; exchange: string; cftc_name: string; units: string | null;
  cat: string; cat_pt: string; cat_en: string; as_of: string; oi: N; oi_chg: N; oi_chg_pct: N; classes: Klass[];
  history: { dates: string[]; spec: N[]; comm: N[]; retail: N[]; oi: N[] };
  report: { stale: boolean; weeks_behind: number | null }; source: string; ingested_at: string | null; stale: boolean;
}

const CATS: [key: string, pt: string, en: string][] = [
  ["ALL", "Todos", "All"], ["FX", "FX", "FX"], ["ENERGY", "Energia", "Energy"], ["METALS", "Metais", "Metals"],
  ["RATES", "Juros", "Rates"], ["AGS", "Agro", "Ags"], ["OTHER", "Outros", "Other"],
];
const CODE = /^[0-9A-Z]{5}[0-9A-Z+]$/;
const KEY = "pbb.cotr";
interface Saved { code?: string; cat?: string; hide?: boolean }

/** The class lines of the chart and its legend (speculative green, commercial blue, retail grey — the reference). */
const LINES: [key: "spec" | "comm" | "retail", pt: string, en: string, color: string][] = [
  ["spec", "Especuladores", "Speculative", "var(--series-3)"],
  ["comm", "Comerciais", "Commercial", "var(--series-1)"],
  ["retail", "Varejo", "Retail", "var(--text-secondary)"],
];

/** Compact K / M / B (the reference's style in both languages; decimals follow the locale): 128300 → 128.3K. */
function kfmt(x: N): string {
  if (x == null) return "—";
  const a = Math.abs(x);
  const [d, u] = a >= 1e9 ? [1e9, "B"] : a >= 1e6 ? [1e6, "M"] : a >= 1e3 ? [1e3, "K"] : [1, ""];
  return `${x < 0 ? "-" : ""}${num(a / d, u ? 1 : 0)}${u}`;
}
const sg = (x: N) => (x == null ? "—" : `${x > 0 ? "+" : ""}${kfmt(x)}`);
const pc = (x: N) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 1)}%`);
const updn = (x: N) => (x == null || x === 0 ? "" : x > 0 ? "cotr-up" : "cotr-down");
const nameOf = (o: { pt: string | null; en: string | null }) => (o.en ? t(o.pt ?? o.en, o.en) : null);
/** '+' (the CFTC's consolidated rows, 13874+) travels as '_' in the path. */
const pathCode = (code: string) => code.replace(/\+/g, "_");

let listMemo: { at: number; d: any } | null = null;
const detailMemo = new Map<string, { at: number; d: Detail }>();

async function getList(v: View): Promise<any> {
  if (listMemo && Date.now() - listMemo.at < 60_000) return listMemo.d;
  const d = await api("/api/cftc/cot", { signal: v.signal, timeoutMs: 120_000 });
  listMemo = { at: Date.now(), d };
  return d;
}

async function getDetail(code: string, signal: AbortSignal): Promise<Detail> {
  const hit = detailMemo.get(code);
  if (hit && Date.now() - hit.at < 60_000) return hit.d;
  const d = await api<Detail>(`/api/cftc/cot/${encodeURIComponent(pathCode(code))}`, { signal, timeoutMs: 120_000 });
  detailMemo.set(code, { at: Date.now(), d });
  return d;
}

// ---------------------------------------------------------------- chart (inline SVG, redrawn on resize / theme)

const SVG = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>): SVGElementTagNameMap[K] {
  const e = document.createElementNS(SVG, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  return e;
}

/** Round tick step for a span (1, 2, 2.5, 5 × 10^k), about `n` ticks. */
function step(span: number, n = 5): number {
  const raw = span / n;
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? 10 * p;
}

function drawChart(box: HTMLElement, tip: HTMLElement, h: Detail["history"]) {
  const W = Math.max(box.clientWidth, 280);
  const H = Math.max(box.clientHeight, 200);
  const padL = 64, padR = 14, padT = 12, padB = 26;
  const n = h.dates.length;
  const vals = LINES.flatMap(([k]) => h[k]).filter((x): x is number => x != null);
  box.replaceChildren();
  if (!n || !vals.length) {
    box.append(el("div", { class: "cotr-empty" }, t("Sem histórico", "No history")));
    return;
  }
  let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  if (lo === hi) { lo -= 1; hi += 1; }
  const st = step(hi - lo);
  lo = Math.floor(lo / st) * st;
  hi = Math.ceil(hi / st) * st;
  const x = (i: number) => padL + (n === 1 ? 0 : (i / (n - 1)) * (W - padL - padR));
  const y = (v: number) => padT + ((hi - v) / (hi - lo)) * (H - padT - padB);
  const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "cotr-svg" });
  for (let v = lo; v <= hi + st / 2; v += st) {
    const yy = y(v);
    root.append(svg("line", { x1: padL, x2: W - padR, y1: yy, y2: yy, class: v === 0 ? "cotr-zero" : "cotr-grid" }));
    const lab = svg("text", { x: padL - 8, y: yy + 4, "text-anchor": "end", class: "cotr-axis" });
    lab.textContent = v === 0 ? "0" : `${v > 0 ? "+" : ""}${kfmt(v)}`;
    root.append(lab);
  }
  // month labels: the first report of every other month
  let lastM = "";
  h.dates.forEach((d, i) => {
    const m = d.slice(0, 7);
    if (m === lastM) return;
    lastM = m;
    if (i === 0 || Number(d.slice(5, 7)) % 2) return;
    const lab = svg("text", { x: x(i), y: H - 8, "text-anchor": "middle", class: "cotr-axis" });
    lab.textContent = new Intl.DateTimeFormat(t("pt-BR", "en-US"), { month: "short", year: "2-digit" }).format(new Date(`${d}T12:00:00Z`));
    root.append(lab);
  });
  for (const [k, , , color] of LINES) {
    const pts = h[k];
    let dpath = "";
    let pen = false;
    pts.forEach((v, i) => {
      if (v == null) { pen = false; return; }
      dpath += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    root.append(svg("path", { d: dpath, fill: "none", stroke: color, "stroke-width": 1.6, "stroke-linejoin": "round" }));
    const lastI = pts.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0).pop();
    if (lastI != null) root.append(svg("circle", { cx: x(lastI), cy: y(pts[lastI] as number), r: 3.5, fill: color }));
  }
  const cross = svg("line", { x1: 0, x2: 0, y1: padT, y2: H - padB, class: "cotr-cross", visibility: "hidden" });
  root.append(cross);
  box.append(root);
  root.addEventListener("mousemove", (ev) => {
    const r = root.getBoundingClientRect();
    const i = Math.round(((ev.clientX - r.left - padL) / Math.max(1, W - padL - padR)) * (n - 1));
    if (i < 0 || i >= n) { tip.hidden = true; cross.setAttribute("visibility", "hidden"); return; }
    cross.setAttribute("x1", String(x(i)));
    cross.setAttribute("x2", String(x(i)));
    cross.setAttribute("visibility", "visible");
    fill(tip, el("div", { class: "cotr-tipd" }, date(h.dates[i])),
      ...LINES.map(([k, pt, en, color]) => el("div", { class: "cotr-tipr" },
        el("i", { style: { background: color } }), el("span", {}, t(pt, en)), el("b", { class: updn(h[k][i]) }, sg(h[k][i])))),
      el("div", { class: "cotr-tipr" }, el("i"), el("span", {}, t("Contratos em aberto", "Open interest")), el("b", {}, num(h.oi[i] ?? null, 0))));
    tip.hidden = false;
    const left = x(i) + 12 + 220 > W ? x(i) - 12 - 220 : x(i) + 12;
    tip.style.left = `${left}px`;
    tip.style.top = `${padT}px`;
  });
  root.addEventListener("mouseleave", () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); });
}

// ---------------------------------------------------------------- detail

function card(k: Klass): HTMLElement {
  const side = k.net == null ? "—" : k.net < 0 ? t("Líquido vendido", "Net short") : t("Líquido comprado", "Net long");
  const label = { spec: ["Especuladores", "Speculators"], comm: ["Comerciais", "Commercials"], retail: ["Varejo", "Retail"] }[k.key] ?? [k.pt, k.en];
  return el("div", { class: "cotr-card", title: t(k.pt, k.en) },
    el("div", { class: "cotr-cap" }, t(label[0], label[1])),
    el("div", { class: `cotr-big ${updn(k.net)}` }, sg(k.net)),
    el("div", { class: "cotr-sub" }, el("span", {}, side), " ",
      el("span", { class: updn(k.chg_pct), title: `${t("Variação do líquido na semana", "Weekly change in net")}: ${sg(k.chg)}` }, pc(k.chg_pct)),
      " ", el("span", { class: "cotr-faint" }, "1W")));
}

function breakdown(d: Detail): HTMLElement {
  const names: Record<string, [string, string]> = { spec: ["Não comerciais", "Non-Commercial"], comm: ["Comerciais", "Commercial"], retail: ["Não reportáveis", "Non-Reportable"] };
  const head = el("tr", {}, el("th", {}, t("Categoria", "Category")), el("th", { class: "r" }, t("Comprado", "Long")),
    el("th", { class: "r" }, t("Vendido", "Short")), el("th", { class: "r" }, "Spread"), el("th", { class: "r" }, t("Parcela comprada", "Long share")));
  const rows = d.classes.map((k) => {
    const share = k.long_share;
    return el("tr", {},
      el("td", {}, t(...(names[k.key] ?? [k.pt, k.en]))),
      el("td", { class: "r" }, kfmt(k.long)),
      el("td", { class: "r" }, kfmt(k.short)),
      el("td", { class: "r cotr-faint" }, k.spread == null ? "–" : kfmt(k.spread)),
      el("td", { class: "r" }, el("span", { class: "cotr-share" },
        el("b", {}, share == null ? "—" : `${num(share, 0)}%`),
        el("span", { class: "cotr-bar" }, el("span", { style: { width: `${Math.max(0, Math.min(100, share ?? 0))}%` } })))));
  });
  return el("table", { class: "cotr-tbl" }, el("thead", {}, head), el("tbody", {}, ...rows));
}

function detailView(d: Detail): { node: HTMLElement; mount: () => () => void } {
  const name = nameOf(d) ?? d.cftc_name.split(" - ")[0];
  const crumbs = [name, t(d.cat_pt, d.cat_en), `${t("Relatório", "Report")} ${fmtLong(d.as_of)}`];
  const chartBox = el("div", { class: "cotr-chart" });
  const tip = el("div", { class: "cotr-tip", hidden: true });
  const node = el("div", { class: "cotr-detail" },
    el("h1", { class: "cotr-title", title: d.cftc_name }, d.label),
    el("div", { class: "cotr-crumbs" }, ...crumbs.flatMap((c, i) => (i ? [el("span", { class: "cotr-sep" }, "/"), c] : [c])),
      d.exchange ? el("span", { class: "cotr-faint cotr-exch" }, `· ${d.exchange} · ${d.code}`) : null),
    d.report.stale ? el("div", { class: "cotr-warn" }, t(`Relatório atrasado ${d.report.weeks_behind ?? "?"} semana(s) em relação ao calendário da CFTC`,
      `Report ${d.report.weeks_behind ?? "?"} week(s) behind the CFTC calendar`)) : null,
    el("div", { class: "cotr-cards" }, ...d.classes.map(card)),
    el("div", { class: "cotr-sec" },
      el("span", { class: "cotr-h" }, t("Composição das posições", "Position breakdown")),
      el("span", { class: "cotr-oi" }, el("span", {}, t("Contratos em aberto", "Open interest")), " ",
        el("b", {}, num(d.oi ?? null, 0)), " ", el("span", { class: updn(d.oi_chg_pct), title: sg(d.oi_chg) }, pc(d.oi_chg_pct)), " ",
        el("span", { class: "cotr-faint" }, "1W"))),
    breakdown(d),
    el("div", { class: "cotr-sec" },
      el("span", { class: "cotr-h" }, `${t("Posição líquida", "Net position")} · ${d.history.dates.length} ${t("semanas", "weeks")}`),
      el("span", { class: "cotr-legend" }, ...LINES.map(([, pt, en, color]) => el("span", {}, el("i", { style: { background: color } }), t(pt, en))))),
    el("div", { class: "cotr-chartwrap" }, chartBox, tip),
    el("div", { class: "cotr-note" }, t(
      "Especuladores = não comerciais, comerciais = hedgers, varejo = posições não reportáveis (relatório legado, só futuros). Líquido = comprado − vendido; a variação semanal é a da CFTC e o % é sobre o líquido da semana anterior.",
      "Speculators = non-commercial, commercials = hedgers, retail = non-reportable positions (legacy report, futures only). Net = long − short; the weekly change is the CFTC's and the % is against last week's net.")),
  );
  const mount = () => {
    const draw = () => drawChart(chartBox, tip, d.history);
    draw();
    const ro = new ResizeObserver(() => draw());
    ro.observe(chartBox);
    const off = onThemeChange(draw);
    return () => { ro.disconnect(); off(); };
  };
  return { node, mount };
}

function fmtLong(iso: string): string {
  return new Intl.DateTimeFormat(t("pt-BR", "en-GB"), { day: "numeric", month: "short", year: "numeric" }).format(new Date(`${iso}T12:00:00Z`));
}

// ---------------------------------------------------------------- function

register({
  name: "COTR",
  title: ["Compromissos dos operadores (COT)", "Commitment of Traders"],
  tails: CATS.slice(1).map(([k]) => k),
  usage: "COTR [FX|ENERGY|METALS|RATES|AGS|OTHER] [<código CFTC>]",
  examples: ["COTR", "COTR FX", "COTR 232741", "COTR 088691"],
  help: [
    "Quem está comprado e quem está vendido em cada mercado futuro, pelo relatório semanal Commitments of Traders da CFTC (legado, só futuros; posições de terça divulgadas na sexta 15:30 ET). "
    + "À esquerda, todos os contratos do último relatório, filtrados por moedas, energia, metais, juros, agrícolas e outros, ou pela busca, com o líquido dos especuladores e dos comerciais. "
    + "À direita, o contrato escolhido: o líquido (comprado − vendido) de especuladores (não comerciais), comerciais e varejo (não reportáveis) com a variação da semana; "
    + "a composição em comprado, vendido e spread com a parcela comprada de cada classe e os contratos em aberto; e 52 semanas das três posições líquidas. "
    + "O código COT é a tabela de cotações; para o ranking de extremos com percentis, use CFTC.",
    "Who is long and who is short every futures market, from the CFTC's weekly Commitments of Traders report (legacy, futures only; Tuesday positions released Friday 15:30 ET). "
    + "On the left, every contract of the latest report, filtered by currencies, energy, metals, rates, agriculture and the rest, or searched, with the speculators' and commercials' net. "
    + "On the right, the chosen contract: the net (long − short) of speculators (non-commercial), commercials and retail (non-reportable) with the week's change; "
    + "the long, short and spread breakdown with each class's long share and the open interest; and 52 weeks of the three net positions. "
    + "The code COT is the quote table; for the extremes ranking with percentiles use CFTC.",
  ],
  async render(v) {
    const saved = load<Saved>(KEY, {});
    const toks = [...v.ctx.tails, ...(v.ctx.security ? [v.ctx.security] : [])].map((x) => x.toUpperCase());
    const st: Required<Saved> & { q: string } = {
      cat: toks.find((x) => CATS.some(([k]) => k === x)) ?? saved.cat ?? "ALL",
      code: toks.find((x) => CODE.test(x)) ?? saved.code ?? "232741",
      hide: saved.hide ?? false,
      q: "",
    };
    const persist = () => save(KEY, { code: st.code, cat: st.cat, hide: st.hide });
    v.tool.replaceChildren();
    loading(v, "CFTC · Commitments of Traders");
    let list: any;
    try {
      list = await getList(v);
    } catch (e) {
      showError(v, e);
      return;
    }
    const items: Item[] = list.items ?? [];
    if (!items.some((it) => it.code === st.code) && items.length) st.code = items[0].code;

    const search = el("input", { class: "field cotr-search", type: "search", placeholder: t("Buscar instrumentos", "Search instruments"),
                                 "aria-label": t("Buscar instrumentos", "Search instruments") });
    const chips = el("div", { class: "cotr-chips" });
    const rowsBox = el("div", { class: "cotr-rows", role: "listbox" });
    const side = el("aside", { class: "cotr-side" },
      el("div", { class: "cotr-sidehead" }, el("span", { class: "cotr-h" }, t("Instrumentos", "Instruments")),
        el("button", { class: "cotr-link", onclick: () => setHide(true) }, `‹ ${t("Ocultar", "Hide")}`)),
      el("label", { class: "cotr-searchwrap" }, el("span", { class: "cotr-glass", "aria-hidden": "true" }), search),
      chips,
      el("div", { class: "cotr-lhead" }, el("span", {}, t("Instrumento", "Instrument")), el("span", { class: "r" }, "Spec"), el("span", { class: "r" }, "Comm")),
      rowsBox);
    const showBtn = el("button", { class: "cotr-link cotr-show", onclick: () => setHide(false) }, `${t("Instrumentos", "Instruments")} ›`);
    const main = el("section", { class: "cotr-main" });
    const page = el("div", { class: "cotr" }, side, el("div", { class: "cotr-mainwrap" }, showBtn, main));
    fill(v.body, page);

    function setHide(h: boolean) {
      st.hide = h;
      page.classList.toggle("cotr-hidden", h);
      persist();
    }
    setHide(st.hide);

    const match = (it: Item) => {
      if (st.cat !== "ALL" && it.cat !== st.cat) return false;
      if (!st.q) return true;
      const hay = `${it.label} ${it.pt ?? ""} ${it.en ?? ""} ${it.cftc_name} ${it.code}`.toLowerCase();
      return st.q.toLowerCase().split(/\s+/).every((w) => hay.includes(w));
    };

    function drawChips() {
      const counts: Record<string, number> = { ALL: items.length };
      for (const c of list.categories ?? []) counts[c.key] = c.count;
      fill(chips, ...CATS.map(([k, pt, en]) => el("button", {
        class: `chip${st.cat === k ? " on" : ""}`, "aria-pressed": st.cat === k ? "true" : "false",
        title: `${counts[k] ?? 0} ${t("contratos", "contracts")}`, disabled: k !== "ALL" && !counts[k],
        onclick: () => { st.cat = k; persist(); drawChips(); drawRows(); },
      }, t(pt, en))));
    }

    function drawRows() {
      const shown = items.filter(match);
      if (!shown.length) {
        const widen = st.cat !== "ALL" && st.q
          ? el("button", { class: "cotr-link", onclick: () => { st.cat = "ALL"; persist(); drawChips(); drawRows(); } },
            t("Buscar em todas as categorias", "Search all categories"))
          : null;
        fill(rowsBox, el("div", { class: "cotr-empty" }, el("div", {}, t("Nenhum contrato", "No contracts")), widen));
        return;
      }
      fill(rowsBox, ...shown.map((it) => {
        const sub = nameOf(it) ?? it.code;
        return el("button", {
          class: `cotr-row${it.code === st.code ? " on" : ""}`, role: "option", "aria-selected": it.code === st.code ? "true" : "false",
          title: `${it.cftc_name} (${it.code})`, "data-code": it.code, onclick: () => pick(it.code),
        },
          el("span", { class: "cotr-nm" }, el("b", {}, it.label), el("span", {}, sub)),
          el("span", { class: `r ${updn(it.spec)}` }, sg(it.spec)),
          el("span", { class: `r ${updn(it.comm)}` }, sg(it.comm)));
      }));
    }

    let unmount: (() => void) | null = null;
    let ctl: AbortController | null = null;
    v.onDispose(() => { unmount?.(); ctl?.abort(); });

    async function pick(code: string) {
      st.code = code;
      persist();
      rowsBox.querySelectorAll<HTMLElement>(".cotr-row").forEach((r) => {
        const on = r.dataset.code === code;
        r.classList.toggle("on", on);
        r.setAttribute("aria-selected", on ? "true" : "false");
      });
      ctl?.abort();
      ctl = new AbortController();
      const signal = AbortSignal.any([v.signal, ctl.signal]);
      main.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
      try {
        const d = await getDetail(code, signal);
        if (signal.aborted) return;
        unmount?.();
        const { node, mount } = detailView(d);
        main.replaceChildren(node);
        main.scrollTop = 0;
        unmount = mount();
        v.subtitle(d.label);
        v.status({
          source: d.source,
          base: `${items.length} ${t("contratos", "contracts")} · ${t("posição de", "as of")} ${date(d.as_of)}`,
          ingested: d.ingested_at,
          ...sourceBadge(d.source, d.ingested_at, 4 * 24 * 60, d.stale),
          ...(d.report.stale ? { badge: "stale" as const, badgeText: t(`relatório atrasado ${d.report.weeks_behind} sem.`, `report ${d.report.weeks_behind} wk late`) } : {}),
        });
        v.setExport(() => exportOf(d));
      } catch (e) {
        if ((e as any)?.name === "AbortError" || signal.aborted) return;
        const msg = e instanceof Error ? e.message : String(e);
        main.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao consultar CFTC", "Request to CFTC failed")), el("div", {}, msg)));
      }
    }

    search.addEventListener("input", () => { st.q = search.value.trim(); drawRows(); });
    drawChips();
    drawRows();
    rowsBox.querySelector(".cotr-row.on")?.scrollIntoView({ block: "nearest" });
    await pick(st.code);
  },
});

function exportOf(d: Detail): ExportData {
  const rows = d.history.dates.map((dt, i) => ({ date: dt, spec: d.history.spec[i], comm: d.history.comm[i], retail: d.history.retail[i], oi: d.history.oi[i] }));
  const cols: Col<any>[] = [
    { key: "date", label: "date" }, { key: "spec", label: "net_noncommercial" }, { key: "comm", label: "net_commercial" },
    { key: "retail", label: "net_nonreportable" }, { key: "oi", label: "open_interest" },
  ];
  return tableExport(`cotr_${pathCode(d.code)}`, rows, cols);
}
