// A small Excel workbook (.xlsx) writer for "Export to Excel" of a panel: values only — numbers, text, booleans, percentages —, a
// bold frozen header, column widths. No library: the parts are stored (uncompressed) in a ZIP built here. Pure
// (tests/shellfns.test.ts); the worker's xlsxw.py stays the writer of the models with formulas (DCF).

export type Cell = string | number | boolean | null | undefined | { v: number; pct: true };
export interface Sheet {
  name: string;
  /** Lines above the table (command, source, time); a blank line follows them. */
  meta?: string[];
  header: string[];
  rows: Cell[][];
}

const MAX_TEXT = 32_767;
// XML 1.0 forbids these; a lone surrogate would be one too
const ILLEGAL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f￾￿]|[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g;
const esc = (s: string) => s.replace(ILLEGAL, "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** 1 -> "A", 27 -> "AA". */
export function colName(n: number): string {
  let s = "";
  for (let k = n; k > 0; k = Math.floor((k - 1) / 26)) s = String.fromCharCode(65 + ((k - 1) % 26)) + s;
  return s;
}

/** Excel's rules for a sheet name (31 characters, none of []:*?/\, no apostrophe at the ends), unique in the workbook. */
export function sheetName(raw: string, taken: Set<string>): string {
  const base = (raw.replace(ILLEGAL, "").replace(/[[\]:*?/\\]+/g, " ").replace(/^'+|'+$/g, "").replace(/\s+/g, " ").trim() || "Sheet").slice(0, 31);
  let name = /^history$/i.test(base) ? `${base}_` : base;
  for (let i = 2; taken.has(name.toLowerCase()); i++) name = `${base.slice(0, 28 - String(i).length)} (${i})`;
  taken.add(name.toLowerCase());
  return name;
}

function cellXml(c: Cell, ref: string, style = 0): string {
  const s = style ? ` s="${style}"` : "";
  if (c === null || c === undefined || c === "") return "";
  if (typeof c === "object") return Number.isFinite(c.v) ? `<c r="${ref}" s="2"><v>${c.v}</v></c>` : "";
  if (typeof c === "number") return Number.isFinite(c) ? `<c r="${ref}"${s}><v>${c}</v></c>` : "";
  if (typeof c === "boolean") return `<c r="${ref}"${s} t="b"><v>${c ? 1 : 0}</v></c>`;
  return `<c r="${ref}"${s} t="inlineStr"><is><t xml:space="preserve">${esc(c.slice(0, MAX_TEXT))}</t></is></c>`;
}

const textOf = (c: Cell) => (c === null || c === undefined ? "" : typeof c === "object" ? `${(c.v * 100).toFixed(2)}%` : String(c));

function sheetXml(sh: Sheet): string {
  const lines: { cells: Cell[]; style?: number }[] = [];
  for (const m of sh.meta ?? []) lines.push({ cells: [m] });
  if (sh.meta?.length) lines.push({ cells: [] });
  const top = lines.length + (sh.header.length ? 1 : 0);
  if (sh.header.length) lines.push({ cells: sh.header, style: 1 });
  for (const r of sh.rows) lines.push({ cells: r });
  const cols = Math.max(1, sh.header.length, ...sh.rows.slice(0, 500).map((r) => r.length));
  const widths = Array.from({ length: cols }, (_, i) =>
    Math.min(60, Math.max(8, 2 + Math.max((sh.header[i] ?? "").length, ...sh.rows.slice(0, 300).map((r) => textOf(r[i]).length)))));
  const body = lines.map((l, i) => {
    const xml = l.cells.map((c, j) => cellXml(c, `${colName(j + 1)}${i + 1}`, l.style)).join("");
    return xml ? `<row r="${i + 1}">${xml}</row>` : "";
  }).join("");
  const pane = sh.header.length ? `<sheetViews><sheetView workbookViewId="0"><pane ySplit="${top}" topLeftCell="A${top + 1}" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>` : "";
  return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">${pane}`
    + `<cols>${widths.map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`).join("")}</cols><sheetData>${body}</sheetData></worksheet>`;
}

const STYLES = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">`
  + `<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>`
  + `<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>`
  + `<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>`
  + `<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>`
  + `<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>`
  + `<xf numFmtId="10" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs></styleSheet>`;

/** The workbook's bytes. */
export function workbook(sheets: Sheet[]): Uint8Array {
  const taken = new Set<string>();
  const list = (sheets.length ? sheets : [{ name: "Sheet", header: [], rows: [] }]).map((s) => ({ ...s, name: sheetName(s.name, taken) }));
  const rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships", pkg = "http://schemas.openxmlformats.org/package/2006/relationships";
  const head = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n`;
  const files: [string, string][] = [
    ["[Content_Types].xml", `${head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>`
      + `<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>`
      + `<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>`
      + `${list.map((_, i) => `<Override PartName="/xl/worksheets/sheet${i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`).join("")}</Types>`],
    ["_rels/.rels", `${head}<Relationships xmlns="${pkg}"><Relationship Id="rId1" Type="${rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>`],
    ["xl/workbook.xml", `${head}<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="${rel}"><sheets>`
      + `${list.map((s, i) => `<sheet name="${esc(s.name)}" sheetId="${i + 1}" r:id="rId${i + 1}"/>`).join("")}</sheets></workbook>`],
    ["xl/_rels/workbook.xml.rels", `${head}<Relationships xmlns="${pkg}">${list.map((_, i) => `<Relationship Id="rId${i + 1}" Type="${rel}/worksheet" Target="worksheets/sheet${i + 1}.xml"/>`).join("")}`
      + `<Relationship Id="rId${list.length + 1}" Type="${rel}/styles" Target="styles.xml"/></Relationships>`],
    ["xl/styles.xml", STYLES],
    ...list.map((s, i): [string, string] => [`xl/worksheets/sheet${i + 1}.xml`, sheetXml(s)]),
  ];
  const enc = new TextEncoder();
  return zip(files.map(([name, text]) => [name, enc.encode(text)]));
}

// ------------------------------------------------------------------------------------------------------------ zip (stored)
let table: Uint32Array | null = null;
export function crc32(data: Uint8Array): number {
  if (!table) {
    table = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
      let c = i;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      table[i] = c >>> 0;
    }
  }
  let c = 0xffffffff;
  for (let i = 0; i < data.length; i++) c = table[(c ^ data[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** A ZIP of the files, not compressed; every entry carries the same fixed date, so the same table gives the same bytes. */
export function zip(files: [name: string, data: Uint8Array][]): Uint8Array {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [];
  const dir: Uint8Array[] = [];
  let at = 0;
  for (const [name, data] of files) {
    const nm = enc.encode(name), crc = crc32(data);
    const fields = (v: DataView, o: number) => {
      v.setUint16(o, 20, true); v.setUint16(o + 2, 0x0800, true); v.setUint16(o + 4, 0, true); v.setUint16(o + 6, 0, true); v.setUint16(o + 8, 0x21, true);
      v.setUint32(o + 10, crc, true); v.setUint32(o + 14, data.length, true); v.setUint32(o + 18, data.length, true); v.setUint16(o + 22, nm.length, true); v.setUint16(o + 24, 0, true);
    };
    const local = new Uint8Array(30 + nm.length), lv = new DataView(local.buffer);
    lv.setUint32(0, 0x04034b50, true);
    fields(lv, 4);
    local.set(nm, 30);
    const central = new Uint8Array(46 + nm.length), cv = new DataView(central.buffer);
    cv.setUint32(0, 0x02014b50, true);
    cv.setUint16(4, 20, true);
    fields(cv, 6);
    cv.setUint32(42, at, true);
    central.set(nm, 46);
    parts.push(local, data);
    dir.push(central);
    at += local.length + data.length;
  }
  const size = dir.reduce((s, d) => s + d.length, 0);
  const end = new Uint8Array(22), ev = new DataView(end.buffer);
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(8, files.length, true);
  ev.setUint16(10, files.length, true);
  ev.setUint32(12, size, true);
  ev.setUint32(16, at, true);
  const out = new Uint8Array(at + size + 22);
  let o = 0;
  for (const p of [...parts, ...dir, end]) { out.set(p, o); o += p.length; }
  return out;
}

/** The text of a figure as a number in Excel ("1.234,5" in Portuguese, "-3.2%", "(1,200)"); null for anything else. */
export function figureOf(text: string, lang: "pt" | "en"): Cell {
  let s = text.trim().replace(/[−–]/g, "-").replace(/ /g, " ");
  if (!s || s === "-" || s === "—") return null;
  const neg = /^\(.*\)$/.test(s);
  if (neg) s = `-${s.slice(1, -1)}`;
  const pct = s.endsWith("%");
  if (pct) s = s.slice(0, -1).trim();
  s = s.replace(/^([+-]?)\s+/, "$1");
  const ok = lang === "pt" ? /^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?$/ : /^[+-]?(?:\d{1,3}(?:,\d{3})+|\d*)(?:\.\d+)?$/;
  if (!ok.test(s) || !/\d/.test(s)) return null;
  const digits = s.replace(/^[+-]/, "");
  if (/^0\d/.test(digits) && !/[.,]/.test(digits)) return null; // "007": a code
  const n = Number(lang === "pt" ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, ""));
  if (!Number.isFinite(n)) return null;
  return pct ? { v: Math.round(n * 1e6) / 1e8, pct: true } : n;
}
