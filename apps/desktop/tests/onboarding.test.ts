// Goal-first onboarding (src/onboarding-logic.ts): the 3-step state machine, per-goal connector filtering, the keyless
// path, the DEMO3 (FIXTURE) labelling, starter workspaces against the real built-ins, and the telemetry mapping through
// the real aitrace.ts whitelist (fetch mocked, nothing is sent).
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/onboarding.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  AI_CONNECTOR_ID, CONNECTORS, DEMO_COMMAND, DEMO_LABEL, GOALS, GOAL_DEFS, PUBLIC_SOURCES, aiConnector, aiNote, complete, connectorsForGoal,
  continueWithoutKeys, continueWithoutKeysLabel, dataBadge, dismiss, emitOnboardingTrace, initialState, isGoal, markKeySaved, nextStep,
  pick, prevStep, publicModeNote, publicSourcesForGoal, recommendedStarter, selectGoal, skip, startersForGoal, toTraceEvent, traceOf,
  type OnboardingGoal, type OnboardingState,
} from "../src/onboarding-logic.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("starts open at step 1 with no goal and public mode", () => {
  assert.deepEqual(initialState(), { step: 1, goal: null, mode: "public", status: "open", action: "start", choice: null });
  assert.deepEqual(GOALS, ["company", "market", "portfolio"]);
  assert.ok(isGoal("market") && !isGoal("crypto") && !isGoal(null));
});

ok("goal titles are the bilingual names", () => {
  assert.equal(pick(GOAL_DEFS.company.title, "pt"), "Analisar uma empresa");
  assert.equal(pick(GOAL_DEFS.company.title, "en"), "Research a company");
  assert.equal(pick(GOAL_DEFS.market.title, "pt"), "Acompanhar mercado e macro");
  assert.equal(pick(GOAL_DEFS.market.title, "en"), "Follow market & macro");
  assert.equal(pick(GOAL_DEFS.portfolio.title, "pt"), "Organizar carteira e teses");
  assert.equal(pick(GOAL_DEFS.portfolio.title, "en"), "Portfolio & theses");
});

ok("selecting a goal on step 1 moves to step 2 for every goal", () => {
  for (const g of GOALS) {
    const s = selectGoal(initialState(), g);
    assert.equal(s.goal, g);
    assert.equal(s.step, 2);
    assert.equal(s.action, "next");
    assert.equal(s.status, "open");
  }
  const s = initialState();
  assert.equal(selectGoal(s, "crypto" as OnboardingGoal), s, "unknown goal is ignored");
});

ok("selecting a goal elsewhere only changes the goal", () => {
  const s3 = nextStep(selectGoal(initialState(), "company"));
  assert.equal(s3.step, 3);
  const r = selectGoal(s3, "market");
  assert.equal(r.step, 3);
  assert.equal(r.goal, "market");
});

ok("step navigation: next needs a goal, stops at 3, back stops at 1", () => {
  const s = initialState();
  assert.equal(nextStep(s), s, "no goal: stays");
  assert.equal(prevStep(s), s, "step 1: stays");
  const g = selectGoal(s, "portfolio");
  const s3 = nextStep(g);
  assert.equal(s3.step, 3);
  assert.equal(s3.action, "next");
  assert.equal(nextStep(s3), s3, "step 3: stays");
  const b = prevStep(s3);
  assert.equal(b.step, 2);
  assert.equal(b.action, "back");
  assert.equal(prevStep(b).step, 1);
  assert.equal(prevStep(b).goal, "portfolio", "goal survives going back");
});

ok("optional connectors are filtered per goal and never include the AI one", () => {
  const ids = (g: OnboardingGoal) => connectorsForGoal(g).map((c) => c.id);
  assert.deepEqual(ids("company"), ["brapi", "edgar", "finnhub", "tiingo"]);
  assert.deepEqual(ids("market"), ["fred", "brapi", "coingecko"]);
  assert.deepEqual(ids("portfolio"), ["brapi", "tiingo", "coingecko"]);
  for (const g of GOALS) {
    assert.ok(!ids(g).includes(AI_CONNECTOR_ID), `${g}: AI is its own block`);
    assert.ok(ids(g).every((id) => id in CONNECTORS));
    assert.ok(!GOAL_DEFS[g].connectors.includes(AI_CONNECTOR_ID));
  }
  assert.ok(!ids("company").includes("fred") && !ids("market").includes("edgar"), "FRED is macro, EDGAR is company");
  assert.equal(aiConnector().id, "anthropic");
  assert.match(aiConnector().fns, /ASK/);
});

ok("EDGAR is an identity, not a key, and not listed as a keyless source", () => {
  assert.equal(CONNECTORS.edgar.kind, "identity");
  assert.match(pick(CONNECTORS.edgar.what, "en"), /Not a key/);
  for (const g of GOALS) assert.ok(!publicSourcesForGoal(g).some((s) => s.id === "edgar"));
  for (const id of ["brapi", "fred", "finnhub", "tiingo", "coingecko", "anthropic"]) assert.equal(CONNECTORS[id].kind, "key");
});

ok("keyless public sources exist per goal and need no key", () => {
  for (const g of GOALS) {
    const src = publicSourcesForGoal(g);
    assert.ok(src.length >= 2, g);
    for (const s of src) assert.ok(s.setup === "none" || s.setup === "manual-import");
  }
  assert.deepEqual(publicSourcesForGoal("company").map((s) => s.id), ["cvm", "b3"]);
  assert.ok(publicSourcesForGoal("market").some((s) => s.id === "bcb"));
  assert.equal(PUBLIC_SOURCES.b3.setup, "manual-import", "COTAHIST is imported by hand: not shown as instant");
});

ok("continueWithoutKeys jumps to step 3 in public mode, defaulting the goal", () => {
  const s = continueWithoutKeys(initialState());
  assert.equal(s.step, 3);
  assert.equal(s.goal, "company");
  assert.equal(s.mode, "public");
  assert.equal(s.status, "open");
  const m = continueWithoutKeys(selectGoal(initialState(), "market"));
  assert.equal(m.goal, "market", "keeps the chosen goal");
  assert.equal(m.step, 3);
  const done = complete(s, "demo");
  assert.equal(continueWithoutKeys(done), done, "closed: no-op");
});

ok("saving a key switches to keys mode; continueWithoutKeys resets to public", () => {
  const s = markKeySaved(selectGoal(initialState(), "company"));
  assert.equal(s.mode, "keys");
  assert.equal(markKeySaved(s), s);
  assert.equal(continueWithoutKeys(s).mode, "public");
});

ok("DEMO3 (FIXTURE) is labelled explicitly and never as a real quote", () => {
  assert.equal(DEMO_LABEL, "DEMO3 (FIXTURE)");
  assert.equal(DEMO_COMMAND, "DEMO3 CHART");
  for (const lang of ["pt", "en"] as const) {
    assert.ok(continueWithoutKeysLabel(lang).includes("DEMO3 (FIXTURE)"));
    assert.ok(publicModeNote(lang).includes("DEMO3 (FIXTURE)"));
    assert.ok(dataBadge("demo", lang).text.startsWith("DEMO3 (FIXTURE)"));
    assert.equal(dataBadge("demo", lang).tone, "warn");
    assert.ok(!dataBadge("public", lang).text.includes("DEMO3"));
  }
  assert.equal(continueWithoutKeysLabel("pt"), "Continuar sem chaves (modo público / DEMO3 (FIXTURE))");
  assert.equal(continueWithoutKeysLabel("en"), "Continue without keys (public / DEMO3 (FIXTURE))");
  assert.match(dataBadge("demo", "en").text, /synthetic, not real quotes/);
  assert.match(dataBadge("demo", "pt").text, /sintético, não são cotações reais/);
  assert.match(dataBadge("public", "en").text, /Real public data/);
  assert.equal(dataBadge("personal", "pt").tone, "info");
  for (const g of GOALS) {
    const list = startersForGoal(g);
    const demos = list.filter((s) => s.data === "demo");
    assert.equal(demos.length, 1, `${g}: exactly one demo`);
    assert.equal(list[list.length - 1], demos[0], "demo last");
    assert.ok(pick(demos[0].label!, "pt").includes(DEMO_LABEL) && pick(demos[0].label!, "en").includes(DEMO_LABEL));
    assert.ok(pick(demos[0].blurb, "en").includes("Not market quotes") && pick(demos[0].blurb, "pt").includes("Não são cotações de mercado"));
    assert.equal(demos[0].command, DEMO_COMMAND);
    assert.equal(demos[0].workspace, null);
    for (const s of list.filter((x) => x.data !== "demo")) {
      assert.ok(s.workspace && !s.command, "real starters open a workspace");
      assert.ok(!pick(s.blurb, "en").includes("DEMO3"), "real starters never mention the fixture");
    }
  }
});

ok("AI note says optional and off until enabled, in both languages", () => {
  assert.match(aiNote("en"), /optional.*off until you add a key/);
  assert.match(aiNote("pt"), /opcional.*desligada até você colocar uma chave/);
  assert.match(aiNote("en"), /ASK → Settings/);
});

ok("starters per goal: a real recommended one first, ids unique, keys are real built-in workspaces", () => {
  const panels = readFileSync(new URL("../src/panels.ts", import.meta.url), "utf8");
  const recipeKeys = [...panels.matchAll(/key: "(recipe:[a-z]+)"/g)].map((m) => m[1]);
  const builtIn = ["Main", "Sec Analysis", "Macro"].filter((k) => new RegExp(`(^|\\s)"?${k}"?: (P|\\[|\\{)|${k}: \\{ layout`, "m").test(panels));
  assert.deepEqual(builtIn, ["Main", "Sec Analysis", "Macro"], "built-in workspaces still exist in panels.ts");
  const valid = new Set([...recipeKeys, ...builtIn]);
  assert.ok(valid.has("recipe:company") && valid.has("recipe:portfolio") && valid.has("recipe:macro"));
  for (const g of GOALS) {
    const list = startersForGoal(g);
    assert.equal(new Set(list.map((s) => s.id)).size, list.length);
    assert.notEqual(list[0].data, "demo");
    assert.equal(recommendedStarter(g), list[0]);
    for (const s of list.filter((x) => x.data !== "demo")) assert.ok(valid.has(s.workspace!), `${g}: ${s.workspace} is a real workspace`);
  }
  assert.equal(recommendedStarter("company").workspace, "recipe:company");
  assert.equal(recommendedStarter("market").workspace, "recipe:macro");
  assert.equal(recommendedStarter("portfolio").workspace, "recipe:portfolio");
  assert.equal(recommendedStarter("portfolio").data, "personal", "portfolio recipe is the user's own data");
});

ok("complete picks a starter of the goal and ends with done", () => {
  const s = nextStep(selectGoal(initialState(), "market"));
  const d = complete(s, "recipe:macro");
  assert.equal(d.status, "done");
  assert.equal(d.action, "done");
  assert.deepEqual(d.choice, { id: "recipe:macro", workspace: "recipe:macro", command: null, demo: false });
  const demo = complete(s, "demo");
  assert.deepEqual(demo.choice, { id: "demo", workspace: null, command: "DEMO3 CHART", demo: true });
  assert.equal(complete(s, "recipe:portfolio"), s, "a workspace of another goal is refused");
  assert.equal(complete(s, "Nope"), s);
  assert.equal(complete(d, "demo"), d, "already closed");
  const direct = complete(initialState(), "recipe:company");
  assert.equal(direct.goal, "company", "no goal chosen: company");
  assert.equal(direct.status, "done");
});

ok("skip and dismiss close with their own action; closed states are inert", () => {
  const s = selectGoal(initialState(), "company");
  const k = skip(s), d = dismiss(s);
  assert.deepEqual([k.status, k.action, d.status, d.action], ["dismissed", "skip", "dismissed", "dismissed"]);
  assert.equal(k.choice, null);
  for (const closedState of [k, d, complete(s, "demo")] as OnboardingState[]) {
    for (const f of [nextStep, prevStep, continueWithoutKeys, skip, dismiss, markKeySaved]) assert.equal(f(closedState), closedState);
    assert.equal(selectGoal(closedState, "market"), closedState);
    assert.equal(complete(closedState, "demo"), closedState);
  }
});

ok("transitions never mutate their input", () => {
  const s = Object.freeze(initialState());
  assert.doesNotThrow(() => { selectGoal(s, "market"); nextStep(s); continueWithoutKeys(s); skip(s); dismiss(s); complete(s, "demo"); markKeySaved(s); });
  assert.equal(s.step, 1);
});

ok("trace mapping: goals map to the words aitrace allows", () => {
  assert.equal(toTraceEvent({ action: "next", step: 2, goal: "company" }).meta!.goal, "analysis");
  assert.equal(toTraceEvent({ action: "next", step: 2, goal: "market" }).meta!.goal, "overview");
  assert.equal(toTraceEvent({ action: "next", step: 2, goal: "portfolio" }).meta!.goal, "workspace");
  assert.ok(!("goal" in toTraceEvent({ action: "start", step: 1, goal: null }).meta!));
  assert.equal(toTraceEvent({ action: "next", step: 2, goal: "company", mode: "keys" }).meta!.mode, "manual");
  assert.equal(toTraceEvent({ action: "next", step: 3, goal: "company", mode: "public" }).meta!.mode, "auto");
  assert.ok(!("mode" in toTraceEvent({ action: "start", step: 1, goal: null }).meta!));
});

ok("trace mapping: phase follows the outcome", () => {
  const phase = (action: any) => toTraceEvent({ action, step: 1, goal: null }).phase;
  assert.equal(phase("start"), "onboarding_step");
  assert.equal(phase("next"), "onboarding_step");
  assert.equal(phase("back"), "onboarding_step");
  assert.equal(phase("done"), "onboarding_done");
  assert.equal(phase("skip"), "onboarding_dismissed");
  assert.equal(phase("dismissed"), "onboarding_dismissed");
  assert.equal(toTraceEvent({ action: "start", step: 1, goal: null }).flow, "onboarding");
});

// ---- through the real aitrace.ts: nothing may be dropped ------------------------------------------------------------
const calls: { url: string; body: any }[] = [];
globalThis.fetch = ((url: string, init: RequestInit) => {
  calls.push({ url, body: JSON.parse(String(init.body)) });
  return Promise.reject(new Error("offline"));
}) as typeof fetch;

ok("every onboarding event survives the aitrace whitelist with all its fields", () => {
  let s = initialState();
  const steps: OnboardingState[] = [s];
  s = selectGoal(s, "company"); steps.push(s);
  s = nextStep(s); steps.push(s);
  s = prevStep(s); steps.push(s);
  s = markKeySaved(s); // no event of its own: the next transition carries the mode
  s = nextStep(s); steps.push(s);
  s = complete(s, "recipe:company"); steps.push(s);
  for (const x of steps) emitOnboardingTrace(traceOf(x));
  assert.equal(calls.length, steps.length);
  const meta = calls.map((c) => c.body.meta);
  for (const c of calls) {
    assert.equal(c.url, "/api/ai/telemetry/event");
    assert.equal(c.body.flow, "onboarding");
    assert.deepEqual(Object.keys(c.body.meta).sort(), Object.keys(c.body.meta).includes("goal")
      ? ["goal", "mode", "onboarding_action", "onboarding_step"] : ["mode", "onboarding_action", "onboarding_step"]);
  }
  assert.deepEqual(calls.map((c) => c.body.phase),
    ["onboarding_step", "onboarding_step", "onboarding_step", "onboarding_step", "onboarding_step", "onboarding_done"]);
  assert.deepEqual(meta[0], { onboarding_step: 1, onboarding_action: "start", mode: "auto" });
  assert.deepEqual(meta[1], { onboarding_step: 2, onboarding_action: "next", goal: "analysis", mode: "auto" });
  assert.deepEqual(meta[3], { onboarding_step: 2, onboarding_action: "back", goal: "analysis", mode: "auto" });
  assert.deepEqual(meta[4], { onboarding_step: 3, onboarding_action: "next", goal: "analysis", mode: "manual" });
  assert.deepEqual(meta[5], { onboarding_step: 3, onboarding_action: "done", goal: "analysis", mode: "manual" });
});

ok("dismissed and skipped events pass through, with the integer step", () => {
  calls.length = 0;
  emitOnboardingTrace(traceOf(dismiss(initialState())));
  emitOnboardingTrace(traceOf(skip(selectGoal(initialState(), "portfolio"))));
  assert.equal(calls[0].body.phase, "onboarding_dismissed");
  assert.deepEqual(calls[0].body.meta, { onboarding_step: 1, onboarding_action: "dismissed", mode: "auto" });
  assert.equal(calls[1].body.phase, "onboarding_dismissed");
  assert.deepEqual(calls[1].body.meta, { onboarding_step: 2, onboarding_action: "skip", goal: "workspace", mode: "auto" });
});

ok("no free text, tickers or keys reach the wire", () => {
  calls.length = 0;
  emitOnboardingTrace({ action: "done", step: 3, goal: "company", mode: "keys", workspace: "DEMO3", key: "sk-secret" } as any);
  const wire = JSON.stringify(calls[0].body);
  assert.ok(!/DEMO3|sk-secret|recipe/.test(wire), wire);
  assert.deepEqual(Object.keys(calls[0].body).sort(), ["flow", "meta", "phase"]);
});

ok("a missing fetch never throws", () => {
  const f = globalThis.fetch;
  globalThis.fetch = undefined as unknown as typeof fetch;
  assert.doesNotThrow(() => emitOnboardingTrace(traceOf(initialState())));
  globalThis.fetch = f;
});

await Promise.resolve();
console.log(`onboarding tests passed (${n})`);
