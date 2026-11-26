// BNEF (BloombergNEF Research, reference screen #39): crimson bar, dark side menu with the cobalt "BNEF: Home" and sub-pages behind
// each "›", amber <Search BNEF> with Regions / Sectors / Types, the Themes block with its figure and "‹ Page 1 of n ›", and the
// numbered amber Recent Research list with document icons and the publisher's code.
// Data: worker bnef.py (/api/bnef/*). Research = what BI collects from public energy-transition feeds (bi.py); BloombergNEF's own
// subscription research is not available and "NEF" marks only its public posts. The other pages are in bnefpages.ts, the pure part
// (pages, calculators, scales) in bnef-core.ts, the charts in bnefchart.ts.
import { api, post, qs } from "../api";
import { register } from "../command";
import { settings } from "../state";
import { date, t } from "../format";
import { closeMenu, openMenu, type MenuItem } from "../menus";
import { numberKeys } from "../screen";
import type { ExportData, StatusInfo, View } from "../types";
import { el, fill, toast } from "../ui";
import { chart, type ChartLine } from "./bnefchart";
import { fromTails, matches, PAGES, rowTime, toTails, type Page, type Where } from "./bnef-core";
import { errLine, errText, http, L2, load, loadingLine, openUrl, type Filters, type Item, type Screen } from "./bnefkit";
import { buildPage } from "./bnefpages";
import { canView, openDoc } from "./docview";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import "./bnef.css";

// ------------------------------------------------------------------ document icons

const NS = "http://www.w3.org/2000/svg";
const ICONS: Record<string, [path: string, pt: string, en: string]> = {
  pdf: ["M5 2h5l3 3v9H5zM10 2v3h3M3 4v12h8", "Abrir o relatório (PDF)", "Open the report (PDF)"],
  data: ["M3 3h10v10H3zM3 6.5h10M3 10h10M6.5 3v10", "Abrir a planilha / base de dados", "Open the data file"],
  audio: ["M4 6v4h2.5L10 13V3L6.5 6zM12 5.5c1 1.4 1 3.6 0 5", "Ouvir", "Listen"],
};
function docIcon(it: Item, run: () => void): HTMLElement | null {
  const ic = it.doc ? ICONS[it.doc] : undefined;
  if (!ic) return null;
  const s = document.createElementNS(NS, "svg");
  for (const [k, x] of Object.entries({ viewBox: "0 0 16 16", width: "13", height: "13", "aria-hidden": "true" })) s.setAttribute(k, x);
  const p = document.createElementNS(NS, "path");
  p.setAttribute("d", ic[0]);
  s.append(p);
  const label = t(ic[1], ic[2]);
  return el("button", { type: "button", class: "bnef-docbtn", title: label, "aria-label": label, onclick: (e: Event) => { e.stopPropagation(); run(); } }, s);
}
const mediaUrl = (it: Item): string | null => (typeof it.media === "string" ? it.media : it.media?.url ?? null);

// ------------------------------------------------------------------ the screen

/** Filters handed to the next render of a panel (a page change re-runs the function with new tails). */
const handoff = new Map<number, Partial<Filters>>();
const SITES: [string, string][] = [["BloombergNEF (about.bnef.com)", "https://about.bnef.com/"], ["EIA", "https://www.eia.gov/"], ["IEA", "https://www.iea.org/"],
  ["Ember", "https://ember-energy.org/"], ["IRENA", "https://www.irena.org/"], ["Our World in Data: Energy", "https://ourworldindata.org/energy"],
  ["EPE", "https://www.epe.gov.br/"], ["ONS", "https://www.ons.org.br/"], ["CCEE", "https://www.ccee.org.br/"], ["ANEEL", "https://www.gov.br/aneel/"]];
const name = (p: Page | { pt: string; en: string }) => t(p.pt, p.en);

register({
  name: "BNEF",
  title: ["BloombergNEF Research", "BloombergNEF Research"],
  usage: "BNEF [DATA|TOOLS|NEO|EVO|TRANSITION|GRID|USER|THEMES|RESEARCH] [página]",
  help: [
    "Transição energética no leiaute do BNEF, com dados públicos: temas e pesquisa dos últimos 45 dias (EIA, IEA, posts públicos da BNEF, imprensa setorial e RePEc, coletados pelo BI), busca e filtros por região, setor e tipo. BNEF DATA: séries de energia, emissões, custos, carros elétricos e minerais por país (Our World in Data), geração mensal e preços da Europa (Ember), ONS e CCEE. BNEF TOOLS: LCOE, arbitragem de bateria com o PLD horário real, custo total do carro elétrico, conversor de emissões e custo de carbono, todos com os seus números. BNEF NEO: projeções oficiais da EIA (AEO até 2050 e STEO). BNEF EVO: carros elétricos por país. BNEF TRANSITION: painel do país, preço do carbono, preços na Europa. BNEF GRID: reservatórios, CMO, PLD, balanço, cortes de eólica e solar e projetos da ANEEL. Não é a pesquisa paga da BloombergNEF: não há projeções nem bases dela.",
    "The energy transition in the BNEF layout, on public data: themes and research of the last 45 days (EIA, IEA, BNEF's public posts, trade press and RePEc, collected by BI), search and filters by region, sector and type. BNEF DATA: energy, emissions, costs, electric cars and minerals by country (Our World in Data), monthly generation and European prices (Ember), ONS and CCEE. BNEF TOOLS: LCOE, battery arbitrage on the real hourly PLD, EV total cost of ownership, emissions converter and carbon cost, all on your own inputs. BNEF NEO: the EIA's official projections (AEO to 2050 and STEO). BNEF EVO: electric cars by country. BNEF TRANSITION: country scorecard, carbon price, European prices. BNEF GRID: reservoirs, CMO, PLD, balance, wind and solar curtailment and the ANEEL pipeline. It is not BloombergNEF's paid research: none of its forecasts or databases are here.",
  ],
  tails: ["DATA", "TOOLS", "NEO", "EVO", "TRANSITION", "GRID", "USER", "OTHER", "THEMES", "RESEARCH", "PLD", "EAR", "CMO", "CURTAILMENT", "PIPELINE", "LCOE", "TCO"],
  async render(v: View) {
    const where = fromTails(v.ctx.tails);
    const page = PAGES.find((p) => p.id === where.page);
    const filters: Filters = { q: "", region: "", sector: "", type: "", ...handoff.get(v.panelId) };
    handoff.delete(v.panelId);
    let token = 0;
    let exportFn: (() => ExportData) | null = null;
    let numbers: ((n: number) => boolean) | null = null;
    let selected: { rows: Item[]; i: number } | null = null;
    let saved: Set<string> | null = null; // keys saved in My BI; null = not known
    let facets: any = null;               // labels and counts of the filter menus (last research answer)

    const main = el("div", { class: "bnef-main" });
    const body = el("div", { class: "bnef-body" });
    const player = el("div", { class: "bnef-player", hidden: true });
    const side = el("nav", { class: "bnef-side", "aria-label": "BNEF" });

    const go = (w: Where, f?: Partial<Filters>) => {
      if (f && Object.values(f).some(Boolean)) handoff.set(v.panelId, f);
      v.retail(toTails(w));
    };
    const play = (it: Item) => {
      const u = mediaUrl(it);
      if (!http(u)) { openUrl(it.url); return; }
      const audio = el("audio", { controls: true, preload: "none", src: u }) as HTMLAudioElement;
      player.hidden = false;
      fill(player, el("span", { class: "bnef-ptx", title: it.title }, `${it.publisher}: ${it.title}`), audio,
        el("button", { type: "button", class: "btn sm", "aria-label": t("Fechar", "Close"), onclick: () => { audio.pause(); player.hidden = true; player.replaceChildren(); } }, "×"));
      audio.addEventListener("error", () => toast(t("O áudio não abriu; use o link da matéria", "The audio did not open; use the story's link")));
      void audio.play().catch(() => { /* the player stays: the user presses play */ });
      v.onDispose(() => audio.pause());
    };
    const doc = (it: Item) => {
      if (it.doc === "audio") return play(it);
      const u = mediaUrl(it) ?? it.url;
      if (canView(u)) void openDoc(v, { link: u, subject: it.title }, () => v.retail(v.ctx.tails));
      else openUrl(u);
    };
    const story = (it: Item) => ({ key: it.key, title: it.title, url: it.url, summary: it.summary, publisher: it.publisher, published_at: it.published_at,
                                   tickers: it.tickers ?? [], topics: it.themes, kind: it.type });
    const select = (rows: Item[], i: number) => {
      selected = { rows, i };
      for (const r of main.querySelectorAll<HTMLElement>(".bnef-row")) r.classList.toggle("on", r.dataset.key === rows[i]?.key);
    };
    const open = (rows: Item[], i: number) => { select(rows, i); openStory(v, rows.map(story), i, newsPrefs()); };
    const now = new Date();
    const list = (rows: Item[], o: { start?: number; empty?: string } = {}) => el("div", { class: "bnef-list" },
      ...(rows.length ? rows.map((it, i) => el("div", {
        class: "bnef-row", role: "button", tabindex: "0", "data-key": it.key, title: `${it.title}\n${it.publisher}${it.published_at ? ` · ${date(it.published_at)}` : ""}`,
        onclick: () => open(rows, i),
        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); open(rows, i); } },
        oncontextmenu: (e: Event) => { e.preventDefault(); select(rows, i); openMenu(e.currentTarget as HTMLElement, itemMenu(), { plain: true }); },
      },
        el("span", { class: "bi-rn" }, `${(o.start ?? 0) + i + 1})`),
        el("span", { class: "bi-rt" }, it.title),
        el("span", { class: "bnef-doc" }, docIcon(it, () => { select(rows, i); doc(it); })),
        el("span", { class: "bnef-src" }, it.code || "—"),
        el("span", { class: "bi-rtime" }, rowTime(it.published_at, now, settings.tz))))
        : [el("div", { class: "bi-empty" }, o.empty ?? t("Nenhum item com estes filtros.", "No item matches these filters."))]));

    const s: Screen = {
      v, where, filters,
      alive: () => !v.signal.aborted && main.isConnected,
      go, open, list,
      status: (x) => v.status(x),
      setExport: (fn) => { exportFn = fn; },
      setNumbers: (fn) => { numbers = fn; },
      research,
    };
    const exportRows = (rows: Item[]): ExportData => ({ name: "BNEF", header: [t("Data", "Date"), t("Código", "Code"), t("Fonte", "Publisher"), t("Tipo", "Type"), t("Temas", "Themes"), t("Título", "Title"), "Link"],
      rows: rows.map((r) => [r.published_at, r.code, r.publisher, r.type, r.themes.join(" "), r.title, r.url]) });

    /** Feeds that answered / failed, for the status line. */
    const feedStatus = (d: any, count: number): StatusInfo => {
      const src: any[] = d.meta?.sources ?? [];
      const bad = src.filter((x) => x.ok === false).length;
      const st = d.meta?.status;
      return { source: src.length ? t(`${src.length} feeds públicos (BI)`, `${src.length} public feeds (BI)`) : t("feeds públicos (BI)", "public feeds (BI)"),
               base: t(`${count} itens em ${d.days} dias`, `${count} items in ${d.days} days`), ingested: d.meta?.as_of ?? null,
               badge: d.meta?.stale ? "stale" : "fresh", badgeText: st?.state === "collecting" || st?.state === "off" || st?.state === "empty" ? t(st.pt, st.en) : bad ? t(`${bad} com erro`, `${bad} failing`) : d.meta?.stale ? t("desatualizado", "stale") : t("atual", "fresh") };
    };

    // ---------------------------------------------------------------- research list with its own paging
    function research(host: HTMLElement, preset: Partial<Filters> & { days?: number }, o: { paged?: boolean } = {}) {
      const size = 60;
      let offset = 0;
      const my = ++token;
      let again = 0;
      let timer: ReturnType<typeof setTimeout> | null = null;
      v.onDispose(() => { if (timer) clearTimeout(timer); });
      const run = (quiet = false) => {
        const q = { region: preset.region || filters.region, sector: preset.sector || filters.sector, type: preset.type || filters.type, q: preset.q || filters.q,
                    days: preset.days ?? 45, limit: size, offset };
        if (!quiet) fill(host, loadingLine(t("a pesquisa", "research")));
        api<any>(`/api/bnef/research?${qs(q)}`, { signal: v.signal }).then((d) => {
          if (!s.alive() || my !== token) return;
          facets = d;
          paintBar();
          const rows: Item[] = d.items;
          const pages = Math.max(1, Math.ceil(d.total / size)), cur = offset / size;
          const pager = o.paged !== false && d.total > size ? el("div", { class: "bnef-pager" },
            el("button", { type: "button", class: "bnef-pbtn", disabled: cur === 0, "aria-label": t("Página anterior", "Previous page"), onclick: () => { offset -= size; run(); } }, "‹"),
            el("span", { class: "bnef-pinfo" }, t(`Página ${cur + 1} de ${pages}`, `Page ${cur + 1} of ${pages}`)),
            el("button", { type: "button", class: "bnef-pbtn", disabled: cur + 1 >= pages, "aria-label": t("Próxima página", "Next page"), onclick: () => { offset += size; run(); } }, "›")) : null;
          const st = d.meta?.status;
          const busy = st && st.state !== "ready" ? el("div", { class: "bnef-wait" }, `${t(st.pt, st.en)}…`) : null;
          fill(host, busy, pager, list(rows, { start: offset }), pager && rows.length > 25 ? el("div", { class: "bnef-cnt" }, t(`${d.total} itens`, `${d.total} items`)) : null);
          numbers = (n) => (rows[n - 1 - offset] ? (open(rows, n - 1 - offset), true) : false);
          exportFn = () => exportRows(rows);
          s.status(feedStatus(d, d.total));
          if (d.meta?.status?.state === "collecting" && d.total < 60 && offset === 0 && again++ < 40) {
            timer = setTimeout(() => { if (s.alive() && my === token) run(true); }, 6000); // BI's first collection is running
          }
        }).catch((e) => {
          if (e?.name === "AbortError" || !s.alive() || my !== token) return;
          fill(host, errLine(e, () => run()));
          s.status({ source: t("feeds públicos (BI)", "public feeds (BI)"), badge: "error", badgeText: t("erro", "error") });
        });
      };
      run();
    }

    // ---------------------------------------------------------------- red bar
    const cur = () => (selected ? selected.rows[selected.i] : null);
    const itemMenu = (): MenuItem[] => {
      const it = cur();
      const isSaved = !!it && !!saved?.has(it.key);
      return [
        { label: t("Abrir a matéria", "Open the story"), disabled: !it, run: () => { if (selected) open(selected.rows, selected.i); } },
        { label: t("Abrir no site", "Open on the site"), disabled: !it?.url, run: () => openUrl(it?.url) },
        { label: t("Abrir o documento / ouvir", "Open the document / listen"), disabled: !it?.doc, run: () => { if (it) doc(it); } },
        { label: t("Copiar link", "Copy link"), disabled: !it?.url, run: () => { void navigator.clipboard?.writeText(it!.url).then(() => toast(t("Link copiado", "Link copied"))); } },
        { label: isSaved ? t("Remover de My BI", "Remove from My BI") : t("Salvar em My BI", "Save to My BI"), disabled: !it, run: () => { if (it) void save(it, !isSaved); } },
        { label: t("Resumo por IA do item", "AI brief of the item"), disabled: !it, run: () => { if (it) void brief([it]); } },
      ];
    };
    const actions = (): MenuItem[] => [
      ...itemMenu(),
      { label: t("Resumo por IA da lista", "AI brief of the list"), sep: true, disabled: !selected?.rows.length, run: () => { if (selected) void brief(selected.rows.slice(0, 20)); } },
      { label: t("Criar alerta com a busca atual…", "Create an alert from the current search…"), disabled: !alertWords(), run: () => void alertRule() },
      { label: t("Exportar CSV", "Export CSV"), disabled: !exportFn, run: () => v.exportCsv?.() },
      { label: t("Energia renovável no BI", "Renewable Energy in BI"), sep: true, run: () => v.run("BI RENEW") },
      { label: t("Abrir Bloomberg Intelligence (BI)", "Open Bloomberg Intelligence (BI)"), run: () => v.run("BI") },
      { label: t("Abrir Principais Notícias (TOP)", "Open Top News (TOP)"), run: () => v.run("TOP") },
      { label: t("Limpar filtros e voltar ao início", "Reset filters and go home"), sep: true, run: () => { handoff.delete(v.panelId); v.retail([]); } },
    ];
    const redbar = el("div", { class: "bi-redbar", role: "toolbar" },
      el("button", { type: "button", class: "bi-rbtn", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, actions(), { plain: true }) }, t("Ações ▾", "Actions ▾")),
      el("button", { type: "button", class: "bi-rbtn", title: t("Clique abre o site da BNEF; o menu tem os outros", "Click opens the BNEF site; the menu has the others"),
        onclick: () => openUrl(SITES[0][1]),
        oncontextmenu: (e: Event) => { e.preventDefault(); sites(e.currentTarget as HTMLElement); } }, "Website"),
      el("button", { type: "button", class: "bi-rbtn bnef-more", "aria-label": t("Outros sites", "Other sites"), onclick: (e: Event) => sites(e.currentTarget as HTMLElement) }, "▾"),
      el("span", { class: "bi-sp" }),
      el("span", { class: "bi-rtitle" }, "BloombergNEF (BNEF)"),
    );
    function sites(a: HTMLElement) { openMenu(a, SITES.map(([label, u]) => ({ label, run: () => openUrl(u) })), { plain: true }); }

    async function save(it: Item, on: boolean) {
      try {
        const r = await post<any>("/api/bi/my", on ? { save: it.key } : { unsave: it.key }, {}, { signal: v.signal });
        saved = new Set((r?.saved ?? []).map((x: any) => (typeof x === "string" ? x : x.key)));
        toast(on ? t("Salvo em My BI (BI → Meus relatórios salvos)", "Saved to My BI (BI → My Saved Reports)") : t("Removido de My BI", "Removed from My BI"));
      } catch (e) { toast(errText(e)); }
    }
    async function brief(rows: Item[]) {
      const out = el("div", { class: "bnef-brief" }, loadingLine(t("o resumo por IA", "the AI brief")));
      body.prepend(out);
      const close = el("button", { type: "button", class: "btn sm", onclick: () => out.remove() }, t("Fechar", "Close"));
      try {
        const r = await post<any>("/api/ai/bi/brief", { node: "renew", lang: settings.lang === "en" ? "en" : "pt", ids: rows.map((x) => x.key) }, {}, { signal: v.signal, timeoutMs: 120_000 });
        if (!out.isConnected) return;
        if (r?.disabled) fill(out, el("div", {}, String(r.disabled)), close);
        else fill(out, el("div", { class: "bnef-brief-h" }, t("Resumo por IA (só manchetes e leads)", "AI brief (headlines and leads only)"), r?.model ? ` · ${r.model}` : ""), el("div", { class: "bnef-brief-b" }, String(r?.markdown ?? "—")),
          ...(r?.items ?? []).map((x: any) => el("button", { type: "button", class: "bnef-hit", onclick: () => openUrl(x.url) }, `[${x.n}] ${x.publisher}: ${x.title}`)), close);
      } catch (e) { if (out.isConnected) fill(out, errLine(e, () => { out.remove(); void brief(rows); }), close); }
    }
    const sectorLabel = (id: string) => L2(facets?.sectors?.find((x: any) => x.id === id)?.label) || id;
    function alertWords(): string {
      return filters.q || (filters.sector && filters.sector !== "other" ? sectorLabel(filters.sector) : "");
    }
    async function alertRule() {
      try {
        await post("/api/salt/rules", { op: "create", rule: { kind: "news", words: alertWords(), note: "BNEF" } }, {}, { signal: v.signal });
        toast(t(`Alerta criado para "${alertWords()}" (SALT). Ele lê o fluxo de NEWS.`, `Alert created for "${alertWords()}" (SALT). It reads the NEWS feed.`));
      } catch (e) { toast(errText(e)); }
    }

    // ---------------------------------------------------------------- side menu
    const flyout = (p: Page, a: HTMLElement) => openMenu(a, p.subs.map((x) => ({ label: name(x), checked: where.page === p.id && where.sub === x.id, run: () => go({ page: p.id, sub: x.id }) })), { plain: true });
    let hover: ReturnType<typeof setTimeout> | null = null;
    const stopHover = () => { if (hover) clearTimeout(hover); hover = null; };
    v.onDispose(stopHover);
    side.replaceChildren(...PAGES.map((p) => {
      const on = where.page === p.id || (p.id === "home" && !page);
      return el("div", { class: `bnef-nav${on ? " on" : ""}${p.id === "home" ? "" : " sub"}` },
        el("button", { type: "button", class: "bnef-navb", "aria-current": on ? "page" : undefined, title: name(p), onclick: () => { closeMenu(); go(fromTails(p.tail ? [p.tail] : [])); } }, name(p)),
        p.subs.length ? el("button", { type: "button", class: "bnef-arr", "aria-label": t(`Páginas de ${name(p)}`, `Pages of ${name(p)}`),
          onclick: (e: Event) => { stopHover(); flyout(p, e.currentTarget as HTMLElement); },
          onmouseenter: (e: Event) => { const a = e.currentTarget as HTMLElement; stopHover(); hover = setTimeout(() => { if (a.isConnected && !a.classList.contains("open")) flyout(p, a); }, 350); },
          onmouseleave: stopHover }, "›") : null);
    }));

    // ---------------------------------------------------------------- search line
    const searchIn = el("input", { class: "bnef-search", placeholder: "<Search BNEF>", spellcheck: "false", value: filters.q, "aria-label": t("Buscar no BNEF", "Search BNEF") }) as HTMLInputElement;
    const onResearch = where.page === "home" || where.page === "research" || where.sub === "research";
    const refilter = () => { paintBar(); if (onResearch) paint(); else go({ page: "research", sub: "" }, filters); };
    let relist: (() => void) | null = null; // home: only the list follows the words typed
    const retype = () => { filters.q = searchIn.value.trim(); if (relist) relist(); else paint(); };
    searchIn.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter") { filters.q = searchIn.value.trim(); if (filters.q || where.page === "home") go(filters.q ? { page: "research", sub: "" } : where, filters); }
      if (e.key === "Escape") { const had = !!filters.q; searchIn.value = ""; searchIn.blur(); if (onResearch && had) retype(); }
    });
    let typing: ReturnType<typeof setTimeout> | null = null;
    v.onDispose(() => { if (typing) clearTimeout(typing); });
    searchIn.addEventListener("input", () => {
      if (!onResearch) return; // elsewhere Enter opens the results
      if (typing) clearTimeout(typing);
      typing = setTimeout(retype, 300);
    });
    const bar = el("div", { class: "bnef-fbar" });
    const drop = (label: string, key: "region" | "sector" | "type", group: "regions" | "sectors" | "types", all: string) => {
      const opts: any[] = facets?.[group] ?? [];
      const val = filters[key];
      const text = val ? L2(opts.find((x) => x.id === val)?.label) || val : "";
      const menu = (a: HTMLElement) => {
        const counts = facets?.facets?.[group] ?? {};
        openMenu(a, [{ label: all, checked: !val, run: () => { filters[key] = ""; refilter(); } },
          ...opts.map((x) => ({ label: `${L2(x.label)} (${counts[x.id] ?? 0})`, checked: val === x.id, run: () => { filters[key] = x.id; refilter(); } }))], { plain: true });
      };
      return el("span", { class: "bnef-dropgrp" }, el("span", { class: "bnef-dlbl" }, label),
        el("button", { type: "button", class: "bi-drop bnef-drop", title: text || all, "aria-haspopup": "menu", onclick: async (e: Event) => {
          const a = e.currentTarget as HTMLElement;
          if (!facets) {
            try { facets = await api("/api/bnef/research?limit=1", { signal: v.signal }); } catch (err) { if (s.alive()) toast(errText(err)); return; }
          }
          if (a.isConnected) menu(a);
        } }, el("span", { class: "bi-drop-tx" }, text), el("span", { class: "bi-drop-arr" }, "▾")));
    };
    function paintBar() {
      const had = document.activeElement === searchIn;
      fill(bar, searchIn, drop(t("Regiões", "Regions"), "region", "regions", t("Todas as regiões", "All regions")), drop(t("Setores", "Sectors"), "sector", "sectors", t("Todos os setores", "All sectors")),
        drop(t("Tipos", "Types"), "type", "types", t("Todos os tipos", "All types")));
      if (had) searchIn.focus();
    }

    // ---------------------------------------------------------------- home
    const head = (title: string, more: string, run: () => void) => el("div", { class: "bi-sh" }, el("span", {}, `${title} | `), el("button", { type: "button", class: "bi-more bnef-lnk", onclick: run }, more));
    const more = t("Mais »", "More »");

    function figure(th: any, box: HTMLElement) {
      const bars = () => fill(box, chart(v, { kind: "bar", lines: [{ key: "n", label: ["Itens por semana", "Items per week"], points: th.weeks.map((w: any) => [w.week, w.n]) }],
        unit: t("itens", "items"), digits: 0, freq: "D", compact: true, height: 96, foot: t("Itens por semana · feeds do BI", "Items per week · BI feeds") }));
      if (!th.chart) { bars(); return; }
      fill(box, loadingLine());
      api<any>(`/api/bnef/series?${qs({ id: th.chart.id, country: th.chart.country })}`, { signal: v.signal, timeoutMs: 60_000 }).then((d) => {
        if (!box.isConnected) return;
        if (!d.lines?.length) { bars(); return; }
        const lines: ChartLine[] = d.lines;
        fill(box, el("div", { class: "bnef-figt", title: L2(d.title) }, L2(d.title)),
          chart(v, { kind: d.kind, lines: d.freq === "D" ? lines.map((l) => ({ ...l, points: l.points.slice(-365) })) : lines, unit: L2(d.unit), digits: d.digits, freq: d.freq, compact: true, height: 92,
                     foot: `${d.source} · ${L2(d.unit)}` }));
        box.title = `${L2(d.title)} · ${L2(d.unit)}\n${d.lines.map((l: any) => L2(l.label)).join(", ")}\n${d.citation ?? d.source}`;
      }).catch((e) => { if (e?.name !== "AbortError" && box.isConnected) { bars(); box.title = errText(e); } });
    }
    const chartPage = (th: any) => {
      if (!th.chart) go({ page: "research", sub: "" }, { sector: th.id });
      else go({ page: "data", sub: "all" }, { q: `@${th.chart.id}|${th.chart.country}` });
    };

    let themePage = 0;
    function home() {
      const box = el("div", { class: "bnef-theme" });
      const listHost = el("div", {});
      fill(body, box, head(t("Pesquisa recente", "Recent Research"), more, () => go({ page: "research", sub: "" }, filters)), listHost);
      const drawThemes = (d: any) => {
        const all: any[] = d.themes;
        const themes = filters.sector && filters.sector !== "other" ? all.filter((x) => x.id === filters.sector) : all;
        if (!themes.length) { fill(box, el("div", { class: "bi-empty" }, t(`Nenhum tema com itens nos últimos ${d.days} dias.`, `No theme with items in the last ${d.days} days.`))); return; }
        themePage = ((themePage % themes.length) + themes.length) % themes.length;
        const th = themes[themePage];
        const it: Item = th.lead;
        const fig = el("div", { class: "bnef-tright", role: "button", tabindex: "0", onclick: () => chartPage(th),
          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); chartPage(th); } } });
        const step = (k: number) => { themePage += k; drawThemes(d); };
        const at = th.items.findIndex((x: Item) => x.key === it.key);
        fill(box,
          el("div", { class: "bnef-tleft" },
            head(t("Temas", "Themes"), more, () => go({ page: "themes", sub: "" })),
            el("button", { type: "button", class: "bnef-ttitle bnef-lnk", title: it.title, onclick: () => (at >= 0 ? open(th.items, at) : open([it], 0)) }, `${t("Tema BNEF", "BNEF Theme")} ${L2(th.label)} (${th.count}): ${it.title}`),
            el("div", { class: `bnef-tbody${it.summary ? "" : " none"}` }, it.summary || t("O feed não traz lead para este item; o texto está no site do veículo.", "The feed carries no lead for this item; the text is on the publisher's site.")),
            el("div", { class: "bnef-tsrc" }, `${it.publisher} · ${rowTime(it.published_at, now, settings.tz)} · ${t(`${th.count} itens em ${d.days} dias`, `${th.count} items in ${d.days} days`)}`),
            el("div", { class: "bnef-pager" },
              el("button", { type: "button", class: "bnef-pbtn", "aria-label": t("Tema anterior", "Previous theme"), onclick: () => step(-1) }, "‹"),
              el("span", { class: "bnef-pinfo" }, t(`Página ${themePage + 1} de ${themes.length}`, `Page ${themePage + 1} of ${themes.length}`)),
              el("button", { type: "button", class: "bnef-pbtn", "aria-label": t("Próximo tema", "Next theme"), onclick: () => step(1) }, "›"))),
          fig);
        figure(th, fig);
      };
      load<any>(s, box, "/api/bnef/themes", t("os temas", "themes"), drawThemes);
      relist = () => research(listHost, {}, { paged: false });
      relist();
    }

    function themesPage() {
      load<any>(s, body, "/api/bnef/themes", t("os temas", "themes"), (d) => {
        const total = el("div", { class: "bi-sh" }, t(`Temas: itens dos últimos ${d.days} dias (${d.total} no total; um item pode estar em dois temas)`, `Themes: items of the last ${d.days} days (${d.total} in all; an item may be in two themes)`));
        let n = 0;
        const flat: { rows: Item[]; i: number }[] = [];
        fill(body, total, ...d.themes.map((th: any) => {
          const fig = el("div", { class: "bnef-tright", role: "button", tabindex: "0", title: t("Abrir o gráfico", "Open the chart"), onclick: () => chartPage(th) });
          figure(th, fig);
          const rows: Item[] = th.items.slice(0, 5);
          const start = n;
          rows.forEach((_, i) => flat.push({ rows, i }));
          n += rows.length;
          return el("section", { class: "bnef-theme" },
            el("div", { class: "bnef-tleft" }, head(`${L2(th.label)} (${th.count})`, more, () => go({ page: "research", sub: "" }, { sector: th.id })), list(rows, { start })), fig);
        }));
        s.setNumbers((k) => (flat[k - 1] ? (open(flat[k - 1].rows, flat[k - 1].i), true) : false));
        s.setExport(() => exportRows(d.themes.flatMap((x: any) => x.items)));
        s.status(feedStatus(d, d.total));
      });
    }

    function researchPage() {
      const found = el("div", {});
      const host = el("div", {});
      const q = filters.q;
      fill(body, q ? found : null, head(t("Pesquisa", "Research") + (q ? ` "${q}"` : ""), t("Limpar filtros", "Clear filters"), () => go({ page: "research", sub: "" })), host);
      if (q) {
        // pages and data series that match the words come first
        const pages = PAGES.flatMap((p) => [{ label: name(p), w: { page: p.id, sub: p.subs[0]?.id ?? "" } }, ...p.subs.map((x) => ({ label: `${name(p)} › ${name(x)}`, w: { page: p.id, sub: x.id } }))])
          .filter((x) => matches(x.label, q)).slice(0, 6);
        const pageRows = pages.map((x) => el("button", { type: "button", class: "bnef-hit", onclick: () => go(x.w) }, x.label));
        fill(found, el("div", { class: "bi-sh" }, t("Páginas e dados", "Pages and data")), ...pageRows);
        api<any>("/api/bnef/data?topic=live", { signal: v.signal }).catch(() => null).then(async (live) => {
          const all = await api<any>("/api/bnef/data", { signal: v.signal, timeoutMs: 60_000 }).catch(() => live);
          if (!found.isConnected || !all) return;
          const hits = all.rows.filter((r: any) => matches(`${r.label[0]} ${r.label[1]} ${r.source}`, q)).slice(0, 8);
          fill(found, el("div", { class: "bi-sh" }, t("Páginas e dados", "Pages and data")), ...pageRows,
            ...hits.map((r: any) => el("button", { type: "button", class: "bnef-hit", onclick: () => go({ page: "data", sub: "all" }, { q: `@${r.id}|` }) }, `${L2(r.label)} · ${r.source}`)),
            !pageRows.length && !hits.length ? el("div", { class: "bi-empty" }, t("Nenhuma página ou série com estas palavras.", "No page or series matches these words.")) : null);
        });
      }
      research(host, {});
    }

    // ---------------------------------------------------------------- paint
    function paint() {
      token++;
      exportFn = null;
      numbers = null;
      selected = null;
      relist = null;
      if (where.page === "home") home();
      else if (where.page === "themes") themesPage();
      else if (where.page === "research") researchPage();
      else buildPage(s, body);
    }

    numberKeys(v, (n) => (numbers ? numbers(n) : false));
    v.setExport(() => exportFn?.() ?? { name: "BNEF", header: [], rows: [] });
    v.tool.replaceChildren(redbar);
    v.subtitle(page && page.id !== "home" ? `${name(page)}${page.subs.length && where.sub ? ` › ${name(page.subs.find((x) => x.id === where.sub)!)}` : ""}`
      : where.page === "themes" ? t("Temas", "Themes") : where.page === "research" ? t("Pesquisa", "Research") : "Home");
    fill(main, bar, body, player);
    v.body.replaceChildren(el("div", { class: "bnef-wrap" }, side, main));
    if (filters.q.startsWith("@")) searchIn.value = ""; // a chart handed over by another page, not a search
    paintBar();
    paint();
    api<any>("/api/bi/my", { signal: v.signal }).then((d) => { saved = new Set((d?.saved ?? []).map((x: any) => (typeof x === "string" ? x : x.key))); }).catch(() => { saved = null; });
  },
});
