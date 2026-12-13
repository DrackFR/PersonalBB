// Themed TOP pages (worker: newsthemes.themed): TOP ECO, TOP BON, TOP EM, TOP CM and the CTOP / ETOP mnemonics — the
// public feeds sorted by the channel classification, the most covered stories first, then one block per section.
import "./bi.css";
import "./news.css";
import "./top.css";
import { api, qs } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { numberKeys } from "../screen";
import { load, settings } from "../state";
import type { View } from "../types";
import { el, fill, showError, loading } from "../ui";
import { clock, whenOf, type Story } from "./news-core";
import { rowCursor } from "./newskit";
import { openStory } from "./storyreader";
import { newsPrefs } from "./newsai";
import { themeOfTails, type Theme } from "./topthemes-core";

const HIDDEN_KEY = "pbb.top.sources";

export async function renderThemed(v: View, theme: Theme) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const hoursWord = words.find((x) => /^\d{2,3}H$/.test(x));
  const hours = hoursWord ? Number(hoursWord.slice(0, -1)) : 48;
  const prefs = newsPrefs();
  loading(v, t("notícias", "news"));
  let data: any = null;
  let narrow = "";
  const left = el("div", { class: "top-left", "data-stories": "" });
  const cursor = rowCursor(v, left);
  let shown: Story[] = [];
  const open = (i: number) => openStory(v, shown, i, prefs);
  numberKeys(v, (n) => (shown[n - 1] ? (open(n - 1), true) : false));
  const input = el("input", { class: "top-fin", placeholder: t("<Filtrar>", "<Narrow>"), "aria-label": t("Filtrar manchetes", "Narrow headlines") }) as HTMLInputElement;
  input.addEventListener("input", () => { narrow = input.value.trim().toLowerCase(); draw(); });
  input.addEventListener("keydown", (e) => e.stopPropagation());
  const HOURS = [24, 48, 72, 168];
  const tool = el("div", { class: "top-fline" }, el("div", { class: "top-amber" }, input), el("span", { class: "top-sp" }),
    ...HOURS.map((h) => el("button", { type: "button", class: `top-dbtn${h === hours ? " on" : ""}`, onclick: () => v.retail([...words.filter((x) => x !== hoursWord), `${h}H`]) },
      h < 48 ? "24 h" : `${h / 24} d`)));
  v.tool.replaceChildren(el("div", { class: "top-head" }, tool));

  const hidden = load<string[]>(HIDDEN_KEY, []);
  const pass = (s: Story) => !hidden.includes(s.publisher) && (!narrow || `${s.title} ${s.summary ?? ""}`.toLowerCase().includes(narrow));
  const row = (s: Story) => {
    shown.push(s);
    const i = shown.length - 1;
    return el("div", { class: "top-row", role: "button", tabindex: "0", "data-row": "", "data-key": s.key,
      title: [s.title, s.summary ?? "", s.publisher].filter(Boolean).join("\n\n"), onclick: () => open(i) },
      el("span", { class: "top-n" }, `${i + 1})`),
      el("span", { class: "top-hl" }, s.title),
      el("span", { class: "top-src", title: s.publisher }, s.code),
      el("span", { class: "top-tm", title: whenOf(s) ? dateTime(whenOf(s)) : "" }, clock(whenOf(s), settings.tz, new Date(), settings.lang === "en" ? "en" : "pt")),
      (s.outlets ?? 1) > 1 ? el("span", { class: "top-bdg", title: `${s.outlets} ${t("veículos", "outlets")}` }, String(Math.min(9, s.outlets))) : el("span", {}));
  };
  const head = (title: string, extra = "") => el("div", { class: "top-sh" }, el("span", { class: "top-sht" }, title), el("span", { class: "top-pnum" }, extra));
  function draw() {
    if (!data) return;
    shown = [];
    const out: HTMLElement[] = [];
    const top = (data.top as Story[]).filter(pass);
    if (top.length) out.push(head(t("Mais cobertas", "Most covered")), ...top.map(row));
    for (const sec of data.sections) {
      const rows = (sec.items as Story[]).filter(pass);
      if (rows.length) out.push(head(t(sec.pt, sec.en), String(sec.total)), ...rows.map(row));
    }
    if (!shown.length) out.push(el("div", { class: "top-empty" }, narrow ? t("Nenhuma notícia com este filtro.", "No story matches this filter.")
      : t("Nenhuma notícia deste tema na janela escolhida.", "No story of this theme in the chosen window.")));
    fill(left, ...out);
    cursor.restore();
    v.setExport(() => ({ name: `top-${theme}`, header: ["n", "manchete", "fonte", "hora", "secao", "veiculos", "url"],
      rows: shown.map((s: any, i) => [i + 1, s.title, s.publisher, whenOf(s), s.section ?? "", s.outlets ?? 1, s.url ?? ""]) }));
  }
  async function refresh() {
    try {
      data = await api(`/api/newsthemes/top/${theme}?${qs({ hours })}`, { signal: v.signal, timeoutMs: 60_000 });
    } catch (e) {
      if (v.signal.aborted) return;
      if (!data) showError(v, e);
      return;
    }
    if (v.signal.aborted) return;
    if (!left.isConnected) v.body.replaceChildren(el("div", { class: "top-grid solo" }, left));
    draw();
    v.subtitle(t(data.pt, data.en));
    v.status({ source: data.source, ingested: data.as_of, base: `${data.total} ${t("notícias", "stories")} · ${hours} h · ${t("classificação por dicionário (NI)", "dictionary classification (NI)")}` });
  }
  await refresh();
  v.every(() => 120_000, refresh);
}

const HELP: Record<"CTOP" | "ETOP", [string, string]> = {
  CTOP: ["Principais notícias de commodities: os feeds públicos do app (imprensa, setorial, bancos e órgãos oficiais) filtrados pelos canais de commodities e energia, primeiro as mais cobertas, depois Energia, Metais, Agricultura e Outras. Classificação por dicionário (a mesma do NI), sem IA.",
    "Top commodity news: the app's public feeds (press, trade press, banks and official bodies) filtered by the commodity and energy channels, the most covered first, then Energy, Metals, Agriculture and Other. Dictionary classification (the same as NI), no AI."],
  ETOP: ["Principais notícias de energia: petróleo, gás, energia elétrica e renováveis dos feeds públicos do app (EIA, IEA, agências e imprensa), as mais cobertas primeiro e depois por assunto. Classificação por dicionário (a mesma do NI), sem IA.",
    "Top energy news: oil, gas, power and renewables from the app's public feeds (EIA, IEA, agencies and press), the most covered first and then by subject. Dictionary classification (the same as NI), no AI."],
};

register({ name: "CTOP", title: ["Principais notícias de commodities", "Top Commodity News"], usage: "CTOP [24H|48H|72H|168H]",
  tails: ["24H", "48H", "72H", "168H"], examples: ["CTOP", "CTOP 168H"], help: HELP.CTOP, render: (v: View) => renderThemed(v, "cm") });
register({ name: "ETOP", title: ["Principais notícias de energia", "Top Energy News"], usage: "ETOP [24H|48H|72H|168H]",
  tails: ["24H", "48H", "72H", "168H"], examples: ["ETOP", "ETOP 24H"], help: HELP.ETOP, render: (v: View) => renderThemed(v, "nrg") });

export { themeOfTails };
