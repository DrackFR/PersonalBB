// PDF (Personal Defaults): the preferences that pre-fill screens — language, time zone, keys, startup and table look,
// and the CHART defaults — on one page, editable in place, with a CSV export. It writes the same stores as
// Settings and ⚙ → Chart defaults (state.ts settings, chartdefaults.ts); nothing new is stored.
import "./altdata.css";
import { applyAppearance } from "../appearance";
import { register } from "../command";
import { t } from "../format";
import { save, saveSettings, settings } from "../state";
import type { View } from "../types";
import { el, fill, table } from "../ui";
import { card, note } from "./altdata";
import { chartDefaults, saveChartDefaults, type ChartDefaults } from "./chartdefaults";

interface Pref { key: string; label: string; value: string; options: [string, string][]; set: (v: string) => void }

const yesNo = (): [string, string][] => [["on", t("sim", "yes")], ["off", t("não", "no")]];
const words = (list: string[]): [string, string][] => list.map((x) => [x, x]);
const ZONES = ["America/Sao_Paulo", "America/New_York", "America/Chicago", "Europe/London", "Europe/Frankfurt", "Asia/Tokyo", "UTC"];

function control(p: Pref, after: () => void): HTMLElement {
  const options = p.options.some(([v]) => v === p.value) ? p.options : [[p.value, p.value] as [string, string], ...p.options];
  return el("select", { class: "field sm", "aria-label": p.label, onchange: (e: Event) => { p.set((e.target as HTMLSelectElement).value); after(); } },
    ...options.map(([value, text]) => el("option", { value, selected: value === p.value }, text)));
}

function general(v: View): Pref[] {
  const commit = () => { saveSettings(); applyAppearance(); };
  return [
    { key: "lang", label: t("Idioma", "Language"), value: settings.lang, options: [["pt", "Português (BR)"], ["en", "English"]], set: (x) => v.run(`:lang ${x}`) },
    { key: "tz", label: t("Fuso horário", "Time zone"), value: settings.tz, options: words(ZONES), set: (x) => v.run(`:tz ${x}`) },
    { key: "keys", label: t("Teclas F2–F12", "F2–F12 keys"), value: settings.yellowKeys ?? "app",
      options: [["app", t("do aplicativo", "app's own")], ["bloomberg", t("amarelas do terminal", "terminal's yellow keys")]], set: (x) => v.run(`:keys ${x}`) },
    { key: "alias", label: t("Aceitar apelidos de funções", "Accept function aliases"), value: settings.aliases ? "on" : "off", options: yesNo(), set: (x) => v.run(`:alias ${x}`) },
    { key: "favbar", label: t("Barra de favoritos", "Favorites bar"), value: settings.favBar === false ? "off" : "on", options: yesNo(), set: (x) => v.run(`:favbar ${x}`) },
    { key: "startOn", label: t("Abrir ao iniciar", "Open at startup"), value: settings.startOn ?? "home",
      options: [["home", "HOME"], ["last", t("último espaço aberto", "last open workspace")]], set: (x) => { settings.startOn = x as "home" | "last"; commit(); } },
    { key: "density", label: t("Densidade das tabelas", "Table density"), value: settings.density ?? "standard",
      options: [["standard", t("padrão", "standard")], ["compact", t("compacta", "compact")], ["comfortable", t("folgada", "comfortable")]],
      set: (x) => { if (x === "compact" || x === "comfortable") settings.density = x; else delete settings.density; commit(); } },
    { key: "tickFlash", label: t("Piscar nos ticks de preço", "Flash on price ticks"), value: settings.tickFlash === false ? "off" : "on", options: yesNo(),
      set: (x) => { if (x === "on") delete settings.tickFlash; else settings.tickFlash = false; commit(); } },
  ];
}

function chart(): Pref[] {
  const d = chartDefaults();
  const set = (patch: Partial<ChartDefaults>) => saveChartDefaults(patch);
  return [
    { key: "period", label: t("Período do gráfico diário", "Daily chart range"), value: d.period, options: words(["1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX"]), set: (x) => set({ period: x }) },
    { key: "style", label: t("Tipo de gráfico", "Chart type"), value: d.style, options: words(["MTN", "LINE", "CANDLE", "BARS", "HA"]), set: (x) => set({ style: x }) },
    { key: "scale", label: t("Escala de preço", "Price scale"), value: d.scale, options: [["N", t("linear", "linear")], ["LOG", "log"], ["PCT", "%"]], set: (x) => set({ scale: x as "N" | "LOG" | "PCT" }) },
    { key: "maOn", label: t("Médias móveis ligadas", "Moving averages on"), value: d.maOn ? "on" : "off", options: yesNo(), set: (x) => set({ maOn: x === "on" }) },
    { key: "fast", label: t("Média curta (barras)", "Short average (bars)"), value: String(d.fast), options: words(["9", "10", "20", "21", "50"]), set: (x) => set({ fast: Number(x) }) },
    { key: "slow", label: t("Média longa (barras)", "Long average (bars)"), value: String(d.slow), options: words(["50", "100", "200"]), set: (x) => set({ slow: Number(x) }) },
    { key: "volume", label: t("Mostrar volume", "Show volume"), value: d.volume ? "on" : "off", options: yesNo(), set: (x) => set({ volume: x === "on" }) },
    { key: "intraDays", label: t("Dias no intradiário", "Intraday days"), value: String(d.intraDays), options: words(["1", "2", "3", "5", "10"]), set: (x) => set({ intraDays: Number(x) }) },
    { key: "events", label: t("Eventos sobre o gráfico", "Events on the chart"), value: d.events ? "on" : "off", options: yesNo(), set: (x) => set({ events: x === "on" }) },
  ];
}

function pdf(v: View) {
  const draw = () => {
    const groups: [string, Pref[]][] = [[t("Geral", "General"), general(v)], [t("Gráfico", "Chart"), chart()]];
    let armed = false;
    const reset = el("button", { type: "button", class: "chip", onclick: () => {
      if (!armed) { armed = true; reset.textContent = t("Clique de novo para restaurar", "Click again to restore"); return; }
      save("pbb.chart.defaults", {});
      draw();
    } }, t("Restaurar o gráfico ao padrão", "Restore chart defaults"));
    const go = (cmd: string, label: string) => el("button", { type: "button", class: "chip", onclick: () => v.run(cmd) }, label);
    fill(v.body, el("div", { class: "alt-root" },
      ...groups.map(([title, prefs]) => card(title, table(prefs, [
        { key: "label", label: t("Preferência", "Preference") },
        { key: "value", label: t("Valor", "Value"), fmt: (_x, r) => control(r as Pref, draw) },
      ], { fit: true, kit: false, sortable: false }))),
      el("div", { class: "alt-hrow" }, reset, go("FONTS", t("Aparência e fontes", "Appearance and fonts")), go("SOURCES", t("Conectores e chaves", "Connectors and keys")),
        go("NZPD", t("Preferências de notícias (NZPD)", "News preferences (NZPD)")), go("TDEF", t("Parâmetros dos estudos (TDEF)", "Study parameters (TDEF)"))),
      note(t("Estas preferências ficam neste computador e já vêm preenchidas nas telas. As mesmas opções aparecem em Configurações e em ⚙ → Padrões do gráfico.",
        "These preferences stay on this computer and pre-fill the screens. The same options appear in Settings and under ⚙ → Chart defaults."))));
    v.setExport(() => ({ name: "PDF_preferences", header: ["group", "key", "value"],
      rows: groups.flatMap(([title, prefs]) => prefs.map((p) => [title, p.key, p.value])) }));
    v.status({ source: t("preferências deste computador", "this computer's preferences") });
  };
  draw();
}

register({
  name: "PDF",
  title: ["Padrões pessoais", "Personal defaults"],
  usage: "PDF",
  examples: ["PDF"],
  help: [
    "Suas preferências num só lugar, já preenchidas nas telas: idioma, fuso, teclas, abertura, densidade das tabelas e os padrões do gráfico (período, tipo, escala, médias, volume). Exporta em CSV. Aparência, conectores, notícias e parâmetros dos estudos têm botões próprios. Não é o exportador de arquivos PDF.",
    "Your preferences in one place, pre-filled across the screens: language, time zone, keys, startup, table density and the chart defaults (range, type, scale, averages, volume). Exports as CSV. Appearance, connectors, news and study parameters have their own buttons. This is not a PDF file exporter.",
  ],
  render: (v) => pdf(v),
});
