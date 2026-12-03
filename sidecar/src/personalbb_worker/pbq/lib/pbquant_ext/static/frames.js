// Project frame (/pbquant/project/<id>): a thin amber line around the window and a slim strip above JupyterLab (in an
// iframe): the product name at the left (opens the Management Center), at the right this project's kernel state,
// "Project <name>" and the workload timeout (time left before the idle kernel is shut down). Once JupyterLab has loaded,
// the shell registers the commands of its "Project" menu (pbquant:*), which open their dialogs here, above the iframe.
// App frame (/pbquant/app/<app_id>): a slim bar with the app's title, a reload button and a link to the Management
// Center, above the Voila rendering of the app.
import { h, icon, t, api, swap, trunc, encPath, url, theme, stateBox, errorBox, loading, openWindow, toast, SHELL, brand, prefs } from "./core.js";
import { applyFont, saveLabFont, fontDlg } from "./fonts.js";
import { createAssistant } from "./assistant.js";
import { listKernels } from "./kernels.js";
import { snapshotDlg, revertDlg, publishDlg, sendDlg } from "./actions.js";

export async function render(root, page, rest) {
  return page === "app" ? appFrame(root, rest[0]) : projectFrame(root, rest[0]);
}

/** A link that opens the Management Center in its own window (this window keeps its JupyterLab or app). */
function mcLink(cls, kids) {
  return h(cls, { href: SHELL + "/", target: "_blank", rel: "noopener", title: t("frame.back"),
    on: { click: (e) => { if (e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); openWindow("/pbquant/"); } } } }, kids);
}
export const slug = (s) => String(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "project";

/** Make JupyterLab open in the shell's theme: read the theme settings, change only "theme", write them back. */
export async function syncLabTheme() {
  const want = theme === "light" ? "JupyterLab Light" : "JupyterLab Dark";
  const path = "/lab/api/settings/@jupyterlab/apputils-extension:themes";
  let raw = {};
  try {
    const cur = await api(path);
    if (cur && cur.settings && cur.settings.theme === want) return;
    try { const r = JSON.parse((cur && cur.raw) || "{}"); if (r && typeof r === "object" && !Array.isArray(r)) raw = r; } catch { raw = {}; } // raw with comments: start over
  } catch { /* no settings yet */ }
  raw.theme = want;
  await api(path, { method: "PUT", body: { raw: JSON.stringify(raw, null, 4) } });
}

function frameShell(root, kind, stripKids) {
  const strip = h("header.fstrip", stripKids);
  const stage = h("div.fstage", loading());
  root.append(h("div.frame", { class: "frame-" + kind }, strip, stage));
  return { strip, stage };
}
function missing(stage, text) {
  swap(stage, h("div.frame-msg", stateBox("error", text), h("p", mcLink("a.link", t("frame.back_long")))));
}

/** "23h 29m", "1d 4h", "12m": whole minutes, as the strip is repainted once a minute. */
export function fmtLeft(sec) {
  const m = Math.max(0, Math.floor(sec / 60));
  const d = Math.floor(m / 1440), hh = Math.floor((m % 1440) / 60), mm = m % 60;
  if (d) return `${d}d ${hh}h`;
  if (hh) return `${hh}h ${String(mm).padStart(2, "0")}m`;
  return `${mm}m`;
}
/**
 * Seconds left before the server's idle culler shuts this project's kernel down: the limit minus the time since the
 * kernel's last activity (a busy kernel, or none at all, has the whole limit ahead). With several kernels, the soonest.
 */
export function timeLeft(kernels, cullSec, nowSec = Date.now() / 1000) {
  if (!cullSec) return null;
  if (!kernels.length) return cullSec;
  return Math.min(...kernels.map((k) => {
    if (k.execution_state === "busy" || k.execution_state === "starting" || !k.last_activity) return cullSec;
    const last = Date.parse(k.last_activity) / 1000;
    return isNaN(last) ? cullSec : Math.min(cullSec, last + cullSec - nowSec);
  }));
}

async function projectFrame(root, id) {
  document.title = id + " - PBQuant Desktop";
  const name = h("span.fs-name", trunc(id));
  const kstate = h("span.fs-kernel", { role: "status", "aria-live": "polite" });
  const cullVal = h("span.fs-left");
  const cullOk = h("span.fs-ok", { "aria-hidden": "true" }, "✓");
  const cull = h("span.fs-cull", { hidden: true }, h("span.fs-cap", t("frame.timeout")), cullOk, cullVal);
  const asstBtn = h("button.fs-asst", { type: "button", title: t("cmd.assistant_hint"), "aria-pressed": "false" }, h("span.asst-mark", { "aria-hidden": "true" }, "✦"), t("asst.button"));
  const { stage } = frameShell(root, "project", [mcLink("a.fs-back", brand()), h("span.tb-spacer"),
    asstBtn, kstate, h("span.fs-proj", h("span.fs-cap", t("frame.project")), name), cull]);

  let project;
  async function fetchProject() {
    const r = await api("/pbquant/api/projects");
    return ((r && r.projects) || []).find((p) => p.id === id) || null;
  }
  try { project = await fetchProject(); }
  catch (e) {
    swap(stage, h("div.frame-msg", errorBox(e, () => { while (root.firstChild) root.firstChild.remove(); projectFrame(root, id); })));
    return null;
  }
  if (!project) { missing(stage, t("frame.no_project", { id })); return null; }
  document.title = (project.name || project.id) + " - PBQuant Desktop";
  name.firstChild.textContent = project.name || project.id;
  name.firstChild.title = project.name || project.id;
  if (project.received) name.append(h("span.tag.tag-recv", t("tag.received")));

  try { await syncLabTheme(); } catch (e) { console.warn("PBQuant: could not set the JupyterLab theme:", e.message); }
  try { await saveLabFont(); } catch (e) { console.warn("PBQuant: could not save the font for charts:", e.message); }

  const target = `/lab/workspaces/${encodeURIComponent(slug(project.id))}/tree/projects/${encPath(project.id)}` + (project.main ? "/" + encPath(project.main) : "");
  const frame = h("iframe.lab", { src: url(target), title: t("frame.lab_title", { name: project.name || project.id }), allow: "clipboard-read; clipboard-write" });
  const veil = h("div.fveil", loading());
  frame.addEventListener("load", () => veil.remove(), { once: true });
  frame.addEventListener("load", () => hookLab());
  const fontLab = () => { try { applyFont(frame.contentDocument); } catch { /* not loaded yet */ } };
  frame.addEventListener("load", fontLab);
  // The assistant sits at the right of JupyterLab; it reaches the notebook through window.jupyterapp of the frame.
  const asst = createAssistant({ getApp: () => labApp(), onToggle: (open) => { asstBtn.setAttribute("aria-pressed", String(open)); asstBtn.classList.toggle("on", open); } });
  asstBtn.addEventListener("click", () => asst.toggle());
  swap(stage, h("div.flab", frame, veil), asst.el);
  if (prefs.get("pbquant.asst") === "1") asst.open();

  // ---- the "Project" menu: commands registered in JupyterLab's command registry --------------------------------------
  let hookGen = 0, running = false;
  const labApp = () => { try { const w = frame.contentWindow; return (w && w.jupyterapp) || null; } catch { return null; } };
  async function saveAll() { // so a snapshot, export or publish includes edits not yet saved
    const app = labApp();
    if (!app || !app.commands.hasCommand("docmanager:save-all")) return;
    try { await Promise.race([app.commands.execute("docmanager:save-all"), new Promise((ok) => setTimeout(ok, 10000))]); }
    catch (e) { console.warn("PBQuant: save before the action failed:", e && e.message); }
  }
  async function current() {
    try { const p = await fetchProject(); if (!p) toast(t("frame.no_project", { id }), "err", 8000); return p; }
    catch (e) { toast(e.message, "err", 8000); return null; }
  }
  async function appOf(p) {
    if (!p || !p.published) return null;
    try { const r = await api("/pbquant/api/apps"); return ((r && r.apps) || []).find((a) => a.id === p.published.app_id) || null; }
    catch { return null; }
  }
  const COMMANDS = [
    ["pbquant:management-center", "cmd.mgmt", () => openWindow("/pbquant/")],
    ["pbquant:snapshot", "cmd.snapshot", async () => { await saveAll(); await snapshotDlg(await current()); }],
    ["pbquant:revert", "cmd.revert", async () => {
      await saveAll();
      // the files on disk change under JupyterLab: reload it so the open documents show the reverted version
      if (await revertDlg(await current())) { try { frame.contentWindow.location.reload(); } catch { frame.src = frame.src; } }
    }],
    ["pbquant:publish", "cmd.publish", async () => { await saveAll(); const p = await current(); if (p) await publishDlg(p, await appOf(p)); }],
    ["pbquant:export", "cmd.export", async () => { await saveAll(); await sendDlg(await current()); }],
    ["pbquant:examples", "cmd.examples", () => openWindow("/pbquant/help/examples")],
    ["pbquant:help", "cmd.help", () => openWindow("/pbquant/help")],
    ["pbquant:pql", "cmd.pql", () => openWindow("/pbquant/help/data#catalog")],
    ["pbquant:font", "cmd.font", () => fontDlg(fontLab)],
  ];
  // The assistant's commands do not open a dialog, so they run even while one is open.
  const DIRECT = [
    ["pbquant:assistant", "cmd.assistant", () => asst.toggle()],
    ["pbquant:explain", "cmd.explain", () => asst.ask(t("asst.q_explain"), { selection: true })],
    ["pbquant:fix", "cmd.fix", () => asst.ask(t("asst.q_fix"), { error: true })],
  ];
  async function runCommand(fn) {
    if (running) return; // one dialog at a time
    running = true;
    try { await fn(); } catch (e) { toast((e && e.message) || String(e), "err", 8000); }
    finally { running = false; try { frame.focus(); } catch { /* ignore */ } }
  }
  function register(app) {
    for (const [cid, key, fn] of COMMANDS) {
      if (app.commands.hasCommand(cid)) continue;
      app.commands.addCommand(cid, { label: t(key), caption: t(key + "_hint"), execute: () => runCommand(fn) });
    }
    for (const [cid, key, fn] of DIRECT) {
      if (!app.commands.hasCommand(cid)) app.commands.addCommand(cid, { label: t(key), caption: t(key + "_hint"), execute: () => { try { fn(); } catch (e) { toast((e && e.message) || String(e), "err", 8000); } } });
    }
  }
  // JupyterLab exposes window.jupyterapp once it has started; the iframe loads again when JupyterLab reloads.
  function hookLab() {
    const gen = ++hookGen, until = Date.now() + 60000;
    const tick = () => {
      if (gen !== hookGen) return;
      const app = labApp();
      if (app && app.commands && typeof app.commands.addCommand === "function") {
        try { register(app); } catch (e) { console.warn("PBQuant: could not add the Project menu commands:", e && e.message); }
        return;
      }
      if (Date.now() < until) setTimeout(tick, 500);
    };
    tick();
  }

  // ---- kernel state and workload timeout -----------------------------------------------------------------------------
  let cullSec = null, kernels = [], timer = null, tick = null;
  try { const st = await api("/pbquant/api/status"); cullSec = st && st.server && Number(st.server.cull_idle_timeout) > 0 ? Number(st.server.cull_idle_timeout) : null; } catch { cullSec = null; }
  const prefix = `projects/${project.id}/`;
  async function poll() {
    try {
      const all = await listKernels();
      kernels = all.filter((k) => k.session && String(k.session.path || "").replace(/\\/g, "/").startsWith(prefix));
      paintKernel(null);
    } catch (e) { paintKernel(e); }
  }
  function paintKernel(err) {
    if (err) { swap(kstate, h("span.dot.dot-off"), t("frame.kernel_unknown")); kstate.title = err.message; paintCull(); return; }
    kstate.title = kernels.map((k) => `${k.session.path}: ${t("kernel.state." + (["idle", "busy", "starting", "restarting", "dead"].includes(k.execution_state) ? k.execution_state : "other"))}`).join("\n");
    if (!kernels.length) { swap(kstate, h("span.dot.dot-off"), t("frame.no_kernel")); paintCull(); return; }
    const states = kernels.map((k) => k.execution_state);
    const s = states.includes("busy") ? "busy" : states.includes("starting") || states.includes("restarting") ? "starting" : states.includes("dead") ? "dead" : "idle";
    const label = t("kernel.state." + s);
    swap(kstate, h("span.dot", { class: "dot-" + s }), kernels.length === 1 ? t("frame.kernel", { state: label }) : t("frame.kernels", { n: kernels.length, state: label }));
    paintCull();
  }
  function paintCull() {
    const left = timeLeft(kernels, cullSec);
    cull.hidden = left === null;
    if (left === null) return;
    cullVal.textContent = fmtLeft(left);
    const low = left < 15 * 60;
    cull.classList.toggle("low", low);
    cullOk.textContent = low ? "!" : "✓";
    cull.title = t("frame.cull_hint", { total: fmtLeft(cullSec) });
  }
  paintCull();
  await poll();
  timer = setInterval(() => { if (document.visibilityState === "visible") poll(); }, 10000);
  tick = setInterval(paintCull, 60000);
  return { dispose: () => { clearInterval(timer); clearInterval(tick); hookGen++; asst.dispose(); } };
}

async function appFrame(root, appId) {
  document.title = appId + " - PBQuant Desktop";
  const title = h("span.fs-name", trunc(appId));
  const reload = h("button.fs-btn", { type: "button", title: t("frame.reload"), "aria-label": t("frame.reload") }, icon("refresh"));
  const { stage } = frameShell(root, "app", [title, h("span.tb-spacer"), reload, mcLink("a.fs-link", t("page.mgmt"))]);
  let app;
  try {
    const r = await api("/pbquant/api/apps");
    app = ((r && r.apps) || []).find((a) => a.id === appId);
  } catch (e) {
    swap(stage, h("div.frame-msg", errorBox(e, () => { while (root.firstChild) root.firstChild.remove(); appFrame(root, appId); })));
    return null;
  }
  if (!app) { missing(stage, t("frame.no_app", { id: appId })); reload.disabled = true; return null; }
  document.title = (app.title || app.id) + " - PBQuant Desktop";
  title.firstChild.textContent = app.title || app.id;
  title.firstChild.title = [app.title || app.id, t("frame.app_from", { project: app.project }), app.description || ""].filter(Boolean).join("\n");
  if (!app.notebook) { missing(stage, t("frame.app_no_nb")); return null; }
  const src = url(`/voila/render/apps/${encPath(app.id)}/${encPath(app.notebook)}?theme=${theme === "light" ? "light" : "dark"}`);
  const load = () => {
    const frame = h("iframe.lab.voila", { src, title: app.title || app.id });
    const veil = h("div.fveil", stateBox("loading", t("frame.app_loading")));
    frame.addEventListener("load", () => veil.remove(), { once: true });
    frame.addEventListener("load", () => { try { applyFont(frame.contentDocument); } catch { /* ignore */ } });
    swap(stage, frame, veil);
  };
  reload.addEventListener("click", load);
  load();
  return null;
}
