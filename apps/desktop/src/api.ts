// Worker API client. Under the Vite dev server /api is proxied to the worker;
// inside a built Tauri window the page is not served by Vite, so we talk to the
// loopback worker directly.
export const isTauri = "__TAURI_INTERNALS__" in window || location.protocol === "tauri:" || location.hostname === "tauri.localhost";
export const API_BASE = isTauri ? "http://127.0.0.1:18100" : "";

export class ApiError extends Error {
  constructor(message: string, public status: number, public source?: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init?: RequestInit & { signal?: AbortSignal }): Promise<T> {
  let res: Response;
  try {
    res = await fetch(API_BASE + path, init);
  } catch (e) {
    // A panel that re-renders cancels its in-flight request: that is not a worker outage.
    if (init?.signal?.aborted || (e as Error)?.name === "AbortError") throw e;
    throw new ApiError("Worker indisponível (127.0.0.1:18100) — inicie com scripts/dev.ps1 worker", 0);
  }
  const body = await res.json().catch((e) => {
    if (init?.signal?.aborted) throw e; // body cut short by a cancelled request: not a response to cache or show
    return { error: `HTTP ${res.status}` };
  });
  if (!res.ok) throw new ApiError(body.error ?? `HTTP ${res.status}`, res.status, body.source);
  return body as T;
}

export const post = <T = any>(path: string, body: unknown, headers: Record<string, string> = {}) =>
  api<T>(path, {
    method: "POST",
    body: body instanceof ArrayBuffer ? body : JSON.stringify(body),
    headers: { "Content-Type": body instanceof ArrayBuffer ? "application/octet-stream" : "application/json", ...headers },
  });

export const qs = (o: Record<string, string | number | undefined | null>) =>
  Object.entries(o)
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&");
