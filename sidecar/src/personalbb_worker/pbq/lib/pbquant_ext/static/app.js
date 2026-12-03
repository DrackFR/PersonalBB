// PBQuant Desktop shell: entry point. Applies the theme and language, loads the strings, then routes.
import { applyPrefs, loadStrings } from "./core.js";
import { route } from "./chrome.js";
import { applyFont, loadFont } from "./fonts.js";

applyPrefs();
applyFont();
// The terminal opens the shell with the login token (and lang/theme) in the query string. Jupyter has turned the token
// into a login cookie by now: take it out of the address bar so it is not copied, bookmarked or shown.
{
  const u = new URL(location.href);
  let changed = false;
  for (const k of ["token", "lang", "theme"]) if (u.searchParams.has(k)) { u.searchParams.delete(k); changed = true; }
  if (changed) history.replaceState(history.state, "", u.pathname + (u.search === "?" ? "" : u.search) + u.hash);
}
try {
  try { await loadFont(); } catch (e) { console.warn("PBQuant: could not read the saved font:", e && e.message); }
  await loadStrings();
  window.addEventListener("popstate", () => route());
  await route();
} catch (e) {
  const root = document.getElementById("app");
  root.textContent = "";
  const p = document.createElement("p");
  p.className = "boot-error";
  p.textContent = "PBQuant Desktop: " + (e && e.message ? e.message : String(e));
  root.append(p);
  console.error(e);
}
