import { t } from "../format";
import { panelPng, panelSvg } from "../panelimage";
import {
  buildPptx, parsePngDimensions, pptxBulletFontSize, pptxColors, pptxGeometry, pptxTableFontSize, pptxTableGrid,
  type PptxDeck, type PptxSlide, type PptxTable, type PptxTheme, type SlideBox,
} from "../shell/pptx";
import type { View } from "../types";
import { el } from "../ui";

export interface SlideCaptureInput {
  root: HTMLElement;
  title: string;
  subtitle?: string;
  badge?: string;
  source?: string;
  annotations?: string[];
  table?: { headers: string[]; rows: string[][] };
}

interface Capture { png: Uint8Array; dataUrl: string; svg: string; width: number; height: number }
interface DraftSlide {
  id: number;
  value: PptxSlide;
  capture?: Capture;
  comparison?: { id: number; capture: Capture };
  omissions?: boolean;
}

function readDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

async function captureVisual(root: HTMLElement): Promise<{ capture: Capture; omissions: boolean }> {
  // Both serializers walk the live DOM synchronously before their first await. Keep the chart and overlays in frame.
  const [vector, bitmap] = await Promise.all([panelSvg(root), panelPng(root)]);
  const [bytes, dataUrl] = await Promise.all([bitmap.blob.arrayBuffer(), readDataUrl(bitmap.blob)]);
  const png = new Uint8Array(bytes);
  const { width, height } = parsePngDimensions(png) ?? vector;
  return { capture: { png, dataUrl, svg: vector.svg, width, height }, omissions: Boolean(vector.failed.length || bitmap.failed.length) };
}

export async function captureElementVisual(root: HTMLElement): Promise<Capture> {
  return (await captureVisual(root)).capture;
}

function newDeck() {
  const cover: DraftSlide = { id: 0, value: { layout: "cover", title: "" } };
  return {
    title: "", subtitle: "", author: "", theme: "dark" as PptxTheme, accentHex: "",
    cover, coverOn: false, slides: [] as DraftSlide[],
  };
}

let deck = newDeck();
let nextId = 1;
let captureOrder: Promise<unknown> = Promise.resolve();
let builder: { dialog: HTMLDialogElement; refresh(id?: number): void; setTable(input: SlideCaptureInput): void } | undefined;

function enqueueCapture(input: SlideCaptureInput, signal?: AbortSignal): Promise<DraftSlide | undefined> {
  const target = deck;
  const { title, subtitle, badge, source } = input;
  const bullets = input.annotations?.slice();
  const table = input.table && { headers: input.table.headers.slice(), rows: input.table.rows.map((row) => row.slice()) };
  const id = nextId++;
  // Start while the original panel is visible. Commit in invocation order even if rasterisation finishes out of order.
  const pending = captureVisual(input.root);
  const saved = Promise.all([captureOrder, pending]).then(([, result]) => {
    if (deck !== target || signal?.aborted) return;
    const slide: DraftSlide = { id, ...result, value: { layout: bullets?.length ? "visual-insights" : "visual", title, subtitle, badge, source, bullets, table } };
    if (!target.slides.length && !target.title) {
      target.title = title;
      target.subtitle = subtitle ?? "";
    }
    target.slides.push(slide);
    builder?.refresh();
    return slide;
  });
  captureOrder = saved.catch(() => {});
  return saved;
}

export async function addSlideToDeck(input: SlideCaptureInput): Promise<number> {
  await enqueueCapture(input);
  return deckCount();
}

export function deckCount(): number { return deck.slides.length; }

export function clearDeck(): void {
  deck = newDeck();
  captureOrder = Promise.resolve();
  builder?.refresh();
}

const layouts: readonly [PptxSlide["layout"], string, string][] = [
  ["cover", "Capa", "Cover"], ["visual", "Visual", "Visual"], ["visual-insights", "Visual e destaques", "Visual and takeaways"],
  ["two-up", "Comparação", "Side-by-side"], ["table", "Tabela", "Table"],
];
const themes: readonly [PptxTheme, string, string][] = [["dark", "Escuro", "Dark"], ["light", "Claro", "Light"], ["minimal", "Minimalista", "Minimal"]];
const accents = ["#F29100", "#0B57B5", "#29C75A", "#5CC8FF"];
const untitled = () => t("Sem título", "Untitled");

function slideValue(slide: DraftSlide): PptxSlide {
  const { value, capture, comparison } = slide;
  return {
    ...value,
    title: slide.id === 0 ? value.title || deck.title : value.title,
    subtitle: slide.id === 0 && value.subtitle === undefined ? deck.subtitle : value.subtitle,
    imagePng: capture?.png, imageWidth: capture?.width, imageHeight: capture?.height,
    image2Png: comparison?.capture.png, image2Width: comparison?.capture.width, image2Height: comparison?.capture.height,
  };
}

const activeSlides = () => deck.coverOn ? [deck.cover, ...deck.slides] : deck.slides;

function fitBox(element: HTMLElement, [x, y, w, h]: SlideBox) {
  const { width, height } = pptxGeometry;
  element.classList.add("prs-slide-box");
  Object.assign(element.style, { left: `${x / width * 100}%`, top: `${y / height * 100}%`, width: `${w / width * 100}%`, height: `${h / height * 100}%` });
}

function renderTable(table: PptxTable) {
  const { columns, rows, hasHeader } = pptxTableGrid(table);
  if (!rows.length) return;
  const row = (cells: string[], header: boolean) => el("tr", {}, Array.from({ length: columns }, (_, i) =>
    el(header ? "th" : "td", header ? { scope: "col" } : {}, cells[i] ?? "")));
  const grid = el("table", { class: "prs-slide-table" }, hasHeader ? el("thead", {}, row(rows[0], true)) : null,
    el("tbody", {}, rows.slice(hasHeader ? 1 : 0).map((cells) => row(cells, false))));
  grid.style.fontSize = `${pptxTableFontSize(rows.length, columns) / pptxGeometry.width * 100}cqw`;
  return grid;
}

function renderSlide(slide: DraftSlide, index: number) {
  const value = slideValue(slide), g = pptxGeometry;
  const page = el("article", { class: "prs-slide", "aria-label": `${t("Slide", "Slide")} ${index + 1}` });
  for (const [name, hex] of Object.entries(pptxColors(deck.theme, deck.accentHex))) page.style.setProperty(`--prs-slide-${name}`, `#${hex}`);
  const place = (child: HTMLElement, box: SlideBox) => { fitBox(child, box); page.append(child); };
  const text = (tag: "h2" | "div", box: SlideBox, css: string, content?: string) => {
    if (content) place(el(tag, { class: css }, content), box);
  };
  const image = (box: SlideBox, visual?: Capture) => {
    if (visual) place(el("img", { class: "prs-slide-image", alt: "", src: visual.dataUrl }), box);
  };

  const cover = value.layout === "cover";
  place(el("div", { class: "prs-slide-accent", "aria-hidden": "true" }), cover ? g.coverStripe : g.stripe);
  text("h2", cover ? g.coverTitle : g.title, cover ? "prs-cover-title" : "prs-slide-title", value.title);
  text("div", cover ? g.coverSubtitle : g.subtitle, cover ? "prs-cover-subtitle" : "prs-slide-subtitle", value.subtitle ?? (cover ? deck.subtitle : undefined));
  text("div", g.badge, "prs-slide-badge", value.badge);
  switch (value.layout) {
    case "cover":
      text("div", g.coverAuthor, "prs-slide-subtitle", deck.author);
      break;
    case "visual":
      image(g.visual, slide.capture);
      break;
    case "visual-insights": {
      image(g.insightVisual, slide.capture);
      place(el("div", { class: "prs-slide-card", "aria-hidden": "true" }), g.insightCard);
      if (value.bullets?.length) {
        const list = el("ul", { class: "prs-slide-bullets" }, value.bullets.map((bullet) => el("li", {}, bullet)));
        list.style.fontSize = `${pptxBulletFontSize(value.bullets.length) / g.width * 100}cqw`;
        place(list, g.insights);
      }
      break;
    }
    case "two-up":
      image(g.comparison1, slide.capture);
      image(g.comparison2, slide.comparison?.capture);
      text("div", g.caption1, "prs-slide-caption", value.caption1);
      text("div", g.caption2, "prs-slide-caption", value.caption2);
      break;
    case "table": {
      const table = value.table && renderTable(value.table);
      if (table) place(el("div", { class: "prs-slide-grid" }, table), g.table);
      break;
    }
  }
  place(el("div", { class: "prs-slide-rule", "aria-hidden": "true" }), g.footerRule);
  text("div", g.footer, "prs-slide-footer", [value.source, value.date].filter(Boolean).join(" · "));
  text("div", g.number, "prs-slide-number", String(index + 1));
  return page;
}

const slug = (name: string) => name.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^a-z0-9]+/g, "-")
  .replace(/^-|-$/g, "").slice(0, 80) || "personalbb";

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function printSlides(slides: DraftSlide[], signal: AbortSignal) {
  if (signal.aborted || document.body.classList.contains("prs-printing")) return;
  const pages = el("div", { class: "prs-print-pages" }, slides.map(renderSlide));
  const pageRule = el("style", {}, "@page prs-deck { size: 13.333333in 7.5in; margin: 0; }");
  let timeout = 0;
  const clean = () => {
    window.clearTimeout(timeout);
    signal.removeEventListener("abort", clean);
    window.removeEventListener("afterprint", clean);
    document.body.classList.remove("prs-printing");
    pages.remove();
    pageRule.remove();
  };
  document.body.append(pages);
  document.head.append(pageRule);
  document.body.classList.add("prs-printing");
  window.addEventListener("afterprint", clean, { once: true });
  signal.addEventListener("abort", clean, { once: true });
  try {
    await Promise.all([...pages.querySelectorAll("img")].map((image) => image.decode()));
    if (!pages.isConnected) return;
    timeout = window.setTimeout(clean, 60_000);
    window.print();
  } catch (error) {
    clean();
    throw error;
  }
}

const button = (label: string, click: () => void, primary = false) =>
  el("button", { type: "button", class: `bb-modal-btn${primary ? " primary" : ""}`, onclick: click }, label);

/** Open a session-local presentation builder, optionally starting with a fresh visual from this view. */
export async function openPresentationExport(v: View, initial?: SlideCaptureInput): Promise<void> {
  if (v.signal.aborted) return;
  // A static CSS import in functions/ is hoisted into the boot bundle by the function metadata plugin.
  const css = import("./present.css");
  let first: DraftSlide | undefined;
  let captureError: unknown;
  try {
    [first] = await Promise.all([initial ? enqueueCapture(initial, v.signal) : undefined, css]);
  } catch (error) {
    await css;
    captureError = error;
  }
  if (v.signal.aborted) return;
  if (builder) {
    if (initial) builder.setTable(initial);
    builder.refresh(first?.id);
    builder.dialog.focus();
    return;
  }

  let currentId = first?.id ?? deck.slides[0]?.id ?? 0;
  let tableInput = initial;
  const selected = () => activeSlides().find((slide) => slide.id === currentId);
  const feed = el("div", { class: "prs-film-feed" });
  const preview = el("div", { class: "prs-preview" });
  const status = el("span", { class: "prs-status", role: "status" });
  const dialog = el("dialog", { class: "bb-modal prs-modal", "aria-label": t("Exportar apresentação", "Presentation Export") });
  let fieldId = 0;
  const field = (label: string, control: HTMLElement) => {
    control.id = `prs-field-${++fieldId}`;
    return el("div", { class: "prs-field" }, el("label", { for: control.id }, label), control);
  };
  const report = (message: string) => { status.textContent = message; };
  const reportError = (error: unknown) => report(`${t("Falha na exportação", "Export failed")} · ${error instanceof Error ? error.message : String(error)}`);

  const coverToggle = el("input", { type: "checkbox", onchange: () => {
    deck.coverOn = coverToggle.checked;
    sync(deck.coverOn ? 0 : deck.slides[0]?.id);
  } });
  const addTable = button(t("+ Adicionar slide de tabela", "+ Add Table Slide"), () => {
    if (!tableInput?.table?.rows.length) return;
    const { title, table, source, badge } = tableInput;
    const rowsPerSlide = 12;
    const pages = Math.ceil(table.rows.length / rowsPerSlide);
    const added = Array.from({ length: pages }, (_, i): DraftSlide => ({
      id: nextId++, value: { layout: "table", title: pages > 1 ? `${title} (${i + 1}/${pages})` : title, source, badge,
        table: { headers: table.headers.slice(), rows: table.rows.slice(i * rowsPerSlide, (i + 1) * rowsPerSlide).map((row) => row.slice()) } },
    }));
    deck.slides.push(...added);
    sync(added[0].id);
  });
  function move(offset: number) {
    const i = deck.slides.findIndex((slide) => slide.id === currentId);
    const j = i + offset;
    if (i < 0 || j < 0 || j >= deck.slides.length) return;
    [deck.slides[i], deck.slides[j]] = [deck.slides[j], deck.slides[i]];
    sync();
  }
  const up = button(t("Subir", "Move up"), () => move(-1));
  const down = button(t("Descer", "Move down"), () => move(1));
  const duplicate = button(t("Duplicar", "Duplicate"), () => {
    const slide = selected();
    if (!slide) return;
    const index = deck.slides.indexOf(slide);
    const value = slideValue(slide);
    const copy = { ...slide, id: nextId++, value: { ...slide.value, title: value.title, subtitle: value.subtitle } };
    deck.slides.splice(index + 1, 0, copy);
    sync(copy.id);
  });
  const remove = button(t("Excluir", "Delete"), () => {
    const index = deck.slides.findIndex((slide) => slide.id === currentId);
    if (index >= 0) deck.slides.splice(index, 1);
    else if (currentId === 0) deck.coverOn = false;
    sync(deck.slides[Math.max(0, index - 1)]?.id ?? 0);
  });

  const deckTitle = el("input", { class: "field", type: "text", oninput: () => {
    deck.title = deckTitle.value;
    if (selected()?.id === 0 && !deck.cover.value.title) slideTitle.value = deck.title;
    paint();
  } });
  const author = el("input", { class: "field", type: "text", oninput: () => { deck.author = author.value; paint(); } });
  const theme = el("select", { class: "field", onchange: () => { deck.theme = theme.value as PptxTheme; paint(); } },
    themes.map(([key, pt, en]) => el("option", { value: key }, t(pt, en))));
  const accentGroup = el("fieldset", { class: "prs-accents" }, el("legend", {}, t("Cor de destaque", "Accent color")));
  const accentChoices = ["", ...accents].map((color) => {
    const label = color || t("Padrão do tema", "Theme default");
    const choice = el("button", { type: "button", class: "prs-swatch", title: label, "aria-label": label,
      onclick: () => { deck.accentHex = color; paint(); } });
    if (color) choice.style.setProperty("--prs-swatch", color);
    else choice.textContent = t("Padrão", "Default");
    accentGroup.append(choice);
    return choice;
  });

  const slideField = <K extends "title" | "subtitle" | "source" | "caption1" | "caption2">(key: K) => {
    const input = el("input", { class: "field", type: "text", oninput: () => {
      const slide = selected();
      if (!slide) return;
      slide.value[key] = input.value;
      paint();
    } });
    return input;
  };
  const slideTitle = slideField("title"), subtitle = slideField("subtitle"), source = slideField("source");
  const caption1 = slideField("caption1"), caption2 = slideField("caption2");
  const layout = el("select", { class: "field", onchange: () => {
    const slide = selected();
    if (!slide) return;
    slide.value.layout = layout.value as PptxSlide["layout"];
    sync();
  } }, layouts.map(([key, pt, en]) => el("option", { value: key }, t(pt, en))));
  const insights = el("textarea", { class: "field", rows: 5, placeholder: t("Uma anotação por linha", "One takeaway per line"), oninput: () => {
    const slide = selected();
    if (!slide) return;
    slide.value.bullets = insights.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    paint();
  } });
  const second = el("select", { class: "field", onchange: () => {
    const slide = selected();
    if (!slide) return;
    const other = deck.slides.find((candidate) => String(candidate.id) === second.value);
    slide.comparison = other?.capture ? { id: other.id, capture: other.capture } : undefined;
    paint();
  } });
  const comparisonFields = el("div", { class: "prs-comparison" }, field(t("Segundo visual", "Second visual"), second),
    field(t("Legenda do primeiro visual", "First visual caption"), caption1), field(t("Legenda do segundo visual", "Second visual caption"), caption2));
  const slideFields = el("fieldset", { class: "prs-slide-fields" }, el("legend", {}, t("Slide", "Slide")),
    field(t("Título do slide", "Slide Title"), slideTitle), field(t("Subtítulo", "Subtitle"), subtitle), field(t("Layout", "Layout"), layout),
    comparisonFields, field(t("Destaques e anotações", "Key Takeaways & Annotations"), insights), field(t("Fonte no rodapé", "Source footer"), source));

  const exportPptx = button(t("Exportar .PPTX", "Export .PPTX"), () => {
    try {
      const payload: PptxDeck = { title: deck.title, subtitle: deck.subtitle, author: deck.author, theme: deck.theme,
        accentHex: deck.accentHex, slides: activeSlides().map(slideValue) };
      const bytes = buildPptx(payload);
      download(new Blob([new Uint8Array(bytes)], { type: "application/vnd.openxmlformats-officedocument.presentationml.presentation" }), `${slug(deck.title)}.pptx`);
      report(t("Arquivo PPTX gerado", "PPTX file generated"));
    } catch (error) { reportError(error); }
  }, true);
  const exportPdf = button(t("Exportar slides em PDF", "Export PDF Slides"), () => { void printSlides(activeSlides(), v.signal).catch(reportError); });
  const withVisual = (action: (capture: Capture, name: string) => void) => {
    const slide = selected();
    if (slide?.capture) action(slide.capture, slug(slideValue(slide).title));
  };
  const pngBlob = (capture: Capture) => new Blob([new Uint8Array(capture.png)], { type: "image/png" });
  const savePng = button(t("Salvar PNG", "Save PNG"), () => withVisual((capture, name) => download(pngBlob(capture), `${name}.png`)));
  const saveSvg = button(t("Salvar SVG", "Save SVG"), () => withVisual((capture, name) => {
    download(new Blob([capture.svg], { type: "image/svg+xml;charset=utf-8" }), `${name}.svg`);
  }));
  const copyImage = button(t("Copiar imagem do slide", "Copy Slide Image"), () => withVisual((capture, name) => {
    const blob = pngBlob(capture);
    void (async () => {
      try {
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
        report(t("Imagem copiada", "Image copied"));
      } catch {
        download(blob, `${name}.png`);
        report(t("Imagem salva em PNG", "Image downloaded as PNG"));
      }
    })();
  }));

  // Keep filmstrip buttons mounted while editing so typing and keyboard selection retain focus.
  function paint() {
    const sequence = activeSlides();
    const slide = selected();
    const index = slide ? sequence.indexOf(slide) : -1;
    preview.replaceChildren(slide ? renderSlide(slide, index) : el("p", { class: "prs-empty" }, t("Adicione um visual, uma tabela ou uma capa.", "Add a visual, a table, or a cover.")));
    feed.querySelectorAll<HTMLButtonElement>("button[data-slide]").forEach((item, i) => {
      const value = sequence[i];
      item.querySelector(".prs-film-title")!.textContent = slideValue(value).title || untitled();
      if (value.id === currentId) item.setAttribute("aria-current", "true");
      else item.removeAttribute("aria-current");
      const thumb = item.querySelector("img");
      if (thumb) thumb.hidden = value.value.layout === "cover" || value.value.layout === "table";
    });
    for (const [i, choice] of accentChoices.entries()) choice.setAttribute("aria-pressed", String((accents[i - 1] ?? "") === deck.accentHex));
    exportPptx.disabled = exportPdf.disabled = !sequence.length;
    savePng.disabled = saveSvg.disabled = copyImage.disabled = !slide?.capture || slide.value.layout === "cover" || slide.value.layout === "table";
  }

  function sync(id?: number) {
    const sequence = activeSlides();
    if (id !== undefined) currentId = id;
    if (!sequence.some((slide) => slide.id === currentId)) currentId = sequence[0]?.id ?? 0;
    const slide = selected();
    const index = slide ? deck.slides.indexOf(slide) : -1;
    const previouslyFocused = (document.activeElement as HTMLElement | null)?.closest<HTMLButtonElement>(".prs-film-feed button");
    feed.replaceChildren(...sequence.map((entry, i) => {
      const item = el("button", { type: "button", class: "prs-film-slide", "data-slide": entry.id, onclick: () => sync(entry.id) },
        el("span", { class: "prs-film-num" }, i + 1),
        el("span", { class: "prs-film-thumb", "aria-hidden": "true" }, entry.capture ? el("img", { alt: "", src: entry.capture.dataUrl }) : null),
        el("span", { class: "prs-film-title" }));
      return item;
    }));
    if (previouslyFocused) feed.querySelector<HTMLButtonElement>(`[data-slide="${currentId}"]`)?.focus({ preventScroll: true });
    coverToggle.checked = deck.coverOn;
    addTable.hidden = !tableInput?.table?.rows.length;
    up.disabled = index < 1;
    down.disabled = index < 0 || index >= deck.slides.length - 1;
    duplicate.disabled = remove.disabled = !slide;
    deckTitle.value = deck.title;
    author.value = deck.author;
    theme.value = deck.theme;

    slideFields.disabled = !slide;
    const value = slide && slideValue(slide);
    slideTitle.value = value?.title ?? "";
    subtitle.value = value?.subtitle ?? "";
    source.value = value?.source ?? "";
    caption1.value = value?.caption1 ?? "";
    caption2.value = value?.caption2 ?? "";
    insights.value = value?.bullets?.join("\n") ?? "";
    insights.disabled = value?.layout !== "visual-insights";
    layout.value = value?.layout ?? "visual";
    layout.disabled = slide?.id === 0;
    for (const option of layout.options) {
      option.disabled = option.value === "table" ? !value?.table : option.value !== "cover" && !slide?.capture;
    }
    comparisonFields.hidden = value?.layout !== "two-up";
    const alternatives = deck.slides.filter((entry) => entry !== slide && entry.capture);
    second.replaceChildren(el("option", { value: "" }, t("Selecionar visual", "Choose a visual")),
      ...alternatives.map((entry) => el("option", { value: entry.id }, slideValue(entry).title || untitled())));
    if (slide?.comparison && !alternatives.some((entry) => entry.id === slide.comparison?.id)) {
      second.append(el("option", { value: slide.comparison.id }, t("Visual capturado", "Captured visual")));
    }
    second.value = slide?.comparison ? String(slide.comparison.id) : "";
    report(slide?.omissions ? t("Uma camada ou imagem não pôde ser capturada.", "A layer or image could not be captured.") : "");
    paint();
  }

  const closeButton = el("button", { type: "button", class: "bb-modal-x", "aria-label": t("Fechar", "Close"), onclick: () => dialog.close() }, "×");
  dialog.append(el("header", { class: "bb-modal-bar" }, el("strong", {}, t("Exportar apresentação", "Presentation Export")), closeButton),
    el("div", { class: "prs-workspace" },
      el("aside", { class: "prs-film", "aria-label": t("Sequência de slides", "Slide filmstrip") },
        el("h2", {}, t("Slides", "Slides")), el("label", { class: "prs-cover-toggle" }, coverToggle, t("Incluir capa", "Include cover")),
        feed, el("div", { class: "prs-film-actions" }, up, down, duplicate, remove), addTable),
      el("section", { class: "prs-stage", "aria-label": t("Prévia do slide", "Slide preview") }, preview),
      el("aside", { class: "prs-inspector", "aria-label": t("Editar apresentação", "Presentation inspector") },
        el("fieldset", {}, el("legend", {}, t("Apresentação", "Deck")), field(t("Título da apresentação", "Deck Title"), deckTitle),
          field(t("Autor / Mesa", "Author / Desk"), author), field(t("Tema", "Theme"), theme), accentGroup), slideFields)),
    el("footer", { class: "bb-modal-foot prs-actions" }, status, exportPptx, exportPdf, savePng, saveSvg, copyImage));

  const dispose = () => {
    v.signal.removeEventListener("abort", dispose);
    if (builder?.dialog === dialog) builder = undefined;
    if (dialog.open) dialog.close();
    dialog.remove();
  };
  dialog.addEventListener("keydown", (event) => { if (event.key !== "Escape") event.stopPropagation(); });
  dialog.addEventListener("close", dispose, { once: true });
  v.signal.addEventListener("abort", dispose, { once: true });
  builder = { dialog, refresh: sync, setTable: (input) => { tableInput = input; } };
  sync();
  if (captureError) report(`${t("Não foi possível capturar o visual", "Could not capture the visual")} · ${captureError instanceof Error ? captureError.message : String(captureError)}`);
  document.body.append(dialog);
  try { dialog.showModal(); } catch (error) { dispose(); throw error; }
}
