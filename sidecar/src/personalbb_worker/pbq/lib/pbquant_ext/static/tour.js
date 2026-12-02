// A short in-page walkthrough: highlights one region at a time with a note beside it. Back / Next / Close, arrow keys,
// Escape closes; focus returns to where it was.
import { h, t, icon } from "./core.js";

let active = null;

/** steps: [{sel, title, text, before?}]; steps whose element is missing or hidden are skipped. */
export function startTour(steps) {
  if (active) active.close();
  const back = document.activeElement;
  const ring = h("div.tour-ring", { "aria-hidden": "true" });
  const shade = h("div.tour-shade", { "aria-hidden": "true" });
  const titleEl = h("h2.tour-title#tour-title");
  const textEl = h("p.tour-text");
  const count = h("span.tour-count");
  const prev = h("button.btn.sm", { type: "button" }, t("tour.back"));
  const next = h("button.btn.sm.primary", { type: "button" }, t("tour.next"));
  const pop = h("div.tour-pop", { role: "dialog", "aria-modal": "false", "aria-labelledby": "tour-title", tabindex: "-1" },
    h("div.tour-head", titleEl, h("button.ibtn.sm", { type: "button", "aria-label": t("tour.close"), title: t("tour.close"), on: { click: () => close() } }, icon("x"))),
    textEl, h("div.tour-foot", count, h("span.tb-spacer"), prev, next));
  document.body.append(shade, ring, pop);
  let i = -1;
  const visible = (el) => el && el.getClientRects().length > 0;

  function show(j, dir = 1) {
    while (j >= 0 && j < steps.length) {
      const s = steps[j];
      if (s.before) s.before();
      const el = document.querySelector(s.sel);
      if (visible(el)) { i = j; place(el, s); return; }
      j += dir;
    }
    if (dir > 0) close();
  }
  function place(el, s) {
    titleEl.textContent = s.title;
    textEl.textContent = s.text;
    count.textContent = t("tour.count", { i: i + 1, n: steps.length });
    prev.disabled = i === 0;
    next.textContent = i === steps.length - 1 ? t("tour.done") : t("tour.next");
    el.scrollIntoView({ block: "nearest" });
    const r = el.getBoundingClientRect();
    const pad = 3;
    Object.assign(ring.style, { top: r.top - pad + "px", left: r.left - pad + "px", width: r.width + pad * 2 + "px", height: r.height + pad * 2 + "px" });
    const pw = Math.min(340, innerWidth - 16);
    pop.style.width = pw + "px";
    const ph = pop.offsetHeight || 140;
    let top = r.bottom + 10, left = r.left;
    if (top + ph > innerHeight - 8) top = r.top - ph - 10;
    if (top < 8) { top = Math.min(innerHeight - ph - 8, Math.max(8, r.top + 10)); left = r.right + 12; }
    if (left + pw > innerWidth - 8) left = innerWidth - pw - 8;
    pop.style.top = Math.max(8, top) + "px";
    pop.style.left = Math.max(8, left) + "px";
    pop.focus();
  }
  function close() {
    if (!active) return;
    shade.remove(); ring.remove(); pop.remove();
    document.removeEventListener("keydown", keys, true);
    window.removeEventListener("resize", re);
    active = null;
    if (back && back.focus) back.focus();
  }
  function keys(e) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === "ArrowRight" && pop.contains(document.activeElement)) { e.preventDefault(); show(i + 1, 1); }
    else if (e.key === "ArrowLeft" && pop.contains(document.activeElement)) { e.preventDefault(); if (i > 0) show(i - 1, -1); }
  }
  const re = () => show(i, 1);
  prev.addEventListener("click", () => { if (i > 0) show(i - 1, -1); });
  next.addEventListener("click", () => show(i + 1, 1));
  shade.addEventListener("click", () => close());
  document.addEventListener("keydown", keys, true);
  window.addEventListener("resize", re);
  active = { close };
  show(0, 1);
}
