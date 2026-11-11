// TOP — top news in the terminal's TOP layout: red bar (All Stories · Pages ▾ · Custom Searches · Translate ▾), the
// amber <Narrow> filter with Pause, then numbered sections — the stories the AI rated most relevant, featured stories
// a page at a time, and one section per theme — with the outlet code in red and the time on the right, and the
// "Scroll Down For" bar that turns theme sections on and off. Stories open in the story reader (NSN).
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import { load, save, settings } from "../state";
import { el } from "../ui";
import { aiWanted, headlineText, newsPrefs, rankItems, rated, relClass, saveNewsPrefs, shownTr, verdictOf } from "./newsai";
import { openStory } from "./storyreader";
import "./news.css";
import "./top.css";

const SECTIONS_KEY = "pbb.top.sections";
const THEMES: [key: string, pt: string, en: string, topics: string[]][] = [
  ["mercados", "Mercados", "Markets", ["mercados", "cambio"]],
  ["empresas", "Empresas e negócios", "Companies & Deals", ["empresas"]],
  ["economia", "Economia e governo", "Eco & Gov", ["fiscal", "juros", "inflacao", "pib", "emprego", "atividade", "credito"]],
  ["regulacao", "Regulação", "Regulation", ["regulacao"]],
  ["oficial", "Fontes oficiais", "Official sources", []],
];
const FEATURED_PAGE = 10;

/** Outlet code for the red column ("VE", "FSP", "BJ"…): initials of a multi-word name, else its first letters. */
function code(publisher: string): string {
  const known: Record<string, string> = { Valor: "VE", Folha: "FSP", "Estadão": "EST", InfoMoney: "IM", g1: "G1", Exame: "EXM", CVM: "CVM", IBGE: "IBGE", BCB: "BCB" };
  if (known[publisher]) return known[publisher];
  const w = publisher.split(/\s+/).filter(Boolean);
  return (w.length > 1 ? w.map((x) => x[0]).join("") : publisher.slice(0, 3)).toUpperCase();
}

function clock(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const day = (x: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(x);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

register({
  name: "TOP",
  title: ["Principais notícias", "Top News"],
  usage: "TOP",
  help: [
    "Principais notícias no leiaute do terminal: as matérias que a IA classificou como mais relevantes (4–5), os destaques uma página por vez (◀ ▶) e uma seção por tema (mercados, empresas, economia e governo, regulação, fontes oficiais), numeradas — digite o número para abrir a matéria no leitor. <Filtrar> filtra as manchetes da página; Pausar congela a atualização (a cada minuto). Traduzir ▾ escolhe entre a tradução e o original. 'Rolar até' liga e desliga as seções. Fonte: o feed Brasil do NEWS (RSS de veículos e releases oficiais).",
    "Top news in the terminal's layout: the stories the AI rated most relevant (4–5), featured stories a page at a time (◀ ▶) and one section per theme (markets, companies, eco & gov, regulation, official sources), numbered — type the number to open the story in the reader. <Narrow> filters the page's headlines; Pause freezes the refresh (every minute). Translate ▾ picks the translation or the original. 'Scroll Down For' turns sections on and off. Source: NEWS's Brazil feed (outlet RSS and official releases).",
  ],
  async render(v) {
    const prefs = newsPrefs();
    let narrow = "";
    let paused = false;
    let featured = 0;
    let groups: any[] = [];
    const on = new Set<string>(load<string[]>(SECTIONS_KEY, THEMES.map(([k]) => k)));
    const pages = (): MenuItem[] => [
      { label: t("Principais notícias (TOP)", "Top news (TOP)"), checked: true, run: () => {} },
      { label: t("Notícias do mercado — Brasil (NEWS)", "Market news — Brazil (NEWS)"), run: () => v.run("NEWS") },
      { label: t("EUA (NEWS US)", "US (NEWS US)"), run: () => v.run("NEWS US") },
      { label: t("Cripto (NEWS CRYPTO)", "Crypto (NEWS CRYPTO)"), run: () => v.run("NEWS CRYPTO") },
      { label: t("Documentos CVM (NEWS DOCS)", "CVM filings (NEWS DOCS)"), run: () => v.run("NEWS DOCS") },
    ];
    const searches = (): MenuItem[] => THEMES.filter(([, , , tp]) => tp.length).map(([, pt, en, tp]) => ({ label: t(pt, en), run: () => v.run(`NEWS ${tp.map((x) => `T:${x}`).join(" ")}`) }));
    const translate = (): MenuItem[] => [
      { label: t("Mostrar a tradução", "Show the translation"), checked: prefs.translate, run: () => { saveNewsPrefs({ translate: true }); v.retail(v.ctx.tails); } },
      { label: t("Mostrar o original", "Show the original"), checked: !prefs.translate, run: () => { saveNewsPrefs({ translate: false }); v.retail(v.ctx.tails); } },
      { label: t("Classificar a relevância com IA", "Rate relevance with AI"), sep: true, checked: prefs.rate, run: () => { saveNewsPrefs({ rate: !prefs.rate }); v.retail(v.ctx.tails); } },
    ];
    const input = el("input", { class: "field top-narrow", placeholder: t("<Filtrar>", "<Narrow>"), spellcheck: "false" }) as HTMLInputElement;
    input.addEventListener("input", () => { narrow = input.value.trim().toLowerCase(); draw(); });
    input.addEventListener("keydown", (e) => e.stopPropagation());
    const pause = el("button", { class: "btn sm top-pause", onclick: () => {
      paused = !paused;
      pause.replaceChildren(paused ? "▶ " : "❚❚ ", paused ? t("Continuar", "Resume") : t("Pausar", "Pause"));
      if (!paused) draw();
    } }, "❚❚ ", t("Pausar", "Pause"));
    v.tool.replaceChildren(head(
      redBar({ acts: [actBtn(null, t("Todas as notícias", "All Stories"), () => v.run("NEWS")), menuAct(null, t("Páginas", "Pages"), pages),
                      menuAct(null, t("Buscas salvas", "Custom Searches"), searches, false), menuAct(null, t("Traduzir", "Translate"), translate)] }),
      el("div", { class: "top-line" }, input, pause)));

    const dateEl = el("span", { class: "top-date" }, new Intl.DateTimeFormat(settings.lang === "en" ? "en-GB" : "pt-BR", { timeZone: settings.tz, weekday: "short", day: "2-digit", month: "short", year: "numeric" }).format(new Date()).replace(/[.,]/g, "").toUpperCase());
    const seg = el("span", { class: "top-clock" });
    const stamp = () => {
      const p = new Intl.DateTimeFormat("en-GB", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date()).split(":");
      seg.replaceChildren(...p.map((x) => el("b", {}, x)));
    };
    const dayRow = el("div", { class: "top-day" }, dateEl, el("span", { class: "top-today cap" }, t("Hoje", "Today")), el("span", { class: "top-sp" }),
      el("span", { class: "cap" }, t("Atualizado", "Updated")), seg);
    stamp();
    v.tool.append(dayRow);
    let shown: any[] = [];
    numberKeys(v, (n) => (shown[n - 1] ? (openStory(v, shown, n - 1, prefs), true) : false));
    const keep = (x: any) => !narrow || `${x.title} ${shownTr(verdictOf(x.key), prefs)}`.toLowerCase().includes(narrow);
    const score = (x: any) => rated(verdictOf(x.key), prefs)?.score ?? 0;

    function draw() {
      const s = v.body.scrollTop;
      shown = [];
      const row = (g: any) => {
        shown.push(g);
        const i = shown.length - 1;
        const vd = verdictOf(g.key);
        const rv = rated(vd, prefs);
        const meta = [code(g.publisher ?? ""), clock(g.published_at ?? g.latest)].filter(Boolean).join(" · ");
        return el("div", { class: `top-row ${relClass(rv)}`, role: "button", onclick: () => openStory(v, shown, i, prefs), title: rv?.why ? `${rv.score}/5 — ${rv.why}` : g.title },
          el("span", { class: "top-n nmark" }, `${i + 1})`),
          el("div", { class: "top-body" },
            el("div", { class: `top-hl ${relClass(rv)}` }, ...headlineText(g.title, vd, prefs)),
            el("div", { class: "top-sum" }, g.summary ? `${String(g.summary).slice(0, 400)} ` : "", el("span", { class: "top-src", title: g.publisher }, meta))));
      };
      const list = groups.filter(keep);
      const ranked = [...list].sort((a, b) => score(b) - score(a) || (Date.parse(b.latest) || 0) - (Date.parse(a.latest) || 0));
      const topSet = ranked.filter((g) => score(g) >= 4).slice(0, 6);
      const used = new Set(topSet.map((g) => g.key));
      const rest = ranked.filter((g) => !used.has(g.key));
      const pagesN = Math.max(1, Math.ceil(Math.min(rest.length, 30) / FEATURED_PAGE));
      featured = Math.min(featured, pagesN - 1);
      const feat = rest.slice(featured * FEATURED_PAGE, (featured + 1) * FEATURED_PAGE);
      feat.forEach((g) => used.add(g.key));
      const pager = (label: string, cur: number, n: number, go: (k: number) => void, more?: () => void, count = 0) =>
        el("div", { class: "top-sh" }, el("span", {}, label),
          n > 1 ? el("span", { class: "top-pg" },
            el("button", { class: "ibtn sm top-arr", disabled: cur === 0, onclick: () => go(cur - 1) }, "◀"),
            ` ${cur + 1} ${t("de", "of")} ${n} `,
            el("button", { class: "ibtn sm top-arr", disabled: cur >= n - 1, onclick: () => go(cur + 1) }, "▶")) : null,
          more ? el("span", { class: "top-more", role: "button", onclick: more }, `${t("Mais", "More")} »`) : null,
          el("span", { class: "top-cnt" }, count ? String(count) : ""));
      const sections: HTMLElement[] = [];
      if (topSet.length) sections.push(pager(t("Principais notícias selecionadas pela IA", "Top Stories Selected by AI"), 0, 1, () => {}, () => v.run("NEWS"), topSet.length), ...topSet.map(row));
      if (feat.length) sections.push(pager(t("Destaques", "Featured Stories"), featured, pagesN, (k) => { featured = k; draw(); }, () => v.run("NEWS"), feat.length), ...feat.map(row));
      for (const [k, pt, en, topics] of THEMES) {
        if (!on.has(k)) continue;
        const items = list.filter((g) => !used.has(g.key) && (topics.length ? g.topics.some((x: string) => topics.includes(x)) : g.kind === "oficial")).slice(0, 8);
        if (!items.length) continue;
        items.forEach((g) => used.add(g.key));
        sections.push(pager(t(pt, en), 0, 1, () => {}, () => v.run(topics.length ? `NEWS ${topics.map((x) => `T:${x}`).join(" ")}` : "NEWS OFICIAL"), items.length), ...items.map(row));
      }
      const foot = el("div", { class: "top-foot" }, el("span", { class: "top-fl" }, t("Rolar até:", "Scroll Down For:")),
        ...THEMES.map(([k, pt, en]) => el("label", { class: "top-ck" },
          el("input", { type: "checkbox", class: "switch", checked: on.has(k), onchange: (e: Event) => { (e.target as HTMLInputElement).checked ? on.add(k) : on.delete(k); save(SECTIONS_KEY, [...on]); draw(); } }),
          ` ${t(pt, en)}`)));
      v.body.replaceChildren(el("div", { class: "top-wrap" },
        el("div", { class: "top-page", "data-stories": "" }, ...(sections.length ? sections : [el("div", { class: "empty" }, t("Nenhuma notícia (a primeira coleta leva ~1 min).", "No news yet (the first poll takes ~1 min)."))])),
        foot));
      v.body.scrollTop = s;
      v.setExport(() => ({ name: "top", header: ["n", "manchete", "traducao", "fonte", "hora", "relevancia", "url"],
        rows: shown.map((g, i) => [i + 1, g.title, shownTr(verdictOf(g.key), prefs), g.publisher, g.published_at ?? g.latest, score(g) || "", g.url]) }));
    }

    const refresh = async (first: boolean) => {
      if (paused && !first) return;
      try {
        const d = await api(`/api/news?${qs({ limit: 200 })}`, { signal: v.signal });
        groups = d.groups ?? [];
        stamp();
        draw();
        v.status({ source: t(`${(d.sources ?? []).filter((s: any) => s.enabled).length} fontes`, `${(d.sources ?? []).filter((s: any) => s.enabled).length} sources`),
                   base: `${d.total_groups ?? groups.length} ${t("notícias", "stories")}`, badge: "fresh", badgeText: t("ao vivo", "live") });
        if (aiWanted(prefs)) rankItems(groups.map((g) => ({ id: g.key, title: g.title, summary: g.summary, source: g.publisher })), v.signal, () => { if (!paused) draw(); });
      } catch (e) {
        if (first) v.body.replaceChildren(el("div", { class: "err" }, String((e as Error).message ?? e)));
      }
    };
    v.body.replaceChildren(el("div", { class: "skeleton" }, el("div"), el("div"), el("div")));
    await refresh(true);
    const timer = setInterval(() => refresh(false), 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});
