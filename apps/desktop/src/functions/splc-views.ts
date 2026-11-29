// SPLC views drawn in SVG / HTML (helper of splc.ts, registers nothing): Sankey, chord, tree, world map and table, plus
// the pieces they share — role colours from the design tokens, zoom / pan on a viewBox, the hover tip and the
// counterparty card. The 3D views live in splc-3d.ts (three.js, loaded on demand).
import { t } from "../format";
import { cssVar, withAlpha } from "../design/theme";
import type { View } from "../types";
import { el, table, type Col } from "../ui";
import * as C from "./splc-core";
import worldUrl from "./splc-world.json?url";

const NS = "http://www.w3.org/2000/svg";

export interface Host {
  v: View;
  p: C.Payload;
  target: C.Target;
  /** Every link (unfiltered) and the links the filter lets through. */
  all: C.Row[];
  rows: C.Row[];
  f: C.Filter;
  stage: HTMLElement;
  /** Hover tip and click card (absolute inside the stage). */
  tip: (e: MouseEvent | null, rows?: C.Row[] | null, title?: string) => void;
  card: (rows: C.Row[], at?: { x: number; y: number }) => void;
  /** Open the counterparty's own chain (listed companies), switch to the table filtered on a role. */
  open: (r: C.Row) => void;
  openTable: (role?: C.Role | null, q?: string) => void;
  /** Hint line under the view. */
  hint: (s: string) => void;
}

export const roleName = (r: C.Role, many = false) => { const x = C.ROLE_LABEL[r]; return t(many ? x[1] : x[0], many ? x[3] : x[2]); };
export const roleColor = (r: C.Role) => cssVar(`--${C.ROLE_TOKEN[r]}`, "#888888");
export const roleVar = (r: C.Role) => `var(--${C.ROLE_TOKEN[r]})`;
export const basisName = (b: string) => { const x = C.BASIS_LABEL[b]; return x ? t(x[0], x[1]) : b; };

export function svgEl<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number | null | undefined> = {}, ...kids: (SVGElement | string | null)[]): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) e.setAttribute(k, String(v));
  for (const k of kids) if (k !== null) e.append(k);
  return e;
}

/** Cut a label to `n` characters with an ellipsis. */
export const cut = (s: string | null | undefined, n: number) => { const x = (s ?? "").trim(); return x.length > n ? x.slice(0, Math.max(1, n - 1)) + "…" : x; };

/** What a link's % means, in words. */
export function pctOf(r: C.Row): string {
  if (r.pct == null) return "";
  const p = `${(r.pct * 100).toFixed(r.pct < 0.1 ? 1 : 0)}%`;
  const of: Record<string, [string, string]> = {
    target_revenue: ["da receita da empresa", "of the company's revenue"], target_segment: [`da receita de ${r.scope ?? "um segmento"}`, `of ${r.scope ?? "a segment"}'s revenue`],
    target_receivables: ["das contas a receber", "of receivables"], target_purchases: ["das compras", "of purchases"],
    counterparty_revenue: ["da receita da contraparte", "of the counterparty's revenue"], counterparty_receivables: ["das contas a receber da contraparte", "of the counterparty's receivables"],
    counterparty_purchases: ["das compras da contraparte", "of the counterparty's purchases"], target_portfolio: ["da carteira 13F", "of the 13F portfolio"],
    reported_13f_holdings: ["das ações em 13F", "of 13F-reported shares"], shares: ["das ações", "of the shares"], investee_capital: ["do capital da investida", "of the investee's capital"],
  };
  const w = r.pct_of ? of[r.pct_of] : null;
  return w ? `${p} ${t(w[0], w[1])}` : p;
}

/** Zoom (wheel, around the pointer), pan (drag) and reset (double-click on the background) on an SVG's viewBox. */
export function zoomPan(svg: SVGSVGElement, w: number, h: number, onChange?: (k: number) => void, x0 = 0, y0 = 0) {
  const home = () => ({ x: x0, y: y0, w, h });
  let vb = home();
  const set = () => { svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`); onChange?.(w / vb.w); };
  set();
  const pt = (e: { clientX: number; clientY: number }) => {
    const r = svg.getBoundingClientRect();
    const s = Math.min(r.width / vb.w, r.height / vb.h) || 1;
    const ox = (r.width - vb.w * s) / 2, oy = (r.height - vb.h * s) / 2;
    return { x: vb.x + (e.clientX - r.left - ox) / s, y: vb.y + (e.clientY - r.top - oy) / s, s };
  };
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = pt(e);
    const k = Math.exp(Math.sign(e.deltaY) * 0.15);
    const nw = Math.min(w * 1.5, Math.max(w / 12, vb.w * k));
    const f = nw / vb.w;
    vb = { x: p.x - (p.x - vb.x) * f, y: p.y - (p.y - vb.y) * f, w: nw, h: vb.h * f };
    set();
  }, { passive: false });
  let drag: { x: number; y: number; vx: number; vy: number; s: number; moved: boolean } | null = null;
  svg.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const p = pt(e);
    drag = { x: e.clientX, y: e.clientY, vx: vb.x, vy: vb.y, s: p.s, moved: false };
  });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) svg.setPointerCapture(e.pointerId);
    drag.moved = true;
    svg.classList.add("panning");
    vb.x = drag.vx - dx / drag.s;
    vb.y = drag.vy - dy / drag.s;
    set();
  });
  const end = () => {
    if (drag?.moved) svg.addEventListener("click", (e) => e.stopPropagation(), { capture: true, once: true });
    drag = null;
    svg.classList.remove("panning");
  };
  svg.addEventListener("pointerup", end);
  svg.addEventListener("pointercancel", end);
  svg.addEventListener("dblclick", (e) => {
    if ((e.target as Element).closest("[data-key]")) return;
    vb = home();
    set();
  });
  return { reset: () => { vb = home(); set(); } };
}

/** Size of the stage in CSS pixels (a floor, so a hidden panel still lays out). */
function box(h: Host): { w: number; h: number } {
  const r = h.stage.getBoundingClientRect();
  return { w: Math.max(480, Math.round(r.width)), h: Math.max(320, Math.round(r.height)) };
}

/** Pointer behaviour of a drawn counterparty: tip on hover, card on click, its chain on double-click, its security's
 *  menu on right-click (data-sec). */
function bindNode(h: Host, g: SVGElement, rows: C.Row[] | null, onRest?: () => void) {
  const first = rows?.[0];
  const sec = first ? C.uiSec(first.n.ticker) : null;
  if (sec) g.setAttribute("data-sec", sec);
  g.addEventListener("mouseenter", (e) => { g.classList.add("hot"); h.tip(e as MouseEvent, rows); });
  g.addEventListener("mousemove", (e) => h.tip(e as MouseEvent, rows));
  g.addEventListener("mouseleave", () => { g.classList.remove("hot"); h.tip(null); });
  g.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!rows) { onRest?.(); return; }
    const r = h.stage.getBoundingClientRect();
    h.card(rows, { x: (e as MouseEvent).clientX - r.left, y: (e as MouseEvent).clientY - r.top });
  });
  if (first) g.addEventListener("dblclick", (e) => { e.stopPropagation(); h.open(first); });
}

const rowsOfNode = (h: Host, id: string) => h.all.filter((r) => r.node === id);

// ------------------------------------------------------------------ Sankey

export function sankey(h: Host): () => void {
  const { w, h: H } = box(h);
  const groups = C.groupsOf(h.rows, h.f.perRole, [...C.LEFT, ...C.RIGHT]);
  const svg = svgEl("svg", { class: "splc-svg", preserveAspectRatio: "xMidYMid meet" }) as SVGSVGElement;
  if (!groups.length) return empty(h);
  const L = C.sankeyLayout(groups, w, H, { pad: 22 });
  const labelW = Math.max(12, Math.floor((w * 0.25 - 30) / 7));
  const bands = svgEl("g", { class: "splc-bands" });
  const nodes = svgEl("g", { class: "splc-nodes" });
  for (const b of L.bands) {
    const color = b.node.rest ? cssVar("--text-faint", "#555") : roleColor(b.node.group.role);
    const x1 = b.node.side === "L" ? b.x1 + 5 : b.x1 - 5;
    const d = b.node.side === "L" ? C.ribbon(x1, b.y1, b.x2, b.y2, b.w) : C.ribbon(b.x2, b.y2, x1, b.y1, b.w);
    const path = svgEl("path", { d, fill: withAlpha(color, b.node.row?.anonymous ? 0.28 : 0.55), class: "splc-band", "data-key": b.node.key });
    bands.append(path);
  }
  for (const n of L.nodes) {
    const color = n.rest ? cssVar("--text-faint", "#555") : roleColor(n.group.role);
    const g = svgEl("g", { class: `splc-node${n.rest ? " rest" : ""}${n.row?.anonymous ? " anon" : ""}`, "data-key": n.key, tabindex: 0 });
    const mark = svgEl("rect", { x: n.side === "L" ? n.x - 5 : n.x - 5, y: n.y - Math.max(3, n.h / 2), width: 10, height: Math.max(6, n.h), fill: color, rx: 1 });
    const lx = n.side === "L" ? n.x - 10 : n.x + 10;
    const text = n.rest ? `+${n.group.rest.length} ${t("mais · ver TABELA", "more · see TABLE")}` : cut(n.label, labelW);
    const label = svgEl("text", { x: lx, y: n.y + 4, "text-anchor": n.side === "L" ? "end" : "start", class: "splc-lbl" }, text);
    g.append(mark, label);
    if (n.row?.value_usd) g.append(svgEl("text", { x: lx, y: n.y + 15, "text-anchor": n.side === "L" ? "end" : "start", class: "splc-sub" }, C.usd(n.row.value_usd)));
    bindNode(h, g, n.row ? rowsOfNode(h, n.row.node) : null, () => h.openTable(n.group.role));
    nodes.append(g);
  }
  const c = L.center;
  const center = svgEl("g", { class: "splc-center" },
    svgEl("rect", { x: c.x, y: c.y, width: c.w, height: c.h, fill: cssVar("--bb-amber", "#f29100") }),
    svgEl("text", { x: c.x + c.w / 2, y: c.y - 8, "text-anchor": "middle", class: "splc-ctr" }, cut(h.target.display ?? h.target.name, 40)));
  // role headers over each column
  const heads = svgEl("g", { class: "splc-heads" });
  for (const side of ["L", "R"] as const) {
    const ns = L.nodes.filter((n) => n.side === side);
    if (!ns.length) continue;
    const roles = [...new Set(ns.map((n) => n.group.role))];
    heads.append(svgEl("text", { x: side === "L" ? ns[0].x - 10 : ns[0].x + 10, y: 10, "text-anchor": side === "L" ? "end" : "start", class: "splc-head" },
      roles.map((r) => `${roleName(r, true)} ${groups.find((g) => g.role === r)?.total ?? 0}`).join(" · ")));
  }
  svg.append(bands, center, nodes, heads);
  // hovering a node lights its band
  nodes.addEventListener("mouseover", (e) => {
    const k = (e.target as Element).closest("[data-key]")?.getAttribute("data-key");
    bands.querySelectorAll(".splc-band").forEach((b) => b.classList.toggle("dim", !!k && b.getAttribute("data-key") !== k));
  });
  nodes.addEventListener("mouseout", () => bands.querySelectorAll(".splc-band").forEach((b) => b.classList.remove("dim")));
  h.stage.append(svg);
  zoomPan(svg, w, H);
  const left = h.rows.filter((r) => C.LEFT.includes(r.role)).length, right = h.rows.length - left;
  h.hint(t(`Esquerda: ${left} fornecedores / investidores · Direita: ${right} clientes, parceiros, concorrentes e investidas · largura = valor (participações em escala própria) · roda para zoom, arraste para mover, duplo clique para voltar`,
           `Left: ${left} suppliers / investors · Right: ${right} customers, partners, competitors & investees · width = value (stakes on their own scale) · scroll to zoom, drag to pan, double-click to reset`));
  return () => svg.remove();
}

function empty(h: Host): () => void {
  const e = el("div", { class: "empty" }, t("Nenhuma relação passa pelos filtros.", "No relationship passes the filters."));
  h.stage.append(e);
  h.hint("");
  return () => e.remove();
}

// ------------------------------------------------------------------ chord

export function chord(h: Host): () => void {
  const { w, h: H } = box(h);
  const groups = C.groupsOf(h.rows, h.f.perRole);
  if (!groups.length) return empty(h);
  const L = C.chordLayout(groups);
  const cx = w / 2, cy = H / 2, R = Math.max(80, Math.min(w, H) / 2 - 120);
  const svg = svgEl("svg", { class: "splc-svg", preserveAspectRatio: "xMidYMid meet" }) as SVGSVGElement;
  const amber = cssVar("--bb-amber", "#f29100");
  const ribbons = svgEl("g", { class: "splc-bands" });
  for (const rb of L.ribbons) {
    const color = rb.arc.rest ? cssVar("--text-faint", "#555") : roleColor(rb.arc.group.role);
    ribbons.append(svgEl("path", { d: C.chordPath(cx, cy, R - 2, rb.t0, rb.t1, rb.arc.a0, rb.arc.a1), fill: withAlpha(color, 0.5), class: "splc-band", "data-key": rb.arc.key }));
  }
  const arcs = svgEl("g", { class: "splc-nodes" });
  arcs.append(svgEl("path", { d: C.arcPath(cx, cy, R, R + 12, L.target.a0, L.target.a1), fill: amber, class: "splc-tarc" }));
  const [tx, ty] = C.polar(cx, cy, R + 22, (L.target.a0 + L.target.a1) / 2);
  arcs.append(svgEl("text", { x: tx, y: ty + 4, class: "splc-ctr", "text-anchor": "start" }, cut(h.target.display ?? h.target.name, 28)));
  for (const a of L.arcs) {
    const color = a.rest ? cssVar("--text-faint", "#555") : roleColor(a.group.role);
    const g = svgEl("g", { class: `splc-node${a.rest ? " rest" : ""}`, "data-key": a.key });
    g.append(svgEl("path", { d: C.arcPath(cx, cy, R, R + 12, a.a0, a.a1), fill: color }));
    const mid = (a.a0 + a.a1) / 2;
    const [lx, ly] = C.polar(cx, cy, R + 18, mid);
    let deg = (mid * 180) / Math.PI - 90;
    const flip = mid > Math.PI;
    if (flip) deg += 180;
    const text = a.rest ? `+${a.group.rest.length} ${t("mais", "more")}` : cut(a.label, 22);
    g.append(svgEl("text", { x: lx, y: ly, transform: `rotate(${deg.toFixed(1)} ${lx.toFixed(1)} ${ly.toFixed(1)})`, "text-anchor": flip ? "end" : "start",
                             "dominant-baseline": "middle", class: "splc-lbl" }, text));
    bindNode(h, g, a.row ? rowsOfNode(h, a.row.node) : null, () => h.openTable(a.group.role));
    arcs.append(g);
  }
  arcs.addEventListener("mouseover", (e) => {
    const k = (e.target as Element).closest("[data-key]")?.getAttribute("data-key");
    ribbons.querySelectorAll(".splc-band").forEach((b) => b.classList.toggle("dim", !!k && b.getAttribute("data-key") !== k));
  });
  arcs.addEventListener("mouseout", () => ribbons.querySelectorAll(".splc-band").forEach((b) => b.classList.remove("dim")));
  svg.append(ribbons, arcs);
  h.stage.append(svg);
  zoomPan(svg, w, H);
  h.hint(t(`${h.rows.length} relações · ${h.f.perRole || t("todas", "all")} por categoria · roda para zoom, arraste para mover, duplo clique para voltar`,
           `${h.rows.length} relationships · ${h.f.perRole || "all"} per category · scroll to zoom, drag to pan, double-click to reset`));
  return () => svg.remove();
}

// ------------------------------------------------------------------ tree ("legacy" layout: four branches)

export function tree(h: Host): () => void {
  const { w, h: H } = box(h);
  const groups = C.groupsOf(h.rows, h.f.perRole);
  const by = new Map(groups.map((g) => [g.role, g]));
  const svg = svgEl("svg", { class: "splc-svg splc-tree", preserveAspectRatio: "xMidYMid meet" }) as SVGSVGElement;
  const BW = 190, BH = 36, GAP = 6;
  const cx = w / 2, cy = H / 2;
  const links = svgEl("g", { class: "splc-tlinks" });
  const boxes = svgEl("g", { class: "splc-nodes" });
  const all = h.rows;
  // centre box
  const counts = (r: C.Role) => all.filter((x) => x.role === r).length;
  const ctr = svgEl("g", { class: "splc-tcenter" },
    svgEl("rect", { x: cx - 120, y: cy - 34, width: 240, height: 68 }),
    svgEl("text", { x: cx - 108, y: cy - 12, class: "splc-tname" }, cut(h.target.display ?? h.target.name, 28)),
    svgEl("text", { x: cx - 108, y: cy + 4, class: "splc-sub" }, cut(h.target.sector ?? "", 34)),
    svgEl("text", { x: cx - 108, y: cy + 20, class: "splc-sub" }, `${counts("supplier")} ${roleName("supplier", true).toLowerCase()} · ${counts("customer")} ${roleName("customer", true).toLowerCase()}`));
  // Branches: suppliers then investors stacked in the left column, customers then investees in the right one,
  // competitors in rows above everything, partners in rows below.
  type Item = { row: C.Row | null; label: string; sub: string };
  const itemsOf = (g: C.Group): Item[] => {
    const xs: Item[] = g.shown.map((r) => ({ row: r, label: r.n.name ?? r.node, sub: [r.n.sector, r.n.country].filter(Boolean).join(" · ") || basisName(r.basis) }));
    if (g.rest.length) xs.push({ row: null, label: `+${g.rest.length} ${t("mais", "more")}`, sub: t("ver TABELA", "see TABLE") });
    return xs;
  };
  const SIDE_X = 260, BLOCK_GAP = 34;
  const plan: { role: C.Role; dir: "up" | "down" | "left" | "right"; hub: [number, number]; pos: [number, number][]; items: Item[] }[] = [];
  let sideTop = cy - 50, sideBottom = cy + 50;
  for (const [dir, roles] of [["left", ["supplier", "investor"]], ["right", ["customer", "investee"]]] as const) {
    const gs = roles.map((r) => by.get(r)).filter((g): g is C.Group => !!g);
    const hts = gs.map((g) => itemsOf(g).length * (BH + GAP) - GAP);
    const total = hts.reduce((a, b) => a + b, 0) + BLOCK_GAP * Math.max(0, gs.length - 1);
    let y = cy - total / 2;
    sideTop = Math.min(sideTop, y);
    sideBottom = Math.max(sideBottom, y + total);
    const colX = dir === "left" ? cx - SIDE_X - BW : cx + SIDE_X;
    gs.forEach((g, i) => {
      const items = itemsOf(g);
      plan.push({ role: g.role, dir, items, hub: [cx + (dir === "left" ? -170 : 170), y + hts[i] / 2], pos: items.map((_, k) => [colX, y + k * (BH + GAP)]) });
      y += hts[i] + BLOCK_GAP;
    });
  }
  const per = Math.max(2, Math.floor((Math.max(w, 2 * (SIDE_X + BW)) - 40) / (BW + GAP)));
  for (const [role, dir] of [["competitor", "up"], ["partner", "down"]] as const) {
    const g = by.get(role);
    if (!g) continue;
    const items = itemsOf(g);
    const rowsN = Math.ceil(items.length / per);
    const hub: [number, number] = dir === "up" ? [cx, Math.min(cy - 62, sideTop - 24)] : [cx, Math.max(cy + 62, sideBottom + 24)];
    const pos: [number, number][] = items.map((_, i) => {
      const row = Math.floor(i / per), col = i % per;
      const inRow = Math.min(per, items.length - row * per);
      const x0 = cx - (inRow * (BW + GAP) - GAP) / 2;
      const y = dir === "up" ? hub[1] - 40 - (rowsN - row) * (BH + GAP) : hub[1] + 34 + row * (BH + GAP);
      return [x0 + col * (BW + GAP), y];
    });
    plan.push({ role, dir, items, hub, pos });
  }
  for (const { role, dir, hub, pos, items } of plan) {
    const g = by.get(role)!;
    const color = roleColor(role);
    links.append(svgEl("path", { d: `M${cx},${cy} L${hub[0]},${hub[1]}`, stroke: cssVar("--border-strong", "#555"), "stroke-width": 1, fill: "none" }));
    links.append(svgEl("rect", { x: hub[0] - 4, y: hub[1] - 4, width: 8, height: 8, fill: cssVar("--text-muted", "#888") }));
    links.append(svgEl("text", { x: hub[0] + (dir === "left" ? -8 : 8), y: hub[1] - 8, "text-anchor": dir === "left" ? "end" : "start", class: "splc-sub" },
      `${g.total} ${roleName(role, true)}`));
    items.forEach((it, i) => {
      const [x, y] = pos[i];
      const ex = dir === "left" ? x + BW : dir === "right" ? x : x + BW / 2;
      const ey = dir === "up" ? y + BH : dir === "down" ? y : y + BH / 2;
      const mx = (hub[0] + ex) / 2;
      const d = dir === "up" || dir === "down" ? `M${hub[0]},${hub[1]} C${hub[0]},${(hub[1] + ey) / 2} ${ex},${(hub[1] + ey) / 2} ${ex},${ey}`
        : `M${hub[0]},${hub[1]} C${mx},${hub[1]} ${mx},${ey} ${ex},${ey}`;
      links.append(svgEl("path", { d, stroke: withAlpha(color, 0.55), "stroke-width": 1, fill: "none" }));
      const gEl = svgEl("g", { class: `splc-node splc-tbox${it.row ? "" : " rest"}${it.row?.anonymous ? " anon" : ""}`, "data-key": `${role}|${i}` });
      gEl.append(svgEl("rect", { x, y, width: BW, height: BH, class: "bx", stroke: it.row ? color : cssVar("--border-strong", "#555") }),
        svgEl("rect", { x, y, width: 3, height: BH, fill: it.row ? color : "transparent" }),
        svgEl("text", { x: x + 9, y: y + 15, class: "splc-lbl" }, cut(it.label, 26)),
        svgEl("text", { x: x + 9, y: y + 29, class: "splc-sub" }, cut(it.row?.value_usd ? `${C.usd(it.row.value_usd)} · ${it.sub}` : it.sub, 32)));
      bindNode(h, gEl, it.row ? rowsOfNode(h, it.row.node) : null, () => h.openTable(role));
      boxes.append(gEl);
    });
  }
  svg.append(links, ctr, boxes);
  h.stage.append(svg);
  // the boxes may reach past the stage: the home view fits everything drawn
  const bb = (svg as SVGGraphicsElement).getBBox?.();
  if (bb && bb.width) {
    const x0 = Math.min(0, bb.x - 20), y0 = Math.min(0, bb.y - 20);
    zoomPan(svg, Math.max(w, bb.x + bb.width + 20) - x0, Math.max(H, bb.y + bb.height + 20) - y0, undefined, x0, y0);
  } else zoomPan(svg, w, H);
  h.hint(t(`${counts("supplier")} fornecedores · ${counts("customer")} clientes · ${counts("competitor")} concorrentes · ${counts("partner")} parceiros · roda para zoom, arraste para mover, duplo clique para voltar`,
           `${counts("supplier")} suppliers · ${counts("customer")} customers · ${counts("competitor")} competitors · ${counts("partner")} partners · scroll to zoom, drag to pan, double-click to reset`));
  return () => svg.remove();
}

// ------------------------------------------------------------------ world map

interface World { countries: { iso2: string; name: string; rings: number[][] }[]; source: string; licence: string }
let world: Promise<World> | null = null;
/** Natural Earth shapes (scripts/build_world_geo.py), an asset of their own fetched the first time MAP opens. */
const loadWorld = () => (world ??= fetch(worldUrl).then((r) => {
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json() as Promise<World>;
}).catch((e) => { world = null; throw e; }));

export function map(h: Host): () => void {
  const { w } = box(h);
  const W = 1000, Hh = 395;
  const svg = svgEl("svg", { class: "splc-svg splc-map", preserveAspectRatio: "xMidYMid meet" }) as SVGSVGElement;
  const side = el("div", { class: "splc-mapside" });
  const wrap = el("div", { class: "splc-mapwrap" }, svg, side);
  h.stage.append(wrap);
  let alive = true;
  const mix = C.countryMix(h.rows);
  const byIso = new Map(mix.map((m) => [m.key, m]));
  const unknown = h.rows.filter((r) => !r.n.iso2).length;
  loadWorld().then((wd) => {
    if (!alive) return;
    const defs = svgEl("defs");
    const land = svgEl("g", { class: "splc-land" });
    const hot = svgEl("g", { class: "splc-nodes" });
    const base = cssVar("--bg-hover", "#252525"), edge = cssVar("--border", "#2e2e2e");
    for (const c of wd.countries) {
      const d = C.ringsPath(c.rings, W, Hh);
      const m = byIso.get(c.iso2);
      if (!m) { land.append(svgEl("path", { d, fill: base, stroke: edge, "stroke-width": 0.4 })); continue; }
      const id = `splc-clip-${c.iso2}-${Math.random().toString(36).slice(2, 7)}`;
      defs.append(svgEl("clipPath", { id }, svgEl("path", { d })));
      const bb = C.ringsBox(c.rings, W, Hh);
      const g = svgEl("g", { class: "splc-node splc-cty", "data-key": c.iso2 });
      const stripes = svgEl("g", { "clip-path": `url(#${id})` });
      let x = bb.x;
      for (const [role, share] of C.roleShares(m)) {
        stripes.append(svgEl("rect", { x, y: bb.y - 1, width: bb.w * share + 0.5, height: bb.h + 2, fill: roleColor(role) }));
        x += bb.w * share;
      }
      g.append(stripes, svgEl("path", { d, fill: "none", stroke: edge, "stroke-width": 0.5 }));
      g.addEventListener("mouseenter", (e) => h.tip(e as MouseEvent, m.rows, `${c.name} · ${m.n}`));
      g.addEventListener("mousemove", (e) => h.tip(e as MouseEvent, m.rows, `${c.name} · ${m.n}`));
      g.addEventListener("mouseleave", () => h.tip(null));
      g.addEventListener("click", (e) => { e.stopPropagation(); showCountry(m, c.name); zoomTo(bb); });
      hot.append(g);
    }
    svg.append(defs, land, hot);
    const zp = zoomPan(svg, W, Hh);
    const zoomTo = (bb: { x: number; y: number; w: number; h: number }) => {
      const k = Math.min(6, Math.max(1, Math.min(W / (bb.w * 1.6 + 1), Hh / (bb.h * 1.6 + 1))));
      const vw = W / k, vh = Hh / k;
      svg.setAttribute("viewBox", `${bb.x + bb.w / 2 - vw / 2} ${bb.y + bb.h / 2 - vh / 2} ${vw} ${vh}`);
    };
    void zp;
    const showCountry = (m: C.Mix, name: string) => {
      side.replaceChildren(el("div", { class: "sect" }, `${name} · ${m.n}`), ...m.rows.sort(C.byWeight).map((r) => listRow(h, r)),
        el("button", { type: "button", class: "btn sm", onclick: () => { listAll(); zp.reset(); } }, t("‹ Todos os países", "‹ All countries")));
    };
    const listAll = () => side.replaceChildren(el("div", { class: "sect" }, t("Países", "Countries")),
      ...mix.map((m) => el("div", { class: "splc-li", onclick: () => { const c = wd.countries.find((x) => x.iso2 === m.key); showCountry(m, m.label); if (c) zoomTo(C.ringsBox(c.rings, W, Hh)); } },
        el("span", { class: "splc-sw" }, ...C.roleShares(m).map(([r, s]) => el("i", { style: { background: roleVar(r), width: `${Math.max(2, s * 24)}px` } }))),
        el("span", { class: "nm" }, m.label), el("span", { class: "n" }, String(m.n)))),
      el("div", { class: "scr-note" }, t(`${unknown} sem país-sede conhecido. Formas: ${wd.source} (domínio público).`,
                                          `${unknown} without a known HQ country. Shapes: ${wd.source} (public domain).`)));
    listAll();
  }).catch((e) => { if (alive) wrap.replaceChildren(el("div", { class: "err" }, String(e))); });
  void w;
  h.hint(t(`${mix.length} países · cor = combinação de papéis · clique num país para ampliar e listar · ${unknown} sem país-sede`,
           `${mix.length} countries · filled by role mix · click one to zoom in and list · ${unknown} without an HQ country`));
  return () => { alive = false; wrap.remove(); };
}

/** One counterparty line of a side list: role dot, name, value; click = card, double-click = its chain. */
export function listRow(h: Host, r: C.Row): HTMLElement {
  const sec = C.uiSec(r.n.ticker);
  const row = el("div", { class: `splc-li${r.anonymous ? " anon" : ""}`, "data-sec": sec ?? undefined, title: r.what ?? undefined },
    el("i", { class: "dot", style: { background: roleVar(r.role) } }), el("span", { class: "nm" }, r.n.name ?? r.node),
    el("span", { class: "n" }, r.value_usd ? C.usd(r.value_usd) : ""));
  row.addEventListener("click", (e) => { const s = h.stage.getBoundingClientRect(); h.card(h.all.filter((x) => x.node === r.node), { x: e.clientX - s.left, y: e.clientY - s.top }); });
  row.addEventListener("dblclick", () => h.open(r));
  return row;
}

// ------------------------------------------------------------------ table

export function tableView(h: Host, q?: { role?: C.Role | null }): () => void {
  const rows = q?.role ? h.rows.filter((r) => r.role === q.role) : h.rows;
  const data = rows.slice().sort((a, b) => C.ROLES.indexOf(a.role) - C.ROLES.indexOf(b.role) || C.byWeight(a, b)).map((r) => ({
    ...r, name: r.n.name ?? r.node, ticker: C.uiSec(r.n.ticker) ? r.n.ticker!.replace(/\.US$/, "") : "", sector: r.n.sector, industry: r.n.industry,
    country: r.n.country, source: (r.bases ?? [r.basis]).map(basisName).join(" + "), share: r.pct, mcap: r.n.mcap_usd,
  }));
  const cols: Col<any>[] = [
    { key: "name", label: t("Contraparte", "Counterparty"), fmt: (x, r) => el("span", { class: r.anonymous ? "anon" : "" }, x), title: (r) => r.what ?? undefined },
    { key: "ticker", label: "Ticker", width: "84px" },
    { key: "role", label: t("Papel", "Role"), width: "104px", fmt: (x) => el("span", { class: "splc-role" }, el("i", { class: "dot", style: { background: roleVar(x) } }), roleName(x)) },
    { key: "value_usd", label: t("Valor (US$)", "Value (US$)"), num: true, width: "92px", fmt: (x) => (x ? C.usd(x) : null), raw: (r) => r.value_usd,
      headTitle: t("Valor divulgado ou derivado de um filing (% × receita, 13F, FRE); — quando não há número", "Disclosed or filing-derived value (% × revenue, 13F, FRE); — when there is no number") },
    { key: "share", label: "%", num: true, width: "120px", fmt: (_x, r) => (r.pct != null ? pctOf(r) : null), raw: (r) => r.pct },
    { key: "sector", label: t("Setor", "Sector"), width: "150px" },
    { key: "country", label: t("País-sede", "HQ country"), width: "110px" },
    { key: "mcap", label: t("Valor de mercado", "Mkt cap"), num: true, width: "92px", fmt: (x) => (x ? C.usd(x) : null), raw: (r) => r.mcap },
    { key: "source", label: t("Fonte", "Source"), width: "140px" },
    { key: "period", label: t("Data", "As of"), width: "84px" },
    { key: "what", label: t("Sobre", "About") },
  ];
  const detail = el("div", { class: "splc-detail" }, el("div", { class: "scr-note" }, t("Clique numa linha para ver as evidências; duplo clique abre a cadeia da contraparte.",
                                                                                    "Click a row for its evidence; double-click opens the counterparty's chain.")));
  const tbl = table(data, cols, { fit: true, sec: (r) => C.uiSec(r.n.ticker), onRow: (r) => detail.replaceChildren(evidenceCard(h, h.all.filter((x) => x.node === r.node), false)) });
  tbl.addEventListener("dblclick", (e) => {
    const tr = (e.target as Element).closest("tr");
    const i = tr ? [...tr.parentElement!.children].indexOf(tr) : -1;
    const sec = tr?.getAttribute("data-sec");
    const hit = sec ? data.find((r) => C.uiSec(r.n.ticker) === sec) : i >= 0 ? data[i] : null;
    if (hit) h.open(hit);
  });
  const wrap = el("div", { class: "splc-tablewrap" }, el("div", { class: "splc-tbl" }, tbl), detail);
  h.stage.append(wrap);
  h.hint(t(`${rows.length} de ${h.all.length} relações · ${rows.filter((r) => r.n.ticker).length} ligadas a um ativo listado`,
           `${rows.length} of ${h.all.length} relationships · ${rows.filter((r) => r.n.ticker).length} linked to a listed security`));
  return () => wrap.remove();
}

/** The evidence of one counterparty (all its roles): value, % and every source with its quote and link. */
export function evidenceCard(h: Host, rows: C.Row[], closeable = true, onClose?: () => void): HTMLElement {
  const n = rows[0]?.n;
  const sec = C.uiSec(n?.ticker);
  const head = el("div", { class: "splc-chead" },
    el("b", { "data-sec": sec ?? undefined }, n?.name ?? rows[0]?.node ?? ""), n?.ticker ? el("span", { class: "mn" }, n.ticker.replace(/\.US$/, " US")) : null,
    el("span", { class: "tb-spacer" }),
    sec ? el("button", { type: "button", class: "btn sm", onclick: () => h.open(rows[0]) }, "SPLC ›") : null,
    sec ? el("button", { type: "button", class: "btn sm", onclick: () => h.v.run(`${sec} DES`) }, "DES ›") : null,
    closeable ? el("button", { type: "button", class: "btn sm ghost", "aria-label": t("Fechar", "Close"), onclick: () => onClose?.() }, "×") : null);
  const meta = el("div", { class: "splc-cmeta" }, [n?.sector, n?.industry, n?.country, n?.mcap_usd ? `${t("Valor de mercado", "Mkt cap")} ${C.usd(n.mcap_usd)}` : null]
    .filter(Boolean).join(" · ") || (n?.anonymous ? t("Contraparte não nomeada no filing", "Counterparty not named in the filing") : ""));
  const items = rows.map((r) => el("div", { class: "splc-crole" },
    el("div", { class: "splc-role" }, el("i", { class: "dot", style: { background: roleVar(r.role) } }), roleName(r.role),
      r.value_usd ? el("b", {}, ` ${C.usd(r.value_usd)}`) : null, r.pct != null ? el("span", {}, ` · ${pctOf(r)}`) : null,
      r.what ? el("span", { class: "muted" }, ` · ${r.what}`) : null),
    ...r.evidence.slice(0, 6).map((ev) => el("div", { class: "splc-ev" },
      el("span", { class: "src" }, basisName(ev.kind === "filing" ? r.basis : ev.kind)), " ",
      ev.url ? el("a", { href: ev.url, target: "_blank", rel: "noopener noreferrer" }, ev.label || ev.url) : el("span", {}, ev.label ?? ""),
      ev.date ? el("span", { class: "muted" }, ` · ${String(ev.date).slice(0, 10)}`) : null,
      ev.quote ? el("blockquote", {}, `“${ev.quote}”`) : null,
      ev.detail ? el("div", { class: "muted" }, ev.detail) : null,
      ev.note ? el("div", { class: "muted" }, ev.note) : null))));
  return el("div", { class: "splc-card-in" }, head, meta, ...items);
}
