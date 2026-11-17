// SALT badge (status bar counter + notices), split from tools.ts so the boot chunk carries only this: tools.ts (SALT,
// QL, NSE, SNAP, APIDOC) loads on first use of one of its functions. Helper module: registers nothing.
import { api } from "../api";
import { num, t } from "../format";
import { announce } from "../notify";
import { settings } from "../state";

/** Trigger text: the worker's Portuguese message, rebuilt from the numbers for the English UI. */
export function triggerText(tr: any): string {
  const d = tr.detail ?? {};
  if (settings.lang !== "en" || tr.kind === "news" || !tr.detail) return tr.message;
  const tk = tr.ticker ?? "";
  switch (tr.kind) {
    case "above": case "below":
      return `${tk} ${num(d.last)} crossed ${tr.kind} ${num(d.level)} (was ${num(d.ref)})`;
    case "move": return `${tk} ${d.pct >= 0 ? "+" : ""}${num(d.pct)}% on the day`;
    case "high52": case "low52":
      return `${tk} ${num(d.last)}: ${num(Math.abs(d.pct ?? 0), 1)}% from the 52-week ${tr.kind === "high52" ? "high" : "low"} (${num(d.extreme)})`;
    case "volume": return `${tk} volume ${num(d.ratio, 1)}× the 20-session average`;
    case "tech": return d.message_en ?? tr.message;  // techscreen.evaluate_rule writes its English message
  }
  return tr.message;
}

let tickNow: (() => void) | null = null;
/** Poll now (after a trigger was checked or acknowledged in SALT); no-op while the badge is not running. */
export const saltTick = (): void => tickNow?.();

/** Poll the count of unacknowledged SALT triggers every 60 s and hand the latest ones to the notices (mirrors
 *  startAlertBadge). Returns a stop function. */
export function startSaltBadge(onCount: (n: number) => void): () => void {
  let stopped = false;
  const tick = async () => {
    try {
      const d = await api("/api/salt?unacked=1&limit=20");
      if (stopped) return;
      onCount(d.unacked_count ?? 0);
      announce("salt", (d.triggers as any[]).map((tr) => ({ id: tr.id, title: `SALT · ${tr.ticker ?? t("notícia", "news")}`, body: triggerText(tr) })));
    } catch {
      /* worker unavailable: keep the last count */
    }
  };
  tickNow = tick;
  void tick();
  const timer = setInterval(tick, 60_000);
  return () => {
    stopped = true;
    clearInterval(timer);
    if (tickNow === tick) tickNow = null;
  };
}
