import assert from "node:assert/strict";
import { test } from "node:test";
import { generatedLine, markdown, noteStory, noteUrl, pickLang, plain, plainText, sourceNames, type Payload, type Render } from "../src/functions/aiod-core.ts";

const en: Render = {
  lang: "en", text: "",
  headline: "Apple Stock Was Little Changed",
  lead: [{ t: "Apple Inc. was little changed at $190.69 in the previous session as " }, { t: "its peers in the S&P 500 Technology Hardware, Storage & Peripherals group", cmd: "IMAP SPX", fn: "IMAP" }, { t: " were little changed." }],
  session: [[{ t: "In pre-market trading, the stock rose 0.2% to $191.02 in trading of 176,680 shares." }]],
  insights: [
    [{ t: "Stock " }, { t: "advanced", cmd: "AAPL.US CHART 1Y", fn: "CHART" }, { t: " 27% in the past 52 weeks." }],
    [{ t: "Short interest", cmd: "AAPL.US SI", fn: "SI" }, { t: " was equal to two days of average trading volume." }],
  ],
};
const pt: Render = { ...en, lang: "pt", headline: "Ação da Apple fecha praticamente estável", lead: [{ t: "A ação da Apple ficou praticamente estável no pregão anterior, a US$ 190,69." }], session: [], insights: [[{ t: "A ação " }, { t: "avançou", cmd: "AAPL.US CHART 1Y" }, { t: " 27% nas últimas 52 semanas." }]] };
const related = [{ title: "Apple target raised on India growth", url: "https://example.com/a" }, { title: "Headset work reflects shift", url: null }];
const payload = {
  ticker: "AAPL.US", label: "AAPL US Equity", name: "Apple Inc.", short: "Apple", market: "US", currency: "USD", phase: "pre",
  session_date: "2026-12-02", generated_at: "2026-12-03T13:06:00+00:00", facts: {}, render: { en, pt }, related,
  sources: [{ pt: "Preços", en: "Prices", source: "Yahoo Finance (não oficial, uso pessoal)", as_of: "2026-12-02" },
            { pt: "Short interest", en: "Short interest", source: "FINRA consolidated short interest", as_of: "2026-11-13" },
            { pt: "Grupo", en: "Peer group", source: "TradingView (membros, cotações com atraso) + Wikipédia (GICS)", as_of: null },
            { pt: "Manchetes", en: "Headlines", source: "The Motley Fool, Yahoo Finance", as_of: null }],
  errors: [], notes: [], fixture: false, source: "Yahoo",
} as unknown as Payload;

test("runs join to the sentence; links keep their text", () => {
  assert.equal(plain(en.insights[0]), "Stock advanced 27% in the past 52 weeks.");
});

test("plain text: headline, lead, bullets, related headlines, insights with their heading", () => {
  const s = plainText(en, related);
  assert.equal(s.split("\n")[0], "Apple Stock Was Little Changed");
  assert.match(s, /\n\n• In pre-market trading, the stock rose 0\.2% to \$191\.02/);
  assert.match(s, /\n\nApple target raised on India growth\nHeadset work reflects shift\n\nMarket Insights\n• Stock advanced 27%/);
  const p = plainText(pt, []);
  assert.ok(!p.includes("•  ") && !p.includes("\n\n\n"), p);          // no empty session block
  assert.match(p, /Panorama de mercado\n• A ação avançou 27%/);
});

test("Markdown: heading, mnemonics as code, only http links kept as links", () => {
  const md = markdown(en, related, "AAPL US Equity");
  assert.match(md, /^### Apple Stock Was Little Changed\n\n\*AAPL US Equity\*/);
  assert.match(md, /advanced \(`AAPL\.US CHART 1Y`\)/);
  assert.match(md, /- \[Apple target raised on India growth\]\(https:\/\/example\.com\/a\)/);
  assert.match(md, /- Headset work reflects shift/);
  assert.match(md, /\*\*Market Insights\*\*/);
  assert.match(markdown({ ...en, headline: "A*B" }, [], "x"), /### A\\\*B/);
});

test("the note story is keyed per security and session (stable within the day, both languages)", () => {
  assert.equal(noteUrl(payload), "pbb:aiod:AAPL.US:2026-12-02");
  const a = noteStory(payload, "en"), b = noteStory(payload, "pt");
  assert.equal(a.url, b.url);
  assert.equal(a.key, "pbb:aiod:AAPL.US:2026-12-02");
  assert.equal(a.title, "Apple Stock Was Little Changed");
  assert.equal(b.title, "Ação da Apple fecha praticamente estável");
  assert.deepEqual(a.tickers, ["AAPL.US"]);
  assert.ok(!/^https?:/.test(a.url!));                                 // never opened as a web page / DOCV document
});

test("short source names and the generated line in the display time zone", () => {
  assert.deepEqual(sourceNames(payload.sources), ["Yahoo Finance", "FINRA", "TradingView", "Wikipédia", "The Motley Fool"]);
  const e = generatedLine(payload, "en", "America/New_York");
  assert.match(e, /^Data generated at 08:06 AM EST from your active sources: Yahoo Finance, FINRA, TradingView, Wikipédia\.$/);
  const p = generatedLine(payload, "pt", "America/Sao_Paulo");
  assert.match(p, /^Dados gerados às 10:06 .+ com as fontes ativas: Yahoo Finance/);
  assert.match(generatedLine({ ...payload, fixture: true }, "pt", "America/Sao_Paulo"), /Dados fictícios de demonstração\.$/);
  assert.match(generatedLine(payload, "en", "Not/AZone"), /^Data generated at /);   // a bad zone falls back to the local clock
});

test("Translate: the panel's choice wins over the app language, no request needed", () => {
  assert.equal(pickLang(undefined, "en"), "en");
  assert.equal(pickLang(undefined, "pt"), "pt");
  assert.equal(pickLang("pt", "en"), "pt");
  // both renders travel in one payload
  assert.deepEqual(Object.keys(payload.render).sort(), ["en", "pt"]);
});
