// HOME — the start-of-day screen, the first workspace when the app opens: a "Needs attention" list (PBB-13/14: the worker's
// deterministic priority list — rules, weights and reasons shown as they are, no model call — with Open source / Why
// relevant / Investigate / Mark reviewed per row; a reviewed row comes back when a new reason changes its reason_sig) and
// four cards (portfolio P&L from the ledger, alerts
// fired since the app was last seen, today's calendar and the week's earnings for the W lists and holdings, the top-ranked
// news) and an optional AI summary. Worker: home.py, GET /api/home?sections=… — one route, four independent sections, so
// each card fills in on its own and a source that is down only marks its own card. Every missing-data case (no ledger, no
// prices, no watch list, nothing new, no key) is a small message card with the action that fixes it; nothing shows
// undefined / NaN (the worker sends null, the formatters print "—").
// The AI summary is a button, off by default: nothing calls the model until it is pressed, and then it goes through ASK
// (askAboutPanel): ASK opens with this panel attached and asks for the summary, under its own consent, budget and
// personal-data opt-in (HOME is a personal panel: without "Allow portfolio access" ASK says it cannot see it).
import { marketNews } from "./marketnews";
import "./home.css";
import "./news.css";
import { api, qs } from "../api";
import { register } from "../command";
import { num, pct, signClass, t } from "../format";
import { clearReviewed, isReviewed, markReviewed, markSeen, sinceSeen } from "../homeseen";
import { needsKeyCard } from "../needskey";
import { settings } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import { watchSet } from "./alerts";
import { openCommand } from "./embed";
import { newsPrefs, relBars } from "./newsai";
import { portTodayCard } from "./portview";

/** One section of the worker's answer: state ok | empty | error, a reason code for empty / error, and the section's fields. */
type Sec = { state: "ok" | "empty" | "error"; reason?: string | null; error?: string; [k: string]: any };
type Piece = Node | null;

const REFRESH_MS = 5 * 60_000;
const locale = () => (settings.lang === "en" ? "en-US" : "pt-BR");
const errText = (e: unknown) => String((e as Error)?.message ?? e);

// ------------------------------------------------------------------------------------------------ formatting

/** "R$ 1.234" / "+R$ 1.234" / "−R$ 1.234"; "—" when there is no number. */
function brl(v: number | null | undefined, opts: { sign?: boolean; digits?: number } = {}): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const s = v < 0 ? "−" : opts.sign && v > 0 ? "+" : "";
  return `${s}R$ ${num(Math.abs(v), opts.digits ?? 0)}`;
}
/** "+1,25%" (a ratio in, signed out). */
const spct = (x: number | null | undefined, d = 2): string => (x == null || !Number.isFinite(x) ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const dayOf = (d: Date): string => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(d);
const localToday = (): string => dayOf(new Date());

/** "14:32" for today, "16/11 21:40" for another day, in the display time zone. */
function when(iso: string | null | undefined): string {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return "—";
  const hm = new Intl.DateTimeFormat(locale(), { timeZone: settings.tz, hour: "2-digit", minute: "2-digit" }).format(d);
  if (dayOf(d) === localToday()) return hm;
  return `${new Intl.DateTimeFormat(locale(), { timeZone: settings.tz, day: "2-digit", month: "2-digit" }).format(d)} ${hm}`;
}
const clock = (iso: string | null | undefined): string => when(iso).slice(-5);

/** "Hoje" / "Amanhã" / "17/11" for a YYYY-MM-DD date and its distance in days from the worker's today. */
const dayLabel = (iso: string, days: number): string => (days === 0 ? t("Hoje", "Today") : days === 1 ? t("Amanhã", "Tomorrow") : `${iso.slice(8, 10)}/${iso.slice(5, 7)}`);
const shortDate = (iso: string | null | undefined): string => (iso && /^\d{4}-\d{2}-\d{2}/.test(iso) ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : "—");

function greeting(): string {
  const h = Number(new Intl.DateTimeFormat("en-GB", { timeZone: settings.tz, hour: "2-digit", hourCycle: "h23" }).format(new Date()));
  return h < 12 ? t("Bom dia", "Good morning") : h < 18 ? t("Boa tarde", "Good afternoon") : t("Boa noite", "Good evening");
}

const list = (xs: string[], n = 5): string => xs.slice(0, n).join(", ") + (xs.length > n ? ` +${xs.length - n}` : "");

// ------------------------------------------------------------------------------------------------ small pieces

const skeleton = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));

/** The small message card of an empty / needs-data case: one sentence and the actions that fix it. */
function message(text: string, actions: (HTMLElement | null)[] = []): HTMLElement {
  const acts = actions.filter((a): a is HTMLElement => !!a);
  return el("div", { class: "empty home-empty", role: "status" }, el("p", {}, text), acts.length ? el("div", { class: "home-actions" }, ...acts) : null);
}
const quiet = (text: string): HTMLElement => el("p", { class: "home-foot cap" }, text);
const warnRow = (text: string, action: HTMLElement | null): HTMLElement => el("div", { class: "note warn home-warn" }, el("span", {}, text), action);
const sect = (title: string, ...right: Piece[]): HTMLElement => el("div", { class: "sect home-sect" }, el("span", {}, title), ...right);
/** A list row: one real button (keyboard and screen readers), so a row never needs role / tabindex tricks. */
const item = (onclick: () => void, title: string | undefined, ...parts: Piece[]): HTMLElement =>
  el("li", {}, el("button", { type: "button", class: "home-item", title, onclick }, ...parts));
const kpi = (label: string, value: string, foot: string, cls = ""): HTMLElement =>
  el("div", { class: "kpi sm" }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}`.trim() }, value), el("div", { class: "kpi-f", title: foot }, foot));

// ------------------------------------------------------------------------------------------------ the screen

register({
  name: "HOME",
  title: ["Início do dia", "Start of day"],
  usage: "HOME",
  examples: ["HOME"],
  help: [
    "Tela de início do dia, aberta ao iniciar o app (Ajustes → Workspace: abrir no último workspace). No topo, Requer atenção: uma lista de prioridade feita por regras fixas, sem IA (documentos não lidos do ALRT, gatilhos do SALT, resultados em até 7 dias, teses no nível de invalidação ou sem revisão, histórias em vários veículos sobre seus papéis), com os motivos e pesos de cada item; por linha, Abrir origem, Por que relevante (a conta da pontuação), Investigar (abre o ASK com a pergunta, só no clique) e Marcar como revisado (o item some até surgir um motivo novo; Revisados mostra e desmarca). Depois, quatro cartões: P&L da carteira a partir do LEDGER (valor de mercado, resultado da última sessão, não realizado, realizado e proventos, maiores posições; os preços são os que o terminal já tem — Atualizar preços busca os que faltam); alertas disparados desde a última vez que o app esteve aberto (fatos relevantes e 8-K do ALRT, regras do SALT; Marcar como visto zera a lista); agenda de hoje (eventos econômicos oficiais BR/EUA) e resultados dos próximos 7 dias dos papéis das listas W e da carteira; e as principais notícias das últimas 24 h, ordenadas pela nota de IA já guardada (sem nota: alertas, seus papéis e número de veículos). Cada cartão carrega por conta própria e mostra um aviso curto quando não há dados ou falta uma chave. O botão Resumo com IA, desligado por padrão, abre o ASK com este painel anexado e pede o resumo: nada é enviado antes do clique, e o ASK só lê P&L, alertas e listas se 'Permitir acesso à carteira' estiver ligado em ASK → Ajustes.",
    "Start-of-day screen, opened when the app starts (Settings → Workspace: open on the last workspace). At the top, Needs attention: a priority list built by fixed rules, no AI (unread ALRT filings, SALT triggers, earnings within 7 days, theses at their invalidation level or not reviewed, stories in several outlets about your names), with each item's reasons and weights; per row, Open source, Why relevant (how the score adds up), Investigate (opens ASK with the question, only on the click) and Mark reviewed (the item hides until a new reason appears; Reviewed shows and unmarks them). Then four cards: portfolio P&L from the LEDGER (market value, the last session's move, unrealized, realized and income, the largest positions; prices are the ones the terminal already holds — Refresh prices fetches the missing ones); alerts fired since the app was last open (ALRT material facts and 8-Ks, SALT rules; Mark as seen clears the list); today's calendar (official BR/US economic events) and the next 7 days of earnings for the securities in your W lists and holdings; and the top news of the last 24 h, ordered by the AI relevance ratings already stored (unrated: alerts, your names and outlet count). Each card loads on its own and shows a short message when there is no data or a key is missing. The AI summary button, off by default, opens ASK with this panel attached and asks for the summary: nothing is sent before the click, and ASK reads P&L, alerts and lists only if 'Allow portfolio access' is on in ASK → Settings.",
  ],
  render(v: View) {
    v.subtitle(new Intl.DateTimeFormat(locale(), { timeZone: settings.tz, weekday: "long", day: "2-digit", month: "long" }).format(new Date()));
    const open = (cmd: string) => openCommand(cmd);
    const btn = (label: string, cmd: string, primary = false) => el("button", { type: "button", class: `btn sm${primary ? " primary" : ""}`, onclick: () => open(cmd) }, label);
    const panelRef = (): string => {
      const p = v.body.closest<HTMLElement>(".panel");
      if (!p) return "";
      p.dataset.askRef ||= `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;  // the same mark the panel menu's "Ask AI about this panel" uses
      return p.dataset.askRef;
    };

    // ---- the cards and their loaders
    interface Card { root: HTMLElement; body: HTMLElement; note: HTMLElement; extra: HTMLElement }
    const makeCard = (id: string, title: string, cmd: string | null): Card => {
      const note = el("span", { class: "home-note" });
      const extra = el("span", { class: "home-extra" });
      const body = el("div", { class: "home-body", "aria-busy": "true" }, skeleton());
      const root = el("section", { class: `card home-card home-${id}`, "aria-label": title },
        el("div", { class: "card-h" }, el("span", {}, title),
          el("span", { class: "home-hr" }, note, extra,
            cmd ? el("button", { type: "button", class: "btn ghost sm home-open", title: t(`Abrir ${cmd}`, `Open ${cmd}`), onclick: () => open(cmd) }, cmd) : null)),
        body);
      return { root, body, note, extra };
    };
    type Name = "attention" | "pnl" | "alerts" | "calendar" | "news";
    const cards: Record<Name, Card> = {
      attention: makeCard("attention", t("Requer atenção", "Needs attention"), null),
      pnl: makeCard("pnl", t("Carteira · P&L", "Portfolio · P&L"), "LEDGER"),
      alerts: makeCard("alerts", t("Alertas desde a última vez", "Alerts since last time"), "ALRT"),
      calendar: makeCard("cal", t("Agenda e resultados", "Calendar and earnings"), "CAL"),
      news: makeCard("news", t("Principais notícias", "Top news"), "NEWS"),
    };
    const NAMES = Object.keys(cards) as Name[];
    const loaders = {} as Record<Name, (silent?: boolean) => Promise<void>>;

    const failure = (text: string | undefined, retry: () => void): HTMLElement =>
      el("div", { class: "err home-err", role: "alert" },
        el("strong", {}, t("Não foi possível carregar este cartão", "Could not load this card")), text ? el("div", {}, text) : null,
        el("div", { class: "home-actions" }, el("button", { type: "button", class: "btn sm primary", onclick: retry }, t("Tentar de novo", "Retry"))));

    /** Wire a card to its section: skeleton, then its content, its message card, or its error card with Retry. `silent`
     *  (the 5-minute refresh) keeps the last content on screen and leaves it alone when the refresh fails. */
    const wire = (name: Name, draw: (s: Sec, c: Card) => Piece[]) => {
      const c = cards[name];
      loaders[name] = async (silent = false) => {
        if (!silent) { c.body.setAttribute("aria-busy", "true"); c.body.replaceChildren(skeleton()); }
        try {
          const d = await api(`/api/home?${qs({ sections: name, tickers: watchSet().join(","), lang: settings.lang, today: localToday(),
                                                since: name === "alerts" ? sinceSeen() : undefined })}`, { signal: v.signal });
          if (v.signal.aborted) return;
          const s = d[name] as Sec;
          c.note.textContent = "";
          c.extra.replaceChildren();
          c.body.removeAttribute("aria-busy");
          c.body.replaceChildren(...(s.state === "error" ? [failure(s.error, () => void loaders[name]())] : draw(s, c)).filter((x): x is Node => x !== null));
        } catch (e) {
          if (v.signal.aborted || (e as Error)?.name === "AbortError" || silent) return;
          c.body.removeAttribute("aria-busy");
          c.body.replaceChildren(failure(errText(e), () => void loaders[name]()));
        }
      };
    };

    // ---- needs attention (PBB-13 / PBB-14): the worker's deterministic list; nothing here calls a model
    let showReviewed = false;
    const lng = (): "pt" | "en" => (settings.lang === "en" ? "en" : "pt");
    const reasonKeys = (it: any): string[] => (it.reasons as any[] ?? []).flatMap((r) => ((r.events as string[] | undefined)?.length ? r.events.map((e: string) => `${r.code}|${e}`) : [String(r.code)]));
    const SOURCE_LABEL: Record<string, [string, string]> = {
      quotes: ["cotações", "quotes"], filings: ["documentos", "filings"], earnings: ["resultados", "earnings"], news: ["notícias", "news"],
      triggers: ["gatilhos do SALT", "SALT triggers"], theses: ["teses", "theses"],
    };
    const srcLabel = (s: string): string => (SOURCE_LABEL[s] ? t(...SOURCE_LABEL[s]) : s);
    const TIER: Record<string, { cls: string; label: () => string }> = {
      high: { cls: "error", label: () => t("ALTA", "HIGH") },
      medium: { cls: "stale", label: () => t("MÉDIA", "MEDIUM") },
      low: { cls: "manual", label: () => t("BAIXA", "LOW") },
    };
    const fmtW = (w: number): string => num(w, Number.isInteger(w) ? 0 : 1);

    /** The inline "Why relevant" breakdown: every reason with its rule weight, detail and source, and the score. */
    const why = (it: any, rules: any[]): HTMLElement => {
      const rule = (code: string) => rules.find((r) => r.code === code);
      return el("div", { class: "home-att-why", role: "region", "aria-label": t("Por que é relevante", "Why it is relevant") },
        el("table", { class: "grid home-att-tbl" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Regra", "Rule")), el("th", { class: "n" }, t("Peso", "Weight")), el("th", {}, t("Detalhe", "Detail")), el("th", {}, t("Fonte", "Source")))),
          el("tbody", {}, ...(it.reasons as any[]).map((r) => el("tr", {},
            el("td", { title: rule(r.code)?.explain?.[lng()] ?? "" }, r.label?.[lng()] ?? r.code, r.count > 1 ? el("span", { class: "home-att-n" }, ` ×${r.count}`) : null),
            el("td", { class: "n" }, `+${fmtW(r.weight)}`),
            el("td", { class: "home-att-detail" }, r.detail ?? "", r.ts ? el("span", { class: "home-sub" }, when(r.ts)) : null),
            el("td", {}, r.route ? el("button", { type: "button", class: "btn ghost sm home-open", title: t(`Abrir ${r.route}`, `Open ${r.route}`), onclick: () => open(r.route) }, r.route) : (r.source ?? "—")))))),
        el("p", { class: "home-foot" },
          t(`Pontuação ${fmtW(it.score)} = soma dos pesos · prioridade ${TIER[it.priority]?.label() ?? it.priority} (alta ≥ 6, média ≥ 3) · fontes: ${(it.sources ?? []).join(", ") || "—"}. Regras fixas, sem IA.`,
            `Score ${fmtW(it.score)} = sum of the weights · priority ${TIER[it.priority]?.label() ?? it.priority} (high ≥ 6, medium ≥ 3) · sources: ${(it.sources ?? []).join(", ") || "—"}. Fixed rules, no AI.`)));
    };

    /** "Investigate": ASK opens with this panel attached and a question built from public facts only (no personal/portfolio data unless opted in inside ASK). */
    const PUBLIC_SOURCES = new Set(["CVM", "SEC", "NEWS", "ERN"]);
    const investigate = (it: any) => {
      const pubSources = (it.sources ?? []).filter((x: string) => PUBLIC_SOURCES.has(x));
      const what = it.kind === "event" ? t(`a notícia "${it.title}"`, `the story "${it.title}"`) : String(it.entity ?? "");
      const q = t(
        `Investigue ${what}${pubSources.length ? ` (fontes públicas: ${pubSources.join(", ")})` : ""}. Confira as fontes disponíveis, diga o que mudou recentemente, os principais riscos e o que não dá para saber com os dados.`,
        `Investigate ${what}${pubSources.length ? ` (public sources: ${pubSources.join(", ")})` : ""}. Check available sources, say what changed recently, the main risks, and what the data cannot tell.`);
      const ref = panelRef();
      if (!ref) return open("ASK");
      void import("./ai").then(({ askAboutPanel }) => askAboutPanel(q, { kind: "screen", ref, label: "HOME" })).catch((e) => toast(errText(e)));
    };

    const openWhy = new Set<string>();
    wire("attention", (s, c) => {
      const items = (s.items ?? []) as any[], rules = (s.rules ?? []) as any[];
      const repaint = () => { c.body.replaceChildren(...draw().filter((x): x is Node => x !== null)); paintHead(); };
      const paintHead = () => {
        const nDone = items.filter((it) => isReviewed(it.id, it.reason_sig, reasonKeys(it))).length;
        c.note.textContent = items.length ? t(`${items.length - nDone} de ${s.total ?? items.length} · sem IA`, `${items.length - nDone} of ${s.total ?? items.length} · no AI`) : t("sem IA", "no AI");
        c.extra.replaceChildren(nDone ? el("button", {
          type: "button", class: `btn ghost sm home-att-toggle${showReviewed ? " on" : ""}`, "aria-pressed": String(showReviewed),
          title: t("Mostrar ou esconder os itens marcados como revisados", "Show or hide the items marked reviewed"),
          onclick: () => { showReviewed = !showReviewed; repaint(); },
        }, showReviewed ? t(`Esconder revisados (${nDone})`, `Hide reviewed (${nDone})`) : t(`Revisados (${nDone})`, `Reviewed (${nDone})`)) : el("span"));
      };
      const coverage = (): Piece[] => {
        const stale = (s.stale_sources ?? []) as any[], unc = (s.uncovered_tickers ?? []) as any[];
        const out: Piece[] = [];
        const errs = stale.filter((x) => x.reason === "error").map((x) => srcLabel(x.source));
        const old = stale.filter((x) => x.reason === "stale").map((x) => `${srcLabel(x.source)}${x.detail ? ` (${x.detail})` : ""}`);
        if (errs.length) out.push(warnRow(t(`Fontes indisponíveis agora: ${errs.join(", ")}. A lista pode estar incompleta.`, `Sources unavailable now: ${errs.join(", ")}. The list may be incomplete.`), null));
        if (old.length) out.push(quiet(t(`Dados antigos: ${old.join("; ")}.`, `Stale data: ${old.join("; ")}.`)));
        if (unc.length) out.push(quiet(t(`Sem cobertura: ${unc.slice(0, 6).map((u) => `${u.ticker} (${(u.missing as string[]).map(srcLabel).join(", ")})`).join("; ")}${unc.length > 6 ? ` +${unc.length - 6}` : ""}.`,
                                         `Not covered: ${unc.slice(0, 6).map((u) => `${u.ticker} (${(u.missing as string[]).map(srcLabel).join(", ")})`).join("; ")}${unc.length > 6 ? ` +${unc.length - 6}` : ""}.`)));
        return out;
      };
      const row = (it: any): HTMLElement => {
        const reviewedNow = isReviewed(it.id, it.reason_sig, reasonKeys(it));
        const tier = TIER[it.priority] ?? TIER.low;
        const outlets = (it.sources as string[] ?? []).filter((x) => !["ALRT", "SALT", "ERN", "TESE", "NEWS", "LEDGER"].includes(x)).length;
        const nSrc = (it.sources ?? []).length;
        const whyOpen = openWhy.has(it.id);
        const act = (label: string, title: string, onclick: () => void, extra: Record<string, string> = {}) =>
          el("button", { type: "button", class: "btn ghost sm home-att-act", title, onclick, ...extra }, label);
        return el("li", { class: `home-att-row${reviewedNow ? " done" : ""}`, "data-id": it.id, "data-priority": it.priority },
          el("div", { class: "home-att-head" },
            el("span", { class: `badge ${tier.cls}`, title: t(`Pontuação ${fmtW(it.score)}`, `Score ${fmtW(it.score)}`) }, tier.label()),
            el("span", { class: "tkchip" }, it.entity),
            el("span", { class: "home-main", title: it.title }, it.title),
            it.stale ? el("span", { class: "badge stale", title: t("A última cotação guardada é antiga", "The last stored quote is old") }, t("desatualizado", "stale")) : null,
            it.uncovered?.length ? el("span", { class: "badge stale", title: t(`Sem cobertura: ${(it.uncovered as string[]).map(srcLabel).join(", ")}`, `Not covered: ${(it.uncovered as string[]).map(srcLabel).join(", ")}`) }, t("cobertura parcial", "partial coverage")) : null,
            el("span", { class: "home-when", title: t("Fontes que sustentam este item", "Sources behind this item") },
              outlets > 1 ? t(`${outlets} veículos`, `${outlets} outlets`) : t(`${nSrc} ${nSrc === 1 ? "fonte" : "fontes"}`, `${nSrc} ${nSrc === 1 ? "source" : "sources"}`))),
          el("div", { class: "home-att-pills" }, ...(it.reasons as any[]).map((r) =>
            el("span", { class: `pill${r.code === "alrt_high" || r.code === "thesis_inval" || r.code === "salt_trigger" ? " warn" : ""}`, title: `${r.detail ?? ""} (+${fmtW(r.weight)})` },
              r.label?.[lng()] ?? r.code, r.count > 1 ? ` ×${r.count}` : ""))),
          el("div", { class: "home-att-acts" },
            act(t("Abrir origem", "Open source"), t(`Abrir ${it.command}`, `Open ${it.command}`), () => open(it.command)),
            act(t("Por que relevante", "Why relevant"), t("Mostra as regras e pesos que deram esta posição (sem IA)", "Shows the rules and weights behind this rank (no AI)"),
                () => { if (!openWhy.delete(it.id)) openWhy.add(it.id); repaint(); }, { "aria-expanded": String(whyOpen) }),
            act(t("Investigar", "Investigate"), t("Abre o ASK com este painel e uma pergunta com estes motivos (usa o orçamento de IA; nada é enviado antes do clique)", "Opens ASK with this panel and a question with these reasons (uses the AI budget; nothing is sent before the click)"),
                () => investigate(it)),
            reviewedNow
              ? act(t("Desmarcar revisado", "Unmark reviewed"), t("Volta a mostrar este item", "Shows this item again"), () => { clearReviewed(it.id); repaint(); })
              : act(t("Marcar como revisado", "Mark reviewed"), t("Esconde até surgir um motivo novo", "Hides it until a new reason appears"),
                    () => { markReviewed(it.id, it.reason_sig, reasonKeys(it)); repaint(); })),
          whyOpen ? why(it, rules) : null);
      };
      const draw = (): Piece[] => {
        if (s.state === "empty") {
          if (s.reason === "no_watch") return [message(t("Nada para priorizar ainda: monte uma lista no W ou registre posições no LEDGER. Os alertas, gatilhos, resultados, teses e notícias dos seus papéis aparecem aqui por ordem de prioridade.", "Nothing to rank yet: build a W list or record positions in the LEDGER. Alerts, triggers, earnings, theses and news of your names show up here by priority."), [btn(t("Abrir W", "Open W"), "W", true), btn("LEDGER", "LEDGER")]), ...coverage()];
          return [message(t("Nada exige atenção agora.", "Nothing needs attention right now.")), ...coverage()];
        }
        const shown = showReviewed ? items : items.filter((it) => !isReviewed(it.id, it.reason_sig, reasonKeys(it)));
        const nDone = items.length - shown.length;
        return [
          shown.length ? el("ul", { class: "home-list home-att-list" }, ...shown.map(row))
            : message(t(`Tudo revisado (${nDone}). Um item volta quando aparecer um motivo novo.`, `All reviewed (${nDone}). An item comes back when a new reason appears.`),
                      [el("button", { type: "button", class: "btn sm", onclick: () => { showReviewed = true; repaint(); } }, t("Mostrar revisados", "Show reviewed"))]),
          (s.total ?? 0) > items.length ? quiet(t(`+${s.total - items.length} itens de menor prioridade`, `+${s.total - items.length} lower-priority items`)) : null,
          ...coverage(),
        ];
      };
      paintHead();  // the loader cleared the head before calling this
      return draw();
    });

    // ---- P&L
    const priceButton = (tickers: string[]): HTMLElement => {
      const label = t("Atualizar preços", "Refresh prices");
      const b = el("button", { type: "button", class: "btn sm", title: t("Busca os preços destas posições nas fontes (usa a cota da brapi)", "Fetches these positions' prices from the sources (uses brapi quota)") }, label);
      b.addEventListener("click", () => {
        b.setAttribute("disabled", "");
        b.textContent = t("Atualizando…", "Refreshing…");
        // The W machinery fetches and stores the bars (/api/monitor); the card then reads them from the ledger as usual.
        api(`/api/monitor?${qs({ tickers: tickers.slice(0, 60).join(",") })}`, { signal: v.signal })
          .then(() => loaders.pnl())
          .catch((e) => { b.removeAttribute("disabled"); b.textContent = label; b.title = errText(e); });
      });
      return b;
    };

    wire("pnl", (s, c) => {
      if (s.state === "empty") {
        if (s.reason === "no_ledger") return [message(t("Nenhum lançamento na carteira ainda. Registre compras e proventos no LEDGER para ver o P&L aqui.", "No ledger entries yet. Record trades and income in the LEDGER to see your P&L here."), [btn(t("Abrir LEDGER", "Open LEDGER"), "LEDGER", true)])];
        if (s.reason === "no_open_positions") return [message(t(`Nenhuma posição aberta. Realizado: ${brl(s.realized, { sign: true })}.`, `No open positions. Realized: ${brl(s.realized, { sign: true })}.`), [btn("LEDGER", "LEDGER")])];
        const missing: string[] = [...(s.unpriced ?? []), ...(s.unconverted ?? [])];
        return [message(s.unconverted?.length && !s.unpriced?.length
          ? t(`Sem cotação de câmbio (PTAX) para converter: ${list(missing)}.`, `No exchange rate (PTAX) to convert: ${list(missing)}.`)
          : t(`Sem preços guardados para as posições (${list(missing)}). O terminal usa os preços que já buscou.`, `No stored prices for the positions (${list(missing)}). The terminal uses the prices it has already fetched.`),
          [s.held?.length ? priceButton(s.held) : null, btn("W", "W")])];
      }
      c.note.textContent = t(`preços de ${shortDate(s.asof)}`, `prices of ${shortDate(s.asof)}`);
      const old = !!s.oldest && s.oldest < new Date(Date.now() - 6 * 864e5).toISOString().slice(0, 10);
      const all = s.positions as any[], rows = all.slice(0, 6);
      const gap = [s.unpriced?.length ? t(`Sem preço: ${list(s.unpriced)}. `, `No price: ${list(s.unpriced)}. `) : "",
        s.unconverted?.length ? t(`Sem câmbio: ${list(s.unconverted)}. `, `No rate: ${list(s.unconverted)}. `) : "",
        old ? t(`Preços antigos (desde ${shortDate(s.oldest)}). `, `Old prices (since ${shortDate(s.oldest)}). `) : ""].join("").trim();
      return [
        el("div", { class: "kpis sm home-kpis" },
          kpi(t("Valor de mercado", "Market value"), brl(s.market_value), t(`${s.priced} de ${s.open} posições`, `${s.priced} of ${s.open} positions`)),
          kpi(t("Última sessão", "Last session"), s.day == null ? "—" : brl(s.day, { sign: true }),
              s.day == null ? t("sem fechamento anterior", "no earlier close") : spct(s.day_pct), signClass(s.day)),
          kpi(t("Não realizado", "Unrealized"), brl(s.unrealized, { sign: true }), t(`${spct(s.unrealized_pct)} sobre o custo`, `${spct(s.unrealized_pct)} on cost`), signClass(s.unrealized)),
          kpi(t("Realizado · proventos", "Realized · income"), s.realized == null ? "—" : brl(s.realized, { sign: true }), t(`proventos ${brl(s.income)}`, `income ${brl(s.income)}`), signClass(s.realized))),
        el("table", { class: "grid home-table" },
          el("thead", {}, el("tr", {}, el("th", {}, "Ticker"), el("th", { class: "n" }, t("Último", "Last")), el("th", { class: "n" }, t("Dia", "Day")),
            el("th", { class: "n" }, "P&L"), el("th", { class: "n" }, t("Peso", "Weight")))),
          el("tbody", {}, ...rows.map((r) => {
            const go = () => open(`${r.ticker} DESC`);
            return el("tr", { class: "home-row", onclick: go },
              el("td", {}, el("button", { type: "button", class: "home-tk", title: t(`Abrir ${r.ticker} DESC`, `Open ${r.ticker} DESC`), onclick: (e: Event) => { e.stopPropagation(); go(); } }, r.ticker)),
              el("td", { class: "n" }, `${r.currency === "BRL" ? "" : `${r.currency} `}${num(r.last)}`),
              el("td", { class: `n ${signClass(r.day_pct)}` }, spct(r.day_pct)),
              el("td", { class: `n ${signClass(r.unrealized)}` }, spct(r.unrealized_pct, 1)),
              el("td", { class: "n" }, pct(r.weight, 0)));
          }))),
        all.length > rows.length ? quiet(t(`+${all.length - rows.length} posições no LEDGER`, `+${all.length - rows.length} more positions in the LEDGER`)) : null,
        gap ? warnRow(gap, priceButton(s.held ?? [])) : s.held?.length ? el("div", { class: "home-actions home-foot-row" }, priceButton(s.held)) : null,
        s.fx_note ? quiet(t(`Posições em ${s.foreign.join(", ")} convertidas pela última PTAX; o efeito cambial não está incluído.`, `${s.foreign.join(", ")} positions converted at the latest PTAX; the currency effect is not included.`)) : null,
      ];
    });

    // ---- alerts since the app was last seen
    const sinceLabel = (s: Sec): string => {
      const w = when(s.since);
      return s.since_source === "default" ? t(`últimas 24 h (desde ${w})`, `last 24 h (since ${w})`)
        : s.since_source === "clamped" ? t("últimos 30 dias", "last 30 days") : t(`desde ${w}`, `since ${w}`);
    };
    wire("alerts", (s, c) => {
      c.note.textContent = sinceLabel(s);
      if (s.reason === "no_watch") return [message(t("Nenhuma lista do W para monitorar e nenhuma regra do SALT. Os fatos relevantes e 8-Ks dos papéis do W aparecem aqui.", "No W list to watch and no SALT rules. Material facts and 8-Ks for the securities in W show up here."), [btn(t("Abrir W", "Open W"), "W", true), btn("SALT", "SALT")])];
      if (s.state === "empty") return [message(t(`Nada novo ${sinceLabel(s)}.`, `Nothing new ${sinceLabel(s)}.`),
        s.unread_total ? [btn(t(`${s.unread_total} não lidos no ALRT`, `${s.unread_total} unread in ALRT`), "ALRT NL")] : [])];
      const filings = s.filings as any[], triggers = s.triggers as any[];
      return [
        s.filings_total ? sect(t(`Documentos (${s.filings_total})`, `Filings (${s.filings_total})`), s.high ? el("span", { class: "badge error" }, t(`${s.high} de alta importância`, `${s.high} high importance`)) : null) : null,
        filings.length ? el("ul", { class: "home-list" }, ...filings.map((f) => item(() => open(`ALRT ${f.ticker}`), f.subject ?? undefined,
          el("span", { class: "tkchip" }, f.ticker),
          el("span", { class: "home-main" }, el("b", {}, f.category || f.source), f.subject ? ` · ${f.subject}` : ""),
          f.importance === "high" ? el("span", { class: "badge error" }, t("ALTA", "HIGH")) : null,
          el("span", { class: "home-when" }, `${f.source} ${shortDate(f.delivered)}`)))) : null,
        s.filings_total > filings.length ? quiet(t(`+${s.filings_total - filings.length} no ALRT`, `+${s.filings_total - filings.length} more in ALRT`)) : null,
        s.triggers_total ? sect(t(`Regras disparadas (${s.triggers_total})`, `Rules fired (${s.triggers_total})`)) : null,
        triggers.length ? el("ul", { class: "home-list" }, ...triggers.map((x) => item(() => open("SALT"), undefined,
          el("span", { class: "tkchip" }, x.ticker ?? "—"), el("span", { class: "home-main" }, x.message), el("span", { class: "badge info" }, "SALT"), el("span", { class: "home-when" }, when(x.at))))) : null,
        el("div", { class: "home-actions home-foot-row" },
          el("button", { type: "button", class: "btn sm", title: t("Zera esta lista: depois só aparecem os alertas novos", "Clears this list: only newer alerts show afterwards"),
                         onclick: () => { markSeen(); void loaders.alerts(); } }, t("Marcar como visto", "Mark as seen"))),
      ];
    });

    // ---- today's calendar and the week's earnings
    const impDots = (n: number): HTMLElement => el("span", { class: "home-imp", title: t(`importância ${n} de 3`, `importance ${n} of 3`) }, ...[1, 2, 3].map((i) => el("i", { class: i <= n ? "on" : "" })));
    /** "actual 0,4 % a.m. · consensus … · prior …" for an event, only the parts that exist. */
    const evValue = (e: any): string => {
      const part = (label: string, x: any) => (x && x.value != null && Number.isFinite(x.value) ? `${label} ${num(x.value, 2)}${x.unit ? ` ${x.unit}` : ""}` : "");
      return [part(t("real", "actual"), e.actual), part(t("consenso", "consensus"), e.consensus), part(t("anterior", "prior"), e.prior)].filter(Boolean).join(" · ");
    };
    wire("calendar", (s, c) => {
      c.note.textContent = t("hoje · resultados em 7 dias", "today · earnings in 7 days");
      const econ = s.econ as Sec, earn = s.earnings as Sec;
      const out: Piece[] = [sect(t("Hoje", "Today"), econ.total ? el("span", { class: "cap" }, String(econ.total)) : null)];
      if (econ.state === "ok") {
        out.push(el("ul", { class: "home-list" }, ...(econ.items as any[]).map((e) => {
          const title = Array.isArray(e.title) ? t(e.title[0], e.title[1] ?? e.title[0]) : String(e.title ?? e.key ?? "");
          return item(() => open(e.cmd || "CAL"), evValue(e) || undefined,
            el("span", { class: "home-time" }, e.time_known === false ? "—" : clock(e.at)), el("span", { class: "badge" }, e.country),
            el("span", { class: "home-main" }, title, e.ref ? ` · ${e.ref}` : ""), impDots(e.importance ?? 0));
        })));
        if (econ.total > econ.items.length) out.push(quiet(t(`+${econ.total - econ.items.length} no CAL`, `+${econ.total - econ.items.length} more in CAL`)));
      } else if (econ.state === "error") {
        out.push(warnRow(t("Agenda econômica indisponível: ", "Economic calendar unavailable: ") + (econ.error ?? ""), el("button", { type: "button", class: "btn sm", onclick: () => void loaders.calendar() }, t("Tentar de novo", "Retry"))));
      } else out.push(message(t("Sem eventos econômicos oficiais hoje.", "No official economic events today.")));
      if (econ.needs_key?.length) out.push(needsKeyCard("fred", "FRED", { run: open, why: t("Libera a agenda dos EUA (CPI, emprego, PIB…).", "Unlocks the US agenda (CPI, jobs, GDP…)."), class: "home-nk" }));

      out.push(sect(t("Resultados · 7 dias", "Earnings · 7 days"), earn.tickers ? el("span", { class: "cap" }, t(`${earn.tickers} papéis`, `${earn.tickers} names`)) : null));
      if (earn.state === "ok") {
        out.push(el("ul", { class: "home-list" }, ...(earn.items as any[]).map((r) => item(() => open(`${r.ticker} ERN`), `${r.name ?? r.ticker}${r.source ? ` · ${r.source}` : ""}`,
          el("span", { class: "home-time" }, dayLabel(r.date, r.days)), el("span", { class: "tkchip" }, r.ticker),
          el("span", { class: "home-main" }, `${r.kind === "EARN" ? t("Resultado", "Earnings") : r.kind}${r.period ? ` · ${r.period}` : ""}${r.hour ? ` · ${r.hour}` : ""}`),
          r.status === "estimado" ? el("span", { class: "badge warn", title: t("Data estimada, não confirmada pela empresa", "Estimated date, not confirmed by the company") }, t("estimado", "estimated")) : null,
          r.held ? el("span", { class: "badge info", title: t("Na sua carteira", "In your portfolio") }, t("carteira", "held")) : null))));
        if (earn.total > earn.items.length) out.push(quiet(t(`+${earn.total - earn.items.length} no ERN`, `+${earn.total - earn.items.length} more in ERN`)));
      } else if (earn.state === "error") {
        out.push(warnRow(t("Resultados indisponíveis: ", "Earnings unavailable: ") + (earn.error ?? ""), el("button", { type: "button", class: "btn sm", onclick: () => void loaders.calendar() }, t("Tentar de novo", "Retry"))));
      } else if (earn.reason === "no_watch") {
        out.push(message(t("Nenhum papel da B3 ou dos EUA nas listas do W nem na carteira para acompanhar resultados.", "No B3 or US security in your W lists or portfolio to follow earnings for."), [btn(t("Abrir W", "Open W"), "W")]));
      } else out.push(message(t("Nenhum resultado previsto para os papéis das suas listas e da carteira nos próximos 7 dias.", "No earnings due for the securities in your lists and portfolio in the next 7 days."), [btn("ERN", "ERN")]));
      if (earn.skipped) out.push(quiet(t(`${earn.skipped} papel(is) sem datas (sem calendário da CVM ou da SEC).`, `${earn.skipped} security(ies) without dates (no CVM or SEC calendar).`)));
      return out;
    });

    // ---- top news
    wire("news", (s, c) => {
      if (s.state === "empty") return [message(t("Sem notícias nas últimas 24 h. O feed pode ainda não ter coletado: abra o NEWS para atualizar.", "No stories in the last 24 h. The feed may not have polled yet: open NEWS to refresh."), [btn(t("Abrir NEWS", "Open NEWS"), "NEWS", true)])];
      c.note.textContent = s.by === "ai" ? t(`notas de IA em ${s.ranked} de ${s.total}`, `AI ratings on ${s.ranked} of ${s.total}`) : t(`${s.total} histórias em 24 h`, `${s.total} stories in 24 h`);
      const translate = newsPrefs().translate;
      return [
        el("ul", { class: "home-list" }, ...(s.items as any[]).map((r) => {
          const href = /^https?:\/\//i.test(r.url ?? "") ? String(r.url) : null;
          const sub = [r.publisher, r.outlets > 1 ? t(`+${r.outlets - 1} veículos`, `+${r.outlets - 1} outlets`) : "", ...(r.tickers ?? [])].filter(Boolean).join(" · ");
          return item(() => { if (href) window.open(href, "_blank", "noopener"); else open("NEWS"); }, r.why ? `${r.score}/5 — ${r.why}` : r.title,
            r.score != null ? relBars({ score: r.score, tr: "", why: r.why ?? "" }) : el("span", { class: "home-nobars" }),
            el("span", { class: "home-main" }, translate && r.tr ? r.tr : r.title, el("span", { class: "home-sub" }, sub)),
            r.alert ? el("span", { class: "badge error" }, t("ALERTA", "ALERT")) : null,
            r.watch ? el("span", { class: "badge info", title: t("Cita um papel seu", "Mentions one of your securities") }, t("seu papel", "yours")) : null,
            el("span", { class: "home-when" }, when(r.when)));
        })),
        s.by === "plain" ? quiet(t("Sem notas de IA guardadas: ordem por alertas, seus papéis e número de veículos. O NEWS classifica com IA.", "No stored AI ratings: ordered by alerts, your names and outlet count. NEWS rates with AI.")) : null,
      ];
    });

    // ---- header: greeting, refresh, the AI summary (off until pressed)
    const hint = el("span", { class: "home-aihint cap" });
    const summary = el("button", {
      type: "button", class: "btn sm home-ai",
      title: t("Abre o ASK com este painel anexado e pede o resumo (usa o orçamento de IA; nada é enviado antes do clique)", "Opens ASK with this panel attached and asks for the summary (uses the AI budget; nothing is sent before the click)"),
      onclick: () => {
        const ref = panelRef();
        if (!ref) return open("ASK");  // no panel around this view (an embedded copy): ASK alone, the user asks there
        // ASK's module is large and HOME is the first screen: it loads only when the button is pressed.
        void import("./ai").then(({ askAboutPanel }) => askAboutPanel(t(
          "Resuma o meu começo de dia usando os dados do painel HOME anexado: P&L da carteira, alertas desde a última vez, agenda e resultados de hoje e as principais notícias. Seja breve, comece pelo que merece atenção e diga o que não pôde ver.",
          "Summarise my start of day using the attached HOME panel: portfolio P&L, alerts since last time, today's calendar and earnings, and the top news. Be brief, lead with what needs attention, and say what you could not see."),
          { kind: "screen", ref, label: "HOME" })).catch((e) => toast(errText(e)));
      },
    }, `✦ ${t("Resumo com IA", "AI summary")}`);
    // "Carteira hoje" (portview.ts): holdings' news by importance, next events, look-through top-3 — its own requests
    const portToday = portTodayCard(v, open);
    const refreshAll = async (silent = false) => { await Promise.allSettled([...NAMES.map((k) => loaders[k](silent)), portToday.load(silent)]); };
    v.body.replaceChildren(el("div", { class: "home-root" },
      el("div", { class: "home-head" },
        el("div", { class: "home-greet" }, el("h2", {}, greeting()),
          el("span", { class: "cap" }, new Intl.DateTimeFormat(locale(), { timeZone: settings.tz, weekday: "long", day: "numeric", month: "long", year: "numeric" }).format(new Date()))),
        el("span", { class: "tb-spacer" }), hint, summary,
        el("button", { type: "button", class: "btn sm", onclick: () => refreshAll(), title: t("Recarregar os cartões", "Reload the cards") }, t("Atualizar", "Refresh"))),
      el("div", { class: "home-grid" }, ...NAMES.map((k) => cards[k].root), portToday.root), marketNews(v)));

    // Whether ASK may read this panel — a hint only (a status call; no model call is made here).
    api("/api/ai/status", { signal: v.signal }).then((st: any) => {
      if (v.signal.aborted) return;
      hint.textContent = st?.settings?.allow_portfolio === false
        ? t("O ASK só lê P&L, alertas e listas com “Permitir acesso à carteira”", "ASK reads P&L, alerts and lists only with “Allow portfolio access”") : "";
      hint.title = t("ASK → Ajustes → Permitir acesso à carteira", "ASK → Settings → Allow portfolio access");
    }).catch(() => undefined);

    void refreshAll();
    v.every(REFRESH_MS, () => refreshAll(true));
    v.status({ source: "LEDGER · ALRT · SALT · CAL · ERN · NEWS", badge: "fresh", badgeText: t("atual", "fresh"), ingested: new Date().toISOString() });
  },
});
