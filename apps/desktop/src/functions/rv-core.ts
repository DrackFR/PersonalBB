export type Point = { date: string; value: number | null };
export type Row = { ticker: string; name: string | null; currency: string } & Record<string, string | number | null>;

export function peerIds(input: string, target: string) {
  const ids = input.toUpperCase().split(/[,;\s]+/).map(s => s.replace(/\.YF$/, "")).filter(Boolean).map(s =>
    /^[A-Z][A-Z0-9-]*$/.test(s) && !/^[A-Z]{4}\d{1,2}[A-Z]?$/.test(s) ? s + ".US" : s);
  return [...new Set(ids.filter(s => s !== target))];
}

export function mean(values: unknown[]) {
  const valid = values.filter((n): n is number => typeof n === "number" && Number.isFinite(n));
  return valid.length ? valid.reduce((a, b) => a + b, 0) / valid.length : null;
}

// Match trading dates exactly. Never carry a stale multiple through a gap or include loss-making P/Es.
export function premiums(target: Point[], peers: Point[][]) {
  const days = new Map<string, number[]>();
  for (const series of peers) for (const {date, value} of series) {
    if (value == null || value <= 0) continue;
    if (!days.has(date)) days.set(date, []);
    days.get(date)!.push(value);
  }
  return target.flatMap(({date, value}) => {
    const group = days.get(date) ?? [];
    const avg = mean(group);
    return avg && value != null && value > 0 ? [{date, premium: value / avg - 1, count: group.length}] : [];
  });
}
