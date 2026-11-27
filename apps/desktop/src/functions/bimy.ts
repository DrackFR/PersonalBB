// BI's personal pages: My BI (pinned dashboards, series and feeds, and its editor), Settings (feeds on and off, defaults, refresh) and
// Watch/Listen (public podcasts, played in the dock).
import { api, post, qs } from "../api";
import { bilingual, date, dateTime, t } from "../format";
import type { MenuItem } from "../menus";
import { settings } from "../state";
import { el, fill, table, tableExport, toast, type Col } from "../ui";
import { argsOf, change, clock, figure as fig, hasPin, moveClass, movePin, samePin, seriesCmd, type Pin } from "./bi-core";
import {
  aiNow, drop, emptyLine, errLine, errText, itemRow, L, lang, load, loadMy, menuAt, myNow, nodeName, note, onMy, openUrl, optName, prefs, rowKey, saveMy, secHead, seg, seriesMenu, waitLine, type Episode, type Screen,
} from "./bikit";
import { rowTime } from "./bnef-core";
import { heard } from "./biplayer";
import { pollNow } from "./bipages";
import { newsPrefs, saveNewsPrefs } from "./newsai";

const quiet = (p: Promise<unknown>) => void p.catch(() => { /* the toast said it */ });

// ------------------------------------------------------------------ My BI

export function myPage(s: Screen, host: HTMLElement) {
  const body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, body));
  let drag = -1;
  const save = (pins: Pin[]) => quiet(saveMy({ pins }));
  const addIn = el("input", { class: "field sm bi-in", placeholder: t("<indústria, série ou código, ex.: SGS:432>", "<industry, series or id, e.g. SGS:432>"), spellcheck: "false", "aria-label": t("Adicionar a My BI", "Add to My BI") }) as HTMLInputElement;
  const found = el("div", {});
  let timer: ReturnType<typeof setTimeout> | null = null, token = 0;
  s.v.onDispose(() => { if (timer) clearTimeout(timer); });
  const add = (p: Pin) => {
    const now = myNow()?.pins ?? [];
    if (hasPin(now, p)) { toast(t("Já está em My BI", "Already in My BI")); return; }
    quiet(saveMy({ pins: [...now, p] }).then(() => { addIn.value = ""; fill(found); addIn.focus(); }));
  };
  const suggest = async () => {
    const q = addIn.value.trim(), my = ++token;
    if (q.length < 2) { fill(found); return; }
    const hit = (label: string, kind: string, p: Pin) => el("button", { type: "button", class: "bi-lnk bi-blk", onclick: () => add(p) }, el("b", {}, kind), ` ${label}`);
    const direct = /^[A-Z]+:\S+$/i.test(q) ? [hit(q.toUpperCase(), t("Série", "Series"), { kind: "series", id: q.toUpperCase() })] : [];
    const nodes = s.tax.nodes.filter((n) => `${n.pt} ${n.en} ${n.id}`.toLowerCase().includes(q.toLowerCase())).slice(0, 8);
    try {
      const d = await api<any>(`/api/bi/search?${qs({ q, limit: 10 })}`, { signal: s.v.signal });
      if (!s.alive() || my !== token) return;
      fill(found, ...direct, ...nodes.map((n) => hit(L(n), t("Painel", "Dashboard"), { kind: "node", id: n.id })), ...d.series.map((x: any) => hit(`${t(x.label, x.label_en)} (${x.id})`, t("Série", "Series"), { kind: "series", id: x.id })),
        !direct.length && !nodes.length && !d.series.length ? emptyLine(t("Nada encontrado. Um código completo (SGS:432, FRED:DGS10) também vale.", "Nothing found. A full id (SGS:432, FRED:DGS10) also works.")) : null);
    } catch (e: any) { if (e?.name !== "AbortError" && s.alive() && my === token) fill(found, ...direct, errLine(e, () => void suggest())); }
  };
  addIn.addEventListener("input", () => { if (timer) clearTimeout(timer); timer = setTimeout(() => void suggest(), 250); });
  addIn.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") found.querySelector<HTMLElement>("button.bi-blk")?.click();
    if (e.key === "Escape") { addIn.value = ""; fill(found); addIn.blur(); }
  });
  const feedPick = drop(t("+ Feed", "+ Feed"), async () => {
    try {
      const d = await api<any>("/api/bi/directory?limit=1", { signal: s.v.signal });
      return d.publishers.slice().sort((x: any, y: any) => x.publisher.localeCompare(y.publisher)).map((p: any): MenuItem => ({ label: `${p.publisher}: ${p.name}`, checked: hasPin(myNow()?.pins ?? [], { kind: "feed", id: p.id }), run: () => add({ kind: "feed", id: p.id }) }));
    } catch (e) { return [{ label: errText(e), disabled: true, run: () => { /* */ } }]; }
  }, t("Adicionar um feed", "Add a feed"));
  const nodePick = drop(t("+ Painel", "+ Dashboard"), () => s.tax.nodes.map((n): MenuItem => ({ label: `${"  ".repeat(Math.max(0, n.level - 1))}${L(n)}`, checked: hasPin(myNow()?.pins ?? [], { kind: "node", id: n.id }), run: () => add({ kind: "node", id: n.id }) })), t("Adicionar um painel", "Add a dashboard"));

  const editor = el("div", {}), saved = el("div", {});
  fill(body, secHead(t("My BI: painéis e dados fixados", "My BI: pinned dashboards and data")), el("div", { class: "bi-tools" }, addIn, nodePick, feedPick), found, editor, saved,
    note(t("Arraste uma linha (ou use ▲ ▼) para mudar a ordem. A lista aparece no quadro My BI à esquerda.", "Drag a row (or use ▲ ▼) to reorder. The list is the My BI box at the left.")));
  const paint = () => {
    const m = myNow();
    if (!m) return;
    const pins = m.pins;
    const kind = { node: t("Painel", "Dashboard"), series: t("Série", "Series"), feed: "Feed" };
    fill(editor, ...(pins.length ? pins.map((p, i) => el("div", {
      class: "bi-edit", draggable: "true",
      ondragstart: (e: DragEvent) => { drag = i; e.dataTransfer?.setData("text/plain", p.id); },
      ondragover: (e: DragEvent) => { if (drag >= 0) { e.preventDefault(); (e.currentTarget as HTMLElement).classList.add("over"); } },
      ondragleave: (e: Event) => (e.currentTarget as HTMLElement).classList.remove("over"),
      ondrop: (e: DragEvent) => { e.preventDefault(); e.stopPropagation(); const from = drag; drag = -1; if (from >= 0) save(movePin(pins, from, i)); },
      ondragend: () => { drag = -1; },
    }, el("span", { class: "bi-grip", "aria-hidden": "true" }, "⠿"), el("span", { class: "bi-mut" }, kind[p.kind]),
      el("button", { type: "button", class: "bi-lnk", onclick: () => openPin(s, p) }, L(p) || p.id),
      el("span", { class: "bi-sev" }, p.row?.value != null ? `${fig(p.row.value, lang())} ${t(p.row.unit, p.row.unit_en)}` : ""),
      el("button", { type: "button", class: "btn sm", disabled: i === 0, "aria-label": t("Subir", "Move up"), onclick: () => save(movePin(pins, i, i - 1)) }, "▲"),
      el("button", { type: "button", class: "btn sm", disabled: i === pins.length - 1, "aria-label": t("Descer", "Move down"), onclick: () => save(movePin(pins, i, i + 1)) }, "▼"),
      el("button", { type: "button", class: "btn sm", "aria-label": t("Remover", "Remove"), onclick: () => save(pins.filter((x) => !samePin(x, p))) }, "×")))
      : [emptyLine(t("Nada fixado ainda. Busque acima, ou use o botão direito numa indústria, série ou fonte.", "Nothing pinned yet. Search above, or right-click an industry, series or source."))]));
    fill(saved, secHead(t(`Relatórios salvos (${m.saved.length})`, `Saved reports (${m.saved.length})`), () => s.go({ node: "", page: "research", view: "saved" })),
      ...(m.saved.length ? m.saved.slice(0, 40).map((_, i) => itemRow(s, m.saved, i, i + 1)) : [emptyLine(t("Nenhum relatório salvo.", "No saved report."))]));
    s.setNumbers((n) => (m.saved[n - 1] ? (s.open(m.saved, n - 1), true) : false));
    s.status({ source: "My BI", base: t(`${pins.length} fixados · ${m.saved.length} salvos`, `${pins.length} pinned · ${m.saved.length} saved`), badge: "fresh", badgeText: t("local", "local") });
  };
  onMy(s.v, () => { if (s.alive()) paint(); });
  const reload = () => loadMy(s.v.signal).catch((e) => { if (e?.name === "AbortError" || !s.alive()) return; fill(editor, errLine(e, () => void reload())); s.status({ source: "My BI", base: errText(e), badge: "error", badgeText: t("erro", "error") }); });
  fill(editor, waitLine("My BI"));
  if (myNow()) paint();
  void reload();
  s.setRefresh(async () => { await reload(); });
  s.setExport(() => ({ name: "My_BI", header: [t("tipo", "kind"), "id", t("nome", "name"), t("valor", "value"), t("data", "date")], rows: (myNow()?.pins ?? []).map((p) => [p.kind, p.id, L(p), p.row?.value ?? null, p.row?.date ?? null]) }));
}

export function openPin(s: Screen, p: Pin) {
  if (p.kind === "node") s.go({ node: p.id, page: "home" });
  else if (p.kind === "series") s.v.run(seriesCmd(p.id, p.row?.freq));
  else s.go({ node: "", page: "research", view: "all", arg: argsOf({ feed: p.id, days: "180" }) });
}
/** A pin of the My BI box: name, last value and change. */
export function pinRow(s: Screen, p: Pin): HTMLElement {
  const run = () => openPin(s, p);
  const menu = (): MenuItem[] => (p.kind === "series" ? seriesMenu(s, { id: p.id, name: L(p), freq: p.row?.freq ?? "", node: p.row?.node })
    : [{ head: L(p), label: t("Abrir", "Open"), run }, { label: t("Remover de My BI", "Remove from My BI"), run: () => quiet(saveMy({ pins: (myNow()?.pins ?? []).filter((x) => !samePin(x, p)) })) }, { label: t("Editar My BI", "Edit My BI"), run: () => s.go({ node: "", page: "my" }) }]);
  const r = p.row;
  return el("div", { class: "bi-pin", role: "button", tabindex: "0", onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()),
    title: r ? `${L(p)}\n${p.id} · ${r.src ?? ""}${r.date ? ` · ${date(r.date)}` : ""}${r.error ? `\n${bilingual(r.error)}` : ""}` : L(p) },
    el("span", { class: "bi-pinn" }, L(p) || p.id), r ? el("span", { class: "bi-pinv" }, r.value === null ? "—" : fig(r.value, lang())) : null, r ? el("span", { class: `bi-pinc ${moveClass(r.chg, r.good)}` }, r.chg === null ? "" : change(r.chg, r.chg_kind, lang())) : null);
}

// ------------------------------------------------------------------ Settings

export function settingsPage(s: Screen, host: HTMLElement) {
  const form = el("div", { class: "bi-form" }), bar = el("div", { class: "bi-tools" }), body = el("div", {});
  const st = { q: "", show: "all" };
  fill(host, el("div", { class: "bi-page" }, secHead(t("Preferências", "Preferences")), form, secHead(t("Feeds de pesquisa", "Research feeds")), bar, body));
  // ---------------------------------------------------------------- preferences
  const set = (p: Record<string, unknown>) => quiet(saveMy({ prefs: p }).then(() => { s.st.seen = false; paintForm(); })); // the next home opens on the new defaults
  const row = (label: string, ctl: HTMLElement, hint = "") => el("div", { class: "bi-frow" }, el("span", { class: "bi-fl" }, label), ctl, hint ? el("span", { class: "bi-mut" }, hint) : null);
  function paintForm() {
    const p = prefs();
    const pickOf = (cur: string, all: string, opts: { id: string; pt: string; en: string }[], key: string) => drop(cur ? optName(opts, cur) : all, () => [{ label: all, checked: !cur, run: () => set({ [key]: null }) }, ...opts.map((o): MenuItem => ({ label: L(o), checked: o.id === cur, run: () => set({ [key]: o.id }) }))]);
    const tr = el("input", { type: "checkbox", id: `bi-tr-${s.v.panelId}`, onchange: (e: Event) => { const on = (e.target as HTMLInputElement).checked; if (on && !newsPrefs().translate) saveNewsPrefs({ translate: true }); set({ translate: on }); } }) as HTMLInputElement;
    tr.checked = !!p.translate;
    fill(form,
      row(t("Setor inicial", "Default sector"), drop(p.node ? nodeName(s, p.node) : t("Todos os setores", "All Sectors"), () => [{ label: t("Todos os setores", "All Sectors"), checked: !p.node, run: () => set({ node: null }) }, ...s.tax.sectors.map((id): MenuItem => ({ label: nodeName(s, id), checked: id === p.node, run: () => set({ node: id }) }))])),
      row(t("Região inicial", "Default region"), pickOf(p.region ?? "", t("Todas as regiões", "All Regions"), s.tax.regions, "region")),
      row(t("Cobertura inicial", "Default coverage"), pickOf(p.coverage ?? "", t("Todas as coberturas", "All Coverages"), s.tax.coverages, "coverage")),
      row(t("Visão inicial", "Default view"), pickOf(p.view ?? "", "Best of BI", s.tax.views.filter((x) => x.id !== "best"), "view")),
      row(t("Idioma preferido da pesquisa", "Preferred research language"), drop(p.lang === "pt" ? "Português" : p.lang === "en" ? "English" : t("O do terminal", "The terminal's"), () => [["", t("O do terminal", "The terminal's")], ["pt", "Português"], ["en", "English"]].map(([k, l]): MenuItem => ({ label: l, checked: (p.lang ?? "") === k, run: () => set({ lang: k || null }) }))), t("pesa na ordem de Best e Featured; nada é escondido", "weighs on the Best and Featured order; nothing is hidden")),
      row(t("Atualizar a tela a cada", "Refresh the screen every"), drop(t(`${p.refresh_min ?? 10} min`, `${p.refresh_min ?? 10} min`), () => [2, 5, 10, 15, 30, 60].map((n): MenuItem => ({ label: `${n} min`, checked: (p.refresh_min ?? 10) === n, run: () => set({ refresh_min: n }) }))), t("só com o painel à vista", "only while the panel is visible")),
      row(t("Traduzir títulos (IA)", "Translate titles (AI)"), el("label", { class: "bi-chk" }, tr, ` ${p.translate ? t("ligado", "on") : t("desligado", "off")}`), aiNow() && !aiNow()!.ok ? aiNow()!.why : t("usa a sua chave de IA, como no NEWS", "uses your AI key, as in NEWS")));
  }
  if (myNow()) paintForm();
  else fill(form, waitLine());
  loadMy(s.v.signal).then(() => { if (s.alive()) paintForm(); }, (e) => { if (e?.name !== "AbortError" && s.alive()) fill(form, errLine(e, () => s.v.retail(s.v.ctx.tails))); });

  // ---------------------------------------------------------------- feeds
  let d: any = null;
  const setFeed = async (f: any, on: boolean) => {
    try { await post(`/api/bi/feeds/${f.id}`, { enabled: on }); f.enabled = on; } catch (e) { toast(errText(e)); }
    paintBar();
  };
  const cols: Col<any>[] = [
    { key: "enabled", label: t("Ligado", "On"), width: "52px", raw: (f) => (f.enabled ? 1 : 0), fmt: (x, f) => {
      const c = el("input", { type: "checkbox", "aria-label": `${f.publisher}: ${f.name}`, onclick: (e: Event) => e.stopPropagation(), onchange: (e: Event) => void setFeed(f, (e.target as HTMLInputElement).checked) }) as HTMLInputElement;
      c.checked = !!x;
      return c;
    } },
    { key: "publisher", label: t("Veículo", "Publisher"), width: "140px" }, { key: "name", label: "Feed", title: (f) => f.url ?? "" },
    { key: "kind", label: t("Tipo", "Kind"), width: "96px", fmt: (x) => optName(s.tax.kinds, x) }, { key: "lang", label: t("Idioma", "Lang"), width: "48px", fmt: (x) => (x ?? "").toUpperCase() },
    { key: "poll_minutes", label: t("A cada", "Every"), num: true, width: "58px", fmt: (x) => (x >= 120 ? `${Math.round(x / 60)} h` : `${x} min`) },
    { key: "last_ok", label: t("Última leitura", "Last read"), num: true, width: "110px", fmt: (x) => dateTime(x) }, { key: "last_count", label: t("Itens", "Items"), num: true, width: "48px" },
    { key: "last_error", label: t("Estado", "State"), width: "120px", fmt: (x, f) => (x ? el("span", { class: "down", title: bilingual(x) }, bilingual(x).slice(0, 60)) : f.last_ok ? el("span", { class: "up" }, "ok") : t("aguarda", "waiting")) },
    { key: "licence", label: t("Licença / uso", "Licence / use"), width: "150px", fmt: (x) => bilingual(x ?? ""), title: (f) => bilingual(f.licence ?? "") },
  ];
  const rows = () => (d?.feeds ?? []).filter((f: any) => (!st.q || `${f.publisher} ${f.name}`.toLowerCase().includes(st.q.toLowerCase())) && (st.show === "all" || (st.show === "on" ? f.enabled : st.show === "off" ? !f.enabled : !!f.last_error)));
  const paint = () => { if (!d) return; const list = rows(); fill(body, d.connector ? null : el("div", { class: "bi-err" }, t("A coleta está desligada em SOURCES. ", "Collection is switched off in SOURCES. "), el("button", { type: "button", class: "btn sm", onclick: () => s.v.run("SOURCES") }, "SOURCES")),
    list.length ? el("div", { class: "bi-scroll" }, table(list, cols, { fit: true, numbered: true, kit: false, sortable: true, onRow: (f: any) => s.go({ node: "", page: "research", view: "all", arg: argsOf({ feed: f.id, days: "180" }) }) })) : emptyLine(t("Nenhum feed com este filtro.", "No feed matches this filter."))); };
  const reload = load<any>(s, body, "/api/bi/feeds", t("os feeds", "the feeds"), (x) => {
    d = x;
    paint();
    paintBar();
    const f = d.meta.feeds;
    s.status({ source: t(`${f.enabled} de ${f.total} feeds ligados`, `${f.enabled} of ${f.total} feeds on`), ingested: d.meta.as_of, base: t(d.meta.status.pt, d.meta.status.en), badge: f.failed ? "stale" : "fresh", badgeText: f.failed ? t(`${f.failed} com erro`, `${f.failed} failing`) : t("atual", "fresh") });
  }, { again: (x) => !!x.job?.running, everyMs: 3000 });
  const input = el("input", { class: "field sm bi-in", placeholder: t("<filtrar feeds>", "<filter feeds>"), spellcheck: "false", "aria-label": t("Filtrar feeds", "Filter feeds") }) as HTMLInputElement;
  input.addEventListener("input", () => { st.q = input.value.trim(); paint(); });
  input.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") { input.value = ""; st.q = ""; paint(); input.blur(); } });
  function paintBar() {
    const had = document.activeElement === input;
    const on = (d?.feeds ?? []).filter((f: any) => f.enabled).length;
    fill(bar, input, seg([["all", t("Todos", "All")], ["on", t("Ligados", "On")], ["off", t("Desligados", "Off")], ["err", t("Com erro", "Failing")]].map(([k, l]) => ({ label: l, on: st.show === k, run: () => { st.show = k; paintBar(); paint(); } })), t("Mostrar", "Show")),
      el("span", { class: "bi-mut" }, d ? t(`${on} de ${d.feeds.length} ligados`, `${on} of ${d.feeds.length} on`) : ""),
      el("button", { type: "button", class: "btn sm", title: t("Liga todos os feeds da lista", "Switches on every feed of the list"), onclick: () => void all(true) }, t("Ligar os listados", "Switch listed on")),
      el("button", { type: "button", class: "btn sm", title: t("Desliga todos os feeds da lista", "Switches off every feed of the list"), onclick: () => void all(false) }, t("Desligar os listados", "Switch listed off")),
      el("button", { type: "button", class: "btn sm primary", onclick: () => void pollNow("").then(() => reload(), (e) => toast(errText(e))) }, t("Coletar agora", "Poll now")),
      el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
    if (had) input.focus();
  }
  async function all(on: boolean) {
    const list = rows().filter((f: any) => f.enabled !== on);
    if (!list.length) { toast(t("Nada a mudar", "Nothing to change")); return; }
    for (const f of list) {
      if (!s.alive()) return;
      try { await post(`/api/bi/feeds/${f.id}`, { enabled: on }); f.enabled = on; } catch (e) { toast(errText(e)); break; }
    }
    paint();
    paintBar();
  }
  paintBar();
  s.setRefresh(reload);
  s.setNumbers(null);
  s.setExport(() => tableExport("BI_feeds", rows(), [...cols, { key: "url", label: "url" }]));
}

// ------------------------------------------------------------------ Watch/Listen

export function listenPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const only = s.where.arg[0]?.toLowerCase() ?? "";
  const shows = el("div", { class: "bi-shows" }), list = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Ouvir${node ? `: ${nodeName(s, node)}` : ""}`, `Watch/Listen${node ? `: ${nodeName(s, node)}` : ""}`), only ? () => s.go({ node, page: "listen" }) : null, t("Todos os programas »", "All shows »")), shows, list,
    note(t("Podcasts públicos (RSS de cada programa). O áudio vem do servidor do programa quando você toca; a posição fica guardada neste computador. Vídeo ao vivo: TV.", "Public podcasts (each show's RSS). Audio streams from the show's server when you press play; the position is kept on this computer. Live video: TV."))));
  let eps: Episode[] = [];
  const paintList = () => {
    const pos = heard(), on = s.playing();
    fill(list, ...(eps.length ? eps.map((e, i) => {
      const p = pos[e.url];
      const run = () => s.play(e);
      const menu = (): MenuItem[] => [{ label: on === e.url ? t("Pausar", "Pause") : t("Tocar", "Play"), run }, { label: t("Página do episódio", "Episode page"), disabled: !e.link, run: () => openUrl(e.link) }, { label: t(`Todos de ${e.show_name}`, `All of ${e.show_name}`), run: () => s.go({ node: "", page: "listen", arg: [e.show] }) }];
      return el("div", { class: `bi-row bi-ep${on === e.url ? " on" : ""}`, role: "button", tabindex: "0", title: `${e.title}\n${e.show_name} (${e.host})${e.summary ? `\n\n${e.summary}` : ""}`, onclick: run, onkeydown: (k: KeyboardEvent) => rowKey(k, run, menu), oncontextmenu: (m: MouseEvent) => menuAt(m, menu()) },
        el("span", { class: "bi-rn" }, `${i + 1})`), el("span", { class: "bi-epp" }, on === e.url ? "❚❚" : "▶"), el("span", { class: "bi-rt" }, e.title), el("span", { class: "bi-rk" }, e.show_name),
        el("span", { class: "bi-rc" }, p ? t(`em ${clock(p.t)}`, `at ${clock(p.t)}`) : e.duration_s ? clock(e.duration_s) : "—"), el("span", { class: "bi-rtime" }, rowTime(e.published_at, new Date(), settings.tz)));
    }) : [emptyLine(t("Nenhum episódio.", "No episode."))]));
  };
  const reload = load<any>(s, list, `/api/bi/podcasts?${qs({ node, show: only, limit: only ? 120 : 80 })}`, t("os podcasts", "the podcasts"), (d) => {
    eps = d.episodes;
    const bad = d.shows.filter((x: any) => x.error);
    fill(shows, ...d.shows.map((x: any) => el("button", { type: "button", class: `chip${x.id === only ? " on" : ""}`, title: `${x.host}${x.error ? `\n${bilingual(x.error)}` : `\n${t(`${x.episodes} episódios, último`, `${x.episodes} episodes, latest`)} ${date(x.last_at)}`}${x.stale ? `\n${t("cópia antiga", "stale copy")}` : ""}`,
      onclick: () => s.go({ node, page: "listen", arg: x.id === only ? [] : [x.id] }) }, x.error ? "⚠ " : "", x.name)));
    paintList();
    s.status({ source: t(`RSS de ${d.shows.length} programas`, `RSS of ${d.shows.length} shows`), ingested: d.shows.map((x: any) => x.ingested_at).filter(Boolean).sort().pop() ?? null, base: t(`${eps.length} episódios`, `${eps.length} episodes`), badge: bad.length ? "stale" : "fresh", badgeText: bad.length ? t(`${bad.length} com erro`, `${bad.length} failing`) : t("atual", "fresh") });
  }, { again: (d) => Object.values(d.errors ?? {}).some((x) => /carregando|loading/i.test(String(x))), tries: 6 });
  s.onPlayer(() => { if (s.alive() && eps.length) paintList(); });
  s.setRefresh(reload);
  s.setNumbers((n) => (eps[n - 1] ? (s.play(eps[n - 1]), true) : false));
  s.setExport(() => ({ name: "BI_podcasts", header: [t("data", "date"), t("programa", "show"), t("título", "title"), t("duração (s)", "duration (s)"), "audio", "link"], rows: eps.map((e) => [e.published_at, e.show_name, e.title, e.duration_s, e.url, e.link]) }));
}
