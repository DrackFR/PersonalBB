// Panel features, pure logic: layout undo history, closed-panel stack, figure parsing, alert prefill, ASK prompts,
// panel-image helpers. Run: node --experimental-strip-types --no-warnings tests/panelfx.test.ts
import assert from "node:assert/strict";

const { LayoutHistory, ClosedStack, layoutSig, parseFigure, parseNumberText, alertFromFigure, readAlertPrefill, explainPrompt,
        figurePrompt, isPersonalPanel, storeAlertPrefill, takeAlertPrefill, ALERT_PREFILL_TTL, svgDocument, xmlSafe, pngName, oneLine, LAYOUT_HISTORY_LIMIT } = await import("../src/panelfx-core.ts");

// ---- layout signature: panel set, geometry and tree count; stacking order and contents do not
const snap = (panels: [uid: number, id: number, x: number][], tree: unknown = null, layout = "auto") => ({
  layout, tree, maxed: null,
  panels: panels.map(([uid, id, x]) => ({ uid, id, float: { x, y: 0, w: 0.5, h: 0.5 }, z: 1, state: { id } })),
});
assert.equal(layoutSig(snap([[1, 1, 0], [2, 2, 0.5]])), layoutSig(snap([[2, 2, 0.5], [1, 1, 0]])), "panel order does not matter");
assert.equal(layoutSig(snap([[1, 1, 0]])), layoutSig({ ...snap([[1, 1, 0.0004]]) }), "sub-pixel noise is not a change");
assert.notEqual(layoutSig(snap([[1, 1, 0]])), layoutSig(snap([[1, 1, 0.2]])), "moving a window is a change");
assert.notEqual(layoutSig(snap([[1, 1, 0]])), layoutSig(snap([[1, 1, 0], [2, 2, 0.5]])), "adding a panel is a change");
assert.notEqual(layoutSig(snap([[1, 1, 0]], { a: 1 })), layoutSig(snap([[1, 1, 0]], { a: 2 })), "the snapped tree counts");
const z2 = snap([[1, 1, 0]]);
z2.panels[0].z = 9;
assert.equal(layoutSig(snap([[1, 1, 0]])), layoutSig(z2), "stacking order is not a layout change");

// ---- history: record, undo, redo, bound
const h = new LayoutHistory<{ s: string }>(3, (x) => x.s);
assert.equal(h.undo(), null, "nothing to undo before any commit");
assert.equal(h.commit({ s: "a" }), false, "the first commit only sets the present");
assert.equal(h.commit({ s: "a" }), false, "same signature: no step");
assert.equal(h.commit({ s: "b" }), true);
assert.equal(h.commit({ s: "c" }), true);
assert.equal(h.depth, 2);
assert.equal(h.undo()?.s, "b");
assert.equal(h.undo()?.s, "a");
assert.equal(h.undo(), null);
assert.equal(h.canRedo, true);
assert.equal(h.redo()?.s, "b");
assert.equal(h.redo()?.s, "c");
assert.equal(h.redo(), null);
// a new change after an undo drops the redo side
h.undo();
h.undo();
assert.equal(h.commit({ s: "x" }), true);
assert.equal(h.canRedo, false, "a new change clears redo");
assert.equal(h.undo()?.s, "a");
// bounded
const b = new LayoutHistory<{ s: string }>(3, (x) => x.s);
b.reset({ s: "0" });
for (const k of ["1", "2", "3", "4", "5"]) b.commit({ s: k });
assert.equal(b.depth, 3, "the history keeps only its limit");
assert.equal(b.undo()?.s, "4");
assert.equal(b.undo()?.s, "3");
assert.equal(b.undo()?.s, "2");
assert.equal(b.undo(), null, "older steps fell off");
assert.equal(LAYOUT_HISTORY_LIMIT, 30);
// rebase replaces the present without a step; reset empties both sides
const r = new LayoutHistory<{ s: string }>(5, (x) => x.s);
r.reset({ s: "a" });
r.commit({ s: "b" });
r.undo();
r.rebase({ s: "a2" });
assert.equal(r.canUndo, false);
assert.equal(r.redo()?.s, "b", "redo survives a rebase");
r.reset({ s: "z" });
assert.equal(r.canUndo || r.canRedo, false);
// the present is refreshed silently when only contents changed, so redo hands back the latest state
const q = new LayoutHistory<{ s: string; v: number }>(5, (x) => x.s);
q.reset({ s: "a", v: 1 });
q.commit({ s: "b", v: 1 });
q.commit({ s: "b", v: 2 });
q.undo();
assert.equal(q.redo()?.v, 2);

// ---- closed panels
const c = new ClosedStack<number>(3);
assert.equal(c.pop(), null);
for (const n of [1, 2, 3, 4]) c.push(n);
assert.equal(c.size, 3, "bounded");
assert.equal(c.peek(), 4);
assert.equal(c.pop(), 4);
assert.equal(c.pop(), 3);
assert.equal(c.pop(), 2);
assert.equal(c.pop(), null, "the oldest fell off");
c.push(9);
c.clear();
assert.equal(c.size, 0);

// ---- figures
const fig = (s: string, lang: "pt" | "en" = "pt") => parseFigure(s, lang);
assert.equal(fig("1.234,56")?.value, 1234.56);
assert.equal(fig("1,234.56", "en")?.value, 1234.56);
assert.equal(fig("12,5")?.value, 12.5);
assert.equal(fig("12.5", "en")?.value, 12.5);
assert.equal(fig("1.234")?.value, 1234, "pt: a lone dot before three digits is a thousands mark");
assert.equal(fig("1.234", "en")?.value, 1.234, "en: it is a decimal point");
assert.equal(fig("1,234", "en")?.value, 1234);
assert.equal(fig("1,234")?.value, 1.234);
assert.equal(fig("0,500")?.value, 0.5);
assert.equal(fig("1.234.567,8")?.value, 1234567.8);
assert.equal(fig("-3,2%")?.value, -3.2);
assert.equal(fig("-3,2%")?.unit, "pct");
assert.equal(fig("+1,5 %")?.value, 1.5);
assert.equal(fig("−3,2%")?.value, -3.2, "typographic minus");
assert.equal(fig("(1.234)")?.value, -1234, "accounting negative");
assert.equal(fig("R$ 12,34")?.value, 12.34);
assert.equal(fig("R$ 12,34")?.unit, "money");
assert.equal(fig("US$ 5.20", "en")?.value, 5.2);
assert.equal(fig("$1,200", "en")?.value, 1200);
assert.equal(fig("8,1x")?.unit, "mult");
assert.equal(fig("8.1×", "en")?.unit, "mult");
assert.equal(fig("1,2 bi")?.scaled, 1.2e9);
assert.equal(fig("1,2 bi")?.value, 1.2);
assert.equal(fig("1,2 bi")?.scale, true);
assert.equal(fig("3.4B", "en")?.scaled, 3.4e9);
assert.equal(fig("450 mi")?.scaled, 450e6);
assert.equal(fig("12 bps")?.unit, "bps");
assert.equal(fig("0")?.value, 0);
assert.equal(fig("17")?.value, 17);
assert.equal(fig("  42,0  ")?.value, 42);
assert.equal(fig("1 234,5")?.value, 1234.5, "non-breaking space as thousands separator");
// things that are not figures
for (const s of ["", "PETR4", "2026-11-17", "17/11/2026", "10:30", "n/d", "—", "-", "Petrobras", "12,5,", "1.2.3", "1,23,45", "(12", "12)", "3 dias", "A1", "abc 12"]) {
  assert.equal(fig(s), null, `"${s}" is not a figure`);
}
assert.equal(fig("2025"), null, "a bare year is a label");
assert.equal(fig("2025,0")?.value, 2025, "with decimals it is a figure");
assert.equal(fig("x".repeat(40)), null);
assert.equal(parseNumberText("1,2,3"), null);
assert.equal(parseNumberText(".5"), null);

// ---- alert prefill
const pct = fig("-3,2%")!, price = fig("38,42")!, big = fig("1,2 bi")!, mult = fig("8,1x")!;
assert.deepEqual(alertFromFigure("petr4", price), { ticker: "PETR4", kind: "above", value: 38.42 });
assert.deepEqual(alertFromFigure("PETR4", pct), { ticker: "PETR4", kind: "move", value: 3.2, dir: "any" });
assert.equal(alertFromFigure(undefined, price), null, "no security, no alert");
assert.equal(alertFromFigure("", price), null);
assert.equal(alertFromFigure("PETR4 BZ Equity", price), null, "a label with spaces is not a ticker id");
assert.equal(alertFromFigure("PETR4", big), null, "scaled figures offer no alert");
assert.equal(alertFromFigure("PETR4", mult), null);
assert.equal(alertFromFigure("PETR4", fig("-4,5")!), null, "a negative level is not a price");
assert.deepEqual(readAlertPrefill(JSON.stringify({ ticker: "VALE3", kind: "above", value: 60 })), { ticker: "VALE3", kind: "above", value: 60 });
assert.deepEqual(readAlertPrefill(JSON.stringify({ ticker: "VALE3", kind: "move", value: 2, dir: "x" })), { ticker: "VALE3", kind: "move", value: 2, dir: "any" });
assert.equal(readAlertPrefill(null), null);
assert.equal(readAlertPrefill("{not json"), null);
assert.equal(readAlertPrefill(JSON.stringify({ ticker: "VALE3", kind: "evil", value: 1 })), null);
assert.equal(readAlertPrefill(JSON.stringify({ ticker: "VALE3", kind: "above", value: "x" })), null);

// stored for the SALT panel about to open, read once, expiring
const mem = new Map<string, string>();
const store = { setItem: (k: string, v: string) => void mem.set(k, v), getItem: (k: string) => mem.get(k) ?? null, removeItem: (k: string) => void mem.delete(k) };
assert.equal(storeAlertPrefill(store, { ticker: "PETR4", kind: "above", value: 38.4 }, 1000), true);
assert.deepEqual(takeAlertPrefill(store, 2000), { ticker: "PETR4", kind: "above", value: 38.4 });
assert.equal(takeAlertPrefill(store, 2000), null, "read once");
storeAlertPrefill(store, { ticker: "PETR4", kind: "above", value: 38.4 }, 1000);
assert.equal(takeAlertPrefill(store, 1000 + ALERT_PREFILL_TTL + 1), null, "an old prefill is dropped");
assert.equal(mem.size, 0, "and removed");
assert.equal(storeAlertPrefill(null, { ticker: "A", kind: "above", value: 1 }), false, "no storage");
assert.equal(takeAlertPrefill(null), null);

// ---- prompts
assert.match(explainPrompt("PETR4 DES", "pt"), /^Explique o que o painel "PETR4 DES" mostra/);
assert.match(explainPrompt("PETR4 DES", "en"), /^Explain what the panel "PETR4 DES" shows/);
assert.equal(explainPrompt('A "B"\nC', "en").includes("\n"), false, "newlines and double quotes are removed from the command");
assert.equal(explainPrompt("x".repeat(500), "en").length < 260, true, "the command is cut");
const fp = figurePrompt({ command: "PETR4 FIN", figure: "-3,2%", row: "Margem EBITDA", col: "2025" }, "pt");
assert.match(fp, /painel "PETR4 FIN", linha "Margem EBITDA", coluna "2025", o valor mostrado é -3,2%/);
assert.match(figurePrompt({ command: "PETR4 FIN", figure: "12" }, "en"), /^In the panel "PETR4 FIN", the figure shows 12\./);
assert.equal(figurePrompt({ command: "W", figure: "1", row: "a\nb" }, "en").includes("\n"), false);
assert.equal(oneLine("  a \t b c ", 10), "a b c");

// ---- personal panels (the figure never leaves without the opt-in)
const personal = new Set(["LEDGER", "W"]);
assert.equal(isPersonalPanel("LEDGER", "", personal), true);
assert.equal(isPersonalPanel("ledger", "", personal), true);
assert.equal(isPersonalPanel("CHART", "PETR4", personal), false);
assert.equal(isPersonalPanel("BRDTH", "SCAN @MINHA", personal), true, "a W list is personal");
assert.equal(isPersonalPanel("CHART", "X.CIX", personal), true);

// ---- panel image
const svg = svgDocument(300.4, 120.6, "<div>x</div>");
assert.match(svg, /^<svg xmlns="http:\/\/www.w3.org\/2000\/svg" width="300" height="121" viewBox="0 0 300 121"><foreignObject [^>]*width="300" height="121"><div>x<\/div><\/foreignObject><\/svg>$/);
assert.match(svgDocument(0, -3, ""), /width="1" height="1"/);
assert.equal(xmlSafe("a\u0000b\u0008c\td\ne\u001ff"), "abc\td\nef");
assert.equal(pngName("PETR4 DES", new Date(2026, 10, 17, 9, 5)), "PETR4-DES-2026-11-17-0905.png");
assert.equal(pngName("Ação / VALE3 ?", new Date(2026, 0, 2, 13, 45)), "Acao-VALE3-2026-01-02-1345.png");
assert.equal(pngName("", new Date(2026, 0, 2, 0, 0)), "painel-2026-01-02-0000.png");

console.log("panelfx.test.ts ok");
