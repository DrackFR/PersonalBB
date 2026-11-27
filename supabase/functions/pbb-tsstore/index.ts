// Edge Function pbb-tsstore: signed Storage URLs for the time-series mirror (docs/tsstore-mirror.md).
//
// The app holds only the publishable key and its own session (username, device hash, token). It POSTs
//   {"op": "upload" | "download" | "purge", "username", "device", "token", "ids": ["<32 hex>", ...]}
// here. This function holds the project's secret key (service_role) and never decides anything itself: it asks the
// database (public.pbb_ts_authorize, reachable only with the secret key) which Storage paths this session may act on,
// and signs URLs (or deletes) for exactly those paths. A client never names a path, so it can never reach another
// account's prefix. Deploy with JWT verification off (the caller sends no user JWT):
//   supabase functions deploy pbb-tsstore --no-verify-jwt     (or [functions.pbb-tsstore] verify_jwt = false)
//
// Answers: {"ok": true, "items": [{"id", "url"}]} (upload / download), {"ok": true, "count": n} (purge),
// {"ok": false, "code", "error"} with HTTP 400 (bad request), 401 (session refused) or 502 (Storage or database
// failed). Errors never echo a token, a key or a signed URL. Erasable TypeScript only (runs on Deno and on Node's
// type stripping, which the local test uses); no imports.

export type Env = { url: string; key: string };
type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

const ID = /^[0-9a-f]{32}$/;
const DEVICE = /^[0-9a-f]{64}$/;
const USERNAME = /^[A-Za-z0-9._-]{3,32}$/;
const OPS = new Set(["upload", "download", "purge"]);

function answer(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function refuse(status: number, code: string, error: string): Response {
  return answer(status, { ok: false, code, error });
}

// The secret key: the new-style SUPABASE_SECRET_KEYS (a JSON object of name -> key; "default" first), else the
// legacy service_role JWT. Never logged.
export function envFrom(get: (name: string) => string | undefined): Env | null {
  const url = (get("SUPABASE_URL") || "").replace(/\/+$/, "");
  let key = "";
  try {
    const keys = JSON.parse(get("SUPABASE_SECRET_KEYS") || "{}");
    if (keys && typeof keys === "object") key = String(keys.default || Object.values(keys)[0] || "");
  } catch {
    key = "";
  }
  key = key || get("SUPABASE_SERVICE_ROLE_KEY") || "";
  return url && key ? { url, key } : null;
}

function headers(env: Env, extra: Record<string, string> = {}): Record<string, string> {
  // A secret key (sb_secret_...) goes in apikey only; a legacy service_role JWT also as the bearer token.
  const h: Record<string, string> = { apikey: env.key, "Content-Type": "application/json", ...extra };
  if (env.key.startsWith("eyJ")) h.Authorization = `Bearer ${env.key}`;
  return h;
}

async function rpc(env: Env, fetchImpl: Fetch, fn: string, params: unknown): Promise<{ status: number; body: any }> {
  const r = await fetchImpl(`${env.url}/rest/v1/rpc/${fn}`, {
    method: "POST", headers: headers(env), body: JSON.stringify(params),
  });
  let body: any = null;
  try {
    body = await r.json();
  } catch {
    body = null;
  }
  return { status: r.status, body };
}

function joinStorage(env: Env, rel: unknown): string | null {
  // Storage answers a path relative to /storage/v1 ("/object/upload/sign/..." or "/object/sign/...").
  if (typeof rel !== "string" || !rel.startsWith("/object/")) return null;
  return `${env.url}/storage/v1${rel}`;
}

export async function handle(req: Request, env: Env | null, fetchImpl: Fetch = fetch): Promise<Response> {
  if (req.method !== "POST") return refuse(405, "method", "use POST");
  if (!env) return refuse(500, "config", "function not configured");
  let body: any;
  try {
    body = await req.json();
  } catch {
    return refuse(400, "bad_request", "JSON body expected");
  }
  const { op, username, device, token, ids } = body || {};
  if (!OPS.has(op) || typeof username !== "string" || !USERNAME.test(username) || typeof device !== "string"
      || !DEVICE.test(device) || typeof token !== "string" || token.length < 16 || token.length > 200
      || !Array.isArray(ids) || ids.length < 1 || ids.length > 64 || !ids.every((i) => typeof i === "string" && ID.test(i))) {
    return refuse(400, "bad_request", "op, username, device, token and 1-64 object ids expected");
  }
  const session = { p_username: username, p_device: device, p_token: token };
  const auth = await rpc(env, fetchImpl, "pbb_ts_authorize", { ...session, p_op: op, p_ids: ids });
  if (auth.status === 401 || auth.status === 403 || auth.body?.code === "28000") {
    return refuse(401, "session", "sessao invalida / invalid session");
  }
  if (auth.status >= 300 || !auth.body || auth.body.ok !== true || !Array.isArray(auth.body.items)) {
    return refuse(502, "database", "authorization failed");
  }
  const bucket = encodeURIComponent(String(auth.body.bucket));
  const ttl = Number(auth.body.ttl) || 600;
  const items: { id: string; path: string }[] = auth.body.items.filter(
    (it: any) => it && typeof it.id === "string" && typeof it.path === "string" && ids.includes(it.id));
  if (items.length === 0) return answer(200, op === "purge" ? { ok: true, count: 0 } : { ok: true, items: [] });

  if (op === "upload") {
    const out = [];
    for (const it of items) {
      // upsert: a pending reservation may be uploaded again (an interrupted or short upload); stored objects are
      // never signed for upload, so they stay immutable.
      const r = await fetchImpl(`${env.url}/storage/v1/object/upload/sign/${bucket}/${it.path}`, {
        method: "POST", headers: headers(env, { "x-upsert": "true" }), body: "{}",
      });
      const j: any = r.ok ? await r.json().catch(() => null) : null;
      const url = joinStorage(env, j?.url);
      if (!url) return refuse(502, "storage", "could not sign an upload");
      out.push({ id: it.id, url });
    }
    return answer(200, { ok: true, items: out });
  }

  if (op === "download") {
    const r = await fetchImpl(`${env.url}/storage/v1/object/sign/${bucket}`, {
      method: "POST", headers: headers(env), body: JSON.stringify({ expiresIn: ttl, paths: items.map((i) => i.path) }),
    });
    const j: any = r.ok ? await r.json().catch(() => null) : null;
    if (!Array.isArray(j)) return refuse(502, "storage", "could not sign downloads");
    const byPath = new Map(items.map((i) => [i.path, i.id]));
    const out = [];
    for (const s of j) {
      const id = byPath.get(s?.path);
      const url = joinStorage(env, s?.signedURL);
      if (id && url && !s?.error) out.push({ id, url });
    }
    return answer(200, { ok: true, items: out });
  }

  // purge: delete exactly the authorised paths, then let the database turn the rows whose object is gone into
  // tombstones (it checks storage.objects itself, so a failed delete leaves the row counted and retried).
  const del = await fetchImpl(`${env.url}/storage/v1/object/${bucket}`, {
    method: "DELETE", headers: headers(env), body: JSON.stringify({ prefixes: items.map((i) => i.path) }),
  });
  if (!del.ok) return refuse(502, "storage", "could not delete");
  const done = await rpc(env, fetchImpl, "pbb_ts_purged", { ...session, p_ids: items.map((i) => i.id) });
  if (done.status >= 300 || done.body?.ok !== true) return refuse(502, "database", "deletion not recorded");
  return answer(200, { ok: true, count: Number(done.body.count) || 0 });
}

declare const Deno: any;
if (typeof Deno !== "undefined" && Deno?.serve) {
  const env = envFrom((n) => Deno.env.get(n));
  Deno.serve((req: Request) => handle(req, env));
}
