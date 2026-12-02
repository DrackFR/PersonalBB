// PBQuant Desktop (src/pbq-core.ts): command arguments, status -> view state, project and app lookup, window labels.
// Run: node --experimental-strip-types --no-warnings tests/pbq-core.test.ts
import assert from "node:assert/strict";
import {
  type PbqApp, type PbqProject, type PbqStatus, fold, findApp, findProject, hash36, isPbqLabel, openBody, openFailure, packReady, parseBqap, parseBqnt,
  pinTails, samePin, serverStamp, serverView, sizeText, slug, stampText, viewState, windowIsCurrent, windowLabel, windowSize, windowTitle,
} from "../src/pbq-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

const status = (over: Partial<PbqStatus> = {}): PbqStatus => ({
  pack: { id: "pbquant", state: "installed", size_mb: { download: 120, disk: 400 }, requires: [{ id: "analysis", state: "installed", size_mb: { download: 60, disk: 200 } }] },
  install_supported: true, reason: null, server: null, work_dir: "C:/x/pbquant/work", counts: { projects: 0, apps: 0, examples: 0 }, ...over });
const project = (id: string, over: Partial<PbqProject> = {}): PbqProject =>
  ({ id, name: id, bytes: 1000, files: 1, modified: 1, created: 1, main: `${id}.ipynb`, origin: null, published: null, snapshots: 0, received: false, ...over });
const app = (id: string, title = id): PbqApp => ({ id, title, description: "", project: id, notebook: `${id}.ipynb`, published_at: "2026-12-01T10:00:00Z" });

ok("parseBqnt: home, help, examples (both languages), a project name from the upper-cased words", () => {
  assert.deepEqual(parseBqnt([]), { target: "home" });
  assert.deepEqual(parseBqnt(["HELP"]), { target: "help" });
  assert.deepEqual(parseBqnt(["ajuda"]), { target: "help" });
  assert.deepEqual(parseBqnt(["EXAMPLES"]), { target: "examples" });
  assert.deepEqual(parseBqnt(["EXEMPLOS"]), { target: "examples" });
  assert.deepEqual(parseBqnt(["MINHA", "PESQUISA"]), { target: "project", query: "MINHA PESQUISA" });
  // a keyword is only a keyword alone: "HELP ME" is a project name
  assert.deepEqual(parseBqnt(["HELP", "ME"]), { target: "project", query: "HELP ME" });
  assert.deepEqual(parseBqnt(["", " "]), { target: "home" });
});

ok("parseBqap: the hub, or an app by its words", () => {
  assert.deepEqual(parseBqap([]), { target: "hub" });
  assert.deepEqual(parseBqap(["EQUITY", "RELATIVE", "VALUE"]), { target: "app", query: "EQUITY RELATIVE VALUE" });
});

ok("fold: case, accents and runs of spaces do not count", () => {
  assert.equal(fold("  Análise   de Crédito "), "analise de credito");
  assert.equal(fold("ÇÃO"), "cao");
});

ok("findProject: exact, then folded, then a unique prefix; ambiguity and absence are told apart", () => {
  const ps = [project("Minha Pesquisa"), project("Minha Outra"), project("Carteira (2)"), project("Análise")];
  assert.equal(findProject(ps, "Minha Pesquisa").kind, "one");
  const m = findProject(ps, "MINHA PESQUISA");
  assert.ok(m.kind === "one" && m.item.id === "Minha Pesquisa");
  const a = findProject(ps, "ANALISE");
  assert.ok(a.kind === "one" && a.item.id === "Análise");
  const c = findProject(ps, "CARTEIRA");
  assert.ok(c.kind === "one" && c.item.id === "Carteira (2)");
  const many = findProject(ps, "MINHA");
  assert.ok(many.kind === "many" && many.items.length === 2);
  assert.equal(findProject(ps, "NADA").kind, "none");
  assert.equal(findProject(ps, "  ").kind, "none");
  // an exact name wins over a longer one it begins
  const exact = findProject([project("Teste"), project("Teste 2")], "TESTE");
  assert.ok(exact.kind === "one" && exact.item.id === "Teste");
});

ok("findProject: a project received and not accepted is not opened by name", () => {
  assert.equal(findProject([project("Recebido", { received: true })], "RECEBIDO").kind, "none");
});

ok("findApp: by id or by title", () => {
  const as = [app("equity-rv", "Equity Relative Value"), app("bond-pair", "Bond Pair Relative Value")];
  const byTitle = findApp(as, "EQUITY RELATIVE VALUE");
  assert.ok(byTitle.kind === "one" && byTitle.item.id === "equity-rv");
  const byId = findApp(as, "BOND-PAIR");
  assert.ok(byId.kind === "one" && byId.item.title === "Bond Pair Relative Value");
  assert.equal(findApp(as, "RELATIVE").kind, "none"); // only a beginning counts
  assert.equal(findApp(as, "E").kind, "one");
  assert.equal(findApp([app("a1", "Same"), app("a2", "Same")], "SAME").kind, "many");
});

ok("viewState: ready, install (dependencies first, sizes summed), blocked with the reason, no pack", () => {
  assert.deepEqual(viewState(status()), { kind: "ready" });
  assert.deepEqual(viewState(status({ pack: { ...status().pack!, state: "system" } })), { kind: "ready" });
  const miss = status({ pack: { id: "pbquant", state: "missing", size_mb: { download: 120, disk: 400 }, requires: [{ id: "analysis", state: "missing", size_mb: { download: 60, disk: 200 } }] } });
  assert.deepEqual(viewState(miss), { kind: "install", missing: ["analysis", "pbquant"], mb: { download: 180, disk: 600 } });
  // only the requirement is missing: the pack itself is there
  const req = status({ pack: { ...status().pack!, requires: [{ id: "analysis", state: "outdated", size_mb: { download: 60, disk: 200 } }] } });
  assert.deepEqual(viewState(req), { kind: "install", missing: ["analysis"], mb: { download: 60, disk: 200 } });
  for (const state of ["outdated", "broken"]) {
    const v = viewState(status({ pack: { ...status().pack!, state } }));
    assert.ok(v.kind === "install" && v.missing[0] === "pbquant");
  }
  const blocked = viewState({ ...miss, install_supported: false, reason: "Python 3.12: use 3.13" });
  assert.ok(blocked.kind === "blocked" && blocked.reason === "Python 3.12: use 3.13" && blocked.missing.length === 2);
  assert.deepEqual(viewState(status({ pack: null })), { kind: "no_pack" });
  assert.deepEqual(viewState(null), { kind: "no_pack" });
  assert.ok(packReady("installed") && packReady("system") && !packReady("missing") && !packReady(undefined));
});

ok("serverView: stopped, starting, up", () => {
  assert.deepEqual(serverView(status()), { kind: "stopped" });
  const s = (state: "starting" | "up") => status({ server: { state, port: 51000, pid: 7, started_at: "2026-12-02T10:00:00+00:00", base: "http://127.0.0.1:51000" } });
  assert.deepEqual(serverView(s("up")), { kind: "up", port: 51000, since: "2026-12-02T10:00:00+00:00" });
  assert.equal(serverView(s("starting")).kind, "starting");
});

ok("openFailure: 424 is a missing pack, anything else a server that did not start", () => {
  assert.deepEqual(openFailure(Object.assign(new Error("pack_missing"), { status: 424, body: { error: "pack_missing", pack: "pbquant" } })), { kind: "pack_missing", pack: "pbquant" });
  assert.deepEqual(openFailure(Object.assign(new Error("o servidor encerrou\nlog"), { status: 500 })), { kind: "failed", message: "o servidor encerrou\nlog" });
  assert.deepEqual(openFailure("boom"), { kind: "failed", message: "boom" });
});

ok("slug: lower-case ASCII letters, digits and dashes only", () => {
  assert.equal(slug("Minha Pesquisa (2)"), "minha-pesquisa-2");
  assert.equal(slug("Análise de Crédito"), "analise-de-credito");
  assert.equal(slug("  --a__b--  "), "a-b");
  assert.equal(slug("日本語"), "x");
  assert.equal(slug(""), "x");
  assert.match(slug("a".repeat(200)), /^a{40}$/);
  for (const s of ["Café/Bar", "a.b.c", "../x", "x y", "ÀÉÎ", "ab-" + "c".repeat(100)]) assert.match(slug(s), /^[a-z0-9]+(-[a-z0-9]+)*$/);
  assert.ok(!slug("ab-" + "c".repeat(100), 3).endsWith("-"));
});

ok("windowLabel: one label per target; ids with the same slug do not share a window; deterministic", () => {
  assert.equal(windowLabel({ target: "home" }), "pbq-main");
  assert.equal(windowLabel({ target: "help" }), "pbq-help");
  assert.equal(windowLabel({ target: "examples" }), "pbq-examples");
  const a = windowLabel({ target: "project", id: "Café" }), b = windowLabel({ target: "project", id: "Cafe" });
  assert.notEqual(a, b);
  assert.match(a, /^pbq-project-cafe-[0-9a-z]+$/);
  assert.equal(a, windowLabel({ target: "project", id: "Café" }));
  assert.notEqual(windowLabel({ target: "project", id: "x" }), windowLabel({ target: "app", id: "x" }));
  assert.match(windowLabel({ target: "app", id: "Equity RV" }), /^pbq-app-equity-rv-[0-9a-z]+$/);
  for (const id of ["日本", "a b", "x/../y", "ÇÃO", "Ab (2)"]) assert.match(windowLabel({ target: "project", id }), /^pbq-[a-z0-9-]+$/);
  assert.ok(isPbqLabel("pbq-main") && !isPbqLabel("panel-lp-1") && !isPbqLabel("launcher"));
});

ok("hash36 is stable and case sensitive", () => {
  assert.equal(hash36("abc"), hash36("abc"));
  assert.notEqual(hash36("abc"), hash36("ABC"));
});

ok("window size and title", () => {
  assert.ok(windowSize({ target: "project" }).width > windowSize({ target: "app" }).width);
  assert.equal(windowTitle({ target: "home" }), "PBQuant Desktop");
  assert.equal(windowTitle({ target: "project", id: "X", title: "Minha" }), "Minha — PBQuant Desktop");
  assert.equal(windowTitle({ target: "app", id: "x", title: "Hub App" }), "Hub App — PBQuant Lab Hub");
  assert.equal(windowTitle({ target: "examples" }), "PBQuant Examples");
});

ok("a window of an earlier server run is not current", () => {
  const s = serverStamp({ port: 51000, started_at: "t1" });
  assert.equal(s, "51000@t1");
  assert.equal(serverStamp(null), null);
  assert.ok(windowIsCurrent(s!, s));
  assert.ok(!windowIsCurrent("51000@t0", s));
  assert.ok(!windowIsCurrent(undefined, s));
  assert.ok(!windowIsCurrent(s!, null)); // the server is stopped: every window is dead
});

ok("openBody carries the language and theme, never anything else", () => {
  assert.deepEqual(openBody({ target: "home" }, "en", "light"), { target: "home", lang: "en", theme: "light" });
  assert.deepEqual(openBody({ target: "project", id: "A B", title: "ignored" }, "pt", "dark"), { target: "project", lang: "pt", theme: "dark", id: "A B" });
  assert.deepEqual(openBody({ target: "app", id: "x" }, "??", "??"), { target: "app", lang: "pt", theme: "dark", id: "x" });
});

ok("the pin of an app: its id as words, read back without regard to case", () => {
  assert.deepEqual(pinTails({ id: "Equity  RV (2)" }), ["EQUITY", "RV", "(2)"]);
  assert.ok(samePin(["EQUITY", "RV", "(2)"], { id: "Equity RV (2)" }));
  assert.ok(!samePin(["EQUITY", "RV"], { id: "Equity RV (2)" }));
  assert.ok(!samePin(["OTHER"], { id: "Equity" }));
  // the pin runs `BQAP <words>`, which finds the same app again
  const as = [app("Equity RV"), app("Bond Pair")];
  const parsed = parseBqap(pinTails(as[0]));
  assert.ok(parsed.target === "app");
  const m = parsed.target === "app" ? findApp(as, parsed.query) : null;
  assert.ok(m?.kind === "one" && m.item.id === "Equity RV");
});

ok("sizeText and stampText", () => {
  assert.equal(sizeText(null), "?");
  assert.equal(sizeText(512), "512 B");
  assert.equal(sizeText(2048), "2 kB");
  assert.equal(sizeText(5 * 1024 * 1024), "5.0 MB");
  assert.equal(sizeText(50 * 1024 * 1024), "50 MB");
  assert.equal(stampText(0), "1970-01-01 00:00");
  assert.equal(stampText("2026-12-01T10:30:00Z"), "2026-12-01 10:30");
  assert.equal(stampText(null), "");
  assert.equal(stampText("nope"), "");
});

console.log(`${n} tests passed`);
