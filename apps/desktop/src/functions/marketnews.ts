import { api, qs } from "../api";
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";

/** brapi's market news (HOME, and TOP → Pages ▾ → Market news). `open`: shown expanded and loaded at once (a page of
 *  its own), with `limit` stories; otherwise a collapsed block that loads when opened. */
export function marketNews(v: View, o: { open?: boolean; limit?: number } = {}): HTMLElement {
  const results = el("div", { class: `note${o.open ? " mkn-list" : ""}`, "aria-live": "polite" });
  const importance = el("input", { class: "field sm", type: "number", step: "any" });
  const events = el("input", { class: "field sm", placeholder: "eventTypes" });
  let seq = 0;
  async function load() {
    const current = ++seq;
    results.textContent = t("Carregando...", "Loading...");
    try {
      const d = await api("/api/news/market?" + qs({ limit: o.limit ?? 12, minImportance: importance.value || undefined,
        eventTypes: events.value.trim() || undefined }), { signal: v.signal });
      if (current !== seq || v.signal.aborted) return;
      const rows = d.source_used === "brapi" ? d.groups ?? [] : [];
      results.replaceChildren(...rows.map((r: { title: string; publisher: string; importance?: number }, i: number) =>
        el("div", { class: o.open ? "mkn-row" : "" }, el("button", { type: "button", class: "top-more", onclick: () => openStory(v, rows, i, newsPrefs()) }, r.title),
          " · " + r.publisher + (r.importance == null ? "" : " · " + r.importance))));
      if (!rows.length) results.textContent = t("Sem notícias brapi para estes filtros.", "No brapi stories for these filters.");
    } catch {
      if (current === seq && !v.signal.aborted) results.textContent = t("Notícias brapi indisponíveis.", "brapi news unavailable.");
    }
  }
  const box = el("details", { class: o.open ? "mkn-page" : "" }, el("summary", { class: "sect" }, t("Notícias do mercado (brapi)", "Market news (brapi)")),
    el("form", { class: "chips", onsubmit: (e: Event) => { e.preventDefault(); void load(); } },
      el("label", {}, t("Importância mínima", "Minimum importance"), importance),
      el("label", {}, t("Tipos de evento", "Event types"), events),
      el("button", { class: "btn sm", type: "submit" }, t("Aplicar", "Apply"))), results);
  box.addEventListener("toggle", () => { if (box.open && !seq) void load(); });
  if (o.open) {
    box.open = true;
    void load();
  }
  return box;
}
