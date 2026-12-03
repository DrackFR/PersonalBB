// PBQuant Assistant: the AI panel at the right of a project's JupyterLab.
//
// The worker talks to the model (POST /pbquant/api/assistant, an NDJSON stream; pbq_assistant.py). The model cannot
// touch the notebook: when it wants to read it, or to insert, replace or run a cell, the answer stops with a list of
// actions. Each action is shown here as a card with its code; it runs in JupyterLab only after "Allow", and what
// happened (or the denial) is posted back so the answer goes on. What the user attaches on their own (the selected
// code, the last error) goes with the question; nothing else of the notebook leaves this window.
import { h, icon, t, url, xsrf, lang, prefs, toast } from "./core.js";
import { md } from "./md.js";

const OUT_CHARS = 2000, SRC_CHARS = 6000, RUN_TIMEOUT = 180000;
const ANSI = /\u001b\[[0-9;]*[A-Za-z]/g;
const clip = (s, n) => (s.length > n ? s.slice(0, n) + `\n… (+${s.length - n})` : s);

// ---- the notebook, through window.jupyterapp of the JupyterLab frame ------------------------------------------------
const isNotebook = (w) => !!(w && w.content && w.content.model && w.content.model.sharedModel && typeof w.content.model.sharedModel.insertCell === "function");
/** The notebook panel the user is working in (the current one, else a visible one), or null. */
export function notebookOf(app) {
  if (!app || !app.shell) return null;
  if (isNotebook(app.shell.currentWidget)) return app.shell.currentWidget;
  const all = [...app.shell.widgets("main")].filter(isNotebook);
  return all.find((w) => w.isVisible) || all[0] || null;
}
/** A cell's outputs as short text: what a reader needs to tell whether the cell worked. */
export function outputsText(outputs) {
  const parts = [];
  for (const o of outputs || []) {
    if (!o || typeof o !== "object") continue;
    const join = (v) => (Array.isArray(v) ? v.join("") : String(v == null ? "" : v));
    if (o.output_type === "stream") parts.push(join(o.text));
    else if (o.output_type === "error") parts.push(`${o.ename}: ${o.evalue}\n` + join((o.traceback || []).join("\n")).replace(ANSI, ""));
    else if (o.data) {
      const d = o.data;
      if (d["text/plain"] && !d["application/vnd.plotly.v1+json"] && !d["application/vnd.jupyter.widget-view+json"]) parts.push(join(d["text/plain"]));
      else parts.push(d["application/vnd.plotly.v1+json"] ? "[plotly figure]" : d["application/vnd.jupyter.widget-view+json"] ? "[widget]" : d["image/png"] || d["image/svg+xml"] ? "[image]" : "[" + Object.keys(d).join(", ") + "]");
    }
  }
  return clip(parts.join("\n").replace(ANSI, "").trim(), OUT_CHARS);
}
const cellsOf = (panel) => panel.content.model.sharedModel.cells;
function cellInfo(c, index) {
  const out = { index, type: c.cell_type, source: clip(c.getSource(), SRC_CHARS) };
  if (c.cell_type === "code") {
    const text = outputsText(c.getOutputs ? c.getOutputs() : c.outputs);
    if (text) out.outputs = text;
    if (c.execution_count != null) out.execution_count = c.execution_count;
  }
  return out;
}
function needPanel(app) {
  const p = notebookOf(app);
  if (!p) throw new Error("No notebook is open beside the assistant.");
  return p;
}
function cellAt(panel, index) {
  const cells = cellsOf(panel);
  if (!Number.isInteger(index) || index < 0 || index >= cells.length) throw new Error(`There is no cell ${index}: the notebook has ${cells.length} cells (0 to ${cells.length - 1}).`);
  return cells[index];
}
async function runAt(app, panel, index) {
  panel.content.activeCellIndex = index;
  if (panel.content.deselectAll) panel.content.deselectAll();
  app.shell.activateById(panel.id);
  let late = false;
  await Promise.race([app.commands.execute("notebook:run-cell"), new Promise((ok) => setTimeout(() => { late = true; ok(); }, RUN_TIMEOUT))]);
  const c = cellAt(panel, index);
  if (late) return "The cell is still running after 3 minutes; its outputs so far:\n" + (c.cell_type === "code" ? outputsText(c.getOutputs ? c.getOutputs() : c.outputs) : "");
  if (c.cell_type !== "code") return "Rendered.";
  return "Outputs:\n" + (outputsText(c.getOutputs ? c.getOutputs() : c.outputs) || "(none)");
}
/** Run one action of the model in JupyterLab. Returns the text for the model; throws with a text for the model. */
export async function perform(app, action) {
  const panel = needPanel(app), inp = action.input || {};
  if (action.name === "read_notebook") {
    const cells = cellsOf(panel).map(cellInfo);
    let total = 0;
    for (const c of cells) { total += c.source.length + (c.outputs || "").length; if (total > 60000) { c.source = clip(c.source, 400); if (c.outputs) c.outputs = clip(c.outputs, 200); } }
    return JSON.stringify({ notebook: panel.context.path.split("/").pop(), active_cell: panel.content.activeCellIndex, cells });
  }
  if (action.name === "insert_cell") {
    const n = cellsOf(panel).length;
    const at = Number.isInteger(inp.after) ? Math.max(0, Math.min(n, inp.after + 1)) : Math.min(n, panel.content.activeCellIndex + 1);
    panel.content.model.sharedModel.insertCell(at, { cell_type: inp.cell_type === "markdown" ? "markdown" : "code", source: String(inp.source || ""), metadata: {} });
    panel.content.activeCellIndex = at;
    return `Inserted as cell ${at}.` + (inp.run ? " " + (await runAt(app, panel, at)) : "");
  }
  if (action.name === "replace_cell") {
    cellAt(panel, inp.index).setSource(String(inp.source || ""));
    panel.content.activeCellIndex = inp.index;
    return `Cell ${inp.index} replaced.` + (inp.run ? " " + (await runAt(app, panel, inp.index)) : "");
  }
  if (action.name === "run_cell") { cellAt(panel, inp.index); return await runAt(app, panel, inp.index); }
  throw new Error("Unknown action.");
}
/** What the user can attach: the selection of the active cell (or the whole cell), and the last error in the notebook. */
export function selectionOf(app) {
  const panel = notebookOf(app);
  const cell = panel && panel.content.activeCell;
  if (!cell) return null;
  const src = cell.model.sharedModel.getSource();
  let text = src, part = false;
  try {
    const ed = cell.editor, sel = ed && ed.getSelection && ed.getSelection();
    if (sel && (sel.start.line !== sel.end.line || sel.start.column !== sel.end.column)) {
      const a = ed.getOffsetAt(sel.start), b = ed.getOffsetAt(sel.end);
      text = src.slice(Math.min(a, b), Math.max(a, b)); part = true;
    }
  } catch { text = src; }
  if (!text.trim()) return null;
  return { text: clip(text, 20000), index: panel.content.activeCellIndex, part, lines: text.split("\n").length };
}
export function lastErrorOf(app) {
  const panel = notebookOf(app);
  if (!panel) return null;
  const cells = cellsOf(panel);
  const order = [panel.content.activeCellIndex, ...cells.map((_, i) => cells.length - 1 - i)];
  for (const i of order) {
    const c = cells[i];
    if (!c || c.cell_type !== "code") continue;
    const err = (c.getOutputs ? c.getOutputs() : c.outputs || []).find((o) => o && o.output_type === "error");
    if (err) return { index: i, text: clip(`# cell ${i}\n${c.getSource()}\n\n${err.ename}: ${err.evalue}\n${(err.traceback || []).join("\n").replace(ANSI, "")}`, 20000) };
  }
  return null;
}

// ---- the panel ------------------------------------------------------------------------------------------------------
const ACTION_ICON = { read_notebook: "book", insert_cell: "plus", replace_cell: "rename", run_cell: "open" };
function actionTitle(a) {
  const i = a.input || {};
  if (a.name === "read_notebook") return t("asst.act_read");
  if (a.name === "insert_cell") return t(i.run ? "asst.act_insert_run" : "asst.act_insert", { type: i.cell_type === "markdown" ? "Markdown" : t("asst.code") });
  if (a.name === "replace_cell") return t(i.run ? "asst.act_replace_run" : "asst.act_replace", { n: i.index });
  if (a.name === "run_cell") return t("asst.act_run", { n: i.index });
  return a.name;
}

/**
 * createAssistant({getApp, notebookName}) → {el, open(), close(), toggle(), isOpen(), ask(text, {selection, error}), dispose()}.
 * el is the <aside>; the caller places it beside the JupyterLab frame and hides the frame's pointer events on resize.
 */
export function createAssistant({ getApp, onToggle }) {
  let session = null, busy = false, abort = null, autoRead = false;
  const attach = { selection: null, error: null };
  const log = h("div.asst-log", { role: "log", "aria-live": "polite" });
  const chips = h("div.asst-chips");
  const input = h("textarea.field.asst-input", { rows: "3", maxlength: "8000", placeholder: t("asst.placeholder"), "aria-label": t("asst.placeholder") });
  const sendBtn = h("button.btn.primary.asst-send", { type: "submit" }, t("asst.send"));
  const stopBtn = h("button.btn.asst-send", { type: "button", hidden: true, on: { click: () => { if (abort) abort.abort(); } } }, t("asst.stop"));
  const status = h("div.asst-status", { role: "status" });
  const selBtn = h("button.btn.sm.ghost", { type: "button", title: t("asst.attach_sel_hint"), on: { click: () => attachSelection(true) } }, icon("plus"), t("asst.attach_sel"));
  const errBtn = h("button.btn.sm.ghost", { type: "button", title: t("asst.attach_err_hint"), on: { click: () => attachError(true) } }, icon("warn"), t("asst.attach_err"));
  const form = h("form.asst-form", { on: { submit: (e) => { e.preventDefault(); send(); } } }, chips, input, h("div.asst-row", selBtn, errBtn, h("span.tb-spacer"), stopBtn, sendBtn));
  const grip = h("div.asst-grip", { role: "separator", "aria-orientation": "vertical", title: t("asst.resize") });
  const el = h("aside.asst", { hidden: true, "aria-label": t("asst.title") }, grip,
    h("header.asst-head", h("span.asst-mark", { "aria-hidden": "true" }, "✦"), h("span.asst-title", t("asst.title")), h("span.tag.asst-tag", t("asst.beta")), h("span.tb-spacer"),
      h("button.ibtn.sm", { type: "button", title: t("asst.new"), "aria-label": t("asst.new"), on: { click: () => reset() } }, icon("plus")),
      h("button.ibtn.sm", { type: "button", title: t("act.close"), "aria-label": t("act.close"), on: { click: () => api.close() } }, icon("x"))),
    log, status, form, h("footer.asst-note", t("asst.note")));

  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });

  // ---- width: drag the left edge -------------------------------------------------------------------------------------
  const setWidth = (w) => { el.style.width = Math.max(300, Math.min(Math.round(window.innerWidth * 0.6), w)) + "px"; };
  setWidth(Number(prefs.get("pbquant.asst.w")) || 400);
  grip.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);
    document.body.classList.add("asst-resizing"); // the JupyterLab frame would swallow the pointer otherwise
    const move = (ev) => setWidth(window.innerWidth - ev.clientX);
    const up = () => { grip.removeEventListener("pointermove", move); document.body.classList.remove("asst-resizing"); prefs.set("pbquant.asst.w", String(parseInt(el.style.width, 10))); };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up, { once: true });
    grip.addEventListener("pointercancel", up, { once: true });
  });

  // ---- messages ------------------------------------------------------------------------------------------------------
  const scroll = () => { log.scrollTop = log.scrollHeight; };
  function welcome() {
    const ideas = ["asst.idea1", "asst.idea2", "asst.idea3", "asst.idea4"].map((k) => h("button.asst-idea", { type: "button", on: { click: () => { input.value = t(k); input.focus(); } } }, t(k)));
    log.append(h("div.asst-welcome", h("div.asst-hello", t("asst.hello")), h("p", t("asst.intro")), h("div.asst-ideas", ideas)));
  }
  function bubble(kind, ...kids) { const b = h("div.asst-msg", { class: "asst-" + kind }, kids); log.append(b); scroll(); return b; }
  function answer(text) {
    const b = bubble("ai");
    b.append(md(text));
    for (const pre of b.querySelectorAll("pre.md-code")) {
      const code = pre.textContent;
      const bar = h("div.asst-codebar",
        h("button.btn.sm", { type: "button", title: t("asst.insert_hint"), on: { click: () => insertCode(code) } }, icon("plus"), t("asst.insert")),
        h("button.btn.sm.ghost", { type: "button", on: { click: async () => { try { await navigator.clipboard.writeText(code); toast(t("toast.copied")); } catch { toast(t("asst.copy_failed"), "err"); } } } }, icon("copy"), t("asst.copy")));
      pre.after(bar);
    }
    scroll();
  }
  async function insertCode(code) { // the user's own click: no further question
    try { await perform(getApp(), { name: "insert_cell", input: { source: code, cell_type: "code" } }); toast(t("asst.inserted")); }
    catch (e) { toast(t("asst.no_notebook"), "err", 6000); console.warn("PBQuant Assistant:", e && e.message); }
  }
  function note(text, kind = "info") { return bubble(kind === "err" ? "err" : "sys", text); }
  function setBusy(v, text = "") {
    busy = v;
    sendBtn.hidden = v; stopBtn.hidden = !v;
    status.textContent = v ? text || t("asst.thinking") : "";
    status.classList.toggle("on", v);
  }
  function paintChips() {
    while (chips.firstChild) chips.firstChild.remove();
    const chip = (key, label) => chips.append(h("span.asst-chip", label, h("button", { type: "button", "aria-label": t("asst.remove"), on: { click: () => { attach[key] = null; paintChips(); } } }, "×")));
    if (attach.selection) chip("selection", t(attach.selection.part ? "asst.chip_sel" : "asst.chip_cell", { n: attach.selection.index, lines: attach.selection.lines }));
    if (attach.error) chip("error", t("asst.chip_err", { n: attach.error.index }));
  }
  function attachSelection(loud) {
    const s = selectionOf(getApp());
    if (!s) { if (loud) toast(t("asst.no_selection"), "err"); return false; }
    attach.selection = s; paintChips(); return true;
  }
  function attachError(loud) {
    const e = lastErrorOf(getApp());
    if (!e) { if (loud) toast(t("asst.no_error"), "err"); return false; }
    attach.error = e; paintChips(); return true;
  }

  // ---- the conversation ----------------------------------------------------------------------------------------------
  async function post(body) {
    abort = new AbortController();
    const headers = { "Content-Type": "application/json", Accept: "application/x-ndjson" };
    const x = xsrf();
    if (x) headers["X-XSRFToken"] = x;
    const r = await fetch(url("/pbquant/api/assistant"), { method: "POST", headers, credentials: "same-origin", cache: "no-store", body: JSON.stringify(body), signal: abort.signal });
    if (!r.ok) {
      let data = null;
      try { data = await r.json(); } catch { data = null; }
      const e = new Error((data && data.error) || `HTTP ${r.status}`);
      e.code = data && data.code; e.status = r.status;
      throw e;
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "", actions = null;
    const handle = (line) => {
      if (!line.trim()) return;
      let ev;
      try { ev = JSON.parse(line); } catch { return; }
      if (ev.session) session = ev.session;
      if (ev.type === "status") status.textContent = ev.text || t("asst.thinking");
      else if (ev.type === "text") answer(ev.text);
      else if (ev.type === "actions") actions = ev.actions || [];
      else if (ev.type === "error") { const e = new Error(ev.error); e.code = ev.code; throw e; }
    };
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n")) >= 0) { handle(buf.slice(0, i)); buf = buf.slice(i + 1); }
    }
    handle(buf);
    return actions;
  }
  function explain(e) {
    if (e && e.name === "AbortError") return note(t("asst.stopped"));
    if (e && e.code === "consent_required") return note(t("asst.need_consent"), "err");
    if (e && e.code === "session_expired") { session = null; return note(t("asst.expired"), "err"); }
    if (e && /ANTHROPIC_API_KEY|sem chave/i.test(e.message || "")) return note(t("asst.need_key"), "err");
    return note((e && e.message) || String(e), "err");
  }
  /** Cards for the actions of an answer; resolves with the results to post once every one is decided and done. */
  function decide(actions) {
    return new Promise((resolve) => {
      const results = new Array(actions.length).fill(null);
      const queue = [];
      let running = false, left = actions.length;
      const box = bubble("acts", h("div.asst-acts-head", t(actions.length === 1 ? "asst.asks_one" : "asst.asks_many", { n: actions.length })));
      const cards = actions.map((a, i) => {
        const src = a.input && typeof a.input.source === "string" ? a.input.source : "";
        const state = h("span.asst-act-state");
        const allow = h("button.btn.sm.primary", { type: "button" }, t("asst.allow"));
        const deny = h("button.btn.sm", { type: "button" }, t("asst.deny"));
        const card = h("div.asst-act", h("div.asst-act-head", icon(ACTION_ICON[a.name] || "info"), h("span.asst-act-title", actionTitle(a)), state),
          src ? h("pre.md-code.asst-act-code", h("code", src)) : null,
          a.name === "read_notebook" ? h("p.asst-act-what", t("asst.read_what")) : null,
          h("div.asst-act-btns", allow, deny));
        const settle = (ok, content, label) => {
          results[i] = { id: a.id, ok, content };
          state.textContent = label; card.classList.add(ok ? "ok" : "no");
          allow.remove(); deny.remove();
          if (--left === 0) resolve(results);
        };
        const run = async () => {
          state.textContent = t("asst.running");
          try { settle(true, await perform(getApp(), a), t("asst.done")); }
          catch (e) { settle(false, "Failed: " + ((e && e.message) || e), t("asst.failed")); }
        };
        const pump = async () => { if (running) return; running = true; while (queue.length) await queue.shift()(); running = false; };
        allow.addEventListener("click", () => { allow.disabled = deny.disabled = true; queue.push(run); pump(); });
        deny.addEventListener("click", () => { allow.disabled = deny.disabled = true; settle(false, "The user denied this action.", t("asst.denied")); });
        box.append(card);
        return { a, allow };
      });
      if (actions.length > 1) box.append(h("div.asst-act-all", h("button.btn.sm", { type: "button", on: { click: (e) => { e.currentTarget.disabled = true; cards.forEach((c) => { if (c.allow.isConnected && !c.allow.disabled) c.allow.click(); }); } } }, t("asst.allow_all"))));
      if (actions.some((a) => a.name === "read_notebook")) {
        const cb = h("input", { type: "checkbox", checked: autoRead });
        cb.addEventListener("change", () => { autoRead = cb.checked; });
        box.append(h("label.asst-auto", cb, t("asst.auto_read")));
        if (autoRead) cards.forEach((c) => { if (c.a.name === "read_notebook") c.allow.click(); });
      }
      scroll();
    });
  }
  async function converse(body) {
    setBusy(true);
    try {
      let actions = await post(body);
      while (actions && actions.length) {
        setBusy(true, t("asst.waiting"));
        const results = await decide(actions);
        setBusy(true);
        actions = await post({ session, lang, results });
      }
    } catch (e) { explain(e); }
    finally { abort = null; setBusy(false); scroll(); }
  }
  function send(text) {
    const q = (text === undefined ? input.value : text).trim();
    if (!q || busy) return;
    const first = log.querySelector(".asst-welcome");
    if (first) first.remove();
    const context = {};
    const p = notebookOf(getApp());
    if (p) context.notebook = p.context.path.split("/").pop();
    if (attach.selection) context.selection = attach.selection.text;
    if (attach.error) context.error = attach.error.text;
    bubble("me", q, attach.selection || attach.error ? h("div.asst-with", [attach.selection && t("asst.with_sel"), attach.error && t("asst.with_err")].filter(Boolean).join(" · ")) : null);
    attach.selection = attach.error = null; paintChips();
    if (text === undefined) input.value = "";
    const body = { text: q, lang, context };
    if (session) body.session = session;
    converse(body);
  }
  function reset() {
    if (busy && abort) abort.abort();
    if (session) fetch(url("/pbquant/api/assistant/forget"), { method: "POST", headers: { "Content-Type": "application/json", "X-XSRFToken": xsrf() }, credentials: "same-origin", body: JSON.stringify({ session }) }).catch(() => {});
    session = null; autoRead = false;
    attach.selection = attach.error = null; paintChips();
    while (log.firstChild) log.firstChild.remove();
    welcome();
  }
  welcome();

  const api = {
    el,
    isOpen: () => !el.hidden,
    open() { el.hidden = false; prefs.set("pbquant.asst", "1"); if (onToggle) onToggle(true); setTimeout(() => input.focus(), 0); },
    close() { el.hidden = true; prefs.set("pbquant.asst", "0"); if (onToggle) onToggle(false); },
    toggle() { if (el.hidden) api.open(); else api.close(); },
    /** Open with a ready question about the active cell (the notebook's context menu: "Explain", "Fix the error"). */
    ask(text, { selection = false, error = false } = {}) {
      api.open();
      if (busy) return;
      if (selection && !attachSelection(true)) return;
      if (error && !attachError(true)) return;
      send(text);
    },
    dispose() { if (abort) abort.abort(); },
  };
  return api;
}
