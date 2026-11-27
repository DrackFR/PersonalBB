// IVS — implied-volatility surface of a B3 underlying (volsurface.py: brapi Pro chains; IV from the source when present,
// else the in-house Black-Scholes of OPT with T = DU/252 and r = DI1 at each expiry; dividends ignored unless the
// put-call-parity forward is chosen). Layout after reference 26 ("Options Volatility Surface"): view tabs (Vol Table ·
// 3D Surface · Term · Skew · Prices · Notes) with the IV origin, forward and refresh at the right; a controls row (smile
// axis, number of expiries, weeklies); one line of key figures; then the view. 3D: the surface (canvas, drag to rotate,
// wheel / + − to zoom, Flat, Copy image, Track, Legend, Reset) beside two small charts — IV vs term at one moneyness
// and IV vs moneyness at one expiry — that follow the node under the cursor. Nothing is extrapolated.
import "./volsurface.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import { el, fill, loading, showError, sourceBadge, table, toast, type Col } from "../ui";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";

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
const N_SERIES = 8;   // --series-1 … --series-8
const seriesColor = (i: number) => `var(--series-${(i % N_SERIES) + 1})`;
const dashOf = (i: number) => (i < N_SERIES ? "" : "5 3");   // 9th+ expiry: same hues, dashed
const ivp = (x: number | null | undefined, d = 1) => (x == null ? "—" : pct(x, d));
const pp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x) * 100, 2)} pp`);
const shortDate = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(2, 4)}`;

type XMode = "kf" | "strike" | "delta";

register({
  name: "IVS",
  title: ["Superfície de volatilidade implícita", "Implied volatility surface"],
  needsSecurity: true,
  usage: "<TICKER> IVS",
  examples: ["PETR4 IVS", "VALE3 IVS", "BOVA11 IVS", "BTC-USD.CRYPTO IVS", "ETH-USD.CRYPTO IVS"],
  help: [
    "Superfície de volatilidade implícita de um ativo da B3 com opções listadas (cadeias da brapi Pro; sem token só PETR4): sorriso por vencimento (IV × K/F, × strike ou × delta da call), estrutura a termo da IV no dinheiro (com variância total, vol a termo entre vencimentos e alerta quando a variância total cai), risk reversal e butterfly de 25Δ, a superfície em 3D (arraste para girar, roda para zoom, duplo clique para voltar; cor = IV; pontos = cotações reais) e a tabela das cotações com o motivo de cada exclusão. IV: a da fonte (brapi: dias corridos/365, binomial nas americanas) quando existe; senão Black-Scholes europeu próprio com T = dias úteis/252 e r = DI1 interpolado no vencimento (CDI se faltar). Dividendos ignorados (q = 0) — ou, em Forward: paridade, o carrego implícito pela paridade put-call nos strikes perto do dinheiro (todas as IVs passam a ser próprias). Sorriso = lado fora do dinheiro (puts abaixo do forward, calls acima). Filtros: sem negócio nem livro, livro cruzado, último negócio antigo, prêmio abaixo de R$ 0,05, spread acima de 50% do meio, IV que não inverte. Nada é extrapolado nem suavizado. Opções dos EUA: a fonte de opções não cobre.",
    "Implied volatility surface of a B3 underlying with listed options (brapi Pro chains; without a token only PETR4): smile per expiry (IV × K/F, × strike or × call delta), ATM IV term structure (with total variance, forward vol between expiries and a flag when total variance falls), 25Δ risk reversal and butterfly, the 3D surface (drag to rotate, wheel to zoom, double-click to reset; colour = IV; dots = real quotes) and the quotes table with the reason for each exclusion. IV: the source's (brapi: calendar days/365, binomial for American series) when present; else our European Black-Scholes with T = business days/252 and r = DI1 interpolated at the expiry (CDI as fallback). Dividends ignored (q = 0) — or, with Forward: parity, the carry implied by put-call parity on the strikes nearest the money (all IVs are then our own). Smile = out-of-the-money side (puts below the forward, calls above). Filters: no trade nor book, crossed book, older last trade, premium below R$ 0.05, spread above 50% of the mid, IV that does not invert. Nothing is extrapolated or smoothed. US options: not covered by the options source.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const st = { n: 6, weekly: false, iv: "auto", fwd: "spot", x: "kf" as XMode, view: "3d" as ViewKey };
    let data: Surface | null = null;
    const hidden = new Set<string>();
    let tableExp: string | null = null;
    // the slices shown beside the 3D surface: a moneyness node (K/F) and an expiry; kept across reloads
    const pick: { mny: number; expiry: string | null } = { mny: 1, expiry: null };
    const view3d = { yaw: -0.65, pitch: 0.45, zoom: 1 };   // kept across reloads of the same panel
    const opts3d = { rotate: true, track: true, legend: true };
    let dispose3d = () => {};
    v.onDispose(() => dispose3d());
    const smileHolder = el("div");
    const legendHolder = el("span");
    const refreshSmile = () => {
      if (!data) return;
      fill(legendHolder, legend(data));
      fill(smileHolder, smileSvg(data, st.x, hidden));
    };

    const sel = (title: string, opts: [string, string][], cur: string, on: (x: string) => void, cls = "") => {
      const s = el("select", { title, class: cls || undefined }, ...opts.map(([val, label]) => el("option", { value: val, selected: val === cur }, label))) as HTMLSelectElement;
      s.addEventListener("change", () => on(s.value));
      return s;
    };
    const isDeribit = /^(BTC|ETH)(-USD|-USDT)?(\.CRYPTO|\.CR)?$/i.test(sec);
    const deribitCcy = isDeribit ? sec.toUpperCase().slice(0, 3) : null;
    // Toolbar (reference 26): the view tabs as a segmented control at the left; the quote settings IVS has (IV origin,
    // forward), refresh and the link to the chain at the right.
    const tool = () => v.tool.replaceChildren(
      el("span", { class: "seg ivs-views", role: "tablist" }, ...VIEWS.map(([key, pt, en]) => el("button", {
        role: "tab", "aria-selected": String(st.view === key), class: st.view === key ? "on" : "",
        onclick: () => { st.view = key; tool(); if (data) showView(data); } }, t(pt, en)))),
      el("span", { class: "tb-spacer" }),
      el("span", { class: "cap" }, "IV"),
      sel(t("Origem da IV", "IV origin"), [["auto", t("IV: fonte, senão BS", "IV: source, else BS")], ["own", t("IV: só BS próprio", "IV: own BS only")],
        ["source", t("IV: só da fonte", "IV: source only")]], st.iv, (x) => { st.iv = x; load(); }),
      el("span", { class: "cap" }, "Forward"),
      sel(t("Forward usado no BS e na moneyness", "Forward used in BS and moneyness"), [["spot", t("Forward: à vista, q = 0", "Forward: spot, q = 0")],
        ["parity", t("Forward: paridade put-call", "Forward: put-call parity")]], st.fwd, (x) => { st.fwd = x; load(); }),
      el("button", { class: "ibtn", onclick: () => load(true), title: isDeribit ? t("Atualizar — consultar Deribit", "Refresh — query Deribit") : t("Atualizar — ignorar cache e consultar a brapi", "Refresh — bypass cache and query brapi"),
        "aria-label": t("Atualizar", "Refresh") }, "⟳"),
      isDeribit
        ? el("button", { class: "btn", onclick: () => v.run(`DVOL ${deribitCcy}`), title: t("Volatilidade e futuros cripto (DVOL)", "Crypto volatility & futures (DVOL)") }, "DVOL")
        : el("button", { class: "btn", onclick: () => v.run(`${sec} OPT`), title: t("Cadeia de opções (OPT)", "Options chain (OPT)") }, "OPT"));
    tool();

    async function load(refresh = false) {
      if (!data) loading(v, isDeribit ? "Deribit" : "brapi Pro");
      try {
        const path = isDeribit ? `/api/deribit/ivs/${encodeURIComponent(deribitCcy!)}` : `/api/ivs/${encodeURIComponent(sec)}`;
        const d: Surface = await api(`${path}?${qs({ n: st.n, weekly: st.weekly ? 1 : undefined, iv: st.iv,
          fwd: st.fwd, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        data = d;
        if (!d.expiries.some((e) => e.expiry === tableExp)) tableExp = d.expiries[0]?.expiry ?? null;
        if (!d.expiries.some((e) => e.expiry === pick.expiry)) pick.expiry = d.expiries[0]?.expiry ?? null;
        paint(d);
      } catch (e) {
        showError(v, e);
        data = null;
      }
    }

    const viewHost = el("div", { class: "ivs-view" });

    function paint(d: Surface) {
      const front = d.term.find((x) => x.atm_iv != null);
      const back = [...d.term].reverse().find((x) => x.atm_iv != null);
      const fe = d.expiries.find((e) => e.expiry === front?.expiry);
      const exclTitle = Object.entries(d.excluded).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} · ${reason(k)}`).join("\n");
      const r = d.rates;
      const rateLbl = r.kind === "di1" ? t(`DI1 por vencimento (${date(r.session)})`, `DI1 per expiry (${date(r.session)})`)
        : r.kind === "cdi" ? t(`CDI ${pct(r.annual, 2)} plano — DI1 indisponível`, `flat CDI ${pct(r.annual, 2)} — DI1 unavailable`)
        : r.kind === "override" ? t(`r informada ${pct(r.annual, 2)}`, `r override ${pct(r.annual, 2)}`) : `r ${pct(r.annual, 2)} (fixture)`;
      // Controls row (reference 26): smile axis, how many expiries, weeklies; source marks and the expiry count at the right.
      const ctrl = el("div", { class: "ivs-ctrl" },
        sel(t("Eixo do sorriso", "Smile axis"), [["kf", "K/F"], ["strike", "Strike"], ["delta", t("Δ da call", "Call Δ")]], st.x,
          (x) => { st.x = x as XMode; refreshSmile(); }, "field"),
        el("span", { class: "seg sm" }, ...[4, 6, 9, 12].map((n) => el("button", { class: st.n === n ? "on" : "", "aria-pressed": String(st.n === n),
          title: t(`Até ${n} vencimentos`, `Up to ${n} expiries`), onclick: () => { st.n = n; load(); } }, `${n}V`))),
        el("label", { class: "ivs-ck", title: t("Incluir vencimentos semanais", "Include weekly expiries") },
          el("input", { type: "checkbox", checked: st.weekly, onchange: (e: Event) => { st.weekly = (e.target as HTMLInputElement).checked; load(); } }),
          t("Semanais", "Weeklies")),
        el("span", { class: "tb-spacer" }),
        d.fixture ? el("span", { class: "badge fixture" }, t("Dados FICTÍCIOS (modo fixtures)", "FICTIONAL data (fixtures mode)")) : null,
        el("span", { class: "ivs-src", title: d.spot_source }, `${t("à vista", "spot")}: ${d.spot_source}`),
        ...d.errors.map((e) => el("span", { class: "covchip down" }, e)),
        el("span", { class: "ivs-src" }, `${d.expiries.length} ${t("VENC.", "EXP")}`));
      // Figures of the former KPI tiles, as one label/value line (each with its explanation as the tooltip).
      const item = (k: string, val: string, title?: string, cls = "") =>
        el("span", { class: "scr-si", title }, el("span", { class: "scr-k" }, k), el("span", { class: `scr-v ${cls}`.trim() }, val));
      const strip = el("div", { class: "scr-strip ivs-strip" },
        item(`IV ATM${front ? ` ${shortDate(front.expiry)}` : ""}`, front?.atm_iv != null ? `${num(front.atm_iv * 100, 1)}%` : "—",
          `${t("Ativo", "Spot")} ${num(d.spot, 2)} · ${t("pregão", "session")} ${date(d.trade_date)}`, "ivs-lead"),
        item("RR 25Δ", pp(fe?.rr25), t("IV da call 25Δ menos a da put 25Δ (vencimento mais curto) — call − put", "25Δ call IV minus 25Δ put IV (front expiry) — call − put")),
        item("BF 25Δ", pp(fe?.bf25), t("Média das IVs 25Δ menos a ATM — asas − ATM", "Mean of the 25Δ IVs minus ATM — wings − ATM")),
        item(t("Termo", "Term"), front && back && front !== back ? pp(back.atm_iv! - front.atm_iv!) : "—",
          `${t("IV ATM do último vencimento menos a do primeiro", "Last expiry ATM IV minus the first")}${front && back && front !== back ? ` · ${shortDate(front.expiry)} → ${shortDate(back.expiry)}` : ""}`),
        item(t("Pontos", "Points"), `${d.n_points} ${t(`de ${d.n_series} séries`, `of ${d.n_series} series`)}`, exclTitle || undefined),
        item("r", r.kind === "di1" ? "DI1" : r.kind === "cdi" ? "CDI" : pct(r.annual, 2), `${rateLbl}${r.source ? ` · ${r.source}` : ""}`),
        item(t("Ativo", "Spot"), num(d.spot, 2), `${t("pregão", "session")} ${date(d.trade_date)}`));
      fill(v.body, el("div", { class: "ivs-root" }, ctrl, strip, viewHost));
      showView(d);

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

    /** The selected view (tab) under the strip; the 3D canvas exists only while its tab is open. */
    function showView(d: Surface) {
      dispose3d();
      dispose3d = () => {};
      if (st.view === "3d") {
        const side = sideCharts(d, pick);
        const { node: surf, dispose, ctl } = surface3d(d, view3d, opts3d, (i, j) => {
          pick.mny = d.grid.mny[j];
          pick.expiry = d.grid.rows[i].expiry;
          side.update();
        });
        dispose3d = dispose;
        // ghost text buttons of the 3D view (reference 26) — the ones the canvas supports
        const gb = (label: string, title: string, run: (b: HTMLButtonElement) => void, on?: boolean) => {
          const b = el("button", { class: `btn ghost sm${on ? " on" : ""}`, title, "aria-pressed": on == null ? undefined : String(on) }, label) as HTMLButtonElement;
          b.addEventListener("click", () => run(b));
          return b;
        };
        const toggle = (k: "rotate" | "track" | "legend") => (b: HTMLButtonElement) => {
          opts3d[k] = !opts3d[k]; b.classList.toggle("on", opts3d[k]); b.setAttribute("aria-pressed", String(opts3d[k])); ctl.redraw();
        };
        const ghosts = el("div", { class: "ivs-ghosts" },
          gb(t("Girar", "Rotate"), t("Arrastar gira a superfície", "Dragging rotates the surface"), toggle("rotate"), opts3d.rotate),
          gb("+", t("Aproximar (roda do mouse)", "Zoom in (mouse wheel)"), () => ctl.zoom(1.15)),
          gb("−", t("Afastar (roda do mouse)", "Zoom out (mouse wheel)"), () => ctl.zoom(1 / 1.15)),
          gb(t("Plano", "Flat"), t("Vista de cima (mapa de calor)", "View from above (heat map)"), () => ctl.flat()),
          gb(t("Copiar imagem", "Copy image"), t("Copia a imagem da superfície para a área de transferência", "Copies the surface image to the clipboard"), () => ctl.copy()),
          gb(t("Rastrear", "Track"), t("Leitura sob o cursor e cortes do ponto", "Readout under the cursor and the point's slices"), toggle("track"), opts3d.track),
          gb(t("Legenda", "Legend"), t("Escala de cores da IV", "IV colour scale"), toggle("legend"), opts3d.legend),
          gb(t("Voltar", "Reset"), t("Ângulo e zoom iniciais (duplo clique)", "Initial angle and zoom (double-click)"), () => ctl.reset()));
        fill(viewHost, el("div", { class: "ivs-main" },
          el("section", { class: "ivs-3d" }, ghosts, surf),
          el("div", { class: "ivs-side" }, side.term, side.mny)));
      } else if (st.view === "table") {
        fill(viewHost, el("section", { class: "card ivs-card" },
          el("div", { class: "card-h" }, el("span", {}, t("Superfície · IV por K/F e vencimento", "Surface · IV by K/F and expiry")),
            el("span", {}, t("vazio = sem cotação (nada é extrapolado)", "empty = no quote (nothing is extrapolated)"))),
          el("div", { class: "ivs-tbl" }, volTable(d))));
      } else if (st.view === "term") {
        fill(viewHost,
          el("section", { class: "card ivs-card" }, el("div", { class: "card-h" }, el("span", {}, t("Estrutura a termo · IV ATM", "Term structure · ATM IV"))), termSvg(d)),
          el("section", { class: "card ivs-card" }, el("div", { class: "card-h" }, el("span", {}, t("Vencimentos", "Expiries"))), el("div", { class: "ivs-tbl" }, termTable(d))));
      } else if (st.view === "skew") {
        refreshSmile();
        fill(viewHost, el("section", { class: "card ivs-card" },
          el("div", { class: "card-h" }, el("span", {}, t("Sorriso por vencimento", "Smile by expiry")), legendHolder), smileHolder));
      } else if (st.view === "prices") {
        const expSel = el("select", { class: "field sm", title: t("Vencimento da tabela", "Table expiry") },
          ...d.expiries.map((e) => el("option", { value: e.expiry, selected: e.expiry === tableExp }, `${date(e.expiry)} · ${e.du} DU`))) as HTMLSelectElement;
        const quotesBox = el("div");
        const showQuotes = () => {
          const e = d.expiries.find((x) => x.expiry === tableExp);
          fill(quotesBox, e ? quotesTable(e) : null);
        };
        expSel.addEventListener("change", () => { tableExp = expSel.value; showQuotes(); });
        showQuotes();
        fill(viewHost, el("section", { class: "card ivs-card" }, el("div", { class: "card-h" }, el("span", {}, t("Cotações do vencimento", "Quotes of the expiry")), expSel), quotesBox));
      } else {
        fill(viewHost, el("div", { class: "card ivs-card ivs-notes" }, ...(t("pt", "en") === "pt" ? d.notes.pt : d.notes.en).map((x) => el("p", {}, x))));
      }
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

type ViewKey = "table" | "3d" | "term" | "skew" | "prices" | "notes";
/** View tabs (reference 26: Vol Table · 3D Surface · Term · Skew · … · Prices), mapped to what IVS shows. */
const VIEWS: [ViewKey, string, string][] = [
  ["table", "Tabela de vol", "Vol Table"], ["3d", "Superfície 3D", "3D Surface"], ["term", "Termo", "Term"],
  ["skew", "Sorriso", "Skew"], ["prices", "Cotações", "Prices"], ["notes", "Notas", "Notes"],
];

/** Vol table: the surface grid (rows = expiries, columns = K/F nodes with any quote); empty cells stay empty. */
function volTable(d: Surface): HTMLElement {
  const nodes = d.grid.mny;
  let c0 = nodes.length, c1 = -1;
  d.grid.rows.forEach((r) => r.iv.forEach((x, j) => { if (x != null) { c0 = Math.min(c0, j); c1 = Math.max(c1, j); } }));
  if (c1 < c0) return el("div", { class: "empty" }, t("Sem pontos na grade da superfície.", "No points on the surface grid."));
  const js = Array.from({ length: c1 - c0 + 1 }, (_, k) => c0 + k);
  const cols: Col<any>[] = [
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
    { key: "du", label: "DU", num: true },
    ...js.map((j) => ({ key: `m${j}`, label: `${num(nodes[j] * 100, 0)}%`, num: true, raw: (r: any) => r.iv[j],
      fmt: (_: unknown, r: any) => (r.iv[j] == null ? null : ivp(r.iv[j], 1)),
      cls: () => (Math.abs(nodes[j] - 1) < 1e-9 ? "ivs-atmcol" : "") }) as Col<any>),
  ];
  return table(d.grid.rows, cols, {});
}

// ------------------------------------------------------------------ side charts (3D view)
/** The two small charts at the right of the 3D surface (reference 26): IV vs term at one moneyness node (a column of the
 *  surface grid) and IV vs moneyness at one expiry (that expiry's smile quotes). Hovering the surface moves both. */
function sideCharts(d: Surface, pick: { mny: number; expiry: string | null }) {
  const nodes = d.grid.mny;
  const nearest = (m: number) => nodes.reduce((b, x, j) => (Math.abs(x - m) < Math.abs(nodes[b] - m) ? j : b), 0);
  const mnyIn = el("input", { class: "field sm num", type: "number", step: "1", value: String(Math.round(pick.mny * 100)),
    title: t("Moneyness (K/F %) — o nó da grade mais próximo", "Moneyness (K/F %) — the nearest grid node") }) as HTMLInputElement;
  const expSel = el("select", { class: "field sm", title: t("Vencimento", "Expiry") },
    ...d.expiries.map((e) => el("option", { value: e.expiry }, `${e.du} DU · ${shortDate(e.expiry)}`))) as HTMLSelectElement;
  const termHost = el("div"), mnyHost = el("div");
  const termLeg = el("div", { class: "ivs-mini-leg" }), mnyLeg = el("div", { class: "ivs-mini-leg" });
  const termTrack = { on: true }, mnyTrack = { on: true };
  let termRows: [number, number][] = [], mnyRows: [number, number][] = [];
  const paintTerm = () => {
    const j = nearest(Number(mnyIn.value) / 100 || 1);
    termRows = d.grid.rows.flatMap((r) => (r.iv[j] == null ? [] : [[r.du, r.iv[j]!] as [number, number]]));
    fill(termHost, miniChart(termRows, (x) => `${num(x, 0)} DU`, termTrack));
    fill(termLeg, el("span", {}, "● "), `${num(nodes[j] * 100, 0)}% K/F`);
  };
  const paintMny = () => {
    const e = d.expiries.find((x) => x.expiry === expSel.value);
    mnyRows = (e?.smile ?? []).map((p) => [p.mnyf, p.iv] as [number, number]).sort((a, b) => a[0] - b[0]);
    fill(mnyHost, miniChart(mnyRows, (x) => `${num(x * 100, 0)}%`, mnyTrack));
    fill(mnyLeg, el("span", {}, "● "), e ? `${date(e.expiry)} · ${e.du} DU` : "—");
  };
  mnyIn.addEventListener("change", paintTerm);
  mnyIn.addEventListener("keydown", (e) => (e as KeyboardEvent).key === "Enter" && paintTerm());
  expSel.addEventListener("change", paintMny);
  const tsv = (head: string, rows: [number, number][], fx: (x: number) => string) =>
    [head, ...rows.map(([x, y]) => `${fx(x)}\t${num(y * 100, 2)}`)].join("\n");
  const copy = (text: string) => navigator.clipboard?.writeText(text).then(() => toast(t("Copiado (TSV)", "Copied (TSV)")), () => toast(t("Não foi possível copiar", "Could not copy")));
  const tools = (track: { on: boolean }, repaint: () => void, copyRun: () => void) => el("div", { class: "ivs-ghosts sm" },
    (() => { const b = el("button", { class: `btn ghost sm${track.on ? " on" : ""}`, "aria-pressed": String(track.on),
      title: t("Leitura sob o cursor", "Readout under the cursor") }, t("Rastrear", "Track")) as HTMLButtonElement;
      b.addEventListener("click", () => { track.on = !track.on; b.classList.toggle("on", track.on); b.setAttribute("aria-pressed", String(track.on)); repaint(); });
      return b; })(),
    el("button", { class: "btn ghost sm", title: t("Copia os pontos (TSV)", "Copies the points (TSV)"), onclick: copyRun }, t("Copiar", "Copy")));
  const term = el("section", { class: "card ivs-mini" },
    el("div", { class: "card-h" }, el("span", {}, t("Volatilidade × prazo", "Volatility vs. term")),
      el("label", { class: "ivs-mini-f" }, "Moneyness", mnyIn)),
    tools(termTrack, paintTerm, () => copy(tsv("DU\tIV %", termRows, (x) => String(x)))), termHost, termLeg);
  const mny = el("section", { class: "card ivs-mini" },
    el("div", { class: "card-h" }, el("span", {}, "Moneyness"), el("label", { class: "ivs-mini-f" }, t("Prazo", "Term"), expSel)),
    tools(mnyTrack, paintMny, () => copy(tsv("K/F %\tIV %", mnyRows, (x) => num(x * 100, 1)))), mnyHost, mnyLeg);
  const update = () => {
    mnyIn.value = String(Math.round(pick.mny * 100));
    if (pick.expiry) expSel.value = pick.expiry;
    paintTerm(); paintMny();
  };
  update();
  return { term, mny, update };
}

/** Small line chart: dotted grid, one red line with point markers, hover readout when `track.on`. */
function miniChart(pts: [number, number][], fx: (x: number) => string, track: { on: boolean }): SVGSVGElement {
  const W = 520, H = 190, L = 44, R = 12, T = 10, B = 24;
  const { s, add } = svgRoot(W, H, "ivs-svg ivs-mini-svg");
  if (pts.length < 1) {
    add("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "ivs-ax" }, t("sem pontos", "no points"));
    return s;
  }
  let x0 = Math.min(...pts.map((p) => p[0])), x1 = Math.max(...pts.map((p) => p[0]));
  if (x1 - x0 < 1e-9) { x0 -= 1; x1 += 1; }
  let y0 = Math.min(...pts.map((p) => p[1])), y1 = Math.max(...pts.map((p) => p[1]));
  const pad = (y1 - y0) * 0.12 || 0.02;
  y0 = Math.max(0, y0 - pad); y1 += pad;
  const X = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R), Y = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  for (const y of niceTicks(y0 * 100, y1 * 100, 4)) {
    add("line", { x1: L, x2: W - R, y1: Y(y / 100), y2: Y(y / 100), class: "ivs-dot" });
    add("text", { x: L - 5, y: Y(y / 100) + 3, "text-anchor": "end", class: "ivs-ax" }, num(y, 1));
  }
  const xt = Array.from({ length: 5 }, (_, i) => x0 + ((x1 - x0) * i) / 4);
  xt.forEach((x, k) => {
    add("line", { x1: X(x), x2: X(x), y1: T, y2: H - B, class: "ivs-dot" });
    add("text", { x: X(x), y: H - 8, "text-anchor": k === 0 ? "start" : k === xt.length - 1 ? "end" : "middle", class: "ivs-ax" }, fx(x));
  });
  add("polyline", { points: pts.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(" "), class: "ivs-mini-line" });
  for (const [x, y] of pts) add("circle", { cx: X(x), cy: Y(y), r: 2.6, class: "ivs-mini-pt" });
  if (track.on) {
    const cross = add("line", { x1: 0, x2: 0, y1: T, y2: H - B, class: "ivs-cross", visibility: "hidden" });
    const lab = add("text", { x: L + 6, y: T + 10, class: "ivs-ax ivs-read" }, "");
    s.addEventListener("mousemove", (e: MouseEvent) => {
      const r = s.getBoundingClientRect();
      const sx = ((e.clientX - r.left) / r.width) * W;
      let best = pts[0];
      for (const p of pts) if (Math.abs(X(p[0]) - sx) < Math.abs(X(best[0]) - sx)) best = p;
      cross.setAttribute("x1", String(X(best[0]))); cross.setAttribute("x2", String(X(best[0]))); cross.setAttribute("visibility", "visible");
      lab.textContent = `${fx(best[0])} · IV ${num(best[1] * 100, 2)}%`;
    });
    s.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); lab.textContent = ""; });
  }
  return s;
}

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
      const dot = add("circle", { cx: X(x!), cy: Y(p.iv), r: 2.4, fill: p.origin === "source" ? c : "var(--chart-bg)", stroke: c, "stroke-width": 1.2 });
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
  add("polyline", { points: rows.map((r) => `${X(r.du).toFixed(1)},${Y(r.atm_iv!).toFixed(1)}`).join(" "), fill: "none", stroke: "var(--chart-accent)", "stroke-width": 2 });
  for (const r of rows) {
    const dot = add("circle", { cx: X(r.du), cy: Y(r.atm_iv!), r: 3.2, fill: r.calendar_arb ? "var(--down)" : "var(--chart-accent)",
      stroke: r.atm_extrapolated ? "var(--warn)" : "none", "stroke-width": 1.5 });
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
/** Sequential IV ramp from the theme tokens (reference 26: green → yellow by height), mixed with color-mix (oklab):
 *  low = --up → --series-7 = high. Read at paint time, so a theme or palette switch repaints in the new colours.
 *  volsurface.css draws the same ramp as the colour-scale gradient. */
const RAMP = ["--up", "--series-7"];
function ramp(): (x: number) => string {
  const stops = RAMP.map((v) => cssVar(v)).filter(Boolean);
  if (stops.length < 2) return () => cssVar("--accent");
  return (x: number) => {
    const u = Math.max(0, Math.min(1, x)) * (stops.length - 1);
    const i = Math.min(stops.length - 2, Math.floor(u)), f = u - i;
    return `color-mix(in oklab, ${stops[i]} ${Math.round((1 - f) * 100)}%, ${stops[i + 1]})`;
  };
}

interface Ctl3d { redraw: () => void; zoom: (f: number) => void; flat: () => void; reset: () => void; copy: () => void }

/** The 3D surface (reference 26): mesh coloured by IV over a floor grid, two back walls with IV gridlines (the walls
 *  farther from the viewer, so they follow the rotation), axis titles IV % · TERM · Moneyness, real quotes as dots.
 *  Track: the mesh node under the cursor shows its smile (that expiry) and its term line (that K/F node) on the
 *  surface, both projected on the walls, a readout box (Term / Moneyness / Volatility), and moves the side charts. */
function surface3d(d: Surface, view: { yaw: number; pitch: number; zoom: number }, opts: { rotate: boolean; track: boolean; legend: boolean },
                   onPick: (i: number, j: number) => void): { node: HTMLElement; dispose: () => void; ctl: Ctl3d } {
  const cv = el("canvas", { class: "ivs-canvas" }) as HTMLCanvasElement;
  const tipBox = el("div", { class: "ivs-tip" });
  const bar = el("div", { class: "ivs-bar" });
  const wrap = el("div", { class: "ivs-3d-wrap" }, cv, tipBox, bar);
  const noop: Ctl3d = { redraw: () => {}, zoom: () => {}, flat: () => {}, reset: () => {}, copy: () => {} };
  const rows = d.grid.rows;
  const nodes = d.grid.mny;
  // trim grid columns no expiry has data for
  let c0 = nodes.length, c1 = -1;
  rows.forEach((r) => r.iv.forEach((x, j) => { if (x != null) { c0 = Math.min(c0, j); c1 = Math.max(c1, j); } }));
  if (c1 < c0 || !d.iv_range) {
    fill(wrap, el("div", { class: "ivs-empty" }, t("Sem dados suficientes para a superfície (≥ 2 pontos num vencimento).", "Not enough data for the surface (≥ 2 points in an expiry).")));
    return { node: wrap, dispose: () => {}, ctl: noop };
  }
  const mny = nodes.slice(c0, c1 + 1);
  const grid = rows.map((r) => r.iv.slice(c0, c1 + 1));
  const [ivLo, ivHi] = d.iv_range;
  const tLo = rows[0].t, tHi = rows[rows.length - 1].t;
  const nx = (m: number) => ((m - mny[0]) / (mny[mny.length - 1] - mny[0] || 1)) * 2 - 1;
  const ny = (tt: number) => (tHi > tLo ? ((tt - tLo) / (tHi - tLo)) * 2 - 1 : 0);
  const nz = (iv: number) => ((iv - ivLo) / (ivHi - ivLo || 1)) * 1.3 - 0.65;
  const ZF = -0.65, ZT = 0.65;
  const DEF = { yaw: -0.65, pitch: 0.45, zoom: 1 };
  type Hit = { sx: number; sy: number; label: string; i?: number; j?: number };
  let hover: Hit | null = null;
  let proj: Hit[] = [];

  const paint = () => {
    const r = cv.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    ctx.fillStyle = cssVar("--bg-panel");   // opaque, so Copy image has the panel behind the surface
    ctx.fillRect(0, 0, r.width, r.height);
    const W = r.width, H = r.height;
    const scale = Math.min(W, H) * 0.34 * view.zoom;
    const cx = W / 2, cy = H / 2 + 10;
    const cyaw = Math.cos(view.yaw), syaw = Math.sin(view.yaw), cp = Math.cos(view.pitch), sp = Math.sin(view.pitch);
    const P = (x: number, y: number, z: number) => {
      const x1 = x * cyaw - y * syaw, y1 = x * syaw + y * cyaw;
      return { sx: cx + x1 * scale, sy: cy - (y1 * sp + z * cp) * scale, depth: y1 * cp - z * sp };
    };
    const col = ramp();
    const muted = cssVar("--chart-axis") || cssVar("--text-muted");
    const gridC = cssVar("--border-strong") || muted;
    const panel = cssVar("--bg-panel");
    const ink = cssVar("--text-primary");
    ctx.font = `10px ${cssVar("--stack-num") || cssVar("--mono")}`;
    const line = (a: { sx: number; sy: number }, b: { sx: number; sy: number }) => { ctx.beginPath(); ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke(); };
    const poly = (ps: { sx: number; sy: number }[]) => { ctx.beginPath(); ps.forEach((p, k) => (k ? ctx.lineTo(p.sx, p.sy) : ctx.moveTo(p.sx, p.sy))); ctx.closePath(); };
    const mTicks = niceTicks(mny[0] * 100, mny[mny.length - 1] * 100, 5).map((x) => x / 100);
    const zTicks = niceTicks(ivLo * 100, ivHi * 100, 4).map((x) => x / 100);
    // back walls: the x = ±1 and y = ±1 planes farther from the viewer
    const xw = P(1, 0, 0).depth > P(-1, 0, 0).depth ? 1 : -1;
    const yw = P(0, 1, 0).depth > P(0, -1, 0).depth ? 1 : -1;
    ctx.fillStyle = withAlpha(cssVar("--chart-grid") || gridC, 0.35);
    ctx.strokeStyle = withAlpha(gridC, 0.8);
    ctx.lineWidth = 1;
    poly([P(xw, -1, ZF), P(xw, 1, ZF), P(xw, 1, ZT), P(xw, -1, ZT)]); ctx.fill(); ctx.stroke();
    poly([P(-1, yw, ZF), P(1, yw, ZF), P(1, yw, ZT), P(-1, yw, ZT)]); ctx.fill(); ctx.stroke();
    ctx.strokeStyle = withAlpha(gridC, 0.5);
    for (const z of zTicks) { line(P(xw, -1, nz(z)), P(xw, 1, nz(z))); line(P(-1, yw, nz(z)), P(1, yw, nz(z))); }
    rows.forEach((rw) => line(P(xw, ny(rw.t), ZF), P(xw, ny(rw.t), ZT)));
    for (const m of mTicks) line(P(nx(m), yw, ZF), P(nx(m), yw, ZT));
    // floor
    poly([P(-1, -1, ZF), P(1, -1, ZF), P(1, 1, ZF), P(-1, 1, ZF)]);
    ctx.fillStyle = withAlpha(cssVar("--chart-grid") || gridC, 0.5); ctx.fill();
    ctx.strokeStyle = withAlpha(gridC, 0.55);
    for (const m of mTicks) line(P(nx(m), -1, ZF), P(nx(m), 1, ZF));
    rows.forEach((rw) => line(P(-1, ny(rw.t), ZF), P(1, ny(rw.t), ZF)));
    // axis labels: moneyness on the front edge, expiries on the side, IV on the wall edge; axis titles
    ctx.fillStyle = muted;
    ctx.textAlign = "center";
    for (const m of mTicks) { const q = P(nx(m), -yw * 1.12, ZF); ctx.fillText(`${num(m * 100, 0)}%`, q.sx, q.sy + 4); }
    { const q = P(0, -yw * 1.36, ZF); ctx.fillText("Moneyness (K/F)", q.sx, q.sy + 6); }
    ctx.textAlign = "left";
    rows.forEach((rw) => { const q = P(-xw * 1.08, ny(rw.t), ZF); ctx.fillText(`${rw.du} DU · ${shortDate(rw.expiry).slice(0, 5)}`, q.sx, q.sy + 3); });
    { const q = P(-xw * 1.3, 0, ZF); ctx.fillText(t("PRAZO", "TERM"), q.sx, q.sy + 3); }
    ctx.textAlign = "right";
    for (const z of zTicks) { const q = P(xw, -yw, nz(z)); ctx.fillText(`${num(z * 100, 1)}%`, q.sx - 6, q.sy + 3); }
    { const q = P(xw, -yw, ZT); ctx.fillText("IV %", q.sx - 6, q.sy - 8); }
    // mesh: quads (or triangles with one missing corner), far to near; wire = panel colour lines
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
    ctx.strokeStyle = withAlpha(panel, 0.5);
    for (const pg of polys) {
      poly(pg.pts);
      ctx.fillStyle = withAlpha(col((pg.iv - ivLo) / (ivHi - ivLo || 1)), 0.92);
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
      proj.push({ sx: q.sx, sy: q.sy, i, j, label: `${date(rw.expiry)} · K/F ${num(mny[j] * 100, 1)}% · IV ${ivp(iv, 2)} (${t("malha", "mesh")})` });
    }));
    // Track: the hovered node's smile (row) and term line (column), on the surface and projected on the walls
    if (opts.track && hover) {
      if (hover.i != null && hover.j != null) {
        const hi = hover.i, hj = hover.j;
        const path = (pts: { sx: number; sy: number }[], color: string, w: number, dash: number[]) => {
          if (pts.length < 2) return;
          ctx.strokeStyle = color; ctx.lineWidth = w; ctx.setLineDash(dash);
          ctx.beginPath(); pts.forEach((p, k) => (k ? ctx.lineTo(p.sx, p.sy) : ctx.moveTo(p.sx, p.sy))); ctx.stroke();
          ctx.setLineDash([]);
        };
        const smileC = cssVar("--series-6"), termC = cssVar("--warn");
        const rowPts = (yv: (y: number) => number) => grid[hi].flatMap((iv, j) => (iv == null ? [] : [P(nx(mny[j]), yv(ny(rows[hi].t)), nz(iv))]));
        const colPts = (xv: (x: number) => number) => grid.flatMap((g, i) => (g[hj] == null ? [] : [P(xv(nx(mny[hj])), ny(rows[i].t), nz(g[hj]!))]));
        path(rowPts(() => yw), smileC, 1.6, []);          // smile projected on the y wall
        path(colPts(() => xw), termC, 1.6, []);           // term line projected on the x wall
        path(rowPts((y) => y), smileC, 2, []);
        path(colPts((x) => x), termC, 2, []);
        // value marks on the walls
        const iv = grid[hi][hj]!;
        const box = (q: { sx: number; sy: number }, text: string, color: string, align: CanvasTextAlign) => {
          ctx.textAlign = align;
          const w = ctx.measureText(text).width + 8, x0 = align === "right" ? q.sx - w : q.sx;
          ctx.fillStyle = withAlpha(panel, 0.9); ctx.fillRect(x0, q.sy - 8, w, 15);
          ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.strokeRect(x0 + 0.5, q.sy - 7.5, w - 1, 14);
          ctx.fillStyle = ink; ctx.fillText(text, align === "right" ? q.sx - 4 : q.sx + 4, q.sy + 3);
        };
        box(P(xw, -yw, nz(iv)), `${num(iv * 100, 1)}%`, termC, "right");
        box(P(nx(mny[hj]), -yw * 1.12, ZF), `${num(mny[hj] * 100, 0)}%`, smileC, "left");
      }
      ctx.strokeStyle = ink;
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(hover.sx, hover.sy, 4, 0, Math.PI * 2); ctx.stroke();
    }
    bar.hidden = !opts.legend;
  };
  let frame = 0;
  const redraw = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(); }); };
  const ro = new ResizeObserver(redraw);
  ro.observe(cv);
  const offTheme = onThemeChange(redraw);   // theme / palette switch: the canvas colours come from tokens
  const dispose = () => { cancelAnimationFrame(frame); ro.disconnect(); offTheme(); };

  const readout = (h: Hit | null) => {
    if (!h) { tipBox.replaceChildren(); return; }
    tipBox.style.left = `${Math.round(h.sx + 14)}px`;
    tipBox.style.top = `${Math.round(h.sy - 10)}px`;
    if (h.i != null && h.j != null) {
      const rw = rows[h.i];
      fill(tipBox, el("div", {}, `${t("Prazo", "Term")}: ${rw.du} DU · ${date(rw.expiry)}`),
        el("div", {}, `Moneyness: ${num(mny[h.j] * 100, 1)}%`), el("div", {}, `${t("Volatilidade", "Volatility")}: ${ivp(grid[h.i][h.j], 2)}`));
    } else fill(tipBox, el("div", {}, h.label));
  };
  let drag: { x: number; y: number } | null = null;
  cv.addEventListener("pointerdown", (e) => { if (!opts.rotate) return; drag = { x: e.clientX, y: e.clientY }; cv.setPointerCapture(e.pointerId); });
  cv.addEventListener("pointermove", (e) => {
    if (drag) {
      view.yaw += (e.clientX - drag.x) * 0.01;
      view.pitch = Math.max(0.02, Math.min(1.5, view.pitch + (e.clientY - drag.y) * 0.01));
      drag = { x: e.clientX, y: e.clientY };
      hover = null; readout(null);
      redraw();
      return;
    }
    if (!opts.track) return;
    const r = cv.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    let best: Hit | null = null, bd = 144;
    for (const p of proj) { const dd = (p.sx - mx) ** 2 + (p.sy - my) ** 2; if (dd < bd) { bd = dd; best = p; } }
    if (best !== hover) {
      hover = best; readout(best); redraw();
      if (best?.i != null && best.j != null) onPick(best.i, best.j + c0);
    }
  });
  const end = () => { drag = null; };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("pointerleave", () => { if (!drag && hover) { hover = null; readout(null); redraw(); } });
  cv.addEventListener("wheel", (e) => { e.preventDefault(); view.zoom = Math.max(0.5, Math.min(2.5, view.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1))); redraw(); }, { passive: false });
  cv.addEventListener("dblclick", () => { Object.assign(view, DEF); redraw(); });

  // colour scale: the same ramp as a CSS gradient of the tokens (volsurface.css), so it follows the theme by itself
  fill(bar, el("span", {}, ivp(ivLo, 0)), el("i"), el("span", {}, ivp(ivHi, 0)));
  const ctl: Ctl3d = {
    redraw: () => { if (!opts.track) { hover = null; readout(null); } redraw(); },
    zoom: (f) => { view.zoom = Math.max(0.5, Math.min(2.5, view.zoom * f)); redraw(); },
    flat: () => { view.yaw = 0; view.pitch = 1.5; redraw(); },
    reset: () => { Object.assign(view, DEF); redraw(); },
    copy: () => {
      paint();
      cv.toBlob((b) => {
        if (!b || !navigator.clipboard?.write || typeof ClipboardItem === "undefined") { toast(t("Não foi possível copiar a imagem", "Could not copy the image")); return; }
        navigator.clipboard.write([new ClipboardItem({ "image/png": b })])
          .then(() => toast(t("Imagem copiada", "Image copied")), () => toast(t("Não foi possível copiar a imagem", "Could not copy the image")));
      }, "image/png");
    },
  };
  return { node: wrap, dispose, ctl };
}
