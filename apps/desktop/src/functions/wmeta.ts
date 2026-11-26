// The library's record of each W list (number, created / opened dates, origin), kept beside the lists themselves and
// shared by W (launchpad.ts), WLIB and WSL. Pure rules in wlist-core.ts.
import { load, save } from "../state";
import { withNumbers, type MetaMap, type SheetMeta } from "./wlist-core";

export const META_KEY = "pbb.wlib.meta";
export const FAV_KEY = "pbb.wlib.favs";
export const metaMap = (): MetaMap => load<MetaMap>(META_KEY, {});

/** Writes part of a list's record. */
export function noteSheet(id: string, p: Partial<SheetMeta>) {
  const all = withNumbers(metaMap(), [id]);
  all[id] = { ...all[id], ...p };
  save(META_KEY, all);
}

/** The record of every list of `ids`, each with its number (given once, in order). */
export function numbered(ids: readonly string[]): MetaMap {
  const before = metaMap(), all = withNumbers(before, ids);
  if (ids.some((id) => before[id]?.no !== all[id].no)) save(META_KEY, all);
  return all;
}

/** Downloads a text as a file. */
export function saveFile(name: string, text: string, type = "application/json") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 1000);
}
