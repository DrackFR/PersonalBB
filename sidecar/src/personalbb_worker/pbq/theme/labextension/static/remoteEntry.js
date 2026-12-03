/* PBQuant Desktop's JupyterLab extension, written by hand (no build step).

   JupyterLab only reads a settings schema that belongs to a registered plugin, and the "Project" menu is declared in
   such a schema (schemas/pbquant/menus.json, key "jupyter.lab.menus"). This file is the smallest container JupyterLab
   accepts as a prebuilt extension: it registers the plugin "pbquant:menus", which does nothing by itself. The menu's
   commands are registered by the project window (pbquant_ext/static/frames.js). */
(function () {
  var plugin = { id: "pbquant:menus", description: "PBQuant Desktop: Project menu", autoStart: true, activate: function () {} };
  var modules = { "./extension": function () { return { __esModule: true, default: plugin }; } };
  window._JUPYTERLAB = window._JUPYTERLAB || {};
  window._JUPYTERLAB["pbquant"] = {
    init: function () {},
    get: function (name) {
      return modules[name] ? Promise.resolve(modules[name]) : Promise.reject(new Error("pbquant: no module " + name));
    }
  };
})();
