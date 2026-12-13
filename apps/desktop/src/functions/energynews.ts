// ENRG: energy news by subject (oil, gas, power, the whole energy market) with a word filter, over the stories the
// terminal already collects. Worker newsthemes.py: GET /api/newsthemes/{channel}. No new source.
//   ENRG [PETROLEO|GAS|ELETRICIDADE] [palavras]
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table } from "../ui";
import { clock } from "./news-core";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";

interface Story { key: string; title: string; publisher: string; code?: string; latest?: string | null; published_at?: string | null; tickers?: string[] }
interface Channel { items: Story[]; total: number }

const SUBJECTS: { code: string; tails: string[]; pt: string; en: string }[] = [
  { code: "NRGMARKET", tails: ["ENERGIA", "ENERGY"], pt: "Todo o mercado", en: "All energy" },
  { code: "OILMARKET", tails: ["PETROLEO", "OIL"], pt: "Petróleo", en: "Oil" },
  { code: "GASMARKET", tails: ["GAS"], pt: "Gás natural", en: "Natural gas" },
  { code: "PWRMARKET", tails: ["ELETRICIDADE", "POWER"], pt: "Eletricidade", en: "Power" },
];

async function screen(v: View) {
  const words = v.ctx.tails;
  const subject = SUBJECTS.find((s) => words.some((w) => s.tails.includes(w.toUpperCase()))) ?? SUBJECTS[0];
  const q = words.filter((w) => !SUBJECTS.some((s) => s.tails.includes(w.toUpperCase()))).join(" ");
  const search = el("input", { class: "field sm", value: q, placeholder: t("Assunto (ex.: opep, gnl, refinaria)", "Subject (e.g. opec, lng, refinery)"), spellcheck: "false" }) as HTMLInputElement;
  const go = (tail: string) => v.retail([tail, ...search.value.trim().split(/\s+/).filter(Boolean)]);
  search.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") go(subject.tails[0]); });
  v.tool.replaceChildren(el("div", { class: "nrg-bar" },
    el("div", { class: "seg", role: "tablist" }, ...SUBJECTS.map((s) => el("button", { type: "button", role: "tab", class: s === subject ? "on" : "",
      "aria-selected": String(s === subject), onclick: () => go(s.tails[0]) }, t(s.pt, s.en)))),
    search,
    el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`NI ${subject.code}`) }, `NI ${subject.code}`)));
  loading(v, t("notícias de energia", "energy news"));
  try {
    const d = await api<Channel>(`/api/newsthemes/${subject.code}?${qs({ hours: 168, q: q || undefined })}`, { signal: v.signal, timeoutMs: 120_000 });
    if (v.signal.aborted) return;
    const rows = d.items;
    v.subtitle(t(`${d.total} notícias em 7 dias`, `${d.total} stories in 7 days`));
    fill(v.body, rows.length
      ? table(rows, [
        { key: "latest", label: t("Hora", "Time"), width: "90px", raw: (r) => r.latest ?? r.published_at, fmt: (_, r) => clock((r.latest ?? r.published_at) as string, settings.tz) },
        { key: "code", label: t("Fonte", "Source"), width: "90px", title: (r) => r.publisher, fmt: (x, r) => x || r.publisher },
        { key: "title", label: t("Manchete", "Headline"), title: (r) => r.title },
      ], { fit: true, kit: false, onRow: (r) => openStory(v, rows, rows.indexOf(r), newsPrefs()) })
      : el("div", { class: "empty" }, t("Nenhuma notícia sobre isso nos últimos 7 dias.", "No story on this in the last 7 days.")));
    v.status({ source: "NEWS / NI", ingested: null, base: t("notícias já coletadas", "stories already collected") });
    v.setExport(() => ({ name: "enrg", header: ["time", "source", "title"], rows: rows.map((r) => [r.latest ?? r.published_at, r.publisher, r.title]) }));
  } catch (e) {
    if (!v.signal.aborted) showError(v, e);
  }
}

register({
  name: "ENRG",
  title: ["Notícias de energia por assunto", "Energy news by subject"],
  tails: ["ENERGIA", "ENERGY", "PETROLEO", "OIL", "GAS", "ELETRICIDADE", "POWER"],
  usage: "ENRG [PETROLEO | GAS | ELETRICIDADE] [assunto]",
  examples: ["ENRG", "ENRG PETROLEO opep"],
  help: [
    "Busca de notícias de energia por assunto: petróleo, gás natural, eletricidade ou o mercado todo, com filtro por palavras, sobre as notícias dos últimos 7 dias que o terminal já coleta. Cada notícia abre no leitor. Canal completo: NI NRGMARKET.",
    "Energy news search by subject: oil, natural gas, power or the whole market, filtered by words, over the last 7 days of stories the terminal already collects. Each story opens in the reader. Full channel: NI NRGMARKET.",
  ],
  render: (v) => screen(v),
});
