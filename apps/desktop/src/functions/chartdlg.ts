// Chart Defaults (⚙ → Chart defaults…): the terminal's 14 sections, each property applied as it is changed (there is no Save):
// the chart behind is redrawn when the window closes. 2) Restore Defaults, 3) Use All Values From Chart, Close.
// Every property is read by CHART / SERIES (charts.ts, charttools.ts, chartevents.ts), the drawing tools or CGRID.
import { t } from "../format";
import { save } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { MA_TYPES, formatMas, parseMas, type MaSpec } from "./chart-core";
import { DEFAULT_CHART, chartDefaults, defaultBands, defaultMas, type ChartDefaults, type EventPrefs } from "./chartdefaults";
import { chartDialog, panelPrefs, toHex } from "./charttools";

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
  const changed = new Set<string>();
  const set = (patch: Partial<ChartDefaults>) => {
    current = { ...current, ...patch };
    Object.keys(patch).forEach((key) => changed.add(key));
    save("pbb.chart.defaults", current);
  };
  const buttons = el("nav", { "aria-label": t("Seções dos padrões", "Chart default categories") });
  const pane = el("div", { class: "gp-properties" });
  let active = o.section ?? 0;
  const row = (label: string, control: HTMLElement, hint?: string) => el("div", { class: "gp-property", title: hint ?? label }, el("span", {}, label), control);
  const head = (label: string) => el("div", { class: "gp-prop-head" }, el("span", {}, label), el("span", {}, t("Valor", "Value")));
  const derivedRadio = (label: string, value: boolean, patch: (on: boolean) => Partial<ChartDefaults>, disabled = false) =>
    row(label, el("div", { role: "group", "aria-label": label }, ...[true, false].map((x) =>
      el("label", {}, el("input", { type: "radio", name: label, disabled, checked: value === x, onchange: () => { set(patch(x)); repaint(); } }), x ? t("Sim", "Yes") : t("Não", "No")))));
  const radio = (label: string, key: Key) => derivedRadio(label, !!current[key], (on) => ({ [key]: on }),
    (current.defaultHeadings && ["securityLabel", "periodLabel", "sessionLabel"].includes(key)) ||
    (current.movement && ["prevLine", "marketLine"].includes(key)));
  function monthsRow() {
    const label = t("Período histórico (meses)", "Historical Data Range (Number of Months)");
    const p = current.period;
    const value = p === "YTD" || p === "MAX" ? "" : Number(p.slice(0, -1)) * (p.endsWith("Y") ? 12 : 1);
    const input = el("input", { class: "gp-field", type: "number", min: 1, max: 1200, value, placeholder: p, "aria-label": label });
    input.onchange = () => {
      const n = input.valueAsNumber;
      if (input.value && input.checkValidity()) set({ period: n % 12 ? n + "M" : n / 12 + "Y" });
      repaint();
    };
    return row(label, input);
  }
  const entry = (label: string, key: Key, min: number, max: number, step = 1, hint?: string) => {
    const input = el("input", { type: "number", min, max, step, class: "gp-field", value: Number(current[key]), "aria-label": label });
    input.addEventListener("change", () => {
      if (input.value && input.checkValidity()) set({ [key]: input.valueAsNumber } as Partial<ChartDefaults>);
      else input.value = String(current[key]);
    });
    return row(label, input, hint);
  };
  const select = (label: string, key: Key, opts: [string, string][], hint?: string) => {
    const input = el("select", { class: "gp-field", "aria-label": label, onchange: () => { set({ [key]: key === "drawDash" ? Number(input.value) : input.value }); repaint(); } },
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
  const IV = ["1MIN", "2MIN", "5MIN", "10MIN", "15MIN", "30MIN", "1H"];

  const fonts: [string, string][] = [["S", t("Pequena", "Small")], ["M", t("Média", "Medium")], ["L", t("Grande", "Large")]];
  const positions: [string, string][] = [["", t("Automática", "Automatic")], ["TL", t("Acima à esquerda", "Top Left")], ["TR", t("Acima à direita", "Top Right")], ["BL", t("Abaixo à esquerda", "Bottom Left")], ["BR", t("Abaixo à direita", "Bottom Right")]];
  const none: [string, string] = ["", t("Nenhum", "None")];
  const extra: [string, string][] = [none, ["volume", "Volume"], ["oi", "Open Interest"], ["change", t("Variação %", "Change %")], ["range", t("Amplitude", "High / Low Range")]];
  const kinds: [string, string][] = [["BARS", t("Barras", "Bar")], ["MTN", t("Área", "Area")], ["LINE", t("Linha", "Line")], ["CANDLE", "Candles"], ["HA", "Heikin-Ashi"], ["HIST", t("Histograma", "Histogram")]];
  const colors: [string, string][] = [["#ffffff", t("Branco", "White")], ["#000000", t("Preto", "Black")], ["#ff0000", t("Vermelho", "Red")], ["#00ff00", t("Verde", "Green")], ["#ffff00", t("Amarelo", "Yellow")], ["#0099ff", t("Azul", "Blue")]];
  const note = (label: string) => el("div", { class: "gp-subhead" }, label);
  const swatch = (label: string, key: Key) => row(label, el("input", { type: "color", value: current[key], "aria-label": label, onchange: (e: Event) => set({ [key]: (e.target as HTMLInputElement).value }) }));
  const custom = (...items: HTMLElement[]) => el("details", { class: "gp-extra" }, el("summary", {}, "PersonalBB"), ...items);
  const maPeriods = (intra: boolean) => {
    const key = intra ? "intraMas" : "mas";
    const periods = parseMas(defaultMas(current, intra));
    return [0, 1, 2].map((i) => {
      const label = t(`Período da média móvel ${i + 1} do preço`, `Moving Average Period ${i + 1} For Price`);
      const input = el("input", { type: "number", min: 2, max: 500, class: "gp-field", value: periods[i]?.n ?? "", "aria-label": label });
      input.onchange = () => {
        if (!input.value || !input.checkValidity()) { input.value = String(periods[i]?.n ?? ""); return; }
        while (periods.length <= i) periods.push({ n: [50, 100, 200][periods.length], type: "S", on: true });
        periods[i].n = input.valueAsNumber;
        set({ [key]: formatMas(periods) });
        repaint();
      };
      return row(label, input);
    });
  };
  const maEditor = (intra: boolean) => {
    const m = maRows(parseMas(defaultMas(current, intra)), o.palette.length ? o.palette : [token("--series-1")]);
    m.body.addEventListener("change", () => {
      set({ [intra ? "intraMas" : "mas"]: formatMas(m.read()) });
      repaint();
    });
    return m.body;
  };
  const sections: [name: string, build: () => HTMLElement[]][] = [
    [t("Conteúdo do gráfico", "Chart Content"), () => [
      head(t("Gráficos inferiores", "Lower Panel Charts")), note(t("Mostrar volume para:", "Show Volume For:")),
      radio(t("Ações ordinárias", "Common Equities"), "volume"),
      select(t("Commodities/Índices", "Commodities/Indices"), "commodityVolume", extra.slice(0, 3)),
      note(t("Mostrar conteúdo adicional para:", "Show Additional Content For:")),
      select(t("Ações ordinárias", "Common Equities"), "equityExtra", extra),
      select(t("Opções de ações", "Equity Options"), "optionExtra", extra),
      select(t("Futuros de índices", "Equity Index Futures"), "indexExtra", extra),
      select(t("Futuros de commodities", "Commodity Futures"), "commodityExtra", extra),
      head(t("Conteúdo dos gráficos intradiários", "Chart Content For Intraday Charts")),
      radio(t("Mostrar volume intradiário", "Show Intraday Volume"), "intraVolume"),
      radio(t("Ocultar negócios após o fechamento nos EUA", "US Stocks Hide Post Close Ticks"), "hidePost"),
      custom(radio(t("Razão nas comparações", "Show ratio on comparisons"), "ratio"), radio(t("Eventos ao abrir", "Key events on opening"), "events"), radio(t("Notícias ao abrir", "News on opening"), "news"))]],
    [t("Período dos dados", "Data Range"), () => [
      head(t("Histórico", "Historical")), monthsRow(),
      radio(t("Incluir o dia atual nos períodos não diários", "Include the Current Day For Non-Daily Periods"), "includeToday"),
      radio(t("Rolar períodos sintéticos no histórico", "Roll - Historical chart with synthetic periods"), "roll"),
      radio(t("Pular feriados em renda fixa", "Skip Holidays for Fixed Income"), "skipHolidays"),
      head(t("Intradiário", "Intraday")), entry(t("Período intradiário (dias)", "Intraday Data Range (Number of Days)"), "intraDays", 1, 90),
      entry(t("Intervalo intradiário (minutos)", "Intraday Interval (Minutes)"), "intraMinutes", 1, 90),
      head(t("Período dos dados", "Data Range")), radio(t("Janela móvel", "Scrolling Interval Chart"), "scrolling"),
      entry(t("Pontos de dados", "Data Points"), "dataPoints", 2, 100000),
      custom(select(t("Diário", "Daily"), "period", bars([...new Set([...PERIOD_OPTS, current.period])])),
        select(t("Semanal", "Weekly"), "periodW", bars(PERIOD_OPTS)), select(t("Mensal e maiores", "Monthly and longer"), "periodM", bars(PERIOD_OPTS)))]],
    [t("Médias móveis", "Moving Averages"), () => [
      head(t("Médias móveis históricas", "Historical Moving Averages")), ...maPeriods(false),
      entry(t("Período da média móvel do volume", "Moving Average Period For Volume"), "volumePeriod", 2, 500),
      radio(t("Mostrar médias móveis em GP/GY.", "Show Moving Averages On GP/GY."), "maOn"),
      head(t("Médias móveis intradiárias", "Intraday Moving Averages")), ...maPeriods(true),
      entry(t("Período da média móvel do volume", "Moving Average Period For Volume"), "intraVolumePeriod", 2, 500),
      custom(head(t("Histórico", "Historical")), maEditor(false), head(t("Intradiário", "Intraday")), maEditor(true))]],
    [t("Exibição", "Display"), () => [
      head(t("Exibição do GP", "Chart Display For GP")), radio(t("Mostrar faixa de título", "Show the Title Track"), "titleTrack"),
      radio(t("Mostrar grade principal", "Show Major Grid Lines"), "grid"), radio(t("Mostrar grade secundária", "Show Minor Grid Lines"), "minorGrid"),
      head(t("Conteúdo de G", "Chart Content For G")), radio(t("Manter visão de tabela", "Persist Table View"), "persistTable"),
      head(t("Exibição de gráficos OHLC", "Chart Display for OHLC Charts")), select(t("Cor da borda do candle", "Candle Border Color"), "candleBorder", [none, ...colors]),
      select(t("Largura da barra/candle", "Bar/Candle Width"), "barWidth", [["wide", t("Larga", "Wide")], ["thin", t("Fina", "Narrow")]]),
      custom(radio(t("Linhas verticais", "Vertical lines"), "gridV"), radio(t("Linhas horizontais", "Horizontal lines"), "gridH"),
        select(t("Cruz (Track)", "Crosshair (Track)"), "crosshair", [["normal", t("Livre", "Free")], ["magnet", t("No fechamento", "On the close")]]),
        radio(t("Nome ao fundo", "Watermark"), "watermark"), radio("Track · Annotate · News · Zoom", "plotTools"), radio(t("Sombrear máxima–mínima (BAND)", "Band Chart Shading (BAND)"), "bandChart"))]],
    [t("Exibição intradiária", "Intraday Display"), () => [
      head(t("Exibição intradiária", "Chart Display For Intraday Charts")), radio(t("Usar múltiplas sessões", "Use Multi-Session Logic"), "multiSession"),
      select(t("Estilo da linha", "Line Style"), "intraStyle", [["BARS", "GIP Bar"], ...kinds.slice(1)]), radio(t("Delimitador de sessão", "Session Delimiter"), "sessionLines"),
      head("GIPS/GIPW:"), entry(t("Faixa mínima de preço", "Minimum Price Range"), "minPriceRange", 0, 10000, .01),
      entry(t("Largura compactada (intervalos)", "Scrunch Chart Width (intervals)"), "scrunch", 2, 5000),
      entry(t("Largura deslizante (intervalos)", "Sliding Chart Width (intervals)"), "sliding", 2, 5000),
      head(t("Análise de movimento do mercado", "Market Movement Analytics")), radio(t("Calcular variação percentual e líquida", "Calculations of Percent and Net Change"), "movement"),
      radio(t("Linha de fechamento anterior", "Previous Close Line in Intraday Charts"), "prevLine"),
      radio(t("Linha de acompanhamento do mercado", "Show the Market Tracking Line"), "marketLine"),
      custom(select(t("Barra de 1D", "Bar of 1D"), "period1D", bars(IV)), select(t("Barra de 3D", "Bar of 3D"), "period3D", bars(IV)),
        radio(t("Horário estendido (EUA, Yahoo)", "Extended hours (US, Yahoo)"), "ext"),
        select(t("Fuso do eixo", "Axis time zone"), "tz", [["settings", t("Do terminal", "Terminal's")], ["exchange", t("Da bolsa", "Exchange's")]]))]],
    [t("Estilos e cores", "Styles & Colors"), () => [
      head(t("Para gráficos de AT e novos gráficos de G", "For TA Charts And New G Charts")), select(t("Estilo", "Display Style"), "taStyle", kinds),
      head(t("Linha principal de GP/GY", "For Primary Line On GP/GY")), derivedRadio(t("Mostrar sombreado", "Show Shading"), current.style === "MTN", (on) => ({ style: on ? "MTN" : "LINE" })),
      derivedRadio(t("Desenhar linha com largura 3", "Draw Line Using Width 3"), current.lineWidth === 3, (on) => ({ lineWidth: on ? 3 : 1 })),
      select(t("Estilo dos pontos", "Data Point Style"), "points", [["", t("Sem estrelas", "No Stars")], ["stars", t("Estrelas", "Stars")], ["dots", t("Pontos", "Dots")]]),
      head(t("Gráficos OHLC", "For OHLC Style Charts")), radio(t("Barras/candles espessos no zoom", "Use Thick Bars/Candles On Zoom"), "thickZoom"),
      radio(t("Cores de alta/baixa próprias nos candles", "Use Custom Up/Down Candle Colors"), "customCandles"),
      radio(t("Cores de alta/baixa próprias nas barras", "Use Custom Up/Down Bar Colors"), "customBars"),
      head(t("Histograma de volume", "For Volume Histogram")), select(t("Cálculo da cor de alta/baixa", "Custom Up/Down Coloring Calculation Mode"), "volumeMode", [["", t("Desativar", "Disable")], ["open", t("Fechamento x abertura", "Close vs Open")], ["close", t("Fechamento anterior", "Previous Close")]]),
      head(t("Cores personalizadas", "Custom Colors")), swatch(t("Cor de alta", "Custom Up Move Color"), "moveUp"), swatch(t("Cor de baixa", "Custom Down Move Color"), "moveDown"),
      custom(select(t("Estilo inicial", "Initial style"), "style", kinds),
        colour(t("Linha", "Line"), "lineColor", token("--chart-line")), colour(t("Área", "Area"), "areaColor", token("--chart-ma50")), entry(t("Espessura", "Width"), "lineWidth", 1, 4),
        colour(t("Alta", "Up"), "upColor", token("--chart-candle-up")), colour(t("Baixa", "Down"), "downColor", token("--chart-candle-down")))]],
    [t("Controles da barra", "Toolbar Controls"), () => [
      head(t("Controles da barra", "Toolbar Controls")), radio(t("Mostrar Zoom", "Show Zoom Control"), "showZoom"),
      radio(t("Mostrar Track", "Show Track Control"), "showTrack"), radio(t("Mostrar News", "Show News Control"), "showNews"),
      select(t("Tamanho da fonte", "Font Size"), "toolbarFont", fonts), radio(t("Notícias no LP", "News results in LP"), "newsLP"),
      radio(t("Ocultar barra em G/GP", "Autohide Toolbar in G/GP"), "autoToolbar"), radio(t("Ocultar barra no Launchpad", "Autohide Toolbar in Launchpad"), "autoToolbarLP"),
      head(t("Tipos de série", "Series Type Controls")), radio(t("Mostrar Barras", "Show Bar Button"), "barButton"), radio(t("Mostrar Candles", "Show Candle Button"), "candleButton"),
      radio(t("Mostrar Faixa", "Show Band Button"), "bandButton"), radio(t("Mostrar Heikin-Ashi", "Show Heikin-Ashi Button"), "haButton"),
      head(t("Controles de tabela", "Table Controls")), radio(t("Mostrar Tabela", "Show Table Button"), "tbTable"), radio(t("Tecla Page para tabela", "Enable Page Key to Table"), "pageTable"),
      custom(checks(t("Períodos", "Ranges"), bars(ALL_PERIODS), (k) => periods().includes(k), (k, x) => {
        const next = ALL_PERIODS.filter((p) => (p === k ? x : periods().includes(p)));
        set({ tbPeriods: (next.length ? next : ["1Y"]).join(",") });
      }), radio(t("Tipos de gráfico", "Chart types"), "tbTypes"), radio(t("Dados relacionados", "Related Data"), "tbRelated"), radio(t("Adicionar dados", "Add Data"), "tbAdd"), radio(t("Editar gráfico", "Edit Chart"), "tbEdit"))]],
    [t("Anotações", "Annotations"), () => [
      head(t("Propriedades gerais", "General Properties")), radio(t("Ímã ligado", "Set Magnet On"), "drawMagnet"), radio(t("Mostrar dicas", "Show Tooltips"), "drawTips"),
      radio(t("Usar anotações em períodos similares", "Apply Annotations For Like Periods"), "likePeriods"), radio(t("Manter ferramenta", "Persist Tool"), "persistTool"),
      radio(t("Criar linha ao clicar no eixo", "Create Line on Axis Click"), "axisLine"), radio(t("Alternar cor de tendência", "Rotate Trendline Color"), "rotateTrend"),
      select(t("Cor da linha de tendência", "Trendline Color"), "trendColor", [...colors, ...(!colors.some(([c]) => c === current.trendColor) ? [[current.trendColor, current.trendColor || t("Do tema", "Theme")] as [string, string]] : [])]),
      radio(t("Deslocar ao desenhar", "Pan When Drawing"), "drawPan"), radio(t("Mostrar variação anualizada", "Show Annualized Change"), "annualized"),
      radio(t("Linha horizontal estendida", "Extended H-Line"), "extHline"), radio(t("Mostrar duração", "Time Span Labels"), "timeSpan"), entry(t("Regressão ± n desvios", "Regression + NSD"), "regN", 0.5, 4, 0.5),
      head(t("Propriedades de Fibonacci", "Fibonacci Properties")), radio(t("Sombrear faixas e canais", "Channel Shading"), "fibShade"), radio(t("Fantasma", "Ghost"), "ghost"),
      radio(t("Mostrar valores", "Show Fib. Values"), "fibValues"), radio(t("Todas as linhas na projeção de tempo", "Show All Lines For Time Proj."), "fibAll"),
      radio(t("Mostrar base do arco", "Show Arc Base Line"), "arcBase"), select(t("Tamanho da fonte", "Font Size"), "fibFont", fonts),
      head("PersonalBB"), radio(t("Barra de desenho ao abrir", "Show drawing bar on opening"), "drawings"),
      colour(t("Cor personalizada", "Custom color"), "trendColor", token("--chart-accent")), entry(t("Espessura", "Width"), "drawWidth", 1, 4),
      select(t("Traço", "Dash"), "drawDash", [["0", t("Contínuo", "Solid")], ["1", t("Pontilhado", "Dotted")], ["2", t("Tracejado", "Dashed")], ["3", t("Traços longos", "Long dashes")], ["4", t("Traço-ponto", "Dash-dot")]]),
      colour(t("Cor das linhas de desvio", "Deviation line color"), "bandColor", current.bandColor), bandsRow()]],
    [t("Eventos", "Events"), () => [
      head(t("Eventos", "Events")), select(t("Tamanho do ícone", "Icon Size"), "eventSize", fonts), swatch(t("Cor de colisão de barras", "Paint Bar Collision Color"), "collision"),
      custom(radio(t("Mostrar ao abrir", "Show on opening"), "events"),
        select(t("Posição dos marcadores", "Event Marker Placement"), "eventStyle", [["floating", t("Flutuando sobre as barras", "Floating above bars")], ["axis", t("Faixa no eixo do tempo", "Time axis strip")]]),
        ...EVENT_TYPES.map(([k, letter, pt, en]) => row(`${letter} · ${t(pt, en)}`, el("div", {}, el("label", {}, el("input", { type: "checkbox", checked: current.evTypes[k], onchange: (e: Event) => set({ evTypes: { ...current.evTypes, [k]: (e.target as HTMLInputElement).checked } }) }), t("Mostrar", "Show"))))))]],
    [t("Distribuição", "Distribution"), () => [
      head(t("Distribuição", "Distribution")), radio(t("Mostrar distribuições", "Show Distributions"), "distProfile"),
      select("Layout", "distLayout", [["overlay", t("Sobreposto", "Overlaid")], ["side", t("Lado a lado", "Side by Side")]]),
      radio(t("Mostrar tabela do histograma", "Show Histogram Data Table"), "distTable"),
      radio(t("Mostrar escala VAP no histograma IGPV sobreposto", "Show VAP Scale on Overlaid IGPV Histogram"), "vapScale"),
      custom(radio(t("Mostrar volume por preço", "Show volume at price"), "vap"), entry(t("Faixas de volume", "Volume bins"), "vapBins", 8, 60),
        radio(t("Histograma dos retornos na tela", "Histogram of the returns on screen"), "retHist"), entry(t("Faixas de retornos", "Return bins"), "retBins", 8, 40),
        entry(t("Faixas da distribuição", "Distribution Bins"), "distBins", 8, 60))]],
    [t("Interações", "Chart Interactions"), () => [
      head(t("Interações", "Chart Interactions")), radio(t("Deslocamento automático", "Auto Panning"), "autoPan"), radio(t("Ativar Track ao abrir", "Activate Track Mouse"), "track"),
      custom(radio(t("Leitura sob o cursor", "Show tracking readout"), "tooltips"), radio(t("Cruz presa ao fechamento", "Snap tracking crosshair"), "magnet"),
        radio(t("Zoom com a roda do mouse", "Zoom with the wheel"), "wheelZoom"), radio(t("Arrastar move o período", "Drag pans the range"), "dragPan"))]],
    [t("Eixos", "Axes"), () => [
      head(t("Todos os eixos", "All Axes")), select(t("Tamanho da fonte", "Font Size"), "axisFont", fonts),
      head(t("Eixo Y", "Y-Axis")), radio(t("Mostrar etiqueta de valor", "Show Value Tag"), "lastTags"), radio(t("Mostrar mais rótulos", "Show More Axis Labels"), "moreLabels"),
      radio(t("Mostrar etiqueta de anotação no eixo", "Show Axis Annotation Tag"), "annotationTag"),
      select(t("Decimais de números grandes", "Large Number Decimals Format"), "decimals", [["", t("Padrão", "Default")], ...bars(["0", "1", "2", "3", "4"])]),
      select(t("Exibição do ativo", "Security Display Type"), "axisSecurity", [none, ["ticker", "Ticker"], ["full", t("Completo", "Full")]]),
      select(t("Normalização padrão", "Default Normalization Type"), "normalization", [["LAX", t("Eixos separados", "Separate Axes")], ["PX", t("Mesmo eixo", "Same Axis")], ["B100", "Base 100"], ["PCT", "%"], ["VIS", t("Base 100 visível", "Visible Base 100")]]),
      select(t("Escala de múltiplos eixos", "Multiple Axis Scaling"), "multiScale", [["range", t("Máxima / Mínima", "High / Low")], ["zero", t("Incluir zero", "Include Zero")], ["pct", t("Percentual", "Percentage")]]),
      head(t("Eixo X", "X-Axis")), radio(t("Salvar compressão do eixo X em G/LP", "Auto Save X-Axis Compression in G/LP Charts"), "saveCompression"),
      custom(select(t("Escala", "Scale"), "scale", [["N", t("Linear", "Linear")], ["LOG", t("Logarítmica", "Logarithmic")], ["PCT", t("Percentual", "Percent")]]),
        select(t("Lado", "Side"), "axisSide", [["right", t("Direita", "Right")], ["left", t("Esquerda", "Left")]]), entry(t("Margem acima (%)", "Margin above (%)"), "marginTop", 0, 40), entry(t("Margem abaixo (%)", "Margin below (%)"), "marginBottom", 0, 40),
        radio(t("Linha do último valor", "Show last-value line"), "priceLine"), radio(t("Inverter a escala de preço (INV)", "Invert Price Scale (INV)"), "invertScale"))]],
    [t("Legenda", "Legend"), () => [
      head(t("Padrões de legenda", "Legend Box Defaults")), radio(t("Ocultar legendas", "Hide Legend Boxes"), "hideLegend"),
      radio(t("Ocultar automaticamente em NW/BQ/BLP/G", "Auto-hide Legend Boxes in NW/BQ/BLP/G"), "autoLegend"),
      radio(t("Alinhar decimais", "Decimal Alignment"), "alignDecimals"), select(t("Tamanho da fonte", "Font Size"), "legendFont", fonts),
      head(t("Posição inicial", "Default Home Position")), select(t("Histórico", "Historical"), "legendPos", positions),
      select(t("Intradiário", "Intraday"), "intraPos", positions), select(t("Intradiário de vários dias", "Intraday Multi-Day"), "multiPos", positions),
      custom(radio(t("Abrir recolhida", "Start collapsed"), "foldLegend"))]],
    [t("Conteúdo da legenda", "Legend Contents"), () => [
      head(t("Conteúdo da legenda", "Legend Contents")), select(t("Exibição do ativo", "Security Display"), "securityDisplay", [["", t("Padrão Bloomberg", "Bloomberg Default")], ["ticker", "Ticker"], ["full", t("Completo", "Full")], ["name", t("Nome", "Name")]]),
      radio(t("Estatísticas (máx/mín/média)", "Statistics (High/Low/Avg)"), "showStats"), radio(t("Anotações no Track", "Show Annotation Values When Tracking"), "annotationValues"),
      radio(t("Eventos (somente Track)", "Events (Track Mouse Only)"), "trackEvents"), radio(t("Cabeçalhos padrão", "Default Legend Headings"), "defaultHeadings"),
      radio(t("Rótulo do ativo", "Security Label"), "securityLabel"), radio(t("Período/Intervalo", "Period/Range"), "periodLabel"), radio(t("Sessão", "Session"), "sessionLabel"),
      custom(radio(t("Variação no período", "Change over the range"), "showChange"), radio(t("Datas da máxima e da mínima", "Dates of the high and low"), "showDate"))]],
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
  function repaint() {
    const scroll = pane.scrollTop;
    const open = pane.querySelector("details")?.open;
    const focus = document.activeElement;
    const fields = () => [...pane.querySelectorAll<HTMLElement>("input,select,button,summary")];
    const index = fields().findIndex((x) => x === focus);
    pane.replaceChildren(...sections[active][1]());
    if (open && pane.querySelector("details")) pane.querySelector("details")!.open = true;
    fields()[index]?.focus({ preventScroll: true });
    pane.scrollTop = scroll;
  }
  function paint() {
    Array.from(buttons.children).forEach((b, i) => b.setAttribute("aria-pressed", String(i === active)));
    pane.replaceChildren(...sections[active][1]());
    pane.scrollTop = 0;
  }
  buttons.append(...sections.map(([name], i) => el("button", { type: "button", title: name, "data-n": 11 + i, onclick: () => { active = i; paint(); } }, name)));
  paint();
  const button = (n: number, label: string, onclick: () => void) => el("button", { type: "button", "data-n": n, onclick }, el("small", {}, `${n}) `), label);
  chartDialog(v, t("Padrões do gráfico", "Chart Defaults"), el("div", { class: "gp-dialog-grid gp-defaults" }, buttons, pane), [
    button(2, t("Restaurar padrões", "Restore Defaults"), () => { set(structuredClone(DEFAULT_CHART)); paint(); }),
    button(3, t("Usar valores do gráfico", "Use All Values From Chart"), () => { set(fromChart()); paint(); }),
  ], () => {
    if (changed.size && !v.signal.aborted) {
      const prefs = panelPrefs(v);
      if (changed.has("track")) prefs.track = current.track;
      if (changed.has("events")) prefs.events = current.events;
      if (changed.has("news")) prefs.news = current.news;
      if (changed.has("drawings")) prefs.side = current.drawings;
      if (changed.has("foldLegend")) prefs.fold = current.foldLegend;
      if (changed.has("scale")) prefs.scale = current.scale;
      v.retail(v.ctx.tails);
    }
  });
}
