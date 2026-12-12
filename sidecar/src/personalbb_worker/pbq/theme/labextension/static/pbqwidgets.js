/* PBQuant Desktop: the browser half of pql.ui (docs/pbquant-lists.md), with no build step and no dependency.

   Loaded twice, idempotently: by the JupyterLab extension (remoteEntry.js, activate) and by the page template of published
   apps (pbq/theme/voila.html.j2). It needs nothing from JupyterLab except, for one feature, the application object.

   1. List drops. A list dragged from the terminal (the list handle of a panel, docs/pbquant-lists.md) carries
      text/pbb-list (JSON), text/pbb-ticker (one security) and text/plain (one id per line).
      - on a pql.ui.ListField (.pbq-listfield): its text box gets the ids, one per line (Ctrl or Shift: appended);
      - on any other ipywidgets text box: the same, for a list payload (plain text keeps the browser's own drop);
      - on a notebook, outside editors and widgets (JupyterLab only): a new code cell below the cell under the pointer,
        with the list as a Python literal.
   2. Grids and matrices of pql.ui (.pbq-grid): a click on a row (tr[data-key]), a header (th[data-col]) or a cell
      (td[data-cell]) is sent to Python through the widget's hidden channel (.pbq-chan input) as "verb|arg|n".
      Arrow keys move the selection. Rows with data-sec drag that security; the grid's list handle (.pbq-listhandle,
      data-list = the payload) drags all its rows, back into the terminal.
   3. Clickable charts (.pbq-plotclick): plotly_click on a figure inside it is sent as "click|<json>|n".

   Python never trusts the text it receives: pql.ui parses every message and ignores what it does not expect. */
(function (root) {
  "use strict";
  var PBB_LIST = "text/pbb-list", PBB_TICKER = "text/pbb-ticker";
  var ID_RE = /^[A-Za-z0-9^][A-Za-z0-9.\-:^_/=]{0,63}$/;

  // ------------------------------------------------------------------ pure helpers (also run by the unit tests)
  function cleanId(s) {
    var id = String(s).trim().replace(/^["'`]+|["'`,;]+$/g, "");
    return ID_RE.test(id) ? id : null;
  }

  function parseIds(text) {
    var out = [], seen = {};
    var lines = String(text || "").split(/\r?\n/);
    var tabbed = lines.filter(function (l) { return l.indexOf("\t") >= 0; }).length >= Math.max(2, lines.length / 2);
    lines.forEach(function (line) {
      var parts = tabbed ? [line.split("\t")[0]] : line.split(/[,;\t ]+/);
      parts.forEach(function (p) {
        var id = p && cleanId(p);
        if (id && !seen[id.toUpperCase()] && out.length < 2000) { seen[id.toUpperCase()] = 1; out.push(id); }
      });
    });
    return out;
  }

  /** {ids, meta} from what a drop offers; null when it holds nothing we read. `plain`: accept text/plain. */
  function readDrop(types, get, plain) {
    types = Array.prototype.slice.call(types || []);
    if (types.indexOf(PBB_LIST) >= 0) {
      try {
        var d = JSON.parse(get(PBB_LIST));
        if (d && d.v === 1 && Array.isArray(d.items)) {
          var ids = parseIds(d.items.map(function (x) { return typeof x === "string" ? x : (x && x.id) || ""; }).join("\n"));
          if (ids.length) return { ids: ids, meta: { source: String(d.source || "").slice(0, 24), title: String(d.title || "").slice(0, 120),
                                                     kind: String(d.kind || "mixed").slice(0, 12), count: ids.length } };
        }
      } catch (e) { /* not ours */ }
    }
    if (types.indexOf(PBB_TICKER) >= 0) {
      var one = cleanId(get(PBB_TICKER));
      if (one) return { ids: [one], meta: { source: "", title: one, kind: "mixed", count: 1 } };
    }
    if (plain && types.indexOf("text/plain") >= 0) {
      var p = parseIds(get("text/plain"));
      if (p.length) return { ids: p, meta: { source: "", title: "", kind: "mixed", count: p.length } };
    }
    return null;
  }

  /** New text of a field after a drop: replace, or append the ids not there yet. */
  function mergeText(old, ids, append, multiline) {
    var sep = multiline ? "\n" : ", ";
    if (!append) return ids.join(sep);
    var have = parseIds(old), seen = {};
    have.forEach(function (x) { seen[x.toUpperCase()] = 1; });
    var add = ids.filter(function (x) { return !seen[x.toUpperCase()]; });
    return have.concat(add).join(sep);
  }

  function pyLiteral(ids, meta) {
    var q = ids.map(function (x) { return JSON.stringify(x); });
    var rows = [];
    for (var i = 0; i < q.length; i += 8) rows.push(q.slice(i, i + 8).join(", "));
    var body = q.length <= 8 ? q.join(", ") : "\n    " + rows.join(",\n    ") + ",\n";
    var note = [meta && meta.source, meta && meta.title !== meta.source ? meta.title : ""].filter(Boolean).join(" · ").replace(/\s+/g, " ");
    return "lista = [" + body + "]" + (note ? "  # " + note : "");
  }

  var api = { cleanId: cleanId, parseIds: parseIds, readDrop: readDrop, mergeText: mergeText, pyLiteral: pyLiteral };
  if (typeof module === "object" && module.exports) { module.exports = api; return; } // node: the tests stop here
  if (root.__pbqWidgets) return; // loaded already (JupyterLab and Voilà may both load this file)
  root.__pbqWidgets = api;
  var doc = root.document;

  // ------------------------------------------------------------------ channel to Python
  var seq = 0;
  function send(box, verb, arg) {
    var chan = box && box.querySelector(".pbq-chan input, .pbq-chan textarea");
    if (!chan) return false;
    chan.value = verb + "|" + arg + "|" + (++seq);
    chan.dispatchEvent(new Event("input", { bubbles: true }));
    chan.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  function setField(input, text) {
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    input.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  // ------------------------------------------------------------------ 1. list drops
  function fieldOf(target) {
    var t = target && target.closest ? target : null;
    if (!t) return null;
    var lf = t.closest(".pbq-listfield");
    if (lf) return { box: lf, input: lf.querySelector("textarea, input[type=text], input:not([type])"), ours: true };
    var any = t.closest(".widget-textarea, .widget-text, .jupyter-widgets.widget-inline-hbox");
    var input = any && any.querySelector("textarea, input[type=text], input:not([type])");
    return input ? { box: any, input: input, ours: false } : null;
  }

  function hasList(dt) {
    var ty = Array.prototype.slice.call((dt && dt.types) || []);
    return ty.indexOf(PBB_LIST) >= 0 || ty.indexOf(PBB_TICKER) >= 0;
  }

  doc.addEventListener("dragover", function (e) {
    var f = fieldOf(e.target);
    var dt = e.dataTransfer;
    if (f && f.input && (f.ours || hasList(dt))) {
      e.preventDefault();
      if (dt) dt.dropEffect = "copy";
      f.box.classList.add("pbq-drop-over");
      return;
    }
    if (hasList(dt) && notebookTarget(e.target)) {
      e.preventDefault();
      if (dt) dt.dropEffect = "copy";
    }
  }, true);

  doc.addEventListener("dragleave", function (e) {
    var f = fieldOf(e.target);
    if (f && !f.box.contains(e.relatedTarget)) f.box.classList.remove("pbq-drop-over");
  }, true);

  doc.addEventListener("drop", function (e) {
    var dt = e.dataTransfer;
    if (!dt) return;
    var f = fieldOf(e.target);
    if (f && f.input) {
      f.box.classList.remove("pbq-drop-over");
      var got = readDrop(dt.types, function (k) { return dt.getData(k); }, f.ours);
      if (!got) return; // plain text on a field that is not ours: the browser's own drop
      e.preventDefault();
      e.stopPropagation();
      var append = e.ctrlKey || e.shiftKey || f.box.classList.contains("pbq-append");
      setField(f.input, mergeText(f.input.value, got.ids, append, f.input.tagName === "TEXTAREA"));
      if (f.ours) send(f.box, "drop", JSON.stringify(got.meta));
      flash(f.box);
      return;
    }
    var nb = hasList(dt) && notebookTarget(e.target);
    if (nb) {
      var list = readDrop(dt.types, function (k) { return dt.getData(k); }, false);
      if (!list) return;
      e.preventDefault();
      e.stopPropagation();
      insertCell(e.target, pyLiteral(list.ids, list.meta));
    }
  }, true);

  function flash(box) {
    box.classList.add("pbq-drop-done");
    setTimeout(function () { box.classList.remove("pbq-drop-done"); }, 700);
  }

  // The notebook (JupyterLab only): not an editor, a widget or an output.
  function notebookTarget(t) {
    if (!app || !t || !t.closest) return null;
    var nb = t.closest(".jp-Notebook");
    if (!nb || t.closest(".cm-editor, .jupyter-widgets, .jp-OutputArea-output, .pbq-grid")) return null;
    return nb;
  }

  function insertCell(target, code) {
    var panel = app.shell && app.shell.currentWidget;
    var nb = panel && panel.content;
    if (!nb || !nb.widgets) return;
    var cellEl = target.closest(".jp-Cell");
    var index = cellEl ? nb.widgets.findIndex(function (w) { return w.node === cellEl; }) : nb.widgets.length - 1;
    if (index >= 0) nb.activeCellIndex = index;
    Promise.resolve(app.commands.execute("notebook:insert-cell-below")).then(function () {
      var cell = nb.activeCell;
      if (cell && cell.model && cell.model.sharedModel) {
        if (cell.model.type !== "code") return;
        cell.model.sharedModel.setSource(code);
      }
    });
  }

  // ------------------------------------------------------------------ 2. grids
  doc.addEventListener("click", function (e) {
    var t = e.target;
    if (!t || !t.closest) return;
    var grid = t.closest(".pbq-grid");
    if (!grid) return;
    var th = t.closest("th[data-col]");
    if (th && grid.contains(th)) { send(grid, "sort", th.getAttribute("data-col")); return; }
    var td = t.closest("td[data-cell]");
    if (td && grid.contains(td)) { mark(grid, td, "pbq-cell-on"); send(grid, "cell", td.getAttribute("data-cell")); return; }
    var tr = t.closest("tr[data-key]");
    if (tr && grid.contains(tr)) { mark(grid, tr, "pbq-row-on"); send(grid, "select", tr.getAttribute("data-key")); }
  }, true);

  function mark(grid, node, cls) {
    Array.prototype.forEach.call(grid.querySelectorAll("." + cls), function (x) { x.classList.remove(cls); });
    node.classList.add(cls);
  }

  doc.addEventListener("keydown", function (e) {
    var grid = e.target && e.target.closest && e.target.closest(".pbq-grid .pbq-gridwrap");
    if (!grid || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
    var box = grid.closest(".pbq-grid");
    var rows = Array.prototype.slice.call(box.querySelectorAll("tr[data-key]"));
    if (!rows.length) return;
    var at = rows.findIndex(function (r) { return r.classList.contains("pbq-row-on"); });
    var next = rows[Math.max(0, Math.min(rows.length - 1, at + (e.key === "ArrowDown" ? 1 : -1)))];
    e.preventDefault();
    mark(box, next, "pbq-row-on");
    next.scrollIntoView({ block: "nearest" });
    send(box, "select", next.getAttribute("data-key"));
  }, true);

  // rows and the list handle are draggable: back into the terminal (or another notebook field)
  doc.addEventListener("mouseover", function (e) {
    var n = e.target && e.target.closest && e.target.closest(".pbq-grid tr[data-sec], .pbq-listhandle[data-list]");
    if (n && !n.hasAttribute("draggable")) n.setAttribute("draggable", "true");
  }, true);

  doc.addEventListener("dragstart", function (e) {
    var t = e.target && e.target.closest ? e.target : null;
    if (!t || !e.dataTransfer) return;
    var handle = t.closest(".pbq-listhandle[data-list]");
    if (handle) {
      try {
        var d = JSON.parse(handle.getAttribute("data-list"));
        d.at = new Date().toISOString();
        var ids = (d.items || []).map(function (x) { return x.id; });
        e.dataTransfer.setData(PBB_LIST, JSON.stringify(d));
        e.dataTransfer.setData("text/plain", ids.join("\n"));
        if (ids.length === 1) e.dataTransfer.setData(PBB_TICKER, ids[0]);
        e.dataTransfer.effectAllowed = "copy";
      } catch (err) { e.preventDefault(); }
      return;
    }
    var row = t.closest(".pbq-grid tr[data-sec]");
    if (row) {
      var sec = cleanId(row.getAttribute("data-sec"));
      if (!sec) return;
      e.dataTransfer.setData(PBB_TICKER, sec);
      e.dataTransfer.setData("text/plain", sec);
      e.dataTransfer.effectAllowed = "copy";
    }
  }, true);

  // ------------------------------------------------------------------ 3. clickable charts
  function hookPlots() {
    Array.prototype.forEach.call(doc.querySelectorAll(".pbq-plotclick .js-plotly-plot"), function (gd) {
      if (gd.__pbqHooked || typeof gd.on !== "function") return;
      gd.__pbqHooked = true;
      gd.on("plotly_click", function (ev) {
        var p = ev && ev.points && ev.points[0];
        if (!p) return;
        var box = gd.closest(".pbq-plotclick");
        var msg = { x: p.x, y: p.y, z: p.z === undefined ? null : p.z, curve: p.curveNumber, point: p.pointNumber,
                    text: typeof p.text === "string" ? p.text.slice(0, 200) : null,
                    custom: p.customdata === undefined ? null : p.customdata };
        try { send(box, "click", JSON.stringify(msg)); } catch (err) { /* a value JSON cannot hold */ }
      });
      gd.classList.add("pbq-clickable");
    });
  }
  var pending = 0;
  new MutationObserver(function () {
    if (pending) return;
    pending = setTimeout(function () { pending = 0; hookPlots(); }, 150);
  }).observe(doc.documentElement, { childList: true, subtree: true });
  // plotly adds .on() a moment after the div appears
  setInterval(hookPlots, 1500);

  // ------------------------------------------------------------------ JupyterLab hook
  var app = null;
  api.attach = function (jupyterApp) { app = jupyterApp || null; };
})(typeof window !== "undefined" ? window : this);
