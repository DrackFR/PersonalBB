// CLIO — the post-result earnings note of the KRNS AI family, in a tab of its own (addon.css look). Worker ernnote.py:
// GET /api/ernnote/<ticker>?own=1 (deterministic: the latest reported quarter against the previous one and the year
// before — revenue, EBITDA, EBIT, net income, EPS, cash from operations, net debt, margins, net debt/EBITDA —, public
// consensus where it exists (Finnhub, US), the release, the price move over the first 1 and 5 sessions against the
// index and the stock's own volatility, the filings of that date, numbered facts) and POST /api/ernnote/ai (a short
// note written by the model on a click, every sentence citing the facts; public data only). No call transcripts
// (decision D2). The user's own EST surprises show here only; they never go to the model.
//   CLIO <TICKER>
import "./addon.css";
import "./clio.css";
import { api, post } from "../api";
import { register } from "../command";
import { big, date, dateTime, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

interface Cell { value: number | null; end: string | null; derived: boolean; available_at: string | null }
interface Fig { code: string; pt: string; en: string; kind: string; unit: "money" | "per_share"; cur: Cell; prev: Cell; yoy: Cell; qoq: number | null; yoy_chg: number | null; qoq_abs?: number | null; yoy_abs?: number | null }
interface Margin { code: string; pt: string; en: string; cur: number | null; prev: number | null; yoy: number | null; qoq_pp: number | null; yoy_pp: number | null }
interface Cons { metric: string; pt: string; en: string; actual: number; estimate: number; surprise_abs: number; surprise_pct: number | null; source: string; period: string | null; as_of: string | null }
interface Own { metric: string; period: string; source: string; actual: number | null; estimate: number | null; estimate_as_of: string | null; surprise_pct: number | null; backfilled: boolean | null; reason: string | null }
interface Fact { id: string; kind: string; date: string | null; text: string; url: string | null }
interface Sent { text: string; cites: string[]; unsupported: boolean }
interface Note {
  disabled?: string; headline?: Sent | null; reported?: Sent[]; versus_consensus?: Sent[]; changes?: Sent[]; market?: Sent[]; questions?: Sent[];
  facts?: Fact[]; model?: string; cost?: number | null; at?: string; cached?: boolean; digest?: string;
}
interface Rx { sessions: number; vol_d: number | null; n_vol: number; r1: number | null; b1: number | null; x1: number | null; z1: number | null;
  r5: number | null; b5: number | null; x5: number | null; z5: number | null; day0: string; base: string | null; d1: string | null; d5: string | null; bench: string; source: string; vol_window: number }
interface Payload {
  ticker: string; name: string | null; market: "BR" | "US"; currency: string; source: string; fetched_at: string | null; today: string;
  period: { fy: number; q: number; label: string; end: string; filed: string | null; prev_end: string | null; yoy_end: string | null } | null;
  figures: Fig[]; margins: Margin[]; leverage: { ebitda_ttm: number | null; net_debt: number | null; nd_ebitda: number | null } | null;
  release: { date: string; time: string | null; timing: string | null; kind: string | null; title: string | null; early_press: boolean; url: string | null; source: string } | null;
  consensus: Cons[]; reaction: Rx | null; filings: { date: string; category: string; title: string; url: string | null }[];
  facts: Fact[]; errors: string[]; notes: string[]; computed_at: string; cached_at?: string; stale?: boolean;
  ai_note: Note | null; ai_key: boolean; own_estimates?: Own[];
}

const safeUrl = (u: string | null | undefined) => (u && /^https?:\/\//i.test(u) ? u : null);
const sp = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v * 100, d)}%`);
const spp = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v, 1)} pp`);
const dir = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const TIMING: Record<string, [string, string]> = {
  amc: ["após o fechamento", "after the close"], bmo: ["antes da abertura", "before the open"], dmh: ["durante o pregão", "during the session"],
};
const SECTIONS: [keyof Note, [string, string]][] = [
  ["reported", ["O que foi reportado", "What was reported"]], ["versus_consensus", ["Contra o consenso", "Against consensus"]],
  ["changes", ["O que mudou", "What changed"]], ["market", ["Como o mercado recebeu", "How the market took it"]],
  ["questions", ["Três perguntas", "Three questions"]],
];

register({
  name: "CLIO",
  title: ["Clio · nota pós-resultado", "Clio · post-result note"],
  ownTab: true,
  usage: "CLIO <TICKER>",
  examples: ["CLIO PETR4", "CLIO WEGE3", "CLIO AAPL.US"],
  help: [
    "Clio (KRNS AI) — nota pós-resultado, só com o que o terminal já tem (sem transcrição de teleconferência). Para o último trimestre reportado de uma ação da B3 (ITR/DFP da CVM) ou dos EUA (10-Q/10-K, XBRL da SEC): receita, EBITDA, EBIT, lucro líquido, LPA, caixa das operações e dívida líquida contra o trimestre anterior e o mesmo trimestre do ano anterior; margens em pontos percentuais; dívida líquida/EBITDA de 4 trimestres; o consenso público quando existe (Finnhub, só EUA; para a B3 não há consenso gratuito) e a surpresa; a reação do preço no 1º e nos 5 primeiros pregões após a divulgação, contra o índice e em desvios da volatilidade diária do próprio ativo (60 pregões); os documentos entregues na data. Cada número traz a data e a fonte; o que falta aparece como —, nunca como zero. ✦ Escrever nota envia só esses fatos numerados (dados públicos) ao modelo, que escreve uma nota curta — o que veio, o que superou ou frustrou e por quanto, o que mudou, como o mercado recebeu e três perguntas — com cada frase citando os fatos. Suas estimativas do EST aparecem só na tela, nunca vão ao modelo. Usa a sua chave Anthropic dentro do teto diário. Não é recomendação.",
    "Clio (KRNS AI) — post-result note, built only from what the terminal already has (no call transcript). For the latest reported quarter of a B3 stock (CVM ITR/DFP) or a US stock (10-Q/10-K, SEC XBRL): revenue, EBITDA, EBIT, net income, EPS, cash from operations and net debt against the previous quarter and the same quarter a year before; margins in percentage points; net debt/EBITDA over 4 quarters; public consensus where it exists (Finnhub, US only; B3 has no free consensus) and the surprise; the price reaction over the first 1 and 5 sessions after the release, against the index and in deviations of the stock's own daily volatility (60 sessions); the filings of that date. Every number carries its date and source; a missing one shows as —, never as zero. ✦ Write note sends only these numbered facts (public data) to the model, which writes a short note — what came in, what beat or missed and by how much, what changed, how the market took it and three questions — with every sentence citing the facts. Your EST estimates show on screen only, never sent to the model. Uses your Anthropic key within the daily ceiling. Not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Nota pós-resultado", "Post-result note"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const start = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
    const field = el("input", { class: "field clio-tk", value: start, placeholder: "PETR4 · AAPL.US", "aria-label": "Ticker", spellcheck: "false" }) as HTMLInputElement;
    const run = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Montar", "▶ Build")) as HTMLButtonElement;
    field.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
    const out = el("div", { class: "clio-out" });
    const st = { d: null as Payload | null, note: null as Note | null, busy: false, err: "" };
    let seq = 0;
    const lang = () => (settings.lang === "en" ? "en" : "pt");
    const open = (fn: string, security?: string) => v.newTab?.({ fn, tails: [], security });

    const load = async (refresh = false) => {
      const tk = field.value.trim().toUpperCase();
      if (!tk) {
        fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: PETR4, AAPL.US).", "Type a B3 or US ticker (e.g. PETR4, AAPL.US).")));
        return;
      }
      const my = ++seq;
      run.disabled = true;
      st.note = null; st.err = ""; st.busy = false;
      fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Montando a folha…", "Building the sheet…"))),
        el("div", { class: "adn-note" }, t("Demonstrações, divulgação, preços e documentos (a 1ª vez pode levar um minuto).",
                                           "Statements, release, prices and filings (the first time can take a minute).")), skeleton()));
      try {
        const q = `own=1&lang=${lang()}${refresh ? "&refresh=1" : ""}`;
        const d = await api<Payload>(`/api/ernnote/${encodeURIComponent(tk)}?${q}`, { signal: sig, timeoutMs: 300_000 });
        if (my !== seq) return;
        st.d = d;
        st.note = d.ai_note;
        paint();
        v.status({ source: d.source, published: d.period?.filed ?? null, ingested: d.cached_at ?? d.computed_at, badge: d.stale ? "stale" : "fresh",
                   badgeText: d.stale ? t("cache", "cached") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, "Clio")),
          el("div", { class: "err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seq) run.disabled = false;
      }
    };

    const money = (x: number | null | undefined, unit: Fig["unit"], cur: string) =>
      x == null ? "—" : unit === "per_share" ? num(x, 2) : `${cur}${big(x, 2)}`;
    const kpi = (label: string, val: Node | string, sub: string, cls = "") =>
      el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);
    const name = (x: { pt: string; en: string }) => t(x.pt, x.en);

    const paint = () => {
      const d = st.d!;
      const p = d.period;
      const cur = d.currency === "USD" ? "US$ " : d.currency === "BRL" ? "R$ " : "";
      if (!p) {
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, d.ticker)),
          el("div", { class: "empty" }, t("Nenhum trimestre com receita ou lucro nas demonstrações.", "No quarter with revenue or net income in the filings.")),
          ...d.errors.map((e) => el("div", { class: "adn-note warn" }, e))));
        return;
      }
      const f = (code: string) => d.figures.find((x) => x.code === code);
      const rev = f("SALES"), ni = f("NI");
      const rx = d.reaction;
      const eps = d.consensus.find((c) => c.metric === "EPS") ?? d.consensus[0];
      const kpis = el("div", { class: "adn-kpis clio-kpis" },
        kpi(t("Trimestre", "Quarter"), p.label, `${t("até", "to")} ${date(p.end)} · ${t("entregue", "filed")} ${date(p.filed)}`),
        kpi(t("Receita", "Revenue"), money(rev?.cur.value, "money", cur), `${t("a/a", "y/y")} ${sp(rev?.yoy_chg)} · ${t("t/t", "q/q")} ${sp(rev?.qoq)}`, dir(rev?.yoy_chg)),
        kpi(t("Lucro líquido", "Net income"), money(ni?.cur.value, "money", cur), `${t("a/a", "y/y")} ${sp(ni?.yoy_chg)} · ${t("t/t", "q/q")} ${sp(ni?.qoq)}`, dir(ni?.yoy_chg)),
        kpi(t("Surpresa", "Surprise"), eps ? sp(eps.surprise_pct) : "—", eps ? `${name(eps)} · ${t("consenso", "consensus")} ${num(eps.estimate, 2)}` : t("sem consenso", "no consensus"), dir(eps?.surprise_pct)),
        kpi(t("1º pregão", "1st session"), sp(rx?.r1), rx ? `${t("excesso", "excess")} ${sp(rx.x1)}${rx.z1 != null ? ` · ${num(rx.z1, 1)}σ` : ""}` : t("sem reação", "no reaction"), dir(rx?.r1)),
        kpi(t("5 pregões", "5 sessions"), sp(rx?.r5), rx ? `${t("excesso", "excess")} ${sp(rx.x5)}${rx.z5 != null ? ` · ${num(rx.z5, 1)}σ` : ""}` : "—", dir(rx?.r5)));

      // figures table
      const cellTd = (c: Cell, unit: Fig["unit"]) => el("td", { class: "n", title: c.value == null ? "" : `${t("período até", "period to")} ${date(c.end)} · ${t("entregue", "filed")} ${date(c.available_at)}${c.derived ? t(" · derivado do acumulado do ano", " · derived from year to date") : ""}` },
        money(c.value, unit, ""), c.derived ? el("sup", { class: "m" }, "d") : null);
      const figTable = el("div", { class: "adn-scroll" }, el("table", { class: "grid fit clio-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, `${t("Linha", "Line")} (${d.currency})`), el("th", { class: "n" }, p.label), el("th", { class: "n" }, t("Tri. anterior", "Prev. qtr")),
          el("th", { class: "n" }, t("t/t", "q/q")), el("th", { class: "n" }, t("Ano anterior", "Year ago")), el("th", { class: "n" }, t("a/a", "y/y")))),
        el("tbody", {},
          ...d.figures.map((x) => el("tr", {}, el("td", {}, name(x)), cellTd(x.cur, x.unit), cellTd(x.prev, x.unit),
            el("td", { class: `n ${x.kind === "stock" ? "" : dir(x.qoq)}` }, x.kind === "stock" ? money(x.qoq_abs ?? null, x.unit, "") : sp(x.qoq)),
            cellTd(x.yoy, x.unit),
            el("td", { class: `n ${x.kind === "stock" ? "" : dir(x.yoy_chg)}` }, x.kind === "stock" ? money(x.yoy_abs ?? null, x.unit, "") : sp(x.yoy_chg)))),
          ...d.margins.map((m) => el("tr", { class: "clio-mg" }, el("td", {}, name(m)), el("td", { class: "n" }, m.cur == null ? "—" : `${num(m.cur * 100, 1)}%`),
            el("td", { class: "n" }, m.prev == null ? "—" : `${num(m.prev * 100, 1)}%`), el("td", { class: `n ${dir(m.qoq_pp)}` }, spp(m.qoq_pp)),
            el("td", { class: "n" }, m.yoy == null ? "—" : `${num(m.yoy * 100, 1)}%`), el("td", { class: `n ${dir(m.yoy_pp)}` }, spp(m.yoy_pp)))))));
      const lv = d.leverage;
      const figCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Números do trimestre", "Quarter figures")), el("span", {}, d.source), el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn sm ghost", onclick: () => open("EM", d.ticker) }, "EM ›"),
          el("button", { type: "button", class: "btn sm ghost", onclick: () => open("FIN", d.ticker) }, "FIN ›")),
        figTable,
        el("div", { class: "adn-note" }, `${t("Dívida líquida / EBITDA (4 tri.)", "Net debt / EBITDA (4 qtrs)")}: `, el("b", {}, lv?.nd_ebitda == null ? "—" : `${num(lv.nd_ebitda, 2)}x`),
          ` · ${t("anterior", "previous")} ${date(p.prev_end)} · ${t("ano anterior", "year ago")} ${date(p.yoy_end)} · `,
          el("sup", { class: "m" }, "d"), t(" = derivado do acumulado do ano (sem o trimestre arquivado)", " = derived from year-to-date figures (quarter not filed as such)")));

      // consensus + own estimates
      const consCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Contra o consenso", "Against consensus"))),
        d.consensus.length ? el("table", { class: "grid fit" },
          el("thead", {}, el("tr", {}, ...[t("Linha", "Line"), t("Real", "Actual"), t("Consenso", "Consensus"), t("Surpresa", "Surprise"), t("Fonte", "Source")].map((x, i) => el("th", { class: i && i < 4 ? "n" : "" }, x)))),
          el("tbody", {}, ...d.consensus.map((c) => el("tr", {}, el("td", {}, name(c)), el("td", { class: "n" }, c.metric === "EPS" ? num(c.actual, 2) : big(c.actual, 2)),
            el("td", { class: "n" }, c.metric === "EPS" ? num(c.estimate, 2) : big(c.estimate, 2)), el("td", { class: `n ${dir(c.surprise_pct)}` }, sp(c.surprise_pct)),
            el("td", { class: "m" }, `${c.source}${c.as_of ? ` · ${date(c.as_of)}` : ""}`)))))
          : el("div", { class: "adn-note" }, d.market === "BR" ? t("A B3 não tem consenso público gratuito: a surpresa fica sem dado.", "B3 has no free public consensus: the surprise is not available.")
                                                              : t("Sem consenso do Finnhub para este trimestre (sem chave ou sem dado).", "No Finnhub consensus for this quarter (no key or no data).")),
        d.own_estimates?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Suas estimativas (EST) — só na tela, nunca enviadas à IA", "Your estimates (EST) — on screen only, never sent to the AI")),
          el("table", { class: "grid fit" }, el("tbody", {}, ...d.own_estimates.map((o) => el("tr", {}, el("td", {}, `${o.metric} ${o.period}`), el("td", { class: "m" }, o.source),
            el("td", { class: "n" }, o.estimate == null ? "—" : big(o.estimate, 2)), el("td", { class: `n ${dir(o.surprise_pct)}` }, o.surprise_pct == null ? (o.reason ?? "—") : sp(o.surprise_pct)),
            el("td", { class: "m" }, o.estimate_as_of ? `${date(o.estimate_as_of)}${o.backfilled ? " *" : ""}` : "")))))) : null);

      // release + reaction + filings
      const rel = d.release;
      const relUrl = safeUrl(rel?.url);
      const rxRow = (lbl: string, r: number | null, b: number | null, x: number | null, z: number | null, day: string | null) =>
        el("tr", {}, el("td", {}, lbl, day ? el("small", { class: "m" }, ` → ${date(day)}`) : null),
          el("td", { class: `n ${dir(r)}` }, sp(r)), el("td", { class: "n" }, sp(b)),
          el("td", { class: `n ${dir(x)}` }, sp(x)), el("td", { class: "n" }, z == null ? "—" : `${num(z, 1)}σ`));
      const mktCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Divulgação e reação", "Release and reaction")), el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn sm ghost", onclick: () => open("ERN", d.ticker) }, "ERN ›")),
        rel ? el("div", { class: "clio-rel" }, el("b", {}, date(rel.date)), rel.time ? ` ${rel.time}` : "",
          rel.timing ? el("span", { class: "m" }, ` · ${t(...(TIMING[rel.timing] ?? [rel.timing, rel.timing]))}`) : null,
          el("span", { class: "m" }, ` · ${rel.source}`), " ",
          relUrl ? el("a", { href: relUrl, target: "_blank", rel: "noopener" }, rel.title || t("documento", "document")) : rel.title ?? "")
          : el("div", { class: "adn-note warn" }, t("Divulgação do trimestre não encontrada no ERN.", "The quarter's release was not found in ERN.")),
        rx ? el("table", { class: "grid fit clio-rx" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Desde", "From") + ` ${date(rx.base)}`), el("th", { class: "n" }, t("Ação", "Stock")), el("th", { class: "n" }, rx.bench),
            el("th", { class: "n" }, t("Excesso", "Excess")), el("th", { class: "n", title: t("ln(1+r) / (σ·√n)", "ln(1+r) / (σ·√n)") }, "z"))),
          el("tbody", {}, rxRow(t("1º pregão", "1st session"), rx.r1, rx.b1, rx.x1, rx.z1, rx.d1),
            rxRow(t("5 pregões", "5 sessions"), rx.r5, rx.b5, rx.x5, rx.z5, rx.d5))) : null,
        rx ? el("div", { class: "adn-note" }, `σ ${t("diária", "daily")} ${rx.vol_d == null ? "—" : `${num(rx.vol_d * 100, 2)}%`} (${rx.n_vol} ${t("retornos antes do dia 0", "returns before day 0")}) · ${rx.source}`) : null,
        el("div", { class: "adn-sub" }, t(`Documentos da data (${d.filings.length})`, `Filings of the date (${d.filings.length})`)),
        d.filings.length ? el("ul", { class: "clio-docs" }, ...d.filings.map((x) => {
          const u = safeUrl(x.url);
          return el("li", {}, el("small", { class: "m" }, `${date(x.date)} · ${x.category} `), u ? el("a", { href: u, target: "_blank", rel: "noopener" }, x.title) : x.title);
        })) : el("div", { class: "adn-note" }, t("nenhum", "none")));

      const method = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Método e limites", "Method and limits"))),
        el("ul", { class: "adn-caveats" },
          el("li", {}, t("Trimestres do EM: o valor de 3 meses arquivado, senão acumulado do ano − acumulado anterior (4º tri. = ano − 9 meses). EBITDA = EBIT + |D&A|.", "EM's quarters: the filed 3-month value, else year to date − previous year to date (Q4 = year − 9 months). EBITDA = EBIT + |D&A|.")),
          el("li", {}, t("Variação = (x − base)/|base|; margens em pontos percentuais; dívida líquida em variação absoluta.", "Change = (x − base)/|base|; margins in percentage points; net debt as an absolute change.")),
          el("li", {}, t("Reação: do fechamento anterior ao dia 0 até o 1º e o 5º pregão; z = ln(1+r)/(σ·√n), σ dos 60 pregões antes do dia 0. B3: arquivos da CVM sem hora → dia 0 = pregão seguinte.", "Reaction: from the close before day 0 to the 1st and 5th session; z = ln(1+r)/(σ·√n), σ over the 60 sessions before day 0. B3: CVM files carry no time → day 0 = next session.")),
          el("li", {}, t("Consenso só onde é público (Finnhub, EUA; o LPA do Finnhub pode ser ajustado). Sem transcrição da teleconferência.", "Consensus only where public (Finnhub, US; Finnhub's EPS may be adjusted). No call transcript.")),
          ...d.notes.map((n) => el("li", {}, n)), ...d.errors.map((e) => el("li", { class: "warn" }, e))));

      fill(out, kpis, el("div", { class: "clio-main" },
        el("div", { class: "adn-col" }, figCard, consCard, method),
        el("div", { class: "adn-col" }, mktCard, noteCard())));
    };

    const factById = (id: string) => (st.note?.facts ?? st.d?.facts ?? []).find((x) => x.id === id);
    const cite = (id: string) => {
      const f = factById(id);
      const u = safeUrl(f?.url);
      const label = f ? `${f.date ? `${date(f.date)} · ` : ""}${f.text}` : id;
      return u ? el("a", { class: "clio-cite", href: u, target: "_blank", rel: "noopener", title: label }, id) : el("span", { class: "clio-cite", title: label, tabindex: "0" }, id);
    };
    const sentence = (s: Sent) => el("li", {}, el("span", {}, s.text), " ",
      ...(s.unsupported ? [el("span", { class: "badge stale", title: t("o modelo não citou fato válido", "the model cited no valid fact") }, t("sem fonte", "unsupported"))] : s.cites.map(cite)));

    const noteCard = () => {
      const d = st.d!;
      const n = st.note;
      const why = !d.ai_key ? t("Defina a chave Anthropic em SOURCES para escrever a nota.", "Set the Anthropic key in SOURCES to write the note.") : "";
      const btn = el("button", { type: "button", class: "btn ai", disabled: st.busy || !!why, onclick: () => write(!!n) },
        st.busy ? t("Escrevendo…", "Writing…") : n ? t("✦ Reescrever", "✦ Rewrite") : t("✦ Escrever nota", "✦ Write note")) as HTMLButtonElement;
      const facts = n?.facts ?? d.facts;
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Nota por IA", "AI note")), el("span", { class: "adn-fill" }), btn),
        why ? el("div", { class: "adn-note" }, why) : null,
        st.err ? el("div", { class: "adn-err" }, st.err) : null,
        st.busy ? skeleton() : null,
        !n ? (st.busy || why ? null : el("div", { class: "adn-note" }, t(`Envia só os ${d.facts.length} fatos numerados abaixo (dados públicos) ao modelo — sua chave, dentro do teto diário. Nada é enviado antes do clique.`,
                                                                          `Sends only the ${d.facts.length} numbered facts below (public data) to the model — your key, within the daily ceiling. Nothing is sent before the click.`)))
          : el("div", { class: "clio-note" },
            n.headline ? el("p", { class: "clio-head" }, n.headline.text, " ", ...(n.headline.unsupported ? [] : n.headline.cites.map(cite))) : null,
            ...SECTIONS.map(([k, lbl]) => {
              const xs = (n[k] as Sent[] | undefined) ?? [];
              return xs.length ? el("div", {}, el("div", { class: "adn-sub" }, t(...lbl)), el(k === "questions" ? "ol" : "ul", { class: "clio-pts" }, ...xs.map(sentence))) : null;
            }),
            el("small", { class: "m" }, `${dateTime(n.at)} · ${n.model ?? ""}${n.cost != null ? ` · US$ ${num(n.cost, 3)}` : ""}${n.cached ? t(" · do cache", " · cached") : ""}`),
            el("div", { class: "adn-note" }, t("Gerado por IA a partir dos fatos numerados; confira as fontes. Não é recomendação.", "AI-generated from the numbered facts; check the sources. Not a recommendation."))),
        el("details", { class: "clio-facts" }, el("summary", {}, t(`Fatos numerados (${facts.length})`, `Numbered facts (${facts.length})`)),
          el("ul", {}, ...facts.map((x) => {
            const u = safeUrl(x.url);
            return el("li", {}, el("span", { class: "clio-cite" }, x.id), " ", el("small", { class: "m" }, `${x.kind}${x.date ? ` · ${date(x.date)}` : ""} `),
              u ? el("a", { href: u, target: "_blank", rel: "noopener" }, x.text) : x.text);
          }))));
    };

    const write = async (force: boolean) => {
      const d = st.d;
      if (!d || st.busy) return;
      const my = seq;
      st.busy = true; st.err = "";
      paint();
      try {
        const r = await post<Note>("/api/ernnote/ai", { ticker: d.ticker, lang: lang(), force }, {}, { signal: sig, timeoutMs: 180_000 });
        if (my !== seq) return;
        if (r.disabled) st.err = r.disabled;
        else st.note = r;
      } catch (e) {
        if ((e as any)?.name === "AbortError" || my !== seq) return;
        st.err = e instanceof Error ? e.message : String(e);
      } finally {
        if (my === seq) st.busy = false;
      }
      if (!sig.aborted && my === seq) paint();
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Clio", ["nota pós-resultado a partir dos números, da reação e dos documentos", "post-result note from the numbers, the reaction and the filings"], familyNav("CLIO", v)),
      el("div", { class: "clio-body" },
        el("div", { class: "clio-bar" }, el("span", { class: "adn-lbl clio-inline" }, "Ticker"), field, run,
          el("button", { type: "button", class: "btn sm ghost", onclick: () => load(true) }, t("Atualizar", "Refresh"))),
        out)));
    if (start) load();
    else fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: PETR4, AAPL.US).", "Type a B3 or US ticker (e.g. PETR4, AAPL.US).")));
  },
});
