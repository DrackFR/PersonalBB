// Function codes that are also tickers (OIL, ICE, BOE…): as on the terminal, the bare word is the function, and the
// word followed by a market or a yellow key ("OIL US", "OIL US DES", "OIL EQUITY") is the security. Run: pnpm test.
import assert from "node:assert/strict";

const { parse, register, TICKER_MNEMONICS, yellowKeyed } = await import("../src/command.ts");

const noop = () => {};
register({ name: "DESC", title: ["Descrição", "Description"], needsSecurity: true, aliases: ["DES"], render: noop } as never);
register({ name: "NRGP", title: ["Energia", "Energy"], needsSecurity: false, aliases: ["OIL", "COAL"], render: noop } as never);
register({ name: "ELXN", title: ["Eletricidade", "Electricity"], needsSecurity: false, tails: ["US", "EU"], aliases: ["ICE", "VOLT"], render: noop } as never);
register({ name: "BOE", title: ["Banco da Inglaterra", "Bank of England"], needsSecurity: false, render: noop } as never);

const fnOf = (s: string) => { const p = parse(s); assert.equal(p.kind, "fn", `${s}: ${JSON.stringify(p)}`); return (p as { ctx: { fn: string; security?: string; tails: string[] } }).ctx; };

for (const code of ["OIL", "ICE", "BOE"]) {
  assert.ok(TICKER_MNEMONICS.has(code));
  assert.notEqual(fnOf(code).security, `${code}.US`, `${code} alone is the function`);
}
assert.equal(fnOf("OIL").fn, "NRGP");
assert.equal(fnOf("BOE").fn, "BOE");
assert.equal(fnOf("ICE").fn, "ELXN");

// market or yellow key after the code: the security
for (const [typed, fn] of [["OIL US", "DESC"], ["OIL US DES", "DESC"], ["OIL US EQUITY", "DESC"], ["OIL EQUITY", "DESC"],
                           ["ICE US", "DESC"], ["BOE US DESC", "DESC"]] as const) {
  const ctx = fnOf(typed);
  assert.equal(ctx.fn, fn, typed);
  assert.equal(ctx.security, `${typed.split(" ")[0]}.US`, typed);
}
// a function with a market tail keeps it when its own name is typed
assert.deepEqual(fnOf("ELXN US").tails, ["US"]);
assert.equal(fnOf("ELXN US").fn, "ELXN");

assert.ok(yellowKeyed("OIL", "US") && yellowKeyed("OIL", "EQUITY") && !yellowKeyed("OIL") && !yellowKeyed("OIL", "WTI") && !yellowKeyed("CHART", "US"));
console.log("ok - ticker-like function codes: bare word = function, with market/yellow key = security");
