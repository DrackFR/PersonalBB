// What BNEF's screen (bnef.ts) and its pages (bnefpages.ts) share: the screen handle, loading and error lines, source lines.
import { api } from "../api";
import { date, srcText, t } from "../format";
import type { ExportData, StatusInfo, View } from "../types";
import { el, fill, toast } from "../ui";
import type { Where } from "./bnef-core";

export interface Item {
  key: string; feed: string; publisher: string; code: string; kind: string; type: string; title: string; url: string; summary: string | null;
  authors: string[] | null; published_at: string | null; lang: string | null; nodes: string[] | null; regions: string[] | null; tickers: string[] | null;
  themes: string[]; doc: string | null; media: any;
}
export interface Filters { q: string; region: string; sector: string; type: string }
export interface Screen {
  v: View;
  where: Where;
  filters: Filters;
  /** False once the panel moved on (or this page was replaced): late answers are dropped. */
  alive(): boolean;
  go(w: Where, f?: Partial<Filters>): void;
  status(s: StatusInfo): void;
  setExport(fn: (() => ExportData) | null): void;
  /** Numbered rows of the page ("<n> <GO>"). */
  setNumbers(fn: ((n: number) => boolean) | null): void;
  open(rows: Item[], i: number): void;
  list(rows: Item[], o?: { start?: number; empty?: string }): HTMLElement;
  research(host: HTMLElement, preset: Partial<Filters> & { days?: number }, o?: { paged?: boolean }): void;
}

export const L2 = (x: string[] | [string, string] | null | undefined) => (x ? t(x[0] ?? "", x[1] ?? "") : "");
export const errText = (e: unknown) => srcText(e instanceof Error ? e.message : String(e));

/** An error line with its own Retry (the rest of the page stays). */
export const errLine = (e: unknown, retry: () => void) => el("div", { class: "bnef-err", role: "alert" }, errText(e), " ",
  el("button", { type: "button", class: "btn sm", onclick: retry }, t("Tentar de novo", "Retry")));
export const loadingLine = (what = "") => el("div", { class: "bnef-wait", "aria-busy": "true" }, t("Carregando", "Loading"), what ? ` ${what}` : "", "…");

/** The newest load of each host: an older answer that arrives late is dropped. */
const newest = new WeakMap<HTMLElement, number>();
let loads = 0;

/** Fetch `path` into `host`: loading line, then draw(d), or an error line with Retry. An answer whose status is "loading" (a large
 *  file on its way to the worker) is asked again every 4 s. */
export function load<T = any>(s: Screen, host: HTMLElement, path: string, what: string, draw: (d: T) => void, timeoutMs = 60_000): void {
  let tries = 0;
  const my = ++loads;
  newest.set(host, my);
  const mine = () => s.alive() && host.isConnected && newest.get(host) === my;
  const run = async () => {
    if (tries++ && !mine()) return;
    if (tries === 1) fill(host, loadingLine(what));
    try {
      const d = await api<any>(path, { signal: s.v.signal, timeoutMs });
      if (!mine()) return;
      if (d?.status === "error") throw new Error(d.error || t("fonte indisponível", "source unavailable"));
      draw(d);
      const busy = d?.status === "loading" || (Array.isArray(d?.pending) ? d.pending.length > 0 : d?.pending > 0)
        || (d?.meta?.status?.state === "collecting" && (d.total ?? 0) < 60);
      if (busy && tries < 60) {
        const timer = setTimeout(run, 4000);
        s.v.onDispose(() => clearTimeout(timer));
      }
    } catch (e) {
      if ((e as any)?.name === "AbortError" || !mine()) return;
      tries = 0;
      fill(host, errLine(e, run));
      s.status({ source: what, badge: "error", badgeText: t("erro", "error") });
    }
  };
  void run();
}

/** "Fonte: … · dado … · baixado …" under a block. */
export const srcLine = (o: { source: string; url?: string | null; at?: string | null; stale?: boolean; extra?: string | null }) =>
  el("div", { class: "bnef-srcline" }, `${t("Fonte", "Source")}: ${o.source}`, o.extra ? ` · ${o.extra}` : "", o.at ? ` · ${t("baixado", "fetched")} ${date(o.at)}` : "",
    o.stale ? ` · ${t("cópia antiga (fonte fora do ar)", "stale copy (source down)")}` : "",
    o.url ? [" · ", el("a", { href: o.url, target: "_blank", rel: "noopener noreferrer" }, t("abrir na fonte", "open at the source"))] : "");

export const http = (u: string | null | undefined): u is string => !!u && /^https?:\/\//i.test(u);
export const openUrl = (u: string | null | undefined) => { if (http(u)) window.open(u, "_blank", "noopener"); else toast(t("Este item não tem link", "This item has no link")); };
