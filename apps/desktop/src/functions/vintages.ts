// VINT: revision history (vintages) of a macro series — "what was known, and when". FRED ids come from ALFRED
// (the St. Louis Fed's vintage archive); BCB SGS / Ipeadata / IMF WEO ids from the worker's local capture,
// since Brazil publishes no vintages. Chart of the series as of several dates + a revisions table.
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";

const DATE = /^@?(\d{4}-\d{2}-\d{2})$/;
const YEARS = ["5Y", "10Y", "20Y", "MAX"];
const WORDS = new Set([...YEARS, "TODAS", "ALL", "SEM1", "NOFIRST"]);
const MAX_PICKS = 6;
const PALETTE: [string, string][] = [["--g-c", "#4da6ff"], ["--g-b", "#3ecf4c"], ["--g-d", "#e05cff"], ["--g-e", "#ffd23d"], ["--g-f", "#3dd6d0"], ["--g-a", "#ff8a3d"]];
const color = (i: number) => cssVar(PALETTE[i % PALETTE.length][0]) || PALETTE[i % PALETTE.length][1];
const EXAMPLES = ["VINT FRED:GDPC1", "VINT FRED:PAYEMS", "VINT FRED:CPIAUCSL", "VINT SGS:24364", "VINT SGS:433"];

function ensureStyle() {
  if (document.getElementById("vint-style")) return;
  document.head.append(el("style", { id: "vint-style" },
    ".vint-wrap { position: absolute; inset: 0; display: flex; flex-direction: column; }" +
    ".vint-chart { position: relative; flex: 1; min-height: 170px; display: flex; }" +
    ".vint-chart > .chart-box { flex: 1; }" +
    ".vint-legend { position: absolute; top: 3px; left: 6px; z-index: 3; display: flex; flex-wrap: wrap; gap: 2px 12px; font-size: 11px; color: var(--text-primary); pointer-events: none; }" +
    ".vint-legend i { display: inline-block; width: 14px; height: 0; border-top: 2px solid; margin-right: 4px; vertical-align: middle; }" +
    ".vint-legend i.dash { border-top-style: dashed; }" +
    ".vint-picks { flex: none; display: flex; flex-wrap: wrap; gap: 3px; align-items: center; padding: 2px 6px; font-size: 11px; color: var(--label); }" +
    ".vint-picks .chip { padding: 0 5px; }" +
    ".vint-note { flex: none; margin: 1px 6px; font-size: 11px; color: var(--text-muted); }" +
    ".vint-note.warn { color: var(--stale); }" +
    ".vint-table { flex: none; max-height: 45%; overflow: auto; border-top: 1px solid var(--border); }" +
    ".vint-tool input[type=date] { width: 128px; }" +
    ".vint-tool input.vint-id { width: 150px; }" +
    ".vint-tool .chip i, .vint-picks .chip i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; }" +
    "table.grid td.vint-rel::after { content: ' •'; color: var(--accent); }" +
    ".vint-help p { margin: 4px 0; }" +
    ".vint-note .vint-i { color: var(--accent); cursor: help; }" +
    ".vint-wrap > .vint-note[title] { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: help; }"));
}

/** Series id from the tails: "FRED:GDPC1", or a bare code (digits → SGS:, letters → FRED:). */
function parseId(tails: string[]): string | undefined {
  const withColon = tails.find((x) => x.includes(":") && !DATE.test(x));
  if (withColon) return withColon;
  const bare = tails.find((x) => !WORDS.has(x) && !DATE.test(x) && /^[A-Z0-9_.]+$/.test(x));
  if (!bare) return undefined;
  return /^\d+$/.test(bare) ? `SGS:${bare}` : `FRED:${bare}`;
}

const isoMinusYears = (n: number) => {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return d.toISOString().slice(0, 10);
};
const fv = (x: number | null | undefined) => {
  if (x == null) return "—";
  const a = Math.abs(x);
  return num(x, a >= 10000 ? 0 : a >= 100 ? 1 : 2);
};
/** Signed change; `dec` = decimals the series itself carries (0 for payrolls, 2 for IPCA), so small
 *  revisions read +0,03 rather than +0,030 and whole-number series get no decimals. */
const fd = (x: number | null | undefined, dec = 2) => {
  if (x == null) return "—";
  const a = Math.abs(x);
  const d = dec === 0 || a >= 1000 ? 0 : a >= 10 ? 1 : a >= 0.1 || a === 0 ? 2 : Math.min(Math.max(dec, 2), 3);
  return `${x > 0 ? "+" : ""}${num(x, d)}`;
};

/** Frequency from the server, else from the spacing of the observation dates. */
function freqOf(d: any): string {
  if (d.freq) return String(d.freq).toUpperCase().slice(0, 1);
  const ds: string[] = d.revisions.slice(-13).map((r: any) => r.date);
  if (ds.length < 3) return "A";
  const gaps = ds.slice(1).map((x, i) => (Date.parse(x) - Date.parse(ds[i])) / 86400000).sort((a, b) => a - b);
  const g = gaps[Math.floor(gaps.length / 2)];
  return g <= 7 ? "D" : g <= 31 ? "M" : g <= 92 ? "Q" : "A";
}

function obsLabel(iso: string, freq: string) {
  const [y, m] = iso.split("-");
  if (freq === "A") return y;
  if (freq === "Q") return t(`${Math.floor((+m - 1) / 3) + 1}T${y}`, `${y}Q${Math.floor((+m - 1) / 3) + 1}`);
  if (freq === "M") return t(`${m}/${y}`, `${y}-${m}`);
  return date(iso);
}

register({
  name: "VINT",
  title: ["Vintages e revisões de séries macro", "Macro series vintages and revisions"],
  usage: "VINT <série> [AAAA-MM-DD …] [5Y|10Y|20Y|MAX] [TODAS]   ex.: VINT FRED:GDPC1 2020-06-30",
  help: [
    "Histórico de revisões de uma série do SERIES: o gráfico mostra a série atual, a 1ª divulgação de cada observação (tracejada) e a série como era conhecida nas datas escolhidas (até 6: digite AAAA-MM-DD, use o seletor de data ou clique num vintage/linha). A tabela traz, por observação, a 1ª divulgação, o valor atual, Δ, nº de revisões e a data da última revisão. Cobertura: EUA/FRED via ALFRED (arquivo de vintages do Fed de St. Louis, exige a chave gratuita do FRED); Brasil (BCB SGS, Ipeadata/IBGE) e FMI não publicam vintages — o terminal captura cada busca e monta o histórico a partir da 1ª captura. Séries diárias (juros, câmbio) não são revisadas. TODAS mostra também as observações sem revisão.",
    "Revision history of any SERIES id: the chart shows the latest series, each observation's first release (dashed) and the series as known on the chosen dates (up to 6: type YYYY-MM-DD, use the date picker or click a vintage/row). The table lists, per observation, the first release, latest value, Δ, number of revisions and last revision date. Coverage: US/FRED via ALFRED (the St. Louis Fed's vintage archive, needs the free FRED key); Brazil (BCB SGS, Ipeadata/IBGE) and the IMF publish no vintages — the terminal captures every fetch and builds the history from the first capture. Daily series (rates, FX) are not revised. TODAS (ALL) also lists observations never revised.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const id = parseId(tails);
    const picks = [...new Set(tails.map((x) => DATE.exec(x)?.[1]).filter((x): x is string => !!x))].slice(0, MAX_PICKS);
    const years = tails.find((x) => YEARS.includes(x)) ?? "10Y";
    const all = tails.includes("TODAS") || tails.includes("ALL");
    const first = !(tails.includes("SEM1") || tails.includes("NOFIRST"));
    const go = (o: { id?: string; picks?: string[]; years?: string; all?: boolean; first?: boolean }) => {
      const p = o.picks ?? picks;
      v.retail([o.id ?? id ?? "", ...p, o.years ?? years, ...((o.all ?? all) ? ["TODAS"] : []), ...((o.first ?? first) ? [] : ["SEM1"])].filter(Boolean));
    };
    const addPick = (day: string) => {
      if (!DATE.test(day) || picks.includes(day)) return;
      go({ picks: [...picks, day].slice(-MAX_PICKS) });
    };

    const idIn = el("input", { class: "vint-id", value: id ?? "", placeholder: "FRED:GDPC1 · SGS:433",
      title: t("Série (mesmos IDs do SERIES/ECON)", "Series (same ids as SERIES/ECON)") }) as HTMLInputElement;
    idIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") go({ id: idIn.value.trim().toUpperCase(), picks: [] });
    });
    const dayIn = el("input", { type: "date", value: isoMinusYears(1), title: t("Série como era conhecida nesta data", "Series as known on this date") }) as HTMLInputElement;
    dayIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") addPick(dayIn.value);
    });
    v.tool.classList.add("vint-tool");
    v.tool.replaceChildren(idIn,
      ...YEARS.map((y) => el("button", { class: `chip ${y === years ? "on" : ""}`, onclick: () => go({ years: y }),
        title: t("Janela de observações", "Observation window") }, y)),
      el("span", { style: { width: "8px" } }),
      el("span", { class: "muted", style: { fontSize: "11px" } }, t("Em", "As of")), dayIn,
      el("button", { class: "chip", onclick: () => addPick(dayIn.value), title: t("Adicionar ao gráfico", "Add to the chart") }, "+"),
      ...picks.map((p, i) => el("button", { class: "chip on", title: t("Remover", "Remove"), onclick: () => go({ picks: picks.filter((x) => x !== p) }) },
        el("i", { style: { background: color(i) } }), `${date(p)} ×`)),
      el("button", { class: `chip ${first ? "on" : ""}`, onclick: () => go({ first: !first }),
        title: t("Curva da 1ª divulgação de cada observação", "Curve of each observation's first release") }, t("1ª div.", "1st print")),
      el("button", { class: `chip ${all ? "" : "on"}`, onclick: () => go({ all: !all }),
        title: t("Tabela só com observações revisadas", "Table with revised observations only") }, t("Só revisadas", "Revised only")));

    if (!id) return renderIndex(v);
    loading(v, id.startsWith("FRED:") ? "ALFRED (FRED)" : t("captura local", "local capture"));
    try {
      const d = await api(`/api/vint/${encodeURIComponent(id)}?${qs({ years: years === "MAX" ? "MAX" : years.slice(0, -1), asof: picks.join(",") })}`, { signal: v.signal });
      render(v, d, { picks, first, all, addPick });
    } catch (e) {
      showError(v, e);
    }
  },
});

function render(v: View, d: any, o: { picks: string[]; first: boolean; all: boolean; addPick: (day: string) => void }) {
  const freq = freqOf(d);
  const label = t(d.label ?? d.id, d.label_en ?? d.label ?? d.id);
  v.subtitle(`${label}${d.unit ? ` (${d.unit})` : ""}`);
  const cov = d.coverage ?? {};
  const covText = d.kind === "alfred"
    ? t(`ALFRED · ${cov.n_vintages_total ?? 0} vintages desde ${date(cov.first_vintage)}`, `ALFRED · ${cov.n_vintages_total ?? 0} vintages since ${date(cov.first_vintage)}`)
    : d.kind === "capture"
      ? (cov.since ? t(`captura local desde ${date(cov.since)} · ${cov.n_captures} capturas`, `local capture since ${date(cov.since)} · ${cov.n_captures} captures`)
                   : t("sem captura ainda", "no capture yet"))
      : t("sem vintages", "no vintages");
  const status = () => v.status({ source: d.source ?? d.id.split(":")[0], event: d.vintages?.[d.vintages.length - 1] ?? null, ingested: d.ingested_at,
    base: covText, ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
  const notes = [
    el("div", { class: "vint-note" }, t(d.note[0], d.note[1])),
    d.error ? el("div", { class: "vint-note warn" }, `${d.stale ? t("Dados em cache — ", "Cached data — ") : ""}${d.error}`) : null,
  ];
  const revs: any[] = d.revisions ?? [];
  if (!revs.length) {
    fill(v.body, el("div", { class: "vint-wrap" }, ...notes,
      el("div", { class: "empty" }, d.kind === "none" ? t("Esta série não tem vintages.", "This series has no vintages.")
        : t("Nenhuma observação registrada para esta série na janela.", "No observation recorded for this series in the window."),
        el("div", { class: "ex" }, EXAMPLES.map((x) => el("button", { class: "chip", onclick: () => v.run(x) }, x))))));
    status();
    return;
  }

  // ---- chart: latest, first release, and the series as of each picked date
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "vint-legend" });
  const lines: { name: string; color: string; dash?: boolean; data: { time: Time; value: number }[] }[] = [];
  lines.push({ name: t("Atual", "Latest"), color: cssVar("--editable") || "#fb8b1e",
    data: revs.filter((r) => r.current).map((r) => ({ time: r.date as Time, value: r.latest })) });
  if (o.first) {
    lines.push({ name: d.kind === "alfred" ? t("1ª divulgação", "First release") : t("1º valor visto", "First seen"), color: cssVar("--text-muted") || "#8c8c8c", dash: true,
      data: revs.map((r) => ({ time: r.date as Time, value: r.first })) });
  }
  o.picks.forEach((p, i) => {
    const c = d.curves?.[p];
    const obs: any[] = c?.obs ?? [];
    lines.push({ name: `${t("em", "as of")} ${date(p)}${c?.vintage && c.vintage !== p ? ` (vintage ${date(c.vintage)})` : ""}${obs.length ? "" : t(" — nada conhecido", " — nothing known")}`,
      color: color(i), data: obs.map((x) => ({ time: x.date as Time, value: x.value })) });
  });
  legend.append(...lines.map((l) => el("span", {}, el("i", { class: l.dash ? "dash" : "", style: { borderTopColor: l.color } }), l.name)));

  // ---- quick picks: recent vintages and relative dates
  const recent: string[] = (d.vintages ?? []).slice(-8).reverse();
  const picksRow = el("div", { class: "vint-picks" },
    t("Adicionar:", "Add:"),
    ...[1, 2, 5].map((n) => el("button", { class: "chip", onclick: () => o.addPick(isoMinusYears(n)), title: t(`Série como era há ${n} ano(s)`, `Series as it was ${n} year(s) ago`) },
      t(`−${n}A`, `−${n}Y`))),
    recent.length ? el("span", { style: { marginLeft: "8px" } }, t("Vintages recentes:", "Recent vintages:")) : null,
    ...recent.map((x) => el("button", { class: `chip ${o.picks.includes(x) ? "on" : ""}`, onclick: () => o.addPick(x) }, date(x))));

  // ---- revisions table (newest observation first)
  const relTitle = d.kind === "alfred" ? t("1ª divulgação exata (ALFRED)", "Exact first release (ALFRED)")
    : t("Visto em até 35 dias da divulgação", "Seen within 35 days of release");
  const rows = revs.filter((r) => o.all || r.n_revisions > 0).slice().reverse();
  const dec = Math.min(6, Math.max(0, ...revs.slice(-60).flatMap((r) => [r.first, r.latest]).map((x: number) => (String(x).split(".")[1] ?? "").length)));
  const pathTip = (r: any) => r.path.map(([day, x]: [string, number]) => `${date(day)}: ${fv(x)}`).join("  →  ");
  const cols: Col<any>[] = [
    { key: "date", label: t("Observação", "Observation"), fmt: (x) => obsLabel(x, freq), title: pathTip },
    { key: "first", label: d.kind === "alfred" ? t("1ª divulgação", "First release") : t("1º visto", "First seen"), num: true, fmt: fv,
      cls: (_x, r) => (r.seen_at_release ? "vint-rel" : ""), title: (r) => `${t("publicado/visto em", "published/seen on")} ${date(r.first_seen)}${r.seen_at_release ? ` · ${relTitle}` : ""}` },
    { key: "first_seen", label: t("Em", "On"), fmt: (x) => date(x), cls: () => "muted" },
    { key: "latest", label: t("Atual", "Latest"), num: true, fmt: fv, title: (r) => `${t("desde", "since")} ${date(r.latest_seen)}${r.current ? "" : t(" (removida)", " (removed)")}` },
    { key: "delta", label: "Δ", num: true, fmt: (x) => fd(x, dec), cls: (x) => signClass(x), headTitle: t("Atual − 1ª divulgação", "Latest − first release") },
    { key: "delta_pct", label: "Δ%", num: true, fmt: (x) => (x == null ? "—" : `${fd(x)}%`), cls: (x) => signClass(x) },
    { key: "n_revisions", label: t("Nº rev.", "# rev."), num: true, headTitle: t("Quantas vezes o valor mudou", "How many times the value changed") },
    { key: "last_revised", label: t("Última revisão", "Last revised"), fmt: (x) => (x ? date(x) : "—") },
  ];
  const st = d.stats ?? {};
  // One compact line (coverage + stats); the full coverage note and usage hints sit in its tooltip.
  const hint = t("Clique numa linha para ver o vintage da 1ª divulgação; passe o mouse na data para o caminho das revisões.",
                 "Click a row to plot the vintage of its first release; hover the date for the revision path.");
  const info = el("div", { class: "vint-note", title: `${t(d.note[0], d.note[1])}\n\n${hint}` },
    `${covText} · `,
    t(`${st.n_revised ?? 0} de ${st.n_obs ?? 0} observações revisadas`, `${st.n_revised ?? 0} of ${st.n_obs ?? 0} observations revised`),
    st.mean_abs_delta != null ? ` · ${t("|Δ| médio", "mean |Δ|")} ${fv(st.mean_abs_delta)}${d.unit ? ` ${d.unit}` : ""}` : "",
    st.max_abs_delta ? ` · ${t("maior", "largest")} ${fd(st.max_abs_delta.delta, dec)} (${obsLabel(st.max_abs_delta.date, freq)})` : "",
    el("span", { class: "vint-i" }, " ⓘ"));
  const tbl = rows.length
    ? table(rows, cols, { sortable: true, onRow: (r) => o.addPick(r.first_seen) })
    : el("div", { class: "vint-note" }, t("Nenhuma observação revisada na janela (TODAS mostra todas).", "No observation revised in the window (ALL shows every one)."));

  fill(v.body, el("div", { class: "vint-wrap" },
    el("div", { class: "vint-chart" }, legend, box),
    picksRow, info, notes[1],
    el("div", { class: "vint-table" }, tbl)));

  const chart = makeChart(v, box);
  const precision = Math.max(...revs.slice(-20).map((r) => Math.abs(r.latest))) >= 1000 ? 0 : 2;
  for (const l of lines) {
    if (!l.data.length) continue;
    const s = chart.addSeries(LineSeries, { color: l.color, lineWidth: l.dash ? 1 : 2, lineStyle: l.dash ? 2 : 0,
      priceLineVisible: false, lastValueVisible: !l.dash, priceFormat: { type: "price", precision, minMove: precision ? 0.01 : 1 } });
    s.setData(l.data);
  }
  chart.timeScale().fitContent();
  v.setExport(() => {
    const e = tableExport(`vint_${d.id.replace(/[^A-Za-z0-9]+/g, "_")}`, revs, cols);
    return { ...e, header: ["date", "first", "first_seen", "seen_at_release", "latest", "latest_seen", "delta", "delta_pct", "n_revisions", "last_revised"],
      rows: revs.map((r) => [r.date, r.first, r.first_seen, r.seen_at_release ? 1 : 0, r.latest, r.latest_seen, r.delta, r.delta_pct, r.n_revisions, r.last_revised]) };
  });
  status();
}

/** No series given: examples plus what the worker already tracks (ALFRED cache, local captures). */
async function renderIndex(v: View) {
  v.subtitle(t("vintages", "vintages"));
  const help = el("div", { class: "help vint-help" },
    el("h3", {}, t("Vintages: o que se sabia e quando", "Vintages: what was known, and when")),
    el("p", {}, t("EUA: qualquer série do FRED via ALFRED (ex.: PIB, payroll, CPI). Brasil: BCB SGS, Ipeadata e FMI não publicam vintages, então o terminal captura cada busca (SERIES, ECON, MACRO, CALC) e monta as revisões a partir da 1ª captura.",
                  "US: any FRED series via ALFRED (e.g. GDP, payrolls, CPI). Brazil: BCB SGS, Ipeadata and the IMF publish no vintages, so the terminal captures every fetch (SERIES, ECON, MACRO, CALC) and builds revisions from the first capture.")),
    el("p", {}, ...EXAMPLES.map((x) => el("button", { class: "chip", onclick: () => v.run(x), style: { marginRight: "4px" } }, x))));
  fill(v.body, help);
  try {
    const d = await api("/api/vint", { signal: v.signal });
    const alfredCols: Col<any>[] = [
      { key: "sid", label: "ID" },
      { key: "n_vintages", label: "Vintages", num: true },
      { key: "first_vintage", label: t("Desde", "Since"), fmt: (x) => date(x) },
      { key: "last_vintage", label: t("Último", "Last"), fmt: (x) => date(x) },
    ];
    const capCols: Col<any>[] = [
      { key: "sid", label: "ID" },
      { key: "since", label: t("Captura desde", "Captured since"), fmt: (x) => date(x) },
      { key: "last", label: t("Última captura", "Last capture"), fmt: (x) => date(x) },
      { key: "n_captures", label: t("Capturas", "Captures"), num: true },
      { key: "n_revised", label: t("Revisões vistas", "Revisions seen"), num: true },
    ];
    fill(v.body, help,
      d.fred_key ? null : el("div", { class: "vint-note warn" }, t("FRED_API_KEY ausente: o ALFRED (EUA) precisa da chave gratuita do FRED — cadastre em SOURCES.",
                                                                    "FRED_API_KEY missing: ALFRED (US) needs the free FRED key — add it in SOURCES.")),
      d.alfred.length ? el("div", { class: "sect" }, t("ALFRED em cache", "ALFRED cached")) : null,
      d.alfred.length ? table(d.alfred, alfredCols, { sortable: true, onRow: (r) => v.run(`VINT ${r.sid}`) }) : null,
      el("div", { class: "sect" }, t("Capturas locais (BR)", "Local captures (BR)")),
      d.captured.length ? table(d.captured, capCols, { sortable: true, onRow: (r) => v.run(`VINT ${r.sid}`) })
        : el("div", { class: "vint-note" }, t("Nenhuma ainda: abra séries mensais em SERIES/ECON para começar a capturar.", "None yet: open monthly series in SERIES/ECON to start capturing.")));
    v.status({ source: "ALFRED · captura local", base: `${d.alfred.length + d.captured.length} ${t("séries", "series")}`, badge: "fresh", badgeText: t("índice", "index") });
  } catch (e) {
    if ((e as any)?.name === "AbortError") return;
    help.append(el("div", { class: "vint-note warn" }, (e as Error).message));
  }
}

