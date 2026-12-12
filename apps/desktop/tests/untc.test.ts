// UNTC: energy unit conversion (functions/untc-core.ts). Run: node --experimental-strip-types tests/untc.test.ts
import assert from "node:assert/strict";
import { convert, convertPrice, densityFromApi, digitsFor, PRODUCTS, UNITS } from "../src/functions/untc-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const u = (id: string) => UNITS.find((x) => x.id === id)!;
const p = (id: string) => PRODUCTS.find((x) => x.id === id)!;
const close = (a: number | null, b: number, tol = 1e-6) => assert.ok(a != null && Math.abs(a / b - 1) < tol, `${a} != ${b}`);

ok("same kind needs no product factor", () => {
  close(convert(1, u("bbl"), u("gal"), p("coal")), 42);
  close(convert(1, u("MWh"), u("GJ"), p("coal")), 3.6);
  close(convert(1, u("MMBtu"), u("therm"), p("coal")), 10);
  close(convert(1, u("st"), u("lb"), p("coal")), 2000);
});

ok("volume, mass and energy meet through density and heating value", () => {
  close(convert(1000, u("bbl"), u("t"), p("diesel")), 1000 * 0.158987294928 * 0.84);
  close(convert(1, u("t"), u("GJ"), p("diesel")), 43);
  close(convert(1, u("GJ"), u("bbl"), p("diesel")), 1 / 43 / 0.84 / 0.158987294928);
});

ok("no density means no volume, never zero", () => {
  assert.equal(convert(1, u("t"), u("m3"), p("coal")), null);
  close(convert(1, u("t"), u("MWh"), p("coal")), 25.8 / 3.6);
});

ok("stocks and flows do not mix; flows convert per year", () => {
  assert.equal(convert(1, u("bbl"), u("bbl/d"), p("crude")), null);
  close(convert(1, u("mb/d"), u("bbl/d"), p("crude")), 1e6);
  close(convert(1, u("t/d"), u("t/yr"), p("lng")), 365);
  close(convert(1, u("bcm/yr"), u("MMm3/d"), p("gas")), 1000 / 365);
});

ok("a price per unit is converted the other way round", () => {
  close(convertPrice(10, u("MMBtu"), u("MWh"), p("gas")), 10 * 3.6 / 1.05505585262);
  close(convertPrice(2, u("gal"), u("bbl"), p("gasoline")), 84);
  assert.equal(convertPrice(1, u("t"), u("bbl"), p("coal")), null);
});

ok("crude density from API gravity", () => {
  close(densityFromApi(10)!, 0.999016, 1e-9);
  close(densityFromApi(33)!, (141.5 / 164.5) * 0.999016, 1e-12);
  assert.equal(densityFromApi(0), null);
  assert.equal(densityFromApi(NaN), null);
  assert.equal(digitsFor(12345), 0);
  assert.equal(digitsFor(2.5), 3);
  assert.ok(digitsFor(0.000159) >= 6);
});

console.log(`${n} passed`);
