// BI's audio: one player per panel, docked at the foot of the screen. The sound is a detached <audio>, so a change of BI page keeps it
// playing; it stops when the panel leaves BI or closes. Nothing is downloaded before the user presses play.
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import { clock, RATES, remember, type Heard } from "./bi-core";
import { openUrl, type Episode } from "./bikit";

const POS = "pbb.bi.audio", RATE = "pbb.bi.rate";
/** Where each episode stopped. */
export const heard = (): Heard => load<Heard>(POS, {});

interface Player { audio: HTMLAudioElement; ep: Episode; keep: () => void; paint: (() => void) | null }
const players = new Map<number, Player>();
/** The dock on screen for each panel: the one that decides whether leaving a page ends the sound. */
const live = new Map<number, HTMLElement>();

function stop(id: number) {
  const p = players.get(id);
  if (!p) return;
  players.delete(id);
  p.keep();
  p.paint = null;
  p.audio.pause();
  p.audio.removeAttribute("src");
  p.audio.load();
}
const said = (e: any) => { if (e?.name !== "AbortError") toast(t("O áudio não abriu; tente o link do episódio", "The audio did not open; try the episode's link")); };

export interface Dock { el: HTMLElement; play: (e: Episode) => void; playing: () => string | null; onChange: (fn: () => void) => void }

/** The dock of one BI render: adopts the panel's running player. */
export function dock(v: View): Dock {
  const host = el("div", { class: "bi-player", hidden: true, role: "region", "aria-label": t("Áudio", "Audio") });
  const subs: (() => void)[] = [];
  const tell = () => subs.forEach((f) => f());
  const id = v.panelId;

  const draw = () => {
    const p = players.get(id);
    host.hidden = !p;
    if (!p) { host.replaceChildren(); return; }
    const { audio, ep } = p;
    let seeking = false;
    const bar = el("input", { type: "range", class: "bi-seek", min: "0", max: "1000", step: "1", value: "0", "aria-label": t("Posição", "Position") }) as HTMLInputElement;
    const tm = el("span", { class: "bi-ptime" });
    const btn = el("button", { type: "button", class: "btn sm bi-pp" });
    const rate = el("button", { type: "button", class: "btn sm", title: t("Velocidade (clique = próxima)", "Speed (click = next)") });
    const len = () => (Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : ep.duration_s ?? 0);
    const tick = () => {
      const d = len();
      if (!seeking) bar.value = String(d ? Math.round((audio.currentTime / d) * 1000) : 0);
      tm.textContent = `${clock(audio.currentTime)} / ${d ? clock(d) : "—"}`;
      btn.textContent = audio.paused ? "▶" : "❚❚";
      btn.title = audio.paused ? t("Tocar", "Play") : t("Pausar", "Pause");
      btn.setAttribute("aria-label", btn.title);
      rate.textContent = `${audio.playbackRate}×`;
    };
    const seek = (x: number) => { audio.currentTime = Math.max(0, Math.min(len() || x, x)); tick(); };
    btn.addEventListener("click", () => { if (audio.paused) void audio.play().catch(said); else audio.pause(); });
    const skip = (d: number) => el("button", { type: "button", class: "btn sm", title: d < 0 ? t("Voltar 15 s", "Back 15 s") : t("Avançar 30 s", "Forward 30 s"),
      onclick: () => seek(audio.currentTime + d) }, d < 0 ? "−15" : "+30");
    rate.addEventListener("click", () => {
      audio.playbackRate = RATES[(RATES.indexOf(audio.playbackRate) + 1) % RATES.length] ?? 1;
      save(RATE, audio.playbackRate);
      tick();
    });
    bar.addEventListener("input", () => { seeking = true; tm.textContent = `${clock((Number(bar.value) / 1000) * len())} / ${clock(len())}`; });
    bar.addEventListener("change", () => { seeking = false; if (len()) seek((Number(bar.value) / 1000) * len()); });
    fill(host, btn, skip(-15), skip(30),
      el("button", { type: "button", class: "bi-ptx", title: `${ep.show_name} (${ep.host})\n${ep.title}\n${t("Abrir a página do episódio", "Open the episode's page")}`, onclick: () => openUrl(ep.link ?? ep.url) },
        el("b", {}, ep.show_name), ` ${ep.title}`),
      bar, tm, rate,
      el("button", { type: "button", class: "btn sm", "aria-label": t("Fechar o áudio", "Close the audio"), title: t("Fechar o áudio", "Close the audio"),
        onclick: () => { stop(id); draw(); tell(); } }, "×"));
    p.paint = tick;
    tick();
  };

  const play = (ep: Episode) => {
    const cur = players.get(id);
    if (cur?.ep.url === ep.url) {
      if (cur.audio.paused) void cur.audio.play().catch(said);
      else cur.audio.pause();
      return;
    }
    stop(id);
    const audio = new Audio();
    audio.preload = "none";
    audio.src = ep.url;
    let last = 0;
    const p: Player = { audio, ep, paint: null, keep: () => save(POS, remember(heard(), ep.url, audio.currentTime, audio.duration || ep.duration_s || 0, Date.now())) };
    players.set(id, p);
    const from = heard()[ep.url]?.t ?? 0;
    audio.addEventListener("loadedmetadata", () => {
      if (from > 5 && audio.currentTime < 1) audio.currentTime = from;
      audio.playbackRate = load<number>(RATE, 1) || 1;
      p.paint?.();
    }, { once: true });
    audio.addEventListener("timeupdate", () => {
      p.paint?.();
      if (Date.now() - last > 5000) { last = Date.now(); p.keep(); }
    });
    for (const k of ["play", "pause", "ended"]) audio.addEventListener(k, () => { if (players.get(id) === p) p.keep(); p.paint?.(); tell(); });
    for (const k of ["ratechange", "durationchange"]) audio.addEventListener(k, () => p.paint?.());
    audio.addEventListener("error", () => { if (players.get(id) === p) said(null); });
    draw();
    void audio.play().catch(() => p.paint?.()); // the error event says why
    tell();
  };

  live.set(id, host);
  draw(); // a player left running by the previous page of this panel
  v.onDispose(() => setTimeout(() => {
    if (live.get(id) !== host) return; // the next BI page of this panel took it over
    live.delete(id);
    stop(id);
  }, 0));
  return { el: host, play, playing: () => { const p = players.get(id); return p && !p.audio.paused ? p.ep.url : null; }, onChange: (fn) => { subs.push(fn); } };
}
