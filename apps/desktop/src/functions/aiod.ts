// AIOD — automated security summary in the terminal's layout: the amber security box and the crimson bar
// (Save as Note | Send | Translate ▾ … title at the right), a muted "Data generated at …" line, the amber headline,
// the lead, the session bullets, three related headlines in blue and the Market Insights bullets with linked words
// that run the function behind each fact. Worker: aiod.py, GET /api/aiod/<ticker> (template text in pt and en, no
// model) and POST /api/aiod/ai (one AI paragraph on a click, under the user's key and AI consent; never automatic).
//   <TICKER> AIOD
import { api, post, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import {
  generatedLine, insightsTitle, markdown, noteStory, pickLang, plainText, type AiNote, type Lang, type Para, type Payload,
} from "./aiod-core";
import { mailto } from "./news-core";
import { headlineText, newsPrefs, verdictOf } from "./newsai";
import { alertDialog, copyText, errText, isAbort, notesDialog } from "./newskit";
import { addNote, notesOf } from "./storynotes";
import { openStory } from "./storyreader";
import "./aiod.css";

/** Links drawn in the text colour: the peer-group name (the reference colours only the fact words blue). */
const QUIET = new Set(["IMAP", "MMAP"]);

/** The language chosen with Translate ▾, per panel (kept while the panel lives; default = the app's language). */
const chosen = new Map<number, Lang>();

register({
  name: "AIOD",
  title: ["Resumo automático do ativo", "Automated security summary"],
  aliases: ["RESUMO", "SUMM"],
  needsSecurity: true,
  usage: "<TICKER> AIOD",
  examples: ["AAPL.US AIOD", "PETR4 AIOD", "DEMO3 AIOD"],
  help: [
    "Resumo automático de uma ação da B3 ou dos EUA, escrito por modelos fixos de texto (sem IA) com os dados que o terminal já tem. Manchete e parágrafo sobre o último pregão (ou o de hoje, com o mercado aberto) contra o grupo de pares — subindústria GICS no S&P 500 ou subsetor no IBrA; quando o ativo pesa mais da metade do próprio grupo, a comparação é com os pares sem ele — e contra o S&P 500 ou o Ibovespa; nos EUA, a linha de pré-mercado ou de after-hours só dentro da janela (04:00–09:30 e 16:00–20:00 de Nova York). Três manchetes relacionadas (First Word e brapi). Panorama de mercado: variação em 52 semanas, 5 e 30 dias contra o grupo, P/L projetado (o mesmo do EE), dividend yield dos últimos 12 meses e pela taxa anual indicada, short interest da FINRA em dias de volume, faixa de dois anos e % do free float (B3: saldo de aluguel BTB, um proxy), próxima divulgação e analistas. Frases sem dado ficam de fora, nunca como zero. As palavras em azul abrem a função do fato (CHART, EE, DIV, SI, ERN, ANR, IMAP/MMAP). Salvar como nota guarda o texto nas notas de matérias (FIRS › Ações › Notas). Enviar: copiar texto ou Markdown, rascunho de e-mail, alerta, notícias do ativo, tese. Traduzir troca português/inglês sem nova consulta. ✦ Escrever parágrafo (IA), só com a sua chave e o consentimento, envia apenas as frases numeradas (dados públicos). Não é recomendação.",
    "Automated summary of a B3 or US stock, written by fixed text templates (no AI) from the data the terminal already has. Headline and paragraph on the last session (or today's, while the market is open) against the peer group — GICS sub-industry within the S&P 500 or subsector within the IBrA; when the stock is more than half of its own group it is compared with its peers without it — and against the S&P 500 or the Ibovespa; in the US, the pre-market or after-hours line only inside its window (04:00–09:30 and 16:00–20:00 New York time). Three related headlines (First Word and brapi). Market Insights: 52-week, 5-day and 30-day moves against the group, forward P/E (the same as EE), dividend yield over the last 12 months and at the indicated annual rate, FINRA short interest in days of volume, its two-year range and % of float (B3: the BTB lending balance, a proxy), next earnings and analysts. Sentences without data are left out, never shown as zero. The blue words open the function behind the fact (CHART, EE, DIV, SI, ERN, ANR, IMAP/MMAP). Save as Note keeps the text in the story notes (FIRS › Actions › Notes). Send: copy text or Markdown, e-mail draft, alert, the security's news, thesis. Translate switches Portuguese/English without a new request. ✦ Write paragraph (AI), only with your key and consent, sends just the numbered sentences (public data). Not a recommendation.",
  ],
  async render(v: View) {
    const sec = (v.ctx.security ?? "").toUpperCase();
    let d: Payload | null = null;
    let lang: Lang = pickLang(chosen.get(v.panelId), settings.lang);
    let aiBusy = false;
    let retried = false;
    let aiMsg: Partial<Record<Lang, AiNote>> = {};   // the last answer of ✦ per language (errors included)
    const host = el("div", { class: "aiod" });
    const keyTip = (n: number) => t(`tecla ${n}`, `key ${n}`);

    const text = () => (d ? plainText(d.render[lang], d.related) : "");
    const saveNote = () => {
      if (!d) return;
      const s = noteStory(d, lang);
      addNote(s, text().slice(0, 4000), d.render[lang].headline);
      toast(t(`Resumo salvo nas notas (${notesOf(s).length}) — FIRS › Ações › Notas em matérias`, `Summary saved to notes (${notesOf(s).length}) — FIRS › Actions › Notes on stories`));
    };
    const sendItems = (): MenuItem[] => {
      if (!d) return [{ label: t("Carregando…", "Loading…"), disabled: true, run: () => undefined }];
      const r = d.render[lang];
      const s = noteStory(d, lang);
      return [
        { label: t("Copiar texto", "Copy text"), run: () => void copyText(text(), t("Resumo copiado", "Summary copied")) },
        { label: t("Copiar como Markdown", "Copy as Markdown"), run: () => void copyText(markdown(r, d!.related, d!.label), t("Markdown copiado", "Markdown copied")) },
        { label: t("Rascunho de e-mail", "E-mail draft"), run: () => { window.open(mailto({ title: r.headline, summary: text(), url: null, publisher: "PersonalBB · AIOD" }), "_self"); } },
        { label: `${t("Notas deste resumo…", "Notes on this summary…")}${notesOf(s).length ? ` (${notesOf(s).length})` : ""}`, sep: true, run: () => notesDialog(v, s) },
        { label: t("Adicionar à tese (TESE) — texto copiado", "Add to thesis (TESE) — text copied"), run: () => { void copyText(text(), t("Texto copiado: cole na tese", "Text copied: paste it into the thesis")); v.run(`TESE ${sec}`); } },
        { label: t(`Criar alerta de ${sec}…`, `Create an alert on ${sec}…`), sep: true, run: () => alertDialog(v, { ticker: sec, words: d!.short, note: r.headline.slice(0, 200) }) },
        { label: t(`Notícias de ${sec} (FIRS)`, `News on ${sec} (FIRS)`), run: () => v.run(`${sec} FIRS`) },
      ];
    };
    const trItems = (): MenuItem[] => [
      { label: "Português", checked: lang === "pt", run: () => setLang("pt") },
      { label: "English", checked: lang === "en", run: () => setLang("en") },
    ];
    const setLang = (l: Lang) => {
      lang = l;
      chosen.set(v.panelId, l);
      paint();
    };
    const right = t("Resumo automático sob demanda", "Automated summary on demand");
    v.tool.replaceChildren(head(redBar({
      sec,
      acts: [actBtn(null, t("Salvar como nota", "Save as Note"), saveNote, { title: keyTip(1) }),
             menuActNoNum(t("Enviar", "Send"), sendItems, false, keyTip(2)),
             menuActNoNum(t("Traduzir", "Translate"), trItems, true, keyTip(3))],
      right: [right],
    })));
    numberKeys(v, (n) => {
      if (n === 1) return (saveNote(), true);
      if (n === 2 || n === 3) {
        setTimeout(() => (v.tool.querySelectorAll<HTMLElement>(".fa-act")[n - 1])?.click());
        return true;
      }
      if (n === 4) return (void load(true), true);
      return false;
    });

    const link = (r: { t: string; cmd?: string | null; fn?: string | null }) =>
      r.cmd ? el("a", { class: QUIET.has(r.fn ?? "") ? "aiod-l aiod-lq" : "aiod-l", role: "link", tabindex: "0", title: r.cmd, onclick: () => v.run(r.cmd!),
                        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") v.run(r.cmd!); } }, r.t) : r.t;
    const para = (p: Para) => p.map(link);

    function aiBlock(): HTMLElement | null {
      if (!d) return null;
      const note = aiMsg[lang] ?? d.ai_note?.[lang] ?? null;
      const btn = el("button", { type: "button", class: "btn sm ghost aiod-aib", disabled: aiBusy, onclick: () => void writeAi(!!note?.paragraph) },
        aiBusy ? t("Escrevendo…", "Writing…") : note?.paragraph ? t("✦ Reescrever parágrafo (IA)", "✦ Rewrite paragraph (AI)") : t("✦ Escrever parágrafo (IA)", "✦ Write paragraph (AI)"));
      if (!d.ai_key && !note?.paragraph)
        return el("div", { class: "aiod-ai" }, el("span", { class: "aiod-mut" }, t("Parágrafo opcional por IA: ", "Optional AI paragraph: ")),
          needsKeyCard("anthropic", t("Anthropic (IA)", "Anthropic (AI)"), { run: (c) => v.run(c), compact: true }));
      const kids: (HTMLElement | string)[] = [btn];
      if (note?.disabled) {
        const consent = /consent|consentimento|aceit/i.test(note.disabled);
        kids.push(el("span", { class: "aiod-mut" }, ` ${errText({ message: note.disabled })} `));
        if (consent) kids.push(el("button", { type: "button", class: "btn sm ghost", onclick: () => void import("./ai").then((m) => m.openConsent()) }, t("Ver e concordar", "Review and agree")));
      }
      const facts = new Map((note?.facts ?? []).map((f) => [f.id, f.text]));
      const body = note?.paragraph?.length ? el("p", { class: "aiod-aip" }, ...note.paragraph.flatMap((s) => [
        el("span", { class: s.unsupported ? "aiod-uns" : "", title: s.unsupported ? t("Sem fato citado", "No fact cited") : "" }, s.text),
        ...s.cites.map((c) => el("sup", { class: "aiod-cite", title: facts.get(c) ?? c }, c)), " "])) : null;
      const meta = note?.paragraph ? el("div", { class: "aiod-mut aiod-aimeta" },
        [note.note ?? t("Gerado por IA (não determinístico).", "AI-generated (not deterministic)."), note.model, note.cost != null ? `US$ ${note.cost.toFixed(4)}` : "", note.cached ? t("cache", "cached") : ""].filter(Boolean).join(" · ")) : null;
      return el("div", { class: "aiod-ai" }, el("div", {}, ...kids), body, meta);
    }

    async function writeAi(force: boolean) {
      if (!d || aiBusy) return;
      aiBusy = true;
      paint();
      const reqLang = lang;   // Translate ▾ may switch the view while the model writes: file the answer under its own language
      try {
        const got = await post<AiNote>("/api/aiod/ai", { ticker: d.ticker, lang: reqLang, force }, {}, { signal: v.signal, timeoutMs: 120_000 });
        aiMsg[reqLang] = got;
        if (d && got?.paragraph) d.ai_note = { ...(d.ai_note ?? {}), [reqLang]: got };
      } catch (e) {
        if (isAbort(e)) return;
        aiMsg[reqLang] = { disabled: errText(e) };
      } finally {
        aiBusy = false;
      }
      if (!v.signal.aborted) paint();
    }

    function paint() {
      if (!d) return;
      const r = d.render[lang];
      const tz = settings.tz;
      const rel = d.related ?? [];
      const prefs = newsPrefs();
      const errs = d.errors ?? [];
      fill(host,
        el("p", { class: "aiod-gen" }, generatedLine(d, lang, tz)),
        el("h2", { class: "aiod-h" }, r.headline),
        el("p", { class: "aiod-p" }, ...para(r.lead)),
        r.session.length ? el("ul", { class: "aiod-ul" }, ...r.session.map((p) => el("li", {}, ...para(p)))) : null,
        rel.length ? el("div", { class: "aiod-rel" }, ...rel.map((s, i) =>
          el("a", { class: "aiod-news", role: "link", tabindex: "0", title: [s.publisher, s.published_at?.slice(0, 10)].filter(Boolean).join(" · "),
                    onclick: () => openStory(v, rel, i, newsPrefs()), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") openStory(v, rel, i, newsPrefs()); } },
            ...headlineText(s.title ?? "", verdictOf(String(s.key ?? "")), prefs)))) : null,
        r.insights.length ? el("h3", { class: "aiod-h3" }, insightsTitle(lang)) : null,
        r.insights.length ? el("ul", { class: "aiod-ul aiod-ins" }, ...r.insights.map((p) => el("li", {}, ...para(p)))) : null,
        aiBlock(),
        el("div", { class: "aiod-src" },
          el("div", {}, `${lang === "en" ? "Sources" : "Fontes"}: `, d.sources.map((s) => `${lang === "en" ? s.en : s.pt} — ${s.source ?? "—"}${s.as_of ? ` (${s.as_of.slice(0, 10)})` : ""}`).join(" · ")),
          ...d.notes.map((n) => el("div", {}, lang === "en" ? n.en : n.pt)),
          ...errs.map((e) => el("div", { class: "aiod-err" }, `${lang === "en" ? e.en : e.pt}: ${errText({ message: e.error })}`))));
      v.setExport(() => ({ name: `aiod_${d!.ticker}`, header: [d!.label], rows: text().split("\n").map((x) => [x]) }));
    }

    async function load(refresh = false) {
      if (!d) loading(v, "Yahoo · FINRA · TradingView · brapi");
      try {
        const got = await api<Payload>(`/api/aiod/${encodeURIComponent(sec)}?${qs({ lang, refresh: refresh ? 1 : undefined })}`, { signal: v.signal, timeoutMs: 90_000 });
        if (v.signal.aborted) return;
        d = got;
        aiMsg = {};
        v.subtitle(d.name ?? d.short);
        v.body.replaceChildren(host);
        paint();
        v.status({ source: d.source ?? undefined, ingested: d.cached_at ?? d.generated_at, badge: d.stale ? "stale" : "fresh",
                   badgeText: d.fixture ? t("fictício", "fictional") : d.stale ? t("cache", "cached") : undefined });
        if (refresh) toast(t("Resumo atualizado", "Summary refreshed"));
        // a part that missed the deadline (a cold news wire after a start) keeps loading in the worker: look once more
        if (d.errors?.length && !retried) { retried = true; setTimeout(() => { if (!v.signal.aborted) void load(); }, 35_000); }
      } catch (e) {
        if (!isAbort(e) && !d) showError(v, e);
        else if (!isAbort(e)) toast(`${t("Não atualizou", "Not refreshed")}: ${errText(e)}`);
      }
    }

    await load();
    // the cache is 5 minutes; during a session the story moves, so look again every 5 minutes while visible
    v.every(300_000, () => load());
  },
});

/** A bar menu button without a printed number (the reference's bar has none); its key is in the tooltip. */
function menuActNoNum(label: string, items: () => MenuItem[], arrow: boolean, title: string): HTMLElement {
  const b = menuAct(null, label, items, arrow);
  b.title = title;
  return b;
}
