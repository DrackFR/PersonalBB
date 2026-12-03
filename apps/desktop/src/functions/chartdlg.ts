// Chart Defaults (⚙ → Chart defaults…): the terminal's 14 sections, each property applied as it is changed (there is no Save):
// the chart behind is redrawn when the window closes. 2) Restore Defaults, 3) Use All Values From Chart, Close.
// Every property is read by CHART / SERIES (charts.ts, charttools.ts, chartevents.ts), the drawing tools or CGRID.
import { t } from "../format";
import { save } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { MA_TYPES, formatMas, parseMas, type MaSpec } from "./chart-core";
import { DEFAULT_CHART, chartDefaults, defaultBands, defaultMas, type ChartDefaults, type EventPrefs } from "./chartdefaults";
import { chartDialog, toHex } from "./charttools";

type Key = keyof ChartDefaults;
const PERIOD_OPTS = ["1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX"];
export const ALL_PERIODS = ["1D", "3D", "5D", ...PERIOD_OPTS];
export const EVENT_TYPES: [key: keyof EventPrefs, letter: string, pt: string, en: string][] = [
  ["earnings", "E", "Resultados", "Earnings"], ["dividends", "D", "Proventos", "Dividends"], ["splits", "S", "Desdobramentos e grupamentos", "Splits"],
  ["ratings", "R", "Mudanças de recomendação", "Analyst rating changes"], ["filings", "F", "Fatos relevantes e arquivamentos", "Filings (material facts, 8-K, 10-K/Q)"],
  ["insiders", "I", "Negociações de insiders", "Insider trades"], ["macro", "M", "Divulgações macro (séries, índices e câmbio)", "Macro releases (series, indices, FX)"],
];

/** Moving-average rows (on · type · period · colour), shared by the defaults and the chart's own dialog. */
export function maRows(list: MaSpec[], palette: string[]): { body: HTMLElement; read: () => MaSpec[] } {
  const rows = Array.from({ length: Math.max(4, list.length) }, (_, i): MaSpec => list[i] ?? { n: [20, 50, 100, 200][i % 4], type: "S", on: false });
  const ui = rows.map((m, i) => {
    const on = el("input", { type: "checkbox", checked: m.on, "aria-label": t(`Média ${i + 1}`, `Average ${i + 1}`) });
    const type = el("select", { class: "gp-field", "aria-label": t("Tipo", "Type") }, ...MA_TYPES.map(([k, pt, en]) => el("option", { value: k }, t(pt, en))));
    type.value = m.type;
    const n = el("input", { class: "gp-field", type: "number", min: 2, max: 500, value: m.n, "aria-label": t("Período", "Period") });
    const color = el("input", { type: "color", value: toHex(m.color ?? palette[i % palette.length]), "aria-label": t("Cor", "Colour") });
    let own = !!m.color;
    color.addEventListener("input", () => { own = true; });
    return { el: el("div", { class: "gp-ma-row" }, on, type, n, color), read: (): MaSpec => ({ on: on.checked, type: type.value as MaSpec["type"], n: Math.min(500, Math.max(2, Math.round(Number(n.value)) || m.n)), ...(own ? { color: color.value.toUpperCase() } : {}) }) };
  });
  return { body: el("div", { class: "gp-ma-rows" }, ...ui.map((x) => x.el)), read: () => ui.map((x) => x.read()) };
}

export function showChartDefaults(v: View, fromChart: () => Partial<ChartDefaults>, o: { palette: string[]; section?: number } = { palette: [] }) {
  let current = chartDefaults();
  let dirty = false;
  const set = (patch: Partial<ChartDefaults>) => {
    current = { ...current, ...patch };
    dirty = true;
    save("pbb.chart.defaults", current);
  };
  const buttons = el("nav", { "aria-label": t("Seções dos padrões", "Chart default categories") });
  const pane = el("div", { class: "gp-properties" });
  let active = o.section ?? 0;
  const row = (label: string, control: HTMLElement, hint?: string) => el("div", { class: "gp-property", title: hint }, el("span", {}, label), control);
  const head = (label: string) => el("div", { class: "gp-prop-head" }, el("span", {}, label), el("span", {}, t("Valor", "Value")));
  const radio = (label: string, key: Key, hint?: string) => row(label, el("div", { role: "group", "aria-label": label }, ...[true, false].map((x) =>
    el("label", {}, el("input", { type: "radio", name: `cd-${key}`, checked: current[key] === x, onchange: () => set({ [key]: x } as Partial<ChartDefaults>) }), x ? t("Sim", "Yes") : t("Não", "No")))), hint);
  const entry = (label: string, key: Key, min: number, max: number, step = 1, hint?: string) => {
    const input = el("input", { type: "number", min, max, step, class: "gp-field", value: Number(current[key]), "aria-label": label });
    input.addEventListener("change", () => {
      if (input.value && input.checkValidity()) set({ [key]: input.valueAsNumber } as Partial<ChartDefaults>);
      else input.value = String(current[key]);
    });
    return row(label, input, hint);
  };
  const select = (label: string, key: Key, opts: [string, string][], hint?: string) => {
    const input = el("select", { class: "gp-field", "aria-label": label, onchange: () => set({ [key]: input.value } as Partial<ChartDefaults>) },
      ...opts.map(([val, text]) => el("option", { value: val }, text)));
    input.value = String(current[key]);
    return row(label, input, hint);
  };
  /** A colour of the chart: the workspace's token until one is chosen. */
  const colour = (label: string, key: Key, dflt: string) => {
    const own = String(current[key] ?? "");
    const input = el("input", { type: "color", value: toHex(own || dflt), "aria-label": label, onchange: () => { set({ [key]: input.value } as Partial<ChartDefaults>); paint(); } });
    return row(label, el("div", {}, input, el("button", { type: "button", class: "gp-mini", disabled: !own, onclick: () => { set({ [key]: "" } as Partial<ChartDefaults>); paint(); } }, t("Do tema", "Theme's"))));
  };
  const token = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const checks = (label: string, opts: [string, string][], on: (k: string) => boolean, toggle: (k: string, x: boolean) => void) => row(label, el("div", { class: "gp-checks" },
    ...opts.map(([k, text]) => el("label", {}, el("input", { type: "checkbox", checked: on(k), onchange: (e: Event) => toggle(k, (e.target as HTMLInputElement).checked) }), text))));
  const periods = () => current.tbPeriods.split(",").filter(Boolean);
  const bars = (l: string[]): [string, string][] => l.map((x) => [x, x]);
  const IV = ["1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H"];

  const sections: [name: string, build: () => HTMLElement[]][] = [
    [t("Conteúdo do gráfico", "Chart Content"), () => [head(t("Conteúdo", "Content")), radio(t("Mostrar volume", "Show volume"), "volume"), radio(t("Razão nas comparações", "Show ratio on comparisons"), "ratio"),
      radio(t("Médias móveis ao abrir", "Moving averages on opening"), "maOn"), radio(t("Eventos ao abrir", "Key events on opening"), "events"), radio(t("Notícias ao abrir", "News on opening"), "news")]],
    [t("Período dos dados", "Data Range"), () => [head(t("Período inicial por tamanho de barra", "Initial range by bar size")),
      select(t("Diário", "Daily"), "period", bars(PERIOD_OPTS)), select(t("Semanal", "Weekly"), "periodW", bars(PERIOD_OPTS)), select(t("Mensal e maiores", "Monthly and longer"), "periodM", bars(PERIOD_OPTS))]],
    [t("Médias móveis", "Moving Averages"), () => {
      const m = maRows(parseMas(defaultMas(current)), o.palette.length ? o.palette : [token("--series-1")]);
      m.body.addEventListener("change", () => set({ mas: formatMas(m.read()) }));
      return [head(t("Médias do gráfico", "Chart averages")), m.body, head("Volume"), entry(t("Média do volume", "Volume moving average"), "volumePeriod", 2, 250)];
    }],
    [t("Exibição", "Display"), () => [head(t("Exibição", "Display")), radio(t("Grade", "Show grid"), "grid"), radio(t("Linhas verticais", "Vertical lines"), "gridV"), radio(t("Linhas horizontais", "Horizontal lines"), "gridH"),
      select(t("Cruz (Track)", "Crosshair (Track)"), "crosshair", [["normal", t("Livre", "Free")], ["magnet", t("No fechamento", "On the close")]]), radio(t("Nome ao fundo", "Watermark"), "watermark"), radio(t("Faixa Track · Annotate · News · Zoom", "Track · Annotate · News · Zoom strip"), "plotTools"),
      radio(t("Sombrear a faixa máxima–mínima (BAND)", "Band Chart Shading (BAND)"), "bandChart", t("Envelope entre a máxima e a mínima das barras sob o preço", "High-low envelope of the bars under the price"))]],
    [t("Exibição intradiária", "Intraday Display"), () => [head(t("Barras", "Bars")), select(t("Barra de 1D", "Bar of 1D"), "period1D", bars(IV)), select(t("Barra de 3D", "Bar of 3D"), "period3D", bars(IV)),
      head(t("Sessão", "Session")), radio(t("Horário estendido (EUA, Yahoo)", "Extended hours (US, Yahoo)"), "ext", t("Pré-mercado e after-market nas ações dos EUA", "Pre-market and after hours on US stocks")),
      select(t("Fuso do eixo", "Axis time zone"), "tz", [["settings", t("Do terminal", "Terminal's")], ["exchange", t("Da bolsa", "Exchange's")]])]],
    [t("Estilos e cores", "Styles & Colors"), () => [head(t("Série principal", "Main series")), select(t("Estilo inicial", "Initial style"), "style", [["MTN", t("Área", "Area")], ["LINE", t("Linha", "Line")], ["CANDLE", "Candles"], ["BARS", "OHLC"], ["HA", "Heikin-Ashi"]]),
      colour(t("Linha", "Line"), "lineColor", token("--chart-line")), colour(t("Área", "Area"), "areaColor", token("--chart-ma50")), entry(t("Espessura", "Width"), "lineWidth", 1, 4),
      head("Candles"), colour(t("Alta", "Up"), "upColor", token("--chart-candle-up")), colour(t("Baixa", "Down"), "downColor", token("--chart-candle-down"))]],
    [t("Controles da barra", "Toolbar Controls"), () => [head(t("Barra", "Toolbar")), checks(t("Períodos", "Ranges"), bars(ALL_PERIODS), (k) => periods().includes(k), (k, x) => {
      const next = ALL_PERIODS.filter((p) => (p === k ? x : periods().includes(p)));
      set({ tbPeriods: (next.length ? next : ["1Y"]).join(",") });
    }), radio(t("Tipos de gráfico", "Chart types"), "tbTypes"), radio(t("Tabela", "Table"), "tbTable"), radio(t("Dados relacionados", "Related Data"), "tbRelated"), radio(t("Adicionar dados", "Add Data"), "tbAdd"), radio(t("Editar gráfico", "Edit Chart"), "tbEdit")]],
    [t("Anotações", "Annotations"), () => [head(t("Propriedades gerais", "General Properties")), radio(t("Barra de desenho ao abrir", "Show drawing bar on opening"), "drawings"), radio(t("Ímã ligado", "Set Magnet On"), "drawMagnet"), radio(t("Manter ferramenta", "Persist Tool"), "persistTool"),
      radio(t("Criar linha ao clicar no eixo", "Create Line on Axis Click"), "axisLine"), colour(t("Cor da linha de tendência", "Trendline Color"), "trendColor", token("--chart-accent")), entry(t("Espessura", "Width"), "drawWidth", 1, 4),
      select(t("Traço", "Dash"), "drawDash", [["0", t("Contínuo", "Solid")], ["1", t("Pontilhado", "Dotted")], ["2", t("Tracejado", "Dashed")], ["3", t("Traços longos", "Long dashes")], ["4", t("Traço-ponto", "Dash-dot")]]),
      radio(t("Mostrar variação anualizada", "Show Annualized Change"), "annualized"), radio(t("Mostrar duração", "Time Span Labels"), "timeSpan"), radio(t("Linha horizontal estendida", "Extended H-Line"), "extHline"), entry(t("Regressão ± n desvios", "Regression + NSD"), "regN", 0.5, 4, 0.5),
      colour(t("Cor das linhas de desvio", "Deviation line color"), "bandColor", current.bandColor), bandsRow(),
      head(t("Propriedades de Fibonacci", "Fibonacci Properties")), radio(t("Sombrear faixas e canais", "Channel Shading"), "fibShade"), radio(t("Mostrar valores", "Show Fib. Values"), "fibValues"), select(t("Tamanho da fonte", "Font Size"), "fibFont", [["S", t("Pequena", "Small")], ["M", t("Média", "Medium")], ["L", t("Grande", "Large")]])]],
    [t("Eventos", "Events"), () => [head(t("Eventos no eixo do tempo", "Events on the time axis")), radio(t("Mostrar ao abrir", "Show on opening"), "events"),
      select(t("Posição dos marcadores", "Event Marker Placement"), "eventStyle", [["floating", t("Flutuando sobre as barras", "Floating above bars")], ["axis", t("Faixa no eixo do tempo", "Time axis strip")]]),
      ...EVENT_TYPES.map(([k, letter, pt, en]) => row(`${letter} · ${t(pt, en)}`, el("div", {}, el("label", {}, el("input", { type: "checkbox", checked: current.evTypes[k], onchange: (e: Event) => set({ evTypes: { ...current.evTypes, [k]: (e.target as HTMLInputElement).checked } }) }), t("Mostrar", "Show")))))]],
    [t("Distribuição", "Distribution"), () => [head(t("Volume por preço", "Volume at price")), radio(t("Mostrar volume por preço", "Show volume at price"), "vap"), entry(t("Faixas", "Bins"), "vapBins", 8, 60),
      head(t("Retornos", "Returns")), radio(t("Histograma dos retornos na tela", "Histogram of the returns on screen"), "retHist"), entry(t("Faixas", "Bins"), "retBins", 8, 40),
      head(t("Média do período e distribuição", "Range average & distribution")), radio(t("Perfil de distribuição da média do período", "Range Average Distribution Profile"), "distProfile",
        t("Histograma e curva normal à direita de cada painel com linhas de média e desvio (DIST)", "Histogram and normal curve at the right of every pane with average & deviation lines (DIST)")),
      entry(t("Faixas da distribuição", "Distribution Bins"), "distBins", 8, 60)]],
    [t("Interações", "Chart Interactions"), () => [head(t("Interações", "Interactions")), radio(t("Track ligado ao abrir", "Track on opening"), "track"), radio(t("Leitura sob o cursor", "Show tracking readout"), "tooltips"), radio(t("Cruz presa ao fechamento", "Snap tracking crosshair"), "magnet"),
      radio(t("Zoom com a roda do mouse", "Zoom with the wheel"), "wheelZoom"), radio(t("Arrastar move o período", "Drag pans the range"), "dragPan")]],
    [t("Eixos", "Axes"), () => [head(t("Eixo de preço", "Price axis")), select(t("Escala", "Scale"), "scale", [["N", t("Linear", "Linear")], ["LOG", t("Logarítmica", "Logarithmic")], ["PCT", t("Percentual", "Percent")]]),
      select(t("Lado", "Side"), "axisSide", [["right", t("Direita", "Right")], ["left", t("Esquerda", "Left")]]), entry(t("Margem acima (%)", "Margin above (%)"), "marginTop", 0, 40), entry(t("Margem abaixo (%)", "Margin below (%)"), "marginBottom", 0, 40),
      radio(t("Linha do último valor", "Show last-value line"), "priceLine"), radio(t("Etiquetas no eixo", "Axis tags"), "lastTags"),
      radio(t("Inverter a escala de preço (INV)", "Invert Price Scale (INV)"), "invertScale")]],
    [t("Legenda", "Legend"), () => [head(t("Legenda", "Legend")), select(t("Posição", "Position"), "legendPos", [["TL", t("Acima à esquerda", "Top left")], ["TR", t("Acima à direita", "Top right")], ["BL", t("Abaixo à esquerda", "Bottom left")], ["BR", t("Abaixo à direita", "Bottom right")]]), radio(t("Abrir recolhida", "Start collapsed"), "foldLegend")]],
    [t("Conteúdo da legenda", "Legend Contents"), () => [head(t("Conteúdo", "Contents")), radio(t("Máxima, média e mínima", "High, average and low"), "showStats"), radio(t("Variação no período", "Change over the range"), "showChange"), radio(t("Datas da máxima e da mínima", "Dates of the high and low"), "showDate")]],
  ];
  function bandsRow() {
    const input = el("input", { class: "gp-field", value: defaultBands(current).join(", "), "aria-label": t("Fatores das bandas", "Band factors") });
    input.addEventListener("change", () => {
      const f = input.value.split(/[,;\s]+/).map(Number).filter((x) => Number.isFinite(x) && x > 0 && x <= 6).slice(0, 4);
      set({ bands: f.join(",") });
      input.value = defaultBands(current).join(", ");
    });
    return row(t("Fatores das bandas (σ)", "Band factors (σ)"), input);
  }
  function paint() {
    buttons.replaceChildren(...sections.map(([name], i) => {
      const b = el("button", { type: "button", "data-n": 11 + i, "aria-pressed": String(active === i), onclick: () => { active = i; paint(); } }, name);
      return b;
    }));
    pane.replaceChildren(...sections[active][1]());
  }
  paint();
  const button = (n: number, label: string, onclick: () => void) => el("button", { type: "button", "data-n": n, onclick }, el("small", {}, `${n}) `), label);
  chartDialog(v, t("Padrões do gráfico", "Chart Defaults"), el("div", { class: "gp-dialog-grid" }, buttons, pane), [
    button(2, t("Restaurar padrões", "Restore Defaults"), () => { set(structuredClone(DEFAULT_CHART)); paint(); }),
    button(3, t("Usar valores do gráfico", "Use All Values From Chart"), () => { set(fromChart()); paint(); }),
  ], () => {
    if (dirty && !v.signal.aborted) v.retail(v.ctx.tails);
  });
}
