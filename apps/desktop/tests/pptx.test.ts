import assert from "node:assert/strict";
import { posix } from "node:path";
import { test } from "node:test";
import { buildPptx, parsePngDimensions, type PptxDeck, type PptxTheme } from "../src/shell/pptx";
import { crc32 } from "../src/shell/xlsx";

function pngHeader(width: number, height: number): Uint8Array {
  const bytes = new Uint8Array(33);
  bytes.set([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82]);
  const view = new DataView(bytes.buffer);
  view.setUint32(16, width);
  view.setUint32(20, height);
  bytes.set([8, 6, 0, 0, 0], 24);
  view.setUint32(29, crc32(bytes.subarray(12, 29)));
  return bytes;
}

function unzip(bytes: Uint8Array) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const u16 = (at: number) => view.getUint16(at, true);
  const u32 = (at: number) => view.getUint32(at, true);
  assert.equal(u32(0), 0x04034b50, "first local file header");
  const end = bytes.length - 22;
  assert.equal(u32(end), 0x06054b50, "end of central directory");
  assert.equal(u16(end + 8), u16(end + 10));
  const files = new Map<string, Uint8Array>();
  const decode = new TextDecoder();
  let offset = u32(end + 16);
  assert.equal(offset + u32(end + 12), end);
  for (let i = 0; i < u16(end + 10); i++) {
    assert.equal(u32(offset), 0x02014b50, "central directory entry");
    const local = u32(offset + 42), nameLength = u16(offset + 28), size = u32(offset + 24);
    const name = decode.decode(bytes.subarray(offset + 46, offset + 46 + nameLength));
    assert.equal(u32(local), 0x04034b50, name);
    assert.equal(u16(offset + 10), 0, `${name} is stored without compression`);
    assert.equal(u32(local + 22), size);
    const start = local + 30 + u16(local + 26) + u16(local + 28);
    assert.equal(decode.decode(bytes.subarray(local + 30, local + 30 + u16(local + 26))), name);
    const data = bytes.subarray(start, start + size);
    assert.equal(crc32(data), u32(offset + 16), `${name} CRC-32`);
    assert(!files.has(name), `${name} is unique`);
    files.set(name, data);
    offset += 46 + nameLength + u16(offset + 30) + u16(offset + 32);
  }
  assert.equal(offset, end);
  return files;
}

const invalidXml = /[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\u{10000}-\u{10ffff}]/u;
const badEntity = /&(?!(?:amp|lt|gt|quot|apos);)/;

// The writer emits only a declaration, tags, attributes and character data. Check this subset strictly in standalone Node.
function assertXml(document: string, name: string) {
  assert(!invalidXml.test(document), `${name} contains only XML 1.0 characters`);
  const declaration = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
  assert(document.startsWith(declaration), name);
  const tokens = /<\/?[\w:.-]+(?:\s+[\w:.-]+="[^"<]*")*\s*\/?>|[^<]+/gy;
  const stack: string[] = [];
  let roots = 0;
  let position = declaration.length;
  while (position < document.length) {
    tokens.lastIndex = position;
    const token = tokens.exec(document)?.[0];
    assert(token, `${name} at ${position}`);
    assert(!badEntity.test(token), `${name} has balanced entity references at ${position}`);
    position += token.length;
    if (!token.startsWith("<")) {
      assert(!token.includes("]]>") && (stack.length || !token.trim()), `${name} character data`);
      continue;
    }
    const tag = /^<\/?([\w:.-]+)/.exec(token)![1];
    if (token.startsWith("</")) {
      assert.equal(token, `</${tag}>`, name);
      assert.equal(stack.pop(), tag, `${name} matching end tag`);
    } else {
      if (!stack.length) roots++;
      const attributes = [...token.matchAll(/\s+([\w:.-]+)="[^"]*"/g)].map((match) => match[1]);
      assert.equal(new Set(attributes).size, attributes.length, `${name} unique attributes`);
      if (!token.endsWith("/>")) stack.push(tag);
    }
  }
  assert.equal(roots, 1, `${name} has one root`);
  assert.deepEqual(stack, [], `${name} has no unclosed tags`);
}

const png = pngHeader(400, 300), portrait = pngHeader(240, 480);
const unusual = `A\u0000\u0001\u000b\u001f\ud800Z\udfff\ufffe\uffff & < > " ' ç 📈`;
const escaped = "AZ &amp; &lt; &gt; &quot; &apos; ç 📈";
const fixture: PptxDeck = {
  title: unusual, subtitle: "Financial markets", author: `Desk ${unusual}`, theme: "dark",
  slides: [
    { layout: "cover", title: unusual, badge: "MARKETS" },
    { layout: "visual", title: "Visual", imagePng: png, imageWidth: 1920, imageHeight: 1080, source: `Source ${unusual}`, date: "2026-12-03" },
    { layout: "visual-insights", title: "Takeaways", imagePng: png, bullets: [unusual, "Trend since September"] },
    { layout: "two-up", title: "Comparison", imagePng: png, image2Png: portrait, caption1: "Daily", caption2: "Monthly" },
    { layout: "table", title: "Returns", table: { headers: ["Security", "Return"], rows: [[unusual, "+4%"], ["PETR4"], ["WEGE3", "-2%", "BRL"]] } },
  ],
};

test("PNG dimensions validate the signature, IHDR and dimensions, including offset views", () => {
  const bytes = new Uint8Array(5 + png.length);
  bytes.set(png, 5);
  assert.deepEqual(parsePngDimensions(bytes.subarray(5)), { width: 400, height: 300 });
  assert.equal(parsePngDimensions(png.subarray(0, 23)), null);
  const badSignature = png.slice(); badSignature[0] = 0;
  const badChunkType = png.slice(); badChunkType[12] = 0;
  const badChunkSize = png.slice(); badChunkSize[11] = 0;
  for (const invalid of [badSignature, badChunkType, badChunkSize, pngHeader(0, 300), pngHeader(400, 0x80000000)]) {
    assert.equal(parsePngDimensions(invalid), null);
  }
});

const themes: [PptxTheme, string, string][] = [["dark", "0A0E14", "F29100"], ["light", "FFFFFF", "0B57B5"], ["minimal", "FFFFFF", "1F2937"]];
for (const [theme, background, accent] of themes) {
  test(`${theme} deck contains five well-formed slide layouts and resolves every package relationship`, () => {
    const files = unzip(buildPptx({ ...fixture, theme }));
    const xml = (name: string) => {
      assert(files.has(name), name);
      return new TextDecoder("utf-8", { fatal: true }).decode(files.get(name));
    };
    for (const name of ["[Content_Types].xml", "_rels/.rels", "docProps/core.xml", "docProps/app.xml", "ppt/presentation.xml",
      "ppt/presProps.xml", "ppt/_rels/presentation.xml.rels", "ppt/slideMasters/slideMaster1.xml", "ppt/slideMasters/_rels/slideMaster1.xml.rels",
      "ppt/slideLayouts/slideLayout1.xml", "ppt/slideLayouts/_rels/slideLayout1.xml.rels", "ppt/theme/theme1.xml", "ppt/media/image1.png", "ppt/media/image2.png"]) {
      assert(files.has(name), name);
    }
    const slide = (index: number) => xml(`ppt/slides/slide${index}.xml`);
    const overrides = xml("[Content_Types].xml");
    for (const [name, bytes] of files) {
      if (name.endsWith(".png")) continue;
      const content = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      assertXml(content, name);
      if (name.endsWith(".rels")) {
        const ownerDirectory = name === "_rels/.rels" ? "." : posix.dirname(posix.dirname(name));
        for (const [, target] of content.matchAll(/Target="([^"]+)"/g)) {
          assert(files.has(posix.normalize(posix.join(ownerDirectory, target))), `${name} → ${target}`);
        }
      } else if (name !== "[Content_Types].xml") assert(overrides.includes(`PartName="/${name}"`), name);
    }
    for (let i = 1; i <= 5; i++) {
      assert(slide(i).includes(`<a:srgbClr val="${background}"/>`));
      assert(slide(i).includes(`<a:srgbClr val="${accent}"/>`));
      assert(slide(i).includes(`name="Slide number"`));
      assert(slide(i).includes(`>${i}</a:t>`));
      assert(files.has(`ppt/slides/_rels/slide${i}.xml.rels`));
    }
    assert.match(xml("ppt/presentation.xml"), /<p:sldSz cx="12192000" cy="6858000"/);
    assert.match(xml("docProps/app.xml"), /<Slides>5<\/Slides>/);
    assert(xml("docProps/core.xml").includes(`<dc:title>${escaped}</dc:title>`));
    assert(slide(1).includes(`>${escaped}</a:t>`));
    assert.match(slide(1), /Financial markets/);
    assert.match(slide(1), /name="Author"/);
    assert.doesNotMatch(slide(1), /<p:pic>/);
    assert.match(slide(2), /<p:pic>[\s\S]*?<a:ext cx="6172200" cy="4629150"\/>/); // 4:3, from IHDR rather than the supplied 16:9 size.
    assert(slide(2).includes(`Source ${escaped} · 2026-12-03`));
    assert.equal((slide(3).match(/<a:buChar/g) ?? []).length, 2);
    assert(slide(3).includes(escaped));
    assert.equal((slide(4).match(/<p:pic>/g) ?? []).length, 2);
    assert.match(slide(4), /<a:blip r:embed="rId3"\/>[\s\S]*?<a:ext cx="2066925" cy="4133850"\/>/);
    assert.match(xml("ppt/slides/_rels/slide4.xml.rels"), /Id="rId3"[^>]+Target="..\/media\/image2\.png"/);
    assert.match(slide(4), /Daily[\s\S]+Monthly/);
    assert.match(slide(5), /<a:tbl>/);
    assert.equal((slide(5).match(/<a:gridCol/g) ?? []).length, 3);
    assert.equal((slide(5).match(/<a:tr /g) ?? []).length, 4);
    assert.equal((slide(5).match(/<a:tc>/g) ?? []).length, 12);
    assert(slide(5).includes(escaped));
    assert.deepEqual(files.get("ppt/media/image1.png"), png);
    assert.deepEqual(files.get("ppt/media/image2.png"), portrait);
    assert.equal([...files.keys()].filter((name) => name.endsWith(".png")).length, 2);
  });
}

test("custom accent is normalized and invalid accent is replaced by the theme default", () => {
  const slide = (accentHex: string) => new TextDecoder().decode(unzip(buildPptx({ ...fixture, accentHex })).get("ppt/slides/slide1.xml"));
  assert.match(slide("#29c75a"), /val="29C75A"/);
  assert.match(slide('x"/><injected/>'), /val="F29100"/);
  assert.doesNotMatch(slide('x"/><injected/>'), /<injected\/>/);
});

test("missing IHDR uses supplied dimensions, then defaults to widescreen", () => {
  const imagePng = new Uint8Array([1, 2, 3]);
  const bytes = buildPptx({ title: "Fallbacks", theme: "light", slides: [
    { title: "Square", layout: "visual", imagePng, imageWidth: 500, imageHeight: 500 },
    { title: "Widescreen", layout: "visual", imagePng, imageWidth: -1, imageHeight: 500 },
  ] });
  const files = unzip(bytes);
  const slide = (index: number) => new TextDecoder().decode(files.get(`ppt/slides/slide${index}.xml`));
  assert.match(slide(1), /<p:pic>[\s\S]*?<a:ext cx="4629150" cy="4629150"\/>/);
  assert.match(slide(2), /<p:pic>[\s\S]*?<a:ext cx="8229600" cy="4629150"\/>/);
});

test("an empty deck falls back to a single cover", () => {
  const files = unzip(buildPptx({ title: "Empty draft", theme: "minimal", slides: [] }));
  const xml = new TextDecoder().decode(files.get("ppt/slides/slide1.xml"));
  assert.match(xml, /<a:t xml:space="preserve">Empty draft<\/a:t>/);
  assert.equal(files.has("ppt/slides/slide2.xml"), false);
});
