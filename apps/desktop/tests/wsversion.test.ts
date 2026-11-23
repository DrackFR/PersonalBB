import assert from 'node:assert/strict';
import { migrateViews, readBackupViews, restoreBackupViews, saveViewSafe, applyWorkspacePatch, undoWorkspacePatch, canUndoWorkspace, type StorageLike, type Workspace, type PostFn } from '../src/wsversion.ts';
class Memory implements StorageLike { data = new Map<string,string>(); getItem(k: string) { return this.data.get(k) ?? null; } setItem(k: string,v: string) { this.data.set(k,v); } }
const storage = new Memory();
const legacy = { Main: { layout: 'auto', panels: [] } };
storage.setItem('pbb.views', JSON.stringify(legacy));
const migrated = migrateViews(legacy, storage);
assert.equal(migrated.Main.version, 1); assert.equal(migrated.Main.schema_version, 2); assert.deepEqual(readBackupViews(storage), legacy);
const saved = saveViewSafe('Main', migrated.Main, 1, storage); assert.equal(saved.ok, true);
const conflict = saveViewSafe('Main', migrated.Main, 1, storage); assert.equal(conflict.conflict, true); assert.equal(JSON.parse(storage.getItem('pbb.views')!).Main.version, 2);
let ws = JSON.parse(storage.getItem('pbb.views')!).Main as Workspace;
const post: PostFn = async <T>(_path: string, body: any) => ({ ok: true, conflict: false, workspace: { ...body.workspace, layout: '2x2', version: body.workspace.version + 1 }, inverse_patch: { base_version: body.workspace.version + 1, ops: [{ op: 'set_layout', layout: 'auto' }] }, preview: [] }) as T;
const result = await applyWorkspacePatch(ws, { base_version: 2, ops: [{ op: 'set_layout', layout: '2x2' }] }, { name: 'Main', storage, postFn: post });
assert.equal(result.workspace?.version, 3); assert.equal(canUndoWorkspace('Main'), true); ws = result.workspace!;
const undone = await undoWorkspacePatch('Main', ws, post, storage); assert.equal(undone.workspace?.version, 4); assert.equal(undone.workspace?.layout, 'auto'); assert.equal(canUndoWorkspace('Main'), false);
assert.equal(restoreBackupViews(storage), true); assert.deepEqual(JSON.parse(storage.getItem('pbb.views')!), legacy);
console.log('wsversion tests passed');
