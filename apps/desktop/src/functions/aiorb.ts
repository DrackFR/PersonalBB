// Agent-state orb: a small dot figure that shows what the assistant is doing (ASK's live answer pill, its composer
// mascot's companion, the consent card). Plain canvas, no library: every state is a few lines of geometry below.
//
// Screens speak in states ("tool-call", "streaming"…); only VISUALS knows the drawings, their pace and their tint.
// Tints are design tokens (never a hex here): primary = --text-primary (white in dark, ink in light), muted =
// --text-muted, attention = --warn, critical = --down; re-read when the theme changes.
// Resting states (idle, listening, waiting-approval, done) move for SETTLE_MS after they start and then hold still
// (WCAG 2.2.2); `prefers-reduced-motion` gets one still frame; an orb off screen or out of the DOM costs nothing.
// One shared requestAnimationFrame loop drives every orb at ~30 fps.
import { onThemeChange } from "../design/theme";

export const ORB_STATES = ["idle", "listening", "thinking", "reasoning", "tool-call", "tool-result", "streaming",
  "waiting-approval", "error", "done"] as const;
export type OrbState = (typeof ORB_STATES)[number];
export type OrbTone = "muted" | "primary" | "attention" | "critical";

type Shape = "breathing" | "listening" | "working" | "solving" | "searching" | "connecting" | "composing" | "shaping";
interface Visual { shape: Shape; tone: OrbTone; speed: number; paused: boolean; settles: boolean; dots?: boolean }

const CALM = 0.6;
const VISUALS: Record<OrbState, Visual> = {
  idle: { shape: "breathing", tone: "muted", speed: CALM, paused: false, settles: true },
  listening: { shape: "listening", tone: "primary", speed: 1, paused: false, settles: true },
  thinking: { shape: "working", tone: "primary", speed: 1, paused: false, settles: false },
  reasoning: { shape: "solving", tone: "primary", speed: 1, paused: false, settles: false },
  "tool-call": { shape: "searching", tone: "primary", speed: 1, paused: false, settles: false },
  "tool-result": { shape: "connecting", tone: "primary", speed: 1, paused: false, settles: false },
  streaming: { shape: "composing", tone: "primary", speed: 1, paused: false, settles: false },
  "waiting-approval": { shape: "shaping", tone: "attention", speed: 0.8, paused: false, settles: true },
  error: { shape: "breathing", tone: "critical", speed: 1, paused: true, settles: false, dots: true },
  done: { shape: "breathing", tone: "primary", speed: CALM, paused: false, settles: true },
};

const TONE_TOKEN: Record<OrbTone, string> = { muted: "--text-muted", primary: "--text-primary", attention: "--warn", critical: "--down" };

/** Accessible sentence per state (pt, en). */
export const ORB_LABELS: Record<OrbState, [string, string]> = {
  idle: ["Assistente pronto", "Assistant is ready"],
  listening: ["Assistente ouvindo", "Assistant is listening"],
  thinking: ["Assistente pensando", "Assistant is thinking"],
  reasoning: ["Assistente raciocinando", "Assistant is reasoning"],
  "tool-call": ["Assistente consultando dados", "Assistant is using a tool"],
  "tool-result": ["Assistente lendo os resultados", "Assistant is reading tool results"],
  streaming: ["Assistente escrevendo a resposta", "Assistant is writing the answer"],
  "waiting-approval": ["Assistente aguardando sua resposta", "Assistant is waiting for your answer"],
  error: ["O assistente encontrou um erro", "Assistant ran into an error"],
  done: ["Assistente terminou", "Assistant has finished"],
};

const SETTLE_MS = 5000;
const FADE_MS = 220;
const FRAME_MS = 33;

// ------------------------------------------------------------------ geometry helpers

const TAU = Math.PI * 2;
/** Deterministic pseudo-random in [0, 1) (the drawings must not jump between frames). */
const rnd = (i: number) => { const x = Math.sin(i * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };

interface P3 { x: number; y: number; z: number }
/** Unit sphere as latitude rings (rings × dots per ring at the equator, fewer near the poles). */
function latLong(rings: number, perEq: number): P3[] {
  const out: P3[] = [];
  for (let i = 1; i < rings; i++) {
    const lat = -Math.PI / 2 + (i / rings) * Math.PI;
    const r = Math.cos(lat);
    const n = Math.max(4, Math.round(perEq * r));
    for (let j = 0; j < n; j++) {
      const lon = (j / n) * TAU + (i % 2) * (Math.PI / n);
      out.push({ x: r * Math.cos(lon), y: Math.sin(lat), z: r * Math.sin(lon) });
    }
  }
  return out;
}
/** Even spread of n points on the unit sphere. */
function fibonacci(n: number): P3[] {
  const out: P3[] = [];
  const g = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < n; i++) {
    const y = 1 - (i / (n - 1)) * 2;
    const r = Math.sqrt(1 - y * y);
    out.push({ x: Math.cos(g * i) * r, y, z: Math.sin(g * i) * r });
  }
  return out;
}
/** Rotate around Y by a, then tilt around X by b. */
function rot(p: P3, a: number, b: number): P3 {
  const ca = Math.cos(a), sa = Math.sin(a);
  const x = p.x * ca + p.z * sa, z1 = -p.x * sa + p.z * ca;
  const cb = Math.cos(b), sb = Math.sin(b);
  return { x, y: p.y * cb - z1 * sb, z: p.y * sb + z1 * cb };
}

const SPHERE_LL = latLong(11, 22);
const SPHERE_FIB = fibonacci(70);
const SWARM = Array.from({ length: 34 }, (_, i) => ({
  r: 0.25 + 0.7 * Math.sqrt(rnd(i)), a: rnd(i + 50) * TAU, b: rnd(i + 90) * TAU, w: 0.35 + rnd(i + 130) * 0.9, s: 0.6 + rnd(i + 170) * 1.1,
}));

interface Pen { ctx: CanvasRenderingContext2D; c: number; R: number; dot: number; color: string }
function dotAt(p: Pen, x: number, y: number, r: number, alpha: number) {
  if (alpha <= 0.01 || r <= 0) return;
  p.ctx.globalAlpha = Math.min(1, alpha) * baseAlpha;
  p.ctx.beginPath();
  p.ctx.arc(p.c + x, p.c + y, r, 0, TAU);
  p.ctx.fill();
}
function lineAt(p: Pen, x1: number, y1: number, x2: number, y2: number, w: number, alpha: number) {
  if (alpha <= 0.01) return;
  p.ctx.globalAlpha = Math.min(1, alpha) * baseAlpha;
  p.ctx.lineWidth = w;
  p.ctx.beginPath();
  p.ctx.moveTo(p.c + x1, p.c + y1);
  p.ctx.lineTo(p.c + x2, p.c + y2);
  p.ctx.stroke();
}
let baseAlpha = 1;
/** Depth (−1 back … 1 front) to opacity. */
const depth = (z: number) => 0.18 + 0.82 * ((z + 1) / 2) ** 1.4;

// ------------------------------------------------------------------ the drawings (t in seconds, already × speed)

const DRAW: Record<Shape, (p: Pen, t: number, v: Visual) => void> = {
  /** A soft wobbling ring of short radial dashes (dots when `v.dots`). */
  breathing(p, t, v) {
    const n = v.dots ? 46 : 54;
    const breathe = 1 + 0.035 * Math.sin(t * 1.6);
    for (let i = 0; i < n; i++) {
      const th = (i / n) * TAU;
      const wob = 1 + 0.07 * Math.sin(3 * th + t * 0.9) + 0.045 * Math.sin(5 * th - t * 1.3) + 0.025 * Math.sin(2 * th + t * 0.4);
      const r = p.R * 0.74 * wob * breathe;
      const cx = Math.cos(th), sy = Math.sin(th);
      if (v.dots) dotAt(p, cx * r, sy * r, p.dot * 0.95, 0.95);
      else {
        const len = p.R * (0.09 + 0.04 * Math.sin(th * 4 + t * 2));
        lineAt(p, cx * (r - len / 2), sy * (r - len / 2), cx * (r + len / 2), sy * (r + len / 2), p.dot * 0.9, 0.55 + 0.45 * ((Math.sin(th - t) + 1) / 2));
      }
    }
  },
  /** A dotted globe turning slowly, gently swelling as if it heard something. */
  listening(p, t) {
    const a = t * 0.55, s = p.R * 0.8 * (1 + 0.03 * Math.sin(t * 2.4));
    for (const q of SPHERE_LL) {
      const r = rot(q, a, -0.35);
      dotAt(p, r.x * s, r.y * s, p.dot * (0.55 + 0.35 * (r.z + 1) / 2), depth(r.z));
    }
  },
  /** A loose swarm: few dots drifting on their own orbits, twinkling. */
  working(p, t) {
    for (let i = 0; i < SWARM.length; i++) {
      const d = SWARM[i];
      const q = rot({ x: d.r * Math.cos(d.a + t * d.w), y: d.r * Math.sin(d.b + t * d.w * 0.7) * 0.9, z: d.r * Math.sin(d.a + t * d.w) }, t * 0.3, 0.2);
      const tw = 0.5 + 0.5 * Math.sin(t * d.s * 3 + i);
      dotAt(p, q.x * p.R * 0.82, q.y * p.R * 0.82, p.dot * (0.6 + 0.9 * tw * ((q.z + 1) / 2)), 0.25 + 0.75 * tw * depth(q.z));
    }
  },
  /** The globe with a bright band sweeping across it: dots near the band grow. */
  solving(p, t) {
    const a = t * 0.7, s = p.R * 0.8;
    const band = Math.sin(t * 1.3) * 0.9;
    for (const q of SPHERE_LL) {
      const r = rot(q, a, -0.45);
      const hit = Math.exp(-((q.y - band) ** 2) / 0.03) * (r.z > -0.2 ? 1 : 0.3);
      dotAt(p, r.x * s, r.y * s, p.dot * (0.5 + 0.3 * (r.z + 1) / 2 + 1.1 * hit), depth(r.z) * 0.8 + 0.5 * hit);
    }
  },
  /** Meridians of short vertical dashes turning fast, like a scanner. */
  searching(p, t) {
    const m = 18, k = 9, s = p.R * 0.8, a = t * 1.25;
    for (let i = 0; i < m; i++) {
      const lon = (i / m) * TAU + a;
      for (let j = 1; j < k; j++) {
        const lat = -Math.PI / 2 + (j / k) * Math.PI;
        const r = rot({ x: Math.cos(lat) * Math.cos(lon), y: Math.sin(lat), z: Math.cos(lat) * Math.sin(lon) }, 0, -0.25);
        const h = p.R * 0.075 * (0.6 + 0.4 * Math.cos(lat));
        lineAt(p, r.x * s, r.y * s - h, r.x * s, r.y * s + h, p.dot * 0.85, depth(r.z));
      }
    }
  },
  /** Nodes on a turning sphere joined to their near neighbours; a few hubs pulse. */
  connecting(p, t) {
    const s = p.R * 0.82, a = t * 0.45;
    const pts = SPHERE_FIB.map((q) => rot(q, a, 0.35));
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        const d = (pts[i].x - pts[j].x) ** 2 + (pts[i].y - pts[j].y) ** 2 + (pts[i].z - pts[j].z) ** 2;
        if (d > 0.13) continue;
        const z = (pts[i].z + pts[j].z) / 2;
        lineAt(p, pts[i].x * s, pts[i].y * s, pts[j].x * s, pts[j].y * s, p.dot * 0.35, depth(z) * 0.45 * (1 - d / 0.13));
      }
    }
    pts.forEach((r, i) => {
      const hub = i % 9 === 0 ? 0.6 + 0.6 * (0.5 + 0.5 * Math.sin(t * 3 + i)) : 0;
      dotAt(p, r.x * s, r.y * s, p.dot * (0.55 + hub), depth(r.z) + hub * 0.3);
    });
  },
  /** A tilted band of vertical dashes turning around, like lines of text being laid down. */
  composing(p, t) {
    const n = 46, s = p.R * 0.78, a = t * 0.9;
    for (let i = 0; i < n; i++) {
      const th = (i / n) * TAU + a;
      const h = 0.18 + 0.12 * (0.5 + 0.5 * Math.sin(i * 1.7 + t * 4));
      const top = rot({ x: Math.cos(th), y: -h, z: Math.sin(th) }, 0, -0.42);
      const bot = rot({ x: Math.cos(th), y: h, z: Math.sin(th) }, 0, -0.42);
      lineAt(p, top.x * s, top.y * s, bot.x * s, bot.y * s, p.dot * 0.8, depth((top.z + bot.z) / 2));
    }
  },
  /** Dots on a rounded triangle that softly breathes towards a circle: waiting for you. */
  shaping(p, t) {
    const n = 39, k = 0.5 + 0.5 * Math.sin(t * 1.4);
    const blend = 0.18 + 0.22 * k;
    for (let i = 0; i < n; i++) {
      const th = (i / n) * TAU - Math.PI / 2;
      // polar form of a regular triangle, blended with a circle
      const seg = TAU / 3;
      const local = ((th + Math.PI / 2) % seg + seg) % seg - seg / 2;
      const tri = Math.cos(Math.PI / 3) / Math.cos(local);
      const r = p.R * 0.78 * ((1 - blend) * tri + blend);
      dotAt(p, Math.cos(th) * r, Math.sin(th) * r + p.R * 0.08, p.dot * 0.95, 0.95);
    }
  },
};

// ------------------------------------------------------------------ the element

export interface OrbOptions {
  /** Drawing size in CSS px (default 32). The box itself is CSS: `.ai-orb { --orb: 24px }` (the canvas scales to it,
   *  so one orb can be shown larger while live and smaller once done). */
  size?: number;
  /** Accessible name; default: the state's sentence. */
  label?: (state: OrbState) => string;
  /** Hide from assistive technology when nearby text says the same. */
  decorative?: boolean;
  /** Draw one still frame (finished answers in the history). */
  still?: boolean;
  /** Dot radius multiplier (small orbs read better with bigger dots). */
  dot?: number;
  className?: string;
}

export interface Orb {
  el: HTMLElement;
  readonly state: OrbState;
  /** Change state (crossfades); `tone` replaces the state's tint (e.g. "attention" for a done answer with failures). */
  set(state: OrbState, tone?: OrbTone): void;
  /** Draw still frames only from now on. */
  hold(): void;
  destroy(): void;
}

const live = new Set<OrbImpl>();
let raf = 0;
let lastFrame = 0;
let reduced = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
let themeHooked = false;

function hookGlobals() {
  if (themeHooked) return;
  themeHooked = true;
  onThemeChange(() => { for (const o of live) o.recolor(); });
  if (typeof matchMedia === "function") {
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { for (const o of live) o.recolor(); });
    matchMedia("(prefers-reduced-motion: reduce)").addEventListener("change", (e) => { reduced = e.matches; for (const o of live) o.kick(); });
  }
}

function loop(now: number) {
  raf = 0;
  let again = false;
  if (now - lastFrame >= FRAME_MS - 2) {
    lastFrame = now;
    for (const o of live) if (o.frame(now)) again = true;
  } else again = [...live].some((o) => o.animating(now));
  if (again) raf = requestAnimationFrame(loop);
}
const wake = () => { if (!raf) raf = requestAnimationFrame(loop); };

class OrbImpl implements Orb {
  el: HTMLElement;
  state: OrbState;
  private tone: OrbTone | undefined;
  private prev: { state: OrbState; color: string; tone?: OrbTone; t: number } | null = null;
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D | null;
  private size: number;
  private dotK: number;
  private colors = new Map<OrbTone, string>();
  private since = performance.now();
  private changedAt = 0;
  private visible = false;
  private io: IntersectionObserver | null = null;
  private frozenAt: number | null = null;
  private dirty = true;

  constructor(state: OrbState, private opts: OrbOptions) {
    this.state = state;
    this.size = opts.size ?? 32;
    this.dotK = opts.dot ?? 1;
    this.el = document.createElement("span");
    this.el.className = `ai-orb${opts.className ? ` ${opts.className}` : ""}`;
    this.canvas = document.createElement("canvas");
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    this.canvas.width = this.canvas.height = Math.round(this.size * dpr);
    this.ctx = this.canvas.getContext("2d");
    this.ctx?.scale(dpr, dpr);
    this.el.append(this.canvas);
    this.paintA11y();
    hookGlobals();
    // Only orbs on screen are in `live` (the observer holds its target weakly): a detached orb is dropped from the
    // loop and can be collected; one re-attached later (ASK swaps home / thread) comes back on its next entry.
    if (typeof IntersectionObserver === "function") {
      this.io = new IntersectionObserver((es) => {
        this.visible = es[es.length - 1].isIntersecting;
        if (this.visible) { live.add(this); this.colors.clear(); this.dirty = true; wake(); } else live.delete(this);
      });
      this.io.observe(this.el);
    } else { this.visible = true; live.add(this); wake(); }
  }

  private paintA11y() {
    if (this.opts.decorative) { this.el.setAttribute("aria-hidden", "true"); return; }
    this.el.setAttribute("role", "img");
    const [pt, en] = ORB_LABELS[this.state];
    const lang = (document.documentElement.lang || "").toLowerCase().startsWith("pt") ? pt : en;
    this.el.setAttribute("aria-label", this.opts.label?.(this.state) ?? lang);
  }

  private color(tone: OrbTone): string {
    let c = this.colors.get(tone);
    if (!c) {
      // read where the orb sits, so a theme scoped to a container applies too
      const probe = document.createElement("span");
      probe.style.cssText = `display:none;color:var(${TONE_TOKEN[tone]}, currentColor)`;
      (this.el.isConnected ? this.el : document.body).append(probe);
      c = getComputedStyle(probe).color || "#888";
      probe.remove();
      if (this.el.isConnected) this.colors.set(tone, c);
    }
    return c;
  }
  recolor() { this.colors.clear(); this.dirty = true; wake(); }
  kick() { this.dirty = true; wake(); }

  set(state: OrbState, tone?: OrbTone) {
    if (state === this.state && tone === this.tone) return;
    const now = performance.now();
    this.prev = { state: this.state, tone: this.tone, color: this.color(this.tone ?? VISUALS[this.state].tone), t: this.clock(now) };
    this.state = state;
    this.tone = tone;
    this.changedAt = now;
    this.since = now;
    this.frozenAt = null;
    this.dirty = true;
    this.paintA11y();
    this.el.dataset.state = state;
    wake();
  }

  /** From now on draw still frames only (an answer loaded from history). */
  hold() { this.opts.still = true; this.prev = null; this.dirty = true; wake(); }

  destroy() { live.delete(this); this.io?.disconnect(); this.el.remove(); }

  /** Seconds of animation time for the current state (frozen once settled / paused / reduced). */
  private clock(now: number): number {
    const v = VISUALS[this.state];
    if (this.frozenAt != null) return this.frozenAt;
    if (v.paused || reduced || this.opts.still) return 1.2;
    return ((now - this.since) / 1000) * v.speed + 3;  // start a few seconds in: every drawing is under way
  }
  /** Still moving (needs more frames)? */
  animating(now: number): boolean {
    if (!this.visible || !this.el.isConnected) return false;
    if (this.prev && now - this.changedAt < FADE_MS) return true;
    const v = VISUALS[this.state];
    if (v.paused || reduced || this.opts.still || this.frozenAt != null) return this.dirty;
    return true;
  }
  /** Draw one frame if needed; true while more frames are wanted. */
  frame(now: number): boolean {
    if (!this.visible || !this.el.isConnected) return false;
    const v = VISUALS[this.state];
    if (v.settles && this.frozenAt == null && !reduced && !this.opts.still && now - this.since > SETTLE_MS) {
      this.frozenAt = this.clock(now);
      this.dirty = true;
    }
    const want = this.animating(now);
    if (!want && !this.dirty) return false;
    this.draw(now);
    this.dirty = false;
    return this.animating(now);
  }

  private draw(now: number) {
    const ctx = this.ctx;
    if (!ctx) return;
    const s = this.size;
    ctx.clearRect(0, 0, s, s);
    ctx.lineCap = "round";
    const dot = Math.max(0.55, (s / 64) * 1.25 * this.dotK);
    const k = this.prev ? Math.min(1, (now - this.changedAt) / (reduced ? 1 : FADE_MS)) : 1;
    if (this.prev && k < 1) {
      const pv = VISUALS[this.prev.state];
      this.paint(ctx, pv, this.prev.color, this.prev.t, dot, 1 - k);
    } else this.prev = null;
    const v = VISUALS[this.state];
    this.paint(ctx, v, this.color(this.tone ?? v.tone), this.clock(now), dot, k);
  }
  private paint(ctx: CanvasRenderingContext2D, v: Visual, color: string, t: number, dot: number, alpha: number) {
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    baseAlpha = alpha;
    DRAW[v.shape]({ ctx, c: this.size / 2, R: this.size / 2, dot, color }, t, v);
    baseAlpha = 1;
    ctx.globalAlpha = 1;
  }
}

/** A new orb element in `state`. Call destroy() when its view goes away (a detached orb simply stops drawing). */
export function createOrb(state: OrbState, opts: OrbOptions = {}): Orb {
  const o = new OrbImpl(state, opts);
  o.el.dataset.state = state;
  return o;
}

/** The orb state for a chat status and the agent's latest activity (ASK's stream events map onto these). */
export type AgentActivity = "reasoning" | "tool-call" | "tool-result" | "text" | "question";
const LIVE: Record<AgentActivity, OrbState> = { question: "waiting-approval", reasoning: "reasoning", text: "streaming", "tool-call": "tool-call", "tool-result": "tool-result" };
export function orbStateFor(o: { status: "ready" | "submitted" | "streaming" | "error"; activity?: AgentActivity; hasDraft?: boolean; hasAnswered?: boolean }): OrbState {
  if (o.status === "error") return "error";
  if (o.status === "submitted") return "thinking";
  if (o.status === "streaming") return o.activity ? LIVE[o.activity] : "thinking";
  if (o.activity === "question") return "waiting-approval";
  if (o.hasDraft) return "listening";
  return o.hasAnswered ? "done" : "idle";
}
