// MCP: setup panel of the PersonalBB MCP bridge (OB-4.3, docs/mcp.md). It shows what the bridge is, ready-to-copy
// client snippets, whether the worker's /api/mcp endpoints answer, and the log of recent bridge calls.
// The app never edits a client's config file: the user copies the snippet.
import { api, ApiError, workerAddr } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import type { View } from "../types";
import { el, fill, table, tableExport, toast, type Col } from "../ui";

const INSTALLED_PY = "<install folder>\\python\\python.exe";
const REPO = "C:\\path\\to\\PersonalBB\\repo";

/** How the worker says the bridge starts on this computer (GET /api/mcp/log → launch, with the worker's port). */
interface Launch { python: string; module: string; pythonpath: string; port?: number }

/** Worker URL for the snippets: only a non-default port needs PERSONALBB_WORKER_URL. Dev/test windows reach the
 *  worker through the proxy (workerAddr() is ""), so the port the worker reports is the one that counts. */
function workerUrl(launch: Launch | null): string | null {
  const addr = workerAddr();
  const port = typeof launch?.port === "number" ? launch.port : addr ? Number(addr.split(":").pop()) : 18100;
  return Number.isFinite(port) && port > 0 && port !== 18100 ? `http://127.0.0.1:${port}` : null;
}

function snippets(launch: Launch | null): { key: string; label: [string, string]; text: string; note: [string, string] }[] {
  const url = workerUrl(launch);
  const env = url ? { PERSONALBB_WORKER_URL: url } : undefined;
  const urlArg = url ? ` -e PERSONALBB_WORKER_URL=${url}` : "";
  const desktop = (server: Record<string, unknown>) => JSON.stringify({ mcpServers: { personalbb: server } }, null, 2);
  // same env as the JSON: a source checkout's python finds personalbb_worker only through PYTHONPATH
  const hereCode = launch ? `claude mcp add personalbb -e PYTHONPATH="${launch.pythonpath}"${urlArg} -- "${launch.python}" -m ${launch.module}` : "";
  const here = launch ? [{
    key: "here", label: ["Claude Desktop (este computador)", "Claude Desktop (this computer)"] as [string, string],
    text: desktop({ command: launch.python, args: ["-m", launch.module], env: { PYTHONPATH: launch.pythonpath, ...(env ?? {}) } }),
    note: ["Caminhos reais desta instalação, informados pelo worker: cole em Claude Desktop → Settings → Developer → Edit Config (claude_desktop_config.json). Se já houver \"mcpServers\", acrescente só a entrada \"personalbb\". Reinicie o Claude Desktop. Para o Claude Code: " + hereCode,
           "Real paths of this installation, reported by the worker: paste into Claude Desktop → Settings → Developer → Edit Config (claude_desktop_config.json). If \"mcpServers\" already exists, add only the \"personalbb\" entry. Restart Claude Desktop. For Claude Code: " + hereCode] as [string, string],
  }] : [];
  return [
    ...here,
    {
      key: "desktop", label: ["Claude Desktop (app instalado)", "Claude Desktop (installed app)"],
      text: desktop({ command: INSTALLED_PY, args: ["-m", "personalbb_worker.mcp_server"], ...(env ? { env } : {}) }),
      note: ["Claude Desktop → Settings → Developer → Edit Config (claude_desktop_config.json). Troque <install folder> pela pasta onde o PersonalBB foi instalado (o python.exe fica na pasta python\\ ao lado do PersonalBB.exe); com o worker aberto, a opção \"este computador\" já traz o caminho certo. Se já houver \"mcpServers\", acrescente só a entrada \"personalbb\". Reinicie o Claude Desktop.",
             "Claude Desktop → Settings → Developer → Edit Config (claude_desktop_config.json). Replace <install folder> with the folder PersonalBB was installed to (python.exe is in the python\\ folder next to PersonalBB.exe); with the worker running, the \"this computer\" option already has the right path. If \"mcpServers\" already exists, add only the \"personalbb\" entry. Restart Claude Desktop."],
    },
    {
      key: "desktop-src", label: ["Claude Desktop (código-fonte)", "Claude Desktop (source checkout)"],
      text: desktop({ command: "python", args: ["-m", "personalbb_worker.mcp_server"],
                      env: { PYTHONPATH: `${REPO}\\sidecar\\src`, ...(env ?? {}) } }),
      note: ["Para quem roda o PersonalBB a partir do repositório: ajuste o caminho do PYTHONPATH.",
             "For a source checkout: adjust the PYTHONPATH path."],
    },
    {
      key: "code", label: ["Claude Code", "Claude Code"],
      text: [
        `claude mcp add personalbb${urlArg} -- python ${REPO.replace(/\\/g, "/")}/scripts/pbb_mcp.py`,
        `claude mcp add personalbb${urlArg} -- "${INSTALLED_PY}" -m personalbb_worker.mcp_server`,
      ].join("\n"),
      note: ["Primeira linha: código-fonte; segunda: app instalado (troque <install folder>). Rode só uma. Depois, \"claude mcp list\" mostra se conectou.",
             "First line: source checkout; second: installed app (replace <install folder>). Run only one. Then \"claude mcp list\" shows whether it connected."],
    },
  ];
}

const preStyle = {
  margin: "0", padding: "6px 8px", background: "var(--bg-raised)", color: "var(--text-primary)",
  border: "1px solid var(--border)", font: "12px var(--mono, Consolas, monospace)", whiteSpace: "pre-wrap",
  wordBreak: "break-all", userSelect: "text",
};

function copyBtn(get: () => string) {
  return el("button", {
    class: "chip", title: t("Copiar para a área de transferência", "Copy to clipboard"),
    onclick: () => navigator.clipboard?.writeText(get()).then(() => toast(t("Copiado", "Copied")), () => toast(t("Não foi possível copiar", "Could not copy"))),
  }, t("Copiar", "Copy"));
}

function setupSection(launch: Launch | null = null): HTMLElement {
  const all = snippets(launch);
  let active = all[0].key;
  const holder = el("div", { style: { padding: "4px 6px" } });
  const chips = el("div", { class: "chips", style: { padding: "4px 6px" } });
  const draw = () => {
    const s = all.find((x) => x.key === active)!;
    chips.replaceChildren(...all.map((x) => el("button", { class: `chip ${x.key === active ? "on" : ""}`, onclick: () => { active = x.key; draw(); } }, t(...x.label))));
    holder.replaceChildren(
      el("div", { style: { display: "flex", gap: "6px", alignItems: "flex-start" } },
        el("pre", { style: { ...preStyle, flex: "1" } }, s.text), copyBtn(() => s.text)),
      el("div", { class: "note" }, t(...s.note)));
  };
  draw();
  return el("div", {}, el("div", { class: "sect" }, t("Configuração do cliente", "Client setup")), chips, holder,
    el("div", { class: "note" }, t(
      "O PersonalBB não altera arquivos de configuração do Claude nem de outro cliente: copie e cole você mesmo. O PersonalBB precisa estar aberto enquanto o cliente usa as ferramentas.",
      "PersonalBB never edits Claude's or any other client's configuration: copy and paste it yourself. PersonalBB must be open while the client uses the tools.")),
    workerUrl(launch) ? null : el("div", { class: "note" }, t(
      "Worker de desenvolvimento/teste: acrescente PERSONALBB_WORKER_URL=http://127.0.0.1:<porta> ao env (scripts/dev.ps1 env mostra a porta).",
      "Dev/test worker: add PERSONALBB_WORKER_URL=http://127.0.0.1:<port> to env (scripts/dev.ps1 env prints the port).")));
}

function aboutSection(): HTMLElement {
  return el("div", {},
    el("div", { class: "sect" }, t("O que é", "What it is")),
    el("div", { class: "note" }, t(
      "A ponte MCP deixa o Claude Desktop, o Claude Code ou outro cliente MCP ler os dados públicos do terminal (preços, fundamentos, Focus, curvas, séries macro, notícias e documentos). É um servidor MCP stdio que o cliente inicia; não abre porta de rede e só lê este worker local. Somente leitura: carteira, lançamentos, alertas, teses, contas, chaves e dados FactSet nunca são expostos; vale a mesma política pública do ASK, com limites de chamadas e de tamanho. Todo resultado é marcado como dado não confiável.",
      "The MCP bridge lets Claude Desktop, Claude Code or another MCP client read the terminal's public data (prices, fundamentals, Focus, curves, macro series, news and filings). It is a stdio MCP server the client starts; it opens no network port and only reads this local worker. Read-only: portfolio, ledger, alerts, theses, accounts, keys and FactSet data are never exposed; ASK's public policy applies, with call and size caps. Every result is marked as untrusted data.")),
    el("div", { class: "note" }, t(
      "Ferramentas: list_categories, search_functions, describe_function, get_data e uma ferramenta por função fixada. Recursos: personalbb://catalogue e personalbb://fields. Prompts: company_snapshot, macro_brief, compare_returns, find_data. Detalhes em docs/mcp.md.",
      "Tools: list_categories, search_functions, describe_function, get_data and one tool per pinned function. Resources: personalbb://catalogue and personalbb://fields. Prompts: company_snapshot, macro_brief, compare_returns, find_data. Details in docs/mcp.md.")));
}

function errText(e: unknown): string {
  if (e instanceof ApiError && e.status === 404) return t("este worker ainda não tem os endpoints /api/mcp (versão antiga)", "this worker has no /api/mcp endpoints yet (older version)");
  if (e instanceof ApiError && e.kind === "offline") return t("worker não responde", "worker not answering");
  return e instanceof Error ? e.message : String(e);
}

async function statusSection(v: View): Promise<{ node: HTMLElement; ok: boolean }> {
  const kv = el("dl", { class: "kv" });
  const row = (k: string, val: string | Node, cls = "") => kv.append(el("dt", {}, k), el("dd", { class: cls }, val));
  let ok = false;
  try {
    const c = await api("/api/mcp/catalogue", { signal: v.signal });
    const routes: any[] = Array.isArray(c?.routes) ? c.routes : [];
    // catalogue.pinned is [{tool, id, path, …}]; each route also carries its pinned tool name
    const pinned: string[] = (Array.isArray(c?.pinned) ? c.pinned : routes.filter((r) => r?.pinned))
      .map((p: any) => (typeof p === "string" ? p : p?.tool ?? p?.pinned)).filter((x: unknown): x is string => typeof x === "string");
    ok = true;
    row(t("Endpoints MCP", "MCP endpoints"), t("respondendo", "answering"), "up");
    row(t("Rotas expostas", "Exposed routes"), String(routes.length));
    row(t("Ferramentas", "Tools"), t(`${4 + pinned.length} (4 genéricas + ${pinned.length} fixadas)`, `${4 + pinned.length} (4 generic + ${pinned.length} pinned)`));
    if (pinned.length) row(t("Fixadas", "Pinned"), pinned.join(", "));
    if (Array.isArray(c?.categories)) row(t("Categorias", "Categories"), String(c.categories.length));
    if (c?.fields_count != null) row(t("Campos (FLDS)", "Fields (FLDS)"), String(c.fields_count));
    if (c?.version != null) row(t("Versão do catálogo", "Catalogue version"), String(c.version));
  } catch (e) {
    if ((e as any)?.name === "AbortError") throw e;
    row(t("Endpoints MCP", "MCP endpoints"), errText(e), "down");
  }
  row(t("Worker", "Worker"), workerAddr() || t("via proxy de desenvolvimento", "through the dev proxy"));
  return { node: el("div", {}, el("div", { class: "sect" }, t("Estado", "Status")), kv), ok };
}

const KNOWN: [string, [string, string]][] = [
  ["ts", ["Quando", "When"]], ["time", ["Quando", "When"]], ["at", ["Quando", "When"]],
  ["tool", ["Ferramenta", "Tool"]], ["route", ["Rota", "Route"]], ["path", ["Caminho", "Path"]],
  ["status", ["Status", "Status"]], ["ms", ["ms", "ms"]], ["duration_ms", ["ms", "ms"]],
  ["chars", ["Caracteres", "Characters"]], ["error", ["Erro", "Error"]],
];

async function logSection(v: View): Promise<{ node: HTMLElement; launch: Launch | null }> {
  const head = el("div", { class: "sect" }, t("Chamadas recentes", "Recent calls"));
  try {
    const d = await api("/api/mcp/log", { signal: v.signal });
    const launch: Launch | null = d?.launch?.python ? d.launch : null;
    const node = await logTable(v, d, head);
    return { node, launch };
  } catch (e) {
    if ((e as any)?.name === "AbortError") throw e;
    return { node: el("div", {}, head, el("div", { class: "note" }, errText(e))), launch: null };
  }
}

async function logTable(v: View, d: any, head: HTMLElement): Promise<HTMLElement> {
  {
    const rows: Record<string, any>[] = Array.isArray(d) ? d : (d?.calls ?? d?.items ?? d?.log ?? d?.rows ?? []);
    if (!rows.length) return el("div", {}, head, el("div", { class: "empty" }, t("Nenhuma chamada da ponte MCP ainda", "No MCP bridge call yet")));
    const keys = new Set(rows.flatMap((r) => Object.keys(r ?? {})));
    const cols: Col<any>[] = [];
    const seenLabel = new Set<string>();
    for (const [k, label] of KNOWN) {
      if (!keys.has(k) || seenLabel.has(label[1])) continue;
      seenLabel.add(label[1]);
      keys.delete(k);
      if (["ts", "time", "at"].includes(k)) cols.push({ key: k, label: t(...label), fmt: (x) => (typeof x === "number" ? dateTime(new Date(x * (x < 1e12 ? 1000 : 1)).toISOString()) : dateTime(x)) });
      else if (k === "status") cols.push({ key: k, label: t(...label), num: true, cls: (x) => (Number(x) >= 400 ? "down" : Number(x) >= 200 ? "up" : "") });
      else cols.push({ key: k, label: t(...label), num: ["ms", "duration_ms", "chars"].includes(k) });
    }
    for (const k of keys) cols.push({ key: k, label: k });
    v.setExport(() => tableExport("mcp-log", rows, cols));
    return el("div", {}, head, table(rows, cols, { sortable: true }),
      el("div", { class: "note" }, t("Só metadados (ferramenta, rota, status, duração); o conteúdo das respostas não é guardado.",
                                     "Metadata only (tool, route, status, duration); response contents are not kept.")));
  }
}

register({
  name: "MCP",
  title: ["Ponte MCP (Claude Desktop/Code)", "MCP bridge (Claude Desktop/Code)"],
  usage: "MCP",
  examples: ["MCP"],
  help: [
    "Ponte MCP do PersonalBB: deixa o Claude Desktop, o Claude Code ou outro cliente MCP ler, somente leitura, os dados públicos do terminal pelo worker local. Mostra o que a ponte faz e o que nunca expõe (carteira, lançamentos, contas, chaves, FactSet), os trechos de configuração prontos para copiar (Claude Desktop instalado ou código-fonte, Claude Code), se os endpoints /api/mcp do worker respondem (rotas e ferramentas expostas) e o registro das chamadas recentes (botão Atualizar). O app não edita a configuração do cliente; o PersonalBB precisa estar aberto enquanto o cliente usa as ferramentas. Detalhes em docs/mcp.md.",
    "PersonalBB's MCP bridge: lets Claude Desktop, Claude Code or another MCP client read the terminal's public data, read-only, through the local worker. Shows what the bridge does and what it never exposes (portfolio, ledger, accounts, keys, FactSet), ready-to-copy setup snippets (installed Claude Desktop or source checkout, Claude Code), whether the worker's /api/mcp endpoints answer (exposed routes and tools) and the log of recent calls (Refresh button). The app never edits the client's configuration; PersonalBB must be open while the client uses the tools. Details in docs/mcp.md.",
  ],
  async render(v) {
    const refresh = el("button", { class: "chip", title: t("Atualizar estado e registro", "Refresh status and log") }, t("Atualizar", "Refresh"));
    v.tool.replaceChildren(refresh);
    const about = aboutSection();
    const setup = el("div", {}, setupSection());
    const statusHolder = el("div");
    const logHolder = el("div");
    fill(v.body, about, statusHolder, setup, logHolder);
    const load = async () => {
      refresh.setAttribute("disabled", "");
      statusHolder.replaceChildren(el("div", { class: "note" }, t("Consultando o worker…", "Asking the worker…")));
      try {
        const [st, log] = await Promise.all([statusSection(v), logSection(v)]);
        statusHolder.replaceChildren(st.node);
        logHolder.replaceChildren(log.node);
        if (log.launch) setup.replaceChildren(setupSection(log.launch));
        v.status({ source: t("worker local", "local worker"), badge: st.ok ? "fresh" : "error",
                   badgeText: st.ok ? t("ponte pronta", "bridge ready") : t("indisponível", "unavailable") });
      } catch (e) {
        if ((e as any)?.name !== "AbortError") throw e;
      } finally {
        refresh.removeAttribute("disabled");
      }
    };
    refresh.addEventListener("click", () => void load());
    await load();
  },
});
