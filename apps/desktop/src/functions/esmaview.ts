// Rating history from ESMA's European Rating Platform (worker: sovratings.py, /api/ratinghist), used by CRPR for a
// country code or a security ticker. A helper module: registers nothing.
import { api, qs } from "../api";
import { date, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { note } from "./altdata";
import { n, source, tr } from "./ratesxkit";
import { ratingNotch } from "./crpr-core";

interface Rating { id: string; agency: string; agency_name: string; issuer: string | null; country: string | null;
  term: string | null; currency: string | null; value: string | null; status: string | null; date: string | null }
interface Action { date: string | null; code: string; label_pt: string; label_en: string; value: string | null; from?: string | null;
  notches?: number | null; agency_name: string; issuer: string | null; term: string | null; currency: string | null; documents: string[] }

export const term = (x: string | null) => (x === "L" ? t("longo", "long") : x === "S" ? t("curto", "short") : "—");
export const curr = (x: string | null) => (x === "FC" ? t("moeda estrangeira", "foreign currency") : x === "LC" ? t("moeda local", "local currency") : "—");

/** "BB- → BB" with the move in notches when the previous value is known. */
export const move = (a: { value: string | null; from?: string | null }) => (a.from && a.value && a.from !== a.value ? `${a.from} → ${a.value}` : a.value ?? "—");

export function actionCols(withIssuer: boolean): Col<any>[] {
  return [
    { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
    ...(withIssuer ? [{ key: "issuer", label: t("Emissor", "Issuer") } as Col<any>] : []),
    { key: "agency_name", label: t("Agência", "Agency") },
    { key: "label_en", label: t("Ação", "Action"), fmt: (_x, r) => t(r.label_pt, r.label_en) },
    { key: "value", label: "Rating", fmt: (_x, r) => {
      const up = ratingNotch(r.value), from = ratingNotch(r.from);
      const cls = up != null && from != null && up !== from ? (up > from ? "rx-up" : "rx-down") : "";
      return el("span", { class: cls }, move(r));
    }, raw: (r) => r.value },
    { key: "documents", label: t("Documentos", "Documents"), fmt: (x: string[]) => (x?.length ? el("span", { title: x.join("\n") }, String(x.length)) : ""),
      raw: (r) => r.documents?.join(" ") },
  ];
}

/** The screen for one country ("BR") or one issuer's ticker ("PETR4.BZ"). */
export async function renderRatingHistory(v: View, main: HTMLElement, tail: string) {
  loading(v, "ESMA");
  const query = /^[A-Z]{2}$/.test(tail) ? { country: tail } : { ticker: tail };
  let d: any;
  try { d = await api(`/api/ratinghist?${qs(query)}`, { signal: v.signal, timeoutMs: 120_000 }); }
  catch (e) { return showError(v, e); }
  if (v.signal.aborted) return;
  v.subtitle(tail);
  const ratings = d.ratings as Rating[];
  const rcols: Col<any>[] = [
    { key: "agency_name", label: t("Agência", "Agency") },
    { key: "issuer", label: t("Emissor", "Issuer") },
    { key: "term", label: t("Prazo", "Term"), fmt: term },
    { key: "currency", label: t("Moeda", "Currency"), fmt: curr },
    { key: "value", label: "Rating" },
    { key: "status", label: t("Situação", "Status"), fmt: (x) => x ?? "—" },
    { key: "date", label: t("Última ação", "Last action"), fmt: (x) => (x ? date(x) : "—") },
    { key: "notch", label: t("Degrau", "Notch"), num: true, fmt: (x) => n(x, 0), headTitle: t("21 = AAA … 0 = D", "21 = AAA … 0 = D") },
  ];
  const actions = d.actions as Action[];
  fill(main, el("div", { class: "alt-root" },
    el("div", { class: "cap" }, t("Ratings vigentes (ESMA)", "Current ratings (ESMA)")), table(ratings, rcols),
    el("div", { class: "cap" }, t("Ações desde 07/2015", "Actions since 07/2015")), table(actions, actionCols(!/^[A-Z]{2}$/.test(tail))),
    note(t("Plataforma Europeia de Ratings (ESMA): ações das agências registradas na UE, desde julho de 2015. Os documentos listados são os nomes dos comunicados arquivados na ESMA.",
      "European Rating Platform (ESMA): actions of the agencies registered in the EU, since July 2015. The documents listed are the names of the press releases filed with ESMA.")),
    source(d)));
  v.setExport(() => tableExport(`ratings_${tail}`, actions, actionCols(true)));
  v.status({ source: tr(["ESMA", "ESMA"]), ...sourceBadge("CRPR", d.ingested_at, 1440, !!d.stale) });
}
