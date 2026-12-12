// Intraday chart variants of the terminal's chart mnemonics: IGOC (intraday Ichimoku), IGPF (prices and Fibonacci
// levels), IPTS (intraday parabolic SAR), ITAS (intraday stochastics), and the daily PTPS (parabolic SAR), WLPR
// (Williams %R) and KAOS (Hurst exponent, in SDIAG). Each one runs a CHART line with a bar size, a range and the study;
// the user's own bar, range, style and studies win. The builders are pure (tested in Node); the register() blocks are
// static literals (scripts/fn-meta.mjs reads them without running this module).
import { register } from "../command";
import { paramTail } from "./studydefaults";

export interface Preset {
  /** Bar size tail: intraday ("5MIN"…) or "DAILY". */
  bar: string;
  period: string;
  /** Study ids of studyregistry.ts. */
  studies: string[];
}

export const PRESETS: Record<string, Preset> = {
  IGOC: { bar: "5MIN", period: "5D", studies: ["ICHI"] },
  IGPF: { bar: "15MIN", period: "5D", studies: ["FIBPIV"] },
  IPTS: { bar: "5MIN", period: "5D", studies: ["PSAR"] },
  ITAS: { bar: "5MIN", period: "5D", studies: ["STOCH"] },
  PTPS: { bar: "DAILY", period: "6M", studies: ["PSAR"] },
  WLPR: { bar: "DAILY", period: "6M", studies: ["WILLR"] },
};

const INTRADAY = ["1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H", "90MIN"];
const LONGER = ["DAILY", "WEEKLY", "MONTHLY", "QUARTERLY", "SEMI", "YEARLY"];
const STYLE = ["LINE", "MTN", "CANDLE", "BARS", "HA", "HIST"];
/** Ranges the intraday chart knows (chartbar.ts IRANGES). */
const SHORT = ["1D", "3D", "5D", "1M", "3M"];
const PERIOD = /^(\d+(D|W|M|Y)|YTD|MAX|ALL|\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2})$/;

/** The tails of a preset merged with the user's: their bar, range and style replace the preset's. A range the intraday
 *  chart does not draw (6M, 1Y, a date range) turns an intraday preset into daily bars; an intraday bar on a daily preset
 *  takes a 5-day window, and 1D / 3D / 5D alone leave the bar to the chart. */
export function presetTails(p: Preset, tails: string[]): string[] {
  const own = new Set(tails);
  const bar = tails.find((x) => INTRADAY.includes(x) || LONGER.includes(x));
  const period = tails.find((x) => PERIOD.test(x));
  const daily = p.bar === "DAILY";
  let addBar: string | undefined = bar ? undefined : p.bar;
  let addPeriod: string | undefined = period ? undefined : p.period;
  if (!bar && period && !daily && !SHORT.includes(period)) addBar = "DAILY";
  if (!bar && period && daily && ["1D", "3D", "5D"].includes(period)) addBar = undefined;
  if (!period && bar && INTRADAY.includes(bar) && daily) addPeriod = "5D";
  if (!period && bar && LONGER.includes(bar) && !daily) addPeriod = "1Y";
  const style = tails.some((x) => STYLE.includes(x)) ? [] : ["CANDLE"];
  const studies = p.studies.filter((s) => !own.has(s));
  const params = p.studies.flatMap((s) => (tails.some((x) => x.startsWith(`P:${s};`)) ? [] : paramTail(s)));
  return [...(addBar ? [addBar] : []), ...(addPeriod ? [addPeriod] : []), ...style, ...studies, ...params, ...tails];
}

/** The CHART line a preset function runs. */
export const presetCommand = (name: string, sec: string, tails: string[]) => [sec, "CHART", ...presetTails(PRESETS[name], tails)].join(" ");

register({
  name: "IGOC",
  title: ["Ichimoku intradiário", "Intraday Ichimoku cloud"],
  needsSecurity: true,
  tails: ["1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H", "90MIN", "1D", "3D", "5D", "1M", "LINE", "BARS", "RSI", "VWAP"],
  usage: "<TICKER> IGOC [1MIN|5MIN|15MIN|30MIN|1H] [1D|5D|1M] [estudos]",
  examples: ["PETR4 IGOC", "AAPL.US IGOC 15MIN 1M", "BTC-USD.CRYPTO IGOC 5MIN 3D"],
  help: [
    "Gráfico de preços intradiário com a nuvem Ichimoku (tenkan 9, kijun 26, senkou B 52): o mesmo que CHART com barras de 5 minutos, 5 dias, candles e o estudo ICHI. Barra, período, estilo e estudos que você digitar substituem o padrão; parâmetros salvos em TDEF entram no gráfico.",
    "Intraday price chart with the Ichimoku cloud (tenkan 9, kijun 26, senkou B 52): the same as CHART with 5-minute bars, 5 days, candles and the ICHI study. A bar size, range, style or study you type replaces the default; parameters saved in TDEF are applied.",
  ],
  render(v) { v.run(presetCommand("IGOC", v.ctx.security ?? "", v.ctx.tails)); },
});

register({
  name: "IGPF",
  title: ["Preços e Fibonacci intradiário", "Intraday prices and Fibonacci levels"],
  needsSecurity: true,
  tails: ["1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H", "90MIN", "1D", "3D", "5D", "1M", "LINE", "BARS", "VWAP"],
  usage: "<TICKER> IGPF [5MIN|15MIN|30MIN|1H] [1D|5D|1M] [estudos]",
  examples: ["PETR4 IGPF", "AAPL.US IGPF 5MIN 3D"],
  help: [
    "Preços intradiários com os níveis de Fibonacci do período anterior (FIBPIV: pivô ± 0,382 / 0,618 / 1 × amplitude; o dia anterior em barras abaixo de 30 minutos, a semana anterior a partir de 30 minutos), barras de 15 minutos em 5 dias. Retração entre dois pontos escolhidos por você: botão Annotate do gráfico.",
    "Intraday prices with the Fibonacci levels of the previous period (FIBPIV: pivot ± 0.382 / 0.618 / 1 × range; the previous day on bars under 30 minutes, the previous week from 30 minutes up), 15-minute bars over 5 days. For a retracement between two points you pick, use the chart's Annotate button.",
  ],
  render(v) { v.run(presetCommand("IGPF", v.ctx.security ?? "", v.ctx.tails)); },
});

register({
  name: "IPTS",
  title: ["SAR parabólico intradiário", "Intraday parabolic SAR"],
  needsSecurity: true,
  tails: ["1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H", "90MIN", "1D", "3D", "5D", "1M", "LINE", "BARS", "RSI"],
  usage: "<TICKER> IPTS [1MIN|5MIN|15MIN|30MIN|1H] [1D|5D|1M]",
  examples: ["PETR4 IPTS", "WIN IPTS 2MIN 1D"],
  help: [
    "Sistema parabólico intradiário: preços em barras de 5 minutos (5 dias) com o SAR parabólico de Wilder (PSAR, passo 0,02 até 0,20). Para os pontos de reversão em barras diárias use PTPS.",
    "Intraday parabolic system: 5-minute bars (5 days) with Wilder's parabolic SAR (PSAR, step 0.02 up to 0.20). For the stop-and-reversal points on daily bars use PTPS.",
  ],
  render(v) { v.run(presetCommand("IPTS", v.ctx.security ?? "", v.ctx.tails)); },
});

register({
  name: "ITAS",
  title: ["Estocástico intradiário", "Intraday stochastics"],
  needsSecurity: true,
  tails: ["1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H", "90MIN", "1D", "3D", "5D", "1M", "LINE", "BARS", "VWAP"],
  usage: "<TICKER> ITAS [1MIN|5MIN|15MIN|30MIN|1H] [1D|5D|1M]",
  examples: ["PETR4 ITAS", "AAPL.US ITAS 15MIN"],
  help: [
    "Sistema estocástico intradiário: barras de 5 minutos (5 dias) com o estocástico lento 14/3/3 e os níveis 80 / 20 num painel abaixo.",
    "Intraday stochastic system: 5-minute bars (5 days) with the slow stochastic 14/3/3 and the 80 / 20 levels in a pane below.",
  ],
  render(v) { v.run(presetCommand("ITAS", v.ctx.security ?? "", v.ctx.tails)); },
});

register({
  name: "PTPS",
  title: ["SAR parabólico", "Parabolic SAR (stop-and-reversal points)"],
  needsSecurity: true,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "DAILY", "WEEKLY", "MONTHLY", "5MIN", "15MIN", "LINE", "BARS"],
  usage: "<TICKER> PTPS [período] [DAILY|WEEKLY|5MIN]",
  examples: ["PETR4 PTPS", "VALE3 PTPS 2Y WEEKLY"],
  help: [
    "Pontos de parada e reversão: candles diários de 6 meses com o SAR parabólico de Wilder. Período, barra e estilo que você digitar substituem o padrão; a versão intradiária é IPTS.",
    "Stop-and-reversal points: 6 months of daily candles with Wilder's parabolic SAR. A range, bar size or style you type replaces the default; the intraday version is IPTS.",
  ],
  render(v) { v.run(presetCommand("PTPS", v.ctx.security ?? "", v.ctx.tails)); },
});

register({
  name: "WLPR",
  title: ["Williams %R", "Williams %R"],
  needsSecurity: true,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "DAILY", "WEEKLY", "MONTHLY", "5MIN", "15MIN", "LINE", "BARS"],
  usage: "<TICKER> WLPR [período] [DAILY|WEEKLY|5MIN]",
  examples: ["PETR4 WLPR", "PETR4 WLPR 5MIN 3D"],
  help: [
    "Gráfico do Williams %R (14 barras, níveis −20 / −80) sobre candles diários de 6 meses. Com 5MIN ou 15MIN fica intradiário.",
    "Williams %R chart (14 bars, −20 / −80 levels) over 6 months of daily candles. With 5MIN or 15MIN it goes intraday.",
  ],
  render(v) { v.run(presetCommand("WLPR", v.ctx.security ?? "", v.ctx.tails)); },
});

register({
  name: "KAOS",
  title: ["Expoente de Hurst", "Hurst exponent"],
  needsSecurity: true,
  tails: ["1Y", "2Y", "5Y", "10Y", "RET", "PCT"],
  usage: "<TICKER> KAOS [<n>Y]",
  examples: ["PETR4 KAOS", "SPY.US KAOS 10Y"],
  help: [
    "Expoente de Hurst do ativo (tendência × reversão): abre SDIAG sobre os retornos, onde o bloco de memória traz Hurst por R/S (com a correção de amostra pequena) e por DFA, comparados à própria série embaralhada, e a razão de variâncias. Calculado sobre barras diárias, não intradiárias.",
    "Hurst exponent of the security (trending or mean-reverting): opens SDIAG on its returns, whose memory block gives Hurst by R/S (with the small-sample correction) and by DFA, against the shuffled series, plus the variance ratio. Computed on daily bars, not intraday ones.",
  ],
  render(v) { v.run(["SDIAG", v.ctx.security ?? "", ...v.ctx.tails].join(" ")); },
});
