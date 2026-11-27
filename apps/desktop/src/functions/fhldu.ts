import { api, qs } from "../api";
import { register } from "../command";
import { big, bilingual, date, num, pct, t } from "../format";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";

const QUARTER = /^\d{4}Q[1-4]$/;
const KINDS = ["AUTO", "TICKER", "CUSIP", "ISIN"];
const ACTIVE = ["downloading", "ingesting"];
interface Build { state: string; quarter?: string; bytes?: number; total?: number; error?: string }
interface Status { quarters: string[]; job: Build; fixture: boolean }
interface Fund {
  series_name: string;
  registrant_name: string;
  cik: string;
  accession_number: string;
  reported: string;
  filed: string;
  cusips: string | null;
  shares: number | null;
  value_usd: number | null;
  weight: number | null;
}
interface Answer {
  quarter: string;
  needs_download?: boolean;
  rows: Fund[];
  resolved?: string | null;
  mapping_error?: string;
  issuer?: { name: string; cik: number };
  fixture: boolean;
}

register({
  name: "FHLDU",
  title: ["Fundos EUA por ativo (N-PORT)", "US fund holders (N-PORT)"],
  needs: ["bigdata"],
  tails: KINDS,
  usage: "FHLDU <TICKER|CUSIP|ISIN> [AAAAQn] [TICKER|CUSIP|ISIN]",
  examples: ["FHLDU AAPL", "FHLDU 037833100", "FHLDU US0378331005"],
  help: [
    "Consulta posições divulgadas em N-PORT por fundos e ETFs dos EUA. Importe a edição trimestral da SEC uma vez. Datas são as do relatório de cada fundo.",
    "Look up holdings reported on Form N-PORT by US funds and ETFs. Import an SEC quarterly release once. Dates follow each fund's report.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const chosen = tails.find((x) => QUARTER.test(x)) ?? "";
    const identifier = tails.find((x) => !QUARTER.test(x) && !KINDS.includes(x) && x !== "US") ?? v.ctx.security ?? "";
    const selected = tails.find((x) => KINDS.includes(x)) ?? "AUTO";
    const search = el("input", { class: "field", value: identifier, "aria-label": t("Ativo", "Security"),
      placeholder: "AAPL / 037833100 / US0378331005" }) as HTMLInputElement;
    const quarter = el("input", { class: "field", value: chosen, placeholder: "2026Q3",
      "aria-label": t("Edição trimestral", "Quarterly release") }) as HTMLInputElement;
    const kind = el("select", { class: "field", "aria-label": t("Tipo de identificador", "Identifier type") },
      KINDS.map((value) => el("option", { value }, value))) as HTMLSelectElement;
    kind.value = selected;
    const form = el("form", { class: "chips", onsubmit: (e: Event) => {
      e.preventDefault();
      const q = quarter.value.toUpperCase().replace(/\s/g, "");
      if (q && !QUARTER.test(q)) {
        quarter.setCustomValidity(t("Use o formato AAAAQn", "Use YYYYQn format"));
        quarter.reportValidity();
        return;
      }
      const id = search.value.trim().toUpperCase().replace(/ US$/, ".US").replace(/\s+/g, ".");
      v.retail([id, q, kind.value === "AUTO" ? "" : kind.value].filter(Boolean));
    } }, search, kind, quarter, el("button", { class: "btn sm", type: "submit" }, t("Consultar", "Search")));
    quarter.addEventListener("input", () => quarter.setCustomValidity(""));
    v.tool.replaceChildren(form, el("button", { class: "btn sm", onclick: () => v.run("FHLD PETR4") }, "FHLD B3"));
    loading(v, "SEC Form N-PORT");
    const body = el("div", { class: "pf-page" });

    function draw(status: Status, d?: Answer) {
      if (v.signal.aborted) return;
      const job = status.job;
      const active = ACTIVE.includes(job.state);
      const size = (bytes?: number) => bytes ? `${num(bytes / 1024 ** 2, 0)} MB` : "—";
      const download = el("button", { class: "btn sm", disabled: active, onclick: async () => {
        (download as HTMLButtonElement).disabled = true;
        try {
          await api("/api/fhldu/build", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ quarter: chosen }), signal: v.signal });
          await follow(true);
        } catch (e) { showError(v, e); }
      } }, chosen ? t(`Importar ${chosen}`, `Import ${chosen}`) : t("Importar última edição SEC", "Import latest SEC release"));
      const rows = d?.rows ?? [];
      const cols: Col<Fund>[] = [
        { key: "series_name", label: t("Fundo", "Fund"), fmt: (x, r) => x ?? r.registrant_name ?? "—" },
        { key: "registrant_name", label: t("Registrante", "Registrant") },
        { key: "reported", label: t("Data-base", "Report date"), fmt: date },
        { key: "filed", label: t("Entrega", "Filing date"), fmt: (x, r) => r.cik && r.accession_number && !status.fixture ? el("a", {
          href: `https://www.sec.gov/Archives/edgar/data/${encodeURIComponent(r.cik)}/${r.accession_number.replaceAll("-", "")}/${r.accession_number}-index.html`,
          target: "_blank", rel: "noopener noreferrer",
        }, date(x)) : date(x) },
        { key: "cusips", label: "CUSIP" },
        { key: "shares", label: t("Ações", "Shares"), num: true, fmt: (x) => num(x, 0) },
        { key: "value_usd", label: t("Valor (US$)", "Value (USD)"), num: true, fmt: (x) => x == null ? "—" : big(x) },
        { key: "weight", label: t("% patrimônio", "% net assets"), num: true, fmt: (x) => pct(x, 2) },
      ];
      fill(body,
        el("div", { class: "chips" }, status.quarters.map((q) => el("button", {
          class: `chip ${q === (d?.quarter || chosen) ? "on" : ""}`,
          onclick: () => v.retail([identifier, q, selected === "AUTO" ? "" : selected].filter(Boolean)),
        }, q)), !chosen || !status.quarters.includes(chosen) ? download : null),
        active ? el("div", { class: "note", role: "status" }, job.state === "ingesting"
          ? t(`Indexando ${job.quarter ?? ""}…`, `Indexing ${job.quarter ?? ""}…`)
          : t(`Baixando ${job.quarter ?? ""} · ${size(job.bytes)} de ${size(job.total)}`,
              `Downloading ${job.quarter ?? ""} · ${size(job.bytes)} of ${size(job.total)}`)) : null,
        job.error ? el("div", { class: "err", role: "alert" }, bilingual(job.error)) : null,
        d?.mapping_error ? el("div", { class: "note" }, bilingual(d.mapping_error)) : null,
        !d && identifier ? null : rows.length ? table(rows, cols, { sortable: true }) : el("div", { class: "note" }, !identifier
          ? t("Informe ticker, CUSIP ou ISIN.", "Enter a ticker, CUSIP or ISIN.")
          : d?.needs_download ? t("Importe a edição trimestral para consultar. O ZIP da SEC pode ter centenas de MB.",
            "Import a quarterly release to search it. The SEC ZIP can be several hundred MB.")
          : d?.resolved == null ? t("— Identificador sem correspondência. Tente CUSIP ou ISIN.",
            "— Identifier could not be resolved. Try CUSIP or ISIN.") : t("— Nenhum fundo encontrado na edição.", "— No funds found in this release.")),
        el("div", { class: "note" }, t("Último relatório público de cada série na edição selecionada.",
          "Latest public filing for each fund series in the selected release.")));
      if (!body.isConnected) v.body.replaceChildren(body);
      if (d) v.setExport(() => tableExport(`fhldu_${identifier}_${d.quarter}`, rows, cols));
      v.subtitle([identifier, d?.issuer?.name, d?.quarter].filter(Boolean).join(" · "));
      v.status({ source: status.fixture ? "PersonalBB fixtures" : "SEC Form N-PORT", base: d?.quarter });
    }

    async function follow(afterBuild: boolean) {
      let status = await api<Status>(`/api/fhldu/status?at=${Date.now()}`, { signal: v.signal });
      while (ACTIVE.includes(status.job.state) && !v.signal.aborted) {
        draw(status);
        await new Promise((resolve) => setTimeout(resolve, 1000));
        v.signal.throwIfAborted();
        status = await api<Status>(`/api/fhldu/status?at=${Date.now()}`, { signal: v.signal });
      }
      const useQuarter = chosen || (afterBuild && status.job.state === "ready" ? status.job.quarter : undefined);
      const result = identifier ? await api<Answer>(`/api/fhldu?${qs({ id: identifier, kind: selected, quarter: useQuarter })}`,
        { signal: v.signal, timeoutMs: 90_000 }) : undefined;
      draw(status, result);
    }
    await follow(false);
  },
});
