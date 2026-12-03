// BRIEF notice: when the scheduled morning brief is ready and the user asked to be told (Alerts ▾ → Notify when ready),
// a system notification while the app is in the background, else a card in the app's notice stack (the .ntf look of
// notify.ts). A click opens BRIEF through NOTIFY_OPEN (main.ts runs the command). Helper module: registers nothing; the
// main window starts it once (`if (!solo) startBriefNotice();`). Polls GET /api/brief/latest, which only reads.
import { api } from "../api";
import { t } from "../format";
import { NOTIFY_OPEN } from "../notify";
import { load, save } from "../state";
import { el } from "../ui";
import { shouldAnnounce, type Latest } from "./brief-core";

const SEEN_KEY = "pbb.brief.seen";   // id of the last edition already announced (or recorded on first run)
const POLL_MS = 5 * 60_000;
const CARD_MS = 15_000;


function open(l: Latest) {
  window.focus();
  dispatchEvent(new CustomEvent(NOTIFY_OPEN, { detail: l.lang === "en" || l.lang === "pt" ? `BRIEF ${l.lang.toUpperCase()}` : "BRIEF" }));
}

function card(l: Latest, title: string, body: string) {
  let stack = document.querySelector<HTMLElement>(".ntf-stack");
  if (!stack) {
    stack = el("div", { class: "ntf-stack", role: "region", "aria-live": "polite", "aria-label": t("Avisos", "Notices") });
    document.body.append(stack);
  }
  let timer = 0;
  const close = () => { clearTimeout(timer); node.remove(); };
  const arm = () => { timer = window.setTimeout(close, CARD_MS); };
  const node = el("div", {
    class: "ntf ntf-brief", title: t("Abrir o briefing", "Open the brief"),
    onclick: () => { close(); open(l); },
    onkeydown: (e: KeyboardEvent) => { if (e.key === "Escape") close(); },
    onmouseenter: () => clearTimeout(timer), onmouseleave: arm, onfocusin: () => clearTimeout(timer), onfocusout: arm,
  },
    el("button", { type: "button", class: "ntf-open" }, title),
    body ? el("p", {}, body) : null,
    el("button", { type: "button", class: "ntf-x", title: t("Dispensar", "Dismiss"), "aria-label": t("Dispensar aviso", "Dismiss notice"),
                   onclick: (e: Event) => { e.stopPropagation(); close(); } }, "×"));
  stack.append(node);
  arm();
}

function show(l: Latest) {
  const title = `${t("Briefing da manhã", "Morning brief")}${l.hero ? ` · ${l.hero}` : ""}`;
  const body = (l.lines ?? []).slice(0, 2).join(" · ");
  const system = typeof Notification !== "undefined" && Notification.permission === "granted" && (document.hidden || !document.hasFocus());
  if (system) {
    try {
      const n = new Notification(title, { body, tag: `pbb-brief-${l.id}` });
      n.onclick = () => { n.close(); open(l); };
      return;
    } catch { /* some WebViews refuse to construct: the in-app card */ }
  }
  card(l, title, body);
}

/** Poll the latest edition every 5 minutes (in the scheduled edition's language) and announce a new scheduled one. Returns a stop function. */
export function startBriefNotice(): () => void {
  let stopped = false;
  const tick = async () => {
    try {
      const l = await api<Latest>("/api/brief/latest", { timeoutMs: 15_000 });
      if (stopped || !l.id) return;
      const seen = load<number | null>(SEEN_KEY, null);
      if (seen === null || l.id > seen) save(SEEN_KEY, l.id);
      if (shouldAnnounce(l, seen)) show(l);
    } catch {
      /* worker unavailable or an older worker without BRIEF: try again later */
    }
  };
  const first = window.setTimeout(tick, 20_000); // after boot settles
  const timer = window.setInterval(tick, POLL_MS);
  return () => { stopped = true; clearTimeout(first); clearInterval(timer); };
}
