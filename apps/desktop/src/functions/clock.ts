// CLOCK — international clock with current weather per city (Launchpad "International Clock" component).
// Wide panels: one row of cities (amber rule, HH:MM:SS, city, weather strip with temperature, icon, Hi/Lo).
// Narrow panels: the same cities stacked (rule, HH:MM, city, region, weather pill). The layout and the type size
// follow the panel's size. Times come from the computer's clock and each city's IANA zone (Intl, DST-correct),
// ticking every second; weather comes from Open-Meteo through the worker (15 min cache) and is optional — when
// it fails the clocks keep running and the status line says so.
import "./clock.css";
import { api, qs } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, emptyState, freshness, loading, showError } from "../ui";
import { FONTS_CHANGED } from "../fonts";

interface City { id: string; name: string; name_en: string; region: string; tz: string }
interface Weather extends City {
  temp: number | null; hi: number | null; lo: number | null; code: number | null; is_day: boolean | null;
  desc_pt: string | null; desc_en: string | null; icon: string | null; asof: string | null; stale: boolean; ingested_at: string | null;
}
interface WeatherResp { cities: Weather[]; unknown: string[]; error: string | null; stale: boolean; ingested_at: string | null; attribution: string; license: string }

const UNIT: Record<string, "C" | "F"> = { F: "F", FAHRENHEIT: "F", C: "C", CELSIUS: "C" };
// A little over the worker's 15-min cache: with exactly 15 min every other refresh landed just inside the TTL
// (the cache is stamped after the fetch returns) and the weather really changed only every 30 min.
const REFRESH_MS = 15 * 60_000 + 30_000;

// ---------------------------------------------------------------- weather icons (inline SVG, 36x24)
/** Cloud whose bottom-left corner is (x, y), w wide (about 0.58w tall): three bumps on a flat base. */
function cloud(x: number, y: number, w: number, fill: string): string {
  const s = w / 24;
  const c = (cx: number, cy: number, r: number) => `<circle cx="${(x + cx * s).toFixed(2)}" cy="${(y - cy * s).toFixed(2)}" r="${(r * s).toFixed(2)}"/>`;
  return `<g fill="${fill}">${c(5, 4.5, 4.5)}${c(11.5, 7, 7)}${c(19, 5, 5)}<rect x="${(x + 5 * s).toFixed(2)}" y="${(y - 6 * s).toFixed(2)}" width="${(14 * s).toFixed(2)}" height="${(6 * s).toFixed(2)}"/></g>`;
}
/** Sun: white disc with eight short rays (the reference's dashed rays). */
function sun(cx: number, cy: number, r: number): string {
  const rays = Array.from({ length: 8 }, (_, i) => {
    const a = (i * Math.PI) / 4;
    const p = (k: number) => `${(cx + Math.cos(a) * k).toFixed(2)} ${(cy + Math.sin(a) * k).toFixed(2)}`;
    return `M${p(r * 1.5)}L${p(r * 2.1)}`;
  }).join("");
  return `<circle cx="${cx}" cy="${cy}" r="${r}" fill="#fefefe"/><path d="${rays}" stroke="#fefefe" stroke-width="${(r * 0.34).toFixed(2)}" fill="none"/>`;
}
const MOON = `<path d="M16.96 5.08A7 7 0 1 0 24.68 14.09A6 6 0 0 1 16.96 5.08Z" fill="#ececec"/>`;
const ICONS: Record<string, string> = {
  sun: sun(18, 12, 5),
  moon: MOON,
  suncloud: sun(13.5, 9, 4) + cloud(11, 21.5, 20, "#c4c4c4"),
  clouds: cloud(14, 11.5, 16, "#8e8e8e") + cloud(4, 21.5, 18, "#bfbfbf"),
  cloud: cloud(5, 20, 26, "#787878"),
  fog: cloud(6, 14.5, 24, "#9a9a9a") + `<g fill="#b5b5b5"><rect x="6" y="16.6" width="24" height="1.7"/><rect x="9" y="20.2" width="18" height="1.7"/></g>`,
  rain: cloud(6, 15, 24, "#9a9a9a") + `<path d="M12.5 17.6L11 21.8M18.5 17.6L17 21.8M24.5 17.6L23 21.8" stroke="#7fb2e5" stroke-width="1.8" stroke-linecap="round"/>`,
  snow: cloud(6, 15, 24, "#9a9a9a") + `<g fill="#f2f2f2"><circle cx="12" cy="19" r="1.4"/><circle cx="18" cy="21.6" r="1.4"/><circle cx="24" cy="19" r="1.4"/></g>`,
  storm: cloud(6, 15, 24, "#6e6e6e") + `<path d="M19.5 13.5L14.6 19.6H17.8L15.6 23.8L22.4 17H19.1L21.4 13.5Z" fill="#ffd23d"/>`,
};
function icon(key: string | null): HTMLElement {
  const span = el("span", { class: "clock-ico", "aria-hidden": "true" });
  if (key && ICONS[key]) span.innerHTML = `<svg viewBox="4 0 28 24" xmlns="http://www.w3.org/2000/svg">${ICONS[key]}</svg>`;
  return span;
}

// ---------------------------------------------------------------- time helpers
const fmts = new Map<string, Intl.DateTimeFormat>();
function hms(tz: string, now: Date): [string, string, string] {
  let f = fmts.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
    fmts.set(tz, f);
  }
  const p = Object.fromEntries(f.formatToParts(now).map((x) => [x.type, x.value]));
  return [p.hour ?? "--", p.minute ?? "--", p.second ?? "--"];
}
/** Rule colour by local time of day, as in the reference (pale morning, gold afternoon, amber evening, grey night). */
const phase = (h: number) => (h >= 5 && h < 12 ? "morning" : h >= 12 && h < 17 ? "day" : h >= 17 && h < 21 ? "evening" : "night");
function longDate(tz: string, now: Date): string {
  return new Intl.DateTimeFormat(settings.lang === "en" ? "en-GB" : "pt-BR", {
    timeZone: tz, weekday: "short", day: "2-digit", month: "short", year: "numeric", timeZoneName: "shortOffset",
  }).format(now);
}

// ---------------------------------------------------------------- layout
// Cell heights (px) for a time font size F, mirroring clock.css (proportions measured on the references, with the
// minimum readable sizes for the small text). A row cell is 4.95 F wide (room for the Portuguese Máx/Mín); a stack
// cell's content is 4.3 F wide (the time takes half the panel, as in reference 1).
const atLeast = (min: number, k: number, f: number) => Math.max(min, k * f);
const rowCellH = (f: number) => atLeast(2, 0.11, f) + 0.5 * f + f + atLeast(11, 0.53, f) * 1.15 + 0.02 * f + 0.4 * f + 1.02 * f;
const stackCellH = (f: number) => atLeast(2, 0.12, f) + 0.54 * f + f + atLeast(11, 0.4, f) * 1.15 + 0.06 * f
  + atLeast(10, 0.32, f) * 1.2 + 0.42 * f + atLeast(18, 0.68, f) + 0.25 * f;
/** Largest F in [8, 96] for which `fits` holds (fits is monotone in F). */
function solve(fits: (f: number) => boolean): number {
  let lo = 8;
  let hi = 96;
  if (fits(hi)) return hi;
  if (!fits(lo)) return lo;
  for (let i = 0; i < 18; i++) {
    const mid = (lo + hi) / 2;
    if (fits(mid)) lo = mid;
    else hi = mid;
  }
  return lo;
}
/** Width of the time text in `family` relative to Arial (the font the cell widths above were measured with), never
 *  below 1: a wider Numbers font (FONTS) gets proportionally wider cells instead of overflowing; Arial-like or
 *  narrower fonts keep the reference layout exactly. */
let measureCtx: CanvasRenderingContext2D | null = null;
function widthScale(family: string, sample: string): number {
  measureCtx ??= document.createElement("canvas").getContext("2d");
  if (!measureCtx || !family) return 1;
  const at = (fam: string) => { measureCtx!.font = `100px ${fam}`; return measureCtx!.measureText(sample).width; };
  const base = at("Arial");
  return base > 0 ? Math.max(1, Math.min(1.6, at(family) / base)) : 1;
}
const rowF = (w: number, h: number, cols: number, rows: number, k = 1) =>
  solve((f) => cols * 4.95 * k * f + 0.2 * f <= w - 2 && 0.3 * f + rows * rowCellH(f) + (rows - 1) * 0.3 * f <= h - 2);
const stackF = (w: number, h: number, cols: number, rows: number, k = 1) =>
  solve((f) => cols * 4.3 * k * f + (cols - 1) * 0.4 * f <= w * 0.88 && 0.32 * f + rows * stackCellH(f) <= h - 2);
interface Arrangement { vertical: boolean; cols: number; f: number }
/** One row of cities (wide panels, reference 5) or one stack (narrow panels, reference 1), whichever gives the
 *  bigger time. Only when both are cramped (< 30 px, the reference size) are the cities wrapped into a grid. */
function arrange(w: number, h: number, n: number, kRow = 1, kStack = 1): Arrangement {
  const rowF_ = (ww: number, hh: number, c: number, r: number) => rowF(ww, hh, c, r, kRow);
  const stackF_ = (ww: number, hh: number, c: number, r: number) => stackF(ww, hh, c, r, kStack);
  const row: Arrangement = { vertical: false, cols: n, f: rowF_(w, h, n, 1) };
  const stack: Arrangement = { vertical: true, cols: 1, f: stackF_(w, h, 1, n) };
  let best = stack.f > row.f ? stack : row;
  if (best.f < 30 && n > 1) {
    // Wrapped rows keep at least two cities per row (one per row is what the stack is for).
    for (let k = 2; k <= n; k++) {
      const cols = Math.ceil(n / k);
      const r: Arrangement = { vertical: false, cols, f: cols >= 2 ? rowF_(w, h, cols, Math.ceil(n / cols)) : 0 };
      const s: Arrangement = { vertical: true, cols: k, f: stackF_(w, h, k, Math.ceil(n / k)) };
      if (r.f > best.f * 1.1) best = r;
      if (s.f > best.f * 1.1) best = s;
    }
  }
  return { ...best, f: Math.max(14, best.f) };
}

register({
  name: "CLOCK",
  title: ["Relógio internacional", "International Clock"],
  aliases: ["WCLK"],
  tails: ["F", "C"],
  usage: "CLOCK [cidades…] [F]",
  help: [
    "Relógio mundial com o tempo agora em cada cidade: hora local (segundos), cidade e uma faixa com temperatura, ícone do tempo e máxima/mínima do dia. Em painéis largos as cidades ficam lado a lado; em painéis estreitos, empilhadas (HH:MM, cidade, região e temperatura). Padrão: São Paulo, Nova York, Londres, Hong Kong e Sydney. CLOCK NYC LON TYO escolhe as cidades (códigos ou nomes, ex.: CLOCK NOVA YORK FRANKFURT; até 12 cidades, as demais ficam de fora e a linha de status avisa); CLOCK F mostra em Fahrenheit (Celsius é o padrão; clique na faixa do tempo para alternar). Cidades: SAO RIO BSB NYC CHI YTO MEX BUE SCL LON PAR FRA ZRH DXB BOM SIN HKG SHA TYO SYD AKL. A hora vem do relógio do computador com os fusos IANA (horário de verão automático); a linha colorida acompanha a hora local (manhã, tarde, noite, madrugada). Tempo: Open-Meteo.com (CC BY 4.0, uso não comercial), valores \"atuais\" do modelo de previsão a cada 15 min (não são observações de estação), cache de 15 min; se falhar, os relógios continuam, o último tempo fica marcado como desatualizado e a linha de status avisa.",
    "World clock with the current weather in each city: local time (seconds), city and a strip with temperature, weather icon and the day's high/low. Wide panels show the cities side by side; narrow panels stack them (HH:MM, city, region and temperature). Default: São Paulo, New York, London, Hong Kong and Sydney. CLOCK NYC LON TYO picks the cities (codes or names, e.g. CLOCK NEW YORK FRANKFURT; up to 12 cities, the rest are left out and the status line says so); CLOCK F shows Fahrenheit (Celsius by default; click the weather strip to switch). Cities: SAO RIO BSB NYC CHI YTO MEX BUE SCL LON PAR FRA ZRH DXB BOM SIN HKG SHA TYO SYD AKL. Times come from the computer's clock with IANA time zones (daylight saving handled); the coloured rule follows the local time of day (morning, afternoon, evening, night). Weather: Open-Meteo.com (CC BY 4.0, non-commercial use), \"current\" values from its 15-minutely forecast model (not station observations), cached 15 min; if it fails the clocks keep running, the last weather is marked stale and the status line says so.",
  ],
  async render(v: View) {
    const tails = v.ctx.tails;
    const unit = tails.map((x) => UNIT[x]).filter(Boolean).pop() ?? "C";
    const tokens = tails.filter((x) => !UNIT[x]);
    loading(v, "worker");
    let cat: { cities: City[]; unknown: string[]; dropped?: string[]; max_cities?: number };
    try {
      cat = await api(`/api/weather/cities?${qs({ cities: tokens.join(" ") })}`, { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    if (!cat.cities.length) {
      return emptyState(v, `Nenhuma cidade reconhecida: ${cat.unknown.join(" ")}`, `No city recognised: ${cat.unknown.join(" ")}`,
        ["CLOCK", "CLOCK NYC LON TYO", "CLOCK SAO FRA SIN F"]);
    }
    const cities = cat.cities;
    const dropped = cat.dropped ?? [];
    const maxCities = cat.max_cities ?? cities.length;
    const unknownNote = [
      cat.unknown.length ? `${t("desconhecidas", "unknown")}: ${cat.unknown.join(" ")}` : "",
      dropped.length ? `${t(`máx. ${maxCities} cidades, fora`, `max ${maxCities} cities, left out`)}: ${dropped.join(" ")}` : "",
    ].filter(Boolean).join(" · ");
    const toggleUnit = () => v.retail([...tokens, ...(unit === "C" ? ["F"] : [])]);

    // ---- DOM: one block per city; CSS shows the parts each arrangement uses.
    const root = el("div", { class: "clock-root clock-h" });
    root.style.setProperty("--clk-n", String(cities.length));
    const grid = el("div", { class: "clock-grid" });
    const cells = cities.map((c) => {
      const time = el("div", { class: "clock-time" });
      const temp = el("span", { class: "clock-temp" });
      const ico = el("span", { class: "clock-ico" });
      const hilo = el("span", { class: "clock-hilo" });
      const wx = el("div", { class: "clock-wx", role: "button", tabindex: "0", onclick: toggleUnit,
        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleUnit(); } } }, temp, ico, hilo);
      const cell = el("div", { class: "clock-city", "data-phase": "day" },
        el("div", { class: "clock-rule" }),
        el("div", { class: "clock-id" },
          time,
          el("div", { class: "clock-name", title: t(c.name, c.name_en) }, t(c.name, c.name_en)),
          el("div", { class: "clock-region" }, c.region)),
        wx);
      grid.append(cell);
      return { c, cell, time, wx, temp, ico, hilo, minute: "", phase: "", w: null as Weather | null };
    });
    root.append(grid);
    v.body.replaceChildren(root);

    // ---- ticking clocks
    let vertical = false;
    const paintTimes = () => {
      const now = new Date();
      for (const x of cells) {
        const [h, m, s] = hms(x.c.tz, now);
        const txt = vertical ? `${h}:${m}` : `${h}:${m}:${s}`;
        if (x.time.textContent !== txt) x.time.textContent = txt;
        if (x.minute !== m) {
          x.minute = m;
          x.time.title = `${t(x.c.name, x.c.name_en)} · ${longDate(x.c.tz, now)} · ${x.c.tz}`;
          const p = phase(Number(h));
          if (p !== x.phase) { x.phase = p; x.cell.dataset.phase = p; }
        }
      }
    };
    let timer = 0;
    const tick = () => {
      paintTimes();
      timer = window.setTimeout(tick, 1000 - (Date.now() % 1000) + 8);
    };

    // ---- weather strips
    const conv = (c: number | null) => (c == null ? null : unit === "F" ? (c * 9) / 5 + 32 : c);
    const whole = (c: number | null) => { const x = conv(c); return x == null ? "—" : String(Math.round(x) || 0); };
    let failed = false;
    const paintWeather = () => {
      for (const x of cells) {
        const w = x.w;
        const tv = conv(w?.temp ?? null);
        const hasTemp = tv != null;
        if (!w && !failed) {
          x.temp.replaceChildren();
          x.hilo.replaceChildren();
          x.ico.replaceWith((x.ico = icon(null)));
          continue;
        }
        x.temp.replaceChildren(...(hasTemp ? [vertical ? num(tv, 1) : whole(w!.temp), el("sup", {}, unit)] : ["—"]));
        x.ico.replaceWith((x.ico = icon(w?.icon ?? null)));
        x.hilo.replaceChildren(el("span", {}, `${t("Máx", "Hi")} ${whole(w?.hi ?? null)}`), el("span", {}, `${t("Mín", "Lo")} ${whole(w?.lo ?? null)}`));
        x.wx.classList.toggle("stale", hasTemp && !!w?.stale);
        const desc = w ? t(w.desc_pt ?? "", w.desc_en ?? "") : "";
        // Open-Meteo's "current" block is 15-minutely model data, so its time is a validity time, not an observation.
        x.wx.title = hasTemp
          ? [desc, `${t("Máx", "Hi")} ${whole(w!.hi)} · ${t("Mín", "Lo")} ${whole(w!.lo)} °${unit}`,
            w!.asof ? `${t("válido às", "as of")} ${w!.asof.slice(11, 16)} (${t("hora local", "local time")}) · ${t("modelo Open-Meteo", "Open-Meteo model")}` : "",
            w!.stale ? t("desatualizado", "stale") : "", "Weather data by Open-Meteo.com (CC BY 4.0)",
            t(`clique: °${unit === "C" ? "F" : "C"}`, `click: °${unit === "C" ? "F" : "C"}`)].filter(Boolean).join("\n")
          : t("Tempo indisponível", "Weather unavailable");
      }
    };

    // ---- fit to the panel
    const fit = () => {
      const w = v.body.clientWidth;
      const h = v.body.clientHeight;
      if (!w || !h) return;
      const fam = getComputedStyle(cells[0]?.time ?? root).fontFamily;
      const a = arrange(w, h, cities.length, widthScale(fam, "00:00:00"), widthScale(fam, "00:00"));
      root.style.setProperty("--clk-f", `${a.f.toFixed(2)}px`);
      root.style.setProperty("--clk-n", String(a.cols));
      if (a.vertical !== vertical) {
        vertical = a.vertical;
        root.classList.toggle("clock-v", vertical);
        root.classList.toggle("clock-h", !vertical);
        paintTimes();
        paintWeather();
      }
    };
    fit();
    paintTimes();
    tick();
    const ro = new ResizeObserver(() => fit());
    ro.observe(v.body);
    const refit = () => fit();  // a new Numbers font (FONTS) changes the time widths
    addEventListener(FONTS_CHANGED, refit);
    v.onDispose(() => { clearTimeout(timer); ro.disconnect(); removeEventListener(FONTS_CHANGED, refit); });

    const baseStatus = t("hora: relógio do computador + fusos IANA", "time: computer clock + IANA zones");
    v.status({ source: "Open-Meteo.com", base: [baseStatus, unknownNote].filter(Boolean).join(" · ") });
    v.setExport(() => ({
      name: "relogio_internacional",
      header: [t("Cidade", "City"), t("Região", "Region"), t("Fuso", "Time zone"), t("Hora local", "Local time"),
        `Temp °${unit}`, `${t("Máx", "Hi")} °${unit}`, `${t("Mín", "Lo")} °${unit}`, t("Tempo", "Weather"), t("Válido às (modelo)", "As of (model)"),
        t("Desatualizado", "Stale")],
      rows: cells.map((x) => {
        const [h, m, s] = hms(x.c.tz, new Date());
        const r1 = (c: number | null | undefined) => { const k = conv(c ?? null); return k == null ? null : Math.round(k * 10) / 10; };
        return [t(x.c.name, x.c.name_en), x.c.region, x.c.tz, `${h}:${m}:${s}`, r1(x.w?.temp), r1(x.w?.hi), r1(x.w?.lo),
          x.w ? t(x.w.desc_pt ?? "", x.w.desc_en ?? "") : null, x.w?.asof ?? null, x.w?.temp != null ? (x.w.stale ? t("sim", "yes") : t("não", "no")) : null];
      }),
    }));

    let lastIngested: string | null = null; // from the last answer that had weather
    let lastAttribution = "";
    const loadWeather = async () => {
      try {
        const d = await api<WeatherResp>(`/api/weather?${qs({ cities: cities.map((c) => c.id).join(",") })}`, { signal: v.signal });
        const byId = new Map(d.cities.map((r) => [r.id, r]));
        for (const x of cells) x.w = byId.get(x.c.id) ?? null;
        const any = d.cities.some((r) => r.temp != null);
        failed = !any;
        paintWeather();
        const attribution = `${d.attribution} (${d.license})`;
        if (any) { lastIngested = d.ingested_at; lastAttribution = attribution; }
        if (!any) {
          v.status({ source: "Open-Meteo.com", base: [`${t("tempo indisponível", "weather unavailable")}${d.error ? `: ${d.error}` : ""}`,
            t("relógios OK", "clocks OK"), unknownNote].filter(Boolean).join(" · "), badge: "error", badgeText: t("sem tempo", "no weather") });
          return;
        }
        const partial = d.cities.some((r) => r.temp == null);
        v.status({
          source: "Open-Meteo.com",
          ingested: d.ingested_at,
          base: [attribution, partial ? t("tempo parcial", "partial weather") : "", d.error ? `${t("erro", "error")}: ${d.error}` : "",
            baseStatus, unknownNote].filter(Boolean).join(" · "),
          ...freshness(d.ingested_at, 35, d.stale),
        });
      } catch (e) {
        if ((e as Error)?.name === "AbortError") return;
        const msg = `${(e as Error)?.message ?? e}`;
        if (cells.some((x) => x.w?.temp != null)) {
          // A later refresh failed (worker down, say): keep the last weather but mark it stale, as the worker's own
          // stale-cache path does, so hours-old temperatures never pass for current ones.
          for (const x of cells) if (x.w) x.w = { ...x.w, stale: true };
          paintWeather();
          v.status({ source: "Open-Meteo.com", ingested: lastIngested,
            base: [lastAttribution, `${t("falha ao atualizar o tempo", "weather refresh failed")}: ${msg}`, baseStatus, unknownNote].filter(Boolean).join(" · "),
            ...freshness(lastIngested, 35, true) });
          return;
        }
        failed = true;
        paintWeather();
        v.status({ source: "Open-Meteo.com", base: [`${t("tempo indisponível", "weather unavailable")}: ${msg}`,
          t("relógios OK", "clocks OK"), unknownNote].filter(Boolean).join(" · "), badge: "error", badgeText: t("sem tempo", "no weather") });
      }
    };
    paintWeather();
    await loadWeather();
    if (v.signal.aborted) return; // panel re-rendered meanwhile: its disposers already ran
    const wxTimer = window.setInterval(() => { void loadWeather(); }, REFRESH_MS);
    v.onDispose(() => clearInterval(wxTimer));
  },
});
