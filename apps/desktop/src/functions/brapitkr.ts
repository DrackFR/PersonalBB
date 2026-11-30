// TKRS: brapi v2 tickers — resolve old codes to the current ones, rename history and per-ticker data coverage, for
// typed tickers or the LEDGER portfolio ("Carteira"). Also the helpers DESC (Issue Info page) and EXPO use: the
// ticker box (renames + coverage of one security) and the portfolio notice (held codes renamed, unknown or not
// covered by brapi). Notices only: nothing here writes to the LEDGER.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

const B3 = /^[A-Z]{4}\d{1,2}[A-Z]?$/;
const AVAIL: [string, string, string][] = [
  ["quote", "cotação", "quote"], ["historical", "histórico", "history"], ["stockDividends", "proventos", "dividends"],
  ["fiiDividends", "rendimentos FII", "FII income"], ["profile", "perfil", "profile"], ["statistics", "múltiplos", "statistics"],
  ["financialStatements", "demonstrações", "statements"], ["fiiIndicators", "indicadores FII", "FII indicators"],
  ["fiiReports", "informes FII", "FII reports"], ["fundReports", "informes do fundo", "fund reports"],
];
const STATUS: Record<string, [string, string, string]> = {
  ok: ["ok", "ok", "fresh"], available: ["disponível", "available", "fresh"], active: ["ativo", "active", "fresh"],
  renamed: ["renomeado", "renamed", "manual"], unknown: ["desconhecido", "unknown", "error"],
  uncovered: ["sem dados brapi", "no brapi data", "stale"], unchecked: ["não verificado", "not checked", "stale"],
  wrong_endpoint: ["opção", "option", "manual"],
};

export const isB3 = (sec: string) => B3.test(sec);

/** Which source answered (small tag) and, after a fallback, why brapi did not (tooltip). */
export function sourceTag(d: { source_used?: string; brapi_error?: string; brapi_api?: string; brapi_v2_error?: string; stale?: boolean }): HTMLElement {
  const fb = d.source_used === "fallback" || d.brapi_api === "v1";
  const why = d.brapi_error ?? d.brapi_v2_error;
  const label = d.brapi_api ? `brapi ${d.brapi_api}` : fb ? t("fonte original", "original source") : "brapi v2";
  return el("span", { class: `badge ${d.stale ? "stale" : fb ? "manual" : "info"}`,
                      title: why ? `${t("brapi v2 não respondeu", "brapi v2 did not answer")}: ${why}` : t("respondido pela brapi v2", "answered by brapi v2") }, label);
}

const statusBadge = (s: string) => {
  const [pt, en, cls] = STATUS[s] ?? [s, s, "info"];
  return el("span", { class: `badge ${cls}` }, t(pt, en));
};

const availText = (a: Record<string, boolean> | undefined) =>
  AVAIL.filter(([k]) => a?.[k]).map(([, pt, en]) => t(pt, en)).join(", ") || "—";

/** DESC Issue Info: the renames and data coverage of one B3 code (filled after the page draws). */
export function tickerBox(v: View, sec: string): HTMLElement {
  const body = el("div", {}, el("div", { class: "scr-kv" }, el("span", { class: "scr-grey" }, t("Consultando a brapi…", "Asking brapi…"))));
  const host = el("section", { class: "scr-box" }, el("div", { class: "sect" }, t("Ticker na brapi (renomes e cobertura)", "Ticker at brapi (renames and coverage)")), body);
  if (!isB3(sec)) { host.hidden = true; return host; }
  Promise.all([
    api<any>(`/api/brapi/tickers/coverage?${qs({ symbols: sec })}`, { signal: v.signal }).catch((e) => ({ error: String(e?.message ?? e) })),
    api<any>(`/api/brapi/tickers/renames?${qs({ symbols: sec })}`, { signal: v.signal }).catch((e) => ({ error: String(e?.message ?? e) })),
  ]).then(([cov, ren]) => {
    const c = cov.items?.[0];
    const kv = (k: string, val: string | HTMLElement | null) => el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, k), el("span", { class: "scr-v" }, val ?? "—"));
    const rows: HTMLElement[] = [];
    if (c) {
      rows.push(kv(t("Situação", "Status"), statusBadge(c.status)));
      if (c.changed) rows.push(kv(t("Ticker atual", "Current ticker"), c.current));
      rows.push(kv(t("Tipo", "Type"), [c.asset_type, c.sub_type].filter(Boolean).join(" / ") || null));
      rows.push(kv(t("Dados na brapi", "Data at brapi"), availText(c.available)));
    } else if (cov.error) rows.push(kv(t("Cobertura", "Coverage"), cov.error));
    for (const r of ren.items ?? []) {
      rows.push(kv(t("Renome", "Rename"), `${r.old} → ${r.new}${r.current && r.current !== r.new ? ` (${t("hoje", "now")} ${r.current})` : ""} · ${date(r.effective_date)}`
        + (r.conversion_ratio != null ? ` · ${t("conversão", "conversion")} ${num(r.conversion_ratio, 4)}` : "")));
    }
    if (!(ren.items ?? []).length && !ren.error) rows.push(kv(t("Renomes", "Renames"), t("nenhum conhecido", "none known")));
    body.replaceChildren(...rows, el("div", { class: "scr-kv" }, sourceTag(cov)));
  });
  return host;
}

/** EXPO / portfolio: a non-destructive notice when held B3 codes were renamed, are unknown or lack brapi data. */
export function portfolioTickerNotice(v: View): HTMLElement {
  const host = el("div", { hidden: true });
  api<any>(`/api/brapi/tickers/check?${qs({ scope: "portfolio" })}`, { signal: v.signal }).then((d) => {
    const flagged = (d.items ?? []).filter((i: any) => i.notice);
    if (!flagged.length) return;
    host.replaceChildren(el("div", { class: "note warn" },
      el("div", {}, el("b", {}, t("Tickers da carteira", "Portfolio tickers")), " — ",
        t("aviso apenas; o LEDGER não foi alterado.", "notice only; the LEDGER was not changed."), " ",
        el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run("TKRS CARTEIRA"); } }, t("Ver em TKRS", "Open TKRS"))),
      ...flagged.slice(0, 6).map((i: any) => el("div", {}, t(i.notice.pt, i.notice.en))),
      flagged.length > 6 ? el("div", {}, t(`… e mais ${flagged.length - 6}`, `… and ${flagged.length - 6} more`)) : null));
    host.hidden = false;
  }).catch(() => { /* the check is a convenience: EXPO works without it */ });
  return host;
}

register({
  name: "TKRS",
  title: ["Tickers brapi: resolução, renomes e cobertura", "brapi tickers: resolution, renames and coverage"],
  tails: ["CARTEIRA"],
  usage: "TKRS [TICKER …] | TKRS CARTEIRA",
  help: [
    "Resolve códigos antigos para o ticker atual (VVAR3 → BHIA3), lista os renomes e conversões conhecidos e mostra quais dados a brapi tem de cada ativo (cotação, histórico, proventos, demonstrações, dados de FII). CARTEIRA verifica as posições abertas do LEDGER: avisa quando um código mudou, é desconhecido ou não tem dados na brapi — sem alterar nenhum lançamento. Fonte: brapi v2 (/tickers/resolve, /renames, /coverage; públicos, sem token).",
    "Resolves old codes to the current ticker (VVAR3 → BHIA3), lists the known renames and conversions and shows which data brapi has for each security (quote, history, dividends, statements, FII data). CARTEIRA checks the LEDGER's open positions: it flags a code that changed, is unknown or has no brapi data — without changing any entry. Source: brapi v2 (/tickers/resolve, /renames, /coverage; public, no token).",
  ],
  async render(v) {
    const tails = v.ctx.tails.filter(Boolean).map((x) => x.toUpperCase());
    const port = tails.includes("CARTEIRA") || tails.includes("PORT");
    const typed = tails.filter((x) => x !== "CARTEIRA" && x !== "PORT");
    if (!typed.length && v.ctx.security && isB3(v.ctx.security)) typed.push(v.ctx.security);
    const input = el("input", { class: "field", value: typed.join(" "), placeholder: t("tickers (ex.: VVAR3 BRFS3 PETR4)", "tickers (e.g. VVAR3 BRFS3 PETR4)"),
                                style: { width: "240px" } }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") v.retail(input.value.trim().toUpperCase().split(/[\s,]+/).filter(Boolean)); });
    v.tool.replaceChildren(input,
      el("div", { class: "seg sm", role: "group", "aria-label": t("Escopo", "Scope") },
        el("button", { type: "button", class: port ? "" : "on", "aria-pressed": String(!port), onclick: () => v.retail(typed) }, t("Tickers", "Tickers")),
        el("button", { type: "button", class: port ? "on" : "", "aria-pressed": String(port), onclick: () => v.retail(["CARTEIRA"]) }, t("Carteira", "Portfolio"))));
    if (!port && !typed.length) {
      fill(v.body, el("div", { class: "empty" }, t("Digite tickers ou escolha Carteira.", "Type tickers or choose Portfolio.")));
      return;
    }
    loading(v, "brapi v2");
    try {
      const d = await api<any>(`/api/brapi/tickers/check?${qs(port ? { scope: "portfolio" } : { tickers: typed.join(",") })}`, { signal: v.signal });
      const syms = (d.items ?? []).map((i: any) => i.ticker).slice(0, 20);
      const ren = syms.length ? await api<any>(`/api/brapi/tickers/renames?${qs({ symbols: syms.join(",") })}`, { signal: v.signal }).catch(() => null) : null;
      const cols: Col<any>[] = [
        { key: "ticker", label: t("Código", "Code"), fmt: (x) => el("a", { href: "#", class: "mn", onclick: (e: Event) => { e.preventDefault(); v.run(`${x} DESC`); } }, x) },
        { key: "status", label: t("Situação", "Status"), fmt: (x) => statusBadge(x) },
        { key: "current", label: t("Ticker atual", "Current ticker"), fmt: (x, r) => (x !== r.ticker ? el("a", { href: "#", class: "mn", onclick: (e: Event) => { e.preventDefault(); v.run(`${x} DESC`); } }, x) : x) },
        { key: "effective_date", label: t("Desde", "Since"), fmt: (x) => (x ? date(x) : "") },
        { key: "conversion_ratio", label: t("Conversão", "Conversion"), num: true, fmt: (x) => (x != null ? num(x, 4) : ""),
          headTitle: t("Ações novas por ação antiga (conversões); o histórico do código antigo continua separado", "New shares per old share (conversions); the old code keeps its own history") },
        { key: "sub_type", label: t("Tipo", "Type"), fmt: (x, r) => [r.asset_type, x].filter(Boolean).join(" / ") },
        { key: "available", label: t("Dados na brapi", "Data at brapi"), fmt: (x) => availText(x), raw: (r) => availText(r.available) },
        { key: "notice", label: t("Aviso", "Notice"), fmt: (x) => (x ? t(x.pt, x.en) : ""), raw: (r) => (r.notice ? t(r.notice.pt, r.notice.en) : "") },
      ];
      const s = d.summary ?? {};
      const notes: (string | HTMLElement)[] = [];
      if (d.note) notes.push(d.note);
      if (d.skipped?.length) notes.push(t(`Fora da B3 (não consultados): ${d.skipped.join(", ")}`, `Outside B3 (not looked up): ${d.skipped.join(", ")}`));
      if (d.errors?.length) notes.push(d.errors.join(" · "));
      if (port) notes.push(t("Aviso apenas: o LEDGER não é alterado. Para seguir um código novo, registre a troca no LEDGER.",
                             "Notice only: the LEDGER is not changed. To follow a new code, record the swap in the LEDGER."));
      const renCols: Col<any>[] = [
        { key: "old", label: t("Antigo", "Old") }, { key: "new", label: t("Novo", "New") }, { key: "current", label: t("Atual", "Current") },
        { key: "effective_date", label: t("Data efetiva", "Effective date"), fmt: (x) => date(x) },
        { key: "conversion_ratio", label: t("Conversão", "Conversion"), num: true, fmt: (x) => (x != null ? num(x, 4) : "") },
      ];
      fill(v.body,
        el("div", { class: "kpis sm" },
          ...[["n", "Códigos", "Codes"], ["ok", "OK", "OK"], ["renamed", "Renomeados", "Renamed"], ["unknown", "Desconhecidos", "Unknown"],
              ["uncovered", "Sem dados brapi", "No brapi data"]].map(([k, pt, en]) =>
            el("div", { class: "kpi" }, el("div", { class: "kpi-l" }, t(pt, en)), el("div", { class: "kpi-v" }, String(s[k] ?? 0))))),
        (d.items ?? []).length ? table(d.items, cols, { sortable: true }) : el("div", { class: "empty" }, t("Nada a verificar", "Nothing to check")),
        ren?.items?.length ? el("div", { class: "sect" }, t("Renomes e conversões conhecidos", "Known renames and conversions")) : null,
        ren?.items?.length ? table(ren.items, renCols, { sortable: true }) : null,
        ...notes.map((n) => el("div", { class: "note" }, n)),
        el("div", { class: "note info" }, sourceTag(d), " ", t("brapi v2 /tickers/resolve + /tickers/coverage + /tickers/renames", "brapi v2 /tickers/resolve + /tickers/coverage + /tickers/renames")));
      v.setExport(() => tableExport("tickers-brapi", d.items ?? [], cols));
      v.status({ source: "brapi v2", ingested: d.ingested_at, ...sourceBadge("brapi v2", d.ingested_at, 24 * 60, d.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});
