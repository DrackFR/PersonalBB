// Screenshot helper for UI work (dev only): drives a running dev instance with headless Chromium and saves PNGs.
//   node tests/ui/shot.mjs --out <file.png> [--url http://127.0.0.1:1447] [--theme dark|light] [--cmd "PETR4 DES"]...
//                          [--w 1600] [--h 1000] [--wait 2500] [--solo] [--click "<css>"]... [--eval "<js>"] [--lang en|pt]
// Each --cmd is typed into the top command line (#cmd) and run with Enter, in order, in the active panel. --solo first
// maximises the active panel (":layout 1" equivalent: double-click on its title) so one function fills the window.
// Never point --url at 1420 (the user's own tab). A fresh browser profile is used every run (own localStorage).
import { chromium } from "playwright";
const a = process.argv.slice(2);
const all = (k) => a.flatMap((x, i) => (x === `--${k}` ? [a[i + 1]] : []));
const one = (k, d) => all(k).pop() ?? d;
const url = one("url", "http://127.0.0.1:1447");
if (/:1420\b/.test(url)) throw new Error("never the user's instance (1420)");
const out = one("out");
if (!out) throw new Error("--out <file.png> is required");
const theme = one("theme", "dark"), wait = +one("wait", 2500);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: +one("w", 1600), height: +one("h", 1000) } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
const lang = one("lang", "en");
await page.addInitScript(([lang]) => {
  try {
    const s = JSON.parse(localStorage.getItem("pbb.settings") || "{}");
    if (s.lang !== lang) { s.lang = lang; localStorage.setItem("pbb.settings", JSON.stringify(s)); }
  } catch { /* ignore */ }
}, [lang]);
await page.goto(`${url}/?theme=${theme}`, { waitUntil: "domcontentloaded" });
await page.waitForSelector("#cmd", { timeout: 30000 });
await page.waitForTimeout(1200);
for (const cmd of all("cmd")) {
  await page.click("#cmd");
  await page.keyboard.type(cmd, { delay: 15 });
  await page.keyboard.press("Enter");
  await page.waitForTimeout(wait);
}
// --solo: maximise the active panel after the commands ran (a dblclick event on the title bar itself; a real click
// would land on one of its controls).
if (a.includes("--solo")) {
  await page.evaluate(() => {
    const t = document.querySelector(".panel.active .ptitle") ?? document.querySelector(".panel .ptitle");
    t?.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, cancelable: true, view: window }));
  });
  await page.waitForTimeout(500);
}
for (const sel of all("click")) { await page.click(sel).catch((e) => errors.push(`click ${sel}: ${e.message.split("\n")[0]}`)); await page.waitForTimeout(600); }
// A dev-server reload in the middle of a run leaves a blank page: wait until the desk is back before the picture.
await page.waitForSelector("#cmd", { timeout: 30000 }).catch(() => errors.push("page did not come back after a reload"));
const js = one("eval");
if (js) console.log("eval:", JSON.stringify(await page.evaluate(js)));
await page.screenshot({ path: out });
await browser.close();
console.log(`saved ${out}${errors.length ? `\npage errors (${errors.length}):\n  ${[...new Set(errors)].slice(0, 12).join("\n  ")}` : ""}`);
