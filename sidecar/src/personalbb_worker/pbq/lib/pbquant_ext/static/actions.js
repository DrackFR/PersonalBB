// Project actions shared by the Management Center (mgmt.js) and the project window's "Project" menu (frames.js):
// create a snapshot, revert to one, publish as an app, export ("Send"). Each shows its dialog in the shell document,
// calls the API, shows a toast and resolves with the API result (or null when cancelled or failed).
import { h, icon, t, api, dialog, fieldRow, toast, trunc, fmtBytes, fmtWhen } from "./core.js";

/** Snapshots of a project, newest first. Throws ApiError. */
export async function listSnaps(id) {
  const r = await api("/pbquant/api/projects/snapshots?id=" + encodeURIComponent(id));
  return [...((r && r.snapshots) || [])].sort((a, b) => (b.at || 0) - (a.at || 0));
}

export async function snapshotDlg(p) {
  if (!p) return null;
  const inp = h("input.field.lg.wide", { type: "text", placeholder: t("dlg.snap_ph"), maxlength: "120", autocomplete: "off" });
  const r = await dialog({ title: t("dlg.snap_title", { name: p.name || p.id }), body: [h("p", t("dlg.snap_text")), fieldRow(t("dlg.snap_label"), inp)],
    actions: [{ label: t("act.snapshot"), kind: "primary", run: () => { const body = { id: p.id }; if (inp.value.trim()) body.label = inp.value.trim(); return api("/pbquant/api/projects/snapshot", { method: "POST", body }); } }] });
  if (!r) return null;
  toast(t("toast.snapshot", { label: (r.snapshot && (r.snapshot.label || r.snapshot.id)) || "" }));
  return r;
}

/** list: the project's snapshots when the caller already has them (any order); otherwise they are fetched. */
export async function revertDlg(p, { snapId, list } = {}) {
  if (!p) return null;
  if (!list) {
    try { list = await listSnaps(p.id); } catch (e) { toast(e.message, "err"); return null; }
  }
  if (!list.length) { toast(t("act.revert_none"), "err"); return null; }
  list = [...list].sort((a, b) => (b.at || 0) - (a.at || 0));
  let pick = snapId || list[0].id;
  const radios = h("div.radio-list", { role: "radiogroup", "aria-label": t("details.snapshots") }, list.map((s, i) => {
    const id = "snap-" + i;
    const rb = h("input.bb-radio", { type: "radio", name: "snap", id, value: s.id, checked: s.id === pick });
    rb.addEventListener("change", () => { if (rb.checked) pick = s.id; });
    return h("label.radio-row", { for: id }, rb, h("span.rr-label", trunc(s.label || s.id)), h("span.d-muted", fmtWhen(s.at) + " · " + fmtBytes(s.bytes)));
  }));
  const r = await dialog({ title: t("dlg.revert_title", { name: p.name || p.id }), wide: true, initial: "input:checked",
    body: [h("p", t("dlg.revert_text")), radios, h("p.hint", t("dlg.revert_hint"))],
    actions: [{ label: t("act.revert"), kind: "danger", run: () => api("/pbquant/api/projects/revert", { method: "POST", body: { id: p.id, snapshot: pick, confirm: true } }) }] });
  if (!r) return null;
  const saved = r.saved && (r.saved.label || r.saved.id);
  toast(saved ? t("toast.reverted_saved", { label: saved }) : t("toast.reverted"), "ok", 7000);
  return r;
}

/** app: the project's published app when there is one (then this republishes it). */
export async function publishDlg(p, app) {
  if (!p) return null;
  if (!app && !p.main) { toast(t("details.publish_needs_nb"), "err"); return null; }
  const title = h("input.field.lg.wide", { type: "text", value: (app && app.title) || p.name || p.id, maxlength: "120" });
  const desc = h("textarea.field.wide", { rows: "3", maxlength: "500" });
  desc.value = (app && app.description) || "";
  const r = await dialog({ title: app ? t("dlg.republish_title") : t("dlg.publish_title"), wide: true,
    body: [h("p", app ? t("dlg.republish_text") : t("dlg.publish_text", { nb: p.main || "—" })), fieldRow(t("dlg.app_title"), title), fieldRow(t("dlg.app_desc"), desc), h("p.hint", t("dlg.publish_hint"))],
    actions: [{ label: app ? t("act.republish") : t("act.publish"), kind: "primary", run: () => {
      if (!title.value.trim()) { title.focus(); throw new Error(t("dlg.app_title_empty")); }
      const body = { project: p.id, title: title.value.trim(), description: desc.value.trim() };
      if (app && app.notebook) body.notebook = app.notebook;
      return api("/pbquant/api/apps/publish", { method: "POST", body });
    } }] });
  if (!r) return null;
  toast(t("toast.published", { title: r.app.title }));
  return r;
}

/** Export the project to a .pbqz file and show where it is. btn (optional) shows a busy state meanwhile. */
export async function sendDlg(p, btn) {
  if (!p) return null;
  let res;
  if (btn) btn.classList.add("busy");
  try { res = await api("/pbquant/api/projects/export", { method: "POST", body: { id: p.id } }); }
  catch (e) { toast(e.message, "err", 8000); return null; }
  finally { if (btn) btn.classList.remove("busy"); }
  const path = h("input.field.lg.wide.mono", { type: "text", value: res.path || "", readonly: true, "aria-label": t("dlg.send_path") });
  const copyBtn = h("button.btn", { type: "button", on: { click: async () => {
    try { await navigator.clipboard.writeText(res.path || ""); toast(t("toast.copied")); } catch { path.select(); document.execCommand && document.execCommand("copy"); toast(t("toast.copied")); }
  } } }, icon("copy"), t("act.copy_path"));
  await dialog({ title: t("dlg.send_title", { name: p.name || p.id }), wide: true, cancel: t("act.close"), initial: "input",
    body: [h("p", t("dlg.send_text", { size: fmtBytes(res.bytes) })), h("div.frow-inline", path, copyBtn), h("p.hint", t("dlg.send_hint"))] });
  return res;
}
