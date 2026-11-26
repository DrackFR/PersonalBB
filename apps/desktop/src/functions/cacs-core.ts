// CACS — company events merged from the answers of other functions (pure part): /api/ern/<t> (result dates, official or
// estimated, and past releases), /api/div/<t> (proceeds) and /api/events/<t> (splits, reverse splits, bonus shares).

export type Kind = "earn" | "meet" | "div" | "split" | "other";
export interface Event {
  date: string;
  kind: Kind;
  what: string;
  detail: string;
  status: "official" | "estimated" | "done";
  source: string;
  link?: string | null;
}

const MEET = new Set(["AGO", "AGE", "REUNIAO", "CALL"]);
const num = (x: number) => x.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");

/** Every dated event of the three answers (any may be null), newest date first. */
export function mergeEvents(ern: any | null, div: any | null, ev: any | null, t: (pt: string, en: string) => string): Event[] {
  const out: Event[] = [];
  const names = ern?.kind_names ?? {};
  for (const u of ern?.upcoming ?? []) {
    if (!u.date) continue;
    const official = u.status !== "estimado" && u.status !== "estimated";
    out.push({ date: u.date, kind: MEET.has(u.kind) ? "meet" : ["ITR", "DFP", "EARN"].includes(u.kind) ? "earn" : "other", what: `${names[u.kind] ?? u.kind ?? ""} ${u.period ?? ""}`.trim(),
               detail: u.basis ?? "", status: official ? "official" : "estimated", source: ern.market === "US" ? "Finnhub" : "CVM", link: u.link });
  }
  for (const h of ern?.history ?? []) {
    const d = h.release ?? h.filed ?? h.date;
    if (!d) continue;
    const r = typeof h.r1 === "number" ? ` · D+1 ${h.r1 > 0 ? "+" : ""}${(h.r1 * 100).toFixed(1)}%` : "";
    out.push({ date: d, kind: "earn", what: `${t("Resultado", "Results")} ${h.period ?? ""}`.trim(), detail: `${h.doc_title ?? h.kind ?? ""}${r}`, status: "done", source: ern.market === "US" ? "SEC" : "CVM", link: h.link });
  }
  for (const x of div?.items ?? []) {
    const ex = x.ex_date ?? x.date;
    const cash = `${x.label ?? ""} ${x.rate != null ? num(Number(x.rate)) : ""}`.trim();
    if (ex) out.push({ date: ex, kind: "div", what: t("Data-com / ex", "Cum / ex date"), detail: `${cash}${x.pay_date ? ` · ${t("pagamento", "payment")} ${x.pay_date}` : ""}`, status: "done", source: div.source ?? "brapi" });
    if (x.pay_date) out.push({ date: x.pay_date, kind: "div", what: t("Pagamento", "Payment"), detail: cash, status: "done", source: div.source ?? "brapi" });
  }
  for (const x of ev?.items ?? []) {
    if (x.date) out.push({ date: x.date, kind: "split", what: x.label ?? t("Evento em ações", "Stock event"), detail: [x.text, x.factor != null ? `× ${num(Number(x.factor))}` : ""].filter(Boolean).join(" "), status: "done", source: x.source ?? ev.source ?? "brapi" });
  }
  return out.sort((a, b) => b.date.localeCompare(a.date) || a.kind.localeCompare(b.kind));
}

/** Splits the list at today: what is ahead (nearest first) and what is past (newest first). */
export function splitAt(events: Event[], today: string): { ahead: Event[]; past: Event[] } {
  const ahead = events.filter((e) => e.date >= today).reverse();
  return { ahead: ahead.map((e) => (e.status === "done" ? { ...e, status: "official" } : e)), past: events.filter((e) => e.date < today && e.status !== "estimated").map((e) => ({ ...e, status: "done" })) };
}
