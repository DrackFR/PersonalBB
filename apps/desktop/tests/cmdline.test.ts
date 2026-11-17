// Command line: fuzzy ranking of functions and securities, argument hints from usage/tails, recent securities, and the
// NEXT-chip warm-up URLs. Pure logic only (the dropdown itself is DOM). Run: node --run test.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { argHint, formatHint, formatSlot, keywordOf, parseUsage } from "../src/shell/arghint.ts";
import { fold, matchRecentSecurities, oneTypo, rankFunctions, rankSecurities, subseqScore } from "../src/shell/fuzzy.ts";
import { mergeRecents, securitiesOf } from "../src/shell/recents.ts";
import { NEVER_WARM, NEXT_STEPS, nextSteps, warmUrl } from "../src/nextsteps.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

const FNS = [
  { name: "CHART", title: ["Gráfico de preços", "Price chart"] as [string, string], aliases: ["GP", "G", "GIP"] },
  { name: "CGRID", title: ["Grade de gráficos", "Chart grid"] as [string, string] },
  { name: "DESC", title: ["Descrição da empresa", "Company description"] as [string, string], aliases: ["DES"] },
  { name: "DIV", title: ["Dividendos", "Dividends"] as [string, string] },
  { name: "DOCS", title: ["Documentos", "Filings"] as [string, string] },
  { name: "DCF", title: ["Fluxo de caixa descontado", "Discounted cash flow"] as [string, string] },
  { name: "FIN", title: ["Análise financeira", "Financial analysis"] as [string, string] },
  { name: "GARCH", title: ["Volatilidade GARCH", "GARCH volatility"] as [string, string] },
  { name: "HELP", title: ["Ajuda", "Help"] as [string, string] },
  { name: "NEWS", title: ["Notícias", "News"] as [string, string] },
  { name: "W", title: ["Monitor", "Monitor"] as [string, string] },
];
const top = (q: string, opts = {}) => rankFunctions(q, FNS, opts).map((r) => r.item.name);

ok("fold drops accents and case", () => assert.equal(fold("Gráfico de preços"), "GRAFICO DE PRECOS"));

ok("exact code first, then prefixes shorter first", () => {
  assert.deepEqual(top("chart")[0], "CHART");
  assert.deepEqual(top("d").slice(0, 4), ["DCF", "DIV", "DESC", "DOCS"]);
});

ok("a recent function rises among equal prefix matches", () => {
  assert.equal(top("d", { recency: (n: string) => (n === "DOCS" ? 1 : 0) })[0], "DOCS");
  assert.equal(top("d", { recency: () => 0 })[0], "DCF");
});

ok("alias, title words (accent-insensitive), typos and letters in order", () => {
  assert.equal(top("gp")[0], "CHART");                          // alias
  assert.deepEqual(top("grafico").slice(0, 2).sort(), ["CGRID", "CHART"]);  // title word
  assert.equal(top("dividendos")[0], "DIV");
  assert.equal(top("cahrt")[0], "CHART");                       // adjacent swap
  assert.equal(top("chrt")[0], "CHART");                        // a letter dropped
  assert.equal(top("garh")[0], "GARCH");
});

ok("no match for nonsense or for a ticker", () => {
  assert.deepEqual(top("xyz"), []);
  assert.deepEqual(top("petr4"), []);
  assert.deepEqual(top(""), []);
});

ok("skip and limit", () => {
  assert.ok(!top("d", { skip: (d: { name: string }) => d.name === "DIV" }).includes("DIV"));
  assert.equal(top("d", { limit: 2 }).length, 2);
});

ok("subsequence score and one-typo helpers", () => {
  assert.equal(subseqScore("XY", "CHART"), null);
  assert.ok(subseqScore("CHT", "CHART")! > 0);
  assert.ok(subseqScore("CHA", "CHART")! > subseqScore("CRT", "CHART")!);   // consecutive beats gaps
  assert.ok(oneTypo("CAHRT", "CHART") && oneTypo("CHAT", "CHART") && oneTypo("CHARTT", "CHART") && !oneTypo("CHART", "CHART") && !oneTypo("CH", "CHART"));
});

ok("securities: exact ticker, then prefix (recent first), then the worker's order", () => {
  const hits = [{ ticker: "PETR3" }, { ticker: "PETR4" }, { ticker: "PETRB" }, { ticker: "OIPR11" }];
  assert.deepEqual(rankSecurities("petr4", hits).map((h) => h.ticker), ["PETR4", "PETR3", "PETRB", "OIPR11"]);
  assert.deepEqual(rankSecurities("petr", hits, ["PETRB"]).map((h) => h.ticker), ["PETRB", "PETR3", "PETR4", "OIPR11"]);
  assert.deepEqual(rankSecurities("zz", hits).map((h) => h.ticker), hits.map((h) => h.ticker));  // stable
});

ok("recent securities that match what is typed", () => {
  const rec = ["PETR4", "VALE3", "AAPL.US", "BTC-USD.CRYPTO"];
  assert.deepEqual(matchRecentSecurities("", rec, 2), ["PETR4", "VALE3"]);
  assert.deepEqual(matchRecentSecurities("va", rec), ["VALE3"]);
  assert.deepEqual(matchRecentSecurities("aapl", rec), ["AAPL.US"]);
  assert.deepEqual(matchRecentSecurities("btc", rec), ["BTC-USD.CRYPTO"]);
  assert.deepEqual(matchRecentSecurities("zz", rec), []);
});

ok("recents merge: newest first, no repeats, capped", () => {
  assert.deepEqual(mergeRecents(["B", "A"], ["A", "C", "D"], 3), ["B", "A", "C"]);
  assert.deepEqual(mergeRecents([], []), []);
  const secOf = (c: string) => (c.startsWith("X") ? undefined : c.split(" ")[0]);
  assert.deepEqual(securitiesOf(["PETR4 CHART", "VALE3 DESC", "XNONE", "PETR4 FIN"], secOf), ["PETR4", "VALE3"]);
  assert.deepEqual(securitiesOf(["A"], () => { throw new Error("parser"); }), []);
});

// ---- argument hints
const CHART = {
  name: "CHART",
  usage: "<TICKER> CHART [1MIN|2MIN|5MIN|15MIN|30MIN|1H|90MIN|DAILY|WEEKLY|MONTHLY] [período] [LINE|MTN|CANDLE|BARS|HA] [ADJ|RAW] [MA|EMA|BB|VWAP|ICHI|VAP|GARCH|KC|DC|SUPERT|PSAR|KAMA|PIVOT|FIBPIV|RSI|MACD|STOCH|ADX|ATR|OBV|CCI|WILLR|MFI|CMF|AD|CHO|AROON|AROONOSC|VTX|TRIX|KST|STOCHRSI|ROC|PPO] [MTF] [VS <TICKER>|CDI|IBOV|USDBRL|BRENT [PX|B100]]",
  tails: ["1D", "5D", "1M", "3M", "6M", "YTD", "1Y", "5Y", "MAX", "1MIN", "5MIN", "DAILY", "WEEKLY", "LINE", "MTN", "CANDLE", "ADJ", "RAW", "MA", "RSI", "MACD", "VS", "PX", "B100", "MTF"],
};

ok("parseUsage reads optional groups after the function name and drops the security", () => {
  const s = parseUsage(CHART.usage, "CHART");
  assert.equal(s.length, 7);
  assert.ok(s.every((x) => x.optional));
  assert.deepEqual(s[1].options, ["período"]);
  assert.deepEqual(s[6].options, ["VS <TICKER>", "CDI", "IBOV", "USDBRL", "BRENT [PX|B100]"]);
  assert.equal(formatSlot(s[0], 3), "[1MIN|2MIN|5MIN|…]");
});

ok("usages it cannot read with certainty give no hint", () => {
  for (const [name, usage] of [["FUND", "FUND <TICKER>   ex.: FUND ISNT11 · FUND KNCA11"], ["ASKV", "(interno) ASKV <id> — aberto por Abrir como painel no ASK"],
                              ["SERIES", "SERIES SGS:<código> | FRED:<id> | IPEA:<código> | WB: [período]"], ["MACRO", "MACRO BR | MACRO US"],
                              ["FAV", "FAV"], ["NOPE", "<TICKER> DESC [P1–P4]"], ["EST", "EST <TICKER>"]]) {
    assert.equal(argHint({ name, usage }, []), null, usage);
  }
});

ok("a typed period fills the [período] slot; named keywords fill theirs", () => {
  const h = argHint(CHART, ["3M"])!;
  assert.equal(h.slots.length, 6);
  assert.ok(!h.slots.some((s) => s.options[0] === "período"));
  const h2 = argHint(CHART, ["3M", "LINE", "ADJ", "MA"])!;
  assert.equal(h2.slots.length, 3);   // interval, MTF, VS remain
  assert.deepEqual(h2.slots.map((s) => keywordOf(s.options[0])), ["1MIN", "MTF", "VS"]);
});

ok("after VS the value is expected; once given the VS slot is used up", () => {
  const h = argHint(CHART, ["3M", "VS"])!;
  assert.equal(h.expecting?.keyword, "VS");
  assert.deepEqual(h.expecting?.options.slice(0, 3), ["<TICKER>", "CDI", "IBOV"]);
  assert.ok(formatHint(h).startsWith("VS → <TICKER> | CDI | IBOV"));
  assert.ok(!h.slots.some((s) => s.options.some((o) => o.startsWith("VS "))));
  const h2 = argHint(CHART, ["3M", "VS", "BRENT.CMD"])!;
  assert.equal(h2.expecting, undefined);
  assert.ok(!h2.slots.some((s) => s.options.some((o) => o.startsWith("VS "))));
});

ok("required alternatives and a lone placeholder", () => {
  const bond = { name: "BOND", usage: "BOND <LTN|NTN-F|NTN-B|NTN-B-P|LFT> <ano>" };
  const all = argHint(bond, [])!;
  assert.deepEqual(all.slots.map((s) => formatSlot(s)), ["<LTN|NTN-F|NTN-B|NTN-B-P|LFT>", "<ano>"]);
  assert.deepEqual(argHint(bond, ["LTN"])!.slots.map((s) => formatSlot(s)), ["<ano>"]);
  const obt = { name: "OBT", usage: "<TICKER> OBT [CC|PP|SP|STRADDLE] [1Y|2Y|3Y|5Y|10Y|MAX] [MKT|MODEL] [HV|IV]" };
  assert.equal(argHint(obt, ["CC", "5Y"])!.slots.length, 2);
  assert.equal(argHint(obt, ["CC", "5Y", "MKT", "HV"]), null);   // nothing left to say
});

ok("every real usage in src/functions parses without throwing and yields well-formed slots", () => {
  const dir = new URL("../src/functions/", import.meta.url);
  let usages = 0, hinted = 0;
  for (const f of readdirSync(dir).filter((x) => x.endsWith(".ts"))) {
    const text = readFileSync(new URL(f, dir), "utf8");
    for (const m of text.matchAll(/\busage:\s*"((?:[^"\\]|\\.)*)"/g)) {
      const usage = m[1].replace(/\\"/g, '"');
      const name = usage.split(/\s+/).find((w) => /^[A-Z][A-Z0-9]{0,9}$/.test(w) && w !== "TICKER");
      if (!name) continue;
      usages++;
      const slots = parseUsage(usage, name);
      for (const s of slots) assert.ok(s.options.length > 0 && s.options.every((o) => o.length > 0), `${name}: ${usage}`);
      if (argHint({ name, usage }, [])) hinted++;
    }
  }
  assert.ok(usages > 100, `only ${usages} usages found`);
  assert.ok(hinted > 50, `only ${hinted} usages produce a hint`);
  console.log(`   ${hinted}/${usages} usages produce a hint`);
});

// ---- NEXT-chip warm-up
ok("warm URLs: only the first public request of the target, same string as the target's own", () => {
  assert.equal(warmUrl("CHART", "PETR4"), "/api/prices/PETR4");
  assert.equal(warmUrl("GD", "AAPL.US"), "/api/prices/AAPL.US");
  assert.equal(warmUrl("DOCS", "PETR4"), "/api/docs/PETR4?");
  assert.equal(warmUrl("CN", "PETR4"), "/api/docs/PETR4");
  assert.equal(warmUrl("HDS", "VALE3"), "/api/holders/VALE3?");
  assert.equal(warmUrl("DIV", "VALE3"), "/api/div/VALE3");
  assert.equal(warmUrl("DESC", "VALE3"), "/api/security/VALE3");
});

ok("no warm-up for personal, ASK or unknown targets, nor for an odd security", () => {
  for (const fn of ["EST", "ALRT", "SALT", "PORT", "DCF", "ASK", "AIP", "FIN", "WATCH", "NOPE"]) assert.equal(warmUrl(fn, "PETR4"), null, fn);
  assert.equal(warmUrl("CHART", undefined), null);
  assert.equal(warmUrl("CHART", ""), null);
  assert.equal(warmUrl("CHART", "../ledger"), null);
  assert.equal(warmUrl("CHART", "PETR4?x=1"), null);
  for (const bad of ["/api/ask/x", "/api/ai/status", "/api/jobs/1", "/api/ledger", "/api/estimates/PETR4", "/api/alerts"]) assert.ok(NEVER_WARM.test(bad), bad);
  for (const fine of ["/api/prices/PETR4", "/api/airports", "/api/docs/PETR4?"]) assert.ok(!NEVER_WARM.test(fine), fine);
  // whatever the map names as a next step, a warm URL is never a personal route
  for (const targets of Object.values(NEXT_STEPS)) for (const fn of targets) {
    const u = warmUrl(fn, "PETR4");
    assert.ok(u === null || !NEVER_WARM.test(u), fn);
  }
});

ok("nextSteps carries the warm URL beside the command", () => {
  const steps = nextSteps({ fn: "DESC", security: "PETR4", tails: [] }, () => ({ needsSecurity: true }));
  assert.deepEqual(steps.map((s) => [s.fn, s.cmd, s.warm]), [["FIN", "PETR4 FIN", null], ["DOCS", "PETR4 DOCS", "/api/docs/PETR4?"], ["HDS", "PETR4 HDS", "/api/holders/PETR4?"]]);
  const noSec = nextSteps({ fn: "DESC", tails: [] }, () => ({ needsSecurity: true }));
  assert.ok(noSec.every((s) => s.warm === null));
  const plain = nextSteps({ fn: "CAL", tails: [] }, () => ({ needsSecurity: false }));
  assert.ok(plain.every((s) => s.warm === null));
});

console.log(`${n} command-line tests passed`);
