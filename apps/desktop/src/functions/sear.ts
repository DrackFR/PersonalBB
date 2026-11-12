// SEAR — ask a question, get a search page built for it: the question field on top, Top Results / Functions / Reference /
// FAQ tabs, then the sections the AI assembled from the terminal's own data — tables whose rows open a command (the
// number keys pick a row), the functions to use, reference notes, FAQs, headlines — each citing its sources.
// Typing a question that ends in "?" on a command line opens SEAR too. Worker: sear.py.
import { apiStream } from "../api";
import { register, registry } from "../command";
import { dateTime, t } from "../format";
import type { MenuItem } from "../menus";
import { menuAct, numberKeys } from "../screen";
import { load, save, settings } from "../state";
import { el, toast } from "../ui";
import "./sear.css";

interface Row { cells: string[]; cmd: string; score: number }
interface Item { title: string; tag: string; text: string; cmd: string; meta: { k: string; v: string }[]; kind?: Section["kind"] }
interface Section { kind: "table" | "functions" | "reference" | "faq" | "story"; title: string; fn: string; columns: { label: string; align: string }[]; rows: Row[]; items: Item[]; cites: number[] }
interface Page { q: string; answer: string; sections: Section[]; sources: { n: number; source?: string; asof?: string; what: string }[]; model?: string; cost?: number; note?: string; cached?: boolean; keptAt?: number }

/** Pages built this session, for an hour (as the worker keeps them). */
const pages = new Map<string, { at: number; page: Page }>();
const TTL = 3600_000;
/** Questions whose next render must ask the AI again (More → Search again): the worker's cache is skipped too. */
const refreshNext = new Set<string>();
/** A panel keeps its last page and the question it last asked, so restoring it (app start, reload, a workspace)
 *  shows that page instead of paying for a new AI call. Local only: these keys are not synced. */
const KEPT_KEY = "pbb.sear.pages";   // the last pages, by question and language (any panel, tab, workspace or window)
const ASKED_KEY = "pbb.sear.asked";   // questions already sent to the AI
const KEEP = 15;
/** Questions the user just asked from this screen (Enter, an example, the Search button): fetched even if asked before. */
const fetchNext = new Set<string>();
type Kept = { k: string; q: string; at: number; page: Page };
const keptOf = (k: string) => load<Kept[]>(KEPT_KEY, []).find((x) => x.k === k) ?? null;
function keep(k: string, q: string, page: Page) {
  save(KEPT_KEY, [{ k, q, at: Date.now(), page }, ...load<Kept[]>(KEPT_KEY, []).filter((x) => x.k !== k)].slice(0, KEEP));
}
const wasAsked = (k: string) => load<string[]>(ASKED_KEY, []).includes(k);
const markAsked = (k: string) => save(ASKED_KEY, [k, ...load<string[]>(ASKED_KEY, []).filter((x) => x !== k)].slice(0, 100));
const FB_KEY = "pbb.sear.feedback";
type TabKey = "top" | "functions" | "reference" | "faq";

/** The registry as the AI's function catalogue (mnemonic, title, first line of help). */
const catalogue = () => [...registry.values()]
  .filter((d) => !d.name.includes(".") && !/^\(intern/i.test(d.usage) && d.name !== "FUNDO")
  .map((d) => ({ name: d.name, title: t(...d.title), line: t(...d.help).split(/[.;:](\s|$)/)[0].slice(0, 120), sec: !!d.needsSecurity }));

/** Text with [Tn] tags turned into small source chips. */
function cited(text: string, page: Page): (string | HTMLElement)[] {
  const out: (string | HTMLElement)[] = [];
  let last = 0;
  for (const m of text.matchAll(/\[T(\d+)\]/g)) {
    out.push(text.slice(last, m.index));
    const s = page.sources.find((x) => x.n === Number(m[1]));
    out.push(el("sup", { class: "sr-cite", title: s ? `${s.source ?? "—"} · ${s.asof ?? "—"}\n${s.what}` : "" }, `T${m[1]}`));
    last = (m.index ?? 0) + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

const bars = (score: number) => el("span", { class: "sr-bars", title: t(`Relevância ${score}/5`, `Relevance ${score}/5`) },
  ...[1, 2, 3, 4, 5].map((i) => el("i", { class: i <= score ? "on" : "", style: { height: `${3 + i * 2}px` } })));

/** Small stroke icon button (thumbs up / down), drawn here so it follows the text colour. */
function thumb(up: boolean, on: boolean, disabled: boolean, run: () => void): HTMLElement {
  const b = el("button", { class: `ibtn${on ? " on" : ""}`, title: up ? t("Útil", "Helpful") : t("Não ajudou", "Not helpful"), "aria-pressed": String(on), disabled, onclick: run });
  b.innerHTML = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><g transform="${up ? "" : "translate(0 16) scale(1 -1)"}"><path d="M5 7.5V14H2.5V7.5H5ZM5 7.5L7.5 2.5C8.6 2.5 9.2 3.3 9 4.5L8.6 6.5H12.6C13.5 6.5 14.1 7.3 13.9 8.1L13 12.6C12.8 13.4 12.2 14 11.4 14H5"/></g></svg>`;
  return b;
}

register({
  name: "SEAR",
  title: ["Pesquisa com IA", "AI search"],
  usage: "SEAR <pergunta>  ·  ou digite uma pergunta terminada em ?",
  help: [
    "Faça uma pergunta e a IA monta uma página de busca para ela, no leiaute do terminal: resposta curta, tabelas com os ativos ou números que respondem (cada linha numerada abre o comando), as funções do terminal para aprofundar, notas de referência, perguntas frequentes e manchetes relacionadas — tudo a partir dos dados do próprio terminal, com as fontes citadas. Digite em qualquer linha de comando uma pergunta terminada em '?' ou 'SEAR <pergunta>'. As últimas 15 páginas ficam guardadas neste computador: reabrir uma delas não faz nova consulta (Mais → Refazer a busca consulta de novo). Requer ANTHROPIC_API_KEY.",
    "Ask a question and the AI builds a search page for it in the terminal's layout: a short answer, tables of the securities or figures that answer it (each numbered row opens its command), the terminal functions to go further, reference notes, FAQs and related headlines — all from the terminal's own data, with sources cited. Type a question ending in '?' on any command line, or 'SEAR <question>'. The last 15 pages are kept on this computer: reopening one makes no new call (More → Search again asks anew). Needs ANTHROPIC_API_KEY.",
  ],
  async render(v) {
    const q = v.ctx.tails.join(" ").trim();
    let tab: TabKey = "top";
    const key = q.toLowerCase();
    const hit = q ? pages.get(key) : undefined;
    let page: Page | null = hit && Date.now() - hit.at < TTL ? { ...hit.page, cached: true } : null;
    const lk = `${settings.lang}:${key}`;  // kept pages are per question and language
    const kept = q && !page ? keptOf(lk) : null;
    if (kept && !refreshNext.has(key)) page = { ...kept.page, cached: true, keptAt: kept.at };
    const input = el("input", { class: "field lg sr-q", value: q, spellcheck: "false", placeholder: t("Faça uma pergunta sobre mercados, ativos ou o terminal…", "Ask about markets, securities or the terminal…") }) as HTMLInputElement;
    const ask = (raw: string) => { const x = raw.trim(); if (x) { fetchNext.add(x.toLowerCase()); v.retail([x]); } };
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && input.value.trim()) { e.preventDefault(); ask(input.value); }
    });
    const tabsEl = el("div", { class: "tabs sr-tabs", role: "tablist" });
    const fbOf = (): number => { try { return Number(JSON.parse(localStorage.getItem(FB_KEY) || "{}")[q]) || 0; } catch { return 0; } };
    const fb = (up: boolean) => {
      if (!q) return;
      try { const all = JSON.parse(localStorage.getItem(FB_KEY) || "{}"); all[q] = up ? 1 : -1; localStorage.setItem(FB_KEY, JSON.stringify(all)); } catch { /* storage off */ }
      paintTabs();
      toast(up ? t("Obrigado — resposta útil", "Thanks — helpful") : t("Obrigado — vamos melhorar", "Thanks — noted"));
    };
    const more = (): MenuItem[] => [
      { label: t("Refazer a busca (nova consulta à IA)", "Search again (new AI call)"), disabled: !q, run: () => { pages.delete(key); refreshNext.add(key); v.retail([q]); } },
      // The question goes to ASK the way the top bar hands one over (read once by ASK's next render), not re-parsed.
      { label: t("Abrir no ASK (conversa)", "Open in ASK (chat)"), disabled: !q, run: () => {
        try { sessionStorage.setItem("pbb.ask.pending", q); } catch { /* storage blocked: ASK opens without it */ }
        v.run("ASK");
      } },
      { label: t("Copiar a página (texto)", "Copy the page (text)"), disabled: !page, run: () => navigator.clipboard?.writeText(v.body.innerText).then(() => toast(t("Copiado", "Copied"))) },
    ];
    const paintTabs = () => {
      const n = (k: Section["kind"][]) => page ? page.sections.filter((s) => k.includes(s.kind)).reduce((a, s) => a + (s.kind === "table" ? s.rows.length : s.items.length), 0) : 0;
      const tb = (k: TabKey, label: string, count?: number) =>
        el("button", { class: `tab${tab === k ? " on" : ""}`, role: "tab", "aria-selected": String(tab === k), disabled: !page, onclick: () => { tab = k; paintTabs(); paintBody(); } },
          count == null ? label : `${label} (${count})`);
      tabsEl.replaceChildren(
        tb("top", t("Principais resultados", "Top Results")), tb("functions", t("Funções", "Functions"), n(["functions"])),
        tb("reference", t("Referência", "Reference"), n(["reference", "story"])), tb("faq", "FAQ", n(["faq"])),
        menuAct(null, t("Mais", "More"), more), el("span", { class: "sr-gap" }),
        thumb(true, fbOf() === 1, !page, () => fb(true)), thumb(false, fbOf() === -1, !page, () => fb(false)));
    };
    v.tool.replaceChildren(el("div", { class: "fa-head sr-head" },
      el("div", { class: "sr-qbar" }, input,
        el("button", { class: "btn primary lg", title: t("Pesquisar (Enter)", "Search (Enter)"), onclick: () => ask(input.value) }, t("Pesquisar", "Search"))),
      tabsEl));
    paintTabs();
    v.body.addEventListener("keydown", (e) => {
      if (e.key === "PageDown" || e.key === "PageUp") { e.preventDefault(); v.body.scrollBy({ top: (e.key === "PageDown" ? 1 : -1) * v.body.clientHeight * 0.9 }); }
    }, { signal: v.signal });  // the body outlives this render
    // Rows with a command: the number keys 1-9 open them in order (the key is named in the row's tooltip).
    let numbered: string[] = [];
    numberKeys(v, (n) => (numbered[n - 1] ? (v.run(numbered[n - 1]), true) : false));

    const paintBody = () => {
      if (!page) return;
      const p = page;
      numbered = [];
      const show = (s: Section) => tab === "top" || (tab === "functions" && s.kind === "functions") || (tab === "reference" && (s.kind === "reference" || s.kind === "story")) || (tab === "faq" && s.kind === "faq");
      const fnLink = (s: Section) => (s.fn ? el("button", { class: "btn ghost sm mn", title: s.fn, onclick: () => v.run(s.fn) }, `${s.fn} »`) : null);
      /** Function rows: the mnemonic part of the title ("PETR4 GARCH — GARCH volatility") goes in .mn. */
      const titleOf = (it: Item): (string | HTMLElement)[] => {
        const i = it.kind === "functions" ? it.title.indexOf(" — ") : -1;
        return i > 0 ? [el("span", { class: "mn" }, it.title.slice(0, i)), it.title.slice(i)] : [it.title];
      };
      const item = (it: Item) => el("div", { class: `sr-item${it.cmd ? " link" : ""}`, onclick: it.cmd ? () => v.run(it.cmd) : undefined, title: it.cmd || undefined },
        el("div", { class: "sr-t" }, ...titleOf(it), it.tag && it.kind !== "functions" ? el("span", { class: "sr-tag" }, ` ${it.tag}`) : null),
        it.text ? el("div", { class: "sr-x" }, ...cited(it.text, p)) : null,
        it.meta.length ? el("div", { class: "sr-meta" }, ...it.meta.flatMap((m) => [el("span", { class: "sr-mk" }, m.k), el("span", { class: "sr-mv" }, m.v)])) : null);
      const section = (s: Section) => {
        if (s.kind === "table") {
          const tbl = el("table", { class: "grid sr-tbl" },
            el("thead", {}, el("tr", {}, el("th", { class: "sr-r", title: t("Relevância", "Relevance") }, t("Rel.", "Rel.")), ...s.columns.map((c) => el("th", { class: c.align === "right" ? "n" : "" }, c.label)))),
            el("tbody", {}, ...s.rows.map((r) => {
              let tip: string | undefined;
              if (r.cmd) { numbered.push(r.cmd); tip = numbered.length <= 9 ? `${r.cmd}  ·  ${t("tecla", "key")} ${numbered.length}` : r.cmd; }
              return el("tr", { class: r.cmd ? "link" : "", title: tip, onclick: r.cmd ? () => v.run(r.cmd) : undefined },
                el("td", { class: "sr-r" }, bars(r.score)),
                ...s.columns.map((c, i) => el("td", { class: c.align === "right" ? "n" : "" }, r.cells[i] ?? "")));
            })));
          return el("section", { class: "sr-sec" }, el("div", { class: "sect sr-sh" }, el("span", {}, s.title), fnLink(s)), tbl);
        }
        const tag = s.kind === "faq" ? "FAQ" : "";
        return el("section", { class: "sr-sec" },
          s.title ? el("div", { class: "sect sr-sh" }, el("span", {}, s.title), fnLink(s)) : null,
          ...s.items.map((it) => item({ ...it, tag: it.tag || tag, kind: s.kind })));
      };
      v.body.replaceChildren(el("div", { class: "sr-page" },
        tab === "top" && p.answer ? el("div", { class: "sr-item sr-ans" }, el("div", { class: "sr-t" }, t("Resposta", "Answer"), el("span", { class: "sr-tag" }, " IA")),
          el("div", { class: "sr-x" }, ...cited(p.answer, p))) : null,
        ...p.sections.filter(show).map(section),
        el("div", { class: "sr-src" },
          p.sources.length ? `${t("Fontes", "Sources")}: ` : "",
          ...p.sources.flatMap((s) => [el("span", { class: "sr-cite", title: s.what }, `T${s.n}`), ` ${s.source ?? "—"} · ${s.asof ?? "—"}   `]),
          el("div", {}, `${p.note ?? ""} ${p.model ?? ""}${p.keptAt ? t(` · página de ${dateTime(new Date(p.keptAt).toISOString())}`, ` · page from ${dateTime(new Date(p.keptAt).toISOString())}`)
            : p.cached ? t(" · guardada", " · cached") : p.cost ? ` · US$ ${p.cost.toFixed(4)}` : ""}`))));
      v.setExport(() => ({ name: `SEAR_${q.slice(0, 30)}`, header: [t("Seção", "Section"), t("Item", "Item"), t("Texto", "Text")],
        rows: p.sections.flatMap((s) => (s.kind === "table" ? s.rows.map((r) => [s.title, r.cells.join(" · "), r.cmd]) : s.items.map((i) => [s.title, i.title, i.text]))) }));
    };

    if (!q) {
      v.body.replaceChildren(el("div", { class: "sr-page" }, el("div", { class: "empty sr-empty" },
        t("Digite uma pergunta no campo acima (ou em qualquer linha de comando, terminando em ?).", "Type a question in the field above (or on any command line, ending in ?)."),
        el("div", { class: "ex" }, ...[t("quais ações do Ibovespa pagam mais dividendos?", "which Ibovespa stocks pay the most dividends?"),
                                          t("como está a curva de juros hoje?", "how does the yield curve look today?"),
                                          t("qual a margem líquida da Petrobras nos últimos anos?", "what is Petrobras' net margin over the last years?")]
          .map((x) => el("button", { class: "chip", onclick: () => { fetchNext.add(x.toLowerCase()); v.retail([x]); } }, x))))));
      input.focus();
      return;
    }
    if (page) { paintTabs(); paintBody(); return; }
    // Asked before in this panel but no page kept (the call failed or was stopped): ask again only on request.
    const refresh = refreshNext.delete(key);
    const asked = fetchNext.delete(key);
    // A question restored from a saved panel (app start, workspace, tab) that was asked before but has no kept page
    // (the call failed or was stopped) waits for the user instead of paying again on its own.
    if (!refresh && !asked && wasAsked(lk)) {
      v.body.replaceChildren(el("div", { class: "sr-page" }, el("div", { class: "empty sr-empty" },
        t("Esta pergunta não tem página guardada neste painel.", "This question has no page kept in this panel."),
        el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => { fetchNext.add(key); v.retail([q]); } }, t("Pesquisar (nova consulta à IA)", "Search (new AI call)"))))));
      return;
    }
    markAsked(lk);
    const log = el("div", { class: "sr-log" });
    v.body.replaceChildren(el("div", { class: "sr-page" }, el("div", { class: "sr-wait" }, t("Montando a página para a sua pergunta…", "Building the page for your question…")), log));
    try {
      const body = { q, lang: settings.lang === "en" ? "en" : "pt", functions: catalogue(), ...(refresh ? { refresh: true } : {}) };
      for await (const ev of apiStream("/api/ai/sear", body, { signal: v.signal })) {
        if (ev.type === "status") log.append(el("div", {}, ev.n ? el("span", { class: "sr-cite" }, `T${ev.n}`) : null, ` ${ev.text}`));
        else if (ev.type === "page") {
          page = ev as Page;
          pages.set(key, { at: Date.now(), page });
          keep(lk, q, page);
        }
        else if (ev.type === "error") throw Object.assign(new Error(ev.error), { code: (ev as any).code });
      }
      if (!page) throw new Error(t("a IA não devolveu a página", "the AI returned no page"));
      paintTabs();
      paintBody();
      v.status({ source: `IA · ${page.model ?? ""}`, base: t("dados do terminal", "terminal data"), badge: "manual", badgeText: "IA" });
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      if ((e as any)?.code === "consent_required" || (e as any)?.body?.code === "consent_required") {
        // no consent yet: say so (the question is kept; after agreeing, search again)
        const { consentLine } = await import("./ai");
        v.body.replaceChildren(el("div", { class: "sr-page" }, el("div", { class: "empty sr-empty" }, consentLine(),
          el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => { fetchNext.add(key); v.retail([q]); } }, t("Pesquisar de novo", "Search again"))))));
        return;
      }
      v.body.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha na pesquisa", "Search failed")), el("div", {}, (e as Error).message)));
    }
  },
});
