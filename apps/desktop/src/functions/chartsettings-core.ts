import { normOf, resampleBars, type CBar, type Freq } from "./chart-core";
import type { ChartDefaults } from "./chartdefaults";

/** Explicit per-graph instructions always win over comparison defaults. */
export function comparisonMode(tails: string[], compared: boolean, fallback: string) {
  const picked = tails.some((x) => ["PX", "B100", "LAX"].includes(x) || x.startsWith("NORM:"));
  const use = !compared || picked ? tails : [...tails, ["PCT", "VIS"].includes(fallback) ? "NORM:" + fallback : fallback];
  return { norm: normOf(use, compared, "PX"), separate: use.includes("LAX") };
}

export function historyBars(input: CBar[], freq: Freq, flow: boolean, d: ChartDefaults, today: string, fixedIncome: boolean) {
  const bars = input.filter((b) => (freq === "DAILY" || d.includeToday || b.date !== today)
    && !(fixedIncome && d.skipHolidays && (b.holiday || [0, 6].includes(new Date(b.date).getUTCDay()))));
  if (!d.roll || freq === "DAILY" || !bars.length) return resampleBars(bars, freq, flow);
  // Rolling periods end on the last observation instead of calendar boundaries.
  const end = new Date(bars[bars.length - 1].date + "T00:00:00Z");
  const months = { WEEKLY: 0, MONTHLY: 1, QUARTERLY: 3, SEMI: 6, YEARLY: 12 }[freq];
  const out: CBar[] = [];
  let i = bars.length;
  for (let n = 1; i; n++) {
    const limit = new Date(end);
    if (!months) limit.setUTCDate(end.getUTCDate() - n * 7);
    else {
      limit.setUTCMonth(end.getUTCMonth() - n * months + 1, 0);
      limit.setUTCDate(Math.min(limit.getUTCDate(), end.getUTCDate()));
    }
    const cutoff = limit.toISOString().slice(0, 10);
    const last = i;
    while (i && bars[i - 1].date > cutoff) i--;
    if (i === last) continue;
    const first = bars[i], close = bars[last - 1];
    const group = bars.slice(i, last).map((b) => ({ ...b, date: first.date }));
    out.push({ ...resampleBars(group, freq, flow)[0], date: first.date, _end: close.date });
  }
  return out.reverse();
}

interface Tick { time: number; open: number; close: number; high: number; low: number; volume?: number | null }
/** Group only inside the current exchange session, preserving missing volumes. */
export function intervalBars<T extends Tick>(bars: T[], minutes: number, zone: string, hidePost: boolean): T[] {
  const local = new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const out: T[] = [];
  let prev = -1, start = 0;
  for (const bar of bars) {
    const [h, m] = local.format(bar.time * 1000).split(":").map(Number);
    const minute = h * 60 + m;
    if (hidePost && h >= 16) continue;
    const previous = out.at(-1);
    if (!previous || minute <= prev || bar.time - start >= minutes * 60) {
      out.push({ ...bar });
      start = bar.time;
    } else {
      previous.high = Math.max(previous.high, bar.high);
      previous.low = Math.min(previous.low, bar.low);
      previous.close = bar.close;
      if (bar.volume != null) previous.volume = (previous.volume ?? 0) + bar.volume;
    }
    prev = minute;
  }
  return out;
}
