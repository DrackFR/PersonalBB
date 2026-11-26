// FactSet helpers shared by FH, COMP, EST and DCF. FactSet data is licensed to the user for viewing only: it comes from
// /api/factset/* (memory-only on the worker, no-store, never callable by ASK) and is kept out of panel exports, SNAP
// and saved state — callers merge it into what they draw, never into what they export or save.
import { api, qs } from "../api";
import { macroId } from "../command";
import { bilingual, t } from "../format";

export interface FsPeriod { label: string; fy: number | null; month: number | null; kind: "actual" | "estimate" }
export interface FsRow { key: string; label: string; unit: "money" | "money_unit" | "pct" | "per_share" | "x" | "days"; values: (number | null)[] }
export interface FsHighlights {
  ticker: string; fs_id: string; fsym_id: string | null; entity_type: string | null; industry: string | null;
  no_coverage: boolean; message: string | null; currency: string | null; periodicity: string | null;
  notes: string[]; sources: string[]; periods: FsPeriod[]; rows: FsRow[]; fetched_at: string; source: string;
}
export interface FsFy { label: string; fy: number; revenue: number | null; ebitda: number | null; ebit: number | null;
  net_income: number | null; eps_diluted: number | null; dividend_per_share: number | null }
export interface FsForward { ticker: string; fs_id?: string; currency?: string | null; fy1?: FsFy; fy2?: FsFy; error?: string }

let yes = false, asking: Promise<boolean> | null = null, askedAt = 0;
const ASK_AGAIN_MS = 30_000;

/** Whether a FactSet key is saved. A "yes" is kept; a "no" is asked again after a while (the key may have just been saved
 *  in SOURCES), and a worker that did not answer (the app is still starting) is asked again at once. */
export function fsConfigured(): Promise<boolean> {
  if (yes) return Promise.resolve(true);
  if (asking && Date.now() - askedAt < ASK_AGAIN_MS) return asking;
  askedAt = Date.now();
  asking = api<{ configured: boolean }>("/api/factset/status").then((r) => (yes = !!r.configured), () => { asking = null; return false; });
  return asking;
}

const BARE_US = /^[A-Z]{1,5}$/;
/** A B3 stock: PETR4, TAEE11, and the roots with a digit (B3SA3, M1TA34). */
const B3 = /^[A-Z][A-Z0-9]{3}\d{1,2}[A-Z]?$/;
/** The id FactSet is asked for: a bare US ticker ("NVDA", as a W row quoted by brapi may carry) is NVDA.US — B3 codes
 *  always end in a digit and the macro words (IBOV, CDI…) are not stocks. */
export const fsId = (sec: string): string => (BARE_US.test(sec) && macroId(sec) === undefined ? `${sec}.US` : sec);
/** FactSet accepts B3 stocks and US stocks. */
export const fsSupported = (sec: string | undefined | null) => !!sec && (B3.test(sec) || /^[A-Z0-9.]{1,10}\.US$/.test(fsId(sec)));

export const fsHighlights = (sec: string, actual: number, estimate: number, signal?: AbortSignal) =>
  api<FsHighlights>(`/api/factset/fh/${encodeURIComponent(fsId(sec))}?${qs({ actual, estimate })}`, { signal });

export const fsConsensus = (sec: string, signal?: AbortSignal) =>
  api<{ currency: string | null; items: { metric: string; period: string; fiscal_end: string; kind: string; value: number }[];
        no_coverage: boolean; message: string | null; fetched_at: string }>(`/api/factset/consensus/${encodeURIComponent(fsId(sec))}`, { signal });

export const fsForward = (tickers: string[], signal?: AbortSignal) =>
  api<{ items: FsForward[]; fetched_at: string }>(`/api/factset/forward?${qs({ tickers: tickers.join(",") })}`, { signal, timeoutMs: 60_000 });

// ---- forward fields for other screens (W columns, DES box): FY1/FY2 consensus against the screen's own price

/** W/DES fields: key, pt, en, kind (W's extraCol kinds). */
export const FS_FIELDS: [key: string, pt: string, en: string, kind: "multiple" | "pct" | "price" | "money"][] = [
  ["fs_pe1", "P/L FY1ᶠ", "P/E FY1ᶠ", "multiple"],
  ["fs_pe2", "P/L FY2ᶠ", "P/E FY2ᶠ", "multiple"],
  ["fs_eps1", "LPA FY1ᶠ", "EPS FY1ᶠ", "price"],
  ["fs_eps2", "LPA FY2ᶠ", "EPS FY2ᶠ", "price"],
  ["fs_eps_g", "Cresc. LPA FY2/FY1ᶠ", "EPS growth FY2/FY1ᶠ", "pct"],
  ["fs_dy1", "DY FY1ᶠ", "DY FY1ᶠ", "pct"],
  ["fs_dps1", "DPA FY1ᶠ", "DPS FY1ᶠ", "price"],
  ["fs_rev1", "Receita FY1ᶠ", "Revenue FY1ᶠ", "money"],
  ["fs_ebitda1", "EBITDA FY1ᶠ", "EBITDA FY1ᶠ", "money"],
  ["fs_ni1", "Lucro FY1ᶠ", "Net income FY1ᶠ", "money"],
];
export const isFsField = (k: string) => k.startsWith("fs_");

/** The currency a quote of this security is in (B3 = BRL, .US = USD), to refuse a mismatched FactSet currency. */
const quoteCurrency = (sec: string) => (/\.US$/.test(fsId(sec)) ? "USD" : B3.test(sec) ? "BRL" : null);

/** Converts FactSet's figures into the price's currency (dollar and real: PTAX), and says so. */
export interface FxRate { (from: string, to: string | null): number | null; note(from: string, sec: string): string }
let ptax: { at: number; rate: number } | null = null;
/** The dollar in reais, for the B3 companies FactSet reports in dollars (and the other way round); kept half an hour. */
export async function fsFx(): Promise<FxRate> {
  if (!ptax || Date.now() - ptax.at > 1_800_000) {
    const r = await api<{ rows?: { last?: number }[] }>("/api/monitor?tickers=USDBRL.FX").catch(() => null);
    const rate = r?.rows?.[0]?.last;
    if (rate && rate > 0) ptax = { at: Date.now(), rate };
  }
  const usd = ptax?.rate ?? null;
  const fx = ((from: string, to: string | null) => (from === to ? 1 : usd === null ? null : from === "USD" && to === "BRL" ? usd : from === "BRL" && to === "USD" ? 1 / usd : null)) as FxRate;
  fx.note = (from, sec) => {
    const to = quoteCurrency(sec);
    return from === to || fx(from, to) === null ? "" : t(`FactSet em ${from}, convertido para ${to} (USDBRL ${usd!.toFixed(4)})`, `FactSet in ${from}, converted to ${to} (USDBRL ${usd!.toFixed(4)})`);
  };
  return fx;
}

/** Field values for one security at `price` (null when FactSet has no number, or it is in another currency and there is no
 *  rate to convert it). */
export function fsValues(sec: string, f: FsForward | undefined, price: number | null | undefined, fx?: FxRate): Record<string, number | null> {
  const out: Record<string, number | null> = {};
  for (const [k] of FS_FIELDS) out[k] = null;
  if (!f || f.error) return out;
  const cur = quoteCurrency(sec), k = !f.currency || f.currency === cur ? 1 : fx?.(f.currency, cur) ?? null;
  if (k === null) return out;
  const p = price != null && price > 0 ? price : null;
  const at = (x: number | null | undefined) => (x == null ? null : x * k);
  const e1 = at(f.fy1?.eps_diluted), e2 = at(f.fy2?.eps_diluted);
  out.fs_eps1 = e1;
  out.fs_eps2 = e2;
  out.fs_pe1 = p && e1 && e1 > 0 ? p / e1 : null;
  out.fs_pe2 = p && e2 && e2 > 0 ? p / e2 : null;
  out.fs_eps_g = e1 && e1 > 0 && e2 != null ? e2 / e1 - 1 : null;
  out.fs_dps1 = at(f.fy1?.dividend_per_share);
  out.fs_dy1 = p && out.fs_dps1 != null ? out.fs_dps1 / p : null;
  out.fs_rev1 = at(f.fy1?.revenue);
  out.fs_ebitda1 = at(f.fy1?.ebitda);
  out.fs_ni1 = at(f.fy1?.net_income);
  return out;
}

/** Why one figure is blank although FactSet answered: banks report no revenue or EBITDA line, a loss has no P/E… */
export const fsBlank = (): string => t("A FactSet não publica esta linha para a empresa (bancos não têm receita nem EBITDA; prejuízo não tem P/L)",
                                       "FactSet publishes no such line for this company (banks have no revenue or EBITDA; a loss has no P/E)");

/** Why a security has no FactSet figures ("" = it has them, or they were not asked yet). */
export function fsReason(sec: string, f: FsForward | undefined, fx?: FxRate): string {
  if (!fsSupported(sec)) return t("FactSet: só ações da B3 e dos EUA", "FactSet: B3 and US stocks only");
  if (!f) return "";
  if (f.error) return /factset/i.test(f.error) ? bilingual(f.error) : `FactSet: ${bilingual(f.error)}`;
  const cur = quoteCurrency(sec);
  return f.currency && f.currency !== cur && (fx?.(f.currency, cur) ?? null) === null ? t(`FactSet publica em ${f.currency} e o preço está em ${cur}: não comparado`, `FactSet reports in ${f.currency} and the price is in ${cur}: not compared`) : "";
}

// FY1/FY2 by ticker for screens that refresh every few seconds (W): kept in this page's memory for 10 minutes so a
// refresh does not ask the worker again (a ticker that failed: one minute). Never written to storage.
const fwdMemo = new Map<string, { at: number; f: FsForward }>();
const FWD_TTL = 10 * 60_000, FWD_FAIL_TTL = 60_000;
const held = (sec: string) => {
  const x = fwdMemo.get(sec);
  return x && Date.now() - x.at < (x.f.error ? FWD_FAIL_TTL : FWD_TTL) ? x.f : undefined;
};
/** What is in memory now, without asking (a refresh draws it at once). */
export const fsHeld = (sec: string): FsForward | undefined => fwdMemo.get(sec)?.f;
export async function fsForwardMemo(tickers: string[], signal?: AbortSignal): Promise<Map<string, FsForward>> {
  const need = tickers.filter((x) => fsSupported(x) && !held(x));
  for (let i = 0; i < need.length; i += 60) {
    const part = need.slice(i, i + 60);
    const r = await fsForward([...new Set(part.map(fsId))], signal);
    const by = new Map(r.items.map((f) => [f.ticker, f]));
    for (const sec of part) {
      const f = by.get(fsId(sec));
      if (f) fwdMemo.set(sec, { at: Date.now(), f });
    }
  }
  return new Map(tickers.filter((x) => fwdMemo.has(x)).map((x) => [x, fwdMemo.get(x)!.f]));
}

/** The note every FactSet view carries. */
export const fsNotice = () => t("FactSet · só exibição: não é gravado, exportado nem enviado à IA",
                                "FactSet · display only: not stored, exported or sent to AI");
