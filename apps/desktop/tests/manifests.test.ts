// C12: a SNAP carries exactly the manifest(s) the panel declared with View.setExport(fn, { manifests }) — the answer(s)
// its exported table comes from (docs/manifests.md). apiContract records nothing. Run: pnpm test.
import assert from "node:assert/strict";

const g = globalThis as any;
g.window = globalThis;
g.location = new URL("http://127.0.0.1:1420/");
console.warn = () => {};  // the fake worker answers every tag with the same contract
/** The worker: answers each GET with a contracted body whose manifest names the path. */
globalThis.fetch = (async (url: string) => {
  const u = new URL(String(url), "http://127.0.0.1:18100");  // API_BASE may be relative
  const manifest = u.pathname.startsWith("/api/recipe") ? { schema: "personalbb.manifest-recipe/1" }
    : { schema: "personalbb.manifest/1", flow: u.pathname.split("/")[2], fingerprint: `${u.pathname}${u.search}`,
        params: { path: u.pathname, query: Object.fromEntries(u.searchParams) } };
  return new Response(JSON.stringify({ contract: "prices.v1", manifest }), { status: 200 });
}) as typeof fetch;
const api = await import("../src/api.ts");
const { apiContract, exportManifests } = api;

/** What panels.ts does: setExport(fn, opts) keeps exportManifests(opts); SNAP sends them. */
class Panel {
  sent: unknown[] = [];
  setExport(_fn: () => unknown, o?: { manifests?: unknown[] }) { this.sent = exportManifests(o); }
}
const fps = (p: Panel) => p.sent.map((m: any) => m.fingerprint);

let n = 0;
const ok = async (name: string, f: () => Promise<void>) => { await f(); n++; console.log("ok -", name); };

await ok("apiContract returns the body with its manifest and records nothing", async () => {
  const s = new AbortController().signal;
  const d: any = await apiContract("prices.v1", "/api/prices/PETR4", { signal: s });
  assert.equal(d.manifest.fingerprint, "/api/prices/PETR4");
  assert.equal((api as any).manifestOf, undefined);
  assert.equal((api as any).noteManifest, undefined);
});

await ok("PORT: two answers on one signal, the table exports the ledger manifest only", async () => {
  const s = new AbortController().signal, port = new Panel();
  const d: any = await apiContract("ledger.v1", "/api/ledger", { signal: s });
  const p: any = await apiContract("perf.v1", "/api/perf?period=ALL", { signal: s });  // one cell of the panel
  port.setExport(() => [], { manifests: [d.manifest] });
  assert.ok(p.manifest);
  assert.deepEqual(fps(port), ["/api/ledger"]);
});

await ok("FIN BS: BPA and BPP both exported, both manifests sent", async () => {
  const s = new AbortController().signal, fin = new Panel();
  const [a, b]: any[] = await Promise.all([apiContract("fin.v1", "/api/fin/PETR4?stmt=BPA", { signal: s }),
                                           apiContract("fin.v1", "/api/fin/PETR4?stmt=BPP", { signal: s })]);
  fin.setExport(() => [], { manifests: [a.manifest, b.manifest] });
  assert.deepEqual(fps(fin), ["/api/fin/PETR4?stmt=BPA", "/api/fin/PETR4?stmt=BPP"]);
});

await ok("two CHART PETR4 panels keep their own manifests (main series only, not the comparison)", async () => {
  const c1 = new Panel(), c10 = new Panel();
  for (const [panel, years] of [[c1, 1], [c10, 10]] as const) {
    const s = new AbortController().signal;
    const [d, dv]: any[] = await Promise.all([apiContract("prices.v1", `/api/prices/PETR4?years=${years}`, { signal: s }),
                                              apiContract("prices.v1", `/api/prices/%5EBVSP?years=${years}`, { signal: s })]);
    assert.ok(dv.manifest);
    panel.setExport(() => [], { manifests: [d.manifest] });
  }
  assert.deepEqual(fps(c1), ["/api/prices/PETR4?years=1"]);
  assert.deepEqual(fps(c10), ["/api/prices/PETR4?years=10"]);
});

await ok("WACC: the exporter is set with the render, so the newest render's manifest replaces the older one", async () => {
  const s = new AbortController().signal, wacc = new Panel();
  const older: any = apiContract("wacc.v1", "/api/wacc/PETR4?kd=0.1", { signal: s });
  const newer: any = await apiContract("wacc.v1", "/api/wacc/PETR4?kd=0.2", { signal: s });
  wacc.setExport(() => [], { manifests: [newer.manifest] });  // renderWacc(newer)
  assert.deepEqual(fps(wacc), ["/api/wacc/PETR4?kd=0.2"]);
  wacc.setExport(() => [], { manifests: [(await older).manifest] });  // an older answer rendered later pairs with itself
  assert.deepEqual(fps(wacc), ["/api/wacc/PETR4?kd=0.1"]);
});

await ok("none declared, a recipe or a missing manifest: nothing sent (the snapshot says complete=false)", async () => {
  const p = new Panel();
  p.setExport(() => []);
  assert.deepEqual(p.sent, []);
  const r: any = await apiContract("risk.v1", "/api/recipe/X", { signal: new AbortController().signal });
  p.setExport(() => [], { manifests: [r.manifest, undefined, null] });
  assert.deepEqual(p.sent, []);
});

console.log(`${n} manifest tests passed`);
