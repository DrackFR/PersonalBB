// Local check of the Edge Function's request handling with a fake fetch (no network, no Supabase):
//   node --test supabase/functions/pbb-tsstore/index.test.ts      (Node 22.18+ / 23.6+ strips the types)
import { test } from "node:test";
import assert from "node:assert/strict";
import { envFrom, handle } from "./index.ts";

const ENV = { url: "https://proj.supabase.co", key: "sb_secret_test" };
const SESSION = { username: "ana", device: "a".repeat(64), token: "t".repeat(64) };
const ID1 = "1".repeat(32);
const ID2 = "2".repeat(32);
const PFX = "f".repeat(32);

type Call = { url: string; init: any };

function fakeFetch(authorized: string[], opts: { session?: boolean; storageFails?: boolean } = {}) {
  const calls: Call[] = [];
  const fn = async (url: string, init: any = {}) => {
    calls.push({ url, init });
    const body = init.body ? JSON.parse(init.body) : null;
    const json = (status: number, b: unknown) => new Response(JSON.stringify(b), { status });
    if (url.endsWith("/rest/v1/rpc/pbb_ts_authorize")) {
      if (opts.session === false) return json(401, { code: "28000", message: "sessao invalida" });
      return json(200, { ok: true, bucket: "pbb-tsstore", ttl: 600,
        items: authorized.map((id) => ({ id, path: `${PFX}/${id}`, bytes: 10 })) });
    }
    if (url.endsWith("/rest/v1/rpc/pbb_ts_purged")) return json(200, { ok: true, count: body.p_ids.length });
    if (opts.storageFails) return json(500, { message: "down" });
    if (url.includes("/storage/v1/object/upload/sign/")) {
      return json(200, { url: `/object/upload/sign/pbb-tsstore/${url.split("/pbb-tsstore/")[1]}?token=up` });
    }
    if (url.endsWith("/storage/v1/object/sign/pbb-tsstore")) {
      return json(200, body.paths.map((p: string) => ({ path: p, signedURL: `/object/sign/pbb-tsstore/${p}?token=dl`,
                                                         error: null })));
    }
    if (url.endsWith("/storage/v1/object/pbb-tsstore") && init.method === "DELETE") return json(200, []);
    return json(404, {});
  };
  return { calls, fn };
}

function req(body: unknown, method = "POST") {
  return new Request("https://proj.supabase.co/functions/v1/pbb-tsstore", {
    method, body: method === "POST" ? JSON.stringify(body) : undefined,
  });
}

test("signs only what the database authorised, never a client path", async () => {
  const f = fakeFetch([ID1]);
  const r = await handle(req({ op: "download", ...SESSION, ids: [ID1, ID2] }), ENV, f.fn);
  assert.equal(r.status, 200);
  const out = await r.json();
  assert.deepEqual(out.items.map((i: any) => i.id), [ID1]);
  assert.equal(out.items[0].url, `https://proj.supabase.co/storage/v1/object/sign/pbb-tsstore/${PFX}/${ID1}?token=dl`);
  const auth = JSON.parse(f.calls[0].init.body);
  assert.deepEqual(auth, { p_username: "ana", p_device: SESSION.device, p_token: SESSION.token, p_op: "download",
                           p_ids: [ID1, ID2] });
  assert.equal(f.calls[0].init.headers.apikey, "sb_secret_test");
  assert.equal(f.calls[0].init.headers.Authorization, undefined); // a secret key is not a JWT
});

test("upload URLs are signed with upsert, one per authorised object", async () => {
  const f = fakeFetch([ID1, ID2]);
  const out = await (await handle(req({ op: "upload", ...SESSION, ids: [ID1, ID2] }), ENV, f.fn)).json();
  assert.equal(out.items.length, 2);
  const signs = f.calls.filter((c) => c.url.includes("/object/upload/sign/"));
  assert.equal(signs.length, 2);
  assert.equal(signs[0].init.headers["x-upsert"], "true");
  assert.ok(signs[0].url.endsWith(`/pbb-tsstore/${PFX}/${ID1}`));
});

test("purge deletes the authorised paths, then records it", async () => {
  const f = fakeFetch([ID2]);
  const out = await (await handle(req({ op: "purge", ...SESSION, ids: [ID1, ID2] }), ENV, f.fn)).json();
  assert.deepEqual(out, { ok: true, count: 1 });
  const del = f.calls.find((c) => c.init.method === "DELETE");
  assert.deepEqual(JSON.parse(del!.init.body), { prefixes: [`${PFX}/${ID2}`] });
  assert.ok(f.calls[f.calls.length - 1].url.endsWith("/rpc/pbb_ts_purged"));
});

test("refusals: bad input, bad session, Storage down, nothing authorised", async () => {
  const f = fakeFetch([ID1]);
  for (const bad of [{ op: "list", ...SESSION, ids: [ID1] }, { op: "download", ...SESSION, ids: ["../x"] },
                     { op: "download", ...SESSION, ids: [] }, { op: "download", ...SESSION, device: "x", ids: [ID1] },
                     { op: "download", ...SESSION, ids: Array(65).fill(ID1) }]) {
    assert.equal((await handle(req(bad), ENV, f.fn)).status, 400);
  }
  assert.equal(f.calls.length, 0); // nothing reached the database
  assert.equal((await handle(req({}, "GET"), ENV, f.fn)).status, 405);
  const s = fakeFetch([ID1], { session: false });
  assert.equal((await handle(req({ op: "download", ...SESSION, ids: [ID1] }), ENV, s.fn)).status, 401);
  const d = fakeFetch([ID1], { storageFails: true });
  const r = await handle(req({ op: "download", ...SESSION, ids: [ID1] }), ENV, d.fn);
  assert.equal(r.status, 502);
  assert.ok(!(await r.text()).includes("token"));
  const n = fakeFetch([]);
  assert.deepEqual(await (await handle(req({ op: "purge", ...SESSION, ids: [ID1] }), ENV, n.fn)).json(),
                   { ok: true, count: 0 });
  assert.equal(n.calls.length, 1); // no Storage call when nothing is authorised
  assert.equal((await handle(req({ op: "download", ...SESSION, ids: [ID1] }), null, f.fn)).status, 500);
});

test("environment: new secret keys first, legacy service_role JWT as fallback", () => {
  const get = (m: Record<string, string>) => (n: string) => m[n];
  assert.deepEqual(envFrom(get({ SUPABASE_URL: "https://p.supabase.co/", SUPABASE_SECRET_KEYS: '{"default":"sb_secret_a"}',
                                 SUPABASE_SERVICE_ROLE_KEY: "eyJold" })), { url: "https://p.supabase.co", key: "sb_secret_a" });
  assert.deepEqual(envFrom(get({ SUPABASE_URL: "https://p.supabase.co", SUPABASE_SERVICE_ROLE_KEY: "eyJold" })),
                   { url: "https://p.supabase.co", key: "eyJold" });
  assert.equal(envFrom(get({ SUPABASE_URL: "https://p.supabase.co" })), null);
});
