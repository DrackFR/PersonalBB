// ALRT: material-fact / 8-K monitor for the W lists (CVM IPE + SEC EDGAR), alert log with read flags,
// plus startAlertBadge() for the status bar's unread counter.
import { api, post } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import { load, settings } from "../state";
import { announce, notifyToggle } from "../notify";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { canView, openDoc } from "./docview";

const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"]; // W's default main list
const FILTERS = ["NL", "ALTA"];
const MARKETS = ["BR", "US"];

/** Every ticker in the W lists (main list + named lists), de-duplicated. */
export function watchSet(): string[] {
  const lists = load<Record<string, string[]>>("pbb.lists", {});
  const all = [...load<string[]>("pbb.watch", DEFAULT_WATCH), ...Object.values(lists).flat()];
  return [...new Set(all.filter((x) => typeof x === "string" && x).map((x) => x.toUpperCase()))];
}

let lastSent = "";
/** Send the watch set to the worker when it changed since the last send (or always with force). */
async function syncWatch(force = false) {
  const set = watchSet();
  const sig = JSON.stringify([...set].sort());
  if (!force && sig === lastSent) return null;
  const res = await post("/api/alerts/watch", { tickers: set });
  lastSent = sig;
  return res;
}

let badgeTick: (() => void) | null = null;

/** Poll the unread count every 60 s (also keeps the worker's watch set in step with the W lists) and hand the latest
 *  unread filings to the notices (notify.ts announces the new ones). Returns a stop function. */
export function startAlertBadge(onCount: (n: number) => void): () => void {
  let stopped = false;
  const tick = async () => {
    try {
      await syncWatch().catch(() => null);
      const d = await api("/api/alerts?unread=1&limit=20");
      if (stopped) return;
      onCount(d.unread_count ?? 0);
      announce("alrt", d.items.map((r: any) => ({ id: r.id, title: `${r.ticker} · ${r.category || r.source}`, body: r.subject || r.company || "" })));
    } catch {
      /* worker unavailable: keep the last count */
    }
  };
  badgeTick = tick;
  void tick();
  const timer = setInterval(tick, 60_000);
  return () => {
    stopped = true;
    clearInterval(timer);
    if (badgeTick === tick) badgeTick = null;
  };
}

function ensureStyle() {
  if (document.getElementById("alrt-style")) return;
  document.head.append(el("style", { id: "alrt-style" },
    "table.grid tr.alrt-unread td { font-weight: 600; }" +
    "table.grid tr.alrt-unread td:first-child::before { content: '● '; color: var(--accent); }" +
    ".alrt-note { padding: 6px var(--pad); font-size: var(--fs-sm); }"));
}

/** "16:05" for today, "27/10" otherwise (display time zone); CVM gives a date only. */
function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return date(iso);
  const d = new Date(iso);
  const day = (x: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(x);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

type AlertRule = { id: string; kind: string; ticker: string; level: number | null; event: string; direction: string };
const RULE_LABELS: Record<string, [string, string]> = {
  news: ["Notícia", "News"], earnings: ["Resultado próximo", "Upcoming earnings"],
  insider: ["Negociação de insider", "Insider transaction"],
  treasury_rate: ["Taxa do Tesouro", "Treasury yield"], debenture_rate: ["Taxa de debênture", "Debenture yield"],
};

function ruleEditor(rules: AlertRule[], changed: () => void) {
  const kind = el("select", { class: "field", "aria-label": t("Tipo de alerta", "Alert type") },
    ...Object.entries(RULE_LABELS).map(([value, label]) => el("option", { value }, t(...label)))) as HTMLSelectElement;
  const ticker = el("input", { class: "field", required: true, "aria-label": t("Ativo", "Security") }) as HTMLInputElement;
  const level = el("input", { class: "field", type: "number", step: "any" }) as HTMLInputElement;
  const event = el("input", { class: "field", placeholder: t("Código do evento (NEWS)", "Event code (NEWS)"),
    "aria-label": t("Código do evento", "Event code") }) as HTMLInputElement;
  const direction = el("select", { class: "field", "aria-label": t("Direção do cruzamento", "Crossing direction") },
    el("option", { value: "above" }, t("Cruzou para cima", "Crossed above")),
    el("option", { value: "below" }, t("Cruzou para baixo", "Crossed below"))) as HTMLSelectElement;
  const update = () => {
    const rate = kind.value.endsWith("_rate");
    event.hidden = kind.value !== "news";
    direction.hidden = !rate;
    ticker.placeholder = ({ news: "PETR4 / PORT", earnings: "PETR4", insider: "PETR4",
      treasury_rate: "tesouro-prefixado-01012027", debenture_rate: "Código ANBIMA" })[kind.value] ?? "";
    level.placeholder = kind.value === "news" ? t("Importância mínima", "Minimum importance")
      : kind.value === "earnings" ? t("Dias até o resultado", "Days until earnings")
      : kind.value === "insider" ? t("Valor em R$", "Value in BRL")
      : t("Taxa publicada", "Published yield");
    level.setAttribute("aria-label", level.placeholder);
    level.required = kind.value !== "news";
  };
  kind.addEventListener("change", update);
  update();
  const submit = async (body: object, button: HTMLButtonElement) => {
    button.disabled = true;
    try {
      await post("/api/alerts/rules", body);
      changed();
    } catch (e) {
      toast(String((e as Error).message ?? e));
      button.disabled = false;
    }
  };
  const save = el("button", { type: "submit", class: "btn sm" }, t("Adicionar", "Add")) as HTMLButtonElement;
  const form = el("form", { class: "toolbar" }, kind, ticker, level, event, direction, save);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    void submit({ kind: kind.value, ticker: ticker.value, level: level.value,
      event: event.hidden ? undefined : event.value, direction: direction.value }, save);
  });
  return el("details", { class: "alrt-note" }, el("summary", {}, t("Regras de alerta", "Alert rules")), form,
    ...rules.map((rule) => {
      const label = t(...RULE_LABELS[rule.kind]);
      const comparison = rule.kind.endsWith("_rate") && rule.direction === "below" || rule.kind === "earnings" ? "≤" : "≥";
      const value = rule.level == null ? "" : ` ${comparison} ${rule.level}`;
      const remove = el("button", { type: "button", class: "btn sm ghost",
        "aria-label": `${t("Remover", "Remove")} ${label} ${rule.ticker}` }, t("Remover", "Remove")) as HTMLButtonElement;
      remove.addEventListener("click", () => void submit({ delete: rule.id }, remove));
      return el("div", { class: "toolbar" }, `${rule.ticker} — ${label}${value}${rule.event ? ` — ${rule.event}` : ""}`, remove);
    }));
}

register({
  name: "ALRT",
  title: ["Alertas de fatos relevantes / 8-K", "Material fact / 8-K alerts"],
  aliases: ["CM"],
  tails: [...FILTERS, ...MARKETS],
  usage: "ALRT [NL|ALTA] [BR|US] [TICKER]",
  help: [
    "Monitora os ativos de todas as listas do W e registra cada documento novo: Brasil — documentos IPE da CVM (fato relevante em vermelho, comunicado ao mercado, aviso aos acionistas, assembleias, reuniões da administração, resultados; papelada rotineira como posições de administradores e políticas fica fora); EUA (ativos 'US') — 8-K, 6-K, 10-Q, 10-K e 20-F do SEC EDGAR (8-K/6-K em vermelho, itens do 8-K no assunto). Não lidos em negrito; clique abre o documento no visualizador do terminal e o marca como lido. Na primeira varredura de um ativo, os documentos dos últimos 10 dias entram já lidos (sem enxurrada). Atraso: o arquivo IPE de dados abertos da CVM só traz a data de entrega e fica alguns dias atrás do RAD (não é tempo real); a SEC é consultada a cada ~10 min e exige seu contato em SOURCES (SEC_USER_AGENT). NL = não lidos, ALTA = alta importância, BR/US = mercado, um ticker filtra o ativo.",
    "Watches the securities in every W list and logs each new filing: Brazil — CVM IPE documents (material facts in red, market notices, shareholder notices, meetings, board meetings, results; routine paperwork such as insider positions and policies is left out); US ('US' securities) — 8-K, 6-K, 10-Q, 10-K and 20-F from SEC EDGAR (8-K/6-K in red, 8-K items in the subject). Unread rows are bold; a click opens the filing in the in-terminal viewer and marks it read. On a security's first scan, filings from the last 10 days come in already read (no flood). Latency: CVM's IPE open-data file carries the delivery date only and runs a few days behind RAD (not real time); SEC is checked every ~10 min and needs your contact in SOURCES (SEC_USER_AGENT). NL = unread, ALTA = high importance, BR/US = market, a ticker filters to that security.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const filter = FILTERS.find((x) => tails.includes(x)) ?? "";
    const market = MARKETS.find((x) => tails.includes(x)) ?? "";
    const tk = tails.find((x) => !FILTERS.includes(x) && !MARKETS.includes(x)) ?? "";
    const only = tk && market === "US" && !tk.endsWith(".US") ? `${tk}.US` : tk; // "ALRT AAPL US"
    const set = (drop: string[], add?: string) => v.retail([...tails.filter((x) => !drop.includes(x)), ...(add ? [add] : [])]);
    const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
      el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), onclick, title }, label);
    const markAll = async () => {
      try {
        await post("/api/alerts/read", { ids: "all" });
        badgeTick?.();
        v.retail(tails);
      } catch (e) {
        toast(String((e as Error).message ?? e));
      }
    };
    const refresh = async () => {
      toast(t("Consultando CVM e SEC…", "Checking CVM and SEC…"));
      try {
        await post("/api/alerts/poll", {});
        badgeTick?.();
        v.retail(tails);
      } catch (e) {
        toast(String((e as Error).message ?? e));
      }
    };
    v.tool.replaceChildren(
      el("span", { class: "seg", role: "group" },
        chip(t("Todos", "All"), !filter, () => set(FILTERS)),
        chip(t("Não lidos", "Unread"), filter === "NL", () => set(FILTERS, "NL")),
        chip(t("Alta importância", "High importance"), filter === "ALTA", () => set(FILTERS, "ALTA"))),
      el("span", { class: "tb-gap" }),
      el("span", { class: "seg", role: "group" },
        chip("BR + US", !market, () => set(MARKETS)),
        chip("BR", market === "BR", () => set(MARKETS, "BR"), "CVM IPE"),
        chip(t("EUA", "US"), market === "US", () => set(MARKETS, "US"), "SEC EDGAR")),
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn", onclick: markAll }, t("Marcar todos como lidos", "Mark all as read")),
      el("button", { class: "btn", onclick: refresh, title: t("Consultar as fontes agora (SEC no máximo a cada ~10 min)", "Check the sources now (SEC at most every ~10 min)") },
        t("Atualizar", "Refresh")),
      el("span", { class: "tb-gap" }),
      notifyToggle());

    const open = async (r: any) => {
      if (!r.read) {
        r.read = true;
        post("/api/alerts/read", { ids: [r.id] }).then(() => badgeTick?.()).catch(() => null);
      }
      if (canView(r.link)) openDoc(v, { link: r.link, delivered: r.delivered, category: r.category, subject: r.subject, version: r.version },
                                   () => v.retail(v.ctx.tails));
      else if (r.link) window.open(r.link, "_blank", "noopener");
    };
    const cols: Col<any>[] = [
      { key: "filed", label: t("Data", "Date"), width: "78px", num: true, fmt: (x) => when(x),
        title: (r) => `${t("Entregue", "Filed")} ${r.filed}\n${t("Visto em", "First seen")} ${r.first_seen_at}${r.backfill ? `\n${t("carga inicial", "initial backfill")}` : ""}` },
      { key: "ticker", label: "Ticker", width: "72px",
        fmt: (x) => el("a", { href: "#", class: "tkchip", title: t(`Carregar ${x} no grupo`, `Load ${x} into the group`),
                              onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(x); } }, x),
        raw: (r) => r.tickers.join(" ") },
      { key: "source", label: t("Fonte", "Src"), width: "40px" },
      { key: "category", label: t("Tipo", "Type"), width: "120px", title: (r) => [r.category, r.type].filter(Boolean).join(" · ") },
      { key: "subject", label: t("Assunto", "Subject"), title: (r) => `${r.company ?? ""}\n${r.subject ?? ""}` },
    ];

    let first = true;
    const paint = async () => {
      if (first) loading(v, "CVM IPE · SEC EDGAR");
      try {
        if (first) await syncWatch(true).catch(() => null); // the worker keeps watching even if this send fails
        const d = await api(`/api/alerts?limit=500${filter === "NL" ? "&unread=1" : ""}${filter === "ALTA" ? "&importance=high" : ""}`, { signal: v.signal });
        const rows: any[] = d.items.filter((r: any) => (!market || (market === "BR" ? r.source !== "SEC" : r.source === "SEC"))
                                                     && (!only || r.tickers.includes(only)));
        const errs = (d.status?.tickers ?? []).filter((x: any) => x.last_error);
        const note = el("div", { class: "alrt-note muted" },
          `${d.watch.length} ${t("ativos monitorados", "securities watched")} · ${d.status?.note ?? ""}`,
          errs.length ? el("div", { title: errs.map((x: any) => `${x.ticker}: ${x.last_error}`).join("\n") },
            `${t("Sem acompanhamento", "Not tracked")}: ${errs.slice(0, 6).map((x: any) => x.ticker).join(", ")}${errs.length > 6 ? ` +${errs.length - 6}` : ""}`
            + ` — ${errs[0].last_error}`) : null);
        const scroll = v.body.scrollTop;
        fill(v.body, ruleEditor(d.rules ?? [], () => v.retail(tails)), note, rows.length
          ? table(rows, cols, { fit: true, numbered: true, onRow: open,
                                rowClass: (r) => [r.importance === "high" ? "alert" : "", r.read ? "" : "alrt-unread"].join(" ").trim() })
          : el("div", { class: "empty" }, !d.watch.length
            ? t("Nenhum ativo de B3 ou EUA nas listas do W — adicione com 'W + PETR4' ou 'W + AAPL US'.", "No B3 or US securities in the W lists — add some with 'W + PETR4' or 'W + AAPL US'.")
            : t("Nenhum alerta com esses filtros. A primeira varredura leva ~1 min; documentos dos últimos 10 dias entram como lidos.",
                "No alerts with these filters. The first scan takes ~1 min; filings from the last 10 days come in as read.")));
        if (!first) v.body.scrollTop = scroll;
        v.setExport(() => tableExport("alertas", rows, cols));
        v.status({ source: "CVM IPE · SEC EDGAR", ingested: d.status?.cvm?.fetched_at ?? d.status?.sec?.last_ok,
                   base: `${rows.length} ${t("alertas", "alerts")} · ${d.unread_count} ${t("não lidos", "unread")}`,
                   badge: d.status?.cvm?.stale ? "stale" : "fresh", badgeText: d.unread_count ? `${d.unread_count} ${t("novos", "new")}` : t("em dia", "up to date") });
      } catch (e) {
        if (first) showError(v, e);
      }
      first = false;
    };
    await paint();
    v.every(60_000, paint, { when: () => !!v.body.querySelector("table.grid, .empty") });
  },
});
