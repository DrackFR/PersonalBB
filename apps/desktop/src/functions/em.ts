// EM — Earnings Matrix (reference: the user's "Earnings Matrix AAPL" capture, 2026-11-16). One figure across every
// fiscal quarter the company has filed: quarters down the side, fiscal years across, the annual total and the trailing
// twelve months beneath; the growth table beside it (year on year or quarter on quarter); the annual line and the
// quarterly bars; P/E, P/S, P/B and EV/EBITDA trailing, forward (next twelve months) and for the next two fiscal years.
// Green = filed (the same CVM DFP/ITR or SEC 10-K/10-Q statements FIN prints; worker earnmatrix.py, GET /api/em/<sec>).
// White = estimate: FactSet consensus when a key is saved (merged here in the browser, never stored or exported, as
// its licence requires), else the user's own EST records. Tails: EM [SALES|EBITDA|EBIT|NI|EPS|CFO|CFI|CFF|ASSETS|
// CASH|DEBT|NETDEBT|EQUITY] [YOY|QOQ].
import "./em.css";
import { api, qs } from "../api";
import { register } from "../command";
import { ageMinutes, num, t } from "../format";
import type { MenuItem } from "../menus";
import { pickField } from "../screen";
import type { ExportData } from "../types";
import { el, fill, loading, showError, sourceBadge } from "../ui";
import { fsConfigured, fsConsensus, fsNotice, fsSupported } from "./factsetkit";
import { withBar } from "./actbar";

type N = number | null;
interface Cell { value: N; end: string; derived: boolean; available_at: string | null }
interface Year { fy: number; start: string; end: string; quarters: Cell[]; annual: Cell }
interface Est { period: string; value: number; source: string; as_of?: string }
interface Fig { code: string; pt: string; en: string; kind: "flow" | "eps" | "stock"; estimate: string | null }
interface Data {
  security: { ticker: string; name?: string | null }; figure: string; kind: Fig["kind"]; currency: string; us: boolean;
  figures: Fig[]; quarter_months: (string | null)[]; fy_end_month: string | null; years: Year[];
  ttm: { value: N; end: string; prior: N } | null;
  multiples: null | {
    market_cap: N; ev: N; equity: N; balance_end: string | null;
    ttm: { sales: N; ebitda: N; ni: N; eps: N }; trailing: { pe: N; ps: N; pb: N; ev_ebitda: N };
  };
  estimates: Est[]; estimates_fwd: Record<"SALES" | "EBITDA" | "NI" | "EPS", Est[]>;
  meta: { source: string; fetched_at: string | null; errors: string[]; as_of: string };
}
/** One drawn cell: its value and whether it is filed or an estimate (and whose). */
interface Val { v: N; est: boolean; src?: string; derived?: boolean }

const FIGS = ["SALES", "EBITDA", "EBIT", "NI", "EPS", "CFO", "CFI", "CFF", "ASSETS", "CASH", "DEBT", "NETDEBT", "EQUITY"];
const SHOWN = 6;  // fiscal-year columns in the tables (fewer when the panel is narrow)
const COL_PX = 82;  // room one year column needs
const EST_METRIC: Record<string, string> = { SALES: "receita", EBITDA: "ebitda", NI: "lucro_liq", EPS: "lpa" };
const NONE: Val = { v: null, est: false };

/** 123940000000 → 123.94B (two decimals, the reference's style); EPS keeps plain decimals. */
function money(x: N, eps = false): string {
  if (x == null || !Number.isFinite(x)) return "—";
  if (eps) return num(x, 2);
  const a = Math.abs(x);
  const [d, u] = a >= 1e12 ? [1e12, "T"] : a >= 1e9 ? [1e9, "B"] : a >= 1e6 ? [1e6, "M"] : a >= 1e3 ? [1e3, "K"] : [1, ""];
  return `${x < 0 ? "-" : ""}${num(a / d, 2)}${u}`;
}
const growth = (a: N, b: N): N => (a == null || b == null || b === 0 ? null : (a - b) / Math.abs(b));
const gtext = (g: N) => (g == null || !Number.isFinite(g) ? "—" : `${g > 0 ? "+" : g < 0 ? "-" : ""}${num(Math.abs(g) * 100, 1)}%`);
const mult = (x: N) => (x == null || !Number.isFinite(x) || x <= 0 ? null : x);
const monthName = (mm: string | null) => mm
  ? new Intl.DateTimeFormat(t("pt-BR", "en-US"), { month: "short", timeZone: "UTC" }).format(new Date(Date.UTC(2001, Number(mm) - 1, 15))).replace(".", "")
  : "";

const SVG = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(SVG, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  return e;
}
/** Round tick step (1, 2, 2.5, 5 × 10^k), about n ticks. */
function step(span: number, n = 3): number {
  const raw = span / n;
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? 10 * p;
}

register({
  name: "EM",
  title: ["Matriz de resultados", "Earnings Matrix"],
  needsSecurity: true,
  tails: [...FIGS, "YOY", "QOQ"],
  usage: "<TICKER> EM [SALES|EBITDA|EBIT|NI|EPS|CFO|CFI|CFF|ASSETS|CASH|DEBT|NETDEBT|EQUITY] [YOY|QOQ]",
  help: [
    "Um número por todos os trimestres que a empresa arquivou: trimestres nas linhas, anos fiscais nas colunas, o total anual e os últimos 12 meses embaixo, e o crescimento ao lado (a/a ou contra o trimestre anterior). Escolha Receita, EBITDA, EBIT, Lucro líquido, LPA, linhas do balanço ou os três fluxos de caixa. Verde = arquivado (as mesmas DFP/ITR da CVM ou 10-K/10-Q da SEC do FIN; trimestres sem número próprio são refeitos do acumulado no ano, e o 4º trimestre é o ano menos 9 meses). Branco = estimativa: consenso FactSet quando há chave (só exibição, não exportado), senão as suas estimativas do EST. Embaixo, P/L, P/VPA, P/VP e EV/EBITDA dos últimos 12 meses, dos próximos 12 meses e dos dois próximos anos fiscais. ← → percorrem os anos.",
    "One figure across every quarter a company has filed: quarters down the side, fiscal years across, the annual total and the trailing twelve months beneath, and the growth beside it (year on year or quarter on quarter). Pick Sales, EBITDA, EBIT, Net income, EPS, the balance-sheet lines or the three cash flows. Green is filed (the same CVM DFP/ITR or SEC 10-K/10-Q statements FIN prints; quarters without their own figure are rebuilt from year to date, and Q4 is the year less nine months). White is the estimate: FactSet consensus when a key is saved (display only, not exported), else your own EST records. Along the bottom, P/E, P/S, P/B and EV/EBITDA trailing, forward (next twelve months) and for the next two fiscal years. ← → page through the years.",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const fig = FIGS.find((f) => tails.includes(f)) ?? "SALES";
    const qoq = tails.includes("QOQ");
    const set = (drop: (x: string) => boolean, add: string) => v.retail([...tails.filter((x) => !drop(x)), add]);

    loading(v, "CVM / SEC");
    let d: Data;
    try {
      d = await api<Data>(`/api/em/${encodeURIComponent(sec)}?${qs({ figure: fig })}`, { signal: v.signal, timeoutMs: 240_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const meta = d.figures.find((f) => f.code === d.figure)!;
    const eps = d.kind === "eps";
    const name = (f: Fig) => t(f.pt, f.en);

    // ---- estimates: FactSet consensus (annual, display only) over the user's EST records
    let cons: { metric: string; period: string; value: number }[] = [];
    let consNote = "";
    const fixture = d.meta.source === "FIXTURE";
    if (!fixture && fsSupported(sec) && await fsConfigured()) {
      try {
        const c = await fsConsensus(sec, v.signal);
        cons = c.no_coverage ? [] : c.items;
        consNote = cons.length ? fsNotice() : (c.message ?? "");
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        consNote = `FactSet: ${(e as Error).message}`;
      }
    }
    // No FactSet numbers: Yahoo's consensus for the current and next fiscal year (EPS and sales only), display only too.
    let consSrc = "FactSet";
    if (!fixture && !cons.length) {
      try {
        const a = await api<any>(`/api/analyst/${encodeURIComponent(sec)}`, { signal: v.signal });
        for (const p of [a.periods?.fy1, a.periods?.fy2]) {
          const fy = p?.label ? 2000 + Number(String(p.label).slice(2)) : NaN;
          if (!Number.isFinite(fy) || (p.currency && d.currency && p.currency !== d.currency)) continue;  // VALE3: USD estimates
          if (p.eps != null) cons.push({ metric: "lpa", period: String(fy), value: p.eps });
          if (p.revenue != null) cons.push({ metric: "receita", period: String(fy), value: p.revenue });
        }
        if (cons.length) { consSrc = "Yahoo"; consNote = t("Consenso do Yahoo Finance (LPA e receita; só exibição, não exportado).", "Yahoo Finance consensus (EPS and sales; display only, not exported)."); }
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
      }
    }
    const consFor = (metric: string | null, fy: number): Est | null => {
      const c = metric ? cons.find((i) => i.metric === metric && i.period === String(fy)) : null;
      return c ? { period: String(fy), value: c.value, source: consSrc } : null;
    };
    const userFor = (list: Est[], period: string): Est | null =>
      list.filter((e) => e.period === period).sort((a, b) => (b.as_of ?? "").localeCompare(a.as_of ?? ""))[0] ?? null;

    // ---- the grid of values: filed years, then estimate years
    const byFy = new Map(d.years.map((y) => [y.fy, y]));
    const lastFy = d.years.length ? d.years[d.years.length - 1].fy : new Date().getFullYear() - 1;
    const estYears = new Set<number>();
    for (const e of d.estimates) estYears.add(Number(e.period.slice(0, 4)));
    for (const c of cons) if (c.metric === meta.estimate) estYears.add(Number(c.period));
    const maxFy = Math.max(lastFy, ...[...estYears].filter((y) => y > lastFy && y <= lastFy + 3));
    const allFys: number[] = [];
    for (let y = d.years.length ? d.years[0].fy : lastFy; y <= maxFy; y++) allFys.push(y);

    const quarter = (fy: number, k: number): Val => {
      const c = byFy.get(fy)?.quarters[k];
      if (c && c.value != null) return { v: c.value, est: false, derived: c.derived };
      const u = userFor(d.estimates, `${fy}Q${k + 1}`);
      return u ? { v: u.value, est: true, src: u.source } : NONE;
    };
    const annual = (fy: number): Val => {
      const c = byFy.get(fy)?.annual;
      if (c && c.value != null) return { v: c.value, est: false };
      const e = consFor(meta.estimate, fy) ?? userFor(d.estimates, String(fy));
      return e ? { v: e.value, est: true, src: e.source } : NONE;
    };
    const prevQ = (fy: number, k: number): Val => (qoq ? (k ? quarter(fy, k - 1) : quarter(fy - 1, 3)) : quarter(fy - 1, k));

    // ---- toolbar
    let page = 0;  // years scrolled back from the newest window
    let shown = SHOWN;
    const maxPage = () => Math.max(0, allFys.length - shown);
    const back = el("button", { class: "ibtn sm", "aria-label": t("Anos anteriores", "Earlier years"), title: t("Anos anteriores", "Earlier years"),
                                onclick: () => { page = Math.min(maxPage(), page + 1); drawTables(); } }, "←");
    const fwd = el("button", { class: "ibtn sm", "aria-label": t("Anos seguintes", "Later years"), title: t("Anos seguintes", "Later years"),
                               onclick: () => { page = Math.max(0, page - 1); drawTables(); } }, "→");
    const figField = pickField(name(meta), () => d.figures.map((f, i): MenuItem => ({
      label: name(f), checked: f.code === d.figure, run: () => set((x) => FIGS.includes(x), f.code),
      sep: i === 5 || i === 8,
    })), "em-pick");
    const growField = pickField(qoq ? t("T/T", "QoQ") : t("A/A", "YoY"), () => [
      { label: t("A/A — contra o mesmo trimestre do ano anterior", "YoY — against the same quarter a year earlier"), checked: !qoq, run: () => set((x) => x === "YOY" || x === "QOQ", "YOY") },
      { label: t("T/T — contra o trimestre anterior", "QoQ — against the previous quarter"), checked: qoq, run: () => set((x) => x === "YOY" || x === "QOQ", "QOQ") },
    ], "em-pick");
    v.tool.replaceChildren(withBar(v, { sec: v.ctx.security, title: t("Matriz de resultados", "Earnings Matrix"), fns: [["EE", t("Resultados e estimativas", "Earnings & estimates")], ["EEG", t("Gráfico de estimativas", "Estimates graph")], ["FIN", t("Análise financeira", "Financial analysis")], ["EST", t("Suas estimativas", "Your estimates")]] }, el("div", { class: "toolbar em-tool" },
      figField, growField, el("span", { class: "tb-sep" }), back, fwd, el("span", { class: "tb-spacer" }),
      el("span", { class: "em-legend" },
        el("span", { class: "em-key filed" }), t("Arquivado", "Filed"),
        el("span", { class: "em-key est" }), t("Estimado", "Estimated")))));

    // ---- tables
    const valTbl = el("div", { class: "em-tblwrap" });
    const grwTbl = el("div", { class: "em-tblwrap" });
    const qName = (k: number) => `${t(`T${k + 1}`, `Q${k + 1}`)} ${monthName(d.quarter_months[k])}`;
    const cls = (x: Val, extra = "") => `n ${x.v == null ? "em-none" : x.est ? "em-est" : "em-filed"} ${extra}`.trim();
    const tip = (x: Val) => x.est ? t(`Estimativa (${x.src})`, `Estimate (${x.src})`)
      : x.derived ? t("Calculado: acumulado no ano menos o anterior (sem número próprio arquivado)", "Derived: year to date less the previous one (no figure of its own filed)") : "";

    function grid(fys: number[], cellOf: (fy: number, row: number) => [string, string, string], ttmCell: [string, string]) {
      const head = el("tr", {}, el("th", {}), ...fys.map((fy) => el("th", { class: "n" }, String(fy))));
      const rows = [0, 1, 2, 3, 4].map((r) => el("tr", { class: r === 4 ? "em-annual" : "" },
        el("td", { class: "em-rl" }, r < 4 ? qName(r) : t("Anual", "Annual")),
        ...fys.map((fy) => { const [text, c, title] = cellOf(fy, r); return el("td", { class: c, title }, text); })));
      const ttm = el("tr", { class: "em-ttm" }, el("td", { class: "em-rl" }, t("12M", "TTM")),
        el("td", { class: ttmCell[1], colspan: String(fys.length) }, ttmCell[0]));
      return el("table", { class: "em-tbl" }, el("thead", {}, head), el("tbody", {}, ...rows, ttm));
    }

    function drawTables() {
      const room = valTbl.clientWidth || 600;
      shown = Math.max(2, Math.min(SHOWN, Math.floor((room - 80) / COL_PX)));
      page = Math.min(page, maxPage());
      const end = allFys.length - page;
      const fys = allFys.slice(Math.max(0, end - shown), end);
      back.toggleAttribute("disabled", page >= maxPage());
      fwd.toggleAttribute("disabled", page <= 0);
      const vt = d.ttm?.value ?? null;
      fill(valTbl, grid(fys, (fy, r) => {
        const x = r < 4 ? quarter(fy, r) : annual(fy);
        return [money(x.v, eps), cls(x, x.derived ? "em-der" : ""), tip(x)];
      }, [money(vt, eps), vt == null ? "n em-none" : "n em-filed"]));
      fill(grwTbl, grid(fys, (fy, r) => {
        const x = r < 4 ? quarter(fy, r) : annual(fy);
        const b = r < 4 ? prevQ(fy, r) : annual(fy - 1);
        const g = growth(x.v, b.v);
        const est = x.est || b.est;
        const dir = g == null ? "em-none" : est ? "em-est" : g < 0 ? "em-down" : "em-up";
        return [gtext(g), `n ${dir}`, est ? t("Usa estimativa", "Uses an estimate") : ""];
      }, (() => {
        const g = growth(vt, d.ttm?.prior ?? null);  // against the TTM a year earlier
        return [gtext(g), `n ${g == null ? "em-none" : g < 0 ? "em-down" : "em-up"}`] as [string, string];
      })()));
    }

    // ---- charts
    const unit = name(meta).toUpperCase();
    const annBox = el("div", { class: "em-chart" });
    const qBox = el("div", { class: "em-chart" });

    function axis(root: SVGSVGElement, lo: number, hi: number, y: (v: number) => number, x0: number, x1: number) {
      const st = step(hi - lo);
      for (let v = Math.ceil(lo / st) * st; v <= hi + st / 2; v += st) {
        root.append(svg("line", { x1: x0, x2: x1, y1: y(v), y2: y(v), class: v === 0 ? "em-zero" : "em-grid" }));
        root.append(svg("text", { x: x0 - 6, y: y(v) + 4, "text-anchor": "end", class: "em-axis" }, v === 0 ? "0" : money(v, eps)));
      }
    }
    function yearLabel(root: SVGSVGElement, x: number, yy: number, fy: number) {
      root.append(svg("text", { x, y: yy, "text-anchor": "end", transform: `rotate(-30 ${x} ${yy})`, class: "em-axis em-yr" }, String(fy)));
    }
    function scale(vals: number[], H: number, padT: number, padB: number, zero: boolean) {
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (zero) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
      if (lo === hi) { lo -= Math.abs(lo) * 0.1 || 1; hi += Math.abs(hi) * 0.1 || 1; }
      const pad = (hi - lo) * 0.08;
      if (!zero || lo < 0) lo -= pad;
      hi += pad;
      return { lo, hi, y: (v: number) => padT + ((hi - v) / (hi - lo)) * (H - padT - padB) };
    }

    function drawAnnual() {
      const W = Math.max(annBox.clientWidth, 260), H = Math.max(annBox.clientHeight, 180);
      const padL = 58, padR = 14, padT = 14, padB = 34;
      const pts = allFys.map((fy) => ({ fy, ...annual(fy) })).filter((p) => p.v != null) as ({ fy: number; v: number } & Val)[];
      annBox.replaceChildren();
      if (!pts.length) { annBox.append(el("div", { class: "em-empty" }, t("Sem dados anuais", "No annual figures"))); return; }
      const { lo, hi, y } = scale(pts.map((p) => p.v), H, padT, padB, false);
      const x = (i: number) => padL + (allFys.length === 1 ? (W - padL - padR) / 2 : (i / (allFys.length - 1)) * (W - padL - padR));
      const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "em-svg" });
      axis(root, lo, hi, y, padL, W - padR);
      allFys.forEach((fy, i) => yearLabel(root, x(i) + 6, H - 12, fy));
      const xi = (fy: number) => x(allFys.indexOf(fy));
      for (let i = 1; i < pts.length; i++) {
        const a = pts[i - 1], b = pts[i];
        root.append(svg("line", { x1: xi(a.fy), y1: y(a.v), x2: xi(b.fy), y2: y(b.v), class: b.est ? "em-ln est" : "em-ln" }));
      }
      for (const p of pts) {
        const c = svg("circle", { cx: xi(p.fy), cy: y(p.v), r: 4, class: p.est ? "em-dot est" : "em-dot" });
        c.append(svg("title", {}, `${p.fy}: ${money(p.v, eps)}${p.est ? ` (${t("estimativa", "estimate")} ${p.src})` : ""}`));
        root.append(c);
      }
      annBox.append(root);
    }

    function drawQuarterly() {
      const W = Math.max(qBox.clientWidth, 260), H = Math.max(qBox.clientHeight, 180);
      const padL = 52, padR = 10, padT = 14, padB = 34;
      const bars: { fy: number; k: number; x: Val }[] = [];
      for (const fy of allFys) for (let k = 0; k < 4; k++) bars.push({ fy, k, x: quarter(fy, k) });
      const vals = bars.map((b) => b.x.v).filter((v): v is number => v != null);
      qBox.replaceChildren();
      if (!vals.length) { qBox.append(el("div", { class: "em-empty" }, t("Sem dados trimestrais", "No quarterly figures"))); return; }
      const { lo, hi, y } = scale(vals, H, padT, padB, true);
      const slot = (W - padL - padR) / bars.length;
      const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "em-svg" });
      axis(root, lo, hi, y, padL, W - padR);
      bars.forEach((b, i) => {
        const cx = padL + i * slot;
        if (b.k === 0) yearLabel(root, cx + slot * 2 + 6, H - 12, b.fy);
        if (b.x.v == null) return;
        const top = Math.min(y(b.x.v), y(0)), h = Math.max(1, Math.abs(y(b.x.v) - y(0)));
        const r = svg("rect", { x: cx + slot * 0.1, width: Math.max(1, slot * 0.8), y: top, height: h,
                                class: b.x.est ? "em-bar est" : b.x.v < 0 ? "em-bar neg" : "em-bar" });
        r.append(svg("title", {}, `${qName(b.k)} ${b.fy}: ${money(b.x.v, eps)}${b.x.est ? ` (${t("estimativa", "estimate")} ${b.x.src})` : ""}`));
        root.append(r);
      });
      qBox.append(root);
    }

    // ---- multiples
    function multiples(): HTMLElement | null {
      const m = d.multiples;
      if (!m) return null;
      // FY1: the first fiscal year without a filed annual figure.
      const fy1 = d.years.length && d.years[d.years.length - 1].annual.value == null ? lastFy : lastFy + 1;
      const fy2 = fy1 + 1;
      const estOf = (f: "SALES" | "EBITDA" | "NI" | "EPS", fy: number): N =>
        (consFor(EST_METRIC[f], fy) ?? userFor(d.estimates_fwd[f] ?? [], String(fy)))?.value ?? null;
      // Next twelve months: the rest of FY1 and the start of FY2, weighted by time.
      const fy1End = (() => {
        const last = d.years[d.years.length - 1];
        if (!last) return null;
        const e = new Date(`${last.end}T12:00:00Z`);
        if (fy1 > last.fy) e.setUTCFullYear(e.getUTCFullYear() + (fy1 - last.fy));
        return e;
      })();
      const w = fy1End ? Math.min(1, Math.max(0, (fy1End.getTime() - Date.now()) / (365.25 * 864e5))) : 1;
      const ntm = (f: "SALES" | "EBITDA" | "NI" | "EPS"): N => {
        const a = estOf(f, fy1), b = estOf(f, fy2);
        if (a == null) return null;
        return b == null ? a : w * a + (1 - w) * b;
      };
      const pe = (ni: N, epsEst: N): N => mult(ni != null && m.market_cap ? m.market_cap / ni
        : epsEst != null && m.trailing.pe != null && m.ttm.eps ? m.trailing.pe * m.ttm.eps / epsEst : null);
      const by = (sales: N, ebitda: N, ni: N, epsEst: N) => ({
        pe: pe(ni, epsEst), ps: mult(sales != null && m.market_cap ? m.market_cap / sales : null),
        pb: mult(m.trailing.pb), ev_ebitda: mult(ebitda != null && m.ev ? m.ev / ebitda : null),
      });
      const cols = [
        { h: t("Últ. 12M", "Trailing"), v: { pe: mult(m.trailing.pe), ps: mult(m.trailing.ps), pb: mult(m.trailing.pb), ev_ebitda: mult(m.trailing.ev_ebitda) } },
        { h: t("Próx. 12M", "Forward"), v: by(ntm("SALES"), ntm("EBITDA"), ntm("NI"), ntm("EPS")) },
        { h: `FY ${fy1}`, v: by(estOf("SALES", fy1), estOf("EBITDA", fy1), estOf("NI", fy1), estOf("EPS", fy1)) },
        { h: `FY ${fy2}`, v: by(estOf("SALES", fy2), estOf("EBITDA", fy2), estOf("NI", fy2), estOf("EPS", fy2)) },
      ];
      const rows: [keyof typeof cols[0]["v"], string][] = [["pe", t("P/L", "P/E")], ["ps", t("P/Receita", "P/S")], ["pb", t("P/VP", "P/B")], ["ev_ebitda", "EV/EBITDA"]];
      return el("table", { class: "em-tbl em-mult" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Múltiplo", "Multiple")), ...cols.map((c) => el("th", { class: "n" }, c.h)))),
        el("tbody", {}, ...rows.map(([k, label]) => el("tr", {}, el("td", { class: "em-rl" }, label),
          ...cols.map((c, i) => {
            const x = c.v[k];
            return x == null ? el("td", { class: "n em-none em-lead" }, el("span", {}), "—")
              : el("td", { class: `n ${i === 0 ? "em-trail" : "em-fwd"}` }, `${num(x, 2)}x`);
          })))));
    }

    // ---- page
    const asOf = el("div", { class: "em-asof" });
    const tickAsOf = () => {
      const m = ageMinutes(d.meta.as_of);
      asOf.textContent = m == null ? "" : m < 1 ? t("Atualizado agora", "As of just now")
        : t(`Atualizado há ${m} min`, `As of ${m} min ago`);
    };
    tickAsOf();
    const timer = window.setInterval(tickAsOf, 30_000);
    v.onDispose(() => window.clearInterval(timer));

    const notes = [...d.meta.errors, ...(consNote && cons.length ? [] : consNote ? [consNote] : [])];
    const multTbl = multiples();
    const page$ = el("div", { class: "em" },
      el("div", { class: "em-pair" },
        el("section", {}, el("div", { class: "cap em-cap" }, `${t("Valores", "Values")}, ${eps ? `${d.currency} ${t("por ação", "per share")}` : d.currency}`), valTbl),
        el("section", {}, el("div", { class: "cap em-cap" }, qoq ? t("Crescimento, contra o trimestre anterior", "Growth, quarter on quarter")
          : t("Crescimento, ano contra ano", "Growth, year on year")), grwTbl)),
      el("div", { class: "em-pair em-charts" },
        el("section", {}, el("div", { class: "cap em-cap" }, `${t("Anual", "Annual")} ${unit}`), annBox),
        el("section", {}, el("div", { class: "cap em-cap" }, `${t("Trimestral", "Quarterly")} ${unit}`), qBox)),
      multTbl,
      ...notes.map((n) => el("div", { class: "note" }, n)),
      el("div", { class: "em-foot" }, asOf, cons.length ? el("span", { class: "em-fs" }, fsNotice()) : null));
    fill(v.body, page$);
    drawTables();
    const redraw = () => { drawAnnual(); drawQuarterly(); };
    requestAnimationFrame(redraw);
    let raf = 0, lastW = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        redraw();
        const w = valTbl.clientWidth;
        if (Math.abs(w - lastW) > 4) { lastW = w; drawTables(); }
      });
    });
    ro.observe(valTbl);
    ro.observe(annBox);
    ro.observe(qBox);
    v.onDispose(() => ro.disconnect());

    v.status({ source: d.meta.source, base: d.currency, ingested: d.meta.fetched_at,
               ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24) });
    // Export: the filed figures and the user's own estimates — never the FactSet consensus.
    v.setExport(() => exportOf(d, allFys, name(meta), qName));
  },
});

function exportOf(d: Data, fys: number[], figName: string, qName: (k: number) => string): ExportData {
  const byFy = new Map(d.years.map((y) => [y.fy, y]));
  const own = (period: string) => d.estimates.find((e) => e.period === period)?.value ?? null;
  const cell = (fy: number, r: number) => {
    const y = byFy.get(fy);
    const filed = r < 4 ? y?.quarters[r].value : y?.annual.value;
    return filed ?? own(r < 4 ? `${fy}Q${r + 1}` : String(fy));
  };
  return {
    name: `em_${d.security.ticker}_${d.figure.toLowerCase()}`,
    header: [`${figName} (${d.currency})`, ...fys.map(String)],
    rows: [0, 1, 2, 3, 4].map((r) => [r < 4 ? qName(r) : "Annual", ...fys.map((fy) => cell(fy, r))]),
  } as ExportData;
}
