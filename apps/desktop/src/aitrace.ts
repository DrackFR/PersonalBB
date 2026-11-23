/** Minimal, best-effort local task telemetry. Never send free-form content. */
export interface TraceEventInput {
  run_id?: string;
  phase: string;
  flow?: string;
  status?: string;
  tools?: string[];
  data_ms?: number;
  model_ms?: number;
  render_ms?: number;
  error_code?: string;
  meta?: Record<string, unknown>;
}

const metaKeys = new Set(["panel_count", "block_count", "op_count", "step", "goal", "cache_hits", "partial",
  "cancelled", "allow_portfolio_used", "workspace_version", "conflict", "onboarding_step", "onboarding_action",
  "mode", "source_count"]);
const enums = new Set(["normal", "fast", "deep", "auto", "manual", "start", "next", "back", "skip", "done",
  "dismissed", "create", "edit", "restore", "undo", "workspace", "research", "analysis", "overview",
  "complete", "success", "error", "cancelled", "unknown"]);
const cleanId = (v: unknown): string | undefined => typeof v === "string" && /^[a-z][a-z0-9_-]{0,47}$/.test(v)
  && !/[a-z]{4,6}\d{1,2}/i.test(v) && !/(secret|token|apikey|api_key|password|sk-)/.test(v) ? v : undefined;

export function newRunId(): string {
  const bytes = new Uint8Array(8);
  globalThis.crypto.getRandomValues(bytes);
  return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
}

export function traceEvent(ev: TraceEventInput): void {
  try {
    if (typeof fetch !== "function") return;
    if (!new Set(["task_start", "plan_built", "tools_selected", "first_useful", "workspace_create", "workspace_edit",
      "workspace_restore", "workspace_undo", "error", "cancel", "task_finish", "onboarding_step",
      "onboarding_done", "onboarding_dismissed"]).has(ev.phase)) return;
    const body: Record<string, unknown> = { phase: ev.phase };
    if (typeof ev.run_id === "string" && /^[0-9a-f]{16}$/.test(ev.run_id)) body.run_id = ev.run_id;
    for (const key of ["flow", "status", "error_code"] as const) {
      const value = cleanId(ev[key]);
      if (value) body[key] = value;
    }
    for (const key of ["data_ms", "model_ms", "render_ms"] as const) {
      const value = ev[key];
      if (typeof value === "number" && Number.isFinite(value) && value >= 0) body[key] = Math.min(Math.floor(value), 86400000);
    }
    if (Array.isArray(ev.tools)) body.tools = ev.tools.slice(0, 32).flatMap((item) => {
      if (typeof item !== "string") return [];
      if (/[/?#]/.test(item)) {
        try {
          const parts = new URL(item, "http://localhost").pathname.split("/");
          const name = parts[1] === "api" ? cleanId(parts[2]) : undefined;
          return name ? [`/api/${name}`] : [];
        } catch { return []; }
      }
      const name = cleanId(item);
      return name ? [name] : [];
    });
    if (ev.meta && typeof ev.meta === "object") {
      const meta: Record<string, unknown> = {};
      for (const [key, value] of Object.entries(ev.meta)) {
        if (metaKeys.has(key) && (typeof value === "boolean" ||
          (typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= 1000000) ||
          (typeof value === "string" && enums.has(value)))) meta[key] = value;
      }
      body.meta = meta;
    }
    const installed = typeof window !== "undefined" && typeof location !== "undefined" &&
      ("__TAURI_INTERNALS__" in window || location.protocol === "tauri:" || location.hostname === "tauri.localhost") &&
      !import.meta.env?.DEV;
    const url = (installed ? "http://127.0.0.1:18100" : "") + "/api/ai/telemetry/event";
    void Promise.resolve(fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) })).catch(() => {});
  } catch { /* Telemetry must never break the UI. */ }
}

export function measureRender<T>(runId: string | null | undefined, flow: string, fn: () => T,
                                 meta?: Record<string, unknown>): T {
  const start = typeof performance !== "undefined" ? performance.now() : Date.now();
  const result = fn();
  if (runId) {
    const end = typeof performance !== "undefined" ? performance.now() : Date.now();
    traceEvent({ run_id: runId, flow, phase: flow === "workspace_restore" ? "workspace_restore" : "first_useful",
      render_ms: Math.max(0, end - start), meta });
  }
  return result;
}
