/** Pure client helpers. A timeline step ends at receipt time, not exchange time. */
export interface Sample {
  type: string;
  received_at: string;
  time?: string | null;
  seq?: number;
  price?: number;
  qty?: number;
  trade_id?: string;
  inferred_id?: boolean;
  gap_before?: boolean;
  bid?: number;
  ask?: number;
  bids?: { px: number }[];
  asks?: { px: number }[];
}
export interface Capture {
  symbol: string;
  instrument?: string;
  venue: string;
  source?: string;
  fixture?: boolean;
  events: Sample[];
  as_of?: string;
  gap_seconds?: number;
}
export const maxCaptureBytes = 150 * 1024;

export function appendCapture(prev: Capture, sample: Capture): Capture {
  if (prev.symbol !== sample.symbol || prev.venue !== sample.venue || prev.instrument !== sample.instrument ||
      !!prev.fixture !== !!sample.fixture || prev.source !== sample.source) {
    throw new Error("A fonte ou o contrato mudou. Inicie outra gravação.");
  }
  const key = (event: Sample) => JSON.stringify([event.trade_id, event.time, event.price, event.qty]);
  const printed = new Set(prev.events.filter(r => r.type === "trade" && r.trade_id).map(key));
  const events = prev.events.concat(sample.events.filter(r => r.type !== "trade" || !r.trade_id || !printed.has(key(r))));
  const result = { ...prev, events };
  delete result.as_of;
  return result;
}

export function marketSteps(data: Capture) {
  const steps: { time: string; index: number; gaps: number; inferred: number; last: string;
    book: string; phase: string; sourceTime: string }[] = [];
  if (!Array.isArray(data.events) || data.events.length > 10000) throw new Error("Eventos ausentes ou em excesso.");
  const events = data.events.map(row => {
    const at = Date.parse(row.received_at);
    if (!Number.isFinite(at)) throw new Error("Informe received_at com hora e fuso nos eventos.");
    return { row, at };
  }).sort((a, b) => a.at - b.at);
  let gaps = 0, inferred = 0, previous: number | undefined, priorSeq: number | undefined;
  let last = "—", book = "—", phase = "—", sourceTime = "—";
  for (const [i, {row, at}] of events.entries()) {
    const missing = previous !== undefined && at - previous > (data.gap_seconds ?? 10) * 1000;
    const skipped = priorSeq != null && row.seq != null && Number(row.seq) !== Number(priorSeq) + 1;
    if (missing || skipped || row.gap_before || row.type === "disconnect" || row.type === "gap") {
      gaps++;
      book = "—";
    }
    if (row.type === "trade") {
      last = String(row.price ?? "—");
      if (row.inferred_id) inferred++;
    } else if (row.type === "book") {
      book = (row.bids?.[0]?.px ?? row.bid ?? "—") + " / " + (row.asks?.[0]?.px ?? row.ask ?? "—");
    } else {
      // Same phase rules as the worker replay: resume reopens, a source interruption makes it unknown.
      phase = row.type === "resume" ? "open" : row.type === "gap" || row.type === "disconnect" ? "unknown" : row.type;
      book = "—";
    }
    sourceTime = row.time ?? "—";
    const point = { time: row.received_at, index: i + 1, gaps, inferred, last, book, phase, sourceTime };
    // The Python filter includes the entire batch at the same reception timestamp.
    if (steps.at(-1)?.time === row.received_at) steps[steps.length - 1] = point;
    else steps.push(point);
    previous = at;
    priorSeq = row.seq;
  }
  return steps;
}
