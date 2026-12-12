// Text and pure data of the chart-education screens (GEDU / TDEF, gedu.ts): for every study of studyregistry.ts what it
// measures and how it is read, a fixed synthetic demo series, and the lines of a study's mini-chart. No DOM.
import { ichimoku, type Series } from "./indicators";
import { pivotKeys, runStudy, type StudyEntry, type StudyOutput } from "./studyregistry";

export type Pair = [pt: string, en: string];
export interface Guide { what: Pair; read: Pair }

export const GUIDES: Record<string, Guide> = {
  MA: { what: ["Média aritmética dos últimos n fechamentos (20, 50 e 200): suaviza o preço e mostra a direção do período.", "Arithmetic mean of the last n closes (20, 50, 200): smooths price and shows the direction of the period."],
    read: ["Preço acima de uma média inclinada para cima é tendência de alta; o cruzamento da curta sobre a longa (ex.: 50 sobre 200) é lido como virada. Atrasa sempre: quanto maior n, mais tarde o sinal.", "Price above a rising average is an uptrend; the short crossing the long one (e.g. 50 over 200) is read as a turn. It always lags: the larger n, the later the signal."] },
  EMA: { what: ["Média que pondera mais os fechamentos recentes, com peso 2/(n+1) para o último.", "Average that weights recent closes more, the last one by 2/(n+1)."],
    read: ["Reage antes que a média simples, e por isso também dá mais alarmes falsos. O par 9/21 é usado para o ritmo de curto prazo.", "Reacts sooner than the simple average, so it also gives more false alarms. The 9/21 pair is used for short-term momentum."] },
  BB: { what: ["Média de 20 barras com bandas a 2 desvios-padrão: largura proporcional à volatilidade recente.", "20-bar average with bands 2 standard deviations away: width follows recent volatility."],
    read: ["Bandas estreitas indicam vol baixa (costuma preceder movimento, sem dizer a direção). Fechar fora da banda é movimento forte, não sinal de reversão por si só.", "Narrow bands mean low volatility (often before a move, without saying which way). A close outside a band is a strong move, not by itself a reversal."] },
  VWAP: { what: ["Preço médio ponderado pelo volume; no intradiário recomeça a cada pregão.", "Volume-weighted average price; intraday it restarts every session."],
    read: ["É a referência de execução do dia: preço acima significa que quem comprou em média está ganhando. Instituições comparam suas ordens com ele.", "The day's execution benchmark: price above it means the average buyer is ahead. Institutions compare their fills with it."] },
  ICHI: { what: ["Cinco linhas de Hosoda: tenkan (9) e kijun (26) são pontos médios da faixa; a nuvem (senkou A e B) é projetada 26 barras à frente; chikou é o fechamento deslocado 26 para trás.", "Hosoda's five lines: tenkan (9) and kijun (26) are range midpoints; the cloud (senkou A and B) is plotted 26 bars ahead; chikou is the close shifted 26 back."],
    read: ["Preço acima da nuvem é tendência de alta, abaixo é de baixa, dentro é sem definição. Cruzamento tenkan × kijun acima da nuvem reforça o sinal.", "Price above the cloud is an uptrend, below is a downtrend, inside is undecided. A tenkan × kijun cross above the cloud strengthens the signal."] },
  VAP: { what: ["Histograma do volume por faixa de preço das barras visíveis, com o preço de maior volume (POC) e a área de valor de 70 %.", "Histogram of volume by price band over the visible bars, with the highest-volume price (POC) and the 70 % value area."],
    read: ["Faixas cheias são preços aceitos (suporte e resistência prováveis); vazios costumam ser atravessados rápido. Muda conforme a janela mostrada.", "Heavy bands are accepted prices (likely support and resistance); thin ones tend to be crossed quickly. It changes with the window shown."] },
  GARCH: { what: ["Bandas em torno do fechamento anterior com a volatilidade prevista por um GARCH(1,1) (ajustado no worker).", "Bands around the previous close using the volatility a GARCH(1,1) forecasts (fitted in the worker)."],
    read: ["Um fechamento fora da banda de 2 desvios é incomum para a vol do momento. Só em barras diárias.", "A close outside the 2 s.d. band is unusual for current volatility. Daily bars only."] },
  RSI: { what: ["Índice de força relativa de Wilder: proporção entre ganhos e perdas médios das últimas 14 barras, de 0 a 100.", "Wilder's relative strength index: average gains against losses over 14 bars, from 0 to 100."],
    read: ["Acima de 70 é esticado para cima, abaixo de 30 para baixo; em tendência forte fica nesses extremos por muito tempo. Divergência (preço faz novo topo, IFR não) avisa perda de força.", "Above 70 is stretched up, below 30 stretched down; in a strong trend it stays there for long. Divergence (a new price high without a new RSI high) warns of fading strength."] },
  MACD: { what: ["Diferença entre as médias exponenciais de 12 e 26 barras, com uma média de 9 dela (sinal) e o histograma da distância entre as duas.", "Difference of the 12- and 26-bar EMAs, a 9-bar EMA of it (signal) and the histogram of the gap."],
    read: ["MACD acima de zero = média curta acima da longa. Cruzar o sinal é o aviso usual; o histograma encolhendo mostra o impulso perdendo força antes do cruzamento. A escala é em preço.", "MACD above zero means the short average is above the long one. Crossing the signal is the usual cue; a shrinking histogram shows momentum fading before the cross. The scale is in price units."] },
  STOCH: { what: ["Onde o fechamento está dentro da faixa máxima–mínima de 14 barras, suavizado (%K) e sua média (%D).", "Where the close sits in the 14-bar high–low range, smoothed (%K) and its average (%D)."],
    read: ["Acima de 80 e abaixo de 20 são extremos; o cruzamento de %K com %D dentro deles é o sinal usual. Funciona melhor em mercado sem tendência.", "Above 80 and below 20 are extremes; %K crossing %D inside them is the usual signal. Works best in ranging markets."] },
  ADX: { what: ["Força da tendência (ADX) com os índices direcionais +DI e −DI de Wilder.", "Trend strength (ADX) with Wilder's directional indices +DI and −DI."],
    read: ["ADX acima de 25 indica tendência, abaixo de 20 mercado sem direção; ele não diz o sentido: +DI acima de −DI é alta.", "ADX above 25 means a trend, below 20 a directionless market; it does not say which way: +DI above −DI is up."] },
  ATR: { what: ["Média da amplitude verdadeira (considera o salto da barra anterior), em unidades de preço.", "Average true range (includes the gap from the previous bar), in price units."],
    read: ["Mede o quanto o ativo anda por barra: serve para dimensionar stops e posições. Não indica direção.", "Measures how far the security moves per bar: used to size stops and positions. No direction."] },
  OBV: { what: ["Soma acumulada do volume com o sinal da variação do fechamento.", "Running sum of volume signed by the close's direction."],
    read: ["Só a inclinação importa. OBV subindo com preço de lado sugere acumulação; divergir do preço é o aviso.", "Only the slope matters. OBV rising while price is flat suggests accumulation; divergence from price is the warning."] },
  KC: { what: ["Média exponencial de 20 barras com canais a 2 amplitudes médias (ATR 10).", "20-bar EMA with channels 2 average true ranges (ATR 10) away."],
    read: ["Rompimento sustentado do canal acompanha tendência; bandas de Bollinger dentro dos canais (squeeze) indicam compressão.", "A sustained break of the channel goes with a trend; Bollinger bands inside the channels (a squeeze) show compression."] },
  DC: { what: ["Máxima e mínima das últimas 20 barras e o ponto médio.", "Highest high and lowest low of the last 20 bars, and the midpoint."],
    read: ["Nova máxima de 20 barras é o rompimento clássico dos seguidores de tendência; a largura mostra a amplitude recente.", "A new 20-bar high is the classic trend-following breakout; the width shows the recent range."] },
  MAE: { what: ["Média de 20 barras com duas bandas a ±2,5 % dela.", "20-bar average with two bands ±2.5 % from it."],
    read: ["Tocar a banda mostra preço distante da média em percentual fixo: ajuste a distância à volatilidade do ativo.", "Touching a band shows price a fixed percentage away from the average: set the distance to the security's volatility."] },
  SUPERT: { what: ["Linha que segue o preço a 3 ATR, verde em alta e vermelha em baixa, virando quando o fechamento a cruza.", "A line trailing price by 3 ATR, green in up trends and red in down trends, flipping when the close crosses it."],
    read: ["Serve de stop móvel: a cor é a tendência. Em mercado de lado vira muitas vezes.", "A trailing stop: the colour is the trend. In a sideways market it flips often."] },
  PSAR: { what: ["SAR parabólico de Wilder: pontos de parada e reversão que aceleram na direção do movimento.", "Wilder's parabolic SAR: stop-and-reversal points that accelerate with the move."],
    read: ["Ponto abaixo do preço = posição comprada; quando o preço o toca, o sinal inverte. Bom em tendência, ruim em lateralização.", "A dot below price means long; when price touches it the side flips. Good in trends, poor in ranges."] },
  KAMA: { what: ["Média adaptativa de Kaufman: rápida quando o preço anda em linha reta, lenta quando há ruído.", "Kaufman's adaptive average: fast when price moves cleanly, slow when it is noisy."],
    read: ["Plana em mercado sem direção; inclinação e cruzamento do preço indicam tendência com menos alarmes falsos que médias fixas.", "Flat in directionless markets; its slope and price crossing it signal a trend with fewer false alarms than fixed averages."] },
  PIVOT: { what: ["Pivô (H+L+C)/3 do período anterior e três suportes e resistências derivados dele.", "Previous period's (H+L+C)/3 pivot and three support and resistance levels derived from it."],
    read: ["Acima do pivô o viés é de alta; R1/S1 são os primeiros alvos ou barreiras. O período anterior depende do tamanho da barra.", "Above the pivot the bias is up; R1/S1 are the first targets or barriers. The previous period depends on the bar size."] },
  FIBPIV: { what: ["Pivô do período anterior com níveis a 0,382, 0,618 e 1 vez a amplitude.", "Previous period's pivot with levels at 0.382, 0.618 and 1 times its range."],
    read: ["Níveis de referência seguidos por muitos operadores; não são previsão, só zonas onde olhar a reação.", "Reference levels many traders watch; not a forecast, just zones to watch for a reaction."] },
  CCI: { what: ["Distância do preço típico à sua média, medida em desvios médios (escala de Lambert).", "Distance of the typical price from its average, in mean deviations (Lambert's scale)."],
    read: ["Fora de ±100 é movimento forte: muitos o usam como início de tendência, outros como excesso a reverter.", "Beyond ±100 is a strong move: some treat it as a trend starting, others as an excess to revert."] },
  WILLR: { what: ["Posição do fechamento abaixo da máxima de 14 barras, de 0 (na máxima) a −100 (na mínima).", "How far the close is below the 14-bar high, from 0 (at the high) to −100 (at the low)."],
    read: ["Acima de −20 sobrecomprado, abaixo de −80 sobrevendido; é o estocástico rápido invertido.", "Above −20 overbought, below −80 oversold; it is the fast stochastic flipped."] },
  MFI: { what: ["Índice de força como o IFR, mas com o fluxo de dinheiro (preço típico × volume).", "A strength index like RSI but on money flow (typical price × volume)."],
    read: ["Acima de 80 ou abaixo de 20 são extremos; divergência com o preço pesa mais por incluir volume. Precisa de volume.", "Above 80 or below 20 are extremes; divergence from price weighs more because volume is included. Needs volume."] },
  CMF: { what: ["Fluxo de Chaikin em 20 barras: volume ponderado pelo lugar do fechamento na faixa da barra.", "Chaikin money flow over 20 bars: volume weighted by where the close sits in the bar's range."],
    read: ["Positivo sugere acumulação, negativo distribuição; quanto mais longe de zero, mais consistente.", "Positive suggests accumulation, negative distribution; the further from zero, the more consistent."] },
  AD: { what: ["Linha acumulada do mesmo volume ponderado pela posição do fechamento.", "Cumulative line of the same close-location-weighted volume."],
    read: ["Interessa a tendência da linha contra a do preço; saltos entre barras não entram na conta.", "What matters is its trend against price's; gaps between bars are not counted."] },
  CHO: { what: ["Diferença entre as médias de 3 e 10 barras da linha de acumulação/distribuição.", "Difference of the 3- and 10-bar averages of the accumulation/distribution line."],
    read: ["Cruzar zero mostra o fluxo mudando de ritmo; é um aviso adiantado e ruidoso.", "Crossing zero shows the flow changing pace; an early and noisy cue."] },
  AROON: { what: ["Há quantas barras foram a máxima e a mínima das últimas 25, em escala de 0 a 100.", "How many bars since the 25-bar high and low, on a 0–100 scale."],
    read: ["Aroon de alta perto de 100 com o de baixa perto de 0 é tendência de alta em formação.", "Aroon up near 100 with down near 0 is an up trend forming."] },
  AROONOSC: { what: ["Aroon de alta menos Aroon de baixa, de −100 a +100.", "Aroon up minus Aroon down, from −100 to +100."],
    read: ["Acima de zero a máxima é mais recente que a mínima; perto de zero, sem tendência.", "Above zero the high is more recent than the low; near zero, no trend."] },
  VTX: { what: ["Movimentos verticais positivo (VI+) e negativo (VI−) sobre a amplitude verdadeira em 14 barras.", "Positive (VI+) and negative (VI−) vortex movement over true range across 14 bars."],
    read: ["O cruzamento de VI+ sobre VI− marca o início provável de tendência de alta, e o contrário de baixa.", "VI+ crossing above VI− marks a likely start of an up trend, the opposite a down trend."] },
  TRIX: { what: ["Variação percentual de uma média exponencial tripla, com linha de sinal.", "Percentage change of a triple exponential average, with a signal line."],
    read: ["Filtra ruído curto: zero separa alta de baixa, o cruzamento com o sinal antecipa a virada.", "Filters short noise: zero separates up from down, crossing the signal anticipates the turn."] },
  KST: { what: ["Soma ponderada de quatro taxas de variação suavizadas (Pring), com sinal.", "Weighted sum of four smoothed rates of change (Pring), with a signal."],
    read: ["Impulso de vários horizontes de uma vez: cruzamentos do sinal e do zero marcam mudanças de ciclo.", "Momentum of several horizons at once: crossings of the signal and of zero mark cycle changes."] },
  STOCHRSI: { what: ["Estocástico aplicado ao IFR: onde o IFR está dentro da própria faixa.", "A stochastic of the RSI: where RSI sits within its own range."],
    read: ["Muito mais sensível que o IFR; extremos aparecem com frequência, use-os com a tendência.", "Far more sensitive than RSI; extremes are frequent, use them with the trend."] },
  ROC: { what: ["Variação percentual do fechamento em 12 barras.", "Percentage change of the close over 12 bars."],
    read: ["Impulso direto: zero é sem variação; picos grandes para o histórico do ativo merecem atenção.", "Raw momentum: zero is unchanged; peaks large for the security's history deserve attention."] },
  PPO: { what: ["MACD em percentual da média longa, comparável entre ativos de preços diferentes.", "MACD as a percentage of the slow average, comparable across prices."],
    read: ["Lido como o MACD; por ser percentual serve para comparar ativos ou épocas.", "Read like MACD; being a percentage it compares securities or periods."] },
};

export interface Bar { date: string; open: number; high: number; low: number; close: number; volume?: number | null }

/** A fixed synthetic series (weekdays, deterministic): the mini-chart without a security. Never real data. */
export function demoBars(n = 260): Bar[] {
  let seed = 7;
  const rand = () => (seed = (seed * 48271) % 2147483647) / 2147483647;
  const out: Bar[] = [];
  const day = Date.UTC(2025, 0, 6);
  let px = 100;
  for (let d = 0; out.length < n; d++) {
    const at = new Date(day + d * 86_400_000);
    if (at.getUTCDay() === 0 || at.getUTCDay() === 6) continue;
    const i = out.length;
    const open = px;
    const close = open * Math.exp(0.0025 * Math.sin(i / 17) + (rand() - 0.5) * 0.028);
    const high = Math.max(open, close) * (1 + rand() * 0.008);
    const low = Math.min(open, close) * (1 - rand() * 0.008);
    out.push({ date: at.toISOString().slice(0, 10), open, high, low, close, volume: Math.round(1e6 * (0.6 + rand() + 20 * Math.abs(close / open - 1))) });
    px = close;
  }
  return out;
}

export interface MiniLine { key: string; label: Pair; values: Series; output: StudyOutput | null }

/** The study's drawable lines on daily bars, aligned with them (Ichimoku: cloud shifted 26 forward and chikou 26 back,
 *  cut at the last bar). null when the study has no computation here (VAP, GARCH). */
export function miniLines(s: StudyEntry, bars: Bar[], params: Record<string, number>): MiniLine[] | null {
  const x = {
    high: bars.map((b) => b.high), low: bars.map((b) => b.low), close: bars.map((b) => b.close),
    volume: bars.some((b) => b.volume) ? bars.map((b) => b.volume ?? null) : undefined,
    keys: pivotKeys(bars.map((b) => b.date)),
  };
  if (s.id === "ICHI") {
    const r = ichimoku(x.high, x.low, x.close, params.tenkan, params.kijun, params.senkou);
    const n = bars.length, ahead = (v: Series) => Array.from({ length: n }, (_, i) => (i >= r.shift ? v[i - r.shift] : null));
    const shifted: Record<string, Series> = { tenkan: r.tenkan, kijun: r.kijun, senkouA: ahead(r.senkouA), senkouB: ahead(r.senkouB),
      chikou: Array.from({ length: n }, (_, i) => (i + r.shift < n ? r.chikou[i + r.shift] : null)) };
    return s.outputs.map((o) => ({ key: o.key, label: [o.pt, o.en] as Pair, values: shifted[o.key], output: o }));
  }
  const out = runStudy(s, x, params);
  if (!out) return null;
  return s.outputs.filter((o) => o.style !== "none" && out[o.key]).map((o) => ({ key: o.key, label: [o.pt, o.en] as Pair, values: out[o.key], output: o }));
}
