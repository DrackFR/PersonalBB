// COT — compact multi-asset quote table (reference: the "Tabela de Cotações" widget). Sections (FX, ETFs,
// commodities, crypto, indices) of one-line quotes: Ativo, Último, Var, Var%, Máx, Mín, Hora/Data. Rows come from
// /api/quotes (quotes.py), which reads the same price path as CHART and W, so nothing here is a separate feed.
// One request per section, in parallel, so a slow source never holds the others. Refresh every 60 s; a price that
// changed since the previous refresh flashes. The list (sections + ids) is editable and kept in localStorage.
import { api, qs } from "../api";
import { macroId, register, withMarket } from "../command";
import { date as fmtDate, num, signClass, t } from "../format";
import { load, save } from "../state";
import { el, fill, showError } from "../ui";
import "./quotes.css";

interface Section { id: string; pt: string; en: string; ids: string[] }
interface Row {
  id: string; ticker?: string; name?: string | null; name_en?: string | null; currency?: string | null; unit?: string | null;
  last?: number | null; prev?: number | null; chg?: number | null; pct?: number | null; high?: number | null; low?: number | null;
  date?: string | null; time?: string | null; source?: string | null; ingested_at?: string | null; error?: string;
  warnings?: string[] | null; link?: boolean;
}

const KEY = "pbb.cot.sections";
const EVERY = 60_000;
const FLASH_MS = 1600; // = the flash-up/down animation in styles.css

/** "AAPL US", "btc crypto", "dolar", "bova11" -> canonical ids (market tokens fold into the id, macro aliases resolve). */
function parseIds(text: string): string[] {
  const toks = text.toUpperCase().split(/[\s,;]+/).filter(Boolean);
  const out: string[] = [];
  for (let i = 0; i < toks.length; i++) {
    const [id, used] = withMarket(toks[i], toks[i + 1]);
    i += used;
    const canon = macroId(id) ?? id;
    if (/^[A-Z0-9.\-=^]{1,32}$/.test(canon) && !out.includes(canon)) out.push(canon);
  }
  return out;
}

/** Short label of an id: BTC-USD.CRYPTO -> BTC-USD, SPY.US -> SPY, USDBRL.FX -> USDBRL. */
const short = (id: string) => id.replace(/\.(CRYPTO|CR|US|FX|CMD|IDX|PERP)$/, "");

/** Price digits: FX-like small numbers get 4, index-size numbers none. */
function px(x: number | null | undefined, ref?: number | null): string {
  if (x == null) return "—";
  const m = Math.abs(ref ?? x);
  return num(x, m < 10 ? 4 : m >= 10_000 ? 0 : 2);
}

const signedNum = (x: number | null | undefined, ref?: number | null) => (x == null ? "—" : `${x > 0 ? "+" : ""}${px(x, ref)}`);
const signedPct = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 2)}%`);

/** Hora/Data: the quote time (HH:MM) when it is today's, else the bar's date (dd/mm). */
function when(r: Row): string {
  if (r.time) {
    const d = new Date(r.time);
    if (!isNaN(d.getTime()) && d.toDateString() === new Date().toDateString())
      return new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" }).format(d);
  }
  if (!r.date) return "—";
  const today = new Date();
  const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  return r.date === iso ? t("hoje", "today") : `${r.date.slice(8, 10)}/${r.date.slice(5, 7)}`;
}

register({
  name: "COT",
  title: ["Tabela de cotações", "Quote table"],
  aliases: ["QUOTES", "QT"],
  usage: "COT",
  help: [
    "Tabela compacta de cotações de vários mercados em seções: câmbio (dólar e euro PTAX, DXY), ETFs (BOVA11, IVVB11, SMAL11, HASH11, GOLD11), commodities (Brent, WTI, ouro), cripto (BTC, ETH) e índices (Ibovespa, SPY). Colunas: último, variação e variação % contra o fechamento anterior, máxima e mínima do dia (— em séries de valor único, como a PTAX) e hora da cotação (ou a data do último pregão). Mesmos preços do CHART e do W: B3 pela brapi (atraso ~15 min), EUA pela Tiingo/Finnhub, cripto pela Coinbase/Binance, câmbio pelo BCB, commodities e Ibovespa pela brapi (token). Onde a fonte não tem dado aparece —. Atualiza a cada 60 s; preço que mudou pisca. Clique = carregar no grupo; duplo clique = CHART. Edite a lista: escreva o ativo (aceita 'AAPL US', 'BTC CRYPTO', 'DOLAR') e escolha a seção; × remove; Padrão restaura.",
    "Compact multi-market quote table in sections: FX (dollar and euro PTAX, DXY), ETFs (BOVA11, IVVB11, SMAL11, HASH11, GOLD11), commodities (Brent, WTI, gold), crypto (BTC, ETH) and indices (Ibovespa, SPY). Columns: last, change and % change vs the previous close, day high and low (— on single-value series such as PTAX) and quote time (or the date of the last session). Same prices as CHART and W: B3 via brapi (~15 min delay), US via Tiingo/Finnhub, crypto via Coinbase/Binance, FX via BCB, commodities and Ibovespa via brapi (token). Where a source has nothing it shows —. Refreshes every 60 s; a changed price flashes. Click = load into the group; double-click = CHART. Edit the list: type the asset (accepts 'AAPL US', 'BTC CRYPTO', 'DOLAR') and pick the section; × removes; Default restores.",
  ],
  async render(v) {
    let sections: Section[] | null = load<Section[] | null>(KEY, null);
    if (!sections?.length) {
      try {
        sections = (await api<{ sections: Section[] }>(`/api/quotes?${qs({ defaults: 1 })}`, { signal: v.signal })).sections;
      } catch (e) {
        return showError(v, e);
      }
    }
    let secs: Section[] = sections;
    const rows = new Map<string, Row>();
    const prev = new Map<string, number>();
    const flash = new Map<string, { cls: string; at: number }>(); // a changed price flashes for FLASH_MS
    const pending = new Set<string>();
    let editing = false;
    let fetchedAt: string | null = null;
    let sel: string | null = null;

    const persist = () => save(KEY, secs);

    // ---------------------------------------------------------------- toolbar: add box, section picker, edit, default
    const input = el("input", { class: "cot-add", placeholder: t("<adicionar ativo>", "<add asset>"), spellcheck: "false" }) as HTMLInputElement;
    const pick = el("select", { class: "cot-pick", title: t("Seção que recebe o ativo", "Section that receives the asset") }) as HTMLSelectElement;
    const fillPick = () => pick.replaceChildren(...secs.map((s) => el("option", { value: s.id }, t(s.pt, s.en))));
    const add = () => {
      const ids = parseIds(input.value);
      const s = secs.find((x) => x.id === pick.value) ?? secs[0];
      if (!ids.length || !s) return;
      const have = new Set(secs.flatMap((x) => x.ids));
      const fresh = ids.filter((i) => !have.has(i));
      s.ids.push(...fresh);
      input.value = "";
      persist();
      paint();
      if (fresh.length) refresh(fresh);
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
    const editBtn = el("button", { class: "chip", title: t("Mostrar × para remover ativos", "Show × to remove assets"),
      onclick: () => { editing = !editing; editBtn.classList.toggle("on", editing); paint(); } }, t("Editar", "Edit"));
    const resetBtn = el("button", { class: "chip", title: t("Voltar à lista padrão", "Back to the default list"),
      onclick: async () => {
        if (!confirm(t("Restaurar a tabela padrão de cotações?", "Reset the quote table to the default list?"))) return;
        try {
          secs = (await api<{ sections: Section[] }>(`/api/quotes?${qs({ defaults: 1 })}`, { signal: v.signal })).sections;
        } catch (e) { return showError(v, e); }
        try { localStorage.removeItem(KEY); } catch { /* storage unavailable */ }
        fillPick(); paint(); refresh();
      } }, t("Padrão", "Default"));
    fillPick();
    v.tool.replaceChildren(input, pick,
      el("button", { class: "chip", title: t("Adicionar (Enter)", "Add (Enter)"), onclick: add }, "+"),
      el("span", { style: { width: "6px" } }), editBtn, resetBtn);

    // ---------------------------------------------------------------- table
    const remove = (id: string) => {
      for (const s of secs) s.ids = s.ids.filter((x) => x !== id);
      rows.delete(id);
      persist();
      paint();
    };

    const cell = (r: Row | undefined, id: string, key: "last" | "chg" | "pct" | "high" | "low") => {
      if (!r) return el("td", { class: "n cot-wait" }, pending.has(id) ? "…" : "—");
      if (r.error || r.last == null) return el("td", { class: "n cot-na" }, "—");
      const x = r[key];
      const text = key === "pct" ? signedPct(x) : key === "chg" ? signedNum(x, r.last) : px(x, r.last);
      // Repaints (another section arriving, a click) keep a running flash where it was: negative animation delay.
      const f = key === "last" ? flash.get(id) : undefined;
      const age = f ? Date.now() - f.at : FLASH_MS;
      const cls = ["n", key === "chg" || key === "pct" ? signClass(x) : "", f && age < FLASH_MS ? f.cls : ""];
      return el("td", { class: cls.filter(Boolean).join(" "), style: age < FLASH_MS ? { animationDelay: `-${age}ms` } : undefined }, text);
    };

    const tip = (id: string, r?: Row) => {
      if (!r) return id;
      const parts = [id, t(r.name ?? "", r.name_en ?? r.name ?? "")];
      if (r.error) parts.push(`${t("sem dados", "no data")}: ${r.error}`);
      else {
        if (r.source) parts.push(`${t("fonte", "source")}: ${r.source}`);
        if (r.date) parts.push(`${t("pregão", "session")}: ${fmtDate(r.date)}${r.time ? ` · ${new Date(r.time).toLocaleTimeString()}` : ""}`);
        if (r.prev != null) parts.push(`${t("fech. anterior", "prev close")}: ${px(r.prev, r.last)}`);
        if (r.unit || r.currency) parts.push(String(r.unit ?? r.currency));
        if (r.warnings?.length) parts.push(r.warnings.join("; "));
      }
      return parts.filter(Boolean).join("\n");
    };

    const paint = () => {
      const head = el("tr", {},
        el("th", {}, t("Ativo", "Asset")), el("th", { class: "n" }, t("Último", "Last")), el("th", { class: "n" }, "Var"),
        el("th", { class: "n" }, "Var%"), el("th", { class: "n" }, t("Máx", "High")), el("th", { class: "n" }, t("Mín", "Low")),
        el("th", { class: "n" }, t("Hora", "Time")), editing ? el("th", {}, "") : null);
      const body = el("tbody");
      for (const s of secs) {
        if (!s.ids.length && !editing) continue;
        body.append(el("tr", { class: "cot-sect" }, el("td", { colspan: editing ? "8" : "7" }, t(s.pt, s.en))));
        for (const id of s.ids) {
          const r = rows.get(id);
          const tr = el("tr", {
            class: [sel === id ? "sel" : "", r?.link === false ? "" : "go"].filter(Boolean).join(" "),
            title: tip(id, r),
            onclick: () => { sel = id; if (r?.link !== false) v.link(id); paint(); },
            ondblclick: () => { if (r?.link !== false) v.run(`${id} CHART`); },
          },
          el("td", { class: "cot-id" }, el("span", { class: "cot-sym" }, short(id))),
          cell(r, id, "last"), cell(r, id, "chg"), cell(r, id, "pct"), cell(r, id, "high"), cell(r, id, "low"),
          el("td", { class: "n cot-when" }, r && !r.error ? when(r) : "—"),
          editing ? el("td", { class: "cot-x" }, el("button", { class: "cot-del", title: t("Remover", "Remove"),
            onclick: (e: Event) => { e.stopPropagation(); remove(id); } }, "×")) : null);
          body.append(tr);
        }
      }
      const total = secs.reduce((n, s) => n + s.ids.length, 0);
      fill(v.body, el("div", { class: "cot" },
        total ? el("table", { class: "grid cot-tbl" }, el("thead", {}, head), body)
          : el("div", { class: "note" }, t("Lista vazia — adicione ativos acima ou clique em Padrão.", "Empty list — add assets above or click Default."))));
      v.subtitle(`${total} ${t("ativos", "assets")}`);
    };

    // ---------------------------------------------------------------- data: one request per section, in parallel
    const refresh = async (only?: string[]) => {
      const groups = only ? [only] : secs.map((s) => s.ids).filter((g) => g.length);
      groups.flat().forEach((id) => pending.add(id));
      if (!rows.size) paint();
      let failed: unknown = null;
      await Promise.all(groups.map(async (ids) => {
        try {
          const d = await api<{ rows: Row[]; time: string }>(`/api/quotes?${qs({ ids: ids.join(",") })}`, { signal: v.signal });
          for (const r of d.rows) {
            const p = prev.get(r.id);
            if (p != null && r.last != null && p !== r.last) flash.set(r.id, { cls: r.last > p ? "flash-up" : "flash-down", at: Date.now() });
            if (r.last != null) prev.set(r.id, r.last);
            rows.set(r.id, r);
          }
          fetchedAt = d.time;
        } catch (e) {
          failed = e;
        } finally {
          ids.forEach((id) => pending.delete(id));
        }
        if (!v.signal.aborted) paint();
      }));
      if (v.signal.aborted) return;
      if (failed && !rows.size) return showError(v, failed);
      const srcs = [...new Set([...rows.values()].map((r) => (r.source ?? "").split(" ")[0]).filter(Boolean))].sort();
      v.status({ source: srcs.join(" · ") || "—", ingested: fetchedAt,
                 base: t("var. vs fechamento anterior · clique = grupo", "chg vs previous close · click = group"),
                 badge: failed ? "stale" : "fresh", badgeText: failed ? t("falha parcial", "partial failure") : "60 s" });
    };

    v.setExport(() => ({
      name: "cotacoes",
      header: ["section", "id", "name", "last", "chg", "pct", "high", "low", "date", "time", "source"],
      rows: secs.flatMap((s) => s.ids.map((id) => {
        const r = rows.get(id);
        return [s.pt, id, r?.name ?? null, r?.last ?? null, r?.chg ?? null, r?.pct ?? null, r?.high ?? null, r?.low ?? null,
                r?.date ?? null, r?.time ?? null, r?.error ? `— ${r.error}` : r?.source ?? null];
      })),
    }));

    await refresh();
    if (v.signal.aborted) return;   // closed or replaced during the first load: no timer (its disposer would leak)
    const timer = setInterval(() => refresh(), EVERY);
    v.onDispose(() => clearInterval(timer));
  },
});
