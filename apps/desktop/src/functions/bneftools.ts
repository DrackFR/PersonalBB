// BNEF Tools: calculators on the user's own inputs (formulas in bnef-core.ts). Fields start blank and keep what was typed on this PC
// (pbb.bnef.tools); a button fills a field from real data only when pressed, and says which source and date it used.
import { api } from "../api";
import { num, t } from "../format";
import type { MenuItem } from "../menus";
import { pickField } from "../screen";
import { load as loadPref, save as savePref } from "../state";
import { el, fill, table, toast, type Col } from "../ui";
import { chart } from "./bnefchart";
import { arbitrage, breakEven, burn, carbonCost, crf, FUELS, lcoe, PAGES, parseNum, tco, UNITS, type LcoeIn, type Num, type TcoSide } from "./bnef-core";
import { errLine, L2, load, srcLine, type Screen } from "./bnefkit";

const KEY = "pbb.bnef.tools";
type Saved = Record<string, string>;
const all = (): Record<string, Saved> => loadPref<Record<string, Saved>>(KEY, {});

interface Form { host: HTMLElement; get(k: string): Num; set(k: string, v: string): void; raw(k: string): string; clear(): void }

/** Number fields in a two-column grid; `run` on every change. */
function form(tool: string, defs: [key: string, pt: string, en: string, unit: string, hint?: string][], run: () => void): Form {
  const vals: Saved = { ...(all()[tool] ?? {}) };
  const inputs = new Map<string, HTMLInputElement>();
  const keep = () => savePref(KEY, { ...all(), [tool]: vals });
  const mark = (i: HTMLInputElement) => i.classList.toggle("bad", !!i.value.trim() && parseNum(i.value) === null);
  const host = el("div", { class: "bnef-form" }, ...defs.map(([k, pt, en, unit, hint]) => {
    const i = el("input", { class: "field sm bnef-in", value: vals[k] ?? "", inputmode: "decimal", spellcheck: "false", "aria-label": t(pt, en), title: hint }) as HTMLInputElement;
    i.addEventListener("keydown", (e) => { e.stopPropagation(); });
    i.addEventListener("input", () => { vals[k] = i.value; mark(i); keep(); run(); });
    mark(i);
    inputs.set(k, i);
    return el("label", { class: "bnef-fld" }, el("span", { class: "bnef-dlbl" }, t(pt, en)), i, el("span", { class: "bnef-unit" }, unit));
  }));
  return {
    host,
    get: (k) => parseNum(inputs.get(k)?.value ?? ""),
    raw: (k) => vals[k] ?? "",
    set: (k, x) => { const i = inputs.get(k); if (i) { i.value = x; mark(i); } vals[k] = x; keep(); run(); },
    clear: () => { for (const [k, i] of inputs) { i.value = ""; mark(i); vals[k] = ""; } keep(); run(); },
  };
}
const h3 = (text: string) => el("div", { class: "bi-sh bnef-h" }, text);
const note = (text: string) => el("div", { class: "bnef-note" }, text);
const kv = (label: string, value: string, strong = false) => el("div", { class: `bnef-kv${strong ? " strong" : ""}` }, el("span", {}, label), el("span", {}, value));
const btn = (label: string, run: () => void, title?: string) => el("button", { type: "button", class: "btn sm", title, onclick: run }, label);
const need = () => note(t("Preencha os campos obrigatórios (*) com números válidos.", "Fill the required fields (*) with valid numbers."));
const usd = (x: number, d = 2) => num(x, d);
const back = (s: Screen) => el("div", { class: "bnef-links" }, ...PAGES.find((p) => p.id === "tools")!.subs.map((x) => el("button", { type: "button", class: `chip${s.where.sub === x.id ? " on" : ""}`, onclick: () => s.go({ page: "tools", sub: x.id }) }, t(x.pt, x.en))));

// ------------------------------------------------------------------ LCOE

function lcoeTool(s: Screen, host: HTMLElement) {
  const out = el("div", {}), ref = el("div", {});
  let fuelId = all().lcoe?.fuelId ?? "gas";
  const f = form("lcoe", [
    ["capex", "Investimento *", "Capex *", "US$/kW"], ["cf", "Fator de capacidade *", "Capacity factor *", "%"], ["wacc", "WACC *", "WACC *", "%"], ["life", "Vida útil *", "Life *", t("anos", "years")],
    ["fixed", "O&M fixo", "Fixed O&M", "US$/kW-a"], ["variable", "O&M variável", "Variable O&M", "US$/MWh"], ["degr", "Perda de produção", "Output loss", t("% a.a.", "% p.a.")],
    ["fuel", "Combustível", "Fuel", "US$/MMBtu"], ["eff", "Eficiência", "Efficiency", "% (PCI)", t("Poder calorífico inferior", "Lower heating value")], ["co2", "Preço do carbono", "Carbon price", "US$/t"],
  ], () => draw());
  const inputs = (): LcoeIn => ({ capex: f.get("capex"), fixed: f.get("fixed"), variable: f.get("variable"), fuel: f.get("fuel"), eff: f.get("eff"), cf: f.get("cf"), wacc: f.get("wacc"), life: f.get("life"), degr: f.get("degr"), co2: f.get("co2"),
    co2f: FUELS.find((x) => x.id === fuelId)?.kg ?? null });
  const pick = el("div", { class: "bnef-line" });
  const paintPick = () => fill(pick, el("span", { class: "bnef-dlbl" }, t("Fator de emissão do combustível", "Fuel emission factor")), pickField(`${t(...fuelName(fuelId))} (${num(FUELS.find((x) => x.id === fuelId)!.kg, 1)} kgCO₂/GJ)`, () => FUELS.map((x): MenuItem => ({ label: t(x.pt, x.en), checked: x.id === fuelId,
    run: () => { fuelId = x.id; savePref(KEY, { ...all(), lcoe: { ...(all().lcoe ?? {}), fuelId } }); paintPick(); draw(); } }))), btn(t("Limpar campos", "Clear fields"), () => f.clear()));
  function draw() {
    const i = inputs(), r = lcoe(i);
    if (!r) { fill(out, need()); s.setExport(null); return; }
    const dw = [-2, -1, 0, 1, 2], dc = [-10, -5, 0, 5, 10];
    const cell = (w: number, c: number) => lcoe({ ...i, wacc: i.wacc! + w, cf: i.cf! + c })?.lcoe ?? null;
    const grid = dc.map((c) => ({ c: `${num(i.cf! + c, 0)}%`, ...Object.fromEntries(dw.map((w) => [`w${w}`, cell(w, c)])) }));
    const cols: Col<any>[] = [{ key: "c", label: t("FC \\ WACC", "CF \\ WACC") }, ...dw.map((w): Col<any> => ({ key: `w${w}`, label: `${num(i.wacc! + w, 1)}%`, num: true, fmt: (x) => (x == null ? "—" : num(x, 1)) }))];
    fill(out, h3(t("Resultado", "Result")), el("div", { class: "bnef-kvs" }, kv("LCOE", `${usd(r.lcoe)} US$/MWh`, true), kv(t("Capital", "Capital"), usd(r.capital)), kv(t("O&M fixo", "Fixed O&M"), usd(r.fixed)), kv(t("O&M variável", "Variable O&M"), usd(r.variable)),
      kv(t("Combustível", "Fuel"), usd(r.fuel)), kv(t("Carbono", "Carbon"), usd(r.carbon)), kv(t("Geração", "Output"), `${num(r.mwhYear, 2)} MWh/kW-a`), kv(t("Fator de recuperação (CRF)", "Capital recovery factor"), `${num(r.crf * 100, 2)}%`)),
      h3(t("Sensibilidade (US$/MWh)", "Sensitivity (US$/MWh)")), table(grid as any[], cols, { kit: false, sortable: false }));
    s.setExport(() => ({ name: "BNEF_LCOE", header: ["item", "US$/MWh"], rows: [["LCOE", r.lcoe], ["capital", r.capital], ["fixed O&M", r.fixed], ["variable O&M", r.variable], ["fuel", r.fuel], ["carbon", r.carbon]] }));
  }
  paintPick();
  fill(host, back(s), h3(t("Calculadora de LCOE (custo nivelado, modelo)", "LCOE calculator (levelised cost, model)")), f.host, pick, out, ref,
    note(t("LCOE = (investimento + O&M fixo descontado) ÷ energia descontada + O&M variável + combustível + carbono. Taxas reais ou nominais conforme o WACC que você usar. Combustível e eficiência no PCI. Fatores de emissão: IPCC 2006.",
      "LCOE = (capex + discounted fixed O&M) ÷ discounted energy + variable O&M + fuel + carbon. Real or nominal according to the WACC you use. Fuel and efficiency on LHV. Emission factors: IPCC 2006.")));
  draw();
  load<any>(s, ref, "/api/bnef/series?id=owid:levelized-cost-of-energy&country=OWID_WRL", t("a referência da IRENA", "the IRENA reference"), (d) => {
    const rows = d.lines.map((l: any) => { const p = l.points; return { name: L2(l.label), last: p[p.length - 1][1] * 1000, year: p[p.length - 1][0].slice(0, 4), first: p[0][1] * 1000, y0: p[0][0].slice(0, 4), min: Math.min(...p.slice(-5).map((x: any) => x[1])) * 1000, max: Math.max(...p.slice(-5).map((x: any) => x[1])) * 1000 }; });
    const cols: Col<any>[] = [{ key: "name", label: t("Tecnologia", "Technology") }, { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => num(x, 1) }, { key: "year", label: t("Ano", "Year"), num: true }, { key: "min", label: t("Mín. 5 a", "5y min"), num: true, fmt: (x) => num(x, 1) },
      { key: "max", label: t("Máx. 5 a", "5y max"), num: true, fmt: (x) => num(x, 1) }, { key: "first", label: t("Primeiro", "First"), num: true, fmt: (x, r) => `${num(x, 1)} (${r.y0})` }];
    fill(ref, h3(t("Referência: LCOE médio mundial de projetos novos (US$/MWh)", "Reference: world weighted-average LCOE of new projects (US$/MWh)")), table(rows, cols, { kit: false }),
      srcLine({ source: `${d.source} — ${d.citation ?? "IRENA"}`, url: d.url, at: d.ingested_at, stale: d.stale }));
    s.status({ source: t("Seus dados (modelo); referência IRENA via OWID", "Your inputs (model); IRENA reference via OWID"), ingested: d.ingested_at, badge: "manual", badgeText: t("Modelo", "Model") });
  });
}
const fuelName = (id: string): [string, string] => { const x = FUELS.find((y) => y.id === id) ?? FUELS[0]; return [x.pt, x.en]; };

// ------------------------------------------------------------------ storage arbitrage

function storageTool(s: Screen, host: HTMLElement) {
  const out = el("div", {}), bar = el("div", { class: "bnef-line" });
  let sub = all().storage?.sub ?? "SE", months = Number(all().storage?.months ?? "2") || 2;
  let data: any = null;
  const f = form("storage", [
    ["hours", "Duração *", "Duration *", t("h (1 a 12)", "h (1 to 12)")], ["eff", "Eficiência ida e volta *", "Round-trip efficiency *", "%"], ["cost", "Custo por MWh vendido", "Cost per MWh sold", "R$/MWh", t("Degradação, O&M, encargos", "Wear, O&M, charges")],
    ["capex", "Investimento", "Capex", "R$/kWh"], ["wacc", "WACC", "WACC", "%"], ["life", "Vida útil", "Life", t("anos", "years")],
  ], () => draw());
  const keep = (k: string, x: string) => savePref(KEY, { ...all(), storage: { ...(all().storage ?? {}), [k]: x } });
  const paintBar = () => fill(bar, el("span", { class: "bnef-dlbl" }, t("Submercado", "Submarket")), pickField(sub, () => ["SE", "S", "NE", "N"].map((x): MenuItem => ({ label: x, checked: x === sub, run: () => { sub = x; keep("sub", x); paintBar(); draw(); } }))),
    el("span", { class: "bnef-dlbl" }, t("PLD dos últimos", "PLD of the last")), pickField(t(`${months} meses`, `${months} months`), () => [1, 2, 3, 6].map((m): MenuItem => ({ label: t(`${m} meses`, `${m} months`), checked: m === months, run: () => { months = m; keep("months", String(m)); paintBar(); fetchPld(); } }))),
    btn(t("Limpar campos", "Clear fields"), () => f.clear()));
  const fetchPld = () => load<any>(s, out, `/api/bnef/grid?part=pld&months=${months}`, "PLD (CCEE)", (d) => { data = d; draw(); });
  function draw() {
    if (!data) return;
    s.status({ source: t("CCEE (PLD real) + seus dados (modelo)", "CCEE (real PLD) + your inputs (model)"), base: `${sub} · R$/MW`, ingested: data.ingested_at, badge: "manual", badgeText: t("Modelo", "Model") });
    const hours = f.get("hours"), eff = f.get("eff");
    const src = srcLine({ source: `CCEE, PLD ${sub}`, url: data.url, at: data.ingested_at, stale: data.stale });
    if (hours === null || eff === null || !Number.isInteger(hours) || hours < 1 || hours > 12 || !(eff > 0 && eff <= 100)) { fill(out, need(), src); s.setExport(null); return; }
    const r = arbitrage(data.days, sub, hours, eff / 100, f.get("cost") ?? 0);
    if (!r) { fill(out, note(t("Sem dias completos de PLD neste submercado.", "No complete PLD day for this submarket.")), src); return; }
    const capex = f.get("capex"), wacc = f.get("wacc"), life = f.get("life");
    const k = wacc !== null && life !== null ? crf(wacc / 100, life) : null;
    const cost = capex !== null && k !== null ? capex * 1000 * hours * k : null;       // R$ per MW and year
    const be = k ? r.annual / (k * 1000 * hours) : null;                               // R$/kWh that the spread alone would pay
    fill(out, h3(t(`Resultado por MW de potência (${r.days.length} dias)`, `Result per MW of power (${r.days.length} days)`)), el("div", { class: "bnef-kvs" },
      kv(t("Margem do período", "Margin of the period"), `${num(r.total, 0)} R$/MW`, true), kv(t("Por dia", "Per day"), `${num(r.perDay, 2)} R$/MW`), kv(t("Anualizada (× 365)", "Annualised (× 365)"), `${num(r.annual, 0)} R$/MW-a`),
      kv(t("Dias com ciclo", "Days cycled"), `${r.cycled} / ${r.days.length}`), kv(t("Preço médio de carga", "Average charge price"), r.buy === null ? "—" : `${num(r.buy, 2)} R$/MWh`), kv(t("Preço médio de descarga", "Average discharge price"), r.sell === null ? "—" : `${num(r.sell, 2)} R$/MWh`),
      kv(t("Custo anual do investimento", "Yearly capital cost"), cost === null ? "—" : `${num(cost, 0)} R$/MW-a`), kv(t("Investimento que a margem paga", "Capex the margin pays for"), be === null ? "—" : `${num(be, 0)} R$/kWh`)),
      chart(s.v, { kind: "bar", lines: [{ key: "pnl", label: ["Margem do dia", "Daily margin"], points: r.days.map((x) => [x.day, x.profit]) }], unit: "R$/MW", digits: 0, freq: "D", height: 170 }),
      r.skipped ? note(t(`${r.skipped} dias sem as 24 horas foram ignorados.`, `${r.skipped} days without the 24 hours were left out.`)) : null, src);
    s.setExport(() => ({ name: `BNEF_STORAGE_${sub}`, header: [t("Dia", "Day"), "R$/MW", t("Carga", "Charge"), t("Descarga", "Discharge")], rows: r.days.map((x) => [x.day, x.profit, x.buy, x.sell]) }));
    s.status({ source: t("CCEE (PLD real) + seus dados (modelo)", "CCEE (real PLD) + your inputs (model)"), base: `${sub} · R$/MW`, published: r.days[r.days.length - 1].day, ingested: data.ingested_at, badge: "manual", badgeText: t("Modelo", "Model") });
  }
  paintBar();
  fill(host, back(s), h3(t("Arbitragem com bateria no PLD (modelo)", "Storage arbitrage on the PLD (model)")), f.host, bar, out,
    note(t("Um ciclo por dia com previsão perfeita: carrega 1 MW nas horas mais baratas antes do corte e vende 1 MW × eficiência nas mais caras depois dele; dias com prejuízo não são ciclados. É um teto: ignora tarifas de uso, impostos e receitas de potência.",
      "One cycle a day with perfect foresight: charges 1 MW in the cheapest hours before the cut and sells 1 MW × efficiency in the dearest after it; losing days are not cycled. It is a ceiling: grid charges, taxes and capacity revenue are left out.")));
  fetchPld();
}

// ------------------------------------------------------------------ EV TCO

function tcoTool(s: Screen, host: HTMLElement) {
  const out = el("div", {}), src = el("div", {});
  const f = form("tco", [
    ["km", "Rodagem *", "Distance *", "km/a"], ["years", "Período *", "Period *", t("anos", "years")], ["rate", "Taxa de desconto", "Discount rate", t("% a.a.", "% p.a.")],
    ["evPrice", "Elétrico: preço *", "EV: price *", "R$"], ["evUse", "Elétrico: consumo *", "EV: use *", "kWh/100 km"], ["evEnergy", "Elétrico: energia *", "EV: electricity *", "R$/kWh"], ["evUpkeep", "Elétrico: manutenção", "EV: upkeep", "R$/a"], ["evResale", "Elétrico: revenda", "EV: resale", "%"],
    ["icePrice", "Combustão: preço *", "Combustion: price *", "R$"], ["iceUse", "Combustão: consumo *", "Combustion: use *", "l/100 km"], ["iceEnergy", "Combustão: combustível *", "Combustion: fuel *", "R$/l"], ["iceUpkeep", "Combustão: manutenção", "Combustion: upkeep", "R$/a"], ["iceResale", "Combustão: revenda", "Combustion: resale", "%"],
  ], () => draw());
  const side = (p: "ev" | "ice"): TcoSide => ({ price: f.get(`${p}Price`), use: f.get(`${p}Use`), energy: f.get(`${p}Energy`), upkeep: f.get(`${p}Upkeep`), resale: f.get(`${p}Resale`) });
  function draw() {
    const i = { km: f.get("km"), years: f.get("years"), rate: f.get("rate"), ev: side("ev"), ice: side("ice") };
    const a = tco(i, "ev"), b = tco(i, "ice");
    if (!a || !b) { fill(out, need()); s.setExport(null); return; }
    const rows = ([["purchase", "Compra", "Purchase"], ["energy", "Energia", "Energy"], ["upkeep", "Manutenção", "Upkeep"], ["resale", "Revenda (−)", "Resale (−)"], ["total", "Total", "Total"], ["perKm", "Por km", "Per km"]] as const)
      .map(([k, pt, en]) => ({ k: t(pt, en), ev: a[k], ice: b[k], d: a[k] - b[k], digits: k === "perKm" ? 3 : 0 }));
    const cols: Col<any>[] = [{ key: "k", label: t("Valor presente (R$)", "Present value (R$)") }, { key: "ev", label: t("Elétrico", "EV"), num: true, fmt: (x, r) => num(x, r.digits) }, { key: "ice", label: t("Combustão", "Combustion"), num: true, fmt: (x, r) => num(x, r.digits) }, { key: "d", label: t("Diferença", "Difference"), num: true, fmt: (x, r) => num(x, r.digits) }];
    const be = breakEven(i);
    fill(out, h3(t("Resultado", "Result")), table(rows, cols, { kit: false, sortable: false }),
      note(be === null ? t("O elétrico não se paga em 25 anos (sem contar a revenda).", "The EV does not pay off within 25 years (resale left out).") : t(`O elétrico se paga no ano ${be} (sem contar a revenda).`, `The EV pays off in year ${be} (resale left out).`)));
    s.setExport(() => ({ name: "BNEF_TCO", header: ["item", "EV", "ICE"], rows: rows.map((r) => [r.k, r.ev, r.ice]) }));
  }
  const anp = async () => {
    fill(src, el("span", { class: "bnef-wait" }, t("buscando a ANP…", "reading ANP…")));
    try {
      const d = await api<any>("/api/alt/anp?uf=BR&years=1", { signal: s.v.signal, timeoutMs: 90_000 });
      const g = d.latest?.GASOLINA;
      if (!g) throw new Error(t("a ANP não trouxe o preço da gasolina", "ANP brought no gasoline price"));
      f.set("iceEnergy", num(g.price, 3));
      fill(src, srcLine({ source: d.fixture ? "FIXTURE" : `ANP: ${t("gasolina comum, Brasil, semana de", "regular gasoline, Brazil, week of")} ${g.week}`, url: d.meta?.url, at: d.meta?.fetched_at, stale: d.meta?.stale }));
    } catch (e) { if ((e as any)?.name !== "AbortError") fill(src, errLine(e, anp)); }
  };
  fill(host, back(s), h3(t("Custo total do carro elétrico (modelo)", "EV total cost of ownership (model)")), f.host,
    el("div", { class: "bnef-line" }, btn(t("Usar gasolina da ANP", "Use ANP gasoline"), () => void anp(), t("Média nacional da última semana", "National average of the last week")), btn(t("Limpar campos", "Clear fields"), () => f.clear())), src, out,
    note(t("Preço + energia e manutenção descontadas − revenda descontada. Impostos, seguro e recarga em casa entram na manutenção, se você quiser.", "Price + discounted energy and upkeep − discounted resale. Put taxes, insurance and a home charger in upkeep if you want them.")));
  draw();
  s.status({ source: t("Seus dados (modelo)", "Your inputs (model)"), badge: "manual", badgeText: t("Modelo", "Model") });
}

// ------------------------------------------------------------------ emissions and carbon cost

function emissionsTool(s: Screen, host: HTMLElement) {
  const out = el("div", {}), elec = el("div", {}), bar = el("div", { class: "bnef-line" });
  let fuel = all().emissions?.fuel ?? "diesel", unit = all().emissions?.unit ?? "t", code = all().emissions?.country ?? loadPref<string>("pbb.bnef.country", "BRA");
  const keep = (k: string, x: string) => savePref(KEY, { ...all(), emissions: { ...(all().emissions ?? {}), [k]: x } });
  const f = form("emissions", [["qty", "Quantidade *", "Quantity *", ""], ["mwh", "Eletricidade", "Electricity", "MWh"]], () => { draw(); drawElec(); });
  const paintBar = () => fill(bar, el("span", { class: "bnef-dlbl" }, t("Combustível", "Fuel")), pickField(t(...fuelName(fuel)), () => FUELS.map((x): MenuItem => ({ label: t(x.pt, x.en), checked: x.id === fuel, run: () => { fuel = x.id; keep("fuel", x.id); paintBar(); draw(); } }))),
    el("span", { class: "bnef-dlbl" }, t("Unidade", "Unit")), pickField(unit, () => UNITS.map((x): MenuItem => ({ label: x.label, checked: x.id === unit, run: () => { unit = x.id; keep("unit", x.id); paintBar(); draw(); } }))), btn(t("Limpar campos", "Clear fields"), () => f.clear()));
  function draw() {
    const r = burn(fuel, f.get("qty"), unit), x = FUELS.find((y) => y.id === fuel) ?? FUELS[0];
    fill(out, r ? el("div", { class: "bnef-kvs" }, kv(t("Emissão", "Emission"), `${num(r.t, 3)} tCO₂`, true), kv(t("Energia", "Energy"), `${num(r.gj, 2)} GJ`), kv(t("Fator", "Factor"), `${num(x.kg, 1)} kgCO₂/GJ`), kv(t("Poder calorífico", "Heating value"), `${num(x.gj, 1)} GJ/t`)) : need());
    s.setExport(r ? () => ({ name: "BNEF_EMISSIONS", header: ["fuel", "quantity", "unit", "GJ", "tCO2"], rows: [[x.en, f.get("qty"), unit, r.gj, r.t]] }) : null);
  }
  let grid: any = null;
  function drawElec() {
    if (!grid) return;
    const l = grid.lines[0], p = l?.points[l.points.length - 1], q = f.get("mwh");
    const pickC = pickField(L2(l?.label) || code, () => grid.all.map((c: any): MenuItem => ({ label: L2(c.label), checked: c.id === code, run: () => { code = c.id; keep("country", c.id); fetchElec(); } })));
    fill(elec, h3(t("Eletricidade da rede", "Grid electricity")), el("div", { class: "bnef-line" }, el("span", { class: "bnef-dlbl" }, t("País", "Country")), pickC),
      p ? el("div", { class: "bnef-kvs" }, kv(t("Intensidade", "Intensity"), `${num(p[1], 0)} gCO₂e/kWh (${p[0].slice(0, 4)})`), kv(t("Emissão", "Emission"), q === null ? "—" : `${num((q * p[1]) / 1000, 3)} tCO₂e`, true)) : null,
      grid.note ? note(L2(grid.note)) : null, srcLine({ source: `${grid.source} — ${grid.citation ?? ""}`, url: grid.url, at: grid.ingested_at, stale: grid.stale }));
  }
  const fetchElec = () => load<any>(s, elec, `/api/bnef/series?id=owid:carbon-intensity-electricity&country=${code}`, t("a intensidade da rede", "grid intensity"), async (d) => {
    const c = grid?.all ?? (await api<any>("/api/bnef/data?topic=minerals", { signal: s.v.signal, timeoutMs: 60_000 }).catch(() => null))?.countries ?? [];
    if (!s.alive()) return;
    grid = { ...d, all: c };
    drawElec();
  });
  paintBar();
  fill(host, back(s), h3(t("Conversor de emissões", "Emissions converter")), bar, f.host, out, elec,
    note(t("Combustão: fatores padrão de CO₂ das Diretrizes do IPCC 2006, vol. 2 (tabelas 1.2 e 2.2, PCI); não inclui CH₄, N₂O nem emissões a montante.", "Combustion: default CO₂ factors of the 2006 IPCC Guidelines, vol. 2 (tables 1.2 and 2.2, LHV); CH₄, N₂O and upstream emissions are not included.")));
  draw();
  fetchElec();
  s.status({ source: "IPCC 2006; OWID", badge: "manual", badgeText: t("Modelo", "Model") });
}

function carbonTool(s: Screen, host: HTMLElement) {
  const out = el("div", {}), ref = el("div", {});
  const f = form("carbon", [["price", "Preço do carbono *", "Carbon price *", t("por tCO₂ (sua moeda)", "per tCO₂ (your currency)")], ["gas", "Eficiência: gás", "Efficiency: gas", "% (PCI)"], ["coal", "Eficiência: carvão", "Efficiency: coal", "% (PCI)"], ["diesel", "Eficiência: diesel", "Efficiency: diesel", "% (PCI)"], ["fueloil", "Eficiência: óleo", "Efficiency: fuel oil", "% (PCI)"], ["lignite", "Eficiência: linhito", "Efficiency: lignite", "% (PCI)"]], () => draw());
  function draw() {
    const price = f.get("price");
    const rows = ["gas", "coal", "lignite", "diesel", "fueloil"].map((id) => ({ id, name: t(...fuelName(id)), eff: f.get(id), r: carbonCost(id, f.get(id), price) }));
    if (price === null) { fill(out, need()); s.setExport(null); return; }
    const cols: Col<any>[] = [{ key: "name", label: t("Combustível", "Fuel") }, { key: "eff", label: t("Eficiência %", "Efficiency %"), num: true, fmt: (x) => (x === null ? "—" : num(x, 1)) }, { key: "t", label: "tCO₂/MWh", num: true, fmt: (_, r) => (r.r ? num(r.r.t, 3) : "—"), raw: (r) => r.r?.t }, { key: "c", label: t("Custo por MWh", "Cost per MWh"), num: true, fmt: (_, r) => (r.r ? num(r.r.cost, 2) : "—"), raw: (r) => r.r?.cost }];
    fill(out, h3(t("Custo de carbono na geração", "Carbon cost of generation")), table(rows, cols, { kit: false, sortable: false }));
    s.setExport(() => ({ name: "BNEF_CARBON", header: ["fuel", "efficiency %", "tCO2/MWh", "cost/MWh"], rows: rows.map((r) => [r.name, r.eff, r.r?.t ?? null, r.r?.cost ?? null]) }));
  }
  fill(host, back(s), h3(t("Custo de carbono por MWh", "Carbon cost per MWh")), f.host, el("div", { class: "bnef-line" }, btn(t("Limpar campos", "Clear fields"), () => f.clear())), out, ref, note(t("tCO₂/MWh = 3,6 GJ ÷ eficiência × fator do IPCC 2006.", "tCO₂/MWh = 3.6 GJ ÷ efficiency × IPCC 2006 factor.")));
  draw();
  load<any>(s, ref, "/api/bnef/series?id=owid:emissions-weighted-carbon-price&country=OWID_EU27,GBR,CHN,CAN,OWID_WRL", t("os preços de carbono", "carbon prices"), (d) => {
    const rows = d.lines.filter((l: any) => l.points.length).map((l: any) => ({ name: L2(l.label), year: l.points[l.points.length - 1][0].slice(0, 4), value: l.points[l.points.length - 1][1] }));
    const cols: Col<any>[] = [{ key: "name", label: t("Região", "Region") }, { key: "value", label: "US$/tCO₂", num: true, fmt: (x) => num(x, 2) }, { key: "year", label: t("Ano", "Year"), num: true }];
    fill(ref, h3(t("Referência: preço médio pago por todas as emissões (clique usa o valor)", "Reference: average price over all emissions (click uses the value)")), table(rows, cols, { kit: false, onRow: (r) => { f.set("price", num(r.value, 2)); toast(t(`Preço de ${r.name}, ${r.year}`, `Price of ${r.name}, ${r.year}`)); } }),
      srcLine({ source: `${d.source} — ${d.citation ?? ""}`, url: d.url, at: d.ingested_at, stale: d.stale }));
    s.status({ source: t("Seus dados (modelo); IPCC 2006; OWID", "Your inputs (model); IPCC 2006; OWID"), ingested: d.ingested_at, badge: "manual", badgeText: t("Modelo", "Model") });
  });
}

export function buildTool(s: Screen, host: HTMLElement): void {
  ({ lcoe: lcoeTool, storage: storageTool, tco: tcoTool, emissions: emissionsTool, carbon: carbonTool } as Record<string, (a: Screen, b: HTMLElement) => void>)[s.where.sub]?.(s, host);
}
