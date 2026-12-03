// BRIEF — the morning brief, in the layout of a terminal's morning edition: a thin crimson strip (Alerts ▾ | Customize |
// Archive ▾ | ◂ ▸ … the title at the right), a rail of sections at the left, and one scrolling reading column: the hero
// (one big word and three short lines over a generated chart of the lead index, or the lead story's picture), "Listen to
// the brief" (the system's synthetic voice), then the sections with caps headers and a rule, prose paragraphs with white
// lead-ins and amber linked phrases (each opens its story in the reader), a dual-axis chart floated right and Coming
// Today's table. Own wording, no third-party names. Worker: briefing.py — GET /api/brief (reads only), POST
// /api/brief/build (the screen asks for today's edition when there is none), /settings, /ai (rewrite on a click),
// /translate; GET /api/brief/archive and /api/brief/<id>.
import { API_BASE, api, post, qs } from "../api";
import { register } from "../command";
import { bilingual, date as fmtDate, dateTime, num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { numberKeys } from "../screen";
import { load, save, settings as app } from "../state";
import type { View } from "../types";
import { el, fill, showError, toast } from "../ui";
import {
  archiveGroups, chartGeom, dayShort, heroPath, hm, jobProgress, minutesText, monthName, moveSection, needsBuild, parseTails, partText, pick,
  pinAfterEdit, railIds, showsBuilt, shownHero, shownSections, speechPlan, speechSeconds, stepChunks, voiceFor, xBands,
  type Body, type BriefSettings, type Chart, type EditionRow, type Item, type Lang, type Pair, type Paragraph, type Payload, type Section,
  type SpeechStep, type Table,
} from "./brief-core";
import { check, docDialog, field, select } from "./docdialog";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import "./brief.css";

interface Prefs { rate: number; voice: string | null; ai: boolean }
const PREFS_KEY = "pbb.brief.prefs";
const RATES = [0.8, 0.9, 1, 1.1, 1.25, 1.5];
const REGION_NAMES: Record<string, Pair> = { BR: ["Brasil", "Brazil"], NA: ["Américas", "Americas"], EMEA: ["Europa, Oriente Médio e África", "Europe, Middle East and Africa"], APAC: ["Ásia-Pacífico", "Asia Pacific"] };
const SOURCE_NAMES: Record<string, Pair> = {
  stories: ["notícias", "news"], opinions: ["opinião", "opinion"], themes: ["temas", "themes"], calendar: ["agenda", "calendar"],
  signals: ["sinais do KRNS", "KRNS signals"], quotes: ["cotações", "quotes"], spark: ["gráfico do herói", "hero chart"], ipe: ["fatos relevantes (CVM)", "material facts (CVM)"],
  watch: ["resultados da sua lista", "your list's earnings"],
};
// shorter names for the rail (168 px), the section header keeps the full one
const RAIL_SHORT: Record<string, Pair> = { press: ["Na imprensa", "In the press"] };
const NS = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, at: Record<string, string | number>, ...kids: (SVGElement | string)[]): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(at)) e.setAttribute(k, String(v));
  for (const k of kids) e.append(k);
  return e;
}
const speakerIcon = () => svg("svg", { viewBox: "0 0 16 16", width: 15, height: 15, "aria-hidden": "true", class: "brf-spk" },
  svg("path", { d: "M2 6h3l4-3v10l-4-3H2z", fill: "none", stroke: "currentColor", "stroke-width": 1.3, "stroke-linejoin": "round" }),
  svg("path", { d: "M11 5.5a3.5 3.5 0 0 1 0 5M12.8 3.6a6 6 0 0 1 0 8.8", fill: "none", stroke: "currentColor", "stroke-width": 1.3, "stroke-linecap": "round" }));

register({
  name: "BRIEF",
  title: ["Briefing da manhã", "Morning Brief"],
  aliases: ["DAYB", "MORN"],
  ownTab: true,
  tails: ["PT", "EN"],
  usage: "BRIEF [PT|EN] [AAAA-MM-DD]",
  examples: ["BRIEF", "BRIEF EN"],
  help: [
    "Briefing da manhã: uma edição por dia em seções (Precisa saber, Hoje na agenda, Visão macro, Opinião, Destaques da imprensa, Américas, Europa/EMEA, Ásia-Pacífico, Brasil, Commodities, Empresas, IA, ESG, Bom saber), montada sem IA a partir das notícias, da agenda econômica, dos sinais do KRNS e das cotações que o terminal já coleta. Cada parágrafo começa com um destaque em branco; os trechos em âmbar abrem a matéria no leitor. Ao abrir, se ainda não houver edição de hoje no idioma, o terminal monta uma (um a dois minutos na primeira vez). Ouvir o briefing lê a edição com a voz do sistema (no Windows, instale a voz em português em Configurações → Hora e idioma → Fala). Alertas ▾: montar todo dia na hora escolhida, entregar na caixa de entrada (WATCH), avisar quando ficar pronto, montar agora, reescrever com IA (opcional, sua chave e o teto diário) e traduzir manchetes. Personalizar: seções e ordem, regiões, idioma, janela de notícias. Arquivo ▾: as edições anteriores. Teclas 1–14 levam às seções; BRIEF EN abre a edição em inglês, BRIEF 2026-12-02 a de um dia.",
    "Morning brief: one edition a day in sections (Need to Know, Coming Today, Macro View, Opinion, Leading in the press, Americas, Europe/EMEA, Asia Pacific, Brazil, Commodities, Companies, AI, ESG, Nice to Know), assembled without AI from the news, the economic calendar, the KRNS signals and the quotes the terminal already collects. Each paragraph starts with a white lead-in; the amber phrases open the story in the reader. On opening, when there is no edition of today in the language yet, the terminal builds one (one to two minutes the first time). Listen to the brief reads the edition with the system voice (on Windows, add a voice for the language in Settings → Time & language → Speech). Alerts ▾: build every day at the chosen hour, file it in the inbox (WATCH), notify when ready, build now, rewrite with AI (optional, your key and the daily ceiling) and translate headlines. Customize: sections and their order, regions, language, news window. Archive ▾: past editions. Keys 1–14 jump to the sections; BRIEF EN opens the English edition, BRIEF 2026-12-02 a given day's.",
  ],
  async render(v: View) {
    const sig = v.signal;
    const tails = parseTails(v.ctx.tails);
    const prefs: Prefs = { rate: 1, voice: null, ai: true, ...load<Partial<Prefs>>(PREFS_KEY, {}) };
    const ui: Lang = app.lang === "en" ? "en" : "pt";
    const st = { d: null as Payload | null, id: null as number | null, day: tails.day ?? null, lang: (tails.lang ?? ui) as Lang,
                 asked: false, polling: false, follow: false, active: 0, err: "" };
    const blobs: string[] = [];
    const picUrls = new Map<string, string>();   // news item key → its picture's blob URL (one per picture, freed on dispose)
    const timers = new Set<number>();
    v.onDispose(() => { blobs.forEach((u) => URL.revokeObjectURL(u)); timers.forEach((x) => clearTimeout(x)); });

    const strip = el("div", { class: "brf-strip", role: "toolbar" });
    const rail = el("nav", { class: "brf-rail", "aria-label": t("Seções", "Sections") });
    const railSel = el("select", { class: "field sm brf-railsel", "aria-label": t("Seções", "Sections") }) as HTMLSelectElement;
    const main = el("div", { class: "brf-main", tabindex: "0" });
    const root = el("div", { class: "brf" }, rail, el("div", { class: "brf-col" }, railSel, main));
    v.tool.replaceChildren(strip);
    v.body.replaceChildren(root);
    v.subtitle(t("Briefing da manhã", "Morning Brief"));
    const ro = new ResizeObserver(() => {
      const w = root.clientWidth;
      // narrow: the text beside a floated chart would run under ~380 px, so the chart goes under its paragraph's flow
      root.classList.toggle("brf-narrow", w < 900);
      root.classList.toggle("brf-tiny", w < 560);
    });
    ro.observe(root);
    v.onDispose(() => ro.disconnect());

    // ------------------------------------------------------------ data
    const query = () => (st.id ? { id: st.id } : { lang: st.lang, day: st.day ?? undefined });
    const later = (fn: () => void, ms: number) => { const x = window.setTimeout(() => { timers.delete(x); fn(); }, ms); timers.add(x); };

    async function reload() {
      try {
        const d = await api<Payload>(`/api/brief?${qs(query())}`, { signal: sig, timeoutMs: 30_000 });
        if (sig.aborted) return;
        apply(d);
        const explicit = !!(st.id || st.day);
        if (needsBuild(d, st.asked, explicit)) {
          st.asked = true;
          await build(true);
        } else if (d.status.job.state === "running") poll();
      } catch (e) {
        if (sig.aborted || (e as any)?.name === "AbortError") return;
        if (st.d) toast(e instanceof Error ? bilingual(e.message) : String(e));
        else showError(v, e);
      }
    }

    async function build(auto: boolean) {
      try {
        const d = await post<Payload>("/api/brief/build", { lang: st.d?.lang ?? st.lang, auto }, {}, { signal: sig, timeoutMs: 30_000 });
        if (sig.aborted) return;
        apply(d);
        if (!auto) st.follow = true;   // the user asked for it: show the new edition when it is ready
        poll();
      } catch (e) {
        if (!sig.aborted) toast(e instanceof Error ? bilingual(e.message) : String(e));
      }
    }

    function poll() {
      if (st.polling) return;
      st.polling = true;
      const tick = async () => {
        if (sig.aborted) return;
        try {
          const d = await api<Payload>(`/api/brief?${qs({ lang: st.d?.lang ?? st.lang })}`, { signal: sig, timeoutMs: 20_000 });
          if (sig.aborted) return;
          if (d.status.job.state === "running" || d.status.busy) {
            st.d = { ...(st.d ?? d), status: d.status };
            paintProgress();
            later(tick, 1500);
            return;
          }
          st.polling = false;
          if (d.status.job.state === "failed" && d.status.job.note) toast(bilingual(d.status.job.note));
          const show = showsBuilt(!!(st.id || st.day), st.follow, d.status.job);
          st.follow = false;
          if (show) { st.id = null; st.day = null; apply(d); } else paintProgress();
        } catch {
          later(tick, 4000);
        }
      };
      later(tick, 1200);
    }

    function apply(d: Payload) {
      const prevId = st.d?.edition?.id;
      st.d = d;
      if (d.edition?.id !== prevId) stopAudio();
      paint();
    }

    const setPrefs = (p: Partial<Prefs>) => { Object.assign(prefs, p); save(PREFS_KEY, prefs); };
    const saveSettings = async (patch: Partial<BriefSettings>) => {
      try {
        const d = await post<Payload>("/api/brief/settings", patch, {}, { signal: sig });
        if (!sig.aborted) { st.d = { ...d, edition: st.d?.edition ?? d.edition, prev_id: st.d?.prev_id ?? d.prev_id, next_id: st.d?.next_id ?? d.next_id }; paintStrip(); }
      } catch (e) { toast(e instanceof Error ? bilingual(e.message) : String(e)); }
    };
    const goto = (id: number | null) => { st.id = id; st.day = null; void reload(); };
    // after a rewrite or translation: stay on that edition only when one was picked (the latest keeps following new ones)
    const pin = (id: number) => { Object.assign(st, pinAfterEdit(st, id)); };

    // ------------------------------------------------------------ strip
    const sBtn = (label: string, run: (a: HTMLElement) => void, o: { disabled?: boolean; title?: string; on?: boolean; menu?: boolean; nav?: boolean } = {}) =>
      el("button", { type: "button", class: `brf-sb${o.on ? " on" : ""}${o.nav ? " nav" : ""}`, disabled: o.disabled, title: o.title, "aria-haspopup": o.menu ? "menu" : undefined,
                     onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label);

    function paintStrip() {
      const d = st.d, ed = d?.edition, s = d?.settings;
      const elang = (ed?.lang ?? d?.lang ?? ui) as Lang;
      const right = el("span", { class: "brf-st-title" },
        ed ? `${fmtDate(ed.day)}${ed.rev > 1 ? ` · rev ${ed.rev}` : ""} · ${elang.toUpperCase()}` : "",
        ed?.ai && prefs.ai ? el("span", { class: "brf-chip" }, t("IA", "AI")) : null,
        d?.status.fixture ? el("span", { class: "brf-chip fx" }, "FIXTURE") : null,
        el("b", {}, t("Briefing da manhã", "Morning Brief")));
      fill(strip,
        sBtn(t("Alertas", "Alerts"), (a) => openMenu(a, alertItems(), { plain: true, cls: "brf-menu" }), { disabled: !s, menu: true, title: t("Alertas e montagem da edição", "Alerts and building the edition") }),
        el("span", { class: "brf-sep" }),
        sBtn(t("Personalizar", "Customize"), () => customize(), { disabled: !s }),
        el("span", { class: "brf-sep" }),
        sBtn(t("Arquivo", "Archive"), (a) => void archiveMenu(a), { menu: true, title: t("Edições anteriores", "Past editions") }),
        el("span", { class: "brf-sep" }),
        sBtn("◂", () => goto(d!.prev_id), { disabled: !d?.prev_id, title: t("Edição anterior", "Previous edition"), nav: true }),
        sBtn("▸", () => (d?.next_id ? goto(d.next_id) : undefined), { disabled: !d?.next_id, title: t("Próxima edição", "Next edition"), nav: true }),
        ed?.ai ? sBtn(prefs.ai ? t("Texto com IA", "AI text") : t("Texto sem IA", "No-AI text"), () => { setPrefs({ ai: !prefs.ai }); paint(); },
                      { on: prefs.ai, title: t("Alterna entre o texto montado sem IA e a reescrita por IA", "Switch between the no-AI text and the AI rewrite") }) : null,
        el("span", { class: "brf-grow" }),
        right);
    }

    function alertItems(): MenuItem[] {
      const d = st.d!, s = d.settings, ed = d.edition;
      const foreign = ed?.body?.items.some((it) => it.lang !== ed.lang && !it.title_tr) ?? false;
      const hh = `${String(s.hour).padStart(2, "0")}:00`;
      return [
        { label: t(`Montar todo dia às ${hh}`, `Build every day at ${hh}`), checked: s.enabled, run: () => void saveSettings({ enabled: !s.enabled }) },
        { label: t("Entregar na caixa de entrada (WATCH)", "File it in the inbox (WATCH)"), checked: s.inbox, run: () => void saveSettings({ inbox: !s.inbox }) },
        { label: t("Avisar quando ficar pronto", "Notify when ready"), checked: s.notify, run: () => void toggleNotify(!s.notify) },
        { label: t("Montar agora", "Build now"), sep: true, run: () => void build(false), disabled: d.status.busy || d.status.job.state === "running" },
        { label: t("Reescrever com IA (sua chave)", "Rewrite with AI (your key)"), run: () => void rewrite(), disabled: !ed },
        { label: t("Traduzir manchetes de outro idioma", "Translate headlines in another language"), run: () => void translate(), disabled: !foreign },
        { label: t("Abrir a caixa de entrada (WATCH)", "Open the inbox (WATCH)"), sep: true, run: () => v.run("WATCH") },
      ];
    }

    async function toggleNotify(on: boolean) {
      if (on && typeof Notification !== "undefined" && Notification.permission === "default") {
        try { await Notification.requestPermission(); } catch { /* the WebView may not offer it: in-app notices */ }
      }
      await saveSettings({ notify: on });
    }

    async function rewrite() {
      const ed = st.d?.edition;
      if (!ed) return;
      toast(t("Reescrevendo com IA…", "Rewriting with AI…"));
      try {
        const d = await post<Payload>("/api/brief/ai", { id: ed.id }, {}, { signal: sig, timeoutMs: 600_000 });
        if (sig.aborted) return;
        if (d.disabled) { toast(bilingual(d.disabled), 6000); return; }
        setPrefs({ ai: true });
        pin(ed.id);
        apply(d);
        const c = d.result?.cost;
        toast(t(`Reescrita pronta${c != null ? ` · US$ ${num(c, 4)}` : ""}`, `Rewrite ready${c != null ? ` · US$ ${num(c, 4)}` : ""}`));
      } catch (e) { if (!sig.aborted) toast(e instanceof Error ? bilingual(e.message) : String(e), 6000); }
    }

    async function translate() {
      const ed = st.d?.edition;
      if (!ed) return;
      toast(t("Traduzindo manchetes…", "Translating headlines…"));
      try {
        const d = await post<Payload>("/api/brief/translate", { id: ed.id }, {}, { signal: sig, timeoutMs: 600_000 });
        if (sig.aborted) return;
        if (d.disabled) { toast(bilingual(d.disabled), 6000); return; }
        pin(ed.id);
        apply(d);
        toast(t(`${d.result?.translated ?? 0} manchetes traduzidas`, `${d.result?.translated ?? 0} headlines translated`));
      } catch (e) { if (!sig.aborted) toast(e instanceof Error ? bilingual(e.message) : String(e), 6000); }
    }

    async function archiveMenu(anchor: HTMLElement) {
      let rows: EditionRow[] = [];
      try {
        rows = (await api<{ items: EditionRow[] }>(`/api/brief/archive?${qs({ limit: 90 })}`, { signal: sig })).items;
      } catch (e) { toast(e instanceof Error ? bilingual(e.message) : String(e)); return; }
      if (sig.aborted) return;
      const cur = st.d?.edition?.id;
      const items: MenuItem[] = [{ label: t("Edição mais recente", "Latest edition"), run: () => { st.id = null; st.day = null; void reload(); } }];
      for (const g of archiveGroups(rows)) {
        g.rows.forEach((r, i) => items.push({
          head: i === 0 ? monthName(g.month, ui) : undefined, sep: i === 0, checked: r.id === cur,
          label: `${dayShort(r.day, ui)}${r.rev > 1 ? ` (${t("rev", "rev")} ${r.rev})` : ""} · ${r.lang.toUpperCase()} · ${r.hero ?? "—"}${r.lines[0] ? ` — ${r.lines[0].length > 64 ? `${r.lines[0].slice(0, 63)}…` : r.lines[0]}` : ""}${r.ai_done ? ` · ${t("IA", "AI")}` : ""}`,
          run: () => goto(r.id),
        }));
      }
      if (!rows.length) items.push({ label: t("Nenhuma edição guardada ainda", "No stored edition yet"), run: () => undefined, disabled: true });
      openMenu(anchor, items, { plain: true, cls: "brf-menu brf-arch" });
    }

    function customize() {
      const d = st.d!;
      const s = d.settings;
      let order = s.sections.map((x) => ({ ...x }));
      const names = new Map(d.sections.map((x) => [x.id, pick(x.title, ui)]));
      const list = el("div", { class: "brf-cz-list" });
      const paintList = () => fill(list, ...order.map((x) => {
        const c = check(names.get(x.id) ?? x.id, x.on);
        c.box.addEventListener("change", () => { x.on = c.box.checked; });
        return el("div", { class: "brf-cz-row" }, c.row,
          el("button", { type: "button", class: "btn sm ghost", title: t("Subir", "Move up"), onclick: () => { order = moveSection(order, x.id, -1); paintList(); } }, "↑"),
          el("button", { type: "button", class: "btn sm ghost", title: t("Descer", "Move down"), onclick: () => { order = moveSection(order, x.id, 1); paintList(); } }, "↓"));
      }));
      paintList();
      const regs = d.regions.map((r) => ({ r, c: check(pick(REGION_NAMES[r] ?? [r, r], ui), s.regions.includes(r)) }));
      const langSel = select(s.lang, [["pt", "Português"], ["en", "English"]]);
      const content = select(s.content, [["numbers", t("Sem IA: manchetes e números", "No AI: headlines and numbers")], ["ai", t("Reescrever com IA (sua chave, teto diário)", "Rewrite with AI (your key, daily ceiling)")]]);
      const hour = select(String(s.hour), Array.from({ length: 24 }, (_, h) => [String(h), `${String(h).padStart(2, "0")}:00`] as [string, string]));
      const hoursOpt = (lo: number, hi: number) => Array.from({ length: hi - lo + 1 }, (_, i) => [String(lo + i), `${lo + i} h`] as [string, string]);
      const wmin = select(String(s.window_min_h), hoursOpt(4, 48));
      const wmax = select(String(s.window_max_h), hoursOpt(6, 72));
      const enabled = check(t("Montar todo dia na hora escolhida (com o PersonalBB aberto)", "Build every day at the chosen hour (while PersonalBB is open)"), s.enabled);
      const inbox = check(t("Entregar a edição agendada na caixa de entrada (WATCH)", "File the scheduled edition in the inbox (WATCH)"), s.inbox);
      const notify = check(t("Avisar quando a edição agendada ficar pronta", "Notify when the scheduled edition is ready"), s.notify);
      const watch = check(t("Incluir resultados de hoje da sua lista e carteira (torna a edição pessoal)", "Include today's earnings of your list and holdings (makes the edition personal)"), s.include_watch);
      docDialog(v, t("Personalizar o briefing", "Customize the brief"), [
        el("div", { class: "brf-cz" },
          el("div", { class: "brf-cz-col" }, el("div", { class: "dd-lbl" }, t("Seções e ordem", "Sections and order")), list),
          el("div", { class: "brf-cz-col" },
            el("div", { class: "dd-lbl" }, t("Regiões das manchetes e da agenda", "Regions of the headlines and the calendar")), ...regs.map((x) => x.c.row),
            field(t("Idioma da edição agendada", "Scheduled edition language"), langSel, t("ao abrir, o BRIEF mostra a do idioma do terminal", "on opening, BRIEF shows the one in the app's language")),
            field(t("Texto", "Text"), content),
            field(t("Hora", "Hour"), hour),
            field(t("Janela mínima", "Shortest window"), wmin, t("horas de notícias, no mínimo", "hours of news, at least")),
            field(t("Janela máxima", "Longest window"), wmax, t("desde a edição anterior, até este limite", "since the previous edition, up to this")),
            enabled.row, inbox.row, notify.row, watch.row)),
      ], [
        { label: t("Cancelar", "Cancel"), run: () => undefined },
        { label: t("Salvar", "Save"), primary: true, run: async () => {
          const regions = regs.filter((x) => x.c.box.checked).map((x) => x.r);
          if (!regions.length) throw new Error(t("Escolha ao menos uma região", "Pick at least one region"));
          if (notify.box.checked && !s.notify && typeof Notification !== "undefined" && Notification.permission === "default") {
            try { await Notification.requestPermission(); } catch { /* in-app notices */ }
          }
          const body: Partial<BriefSettings> = {
            sections: order, regions, lang: langSel.value as Lang, content: content.value as "numbers" | "ai", hour: Number(hour.value),
            window_min_h: Number(wmin.value), window_max_h: Number(wmax.value), enabled: enabled.box.checked, inbox: inbox.box.checked,
            notify: notify.box.checked, include_watch: watch.box.checked,
          };
          try {
            await post("/api/brief/settings", body, {}, { signal: sig });
          } catch (e) {
            throw new Error(e instanceof Error ? bilingual(e.message) : String(e));
          }
          void reload();
        } },
      ]);
    }

    // ------------------------------------------------------------ reading
    const openRef = (items: Item[], n: number) => { if (items[n - 1]) openStory(v, items, n - 1, newsPrefs()); };
    const parKey = (sec: number, par: number) => `${sec}:${par}`;
    let parEls = new Map<string, HTMLElement>();
    let paintedId: number | null = null;
    let secEls: HTMLElement[] = [];

    function parEl(p: Paragraph, items: Item[], elang: Lang, sec: number, k: number): HTMLElement {
      const kids: (Node | string)[] = [el("span", { class: "brf-lead" }, p.lead), " "];
      for (const x of p.parts) {
        const text = partText(x, app.tz, elang);
        if (x.ref) {
          const it = items[x.ref - 1];
          kids.push(el("a", { class: "brf-ref", href: "#", title: it ? `${it.publisher}${it.title_tr ? ` · ${it.title}` : ""}` : undefined,
                              onclick: (e: Event) => { e.preventDefault(); openRef(items, x.ref!); } },
            text, x.orig ? el("span", { class: "brf-orig", title: t("No idioma original", "In the original language") }, x.orig.toUpperCase()) : null));
        } else if (x.kind === "num") kids.push(el("span", { class: `brf-num ${x.dir ?? ""}` }, text));
        else if (x.kind === "src") kids.push(el("span", { class: "brf-srcs" }, text));
        else if (x.kind === "time") kids.push(el("span", { class: "brf-time" }, text));
        else kids.push(text);
      }
      const node = el("p", { class: `brf-p ${p.kind}` }, ...kids);
      parEls.set(parKey(sec, k), node);
      return node;
    }

    function chartFig(ch: Chart, elang: Lang): HTMLElement {
      // 284 × 282, the reference's plate: two title lines in the series colours, series 1 on a left axis and series 2 on
      // a right one (tick labels in their colour), a white zero line, a hairline at each new year with the year centred
      // under its span, and the source at the foot.
      const W = 284, H = 282;
      const one = ch.series.length < 2;
      const g = chartGeom(ch, W, H, elang, 54, 38, [40, one ? 14 : 44]);
      const xb = xBands(ch, g, elang);
      const fit = (x: string) => (x.length > 26 ? `${x.slice(0, 25)}…` : x);
      const name = (i: number) => fit((ch.series[i]?.name ?? "").toUpperCase());
      const unit = ch.unit && !/base 100/.test(ch.unit) ? ` ${ch.unit}` : "";
      const tick = (x1: number, x2: number, y: number, c: string) => svg("line", { x1, y1: y, x2, y2: y, class: `brf-ch-tick ${c}` });
      const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "brf-chart", role: "img", "aria-label": `${ch.title}${unit}` },
        svg("rect", { x: 0, y: 0, width: W, height: H, class: "brf-ch-bg" }),
        svg("text", { x: 7, y: 21, class: "brf-ch-t s1" }, one ? fit(ch.title.toUpperCase()) : `${name(0)}${unit}`),
        svg("text", { x: 7, y: 42, class: `brf-ch-t ${one ? "s1" : "s2"}` }, one ? `${name(0)}${unit}` : `${name(1)}${unit}`),
        ...xb.bounds.map((x) => svg("line", { x1: x, y1: g.plot.t, x2: x, y2: g.plot.b + 6, class: "brf-ch-grid" })),
        ...xb.bounds.map((x) => svg("line", { x1: x, y1: g.plot.b, x2: x, y2: g.plot.b + 6, class: "brf-ch-ytick" })),
        svg("line", { x1: g.plot.l, y1: g.plot.t, x2: g.plot.l, y2: g.plot.b, class: "brf-ch-axis s1" }),
        ...g.left.map((tk) => tick(g.plot.l - 4, g.plot.l, tk.y, "s1")),
        ...g.left.map((tk) => svg("text", { x: g.plot.l - 7, y: tk.y + 5.5, class: "brf-ch-ax s1", "text-anchor": "end" }, tk.label)),
        ...(g.right.length ? [svg("line", { x1: g.plot.r, y1: g.plot.t, x2: g.plot.r, y2: g.plot.b, class: "brf-ch-axis s2" })] : []),
        ...g.right.map((tk) => tick(g.plot.r, g.plot.r + 4, tk.y, "s2")),
        ...g.right.map((tk) => svg("text", { x: g.plot.r + 7, y: tk.y + 5.5, class: "brf-ch-ax s2", "text-anchor": "start" }, tk.label)),
        ...(g.zero != null ? [svg("line", { x1: g.plot.l, y1: g.zero, x2: g.plot.r, y2: g.zero, class: "brf-ch-zero" })] : []),
        ...g.lines.map((d, i) => svg("path", { d, class: `brf-ch-line s${i + 1}` })).reverse(),
        ...xb.labels.map((y) => svg("text", { x: y.x, y: g.plot.b + 22, class: "brf-ch-yr", "text-anchor": "middle" }, y.label)),
        svg("text", { x: 7, y: H - 8, class: "brf-ch-src" }, `${t("Fonte", "Source")}: ${(ch.source ?? "—").slice(0, 36)}`));
      return el("figure", { class: "brf-fig", title: `${ch.title}${ch.asof ? ` · ${t("até", "to")} ${ch.asof}` : ""}${ch.cmd ? ` · ${ch.cmd}` : ""}`,
                            ondblclick: () => { if (ch.cmd) v.newTab ? v.newTab({ fn: ch.cmd.split(" ")[0], tails: ch.cmd.split(" ").slice(1) }) : v.run(ch.cmd); } }, s);
    }

    function tableEl(tb: Table, elang: Lang): HTMLElement {
      return el("table", { class: "grid brf-tbl" },
        el("thead", {}, el("tr", {}, ...tb.cols.map((c, i) => el("th", { class: tb.kinds[i] === "num" ? "num" : "" }, pick(c, elang))))),
        el("tbody", {}, ...tb.rows.map((r) => el("tr", { class: `imp${r[6] ?? 0}` }, ...tb.cols.map((_, i) => {
          const x = r[i];
          const text = tb.kinds[i] === "time" ? (typeof x === "string" ? hm(x, app.tz, elang) ?? "—" : t("dia", "all day")) : x == null || x === "" ? "—" : String(x);
          return el("td", { class: tb.kinds[i] === "num" ? "num" : tb.kinds[i] === "time" ? "tm" : "" }, text);
        })))));
    }

    function sectionEl(s: Section, i: number, items: Item[], elang: Lang): HTMLElement {
      const kids: (HTMLElement | null)[] = [el("h2", { class: "brf-h", title: t(`tecla ${i + 1}`, `key ${i + 1}`) }, pick(s.title, elang))];
      if (s.chart) kids.push(chartFig(s.chart, elang));
      s.paragraphs.forEach((p, k) => kids.push(parEl(p, items, elang, i, k)));
      if (s.table) kids.push(tableEl(s.table, elang));
      if (s.note) kids.push(el("p", { class: "brf-note" }, s.note));
      if (!s.paragraphs.length && !s.table && s.empty_reason) kids.push(el("p", { class: "brf-empty" }, s.empty_reason));
      const node = el("section", { class: "brf-sec", "data-sec": s.id }, ...kids.filter(Boolean) as HTMLElement[]);
      secEls[i] = node;
      return node;
    }

    function heroEl(body: Body, useAi: boolean, ai: EditionRow["ai"]): HTMLElement {
      const h = shownHero(body, ai, useAi);
      const items = body.items;
      const W = 1000, H = 240;
      const p = heroPath(body.hero.spark, W, H);
      const gid = `brf-g${v.panelId}`;
      const bg = svg("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", class: `brf-hero-bg ${p?.dir ?? "flat"}`, "aria-hidden": "true" },
        svg("defs", {}, svg("linearGradient", { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 },
          svg("stop", { offset: "0", class: "brf-hg-top" }), svg("stop", { offset: "1", class: "brf-hg-bot" }))),
        ...(p ? [svg("path", { d: p.area, fill: `url(#${gid})` }), svg("path", { d: p.line, class: "brf-hero-line" })] : []));
      const lines = el("ul", { class: "brf-lines" }, ...h.lines.map((x) =>
        el("li", {}, x.ref ? el("a", { href: "#", class: "brf-hl", onclick: (e: Event) => { e.preventDefault(); openRef(items, x.ref!); } }, x.text) : x.text)));
      const cap = body.hero.spark_label && p ? el("div", { class: "brf-hero-cap" }, `${body.hero.spark_label} · ${t("60 pregões", "60 sessions")}`) : null;
      const box = el("div", { class: "brf-hero" }, bg, el("div", { class: "brf-hero-pic" }), el("div", { class: "brf-hero-shade" }),
        el("h1", { class: "brf-word" }, h.word), lines, cap);
      // the picture: the lead story's when the feed gave one, else the next of the hero lines or of Need to Know that
      // has one (a feed's picture can be gone or refused, up to 4 tries); none: the generated background stays
      const need = body.sections.find((x) => x.id === "need");
      const cands = [...new Set([body.hero.image_ref, ...body.hero.lines.map((x) => x.ref),
        ...(need?.paragraphs ?? []).flatMap((p) => p.parts.map((x) => x.ref))].filter((n): n is number => !!n && !!items[n - 1]?.image))].slice(0, 4);
      const show = (u: string, it: (typeof items)[number]) => {
        (box.querySelector(".brf-hero-pic") as HTMLElement).style.backgroundImage = `url("${u}")`;
        box.classList.add("has-pic");
        if (cap) cap.textContent = `${t("Imagem", "Image")}: ${it.publisher}`;
        else box.append(el("div", { class: "brf-hero-cap" }, `${t("Imagem", "Image")}: ${it.publisher}`));
      };
      // a repaint reuses the picture already fetched for an item (no new download, no new blob URL)
      const tryPic = (k: number) => {
        const it = items[cands[k] - 1];
        if (!it || sig.aborted) return;
        const cached = picUrls.get(it.key);
        if (cached) { show(cached, it); return; }
        fetch(`${API_BASE}/api/newsimg?${qs({ key: it.key })}`, { signal: sig })
          .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
          .then((b) => {
            if (sig.aborted) return;
            if (!b.type.startsWith("image/")) throw new Error(b.type);
            let u = picUrls.get(it.key);   // two paints may fetch the same picture at once
            if (!u) { u = URL.createObjectURL(b); blobs.push(u); picUrls.set(it.key, u); }
            show(u, it);
          })
          .catch(() => { if (!sig.aborted) tryPic(k + 1); });
      };
      if (cands.length) tryPic(0);
      return box;
    }

    // ------------------------------------------------------------ listen (Web Speech)
    const synth: SpeechSynthesis | undefined = "speechSynthesis" in window ? window.speechSynthesis : undefined;
    let voices: SpeechSynthesisVoice[] = synth?.getVoices() ?? [];
    const audio = { playing: false, paused: false, step: 0, token: 0 };
    let plan: SpeechStep[] = [];
    let planLang: Lang = "pt";
    let heroNode: HTMLElement | null = null;
    const listenBox = el("div", { class: "brf-listen" });
    const readVoices = () => { voices = synth?.getVoices() ?? []; if (!sig.aborted) paintListen(); };
    if (synth) {
      synth.addEventListener?.("voiceschanged", readVoices);
      if (!voices.length) later(readVoices, 1500);
      v.onDispose(() => synth.removeEventListener?.("voiceschanged", readVoices));
    }
    v.onDispose(() => stopAudio());

    function stopAudio() {
      audio.token++;
      if (audio.playing || audio.paused) synth?.cancel();
      audio.playing = false;
      audio.paused = false;
      mark(-1);
      if (!sig.aborted) paintListen();
    }
    function nodeOf(s: SpeechStep): HTMLElement | null {
      if (s.sec < 0) return heroNode;
      return s.par < 0 ? secEls[s.sec]?.querySelector<HTMLElement>(".brf-h") ?? null : parEls.get(parKey(s.sec, s.par)) ?? null;
    }
    function mark(i: number) {
      main.querySelectorAll(".reading").forEach((n) => n.classList.remove("reading"));
      if (i < 0 || !plan[i]) return;
      const n = nodeOf(plan[i]);
      if (n) { n.classList.add("reading"); n.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    }
    function speak(from: number) {
      const voice = voiceFor(voices, planLang, prefs.voice);
      if (!synth || !voice) return;
      const token = ++audio.token;
      synth.cancel();
      audio.playing = true;
      audio.paused = false;
      const step = (i: number, k: number) => {
        if (token !== audio.token || sig.aborted) return;
        if (i >= plan.length) { audio.playing = false; audio.step = 0; mark(-1); paintListen(); return; }
        const chunks = stepChunks(plan[i]);
        if (!chunks.length) { step(i + 1, 0); return; }
        if (k === 0) { audio.step = i; mark(i); paintListen(); }
        const u = new SpeechSynthesisUtterance(chunks[k]);
        u.voice = voice;
        u.lang = voice.lang;
        u.rate = prefs.rate;
        u.onend = () => { if (token === audio.token) (k + 1 < chunks.length ? step(i, k + 1) : step(i + 1, 0)); };
        u.onerror = (e) => {
          if (token !== audio.token || e.error === "interrupted" || e.error === "canceled") return;
          audio.playing = false;
          mark(-1);
          paintListen();
          toast(t(`A voz do sistema falhou (${e.error})`, `The system voice failed (${e.error})`));
        };
        synth.speak(u);
      };
      step(from, 0);
    }
    function paintListen() {
      const voice = voiceFor(voices, planLang, prefs.voice);
      const secs = speechSeconds(plan, prefs.rate, audio.playing ? audio.step : 0);
      const label = audio.playing && !audio.paused ? t("Pausar", "Pause") : audio.paused ? t("Continuar", "Resume") : t("Ouvir o briefing", "Listen to the brief");
      const play = () => {
        if (!synth || !voice) return;
        if (audio.playing && !audio.paused) { synth.pause(); audio.paused = true; paintListen(); return; }
        if (audio.paused) { synth.resume(); audio.paused = false; paintListen(); return; }
        speak(0);
      };
      const ok = !!synth && !!voice;
      const langVoices = voices.filter((x) => x.lang.toLowerCase().startsWith(planLang));
      fill(listenBox,
        el("button", { type: "button", class: "brf-play", disabled: !ok || !plan.length, onclick: play }, speakerIcon(), label),
        plan.length ? el("span", { class: "brf-est" }, `≈ ${minutesText(secs)} · ${t("voz sintética", "synthetic voice")}`) : null,
        audio.playing || audio.paused ? el("button", { type: "button", class: "btn sm ghost", onclick: () => stopAudio() }, t("Parar", "Stop")) : null,
        ok ? el("select", { class: "field sm brf-rate", title: t("Velocidade", "Speed"), "aria-label": t("Velocidade", "Speed"),
                            onchange: (e: Event) => { setPrefs({ rate: Number((e.target as HTMLSelectElement).value) }); if (audio.playing) speak(audio.step); else paintListen(); } },
          ...RATES.map((r) => el("option", { value: String(r), selected: r === prefs.rate }, `${num(r, r % 1 ? 2 : 0)}×`))) : null,
        ok && langVoices.length > 1 ? el("select", { class: "field sm brf-voice", title: t("Voz", "Voice"), "aria-label": t("Voz", "Voice"),
                                                      onchange: (e: Event) => { setPrefs({ voice: (e.target as HTMLSelectElement).value }); if (audio.playing) speak(audio.step); } },
          ...langVoices.map((x) => el("option", { value: x.name, selected: x.name === voice?.name }, x.name.replace(/^Microsoft /, "")))) : null,
        !synth ? el("span", { class: "brf-vnote" }, t("Este ambiente não oferece voz sintética.", "This environment offers no synthetic voice."))
          : !voice ? el("span", { class: "brf-vnote" }, planLang === "pt"
            ? t("Nenhuma voz em português instalada. No Windows: Configurações → Hora e idioma → Fala → Adicionar vozes.",
                "No Portuguese voice installed. On Windows: Settings → Time & language → Speech → Add voices.")
            : t("Nenhuma voz em inglês instalada. No Windows: Configurações → Hora e idioma → Fala → Adicionar vozes.",
                "No English voice installed. On Windows: Settings → Time & language → Speech → Add voices.")) : null);
    }

    // ------------------------------------------------------------ paint
    function paintRail(secs: Section[], elang: Lang) {
      const ids = railIds(secs);
      fill(rail, ...ids.map((id, i) => {
        const s = secs.find((x) => x.id === id)!;
        const full = pick(s.title, elang);
        return el("button", { type: "button", class: `brf-ri${i === st.active ? " on" : ""}${!s.paragraphs.length && !s.table ? " dim" : ""}`,
                              title: `${full} · ${t(`tecla ${i + 1}`, `key ${i + 1}`)}`, onclick: () => jump(i) }, pick(RAIL_SHORT[s.id] ?? s.title, elang));
      }));
      fill(railSel, ...ids.map((id, i) => el("option", { value: String(i), selected: i === st.active }, pick(RAIL_SHORT[id] ?? secs.find((x) => x.id === id)!.title, elang))));
      railSel.onchange = () => jump(Number(railSel.value));
    }
    // a section's top inside the scrolling column (the rail select sits above the column at narrow widths, so offsetTop,
    // measured from the frame, would be off by its height)
    const topOf = (n: HTMLElement) => n.getBoundingClientRect().top - main.getBoundingClientRect().top + main.scrollTop;
    function jump(i: number) {
      const n = secEls[i];
      if (!n) return;
      main.scrollTop = Math.max(0, topOf(n) - 4);   // an instant jump, as the rail of a terminal edition does
      setActive(i);
    }
    function setActive(i: number) {
      if (i === st.active) return;
      st.active = i;
      rail.querySelectorAll(".brf-ri").forEach((b, k) => b.classList.toggle("on", k === i));
      railSel.value = String(i);
    }
    let raf = 0;
    main.addEventListener("scroll", () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const top = main.scrollTop + 48;
        let cur = 0;
        secEls.forEach((n, i) => { if (n && topOf(n) <= top) cur = i; });
        if (main.scrollTop + main.clientHeight >= main.scrollHeight - 4) cur = secEls.length - 1;
        setActive(Math.max(0, cur));
      });
    });
    numberKeys(v, (n) => (secEls[n - 1] ? (jump(n - 1), true) : false));

    const progressBox = el("div", { class: "brf-progress", hidden: true });
    function paintProgress() {
      const j = st.d?.status.job;
      const running = j?.state === "running" || st.d?.status.busy;
      progressBox.hidden = !running;
      if (!running) return;
      const p = jobProgress(j);
      const doneNames = (j?.done ?? []).map((k) => SOURCE_NAMES[k] ? pick(SOURCE_NAMES[k], ui) : k);
      fill(progressBox,
        el("div", { class: "brf-pg-t" }, st.d?.edition ? t("Montando uma nova edição…", "Building a new edition…") : t("Montando a edição de hoje…", "Building today's edition…"),
          el("span", { class: "brf-pg-n" }, ` ${p.done} ${t("de", "of")} ${p.total}`)),
        el("div", { class: "brf-pg-bar" }, el("i", { style: { width: `${p.pct}%` } })),
        doneNames.length ? el("div", { class: "brf-pg-d" }, `${t("Prontos", "Ready")}: ${doneNames.join(", ")}`) : null);
    }

    function paint() {
      paintStrip();
      const d = st.d!;
      const ed = d.edition;
      parEls = new Map();
      secEls = [];
      heroNode = null;
      if (!ed?.body) {
        plan = [];
        fill(rail);
        fill(main, progressBox, el("div", { class: "brf-none" },
          el("h1", { class: "brf-word" }, t("BRIEFING", "BRIEFING")),
          el("p", {}, st.day ? t(`Nenhuma edição guardada de ${fmtDate(st.day)}.`, `No stored edition for ${fmtDate(st.day)}.`)
            : t("Nenhuma edição ainda. Ela é montada a partir das notícias, da agenda e das cotações.", "No edition yet. It is assembled from the news, the calendar and the quotes.")),
          el("button", { type: "button", class: "btn sm primary", disabled: d.status.busy || d.status.job.state === "running", onclick: () => void build(false) }, t("Montar agora", "Build now"))));
        paintProgress();
        v.status({ source: t("Briefing da manhã", "Morning brief"), badge: d.status.fixture ? "fixture" : "manual", badgeText: t("sem edição", "no edition") });
        return;
      }
      const body = ed.body;
      const elang = body.lang;
      const useAi = prefs.ai && !!ed.ai;
      const secs = shownSections(body, ed.ai, useAi);
      const hero = heroEl(body, useAi, ed.ai);
      heroNode = hero;
      planLang = elang;
      const hs = shownHero(body, ed.ai, useAi);
      plan = speechPlan(secs, app.tz, elang, hs.word, hs.lines.map((x) => x.text));
      if (st.active >= secs.length) st.active = 0;
      paintRail(secs, elang);
      const foreign = ed.lang !== ui;
      const errs = Object.entries(body.errors ?? {});
      const foot = el("footer", { class: "brf-foot" },
        el("div", {}, `${t("Montado em", "Built")} ${dateTime(ed.ts)} · ${t("janela de", "window of")} ${num(body.window_h, 0)} h · ${t("edição", "edition")} ${ed.rev}`
          + (body.sources?.length ? ` · ${t("fontes", "sources")}: ${body.sources.map((k) => (SOURCE_NAMES[k] ? pick(SOURCE_NAMES[k], ui) : k)).join(", ")}` : "")),
        el("div", {}, useAi ? `${t("Texto reescrito por IA", "Text rewritten by AI")} (${ed.ai!.model}) — ${t("confira as matérias citadas antes de usar.", "check the linked stories before using it.")}`
          : t("Sem IA: parágrafos montados a partir das manchetes, dos leads e dos números. Destaques da imprensa = nossa ordenação, não a capa de cada veículo.",
              "No AI: paragraphs assembled from the headlines, the leads and the numbers. Leading in the press = our ranking, not each outlet's front page.")),
        errs.length ? el("details", { class: "brf-errs" }, el("summary", {}, t(`${errs.length} fonte(s) com problema`, `${errs.length} source(s) with a problem`)),
          ...errs.map(([k, msg]) => el("div", {}, `${SOURCE_NAMES[k] ? pick(SOURCE_NAMES[k], ui) : k}: ${bilingual(msg)}`))) : null,
        foreign ? el("div", { class: "brf-fl" }, t(`Edição em ${elang === "en" ? "inglês" : "português"}; BRIEF ${ui.toUpperCase()} abre a do seu idioma.`,
                                                   `Edition in ${elang === "en" ? "English" : "Portuguese"}; BRIEF ${ui.toUpperCase()} opens yours.`)) : null);
      const article = el("article", { class: "brf-art", lang: elang }, hero, listenBox, ...secs.map((s, i) => sectionEl(s, i, body.items, elang)), foot);
      const keepTop = paintedId === ed.id ? main.scrollTop : 0;
      paintedId = ed.id;
      fill(main, progressBox, article);
      paintProgress();
      paintListen();
      main.scrollTop = keepTop;
      v.status({ source: t("Notícias, agenda, sinais e cotações", "News, calendar, signals and quotes"), ingested: ed.ts,
                 badge: body.fixture ? "fixture" : "fresh", badgeText: body.fixture ? "FIXTURE" : useAi ? t("texto com IA", "AI text") : t("sem IA", "no AI") });
      v.setExport(() => ({
        name: `brief-${ed.day}-${ed.lang}-${ed.rev}`,
        header: ["n", "section", "lead", "headline", "publisher", "time", "url"],
        rows: secs.flatMap((s) => s.paragraphs.flatMap((p) => [...new Set(p.parts.map((x) => x.ref).filter((x): x is number => !!x))].map((n) => {
          const it = body.items[n - 1];
          return [n, pick(s.title, elang), p.lead, it?.title_tr ?? it?.title ?? "", it?.publisher ?? "", it?.published_at ?? it?.latest ?? "", it?.url ?? ""];
        }))),
      }));
    }

    // refresh: a scheduled edition appearing while the latest is on screen
    v.every(5 * 60_000, async () => {
      if (st.id || st.day || st.polling || !st.d) return;
      try {
        const l = await api<{ id: number | null }>(`/api/brief/latest?${qs({ lang: st.d.lang })}`, { signal: sig });
        if (!sig.aborted && l.id && l.id !== st.d.edition?.id) await reload();
      } catch { /* the next round */ }
    });

    main.append(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
    await reload();
  },
});
