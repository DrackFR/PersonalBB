// ALOC — model portfolios with a target allocation (docs/target-allocation.md; worker allocation.py, /api/alloc*).
// Tabs: 1) Modelo — sleeves (free names, optional asset class), target %, band in p.p., weighting method and members,
// edited in place with the worker's checks shown live, a target / current donut and the history of target changes;
// 2) Drift — current vs target per sleeve and member in p.p. and R$, bars with the band, out-of-band flags, the
// positions that are not classified (tag them, accept the suggestions, or leave them out of the model), excluded and
// unpriced ones; 3) Rebalancear — new money (or a full rebalance with sells) → a trade list in lots, read-only, CSV.
// Current values are the LEDGER's (PORT's): last close the terminal holds, other currencies in BRL at PTAX.
// Tails: ALOC [<model id>] [DRIFT | REBAL]
import "./aloc.css";
import { api, post } from "../api";
import { register } from "../command";
import { bilingual, dateTime, date as fmtDate, num, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, boxHead, head, kvStrip, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import { load, save, settings } from "../state";
import type { ExportData, View } from "../types";
import { downloadCsv, el, fill, toast, toTsv } from "../ui";
import * as k from "./aloc-core";
import { check, docDialog, field, input, select } from "./docdialog";
import { suggestedBar } from "./frd";

type Tab = "model" | "drift" | "rebal";
interface Prefs { model: number | null; tab: Tab; cash: string; mode: "contrib" | "full"; frac: boolean }
const STORE = "pbb.aloc";
const DEF: Prefs = { model: null, tab: "model", cash: "", mode: "contrib", frac: false };
const SVG_NS = "http://www.w3.org/2000/svg";
const lang = (): k.Lang => (settings.lang === "en" ? "en" : "pt");
const pctx = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? "—" : `${num(x, d)}%`);
const brl = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? "—" : `R$ ${num(x, d)}`);
const series = (i: number) => `var(--series-${(i % 8) + 1})`;
const METHOD_LABEL: Record<k.Method, [string, string]> = {
  FIXED: ["Pesos fixos", "Fixed weights"], EW: ["Pesos iguais", "Equal weights"], MINVAR: ["Mínima variância", "Minimum variance"],
  RP: ["Paridade de risco", "Risk parity"], MAXSHARPE: ["Máximo Sharpe", "Maximum Sharpe"],
};

register({
  name: "ALOC",
  aliases: ["ALLOC"],
  title: ["Alocação-alvo (carteira modelo)", "Target allocation (model portfolio)"],
  usage: "ALOC [modelo] [DRIFT|REBAL]",
  tails: ["DRIFT", "REBAL", "REBALANCEAR", "MODEL"],
  examples: ["ALOC", "ALOC DRIFT", "ALOC REBAL"],
  help: [
    "Carteira modelo: classes com nome livre (e uma classe de ativo opcional), alvo em % e banda de tolerância em pontos percentuais (padrão 5 p.p.), cada uma com ativos e pesos (fixos, iguais ou do PORTOPT: mínima variância, paridade de risco, máximo Sharpe — recalculados só quando você pede). Vários modelos, cada um ligado a uma conta do LEDGER ou a todas. Drift: atual × alvo por classe e por ativo, em p.p. e R$, com as posições não classificadas para marcar. Rebalancear: aporte (só compras) ou completo (compras e vendas) em lotes, com sinal de IR nas vendas com lucro — somente leitura, nada é gravado no LEDGER; exporta CSV. Renda fixa fora da B3 (Tesouro, CDB) ainda aparece como sem preço.",
    "Model portfolio: freely named sleeves (with an optional asset class), a target % and a tolerance band in percentage points (default 5 p.p.), each with members and weights (fixed, equal, or from PORTOPT: minimum variance, risk parity, maximum Sharpe — recalculated only when you ask). Several models, each tied to one LEDGER account or to all of them. Drift: current vs target per sleeve and member, in p.p. and BRL, with the unclassified positions to tag. Rebalance: new money (buys only) or full (buys and sells) in lots, with a tax flag on sells at a gain — read-only, nothing is written to the LEDGER; CSV export. Fixed income held outside B3 (Tesouro, CDB) still shows as unpriced.",
  ],
  async render(v: View) {
    const prefs: Prefs = { ...DEF, ...load<Partial<Prefs>>(STORE, {}) };
    for (const raw of v.ctx.tails) {
      const x = raw.toUpperCase();
      if (/^\d+$/.test(x)) prefs.model = Number(x);
      else if (x === "DRIFT") prefs.tab = "drift";
      else if (x === "REBAL" || x === "REBALANCEAR") prefs.tab = "rebal";
      else if (x === "MODEL" || x === "MODELO") prefs.tab = "model";
    }
    const persist = () => save(STORE, prefs);
    let list: any = null;
    let cur: any = null;
    let rebal: any = null;
    let rebalErr = "";
    let drafts: k.SleeveDraft[] = [];
    let dirty = false;
    let saveErr = "";
    const ctl = el("div", { class: "aloc-ctl" });
    const main = el("div", { class: "aloc-main" });
    v.body.replaceChildren(el("div", { class: "aloc" }, main, suggestedBar([
      { fn: "PORT", text: ["Carteira", "Portfolio"], run: () => v.run("PORT") },
      { fn: "LEDGER", text: ["Lançamentos", "Ledger"], run: () => v.run("LEDGER") },
      { fn: "PORTOPT", text: ["Otimizador", "Optimiser"], run: () => v.run("PORTOPT") },
      { fn: "PERF", text: ["Desempenho", "Performance"], run: () => v.run("PERF") },
    ])));

    // ------------------------------------------------------------------ loading
    const busy = () => fill(main, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
    const failBox = (e: unknown, again: () => void) => el("div", { class: "err", role: "alert" },
      el("strong", {}, t("Falha ao consultar ALOC", "ALOC request failed")), el("div", {}, String((e as Error)?.message ?? e)),
      el("button", { type: "button", class: "btn sm", onclick: again }, t("Tentar de novo", "Retry")));
    const aborted = (e: unknown) => (e as Error)?.name === "AbortError" || v.signal.aborted;

    function toDrafts(d: any): k.SleeveDraft[] {
      return (d?.sleeves ?? []).map((s: any) => ({
        id: s.id, name: s.name, asset_class: s.asset_class, target_pct: s.target_pct, band_pct: s.band_pct, method: s.method,
        opt_window: s.opt_window,
        members: (s.members ?? []).map((m: any) => ({ ticker: m.ticker, weight_pct: s.method === "FIXED" ? (m.weight_set ?? m.weight_pct) : (m.weight_set ?? null) })),
      }));
    }

    async function reload(o: { refresh?: boolean; keepRebal?: boolean } = {}) {
      busy();
      try {
        list = await api("/api/alloc", { signal: v.signal });
        const ids = (list.models ?? []).map((m: any) => m.id);
        if (prefs.model === null || !ids.includes(prefs.model)) prefs.model = ids[0] ?? null;
        persist();
        cur = prefs.model !== null
          ? await api(`/api/alloc/${prefs.model}${o.refresh ? "?refresh=1" : ""}`, { signal: v.signal, timeoutMs: o.refresh ? 120_000 : 60_000 })
          : null;
        drafts = toDrafts(cur);
        dirty = false;
        saveErr = "";
        if (!o.keepRebal) { rebal = null; rebalErr = ""; }
        if (o.refresh && cur?.refreshed) {
          const bad = Object.entries(cur.refreshed as Record<string, string>).filter(([, x]) => x !== "ok");
          toast(bad.length ? t(`Sem preço: ${bad.map(([tk]) => tk).join(", ")}`, `No price: ${bad.map(([tk]) => tk).join(", ")}`) : t("Preços atualizados", "Prices refreshed"));
        }
      } catch (e) {
        if (aborted(e)) return;
        fill(main, failBox(e, () => void reload(o)));
        v.status({ badge: "error", badgeText: t("erro", "error") });
        return;
      }
      draw();
    }

    async function act<T>(fn: () => Promise<T>, after?: (x: T) => void | Promise<void>) {
      try {
        const x = await fn();
        if (after) await after(x);
      } catch (e) {
        if (!aborted(e)) toast(bilingual(String((e as Error)?.message ?? e)), 6000);
      }
    }

    // ------------------------------------------------------------------ toolbar, tabs, field line
    const modelName = () => cur?.model?.name ?? t("Modelos", "Models");
    function modelsMenu(): MenuItem[] {
      const ms: any[] = list?.models ?? [];
      return [
        ...ms.map((m, i): MenuItem => ({ label: `${m.name}${m.valid ? "" : " ⚠"}`, checked: m.id === prefs.model, head: i === 0 ? t("Modelos", "Models") : undefined,
          run: () => { if (!confirmLeave()) return; prefs.model = m.id; persist(); void reload(); } })),
        { label: t("Novo modelo…", "New model…"), sep: ms.length > 0, run: newModel },
      ];
    }
    function actionsMenu(): MenuItem[] {
      const has = !!cur;
      return [
        { label: t("Renomear…", "Rename…"), disabled: !has, run: renameModel },
        { label: t("Duplicar", "Duplicate"), disabled: !has, run: () => void act(() => post("/api/alloc", { op: "duplicate", id: prefs.model }), (r: any) => { prefs.model = r.model.id; persist(); return reload(); }) },
        { label: t("Atualizar preços das posições sem preço", "Refresh prices of unpriced positions"), disabled: !has, run: () => void reload({ refresh: true }) },
        { label: t("Excluir modelo…", "Delete model…"), sep: true, disabled: !has, run: deleteModel },
      ];
    }
    const accountLabel = (a: string | null | undefined) => (a ? a : t("Todas as contas", "All accounts"));
    function drawHead() {
      const tabs: [Tab, string, number][] = [["model", t("Modelo", "Model"), 1], ["drift", "Drift", 2], ["rebal", t("Rebalancear", "Rebalance"), 3]];
      v.tool.replaceChildren(head(
        redBar({ acts: [
          menuAct(95, modelName(), modelsMenu),
          actBtn(96, t("Novo modelo", "New model"), newModel),
          menuAct(97, t("Ações", "Actions"), actionsMenu),
          actBtn(98, t("Exportar", "Export"), () => v.exportCsv?.(), { title: "CSV" }),
        ], right: [t("Alocação-alvo", "Target Allocation")] }),
        tabsRow(tabs.map(([id, label, n]) => ({ label, n, on: prefs.tab === id, disabled: !cur, run: () => setTab(id) }))),
        ctl));
      fill(ctl, cur ? el("span", { class: "aloc-l" }, t("Conta", "Account")) : null,
        cur ? pickField(accountLabel(cur.model.account), () => [null, ...(list?.accounts ?? [])].map((a: string | null) => ({
          label: accountLabel(a), checked: (cur.model.account ?? null) === a,
          run: () => void act(() => post("/api/alloc", { op: "update", id: prefs.model, model: { account: a } }), () => reload()),
        }))) : null,
        cur ? kvStrip([
          [t("Total", "Total"), brl(cur.total)],
          [t("Alvos", "Targets"), pctx(cur.model.targets_sum), cur.model.valid ? "" : "scr-down"],
          [t("Fora da banda", "Out of band"), String(cur.flags.out_of_band), cur.flags.out_of_band ? "scr-down" : ""],
          [t("Não classif.", "Unclassified"), String(cur.flags.untagged), cur.flags.untagged ? "scr-down" : ""],
          [t("Sem preço", "No price"), String(cur.flags.unpriced), cur.flags.unpriced ? "scr-down" : ""],
        ]) : null);
    }
    function setTab(tab: Tab) {
      if (tab === prefs.tab) return;
      if (prefs.tab === "model" && !confirmLeave()) return;
      if (prefs.tab === "model" && dirty) { drafts = toDrafts(cur); dirty = false; }
      prefs.tab = tab;
      persist();
      draw();
    }
    const confirmLeave = () => !dirty || window.confirm(t("Descartar as alterações não salvas do modelo?", "Discard the model's unsaved changes?"));
    numberKeys(v, (n) => {
      if (n >= 1 && n <= 3 && cur) { setTab((["model", "drift", "rebal"] as Tab[])[n - 1]); return true; }
      const b = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`);
      if (b && !b.disabled) { setTimeout(() => b.click()); return true; }
      return false;
    });

    // ------------------------------------------------------------------ dialogs
    function newModel() {
      if (!confirmLeave()) return;
      const name = input("", { placeholder: t("ex.: Aposentadoria", "e.g. Retirement"), maxlength: "60" });
      const acct = select("", [["", t("Todas as contas", "All accounts")], ...((list?.accounts ?? []) as string[]).map((a): [string, string] => [a, a])]);
      const ex = check(t("Começar com o exemplo 40 / 30 / 10 / 10 / 10", "Start from the 40 / 30 / 10 / 10 / 10 example"), !(list?.models ?? []).length);
      docDialog(v, t("Novo modelo", "New model"), [
        field(t("Nome", "Name"), name), field(t("Conta do LEDGER", "LEDGER account"), acct), ex.row,
        el("div", { class: "dd-hint" }, t("Classes e alvos se editam depois na aba Modelo.", "Sleeves and targets are edited afterwards on the Model tab.")),
      ], [{ label: t("Criar", "Create"), primary: true, run: async () => {
        const r: any = await post("/api/alloc", { op: "create", model: { name: name.value, account: acct.value || null,
          sleeves: ex.box.checked ? k.draftPayload(k.exampleSleeves(lang())) : [] } });
        prefs.model = r.model.id;
        prefs.tab = "model";
        persist();
        void reload();
      } }, { label: t("Cancelar", "Cancel"), run: () => undefined }]);
    }
    function renameModel() {
      const name = input(cur?.model?.name ?? "", { maxlength: "60" });
      docDialog(v, t("Renomear modelo", "Rename model"), [field(t("Nome", "Name"), name)], [
        { label: t("Salvar", "Save"), primary: true, run: async () => { await post("/api/alloc", { op: "update", id: prefs.model, model: { name: name.value } }); void reload({ keepRebal: true }); } },
        { label: t("Cancelar", "Cancel"), run: () => undefined }]);
    }
    function deleteModel() {
      docDialog(v, t("Excluir modelo", "Delete model"), [
        el("div", {}, t(`Excluir "${cur?.model?.name}" com suas classes, marcações e histórico de alvos? O LEDGER não é alterado.`,
          `Delete "${cur?.model?.name}" with its sleeves, tags and target history? The LEDGER is not changed.`))],
      [{ label: t("Excluir", "Delete"), primary: true, run: async () => { await post("/api/alloc", { op: "delete", id: prefs.model }); prefs.model = null; persist(); void reload(); } },
        { label: t("Cancelar", "Cancel"), run: () => undefined }]);
    }

    // ------------------------------------------------------------------ the three tabs
    function draw() {
      drawHead();
      if (!list || !(list.models ?? []).length || !cur) return drawEmpty();
      v.status({ source: t("LEDGER · modelos ALOC", "LEDGER · ALOC models"), base: "BRL", badge: "manual", badgeText: "Manual" });
      v.subtitle(cur.model.name);
      if (prefs.tab === "drift") drawDrift();
      else if (prefs.tab === "rebal") drawRebal();
      else drawModel();
    }

    function drawEmpty() {
      v.subtitle("");
      fill(main, el("div", { class: "empty" },
        t("Nenhum modelo de alocação ainda. Crie um com as suas classes (ex.: 40% Ações, 30% Renda fixa, 10% Dólar, 10% Bitcoin, 10% Oportunidades) para ver o desvio da carteira do LEDGER e o rebalanceamento.",
          "No allocation model yet. Create one with your sleeves (e.g. 40% Equities, 30% Fixed income, 10% USD, 10% Bitcoin, 10% Opportunities) to see the LEDGER portfolio's drift and the rebalance."),
        el("div", { class: "ex" }, el("button", { type: "button", class: "btn sm primary", onclick: newModel }, t("Criar modelo", "Create model")))));
      v.setExport(() => ({ name: "aloc", header: [], rows: [] }));
      v.status({ source: "ALOC", badge: "manual", badgeText: "Manual" });
    }

    // ---- 1) Modelo
    function donut(): SVGSVGElement {
      const W = 220, cx = 110, cy = 110;
      const s = document.createElementNS(SVG_NS, "svg") as SVGSVGElement;
      s.setAttribute("viewBox", `0 0 ${W} ${W}`);
      s.setAttribute("class", "aloc-donut");
      s.setAttribute("role", "img");
      const add = (tag: string, a: Record<string, string | number>, text?: string) => {
        const e = document.createElementNS(SVG_NS, tag);
        for (const [x, y] of Object.entries(a)) e.setAttribute(x, String(y));
        if (text) e.textContent = text;
        s.append(e);
        return e;
      };
      const sl: any[] = cur.sleeves;
      const ring = (vals: number[], r0: number, r1: number, label: (i: number) => string) => {
        k.donutAngles(vals).forEach(([a0, a1], i) => {
          if (a1 - a0 < 1e-6) return;
          const p = add("path", { d: k.arcPath(cx, cy, r0, r1, a0, a1), fill: series(i), stroke: "var(--bg-panel)", "stroke-width": 1 });
          const tt = document.createElementNS(SVG_NS, "title");
          tt.textContent = label(i);
          p.append(tt);
        });
      };
      ring(sl.map((x) => x.target_pct), 76, 104, (i) => `${sl[i].name}: ${t("alvo", "target")} ${pctx(sl[i].target_pct)}`);
      const curVals = sl.map((x) => x.value ?? 0);
      if (cur.untagged_value) curVals.push(cur.untagged_value);
      if (curVals.some((x) => x > 0)) {
        ring(curVals, 44, 70, (i) => (i < sl.length ? `${sl[i].name}: ${t("atual", "current")} ${pctx(sl[i].current_pct)}` : `${t("Não classificado", "Unclassified")}: ${pctx(cur.untagged_pct)}`));
        // the unclassified slice is grey, not a series colour
        if (cur.untagged_value) (s.lastElementChild as SVGElement | null)?.setAttribute("fill", "var(--text-faint)");
      } else {
        add("circle", { cx, cy, r: 57, fill: "none", stroke: "var(--border)", "stroke-width": 26 });
      }
      add("text", { x: cx, y: cy - 4, "text-anchor": "middle", class: "aloc-dl" }, t("externo: alvo", "outer: target"));
      add("text", { x: cx, y: cy + 10, "text-anchor": "middle", class: "aloc-dl" }, t("interno: atual", "inner: current"));
      s.setAttribute("aria-label", t("Rosca: alvo (anel externo) e atual (anel interno) por classe", "Donut: target (outer ring) and current (inner ring) by sleeve"));
      return s;
    }

    function drawModel() {
      const L = lang();
      const problems = k.draftProblems(drafts, L);
      const sum = k.targetsSum(drafts);
      const byId = new Map<number, any>((cur.sleeves as any[]).map((s) => [s.id, s]));
      const touch = () => { dirty = true; saveErr = ""; drawModel(); };
      const numIn = (val: number | null, onset: (x: number | null) => void, cls = "") => {
        const i = input(val === null || val === undefined ? "" : k.fmtNum(val, L), { class: `field sm dd-in aloc-num ${cls}`.trim(), inputmode: "decimal" });
        i.addEventListener("change", () => { onset(k.parseNum(i.value, L)); touch(); });
        return i;
      };
      const rows = drafts.map((d, i) => {
        const live = d.id ? byId.get(d.id) : null;
        const name = input(d.name, { class: "field sm dd-in aloc-name", maxlength: "60" });
        name.addEventListener("change", () => { d.name = name.value; touch(); });
        const cls = select(d.asset_class ?? "", [["", "—"], ...((list.classes ?? []) as any[]).map((c): [string, string] => [c.key, L === "en" ? c.en : c.pt])]);
        cls.classList.add("aloc-cls");
        cls.addEventListener("change", () => { d.asset_class = cls.value || null; touch(); });
        const meth = select(d.method, k.METHODS.map((m): [string, string] => [m, t(...METHOD_LABEL[m])]));
        meth.addEventListener("change", () => { d.method = meth.value as k.Method; touch(); });
        const fixed = d.method === "FIXED";
        const mem = input(k.membersText(d.members, fixed, L), { class: "field sm dd-in aloc-mem",
          placeholder: fixed ? t("PETR4 50, VALE3 50 (vazio = só a classe)", "PETR4 50, VALE3 50 (empty = sleeve only)") : "PETR4, VALE3" });
        mem.addEventListener("change", () => {
          const r = k.parseMembersChecked(mem.value);
          d.members = r.members;
          if (r.bad.length) saveErr = t(`Não entendi: ${r.bad.join("; ")}`, `Could not read: ${r.bad.join("; ")}`);
          dirty = true;
          drawModel();
        });
        const opt = k.OPT_METHODS.includes(d.method);
        const optLine = opt && live && live.method === d.method ? el("div", { class: "aloc-sub" },
          live.needs_recalc ? el("span", { class: "down" }, t("pesos pendentes — recalcular", "weights pending — recalculate"))
            : `${(live.members as any[]).map((m) => `${m.ticker} ${num(m.weight_pct, 1)}%`).join(" · ")} · ${t("calculado", "computed")} ${dateTime(live.computed_at)} (${live.opt_window})`,
          " ", el("button", { type: "button", class: "btn sm ghost", disabled: dirty, title: dirty ? t("Salve antes de recalcular", "Save before recalculating") : undefined,
            onclick: () => void recalc(live.id) }, t("Recalcular", "Recalculate"))) : null;
        const rest = fixed && d.members.length ? 100 - d.members.reduce((a, m) => a + (m.weight_pct ?? 0), 0) : null;
        return el("tr", {},
          el("td", { class: "aloc-sw" }, el("span", { class: "aloc-dot", style: { background: series(i) } })),
          el("td", {}, name),
          el("td", {}, cls),
          el("td", { class: "n" }, numIn(d.target_pct, (x) => { d.target_pct = x; })),
          el("td", { class: "n" }, numIn(d.band_pct, (x) => { d.band_pct = x; })),
          el("td", {}, meth),
          el("td", { class: "aloc-memcell" }, mem, optLine,
            rest !== null && rest > 0.005 ? el("div", { class: "aloc-sub" }, t(`${k.fmtNum(rest, L)}% da classe sem ativo definido (aporte por classe)`, `${k.fmtNum(rest, L)}% of the sleeve without a member (sleeve-level money)`)) : null),
          el("td", { class: "n" }, live ? pctx(live.current_pct) : "—"),
          el("td", {}, el("button", { type: "button", class: "btn sm ghost", title: t("Remover classe", "Remove sleeve"), "aria-label": t("Remover classe", "Remove sleeve"),
            onclick: () => { drafts.splice(i, 1); touch(); } }, "×")));
      });
      const okSum = drafts.length > 0 && Math.abs(sum - 100) <= k.SUM_TOL;
      const editor = el("table", { class: "grid aloc-edit" },
        el("thead", {}, el("tr", {}, el("th", {}), el("th", {}, t("Classe", "Sleeve")), el("th", {}, t("Tipo de ativo", "Asset class")),
          el("th", { class: "n" }, t("Alvo %", "Target %")), el("th", { class: "n" }, t("Banda p.p.", "Band p.p.")), el("th", {}, t("Pesos", "Weights")),
          el("th", {}, t("Ativos (ticker peso)", "Members (ticker weight)")), el("th", { class: "n" }, t("Atual", "Current")), el("th", {}))),
        el("tbody", {}, ...rows),
        el("tfoot", {}, el("tr", {}, el("td", {}), el("td", { colspan: "2" },
          el("button", { type: "button", class: "btn sm", onclick: () => { drafts.push({ name: "", asset_class: null, target_pct: Math.max(0, Math.round((100 - sum) * 100) / 100), band_pct: k.DEFAULT_BAND, method: "FIXED", members: [] }); touch(); } }, t("+ Classe", "+ Sleeve"))),
        el("td", { class: `n ${okSum ? "up" : "down"}` }, `Σ ${k.fmtNum(sum, L)}%`), el("td", { colspan: "5" }))));
      const msgs = [...problems, ...(saveErr ? [saveErr] : [])];
      const bar = el("div", { class: "aloc-savebar" },
        el("button", { type: "button", class: "btn sm primary", disabled: !dirty || problems.length > 0, onclick: () => void saveDrafts() }, t("Salvar modelo", "Save model")),
        el("button", { type: "button", class: "btn sm", disabled: !dirty, onclick: () => { drafts = toDrafts(cur); dirty = false; saveErr = ""; drawModel(); } }, t("Descartar", "Discard")),
        dirty ? el("span", { class: "aloc-dirty" }, t("alterações não salvas", "unsaved changes")) : null,
        el("span", { class: "aloc-hint" }, t("A mudança de alvo vale a partir de hoje e entra no histórico (RMST mostra o alvo ao lado do peso).",
          "A target change takes effect today and goes into the history (RMST shows the target next to the weight).")));
      const legend = el("div", { class: "aloc-legend" }, ...(cur.sleeves as any[]).map((s, i) => el("div", {},
        el("span", { class: "aloc-dot", style: { background: series(i) } }), `${s.name} `, el("span", { class: "muted" }, `${pctx(s.target_pct, 1)} / ${pctx(s.current_pct, 1)}`))),
        cur.untagged_value ? el("div", {}, el("span", { class: "aloc-dot", style: { background: "var(--text-faint)" } }), `${t("Não classificado", "Unclassified")} `, el("span", { class: "muted" }, pctx(cur.untagged_pct, 1))) : null);
      const hist: any[] = cur.history ?? [];
      fill(main, el("div", { class: "aloc-model" },
        el("div", { class: "aloc-grid" },
          el("section", { class: "aloc-left" }, boxHead(null, t("Classes, alvos e ativos", "Sleeves, targets and members")), editor,
            msgs.length ? el("ul", { class: "aloc-problems down", role: "alert" }, ...msgs.map((m) => el("li", {}, m))) : null, bar),
          el("section", { class: "aloc-right" }, boxHead(null, t("Alvo × atual", "Target vs current")), donut(), legend)),
        el("section", {}, boxHead(null, t("Histórico de alvos", "Target history")),
          hist.length ? el("table", { class: "grid aloc-hist" }, el("thead", {}, el("tr", {}, el("th", {}, t("Vigente desde", "Effective from")), el("th", {}, t("Mudança", "Change")), el("th", {}, t("Alvos", "Targets")))),
            el("tbody", {}, ...hist.map((h) => el("tr", {}, el("td", {}, fmtDate(h.day)), el("td", { class: "muted" }, k.historyReason(h.reason, lang())),
              el("td", {}, (h.sleeves as any[]).map((s) => `${s.name} ${num(s.target_pct, 1)}%`).join(" · "))))))
            : el("div", { class: "muted aloc-pad" }, t("Sem alvos registrados ainda.", "No targets recorded yet.")))));
      v.setExport((): ExportData => ({ name: `aloc_modelo_${cur.model.id}`,
        header: [t("Classe", "Sleeve"), t("Tipo", "Class"), t("Alvo %", "Target %"), t("Banda p.p.", "Band p.p."), t("Método", "Method"), "Ticker", t("Peso na classe %", "Weight in sleeve %"), t("Alvo no modelo %", "Target in model %")],
        rows: (cur.sleeves as any[]).flatMap((s) => (s.members.length ? s.members : [null]).map((m: any) => [s.name, s.asset_class, s.target_pct, s.band_pct, s.method, m?.ticker ?? "", m?.weight_pct ?? null, m?.target_pct ?? null])) }));
    }

    async function saveDrafts() {
      try {
        const r: any = await post("/api/alloc", { op: "update", id: prefs.model, model: { sleeves: k.draftPayload(drafts) } });
        // optimiser sleeves this save left without weights (new method, window or members): computed now, as the user
        // asked by choosing the method and saving — the worker never does it on its own
        const pending = (r.model.sleeves as any[]).filter((s) => s.needs_recalc && s.members.length >= 2);
        for (const s of pending) {
          toast(t(`Calculando ${s.method} de ${s.name}…`, `Computing ${s.method} for ${s.name}…`));
          try { await post("/api/alloc", { op: "recalc", id: prefs.model, sleeve_id: s.id }, {}, { timeoutMs: 120_000 }); }
          catch (e) { toast(`${s.name}: ${bilingual(String((e as Error)?.message ?? e))}`, 8000); }
        }
        toast(t("Modelo salvo", "Model saved"));
        await reload();
      } catch (e) {
        if (aborted(e)) return;
        saveErr = bilingual(String((e as Error)?.message ?? e));
        drawModel();
      }
    }

    async function recalc(sleeveId: number) {
      toast(t("Recalculando pelo PORTOPT…", "Recalculating with PORTOPT…"));
      await act(() => post("/api/alloc", { op: "recalc", id: prefs.model, sleeve_id: sleeveId }, {}, { timeoutMs: 120_000 }), (r: any) => {
        const ex = Object.keys(r.optimiser?.excluded ?? {});
        if (ex.length) toast(t(`Fora do cálculo (peso 0): ${ex.join(", ")}`, `Left out (weight 0): ${ex.join(", ")}`), 8000);
        return reload();
      });
    }

    // ---- 2) Drift
    function bar(curPct: number | null, target: number, band: number, scale: number) {
      const x = (p: number) => `${Math.max(0, Math.min(100, (p / scale) * 100))}%`;
      const lo = Math.max(0, target - band), hi = target + band;
      const out = curPct !== null && Math.abs(curPct - target) > band + 1e-9;
      return el("div", { class: "aloc-bar", title: `${t("atual", "current")} ${pctx(curPct)} · ${t("alvo", "target")} ${pctx(target)} ± ${num(band, 1)} p.p.` },
        el("span", { class: "aloc-band", style: { left: x(lo), width: `calc(${x(hi)} - ${x(lo)})` } }),
        curPct !== null ? el("span", { class: `aloc-fill${out ? (curPct > target ? " over" : " under") : ""}`, style: { width: x(curPct) } }) : null,
        el("span", { class: "aloc-tick", style: { left: x(target) } }));
    }
    function tagPick(ticker: string, current: number | null | "excluded") {
      const sl: any[] = cur.sleeves;
      const label = current === "excluded" ? t("Fora do modelo", "Left out") : current ? (sl.find((s) => s.id === current)?.name ?? "?") : t("Marcar em…", "Tag to…");
      const send = (body: any) => void act(() => post("/api/alloc", { op: "tag", id: prefs.model, tags: [{ ticker, ...body }] }), () => reload({ keepRebal: true }));
      return pickField(label, () => [
        ...sl.map((s, i): MenuItem => ({ label: s.name, swatch: series(i), checked: current === s.id, run: () => send({ sleeve_id: s.id }) })),
        { label: t("Fora do modelo", "Leave out of the model"), sep: true, checked: current === "excluded", run: () => send({ exclude: true }) },
        ...(current !== null ? [{ label: t("Remover marcação", "Remove tag"), run: () => send({}) }] : []),
      ], "aloc-tagpick");
    }
    function drawDrift() {
      const L = lang();
      const sl: any[] = cur.sleeves;
      const scale = Math.max(1, ...sl.map((s) => Math.max(s.target_pct + s.band_pct, s.current_pct ?? 0)));
      const tags: Record<string, number | null> = cur.tags ?? {};
      const flagCell = (d: number | null, band: number) => {
        const c = k.driftClass(d, band);
        return el("td", { class: `aloc-flag ${c.flag ? c.cls : ""}` }, c.flag ? (d! > 0 ? t("⚑ acima da banda", "⚑ above band") : t("⚑ abaixo da banda", "⚑ below band")) : "");
      };
      const rows: HTMLElement[] = [];
      const exp: (string | number | null)[][] = [];
      sl.forEach((s, i) => {
        const c = k.driftClass(s.drift_pp, s.band_pct);
        rows.push(el("tr", { class: "aloc-srow" },
          el("td", {}, el("span", { class: "aloc-dot", style: { background: series(i) } }), s.name, s.unpriced?.length ? el("span", { class: "muted", title: s.unpriced.join(", ") }, t(` · ${s.unpriced.length} sem preço`, ` · ${s.unpriced.length} unpriced`)) : null),
          el("td", { class: "n" }, pctx(s.target_pct)), el("td", { class: "n" }, pctx(s.current_pct)),
          el("td", { class: `n ${c.cls}` }, k.fmtPP(s.drift_pp, L)), el("td", { class: `n ${c.cls}` }, num(s.drift_value)),
          el("td", { class: "n" }, `± ${num(s.band_pct, 1)}`), el("td", { class: "n" }, num(s.value)),
          el("td", { class: "aloc-barcell" }, bar(s.current_pct, s.target_pct, s.band_pct, scale)), flagCell(s.drift_pp, s.band_pct)));
        exp.push([s.name, null, s.target_pct, s.current_pct, s.drift_pp, s.drift_value, s.band_pct, s.value, s.out_of_band ? "1" : ""]);
        for (const m of s.members as any[]) {
          const mc = k.driftClass(m.drift_pp, m.band_pp);
          rows.push(el("tr", { class: "aloc-mrow", "data-sec": m.ticker },
            el("td", {}, el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run(`${m.ticker} DES`); } }, m.ticker),
              m.held ? null : el("span", { class: m.unpriced ? "down" : "muted" }, m.unpriced ? t(" · sem preço", " · no price") : t(" · não comprado", " · not held"))),
            el("td", { class: "n" }, pctx(m.target_pct)), el("td", { class: "n" }, pctx(m.current_pct)),
            el("td", { class: `n ${mc.cls}` }, k.fmtPP(m.drift_pp, L)), el("td", { class: `n ${mc.cls}` }, num(m.drift_value)),
            el("td", { class: "n muted" }, `± ${num(m.band_pp, 2)}`), el("td", { class: "n" }, num(m.value)),
            el("td", { class: "aloc-barcell" }, bar(m.current_pct, m.target_pct, m.band_pp, scale)), flagCell(m.drift_pp, m.band_pp)));
          exp.push([s.name, m.ticker, m.target_pct, m.current_pct, m.drift_pp, m.drift_value, m.band_pp, m.value, m.out_of_band ? "1" : ""]);
        }
        if (s.rest_target_pct > 0.005 || (s.others ?? []).length) {
          const r = s.rest;
          const rc = k.driftClass(r.drift_pp, s.band_pct * s.rest_pct / 100);
          rows.push(el("tr", { class: "aloc-mrow aloc-rest" },
            el("td", {}, s.members.length ? t("Resto da classe", "Rest of the sleeve") : t("Classe (sem ativos definidos)", "Sleeve (no members)"),
              (s.others ?? []).length ? el("span", { class: "muted" }, ` · ${(s.others as any[]).map((o) => o.ticker).join(", ")}`) : null),
            el("td", { class: "n" }, pctx(r.target_pct)), el("td", { class: "n" }, pctx(r.current_pct)),
            el("td", { class: `n ${rc.cls}` }, k.fmtPP(r.drift_pp, L)), el("td", { class: `n ${rc.cls}` }, num(r.drift_value)),
            el("td", { class: "n muted" }, `± ${num(s.band_pct * s.rest_pct / 100, 2)}`), el("td", { class: "n" }, num(r.value)),
            el("td", { class: "aloc-barcell" }, bar(r.current_pct, r.target_pct, s.band_pct * s.rest_pct / 100, scale)), el("td", {})));
          exp.push([s.name, t("(resto)", "(rest)"), r.target_pct, r.current_pct, r.drift_pp, r.drift_value, null, r.value, ""]);
        }
      });
      if (cur.untagged_value) {
        rows.push(el("tr", { class: "aloc-srow aloc-unt" }, el("td", {}, t("Não classificado", "Unclassified")), el("td", { class: "n" }, pctx(0)),
          el("td", { class: "n" }, pctx(cur.untagged_pct)), el("td", { class: "n down" }, k.fmtPP(cur.untagged_pct, L)), el("td", { class: "n down" }, num(cur.untagged_value)),
          el("td", {}), el("td", { class: "n" }, num(cur.untagged_value)), el("td", { class: "aloc-barcell" }, bar(cur.untagged_pct, 0, 0, scale)), el("td", { class: "aloc-flag down" }, t("⚑ classificar", "⚑ classify"))));
        exp.push([t("Não classificado", "Unclassified"), null, 0, cur.untagged_pct, cur.untagged_pct, cur.untagged_value, null, cur.untagged_value, ""]);
      }
      const table = el("table", { class: "grid aloc-drift" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Classe / ativo", "Sleeve / member")), el("th", { class: "n" }, t("Alvo", "Target")), el("th", { class: "n" }, t("Atual", "Current")),
          el("th", { class: "n" }, t("Desvio", "Drift")), el("th", { class: "n" }, t("Desvio R$", "Drift BRL")), el("th", { class: "n" }, t("Banda p.p.", "Band p.p.")),
          el("th", { class: "n" }, t("Valor R$", "Value BRL")), el("th", {}, t("Atual × alvo (faixa = banda)", "Current vs target (shade = band)")), el("th", {}))),
        el("tbody", {}, ...rows));
      const unt: any[] = cur.untagged ?? [];
      const sugg = k.acceptSuggestions(unt);
      const untBox = unt.length ? el("section", {}, boxHead(null, t(`Posições não classificadas (${unt.length})`, `Unclassified positions (${unt.length})`)),
        el("div", { class: "aloc-pad muted" }, t("Contam no total com alvo 0% e ficam fora do rebalanceamento. Marque cada uma numa classe ou deixe-a fora do modelo — nada é adivinhado.",
          "They count in the total with a 0% target and stay out of the rebalance. Tag each to a sleeve or leave it out of the model — nothing is guessed."),
          sugg.length ? el("button", { type: "button", class: "btn sm primary aloc-acc", onclick: () => void act(() => post("/api/alloc", { op: "tag", id: prefs.model, tags: sugg }), () => reload({ keepRebal: true })) },
            t(`Aceitar ${sugg.length} sugest${sugg.length > 1 ? "ões" : "ão"}`, `Accept ${sugg.length} suggestion${sugg.length > 1 ? "s" : ""}`)) : null),
        el("table", { class: "grid aloc-unt" }, el("thead", {}, el("tr", {}, el("th", {}, "Ticker"), el("th", { class: "n" }, t("Qtde", "Qty")), el("th", { class: "n" }, t("Valor R$", "Value BRL")),
          el("th", { class: "n" }, "%"), el("th", {}, t("Sugestão", "Suggestion")), el("th", {}, t("Classe", "Sleeve")))),
          el("tbody", {}, ...unt.map((u) => el("tr", { "data-sec": u.ticker }, el("td", {}, u.ticker), el("td", { class: "n" }, num(u.qty, u.qty % 1 ? 4 : 0)), el("td", { class: "n" }, num(u.value)),
            el("td", { class: "n" }, pctx(u.current_pct)), el("td", { class: "muted" }, u.suggest ? u.suggest.name : "—"), el("td", {}, tagPick(u.ticker, null))))))) : null;
      const tagged = Object.entries(tags);
      const tagBox = tagged.length ? el("section", {}, boxHead(null, t(`Marcações (${tagged.length})`, `Tags (${tagged.length})`)),
        el("table", { class: "grid aloc-unt" }, el("tbody", {}, ...tagged.map(([tk, sid]) => el("tr", {}, el("td", {}, tk),
          el("td", {}, tagPick(tk, sid === null ? "excluded" : sid)),
          el("td", { class: "muted" }, sid === null ? brl((cur.excluded as any[]).find((x) => x.ticker === tk)?.value) : "")))))) : null;
      const unp: any[] = cur.unpriced ?? [];
      const unpBox = unp.length ? el("section", {}, boxHead(null, t(`Sem preço (${unp.length}) — fora do total`, `No price (${unp.length}) — left out of the total`)),
        el("div", { class: "aloc-pad" }, ...unp.map((u) => el("div", { class: "muted" }, `${u.ticker} · ${num(u.qty, u.qty % 1 ? 4 : 0)} · ${bilingual(u.reason ?? "")}`)),
          el("button", { type: "button", class: "btn sm", onclick: () => void reload({ refresh: true }) }, t("Buscar preços", "Fetch prices")),
          el("div", { class: "aloc-hint" }, t("Tesouro Direto e CDB ainda não têm preço no terminal (fase F1 do escopo).", "Tesouro Direto and CDBs have no price in the terminal yet (scope phase F1).")))) : null;
      fill(main, el("div", { class: "aloc-driftpage" },
        kvStrip([
          [t("Total no modelo", "Total in the model"), brl(cur.total)],
          [t("Classificado", "Classified"), brl(cur.allocated)],
          [t("Maior desvio", "Largest drift"), cur.max_drift_pp === null ? null : `${num(cur.max_drift_pp)} p.p.`],
          [t("Fora da banda", "Out of band"), String(cur.flags.out_of_band), cur.flags.out_of_band ? "scr-down" : "scr-up"],
          cur.fx && Object.keys(cur.fx).length ? ["PTAX", Object.entries(cur.fx as Record<string, any>).map(([c, f]) => `${c} ${num(f.rate, 4)} (${fmtDate(f.date)})`).join(" · ")] : null,
        ]),
        table, untBox, tagBox, unpBox,
        el("div", { class: "aloc-note" }, bilingual(cur.note ?? ""))));
      v.setExport((): ExportData => ({ name: `aloc_drift_${cur.model.id}`,
        header: [t("Classe", "Sleeve"), "Ticker", t("Alvo %", "Target %"), t("Atual %", "Current %"), t("Desvio p.p.", "Drift p.p."), t("Desvio R$", "Drift BRL"), t("Banda p.p.", "Band p.p."), t("Valor R$", "Value BRL"), t("Fora da banda", "Out of band")],
        rows: exp }));
    }

    // ---- 3) Rebalancear
    async function runRebal() {
      const cash = k.parseNum(prefs.cash, lang()) ?? 0;
      rebalErr = "";
      rebal = null;
      fill(resultHost, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
      try {
        rebal = await api(`/api/alloc/${prefs.model}/rebalance?${k.rebalanceQuery(cash, prefs.mode, prefs.frac)}`, { signal: v.signal, timeoutMs: 120_000 });
      } catch (e) {
        if (aborted(e)) return;
        rebalErr = bilingual(String((e as Error)?.message ?? e));
      }
      drawRebal();
    }
    let resultHost = el("div");
    function drawRebal() {
      const L = lang();
      const cash = input(prefs.cash, { class: "field sm aloc-cash", inputmode: "decimal", placeholder: t("ex.: 5.000", "e.g. 5,000"), "aria-label": t("Aporte em R$", "New money in BRL") });
      cash.addEventListener("input", () => { prefs.cash = cash.value; persist(); });
      cash.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); void runRebal(); } });
      const seg = (opts: [string, string][], on: string, pick: (x: string) => void) => el("div", { class: "seg aloc-seg" },
        ...opts.map(([id, label]) => el("button", { type: "button", class: id === on ? "on" : "", "aria-pressed": String(id === on), onclick: () => { pick(id); drawRebal(); } }, label)));
      resultHost = el("div", { class: "aloc-result" });
      const controls = el("div", { class: "aloc-rbar" },
        el("label", { class: "aloc-l" }, t("Aporte R$", "New money BRL")), cash,
        seg([["contrib", t("Só aporte (sem vendas)", "New money only (no sells)")], ["full", t("Completo (compra e venda)", "Full (buys and sells)")]], prefs.mode, (x) => { prefs.mode = x as Prefs["mode"]; persist(); }),
        seg([["std", t("Lote padrão", "Round lots")], ["frac", t("Fracionário", "Odd lots")]], prefs.frac ? "frac" : "std", (x) => { prefs.frac = x === "frac"; persist(); }),
        el("button", { type: "button", class: "btn sm primary", disabled: !cur.model.valid, onclick: () => void runRebal() }, t("Calcular", "Compute")),
        cur.model.valid ? null : el("span", { class: "down" }, t("Modelo incompleto: ajuste a aba Modelo.", "Incomplete model: fix the Model tab.")));
      fill(main, el("div", { class: "aloc-rebal" }, controls, resultHost,
        rebal ? null : el("div", { class: "aloc-note" }, t("Somente leitura: nada é gravado no LEDGER. Registre as operações feitas no LEDGER.", "Read-only: nothing is written to the LEDGER. Record the trades you make in LEDGER."))));
      if (rebalErr) { fill(resultHost, el("div", { class: "err", role: "alert" }, rebalErr)); return; }
      if (!rebal) {
        fill(resultHost, el("div", { class: "muted aloc-pad" }, t("Informe o aporte e calcule. \"Só aporte\" compra o que está abaixo do alvo com o dinheiro novo; \"Completo\" também vende o que passou do alvo.",
          "Enter the new money and compute. \"New money only\" buys what is below target with it; \"Full\" also sells what is above target.")));
        v.setExport(() => ({ name: "aloc_rebalance", header: [], rows: [] }));
        return;
      }
      const rows: k.TradeRow[] = rebal.rows ?? [];
      const sm = rebal.summary;
      const actCls = (a: string) => (a === "BUY" ? "up" : a === "SELL" ? "down" : a === "NO_PRICE" ? "muted" : "");
      const trades = rows.length ? el("table", { class: "grid aloc-trades" },
        el("thead", {}, el("tr", {}, ...[t("Ação", "Action"), t("Classe", "Sleeve"), "Ticker", t("Qtde", "Qty"), t("Lote", "Lot"), t("Preço", "Price"),
          t("Valor R$", "Value BRL"), t("Alvo", "Target"), t("Depois", "After"), t("Lucro est. (IR)", "Est. gain (tax)")].map((h, i) => el("th", { class: i >= 3 ? "n" : "" }, h)))),
        el("tbody", {}, ...rows.map((r) => el("tr", { "data-sec": r.ticker ?? undefined },
          el("td", { class: actCls(r.action) }, k.actionLabel(r.action, L)), el("td", {}, r.sleeve),
          el("td", {}, r.ticker ?? el("span", { class: "muted", title: ((r as any).holders ?? []).join(", ") || undefined }, t("por classe", "sleeve-level"))),
          el("td", { class: "n" }, r.qty === null ? "—" : num(r.qty, r.qty % 1 ? 4 : 0)), el("td", { class: "n muted" }, r.lot === null ? "" : num(r.lot, r.lot % 1 ? 4 : 0)),
          el("td", { class: "n", title: r.price_brl !== null && r.currency !== "BRL" ? `R$ ${num(r.price_brl)}` : undefined }, r.price === null ? "—" : `${r.currency !== "BRL" ? `${r.currency} ` : ""}${num(r.price)}`),
          el("td", { class: `n ${actCls(r.action)}` }, r.value === null ? bilingual(r.reason ?? "—") : num(r.value)),
          el("td", { class: "n" }, pctx(r.target_pct)), el("td", { class: "n" }, pctx(r.after_pct)),
          el("td", { class: `n ${r.ir_flag ? "down" : ""}`, title: r.ir_flag ? t("venda com lucro estimado: pode haver IR", "sell at an estimated gain: income tax may apply") : undefined },
            r.gain_est === null ? "" : `${r.ir_flag ? "⚑ " : ""}${num(r.gain_est)}`)))))
        : el("div", { class: "muted aloc-pad" }, t("Nada a negociar: a carteira já está no alvo (ou o valor não compra um lote).", "Nothing to trade: the portfolio is on target (or the amount does not buy a lot)."));
      const sleeves = el("table", { class: "grid aloc-after" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Classe", "Sleeve")), el("th", { class: "n" }, t("Alvo", "Target")), el("th", { class: "n" }, t("Antes", "Before")),
          el("th", { class: "n" }, t("Depois", "After")), el("th", { class: "n" }, t("Desvio antes", "Drift before")), el("th", { class: "n" }, t("Desvio depois", "Drift after")))),
        el("tbody", {}, ...(rebal.sleeves as any[]).map((s) => {
          const b = k.driftClass(s.drift_before_pp, s.band_pct), a = k.driftClass(s.drift_after_pp, s.band_pct);
          return el("tr", {}, el("td", {}, s.name), el("td", { class: "n" }, pctx(s.target_pct)), el("td", { class: "n" }, pctx(s.before_pct)), el("td", { class: "n" }, pctx(s.after_pct)),
            el("td", { class: `n ${b.flag ? b.cls : ""}` }, k.fmtPP(s.drift_before_pp, L)), el("td", { class: `n ${a.flag ? a.cls : ""}` }, k.fmtPP(s.drift_after_pp, L)));
        })));
      const csv = () => k.tradesCsv(rows, L, cur.model.name);
      fill(resultHost,
        kvStrip([
          [t("Compras", "Buys"), brl(sm.buys)], [t("Vendas", "Sells"), brl(sm.sells)],
          sm.class_buys ? [t("Aportar por classe", "Sleeve-level buys"), brl(sm.class_buys)] : null,
          sm.class_sells ? [t("Reduzir por classe", "Sleeve-level trims"), brl(sm.class_sells)] : null,
          [t("Sobra", "Left over"), brl(sm.leftover)],
          [t("Maior desvio", "Largest drift"), `${num(sm.max_drift_before_pp)} → ${num(sm.max_drift_after_pp)} p.p.`],
          sm.ir_flags ? [t("Vendas com lucro (IR)", "Sells at a gain (tax)"), String(sm.ir_flags), "scr-down"] : null,
        ]),
        el("div", { class: "aloc-acts" },
          el("button", { type: "button", class: "btn sm", disabled: !rows.length, onclick: () => downloadCsv(csv(), [`ALOC ${cur.model.name}`, `${t("modo", "mode")} ${rebal.mode} · ${t("aporte", "cash")} ${rebal.cash} · ${rebal.as_of}`]) }, t("Exportar CSV", "Export CSV")),
          el("button", { type: "button", class: "btn sm", disabled: !rows.length, onclick: () => void navigator.clipboard?.writeText(toTsv(csv())).then(() => toast(t("Copiado", "Copied"))) }, t("Copiar", "Copy"))),
        boxHead(null, t("Operações (somente leitura)", "Trades (read-only)")), trades,
        boxHead(null, t("Classes antes e depois", "Sleeves before and after")), sleeves,
        ...(rebal.notes ?? []).map((n: string) => el("div", { class: "aloc-note" }, bilingual(n))),
        el("div", { class: "aloc-note" }, bilingual(rebal.note ?? "")));
      v.setExport(csv);
    }

    await reload();
  },
});
