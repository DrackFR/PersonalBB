// NOTE: research note reader + editor in one screen (docs/rms.md, "UI" and routes of rms.py / rmsoffice.py).
//   NOTE NEW [ticker] [template]   new note        NOTE <id>   reader        NOTE <id> EDIT   editor
import "./note.css";
import { API_BASE, api, post } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { actBtn, head, menuAct, redBar } from "../screen";
import { load as loadState, save as saveState } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { md } from "./ai";
import {
  DEFAULT_NOTE_FIELDS, DOC_TYPES_FALLBACK, applyFormat, changedValues, conflictMessage, fillTitle, insertAt, mailtoUrl, parseTags, parseTickers,
  quarterOf, snapshotMarkdown, valueText, type Fmt,
} from "./note-core";
import { fieldInput, loadDefs, openFieldEditor, type FieldDef, type FieldInput } from "./udfedit";

const err = (e: unknown) => String((e as Error)?.message ?? e);
const today = () => new Date().toISOString().slice(0, 10);
const enc = encodeURIComponent;

async function download(path: string, name: string) {
  try {
    const r = await fetch(API_BASE + path);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const a = el("a", { href: URL.createObjectURL(await r.blob()), download: name });
    document.body.append(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  } catch (e) { toast(err(e)); }
}

/** Opens ASK in a new tab (the note stays open) with a question typed in the box (ASK reads pbb.ask.pending once,
 *  nothing is sent). Falls back to the same panel where the host has no tabs. */
function askAbout(v: View, q: string) {
  try { sessionStorage.setItem("pbb.ask.pending", q); } catch { /* storage off */ }
  if (v.newTab) v.newTab({ fn: "ASK", tails: [] }); else v.run("ASK");
}

const btn = (label: string, run: (e: Event) => void, cls = "btn sm", title?: string) =>
  el("button", { type: "button", class: cls, title, onclick: run }, label);

const box = (title: string, body: Node | Node[], extra?: Node | null) =>
  el("div", { class: "nt-box" }, el("h4", {}, title, el("span", { class: "sp" }), extra), el("div", { class: "nt-in" }, body));

function tickerChips(tks: string[]) {
  return tks.map((x) => el("span", { class: "nt-tk", "data-sec": x }, x));
}

interface Tpl { id: string; group: string; name_pt: string; name_en: string; doc_type: string; title_pattern: string; body: string; fields: string[]; tags: string[] }

function render(v: View) {
  const tails = v.ctx.tails;
  const first = (tails[0] ?? "").toUpperCase();
  const cleanups: (() => void)[] = [];
  v.onDispose(() => cleanups.forEach((f) => f()));
  if (/^\d+$/.test(first)) {
    const id = Number(first);
    const edit = (tails[1] ?? "").toUpperCase() === "EDIT";
    loading(v, "RMS");
    void api<any>(`/api/rms/docs/${id}`, { signal: v.signal }).then((d) => {
      v.subtitle(d.title);
      if (edit) editor(v, d, {}, cleanups); else reader(v, d, cleanups);
    }, (e) => showError(v, e));
  } else {
    const rest = tails.filter((x, i) => !(i === 0 && x.toUpperCase() === "NEW"));
    const tk = (rest[0] ?? v.ctx.security ?? "").toUpperCase();
    editor(v, null, { ticker: tk, template: rest[1] }, cleanups);
  }
}

// ------------------------------------------------------------------------------------------------------- reader

function reader(v: View, d: any, _cleanups: (() => void)[]) {
  const tks: string[] = d.tickers ?? [];
  const refresh = () => v.retail([String(d.id)]);
  const act = async (body: any, msg?: string, then?: (r: any) => void) => {
    try { const r = await post("/api/rms", body); if (msg) toast(msg); then ? then(r) : refresh(); } catch (e) { toast(err(e)); }
  };
  let verView: any = null;

  const bar = redBar({
    acts: [
      actBtn(1, t("Editar", "Edit"), () => v.retail([String(d.id), "EDIT"])),
      actBtn(2, t("Campos", "Fields"), () => tks[0] && openFieldEditor(tks[0], { onSaved: refresh }), { disabled: !tks.length }),
      menuAct(3, t("Exportar", "Export"), () => (["docx", "md", "html"] as const).map((f) => ({
        label: `.${f}`, run: () => void download(`/api/rms/docs/${d.id}/export?format=${f}`, `${(d.title || "note").replace(/[^\w.-]+/g, "_")}.${f}`) }))),
      menuAct(4, t("Compartilhar", "Share"), () => [
        { label: t("Enviar por e-mail", "Send by e-mail"), run: () => { location.href = mailtoUrl(d.title, d.body ?? ""); } },
        { label: t("Copiar como markdown", "Copy as markdown"), run: () => { void navigator.clipboard?.writeText(`# ${d.title}\n\n${d.body ?? ""}`); toast(t("Copiado", "Copied")); } },
      ]),
      actBtn(5, t("Perguntar à IA", "Ask AI"), () => askAbout(v, `Using my research note '${d.title}' on ${tks.join(", ") || "the topic"}, `)),
      menuAct(6, t("Mais", "More"), () => [
        { label: d.pinned ? t("Desafixar", "Unpin") : t("Fixar", "Pin"), run: () => void act({ op: "pin", id: d.id, pinned: !d.pinned }) },
        { label: t("Duplicar", "Duplicate"), run: () => void act({ op: "duplicate", id: d.id }, t("Nota duplicada", "Note duplicated"), (r) => { const nid = r?.id ?? r?.doc?.id; if (nid) v.retail([String(nid)]); }) },
        { label: d.status === "archived" ? t("Desarquivar", "Unarchive") : t("Arquivar", "Archive"), run: () => void act({ op: "archive", id: d.id, archived: d.status !== "archived" }) },
        { label: t("Versões", "Versions"), run: () => root.querySelector(".nt-versions")?.scrollIntoView({ block: "center" }) },
        { label: t("Excluir", "Delete"), sep: true, run: () => { if (confirm(t(`Excluir a nota "${d.title}"?`, `Delete note "${d.title}"?`))) void act({ op: "delete", id: d.id }, t("Nota excluída", "Note deleted"), () => v.run("RMS")); } },
      ]),
    ],
    right: [t("Nota de pesquisa", "Research note")],
  });
  v.tool.replaceChildren(head(bar));

  const body = el("div", { class: "nt-md" });
  const paintBody = () => {
    const src = verView ?? d;
    body.replaceChildren(md(src.body ?? ""));
  };

  // data snapshot at publication
  const snapEntries = Object.entries(d.snapshot ?? {}) as [string, any][];
  const snapBox = snapEntries.length ? box(t("Dados na publicação", "Data snapshot at publication"), snapEntries.map(([tk, s]) =>
    el("div", { style: { marginBottom: "4px" } },
      el("div", {}, el("span", { class: "nt-tk", "data-sec": tk }, tk), ` ${s.name ?? ""} · ${s.price != null ? `${num(s.price, 2)} ${s.currency ?? ""}` : "—"} · ${t("em", "as of")} ${date(s.price_date)}`),
      Object.keys(s.fields ?? {}).length ? el("div", { class: "nt-snap" }, Object.entries(s.fields).map(([k, val]) => {
        // long texts (thesis, catalysts, risks) stay one line here: the full text is in the tooltip and in UDF
        const full = valueText((val as any)?.value ?? val);
        const short = full.length > 48 ? `${full.slice(0, 47)}…` : full;
        return el("div", { title: full.length > 48 ? full : undefined }, el("span", {}, k.replace(/^UD_(BUYSIDE_EQ_)?/, "")), el("b", {}, short));
      })) : null))) : null;

  const fs: any[] = d.fields_set ?? [];
  const fsBox = fs.length ? box(t("Campos definidos com esta nota", "Fields set with this note"), fs.map((f) =>
    el("div", { class: "nt-row" }, el("span", { class: "nt-tk", "data-sec": f.ticker }, f.ticker), el("span", { class: "grow", title: f.field }, f.field.replace(/^UD_(BUYSIDE_EQ_)?/, "")),
      el("span", { class: "muted" }, valueText(f.old) || "—"), "→", el("b", {}, valueText(f.new))))) : null;

  // attachments
  const attList = el("div", {});
  const paintAtt = () => attList.replaceChildren(...(d.attachments ?? []).map((a: any) => el("div", { class: "nt-row" },
    el("button", { type: "button", class: "nt-link grow", onclick: () => void download(`/api/rms/attachments/${a.id}`, a.name) }, a.name),
    el("span", { class: "muted" }, `${Math.max(1, Math.round((a.size ?? 0) / 1024))} KB`),
    btn("×", () => { if (confirm(t(`Remover ${a.name}?`, `Remove ${a.name}?`))) void act({ op: "detach", attachment_id: a.id }); }, "btn sm ghost", t("Remover", "Remove")))));
  paintAtt();
  const upload = async (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      const mime = f.type ? `&mime=${encodeURIComponent(f.type)}` : "";
      try { await post(`/api/rms/upload?doc_id=${d.id}${mime}`, await f.arrayBuffer(), { "X-Filename": encodeURIComponent(f.name) }, { timeoutMs: 120_000 }); }
      catch (e) { toast(`${f.name}: ${err(e)}`); }
    }
    refresh();
  };
  const picker = el("input", { type: "file", multiple: true, hidden: true, onchange: () => picker.files && void upload(picker.files) }) as HTMLInputElement;
  const drop = el("div", { class: "nt-drop", onclick: () => picker.click() }, t("Arraste arquivos aqui ou clique para anexar", "Drop files here or click to attach"));
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer?.files.length) void upload(e.dataTransfer.files); });

  // comments
  const comments: any[] = d.comments ?? [];
  let quote = "";
  const cmBox = el("div", {});
  const paintComments = () => {
    const newTa = el("textarea", { class: "field", placeholder: t("Comentar…", "Comment…") }) as HTMLTextAreaElement;
    const qLine = el("div", { class: "q muted" });
    const showQ = () => { qLine.textContent = quote ? `“${quote.slice(0, 160)}”` : ""; };
    const quoteBtn = btn(t("Citar seleção", "Quote selection"), () => {
      const s = window.getSelection()?.toString().trim() ?? "";
      if (!s || !body.contains(window.getSelection()?.anchorNode ?? null)) { toast(t("Selecione um trecho do texto", "Select some text in the note")); return; }
      quote = s; showQ();
    });
    quoteBtn.addEventListener("mousedown", (e) => e.preventDefault());
    const send = btn(t("Comentar", "Comment"), async () => {
      if (!newTa.value.trim()) return;
      await act({ op: "comment", id: d.id, body: newTa.value.trim(), quote: quote || undefined });
    }, "btn sm primary");
    const one = (c: any, reply: boolean): HTMLElement => {
      const replyBox = el("div", { hidden: true });
      return el("div", { class: `nt-cm${c.resolved ? " res" : ""}${reply ? " re" : ""}` },
        el("div", { class: "nt-meta" }, el("b", {}, c.author || "—"), date(c.created_at), c.resolved ? t("resolvido", "resolved") : null),
        c.quote ? el("div", { class: "q" }, c.quote) : null,
        el("div", { style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" } }, c.body),
        el("div", { class: "nt-acts" },
          reply ? null : btn(t("Responder", "Reply"), () => { replyBox.hidden = !replyBox.hidden; }, "nt-link"),
          reply ? null : btn(c.resolved ? t("Reabrir", "Reopen") : t("Resolver", "Resolve"), () => void act({ op: "comment_resolve", comment_id: c.id, resolved: !c.resolved }), "nt-link"),
          btn(t("Excluir", "Delete"), () => { if (confirm(t("Excluir o comentário?", "Delete the comment?"))) void act({ op: "comment_delete", comment_id: c.id }); }, "nt-link")),
        reply ? null : (() => {
          const ta = el("textarea", { class: "field" }) as HTMLTextAreaElement;
          replyBox.append(ta, btn(t("Enviar", "Send"), () => { if (ta.value.trim()) void act({ op: "comment", id: d.id, body: ta.value.trim(), parent_id: c.id }); }, "btn sm primary"));
          return replyBox;
        })());
    };
    const tops = comments.filter((c) => !c.parent_id);
    cmBox.replaceChildren(
      ...tops.flatMap((c) => [one(c, false), ...comments.filter((r) => r.parent_id === c.id).map((r) => one(r, true))]),
      el("div", { class: "nt-comment" }, qLine, newTa, el("div", { class: "nt-acts" }, send, quoteBtn)));
  };
  paintComments();

  // versions
  const verBox = el("div", {});
  const vers: any[] = d.versions ?? [];
  verBox.replaceChildren(...vers.map((x) => el("div", { class: "nt-row" },
    el("b", {}, `v${x.version}`), el("span", { class: "grow" }, x.title), el("span", { class: "muted" }, date(x.saved_at)),
    x.version === d.version ? el("span", { class: "muted" }, t("atual", "current")) : null,
    btn(t("Ver", "View"), async () => {
      try { verView = await api<any>(`/api/rms/docs/${d.id}/versions/${x.version}`); paintVerBanner(); paintBody(); } catch (e) { toast(err(e)); }
    }, "nt-link"))));
  const verBanner = el("div", { hidden: true });
  const paintVerBanner = () => {
    verBanner.hidden = !verView;
    if (!verView) return;
    verBanner.className = "nt-banner";
    fill(verBanner, el("span", {}, `${t("Versão antiga", "Old version")} v${verView.version} · ${verView.title}`),
      verView.version !== d.version ? btn(t("Restaurar", "Restore"), () => { if (confirm(t(`Restaurar a versão ${verView.version}?`, `Restore version ${verView.version}?`))) void act({ op: "restore_version", id: d.id, version: verView.version }, t("Versão restaurada", "Version restored")); }, "btn sm primary") : null,
      btn(t("Voltar à atual", "Back to current"), () => { verView = null; paintVerBanner(); paintBody(); }));
  };

  paintBody();
  const typeRow = DOC_TYPES_FALLBACK.find(([k]) => k === d.doc_type);
  const typeLabel = typeRow ? t(typeRow[1], typeRow[2]) : (d.doc_type ?? "");
  const root = el("div", { class: "nt-root" }, el("div", { class: "nt-pad" },
    el("h2", { class: "nt-title" }, d.title),
    el("div", { class: "nt-meta" },
      el("span", {}, typeLabel), ...tickerChips(tks),
      ...(d.tags ?? []).map((x: string) => el("span", { class: "nt-tag" }, x)),
      d.owner ? el("span", {}, `${t("Dono", "Owner")}: `, el("b", {}, d.owner)) : null,
      d.team ? el("span", {}, `${t("Time", "Team")}: `, el("b", {}, d.team)) : null,
      el("span", {}, date(d.doc_date)),
      el("span", { class: `nt-status ${d.status}` }, d.status), el("span", {}, `v${d.version}`)),
    el("div", { class: "nt-cols", style: { marginTop: "8px" } },
      el("div", { class: "nt-main" }, verBanner, snapBox, el("div", { class: "nt-box" }, el("div", { class: "nt-in" }, body)), fsBox),
      el("div", { class: "nt-side" },
        box(t("Anexos", "Attachments"), [attList, drop, picker]),
        box(`${t("Comentários", "Comments")} (${comments.length})`, cmBox),
        el("div", { class: "nt-versions" }, box(`${t("Versões", "Versions")} (${vers.length})`, verBox))))));
  v.body.replaceChildren(root);
  v.status({ source: "RMS", badge: "manual", badgeText: t("pessoal", "personal") });
}

// ------------------------------------------------------------------------------------------------------- editor

function editor(v: View, doc: any | null, init: { ticker?: string; template?: string }, cleanups: (() => void)[]) {
  loading(v, "RMS");
  void (async () => {
    const [meta, tplR, defs] = await Promise.all([
      api<any>("/api/rms/meta", { signal: v.signal }).catch(() => null),
      api<any>("/api/rms/templates", { signal: v.signal }).catch(() => null),
      loadDefs().catch(() => [] as FieldDef[]),
    ]);
    build(v, doc, init, cleanups, meta, (tplR?.templates ?? []) as Tpl[], defs);
  })().catch((e) => showError(v, e));
}

function build(v: View, doc: any | null, init: { ticker?: string; template?: string }, cleanups: (() => void)[], meta: any, tpls: Tpl[], defs: FieldDef[]) {
  const draftKey = `pbb.note.draft.${doc?.id ?? "new"}`;
  let dirty = false;
  let baseVersion: number | null = doc?.version ?? null;
  let tplId: string = doc?.template ?? "";
  let railNames: string[] = DEFAULT_NOTE_FIELDS;
  const types: [string, string][] = (meta?.types?.length ? meta.types.map((x: any) => [x.doc_type, t(x.label_pt ?? x.doc_type, x.label_en ?? x.doc_type)] as [string, string]) : []);
  for (const [k, pt, en] of DOC_TYPES_FALLBACK) if (!types.some(([x]) => x === k)) types.push([k, t(pt, en)]);

  const inp = (value: string, o: Record<string, unknown> = {}) => el("input", { class: "field sm", type: "text", spellcheck: "false", value, ...o }) as HTMLInputElement;
  const fTitle = inp(doc?.title ?? "", { placeholder: t("Título", "Title") });
  const fType = el("select", { class: "field sm" }, ...types.map(([k, l]) => el("option", { value: k }, l))) as HTMLSelectElement;
  fType.value = doc?.doc_type ?? "note";
  const fTickers = inp((doc?.tickers ?? (init.ticker ? [init.ticker] : [])).join(", "), { placeholder: "AAPL, MSFT" });
  const fTags = inp((doc?.tags ?? []).join(", "));
  const fTeam = inp(doc?.team ?? meta?.defaults?.team ?? "");
  const fOwner = inp(doc?.owner ?? meta?.defaults?.owner ?? "");
  const fDate = inp(doc?.doc_date ?? today(), { type: "date" });
  const fStatus = el("select", { class: "field sm" }, el("option", { value: "draft" }, t("Rascunho", "Draft")), el("option", { value: "published" }, t("Publicada", "Published"))) as HTMLSelectElement;
  fStatus.value = doc?.status === "published" ? "published" : "draft";
  const ta = el("textarea", { class: "nt-ta", spellcheck: "false", placeholder: t("Escreva em markdown…", "Write in markdown…") }) as HTMLTextAreaElement;
  ta.value = doc?.body ?? "";
  const fTpl = el("select", { class: "field sm" }, el("option", { value: "" }, t("— modelo —", "— template —")),
    ...tpls.map((x) => el("option", { value: x.id }, `${x.group}: ${t(x.name_pt, x.name_en)}`))) as HTMLSelectElement;
  fTpl.value = tplId;

  const banner = el("div", { hidden: true });
  const showBanner = (kids: Node[], cls = "nt-banner") => { banner.className = cls; banner.hidden = !kids.length; banner.replaceChildren(...kids); };
  const primary = () => parseTickers(fTickers.value)[0] ?? "";

  const collect = () => ({ title: fTitle.value, doc_type: fType.value, tickers: fTickers.value, tags: fTags.value, team: fTeam.value, owner: fOwner.value,
    doc_date: fDate.value, status: fStatus.value, body: ta.value, template: tplId });
  const apply = (s: any) => {
    fTitle.value = s.title ?? ""; fType.value = s.doc_type ?? "note"; fTickers.value = s.tickers ?? ""; fTags.value = s.tags ?? "";
    fTeam.value = s.team ?? ""; fOwner.value = s.owner ?? ""; fDate.value = s.doc_date ?? today(); fStatus.value = s.status ?? "draft"; ta.value = s.body ?? ""; tplId = s.template ?? "";
  };

  // --- preview
  const pv = el("div", { class: "nt-pv nt-md", hidden: true });
  const split = el("div", { class: "nt-split" }, ta, pv);
  let preview = !!loadState("pbb.note.preview", false);
  const paintPreview = () => {
    split.classList.toggle("two", preview && split.clientWidth > 700);
    pv.hidden = !preview;
    if (preview) pv.replaceChildren(md(ta.value));
  };
  const markDirty = () => { dirty = true; if (preview) paintPreview(); };
  for (const c of [fTitle, fType, fTickers, fTags, fTeam, fOwner, fDate, fStatus, ta]) c.addEventListener("input", markDirty);

  // --- autosave of the draft text
  const timer = window.setInterval(() => { if (dirty) saveState(draftKey, { ...collect(), at: Date.now() }); }, 4000);
  const beforeUnload = (e: BeforeUnloadEvent) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", beforeUnload);
  cleanups.push(() => { clearInterval(timer); window.removeEventListener("beforeunload", beforeUnload); if (dirty) saveState(draftKey, { ...collect(), at: Date.now() }); });

  const saved = loadState<any>(draftKey, null);
  if (saved && JSON.stringify({ ...saved, at: 0 }) !== JSON.stringify({ ...collect(), at: 0 })) {
    showBanner([el("span", {}, t("Há um rascunho não salvo desta nota (autosave).", "There is an unsaved draft of this note (autosave).")),
      btn(t("Recuperar", "Recover"), () => { apply(saved); dirty = true; showBanner([]); paintPreview(); void paintRail(); }, "btn sm primary"),
      btn(t("Descartar", "Discard"), () => { saveState(draftKey, null); showBanner([]); })]);
  }

  // --- template
  async function companyName(tk: string): Promise<string | null> {
    if (!tk) return null;
    try { return (await api<any>(`/api/rms/snapshot/${enc(tk)}`)).name ?? null; } catch { return null; }
  }
  async function applyTemplate(id: string) {
    const tp = tpls.find((x) => x.id === id);
    tplId = id;
    if (!tp) return;
    const tk = primary();
    fTitle.value = fillTitle(tp.title_pattern, { name: await companyName(tk), ticker: tk, date: fDate.value });
    if (tp.doc_type) fType.value = tp.doc_type;
    if (!ta.value.trim() || confirm(t("Substituir o texto pelo modelo?", "Replace the text with the template?"))) ta.value = tp.body ?? "";
    fTags.value = parseTags([fTags.value, ...(tp.tags ?? [])].join(",")).join(", ");
    if (tp.fields?.length) railNames = tp.fields;
    markDirty();
    void paintRail();
  }
  fTpl.addEventListener("change", () => void applyTemplate(fTpl.value));

  // --- toolbar
  const edit = (e: { text: string; start: number; end: number }) => { ta.value = e.text; ta.focus(); ta.setSelectionRange(e.start, e.end); markDirty(); };
  const fmtBtn = (label: string, fmt: Fmt, title: string) => btn(label, () => edit(applyFormat(ta.value, ta.selectionStart, ta.selectionEnd, fmt)), "btn sm ghost", title);
  const insertData = btn(t("Inserir dados", "Insert data"), async () => {
    const tk = primary();
    if (!tk) { toast(t("Informe um ticker", "Enter a ticker")); return; }
    try {
      const s = await api<any>(`/api/rms/snapshot/${enc(tk)}`);
      const labels: Record<string, string> = {}; for (const d of defs) labels[d.field] = d.label;
      edit(insertAt(ta.value, ta.selectionEnd, snapshotMarkdown({ ticker: tk, ...s }, labels)));
    } catch (e) { toast(err(e)); }
  }, "btn sm", t("Tabela com preço, múltiplos, consenso e campos UD", "Table with price, multiples, consensus and UD fields"));
  const insertChart = btn(t("Inserir gráfico", "Insert chart"), () => {
    const tk = primary(); if (!tk) { toast(t("Informe um ticker", "Enter a ticker")); return; }
    edit(insertAt(ta.value, ta.selectionEnd, `\`CHART ${tk} 1Y\``));
  }, "btn sm", t("Referência a um comando do terminal", "Reference to a terminal command"));
  const tb = el("div", { class: "nt-tb" },
    fmtBtn("B", "bold", t("Negrito", "Bold")), fmtBtn("I", "italic", t("Itálico", "Italic")), fmtBtn("H2", "h2", "H2"), fmtBtn("H3", "h3", "H3"),
    fmtBtn("•", "ul", t("Lista", "Bullets")), fmtBtn("1.", "ol", t("Lista numerada", "Numbered")), fmtBtn("▦", "table", t("Tabela", "Table")),
    fmtBtn("Link", "link", "Link"), fmtBtn("❝", "quote", t("Citação", "Quote")),
    el("span", { class: "sep" }), insertData, insertChart,
    el("span", { style: { flex: "1" } }),
    btn(t("Pré-visualizar", "Preview"), () => { preview = !preview; saveState("pbb.note.preview", preview); paintPreview(); }, "btn sm"));
  ta.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k === "b") { e.preventDefault(); edit(applyFormat(ta.value, ta.selectionStart, ta.selectionEnd, "bold")); }
    else if (k === "i") { e.preventDefault(); edit(applyFormat(ta.value, ta.selectionStart, ta.selectionEnd, "italic")); }
  });

  // --- rail: UD fields of the primary ticker
  const rail = el("div", {});
  let railRows: { d: FieldDef; inp: FieldInput; orig: unknown; row: HTMLElement }[] = [];
  let railTk = "";
  const resolve = (n: string) => defs.find((d) => d.field === n) ?? defs.find((d) => d.field.endsWith(`_${n}`));
  async function paintRail() {
    const tk = primary();
    railTk = tk;
    railRows = [];
    if (!tk) { rail.replaceChildren(el("div", { class: "muted" }, t("Informe um ticker para definir campos.", "Enter a ticker to set fields."))); return; }
    let current: Record<string, any> = {};
    try { current = (await api<any>(`/api/rms/fields/${enc(tk)}`)).current ?? {}; } catch { /* soft: empty rail values */ }
    if (primary() !== tk) return;
    const list = [...new Set(railNames.map(resolve).filter((d): d is FieldDef => !!d))];
    rail.replaceChildren(el("div", { class: "muted", style: { marginBottom: "4px" } }, `${tk} — ${t("aplicados ao publicar", "applied when published")}`));
    for (const d of list) {
      const orig = current[d.field]?.value ?? null;
      const row = el("div", { class: "nt-rail-row" });
      const fi = fieldInput(d, orig, () => { row.classList.toggle("chg", JSON.stringify(fi.get() ?? null) !== JSON.stringify(orig ?? null)); dirty = true; });
      row.append(el("span", {}, d.label), fi.node);
      rail.append(row);
      railRows.push({ d, inp: fi, orig, row });
    }
    if (!list.length) rail.append(el("div", { class: "muted" }, t("Nenhum campo.", "No fields.")));
  }
  fTickers.addEventListener("change", () => { if (primary() !== railTk) void paintRail(); });

  // --- save
  let saving = false;
  async function submit(status: "draft" | "published", overwrite = false) {
    if (saving) return;
    const c = collect();
    if (!c.title.trim()) { toast(t("Informe um título", "Enter a title")); fTitle.focus(); return; }
    saving = true;
    const fields: Record<string, Record<string, unknown>> = {};
    if (railTk && railRows.length) {
      const o: Record<string, unknown> = {}, n: Record<string, unknown> = {};
      for (const r of railRows) { o[r.d.field] = r.orig; n[r.d.field] = r.inp.get(); }
      const ch = changedValues(o, n);
      if (Object.keys(ch).length) fields[railTk] = ch;
    }
    fStatus.value = status;
    const payload: any = { title: c.title.trim(), doc_type: c.doc_type, template: tplId || null, tickers: parseTickers(c.tickers), tags: parseTags(c.tags),
      team: c.team.trim(), owner: c.owner.trim(), doc_date: c.doc_date || today(), status, body: c.body };
    if (Object.keys(fields).length) payload.fields = fields;
    try {
      const r = doc
        ? await post("/api/rms", { op: "update", id: doc.id, doc: payload, ...(overwrite || baseVersion == null ? {} : { base_version: baseVersion }) })
        : await post("/api/rms", { op: "create", doc: payload });
      const id = r?.id ?? r?.doc?.id ?? doc?.id;
      dirty = false; saveState(draftKey, null);
      toast(status === "published" ? t("Nota publicada", "Note published") : t("Rascunho salvo", "Draft saved"));
      if (id) v.retail(status === "published" ? [String(id)] : [String(id), "EDIT"]);
    } catch (e) {
      const m = err(e);
      if (conflictMessage(m)) {
        showBanner([el("span", {}, m),
          btn(t("Recarregar", "Reload"), () => { saveState(draftKey, { ...collect(), at: Date.now() }); dirty = false; v.retail([String(doc.id), "EDIT"]); }, "btn sm"),
          btn(t("Sobrescrever", "Overwrite"), () => { showBanner([]); void submit(status, true); }, "btn sm primary")], "nt-banner err");
      } else showBanner([el("span", {}, m)], "nt-banner err");
    } finally { saving = false; }
  }
  const onKey = (e: KeyboardEvent) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && root.contains(document.activeElement)) { e.preventDefault(); void submit(fStatus.value as "draft" | "published"); }
  };
  document.addEventListener("keydown", onKey, true);
  cleanups.push(() => document.removeEventListener("keydown", onKey, true));

  const cancel = () => {
    if (dirty && !confirm(t("Descartar alterações não salvas?", "Discard unsaved changes?"))) return;
    dirty = false; saveState(draftKey, null);
    if (doc) v.retail([String(doc.id)]); else v.run("RMS");
  };

  v.tool.replaceChildren(head(redBar({
    acts: [
      actBtn(1, t("Salvar rascunho", "Save draft"), () => void submit("draft")),
      actBtn(2, t("Publicar", "Publish"), () => void submit("published")),
      actBtn(3, t("Cancelar", "Cancel"), cancel),
    ],
    right: [doc ? `${t("Editar nota", "Edit note")} #${doc.id}` : t("Nova nota", "New note")],
  })));

  const detect = btn(t("Detectar", "Detect"), async () => {
    try {
      const r = await post<any>("/api/rms", { op: "detect", text: `${fTitle.value}\n${ta.value}` });
      const found = (r.tickers ?? []).map((x: any) => String(x.ticker));
      if (!found.length) { toast(t("Nenhum ticker encontrado", "No tickers found")); return; }
      fTickers.value = parseTickers(`${fTickers.value},${found.join(",")}`).join(", ");
      markDirty(); void paintRail();
    } catch (e) { toast(err(e)); }
  }, "btn sm", t("Detectar tickers no título e no texto", "Detect tickers in the title and text"));

  const lab = (txt: string, ctl: Node, cls = "") => el("label", { class: cls }, txt, ctl);
  const root = el("div", { class: "nt-root" }, el("div", { class: "nt-pad" }, banner,
    el("div", { class: "nt-form", style: { marginTop: banner.hidden ? "0" : "6px" } },
      lab(t("Título", "Title"), fTitle, "wide"),
      lab(t("Tipo de documento", "Document type"), fType), lab(t("Modelo", "Template"), fTpl),
      lab(t("Tickers", "Tickers"), el("div", { class: "nt-inline" }, fTickers, detect)), lab("Tags", fTags),
      lab(t("Time", "Team"), fTeam), lab(t("Dono", "Owner"), fOwner), lab(t("Data", "Date"), fDate), lab("Status", fStatus)),
    el("div", { class: "nt-cols", style: { marginTop: "8px" } },
      el("div", { class: "nt-main" }, el("div", { class: "nt-box" }, tb, split)),
      el("div", { class: "nt-side" }, box(t("Campos", "Fields"), rail,
        btn(t("Editar valores", "Edit values"), () => { const tk = primary(); if (tk) openFieldEditor(tk, { onSaved: () => void paintRail() }); }, "btn sm"))))));
  v.body.replaceChildren(root);
  v.status({ source: "RMS", badge: "manual", badgeText: t("pessoal", "personal") });
  new ResizeObserver(() => paintPreview()).observe(split);
  cleanups.push(() => { /* observer dies with the node */ });
  paintPreview();
  void paintRail();
  if (!doc && init.template) {
    const q = init.template.toLowerCase();
    const tp = tpls.find((x) => x.id.toLowerCase() === q) ?? tpls.find((x) => `${x.name_en} ${x.name_pt}`.toLowerCase().includes(q));
    if (tp) { fTpl.value = tp.id; void applyTemplate(tp.id); }
  } else if (!doc && !fTitle.value && primary()) {
    void companyName(primary()).then((n) => { if (!fTitle.value && n) { fTitle.value = `${n} - ${quarterOf(fDate.value)}`.replace(/ - $/, ""); } });
  }
}

register({
  name: "NOTE",
  title: ["Nota de pesquisa", "Research note"],
  usage: "NOTE NEW [ticker] [template] · NOTE <id>",
  examples: ["NOTE NEW AAPL", "NOTE 12"],
  help: ["Escreve e lê notas de pesquisa com dados do terminal.",
    "Write and read research notes with terminal data: markdown editor with templates, data snapshot, UD fields set on publish, attachments, comments, versions, export (.docx/.md/.html) and Ask AI."],
  render,
});
