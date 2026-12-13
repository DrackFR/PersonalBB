// SCEN GRID: the reference "Scenarios" screen. Historical event windows (2008, Covid, Joesley Day…) and factor shocks of
// the PBB-BR1 model on the LEDGER portfolio and a B3 index: a grid by class (expandable to the securities) with a column
// group per scenario, each Port / Bmrk / Diff (worker scengrid.py). Navigator: report definition, Column Set (sets of
// scenarios), the scenario library, preset and custom factor shocks. Reached from SCEN's page tabs or "SCEN GRID".
import { api, qs } from "../api";
import { big, date, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, loading, showError, table, type Col } from "../ui";
import { hbars, pairBars, SLOW_MS, subTabs } from "./pachart";
import { wsPair, wsSync } from "./paws";
import { card, childRow, excLine, expandable, findable, groupHead, navigator, navRow, navSec, regionToggle, reportShell, staged } from "./portfolio";
import { BENCHES } from "./tev";

const KEY = "pbb.scengrid";
const SETS: [id: string, pt: string, en: string][] = [["default", "Padrão (globais)", "Default (global)"], ["brazil", "Brasil", "Brazil"],
  ["crises", "Crises", "Crises"], ["rallies", "Ralis", "Rallies"], ["all", "Biblioteca (12 primeiros)", "Library (first 12)"], ["custom", "Personalizado", "Custom"]];
const GROUPS: [id: string, tail: string, pt: string, en: string][] = [["sector", "SECTOR", "Setor", "Sector"], ["asset_class", "CLASS", "Classe de ativo", "Asset class"],
  ["ccy", "CCY", "Moeda", "Currency"]];
const DEFAULT_SCEN = ["REBOUND09", "CHINA15", "LIBYA11", "GFC08", "FLASH10"];

interface Custom { id: string; name: string; shocks: Record<string, number>; propagate: boolean }
interface Saved { set: string; scen: string[]; custom: Custom[] }

const sp = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const p2 = (x: number | null | undefined) => (x == null ? "" : num(Math.abs(x) < 5e-5 ? 0 : x * 100, 2));  // grid cells: plain % numbers
const WCOLS = "pbb.scengrid.wcols";
const sbrl = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}R$ ${big(Math.abs(x))}`);

/** SCEN's two pages (shocks through per-holding betas | this grid), shown over both. */
export function scenPages(v: View, cur: "SHOCK" | "GRID", tailsShock: string[] = []): HTMLElement {
  return subTabs([["SHOCK", t("Choques (betas MQO)", "Shocks (OLS betas)")], ["GRID", t("Grade histórica e fatores", "Historical & factor grid")]], cur,
    (id) => { if (id !== cur) v.retail(id === "GRID" ? ["GRID"] : tailsShock); });
}

export async function renderScenGrid(v: View) {
  const tails = v.ctx.tails.map((x) => x.toUpperCase());
  const bench = tails.find((x) => BENCHES.some((b) => b[0] === x)) ?? wsPair().bench;
  wsSync({ bench });
  const group = GROUPS.find((g) => tails.includes(g[1]))?.[0] ?? "sector";
  const saved = load<Saved>(KEY, { set: "default", scen: DEFAULT_SCEN, custom: [] });
  const st = staged({ bench, group, set: saved.set, scen: saved.scen.join(","), custom: JSON.stringify(saved.custom) }, (s) => {
    save(KEY, { set: s.set, scen: s.scen.split(",").filter(Boolean), custom: JSON.parse(s.custom) } as Saved);
    v.retail(["GRID", s.bench, ...(s.group !== "sector" ? [GROUPS.find((g) => g[0] === s.group)![1]] : [])]);
  });
  const asOf = el("span", { class: "pf-nav-v" }, "—");
  const scenOn = () => new Set(st.val.scen.split(",").filter(Boolean));
  // the library and the factor list come with the first answer; until then the chips are the saved choice
  const libHost = el("div", { class: "chips" });
  const presetHost = el("div", { class: "chips" });
  const customHost = el("div", { class: "pa-custom" });
  const setSel = st.select("set", SETS.map(([id, pt, en]) => [id, t(pt, en)]));
  let columnSets: Record<string, string[]> = {};
  setSel.addEventListener("change", () => {
    const ids = columnSets[setSel.value];
    if (ids) { const keep = [...scenOn()].filter((x) => x.startsWith("C_")); st.set("scen", [...ids, ...keep].join(",")); paintChips(); }
  });
  const chip = (id: string, label: string, title: string) => {
    const on = scenOn().has(id);
    return el("button", { type: "button", class: `chip ${on ? "on" : ""}`, "aria-pressed": String(on), title, onclick: () => {
      const s = scenOn();
      s.has(id) ? s.delete(id) : s.add(id);
      st.set("scen", [...s].join(","));
      if (!id.startsWith("C_")) { st.set("set", "custom"); setSel.value = "custom"; }
      paintChips();
    } }, label);
  };
  let library: any[] = [], presets: any[] = [], factors: any[] = [];
  const paintChips = () => {
    libHost.replaceChildren(...library.map((s) => chip(s.id, t(s.pt, s.en), `${date(s.start)} → ${date(s.end)} · ${s.kind === "brazil" ? t("Brasil", "Brazil") : t("global", "global")}`)));
    presetHost.replaceChildren(...presets.map((p) => chip(p.id, t(p.pt, p.en), Object.entries(p.shocks).map(([k, x]) => `${k} ${Number(x) > 0 ? "+" : ""}${x}%`).join(", ")
      + (p.propagate ? t(" · propaga pela covariância", " · propagated through the covariance") : ""))));
    const cs: Custom[] = JSON.parse(st.val.custom);
    customHost.replaceChildren(
      ...cs.map((c, i) => el("div", { class: "pa-cust" },
        el("span", { title: c.propagate ? t("propaga pela covariância dos fatores", "propagated through the factor covariance") : t("sem propagação", "not propagated") },
          `${c.name}: ${Object.entries(c.shocks).map(([k, x]) => `${k} ${x > 0 ? "+" : ""}${x}%`).join(", ")}${c.propagate ? " ⇢" : ""}`),
        el("button", { class: "pa-x", style: { visibility: "visible" }, title: t("Remover", "Remove"), onclick: () => {
          cs.splice(i, 1); st.set("custom", JSON.stringify(cs)); paintChips();
        } }, "✕"))),
      builder());
  };
  const builder = () => {
    const name = el("input", { class: "field sm", type: "text", placeholder: t("nome", "name"), style: { width: "90px" } }) as HTMLInputElement;
    const fsel = el("select", { class: "field sm" }, ...(factors.length ? factors : [{ id: "MKT", pt: "Mercado", en: "Market" }, { id: "USD", pt: "Dólar", en: "USD" }, { id: "SPX", pt: "S&P 500", en: "S&P 500" }])
      .map((f: any) => el("option", { value: f.id, title: t(f.pt, f.en) }, f.id))) as HTMLSelectElement;
    const val = el("input", { class: "field sm num", type: "text", inputmode: "decimal", placeholder: "%", style: { width: "52px" } }) as HTMLInputElement;
    const prop = el("input", { type: "checkbox", checked: true, title: t("Propagar aos outros fatores pela covariância", "Propagate to the other factors through the covariance") }) as HTMLInputElement;
    const add = el("button", { class: "btn sm", onclick: () => {
      const x = Number(val.value.replace(",", "."));
      if (!val.value.trim() || !Number.isFinite(x)) { val.classList.add("bad"); return; }
      const cs: Custom[] = JSON.parse(st.val.custom);
      const nm = name.value.trim() || `${fsel.value} ${x > 0 ? "+" : ""}${x}%`;
      const same = cs.find((c) => c.name === nm);
      if (same) same.shocks[fsel.value] = x;
      else cs.push({ id: `U${Date.now().toString(36).slice(-5).toUpperCase()}`, name: nm, shocks: { [fsel.value]: x }, propagate: prop.checked });
      st.set("custom", JSON.stringify(cs.slice(0, 6)));
      paintChips();
    } }, "+");
    return el("div", { class: "pa-cust pa-cust-new", title: t("Choque de fator em %: mesmo nome = acrescenta outro fator ao mesmo cenário", "Factor shock in %: the same name adds another factor to the same scenario") },
      name, fsel, val, el("label", { class: "pa-prop" }, prop, "⇢"), add);
  };
  paintChips();
  const sh = reportShell(v, navigator(t("Navegador de cenários", "Scenarios Navigator"), st.apply,
    navSec(t("Definição do relatório", "Report Definition"),
      navRow(t("Carteira", "Portfolio"), t("LEDGER (todas as contas)", "LEDGER (all accounts)")),
      navRow("Benchmark", st.select("bench", BENCHES.map(([c, pt, en]) => [c, t(pt, en)]))),
      navRow(t("Modelo de risco", "Risk model"), "PBB-BR1"),
      navRow(t("Data-base", "As of"), asOf),
      navRow(t("Classificação", "Classification"), st.select("group", GROUPS.map(([id, , pt, en]) => [id, t(pt, en)])))),
    navSec(t("Conjunto de colunas", "Column Set"), setSel),
    navSec(t("Cenários históricos", "Historical scenarios"), libHost),
    navSec(t("Choques de fatores", "Factor shocks"), presetHost, customHost),
    navSec(t("Ver também", "See also"), el("div", { class: "pf-nav-links" },
      el("button", { class: "chip", onclick: () => v.retail([]) }, t("Choques pelos betas (SCEN)", "Shocks through betas (SCEN)")))),
    st.foot));
  // toolbar of the reference: Column Set [▾] ✎ and the weight columns
  const setBar = el("select", { class: "field sm px-cset", "aria-label": t("Conjunto de colunas", "Column Set"),
    onchange: () => {
      const ids = columnSets[setBar.value];
      const keep = [...scenOn()].filter((x) => x.startsWith("C_"));
      save(KEY, { set: setBar.value, scen: ids ? [...ids, ...keep] : [...scenOn()], custom: JSON.parse(st.val.custom) } as Saved);
      v.retail(v.ctx.tails);
    } }, ...SETS.map(([id, pt, en]) => el("option", { value: id, selected: id === saved.set }, t(pt, en)))) as HTMLSelectElement;
  const wOn = load<boolean>(WCOLS, false);
  sh.bar.lead(el("span", { class: "px-cset-l" }, t("Conjunto de colunas", "Column Set")), setBar,
    el("button", { type: "button", class: "ibtn sm px-pen tg-pen", title: t("Editar os cenários (navegador)", "Edit the scenarios (navigator)"),
      onclick: (e: Event) => { (e.currentTarget as HTMLElement).closest(".pf-rep")?.classList.remove("navoff"); save("pbb.pfnav.off2", false); } }, "✎"),
    el("button", { type: "button", class: `btn sm px-tgl${wOn ? " on" : ""}`, "aria-pressed": String(wOn), title: t("Mostrar as colunas de peso (% Peso)", "Show the weight columns (% Wgt)"),
      onclick: () => { save(WCOLS, !wOn); v.retail(v.ctx.tails); } }, t("% Peso", "% Wgt")));
  sh.into(() => loading(v, t("janelas históricas de cada ativo da carteira e do índice (a primeira vez baixa o histórico desde 2008)",
    "historical windows of every portfolio and index security (the first time downloads the history back to 2008)")));
  const custom: Custom[] = JSON.parse(st.val.custom);
  try {
    const d: any = await api(`/api/scengrid?${qs({ bench, group, scen: saved.scen.join(","),
      custom: custom.length ? JSON.stringify(custom.map((c) => ({ id: c.id, name: c.name, shocks: c.shocks, propagate: c.propagate }))) : undefined })}`, { signal: v.signal, timeoutMs: SLOW_MS });
    if (d.empty) { sh.into(() => emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"])); return; }
    asOf.textContent = date(d.as_of);
    library = d.library; presets = d.presets; factors = d.factors; columnSets = d.column_sets;
    paintChips();
    drawGrid(v, sh, d);
  } catch (e) {
    sh.into(() => showError(v, e));
  }
}

function drawGrid(v: View, sh: ReturnType<typeof reportShell>, d: any) {
  const scen: any[] = d.scenarios;
  const name = (s: any) => t(s.pt, s.en);
  if (!scen.length) {
    sh.show(el("div", { class: "pa-empty", style: { padding: "12px var(--pad)" } }, t("Escolha cenários no navegador (Conjunto de colunas, biblioteca ou choques) e aplique.",
      "Pick scenarios in the navigator (Column Set, library or shocks) and apply.")));
    return;
  }
  const cellOf = (r: any, sid: string, side: "port" | "bench" | "diff") => r.cells?.[sid]?.[side] ?? null;
  const secs = new Map<string, any>(d.securities.map((s: any) => [s.ticker, s]));
  /** Securities of a row (class or total) weighted on that side whose return in the scenario is a proxy, and their share
   *  of that side's weight in the row (Diff: the larger of the two sides). */
  const proxiesOf = (r: any, sid: string, side: "port" | "bench" | "diff"): { names: string[]; share: number } => {
    if (side === "diff") {
      const a = proxiesOf(r, sid, "port"), b = proxiesOf(r, sid, "bench");
      return { names: [...new Set([...a.names, ...b.names])], share: Math.max(a.share, b.share) };
    }
    const wk = side === "port" ? "wp" : "wb";
    const members: any[] = (r.tot ? d.securities.map((x: any) => x.ticker) : r.members ?? []).map((tk: string) => secs.get(tk)).filter((x: any) => x?.[wk] > 0);
    const tot = members.reduce((acc, x) => acc + x[wk], 0);
    const px = members.filter((x) => x.cells?.[sid]?.proxy);
    return { names: px.map((x) => x.ticker), share: tot > 0 ? px.reduce((acc, x) => acc + x[wk], 0) / tot : 0 };
  };
  const PROXY_MARK = 0.1;  // a class / total cell in italics when proxies are at least 10% of its weight on that side
  const wOn = load<boolean>(WCOLS, false);
  const scenHead = (s: any) => t(`Ret. tot. %_${name(s)}`, `Tot Rtn %_${name(s)}`);
  const cols: Col<any>[] = [
    { key: "label", label: t("Classe", "Class") },
    ...(wOn ? [{ key: "wp", label: "Port", num: true, fmt: (x: any) => p2(x) } as Col<any>, { key: "wb", label: "Bmrk", num: true, fmt: (x: any) => p2(x) } as Col<any>,
      { key: "wd", label: "Diff", num: true, raw: (r: any) => r.wp - r.wb, fmt: (_: any, r: any) => p2(r.wp - r.wb) } as Col<any>] : []),
    ...scen.flatMap((s): Col<any>[] => (["port", "bench", "diff"] as const).map((side) => ({
      key: `${s.id}.${side}`, label: side === "port" ? "Port" : side === "bench" ? "Bmrk" : "Diff", num: true,
      raw: (r: any) => cellOf(r, s.id, side),
      fmt: (_: any, r: any) => p2(cellOf(r, s.id, side)),
      cls: (_: any, r: any) => (cellOf(r, s.id, side) != null && proxiesOf(r, s.id, side).share >= PROXY_MARK ? "pa-proxy" : ""),
      title: (r: any) => {
        const p = proxiesOf(r, s.id, side);
        return p.names.length ? t(`${pct(p.share, 0)} do peso por proxy (sem preço na janela; em itálico a partir de 10%): ${p.names.join(", ")}`,
          `${pct(p.share, 0)} of the weight by proxy (no price in the window; italics from 10%): ${p.names.join(", ")}`) : undefined;
      },
    }))),
  ];
  const head = (k: string) => {
    if (["wp", "wb", "wd"].includes(k)) return t("% Peso", "% Wgt");
    const s = scen.find((x) => k.startsWith(`${x.id}.`));
    return s ? scenHead(s) : null;
  };
  const rows = [{ label: t("Total", "Total"), ...d.total, tot: true }, ...d.classes.map((c: any) => ({ ...c, label: `${t(c.pt, c.en)} (${c.n})` }))];
  const tbl = groupHead(table(rows, cols, { sortable: false, kit: false, rowClass: (r) => (r.tot ? "tot pa-class" : "pa-class") }), cols, head);
  tbl.classList.add("px-scen");
  // the amber strip under the header (reference)
  tbl.tHead?.append(el("tr", { class: "px-amber", "aria-hidden": "true" }, el("th", { colspan: String(cols.length) })));
  // header tooltips: the window and the market's moves over it
  tbl.tHead?.querySelectorAll<HTMLElement>("tr.pf-grp th.g").forEach((th) => {
    const s = scen.find((x) => scenHead(x) === th.textContent);
    if (!s) return;
    th.title = s.type === "historical"
      ? `${name(s)}: ${date(s.start)} → ${date(s.end)} · Ibovespa ${sp(s.ibov)} · USD/BRL ${sp(s.usd)} · S&P 500 ${sp(s.spx)}`
      : `${name(s)}: ${Object.entries(s.shocks).map(([k, x]) => `${k} ${Number(x) > 0 ? "+" : ""}${x}%`).join(", ")}${s.propagate ? t(" · propagado", " · propagated") : ""}`;
  });
  expandable(tbl, (i) => {
    const r = rows[i];
    if (r.tot) return [];
    return (r.members as string[]).map((tk) => {
      const s = secs.get(tk);
      const cells: (string | Node)[] = wOn ? [p2(s.wp), p2(s.wb), p2(s.wp - s.wb)] : [];
      const cls: (string | undefined)[] = wOn ? ["num", "num", "num"] : [];
      for (const sc of scen) {
        const c = s.cells[sc.id] ?? {};
        const txt = c.ret == null ? "—" : p2(c.ret);
        const k = `num${c.proxy ? " pa-proxy" : ""}`;
        cells.push(s.wp > 0 ? txt : "", s.wb > 0 ? txt : "", "");
        cls.push(k, k, "num");
      }
      const tr = childRow(tk, cells, cls);
      tr.dataset.sec = tk;
      tr.title = s.cells && Object.values(s.cells).some((c: any) => c.proxy) ? t("Em itálico: proxy (sem preço na janela): (1 + Ibovespa)^β × (1 + dólar)^β_USD − 1; estrangeiros pelo S&P 500 e dólar",
        "In italics: proxy (no price in the window): (1 + Ibovespa)^β × (1 + USD)^β_USD − 1; foreign assets via the S&P 500 and USD") : "";
      tr.addEventListener("dblclick", () => v.run(`${tk} DESC`));
      return tr;
    });
  });
  // the P&L row under the grid: R$ on the portfolio's value, under each scenario's Port column
  const foot = el("tr", { class: "tot" }, el("td", {}, t("P&L (R$)", "P&L (R$)")), ...(wOn ? [el("td", { class: "num" }, `R$ ${big(d.portfolio.value)}`), el("td", {}), el("td", {})] : []),
    ...scen.flatMap((s) => [el("td", { class: `num ${signClass(d.pnl[s.id])}` }, sbrl(d.pnl[s.id])), el("td", {}), el("td", {})]));
  tbl.append(el("tfoot", {}, foot));

  const tot = d.total.cells;
  const chart = pairBars(scen.map((s) => ({ label: name(s), a: tot[s.id]?.port ?? null, b: tot[s.id]?.bench ?? null })), (x) => sp(x, 1), [t("Carteira", "Portfolio"), d.bench.name]);
  const diffs = hbars(scen.map((s) => ({ label: name(s), value: tot[s.id]?.diff ?? null, title: `${name(s)}: ${sp(tot[s.id]?.port)} − ${sp(tot[s.id]?.bench)}` })), (x) => sp(x, 2), { signed: true });
  const info: Col<any>[] = [
    { key: "name", label: t("Cenário", "Scenario"), raw: (s) => name(s), fmt: (_, s) => name(s) },
    { key: "type", label: t("Tipo", "Type"), fmt: (x, s) => (x === "historical" ? (s.kind === "brazil" ? t("histórico · Brasil", "historical · Brazil") : t("histórico · global", "historical · global")) : t("choque de fator", "factor shock")) },
    { key: "start", label: t("Janela", "Window"), fmt: (_, s) => (s.type === "historical" ? `${date(s.start)} → ${date(s.end)}` : "—") },
    { key: "ibov", label: "Ibovespa", num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "usd", label: "USD/BRL", num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "spx", label: "S&P 500", num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "moves", label: t("Movimentos dos fatores", "Factor moves"), fmt: (_, s) => (s.type === "shock"
      ? Object.entries(s.factor_moves as Record<string, number>).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 6).map(([k, x]) => `${k} ${sp(x, 2)}`).join(" · ")
      : "") },
    { key: "pnl", label: "P&L (R$)", num: true, raw: (s) => d.pnl[s.id], fmt: (_, s) => sbrl(d.pnl[s.id]), cls: (_, s) => signClass(d.pnl[s.id]) },
  ];
  const exc = [...Object.entries(d.errors ?? {}).map(([k, e]) => `${k}: ${e}`),
    ...(d.proxied.length ? [t(`Sem preço em alguma janela (proxy ≈): ${d.proxied.join(", ")}`, `No price in some window (≈ proxy): ${d.proxied.join(", ")}`)] : []),
    ...(d.portfolio.unpriced ?? []).map((x: string) => t(`${x}: sem preço, fora da carteira`, `${x}: unpriced, left out`))];
  v.setExport(() => ({
    name: `scen_grid_${d.bench.code}`,
    header: [t("Classe", "Class"), "Port %Wgt", "Bmrk %Wgt", ...scen.flatMap((s) => ["Port", "Bmrk", "Diff"].map((x) => `${name(s)} ${x}`))],
    rows: [...rows.map((r) => [r.label, r.wp, r.wb, ...scen.flatMap((s) => [cellOf(r, s.id, "port"), cellOf(r, s.id, "bench"), cellOf(r, s.id, "diff")])]),
      ...d.securities.map((s: any) => [`  ${s.ticker}`, s.wp, s.wb, ...scen.flatMap((sc) => [s.wp > 0 ? s.cells[sc.id]?.ret ?? null : null, s.wb > 0 ? s.cells[sc.id]?.ret ?? null : null, null])])],
  }));
  const extras = el("div", { class: "px-col" },
    el("div", { class: "pa-row2" },
      card(t("Retorno total por cenário", "Total return by scenario"), null, chart),
      card(t("Diferença (carteira − benchmark)", "Difference (portfolio − benchmark)"), null, diffs)),
    card(t("Cenários", "Scenarios"), null, table(scen, info, { sortable: false })));
  sh.bar.addLead(regionToggle("SCEN", "charts", t("Gráficos e janelas »", "Charts & windows »"), extras, null, true));
  sh.show(
    el("div", { class: "pf-page px-scenpage" },
      findable(tbl),
      excLine(v, exc, el("span", { class: "px-muted" }, t(`Carteira: ${d.portfolio.n} posições · R$ ${big(d.portfolio.value)} · ${d.bench.name}: ${d.bench.n} membros · valores em %`,
        `Portfolio: ${d.portfolio.n} holdings · R$ ${big(d.portfolio.value)} · ${d.bench.name}: ${d.bench.n} members · values in %`))),
      extras,
      el("div", { class: "note" }, t(
        "Históricos: retorno total de cada ativo na janela do evento (fechamento ajustado por proventos, do último pregão até a data de início ao último até a data de fim, no máximo 7 dias antes de cada uma); sem preço na época, um proxy, em itálico, em escala logarítmica para nunca passar de −100% ((1 + Ibovespa)^β × (1 + dólar)^β_USD − 1; estrangeiros (1 + S&P 500)^β_SPX × (1 + dólar) − 1). Classe = média ponderada pelos pesos de hoje (carteira e carteira teórica do índice); Diff = Port − Bmrk. P&L = valor de hoje × retorno da carteira, estático: sem rebalanceamento, liquidez ou convexidade. Choques de fatores: retornos dos fatores do PBB-BR1 em %; com propagação (⇢), os outros fatores andam pela média condicional E[f_o | f_s] = Σ_os Σ_ss⁻¹ f_s; retorno do ativo = Σ exposição × fator, sem retorno específico.",
        "Historical: each security's total return over the event window (dividend-adjusted close, from the last session on or before the start to the last on or before the end, at most 7 days before each); without a price then, a proxy, in italics, scaled in log space so it never falls below −100% ((1 + Ibovespa)^β × (1 + USD)^β_USD − 1; foreign assets (1 + S&P 500)^β_SPX × (1 + USD) − 1). Class = average weighted by today's weights (portfolio and the index's theoretical portfolio); Diff = Port − Bmrk. P&L = today's value × the portfolio's return, static: no rebalancing, liquidity or convexity. Factor shocks: PBB-BR1 factor returns in %; with propagation (⇢), the other factors move by the conditional mean E[f_o | f_s] = Σ_os Σ_ss⁻¹ f_s; a security's return = Σ exposure × factor, no specific return."))));
}