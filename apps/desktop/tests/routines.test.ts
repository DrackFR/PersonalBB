// RTN runner (src/routinerun.ts): command checks against the registry, step execution with fake panels, EXPORT
// references, WAIT, stop, timeouts and the history payload. The grammar itself is the worker's (test_routines.py).
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/routines.test.ts
import assert from "node:assert/strict";

const { register } = await import("../src/command.ts");
const { BLOCKED, cardRunRefusal, checkSteps, cleanLabel, historySteps, listRefs, runRoutineWith, validate } = await import("../src/routinerun.ts");
type StepState = import("../src/routinerun.ts").StepState;
type RunDeps = import("../src/routinerun.ts").RunDeps;

const noop = () => {};
for (const [name, needsSecurity] of [["FA", true], ["DES", true], ["GP", true], ["CALC", false], ["SERIES", false], ["RTN", false], ["ASK", false], ["NOEXP", false]] as const) {
  register({ name, title: [name, name], usage: name, help: [name, name], needsSecurity, render: noop });
}

let n = 0;
const ok = async (name: string, f: () => void | Promise<void>) => { await f(); n++; console.log("ok -", name); };

let seq = 0;
const cmd = (text: string, line: number, loop = ""): StepState => ({ n: ++seq, line, kind: "cmd", src: text, text, loop, status: "pending" });
const exp = (ref: string, name: string, line: number): StepState => ({ n: ++seq, line, kind: "export", src: "", text: `EXPORT ${ref} CSV ${name}`, loop: "", ref, format: "CSV", name, status: "pending" });
const wait = (seconds: number, line: number): StepState => ({ n: ++seq, line, kind: "wait", src: "", text: `WAIT ${seconds}`, loop: "", seconds, status: "pending" });

interface Fake extends RunDeps {
  rendered: string[]; downloads: { name: string; meta: string[]; rows: number }[]; slept: number[];
  started: unknown[]; finished: { id: number; payload: any }[];
}
function fake(steps: StepState[], opts: { fail?: Set<string>; hang?: Set<string>; noExport?: Set<string>; startFails?: boolean; onRender?: (text: string) => void } = {}): Fake {
  let clock = 1000;
  const f: Fake = {
    rendered: [], downloads: [], slept: [], started: [], finished: [],
    check: async () => ({ ok: true, errors: [], steps: steps.map(({ status: _s, ctx: _c, ...rest }) => rest), lists: [] }),
    lists: () => ({}),
    render: (step, ctx, signal) => {
      f.rendered.push(step.text);
      opts.onRender?.(step.text);
      clock += 10;
      if (opts.hang?.has(step.text)) {
        return new Promise((_, reject) => signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" }))));
      }
      if (opts.fail?.has(step.text)) return Promise.resolve({ error: `falhou ${step.text}` });
      const exporter = opts.noExport?.has(step.text) ? null : () => ({ name: ctx.fn, header: ["a"], rows: [[step.text]] });
      return Promise.resolve({ exporter });
    },
    download: (data, meta) => { f.downloads.push({ name: data.name, meta, rows: data.rows.length }); },
    start: async (info) => {
      if (opts.startFails) throw new Error("offline");
      f.started.push(info);
      return 42;
    },
    finish: async (id, payload) => { f.finished.push({ id, payload }); },
    sleep: async (ms, signal) => {
      if (signal.aborted) throw Object.assign(new Error("aborted"), { name: "AbortError" });
      f.slept.push(ms);
    },
    now: () => clock,
  };
  return f;
}

await ok("listRefs reads @lists only from FOREACH items (ERN @LIST keeps its own '@')", () => {
  assert.deepEqual(listRefs("ERN @IGNORED\nFOREACH T IN (@a, B, @Bancos)\n$T\nEND\n  para $X em @c\nFIM"), ["A", "BANCOS", "C"]);
});

await ok("checkSteps: registry, shell words, settings, blocked functions, securities, EXPORT refs", () => {
  const steps = [cmd("PETR4 FA", 1), cmd("FA", 2), cmd("LAYOUT 2X2", 3), cmd(":lang en", 4), cmd("RTN RUN X", 5),
                 cmd("ASK hello", 6), cmd("ZZZZ9 QQQ", 7), exp("GP", "x", 8), exp("FA", "y", 9), cmd("CALC 1+1", 10)];
  const errs = checkSteps(steps);
  assert.deepEqual(errs.map((e) => e.line), [2, 3, 4, 5, 6, 7, 8]);
  assert.ok(errs[0].message.includes("PETR4 FA"));
  assert.ok(errs[3].message.includes("RTN"));
  assert.equal(steps[0].ctx?.security, "PETR4");
  assert.equal(steps[9].ctx?.fn, "CALC");
  assert.ok(BLOCKED.has("SEAR"));
});

await ok("validate merges worker errors and registry errors; a valid routine keeps its steps", async () => {
  const bad = await validate({ check: async () => ({ ok: false, errors: [{ line: 3, message: "x / x" }], steps: [], lists: [] }), lists: () => ({}) }, "X");
  assert.equal(bad.ok, false);
  assert.deepEqual(bad.errors, [{ line: 3, message: "x / x" }]);
  let sentLists: Record<string, string[]> = {};
  const good = await validate({ check: async (_s, _a, ls) => { sentLists = ls; return { ok: true, errors: [], steps: [cmd("PETR4 FA", 1)], lists: ["W1"] }; },
                                lists: (names) => Object.fromEntries(names.map((x) => [x, ["PETR4"]])) }, "FOREACH T IN (@w1)\n$T FA\nEND");
  assert.equal(good.ok, true);
  assert.deepEqual(sentLists, { W1: ["PETR4"] });
  assert.equal(good.steps[0].status, "pending");
  const unknown = await validate({ check: async () => ({ ok: true, errors: [], steps: [cmd("NOPE1 XYZ", 4)], lists: [] }), lists: () => ({}) }, "");
  assert.equal(unknown.ok, false);
  assert.equal(unknown.errors[0].line, 4);
  assert.deepEqual(unknown.steps, []);
});

await ok("a run renders in order, exports by LAST / L<n> / function, waits and records the history", async () => {
  const steps = [cmd("PETR4 FA", 2, "T=PETR4"), cmd("PETR4 GP", 3), exp("LAST", "gp", 4), exp("L2", "fa", 5), exp("FA", "fa2", 6), wait(1.5, 7), cmd("CALC 1+1", 8)];
  const f = fake(steps);
  const updates: string[] = [];
  const res = await runRoutineWith({ ...f, onUpdate: (_s, st) => updates.push(st) }, { routineId: 7, name: "Fech", script: "…", args: ["A"] });
  assert.equal(res.status, "ok");
  assert.equal(res.runId, 42);
  assert.deepEqual(f.rendered, ["PETR4 FA", "PETR4 GP", "CALC 1+1"]);
  assert.deepEqual(f.downloads.map((d) => d.name), ["gp", "fa", "fa2"]);
  assert.ok(f.downloads[0].meta[0].includes("Fech"));
  assert.deepEqual(f.slept, [1500]);
  assert.deepEqual(res.exports, ["gp.csv", "fa.csv", "fa2.csv"]);
  assert.deepEqual(f.started, [{ routineId: 7, name: "Fech", script: "…", args: ["A"], total: 7 }]);
  const fin = f.finished[0];
  assert.equal(fin.id, 42);
  assert.equal(fin.payload.status, "ok");
  assert.deepEqual(Object.keys(fin.payload.steps[0]).sort(), ["error", "file", "kind", "line", "loop", "ms", "n", "status", "text"]);
  assert.equal(fin.payload.steps[0].loop, "T=PETR4");
  assert.equal(fin.payload.steps[2].file, "gp.csv");
  assert.ok(fin.payload.steps.every((s: any) => s.status === "ok" && typeof s.ms === "number"));
  assert.equal(updates.at(-1), "ok");
  assert.ok(updates.includes("running"));
});

await ok("a failed command is reported and the run goes on; exports of it fail; stopOnError stops", async () => {
  const mk = () => [cmd("PETR4 FA", 1), exp("LAST", "a", 2), cmd("NOEXP", 3), exp("NOEXP", "b", 4), cmd("CALC 2", 5)];
  const f = fake(mk(), { fail: new Set(["PETR4 FA"]), noExport: new Set(["NOEXP"]) });
  const res = await runRoutineWith(f, { script: "", name: "r" });
  assert.equal(res.status, "error");
  assert.deepEqual(res.steps.map((s) => s.status), ["error", "error", "ok", "error", "ok"]);
  assert.match(res.steps[0].error!, /falhou/);
  assert.match(res.steps[1].error!, /failed: nothing to export/);
  assert.match(res.steps[3].error!, /no CSV export/);
  assert.equal(f.finished[0].payload.status, "error");
  const g = fake(mk(), { fail: new Set(["PETR4 FA"]) });
  const res2 = await runRoutineWith(g, { script: "", stopOnError: true });
  assert.deepEqual(res2.steps.map((s) => s.status), ["error", "skipped", "skipped", "skipped", "skipped"]);
  assert.deepEqual(g.rendered, ["PETR4 FA"]);
});

await ok("Stop aborts the running command and marks the rest stopped", async () => {
  const ctl = new AbortController();
  const steps = [cmd("PETR4 FA", 1), cmd("PETR4 GP", 2), cmd("CALC 3", 3)];
  const f = fake(steps, { hang: new Set(["PETR4 GP"]), onRender: (x) => { if (x === "PETR4 GP") setTimeout(() => ctl.abort(), 5); } });
  const res = await runRoutineWith(f, { script: "", signal: ctl.signal });
  assert.equal(res.status, "stopped");
  assert.deepEqual(res.steps.map((s) => s.status), ["ok", "stopped", "stopped"]);
  assert.deepEqual(f.rendered, ["PETR4 FA", "PETR4 GP"]);
  assert.equal(f.finished[0].payload.status, "stopped");
});

await ok("a command that never loads times out (per-step cap) and the next one runs", async () => {
  const f = fake([cmd("PETR4 FA", 1), cmd("CALC 1", 2)], { hang: new Set(["PETR4 FA"]) });
  const res = await runRoutineWith(f, { script: "", stepTimeoutMs: 20 });
  assert.deepEqual(res.steps.map((s) => s.status), ["error", "ok"]);
  assert.match(res.steps[0].error!, /timed out/);
});

await ok("history unavailable: the run still happens, runId null, no finish call", async () => {
  const f = fake([cmd("CALC 1", 1)], { startFails: true });
  const res = await runRoutineWith(f, { script: "" });
  assert.equal(res.status, "ok");
  assert.equal(res.runId, null);
  assert.equal(f.finished.length, 0);
});

await ok("an invalid routine never starts a run", async () => {
  const f = fake([cmd("LAYOUT 2X2", 1)]);
  const res = await runRoutineWith(f, { script: "" });
  assert.equal(res.status, "invalid");
  assert.equal(res.errors[0].line, 1);
  assert.equal(f.started.length, 0);
  assert.deepEqual(f.rendered, []);
});

await ok("a W list named through a variable or an argument is sent on a second check (review)", async () => {
  const calls: Record<string, string[]>[] = [];
  const deps = {
    check: async (_s: string, _a: string[], ls: Record<string, string[]>) => {
      calls.push(ls);
      return ls.PRINCIPAL ? { ok: true, errors: [], steps: [cmd("PETR4 FA", 2)], lists: [] }
        : { ok: false, errors: [{ line: 1, message: "lista @PRINCIPAL não existe no W / W list @PRINCIPAL not found" }], steps: [], lists: [], missing_lists: ["PRINCIPAL"] };
    },
    lists: (names: string[]) => Object.fromEntries(names.filter((x) => x === "PRINCIPAL").map((x) => [x, ["PETR4"]])),
  };
  const res = await validate(deps, "FOREACH $T IN ($ARGV[0])\n$T FA\nEND", ["@PRINCIPAL"]);
  assert.equal(res.ok, true);
  assert.deepEqual(calls, [{}, { PRINCIPAL: ["PETR4"] }]);
  // a list the W does not have: no second call, the worker's error stays
  calls.length = 0;
  const miss = await validate({ ...deps, lists: () => ({}) }, "x", ["@NOPE"]);
  assert.equal(miss.ok, false);
  assert.equal(calls.length, 1);
});

await ok("an output card opens panels only on a click, never during a run, never a blocked command (review)", () => {
  assert.match(cardRunRefusal("PETR4 DES", true, true)!, /while the routine runs/);
  assert.match(cardRunRefusal("PETR4 DES", false, false)!, /only on a click/);
  assert.match(cardRunRefusal(":lang en", false, true)!, /settings/);
  assert.match(cardRunRefusal("LAYOUT 2X2", false, true)!, /windows/);
  assert.match(cardRunRefusal("RTN RUN X", false, true)!, /RTN/);
  assert.equal(cardRunRefusal("PETR4 DES", false, true), null);
});

await ok("a script name cannot inject CSV rows; the W4-3 hook refuses an unrecorded run (review)", async () => {
  assert.equal(cleanLabel("a\r\n=HYPERLINK(\"x\") b"), "a =HYPERLINK(\"x\") b");
  assert.equal(cleanLabel("x".repeat(100)).length, 60);
  const f = fake([cmd("PETR4 FA", 1), exp("LAST", "fa", 2)]);
  await runRoutineWith(f, { script: "", name: "r\n1,2,3\r\n=CMD()" });
  assert.ok(f.downloads[0].meta.every((m) => !/[\r\n]/.test(m)));
  assert.equal(f.downloads[0].meta[0], "PersonalBB RTN r 1,2,3 =CMD()");
  assert.equal((f.started[0] as { name: string }).name, "r 1,2,3 =CMD()");
  const g = fake([cmd("CALC 1", 1)], { startFails: true });
  const res = await runRoutineWith(g, { script: "", requireHistory: true });
  assert.equal(res.status, "invalid");
  assert.deepEqual(g.rendered, []);
  assert.match(res.errors[0].message, /offline/);
  const h = fake([cmd("CALC 1", 1)], { startFails: true });
  const res2 = await runRoutineWith(h, { script: "" });
  assert.equal(res2.status, "ok");
  assert.equal(res2.historyError, "offline");
});

await ok("historySteps keeps only the stored fields", () => {
  const s = { ...cmd("PETR4 FA", 1), status: "ok" as const, ms: 5, ctx: { fn: "FA", tails: [] } };
  assert.deepEqual(historySteps([s]), [{ n: s.n, line: 1, kind: "cmd", text: "PETR4 FA", status: "ok", ms: 5, loop: null, error: null, file: null }]);
});

console.log(`${n} passed`);
