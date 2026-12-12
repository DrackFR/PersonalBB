// Shared PBQuant apps (src/pbq-share-core.ts): recipient parsing and the next step of each received share.
// Run: node --experimental-strip-types --no-warnings tests/pbqshare.test.ts
import assert from "node:assert/strict";
import type { PbqApp, PbqProject } from "../src/pbq-core.ts";
import { type InboxShare, inboxState, parseRecipients, recipientText } from "../src/pbq-share-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

const project = (id: string, received = false): PbqProject => ({ id, name: id, bytes: 1, files: 1, modified: 0, created: 0, main: "main.ipynb",
  origin: null, published: null, snapshots: 0, received });
const app = (id: string, proj: string): PbqApp => ({ id, title: id, description: "", project: proj, notebook: "main.ipynb", published_at: null });
const share = (o: Partial<InboxShare> = {}): InboxShare => ({ id: "s1", owner: "ana", owner_display: "Ana", title: "Valuation", description: "",
  notebook: "main.ipynb", bytes: 10, version: 1, updated_at: null, added_at: null, fetched_version: null, project: null, installed_version: null,
  update: false, ...o });

ok("recipients: separators, @, repeats, own name and invalid words", () => {
  assert.deepEqual(parseRecipients("bia, @caio;duda  BIA ana", "Ana"), { names: ["bia", "caio", "duda"], bad: [] });
  assert.deepEqual(parseRecipients("ok.name a b@c  x".replace("b@c", "b/c"), ""), { names: ["ok.name"], bad: ["a", "b/c", "x"] });
  assert.deepEqual(parseRecipients("   ", "ana"), { names: [], bad: [] });
});

ok("inbox state: new, update, review, publish, ready", () => {
  assert.equal(inboxState(share(), [], []).kind, "new");
  assert.equal(inboxState(share({ project: "Gone" }), [], []).kind, "new"); // the received project was deleted
  assert.deepEqual(inboxState(share({ project: "P", update: true, installed_version: 1, version: 2 }), [project("P")], []),
                   { kind: "update", project: "P", from: 1 });
  assert.deepEqual(inboxState(share({ project: "P" }), [project("P", true)], []), { kind: "review", project: "P" });
  assert.deepEqual(inboxState(share({ project: "P" }), [project("P")], []), { kind: "publish", project: "P" });
  const a = app("valuation", "P");
  assert.deepEqual(inboxState(share({ project: "P" }), [project("P")], [app("other", "Q"), a]), { kind: "ready", project: "P", app: a });
});

ok("recipient text: not received, pending version, received", () => {
  const r = { username: "bia", display: "Bia", fetched_version: null, fetched_at: null };
  assert.equal(recipientText(r, 2, true), "@bia · ainda não recebeu");
  assert.equal(recipientText({ ...r, display: "Beatriz", fetched_version: 1 }, 2, false), "Beatriz (@bia) · v1, v2 pending");
  assert.equal(recipientText({ ...r, fetched_version: 2 }, 2, true), "@bia · v2 recebida");
});

console.log(`${n} passed`);
