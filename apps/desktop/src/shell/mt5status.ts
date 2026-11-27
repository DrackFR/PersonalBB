// Is the user's MetaTrader 5 usable right now? GET /api/mt5/status (mt5feed.py): pack "realtime" installed, terminal
// open, logged in and connected to the broker. Shared by the header bid / ask (bidask.ts) and the MT5 function, kept
// MAX_AGE_MS so the panels polling B3 symbols do not each ask. An older worker without the route answers null.
import { api } from "../api";

export interface Mt5Status {
  available: boolean;
  state: "connected" | "disconnected" | "not_running" | "no_pack" | "not_windows" | "disabled" | "busy" | "error" | string;
  broker?: string | null; terminal?: string | null; build?: number | null; ping_ms?: number | null;
  source?: string; message?: string | null; offset_s?: number; offset_basis?: string; checked_at?: string;
}

const MAX_AGE_MS = 15_000;
let cached: { at: number; p: Promise<Mt5Status | null> } | null = null;

export function mt5Status(fresh = false): Promise<Mt5Status | null> {
  const now = Date.now();
  if (!fresh && cached && now - cached.at < MAX_AGE_MS) return cached.p;
  const p = api<Mt5Status>("/api/mt5/status", { timeoutMs: 12_000 }).catch(() => null);
  cached = { at: now, p };
  return p;
}

/** B3-looking ids MT5 can serve (mt5feed.candidates, strict): PETR4, TAEE11, PETRK300, WIN, WINZ26, WIN$N, DOL, IBOV. */
const ROOTS = "WIN|IND|WDO|DOL|BGI|CCM|ICF|SJC|DI1|DAP|BIT|ETR|SOL|WSP|ISP|EUR|WEU|T10|OZ1|GLD|WBG";
const B3_RE = new RegExp(`^(?:[A-Z][A-Z0-9]{3}\\d{1,2}F?|[A-Z]{4}[A-X]\\d{2,4}[A-Z]?|(?:${ROOTS})(?:[$@][A-Z]?|[FGHJKMNQUVXZ]\\d{2})?|IBOV(?:\\.IDX)?|\\^BVSP|DOLAR)(?:\\.SA)?$`);

export const isB3Symbol = (sec: string) => B3_RE.test(sec.trim().toUpperCase());
