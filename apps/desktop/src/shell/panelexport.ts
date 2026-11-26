// Output of a panel (Options › Output): CSV, Excel and print for every panel. A function that declares its table (View.setExport)
// exports exactly that; any other panel exports what it shows: its tables, div grids, label / value lines, else its text.
import { ctxToCommand, registry } from "../command";
import { dateTime, t } from "../format";
import { settings } from "../state";
import type { Ctx, ExportData, StatusInfo } from "../types";
import { el, toast } from "../ui";
import type { Cell, Sheet } from "./xlsx";  // the writer itself loads on the first Excel export (boot budget)
import "./panelprint.css";

const clean = (s: string | null | undefined) => (s ?? "").replace(/\s+/g, " ").trim();
const shown = (n: Element) => (n as HTMLElement).offsetParent !== null || (n as HTMLElement).getClientRects().length > 0;
/** The text of a cell: an input's value, else its text (without the sort marks and row numbers the kit draws). */
function cellText(c: Element): string {
  const input = c.querySelector<HTMLInputElement | HTMLSelectElement>("input:not([type=checkbox]):not([type=radio]), select");
  if (input && !clean(c.textContent)) return clean(input instanceof HTMLSelectElement ? input.selectedOptions[0]?.textContent : input.value);
  const copy = c.cloneNode(true) as Element;
  copy.querySelectorAll("style, script, .col-grip, .sort-mark, [aria-hidden=true]").forEach((x) => x.remove());
  return clean(copy.textContent) || clean(c.textContent);
}

/** The heading a table sits under: its caption, its section's header, the last heading before it. */
function titleOf(node: Element, body: Element): string {
  const cap = clean(node.querySelector("caption")?.textContent);
  if (cap) return cap;
  for (let n: Element | null = node; n && n !== body; n = n.parentElement) {
    for (let p = n.previousElementSibling; p; p = p.previousElementSibling) {
      const h = p.matches(".sect, .scr-bh, h2, h3, h4, .card-h, .sd-sec") ? p : p.querySelector(":scope > .sect, :scope > h2, :scope > h3");
      const s = clean(h?.querySelector(".scr-bt")?.textContent ?? h?.textContent);
      if (s) return s.slice(0, 60);
    }
  }
  return "";
}

/** What the panel's body shows, as tables. */
export function tablesOf(body: HTMLElement, name: string): ExportData[] {
  const out: ExportData[] = [];
  for (const tb of body.querySelectorAll("table")) {
    if (!shown(tb) || tb.parentElement?.closest("table")) continue;
    const trs = [...tb.rows].filter(shown);
    const isHead = (r: HTMLTableRowElement) => r.parentElement?.tagName === "THEAD" || (r.cells.length > 0 && [...r.cells].every((c) => c.tagName === "TH"));
    const heads = trs.filter(isHead);
    const head = heads[heads.length - 1];
    const cells = (r: HTMLTableRowElement) => [...r.cells].flatMap((c) => [cellText(c), ...Array(Math.max(0, c.colSpan - 1)).fill("")]);
    const rows = trs.filter((r) => !heads.includes(r)).map(cells).filter((r) => r.some(Boolean));
    if (rows.length) out.push({ name: titleOf(tb, body) || name, header: head ? cells(head) : [], rows });
  }
  for (const g of body.querySelectorAll("[role=grid], [role=table], [role=treegrid]")) {
    if (g.tagName === "TABLE" || g.querySelector("table") || !shown(g)) continue;
    const rows = [...g.querySelectorAll("[role=row]")].filter(shown);
    const head = rows.find((r) => r.querySelector("[role=columnheader]"));
    const list = rows.filter((r) => r !== head).map((r) => [...r.querySelectorAll("[role=cell], [role=gridcell], [role=rowheader]")].map(cellText)).filter((r) => r.some(Boolean));
    if (list.length) out.push({ name: titleOf(g, body) || name, header: head ? [...head.querySelectorAll("[role=columnheader]")].map(cellText) : [], rows: list });
  }
  // label / value lines (screen.ts kvRow, kvStrip, <dl>)
  const pairs: string[][] = [];
  for (const k of body.querySelectorAll(".scr-kv, .scr-si")) if (shown(k)) pairs.push([clean(k.querySelector(".scr-k")?.textContent), clean(k.querySelector(".scr-v")?.textContent)]);
  for (const dt of body.querySelectorAll("dt")) if (shown(dt) && dt.nextElementSibling?.tagName === "DD") pairs.push([clean(dt.textContent), clean(dt.nextElementSibling.textContent)]);
  if (pairs.some(([a, b]) => a || b)) out.push({ name: out.length ? t("Campos", "Fields") : name, header: [t("Campo", "Field"), t("Valor", "Value")], rows: pairs.filter(([a, b]) => a || b) });
  if (!out.length) {
    const lines = (body.innerText ?? "").split(/\n+/).map(clean).filter(Boolean);
    if (lines.length) out.push({ name, header: [t("Texto", "Text")], rows: lines.map((l) => [l]) });
  }
  return out;
}

export interface PanelData { tables: ExportData[]; /** the function's own table */ own: boolean }

/** A panel's data: the table the function declared (when it has rows), else what is on screen. */
export function panelData(exporter: (() => ExportData) | null, body: HTMLElement, ctx: Ctx | null): PanelData {
  try {
    const d = exporter?.();
    if (d?.rows.length) return { tables: [d], own: true };
  } catch (e) { console.warn("export:", e); }
  const name = (ctx ? ctxToCommand(ctx) : "panel").replace(/[^A-Za-z0-9.-]+/g, "_").slice(0, 60);
  return { tables: tablesOf(body, name), own: false };
}

/** The lines above an exported table. */
export function metaLines(ctx: Ctx | null, status: StatusInfo | null, own: boolean): string[] {
  return [`PersonalBB ${ctx ? ctxToCommand(ctx) : ""}`.trim(),
    ...(status?.source ? [`${t("fonte", "source")}: ${status.source}${status.ingested ? ` · ${dateTime(status.ingested)}` : status.event ? ` · ${status.event}` : ""}`] : []),
    ...(status?.base ? [status.base] : []),
    `${t("exportado", "exported")} ${new Date().toISOString()}${own ? "" : ` · ${t("conteúdo da tela", "screen contents")}`}`];
}

function download(data: BlobPart, type: string, name: string) {
  const a = el("a", { href: URL.createObjectURL(new Blob([data], { type })), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

const fileName = (d: ExportData) => d.name.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_").slice(0, 80) || "panel";

/** Excel: one sheet per table, the source and the time above it. */
export async function downloadXlsx(p: PanelData, ctx: Ctx | null, status: StatusInfo | null): Promise<void> {
  if (!p.tables.length) return toast(t("Nada para exportar neste painel", "Nothing to export in this panel"));
  const { figureOf, workbook } = await import("./xlsx");
  const lang = settings.lang === "en" ? "en" : "pt";
  const meta = metaLines(ctx, status, p.own);
  const sheets: Sheet[] = p.tables.slice(0, 40).map((d, i) => ({ name: d.name, meta: i === 0 ? meta : meta.slice(0, 1), header: d.header,
    // the function's own tables carry numbers already; what is read from the screen is text in the user's notation
    rows: d.rows.map((r) => r.map((c): Cell => (typeof c === "string" && !p.own ? figureOf(c, lang) ?? c : c))) }));
  const bytes = workbook(sheets);
  download(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", `${fileName(p.tables[0])}.xlsx`);
}

/** One table of several: each under its name, blank lines between them (CSV and the clipboard). */
export function joined(p: PanelData): ExportData | null {
  if (p.tables.length < 2) return p.tables[0] ?? null;
  const rows: ExportData["rows"] = [];
  for (const [i, d] of p.tables.entries()) {
    if (i) rows.push([], [d.name], ...(d.header.length ? [d.header] : []));
    rows.push(...d.rows);
  }
  return { name: p.tables[0].name, header: p.tables[0].header, rows };
}

// ------------------------------------------------------------------------------------------------------------ print
let printing = false;

/** Print one panel: its header line and its whole body (scrolled parts opened) on a light page, everything else hidden. */
export async function printPanel(root: HTMLElement, ctx: Ctx | null, status: StatusInfo | null): Promise<void> {
  const body = root.querySelector<HTMLElement>(".pbody");
  if (!body || printing) return;
  printing = true;
  const html = document.documentElement, theme = html.dataset.theme;
  // Light first, so the charts redraw themselves in the light tokens before they are copied.
  html.dataset.theme = "light";
  document.body.classList.add("panel-print-prep");
  await new Promise((r) => setTimeout(r, theme === "light" ? 60 : 450));
  const copy = clonePart(root, body);
  const w = Math.max(320, body.clientWidth);
  const def = ctx ? registry.get(ctx.fn) : undefined;
  const page = el("div", { id: "panel-print-root" },
    el("div", { class: "pp-head" }, el("b", {}, ctx ? ctxToCommand(ctx) : "PersonalBB"), el("span", {}, def ? t(...def.title) : ""),
      el("span", { class: "pp-when" }, `PersonalBB · ${dateTime(new Date().toISOString())}`)),
    el("div", { class: "pp-src" }, [status?.source ? `${t("fonte", "source")} ${status.source}` : "", status?.event ? `${t("evento", "event")} ${status.event}` : "",
      status?.ingested ? `${t("ingerido", "ingested")} ${dateTime(status.ingested)}` : "", status?.base ?? ""].filter(Boolean).join(" · ")),
    copy);
  // A4 landscape is about 1040 CSS px between its margins: a wider panel is scaled down to it.
  copy.style.width = `${w}px`;
  (copy.style as CSSStyleDeclaration & { zoom: string }).zoom = String(Math.min(1, 1040 / w));
  const style = el("style", {}, "@page { size: A4 landscape; margin: 10mm; }");
  document.body.append(page);
  document.head.append(style);
  document.body.classList.remove("panel-print-prep");
  document.body.classList.add("panel-printing");
  const done = () => {
    window.removeEventListener("afterprint", done);
    if (theme === undefined) delete html.dataset.theme; else html.dataset.theme = theme;
    document.body.classList.remove("panel-printing");
    page.remove();
    style.remove();
    printing = false;
  };
  window.addEventListener("afterprint", done);
  await Promise.all([...page.querySelectorAll("img")].map((i) => i.decode().catch(() => {})));
  window.print();
  setTimeout(() => { if (printing) done(); }, 60_000); // a host that never says "afterprint"
}

/** A copy of the panel's header strip, quote, tool row and body: canvases as pictures, fields with their values, scrolled parts open. */
function clonePart(root: HTMLElement, body: HTMLElement): HTMLElement {
  const wrap = el("section", { class: "panel pp-panel" });
  for (const src of [".pquote", ".psechead", ".pmenu", ".ptool"].map((s) => root.querySelector<HTMLElement>(`:scope > ${s}`)).concat(body)) {
    if (!src || (src !== body && (!src.offsetParent || !src.childElementCount))) continue;
    const dst = src.cloneNode(true) as HTMLElement;
    const pair = (sel: string) => { const b = [...dst.querySelectorAll<HTMLElement>(sel)]; return [...src.querySelectorAll<HTMLElement>(sel)].map((x, i) => [x, b[i]] as const); };
    for (const [a, b] of pair("canvas")) {
      const cv = a as HTMLCanvasElement;
      const img = el("img", { class: cv.className, style: cv.getAttribute("style") ?? "" }) as HTMLImageElement;
      img.style.width = `${cv.clientWidth}px`;
      img.style.height = `${cv.clientHeight}px`;
      try { if (cv.width && cv.height) img.src = cv.toDataURL("image/png"); } catch { /* a picture of another origin in it: left blank */ }
      b.replaceWith(img);
    }
    for (const [a, b] of pair("input, textarea")) {
      const i = a as HTMLInputElement;
      if (i.type === "checkbox" || i.type === "radio") b.toggleAttribute("checked", i.checked);
      else b.setAttribute("value", i.value);
      if (a.tagName === "TEXTAREA") b.textContent = i.value;
    }
    for (const [a, b] of pair("select")) [...(b as HTMLSelectElement).options].forEach((o, k) => o.toggleAttribute("selected", k === (a as HTMLSelectElement).selectedIndex));
    for (const [a, b] of [[src, dst] as const, ...pair("*")]) {
      if (b instanceof HTMLElement && a instanceof HTMLElement && (a.scrollHeight > a.clientHeight + 2 || a.scrollWidth > a.clientWidth + 2) && /auto|scroll/.test(getComputedStyle(a).overflow)) b.classList.add("pp-open");
    }
    dst.removeAttribute("tabindex");
    wrap.append(dst);
  }
  wrap.querySelectorAll("[id]").forEach((x) => x.removeAttribute("id"));
  return wrap;
}
