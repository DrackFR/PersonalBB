// MKT — Market Overview (user capture 2026-11-16): the indices, commodities, volatility and macro readings checked
// first, as large tiles. Left: INDICES and COMMODITIES, one tile per instrument (ticker, price, % change); right:
// MACRO, one row per reading (label, value, change). Every size follows the panel (CSS container units, mkt.css), so
// it works as a small corner panel or as a wall display. Rows come from /api/quotes (the same price path as CHART,
// W and COT); a price that is not a live quote has a "*" (hover says why) and a reading from an earlier session than
// the one due now says STALE beside it (livequote.ts). The instruments are the user's to choose: the gear on the tab
// (or right-click → Settings) opens the editor; the choice is kept in localStorage.
import "./mkt.css";
import { macroId, register, withMarket } from "../command";
import { num, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, loading, showError } from "../ui";
import { fetchQuotes, marks, shortId, signedPct, type QRow } from "./livequote";

type SectionId = "indices" | "commodities" | "macro";
interface Item { id: string; label?: string }
type Config = Record<SectionId, Item[]>;

const KEY = "pbb.mkt.config";
const EVERY = 60_000;
const SECTIONS: [SectionId, string, string][] = [
  ["indices", "Índices", "Indices"], ["commodities", "Commodities", "Commodities"], ["macro", "Macro", "Macro"],
];
/** Ids that exist only as a live brapi quote (quotes.py LIVE_ONLY): no market suffix. */
const LIVE_ONLY = new Set(["DXY", "VIX"]);

const DEFAULT: Config = {
  indices: [{ id: "SPY.US" }, { id: "QQQ.US" }, { id: "DIA.US" }, { id: "IWM.US" }],
  commodities: [{ id: "DBA.US" }, { id: "GLD.US" }, { id: "USO.US" }, { id: "SLV.US" }],
  macro: [{ id: "DXY", label: "DXY ICE IDX" }, { id: "IEF.US", label: "10Y TREASURY (IEF)" },
          { id: "SHY.US", label: "2Y TREASURY (SHY)" }, { id: "VIX", label: "VIX CBOE IDX" }],
};

function readConfig(): Config {
  const c = load<Partial<Config> | null>(KEY, null);
  const ok = (x: unknown): x is Item[] => Array.isArray(x) && x.every((i) => i && typeof i.id === "string");
  if (!c) return structuredClone(DEFAULT);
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
    if (!LIVE_ONLY.has(canon) && !/[.\-=^]/.test(canon) && !/^[A-Z]{4}\d{1,2}$/.test(canon)) canon = `${canon}.US`;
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
    "Visão geral do mercado em blocos grandes: índices (SPY, QQQ, DIA, IWM), commodities (DBA, GLD, USO, SLV) e macro (DXY, Treasury 10 anos pelo IEF, 2 anos pelo SHY, VIX), cada instrumento com preço e variação. O tamanho da letra acompanha o painel, então serve de canto ou de parede. Um * ao lado do preço indica que ele não vem do fluxo ao vivo (passe o mouse para ver o motivo); uma leitura de uma sessão anterior à esperada mostra STALE. Os instrumentos são seus: engrenagem da aba (ou botão direito → Configurações) para escolher as listas. Mesmos preços do CHART e do COT: EUA pela Tiingo + Finnhub ao vivo, DXY e VIX pela brapi (token). Atualiza a cada 60 s. Clique num bloco para abrir o gráfico.",
    "Market overview as large tiles: indices (SPY, QQQ, DIA, IWM), commodities (DBA, GLD, USO, SLV) and macro (DXY, the 10-year Treasury via IEF, the 2-year via SHY, VIX), each instrument with its price and change. The type grows with the panel, so it works as a small corner panel or as a wall display. A * beside a price means it is not coming from the live stream (hover it for the reason); a reading from an earlier session than the one due says STALE. The instruments are yours to choose: the tab's gear (or right-click → Settings) edits the lists. Same prices as CHART and COT: US via Tiingo + Finnhub live, DXY and VIX via brapi (token). Refreshes every 60 s. Click a tile to open its chart.",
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
      return el("span", { class: `${cls} ${r?.last != null ? sign : ""}` }, px(r?.last),
        m && r?.last != null && !m.live ? el("sup", { class: "mkt-star", title: m.why }, "*") : null);
    };
    const staleEl = (r?: QRow) => {
      const m = r ? marks(r) : null;
      return m?.stale ? el("span", { class: "mkt-stale", title: m.staleWhy }, "STALE") : null;
    };
    const tip = (it: Item, r?: QRow) => [r ? t(r.name ?? "", r.name_en ?? r.name ?? "") : "", it.id, r?.error ?? ""].filter(Boolean).join("\n");
    const open = (it: Item, r?: QRow) => { if (r?.link !== false && !LIVE_ONLY.has(it.id)) v.run(`${it.id} CHART`); };

    const tile = (it: Item) => {
      const r = rows.get(it.id);
      return el("button", { type: "button", class: "mkt-tile", title: tip(it, r), onclick: () => open(it, r) },
        el("span", { class: "mkt-tk" }, label(it), staleEl(r)),
        valueEl(r, "mkt-px"),
        el("span", { class: `mkt-pc ${signClass(r?.pct ?? 0)}` }, r ? signedPct(r.pct) : "…"));
    };
    const macroRow = (it: Item) => {
      const r = rows.get(it.id);
      const chg = r?.chg;
      return el("button", { type: "button", class: "mkt-mrow", title: tip(it, r), onclick: () => open(it, r) },
        el("span", { class: "mkt-ml" }, label(it), staleEl(r)),
        valueEl(r, "mkt-mv"),
        el("span", { class: `mkt-mc ${signClass(chg ?? 0)}` }, chg == null ? (r ? "—" : "…") : `${chg > 0 ? "+" : ""}${num(chg, 2)}`));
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
        el("p", { class: "muted" }, t("Separe por vírgula. Fundos americanos pelo símbolo (SPY), B3 pelo código (BOVA11), outros mercados com o sufixo (BTC CRYPTO, USDBRL FX). DXY e VIX são cotações da brapi.",
                                      "Comma separated. US funds by symbol (SPY), B3 by code (BOVA11), other markets with their suffix (BTC CRYPTO, USDBRL FX). DXY and VIX are brapi quotes.")),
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
        rows = await fetchQuotes(ids(), v.signal);
        fetchedAt = new Date().toISOString();
      } catch (e) {
        if (first) return showError(v, e);
      }
      if (first) v.body.replaceChildren(root);
      paint();
      const anyStale = [...rows.values()].some((r) => marks(r).stale);
      v.status({ source: "Tiingo · Finnhub · brapi", ingested: fetchedAt, base: t("* = fora do fluxo ao vivo · clique = gráfico", "* = not from the live stream · click = chart"),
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
