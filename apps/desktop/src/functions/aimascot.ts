// ASK's mascot: a little white pixel penguin. He sits next to the greeting on ASK's home and stands on the line above
// the thread's composer, and reacts to what the assistant is doing (the same states as the orb, aiorb.ts):
//   idle      blinks now and then;               listening  looks down at what you type, flippers up;
//   working   waddles in place (thinking, data);  writing    nods along while the answer streams;
//   waiting   tilts his head (consent card);      done       hops once with happy eyes, then rests;
//   error     flat eyes, flippers down.
// SVG rects on a 16 × 14 grid (crisp at any size); colours are tokens (--mascot-*), so the white body keeps an ink
// outline in the light theme. Motion is CSS (ai.css, .ai-masc-*), stops under prefers-reduced-motion, and the
// moving moods last only while the assistant works. Decorative: aria-hidden (the text around him says the state).
import type { OrbState } from "./aiorb";

export type Mood = "idle" | "listening" | "working" | "writing" | "waiting" | "done" | "error";

/** The mascot's mood for an orb state. */
export function moodFor(s: OrbState): Mood {
  switch (s) {
    case "listening": return "listening";
    case "thinking": case "reasoning": case "tool-call": case "tool-result": return "working";
    case "streaming": return "writing";
    case "waiting-approval": return "waiting";
    case "done": return "done";
    case "error": return "error";
    default: return "idle";
  }
}

// One letter per pixel: W body, S shade (the round edge), B beak, F flipper, L foot; eyes are drawn apart.
const BODY = [
  "......WWWW......",
  "....WWWWWWWW....",
  "...WWWWWWWWWW...",
  "...WWWWWWWWWW...",
  "..WWWWWWWWWWWW..",
  "..WWWWWBBWWWWW..",
  ".FSWWWWWWWWWWSF.",
  "FFSWWWWWWWWWWSFF",
  "F.SWWWWWWWWWWS.F",
  "..SWWWWWWWWWWS..",
  "..SWWWWWWWWWWS..",
  "...SWWWWWWWWS...",
  "....SSSSSSSS....",
  "...LLL....LLL...",
];
// Eye pixels per expression: [x, y] (left eye, then right eye mirrored at 15 − x).
const EYES: Record<"open" | "happy" | "flat", [number, number][]> = {
  open: [[5, 3], [5, 4]],
  happy: [[4, 4], [5, 3], [6, 4]],
  flat: [[4, 4], [5, 4], [6, 4]],
};
const NS = "http://www.w3.org/2000/svg";

function rects(cells: [number, number][], cls: string): SVGGElement {
  const g = document.createElementNS(NS, "g");
  g.setAttribute("class", cls);
  for (const [x, y] of cells) {
    const r = document.createElementNS(NS, "rect");
    r.setAttribute("x", String(x));
    r.setAttribute("y", String(y));
    r.setAttribute("width", "1.02");  // a hair over 1 so neighbouring pixels never show a seam
    r.setAttribute("height", "1.02");
    g.append(r);
  }
  return g;
}
function cellsOf(ch: string): [number, number][] {
  const out: [number, number][] = [];
  BODY.forEach((row, y) => [...row].forEach((c, x) => { if (c === ch) out.push([x, y]); }));
  return out;
}
const pair = (cells: [number, number][]): [number, number][] => [...cells, ...cells.map(([x, y]) => [15 - x, y] as [number, number])];

export interface Mascot {
  el: HTMLElement;
  readonly mood: Mood;
  set(mood: Mood): void;
}

/** A mascot `unit` px per pixel (16 × 14 pixels). */
export function createMascot(unit = 3, opts: { className?: string; title?: string } = {}): Mascot {
  const root = document.createElement("span");
  root.className = `ai-masc${opts.className ? ` ${opts.className}` : ""}`;
  root.setAttribute("aria-hidden", "true");
  if (opts.title) root.title = opts.title;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 14");
  svg.setAttribute("width", String(16 * unit));
  svg.setAttribute("height", String(14 * unit));
  svg.setAttribute("shape-rendering", "crispEdges");
  const body = document.createElementNS(NS, "g");
  body.setAttribute("class", "ai-masc-body");
  const feet = cellsOf("L");
  const footA = rects(feet.filter(([x]) => x < 8), "ai-masc-feet ai-masc-la");
  const footB = rects(feet.filter(([x]) => x >= 8), "ai-masc-feet ai-masc-lb");
  const head = document.createElementNS(NS, "g");
  head.setAttribute("class", "ai-masc-head");
  const flips = cellsOf("F");
  head.append(rects(cellsOf("W"), "ai-masc-w"), rects(cellsOf("S"), "ai-masc-s"),
              rects(flips.filter(([x]) => x < 8), "ai-masc-fl ai-masc-fll"), rects(flips.filter(([x]) => x >= 8), "ai-masc-fl ai-masc-flr"),
              rects(cellsOf("B"), "ai-masc-beak"),
              rects(pair(EYES.open), "ai-masc-eyes ai-masc-eo"), rects(pair(EYES.happy), "ai-masc-eyes ai-masc-eh"),
              rects(pair(EYES.flat), "ai-masc-eyes ai-masc-ef"));
  body.append(footA, footB, head);
  svg.append(body);
  root.append(svg);

  let mood: Mood = "idle";
  let timer: ReturnType<typeof setTimeout> | undefined;
  const apply = (m: Mood) => {
    root.dataset.mood = m;
    // restart one-shot animations (done hop) even when the mood repeats
    root.classList.remove("ai-masc-go");
    void root.offsetWidth;
    root.classList.add("ai-masc-go");
  };
  apply(mood);
  // a click makes him hop (only for fun; he is not a control)
  root.addEventListener("click", () => { if (mood === "idle" || mood === "done") { apply("done"); clearTimeout(timer); timer = setTimeout(() => apply(mood), 1400); } });
  return {
    el: root,
    get mood() { return mood; },
    set(m: Mood) {
      if (m === mood) return;
      mood = m;
      clearTimeout(timer);
      apply(m);
      // happy for a moment, then back at rest
      if (m === "done") timer = setTimeout(() => { if (mood === "done") { mood = "idle"; apply("idle"); } }, 2600);
    },
  };
}
