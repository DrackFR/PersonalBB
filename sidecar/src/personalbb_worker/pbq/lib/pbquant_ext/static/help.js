// Help Center (/pbquant/help…): home, section and article pages, the pql data reference, search, and the Examples
// catalogue (examples.js). Texts live in help.json ([pt, en] pairs); the data reference reads /pbquant/pql/catalog.json.
import { h, icon, t, L, api, swap, fold, debounce, trunc, openWindow, loading, errorBox, stateBox, SHELL, url, fetchJSON } from "./core.js";
import { topBar, settingsButton, tbSep, navigate, navLink } from "./chrome.js";
import { md, mdText, inline } from "./md.js";
import { heroArt } from "./art.js";

const TABS = [["", "help.tab_home"], ["overview", "help.tab_overview"], ["data", "help.tab_data"], ["examples", "help.tab_examples"],
  ["guide", "help.tab_guide"], ["research", "help.tab_research"], ["learn", "help.tab_learn"]];
const ALIAS = { "user-guide": "guide", userguide: "guide", home: "" };

let HELP = null, CATALOG = null, CATALOG_ERR = null, EXAMPLES = null;
export async function helpData() {
  if (!HELP) HELP = await fetchJSON(SHELL + "/static/help.json");
  return HELP;
}
export async function pqlCatalog() {
  if (CATALOG || CATALOG_ERR) return CATALOG;
  try { CATALOG = await api("/pbquant/pql/catalog.json"); }
  catch (e) { CATALOG_ERR = e; }
  return CATALOG;
}
export async function examplesData() {
  if (!EXAMPLES) EXAMPLES = await api("/pbquant/api/examples");
  return EXAMPLES;
}
export const resetExamples = () => { EXAMPLES = null; };

export async function render(root, _page, rest) {
  let sec = rest[0] || "";
  if (sec in ALIAS) sec = ALIAS[sec];
  const qs = new URLSearchParams(location.search);
  const search = h("input.field.hs-input", { type: "search", placeholder: t("help.search_ph"), "aria-label": t("help.search"), autocomplete: "off", spellcheck: false });
  if (sec === "search") search.value = qs.get("q") || "";
  const form = h("form.hs-form", { role: "search", on: { submit: (e) => { e.preventDefault(); const v = search.value.trim(); if (v) navigate("/pbquant/help/search?q=" + encodeURIComponent(v)); } } },
    h("div.hs-box", search, h("button.hs-go", { type: "submit", "aria-label": t("help.search"), title: t("help.search") }, icon("search"))));
  const nav = h("nav.help-nav", { "aria-label": t("page.help") },
    h("ul", TABS.map(([id, key]) => {
      const a = navLink("/pbquant/help" + (id ? "/" + id : ""), t(key), "hn-link");
      if (id === sec) a.setAttribute("aria-current", "page");
      return h("li", a);
    })), form);
  // where the reference has its grey "Explore … ›" pill, we link to what we have: the Management Center
  const mcBtn = h("button.tb-btn.tb-pill", { type: "button", on: { click: () => openWindow("/pbquant/") } }, t("page.mgmt"), h("span.tb-chev", { "aria-hidden": "true" }, "›"));
  const main = h("main.help-main#main", { tabindex: "-1" });
  root.append(topBar(t("page.help"), mcBtn, tbSep(), settingsButton()), nav, main);

  let help;
  try { help = await helpData(); }
  catch (e) { swap(main, errorBox(e, () => render(clearRoot(root), _page, rest))); return; }

  const section = help.sections.find((s) => s.id === sec);
  if (sec === "") { document.title = "PBQuant Desktop - " + t("page.help"); home(main, help); }
  else if (sec === "examples") {
    document.title = t("help.tab_examples") + " - PBQuant Desktop";
    const mod = await import("./examples.js");
    return mod.renderExamples(main);
  }
  else if (sec === "search") { document.title = t("help.search") + " - PBQuant Desktop"; await searchPage(main, help, qs.get("q") || ""); }
  else if (section) {
    const art = rest[1] ? help.articles[rest[1]] : null;
    if (rest[1] && (!art || art.section !== section.id)) { notFound(main); return; }
    document.title = (art ? L(art.title) : L(section.title)) + " - PBQuant Desktop";
    sectionPage(main, help, section, rest[1] || null);
  } else notFound(main);
  return null;
}
const clearRoot = (root) => { while (root.firstChild) root.firstChild.remove(); return root; };
function notFound(main) {
  document.title = t("page.notfound") + " - PBQuant Desktop";
  swap(main, h("div.help-page", h("h1.h-title", t("page.notfound")), h("p", t("page.notfound_text")), h("p", navLink("/pbquant/help", t("help.tab_home")))));
}
const mdLink = (href, kids) => {
  if (href.startsWith("/pbquant/help")) { const a = navLink(href, ""); a.textContent = ""; a.append(...kids); return a; }
  if (href.startsWith("/pbquant/")) return h("a.link", { href: url(href), target: "_blank", rel: "noopener" }, kids);
  return h("a.link", { href: url(href) }, kids);
};
const articlePath = (a, id) => `/pbquant/help/${a.section}/${id}`;
const sectionPath = (s) => `/pbquant/help/${s.id}`;

// ---- home -------------------------------------------------------------------------------------------------------------
function home(main, help) {
  const H = help.home;
  const card = (c) => {
    const s = help.sections.find((x) => x.id === c.section);
    const links = (c.links || []).map((id) => {
      if (id.startsWith("/")) { const [path, label] = [id, c.labels && c.labels[id]]; return h("li", navLink(path, L(label))); }
      const a = help.articles[id];
      return a ? h("li", navLink(articlePath(a, id), L(a.title))) : null;
    });
    const titlePath = c.section === "examples" ? "/pbquant/help/examples" : s ? sectionPath(s) : "/pbquant/help";
    const ul = h("ul.hlinks", links);
    if (c.section === "examples") {
      // the card lists a few live examples, introductory ones first; on failure it simply stays a short card
      examplesData().then((ex) => {
        const all = (ex.examples || []).slice().sort((a, b) => (b.level === "intro" || b.level === "beginner") - (a.level === "intro" || a.level === "beginner"));
        swap(ul, ...all.slice(0, 4).map((e) => h("li", navLink("/pbquant/help/examples?id=" + encodeURIComponent(e.id), L(e.title)))));
      }).catch(() => {});
    }
    return h("section.hcard", { class: c.box ? "boxed" : null },
      h("h2", navLink(titlePath, L(c.title || (s && s.title)), "h2-link")),
      h("p", L(c.text || (s && s.intro))),
      ul,
      c.more !== false ? h("p.more-link", navLink(c.more || titlePath, t("help.see_all") + " ›")) : null);
  };
  const quick = H.quick;
  const term = H.terminal;
  swap(main,
    h("div.hero", heroArt(), h("h1.hero-title", t("help.hero"))),
    h("div.help-home",
      h("div.hgrid", H.cards.map(card)),
      h("div.hgrid", H.cards2.map(card),
        h("section.hcard.boxed.quick", h("h2", L(quick.title)), h("ul.hlinks", quick.links.map((id) => {
          const a = help.articles[id];
          return a ? h("li", navLink(articlePath(a, id), L(a.title))) : null;
        })), h("p.more-link", navLink("/pbquant/help/learn", t("help.see_all") + " ›")))),
      h("section.hcard.boxed.term",
        h("h2", L(term.title)),
        h("div.term-cols",
          h("div", h("p", L(term.lead)), h("ul.dots", term.bullets.map((b) => h("li", inline(L(b), { link: mdLink }))))),
          h("div", md(L(term.side), { link: mdLink }))))));
}

// ---- section and article pages ------------------------------------------------------------------------------------------
function sectionPage(main, help, section, articleId) {
  const ids = section.articles || [];
  const side = h("nav.help-side", { "aria-label": L(section.title) },
    h("div.hs-title", navLink(sectionPath(section), L(section.title), "hs-head")),
    h("ul", ids.map((id) => {
      const a = help.articles[id]; if (!a) return null;
      const link = navLink(articlePath(a, id), L(a.title));
      if (id === articleId) link.setAttribute("aria-current", "page");
      return h("li", link);
    })),
    section.id === "data" ? h("ul.hs-extra", h("li", navLink("/pbquant/help/data#catalog", t("data.reference"), articleId ? "link" : "link current"))) : null);
  const body = h("article.help-article");
  if (articleId) {
    const a = help.articles[articleId];
    const i = ids.indexOf(articleId);
    const prev = i > 0 ? ids[i - 1] : null, next = i >= 0 && i < ids.length - 1 ? ids[i + 1] : null;
    body.append(h("div.crumbs", navLink(sectionPath(section), L(section.title)), " › "),
      h("h1.h-title", L(a.title)), md(L(a.body), { link: mdLink, shift: 1 }),
      h("div.pager",
        prev ? navLink(articlePath(help.articles[prev], prev), "‹ " + L(help.articles[prev].title), "link pg-prev") : h("span"),
        next ? navLink(articlePath(help.articles[next], next), L(help.articles[next].title) + " ›", "link pg-next") : h("span")));
  } else {
    body.append(h("h1.h-title", L(section.title)), h("p.lead", L(section.intro)),
      h("div.acards", ids.map((id) => {
        const a = help.articles[id]; if (!a) return null;
        return h("div.acard", h("h2", navLink(articlePath(a, id), L(a.title), "h2-link")), h("p", L(a.summary)));
      })));
    if (section.id === "research") body.append(researchLinks(help));
    if (section.id === "data") body.append(catalogBlock());
  }
  swap(main, h("div.help-page.with-side", side, body));
  if (location.hash) requestAnimationFrame(() => { const el = document.getElementById(location.hash.slice(1)); if (el) el.scrollIntoView(); });
}
function researchLinks(help) {
  const box = h("section.research-wf", h("h2.h-sub", t("research.by_workflow")), loading());
  examplesData().then((ex) => {
    const rows = (ex.workflows || []).map((w) => {
      const n = (ex.examples || []).filter((e) => e.workflow === w.id).length;
      return h("li", navLink("/pbquant/help/examples?workflow=" + encodeURIComponent(w.id), L(w.label)), h("span.d-muted", " · " + t("research.n_examples", { n })));
    });
    swap(box, h("h2.h-sub", t("research.by_workflow")), h("ul.hlinks", rows));
  }).catch((e) => swap(box, h("h2.h-sub", t("research.by_workflow")), errorBox(e)));
  return box;
}

// ---- pql data reference -------------------------------------------------------------------------------------------
function catalogBlock() {
  const q = new URLSearchParams(location.search).get("q") || "";
  const input = h("input.field.lg.cat-search", { type: "search", value: q, placeholder: t("data.search_ph"), "aria-label": t("data.search"), autocomplete: "off", spellcheck: false });
  const count = h("span.cat-count", { role: "status" });
  const out = h("div.cat-out", loading());
  const box = h("section.catalog#catalog", { "aria-labelledby": "cat-h" },
    h("h2.h-sub#cat-h", t("data.reference")), h("p", t("data.reference_intro")),
    h("div.cat-bar", input, count), out);
  pqlCatalog().then((cat) => {
    if (!cat) {
      swap(out, stateBox(CATALOG_ERR && CATALOG_ERR.status === 404 ? "empty" : "error",
        CATALOG_ERR && CATALOG_ERR.status === 404 ? t("data.missing") : (CATALOG_ERR ? CATALOG_ERR.message : t("data.missing"))));
      return;
    }
    const paint = () => {
      const terms = fold(input.value).split(/\s+/).filter(Boolean);
      const hit = (o) => { const text = fold([o.name, L(o.title), L(o.description), o.category, o.category ? catLabel(cat, o.category) : "", o.signature].join(" ")); return terms.every((w) => text.includes(w)); };
      const items = (cat.items || []).filter(hit), fns = (cat.functions || []).filter(hit), unis = (cat.universes || []).filter(hit);
      count.textContent = t("data.count", { n: items.length + fns.length + unis.length });
      const groups = new Map();
      for (const it of items) { const c = it.category || "—"; if (!groups.has(c)) groups.set(c, []); groups.get(c).push(it); }
      const blocks = [];
      if (items.length) blocks.push(h("h3.cat-h", t("data.items")), ...[...groups.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([c, list]) =>
        h("div.cat-group", h("h4.cat-cat", catLabel(cat, c)), list.map((it) => entry(it, "item")))));
      if (fns.length) blocks.push(h("h3.cat-h", t("data.functions")), fns.map((f) => entry(f, "fn")));
      if (unis.length) blocks.push(h("h3.cat-h", t("data.universes")), unis.map((u) => entry(u, "uni")));
      swap(out, blocks.length ? blocks : stateBox("empty", t("data.none")));
      if (terms.length && items.length + fns.length + unis.length <= 3) out.querySelectorAll("details").forEach((d) => (d.open = true));
    };
    input.addEventListener("input", debounce(paint, 120));
    paint();
  });
  return box;
}
function catLabel(cat, id) {
  const c = (Array.isArray(cat.categories) ? cat.categories : []).find((x) => x && x.id === id);
  return c ? L(c.label) : id;
}
function entry(o, kind) {
  const sig = o.signature || (kind === "item" ? `pq.data.${o.name}(${(o.params || []).map((p) => p.name + "=…").join(", ")})` : o.name);
  return h("details.cat-entry", { id: "pql-" + String(o.name).replace(/[^\w-]/g, "_") },
    h("summary", h("code.cat-name", o.name), h("span.cat-title", L(o.title)), o.kind ? h("span.tag", o.kind === "series" ? t("data.kind_series") : t("data.kind_point")) : null),
    h("div.cat-body",
      o.description ? md(L(o.description)) : null,
      h("div.cat-sig", h("span.cap", t("data.signature")), h("code", sig)),
      (o.params || []).length ? h("table.grid.cat-params", h("thead", h("tr", h("th", t("data.param")), h("th", t("data.default")), h("th", t("data.description")))),
        h("tbody", o.params.map((p) => h("tr", h("td", h("code", p.name)), h("td", h("code", p.default === undefined || p.default === null ? "—" : JSON.stringify(p.default))), h("td", L(p.description)))))) : null,
      o.example ? h("div.cat-ex", h("span.cap", t("data.example")), h("pre.md-code", h("code", o.example))) : null));
}

// ---- search -------------------------------------------------------------------------------------------------------
async function searchPage(main, help, q) {
  const terms = fold(q).split(/\s+/).filter(Boolean);
  swap(main, h("div.help-page", h("h1.h-title", t("search.title", { q })), loading()));
  const page = main.firstChild;
  if (!terms.length) { swap(page, h("h1.h-title", t("help.search")), h("p", t("search.empty_q"))); return; }
  const match = (text) => { const f = fold(text); return terms.every((w) => f.includes(w)); };
  const snippet = (text) => {
    const plain = String(text || "");
    const f = fold(plain);
    const at = Math.max(0, f.indexOf(terms[0]) - 60);
    return (at > 0 ? "…" : "") + plain.slice(at, at + 200).trim() + (plain.length > at + 200 ? "…" : "");
  };
  const arts = Object.entries(help.articles).filter(([, a]) => match(L(a.title) + " " + L(a.summary) + " " + mdText(L(a.body))));
  const [ex, cat] = await Promise.all([examplesData().catch((e) => e), pqlCatalog()]);
  const exList = ex instanceof Error ? null : (ex.examples || []).filter((e) => match([L(e.title), L(e.summary), mdText(L(e.description)), e.asset_class, e.workflow || ""].join(" ")));
  const catList = cat ? [...(cat.items || []), ...(cat.functions || []), ...(cat.universes || [])].filter((o) => match([o.name, L(o.title), L(o.description), o.category || ""].join(" "))) : [];
  const total = arts.length + (exList ? exList.length : 0) + catList.length;
  const blocks = [h("h1.h-title", t("search.title", { q })), h("p.d-muted", { role: "status" }, t("search.count", { n: total }))];
  if (arts.length) blocks.push(h("h2.h-sub", t("search.help")), h("ul.results", arts.map(([id, a]) =>
    h("li", navLink(articlePath(a, id), L(a.title)), h("span.r-sec", " · " + L((help.sections.find((s) => s.id === a.section) || {}).title)), h("p", snippet(L(a.summary) + " " + mdText(L(a.body))))))));
  if (exList && exList.length) blocks.push(h("h2.h-sub", t("search.examples")), h("ul.results", exList.map((e) =>
    h("li", navLink("/pbquant/help/examples?id=" + encodeURIComponent(e.id), L(e.title)), h("p", snippet(L(e.summary) || mdText(L(e.description))))))));
  if (ex instanceof Error) blocks.push(h("h2.h-sub", t("search.examples")), errorBox(ex));
  if (catList.length) blocks.push(h("h2.h-sub", t("search.data")), h("ul.results", catList.map((o) =>
    h("li", navLink("/pbquant/help/data?q=" + encodeURIComponent(o.name) + "#catalog", h("code", o.name)), " ", h("span", L(o.title)), h("p", snippet(L(o.description)))))));
  if (!total) blocks.push(stateBox("empty", t("search.none")));
  swap(page, blocks);
}
