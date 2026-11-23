// TESE (structured investment theses) and DECI (decision journal). Worker: thesis.py (/api/tese) and decisions.py
// (/api/deci). A thesis's target and invalidation prices are SALT rules (above/below, by side) whose state the card
// shows; decisions link to a thesis and to LEDGER transactions, and get a later review with the price move since the
// decision computed by the worker. Layout: list on the left, the selected card on the right (stacked when the panel
// is narrow), in the tone of reference 3: kit badges, KPI tiles (.kpi), cards (.card) and fields; journal.css holds
// the screen-specific rules. Tokens only, one rule set for both themes.
import "./journal.css";
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, pct, t } from "../format";
import { load, save } from "../state";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { md } from "./ai";

const TICKER = /^[A-Z0-9][A-Z0-9.\-^]{0,24}$/;
const errMsg = (e: unknown) => String((e as Error)?.message ?? e);
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const sgnCls = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
const pick = <T extends string>(map: Record<string, [string, string]>, k: T | null | undefined) => (k && map[k] ? t(...map[k]) : k ?? "—");
const isTk = (x: string) => TICKER.test(x) && !/^\d+$/.test(x) && !["NOVA", "NEW", "DUE", "REVISAR"].includes(x) && !/^T\d+$/.test(x);

const STATUS: Record<string, [string, string]> = {
  ativa: ["Ativa", "Open"], realizada: ["Realizada", "Realised"], invalidada: ["Invalidada", "Invalidated"], encerrada: ["Encerrada", "Closed"],
};
const RULE: Record<string, [string, string]> = {
  armada: ["armada", "armed"], disparou: ["disparou", "fired"], desligada: ["desligada", "off"], ausente: ["ausente", "missing"],
};
const ACTION: Record<string, [string, string]> = {
  compra: ["Compra", "Buy"], venda: ["Venda", "Sell"], aumentar: ["Aumentar", "Add"], reduzir: ["Reduzir", "Trim"],
  manter: ["Manter", "Hold"], nao_fazer: ["Não fazer", "Pass"],
};
const OUTCOME: Record<string, [string, string]> = { bom: ["Bom", "Good"], ruim: ["Ruim", "Bad"], neutro: ["Neutro", "Neutral"] };
const UNIT: Record<string, [string, string]> = { qty: ["ações", "shares"], pct: ["% carteira", "% portfolio"], brl: ["R$", "R$"] };

/** Kit badge tone of each state class (green = in favour / done, red = against, blue = live, amber = attention). */
const TONE: Record<string, string> = {
  "jr-long": "ok", "jr-st-realizada": "ok", "jr-r-disparou": "ok", "jr-o-bom": "ok", "jr-a-compra": "ok", "jr-a-aumentar": "ok",
  "jr-short": "error", "jr-st-invalidada": "error", "jr-o-ruim": "error", "jr-a-venda": "error", "jr-a-reduzir": "error",
  "jr-st-ativa": "info", "jr-r-armada": "info", "jr-a-manter": "info",
  "jr-r-ausente": "warn", "jr-due": "warn",
};
const badge = (cls: string, text: string, title?: string) => el("span", { class: `badge ${TONE[cls] ?? ""} jr-badge ${cls}`, title }, text);
const statusBadge = (s: string) => badge(`jr-st-${s}`, pick(STATUS, s));
const sideBadge = (s: string) => badge(s === "long" ? "jr-long" : "jr-short", s === "long" ? "LONG" : "SHORT");
const dots = (n: number | null | undefined) =>
  n ? el("span", { class: "jr-dots", title: t(`Convicção ${n}/5`, `Conviction ${n}/5`) }, "●".repeat(n), el("i", {}, "●".repeat(5 - n))) : el("span", { class: "muted" }, "—");
const kpi = (label: string, value: string | Node, sub?: string | Node | null, cls = "", title?: string) =>
  el("div", { class: "kpi jr-kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}`.trim() }, value), sub ? el("div", { class: "kpi-f jr-ks" }, sub) : null);
const daysTxt = (d: number | null | undefined) =>
  d == null ? "—" : d === 0 ? t("hoje", "today") : d > 0 ? t(`em ${d} d`, `in ${d} d`) : t(`há ${-d} d`, `${-d} d ago`);
const field = (pt: string, en: string, input: HTMLElement, cls = "") => el("label", { class: cls }, t(pt, en), input);
const numIn = (value: number | null | undefined, ph = "") =>
  el("input", { type: "number", step: "any", min: "0", value: value ?? "", placeholder: ph, style: { width: "90px" } }) as HTMLInputElement;
const numOf = (i: HTMLInputElement) => (i.value.trim() === "" ? null : Number(i.value.replace(",", ".")));
const sel = (opts: [string, string][], value: string | null | undefined, title?: string) =>
  el("select", { title }, ...opts.map(([v, label]) => el("option", { value: v, selected: v === (value ?? "") }, label))) as HTMLSelectElement;

/** A two-column work area: list | card (one column under ~900 px of panel width). */
function splitLayout(cls: string) {
  const list = el("div", { class: "jr-list" });
  const card = el("div", { class: "jr-card" });
  const root = el("div", { class: `jr-root ${cls}` }, el("div", { class: "jr-split" }, list, card));
  return { root, list, card };
}

/** A card with focus or typed text inside is not repainted by the periodic refresh. */
const busy = (card: HTMLElement) =>
  card.contains(document.activeElement) || [...card.querySelectorAll("textarea")].some((x) => (x as HTMLTextAreaElement).value.trim() !== "");

/** Move the selection highlight to the clicked body row (the table re-sorts in place, so rows carry no index). */
function markRows(tbl: HTMLTableElement): HTMLTableElement {
  tbl.addEventListener("click", (e) => {
    const tr = (e.target as Element).closest("tbody tr");
    if (!tr) return;
    tbl.querySelectorAll("tr.jr-sel").forEach((x) => x.classList.remove("jr-sel"));
    tr.classList.add("jr-sel");
  });
  return tbl;
}

/** Horizontal level bar: invalidation, entry, current and target on one price axis. */
function levelBar(c: any): SVGSVGElement | null {
  const pts: [string, number, string][] = [];
  if (c.inval_price) pts.push(["inval", c.inval_price, t("Invalidação", "Invalidation")]);
  if (c.entry_price) pts.push(["entry", c.entry_price, t("Entrada", "Entry")]);
  if (c.target) pts.push(["target", c.target, t("Alvo", "Target")]);
  if (c.last) pts.push(["last", c.last, t("Atual", "Now")]);
  if (pts.length < 2 || !c.last) return null;
  const vals = pts.map((p) => p[1]);
  const lo0 = Math.min(...vals), hi0 = Math.max(...vals), pad = (hi0 - lo0 || hi0 * 0.05) * 0.06;
  const lo = lo0 - pad, hi = hi0 + pad, W = 420, X0 = 10, X1 = W - 10;
  const x = (v: number) => X0 + ((v - lo) / (hi - lo)) * (X1 - X0);
  const NS = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${W} 54`);
  s.setAttribute("class", "jr-bar");
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(a)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  add("line", { x1: X0, x2: X1, y1: 22, y2: 22, class: "jr-bar-base" });
  const ref = c.entry_price ?? c.last;
  if (c.inval_price) add("rect", { x: Math.min(x(c.inval_price), x(ref)), y: 18, width: Math.abs(x(ref) - x(c.inval_price)), height: 8, class: "jr-bar-dn" });
  if (c.target) add("rect", { x: Math.min(x(c.target), x(ref)), y: 18, width: Math.abs(x(c.target) - x(ref)), height: 8, class: "jr-bar-up" });
  let flip = false;
  for (const [k, v, label] of pts) {
    const px = x(v);
    if (k === "last") {
      add("circle", { cx: px, cy: 22, r: 5, class: "jr-bar-now" });
      add("text", { x: px, y: 10, "text-anchor": "middle", class: "jr-bar-lbl jr-bar-nowl" }, `${label} ${num(v)}`);
    } else {
      add("line", { x1: px, x2: px, y1: 14, y2: 30, class: `jr-bar-tick jr-bar-${k}` });
      add("text", { x: px, y: flip ? 52 : 42, "text-anchor": px < 60 ? "start" : px > W - 60 ? "end" : "middle", class: "jr-bar-lbl" }, `${label} ${num(v)}`);
      flip = !flip;
    }
  }
  return s;
}

function ruleRow(what: string, r: any | null, level: number | null, kind: string) {
  const name = what === "target" ? t("Alvo", "Target") : t("Invalidação", "Invalidation");
  if (!level) return null;
  const cond = `${kind === "above" ? t("cruza acima de", "crosses above") : t("cruza abaixo de", "crosses below")} ${num(level)}`;
  if (!r) return el("div", { class: "jr-rule" }, el("b", {}, name), el("span", { class: "muted" }, cond),
    badge("jr-r-desligada", t("sem alerta", "no alert"), t("Alertas desligados nesta tese", "Alerts are off for this thesis")));
  const st = r.state as string;
  const sub = r.last_trigger ? `${dateTime(r.last_trigger.at)} · ${r.last_trigger.message}`
    : r.last_error ? `${t("erro", "error")}: ${r.last_error}`
    : r.last_checked_at ? `${t("verificada", "checked")} ${dateTime(r.last_checked_at)}${r.last_value != null ? ` · ${num(r.last_value)}` : ""}`
    : st === "ausente" ? t("regra apagada no SALT — salve a tese para recriá-la", "rule deleted in SALT — save the thesis to recreate it")
    : t("ainda não verificada", "not checked yet");
  const title = st === "disparou" ? (r.armed ? t(`Disparou em ${date(r.fired_day)}; o SALT rearma a regra no dia seguinte`, `Fired on ${date(r.fired_day)}; SALT re-arms it the next day`)
    : t(`Disparou hoje (${date(r.fired_day)}); dispara de novo amanhã ou se rearmada`, `Fired today (${date(r.fired_day)}); fires again tomorrow or if re-armed`)) : undefined;
  return el("div", { class: "jr-rule" }, el("b", {}, name), el("span", {}, cond),
    badge(`jr-r-${st}`, `${pick(RULE, st)}${st === "disparou" ? ` ${date(r.fired_day)}` : ""}`, title),
    el("span", { class: "jr-rule-id muted" }, `SALT #${r.id}`), el("div", { class: "jr-rule-sub muted" }, sub));
}

// ================================================================== TESE

const TESE_HELP_PT = "Teses de investimento estruturadas por ticker: título, lado (long/short), texto da tese (markdown simples: # títulos, - listas, **negrito**, *itálico*, `código`, [link](https://…)), preço-alvo, data de horizonte, catalisadores (data + descrição, marque os já ocorridos), gatilho de invalidação (nível de preço e/ou condição em texto), convicção 1–5 e status (ativa, realizada, invalidada, encerrada). O alvo e a invalidação viram regras do SALT (long: alvo = cruza acima, invalidação = cruza abaixo; short: o inverso) e o cartão mostra o estado delas (armada, disparou, desligada, ausente) com o último disparo. Encerrar a tese desliga as regras e congela o preço de saída; reativar religa. O cartão mostra preço atual, distância ao alvo e à invalidação, dias até o horizonte, P&L desde a criação (preço de entrada = último fechamento ao criar; 'total' inclui proventos) e as decisões ligadas (DECI). Preços: os mesmos do SALT/W — não é tempo real. TESE PETR4 filtra o ticker; TESE 3 abre a tese #3; TESE NOVA abre o formulário.";
const TESE_HELP_EN = "Structured investment theses per ticker: title, side (long/short), thesis text (markdown-lite: # headings, - lists, **bold**, *italic*, `code`, [link](https://…)), target price, horizon date, catalysts (date + description, tick the ones that happened), invalidation trigger (price level and/or a text condition), conviction 1–5 and status (open, realised, invalidated, closed). The target and the invalidation become SALT rules (long: target = crosses above, invalidation = crosses below; short: the other way round) and the card shows their state (armed, fired, off, missing) with the last trigger. Closing the thesis turns the rules off and freezes the exit price; reopening turns them back on. The card shows the current price, distance to target and to invalidation, days to horizon, P&L since creation (entry = last close when created; 'total' includes proceeds) and the linked decisions (DECI). Prices: the same as SALT/W — not real time. TESE PETR4 filters the ticker; TESE 3 opens thesis #3; TESE NEW opens the form.";

register({
  name: "TESE",
  title: ["Teses de investimento", "Investment theses"],
  usage: "TESE [TICKER] [id] [NOVA]",
  examples: ["TESE", "TESE PETR4", "TESE NOVA"],
  help: [TESE_HELP_PT, TESE_HELP_EN],
  async render(v) {
    const tk = v.ctx.tails.find(isTk) ?? "";
    const pinned = Number(v.ctx.tails.find((x) => /^\d+$/.test(x)) ?? 0) || 0; // TESE 3: shown even when the filter hides it
    let selected = pinned || load<number>("pbb.tese.sel", 0);
    let mode: "view" | "edit" | "new" = v.ctx.tails.some((x) => x === "NOVA" || x === "NEW") ? "new" : "view";
    let status = load<string>("pbb.tese.status", "ativa");
    let side = "";
    let text = "";
    const L = splitLayout("jr-tese");
    let first = true;

    const statusChips = el("span", { class: "chips" });
    const sideSel = sel([["", t("Ambos os lados", "Both sides")], ["long", "Long"], ["short", "Short"]], "", t("Lado", "Side"));
    sideSel.classList.add("dark-select");
    sideSel.addEventListener("change", () => { side = sideSel.value; void paint(); });
    const search = el("input", { class: "field jr-search", placeholder: t("buscar no título/texto", "search title/text") }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") { text = search.value.trim(); void paint(); } });
    v.tool.replaceChildren(statusChips, sideSel, search,
      el("button", { class: "btn primary", onclick: () => { mode = "new"; paintCard(); } }, t("+ Nova tese", "+ New thesis")));

    const syncChips = (counts: Record<string, number>) => {
      const total = Object.values(counts).reduce((a, b) => a + b, 0);
      statusChips.replaceChildren(...[["ativa", ...STATUS.ativa], ["realizada", ...STATUS.realizada], ["invalidada", ...STATUS.invalidada],
        ["encerrada", ...STATUS.encerrada], ["", "Todas", "All"]].map(([k, pt, en]) =>
        el("button", { class: `chip ${status === k ? "on" : ""}`, onclick: () => { status = k; save("pbb.tese.status", k); void paint(); } },
          `${t(pt, en)} ${k ? counts[k] ?? 0 : total}`)));
    };

    const cols: Col<any>[] = [
      { key: "ticker", label: "Ticker", width: "70px" },
      { key: "title", label: t("Tese", "Thesis"), title: (r) => r.title },
      { key: "side", label: t("Lado", "Side"), width: "64px", fmt: (x) => sideBadge(x), raw: (r) => r.side },
      { key: "status", label: "Status", width: "84px", fmt: (x) => statusBadge(x), raw: (r) => r.status },
      { key: "conviction", label: "Conv.", width: "62px", num: true, fmt: (x) => dots(x) },
      { key: "last", label: t("Último", "Last"), width: "68px", num: true, fmt: (x, r) => (r.price_error ? el("span", { class: "down", title: r.price_error }, "—") : num(x)) },
      { key: "pnl", label: "P&L", width: "66px", num: true, fmt: (x) => signed(x), cls: (x) => sgnCls(x), headTitle: t("Desde a criação, com o sinal do lado (só preço)", "Since creation, signed by side (price only)") },
      { key: "to_target", label: t("→Alvo", "→Target"), width: "66px", num: true, fmt: (x) => signed(x) },
      { key: "to_inval", label: t("→Inval.", "→Inval."), width: "66px", num: true, fmt: (x) => signed(x) },
      { key: "days_to_horizon", label: t("Horiz.", "Horiz."), width: "64px", num: true, fmt: (x) => (x == null ? "—" : `${x} d`), cls: (x) => (x != null && x < 0 ? "down" : "") },
      { key: "rules", label: t("Alertas", "Alerts"), width: "62px", fmt: (r) => el("span", { class: "jr-rdots" },
          ...(["target", "inval"] as const).map((k) => r?.[k] ? el("i", { class: `jr-r-${r[k].state}`, title: `${k === "target" ? t("Alvo", "Target") : t("Invalidação", "Invalidation")}: ${pick(RULE, r[k].state)}` }) : null)),
        raw: (r) => [r.rules?.target?.state, r.rules?.inval?.state].filter(Boolean).join("/") },
      { key: "n_decisions", label: "Dec.", width: "42px", num: true },
    ];

    async function paint() {
      if (first) loading(v, t("teses locais + preços (brapi / COTAHIST)", "local theses + prices (brapi / COTAHIST)"));
      try {
        const d = await api(`/api/tese?${qs({ status, ticker: tk, side, q: text })}`, { signal: v.signal });
        syncChips(d.counts);
        const rows = d.theses as any[];
        if (!rows.some((r) => r.id === selected) && mode === "view" && selected !== pinned) selected = rows[0]?.id ?? 0;
        const up = (d.upcoming_catalysts as any[]).slice(0, 8);
        fill(L.list,
          up.length ? el("div", { class: "jr-up" }, el("span", { class: "cap jr-h" }, t("Próximos catalisadores", "Upcoming catalysts")),
            ...up.map((c) => el("button", { class: "jr-upc", title: `${c.title}`, onclick: () => { selected = c.thesis_id; mode = "view"; void paint(); } },
              el("b", {}, date(c.date)), ` ${c.ticker} · ${c.text}`, el("span", { class: "muted" }, ` (${daysTxt(c.days)})`)))) : null,
          rows.length ? markRows(table(rows, cols, { fit: true, sortable: true, onRow: (r) => { selected = r.id; mode = "view"; save("pbb.tese.sel", r.id); paintCard(); },
                                                     rowClass: (r) => (r.id === selected ? "jr-sel" : "") }))
            : el("div", { class: "empty" }, tk ? t(`Nenhuma tese para ${tk} neste filtro.`, `No thesis for ${tk} in this filter.`)
                                               : t("Nenhuma tese neste filtro — crie uma com '+ Nova tese'.", "No thesis in this filter — create one with '+ New thesis'.")),
          el("div", { class: "note" }, d.note));
        if (first) fill(v.body, L.root);
        first = false;
        v.setExport(() => tableExport("teses", rows, cols));
        v.status({ source: t("registro local + preços do SALT/W", "local records + SALT/W prices"),
                   base: `${rows.length} ${t("teses", "theses")}${tk ? ` · ${tk}` : ""}`, badge: "fresh", badgeText: t("local", "local") });
        paintCard();
      } catch (e) {
        if (first) showError(v, e);
        else toast(errMsg(e));
      }
    }

    async function paintCard() {
      if (mode === "new") return fill(L.card, thesisForm(null));
      if (!selected) return fill(L.card, el("div", { class: "empty" }, t("Selecione uma tese.", "Select a thesis.")));
      try {
        const c = await api(`/api/tese/${selected}`, { signal: v.signal });
        fill(L.card, mode === "edit" ? thesisForm(c) : thesisCard(c));
      } catch (e) {
        if ((e as Error)?.name !== "AbortError") fill(L.card, el("div", { class: "err" }, errMsg(e)));
      }
    }

    const act = async (body: Record<string, unknown>, okMsg?: string) => {
      try {
        const r = await post("/api/tese", body);
        for (const w of r.warnings ?? []) toast(w, 6000);
        if (okMsg) toast(okMsg);
        if (r.thesis?.id) selected = r.thesis.id;
        mode = "view";
        await paint();
      } catch (e) {
        toast(errMsg(e));
      }
    };

    function reviewSection(c: any): HTMLElement {
      const list = el("div", { class: "jr-pad" }, t("Carregando revisões…", "Loading reviews…"));
      const renderSources = (evs: any[], srcs: any[]): HTMLElement => {
        const items = [...(Array.isArray(evs) ? evs : []), ...(Array.isArray(srcs) ? srcs : [])];
        if (!items.length) return el("span", { class: "muted" }, "—");
        return el("ul", { class: "jr-src-list" }, ...items.map((item: any) => {
          const rawUrl = typeof item?.url === "string" && /^https?:\/\//i.test(item.url) ? item.url : null;
          const label = String(item?.title || item?.route || item?.source || (typeof item === "string" ? item : JSON.stringify(item)));
          const meta = [item?.kind, item?.source, item?.date || item?.asof].filter(Boolean).join(" · ");
          return el("li", {},
            rawUrl ? el("a", { href: rawUrl, target: "_blank", rel: "noopener noreferrer" }, label)
              : el("span", {}, label),
            meta ? el("span", { class: "muted" }, ` (${meta})`) : null);
        }));
      };
      const loadReviews = async () => {
        try {
          const result = await api(`/api/tese/${c.id}/reviews`, { signal: v.signal });
          const part = (title: string, value: unknown) => el("div", { class: "jr-pad" }, el("b", {}, title),
            el("pre", { style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" } }, typeof value === "string" ? value : JSON.stringify(value ?? [], null, 2)));
          list.replaceChildren(...(result.items?.length ? result.items.map((r: any) => {
            const hasChange = !!(r.proposed_change && typeof r.proposed_change === "object" && Object.keys(r.proposed_change).length);
            const apply = el("button", { class: "btn sm", disabled: !hasChange || r.status === "applied", onclick: async () => {
              apply.disabled = true;
              try { await post(`/api/tese/${c.id}/review/${encodeURIComponent(r.id)}/apply`, { confirm: true }); await paintCard(); }
              catch (e) { toast(errMsg(e)); apply.disabled = false; }
            } }, t("Aplicar revisão", "Apply review")) as HTMLButtonElement;
            return el("div", { class: "card jr-sec" }, el("div", { class: "card-h" }, dateTime(r.created_at), " ", el("span", { class: "badge" }, r.status)),
              part(t("Invalidação calculável", "Calculable invalidation"), r.calculable_invalidation),
              el("div", { class: "jr-pad" }, el("b", {}, t("Evidências textuais e fontes", "Textual evidence and sources")),
                renderSources(r.textual_evidence, r.sources)),
              part(t("Interpretação de IA — gerado por IA", "AI interpretation — AI generated"), r.ai_interpretation),
              part(t("Alteração proposta", "Proposed change"), hasChange ? r.proposed_change : t("Nenhuma alteração proposta.", "No change proposed.")),
              r.status !== "applied" && hasChange ? apply : null);
          }) : [el("span", { class: "muted" }, t("Nenhuma revisão salva.", "No saved reviews."))]));
        } catch (e) { if ((e as Error).name !== "AbortError") list.textContent = errMsg(e); }
      };
      void loadReviews();
      return el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Revisões", "Reviews"),
        el("button", { class: "btn sm", onclick: () => v.run(`ASK Revise a tese #${c.id}`) }, t("Revisar com ASK", "Review with ASK"))), list);
    }

    function thesisCard(c: any): HTMLElement {
      const kinds = c.side === "long" ? { target: "above", inval: "below" } : { target: "below", inval: "above" };
      const flags = (c.flags as string[]).map((f) => f === "alvo"
        ? el("div", { class: "jr-flag up" }, t("Preço no alvo ou além.", "Price at or beyond the target."),
            el("button", { class: "chip", onclick: () => act({ op: "status", id: c.id, status: "realizada" }) }, t("Marcar realizada", "Mark realised")))
        : f === "invalidacao"
        ? el("div", { class: "jr-flag down" }, t("Nível de invalidação rompido.", "Invalidation level breached."),
            el("button", { class: "chip", onclick: () => act({ op: "status", id: c.id, status: "invalidada" }) }, t("Marcar invalidada", "Mark invalidated")))
        : el("div", { class: "jr-flag warn" }, t("Horizonte vencido — revise a tese.", "Horizon passed — review the thesis.")));
      const closed = c.status !== "ativa";
      const cats = c.catalysts as any[];
      const catList = cats.length ? el("div", { class: "jr-cats" }, ...cats.map((k, i) => {
        const cb = el("input", { type: "checkbox", checked: k.done, title: t("Já ocorreu", "Happened") }) as HTMLInputElement;
        cb.addEventListener("change", () => {
          const next = cats.map((x, j) => ({ date: x.date, text: x.text, done: j === i ? cb.checked : x.done }));
          void act({ op: "update", id: c.id, thesis: { catalysts: next } });
        });
        return el("label", { class: `jr-cat ${k.done ? "done" : ""}` }, cb, el("b", {}, k.date ? date(k.date) : "—"), el("span", {}, k.text),
          el("span", { class: "muted" }, k.days != null && !k.done ? daysTxt(k.days) : ""));
      })) : el("div", { class: "muted jr-pad" }, t("Sem catalisadores.", "No catalysts."));
      const decs = c.decisions as any[];
      const decCols: Col<any>[] = [
        { key: "day", label: t("Data", "Date"), fmt: (x) => date(x) },
        { key: "action", label: t("Ação", "Action"), fmt: (x) => pick(ACTION, x) },
        { key: "size", label: t("Tamanho", "Size"), num: true, fmt: (x, r) => (x == null ? "—" : `${num(x, r.size_unit === "qty" ? 0 : 2)} ${pick(UNIT, r.size_unit)}`) },
        { key: "confidence", label: "Conf.", num: true },
        { key: "review_outcome", label: t("Revisão", "Review"), fmt: (x, r) => (r.reviewed_at ? `${pick(OUTCOME, x)}${r.review_grade ? ` · ${r.review_grade}/5` : ""}` : "—") },
      ];
      return el("div", { class: "jr-cardin" },
        el("div", { class: "jr-head" },
          el("a", { href: "#", class: "tkchip", title: t(`Carregar ${c.ticker} no grupo`, `Load ${c.ticker} into the group`),
                    onclick: (e: Event) => { e.preventDefault(); v.link(c.ticker); } }, c.ticker),
          el("h3", {}, c.title), sideBadge(c.side), statusBadge(c.status), dots(c.conviction), el("span", { class: "muted" }, `#${c.id}`)),
        ...flags,
        el("div", { class: "kpis sm jr-kpis" },
          kpi(t("Atual", "Now"), c.price_error ? "—" : num(c.last), c.price_error ? el("span", { class: "down" }, c.price_error) : `${date(c.last_date)}${c.price_source ? ` · ${c.price_source}` : ""}`),
          kpi(t("Entrada", "Entry"), num(c.entry_price), c.entry_date ? date(c.entry_date) : t("sem preço ao criar", "no price at creation")),
          kpi(closed ? t("P&L (saída)", "P&L (exit)") : t("P&L desde a criação", "P&L since creation"), signed(c.pnl),
              c.pnl_tr != null ? `${t("total", "total")} ${signed(c.pnl_tr)}` : null, sgnCls(c.pnl),
              t("Lado × (preço atual ou de saída ÷ entrada − 1); 'total' inclui proventos", "Side × (current or exit price ÷ entry − 1); 'total' includes proceeds")),
          kpi(t("Alvo", "Target"), num(c.target), c.to_target != null ? `${signed(c.to_target)} ${t("do atual", "from now")}` : null),
          kpi(t("Invalidação", "Invalidation"), num(c.inval_price), c.to_inval != null ? `${signed(c.to_inval)} ${t("do atual", "from now")}` : null),
          kpi(t("Horizonte", "Horizon"), c.horizon ? date(c.horizon) : "—", c.days_to_horizon != null ? daysTxt(c.days_to_horizon) : null, c.days_to_horizon != null && c.days_to_horizon < 0 ? "down" : ""),
          kpi(t("Aberta há", "Open for"), `${c.days_open} d`, c.closed_at ? `${t("encerrada", "closed")} ${date(c.closed_at)}` : `${t("desde", "since")} ${date(c.created_at)}`)),
        levelBar(c),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Alertas SALT ligados", "Linked SALT alerts"),
            el("a", { href: "#", class: "jr-link", onclick: (e: Event) => { e.preventDefault(); v.run(`SALT ${c.ticker}`); } }, t("abrir SALT", "open SALT"))),
          ruleRow("target", c.rules.target, c.target, kinds.target), ruleRow("inval", c.rules.inval, c.inval_price, kinds.inval),
          !c.target && !c.inval_price ? el("div", { class: "muted jr-pad" }, t("Sem níveis de preço — nenhum alerta.", "No price levels — no alerts.")) : null),
        c.inval_text ? el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Condição de invalidação", "Invalidation condition")), el("div", { class: "jr-pad" }, c.inval_text)) : null,
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Catalisadores", "Catalysts")), catList),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Tese", "Thesis")),
          c.body ? el("div", { class: "jr-md" }, md(c.body)) : el("div", { class: "muted jr-pad" }, t("Sem texto.", "No text."))),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t(`Decisões ligadas (${decs.length})`, `Linked decisions (${decs.length})`),
            el("a", { href: "#", class: "jr-link", onclick: (e: Event) => { e.preventDefault(); v.run(`DECI ${c.ticker} T${c.id} NOVA`); } }, t("+ decisão", "+ decision"))),
          decs.length ? table(decs, decCols, { onRow: (r) => v.run(`DECI ${r.id}`) }) : el("div", { class: "muted jr-pad" }, t("Nenhuma decisão ligada.", "No linked decision."))),
        reviewSection(c),
        el("div", { class: "jr-actions" },
          el("button", { class: "btn primary", onclick: () => { mode = "edit"; paintCard(); } }, t("Editar", "Edit")),
          ...(closed ? [el("button", { class: "btn", onclick: () => act({ op: "status", id: c.id, status: "ativa" }, t("Tese reativada", "Thesis reopened")) }, t("Reativar", "Reopen"))]
            : (["realizada", "invalidada", "encerrada"] as const).map((s) => el("button", { class: "btn", onclick: () => act({ op: "status", id: c.id, status: s }) },
                s === "encerrada" ? t("Encerrar", "Close") : t(`Marcar ${STATUS[s][0].toLowerCase()}`, `Mark ${STATUS[s][1].toLowerCase()}`)))),
          el("button", { class: "btn", onclick: () => {
            if (confirm(t(`Excluir a tese #${c.id}? As regras do SALT ligadas também são excluídas; as decisões ficam, sem o vínculo.`,
                          `Delete thesis #${c.id}? Its linked SALT rules are deleted too; decisions stay, unlinked.`))) void act({ op: "delete", id: c.id }, t("Tese excluída", "Thesis deleted"));
          } }, t("Excluir", "Delete"))),
        el("div", { class: "jr-foot muted" }, `${t("Criada", "Created")} ${dateTime(c.created_at)} · ${t("atualizada", "updated")} ${dateTime(c.updated_at)}`));
    }

    function thesisForm(c: any | null): HTMLElement {
      const tkIn = el("input", { value: c?.ticker ?? tk, placeholder: "PETR4", style: { width: "80px" } }) as HTMLInputElement;
      const titleIn = el("input", { value: c?.title ?? "", placeholder: t("ex.: Desconto excessivo vs pares", "e.g. Too cheap vs peers"), class: "wide" }) as HTMLInputElement;
      const sideIn = sel([["long", "Long"], ["short", "Short"]], c?.side ?? "long");
      const targetIn = numIn(c?.target, "20,00");
      const invalIn = numIn(c?.inval_price, "14,00");
      const horizonIn = el("input", { type: "date", value: c?.horizon ?? "" }) as HTMLInputElement;
      const convIn = sel([["", "—"], ...[1, 2, 3, 4, 5].map((n) => [String(n), `${n}`] as [string, string])], c?.conviction ? String(c.conviction) : "3", t("Convicção 1–5", "Conviction 1–5"));
      const alertsIn = el("input", { type: "checkbox", checked: c ? c.alerts : true }) as HTMLInputElement;
      const invalTxt = el("input", { value: c?.inval_text ?? "", class: "wide", placeholder: t("ex.: margem EBITDA < 30% por 2 trimestres", "e.g. EBITDA margin < 30% for 2 quarters") }) as HTMLInputElement;
      const body = el("textarea", { class: "field jr-ta", rows: 10, placeholder: t("# Por quê\n- ponto 1\n- **ponto 2**", "# Why\n- point 1\n- **point 2**") }) as HTMLTextAreaElement;
      body.value = c?.body ?? "";
      const catRows = el("div", { class: "jr-catrows" });
      const addCat = (k: any = {}) => {
        const d = el("input", { type: "date", value: k.date ?? "" }) as HTMLInputElement;
        const tx = el("input", { value: k.text ?? "", class: "wide", placeholder: t("ex.: resultado do 3T", "e.g. Q3 results") }) as HTMLInputElement;
        const done = el("input", { type: "checkbox", checked: !!k.done, title: t("Já ocorreu", "Happened") }) as HTMLInputElement;
        const row = el("div", { class: "jr-catrow form" }, d, tx, el("label", { class: "jr-inline" }, done, t("ocorreu", "happened")),
          el("button", { class: "chip", title: t("Remover", "Remove"), onclick: () => row.remove() }, "×"));
        (row as any).value = () => ({ date: d.value || null, text: tx.value.trim(), done: done.checked });
        catRows.append(row);
      };
      ((c?.catalysts as any[]) ?? []).forEach(addCat);
      if (!c) addCat();
      const saveIt = async () => {
        const thesis = {
          ticker: tkIn.value.trim().toUpperCase(), title: titleIn.value, side: sideIn.value, target: numOf(targetIn), inval_price: numOf(invalIn),
          horizon: horizonIn.value || null, conviction: convIn.value ? Number(convIn.value) : null, alerts: alertsIn.checked,
          inval_text: invalTxt.value, body: body.value,
          catalysts: [...catRows.children].map((r) => (r as any).value()).filter((k: any) => k.text || k.date),
        };
        await act(c ? { op: "update", id: c.id, thesis } : { op: "create", thesis }, c ? t("Tese salva", "Thesis saved") : t("Tese criada", "Thesis created"));
      };
      const kindsNote = () => sideIn.value === "long"
        ? t("Long: alerta quando cruzar acima do alvo e abaixo da invalidação.", "Long: alert when crossing above the target and below the invalidation.")
        : t("Short: alerta quando cruzar abaixo do alvo e acima da invalidação.", "Short: alert when crossing below the target and above the invalidation.");
      const note = el("div", { class: "muted jr-pad" }, kindsNote());
      sideIn.addEventListener("change", () => { note.textContent = kindsNote(); });
      return el("div", { class: "jr-cardin" },
        el("div", { class: "jr-head" }, el("h3", {}, c ? t(`Editar tese #${c.id}`, `Edit thesis #${c.id}`) : t("Nova tese", "New thesis"))),
        el("div", { class: "form" }, field("Ticker", "Ticker", tkIn), field("Título", "Title", titleIn, "jr-grow"), field("Lado", "Side", sideIn),
          field("Convicção", "Conviction", convIn)),
        el("div", { class: "form" }, field("Preço-alvo", "Target price", targetIn), field("Invalidação (preço)", "Invalidation (price)", invalIn),
          field("Horizonte", "Horizon", horizonIn), el("label", { class: "jr-inline" }, alertsIn, t("criar alertas no SALT", "create SALT alerts"))),
        note,
        el("div", { class: "form" }, field("Invalidação (condição em texto)", "Invalidation (text condition)", invalTxt, "jr-grow")),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Catalisadores", "Catalysts"),
          el("a", { href: "#", class: "jr-link", onclick: (e: Event) => { e.preventDefault(); addCat(); } }, t("+ catalisador", "+ catalyst"))), catRows),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Tese (markdown simples)", "Thesis (markdown-lite)")), body),
        el("div", { class: "jr-actions" },
          el("button", { class: "btn primary", onclick: saveIt }, c ? t("Salvar", "Save") : t("Criar tese", "Create thesis")),
          el("button", { class: "btn", onclick: () => { mode = "view"; paintCard(); } }, t("Cancelar", "Cancel"))));
    }

    await paint();
    if (mode === "new") (L.card.querySelector("input") as HTMLInputElement | null)?.focus();
    // prices and SALT states move: refresh the list and the open card every 2 min unless a form is open
    const timer = setInterval(() => { if (L.root.isConnected && mode === "view" && !busy(L.card)) void paint(); }, 120_000);
    v.onDispose(() => clearInterval(timer));
  },
});

// ================================================================== DECI

const DECI_HELP_PT = "Diário de decisões: data, ticker, ação (compra, venda, aumentar, reduzir, manter, não fazer), tamanho (ações, % da carteira ou R$), motivo, plano (preço de saída/alvo, stop, data de revisão, texto), tese ligada (TESE), transações do LEDGER ligadas, confiança 1–5, emoções e tags. Depois, a revisão: resultado (bom, ruim, neutro), o que deu certo e errado e nota 1–5; o movimento do preço desde a decisão é calculado sozinho e congelado na revisão. Preço na decisão: o informado, senão o da transação do LEDGER ligada, senão o fechamento do dia (mesmas barras do SALT/W). Movimento com sinal: compra/aumentar/manter esperam alta; venda/reduzir/não fazer esperam que o preço não suba. Estatísticas: taxa de acerto pela revisão (bom ÷ (bom + ruim)) e pelo preço (movimento com sinal > 0), movimento médio e nota média — por ação, por tag/emoção e por confiança — e decisões a revisar (data de revisão chegou). DECI PETR4 filtra o ticker; DECI T3 as decisões da tese #3; DECI 12 abre a decisão #12; DECI REVISAR as pendentes; DECI NOVA abre o formulário.";
const DECI_HELP_EN = "Decision journal: date, ticker, action (buy, sell, add, trim, hold, pass), size (shares, % of portfolio or R$), reason, plan (exit/target price, stop, review date, text), linked thesis (TESE), linked LEDGER transactions, confidence 1–5, emotions and tags. Later, the review: outcome (good, bad, neutral), what went right and wrong and a grade 1–5; the price move since the decision is computed automatically and frozen at review. Price at the decision: the one typed in, else the linked LEDGER transaction's, else that day's close (same bars as SALT/W). Signed move: buy/add/hold expect a rise; sell/trim/pass expect the price not to rise. Stats: hit rate by review (good ÷ (good + bad)) and by price (signed move > 0), average move and grade — by action, tag/emotion and confidence — and decisions due for review (review date reached). DECI PETR4 filters the ticker; DECI T3 the decisions of thesis #3; DECI 12 opens decision #12; DECI DUE the pending reviews; DECI NEW opens the form.";

register({
  name: "DECI",
  title: ["Diário de decisões", "Decision journal"],
  usage: "DECI [TICKER] [T<tese>] [id] [REVISAR] [NOVA]",
  examples: ["DECI", "DECI PETR4", "DECI REVISAR"],
  help: [DECI_HELP_PT, DECI_HELP_EN],
  async render(v) {
    const tails = v.ctx.tails;
    const tk = tails.find(isTk) ?? "";
    const thesisTail = Number((tails.find((x) => /^T\d+$/.test(x)) ?? "T0").slice(1)) || 0;
    let selected = Number(tails.find((x) => /^\d+$/.test(x)) ?? 0) || 0;
    let mode: "view" | "edit" | "new" | "review" = tails.some((x) => x === "NOVA" || x === "NEW") ? "new" : "view";
    let only = tails.some((x) => x === "REVISAR" || x === "DUE") ? "due" : load<string>("pbb.deci.only", "");
    let action = "";
    let text = "";
    const L = splitLayout("jr-deci");
    const statsBox = el("div", { class: "jr-stats" });
    let first = true;
    let meta: any = { emotions: [], tags: [], actions: Object.keys(ACTION) };

    const onlyChips = el("span", { class: "chips" });
    const actSel = sel([["", t("Todas as ações", "All actions")], ...Object.keys(ACTION).map((k) => [k, pick(ACTION, k)] as [string, string])], "", t("Ação", "Action"));
    actSel.classList.add("dark-select");
    actSel.addEventListener("change", () => { action = actSel.value; void paint(); });
    const search = el("input", { class: "field jr-search", placeholder: t("buscar (motivo, plano, revisão) ou #tag", "search (reason, plan, review) or #tag") }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") { text = search.value.trim(); void paint(); } });
    v.tool.replaceChildren(onlyChips, actSel, search,
      el("button", { class: "btn primary", onclick: () => { mode = "new"; paintCard(); } }, t("+ Nova decisão", "+ New decision")));

    const syncChips = (due: number) => onlyChips.replaceChildren(...[["", "Todas", "All"], ["due", `A revisar ${due}`, `Due ${due}`],
      ["open", "Abertas", "Open"], ["reviewed", "Revisadas", "Reviewed"]].map(([k, pt, en]) =>
      el("button", { class: `chip ${only === k ? "on" : ""}`, onclick: () => { only = k; save("pbb.deci.only", k); void paint(); } }, t(pt, en))));

    const cols: Col<any>[] = [
      { key: "day", label: t("Data", "Date"), width: "78px", fmt: (x) => date(x) },
      { key: "ticker", label: "Ticker", width: "66px" },
      { key: "action", label: t("Ação", "Action"), width: "78px", fmt: (x) => badge(`jr-a-${x}`, pick(ACTION, x)), raw: (r) => r.action },
      { key: "size", label: t("Tam.", "Size"), width: "78px", num: true, fmt: (x, r) => (x == null ? "—" : `${num(x, r.size_unit === "qty" ? 0 : 1)}${r.size_unit === "pct" ? "%" : r.size_unit === "brl" ? "" : ""}`),
        title: (r) => (r.size == null ? undefined : `${r.size} ${pick(UNIT, r.size_unit)}`) },
      { key: "price", label: t("Preço", "Price"), width: "64px", num: true, fmt: (x) => num(x), title: (r) => (r.price ? `${r.price_basis ?? ""} · ${date(r.price_day)}` : undefined) },
      { key: "signed", label: t("Mov.±", "Move±"), width: "64px", num: true, fmt: (x) => signed(x), cls: (x) => sgnCls(x),
        headTitle: t("Movimento desde a decisão com o sinal da ação (+ = a favor)", "Move since the decision, signed by the action (+ = in favour)"),
        title: (r) => (r.price_error ? r.price_error : r.move != null ? `${t("preço", "price")} ${signed(r.move)} · ${t("total", "total")} ${signed(r.move_tr)} · ${t("último", "last")} ${num(r.last)}` : undefined) },
      { key: "confidence", label: "Conf.", width: "46px", num: true },
      { key: "tags", label: "Tags", fmt: (x, r) => el("span", {}, ...(r.emotions as string[]).map((e) => el("span", { class: "jr-tag jr-emo" }, e)), ...(x as string[]).map((g) => el("span", { class: "jr-tag" }, `#${g}`))),
        raw: (r) => [...r.emotions, ...r.tags].join(" ") },
      { key: "review", label: t("Revisão", "Review"), width: "92px", fmt: (x, r) => (x ? badge(`jr-o-${x.outcome}`, `${pick(OUTCOME, x.outcome)}${x.grade ? ` ${x.grade}/5` : ""}`)
          : r.due ? badge("jr-due", t("revisar", "due"), `${t("Revisão em", "Review on")} ${date(r.review_date)}`) : r.review_date ? el("span", { class: "muted" }, date(r.review_date)) : "—"),
        raw: (r) => (r.review ? r.review.outcome : r.due ? "due" : "") },
    ];

    async function paint() {
      if (first) loading(v, t("decisões locais + preços (brapi / COTAHIST)", "local decisions + prices (brapi / COTAHIST)"));
      try {
        const tag = text.startsWith("#") ? text.slice(1) : "";
        const d = await api(`/api/deci?${qs({ ticker: tk, thesis: thesisTail || undefined, action, only, tag, q: tag ? "" : text })}`, { signal: v.signal });
        meta = d;
        const rows = d.decisions as any[];
        syncChips(d.stats.overall.due);
        if (!selected && rows.length && mode === "view") selected = rows[0].id;
        paintStats(d.stats);
        fill(L.list, statsBox,
          rows.length ? markRows(table(rows, cols, { fit: true, sortable: true, rowClass: (r) => (r.id === selected ? "jr-sel" : ""),
                                                     onRow: (r) => { selected = r.id; mode = "view"; paintCard(); } }))
            : el("div", { class: "empty" }, only === "due" ? t("Nenhuma decisão a revisar.", "No decision due for review.")
                                                           : t("Nenhuma decisão neste filtro — registre uma com '+ Nova decisão'.", "No decision in this filter — log one with '+ New decision'.")),
          el("div", { class: "note" }, d.note));
        if (first) fill(v.body, L.root);
        first = false;
        v.setExport(() => tableExport("decisoes", rows, cols));
        v.status({ source: t("registro local + preços do SALT/W", "local records + SALT/W prices"),
                   base: `${rows.length} ${t("decisões", "decisions")}${tk ? ` · ${tk}` : ""}${thesisTail ? ` · TESE #${thesisTail}` : ""}`,
                   badge: d.stats.overall.due ? "stale" : "fresh",
                   badgeText: d.stats.overall.due ? t(`${d.stats.overall.due} a revisar`, `${d.stats.overall.due} due`) : t("em dia", "up to date") });
        paintCard();
      } catch (e) {
        if (first) showError(v, e);
        else toast(errMsg(e));
      }
    }

    function paintStats(s: any) {
      const o = s.overall;
      const g = (): Col<any>[] => [
        { key: "n", label: "n", num: true },
        { key: "hit_rate", label: t("Acerto rev.", "Hit (rev.)"), num: true, fmt: (v: number | null, r: any) => (v == null ? "—" : `${pct(v, 0)} (${r.good}/${r.good + r.bad})`) },
        { key: "price_hit_rate", label: t("Acerto preço", "Hit (price)"), num: true, fmt: (v: number | null) => pct(v, 0) },
        { key: "avg_move", label: t("Mov. médio", "Avg move"), num: true, fmt: (v: number | null) => signed(v), cls: (v: number | null) => sgnCls(v) },
        { key: "avg_grade", label: t("Nota", "Grade"), num: true, fmt: (v: number | null) => num(v, 1) },
      ];
      const mini = (title: string, rows: any[], c: Col<any>[]) => rows.length ? el("div", { class: "card jr-mini" }, el("div", { class: "card-h jr-h" }, title), table(rows, c)) : null;
      fill(statsBox,
        el("div", { class: "kpis sm jr-kpis" },
          kpi(t("Decisões", "Decisions"), String(o.n), `${o.reviewed} ${t("revisadas", "reviewed")}`),
          kpi(t("A revisar", "Due"), String(o.due), null, o.due ? "warn" : ""),
          kpi(t("Acerto (revisão)", "Hit rate (review)"), pct(o.hit_rate, 0), o.good + o.bad ? `${o.good} ${t("bons", "good")} · ${o.bad} ${t("ruins", "bad")}` : t("sem revisões", "no reviews"),
              "", t("bom ÷ (bom + ruim); neutro fica de fora", "good ÷ (good + bad); neutral left out")),
          kpi(t("Acerto (preço)", "Hit rate (price)"), pct(o.price_hit_rate, 0), `${o.price_n} ${t("com preço", "with price")}`, "",
              t("Movimento com sinal > 0 (congelado na revisão, senão o atual)", "Signed move > 0 (frozen at review, else current)")),
          kpi(t("Mov. médio ±", "Avg move ±"), signed(o.avg_move), `${t("mediana", "median")} ${signed(o.median_move)}`, sgnCls(o.avg_move)),
          kpi(t("Nota média", "Avg grade"), num(o.avg_grade, 1), o.avg_confidence != null ? `${t("confiança média", "avg confidence")} ${num(o.avg_confidence, 1)}` : null)),
        o.n ? el("div", { class: "jr-minis" },
          mini(t("Por ação", "By action"), s.by_action, [{ key: "action", label: t("Ação", "Action"), fmt: (x: string) => pick(ACTION, x) }, ...g()]),
          mini(t("Por tag / emoção", "By tag / emotion"), s.by_tag.slice(0, 12), [
            { key: "label", label: "Tag", fmt: (x: string, r: any) => el("span", { class: `jr-tag ${r.kind === "emoção" ? "jr-emo" : ""}` }, r.kind === "tag" ? `#${x}` : x) }, ...g()]),
          mini(t("Por confiança", "By confidence"), s.by_confidence, [
            { key: "confidence", label: "Conf.", num: true }, ...g()])) : null);
    }

    async function paintCard() {
      if (mode === "new") {
        return fill(L.card, decisionForm(null, { ticker: tk, thesis_id: thesisTail || null }));
      }
      if (!selected) return fill(L.card, el("div", { class: "empty" }, t("Selecione uma decisão.", "Select a decision.")));
      try {
        const d = await api(`/api/deci/${selected}`, { signal: v.signal });
        fill(L.card, mode === "edit" ? decisionForm(d, d) : decisionCard(d));
      } catch (e) {
        if ((e as Error)?.name !== "AbortError") fill(L.card, el("div", { class: "err" }, errMsg(e)));
      }
    }

    const act = async (body: Record<string, unknown>, okMsg?: string) => {
      try {
        const r = await post("/api/deci", body);
        if (okMsg) toast(okMsg);
        if (r.decision?.id) selected = r.decision.id;
        if (r.deleted) selected = 0;
        mode = "view";
        await paint();
      } catch (e) {
        toast(errMsg(e));
      }
    };

    function decisionCard(d: any): HTMLElement {
      const rv = d.review;
      const ledCols: Col<any>[] = [
        { key: "id", label: "#", num: true }, { key: "trade_date", label: t("Data", "Date"), fmt: (x) => date(x) }, { key: "kind", label: t("Tipo", "Kind") },
        { key: "qty", label: t("Qtd.", "Qty"), num: true, fmt: (x) => num(x, 0) }, { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => num(x) },
        { key: "account", label: t("Conta", "Account") },
      ];
      const reviewForm = () => {
        const outIn = sel(Object.keys(OUTCOME).map((k) => [k, pick(OUTCOME, k)] as [string, string]), rv?.outcome ?? (d.signed != null ? (d.signed > 0 ? "bom" : "ruim") : "neutro"));
        const gradeIn = sel([["", "—"], ...[1, 2, 3, 4, 5].map((n) => [String(n), `${n}`] as [string, string])], rv?.grade ? String(rv.grade) : "");
        const right = el("textarea", { class: "field jr-ta", rows: 3, placeholder: t("o que deu certo", "what went right") }) as HTMLTextAreaElement;
        const wrong = el("textarea", { class: "field jr-ta", rows: 3, placeholder: t("o que deu errado", "what went wrong") }) as HTMLTextAreaElement;
        right.value = rv?.right ?? "";
        wrong.value = rv?.wrong ?? "";
        return el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, rv ? t("Editar revisão", "Edit review") : t("Revisão", "Review")),
          el("div", { class: "form" }, field("Resultado", "Outcome", outIn), field("Nota 1–5", "Grade 1–5", gradeIn),
            el("span", { class: "muted" }, d.signed != null ? t(`Movimento com sinal até agora: ${signed(d.signed)}`, `Signed move so far: ${signed(d.signed)}`) : "")),
          el("div", { class: "jr-two" }, right, wrong),
          el("div", { class: "jr-actions" },
            el("button", { class: "btn primary", onclick: () => act({ op: "review", id: d.id, review: { outcome: outIn.value, grade: gradeIn.value ? Number(gradeIn.value) : null, right: right.value, wrong: wrong.value } },
              t("Revisão salva", "Review saved")) }, t("Salvar revisão", "Save review")),
            rv ? el("button", { class: "btn", onclick: () => { mode = "view"; paintCard(); } }, t("Cancelar", "Cancel")) : null));
      };
      return el("div", { class: "jr-cardin" },
        el("div", { class: "jr-head" },
          el("a", { href: "#", class: "tkchip", onclick: (e: Event) => { e.preventDefault(); v.link(d.ticker); } }, d.ticker),
          el("h3", {}, `${pick(ACTION, d.action)}${d.size != null ? ` · ${num(d.size, d.size_unit === "qty" ? 0 : 2)} ${pick(UNIT, d.size_unit)}` : ""}`),
          el("span", { class: "muted" }, `${date(d.day)} · #${d.id}`), dots(d.confidence)),
        d.due ? el("div", { class: "jr-flag warn" }, t(`Revisão prevista para ${date(d.review_date)}.`, `Review due on ${date(d.review_date)}.`)) : null,
        d.stop_hit ? el("div", { class: "jr-flag down" }, t(`Preço além do stop do plano (${num(d.plan_stop)}).`, `Price beyond the plan's stop (${num(d.plan_stop)}).`)) : null,
        d.exit_hit ? el("div", { class: "jr-flag up" }, t(`Preço chegou à saída do plano (${num(d.plan_exit)}).`, `Price reached the plan's exit (${num(d.plan_exit)}).`)) : null,
        el("div", { class: "kpis sm jr-kpis" },
          kpi(t("Preço na decisão", "Price at decision"), num(d.price), d.price ? `${d.price_basis ?? ""} · ${date(d.price_day)}` : t("sem preço", "no price")),
          kpi(t("Atual", "Now"), d.price_error ? "—" : num(d.last), d.price_error ? el("span", { class: "down" }, d.price_error) : `${date(d.last_date)}${d.price_source ? ` · ${d.price_source}` : ""}`),
          kpi(t("Movimento", "Move"), signed(d.move), d.move_tr != null ? `${t("total", "total")} ${signed(d.move_tr)}` : null, sgnCls(d.move)),
          kpi(t("Com sinal", "Signed"), signed(d.signed), d.direction > 0 ? t("esperava alta", "expected a rise") : t("esperava não subir", "expected no rise"), sgnCls(d.signed)),
          kpi(t("Desde", "Since"), `${d.days_since} d`, null)),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Motivo", "Reason")), el("div", { class: "jr-md" }, md(d.reason))),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Plano", "Plan")),
          el("div", { class: "jr-pairs" },
            el("span", {}, t("Saída/alvo", "Exit/target")), el("b", {}, num(d.plan_exit)),
            el("span", {}, "Stop"), el("b", {}, num(d.plan_stop)),
            el("span", {}, t("Revisar em", "Review on")), el("b", {}, d.review_date ? date(d.review_date) : "—")),
          d.plan ? el("div", { class: "jr-md" }, md(d.plan)) : null),
        (d.emotions.length || d.tags.length) ? el("div", { class: "card jr-sec jr-pad" },
          ...d.emotions.map((e: string) => el("span", { class: "jr-tag jr-emo" }, e)), ...d.tags.map((g: string) => el("span", { class: "jr-tag" }, `#${g}`))) : null,
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Tese ligada", "Linked thesis")),
          d.thesis ? el("a", { href: "#", class: "jr-link jr-pad", onclick: (e: Event) => { e.preventDefault(); v.run(`TESE ${d.thesis.id}`); } },
            `#${d.thesis.id} ${d.thesis.ticker} · ${d.thesis.title} (${pick(STATUS, d.thesis.status)})`) : el("div", { class: "muted jr-pad" }, "—")),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t(`Transações do LEDGER (${d.ledger.length})`, `LEDGER transactions (${d.ledger.length})`)),
          d.ledger.length ? table(d.ledger, ledCols) : el("div", { class: "muted jr-pad" }, "—")),
        rv && mode !== "review" ? el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Revisão", "Review"),
            el("a", { href: "#", class: "jr-link", onclick: (e: Event) => { e.preventDefault(); mode = "review"; paintCard(); } }, t("editar", "edit"))),
          el("div", { class: "jr-pairs" },
            el("span", {}, t("Resultado", "Outcome")), el("b", {}, badge(`jr-o-${rv.outcome}`, pick(OUTCOME, rv.outcome))),
            el("span", {}, t("Nota", "Grade")), el("b", {}, rv.grade ? `${rv.grade}/5` : "—"),
            el("span", {}, t("Mov. na revisão", "Move at review")), el("b", { class: sgnCls(rv.move == null ? null : d.direction * rv.move) }, rv.move == null ? "—" : signed(d.direction * rv.move)),
            el("span", {}, t("Revisada em", "Reviewed on")), el("b", {}, dateTime(rv.at))),
          rv.right ? el("div", { class: "jr-pad" }, el("b", { class: "up" }, t("Certo: ", "Right: ")), rv.right) : null,
          rv.wrong ? el("div", { class: "jr-pad" }, el("b", { class: "down" }, t("Errado: ", "Wrong: ")), rv.wrong) : null) : reviewForm(),
        el("div", { class: "jr-actions" },
          el("button", { class: "btn primary", onclick: () => { mode = "edit"; paintCard(); } }, t("Editar", "Edit")),
          el("button", { class: "btn", onclick: () => { if (confirm(t(`Excluir a decisão #${d.id}?`, `Delete decision #${d.id}?`))) void act({ op: "delete", id: d.id }, t("Decisão excluída", "Decision deleted")); } }, t("Excluir", "Delete"))),
        el("div", { class: "jr-foot muted" }, `${t("Criada", "Created")} ${dateTime(d.created_at)} · ${t("atualizada", "updated")} ${dateTime(d.updated_at)}`));
    }

    function decisionForm(d: any | null, init: any): HTMLElement {
      const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10); // local day
      const dayIn = el("input", { type: "date", value: d?.day ?? today }) as HTMLInputElement;
      const tkIn = el("input", { value: init.ticker ?? "", placeholder: "PETR4", style: { width: "80px" } }) as HTMLInputElement;
      const actIn = sel(Object.keys(ACTION).map((k) => [k, pick(ACTION, k)] as [string, string]), d?.action ?? "compra");
      const sizeIn = numIn(d?.size);
      const unitIn = sel(Object.keys(UNIT).map((k) => [k, pick(UNIT, k)] as [string, string]), d?.size_unit ?? "qty");
      const priceIn = numIn(d && d.price_basis === "manual" ? d.price : null, t("auto", "auto"));
      priceIn.title = t("Vazio = preço da transação do LEDGER ligada, senão o fechamento do dia", "Empty = linked LEDGER transaction's price, else that day's close");
      const confIn = sel([["", "—"], ...[1, 2, 3, 4, 5].map((n) => [String(n), `${n}`] as [string, string])], d?.confidence ? String(d.confidence) : "3", t("Confiança 1–5", "Confidence 1–5"));
      const reason = el("textarea", { class: "field jr-ta", rows: 4, placeholder: t("por que agora? o que você sabe que o mercado não precifica?", "why now? what do you know the market does not price?") }) as HTMLTextAreaElement;
      reason.value = d?.reason ?? "";
      const exitIn = numIn(d?.plan_exit), stopIn = numIn(d?.plan_stop);
      const revIn = el("input", { type: "date", value: d?.review_date ?? "" }) as HTMLInputElement;
      const plan = el("textarea", { class: "field jr-ta", rows: 2, placeholder: t("plano: quando sair, quando aumentar, o que mudaria a decisão", "plan: when to exit, when to add, what would change the decision") }) as HTMLTextAreaElement;
      plan.value = d?.plan ?? "";
      const thesisIn = el("select", { title: t("Tese ligada", "Linked thesis") }) as HTMLSelectElement;
      const ledgerBox = el("div", { class: "jr-ledger" });
      const chosenLedger = new Set<number>((d?.ledger_ids as number[]) ?? []);
      const emoSet = new Set<string>((d?.emotions as string[]) ?? []);
      const emoBox = el("div", { class: "chips jr-emos" });
      const paintEmos = () => emoBox.replaceChildren(...[...new Set([...(meta.emotions as string[]), ...emoSet])].map((e) =>
        el("button", { class: `chip ${emoSet.has(e) ? "on" : ""}`, onclick: () => { emoSet.has(e) ? emoSet.delete(e) : emoSet.add(e); paintEmos(); } }, e)));
      paintEmos();
      const tagsIn = el("input", { value: ((d?.tags as string[]) ?? []).join(", "), class: "wide", placeholder: t("ex.: dividendos, valor, momento", "e.g. dividends, value, momentum"),
                                   list: "jr-tags-dl" }) as HTMLInputElement;
      const dl = el("datalist", { id: "jr-tags-dl" }, ...(meta.tags as string[]).map((g) => el("option", { value: g })));
      let loadSeq = 0;
      const loadLinks = async () => {
        const tkv = tkIn.value.trim().toUpperCase();
        const my = ++loadSeq;
        const want = d?.thesis_id ?? init.thesis_id ?? null;
        try {
          const [th, lg] = await Promise.all([
            api(`/api/tese?${qs({ ticker: tkv, prices: 0 })}`, { signal: v.signal }),
            api(`/api/deci/ledger?${qs({ ticker: tkv, limit: 100 })}`, { signal: v.signal }),
          ]);
          if (my !== loadSeq) return;
          const cur = thesisIn.value || (want ? String(want) : "");
          thesisIn.replaceChildren(el("option", { value: "" }, t("— sem tese —", "— no thesis —")),
            ...(th.theses as any[]).map((x) => el("option", { value: String(x.id), selected: String(x.id) === cur }, `#${x.id} ${x.ticker} · ${x.title} (${pick(STATUS, x.status)})`)));
          const ents = lg.entries as any[];
          ledgerBox.replaceChildren(...(ents.length ? ents.map((e) => {
            const cb = el("input", { type: "checkbox", checked: chosenLedger.has(e.id) }) as HTMLInputElement;
            cb.addEventListener("change", () => { cb.checked ? chosenLedger.add(e.id) : chosenLedger.delete(e.id); });
            return el("label", { class: "jr-inline" }, cb, `#${e.id} ${date(e.trade_date)} ${e.kind} ${e.ticker ?? ""} ${e.qty ? num(e.qty, 0) : ""}${e.price ? ` × ${num(e.price)}` : ""} · ${e.account}`);
          }) : [el("span", { class: "muted" }, tkv ? t(`Nenhuma transação de ${tkv} no LEDGER.`, `No ${tkv} transaction in the LEDGER.`) : t("Informe o ticker para listar o LEDGER.", "Type the ticker to list the LEDGER."))]));
        } catch (e) {
          if ((e as Error)?.name !== "AbortError") ledgerBox.replaceChildren(el("span", { class: "down" }, errMsg(e)));
        }
      };
      tkIn.addEventListener("change", () => void loadLinks());
      void loadLinks();
      const saveIt = () => {
        const decision = {
          day: dayIn.value, ticker: tkIn.value.trim().toUpperCase(), action: actIn.value, size: numOf(sizeIn), size_unit: unitIn.value,
          price: numOf(priceIn), confidence: confIn.value ? Number(confIn.value) : null, reason: reason.value, plan: plan.value,
          plan_exit: numOf(exitIn), plan_stop: numOf(stopIn), review_date: revIn.value || null,
          thesis_id: thesisIn.value ? Number(thesisIn.value) : null, ledger_ids: [...chosenLedger],
          emotions: [...emoSet], tags: tagsIn.value,
        };
        return act(d ? { op: "update", id: d.id, decision } : { op: "create", decision }, d ? t("Decisão salva", "Decision saved") : t("Decisão registrada", "Decision logged"));
      };
      return el("div", { class: "jr-cardin" }, dl,
        el("div", { class: "jr-head" }, el("h3", {}, d ? t(`Editar decisão #${d.id}`, `Edit decision #${d.id}`) : t("Nova decisão", "New decision"))),
        el("div", { class: "form" }, field("Data", "Date", dayIn), field("Ticker", "Ticker", tkIn), field("Ação", "Action", actIn),
          field("Tamanho", "Size", sizeIn), field("Unidade", "Unit", unitIn), field("Preço", "Price", priceIn), field("Confiança", "Confidence", confIn)),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Motivo", "Reason")), reason),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Plano", "Plan")),
          el("div", { class: "form" }, field("Saída/alvo", "Exit/target", exitIn), field("Stop", "Stop", stopIn), field("Revisar em", "Review on", revIn)), plan),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Emoções", "Emotions")), emoBox,
          el("div", { class: "form" }, field("Tags (vírgula)", "Tags (comma)", tagsIn, "jr-grow"))),
        el("div", { class: "card jr-sec" }, el("div", { class: "card-h jr-h" }, t("Tese e LEDGER", "Thesis and LEDGER")),
          el("div", { class: "form" }, field("Tese ligada", "Linked thesis", thesisIn, "jr-grow")), ledgerBox),
        el("div", { class: "jr-actions" },
          el("button", { class: "btn primary", onclick: saveIt }, d ? t("Salvar", "Save") : t("Registrar decisão", "Log decision")),
          el("button", { class: "btn", onclick: () => { mode = "view"; paintCard(); } }, t("Cancelar", "Cancel"))));
    }

    await paint();
    if (mode === "new") (L.card.querySelector("input[type=date]") as HTMLInputElement | null)?.focus();
    // the unreviewed card carries the review form: never refresh over text being typed
    const timer = setInterval(() => { if (L.root.isConnected && mode === "view" && !busy(L.card)) void paint(); }, 120_000);
    v.onDispose(() => clearInterval(timer));
  },
});
