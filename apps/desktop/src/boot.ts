// Boot splash + connection guard for the local worker (127.0.0.1:18100).
//  * waitForWorker(): resolves as soon as /api/health answers. If the first quick probe fails it shows a full-screen
//    splash, polls every 300 ms and, inside the Tauri shell, shows the supervisor's state (worker_status command:
//    starting / restarting / failed / port_in_use + log path). After ~60 s (or at once for port_in_use / failed) it
//    offers "Continuar sem servidor"; it keeps polling and closes itself when the worker comes up.
//  * Runtime guard: wraps window.fetch for /api calls; after 2 consecutive network failures it shows a small
//    non-blocking "Reconectando…" banner and polls health every second until it answers.
// Works the same in a plain browser (Vite dev, no __TAURI_INTERNALS__): only the shell state is missing.
import { API_BASE } from "./api";
import { t } from "./format";

interface ShellStatus {
  state: "starting" | "ready" | "restarting" | "failed" | "port_in_use"; detail: string; restarts: number;
  log_path: string | null; worker_version: string | null; expected_version: string | null; stale: boolean; owned: boolean;
}

const POLL_MS = 300;
const hasShell = "__TAURI_INTERNALS__" in window;
// Inside the app the shell is starting the worker: wait. In a plain browser nobody will start it: offer to continue soon.
const PATIENCE_MS = hasShell ? 60_000 : 3_000;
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

function css() {
  if (document.getElementById("pbb-boot-css")) return;
  const s = document.createElement("style");
  s.id = "pbb-boot-css";
  s.textContent = `
#pbb-boot{position:fixed;inset:0;z-index:2147483000;background:#000;color:#ddd;display:flex;align-items:center;justify-content:center;
  font:13px/1.45 var(--mono,Consolas,"Courier New",monospace)}
#pbb-boot .pb-box{width:min(560px,92vw);border:1px solid #333;border-top:3px solid #ff9800;background:#0a0a0a;padding:18px 22px 14px}
#pbb-boot .pb-logo{color:#ff9800;font-weight:700;font-size:18px;letter-spacing:2px}
#pbb-boot .pb-logo span{color:#8c8c8c;font-weight:400;font-size:12px;margin-left:8px;letter-spacing:3px}
#pbb-boot .pb-msg{margin:16px 0 8px;color:#fff;font-size:14px}
#pbb-boot .pb-dots::after{content:"";display:inline-block;width:3ch;text-align:left;animation:pbdots 1.2s steps(4,end) infinite}
@keyframes pbdots{0%{content:""}25%{content:"."}50%{content:".."}75%{content:"..."}}
#pbb-boot .pb-bar{height:3px;background:#1b1b1b;overflow:hidden;position:relative}
#pbb-boot .pb-bar i{position:absolute;top:0;bottom:0;width:30%;background:#ff9800;animation:pbbar 1.1s ease-in-out infinite}
#pbb-boot.stopped .pb-bar i{animation:none;width:100%;background:#9a1717}
#pbb-boot.stopped .pb-dots::after{animation:none}
@keyframes pbbar{0%{left:-30%}100%{left:100%}}
#pbb-boot .pb-detail{margin-top:10px;color:#ffa028;min-height:1.45em}
#pbb-boot .pb-log{margin-top:6px;color:#8c8c8c;font-size:11px;word-break:break-all}
#pbb-boot .pb-log button,#pbb-boot .pb-act button{font:inherit;cursor:pointer;background:#3a3a3a;color:#fff;border:0;padding:2px 8px;margin-left:6px}
#pbb-boot .pb-act{margin-top:12px;display:flex;gap:6px;justify-content:flex-end}
#pbb-boot .pb-act button{background:#ff9800;color:#000;padding:4px 12px;font-weight:700}
#pbb-boot .pb-foot{margin-top:12px;display:flex;justify-content:space-between;color:#555;font-size:11px}
#pbb-reconn{position:fixed;top:6px;left:50%;transform:translateX(-50%);z-index:2147482000;pointer-events:none;background:#000;color:#ff9800;
  border:1px solid #ff9800;padding:3px 12px;font:12px var(--mono,Consolas,monospace);box-shadow:0 2px 8px #000a}
#pbb-reconn .pb-dots::after{content:"";display:inline-block;width:3ch;text-align:left;animation:pbdots 1.2s steps(4,end) infinite}`;
  document.head.append(s);
}

function line(text: string, cls: string) {
  const d = document.createElement("div");
  d.className = cls;
  d.textContent = text;
  return d;
}

function stateText(st: ShellStatus | null, elapsed: number): string {
  if (!st) {
    return elapsed > PATIENCE_MS
      ? t("O servidor local não respondeu. Fora do app instalado, inicie-o com scripts/dev.ps1 worker.",
          "The local server did not answer. Outside the installed app, start it with scripts/dev.ps1 worker.")
      : "";
  }
  const extra = st.restarts ? t(` (reinícios: ${st.restarts})`, ` (restarts: ${st.restarts})`) : "";
  switch (st.state) {
    case "port_in_use": return t("Porta 18100 ocupada por outro programa — feche-o para o PersonalBB iniciar o servidor.",
                                 "Port 18100 is taken by another program — close it so PersonalBB can start its server.");
    case "failed": return (st.detail || t("O servidor local falhou ao iniciar.", "The local server failed to start.")) + extra;
    case "restarting": return (st.detail || t("O servidor parou — reiniciando…", "The server stopped — restarting…")) + extra;
    default: return elapsed > 8000 ? t("Primeira inicialização pode levar alguns segundos…", "First start can take a few seconds…") : "";
  }
}

/** Resolves once the worker answers /api/health (or the user chooses to continue without it). */
export async function waitForWorker(): Promise<void> {
  startGuard();
  // Inside the shell, wait for its verdict too: a worker that answers health may be one it is about to replace
  // (an older version or a dev worker without sign-in), and the sign-in gate must ask the worker that stays.
  if ((await healthy(1500)) && (!hasShell || (await shellStatus())?.state === "ready")) return;
  css();
  const msg = line("", "pb-msg");
  msg.append(t("Iniciando o servidor local", "Starting the local server"), Object.assign(document.createElement("span"), { className: "pb-dots" }));
  const bar = document.createElement("div");
  bar.className = "pb-bar";
  bar.append(document.createElement("i"));
  const detail = line("", "pb-detail");
  const log = line("", "pb-log");
  const act = line("", "pb-act");
  const clock = document.createElement("span");
  const foot = line("", "pb-foot");
  foot.append(Object.assign(document.createElement("span"), { textContent: "127.0.0.1:18100" }), clock);
  const logo = line("PersonalBB", "pb-logo");
  logo.append(Object.assign(document.createElement("span"), { textContent: "TERMINAL" }));
  const box = line("", "pb-box");
  box.append(logo, msg, bar, detail, log, act, foot);
  const root = document.createElement("div");
  root.id = "pbb-boot";
  root.setAttribute("role", "status");
  root.setAttribute("aria-live", "polite");
  root.append(box);
  document.body.append(root);

  const t0 = Date.now();
  let done = false;
  let shownLog = "";
  return new Promise<void>((resolve) => {
    const finish = () => {
      if (done) return;
      done = true;
      root.remove();
      resolve();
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
        if ((ok && (!hasShell || !st || st.state === "ready")) || done) return finish();
        const elapsed = Date.now() - t0;
        detail.textContent = stateText(st, elapsed);
        const stuck = st?.state === "port_in_use" || st?.state === "failed";
        root.classList.toggle("stopped", stuck);
        if (stuck || elapsed > PATIENCE_MS) offerContinue();
        if (st?.log_path && (stuck || st.restarts || elapsed > 15000) && shownLog !== st.log_path) {
          shownLog = st.log_path;
          const copy = document.createElement("button");
          copy.textContent = t("copiar", "copy");
          copy.onclick = () => navigator.clipboard?.writeText(st.log_path!).catch(() => {});
          log.replaceChildren(t("Log: ", "Log: ") + st.log_path, copy);
        }
        clock.textContent = `${Math.floor(elapsed / 1000)} s`;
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
  css();
  banner = line(t("Reconectando ao servidor local", "Reconnecting to the local server"), "");
  banner.id = "pbb-reconn";
  banner.append(Object.assign(document.createElement("span"), { className: "pb-dots" }));
  document.body.append(banner);
  while (!(await healthy(1500))) {
    const st = await shellStatus();
    if (banner && st?.state === "port_in_use") banner.firstChild!.textContent = t("Porta 18100 ocupada por outro programa", "Port 18100 taken by another program");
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
