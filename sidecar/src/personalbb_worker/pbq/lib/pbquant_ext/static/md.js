// A small, safe Markdown renderer. It builds DOM nodes directly (text always goes through text nodes), so nothing in
// the source can become markup. Supported: # headings, paragraphs, - / * / 1. lists (one level, continuation lines),
// ``` fenced code, > quotes, --- rules, **bold**, *em* / _em_, `code`, [text](url) with http(s), mailto or same-site
// absolute paths. Anything else is shown as text.
import { h } from "./core.js";

/**
 * md(text, {link(href, textNode) → Node}) → DocumentFragment. The optional link hook builds internal links (so the
 * caller can route them without a reload).
 */
export function md(src, opts = {}) {
  const frag = document.createDocumentFragment();
  const lines = String(src || "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  const isBlank = (s) => !s || !s.trim();
  const listRe = /^\s{0,3}([-*+]|\d{1,3}[.)])\s+(.*)$/;
  while (i < lines.length) {
    const line = lines[i];
    if (isBlank(line)) { i++; continue; }
    let m;
    if ((m = /^\s{0,3}(```|~~~)\s*([\w+-]*)\s*$/.exec(line))) {
      const fence = m[1], body = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(fence)) body.push(lines[i++]);
      i++;
      const ind = Math.min(99, ...body.filter((l) => l.trim()).map((l) => l.match(/^ */)[0].length));
      frag.append(h("pre.md-code", h("code", { class: m[2] ? "lang-" + m[2].replace(/[^\w-]/g, "") : null }, body.map((l) => l.slice(ind)).join("\n"))));
      continue;
    }
    if ((m = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line))) {
      const level = Math.min(6, m[1].length + (opts.shift || 0));
      frag.append(h("h" + level, inline(m[2], opts)));
      i++;
      continue;
    }
    if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { frag.append(h("hr")); i++; continue; }
    if (/^\s{0,3}>/.test(line)) {
      const body = [];
      while (i < lines.length && /^\s{0,3}>/.test(lines[i])) body.push(lines[i++].replace(/^\s{0,3}>\s?/, ""));
      const q = h("blockquote");
      q.append(md(body.join("\n"), opts));
      frag.append(q);
      continue;
    }
    if ((m = listRe.exec(line))) {
      const ordered = /\d/.test(m[1]);
      const list = h(ordered ? "ol" : "ul");
      if (ordered) { const start = parseInt(m[1], 10); if (start > 1) list.setAttribute("start", String(start)); }
      while (i < lines.length) {
        const lm = listRe.exec(lines[i]);
        if (!lm || /\d/.test(lm[1]) !== ordered) break;
        const parts = [lm[2]];
        i++;
        while (i < lines.length && !isBlank(lines[i]) && !listRe.exec(lines[i]) && /^\s+\S/.test(lines[i])) parts.push(lines[i++].trim());
        list.append(h("li", inline(parts.join(" "), opts)));
        if (i < lines.length && isBlank(lines[i]) && i + 1 < lines.length && listRe.exec(lines[i + 1])) i++;
      }
      frag.append(list);
      continue;
    }
    const para = [];
    while (i < lines.length && !isBlank(lines[i]) && !listRe.exec(lines[i]) && !/^\s{0,3}(#{1,6}\s|```|~~~|>)/.test(lines[i])) para.push(lines[i++].trim());
    frag.append(h("p", inline(para.join(" "), opts)));
  }
  return frag;
}

/** Inline spans → array of nodes. */
export function inline(s, opts = {}) {
  const out = [];
  let buf = "";
  const flush = () => { if (buf) { out.push(document.createTextNode(buf)); buf = ""; } };
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === "\\" && i + 1 < s.length && /[\\`*_\[\]()#+\-.!>]/.test(s[i + 1])) { buf += s[i + 1]; i += 2; continue; }
    if (c === "`") {
      const j = s.indexOf("`", i + 1);
      if (j > i) { flush(); out.push(h("code", s.slice(i + 1, j))); i = j + 1; continue; }
    }
    if ((c === "*" || c === "_") && s[i + 1] === c) {
      const j = s.indexOf(c + c, i + 2);
      if (j > i + 2) { flush(); out.push(h("strong", inline(s.slice(i + 2, j), opts))); i = j + 2; continue; }
    }
    if ((c === "*" || c === "_") && s[i + 1] && s[i + 1] !== " " && (c === "*" || i === 0 || /\W/.test(s[i - 1]))) {
      let j = i + 1;
      while ((j = s.indexOf(c, j)) > 0 && (s[j - 1] === " " || (c === "_" && j + 1 < s.length && /\w/.test(s[j + 1])))) j++;
      if (j > i + 1) { flush(); out.push(h("em", inline(s.slice(i + 1, j), opts))); i = j + 1; continue; }
    }
    if (c === "[") {
      const m = /^\[([^\]]*)\]\(\s*([^)\s]*)\s*\)/.exec(s.slice(i));
      if (m) {
        flush();
        out.push(link(m[2], inline(m[1], opts), opts));
        i += m[0].length;
        continue;
      }
    }
    buf += c;
    i++;
  }
  flush();
  return out;
}

function link(href, kids, opts) {
  if (/^https?:\/\//i.test(href) || /^mailto:/i.test(href)) {
    return h("a.link", { href, target: "_blank", rel: "noopener noreferrer" }, kids);
  }
  if (/^\/(?!\/)/.test(href)) {
    if (opts.link) return opts.link(href, kids);
    return h("a.link", { href }, kids);
  }
  if (/^#[\w-]*$/.test(href)) return h("a.link", { href }, kids);
  return h("span", kids); // unknown scheme (javascript:, data:, relative): text only
}

/** Plain text of a Markdown source, for search. */
export const mdText = (s) => String(s || "")
  .replace(/```[\s\S]*?```/g, " ")
  .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
  .replace(/`([^`]*)`/g, "$1")
  .replace(/^\s{0,3}(?:#{1,6}|>|[-*+]|\d{1,3}[.)])\s+/gm, "")
  .replace(/\*\*([^*]+)\*\*/g, "$1")
  .replace(/\*([^*\s][^*]*)\*/g, "$1")
  .replace(/\s+/g, " ").trim();
