// "Edit Custom Data Values" dialog (RMST button, NOTE rail, UDF) + the field input helpers other screens import.
// Does not register a function. Contract: docs/rms.md (GET fields/defs, fields/<t>, fields/<t>/history; POST op "fields").
import "./udf.css";
import { api, post } from "../api";
import { date, t } from "../format";
import { el, toast } from "../ui";
import { changedValues, optionColor, parseValue, sameValue, valueText } from "./note-core";

export interface FieldOpt { value: string; label: string; color?: string | null }
export interface FieldDef { field: string; label: string; kind: string; options: FieldOpt[]; builtin: boolean; raw: any }
export interface CurVal { value: unknown; as_of?: string; set_at?: string; author?: string; doc_id?: number | null; source?: string; id?: number }

/** Normalise a worker FieldDef (the shape is only loosely fixed by the contract: be tolerant). */
export function normDef(d: any): FieldDef {
  const field = String(d.field ?? d.mnemonic ?? d.name ?? "");
  const en = d.label_en ?? d.label, pt = d.label_pt ?? d.label;
  const options: FieldOpt[] = (d.options ?? d.values ?? []).map((o: any) => typeof o === "string"
    ? { value: o, label: o } : { value: String(o.value ?? o.key), label: String(o.label ?? o.label_en ?? o.value), color: o.color ?? o.token ?? null });
  return { field, label: t(pt ?? en ?? field, en ?? pt ?? field), kind: String(d.kind ?? "text"), options, builtin: !!(d.builtin ?? d.built_in), raw: d };
}

export const loadDefs = async (): Promise<FieldDef[]> => ((await api<any>("/api/rms/fields/defs")).defs ?? []).map(normDef);
export const shortName = (f: string) => f.replace(/^UD_(BUYSIDE_EQ_)?/, "");

/** Coloured pill for an enum option (stage colours as in the pipeline). */
export function pill(field: string, value: string, opts: FieldOpt[] = []): HTMLElement {
  const o = opts.find((x) => x.value === value) ?? { value };
  const c = optionColor(field, o);
  return el("span", { class: "ude-pill", style: c ? { background: c } : {} }, (o as FieldOpt).label ?? value);
}

export interface FieldInput { node: HTMLElement; get(): unknown; set(v: unknown): void; ctl: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement }

/** One input per field kind. get() returns the typed value (null = empty). */
export function fieldInput(d: FieldDef, value: unknown, onInput?: () => void): FieldInput {
  let ctl: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
  if (d.kind === "enum") {
    const s = el("select", { class: "field sm" }, el("option", { value: "" }, "—"),
      ...d.options.map((o) => el("option", { value: o.value }, o.label)));
    s.value = valueText(value);
    if (s.value !== valueText(value)) { s.append(el("option", { value: valueText(value) }, valueText(value))); s.value = valueText(value); }
    const c = () => { const o = d.options.find((x) => x.value === s.value); s.style.borderLeft = o && optionColor(d.field, o) ? `4px solid ${optionColor(d.field, o)}` : ""; };
    s.addEventListener("change", c); c();
    ctl = s;
  } else if (d.kind === "longtext") {
    ctl = el("textarea", { class: "field sm", rows: 3 }) as HTMLTextAreaElement;
    ctl.value = valueText(value);
  } else {
    const numeric = ["number", "price", "percent"].includes(d.kind);
    ctl = el("input", { class: "field sm", type: d.kind === "date" ? "date" : "text", inputmode: numeric ? "decimal" : undefined,
      placeholder: d.kind === "tickers" ? "AAA, BBB" : "", spellcheck: "false" }) as HTMLInputElement;
    ctl.value = valueText(value);
  }
  ctl.addEventListener("input", () => onInput?.());
  ctl.addEventListener("change", () => onInput?.());
  return { node: ctl, ctl, get: () => parseValue(d.kind, ctl.value), set: (v) => { ctl.value = valueText(v); } };
}

const todayIso = () => new Date().toISOString().slice(0, 10);

export function openFieldEditor(ticker: string, opts: { fields?: string[]; onSaved?: () => void } = {}): void {
  const tk = ticker.toUpperCase();
  const back = document.activeElement as HTMLElement | null;
  const err = el("div", { class: "ude-err down", role: "alert", hidden: true });
  const body = el("div", { class: "ude-body" }, el("div", { class: "muted" }, t("Carregando…", "Loading…")));
  const asOf = el("input", { class: "field sm", type: "date", value: todayIso() }) as HTMLInputElement;
  const comment = el("input", { class: "field sm", type: "text", placeholder: t("opcional", "optional") }) as HTMLInputElement;
  const save = el("button", { type: "button", class: "bb-modal-btn primary", disabled: true }, t("Salvar", "Save"));
  const cancel = el("button", { type: "button", class: "bb-modal-btn" }, t("Cancelar", "Cancel"));
  const foot = el("div", { class: "ude-foot" }, el("span", { class: "muted" }, t("Data efetiva", "Effective date")), asOf,
    el("span", { class: "muted" }, t("Comentário", "Comment")), comment);
  const box = el("div", { class: "bb-modal ude-modal", role: "dialog", "aria-modal": "true" },
    el("div", { class: "bb-modal-bar" }, el("span", {}, `${t("Editar valores personalizados", "Edit Custom Data Values")} — ${tk}`),
      el("button", { type: "button", class: "bb-modal-x", "aria-label": t("Fechar", "Close"), onclick: () => close() }, "×")),
    body, err, foot, el("div", { class: "bb-modal-foot" }, cancel, save));
  const root = el("div", { class: "bb-modal-backdrop" }, box);
  const close = () => { document.removeEventListener("keydown", onKey, true); root.remove(); if (back?.isConnected) back.focus({ preventScroll: true }); };
  const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !e.isComposing && !document.querySelector(".menu")) { e.preventDefault(); e.stopPropagation(); close(); } };
  cancel.onclick = close;
  root.addEventListener("mousedown", (e) => { if (e.target === root) close(); });
  document.body.append(root);
  document.addEventListener("keydown", onKey, true);

  const rows: { d: FieldDef; inp: FieldInput; orig: unknown }[] = [];
  const doSave = async () => {
    const orig: Record<string, unknown> = {}, now: Record<string, unknown> = {};
    for (const r of rows) { orig[r.d.field] = r.orig; now[r.d.field] = r.inp.get(); }
    const values = changedValues(orig, now);
    if (!Object.keys(values).length) { close(); return; }
    save.disabled = true; err.hidden = true;
    try {
      await post("/api/rms", { op: "fields", ticker: tk, values, as_of: asOf.value || undefined, comment: comment.value.trim() || undefined });
      toast(t(`${Object.keys(values).length} campo(s) salvos em ${tk}`, `${Object.keys(values).length} field(s) saved on ${tk}`));
      close();
      opts.onSaved?.();
    } catch (e) {
      err.textContent = String((e as Error)?.message ?? e); err.hidden = false; save.disabled = false;
    }
  };
  save.onclick = () => void doSave();
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.target as HTMLElement).tagName === "INPUT" && (e.target as HTMLInputElement).type !== "checkbox") { e.preventDefault(); void doSave(); }
    if (e.key !== "Escape") e.stopPropagation();
  });

  void (async () => {
    try {
      const [defs, cur] = await Promise.all([loadDefs(), api<any>(`/api/rms/fields/${encodeURIComponent(tk)}`)]);
      const current: Record<string, CurVal> = cur.current ?? {};
      const list = opts.fields?.length ? opts.fields.map((f) => defs.find((d) => d.field === f)).filter((d): d is FieldDef => !!d) : defs;
      body.replaceChildren();
      for (const d of list) {
        const c = current[d.field];
        const inp = fieldInput(d, c?.value, () => { save.disabled = rows.every((r) => sameValue(r.orig, r.inp.get())); });
        const hist = el("div", { class: "ude-hist", hidden: true });
        const link = el("a", { onclick: async () => {
          if (!hist.hidden) { hist.hidden = true; return; }
          hist.hidden = false; hist.textContent = "…";
          try {
            const h = await api<any>(`/api/rms/fields/${encodeURIComponent(tk)}/history?field=${encodeURIComponent(d.field)}`);
            hist.replaceChildren(...(h.rows ?? []).map((r: any) => el("div", {}, `${date(r.as_of)} · ${valueText(r.value)} · ${r.author ?? ""} ${r.source ? `(${r.source})` : ""}`)));
            if (!hist.childNodes.length) hist.textContent = t("sem histórico", "no history");
          } catch (e) { hist.textContent = String((e as Error)?.message ?? e); }
        } }, t("Histórico", "History"));
        body.append(el("div", { class: "ude-row" },
          el("div", { class: "ude-lbl" }, el("span", {}, d.label), el("span", { class: "mn" }, d.field)),
          el("div", { class: "ude-ctl" }, inp.node,
            el("div", { class: "ude-meta" },
              c ? el("span", {}, `${t("desde", "since")} ${date(c.as_of ?? c.set_at)}${c.author ? ` · ${c.author}` : ""}`) : el("span", {}, t("sem valor", "no value")),
              link), hist)));
        rows.push({ d, inp, orig: c?.value ?? null });
      }
      if (!rows.length) body.append(el("div", { class: "muted" }, t("Nenhum campo.", "No fields.")));
      (body.querySelector("input,select,textarea") as HTMLElement | null)?.focus();
    } catch (e) {
      body.replaceChildren(el("div", { class: "down" }, String((e as Error)?.message ?? e)));
    }
  })();
}
