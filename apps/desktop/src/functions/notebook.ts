// NB (BQuant-style research notebooks): launches marimo / JupyterLab against the local store.
// The worker only launches an already-installed runner; it never installs anything.
import { api, post } from "../api";
import { register } from "../command";
import { big, t } from "../format";
import { el, loading, showError, table, toast, type Col } from "../ui";
import type { View } from "../types";

const stamp = (s: number) => new Date(s * 1000).toISOString().slice(0, 16).replace("T", " ");

function openUrl(url: string) {
  // Tauri webviews may block popups; fall back to copying the URL.
  // (no "noopener" feature: it makes window.open return null even on success)
  const w = window.open(url, "_blank");
  if (w) w.opener = null;
  else navigator.clipboard?.writeText(url).then(() => toast(t("URL copiada — abra no navegador", "URL copied — open it in a browser")));
}

async function launch(v: View, body: Record<string, unknown>, refresh: () => void) {
  toast(t("Iniciando notebook…", "Starting notebook…"));
  try {
    const r = await post("/api/nb/open", body);
    toast(t(`${r.notebook} em 127.0.0.1:${r.port} (PID ${r.pid})`, `${r.notebook} on 127.0.0.1:${r.port} (PID ${r.pid})`), 6000);
    // marimo needs a moment to bind; open after a short delay so the first load does not fail.
    setTimeout(() => openUrl(r.url), 2500);
  } catch (e) {
    showError(v, e);
    return;
  }
  refresh();
}

register({
  name: "NB",
  title: ["Notebooks de pesquisa", "Research notebooks"],
  usage: "NB",
  aliases: ["BQNT"],
  help: [
    "Abre notebooks marimo (ou JupyterLab) da pasta notebooks/ contra o banco local, em 127.0.0.1 numa porta livre. Os notebooks leem os dados somente-leitura via personalbb_worker.research (prices, facts point-in-time, screen_metrics, macro, ledger, estimates, snapshot). Executor procurado nesta ordem: uvx, uv, python -m marimo, python -m jupyter lab — nada é instalado automaticamente.",
    "Opens marimo (or JupyterLab) notebooks from the notebooks/ folder against the local store, on 127.0.0.1 on a free port. Notebooks read data read-only via personalbb_worker.research (prices, point-in-time facts, screen_metrics, macro, ledger, estimates, snapshot). Runner search order: uvx, uv, python -m marimo, python -m jupyter lab — nothing is installed automatically.",
  ],
  async render(v) {
    loading(v, "worker");
    const refresh = () => v.retail(v.ctx.tails);
    try {
      const d = await api("/api/nb", { signal: v.signal });
      const runner = d.runner
        ? el("dl", { class: "kv" },
            el("dt", {}, t("Executor", "Runner")), el("dd", {}, d.runner.label),
            el("dt", {}, t("Pasta", "Folder")), el("dd", {}, el("code", {}, d.notebook_dir)))
        : el("div", { class: "err", role: "alert" },
            el("strong", {}, t("Nenhum executor de notebook encontrado", "No notebook runner found")),
            el("div", {}, t("Instale um (uma vez, fora do terminal) e reabra NB:", "Install one (once, outside the terminal) and reopen NB:")),
            el("div", {}, el("code", {}, d.install.recommended), t(" (recomendado; requer uv)", " (recommended; needs uv)")),
            el("div", {}, t("ou ", "or "), el("code", {}, d.install.pip)),
            el("div", {}, t("uv: ", "uv: "), el("a", { href: d.install.uv, target: "_blank", rel: "noopener noreferrer" }, d.install.uv)));

      const nbCols: Col<any>[] = [
        { key: "name", label: t("Notebook", "Notebook") },
        { key: "bytes", label: t("Tamanho", "Size"), num: true, fmt: (x) => `${big(x)}B` },
        { key: "modified", label: t("Modificado", "Modified"), fmt: (x) => stamp(x) },
        { key: "open", label: "", fmt: (_x, r) => el("button", { class: "btn primary", disabled: !d.runner,
            onclick: (e: Event) => { e.stopPropagation(); launch(v, { name: r.name }, refresh); } }, t("Abrir", "Open")) },
      ];

      const name = el("input", { type: "text", placeholder: t("nome_do_notebook", "notebook_name"), size: 22, spellcheck: "false" }) as HTMLInputElement;
      const tpl = el("select", {}, d.templates.filter((x: any) => x.available)
        .map((x: any) => el("option", { value: x.id }, `${x.id} — ${x.label}`))) as HTMLSelectElement;
      const create = el("button", { class: "btn", disabled: !d.runner, onclick: () => {
        if (!name.value.trim()) return toast(t("Informe um nome", "Enter a name"));
        launch(v, { name: name.value.trim(), new: tpl.value }, refresh);
      } }, t("Novo do modelo", "New from template"));
      v.tool.replaceChildren(name, tpl, create,
        el("button", { class: "btn", onclick: refresh }, t("Atualizar", "Refresh")));

      const srvCols: Col<any>[] = [
        { key: "notebook", label: "Notebook" },
        { key: "runner", label: t("Executor", "Runner") },
        { key: "port", label: t("Porta", "Port"), num: true },
        { key: "pid", label: "PID", num: true },
        { key: "listening", label: t("Estado", "State"), fmt: (x) => (x ? t("no ar", "up") : t("iniciando…", "starting…")) },
        { key: "started_at", label: t("Início", "Started") },
        { key: "url", label: "URL", fmt: (x) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); openUrl(x); } },
            x.replace(/([?&](access_token|token)=)[^&]+/, "$1…")) },
        { key: "stop", label: "", fmt: (_x, r) => el("button", { class: "btn", onclick: async (e: Event) => {
            e.stopPropagation();
            try {
              await post("/api/nb/stop", { pid: r.pid });
              toast(t(`PID ${r.pid} encerrado`, `PID ${r.pid} stopped`));
            } catch (err) {
              toast((err as Error).message);
            }
            refresh();
          } }, t("Parar", "Stop")) },
      ];

      v.body.replaceChildren(
        runner,
        el("h3", {}, t("Notebooks", "Notebooks")),
        d.notebooks.length ? table(d.notebooks, nbCols)
          : el("div", { class: "empty" }, t("Nenhum notebook em notebooks/", "No notebooks in notebooks/")),
        el("h3", {}, t("Servidores em execução", "Running servers")),
        d.servers.length ? table(d.servers, srvCols)
          : el("div", { class: "empty" }, t("Nenhum servidor ativo", "No server running")),
        el("div", { class: "note" }, t(
          "Dados somente-leitura (o notebook não altera o banco). Use research.snapshot(caminho) para gravar um manifesto reprodutível (contagens, último ingested_at, SHA do git). Servidores continuam após fechar o painel; pare-os aqui.",
          "Read-only data (notebooks cannot change the store). Use research.snapshot(path) to write a reproducibility manifest (row counts, last ingested_at, git SHA). Servers keep running after the panel closes; stop them here.")),
        d.mode === "fixtures" ? el("div", { class: "note" }, t("Modo FIXTURE: use o ticker DEMO3 (sintético).", "FIXTURE mode: use ticker DEMO3 (synthetic).")) : "");
      v.status({ source: d.runner ? d.runner.label : t("sem executor", "no runner"), badge: d.runner ? "fresh" : "error",
                 badgeText: d.runner ? "ok" : t("instalar", "install") });
    } catch (e) {
      showError(v, e);
    }
  },
});
