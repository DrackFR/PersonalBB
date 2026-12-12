// Whole lists by drag and drop (docs/pbquant-lists.md). A screen that shows a list of securities declares it with
// View.setList; the panel's title line then shows the list handle (panels.ts), which can be dragged
//  * onto another panel: a menu offers the functions that take a list (W, CGRID, FDMT, ERN, PAIR SCAN…);
//  * into PBQuant Desktop: a list field of a notebook or app (pql.ui.ListField), any text field, or the notebook itself
//    (a new code cell with the list as a Python literal) — pbq/theme/labextension/static/pbqwidgets.js reads it there;
//  * into any other program as plain text, one id per line.
// Lists dragged out of PBQuant (a pql.ui grid, its handle) come back the same way.
import { t } from "./format";
import { type ListKind, type PbbList, encodeList, listCaption, makeList, pythonLiteral } from "./listdrag-core";
import type { MenuItem } from "./menus";
import { settings } from "./state";
import { toast } from "./ui";

export { PBB_LIST, makeList, mayHoldList, readList, type PbbList, type ListItem, type ListKind } from "./listdrag-core";

/** Put a list on a drag that is starting. */
export function startListDrag(e: DragEvent, list: PbbList) {
  if (!e.dataTransfer) return;
  for (const [type, value] of encodeList(list)) e.dataTransfer.setData(type, value);
  e.dataTransfer.effectAllowed = "copy";
  // A small label instead of the browser's snapshot of the button.
  const ghost = document.createElement("div");
  ghost.className = "ldrag-ghost";
  ghost.textContent = caption(list);
  document.body.append(ghost);
  try { e.dataTransfer.setDragImage(ghost, 8, 8); } catch { /* old engine: the default picture */ }
  setTimeout(() => ghost.remove(), 0);
}

export const caption = (list: PbbList) => listCaption(list, settings.lang === "en" ? "en" : "pt");

/** A W list name from where the list came from: letters, digits, _ and - (the rule of W). */
export function wName(list: PbbList): string {
  const base = (list.source && list.source !== "?" ? list.source : "LISTA").toUpperCase().replace(/[^A-Z0-9_-]+/g, "_").replace(/^_+|_+$/g, "");
  const d = new Date(list.at);
  const stamp = Number.isNaN(d.getTime()) ? "" : `_${String(d.getDate()).padStart(2, "0")}${String(d.getMonth() + 1).padStart(2, "0")}`;
  return `${base || "LISTA"}${stamp}`.slice(0, 24);
}

/** Functions of the terminal that take a list, by kind, as command lines. */
function targets(list: PbbList): [label: string, cmd: string][] {
  const ids = list.items.map((x) => x.id);
  const few = ids.slice(0, 60).join(" ");
  const eq: [string, string][] = [
    [t("W — nova lista com estes ativos", "W — new list with these securities"), `W @${wName(list)} ${few}`],
    [t("W — adicionar à lista principal", "W — add to the main list"), `W + ${few}`],
    [t("CGRID — grade de gráficos", "CGRID — chart grid"), `CGRID ${ids.slice(0, 36).join(" ")}`],
    [t("FDMT — fundamentos lado a lado", "FDMT — fundamentals side by side"), `FDMT ${ids.slice(0, 30).join(" ")}`],
    [t("ERN — calendário de resultados", "ERN — earnings calendar"), `ERN ${few}`],
    [t("DVDCAL — calendário de proventos", "DVDCAL — dividend calendar"), `DVDCAL ${few}`],
    [t("PAIR SCAN — pares cointegrados", "PAIR SCAN — cointegrated pairs"), `PAIR SCAN ${ids.slice(0, 40).join(" ")}`],
    [t("PORTOPT — carteira ótima", "PORTOPT — optimal portfolio"), `PORTOPT ${ids.slice(0, 40).join(" ")}`],
  ];
  const bond: [string, string][] = [
    [t("COMB — comparáveis do primeiro título", "COMB — comparables of the first bond"), `COMB ${ids[0]}`],
    [t("SRCH — ver a lista", "SRCH — show the list"), `SRCH ${few}`],
  ];
  const byKind: Record<ListKind, [string, string][]> = { equity: eq, mixed: eq, index: [], fund: [], series: [], bond };
  return byKind[list.kind];
}

/** The menu of a list dropped on a panel (or of the list handle's click): load the first one here, open the list in a
 *  function that takes lists, copy it. `here(cmd)` runs a command in the panel, `load(id)` loads one security. */
export function listMenuItems(list: PbbList, o: { here: (cmd: string) => void; load?: (id: string) => void; dropped: boolean }): MenuItem[] {
  const ids = list.items.map((x) => x.id);
  const first = ids[0];
  const out: MenuItem[] = [];
  if (o.dropped && o.load && first) out.push({ label: t(`Carregar ${first} neste painel`, `Load ${first} in this panel`), head: caption(list), run: () => o.load!(first) });
  targets(list).forEach(([label, cmd], i) => out.push({ label, ...(i === 0 ? { sep: out.length > 0, ...(out.length ? {} : { head: caption(list) }) } : {}), run: () => o.here(cmd) }));
  out.push(
    { label: t("Copiar a lista (um por linha)", "Copy the list (one per line)"), sep: true,
      run: () => copy(ids.join("\n"), t(`${ids.length} ids copiados`, `${ids.length} ids copied`)) },
    { label: t("Copiar como lista Python", "Copy as a Python list"), run: () => copy(pythonLiteral(list), t("Lista Python copiada", "Python list copied")) },
  );
  if (!o.dropped) out.unshift({ label: t("Arraste este ícone para um campo do PBQuant ou outro painel", "Drag this icon onto a PBQuant field or another panel"),
                                head: caption(list), disabled: true, run: () => {} });
  return out;
}

function copy(text: string, done: string) {
  void navigator.clipboard?.writeText(text).then(() => toast(done, 1500), () => toast(t("Não foi possível copiar", "Could not copy")));
}

/** A list of one screen's rows: ids from `pick`, names from `name`, empty ids skipped. */
export function listOf<T>(source: string, title: string, rows: T[], pick: (r: T) => string | null | undefined,
                          kind: ListKind = "equity", name?: (r: T) => string | null | undefined): PbbList {
  return makeList(source, title, rows.map((r) => ({ id: pick(r) ?? "", name: name?.(r) ?? undefined })), kind);
}
