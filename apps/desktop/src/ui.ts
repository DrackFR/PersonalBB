import { ApiError } from "./api";
import { ageMinutes, t } from "./format";
import { load, save, settings } from "./state";
import type { Badge, ExportData, StatusInfo, View } from "./types";
import { attachKit, cellText, closeKitPanel, kitEnabled, kitExport, kitStart, kitTitle, store as kitStore } from "./tablekit";
import type { KitHandle, KitOpts } from "./tablekit";
import { csvCell, matchesFilter, nextSort, reorderFull, sortRows, writePrefs } from "./tablekit-core";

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
  // Retry re-runs the panel's function (panels: View.reload; embedded views: the same tails again).
  const retry = () => (v.reload ? v.reload() : v.retail(v.ctx.tails ?? []));
  const transient = !(e instanceof ApiError) || e.kind !== "http" || e.status >= 500;
  v.body.replaceChildren(
    el("div", { class: "err", role: "alert" },
      el("strong", {}, src ? t(`Falha ao consultar ${src}`, `Request to ${src} failed`) : t("Erro", "Error")),
      el("div", {}, msg),
      el("div", { style: { marginTop: "8px" } },
        el("button", { type: "button", class: transient ? "btn sm primary" : "btn sm", onclick: retry }, t("Tentar de novo", "Retry")))),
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
          /** The row's security: the row gets data-sec (right-click for its functions, drag onto a panel; secactions.ts). */
          sec?: (r: T) => string | null | undefined;
          /** Fit the panel width: fixed layout, long text cut with "…" (full text in the cell tooltip). */ fit?: boolean;
          /** Summary rows under the data (median, mean…): same columns, never sorted; `cols` may re-format them. */
          footer?: { rows: T[]; cols?: Col<T>[]; rowClass?: (r: T) => string }[];
          /** Table kit (tablekit.ts): click-to-sort in 3 states, row filter, column chooser, frozen first column, CSV of what
           *  is on screen and saved views, behind one ⋮ button in the last header cell. On by default for grids of 5+ rows;
           *  `false` = the table has behaviour of its own (it also stops the kit from hiding or sorting anything). */
          kit?: false | KitOpts } = {},
): HTMLTableElement {
  // Column order: the user's saved arrangement for this table shape (drag a header to move a column).
  const origCols = cols;
  const osig = cols.map((c) => c.key).join("|");
  cols = ordered(cols, load<Record<string, string[]>>("pbb.colorder", {})[osig]);
  // Table kit: hidden columns, frozen first column, and the session's sort and filter for this table shape.
  const ks = kitEnabled(rows.length, opts.kit) ? kitStart(osig, origCols.map((c) => c.key)) : null;
  if (ks?.hidden.length) cols = cols.filter((c) => !ks.hidden.includes(c.key));
  // The kit sorts (3 states) unless the caller sorts itself (sortable) or forbids it (sortable: false), and never rows
  // that form a tree or statement (depth / section / total row classes): those keep their order.
  let kitSortOn = !!ks && opts.sortable === undefined && !(opts.rowClass && rows.some((r) => /\b(?:d[1-4]|det|sec|tot)\b/.test(opts.rowClass!(r) ?? "")));
  let kit: KitHandle | null = null;
  let shownN = rows.length;
  let trs: HTMLTableRowElement[] = [];
  const hay = new Map<T, string[]>();
  let data = rows.slice();
  let sortKey = "";
  let dir = 1;
  const tbl = el("table", { class: opts.fit ? "grid fit" : "grid", role: "grid" });
  if (opts.fit) {
    // Never squeeze the flexible (text) columns to nothing: below this width the panel scrolls sideways instead.
    const fixed = cols.reduce((s, c) => s + (c.width?.endsWith("px") ? parseFloat(c.width) : 0), 0);
    const flexible = cols.filter((c) => !c.width).length;
    tbl.style.minWidth = `${fixed + flexible * 160}px`;
  }
  const thead = el("thead");
  const tbody = el("tbody");
  const tfoot = el("tfoot");
  const head = el("tr", {}, opts.numbered ? el("th", { class: "rn", style: opts.fit ? { width: "44px" } : undefined }, "") : null, cols.map((c, ci) =>
    el("th", {
      style: opts.fit && c.width ? { width: c.width } : undefined,
      class: [c.num ? "n" : "", opts.sortable || kitSortOn ? "sortable" : "", ks && ci === 0 ? "tk-c0" : ""].join(" "),
      "aria-sort": "none",
      title: c.headTitle,
      onclick: opts.sortable || kitSortOn ? () => sortBy(c.key) : undefined,
    }, c.label)));
  thead.append(head);
  tbl.append(thead, tbody, tfoot);
  resizableColumns(tbl, head, [...(opts.numbered ? ["#"] : []), ...cols.map((c) => c.key)], `${opts.numbered ? "#|" : ""}${osig}`);
  const rebuild = (reopen = false) => {
    const fresh = table(rows, origCols, opts);
    if (sortKey) (fresh as any).resort(sortKey, dir);
    tbl.replaceWith(fresh);
    if (reopen) { closeKitPanel(); (fresh as any).tkOpen?.(); }
  };
  if (ks) {
    // the kit's button lives in the last visible header cell; the panel's column chooser / views / frozen column go through here
    tbl.classList.add("tk-on");
    tbl.classList.toggle("tk-freeze", ks.frozen);
    kit = attachKit({
      sig: osig, keys: origCols.map((c) => c.key), labels: Object.fromEntries(origCols.map((c) => [c.key, c.label])), tbl, th: head.lastElementChild as HTMLElement,
      session: ks.s, total: rows.length, shown: () => shownN, canSort: kitSortOn,
      setFilter: (q) => { ks.s.filter = q; ks.s.at = Date.now(); applyFilter(); },
      setSort: (s) => { ks.s.sort = s; ks.s.at = Date.now(); kitResort(); },
      setFrozen: (on) => { ks.frozen = on; writePrefs(kitStore, osig, { frozen: on }); tbl.classList.toggle("tk-freeze", on); kit?.update(); },
      relayout: () => rebuild(true),
      exportCsv: () => {
        const vis = data.filter((_, i) => !trs[i]?.hidden);
        downloadCsv(kitExport(kitTitle(tbl, opts.kit), cols, vis));
        toast(t(`${vis.length} linhas exportadas (CSV)`, `${vis.length} rows exported (CSV)`));
      },
    });
    (tbl as any).tkOpen = kit.open;
    // helpers that decorate the table after building it (group headers, expandable rows) take the kit away
    (tbl as any).kitOff = () => {
      kit?.destroy();
      kit = null;
      kitSortOn = false;
      tbl.classList.remove("tk-on", "tk-freeze");
      delete (tbl as any).tkOpen;
      if (!opts.sortable) head.querySelectorAll("th.sortable").forEach((th) => th.classList.remove("sortable"));
    };
  }
  if (cols.length > 1) {
    movableColumns(tbl, head, opts.numbered ? 1 : 0, (from, to) => {
      // the move is made among the visible columns and written back into the full order, so hidden columns keep their place
      const order = reorderFull(ordered(origCols, load<Record<string, string[]>>("pbb.colorder", {})[osig]).map((c) => c.key), cols.map((c) => c.key), from, to);
      const all = load<Record<string, string[]>>("pbb.colorder", {});
      all[osig] = order;
      save("pbb.colorder", all);
      rebuild();
    });
    head.addEventListener("contextmenu", (e) => {
      const all = load<Record<string, string[]>>("pbb.colorder", {});
      if (!all[osig]) return;
      e.preventDefault();
      delete all[osig];
      save("pbb.colorder", all);
      toast(t("Ordem original das colunas restaurada", "Original column order restored"));
      rebuild();
    });
  }
  (tbl as any).resort = (key: string, d: number) => { sortKey = key; dir = -d; sortBy(key); };

  /** aria-sort on the headers (the kit.css arrows follow it). */
  function markSort(key: string, d: "ascending" | "descending") {
    head.querySelectorAll("th").forEach((th, i) => {
      const c = cols[i - (opts.numbered ? 1 : 0)];
      if (c) th.setAttribute("aria-sort", c.key === key ? d : "none");
    });
  }
  /** The kit's sort: the session's state (off / first direction / other direction) applied to the rows as they came. */
  function kitResort() {
    const s = ks?.s.sort;
    const col = s ? cols.find((c) => c.key === s.key) : undefined;
    data = col && s ? sortRows(rows, (r) => (col.raw ? col.raw(r) : r[col.key]), s) : rows.slice();
    markSort(col && s ? s.key : "", s?.dir === "asc" ? "ascending" : "descending");
    paint();
  }

  function sortBy(key: string) {
    if (tbl.dataset.resizing) return; // the click that ends a column drag is not a sort
    if (!opts.sortable) {
      if (!kitSortOn || !ks) return;
      ks.s.sort = nextSort(ks.s.sort, key, !!cols.find((c) => c.key === key)?.num);
      ks.s.at = Date.now();
      kitResort();
      return;
    }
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
    markSort(key, dir > 0 ? "ascending" : "descending");
    paint();
  }

  const cell = (c: Col<T>, r: T, first = false) => {
    const v = r[c.key];
    const shown = c.fmt ? c.fmt(v, r) : v;
    const missing = shown === null || shown === undefined || shown === "" || shown === "—";
    const hv = c.heat ? (c.raw ? c.raw(r) : v) : null;
    const heat = typeof hv === "number" && hv !== 0 ? (hv > 0 ? "heat-up" : "heat-down") : "";
    return el("td", {
      class: [c.num ? "n" : "", missing ? "missing" : heat, c.cls?.(v, r) ?? "", first ? "tk-c0" : ""].join(" "),
      title: missing ? t("Não disponível na fonte", "Not available from the source") : c.title?.(r),
    }, missing ? "—" : shown);
  };
  function paint() {
    trs = data.map((r, idx) =>
      el("tr", { class: opts.rowClass?.(r) ?? "", onclick: opts.onRow ? (e: Event) => select(e.currentTarget as HTMLElement, r) : undefined,
                 style: opts.onRow ? { cursor: "pointer" } : undefined, "data-sec": opts.sec?.(r) || undefined },
        opts.numbered ? el("td", { class: "rn" }, `${idx + (opts.start ?? 1)})`) : null,
        cols.map((c, ci) => cell(c, r, !!ks && ci === 0))));
    tbody.replaceChildren(...trs);
    if (kit) applyFilter();
  }
  /** The kit's row filter: rows that don't match are hidden in place (marks other code put on a row survive), the
   *  row numbers of the rest are counted again. Summary rows (tfoot) are never filtered. */
  function applyFilter() {
    const q = ks?.s.filter.trim() ?? "";
    let n = 0;
    data.forEach((r, i) => {
      let ok = true;
      if (q) {
        let cells = hay.get(r);
        if (!cells) hay.set(r, (cells = cols.map((c) => cellText(c, r))));
        ok = matchesFilter(cells, q);
      }
      trs[i].hidden = !ok;
      if (ok && opts.numbered && trs[i].firstElementChild) trs[i].firstElementChild!.textContent = `${n + (opts.start ?? 1)})`;
      if (ok) n++;
    });
    shownN = n;
    tbody.querySelector(":scope > tr.tk-none")?.remove();
    if (q && !n) tbody.append(el("tr", { class: "tk-none" }, el("td", { colspan: String(cols.length + (opts.numbered ? 1 : 0)) }, t("Nenhuma linha corresponde ao filtro", "No row matches the filter"))));
    kit?.update();
  }
  tfoot.replaceChildren(...(opts.footer ?? []).flatMap((g) => g.rows.map((r) =>
    el("tr", { class: g.rowClass?.(r) ?? "" }, opts.numbered ? el("td", { class: "rn" }) : null,
      (g.cols ? cols.map((c) => g.cols!.find((x) => x.key === c.key) ?? c) : cols).map((c, ci) => cell(c, r, !!ks && ci === 0))))));
  function select(tr: HTMLElement, r: T) {
    tbody.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
    tr.classList.add("sel");
    opts.onRow?.(r);
  }
  if (kitSortOn && ks?.s.sort) kitResort();
  else paint();
  if (opts.numbered && opts.onRow) {
    // "<n> <GO>" in the command line picks row n (see PanelManager.run); the kit's filter hides rows, which are not counted.
    tbl.dataset.numbered = String(opts.start ?? 1);
    (tbl as any).pick = (n: number) => {
      const i = data.map((_, j) => j).filter((j) => !trs[j].hidden)[n - (opts.start ?? 1)];
      if (i === undefined) return false;
      select(trs[i], data[i]);
      return true;
    };
  }
  return tbl;
}

/** Columns in a saved order (keys); columns the saved order doesn't know keep their place at the end. */
function ordered<T>(cols: Col<T>[], order?: string[]): Col<T>[] {
  if (!order) return cols;
  const by = new Map(cols.map((c) => [c.key, c]));
  const out = order.map((k) => by.get(k)).filter((c): c is Col<T> => !!c);
  return out.length ? [...out, ...cols.filter((c) => !order.includes(c.key))] : cols;
}

/** Drag a header sideways to move its column; a blue line marks where it will land. A press without movement
 *  stays a click (sort), and the edge grip keeps resizing. */
export function movableColumns(tbl: HTMLTableElement, head: HTMLElement, offset: number, drop: (from: number, to: number) => void, end?: number) {
  const ths = ([...head.children] as HTMLElement[]).slice(offset, end);
  ths.forEach((th, i) => {
    th.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || (e.target as HTMLElement).closest(".col-grip")) return;
      const x0 = e.clientX;
      let dragging = false, target = i;
      let rects: DOMRect[] = [];
      const mark = el("div", { class: "col-drop" });
      const move = (ev: PointerEvent) => {
        if (!dragging && Math.abs(ev.clientX - x0) < 6) return;
        if (!dragging) {
          dragging = true;
          tbl.dataset.resizing = "1"; // the click that ends the drag is not a sort
          th.classList.add("col-moving");
          document.body.classList.add("moving-col");
          document.body.append(mark);
          // Measured once: a monitor refresh may replace the table while the header is being dragged.
          rects = ths.map((h) => h.getBoundingClientRect());
        }
        target = rects.findIndex((r) => ev.clientX < r.left + r.width / 2);
        if (target < 0) target = ths.length;
        const x = target < ths.length ? rects[target].left : rects[rects.length - 1].right;
        const box = tbl.isConnected ? tbl.getBoundingClientRect() : null;
        const view = tbl.closest(".pbody")?.getBoundingClientRect();
        const bottom = Math.min(box?.bottom ?? rects[0].bottom + 200, view?.bottom ?? Infinity);
        Object.assign(mark.style, { left: `${x - 1}px`, top: `${rects[0].top}px`, height: `${Math.max(20, bottom - rects[0].top)}px` });
      };
      const up = () => {
        document.removeEventListener("pointermove", move);
        mark.remove();
        th.classList.remove("col-moving");
        document.body.classList.remove("moving-col");
        if (!dragging) return;
        setTimeout(() => delete tbl.dataset.resizing, 0);
        const to = target > i ? target - 1 : target;
        if (to !== i) drop(i, to);
      };
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up, { once: true });
    });
  });
}

/** Per table shape, one shared <style> with the "cut" rule for the columns sized below their content (a W list
 *  re-renders every few seconds: a rule per render would pile up). */
function clipRule(sig: string, cut: [number, number][]): string {
  let h = 0;
  for (const ch of sig) h = (Math.imul(h, 31) + ch.charCodeAt(0)) | 0;
  const id = `c${(h >>> 0).toString(36)}`;
  let st = document.getElementById(`pbb-colclip-${id}`);
  if (!st) {
    st = el("style", { id: `pbb-colclip-${id}` });
    document.head.append(st);
  }
  // max-width: 0 lets an automatic-layout cell go below its content; min-width holds it at the chosen width.
  st.textContent = cut.map(([i, w]) => ["thead > tr > th", "tbody > tr > td", "tfoot > tr > td"]
    .map((c) => `table[data-colsig="${id}"] > ${c}:nth-child(${i + 1})`).join(", ")
    + ` { max-width: 0; min-width: ${w}px; box-sizing: border-box; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }`).join("\n");
  return id;
}

/** Drag the right edge of any column header to resize it; widths are remembered per table shape
 *  (its column keys), and double-clicking an edge goes back to automatic widths.
 *  Saved widths are preferences, not fixed sizes: the table keeps the panel's width (automatic layout), so in a wide
 *  panel the columns take those widths and in a narrower one they shrink in proportion, never below their content
 *  (numbers are not cut); only below that the panel scrolls sideways.
 *  Space left over in a wide panel never piles onto one short column such as a time or a number: in fit tables it
 *  goes to the columns that are flexible by design (no width of their own, e.g. a headline); in other sized tables
 *  every column has its width, so the browser spreads any extra in proportion (or the table ends at its columns).
 *  Dragging a column narrower than its content cuts it on purpose: it keeps that width and shows "…" (full value on
 *  hover); such widths are saved as negative numbers. Fit tables (opts.fit, fixed layout with "…" cuts by design)
 *  keep the exact widths. */
function resizableColumns(tbl: HTMLTableElement, head: HTMLElement, keys: string[], sig: string) {
  const ths = [...head.children] as HTMLElement[];
  const original = ths.map((th) => th.style.width);
  const originalMin = tbl.style.minWidth; // fit tables keep text columns from collapsing; restored on reset
  const fit = tbl.classList.contains("fit");
  const absorb = new Set<number>(fit ? ths.flatMap((_, i) => (keys[i] !== "#" && !original[i] ? [i] : [])) : []);
  if (fit && !absorb.size) absorb.add(ths.length - 1);
  // A fit table's short columns (a time, a source…) have a width of their own by design. A saved width more than 3×
  // that is a leftover of the bug where the last column took the panel's spare width (frozen into the saved widths
  // by any later drag): it is ignored and the column goes back to its own width, so the headline gets the space.
  const own = (i: number) => (fit && original[i].endsWith("px") ? parseFloat(original[i]) : 0);
  const apply = (w: Record<string, number>) => {
    const px = (i: number) => {
      const saved = Math.abs(w[keys[i]] ?? (ths[i].offsetWidth || 100));
      return own(i) && saved > 3 * own(i) ? own(i) : saved;
    };
    ths.forEach((th, i) => { th.style.width = absorb.has(i) ? "" : `${px(i)}px`; });
    if (fit) {
      tbl.classList.add("sized");
      tbl.style.minWidth = "";
      // the flexible columns keep at least 160 px each (as table() does), the panel scrolls sideways below that
      tbl.style.width = `max(100%, ${keys.reduce((s, _, i) => s + (absorb.has(i) ? 160 : px(i)), 0)}px)`;
    } else {
      // The table ends at its columns (no stretched column) and still shrinks with a narrower panel.
      tbl.style.width = "auto";
      tbl.style.maxWidth = "100%";
      tbl.dataset.colsig = clipRule(sig, keys.flatMap((k, i): [number, number][] =>
        ((w[k] ?? 0) < 0 && !absorb.has(i) ? [[i, -w[k]]] : [])));
    }
  };
  // Cut cells show their full value on hover.
  if (!fit) tbl.addEventListener("mouseover", (e) => {
    const td = (e.target as HTMLElement).closest("td");
    if (td && !td.title && td.scrollWidth > td.clientWidth + 1) td.title = td.textContent ?? "";
  });
  const saved = load<Record<string, Record<string, number>>>("pbb.colw", {})[sig];
  if (saved) apply(saved);
  ths.forEach((th, i) => {
    const grip = el("span", { class: "col-grip", title: t("Arraste para redimensionar · duplo clique: automático", "Drag to resize · double-click: automatic") });
    grip.addEventListener("dblclick", (e) => {
      e.stopPropagation();
      const all = load<Record<string, Record<string, number>>>("pbb.colw", {});
      delete all[sig];
      save("pbb.colw", all);
      tbl.classList.remove("sized");
      tbl.style.width = "";
      tbl.style.maxWidth = "";
      tbl.style.minWidth = originalMin;
      if (tbl.dataset.colsig) clipRule(sig, []);
      ths.forEach((h, j) => { h.style.width = original[j]; });
    });
    grip.addEventListener("click", (e) => e.stopPropagation());
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      grip.setPointerCapture(e.pointerId);
      // Freeze every column at its current width first, so only the dragged one changes (cut columns stay cut).
      const prev = load<Record<string, Record<string, number>>>("pbb.colw", {})[sig] ?? {};
      const widths: Record<string, number> = Object.fromEntries(keys.map((k, j) =>
        [k, (prev[k] ?? 0) < 0 ? prev[k] : ths[j].getBoundingClientRect().width]));
      apply(widths);
      tbl.dataset.resizing = "1";
      document.body.classList.add("resizing-col");
      const x0 = e.clientX, w0 = Math.abs(widths[keys[i]]);
      const move = (ev: PointerEvent) => {
        const want = Math.max(28, Math.round(w0 + ev.clientX - x0));
        // Try the width as a preference first; if the content keeps the column wider, cut it on purpose.
        widths[keys[i]] = want;
        apply(widths);
        if (fit || absorb.has(i)) return;
        if (ths[i].getBoundingClientRect().width > want + 1) {
          widths[keys[i]] = -want;
          apply(widths);
        }
      };
      const up = () => {
        grip.removeEventListener("pointermove", move);
        document.body.classList.remove("resizing-col");
        const all = load<Record<string, Record<string, number>>>("pbb.colw", {});
        all[sig] = widths;
        save("pbb.colw", all);
        setTimeout(() => delete tbl.dataset.resizing, 0);
      };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up, { once: true });
      grip.addEventListener("lostpointercapture", up, { once: true });
    });
    th.append(grip);
  });
}

export function tableExport<T extends Record<string, any>>(name: string, rows: T[], cols: Col<T>[]): ExportData {
  return {
    name,
    header: cols.map((c) => c.label),
    rows: rows.map((r) => cols.map((c) => (c.raw ? c.raw(r) : r[c.key]))),
  };
}

/** Whether a price tick flashes: the Appearance switch (settings.tickFlash, default on) and the system's reduced-motion
 *  preference. appearance.css gates the kit's td.flash-up / td.flash-down the same way. */
export function tickFlashOn(): boolean {
  if (settings.tickFlash === false) return false;
  try { return !window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch { return true; }
}

const tickTimers = new WeakMap<Element, number>();
/** Brief green/red background flash on an element whose figure just ticked (appearance.css .tick-up / .tick-down, the
 *  up / down tokens, so the colour-blind palette applies). `dir` is "up" / "down" or a signed change (new - old);
 *  "flat", 0, NaN and null do nothing. Safe to call on every update: a running flash restarts. For cells that are
 *  repainted in place; re-rendered tables just give the cell the kit's flash-up / flash-down class. */
export function flashTick(target: Element, dir: "up" | "down" | "flat" | number | null | undefined): void {
  const d = typeof dir === "number" ? (dir > 0 ? "up" : dir < 0 ? "down" : "flat") : dir;
  if ((d !== "up" && d !== "down") || !tickFlashOn()) return;
  const old = tickTimers.get(target);
  if (old != null) clearTimeout(old);
  target.classList.remove("tick-up", "tick-down");
  void (target as HTMLElement).offsetWidth; // restart the animation when it is already running
  target.classList.add(d === "up" ? "tick-up" : "tick-down");
  tickTimers.set(target, window.setTimeout(() => { target.classList.remove("tick-up", "tick-down"); tickTimers.delete(target); }, 1200));
}

/** Direction of a sparkline's own move: last point vs first ("flat" when equal or too short). Every sparkline in the
 *  app colours its tail with it (user request 2026-11-16: neutral line, red/green end). */
export function sparkDir(values: (number | null)[]): "up" | "down" | "flat" {
  const vs = values.filter((x): x is number => x != null && !Number.isNaN(x));
  if (vs.length < 2 || vs[vs.length - 1] === vs[0]) return "flat";
  return vs[vs.length - 1] > vs[0] ? "up" : "down";
}

/** Append the app's sparkline marks to `svg`: the path in the neutral chart-line colour, then its last stretch and
 *  a dot in --up / --down by the line's own move. `pts` are already in the svg's coordinates. */
export function sparkMarks(svg: SVGSVGElement, pts: [number, number][], dir: "up" | "down" | "flat", stretch = false): void {
  const ns = "http://www.w3.org/2000/svg";
  const fmt = (ps: [number, number][]) => ps.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  const tail = Math.max(1, Math.round((pts.length - 1) * 0.06));
  const cut = Math.max(0, pts.length - 1 - tail);
  const mk = (cls: string, ps: [number, number][]) => {
    const pl = document.createElementNS(ns, "polyline");
    pl.setAttribute("points", fmt(ps));
    pl.setAttribute("class", cls);
    if (stretch) pl.setAttribute("vector-effect", "non-scaling-stroke");
    svg.append(pl);
  };
  mk("spark-line", pts.slice(0, cut + 1));
  mk(`spark-end ${dir}`, pts.slice(cut));
  if (!stretch) {  // a circle would turn into an ellipse in a stretched (preserveAspectRatio=none) svg
    const [x, y] = pts[pts.length - 1];
    const c = document.createElementNS(ns, "circle");
    c.setAttribute("cx", x.toFixed(2));
    c.setAttribute("cy", y.toFixed(2));
    c.setAttribute("r", "1.3");
    c.setAttribute("class", `spark-dot ${dir}`);
    svg.append(c);
  }
}

/** Sparkline: neutral line with a red/green tail by its own move (last vs first). Gaps (null) are skipped. The old
 *  fourth argument (a colour) is accepted and ignored so every sparkline in the app looks the same. */
export function sparkline(values: (number | null)[], w = 60, h = 16, _color?: string): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "spark");
  const vs = values.filter((x): x is number => x !== null && !Number.isNaN(x));
  if (vs.length < 2) return svg;
  const min = Math.min(...vs), max = Math.max(...vs);
  const span = max - min || 1;
  // 2 px right margin for the end dot
  const pts = vs.map((v, i) => [(i / (vs.length - 1)) * (w - 4) + 1, h - 2 - ((v - min) / span) * (h - 4)] as [number, number]);
  sparkMarks(svg, pts, sparkDir(vs));
  return svg;
}

export function toast(text: string, ms = 3500) {
  const n = el("div", { class: "toast", role: "status" }, text);
  document.body.append(n);
  setTimeout(() => n.remove(), ms);
}

export function downloadCsv(data: ExportData, meta: string[] = []) {
  const esc = csvCell; // quoting rules live in tablekit-core.ts (unit-tested); CR is quoted too
  // control characters and line/paragraph separators in a meta line would end the '# ' comment and start CSV rows
  const lines = [...meta.map((m) => `# ${String(m).replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, " ")}`), data.header.map(esc).join(","), ...data.rows.map((r) => r.map(esc).join(","))];
  const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const a = el("a", { href: URL.createObjectURL(blob), download: `${data.name}.csv` });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

export function toTsv(data: ExportData): string {
  return [data.header, ...data.rows].map((r) => r.map((v) => (v === null || v === undefined ? "" : String(v))).join("\t")).join("\n");
}
