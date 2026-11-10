// UI smoke test: runs every registered function in a real browser against a fixtures worker and reports the ones that
// throw uncaught errors or leave their panel empty. Run: pnpm run smoke (Playwright must be installed).
//
// Starts a fixtures worker and the Vite dev server on PERSONALBB_SMOKE_WORKER_PORT / PERSONALBB_SMOKE_UI_PORT
// (defaults 18159 / 1459; must stay inside 1440-1459 / 18140-18159), or reuses running ones given PERSONALBB_SMOKE_UI_URL (the UI must already proxy /api to a
// fixtures worker). Options (env): PERSONALBB_SMOKE_ONLY=CHART,DES (subset), PERSONALBB_SMOKE_REPORT=<file.json>
// (default: smoke-report.json in the OS temp dir), PERSONALBB_SMOKE_LANES=<parallel pages> (default 4).
// Exit code: 0 when every function passed, 1 otherwise.
import { spawn } from "node:child_process";
import { mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { analyze } from "../scripts/fn-meta.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, "..");
const repo = path.resolve(desktop, "../..");
const env = process.env;
const WORKER_PORT = Number(env.PERSONALBB_SMOKE_WORKER_PORT ?? 18159);
const UI_PORT = Number(env.PERSONALBB_SMOKE_UI_PORT ?? 1459);
// Agent/test range only (repo/CLAUDE.md section 1.3): never the installed app's 1420 / 18100, and never outside 1440-1459 / 18140-18159.
if (!env.PERSONALBB_SMOKE_UI_URL
    && !(UI_PORT >= 1440 && UI_PORT <= 1459 && WORKER_PORT >= 18140 && WORKER_PORT <= 18159)) {
  console.error(`smoke: refusing ports ${UI_PORT}/${WORKER_PORT}; use UI 1440-1459 and worker 18140-18159 (never 1420 / 18100)`);
  process.exit(2);
}
const LANES = Number(env.PERSONALBB_SMOKE_LANES ?? 4);
const REPORT = env.PERSONALBB_SMOKE_REPORT ?? path.join(tmpdir(), "smoke-report.json");
/** How long a panel may take to settle (skeleton gone), and how long late errors are awaited after that. */
const SETTLE_MS = 20_000, LINGER_MS = 600;
const SECURITY = "DEMO3";
/** Attempts per function: a dev-server reload (another file saved meanwhile) can wipe a run that was fine. */
const ATTEMPTS = 2;

// ------------------------------------------------------------------ servers

async function waitFor(url, ms) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    try {
      if ((await fetch(url)).ok) return;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`smoke: ${url} did not come up within ${ms / 1000} s`);
}

function start(cmd, args, opts, log) {
  const child = spawn(cmd, args, { ...opts, stdio: ["ignore", "pipe", "pipe"] });
  child.stdout.on("data", (d) => log.push(String(d)));
  child.stderr.on("data", (d) => log.push(String(d)));
  return child;
}

/** The UI URL to test and a function that stops whatever was started here. */
async function servers() {
  if (env.PERSONALBB_SMOKE_UI_URL) return { url: env.PERSONALBB_SMOKE_UI_URL, stop: () => {} };
  const tmp = mkdtempSync(path.join(tmpdir(), "pbb-smoke-"));
  const log = [];
  const worker = start("python3", ["-m", "personalbb_worker"], {
    cwd: path.join(repo, "sidecar"),
    env: { ...env, PYTHONPATH: "src", PERSONALBB_MODE: "fixtures", PERSONALBB_PORT: String(WORKER_PORT),
           PERSONALBB_STATE_DIR: path.join(tmp, "st"), PERSONALBB_DATA_DIR: path.join(tmp, "dt"), PERSONALBB_VAULT: "0",
           PERSONALBB_PROFILE: "test" },
  }, log);
  const vite = start(process.execPath, [path.join(desktop, "node_modules/vite/bin/vite.js"), "."], {
    cwd: desktop,
    env: { ...env, PERSONALBB_UI_PORT: String(UI_PORT), PERSONALBB_WORKER_URL: `http://127.0.0.1:${WORKER_PORT}`,
           PERSONALBB_VITE_CACHE_DIR: path.join(tmp, "vite") },
  }, log);
  const stop = async () => {
    // Wait (max 5 s) for both processes to exit before removing their files.
    await Promise.all([vite, worker].map((c) => new Promise((resolve) => {
      if (c.exitCode !== null || c.signalCode !== null) return resolve();
      const timer = setTimeout(resolve, 5000);
      c.once("exit", () => { clearTimeout(timer); resolve(); });
      c.kill();
    })));
    // Windows: the killed processes may still hold files for a moment (EPERM); retry, then only warn so a clean run
    // does not end in a stack trace.
    try {
      rmSync(tmp, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 });
    } catch (e) {
      console.warn(`smoke: could not remove ${tmp} (${e.code ?? e}); delete it by hand`);
    }
  };
  try {
    await waitFor(`http://127.0.0.1:${WORKER_PORT}/api/health`, 30_000);
    await waitFor(`http://127.0.0.1:${UI_PORT}/`, 30_000);
  } catch (e) {
    await stop();
    console.error(log.join(""));
    throw e;
  }
  return { url: `http://127.0.0.1:${UI_PORT}/`, stop };
}

// ------------------------------------------------------------------ functions

/** Function name -> module file, from the same build-time reading that drives lazy loading (grep as a fallback). */
function modulesByFunction() {
  const fnDir = path.join(desktop, "src/functions");
  const out = new Map();
  for (const f of readdirSync(fnDir).filter((f) => f.endsWith(".ts") && f !== "index.ts")) {
    const m = analyze(path.join(fnDir, f), { srcRoot: path.dirname(fnDir) });
    for (const d of m.defs ?? []) out.set(d.name, `src/functions/${f}`);
  }
  return out;
}

/** Registered functions, read from the running app (its registry holds the eager metadata of every module). */
async function registeredFunctions(page) {
  return page.evaluate(async () => {
    const { registry } = await import("/src/command.ts");
    return [...registry.values()].map((d) => ({ name: d.name, needsSecurity: !!d.needsSecurity }));
  });
}

// ------------------------------------------------------------------ one function

/** State of the panel showing `name`: settled once its skeleton is gone. */
function panelState(name) {
  const panel = [...document.querySelectorAll(".panel")].find((p) => p.querySelector(".fn")?.textContent?.trim() === name);
  if (!panel) return { found: false };
  const body = panel.querySelector(".pbody");
  const skeleton = !!body?.querySelector(".skeleton");
  const text = (body?.innerText ?? "").trim();
  const media = body?.querySelectorAll("canvas, svg, table, img, iframe, input, select, textarea, .leaflet-container").length ?? 0;
  const err = [...(body?.querySelectorAll(".err") ?? [])].map((e) => e.textContent.trim()).join(" | ");
  return { found: true, skeleton, text: text.slice(0, 160), media, err };
}

async function runOne(page, url, fn) {
  // Function first: "DEMO3 FUND" would read FUND as the security's qualifier.
  const command = fn.needsSecurity ? `${fn.name} ${SECURITY}` : fn.name;
  const errors = [];
  let armed = false;
  const onError = (e) => { if (armed) errors.push(String(e?.stack ?? e).split("\n").slice(0, 3).join(" ")); };
  page.on("pageerror", onError);
  const t0 = Date.now();
  try {
    await page.goto(url, { waitUntil: "load" });
    await page.waitForSelector("#cmd", { timeout: 20_000 });
    await page.waitForTimeout(400); // the default layout's panels start rendering
    armed = true;
    await page.keyboard.press("Escape");
    await page.fill("#cmd", command);
    await page.press("#cmd", "Enter");
    let state = { found: false };
    const until = Date.now() + SETTLE_MS;
    while (Date.now() < until) {
      state = await page.evaluate(panelState, fn.name);
      if (state.found && !state.skeleton) break;
      await page.waitForTimeout(200);
    }
    await page.waitForTimeout(LINGER_MS);
    if (state.found) state = await page.evaluate(panelState, fn.name);
    const problems = [];
    if (errors.length) problems.push("uncaught error");
    if (!state.found) problems.push("no panel shows it");
    else if (state.skeleton) problems.push(`still loading after ${SETTLE_MS / 1000} s`);
    else if (!state.text && !state.media) problems.push("empty panel");
    return { name: fn.name, command, ok: problems.length === 0, problems, errors, panelError: state.err || null,
             text: state.text ?? null, ms: Date.now() - t0 };
  } catch (e) {
    return { name: fn.name, command, ok: false, problems: [`harness: ${e.message.split("\n")[0]}`], errors, ms: Date.now() - t0 };
  } finally {
    page.off("pageerror", onError);
  }
}

// ------------------------------------------------------------------ main

/** A page in its own browser context: the app syncs its state across tabs through localStorage, so lanes sharing a
 *  context would steer each other's panels. Every load starts clean: no layout left over from the previous function. */
async function lanePage(browser) {
  const context = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  await context.addInitScript(() => { try { localStorage.clear(); } catch { /* storage blocked */ } });
  return context.newPage();
}

async function main() {
  const require = createRequire(import.meta.url);
  const { chromium } = require("playwright");
  const { url, stop } = await servers();
  const browser = await chromium.launch();
  try {
    const first = await lanePage(browser);
    await first.goto(url);
    await first.waitForSelector("#cmd", { timeout: 30_000 });
    const only = env.PERSONALBB_SMOKE_ONLY?.split(",").map((s) => s.trim().toUpperCase());
    const fns = (await registeredFunctions(first)).filter((f) => !only || only.includes(f.name));
    const files = modulesByFunction();
    const queue = [...fns];
    const results = [];
    const lane = async (page) => {
      for (let fn = queue.shift(); fn; fn = queue.shift()) {
        let r = await runOne(page, url, fn);
        for (let i = 1; i < ATTEMPTS && r.problems.some((p) => p.startsWith("harness:")); i++) r = await runOne(page, url, fn);
        r = { ...r, module: files.get(fn.name) ?? null };
        results.push(r);
        console.log(`${r.ok ? "ok  " : "FAIL"} ${r.command.padEnd(14)} ${r.ok ? "" : `${r.problems.join("; ")} ${r.errors[0] ?? ""}`}`);
      }
    };
    const pages = [first, ...(await Promise.all(Array.from({ length: Math.max(0, LANES - 1) }, () => lanePage(browser))))];
    await Promise.all(pages.map(lane));
    results.sort((a, b) => fns.findIndex((f) => f.name === a.name) - fns.findIndex((f) => f.name === b.name));
    const failed = results.filter((r) => !r.ok);
    writeFileSync(REPORT, `${JSON.stringify({ when: new Date().toISOString(), url, total: results.length, failed: failed.length, results }, null, 2)}\n`);
    console.log(`smoke: ${results.length - failed.length}/${results.length} passed — report ${REPORT}`);
    return failed.length ? 1 : 0;
  } finally {
    await browser.close();
    await stop();
  }
}

process.exitCode = await main();
