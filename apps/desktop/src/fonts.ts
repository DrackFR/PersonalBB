// User-supplied fonts, one per text role (FONTS). Proprietary terminal typefaces are not bundled; for each role the
// user can load a font file they are licensed to use (kept locally in IndexedDB, one record per role) or name a font
// already installed on the system. Applied through the --font-<role> variables that design/tokens.css composes into the
// role stacks (--sans, --stack-head, --stack-num, --stack-cmd, --fixed, --mono; which elements use which stack: "font
// roles" in design/base.css). An unset role inherits: default text falls back to the design's monospaced stack (the
// bundled JetBrains Mono), every other role to default text.
import { saveSettings, settings, type FontRole, type RoleFont } from "./state";

export type { FontRole, RoleFont } from "./state";
/** "prose" is the proportional face of the reading surfaces (news headlines, company descriptions, ASK answers):
 *  --font-prose-user here, composed into --font-prose by design/tokens.css (default: the bundled Inter, then the system
 *  UI stack); the Settings switch (settings.proseFont) puts them back in the monospaced default text. */
export const FONT_ROLES: readonly FontRole[] = ["body", "head", "num", "cmd", "fixed", "prose"];

/** Window event fired after the fonts change (here or in another window). CSS restyles the page by itself; canvas
 *  charts take their font when they are drawn, so main.ts redraws the panels that show one. */
export const FONTS_CHANGED = "pbb:fonts";
const announce = () => window.dispatchEvent(new Event(FONTS_CHANGED));

const DB = "pbb-fonts";
const STORE = "files";
/** IndexedDB key of the single font file stored by earlier versions; read as a fallback for the body role. */
const LEGACY_KEY = "user";
type FontRec = { name: string; data: ArrayBuffer };

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idb<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest): Promise<T> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const req = fn(db.transaction(STORE, mode).objectStore(STORE));
    req.onsuccess = () => resolve(req.result as T);
    req.onerror = () => reject(req.error);
  });
}

/** FontFace family registered for a role's uploaded file. */
const familyOf = (role: FontRole) => `PBB Font ${role}`;
/** Loaded FontFace per role, keyed by the stored file name so an unchanged choice is not parsed again. */
const faces = new Map<FontRole, { key: string; face: FontFace }>();

/** The role's current choice ("default" when unset). */
export function roleFont(role: FontRole): RoleFont {
  const c = settings.fonts?.[role];
  return c && (c.source === "file" || (c.source === "system" && c.name)) ? c : { source: "default", name: "" };
}

/** Body's file: its own record, else the legacy single-font record (copied to the body key on first read). */
async function readFile(role: FontRole): Promise<FontRec | undefined> {
  const rec = await idb<FontRec | undefined>("readonly", (s) => s.get(role));
  if (rec || role !== "body") return rec;
  const old = await idb<FontRec | undefined>("readonly", (s) => s.get(LEGACY_KEY));
  if (old) {
    try {
      await idb("readwrite", (s) => s.put(old, role));
    } catch {
      /* keep reading the legacy key */
    }
  }
  return old;
}

/** CSS family for a role's choice ('"Name"'), or "" to inherit. */
async function familyFor(role: FontRole): Promise<string> {
  const c = roleFont(role);
  if (c.source === "file") {
    try {
      const cached = faces.get(role);
      if (cached && cached.key === c.name) return `"${familyOf(role)}"`;
      const rec = await readFile(role);
      if (rec) {
        const face = new FontFace(familyOf(role), rec.data);
        await face.load();
        if (cached) document.fonts.delete(cached.face);
        document.fonts.add(face);
        faces.set(role, { key: c.name, face });
        return `"${familyOf(role)}"`;
      }
    } catch (e) {
      console.warn(`font load failed (${role})`, e);
    }
    return "";
  }
  return c.source === "system" ? `"${c.name.replace(/["\\]/g, "")}"` : "";
}

let applySeq = 0;

export async function applyFonts() {
  const root = document.documentElement;
  root.dataset.theme = settings.theme;
  const seq = ++applySeq;
  const fam = Object.fromEntries(await Promise.all(FONT_ROLES.map(async (r) => [r, await familyFor(r)] as const))) as Record<FontRole, string>;
  if (seq !== applySeq) return; // a newer call (another change) applies instead
  const set = (name: string, family: string) => root.style.setProperty(name, family ? `${family},` : " ");
  set("--font-body", fam.body);
  set("--font-head", fam.head);
  set("--font-num", fam.num);
  set("--font-cmd", fam.cmd);
  set("--font-prose-user", fam.prose);
  // Fixed: an unset role puts default text's choice ahead of the monospace stack (as the single --font-user did);
  // --mono (keys, boot splash) stays default text unless fixed is set.
  set("--font-fixed", fam.fixed || fam.body);
  set("--font-mono", fam.fixed);
  if (fam.fixed) root.dataset.fontFixed = "";
  else delete root.dataset.fontFixed;
  if (fam.body) root.dataset.fontBody = "";
  else delete root.dataset.fontBody;
  if (fam.num) root.dataset.fontNum = "";
  else delete root.dataset.fontNum;
  // Uploaded faces no longer chosen leave document.fonts (now that no variable names them).
  for (const [r, f] of faces) {
    if (roleFont(r).source !== "file") {
      document.fonts.delete(f.face);
      faces.delete(r);
    }
  }
  primeThemeFonts();
}

// Default stacks: both themes use the bundled JetBrains Mono (@font-face in shell/shell.css, files in public/fonts).
// CSS text swaps to it by itself when it arrives (font-display: swap), but canvas charts take their font when they are
// drawn, so once the faces have loaded the chart panels already on screen are redrawn (FONTS_CHANGED, as for a FONTS
// change). Loaded at most once per window.
const THEME_FACES = ['400 12px "PBB Terminal"', '600 12px "PBB Terminal"', '400 12px "JetBrains Mono PBB"', '500 12px "JetBrains Mono PBB"', '600 12px "JetBrains Mono PBB"'];
let themeFaces: "idle" | "loading" | "ready" = "idle";

function primeThemeFonts() {
  if (themeFaces !== "idle" || !document.fonts?.load) return;
  if (THEME_FACES.every((f) => document.fonts.check(f))) { themeFaces = "ready"; return; }
  themeFaces = "loading";
  // settled, not all: a computer without the terminal's fonts falls back and still redraws for the bundled ones
  void Promise.allSettled(THEME_FACES.map((f) => document.fonts.load(f))).then(() => {
    themeFaces = "ready";
    if (document.querySelector(".panel canvas")) announce();
  });
}

function setRole(role: FontRole, choice: RoleFont | null) {
  settings.fonts ??= {};
  if (choice) settings.fonts[role] = choice;
  else delete settings.fonts[role];
  saveSettings();
}

async function dropFile(role: FontRole) {
  try {
    await idb("readwrite", (s) => s.delete(role));
    if (role === "body") await idb("readwrite", (s) => s.delete(LEGACY_KEY));
  } catch {
    /* nothing stored */
  }
}

/** Forces the role's file to be read again (a new file may carry the same name); the old face is replaced on load. */
function staleFace(role: FontRole) {
  const f = faces.get(role);
  if (f) f.key = "";
}

export async function loadFontFile(role: FontRole, file: File) {
  const data = await file.arrayBuffer();
  // Validate before storing: FontFace rejects files that are not fonts.
  await new FontFace("pbb-probe", data).load();
  await idb("readwrite", (s) => s.put({ name: file.name, data }, role));
  staleFace(role);
  setRole(role, { source: "file", name: file.name });
  await applyFonts();
  announce();
}

export async function useSystemFont(role: FontRole, name: string) {
  const n = name.trim();
  if (roleFont(role).source === "file") await dropFile(role);
  setRole(role, n ? { source: "system", name: n } : null);
  await applyFonts();
  announce();
}

/** Back to the role's default (inherits). */
export async function resetFont(role: FontRole) {
  await dropFile(role);
  setRole(role, null);
  await applyFonts();
  announce();
}

/** Every other role back to default, so all of them follow the default-text choice. */
export async function applyBodyToAll() {
  for (const r of FONT_ROLES) if (r !== "body") { await dropFile(r); setRole(r, null); }
  await applyFonts();
  announce();
}

/** All roles back to the theme's fonts. */
export async function resetAllFonts() {
  for (const r of FONT_ROLES) await dropFile(r);
  settings.fonts = {};
  saveSettings();
  await applyFonts();
  announce();
}

// Another window of the app (a popped-out panel, a second Launchpad) changed the fonts: follow it here too. This also
// keeps this window from writing its old choice back the next time it saves its settings.
window.addEventListener("storage", (e) => {
  if (e.key !== "pbb.settings" || !e.newValue) return;
  let fonts: unknown;
  try {
    fonts = JSON.parse(e.newValue)?.fonts;
  } catch {
    return;
  }
  if (!fonts || typeof fonts !== "object" || JSON.stringify(fonts) === JSON.stringify(settings.fonts ?? {})) return;
  settings.fonts = fonts as typeof settings.fonts;
  for (const r of FONT_ROLES) staleFace(r); // the other window may have stored a new file under the same name
  void applyFonts().then(announce);
});

/** Whether an installed font answers to this name. document.fonts.check alone says true for any local name in Chrome,
 *  so the text is also measured against the three generic families: a real font changes the width of at least one. */
export function fontAvailable(name: string): boolean {
  const n = name.replace(/["\\]/g, "");
  if (!document.fonts.check(`12px "${n}"`)) return false;
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return true;
  const text = "mmmmmmmmmmlli 0123456789 WQ@";
  return ["monospace", "serif", "sans-serif"].some((base) => {
    ctx.font = `48px ${base}`;
    const w = ctx.measureText(text).width;
    ctx.font = `48px "${n}", ${base}`;
    return ctx.measureText(text).width !== w;
  });
}
