// FLDS: data dictionary — every field the terminal shows, with unit, frequency, markets, source, basis and where to see it.
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import "./system.css";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";

const KIND: Record<string, [string, string]> = {
  fonte: ["fonte", "source"], calculado: ["calculado", "computed"], terceiros: ["terceiros", "third-party"],
  "fonte / calculado": ["fonte / calculado", "source / computed"],
};

register({
  name: "FLDS",
  title: ["Dicionário de campos", "Field catalogue"],
  usage: "FLDS [busca]",
  help: [
    "Dicionário de dados: cada campo exibido pelo terminal com descrição, categoria, unidade, frequência, mercados, fonte, se vem da fonte, é calculado aqui ou é de terceiros, e a função onde aparece. Busca sem acentos em código, nome, definição, fonte e função; clique no campo para abrir a função (séries macro abrem em SERIES).",
    "Data dictionary: every field the terminal shows with description, category, unit, frequency, markets, source, whether it comes from the source, is computed in-house or is third-party, and the function that shows it. Accent-insensitive search over id, name, definition, source and function; click a field to open its function (macro series open in SERIES).",
  ],
  async render(v) {
    const query = v.ctx.tails.filter(Boolean).join(" ");
    const search = el("input", { class: "field", value: query, placeholder: t("buscar campo (ex.: dividend, selic, margem)", "search fields (e.g. dividend, selic, margin)"),
                                 style: { width: "260px" } }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") v.retail(search.value.trim().toUpperCase().split(/\s+/).filter(Boolean)); });
    v.tool.replaceChildren(search, el("button", { type: "button", class: "btn sm ghost", title: t("Campos das respostas da brapi (dicionário público)", "Fields of brapi's answers (public dictionary)"),
                                              onclick: () => v.run("BFLD") }, t("Dicionário brapi (BFLD)", "brapi dictionary (BFLD)")));
    loading(v, t("catálogo", "catalogue"));
    try {
      const d = await api(`/api/fields?${qs({ q: query })}`, { signal: v.signal });
      let active = "";
      const open = (fn: string) => v.run(fn.split(" · ")[0]);
      const cols: Col<any>[] = [
        { key: "id", label: t("Campo", "Field"), fmt: (x, r) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); open(r.function); } }, x) },
        { key: "name", label: t("Descrição", "Description"), fmt: (x, r) => t(x, r.name_en), title: (r) => t(r.definition, r.definition_en) || undefined },
        { key: "category", label: t("Categoria", "Category") },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "freq", label: t("Freq.", "Freq.") },
        { key: "markets", label: t("Mercados", "Markets") },
        { key: "source", label: t("Fonte", "Source") },
        { key: "kind", label: t("Base", "Basis"), fmt: (x) => (KIND[x] ? t(...KIND[x]) : x), cls: (x) => (x === "terceiros" ? "muted" : "") },
        { key: "function", label: t("Função", "Function"), fmt: (x) => el("a", { href: "#", class: "mn", onclick: (e: Event) => { e.preventDefault(); open(x); } }, x) },
        { key: "definition", label: t("Definição", "Definition"), fmt: (x, r) => t(x, r.definition_en) },
      ];
      const holder = el("div");
      const lined = (x: HTMLElement) => { x.classList.add("lined"); return x; };
      const chips = el("div", { class: "toolbar chips" });
      const draw = () => {
        const rows = active ? d.items.filter((it: any) => it.category === active) : d.items;
        chips.replaceChildren(
          el("button", { class: `chip ${active ? "" : "on"}`, onclick: () => { active = ""; draw(); } }, `${t("Todas", "All")} ${d.items.length}`),
          ...d.categories.map((c: any) => {
            const n = d.items.filter((it: any) => it.category === c.key).length;
            return n ? el("button", { class: `chip ${active === c.key ? "on" : ""}`, onclick: () => { active = c.key; draw(); } }, `${c.key} ${n}`) : null;
          }));
        holder.replaceChildren(rows.length ? lined(table(rows, cols, { sortable: true }))
          : el("div", { class: "empty" }, t("Nenhum campo encontrado", "No field found")));
        v.setExport(() => tableExport("campos", rows, cols));
      };
      draw();
      fill(v.body, chips, holder,
        el("div", { class: "note" }, t(`${d.total} campos. Base: fonte = valor como publicado; calculado = calculado neste terminal a partir das fontes; terceiros = consenso/estimativa repassada, não própria.`,
                                       `${d.total} fields. Basis: source = value as published; computed = computed in this terminal from the sources; third-party = consensus/estimate passed through, not in-house.`)));
      v.status({ source: t("catálogo interno", "internal catalogue"), badge: "fresh", badgeText: query ? `${d.items.length}/${d.total}` : String(d.total) });
    } catch (e) {
      showError(v, e);
    }
  },
});
