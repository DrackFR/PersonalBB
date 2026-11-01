// IVS — implied-volatility surface of a B3 underlying (volsurface.py: brapi Pro chains; IV from the source when present,
// else the in-house Black-Scholes of OPT with T = DU/252 and r = DI1 at each expiry; dividends ignored unless the
// put-call-parity forward is chosen). Layout: KPI strip; the 3D surface (canvas, isometric projection, drag to rotate,
// wheel to zoom, double-click to reset; coloured by IV, real quotes as dots) beside the smiles per expiry (IV × K/F,
// strike or call delta) and the ATM term structure; then the term-structure table and the quotes of one expiry
// (with the reason each excluded quote was left out). Nothing is extrapolated: empty cells stay empty.
import "./volsurface.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import { el, fill, loading, showError, sourceBadge, table, type Col } from "../ui";
import { cssVar } from "./charts";

interface SmilePt { strike: number; k: number; mny: number; mnyf: number; iv: number; origin: "bs" | "source"; side: "call" | "put"; delta_call: number | null; symbol: string }
interface Quote {
  symbol: string; side: "call" | "put" | null; strike: number; mny: number; mnyf: number; price: number | null; basis: string | null;
  bid: number | null; ask: number | null; close: number | null; quote_date: string | null; volume: number | null; oi: number | null;
  style: string | null; iv: number | null; origin: string | null; iv_bs: number | null; iv_source: number | null;
  excluded: string | null; delta_call: number | null; otm: boolean;
}
interface Expiry {
  expiry: string; monthly: boolean; trade_date: string; du: number; t: number; rate_annual: number; rate_kind: string; forward: number;
  fwd_used: "spot" | "parity"; q: number; parity: { forward: number; q_implied: number; strikes: number[]; ratio_to_model: number } | null;
  smile: SmilePt[]; atm_iv: number | null; atm_extrapolated: boolean | null; iv_25c: number | null; iv_25p: number | null;
  rr25: number | null; bf25: number | null; points: Quote[]; n_series: number; n_smile: number; excluded: Record<string, number>;
  origins: { bs: number; source: number };
}
interface Term { expiry: string; du: number; t: number; atm_iv: number | null; atm_extrapolated: boolean | null; w: number | null; fwd_vol: number | null; calendar_arb: boolean; rr25: number | null; bf25: number | null; rate: number }
interface Surface {
  underlying: string; spot: number; spot_source: string; trade_date: string; params: any; expirations: string[]; expiries: Expiry[];
  term: Term[]; grid: { mny: number[]; rows: { expiry: string; du: number; t: number; iv: (number | null)[] }[] }; iv_range: [number, number] | null;
  rates: any; excluded: Record<string, number>; n_points: number; n_series: number; source: string; ingested_at: string | null;
  stale: boolean; errors: string[]; fixture: boolean; notes: { pt: string[]; en: string[] };
}

const REASON: Record<string, [string, string]> = {
  no_side: ["tipo desconhecido", "unknown type"], crossed: ["livro cruzado (bid > ask)", "crossed book (bid > ask)"],
  no_quote: ["sem negócio nem bid/ask", "no trade nor bid/ask"], stale: ["último negócio antigo", "older last trade"],
  below_min_price: ["prêmio abaixo do mínimo", "premium below minimum"], wide_spread: ["spread largo", "wide spread"],
  below_intrinsic: ["abaixo do intrínseco", "below intrinsic"], no_time_value: ["sem valor extrínseco", "no time value"],
  above_max: ["acima do máximo teórico", "above theoretical max"], no_convergence: ["IV não convergiu", "IV did not converge"],
  no_source_iv: ["sem IV da fonte", "no source IV"], no_price: ["sem preço", "no price"], expired: ["vence hoje", "expires today"],
  invalid_input: ["dados inválidos", "invalid input"], no_iv: ["sem IV", "no IV"],
};
const reason = (r: string | null) => (r ? t(...(REASON[r] ?? [r, r])) : "");
const PALETTE = ["--g-c", "--g-a", "--g-b", "--g-d", "--g-e", "--g-f"];
const seriesColor = (i: number) => `var(${PALETTE[i % PALETTE.length]})`;
const dashOf = (i: number) => (i < PALETTE.length ? "" : "5 3");   // 7th+ expiry: same hues, dashed
const ivp = (x: number | null | undefined, d = 1) => (x == null ? "—" : pct(x, d));
const pp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x) * 100, 2)} pp`);
const shortDate = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(2, 4)}`;

type XMode = "kf" | "strike" | "delta";

register({
  name: "IVS",
  title: ["Superfície de volatilidade implícita", "Implied volatility surface"],
  needsSecurity: true,
  usage: "<TICKER> IVS",
  examples: ["PETR4 IVS", "VALE3 IVS", "BOVA11 IVS"],
  help: [
    "Superfície de volatilidade implícita de um ativo da B3 com opções listadas (cadeias da brapi Pro; sem token só PETR4): sorriso por vencimento (IV × K/F, × strike ou × delta da call), estrutura a termo da IV no dinheiro (com variância total, vol a termo entre vencimentos e alerta quando a variância total cai), risk reversal e butterfly de 25Δ, a superfície em 3D (arraste para girar, roda para zoom, duplo clique para voltar; cor = IV; pontos = cotações reais) e a tabela das cotações com o motivo de cada exclusão. IV: a da fonte (brapi: dias corridos/365, binomial nas americanas) quando existe; senão Black-Scholes europeu próprio com T = dias úteis/252 e r = DI1 interpolado no vencimento (CDI se faltar). Dividendos ignorados (q = 0) — ou, em Forward: paridade, o carrego implícito pela paridade put-call nos strikes perto do dinheiro (todas as IVs passam a ser próprias). Sorriso = lado fora do dinheiro (puts abaixo do forward, calls acima). Filtros: sem negócio nem livro, livro cruzado, último negócio antigo, prêmio abaixo de R$ 0,05, spread acima de 50% do meio, IV que não inverte. Nada é extrapolado nem suavizado. Opções dos EUA: a fonte de opções não cobre.",
    "Implied volatility surface of a B3 underlying with listed options (brapi Pro chains; without a token only PETR4): smile per expiry (IV × K/F, × strike or × call delta), ATM IV term structure (with total variance, forward vol between expiries and a flag when total variance falls), 25Δ risk reversal and butterfly, the 3D surface (drag to rotate, wheel to zoom, double-click to reset; colour = IV; dots = real quotes) and the quotes table with the reason for each exclusion. IV: the source's (brapi: calendar days/365, binomial for American series) when present; else our European Black-Scholes with T = business days/252 and r = DI1 interpolated at the expiry (CDI as fallback). Dividends ignored (q = 0) — or, with Forward: parity, the carry implied by put-call parity on the strikes nearest the money (all IVs are then our own). Smile = out-of-the-money side (puts below the forward, calls above). Filters: no trade nor book, crossed book, older last trade, premium below R$ 0.05, spread above 50% of the mid, IV that does not invert. Nothing is extrapolated or smoothed. US options: not covered by the options source.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const st = { n: 6, weekly: false, iv: "auto", fwd: "spot", x: "kf" as XMode };
    let data: Surface | null = null;
    const hidden = new Set<string>();
    let tableExp: string | null = null;
    const view3d = { yaw: -0.65, pitch: 0.45, zoom: 1 };   // kept across reloads of the same panel
    let dispose3d = () => {};
    v.onDispose(() => dispose3d());
    const smileHolder = el("div");
    const legendHolder = el("span");
    const refreshSmile = () => {
      if (!data) return;
      fill(legendHolder, legend(data));
      fill(smileHolder, smileSvg(data, st.x, hidden));
    };

    const sel = (title: string, opts: [string, string][], cur: string, on: (x: string) => void) => {
      const s = el("select", { title }, ...opts.map(([val, label]) => el("option", { value: val, selected: val === cur }, label))) as HTMLSelectElement;
      s.addEventListener("change", () => on(s.value));
      return s;
    };
    const tool = () => v.tool.replaceChildren(el("span", { class: "chips" },
      ...[4, 6, 9, 12].map((n) => el("button", { class: `chip ${st.n === n ? "on" : ""}`, title: t(`Até ${n} vencimentos`, `Up to ${n} expiries`),
        onclick: () => { st.n = n; tool(); load(); } }, `${n}V`)),
      el("button", { class: `chip ${st.weekly ? "on" : ""}`, title: t("Incluir vencimentos semanais", "Include weekly expiries"),
        onclick: () => { st.weekly = !st.weekly; tool(); load(); } }, t("Semanais", "Weeklies"))),
      sel(t("Origem da IV", "IV origin"), [["auto", t("IV: fonte, senão BS", "IV: source, else BS")], ["own", t("IV: só BS próprio", "IV: own BS only")],
        ["source", t("IV: só da fonte", "IV: source only")]], st.iv, (x) => { st.iv = x; load(); }),
      sel(t("Forward usado no BS e na moneyness", "Forward used in BS and moneyness"), [["spot", t("Forward: à vista, q = 0", "Forward: spot, q = 0")],
        ["parity", t("Forward: paridade put-call", "Forward: put-call parity")]], st.fwd, (x) => { st.fwd = x; load(); }),
      sel(t("Eixo do sorriso", "Smile axis"), [["kf", "K/F"], ["strike", "Strike"], ["delta", t("Δ da call", "Call Δ")]], st.x,
        (x) => { st.x = x as XMode; refreshSmile(); }),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") }, t("Atualizar", "Refresh")),
      el("button", { class: "btn", onclick: () => v.run(`${sec} OPT`), title: t("Cadeia de opções (OPT)", "Options chain (OPT)") }, "OPT"));
    tool();

    async function load(refresh = false) {
      if (!data) loading(v, "brapi Pro");
      try {
        const d: Surface = await api(`/api/ivs/${encodeURIComponent(sec)}?${qs({ n: st.n, weekly: st.weekly ? 1 : undefined, iv: st.iv,
          fwd: st.fwd, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        data = d;
        if (!d.expiries.some((e) => e.expiry === tableExp)) tableExp = d.expiries[0]?.expiry ?? null;
        paint(d);
      } catch (e) {
        showError(v, e);
        data = null;
      }
    }

    function paint(d: Surface) {
      const front = d.term.find((x) => x.atm_iv != null);
      const back = [...d.term].reverse().find((x) => x.atm_iv != null);
      const fe = d.expiries.find((e) => e.expiry === front?.expiry);
      const exclTitle = Object.entries(d.excluded).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} · ${reason(k)}`).join("\n");
      const r = d.rates;
      const rateLbl = r.kind === "di1" ? t(`DI1 por vencimento (${date(r.session)})`, `DI1 per expiry (${date(r.session)})`)
        : r.kind === "cdi" ? t(`CDI ${pct(r.annual, 2)} plano — DI1 indisponível`, `flat CDI ${pct(r.annual, 2)} — DI1 unavailable`)
        : r.kind === "override" ? t(`r informada ${pct(r.annual, 2)}`, `r override ${pct(r.annual, 2)}`) : `r ${pct(r.annual, 2)} (fixture)`;
      const head = el("div", { class: "ivs-head" },
        el("div", { class: "ivs-big-wrap" },
          el("div", { class: "ivs-lbl" }, `IV ATM · ${d.underlying}${front ? ` · ${shortDate(front.expiry)}` : ""}`),
          el("div", { class: "ivs-big" }, front?.atm_iv != null ? num(front.atm_iv * 100, 1) : "—", el("span", { class: "ivs-unit" }, "%")),
          el("div", { class: "ivs-sub" }, `${t("Ativo", "Spot")} ${num(d.spot, 2)} · ${t("pregão", "session")} ${date(d.trade_date)}`)),
        el("div", { class: "ivs-kpis" },
          kpi("RR 25Δ", pp(fe?.rr25), t("call − put", "call − put"), t("IV da call 25Δ menos a da put 25Δ (vencimento mais curto)", "25Δ call IV minus 25Δ put IV (front expiry)")),
          kpi("BF 25Δ", pp(fe?.bf25), t("asas − ATM", "wings − ATM"), t("Média das IVs 25Δ menos a ATM", "Mean of the 25Δ IVs minus ATM")),
          kpi(t("Termo", "Term"), front && back && front !== back ? pp(back.atm_iv! - front.atm_iv!) : "—",
            front && back && front !== back ? `${shortDate(front.expiry)} → ${shortDate(back.expiry)}` : "", t("IV ATM do último vencimento menos a do primeiro", "Last expiry ATM IV minus the first")),
          kpi(t("Pontos", "Points"), `${d.n_points}`, t(`de ${d.n_series} séries`, `of ${d.n_series} series`), exclTitle || undefined),
          kpi("r", r.kind === "di1" ? "DI1" : r.kind === "cdi" ? "CDI" : pct(r.annual, 2), rateLbl, r.source ?? undefined)));
      const chips = el("div", { class: "chips ivs-chips" },
        d.fixture ? el("span", { class: "covchip ivs-fixture" }, t("Dados FICTÍCIOS (modo fixtures)", "FICTIONAL data (fixtures mode)")) : null,
        el("span", { class: "covchip", title: d.spot_source }, `${t("à vista", "spot")}: ${d.spot_source}`),
        ...d.errors.map((e) => el("span", { class: "covchip down" }, e)));

      dispose3d();
      const { node: surf, dispose } = surface3d(d, view3d);
      dispose3d = dispose;
      refreshSmile();
      const smileBox = el("section", { class: "ivs-card" },
        el("div", { class: "ivs-card-h" }, el("h4", {}, t("Sorriso por vencimento", "Smile by expiry")), legendHolder), smileHolder);
      const termBox = el("section", { class: "ivs-card" }, el("h4", {}, t("Estrutura a termo · IV ATM", "Term structure · ATM IV")), termSvg(d));
      const main = el("div", { class: "ivs-main" },
        el("section", { class: "ivs-card ivs-3d" }, el("div", { class: "ivs-card-h" }, el("h4", {}, t("Superfície 3D · K/F × vencimento", "3D surface · K/F × expiry")),
          el("span", { class: "ivs-hint" }, t("arraste = girar · roda = zoom · duplo clique = voltar", "drag = rotate · wheel = zoom · double-click = reset"))), surf),
        el("div", { class: "ivs-side" }, smileBox, termBox));

      const expSel = el("select", { title: t("Vencimento da tabela", "Table expiry") },
        ...d.expiries.map((e) => el("option", { value: e.expiry, selected: e.expiry === tableExp }, `${date(e.expiry)} · ${e.du} DU`))) as HTMLSelectElement;
      const quotesBox = el("div");
      const showQuotes = () => {
        const e = d.expiries.find((x) => x.expiry === tableExp);
        fill(quotesBox, e ? quotesTable(e) : null);
      };
      expSel.addEventListener("change", () => { tableExp = expSel.value; showQuotes(); });
      showQuotes();

      fill(v.body, el("div", { class: "ivs-root" }, head, chips, main,
        el("section", { class: "ivs-card" }, el("h4", {}, t("Vencimentos", "Expiries")), termTable(d)),
        el("section", { class: "ivs-card" }, el("div", { class: "ivs-card-h" }, el("h4", {}, t("Cotações do vencimento", "Quotes of the expiry")), expSel), quotesBox),
        el("div", { class: "ivs-notes" }, ...(t("pt", "en") === "pt" ? d.notes.pt : d.notes.en).map((x) => el("p", {}, x)))));

      v.subtitle(`${d.underlying} · ${d.expiries.length} ${t("vencimentos", "expiries")}`);
      v.setExport(() => ({
        name: `${d.underlying}_IVS_${d.trade_date}`,
        header: ["expiry", "du", "symbol", "side", "strike", "k_over_s", "k_over_f", "premium", "basis", "bid", "ask", "volume", "open_interest",
          "iv", "iv_origin", "iv_bs", "iv_source", "call_delta", "in_smile", "excluded"],
        rows: d.expiries.flatMap((e) => e.points.map((p) => [e.expiry, e.du, p.symbol, p.side, p.strike, p.mny, p.mnyf, p.price, p.basis, p.bid, p.ask,
          p.volume, p.oi, p.iv, p.origin, p.iv_bs, p.iv_source, p.delta_call, p.iv != null && p.otm ? 1 : 0, p.excluded])),
      }));
      v.status({ source: `${d.source || "brapi"} · ${t("IVS", "IVS")}`, event: d.trade_date, ingested: d.ingested_at,
                 base: `${t("T = DU/252", "T = DU/252")} · ${rateLbl} · ${d.params.fwd === "parity" ? t("forward da paridade", "parity forward") : "q = 0"}`,
                 ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
    }

    function legend(d: Surface) {
      return el("span", { class: "ivs-legend" }, ...d.expiries.map((e, i) => el("button", {
        class: `ivs-lg ${hidden.has(e.expiry) ? "off" : ""}`, title: t("Mostrar/ocultar", "Show/hide"),
        onclick: () => { if (hidden.has(e.expiry)) hidden.delete(e.expiry); else hidden.add(e.expiry); refreshSmile(); } },
        el("i", { style: { background: seriesColor(i) } }), `${shortDate(e.expiry)}${e.monthly ? "" : " W"}`)));
    }

    await load();
  },
});

const kpi = (label: string, value: string, sub?: string, title?: string) =>
  el("div", { class: "ivs-kpi", title }, el("div", { class: "ivs-kl" }, label), el("div", { class: "ivs-kv" }, value), sub ? el("div", { class: "ivs-ks" }, sub) : null);

// ------------------------------------------------------------------ SVG helpers
const NS = "http://www.w3.org/2000/svg";
function svgRoot(w: number, h: number, cls: string) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", cls);
  const add = (tag: string, attrs: Record<string, string | number>, text?: string, parent: Element = s) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    parent.append(e);
    return e;
  };
  return { s, add };
}
const tip = (e: Element, text: string) => e.append(Object.assign(document.createElementNS(NS, "title"), { textContent: text }));

function niceTicks(lo: number, hi: number, n = 5): number[] {
  const span = hi - lo || 1;
  const raw = span / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) ?? 10 * mag;
  const out: number[] = [];
  for (let x = Math.ceil(lo / step) * step; x <= hi + 1e-12; x += step) out.push(Math.round(x / step) * step);
  return out;
}

// ------------------------------------------------------------------ smile
function smileSvg(d: Surface, mode: XMode, hidden: Set<string>): SVGSVGElement {
  const W = 560, H = 250, L = 40, R = 10, T = 10, B = 26;
  const { s, add } = svgRoot(W, H, "ivs-svg");
  const xOf = (p: SmilePt) => (mode === "kf" ? p.mnyf : mode === "strike" ? p.strike : p.delta_call == null ? null : 1 - p.delta_call);
  const shown = d.expiries.map((e, i) => ({ e, i })).filter(({ e }) => !hidden.has(e.expiry) && e.smile.length);
  const pts = shown.flatMap(({ e }) => e.smile.map((p) => [xOf(p), p.iv] as [number | null, number]).filter((q) => q[0] != null)) as [number, number][];
  if (!pts.length) {
    add("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "ivs-ax" }, t("sem pontos", "no points"));
    return s;
  }
  let x0 = Math.min(...pts.map((p) => p[0])), x1 = Math.max(...pts.map((p) => p[0]));
  if (x1 - x0 < 1e-9) { x0 -= 0.05; x1 += 0.05; }
  let y0 = Math.min(...pts.map((p) => p[1])), y1 = Math.max(...pts.map((p) => p[1]));
  const pad = (y1 - y0) * 0.08 || 0.02;
  y0 = Math.max(0, y0 - pad); y1 += pad;
  const X = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R), Y = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  for (const y of niceTicks(y0 * 100, y1 * 100, 5)) {
    add("line", { x1: L, x2: W - R, y1: Y(y / 100), y2: Y(y / 100), class: "ivs-grid" });
    add("text", { x: L - 4, y: Y(y / 100) + 3, "text-anchor": "end", class: "ivs-ax" }, `${num(y, y % 1 ? 1 : 0)}%`);
  }
  const xt = mode === "delta" ? [0.1, 0.25, 0.5, 0.75, 0.9].map((dl) => 1 - dl).filter((x) => x >= x0 && x <= x1)
    : mode === "kf" ? niceTicks(x0 * 100, x1 * 100, 6).map((x) => x / 100) : niceTicks(x0, x1, 6);
  for (const x of xt) {
    add("text", { x: X(x), y: H - 10, "text-anchor": "middle", class: "ivs-ax" },
      mode === "kf" ? `${num(x * 100, 0)}%` : mode === "delta" ? `${num(1 - x, 2)}` : num(x, 2));
  }
  add("text", { x: W - R, y: H - 1, "text-anchor": "end", class: "ivs-ax" },
    mode === "kf" ? "K/F" : mode === "delta" ? t("Δ da call (puts OTM à esquerda)", "call Δ (OTM puts on the left)") : "strike");
  const atmX = mode === "kf" ? 1 : mode === "delta" ? 0.5 : d.spot;
  if (atmX >= x0 && atmX <= x1) add("line", { x1: X(atmX), x2: X(atmX), y1: T, y2: H - B, class: "ivs-atm" });
  for (const { e, i } of shown) {
    const c = seriesColor(i);
    const ps = e.smile.map((p) => ({ p, x: xOf(p) })).filter((q) => q.x != null).sort((a, b) => a.x! - b.x!);
    add("polyline", { points: ps.map((q) => `${X(q.x!).toFixed(1)},${Y(q.p.iv).toFixed(1)}`).join(" "), fill: "none", stroke: c, "stroke-width": 1.6,
      "stroke-dasharray": dashOf(i), "stroke-linejoin": "round" });
    for (const { p, x } of ps) {
      const dot = add("circle", { cx: X(x!), cy: Y(p.iv), r: 2.4, fill: p.origin === "source" ? c : "var(--bg-panel)", stroke: c, "stroke-width": 1.2 });
      tip(dot, `${p.symbol} · ${date(e.expiry)} · K ${num(p.strike, 2)} · K/F ${num(p.mnyf * 100, 1)}% · Δ ${num(p.delta_call, 2)}\nIV ${ivp(p.iv, 2)} · ${p.origin === "source" ? t("IV da fonte (brapi)", "source IV (brapi)") : t("BS próprio", "own BS")}`);
    }
  }
  add("text", { x: L + 4, y: T + 9, class: "ivs-ax" }, t("● IV da fonte   ○ BS próprio", "● source IV   ○ own BS"));
  return s;
}

// ------------------------------------------------------------------ term structure
function termSvg(d: Surface): SVGSVGElement {
  const W = 560, H = 190, L = 40, R = 10, T = 10, B = 26;
  const { s, add } = svgRoot(W, H, "ivs-svg");
  const rows = d.term.filter((r) => r.atm_iv != null);
  if (!rows.length) {
    add("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "ivs-ax" }, t("sem IV no dinheiro", "no ATM IV"));
    return s;
  }
  const vals = [...rows.map((r) => r.atm_iv!), ...rows.flatMap((r) => (r.fwd_vol != null ? [r.fwd_vol] : []))];
  let y0 = Math.min(...vals), y1 = Math.max(...vals);
  const pad = (y1 - y0) * 0.12 || 0.02;
  y0 = Math.max(0, y0 - pad); y1 += pad;
  const d0 = 0, d1 = Math.max(...rows.map((r) => r.du)) * 1.04;
  const X = (x: number) => L + ((x - d0) / (d1 - d0)) * (W - L - R), Y = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  for (const y of niceTicks(y0 * 100, y1 * 100, 4)) {
    add("line", { x1: L, x2: W - R, y1: Y(y / 100), y2: Y(y / 100), class: "ivs-grid" });
    add("text", { x: L - 4, y: Y(y / 100) + 3, "text-anchor": "end", class: "ivs-ax" }, `${num(y, y % 1 ? 1 : 0)}%`);
  }
  for (const x of niceTicks(0, d1, 6)) add("text", { x: X(x), y: H - 10, "text-anchor": "middle", class: "ivs-ax" }, `${x}`);
  add("text", { x: W - R, y: H - 1, "text-anchor": "end", class: "ivs-ax" }, t("dias úteis", "business days"));
  // forward vol between expiries: dashed steps
  let prev = 0;
  for (const r of d.term) {
    if (r.atm_iv == null) continue;
    if (r.fwd_vol != null) add("line", { x1: X(prev), x2: X(r.du), y1: Y(r.fwd_vol), y2: Y(r.fwd_vol), class: "ivs-fwd" });
    prev = r.du;
  }
  add("polyline", { points: rows.map((r) => `${X(r.du).toFixed(1)},${Y(r.atm_iv!).toFixed(1)}`).join(" "), fill: "none", stroke: "var(--chart-accent, var(--accent))", "stroke-width": 2 });
  for (const r of rows) {
    const dot = add("circle", { cx: X(r.du), cy: Y(r.atm_iv!), r: 3.2, fill: r.calendar_arb ? "var(--down)" : "var(--chart-accent, var(--accent))",
      stroke: r.atm_extrapolated ? "var(--stale)" : "none", "stroke-width": 1.5 });
    tip(dot, `${date(r.expiry)} · ${r.du} DU · IV ATM ${ivp(r.atm_iv, 2)}${r.fwd_vol != null ? ` · vol a termo ${ivp(r.fwd_vol, 2)}` : ""}` +
      `${r.calendar_arb ? t(" · variância total caiu (sem vol a termo)", " · total variance fell (no forward vol)") : ""}` +
      `${r.atm_extrapolated ? t(" · ATM pelo ponto mais próximo", " · ATM from the nearest point") : ""}`);
    add("text", { x: X(r.du), y: Y(r.atm_iv!) - 6, "text-anchor": "middle", class: "ivs-ax" }, shortDate(r.expiry).slice(0, 5));
  }
  add("text", { x: L + 4, y: T + 9, class: "ivs-ax" }, t("━ IV ATM   ╍ vol a termo entre vencimentos", "━ ATM IV   ╍ forward vol between expiries"));
  return s;
}

// ------------------------------------------------------------------ tables
function termTable(d: Surface): HTMLElement {
  const byExp = new Map(d.term.map((r) => [r.expiry, r]));
  const rows = d.expiries.map((e) => ({ ...e, ...byExp.get(e.expiry)!, q_impl: e.parity?.q_implied ?? null, f_par: e.parity?.forward ?? null }));
  const cols: Col<any>[] = [
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x, r) => `${date(x)}${r.monthly ? "" : " (W)"}` },
    { key: "du", label: "DU", num: true },
    { key: "rate_annual", label: "r", num: true, fmt: (x) => pct(x, 2), headTitle: t("Taxa anual (DI1 no DU do vencimento, ou CDI)", "Annual rate (DI1 at the expiry's DU, or CDI)") },
    { key: "forward", label: "F", num: true, fmt: (x) => num(x, 2), headTitle: t("Forward usado (S·e^((r−q)T))", "Forward used (S·e^((r−q)T))") },
    { key: "atm_iv", label: "IV ATM", num: true, fmt: (x, r) => (x == null ? null : `${ivp(x, 2)}${r.atm_extrapolated ? "*" : ""}`),
      headTitle: t("* = ponto mais próximo (sem strikes dos dois lados do forward)", "* = nearest point (no strikes on both sides of the forward)") },
    { key: "fwd_vol", label: t("Vol a termo", "Fwd vol"), num: true, fmt: (x, r) => (r.calendar_arb ? el("span", { class: "down", title: t("Variância total caiu", "Total variance fell") }, "↓w") : x == null ? null : ivp(x, 2)) },
    { key: "rr25", label: "RR 25Δ", num: true, fmt: (x) => (x == null ? null : pp(x)) },
    { key: "bf25", label: "BF 25Δ", num: true, fmt: (x) => (x == null ? null : pp(x)) },
    { key: "q_impl", label: t("q impl.", "impl. q"), num: true, fmt: (x) => (x == null ? null : pct(x, 2)),
      headTitle: t("Carrego implícito pela paridade put-call (dividendos, aluguel, exercício antecipado; assincronia de fechamentos)", "Carry implied by put-call parity (dividends, borrow, early exercise; asynchronous closes)") },
    { key: "n_smile", label: t("Pontos", "Points"), num: true },
    { key: "n_series", label: t("Séries", "Series"), num: true },
    { key: "excluded", label: t("Excluídas", "Excluded"), fmt: (x: Record<string, number>) => Object.entries(x).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} ${reason(k)}`).join(" · ") || "—" },
  ];
  return table(rows, cols, {});
}

function quotesTable(e: Expiry): HTMLElement {
  const cols: Col<Quote>[] = [
    { key: "strike", label: "Strike", num: true, fmt: (x) => num(x, 2) },
    { key: "side", label: t("Tipo", "Type"), fmt: (x, r) => `${x ?? "—"}${r.style === "american" ? " (A)" : ""}` },
    { key: "symbol", label: t("Série", "Series") },
    { key: "mnyf", label: "K/F", num: true, fmt: (x) => `${num(x * 100, 1)}%` },
    { key: "price", label: t("Prêmio", "Prem."), num: true, fmt: (x) => (x == null ? null : num(x, 2)),
      cls: (_x, r) => (r.basis === "mid" ? "ivs-mid" : r.basis === "close_stale" ? "ivs-stale" : "") },
    { key: "bid", label: "Bid", num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "ask", label: "Ask", num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "volume", label: "Vol", num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "oi", label: "OI", num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "iv", label: "IV", num: true, fmt: (x) => (x == null ? null : ivp(x, 2)) },
    { key: "origin", label: t("Origem", "Origin"), fmt: (x) => (x === "source" ? t("fonte", "source") : x === "bs" ? "BS" : null) },
    { key: "iv_bs", label: "IV BS", num: true, fmt: (x) => (x == null ? null : ivp(x, 2)), headTitle: t("Nossa inversão (conferência)", "Our inversion (cross-check)") },
    { key: "iv_source", label: t("IV fonte", "Src IV"), num: true, fmt: (x) => (x == null ? null : ivp(x, 2)), headTitle: t("brapi: dias corridos/365, binomial nas americanas", "brapi: calendar days/365, binomial for American") },
    { key: "delta_call", label: t("Δ call", "Call Δ"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "excluded", label: t("Situação", "Status"), fmt: (x, r) => (x ? el("span", { class: "muted" }, reason(x)) : r.otm ? t("no sorriso", "in smile") : t("ITM (fora do sorriso)", "ITM (not in smile)")) },
  ];
  return el("div", { class: "ivs-quotes" },
    table(e.points, cols, { sortable: true, rowClass: (r) => (r.excluded ? "ivs-excl" : r.otm ? "" : "ivs-itm") }),
    el("div", { class: "ivs-note" }, t(
      `Pregão ${date(e.trade_date)} · DU ${e.du} · r ${pct(e.rate_annual, 2)} · F ${num(e.forward, 2)}${e.fwd_used === "parity" ? ` (paridade, q ${pct(e.q, 2)})` : " (q = 0)"}. Itálico = meio do bid/ask; âmbar = último negócio antigo; (A) = americana.`,
      `Session ${date(e.trade_date)} · DU ${e.du} · r ${pct(e.rate_annual, 2)} · F ${num(e.forward, 2)}${e.fwd_used === "parity" ? ` (parity, q ${pct(e.q, 2)})` : " (q = 0)"}. Italic = bid/ask mid; amber = older last trade; (A) = American.`)));
}

// ------------------------------------------------------------------ 3D surface (canvas)
type RGB = [number, number, number];
function parseColor(c: string): RGB | null {
  const h = /^#([0-9a-f]{6})$/i.exec(c.trim());
  if (h) { const n = parseInt(h[1], 16); return [n >> 16, (n >> 8) & 255, n & 255]; }
  const m = /^rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i.exec(c.trim());
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}
/** IV colour ramp from the theme's palette tokens: low = blue → teal → green → yellow → orange → red = high. */
function ramp(): (x: number) => string {
  const stops = ["--g-c", "--g-f", "--g-b", "--g-e", "--g-a", "--down"].map((v) => parseColor(cssVar(v))).filter(Boolean) as RGB[];
  if (stops.length < 2) return () => cssVar("--accent");
  return (x: number) => {
    const u = Math.max(0, Math.min(1, x)) * (stops.length - 1);
    const i = Math.min(stops.length - 2, Math.floor(u)), f = u - i;
    const a = stops[i], b = stops[i + 1];
    return `rgb(${Math.round(a[0] + (b[0] - a[0]) * f)},${Math.round(a[1] + (b[1] - a[1]) * f)},${Math.round(a[2] + (b[2] - a[2]) * f)})`;
  };
}
function withAlpha(c: string, a: number): string {
  const p = parseColor(c);
  return p ? `rgba(${p[0]},${p[1]},${p[2]},${a})` : c;
}

function surface3d(d: Surface, view: { yaw: number; pitch: number; zoom: number }): { node: HTMLElement; dispose: () => void } {
  const cv = el("canvas", { class: "ivs-canvas" }) as HTMLCanvasElement;
  const tipBox = el("div", { class: "ivs-tip" });
  const bar = el("div", { class: "ivs-bar" });
  const wrap = el("div", { class: "ivs-3d-wrap" }, cv, tipBox, bar);
  const rows = d.grid.rows;
  const nodes = d.grid.mny;
  // trim grid columns no expiry has data for
  let c0 = nodes.length, c1 = -1;
  rows.forEach((r) => r.iv.forEach((x, j) => { if (x != null) { c0 = Math.min(c0, j); c1 = Math.max(c1, j); } }));
  if (c1 < c0 || !d.iv_range) {
    fill(wrap, el("div", { class: "ivs-empty" }, t("Sem dados suficientes para a superfície (≥ 2 pontos num vencimento).", "Not enough data for the surface (≥ 2 points in an expiry).")));
    return { node: wrap, dispose: () => {} };
  }
  const mny = nodes.slice(c0, c1 + 1);
  const grid = rows.map((r) => r.iv.slice(c0, c1 + 1));
  const [ivLo, ivHi] = d.iv_range;
  const tLo = rows[0].t, tHi = rows[rows.length - 1].t;
  const nx = (m: number) => ((m - mny[0]) / (mny[mny.length - 1] - mny[0] || 1)) * 2 - 1;
  const ny = (tt: number) => (tHi > tLo ? ((tt - tLo) / (tHi - tLo)) * 2 - 1 : 0);
  const nz = (iv: number) => ((iv - ivLo) / (ivHi - ivLo || 1)) * 1.3 - 0.65;
  const DEF = { yaw: -0.65, pitch: 0.45, zoom: 1 };
  let hover: { sx: number; sy: number; label: string } | null = null;
  let proj: { sx: number; sy: number; label: string }[] = [];

  const paint = () => {
    const r = cv.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    const W = r.width, H = r.height;
    const scale = Math.min(W, H) * 0.34 * view.zoom;
    const cx = W / 2, cy = H / 2 + 10;
    const cyaw = Math.cos(view.yaw), syaw = Math.sin(view.yaw), cp = Math.cos(view.pitch), sp = Math.sin(view.pitch);
    const P = (x: number, y: number, z: number) => {
      const x1 = x * cyaw - y * syaw, y1 = x * syaw + y * cyaw;
      return { sx: cx + x1 * scale, sy: cy - (y1 * sp + z * cp) * scale, depth: y1 * cp - z * sp };
    };
    const col = ramp();
    const muted = cssVar("--text-muted") || "#888";
    const gridC = cssVar("--chart-grid") || muted;
    const panel = cssVar("--bg-panel") || "#000";
    const font = `10px ${cssVar("--stack-num") || "sans-serif"}`;
    ctx.font = font;
    // floor and axes
    const zf = -0.65;
    ctx.strokeStyle = withAlpha(gridC, 0.55);
    ctx.lineWidth = 1;
    const line = (a: { sx: number; sy: number }, b: { sx: number; sy: number }) => { ctx.beginPath(); ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke(); };
    const mTicks = niceTicks(mny[0] * 100, mny[mny.length - 1] * 100, 5).map((x) => x / 100);
    for (const m of mTicks) line(P(nx(m), -1, zf), P(nx(m), 1, zf));
    rows.forEach((rw) => line(P(-1, ny(rw.t), zf), P(1, ny(rw.t), zf)));
    line(P(-1, -1, zf), P(-1, -1, 0.65));
    ctx.fillStyle = muted;
    ctx.textAlign = "center";
    for (const m of mTicks) { const q = P(nx(m), -1.12, zf); ctx.fillText(`${num(m * 100, 0)}%`, q.sx, q.sy + 4); }
    { const q = P(0, -1.32, zf); ctx.fillText("K/F", q.sx, q.sy + 6); }
    ctx.textAlign = "left";
    rows.forEach((rw) => { const q = P(1.08, ny(rw.t), zf); ctx.fillText(shortDate(rw.expiry).slice(0, 5), q.sx, q.sy + 3); });
    ctx.textAlign = "right";
    for (const iv of niceTicks(ivLo * 100, ivHi * 100, 4)) { const q = P(-1.06, -1, nz(iv / 100)); ctx.fillText(`${num(iv, 0)}%`, q.sx, q.sy + 3); }
    // mesh: quads (or triangles with one missing corner), far to near
    const polys: { pts: { sx: number; sy: number }[]; depth: number; iv: number }[] = [];
    for (let i = 0; i + 1 < grid.length; i++) {
      for (let j = 0; j + 1 < mny.length; j++) {
        const corners = [[i, j], [i, j + 1], [i + 1, j + 1], [i + 1, j]].filter(([a, b]) => grid[a][b] != null);
        if (corners.length < 3) continue;
        const ps = corners.map(([a, b]) => P(nx(mny[b]), ny(rows[a].t), nz(grid[a][b]!)));
        const ivm = corners.reduce((s, [a, b]) => s + grid[a][b]!, 0) / corners.length;
        polys.push({ pts: ps, depth: ps.reduce((s, p) => s + p.depth, 0) / ps.length, iv: ivm });
      }
    }
    polys.sort((a, b) => b.depth - a.depth);
    ctx.lineWidth = 0.6;
    ctx.strokeStyle = withAlpha(panel, 0.55);
    for (const pg of polys) {
      ctx.beginPath();
      pg.pts.forEach((p, k) => (k ? ctx.lineTo(p.sx, p.sy) : ctx.moveTo(p.sx, p.sy)));
      ctx.closePath();
      ctx.fillStyle = withAlpha(col((pg.iv - ivLo) / (ivHi - ivLo || 1)), 0.9);
      ctx.fill();
      ctx.stroke();
    }
    // one expiry only (or isolated rows): the smile line itself
    if (grid.length === 1) {
      ctx.lineWidth = 2;
      ctx.beginPath();
      let started = false;
      grid[0].forEach((iv, j) => {
        if (iv == null) { started = false; return; }
        const p = P(nx(mny[j]), 0, nz(iv));
        ctx.strokeStyle = col((iv - ivLo) / (ivHi - ivLo || 1));
        if (!started) { ctx.moveTo(p.sx, p.sy); started = true; } else ctx.lineTo(p.sx, p.sy);
      });
      ctx.stroke();
    }
    // real quotes (smile points inside the grid range)
    proj = [];
    const ink = cssVar("--text-primary") || "#fff";
    d.expiries.forEach((e) => {
      const rw = rows.find((x) => x.expiry === e.expiry);
      if (!rw) return;
      for (const p of e.smile) {
        if (p.mnyf < mny[0] || p.mnyf > mny[mny.length - 1]) continue;
        const q = P(nx(p.mnyf), ny(rw.t), nz(p.iv));
        ctx.fillStyle = withAlpha(ink, 0.85);
        ctx.fillRect(q.sx - 1.2, q.sy - 1.2, 2.4, 2.4);
        proj.push({ sx: q.sx, sy: q.sy, label: `${date(e.expiry)} · ${p.symbol} · K ${num(p.strike, 2)} · K/F ${num(p.mnyf * 100, 1)}% · IV ${ivp(p.iv, 2)}` });
      }
    });
    rows.forEach((rw, i) => grid[i].forEach((iv, j) => {
      if (iv == null) return;
      const q = P(nx(mny[j]), ny(rw.t), nz(iv));
      proj.push({ sx: q.sx, sy: q.sy, label: `${date(rw.expiry)} · K/F ${num(mny[j] * 100, 1)}% · IV ${ivp(iv, 2)} (${t("malha", "mesh")})` });
    }));
    if (hover) {
      ctx.strokeStyle = ink;
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(hover.sx, hover.sy, 4, 0, Math.PI * 2); ctx.stroke();
    }
  };
  let frame = 0;
  const redraw = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(); }); };
  const ro = new ResizeObserver(redraw);
  ro.observe(cv);
  const mo = new MutationObserver(() => { paintBar(); redraw(); });   // theme switch: canvas colours come from tokens
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  const dispose = () => { cancelAnimationFrame(frame); ro.disconnect(); mo.disconnect(); };

  let drag: { x: number; y: number } | null = null;
  cv.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY }; cv.setPointerCapture(e.pointerId); });
  cv.addEventListener("pointermove", (e) => {
    if (drag) {
      view.yaw += (e.clientX - drag.x) * 0.01;
      view.pitch = Math.max(0.02, Math.min(1.5, view.pitch + (e.clientY - drag.y) * 0.01));
      drag = { x: e.clientX, y: e.clientY };
      hover = null; tipBox.textContent = "";
      redraw();
      return;
    }
    const r = cv.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    let best: typeof hover = null, bd = 144;
    for (const p of proj) { const dd = (p.sx - mx) ** 2 + (p.sy - my) ** 2; if (dd < bd) { bd = dd; best = p; } }
    if (best !== hover) { hover = best; tipBox.textContent = best ? best.label : ""; redraw(); }
  });
  const end = () => { drag = null; };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("pointerleave", () => { if (!drag && hover) { hover = null; tipBox.textContent = ""; redraw(); } });
  cv.addEventListener("wheel", (e) => { e.preventDefault(); view.zoom = Math.max(0.5, Math.min(2.5, view.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1))); redraw(); }, { passive: false });
  cv.addEventListener("dblclick", () => { Object.assign(view, DEF); redraw(); });

  function paintBar() {
    const col = ramp();
    const stops = Array.from({ length: 11 }, (_, i) => `${col(i / 10)} ${i * 10}%`).join(", ");
    fill(bar, el("span", {}, ivp(ivLo, 0)), el("i", { style: { background: `linear-gradient(90deg, ${stops})` } }), el("span", {}, ivp(ivHi, 0)));
  }
  paintBar();
  return { node: wrap, dispose };
}
