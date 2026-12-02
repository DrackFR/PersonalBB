// Running-kernel counter for the top bar: a small pill with the number of running kernels (there is no kernel limit,
// so it shows the count alone) and a refresh glyph; the count opens a menu to shut one (or all) down.
// Uses Jupyter's own REST API on the same origin: GET /api/kernels, GET /api/sessions, DELETE /api/kernels/<id>.
import { h, icon, t, api, menuButton, confirmDlg, toast, fmtWhen, encPath } from "./core.js";

export async function listKernels() {
  const [kernels, sessions] = await Promise.all([api("/api/kernels"), api("/api/sessions").catch(() => [])]);
  const byKernel = new Map();
  for (const s of sessions || []) if (s && s.kernel) byKernel.set(s.kernel.id, s);
  return (kernels || []).map((k) => ({ ...k, session: byKernel.get(k.id) || null }));
}

const kLabel = (k) => (k.session && (k.session.path || k.session.name)) || k.name || k.id.slice(0, 8);
const stateText = (s) => t("kernel.state." + (["idle", "busy", "starting", "dead", "restarting"].includes(s) ? s : "other"));

export function kernelWidget() {
  let kernels = null, err = null, timer = null, busy = false;
  const count = h("span.kc-n", "–");
  const btn = h("button.kc", { type: "button", title: t("kernel.menu_title") }, count);
  const ref = h("button.kc-ref", { type: "button", title: t("kernel.refresh"), "aria-label": t("kernel.refresh") }, icon("refresh"));
  const wrap = h("div.kc-wrap", { "data-tour": "kernels" }, btn, ref);

  async function load() {
    if (busy) return;
    busy = true; ref.classList.add("busy");
    try { kernels = await listKernels(); err = null; }
    catch (e) { err = e; }
    finally { busy = false; ref.classList.remove("busy"); }
    paint();
  }
  function paint() {
    if (err) { count.textContent = "?"; btn.classList.add("warn"); btn.title = t("kernel.unknown") + " — " + err.message; btn.setAttribute("aria-label", btn.title); return; }
    btn.classList.remove("warn");
    const n = kernels ? kernels.length : 0;
    count.textContent = String(n);
    const label = n === 1 ? t("kernel.count_one") : t("kernel.count", { n });
    btn.title = label + " — " + t("kernel.menu_title");
    btn.setAttribute("aria-label", btn.title);
  }
  async function shutdown(list) {
    const ok = await confirmDlg({
      title: list.length === 1 ? t("kernel.shutdown_one_title") : t("kernel.shutdown_all_title"),
      text: list.length === 1 ? t("kernel.shutdown_one_text", { name: kLabel(list[0]) }) : t("kernel.shutdown_all_text", { n: list.length }),
      ok: t("kernel.shutdown"), kind: "danger",
    });
    if (!ok) return;
    let failed = 0;
    for (const k of list) {
      try { await api("/api/kernels/" + encPath(k.id), { method: "DELETE" }); } catch (e) { failed++; toast(e.message, "err"); }
    }
    if (!failed) toast(list.length === 1 ? t("kernel.stopped_one") : t("kernel.stopped", { n: list.length }));
    await load();
  }
  menuButton(btn, async () => {
    await load();
    if (err) return [{ label: err.message, disabled: true, icon: "warn" }, { sep: true }, { label: t("act.retry"), icon: "refresh", run: load }];
    if (!kernels.length) return [{ label: t("kernel.none"), disabled: true }];
    const items = [{ heading: t("kernel.running") }];
    for (const k of kernels) {
      items.push({
        label: kLabel(k), icon: "x", title: t("kernel.shutdown_hint"),
        hint: stateText(k.execution_state) + (k.last_activity ? " · " + fmtWhen(Date.parse(k.last_activity) / 1000) : ""),
        run: () => shutdown([k]),
      });
    }
    if (kernels.length > 1) items.push({ sep: true }, { label: t("kernel.shutdown_all"), icon: "trash", danger: true, run: () => shutdown(kernels) });
    return items;
  });
  ref.addEventListener("click", load);
  const vis = () => { if (document.visibilityState === "visible") load(); };
  document.addEventListener("visibilitychange", vis);
  load();
  timer = setInterval(() => { if (document.visibilityState === "visible") load(); }, 15000);
  return { el: wrap, reload: load, dispose: () => { clearInterval(timer); document.removeEventListener("visibilitychange", vis); } };
}
