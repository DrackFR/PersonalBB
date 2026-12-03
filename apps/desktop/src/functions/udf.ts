// UDF [ticker]: custom data fields (UD_*): definitions on the left, the ticker's values and history on the right.
import "./udf.css";
import { api, post } from "../api";
import { register } from "../command";
import { date, dateTime, t } from "../format";
import { actBtn, head, redBar } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { FIELD_RE, valueText } from "./note-core";
import { loadDefs, openFieldEditor, pill, shortName, type CurVal, type FieldDef, type FieldOpt } from "./udfedit";

const KINDS = ["enum", "text", "longtext", "number", "price", "percent", "date", "tickers"];
const TOKENS = ["", "--stage-idea", "--stage-wip", "--stage-active", "--stage-approved", "--stage-invested", "--stage-exited", "--stage-passed", "--up", "--down", "--accent"];
const err = (e: unknown) => String((e as Error)?.message ?? e);

const th = (...c: string[]) => el("thead", {}, el("tr", {}, ...c.map((x) => el("th", {}, x))));

function render(v: View) {
  const tk = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
  let defs: FieldDef[] = [];
  let cur: Record<string, CurVal> = {};
  let hist: any[] = [];
  let editing: FieldDef | "new" | null = null;
  const left = el("div", { class: "udf-col" });
  const right = el("div", { class: "udf-col" });
  const root = el("div", { class: "udf-root" }, left, right);

  v.tool.replaceChildren(head(redBar({
    acts: [
      actBtn(1, t("Novo campo", "New field"), () => { editing = "new"; paintLeft(); }),
      actBtn(2, t("Editar valores", "Edit values"), () => { if (tk) openFieldEditor(tk, { onSaved: () => void load() }); else toast(t("Informe um ticker: UDF PETR4", "Give a ticker: UDF PETR4")); }, { disabled: !tk }),
    ],
    right: [t("Campos personalizados (UD)", "Custom data fields (UD)")],
  })));
  v.body.replaceChildren(root);

  const defOf = (f: string) => defs.find((d) => d.field === f);

  function paintLeft() {
    const rows = defs.map((d) => el("tr", {},
      el("td", {}, el("span", { class: "udf-mn" }, d.field)),
      el("td", {}, d.label), el("td", {}, d.kind),
      el("td", { class: "wrap udf-dim" }, d.options.map((o) => o.value).join(", ")),
      el("td", {}, d.builtin ? el("span", { class: "badge" }, "builtin") : null),
      el("td", {}, d.builtin ? null : [
        el("a", { class: "udf-link", onclick: () => { editing = d; paintLeft(); } }, t("editar", "edit")), " · ",
        el("a", { class: "udf-link", onclick: () => void del(d) }, t("excluir", "delete"))])));
    fill(left, 
      el("div", { class: "udf-h" }, el("h3", {}, `${t("Definições", "Definitions")} (${defs.length})`),
        el("button", { type: "button", class: "btn sm", onclick: () => { editing = "new"; paintLeft(); } }, t("Novo campo", "New field"))),
      editing ? form(editing) : null,
      el("table", { class: "grid udf-tbl" }, th(t("Mnemônico", "Mnemonic"), t("Rótulo", "Label"), t("Tipo", "Kind"), t("Opções", "Options"), "", ""), el("tbody", {}, rows)));
  }

  async function del(d: FieldDef) {
    if (!confirm(t(`Excluir o campo ${d.field}?`, `Delete field ${d.field}?`))) return;
    try {
      try { await post("/api/rms", { op: "field_def_delete", field: d.field }); }
      catch (e) {
        if (!confirm(`${err(e)}\n\n${t("Excluir mesmo assim, com os valores?", "Delete anyway, with its values?")}`)) return;
        await post("/api/rms", { op: "field_def_delete", field: d.field, force: true });
      }
      toast(t("Campo excluído", "Field deleted"));
      await load();
    } catch (e) { toast(err(e)); }
  }

  function form(d: FieldDef | "new"): HTMLElement {
    const isNew = d === "new";
    const mn = el("input", { class: "field sm", value: isNew ? "UD_" : d.field, disabled: !isNew, spellcheck: "false" }) as HTMLInputElement;
    const lpt = el("input", { class: "field sm", value: isNew ? "" : String(d.raw.label_pt ?? d.label) }) as HTMLInputElement;
    const len = el("input", { class: "field sm", value: isNew ? "" : String(d.raw.label_en ?? d.label) }) as HTMLInputElement;
    const kind = el("select", { class: "field sm" }, ...KINDS.map((k) => el("option", { value: k }, k))) as HTMLSelectElement;
    kind.value = isNew ? "text" : d.kind;
    const opts: FieldOpt[] = isNew ? [] : d.options.map((o) => ({ ...o }));
    const optBox = el("div", { class: "full" });
    const msg = el("div", { class: "down full", role: "alert" });
    const paintOpts = () => {
      optBox.replaceChildren();
      optBox.hidden = kind.value !== "enum";
      opts.forEach((o, i) => {
        const val = el("input", { class: "field sm", value: o.value, placeholder: "value" }) as HTMLInputElement;
        const lab = el("input", { class: "field sm", value: o.label, placeholder: t("rótulo", "label") }) as HTMLInputElement;
        const col = el("select", { class: "field sm" }, ...TOKENS.map((x) => el("option", { value: x }, x || t("sem cor", "no colour")))) as HTMLSelectElement;
        col.value = o.color ?? "";
        val.oninput = () => { o.value = val.value; }; lab.oninput = () => { o.label = lab.value; }; col.onchange = () => { o.color = col.value || null; };
        optBox.append(el("div", { class: "udf-opt" }, val, lab, col,
          el("button", { type: "button", class: "btn sm", onclick: () => { opts.splice(i, 1); paintOpts(); } }, "×")));
      });
      optBox.append(el("button", { type: "button", class: "btn sm", onclick: () => { opts.push({ value: "", label: "", color: null }); paintOpts(); } }, t("+ opção", "+ option")));
    };
    kind.onchange = paintOpts;
    paintOpts();
    const save = async () => {
      const field = mn.value.trim().toUpperCase();
      if (!FIELD_RE.test(field)) { msg.textContent = t("Mnemônico inválido: use UD_GRUPO_NOME (A-Z, 0-9)", "Invalid mnemonic: use UD_SET_NAME (A-Z, 0-9)"); return; }
      const def: any = { field, label_pt: lpt.value.trim() || field, label_en: len.value.trim() || lpt.value.trim() || field, kind: kind.value };
      if (kind.value === "enum") {
        def.options = opts.filter((o) => o.value.trim()).map((o) => ({ value: o.value.trim(), label: o.label.trim() || o.value.trim(), color: o.color || null }));
        if (!def.options.length) { msg.textContent = t("Informe ao menos uma opção", "Add at least one option"); return; }
      }
      try { await post("/api/rms", { op: "field_def", def }); editing = null; toast(t("Campo salvo", "Field saved")); await load(); }
      catch (e) { msg.textContent = err(e); }
    };
    const f = el("div", { class: "udf-form" },
      el("span", { class: "udf-dim" }, t("Mnemônico", "Mnemonic")), mn,
      el("span", { class: "udf-dim" }, t("Rótulo PT", "Label PT")), lpt,
      el("span", { class: "udf-dim" }, t("Rótulo EN", "Label EN")), len,
      el("span", { class: "udf-dim" }, t("Tipo", "Kind")), kind, optBox, msg,
      el("div", { class: "full ude-meta" },
        el("button", { type: "button", class: "btn sm primary", onclick: () => void save() }, t("Salvar", "Save")),
        el("button", { type: "button", class: "btn sm", onclick: () => { editing = null; paintLeft(); } }, t("Cancelar", "Cancel"))));
    f.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.target as HTMLElement).tagName === "INPUT") { e.preventDefault(); void save(); } e.stopPropagation(); });
    return f;
  }

  const showVal = (f: string, val: unknown): Node | string => {
    const d = defOf(f);
    if (d?.kind === "enum" && val != null) return pill(f, String(val), d.options);
    return valueText(val);
  };

  function paintRight() {
    if (!tk) { right.replaceChildren(el("div", { class: "empty" }, t("Informe um ticker para ver os valores: UDF PETR4", "Give a ticker to see its values: UDF PETR4"))); return; }
    const curRows = Object.entries(cur).map(([f, c]) => el("tr", {},
      el("td", {}, el("span", { class: "udf-mn", title: f }, defOf(f)?.label ?? shortName(f))),
      el("td", { class: "wrap" }, showVal(f, c.value)), el("td", {}, date(c.as_of ?? c.set_at)), el("td", { class: "udf-dim" }, c.author ?? "")));
    const histRows = hist.map((r) => el("tr", {},
      el("td", {}, el("span", { class: "udf-mn", title: r.field }, defOf(r.field)?.label ?? shortName(String(r.field)))),
      el("td", { class: "wrap" }, showVal(r.field, r.value)), el("td", {}, date(r.as_of)), el("td", { class: "udf-dim" }, dateTime(r.set_at)),
      el("td", {}, r.author ?? ""), el("td", { class: "udf-dim" }, r.source ?? ""),
      el("td", {}, r.doc_id ? el("a", { class: "udf-link", onclick: () => v.run(`NOTE ${r.doc_id}`) }, `NOTE ${r.doc_id}`) : ""),
      el("td", {}, r.id != null ? el("a", { class: "udf-link", onclick: async () => {
        if (!confirm(t("Desfazer esta alteração?", "Undo this change?"))) return;
        try { await post("/api/rms", { op: "field_undo", value_id: r.id }); await load(); } catch (e) { toast(err(e)); }
      } }, t("desfazer", "undo")) : "")));
    right.replaceChildren(
      el("div", { class: "udf-h" }, el("h3", { "data-sec": tk }, `${tk} — ${t("valores atuais", "current values")}`),
        el("button", { type: "button", class: "btn sm primary", onclick: () => openFieldEditor(tk, { onSaved: () => void load() }) }, t("Editar valores", "Edit values"))),
      el("table", { class: "grid udf-tbl" }, th(t("Campo", "Field"), t("Valor", "Value"), t("Desde", "As of"), t("Autor", "Author")), el("tbody", {}, curRows)),
      el("div", { class: "udf-h", style: { marginTop: "12px" } }, el("h3", {}, `${t("Histórico", "History")} (${hist.length})`)),
      el("table", { class: "grid udf-tbl" }, th(t("Campo", "Field"), t("Valor", "Value"), t("Data efetiva", "As of"), t("Gravado em", "Set at"),
        t("Autor", "Author"), t("Origem", "Source"), t("Nota", "Note"), ""), el("tbody", {}, histRows)));
  }

  async function load() {
    try {
      defs = await loadDefs();
      if (tk) {
        const [c, h] = await Promise.all([api<any>(`/api/rms/fields/${encodeURIComponent(tk)}`, { signal: v.signal }),
          api<any>(`/api/rms/fields/${encodeURIComponent(tk)}/history`, { signal: v.signal })]);
        cur = c.current ?? {}; hist = h.rows ?? [];
      }
      paintLeft(); paintRight();
      v.status({ source: "RMS", badge: "manual", badgeText: t("pessoal", "personal") });
    } catch (e) { showError(v, e); }
  }
  loading(v, "RMS");
  void load();
}

register({
  name: "UDF",
  title: ["Campos personalizados (UD)", "Custom data fields (UD)"],
  usage: "UDF [ticker]",
  examples: ["UDF", "UDF PETR4"],
  help: ["Define campos personalizados (UD_*) e mostra os valores e o histórico de um ticker.",
    "Define custom data fields (UD_*) and shows a ticker's values and history. New field / edit / delete for your own fields; Edit values opens the dialog; each change can be undone."],
  render,
});
