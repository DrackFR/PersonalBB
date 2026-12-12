// TV — Live TV: a stream in the workspace, on channels the user put there. Nothing is bundled and nothing is curated:
// a channel is a name and a link, kept in localStorage `pbb.tv.channels` (synced with the account, sync.ts).
// Three kinds of link: an HLS stream (any .m3u8; WebView2/Chromium plays HLS natively in <video>, no library), a
// YouTube video, or a YouTube channel (`@handle`, or its page). A channel is stored as the handle, not as the video it
// happened to show: the worker asks YouTube what is live each time the channel is opened (/api/tv/resolve, livetv.py),
// so a saved channel does not go dark when the broadcast it was showing ends.
// The panel gives the rest: resize it, put it in a corner, pop it out (⧉) into a window on a second screen.
// Two views in the panel body: the player (channel picker + "Manage channels") and the channel settings.
import "./tv.css";
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import { load, save } from "../state";
import { openExternal } from "../update";
import type { View } from "../types";
import { el } from "../ui";

export type Kind = "hls" | "ytvideo" | "ytchannel";
export interface Channel { id: string; name: string; kind: Kind; link: string }
interface Resolved { ref: string; channel_url: string; status: "live" | "upcoming" | "offline"; video_id: string | null;
                     title: string | null; channel: string | null; checked_at: string }

const KEY = "pbb.tv.channels";
const LAST = "pbb.tv.last";
const SAVED = "pbb-tv-saved"; // window event after Save
export const MAX = 64;

const KIND_LABEL: Record<Kind, [string, string]> = {
  hls: ["HLS", "HLS"],
  ytvideo: ["Vídeo do YouTube", "YouTube video"],
  ytchannel: ["Canal do YouTube", "YouTube channel"],
};
const kindLabel = (k: Kind) => t(...KIND_LABEL[k]);

// ---------------------------------------------------------------- links

const YT_HOSTS = /^(?:www\.|m\.|music\.)?(?:youtube\.com|youtube-nocookie\.com)$/i;
const HANDLE = /^@[\p{L}\p{N}._\-]{3,100}$/u;

function asUrl(s: string): URL | null {
  try {
    const u = new URL(/^[a-z][a-z0-9+.\-]*:\/\//i.test(s) ? s : `https://${s}`);
    return u.protocol === "https:" || u.protocol === "http:" ? u : null;
  } catch { return null; }
}

/** The 11-character id of a YouTube video link (watch?v=, youtu.be/, /live/, /embed/, /shorts/), else null. */
export function ytVideoId(link: string): string | null {
  const s = link.trim();
  if (/^[\w-]{11}$/.test(s) && !s.startsWith("@")) return null; // a bare id is too ambiguous to guess
  const u = asUrl(s);
  if (!u) return null;
  const host = u.hostname.toLowerCase();
  let id: string | null = null;
  if (host === "youtu.be") id = u.pathname.split("/")[1] ?? null;
  else if (YT_HOSTS.test(host)) {
    const p = u.pathname.split("/").filter(Boolean);
    if (p[0] === "watch") id = u.searchParams.get("v");
    else if (["live", "embed", "shorts", "v"].includes(p[0] ?? "")) id = p[1] ?? null;
  }
  return id && /^[\w-]{11}$/.test(id) ? id : null;
}

/** A YouTube channel reference ("@handle", or a channel page: /@handle, /channel/UC…, /c/…, /user/…), else null. */
export function ytChannelRef(link: string): string | null {
  const s = link.trim();
  if (HANDLE.test(s)) return s;
  const u = asUrl(s);
  if (!u || !YT_HOSTS.test(u.hostname)) return null;
  const p = u.pathname.split("/").filter(Boolean).map((x) => { try { return decodeURIComponent(x); } catch { return x; } });
  if (p[0] && HANDLE.test(p[0])) return p[0];
  if (p[0] === "channel" && /^UC[\w-]{22}$/.test(p[1] ?? "")) return `channel/${p[1]}`;
  if ((p[0] === "c" || p[0] === "user") && /^[\p{L}\p{N}._\-]{1,100}$/u.test(p[1] ?? "")) return `${p[0]}/${p[1]}`;
  return null;
}

/** The kind a link is, as typed; null when it is none of the three. */
export function detectKind(link: string): Kind | null {
  const s = link.trim();
  if (!s) return null;
  if (ytVideoId(s)) return "ytvideo";
  if (ytChannelRef(s)) return "ytchannel";
  const u = asUrl(s);
  if (!u || !u.hostname.includes(".") && u.hostname !== "localhost") return null;
  if (YT_HOSTS.test(u.hostname) || u.hostname === "youtu.be") return null; // a YouTube page that is neither
  return "hls"; // any other http(s) link: an HLS stream (most end in .m3u8, some do not)
}

/** Why `link` does not work as `kind` (null = it does). */
export function linkProblem(kind: Kind, link: string): string | null {
  const s = link.trim();
  if (!s) return t("Falta o link.", "The link is missing.");
  if (kind === "ytvideo" && !ytVideoId(s)) return t("Não é um link de vídeo do YouTube.", "Not a YouTube video link.");
  if (kind === "ytchannel" && !ytChannelRef(s)) return t("Não é um canal do YouTube (@handle ou a página do canal).", "Not a YouTube channel (@handle or the channel page).");
  if (kind === "hls") {
    const u = asUrl(s);
    if (!u || !/^https?:\/\//i.test(s)) return t("Um stream HLS é um link http(s)://…m3u8.", "An HLS stream is an http(s)://…m3u8 link.");
    if (YT_HOSTS.test(u.hostname) || u.hostname === "youtu.be") return t("Link do YouTube: escolha o tipo vídeo ou canal.", "YouTube link: pick the video or channel type.");
  }
  return null;
}

// ---------------------------------------------------------------- storage

const newId = () => Math.random().toString(36).slice(2, 10);

export function loadChannels(): Channel[] {
  const raw = load<unknown>(KEY, []);
  if (!Array.isArray(raw)) return [];
  const out: Channel[] = [];
  for (const c of raw) {
    if (!c || typeof c !== "object") continue;
    const { id, name, kind, link } = c as Record<string, unknown>;
    if (typeof name !== "string" || typeof link !== "string" || !["hls", "ytvideo", "ytchannel"].includes(kind as string)) continue;
    out.push({ id: typeof id === "string" && id ? id : newId(), name, kind: kind as Kind, link });
  }
  return out.slice(0, MAX);
}
const saveChannels = (list: Channel[]) => save(KEY, list.map(({ id, name, kind, link }) => ({ id, name, kind, link })));

/** The channel a panel shows: the one named in its tails, else the last one picked, else the first. */
function pick(list: Channel[], tails: string[]): Channel | null {
  const want = tails.join(" ").trim().toLowerCase();
  if (want) {
    const hit = list.find((c) => c.name.trim().toLowerCase() === want);
    if (hit) return hit;
  }
  const last = load<string>(LAST, "");
  return list.find((c) => c.id === last) ?? list[0] ?? null;
}

// ---------------------------------------------------------------- icons (16-unit grid, as the panel glyphs)

const GLYPH: Record<string, string> = {
  up: '<path d="M4 10l4-4 4 4"/>',
  down: '<path d="M4 6l4 4 4-4"/>',
  trash: '<path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5M7 7v4M9 7v4"/>',
  tv: '<rect x="2" y="3.5" width="12" height="8" rx="1"/><path d="M6 14h4M8 11.5V14"/>',
};
function glyph(name: string, size = 15): HTMLElement {
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false">${GLYPH[name]}</svg>`;
  return s;
}

// ---------------------------------------------------------------- player

/** Per panel: the number of the current paint (a resolve that comes back after the user moved on is dropped) and how
 *  to stop what is playing (the panel body is repainted in place: settings, Save, Check again). */
const paints = new WeakMap<View, number>();
const stops = new WeakMap<View, () => void>();
function nextPaint(v: View): () => boolean {
  stops.get(v)?.();
  stops.delete(v);
  const n = (paints.get(v) ?? 0) + 1;
  paints.set(v, n);
  return () => !v.signal.aborted && paints.get(v) === n;
}

function ytFrame(id: string, title: string): HTMLIFrameElement {
  return el("iframe", {
    class: "tv-frame",
    src: `https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}?autoplay=1&playsinline=1&rel=0`,
    title,
    allow: "autoplay; encrypted-media; picture-in-picture; fullscreen",
    allowfullscreen: "",
    referrerpolicy: "strict-origin-when-cross-origin",
  });
}

function message(stage: HTMLElement, title: string, detail: string, ...actions: HTMLElement[]) {
  stage.replaceChildren(el("div", { class: "tv-msg" }, glyph("tv", 28), el("div", { class: "tv-msg-t" }, title),
    detail ? el("div", { class: "tv-msg-d" }, detail) : null, actions.length ? el("div", { class: "tv-msg-a" }, actions) : null));
}

function playHls(v: View, stage: HTMLElement, ch: Channel) {
  const video = el("video", { class: "tv-video", controls: "", autoplay: "", playsinline: "" }) as HTMLVideoElement;
  if (!video.canPlayType("application/vnd.apple.mpegurl")) {
    message(stage, t("Este WebView não toca HLS", "This WebView cannot play HLS"),
      t("O Microsoft Edge WebView2 toca streams HLS a partir da versão 142; atualize-o pelo Windows Update.",
        "Microsoft Edge WebView2 plays HLS streams from version 142; update it through Windows Update."));
    v.status({ source: "HLS", base: t("HLS não suportado", "HLS not supported"), badge: "error" });
    return;
  }
  stage.replaceChildren(video);
  const retry = () => void show(v);
  video.addEventListener("error", () => {
    const code = video.error?.code;
    message(stage, t("O stream não abriu", "The stream did not open"),
      code === 4 ? t("O link não é um stream que o player reconheça, ou o servidor recusou o pedido.", "The link is not a stream the player recognises, or the server refused it.")
                 : t("Falha de rede ou o stream caiu.", "Network error, or the stream went down."),
      el("button", { type: "button", class: "btn sm", onclick: retry }, t("Tentar de novo", "Try again")));
    v.status({ source: "HLS", base: `${ch.name} · ${t("erro", "error")} ${code ?? ""}`.trim(), badge: "error", badgeText: t("fora do ar", "off air") });
  });
  video.addEventListener("playing", () => v.status({ source: "HLS", base: ch.name, badge: "fresh", badgeText: t("ao vivo", "live") }));
  video.src = ch.link.trim();
  // Autoplay with sound may be refused before the user touched the page: then start muted (the controls unmute).
  video.play().catch(() => { video.muted = true; void video.play().catch(() => { /* the error event reports it */ }); });
  stops.set(v, () => { video.pause(); video.removeAttribute("src"); video.load(); }); // a detached <video> keeps playing
  v.status({ source: "HLS", base: `${ch.name} · ${t("conectando…", "connecting…")}` });
}

async function playChannel(v: View, stage: HTMLElement, ch: Channel, alive: () => boolean) {
  const ref = ytChannelRef(ch.link) ?? ch.link.trim();
  message(stage, t("Perguntando ao canal o que está ao vivo…", "Asking the channel what is live…"), ref);
  v.status({ source: "YouTube", base: `${ref} · ${t("consultando", "checking")}` });
  let d: Resolved;
  try {
    d = await api<Resolved>(`/api/tv/resolve?${qs({ ref })}`, { signal: v.signal });
  } catch (e) {
    if ((e as Error)?.name === "AbortError" || !alive()) return;
    message(stage, t("Não foi possível consultar o canal", "Could not check the channel"), `${(e as Error)?.message ?? e}`,
      el("button", { type: "button", class: "btn sm", onclick: () => void show(v) }, t("Tentar de novo", "Try again")));
    v.status({ source: "YouTube", base: t("falha na consulta", "check failed"), badge: "error" });
    return;
  }
  if (!alive()) return;
  const open = el("button", { type: "button", class: "btn sm ghost", onclick: () => void openExternal(d.channel_url) }, t("Abrir no YouTube ↗", "Open on YouTube ↗"));
  if (!d.video_id) {
    message(stage, t(`${d.ref} não está ao vivo agora`, `${d.ref} is not live right now`),
      t("Nada no ar neste canal. Tente de novo mais tarde.", "Nothing on air on this channel. Try again later."),
      el("button", { type: "button", class: "btn sm", onclick: () => void show(v) }, t("Verificar de novo", "Check again")), open);
    v.status({ source: "YouTube", ingested: d.checked_at, base: `${d.ref} · ${t("fora do ar", "off air")}`, badge: "stale", badgeText: t("fora do ar", "off air") });
    return;
  }
  stage.replaceChildren(ytFrame(d.video_id, d.title ?? ch.name));
  const live = d.status === "live";
  v.status({ source: "YouTube", ingested: d.checked_at,
    base: [d.channel ?? d.ref, d.title, live ? "" : t("agendado", "scheduled")].filter(Boolean).join(" · "),
    badge: live ? "fresh" : "stale", badgeText: live ? t("ao vivo", "live") : t("em breve", "upcoming") });
}

function playVideo(v: View, stage: HTMLElement, ch: Channel) {
  const id = ytVideoId(ch.link);
  if (!id) {
    message(stage, t("Link de vídeo inválido", "Invalid video link"), ch.link);
    return;
  }
  stage.replaceChildren(ytFrame(id, ch.name));
  v.status({ source: "YouTube", base: `${ch.name} · ${t("vídeo salvo", "saved video")}` });
}

// ---------------------------------------------------------------- settings

function settingsView(v: View, done: () => void) {
  nextPaint(v); // stops the player; a channel check still running is dropped
  const draft: Channel[] = loadChannels().map((c) => ({ ...c }));
  v.tool.replaceChildren();
  v.subtitle(t("Configurações", "Settings"));
  const count = el("span", { class: "tv-count" });
  const rows = el("div", { class: "tv-rows", role: "rowgroup" });
  const err = el("div", { class: "tv-err", role: "alert" });
  const saveBtn = el("button", { type: "button", class: "btn primary" }, t("Salvar", "Save")) as HTMLButtonElement;

  const kindSelect = (value: Kind, onchange: (k: Kind) => void) => {
    const s = el("select", { class: "field tv-kind", "aria-label": t("Tipo", "Type") },
      (Object.keys(KIND_LABEL) as Kind[]).map((k) => el("option", { value: k }, kindLabel(k)))) as HTMLSelectElement;
    s.value = value;
    s.addEventListener("change", () => onchange(s.value as Kind));
    return s;
  };
  const iconBtn = (name: string, label: string, disabled: boolean, onclick: () => void) =>
    el("button", { type: "button", class: "ibtn", title: label, "aria-label": label, disabled: disabled || undefined, onclick }, glyph(name));

  const validate = (): boolean => {
    let ok = true;
    rows.querySelectorAll<HTMLElement>(".tv-row").forEach((row, i) => {
      const c = draft[i];
      const nameBad = !c.name.trim();
      const linkBad = linkProblem(c.kind, c.link);
      row.querySelector(".tv-name")?.classList.toggle("bad", nameBad);
      const link = row.querySelector<HTMLInputElement>(".tv-link");
      link?.classList.toggle("bad", !!linkBad);
      if (link) link.title = linkBad ?? t("Passe o mouse ou clique para ver o link", "Hover or click to see the link");
      if (nameBad || linkBad) ok = false;
    });
    const names = draft.map((c) => c.name.trim().toLowerCase());
    const dup = names.find((n, i) => n && names.indexOf(n) !== i);
    err.textContent = !ok ? t("Corrija os campos marcados.", "Fix the marked fields.")
      : dup ? t(`Dois canais com o nome "${dup}".`, `Two channels named "${dup}".`) : "";
    return ok && !dup;
  };

  const paint = () => {
    count.textContent = `${t("Canais", "Channels")} — ${draft.length} ${t("de", "of")} ${MAX}`;
    rows.replaceChildren(...draft.map((c, i) => {
      const name = el("input", { class: "field tv-name", value: c.name, maxlength: "40", "aria-label": t("Nome", "Name"),
        oninput: (e: Event) => { c.name = (e.target as HTMLInputElement).value; validate(); } });
      const link = el("input", { class: "field tv-link", value: c.link, spellcheck: "false", autocomplete: "off", "aria-label": t("Link", "Link"),
        oninput: (e: Event) => { c.link = (e.target as HTMLInputElement).value; validate(); } });
      return el("div", { class: "tv-row", role: "row" }, name,
        kindSelect(c.kind, (k) => { c.kind = k; validate(); }), link,
        el("div", { class: "tv-acts" },
          iconBtn("up", t("Subir", "Move up"), i === 0, () => { [draft[i - 1], draft[i]] = [draft[i], draft[i - 1]]; paint(); }),
          iconBtn("down", t("Descer", "Move down"), i === draft.length - 1, () => { [draft[i + 1], draft[i]] = [draft[i], draft[i + 1]]; paint(); }),
          iconBtn("trash", t("Remover", "Remove"), false, () => { draft.splice(i, 1); paint(); })));
    }));
    addName.disabled = addLink.disabled = draft.length >= MAX;
    refreshAdd();
    validate();
  };

  // Add row: name, link, the detected type, Add.
  const addName = el("input", { class: "field", placeholder: t("Nome", "Name"), maxlength: "40", "aria-label": t("Nome do novo canal", "New channel name") }) as HTMLInputElement;
  const addLink = el("input", { class: "field", placeholder: t("https://…  ou @handle", "https://…  or @handle"), spellcheck: "false", autocomplete: "off",
    "aria-label": t("Link do novo canal", "New channel link") }) as HTMLInputElement;
  const addKind = el("span", { class: "tv-detected" }, "—");
  const addBtn = el("button", { type: "button", class: "btn ghost" }, t("Adicionar", "Add")) as HTMLButtonElement;
  const refreshAdd = () => {
    const k = detectKind(addLink.value);
    addKind.textContent = k ? kindLabel(k) : "—";
    addBtn.disabled = draft.length >= MAX || !k || !addName.value.trim();
  };
  const add = () => {
    refreshAdd();
    const k = detectKind(addLink.value);
    if (addBtn.disabled || !k) return;
    draft.push({ id: newId(), name: addName.value.trim(), kind: k, link: addLink.value.trim() });
    addName.value = addLink.value = "";
    paint();
    addName.focus();
  };
  for (const inp of [addName, addLink]) {
    inp.addEventListener("input", refreshAdd);
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
  }
  addBtn.addEventListener("click", add);

  saveBtn.addEventListener("click", () => {
    if (!validate()) return;
    saveChannels(draft.map((c) => ({ ...c, name: c.name.trim(), link: c.link.trim() })));
    dispatchEvent(new Event(SAVED)); // every TV panel of this window re-renders (this one included)
  });

  v.body.replaceChildren(el("div", { class: "tv-settings" },
    el("div", { class: "sect" }, t("Configurações da TV ao vivo", "Live TV settings")),
    el("div", { class: "tv-set-body" },
      count,
      el("p", { class: "tv-help" },
        t("Cole um stream ", "Paste an "), el("code", {}, ".m3u8"),
        t(", um link de vídeo do YouTube ou um canal do YouTube — ", " stream, a YouTube video link, or a YouTube channel — "),
        el("code", {}, "@handle"),
        t(" ou a página dele. Um canal busca o que estiver ao vivo cada vez que você o abre, então não fica velho como um link de vídeo salvo.",
          " or its page. A channel finds whatever is live each time you open it, so it does not go stale the way a saved video link does.")),
      el("div", { class: "tv-table", role: "table" },
        el("div", { class: "tv-head", role: "row" },
          el("span", { class: "cap" }, t("Nome", "Name")), el("span", { class: "cap" }, t("Tipo", "Type")), el("span", { class: "cap" }, t("Link", "Link")), el("span")),
        rows,
        el("div", { class: "tv-add" }, addName, addLink, addKind, addBtn)),
      err),
    el("div", { class: "tv-foot" },
      el("button", { type: "button", class: "btn ghost", onclick: done }, t("Cancelar", "Cancel")), saveBtn)));
  paint();
  (draft.length ? null : addName)?.focus();
  v.status({ source: "TV", base: t("nada vem incluído: só os canais que você adiciona", "nothing is bundled: only the channels you add") });
}

// ---------------------------------------------------------------- the function

/** The panel calls this once per show (new channel, workspace switch…). */
async function render(v: View): Promise<void> {
  // Channels saved in another window (a popped-out TV) or by another TV panel here: show the new list.
  const onStorage = (e: StorageEvent) => { if (e.key === KEY && !v.signal.aborted) void show(v); };
  const onSaved = () => { if (!v.signal.aborted) void show(v); };
  addEventListener("storage", onStorage);
  addEventListener(SAVED, onSaved);
  v.onDispose(() => { removeEventListener("storage", onStorage); removeEventListener(SAVED, onSaved); nextPaint(v); });
  v.tabMenu?.(() => [{ label: t("Gerenciar canais…", "Manage channels…"), run: () => settingsView(v, () => void show(v)) }]);
  await show(v);
}

/** Player view (or the empty state), painted in place. */
async function show(v: View): Promise<void> {
  const alive = nextPaint(v);
  const list = loadChannels();
  const openSettings = () => settingsView(v, () => void show(v));

  if (!list.length) {
    v.tool.replaceChildren();
    v.subtitle("");
    v.body.replaceChildren(el("div", { class: "empty tv-empty" },
      t("Nenhum canal ainda. A TV ao vivo toca só os canais que você adicionar: um stream HLS (.m3u8), um vídeo ou um canal do YouTube (@handle).",
        "No channels yet. Live TV plays only the channels you add: an HLS stream (.m3u8), a YouTube video or a YouTube channel (@handle)."),
      el("div", { class: "ex" }, el("button", { type: "button", class: "btn primary sm", onclick: openSettings }, t("Adicionar canais", "Add channels")))));
    v.status({ source: "TV", base: t("nenhum canal", "no channels") });
    return;
  }

  const ch = pick(list, v.ctx.tails)!;
  save(LAST, ch.id);
  const picker = el("select", { class: "field tv-pick", "aria-label": t("Canal", "Channel") },
    list.map((c) => el("option", { value: c.id }, c.name))) as HTMLSelectElement;
  picker.value = ch.id;
  picker.addEventListener("change", () => {
    const next = list.find((c) => c.id === picker.value);
    if (!next) return;
    save(LAST, next.id);
    v.retail(next.name.trim().split(/\s+/)); // the panel (and its saved workspace) remembers the channel by name
  });
  v.tool.replaceChildren(picker, el("span", { class: "tb-spacer" }),
    el("button", { type: "button", class: "btn ghost tv-manage", onclick: openSettings }, t("Gerenciar canais", "Manage channels")));
  v.subtitle(ch.name);

  const stage = el("div", { class: "tv-stage" });
  v.body.replaceChildren(stage);
  if (ch.kind === "hls") playHls(v, stage, ch);
  else if (ch.kind === "ytvideo") playVideo(v, stage, ch);
  else await playChannel(v, stage, ch, alive);

}

register({
  name: "TV",
  title: ["TV ao vivo", "Live TV"],
  aliases: ["LIVETV"],
  usage: "TV [canal]",
  help: [
    "TV ao vivo no workspace, nos canais que você mesmo coloca. Nada vem incluído e nada é curado: dê um nome e um link a um canal (Gerenciar canais) e ele aparece no seletor; até 64 canais, sincronizados com a conta. Três tipos de link: um stream HLS (qualquer .m3u8), um vídeo do YouTube, ou um canal do YouTube como @SkyNews (ou a página do canal). Um canal fica salvo como o handle, não como o vídeo que mostrava: ao abrir, o PersonalBB pergunta ao canal o que está ao vivo naquele momento, então o canal não apaga quando a transmissão salva termina. TV <nome> abre aquele canal. Redimensione o painel, ponha num canto do workspace ou destaque-o (⧉) numa janela própria em outra tela.",
    "Live TV in the workspace, on channels you put there yourself. Nothing is bundled and nothing is curated: give a channel a name and a link (Manage channels) and it is in the picker; up to 64 channels, synced with the account. Three kinds of link work: an HLS stream (any .m3u8), a YouTube video, or a YouTube channel handle like @SkyNews (or the channel page). A handle is stored as a handle, not as whatever it happened to be showing: PersonalBB asks the channel what is live at the moment you open it, so a channel does not go dark when the broadcast you saved has ended. TV <name> opens that channel. Resize the panel, put it in a corner of the workspace, or pop it out (⧉) into its own window on a second screen.",
  ],
  // not the bare `render`: the build reads this call for metadata (scripts/fn-meta.mjs) and would pull the whole
  // module into the boot chunk to evaluate a shorthand reference
  render: (v) => render(v),
});
