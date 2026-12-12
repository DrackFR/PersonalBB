// COMP: comparable-companies table on brapi Pro fundamentals (multiples, margins, peer median/mean).
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, pct, reco, recoText, signClass, t } from "../format";
import type { View } from "../types";
import { refreshAfter } from "../refresh";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, toast, type Col } from "../ui";
import { load as loadPref, save as savePref } from "../state";
import type { MenuItem } from "../menus";
import { pickField } from "../screen";
import { withBar } from "./actbar";
import { fsConfigured, fsForward, fsNotice, type FsForward } from "./factsetkit";
import "./factset.css";

interface Metric { key: string; pt: string; en: string; kind: "multiple" | "pct" | "money" | "price" | "count" | "ratio" | "text"; third_party: boolean; optional?: boolean }

const fmtBy = (kind: Metric["kind"]) => (x: any) => {
  if (x === null || x === undefined) return null;
  switch (kind) {
    case "multiple": return `${num(x, 2)}x`;
    case "pct": return pct(x);
    case "money": return big(x);
    case "price": return num(x, 2);
    case "count": return num(x, 0);
    case "ratio": return num(x, 2);
    default: return recoText(String(x));
  }
};

const isB3 = (s: string) => /^[A-Z0-9]{4}[0-9]{1,2}[A-Z]?$/.test(s);
/** A peer typed as a tail: a B3 ticker, or any id with a market suffix (AAPL.US, SAP.DE, 7203.T). */
const isTicker = (s: string) => isB3(s) || /^[A-Z0-9][A-Z0-9-]{0,9}\.[A-Z]{1,4}$/.test(s);
type Basis = "PRO" | "TV" | "FIL";
const BASES: [Basis, string, string][] = [["PRO", "brapi Pro", "brapi Pro"], ["TV", "TradingView (12 meses)", "TradingView (TTM)"], ["FIL", "Balanços CVM/SEC", "CVM/SEC filings"]];
const HIDDEN = "pbb.comp.hidden";
/** Optional columns (brapi v2 statistics / financial-data: beta, debt/equity, current ratio, PEG, growth) the user
 *  turned on; they start hidden. */
const OPTIONAL_ON = "pbb.comp.optional";
/** The column is off: a regular one the user hid, or an optional one not turned on. */
const isOff = (m: Metric) => (m.optional ? !loadPref<string[]>(OPTIONAL_ON, []).includes(m.key) : loadPref<string[]>(HIDDEN, []).includes(m.key));
function toggleColumn(m: Metric) {
  const key = m.optional ? OPTIONAL_ON : HIDDEN;
  const set = new Set(loadPref<string[]>(key, []));
  if (set.has(m.key)) set.delete(m.key); else set.add(m.key);
  savePref(key, [...set]);
}

register({
  name: "COMP",
  title: ["Comparáveis (múltiplos)", "Comparable companies"],
  needsSecurity: true,
  aliases: ["RV"],
  tails: ["PRO", "TV", "FIL", "GLOBAL", "SETOR", "USD", "ATV"],
  usage: "COMP <ticker> [par par …] [n] [PRO|TV|FIL] [GLOBAL] [SETOR] [USD] [ATV]",
  examples: ["PETR4 COMP", "AAPL.US COMP", "VALE3 COMP FIL"],
  help: [
    "Comparáveis de qualquer empresa listada. Fonte: brapi Pro (B3, com BRAPI_TOKEN), TradingView (sem chave, qualquer bolsa) ou balanços CVM/SEC recalculados aqui (B3 e EUA); sem token a tela usa o TradingView. Pares editáveis na própria tela (× remove, campo adiciona); colunas, moeda (local ou US$), setor ou indústria e mercado ou mundo nos campos do topo. Com a brapi, 'Grupo → Mesma atividade' (ATV) usa como pares os emissores com receita na principal atividade da empresa (fontes de receita da brapi v2, SEGM), e 'Colunas' traz também beta, dívida/PL, liquidez corrente, PEG e crescimento de receita e lucro (brapi v2, desligadas de início). Com a brapi: preço, valor de mercado, EV, P/L, P/VP, EV/EBITDA, EV/Receita, dividend yield, ROE, ROIC, margens bruta/EBITDA/líquida e dívida líquida/EBITDA. Sem pares informados, usa empresas do mesmo setor da lista brapi, ordenadas pela proximidade do valor de mercado (uma classe de ação por empresa; um número na linha define quantos pares). Valores fornecidos pela brapi são usados como estão; quando a brapi traz os insumos mas não o índice, ele é calculado aqui e aparece em itálico (passe o mouse para ver). ROIC (NOPAT anual ÷ PL + dívida líquida) e dívida líquida/EBITDA são sempre calculados. Múltiplos negativos (ex.: P/L com prejuízo) ficam em branco, assim como dados ausentes — nunca zero. Mediana e média consideram só os pares; prêmio/desconto = alvo ÷ mediana − 1. Preço-alvo, recomendação e nº de analistas são consenso de terceiros repassado pela brapi, não estimativas próprias.",
    "Comparables of any listed company. Source: brapi Pro (B3, with BRAPI_TOKEN), TradingView (no key, any exchange) or CVM/SEC filings recomputed here (B3 and US); without a token the screen uses TradingView. Peers are edited on the screen (× removes, the field adds); columns, currency (local or US$), sector or industry and market or world in the fields at the top. With brapi, 'Group → Same activity' (ATV) takes as peers the issuers with revenue in the company's main activity (brapi v2 revenue sources, SEGM), and 'Columns' also offers beta, debt/equity, current ratio, PEG and revenue and earnings growth (brapi v2, off at first). With brapi: price, market cap, EV, P/E, P/B, EV/EBITDA, EV/Revenue, dividend yield, ROE, ROIC, gross/EBITDA/net margins and net debt/EBITDA. Without explicit peers it takes same-sector companies from brapi's asset list ranked by market-cap closeness (one share class per company; a number on the line sets how many peers). Values brapi provides are used as-is; when brapi has the inputs but not the ratio it is computed here and shown in italics (hover for details). ROIC (annual NOPAT ÷ equity + net debt) and net debt/EBITDA are always computed. Negative multiples (e.g. P/E with a loss) are blank, like missing data — never zero. Median and mean cover peers only; premium/discount = target ÷ median − 1. Target price, recommendation and analyst count are third-party consensus passed through by brapi, not in-house estimates.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const tails = v.ctx.tails;
    const peers = tails.filter(isTicker).filter((p) => p !== sec);
    const nTail = tails.find((x) => /^\d{1,2}$/.test(x));
    const b3 = isB3(sec);
    const asked = (["PRO", "TV", "FIL"] as Basis[]).find((b) => tails.includes(b));
    const basis: Basis = asked ?? (b3 ? "PRO" : "TV");
    const set = (drop: (x: string) => boolean, ...add: string[]) => v.retail([...tails.filter((x) => !drop(x)), ...add]);
    const word = (w: string) => set((x) => x === w, ...(tails.includes(w) ? [] : [w]));
    const setPeers = (list: string[]) => v.retail([...list, ...tails.filter((x) => !isTicker(x))]);
    let shown: string[] = [];
    let cur: any = null, curFwd: [Map<string, FsForward> | undefined, string | undefined] = [undefined, undefined];
    const draw = () => cur && renderComps(v, cur, ...curFwd);

    const bar = (d: any | null) => {
      const pro = d ? !d.basis : basis === "PRO";
      const used: Basis = pro ? "PRO" : d?.basis === "filings" || (!d && basis === "FIL") ? "FIL" : "TV";
      const add = el("input", { class: "field sm", placeholder: t("+ par (ex.: PRIO3, XOM.US)", "+ peer (e.g. PRIO3, XOM.US)"), style: { width: "150px" }, "aria-label": t("Adicionar par", "Add a peer") }) as HTMLInputElement;
      add.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        e.preventDefault();
        let id = add.value.trim().toUpperCase().replace(/\s+/g, ".");
        if (id && !isB3(id) && !id.includes(".")) id = `${id}.US`;
        if (!isTicker(id)) return toast(t("Ticker inválido: use PRIO3, XOM.US, SAP.DE…", "Invalid ticker: use PRIO3, XOM.US, SAP.DE…"));
        if (shown.includes(id) || id === sec) return toast(t(`${id} já está na tabela`, `${id} is already in the table`));
        setPeers([...shown, id]);
      });
      const chips = el("div", { class: "chips comp-chips" }, el("span", { class: "cap" }, t("Pares", "Peers")),
        ...shown.map((p) => el("span", { class: "chip on" }, el("span", { role: "button", title: t("Descrição (DESC)", "Description (DESC)"), onclick: () => v.run(`${p} DESC`) }, p), " ",
          el("button", { type: "button", class: "ibtn sm", title: t(`Remover ${p}`, `Remove ${p}`), "aria-label": t(`Remover ${p}`, `Remove ${p}`), disabled: shown.length < 2,
                         onclick: () => setPeers(shown.filter((x) => x !== p)) }, "×"))),
        add,
        peers.length ? el("button", { type: "button", class: "btn sm ghost", title: t("Voltar aos pares do setor", "Back to the sector's peers"), onclick: () => setPeers([]) }, t("Automático", "Automatic")) : null);
      const columns = (): MenuItem[] => ((cur?.metrics ?? []) as Metric[]).map((m, i, all) => ({ label: t(m.pt, m.en), checked: !isOff(m),
        ...(m.optional && !all[i - 1]?.optional ? { head: t("brapi v2 (opcionais)", "brapi v2 (optional)"), sep: true } : {}),
        run: () => { toggleColumn(m); draw(); } }));
      const src = pickField(t(...(BASES.find(([k]) => k === used)!.slice(1) as [string, string])), () => BASES.map(([k, pt, en]) => ({ label: t(pt, en), checked: k === used,
        disabled: (k === "PRO" && !b3) || (k === "FIL" && !b3 && !sec.endsWith(".US")), run: () => set((x) => ["PRO", "TV", "FIL"].includes(x), k) })));
      const count = pickField(nTail ?? "8", () => ["5", "8", "10", "15", "20"].map((n) => ({ label: n, checked: n === (nTail ?? "8"), disabled: peers.length > 0, run: () => set((x) => /^\d{1,2}$/.test(x), n) })));
      const byAct = tails.includes("ATV");
      const group = pickField(byAct ? t("Mesma atividade", "Same activity") : t("Setor (brapi)", "Sector (brapi)"), () => [
        { label: t("Setor (lista da brapi)", "Sector (brapi list)"), checked: !byAct, disabled: peers.length > 0, run: () => byAct && word("ATV") },
        { label: t("Mesma atividade (fontes de receita, SEGM)", "Same activity (revenue sources, SEGM)"), checked: byAct, disabled: peers.length > 0,
          run: () => { if (!byAct) word("ATV"); } }]);
      const row = el("div", { class: "fa-line", style: { flexWrap: "wrap" } }, el("label", { class: "fa-lbl" }, t("Fonte", "Source")), src, el("label", { class: "fa-lbl" }, t("Pares", "Peers")), count,
        ...(used === "PRO" ? [el("label", { class: "fa-lbl" }, t("Grupo", "Group")), group] : [
          el("label", { class: "fa-lbl" }, t("Grupo", "Group")), pickField(tails.includes("SETOR") ? t("Setor", "Sector") : t("Indústria", "Industry"), () => [
            { label: t("Indústria", "Industry"), checked: !tails.includes("SETOR"), run: () => tails.includes("SETOR") && word("SETOR") },
            { label: t("Setor", "Sector"), checked: tails.includes("SETOR"), run: () => { if (!tails.includes("SETOR")) word("SETOR"); } }]),
          el("label", { class: "fa-lbl" }, t("Mercado", "Market")), pickField(tails.includes("GLOBAL") ? t("Mundo", "World") : t("O mesmo", "Same"), () => [
            { label: t("O mesmo mercado", "Same market"), checked: !tails.includes("GLOBAL"), run: () => tails.includes("GLOBAL") && word("GLOBAL") },
            { label: t("Mundo (19 mercados)", "World (19 markets)"), checked: tails.includes("GLOBAL"), run: () => { if (!tails.includes("GLOBAL")) word("GLOBAL"); } }]),
          el("label", { class: "fa-lbl" }, t("Moeda", "Cur")), pickField(tails.includes("USD") ? "USD" : t("Local", "Local"), () => [
            { label: t("Moeda da listagem", "Listing currency"), checked: !tails.includes("USD"), run: () => tails.includes("USD") && word("USD") },
            { label: t("US$ (valor de mercado e EV)", "US$ (market cap and EV)"), checked: tails.includes("USD"), run: () => { if (!tails.includes("USD")) word("USD"); } }])]),
        el("label", { class: "fa-lbl" }, t("Colunas", "Columns")), pickField(t("Escolher", "Choose"), columns));
      v.tool.replaceChildren(withBar(v, { sec, title: t("Comparáveis", "Comparable Companies"), refresh: () => void load(true),
        fns: [["FIN", t("Análise financeira", "Financial analysis")], ["DCF", t("Fluxo de caixa descontado", "Discounted cash flow")], ["WACC", "WACC"], ["DESC", t("Descrição", "Description")],
          ...(/^[A-Z]{4}11$/.test(sec) ? [["REITP", t("Perfil FII e pares da classe", "FII profile and class peers")] as [string, string]] : [])] },
        el("div", { class: "fa-stack" }, row, chips)));
    };

    const free = (b: Basis) => api(`/api/compfree/${encodeURIComponent(sec)}?${qs({ peers: peers.join(","), n: nTail, basis: b === "FIL" ? "filings" : "tv",
      by: tails.includes("SETOR") ? "sector" : undefined, scope: tails.includes("GLOBAL") ? "global" : undefined, ccy: tails.includes("USD") ? "USD" : undefined })}`, { signal: v.signal, timeoutMs: 60_000 });
    const load = async (refresh = false) => {
      loading(v, basis === "PRO" ? "brapi Pro" : basis === "FIL" ? "CVM / SEC" : "TradingView");
      try {
        let d: any;
        const foreign = peers.some((p) => !isB3(p));
        if (basis === "PRO" && b3 && !foreign) {
          try {
            d = await api(`/api/comps/${sec}?${qs({ peers: peers.join(","), n: nTail, refresh: refresh ? 1 : undefined,
              peers_by: tails.includes("ATV") && !peers.length ? "activity" : undefined })}`, { signal: v.signal, timeoutMs: tails.includes("ATV") ? 60_000 : undefined });
          } catch (e) {
            if ((e as any)?.name === "AbortError" || asked === "PRO") throw e;
            d = await free("TV");  // no token, or brapi could not answer: the keyless source, and why
            d.errors = [...(d.errors ?? []), t(`brapi Pro indisponível: ${(e as Error).message}`, `brapi Pro unavailable: ${(e as Error).message}`)];
          }
        } else d = await free(basis === "PRO" ? "TV" : basis);
        cur = d;
        curFwd = [undefined, undefined];
        shown = (d.peers ?? []).map((r: any) => r.ticker);
        bar(d);
        draw();
        // Filings that did not finish in the request's time keep loading in the worker: ask once more.
        if (d.pending?.length) {
          refreshAfter(v.every, 6000, () => load());
        }
        // FactSet consensus (when a key is saved): forward multiples merged in the browser, display only.
        if (d.rows?.length && !d.fixture && !d.basis && await fsConfigured()) {
          try {
            const f = await fsForward(d.rows.map((r: any) => r.ticker), v.signal);
            curFwd = [new Map(f.items.map((x) => [x.ticker, x])), undefined];
          } catch (e) {
            if ((e as any)?.name !== "AbortError") curFwd = [undefined, String((e as Error).message)];
          }
          draw();
        }
      } catch (e) {
        bar(null);
        showError(v, e);
      }
    };
    bar(null);
    await load();
  },
});

// FactSet forward multiples: key, labels, from (row, FY1/FY2 consensus) — price/EV from brapi, estimates from FactSet.
const FWD: [key: string, pt: string, en: string, kind: "multiple" | "pct", calc: (r: any, f: FsForward) => number | null][] = [
  ["fs_pe1", "P/L FY1ᶠ", "P/E FY1ᶠ", "multiple", (r, f) => pos(r.price, f.fy1?.eps_diluted)],
  ["fs_pe2", "P/L FY2ᶠ", "P/E FY2ᶠ", "multiple", (r, f) => pos(r.price, f.fy2?.eps_diluted)],
  ["fs_ev_ebitda1", "EV/EBITDA FY1ᶠ", "EV/EBITDA FY1ᶠ", "multiple", (r, f) => pos(r.ev, f.fy1?.ebitda)],
  ["fs_ev_rev1", "EV/Receita FY1ᶠ", "EV/Revenue FY1ᶠ", "multiple", (r, f) => pos(r.ev, f.fy1?.revenue)],
  ["fs_dy1", "DY FY1ᶠ", "DY FY1ᶠ", "pct", (r, f) => (f.fy1?.dividend_per_share != null && r.price > 0 ? f.fy1.dividend_per_share / r.price : null)],
  ["fs_eps_g", "Cresc. LPA FY2/FY1ᶠ", "EPS growth FY2/FY1ᶠ", "pct",
    (_, f) => (f.fy1?.eps_diluted && f.fy1.eps_diluted > 0 && f.fy2?.eps_diluted != null ? f.fy2.eps_diluted / f.fy1.eps_diluted - 1 : null)],
];
/** a / b when both exist and the multiple is meaningful (positive denominator), else null — never 0. */
function pos(a: number | null | undefined, b: number | null | undefined): number | null {
  return a != null && b != null && b > 0 && a > 0 ? a / b : null;
}
const median = (xs: number[]) => {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b), m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

function renderComps(v: View, d: any, fwd?: Map<string, FsForward>, fwdError?: string) {
  if (!d.rows?.length) return emptyState(v, "Sem dados para comparar", "No data to compare");
  const metrics: Metric[] = d.metrics.filter((m: Metric) => !isOff(m));
  const label = (m: Metric) => t(m.pt, m.en);
  const basisTitle = (r: any, k: string) =>
    r.basis?.[k] === "tv" ? t("Publicado pelo TradingView (12 meses)", "Published by TradingView (TTM)")
      : r.basis?.[k] === "filings" ? t(`Calculado aqui do último exercício arquivado (${r.filings_source ?? ""} ${r.statement_date ?? ""})`, `Computed here from the last filed fiscal year (${r.filings_source ?? ""} ${r.statement_date ?? ""})`)
      : r.basis?.[k] === "computed" ? (d.basis ? t("Calculado aqui a partir de campos do TradingView", "Computed here from TradingView fields") : t("Calculado internamente a partir de campos da brapi", "Computed in-house from brapi fields"))
      : r.basis?.[k] === "provided" ? t("Fornecido pela brapi", "Provided by brapi")
      : r.basis?.[k] === "yahoo" ? t("Consenso do Yahoo Finance (a brapi não tinha)", "Yahoo Finance consensus (brapi had none)") : undefined;
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined },
    { key: "name", label: t("Empresa", "Company") },
    ...(d.basis ? [{ key: "currency", label: t("Moeda", "Cur") }] as Col<any>[] : []),
    ...metrics.map((m): Col<any> => ({
      key: m.key, label: m.third_party ? `${label(m)} ³` : label(m), num: m.kind !== "text", fmt: fmtBy(m.kind),
      cls: (x, r) => [m.key === "recommendation" ? reco(x)?.cls ?? "" : "", r.basis?.[m.key] === "computed" ? "comp-calc" : "", m.third_party ? "comp-3p" : ""].join(" "),
      title: (r) => [basisTitle(r, m.key), m.kind === "price" || m.kind === "money" ? r.currency && d.currency !== "USD" ? r.currency : "" : "", m.third_party ? t("Dado de terceiros (consenso via brapi ou Yahoo)", "Third-party data (consensus via brapi or Yahoo)") : ""]
        .filter(Boolean).join(" · ") || undefined,
    })),
  ];
  const rows = d.rows;

  // FactSet forward columns: shown rows are copies (d.rows and the export stay FactSet-free).
  const fsErrors: string[] = [];
  let shownRows = rows;
  let shownCols = cols;
  const fsMed: Record<string, number | null> = {}, fsMean: Record<string, number | null> = {}, fsPrem: Record<string, number | null> = {};
  if (fwd) {
    shownRows = rows.map((r: any) => {
      const f = fwd.get(r.ticker);
      if (!f || f.error) { if (f?.error) fsErrors.push(`${r.ticker}: ${f.error}`); return r; }
      if (f.currency && f.currency !== "BRL") { fsErrors.push(`${r.ticker}: FactSet em ${f.currency}, preço em BRL — omitido`); return r; }
      const extra: Record<string, any> = { _fy1: f.fy1?.label, _fy2: f.fy2?.label };
      for (const [k, , , , calc] of FWD) extra[k] = calc(r, f);
      return { ...r, ...extra };
    });
    const peersShown = shownRows.filter((r: any) => r.role === "peer");
    const target = shownRows.find((r: any) => r.role === "target");
    for (const [k] of FWD) {
      const xs = peersShown.map((r: any) => r[k]).filter((x: any) => x != null) as number[];
      fsMed[k] = median(xs);
      fsMean[k] = xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null;
      // A premium on a growth rate is not meaningful (signs flip): only multiples and yield get one.
      fsPrem[k] = k !== "fs_eps_g" && target?.[k] != null && fsMed[k] != null && fsMed[k]! > 0 ? target[k] / fsMed[k]! - 1 : null;
    }
    shownCols = [...cols, ...FWD.map(([k, pt, en, kind]): Col<any> => ({
      key: k, label: t(pt, en), num: true, fmt: fmtBy(kind), cls: () => "fs-fwd",
      title: (r) => r._fy1 ? t(`Consenso FactSet: FY1 = ${r._fy1}${r._fy2 ? `, FY2 = ${r._fy2}` : ""}; preço/EV da brapi`,
                               `FactSet consensus: FY1 = ${r._fy1}${r._fy2 ? `, FY2 = ${r._fy2}` : ""}; price/EV from brapi`) : undefined,
    }))];
  }

  // Peer aggregates and the target's premium/discount, under the same columns (not sortable).
  const aggCols: Col<any>[] = shownCols.map((c) => ({ ...c, cls: undefined, title: undefined }));
  const premCols: Col<any>[] = aggCols.map((c) => c.key === "ticker" || c.key === "name" || c.key === "currency" ? c
    : { ...c, fmt: (x: any) => (x == null ? null : (x > 0 ? "+" : "") + pct(x)), cls: (x: any) => signClass(x) });
  const med = { ticker: t("Mediana", "Median"), name: t(`pares (n=${d.peers.length})`, `peers (n=${d.peers.length})`), ...d.median };
  const mean = { ticker: t("Média", "Mean"), name: t("pares", "peers"), ...d.mean };
  const prem = { ticker: t("Prêmio", "Premium"), name: t(`${d.ticker} vs mediana`, `${d.ticker} vs median`), ...d.premium_vs_median };
  // Peer aggregates sit in the same table (footer rows): same columns and width, never sorted with the peers.
  const grid = table(shownRows, shownCols, { sortable: true, rowClass: (r) => (r.role === "target" ? "sel" : ""),
                                   footer: [{ rows: [{ ...med, ...fsMed }, { ...mean, ...fsMean }], cols: aggCols, rowClass: () => "comp-agg" },
                                            { rows: [{ ...prem, ...fsPrem }], cols: premCols, rowClass: () => "comp-agg" }] });

  const sel = d.selection ?? {};
  const notes = d.rows.flatMap((r: any) => (r.notes ?? []).map((n: string) => `${r.ticker}: ${n}`));
  fill(v.body,
    el("div", { class: "chips comp-chips" },
      el("span", { class: "covchip" }, sel.method === "sector"
        ? t(`Pares por ${sel.level === "industry" ? "indústria" : "setor"}: ${sel.sector} · ${d.peers.length}/${sel.candidates} por proximidade de valor de mercado`,
            `${sel.level === "industry" ? "Industry" : "Sector"} peers: ${sel.sector} · ${d.peers.length}/${sel.candidates} by market-cap closeness`)
        : sel.method === "activity"
        ? el("span", { role: "button", title: t(`Atividade ${sel.activity} (${pct(sel.activity_share ?? null)} da receita de ${sel.activity_year ?? "—"}; brapi v2) — abrir em SEGM`,
                                               `Activity ${sel.activity} (${pct(sel.activity_share ?? null)} of ${sel.activity_year ?? "—"} revenue; brapi v2) — open in SEGM`),
                       onclick: () => v.run(`SEGM ATV ${sel.activity}`) },
            t(`Pares da mesma atividade: ${sel.activity_label ?? sel.activity} · ${d.peers.length}/${sel.candidates} listados na B3 (de ${sel.issuers} emissores)`,
              `Same-activity peers: ${sel.activity_label ?? sel.activity} · ${d.peers.length}/${sel.candidates} listed on B3 (of ${sel.issuers} issuers)`))
        : t(`Pares informados: ${d.peers.length}`, `Explicit peers: ${d.peers.length}`)),
      sel.activity_error ? el("span", { class: "covchip err-chip", title: sel.activity_error }, t("Atividade indisponível: pares do setor", "Activity unavailable: sector peers")) : null,
      d.missing?.length ? el("span", { class: "covchip", title: t("Sem dados na fonte", "No data from the source") },
        `${t("Sem dados", "No data")}: ${d.missing.join(", ")}`) : null,
      el("span", { class: "covchip comp-calc" }, t("itálico = calculado", "italic = computed")),
      el("span", { class: "covchip" }, d.basis ? t("³ = terceiros (consenso via TradingView)", "³ = third-party (consensus via TradingView)") : t("³ = terceiros (consenso via brapi)", "³ = third-party (consensus via brapi)")),
      d.pending?.length ? el("span", { class: "covchip" }, `${t("Carregando balanços", "Loading filings")}: ${d.pending.join(", ")}`) : null,
      ...(d.notes ?? []).map((n: string) => { const [pt, en] = n.split(" / "); return el("span", { class: "covchip" }, t(pt, en ?? pt)); }),
      notes.length ? el("span", { class: "covchip", title: notes.join("\n") }, `${notes.length} ${t("avisos", "warnings")}`) : null,
      fwd ? el("span", { class: "covchip fs-cons", title: t("P/L e EV/EBITDA sobre o consenso FactSet do próximo exercício (FY1) e do seguinte (FY2). Fora da exportação.",
                                                          "P/E and EV/EBITDA on FactSet consensus for the next fiscal year (FY1) and the one after (FY2). Not exported.") },
        `ᶠ = ${fsNotice()}`) : null,
      fsErrors.length ? el("span", { class: "covchip", title: fsErrors.join("\n") }, `FactSet: ${fsErrors.length} ${t("sem dados", "without data")}`) : null,
      fwdError ? el("span", { class: "covchip err-chip" }, fwdError) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip err-chip" }, e))),
    d.fixture ? el("div", { class: "note" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
    grid);

  v.subtitle(d.target?.name ?? d.ticker);
  v.setExport(() => {
    const main = tableExport(`${d.ticker}_comps`, rows, cols);
    const extra = tableExport("", [med, mean, prem], aggCols);
    return { ...main, rows: [...main.rows, ...extra.rows] };
  });
  v.status({ source: d.source, ingested: d.ingested_at,
             base: d.basis === "filings" ? t("último exercício arquivado; preço do TradingView; mediana só dos pares", "last filed fiscal year; TradingView price; median of peers only")
             : t("múltiplos LTM/último exercício; mediana só dos pares", "LTM/latest-FY multiples; median of peers only"),
             ...sourceBadge(d.source, d.ingested_at, d.basis ? 30 : 60 * 12, d.stale) });
}
