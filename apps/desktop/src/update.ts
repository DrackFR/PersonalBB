// Updates, two paths (BACKLOG AU-1):
//  * In-app (installed app with the signed updater, src-tauri/src/updates.rs): at start and every 6 h the shell checks
//    the signed feed (latest.json in DrackFR/PersonalBB-releases); a newer version downloads in the background (the
//    strip shows the progress), its signature is checked, and the strip then offers "Restart to update": the shell
//    stops the worker, runs the installer in passive mode (a small progress window, no questions) and the installer
//    reopens PersonalBB. Nothing installs without that click; "Later" hides the strip until the next start.
//  * Fallback (updater disabled: debug/dev builds, no public key, a plain browser, or the feed failing): the
//    version the administrator published (GET /api/app/info, license.py, pbb_app_info) with a "Download ↗" link that
//    opens in the default browser through the shell's open_external command. A dismissed version stays hidden on
//    this computer until a newer one is published.
// Any failure (offline, signed out, fixtures mode) leaves the strip hidden: it is a hint, never an error.
import { api, isTauri } from "./api";
import { t } from "./format";
import { load, save } from "./state";
import { el } from "./ui";

export interface AppInfo {
  local: string;
  version: string | null;
  url: string | null;
  notes: string | null;
  published_at: string | null;
  update_available: boolean;
}

/** updates.rs `update_state` / `update_check`. */
export interface NativeUpdate {
  enabled: boolean;
  phase: "idle" | "checking" | "none" | "downloading" | "ready" | "error";
  current: string;
  version: string | null;
  notes: string | null;
  date: string | null;
  done: number;
  total: number | null;
  error: string | null;
}

const CHECK_EVERY_MS = 6 * 3600_000;
const POLL_MS = 700;
const DISMISSED_KEY = "pbb.update.dismissed";

let banner: HTMLElement | null = null;
let timer: number | undefined;
let poll: number | undefined;
let later = false; // "Later" on a downloaded update: hidden until the next start

/** Starts the checks (idempotent); call once from the main window after sign-in. */
export function mountUpdateBanner(): void {
  if (timer !== undefined) return;
  void check();
  timer = window.setInterval(() => void check(), CHECK_EVERY_MS);
}

async function invokeJson<T>(cmd: string): Promise<T> {
  const { invoke } = await import("@tauri-apps/api/core");
  return JSON.parse(await invoke<string>(cmd)) as T;
}

async function check(): Promise<void> {
  if (isTauri) {
    let st: NativeUpdate | null = null;
    try {
      st = await invokeJson<NativeUpdate>("update_check");
    } catch {
      st = null; // an older shell without the commands: fall back
    }
    if (st?.enabled && st.phase !== "error") {
      renderNative(st);
      return;
    }
  }
  await checkPublished();
}

// ------------------------------------------------------------------ in-app (signed updater)

function renderNative(st: NativeUpdate): void {
  if (st.phase === "downloading" || st.phase === "checking") {
    if (st.phase === "downloading") showNative(st);
    if (poll === undefined) poll = window.setInterval(() => void pollNative(), POLL_MS);
    return;
  }
  stopPoll();
  if (st.phase === "ready" && !later) showNative(st);
  else if (st.phase === "error") void checkPublished(); // e.g. the feed is down: the published link still works
  else hide();
}

async function pollNative(): Promise<void> {
  try {
    renderNative(await invokeJson<NativeUpdate>("update_state"));
  } catch {
    stopPoll();
  }
}

function stopPoll(): void {
  if (poll !== undefined) window.clearInterval(poll);
  poll = undefined;
}

function pct(st: NativeUpdate): string {
  if (!st.total) return `${(st.done / 1048576).toFixed(0)} MB`;
  return `${Math.min(100, Math.floor((st.done / st.total) * 100))}%`;
}

function showNative(st: NativeUpdate): void {
  const version = st.version ?? "?";
  const ready = st.phase === "ready";
  const status = el("span", { class: "upd-local" });
  const restart = el("button", { type: "button", class: "btn primary sm",
    title: t("Fecha o PersonalBB, instala a nova versão e o abre de novo", "Closes PersonalBB, installs the new version and opens it again") },
    t("Reiniciar para atualizar", "Restart to update")) as HTMLButtonElement;
  restart.onclick = async () => {
    restart.disabled = true;
    status.textContent = t("instalando…", "installing…");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("update_install"); // the shell exits here when the installer starts
    } catch (e) {
      restart.disabled = false;
      status.textContent = t(`falhou: ${String(e)}`, `failed: ${String(e)}`);
    }
  };
  const next = el("div", { class: "update-banner", role: "status" },
    el("strong", {}, ready ? t(`Versão ${version} pronta`, `Version ${version} ready`)
                           : t(`Baixando a versão ${version}… ${pct(st)}`, `Downloading version ${version}… ${pct(st)}`)),
    status,
    st.notes ? el("span", { class: "upd-notes", title: st.notes }, st.notes) : el("span", { class: "upd-notes" }),
    ready ? restart : null,
    ready ? el("button", { type: "button", class: "btn sm", title: t("Instala na próxima vez que o PersonalBB abrir e encontrar a atualização", "Installs the next time PersonalBB starts and finds the update"),
      onclick: () => { later = true; hide(); } }, t("Depois", "Later")) : null,
  );
  status.textContent = t(`(você usa a ${st.current})`, `(you have ${st.current})`);
  if (banner) banner.replaceWith(next);
  else document.body.append(next);
  banner = next;
}

// ------------------------------------------------------------------ fallback: the administrator's published link

async function checkPublished(): Promise<void> {
  let info: AppInfo;
  try {
    info = await api<AppInfo>("/api/app/info", { timeoutMs: 20_000 });
  } catch {
    return;
  }
  if (!info.update_available || !info.version || load<string | null>(DISMISSED_KEY, null) === info.version) {
    hide();
    return;
  }
  show(info);
}

function hide(): void {
  banner?.remove();
  banner = null;
}

function show(info: AppInfo): void {
  const version = info.version!;
  const dismiss = () => {
    save(DISMISSED_KEY, version);
    hide();
  };
  // Look: shell/shell.css (.update-banner), with the kit's buttons.
  const next = el("div", { class: "update-banner", role: "status" },
    el("strong", {}, t(`Nova versão ${version} disponível`, `New version ${version} available`)),
    el("span", { class: "upd-local" }, t(`(você usa a ${info.local})`, `(you have ${info.local})`)),
    info.notes ? el("span", { class: "upd-notes", title: info.notes }, info.notes) : null,
    info.url ? el("button", { type: "button", class: "btn primary sm", onclick: () => void openExternal(info.url!) }, t("Baixar ↗", "Download ↗")) : null,
    el("button", { type: "button", class: "ibtn", title: t("Ocultar até a próxima versão", "Hide until the next version"), "aria-label": t("Fechar", "Close"), onclick: dismiss }, "×"),
  );
  if (banner) banner.replaceWith(next);
  else document.body.append(next);
  banner = next;
}

/** https links only (the shell refuses anything else too). */
export async function openExternal(url: string): Promise<void> {
  if (!url.startsWith("https://")) return;
  if (!isTauri) {
    window.open(url, "_blank", "noopener");
    return;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("open_external", { url });
}
