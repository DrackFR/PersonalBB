// Yahoo-style symbols on the command line open with no ".YF" typed (SAP.DE, 7203.T, EURUSD=X; indices: ^N225 YF); PETR4.SA goes
// to the native B3 ticker; headers read like the terminal's ("SAP.DE Equity", "^N225 Index"). Run: pnpm test.
import assert from "node:assert/strict";

const { withMarket, secLabel, looksLikeTicker, yahooId } = await import("../src/command.ts");

const cases: [string, string | undefined, string, number, string][] = [
  ["SAP.DE", undefined, "SAP.DE.YF", 0, "SAP.DE Equity"],
  ["7203.T", undefined, "7203.T.YF", 0, "7203.T Equity"],
  ["HSBA.L", undefined, "HSBA.L.YF", 0, "HSBA.L Equity"],
  ["^N225", "YF", "IDX_N225.YF", 1, "^N225 Index"],          // indices need YF: bare ^ stays on brapi
  ["EURUSD=X", undefined, "EURUSD_X.YF", 0, "EURUSD=X Curncy"],
  ["ES=F", undefined, "ES_F.YF", 0, "ES=F Comdty"],
  ["SAP.DE", "YF", "SAP.DE.YF", 1, "SAP.DE Equity"],      // the explicit word still works
  ["IDX_N225.YF", undefined, "IDX_N225.YF", 0, "^N225 Index"],
  ["PETR4.SA", undefined, "PETR4", 0, "PETR4 BZ Equity"],  // B3 keeps its native source
  ["TAEE11.SA", undefined, "TAEE11", 0, "TAEE11 BZ Equity"],
  ["PETR4", undefined, "PETR4", 0, "PETR4 BZ Equity"],
  ["AAPL", "US", "AAPL.US", 1, "AAPL US Equity"],
  ["BTC-USD", undefined, "BTC-USD.CRYPTO", 0, "BTC-USD Crypto"],
  ["BRENT.CMD", undefined, "BRENT.CMD", 0, "BRENT Comdty"],
];
for (const [typed, next, id, used, label] of cases) {
  if (!typed.startsWith("^")) assert.ok(looksLikeTicker(typed), `${typed} looks like a ticker`);  // ^… never did
  assert.deepEqual(withMarket(typed, next), [id, used], `${typed} ${next ?? ""}`);
  assert.equal(secLabel(id), label);
}
// Not Yahoo: unknown suffixes, macro qualifiers, spaces.
for (const s of ["^BVSP", "^N225", "BRK.B", "OIL.CMD", "CDI.IDX", "USDBRL.FX", "SAP DE", "PETR4"]) assert.equal(yahooId(s), undefined, s);
console.log(`ok - ${cases.length} Yahoo/B3 command-line cases`);
