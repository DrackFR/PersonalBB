/** A lab CSV represents one array. Never interpret spreadsheet expressions. */
export const maxCsvBytes = 5 * 1024 * 1024;
export type Row = Record<string, unknown>;
export const isRow = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);

export function parseLabJson(text: string): unknown {
  return JSON.parse(text, (key, v) => {
    if (key === "__proto__" || key === "constructor" || key === "prototype") throw Error("Chave inválida");
    if (typeof v === "number" && !Number.isFinite(v)) throw Error("Número fora do limite");
    return v;
  });
}

export function typedValue(raw: string, sample: unknown): unknown {
  if (typeof sample === "string") return raw;
  const v = raw.trim();
  if (typeof sample === "boolean") {
    if (/^(true|1|sim)$/i.test(v)) return true;
    if (/^(false|0|não|nao)$/i.test(v)) return false;
    throw Error("Use true ou false");
  }
  if (v === "") return undefined;
  if (sample !== null && typeof sample === "object") return parseLabJson(raw);
  const number = /^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:e[+-]?\d+)?$/i.test(v);
  if (typeof sample === "number" || (number && !/^[+-]?0\d/.test(v))) {
    const value = Number(v.replace(",", "."));
    if (!number || !Number.isFinite(value)) throw Error("Número inválido");
    return value;
  }
  return /^(true|false|null)$/i.test(v) ? JSON.parse(v.toLowerCase()) : raw;
}

export function schema(rows: Row[], defaults: Row = {}): Row {
  const fields: Row = Object.assign(Object.create(null), defaults);
  for (const row of rows) {
    for (const [key, value] of Object.entries(row)) {
      if (fields[key] == null) fields[key] = value;
    }
  }
  return fields;
}

export function csvRecords(raw: string, fields: Row = {}): Row[] {
  const text = raw.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  let sep = "", cell = "", quoted = false, ended = false;
  let header: string[] = [], row: string[] = [];
  const result: Row[] = [];
  function endRow() {
    if (row.length === 1 && !row[0].trim()) return;
    if (!header.length) {
      header = row.map(s => s.trim());
      if (header.some(s => !s || ["__proto__", "constructor", "prototype"].includes(s))
          || new Set(header).size !== header.length) throw Error("Cabeçalho vazio, inválido ou duplicado");
      if (!sep) sep = ",";
      return;
    }
    const at = "Registro " + (result.length + 1);
    if (row.length !== header.length) throw Error(at + " com número errado de colunas");
    if (result.length >= 25000) throw Error("Máximo de 25 mil registros");
    const record: Row = {};
    row.forEach((s, i) => {
      if (s === "") return; // optional fields on sparse event rows stay absent
      const key = header[i];
      try {
        record[key] = typedValue(s, Object.hasOwn(fields, key) ? fields[key] : undefined);
      } catch (err) {
        throw Error(at + ", " + key + " · " + String(err));
      }
    });
    result.push(record);
  }
  for (let i = 0; i <= text.length; i++) {
    const ch = text[i] ?? "\n";
    if (quoted) {
      if (ch !== '"') cell += ch;
      else if (text[i + 1] === '"') { cell += '"'; i++; }
      else { quoted = false; ended = true; }
      continue;
    }
    if (!sep && (ch === "," || ch === ";")) sep = ch;
    if (ch === sep || ch === "\n") {
      row.push(cell);
      if (row.length > 256) throw Error("Máximo de 256 colunas");
      if (ch === "\n") { endRow(); row = []; }
      cell = "";
      ended = false;
    } else if (ended) throw Error("Texto inesperado após aspas");
    else if (ch === '"') {
      if (cell) throw Error("Aspas inesperadas");
      quoted = true;
    } else cell += ch;
  }
  if (quoted) throw Error("Aspas sem fechamento");
  if (!result.length) throw Error("Inclua o cabeçalho e pelo menos um registro");
  return result;
}
