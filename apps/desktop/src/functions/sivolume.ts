import { api, qs } from "../api";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { downloadCsv, el, table, tableExport, type Col } from "../ui";

interface VolumeRow {
  date: string;
  short: number;
  exempt: number;
  total: number;
  ratio: number;
  short_20: number | null;
  exempt_20: number | null;
  total_20: number | null;
  ratio_20: number | null;
}

const venues: [string, string][] = [
  ["CNMS", "FINRA NMS"], ["FNSQ", "Nasdaq TRF Carteret"], ["FNQC", "Nasdaq TRF Chicago"],
  ["FNYX", "NYSE TRF"], ["FORF", "OTC Reporting Facility"],
];

export function siVolume(v: View, security: string): HTMLElement {
  const select = el("select", { class: "field", "aria-label": t("Mercado Reg SHO", "Reg SHO facility") },
    venues.map(([value, label]) => el("option", { value }, label))) as HTMLSelectElement;
  const body = el("div");
  const volume = (x: number | null) => num(x, x != null && x % 1 !== 0 ? 2 : 0);
  const cols: Col<VolumeRow>[] = [
    { key: "date", label: t("Pregão", "Session"), fmt: date },
    { key: "short", label: t("Volume vendido", "Short volume"), num: true, fmt: volume },
    { key: "exempt", label: t("Isento", "Exempt"), num: true, fmt: volume },
    { key: "total", label: t("Volume FINRA", "FINRA volume"), num: true, fmt: volume },
    { key: "ratio", label: t("% vendido", "Short %"), num: true, fmt: (x) => pct(x, 2) },
    { key: "short_20", label: t("Vendido MM20", "Short MA20"), num: true, fmt: (x) => num(x, 0) },
    { key: "exempt_20", label: t("Isento MM20", "Exempt MA20"), num: true, fmt: (x) => num(x, 0) },
    { key: "total_20", label: t("Total MM20", "Total MA20"), num: true, fmt: (x) => num(x, 0) },
    { key: "ratio_20", label: t("% vendido MM20", "Short % MA20"), num: true, fmt: (x) => pct(x, 2) },
  ];
  let request = 0;
  async function loadVolume() {
    const active = ++request;
    const venue = select.value;
    body.replaceChildren(el("div", { class: "note", role: "status" }, t("Carregando FINRA Reg SHO…", "Loading FINRA Reg SHO…")));
    try {
      const d = await api<{ history: VolumeRow[]; failed_days: string[]; stale: boolean; source: string }>(
        `/api/si/${encodeURIComponent(security)}/volume?${qs({ venue })}`, { signal: v.signal, timeoutMs: 90_000 });
      if (active !== request || v.signal.aborted) return;
      const rows = d.history.slice().reverse();
      body.replaceChildren(
        ...(d.failed_days.length || d.stale ? [el("div", { class: "note" }, t(
          "Cobertura parcial ou dados em cache. Confira as datas disponíveis.", "Partial coverage or cached data. Check the available dates."))] : []),
        rows.length ? table(rows, cols, { sortable: true }) : el("div", { class: "note" },
          t("— Sem registros para o ativo neste mercado.", "— No records for this security at this facility.")),
        el("div", { class: "note" }, d.source,
          rows.length ? el("button", { class: "btn sm", onclick: () => downloadCsv(tableExport(`regsho_${security}_${venue}`, rows, cols)) }, "CSV") : null));
    } catch (e) {
      if (active !== request || v.signal.aborted) return;
      body.replaceChildren(el("div", { class: "err", role: "alert" }, String(e)),
        el("button", { class: "btn sm", onclick: loadVolume }, t("Tentar de novo", "Retry")));
    }
  }
  select.addEventListener("change", loadVolume);
  const section = el("section", {},
    el("div", { class: "sect" }, t("Volume vendido diário (Reg SHO)", "Daily short-sale volume (Reg SHO)"), " ", select),
    el("div", { class: "note" }, t(
      "Negócios divulgados pela FINRA fora de bolsa. O volume vendido já inclui os isentos. A média usa 20 pregões com observações.",
      "FINRA-disseminated off-exchange trades. Short volume includes exempt volume. The average uses 20 sessions with observations.")),
    body);
  void loadVolume();
  return section;
}
