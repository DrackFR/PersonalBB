// Narration of a news list with the computer's own speech voices (speechSynthesis): play / pause, previous, next, stop.
// Only voices that run on this computer are used (localService): a browser's "online" voices would send the headlines
// to their vendor. Speech is one per window, so starting a player silences any other.
import { t } from "../format";
import type { View } from "../types";
import { el, fill } from "../ui";
import { readPrefs, saveReadPrefs } from "./newsread-log";

export interface Spoken { title: string; publisher?: string | null; summary?: string | null; lang?: string | null }

/** Changes with every utterance and stop: a late `end` of an older one is ignored. */
let owner = 0;

const synth = (): SpeechSynthesis | null => (typeof window !== "undefined" && "speechSynthesis" in window ? window.speechSynthesis : null);

/** A voice of this computer for the language, the regional one first. */
function voiceFor(lang: string): SpeechSynthesisVoice | undefined {
  const want = lang === "en" ? ["en-us", "en-gb", "en"] : ["pt-br", "pt"];
  const local = (synth()?.getVoices() ?? []).filter((v) => v.localService);
  for (const w of want) {
    const hit = local.find((v) => v.lang.toLowerCase().replace("_", "-").startsWith(w));
    if (hit) return hit;
  }
  return undefined;
}

/** The voice list arrives late in some browsers: wait for it once, at most a second. */
function voicesReady(s: SpeechSynthesis): Promise<void> {
  if (s.getVoices().length) return Promise.resolve();
  return new Promise((done) => {
    const end = () => { s.removeEventListener("voiceschanged", end); clearTimeout(timer); done(); };
    const timer = setTimeout(end, 1000);
    s.addEventListener("voiceschanged", end);
  });
}

export interface Narrator { el: HTMLElement; play(from?: number): void; stop(): void }

export function narrator(v: View, o: { items: () => Spoken[]; onPlay?: (i: number) => void }): Narrator {
  let at = -1, token = 0, paused = false, message = "";
  let queue: Spoken[] = []; // the list as it was when play was pressed: a refresh does not move the place
  const bar = el("div", { class: "nrd-player", role: "group", "aria-label": t("Narração", "Narration") });
  const button = (label: string, title: string, run: () => void, disabled = false) =>
    el("button", { type: "button", class: "btn sm", title, "aria-label": title, disabled, onclick: run }, label);
  const speaking = () => at >= 0 && token === owner;

  function paint() {
    const items = speaking() ? queue : o.items();
    const rate = el("select", { class: "field sm", "aria-label": t("Velocidade", "Speed"),
      onchange: (e: Event) => { saveReadPrefs({ rate: Number((e.target as HTMLSelectElement).value) }); if (speaking() && !paused) void speak(at); } },
      ...[0.75, 1, 1.25, 1.5, 1.75].map((r) => el("option", { value: String(r), selected: r === readPrefs().rate }, `${r}×`)));
    fill(bar,
      button("⏮", t("Anterior", "Previous"), () => void speak(at - 1), !speaking() || at <= 0),
      button(speaking() && !paused ? "⏸" : "▶", speaking() && !paused ? t("Pausar", "Pause") : t("Ouvir", "Play"), toggle, !items.length),
      button("⏭", t("Próxima", "Next"), () => void speak(at + 1), !speaking() || at >= items.length - 1),
      button("■", t("Parar", "Stop"), stop, !speaking()),
      rate,
      el("span", { class: "nrd-now", "aria-live": "polite" },
        message || (speaking() && items[at] ? `${at + 1}/${items.length} · ${items[at].title}` : t("Narração com as vozes deste computador", "Narration with this computer's voices"))));
  }

  function stop() {
    if (speaking()) { owner++; synth()?.cancel(); }
    at = -1; paused = false;
    paint();
  }

  function toggle() {
    const s = synth();
    if (!speaking()) { play(); return; }
    if (paused) s?.resume(); else s?.pause();
    paused = !paused;
    paint();
  }

  function play(from = 0) {
    queue = [...o.items()];
    void speak(from);
  }

  async function speak(i: number) {
    const s = synth();
    message = "";
    if (!s) { message = t("Este navegador não tem síntese de voz", "This browser has no speech synthesis"); paint(); return; }
    if (i < 0 || i >= queue.length) { stop(); return; }
    const item = queue[i];
    const mine = ++owner;
    token = mine; at = i; paused = false;
    s.cancel();
    s.resume(); // a paused synthesiser stays paused across cancel()
    await voicesReady(s);
    if (mine !== owner || v.signal.aborted) return;
    const lang = item.lang === "en" ? "en" : "pt";
    const voice = voiceFor(lang);
    if (!voice) {
      message = lang === "en" ? t("Sem voz local em inglês instalada no sistema", "No local English voice installed on this system")
        : t("Sem voz local em português instalada no sistema", "No local Portuguese voice installed on this system");
      at = -1; paint(); return;
    }
    const u = new SpeechSynthesisUtterance([item.publisher, item.title, item.summary].filter(Boolean).join(". "));
    u.voice = voice;
    u.lang = voice.lang;
    u.rate = readPrefs().rate;
    u.onend = () => { if (mine === owner && !v.signal.aborted) void speak(i + 1); };
    u.onerror = (e) => {
      if (mine !== owner || e.error === "canceled" || e.error === "interrupted") return;
      message = t("A voz do sistema falhou", "The system voice failed");
      stop();
    };
    s.speak(u);
    paint();
    o.onPlay?.(i);
  }

  v.onDispose(stop);
  v.signal.addEventListener("abort", stop);
  paint();
  return { el: bar, play, stop };
}
