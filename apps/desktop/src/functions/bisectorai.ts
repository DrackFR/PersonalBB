// BI <INDUSTRY> VIEW: the analyst view of an industry written by your AI from numbered public inputs (sidecar sectorai.py),
// above the data panel it was written from (Key Data, multiples against their own history, companies, release KPIs,
// events, deals, headlines). GET never spends; the view is generated on a click after the cost ceiling is shown.
import { api, post } from "../api";
import { big, date, num, pct, t } from "../format";
import { el, fill, table, toast, type Col } from "../ui";
import { age, ARROW, dropsText, evidence, KIND_NAME, sentimentBand, STANCE, viewRows, type Claim, type Estimate, type Generated, type Input, type SectorData } from "./bisectorai-core";
import { emptyLine, errLine, errText, lang, nodeName, note, openUrl, secHead, waitLine, type Screen } from "./bikit";
import "./bisectorai.css";

const T = (x: [string, string] | null | undefined) => (x ? t(x[0], x[1]) : "");
const dash = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));
const n2 = (v: number | null | undefined) => (v == null ? "—" : num(v, Math.abs(v) >= 100 ? 0 : 2));
const p1 = (v: number | null | undefined) => pct(v, 1, false);

export function viewPage(s: Screen, host: HTMLElement) {
  const node = s.where.node;
  const aiBox = el("div", { class: "sai-ai" }), dataBox = el("div", { class: "sai-data" });
  fill(host, el("div", { class: "bi-page sai" }, secHead(t(`Visão IA: ${nodeName(s, node)}`, `AI View: ${nodeName(s, node)}`)), aiBox, dataBox));
  let d: SectorData | null = null, busy = false, confirm: Estimate | null = null;

  const ref = (id: string) => dataBox.querySelector<HTMLElement>(`[data-ref="${id}"]`);
  const chip = (i: Input) => el("button", { type: "button", class: "chip sai-ref", title: `${T(KIND_NAME[i.kind])} ${i.id}: ${i.text}`, onclick: () => {
    const r = ref(i.id);
    if (r) { r.scrollIntoView({ block: "center" }); r.classList.add("sai-hl"); setTimeout(() => r.classList.remove("sai-hl"), 1600); }
    else toast(`${i.id}: ${i.text}`);
  } }, i.id);
  const chips = (ids: string[], inputs: Input[]) => el("span", { class: "sai-chips" }, ...evidence(ids, inputs).map(chip));

  // ---------------------------------------------------------------- the AI view
  function drawAi() {
    if (!d) return;
    const g = d.view, a = d.ai, en = lang() === "en";
    const head: (HTMLElement | null)[] = [];
    if (busy) head.push(waitLine(t("a visão (uma chamada ao modelo mais barato)", "the view (one call to the cheapest model)")));
    else if (confirm) {
      head.push(el("div", { class: "sai-confirm", role: "group" },
        el("span", {}, t(`Envia ${confirm.inputs} entradas (≈ ${num(confirm.tokens_est, 0)} tokens) a ${confirm.label ?? confirm.model}. Custo máximo US$ ${num(confirm.usd_max, 4)} (típico US$ ${num(confirm.usd_typical, 4)}).`,
          `Sends ${confirm.inputs} inputs (≈ ${num(confirm.tokens_est, 0)} tokens) to ${confirm.label ?? confirm.model}. Cost ceiling US$ ${num(confirm.usd_max, 4)} (typical US$ ${num(confirm.usd_typical, 4)}).`)),
        el("button", { type: "button", class: "btn sm primary", onclick: () => void generate(!!g) }, t("Confirmar", "Confirm")),
        el("button", { type: "button", class: "btn sm", onclick: () => { confirm = null; drawAi(); } }, t("Cancelar", "Cancel"))));
    } else if (a.state === "disabled") {
      head.push(el("div", { class: "sai-off" }, el("span", {}, `${t("IA desligada", "AI off")}: ${errText(new Error(a.reason ?? ""))} `),
        el("button", { type: "button", class: "btn sm", onclick: () => s.v.run("ASK") }, t("Ajustes da IA (ASK)", "AI settings (ASK)"))));
    } else if (a.state === "running") head.push(waitLine(t("a visão já está sendo gerada", "the view is already being generated")));
    else head.push(el("div", { class: "bi-tools" }, el("button", { type: "button", class: "btn sm primary", disabled: !d.inputs.length, onclick: () => void quote() },
      g ? t("Atualizar", "Refresh") : t("✦ Gerar visão do setor", "✦ Generate sector view")),
      d.inputs.length ? null : el("span", { class: "bi-mut" }, t("sem dados públicos para este nó ainda", "no public data for this node yet"))));
    if (!g) { fill(aiBox, ...head, a.state !== "disabled" && !busy && !confirm ? note(t("A visão é escrita pela sua IA a partir das entradas numeradas abaixo, só quando você pede.", "The view is written by your AI from the numbered inputs below, only when you ask.")) : null); return; }
    const v = g.view, inputs = g.inputs;
    const list = (title: string, rows: Claim[], lead?: (c: Claim) => HTMLElement | null) => rows.length ? el("div", { class: "sai-sec" }, el("div", { class: "sai-h" }, title),
      ...rows.map((c) => el("div", { class: "sai-claim" }, lead ? lead(c) : null, el("span", { class: "sai-txt" }, c.text, c.why ? el("span", { class: "bi-mut" }, ` — ${c.why}`) : null), chips(c.ids, inputs)))) : null;
    const band = v.sentiment ? sentimentBand(v.sentiment.score) : null;
    fill(aiBox, ...head,
      el("div", { class: "sai-meta" }, el("span", { class: "bi-ai" }, t("IA", "AI")),
        ` ${t(`gerado há ${age(g.at)}`, `generated ${age(g.at)} ago`)} · ${g.model_label || g.model} · US$ ${num(g.cost, 4)} · ${t(`${g.kept} itens mantidos`, `${g.kept} items kept`)}`,
        g.dropped ? el("span", { class: "sai-drop", title: dropsText(g.drops, en) }, ` · ${t(`${g.dropped} descartados`, `${g.dropped} dropped`)}: ${dropsText(g.drops, en)}`) : null,
        g.truncated ? el("span", { class: "bi-tag" }, t(" · resposta cortada no limite", " · answer cut at the limit")) : null,
        g.fixture ? el("span", { class: "bi-tag" }, t(" · fictício (fixtures)", " · fictitious (fixtures)")) : null),
      v.thesis.length ? el("div", { class: "sai-thesis" }, ...v.thesis.map((c) => el("p", {}, c.text, " ", chips(c.ids, inputs)))) : emptyLine(t("Nenhuma frase da tese passou na conferência.", "No thesis sentence passed the check.")),
      el("div", { class: "sai-grid" },
        el("div", {},
          list(t("Vetores", "Drivers"), v.drivers, (c) => el("span", { class: `sai-dir ${c.direction === "up" ? "up" : c.direction === "down" ? "down" : ""}`, title: c.direction ?? "" }, ARROW[c.direction ?? "flat"])),
          list(t("Riscos", "Risks"), v.risks),
          list(t("Catalisadores", "Catalysts"), v.catalysts, (c) => el("span", { class: "sai-date" }, c.date ? date(c.date) : t("sem data", "undated")))),
        el("div", {},
          v.sentiment && band ? el("div", { class: "sai-sec" }, el("div", { class: "sai-h" }, t("Sentimento", "Sentiment")),
            el("div", { class: "sai-sent" }, el("div", { class: "sai-bar", role: "meter", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(v.sentiment.score) },
              el("div", { class: `sai-fill ${band.cls}`, style: { width: `${v.sentiment.score}%` } })), el("b", {}, `${v.sentiment.score}/100`), ` ${t(band.pt, band.en)}`), chips(v.sentiment.ids, inputs)) : null,
          v.valuation ? el("div", { class: "sai-sec" }, el("div", { class: "sai-h" }, "Valuation"),
            el("div", { class: "sai-claim" }, el("b", { class: `sai-stance ${v.valuation.stance}` }, T(STANCE[v.valuation.stance])), el("span", { class: "sai-txt" }, v.valuation.text), chips(v.valuation.ids, inputs))) : null,
          list(t("O que acompanhar", "What to watch"), v.watch))),
      note(T(g.note)), d.note_personal && g.personal ? note(T(d.note_personal)) : null);
  }

  async function quote() {
    try {
      const e = await post<Estimate>(`/api/sectorai/${node}`, { lang: lang(), estimate: 1 }, {}, { signal: s.v.signal, timeoutMs: 60_000 });
      if (!s.alive()) return;
      if (e.disabled) { d!.ai = { state: "disabled", reason: e.disabled }; drawAi(); return; }
      confirm = e;
      drawAi();
    } catch (e: any) { if (e?.name !== "AbortError" && s.alive()) toast(errText(e)); }
  }
  async function generate(refresh: boolean) {
    confirm = null;
    busy = true;
    drawAi();
    try {
      const r = await post<Generated & { disabled?: string }>(`/api/sectorai/${node}`, { lang: lang(), refresh: refresh ? 1 : 0 }, {}, { signal: s.v.signal, timeoutMs: 240_000 });
      if (!s.alive()) return;
      if (r.disabled) d!.ai = { state: "disabled", reason: r.disabled };
      else { d!.view = r; d!.ai = { ...d!.ai, state: "ready" }; }
    } catch (e: any) { if (e?.name !== "AbortError" && s.alive()) toast(errText(e)); }
    busy = false;
    if (s.alive()) drawAi();
  }

  // ---------------------------------------------------------------- the data panel (always)
  const refCol = <T extends { ref: string }>(): Col<T> => ({ key: "ref", label: "#", fmt: (v) => el("span", { class: "sai-id" }, v) });
  const block = (title: string, rows: any[], cols: Col<any>[], empty: string) => el("div", { class: "sai-sec" }, el("div", { class: "sai-h" }, `${title} (${rows.length})`),
    rows.length ? el("div", { class: "bi-scroll" }, table(rows, cols, { fit: true, kit: false, rowClass: () => "sai-row" })) : el("div", { class: "bi-mut" }, empty));
  function drawData() {
    if (!d) return;
    const x = d.data, en = lang() === "en";
    const tagRows = () => dataBox.querySelectorAll<HTMLTableRowElement>("tr.sai-row").forEach((tr) => { const id = tr.querySelector(".sai-id")?.textContent; if (id) tr.dataset.ref = id; });
    const kpiCols: Col<any>[] = [{ key: "ticker", label: t("Empresa", "Company") }, ...x.kpi_table.keys.map((k: any): Col<any> => ({
      key: k.id, label: `${en ? k.label[1] : k.label[0]}${k.basis === "stock" ? "" : ` (${k.basis})`}`, num: true,
      fmt: (_v, r) => { const c = r.values[k.id]; return c ? `${n2(c.value)} ${c.unit ?? ""}`.trim() : "—"; }, title: (r) => r.values[k.id]?.quote ?? undefined }))];
    fill(dataBox,
      el("div", { class: "sai-h sai-dh" }, t("Dados do setor (entradas numeradas)", "Sector data (numbered inputs)")),
      block(t("Múltiplos vs. o próprio histórico", "Multiples vs. their own history"), x.multiples, [refCol(),
        { key: "en", label: t("Múltiplo", "Multiple"), fmt: (_v, r) => (en ? r.en : r.pt) },
        { key: "value", label: t("Mediana hoje", "Median today"), num: true, fmt: (v, r) => (r.key === "dy" ? p1(v) : n2(v)) },
        { key: "companies", label: t("Empresas", "Companies"), num: true },
        { key: "hist_n", label: t("Dias no histórico", "Days of history"), num: true, title: (r) => (r.hist_from ? t(`desde ${date(r.hist_from)}`, `since ${date(r.hist_from)}`) : undefined) },
        { key: "hist_median", label: t("Mediana do histórico", "History median"), num: true, fmt: (v, r) => (r.key === "dy" ? p1(v) : n2(v)) },
        { key: "pct", label: t("Percentil", "Percentile"), num: true, fmt: (v) => (v == null ? "—" : pct(v, 0)) },
        { key: "stance", label: t("Leitura", "Reading"), fmt: (v) => T(STANCE[v as keyof typeof STANCE]) }],
        t("Sem múltiplos: o nó não tem empresas na TradingView ou a consulta falhou.", "No multiples: the node has no TradingView companies or the query failed.")),
      block(t("Empresas", "Companies"), x.companies, [refCol(), { key: "id", label: "Ticker" }, { key: "name", label: t("Nome", "Name") },
        { key: "mcap_usd", label: t("Valor de mercado (US$)", "Market cap (US$)"), num: true, fmt: (v) => big(v) },
        { key: "pe", label: t("P/L", "P/E"), num: true, fmt: n2 }, { key: "ev_ebitda", label: "EV/EBITDA", num: true, fmt: n2 }, { key: "pb", label: t("P/VP", "P/B"), num: true, fmt: n2 },
        { key: "dy", label: "DY", num: true, fmt: p1 }, { key: "roe", label: "ROE", num: true, fmt: p1 }, { key: "perf_ytd", label: t("No ano", "YTD"), num: true, fmt: p1 }, { key: "perf_1y", label: "1A", num: true, fmt: p1 }],
        t("Sem empresas com cotação.", "No quoted company.")),
      block("Key Data", x.keydata, [refCol(), { key: "name", label: t("Série", "Series"), fmt: (_v, r) => (en ? r.name_en : r.name) },
        { key: "value", label: t("Último", "Last"), num: true, fmt: (v, r) => `${n2(v)} ${en ? r.unit_en : r.unit}` }, { key: "date", label: t("Data", "Date"), fmt: (v) => date(v) },
        { key: "chg", label: t("Variação", "Change"), num: true, fmt: (v, r) => (v == null ? "—" : `${n2(v)} ${r.chg_kind ?? ""}`), cls: (v) => (v > 0 ? "up" : v < 0 ? "down" : "") },
        { key: "z", label: "z", num: true, fmt: n2 }, { key: "src", label: t("Fonte", "Source"), fmt: dash }],
        t("Nenhuma série em cache para este nó (abra a Biblioteca de dados para baixar).", "No cached series for this node (open the Data Library to fetch them).")),
      block(t("KPIs dos releases (com citação)", "Release KPIs (quoted)"), x.kpis, [refCol(), { key: "ticker", label: t("Empresa", "Company") },
        { key: "label", label: t("Indicador", "Indicator"), fmt: (v, r) => `${r.kind === "guidance" ? t("guidance: ", "guidance: ") : r.kind === "event" ? t("evento: ", "event: ") : ""}${dash(v)}` },
        { key: "value", label: t("Valor", "Value"), num: true, fmt: (v, r) => (r.kind === "guidance" ? [r.low, r.high].filter((z) => z != null).map(n2).join(" – ") || "—" : `${n2(v)} ${r.unit ?? ""}`.trim()) },
        { key: "period", label: t("Período", "Period"), fmt: dash }, { key: "quote", label: t("Citação", "Quote"), fmt: (v) => el("span", { class: "sai-q" }, dash(v)), title: (r) => r.quote ?? undefined }],
        t("Nenhuma empresa deste nó foi lida em KPI ainda (KPI <ticker> lê o release).", "No company of this node was read in KPI yet (KPI <ticker> reads the release).")),
      x.kpi_table.keys.length ? el("div", { class: "sai-sec" }, el("div", { class: "sai-h" }, t("Tabela setorial de KPIs", "Sector KPI table")),
        el("div", { class: "bi-scroll" }, table(x.kpi_table.rows, kpiCols, { kit: false }))) : null,
      block(t("Eventos", "Events"), x.events, [refCol(), { key: "date", label: t("Data", "Date"), fmt: (v) => date(v) }, { key: "kind", label: t("Tipo", "Kind") },
        { key: "title", label: t("Evento", "Event"), fmt: (v, r) => (en && r.title_en ? r.title_en : v) }, { key: "source", label: t("Fonte", "Source"), fmt: dash }],
        t("Nenhum evento datado nos próximos 60 dias.", "No dated event in the next 60 days.")),
      x.deals.length ? block(t("Negócios (M&A)", "Deals (M&A)"), x.deals, [refCol(), { key: "date", label: t("Data", "Date"), fmt: (v) => date(v) }, { key: "type", label: t("Tipo", "Type"), fmt: dash },
        { key: "status", label: "Status", fmt: dash }, { key: "target", label: t("Alvo", "Target"), fmt: dash }, { key: "acquirer", label: t("Comprador", "Acquirer"), fmt: dash }], "") : null,
      block(t("Manchetes de 30 dias", "Headlines of 30 days"), x.headlines, [refCol(), { key: "date", label: t("Data", "Date"), fmt: (v) => date(v) }, { key: "publisher", label: t("Veículo", "Publisher") },
        { key: "title", label: t("Título", "Title"), fmt: (v, r) => el("button", { type: "button", class: "bi-lnk", title: r.summary ?? "", onclick: () => openUrl(r.url) }, v) }],
        t("Nenhum item público do nó em 30 dias.", "No public item for the node in 30 days.")),
      Object.keys(d.errors).length ? el("div", { class: "bi-src" }, `${t("Fontes com falha", "Sources that failed")}: ${Object.entries(d.errors).map(([k, v]) => `${k}: ${v}`).join(" · ")}`) : null);
    tagRows();
  }

  const run = async () => {
    if (!d) fill(dataBox, waitLine(t("os dados do setor", "the sector data")));
    try {
      const r = await api<SectorData>(`/api/sectorai/${node}?lang=${lang()}`, { signal: s.v.signal, timeoutMs: 60_000 });
      if (!s.alive()) return;
      d = r;
      drawAi();
      drawData();
      const n = r.inputs.length;
      s.status({ source: "BI VIEW", base: t(`${n} entradas${r.view ? ` · visão de ${age(r.view.at)}` : ""}`, `${n} inputs${r.view ? ` · view ${age(r.view.at)} old` : ""}`),
        badge: Object.keys(r.errors).length && !r.fixture ? "stale" : "fresh", badgeText: r.fixture ? t("fictício", "fixture") : t("público", "public") });
    } catch (e: any) {
      if (e?.name !== "AbortError" && s.alive()) { fill(dataBox, errLine(e, () => void run())); s.status({ source: "BI VIEW", base: errText(e), badge: "error", badgeText: t("erro", "error") }); }
    }
  };
  s.setRefresh(run);
  s.setExport(() => ({ name: `BI_view_${node}`, header: [t("Seção", "Section"), t("Texto", "Text"), t("Direção/data", "Direction/date"), t("Fontes", "Sources")],
    rows: d?.view ? viewRows(d.view.view, lang() === "en") : [] }));
  void run();
}
