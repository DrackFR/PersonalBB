// MKT — Market Overview (user capture 2026-11-16): the indices, commodities, volatility and macro readings checked
// first, as large tiles. Left: INDICES and COMMODITIES, one tile per instrument (ticker, price, % change); right:
// MACRO, one row per reading (label, value, change). Every size follows the panel (CSS container units, mkt.css), so
// it works as a small corner panel or as a wall display. Rows come from /api/quotes (the same price path as CHART,
// W and COT); a price that is not a live quote has a "*" (hover says why) and a reading from an earlier session than
// the one due now says STALE beside it (livequote.ts). The instruments are the user's to choose: the gear on the tab
// (or right-click → Settings) opens the editor; the choice is kept in localStorage.
import "./mkt.css";
import { api } from "../api";
import { macroId, register, withMarket, yahooEsc } from "../command";
import { date as fmtDate, num, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, loading, showError } from "../ui";
import { fetchQuotes, marks as quoteMarks, shortId, signedPct, type Marks, type QRow } from "./livequote";

type SectionId = "indices" | "commodities" | "macro";
interface Item { id: string; label?: string }
type Config = Record<SectionId, Item[]>;

const KEY = "pbb.mkt.config";
const EVERY = 60_000;
const SECTIONS: [SectionId, string, string][] = [
  ["indices", "Índices", "Indices"], ["commodities", "Commodities", "Commodities"], ["macro", "Macro", "Macro"],
];
/** Ids that exist only as a live brapi quote (quotes.py LIVE_ONLY): no market suffix. The Yahoo index behind each one opens
 *  its chart, and gives the figure when brapi has none (no token). */
const LIVE_ONLY: Record<string, string> = { DXY: "DX-Y.NYB", VIX: "^VIX" };
/** Treasury par yields by maturity (UST2Y, UST10Y…): the official curve, in % with the change in bp. */
const UST = /^UST(\d{1,2})(M|Y)$/;
const ustYears = (id: string) => { const m = UST.exec(id); return m ? Number(m[1]) / (m[2] === "M" ? 12 : 1) : null; };
async function treasury(ids: string[], signal: AbortSignal): Promise<QRow[]> {
  if (!ids.length) return [];
  try {
    const d = await api<any>("/api/curve/US", { signal, timeoutMs: 40_000 });
    return ids.map((id): QRow => {
      const x = (d.tenors ?? []).find((y: any) => Math.abs(y.years - ustYears(id)!) < 1e-3);
      return x?.now == null ? { id, error: t("prazo fora da curva do Tesouro americano", "maturity not on the Treasury curve") }
        : { id, name: `Treasury ${x.tenor} (taxa par)`, name_en: `Treasury ${x.tenor} (par yield)`, unit: "%", last: x.now, chg: x.d1D, pct: null, date: d.date, source: d.source, ingested_at: d.ingested_at };
    });
  } catch (e) {
    return ids.map((id) => ({ id, error: (e as Error).message }));
  }
}
/** A Treasury yield is an official close of the last business day, published in the evening: no star, late after four days. */
function marks(r: QRow): Marks {
  if (!UST.test(r.id) || r.error) return quoteMarks(r);
  const late = !!r.date && Date.now() - Date.parse(`${r.date}T21:00:00Z`) > 4.5 * 864e5;
  return { live: false, why: t(`Curva par oficial do Tesouro americano de ${fmtDate(r.date)}: fechamento, não cotação`, `Official US Treasury par curve of ${fmtDate(r.date)}: a close, not a quote`), stale: late,
    staleWhy: late ? t(`Última curva de ${fmtDate(r.date)}`, `Last curve of ${fmtDate(r.date)}`) : "" };
}

const DEFAULT: Config = {
  indices: [{ id: "SPY.US" }, { id: "QQQ.US" }, { id: "DIA.US" }, { id: "IWM.US" }],
  commodities: [{ id: "DBA.US" }, { id: "GLD.US" }, { id: "USO.US" }, { id: "SLV.US" }],
  macro: [{ id: "DXY", label: "DXY ICE IDX" }, { id: "UST10Y", label: "10Y TREASURY" },
          { id: "UST2Y", label: "2Y TREASURY" }, { id: "VIX", label: "VIX CBOE IDX" }],
};

function readConfig(): Config {
  const c = load<Partial<Config> | null>(KEY, null);
  const ok = (x: unknown): x is Item[] => Array.isArray(x) && x.every((i) => i && typeof i.id === "string");
  if (!c) return structuredClone(DEFAULT);
  // The old defaults called the bond ETFs "10Y / 2Y TREASURY": the yields take their place.
  if (ok(c.macro)) c.macro = c.macro.map((i) => (i.id === "IEF.US" && i.label === "10Y TREASURY (IEF)" ? DEFAULT.macro[1] : i.id === "SHY.US" && i.label === "2Y TREASURY (SHY)" ? DEFAULT.macro[2] : i));
  return { indices: ok(c.indices) ? c.indices : [], commodities: ok(c.commodities) ? c.commodities : [], macro: ok(c.macro) ? c.macro : [] };
}

/** "SPY, qqq; AAPL US, BTC CRYPTO, PETR4, DXY" -> canonical ids. A bare US-style symbol becomes <SYM>.US (this widget
 *  is about US-listed funds); B3 tickers (PETR4, BOVA11), suffixed ids and the live-only ids stay as typed. */
export function parseMktIds(text: string): string[] {
  const toks = text.toUpperCase().split(/[\s,;]+/).filter(Boolean);
  const out: string[] = [];
  for (let i = 0; i < toks.length; i++) {
    const [id, used] = withMarket(toks[i], toks[i + 1]);
    i += used;
    let canon = macroId(id) ?? id;
    if (!(canon in LIVE_ONLY) && !UST.test(canon) && !/[.\-=^]/.test(canon) && !/^[A-Z]{4}\d{1,2}$/.test(canon)) canon = `${canon}.US`;
    if (/^[A-Z0-9.\-=^]{1,32}$/.test(canon) && !out.includes(canon)) out.push(canon);
  }
  return out;
}

/** Price digits: FX-like small numbers get 4, index-size numbers none. */
function px(x: number | null | undefined): string {
  if (x == null) return "—";
  const m = Math.abs(x);
  return num(x, m < 10 ? 4 : m >= 10_000 ? 0 : 2);
}

const label = (it: Item) => it.label || shortId(it.id);

register({
  name: "MKT",
  title: ["Visão geral do mercado", "Market Overview"],
  usage: "MKT",
  help: [
    "Visão geral do mercado em blocos grandes: índices (SPY, QQQ, DIA, IWM), commodities (DBA, GLD, USO, SLV) e macro (DXY, taxas do Treasury de 10 e 2 anos com a variação em bp, VIX), cada instrumento com preço e variação. O tamanho da letra acompanha o painel, então serve de canto ou de parede. Um * ao lado do preço indica que ele não vem do fluxo ao vivo (passe o mouse para ver o motivo); uma leitura de uma sessão anterior à esperada mostra STALE. Os instrumentos são seus: engrenagem da aba (ou botão direito → Configurações) para escolher as listas. Mesmos preços do CHART e do COT: EUA pela Tiingo + Finnhub ao vivo, DXY e VIX pela brapi (token) ou, sem ela, pelo Yahoo; Treasury pela curva par oficial (UST2Y, UST10Y, UST30Y…). Atualiza a cada 60 s. Clique num bloco para abrir o gráfico.",
    "Market overview as large tiles: indices (SPY, QQQ, DIA, IWM), commodities (DBA, GLD, USO, SLV) and macro (DXY, the 10- and 2-year Treasury yields with the change in bp, VIX), each instrument with its price and change. The type grows with the panel, so it works as a small corner panel or as a wall display. A * beside a price means it is not coming from the live stream (hover it for the reason); a reading from an earlier session than the one due says STALE. The instruments are yours to choose: the tab's gear (or right-click → Settings) edits the lists. Same prices as CHART and COT: US via Tiingo + Finnhub live, DXY and VIX via brapi (token) or, without it, Yahoo; Treasuries from the official par curve (UST2Y, UST10Y, UST30Y…). Refreshes every 60 s. Click a tile to open its chart.",
  ],
  async render(v: View) {
    let cfg = readConfig();
    let rows = new Map<string, QRow>();
    let editing = false;
    let fetchedAt: string | null = null;

    const root = el("div", { class: "mkt-root" });
    v.body.replaceChildren(root);

    const valueEl = (r: QRow | undefined, cls: string) => {
      const m = r ? marks(r) : null;
      const sign = signClass(r?.chg ?? r?.pct ?? 0);
      return el("span", { class: `${cls} ${r?.last != null ? sign : ""}` }, r && UST.test(r.id) && r.last != null ? `${num(r.last, 2)}%` : px(r?.last),
        m && r?.last != null && !m.live ? el("sup", { class: "mkt-star", title: m.why }, "*") : null);
    };
    const staleEl = (r?: QRow) => {
      const m = r ? marks(r) : null;
      return m?.stale ? el("span", { class: "mkt-stale", title: m.staleWhy }, "STALE") : null;
    };
    const tip = (it: Item, r?: QRow) => [r ? t(r.name ?? "", r.name_en ?? r.name ?? "") : "", it.id, r?.error ?? ""].filter(Boolean).join("\n");
    const open = (it: Item) => v.run(it.id in LIVE_ONLY ? `${yahooEsc(LIVE_ONLY[it.id])} CHART 1Y` : UST.test(it.id) ? "CURVE US" : `${it.id} CHART`);

    const tile = (it: Item) => {
      const r = rows.get(it.id);
      return el("button", { type: "button", class: "mkt-tile", title: tip(it, r), onclick: () => open(it) },
        el("span", { class: "mkt-tk" }, label(it), staleEl(r)),
        valueEl(r, "mkt-px"),
        el("span", { class: `mkt-pc ${signClass(r?.pct ?? r?.chg ?? 0)}` }, !r ? "…" : UST.test(it.id) && r.chg != null ? `${r.chg > 0 ? "+" : ""}${num(r.chg, 1)} bp` : signedPct(r.pct)));
    };
    const macroRow = (it: Item) => {
      const r = rows.get(it.id);
      const chg = r?.chg;
      return el("button", { type: "button", class: "mkt-mrow", title: tip(it, r), onclick: () => open(it) },
        el("span", { class: "mkt-ml" }, label(it), staleEl(r)),
        valueEl(r, "mkt-mv"),
        el("span", { class: `mkt-mc ${signClass(chg ?? 0)}` }, chg == null ? (r ? "—" : "…") : UST.test(it.id) ? `${chg > 0 ? "+" : ""}${num(chg, 1)} bp` : `${chg > 0 ? "+" : ""}${num(chg, 2)}`));
    };
    const section = (id: SectionId, pt: string, en: string) => el("section", { class: `mkt-sec mkt-${id}` },
      el("div", { class: "mkt-h" }, t(pt, en)),
      cfg[id].length
        ? el("div", { class: id === "macro" ? "mkt-mlist" : "mkt-tiles" }, ...cfg[id].map(id === "macro" ? macroRow : tile))
        : el("div", { class: "mkt-empty" }, t("Nenhum instrumento — use a engrenagem para escolher.", "No instruments — use the gear to choose.")));

    const paint = () => {
      if (editing) return;
      const left = el("div", { class: "mkt-left" }, section(...SECTIONS[0]), section(...SECTIONS[1]));
      const right = el("div", { class: "mkt-right" }, section(...SECTIONS[2]));
      root.replaceChildren(el("div", { class: "mkt-grid" }, left, right));
    };

    // ---------------------------------------------------------------- settings: the instruments of each section
    const editor = () => {
      editing = true;
      const fields = SECTIONS.map(([id, pt, en]) => {
        const input = el("textarea", { class: "field mkt-in", rows: 2, spellcheck: "false", "aria-label": t(pt, en) },
          cfg[id].map((i) => shortId(i.id) === i.id ? i.id : `${shortId(i.id)}${i.id.endsWith(".US") ? "" : ` ${i.id.split(".").pop()}`}`).join(", ")) as HTMLTextAreaElement;
        return { id, pt, en, input };
      });
      const apply = (next: Config) => {
        cfg = next;
        save(KEY, cfg);
        editing = false;
        paint();
        void refresh();
      };
      const keepLabels = (id: SectionId, ids: string[]): Item[] =>
        ids.map((x) => cfg[id].find((i) => i.id === x) ?? DEFAULT[id].find((i) => i.id === x) ?? { id: x });
      root.replaceChildren(el("div", { class: "mkt-edit" },
        el("div", { class: "mkt-h" }, t("Instrumentos", "Instruments")),
        el("p", { class: "muted" }, t("Separe por vírgula. Fundos americanos pelo símbolo (SPY), B3 pelo código (BOVA11), outros mercados com o sufixo (BTC CRYPTO, USDBRL FX). UST2Y, UST10Y, UST30Y: taxas do Tesouro americano. DXY e VIX: brapi ou Yahoo.",
                                      "Comma separated. US funds by symbol (SPY), B3 by code (BOVA11), other markets with their suffix (BTC CRYPTO, USDBRL FX). UST2Y, UST10Y, UST30Y: US Treasury yields. DXY and VIX: brapi or Yahoo.")),
        ...fields.map((f) => el("label", { class: "mkt-ef" }, el("span", {}, t(f.pt, f.en)), f.input)),
        el("div", { class: "mkt-eb" },
          el("button", { type: "button", class: "btn", onclick: () => { editing = false; paint(); } }, t("Cancelar", "Cancel")),
          el("button", { type: "button", class: "btn", onclick: () => apply(structuredClone(DEFAULT)) }, t("Padrão", "Default")),
          el("button", { type: "button", class: "btn primary", onclick: () => {
            const next = Object.fromEntries(fields.map((f) => [f.id, keepLabels(f.id, parseMktIds(f.input.value))])) as Config;
            const n = Object.values(next).reduce((a, x) => a + x.length, 0);
            if (n > 40) return alert(t("No máximo 40 instrumentos.", "At most 40 instruments."));
            apply(next);
          } }, t("Salvar", "Save")))));
      fields[0].input.focus();
    };
    const settingsLabel = t("Configurar instrumentos", "Choose instruments");
    if (v.tabGear) v.tabGear(() => editor(), settingsLabel);
    else v.tool.replaceChildren(el("button", { type: "button", class: "chip", onclick: editor }, `⚙ ${t("Instrumentos", "Instruments")}`));
    v.tabMenu?.(() => [{ label: `${settingsLabel}…`, run: () => setTimeout(editor) }]);

    // ---------------------------------------------------------------- data
    const ids = () => [...new Set(SECTIONS.flatMap(([id]) => cfg[id].map((i) => i.id)))];
    const refresh = async (first = false) => {
      if (first) loading(v, "Tiingo · Finnhub · brapi");
      try {
        const all = ids(), plain = all.filter((x) => !UST.test(x));
        const next = plain.length ? await fetchQuotes(plain, v.signal) : new Map<string, QRow>();
        // DXY / VIX without brapi: the same index on Yahoo.
        const lost = Object.keys(LIVE_ONLY).filter((x) => next.has(x) && next.get(x)!.last == null);
        if (lost.length) {
          const back = await fetchQuotes(lost.map((x) => yahooEsc(LIVE_ONLY[x])), v.signal).catch(() => new Map<string, QRow>());
          for (const x of lost) { const r = back.get(yahooEsc(LIVE_ONLY[x])); if (r?.last != null) next.set(x, { ...r, id: x, link: true }); }
        }
        for (const x of all) if (UST.test(x) && rows.has(x)) next.set(x, rows.get(x)!);
        rows = next;
        void treasury(all.filter((x) => UST.test(x)), v.signal).then((ys) => { if (v.signal.aborted) return; for (const y of ys) if (y.last != null || !rows.get(y.id)?.last) rows.set(y.id, y); paint(); });
        fetchedAt = new Date().toISOString();
      } catch (e) {
        if (first) return showError(v, e);
      }
      if (first) v.body.replaceChildren(root);
      paint();
      const anyStale = [...rows.values()].some((r) => marks(r).stale);
      const srcs = [...new Set([...rows.values()].map((r) => r.source).filter(Boolean))].slice(0, 4).join(" · ");
      v.status({ source: srcs || "—", ingested: fetchedAt, base: t("* = fora do fluxo ao vivo · clique = gráfico", "* = not from the live stream · click = chart"),
                 badge: anyStale ? "stale" : "fresh", badgeText: anyStale ? "STALE" : "60 s" });
    };
    v.setExport(() => ({ name: "market_overview", header: ["Section", "Id", "Label", "Last", "Change", "Change %", "Date", "Source", "Live", "Stale"],
      rows: SECTIONS.flatMap(([sid]) => cfg[sid].map((it) => {
        const r = rows.get(it.id);
        const m = r ? marks(r) : null;
        return [sid, it.id, label(it), r?.last, r?.chg, r?.pct, r?.date, r?.source, m?.live ? "yes" : "no", m?.stale ? "yes" : "no"];
      })) }));
    if (!ids().length) { paint(); return; }
    await refresh(true);
    const timer = setInterval(() => void refresh(), EVERY);
    v.onDispose(() => clearInterval(timer));
  },
});
