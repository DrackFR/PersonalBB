// Marks: country flags and company logos shown beside a code or ticker (CAL, CROSS, WEI, CENB, ERN, DES…).
// They are decoration only: the code / ticker stays as text next to them (exports and CSV unchanged), images have
// alt="", and every mark has a fixed box so nothing shifts when it loads or fails.
//
// Flags: SVGs from flag-icons (MIT, docs/dependencies.md) copied into public/flags/<cc>.svg — only the codes those
//   screens show (FLAG_CODES). An unknown code gets its two letters in a muted bordered box of the same size.
// Logos: GET /api/logo/<ticker> (the worker fetches and caches the image brapi publishes; the UI never calls a
//   provider). Fetched as a blob like the KRNS thumbnails (the window CSP allows blob: images and the worker in
//   connect-src), only for B3-shaped tickers (brapi covers nothing else), when the mark scrolls into view, a few at a
//   time. A miss or any error leaves the initials badge.
import { API_BASE } from "../api";
import "./marks.css";

/** ISO-2 codes (plus eu) with an SVG in public/flags/. Keep in step with the files and docs/dependencies.md. */
export const FLAG_CODES: ReadonlySet<string> = new Set([
  "ae", "ar", "at", "au", "be", "br", "ca", "ch", "cl", "cn", "co", "cz", "de", "dk", "eg", "es", "eu", "fi", "fr", "gb",
  "gr", "hk", "hu", "id", "ie", "il", "in", "is", "it", "jp", "kr", "kw", "mx", "my", "nl", "no", "nz", "ph", "pl", "pt",
  "ro", "ru", "sa", "se", "sg", "sk", "th", "tr", "tw", "us", "vn", "za",
]);

/** Currency and region codes the screens use, to their flag. */
const ALIAS: Record<string, string> = {
  USD: "us", EUR: "eu", GBP: "gb", JPY: "jp", CHF: "ch", CAD: "ca", AUD: "au", NZD: "nz", DKK: "dk", NOK: "no",
  SEK: "se", CNY: "cn", CNH: "cn", HKD: "hk", INR: "in", KRW: "kr", SGD: "sg", ZAR: "za", TRY: "tr", MXN: "mx",
  BRL: "br", CZK: "cz", HUF: "hu", IDR: "id", ILS: "il", ISK: "is", MYR: "my", PHP: "ph", PLN: "pl", RON: "ro",
  THB: "th", ARS: "ar", CLP: "cl", COP: "co", TWD: "tw",
  UK: "gb", EZ: "eu", EA: "eu", EMU: "eu",
};

/** The flag file code for an ISO-2 country, a currency or a region code; null when there is no flag for it. */
export function flagCode(code: string | null | undefined): string | null {
  const c = String(code ?? "").trim().toUpperCase();
  if (ALIAS[c]) return ALIAS[c];
  const lc = c.toLowerCase();
  return /^[a-z]{2}$/.test(lc) && FLAG_CODES.has(lc) ? lc : null;
}

function flagFallback(code: string, title?: string): HTMLElement {
  const s = document.createElement("span");
  s.className = "flag flag-x";
  s.textContent = code.replace(/[^A-Za-z]/g, "").slice(0, 2).toUpperCase();
  s.setAttribute("aria-hidden", "true");
  if (title) s.title = title;
  return s;
}

/** 20×15 country flag; unknown code → its two letters in a muted bordered box of the same size. */
export function flag(code: string, title?: string): HTMLElement {
  const cc = flagCode(code);
  if (!cc) return flagFallback(String(code ?? ""), title);
  const img = document.createElement("img");
  img.className = "flag";
  img.src = `/flags/${cc}.svg`;
  img.width = 20;
  img.height = 15;
  img.loading = "lazy";
  img.decoding = "async";
  img.alt = "";
  img.draggable = false;
  if (title) img.title = title;
  img.addEventListener("error", () => img.replaceWith(flagFallback(String(code ?? ""), title)), { once: true });
  return img;
}

/** A mark and its text in one inline row: `flagged("US")` → [flag] US; `{ after: true }` → US [flag]. */
export function withMark(mark: HTMLElement, text: string, opts: { after?: boolean; cls?: string } = {}): HTMLElement {
  const s = document.createElement("span");
  s.className = `mk${opts.cls ? ` ${opts.cls}` : ""}`;
  const txt = document.createElement("span");
  txt.className = "mk-t";
  txt.textContent = text;
  if (opts.after) s.append(txt, mark);
  else s.append(mark, txt);
  return s;
}

export const flagged = (code: string, text = code, opts: { after?: boolean; title?: string; cls?: string } = {}) =>
  withMark(flag(code, opts.title), text, opts);

// ------------------------------------------------------------------ logos

/** Ticker shapes brapi has logos for (B3 codes: PETR4, TAEE11, AAPL34…); the worker checks the same. */
const B3_TICKER = /^[A-Z]{4}\d{1,2}[A-Z]?$/;
const MAX_PARALLEL = 4;
const urls = new Map<string, Promise<string | null>>();
const waiting: (() => void)[] = [];
let running = 0;

const logoKey = (ticker: string) => String(ticker ?? "").trim().toUpperCase().replace(/\.SA$/, "");

function slot<T>(job: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const go = () => {
      running++;
      job().then(resolve, reject).finally(() => {
        running--;
        waiting.shift()?.();
      });
    };
    if (running < MAX_PARALLEL) go();
    else waiting.push(go);
  });
}

/** Blob URL of the ticker's logo, or null (no logo, not a B3 ticker, worker unreachable). One fetch per ticker per
 *  session; a failure other than 404 is forgotten so a later render tries again. */
export function logoUrl(ticker: string): Promise<string | null> {
  const key = logoKey(ticker);
  if (!B3_TICKER.test(key)) return Promise.resolve(null);
  let p = urls.get(key);
  if (!p) {
    p = slot(() => fetch(`${API_BASE}/api/logo/${encodeURIComponent(key)}`))
      .then(async (r) => {
        if (r.ok) return URL.createObjectURL(await r.blob());
        if (r.status === 404) return null; // brapi has no logo for it: remembered for the session
        throw new Error(`HTTP ${r.status}`); // busy / offline: tried again on a later render
      })
      .catch(() => {
        urls.delete(key);
        return null;
      });
    urls.set(key, p);
  }
  return p;
}

const initials = (ticker: string) => logoKey(ticker).replace(/[^A-Z]/g, "").slice(0, 2) || "·";

let seen: IntersectionObserver | null = null;
const starts = new WeakMap<Element, () => void>();
function whenVisible(box: HTMLElement, start: () => void) {
  if (typeof IntersectionObserver === "undefined") return start();
  seen ??= new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      seen!.unobserve(e.target);
      starts.get(e.target)?.();
      starts.delete(e.target);
    }
  }, { rootMargin: "200px" });
  starts.set(box, start);
  seen.observe(box);
}

/** size×size company logo from the worker; on 404 / error the initials badge. Fixed box: no layout shift. */
export function logo(ticker: string, size = 16): HTMLElement {
  const box = document.createElement("span");
  box.className = "logo";
  box.style.setProperty("--logo-size", `${size}px`);
  box.setAttribute("aria-hidden", "true");
  const badge = () => {
    const one = size < 20; // one letter under 20 px, two above
    box.classList.remove("wait");
    box.classList.add("ini");
    box.classList.toggle("one", one);
    box.textContent = initials(ticker).slice(0, one ? 1 : 2);
  };
  if (!B3_TICKER.test(logoKey(ticker))) {
    badge();
    return box;
  }
  box.classList.add("wait");
  whenVisible(box, () => {
    logoUrl(ticker).then((u) => {
      if (!u) return badge();
      const img = document.createElement("img");
      img.alt = "";
      img.width = size;
      img.height = size;
      img.decoding = "async";
      img.draggable = false;
      img.addEventListener("load", () => box.classList.remove("wait"), { once: true });
      img.addEventListener("error", () => { img.remove(); badge(); }, { once: true });
      img.src = u;
      box.replaceChildren(img);
    });
  });
  return box;
}
