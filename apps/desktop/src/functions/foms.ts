// FOMS: what changed between two statements (FOMC, Copom), how the committee voted, and the Fed's projections
// (worker fomsdiff.py, docs/fomsdiff.md).
import { api, qs } from "../api";
import { register } from "../command";
import { bilingual, date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { diffSides, signed } from "./macrosurv-core";
import { seg, sect, sourceList, statusOf, tile } from "./macrosurv";

const TABS: [string, string, string][] = [["DIFF", "Comparar", "Compare"], ["VOTES", "Votos", "Votes"], ["DOTS", "Projeções", "Projections"]];
const BCB = ["BCB", "COPOM", "BR"];

const tabOf = (tails: string[]) => TABS.find(([k]) => tails.includes(k))?.[0] ?? "DIFF";
const bankOf = (tails: string[]) => (tails.some((x) => BCB.includes(x)) ? "BCB" : "FED");
const dayTail = (tails: string[], prefix: string) => tails.find((x) => x.startsWith(`${prefix}=`))?.slice(2);

function toolbar(v: View, tab: string, bank: string) {
  const rest = (drop: string[]) => v.ctx.tails.filter((x) => !drop.includes(x) && !x.startsWith("A=") && !x.startsWith("B="));
  v.tool.replaceChildren(
    seg(TABS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === tab, run: () => v.retail([...rest(TABS.map((x) => x[0])), k]) }))),
    el("span", { class: "tb-spacer" }),
    seg([{ label: "FOMC", on: bank === "FED", run: () => v.retail(rest(["FED", "FOMC", ...BCB])) },
      { label: "Copom", on: bank === "BCB", run: () => v.retail([...rest(["FED", "FOMC", ...BCB]), "BCB"]) }]));
}

const decisionText = (head: any) => {
  if (head.selic !== undefined && head.selic !== null) return `Selic ${num(head.selic, 2)}%`;
  const d = head.decision;
  if (!d) return null;
  const verb = d.action === "raise" ? t("alta", "raise") : d.action === "lower" ? t("corte", "cut") : t("manutenção", "hold");
  const range = d.low !== null && d.high !== null ? ` · ${num(d.low, 2)}–${num(d.high, 2)}%` : "";
  return `${verb}${d.bp ? ` ${signed(d.bp, 0)} ${t("pb", "bp")}` : ""}${range}`;
};

const marked = (parts: [boolean, string][], tag: "ins" | "del") => parts.flatMap(([on, text], i) => [i ? " " : "", on ? el(tag, {}, text) : text]);

function sentence(item: any): HTMLElement {
  if (item.kind !== "changed") return el("div", { class: `ms-s ${item.kind}` }, item.text);
  const sides = diffSides(item.ops);
  return el("div", { class: "ms-s changed" },
    el("div", {}, marked(sides.new, "ins")),
    el("div", { class: "ms-was" }, t("antes: ", "was: "), marked(sides.old, "del")));
}

async function diffTab(v: View, bank: string) {
  const d = await api(`/api/foms/diff?${qs({ bank, a: dayTail(v.ctx.tails, "A"), b: dayTail(v.ctx.tails, "B") })}`, { signal: v.signal, timeoutMs: 90_000 });
  const pick = (prefix: "A" | "B", current: string, label: string) => {
    const select = el("select", { class: "field", "aria-label": label },
      d.dates.map((day: string) => el("option", { value: day, selected: day === current }, date(day)))) as HTMLSelectElement;
    select.addEventListener("change", () => {
      const kept = v.ctx.tails.filter((x) => !x.startsWith("A=") && !x.startsWith("B="));
      const a = prefix === "A" ? select.value : d.a.date, b = prefix === "B" ? select.value : d.b.date;
      v.retail([...kept, `A=${a}`, `B=${b}`]);
    });
    return el("label", {}, label, " ", select);
  };
  const stats = d.stats;
  const onlyChanges = el("input", { type: "checkbox" }) as HTMLInputElement;
  const list = el("div", { class: "ms-diff" });
  const draw = () => fill(list, ...d.items.filter((x: any) => !onlyChanges.checked || x.kind !== "same").map(sentence));
  onlyChanges.addEventListener("change", draw);
  draw();
  v.subtitle(`${bank === "FED" ? "FOMC" : "Copom"} · ${date(d.a.date)} → ${date(d.b.date)}`);
  fill(v.body, el("div", { class: "ms" },
    el("div", { class: "ms-pick" }, pick("A", d.a.date, t("De", "From")), pick("B", d.b.date, t("Para", "To")),
      el("label", { class: "bb-opt" }, onlyChanges, t("só o que mudou", "changes only"))),
    el("div", { class: "kpis sm" },
      tile(t("Decisão anterior", "Earlier decision"), decisionText(d.a), date(d.a.date)),
      tile(t("Decisão nova", "Later decision"), decisionText(d.b), date(d.b.date)),
      tile(t("Frases alteradas", "Changed sentences"), String(stats.changed), t(`${stats.added} novas · ${stats.removed} removidas · ${stats.same} iguais`, `${stats.added} added · ${stats.removed} removed · ${stats.same} unchanged`), { calc: true }),
      tile(t("Semelhança do texto", "Text similarity"), `${num(stats.similarity * 100, 0)}%`, null, { calc: true })),
    list,
    el("div", { class: "note" },
      d.a.url ? el("a", { href: d.a.url, target: "_blank", rel: "noreferrer" }, t("Comunicado anterior", "Earlier statement")) : null, " · ",
      d.b.url ? el("a", { href: d.b.url, target: "_blank", rel: "noreferrer" }, t("Comunicado novo", "Later statement")) : null,
      t(" · comparação calculada aqui, frase a frase (sem modelo de IA).", " · comparison computed here, sentence by sentence (no AI model).")),
    sourceList({ [d.source]: d })));
  const cols: Col<any>[] = [{ key: "kind", label: t("Tipo", "Kind") }, { key: "old", label: t("Antes", "Before") }, { key: "text", label: t("Depois", "After") }];
  v.setExport(() => tableExport(`${bank.toLowerCase()}_statement_diff_${d.b.date}`, d.items, cols));
  statusOf(v, d.source, { [d.source]: d }, d.fixture, 24 * 60);
}

async function votesTab(v: View, bank: string) {
  const d = await api(`/api/foms/votes?${qs({ bank, n: 24 })}`, { signal: v.signal, timeoutMs: 120_000 });
  const meetingCols: Col<any>[] = [
    { key: "date", label: t("Reunião", "Meeting"), fmt: (x, r) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer" }, date(x)) : date(x)), raw: (r) => r.date },
    { key: "decision", label: t("Decisão", "Decision"), fmt: (_, r) => decisionText({ decision: r.decision }), raw: (r) => r.decision?.bp },
    { key: "count", label: t("Placar", "Count"), num: true, fmt: (c) => (c ? `${c.for}–${c.against}` : null), raw: (r) => r.count?.against },
    { key: "dissents", label: t("Dissidências", "Dissents"), fmt: (_, r) => (r.dissents.length ? el("div", {}, r.dissents.map((x: any) =>
      el("div", { title: x.preference }, x.name, " ", el("span", { class: "ms-m" }, x.direction === "hawkish" ? t("(mais duro)", "(hawkish)") : x.direction === "dovish" ? t("(mais brando)", "(dovish)") : t("(outro)", "(other)"))))) : null), raw: (r) => r.dissents.length },
  ];
  const memberCols: Col<any>[] = [
    { key: "name", label: t("Membro", "Member") },
    { key: "named_for", label: t("A favor (nomeado)", "Named for"), num: true },
    { key: "dissents", label: t("Dissidências", "Dissents"), num: true },
    { key: "hawkish", label: t("Mais duro", "Hawkish"), num: true },
    { key: "dovish", label: t("Mais brando", "Dovish"), num: true },
    { key: "other", label: t("Outro", "Other"), num: true },
    { key: "last_dissent", label: t("Última", "Latest"), fmt: (x) => date(x), raw: (r) => r.last_dissent },
  ];
  v.subtitle(`${bank === "FED" ? "FOMC" : "Copom"} · ${t("votos", "votes")}`);
  const roster = d.roster;
  fill(v.body, el("div", { class: "ms" },
    sect(t(`Últimas ${d.meetings.length} reuniões`, `Last ${d.meetings.length} meetings`)),
    el("div", { class: "ms-scroll" }, table(d.meetings, meetingCols)),
    sect(t("Por membro nestas reuniões", "By member over these meetings")),
    el("div", { class: "ms-scroll" }, table(d.members, memberCols)),
    bank === "FED" ? el("div", { class: "note" }, t("A partir de 2026 alguns comunicados trazem só o placar e os dissidentes: quem votou a favor não é deduzido.", "Some statements from 2026 on give only the count and the dissenters: who voted for is not inferred.")) : null,
    roster ? el("div", {}, sect(t(`Composição do FOMC (tabela de ${date(roster.as_of)})`, `FOMC membership (table of ${date(roster.as_of)})`)),
      el("div", { class: "note" }, el("b", {}, t("Titulares: ", "Members: ")), roster.members.join(" · "), el("br", {}),
        el("b", {}, t("Suplentes: ", "Alternates: ")), roster.alternates.join(" · "), el("br", {}),
        el("b", {}, t("Rodízio 2027: ", "2027 rotation: ")), roster.rotation_2027.join(", "), " · ",
        el("a", { href: roster.url, target: "_blank", rel: "noreferrer" }, "federalreserve.gov"))) : null,
    d.errors.length ? el("div", { class: "note warn" }, d.errors.map((x: any) => `${date(x.date)}: ${bilingual(x.error)}`).join(" · ")) : null,
    sourceList({ [d.source]: d })));
  v.setExport(() => tableExport(`${bank.toLowerCase()}_votes`, d.members, memberCols));
  statusOf(v, d.source, { [d.source]: d }, d.fixture, 24 * 60);
}

async function dotsTab(v: View) {
  const d = await api("/api/foms/dots", { signal: v.signal, timeoutMs: 90_000 });
  const years: string[] = d.table?.years ?? d.dots?.years ?? [];
  const yearLabel = (y: string) => (y.toLowerCase().startsWith("longer") ? t("Longo prazo", "Longer run") : y);
  const sepRows = (d.table?.variables ?? []).map((x: any) => ({ name: x.name, ...Object.fromEntries(years.map((y, i) => [y, x.median[i] ?? null])),
    previous: x.previous_label, _prev: x.previous, _range: x.range }));
  const sepCols: Col<any>[] = [{ key: "name", label: t("Variável (mediana, %)", "Variable (median, %)") },
    ...years.map((y, i): Col<any> => ({ key: y, label: yearLabel(y), num: true, fmt: (x) => (x === null ? null : num(x, 1)),
      title: (r) => [r._range?.[i] ? `${t("faixa", "range")} ${r._range[i]}` : "", r._prev?.[i] !== null && r._prev?.[i] !== undefined ? `${r.previous}: ${num(r._prev[i], 1)}` : ""].filter(Boolean).join(" · ") }))];
  const dotRows = (d.dots?.rows ?? []).map((r: any) => ({ rate: r.rate, ...Object.fromEntries(d.dots.years.map((y: string, i: number) => [y, r.counts[i] ?? null])) }));
  const dotCols: Col<any>[] = [{ key: "rate", label: t("Juro (%)", "Rate (%)"), num: true, fmt: (x) => num(x, 3) },
    ...(d.dots?.years ?? []).map((y: string): Col<any> => ({ key: y, label: yearLabel(y), num: true,
      fmt: (n) => (n ? el("span", { title: `${n} ${t("participantes", "participants")}` }, "●".repeat(Math.min(n, 19))) : ""), raw: (r) => r[y] }))];
  v.subtitle(t(`Projeções do FOMC · ${date(d.date)}`, `FOMC projections · ${date(d.date)}`));
  fill(v.body, el("div", { class: "ms" },
    sect(t("Sumário das projeções (mediana)", "Summary of projections (median)")),
    el("div", { class: "ms-scroll" }, table(sepRows, sepCols, { sortable: false, kit: false })),
    d.dots ? sect(t("Pontos: participantes por nível de juro no fim do ano", "Dots: participants per year-end rate level")) : null,
    d.dots ? el("div", { class: "ms-scroll" }, table(dotRows, dotCols, { sortable: false, kit: false })) : null,
    d.dot_median ? el("div", { class: "note" }, t("Mediana dos pontos (calculada): ", "Median of the dots (computed): "),
      d.dot_median.map((x: number | null, i: number) => `${yearLabel(d.dots.years[i])} ${x === null ? "—" : num(x, 3)}`).join(" · ")) : null,
    sourceList({ [d.source]: d })));
  v.setExport(() => tableExport("fomc_sep", sepRows, sepCols));
  statusOf(v, d.source, { [d.source]: d }, d.fixture, 7 * 24 * 60);
}

register({
  name: "FOMS",
  title: ["Comunicados e votos — FOMC e Copom", "Statements and votes — FOMC and Copom"],
  examples: ["FOMS", "FOMS BCB", "FOMS VOTES", "FOMS DOTS"],
  usage: "FOMS [DIFF|VOTES|DOTS] [FED|BCB] [A=AAAA-MM-DD B=AAAA-MM-DD]",
  help: [
    "Compara dois comunicados do FOMC ou do Copom frase a frase (novas, removidas e alteradas, com as palavras marcadas), calculado aqui, sem IA. VOTES: placar e dissidências por reunião e por membro, com a direção da dissidência (mais dura ou mais branda que a decisão) quando o texto permite dizer, e a composição do FOMC (tabela datada). DOTS: medianas do Sumário de Projeções Econômicas e o gráfico de pontos. Textos: federalreserve.gov e API do BCB.",
    "Compares two FOMC or Copom statements sentence by sentence (added, removed and changed, with the words marked), computed here, no AI. VOTES: count and dissents per meeting and per member, with the direction of each dissent (more hawkish or more dovish than the decision) when the text says, and the FOMC membership (dated table). DOTS: medians of the Summary of Economic Projections and the dot plot. Texts: federalreserve.gov and the BCB API.",
  ],
  aliases: ["FOMV"],
  tails: ["DIFF", "VOTES", "DOTS", "FED", "FOMC", "BCB", "COPOM", "BR"],
  async render(v) {
    const tab = tabOf(v.ctx.tails), bank = tab === "DOTS" ? "FED" : bankOf(v.ctx.tails);
    toolbar(v, tab, bank);
    loading(v, bank === "BCB" ? "BCB" : "Federal Reserve");
    try {
      if (tab === "VOTES") await votesTab(v, bank);
      else if (tab === "DOTS") await dotsTab(v);
      else await diffTab(v, bank);
    } catch (e) {
      showError(v, e);
    }
  },
});
