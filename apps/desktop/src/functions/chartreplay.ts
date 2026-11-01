// CHART replay: a transport bar at the bottom of the chart host that plays the history bar by bar (ProfitChart /
// MetaTrader "replay"). The chart itself stays with CHART (charts.ts): onShow(n) asks it to show the first n bars and
// recompute its series and studies on bars.slice(0, n); exit restores the full history. Nothing here fetches or
// invents data — the bars are the ones already on the chart.
import type { IChartApi } from "lightweight-charts";
import { t } from "../format";
import { load, save } from "../state";
import { el } from "../ui";
import "./chartreplay.css";

/** Bars per second for the speed button (labelled 1× … 20×). */
const SPEEDS = [1, 3, 8, 20];
/** Default start point when the user does not pick one: 70% of the history. */
const DEFAULT_AT = 0.7;

export interface ReplayOpts {
  /** Chart host (chart-wrap): the bar is appended at its bottom while replay is on. */
  host: HTMLElement;
  /** Number of bars in the full history. */
  total: number;
  /** Show the first n bars (1 ≤ n ≤ total). */
  onShow(n: number): void;
  /** The user closed replay (✕ or Esc): restore the full history. */
  onExit(): void;
  /** Date / time label of bar i (0-based). */
  fmt(i: number): string;
  /** Pick mode: bar index (0-based) under a click at client (x, y), or null outside the plot. See chartIndexAt. */
  indexAt?: (clientX: number, clientY: number) => number | null;
  /** Element that takes the pick click (default host); clicks elsewhere in the host are ignored. */
  pickArea?: HTMLElement;
}

export interface Replay {
  el: HTMLElement;
  /** Start replay showing `from` bars (clamped to 1…total), paused. */
  start(from: number): void;
  /** Stop playback and remove the bar (does not call onExit). */
  stop(): void;
  isOn(): boolean;
  /** "Clique no gráfico para escolher o início": the next click on the chart starts replay there (Esc cancels;
   *  without indexAt it starts at the default 70%). */
  pick(): void;
  /** Bars currently shown (0 when off). */
  current(): number;
}

// 14px stroke icons in the modern style.
const svg = (d: string, fill = false) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 16 16");
  s.setAttribute("width", "14");
  s.setAttribute("height", "14");
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", d);
  if (fill) p.setAttribute("fill", "currentColor");
  else {
    p.setAttribute("fill", "none");
    p.setAttribute("stroke", "currentColor");
    p.setAttribute("stroke-width", "1.5");
    p.setAttribute("stroke-linecap", "round");
    p.setAttribute("stroke-linejoin", "round");
  }
  s.append(p);
  return s;
};
const ICON = {
  first: () => svg("M3.5 3v10M13 3.5 6 8l7 4.5z", true),
  back: () => svg("M4 3v10M12.5 3.5 6 8l6.5 4.5z", true),
  play: () => svg("M5 3l8 5-8 5z", true),
  pause: () => svg("M4.5 3h2.5v10H4.5zM9 3h2.5v10H9z", true),
  fwd: () => svg("M12 3v10M3.5 3.5 10 8l-6.5 4.5z", true),
  close: () => svg("M4 4l8 8M12 4l-8 8"),
};

/** indexAt for a lightweight-charts chart showing the full history from logical index 0 (the pick happens before
 *  replay slices the bars): maps a client x to the nearest bar, clamped to [0, total − 1]. */
export function chartIndexAt(chart: IChartApi, box: HTMLElement, total: number): (clientX: number, clientY: number) => number | null {
  return (cx, cy) => {
    const r = box.getBoundingClientRect();
    const x = cx - r.left, y = cy - r.top;
    // Outside the plot, or on the price axis.
    if (x < 0 || y < 0 || y > r.height || x > chart.timeScale().width()) return null;
    const l = chart.timeScale().coordinateToLogical(x);
    if (l == null) return null;
    return Math.max(0, Math.min(total - 1, Math.round(l)));
  };
}

export function replayBar(opts: ReplayOpts): Replay {
  const { host, total } = opts;
  let on = false, n = 0, from = 0, timer = 0, raf = 0;
  let speedAt = Math.max(0, SPEEDS.indexOf(load<number>("pbb.replay.speed", 3)));
  let hint: HTMLElement | null = null, unpick: (() => void) | null = null;
  const clamp = (x: number) => Math.max(1, Math.min(total, Math.round(x)));

  const btn = (title: string, icon: SVGSVGElement, click: () => void, cls = "") =>
    el("button", { class: `rp-btn ${cls}`, title, "aria-label": title, onclick: click }, icon) as HTMLButtonElement;
  const playBtn = btn(t("Reproduzir / pausar (Espaço)", "Play / pause (Space)"), ICON.play(), () => (timer ? pause() : play()), "rp-play");
  const speedBtn = el("button", { class: "rp-speed", onclick: () => setSpeed(speedAt + 1) }) as HTMLButtonElement;
  const slider = el("input", { type: "range", class: "rp-slider", min: "1", max: String(Math.max(1, total)), step: "1",
                               "aria-label": t("Posição do replay", "Replay position") }) as HTMLInputElement;
  const when = el("span", { class: "rp-when" });
  const count = el("span", { class: "rp-count" });
  const bar = el("div", { class: "rp-bar", tabindex: "0", role: "toolbar", "aria-label": "Replay" },
    el("span", { class: "rp-tag" }, "REPLAY"),
    btn(t("Voltar ao início do replay", "Back to the replay start"), ICON.first(), () => { pause(); show(from); }),
    btn(t("Barra anterior (←)", "Previous bar (←)"), ICON.back(), () => { pause(); show(n - 1); }),
    playBtn,
    btn(t("Próxima barra (→)", "Next bar (→)"), ICON.fwd(), () => { pause(); show(n + 1); }),
    speedBtn, slider, when, count,
    btn(t("Sair do replay (Esc)", "Exit replay (Esc)"), ICON.close(), exit, "rp-x"));

  // Slider drags coalesce into one onShow per frame (each recomputes series + studies).
  slider.addEventListener("input", () => {
    pause();
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => show(Number(slider.value)));
  });
  bar.addEventListener("keydown", (e) => {
    if (e.target === slider && (e.key === "ArrowLeft" || e.key === "ArrowRight")) return; // the range input steps itself
    if (e.key === " " || e.key === "Spacebar") { timer ? pause() : play(); }
    else if (e.key === "ArrowLeft") { pause(); show(n - 1); }
    else if (e.key === "ArrowRight") { pause(); show(n + 1); }
    else if (e.key === "Home") { pause(); show(from); }
    else if (e.key === "End") { pause(); show(total); }
    else if (e.key === "Escape") exit();
    else return;
    e.preventDefault();
    e.stopPropagation(); // keep Space / arrows away from the panel and the command line
  });

  function setSpeed(i: number) {
    speedAt = ((i % SPEEDS.length) + SPEEDS.length) % SPEEDS.length;
    const bps = SPEEDS[speedAt];
    speedBtn.textContent = `${bps}×`;
    speedBtn.title = t(`Velocidade: ${bps} barra${bps > 1 ? "s" : ""} por segundo (clique para mudar)`,
                       `Speed: ${bps} bar${bps > 1 ? "s" : ""} per second (click to change)`);
    save("pbb.replay.speed", bps);
    if (timer) { clearInterval(timer); timer = window.setInterval(tick, 1000 / bps); }
  }

  function show(k: number) {
    if (!on) return;
    const next = clamp(k);
    if (next !== n) {
      n = next;
      opts.onShow(n);
    }
    slider.value = String(n);
    when.textContent = opts.fmt(n - 1);
    count.textContent = `${n}/${total}`;
    if (n >= total) pause();
  }
  function tick() {
    if (n >= total) return pause();
    show(n + 1);
  }
  function play() {
    if (!on || timer) return;
    if (n >= total) show(from); // at the end: play again from the start point
    timer = window.setInterval(tick, 1000 / SPEEDS[speedAt]);
    playBtn.replaceChildren(ICON.pause());
    playBtn.classList.add("on");
  }
  function pause() {
    if (timer) clearInterval(timer);
    timer = 0;
    playBtn.replaceChildren(ICON.play());
    playBtn.classList.remove("on");
  }
  function exit() {
    stop();
    opts.onExit();
  }

  function cancelPick() {
    unpick?.();
    unpick = null;
    hint?.remove();
    hint = null;
  }

  function start(k: number) {
    cancelPick();
    if (total < 1) return;
    on = true;
    n = 0;
    from = clamp(k);
    if (!bar.isConnected) host.append(bar);
    show(from);
    bar.focus({ preventScroll: true });
  }

  function stop() {
    cancelPick();
    pause();
    cancelAnimationFrame(raf);
    on = false;
    n = 0;
    bar.remove();
  }

  function pick() {
    if (on) stop();
    cancelPick();
    const fallback = clamp(total * DEFAULT_AT);
    if (!opts.indexAt) { start(fallback); return; }
    const area = opts.pickArea ?? host;
    hint = el("div", { class: "rp-hint" },
      el("span", {}, t("Clique no gráfico para escolher o início do replay", "Click the chart to choose where the replay starts")),
      el("button", { class: "rp-hint-btn", onclick: () => start(fallback),
                     title: t("Começar em 70% do histórico", "Start at 70% of the history") }, t("Padrão (70%)", "Default (70%)")),
      el("button", { class: "rp-hint-btn", onclick: cancelPick, title: "Esc" }, t("Cancelar", "Cancel")));
    host.append(hint);
    // Capture phase on the plot: the click picks the bar and never reaches the chart (pan) or a drawing tool.
    const down = (e: PointerEvent) => {
      if (e.button !== 0 || hint?.contains(e.target as Node)) return;
      const i = opts.indexAt!(e.clientX, e.clientY);
      if (i == null) return;
      e.preventDefault();
      e.stopPropagation();
      start(i + 1); // show bars 0…i
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); cancelPick(); } };
    area.addEventListener("pointerdown", down, true);
    document.addEventListener("keydown", key, true);
    area.classList.add("rp-picking");
    unpick = () => {
      area.removeEventListener("pointerdown", down, true);
      document.removeEventListener("keydown", key, true);
      area.classList.remove("rp-picking");
    };
  }

  setSpeed(speedAt);
  return { el: bar, start, stop, isOn: () => on, pick, current: () => n };
}
