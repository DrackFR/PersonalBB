// Loading screen + connection guard for the local worker (installed app: 127.0.0.1:18100; dev/test: the slot's port behind the Vite proxy).
//  * waitForWorker(): in the main window the loading screen (boot.css: a centred card with the wordmark, "Loading…" and
//    the worker state, the tagline and a quiet world map under it, the legal note at the bottom) shows at once on every
//    start, polls /api/health every 300 ms and stays
//    at least MIN_MS, so a fast start does not flash it. When the worker answers it resolves, main.ts builds the app
//    under it, and it fades out (FADE_MS). Inside the Tauri shell it shows the supervisor's state under "Loading"
//    (worker_status command: starting / restarting / failed / port_in_use + log path). After ~60 s (or at once for
//    port_in_use / failed) it offers "Continuar sem servidor"; it keeps polling and closes itself when the worker comes up.
//    Popped-out panels (?solo=) and the settings window (?settings=) never show it: they resolve on the first quick
//    probe, and only when that fails do they show the same state lines and button alone, centred (no logo or map).
//  * Runtime guard: wraps window.fetch for /api calls; after 2 consecutive network failures it shows a small
//    non-blocking "Reconectando…" banner and polls health every second until it answers.
// Works the same in a plain browser (Vite dev, no __TAURI_INTERNALS__): only the shell state is missing.
import "./boot.css";
import { API_BASE, workerAddr } from "./api";
import { t } from "./format";

interface ShellStatus {
  state: "starting" | "ready" | "restarting" | "failed" | "port_in_use"; detail: string; restarts: number;
  log_path: string | null; worker_version: string | null; expected_version: string | null; stale: boolean; owned: boolean;
}

const POLL_MS = 300;
const MIN_MS = 1200;  // main window: shortest time the loading screen stays up
const FADE_MS = 200;  // its fade-out (the transition in boot.css)
const hasShell = "__TAURI_INTERNALS__" in window;
// Inside the app the shell is starting the worker: wait. In a plain browser nobody will start it: offer to continue soon.
const PATIENCE_MS = hasShell ? 60_000 : 3_000;
// Popped-out panels, the Launcher and the settings window open this same app (main.ts); the main window is the one with none.
const query = new URLSearchParams(location.search);
const mainWindow = !query.get("solo") && !query.get("settings") && !query.has("launcher");
const rawFetch: typeof fetch = window.fetch.bind(window);
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function healthy(timeoutMs = 1500): Promise<boolean> {
  try {
    const r = await rawFetch(`${API_BASE}/api/health`, { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
    return r.ok && (await r.json())?.ok === true;
  } catch {
    return false;
  }
}

async function shellStatus(): Promise<ShellStatus | null> {
  if (!hasShell) return null;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return JSON.parse(await invoke<string>("worker_status")) as ShellStatus;
  } catch {
    return null;
  }
}

function line(text: string, cls: string, ...kids: Node[]) {
  const d = document.createElement("div");
  d.className = cls;
  d.textContent = text;
  d.append(...kids);
  return d;
}

interface Screen { root: HTMLElement; detail: HTMLElement; log: HTMLElement; act: HTMLElement; meta: HTMLElement }

/** The loading screen (full: main window) or its state lines alone (compact: popped-out panels, settings window). */
function mountScreen(compact: boolean): Screen {
  const dots = Object.assign(document.createElement("span"), { className: "lds-dots" });
  dots.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i++) dots.append(Object.assign(document.createElement("i"), { textContent: "." }));
  const detail = line("", "lds-detail"), log = line("", "lds-log"), act = line("", "lds-act"), meta = line("", "lds-meta");
  const brand = line("", "lds-brand",
    // the brand lockup reads the same in both languages
    line("", "lds-lockup", line("PersonalBB", "lds-logo"), line("EMPOWERING RESEARCH", "lds-tag")),
    line("Loading", "lds-loading", dots), // as on the reference screen, in every language
    line("", "lds-status", detail, log, act, meta));
  const main = line("", "lds-main", brand);
  const page = line("", "lds-page", main);
  const wait: Promise<unknown>[] = [];
  if (!compact) {
    // The world map is drawn in the theme's line colour: boot.css uses the picture as a luminance mask on a div.
    const pic = Object.assign(new Image(), { src: "/img/worldmap.webp" });
    const map = line("", "lds-map");
    map.setAttribute("aria-hidden", "true");
    main.append(line("", "lds-world",
      line(t("Os mercados do mundo inteiro, num só terminal.", "Every market in the world, in one terminal."), "lds-tagline"), map));
    page.append(line(t(
      "PersonalBB é um terminal pessoal de pesquisa e não é afiliado às fontes que consulta. Cotações, notícias e indicadores vêm de fontes públicas e de provedores configurados pelo usuário (CVM, BCB, B3, brapi, Finnhub…), podem ter atraso, lacunas ou erros e não constituem recomendação de investimento nem oferta de compra ou venda de valores mobiliários.",
      "PersonalBB is a personal research terminal and is not affiliated with the sources it queries. Quotes, news and indicators come from public sources and from providers configured by the user (CVM, BCB, B3, brapi, Finnhub…), may be delayed, incomplete or wrong, and are not investment advice nor an offer to buy or sell securities."),
      "lds-legal"));
    wait.push(pic.decode());
  }
  const root = line("", `lds lds-pending${compact ? " lds-compact" : ""}`, page);
  root.id = "pbb-boot";
  root.setAttribute("role", "status");
  root.setAttribute("aria-live", "polite");
  document.body.append(root);
  // Blank until the bundled JetBrains Mono (shell/shell.css @font-face) and the map are ready, at most 400 ms.
  if (document.fonts?.load) wait.push(document.fonts.load('400 14px "PBB Terminal"'), document.fonts.load('600 24px "JetBrains Mono PBB"'), document.fonts.load('400 14px "JetBrains Mono PBB"'));
  void Promise.race([Promise.allSettled(wait), sleep(400)]).then(() => root.classList.remove("lds-pending"));
  return { root, detail, log, act, meta };
}

function stateText(st: ShellStatus | null, elapsed: number): string {
  if (!st) {
    return elapsed > PATIENCE_MS
      ? t("O servidor local não respondeu. Fora do app instalado, inicie-o com scripts/dev.ps1 worker.",
          "The local server did not answer. Outside the installed app, start it with scripts/dev.ps1 worker.")
      : "";
  }
  const extra = st.restarts ? t(` (reinícios: ${st.restarts})`, ` (restarts: ${st.restarts})`) : "";
  const port = workerAddr().split(":")[1] ?? "";
  switch (st.state) {
    case "port_in_use": return t(`Porta ${port} ocupada por outro programa — feche-o para o PersonalBB iniciar o servidor.`,
                                 `Port ${port} is taken by another program — close it so PersonalBB can start its server.`);
    case "failed": return (st.detail || t("O servidor local falhou ao iniciar.", "The local server failed to start.")) + extra;
    case "restarting": return (st.detail || t("O servidor parou — reiniciando…", "The server stopped — restarting…")) + extra;
    default: return elapsed > 8000 ? t("Primeira inicialização pode levar alguns segundos…", "First start can take a few seconds…") : "";
  }
}

/** Resolves once the worker answers /api/health (or the user chooses to continue without it). */
export async function waitForWorker(): Promise<void> {
  startGuard();
  const t0 = Date.now();
  // The main window shows the loading screen at once, every start. The other windows only wait: they open while the
  // main window runs, so the worker almost always answers the first probe.
  // Inside the shell, wait for its verdict too: a worker that answers health may be one it is about to replace
  // (an older version or a dev worker without sign-in), and the sign-in gate must ask the worker that stays.
  const screen = mainWindow ? mountScreen(false) : null;
  if (!screen && (await healthy(1500)) && (!hasShell || (await shellStatus())?.state === "ready")) return;
  const { root, detail, log, act, meta } = screen ?? mountScreen(true);

  let done = false;
  let shownLog = "";
  return new Promise<void>((resolve) => {
    const finish = () => {
      if (done) return;
      done = true;
      resolve();
      // main.ts builds the app as soon as this resolves: fade once that has run, so the screen lifts off the app.
      setTimeout(() => {
        root.classList.add("lds-out");
        setTimeout(() => root.remove(), FADE_MS + 50);
      }, 30);
    };
    const offerContinue = () => {
      if (act.childElementCount) return;
      const b = document.createElement("button");
      b.textContent = t("Continuar sem servidor", "Continue without server");
      b.onclick = finish;
      act.append(b);
    };
    (async () => {
      while (!done) {
        const [ok, st] = await Promise.all([healthy(1200), shellStatus()]);
        if (done) return;
        const elapsed = Date.now() - t0;
        if (ok && (!hasShell || !st || st.state === "ready")) {
          if (screen && elapsed < MIN_MS) await sleep(MIN_MS - elapsed);
          return finish();
        }
        detail.textContent = stateText(st, elapsed);
        const stuck = st?.state === "port_in_use" || st?.state === "failed";
        root.classList.toggle("lds-stopped", stuck);
        if (stuck || elapsed > PATIENCE_MS) offerContinue();
        if (st?.log_path && (stuck || st.restarts || elapsed > 15000) && shownLog !== st.log_path) {
          shownLog = st.log_path;
          const copy = document.createElement("button");
          copy.textContent = t("copiar", "copy");
          copy.onclick = () => navigator.clipboard?.writeText(st.log_path!).catch(() => {});
          log.replaceChildren(t("Log: ", "Log: ") + st.log_path, copy);
        }
        // address and clock once the wait is longer than a normal start
        meta.textContent = elapsed > 2000 ? `${workerAddr() ? workerAddr() + " · " : ""}${Math.floor(elapsed / 1000)} s` : "";
        await sleep(POLL_MS);
      }
    })();
  });
}

// ------------------------------------------------------------------ runtime guard
let failures = 0;
let banner: HTMLElement | null = null;

function isApi(input: RequestInfo | URL): boolean {
  try {
    const u = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, location.href);
    return u.pathname.startsWith("/api/") && u.origin === (API_BASE ? new URL(API_BASE).origin : location.origin);
  } catch {
    return false;
  }
}

async function reconnect() {
  banner = line(t("Reconectando ao servidor local", "Reconnecting to the local server"), "");
  banner.id = "pbb-reconn";
  banner.append(Object.assign(document.createElement("span"), { className: "lds-ell" }));
  document.body.append(banner);
  while (!(await healthy(1500))) {
    const st = await shellStatus();
    if (banner && st?.state === "port_in_use") banner.firstChild!.textContent = t(`Porta ${workerAddr().split(":")[1] ?? ""} ocupada por outro programa`, `Port ${workerAddr().split(":")[1] ?? ""} taken by another program`);
    await sleep(1000);
  }
  banner?.remove();
  banner = null;
  failures = 0;
}

function startGuard() {
  if ((window.fetch as { pbbGuard?: boolean }).pbbGuard) return;
  const guarded = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    if (!isApi(input)) return rawFetch(input, init);
    try {
      const r = await rawFetch(input, init);
      // Sign-in required (the worker was replaced by one that enforces it, or the session was revoked): reload so the
      // sign-in gate runs again. At most once a minute, so a misbehaving worker cannot cause a reload loop.
      if (r.status === 401 && !new URL(r.url || location.href).pathname.startsWith("/api/license/")) relogin();
      // The Vite proxy answers a dead worker with a bare 5xx (the worker itself always answers JSON).
      if (r.status >= 500 && !(r.headers.get("content-type") ?? "").includes("json")) fail();
      else failures = 0;
      return r;
    } catch (e) {
      if (!(init?.signal?.aborted || (e as Error)?.name === "AbortError")) fail();
      throw e;
    }
  };
  (guarded as { pbbGuard?: boolean }).pbbGuard = true;
  window.fetch = guarded as typeof fetch;
}

function relogin() {
  try {
    const last = Number(sessionStorage.getItem("pbb-relogin") || 0);
    if (Date.now() - last < 60_000) return;
    sessionStorage.setItem("pbb-relogin", String(Date.now()));
  } catch {
    return;
  }
  location.reload();
}

function fail() {
  if (++failures >= 2 && !banner) void reconnect();
}
