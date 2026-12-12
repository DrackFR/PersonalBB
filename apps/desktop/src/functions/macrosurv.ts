// Screen helpers shared by the central-bank, country and forecast functions (helper module, registers nothing).
import { bilingual, date, dateTime, srcText, t } from "../format";
import type { View } from "../types";
import { el, sourceBadge } from "../ui";
import { linePaths, worstSource } from "./macrosurv-core";
import "./macrosurv.css";

export interface Src { source?: string | null; url?: string | null; ingested_at?: string | null; stale?: boolean; error?: string | null }

/** The panel status line from several sources: the oldest ingestion, stale if any is, errors named. */
export function statusOf(v: View, label: string, sources: Record<string, Src | null | undefined>, fixture: boolean, ttlMin: number) {
  const w = worstSource(sources);
  if (fixture) return v.status({ source: "FIXTURE (sintético)", badge: "fixture", badgeText: "FIXTURE" });
  const badge = w.failed.length
    ? { badge: "stale" as const, badgeText: t(`parcial · ${w.failed.length} fonte(s) falharam`, `partial · ${w.failed.length} source(s) failed`) }
    : sourceBadge(label, w.ingested, ttlMin, w.stale);
  v.status({ source: label, ingested: w.ingested, ...badge });
}

/** The sources under a screen: name (linked), when it was read, and its error if it failed. */
export function sourceList(sources: Record<string, Src | null | undefined>): HTMLElement {
  const items = Object.entries(sources).filter((x): x is [string, Src] => !!x[1]).map(([key, s]) => {
    const name = srcText(s.source ?? key) ?? key;
    return el("li", { class: s.error ? "err-line" : "" },
      s.url ? el("a", { href: s.url, target: "_blank", rel: "noreferrer" }, name) : el("span", {}, name),
      s.ingested_at ? el("span", { class: "ms-m" }, ` · ${t("lido em", "read")} ${dateTime(s.ingested_at)}`) : null,
      s.stale && !s.error ? el("span", { class: "ms-warn" }, ` · ${t("cópia antiga", "old copy")}`) : null,
      s.error ? el("span", { class: "ms-warn" }, ` · ${t("falhou", "failed")}: ${bilingual(s.error)}`) : null);
  });
  return el("ul", { class: "ms-src" }, items);
}

/** A section title with an optional control at the right. */
export const sect = (title: string, right?: Node | string | null) =>
  el("div", { class: "ms-sect" }, el("span", { class: "cap" }, title), right ?? null);

/** A labelled value tile; a missing value shows "—" with why it is blank. */
export function tile(label: string, value: string | null | undefined, foot?: string | null, o: { calc?: boolean; cls?: string; title?: string } = {}): HTMLElement {
  const missing = value === null || value === undefined || value === "—";
  return el("div", { class: `kpi sm${o.calc ? " ms-calc" : ""}`, title: o.title ?? (missing ? t("Não disponível na fonte", "Not available from the source") : o.calc ? t("Calculado internamente", "Computed in-house") : undefined) },
    el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${missing ? "muted" : o.cls ?? ""}` }, missing ? "—" : value),
    foot ? el("div", { class: "kpi-f" }, foot) : null);
}

/** A small history line with its range written under it (blank months split the line). */
export function chart(title: string, points: [string, number | null][], fmt: (x: number) => string): HTMLElement {
  const values = points.map((p) => p[1]);
  const nums = values.filter((x): x is number => x !== null);
  const box = el("figure", { class: "ms-chart" }, el("figcaption", {}, title));
  if (nums.length < 2) {
    box.append(el("div", { class: "ms-m" }, t("sem histórico suficiente", "not enough history")));
    return box;
  }
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 320 90");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${title}: ${fmt(nums[0])} → ${fmt(nums[nums.length - 1])}`);
  for (const d of linePaths(values, 320, 90, 3)) {
    const line = document.createElementNS(ns, "polyline");
    line.setAttribute("points", d);
    svg.append(line);
  }
  box.append(svg, el("div", { class: "ms-axis" },
    el("span", {}, date(points[0][0])),
    el("span", {}, `${t("mín", "min")} ${fmt(Math.min(...nums))} · ${t("máx", "max")} ${fmt(Math.max(...nums))}`),
    el("span", {}, date(points[points.length - 1][0]))));
  return box;
}

/** A segmented control. */
export const seg = (items: { label: string; on: boolean; run: () => void; title?: string }[]) =>
  el("div", { class: "seg" }, items.map((i) => el("button", { type: "button", class: i.on ? "on" : "", "aria-pressed": String(i.on), title: i.title, onclick: i.run }, i.label)));
