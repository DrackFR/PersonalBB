import { el } from "../ui";
import { csvRecords, isRow, maxCsvBytes, parseLabJson, schema, typedValue, type Row } from "./lab-editor-core";
import "./lab-editor.css";

const PAGE = 12;

export function editor(input: Record<string, any>, change: (p: Record<string, any>) => void,
                       message: (s: string) => void): HTMLElement {
  let state = { ...input };
  const root = el("div", { class: "labe" });
  const body = el("div");
  const issue = el("div", { class: "labe-issue", role: "alert" });
  const button = (name: string, onclick: () => void) => el("button", { type: "button", onclick }, name);
  const invalid = () => root.querySelector<HTMLElement>('[aria-invalid="true"]');
  function ready() {
    const first = invalid();
    first?.focus();
    return !first;
  }
  function publish(next: Row) {
    state = next;
    change(state);
  }
  function watch(control: HTMLInputElement | HTMLTextAreaElement, apply: (v: string) => void) {
    control.oninput = () => {
      try {
        apply(control.value);
        control.removeAttribute("aria-invalid");
        control.setCustomValidity("");
      } catch (e) {
        control.setAttribute("aria-invalid", "true");
        control.setCustomValidity(e instanceof Error ? e.message : "Valor inválido");
      }
      const bad = invalid() as HTMLInputElement | HTMLTextAreaElement | null;
      issue.textContent = bad ? bad.getAttribute("aria-label") + " · " + bad.validationMessage : "";
    };
    return control;
  }
  function field(name: string, value: unknown, sample: unknown, update: (v: unknown) => void) {
    const label = { "aria-label": name };
    if (typeof sample === "boolean") {
      const select = el("select", label);
      for (const v of ["", "true", "false"]) select.add(new Option(v || "—", v));
      select.value = value == null ? "" : String(value);
      select.onchange = () => update(select.value === "" ? undefined : select.value === "true");
      return select;
    }
    const nested = sample !== null && typeof sample === "object";
    const text = value == null ? "" : nested ? JSON.stringify(value) : String(value);
    const control = nested || text.length > 64 || text.includes("\n")
      ? el("textarea", { ...label, rows: 2 }) : el("input", { ...label, type: "text" });
    control.value = text;
    if (typeof sample === "number") control.inputMode = "decimal";
    return watch(control, v => update(typedValue(v, sample)));
  }
  function arrayEditor(key: string, list: unknown[]) {
    const objects = list.every(isRow);
    let rows: Row[] = objects ? list : list.map(value => ({ value }));
    let fields = schema(rows);
    let page = 0;
    const box = el("section", { class: "labe-array" });
    function commit(next: Row[]) {
      rows = next;
      publish({ ...state, [key]: objects ? rows : rows.map(r => r.value ?? null) });
    }
    function display() {
      const last = Math.max(0, Math.ceil(rows.length / PAGE) - 1);
      page = Math.min(last, page);
      const start = page * PAGE;
      const columns = Object.keys(fields);
      const prev = button("‹", () => { if (ready()) { page--; display(); } });
      const next = button("›", () => { if (ready()) { page++; display(); } });
      prev.disabled = page === 0;
      next.disabled = page === last;
      prev.setAttribute("aria-label", key + " página anterior");
      next.setAttribute("aria-label", key + " próxima página");
      const add = button("+ Linha", () => {
        if (!ready()) return;
        page = Math.floor(rows.length / PAGE);
        commit([...rows, {}]);
        display();
      });
      add.disabled = !columns.length;
      const picker = el("input", { type: "file", accept: ".csv,text/csv", hidden: true });
      const upload = button("Substituir por CSV", () => { if (ready()) picker.click(); });
      picker.onchange = async () => {
        const file = picker.files?.[0];
        picker.value = "";
        if (!file) return;
        const before = state;
        try {
          if (file.size > maxCsvBytes) throw Error("Máximo de 5 MiB por CSV");
          const raw = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
          if (!box.contains(picker) || state !== before || !ready()) throw Error("Editor alterado. Reimporte o CSV.");
          const imported = csvRecords(raw, fields);
          if (!objects && imported.some(r => Object.keys(r).length !== 1 || !Object.hasOwn(r, "value")))
            throw Error("Use uma coluna chamada value");
          fields = schema(imported, fields);
          page = 0;
          commit(imported);
          display();
          message(key + " · " + rows.length + " registros importados");
        } catch (e) {
          message(key + " · " + String(e));
        }
      };
      const strip = el("div", { class: "labe-strip" }, el("strong", {}, key),
        String(rows.length) + " linhas", add, upload, picker, prev, (page + 1) + " / " + (last + 1), next);
      const table = el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "#"), columns.map(k => el("th", {}, k)))));
      const tbody = el("tbody");
      rows.slice(start, start + PAGE).forEach((row, local) => {
        const i = local + start;
        const remove = button("×", () => {
          if (!ready()) return;
          commit(rows.filter((_, j) => j !== i));
          display();
        });
        remove.setAttribute("aria-label", "Excluir " + key + " " + (i + 1));
        const tr = el("tr", {}, el("td", {}, String(i + 1), remove));
        for (const k of columns) {
          const label = key + " " + (i + 1) + " " + k;
          tr.append(el("td", {}, field(label, Object.hasOwn(row, k) ? row[k] : undefined, fields[k], v => {
            const updated = { ...rows[i] };
            if (v === undefined || v === "") delete updated[k];
            else updated[k] = v;
            const nextRows = rows.slice();
            nextRows[i] = updated;
            commit(nextRows);
          })));
        }
        tbody.append(tr);
      });
      table.append(tbody);
      box.replaceChildren(strip, columns.length ? el("div", { class: "labe-scroll" }, table)
        : el("small", {}, "Defina as colunas pelo CSV ou pelo JSON."));
    }
    display();
    return box;
  }

  const toggle = button("Editar JSON", () => {
    if (!ready()) return;
    if (body.querySelector(".labe-json")) structured();
    else {
      const raw = el("textarea", { class: "labe-json", "aria-label": "JSON", spellcheck: "false" });
      raw.value = JSON.stringify(state, null, 2);
      body.replaceChildren(watch(raw, s => {
        const next = parseLabJson(s);
        if (!isRow(next)) throw Error("Informe um objeto JSON");
        publish(next);
      }));
      toggle.textContent = "Editar campos";
    }
  });
  function structured() {
    toggle.textContent = "Editar JSON";
    const scalars = el("div", { class: "labe-scalars" });
    body.replaceChildren(scalars);
    for (const [key, value] of Object.entries(state)) {
      if (Array.isArray(value)) body.append(arrayEditor(key, value));
      else scalars.append(el("label", {}, key, field(key, value, value, v => publish({ ...state, [key]: v ?? null }))));
    }
  }
  root.append(el("div", { class: "labe-strip" }, toggle, el("small", {}, "CSV UTF-8 com cabeçalho · separador , ou ;")), issue, body);
  structured();
  return root;
}
