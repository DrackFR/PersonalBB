// Opening a sample worksheet (WSL cards, WLIB's Communities folder): its securities — typed, or an index's members of now —
// become a W list of the user's, with the sample's columns and groups.
import { api, qs } from "../api";
import { t } from "../format";
import { toast } from "../ui";
import { allWatchLists, installSheet, watchListLabel } from "./launchpad";
import { metaMap } from "./wmeta";
import type { SharedSheet } from "./wlist-core";
import { typedTickers, type Template } from "./wsltemplates";

const memo = new Map<string, { at: number; p: Promise<string[]> }>();
/** The securities of a sample; an index's members come from their publisher (kept half an hour). Throws when it fails. */
export function tickersOfTemplate(x: Template): Promise<string[]> {
  const m = x.members;
  if (!m) return Promise.resolve(typedTickers(x));
  const hit = memo.get(x.id);
  if (hit && Date.now() - hit.at < 1_800_000) return hit.p;
  const p = ("memb" in m
    ? api<any>(`/api/members/${m.memb}`).then((d) => (d.rows ?? []).map((r: any) => String(r.ticker)))
    : api<any>(`/api/wsl/members?${qs({ index: m.index, n: m.n ?? 100 })}`).then((d) => (d.rows ?? []).map((r: any) => String(r.id))))
    .then((xs: string[]) => {
      if (!xs.length) throw new Error(t("a fonte não devolveu membros", "the source returned no members"));
      return xs;
    });
  memo.set(x.id, { at: Date.now(), p });
  p.catch(() => memo.delete(x.id));
  return p;
}

export async function sheetOfTemplate(x: Template): Promise<SharedSheet> {
  const tickers = await tickersOfTemplate(x);
  const groups = x.groups?.length ? { groups: x.groups.map((g, i) => ({ id: `s${i}`, name: t(...g.name) })),
    of: Object.fromEntries(x.groups.flatMap((g, i) => g.tickers.map((tk) => [tk, `s${i}`]))) } : null;
  return { name: x.list, tickers, cols: x.cols, groups, group: x.by ? { on: true, n: 10, by: x.by } : null };
}

/** The list already made from a sample, if the user still has it. */
export function copyOf(x: Template): string | null {
  const lists = allWatchLists();
  return Object.entries(metaMap()).find(([id, m]) => m.origin === x.id && id in lists)?.[0] ?? null;
}

export const listCmd = (id: string) => (id === "PRINCIPAL" ? "W" : `W @${id}`);

/** The W command of a sample: the user's copy of it, made now when there is none (`again`: a new copy anyway). null = it
 *  failed, and the toast said why. */
export async function commandOfTemplate(x: Template, again = false): Promise<string | null> {
  const mine = again ? null : copyOf(x);
  if (mine) return listCmd(mine);
  try {
    const sheet = await sheetOfTemplate(x);
    const r = installSheet(sheet, "template", x.id);
    if (!r.id) throw new Error(r.error ?? "");
    toast(t(`Planilha ${watchListLabel(r.id)} criada com ${sheet.tickers.length} ativos`, `Worksheet ${watchListLabel(r.id)} created with ${sheet.tickers.length} securities`));
    return listCmd(r.id);
  } catch (e) {
    toast(t(`Não foi possível abrir ${t(...x.title)}: ${(e as Error).message}`, `Could not open ${t(...x.title)}: ${(e as Error).message}`), 6000);
    return null;
  }
}
