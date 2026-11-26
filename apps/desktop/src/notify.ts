// Notices for new ALRT filings, triggered SALT rules and breaking Brazil-feed headlines. The ALRT/SALT badge polls
// (functions/alerts.ts, tools.ts) hand their latest unread items to announce(), the ticker ribbon's poll
// (shell/ribbon.ts) its headlines to announceNews(); new ones reach the user as a system notification (Web
// Notifications API, when the WebView offers it, permission was granted and the app is in the background) or else as
// a card in an in-app stack. Off until switched on from the toggle in the ALRT/SALT toolbars; the choice is kept in
// localStorage. The cards' look: shell/shell.css (.ntf-stack, .ntf).
import { t } from "./format";
import { load, save } from "./state";
import { handStory } from "./storyhand";
import { el, toast } from "./ui";

export type Channel = "alrt" | "salt";
export interface Notice { id: number; title: string; body: string }
/** A Brazil-feed story handed to announceNews(). `hot`: worth a notice (AI score 5 or a regulator alert); null while
 *  the AI has not rated it yet, so the next poll looks at it again. `at`: first publication (ISO). */
export interface NewsNotice { key: string; title: string; body: string; at?: string | null; hot: boolean | null; story?: { key: string; title: string } }
/** Where a notice comes from: an ALRT/SALT channel (numeric ids) or the news feed (string keys). */
type Source = Channel | "news";

/** Fired on window when a notice is clicked; detail = the command line that shows the items (main.ts runs it). */
export const NOTIFY_OPEN = "pbb:notify-open";

const PREF_KEY = "pbb.notify";       // { on, asked }: notices wanted; the system permission was requested once
const SEEN_KEY = "pbb.notify.seen";  // highest item id already handed to announce(), per channel
const NEWS_SEEN_KEY = "pbb.notify.news"; // hashed keys of the headlines already looked at, present ones first
const NEWS_SEEN_MAX = 400;           // kept keys (the feed sends ~40 per poll, so a story still listed is never forgotten)
const NEWS_FRESH_MS = 6 * 3600_000;  // a story first published longer ago than this is recorded, not announced
const OPEN_CMD: Record<Source, string> = { alrt: "ALRT NL", salt: "SALT", news: "NEWS" };
const MAX_EACH = 3;                  // notices per poll and channel: beyond that, the newest two and a "+N" summary
const MAX_CARDS = 6;                 // in-app cards on screen at once (the oldest leave first)
const CARD_MS = 12_000;

interface Prefs { on?: boolean; asked?: boolean }
const prefs = () => load<Prefs>(PREF_KEY, {});
export const notifyOn = () => prefs().on === true;
const systemAvailable = () => typeof Notification !== "undefined";
const systemGranted = () => systemAvailable() && Notification.permission === "granted";

/** Hand a channel's latest items over (any order, already-seen ones included). The first call on a profile only
 *  records where the list stands, so the first start does not replay old items; later calls announce the items above
 *  that mark, when notices are on. The mark moves even while they are off, so switching on never floods either. */
export function announce(channel: Channel, items: Notice[]) {
  const seen = load<Partial<Record<Channel, number>>>(SEEN_KEY, {});
  const mark = seen[channel];
  const top = Math.max(mark ?? 0, ...items.map((n) => n.id));
  if (top !== mark) save(SEEN_KEY, { ...seen, [channel]: top });
  if (mark === undefined || !notifyOn()) return;
  const fresh = items.filter((n) => n.id > mark).sort((a, b) => b.id - a.id);
  deliver(channel, fresh.map((n) => ({ ...n, tag: String(n.id) })),
          channel === "alrt" ? t("Abra o ALRT para ver todos", "Open ALRT to see them all") : t("Abra o SALT para ver todos", "Open SALT to see them all"));
}

/** Hand the news feed's current stories over (newest first). As with announce(), the first call on a profile only
 *  records them, and they are recorded while notices are off; later, a story not looked at before becomes a notice
 *  when it is hot, and is recorded once its verdict is in (hot !== null), so an unrated one is looked at again on
 *  the next poll. Stories first published more than NEWS_FRESH_MS ago are recorded without a notice. */
export function announceNews(items: NewsNotice[]) {
  const stored = load<string[] | null>(NEWS_SEEN_KEY, null);
  const ids = items.map((n) => newsId(n.key));
  // An empty record counts as none: on a new profile the feed is still empty until the worker's first collection.
  if (!stored?.length) {
    if (ids.length) save(NEWS_SEEN_KEY, ids.slice(0, NEWS_SEEN_MAX));
    return;
  }
  const seen = new Set(stored);
  const on = notifyOn();
  const isFresh = items.map((n, i) => !seen.has(ids[i]) && (n.hot !== null || !on));
  const fresh = items.filter((_, i) => isFresh[i]);
  // Present stories go first, so one still listed is never pushed out of the cap by older ones.
  const next = [...new Set([...ids.filter((id, i) => seen.has(id) || isFresh[i]), ...stored])].slice(0, NEWS_SEEN_MAX);
  if (next.length !== stored.length || next.some((id, i) => id !== stored[i])) save(NEWS_SEEN_KEY, next);
  if (!on) return;
  const since = Date.now() - NEWS_FRESH_MS;
  const hot = fresh.filter((n) => n.hot && !(Date.parse(n.at ?? "") < since));
  deliver("news", hot.map((n) => ({ ...n, tag: newsId(n.key) })), t("Abra o NEWS para ver todas", "Open NEWS to see them all"));
}

/** Short stable id of a news key (the keys are URLs, some 400+ characters): 53-bit cyrb53 in base 36. */
function newsId(key: string): string {
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
  for (let i = 0; i < key.length; i++) {
    const c = key.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 2654435761);
    h2 = Math.imul(h2 ^ c, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36);
}

interface Shown { tag: string; title: string; body: string; story?: { key: string; title: string } }

/** Show a poll's new items, newest first: up to MAX_EACH, or the newest two and a "+N" card that opens the list. */
function deliver(src: Source, fresh: Shown[], moreBody: string) {
  if (!fresh.length) return;
  // System notifications reach a minimised or background window; while the user looks at the app a card is enough.
  const show = systemGranted() && (document.hidden || !document.hasFocus()) ? systemNotice : cardNotice;
  const each = fresh.length > MAX_EACH ? MAX_EACH - 1 : MAX_EACH;
  fresh.slice(0, each).forEach((n) => show(src, n));
  const rest = fresh.length - each;
  if (rest > 0) show(src, { tag: "0", title: src === "news" ? t(`+${rest} novas`, `+${rest} more`) : t(`+${rest} novos`, `+${rest} more`), body: moreBody });
}

function openChannel(src: Source, n?: Shown) {
  window.focus();
  // a breaking-news notice opens its own story in the reader (STORY); the "+N" card and the other channels open the list
  const one = src === "news" && n?.story && n.tag !== "0" && handStory(n.story);
  dispatchEvent(new CustomEvent(NOTIFY_OPEN, { detail: one ? "STORY" : OPEN_CMD[src] }));
}

function systemNotice(src: Source, n: Shown) {
  try {
    const note = new Notification(n.title, { body: n.body, tag: `pbb-${src}-${n.tag}` });
    note.onclick = () => {
      note.close();
      openChannel(src, n);
    };
  } catch {
    cardNotice(src, n); // some WebViews expose the API but refuse to construct (e.g. outside a service worker)
  }
}

let stack: HTMLElement | null = null;

function cardNotice(channel: Source, n: Shown) {
  if (!stack?.isConnected) {
    stack = el("div", { class: "ntf-stack", role: "region", "aria-live": "polite", "aria-label": t("Avisos", "Notices") });
    document.body.append(stack);
  }
  let timer = 0;
  const close = () => {
    clearTimeout(timer);
    card.remove();
  };
  const arm = () => { timer = window.setTimeout(close, CARD_MS); };
  // A click anywhere on the card opens the list; keyboard users reach the title button (and × to dismiss, or Esc).
  const card = el("div", {
    class: `ntf ntf-${channel}`, title: t("Abrir", "Open"),
    onclick: () => { close(); openChannel(channel, n); },
    onkeydown: (e: KeyboardEvent) => { if (e.key === "Escape") close(); },
    // Hovered or focused cards stay until the pointer or focus leaves.
    onmouseenter: () => clearTimeout(timer), onmouseleave: arm, onfocusin: () => clearTimeout(timer), onfocusout: arm,
  },
    el("button", { type: "button", class: "ntf-open" }, n.title),
    n.body ? el("p", {}, n.body) : null,
    el("button", { type: "button", class: "ntf-x", title: t("Dispensar", "Dismiss"), "aria-label": t("Dispensar aviso", "Dismiss notice"),
                   onclick: (e: Event) => { e.stopPropagation(); close(); } }, "×"));
  stack.append(card);
  while (stack.childElementCount > MAX_CARDS) stack.firstElementChild?.remove();
  arm();
}

/** How notices are delivered now (toggle tooltip and the toast after switching). */
function deliveryText(): string {
  if (!notifyOn()) return t("Avisos de novos alertas desligados", "Notices of new alerts are off");
  if (systemGranted()) return t("Avisos ligados: notificação do sistema com o app em segundo plano, cartão dentro do app com ele aberto",
                                "Notices on: a system notification while the app is in the background, a card inside it while it is open");
  return systemAvailable() && Notification.permission === "denied"
    ? t("Avisos ligados dentro do app (as notificações do sistema estão bloqueadas para o app)", "Notices on inside the app (system notifications are blocked for the app)")
    : t("Avisos ligados dentro do app", "Notices on inside the app");
}

/** Toolbar toggle (ALRT, SALT): notices of new items on/off. Switching on asks for the system notification permission
 *  the first time (when the WebView supports it); whatever the answer, notices fall back to in-app cards. */
export function notifyToggle(): HTMLElement {
  const b = el("button", { type: "button", class: "chip" }) as HTMLButtonElement;
  const paint = () => {
    const on = notifyOn();
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
    b.textContent = on ? t("Avisos: ligados", "Notices: on") : t("Avisos: desligados", "Notices: off");
    b.title = deliveryText();
  };
  b.addEventListener("click", async () => {
    const p = prefs();
    const on = !p.on;
    const ask = on && !p.asked && systemAvailable() && Notification.permission === "default";
    save(PREF_KEY, { on, asked: p.asked || ask });
    if (ask) await Notification.requestPermission().catch(() => "denied");
    paint();
    toast(deliveryText());
  });
  paint();
  return b;
}
