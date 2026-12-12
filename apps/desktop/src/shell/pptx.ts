import { zip } from "./xlsx";

export type PptxTheme = "dark" | "light" | "minimal";

export interface PptxTable {
  headers: string[];
  rows: string[][];
}

export interface PptxSlide {
  layout: "cover" | "visual" | "visual-insights" | "two-up" | "table";
  title: string;
  subtitle?: string;
  badge?: string;
  imagePng?: Uint8Array;
  imageWidth?: number;
  imageHeight?: number;
  image2Png?: Uint8Array;
  image2Width?: number;
  image2Height?: number;
  caption1?: string;
  caption2?: string;
  bullets?: string[];
  table?: PptxTable;
  source?: string;
  date?: string;
}

export interface PptxDeck {
  title: string;
  subtitle?: string;
  author?: string;
  theme: PptxTheme;
  accentHex?: string;
  slides: PptxSlide[];
}

// Geometry is in 96 dpi design pixels. The live preview uses the same coordinates.
export type SlideBox = readonly [x: number, y: number, width: number, height: number];
export const pptxGeometry = {
  width: 1280, height: 720,
  stripe: [48, 38, 56, 5], title: [48, 54, 1000, 49], subtitle: [48, 108, 1184, 28], badge: [1056, 59, 176, 30],
  coverStripe: [64, 205, 90, 7], coverTitle: [64, 230, 1152, 112], coverSubtitle: [64, 358, 1152, 72], coverAuthor: [64, 446, 1152, 44],
  visual: [48, 156, 1184, 486], insightVisual: [48, 156, 775, 486], insightCard: [845, 156, 387, 486],
  insights: [869, 181, 339, 438],
  comparison1: [48, 156, 581, 434], comparison2: [651, 156, 581, 434],
  caption1: [48, 599, 581, 42], caption2: [651, 599, 581, 42], table: [48, 156, 1184, 486],
  footerRule: [48, 661, 1184, 1], footer: [48, 672, 1100, 27], number: [1152, 672, 80, 27],
} as const;

const palettes = {
  dark: { background: "0A0E14", text: "F3F6FC", muted: "A9B7CB", card: "121C2B", border: "304057", accent: "F29100", secondary: "5CC8FF" },
  light: { background: "FFFFFF", text: "14243D", muted: "4D5D73", card: "EEF4FC", border: "CEDBEC", accent: "0B57B5", secondary: "F29100" },
  minimal: { background: "FFFFFF", text: "1F2937", muted: "4B5563", card: "F3F4F6", border: "D1D5DB", accent: "1F2937", secondary: "6B7280" },
} satisfies Record<PptxTheme, Record<string, string>>;

export function pptxColors(theme: PptxTheme, accentHex?: string) {
  const palette = palettes[theme];
  const accent = accentHex?.replace(/^#/, "");
  return { ...palette, accent: accent && /^[\da-f]{6}$/i.test(accent) ? accent.toUpperCase() : palette.accent };
}

const pngSignature = [137, 80, 78, 71, 13, 10, 26, 10];

/** Read the dimensions from the first PNG chunk. PNG decoding is left to the reader. */
export function parsePngDimensions(png: Uint8Array): { width: number; height: number } | null {
  if (png.length < 24 || !pngSignature.every((byte, i) => png[i] === byte)) return null;
  const view = new DataView(png.buffer, png.byteOffset, png.byteLength);
  if (view.getUint32(8) !== 13 || view.getUint32(12) !== 0x49484452) return null;
  const width = view.getUint32(16), height = view.getUint32(20);
  return width && height && width <= 0x7fffffff && height <= 0x7fffffff ? { width, height } : null;
}

export function pptxTableGrid(table: PptxTable) {
  const columns = table.rows.reduce((max, row) => Math.max(max, row.length), Math.max(1, table.headers.length));
  const rows = table.headers.length ? [table.headers, ...table.rows] : table.rows;
  return { columns, rows, hasHeader: table.headers.length > 0 };
}

export const pptxTableFontSize = (rows: number, columns: number) => Math.max(6, Math.min(20, 360 / rows, 130 / columns));
export const pptxBulletFontSize = (bullets: number) => Math.max(9, Math.min(25, 180 / bullets));

const xmlHeader = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
const p = "http://schemas.openxmlformats.org/presentationml/2006/main";
const a = "http://schemas.openxmlformats.org/drawingml/2006/main";
const r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const pkg = "http://schemas.openxmlformats.org/package/2006";
const namespaces = `xmlns:p="${p}" xmlns:a="${a}" xmlns:r="${r}"`;
const illegalXml = /[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\u{10000}-\u{10ffff}]/gu;
const esc = (text: string) => text.replace(illegalXml, "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
  .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&apos;");

const emu = (px: number) => Math.round(px * 9525);
const solid = (hex: string) => `<a:solidFill><a:srgbClr val="${hex}"/></a:solidFill>`;
const line = (tag: string, color: string) => `<a:${tag} w="9525">${solid(color)}<a:prstDash val="solid"/></a:${tag}>`;
const transform = ([x, y, w, h]: SlideBox, tag = "a:xfrm") =>
  `<${tag}><a:off x="${emu(x)}" y="${emu(y)}"/><a:ext cx="${Math.max(1, emu(w))}" cy="${Math.max(1, emu(h))}"/></${tag}>`;

const group = '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>';
const commonSlide = (children = "", background?: string) => "<p:cSld>"
  + (background ? `<p:bg><p:bgPr>${solid(background)}<a:effectLst/></p:bgPr></p:bg>` : "")
  + `<p:spTree>${group}${children}</p:spTree></p:cSld>`;
const colorMap = '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>';
const inheritColors = "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>";

interface TextStyle { size: number; color: string; bold?: boolean; align?: "l" | "ctr" | "r"; bulletColor?: string }

function paragraph(text: string, style: TextStyle): string {
  const bullet = style.bulletColor
    ? `<a:buClr><a:srgbClr val="${style.bulletColor}"/></a:buClr><a:buFont typeface="Arial"/><a:buChar char="•"/>`
    : "<a:buNone/>";
  const spacing = style.bulletColor ? '<a:spcAft><a:spcPts val="550"/></a:spcAft>' : "";
  const props = `<a:pPr algn="${style.align ?? "l"}"${style.bulletColor ? ' marL="190500" indent="-190500"' : ""}>${spacing}${bullet}</a:pPr>`;
  const run = `<a:rPr sz="${Math.round(style.size * 75)}" b="${style.bold ? 1 : 0}">${solid(style.color)}<a:latin typeface="Arial"/></a:rPr>`;
  return `<a:p>${props}<a:r>${run}<a:t xml:space="preserve">${esc(text)}</a:t></a:r></a:p>`;
}

const shapeProperties = (box: SlideBox, fill?: string, border?: string) => `<p:spPr>${transform(box)}`
  + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
  + (fill ? solid(fill) : "<a:noFill/>") + (border ? line("ln", border) : "<a:ln><a:noFill/></a:ln>") + "</p:spPr>";

function textShape(id: number, name: string, box: SlideBox, content: string | string[], style: TextStyle) {
  const lines = typeof content === "string" ? content.split(/\r\n?|\n/) : content;
  return `<p:sp><p:nvSpPr><p:cNvPr id="${id}" name="${name}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>`
    + `${shapeProperties(box)}<p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0"><a:normAutofit/></a:bodyPr>`
    + `<a:lstStyle/>${lines.map((text) => paragraph(text, style)).join("")}</p:txBody></p:sp>`;
}

function picture(id: number, relId: string, box: SlideBox, png: Uint8Array, width?: number, height?: number) {
  const dimensions = parsePngDimensions(png);
  const imageW = dimensions?.width ?? width ?? 0, imageH = dimensions?.height ?? height ?? 0;
  const ratio = imageW / imageH;
  const aspect = imageW > 0 && imageH > 0 && Number.isFinite(ratio) && ratio > 0 ? ratio : 16 / 9;
  const [x, y, w, h] = box;
  const fitW = Math.min(w, h * aspect), fitH = Math.min(h, w / aspect);
  const fitted: SlideBox = [x + (w - fitW) / 2, y + (h - fitH) / 2, fitW, fitH];
  return `<p:pic><p:nvPicPr><p:cNvPr id="${id}" name="Image ${id}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/>`
    + `</p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="${relId}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>`
    + `${shapeProperties(fitted)}</p:pic>`;
}

type Palette = ReturnType<typeof pptxColors>;

function tableShape(id: number, box: SlideBox, table: PptxTable, colors: Palette) {
  const { columns, rows, hasHeader } = pptxTableGrid(table);
  if (!rows.length) return "";
  const w = emu(box[2]), h = emu(box[3]);
  const split = (total: number, index: number, count: number) => Math.round(total * (index + 1) / count) - Math.round(total * index / count);
  const grid = Array.from({ length: columns }, (_, i) => `<a:gridCol w="${split(w, i, columns)}"/>`).join("");
  const borders = ["lnL", "lnR", "lnT", "lnB"].map((tag) => line(tag, colors.border)).join("");
  const size = pptxTableFontSize(rows.length, columns);
  const columnMargin = Math.min(10, box[2] / columns * 0.08);
  const rowMargin = Math.min(4, box[3] / rows.length * 0.08);
  const body = rows.map((row, i) => {
    const header = hasHeader && i === 0;
    const fill = header ? colors.card : (i % 2 ? colors.background : colors.card);
    const cell = Array.from({ length: columns }, (_, j) => {
      const text = (row[j] ?? "").split(/\r\n?|\n/).map((value) => paragraph(value, { size, color: colors.text, bold: header })).join("");
      return `<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>${text}</a:txBody>`
        + `<a:tcPr marL="${emu(columnMargin)}" marR="${emu(columnMargin)}" marT="${emu(rowMargin)}" marB="${emu(rowMargin)}" anchor="ctr">`
        + `${borders}${solid(fill)}</a:tcPr></a:tc>`;
    }).join("");
    return `<a:tr h="${split(h, i, rows.length)}">${cell}</a:tr>`;
  }).join("");
  return `<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="${id}" name="Table"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>`
    + `${transform(box, "p:xfrm")}<a:graphic><a:graphicData uri="${a}/table"><a:tbl><a:tblPr/>`
    + `<a:tblGrid>${grid}</a:tblGrid>${body}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>`;
}

type Relationship = [id: string, kind: string, target: string];
const relationships = (links: Relationship[]) => `<Relationships xmlns="${pkg}/relationships">${links.map(([id, kind, target]) => {
  const type = kind === "core-properties" ? `${pkg}/metadata/${kind}` : `${r}/${kind}`;
  return `<Relationship Id="${id}" Type="${type}" Target="${target}"/>`;
}).join("")}</Relationships>`;

function slideXml(slide: PptxSlide, deck: PptxDeck, colors: Palette, index: number, embed: (png: Uint8Array) => string) {
  const g = pptxGeometry;
  const shapes: string[] = [];
  let id = 2;
  const box = (name: string, rect: SlideBox, fill: string, border?: string) => {
    shapes.push(`<p:sp><p:nvSpPr><p:cNvPr id="${id++}" name="${name}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>${shapeProperties(rect, fill, border)}</p:sp>`);
  };
  const text = (name: string, rect: SlideBox, content: string | undefined, style: TextStyle) => {
    if (content) shapes.push(textShape(id++, name, rect, content, style));
  };
  const image = (rect: SlideBox, png?: Uint8Array, width?: number, height?: number) => {
    if (png?.length) shapes.push(picture(id++, embed(png), rect, png, width, height));
  };
  const cover = slide.layout === "cover";
  box("Accent", cover ? g.coverStripe : g.stripe, colors.accent);
  text("Title", cover ? g.coverTitle : g.title, slide.title, { size: cover ? 64 : 40, color: colors.text, bold: true });
  text("Subtitle", cover ? g.coverSubtitle : g.subtitle, slide.subtitle ?? (cover ? deck.subtitle : undefined), { size: cover ? 30 : 22, color: colors.muted });
  text("Badge", g.badge, slide.badge, { size: 16, color: colors.muted, align: "r", bold: true });

  switch (slide.layout) {
    case "cover":
      text("Author", g.coverAuthor, deck.author, { size: 22, color: colors.muted });
      break;
    case "visual":
      image(g.visual, slide.imagePng, slide.imageWidth, slide.imageHeight);
      break;
    case "visual-insights": {
      image(g.insightVisual, slide.imagePng, slide.imageWidth, slide.imageHeight);
      box("Takeaways card", g.insightCard, colors.card, colors.border);
      if (slide.bullets?.length) {
        shapes.push(textShape(id++, "Takeaways", g.insights, slide.bullets,
          { size: pptxBulletFontSize(slide.bullets.length), color: colors.text, bulletColor: colors.secondary }));
      }
      break;
    }
    case "two-up":
      image(g.comparison1, slide.imagePng, slide.imageWidth, slide.imageHeight);
      image(g.comparison2, slide.image2Png, slide.image2Width, slide.image2Height);
      text("First caption", g.caption1, slide.caption1, { size: 19, color: colors.muted, align: "ctr" });
      text("Second caption", g.caption2, slide.caption2, { size: 19, color: colors.muted, align: "ctr" });
      break;
    case "table":
      if (slide.table) shapes.push(tableShape(id++, g.table, slide.table, colors));
      break;
  }
  box("Footer separator", g.footerRule, colors.border);
  text("Source and date", g.footer, [slide.source, slide.date].filter(Boolean).join(" · "), { size: 15, color: colors.muted });
  text("Slide number", g.number, String(index + 1), { size: 15, color: colors.muted, align: "r" });
  return `<p:sld ${namespaces}>${commonSlide(shapes.join(""), colors.background)}${inheritColors}</p:sld>`;
}

function themeXml(theme: PptxTheme, colors: Palette) {
  const entries = { dk1: colors.text, lt1: colors.background, dk2: colors.muted, lt2: colors.card, accent1: colors.accent,
    accent2: colors.secondary, accent3: "29C75A", accent4: "A064BC", accent5: "C0525B", accent6: "607C96", hlink: "0B57B5", folHlink: "8A46C9" };
  const themeColors = Object.entries(entries).map(([tag, hex]) => `<a:${tag}><a:srgbClr val="${hex}"/></a:${tag}>`).join("");
  const font = (tag: string) => `<a:${tag}><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:${tag}>`;
  const fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>';
  const lines = [9525, 19050, 28575].map((w) => `<a:ln w="${w}">${fill}<a:prstDash val="solid"/></a:ln>`).join("");
  return `<a:theme xmlns:a="${a}" name="PersonalBB ${theme}"><a:themeElements><a:clrScheme name="PersonalBB">${themeColors}</a:clrScheme>`
    + `<a:fontScheme name="Arial">${font("majorFont")}${font("minorFont")}</a:fontScheme><a:fmtScheme name="PersonalBB">`
    + `<a:fillStyleLst>${fill.repeat(3)}</a:fillStyleLst><a:lnStyleLst>${lines}</a:lnStyleLst>`
    + `<a:effectStyleLst>${"<a:effectStyle><a:effectLst/></a:effectStyle>".repeat(3)}</a:effectStyleLst>`
    + `<a:bgFillStyleLst>${fill.repeat(3)}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>`;
}

/** A widescreen PresentationML package, with editable text and tables. */
export function buildPptx(deck: PptxDeck): Uint8Array {
  const slides = deck.slides.length ? deck.slides : [{ layout: "cover", title: deck.title } satisfies PptxSlide];
  const colors = pptxColors(deck.theme, deck.accentHex);
  const files: [string, Uint8Array][] = [];
  const encoder = new TextEncoder();
  const add = (path: string, xml: string) => files.push([path, encoder.encode(xmlHeader + xml)]);
  const types: [path: string, type: string][] = [];
  const office = "application/vnd.openxmlformats-officedocument";
  const pres = `${office}.presentationml`;
  const part = (path: string, contentType: string, xml: string) => {
    types.push([path, contentType]);
    add(path, xml);
  };

  add("_rels/.rels", relationships([["rId1", "officeDocument", "ppt/presentation.xml"],
    ["rId2", "core-properties", "docProps/core.xml"], ["rId3", "extended-properties", "docProps/app.xml"]]));
  part("docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml",
    `<cp:coreProperties xmlns:cp="${pkg}/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">`
    + `<dc:title>${esc(deck.title)}</dc:title>${deck.subtitle ? `<dc:subject>${esc(deck.subtitle)}</dc:subject>` : ""}`
    + `${deck.author ? `<dc:creator>${esc(deck.author)}</dc:creator>` : ""}</cp:coreProperties>`);
  part("docProps/app.xml", `${office}.extended-properties+xml`, `<Properties xmlns="${r.replace(/\/relationships$/, "")}/extended-properties">`
    + `<Application>PersonalBB</Application><PresentationFormat>Widescreen</PresentationFormat><Slides>${slides.length}</Slides></Properties>`);

  part("ppt/presentation.xml", `${pres}.presentation.main+xml`, `<p:presentation ${namespaces}>`
    + '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
    + `<p:sldIdLst>${slides.map((_, i) => `<p:sldId id="${256 + i}" r:id="rId${i + 3}"/>`).join("")}</p:sldIdLst>`
    + `<p:sldSz cx="${emu(pptxGeometry.width)}" cy="${emu(pptxGeometry.height)}"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>`);
  add("ppt/_rels/presentation.xml.rels", relationships([["rId1", "slideMaster", "slideMasters/slideMaster1.xml"],
    ["rId2", "presProps", "presProps.xml"], ...slides.map((_, i): Relationship => [`rId${i + 3}`, "slide", `slides/slide${i + 1}.xml`])]));
  part("ppt/presProps.xml", `${pres}.presProps+xml`, `<p:presentationPr ${namespaces}/>`);

  part("ppt/slideMasters/slideMaster1.xml", `${pres}.slideMaster+xml`, `<p:sldMaster ${namespaces}>${commonSlide()}${colorMap}`
    + '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
    + "<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>");
  add("ppt/slideMasters/_rels/slideMaster1.xml.rels", relationships([["rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"],
    ["rId2", "theme", "../theme/theme1.xml"]]));
  part("ppt/slideLayouts/slideLayout1.xml", `${pres}.slideLayout+xml`,
    `<p:sldLayout ${namespaces} type="blank" preserve="1">${commonSlide()}${inheritColors}</p:sldLayout>`);
  add("ppt/slideLayouts/_rels/slideLayout1.xml.rels", relationships([["rId1", "slideMaster", "../slideMasters/slideMaster1.xml"]]));
  part("ppt/theme/theme1.xml", `${office}.theme+xml`, themeXml(deck.theme, colors));

  const media = new Map<Uint8Array, string>();
  for (const [index, slide] of slides.entries()) {
    const links: Relationship[] = [["rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"]];
    const embed = (png: Uint8Array) => {
      let file = media.get(png);
      if (!file) {
        file = `image${media.size + 1}.png`;
        media.set(png, file);
        files.push([`ppt/media/${file}`, png]);
      }
      const id = `rId${links.length + 1}`;
      links.push([id, "image", `../media/${file}`]);
      return id;
    };
    const name = `slide${index + 1}.xml`;
    part(`ppt/slides/${name}`, `${pres}.slide+xml`, slideXml(slide, deck, colors, index, embed));
    add(`ppt/slides/_rels/${name}.rels`, relationships(links));
  }
  add("[Content_Types].xml", `<Types xmlns="${pkg}/content-types">`
    + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    + '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
    + `${types.map(([path, type]) => `<Override PartName="/${path}" ContentType="${type}"/>`).join("")}</Types>`);
  return zip(files);
}
