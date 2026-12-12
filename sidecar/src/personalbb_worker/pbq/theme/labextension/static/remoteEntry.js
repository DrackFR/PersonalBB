/* PBQuant Desktop's JupyterLab extension, written by hand (no build step).

   JupyterLab only reads a settings schema that belongs to a registered plugin, and the "Project" menu is declared in
   such a schema (schemas/pbquant/menus.json, key "jupyter.lab.menus"). This file is the smallest container JupyterLab
   accepts as a prebuilt extension: it registers the plugin "pbquant:menus". The menu's commands are registered by the
   project window (pbquant_ext/static/frames.js).

   Its activation also loads pbqwidgets.js from this folder (the browser half of pql.ui: list drops from the terminal,
   clickable grids and charts; docs/pbquant-lists.md) and hands it the application, which it needs to insert a cell
   when a list is dropped on a notebook. */
(function () {
  var here = (document.currentScript && document.currentScript.src) || "";
  var widgetsUrl = here ? here.replace(/remoteEntry(\.[^/]*)?\.js(\?.*)?$/, "pbqwidgets.js") : "";
  function loadWidgets(app) {
    if (window.__pbqWidgets) { if (window.__pbqWidgets.attach) window.__pbqWidgets.attach(app); return; }
    if (!widgetsUrl) return;
    var s = document.createElement("script");
    s.src = widgetsUrl;
    s.onload = function () { if (window.__pbqWidgets && window.__pbqWidgets.attach) window.__pbqWidgets.attach(app); };
    document.head.appendChild(s);
  }
  var plugin = { id: "pbquant:menus", description: "PBQuant Desktop: Project menu, list drops and pql.ui", autoStart: true,
                 activate: function (app) { try { loadWidgets(app); } catch (e) { console.warn("pbquant widgets:", e); } } };
  var modules = { "./extension": function () { return { __esModule: true, default: plugin }; } };
  window._JUPYTERLAB = window._JUPYTERLAB || {};
  window._JUPYTERLAB["pbquant"] = {
    init: function () {},
    get: function (name) {
      return modules[name] ? Promise.resolve(modules[name]) : Promise.reject(new Error("pbquant: no module " + name));
    }
  };
})();
