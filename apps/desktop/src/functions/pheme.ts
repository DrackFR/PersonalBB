// PHEME — news sentiment per ticker over time (KRNS AI family; worker sentiment.py). A finance lexicon in Portuguese
// and English scores every headline and lead of the NEWS Brazil feed that names a company (−1…+1, with the matched
// words kept so the screen shows why); the scored items go to an archive of their own, so the series outlives the
// feed's 60-day rotation. GET /api/sentiment?tickers=A,B lists the typed tickers (7- and 30-day level and change);
// GET /api/sentiment/<T> draws the daily series against the price, the same-day and next-day correlation with its n,
// and the latest items. No AI: the lexicon stands on its own. Typed tickers are public names; no watch list or ledger
// is read.
import "./addon.css";
import "./pheme.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, legend, lineChart, skeleton, type Line } from "./addonkit";

type L2 = { pt: string; en: string };
interface Now {
  level7: number | null; change7: number | null; n7: number | null; pos7: number | null; neg7: number | null;
  level30: number | null; change30: number | null; n30: number | null; pos30: number | null; neg30: number | null;
}
interface Hit { term: string; w: number; c: number; neg: boolean; deg: number; flip: boolean; in: "title" | "lead" }
interface Item { key: string; at: string; day: string; publisher: string; title: string; url: string | null; score: number; hits: Hit[]; tickers: string[] }
interface Rel { r: number | null; n: number; band: number | null; status: "ok" | "insufficient"; beyond_band?: boolean; reason?: L2 }
interface Meta { rule: L2; caveat: L2; lexicon: { version: string; terms: number; unscored: string[] }; as_of: string }
interface Detail extends Meta {
  ticker: string; code: string; tickers?: string[]; empty: boolean; price_error: string | null; price_source: string | null;
  history: { archive_first_day: string | null; archive_days: number; ticker_items?: number; ticker_days?: number; first_item_day?: string | null };
  series: { dates: string[]; n: number[]; mean: (number | null)[]; pos: (number | null)[]; neg: (number | null)[]; roll7: (number | null)[];
    roll30: (number | null)[]; chg7: (number | null)[]; chg30: (number | null)[]; close: (number | null)[]; ret: (number | null)[] } | null;
  now: Now; relation: { same_day: Rel; next_day: Rel } | null; items: Item[];
}
interface Row extends Now { ticker: string; code: string; last: { at: string; title: string; url: string | null; score: number } | null; ticker_days: number }
interface Table extends Meta { rows: Row[]; history: { archive_first_day: string | null; archive_days: number } }

const POS_T = 0.1;
const TICK = /^[A-Z0-9][A-Z0-9.\-^]{2,24}$/;
const sg = (v: number | null | undefined, d = 2) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v, d)}`);
const cls = (v: number | null | undefined) => (v == null ? "m" : v >= POS_T ? "up" : v <= -POS_T ? "down" : "");
const pc = (v: number | null | undefined) => (v == null ? "—" : `${num(v * 100, 0)}%`);
const safeUrl = (u: string | null | undefined) => (u && /^https?:\/\//i.test(u) ? u : null);
const ddmm = (d: string) => `${d.slice(8, 10)}/${d.slice(5, 7)}`;
const tl = (x: L2 | undefined) => (x ? (settings.lang === "en" ? x.en : x.pt) : "");

register({
  name: "PHEME",
  title: ["Pheme · sentimento das notícias", "Pheme · news sentiment"],
  ownTab: true,
  usage: "PHEME <TICKER> [TICKER…]",
  examples: ["PHEME PETR4", "PHEME PETR4 VALE3 ITUB4 BBDC4"],
  help: [
    "Pheme (KRNS AI) — sentimento das notícias por ticker ao longo do tempo, por léxico, sem IA. Cada manchete e lead do feed Brasil do NEWS que cita uma empresa recebe uma nota de −1 a +1 por um léxico financeiro em português e inglês (dispara, despenca, lucro recorde, rebaixa, recuperação judicial, beats estimates, downgrade…), com negação (não, sem, nunca), reforço (forte, expressiva) e atenuação (leve, ligeira) e sujeitos inversos (“Selic cai” e “queda da inflação” são positivos); as palavras encontradas aparecem ao lado de cada matéria. Por dia: média, contagem e % positivas/negativas; nível de 7 e 30 dias e a variação contra a janela anterior; correlação da média do dia com o retorno do mesmo pregão e do seguinte, sempre com n — coocorrência, não previsão. As matérias pontuadas ficam num arquivo próprio, então a série passa dos 60 dias do feed; a tela diz quantos dias de histórico existem. Uma nota por matéria vale para todos os tickers marcados nela; ironia e contexto escapam ao léxico.",
    "Pheme (KRNS AI) — news sentiment per ticker over time, by lexicon, no AI. Every headline and lead of the NEWS Brazil feed that names a company gets a score from −1 to +1 from a finance lexicon in Portuguese and English (soars, plunges, record profit, downgrade, bankruptcy, dispara, despenca…), with negation (not, never, without), boosters (sharply, record), dampers (slightly, modest) and inverse subjects (“Selic falls” and “inflation drops” read positive); the matched words are shown next to each item. Per day: mean, count and share positive/negative; 7- and 30-day level and the change against the previous window; correlation of the day's mean with the return of the same session and of the next one, always with n — co-occurrence, not a forecast. Scored items go to an archive of their own, so the series outlives the feed's 60 days; the screen says how many days of history exist. One score per item counts for every ticker tagged in it; irony and context escape a lexicon.",
  ],
  async render(v: View) {
    v.subtitle(t("Sentimento das notícias", "News sentiment"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const typed = [...new Set([v.ctx.security ?? "", ...v.ctx.tails].map((x) => x.trim().toUpperCase()).filter((x) => TICK.test(x)))].slice(0, 40);
    const st = { sel: (typed[0] ?? null) as string | null, table: null as Table | null, d: null as Detail | null, days: 90 };
    const input = el("input", { class: "field ph-in", type: "text", value: typed.join(" "), spellcheck: "false", autocomplete: "off",
      placeholder: "PETR4 VALE3 ITUB4", "aria-label": t("Tickers", "Tickers"),
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") go(); } }) as HTMLInputElement;
    const go = () => {
      const list = [...new Set(input.value.toUpperCase().split(/[\s,;]+/).filter((x) => TICK.test(x)))];
      if (list.length) v.retail(list);
    };
    const histNote = el("div", { class: "adn-note" });
    const tableBox = el("div");
    const detailBox = el("div", { class: "adn-col" });
    const methodBox = el("div");
    let seqT = 0, seqD = 0;

    const loadTable = async () => {
      if (!typed.length) return;
      const my = ++seqT;
      fill(tableBox, skeleton());
      try {
        const d = await api<Table>(`/api/sentiment?${qs({ tickers: typed.join(",") })}`, { signal: sig, timeoutMs: 120_000 });
        if (my !== seqT) return;
        st.table = d;
        paintTable();
        paintMethod(d);
      } catch (e) {
        if (my !== seqT || (e as any)?.name === "AbortError") return;
        fill(tableBox, el("div", { class: "adn-err" }, e instanceof Error ? e.message : String(e)));
      }
    };

    const loadDetail = async () => {
      if (!st.sel) return;
      const my = ++seqD;
      fill(detailBox, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, st.sel)), skeleton()));
      try {
        const d = await api<Detail>(`/api/sentiment/${encodeURIComponent(st.sel)}?${qs({ days: st.days })}`, { signal: sig, timeoutMs: 120_000 });
        if (my !== seqD) return;
        st.d = d;
        paintDetail(d);
        paintMethod(d);
        v.status({ source: t("NEWS (feed Brasil) · léxico ", "NEWS (Brazil feed) · lexicon ") + d.lexicon.version + (d.price_source ? ` · CHART ${d.price_source}` : ""),
          ingested: d.as_of, badge: "fresh", badgeText: t("calculado", "computed") });
      } catch (e) {
        if (my !== seqD || (e as any)?.name === "AbortError") return;
        fill(detailBox, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, st.sel)),
          el("div", { class: "adn-err" }, e instanceof Error ? e.message : String(e))));
      }
    };

    const pick = (tk: string) => { if (tk === st.sel) return; st.sel = tk; paintTable(); loadDetail(); };

    const paintTable = () => {
      const d = st.table;
      if (!d) return;
      const h = d.history;
      fill(histNote, h.archive_first_day
        ? t(`Histórico: ${h.archive_days} dia(s), desde ${date(h.archive_first_day)}.`, `History: ${h.archive_days} day(s), since ${date(h.archive_first_day)}.`)
        : t("Histórico: nenhum item pontuado ainda (o feed do NEWS ainda não marcou tickers).", "History: no scored item yet (the NEWS feed has not tagged any ticker)."));
      fill(tableBox, el("div", { class: "adn-scroll" }, el("table", { class: "grid fit ph-tbl" },
        el("thead", {}, el("tr", {}, ...[["Ticker", ""], [t("7 d", "7 d"), "n"], ["Δ", "n"], ["n", "n"], [t("30 d", "30 d"), "n"], ["Δ", "n"], ["n", "n"]]
          .map(([x, c]) => el("th", { class: c }, x)))),
        el("tbody", {}, ...d.rows.map((r) => el("tr", { class: `pick${r.ticker === st.sel ? " sel" : ""}`, tabindex: "0",
          title: r.last ? `${dateTime(r.last.at)} · ${r.last.title}` : t("sem matérias nos últimos 60 dias", "no item in the last 60 days"),
          onclick: () => pick(r.ticker), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(r.ticker); } } },
          el("td", {}, el("b", {}, r.ticker)),
          el("td", { class: `n ${cls(r.level7)}` }, sg(r.level7)), el("td", { class: `n ${cls(r.change7)}` }, sg(r.change7)), el("td", { class: "n m" }, String(r.n7 ?? 0)),
          el("td", { class: `n ${cls(r.level30)}` }, sg(r.level30)), el("td", { class: `n ${cls(r.change30)}` }, sg(r.change30)), el("td", { class: "n m" }, String(r.n30 ?? 0))))))),
        el("div", { class: "adn-note" }, t("Nível = média das notas por matéria na janela (mín. 3 matérias); Δ = contra a janela anterior de mesmo tamanho. — = sem dados, nunca zero.",
          "Level = mean score per item in the window (min. 3 items); Δ = against the previous window of the same length. — = no data, never zero.")));
    };

    const kpi = (label: string, val: string, sub = "", c = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: c }, val), sub ? el("small", {}, sub) : null);

    const relRow = (label: string, r: Rel) => el("tr", {},
      el("td", {}, label),
      el("td", { class: "n" }, r.r == null ? "—" : sg(r.r)),
      el("td", { class: "n" }, String(r.n)),
      el("td", { class: "n m" }, r.band == null ? "—" : `±${num(r.band, 2)}`),
      el("td", { class: r.status === "ok" ? (r.beyond_band ? "" : "m") : "m" }, r.status !== "ok" ? tl(r.reason)
        : r.beyond_band ? t("fora da faixa: associação visível nesta amostra", "outside the band: an association in this sample")
          : t("dentro da faixa: indistinguível de zero", "inside the band: indistinguishable from zero")));

    const hitChip = (h: Hit) => {
      const marks = [h.neg ? t("negado ×−0,75", "negated ×−0.75") : "", h.deg > 0 ? t("reforçado ×1,5", "boosted ×1.5") : h.deg < 0 ? t("atenuado ×0,5", "damped ×0.5") : "",
        h.flip ? t("invertido (sujeito inverso)", "flipped (inverse subject)") : "", h.in === "lead" ? t("no lead ×0,5", "in the lead ×0.5") : ""].filter(Boolean);
      return el("span", { class: `ph-hit ${h.c > 0 ? "up" : "down"}${h.in === "lead" ? " ld" : ""}`,
        title: `${t("peso", "weight")} ${sg(h.w, 1)} → ${sg(h.c, 2)}${marks.length ? ` · ${marks.join(" · ")}` : ""}` },
        `${h.neg ? "¬" : ""}${h.flip ? "⇄" : ""}${h.term}${h.deg > 0 ? "↑" : h.deg < 0 ? "↓" : ""}`);
    };

    const paintDetail = (d: Detail) => {
      if (d.empty || !d.series) {
        fill(detailBox, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, d.ticker)),
          el("div", { class: "empty" }, t("Ainda não há matérias pontuadas. O PHEME lê o que o NEWS guardou: deixe o feed Brasil do NEWS ativo e volte depois.",
            "No scored item yet. PHEME reads what NEWS stored: keep the NEWS Brazil feed enabled and come back later."))));
        return;
      }
      const s = d.series, n = d.now, h = d.history;
      const labels = s.dates.map(ddmm);
      const sl: Line[] = [
        { name: t("Média do dia", "Daily mean"), color: "var(--text-muted)", values: s.mean, width: 1 },
        { name: t("Nível 7 d", "7-day level"), color: "var(--accent)", values: s.roll7, width: 1.8 },
        { name: t("Nível 30 d", "30-day level"), color: "var(--series-2)", values: s.roll30, width: 1.8 },
      ];
      const pl: Line[] = [{ name: t("Fechamento", "Close"), color: "var(--series-3)", values: s.close, width: 1.5 }];
      const hasPx = s.close.some((x) => x != null);
      const days = el("div", { class: "seg sm", role: "group", "aria-label": t("Período", "Period") },
        ...[30, 90, 180, 365].map((k) => el("button", { type: "button", "aria-pressed": String(st.days === k), onclick: () => { st.days = k; loadDetail(); } }, `${k} d`)));
      const totalN = s.n.reduce((a, b) => a + b, 0);
      fill(detailBox,
        el("div", { class: "adn-kpis" },
          kpi(t("Nível 7 d", "7-day level"), sg(n.level7), `n ${n.n7 ?? 0} · Δ ${sg(n.change7)}`, cls(n.level7)),
          kpi(t("Nível 30 d", "30-day level"), sg(n.level30), `n ${n.n30 ?? 0} · Δ ${sg(n.change30)}`, cls(n.level30)),
          kpi(t("Positivas / negativas 30 d", "Positive / negative 30 d"), `${pc(n.pos30)} / ${pc(n.neg30)}`, t(`nota ≥ +${num(POS_T, 2)} / ≤ −${num(POS_T, 2)}`, `score ≥ +${num(POS_T, 2)} / ≤ −${num(POS_T, 2)}`)),
          kpi(t("Histórico", "History"), t(`${h.archive_days} dias`, `${h.archive_days} days`),
            t(`desde ${date(h.archive_first_day)} · ${h.ticker_days ?? 0} dia(s) com matérias`, `since ${date(h.archive_first_day)} · ${h.ticker_days ?? 0} day(s) with items`))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, d.ticker), el("span", {}, (d.tickers ?? []).join(" · ")), el("span", { class: "adn-fill" }), days),
          el("div", { class: "adn-sub" }, t(`Sentimento (−1 a +1) · ${totalN} matéria(s) no período`, `Sentiment (−1 to +1) · ${totalN} item(s) in the period`)),
          legend(sl), lineChart(labels, sl, (x) => num(x, 2), 170),
          el("div", { class: "adn-sub" }, t("Preço (fechamento ajustado do CHART)", "Price (CHART adjusted close)")),
          hasPx ? lineChart(labels, pl, (x) => num(x, 2), 120)
            : el("div", { class: "adn-note" }, d.price_error ? t(`Preço indisponível: ${d.price_error}`, `Price unavailable: ${d.price_error}`) : t("Sem pregões no período.", "No sessions in the period."))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Relação com o preço", "Relation with the price")), el("span", { class: "adn-fill" }), el("span", {}, t("desde o início do arquivo", "since the archive began"))),
          d.relation ? el("div", { class: "adn-scroll" }, el("table", { class: "grid fit" },
            el("thead", {}, el("tr", {}, ...[[t("Média do dia × retorno", "Day mean × return"), ""], ["r", "n"], ["n", "n"], [t("faixa ±2/√n", "band ±2/√n"), "n"], ["", ""]].map(([x, c]) => el("th", { class: c }, x)))),
            el("tbody", {}, relRow(t("mesmo pregão", "same session"), d.relation.same_day), relRow(t("pregão seguinte", "next session"), d.relation.next_day))))
            : el("div", { class: "adn-note" }, d.price_error ? t(`Sem preço: ${d.price_error}`, `No price: ${d.price_error}`) : t("Sem preço.", "No price.")),
          el("div", { class: "adn-note" }, t("Correlação de Pearson entre a nota média dos dias de pregão com matérias e o retorno. O mesmo pregão mistura notícia que segue o preço com notícia que o antecede; o seguinte também não é previsão: um ticker, poucos meses, sem teste fora da amostra.",
            "Pearson correlation between the mean score of session days with items and the return. The same session mixes news that follows the price with news that precedes it; the next one is not a forecast either: one ticker, a few months, no out-of-sample test."))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Últimas matérias", "Latest items")), el("span", { class: "adn-fill" }), el("span", {}, t("¬ negado · ↑ reforçado · ↓ atenuado · ⇄ invertido · itálico = lead", "¬ negated · ↑ boosted · ↓ damped · ⇄ flipped · italic = lead"))),
          d.items.length ? el("div", { class: "adn-scroll" }, el("table", { class: "grid fit ph-items" },
            el("thead", {}, el("tr", {}, ...[[t("Quando", "When"), ""], [t("Veículo", "Outlet"), ""], [t("Manchete", "Headline"), ""], [t("Nota", "Score"), "n"], [t("Palavras", "Words"), ""]].map(([x, c]) => el("th", { class: c }, x)))),
            el("tbody", {}, ...d.items.map((it) => {
              const u = safeUrl(it.url);
              return el("tr", {},
                el("td", { class: "m ph-when" }, dateTime(it.at)), el("td", { class: "m" }, it.publisher),
                el("td", { class: "ph-hl" }, u ? el("a", { href: u, target: "_blank", rel: "noopener noreferrer" }, it.title) : it.title),
                el("td", { class: `n ${cls(it.score)}` }, sg(it.score)),
                el("td", { class: "ph-hits" }, ...(it.hits.length ? it.hits.map(hitChip) : [el("span", { class: "m" }, t("nenhum termo", "no term"))])));
            }))))
            : el("div", { class: "empty" }, t("Nenhuma matéria deste ticker no arquivo.", "No item of this ticker in the archive."))));
    };

    const paintMethod = (m: Meta) => fill(methodBox, el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Método e limites", "Method and limits")), el("span", { class: "adn-fill" }), el("span", {}, `${m.lexicon.version} · ${m.lexicon.terms} ${t("termos", "terms")}`)),
      el("ul", { class: "adn-caveats" },
        el("li", {}, tl(m.rule)),
        el("li", { class: "warn" }, tl(m.caveat)),
        el("li", {}, t(`Fora do léxico de propósito (direção depende do que vem depois, ou anúncio de rotina): ${m.lexicon.unscored.join(", ")}.`,
          `Left out of the lexicon on purpose (direction depends on what follows, or routine announcement): ${m.lexicon.unscored.join(", ")}.`)))));

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Pheme", ["sentimento das notícias por ticker · léxico, sem IA", "news sentiment per ticker · lexicon, no AI"], familyNav("PHEME", v)),
      el("div", { class: "adn-body" },
        el("div", { class: "adn-col" },
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Tickers", "Tickers"))),
            el("div", { class: "adn-row" }, input, el("button", { type: "button", class: "btn primary", onclick: go }, t("Ver", "Show"))),
            histNote, tableBox),
          methodBox),
        detailBox)));

    if (!typed.length) {
      fill(detailBox, el("div", { class: "empty" }, t("Digite um ou mais tickers (ex.: PETR4 VALE3) e clique em Ver.", "Type one or more tickers (e.g. PETR4 VALE3) and click Show.")));
      input.focus();
      return;
    }
    loadTable();
    loadDetail();
  },
});
