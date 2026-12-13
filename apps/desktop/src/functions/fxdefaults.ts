// XDF: default price sources of the FX screens (spot feed and forward source). XODF: defaults of the derivative screens
// (forward source and rate curve family). Both are stored in this device's settings; FRD reads spot / forward, FXFA
// reads forward and family.
import "./altdata.css";
import "./fxfix.css";
import { register } from "../command";
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, table, tableExport, toast, type Col } from "../ui";
import { card, chip, note } from "./altdata";
import { loadQuotes } from "./frd";
import { DEFAULTS_KEY, type FxDefaults } from "./fxderiv";

const FRD_KEY = "pbb.frd";

const FORWARD = (): [string, string, string][] => [
  ["AUTO", t("Automática", "Auto"), t("B3 para USDBRL, senão CME, NDF da DTCC, senão paridade coberta", "B3 for USDBRL, else CME, DTCC NDFs, else covered parity")],
  ["CIP", t("Paridade coberta", "Covered parity"), t("Curvas das duas moedas com a base negociada", "Both currencies' curves with the traded basis")],
  ["CME", "CME", t("Futuros de câmbio (Yahoo, ~10 min de atraso)", "FX futures (Yahoo, ~10 min delayed)")],
  ["SDR", t("NDF (DTCC)", "NDF (DTCC)"), t("Negócios de NDF reportados", "Reported NDF trades")],
  ["B3", "B3", t("Curva de dólar de referência (só USDBRL)", "Reference dollar curve (USDBRL only)")],
];
const FAMILY = (): [string, string, string][] => [
  ["AUTO", t("Automática", "Auto"), t("A mais profunda que as duas moedas têm", "The deepest both currencies have")],
  ["OIS", "OIS", t("Swaps indexados ao overnight (DTCC; DI para BRL)", "Overnight index swaps (DTCC; DI for BRL)")],
  ["GOV", t("Títulos públicos", "Government"), t("Curvas soberanas", "Sovereign curves")],
  ["MM", t("Juro básico + interbancário", "Policy + interbank"), t("BIS e OCDE mensais", "BIS and monthly OECD")],
];

const current = () => {
  const frd = load<Record<string, unknown>>(FRD_KEY, {}), own = load<FxDefaults>(DEFAULTS_KEY, {});
  return { spot: (frd.spot as string) ?? "COMP", forward: own.forward ?? (frd.fwd as string) ?? "AUTO", family: own.family ?? "AUTO" };
};

function setForward(forward: string) {
  save(DEFAULTS_KEY, { ...load<FxDefaults>(DEFAULTS_KEY, {}), forward: forward === "CIP" ? "AUTO" : forward });
  save(FRD_KEY, { ...load<Record<string, unknown>>(FRD_KEY, {}), fwd: forward });
}

function choices(list: [string, string, string][], chosen: string, set: (k: string) => void) {
  const rows = list.map(([key, label, what]) => ({ key, label, what }));
  const cols: Col<any>[] = [
    { key: "label", label: t("Opção", "Choice"), fmt: (x, r) => chip(x, r.key === chosen, () => set(r.key)) },
    { key: "what", label: t("O que é", "What it is") },
  ];
  return table(rows, cols, { fit: true });
}

async function xdf(v: View) {
  const c = current();
  const redraw = () => void xdf(v);
  v.tool.replaceChildren(chip(t("Preços (XDF)", "Pricing (XDF)"), true, () => {}), chip(t("Derivativos (XODF)", "Derivatives (XODF)"), false, () => v.run("XODF")));
  const spotBox = el("div", { class: "fxx-rows" }, note(t("carregando as fontes de EURUSD…", "loading EURUSD feeds…")));
  const body = el("div", { class: "alt-root" },
    card(t("Fonte do spot no FRD", "Spot source in FRD"), spotBox),
    card(t("Fonte do termo (FRD e FXFA)", "Forward source (FRD and FXFA)"),
      choices(FORWARD(), c.forward, (k) => { setForward(k); toast(t("Padrão salvo", "Default saved")); redraw(); })),
    note(t("Os padrões ficam neste computador. Cada tela ainda deixa trocar a fonte na hora. Uma fonte sem dados para o par cai na automática.",
      "Defaults are kept on this computer. Every screen still lets you change the source. A source without data for a pair falls back to automatic.")));
  fill(v.body, body);
  v.setExport(() => tableExport("fx_defaults", [c], [{ key: "spot", label: "spot" }, { key: "forward", label: "forward" }, { key: "family", label: "family" }]));
  v.status({ source: t("Preferências locais", "Local settings") });
  const pickSpot = (code: string) => {
    save(FRD_KEY, { ...load<Record<string, unknown>>(FRD_KEY, {}), spot: code });
    toast(t("Padrão salvo", "Default saved"));
    redraw();
  };
  let feeds: { code: string; name: string; source: string }[] = [];
  try {
    const q = await loadQuotes("EUR", "USD");
    feeds = q.rows.filter((r) => r.kind !== "sdr" && !r.parent && (r.last != null || (r.bid != null && r.ask != null)));
  } catch (e) {
    spotBox.append(note((e as Error).message, "alt-err"));
  }
  if (v.signal.aborted) return;
  const rows = [{ code: "COMP", name: t("Composto (mediana das fontes ao vivo)", "Composite (median of the live feeds)"), source: "" }, ...feeds];
  fill(spotBox, table(rows, [
    { key: "code", label: t("Código", "Code"), fmt: (x: string) => chip(x, x === c.spot, () => pickSpot(x)) },
    { key: "name", label: t("Fonte", "Source") },
    { key: "source", label: t("Origem", "From") },
  ], { fit: true }), c.spot !== "COMP" && !feeds.some((f) => f.code === c.spot) ? note(t(`${c.spot} não cota EURUSD agora`, `${c.spot} does not quote EURUSD now`), "alt-err") : null);
}

async function xodf(v: View) {
  const c = current();
  const redraw = () => void xodf(v);
  v.tool.replaceChildren(chip(t("Preços (XDF)", "Pricing (XDF)"), false, () => v.run("XDF")), chip(t("Derivativos (XODF)", "Derivatives (XODF)"), true, () => {}));
  fill(v.body, el("div", { class: "alt-root" },
    card(t("Curvas de juros da paridade (FXFA)", "Rate curves of covered parity (FXFA)"),
      choices(FAMILY(), c.family, (k) => { save(DEFAULTS_KEY, { ...load<FxDefaults>(DEFAULTS_KEY, {}), family: k }); toast(t("Padrão salvo", "Default saved")); redraw(); })),
    card(t("Fonte do forward (FRD e FXFA)", "Forward source (FRD and FXFA)"),
      choices(FORWARD(), c.forward, (k) => { setForward(k); toast(t("Padrão salvo", "Default saved")); redraw(); })),
    note(t("As opções de câmbio (OVML) escolhem a própria superfície de volatilidade na tela; estes padrões valem para forwards e paridade.",
      "FX options (OVML) choose their volatility surface on the screen; these defaults apply to forwards and covered parity."))));
  v.setExport(() => tableExport("fx_derivative_defaults", [c], [{ key: "forward", label: "forward" }, { key: "family", label: "family" }]));
  v.status({ source: t("Preferências locais", "Local settings") });
}

register({
  name: "XDF",
  title: ["Padrões de preço de câmbio", "FX pricing defaults"],
  usage: "XDF",
  examples: ["XDF"],
  help: [
    "Escolhe as fontes padrão do câmbio: de onde vem o spot (composto ou uma fonte do ALLQ) e o forward (automático, paridade, CME, NDF da DTCC ou B3) no FRD e no FXFA.",
    "Picks the default FX sources: where the spot comes from (composite or one ALLQ feed) and the forward (auto, parity, CME, DTCC NDF or B3) in FRD and FXFA.",
  ],
  render: (v) => xdf(v),
});

register({
  name: "XODF",
  title: ["Padrões de derivativos de câmbio", "FX derivative defaults"],
  usage: "XODF",
  examples: ["XODF"],
  help: [
    "Padrões dos derivativos de câmbio: a família de curvas de juros da paridade (OIS, títulos ou juro básico + interbancário) e a fonte do forward.",
    "FX derivative defaults: the rate-curve family of covered parity (OIS, government or policy + interbank) and the forward source.",
  ],
  render: (v) => xodf(v),
});
