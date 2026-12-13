import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import { chartThemeTail } from "./chartthemes";
import { chartDialog } from "./charttools";
import { sanitizeTemplateTails } from "./chartpresets";
import { findGraph, graphTags, saveChartGraph, shareGraphs } from "./graphlib";

interface Draft { security: string; title: string; tails: string[] }
const drafts = () => load<Draft[]>("pbb.chart.drafts", []);
export function saveDraft(d: Draft) {
  save("pbb.chart.drafts", [d, ...drafts().filter((x) => x.security !== d.security || x.title !== d.title)].slice(0, 30));
  toast(t("Rascunho salvo", "Draft saved"));
}
export function loadDraft(v: View) {
  const list = drafts();
  const body = el("div", { class: "gp-form" }, ...list.map((x) => el("button", { type: "button", onclick: () => {
    close();
    v.run([...(x.security.includes(":") ? ["SERIES", x.security] : [x.security, "CHART"]), ...x.tails].join(" "));
  } }, x.title + " · " + x.security)));
  if (!list.length) body.append(t("Use Ações → PersonalBB → Salvar rascunho.", "Use Actions → PersonalBB → Save Draft."));
  const close = chartDialog(v, t("Carregar rascunho", "Load a Saved Draft"), body);
}

export function saveToG(v: View, d: Draft, initialTags: string[], share: boolean) {
  let tags = [...initialTags];
  const name = el("input", { class: "gp-field", value: d.title, maxlength: 100, required: true, "aria-label": t("Título", "Title") });
  const tagText = el("span");
  const paintTags = () => { tagText.title = tagText.textContent = tags.join(", ") || t("<Sem etiquetas>", "<No Tags>"); };
  paintTags();
  function selectTags() {
    const values = graphTags().map((x) => el("input", { type: "checkbox", checked: tags.includes(x), value: x }));
    const add = el("input", { class: "gp-field gp-wide", placeholder: t("Novas etiquetas, separadas por vírgula", "New tags, comma separated") });
    const form = el("form", { class: "gp-form", onsubmit: (e: Event) => {
      e.preventDefault();
      tags = [...new Set([...values.filter((x) => x.checked).map((x) => x.value), ...add.value.split(",").map((x) => x.trim()).filter(Boolean)])];
      paintTags();
      done();
    } }, ...values.map((x) => el("label", {}, x, x.value)), add, el("button", { type: "submit" }, "OK"));
    const done = chartDialog(v, t("Etiquetas", "Tags"), form);
    add.focus();
  }
  const error = el("div", { role: "alert" });
  const template = el("input", { name: "saveMode", type: "radio", checked: true });
  const theme = el("input", { type: "checkbox" });
  const button = el("button", { type: "submit", form: "gp-save-form", "data-n": 1 }, el("small", {}, "1) "), t("Salvar", "Save"));
  const form = el("form", { class: "gp-save", id: "gp-save-form", onsubmit: (e: Event) => {
    e.preventDefault();
    if (!name.value.trim()) return name.focus();
    let tails = template.checked ? sanitizeTemplateTails(d.tails, d.security) : d.tails;
    tails = tails.filter((x) => !x.startsWith("THEME:"));
    if (!theme.checked) tails.push(chartThemeTail(d.tails));
    const graph = saveChartGraph(d.security, tails, name.value, tags, template.checked);
    if (!findGraph(graph.id)) {
      error.textContent = t("Não foi possível salvar em G. Verifique o armazenamento local.", "Could not save to G. Check local storage.");
      return;
    }
    const command = `G ${graph.id}`;
    const message = el("div", { class: "gp-confirm" },
      el("p", {}, t("Gráfico salvo com sucesso!", "Chart successfully saved!")),
      t("Você pode acessar este gráfico salvo a qualquer momento usando", "You can access this saved G chart at any time using"),
      el("div", {}, command));
    const open = el("button", { type: "button", "data-n": 1, title: t("Clique para abrir o gráfico.", "Click to open the chart."),
      onclick: () => { done(); close(); v.run(command); } }, el("small", {}, "1) "), t("Abrir gráfico", "Open Chart"));
    const done = chartDialog(v, t("Confirmação", "Confirmation"), message, [open], close);
    if (share) shareGraphs([graph]);
  } },
    el("p", {}, t("Para acessar os recursos avançados de gráficos, salve o gráfico em Meus gráficos (G<GO>).", "To access advanced charting features, save the chart to My Graphs (G<GO>).")),
    el("label", { class: "gp-save-row" }, t("Título", "Title"), name),
    el("div", { class: "gp-save-row" }, t("Etiquetas", "Tags"), el("div", {}, tagText, el("button", { type: "button", "data-n": 2, onclick: selectTags }, el("small", {}, "2) "), t("Selecionar", "Select")))),
    el("label", {}, el("input", { name: "saveMode", type: "radio" }), t("Salvar gráfico com os ativos exibidos.", "Save chart with displayed securities.")),
    el("label", {}, template, t("Salvar como modelo (usar com qualquer ativo).", "Save chart as a template  (use with any security).")),
    el("label", {}, theme, t("Aplicar tema padrão do gráfico.", "Apply default chart theme.")), error);
  const close = chartDialog(v, share ? t("Salvar e compartilhar", "Save and Share") : t("Salvar gráfico em G", "Save Chart to G"), form, [button], undefined, t("Cancelar", "Cancel"));
  name.select();
}
