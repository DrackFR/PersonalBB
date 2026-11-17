// A panel as a picture ("Copiar como imagem" / "Salvar PNG" in a panel's ⋮ menu), with native browser APIs only: the
// panel's DOM is cloned with every computed style written inline (CSS variables are already resolved to the theme's real
// colours), canvases and images become data-URL images, the bundled fonts are embedded, and the result goes into an SVG
// <foreignObject> that the browser rasterises on a canvas (PNG → clipboard, or a download when the clipboard refuses).
// Limits: pseudo-elements are copied as real boxes, but custom controls drawn by an input's own ::before/::after (the
// kit's switches) lose them; a font the user loaded from a file (FONTS) is not embeddable and falls back to the stack.
import { ctxToCommand } from "./command";
import { t } from "./format";
import { cssVar } from "./design/theme";
import { pngName, svgDocument, xmlSafe } from "./panelfx-core";
import { toast } from "./ui";
import type { Ctx } from "./types";

/** The computed properties that decide how an element looks and lays out (all of them would make the markup huge). */
const PROPS = [
  "display", "position", "top", "right", "bottom", "left", "z-index", "float", "clear", "box-sizing", "width", "height",
  "min-width", "min-height", "max-width", "max-height",
  "margin-top", "margin-right", "margin-bottom", "margin-left", "padding-top", "padding-right", "padding-bottom", "padding-left",
  "border-top-width", "border-right-width", "border-bottom-width", "border-left-width",
  "border-top-style", "border-right-style", "border-bottom-style", "border-left-style",
  "border-top-color", "border-right-color", "border-bottom-color", "border-left-color",
  "border-top-left-radius", "border-top-right-radius", "border-bottom-right-radius", "border-bottom-left-radius",
  "overflow-x", "overflow-y", "text-overflow", "white-space", "word-break", "overflow-wrap", "line-height", "letter-spacing",
  "word-spacing", "text-align", "text-transform", "text-decoration", "text-indent", "vertical-align", "font-family", "font-size",
  "font-weight", "font-style", "font-stretch", "font-variant-numeric", "font-feature-settings", "color", "background-color",
  "background-image", "background-size", "background-position", "background-repeat", "opacity", "visibility", "transform",
  "transform-origin", "filter", "box-shadow", "zoom", "flex-direction", "flex-wrap", "flex-grow", "flex-shrink", "flex-basis",
  "justify-content", "justify-items", "align-items", "align-content", "align-self", "justify-self", "order", "row-gap", "column-gap",
  "grid-template-columns", "grid-template-rows", "grid-column-start", "grid-column-end", "grid-row-start", "grid-row-end",
  "grid-auto-flow", "grid-auto-columns", "grid-auto-rows", "table-layout", "border-collapse", "border-spacing", "caption-side",
  "empty-cells", "list-style-type", "list-style-position", "object-fit", "object-position",
  "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin", "stroke-opacity",
  "fill-opacity", "text-anchor", "dominant-baseline", "stop-color",
] as const;

/** Elements left out of the picture: resize grips, scripts, styles and things that cannot be drawn in a foreignObject. */
const SKIP = new Set(["script", "style", "noscript", "link", "template", "iframe", "object", "embed", "video", "audio"]);
const VOID = new Set(["input", "img", "br", "hr", "canvas", "textarea", "select"]);

interface Walk { fonts: Set<string>; failed: string[] }

const styleText = (cs: CSSStyleDeclaration, walk: Walk): string => {
  let out = "";
  for (const p of PROPS) {
    const v = cs.getPropertyValue(p);
    if (v) out += `${p}:${v};`;
  }
  for (const f of cs.getPropertyValue("font-family").split(",")) walk.fonts.add(f.trim().replace(/^["']|["']$/g, ""));
  return out;
};

/** A canvas or a loaded image as a PNG data URL; null when the browser refuses (a cross-origin picture taints it). */
function pixelsOf(src: HTMLCanvasElement | HTMLImageElement): string | null {
  try {
    if (src instanceof HTMLCanvasElement) return src.width && src.height ? src.toDataURL("image/png") : null;
    if (src.src.startsWith("data:")) return src.src;
    if (!src.complete || !src.naturalWidth) return null;
    const c = document.createElement("canvas");
    c.width = src.naturalWidth;
    c.height = src.naturalHeight;
    c.getContext("2d")?.drawImage(src, 0, 0);
    return c.toDataURL("image/png");
  } catch {
    return null;
  }
}

/** The pseudo-element as a real child box (a bar, a sort arrow, a quote mark), or null when it draws nothing. */
function pseudoBox(src: Element, which: "::before" | "::after", walk: Walk): HTMLElement | null {
  const ps = getComputedStyle(src, which);
  const c = ps.content;
  if (!c || c === "none" || c === "normal" || ps.display === "none") return null;
  const box = document.createElement("span");
  const m = /^"([\s\S]*)"$/.exec(c);
  if (m) box.textContent = m[1];
  box.setAttribute("style", styleText(ps, walk));
  return box;
}

function cloneNode(src: Element, walk: Walk): Element | null {
  const tag = src.tagName.toLowerCase();
  if (SKIP.has(tag) || src.classList.contains("rz")) return null;
  const cs = getComputedStyle(src);
  if (cs.display === "none") return null;
  // Canvases (charts) and pictures become <img> with their pixels, so they keep their place in the stacking order.
  if (tag === "canvas" || tag === "img") {
    const data = pixelsOf(src as HTMLCanvasElement | HTMLImageElement);
    if (!data) walk.failed.push(tag);
    const img = document.createElement("img");
    if (data) img.setAttribute("src", data);
    img.setAttribute("style", `${styleText(cs, walk)}object-fit:fill;`);
    return img;
  }
  const dst = src.cloneNode(false) as HTMLElement;
  dst.removeAttribute("id");   // ids repeat nowhere in a picture, and a <label for> has no meaning in it
  dst.setAttribute("style", styleText(cs, walk));
  if (src instanceof HTMLInputElement) {
    if (src.type === "checkbox" || src.type === "radio") src.checked ? dst.setAttribute("checked", "") : dst.removeAttribute("checked");
    else dst.setAttribute("value", src.value);
  } else if (src instanceof HTMLTextAreaElement) dst.textContent = src.value;
  else if (src instanceof HTMLSelectElement) {
    const sel = src.selectedOptions[0];
    dst.replaceChildren(...(sel ? [Object.assign(document.createElement("option"), { textContent: sel.textContent ?? "", selected: true })] : []));
    return dst;
  }
  if (VOID.has(tag)) return dst;
  const before = pseudoBox(src, "::before", walk);
  if (before) dst.append(before);
  for (const n of src.childNodes) {
    if (n.nodeType === Node.TEXT_NODE) dst.append(document.createTextNode(n.textContent ?? ""));
    else if (n.nodeType === Node.ELEMENT_NODE) {
      const c = cloneNode(n as Element, walk);
      if (c) dst.append(c);
    }
  }
  const after = pseudoBox(src, "::after", walk);
  if (after) dst.append(after);
  // A scrolled container shows what is scrolled into view: its content moves up and left by the scroll offset.
  const sl = (src as HTMLElement).scrollLeft, st = (src as HTMLElement).scrollTop;
  if ((sl || st) && /auto|scroll/.test(`${cs.overflowX} ${cs.overflowY}`)) {
    const inner = document.createElement("div");
    inner.setAttribute("style", `display:block;position:relative;transform:translate(${-sl}px,${-st}px);`);
    inner.append(...dst.childNodes);
    dst.append(inner);
  }
  return dst;
}

// ---- fonts: the @font-face rules of the families in use, with their files inlined (an SVG image cannot reach the page's)
const fileData = new Map<string, Promise<string | null>>();
function toDataUrl(url: string): Promise<string | null> {
  let p = fileData.get(url);
  if (!p) {
    p = fetch(url).then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status))))).then((b) => new Promise<string | null>((res) => {
      const fr = new FileReader();
      fr.onload = () => res(String(fr.result));
      fr.onerror = () => res(null);
      fr.readAsDataURL(b);
    })).catch(() => null);
    fileData.set(url, p);
  }
  return p;
}

async function fontCss(families: Set<string>): Promise<string> {
  const rules: { text: string; base: string }[] = [];
  for (const sheet of Array.from(document.styleSheets)) {
    let list: CSSRuleList;
    try { list = sheet.cssRules; } catch { continue; }   // a cross-origin sheet
    for (const r of Array.from(list)) {
      if (r instanceof CSSFontFaceRule && families.has(r.style.getPropertyValue("font-family").trim().replace(/^["']|["']$/g, ""))) {
        rules.push({ text: r.cssText, base: sheet.href ?? location.href });
      }
    }
  }
  const out: string[] = [];
  for (const { text, base } of rules) {
    const urls = [...text.matchAll(/url\((["']?)(.*?)\1\)/g)];
    let css = text;
    let ok = urls.length > 0;
    for (const u of urls) {
      const data = u[2].startsWith("data:") ? u[2] : await toDataUrl(new URL(u[2], base).href);
      if (!data) { ok = false; break; }
      css = css.replace(u[0], `url("${data}")`);
    }
    if (ok) out.push(css);
  }
  return out.join("\n");
}

const escText = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");

/** The panel as an SVG document (string) plus its size in CSS px. */
export async function panelSvg(root: HTMLElement): Promise<{ svg: string; width: number; height: number; failed: string[] }> {
  const r = root.getBoundingClientRect();
  const width = Math.round(r.width), height = Math.round(r.height);
  if (!width || !height || root.hidden) throw new Error(t("o painel está oculto", "the panel is hidden"));
  const walk: Walk = { fonts: new Set(), failed: [] };
  const clone = cloneNode(root, walk) as HTMLElement | null;
  if (!clone) throw new Error(t("nada para desenhar", "nothing to draw"));
  // Placed at the top left of its own document, at its size.
  const cs = getComputedStyle(root);
  clone.setAttribute("style", `${clone.getAttribute("style") ?? ""}position:relative;inset:auto;left:0;top:0;right:auto;bottom:auto;margin:0;`
    + `transform:none;zoom:1;width:${width}px;height:${height}px;`
    + `background-color:${cs.backgroundColor === "rgba(0, 0, 0, 0)" ? cssVar("--bg-panel", "transparent") : cs.backgroundColor};`);
  const css = await fontCss(walk.fonts);
  const xhtml = `<div xmlns="http://www.w3.org/1999/xhtml" style="width:${width}px;height:${height}px;overflow:hidden">`
    + `${css ? `<style>${escText(css)}</style>` : ""}${new XMLSerializer().serializeToString(clone)}</div>`;
  return { svg: svgDocument(width, height, xmlSafe(xhtml)), width, height, failed: walk.failed };
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((res, rej) => {
    const img = new Image();
    img.onload = () => res(img);
    img.onerror = () => rej(new Error(t("o navegador não conseguiu desenhar o painel", "the browser could not draw the panel")));
    img.src = url;
  });
}

/** Rasterise: a blob URL first, a data URL when the browser taints the canvas or refuses the blob. */
async function rasterise(svg: string, width: number, height: number): Promise<Blob> {
  // Sharp on high-density screens, bounded so a very large panel does not exceed the canvas limits.
  const scale = Math.max(1, Math.min(Math.max(2, devicePixelRatio || 1), 4, Math.sqrt(36e6 / (width * height))));
  const attempt = async (url: string, revoke: boolean) => {
    try {
      const img = await loadImage(url);
      const c = document.createElement("canvas");
      c.width = Math.round(width * scale);
      c.height = Math.round(height * scale);
      const ctx = c.getContext("2d");
      if (!ctx) throw new Error("canvas");
      ctx.scale(scale, scale);
      ctx.drawImage(img, 0, 0, width, height);
      return await new Promise<Blob>((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error("toBlob"))), "image/png"));
    } finally {
      if (revoke) URL.revokeObjectURL(url);
    }
  };
  try {
    return await attempt(URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" })), true);
  } catch {
    return attempt(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`, false);
  }
}

/** The panel as a PNG. */
export async function panelPng(root: HTMLElement): Promise<{ blob: Blob; failed: string[] }> {
  const { svg, width, height, failed } = await panelSvg(root);
  return { blob: await rasterise(svg, width, height), failed };
}

const reason = (e: unknown) => (e instanceof Error ? e.message : String(e));

function download(blob: Blob, name: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

const note = (failed: string[]) => (failed.length ? t(" (um gráfico ou imagem ficou em branco)", " (a chart or picture came out blank)") : "");

/** "Copiar como imagem": the panel's PNG on the clipboard; when the clipboard refuses, the PNG is saved instead. */
export async function copyPanelImage(root: HTMLElement, ctx: Ctx | null): Promise<void> {
  const name = pngName(ctx ? ctxToCommand(ctx) : "painel", new Date());
  toast(t("Gerando a imagem…", "Rendering the image…"), 1200);
  let png: { blob: Blob; failed: string[] };
  try {
    png = await panelPng(root);
  } catch (e) {
    return toast(t(`Não foi possível gerar a imagem: ${reason(e)}`, `Could not render the image: ${reason(e)}`), 5000);
  }
  try {
    if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined") throw new Error("clipboard");
    await navigator.clipboard.write([new ClipboardItem({ "image/png": png.blob })]);
    toast(t(`Imagem do painel copiada${note(png.failed)}`, `Panel image copied${note(png.failed)}`));
  } catch {
    download(png.blob, name);
    toast(t(`A área de transferência recusou a imagem: PNG salvo (${name})`, `The clipboard refused the image: PNG saved (${name})`), 5000);
  }
}

/** "Salvar PNG": download the panel's picture. */
export async function savePanelPng(root: HTMLElement, ctx: Ctx | null): Promise<void> {
  const name = pngName(ctx ? ctxToCommand(ctx) : "painel", new Date());
  try {
    const { blob, failed } = await panelPng(root);
    download(blob, name);
    toast(t(`PNG salvo: ${name}${note(failed)}`, `PNG saved: ${name}${note(failed)}`), 4500);
  } catch (e) {
    toast(t(`Não foi possível gerar a imagem: ${reason(e)}`, `Could not render the image: ${reason(e)}`), 5000);
  }
}
