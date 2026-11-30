// BFLD: brapi's field dictionary (GET /api/v2/dictionary through /api/brapi/dictionary) — key, Portuguese name,
// description, formula, type, unit, category and the endpoints each field appears in. FLDS is the terminal's own
// catalogue; this one is the provider's, for reading brapi answers (DES, FII, FUND, OPT…) field by field.
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import "./system.css";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { sourceTag } from "./brapitkr";

register({
  name: "BFLD",
  title: ["Dicionário de campos da brapi", "brapi field dictionary"],
  usage: "BFLD [busca]",
  help: [
    "Dicionário público da brapi: cada campo das respostas da API com nome em português, descrição, fórmula de cálculo, tipo, unidade, categoria e os endpoints onde aparece. Busca sem acentos em chave, nome, descrição, categoria e endpoints; os botões filtram pela categoria. Fonte: brapi v2 /api/v2/dictionary (sem token, guardado por 7 dias). O catálogo dos campos do próprio terminal é o FLDS.",
    "brapi's public dictionary: every field of the API's answers with its Portuguese name, description, formula, type, unit, category and the endpoints it appears in. Accent-insensitive search over key, name, description, category and endpoints; the chips filter by category. Source: brapi v2 /api/v2/dictionary (no token, kept for 7 days). The terminal's own field catalogue is FLDS.",
  ],
  async render(v) {
    const query = v.ctx.tails.filter(Boolean).join(" ");
    const search = el("input", { class: "field", value: query, placeholder: t("buscar campo (ex.: dividendYield, patrimônio)", "search fields (e.g. dividendYield, equity)"),
                                 style: { width: "260px" } }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") v.retail(search.value.trim().split(/\s+/).filter(Boolean)); });
    v.tool.replaceChildren(search, el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("FLDS") }, t("Campos do terminal (FLDS)", "Terminal fields (FLDS)")));
    loading(v, "brapi v2");
    try {
      const d = await api<any>(`/api/brapi/dictionary?${qs({ search: query || undefined })}`, { signal: v.signal });
      let active = "";
      const cols: Col<any>[] = [
        { key: "key", label: t("Chave", "Key"), cls: () => "mn" },
        { key: "label", label: t("Nome", "Name"), title: (r) => r.description || undefined },
        { key: "category", label: t("Categoria", "Category") },
        { key: "type", label: t("Tipo", "Type") },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "description", label: t("Descrição", "Description") },
        { key: "calculation", label: t("Fórmula", "Formula"), cls: () => "mn" },
        { key: "endpoints", label: t("Endpoints", "Endpoints"), fmt: (x) => (x ?? []).join(" · "), raw: (r) => (r.endpoints ?? []).join(" ") },
      ];
      const holder = el("div");
      const chips = el("div", { class: "toolbar chips" });
      const draw = () => {
        const rows = active ? d.fields.filter((f: any) => f.category === active) : d.fields;
        chips.replaceChildren(
          el("button", { class: `chip ${active ? "" : "on"}`, onclick: () => { active = ""; draw(); } }, `${t("Todas", "All")} ${d.fields.length}`),
          ...d.categories.map((c: any) => {
            const n = d.fields.filter((f: any) => f.category === c.key).length;
            return n ? el("button", { class: `chip ${active === c.key ? "on" : ""}`, onclick: () => { active = c.key; draw(); } }, `${c.key} ${n}`) : null;
          }));
        holder.replaceChildren(rows.length ? table(rows, cols, { sortable: true })
          : el("div", { class: "empty" }, t("Nenhum campo encontrado", "No field found")));
        v.setExport(() => tableExport("campos-brapi", rows, cols));
      };
      draw();
      fill(v.body, chips, holder,
        el("div", { class: "note info" }, sourceTag(d), " ",
          t(`${d.total} campos no dicionário da brapi. Um campo nulo na resposta significa dado não publicado pela fonte (nunca zero).`,
            `${d.total} fields in brapi's dictionary. A null field in an answer means the source did not publish it (never zero).`)));
      v.status({ source: "brapi v2 /dictionary", ingested: d.ingested_at, ...sourceBadge("brapi", d.ingested_at, 7 * 24 * 60, d.stale),
                 badgeText: query ? `${d.fields.length}/${d.total}` : String(d.total) });
    } catch (e) {
      showError(v, e);
    }
  },
});
