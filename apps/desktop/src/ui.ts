import { ApiError } from "./api";
import { ageMinutes, t } from "./format";
import type { Badge, ExportData, StatusInfo, View } from "./types";

type Child = Node | string | number | null | undefined | false;

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, any> = {},
  ...children: (Child | Child[])[]
): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(e.style, v);
    else e.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : String(c));
  }
  return e;
}

/** replaceChildren that skips null/false children (for conditional sections). */
export function fill(target: Element, ...children: Child[]) {
  target.replaceChildren(...children.filter((c) => c !== null && c !== undefined && c !== false).map((c) => (c instanceof Node ? c : String(c))));
}

export function loading(v: View, source: string) {
  v.body.replaceChildren(
    el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })),
  );
  const timer = setTimeout(() => {
    v.body.querySelector(".skeleton")?.append(el("div", { class: "slow" }, t(`Ainda carregando… (fonte: ${source})`, `Still loading… (source: ${source})`)));
  }, 3000);
  v.onDispose(() => clearTimeout(timer));
}

export function showError(v: View, e: unknown) {
  if ((e as any)?.name === "AbortError") return;
  const msg = e instanceof Error ? e.message : String(e);
  const src = e instanceof ApiError && e.source ? e.source : "";
  v.body.replaceChildren(
    el("div", { class: "err", role: "alert" },
      el("strong", {}, src ? t(`Falha ao consultar ${src}`, `Request to ${src} failed`) : t("Erro", "Error")),
      el("div", {}, msg)),
  );
  v.status({ source: src || undefined, badge: "error", badgeText: t("erro", "error") });
}

export function emptyState(v: View, ptText: string, enText: string, examples: string[] = []) {
  v.body.replaceChildren(
    el("div", { class: "empty" }, t(ptText, enText),
      examples.length ? el("div", { class: "ex" }, examples.map((x) => el("button", { class: "chip", onclick: () => v.run(x) }, x))) : null),
  );
}

/** Freshness badge from an ingestion timestamp and a TTL in minutes. */
export function freshness(ingested: string | null | undefined, ttlMin: number, stale = false): { badge: Badge; badgeText: string } {
  const age = ageMinutes(ingested);
  if (stale || (age !== null && age > ttlMin)) {
    return { badge: "stale", badgeText: t(`Desatualizado · ${age ?? "?"} min`, `Stale · ${age ?? "?"} min`) };
  }
  return { badge: "fresh", badgeText: t("atual", "fresh") };
}

export function sourceBadge(source: string | undefined, ingested: string | null | undefined, ttlMin: number, stale = false): Partial<StatusInfo> {
  if (source?.startsWith("FIXTURE")) return { badge: "fixture", badgeText: "FIXTURE" };
  if (source?.includes("manual")) return { badge: "manual", badgeText: "Manual" };
  return freshness(ingested, ttlMin, stale);
}

export interface Col<T> {
  key: string;
  label: string;
  num?: boolean;
  fmt?: (v: any, row: T) => Child;
  cls?: (v: any, row: T) => string;
  title?: (row: T) => string | undefined;
  raw?: (row: T) => string | number | null | undefined;
  /** Fill the cell green/red by the sign of the raw value (heat-map cells). */
  heat?: boolean;
  /** Tooltip for the column header. */
  headTitle?: string;
  /** Fixed column width in a `fit` table (e.g. "90px"); columns without one share the rest. */
  width?: string;
}

/** Data grid: sticky header, tabular numbers, sortable columns, "—" for missing cells. */
export function table<T extends Record<string, any>>(
  rows: T[],
  cols: Col<T>[],
  opts: { sortable?: boolean; rowClass?: (r: T) => string; onRow?: (r: T) => void; numbered?: boolean; start?: number;
          /** Fit the panel width: fixed layout, long text cut with "…" (full text in the cell tooltip). */ fit?: boolean } = {},
): HTMLTableElement {
  let data = rows.slice();
  let sortKey = "";
  let dir = 1;
  const tbl = el("table", { class: opts.fit ? "grid fit" : "grid", role: "grid" });
  if (opts.fit) {
    // Never squeeze the flexible (text) columns to nothing: below this width the panel scrolls sideways instead.
    const fixed = cols.reduce((s, c) => s + (c.width?.endsWith("px") ? parseFloat(c.width) : 0), opts.numbered ? 44 : 0);
    const flexible = cols.filter((c) => !c.width).length;
    tbl.style.minWidth = `${fixed + flexible * 160}px`;
  }
  const thead = el("thead");
  const tbody = el("tbody");
  const head = el("tr", {}, opts.numbered ? el("th", { style: opts.fit ? { width: "44px" } : undefined }, "") : null, cols.map((c) =>
    el("th", {
      style: opts.fit && c.width ? { width: c.width } : undefined,
      class: [c.num ? "n" : "", opts.sortable ? "sortable" : ""].join(" "),
      "aria-sort": "none",
      title: c.headTitle,
      onclick: opts.sortable ? () => sortBy(c.key) : undefined,
    }, c.label)));
  thead.append(head);
  tbl.append(thead, tbody);

  function sortBy(key: string) {
    dir = sortKey === key ? -dir : -1;
    sortKey = key;
    const col = cols.find((c) => c.key === key)!;
    const val = (r: T) => (col.raw ? col.raw(r) : r[key]);
    data.sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null) return 1;
      if (y == null) return -1;
      return (x > y ? 1 : x < y ? -1 : 0) * dir;
    });
    head.querySelectorAll("th").forEach((th, i) => {
      const c = cols[i - (opts.numbered ? 1 : 0)];
      if (c) th.setAttribute("aria-sort", c.key === key ? (dir > 0 ? "ascending" : "descending") : "none");
    });
    paint();
  }

  function paint() {
    tbody.replaceChildren(...data.map((r, idx) =>
      el("tr", { class: opts.rowClass?.(r) ?? "", onclick: opts.onRow ? (e: Event) => select(e.currentTarget as HTMLElement, r) : undefined,
                 style: opts.onRow ? { cursor: "pointer" } : undefined },
        opts.numbered ? el("td", { class: "rn" }, `${idx + (opts.start ?? 1)})`) : null,
        cols.map((c) => {
          const v = r[c.key];
          const shown = c.fmt ? c.fmt(v, r) : v;
          const missing = shown === null || shown === undefined || shown === "" || shown === "—";
          const hv = c.heat ? (c.raw ? c.raw(r) : v) : null;
          const heat = typeof hv === "number" && hv !== 0 ? (hv > 0 ? "heat-up" : "heat-down") : "";
          return el("td", {
            class: [c.num ? "n" : "", missing ? "missing" : heat, c.cls?.(v, r) ?? ""].join(" "),
            title: missing ? t("Não disponível na fonte", "Not available from the source") : c.title?.(r),
          }, missing ? "—" : shown);
        }))));
  }
  function select(tr: HTMLElement, r: T) {
    tbody.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
    tr.classList.add("sel");
    opts.onRow?.(r);
  }
  paint();
  if (opts.numbered && opts.onRow) {
    // "<n> <GO>" in the command line picks row n (see PanelManager.run).
    tbl.dataset.numbered = String(opts.start ?? 1);
    (tbl as any).pick = (n: number) => {
      const i = n - (opts.start ?? 1);
      const tr = tbody.children[i] as HTMLElement | undefined;
      if (!tr || !data[i]) return false;
      select(tr, data[i]);
      return true;
    };
  }
  return tbl;
}

export function tableExport<T extends Record<string, any>>(name: string, rows: T[], cols: Col<T>[]): ExportData {
  return {
    name,
    header: cols.map((c) => c.label),
    rows: rows.map((r) => cols.map((c) => (c.raw ? c.raw(r) : r[c.key]))),
  };
}

export function sparkline(values: (number | null)[], w = 60, h = 16, color = "var(--accent)"): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("aria-hidden", "true");
  const vs = values.filter((x): x is number => x !== null && !Number.isNaN(x));
  if (vs.length < 2) return svg;
  const min = Math.min(...vs), max = Math.max(...vs);
  const span = max - min || 1;
  const pts = vs.map((v, i) => `${((i / (vs.length - 1)) * (w - 2) + 1).toFixed(1)},${(h - 1 - ((v - min) / span) * (h - 2)).toFixed(1)}`);
  const pl = document.createElementNS(ns, "polyline");
  pl.setAttribute("points", pts.join(" "));
  pl.setAttribute("fill", "none");
  pl.setAttribute("stroke", color);
  pl.setAttribute("stroke-width", "1.2");
  svg.append(pl);
  return svg;
}

export function toast(text: string, ms = 3500) {
  const n = el("div", { class: "toast", role: "status" }, text);
  document.body.append(n);
  setTimeout(() => n.remove(), ms);
}

export function downloadCsv(data: ExportData, meta: string[] = []) {
  const esc = (v: unknown) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",;\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = [...meta.map((m) => `# ${m}`), data.header.map(esc).join(","), ...data.rows.map((r) => r.map(esc).join(","))];
  const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const a = el("a", { href: URL.createObjectURL(blob), download: `${data.name}.csv` });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

export function toTsv(data: ExportData): string {
  return [data.header, ...data.rows].map((r) => r.map((v) => (v === null || v === undefined ? "" : String(v))).join("\t")).join("\n");
}
