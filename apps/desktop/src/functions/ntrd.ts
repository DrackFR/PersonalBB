// NTRD — news trends, terminal layout: crimson bar with the title, the trend-period field, six folder tabs (reader
// activity, news sentiment, social sentiment, news volume, social volume, social velocity), two sub-tabs (the two ends
// of the ranking), and a numbered table: Security · measure bar · GN (chart popover) · Δ Price · Δ AVAT · News Summary,
// with an amber filter row under the header. Own wording, no third-party brands.
// Data: /api/ntrd and /api/ntrd/<T> (newstrends.py, socialfeed.py). Pure logic: ntrd-core.ts.
import { HistogramSeries, LineSeries, type IChartApi, type ISeriesApi, type Time, type UTCTimestamp } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { dateTime, num, t } from "../format";
import type { MenuItem } from "../menus";
import { head, menuAct, numberKeys, pickField, redBar, subsRow, tabsRow } from "../screen";
import { settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge } from "../ui";
import { onThemeChange, tokens } from "../design/theme";
import { makeChart } from "./charts";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import {
  MEASURES, NO_FILTERS, PERIODS, barScale, barShare, basisText, compactPct, filterRows, fmtValue, measureSpec, parseTails, periodSpec, signed,
  socialBasisLines, sortRows, symOf, tailsOf, type Filters, type Lang, type NtrdState, type Period, type Side,
} from "./ntrd-core";
import "./ntrd.css";

type Bi = { pt: string; en: string } | null | undefined;
const tr = (x: Bi) => (x ? t(x.pt, x.en) : "");
const lang = (): Lang => (settings.lang === "en" ? "en" : "pt");

/** Per panel: the amber filter row and the local column sort survive a refresh and a tab change. */
const kept = new Map<number, { filters: Filters; sort: { key: string; dir: 1 | -1 } | null }>();

register({
  name: "NTRD",
  title: ["Tendências de notícias", "News Trends"],
  aliases: ["NT", "NEWSTRENDS"],
  tails: ["READ", "NSENT", "SSENT", "NVOL", "SVOL", "SVEL", "NEG", "POS", "1H", "4H", "8H", "1D", "1W"],
  usage: "NTRD [@LISTA|TICKERS] [READ|NSENT|SSENT|NVOL|SVOL|SVEL] [NEG|POS] [1H|4H|8H|1D|1W]",
  examples: ["NTRD", "NTRD NVOL 1D", "NTRD SSENT NEG", "NTRD @W 1W"],
  help: [
    "Ativos ordenados por uma medida de notícias ou redes sociais num período (1 hora a 1 semana), ao lado da variação de preço, do volume contra o habitual até este horário e da manchete do período. Abas: atividade de leitores (visualizações diárias da Wikipédia), sentimento das notícias (léxico do PHEME sobre cada matéria do período), sentimento social (rótulos alta/baixa dos autores no StockTwits), volume de notícias (histórias distintas contra a mesma faixa de horário dos 28 dias anteriores), volume social e velocidade social. Sub-abas: as duas pontas do ranking. GN abre o gráfico de 7 dias da medida. @LISTA usa uma lista do W (dados pessoais; nunca é enviada às fontes sociais). Sem dados ou cobertura = n/d, nunca zero. Fontes sociais não oficiais, uso pessoal, coletadas só com o NTRD aberto.",
    "Securities ranked by a news or social measure over a period (1 hour to 1 week), next to their price change, their volume against the usual volume by this time of day and the period's headline. Tabs: reader activity (daily Wikipedia views), news sentiment (PHEME's lexicon over every story of the period), social sentiment (authors' bull/bear labels on StockTwits), news volume (distinct stories against the same clock slot on the 28 previous days), social volume and social velocity. Sub-tabs: the two ends of the ranking. GN opens the measure's 7-day chart. @LIST uses a W list (personal data; never sent to the social sources). No data or coverage = n/a, never zero. Social sources are unofficial, personal use, collected only while NTRD is open.",
  ],
  async render(v: View) {
    const st = parseTails(v.ctx.tails);
    const spec = measureSpec(st.measure);
    const per = periodSpec(st.period);
    const keep = kept.get(v.panelId) ?? { filters: { ...NO_FILTERS }, sort: null };
    kept.set(v.panelId, keep);
    const go = (patch: Partial<NtrdState>) => v.retail(tailsOf({ ...st, ...patch }));

    let tickers: string[] = [...st.tickers];
    if (st.list) {
      const lp = await import("./launchpad");
      if (v.signal.aborted) return;
      const name = st.list.slice(1) || lp.mainListName();
      tickers = lp.watchListTickers(name === "W" ? lp.mainListName() : name);
      if (!tickers.length) return emptyState(v, `Lista ${st.list} vazia`, `List ${st.list} is empty`, ["NTRD", "W"]);
    }

    let data: any = null;
    const actions = (): MenuItem[] => [
      { label: t("Atualizar", "Refresh"), run: () => void refresh(true) },
      { label: t("Exportar CSV", "Export CSV"), run: () => v.exportCsv?.(), disabled: !v.exportCsv },
      { label: st.list || st.tickers.length ? t("Todas as notícias (sem lista)", "All news (no list)") : t("Só a lista do W (@W)", "Only the W list (@W)"),
        run: () => go(st.list || st.tickers.length ? { list: null, tickers: [] } : { list: "@W", tickers: [] }), sep: true },
      { label: t("Limpar filtros", "Clear filters"), run: () => { keep.filters = { ...NO_FILTERS }; keep.sort = null; paint(); } },
      { label: "NSIG — " + t("sinais de notícias", "news signals"), run: () => v.run("NSIG"), sep: true },
      { label: "PHEME — " + t("sentimento por ativo", "sentiment by security"), run: () => v.run("PHEME") },
      { label: "ATTN — " + t("atenção na Wikipédia", "Wikipedia attention"), run: () => v.run("ATTN") },
      { label: "TOP — " + t("principais notícias", "top news"), run: () => v.run("TOP") },
    ];
    const periodItems = (): MenuItem[] => PERIODS.map((p) => ({ label: t(...p.label), checked: p.id === st.period, run: () => go({ period: p.id as Period }) }));
    const dailyBadge = st.measure === "read" && per.hours < 24
      ? el("span", { class: "ntrd-badge", title: t("A Wikipédia publica visualizações por dia, com cerca de um dia de atraso.", "Wikipedia publishes views per day, about a day late.") },
          t("dado diário · último dia completo (UTC)", "daily data · last full day (UTC)"))
      : null;
    v.tool.replaceChildren(head(
      redBar({ acts: [menuAct(96, t("Ações", "Actions"), actions)], right: [t("Tendências de notícias", "News Trends")] }),
      el("div", { class: "fa-line ntrd-line" },
        st.list || st.tickers.length ? el("span", { class: "ntrd-list", title: t("Universo: lista pessoal", "Universe: personal list") }, st.list ?? st.tickers.join(" ")) : null,
        el("span", { class: "fa-gap" }), dailyBadge,
        el("span", { class: "ntrd-tp" }, t("Período", "Trend Period")),
        pickField(t(...per.label), periodItems, "ntrd-per")),
      tabsRow(MEASURES.map((m) => ({ label: t(...m.tab), on: m.id === st.measure, run: () => go({ measure: m.id }) }))),
      subsRow((["neg", "pos"] as Side[]).map((s) => ({ label: t(...spec.sides[s]), on: s === st.side, run: () => go({ side: s }) }))),
    ));

    const host = el("div", { class: "ntrd-root" });
    const pop = el("div", { class: "ntrd-pop", hidden: true, role: "dialog" });
    const wrap = el("div", { class: "ntrd-wrap" }, host, pop);
    loading(v, t("notícias, fontes sociais e cotações", "news, social sources and quotes"));

    numberKeys(v, (n) => {
      const rows = shown();
      const r = rows[n - 1];
      if (!r?.headline) return false;
      openHeadline(r, rows);
      return true;
    });

    function shown(): any[] {
      if (!data) return [];
      let rows = filterRows(data.rows as any[], keep.filters);
      const s = keep.sort;
      if (s) {
        const get = s.key === "px" ? (r: any) => r.px?.chg : s.key === "avat" ? (r: any) => r.avat : s.key === "sec" ? (r: any) => (r.name || r.ticker).toUpperCase() : (r: any) => r.headline?.title;
        rows = sortRows(rows, get, s.dir);
      }
      return rows;
    }

    function openHeadline(r: any, rows: any[]) {
      const stories = rows.filter((x) => x.headline).map((x) => x.headline);
      const i = stories.indexOf(r.headline);
      if (i >= 0) openStory(v, stories, i, newsPrefs());
    }

    async function refresh(force = false) {
      try {
        const d = await api<any>(`/api/ntrd?${qs({ measure: st.measure, period: st.period, side: st.side, tickers: tickers.join(",") || undefined,
                                                   poll: 1, refresh: force ? 1 : undefined })}`, { signal: v.signal, timeoutMs: 90_000 });
        if (v.signal.aborted) return;
        data = d;
        if (!wrap.isConnected) v.body.replaceChildren(wrap);
        paint();
        v.subtitle(`${t(...spec.tab)} · ${t(...per.label)}${st.list ? ` · ${st.list}` : ""}`);
        v.status({ source: d.source, base: `${d.rows.length} ${t("ativos", "securities")} · ${t(...spec.sides[st.side])}`, ingested: d.as_of,
                   ...sourceBadge(d.source, d.as_of, 5) });
        v.setExport(() => ({
          name: `ntrd_${st.measure}_${st.side}_${st.period}`,
          header: ["rank", "ticker", "name", "measure", "value", "n", "z", "ratio", "status", "via", "px_chg", "px_basis", "avat", "headline", "url"],
          rows: shown().map((r) => [r.rank, r.ticker, r.name ?? "", st.measure, r.value, r.n, r.z, r.ratio, r.status, r.via ?? "", r.px?.chg, r.px?.basis,
                                    r.avat, r.headline?.title ?? "", r.headline?.url ?? ""]),
        }));
      } catch (e) {
        if (!data) showError(v, e);
      }
    }

    function paint() {
      if (!data) return;
      // the 60 s refresh rebuilds the filter row: keep the focused filter and its caret (the user may be typing)
      const ae = document.activeElement as HTMLInputElement | null;
      const focusKey = ae && host.contains(ae) ? ae.dataset.fk : undefined;
      const caret = focusKey && ae ? [ae.selectionStart, ae.selectionEnd] as const : null;
      const L = lang();
      const kind = data.kind as "score" | "count" | "pct";
      const scale = barScale(kind, data.scale);
      const sortMark = (key: string) => (keep.sort?.key === key ? (keep.sort.dir > 0 ? " ↑" : " ↓") : "");
      const sortBy = (key: string) => () => {
        keep.sort = keep.sort?.key === key ? (keep.sort.dir === -1 ? { key, dir: 1 } : null) : { key, dir: -1 };
        paint();
      };
      const measureHead = el("th", { class: "n ntrd-mh", title: t(`Ordenado por ${t(...spec.sides[st.side]).toLowerCase()} — clique para inverter`, `Ranked by ${t(...spec.sides[st.side]).toLowerCase()} — click to flip`),
                                     onclick: () => (keep.sort ? (keep.sort = null, paint()) : go({ side: st.side === "pos" ? "neg" : "pos" })) },
        el("span", { class: "ntrd-mh-l" }, t(...spec.head)), el("span", { class: "ntrd-arrow" }, keep.sort ? "" : st.side === "pos" ? "↓" : "↑"));
      const avatTip = t("Δ AVAT: volume de hoje até agora contra o volume médio até este horário (fora do pregão, o dia inteiro); o mesmo para qualquer período. Screener do TradingView, ~15 min de atraso.",
                        "Δ AVAT: today's volume so far against the average volume up to this time of day (outside the session, the whole day); the same for every period. TradingView screener, ~15 min delayed.");
      const filterIn = (key: keyof Filters, ph: string, type = "text") => {
        const i = el("input", { type, class: "ntrd-fin", placeholder: ph, title: ph, value: keep.filters[key] ? String(keep.filters[key]) : "", spellcheck: "false",
                                min: type === "number" ? "0" : undefined, "aria-label": ph, "data-fk": key }) as HTMLInputElement;
        i.addEventListener("keydown", (e) => e.stopPropagation());
        i.addEventListener("input", () => {
          (keep.filters as any)[key] = type === "number" ? Math.max(0, Number(i.value) || 0) : i.value;
          paintBody();
        });
        return i;
      };
      const tbody = el("tbody");
      const paintBody = () => {
        const rs = shown();
        const hs = rs.filter((x) => x.headline);
        if (!rs.length) {
          fill(tbody, el("tr", {}, el("td", { class: "ntrd-empty", colspan: "8" }, emptyText())));
          return;
        }
        fill(tbody, ...rs.map((r, i) => rowEl(r, i, hs)));
      };
      const rowEl = (r: any, i: number, hs: any[]) => {
        const name = r.name || symOf(r.ticker);
        const tip = `${r.ticker}${r.name ? ` · ${r.name}` : ""}${r.via ? ` · ${t("social via ADR", "social via ADR")} ${r.via}` : ""}`;
        const v0 = r.value;
        const na = v0 == null;
        const share = barShare(v0, scale);
        const neg = v0 != null && v0 < 0;
        const valTip = [
          na ? tr(r.reason) || t("sem dado", "no data") : null,
          r.n != null ? `n = ${num(r.n, 0)}` : null,
          r.extra?.n_scored != null ? t(`${r.extra.n_scored} com termo do léxico`, `${r.extra.n_scored} with a lexicon term`) : null,
          r.extra?.bull != null ? t(`alta ${r.extra.bull} · baixa ${r.extra.bear}`, `bull ${r.extra.bull} · bear ${r.extra.bear}`) : null,
          r.base_mean != null ? `μ = ${num(r.base_mean, 2)}` : null,
          r.z != null ? `z = ${num(r.z, 2)}` : null,
          r.ratio != null ? `${t("razão", "ratio")} = ${num(r.ratio, 2)}×` : null,
          ...socialBasisLines(r.extra, st.period, L),
          r.extra?.ape ? t(`ApeWisdom: ${r.extra.ape.mentions ?? "—"} menções em 24 h (antes ${r.extra.ape.mentions_24h ?? "—"})`, `ApeWisdom: ${r.extra.ape.mentions ?? "—"} mentions in 24 h (before ${r.extra.ape.mentions_24h ?? "—"})`) : null,
          r.extra?.last_date ? t(`último dia: ${r.extra.last_date}`, `last day: ${r.extra.last_date}`) : null,
        ].filter(Boolean).join("\n");
        const px = r.px?.chg;
        const pxTip = r.px ? [basisText(r.px.basis, L), r.px.idle ? t("sem negócios nas últimas 8 h (mercado fechado)", "no trading in the last 8 h (market closed)") : null,
                              r.px.error ? `${t("sem dado", "no data")}: ${r.px.error}` : null,
                              r.px.delayed || r.px.basis !== "8h" ? t("~15 min de atraso", "~15 min delayed") : null].filter(Boolean).join(" · ") : "";
        const hl = r.headline;
        const hIdx = hl ? hs.indexOf(r) : -1;
        return el("tr", { "data-sec": r.ticker, class: `ntrd-row${popFor && popFor === r.ticker ? " on" : ""}`, onclick: (e: MouseEvent) => { if (!(e.target as HTMLElement).closest("button, a")) void openGn(r, e.currentTarget as HTMLElement); } },
          el("td", { class: "ntrd-no" }, `${i + 1})`),
          el("td", { class: "ntrd-sec", title: tip }, el("span", { class: "ntrd-nm" }, name), r.via ? el("span", { class: "ntrd-via" }, r.via) : null),
          el("td", { class: `n ntrd-bar${na ? " na" : ""}`, title: valTip },
            na ? el("span", { class: "ntrd-na" }, t("n/d", "n/a"))
               : [el("i", { class: `ntrd-fillbar ${neg ? "neg" : "pos"}`, style: { width: `${share.toFixed(1)}%` }, "aria-hidden": "true" }),
                  el("span", { class: "ntrd-val" }, ...numText(fmtValue(kind, v0, L)))]),
          el("td", { class: "ntrd-gn" }, el("button", { type: "button", class: "ntrd-gnb", title: t("Gráfico de 7 dias da medida (GN)", "7-day chart of the measure (GN)"),
                                                     "aria-label": t(`Gráfico de ${r.ticker}`, `Chart of ${r.ticker}`), onclick: (e: Event) => { e.stopPropagation(); void openGn(r, e.currentTarget as HTMLElement); } }, gnGlyph())),
          el("td", { class: "ntrd-gap" }),
          el("td", { class: `n ntrd-px ${px == null ? "" : r.px?.idle ? "idle" : px > 0 ? "up" : px < 0 ? "down" : ""}`, title: pxTip }, ...numText(px == null ? "" : `${signed(px * 100, 2, L)}%`)),
          el("td", { class: `n ntrd-av${r.avat != null && r.avat < 0 ? " lo" : ""}`, title: r.avat == null ? t("sem dado de volume", "no volume data") : `${avatTip}` }, ...numText(compactPct(r.avat, L))),
          el("td", { class: "ntrd-hl" }, hl
            ? el("button", { type: "button", class: "ntrd-hlb", title: `${hl.title}${hl.publisher ? ` — ${hl.publisher}` : ""}${hl.published_at ? ` · ${dateTime(hl.published_at)}` : ""}`,
                             onclick: (e: Event) => { e.stopPropagation(); if (hIdx >= 0) openStory(v, hs.map((x) => x.headline), hIdx, newsPrefs()); } }, hl.title)
            : el("span", { class: "ntrd-none" }, t("Nenhuma manchete relevante encontrada", "No notable headline found"))));
      };
      const th = (label: string, cls: string, key: string | null, title?: string) =>
        el("th", { class: cls, title, onclick: key ? sortBy(key) : undefined }, label + (key ? sortMark(key) : ""));
      const table = el("table", { class: "ntrd-grid", role: "grid" },
        el("colgroup", {}, el("col", { class: "c-no" }), el("col", { class: "c-sec" }), el("col", { class: "c-bar" }), el("col", { class: "c-gn" }),
          el("col", { class: "c-gap" }), el("col", { class: "c-px" }), el("col", { class: "c-av" }), el("col", { class: "c-hl" })),
        el("thead", {},
          el("tr", { class: "ntrd-h" },
            el("th", { class: "ntrd-no" }, ""),
            th(t("Ativo", "Security"), "ntrd-sec", "sec"),
            measureHead,
            el("th", { class: "ntrd-gn", title: t("Gráfico (GN)", "Graph (GN)") }, "GN"),
            el("th", { class: "ntrd-gap" }, ""),
            th("Δ " + t("Preço", "Price"), "n", "px", t("Variação de preço no período (passe o mouse na célula para a base)", "Price change over the period (hover a cell for its basis)")),
            th("Δ AVAT", "n", "avat", avatTip),
            th(t("Resumo das notícias", "News Summary"), "ntrd-hlh", "hl")),
          el("tr", { class: "ntrd-f" },
            el("td", { class: "ntrd-no" }),
            el("td", {}, filterIn("sec", t("filtrar ativo", "filter security"))),
            el("td", { title: t("mínimo de n (matérias, mensagens…)", "minimum n (stories, messages…)") }, filterIn("minN", "n ≥", "number")),
            el("td", { class: "ntrd-gn" }), el("td", { class: "ntrd-gap" }), el("td", {}), el("td", {}),
            el("td", {}, filterIn("summary", t("filtrar manchete", "filter headline"))))),
        tbody);
      paintBody();
      const cov = data.coverage ?? {};
      const covText = [
        cov.stories != null ? t(`${num(cov.stories, 0)} histórias no período`, `${num(cov.stories, 0)} stories in the period`) : null,
        cov.tickers ? t(`${num(cov.tickers, 0)} ativos marcados`, `${num(cov.tickers, 0)} tagged securities`) : null,
        cov.history_days != null ? t(`histórico do feed ${num(cov.history_days, 1)} dias`, `feed history ${num(cov.history_days, 1)} days`) : null,
        cov.social ? t(`social: ${num(cov.social.symbols ?? 0, 0)} símbolo(s), ${num(cov.social.msgs ?? 0, 0)} mensagens${cov.social.polling ? ", coletando" : ""}`,
                       `social: ${num(cov.social.symbols ?? 0, 0)} symbol(s), ${num(cov.social.msgs ?? 0, 0)} messages${cov.social.polling ? ", collecting" : ""}`) : null,
        cov.social?.forum_rows ? t(`${num(cov.social.forum_rows, 0)} linha(s) com menções em fóruns (ApeWisdom) no lugar do StockTwits`,
                                   `${num(cov.social.forum_rows, 0)} row(s) from forum mentions (ApeWisdom) instead of StockTwits`) : null,
        cov.reader ? t(`leitores: ${cov.reader.warmed}/${cov.reader.mapped} artigos, último dia ${cov.reader.last_day ?? "—"}`,
                       `readers: ${cov.reader.warmed}/${cov.reader.mapped} articles, last day ${cov.reader.last_day ?? "—"}`) : null,
      ].filter(Boolean).join(" · ");
      fill(host,
        data.collecting ? el("div", { class: "ntrd-collect", role: "status" }, tr(data.collecting)) : null,
        el("div", { class: "ntrd-scroll" }, table,
          el("div", { class: "ntrd-foot" },
            el("div", {}, el("b", {}, t("Método: ", "Method: ")), tr(data.rule), tr(data.market_note)),
            el("div", {}, el("b", {}, t("Cobertura: ", "Coverage: ")), tr(data.caveat), covText ? ` (${covText})` : ""),
            data.errors?.length ? el("div", { class: "ntrd-err" }, `${t("Falhas parciais", "Partial failures")}: ${data.errors.join(" · ")}`) : null)));
      if (focusKey) {
        const i = host.querySelector<HTMLInputElement>(`input[data-fk="${focusKey}"]`);
        if (i) {
          i.focus({ preventScroll: true });
          // number inputs throw on setSelectionRange: focusing them is enough
          if (caret && i.type !== "number" && caret[0] != null) i.setSelectionRange(caret[0], caret[1] ?? caret[0]);
        }
      }
    }

    function emptyText(): string {
      if (keep.filters.sec || keep.filters.summary || keep.filters.minN) return t("Nenhuma linha com estes filtros.", "No row matches these filters.");
      const soc = data?.coverage?.social;
      if (soc?.error && !soc.msgs) return t("A fonte social não está respondendo — sem linhas até ela voltar (nova tentativa automática).", "The social source is not answering — no rows until it does (it retries by itself).");
      if (data?.collecting) return t("Coletando dados — a tabela se completa nos próximos minutos.", "Collecting data — the table fills in over the next minutes.");
      if (data?.universe === "feed" && st.side) {
        const end = t(...spec.sides[st.side]);
        return t(`Nenhum ativo em “${end}” neste período — tente um período maior ou a outra ponta.`,
                 `No security on the “${end}” end in this period — try a longer period or the other end.`);
      }
      return t("Nenhum ativo com dados neste período.", "No security with data in this period.");
    }

    // ---------------------------------------------------------------- GN: the measure's chart in a popover
    // One chart for the screen's life: each opening swaps its series (no chart left behind per click).
    const chartBox = el("div", { class: "ntrd-pop-chart" });
    let chart: IChartApi | null = null;
    let series: ISeriesApi<any> | null = null;
    let repaint: (() => void) | null = null;
    let popFor = "";
    let openSeq = 0; // one token per GN opening: a late answer of an earlier opening is dropped
    const markRow = (tk: string) => host.querySelectorAll<HTMLElement>("tr.ntrd-row").forEach((tr) => tr.classList.toggle("on", !!tk && tr.dataset.sec === tk));
    const closePop = () => { pop.hidden = true; popFor = ""; markRow(""); };
    // Escape closes the popover only for keys from inside this screen, or from the page body while this panel is the
    // active one (bubble phase: the reader, menus, dialogs and inputs elsewhere handle their own Escape first)
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || pop.hidden || e.isComposing || e.defaultPrevented) return;
      const tg = e.target as Node | null;
      const mine = !!tg && wrap.contains(tg);
      if (!mine && !(tg === document.body && wrap.closest(".panel.active"))) return;
      e.stopPropagation();
      closePop();
    };
    document.addEventListener("keydown", onKey);
    v.onDispose(() => document.removeEventListener("keydown", onKey));
    v.onDispose(onThemeChange(() => { try { repaint?.(); } catch { /* chart removed */ } }));

    async function openGn(r: any, anchor: HTMLElement) {
      if (popFor === r.ticker && !pop.hidden) return closePop();
      popFor = r.ticker;
      const my = ++openSeq;
      markRow(r.ticker);
      const status = el("div", { class: "ntrd-pop-st" }, t("carregando…", "loading…"));
      const link = (fn: string, title: string) => el("button", { type: "button", class: "mn ntrd-pop-ln", title, onclick: () => v.run(fn === "CHART" ? `${r.ticker} CHART` : `${fn} ${r.ticker}`) }, fn);
      fill(pop,
        el("div", { class: "ntrd-pop-h" },
          el("span", { class: "ntrd-pop-t" }, `${r.name || symOf(r.ticker)} · ${t(...spec.tab)}`),
          el("button", { type: "button", class: "ntrd-pop-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"), onclick: closePop }, "×")),
        status, chartBox,
        el("div", { class: "ntrd-pop-links" },
          link("NSIG", t("Sinais de notícias", "News signals")), link("PHEME", t("Sentimento por ativo", "Sentiment by security")),
          link("ATTN", t("Atenção na Wikipédia", "Wikipedia attention")), link("CHART", t("Gráfico de preço", "Price chart"))));
      // under the clicked cell, inside the screen (the table scrolls inside .ntrd-scroll, the wrapper does not)
      const bb = wrap.getBoundingClientRect();
      const ab = anchor.getBoundingClientRect();
      pop.style.left = `${Math.max(4, Math.min(ab.left - bb.left, bb.width - 460))}px`;
      pop.style.top = `${Math.max(4, Math.min(ab.bottom - bb.top + 2, bb.height - 300))}px`;
      pop.hidden = false;
      if (series && chart) { chart.removeSeries(series); series = null; repaint = null; }
      chartBox.hidden = true;
      try {
        const d = await api<any>(`/api/ntrd/${encodeURIComponent(r.ticker)}?${qs({ measure: st.measure })}`, { signal: v.signal });
        if (v.signal.aborted || my !== openSeq || popFor !== r.ticker) return;
        const pts = (d.series as any[]).filter((p) => p.value != null);
        status.textContent = pts.length
          ? `${d.bucket_h === 24 ? t("por dia", "per day") : t(`a cada ${d.bucket_h} h`, `every ${d.bucket_h} h`)}${d.via ? ` · via ${d.via}` : ""} · ${t("sem barra = sem cobertura", "no bar = not covered")}`
          : t("Sem dados para este ativo no período.", "No data for this security in the period.");
        if (!pts.length) return;
        chartBox.hidden = false;
        chart ??= makeChart(v, chartBox);
        const daily = d.bucket_h === 24;
        const time = (p: any): Time => (daily ? (String(p.t).slice(0, 10) as Time) : (Math.floor(Date.parse(p.t) / 1000) as UTCTimestamp));
        const asBars = d.kind === "count" || daily;
        if (series) { chart.removeSeries(series); series = null; repaint = null; }
        const s = asBars ? chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: true })
                         : chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false });
        series = s;
        repaint = () => {
          const c = tokens("accent", "chart-line");
          if (asBars) s.setData(pts.map((p) => ({ time: time(p), value: p.value, color: c.accent })));
          else {
            s.applyOptions({ color: c["chart-line"] });
            s.setData(pts.map((p) => ({ time: time(p), value: p.value })));
          }
        };
        repaint();
        chart.timeScale().fitContent();
      } catch (e) {
        if (my === openSeq && popFor === r.ticker && (e as any)?.name !== "AbortError") status.textContent = e instanceof Error ? e.message : String(e);
      }
    }

    await refresh();
    v.every(60_000, () => refresh());
  },
});

/** A number's text with its sign in its own span: tabular figures would give the sign a digit's width ("- 1.30%"). */
function numText(s: string): (string | HTMLElement)[] {
  return /^[+-]/.test(s) ? [el("span", { class: "ntrd-sg" }, s[0]), s.slice(1)] : [s];
}

/** The GN cell's small line-chart glyph (currentColor). */
function gnGlyph(): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 14");

  svg.setAttribute("aria-hidden", "true");
  const axis = document.createElementNS(ns, "path");
  axis.setAttribute("d", "M1.5 1v11.5H15");
  const line = document.createElementNS(ns, "path");
  line.setAttribute("d", "M3.5 10l3.5-4 3 2.5L14 3");
  line.setAttribute("class", "ln");
  for (const p of [axis, line]) {
    p.setAttribute("fill", "none");
    p.setAttribute("stroke", "currentColor");
    p.setAttribute("stroke-width", "1.5");
    svg.append(p);
  }
  return svg;
}
