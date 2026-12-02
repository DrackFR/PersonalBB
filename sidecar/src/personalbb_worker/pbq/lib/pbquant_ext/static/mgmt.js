// Management Center (/pbquant/): tabs Projects and Apps. Projects: My / Received sub-tabs, toolbar, filters, list and a
// Details pane. Apps: the published apps. Data: /pbquant/api/projects…, /pbquant/api/apps…, /pbquant/api/examples.
import {
  h, icon, t, L, api, swap, clear, dialog, confirmDlg, fieldRow, toast, menuButton, trunc, openWindow, prefs,
  fmtBytes, fmtWhen, fmtDate, fmtFull, fmtNum, loading, errorBox, stateBox, debounce, fold, encPath, SHELL,
} from "./core.js";
import { topBar, settingsButton, tbSep } from "./chrome.js";
import { kernelWidget } from "./kernels.js";
import { startTour } from "./tour.js";
import { snapshotDlg, revertDlg, publishDlg, sendDlg } from "./actions.js";

const MB = 1024 * 1024;
const SIZES = [
  { id: "s1", key: "size.lt1", test: (b) => b < MB },
  { id: "s2", key: "size.1to50", test: (b) => b >= MB && b < 50 * MB },
  { id: "s3", key: "size.50to256", test: (b) => b >= 50 * MB && b < 256 * MB },
  { id: "s4", key: "size.gt256", test: (b) => b >= 256 * MB },
];
const PRESETS = [["all", "when.all"], ["today", "when.today"], ["7", "when.7"], ["30", "when.30"], ["90", "when.90"], ["365", "when.365"], ["custom", "when.custom"]];
const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9 _.()\-]{0,79}$/;
const RESERVED = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$/i;

export function validName(name) {
  const n = String(name || "");
  if (!n.trim()) return t("name.empty");
  if (!NAME_RE.test(n)) return t("name.chars");
  if (/[. ]$/.test(n)) return t("name.trailing");
  if (RESERVED.test(n)) return t("name.reserved");
  return "";
}
const dayStart = (d) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export async function render(root) {
  const qs = new URLSearchParams(location.search);
  const S = {
    tab: qs.get("tab") === "apps" ? "apps" : "projects",
    sub: "mine",
    projects: null, dir: "", perr: null, ploading: false,
    sel: null,
    sort: { key: "modified", dir: -1 },
    f: { q: "", sizes: new Set(), mod: { preset: "all", from: "", to: "" }, pub: { preset: "all", from: "", to: "" } },
    filtersOpen: prefs.get("pbquant.filters") !== "closed",
    detailsOpen: prefs.get("pbquant.details_panel") === "open", // closed by default, like the reference: a narrow "Details" tab
    apps: null, aerr: null, appSel: null,
    examples: null,
    snaps: new Map(),
  };
  document.title = "PBQuant Desktop - " + t("page.mgmt");

  // ---- top bar ----------------------------------------------------------------------------------------------------
  const kw = kernelWidget();
  const projMenuBtn = h("button.tb-btn", { type: "button", "data-tour": "projmenu" }, t("mc.projects_menu"), icon("down", "ico caret"));
  menuButton(projMenuBtn, () => [
    { label: t("act.new_project"), icon: "plus", run: () => newProject() },
    { label: t("act.import"), icon: "import", run: () => importProject() },
    { sep: true },
    { label: t("mc.examples_link"), icon: "book", run: () => openWindow("/pbquant/help/examples") },
    { label: t("act.refresh"), icon: "refresh", run: () => { loadProjects(); loadApps(); } },
  ]);
  const tourBtn = h("button.tb-btn", { type: "button", on: { click: () => startTour(tourSteps()) } }, t("tour.button"));
  const helpBtn = h("button.tb-btn", { type: "button", "data-tour": "help", on: { click: () => openWindow("/pbquant/help") } }, h("span.tb-qmark", { "aria-hidden": "true" }, "?"), t("page.help"));
  root.append(topBar(t("page.mgmt"), kw.el, projMenuBtn, tbSep(), tourBtn, helpBtn, tbSep(), settingsButton()));

  // ---- main tabs --------------------------------------------------------------------------------------------------
  const tabBtn = (id, label) => h("button", { type: "button", role: "tab", id: "tab-" + id, "aria-controls": "pane-" + id,
    on: { click: () => setTab(id), keydown: tabKeys } }, label);
  const tabs = h("div.mc-tabs", { role: "tablist", "aria-label": t("page.mgmt"), "data-tour": "tabs" },
    tabBtn("projects", t("mc.tab_projects")), tabBtn("apps", t("mc.tab_apps")));
  function tabKeys(e) {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); setTab(S.tab === "projects" ? "apps" : "projects"); tabs.querySelector(`#tab-${S.tab}`).focus(); }
  }
  const paneP = h("section.mc-pane#pane-projects", { role: "tabpanel", "aria-labelledby": "tab-projects" });
  const paneA = h("section.mc-pane#pane-apps", { role: "tabpanel", "aria-labelledby": "tab-apps" });
  const status = h("footer.statusbar", { role: "contentinfo" });
  root.append(h("div.mc", tabs, paneP, paneA), status);

  function setTab(id) {
    S.tab = id;
    for (const b of tabs.children) { const on = b.id === "tab-" + id; b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1; }
    paneP.hidden = id !== "projects"; paneA.hidden = id !== "apps";
    const u = new URL(location.href);
    if (id === "apps") u.searchParams.set("tab", "apps"); else u.searchParams.delete("tab");
    history.replaceState(null, "", u.pathname + u.search);
    if (id === "apps" && !S.apps && !S.aerr && !S.aloading) loadApps();
    paintStatus();
  }

  // ---- Projects pane ----------------------------------------------------------------------------------------------
  const subBtn = (id, label) => h("button", { type: "button", role: "tab", "aria-selected": "false", on: { click: () => setSub(id) } }, label);
  const subMine = subBtn("mine", t("mc.sub_mine"));
  const subRecv = subBtn("received", t("mc.sub_received"));
  const recvCount = h("span.n");
  subRecv.append(" ", recvCount);
  const subs = h("div.mc-subs", h("div.seg.mc-seg", { role: "tablist", "aria-label": t("mc.tab_projects"), "data-tour": "subtabs" }, subMine, subRecv));

  const B = {};
  const tb = (id, ic, label, run, extra = {}) => (B[id] = h("button.tbtn", { type: "button", on: { click: run }, ...extra }, icon(ic), h("span", label)));
  const toolbar = h("div.toolbar.mc-tools", { role: "toolbar", "aria-label": t("mc.toolbar"), "data-tour": "toolbar" },
    tb("new", "plus", t("act.new_project"), () => newProject(), { class: "strong" }), h("span.tb-sep"),
    tb("rename", "rename", t("act.rename"), () => renameProject(selected())),
    tb("dup", "copy", t("act.duplicate"), () => duplicateProject(selected())),
    tb("send", "send", t("act.send"), () => sendProject(selected()), { title: t("act.send_hint") }),
    tb("import", "import", t("act.import"), () => importProject(), { title: t("act.import_hint") }), h("span.tb-sep"),
    tb("snap", "camera", t("act.snapshot"), () => snapshotProject(selected())),
    tb("revert", "revert", t("act.revert"), () => revertProject(selected())), h("span.tb-sep"),
    tb("del", "trash", t("act.delete"), () => deleteProject(selected())),
    tb("accept", "check", t("act.accept"), () => acceptProject(selected()), { class: "accept" }));
  toolbar.addEventListener("keydown", (e) => {
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
    const list = [...toolbar.querySelectorAll("button:not(:disabled):not([hidden])")];
    const i = list.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    const j = e.key === "Home" ? 0 : e.key === "End" ? list.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + list.length) % list.length;
    list[j].focus();
  });

  // filters
  const fSearch = h("input.field.f-search", { type: "search", placeholder: t("filter.search_ph"), "aria-label": t("filter.search"), autocomplete: "off", spellcheck: false });
  fSearch.addEventListener("input", debounce(() => { S.f.q = fSearch.value; paintList(); }, 120));
  const sizeTotal = h("span.f-count");
  const sizeRows = SIZES.map((s) => {
    const cb = h("input.bb-check", { type: "checkbox", id: "f-" + s.id });
    cb.addEventListener("change", () => { if (cb.checked) S.f.sizes.add(s.id); else S.f.sizes.delete(s.id); paintList(); });
    const n = h("span.f-count");
    return { s, cb, n, row: h("div.f-opt", cb, h("label", { for: "f-" + s.id }, t(s.key)), n) };
  });
  const dateSyncs = [];
  const dateGroup = (which, labelKey) => {
    const st = S.f[which];
    const sel = h("select.field.f-preset", { "aria-label": t(labelKey) }, PRESETS.map(([v, k]) => h("option", { value: v }, t(k))));
    const from = h("input.field.date-in", { type: "date", "aria-label": t(labelKey) + " — " + t("filter.from") });
    const to = h("input.field.date-in", { type: "date", "aria-label": t(labelKey) + " — " + t("filter.to") });
    // The dates always show the range in force (for "All days": the oldest date in the list up to today) and can be
    // edited only once "Custom range" is chosen, as in the reference.
    const sync = () => {
      sel.value = st.preset;
      const custom = st.preset === "custom";
      from.disabled = to.disabled = !custom;
      if (custom) { from.value = st.from; to.value = st.to; return; }
      const now = new Date();
      let start = dayStart(now);
      if (st.preset === "all") {
        const secs = (S.projects || []).map((p) => (which === "pub" ? p.published && p.published.at : p.modified)).filter(Boolean);
        if (secs.length) start = dayStart(new Date(Math.min(...secs) * 1000));
      } else if (st.preset !== "today") start.setDate(start.getDate() - (Number(st.preset) - 1));
      from.value = isoDay(start); to.value = isoDay(now);
    };
    dateSyncs.push(sync);
    sel.addEventListener("change", () => {
      st.preset = sel.value;
      if (st.preset === "custom") { st.from = from.value; st.to = to.value; sync(); from.focus(); } else sync();
      paintList();
    });
    for (const inp of [from, to]) inp.addEventListener("change", () => { st.preset = "custom"; st.from = from.value; st.to = to.value; sync(); paintList(); });
    sync();
    return h("div.f-group", h("div.f-head", t(labelKey)), sel,
      h("div.f-date", h("span", t("filter.from")), from), h("div.f-date", h("span", t("filter.to")), to));
  };
  const clearBtn = h("button.btn.sm.ghost.f-clear", { type: "button", on: { click: () => resetFilters() } }, t("filter.clear"));
  const filtersToggle = h("button.ibtn.sm", { type: "button", on: { click: () => { setFilters(!S.filtersOpen); prefs.set("pbquant.filters", S.filtersOpen ? "open" : "closed"); } } });
  const filtersBody = h("div.f-body",
    h("div.f-group", h("label.f-head", { for: "f-search" }, t("filter.search")), h("div.f-searchbox", Object.assign(fSearch, { id: "f-search" }), icon("search"))),
    h("div.f-group", h("div.f-head", t("filter.size"), sizeTotal), sizeRows.map((r) => r.row)),
    dateGroup("mod", "filter.modified"),
    dateGroup("pub", "filter.published"),
    clearBtn);
  const filters = h("aside.filters", { "aria-label": t("filter.title"), "data-tour": "filters" },
    h("div.f-title", h("span", t("filter.title")), filtersToggle), filtersBody);
  function setFilters(open) {
    S.filtersOpen = open;
    filters.classList.toggle("closed", !open); filtersBody.hidden = !open;
    swap(filtersToggle, icon(open ? "left2" : "right2"));
    filtersToggle.setAttribute("aria-label", open ? t("filter.hide") : t("filter.show"));
    filtersToggle.setAttribute("aria-expanded", String(open));
    filtersToggle.title = filtersToggle.getAttribute("aria-label");
  }
  function resetFilters() {
    S.f.q = ""; fSearch.value = ""; S.f.sizes.clear(); sizeRows.forEach((r) => (r.cb.checked = false));
    for (const w of ["mod", "pub"]) Object.assign(S.f[w], { preset: "all", from: "", to: "" });
    filtersBody.querySelectorAll(".f-preset").forEach((s) => { s.value = "all"; s.dispatchEvent(new Event("change")); });
    paintList();
  }

  // banner + list
  const banner = h("div.banner", { role: "note", "data-tour": "banner" }, h("span.banner-ico", { "aria-hidden": "true" }, "!"),
    h("span.banner-text", t("banner.lead"), " ", h("a.link", { href: SHELL + "/help/examples", target: "_blank", rel: "noopener", title: t("banner.sub"), on: { click: (e) => { e.preventDefault(); openWindow("/pbquant/help/examples"); } } }, t("banner.link"))),
    h("span.tb-spacer"),
    h("button.banner-ok", { type: "button", on: { click: () => { prefs.set("pbquant.banner", "hidden"); banner.hidden = true; } } }, t("banner.dismiss")));
  banner.hidden = prefs.get("pbquant.banner") === "hidden";
  const listBox = h("div.list-box", { "data-tour": "list" });
  const main = h("div.mc-main", banner, listBox);

  // details
  const detailsToggle = h("button.d-toggle", { type: "button", on: { click: () => { setDetails(!S.detailsOpen); prefs.set("pbquant.details_panel", S.detailsOpen ? "open" : "closed"); } } });
  const detailsBody = h("div.d-body");
  const details = h("aside.details", { "aria-label": t("details.title"), "data-tour": "details" },
    h("div.d-title", detailsToggle), detailsBody);
  function setDetails(open) {
    S.detailsOpen = open;
    details.classList.toggle("closed", !open); detailsBody.hidden = !open;
    swap(detailsToggle, icon(open ? "right2" : "left2"), h("span.d-label", t("details.title")));
    detailsToggle.setAttribute("aria-label", open ? t("details.hide") : t("details.show"));
    detailsToggle.setAttribute("aria-expanded", String(open));
    detailsToggle.title = detailsToggle.getAttribute("aria-label");
    if (open) paintDetails();
  }
  paneP.append(subs, toolbar, h("div.mc-body", filters, main, details));

  // ---- data ---------------------------------------------------------------------------------------------------------
  const byId = (id) => (S.projects || []).find((p) => p.id === id) || null;
  const selected = () => byId(S.sel);
  const inSub = (p) => (S.sub === "received" ? !!p.received : !p.received);

  async function loadProjects(selectId) {
    S.ploading = true;
    if (!S.projects) paintList();
    try {
      const r = await api("/pbquant/api/projects");
      S.projects = Array.isArray(r && r.projects) ? r.projects : [];
      S.dir = (r && r.dir) || "";
      S.perr = null;
    } catch (e) { S.perr = e; if (S.projects) toast(e.message, "err", 8000); }
    S.ploading = false;
    S.snaps.clear();
    if (selectId !== undefined) S.sel = selectId;
    if (S.sel && !byId(S.sel)) S.sel = null;
    paintAll();
  }
  async function loadApps(selectId) {
    S.aloading = true;
    try { const r = await api("/pbquant/api/apps"); S.apps = Array.isArray(r && r.apps) ? r.apps : []; S.aerr = null; }
    catch (e) { S.aerr = e; if (S.apps) toast(e.message, "err", 8000); }
    S.aloading = false;
    if (selectId !== undefined) S.appSel = selectId;
    if (S.appSel && !(S.apps || []).some((a) => a.id === S.appSel)) S.appSel = null;
    paintApps(); paintStatus();
    if (S.tab === "projects") paintDetails();
  }
  async function loadExamples() {
    if (S.examples) return S.examples;
    try { const r = await api("/pbquant/api/examples"); S.examples = (r && r.examples) || []; } catch { S.examples = []; }
    return S.examples;
  }

  // ---- filtering and sorting ----------------------------------------------------------------------------------------
  function inRange(sec, st) {
    if (st.preset === "all") return true;
    if (!sec) return false;
    const d = new Date(sec * 1000);
    if (st.preset === "custom") {
      if (st.from && d < new Date(st.from + "T00:00:00")) return false;
      if (st.to && d > new Date(st.to + "T23:59:59.999")) return false;
      return true;
    }
    const start = dayStart(new Date()); if (st.preset !== "today") start.setDate(start.getDate() - (Number(st.preset) - 1));
    return d >= start;
  }
  function baseRows() {
    const q = fold(S.f.q.trim());
    return (S.projects || []).filter((p) => inSub(p)
      && (!q || fold(p.name || p.id).includes(q))
      && inRange(p.modified, S.f.mod)
      && inRange(p.published && p.published.at, S.f.pub));
  }
  function rows() {
    let list = baseRows();
    if (S.f.sizes.size) list = list.filter((p) => SIZES.some((s) => S.f.sizes.has(s.id) && s.test(p.bytes || 0)));
    const { key, dir } = S.sort;
    const val = (p) => (key === "name" ? fold(p.name || p.id) : key === "size" ? p.bytes || 0 : p.modified || 0);
    return list.sort((a, b) => { const x = val(a), y = val(b); return (x < y ? -1 : x > y ? 1 : 0) * dir || fold(a.id).localeCompare(fold(b.id)); });
  }

  // ---- painting -----------------------------------------------------------------------------------------------------
  function paintAll() { paintSubs(); dateSyncs.forEach((f) => f()); paintList(); paintStatus(); }
  function paintSubs() {
    subMine.setAttribute("aria-selected", String(S.sub === "mine"));
    subRecv.setAttribute("aria-selected", String(S.sub === "received"));
    const n = (S.projects || []).filter((p) => p.received).length;
    recvCount.textContent = n ? `(${fmtNum(n)})` : "";
  }
  function setSub(id) {
    if (S.sub === id) return;
    S.sub = id;
    const cur = selected();
    if (cur && !inSub(cur)) S.sel = null;
    paintAll();
  }
  function paintToolbar() {
    const p = selected();
    const has = !!p;
    B.rename.disabled = !has; B.dup.disabled = !has; B.send.disabled = !has; B.snap.disabled = !has; B.del.disabled = !has;
    B.revert.disabled = !has || !(p.snapshots > 0);
    B.revert.title = has && !(p.snapshots > 0) ? t("act.revert_none") : "";
    B.accept.hidden = S.sub !== "received";
    B.accept.disabled = !(p && p.received);
    const off = !S.projects;
    B.new.disabled = off; B.import.disabled = off;
  }
  function paintFilterCounts() {
    const base = baseRows();
    sizeTotal.textContent = fmtNum(base.length);
    for (const r of sizeRows) r.n.textContent = fmtNum(base.filter((p) => r.s.test(p.bytes || 0)).length);
    const active = S.f.q || S.f.sizes.size || S.f.mod.preset !== "all" || S.f.pub.preset !== "all";
    clearBtn.hidden = !active;
  }

  let tbody = null;
  function paintList() {
    paintToolbar();
    paintFilterCounts();
    if (!S.projects) {
      swap(listBox, S.perr ? errorBox(S.perr, () => loadProjects()) : loading());
      paintDetails();
      return;
    }
    const list = rows();
    const th = (key, label, cls) => {
      const sorted = S.sort.key === key;
      return h("th", { class: cls || null, scope: "col", "aria-sort": sorted ? (S.sort.dir < 0 ? "descending" : "ascending") : "none" },
        h("button.th-btn", { type: "button", on: { click: () => { S.sort = { key, dir: sorted ? -S.sort.dir : key === "name" ? 1 : -1 }; paintList(); } } }, label));
    };
    tbody = h("tbody");
    const table = h("table.grid.plist", { role: "grid", "aria-label": S.sub === "received" ? t("mc.sub_received") : t("mc.sub_mine"), "aria-rowcount": String(list.length + 1) },
      h("colgroup", h("col"), h("col.c-size"), h("col.c-when")),
      h("thead", h("tr", th("name", t("col.name")), th("size", t("col.size"), "n"), th("modified", t("col.modified"), "n"))),
      tbody);
    if (S.sel && !list.some((p) => p.id === S.sel)) { /* keep the selection (details) even when filtered out */ }
    list.forEach((p) => {
      const on = p.id === S.sel;
      const tr = h("tr", { "aria-selected": String(on), class: on ? "sel" : null, tabindex: on ? "0" : "-1", dataset: { id: p.id },
        on: { click: () => select(p.id), dblclick: () => openProject(p) } },
        h("td.c-name", h("div.cell-name", trunc(p.name || p.id),
          p.published ? h("span.tag", { title: t("tag.published_hint") }, t("tag.app")) : null,
          null)),
        h("td.n", fmtBytes(p.bytes)),
        h("td.n.c-when", { title: fmtFull(p.modified) }, fmtWhen(p.modified)));
      tbody.append(tr);
    });
    if (!S.sel || !list.some((p) => p.id === S.sel)) { const f = tbody.firstElementChild; if (f) f.tabIndex = 0; }
    tbody.addEventListener("keydown", listKeys);
    const wrap = h("div.table-wrap", table);
    if (!list.length) {
      const total = (S.projects || []).filter(inSub).length;
      wrap.append(total
        ? stateBox("empty", t("mc.empty_filtered"))
        : S.sub === "received"
          ? stateBox("empty", t("mc.empty_received"))
          : h("div.state.state-empty", h("span", t("mc.empty_mine")), " ",
              h("button.btn.sm", { type: "button", on: { click: () => newProject() } }, icon("plus"), t("act.new_project")), " ",
              h("button.btn.sm", { type: "button", on: { click: () => openWindow("/pbquant/help/examples") } }, icon("book"), t("mc.examples_link"))));
    }
    swap(listBox, wrap);
    paintDetails();
  }
  function listKeys(e) {
    const trs = [...tbody.children];
    if (!trs.length) return;
    let i = trs.findIndex((r) => r.dataset.id === S.sel);
    const go = (j) => { j = Math.max(0, Math.min(trs.length - 1, j)); select(trs[j].dataset.id, true); };
    const p = selected();
    switch (e.key) {
      case "ArrowDown": e.preventDefault(); go(i < 0 ? 0 : i + 1); break;
      case "ArrowUp": e.preventDefault(); go(i < 0 ? 0 : i - 1); break;
      case "Home": e.preventDefault(); go(0); break;
      case "End": e.preventDefault(); go(trs.length - 1); break;
      case "PageDown": e.preventDefault(); go(i + 10); break;
      case "PageUp": e.preventDefault(); go(i - 10); break;
      case "Enter": if (p) { e.preventDefault(); openProject(p); } break;
      case "F2": if (p) { e.preventDefault(); renameProject(p); } break;
      case "Delete": if (p) { e.preventDefault(); deleteProject(p); } break;
      case " ": e.preventDefault(); if (i < 0) go(0); break;
    }
  }
  function select(id, focus) {
    S.sel = id;
    if (tbody) for (const tr of tbody.children) {
      const on = tr.dataset.id === id;
      tr.classList.toggle("sel", on); tr.setAttribute("aria-selected", String(on)); tr.tabIndex = on ? 0 : -1;
      if (on && focus) { tr.focus(); tr.scrollIntoView({ block: "nearest" }); }
    }
    paintToolbar();
    paintDetails();
  }
  function paintStatus() {
    const n = (S.projects || []).filter((p) => !p.received).length;
    const r = (S.projects || []).filter((p) => p.received).length;
    swap(status,
      h("span.sb-dir", S.dir ? [h("span.sb-cap", t("status.folder")), " ", trunc(S.dir)] : ""),
      h("span.sb-counts", S.projects ? t("status.counts", { n: fmtNum(n), r: fmtNum(r), a: S.apps ? fmtNum(S.apps.length) : "–" }) : ""));
  }

  // ---- details pane -------------------------------------------------------------------------------------------------
  let detailsToken = 0;
  function paintDetails() {
    if (!S.detailsOpen || S.tab !== "projects") return;
    const p = selected();
    if (!p) {
      swap(detailsBody, h("p.d-empty", S.projects && !S.projects.length ? t("details.none_yet") : t("details.pick")));
      return;
    }
    const my = ++detailsToken;
    const kv = (k, v) => h("div.kv", h("dt", k), h("dd", v));
    const app = p.published && (S.apps || []).find((a) => a.id === p.published.app_id);
    const originEl = h("span", p.origin && p.origin.example ? p.origin.example : "—");
    const snapBox = h("div.d-snaps", loading());
    swap(detailsBody,
      h("h2.d-name", trunc(p.name || p.id)),
      h("div.d-actions",
        h("button.btn.primary", { type: "button", on: { click: () => openProject(p) } }, icon("external"), t("act.open")),
        p.received ? h("button.btn", { type: "button", on: { click: () => acceptProject(p) } }, icon("check"), t("act.accept")) : null),
      p.received ? h("p.d-note", t("details.received_note")) : null,
      h("dl.d-kv",
        kv(t("details.files"), fmtNum(p.files || 0)),
        kv(t("details.size"), fmtBytes(p.bytes)),
        kv(t("details.created"), h("span", { title: fmtFull(p.created) }, fmtDate(p.created))),
        kv(t("details.modified"), h("span", { title: fmtFull(p.modified) }, fmtWhen(p.modified))),
        kv(t("details.main"), p.main ? trunc(p.main) : t("details.no_notebook")),
        kv(t("details.origin"), originEl)),
      h("h3.d-sect", t("details.app")),
      p.published
        ? h("div.d-app",
            h("div", h("b", trunc(app ? app.title : p.published.app_id))),
            h("div.d-muted", t("details.published_at", { when: fmtWhen(p.published.at) })),
            h("div.d-actions",
              h("button.btn.sm", { type: "button", on: { click: () => openWindow("/pbquant/app/" + encPath(p.published.app_id)) } }, icon("external"), t("act.open_app")),
              h("button.btn.sm", { type: "button", on: { click: () => publishProject(p, app) } }, icon("publish"), t("act.republish")),
              h("button.btn.sm.danger", { type: "button", on: { click: () => unpublishApp(p.published.app_id, app ? app.title : p.id) } }, t("act.unpublish"))))
        : h("div.d-app", h("p.d-muted", t("details.not_published")),
            h("button.btn.sm", { type: "button", disabled: !p.main, title: p.main ? null : t("details.publish_needs_nb"), on: { click: () => publishProject(p) } }, icon("publish"), t("act.publish"))),
      h("h3.d-sect", t("details.snapshots"), h("button.btn.sm.ghost", { type: "button", on: { click: () => snapshotProject(p) } }, icon("camera"), t("act.snapshot_short"))),
      snapBox);
    if (p.origin && p.origin.example) loadExamples().then((ex) => {
      const e = ex.find((x) => x.id === p.origin.example);
      if (e && my === detailsToken) swap(originEl, h("a.link", { href: SHELL + "/help/examples?id=" + encodeURIComponent(e.id), target: "_blank", rel: "noopener" }, L(e.title)));
    });
    loadSnaps(p.id).then((list) => {
      if (my !== detailsToken) return;
      if (list instanceof Error) { swap(snapBox, errorBox(list, () => { S.snaps.delete(p.id); paintDetails(); })); return; }
      if (!list.length) { swap(snapBox, h("p.d-muted", t("details.no_snapshots"))); return; }
      swap(snapBox, h("ul.snap-list", [...list].sort((a, b) => (b.at || 0) - (a.at || 0)).map((s) => h("li",
        h("div.snap-main", trunc(s.label || s.id), h("span.d-muted", fmtWhen(s.at) + " · " + fmtBytes(s.bytes))),
        h("button.btn.sm.ghost", { type: "button", title: t("act.revert_to", { label: s.label || s.id }), on: { click: () => revertProject(p, s.id) } }, icon("revert"), t("act.revert_short"))))));
    });
  }
  async function loadSnaps(id) {
    if (S.snaps.has(id)) return S.snaps.get(id);
    try {
      const r = await api("/pbquant/api/projects/snapshots?id=" + encodeURIComponent(id));
      const list = (r && r.snapshots) || [];
      S.snaps.set(id, list);
      return list;
    } catch (e) { return e; }
  }

  // ---- actions ------------------------------------------------------------------------------------------------------
  function openProject(p) { if (p) openWindow("/pbquant/project/" + encPath(p.id)); }
  const nameInput = (value, placeholder) => h("input.field.lg.wide", { type: "text", value: value || "", placeholder: placeholder || "", maxlength: "80", autocomplete: "off", spellcheck: false });
  const checkName = (inp, allowEmpty) => {
    const v = inp.value;
    if (allowEmpty && !v.trim()) return;
    const msg = validName(v);
    if (msg) { inp.focus(); throw new Error(msg); }
  };

  async function newProject() {
    const inp = nameInput("", t("dlg.new_ph"));
    const r = await dialog({ title: t("dlg.new_title"), body: [fieldRow(t("dlg.name"), inp, t("dlg.name_hint")), h("p.hint", t("dlg.new_text"))],
      actions: [{ label: t("act.create"), kind: "primary", run: async () => { checkName(inp); return api("/pbquant/api/projects/new", { method: "POST", body: { name: inp.value } }); } }] });
    if (!r) return;
    toast(t("toast.created", { name: r.project.name || r.project.id }));
    setSub("mine");
    await loadProjects(r.project.id);
    focusSel();
  }
  async function renameProject(p) {
    if (!p) return;
    const inp = nameInput(p.name || p.id);
    const r = await dialog({ title: t("dlg.rename_title"), body: [fieldRow(t("dlg.new_name"), inp, t("dlg.name_hint")), p.published ? h("p.hint", t("dlg.rename_app")) : null],
      actions: [{ label: t("act.rename"), kind: "primary", run: async () => { checkName(inp); if (inp.value === p.id) return null; return api("/pbquant/api/projects/rename", { method: "POST", body: { id: p.id, name: inp.value } }); } }] });
    if (!r || r === true) return;
    toast(t("toast.renamed", { name: r.project.name || r.project.id }));
    await loadProjects(r.project.id);
    focusSel();
  }
  async function duplicateProject(p) {
    if (!p) return;
    const inp = nameInput("", t("dlg.dup_ph", { name: p.id }));
    const r = await dialog({ title: t("dlg.dup_title", { name: p.name || p.id }), body: [fieldRow(t("dlg.new_name"), inp, t("dlg.dup_hint"))],
      actions: [{ label: t("act.duplicate"), kind: "primary", run: async () => { checkName(inp, true); const body = { id: p.id }; if (inp.value.trim()) body.name = inp.value; return api("/pbquant/api/projects/duplicate", { method: "POST", body }); } }] });
    if (!r) return;
    toast(t("toast.duplicated", { name: r.project.name || r.project.id }));
    await loadProjects(r.project.id);
    focusSel();
  }
  async function sendProject(p) { await sendDlg(p, B.send); }
  async function importProject() {
    const inp = h("input.field.lg.wide.mono", { type: "text", placeholder: t("dlg.import_ph"), autocomplete: "off", spellcheck: false });
    const r = await dialog({ title: t("dlg.import_title"), wide: true, body: [h("p", t("dlg.import_text")), fieldRow(t("dlg.import_path"), inp, t("dlg.import_hint"))],
      actions: [{ label: t("act.import"), kind: "primary", run: async () => {
        const v = inp.value.trim().replace(/^"(.*)"$/, "$1");
        if (!v) { inp.focus(); throw new Error(t("dlg.import_empty")); }
        return api("/pbquant/api/projects/import", { method: "POST", body: { path: v } });
      } }] });
    if (!r) return;
    toast(t("toast.imported", { name: r.project.name || r.project.id }));
    S.sub = r.project.received ? "received" : "mine";
    if (S.tab !== "projects") setTab("projects");
    await loadProjects(r.project.id);
    focusSel();
  }
  async function snapshotProject(p) {
    if (await snapshotDlg(p)) await loadProjects(p.id);
  }
  async function revertProject(p, snapId) {
    if (!p) return;
    const list = await loadSnaps(p.id);
    if (list instanceof Error) { toast(list.message, "err"); return; }
    if (await revertDlg(p, { snapId, list })) await loadProjects(p.id);
  }
  async function deleteProject(p) {
    if (!p) return;
    const r = await dialog({ title: t("dlg.delete_title"),
      body: [h("p", t("dlg.delete_text", { name: p.name || p.id })), h("p.hint", t("dlg.delete_hint")),
        p.published ? h("p.hint.warn", t("dlg.delete_app")) : null],
      actions: [{ label: t("act.delete"), kind: "danger", run: () => api("/pbquant/api/projects/delete", { method: "POST", body: { id: p.id, confirm: true } }) }] });
    if (!r) return;
    toast(r.trash ? t("toast.deleted_to", { path: r.trash }) : t("toast.deleted"), "ok", 9000);
    await loadProjects(null);
    focusList();
  }
  async function acceptProject(p) {
    if (!p) return;
    try {
      const r = await api("/pbquant/api/projects/accept", { method: "POST", body: { id: p.id } });
      toast(t("toast.accepted", { name: r.project.name || r.project.id }));
      S.sub = "mine";
      await loadProjects(r.project.id);
      focusSel();
    } catch (e) { toast(e.message, "err", 8000); }
  }
  async function publishProject(p, app) {
    const r = await publishDlg(p, app);
    if (r) await Promise.all([loadProjects(p.id), loadApps(r.app.id)]);
  }
  async function republishApp(a) {
    try {
      const body = { project: a.project, title: a.title, description: a.description || "" };
      if (a.notebook) body.notebook = a.notebook;
      const r = await busyCall(A.republish, () => api("/pbquant/api/apps/publish", { method: "POST", body }));
      toast(t("toast.republished", { title: r.app.title }));
      await Promise.all([loadApps(r.app.id), loadProjects()]);
    } catch (e) { toast(e.message, "err", 8000); }
  }
  async function unpublishApp(id, title) {
    const ok = await confirmDlg({ title: t("dlg.unpublish_title"), text: [t("dlg.unpublish_text", { title }), t("dlg.unpublish_hint")], ok: t("act.unpublish"), kind: "danger" });
    if (!ok) return;
    try {
      await api("/pbquant/api/apps/unpublish", { method: "POST", body: { id, confirm: true } });
      toast(t("toast.unpublished", { title }));
      await Promise.all([loadApps(null), loadProjects()]);
    } catch (e) { toast(e.message, "err", 8000); }
  }
  async function busyCall(btn, fn) {
    if (btn) btn.classList.add("busy");
    try { return await fn(); } finally { if (btn) btn.classList.remove("busy"); }
  }
  function focusSel() { requestAnimationFrame(() => { const tr = tbody && tbody.querySelector("tr.sel"); if (tr) { tr.focus(); tr.scrollIntoView({ block: "nearest" }); } }); }
  function focusList() { requestAnimationFrame(() => { const tr = tbody && tbody.querySelector('tr[tabindex="0"]'); (tr || B.new).focus(); }); }

  // ---- Apps pane ----------------------------------------------------------------------------------------------------
  const A = {};
  const atb = (id, ic, label, run, extra = {}) => (A[id] = h("button.tbtn", { type: "button", on: { click: run }, ...extra }, icon(ic), h("span", label)));
  const appSel = () => (S.apps || []).find((a) => a.id === S.appSel) || null;
  const appTools = h("div.toolbar.mc-tools", { role: "toolbar", "aria-label": t("mc.apps_toolbar") },
    atb("open", "external", t("act.open_app"), () => { const a = appSel(); if (a) openWindow("/pbquant/app/" + encPath(a.id)); }, { class: "strong" }), h("span.tb-sep"),
    atb("republish", "publish", t("act.republish"), () => { const a = appSel(); if (a) republishApp(a); }, { title: t("act.republish_hint") }),
    atb("unpublish", "x", t("act.unpublish"), () => { const a = appSel(); if (a) unpublishApp(a.id, a.title); }),
    atb("project", "folder", t("act.open_project"), () => { const a = appSel(); if (a) openWindow("/pbquant/project/" + encPath(a.project)); }), h("span.tb-sep"),
    atb("refresh", "refresh", t("act.refresh"), () => loadApps()));
  const appsBox = h("div.list-box");
  const appInfo = h("div.d-body");
  paneA.append(h("div.mc-subs.apps-intro", h("p", t("apps.intro"))), appTools, h("div.mc-body.apps-body", h("div.mc-main", appsBox), h("aside.details.apps-details", { "aria-label": t("details.title") }, h("div.d-title", h("span.d-label", t("details.title"))), appInfo)));
  let abody = null;
  function paintApps() {
    const a0 = appSel();
    A.open.disabled = A.republish.disabled = A.unpublish.disabled = A.project.disabled = !a0;
    if (!S.apps) { swap(appsBox, S.aerr ? errorBox(S.aerr, () => loadApps()) : loading()); paintAppInfo(); return; }
    const list = [...S.apps].sort((x, y) => (y.published_at || 0) - (x.published_at || 0));
    abody = h("tbody");
    for (const a of list) {
      const on = a.id === S.appSel;
      abody.append(h("tr", { "aria-selected": String(on), class: on ? "sel" : null, tabindex: on ? "0" : "-1", dataset: { id: a.id },
        on: { click: () => selectApp(a.id), dblclick: () => openWindow("/pbquant/app/" + encPath(a.id)) } },
        h("td", trunc(a.title || a.id)), h("td", trunc(a.project || "")), h("td", trunc(a.notebook || "")),
        h("td.n.c-when", { title: fmtFull(a.published_at) }, fmtWhen(a.published_at))));
    }
    if (!a0 && abody.firstElementChild) abody.firstElementChild.tabIndex = 0;
    abody.addEventListener("keydown", (e) => {
      const trs = [...abody.children]; if (!trs.length) return;
      const i = trs.findIndex((r) => r.dataset.id === S.appSel);
      const go = (j) => selectApp(trs[Math.max(0, Math.min(trs.length - 1, j))].dataset.id, true);
      if (e.key === "ArrowDown") { e.preventDefault(); go(i + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); go(i < 0 ? 0 : i - 1); }
      else if (e.key === "Home") { e.preventDefault(); go(0); }
      else if (e.key === "End") { e.preventDefault(); go(trs.length - 1); }
      else if (e.key === "Enter" && appSel()) { e.preventDefault(); openWindow("/pbquant/app/" + encPath(appSel().id)); }
      else if (e.key === "Delete" && appSel()) { e.preventDefault(); unpublishApp(appSel().id, appSel().title); }
    });
    const wrap = h("div.table-wrap", h("table.grid.alist", { role: "grid", "aria-label": t("mc.tab_apps") },
      h("colgroup", h("col"), h("col.c-proj"), h("col.c-nb"), h("col.c-when")),
      h("thead", h("tr", h("th", { scope: "col" }, t("col.title")), h("th", { scope: "col" }, t("col.project")), h("th", { scope: "col" }, t("col.notebook")), h("th.n", { scope: "col" }, t("col.published")))),
      abody));
    if (!list.length) wrap.append(stateBox("empty", t("apps.empty")));
    swap(appsBox, wrap);
    paintAppInfo();
  }
  function selectApp(id, focus) {
    S.appSel = id;
    if (abody) for (const tr of abody.children) {
      const on = tr.dataset.id === id;
      tr.classList.toggle("sel", on); tr.setAttribute("aria-selected", String(on)); tr.tabIndex = on ? 0 : -1;
      if (on && focus) { tr.focus(); tr.scrollIntoView({ block: "nearest" }); }
    }
    const a = appSel();
    A.open.disabled = A.republish.disabled = A.unpublish.disabled = A.project.disabled = !a;
    paintAppInfo();
  }
  function paintAppInfo() {
    const a = appSel();
    if (!a) { swap(appInfo, h("p.d-empty", t("apps.pick")), h("div.d-tip", icon("info"), h("p", t("apps.launchpad")))); return; }
    const proj = byId(a.project);
    swap(appInfo,
      h("h2.d-name", trunc(a.title || a.id)),
      h("div.d-actions", h("button.btn.primary", { type: "button", on: { click: () => openWindow("/pbquant/app/" + encPath(a.id)) } }, icon("external"), t("act.open_app"))),
      a.description ? h("p.d-desc", a.description) : h("p.d-muted", t("apps.no_desc")),
      h("dl.d-kv",
        h("div.kv", h("dt", t("col.project")), h("dd", proj ? trunc(a.project) : h("span", { title: t("apps.project_gone") }, a.project + " ⚠"))),
        h("div.kv", h("dt", t("col.notebook")), h("dd", trunc(a.notebook || "—"))),
        h("div.kv", h("dt", t("col.published")), h("dd", { title: fmtFull(a.published_at) }, fmtWhen(a.published_at))),
        h("div.kv", h("dt", t("apps.id")), h("dd.mono", trunc(a.id)))),
      h("div.d-tip", icon("info"), h("p", t("apps.launchpad"))));
  }

  // ---- tour ---------------------------------------------------------------------------------------------------------
  function tourSteps() {
    const ensure = (tab) => () => { if (S.tab !== tab) setTab(tab); };
    return [
      { sel: '[data-tour="topbar"] .tb-title', title: t("tour.s1_t"), text: t("tour.s1"), before: ensure("projects") },
      { sel: '[data-tour="kernels"]', title: t("tour.s2_t"), text: t("tour.s2") },
      { sel: '[data-tour="tabs"]', title: t("tour.s3_t"), text: t("tour.s3") },
      { sel: '[data-tour="toolbar"]', title: t("tour.s4_t"), text: t("tour.s4"), before: ensure("projects") },
      { sel: '[data-tour="filters"]', title: t("tour.s5_t"), text: t("tour.s5"), before: () => { ensure("projects")(); if (!S.filtersOpen) setFilters(true); } },
      { sel: '[data-tour="list"]', title: t("tour.s6_t"), text: t("tour.s6") },
      { sel: '[data-tour="details"]', title: t("tour.s7_t"), text: t("tour.s7"), before: () => { if (!S.detailsOpen) setDetails(true); } },
      { sel: '[data-tour="help"]', title: t("tour.s8_t"), text: t("tour.s8") },
    ];
  }

  // ---- start --------------------------------------------------------------------------------------------------------
  setFilters(S.filtersOpen);
  setDetails(S.detailsOpen);
  const first = Promise.all([loadProjects(), loadApps()]);
  setTab(S.tab);
  paintSubs();
  paintList();
  paintApps();
  await first;
  return { dispose: () => kw.dispose() };
}
