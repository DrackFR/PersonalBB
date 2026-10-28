// User-supplied fonts. Proprietary terminal typefaces are not bundled; the user
// can load a font file they are licensed to use (kept locally in IndexedDB) or
// name a font already installed on the system. Applied through --font-user.
import { saveSettings, settings } from "./state";

const DB = "pbb-fonts";
const STORE = "files";
const FAMILY = "PBB User Font";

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

function setVar(stack: string) {
  document.documentElement.style.setProperty("--font-user", stack ? `${stack},` : " ");
}

export async function applyFonts() {
  document.documentElement.dataset.theme = settings.theme;
  if (settings.fontSource === "file") {
    try {
      const rec = await idb<{ name: string; data: ArrayBuffer } | undefined>("readonly", (s) => s.get("user"));
      if (rec) {
        const face = new FontFace(FAMILY, rec.data);
        await face.load();
        document.fonts.add(face);
        setVar(`"${FAMILY}"`);
        return;
      }
    } catch (e) {
      console.warn("font load failed", e);
    }
  }
  setVar(settings.fontSource === "system" && settings.fontName ? `"${settings.fontName.replace(/"/g, "")}"` : "");
}

export async function loadFontFile(file: File) {
  const data = await file.arrayBuffer();
  // Validate before storing: FontFace rejects files that are not fonts.
  await new FontFace("pbb-probe", data).load();
  await idb("readwrite", (s) => s.put({ name: file.name, data }, "user"));
  settings.fontSource = "file";
  settings.fontName = file.name;
  saveSettings();
  await applyFonts();
}

export async function useSystemFont(name: string) {
  settings.fontSource = name.trim() ? "system" : "default";
  settings.fontName = name.trim();
  saveSettings();
  await applyFonts();
}

export async function resetFont() {
  try {
    await idb("readwrite", (s) => s.delete("user"));
  } catch {
    /* nothing stored */
  }
  settings.fontSource = "default";
  settings.fontName = "";
  saveSettings();
  await applyFonts();
}

export function fontAvailable(name: string): boolean {
  return document.fonts.check(`12px "${name}"`);
}
