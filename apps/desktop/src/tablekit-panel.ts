// Table kit panel (lazy half of tablekit.ts): the filter / sort / freeze / CSV / columns / views popover that the "⋮" button
// opens. Loaded on the first press of a button (or Ctrl+F) so the boot chunk does not carry it; tablekit.ts keeps the
// button, the session and the prefs, and the open-panel state this module reads and writes.
import { t } from "./format";
import { el, fill } from "./ui";
import { applyOrder, readPrefs, readViews, removeView, restoreView, snapshot, upsertView, visibleKeys, writePrefs, writeViews } from "./tablekit-core";
import type { SavedView, TableState } from "./tablekit-core";
import { closeKitPanel, hosts, kit, store } from "./tablekit";
import type { KitHost } from "./tablekit";

function viewSummary(s: TableState, labels: Record<string, string>): string {
  const bits: string[] = [];
  if (s.hidden.length) bits.push(t(`${s.hidden.length} coluna(s) oculta(s)`, `${s.hidden.length} hidden column(s)`));
  if (s.order) bits.push(t("ordem própria", "own order"));
  if (s.widths) bits.push(t("larguras", "widths"));
  if (s.sort) bits.push(`${labels[s.sort.key] || s.sort.key} ${s.sort.dir === "asc" ? "↑" : "↓"}`);
  if (s.filter.trim()) bits.push(`“${s.filter.trim()}”`);
  if (s.frozen) bits.push(t("1ª coluna fixa", "first column frozen"));
  return bits.join(" · ") || t("padrão", "default");
}

export function openPanel(host: KitHost, anchor: HTMLElement, focusFilter: boolean) {
  closeKitPanel();
  // the table may have been re-rendered since the panel opened (live panels refresh): act on the newest one
  const h = (): KitHost => (host.tbl.isConnected ? host : hosts.get(host.sig) ?? host);
  const { sig, keys, labels } = host;
  const count = el("span", { class: "muted tk-count" });
  const refreshCount = () => { count.textContent = h().session.filter.trim() ? t(`${h().shown()} de ${host.total} linhas`, `${h().shown()} of ${host.total} rows`) : t(`${host.total} linhas`, `${host.total} rows`); };

  const input = el("input", { type: "text", class: "field sm tk-filter", placeholder: t("Filtrar linhas…", "Filter rows…"), "aria-label": t("Filtrar linhas", "Filter rows"),
    value: h().session.filter, autocomplete: "off", spellcheck: "false" }) as HTMLInputElement;
  const setFilter = (q: string) => { h().setFilter(q); refreshCount(); };
  input.addEventListener("input", () => setFilter(input.value));
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    if (input.value) { input.value = ""; setFilter(""); } else closeKitPanel();
  });
  const clear = el("button", { type: "button", class: "ibtn sm", title: t("Limpar filtro", "Clear filter"), "aria-label": t("Limpar filtro", "Clear filter"),
    onclick: () => { input.value = ""; setFilter(""); input.focus(); } }, "×");

  const sortRow = el("div", { class: "tk-row" });
  const paintSort = () => {
    const s = h().session.sort;
    const lbl = s ? labels[s.key] || s.key : "";
    fill(sortRow,
      el("span", { class: "muted" }, !host.canSort ? t("Ordenação: própria da tabela (clique no cabeçalho)", "Sorting: the table's own (click a header)")
        : s ? t(`Ordenado por ${lbl} ${s.dir === "asc" ? "↑" : "↓"}`, `Sorted by ${lbl} ${s.dir === "asc" ? "↑" : "↓"}`) : t("Clique num cabeçalho para ordenar", "Click a header to sort")),
      el("span", { class: "tb-spacer" }),
      host.canSort && s ? el("button", { type: "button", class: "btn sm", onclick: () => { h().setSort(null); paintSort(); } }, t("Limpar", "Clear")) : null);
  };

  const frozen = el("input", { type: "checkbox" }) as HTMLInputElement;
  frozen.checked = readPrefs(store, sig, keys).frozen;
  frozen.addEventListener("change", () => h().setFrozen(frozen.checked));

  const colsBox = el("div", { class: "tk-cols" });
  const relayout = () => { kit.keepScroll = { sig, top: colsBox.scrollTop }; h().relayout(); };
  const paintCols = () => {
    const p = readPrefs(store, sig, keys);
    const order = applyOrder(keys, p.order);
    const vis = visibleKeys(order, p.hidden);
    colsBox.replaceChildren(...order.map((k) => {
      const box = el("input", { type: "checkbox" }) as HTMLInputElement;
      box.checked = vis.includes(k);
      box.disabled = box.checked && vis.length === 1; // at least one column stays
      box.addEventListener("change", () => {
        writePrefs(store, sig, { hidden: box.checked ? p.hidden.filter((x) => x !== k) : [...p.hidden, k] });
        relayout();
      });
      return el("label", {}, box, " ", labels[k] || k);
    }));
  };

  const nameIn = el("input", { type: "text", class: "field sm", placeholder: t("Nome da vista…", "View name…"), "aria-label": t("Nome da vista", "View name"), maxlength: "40" }) as HTMLInputElement;
  const viewsBox = el("div", { class: "tk-views" });
  const apply = (v: SavedView) => {
    const s = restoreView(store, sig, keys, v);
    const cur = h();
    cur.session.sort = s.sort;
    cur.session.filter = s.filter;
    relayout();
  };
  const saveView = () => {
    const name = nameIn.value.trim();
    if (!name) { nameIn.focus(); return; }
    const cur = h();
    writeViews(store, sig, upsertView(readViews(store, sig, keys), name, snapshot(store, sig, keys, cur.session)));
    nameIn.value = "";
    paintViews();
  };
  const paintViews = () => {
    const list = readViews(store, sig, keys);
    viewsBox.replaceChildren(
      ...(list.length ? list.map((v) => el("div", { class: "tk-view" },
        el("button", { type: "button", class: "tk-vname", title: viewSummary(v.state, labels), onclick: () => apply(v) },
          el("span", { class: "tk-vn" }, v.name), el("span", { class: "muted tk-vs" }, viewSummary(v.state, labels))),
        el("button", { type: "button", class: "ibtn sm", title: t("Apagar vista", "Delete view"), "aria-label": `${t("Apagar vista", "Delete view")} ${v.name}`,
          onclick: () => { writeViews(store, sig, removeView(readViews(store, sig, keys), v.name)); paintViews(); } }, "×")))
        : [el("div", { class: "muted tk-empty" }, t("Nenhuma vista salva", "No saved views"))]),
      el("div", { class: "tk-save" }, nameIn, el("button", { type: "button", class: "btn sm", onclick: saveView }, t("Salvar atual", "Save current"))));
  };
  nameIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); saveView(); } else if (e.key === "Escape") { e.stopPropagation(); closeKitPanel(); } });

  const root = el("div", { class: "tk-pop", role: "dialog", "aria-label": t("Opções da tabela", "Table options") },
    el("div", { class: "tk-head" }, el("span", { class: "cap" }, t("Tabela", "Table")), count),
    el("div", { class: "tk-sec tk-fil" }, input, clear),
    el("div", { class: "tk-sec" }, sortRow),
    el("div", { class: "tk-sec tk-opts" },
      el("label", {}, frozen, " ", t("Fixar a primeira coluna", "Freeze first column")),
      el("button", { type: "button", class: "btn sm", title: t("Colunas visíveis e linhas filtradas, na ordem da tela", "Visible columns and filtered rows, in the order on screen"),
        onclick: () => h().exportCsv() }, "CSV")),
    el("div", { class: "tk-sec" },
      el("div", { class: "tk-shead" }, el("span", { class: "cap" }, t("Colunas", "Columns")), el("span", { class: "tb-spacer" }),
        el("button", { type: "button", class: "tk-link", onclick: () => { writePrefs(store, sig, { hidden: [] }); relayout(); } }, t("Todas", "All")),
        el("button", { type: "button", class: "tk-link", title: t("Volta à ordem original das colunas", "Back to the original column order"),
          onclick: () => { writePrefs(store, sig, { order: null }); relayout(); } }, t("Ordem original", "Original order"))),
      colsBox),
    el("div", { class: "tk-sec" }, el("div", { class: "tk-shead" }, el("span", { class: "cap" }, t("Vistas", "Views"))), viewsBox));

  refreshCount();
  paintSort();
  paintCols();
  paintViews();
  document.body.append(root);
  if (kit.keepScroll?.sig === sig) colsBox.scrollTop = kit.keepScroll.top;
  kit.keepScroll = null;
  const r = anchor.getBoundingClientRect();
  const box = root.getBoundingClientRect();
  const titleBottom = document.getElementById("titlebar")?.getBoundingClientRect().bottom ?? 0;
  root.style.left = `${Math.max(4, Math.min(r.right - box.width, innerWidth - box.width - 4))}px`;
  root.style.top = `${Math.max(titleBottom, Math.min(r.bottom + 4, innerHeight - box.height - 4))}px`;
  anchor.classList.add("open");

  const outside = (e: MouseEvent) => { if (!root.contains(e.target as Node) && !anchor.contains(e.target as Node)) closeKitPanel(); };
  const esc = (e: KeyboardEvent) => { if (e.key === "Escape") closeKitPanel(); };
  document.addEventListener("mousedown", outside);
  document.addEventListener("keydown", esc);
  kit.pop = { root, anchor, off: () => { document.removeEventListener("mousedown", outside); document.removeEventListener("keydown", esc); } };
  if (focusFilter) { input.focus(); input.select(); }
}
