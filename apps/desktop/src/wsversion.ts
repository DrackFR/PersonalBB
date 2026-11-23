import type { ViewDef } from './panels';

export const WORKSPACE_SCHEMA_VERSION = 2 as const;
export interface StorageLike { getItem(key: string): string | null; setItem(key: string, value: string): void }
export interface Workspace extends ViewDef { id: string; name?: string; version: number; schema_version: 2; updated_at: string; ws_id?: string }
export interface WorkspacePatch { base_version: number; ops: Record<string, unknown>[]; why?: string; sig?: string }
export interface PatchResult { ok: boolean; conflict: boolean; workspace?: Workspace; preview?: { op: string; summary_pt: string; summary_en: string; before?: unknown; after?: unknown }[]; inverse_patch?: WorkspacePatch; expected_version?: number; current_version?: number; message?: string }
export type PostFn = <T = any>(path: string, body: unknown) => Promise<T>;
export interface UndoEntry { id: string; name: string; beforeVersion: number; afterVersion: number; beforeSnapshot: Workspace; inversePatch: WorkspacePatch; at: string }
const KEY = 'pbb.views', BACKUP = 'pbb.views.backup.v1';
const undo: UndoEntry[] = [];
const store = (s?: StorageLike): StorageLike | undefined => { if (s) return s; try { return globalThis.localStorage; } catch { return undefined; } };
const parse = (s: string | null): Record<string, any> => { if (!s) return {}; const x = JSON.parse(s); if (!x || typeof x !== 'object' || Array.isArray(x)) throw new Error('Invalid workspace map'); return x; };
const normalize = (name: string, v: any): Workspace => ({ ...v, id: String(v.id ?? v.ws_id ?? name), version: Number.isInteger(v.version) && v.version >= 1 ? v.version : 1, schema_version: 2, updated_at: typeof v.updated_at === 'string' ? v.updated_at : new Date().toISOString(), panels: Array.isArray(v.panels) ? v.panels : [], layout: v.layout ?? 'auto' });
const backup = (s: StorageLike, raw: string | null) => { if (raw !== null && s.getItem(BACKUP) === null) s.setItem(BACKUP, raw); };
export function migrateViews(raw: unknown, storage?: StorageLike): Record<string, Workspace> {
  const input = typeof raw === 'string' ? parse(raw) : raw && typeof raw === 'object' && !Array.isArray(raw) ? raw as Record<string, any> : {};
  const out = Object.fromEntries(Object.entries(input).map(([name, v]) => [name, normalize(name, v && typeof v === 'object' ? v : {})]));
  const s = store(storage);
  if (s && JSON.stringify(input) !== JSON.stringify(out)) { const prior = s.getItem(KEY); backup(s, prior ?? JSON.stringify(input)); s.setItem(KEY, JSON.stringify(out)); }
  return out;
}
export function readBackupViews(storage?: StorageLike): Record<string, any> | null { const raw = store(storage)?.getItem(BACKUP); return raw == null ? null : parse(raw); }
export function restoreBackupViews(storage?: StorageLike): boolean { const s = store(storage); const raw = s?.getItem(BACKUP); if (!s || raw == null) return false; parse(raw); s.setItem(KEY, raw); return true; }
export function saveViewSafe(name: string, view: ViewDef & Partial<Workspace>, expectedVersion: number | null | undefined, storage?: StorageLike) {
  const s = store(storage); if (!s) throw new Error('Workspace storage unavailable');
  const raw = s.getItem(KEY), all = parse(raw), current = all[name];
  const currentVersion = current ? normalize(name, current).version : null;
  if (expectedVersion != null && currentVersion !== expectedVersion) return { ok: false as const, conflict: true as const, expectedVersion, currentVersion, currentView: current ?? null };
  const next = normalize(name, { ...view, id: current?.id ?? view.id ?? name, version: (currentVersion ?? 0) + 1, schema_version: 2, updated_at: new Date().toISOString() });
  backup(s, raw); all[name] = next; s.setItem(KEY, JSON.stringify(all));
  return { ok: true as const, conflict: false as const, version: next.version, view: next };
}
const send: PostFn = async <T>(path: string, body: unknown) => (await import('./api')).post<T>(path, body);
export function previewWorkspacePatch(workspace: Workspace, patch: WorkspacePatch, postFn: PostFn = send): Promise<PatchResult> { return postFn('/api/ai/workspace/preview', { workspace, patch }); }
export async function applyWorkspacePatch(workspace: Workspace, patch: WorkspacePatch, opts: { name?: string; storage?: StorageLike; postFn?: PostFn } = {}): Promise<PatchResult> {
  const name = opts.name ?? workspace.name ?? workspace.id;
  const s = store(opts.storage); if (!s) throw new Error('Workspace storage unavailable');
  const current = parse(s.getItem(KEY))[name];
  if (current && normalize(name, current).version !== workspace.version) return { ok: false, conflict: true, expected_version: workspace.version, current_version: normalize(name, current).version };
  if (patch.base_version !== workspace.version) return { ok: false, conflict: true, expected_version: patch.base_version, current_version: workspace.version };
  const result = await (opts.postFn ?? send)<PatchResult>('/api/ai/workspace/apply', { workspace, patch });
  if (!result.ok || !result.workspace || !result.inverse_patch) return result;
  let saved: { version: number; view: Workspace };
  if (current) {
    const checked = saveViewSafe(name, result.workspace, workspace.version, s);
    if (!checked.ok) return { ok: false, conflict: true, expected_version: workspace.version, current_version: checked.currentVersion ?? undefined };
    saved = checked;
  } else {
    const latestRaw = s.getItem(KEY), latest = parse(latestRaw);
    if (latest[name]) return { ok: false, conflict: true, expected_version: workspace.version, current_version: normalize(name, latest[name]).version };
    const view = normalize(name, { ...result.workspace, updated_at: new Date().toISOString() });
    backup(s, latestRaw); latest[name] = view; s.setItem(KEY, JSON.stringify(latest)); saved = { version: view.version, view };
  }
  result.workspace = saved.view;
  undo.push({ id: workspace.id, name, beforeVersion: workspace.version, afterVersion: saved.version, beforeSnapshot: structuredClone(workspace), inversePatch: result.inverse_patch, at: new Date().toISOString() });
  if (undo.length > 30) undo.shift();
  return result;
}
export const canUndoWorkspace = (name: string): boolean => undo.some(x => x.name === name);
export async function undoWorkspacePatch(name: string, currentWorkspace: Workspace, postFn: PostFn = send, storage?: StorageLike): Promise<PatchResult> {
  let index = undo.length - 1; while (index >= 0 && undo[index].name !== name) index--; if (index < 0) throw new Error('No workspace edit to undo');
  const entry = undo[index];
  if (currentWorkspace.version !== entry.afterVersion) return { ok: false, conflict: true, expected_version: entry.afterVersion, current_version: currentWorkspace.version };
  const s = store(storage); if (!s) throw new Error('Workspace storage unavailable');
  const current = parse(s.getItem(KEY))[name];
  if (!current || normalize(name, current).version !== entry.afterVersion) return { ok: false, conflict: true, expected_version: entry.afterVersion, current_version: current ? normalize(name, current).version : undefined };
  const result = await postFn<PatchResult>('/api/ai/workspace/apply', { workspace: currentWorkspace, patch: entry.inversePatch });
  if (!result.ok || !result.workspace) return result;
  const saved = saveViewSafe(name, { ...entry.beforeSnapshot, version: result.workspace.version }, entry.afterVersion, s);
  if (!saved.ok) return { ok: false, conflict: true, expected_version: entry.afterVersion, current_version: saved.currentVersion ?? undefined };
  result.workspace = saved.view; undo.splice(index, 1); return result;
}
