// BI's reader: an item over the right pane, as the feed publishes it (title, lead, authors, date), with its source, licence and link,
// and beside it the industries, companies and series it touches and other items. The text itself stays on the publisher's site.
// Also the AI brief (openBrief): cited, with the numbered sources under it.
import { api, post, qs } from "../api";
import { bilingual, dateTime, t } from "../format";
import { openMenu } from "../menus";
import { settings } from "../state";
import { el, fill } from "../ui";
import { argsOf, obsDate, parseBrief, seriesCmd, type Item, type KD } from "./bi-core";
import {
  aiNow, aiStatus, companyMenu, copy, errLine, http, isSaved, itemMenu, L, lang, load, menuAt, nodeName, openUrl, optName, prefs, seriesMenu, titleNodes, toggleSave, waitLine, type Screen,
} from "./bikit";
import { rowTime } from "./bnef-core";
import { canView } from "./docview";
import { openInDocv } from "./docstore";
import { verdictOf } from "./newsai";

/** Licence remark of each feed (GET /api/bi/directory carries it), read once. */
let licences: Map<string, { licence: string; name: string }> | null = null;
async function licenceOf(s: Screen, feed: string) {
  if (!licences) {
    const d = await api<any>("/api/bi/directory?limit=1", { signal: s.v.signal });
    licences = new Map(d.publishers.map((p: any) => [p.id, { licence: p.licence, name: `${p.publisher}: ${p.name}` }]));
  }
  return licences.get(feed);
}

/** Open item `index` of `rows` over `main`. Returns the closer. */
export function openReader(s: Screen, main: HTMLElement, rows: Item[], index: number, closed: () => void): () => void {
  let i = index;
  let original = !prefs().translate;
  let open = true;
  const back = document.activeElement as HTMLElement | null;
  const bar = el("div", { class: "bi-rdbar", role: "toolbar" }), doc = el("div", { class: "bi-rddoc" }), rail = el("aside", { class: "bi-rdrail" });
  const root = el("section", { class: "bi-reader", role: "dialog", "aria-label": t("Pesquisa", "Research"), tabindex: "-1" }, bar, el("div", { class: "bi-rdcols" }, doc, rail));
  const close = () => {
    if (!open) return;
    open = false;
    root.remove();
    closed();
    const row = [...main.querySelectorAll<HTMLElement>(".bi-row[data-key]")].find((r) => r.dataset.key === rows[i].key);
    (row ?? (back?.isConnected ? back : null))?.focus({ preventScroll: !row });
  };
  const target = (it: Item) => (it.doc && it.doc !== "audio" && http(it.media) ? it.media : it.url);
  const site = () => {
    const it = rows[i], u = target(it);
    if (canView(u)) openInDocv(s.v, { url: u, title: it.title, source: it.publisher, date: it.published_at, type: "research", tickers: it.tickers });
    else openUrl(u);
  };
  const step = (d: number) => { if (rows[i + d]) { i += d; paint(); } };

  function paint() {
    const it = rows[i], u = target(it);
    s.select({ kind: "item", rows, i });
    const vd = verdictOf(it.key);
    const audio = it.doc === "audio" && http(it.media);
    const act = (label: string, title: string, run: (a: HTMLElement) => void, disabled = false) =>
      el("button", { type: "button", class: "bi-rdbtn", title, disabled, onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label);
    const save = () => void toggleSave(it).then(() => { if (open) paint(); }, () => { /* the toast said it */ });
    fill(bar,
      act(t("◂ Voltar", "◂ Back"), t("Voltar à lista (Esc)", "Back to the list (Esc)"), close),
      act(t("Anterior", "Previous"), t("Item anterior (↑)", "Previous item (↑)"), () => step(-1), i === 0),
      act(t("Próximo", "Next"), t("Próximo item (↓)", "Next item (↓)"), () => step(1), i >= rows.length - 1),
      act(isSaved(it) ? t("★ Salvo", "★ Saved") : t("☆ Salvar", "☆ Save"), t("Salvar em, ou remover de, Meus relatórios salvos", "Save to, or remove from, My Saved Reports"), save),
      act(t("Resumo por IA", "AI Brief"), t("Resumo por IA deste item e dos dados da indústria (só título e lead)", "AI brief of this item and its industry's data (title and lead only)"), () => s.brief([it.key], it.title)),
      act(t("Ações ▾", "Actions ▾"), t("Ações do item", "Item actions"), (a) => openMenu(a, itemMenu(s, rows, i).slice(1), { plain: true })),
      el("span", { class: "bi-rdn" }, t(`${i + 1} de ${rows.length}`, `${i + 1} of ${rows.length}`)));
    const lic = el("span", {}, "…");
    const when = it.published_at ? `${dateTime(it.published_at)} (${rowTime(it.published_at, new Date(), settings.tz)})`
      : `${t("o feed não dá data", "the feed gives no date")} · ${t("coletado", "collected")} ${dateTime(it.collected_at)}`;
    const authors = it.authors.flatMap((a, k) => [k ? ", " : "", el("button", { type: "button", class: "bi-lnk", title: t("Itens deste autor", "This author's items"),
      onclick: () => s.go({ node: "", page: "research", view: "all", arg: argsOf({ author: a, days: "400" }) }) }, a)]);
    fill(doc,
      el("div", { class: "bi-rdmeta" }, el("b", {}, it.publisher), ` · ${optName(s.tax.kinds, it.kind)} · ${when}${it.lang ? ` · ${it.lang.toUpperCase()}` : ""}`),
      el("h2", { class: "bi-rdh" }, ...(original ? [it.title] : titleNodes(it))),
      vd?.tr && prefs().translate ? el("button", { type: "button", class: "bi-more", onclick: () => { original = !original; paint(); } },
        original ? t("Ver a tradução (IA)", "Show the translation (AI)") : t("Ver o original", "Show the original")) : null,
      authors.length ? el("div", { class: "bi-rdau" }, t("Autores: ", "Authors: "), ...authors) : null,
      el("p", { class: `bi-rdlead${it.summary ? "" : " none"}` }, it.summary
        || t("O feed não traz resumo para este item: o texto está no site do veículo.", "The feed carries no summary for this item: the text is on the publisher's site.")),
      el("div", { class: "bi-rdact" },
        el("button", { type: "button", class: "btn sm primary", disabled: !http(u), onclick: site },
          canView(u) ? t("Abrir no visualizador (DOCV)", "Open in the viewer (DOCV)") : it.doc === "pdf" ? t("Abrir o PDF", "Open the PDF") : t("Abrir no site", "Open on site")),
        u !== it.url ? el("button", { type: "button", class: "btn sm", onclick: () => openUrl(it.url) }, t("Página do item", "Item page")) : null,
        audio ? el("button", { type: "button", class: "btn sm", onclick: () => s.play({ title: it.title, url: it.media!, duration_s: null, published_at: it.published_at, show: it.feed,
          show_name: it.publisher, host: it.publisher, lang: it.lang ?? "", summary: it.summary, link: it.url }) }, t("Ouvir", "Listen")) : null,
        el("button", { type: "button", class: "btn sm", onclick: () => copy(`${it.title}\n${it.url}`) }, t("Copiar título e link", "Copy title and link"))),
      it.others?.length ? el("div", { class: "bi-rdoth" }, el("div", { class: "bi-sh" }, t(`A mesma história em ${it.outlets} veículos`, `The same story in ${it.outlets} outlets`)),
        ...it.others.map((o) => el("button", { type: "button", class: "bi-lnk bi-blk", title: o.url, onclick: () => openUrl(o.url) }, el("b", {}, o.publisher), ` ${o.title}`))) : null,
      el("div", { class: "bi-rdfoot" }, t("Licença: ", "Licence: "), lic, el("br"),
        t("Só título, lead e link ficam guardados; o conteúdo é do veículo.", "Only title, lead and link are stored; the content is the publisher's."), el("br"), el("span", { class: "bi-rdurl" }, it.url)));
    licenceOf(s, it.feed).then((x) => { lic.textContent = x ? bilingual(x.licence) : t("não informada", "not stated"); if (x) lic.title = x.name; },
      (e) => { lic.textContent = e?.name === "AbortError" ? "" : t("não foi possível ler", "could not be read"); });
    drawRail(it);
    doc.scrollTop = 0;
  }

  function drawRail(it: Item) {
    const node = it.nodes[0] ?? "";
    const chip = (label: string, run: () => void, title = "") => el("button", { type: "button", class: "chip", title, onclick: run }, label);
    const relHost = el("div", {}), kdHost = el("div", {}), coHost = el("div", {});
    const head = (text: string) => el("div", { class: "bi-sh" }, text);
    fill(rail,
      it.nodes.length ? head(t("Indústrias", "Industries")) : null,
      it.nodes.length ? el("div", { class: "bi-chips" }, ...it.nodes.map((n) => chip(nodeName(s, n), () => s.go({ node: n, page: "home" }), t("Abrir o painel da indústria", "Open the industry dashboard")))) : null,
      it.themes.length ? head(t("Temas", "Themes")) : null,
      it.themes.length ? el("div", { class: "bi-chips" }, ...it.themes.map((x) => chip(optName(s.tax.themes, x), () => s.go({ node: "", page: "themes", arg: [x] })))) : null,
      coHost, kdHost, relHost);
    // companies: the ones the item names, else the first of its industry
    const company = (id: string) => el("button", { type: "button", class: "chip", "data-sec": id, title: id, onclick: () => s.v.run(`${id} DESC`),
      oncontextmenu: (e: MouseEvent) => menuAt(e, companyMenu(s, id)) }, id);
    if (it.tickers.length) fill(coHost, head(t("Empresas citadas", "Companies named")), el("div", { class: "bi-chips" }, ...it.tickers.map(company)));
    if (!node) return;
    if (!it.tickers.length) {
      load<any>(s, coHost, `/api/bi/node/${node}`, t("as empresas", "companies"), (d) => {
        const ids: string[] = [...d.peers.br.slice(0, 5), ...d.peers.us.slice(0, 5)];
        fill(coHost, ...(ids.length ? [head(`${t("Empresas", "Companies")}: ${nodeName(s, node)}`), el("div", { class: "bi-chips" }, ...ids.map(company))] : []));
      }, { side: true });
    }
    load<any>(s, kdHost, `/api/bi/keydata?${qs({ node, limit: 5 })}`, t("as séries", "series"), (d) => {
      const kd: KD[] = d.rows;
      fill(kdHost, ...(kd.length ? [head(t("Séries relacionadas", "Related series")), ...kd.map((r) => el("button", {
        type: "button", class: "bi-lnk bi-blk", title: `${r.id} · ${r.src ?? ""}`, onclick: () => s.v.run(seriesCmd(r.id, r.freq)),
        oncontextmenu: (e: MouseEvent) => menuAt(e, seriesMenu(s, { id: r.id, name: t(r.name, r.name_en), freq: r.freq, node: r.node })),
      }, t(r.headline_pt ?? r.name, r.headline_en ?? r.name_en), el("span", { class: "bi-mut" }, ` ${obsDate(r.date, r.freq, lang())}`)))] : []));
    }, { side: true });
    load<any>(s, relHost, `/api/bi/research?${qs({ node, view: "best", limit: 9, lang: lang() })}`, t("itens relacionados", "related items"), (d) => {
      const rel: Item[] = d.items.filter((x: Item) => x.key !== it.key).slice(0, 8);
      fill(relHost, ...(rel.length ? [head(`${t("Mais em", "More in")} ${nodeName(s, node)}`), ...rel.map((x, k) => el("button", {
        type: "button", class: "bi-lnk bi-blk", title: `${x.title}\n${x.publisher}`, onclick: () => s.open(rel, k) }, el("b", {}, x.code), " ", ...titleNodes(x)))] : []));
    }, { side: true });
  }

  root.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || (e.target as HTMLElement).closest("input, select, textarea")) return;
    if (e.key === "Escape") close();
    else if (e.key === "ArrowUp") step(-1);
    else if (e.key === "ArrowDown") step(1);
    else if (e.key === "Enter" && !(e.target as HTMLElement).closest("button, a")) site();
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  main.append(root);
  paint();
  root.focus({ preventScroll: true });
  return close;
}

// ------------------------------------------------------------------ AI brief

/** The AI brief of an industry or of chosen items, in a box over the page. */
export function openBrief(s: Screen, main: HTMLElement, node: string, ids: string[], title: string) {
  main.querySelector(".bi-brief")?.remove();
  const body = el("div", { class: "bi-brb" });
  const shut = () => box.remove();
  const box = el("section", { class: "bi-brief", role: "region", "aria-label": t("Resumo por IA", "AI brief"), tabindex: "-1",
    onkeydown: (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); shut(); } } },
    el("div", { class: "bi-brh" }, el("span", { class: "bi-ai" }, t("IA", "AI")), el("b", {}, ` ${t("Resumo", "Brief")}: ${title}`), el("span", { class: "bi-sp" }),
      el("button", { type: "button", class: "btn sm", title: t("Refazer (usa a IA de novo)", "Redo (uses the AI again)"), onclick: () => void run(true) }, t("Refazer", "Redo")),
      el("button", { type: "button", class: "btn sm", "aria-label": t("Fechar", "Close"), onclick: shut }, "×")), body);
  main.append(box);
  const off = (why: string) => fill(body, el("p", {}, t("A IA não está disponível: ", "The AI is not available: "), bilingual(why)),
    el("button", { type: "button", class: "btn sm", onclick: () => s.v.run("ASK") }, t("Abrir ASK ▸ Ajustes", "Open ASK ▸ Settings")));
  const run = async (refresh: boolean) => {
    fill(body, waitLine(t("o resumo (só títulos, leads e Key Data vão para a IA)", "the brief (only titles, leads and Key Data go to the AI)")));
    try {
      const r = await post<any>("/api/ai/bi/brief", { node: node || null, lang: lang(), ids, refresh }, {}, { signal: s.v.signal, timeoutMs: 180_000 });
      if (!box.isConnected) return;
      if (r?.disabled) { off(String(r.disabled)); return; }
      const items: any[] = r.items ?? [], data: any[] = r.data ?? [];
      const used = new Set<string>();
      const cite = (c: string) => {
        used.add(c);
        const it = /^D/.test(c) ? data.find((x) => x.n === c) : items.find((x) => String(x.n) === c);
        return el("button", { type: "button", class: "bi-cite", disabled: !it, title: it ? (it.title ? `${it.publisher}: ${it.title}` : it.headline) : "",
          onclick: () => { if (it?.id) s.v.run(seriesCmd(it.id)); else openUrl(it?.url); } }, `[${c}]`);
      };
      const blocks = parseBrief(r.markdown ?? "").map((b) => el(b.kind === "h" ? "h4" : b.kind === "li" ? "li" : "p", {},
        ...b.runs.map((x) => ("cite" in x ? cite(x.cite) : x.bold ? el("b", {}, x.text) : x.text))));
      const foot = [r.model, r.cost != null ? `US$ ${r.cost}` : "", r.generated_at ? dateTime(r.generated_at) : "", r.cached ? t("guardado (30 min)", "cached (30 min)") : "",
        r.note ? (typeof r.note === "string" ? bilingual(r.note) : L(r.note)) : ""].filter(Boolean).join(" · ");
      fill(body, ...blocks, el("div", { class: "bi-sh" }, t("Fontes citadas", "Sources cited")),
        ...items.filter((x) => used.has(String(x.n))).map((x) => el("button", { type: "button", class: "bi-lnk bi-blk", onclick: () => openUrl(x.url) }, `[${x.n}] ${x.publisher}: ${x.title}`)),
        ...data.filter((x) => used.has(x.n)).map((x) => el("button", { type: "button", class: "bi-lnk bi-blk", onclick: () => s.v.run(seriesCmd(x.id)) }, `[${x.n}] ${x.headline} (${x.date}, ${x.src})`)),
        el("div", { class: "bi-src" }, foot));
    } catch (e: any) {
      if (e?.name !== "AbortError" && box.isConnected) fill(body, errLine(e, () => void run(refresh)));
    }
  };
  box.focus({ preventScroll: true });
  void aiStatus(s.v.signal).then(() => {
    if (!box.isConnected) return;
    const a = aiNow();
    if (a && !a.ok) off(a.why);
    else void run(false);
  });
}
