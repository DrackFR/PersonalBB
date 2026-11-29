// SPLC 3D views (helper of splc.ts, registers nothing; loaded with three.js the first time NETWORK or SECTORS opens):
//   NETWORK  the company at the centre and its counterparties around it in a 3D force layout, sphere size by market cap,
//            colour by role; a click on a listed counterparty's sphere opens its card, "Expand" (or depth 2) pulls that
//            company's own chain into the graph; drag orbits, wheel zooms, right-drag pans, ANIMATE turns it slowly.
//   SECTORS  one translucent sphere per counterparty sector on orbits around the company, sized by its number of links,
//            the counterparties inside it as small spheres in their role colour; click a sector to fly into it.
import * as THREE from "three";
import { api } from "../api";
import { cssVar } from "../design/theme";
import { t } from "../format";
import { el } from "../ui";
import * as C from "./splc-core";
import { listRow, roleColor, roleName, roleVar, type Host } from "./splc-views";

interface Scene3 {
  renderer: any; scene: any; camera: any; canvas: HTMLCanvasElement; overlay: HTMLElement;
  orbit: { theta: number; phi: number; r: number; target: any; auto: boolean };
  frame: (fn: (dt: number) => void) => void;
  pick: (e: MouseEvent, objs: any[]) => any | null;
  project: (v: any) => { x: number; y: number; vis: boolean };
  dispose: () => void;
}

/** Renderer, camera, lights, orbit controls (drag / wheel / right-drag), resize and the frame loop. */
function scene3(root: HTMLElement): Scene3 {
  const canvas = document.createElement("canvas");
  canvas.className = "splc-gl";
  const overlay = el("div", { class: "splc-ov" });
  root.append(canvas, overlay);
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  const scene = new THREE.Scene();
  const bg = () => new THREE.Color(cssVar("--chart-bg", "#000000"));
  scene.background = bg();
  const camera = new THREE.PerspectiveCamera(50, 1, 1, 20000);
  scene.add(new THREE.AmbientLight(0xffffff, 0.75));
  const sun = new THREE.DirectionalLight(0xffffff, 1.1);
  sun.position.set(300, 500, 400);
  scene.add(sun);
  const orbit = { theta: 0.6, phi: 1.15, r: 520, target: new THREE.Vector3(), auto: false };
  const place = () => {
    const p = orbit.phi, th = orbit.theta;
    camera.position.set(orbit.target.x + orbit.r * Math.sin(p) * Math.sin(th), orbit.target.y + orbit.r * Math.cos(p), orbit.target.z + orbit.r * Math.sin(p) * Math.cos(th));
    camera.lookAt(orbit.target);
  };
  const size = () => {
    const r = root.getBoundingClientRect();
    const w = Math.max(200, r.width), hh = Math.max(200, r.height);
    renderer.setSize(w, hh, false);
    canvas.style.width = `${w}px`;
    canvas.style.height = `${hh}px`;
    camera.aspect = w / hh;
    camera.updateProjectionMatrix();
  };
  const ro = new ResizeObserver(size);
  ro.observe(root);
  size();
  let drag: { x: number; y: number; btn: number; th: number; ph: number; tg: any; moved: boolean } | null = null;
  canvas.addEventListener("contextmenu", (e) => { if (drag?.moved) e.preventDefault(); });
  canvas.addEventListener("pointerdown", (e) => {
    drag = { x: e.clientX, y: e.clientY, btn: e.shiftKey ? 2 : e.button, th: orbit.theta, ph: orbit.phi, tg: orbit.target.clone(), moved: false };
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) canvas.setPointerCapture(e.pointerId);
    drag.moved = true;
    if (drag.btn === 2) {
      const k = orbit.r / 600;
      const right = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0), up = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
      orbit.target.copy(drag.tg).addScaledVector(right, -dx * k).addScaledVector(up, dy * k);
    } else {
      orbit.theta = drag.th - dx * 0.006;
      orbit.phi = Math.min(Math.PI - 0.05, Math.max(0.05, drag.ph - dy * 0.006));
    }
  });
  const up = () => {
    if (drag?.moved) canvas.addEventListener("click", (e) => e.stopImmediatePropagation(), { capture: true, once: true });
    drag = null;
  };
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); orbit.r = Math.min(6000, Math.max(40, orbit.r * Math.exp(Math.sign(e.deltaY) * 0.12))); }, { passive: false });
  const fns: ((dt: number) => void)[] = [];
  let raf = 0, last = performance.now();
  const tick = (now: number) => {
    const dt = Math.min(0.1, (now - last) / 1000);
    last = now;
    if (orbit.auto && !drag) orbit.theta += dt * 0.12;
    place();
    for (const f of fns) f(dt);
    renderer.render(scene, camera);
    raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);
  const ray = new THREE.Raycaster();
  const pick = (e: MouseEvent, objs: any[]) => {
    const r = canvas.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
    const hit = ray.intersectObjects(objs, false)[0];
    return hit ? hit.object : null;
  };
  const project = (v: any) => {
    const p = v.clone().project(camera);
    const r = canvas.getBoundingClientRect();
    return { x: ((p.x + 1) / 2) * r.width, y: ((1 - p.y) / 2) * r.height, vis: p.z < 1 && p.z > -1 };
  };
  return {
    renderer, scene, camera, canvas, overlay, orbit, frame: (fn) => fns.push(fn), pick, project,
    dispose: () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      scene.traverse((o: any) => { o.geometry?.dispose?.(); (Array.isArray(o.material) ? o.material : [o.material]).forEach((m: any) => m?.dispose?.()); });
      renderer.dispose();
      canvas.remove();
      overlay.remove();
    },
  };
}

/** Floating labels over the canvas, kept on their 3D anchors each frame. */
function labels(s: Scene3) {
  const items: { el: HTMLElement; at: any; show: () => boolean }[] = [];
  s.frame(() => {
    for (const it of items) {
      const p = s.project(it.at);
      const on = p.vis && it.show();
      it.el.style.display = on ? "" : "none";
      if (on) it.el.style.transform = `translate(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px)`;
    }
  });
  return (text: string, at: any, cls: string, show: () => boolean = () => true) => {
    const e = el("div", { class: `splc-tag ${cls}` }, text);
    s.overlay.append(e);
    items.push({ el: e, at, show });
    return e;
  };
}

function toolbar(root: HTMLElement, ...kids: HTMLElement[]) {
  root.append(el("div", { class: "splc-3dbar" }, ...kids));
}

const btn = (label: string, run: (b: HTMLButtonElement) => void, on = false, title?: string) => {
  const b = el("button", { type: "button", class: `chip${on ? " on" : ""}`, title, "aria-pressed": String(on) }, label) as HTMLButtonElement;
  b.addEventListener("click", () => run(b));
  return b;
};

// ------------------------------------------------------------------ NETWORK

interface GNode { id: string; name: string; row: C.Row | null; role: C.Role | null; ticker: string | null; mcap: number | null; mesh: any; pos: any; depth: number; tag?: HTMLElement; expanded?: boolean }

export function network(h: Host): () => void {
  const root = el("div", { class: "splc-3d" });
  h.stage.append(root);
  const s = scene3(root);
  const tag = labels(s);
  const nodes: GNode[] = [];
  const byId = new Map<string, GNode>();
  const edges: { a: GNode; b: GNode; role: C.Role }[] = [];
  const meshes: any[] = [];
  const geo = new THREE.SphereGeometry(1, 24, 16);
  let showLabels: "top" | "all" | "none" = "top";
  const maxCap = Math.max(1, ...h.rows.map((r) => r.n.mcap_usd ?? 0));
  const radius = (n: GNode) => (n.depth === 0 ? 16 : 3 + 9 * Math.sqrt(Math.min(1, (n.mcap ?? maxCap * 0.004) / maxCap)));
  const add = (id: string, name: string, role: C.Role | null, row: C.Row | null, ticker: string | null, mcap: number | null, depth: number, near?: GNode) => {
    let n = byId.get(id);
    if (n) return n;
    const color = depth === 0 ? cssVar("--bb-amber", "#f29100") : role ? roleColor(role) : cssVar("--text-muted", "#888");
    const mat = new THREE.MeshStandardMaterial({ color: new THREE.Color(color), roughness: 0.45, metalness: 0.1, emissive: new THREE.Color(color), emissiveIntensity: 0.18,
                                                 transparent: !!row?.anonymous, opacity: row?.anonymous ? 0.45 : 1 });
    const mesh = new THREE.Mesh(geo, mat);
    n = { id, name, row, role, ticker, mcap, mesh, pos: mesh.position, depth };
    mesh.scale.setScalar(radius(n));
    if (near) mesh.position.copy(near.pos).add(new THREE.Vector3((Math.random() - 0.5) * 80, (Math.random() - 0.5) * 80, (Math.random() - 0.5) * 80));
    mesh.userData.node = n;
    s.scene.add(mesh);
    meshes.push(mesh);
    nodes.push(n);
    byId.set(id, n);
    const big = depth === 0 || (n.mcap ?? 0) >= maxCap * 0.05 || (row?.value_usd ?? 0) > 0;
    n.tag = tag(depth === 0 ? name : name.length > 24 ? name.slice(0, 23) + "…" : name, n.pos, depth === 0 ? "ctr" : "", () => showLabels === "all" || (showLabels === "top" && big) || n === hover);
    return n;
  };
  const center = add("__target", h.target.display ?? h.target.name, null, null, h.target.ticker, h.target.mcap_usd ?? null, 0);
  center.tag?.append(el("small", {}, h.target.mcap_usd ? ` · ${t("Valor de mercado", "Mkt cap")} ${C.usd(h.target.mcap_usd)}` : ""));
  for (const r of h.rows) {
    const n = add(r.node, r.n.name ?? r.node, r.role, r, r.n.ticker, r.n.mcap_usd, 1);
    edges.push({ a: center, b: n, role: r.role });
  }
  // lines: one buffer, rebuilt when the graph grows
  let lines: any = null;
  const rebuildLines = () => {
    if (lines) { s.scene.remove(lines); lines.geometry.dispose(); lines.material.dispose(); }
    const pos = new Float32Array(edges.length * 6), col = new Float32Array(edges.length * 6);
    edges.forEach((e, i) => {
      const c = new THREE.Color(roleColor(e.role));
      pos.set([e.a.pos.x, e.a.pos.y, e.a.pos.z, e.b.pos.x, e.b.pos.y, e.b.pos.z], i * 6);
      col.set([c.r, c.g, c.b, c.r, c.g, c.b], i * 6);
    });
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    g.setAttribute("color", new THREE.BufferAttribute(col, 3));
    lines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.5 }));
    s.scene.add(lines);
  };
  const layout = (iters: number) => {
    const idx = new Map(nodes.map((n, i) => [n, i]));
    const pos = C.forceLayout(nodes.length, edges.map((e) => [idx.get(e.a)!, idx.get(e.b)!, e.a.depth === 0 ? 150 : 90] as [number, number, number]), iters,
                              7 + nodes.length);
    // keep what was already placed where the reader saw it: blend the new solution in for nodes without a position
    nodes.forEach((n, i) => { if (n.depth === 0) n.pos.set(0, 0, 0); else if (!n.pos.lengthSq() || iters > 100) n.pos.set(pos[i][0], pos[i][1], pos[i][2]); });
    rebuildLines();
  };
  layout(260);
  const info = el("span", { class: "splc-3dinfo" });
  const count = () => { info.textContent = t(`${nodes.length} empresas · ${edges.length} relações`, `${nodes.length} companies · ${edges.length} relationships`); };
  count();
  // expanding a listed counterparty: its own chain (free layers; the worker builds it if needed)
  const expand = async (n: GNode, quiet = false) => {
    if (!n.ticker || n.expanded) return;
    n.expanded = true;
    n.tag?.classList.add("busy");
    try {
      let d: C.Payload | null = null;
      for (let i = 0; i < 30 && !d?.links; i++) {
        d = await api<C.Payload>(`/api/splc/${encodeURIComponent(C.uiSec(n.ticker) ?? n.ticker)}`, { signal: h.v.signal, timeoutMs: 60_000 });
        if (!d.links) await new Promise((r) => setTimeout(r, 2500));
      }
      const rows = d ? C.rowsOf(d).filter((r) => r.basis !== "peer").sort(C.byWeight).slice(0, 25) : [];
      for (const r of rows) {
        if (r.n.ticker && r.n.ticker === h.target.ticker) { edges.push({ a: n, b: center, role: r.role }); continue; }
        const m = add(r.node, r.n.name ?? r.node, r.role, null, r.n.ticker, r.n.mcap_usd, 2, n);
        edges.push({ a: n, b: m, role: r.role });
      }
      layout(80);
      count();
    } catch (e) {
      if (!quiet && (e as any)?.name !== "AbortError") n.expanded = false;
    } finally {
      n.tag?.classList.remove("busy");
    }
  };
  // hover, card, open
  let hover: GNode | null = null;
  s.canvas.addEventListener("mousemove", (e) => {
    const m = s.pick(e, meshes);
    const n: GNode | null = m?.userData.node ?? null;
    if (n !== hover) {
      hover = n;
      const sec = n?.ticker ? C.uiSec(n.ticker) : null;
      if (sec) s.canvas.setAttribute("data-sec", sec); else s.canvas.removeAttribute("data-sec");
      s.canvas.style.cursor = n ? "pointer" : "";
    }
    if (n && n.depth > 0) h.tip(e, h.all.filter((r) => r.node === n.id).length ? h.all.filter((r) => r.node === n.id) : null, n.name);
    else h.tip(null);
  });
  s.canvas.addEventListener("mouseleave", () => { hover = null; h.tip(null); });
  s.canvas.addEventListener("click", (e) => {
    const n: GNode | null = s.pick(e, meshes)?.userData.node ?? null;
    if (!n || n.depth === 0) return;
    const rows = h.all.filter((r) => r.node === n.id);
    const r = h.stage.getBoundingClientRect();
    if (rows.length) h.card(rows, { x: e.clientX - r.left, y: e.clientY - r.top });
    else if (n.ticker) void expand(n);
  });
  s.canvas.addEventListener("dblclick", (e) => {
    const n: GNode | null = s.pick(e, meshes)?.userData.node ?? null;
    if (n?.ticker && n.depth > 0) void expand(n);
  });
  const animate = btn("ANIMATE", (b) => { s.orbit.auto = !s.orbit.auto; b.classList.toggle("on", s.orbit.auto); b.setAttribute("aria-pressed", String(s.orbit.auto)); });
  const lbl = btn(t("RÓTULOS: PRINCIPAIS", "LABELS: TOP"), (b) => {
    showLabels = showLabels === "top" ? "all" : showLabels === "all" ? "none" : "top";
    b.textContent = { top: t("RÓTULOS: PRINCIPAIS", "LABELS: TOP"), all: t("RÓTULOS: TODOS", "LABELS: ALL"), none: t("RÓTULOS: NÃO", "LABELS: OFF") }[showLabels];
  });
  const depth2 = btn(t("PROFUNDIDADE 2", "DEPTH 2"), (b) => {
    b.disabled = true;
    const top = nodes.filter((n) => n.depth === 1 && n.ticker && !n.row?.anonymous && n.row?.basis !== "peer").sort((a, b2) => (b2.row?.value_usd ?? 0) - (a.row?.value_usd ?? 0) || (b2.mcap ?? 0) - (a.mcap ?? 0)).slice(0, 6);
    void Promise.all(top.map((n) => expand(n, true))).finally(() => { b.disabled = false; b.classList.add("on"); });
  }, false, t("Traz a cadeia própria das 6 maiores contrapartes listadas (camadas gratuitas, sem IA)", "Pulls in the own chain of the 6 largest listed counterparties (free layers, no AI)"));
  const reset = btn("RESET", () => { s.orbit.theta = 0.6; s.orbit.phi = 1.15; s.orbit.r = 520; s.orbit.target.set(0, 0, 0); });
  toolbar(root, animate, lbl, depth2, reset, info);
  root.append(el("div", { class: "splc-3dkeys" }, el("div", {}, el("b", {}, t("arrastar", "drag")), t(" girar", " orbit")), el("div", {}, el("b", {}, t("roda", "wheel")), " zoom"),
    el("div", {}, el("b", {}, t("botão direito", "right-drag")), t(" mover", " pan")), el("div", {}, el("b", {}, t("clique", "click")), t(" cartão", " card")),
    el("div", {}, el("b", {}, t("duplo clique", "double-click")), t(" expandir a cadeia", " expand its chain"))));
  h.hint(t("Tamanho = valor de mercado · cor = papel · duplo clique numa empresa listada traz a cadeia dela (camadas gratuitas, sem IA)",
           "Size = market cap · colour = role · double-click a listed company to pull in its own chain (free layers, no AI)"));
  return () => { s.dispose(); geo.dispose(); root.remove(); };
}

// ------------------------------------------------------------------ SECTORS

export function sectors(h: Host): () => void {
  const root = el("div", { class: "splc-3d" });
  h.stage.append(root);
  const s = scene3(root);
  s.orbit.phi = 1.05;
  s.orbit.r = 640;
  const tag = labels(s);
  const unknown = t("Não classificado", "Unclassified");
  const mix = C.sectorMix(h.rows, unknown);
  const maxN = Math.max(1, ...mix.map((m) => m.n));
  const ctr = new THREE.Mesh(new THREE.SphereGeometry(10, 32, 20), new THREE.MeshStandardMaterial({ color: new THREE.Color(cssVar("--bb-amber", "#f29100")), emissive: new THREE.Color(cssVar("--bb-amber", "#f29100")), emissiveIntensity: 0.4 }));
  s.scene.add(ctr);
  tag(h.target.display ?? h.target.name, ctr.position, "ctr");
  const ringColor = new THREE.Color(cssVar("--border-strong", "#555555"));
  const systems: { m: C.Mix; group: any; shell: any; r: number; orbit: number; angle: number; speed: number; members: any[] }[] = [];
  const memberGeo = new THREE.SphereGeometry(1, 16, 12);
  let seed = 11;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  mix.forEach((m, i) => {
    const orbitR = 120 + i * 70;
    const ring = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(Array.from({ length: 128 }, (_, k) => new THREE.Vector3(orbitR * Math.cos((k / 128) * Math.PI * 2), 0, orbitR * Math.sin((k / 128) * Math.PI * 2)))),
      new THREE.LineBasicMaterial({ color: ringColor, transparent: true, opacity: 0.35 }));
    s.scene.add(ring);
    const r = 14 + 46 * Math.sqrt(m.n / maxN);
    const top = C.roleShares(m)[0]?.[0] ?? "customer";
    const shell = new THREE.Mesh(new THREE.SphereGeometry(r, 32, 20), new THREE.MeshStandardMaterial({ color: new THREE.Color(roleColor(top)), transparent: true, opacity: 0.16, depthWrite: false, roughness: 0.2 }));
    const group = new THREE.Group();
    group.add(shell);
    shell.userData.sector = m;
    const members: any[] = [];
    for (const row of m.rows) {
      const mat = new THREE.MeshStandardMaterial({ color: new THREE.Color(roleColor(row.role)), emissive: new THREE.Color(roleColor(row.role)), emissiveIntensity: 0.25 });
      const ms = new THREE.Mesh(memberGeo, mat);
      const u = rnd() * Math.PI * 2, v = Math.acos(2 * rnd() - 1), rr = r * 0.72 * Math.cbrt(rnd());
      ms.position.set(rr * Math.sin(v) * Math.cos(u), rr * Math.cos(v), rr * Math.sin(v) * Math.sin(u));
      ms.scale.setScalar(2 + 3 * Math.sqrt(Math.min(1, (row.n.mcap_usd ?? 0) / Math.max(1, h.target.mcap_usd ?? 1))));
      ms.userData.row = row;
      group.add(ms);
      members.push(ms);
    }
    s.scene.add(group);
    const angle = rnd() * Math.PI * 2;
    systems.push({ m, group, shell, r, orbit: orbitR, angle, speed: 0.05 + 0.25 / (1 + i), members });
    tag(`${m.label} · ${m.n}`, group.position, "sector");
  });
  let spin = true;
  let focus: (typeof systems)[number] | null = null;
  s.frame((dt) => {
    for (const sy of systems) {
      if (spin) sy.angle += dt * sy.speed * 0.4;
      sy.group.position.set(sy.orbit * Math.cos(sy.angle), 0, sy.orbit * Math.sin(sy.angle));
    }
    if (focus) {
      s.orbit.target.lerp(focus.group.position, 0.12);
      s.orbit.r += (focus.r * 3.2 - s.orbit.r) * 0.1;
    }
  });
  // legend on the left: sectors with counts; the focused one lists its companies
  const legend = el("div", { class: "splc-legend3" });
  const paintLegend = () => {
    if (focus) {
      const f = focus;
      legend.replaceChildren(el("div", { class: "sect" }, `${f.m.label} · ${f.m.n}`),
        ...f.m.rows.slice().sort(C.byWeight).map((r) => listRow(h, r)),
        el("button", { type: "button", class: "btn sm", onclick: () => rise() }, t("‹ Voltar (Esc)", "‹ Back (Esc)")));
      return;
    }
    legend.replaceChildren(...mix.map((m) => {
      const e = el("div", { class: "splc-li", onclick: () => dive(systems.find((x) => x.m === m)!) },
        el("span", { class: "splc-sw" }, ...C.roleShares(m).map(([r, sh]) => el("i", { style: { background: roleVar(r), width: `${Math.max(2, sh * 24)}px` } }))),
        el("span", { class: "nm" }, m.label), el("span", { class: "n" }, String(m.n)));
      return e;
    }));
  };
  const dive = (sy: (typeof systems)[number]) => { focus = sy; spin = false; spinBtn.classList.remove("on"); paintLegend(); };
  const rise = () => { focus = null; s.orbit.target.set(0, 0, 0); s.orbit.r = 640; paintLegend(); };
  const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && focus && root.isConnected) { e.preventDefault(); rise(); } };
  window.addEventListener("keydown", onKey);
  paintLegend();
  root.append(legend);
  const all = () => systems.flatMap((sy) => [...sy.members, sy.shell]);
  s.canvas.addEventListener("mousemove", (e) => {
    const o = s.pick(e, all());
    const row: C.Row | undefined = o?.userData.row, m: C.Mix | undefined = o?.userData.sector;
    const sec = row?.n.ticker ? C.uiSec(row.n.ticker) : null;
    if (sec) s.canvas.setAttribute("data-sec", sec); else s.canvas.removeAttribute("data-sec");
    s.canvas.style.cursor = o ? "pointer" : "";
    if (row) h.tip(e, h.all.filter((x) => x.node === row.node));
    else if (m) h.tip(e, m.rows, `${m.label} · ${m.n} · ${C.ROLES.filter((r) => m.roles[r]).map((r) => `${roleName(r, true)} ${m.roles[r]}`).join(", ")}`);
    else h.tip(null);
  });
  s.canvas.addEventListener("click", (e) => {
    const o = s.pick(e, all());
    if (o?.userData.row) {
      const r = h.stage.getBoundingClientRect();
      h.card(h.all.filter((x) => x.node === o.userData.row.node), { x: e.clientX - r.left, y: e.clientY - r.top });
    } else if (o?.userData.sector) dive(systems.find((x) => x.m === o.userData.sector)!);
  });
  s.canvas.addEventListener("dblclick", (e) => { const o = s.pick(e, all()); if (o?.userData.row) h.open(o.userData.row); });
  const spinBtn = btn(t("ÓRBITA", "ORBIT"), (b) => { spin = !spin; b.classList.toggle("on", spin); }, true);
  toolbar(root, spinBtn, btn("RESET", () => { rise(); s.orbit.theta = 0.6; s.orbit.phi = 1.05; }));
  h.hint(t("arraste para girar · roda para zoom · clique num setor para entrar · duplo clique numa empresa abre a cadeia dela · Esc sobe",
           "drag to orbit · scroll to zoom · click a sector to enter it · double-click a company to open its chain · Esc rises"));
  return () => { window.removeEventListener("keydown", onKey); s.dispose(); memberGeo.dispose(); root.remove(); };
}
