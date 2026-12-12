// Intraday chart shortcuts (IGOC … KAOS), study defaults, GEDU's guides and mini-chart lines, and the word parsers of
// HSE / SGIP / VAT: pure logic.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/intraday-charts.test.ts
import assert from "node:assert/strict";

const store = new Map<string, string>();
(globalThis as any).localStorage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) };

const reg = await import("../src/functions/studyregistry.ts");
const core = await import("../src/functions/gedu-core.ts");
const defs = await import("../src/functions/studydefaults.ts");
const chart = await import("../src/functions/chart-core.ts");
const p = await import("../src/functions/intradaypresets.ts");

let failed = 0;
function ok(name: string, fn: () => void) {
  try { fn(); console.log(`ok ${name}`); } catch (e) { failed++; console.error(`FAIL ${name}\n`, e); }
}

ok("every preset study exists in the registry", () => {
  for (const [name, preset] of Object.entries(p.PRESETS)) for (const id of preset.studies) assert.ok(reg.studyById(id), `${name}: ${id}`);
});

ok("a preset runs CHART with its bar, range and study", () => {
  assert.equal(p.presetCommand("IGOC", "PETR4", []), "PETR4 CHART 5MIN 5D CANDLE ICHI");
  assert.equal(p.presetCommand("IGPF", "PETR4", []), "PETR4 CHART 15MIN 5D CANDLE FIBPIV");
  assert.equal(p.presetCommand("PTPS", "PETR4", []), "PETR4 CHART DAILY 6M CANDLE PSAR");
});

ok("the user's bar, range, style and study win", () => {
  assert.equal(p.presetCommand("IPTS", "PETR4", ["1MIN", "1D", "LINE"]), "PETR4 CHART PSAR 1MIN 1D LINE");
  assert.equal(p.presetCommand("ITAS", "PETR4", ["1Y"]), "PETR4 CHART DAILY CANDLE STOCH 1Y");
  assert.equal(p.presetCommand("WLPR", "PETR4", ["5MIN"]), "PETR4 CHART 5D CANDLE WILLR 5MIN");
  assert.equal(p.presetCommand("WLPR", "PETR4", ["3D"]), "PETR4 CHART CANDLE WILLR 3D");
  assert.equal(p.presetCommand("ITAS", "PETR4", ["DAILY"]), "PETR4 CHART 1Y CANDLE STOCH DAILY");
  assert.equal(p.presetCommand("IPTS", "PETR4", ["PSAR"]), "PETR4 CHART 5MIN 5D CANDLE PSAR");
});

ok("saved defaults become P: tails that the chart reads back", () => {
  defs.saveDefaults("STOCHRSI", { rsiN: 9, n: 14, k: 3, d: 999 });
  assert.deepEqual(defs.savedDefaults("STOCHRSI"), { rsiN: 9, d: 100 });
  const [tail] = defs.paramTail("STOCHRSI");
  assert.equal(tail, "P:STOCHRSI;RSIN=9;D=100");
  const entry = reg.studyById("STOCHRSI")!;
  const keys = entry.params.map((x) => x.key);
  const back = reg.studyParams(entry, chart.matchKeys(chart.studyGiven([tail], "STOCHRSI"), keys));
  assert.equal(back.rsiN, 9);
  assert.equal(back.d, 100);
  defs.saveDefaults("STOCH", { k: 5 });
  assert.equal(p.presetCommand("ITAS", "PETR4", []), "PETR4 CHART 5MIN 5D CANDLE STOCH P:STOCH;K=5");
  assert.equal(p.presetCommand("ITAS", "PETR4", ["P:STOCH;K=21"]), "PETR4 CHART 5MIN 5D CANDLE STOCH P:STOCH;K=21");
  defs.saveDefaults("STOCH", null);
  assert.deepEqual(defs.paramTail("STOCH"), []);
});

ok("GEDU explains every study of the registry, in both languages", () => {
  assert.deepEqual(Object.keys(core.GUIDES).sort(), reg.STUDIES.map((s) => s.id).sort());
  for (const [id, g] of Object.entries(core.GUIDES)) for (const x of [...g.what, ...g.read]) assert.ok(x.length > 20, id);
});

ok("the demo series is fixed and well formed", () => {
  const a = core.demoBars(), b = core.demoBars();
  assert.deepEqual(a, b);
  assert.equal(a.length, 260);
  for (const x of a) assert.ok(x.high >= Math.max(x.open, x.close) && x.low <= Math.min(x.open, x.close) && x.low > 0 && x.volume! > 0);
});

ok("every computed study has mini-chart lines with values on the demo series", () => {
  const bars = core.demoBars();
  for (const s of reg.STUDIES) {
    const lines = core.miniLines(s, bars, reg.studyParams(s));
    if (s.id === "VAP" || s.id === "GARCH") { assert.equal(lines, null); continue; }
    assert.ok(lines && lines.length, s.id);
    for (const l of lines) {
      assert.equal(l.values.length, bars.length, `${s.id} ${l.key}`);
      assert.ok(l.values.some((v) => v != null && Number.isFinite(v)), `${s.id} ${l.key}`);
    }
  }
});

ok("Ichimoku's cloud is shifted 26 ahead and chikou 26 back", () => {
  const bars = core.demoBars();
  const s = reg.studyById("ICHI")!;
  const lines = Object.fromEntries(core.miniLines(s, bars, reg.studyParams(s))!.map((l) => [l.key, l.values]));
  assert.equal(lines.senkouA[26 + 24], null);
  assert.equal(lines.senkouA[60], (lines.tenkan[34]! + lines.kijun[34]!) / 2);
  assert.equal(lines.chikou[0], bars[26].close);
  assert.equal(lines.chikou[bars.length - 1], null);
});

if (failed) process.exit(1);
