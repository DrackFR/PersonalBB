// NB (alias QNT; research notebooks): launches marimo / JupyterLab against the local store. (BQNT is PBQuant Desktop, functions/pbquant.ts.)
// The worker only launches an already-installed runner; it never installs anything.
// Laid out after the user's "Quant" reference (37.png): a "Project Library" tab, a toolbar of bordered buttons for what
// NB can really do (open, new from a template, copy the path, refresh), a tree at the left (your notebooks, the
// examples shipped in notebooks/, running servers, then Read me, Packages and the Data catalogue) and the list at the
// right (row numbers, double-click or Enter to open). The worker keeps notebooks as single files in one folder, so the
// "projects" of the reference are notebook files here; it has no delete, duplicate, send or receive.
import "./notebook.css";
import { api, post } from "../api";
import { register } from "../command";
import { big, t } from "../format";
import { packsSection } from "../packs";
import { load, save } from "../state";
import { el, loading, showError, toast } from "../ui";
import type { View } from "../types";

const stamp = (s: number) => new Date(s * 1000).toISOString().slice(0, 16).replace("T", " ");

/** Files shipped in notebooks/ that are not templates: the stdlib API client the README documents. */
const SHIPPED_EXTRA = new Set(["pbb.py"]);

type Node = "mine" | "examples" | "running" | "readme" | "packages" | "catalogue";
const NODE_KEY = "pbb.nb.node";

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

const copy = (text: string) =>
  navigator.clipboard?.writeText(text).then(() => toast(t("Copiado", "Copied")), () => toast(t("Não foi possível copiar", "Could not copy")));

register({
  name: "NB",
  title: ["Notebooks de pesquisa", "Research notebooks"],
  usage: "NB",
  aliases: ["QNT"],
  help: [
    "Abre notebooks marimo (ou JupyterLab) da pasta notebooks/ contra o banco local, em 127.0.0.1 numa porta livre. Os notebooks leem os dados somente-leitura via personalbb_worker.research (prices, facts point-in-time, screen_metrics, macro, ledger, estimates, snapshot). Executor procurado nesta ordem: uvx, uv, python -m marimo, python -m jupyter lab — nada é instalado automaticamente. Biblioteca: seus notebooks, os exemplos da pasta, os servidores em execução, Leia-me, Pacotes (bibliotecas Python opcionais) e o Catálogo de dados (APIDOC, FLDS); duplo clique ou Enter abre o notebook. Alias: QNT. O ambiente integrado (JupyterLab com a biblioteca pql, projetos e apps) é o BQNT.",
    "Opens marimo (or JupyterLab) notebooks from the notebooks/ folder against the local store, on 127.0.0.1 on a free port. Notebooks read data read-only via personalbb_worker.research (prices, point-in-time facts, screen_metrics, macro, ledger, estimates, snapshot). Runner search order: uvx, uv, python -m marimo, python -m jupyter lab — nothing is installed automatically. Library: your notebooks, the folder's examples, running servers, Read me, Packages (optional Python libraries) and the Data catalogue (APIDOC, FLDS); double-click or Enter opens a notebook. Alias: QNT. The integrated environment (JupyterLab with the pql library, projects and apps) is BQNT.",
  ],
  async render(v) {
    loading(v, "worker");
    const refresh = () => v.retail(v.ctx.tails);
    let d: any;
    try {
      d = await api("/api/nb", { signal: v.signal });
    } catch (e) {
      showError(v, e);
      return;
    }
    if (v.signal.aborted) return;
    const shipped = new Set<string>([...d.templates.map((x: any) => x.file).filter(Boolean), ...SHIPPED_EXTRA]);
    const mine = (d.notebooks as any[]).filter((n) => !shipped.has(n.name));
    const examples = (d.notebooks as any[]).filter((n) => shipped.has(n.name));
    const sep = String(d.notebook_dir).includes("\\") ? "\\" : "/";
    const pathOf = (name?: string) => (name ? `${d.notebook_dir}${sep}${name}` : String(d.notebook_dir));

    let node = load<Node>(NODE_KEY, "mine");
    let sel: string | null = null;

    // ---- toolbar: bordered buttons for the actions NB has
    const name = el("input", { class: "field nb-name", type: "text", placeholder: t("nome_do_notebook", "notebook_name"), size: 22, spellcheck: "false" }) as HTMLInputElement;
    const tpl = el("select", { class: "field", title: t("Modelo do novo notebook", "Template of the new notebook") }, d.templates.filter((x: any) => x.available)
      .map((x: any) => el("option", { value: x.id }, `${x.id} — ${x.label}`))) as HTMLSelectElement;
    const create = el("button", { class: "btn", disabled: !d.runner, onclick: () => {
      if (!name.value.trim()) { name.focus(); return toast(t("Informe um nome", "Enter a name")); }
      launch(v, { name: name.value.trim(), new: tpl.value }, refresh);
    } }, t("+ Novo do modelo", "+ New from template"));
    name.addEventListener("keydown", (e) => { if (e.key === "Enter") create.click(); });
    const openBtn = el("button", { class: "btn", disabled: true, title: t("Abrir o notebook escolhido", "Open the chosen notebook"),
                                   onclick: () => { if (sel) launch(v, { name: sel }, refresh); } }, t("Abrir", "Open")) as HTMLButtonElement;
    const copyBtn = el("button", { class: "btn", title: t("Copiar o caminho do notebook escolhido (ou da pasta)", "Copy the chosen notebook's path (or the folder's)"),
                                   onclick: () => copy(pathOf(sel ?? undefined)) }, t("Copiar caminho", "Copy path"));
    // under the Project Library tab, as in the reference (the panel's own toolbar stays empty)
    const bar = el("div", { class: "toolbar" }, openBtn, el("span", { class: "tb-sep" }), name, tpl, create, el("span", { class: "tb-sep" }), copyBtn,
      el("button", { class: "btn", onclick: refresh }, t("Atualizar", "Refresh")));
    v.tool.replaceChildren();
    const paintTool = () => { openBtn.disabled = !sel || !d.runner; };

    // ---- left tree and right pane
    const tree = el("nav", { class: "nb-tree", "aria-label": t("Biblioteca", "Library") });
    const pane = el("div", { class: "nb-pane" });
    const item = (id: Node, label: string, count?: number, cls = "") =>
      el("button", { class: `nb-ti ${cls}${node === id ? " on" : ""}`.trim(), "aria-current": node === id ? "true" : "false",
                     onclick: () => { node = id; save(NODE_KEY, id); sel = null; paint(); } },
        el("span", { class: "nb-tl" }, label), count != null ? el("span", { class: "nb-tc" }, String(count)) : null);
    const paintTree = () => tree.replaceChildren(
      item("mine", t("Meus notebooks", "My notebooks"), mine.length),
      item("examples", t("Exemplos", "Examples"), examples.length),
      item("running", t("Em execução", "Running"), d.servers.length),
      el("div", { class: "nb-tsep" }),
      item("readme", t("Leia-me", "Read me")),
      item("packages", t("Pacotes", "Packages")),
      item("catalogue", t("Catálogo de dados", "Data catalogue")));

    const runnerBox = () => d.runner
      ? el("dl", { class: "kv" },
          el("dt", {}, t("Executor", "Runner")), el("dd", {}, d.runner.label),
          el("dt", {}, t("Pasta", "Folder")), el("dd", {}, el("code", {}, d.notebook_dir)))
      : el("div", { class: "err", role: "alert" },
          el("strong", {}, t("Nenhum executor de notebook encontrado", "No notebook runner found")),
          el("div", {}, t("Instale um (uma vez, fora do terminal) e reabra NB:", "Install one (once, outside the terminal) and reopen NB:")),
          el("div", {}, el("code", {}, d.install.recommended), t(" (recomendado; requer uv)", " (recommended; needs uv)")),
          el("div", {}, t("ou ", "or "), el("code", {}, d.install.pip)),
          el("div", {}, t("uv: ", "uv: "), el("a", { href: d.install.uv, target: "_blank", rel: "noopener noreferrer" }, d.install.uv)));
    const fixtureNote = () => (d.mode === "fixtures" ? el("div", { class: "note" }, t("Modo FIXTURE: use o ticker DEMO3 (sintético).", "FIXTURE mode: use ticker DEMO3 (synthetic).")) : null);

    /** The notebook list: row numbers, name, size and date; click selects, double-click or Enter opens. */
    const list = (rows: any[], empty: string) => {
      const head = el("div", { class: "nb-lh" }, el("span", {}, t("Nome", "Name")),
        el("span", { class: "nb-hint" }, d.runner ? t("Duplo clique ou Enter para abrir", "Double-click or Enter to open") : t("Instale um executor para abrir", "Install a runner to open")));
      if (!rows.length) return el("div", {}, head, el("div", { class: "empty" }, empty));
      const trs = rows.map((r, i) => {
        const tr = el("tr", { tabindex: "0", class: sel === r.name ? "sel" : "", title: pathOf(r.name),
          onclick: () => { sel = r.name; trs.forEach((x) => x.classList.toggle("sel", x === tr)); paintTool(); },
          ondblclick: () => { if (d.runner) launch(v, { name: r.name }, refresh); },
          onkeydown: (e: KeyboardEvent) => {
            if (e.key === "Enter" && d.runner) launch(v, { name: r.name }, refresh);
            else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              const next = trs[i + (e.key === "ArrowDown" ? 1 : -1)];
              if (next) { next.focus(); next.click(); }
            }
          } },
          el("td", { class: "rn" }, `${i + 1})`), el("td", {}, r.name),
          el("td", { class: "n muted" }, `${big(r.bytes)}B`), el("td", { class: "n muted" }, stamp(r.modified))) as HTMLTableRowElement;
        return tr;
      });
      return el("div", {}, head, el("table", { class: "grid nb-list" }, el("tbody", {}, ...trs)));
    };

    const servers = () => {
      if (!d.servers.length) return el("div", { class: "empty" }, t("Nenhum servidor ativo", "No server running"));
      return el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, ...["Notebook", t("Executor", "Runner"), t("Porta", "Port"), "PID", t("Estado", "State"), t("Início", "Started"), "URL", ""]
          .map((h, i) => el("th", { class: i === 2 || i === 3 ? "n" : "" }, h)))),
        el("tbody", {}, ...d.servers.map((r: any) => el("tr", {},
          el("td", {}, r.notebook), el("td", {}, r.runner), el("td", { class: "n" }, String(r.port)), el("td", { class: "n" }, String(r.pid)),
          el("td", { class: r.listening ? "up" : "muted" }, r.listening ? t("no ar", "up") : t("iniciando…", "starting…")),
          el("td", { class: "muted" }, r.started_at),
          el("td", {}, el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); openUrl(r.url); } }, String(r.url).replace(/([?&](access_token|token)=)[^&]+/, "$1…"))),
          el("td", {}, el("button", { class: "btn sm", onclick: async () => {
            try {
              await post("/api/nb/stop", { pid: r.pid });
              toast(t(`PID ${r.pid} encerrado`, `PID ${r.pid} stopped`));
            } catch (err) {
              toast((err as Error).message);
            }
            refresh();
          } }, t("Parar", "Stop")))))));
    };

    const paintPane = async () => {
      const gen = ++paintGen;
      if (node === "mine") {
        pane.replaceChildren(d.runner ? "" : runnerBox(),
          list(mine, t("Nenhum notebook seu ainda: dê um nome e use + Novo do modelo, ou abra um dos Exemplos.",
                       "No notebook of yours yet: type a name and use + New from template, or open one of the Examples.")), fixtureNote() ?? "");
      } else if (node === "examples") {
        pane.replaceChildren(d.runner ? "" : runnerBox(), list(examples, t("Nenhum notebook em notebooks/", "No notebooks in notebooks/")),
          el("div", { class: "note" }, t("Exemplos que acompanham o PersonalBB na pasta notebooks/; também servem de modelo para + Novo do modelo. pbb.py é o cliente da API local usado pelos notebooks.",
                                         "Examples shipped with PersonalBB in the notebooks/ folder; they are also the templates of + New from template. pbb.py is the local API client the notebooks use.")));
      } else if (node === "running") {
        pane.replaceChildren(servers(), el("div", { class: "note" }, t("Servidores continuam após fechar o painel; pare-os aqui.", "Servers keep running after the panel closes; stop them here.")));
      } else if (node === "readme") {
        pane.replaceChildren(el("div", { class: "sect" }, t("Leia-me", "Read me")), runnerBox(),
          el("p", { class: "nb-p" }, t("Abre notebooks marimo (ou JupyterLab) da pasta notebooks/ contra o banco local, em 127.0.0.1 numa porta livre. Executor procurado nesta ordem: uvx, uv, python -m marimo, python -m jupyter lab — nada é instalado automaticamente.",
                                       "Opens marimo (or JupyterLab) notebooks from the notebooks/ folder against the local store, on 127.0.0.1 on a free port. Runner search order: uvx, uv, python -m marimo, python -m jupyter lab — nothing is installed automatically.")),
          el("div", { class: "note" }, t(
            "Dados somente-leitura (o notebook não altera o banco). Use research.snapshot(caminho) para gravar um manifesto reprodutível (contagens, último ingested_at, SHA do git). Servidores continuam após fechar o painel; pare-os aqui.",
            "Read-only data (notebooks cannot change the store). Use research.snapshot(path) to write a reproducibility manifest (row counts, last ingested_at, git SHA). Servers keep running after the panel closes; stop them here.")),
          el("div", { class: "note" }, t("Duas formas de ler dados: personalbb_worker.research lê o banco SQLite direto (somente leitura, funciona com o worker parado); pbb (notebooks/pbb.py) chama a API do worker em execução. Detalhes em notebooks/README.md.",
                                         "Two ways to read data: personalbb_worker.research reads the SQLite store directly (read-only, works with the worker stopped); pbb (notebooks/pbb.py) calls the running worker's API. Details in notebooks/README.md.")),
          fixtureNote() ?? "");
      } else if (node === "packages") {
        pane.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div")));
        const sec = await packsSection(() => { if (node === "packages") void paintPane(); }, v.signal);
        if (gen !== paintGen || v.signal.aborted) return;
        pane.replaceChildren(sec ?? el("div", { class: "empty" }, t("Este worker não informa os pacotes (/api/packs).", "This worker does not report packs (/api/packs).")),
          el("div", { class: "note" }, t("Pacotes do PersonalBB (bibliotecas Python opcionais). Os notebooks usam o Python do executor (uv/marimo), não estes pacotes.",
                                         "PersonalBB's packs (optional Python libraries). Notebooks use the runner's Python (uv/marimo), not these packs.")),
          el("div", { class: "nb-acts" }, el("button", { class: "btn", onclick: () => v.run("SOURCES") }, t("Abrir SOURCES", "Open SOURCES"))));
      } else {
        pane.replaceChildren(el("div", { class: "sect" }, t("Catálogo de dados", "Data catalogue")),
          el("p", { class: "nb-p" }, t("O que o seu código pode ler: as rotas da API local (pbb.get/pbb.bdh/pbb.bdp nos notebooks) e os campos BDP/BDH/BDS.",
                                       "What your code can read: the local API's routes (pbb.get/pbb.bdh/pbb.bdp in notebooks) and the BDP/BDH/BDS fields.")),
          el("div", { class: "nb-acts" },
            el("button", { class: "btn", onclick: () => v.run("APIDOC") }, el("span", { class: "mn" }, "APIDOC"), t(" Documentação da API local", " Local API documentation")),
            el("button", { class: "btn", onclick: () => v.run("FLDS") }, el("span", { class: "mn" }, "FLDS"), t(" Campos de dados", " Data fields"))));
      }
    };
    let paintGen = 0;
    const paint = () => { paintTree(); paintTool(); void paintPane(); };

    v.body.replaceChildren(el("div", { class: "nb" },
      el("div", { class: "tabs", role: "tablist" }, el("button", { class: "tab on", role: "tab", "aria-selected": "true" }, t("Biblioteca de projetos", "Project Library"))),
      bar,
      el("div", { class: "nb-main" }, tree, pane)));
    paint();
    v.status({ source: d.runner ? d.runner.label : t("sem executor", "no runner"), badge: d.runner ? "fresh" : "error",
               badgeText: d.runner ? "ok" : t("instalar", "install") });
  },
});
