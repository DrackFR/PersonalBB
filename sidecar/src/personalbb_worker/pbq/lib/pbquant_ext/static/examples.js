// Examples catalogue (/pbquant/help/examples): Asset Class / Workflow filters at the left, search and the table in the
// middle, the selected example's details at the right with "Add to My Projects". State is mirrored in the query
// string (?id=, ?asset=, ?workflow=, ?q=) so a link can open a filtered view.
import { h, icon, t, L, api, swap, fold, debounce, trunc, openWindow, loading, errorBox, stateBox, encPath, url, fmtNum, lang } from "./core.js";
import { md, inline } from "./md.js";
import { examplesData, resetExamples } from "./help.js";

const LEVELS = { beginner: "level.beginner", intermediate: "level.intermediate", advanced: "level.advanced", intro: "level.beginner" };
const mdLink = (href, kids) => h("a.link", { href: url(href), target: href.startsWith("/pbquant/help") ? null : "_blank", rel: "noopener" }, kids);

export async function renderExamples(main) {
  const qs = new URLSearchParams(location.search);
  const S = {
    data: null, err: null,
    assets: new Set((qs.get("asset") || "").split(",").filter(Boolean)),
    flows: new Set((qs.get("workflow") || "").split(",").filter(Boolean)),
    q: qs.get("q") || "",
    sel: qs.get("id") || null,
    added: new Map(), // example id -> project
  };
  const search = h("input.field.lg.ex-search", { type: "search", value: S.q, placeholder: t("ex.search_ph"), "aria-label": t("ex.search"), autocomplete: "off", spellcheck: false });
  const searchBox = h("div.ex-searchbox", search, icon("search"));
  const filters = h("div.ex-filters", { role: "group", "aria-label": t("ex.filters") });
  const count = h("p.ex-count.sr-only", { role: "status" }); // the reference shows no count: kept for screen readers
  const tableBox = h("div.ex-table", loading());
  const detail = h("aside.ex-detail", { "aria-label": t("details.title"), "aria-live": "polite" });
  swap(main, h("div.ex-page",
    h("h1.ex-title", t("help.tab_examples")),
    h("div.ex-head", h("p.ex-intro", t("ex.intro")), searchBox),
    filters,
    h("div.ex-center", count, tableBox),
    detail));
  search.addEventListener("input", debounce(() => { S.q = search.value; syncUrl(); paintTable(); }, 120));
  search.addEventListener("keydown", (e) => { if (e.key === "ArrowDown") { const tr = tbody && (tbody.querySelector("tr.sel") || tbody.firstElementChild); if (tr) { e.preventDefault(); select(tr.dataset.id, true); } } });

  function syncUrl() {
    const u = new URL(location.href);
    const set = (k, v) => { if (v) u.searchParams.set(k, v); else u.searchParams.delete(k); };
    set("id", S.sel); set("asset", [...S.assets].join(",")); set("workflow", [...S.flows].join(",")); set("q", S.q.trim());
    history.replaceState(null, "", u.pathname + u.search);
  }

  async function load() {
    swap(tableBox, loading());
    try { S.data = await examplesData(); S.err = null; }
    catch (e) { S.err = e; resetExamples(); }
    paintFilters(); paintTable(); paintDetail();
  }

  const label = (list, id) => { const x = (list || []).find((a) => a.id === id); return x ? L(x.label) : id || ""; };
  const assetLabel = (id) => label(S.data && S.data.asset_classes, id);
  const flowLabel = (id) => (id ? label(S.data && S.data.workflows, id) : t("ex.intro_flow"));

  function paintFilters() {
    if (!S.data) { swap(filters); return; }
    const group = (title, list, set, key) => h("fieldset.ex-fgroup", h("legend", title), (list || []).map((o) => {
      const id = `exf-${key}-${o.id}`;
      const n = (S.data.examples || []).filter((e) => e[key] === o.id).length;
      const cb = h("input.bb-check", { type: "checkbox", id, checked: set.has(o.id) });
      cb.addEventListener("change", () => { if (cb.checked) set.add(o.id); else set.delete(o.id); syncUrl(); paintTable(); });
      return h("div.f-opt", cb, h("label", { for: id }, L(o.label)), h("span.f-count", fmtNum(n)));
    }));
    swap(filters, group(t("ex.asset_class"), S.data.asset_classes, S.assets, "asset_class"), group(t("ex.workflow"), S.data.workflows, S.flows, "workflow"));
  }

  function rows() {
    const ex = (S.data && S.data.examples) || [];
    const terms = fold(S.q).split(/\s+/).filter(Boolean);
    const order = new Map(((S.data && S.data.asset_classes) || []).map((a, i) => [a.id, i]));
    return ex.filter((e) => (!S.assets.size || S.assets.has(e.asset_class)) && (!S.flows.size || S.flows.has(e.workflow))
      && (!terms.length || terms.every((w) => fold([L(e.title), L(e.summary), assetLabel(e.asset_class), flowLabel(e.workflow)].join(" ")).includes(w))))
      .sort((a, b) => (order.get(a.asset_class) ?? 99) - (order.get(b.asset_class) ?? 99) || (a.workflow ? 1 : 0) - (b.workflow ? 1 : 0)
        || fold(flowLabel(a.workflow)).localeCompare(fold(flowLabel(b.workflow))) || fold(L(a.title)).localeCompare(fold(L(b.title))));
  }

  let tbody = null;
  function paintTable() {
    if (!S.data) { swap(tableBox, S.err ? errorBox(S.err, load) : loading()); count.textContent = ""; return; }
    const list = rows();
    count.textContent = t("ex.count", { n: fmtNum(list.length), total: fmtNum((S.data.examples || []).length) });
    tbody = h("tbody");
    for (const e of list) {
      const on = e.id === S.sel;
      tbody.append(h("tr", { "aria-selected": String(on), class: on ? "sel" : null, tabindex: on ? "0" : "-1", dataset: { id: e.id },
        on: { click: () => select(e.id) } },
        h("td", trunc(L(e.title))), h("td", trunc(assetLabel(e.asset_class))), h("td", { class: e.workflow ? null : "muted" }, trunc(flowLabel(e.workflow)))));
    }
    if (!list.some((e) => e.id === S.sel) && tbody.firstElementChild) tbody.firstElementChild.tabIndex = 0;
    tbody.addEventListener("keydown", (ev) => {
      const trs = [...tbody.children]; if (!trs.length) return;
      const i = trs.findIndex((r) => r.dataset.id === S.sel);
      const go = (j) => select(trs[Math.max(0, Math.min(trs.length - 1, j))].dataset.id, true);
      if (ev.key === "ArrowDown") { ev.preventDefault(); go(i + 1); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); if (i <= 0) search.focus(); else go(i - 1); }
      else if (ev.key === "Home") { ev.preventDefault(); go(0); }
      else if (ev.key === "End") { ev.preventDefault(); go(trs.length - 1); }
      else if (ev.key === "PageDown") { ev.preventDefault(); go(i + 10); }
      else if (ev.key === "PageUp") { ev.preventDefault(); go(i - 10); }
      else if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); if (i < 0) go(0); else { const b = detail.querySelector(".cta"); if (b) b.focus(); } }
    });
    const table = h("table.grid.ex-grid", { role: "grid", "aria-label": t("help.tab_examples") },
      h("colgroup", h("col.c-title"), h("col.c-asset"), h("col.c-flow")),
      h("thead", h("tr", h("th", { scope: "col" }, t("col.title")), h("th", { scope: "col" }, t("ex.asset_class")), h("th", { scope: "col" }, t("ex.workflow")))),
      tbody);
    swap(tableBox, table, list.length ? null : stateBox("empty", t("ex.none")));
  }

  function select(id, focus) {
    S.sel = id;
    syncUrl();
    if (tbody) for (const tr of tbody.children) {
      const on = tr.dataset.id === id;
      tr.classList.toggle("sel", on); tr.setAttribute("aria-selected", String(on)); tr.tabIndex = on ? 0 : -1;
      if (on && focus) { tr.focus(); tr.scrollIntoView({ block: "nearest" }); }
    }
    paintDetail();
  }

  function paintDetail() {
    const e = S.data && (S.data.examples || []).find((x) => x.id === S.sel);
    if (!e) { swap(detail, h("p.ex-pick", S.data || !S.err ? t("ex.pick") : "")); return; }
    const added = S.added.get(e.id);
    const addBtn = h("button.btn.lg.cta", { type: "button" }, t("ex.add"));
    const addState = h("div.ex-added", { role: "status" });
    addBtn.addEventListener("click", async () => {
      addBtn.disabled = true; addBtn.classList.add("busy"); swap(addState);
      try {
        const r = await api("/pbquant/api/examples/add", { method: "POST", body: { id: e.id, lang } });
        S.added.set(e.id, r.project);
        paintDetail();
        const b = detail.querySelector(".ex-open"); if (b) b.focus();
      } catch (err) {
        addBtn.disabled = false; addBtn.classList.remove("busy");
        swap(addState, h("span.err", icon("warn"), err.message));
      }
    });
    if (added) swap(addState, h("span.ok", icon("check"), t("ex.added", { name: added.name || added.id })),
      h("div.d-actions",
        h("button.btn.primary.ex-open", { type: "button", on: { click: () => openWindow("/pbquant/project/" + encPath(added.id)) } }, icon("external"), t("ex.open_project")),
        h("button.btn", { type: "button", on: { click: () => openWindow("/pbquant/") } }, t("page.mgmt"))));
    const list = (items, ordered) => h(ordered ? "ol" : "ul", { class: "ex-list" }, (items || []).map((x) => h("li", inline(L(x), { link: mdLink }))));
    const lvl = e.level && LEVELS[e.level] ? t(LEVELS[e.level]) : e.level;
    const prev = e.preview ? h("figure.ex-preview#ex-preview", h("img", { src: url("/pbquant/api/examples/preview?id=" + encodeURIComponent(e.id)), alt: t("ex.preview_alt", { title: L(e.title) }), loading: "lazy", decoding: "async",
      on: { error: (ev) => { ev.target.closest("figure").hidden = true; } } })) : null;
    // the neutral button beside the call to action: jump to the preview when there is one, else the Management Center
    const second = added ? null : prev
      ? h("button.btn.lg.ex-second", { type: "button", on: { click: () => { const f = detail.querySelector("#ex-preview"); if (f && !f.hidden) f.scrollIntoView({ block: "nearest", behavior: "smooth" }); } } }, t("ex.view_preview"))
      : h("button.btn.lg.ex-second", { type: "button", on: { click: () => openWindow("/pbquant/") } }, t("page.mgmt"));
    swap(detail,
      h("h2.ex-dtitle", L(e.title)),
      h("div.ex-cta", added ? null : h("div.ex-btns", addBtn, second), addState),
      h("p.ex-meta", [assetLabel(e.asset_class), flowLabel(e.workflow), lvl].filter(Boolean).join(" · "),
        e.notebook ? [" · ", h("span.ex-nb", { title: e.notebook }, e.notebook)] : null),
      h("div.ex-desc.prose", md(L(e.description), { link: mdLink, shift: 2 })),
      (e.results || []).length ? [h("h3.ex-sect", t("ex.results")), list(e.results, true)] : null,
      (e.features || []).length ? [h("h3.ex-sect", t("ex.features")), list(e.features, false)] : null,
      prev);
  }

  await load();
  if (S.sel) requestAnimationFrame(() => { const tr = tbody && tbody.querySelector("tr.sel"); if (tr) tr.scrollIntoView({ block: "center" }); });
  return null;
}
