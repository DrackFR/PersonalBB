export type Call = { date: string; firm: string | null; to: string | null; target: number | null; at?: number };
export type Point = { date: string; value: number };

export function position(grade: string | null) {
  const key = grade?.toLowerCase().replace(/[^a-z]/g, "");
  if (!key) return null;
  if (/^(strongbuy|buy|outperform|marketoutperform|sectoroutperform|overweight|positive|accumulate|add|toppick|convictionbuy)$/.test(key))
    return 1;
  if (/^(strongsell|sell|underperform|marketunderperform|sectorunderperform|underweight|negative|reduce)$/.test(key)) return -1;
  if (/^(hold|neutral|equalweight|marketperform|sectorperform|perform|inline|peerperform)$/.test(key)) return 0;
  return null;
}

export function byFirm<T extends Call>(calls: T[], end: string) {
  const groups = new Map<string, T[]>();
  for (const c of calls.filter((c) => c.date <= end).sort((a, b) => b.date.localeCompare(a.date) || (b.at ?? 0) - (a.at ?? 0))) {
    const key = c.firm?.trim().toLowerCase() || "#" + groups.size;
    const group = groups.get(key) ?? [];
    group.push(c);
    groups.set(key, group);
  }
  return [...groups.values()];
}

// Data Wire convention: trade at the close, ignore unknown grades, require 60 sessions.
// Only rank firms with a known position at the start of the full year.
export function performance(group: Call[], prices: Point[], start: string) {
  const calls = [...group].reverse();
  let j = 0,
    pos = null,
    wealth = 1,
    count = 0;
  for (let i = 1; i < prices.length; i++) {
    const prev = prices[i - 1];
    if (prev.date < start) continue;
    while (j < calls.length && calls[j].date <= prev.date) pos = position(calls[j++].to) ?? pos;
    if (pos == null) return null;
    wealth *= 1 + pos * (prices[i].value / prev.value - 1);
    count++;
  }
  return count >= 60 ? wealth - 1 : null;
}

export function back(day: string, months: number) {
  const d = new Date(day + "T00:00:00Z");
  const n = d.getUTCDate();
  d.setUTCMonth(d.getUTCMonth() - months + 1, 0);
  d.setUTCDate(Math.min(n, d.getUTCDate()));
  return d.toISOString().slice(0, 10);
}
