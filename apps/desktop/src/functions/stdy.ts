// STDY: one catalogue of the chart studies and of the app's modelling screens. Each study shows what it measures and
// opens on the chart, in GEDU (explanation with a live mini chart) or in TDEF (formula and parameters). Study list and
// texts come from studyregistry.ts and gedu-core.ts, model titles and descriptions from the function registry.
import "./altdata.css";
import { lookup, register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card, chip, note } from "./altdata";
import { GUIDES } from "./gedu-core";
import { paramTail } from "./studydefaults";
import { STUDIES } from "./studyregistry";

/** Screens that model or decompose a market, beyond a price study. Only the registered ones are listed. */
const MODELS = ["TECH", "SEAS", "CCRV", "CRKS", "CFVL", "CRVP", "NRGP", "ALGO", "BTST", "OVDV", "SCAN", "DCF"];

const WORDS: Record<string, "overlay" | "osc" | "models"> = { SOBRE: "overlay", OVERLAY: "overlay", OSC: "osc", MODELOS: "models", MODELS: "models" };

function stdy(v: View) {
  const sec = v.ctx.security?.toUpperCase() ?? "";
  const part = v.ctx.tails.map((x) => WORDS[x.toUpperCase()]).find(Boolean) ?? null;
  const go = (word: string) => v.retail(word ? [word] : []);
  v.tool.replaceChildren(
    el("label", {}, t("Ativo ", "Security "), el("input", { class: "field sm", type: "text", value: sec, spellcheck: "false",
      "aria-label": t("Ativo onde aplicar o estudo", "Security to apply the study to"),
      onchange: (e: Event) => v.run(`${(e.target as HTMLInputElement).value.trim().toUpperCase()} STDY`.trim()) })),
    chip(t("Tudo", "All"), !part, () => go("")), chip(t("Sobre o preço", "Over the price"), part === "overlay", () => go("SOBRE")),
    chip(t("Osciladores", "Oscillators"), part === "osc", () => go("OSC")), chip(t("Modelos", "Models"), part === "models", () => go("MODELOS")),
  );
  const rows = STUDIES.filter((s) => !part || s.group === part).map((s) => ({
    id: s.id, name: t(s.pt, s.en), group: s.group === "overlay" ? t("Sobre o preço", "Over the price") : t("Oscilador", "Oscillator"),
    what: GUIDES[s.id] ? t(...GUIDES[s.id]!.what) : "", volume: s.needs.volume ? t("sim", "yes") : "",
  }));
  const button = (label: string, run: () => void, title = "") =>
    el("button", { type: "button", class: "chip", title, disabled: !run, onclick: (e: Event) => { e.stopPropagation(); run(); } }, label);
  const cols: Col<any>[] = [
    { key: "id", label: t("Código", "Code") },
    { key: "name", label: t("Estudo", "Study") },
    { key: "group", label: t("Tipo", "Kind") },
    { key: "what", label: t("O que mede", "What it measures") },
    { key: "volume", label: t("Usa volume", "Needs volume") },
    { key: "open", label: t("Abrir", "Open"), fmt: (_x, r) => el("span", { class: "alt-hrow" },
      el("button", { type: "button", class: "chip", disabled: !sec, title: sec ? "" : t("Digite um ativo no alto", "Type a security at the top"),
        onclick: (e: Event) => { e.stopPropagation(); v.run([sec, "CHART", r.id, ...paramTail(r.id)].join(" ")); } }, t("Gráfico", "Chart")),
      button("GEDU", () => v.run(`${sec} GEDU ${r.id}`.trim())), button("TDEF", () => v.run(`${sec} TDEF ${r.id}`.trim()))) },
  ];
  const models = MODELS.flatMap((code) => {
    const def = lookup(code);
    return def && def.name === code ? [{ code, title: t(...def.title), about: t(...def.help).split(/(?<=\.)\s/)[0]! }] : [];
  });
  fill(v.body, el("div", { class: "alt-root" },
    part !== "models" ? card(`${t("Estudos do gráfico", "Chart studies")} (${rows.length})`,
      table(rows, cols, { fit: true, onRow: (r: any) => v.run(`${sec} GEDU ${r.id}`.trim()) })) : el("span", {}),
    !part || part === "models" ? card(t("Modelos e painéis", "Models and dashboards"),
      table(models, [{ key: "code", label: t("Código", "Code") }, { key: "title", label: t("Nome", "Name") },
        { key: "about", label: t("O que faz", "What it does") }], { fit: true, kit: false,
        onRow: (r: any) => v.run(sec && lookup(r.code)?.needsSecurity ? `${sec} ${r.code}` : r.code) })) : el("span", {}),
    note(t("Aprender: GEDU explica cada estudo com um mini gráfico; TDEF mostra a fórmula e deixa salvar parâmetros; TECH lê os indicadores de um ativo em vários tempos gráficos.",
      "To learn: GEDU explains each study with a mini chart; TDEF shows the formula and saves your parameters; TECH reads one security's indicators on several timeframes."))));
  v.setExport(() => tableExport("stdy", rows, cols.slice(0, 5)));
  v.status({ source: "PersonalBB", base: `${STUDIES.length} ${t("estudos", "studies")}` });
}

register({
  name: "STDY",
  title: ["Estudos gráficos, educação e modelos", "Chart studies, education and models"],
  usage: "[<TICKER>] STDY [SOBRE|OSC|MODELOS]",
  tails: Object.keys(WORDS),
  examples: ["STDY", "PETR4 STDY", "STDY MODELOS"],
  help: [
    "Catálogo dos estudos do gráfico (médias, bandas, osciladores, volume) com o que cada um mede e botões para aplicá-lo no ativo, ver a explicação (GEDU) ou a fórmula e os parâmetros (TDEF), mais os modelos e painéis do app (sazonalidade, curvas, cracks, técnico, backtest, DCF).",
    "Catalogue of the chart studies (averages, bands, oscillators, volume) with what each measures and buttons to apply it to the security, read the explanation (GEDU) or the formula and parameters (TDEF), plus the app's models and dashboards (seasonality, curves, cracks, technicals, backtest, DCF).",
  ],
  render: (v) => stdy(v),
});
