// WLIB — My Security Worksheet Library (Bloomberg WLIB / MYW):
// Left category tree (All Worksheets, My Worksheets, Communities, Worksheet Templates, Trashcan with live counts) and right
// amber search + numbered amber worksheet table. Every row is real: the user's W lists (launchpad.ts) with the dates they
// were created and opened, the samples of WSL (Communities), the user's templates and the column sets of W (Templates) and
// the deleted lists (Trashcan). Received = imported from a file or text; Shared = exported with Share / Send.
import { register } from "../command";
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { numberKeys } from "../screen";
import { load, save } from "../state";
import { downloadCsv, el, toast } from "../ui";
import { allWatchLists, createWatchList, installSheet, renameWatchList, sheetOf, trashList, untrashList, watchListLabel, type TrashedList } from "./launchpad";
import { COLUMN_SETS } from "./wgrid";
import { plainText, readShared, shareText, shortDate, type SharedSheet } from "./wlist-core";
import { FAV_KEY, noteSheet, numbered, saveFile } from "./wmeta";
import { commandOfTemplate, copyOf, listCmd, sheetOfTemplate } from "./wslopen";
import { TEMPLATES, templateById, typedTickers } from "./wsltemplates";
import "./wlib.css";

const TRASH_KEY = "pbb.wlib.trash";
const TPL_KEY = "pbb.wlib.templates";
const MAIN = "PRINCIPAL";

interface TrashSheet { id: string; name: string; tickers: string[]; /** ISO, or the MM/DD/YY of older entries */ deleted: string; kept?: TrashedList }
interface UserTemplate { id: string; sheet: SharedSheet; saved: string }

type NavKey = "all" | "mine" | "fav" | "received" | "shared" | "community" | "template" | "trash";
type Cat = "mine" | "community" | "template" | "trash";

interface RowItem {
  key: string;
  /** what the No. column says, and the figure it sorts by */
  no: string; num: number;
  name: string;
  cat: Cat;
  tickers: string[];
  /** securities, or where they come from ("IBOV") */
  size: string;
  opened?: string; created?: string; shared?: string; received?: boolean;
  isMain?: boolean;
}

const trashOf = () => load<TrashSheet[]>(TRASH_KEY, []);
const templatesOf = () => load<UserTemplate[]>(TPL_KEY, []);
/** Older entries carry "MM/DD/YY". */
const isoOf = (s: string) => { const m = /^(\d{2})\/(\d{2})\/(\d{2})$/.exec(s); return m ? `20${m[3]}-${m[1]}-${m[2]}` : s; };
/** Favourites of the samples this screen listed before 2026-11-25 (SAMPLE_…) have no worksheet behind them any more. */
const favSet = () => new Set(load<string[]>(FAV_KEY, []).filter((x) => !x.startsWith("SAMPLE_")));

register({
  name: "WLIB",
  aliases: ["MYW"],
  title: ["Biblioteca de planilhas", "My Security Worksheet Library"],
  usage: "WLIB",
  help: [
    "Biblioteca pessoal de planilhas (listas do W): pastas à esquerda (Todas, Minhas, Favoritas, Recebidas, Compartilhadas, Comunidades, Modelos, Lixeira) com contagens, busca na barra âmbar e tabela numerada pela ordem de criação, com a última abertura real. Clique numa linha para abri-la no W; um exemplo da comunidade (WSL) ou um modelo vira uma lista sua. O lápis abre renomear, duplicar, salvar como modelo, compartilhar e excluir; a estrela favorita. + ▾ cria, importa um arquivo (.json) ou um texto colado; também dá para soltar o arquivo na tabela. ➤ envia as marcadas (texto, JSON ou arquivo). Recebidas = importadas; Compartilhadas = exportadas por você. A Lixeira guarda as 30 últimas excluídas, com colunas e grupos.",
    "Personal worksheet library (W lists): folders at the left (All, Mine, Favorites, Received, Shared, Communities, Templates, Trashcan) with counts, the amber search and a table numbered in creation order with the real last opening. Click a row to open it in W; a community sample (WSL) or a template becomes a list of yours. The pencil opens rename, duplicate, save as template, share and delete; the star marks a favorite. + ▾ creates, imports a file (.json) or pasted text; a file can also be dropped on the table. ➤ sends the ticked ones (text, JSON or file). Received = imported; Shared = exported by you. The Trashcan keeps the last 30 deleted, with columns and groups.",
  ],
  render(v) {
    let nav: NavKey = "all";
    let query = "";
    let sortBy: "no" | "name" | "opened" = "opened";
    let sortDir = -1;
    const checked = new Set<string>();

    const realRows = (): RowItem[] => {
      const lists = allWatchLists(), meta = numbered(Object.keys(lists));
      return Object.entries(lists).map(([id, tickers]) => ({ key: id, no: String(meta[id].no), num: meta[id].no, name: watchListLabel(id), cat: "mine" as const, tickers, size: String(tickers.length),
        opened: meta[id].opened, created: meta[id].created, shared: meta[id].shared, received: meta[id].from === "import", isMain: id === MAIN }));
    };
    const communityRows = (): RowItem[] => {
      const meta = numbered(Object.keys(allWatchLists()));
      return TEMPLATES.map((x) => {
        const mine = copyOf(x), typed = typedTickers(x);
        return { key: `WSL:${x.id}`, no: String(x.n), num: x.n, name: t(...x.title), cat: "community" as const, tickers: typed, opened: mine ? meta[mine]?.opened : undefined, created: x.added,
          size: x.members ? ("memb" in x.members ? x.members.memb : x.members.index.replace("^", "")) : String(typed.length) };
      });
    };
    const templateRows = (): RowItem[] => [
      ...templatesOf().map((x, i) => ({ key: `TPL:${x.id}`, no: `T${i + 1}`, num: i + 1, name: x.sheet.name, cat: "template" as const, tickers: x.sheet.tickers, size: String(x.sheet.tickers.length), created: x.saved })),
      ...COLUMN_SETS.map(([id, pt, en], i) => ({ key: `SET:${id}`, no: `B${i + 1}`, num: -i - 1, name: t(`Em branco: ${pt}`, `Blank: ${en}`), cat: "template" as const, tickers: [], size: t("colunas", "columns") })),
    ];
    const trashRows = (): RowItem[] => trashOf().map((x, i) => ({ key: x.id, no: String(i + 1), num: i + 1, name: x.name, cat: "trash" as const, tickers: x.tickers, size: String(x.tickers.length), opened: isoOf(x.deleted) }));

    const inFolder = (r: RowItem, favs: Set<string>): boolean => {
      switch (nav) {
        case "mine": return r.cat === "mine";
        case "fav": return favs.has(r.key);
        case "received": return !!r.received;
        case "shared": return !!r.shared;
        case "community": case "template": return r.cat === nav;
        default: return true;
      }
    };
    const every = () => [...realRows(), ...templateRows(), ...communityRows()];
    const filteredRows = (): RowItem[] => {
      const favs = favSet();
      const list = (nav === "trash" ? trashRows() : every().filter((r) => inFolder(r, favs)))
        .filter((r) => !query || `${r.no} ${r.name} ${r.tickers.join(" ")} ${r.size}`.toLowerCase().includes(query));
      return list.sort((a, b) => {
        if (sortBy === "no") return (a.num - b.num) * sortDir;
        if (sortBy === "name") return a.name.localeCompare(b.name) * sortDir;
        return ((a.opened ?? "").localeCompare(b.opened ?? "") * sortDir) || (a.cat === b.cat ? b.num - a.num : 0);
      });
    };

    // ---- opening
    /** The W command of a row (a sample or template becomes a list of yours first); null = it failed and was said. */
    const rowCmd = async (r: RowItem, again = false): Promise<string | null> => {
      if (r.cat === "mine") return listCmd(r.key);
      if (r.key.startsWith("WSL:")) return commandOfTemplate(templateById(r.key.slice(4))!, again);
      const set = r.key.startsWith("SET:") ? COLUMN_SETS.find(([id]) => `SET:${id}` === r.key) : null;
      const tpl = set ? null : templatesOf().find((x) => `TPL:${x.id}` === r.key);
      const name = prompt(t("Nome da nova planilha:", "New worksheet name:"), set ? "" : tpl?.sheet.name ?? "");
      if (!name?.trim()) return null;
      const made = installSheet(set ? { name, tickers: [], cols: set[3] } : { ...tpl!.sheet, name }, "template");
      if (!made.id) { toast(made.error ?? t("Nome inválido", "Invalid name")); return null; }
      return listCmd(made.id);
    };
    const openRow = async (r: RowItem) => {
      if (r.cat === "trash") return restoreTrash(r.key);
      const cmd = await rowCmd(r);
      if (cmd && !v.signal.aborted) v.run(cmd);
    };
    const tickedRows = () => every().filter((r) => checked.has(r.key));
    /** Open In Launchpad: each ticked worksheet in a window of its own. */
    const openChecked = async () => {
      const rows = tickedRows();
      if (!rows.length) return toast(t("Marque as planilhas a abrir em janelas próprias.", "Tick the worksheets to open in windows of their own."));
      for (const r of rows) {
        const cmd = await rowCmd(r);
        if (cmd) v.run(`LP ${cmd}`);
      }
      paint();
    };

    // ---- creating, importing
    const createNew = () => {
      const raw = prompt(t("Nome da nova planilha:", "New worksheet name:"));
      if (!raw?.trim()) return;
      const res = createWatchList(raw, []);
      if (res.error || !res.id) return toast(res.error ?? t("Nome inválido", "Invalid name"));
      v.run(listCmd(res.id));
    };
    const importText = (text: string, fallback: string) => {
      const sheets = readShared(text, fallback);
      if (!sheets.length) return toast(t("Nenhuma planilha reconhecida: use o arquivo de Compartilhar, 'W @NOME TICKERS' ou uma lista de ativos.", "No worksheet recognised: use a Share file, 'W @NAME TICKERS' or a list of securities."), 6000);
      const made: string[] = [], errors: string[] = [];
      for (const s of sheets) {
        const r = installSheet(s, "import");
        if (r.id) made.push(watchListLabel(r.id));
        else errors.push(`${s.name}: ${r.error}`);
      }
      if (made.length) { nav = "received"; box.hidden = true; }
      paint();
      toast([made.length ? t(`Importadas: ${made.join(", ")}`, `Imported: ${made.join(", ")}`) : "", ...errors].filter(Boolean).join(" · "), errors.length ? 6000 : 3500);
    };
    const importFile = async (f: File) => {
      if (f.size > 2_000_000) return toast(t("Arquivo grande demais (limite de 2 MB).", "File too large (2 MB limit)."));
      importText(await f.text(), f.name.replace(/\.[^.]*$/, "").replace(/^W_/, ""));
    };
    const filePick = el("input", { type: "file", accept: ".json,.txt,.csv", hidden: true }) as HTMLInputElement;
    filePick.addEventListener("change", () => { const f = filePick.files?.[0]; filePick.value = ""; if (f) void importFile(f); });
    const pasteArea = el("textarea", { class: "wlib-paste", rows: 5, spellcheck: "false", placeholder: t("Cole aqui o JSON de Compartilhar, 'W @NOME TICKER TICKER…' ou uma lista de ativos", "Paste a Share JSON, 'W @NAME TICKER TICKER…' or a list of securities here") }) as HTMLTextAreaElement;
    pasteArea.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") box.hidden = true; });
    const box = el("div", { class: "wlib-import", hidden: true }, pasteArea, el("div", { class: "wlib-importbar" },
      el("button", { type: "button", class: "wlib-btn", onclick: () => filePick.click() }, t("Escolher arquivo…", "Choose File…")),
      el("span", { class: "wlib-sp" }),
      el("button", { type: "button", class: "wlib-btn", onclick: () => { box.hidden = true; } }, t("Cancelar", "Cancel")),
      el("button", { type: "button", class: "wlib-btn", onclick: () => importText(pasteArea.value, "IMPORT") }, t("Importar", "Import"))));
    const openImport = async () => {
      box.hidden = false;
      pasteArea.value = "";
      pasteArea.focus();
      const clip = await navigator.clipboard?.readText?.().catch(() => "");
      if (clip && !pasteArea.value && readShared(clip).length && /@|personalbb-worksheet/.test(clip)) pasteArea.value = clip;
    };

    // ---- sending
    const sheetsToSend = async (rows: RowItem[]): Promise<SharedSheet[]> => {
      const out: SharedSheet[] = [];
      for (const r of rows) {
        try {
          const x = r.cat === "mine" ? sheetOf(r.key) : r.key.startsWith("WSL:") ? await sheetOfTemplate(templateById(r.key.slice(4))!) : templatesOf().find((y) => `TPL:${y.id}` === r.key)?.sheet ?? null;
          if (x?.tickers.length) out.push(x);
        } catch (e) {
          toast(`${r.name}: ${(e as Error).message}`, 6000);
        }
      }
      return out;
    };
    const send = async (rows: RowItem[], how: "text" | "json" | "file") => {
      const sheets = await sheetsToSend(rows);
      if (!sheets.length) return toast(t("Nada a enviar: marque planilhas com ativos.", "Nothing to send: tick worksheets that hold securities."));
      const at = new Date().toISOString(), names = sheets.map((s) => s.name).join(", ");
      if (how === "file") saveFile(sheets.length === 1 ? `W_${sheets[0].name}.json` : `W_${sheets.length}_worksheets.json`, shareText(sheets, at));
      else {
        try {
          await navigator.clipboard.writeText(how === "text" ? sheets.map(plainText).join("\n") : shareText(sheets, at));
        } catch {
          return toast(t("A área de transferência recusou a cópia; use Salvar arquivo.", "The clipboard refused the copy; use Save File."));
        }
      }
      for (const r of rows) if (r.cat === "mine") noteSheet(r.key, { shared: at });
      paint();
      toast(how === "file" ? t(`Salvo em arquivo: ${names}`, `Saved to a file: ${names}`) : t(`Copiado: ${names}`, `Copied: ${names}`));
    };
    const sendItems = (rows: RowItem[]): MenuItem[] => (rows.length ? [
      { label: t("Copiar como texto (mensagem)", "Copy as Text (message)"), head: `${rows.length} ${t("planilha(s)", "worksheet(s)")}`, run: () => void send(rows, "text") },
      { label: t("Copiar para importar (JSON)", "Copy to Import (JSON)"), run: () => void send(rows, "json") },
      { label: t("Salvar arquivo (.json)", "Save File (.json)"), run: () => void send(rows, "file") },
    ] : [{ label: t("Marque as planilhas a enviar", "Tick the worksheets to send"), disabled: true, run: () => undefined }]);

    // ---- the trash can
    const toTrash = (ids: string[]) => {
      const lists = allWatchLists();
      const gone: TrashSheet[] = [];
      for (const id of ids) {
        const name = watchListLabel(id), tickers = lists[id] ?? [];
        const kept = trashList(id);
        if (kept) gone.push({ id: `${id}~${Date.now().toString(36)}`, name, tickers, deleted: new Date().toISOString(), kept });
      }
      if (!gone.length) return;
      save(TRASH_KEY, [...gone, ...trashOf()].slice(0, 30));
      toast(t(`Na Lixeira: ${gone.map((x) => x.name).join(", ")}`, `In the Trashcan: ${gone.map((x) => x.name).join(", ")}`));
    };
    const dropTemplates = (keys: string[]) => { if (keys.length) save(TPL_KEY, templatesOf().filter((x) => !keys.includes(`TPL:${x.id}`))); };
    const emptyTrash = (keys: string[] | null) => {
      const n = keys ? keys.length : trashOf().length;
      if (!n || !confirm(t(`Excluir de vez ${n} planilha(s)?`, `Delete ${n} worksheet(s) for good?`))) return;
      save(TRASH_KEY, keys ? trashOf().filter((x) => !keys.includes(x.id)) : []);
      checked.clear();
      paint();
    };
    const deleteChecked = () => {
      const keys = [...checked];
      if (nav === "trash") return keys.length ? emptyTrash(keys) : toast(t("Marque as planilhas a excluir de vez.", "Tick the worksheets to delete for good."));
      const own = keys.filter((k) => k !== MAIN && k in allWatchLists()), tpl = keys.filter((k) => k.startsWith("TPL:"));
      if (!own.length && !tpl.length) return toast(t("Marque listas suas ou modelos salvos (a lista principal e os exemplos não se excluem).", "Tick lists of yours or saved templates (the main list and the samples cannot be deleted)."));
      toTrash(own);
      dropTemplates(tpl);
      checked.clear();
      paint();
    };
    const restoreTrash = (key: string) => {
      const item = trashOf().find((x) => x.id === key);
      if (!item) return;
      const res = untrashList(item.name, item.tickers, item.kept);
      if (!res.id) return toast(res.error ?? "");
      save(TRASH_KEY, trashOf().filter((x) => x.id !== key));
      toast(t(`Restaurada: ${res.id}`, `Restored: ${res.id}`));
      paint();
    };

    // ---- the pencil of a row
    const rowItems = (r: RowItem): MenuItem[] => {
      if (r.cat === "trash") return [{ label: t("Restaurar", "Restore"), run: () => restoreTrash(r.key) }, { label: t("Excluir de vez…", "Delete for Good…"), run: () => emptyTrash([r.key]) }];
      const share = { label: t("Compartilhar (arquivo .json)", "Share (.json file)"), sep: true, run: () => void send([r], "file") };
      const copyMsg = { label: t("Enviar (copiar texto)", "Send (copy text)"), run: () => void send([r], "text") };
      if (r.cat !== "mine") return [
        { label: r.cat === "community" && copyOf(templateById(r.key.slice(4))!) ? t("Abrir a minha cópia", "Open My Copy") : t("Criar uma lista", "Create a List"), run: () => void openRow(r) },
        ...(r.cat === "community" ? [{ label: t("Criar outra cópia", "Create Another Copy"), run: () => void rowCmd(r, true).then((c) => { if (c && !v.signal.aborted) v.run(c); }) }] : []),
        ...(r.tickers.length || r.cat === "community" ? [share, copyMsg] : []),
        ...(r.key.startsWith("TPL:") ? [{ label: t("Excluir o modelo", "Delete Template"), sep: true, run: () => { dropTemplates([r.key]); paint(); } }] : []),
      ];
      return [
        { label: t("Abrir no W", "Open in W"), run: () => void openRow(r) },
        { label: t("Abrir no Launchpad", "Open in Launchpad"), run: () => v.run(`LP ${listCmd(r.key)}`) },
        { label: t("Renomear…", "Rename…"), sep: true, run: () => {
          const n = prompt(t("Novo nome:", "New name:"), r.name);
          if (!n?.trim()) return;
          const err = renameWatchList(r.key, n);
          if (err) toast(err);
          paint();
        } },
        { label: t("Duplicar", "Duplicate"), run: () => {
          const x = sheetOf(r.key);
          const made = x ? createWatchListCopy(x) : null;
          if (made) toast(t(`Cópia criada: ${made}`, `Copy created: ${made}`));
          paint();
        } },
        { label: t("Salvar como modelo", "Save as Template"), run: () => {
          const x = sheetOf(r.key);
          if (!x?.tickers.length) return toast(t("A lista está vazia.", "The list is empty."));
          save(TPL_KEY, [...templatesOf(), { id: Date.now().toString(36), sheet: x, saved: new Date().toISOString() }].slice(-50));
          toast(t(`Modelo salvo: ${x.name}`, `Template saved: ${x.name}`));
          paint();
        } },
        share, copyMsg,
        ...(r.isMain ? [] : [{ label: t("Mover para a Lixeira", "Move to Trashcan"), sep: true, run: () => { toTrash([r.key]); checked.delete(r.key); paint(); } }]),
      ];
    };
    const createWatchListCopy = (x: SharedSheet): string | null => {
      const r = installSheet({ ...x, name: x.name }, "template");
      if (!r.id) { toast(r.error ?? ""); return null; }
      return watchListLabel(r.id);
    };

    // ---- Top Bloomberg toolbar
    const plusBtn = el("button", { type: "button", class: "wlib-btn wlib-plus", title: t("Criar nova planilha", "Create New Worksheet"), onclick: createNew }, "+");
    const plusDrop = el("button", {
      type: "button",
      class: "wlib-btn wlib-caret",
      title: t("Criar ou importar", "Create or import"),
      onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
        { label: t("Nova planilha vazia…", "New Blank Worksheet…"), run: createNew },
        { label: t("Importar arquivo…", "Import File…"), sep: true, run: () => filePick.click() },
        { label: t("Importar texto colado…", "Import Pasted Text…"), run: () => void openImport() },
        { label: t("Exemplos prontos (WSL)", "Sample Library (WSL)"), sep: true, run: () => v.run("WSL") },
        { label: t("Abrir o monitor (W)", "Open Monitor (W)"), run: () => v.run("W") },
        ...(trashOf().length ? [{ label: t("Esvaziar a lixeira…", "Empty Trashcan…"), sep: true, run: () => emptyTrash(null) }] : []),
      ], { plain: true }),
    }, "▾");
    const wslBtn = el("button", { type: "button", class: "wlib-btn", onclick: () => v.run("WSL") }, "WSL - Sample Library");
    const lpBtn = el("button", { type: "button", class: "wlib-btn", onclick: () => void openChecked() }, t("Abrir no Launchpad", "Open In Launchpad"));
    const delBtn = el("button", { type: "button", class: "wlib-btn wlib-ic", title: t("Mover as marcadas para a lixeira (na Lixeira: excluir de vez)", "Move the ticked ones to the Trashcan (in the Trashcan: delete for good)"), onclick: deleteChecked }, "⊗");
    const refBtn = el("button", { type: "button", class: "wlib-btn wlib-ic", title: t("Reler as listas", "Read the lists again"), onclick: () => paint() }, "↻");
    const expBtn = el("button", {
      type: "button",
      class: "wlib-btn wlib-ic",
      title: t("Exportar a tabela (CSV)", "Export the table (CSV)"),
      onclick: () => downloadCsv(exportData(filteredRows())),
    }, "⧉");
    const sendBtn = el("button", { type: "button", class: "wlib-btn wlib-ic", title: t("Enviar as marcadas", "Send the ticked ones"),
      onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, sendItems(tickedRows()), { plain: true, alignRight: true }) }, "➤");
    v.tool.replaceChildren(el("div", { class: "wlib-bar", role: "toolbar" },
      el("span", { class: "wlib-grp" }, plusBtn, plusDrop), wslBtn, lpBtn, el("span", { class: "wlib-sp" }), delBtn, refBtn, expBtn, sendBtn));

    // ---- Body: Left sidebar + Right search & table
    const side = el("nav", { class: "wlib-side", "aria-label": t("Pastas de planilhas", "Worksheet folders") });
    const search = el("input", {
      class: "wlib-search",
      placeholder: t("Buscar em todas as planilhas", "Search All Worksheets"),
      spellcheck: "false",
    }) as HTMLInputElement;
    search.addEventListener("input", () => { query = search.value.trim().toLowerCase(); paintTable(); });
    search.addEventListener("keydown", (e) => e.stopPropagation());

    const tableWrap = el("div", { class: "wlib-tblwrap" });
    const right = el("div", { class: "wlib-right" }, search, box, tableWrap, filePick);
    right.addEventListener("dragover", (e) => { if (e.dataTransfer?.types.includes("Files")) { e.preventDefault(); right.classList.add("wlib-drop"); } });
    right.addEventListener("dragleave", (e) => { if (!right.contains(e.relatedTarget as Node)) right.classList.remove("wlib-drop"); });
    right.addEventListener("drop", (e) => {
      right.classList.remove("wlib-drop");
      const f = e.dataTransfer?.files?.[0];
      if (f) { e.preventDefault(); void importFile(f); }
    });
    v.body.replaceChildren(el("div", { class: "wlib-wrap" }, side, right));

    const exportData = (rows: RowItem[]) => ({ name: "WLIB", header: ["no", "name", "folder", "created", "last_opened", "securities", "tickers"],
      rows: rows.map((r) => [r.no, r.name, r.cat, r.created?.slice(0, 10) ?? "", r.opened?.slice(0, 10) ?? "", r.size, r.tickers.join(" ")]) });
    const day = (iso?: string) => shortDate(iso, t("pt", "en") === "en");

    const paintSide = () => {
      const all = every(), favs = favSet();
      const n = (f: (r: RowItem) => boolean) => all.filter(f).length;
      const item = (key: NavKey, label: string, count?: number, indent = false) =>
        el("button", {
          type: "button",
          class: `wlib-nav${indent ? " sub" : ""}${nav === key ? " on" : ""}`,
          onclick: () => { nav = key; checked.clear(); paint(); },
        }, el("span", { class: "wlib-nl" }, label), count !== undefined ? el("span", { class: "wlib-nc" }, String(count)) : null);
      side.replaceChildren(
        item("all", t("Todas as planilhas", "All Worksheets")),
        item("mine", t("Minhas planilhas", "My Worksheets"), n((r) => r.cat === "mine")),
        item("fav", t("Planilhas favoritas", "Favorite Worksheets"), n((r) => favs.has(r.key)), true),
        item("received", t("Planilhas recebidas", "Received Worksheets"), n((r) => !!r.received), true),
        item("shared", t("Planilhas compartilhadas", "Shared Worksheets"), n((r) => !!r.shared), true),
        el("div", { class: "wlib-sec" }, t("Comunidades", "Communities")),
        item("community", t("Exemplos PersonalBB", "PersonalBB Samples"), n((r) => r.cat === "community"), true),
        el("div", { class: "wlib-sec" }, t("Modelos de planilha", "Worksheet Templates")),
        item("template", t("Modelos de planilha", "Worksheet Templates"), n((r) => r.cat === "template"), true),
        item("trash", t("Lixeira", "Trashcan"), trashOf().length || undefined),
      );
    };

    const emptyText = (): string => {
      if (query) return t("Nenhuma planilha corresponde à busca.", "No worksheet matches the search.");
      switch (nav) {
        case "trash": return t("Lixeira vazia.", "Trashcan is empty.");
        case "fav": return t("Nenhuma favorita: clique na estrela de uma planilha.", "No favorites: click a worksheet's star.");
        case "received": return t("Nada recebido: importe um arquivo ou texto em + ▾, ou solte o arquivo aqui.", "Nothing received: import a file or text with + ▾, or drop the file here.");
        case "shared": return t("Nada compartilhado: marque planilhas e use ➤, ou Compartilhar no W.", "Nothing shared: tick worksheets and use ➤, or Share in W.");
        default: return t("Nenhuma planilha nesta pasta.", "No worksheet in this folder.");
      }
    };

    const paintTable = () => {
      const rows = filteredRows();
      const favs = favSet();
      const setSort = (k: "no" | "name" | "opened") => {
        if (sortBy === k) sortDir = -sortDir;
        else { sortBy = k; sortDir = k === "name" ? 1 : -1; }
        paintTable();
      };
      const arr = (k: "no" | "name" | "opened") => (sortBy === k ? (sortDir > 0 ? " ↑" : " ↓") : "");
      const allCk = el("input", { type: "checkbox", class: "wlib-ck", title: t("Marcar todas", "Tick all") }) as HTMLInputElement;
      allCk.checked = rows.length > 0 && rows.every((r) => checked.has(r.key));
      allCk.onchange = () => {
        if (allCk.checked) rows.forEach((r) => checked.add(r.key));
        else checked.clear();
        paintTable();
      };

      const thead = el("thead", {},
        el("tr", {},
          el("th", { class: "wlib-c-ck" }, allCk),
          el("th", { class: "wlib-c-no wlib-sort", onclick: () => setSort("no") }, `No.${arr("no")}`),
          el("th", { class: "wlib-c-nm wlib-sort", onclick: () => setSort("name") }, `${t("Nome", "Name")}${arr("name")}`),
          el("th", { class: "wlib-c-ed", title: t("Ações da planilha", "Worksheet actions") }, "✎"),
          el("th", { class: "wlib-c-dt wlib-sort", onclick: () => setSort("opened") }, `${nav === "trash" ? t("Excluída", "Deleted") : t("Última abertura", "Last Opened")}${arr("opened")}`),
          el("th", { class: "wlib-c-st", title: t("Favorita", "Favorite") }, "★"),
        ));

      const tbody = el("tbody", {}, ...(rows.length ? rows.map((r) => {
        const cb = el("input", { type: "checkbox", class: "wlib-ck", "aria-label": r.name }) as HTMLInputElement;
        cb.checked = checked.has(r.key);
        cb.onclick = (e) => e.stopPropagation();
        cb.onchange = () => {
          if (cb.checked) checked.add(r.key);
          else checked.delete(r.key);
          allCk.checked = rows.every((x) => checked.has(x.key));
        };

        const isFav = favs.has(r.key);
        const star = r.cat === "trash" ? null : el("button", {
          type: "button",
          class: `wlib-star${isFav ? " on" : ""}`,
          title: isFav ? t("Remover dos favoritos", "Remove from favorites") : t("Adicionar aos favoritos", "Add to favorites"),
          onclick: (e: Event) => {
            e.stopPropagation();
            const s = favSet();
            if (!s.delete(r.key)) s.add(r.key);
            save(FAV_KEY, [...s]);
            paint();
          },
        }, isFav ? "★" : "☆");

        const editBtn = el("button", {
          type: "button",
          class: "wlib-ed tg-pen",
          title: t("Ações da planilha", "Worksheet actions"),
          onclick: (e: Event) => { e.stopPropagation(); openMenu(e.currentTarget as HTMLElement, rowItems(r), { plain: true }); },
        }, "✎");

        const tip = [`${r.name} (${r.size}${/^\d+$/.test(r.size) ? ` ${t("ativos", "securities")}` : ""})`, r.tickers.length ? r.tickers.slice(0, 8).join(", ") + (r.tickers.length > 8 ? "…" : "") : "",
          r.created ? `${t("criada em", "created")} ${day(r.created)}` : "", r.shared ? `${t("compartilhada em", "shared")} ${day(r.shared)}` : ""].filter(Boolean).join(" · ");
        return el("tr", {
          class: "wlib-row",
          title: tip,
          tabindex: "0",
          onclick: () => void openRow(r),
          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && e.target === e.currentTarget) { e.preventDefault(); void openRow(r); } },
          oncontextmenu: (e: MouseEvent) => { e.preventDefault(); openMenu(editBtn, rowItems(r), { plain: true }); },
        },
          el("td", { class: "wlib-c-ck" }, cb),
          el("td", { class: "wlib-c-no" }, r.no),
          el("td", { class: "wlib-c-nm" },
            el("span", { class: "wlib-name" }, r.name),
            el("span", { class: "wlib-tag" }, r.size)),
          el("td", { class: "wlib-c-ed" }, editBtn),
          el("td", { class: "wlib-c-dt" }, day(r.opened)),
          el("td", { class: "wlib-c-st" }, star),
        );
      }) : [el("tr", {}, el("td", { colspan: "6", class: "wlib-empty" }, emptyText()))]));

      tableWrap.replaceChildren(el("table", { class: "wlib-tbl" }, thead, tbody));
      v.setExport(() => exportData(rows));
      v.status({ source: t("listas do W neste computador", "W lists on this computer"), base: `${rows.length} ${t("planilhas", "worksheets")}`, badge: "fresh", badgeText: "local" });
    };

    const paint = () => { paintSide(); paintTable(); };
    // A list made, renamed or deleted in another panel shows here at once.
    const follow = (e: Event) => { if (!(e instanceof StorageEvent) || /^pbb\.(watch|lists|wlib)/.test(e.key ?? "")) paint(); };
    window.addEventListener("pbb:lists", follow);
    window.addEventListener("storage", follow);
    v.onDispose(() => { window.removeEventListener("pbb:lists", follow); window.removeEventListener("storage", follow); });
    // "<n> GO" opens the row numbered n in the folder shown (else any list or sample of that number).
    numberKeys(v, (n) => {
      const hit = (rows: RowItem[]) => rows.find((r) => r.no === String(n));
      const r = hit(filteredRows()) ?? (nav === "trash" ? undefined : hit([...realRows(), ...communityRows()]));
      if (!r) return false;
      void openRow(r);
      return true;
    });
    v.subtitle(t("Minhas planilhas", "My Worksheets"));
    paint();
  },
});
