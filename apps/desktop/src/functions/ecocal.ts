// CAL (aliases ECO, WECO) — PersonalBB Economic Calendars. One row per release in the terminal's calendar layout:
// the crimson bar (1) Calendars ▾ · 2) Alerts · 3) Export ▾ · 4) Settings ▾ … Economic Calendars), the amber region
// field with 6) Browse, a live clock and the from – to dates, then the region and category pickers, the active calendar
// and View ◉ Agenda ○ Weekly. Agenda: numbered rows "Date Time | Flag | C | R | Event | Period | Surv(M) | Actual |
// Prior | Revised | Source", past rows on black, upcoming ones on grey, scrolled to the next release; Weekly: one column
// per day. A row opens the release history drawer (GET /api/calendar/event): past releases, actual vs survey chart,
// SERIES / SURP / alert. Release alerts (reminder before, actual posted, surprise above a threshold) live in
// localStorage and fire while the app is open. Pure logic: ecocal-core.ts. Worker: econcal.py, globalcal.py,
// ecocal.py (docs/econ-eco.md).
import { api, qs } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { bilingual, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { NOTIFY_OPEN } from "../notify";
import { chevron, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { ExportData, View } from "../types";
import { el, fill, loading, showError, sourceBadge, toast, toTsv } from "../ui";
import { check, docDialog, field, input } from "./docdialog";
import * as C from "./ecocal-core";
import { svgBox } from "./macrokit";
import "./ecocal.css";

type Ev = C.CalEvent & { category_src?: string | null; currency?: string | null; market_title?: string | null; fxs_ratio_deviation?: number | null };

const PREFS_KEY = "pbb.eco.prefs";
const CALS_KEY = "pbb.eco.cals";
const ALERTS_KEY = "pbb.eco.alerts";
const VIEW_KEY = "pbb.eco.view";
/** Row numbers start after the screen's own keys (1–4 menus, 5 region field, 6 Browse). */
const ROW0 = 7;

interface Prefs { tz: string; hide: string[]; surveyOnly: boolean }
const loadPrefs = (): Prefs => ({ tz: "terminal", hide: [], surveyOnly: false, ...load<Partial<Prefs>>(PREFS_KEY, {}) });
const savePrefs = (p: Prefs) => save(PREFS_KEY, p);
const lang = (): C.Lang => (settings.lang === "en" ? "en" : "pt");
const L = (p: C.Pair | readonly [string, string]) => (settings.lang === "en" ? p[1] : p[0]);
const dec = (): "." | "," => (settings.lang === "en" ? "." : ",");
const fmt = (x: C.Val | null | undefined, digits?: number | null) => C.fmtVal(x, digits, dec());

/** The agenda's columns: id, pt, en, cell class; `opt` columns can be switched off in Settings. */
const COLS: { id: string; pt: string; en: string; cls: string; opt?: boolean; tip?: [string, string] }[] = [
  { id: "dt", pt: "Data Hora", en: "Date Time", cls: "eco-dt" },
  { id: "flag", pt: "Band.", en: "Flag", cls: "eco-fl", opt: true },
  { id: "c", pt: "C", en: "C", cls: "eco-c", opt: true, tip: ["País (código ISO)", "Country (ISO code)"] },
  { id: "r", pt: "R", en: "R", cls: "eco-r", opt: true, tip: ["Relevância, 1–4 barras (proxy: volatilidade da FXStreet ou importância dos feeds + 1)",
                                                               "Relevance, 1–4 bars (proxy: FXStreet volatility or the feeds' importance + 1)"] },
  { id: "event", pt: "Evento", en: "Event", cls: "eco-ev" },
  { id: "period", pt: "Período", en: "Period", cls: "eco-per", opt: true, tip: ["Período de referência (P = preliminar, F = final)", "Reference period (P = preliminary, F = final)"] },
  { id: "surv", pt: "Cons(M)", en: "Surv(M)", cls: "eco-n eco-sv", opt: true, tip: ["Consenso: mediana Focus, consenso FXStreet, projeção TradingView ou ForexFactory (a fonte de cada valor no tooltip)",
                                                                                       "Survey: Focus median, FXStreet consensus, TradingView forecast or ForexFactory (each value's source in its tooltip)"] },
  { id: "actual", pt: "Atual", en: "Actual", cls: "eco-n eco-ac", opt: true, tip: ["Verde/vermelho = acima/abaixo do consenso", "Green/red = above/below the survey"] },
  { id: "prior", pt: "Anterior", en: "Prior", cls: "eco-n eco-pr", opt: true, tip: ["Anterior como divulgado antes desta divulgação", "Prior as reported before this release"] },
  { id: "revised", pt: "Revisado", en: "Revised", cls: "eco-n eco-rv", opt: true, tip: ["O anterior revisado por esta divulgação (FXStreet)", "The prior as revised by this release (FXStreet)"] },
  { id: "src", pt: "Fonte", en: "Source", cls: "eco-src", opt: true, tip: ["Feeds de onde vêm os números da linha", "Feeds the row's figures come from"] },
];

// ------------------------------------------------------------------ worker vocabularies (cached for the session)

let regionsNow: C.Regions = C.fallbackRegions();
let regionsP: Promise<C.Regions> | null = null;
function loadRegions(): Promise<C.Regions> {
  regionsP ??= api<C.Regions>("/api/calendar/regions").then((r) => {
    if (r?.tree?.length && r.countries) regionsNow = r;
    return regionsNow;
  }, () => { regionsP = null; return regionsNow; });
  return regionsP;
}
interface PresetsApi { presets?: { id: string; name: C.Pair; query?: Record<string, string>; note?: string | null }[]; categories?: { id: string; name: C.Pair }[] }
let presetsApi: PresetsApi | null = null;
let presetsP: Promise<PresetsApi | null> | null = null;
function loadPresets(): Promise<PresetsApi | null> {
  presetsP ??= api<PresetsApi>("/api/calendar/presets").then((d) => (presetsApi = d), () => { presetsP = null; return null; });
  return presetsP;
}
const catName = (id: string) => L(presetsApi?.categories?.find((c) => c.id === id)?.name ?? C.CATEGORY_NAMES[id] ?? [id, id]);
const countryName = (code: string) => (regionsNow.countries[code] ? L(regionsNow.countries[code].name) : code);

// ------------------------------------------------------------------ small marks

const SVGNS = "http://www.w3.org/2000/svg";
function icon(d: string, cls: string, vb = "0 0 16 16"): SVGSVGElement {
  const s = document.createElementNS(SVGNS, "svg");
  s.setAttribute("viewBox", vb);
  s.setAttribute("aria-hidden", "true");
  s.setAttribute("class", cls);
  const p = document.createElementNS(SVGNS, "path");
  p.setAttribute("d", d);
  s.append(p);
  return s;
}
const calIcon = () => icon("M2.5 3.5h11v10h-11zM2.5 6.5h11M5 2v3M11 2v3M5 9h2M9 9h2M5 11.5h2", "eco-ico");
const findIcon = () => icon("M7 2.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9zM10.3 10.3 14 14M7 5v4M5 7h4", "eco-ico");
const bellIcon = () => icon("M8 2.2c-2.3 0-3.8 1.8-3.8 4v2.6L3 10.6v.8h10v-.8l-1.2-1.8V6.2c0-2.2-1.5-4-3.8-4zM6.6 12.6a1.5 1.5 0 0 0 2.8 0", "eco-ico eco-bell-i");

/** The 1–4 relevance bars (lit up to n). */
function bars(n: number, title?: string): SVGSVGElement {
  const s = document.createElementNS(SVGNS, "svg");
  s.setAttribute("viewBox", "0 0 15 12");
  s.setAttribute("class", "eco-bars");
  if (title) {
    const tt = document.createElementNS(SVGNS, "title");
    tt.textContent = title;
    s.append(tt);
  }
  C.relBars(n).forEach((on, i) => {
    const r = document.createElementNS(SVGNS, "rect");
    r.setAttribute("x", String(i * 4));
    r.setAttribute("y", String(12 - (i + 1) * 3));
    r.setAttribute("width", "3");
    r.setAttribute("height", String((i + 1) * 3));
    r.setAttribute("class", on ? "on" : "off");
    s.append(r);
  });
  return s;
}

/** A country's flag (marks.ts), or a globe for the world aggregate. */
function cflag(code: string, title?: string): HTMLElement {
  if (code === "WLD") {
    const s = el("span", { class: "flag flag-x eco-globe", title, "aria-hidden": "true" });
    s.append(icon("M8 1.8a6.2 6.2 0 1 1 0 12.4A6.2 6.2 0 0 1 8 1.8zM1.8 8h12.4M8 1.8c-2 2-2 10.4 0 12.4M8 1.8c2 2 2 10.4 0 12.4", "eco-ico"));
    return s;
  }
  return flag(code, title);
}

// ------------------------------------------------------------------ release alerts (module level: they outlive the panel)

const loadAlerts = () => load<C.EcoAlert[]>(ALERTS_KEY, []);
function saveAlerts(list: C.EcoAlert[]) {
  save(ALERTS_KEY, list);
  dispatchEvent(new CustomEvent("pbb:eco-alerts"));
}
let alertTimer = 0;
let checking = false;
const lastPoll = new Map<string, number>();

/** Starts the 30-second alert clock (once per window) when there is an alert still to fire. */
function startAlerts() {
  if (alertTimer || !loadAlerts().some((a) => !a.done)) return;
  alertTimer = window.setInterval(() => void checkAlerts(), 30_000);
  window.setTimeout(() => void checkAlerts(), 1500);
}

const alertCmd = (a: C.EcoAlert) => `CAL ${a.country === "EU" ? C.EZ : a.country} @${a.date}`;
const alertWhen = (a: C.EcoAlert, tz: string) => (a.at ? `${C.monthDay(C.localParts(a.at, tz).ymd, lang())} ${C.localParts(a.at, tz).hm}` : C.monthDay(a.date, lang()));

/** Reminders that are due, then the actual of the released ones (one calendar request per country and day, every 2
 *  minutes at most; the worker caches the current week for 20 minutes). */
async function checkAlerts() {
  if (checking) return;
  checking = true;
  try {
    const now = Date.now();
    const tz = C.resolveTz(loadPrefs().tz, settings.tz);
    const list = loadAlerts();
    let changed = false;
    for (const a of list) {
      if (C.reminderDue(a, now)) {
        a.firedBefore = new Date(now).toISOString();
        changed = true;
        notice(t(`Em ${a.before} min: ${a.country} ${a.title[0]}`, `In ${a.before} min: ${a.country} ${a.title[1]}`),
          [a.period, `${alertWhen(a, tz)} (${C.tzShort(tz)})`, a.survey ? `${t("consenso", "survey")} ${fmt(a.survey, a.digits)}` : null,
           a.prior ? `${t("anterior", "prior")} ${fmt(a.prior, a.digits)}` : null].filter(Boolean).join(" · "), alertCmd(a));
      } else if (C.reminderMissed(a, now)) {
        a.firedBefore = "missed";
        changed = true;
      }
      if (!a.onActual && a.firedBefore && !a.done) { a.done = "fired"; changed = true; }
      if (C.actualExpired(a, now)) { a.done = "expired"; changed = true; }
    }
    if (changed) saveAlerts(list);
    const groups = new Map<string, C.EcoAlert[]>();
    for (const a of list.filter((x) => C.actualPending(x, now))) groups.set(`${a.country}|${a.date}`, [...(groups.get(`${a.country}|${a.date}`) ?? []), a]);
    for (const [k, mine] of groups) {
      if (now - (lastPoll.get(k) ?? 0) < 120_000) continue;
      lastPoll.set(k, now);
      const [cc, day] = k.split("|");
      let d: { events?: Ev[] };
      try {
        d = await api(`/api/calendar?${qs({ from: day, to: day, region: "GLOBAL", countries: cc, feeds: "all" })}`);
      } catch { continue; }
      const fresh = loadAlerts();
      let ch = false;
      for (const m of mine) {
        const a = fresh.find((x) => x.id === m.id);
        if (!a || !C.actualPending(a, Date.now())) continue;
        const row = C.findAlertRow(a, d.events ?? []);
        const j = C.judgeActual(a, row);
        if (j.action === "wait" || !row) continue;
        a.firedActual = new Date().toISOString();
        a.done = j.action === "fire" ? "fired" : "below";
        ch = true;
        if (j.action !== "fire") continue;
        const s = C.surveyOf(row);
        const surp = j.surprise == null ? null : `${j.surprise > 0 ? "+" : ""}${fmt({ value: j.surprise, unit: row.actual?.unit, scale: row.actual?.scale }, row.digits)}`;
        notice(`${a.country} ${L(a.title)}: ${fmt(row.actual, row.digits)}`,
          [s ? `${t("consenso", "survey")} ${fmt(s, row.digits)}` : t("sem consenso", "no survey"), surp ? `${t("surpresa", "surprise")} ${surp}` : null,
           row.prior?.value != null ? `${t("anterior", "prior")} ${fmt(row.prior, row.digits)}` : null, row.source ? `${t("fonte", "source")}: ${row.source}` : null]
            .filter(Boolean).join(" · "), alertCmd(a));
      }
      if (ch) saveAlerts(fresh);
    }
  } finally {
    checking = false;
  }
}

/** A notice: the system notification while the app is in the background (when allowed), else a card in the app's
 *  notice stack (shell.css .ntf). A click opens CAL on the release's country and week. */
function notice(title: string, body: string, cmd: string) {
  const open = () => { window.focus(); dispatchEvent(new CustomEvent(NOTIFY_OPEN, { detail: cmd })); };
  if (typeof Notification !== "undefined" && Notification.permission === "granted" && (document.hidden || !document.hasFocus())) {
    try {
      const n = new Notification(title, { body, tag: `pbb-eco-${title}` });
      n.onclick = () => { n.close(); open(); };
      return;
    } catch { /* WebViews that expose the API but refuse to construct: the card below */ }
  }
  let stack = document.querySelector<HTMLElement>(".ntf-stack");
  if (!stack) {
    stack = el("div", { class: "ntf-stack", role: "region", "aria-live": "polite", "aria-label": t("Avisos", "Notices") });
    document.body.append(stack);
  }
  let timer = 0;
  const close = () => { clearTimeout(timer); card.remove(); };
  const arm = () => { timer = window.setTimeout(close, 45_000); };
  const card: HTMLElement = el("div", { class: "ntf eco-ntf", title: t("Abrir no CAL", "Open in CAL"), onclick: () => { close(); open(); },
                                        onmouseenter: () => clearTimeout(timer), onmouseleave: arm },
    el("button", { type: "button", class: "ntf-open" }, title), body ? el("p", {}, body) : null,
    el("button", { type: "button", class: "ntf-x", title: t("Dispensar", "Dismiss"), "aria-label": t("Dispensar aviso", "Dismiss notice"),
                   onclick: (e: Event) => { e.stopPropagation(); close(); } }, "×"));
  stack.append(card);
  arm();
}

/** Alert window for a row (new or existing alert) or for a stored alert. */
function alertDialog(v: View, e: Ev | null, a0: C.EcoAlert | null) {
  const country = e?.country ?? a0!.country;
  const title = e?.title ?? a0!.title;
  const period = e ? C.periodLabel(e, lang()) : a0?.period ?? "";
  const at = e?.at ?? a0?.at ?? null;
  const tz = C.resolveTz(loadPrefs().tz, settings.tz);
  const unit = e?.actual?.unit ?? C.surveyOf(e ?? ({} as Ev))?.unit ?? a0?.survey?.unit ?? null;
  const scale = e?.actual?.scale ?? C.surveyOf(e ?? ({} as Ev))?.scale ?? a0?.survey?.scale ?? null;
  const before = check(t("Lembrar antes da divulgação", "Remind me before the release"), a0 ? a0.before != null : !!at);
  const mins = input(String(a0?.before ?? 5), { type: "number", min: "0", max: "1440", step: "1", class: "field sm dd-in eco-al-num" });
  const onAct = check(t("Avisar quando o resultado sair", "Notify when the actual is posted"), a0 ? a0.onActual : true);
  const thr = input(a0?.threshold != null ? String(a0.threshold) : "", { type: "text", inputmode: "decimal", placeholder: t("qualquer", "any"), class: "field sm dd-in eco-al-num" });
  if (!at) { before.box.checked = false; before.box.disabled = true; mins.disabled = true; }
  const whenTxt = at ? `${C.monthDay(C.localParts(at, tz).ymd, lang())} ${C.localParts(at, tz).hm} (${C.tzShort(tz)})` : t("horário não divulgado", "time not published");
  const d = docDialog(v, t("Alerta de divulgação", "Release alert"), [
    el("div", { class: "eco-al-ev" }, cflag(country), el("b", {}, `${country} ${L(title)}`), period ? el("span", { class: "eco-al-per" }, period) : null),
    el("div", { class: "eco-al-when" }, whenTxt),
    before.row, field(t("Minutos antes", "Minutes before"), mins),
    onAct.row,
    field(t("Limite de surpresa", "Surprise threshold"), thr,
          `|${t("atual − consenso", "actual − survey")}| ≥ ${t("limite, nas unidades da linha", "threshold, in the row's units")}${unit || scale ? ` (${[unit, scale ? String(scale).toLowerCase() : null].filter(Boolean).join(" ")})` : ""}; ${t("vazio = qualquer resultado", "empty = any actual")}`),
    el("p", { class: "eco-al-note" }, t(
      "Os avisos disparam enquanto o PersonalBB estiver aberto: cartão no app e, com o app em segundo plano, notificação do sistema (se permitida). O resultado é lido do calendário a cada 2 minutos depois do horário (o feed pode atrasar até ~20 min).",
      "Notices fire while PersonalBB is open: a card in the app and, with the app in the background, a system notification (when allowed). The actual is read from the calendar every 2 minutes after the release time (the feed may lag up to ~20 min).")),
  ], [
    { label: t("Salvar", "Save"), primary: true, run: () => {
      const b = before.box.checked ? Math.max(0, Math.min(1440, Math.round(Number(mins.value) || 0))) : null;
      const raw = thr.value.trim().replace(",", ".");
      const th = raw === "" ? null : Math.abs(Number(raw));
      if (th != null && !Number.isFinite(th)) { d.error(t("Limite inválido", "Invalid threshold")); return false; }
      if (b == null && !onAct.box.checked) { d.error(t("Escolha pelo menos um aviso", "Pick at least one notice")); return false; }
      const a: C.EcoAlert = e
        ? { ...C.alertFor(e, { before: b, onActual: onAct.box.checked, threshold: th, period }), created: a0?.created ?? new Date().toISOString() }
        : { ...a0!, before: b, onActual: onAct.box.checked, threshold: th, firedBefore: b !== a0!.before ? null : a0!.firedBefore,
            done: a0!.done === "expired" || a0!.firedActual ? a0!.done : null };
      saveAlerts([...loadAlerts().filter((x) => x.id !== a.id), a]);
      if (typeof Notification !== "undefined" && Notification.permission === "default") void Notification.requestPermission().catch(() => "denied");
      startAlerts();
      toast(t("Alerta salvo", "Alert saved"));
    } },
    ...(a0 ? [{ label: t("Excluir", "Delete"), run: () => { saveAlerts(loadAlerts().filter((x) => x.id !== a0.id)); toast(t("Alerta excluído", "Alert deleted")); } }] : []),
    { label: t("Cancelar", "Cancel"), run: () => {} },
  ]);
}

startAlerts();

// ------------------------------------------------------------------ the custom scroll gutter (▲ track ▼)

function gutter(scroller: HTMLElement, v: View): { el: HTMLElement; paint: () => void } {
  const thumb = el("div", { class: "eco-thumb" });
  const track = el("div", { class: "eco-track" }, thumb);
  const step = (n: number) => scroller.scrollBy({ top: n * scroller.clientHeight * 0.25 });
  const up = el("button", { type: "button", class: "eco-gb", tabindex: "-1", title: t("Rolar para cima", "Scroll up"), onclick: () => step(-1) }, "▲");
  const dn = el("button", { type: "button", class: "eco-gb", tabindex: "-1", title: t("Rolar para baixo", "Scroll down"), onclick: () => step(1) }, "▼");
  const paint = () => {
    const h = scroller.scrollHeight, c = scroller.clientHeight, tr = track.clientHeight;
    if (h <= c + 1 || tr < 10) { thumb.hidden = true; return; }
    thumb.hidden = false;
    const th = Math.max(18, (tr * c) / h);
    thumb.style.height = `${th}px`;
    thumb.style.top = `${((tr - th) * scroller.scrollTop) / (h - c)}px`;
  };
  track.addEventListener("mousedown", (e) => {
    if (e.target !== track) return;
    step(e.offsetY < thumb.offsetTop ? -3 : 3);
  });
  thumb.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const y0 = e.clientY, top0 = scroller.scrollTop;
    const move = (m: MouseEvent) => {
      const h = scroller.scrollHeight, c = scroller.clientHeight, room = track.clientHeight - thumb.offsetHeight;
      if (room > 0) scroller.scrollTop = top0 + ((m.clientY - y0) * (h - c)) / room;
    };
    const upH = () => { removeEventListener("mousemove", move); removeEventListener("mouseup", upH); };
    addEventListener("mousemove", move);
    addEventListener("mouseup", upH);
  });
  scroller.addEventListener("scroll", paint, { passive: true });
  const ro = new ResizeObserver(paint);
  ro.observe(scroller);
  v.onDispose(() => ro.disconnect());
  return { el: el("div", { class: "eco-gut" }, up, track, dn), paint };
}

// ------------------------------------------------------------------ CAL

register({
  name: "CAL",
  title: ["Calendários econômicos", "Economic Calendars"],
  aliases: ["ECO", "WECO"],
  usage: "CAL [BR|US|GLOBAL|<país>|<região>|<grupo: G7 G20 EU27 EA EM BRICS>…] [SEMANA|2SEM|MES|PASSADO] [@AAAA-MM-DD|AAAA-MM-DD..AAAA-MM-DD] [ALTA|MEDIA|TODOS|R1–R4] [CB|INFLATION|LABOR…] [AGENDA|WEEKLY] [OFICIAL]",
  examples: ["CAL", "CAL G7", "CAL US FR DE JP", "CAL GLOBAL CB", "CAL EA R3 WEEKLY", "CAL US OFICIAL"],
  help: [
    "Calendários econômicos do mundo, uma linha por divulgação: data e hora no fuso escolhido, bandeira, país, relevância (1–4 barras; proxy: volatilidade da FXStreet ou importância dos feeds + 1), evento, período de referência (P = preliminar, F = final), consenso, atual (verde/vermelho = acima/abaixo do consenso), anterior como divulgado e anterior revisado. Fontes: as oficiais do Brasil e dos EUA (IBGE, BCB — Copom e Focus —, FRED, Fed) prevalecem; os calendários de mercado TradingView, FXStreet e ForexFactory (não oficiais, uso pessoal) completam ~49 países, cada linha com a sua fonte e cada valor com a dele (tooltip e coluna Fonte). 1) Calendários: os embutidos (todas as divulgações, bancos centrais, leilões de títulos, market moving, Brasil, EUA, zona do euro, G7) e os seus, salvos com nome (renomear, excluir). 2) Alertas: aviso N minutos antes, quando o resultado sair ou só se a surpresa passar de um limite — disparam enquanto o app estiver aberto. 3) Exportar: CSV, área de transferência e arquivo de calendário (.ics) das linhas visíveis. 4) Configurações: fuso (terminal, computador, Nova York, Londres, Tóquio, São Paulo), colunas, relevância mínima, só com consenso, só fontes oficiais. Digite uma região (país, região ou grupo; vírgulas para vários, + para acrescentar) ou use 6) Procurar; as datas De–Até aceitam qualquer período de até 200 dias (‹ › mudam de período). Agenda: lista numerada aberta na próxima divulgação (<n> <GO> abre a linha); Semanal: uma coluna por dia (clique no dia para a agenda só dele). Uma linha abre o histórico do indicador: consenso, atual, anterior, revisado, surpresa e surpresa padronizada (z, sem look-ahead), gráfico atual × consenso e atalhos SERIES, SURP e alerta. As caudas antigas continuam valendo: CAL GLOBAL, CAL EU, CAL ALTA, CAL US OFICIAL, CAL MES, CAL @AAAA-MM-DD.",
    "World economic calendars, one row per release: date and time in the chosen time zone, flag, country, relevance (1–4 bars; proxy: FXStreet volatility or the feeds' importance + 1), event, reference period (P = preliminary, F = final), survey, actual (green/red = above/below the survey), prior as reported and revised prior. Sources: the official Brazil and US ones (IBGE, BCB — Copom and Focus —, FRED, Fed) prevail; the market calendars TradingView, FXStreet and ForexFactory (unofficial, personal use) complete ~49 countries, each row with its source and each value with its own (tooltip and Source column). 1) Calendars: the built-in ones (all releases, central banks, bond auctions, market moving, Brazil, US, euro area, G7) and yours, saved by name (rename, delete). 2) Alerts: a notice N minutes before, when the actual is posted or only when the surprise passes a threshold — they fire while the app is open. 3) Export: CSV, clipboard and calendar file (.ics) of the visible rows. 4) Settings: time zone (terminal, computer, New York, London, Tokyo, São Paulo), columns, minimum relevance, survey only, official sources only. Type a region (country, region or group; commas for several, + to add) or use 6) Browse; the From–To dates take any period up to 200 days (‹ › move by one period). Agenda: a numbered list opened at the next release (<n> <GO> opens the row); Weekly: one column per day (click a day for its agenda). A row opens the indicator's history: survey, actual, prior, revised, surprise and standardised surprise (z, no look-ahead), an actual vs survey chart and SERIES, SURP and alert shortcuts. The old tails still work: CAL GLOBAL, CAL EU, CAL ALTA, CAL US OFICIAL, CAL MES, CAL @YYYY-MM-DD.",
  ],
  async render(v) {
    const lg = lang();
    const prefs = loadPrefs();
    const tz = C.resolveTz(prefs.tz, settings.tz);
    let R = regionsNow;
    const known = () => C.regionIds(R);
    const P = C.parseTails(v.ctx.tails, known());
    const nowIso = () => new Date().toISOString();
    const today = C.localParts(nowIso(), tz).ymd;
    const W = C.windowOf(P, today);
    const view: "agenda" | "weekly" = P.view ?? load<"agenda" | "weekly">(VIEW_KEY, "agenda");
    const rel = P.rel ?? 1;
    const def: C.CalDef = { ids: P.ids, cats: P.cats, rel };
    const official = P.official;
    const hidden = new Set(prefs.hide);
    const st = { q: "", day: null as string | null, sel: null as string | null, drawer: null as string | null };
    let all: Ev[] = [];
    let shown: Ev[] = [];
    let srcInfo: Record<string, { ingested_at?: string | null; stale?: boolean; error?: string | null; note?: string }> = {};
    void loadPresets();

    const retail = (tails: string[]) => v.retail(tails);
    const applyDef = (d: C.CalDef) => retail(C.defTails(d, v.ctx.tails, known()));
    const setIds = (ids: string[]) => applyDef({ ...def, ids });
    const setRange = (from: string, to: string) => {
      if (from > to) [from, to] = [to, from];
      if (C.daysBetween(from, to) > C.MAX_SPAN_DAYS) { toast(t("Período máximo: 200 dias", "Longest period: 200 days")); to = C.addDays(from, C.MAX_SPAN_DAYS); }
      const keep = v.ctx.tails.filter((x) => !/^@\d{4}-\d{2}-\d{2}$/.test(x) && !/^\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}$/.test(x) && !C.RANGES.some((r) => r[0] === x.toUpperCase()));
      retail([...keep, `${from}..${to}`]);
    };
    const page = (dir: 1 | -1) => {
      if (P.from || P.range) return setRange(C.addDays(W.from, dir * W.step), C.addDays(W.to, dir * W.step));
      const keep = v.ctx.tails.filter((x) => !/^@\d{4}-\d{2}-\d{2}$/.test(x));
      retail([...keep, `@${C.addDays(W.from, dir * 7)}`]);
    };

    // ---- 1) Calendars ▾ 2) Alerts 3) Export ▾ 4) Settings ▾ … Economic Calendars
    const savedCals = () => load<C.SavedCal[]>(CALS_KEY, []);
    const current = () => C.matchCalendar(def, savedCals(), C.presetsFrom(presetsApi));
    const calendarsMenu = (): MenuItem[] => {
      const m = current();
      const presets = C.presetsFrom(presetsApi);
      const mine = savedCals();
      return [
        ...presets.map((p, i): MenuItem => ({ label: L(p.name), checked: m?.preset?.id === p.id, head: i === 0 ? t("Calendários embutidos", "Built-in calendars") : undefined,
                                              run: () => applyDef({ ids: p.ids, cats: p.cats, rel: p.rel }) })),
        ...(mine.length ? mine.map((c, i): MenuItem => ({ label: c.name, checked: m?.saved?.id === c.id, sep: i === 0, head: i === 0 ? t("Meus calendários", "My calendars") : undefined,
                                                          run: () => applyDef(c) }))
          : [{ label: t("(nenhum salvo)", "(none saved)"), disabled: true, sep: true, head: t("Meus calendários", "My calendars"), run: () => {} }]),
        { label: t("Salvar o atual como…", "Save current as…"), sep: true, run: saveAs },
        { label: t("Renomear o atual…", "Rename current…"), disabled: !m?.saved, run: () => m?.saved && renameCal(m.saved) },
        { label: t("Excluir o atual", "Delete current"), disabled: !m?.saved, run: () => m?.saved && deleteCal(m.saved) },
        { label: t("Surpresas macro (SURP)", "Macro surprises (SURP)"), sep: true, head: t("Funções relacionadas", "Related functions"), run: () => v.run("SURP") },
        { label: t("Estatísticas econômicas (ECON)", "Economic statistics (ECON)"), run: () => v.run("ECON") },
        { label: t("Bancos centrais (CENB)", "Central banks (CENB)"), run: () => v.run("CENB") },
      ];
    };
    const saveAs = () => {
      const name = input(current()?.saved?.name ?? "", { placeholder: t("Nome do calendário", "Calendar name"), maxlength: "60" });
      const d = docDialog(v, t("Salvar calendário", "Save calendar"), [
        field(t("Nome", "Name"), name),
        el("p", { class: "eco-al-note" }, t(`Guarda as regiões (${C.regionLabel(def.ids, R, lg)}), as categorias e a relevância mínima; as datas e a visão não fazem parte.`,
                                            `Keeps the regions (${C.regionLabel(def.ids, R, lg)}), categories and minimum relevance; dates and view are not part of it.`)),
      ], [{ label: t("Salvar", "Save"), primary: true, run: () => {
        if (!name.value.trim()) { d.error(t("Dê um nome", "Give it a name")); return false; }
        save(CALS_KEY, C.addCalendar(savedCals(), name.value, def));
        paintName();
        toast(t("Calendário salvo", "Calendar saved"));
      } }, { label: t("Cancelar", "Cancel"), run: () => {} }]);
    };
    const renameCal = (c: C.SavedCal) => {
      const name = input(c.name, { maxlength: "60" });
      docDialog(v, t("Renomear calendário", "Rename calendar"), [field(t("Nome", "Name"), name)], [
        { label: t("Renomear", "Rename"), primary: true, run: () => { save(CALS_KEY, C.renameCalendar(savedCals(), c.id, name.value)); paintName(); } },
        { label: t("Cancelar", "Cancel"), run: () => {} }]);
    };
    const deleteCal = (c: C.SavedCal) => docDialog(v, t("Excluir calendário", "Delete calendar"),
      [el("p", {}, t(`Excluir “${c.name}”?`, `Delete “${c.name}”?`))],
      [{ label: t("Excluir", "Delete"), primary: true, run: () => { save(CALS_KEY, C.removeCalendar(savedCals(), c.id)); paintName(); } },
       { label: t("Cancelar", "Cancel"), run: () => {} }]);

    const alertsMenu = (): MenuItem[] => {
      const list = loadAlerts().sort((a, b) => (a.at ?? a.date).localeCompare(b.at ?? b.date));
      const selRow = shown.find((e) => e.id === st.sel);
      const state = (a: C.EcoAlert) => (a.done === "fired" ? t("disparado", "fired") : a.done === "below" ? t("abaixo do limite", "below threshold")
        : a.done === "expired" ? t("sem resultado", "no actual seen") : t("ativo", "active"));
      const what = (a: C.EcoAlert) => [a.before != null ? t(`${a.before} min antes`, `${a.before} min before`) : null,
        a.onActual ? (a.threshold != null ? `|${t("surpresa", "surprise")}| ≥ ${a.threshold}` : t("resultado", "actual")) : null].filter(Boolean).join(" + ");
      const perm = typeof Notification === "undefined" ? null : Notification.permission;
      return [
        ...(list.length ? list.map((a, i): MenuItem => ({ label: `${alertWhen(a, tz)}  ${a.country} ${L(a.title)} — ${what(a)} · ${state(a)}`,
                                                         head: i === 0 ? t(`Alertas de divulgação (${list.length})`, `Release alerts (${list.length})`) : undefined,
                                                         run: () => alertDialog(v, null, a) }))
          : [{ label: t("Nenhum alerta. Selecione uma linha e use “Novo alerta”, ou o sino da linha.", "No alerts. Select a row and use “New alert”, or the row's bell."),
               disabled: true, head: t("Alertas de divulgação", "Release alerts"), run: () => {} }]),
        { label: selRow ? t(`Novo alerta: ${selRow.country} ${selRow.title[0]}`, `New alert: ${selRow.country} ${selRow.title[1]}`) : t("Novo alerta (selecione uma linha)", "New alert (select a row)"),
          sep: true, disabled: !selRow, run: () => selRow && alertDialog(v, selRow, loadAlerts().find((x) => x.id === selRow.id) ?? null) },
        { label: t("Remover os encerrados", "Remove settled alerts"), disabled: !list.some((a) => a.done), run: () => saveAlerts(loadAlerts().filter((a) => !a.done)) },
        { label: perm === "granted" ? t("Notificações do sistema: permitidas", "System notifications: allowed")
            : perm === "denied" ? t("Notificações do sistema: bloqueadas (só cartões no app)", "System notifications: blocked (in-app cards only)")
            : perm === "default" ? t("Permitir notificações do sistema…", "Allow system notifications…") : t("Notificações do sistema indisponíveis", "System notifications unavailable"),
          disabled: perm !== "default", run: () => { void Notification.requestPermission().catch(() => "denied"); } },
      ];
    };

    const exportData = (): ExportData => ({
      name: `calendario_${W.from}_${W.to}`,
      header: ["data_hora_utc", "data_local", "hora_local", "pais", "evento", "periodo", "relevancia", "categoria", "consenso", "fonte_consenso", "atual", "anterior",
               "revisado", "unidade", "escala", "fonte", "chave"],
      rows: shown.map((e) => {
        const s = C.surveyOf(e);
        const p = e.at ? C.localParts(e.at, tz) : null;
        const u = e.actual ?? s ?? e.prior;
        return [e.at, p?.ymd ?? e.date, p && e.time_known !== false ? p.hm : null, e.country, L(e.title), C.periodLabel(e, lg) || null, C.relevanceOf(e), e.category ?? null,
                s?.value ?? null, s?.source ?? null, e.actual?.value ?? null, e.prior?.value ?? null, e.revised?.value ?? null, u?.unit ?? null, u?.scale ?? null,
                e.source ?? null, e.event_key ?? null];
      }),
    });
    const exportMenu = (): MenuItem[] => [
      { label: "Excel (.csv)", disabled: !shown.length || !v.exportCsv, run: () => v.exportCsv?.() },
      { label: t("Área de transferência (TSV)", "Clipboard (TSV)"), disabled: !shown.length,
        run: () => navigator.clipboard?.writeText(toTsv(exportData())).then(() => toast(t("Linhas copiadas (TSV)", "Rows copied (TSV)")),
          () => toast(t("A área de transferência recusou a cópia", "The clipboard refused the copy"))) },
      { label: t("Calendário (.ics) das linhas visíveis", "Calendar file (.ics) of the visible rows"), disabled: !shown.length, run: () => {
        const name = nameLabel();
        const blob = new Blob([C.icsText(shown, { lang: lg, name: `PersonalBB · ${name}` })], { type: "text/calendar;charset=utf-8" });
        const a = el("a", { href: URL.createObjectURL(blob), download: `calendario_${W.from}_${W.to}.ics` });
        document.body.append(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
        toast(t(`${shown.length} eventos exportados (.ics)`, `${shown.length} events exported (.ics)`));
      } },
    ];

    let setBtn: HTMLElement;
    const reopenSettings = () => setTimeout(() => setBtn.click());
    const settingsMenu = (): MenuItem[] => {
      const p = loadPrefs();
      const setP = (q: Partial<Prefs>, redraw: boolean) => { savePrefs({ ...p, ...q }); if (redraw) v.retail(v.ctx.tails); };
      return [
        ...C.TZ_CHOICES.map(([id, pt, en, zone], i): MenuItem => ({
          label: `${t(pt, en)}${zone === null ? ` (${settings.tz})` : zone === "local" ? ` (${C.resolveTz("local", settings.tz)})` : ""}`, checked: p.tz === id,
          head: i === 0 ? t("Fuso horário", "Time zone") : undefined, run: () => setP({ tz: id }, true) })),
        ...COLS.filter((c) => c.opt).map((c, i): MenuItem => ({ label: t(c.pt, c.en), checked: !hidden.has(c.id), sep: i === 0, head: i === 0 ? t("Colunas", "Columns") : undefined,
          run: () => { if (hidden.has(c.id)) hidden.delete(c.id); else hidden.add(c.id); setP({ hide: [...hidden] }, false); draw(true); reopenSettings(); } })),
        ...[1, 2, 3, 4].map((n, i): MenuItem => ({ label: n === 1 ? t("Todas (1+ barra)", "All (1+ bar)") : n === 4 ? t("Só alta (4 barras)", "High only (4 bars)") : t(`${n}+ barras`, `${n}+ bars`),
          checked: rel === n, sep: i === 0, head: i === 0 ? t("Relevância mínima", "Minimum relevance") : undefined, run: () => applyDef({ ...def, rel: n }) })),
        { label: t("Só eventos com consenso", "Only events with a survey"), checked: p.surveyOnly, sep: true, run: () => { prefs.surveyOnly = !p.surveyOnly; setP({ surveyOnly: !p.surveyOnly }, false); draw(true); } },
        { label: t("Só fontes oficiais (IBGE, BCB, FRED, Fed)", "Official sources only (IBGE, BCB, FRED, Fed)"), checked: official,
          disabled: P.ids.some((x) => x !== "BR" && x !== "US"),
          run: () => retail(official ? v.ctx.tails.filter((x) => !/^OFF?ICIAL$/i.test(x)) : [...v.ctx.tails, "OFICIAL"]) },
        ...C.RANGES.map(([tail, pt, en], i): MenuItem => ({ label: t(pt, en), checked: !P.from && (P.range ?? "SEMANA") === tail, sep: i === 0, head: i === 0 ? t("Período", "Period") : undefined,
          run: () => retail([...v.ctx.tails.filter((x) => !C.RANGES.some((r) => r[0] === x.toUpperCase()) && !/^\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}$/.test(x)), ...(tail === "SEMANA" ? [] : [tail])]) })),
        { label: t("Período anterior", "Previous period"), run: () => page(-1) },
        { label: t("Próximo período", "Next period"), run: () => page(1) },
        { label: t("Restaurar padrões", "Restore defaults"), sep: true, run: () => { savePrefs({ tz: "terminal", hide: [], surveyOnly: false }); save(VIEW_KEY, "agenda"); retail([]); } },
      ];
    };
    const acts = [
      menuAct(1, t("Calendários", "Calendars"), calendarsMenu),
      menuAct(2, t("Alertas", "Alerts"), alertsMenu, false),
      menuAct(3, t("Exportar", "Export"), exportMenu),
      (setBtn = menuAct(4, t("Configurações", "Settings"), settingsMenu)),
    ];

    // ---- row 1: region field + 6) Browse, the clock, from – to
    const regionIn = el("input", { class: "eco-region", type: "text", spellcheck: "false", autocomplete: "off", "aria-autocomplete": "list", "aria-expanded": "false",
      placeholder: t("Digite uma região", "Enter a region"), "aria-label": t("Região, país ou grupo", "Region, country or group"),
      title: t("País, região ou grupo (G7, G20, EU27, EA, EM, BRICS); vírgulas para vários; + no início acrescenta ao calendário",
               "Country, region or group (G7, G20, EU27, EA, EM, BRICS); commas for several; a leading + adds to the calendar") }) as HTMLInputElement;
    let sugg: HTMLElement | null = null;
    let suggItems: C.Suggestion[] = [];
    let suggSel = 0;
    const closeSugg = () => { sugg?.remove(); sugg = null; regionIn.setAttribute("aria-expanded", "false"); };
    const pickSuggestion = (s: C.Suggestion) => {
      closeSugg();
      const add = regionIn.value.trim().startsWith("+");
      regionIn.value = "";
      setIds(add ? [...new Set([...(P.ids.length ? P.ids : ["BR", "US"]).filter((x) => x !== "GLOBAL"), s.id])] : [s.id]);
    };
    const paintSugg = () => {
      if (!suggItems.length) return closeSugg();
      if (!sugg) { sugg = el("div", { class: "eco-sugg", role: "listbox" }); document.body.append(sugg); }
      const r = regionIn.getBoundingClientRect();
      Object.assign(sugg.style, { left: `${r.left}px`, top: `${r.bottom + 1}px`, minWidth: `${Math.max(260, r.width)}px` });
      regionIn.setAttribute("aria-expanded", "true");
      fill(sugg, ...suggItems.map((s, i) => el("div", { class: `eco-sg${i === suggSel ? " on" : ""}`, role: "option", "aria-selected": String(i === suggSel),
                                                       onmousedown: (e: Event) => { e.preventDefault(); pickSuggestion(s); } },
        s.kind === "country" ? cflag(s.codes[0]) : el("span", { class: "eco-sg-k" }, s.kind === "group" ? t("grupo", "group") : t("região", "region")),
        el("span", { class: "eco-sg-id" }, s.id), el("span", { class: "eco-sg-n" }, s.label),
        s.kind !== "country" ? el("span", { class: "eco-sg-c" }, `${s.codes.length} ${t("países", "countries")}`) : null)));
    };
    const applyTyped = () => {
      const txt = regionIn.value.trim();
      if (!txt) return;
      const add = txt.startsWith("+");
      const parts = txt.replace(/^\+/, "").split(/[,;]+|\s+(?=[A-Za-z]{2,6}(?:\s|$))/).map((x) => x.trim()).filter(Boolean);
      if (parts.length > 1) {
        const ids = parts.map((p) => C.suggestRegions(p, R, lg, 1)[0]).filter((s): s is C.Suggestion => !!s && (s.id.toLowerCase() === parts.find((q) => q.toLowerCase() === s.id.toLowerCase())?.toLowerCase() || true)).map((s) => s.id);
        if (!ids.length) return toast(t("Região desconhecida", "Unknown region"));
        regionIn.value = "";
        closeSugg();
        return setIds(add ? [...new Set([...(P.ids.length ? P.ids : ["BR", "US"]).filter((x) => x !== "GLOBAL"), ...ids])] : [...new Set(ids)]);
      }
      const s = suggItems[suggSel] ?? C.suggestRegions(txt, R, lg, 1)[0];
      if (s) pickSuggestion(s); else toast(t(`Região desconhecida: ${txt}`, `Unknown region: ${txt}`));
    };
    regionIn.addEventListener("input", () => { suggItems = C.suggestRegions(regionIn.value, R, lg); suggSel = 0; paintSugg(); });
    regionIn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (suggItems.length) { suggSel = (suggSel + (e.key === "ArrowDown" ? 1 : -1) + suggItems.length) % suggItems.length; paintSugg(); }
      } else if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); applyTyped(); }
      else if (e.key === "Escape") { e.stopPropagation(); closeSugg(); regionIn.value = ""; regionIn.blur(); }
    });
    regionIn.addEventListener("blur", () => setTimeout(closeSugg, 120));
    v.onDispose(closeSugg);

    const browseBtn = el("button", { type: "button", class: "btn eco-browse", "data-n": "6", title: t("Árvore de regiões, grupos e países (tecla 6)", "Tree of regions, groups and countries (key 6)") },
      el("span", { class: "scr-n" }, "6)"), t("Procurar", "Browse"));
    let brw: HTMLElement | null = null;
    const closeBrowse = () => { brw?.remove(); brw = null; browseBtn.classList.remove("open"); document.removeEventListener("mousedown", outBrowse, true); };
    const outBrowse = (e: Event) => { if (brw && !brw.contains(e.target as Node) && !browseBtn.contains(e.target as Node)) closeBrowse(); };
    const openBrowse = () => {
      if (brw) return closeBrowse();
      const nodes = [...R.tree.flatMap((n) => [n, ...(n.children ?? [])]), ...R.groups];
      const exp = C.expandRegion(P.ids, R);
      const checked = new Set<string>(exp ?? Object.keys(R.countries));
      let cur = nodes.find((n) => P.ids.length === 1 && n.id === P.ids[0]) ?? nodes.find((n) => n.kind === "region" && exp?.every((c) => n.codes.includes(c))) ?? nodes[0];
      const list = el("div", { class: "eco-brw-l", role: "tree" });
      const right = el("div", { class: "eco-brw-r" });
      const count = el("span", { class: "eco-brw-n" });
      const paintCount = () => { count.textContent = t(`${checked.size} selecionados`, `${checked.size} selected`); };
      const paintRight = () => {
        const codes = cur.codes.filter((c) => R.countries[c]);
        const allOn = codes.every((c) => checked.has(c));
        fill(right,
          el("div", { class: "eco-brw-h" }, el("b", {}, L(cur.name)), cur.note ? el("span", { class: "eco-brw-note", title: bilingual(cur.note) }, "ⓘ") : null,
            el("button", { type: "button", class: "btn sm", onclick: () => { codes.forEach((c) => (allOn ? checked.delete(c) : checked.add(c))); paintRight(); } },
              allOn ? t("Desmarcar todos", "Clear all") : t("Marcar todos", "Select all")),
            el("button", { type: "button", class: "btn sm primary", title: t("Usar só esta região/grupo", "Use only this region/group"), onclick: () => { closeBrowse(); setIds([cur.id === "WORLD" ? "GLOBAL" : cur.id]); } },
              t("Só esta", "Only this"))),
          el("div", { class: "eco-brw-cs" }, ...codes.map((c) => {
            const k = R.countries[c];
            const box = el("input", { type: "checkbox", class: "bb-check", checked: checked.has(c) }) as HTMLInputElement;
            box.addEventListener("change", () => { if (box.checked) checked.add(c); else checked.delete(c); paintCount(); });
            return el("label", { class: "eco-brw-c", title: [k.currency, k.official?.length ? `${t("oficial", "official")}: ${k.official.join(", ")}` : null,
                                                             k.feeds?.length ? `feeds: ${k.feeds.join(", ")}` : null].filter(Boolean).join(" · ") },
              box, cflag(c), el("span", { class: "eco-brw-cc" }, c), el("span", {}, L(k.name)),
              k.official?.length ? el("span", { class: "eco-brw-of" }, t("oficial", "official")) : null);
          })));
        paintCount();
      };
      const paintList = () => fill(list, ...nodes.map((n, i) => el("div", {
        class: `eco-brw-i${n === cur ? " on" : ""}${n.kind === "region" ? " lv1" : ""}${n.kind === "group" ? " grp" : ""}${i > 0 && n.kind === "group" && nodes[i - 1].kind !== "group" ? " sep" : ""}`,
        role: "treeitem", tabindex: "0", onclick: () => { cur = n; paintList(); paintRight(); }, ondblclick: () => { closeBrowse(); setIds([n.id === "WORLD" ? "GLOBAL" : n.id]); },
      }, L(n.name), el("span", { class: "eco-brw-k" }, String(n.codes.length)))));
      const applyChecked = () => {
        closeBrowse();
        const codes = [...checked];
        const whole = nodes.find((n) => n.codes.length === codes.length && n.codes.every((c) => checked.has(c)));
        if (whole) return setIds([whole.id === "WORLD" ? "GLOBAL" : whole.id]);
        if (!codes.length) return toast(t("Nenhum país marcado", "No country selected"));
        setIds(codes.map((c) => (c === "EU" ? C.EZ : c)));
      };
      brw = el("div", { class: "eco-brw", role: "dialog", "aria-label": t("Procurar regiões", "Browse regions"),
                        onkeydown: (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); closeBrowse(); } } },
        el("div", { class: "eco-brw-b" }, list, right),
        el("div", { class: "eco-brw-f" }, el("span", { class: "eco-brw-src" }, R.source ? bilingual(R.source) : t("Cobertura dos feeds", "Feed coverage")), count,
          el("button", { type: "button", class: "btn sm", onclick: closeBrowse }, t("Cancelar", "Cancel")),
          el("button", { type: "button", class: "btn sm primary", onclick: applyChecked }, t("Aplicar", "Apply"))));
      document.body.append(brw);
      const r = browseBtn.getBoundingClientRect();
      const w = Math.min(640, innerWidth - 16);
      Object.assign(brw.style, { left: `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`, top: `${r.bottom + 2}px`, width: `${w}px` });
      browseBtn.classList.add("open");
      paintList();
      paintRight();
      document.addEventListener("mousedown", outBrowse, true);
    };
    browseBtn.addEventListener("click", () => { void loadRegions().then((r) => { R = r; openBrowse(); }); });
    v.onDispose(closeBrowse);

    const clock = el("span", { class: "eco-clock", title: `${tz} (${C.tzShort(tz)})` }, C.localParts(nowIso(), tz).hms);
    const dateField = (iso: string, which: "from" | "to") => {
      const txt = el("input", { class: "eco-date-in", type: "text", spellcheck: "false", value: C.shortDate(iso, lg),
                                "aria-label": which === "from" ? t("De", "From") : t("Até", "To"),
                                title: lg === "en" ? "MM/DD/YY or YYYY-MM-DD" : "DD/MM/AA ou AAAA-MM-DD" }) as HTMLInputElement;
      const nat = el("input", { class: "eco-date-nat", type: "date", value: iso, tabindex: "-1", "aria-hidden": "true" }) as HTMLInputElement;
      const set = (x: string | null) => {
        if (!x) { txt.classList.add("bad"); return; }
        txt.classList.remove("bad");
        if (x === iso) return;
        if (which === "from") setRange(x, x > W.to ? C.addDays(x, W.step - 1) : W.to); else setRange(x < W.from ? C.addDays(x, -(W.step - 1)) : W.from, x);
      };
      txt.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); set(C.parseDateInput(txt.value, lg)); } });
      txt.addEventListener("change", () => set(C.parseDateInput(txt.value, lg)));
      nat.addEventListener("change", () => set(nat.value || null));
      const btn = el("button", { type: "button", class: "eco-date-btn", title: t("Escolher a data", "Pick the date"), tabindex: "-1",
                                 onclick: () => { try { (nat as HTMLInputElement & { showPicker?: () => void }).showPicker?.(); } catch { nat.focus(); } } }, calIcon());
      return el("span", { class: "eco-date" }, txt, btn, nat);
    };

    // ---- row 2: region / category pickers, the calendar's name, View ◉ Agenda ○ Weekly, search
    const regionPick = pickField(C.regionLabel(P.ids, R, lg), () => {
      const quick: [string, C.Pair][] = [["", ["Brasil + EUA (padrão)", "Brazil + US (default)"]], ["GLOBAL", ["Mundo", "World"]]];
      const nodes = [...R.tree.flatMap((n) => n.children ?? []), ...R.groups];
      const main = ["US", "BR", C.EZ, "DE", "FR", "GB", "JP", "CN", "CA", "MX", "AU", "IN"];
      return [
        ...quick.map(([id, name]): MenuItem => ({ label: L(name), checked: id === "" ? !P.ids.length : P.ids.length === 1 && P.ids[0] === id, run: () => setIds(id ? [id] : []) })),
        ...nodes.map((n, i): MenuItem => ({ label: `${L(n.name)} (${n.codes.length})`, checked: P.ids.length === 1 && P.ids[0] === n.id, sep: i === 0,
                                           head: i === 0 ? t("Regiões e grupos", "Regions and groups") : undefined, run: () => setIds([n.id]) })),
        ...main.map((c, i): MenuItem => ({ label: `${c === C.EZ ? "EU" : c} · ${c === C.EZ ? t("Zona do euro (agregado)", "Euro Area (aggregate)") : countryName(c)}`,
                                           checked: P.ids.length === 1 && P.ids[0] === c, sep: i === 0, head: i === 0 ? t("Países", "Countries") : undefined, run: () => setIds([c]) })),
        { label: t("Procurar… (6)", "Browse… (6)"), sep: true, run: () => browseBtn.click() },
      ];
    }, "eco-pick eco-pick-rg");
    regionPick.title = P.ids.length ? P.ids.join(", ") : "BR, US";
    const catSel = new Set(P.cats);
    const catLabel = P.cats.length === 0 ? t("Todas as categorias", "All categories") : P.cats.length === 1 ? catName(P.cats[0]) : "(Custom)";
    let catPick: HTMLElement;
    const catMenu = (): MenuItem[] => [
      { label: t("Todas as categorias", "All categories"), checked: catSel.size === 0, run: () => applyDef({ ...def, cats: [] }) },
      ...C.CATEGORIES.map((c, i): MenuItem => ({ label: catName(c), checked: catSel.has(c), sep: i === 0, head: i === 0 ? t("Categorias (marque várias)", "Categories (pick several)") : undefined,
        run: () => { if (catSel.has(c)) catSel.delete(c); else catSel.add(c); setTimeout(() => catPick.click()); } })),
      { label: t("Aplicar", "Apply"), sep: true, run: () => applyDef({ ...def, cats: [...catSel] }) },
    ];
    catPick = pickField(catLabel, catMenu, "eco-pick eco-pick-cat");
    catPick.title = t("Tipo de evento", "Event type");
    const calName = el("span", { class: "eco-calname" });
    const nameLabel = () => { const m = current(); return m?.saved?.name ?? (m?.preset ? L(m.preset.name) : t("Calendário não salvo", "Unsaved calendar")); };
    const paintName = () => {
      const m = current();
      calName.textContent = nameLabel();
      calName.classList.toggle("unsaved", !m);
      calName.title = m?.saved ? t("Calendário salvo (1 Calendários)", "Saved calendar (1 Calendars)") : m?.preset?.note ? bilingual(m.preset.note) : nameLabel();
    };
    paintName();
    void loadPresets().then(() => { paintName(); catPick.querySelector(".fa-fld")!.textContent = P.cats.length === 1 ? catName(P.cats[0]) : catLabel; });
    void loadRegions().then((r) => {
      if (r === R) return;
      R = r;
      regionPick.querySelector(".fa-fld")!.textContent = C.regionLabel(P.ids, R, lg);
    });
    const dayChip = el("span", { class: "eco-daychip" });
    const radio = (val: "agenda" | "weekly", label: string) => {
      const r = el("input", { type: "radio", name: `eco-view-${v.panelId}`, value: val, checked: view === val }) as HTMLInputElement;
      r.addEventListener("change", () => {
        if (!r.checked) return;
        save(VIEW_KEY, val);
        // a view tail typed in the command wins over the saved choice: drop it (re-render); otherwise switch in place
        if (v.ctx.tails.some((x) => /^(AGENDA|WEEKLY|SEMANAL)$/i.test(x))) retail(v.ctx.tails.filter((x) => !/^(AGENDA|WEEKLY|SEMANAL)$/i.test(x)));
        else switchView(val);
      });
      return el("label", { class: "eco-radio" }, r, label);
    };
    const q = el("input", { class: "eco-q", type: "search", hidden: true, placeholder: t("Buscar eventos…", "Search events…"), "aria-label": t("Buscar evento", "Search events") }) as HTMLInputElement;
    const findBtn = el("button", { type: "button", class: "eco-find", title: t("Buscar eventos", "Search events"), "aria-label": t("Buscar eventos", "Search events"),
                                   onclick: () => { q.hidden = !q.hidden; if (!q.hidden) q.focus(); else if (q.value) { q.value = ""; st.q = ""; draw(true); } } }, findIcon());
    q.addEventListener("input", () => { st.q = q.value; draw(true); });
    q.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") { q.value = ""; st.q = ""; q.hidden = true; draw(true); } });

    v.tool.replaceChildren(head(
      redBar({ acts, right: [t("Calendários econômicos", "Economic Calendars")] }),
      el("div", { class: "fa-line eco-line eco-l1" }, regionIn, browseBtn, clock, el("span", { class: "eco-gap" }),
        dateField(W.from, "from"), el("span", { class: "eco-dash" }, "-"), dateField(W.to, "to")),
      el("div", { class: "fa-line eco-line eco-l2" }, regionPick, catPick, calName, dayChip, el("span", { class: "eco-gap" }),
        el("span", { class: "eco-viewl" }, t("Visão", "View")), radio("agenda", "Agenda"), radio("weekly", t("Semanal", "Weekly")), findBtn, q)));

    let curView = view;
    numberKeys(v, (n) => {
      if (v.signal.aborted) return false;
      if (n >= 1 && n <= 4) { setTimeout(() => acts[n - 1].click()); return true; }
      if (n === 5) { regionIn.focus(); return true; }
      if (n === 6) { setTimeout(() => browseBtn.click()); return true; }
      if (n >= ROW0 && curView === "agenda") {
        const e = shown[n - ROW0];
        if (!e) return false;
        select(e.id, true);
        openDrawer(e);
        return true;
      }
      return false;
    });

    // ---- body
    const codes = official ? (P.ids.length ? P.ids : ["BR", "US"]) : C.expandRegion(P.ids, R);
    const srcGuess = official ? "IBGE / BCB / FRED / Fed" : "IBGE / BCB / FRED / Fed / TradingView / FXStreet / ForexFactory";
    loading(v, srcGuess);
    const FR = C.fetchRange(W.from, W.to);  // ± 1 day: the worker cuts market rows by UTC day, the window is in local days
    const fetchCal = () => api<{ events: Ev[]; sources: typeof srcInfo; fixture?: boolean; feeds?: string[] }>(`/api/calendar?${qs(official
      ? { from: FR.from, to: FR.to, region: P.ids.length === 1 ? P.ids[0] : undefined }
      : { from: FR.from, to: FR.to, region: "GLOBAL", countries: P.ids.includes("GLOBAL") ? undefined : C.requestIds(P.ids.length ? P.ids : ["BR", "US"]).join(","), feeds: "all" })}`,
      { signal: v.signal, timeoutMs: 60_000 });
    let d: Awaited<ReturnType<typeof fetchCal>>;
    try {
      d = await fetchCal();
    } catch (e) {
      return showError(v, e);
    }
    if (v.signal.aborted) return;
    const accept = (x: typeof d) => {
      srcInfo = x.sources ?? {};
      all = C.sortEvents((x.events ?? []).filter((e) => (!codes || codes.includes(e.country) || e.country === "WLD" && !P.ids.length)
        && C.inWindow(e, W.from, W.to, tz)), tz);
    };
    accept(d);

    const root = el("div", { class: `eco eco-${view}` });
    const main = el("div", { class: "eco-main" });
    const foot = el("div", { class: "eco-foot" });
    const drawer = el("aside", { class: "eco-drawer", hidden: true, "aria-label": t("Histórico da divulgação", "Release history") });
    root.append(main, foot, drawer);
    fill(v.body, root);

    // ---- agenda
    const scroller = el("div", { class: "eco-scroll" });
    const gut = gutter(scroller, v);
    const byId = new Map<string, Ev>();
    let tbody: HTMLTableSectionElement | null = null;
    const alertIds = () => new Set(loadAlerts().filter((a) => !a.done).map((a) => a.id));
    const todayNow = () => C.localParts(nowIso(), tz).ymd;

    const valCell = (cls: string, x: C.Val | null | undefined, digits: number | null | undefined, tip: string | null) =>
      el("td", { class: `${cls}${x?.value == null ? " nil" : ""}`, title: tip ?? undefined }, fmt(x, digits));
    const srcTip = (label: string, x: C.Val | null | undefined, extra?: (string | null)[]) =>
      (x?.value == null ? null : [`${label}: ${fmt(x)}${x.source ? ` — ${x.source}` : ""}`, ...(extra ?? [])].filter(Boolean).join("\n"));

    const rowEl = (e: Ev, i: number, state: C.RowState, firstOfDay: boolean, alerts: Set<string>) => {
      const p = e.at ? C.localParts(e.at, tz) : null;
      const day = p?.ymd ?? e.date;
      const timed = !!p && e.time_known !== false;
      const r = C.relevanceOf(e);
      const s = C.surveyOf(e);
      const surp = C.surpriseOf(e);
      const cells: HTMLElement[] = [el("td", { class: "eco-rn" }, `${ROW0 + i})`)];
      for (const c of COLS) {
        if (hidden.has(c.id)) continue;
        if (c.id === "dt") cells.push(el("td", { class: `eco-dt${e.tentative ? " tent" : ""}`, title: e.tentative ? t("horário a confirmar", "time to be confirmed")
                                                  : timed ? undefined : t("horário não divulgado pela fonte", "time not published by the source") },
          el("span", { class: "eco-md" }, C.monthDay(day, lg)), " ", el("span", { class: "eco-hm" }, timed ? p!.hm : "--:--")));
        else if (c.id === "flag") cells.push(el("td", { class: "eco-fl" }, cflag(e.country, countryName(e.country))));
        else if (c.id === "c") cells.push(el("td", { class: "eco-c", title: countryName(e.country) }, e.country));
        else if (c.id === "r") cells.push(el("td", { class: "eco-r" }, bars(r, `${t("Relevância", "Relevance")} ${r}/4 — ${e.relevance_src ?? t("importância do feed + 1", "feed importance + 1")} (proxy)`)));
        else if (c.id === "event") {
          const tip = [L(e.title), e.market_title && e.market_title !== e.title[1] ? `${t("no feed", "in the feed")}: ${e.market_title}` : null, e.detail,
                       `${t("Fonte", "Source")}: ${e.source ?? "—"}`, e.category ? `${t("Categoria", "Category")}: ${catName(e.category)}${e.category_src ? ` (${e.category_src})` : ""}` : null,
                       e.ref ? `${t("Referência", "Reference")}: ${e.ref}` : null].filter(Boolean).join("\n");
          cells.push(el("td", { class: `eco-ev${e.kind === "holiday" ? " hol" : ""}`, title: tip },
            el("span", { class: "eco-evt" }, L(e.title)),
            el("button", { type: "button", class: `eco-bell${alerts.has(e.id) ? " on" : ""}`, tabindex: "-1", "data-bell": e.id,
                           title: alerts.has(e.id) ? t("Alerta ativo — editar", "Alert set — edit") : t("Criar alerta", "Set an alert") }, bellIcon())));
        } else if (c.id === "period") cells.push(el("td", { class: "eco-per", title: e.ref ?? undefined }, C.periodLabel(e, lg) || ""));
        else if (c.id === "surv") cells.push(valCell("eco-n eco-sv", s, e.digits, srcTip(t("Consenso", "Survey"), s, [
          e.consensus?.value != null && s !== e.consensus && e.consensus.source !== s?.source ? `${t("Consenso (legado)", "Consensus (legacy)")}: ${fmt(e.consensus, e.digits)} — ${e.consensus.source ?? ""}` : null,
          e.xcheck?.value != null ? `ForexFactory: ${fmt(e.xcheck, e.digits)}` : null])));
        else if (c.id === "actual") cells.push(valCell(`eco-n eco-ac${surp == null || surp === 0 ? "" : surp > 0 ? " up" : " down"}`, e.actual, e.digits,
          srcTip(t("Atual", "Actual"), e.actual, [surp != null ? `${t("Surpresa", "Surprise")}: ${surp > 0 ? "+" : ""}${fmt({ value: surp, unit: e.actual?.unit, scale: e.actual?.scale }, e.digits)}` : null])));
        else if (c.id === "prior") cells.push(valCell("eco-n eco-pr", e.prior, e.digits, srcTip(t("Anterior", "Prior"), e.prior, [
          e.xprior?.value != null ? `${e.xprior.source ?? "TradingView"}: ${fmt(e.xprior, e.digits)} (${t("já revisado", "already revised")})` : null])));
        else if (c.id === "revised") cells.push(valCell("eco-n eco-rv", e.revised, e.digits, srcTip(t("Revisado", "Revised"), e.revised)));
        else if (c.id === "src") cells.push(el("td", { class: "eco-src", title: e.source ?? undefined }, C.abbrevSource(e.source)));
      }
      return el("tr", { class: `eco-tr ${state}${firstOfDay ? " d1" : ""}${r >= 4 ? " r4" : ""}${st.sel === e.id ? " sel" : ""}`, "data-id": e.id }, ...cells);
    };

    const drawAgenda = (keep: boolean) => {
      const top = scroller.scrollTop;
      const now = Date.now();
      const nextId = C.nextEventId(shown, now);
      const tl = todayNow();
      const alerts = alertIds();
      const headCells = [el("th", { class: "eco-h-dt", colspan: hidden.has("dt") ? "1" : "2",
                                    title: t(`Horários em ${tz} (${C.tzShort(tz)})`, `Times in ${tz} (${C.tzShort(tz)})`) }, t("Data Hora", "Date Time")),
        ...COLS.filter((c) => c.id !== "dt" && !hidden.has(c.id)).map((c) => el("th", { class: `${c.cls}-h${c.cls.includes("eco-n") ? " n" : ""}`, title: c.tip ? L(c.tip) : undefined }, t(c.pt, c.en)))];
      tbody = el("tbody", {});
      let last = "";
      const frag = document.createDocumentFragment();
      shown.forEach((e, i) => {
        const day = C.eventDay(e, tz);
        frag.append(rowEl(e, i, C.rowState(e, now, nextId, tl), i > 0 && day !== last, alerts));
        last = day;
      });
      tbody.append(frag);
      const tbl = el("table", { class: "eco-grid" }, el("thead", {}, el("tr", {}, ...headCells)), tbody);
      tbody.addEventListener("click", (ev) => {
        const bell = (ev.target as HTMLElement).closest<HTMLElement>("[data-bell]");
        const tr = (ev.target as HTMLElement).closest<HTMLElement>("tr[data-id]");
        const e = tr ? byId.get(tr.dataset.id!) : undefined;
        if (!e) return;
        if (bell) { ev.stopPropagation(); alertDialog(v, e, loadAlerts().find((a) => a.id === e.id) ?? null); return; }
        select(e.id, false);
        openDrawer(e);
      });
      fill(scroller, shown.length ? tbl : el("div", { class: "eco-empty" }, all.length
        ? t("Nenhum evento passa pelos filtros (relevância, categoria, busca, consenso).", "No event passes the filters (relevance, category, search, survey).")
        : t("Nenhum evento no período.", "No events in this period.")));
      fill(main, el("div", { class: "eco-agenda" }, scroller, gut.el));
      requestAnimationFrame(() => {
        if (keep) scroller.scrollTop = top;
        else {
          // the next release about 40% down, the first visible row whole under the sticky header
          const rows = [...tbody!.rows];
          const ti = rows.findIndex((r) => r.classList.contains("live")) >= 0 ? rows.findIndex((r) => r.classList.contains("live"))
            : rows.findIndex((r) => r.classList.contains("next") || r.classList.contains("upcoming"));
          const hh = tbl.tHead?.offsetHeight ?? 0;
          const rh = rows[0]?.offsetHeight || 20;
          if (ti > 0) scroller.scrollTop = Math.max(0, rows[Math.max(0, ti - Math.floor(((scroller.clientHeight - hh) / rh) * 0.4))].offsetTop - hh);
        }
        gut.paint();
      });
    };

    // ---- weekly
    const drawWeekly = () => {
      const now = Date.now();
      const nextId = C.nextEventId(shown, now);
      const tl = todayNow();
      const cols = C.weekColumns(shown, W.from, W.to, tz);
      const wdFmt = new Intl.DateTimeFormat(lg === "en" ? "en-US" : "pt-BR", { weekday: "short", timeZone: "UTC" });
      const weeks: HTMLElement[] = [];
      for (let w = 0; w < cols.length; w += 7) {
        weeks.push(el("div", { class: "eco-wk" }, ...cols.slice(w, w + 7).map((c) => {
          const inWin = c.day >= W.from && c.day <= W.to;
          return el("div", { class: `eco-wcol${c.day === tl ? " today" : ""}${inWin ? "" : " out"}` },
            el("button", { type: "button", class: "eco-wh", title: t("Agenda só deste dia", "Agenda of this day only"),
                           onclick: () => { st.day = c.day; save(VIEW_KEY, "agenda"); switchView("agenda"); } },
              el("span", {}, `${wdFmt.format(new Date(c.day + "T12:00:00Z")).replace(".", "")} ${C.monthDay(c.day, lg)}`),
              el("span", { class: "eco-wn" }, c.events.length ? String(c.events.length) : "")),
            el("div", { class: "eco-wl" }, ...c.events.map((e) => {
              const p = e.at ? C.localParts(e.at, tz) : null;
              const s = C.surveyOf(e);
              const surp = C.surpriseOf(e);
              const state = C.rowState(e, now, nextId, tl);
              return el("div", { class: `eco-chip ${state} r${C.relevanceOf(e)}${st.sel === e.id ? " sel" : ""}`, "data-id": e.id, tabindex: "0",
                                 title: `${L(e.title)}\n${t("Fonte", "Source")}: ${e.source ?? "—"}` },
                el("div", { class: "eco-ch1" }, el("span", { class: "eco-hm" }, p && e.time_known !== false ? p.hm : "--:--"), cflag(e.country), el("span", { class: "eco-c" }, e.country),
                  bars(C.relevanceOf(e)), el("span", { class: "eco-per" }, C.periodLabel(e, lg))),
                el("div", { class: "eco-ch2" }, L(e.title)),
                s || e.actual?.value != null || e.prior?.value != null ? el("div", { class: "eco-ch3" },
                  s ? el("span", { class: "eco-sv" }, `${t("C", "S")} ${fmt(s, e.digits)}`) : null,
                  e.actual?.value != null ? el("span", { class: `eco-ac${surp == null || surp === 0 ? "" : surp > 0 ? " up" : " down"}` }, `A ${fmt(e.actual, e.digits)}`) : null,
                  e.prior?.value != null ? el("span", { class: "eco-pr" }, `${t("Ant", "P")} ${fmt(e.prior, e.digits)}`) : null) : null);
            })));
        })));
      }
      const box = el("div", { class: "eco-week" }, ...weeks);
      box.addEventListener("click", (ev) => {
        const chip = (ev.target as HTMLElement).closest<HTMLElement>(".eco-chip[data-id]");
        const e = chip ? byId.get(chip.dataset.id!) : undefined;
        if (!e) return;
        select(e.id, false);
        openDrawer(e);
      });
      fill(main, box);
      requestAnimationFrame(() => box.querySelector<HTMLElement>(".eco-wcol.today .eco-chip.next, .eco-wcol.today .eco-chip.upcoming")?.scrollIntoView({ block: "center" }));
    };

    const switchView = (to: "agenda" | "weekly") => {
      curView = to;
      root.className = `eco eco-${to}`;
      v.tool.querySelectorAll<HTMLInputElement>(`input[name="eco-view-${v.panelId}"]`).forEach((r) => { r.checked = r.value === to; });
      draw(false);
    };
    /** One day at a time (the old CAL "Calendar" view): every day of the window with its count of events. */
    const dayMenu = (): MenuItem[] => {
      const counts = new Map<string, number>();
      for (const e of all) { const k = C.eventDay(e, tz); counts.set(k, (counts.get(k) ?? 0) + 1); }
      const wd = new Intl.DateTimeFormat(lg === "en" ? "en-US" : "pt-BR", { weekday: "short", timeZone: "UTC" });
      const days: string[] = [];
      for (let d0 = W.from; d0 <= W.to && days.length < 62; d0 = C.addDays(d0, 1)) days.push(d0);
      return [
        { label: t("Todos os dias", "Every day"), checked: !st.day, run: () => { st.day = null; draw(false); } },
        ...days.map((d0, i): MenuItem => ({ label: `${wd.format(new Date(d0 + "T12:00:00Z")).replace(".", "")} ${C.monthDay(d0, lg)}${d0 === todayNow() ? ` · ${t("hoje", "today")}` : ""}  (${counts.get(d0) ?? 0})`,
          checked: st.day === d0, sep: i === 0, disabled: !counts.get(d0), run: () => { st.day = d0; if (curView !== "agenda") { save(VIEW_KEY, "agenda"); switchView("agenda"); } else draw(false); } })),
      ];
    };
    const paintDay = () => {
      const b: HTMLElement = el("button", { type: "button", class: `chip eco-dc${st.day ? " on" : ""}`, "aria-haspopup": "menu",
        title: t("Um dia por vez: escolha o dia (o × volta a todos)", "One day at a time: pick the day (× goes back to every day)"),
        onclick: () => openMenu(b, dayMenu(), { plain: true, cls: "fa-menu" }) },
        st.day ? C.monthDay(st.day, lg) : t("Todos os dias", "Every day"), chevron());
      fill(dayChip, b, st.day ? el("button", { type: "button", class: "chip eco-dclr", title: t("Mostrar todos os dias", "Show every day"), "aria-label": t("Mostrar todos os dias", "Show every day"),
                                               onclick: () => { st.day = null; draw(false); } }, "×") : null);
    };
    function draw(keep: boolean) {
      shown = C.filterEvents(all, { q: st.q, rel, surveyOnly: loadPrefs().surveyOnly, day: st.day, cats: P.cats, codes: null, lang: lg, tz });
      byId.clear();
      shown.forEach((e) => byId.set(e.id, e));
      paintDay();
      if (curView === "weekly") drawWeekly(); else drawAgenda(keep);
      paintFoot();
      paintStatus();
    }
    function select(id: string, scroll: boolean) {
      st.sel = id;
      root.querySelectorAll(".sel").forEach((x) => x.classList.remove("sel"));
      const row = root.querySelector<HTMLElement>(`[data-id="${CSS.escape(id)}"]`);
      row?.classList.add("sel");
      if (scroll && row) row.scrollIntoView({ block: "nearest" });
    }

    // ---- footer and status: every source named, the proxies labelled
    const paintFoot = () => {
      const names = Object.entries(srcInfo).filter(([k, s]) => k !== "janela" && !s.error).map(([k]) => k);
      const errs = Object.entries(srcInfo).filter(([, s]) => s.error).map(([k, s]) => {
        const m = bilingual(String(s.error));
        return m.startsWith(k) ? m : `${k}: ${m}`;
      });
      const notes = Object.entries(srcInfo).filter(([, s]) => s.note).map(([, s]) => bilingual(String(s.note)));
      fill(foot,
        el("span", {}, t(`Calculado pelo PersonalBB com dados de ${names.join(", ") || "—"}`, `Computed by PersonalBB using data from ${names.join(", ") || "—"}`),
          official ? "" : t(" (TradingView, FXStreet e ForexFactory: feeds não oficiais, uso pessoal)", " (TradingView, FXStreet and ForexFactory: unofficial feeds, personal use)"),
          t(". R = relevância (proxy). ", ". R = relevance (proxy). "), t(`Horários: ${tz} (${C.tzShort(tz)}).`, `Times: ${tz} (${C.tzShort(tz)}).`)),
        ...errs.map((x) => el("span", { class: "eco-warn", title: x }, ` ⚠ ${x}`)),
        ...notes.map((x) => el("span", { class: "eco-note", title: x }, ` · ${x}`)));
      foot.title = [...errs, ...notes].join("\n");
    };
    const paintStatus = () => {
      const srcs = Object.values(srcInfo);
      const first = srcs.map((s) => s.ingested_at).filter(Boolean).sort()[0] ?? null;
      v.status({ source: `PersonalBB · ${Object.keys(srcInfo).filter((k) => k !== "janela").join(" · ")}`, ingested: first,
                 base: `${shown.length} ${t("eventos", "events")} · ${C.tzShort(tz)}`,
                 ...(d.fixture ? { badge: "fixture" as const, badgeText: "FIXTURE" } : sourceBadge("", first, 60 * 24, srcs.some((s) => s.stale && !s.error && !s.note))) });
    };
    v.setExport(exportData);
    v.subtitle(nameLabel());

    // ---- the release drawer: this row, then the indicator's history (GET /api/calendar/event)
    let drawerCtrl: AbortController | null = null;
    const closeDrawer = () => { drawerCtrl?.abort(); st.drawer = null; drawer.hidden = true; drawer.replaceChildren(); };
    v.onDispose(() => drawerCtrl?.abort());
    function openDrawer(e: Ev) {
      st.drawer = e.id;
      drawer.hidden = false;
      const body = el("div", { class: "eco-db" }, ...drawerTop(e), el("div", { class: "skeleton eco-dsk", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
      fill(drawer, el("div", { class: "eco-dh" }, cflag(e.country, countryName(e.country)), el("b", { class: "eco-dc" }, e.country), el("span", { class: "eco-dt2" }, L(e.title)),
        el("button", { type: "button", class: "eco-dx", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"), onclick: closeDrawer }, "×")), body);
      drawerCtrl?.abort();
      const ctrl = new AbortController();
      drawerCtrl = ctrl;
      api<any>(`/api/calendar/event?${qs({ key: e.event_key ?? e.id, country: e.country, title: e.title[1], series: e.series ?? undefined, n: 60 })}`, { signal: ctrl.signal, timeoutMs: 45_000 })
        .then((h) => { if (!ctrl.signal.aborted) fill(body, ...drawerTop(e, h), ...history(e, h)); },
              (err) => { if (ctrl.signal.aborted || err?.name === "AbortError") return;
                         fill(body, ...drawerTop(e), el("div", { class: "eco-derr" }, t("Sem histórico deste indicador: ", "No history for this indicator: "), bilingual(String(err?.message ?? err)))); });
    }
    drawer.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); closeDrawer(); } });

    const kv = (label: string, val: C.Val | null | undefined, digits: number | null | undefined, cls = "") =>
      el("div", { class: `eco-kv ${cls}`, title: val?.source ? `${label}: ${val.source}` : undefined },
        el("span", { class: "eco-kl" }, label), el("span", { class: `eco-kn${val?.value == null ? " nil" : ""}` }, fmt(val, digits)),
        val?.source ? el("span", { class: "eco-ks" }, val.source) : null);
    function drawerTop(e: Ev, h?: any): HTMLElement[] {
      const p = e.at ? C.localParts(e.at, tz) : null;
      const r = C.relevanceOf(e);
      const surp = C.surpriseOf(e);
      const seriesCmd = h?.series_cmd ?? e.cmd ?? (e.series ? `SERIES ${e.series}` : null);
      const surpInd = h?.indicator ?? (e.key ? `${e.country}:${e.key}` : null);
      const al = loadAlerts().find((a) => a.id === e.id) ?? null;
      return [
        el("div", { class: "eco-dmeta" },
          el("span", { class: "eco-dwhen" }, `${C.monthDay(p?.ymd ?? e.date, lg)} ${p && e.time_known !== false ? p.hm : "--:--"} ${C.tzShort(tz)}`),
          C.periodLabel(e, lg) ? el("span", { class: "eco-per" }, C.periodLabel(e, lg)) : null,
          el("span", { class: "eco-drel" }, bars(r), ` ${r}/4`, el("small", {}, ` ${e.relevance_src ?? ""} (proxy)`)),
          e.category ? el("span", { class: "eco-dcat", title: e.category_src ?? undefined }, catName(e.category)) : null),
        el("div", { class: "eco-kvs" },
          kv(t("Consenso", "Survey"), C.surveyOf(e), e.digits), kv(t("Atual", "Actual"), e.actual, e.digits, surp == null || surp === 0 ? "" : surp > 0 ? "up" : "down"),
          kv(t("Anterior", "Prior"), e.prior, e.digits), kv(t("Revisado", "Revised"), e.revised, e.digits)),
        el("div", { class: "eco-dsrc" }, `${t("Fonte da linha", "Row source")}: ${e.source ?? "—"}`,
          e.xprior?.value != null ? ` · ${e.xprior.source ?? "TradingView"} ${t("mostra o anterior já revisado", "shows the prior already revised")}: ${fmt(e.xprior, e.digits)}` : ""),
        el("div", { class: "eco-dacts" },
          el("button", { type: "button", class: "btn sm", disabled: !seriesCmd, title: seriesCmd ?? t("Sem série ligada", "No linked series"), onclick: () => seriesCmd && v.run(seriesCmd) }, "SERIES"),
          el("button", { type: "button", class: "btn sm", title: surpInd ? `SURP ${surpInd}` : t("Monitor de surpresas", "Surprise monitor"), onclick: () => v.run(surpInd ? `SURP ${surpInd}` : "SURP") }, "SURP"),
          el("button", { type: "button", class: `btn sm${al && !al.done ? " primary" : ""}`, onclick: () => alertDialog(v, e, al) }, bellIcon(), al && !al.done ? t("Alerta ativo", "Alert set") : t("Alerta…", "Alert…")),
          e.url && /^https?:\/\//.test(e.url) ? el("button", { type: "button", class: "btn sm ghost", title: e.url, onclick: () => window.open(e.url!, "_blank", "noopener") }, t("Página da fonte ↗", "Source page ↗")) : null),
      ];
    }

    function history(e: Ev, h: any): HTMLElement[] {
      const rows: any[] = h?.rows ?? [];
      const digits = h?.digits ?? e.digits;
      const s = h?.stats ?? {};
      const nx = h?.next;
      const signed = (x: number | null | undefined, unit?: string | null, scale?: string | null) =>
        (x == null ? "--" : `${x > 0 ? "+" : ""}${fmt({ value: x, unit, scale }, digits)}`);
      const stats = el("div", { class: "eco-dstats" },
        el("span", {}, t(`${s.n ?? rows.length} divulgações`, `${s.n ?? rows.length} releases`), s.first ? ` ${t("desde", "since")} ${C.shortDate(s.first, lg)}` : ""),
        s.n_surprise ? el("span", {}, `${t("acima", "beat")} ${s.beat ?? 0} · ${t("abaixo", "miss")} ${s.miss ?? 0}${s.inline ? ` · ${t("em linha", "in line")} ${s.inline}` : ""}`) : null,
        s.sd_surprise != null ? el("span", { title: t("desvio-padrão amostral das surpresas", "sample sd of the surprises") }, `σ ${t("surpresa", "surprise")} ${fmt({ value: s.sd_surprise, unit: h.unit, scale: h.scale }, digits)}`) : null,
        nx ? el("span", { class: "eco-dnext" }, `${t("Próxima", "Next")}: ${nx.at ? `${C.monthDay(C.localParts(nx.at, tz).ymd, lg)} ${C.localParts(nx.at, tz).hm}` : C.monthDay(nx.date, lg)}`,
                nx.period_label ? ` (${nx.period_label})` : "", nx.consensus?.value != null ? ` · ${t("consenso", "survey")} ${fmt(nx.consensus, digits)}` : "") : null);
      const head = el("tr", {}, ...[t("Data", "Date"), t("Período", "Period"), t("Cons.", "Survey"), t("Atual", "Actual"), t("Anterior", "Prior"), t("Revisado", "Revised"),
                                    t("Surpresa", "Surprise"), "z"].map((x, i) => el("th", { class: i >= 2 ? "n" : "" }, x)));
      const trs = rows.map((r) => el("tr", {},
        el("td", { class: "eco-hd" }, r.at ? `${C.shortDate(C.localParts(r.at, tz).ymd, lg)}` : C.shortDate(r.date, lg)),
        el("td", { class: "eco-per" }, r.period_label ?? ""),
        el("td", { class: "n eco-sv", title: r.survey?.source ?? undefined }, fmt(r.survey, digits)),
        el("td", { class: `n eco-ac${r.surprise == null || r.surprise === 0 ? "" : r.surprise > 0 ? " up" : " down"}`, title: r.actual?.source ?? undefined }, fmt(r.actual, digits)),
        el("td", { class: "n eco-pr" }, fmt(r.prior, digits)),
        el("td", { class: "n eco-rv", title: r.revised?.source ?? undefined }, fmt(r.revised, digits)),
        el("td", { class: `n${r.surprise == null || r.surprise === 0 ? "" : r.surprise > 0 ? " up" : " down"}`, title: r.surprise_reason ?? undefined },
          signed(r.surprise, r.actual?.unit, r.actual?.scale)),
        el("td", { class: "n", title: r.surprise_z == null ? (r.surprise_reason ?? t(`precisa de ${s.min_n ?? 8} surpresas anteriores`, `needs ${s.min_n ?? 8} earlier surprises`))
                                                         : t(`${r.z_n_prev} surpresas anteriores`, `${r.z_n_prev} earlier surprises`) },
          r.surprise_z == null ? "--" : `${r.surprise_z > 0 ? "+" : ""}${r.surprise_z.toFixed(2).replace(".", dec())}`)));
      return [
        el("div", { class: "eco-dsec" }, t("Histórico das divulgações", "Release history")),
        stats,
        rows.length ? chart(rows, h, digits) : null,
        rows.length ? el("table", { class: "eco-htbl" }, el("thead", {}, head), el("tbody", {}, ...trs))
          : el("div", { class: "eco-empty" }, t("A fonte não tem divulgações anteriores deste indicador.", "The source has no earlier releases of this indicator.")),
        el("div", { class: "eco-dnotes" },
          h?.agency ? el("div", {}, `${t("Órgão", "Agency")}: ${h.agency}`) : null,
          h?.description ? el("div", { class: "eco-ddesc" }, h.description) : null,
          ...((h?.notes ?? []) as string[]).map((n) => el("div", {}, bilingual(n))),
          el("div", {}, t(`Calculado pelo PersonalBB com dados de ${h?.source ?? "—"}. Surpresa = atual − consenso; z = surpresa ÷ desvio-padrão das surpresas anteriores.`,
                          `Computed by PersonalBB using data from ${h?.source ?? "—"}. Surprise = actual − survey; z = surprise ÷ sd of the earlier surprises.`))),
      ].filter(Boolean) as HTMLElement[];
    }

    /** Actual (line, dots coloured by the surprise) vs survey (dashed amber) of the last 24 releases. */
    function chart(rows: any[], h: any, digits: number | null | undefined): HTMLElement {
      const pts = rows.slice(0, 24).reverse();
      const sc = String(h?.scale ?? "").toLowerCase();
      const pow: Record<string, number> = { "": 0, k: 3, m: 6, b: 9, t: 12 };
      const conv = (x: C.Val | null | undefined) => {
        const v0 = C.plain(x);
        return v0 == null ? null : v0 / 10 ** (pow[sc] ?? 0);
      };
      const A = pts.map((r) => conv(r.actual)), S = pts.map((r) => conv(r.survey));
      const vals = [...A, ...S].filter((x): x is number => x != null);
      if (vals.length < 2) return el("div", {});
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
      const pad = (hi - lo) * 0.08;
      lo -= pad; hi += pad;
      const Wd = 600, Ht = 160, l = 62, r = 8, tp = 8, b = 22;
      const axisDigits = Math.max(0, Math.min(3, Math.ceil(-Math.log10((hi - lo) / 4)) + 1));
      const x = (i: number) => l + (pts.length === 1 ? 0 : (i * (Wd - l - r)) / (pts.length - 1));
      const y = (val: number) => tp + ((hi - val) * (Ht - tp - b)) / (hi - lo);
      const { s, add } = svgBox(Wd, Ht, { cls: "eco-chart" });
      for (let k = 0; k <= 4; k++) {
        const val = lo + ((hi - lo) * k) / 4;
        add("line", { x1: l, x2: Wd - r, y1: y(val), y2: y(val), stroke: "var(--chart-grid)", "stroke-width": 1 });
        add("text", { x: l - 4, y: y(val) + 3, "text-anchor": "end", fill: "var(--text-muted)", "font-size": 10 }, fmt({ value: val, unit: h?.unit, scale: h?.scale }, axisDigits));
      }
      if (lo < 0 && hi > 0) add("line", { x1: l, x2: Wd - r, y1: y(0), y2: y(0), stroke: "var(--border-strong)", "stroke-width": 1 });
      const path = (arr: (number | null)[]) => arr.map((val, i) => (val == null ? "" : `${arr[i - 1] == null ? "M" : "L"}${x(i).toFixed(1)},${y(val).toFixed(1)}`)).join(" ");
      add("path", { d: path(S), fill: "none", stroke: "var(--bb-amber)", "stroke-width": 1.5, "stroke-dasharray": "4 3" });
      add("path", { d: path(A), fill: "none", stroke: "var(--text-primary)", "stroke-width": 1.5 });
      pts.forEach((rw, i) => {
        if (A[i] == null) return;
        const c = add("circle", { cx: x(i), cy: y(A[i]!), r: 3, fill: rw.surprise == null || rw.surprise === 0 ? "var(--text-primary)" : rw.surprise > 0 ? "var(--up)" : "var(--down)" });
        const tt = document.createElementNS(SVGNS, "title");
        tt.textContent = `${rw.period_label ?? ""} ${C.shortDate(rw.date, lg)} · ${t("atual", "actual")} ${fmt(rw.actual, digits)} · ${t("consenso", "survey")} ${fmt(rw.survey, digits)}`;
        c.append(tt);
      });
      const every = Math.max(1, Math.ceil(pts.length / 8));
      pts.forEach((rw, i) => {
        if (i % every && i !== pts.length - 1) return;
        add("text", { x: x(i), y: Ht - 6, "text-anchor": "middle", fill: "var(--text-muted)", "font-size": 10 }, rw.period_label ?? rw.date.slice(2, 7));
      });
      return el("div", { class: "eco-dchart" }, s as unknown as HTMLElement,
        el("div", { class: "eco-dleg" }, el("span", { class: "eco-lg-a" }, t("Atual", "Actual")), el("span", { class: "eco-lg-s" }, t("Consenso", "Survey")),
          el("span", { class: "eco-lg-n" }, t("pontos: verde/vermelho = acima/abaixo do consenso", "dots: green/red = above/below the survey"))));
    }

    // ---- live: the clock every second, row states every minute, a refetch every 2 minutes while today is in the window
    let lastMin = "";
    v.every(1000, () => {
      const p = C.localParts(nowIso(), tz);
      clock.textContent = p.hms;
      if (p.hm !== lastMin) {
        if (lastMin) restate();
        lastMin = p.hm;
      }
    }, { immediate: true });
    const restate = () => {
      const now = Date.now(), nextId = C.nextEventId(shown, now), tl = todayNow();
      root.querySelectorAll<HTMLElement>("[data-id]").forEach((n) => {
        const e = byId.get(n.dataset.id!);
        if (!e) return;
        const s = C.rowState(e, now, nextId, tl);
        n.classList.remove("past", "live", "next", "upcoming");
        n.classList.add(s);
      });
    };
    const live = W.from <= todayNow() && todayNow() <= W.to;
    if (live) v.every(120_000, async () => {
      try {
        const x = await fetchCal();
        if (v.signal.aborted) return;
        d = x;
        accept(x);
        draw(true);
      } catch { /* keep the last answer; the status badge ages */ }
    });
    const onAlerts = () => root.querySelectorAll<HTMLElement>("[data-bell]").forEach((b) => {
      const on = alertIds().has(b.dataset.bell!);
      b.classList.toggle("on", on);
    });
    addEventListener("pbb:eco-alerts", onAlerts);
    v.onDispose(() => removeEventListener("pbb:eco-alerts", onAlerts));

    draw(false);
  },
});
