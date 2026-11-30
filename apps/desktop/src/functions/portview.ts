// Portfolio overview blocks (worker portview.py, GET /api/portview?part=…): PORT's "Visão geral" strip (look-through,
// next events, news of the holdings, currency, fixed income / FIIs, derivatives expiring), HOME's "Carteira hoje" card
// and the look-through KPI / groupings EXPO adds. Every block asks for its own part, after the screen's first paint, so
// a slow or failing source only marks its own block; the worker caches each part per positions signature (brapi
// quota). No function is registered here: PORT, EXPO and HOME call these helpers. Kit classes + tokens
// (portfolio2.css bars, home.css rows); the strip's own layout is in portview.css.
import "./portview.css";
import { api, qs } from "../api";
import { big, num, pct, sectorName, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el } from "../ui";

export type Part = "look" | "events" | "news" | "mix" | "income" | "derivs";
type Kid = Node | string | null | undefined | false;
const kids = (xs: Kid[]) => xs.filter((x) => x !== null && x !== undefined && x !== false) as (Node | string)[];

const TIMEOUT: Record<Part, number> = { look: 180_000, events: 120_000, news: 60_000, mix: 60_000, income: 120_000, derivs: 30_000 };
const MEMO_MS = 60_000;
const memo = new Map<string, { at: number; p: Promise<any> }>();

/** One part of /api/portview, shared for a minute between the screens that ask for it (EXPO draws twice, HOME and PORT
 *  may be open together). Not tied to one view's signal: the worker caches the answer anyway. `fresh` skips both caches. */
export function portPart(part: Part, params: Record<string, string | undefined> = {}, fresh = false): Promise<any> {
  const key = `${part}?${qs(params)}`;
  const hit = memo.get(key);
  if (!fresh && hit && Date.now() - hit.at < MEMO_MS) return hit.p;
  const p = api(`/api/portview?${qs({ part, ...params, refresh: fresh ? "1" : undefined })}`, { timeoutMs: TIMEOUT[part] });
  memo.set(key, { at: Date.now(), p });
  p.catch(() => { if (memo.get(key)?.p === p) memo.delete(key); });
  return p;
}

const errText = (e: unknown) => String((e as Error)?.message ?? e);
const brl = (x: number | null | undefined) => (x == null ? "—" : `R$ ${Math.abs(x) < 10_000 ? num(x, 2) : big(x)}`);
const dm = (iso: string | null | undefined) => (iso && /^\d{4}-\d{2}-\d{2}/.test(iso) ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : "—");
const inDays = (n: number | null | undefined) => (n == null ? "" : n === 0 ? t("hoje", "today") : n === 1 ? t("amanhã", "tomorrow") : t(`em ${n} d`, `in ${n} d`));
const hhi = (x: number | null | undefined) => (x == null ? "—" : String(Math.round(x * 10000)));

/** "brapi" / "fonte original" chip of a part answer (`source_used`), with brapi's reason on hover after a fallback. */
export function srcChip(d: any, original = t("fonte original", "original source")): HTMLElement | null {
  if (!d?.source_used) return null;
  const fb = d.source_used === "fallback";
  return el("span", { class: `covchip pv-src${fb ? " fb" : ""}`, title: fb ? d.brapi_error ?? "" : t("brapi v2", "brapi v2") }, fb ? original : "brapi");
}

const EV: Record<string, [string, string]> = { earnings: ["Resultado", "Results"], ex: ["Data-com", "Cum date"], pay: ["Pagamento", "Payment"] };
const KIND: Record<string, string> = { ITR: "ITR", DFP: "DFP", CALL: t("teleconf.", "call"), EARN: t("resultado", "earnings") };

/** One event line of the events part: "12/12 · Data-com · HGLG11 · R$ 1,10". */
function eventText(x: any): [string, string, string] {
  const what = x.type === "earnings" ? `${KIND[x.kind] ?? x.kind}${x.period ? ` ${x.period}` : ""}${x.status === "estimado" ? t(" (estimado)", " (estimated)") : ""}`
    : `${x.label ?? ""} ${x.rate != null ? `R$ ${num(x.rate, 4)}` : ""}${x.type === "pay" && x.receivable ? ` · ${t("a receber", "receivable")} ${brl(x.receivable)}` : ""}`.trim();
  return [t(...(EV[x.type] ?? [x.type, x.type])), x.ticker, what];
}

// ------------------------------------------------------------------ PORT: the "Visão geral" strip

const OPEN_KEY = "pbb.port.overview";

/** PORT's overview strip: a header that opens / closes it (remembered) and six independent cards, loaded only while
 *  open. Cards with nothing to show (no fixed income, no derivatives) hide themselves. */
export function portOverview(v: View): HTMLElement {
  const grid = el("div", { class: "pv-grid" });
  const toggle = el("button", { type: "button", class: "ibtn sm pv-tg", "aria-expanded": "false", title: t("Abrir / fechar a visão geral", "Open / close the overview") }, "▸");
  const reload = el("button", { type: "button", class: "btn ghost sm", title: t("Busca de novo nas fontes (ignora o cache de 15 min a 3 h)", "Fetches again from the sources (skips the 15 min – 3 h cache)") }, t("Atualizar", "Refresh"));
  const strip = el("section", { class: "pv-strip", "aria-label": t("Visão geral da carteira", "Portfolio overview") },
    el("div", { class: "sect pv-head" }, el("span", { class: "pv-ht" }, toggle, t("Visão geral", "Overview")),
      el("span", { class: "pv-hs" }, t("look-through, eventos, notícias, moedas, renda fixa e derivativos das posições", "look-through, events, news, currencies, fixed income and derivatives of the holdings")),
      el("span", { class: "tb-spacer" }), reload),
    grid);
  let loaded = false;
  const fill = (fresh: boolean) => {
    loaded = true;
    grid.replaceChildren(
      block(v, "look", t("Look-through: maiores emissores", "Look-through: largest issuers"), [["LOOK", "LOOK"], ["EXPO", "EXPO"]], drawLook, {}, fresh),
      block(v, "events", t("Próximos 30 dias", "Next 30 days"), [["ERN", "ERN PORT"], ["DVDCAL", "DVDCAL PORT"]], drawEvents, {}, fresh),
      block(v, "news", t("Notícias das posições (72 h)", "Holdings' news (72 h)"), [["NEWS", "NEWS PORT"]], drawNews, {}, fresh),
      block(v, "mix", t("Moeda e classe (exposição econômica)", "Currency and class (economic exposure)"), [["EXPO", "EXPO"], ["BRMFX", "BRMFX FX PORT"]], drawMix, {}, fresh),
      block(v, "income", t("Renda fixa e FIIs", "Fixed income and REITs"), [["FIIS", "FIIS CARTEIRA"], ["DEB", "DEB CARTEIRA"], ["TD", "TD CARTEIRA"]], drawIncome, {}, fresh),
      block(v, "derivs", t("Derivativos: vencimentos", "Derivatives: expiries"), [["FUTOPT", "FUTOPT"]], drawDerivs, {}, fresh));
  };
  const set = (open: boolean) => {
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "▾" : "▸";
    strip.classList.toggle("open", open);
    grid.hidden = !open;
    reload.hidden = !open;
    if (open && !loaded) fill(false);
  };
  toggle.addEventListener("click", () => { const o = toggle.getAttribute("aria-expanded") !== "true"; save(OPEN_KEY, o); set(o); });
  reload.addEventListener("click", () => fill(true));
  // after the positions table is on screen: the overview never delays PORT's first paint
  // (a timer, not requestAnimationFrame: a hidden window runs no frames and the strip would stay closed)
  setTimeout(() => { if (!v.signal.aborted) set(load<boolean>(OPEN_KEY, true)); }, 0);
  return strip;
}

type Draw = (v: View, d: any) => Kid[] | null;

/** A card of the strip: heading + links, a skeleton, then its part's content, "—" with the reason, or hidden (null). */
function block(v: View, part: Part, title: string, links: [string, string][], draw: Draw, params: Record<string, string> = {}, fresh = false): HTMLElement {
  // not the kit's .skeleton: loading()'s "still loading" timer of PORT would land in the first one it finds
  const body = el("div", { class: "pv-body", "aria-busy": "true" }, el("div", { class: "pf-empty" }, t("Carregando…", "Loading…")));
  const note = el("span", { class: "pv-note" });
  const card = el("section", { class: "card pf-card pv-card" },
    el("div", { class: "card-h" }, el("span", {}, title),
      el("span", { class: "pv-links" }, note, ...links.map(([label, cmd]) =>
        el("button", { type: "button", class: "btn ghost sm", title: t(`Abrir ${cmd}`, `Open ${cmd}`), onclick: () => v.run(cmd) }, label)))),
    body);
  portPart(part, params, fresh).then((d) => {
    if (v.signal.aborted) return;
    body.removeAttribute("aria-busy");
    if (d.empty) { card.hidden = true; return; }
    const out = draw(v, d);
    if (out === null) { card.hidden = true; return; }
    if (d.stale) note.replaceChildren(el("span", { class: "badge stale", title: t("Fonte falhou: última cópia guardada", "Source failed: last stored copy") }, t("antigo", "stale")));
    body.replaceChildren(...kids(out));
  }).catch((e) => {
    if (v.signal.aborted) return;
    body.removeAttribute("aria-busy");
    body.replaceChildren(el("div", { class: "pf-empty", title: errText(e) }, t("Indisponível: ", "Unavailable: "), errText(e).slice(0, 160)));
  });
  return card;
}

/** Weight bars (portfolio2.css .px-bars). */
function bars(items: { label: string; weight: number | null | undefined; title?: string; onclick?: () => void }[], color = (i: number) => `var(--series-${(i % 8) + 1})`) {
  const mx = Math.max(0.0001, ...items.map((x) => x.weight ?? 0));
  return el("div", { class: "px-bars" }, ...items.map((x, i) =>
    el("div", { class: `px-bar${x.onclick ? " pv-click" : ""}`, title: x.title, onclick: x.onclick },
      el("span", { class: "px-bl" }, el("i", { style: { background: color(i) } }), x.label),
      el("span", { class: "px-bt" }, el("i", { style: { width: `${((x.weight ?? 0) / mx) * 100}%`, background: color(i) } })),
      el("span", { class: "px-bv" }, pct(x.weight, 1)))));
}

const issuerLabel = (c: any) => (c.b3_symbols?.length ? `${c.name} (${c.b3_symbols.join("/")})` : c.name ?? c.symbol ?? "—");
const issuerTitle = (c: any) => [issuerLabel(c), c.direct_weight ? t(`direto ${pct(c.direct_weight, 2)}`, `direct ${pct(c.direct_weight, 2)}`) : null,
  c.indirect_weight ? t(`via fundos ${pct(c.indirect_weight, 2)} (${(c.via_inputs ?? []).join(", ")})`, `via funds ${pct(c.indirect_weight, 2)} (${(c.via_inputs ?? []).join(", ")})`) : null,
  c.sector ? sectorName(c.sector) : null].filter(Boolean).join("\n");

function drawLook(v: View, d: any): Kid[] {
  const c = d.concentration ?? {}, dc = d.direct_concentration ?? {};
  const comps: any[] = (d.companies ?? []).slice(0, 5);
  return [
    el("div", { class: "pv-facts" },
      el("span", { title: t("Herfindahl por emissor final (Σ peso² × 10 000), fundos abertos; ao lado, o das posições como estão", "Herfindahl by final issuer (Σ weight² × 10,000), funds opened; next to it, the holdings' own") },
        t("HHI final ", "Final HHI "), el("b", {}, hhi(c.hhi)), el("span", { class: "muted" }, t(` · direto ${hhi(dc.hhi)}`, ` · direct ${hhi(dc.hhi)}`))),
      el("span", {}, t("Nº efetivo ", "Effective N "), el("b", {}, c.effective_n ? num(c.effective_n, 1) : "—")),
      el("span", { title: t("Parte da carteira que chegou aos ativos finais", "Share of the portfolio that reached final assets") }, t("Aberto ", "Resolved "), el("b", {}, pct(d.coverage?.resolved, 0)))),
    comps.length ? bars(comps.map((x) => ({ label: issuerLabel(x), weight: x.weight, title: issuerTitle(x), onclick: x.symbol ? () => v.link(x.symbol) : undefined })))
      : el("div", { class: "pf-empty" }, "—"),
    el("div", { class: "pf-foot2" }, srcChip(d, t("CVM (FHLD)", "CVM (FHLD)")), " ",
      d.overlap_count ? t(`${d.overlap_count} emissores por mais de um caminho · `, `${d.overlap_count} issuers through more than one path · `) : "",
      d.coverage?.oldest_reference_date ? t(`carteira de fundo mais antiga: ${dm(d.coverage.oldest_reference_date)}`, `oldest fund portfolio: ${dm(d.coverage.oldest_reference_date)}`) : ""),
  ];
}

function eventList(v: View, items: any[], n: number) {
  return el("ul", { class: "pv-list" }, ...items.slice(0, n).map((x) => {
    const [what, tk, detail] = eventText(x);
    const run = () => v.run(x.type === "earnings" ? `ERN ${x.ticker}` : `${x.ticker} DIV`);
    return el("li", {}, el("button", { type: "button", class: "pv-item", onclick: run,
        title: x.rate_declared && x.rate != null && Math.abs(x.rate_declared - x.rate) > 1e-9
          ? t(`Declarado R$ ${num(x.rate_declared, 4)} por ação da época${x.rate_basis === "brapi" ? " (estimado pelos fatores da brapi)" : ""}`,
              `Declared R$ ${num(x.rate_declared, 4)} per share at the time${x.rate_basis === "brapi" ? " (estimated from brapi's factors)" : ""}`) : undefined },
      el("span", { class: "pv-when" }, dm(x.date), el("small", {}, inDays(x.days))),
      el("span", { class: `pv-ev ${x.type}` }, what),
      el("b", { class: "pv-tk" }, tk),
      el("span", { class: "pv-det" }, detail)));
  }));
}

function drawEvents(v: View, d: any): Kid[] {
  const items: any[] = d.items ?? [];
  const errs = [d.earnings?.error ? t(`Resultados: ${d.earnings.error}`, `Results: ${d.earnings.error}`) : "",
    d.proceeds?.error ? t(`Proventos: ${d.proceeds.error}`, `Dividends: ${d.proceeds.error}`) : ""].filter(Boolean);
  return [
    items.length ? eventList(v, items, 8) : el("div", { class: "pf-empty" }, t("Nenhum resultado, data-com ou pagamento nos próximos 30 dias.", "No results, cum date or payment in the next 30 days.")),
    el("div", { class: "pf-foot2" },
      t(`${d.counts?.earnings ?? 0} resultados · ${d.counts?.ex ?? 0} datas-com · ${d.counts?.pay ?? 0} pagamentos`, `${d.counts?.earnings ?? 0} results · ${d.counts?.ex ?? 0} cum dates · ${d.counts?.pay ?? 0} payments`),
      d.proceeds?.receivable ? t(` · a receber ${brl(d.proceeds.receivable)}`, ` · receivable ${brl(d.proceeds.receivable)}`) : "", " ",
      d.earnings ? srcChip(d.earnings, t("CVM/SEC", "CVM/SEC")) : null),
    ...errs.map((x) => el("div", { class: "pf-foot2 pv-warn", title: x }, x.slice(0, 140))),
  ];
}

/** Five importance boxes (brapi 1–5) with their counts; the highest on the left. */
function impStrip(d: any) {
  const by = d.by_importance ?? {};
  return el("div", { class: "pv-imps", title: t("Notícias por importância (nota da brapi, 1 a 5)", "Stories by importance (brapi rating, 1 to 5)") },
    ...["5", "4", "3", "2", "1"].map((k) => el("span", { class: `pv-imp i${k}${by[k] ? "" : " zero"}` }, el("small", {}, `${k}★`), el("b", {}, String(by[k] ?? 0)))));
}

function storyList(v: View, top: any[], n: number) {
  return el("ul", { class: "pv-list" }, ...top.slice(0, n).map((r) => {
    const href = /^https?:\/\//i.test(r.url ?? "") ? String(r.url) : null;
    return el("li", {}, el("button", { type: "button", class: "pv-item", title: r.summary ?? r.title,
        onclick: () => (href ? window.open(href, "_blank", "noopener") : v.run("NEWS PORT")) },
      r.importance ? el("span", { class: `pv-imp1 i${Math.round(r.importance)}`, title: t(`importância ${r.importance}/5`, `importance ${r.importance}/5`) }, String(Math.round(r.importance))) : null,
      el("span", { class: "pv-main" }, r.title ?? "—", el("span", { class: "pv-sub" }, [r.publisher, ...(r.tickers ?? []).slice(0, 3)].filter(Boolean).join(" · "))),
      el("span", { class: "pv-when" }, dm(r.published_at ?? r.latest))));
  }));
}

function drawNews(v: View, d: any): Kid[] {
  if (!d.total) return [el("div", { class: "pf-empty" }, t(`Nenhuma notícia das posições nas últimas ${d.hours ?? 72} h.`, `No stories about the holdings in the last ${d.hours ?? 72} h.`)), el("div", { class: "pf-foot2" }, srcChip(d, t("feed local", "local feed")))];
  return [
    d.rated ? impStrip(d) : null,
    storyList(v, d.top ?? [], 4),
    el("div", { class: "pf-foot2" }, t(`${d.total} histórias`, `${d.total} stories`), d.rated ? t(` · ${d.high} de importância 4–5`, ` · ${d.high} of importance 4–5`)
      : t(" · sem nota de importância (feed local)", " · no importance rating (local feed)"), " ", srcChip(d, t("feed local", "local feed"))),
  ];
}

function drawMix(_v: View, d: any): Kid[] {
  const color = (id: string) => (id === "BRL" ? "var(--series-3)" : id === "USD" ? "var(--series-1)" : "var(--series-2)");
  const cur: any[] = d.by_currency ?? [];
  const listing: any[] = d.listing ?? [];
  return [
    bars(cur.map((b) => ({ label: t(b.pt, b.en), weight: b.weight, title: `${brl(b.mv)} · ${(b.tickers ?? []).join(", ")}` })), (i) => color(cur[i]?.id)),
    el("div", { class: "pv-cls" }, ...(d.by_class ?? []).slice(0, 6).map((b: any) => el("span", { class: "covchip", title: (b.tickers ?? []).join(", ") }, `${t(b.pt, b.en)} ${pct(b.weight, 0)}`))),
    el("div", { class: "pf-foot2" },
      t("BDRs contam como USD (acompanham a ação lá fora e o câmbio), como no EXPO. ", "BDRs count as USD (they follow the foreign share and the rate), as in EXPO. "),
      listing.length > 1 || (listing[0] && listing[0].id !== "BRL") ? t(`Moeda de listagem: ${listing.map((b) => `${b.id} ${pct(b.weight, 0)}`).join(" · ")}.`, `Listing currency: ${listing.map((b) => `${b.id} ${pct(b.weight, 0)}`).join(" · ")}.`) : "",
      d.unpriced?.length ? t(` Sem preço: ${d.unpriced.join(", ")}.`, ` No price: ${d.unpriced.join(", ")}.`) : ""),
  ];
}

function drawIncome(v: View, d: any): Kid[] | null {
  if (d.none || !(d.rows ?? []).length) return d.errors?.length ? [el("div", { class: "pf-empty", title: d.errors.join("\n") }, t("Indisponível: ", "Unavailable: "), String(d.errors[0]).slice(0, 140))] : null;
  // FIIs: the ones with a distribution announced first (by payment date), then the others with DY / P/VP only
  const fiis: any[] = (d.rows ?? []).filter((r: any) => r.kind === "FII");
  const dist: any[] = [...(d.next_distributions ?? []), ...fiis.filter((r) => !r.dividend)], mats: any[] = d.next_maturities ?? [];
  const row = (tk: string, when: string, detail: string, cmd: string) =>
    el("li", {}, el("button", { type: "button", class: "pv-item", onclick: () => v.run(cmd) },
      el("span", { class: "pv-when" }, when), el("b", { class: "pv-tk" }, tk), el("span", { class: "pv-det" }, detail)));
  return [
    el("div", { class: "pv-cls" }, ...Object.entries(d.kinds ?? {}).map(([k, n]) => el("span", { class: "covchip" }, `${k} ${n}`))),
    dist.length ? el("div", { class: "pv-subh" }, t("FIIs: próximo rendimento", "REITs: next distribution")) : null,
    dist.length ? el("ul", { class: "pv-list" }, ...dist.slice(0, 4).map((r) => row(r.symbol, r.dividend ? dm(r.dividend.pay_date) : "—",
      [r.dividend ? `R$ ${num(r.dividend.rate, 4)}` : t("sem anúncio", "not announced"), r.dy != null ? `DY 12m ${pct(r.dy, 1)}` : "",
        r.pvp != null ? `P/VP ${num(r.pvp, 2)}` : ""].filter(Boolean).join(" · "), `${r.symbol} FII`))) : null,
    mats.length ? el("div", { class: "pv-subh" }, t("Vencimentos", "Maturities")) : null,
    mats.length ? el("ul", { class: "pv-list" }, ...mats.slice(0, 4).map((r) => row(r.symbol, dm(r.maturity),
      `${r.kind}${r.rate != null ? ` · ${t("taxa", "rate")} ${pct(r.rate, 2)}` : ""}`, r.kind === "Debenture" ? `DEB ${r.symbol}` : "TD CARTEIRA"))) : null,
    el("div", { class: "pf-foot2" }, (d.sources ?? []).join(" · "), d.errors?.length ? el("span", { class: "pv-warn", title: d.errors.join("\n") }, t(` · ${d.errors.length} avisos`, ` · ${d.errors.length} warnings`)) : ""),
  ];
}

function drawDerivs(v: View, d: any): Kid[] | null {
  if (d.none) return null;
  const rows: any[] = d.rows ?? [];
  const side = (r: any) => (r.kind === "future" ? t("futuro", "future") : r.side === "call" ? "call" : "put");
  return [
    el("ul", { class: "pv-list" }, ...rows.slice(0, 6).map((r) => el("li", {}, el("button", { type: "button", class: "pv-item", onclick: () => v.run("FUTOPT") },
      el("span", { class: "pv-when" }, dm(r.expiry), el("small", {}, inDays(r.days))),
      el("b", { class: "pv-tk" }, r.ticker),
      el("span", { class: "pv-det" }, `${side(r)} · ${r.position === "short" ? t("vendido", "short") : t("comprado", "long")} ${num(Math.abs(r.qty), 0)}`),
      r.soon ? el("span", { class: "badge warn" }, t("vence em breve", "expires soon")) : null)))),
    el("div", { class: "pf-foot2" }, t(`${d.soon} vencem em ${d.days} dias. Vencimento inferido pelo código B3 (opções: 3ª sexta ou semanal Wn; futuros: regra do contrato).`,
      `${d.soon} expire within ${d.days} days. Expiry inferred from the B3 code (options: 3rd Friday or weekly Wn; futures: the contract rule).`)),
  ];
}

// ------------------------------------------------------------------ HOME: "Carteira hoje"

/** HOME's compact card: news of the holdings by importance, the next events and the look-through top-3 issuers. Three
 *  parts, each its own strip; the card hides when the ledger has no open position. `open` runs a command in HOME's way
 *  (openCommand). Returns the card and its loader (HOME's Refresh / 5-minute timer call it; silent keeps the content). */
export function portTodayCard(v: View, open: (cmd: string) => void): { root: HTMLElement; load: (silent?: boolean) => Promise<void> } {
  const secs = { news: el("div", { class: "pv-hsec" }), events: el("div", { class: "pv-hsec" }), look: el("div", { class: "pv-hsec" }) };
  const root = el("section", { class: "card home-card home-port", "aria-label": t("Carteira hoje", "Portfolio today") },
    el("div", { class: "card-h" }, el("span", {}, t("Carteira hoje", "Portfolio today")),
      el("span", { class: "home-hr" }, el("button", { type: "button", class: "btn ghost sm home-open", title: t("Abrir PORT", "Open PORT"), onclick: () => open("PORT") }, "PORT"))),
    el("div", { class: "home-body" }, secs.news, secs.events, secs.look));
  const head = (title: string, cmd: string, ...right: Kid[]) =>
    el("div", { class: "sect home-sect" }, el("span", {}, title), el("span", { class: "pv-hr" }, ...kids(right),
      el("button", { type: "button", class: "btn ghost sm", onclick: () => open(cmd) }, cmd.split(" ")[0])));
  const shell = { list: (n: number) => el("ul", { class: "home-list" }, ...Array.from({ length: n }, () => el("li", {}, el("div", { class: "skeleton" }, el("div"))))) };
  const mini = (onclick: () => void, title: string | undefined, ...parts: Kid[]) =>
    el("li", {}, el("button", { type: "button", class: "home-item", title, onclick }, ...kids(parts)));
  const empties = new Set<string>();
  const done = (k: string, empty: boolean) => { if (empty) empties.add(k); else empties.delete(k); root.hidden = empties.size === 3; };

  const one = async (k: "news" | "events" | "look", silent: boolean) => {
    const box = secs[k];
    if (!silent) box.replaceChildren(head(k === "news" ? t("Notícias (72 h)", "News (72 h)") : k === "events" ? t("Próximos eventos", "Next events") : t("Look-through", "Look-through"), "PORT"), shell.list(2));
    try {
      const d = await portPart(k, {});
      if (v.signal.aborted) return;
      if (d.empty) { done(k, true); box.replaceChildren(); return; }
      done(k, false);
      if (k === "news") {
        box.replaceChildren(head(t(`Notícias das posições (${d.total ?? 0} em 72 h)`, `Holdings' news (${d.total ?? 0} in 72 h)`), "NEWS PORT", d.rated ? impStrip(d) : null),
          (d.top ?? []).length ? el("ul", { class: "home-list" }, ...(d.top as any[]).slice(0, 2).map((r) => {
            const href = /^https?:\/\//i.test(r.url ?? "") ? String(r.url) : null;
            return mini(() => (href ? window.open(href, "_blank", "noopener") : open("NEWS PORT")), r.summary ?? r.title,
              r.importance ? el("span", { class: `pv-imp1 i${Math.round(r.importance)}` }, String(Math.round(r.importance))) : null,
              el("span", { class: "home-main" }, r.title ?? "—", el("span", { class: "home-sub" }, [r.publisher, ...(r.tickers ?? []).slice(0, 3)].filter(Boolean).join(" · "))),
              el("span", { class: "home-when" }, dm(r.published_at ?? r.latest)));
          })) : el("p", { class: "home-foot cap" }, t("Nenhuma notícia das posições.", "No stories about the holdings.")));
      } else if (k === "events") {
        const items: any[] = d.items ?? [];
        box.replaceChildren(head(t("Próximos eventos (30 dias)", "Next events (30 days)"), "DVDCAL PORT"),
          items.length ? el("ul", { class: "home-list" }, ...items.slice(0, 4).map((x) => {
            const [what, tk, detail] = eventText(x);
            return mini(() => open(x.type === "earnings" ? `ERN ${x.ticker}` : `${x.ticker} DIV`), undefined,
              el("span", { class: "home-time" }, dm(x.date)), el("span", { class: "home-main" }, el("b", {}, tk), ` · ${what}`, el("span", { class: "home-sub" }, detail)),
              el("span", { class: "home-when" }, inDays(x.days)));
          })) : el("p", { class: "home-foot cap" }, t("Nada nos próximos 30 dias.", "Nothing in the next 30 days.")));
      } else {
        const comps: any[] = (d.companies ?? []).slice(0, 3);
        box.replaceChildren(head(t(`Look-through: maiores emissores · HHI ${hhi(d.concentration?.hhi)}`, `Look-through: largest issuers · HHI ${hhi(d.concentration?.hhi)}`), "LOOK", srcChip(d, "CVM")),
          comps.length ? bars(comps.map((x) => ({ label: issuerLabel(x), weight: x.weight, title: issuerTitle(x) }))) : el("p", { class: "home-foot cap" }, "—"));
      }
    } catch (e) {
      if (v.signal.aborted || silent) return;
      done(k, false);
      box.replaceChildren(head(k === "news" ? t("Notícias", "News") : k === "events" ? t("Eventos", "Events") : "Look-through", "PORT"),
        el("p", { class: "home-foot cap", title: errText(e) }, t("Indisponível: ", "Unavailable: "), errText(e).slice(0, 120)));
    }
  };
  const loadAll = async (silent = false) => { await Promise.allSettled((["news", "events", "look"] as const).map((k) => one(k, silent))); };
  return { root, load: loadAll };
}

// ------------------------------------------------------------------ EXPO: look-through KPI and extra groupings

/** EXPO's KPI "N efetivo (look-through)": the concentration by final issuer, filled in when the look part arrives. */
export function lookKpi(v: View): HTMLElement {
  const val = el("div", { class: "kpi-v" }, "…");
  const foot = el("div", { class: "kpi-f" }, t("fundos abertos (LOOK)", "funds opened (LOOK)"));
  const box = el("div", { class: "kpi pv-kpi", title: t("Herfindahl por emissor final, com ETFs, FIIs e fundos abertos até os ativos (LOOK)", "Herfindahl by final issuer, with ETFs, REITs and funds opened to their assets (LOOK)"),
    onclick: () => v.run("LOOK") }, el("div", { class: "kpi-l" }, t("N efetivo look-through", "Look-through eff. N")), val, foot);
  portPart("look").then((d) => {
    if (v.signal.aborted) return;
    if (d.empty) { box.hidden = true; return; }
    const c = d.concentration ?? {};
    val.textContent = c.effective_n ? num(c.effective_n, 1) : "—";
    foot.replaceChildren(`HHI ${num(c.hhi, 3)} · ${t("maior", "top")} ${pct(c.top1, 1)}`, " ", srcChip(d, "CVM") ?? "");
  }).catch((e) => { if (!v.signal.aborted) { val.textContent = "—"; foot.textContent = t("indisponível", "unavailable"); box.title = errText(e); } });
  return box;
}

/** A bucket of EXPO's aggregate table for the classifications that come from other routes; `kids` are its sub-rows
 *  (label, weight of the whole invested value). */
export interface ExtraBucket { id: string; pt: string; en: string; mv: number | null; weight: number; n: number; kids: [string, number][] }
export interface ExtraGrouping { buckets: ExtraBucket[]; note: string; source: HTMLElement | null }

const ACT_MEMO = new Map<string, { at: number; p: Promise<any> }>();
const prettyCode = (c: string) => c.replace(/[._]/g, " ").replace(/^\w/, (x) => x.toUpperCase());

/** look-through by final issuer / by sector, or economic activity (revenue sources, level 1), as EXPO buckets. */
export async function extraGrouping(id: string, value: number): Promise<ExtraGrouping> {
  if (id === "lt_issuer" || id === "lt_sector") {
    const d = await portPart("look");
    if (d.empty) return { buckets: [], note: "", source: null };
    const note = t(`Fundos abertos até os ativos finais (LOOK)${d.coverage?.resolved != null ? `; ${pct(d.coverage.resolved, 0)} da carteira chegou aos ativos finais` : ""}. Pesos sobre o mesmo valor investido do EXPO.`,
      `Funds opened to their final assets (LOOK)${d.coverage?.resolved != null ? `; ${pct(d.coverage.resolved, 0)} of the portfolio reached final assets` : ""}. Weights of the same invested value as EXPO.`);
    if (id === "lt_sector") {
      const buckets = (d.by_sector ?? []).map((s: any): ExtraBucket => ({ id: s.id ?? s.sector, pt: sectorName(s.sector ?? s.id), en: sectorName(s.sector ?? s.id),
        mv: s.value ?? (s.weight ?? 0) * value, weight: s.weight ?? 0, n: 0, kids: [] }));
      return { buckets, note: `${note}${d.sector_basis ? ` ${t("Setores", "Sectors")}: ${d.sector_basis}.` : ""}`, source: srcChip(d, "CVM") };
    }
    const comps: any[] = d.companies ?? [];
    const buckets = comps.map((c): ExtraBucket => ({ id: c.symbol ?? c.name, pt: issuerLabel(c), en: issuerLabel(c), mv: c.value ?? (c.weight ?? 0) * value, weight: c.weight ?? 0,
      n: (c.direct_weight ? 1 : 0) + (c.via_inputs ?? []).length,
      kids: [...(c.direct_weight ? [[t("direto", "direct"), c.direct_weight] as [string, number]] : []),
        ...(c.indirect_weight ? [[t(`via ${(c.via_inputs ?? []).join(", ")}`, `via ${(c.via_inputs ?? []).join(", ")}`), c.indirect_weight] as [string, number]] : [])] }));
    const shown = buckets.reduce((s, b) => s + b.weight, 0);
    if (d.companies_count > comps.length) buckets.push({ id: "_rest", pt: t(`Outros (${d.companies_count - comps.length} emissores)`, `Other (${d.companies_count - comps.length} issuers)`),
      en: "", mv: null, weight: Math.max(0, 1 - shown), n: 0, kids: [] });
    return { buckets, note: t(`${note} Os ${comps.length} maiores emissores; posições que não abrem ficam como linha própria.`, `${note} The ${comps.length} largest issuers; holdings that do not open stay as their own line.`), source: srcChip(d, "CVM") };
  }
  // economic activity: brapi v2 revenue sources × the B3 holdings' weights (company.py), cached here for a minute
  let hit = ACT_MEMO.get("1");
  if (!hit || Date.now() - hit.at > 10 * MEMO_MS) {  // annual segment data: 10 min in this window
    hit = { at: Date.now(), p: api(`/api/revenue-sources/exposure?${qs({ level: 1 })}`, { timeoutMs: 240_000 }) };  // slow route: book + revenue sources + activity list
    ACT_MEMO.set("1", hit);
    hit.p.catch(() => ACT_MEMO.delete("1"));
  }
  const d = await hit.p;
  const cov = d.portfolio?.covered_weight ?? 1;   // the B3 holdings' share of the book: revenue weights are among them
  const b3value = d.portfolio?.value ?? null;
  const buckets: ExtraBucket[] = (d.activities ?? []).map((a: any) => {
    const label = a.label && a.label !== a.activity ? a.label : prettyCode(a.activity);
    return { id: a.activity, pt: label, en: label, mv: b3value != null ? a.weight * b3value : null, weight: a.weight * cov, n: (a.holdings ?? []).length,
      kids: (a.holdings ?? []).map((h: any) => [h.ticker, h.weight * cov] as [string, number]) };
  });
  if (d.uncovered_weight > 1e-6) buckets.push({ id: "_none", pt: t("Sem fontes de receita na brapi", "No brapi revenue sources"), en: "", mv: b3value != null ? d.uncovered_weight * b3value : null,
    weight: d.uncovered_weight * cov, n: (d.holdings ?? []).filter((h: any) => !h.covered).length,
    kids: (d.holdings ?? []).filter((h: any) => !h.covered).map((h: any) => [h.ticker, h.weight * cov] as [string, number]) });
  if (cov < 0.9999) buckets.push({ id: "_out", pt: t("Fora da B3 (EUA, cripto, CNPJ…)", "Outside B3 (US, crypto, CNPJ…)"), en: "", mv: null, weight: 1 - cov, n: 0, kids: [] });
  return { buckets, note: t("Σ peso × parte de cada atividade na receita por segmento do último exercício (brapi v2, fontes de receita, nível 1; fundos pela carteira na CVM). Pesos das ações da B3 da carteira, avaliadas como no EXPO; o restante fica numa linha à parte. Detalhe em SEGM PORT.",
    "Σ weight × each activity's share of the latest year's segment revenue (brapi v2 revenue sources, level 1; funds through their CVM portfolio). Weights of the portfolio's B3 stocks, valued as in EXPO; the rest is one separate line. Detail in SEGM PORT."), source: el("span", { class: "covchip" }, "brapi") };
}
