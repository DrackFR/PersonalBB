// WSL — Worksheet Sample Library (Bloomberg Image 13 1:1):
// Pure black canvas, crimson top bar (Options ▾ | Export ▾  ...  ↗ Worksheet Sample Library), secondary grey strip
// (Copy Link | Open In Launchpad | Refresh), left category tree with cobalt-blue active selection and counts, full-width
// solid bright amber "Search All Sample Worksheets" input, and dense dark cards. Each card is a worksheet of
// wsltemplates.ts: a click makes a W list of it (or opens the user's copy). The thumbnail is the sheet itself in miniature:
// its first securities with the last price and the day's change (/api/wsl/tiles), neutral until they come.
import { api, qs } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { numberKeys } from "../screen";
import { downloadCsv, el, toast } from "../ui";
import { dropZero } from "./wgrid";
import { shortDate } from "./wlist-core";
import { commandOfTemplate, copyOf, tickersOfTemplate } from "./wslopen";
import { TEMPLATES, typedTickers, type Template } from "./wsltemplates";
import "./wsl.css";

const SVG_NS = "http://www.w3.org/2000/svg";
const ROWS = 12;
const THUMB_N = ROWS * 2;
const TILE_MS = 300_000;

interface Tile { last: number | null; r1d: number | null }

const CATS: [group: string | null, key: string, pt: string, en: string][] = [
  [null, "feat", "Destaques", "Featured"],
  [null, "all", "Todos os modelos", "All Sample Worksheets"],
  ["area", "fi", "Renda fixa", "Fixed Income"],
  ["area", "eq", "Ações", "Equity"],
  ["area", "fx", "Câmbio", "FX"],
  ["area", "cmd", "Commodities", "Commodities"],
  ["area", "der", "Derivativos", "Derivatives"],
  ["area", "eco", "Econômico", "Economic"],
  ["area", "fund", "Fundos/ETF", "Funds/ETF"],
  ["area", "sf", "Estruturados", "Structured Finance"],
  ["area", "oth", "Outros", "Other"],
  ["reg", "am", "Américas", "Americas"],
  ["reg", "emea", "EMEA", "EMEA"],
  ["reg", "apac", "Ásia/Pacífico", "Asia/Pacific"],
  ["thm", "fim", "Monitoramento RF", "FI Monitoring"],
  ["thm", "idea", "Geração de ideias", "Idea Generation"],
  ["thm", "surv", "Vigilância de mercado", "Market Surveillance"],
  ["thm", "news", "Notícias e eventos", "News & Events"],
  ["thm", "esg", "ESG", "ESG"],
  ["thm", "corp", "Empresas", "Corporations"],
];

const GROUPS: Record<string, [string, string]> = {
  area: ["Áreas de interesse", "Areas of Interest"],
  reg: ["Regional", "Regional"],
  thm: ["Temático", "Thematic"],
};

// ------------------------------------------------------------------ thumbnails: the sheet in miniature

const tileMemo = new Map<string, { at: number; x: Tile }>();
let tileStamp: string | null = null;
let pending: { ids: Set<string>; p: Promise<void> } | null = null;
/** The tiles of some ids, asked together with those of the other cards on screen. Rejects when the worker fails. */
async function tilesOf(ids: string[]): Promise<Map<string, Tile>> {
  const due = ids.filter((i) => Date.now() - (tileMemo.get(i)?.at ?? 0) > TILE_MS);
  if (due.length) {
    if (!pending || pending.ids.size > 250) {
      const batch = new Set<string>();
      pending = { ids: batch, p: new Promise((r) => setTimeout(r, 80)).then(async () => {
        pending = null;
        const d = await api<any>(`/api/wsl/tiles?${qs({ ids: [...batch].join(",") })}`, { timeoutMs: 40_000 });
        tileStamp = d.fetched_at ?? null;
        const at = Date.now();
        for (const i of batch) tileMemo.set(i, { at, x: d.rows?.[i] ?? { last: null, r1d: null } });
      }) };
    }
    const mine = pending;
    due.forEach((i) => mine.ids.add(i));
    await mine.p;
  }
  return new Map(ids.map((i) => [i, tileMemo.get(i)?.x ?? { last: null, r1d: null }]));
}

const node = (tag: string, attrs: Record<string, string | number>, text?: string) => {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  if (text !== undefined) n.textContent = text;
  return n;
};
const shortSym = (id: string) => id.replace(/\.(US|IDX|CMD|FX|CRYPTO)$/, "").replace(/\.YF$/, "").replace(/^IDX_/, "").replace(/_[XF]$/, "").replace(/-USD$/, "").slice(0, 8);

/** Symbol, last, the day's change as a filled cell and as a bar; grey boxes where nothing has come (yet). */
function thumb(ids: string[], tiles: Map<string, Tile> | null): SVGSVGElement {
  const svg = node("svg", { viewBox: "0 0 220 78", class: "wsl-svg", "aria-hidden": "true" }) as SVGSVGElement;
  svg.append(node("rect", { x: 0, y: 0, width: 220, height: 3.5, class: "wsl-th-bar" }), node("rect", { x: 0, y: 4, width: 220, height: 6, class: "wsl-th-hdr" }));
  const scale = Math.max(0.01, ...ids.map((i) => Math.abs(tiles?.get(i)?.r1d ?? 0)));
  for (let k = 0; k < Math.min(THUMB_N, Math.max(ids.length, tiles ? 0 : THUMB_N)); k++) {
    const x0 = Math.floor(k / ROWS) * 110, y = 11.4 + (k % ROWS) * 5.5, id = ids[k], x = id ? tiles?.get(id) : undefined;
    if (id) svg.append(node("text", { x: x0 + 3, y: y + 4, class: "wsl-th-sym" }, shortSym(id)));
    else svg.append(node("rect", { x: x0 + 3, y: y + 1, width: 24, height: 2.6, class: "wsl-th-nil" }));
    if (x?.last != null) svg.append(node("text", { x: x0 + 62, y: y + 4, class: "wsl-th-num", "text-anchor": "end" }, num(x.last, Math.abs(x.last) < 10 ? 3 : 2)));
    else svg.append(node("rect", { x: x0 + 44, y: y + 1, width: 18, height: 2.6, class: "wsl-th-nil" }));
    const r = x?.r1d ?? null, side = r == null ? "nil" : r > 0 ? "up" : r < 0 ? "dn" : "flat";
    svg.append(node("rect", { x: x0 + 66, y, width: 20, height: 4.9, class: `wsl-th-${side}` }));
    if (r != null) {
      svg.append(node("text", { x: x0 + 85, y: y + 4, class: "wsl-th-pct", "text-anchor": "end" }, dropZero(`${r > 0 ? "+" : ""}${num(r * 100, 2)}`)));
      const w = (Math.min(1, Math.abs(r) / scale) * 9.5);
      svg.append(node("rect", { x: r > 0 ? x0 + 98 : x0 + 98 - w, y: y + 0.6, width: Math.max(0.4, w).toFixed(1), height: 3.6, class: `wsl-th-${side}` }));
    }
  }
  return svg;
}

register({
  name: "WSL",
  title: ["Biblioteca de modelos", "Worksheet Sample Library"],
  usage: "WSL [NÚMERO]",
  help: [
    "Planilhas de exemplo do PersonalBB para o W: um clique cria uma lista sua com os ativos, as colunas e os grupos do exemplo (ou abre a cópia que você já tem). As planilhas de índice trazem os membros de agora: a carteira do dia da B3 ou os membros do índice no TradingView. A miniatura é a própria planilha: os primeiros ativos com o último preço e a variação do dia (TradingView, ~15 min de atraso); cinza = sem cotação. Árvore de categorias com contagens à esquerda, busca âmbar, '<n> GO' abre o exemplo n; botão direito num cartão: outra cópia, link, função relacionada. WSL 139 marca o exemplo 139.",
    "PersonalBB's sample worksheets for W: a click makes a list of yours with the sample's securities, columns and groups (or opens the copy you already have). Index sheets hold the members of now: B3's portfolio of the day or the index's members on TradingView. The thumbnail is the sheet itself: its first securities with the last price and the day's change (TradingView, ~15 min delay); grey = no quote. Category tree with counts at the left, amber search, '<n> GO' opens sample n; right-click a card: another copy, link, related function. WSL 139 marks sample 139.",
  ],
  render(v) {
    const asked = Number(v.ctx.tails[0]);
    let sel: Template | null = TEMPLATES.find((x) => x.n === asked) ?? null;
    let cat = sel && !sel.cats.includes("feat") ? "all" : "feat";
    let q = "";
    let thumbFault = "";

    const day = (iso: string) => shortDate(iso, t("pt", "en") === "en");
    const text = (x: Template) => `${x.n} ${t(...x.title)} ${t(...x.blurb)} ${x.list} ${x.link ?? ""} ${typedTickers(x).join(" ")} ${x.members ? Object.values(x.members).join(" ") : ""}`.toLowerCase();
    const visible = () => TEMPLATES.filter((x) => (cat === "all" || x.cats.includes(cat)) && (!q || text(x).includes(q)));
    const catName = (k: string) => { const c = CATS.find(([, key]) => key === k); return c ? t(c[2], c[3]) : k; };
    const holds = (x: Template) => (x.members ? ("memb" in x.members ? x.members.memb : x.members.index) : `${typedTickers(x).length} ${t("ativos", "securities")}`);

    const open = async (x: Template, again = false) => {
      const cmd = await commandOfTemplate(x, again);
      if (cmd && !v.signal.aborted) v.run(cmd);
    };
    const link = (x: Template | null) => `WSL${x ? ` ${x.n}` : ""}`;
    const copyLink = (x: Template | null) => {
      const cmd = x && copyOf(x) ? `W @${copyOf(x)}` : link(x);
      navigator.clipboard?.writeText(cmd).then(() => toast(t(`Link copiado: ${cmd}`, `Link copied: ${cmd}`)), () => toast(t("A área de transferência recusou a cópia.", "The clipboard refused the copy.")));
    };
    const inLaunchpad = async (x: Template | null) => {
      if (!x) return v.run("LP WSL");
      const cmd = await commandOfTemplate(x);
      if (cmd && !v.signal.aborted) { v.run(`LP ${cmd}`); paint(); }
    };
    const exportData = () => ({
      name: "WSL",
      header: ["no", "title", "list", "holds", "columns", "categories", "link", "added", "description"],
      rows: visible().map((x) => [x.n, t(...x.title), x.list, holds(x), x.cols.join(" "), x.cats.filter((c) => c !== "feat").map(catName).join(" / "), x.link ?? "", x.added, t(...x.blurb)]),
    });

    // ---- Crimson top bar + secondary grey bar (Image 13)
    const redbar = el("div", { class: "wsl-redbar", role: "toolbar" },
      el("button", {
        type: "button", class: "wsl-rbtn",
        onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
          { label: t("Minha Biblioteca de Planilhas (WLIB)", "My Security Worksheet Library (WLIB)"), run: () => v.run("WLIB") },
          { label: t("Abrir o monitor (W)", "Open Watch List (W)"), run: () => v.run("W") },
          { label: t("Mostrar todos os modelos", "Show All Sample Worksheets"), sep: true, run: () => { cat = "all"; q = ""; search.value = ""; paint(); } },
          { label: t("Pesquisa ESG (BI ESG)", "ESG Research (BI ESG)"), sep: true, run: () => v.run("BI ESG") },
          { label: t("Transição energética (BNEF)", "Energy Transition (BNEF)"), run: () => v.run("BNEF") },
        ], { plain: true }),
      }, t("Opções ▾", "Options ▾")),
      el("button", {
        type: "button", class: "wsl-rbtn",
        onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
          { label: t("Exportar para o Excel (.csv)", "Export to Excel (.csv)"), run: () => downloadCsv(exportData()) },
        ], { plain: true }),
      }, t("Exportar ▾", "Export ▾")),
      el("span", { class: "wsl-sp" }),
      el("button", { type: "button", class: "wsl-rpop", title: t("Abrir no Launchpad", "Open In Launchpad"), onclick: () => v.run("LP WSL") }, "↗"),
      el("span", { class: "wsl-rtitle" }, t("Biblioteca de modelos", "Worksheet Sample Library")),
    );

    const subbar = el("div", { class: "wsl-subbar" },
      el("button", { type: "button", class: "wsl-gbtn", title: t("Copia o comando do exemplo marcado", "Copies the marked sample's command"), onclick: () => copyLink(sel) }, t("Copiar link", "Copy Link")),
      el("button", { type: "button", class: "wsl-gbtn", title: t("Abre o exemplo marcado (ou a biblioteca) numa janela própria", "Opens the marked sample (or the library) in a window of its own"), onclick: () => void inLaunchpad(sel) }, t("Abrir no Launchpad", "Open In Launchpad")),
      el("button", { type: "button", class: "wsl-gbtn", title: t("Busca de novo as cotações das miniaturas", "Fetches the thumbnails' quotes again"), onclick: () => { tileMemo.clear(); thumbFault = ""; paint(); } }, `↻ ${t("Atualizar", "Refresh")}`),
    );

    v.tool.replaceChildren(el("div", { class: "wsl-head" }, redbar, subbar));

    const nav = el("nav", { class: "wsl-nav", "aria-label": t("Categorias", "Categories") });
    const grid = el("div", { class: "wsl-grid" });
    const search = el("input", {
      class: "wsl-q",
      placeholder: t("Buscar em todos os modelos de planilhas", "Search All Sample Worksheets"),
      spellcheck: "false",
    }) as HTMLInputElement;
    search.addEventListener("input", () => { q = search.value.trim().toLowerCase(); if (q) cat = "all"; paint(); });
    search.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter") { const xs = visible(); if (xs.length === 1) void open(xs[0]); }
    });

    const count = (k: string) => (k === "all" ? TEMPLATES.length : TEMPLATES.filter((x) => x.cats.includes(k)).length);

    // Thumbnails load as their cards come into view, two members lists at a time.
    const byCard = new Map<Element, { x: Template; box: HTMLElement }>();
    let running = 0;
    const queue: { x: Template; box: HTMLElement }[] = [];
    const pump = () => {
      while (running < 2 && queue.length) {
        const job = queue.shift()!;
        running++;
        void fillThumb(job).finally(() => { running--; pump(); });
      }
    };
    async function fillThumb({ x, box }: { x: Template; box: HTMLElement }) {
      try {
        const ids = (await tickersOfTemplate(x)).slice(0, THUMB_N);
        if (v.signal.aborted || !box.isConnected) return;
        box.replaceChildren(thumb(ids, null));
        const tiles = await tilesOf(ids);
        if (v.signal.aborted || !box.isConnected) return;
        box.replaceChildren(thumb(ids, tiles));
        paintStatus();
      } catch (e) {
        if (v.signal.aborted) return;
        thumbFault = (e as Error).message;
        box.title = thumbFault;
        paintStatus();
      }
    }
    const seen = new IntersectionObserver((es) => {
      for (const e of es) {
        const job = e.isIntersecting ? byCard.get(e.target) : undefined;
        if (!job) continue;
        byCard.delete(e.target);
        seen.unobserve(e.target);
        queue.push(job);
      }
      pump();
    }, { rootMargin: "120px" });
    v.onDispose(() => { seen.disconnect(); queue.length = 0; });

    const cardMenu = (x: Template): MenuItem[] => [
      { label: copyOf(x) ? t(`Abrir a minha cópia (${copyOf(x)})`, `Open My Copy (${copyOf(x)})`) : t("Criar a lista e abrir", "Create the List and Open"), head: `${x.n}: ${t(...x.title)}`, run: () => void open(x) },
      ...(copyOf(x) ? [{ label: t("Criar outra cópia", "Create Another Copy"), run: () => void open(x, true) }] : []),
      { label: t("Abrir no Launchpad", "Open In Launchpad"), run: () => void inLaunchpad(x) },
      { label: t("Copiar link", "Copy Link"), run: () => copyLink(x) },
      ...(x.link ? [{ label: t(`Função relacionada (${x.link})`, `Related Function (${x.link})`), sep: true, run: () => v.run(x.link!) }] : []),
    ];

    function mark(x: Template | null) {
      sel = x;
      grid.querySelectorAll<HTMLElement>(".wsl-card").forEach((c) => c.classList.toggle("sel", c.dataset.n === String(x?.n)));
    }
    function paintStatus() {
      v.status({ source: thumbFault ? t("miniaturas indisponíveis", "thumbnails unavailable") : t("modelos PersonalBB · miniaturas: TradingView (~15 min)", "PersonalBB samples · thumbnails: TradingView (~15 min)"), ingested: tileStamp ?? undefined,
        base: thumbFault || `${visible().length} / ${TEMPLATES.length} ${t("modelos", "samples")}`, badge: thumbFault ? "stale" : "fresh", badgeText: thumbFault ? t("sem cotações", "no quotes") : "5 min" });
    }

    function paint() {
      let group: string | null = null;
      nav.replaceChildren(...CATS.filter(([, k]) => count(k)).flatMap(([g, k, pt, en]) => {
        const out: HTMLElement[] = [];
        if (g && g !== group) {
          group = g;
          out.push(el("div", { class: "wsl-g" }, t(...GROUPS[g])));
        }
        const pick = () => { cat = k; q = ""; search.value = ""; paint(); };
        out.push(el("div", {
          class: `wsl-c${g ? " sub" : ""}${k === cat ? " on" : ""}`,
          role: "button", tabindex: "0", "aria-pressed": String(k === cat),
          onclick: pick,
          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } },
        }, el("span", {}, t(pt, en)), el("span", { class: "wsl-cn" }, String(count(k)))));
        return out;
      }));

      const shown = visible();
      seen.disconnect();
      byCard.clear();
      queue.length = 0;
      grid.replaceChildren(...(shown.length ? shown.map((x) => {
        const typed = typedTickers(x).slice(0, THUMB_N);
        const have = typed.length && typed.every((i) => tileMemo.has(i)) ? new Map(typed.map((i) => [i, tileMemo.get(i)!.x])) : null;
        const box = el("div", { class: "wsl-thumb" }, thumb(typed, have));
        const mine = copyOf(x);
        const card = el("div", {
          class: `wsl-card${sel === x ? " sel" : ""}`,
          role: "button",
          tabindex: "0",
          "data-n": String(x.n),
          title: `${x.n}: ${t(...x.title)} — ${holds(x)}${mine ? ` · ${t("sua lista", "your list")} ${mine}` : ""}`,
          onclick: () => { mark(x); void open(x); },
          onfocus: () => mark(x),
          oncontextmenu: (e: MouseEvent) => { e.preventDefault(); mark(x); openMenu(card, cardMenu(x), { plain: true }); },
          onkeydown: (e: KeyboardEvent) => {
            if (e.target !== card) return;
            if (e.key === "Enter") { e.preventDefault(); void open(x); }
            else if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) { e.preventDefault(); openMenu(card, cardMenu(x), { plain: true }); }
          },
        },
          box,
          el("div", { class: "wsl-cbody" },
            el("div", { class: "wsl-t" }, el("span", { class: "wsl-sq" }, "▪"), ` ${x.n}: ${t(...x.title)}`),
            el("div", { class: "wsl-b" }, t(...x.blurb)),
            x.link ? el("button", { type: "button", class: "wsl-ni", title: t(`Abrir ${x.link}`, `Open ${x.link}`), onclick: (e: Event) => { e.stopPropagation(); v.run(x.link!); } }, `🔗 ${x.link}`)
              : el("div", { class: "wsl-ni muted" }, "🔗 —"),
            el("div", { class: "wsl-tags" }, [holds(x), ...x.cats.filter((c) => c !== "feat").map(catName)].join(", ")),
          ),
          el("div", { class: "wsl-f" },
            el("span", { class: "wsl-a" }, el("span", { class: `wsl-adot${mine ? " on" : ""}`, title: mine ? t("Você tem uma cópia", "You have a copy") : "" }), "PERSONALBB"),
            el("span", { class: "wsl-d" }, day(x.added)))) as HTMLElement;
        byCard.set(card, { x, box });
        seen.observe(card);
        return card;
      }) : [el("div", { class: "wsl-empty" }, t("Nenhum modelo encontrado.", "No sample worksheets match the filter."))]));
      v.setExport(exportData);
      paintStatus();
    }

    numberKeys(v, (n) => {
      const x = TEMPLATES.find((y) => y.n === n);
      if (!x) return false;
      mark(x);
      void open(x);
      return true;
    });
    const follow = () => paint();
    window.addEventListener("pbb:lists", follow);
    v.onDispose(() => window.removeEventListener("pbb:lists", follow));
    v.body.replaceChildren(el("div", { class: "wsl-wrap" }, nav, el("div", { class: "wsl-main" }, search, grid)));
    paint();
    if (sel) grid.querySelector(`[data-n="${sel.n}"]`)?.scrollIntoView({ block: "center" });
  },
});
