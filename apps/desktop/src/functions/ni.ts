// NI / MCN — thematic news channels (worker: newsthemes.py). NI alone: the channel directory with story counts, AI
// counts and the Bloomberg codes each channel answers, a search box and the user's own channels. NI <code>: the
// channel's stories (any code it answers works: NI LEVLOAN, NI OILMARKET, NI EM…), each opening the NEWS story reader;
// AI-classified stories carry ✦. "✦ Classificar com IA" shows the batch size and the cost ceiling before sending
// (title and lead only, cheapest model, consent and budget apply); "✦ Resumo do canal" asks a cited 3-5 bullet digest
// on a click. MCN: the user's custom channels (terms, base channels, tickers), saved in the worker.
// The terminal's bare "N <code>" filters are NI codes here (NI BON, NI CMD, NI STK…): a function named "N" would take
// every command that starts with N as its own.
import { api, post, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { actBtn, head, numberKeys, redBar } from "../screen";
import { clock } from "./news-core";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import "./ni.css";

const HOURS: [string, number][] = [["24H", 24], ["72H", 72], ["7D", 168]];
const L = (o: { pt: string; en: string } | null | undefined) => (o ? t(o.pt, o.en) : "");
const usd = (x: number | null | undefined) => (x == null ? "—" : `US$ ${x < 0.01 ? x.toFixed(4) : x.toFixed(2)}`);
const hoursOf = (tails: string[]) => HOURS.find(([k]) => tails.includes(k))?.[1] ?? 72;
const hoursTail = (h: number) => (h === 72 ? [] : [HOURS.find(([, n]) => n === h)?.[0] ?? "72H"]);
const errMsg = (e: unknown) => String((e as Error)?.message ?? e);
const isAbort = (e: unknown) => (e as Error)?.name === "AbortError";

interface Ai {
  available: boolean; reason: string | null; model_label: string; batch: number; daily_items: number; used_today: number; left_today: number;
  pending?: number; next?: { items: number; worst_usd: number | null; typical_usd: number | null };
}

function hoursSeg(cur: number, pick: (h: number) => void): HTMLElement {
  return el("span", { class: "seg", role: "group", "aria-label": t("Janela", "Window") },
    ...HOURS.map(([k, n]) => el("button", { type: "button", class: n === cur ? "on" : "", "aria-pressed": String(n === cur), onclick: () => pick(n) },
      k.toLowerCase())));
}

/** The AI line under the bar: what the AI layer can do now, or why it cannot. */
function aiLine(ai: Ai | null | undefined): HTMLElement | null {
  if (!ai) return null;
  if (!ai.available) return el("div", { class: "ni-ai off" }, "✦ ", t("IA desligada: ", "AI off: "), ai.reason ?? "", " — ",
    t("só o dicionário classifica.", "only the dictionary classifies."));
  return el("div", { class: "ni-ai" }, "✦ ", t(`IA disponível (${ai.model_label}); hoje ${ai.used_today}/${ai.daily_items} notícias enviadas`,
    `AI available (${ai.model_label}); ${ai.used_today}/${ai.daily_items} stories sent today`),
    ai.pending != null ? t(` · ${ai.pending} sem canal pelo dicionário`, ` · ${ai.pending} with no dictionary channel`) : "");
}

/** "✦ Classificar com IA": a confirmation strip with the batch size and the cost ceiling, then one batch. */
function classifyStrip(v: View, host: HTMLElement, ai: Ai | null | undefined, done: () => void) {
  if (!ai) return;
  if (!ai.available) { fill(host, el("div", { class: "ni-confirm off" }, ai.reason ?? t("IA indisponível", "AI unavailable"))); return; }
  const n = ai.next?.items ?? 0;
  if (!n) { fill(host, el("div", { class: "ni-confirm" }, t("Nada a classificar: toda notícia recente já tem canal ou já foi lida pela IA.",
    "Nothing to classify: every recent story already has a channel or was read by the AI."))); return; }
  const cancel = el("button", { type: "button", class: "btn sm", onclick: () => fill(host) }, t("Cancelar", "Cancel"));
  const send = el("button", { type: "button", class: "btn sm primary" }, t(`Enviar ${n}`, `Send ${n}`)) as HTMLButtonElement;
  send.onclick = async () => {
    send.disabled = true;
    fill(host, el("div", { class: "ni-confirm" }, t("Classificando…", "Classifying…")));
    try {
      const r = await post<any>("/api/newsthemes/classify", {}, {}, { signal: v.signal, timeoutMs: 180_000 });
      if (r.disabled) fill(host, el("div", { class: "ni-confirm off" }, r.disabled));
      else {
        toast(t(`IA: ${r.classified} de ${r.sent} notícias com canal · ${usd(r.cost)}`, `AI: ${r.classified} of ${r.sent} stories got a channel · ${usd(r.cost)}`));
        done();
      }
    } catch (e) {
      if (!isAbort(e)) fill(host, el("div", { class: "ni-confirm off" }, errMsg(e)));
    }
  };
  fill(host, el("div", { class: "ni-confirm" },
    el("span", {}, t(`Enviar ${n} notícias (só título e lead) ao ${ai.model_label}? Custo máximo ${usd(ai.next?.worst_usd)}, típico ${usd(ai.next?.typical_usd)}. `
      + `Cada notícia vai uma vez só; restam ${ai.left_today} hoje.`,
      `Send ${n} stories (headline and lead only) to ${ai.model_label}? Cost ceiling ${usd(ai.next?.worst_usd)}, typical ${usd(ai.next?.typical_usd)}. `
      + `Each story is sent once; ${ai.left_today} left today.`)), send, cancel));
}

// ------------------------------------------------------------------ directory (NI)

async function directory(v: View, hours: number, note?: string) {
  let filter = "";
  const strip = el("div", { class: "ni-strip" });
  const search = el("input", { class: "field ni-q", placeholder: t("Buscar canal, código ou tema", "Search a channel, code or theme"), spellcheck: "false" }) as HTMLInputElement;
  let d: any = null;
  const draw = () => {
    if (!d) return;
    const f = filter.trim().toLowerCase();
    const hit = (c: any) => !f || [c.code, c.pt, c.en, c.desc.pt, c.desc.en, ...c.answers].join(" ").toLowerCase().includes(f);
    const cols: Col<any>[] = [
      { key: "code", label: t("Código", "Code"), width: "92px", fmt: (x) => el("span", { class: "ni-code" }, x) },
      { key: "name", label: t("Canal", "Channel"), raw: (r) => L(r), fmt: (_, r) => L(r), title: (r) => L(r.desc) },
      { key: "desc", label: t("Escopo", "Scope"), raw: (r) => L(r.desc), fmt: (_, r) => el("span", { class: "ni-mut" }, L(r.desc)) },
      { key: "n", label: t("Notícias", "Stories"), num: true, width: "70px" },
      { key: "n_ai", label: "✦ IA", num: true, width: "54px", headTitle: t("Das quais classificadas pela IA", "Of which classified by the AI") },
      { key: "latest", label: t("Última", "Latest"), width: "64px", fmt: (x) => (x ? clock(x, settings.tz) : "—") },
      { key: "answers", label: "Bloomberg", raw: (r) => r.answers.join(" "), fmt: (x: string[]) => el("span", { class: "ni-mut" }, x.join(" · ")) },
    ];
    const parts: (HTMLElement | null)[] = [];
    for (const fam of d.families) {
      const rows = d.channels.filter((c: any) => c.family === fam.id && hit(c));
      if (!rows.length) continue;
      parts.push(el("div", { class: "sect" }, L(fam)),
        table(rows, cols, { fit: true, kit: false, onRow: (r) => v.retail([r.code, ...hoursTail(hours)]) }));
    }
    const custom = (d.custom ?? []).filter((c: any) => !f || [c.id, c.name, ...(c.terms ?? [])].join(" ").toLowerCase().includes(f));
    if (custom.length) {
      parts.push(el("div", { class: "sect" }, t("Meus canais (MCN)", "My channels (MCN)")),
        table(custom, [
          { key: "id", label: t("Código", "Code"), width: "92px", fmt: (x) => el("span", { class: "ni-code" }, x) },
          { key: "name", label: t("Canal", "Channel") },
          { key: "terms", label: t("Termos", "Terms"), raw: (r) => (r.terms ?? []).join(", "), fmt: (x: string[]) => el("span", { class: "ni-mut" }, (x ?? []).join(", ")) },
          { key: "n", label: t("Notícias", "Stories"), num: true, width: "70px" },
          { key: "n_ai", label: "✦ IA", num: true, width: "54px" },
        ], { fit: true, kit: false, onRow: (r) => v.run(`MCN ${r.id}`) }));
    }
    fill(v.body, note ? el("div", { class: "ni-note" }, note) : null, aiLine(d.ai), strip,
      ...(parts.length ? parts : [el("div", { class: "empty" }, t("Nenhum canal com esse filtro.", "No channel matches that filter."))]),
      el("div", { class: "ni-foot" }, t(`${d.stories} notícias nas últimas ${hours} h, dos feeds do NEWS, TOP e BI. Dicionário sempre ligado; IA opcional.`,
        `${d.stories} stories in the last ${hours} h, from the NEWS, TOP and BI feeds. Dictionary always on; AI optional.`)));
    v.setExport(() => tableExport("NI", d.channels, cols));
  };
  search.addEventListener("keydown", (e) => e.stopPropagation());
  search.addEventListener("input", () => { filter = search.value; draw(); });
  v.tool.replaceChildren(head(
    redBar({ acts: [
      actBtn(1, t("✦ Classificar com IA", "✦ Classify with AI"), () => classifyStrip(v, strip, d?.ai, () => v.retail(v.ctx.tails))),
      actBtn(2, t("Meus canais", "My channels"), () => v.run("MCN")),
    ], right: [t("NI — Canais temáticos de notícias", "NI — Thematic news channels")] }),
    el("div", { class: "ni-line" }, search, hoursSeg(hours, (h) => v.retail(hoursTail(h))),
      el("button", { type: "button", class: "btn sm", title: t("Atualizar", "Refresh"), onclick: () => v.retail(v.ctx.tails) }, "↻"))));
  loading(v, t("canais de notícias", "news channels"));
  try {
    d = await api(`/api/newsthemes?${qs({ hours })}`, { signal: v.signal });
    v.subtitle(t(`${d.channels.length} canais`, `${d.channels.length} channels`));
    draw();
  } catch (e) {
    showError(v, e);
  }
}

// ------------------------------------------------------------------ one channel (NI <code>, MCN <id>)

interface ListOpts { path: string; title: (d: any) => string; brief: Record<string, unknown>; back: () => void; backLabel: string; tails: string[];
  /** The first load failed with a 4xx (unknown code): show something else instead of the error. */ missing?: (e: unknown) => void }

async function channel(v: View, hours: number, o: ListOpts) {
  let q = "", via = "", d: any = null, brief: any = null, briefState = "";
  const strip = el("div", { class: "ni-strip" });
  const briefBox = el("div", { class: "ni-brief-host" });
  const listHost = el("div", { class: "ni-list" });
  const titleEl = el("span", {}, o.tails.join(" "));
  let rows: any[] = [];
  let first = true;
  const open = (i: number) => openStory(v, rows, i, newsPrefs());
  numberKeys(v, (n) => { if (rows[n - 1]) { open(n - 1); return true; } return false; });

  const drawBrief = () => {
    if (briefState === "loading") return fill(briefBox, el("div", { class: "ni-brief" }, t("✦ Resumindo o canal…", "✦ Summarising the channel…")));
    if (briefState && briefState !== "ok") return fill(briefBox, el("div", { class: "ni-brief off" }, briefState));
    if (!brief) return fill(briefBox);
    const byId = new Map<string, any>((brief.items ?? []).map((x: any) => [x.id, x]));
    fill(briefBox, el("div", { class: "ni-brief" },
      el("div", { class: "ni-brief-h" }, t("✦ Resumo do canal", "✦ Channel digest"),
        el("span", { class: "ni-mut" }, ` · ${brief.hours} h · ${brief.cached ? t("do cache", "cached") : usd(brief.cost)}`),
        el("button", { type: "button", class: "btn sm ghost", title: t("Fechar", "Close"), onclick: () => { brief = null; briefState = ""; drawBrief(); } }, "×")),
      el("ul", {}, ...brief.bullets.map((b: any) => el("li", {}, b.text, " ",
        ...b.ids.map((id: string) => {
          const it = byId.get(id);
          return it ? el("button", { type: "button", class: "ni-cite", title: `${it.publisher}: ${it.title}`, onclick: () => {
            const i = rows.findIndex((r) => r.key === it.key);
            if (i >= 0) open(i); else if (it.url) window.open(it.url, "_blank", "noopener");
          } }, `[${id.slice(1)}]`) : null;
        })))),
      el("div", { class: "ni-mut ni-small" }, brief.note ?? "")));
  };
  const askBrief = async (h: number) => {
    briefState = "loading";
    drawBrief();
    try {
      const r = await post<any>("/api/newsthemes/brief", { ...o.brief, hours: h, lang: settings.lang === "en" ? "en" : "pt" }, {}, { signal: v.signal, timeoutMs: 180_000 });
      if (r.disabled) { briefState = r.disabled; brief = null; } else { brief = r; briefState = "ok"; }
    } catch (e) {
      if (isAbort(e)) return;
      briefState = errMsg(e);
    }
    drawBrief();
  };
  const drawList = () => {
    if (!d) return;
    rows = d.items;
    const cols: Col<any>[] = [
      { key: "latest", label: t("Hora", "Time"), width: "58px", raw: (r) => r.latest ?? r.published_at, fmt: (_, r) => clock(r.latest ?? r.published_at, settings.tz) },
      { key: "code", label: t("Fonte", "Source"), width: "64px", title: (r) => r.publisher, fmt: (x, r) => el("span", { class: "ni-src" }, x || r.publisher) },
      { key: "title", label: t("Manchete", "Headline"), title: (r) => r.via === "ai"
          ? t(`Classificada pela IA (confiança ${Math.round(r.confidence * 100)}%)`, `Classified by the AI (confidence ${Math.round(r.confidence * 100)}%)`)
          : t(`Dicionário: ${(r.terms ?? []).join(", ")}`, `Dictionary: ${(r.terms ?? []).join(", ")}`),
        fmt: (x, r) => el("span", { class: "ni-hl font-prose" }, r.via === "ai" ? el("span", { class: "ni-aimark", "aria-label": t("classificada pela IA", "AI-classified") }, "✦ ") : null, x) },
      { key: "tickers", label: "Tickers", width: "110px", raw: (r) => (r.tickers ?? []).join(" "), fmt: (x: string[]) => el("span", { class: "ni-tk" }, (x ?? []).slice(0, 3).join(" ")) },
    ];
    fill(listHost, rows.length
      ? table(rows, cols, { numbered: true, fit: true, kit: false, onRow: (r) => open(rows.indexOf(r)) })
      : el("div", { class: "empty" }, t("Nenhuma notícia neste canal na janela.", "No story in this channel in the window.")));
    v.setExport(() => tableExport(titleEl.textContent || "NI", rows, cols));
  };
  const load = async () => {
    try {
      d = await api(`${o.path}?${qs({ hours, q: q || undefined, via: via || undefined })}`, { signal: v.signal });
      first = false;
      titleEl.textContent = o.title(d);
      v.subtitle(t(`${d.total} notícias · ${d.n_ai} pela IA`, `${d.total} stories · ${d.n_ai} by AI`));
      fill(v.body, aiLine(d.ai), strip, briefBox, listHost, el("div", { class: "ni-foot" }, L(d.channel?.desc) || ""));
      drawBrief();
      drawList();
    } catch (e) {
      const status = (e as { status?: number })?.status ?? 0;
      if (first && o.missing && status >= 400 && status < 500) return o.missing(e);
      showError(v, e);
    }
  };
  const search = el("input", { class: "field ni-q", placeholder: t("Filtrar: termos (; = e, | = ou, -x = sem)", "Filter: terms (; = and, | = or, -x = without)"), spellcheck: "false" }) as HTMLInputElement;
  search.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") { q = search.value.trim(); void load(); } });
  const viaSeg = el("span", { class: "seg", role: "group", "aria-label": t("Origem", "Origin") }, ...([["", t("Todas", "All")], ["dict", t("Dicionário", "Dictionary")], ["ai", "✦ IA"]] as [string, string][])
    .map(([k, lab]) => el("button", { type: "button", class: k === via ? "on" : "", onclick: (e: Event) => {
      via = k;
      for (const b of (e.currentTarget as HTMLElement).parentElement!.children) b.classList.toggle("on", b === e.currentTarget);
      void load();
    } }, lab)));
  v.tool.replaceChildren(head(
    redBar({ acts: [
      actBtn(1, o.backLabel, () => o.back()),
      actBtn(2, t("✦ Classificar com IA", "✦ Classify with AI"), () => classifyStrip(v, strip, d?.ai, () => void load())),
      actBtn(3, t("✦ Resumo do canal", "✦ Channel digest"), () => void askBrief(Math.min(72, Math.max(24, hours === 168 ? 72 : hours)))),
    ], right: [titleEl] }),
    el("div", { class: "ni-line" }, search, hoursSeg(hours, (h) => v.retail([...o.tails, ...hoursTail(h)])), viaSeg,
      el("button", { type: "button", class: "btn sm", title: t("Atualizar", "Refresh"), onclick: () => void load() }, "↻"))));
  loading(v, t("notícias do canal", "channel stories"));
  await load();
}

// ------------------------------------------------------------------ MCN: custom channels

function customForm(v: View, codes: any[], init: any | null, done: () => void): HTMLElement {
  const name = el("input", { class: "field", value: init?.name ?? "", placeholder: t("Nome do canal", "Channel name"), maxlength: "60" }) as HTMLInputElement;
  const terms = el("input", { class: "field wide", value: (init?.terms ?? []).join("; "), placeholder: t("Termos separados por ; (ex.: Opep; barril)", "Terms separated by ; (e.g. OPEC; barrel)") }) as HTMLInputElement;
  const exclude = el("input", { class: "field", value: (init?.exclude ?? []).join("; "), placeholder: t("Excluir termos", "Exclude terms") }) as HTMLInputElement;
  const tickers = el("input", { class: "field", value: (init?.tickers ?? []).join(" "), placeholder: "PETR4 VALE3" }) as HTMLInputElement;
  const base = new Set<string>(init?.base ?? []);
  let mode = init?.mode === "all" ? "all" : "any";
  for (const i of [name, terms, exclude, tickers]) i.addEventListener("keydown", (e) => e.stopPropagation());
  const chips = el("div", { class: "ni-chips" }, ...codes.map((c) => el("button", {
    type: "button", class: `chip${base.has(c.code) ? " on" : ""}`, title: L(c.desc),
    onclick: (e: Event) => { base.has(c.code) ? base.delete(c.code) : base.add(c.code); (e.currentTarget as HTMLElement).classList.toggle("on", base.has(c.code)); },
  }, c.code)));
  const modeSeg = el("span", { class: "seg", role: "group" }, ...([["any", t("Qualquer grupo", "Any group")], ["all", t("Todos os grupos", "Every group")]] as [string, string][])
    .map(([k, lab]) => el("button", { type: "button", class: k === mode ? "on" : "", onclick: (e: Event) => {
      mode = k;
      for (const b of (e.currentTarget as HTMLElement).parentElement!.children) b.classList.toggle("on", b === e.currentTarget);
    } }, lab)));
  const msg = el("span", { class: "ni-mut" });
  const save = async () => {
    try {
      const r = await post<any>("/api/newsthemes/custom", { id: init?.id, name: name.value, terms: terms.value, exclude: exclude.value,
        tickers: tickers.value.split(/[\s,;]+/).filter(Boolean), base: [...base], mode }, {}, { signal: v.signal });
      toast(t(`Canal ${r.id} salvo`, `Channel ${r.id} saved`));
      done();
    } catch (e) {
      if (!isAbort(e)) fill(msg, errMsg(e));
    }
  };
  return el("div", { class: "ni-form" },
    el("div", { class: "sect" }, init ? t(`Editar ${init.id}`, `Edit ${init.id}`) : t("Novo canal", "New channel")),
    el("label", {}, el("span", {}, t("Nome", "Name")), name),
    el("label", {}, el("span", {}, t("Termos", "Terms")), terms),
    el("label", {}, el("span", {}, t("Excluir", "Exclude")), exclude),
    el("label", {}, el("span", {}, "Tickers"), tickers),
    el("div", { class: "ni-lab" }, t("Canais base (as notícias deles entram):", "Base channels (their stories come in):")), chips,
    el("div", { class: "ni-row" }, modeSeg,
      el("button", { type: "button", class: "btn sm primary", onclick: () => void save() }, t("Salvar", "Save")),
      el("button", { type: "button", class: "btn sm", onclick: () => done() }, t("Cancelar", "Cancel")), msg),
    el("div", { class: "ni-mut ni-small" }, t("Uma notícia entra quando casa com um termo, com um canal base ou com um ticker (\"Todos os grupos\": com cada grupo preenchido). Termos ignoram acentos e maiúsculas. Os canais ficam só neste computador e são dados pessoais.",
      "A story comes in when it matches a term, a base channel or a ticker (\"Every group\": each filled group). Terms ignore accents and case. Channels stay on this computer and are personal data.")));
}

async function manage(v: View) {
  const formHost = el("div");
  v.tool.replaceChildren(head(redBar({ acts: [
    actBtn(1, t("Novo canal", "New channel"), () => edit(null)),
    actBtn(2, t("◂ Canais NI", "◂ NI channels"), () => v.run("NI")),
  ], right: [t("MCN — Meus canais de notícias", "MCN — My news channels")] })));
  let d: any = null;
  const edit = (init: any | null) => fill(formHost, customForm(v, d?.codes ?? [], init, () => v.retail([])));
  loading(v, t("canais pessoais", "custom channels"));
  try {
    d = await api("/api/newsthemes/custom", { signal: v.signal });
    let armed = "";
    const del = async (id: string, b: HTMLElement) => {
      if (armed !== id) { armed = id; b.textContent = t("Confirmar?", "Confirm?"); return; }
      try { await post("/api/newsthemes/custom/delete", { id }, {}, { signal: v.signal }); v.retail([]); } catch (e) { if (!isAbort(e)) toast(errMsg(e)); }
    };
    const list = d.custom.length ? table(d.custom, [
      { key: "id", label: t("Código", "Code"), width: "92px", fmt: (x) => el("span", { class: "ni-code" }, x) },
      { key: "name", label: t("Canal", "Channel") },
      { key: "terms", label: t("Termos", "Terms"), raw: (r) => (r.terms ?? []).join(", "), fmt: (x: string[]) => el("span", { class: "ni-mut" }, (x ?? []).join(", ")) },
      { key: "base", label: t("Base", "Base"), raw: (r) => (r.base ?? []).join(" "), fmt: (x: string[]) => (x ?? []).join(" ") },
      { key: "tickers", label: "Tickers", raw: (r) => (r.tickers ?? []).join(" "), fmt: (x: string[]) => (x ?? []).join(" ") },
      { key: "act", label: "", width: "120px", raw: () => "", fmt: (_, r) => el("span", { class: "ni-acts" },
        el("button", { type: "button", class: "btn sm", onclick: (e: Event) => { e.stopPropagation(); edit(r); } }, t("Editar", "Edit")),
        el("button", { type: "button", class: "btn sm danger", onclick: (e: Event) => { e.stopPropagation(); void del(r.id, e.currentTarget as HTMLElement); } }, t("Excluir", "Delete"))) },
    ], { fit: true, kit: false, onRow: (r) => v.retail([r.id]) })
      : el("div", { class: "empty" }, t("Nenhum canal pessoal ainda: crie um com termos, canais base e tickers.", "No custom channel yet: create one from terms, base channels and tickers."));
    fill(v.body, list, formHost);
    if (!d.custom.length) edit(null);
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "NI",
  title: ["Canais temáticos de notícias", "Thematic news channels"],
  usage: "NI [código] [24H|72H|7D]",
  help: [
    "Canais temáticos de notícias no espírito do NI e dos filtros N do terminal, sobre as notícias que o NEWS, o TOP e o BI já coletam (nenhuma fonte nova). NI sozinho lista os canais com a contagem de notícias e os códigos Bloomberg que cada um atende; NI <código> abre o canal (NI OILMARKET, NI LEVLOAN, NI EM, NI BON…) e cada notícia abre no leitor. A classificação é por dicionário (sempre ligada, grátis); ✦ Classificar com IA envia, num clique e com o custo máximo mostrado antes, só título e lead das notícias que o dicionário não classificou ao modelo mais barato (uma vez por notícia, com teto diário). ✦ Resumo do canal pede 3 a 5 tópicos com as notícias citadas. Os filtros N <código> do terminal são códigos do NI aqui. Canais pessoais: MCN.",
    "Thematic news channels in the spirit of the terminal's NI and N filters, over the stories NEWS, TOP and BI already collect (no new source). NI alone lists the channels with their story counts and the Bloomberg codes each answers; NI <code> opens the channel (NI OILMARKET, NI LEVLOAN, NI EM, NI BON…) and each story opens in the reader. Classification is by dictionary (always on, free); ✦ Classify with AI sends, on a click and with the cost ceiling shown first, only the headline and lead of the stories the dictionary left out to the cheapest model (once per story, with a daily ceiling). ✦ Channel digest asks 3 to 5 bullets citing the stories. The terminal's N <code> filters are NI codes here. Custom channels: MCN.",
  ],
  tails: ["24H", "72H", "7D", "ECO", "FXKEY", "STK", "FUND", "BON", "CREDIT", "SWAPSCOL", "MNA", "PE", "LBO", "VC", "MEZZ", "PRIVCRED", "OILMARKET",
    "GASMARKET", "PWRMARKET", "NRGMARKET", "CMD", "AUT", "AIR", "MAR", "CON", "LUX", "REIT", "HOM", "EMD", "CHONITE", "RUSONITE", "UK", "USS", "CNS",
    "OPN", "ESG", "ESGBOND", "TA", "ANACHANGE", "FX", "BFWFX", "FXFLOW", "DEBTKEY", "FIRPT", "FIASST", "BICRED", "FISUB", "NEWPE", "PVT", "PRIVMKTS",
    "BRIEF", "ALTCHARTBK", "DIRLEND", "PRIVABF", "SRT", "LEVLOAN", "AUP", "CARCOL", "AIRLEAS", "LOADFACT", "BULK", "TEU", "CNO", "SSSALES", "REL",
    "REALDEALS", "BMRREL", "HMOC", "EM", "ESGDAILY", "GOODBIZ", "ESGFIN", "ESGBONDWRP", "FINGREEN", "BLPCHRTUPD", "BLPTECSEM", "BLPTECSTRT"],
  async render(v: View) {
    const tails = v.ctx.tails;
    const hours = hoursOf(tails);
    const code = tails.find((x) => !HOURS.some(([k]) => k === x));
    if (!code) return directory(v, hours);
    const note = /^[A-Z]{1,5}$/.test(code)
      ? t(`"${code}" não é um canal do NI. Para o papel ${code}, digite ${code}.US DESC ou ${code} DESC.`, `"${code}" is not an NI channel. For the security ${code}, type ${code}.US DESC or ${code} DESC.`)
      : t(`"${code}" não é um canal do NI.`, `"${code}" is not an NI channel.`);
    return channel(v, hours, { path: `/api/newsthemes/${encodeURIComponent(code)}`, title: (d) => `NI ${d.channel.code} — ${L(d.channel)}`, brief: { code },
      back: () => v.retail(hoursTail(hours)), backLabel: t("◂ Canais", "◂ Channels"), tails: [code], missing: () => void directory(v, hours, note) });
  },
});

register({
  name: "MCN",
  title: ["Meus canais de notícias", "My news channels"],
  usage: "MCN [código] [24H|72H|7D]",
  help: [
    "Canais de notícias pessoais: um nome, termos (com exclusões), canais base do NI e tickers; uma notícia entra quando casa com qualquer grupo (ou com todos, se você escolher). MCN sozinho lista e edita os canais; MCN <código> abre as notícias do canal no mesmo leitor do NI, com o resumo por IA opcional. As definições ficam no worker deste computador e são dados pessoais.",
    "Personal news channels: a name, terms (with exclusions), NI base channels and tickers; a story comes in when it matches any group (or every group, if you choose). MCN alone lists and edits the channels; MCN <code> opens the channel's stories in NI's reader, with the optional AI digest. The definitions stay in this computer's worker and are personal data.",
  ],
  tails: ["24H", "72H", "7D"],
  async render(v: View) {
    const tails = v.ctx.tails;
    const hours = hoursOf(tails);
    const id = tails.find((x) => !HOURS.some(([k]) => k === x));
    if (!id) return manage(v);
    return channel(v, hours, { path: `/api/newsthemes/custom/${encodeURIComponent(id)}`, title: (d) => `MCN ${id} — ${d.custom?.name ?? ""}`, brief: { custom: id },
      back: () => v.retail([]), backLabel: t("◂ Meus canais", "◂ My channels"), tails: [id] });
  },
});
