import './wspatch.css';
import { traceEvent } from './aitrace';
import { t } from './format';
import { el } from './ui';
import { applyWorkspacePatch, canUndoWorkspace, previewWorkspacePatch, undoWorkspacePatch, type Workspace, type WorkspacePatch, type PatchResult, type StorageLike, type PostFn } from './wsversion';

export interface WorkspacePatchCardOptions {
  name: string; workspace: Workspace; patch: WorkspacePatch; preview: PatchResult;
  onApplied: (workspace: Workspace) => void; reload: () => Promise<Workspace>;
  storage?: StorageLike; postFn?: PostFn; create?: boolean;
}
export function workspacePatchCard(opts: WorkspacePatchCardOptions): HTMLElement {
  let workspace = opts.workspace, patch = opts.patch, preview = opts.preview;
  const root = el('section', { class: 'card wspatch' });
  const conflict = () => { traceEvent({ phase: opts.create ? 'workspace_create' : 'workspace_edit', flow: 'workspace_patch', meta: { conflict: true } }); banner.hidden = false; };
  const banner = el('div', { class: 'note wspatch-conflict', hidden: true },
    t('Conflito: o workspace mudou em outra janela', 'Conflict: workspace changed elsewhere'),
    el('button', { class: 'btn sm', onclick: async () => { try { workspace = await opts.reload(); patch = { ...patch, base_version: workspace.version }; preview = await previewWorkspacePatch(workspace, patch, opts.postFn); banner.hidden = !preview.conflict; paint(); } catch (e) { error.textContent = String(e); } } }, t('Recarregar e pré-visualizar', 'Reload & Re-preview')));
  const error = el('div', { class: 'down' });
  const content = el('div', {});
  const paint = () => {
    const entries = preview.preview ?? [];
    const apply = el('button', { class: 'btn sm primary', onclick: async () => {
      (apply as HTMLButtonElement).disabled = true; error.textContent = '';
      try { const result = await applyWorkspacePatch(workspace, patch, { name: opts.name, storage: opts.storage, postFn: opts.postFn });
        if (result.conflict) return conflict();
        if (!result.ok || !result.workspace) throw new Error(result.message ?? 'Apply failed');
        workspace = result.workspace; opts.onApplied(workspace);
        traceEvent({ phase: opts.create ? 'workspace_create' : 'workspace_edit', flow: 'workspace_patch', meta: { op_count: patch.ops.length, workspace_version: workspace.version, panel_count: workspace.panels.length } });
        preview = { ...result, preview: [] }; paint();
      } catch (e) { error.textContent = String(e); } finally { (apply as HTMLButtonElement).disabled = false; }
    } }, t('Aplicar', 'Apply')) as HTMLButtonElement;
    apply.disabled = !preview.ok || !entries.length;
    const undo = canUndoWorkspace(opts.name) ? el('button', { class: 'btn sm', onclick: async () => {
      try { const result = await undoWorkspacePatch(opts.name, workspace, opts.postFn, opts.storage); if (result.conflict) return conflict(); if (!result.ok || !result.workspace) throw new Error(result.message ?? 'Undo failed'); workspace = result.workspace; opts.onApplied(workspace); traceEvent({ phase: 'workspace_undo', flow: 'workspace_patch' }); paint(); } catch (e) { error.textContent = String(e); }
    } }, t('Desfazer', 'Undo')) : null;
    content.replaceChildren(el('div', { class: 'card-h' }, el('b', {}, t('Alterações no workspace', 'Workspace changes')), el('span', { class: 'badge' }, `v${patch.base_version}`)),
      el('ul', { class: 'wspatch-list' }, ...entries.map(x => el('li', {}, t(x.summary_pt, x.summary_en)))),
      el('div', { class: 'wspatch-actions' }, apply, undo));
  };
  root.append(banner, error, content); paint(); if (preview.conflict) conflict(); return root;
}
