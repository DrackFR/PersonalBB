// Shared PBQuant apps (docs/pbquant-sharing.md): the pure part of the BQAP "Share" form and "Shared with you" list —
// recipient parsing (same rule as the worker and the accounts server) and the state of each received share.
import type { PbqApp, PbqProject } from "./pbq-core";

export interface ShareRecipient { username: string; display: string | null; fetched_version: number | null; fetched_at: string | null }
export interface MyShare {
  id: string; title: string; description: string; notebook: string; bytes: number; version: number;
  created_at: string | null; updated_at: string | null; recipients: ShareRecipient[]; app: string | null;
}
export interface InboxShare {
  id: string; owner: string; owner_display: string | null; title: string; description: string; notebook: string; bytes: number;
  version: number; updated_at: string | null; added_at: string | null; fetched_version: number | null;
  project: string | null; installed_version: number | null; update: boolean;
}
export interface ShareList { user: string; mine: MyShare[]; inbox: InboxShare[]; note: string }

const USER = /^[A-Za-z0-9._-]{3,32}$/;
export const MAX_RECIPIENTS = 50;

/** "bia, @caio  duda;bia" -> names (case-insensitive repeats and the user's own name dropped) and the invalid words. */
export function parseRecipients(text: string, me = ""): { names: string[]; bad: string[] } {
  const names: string[] = [], bad: string[] = [], seen = new Set<string>([me.toLowerCase()]);
  for (const raw of text.split(/[\s,;]+/)) {
    const w = raw.replace(/^@/, "");
    if (!w) continue;
    if (!USER.test(w)) { bad.push(raw); continue; }
    if (!seen.has(w.toLowerCase())) { seen.add(w.toLowerCase()); names.push(w); }
  }
  return { names, bad };
}

/** What a received share needs next on this computer:
 *  - new: never received (or its project was deleted) -> Receive
 *  - update: a newer version than the one installed -> Update
 *  - review: installed, waiting for acceptance (someone else's code) -> Review / Accept and publish
 *  - publish: accepted, not published yet -> Publish
 *  - ready: published -> Open / Pin (the app) */
export type InboxState =
  | { kind: "new" }
  | { kind: "update"; project: string; from: number | null }
  | { kind: "review"; project: string }
  | { kind: "publish"; project: string }
  | { kind: "ready"; project: string; app: PbqApp };

export function inboxState(s: InboxShare, projects: PbqProject[], apps: PbqApp[]): InboxState {
  const p = s.project ? projects.find((x) => x.id === s.project) : undefined;
  if (!p) return { kind: "new" };
  if (s.update) return { kind: "update", project: p.id, from: s.installed_version };
  if (p.received) return { kind: "review", project: p.id };
  const app = apps.find((a) => a.project === p.id);
  return app ? { kind: "ready", project: p.id, app } : { kind: "publish", project: p.id };
}

/** "bia (v2)", "caio (ainda não recebeu)", "duda (v1, há nova)" — `pt` picks the language. */
export function recipientText(r: ShareRecipient, version: number, pt: boolean): string {
  const who = r.display && r.display.toLowerCase() !== r.username.toLowerCase() ? `${r.display} (@${r.username})` : `@${r.username}`;
  if (r.fetched_version == null) return `${who} · ${pt ? "ainda não recebeu" : "not received yet"}`;
  if (r.fetched_version < version) return `${who} · v${r.fetched_version}, ${pt ? `v${version} pendente` : `v${version} pending`}`;
  return `${who} · v${r.fetched_version} ${pt ? "recebida" : "received"}`;
}
