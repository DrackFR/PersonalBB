// BQNT / BQAP — PBQuant Desktop, the research environment (docs/pbquant.md): real JupyterLab started by the local worker
// from the optional `pbquant` pack, with a Management Center (projects), a Help Center (examples) and published apps. It is
// a web application of its own, served by that Jupyter server; the terminal only starts it and opens it in a window of its
// own (pbqwindow.ts) — never inside a panel.
//  * BQNT: the state of PBQuant Desktop (the install card while the pack is missing), the Open buttons, the user's projects
//    and the server with its Stop button. `BQNT <project>` opens that project, `BQNT HELP` / `BQNT EXAMPLES` those pages.
//  * BQAP: PBQuant Lab Hub, the published apps one per row; a click opens the app in a window, the pin puts it on the
//    Launchpad as a component (`BQAP <app>`): a window of the Launcher that runs this function with the app and opens the
//    app again, with a fresh /api/pbq/open (token and port change between runs). `BQAP <app id or title>` opens it directly.
import "./pbquant.css";
import { api, post } from "../api";
import { register } from "../command";
import { bilingual, t } from "../format";
import { isLpToken } from "../lpwin-core";
import { type OpenSpec, type PbqApp, type PbqProject, type PbqStatus, findApp, findProject, openFailure, parseBqap, parseBqnt, pinTails,
         samePin, serverView, sizeText, stampText, viewState } from "../pbq-core";
import { closePbqWindows, isOpening, openPbq } from "../pbqwindow";
import { actBtn, head, redBar } from "../screen";
import { settings } from "../state";
import type { Badge, View } from "../types";
import { el, loading, showError, toast } from "../ui";

register({
  name: "BQNT",
  title: ["PBQuant Desktop", "PBQuant Desktop"],
  usage: "BQNT [project | HELP | EXAMPLES]",
  aliases: ["PBQ", "PBQUANT"],
  help: [
    "Abre o PBQuant Desktop, o ambiente de pesquisa do PersonalBB (JupyterLab com a biblioteca de dados pql, exemplos, gerenciador de projetos e apps publicados), numa janela própria. É um pacote opcional (pbquant, que precisa do pacote analysis): sem ele o painel mostra o cartão de instalação, e nada é baixado sem o seu clique. Com o pacote: Abrir o PBQuant Desktop (Management Center), Help Center, Exemplos, a lista dos seus projetos (duplo clique ou Enter abre o projeto) e o servidor local, que pode ser parado aqui. BQNT <projeto> abre aquele projeto; BQNT HELP e BQNT EXAMPLES abrem o Help Center e os exemplos. Apps publicados: BQAP. Os notebooks marimo/JupyterLab da pasta notebooks/ continuam no NB.",
    "Opens PBQuant Desktop, PersonalBB's research environment (JupyterLab with the pql data library, examples, a project manager and published apps), in a window of its own. It is an optional pack (pbquant, which needs the analysis pack): without it the panel shows the install card, and nothing is downloaded without your click. With the pack: Open PBQuant Desktop (Management Center), Help Center, Examples, the list of your projects (double-click or Enter opens the project) and the local server, which can be stopped here. BQNT <project> opens that project; BQNT HELP and BQNT EXAMPLES open the Help Center and the examples. Published apps: BQAP. The marimo/JupyterLab notebooks of the notebooks/ folder stay in NB.",
  ],
  async render(v) {
    await renderDesktop(v);
  },
});

register({
  name: "BQAP",
  title: ["PBQuant Lab Hub", "PBQuant Lab Hub"],
  usage: "BQAP [app]",
  help: [
    "PBQuant Lab Hub: os apps publicados no PBQuant Desktop, um por linha (título, descrição, data de publicação). Clique ou Enter abre o app numa janela própria; o alfinete fixa o app no Launchpad como componente, que abre o app de novo a cada vez. BQAP <id ou título> abre o app direto. Para publicar um app, abra o Management Center (BQNT), aba Apps, e publique um projeto.",
    "PBQuant Lab Hub: the apps published in PBQuant Desktop, one per row (title, description, publication date). Click or Enter opens the app in a window of its own; the pin puts the app on the Launchpad as a component, which opens the app again each time. BQAP <id or title> opens the app directly. To publish an app, open the Management Center (BQNT), Apps tab, and publish a project.",
  ],
  async render(v) {
    await renderHub(v);
  },
});

// ------------------------------------------------------------------------------------------------------ shared
const PIN = '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" focusable="false" aria-hidden="true"><path d="M9.6 2.4l4 4-1.9.9-2.5 2.5.4 2.6-1 1-6-6 1-1 2.6.4 2.5-2.5z"/><path d="M5 11l-2.6 2.6"/></svg>';

const inLaunchpad = (): boolean => {
  try { return isLpToken(new URLSearchParams(location.search).get("solo")); } catch { return false; }
};

/** The status of the worker; null when it has no PBQuant routes (an older worker answers 404). */
async function loadStatus(v: View): Promise<PbqStatus> {
  return api<PbqStatus>("/api/pbq/status", { signal: v.signal });
}

/** The line under a button row: what is happening, what failed, the blocked-pop-up fallback. Holds no URL. */
function openController(v: View, box: HTMLElement, o: { serverUp: () => boolean; refresh: () => void; changed: () => void }) {
  const buttons = new Set<HTMLButtonElement>();
  let timer = 0, working = false;
  const stopTimer = () => { clearInterval(timer); timer = 0; };
  v.onDispose(stopTimer);
  const lock = (on: boolean) => buttons.forEach((b) => { b.disabled = on; });

  async function open(spec: OpenSpec, what: string): Promise<void> {
    if (working || isOpening(spec)) return;
    working = true;
    lock(true);
    const cold = !o.serverUp();
    const secs = el("span", { class: "pbq-secs" }, "0 s");
    const t0 = Date.now();
    box.replaceChildren(el("div", { class: "pbq-busy", role: "status", "aria-live": "polite" }, el("span", { class: "pbq-spin", "aria-hidden": "true" }),
      el("span", {}, cold
        ? t(`Iniciando o servidor local do PBQuant Desktop para abrir ${what}… (a primeira vez leva de 10 a 60 s) `, `Starting the local PBQuant Desktop server to open ${what}… (the first start takes 10 to 60 s) `)
        : t(`Abrindo ${what}… `, `Opening ${what}… `), secs)));
    stopTimer();
    timer = window.setInterval(() => { secs.textContent = `${Math.round((Date.now() - t0) / 1000)} s`; }, 1000);
    try {
      const r = await openPbq(spec, settings.lang, settings.theme);
      if (v.signal.aborted) return;
      if (r.state === "blocked") {
        const again = r.again;
        box.replaceChildren(el("div", { class: "note warn", role: "alert" },
          t("O navegador bloqueou a nova janela. Permita pop-ups deste endereço e clique:", "The browser blocked the new window. Allow pop-ups for this address and click:"), " ",
          el("button", { type: "button", class: "btn sm primary", onclick: () => { if (again()) box.replaceChildren(); else toast(t("Ainda bloqueado", "Still blocked")); } },
            t(`Abrir ${what}`, `Open ${what}`))));
      } else {
        box.replaceChildren(el("div", { class: "pbq-ok", role: "status" }, r.state === "focused"
          ? t(`${what}: a janela já estava aberta e veio para a frente.`, `${what}: the window was already open and came to the front.`)
          : t(`${what}: aberto em uma janela própria.`, `${what}: opened in a window of its own.`)));
      }
    } catch (e) {
      if (v.signal.aborted) return;
      const f = openFailure(e);
      if (f.kind === "pack_missing") {
        toast(t("O pacote do PBQuant Desktop não está instalado", "The PBQuant Desktop pack is not installed"), 5000);
        box.replaceChildren();
        o.refresh();
        return;
      }
      box.replaceChildren(el("div", { class: "err", role: "alert" },
        el("strong", {}, t(`Não foi possível abrir ${what}`, `Could not open ${what}`)),
        el("pre", { class: "pbq-log" }, f.message),
        el("div", { class: "pbq-acts" }, el("button", { type: "button", class: "btn sm primary", onclick: () => void open(spec, what) }, t("Tentar de novo", "Retry")))));
    } finally {
      stopTimer();
      working = false;
      lock(false);
      o.changed();
    }
  }
  return { open, track: <T extends HTMLButtonElement>(b: T): T => { buttons.add(b); return b; } };
}

// ------------------------------------------------------------------------------------------------------ BQNT
let bounce = 0, bounceAt = 0;
async function renderDesktop(v: View): Promise<void> {
  loading(v, "worker");
  v.tool.replaceChildren(head(redBar({ acts: [actBtn(1, t("Atualizar", "Refresh"), () => v.retail([]))], right: ["PBQuant Desktop"] })));
  let st: PbqStatus;
  try {
    st = await loadStatus(v);
  } catch (e) {
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  const args = parseBqnt(v.ctx.tails);
  const view = viewState(st);
  const root = el("div", { class: "pbq" });
  v.body.replaceChildren(root);
  const intro = el("section", { class: "pbq-intro" },
    el("h2", { class: "pbq-h" }, "PBQuant Desktop"),
    el("p", { class: "pbq-p" }, t(
      "O ambiente de pesquisa do PersonalBB: JupyterLab com a biblioteca de dados pql, exemplos prontos, gerenciador de projetos e apps publicados. Roda no seu computador (127.0.0.1) e abre numa janela própria; os dados vêm do worker local.",
      "PersonalBB's research environment: JupyterLab with the pql data library, ready-made examples, a project manager and published apps. It runs on your computer (127.0.0.1) and opens in a window of its own; the data comes from the local worker.")));
  root.append(intro);
  const badge = (text: string, b: Badge) => v.status({ source: "PBQuant Desktop", badge: b, badgeText: text });

  if (view.kind === "no_pack") {
    badge(t("indisponível", "unavailable"), "stale");
    root.append(el("div", { class: "note warn" }, t(
      "Este worker não informa o pacote do PBQuant Desktop (versão antiga). Atualize o PersonalBB.",
      "This worker does not report the PBQuant Desktop pack (an older version). Update PersonalBB.")));
    return;
  }

  if (view.kind !== "ready") {
    badge(t("instalar", "install"), "stale");
    const needs = view.missing.join(" + ");
    root.append(el("p", { class: "pbq-p" }, t(
      `Precisa dos pacotes opcionais ${needs} (download ≈ ${view.mb.download.toFixed(0)} MB · em disco ≈ ${view.mb.disk.toFixed(0)} MB).${view.kind === "install" ? " Nada é baixado ou instalado sem o seu clique." : ""}`,
      `It needs the optional packs ${needs} (download ≈ ${view.mb.download.toFixed(0)} MB · on disk ≈ ${view.mb.disk.toFixed(0)} MB).${view.kind === "install" ? " Nothing is downloaded or installed without your click." : ""}`)));
    if (view.kind === "blocked") {
      root.append(el("div", { class: "note warn", role: "alert" }, view.reason ? bilingual(view.reason) : t("A instalação automática não está disponível neste ambiente.", "Automatic install is not available in this environment.")));
      return;
    }
    const card = el("div", { class: "pbq-card" });
    root.append(card);
    // the pack is in: this panel starts again, with the same command (not in a loop if the two views of the pack disagree)
    const again = () => {
      const now = Date.now();
      bounce = now - bounceAt < 4000 ? bounce + 1 : 0;
      bounceAt = now;
      if (bounce >= 2) return card.replaceChildren(el("div", { class: "note warn" }, t("O estado do pacote não bate entre as telas; use Atualizar.", "The pack's state differs between views; use Refresh.")));
      v.retail(v.ctx.tails);
    };
    const { showPackCard } = await import("../packs");
    await showPackCard({ body: card, signal: v.signal }, "pbquant", again);
    return;
  }

  badge(t("pronto", "ready"), "fresh");
  const msg = el("div", { class: "pbq-msg" });
  const serverBox = el("section", { class: "pbq-server" });
  let current = st;
  const paintServer = () => {
    const s = serverView(current);
    const stop = el("button", { type: "button", class: "btn sm", disabled: s.kind === "stopped" }, t("Parar servidor", "Stop server")) as HTMLButtonElement;
    const row = el("div", { class: "pbq-srv" },
      el("span", { class: `pbq-dot${s.kind === "stopped" ? "" : " on"}`, "aria-hidden": "true" }),
      el("span", { class: "pbq-srvt" }, s.kind === "stopped" ? t("Servidor: parado", "Server: stopped")
        : t(`Servidor: ${s.kind === "up" ? "em execução" : "iniciando"}${s.since ? ` desde ${stampText(s.since)} UTC` : ""} · porta ${s.port}`,
            `Server: ${s.kind === "up" ? "running" : "starting"}${s.since ? ` since ${stampText(s.since)} UTC` : ""} · port ${s.port}`)),
      stop);
    stop.onclick = () => {
      stop.replaceWith(el("span", { class: "pbq-confirm" },
        el("span", { class: "pk-warn" }, t("Parar o servidor? Kernels em execução e notebooks com mudanças não salvas serão encerrados e as janelas do PBQuant Desktop fecham.",
                                           "Stop the server? Running kernels and notebooks with unsaved changes are shut down and the PBQuant Desktop windows close.")),
        el("button", { type: "button", class: "btn sm danger", onclick: () => void doStop() }, t("Confirmar", "Confirm")),
        el("button", { type: "button", class: "btn sm", onclick: paintServer }, t("Cancelar", "Cancel"))));
    };
    serverBox.replaceChildren(row);
  };
  const doStop = async () => {
    serverBox.replaceChildren(el("div", { class: "pbq-busy", role: "status" }, el("span", { class: "pbq-spin", "aria-hidden": "true" }), t("Parando o servidor…", "Stopping the server…")));
    try {
      await post("/api/pbq/stop", {}, {}, { timeoutMs: 60_000 });
      await closePbqWindows();
      toast(t("Servidor do PBQuant Desktop parado", "PBQuant Desktop server stopped"));
    } catch (e) {
      toast((e as Error).message, 6000);
    }
    await reloadStatus();
  };
  const reloadStatus = async () => {
    try { current = await loadStatus(v); } catch { /* keep the last one */ }
    if (!v.signal.aborted) paintServer();
  };
  const ctl = openController(v, msg, { serverUp: () => serverView(current).kind !== "stopped", refresh: () => v.retail(v.ctx.tails), changed: () => void reloadStatus() });
  const mainBtn = ctl.track(el("button", { type: "button", class: "btn primary lg", onclick: () => void ctl.open({ target: "home" }, "PBQuant Desktop") },
    t("Abrir o PBQuant Desktop", "Open PBQuant Desktop")));
  const helpBtn = ctl.track(el("button", { type: "button", class: "btn lg", onclick: () => void ctl.open({ target: "help" }, "Help Center") }, "Help Center"));
  const exBtn = ctl.track(el("button", { type: "button", class: "btn lg", onclick: () => void ctl.open({ target: "examples" }, t("os Exemplos", "the Examples")) }, t("Exemplos", "Examples")));
  root.append(el("div", { class: "pbq-acts pbq-main" }, mainBtn, helpBtn, exBtn), msg, serverBox);
  paintServer();

  // ---- projects
  let projects: PbqProject[] | null = null, received = 0;
  try {
    const r = await api<{ projects: PbqProject[] }>("/api/pbq/projects", { signal: v.signal });
    received = r.projects.filter((p) => p.received).length;
    projects = r.projects.filter((p) => !p.received).sort((a, b) => b.modified - a.modified);
  } catch (e) {
    if ((e as { name?: string })?.name === "AbortError") return;
  }
  if (v.signal.aborted) return;
  const openProject = (p: PbqProject) => void ctl.open({ target: "project", id: p.id, title: p.id }, t(`o projeto “${p.id}”`, `the project “${p.id}”`));
  root.append(el("div", { class: "sect" }, t("Seus projetos", "Your projects"), projects ? el("span", { class: "pbq-count" }, ` ${projects.length}`) : null));
  if (!projects) {
    root.append(el("div", { class: "note" }, t("A lista de projetos não está disponível neste worker.", "The project list is not available on this worker.")));
  } else if (!projects.length) {
    root.append(el("div", { class: "empty" }, t("Nenhum projeto ainda. Abra o PBQuant Desktop e crie um projeto novo ou um a partir de um exemplo.",
                                                "No project yet. Open PBQuant Desktop and create a new project, or one from an example.")));
  } else {
    root.append(el("div", { class: "pbq-lh" }, el("span", {}, t("Nome", "Name")), el("span", { class: "pbq-hint" }, t("Duplo clique ou Enter para abrir", "Double-click or Enter to open"))));
    const rows = projects.map((p, i): HTMLTableRowElement => {
      const open = ctl.track(el("button", { type: "button", class: "btn sm", tabindex: "-1", onclick: (e: Event) => { e.stopPropagation(); openProject(p); } }, t("Abrir", "Open")));
      const tr = el("tr", { tabindex: "0", class: "pbq-prow", title: p.id,
        ondblclick: () => openProject(p),
        onclick: () => { rows.forEach((x) => x.classList.toggle("sel", x === tr)); },
        onkeydown: (e: KeyboardEvent) => {
          if (e.key === "Enter") { e.preventDefault(); openProject(p); }
          else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            const next = rows[i + (e.key === "ArrowDown" ? 1 : -1)];
            if (next) { next.focus(); next.click(); }
          }
        } },
        el("td", { class: "rn" }, `${i + 1})`), el("td", { class: "pbq-pn" }, p.id),
        el("td", { class: "n muted" }, sizeText(p.bytes)), el("td", { class: "n muted" }, stampText(p.modified)), el("td", { class: "n" }, open)) as HTMLTableRowElement;
      return tr;
    });
    root.append(el("table", { class: "grid pbq-list" }, el("tbody", {}, ...rows)));
  }
  if (received) root.append(el("div", { class: "note info" }, t(`${received} projeto(s) recebido(s) aguardam aceite no Management Center.`, `${received} received project(s) wait for acceptance in the Management Center.`)));
  root.append(el("div", { class: "note" }, t(
    `Pasta de trabalho: ${current.work_dir}. Apps publicados: BQAP (${current.counts.apps}).`, `Work folder: ${current.work_dir}. Published apps: BQAP (${current.counts.apps}).`)));

  // ---- what the command line asked for
  if (args.target === "home") return;
  if (args.target === "help") return void ctl.open({ target: "help" }, "Help Center");
  if (args.target === "examples") return void ctl.open({ target: "examples" }, t("os Exemplos", "the Examples"));
  const m = projects ? findProject(projects, args.query) : { kind: "none" as const };
  if (m.kind === "one") return openProject(m.item);
  msg.replaceChildren(el("div", { class: "note warn", role: "alert" }, m.kind === "many"
    ? t(`Mais de um projeto combina com “${args.query}”: escolha na lista.`, `More than one project matches “${args.query}”: choose from the list.`)
    : t(`Nenhum projeto chamado “${args.query}”. Escolha na lista ou abra o Management Center.`, `No project called “${args.query}”. Choose from the list or open the Management Center.`)));
}

// ------------------------------------------------------------------------------------------------------ BQAP
async function renderHub(v: View): Promise<void> {
  loading(v, "worker");
  const args = parseBqap(v.ctx.tails);
  let apps: PbqApp[];
  try {
    apps = (await api<{ apps: PbqApp[] }>("/api/pbq/apps", { signal: v.signal })).apps;
  } catch (e) {
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  apps = [...apps].sort((a, b) => stampText(b.published_at).localeCompare(stampText(a.published_at)));
  const root = el("div", { class: "pbq pbq-hub" });
  const msg = el("div", { class: "pbq-msg" });
  let up = false;
  void loadStatus(v).then((s) => { up = serverView(s).kind !== "stopped"; }, () => {});
  const ctl = openController(v, msg, { serverUp: () => up, changed: () => { void loadStatus(v).then((s) => { up = serverView(s).kind !== "stopped"; }, () => {}); },
    refresh: () => msg.replaceChildren(el("div", { class: "note warn", role: "alert" },
      t("O PBQuant Desktop não está instalado. ", "PBQuant Desktop is not installed. "),
      el("button", { type: "button", class: "btn sm primary", onclick: () => v.run("BQNT") }, t("Instalar (BQNT)", "Install (BQNT)")))) });
  const openApp = (a: PbqApp) => void ctl.open({ target: "app", id: a.id, title: a.title }, t(`o app “${a.title}”`, `the app “${a.title}”`));
  v.tool.replaceChildren(head(redBar({
    acts: [actBtn(1, t("Atualizar", "Refresh"), () => v.retail([])), actBtn(2, "Management Center", () => void ctl.open({ target: "home" }, "PBQuant Desktop")),
           actBtn(3, "PBQuant Desktop", () => v.run("BQNT"))],
    right: ["PBQuant Lab Hub"] })));
  v.body.replaceChildren(root);
  v.status({ source: "PBQuant Desktop", badge: "fresh", badgeText: t(`${apps.length} app(s)`, `${apps.length} app(s)`) });

  if (args.target === "app") {
    const m = findApp(apps, args.query);
    if (m.kind === "one") {
      v.subtitle(m.item.title);
      root.append(appCard(m.item, ctl, openApp));
      root.append(msg);
      openApp(m.item);
      return;
    }
    root.append(el("div", { class: "note warn", role: "alert" }, m.kind === "many"
      ? t(`Mais de um app combina com “${args.query}”: escolha na lista.`, `More than one app matches “${args.query}”: choose from the list.`)
      : t(`Nenhum app publicado chamado “${args.query}”.`, `No published app called “${args.query}”.`)));
    root.append(msg);
    if (m.kind === "many") root.append(appList(m.items, ctl, openApp));
    else if (apps.length) root.append(appList(apps, ctl, openApp));
    else root.append(emptyHub(ctl));
    return;
  }
  root.append(msg);
  root.append(apps.length ? appList(apps, ctl, openApp) : emptyHub(ctl));
  // Share with colleagues / shared with you (docs/pbquant-sharing.md): loaded after the list, never blocks it
  void import("../pbq-share").then(({ mountSharing }) => mountSharing(v, root, apps, {
    openApp, pin: (a) => void pinApp(a), reload: () => v.retail([]),
    openProject: (pid) => void ctl.open({ target: "project", id: pid, title: pid }, t(`o projeto “${pid}”`, `the project “${pid}”`)),
  }));
}

function emptyHub(ctl: ReturnType<typeof openController>): HTMLElement {
  return el("div", { class: "empty pbq-empty" },
    el("p", {}, t("Nenhum app publicado ainda.", "No app published yet.")),
    el("p", {}, t("Para publicar um app: abra o Management Center (botão abaixo ou BQNT), vá à aba Apps e publique um dos seus projetos. Ele aparece aqui, e o alfinete o fixa no Launchpad.",
                  "To publish an app: open the Management Center (the button below, or BQNT), go to the Apps tab and publish one of your projects. It shows up here, and the pin puts it on the Launchpad.")),
    ctl.track(el("button", { type: "button", class: "btn primary", onclick: () => void ctl.open({ target: "home" }, "PBQuant Desktop") }, t("Abrir o Management Center", "Open the Management Center"))));
}

/** One full-width row per app: the title in the accent colour, the description and the publication date under it. */
function appList(apps: PbqApp[], ctl: ReturnType<typeof openController>, openApp: (a: PbqApp) => void): HTMLElement {
  return el("ul", { class: "pbq-apps" }, ...apps.map((a) => {
    const open = ctl.track(el("button", { type: "button", class: "pbq-app", onclick: () => openApp(a) },
      el("span", { class: "pbq-title" }, a.title),
      el("span", { class: "pbq-desc" }, a.description || t("Sem descrição.", "No description.")),
      el("span", { class: "pbq-date" }, a.published_at ? t(`Publicado em ${stampText(a.published_at)} UTC`, `Published ${stampText(a.published_at)} UTC`) : "")));
    return el("li", { class: "pbq-row", "data-app": a.id }, open, pinButton(a));
  }));
}

/** The app of `BQAP <app>`: what a Launchpad component shows (and the terminal panel of the same command). */
function appCard(a: PbqApp, ctl: ReturnType<typeof openController>, openApp: (a: PbqApp) => void): HTMLElement {
  const pinned = inLaunchpad();
  return el("section", { class: "pbq-appcard" },
    el("h2", { class: "pbq-title big" }, a.title),
    el("p", { class: "pbq-desc" }, a.description || t("Sem descrição.", "No description.")),
    el("p", { class: "pbq-date" }, [a.published_at ? t(`Publicado em ${stampText(a.published_at)} UTC`, `Published ${stampText(a.published_at)} UTC`) : "",
                                    pinned ? t(" · fixado no Launchpad: abre o app a cada vez", " · pinned on the Launchpad: opens the app each time") : ""].join("")),
    el("div", { class: "pbq-acts" },
      ctl.track(el("button", { type: "button", class: "btn primary", onclick: () => openApp(a) }, t("Abrir o app", "Open the app"))),
      pinned ? null : pinButton(a, true)));
}

function pinButton(a: PbqApp, labelled = false): HTMLButtonElement {
  const label = t("Fixar no Launchpad", "Pin to the Launchpad");
  const b = el("button", { type: "button", class: `btn sm ${labelled ? "" : "ghost "}pbq-pin`, title: label, "aria-label": `${label}: ${a.title}`,
    onclick: (e: Event) => { e.stopPropagation(); void pinApp(a); } }) as HTMLButtonElement;
  const ico = el("span", { class: "ico" });
  ico.innerHTML = PIN;
  b.append(ico);
  if (labelled) b.append(el("span", {}, label));
  return b;
}

// ------------------------------------------------------------------------------------------------------ Launchpad pin
/** Tokens of the open Launchpad components that run `BQAP <this app>` (their panels are kept under pbb.solo.<token>). */
function pinnedTokens(a: PbqApp): string[] {
  const out: string[] = [];
  try {
    for (const k of Object.keys(localStorage)) {
      if (!k.startsWith("pbb.solo.") || !isLpToken(k.slice(9))) continue;
      const ctx = (JSON.parse(localStorage.getItem(k) ?? "null") as { ctx?: { fn?: string; tails?: string[] } }[] | null)?.[0]?.ctx;
      if (ctx?.fn === "BQAP" && Array.isArray(ctx.tails) && samePin(ctx.tails, a)) out.push(k.slice(9));
    }
  } catch { /* storage unavailable */ }
  return out;
}

/** Pin: the Launcher (opened when it is not) gets a component that runs `BQAP <app>` — the same road as BLP and "Add
 *  Component" (lpwindows.ts): the Launcher adopts the window when it reports itself and keeps it in its view. An app already
 *  pinned (a window that answers a ping) is brought to the front instead of pinned twice. */
async function pinApp(a: PbqApp): Promise<void> {
  const lp = await import("../lpwindows");
  const { post: send } = await import("../windows");
  const have = pinnedTokens(a);
  if (have.length && await lp.ask({ type: "ping" }, (m) => m.type === "alive" && have.includes(m.token), 900)) {
    for (const token of have) send({ type: "raise", token });
    return void toast(t(`“${a.title}” já está fixado no Launchpad`, `“${a.title}” is already pinned to the Launchpad`));
  }
  await lp.openLauncher().catch(() => false);
  const win = lp.newComponent({ fn: "BQAP", tails: pinTails(a) }, [], lp.screenArea());
  const ok = await lp.openLpWindow(win).catch(() => false);
  toast(ok ? t(`“${a.title}” fixado no Launchpad`, `“${a.title}” pinned to the Launchpad`)
    : t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"), 5000);
}
