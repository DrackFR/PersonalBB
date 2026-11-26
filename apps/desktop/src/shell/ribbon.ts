// Ticker ribbon: a thin strip above the footer that scrolls right to left, as on the Bloomberg terminal: quotes of the
// main W list (/api/monitor, as W reads them) and the Brazil feed's top headlines (/api/news: AI score 4–5 or a
// regulator alert, rated by functions/newsai.ts, translations with the "Tradução:" label). It pauses under the
// pointer or keyboard focus; a quote opens its CHART, a headline opens that story in the reader (functions/story.ts). The same 60 s poll hands the headlines to
// notify.ts, which turns new score-5 / alert ones into breaking-news notices (also while the strip is switched off).
// Look: ribbon.css (tokens; the "Tradução:" label in --warn).
// Main window only (main.ts mounts it there). With reduced motion the items stand still and scroll by hand.
import { api, qs } from "../api";
import { num, pct, t } from "../format";
import { aiState, aiWanted, headlineText, newsPrefs, rankItems, rated, shownTr, verdictOf, type NewsPrefs, type Verdict } from "../functions/newsai";
import { announceNews, notifyOn, type NewsNotice } from "../notify";
import { handStory } from "../storyhand";
import { load, save, settings } from "../state";
import { el, fill } from "../ui";
import "./ribbon.css";

interface Quote { ticker: string; name?: string | null; last: number | null; r1d: number | null; date?: string | null; error?: string }
interface Story {
  key: string; title: string; summary?: string | null; publisher: string; kind?: string; category?: string | null; alert?: boolean;
  published_at?: string | null; collected_at?: string | null;
}

const PREF_KEY = "pbb.ribbon";        // on/off, default on (travels with the account: sync.ts)
const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"]; // W's default main list (same as launchpad.ts)
const POLL_MS = 60_000;
const SPEED = 60;                     // px per second
const MAX_QUOTES = 60;                // /api/monitor answers for the first 60 tickers
const NEWS_LIMIT = 40;                // newest stories looked at per poll (the ones the AI may rate, each once)
const NEWS_HOURS = 24;
const MAX_HEADLINES = 12;
const FALLBACK_HEADLINES = 6;         // AI off or unavailable: the alerts and the newest stories, so news still shows
const MAX_REPS = 8;                   // a short list repeats until one pass is as wide as the strip

export const ribbonOn = (): boolean => load<boolean>(PREF_KEY, true) !== false;

/** Show or hide the strip (persisted). The news poll behind the notices keeps running either way. */
export function setRibbon(on: boolean) {
  save(PREF_KEY, on);
  apply(true);
}

let root: HTMLElement | null = null;
let view: HTMLElement;                // clips the moving track
let track: HTMLElement;               // [pass, copy]: moves left by half its width, then starts again
let pass: HTMLElement;
let copy: HTMLElement;                // identical second pass, so the loop has no seam
let run: (cmd: string) => void = () => {};
let anim: Animation | null = null;
let hover = false, focus = false;
/** Items on screen (sig: their ids, to tell a new set from fresh figures; html: to skip a repaint that changes nothing). */
interface Frame { nodes: HTMLElement[]; sig: string; html: string; still: boolean }
const NONE: Frame = { nodes: [], sig: "", html: "", still: false };
let cur = NONE;
let pending: Frame | null = null;
let quotes: Quote[] = [], stories: Story[] = [], loaded = false, busy = false;
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

/** Insert the strip before the status bar and start the 60 s poll. Once per window. */
export function mountRibbon(statusbar: HTMLElement, runCmd: (cmd: string) => void): void {
  if (root) return;
  run = runCmd;
  root = el("div", {
    class: "rbn", role: "marquee", "aria-label": t("Cotações da lista W e manchetes", "W list quotes and headlines"), hidden: true,
    onclick: (e: MouseEvent) => {
      const it = (e.target as HTMLElement).closest<HTMLElement>(".rbn-it");
      if (!it) return;
      if (e.detail) it.blur(); // a mouse click would leave the button focused and the strip paused
      if (it.dataset.sec) run(`${it.dataset.sec} CHART`);
      else if (it.classList.contains("rbn-nws")) {
        const g = stories.find((s) => s.key === it.dataset.key);
        if (g && handStory(g)) run("STORY");
        else run("NEWS");
      }
    },
    onmouseenter: () => { hover = true; anim?.pause(); },
    onmouseleave: () => { hover = false; resume(); },
    onfocusin: () => { focus = true; anim?.pause(); },
    onfocusout: (e: FocusEvent) => {
      if (root!.contains(e.relatedTarget as Node | null)) return;
      focus = false;
      if (!reduced.matches) view.scrollLeft = 0; // focusing a clipped item scrolls the view; the loop needs it at 0
      resume();
    },
    // Standing still (reduced motion), the wheel scrolls the items sideways.
    onwheel: (e: WheelEvent) => {
      if (!reduced.matches || !e.deltaY || e.deltaX) return;
      view.scrollLeft += e.deltaY;
      e.preventDefault();
    },
  },
    view = el("div", { class: "rbn-view" },
      track = el("div", { class: "rbn-track" },
        pass = el("div", { class: "rbn-pass" }),
        copy = el("div", { class: "rbn-pass rbn-copy", "aria-hidden": "true" }))));
  statusbar.before(root);
  apply(false);
  reduced.addEventListener("change", () => { paintPass(); loop(); });
  // A wider window may need more repeats of a short list.
  new ResizeObserver(() => { if (cur.nodes.length && !cur.still) paintPass(); }).observe(view);
  addEventListener("storage", (e) => { if (e.key === PREF_KEY) apply(true); }); // :ribbon from a popped-out window
  void poll();
  setInterval(() => void poll(), POLL_MS);
}

function apply(fetchNow: boolean) {
  if (!root) return;
  const on = ribbonOn();
  const was = !root.hidden;
  root.hidden = !on;
  document.body.classList.toggle("rbn-on", on); // lifts toasts and notice cards above the strip (ribbon.css)
  if (!on) {
    anim?.cancel();
    anim = null;
    pending = null;
    cur = NONE;
    return;
  }
  if (was) return;
  paintItems();
  if (fetchNow) void poll(); // quotes are not fetched while the strip is off
}

// ------------------------------------------------------------------ data

async function poll() {
  if (busy) return; // AI rating can outlast a minute
  busy = true;
  try {
    const on = ribbonOn();
    const tickers = on ? load<string[]>("pbb.watch", DEFAULT_WATCH).filter(Boolean).slice(0, MAX_QUOTES) : [];
    const [mon, news] = await Promise.all([
      tickers.length ? api<{ rows: Quote[] }>(`/api/monitor?${qs({ tickers: tickers.join(",") })}`).catch(() => null)
        : Promise.resolve(on ? { rows: [] as Quote[] } : null),
      api<{ groups: Story[] }>(`/api/news?${qs({ limit: NEWS_LIMIT, hours: NEWS_HOURS })}`).catch(() => null),
    ]);
    if (mon) quotes = mon.rows.filter((r) => r.last != null && !r.error);
    if (news) stories = news.groups ?? [];
    loaded ||= !!(mon || news);
    paintItems();
    if (!news) return;
    // Rate only what someone will see: the strip, or a notice. rankItems skips headlines already rated.
    if (aiWanted() && (ribbonOn() || notifyOn())) {
      await rankItems(stories.map((g) => ({ id: g.key, title: g.title, summary: g.summary, source: g.publisher })), undefined, paintItems);
    }
    announceNews(stories.map(notice));
    paintItems();
  } finally {
    busy = false;
  }
}

/** AI verdicts can arrive: it is on and the worker has a key. */
const aiUsable = () => newsPrefs().rate && !aiState.disabled;

/** Headlines for the strip: alerts and AI score 4–5, the hottest first, else in the feed's order (latest first).
 *  Without AI verdicts, the alerts and the newest stories. */
function headlines(): Story[] {
  const sc = (g: Story) => (g.alert ? 5 : rated(verdictOf(g.key))?.score ?? 0);
  if (!aiUsable() && !stories.some((g) => rated(verdictOf(g.key)))) {
    return [...stories.filter((g) => g.alert), ...stories.filter((g) => !g.alert)].slice(0, FALLBACK_HEADLINES);
  }
  return stories.map((g, i) => [g, i] as const).filter(([g]) => sc(g) >= 4)
    .sort((a, b) => sc(b[0]) - sc(a[0]) || a[1] - b[1]).slice(0, MAX_HEADLINES).map(([g]) => g);
}

/** A story as notify.ts sees it: hot = alert or score 5; undecided (null) while the AI may still rate it. */
function notice(g: Story): NewsNotice {
  const v = rated(verdictOf(g.key));
  const at = g.published_at ?? g.collected_at ?? null;
  return {
    key: g.key, at, title: shownTr(verdictOf(g.key)) || g.title,
    body: [t("Urgente", "Breaking"), g.alert ? g.category ?? "" : `${t("relevância", "relevance")} 5/5`, g.publisher, when(at)].filter(Boolean).join(" · "),
    hot: g.alert ? true : v ? v.score === 5 : aiUsable() ? null : false,
    story: g,  // a click on the notice opens this story (STORY, storyhand.ts)
  };
}

/** "14:32" today, "04/11 14:32" otherwise (display time zone). */
function when(iso: string | null | undefined): string {
  const d = new Date(iso ?? "");
  if (Number.isNaN(+d)) return "";
  const day = (x: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(x);
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit",
    ...(day(d) === day(new Date()) ? {} : { day: "2-digit", month: "2-digit" }) }).format(d).replace(",", "");
}

const pctSigned = (x: number | null) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);

// ------------------------------------------------------------------ items

function quoteItem(r: Quote): HTMLElement {
  const x = r.r1d;
  const dir = !x ? "" : x > 0 ? "up" : "down";
  return el("button", { type: "button", class: `rbn-it rbn-q${dir ? ` rbn-${dir}` : ""}`, "data-sec": r.ticker, "data-k": `q:${r.ticker}`,
                        title: [r.name, r.date, t("clique: gráfico", "click: chart")].filter(Boolean).join(" · ") },
    el("b", { class: "rbn-tk" }, r.ticker), " ",
    el("span", { class: "rbn-px" }, [num(r.last), dir === "up" ? "▲" : dir === "down" ? "▼" : "", pctSigned(x)].filter(Boolean).join(" ")));
}

function storyItem(g: Story, prefs: NewsPrefs): HTMLElement {
  const v: Verdict | undefined = verdictOf(g.key);
  const rv = rated(v, prefs);
  const at = g.published_at ?? g.collected_at;
  return el("button", { type: "button", class: `rbn-it rbn-nws${g.alert || rv?.score === 5 ? " rbn-hot" : ""}`, "data-k": `n:${g.key}`, "data-key": g.key,
    title: [g.title, shownTr(v, prefs) ? `${t("Tradução", "Translation")}: ${v!.tr}` : "",
            rv?.score ? `${t("Relevância", "Relevance")} ${rv.score}/5${rv.why ? ` — ${rv.why}` : ""}` : "",
            [g.publisher, when(at)].filter(Boolean).join(" · "), t("clique: ler a notícia", "click: read the story")].filter(Boolean).join("\n") },
    g.kind === "oficial" && g.category ? `${g.category}: ` : null,
    ...headlineText(g.title, v, prefs),
    el("span", { class: "rbn-src" }, ` · ${g.publisher}`));
}

function paintItems() {
  if (!root || root.hidden) return;
  root.setAttribute("aria-label", t("Cotações da lista W e manchetes", "W list quotes and headlines")); // follows :lang
  const heads = headlines();
  const nodes = [
    ...quotes.map(quoteItem),
    ...(heads.length ? [el("span", { class: "rbn-tag", "data-k": "tag" }, t("NOTÍCIAS", "NEWS"))] : []),
    ...heads.map((g) => storyItem(g, newsPrefs())),
  ];
  if (nodes.length) return show(nodes, false);
  if (loaded) show([el("span", { class: "rbn-empty", "data-k": "empty" },
    t("Sem cotações nem manchetes — adicione tickers ao W", "No quotes or headlines — add tickers to W"))], true);
}

// ------------------------------------------------------------------ motion

/** New items: the same ones (fresh figures) are swapped in place; a different set waits for the end of the pass on
 *  screen, so the strip never jumps mid-way. Unchanged items are left alone (an open tooltip stays). */
function show(nodes: HTMLElement[], still: boolean) {
  const next: Frame = { nodes, still, sig: nodes.map((n) => n.dataset.k).join("|"), html: nodes.map((n) => n.outerHTML).join("") };
  if (anim && next.sig !== cur.sig) {
    pending = next;
    return;
  }
  pending = null;
  if (next.html === cur.html && next.still === cur.still) return;
  cur = next;
  paintPass();
  if (!anim) loop();
}

/** Fill one pass (repeated until it is as wide as the strip) and its copy. Repeats stay clickable (not inert: the lead's
 *  [data-sec] menu and drag work on them too) but out of the tab order and hidden from screen readers. */
function paintPass() {
  const { nodes } = cur;
  fill(pass, ...nodes);
  const moving = !reduced.matches && !cur.still;
  const echo = (n: HTMLElement) => {
    const e = n.cloneNode(true) as HTMLElement;
    e.setAttribute("aria-hidden", "true");
    if (e instanceof HTMLButtonElement) e.tabIndex = -1;
    return e;
  };
  for (let n = 1; moving && nodes.length && n < MAX_REPS && pass.offsetWidth < view.clientWidth; n++) pass.append(...nodes.map(echo));
  fill(copy, ...(moving ? [...pass.children].map((x) => echo(x as HTMLElement)) : []));
}

/** One pass: the track moves left by one pass width, then the next starts from 0 (the copy makes that seamless). */
function loop() {
  anim?.cancel();
  anim = null;
  if (pending) {
    cur = pending;
    pending = null;
    paintPass();
  }
  if (!root || root.hidden || reduced.matches || cur.still || !cur.nodes.length) return;
  const w = pass.offsetWidth;
  if (!w) return;
  view.scrollLeft = 0;
  anim = track.animate([{ transform: "translateX(0)" }, { transform: "translateX(-50%)" }], { duration: (w / SPEED) * 1000, easing: "linear" });
  anim.onfinish = loop;
  if (hover || focus) anim.pause();
}

function resume() {
  if (!hover && !focus) anim?.play();
}
