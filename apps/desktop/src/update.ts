// Update banner: asks the worker for the version the administrator published (GET /api/app/info, served by
// license.py from the accounts database's pbb_app_info) at start and every 6 h, and shows a dismissible strip when it
// is newer than the running worker. The download link opens in the default browser through the shell's
// open_external command (the webview opens no windows of its own); in a plain browser it is a normal new tab.
// A dismissed version stays hidden on this computer until a newer one is published. Any failure (offline, signed
// out, fixtures mode, older accounts database) leaves the banner hidden: it is a hint, never an error.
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

const CHECK_EVERY_MS = 6 * 3600_000;
const DISMISSED_KEY = "pbb.update.dismissed";

let banner: HTMLElement | null = null;
let timer: number | undefined;

/** Starts the checks (idempotent); call once from the main window after sign-in. */
export function mountUpdateBanner(): void {
  if (timer !== undefined) return;
  void check();
  timer = window.setInterval(() => void check(), CHECK_EVERY_MS);
}

async function check(): Promise<void> {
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
  const next = el("div", {
    class: "update-banner", role: "status",
    style: {
      position: "fixed", left: "50%", bottom: "26px", transform: "translateX(-50%)", zIndex: "90",
      display: "flex", alignItems: "center", gap: "10px", maxWidth: "min(640px, calc(100vw - 32px))",
      padding: "6px 10px", background: "var(--bg-raised)", color: "var(--text-primary)",
      border: "1px solid var(--accent)", fontFamily: "var(--sans)", fontSize: "12px",
    },
  },
    el("strong", {}, t(`Nova versão ${version} disponível`, `New version ${version} available`)),
    el("span", { style: { color: "var(--text-muted)" } }, t(`(você usa a ${info.local})`, `(you have ${info.local})`)),
    info.notes ? el("span", { title: info.notes, style: { flex: "1", minWidth: "0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } }, info.notes) : null,
    info.url ? el("button", { type: "button", class: "chip", onclick: () => void openExternal(info.url!) }, t("Baixar ↗", "Download ↗")) : null,
    el("button", { type: "button", class: "chip", title: t("Ocultar até a próxima versão", "Hide until the next version"), "aria-label": t("Fechar", "Close"), onclick: dismiss }, "×"),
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
