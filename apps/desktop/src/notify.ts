// Notices for new ALRT filings and triggered SALT rules. The ALRT/SALT badge polls (functions/alerts.ts, tools.ts) hand
// their latest unread items to announce(); new ones reach the user as a system notification (Web Notifications API,
// when the WebView offers it, permission was granted and the app is in the background) or else as a card in an in-app
// stack. Off until switched on from the toggle in the ALRT/SALT toolbars; the choice is kept in localStorage.
import { t } from "./format";
import { load, save } from "./state";
import { el, toast } from "./ui";

export type Channel = "alrt" | "salt";
export interface Notice { id: number; title: string; body: string }

/** Fired on window when a notice is clicked; detail = the command line that shows the items (main.ts runs it). */
export const NOTIFY_OPEN = "pbb:notify-open";

const PREF_KEY = "pbb.notify";       // { on, asked }: notices wanted; the system permission was requested once
const SEEN_KEY = "pbb.notify.seen";  // highest item id already handed to announce(), per channel
const OPEN_CMD: Record<Channel, string> = { alrt: "ALRT NL", salt: "SALT" };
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
  if (!fresh.length) return;
  // System notifications reach a minimised or background window; while the user looks at the app a card is enough.
  const show = systemGranted() && (document.hidden || !document.hasFocus()) ? systemNotice : cardNotice;
  const each = fresh.length > MAX_EACH ? MAX_EACH - 1 : MAX_EACH;
  fresh.slice(0, each).forEach((n) => show(channel, n));
  const rest = fresh.length - each;
  if (rest > 0) show(channel, { id: 0, title: t(`+${rest} novos`, `+${rest} more`),
                                body: channel === "alrt" ? t("Abra o ALRT para ver todos", "Open ALRT to see them all") : t("Abra o SALT para ver todos", "Open SALT to see them all") });
}

function openChannel(channel: Channel) {
  window.focus();
  dispatchEvent(new CustomEvent(NOTIFY_OPEN, { detail: OPEN_CMD[channel] }));
}

function systemNotice(channel: Channel, n: Notice) {
  try {
    const note = new Notification(n.title, { body: n.body, tag: `pbb-${channel}-${n.id}` });
    note.onclick = () => {
      note.close();
      openChannel(channel);
    };
  } catch {
    cardNotice(channel, n); // some WebViews expose the API but refuse to construct (e.g. outside a service worker)
  }
}

let stack: HTMLElement | null = null;

function cardNotice(channel: Channel, n: Notice) {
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
    onclick: () => { close(); openChannel(channel); },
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
