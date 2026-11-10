// REG command parsing round trip (src/reg-logic.ts). Run: node --experimental-strip-types --no-warnings tests/reg.test.ts
import assert from "node:assert/strict";
import { ID_RE, parseReg, pDecimals, splitTop, toTails } from "../src/reg-logic.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const toks = (s: string) => s.split(/\s+/).filter(Boolean);

ok("basic form", () => {
  const s = parseReg(toks("SGS:433 ON SGS:4390,PETR4 M"));
  assert.deepEqual([s.y, s.x, s.freq], ["SGS:433", ["SGS:4390", "PETR4"], "M"]);
});

ok("per-variable TR list survives the round trip", () => {
  const s = parseReg(toks("SGS:433 ON PETR4 TR=LEVEL,RET FREQ=M"));
  assert.equal(s.tr, "LEVEL,RET");
  const again = parseReg(toTails(s));
  assert.equal(again.tr, "LEVEL,RET");
  assert.deepEqual(toTails(again), toTails(s));
});

ok("single TR, HAC lags, bg, years, AR1, roll, noconst round trip", () => {
  const s = parseReg(toks("PETR4 ON ^BVSP,USDBRL=X DIFF W 5Y HAC6 BG=8 AR1 ROLL52 NOCONST"));
  assert.deepEqual([s.tr, s.freq, s.years, s.cov, s.lags, s.bg, s.method, s.roll, s.noconst], ["DIFF", "W", "5", "HAC", "6", "8", "GLSAR", "52", true]);
  assert.deepEqual(s.x, ["^BVSP", "USDBRL=X"]);
  const again = parseReg(toTails(s));
  assert.deepEqual(again, s);
});

ok("lags and bg without HAC are kept as keywords", () => {
  const s = parseReg(toks("A ON B COV=HC3 LAGS=4 BG=6"));
  assert.deepEqual([s.cov, s.lags, s.bg], ["HC3", "4", "6"]);
  assert.deepEqual(parseReg(toTails(s)), s);
});

ok("CALC expression with commas inside parentheses stays whole", () => {
  assert.deepEqual(splitTop("ACC(SGS:433,12),PETR4"), ["ACC(SGS:433,12)", "PETR4"]);
  assert.deepEqual(parseReg(["SGS:432", "ON", "ACC(SGS:433,12),PETR4"]).x, ["ACC(SGS:433,12)", "PETR4"]);
});

ok("id forms", () => {
  for (const id of ["USDBRL=X", "^BVSP", "IDX_BVSP.YF", "SGS:433", "BRK-B", "PETR4"]) assert.ok(ID_RE.test(id), id);
  for (const ex of ["SGS:433-SGS:432", "ACC(SGS:433,12)", "PETR4 - VALE3"]) assert.ok(!ID_RE.test(ex), ex);
});

ok("p-value digits: 4 significant", () => {
  assert.equal(pDecimals(0.5), 4);      // 0.5000
  assert.equal(pDecimals(0.0234), 5);   // 0.02340
  assert.equal(pDecimals(0.00031), 7);  // 0.0003100
  assert.equal(pDecimals(1), 3);
});

console.log(`${n} passed`);
