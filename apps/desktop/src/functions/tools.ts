// P2 tools: SALT price/news alerts (the status bar badge is saltbadge.ts), QL read-only SQL console over the
// local cache, NSE full-text search over the own corpus, SNAP reproducible exports (+ saveSnapshot for the
// panel Output menu) and APIDOC, the reference of the worker's local HTTP API.
import { API_BASE, ApiError, api, post, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, t } from "../format";
import { takeAlertPrefill } from "../panelfx-core";
import { load, save, settings } from "../state";
import type { ExportData, StatusInfo, View } from "../types";
import { openMenu, type MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { notifyToggle } from "../notify";
import { numberKeys } from "../screen";
import { el, emptyState, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { check, docDialog, field, input } from "./docdialog";
import { canView, openDoc } from "./docview";
import { titleCase } from "./ds-core";
import { recordNse } from "./newsread-log";
import { daysAgo, fbKey, nseQuery, nseSections, nseTails, parseNse, queryTokens, setFeedback, type NseOpts } from "./news-core";
import { aiLine, alertDialog, FB_KEY, feedback, feedsDialog, isAbort, searches, searchItems, ThemesStrip, translateItems, type SearchState, type Theme } from "./newskit";
import { newsPrefs, rankItems, shownTr, verdictOf } from "./newsai";
import { saltTick, triggerText } from "./saltbadge";
import { openStory } from "./storyreader";
import "./news.css";
import "./system.css";
import "./tools.css";

const H0 = "\u0002", H1 = "\u0003"; // highlight markers from the worker (NSE)
const TICKER = /^[A-Z0-9][A-Z0-9.\-^]{0,24}$/;

/** Tables that carry vertical column rules (references 4, 12). */
const lined = <T extends HTMLElement>(tbl: T): T => { tbl.classList.add("lined"); return tbl; };

/** Text with \u0002…\u0003 highlight markers -> nodes with <mark> (everything else stays text, never HTML). */
function hl(s: string | null | undefined): HTMLElement {
  const parts = (s ?? "").split(H0);
  return el("span", {}, parts[0], parts.slice(1).flatMap((p) => {
    const [a, ...rest] = p.split(H1);
    return [el("mark", { class: "tl-hl" }, a), rest.join(H1)];
  }));
}
const plain = (s: string | null | undefined) => (s ?? "").replace(/[\u0002\u0003]/g, "");

/** "16:05" for today, "27/10" otherwise (display time zone). */
function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return date(iso);
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const day = (x: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(x);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat(settings.lang === "en" ? "en-GB" : "pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

const errMsg = (e: unknown) => String((e as Error)?.message ?? e);
const bi = (s: string | null | undefined) => {
  if (!s) return "";
  const i = s.indexOf(" / ");
  return i < 0 ? s : t(s.slice(0, i), s.slice(i + 3));
};

/** Save a file the worker serves (fetch + blob, so it also works cross-origin from the Tauri window). */
async function downloadFrom(path: string, fallbackName: string) {
  const res = await fetch(API_BASE + path);
  if (!res.ok) throw new ApiError((await res.json().catch(() => ({}))).error ?? `HTTP ${res.status}`, res.status);
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? fallbackName;
  const a = el("a", { href: URL.createObjectURL(await res.blob()), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

// ================================================================== SALT — price / news alerts

const KINDS: [string, string, string][] = [
  ["above", "Cruza acima de (preço)", "Crosses above (price)"],
  ["below", "Cruza abaixo de (preço)", "Crosses below (price)"],
  ["move", "Variação no dia ≥ X%", "Day move ≥ X%"],
  ["high52", "Máxima de 52 semanas (X%)", "52-week high (X%)"],
  ["low52", "Mínima de 52 semanas (X%)", "52-week low (X%)"],
  ["volume", "Volume ≥ X × média 20 pregões", "Volume ≥ X × 20-session avg"],
  ["news", "Notícia (palavras-chave / ticker)", "News (keywords / ticker)"],
  ["docs", "Documento SEC/CVM (palavras / ticker)", "SEC/CVM document (words / ticker)"],
];
/** Kinds that take words (and maybe a ticker) instead of a level. */
const WORDY = new Set(["news", "docs"]);
const DIRS: Record<string, [string, string, string][]> = {
  move: [["any", "alta ou baixa", "up or down"], ["up", "alta", "up"], ["down", "baixa", "down"]],
  high52: [["within", "perto da máxima (até X%)", "near the high (within X%)"], ["beyond", "X% ou mais abaixo", "X% or more below"]],
  low52: [["within", "perto da mínima (até X%)", "near the low (within X%)"], ["beyond", "X% ou mais acima", "X% or more above"]],
};
const KIND_SHORT: Record<string, [string, string]> = {
  above: ["acima", "above"], below: ["abaixo", "below"], move: ["variação", "move"], high52: ["máx. 52s", "52w high"],
  low52: ["mín. 52s", "52w low"], volume: ["volume", "volume"], news: ["notícia", "news"], docs: ["documento", "document"],
  tech: ["técnica", "technical"],  // created by TSCR (condition text in r.words); not in the create form
};

export function describeRule(r: any): string {
  const v = r.value;
  switch (r.kind) {
    case "above": return t(`cruza acima de ${num(v)}`, `crosses above ${num(v)}`);
    case "below": return t(`cruza abaixo de ${num(v)}`, `crosses below ${num(v)}`);
    case "move": {
      const s = r.dir === "up" ? "+" : r.dir === "down" ? "−" : "±";
      return t(`variação no dia de ${s}${num(v, 1)}% ou mais`, `day move of ${s}${num(v, 1)}% or more`);
    }
    case "high52":
      if (r.dir === "beyond") return t(`${num(v, 1)}% ou mais abaixo da máxima de 52 semanas`, `${num(v, 1)}% or more below the 52-week high`);
      return v ? t(`a até ${num(v, 1)}% da máxima de 52 semanas`, `within ${num(v, 1)}% of the 52-week high`) : t("nova máxima de 52 semanas", "new 52-week high");
    case "low52":
      if (r.dir === "beyond") return t(`${num(v, 1)}% ou mais acima da mínima de 52 semanas`, `${num(v, 1)}% or more above the 52-week low`);
      return v ? t(`a até ${num(v, 1)}% da mínima de 52 semanas`, `within ${num(v, 1)}% of the 52-week low`) : t("nova mínima de 52 semanas", "new 52-week low");
    case "volume": return t(`volume ≥ ${num(v, 1)}× a média de 20 pregões`, `volume ≥ ${num(v, 1)}× the 20-session average`);
    case "news":
      return [r.words ? t(`notícia com: ${r.words}`, `news with: ${r.words}`) : t("notícia", "news"),
              r.ticker ? t(`marcada ${r.ticker}`, `tagged ${r.ticker}`) : ""].filter(Boolean).join(" · ");
    case "docs":
      return [r.words ? t(`documento SEC/CVM com: ${r.words}`, `SEC/CVM document with: ${r.words}`) : t("documento SEC/CVM", "SEC/CVM document"), r.ticker ? t(`de ${r.ticker}`, `of ${r.ticker}`) : ""].filter(Boolean).join(" · ");
    case "tech": return t(`técnica: ${r.words}`, `technical: ${r.words}`);
  }
  return r.kind;
}

register({
  name: "SALT",
  title: ["Alertas de preço e notícias", "Price and news alerts"],
  usage: "SALT [TICKER]",
  help: [
    "Regras de alerta suas, avaliadas pelo worker a cada 60 s: preço cruza acima/abaixo de um nível (é preciso cruzar — se o ativo já está do outro lado, só dispara depois de voltar e cruzar de novo), variação no dia ≥ X% (alta, baixa ou ambas), distância da máxima/mínima de 52 semanas (perto de: até X%, 0 = nova máxima/mínima; longe de: X% ou mais), volume ≥ X vezes a média dos 20 pregões anteriores notícias do feed Brasil (NEWS) e dos feeds internacionais e de pesquisa (TOP, BI) com palavras-chave (sem acento/maiúsculas, palavra inteira) e/ou marcadas com o ticker, e documentos novos da SEC (texto completo do EDGAR) e da CVM com as palavras e/ou do ticker (a cada 15 min). Cada regra dispara no máximo uma vez por dia (horário de Brasília); 'Rearmar' permite outro disparo no mesmo dia. Disparos novos ficam em negrito e somam no contador da barra de status; clique para marcar como visto (notícias abrem no site do veículo). Preços: os mesmos do W (brapi com cache de 15 min, EUA via Finnhub/Tiingo, COTAHIST no fim do dia) — não é tempo real; para poupar a cota da brapi, só são consultados no horário de pregão ('Verificar agora' consulta sempre). SALT PETR4 já preenche o ticker.",
    "Your own alert rules, evaluated by the worker every 60 s: price crosses above/below a level (it has to cross — if the security is already on the other side, it fires only after coming back and crossing again), day move ≥ X% (up, down or either), distance from the 52-week high/low (near: within X%, 0 = new high/low; away: X% or more), volume ≥ X times the average of the previous 20 sessions, news of the Brazil feed (NEWS) and of the international and research feeds (TOP, BI) with keywords (accent/case-insensitive, whole words) and/or tagged with the ticker, and new SEC (EDGAR full text) and CVM documents with the words and/or of the ticker (every 15 min). Each rule fires at most once per day (Brasília time); 'Re-arm' allows one more trigger the same day. New triggers are bold and add to the status-bar counter; click to mark as seen (news opens on the outlet's site). Prices: the same as W (brapi cached 15 min, US via Finnhub/Tiingo, end-of-day COTAHIST) — not real time; to spare the brapi quota they are only fetched during trading hours ('Check now' always fetches). SALT PETR4 pre-fills the ticker.",
  ],
  async render(v) {
    const tk0 = v.ctx.tails.find((x) => TICKER.test(x) && !/^\d+$/.test(x)) ?? "";
    const kindSel = el("select", { title: t("Tipo de regra", "Rule kind") },
      ...KINDS.map(([k, pt, en]) => el("option", { value: k }, t(pt, en)))) as HTMLSelectElement;
    const tkIn = el("input", { value: tk0, placeholder: "PETR4", style: { width: "80px" } }) as HTMLInputElement;
    const valIn = el("input", { type: "number", step: "any", min: "0", style: { width: "80px" } }) as HTMLInputElement;
    const dirSel = el("select") as HTMLSelectElement;
    const wordsIn = el("input", { placeholder: t("petrobras, dividendos, pré-sal", "petrobras, dividends, pre-salt"), style: { width: "220px" } }) as HTMLInputElement;
    const noteIn = el("input", { placeholder: t("nota (opcional)", "note (optional)"), style: { width: "150px" } }) as HTMLInputElement;
    const lab = (pt: string, en: string, input: HTMLElement) => el("label", {}, t(pt, en), input);
    const valLab = lab("Valor", "Value", valIn), dirLab = lab("Direção", "Direction", dirSel), wordsLab = lab("Palavras-chave", "Keywords", wordsIn);
    const sync = () => {
      const k = kindSel.value;
      dirSel.replaceChildren(...(DIRS[k] ?? []).map(([d, pt, en]) => el("option", { value: d }, t(pt, en))));
      dirLab.style.display = DIRS[k] ? "" : "none";
      valLab.style.display = WORDY.has(k) ? "none" : "";
      wordsLab.style.display = WORDY.has(k) ? "" : "none";
      valIn.placeholder = { above: "40,00", below: "35,00", move: "3", high52: "0", low52: "0", volume: "2" }[k] ?? "";
      tkIn.placeholder = WORDY.has(k) ? t("(opcional)", "(optional)") : "PETR4";
    };
    kindSel.addEventListener("change", sync);
    sync();
    // "Create alert from this…" on a figure (panelfx.ts) leaves the kind and level here; the user checks and presses Criar regra.
    let pre = null as ReturnType<typeof takeAlertPrefill>;
    try { pre = takeAlertPrefill(sessionStorage); } catch { /* storage off */ }
    if (pre) {
      kindSel.value = pre.kind;
      sync();
      tkIn.value = pre.ticker;
      valIn.value = String(pre.value);
      if (pre.dir) dirSel.value = pre.dir;
      toast(t("Alerta preenchido a partir do número: confira o tipo e o valor e clique em Criar regra", "Alert filled from the figure: check the kind and value, then click Create rule"), 6000);
    }
    const create = async () => {
      const rule: Record<string, unknown> = { kind: kindSel.value, ticker: tkIn.value.trim().toUpperCase() || null, note: noteIn.value.trim() || null };
      if (WORDY.has(kindSel.value)) rule.words = wordsIn.value;
      else rule.value = Number(valIn.value.replace(",", "."));
      if (DIRS[kindSel.value]) rule.dir = dirSel.value;
      try {
        await post("/api/salt/rules", { op: "create", rule });
        toast(t("Regra criada — verificando…", "Rule created — checking…"));
        valIn.value = "";
        wordsIn.value = "";
        noteIn.value = "";
        await paint();
        post("/api/salt/check", {}).then(() => { saltTick(); return paint(); }).catch(() => null);
      } catch (e) {
        toast(errMsg(e));
      }
    };
    [valIn, wordsIn, noteIn, tkIn].forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") void create(); }));
    const form = el("div", { class: "form" }, lab("Regra", "Rule", kindSel), lab("Ticker", "Ticker", tkIn), valLab, dirLab, wordsLab,
      lab("Nota", "Note", noteIn), el("button", { class: "btn primary", onclick: create }, t("Criar regra", "Create rule")));

    const ruleOp = async (body: Record<string, unknown>) => {
      try {
        await post("/api/salt/rules", body);
        await paint();
      } catch (e) {
        toast(errMsg(e));
      }
    };
    const ackIds = async (ids: number[] | "all") => {
      try {
        await post("/api/salt/ack", { ids });
        saltTick();
        await paint();
      } catch (e) {
        toast(errMsg(e));
      }
    };
    v.tool.replaceChildren(
      el("button", { class: "btn", onclick: async () => {
        toast(t("Verificando as regras…", "Checking the rules…"));
        try {
          const r = await post("/api/salt/check", {});
          toast(t(`${r.checked ?? 0} regras verificadas · ${r.fired ?? 0} disparos`, `${r.checked ?? 0} rules checked · ${r.fired ?? 0} triggers`));
          saltTick();
          await paint();
        } catch (e) {
          toast(errMsg(e));
        }
      }, title: t("Avaliar todas as regras agora", "Evaluate every rule now") }, t("Verificar agora", "Check now")),
      el("button", { class: "btn", onclick: () => ackIds("all") }, t("Marcar todos como vistos", "Mark all as seen")),
      el("span", { class: "tb-gap" }),
      notifyToggle());

    const trigCols: Col<any>[] = [
      { key: "at", label: t("Hora", "Time"), width: "70px", num: true, fmt: (x) => when(x), title: (r) => dateTime(r.at) },
      { key: "ticker", label: "Ticker", width: "76px",
        fmt: (x) => (x ? el("a", { href: "#", class: "tkchip", title: t(`Carregar ${x} no grupo`, `Load ${x} into the group`),
                                   onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(x); } }, x) : "") },
      { key: "kind", label: t("Tipo", "Kind"), width: "76px", fmt: (x) => t(...(KIND_SHORT[x] ?? [x, x])) },
      { key: "message", label: t("Disparo", "Trigger"), fmt: (_x, r) => triggerText(r), raw: (r) => triggerText(r),
        title: (r) => [triggerText(r), ...((r.detail?.titles as string[] | undefined) ?? []).slice(0, -1), r.detail?.source ? `${t("fonte", "source")} ${r.detail.source}` : ""]
          .filter(Boolean).join("\n") },
      { key: "rule_id", label: t("Regra", "Rule"), width: "48px", num: true, fmt: (x) => `#${x}` },
    ];
    const ruleCols: Col<any>[] = [
      { key: "id", label: "#", num: true },
      { key: "ticker", label: "Ticker" },
      { key: "kind", label: t("Condição", "Condition"), fmt: (_x, r) => describeRule(r), raw: (r) => describeRule(r), title: (r) => r.note ?? undefined },
      { key: "last_seen", label: t("Última leitura", "Last reading"),
        fmt: (s, r) => r.last_error ? el("span", { class: "down", title: r.last_error }, t("erro", "error"))
          : !s ? "" : r.kind === "news" ? t(`${s.new_items} novas · ${s.matches} batem`, `${s.new_items} new · ${s.matches} match`)
          : r.kind === "docs" ? t(`${s.new_items} novos · ${s.matches} vistos`, `${s.new_items} new · ${s.matches} seen`)
          : `${num(s.last)} · ${date(s.date)}`,
        title: (r) => r.last_error ?? (r.last_checked_at ? `${t("Verificada", "Checked")} ${dateTime(r.last_checked_at)}${r.last_seen?.source ? ` · ${r.last_seen.source}` : ""}` : undefined) },
      { key: "fired_day", label: t("Disparou", "Fired"), fmt: (x, r) => (x ? `${date(x)}${r.rearm ? t(" · rearmada", " · re-armed") : ""}` : "") },
      { key: "enabled", label: t("Ativa", "On"), fmt: (on, r) => {
          const cb = el("input", { type: "checkbox", class: "switch", checked: on, "aria-label": t("Regra ligada", "Rule on"), title: t("Ligar/desligar a regra", "Turn the rule on/off") }) as HTMLInputElement;
          cb.addEventListener("click", (e) => e.stopPropagation());
          cb.addEventListener("change", () => ruleOp({ op: "update", id: r.id, rule: { enabled: cb.checked } }));
          return cb;
        } },
      { key: "note", label: t("Nota", "Note"), cls: () => "muted" },
      { key: "actions", label: "", fmt: (_x, r) => el("span", { class: "tl-acts" },
          el("button", { class: "btn", disabled: !r.fired_day || r.rearm, title: t("Permitir mais um disparo hoje", "Allow one more trigger today"),
                         onclick: (e: Event) => { e.stopPropagation(); void ruleOp({ op: "rearm", id: r.id }); } }, t("Rearmar", "Re-arm")),
          el("button", { class: "btn danger", title: t("Excluir a regra (o histórico de disparos fica)", "Delete the rule (the trigger log stays)"),
                         onclick: (e: Event) => { e.stopPropagation(); if (confirm(t(`Excluir a regra #${r.id}?`, `Delete rule #${r.id}?`))) void ruleOp({ op: "delete", id: r.id }); } }, "×")) },
    ];
    const openTrigger = (r: any) => {
      if (!r.acked) {
        r.acked = true;
        post("/api/salt/ack", { ids: [r.id] }).then(() => saltTick()).catch(() => null);
      }
      if (r.link) {
        if (canView(r.link)) openDoc(v, { link: r.link, subject: r.message }, () => v.retail(v.ctx.tails));
        else window.open(r.link, "_blank", "noopener");
      }
    };

    let first = true;
    const holder = el("div");
    async function paint() {
      if (first) loading(v, t("regras de alerta", "alert rules"));
      try {
        const d = await api("/api/salt?days=30&limit=500", { signal: v.signal });
        const scroll = v.body.scrollTop;
        const trig = d.triggers as any[];
        fill(holder,
          el("div", { class: "sect" }, t(`Disparos (30 dias) · ${d.unacked_count} novos`, `Triggers (30 days) · ${d.unacked_count} new`)),
          trig.length ? lined(table(trig, trigCols, { fit: true, numbered: true, onRow: openTrigger, rowClass: (r) => (r.acked ? "" : "tl-new") }))
            : el("div", { class: "empty" }, t("Nenhum disparo ainda.", "No triggers yet.")),
          el("div", { class: "sect" }, t(`Regras (${d.rules.length})`, `Rules (${d.rules.length})`)),
          d.rules.length ? lined(table(d.rules, ruleCols, { sortable: true }))
            : el("div", { class: "empty" }, t("Nenhuma regra — crie uma acima (ex.: PETR4 cruza acima de 40).", "No rules — create one above (e.g. PETR4 crosses above 40).")),
          el("div", { class: "note" }, d.status?.note ?? "",
            d.status?.last_error ? el("div", { class: "down" }, `${t("Último erro", "Last error")}: ${d.status.last_error}` ) : null,
            !d.status?.poller ? el("div", {}, t("Verificação automática desligada neste worker (modo fixtures ou poller não iniciado) — use 'Verificar agora'.",
                                                "Automatic checks are off in this worker (fixtures mode or poller not started) — use 'Check now'.")) : null));
        if (first) fill(v.body, form, holder);
        else v.body.scrollTop = scroll;
        v.setExport(() => tableExport("alertas-salt", trig, trigCols));
        v.status({ source: t("regras locais", "local rules"), ingested: d.status?.last_run,
                   base: `${d.rules.length} ${t("regras", "rules")} · ${trig.length} ${t("disparos", "triggers")}`,
                   badge: d.status?.last_error ? "error" : "fresh",
                   badgeText: d.unacked_count ? `${d.unacked_count} ${t("novos", "new")}` : t("em dia", "up to date") });
      } catch (e) {
        if (first) showError(v, e);
      }
      first = false;
    }
    await paint();
    if (tk0) tkIn.focus();
    v.every(60_000, paint, { when: () => holder.isConnected });
  },
});

// ================================================================== QL — read-only SQL over the cache

const QL_DEFAULT = "SELECT ticker, max(date) AS last_date, count(*) AS bars\nFROM price_bar\nGROUP BY ticker\nORDER BY bars DESC";

register({
  name: "QL",
  title: ["Consulta SQL ao cache local", "SQL query over the local cache"],
  usage: "QL [tabela]",
  help: [
    "Console SQL somente leitura sobre o banco local do worker (SQLite): preços importados, fatos CVM, notícias, alertas, razão da carteira, caches. Uma única consulta SELECT ou WITH por vez; escrita, ATTACH, PRAGMA e várias instruções são recusadas em três camadas (verificação do texto, autorizador do SQLite e conexão aberta em modo somente leitura). Limites: até 5000 linhas, 8 s por consulta, células longas cortadas em 4000 caracteres. A tabela kv (caches) só pode ser lida pela cópia filtrada kv_public, sem chaves ou valores com cara de credencial; as chaves de API ficam no Gerenciador de Credenciais do Windows, nunca no banco, e qualquer célula com o valor de uma delas sairia como [redacted]. Ctrl+Enter executa; clique numa tabela à esquerda para consultá-la ou numa coluna para inseri-la; 'QL price_bar' abre a tabela. Isto é SQL, não BQL.",
    "Read-only SQL console over the worker's local database (SQLite): imported prices, CVM facts, news, alerts, the portfolio ledger, caches. One SELECT or WITH query at a time; writes, ATTACH, PRAGMA and multiple statements are refused in three layers (text check, SQLite authorizer and a connection opened read-only). Limits: up to 5000 rows, 8 s per query, long cells cut at 4000 characters. The kv table (caches) is readable only through the filtered copy kv_public, without credential-like keys or values; API keys live in Windows Credential Manager, never in the database, and any cell holding one's value would come out as [redacted]. Ctrl+Enter runs; click a table on the left to query it or a column to insert it; 'QL price_bar' opens that table. This is SQL, not BQL.",
  ],
  async render(v) {
    const ta = el("textarea", { class: "field tl-sql", spellcheck: "false", "aria-label": "SQL" }) as HTMLTextAreaElement;
    ta.value = load<string>("pbb.ql.sql", QL_DEFAULT);
    const limitSel = el("select", { title: t("Máximo de linhas", "Row limit") },
      ...[100, 1000, 5000].map((n) => el("option", { value: n, selected: n === load<number>("pbb.ql.limit", 1000) }, `${n} ${t("linhas", "rows")}`))) as HTMLSelectElement;
    const exSel = el("select", { title: t("Exemplos", "Examples") }, el("option", { value: "" }, t("Exemplos…", "Examples…"))) as HTMLSelectElement;
    const side = el("div", { class: "tl-side" }, el("div", { class: "muted tl-pad" }, t("carregando esquema…", "loading schema…")));
    const msg = el("div", { class: "note tl-msg" }, t("Ctrl+Enter executa · somente leitura", "Ctrl+Enter runs · read-only"));
    const res = el("div", { class: "tl-res" });
    const outsideNote = el("div", { class: "note warn tl-msg", style: { display: "none" } });
    v.body.replaceChildren(el("div", { class: "tl-split" }, side, el("div", { class: "tl-main" }, outsideNote, ta, msg, res)));

    const insert = (text: string) => {
      const a = ta.selectionStart ?? ta.value.length, b = ta.selectionEnd ?? a;
      ta.value = ta.value.slice(0, a) + text + ta.value.slice(b);
      ta.focus();
      ta.selectionStart = ta.selectionEnd = a + text.length;
    };
    let seq = 0;
    const exec = async () => {
      const sql = ta.value.trim();
      if (!sql) return;
      save("pbb.ql.sql", ta.value);
      save("pbb.ql.limit", Number(limitSel.value));
      const my = ++seq;
      res.replaceChildren(el("div", { class: "muted tl-pad" }, t("Executando…", "Running…")));
      try {
        const d = await api(`/api/ql?${qs({ sql, limit: limitSel.value })}`, { signal: v.signal });
        if (my !== seq) return;
        const numeric = d.columns.map((_: string, i: number) => {
          const vals = d.rows.map((r: any[]) => r[i]).filter((x: unknown) => x !== null && x !== undefined);
          return vals.length > 0 && vals.every((x: unknown) => typeof x === "number");
        });
        const cols: Col<any>[] = d.columns.map((c: string, i: number) => ({ key: `c${i}`, label: c, num: numeric[i],
          fmt: (x: unknown) => (typeof x === "number" ? String(x) : (x as any)), title: (r: any) => (typeof r[`c${i}`] === "string" && r[`c${i}`].length > 40 ? r[`c${i}`] : undefined) }));
        const rows = d.rows.map((r: unknown[]) => Object.fromEntries(r.map((x, i) => [`c${i}`, x])));
        res.replaceChildren(d.columns.length
          ? lined(table(rows, cols, { sortable: true, numbered: true }))
          : el("div", { class: "empty" }, t("Consulta sem colunas.", "Query returned no columns.")));
        msg.replaceChildren(`${d.row_count}${d.truncated ? "+" : ""} ${t("linhas", "rows")} · ${d.elapsed_ms} ms`,
          d.truncated ? el("span", { class: "down" }, t(` · cortado em ${d.limit} linhas`, ` · cut at ${d.limit} rows`)) : "",
          d.truncated_cells ? t(` · ${d.truncated_cells} células longas cortadas`, ` · ${d.truncated_cells} long cells cut`) : "",
          d.redacted_cells ? el("span", { class: "down" }, t(` · ${d.redacted_cells} células ocultadas (segredo)`, ` · ${d.redacted_cells} cells redacted (secret)`)) : "");
        v.setExport(() => ({ name: "ql", header: d.columns, rows: d.rows }));
        v.status({ source: "SQLite (cache local)", base: `${d.row_count} ${t("linhas", "rows")} · ${d.elapsed_ms} ms`,
                   badge: "fresh", badgeText: t("somente leitura", "read-only") });
      } catch (e) {
        if ((e as Error)?.name === "AbortError" || my !== seq) return;
        res.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Consulta recusada ou inválida", "Query refused or invalid")), el("div", {}, errMsg(e))));
        v.status({ source: "SQLite (cache local)", badge: "error", badgeText: t("erro", "error") });
      }
    };
    ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        void exec();
      }
      if ((e.ctrlKey || e.metaKey) && ["c", "x"].includes(e.key.toLowerCase())) e.stopPropagation(); // keep the panel's TSV copy out of the editor
    });
    exSel.addEventListener("change", () => {
      if (exSel.value) {
        ta.value = exSel.value;
        exSel.value = "";
        void exec();
      }
    });
    // Plain-language question → SQL written by the AI into the editor (shown, not run: Run executes it read-only).
    const askIn = el("input", { placeholder: t("✦ pergunte em português (IA escreve o SQL)", "✦ ask in plain language (AI writes the SQL)"),
                                style: { width: "280px" } }) as HTMLInputElement;
    ta.addEventListener("input", () => { outsideNote.style.display = "none"; });
    askIn.addEventListener("keydown", async (e) => {
      if (e.key !== "Enter" || !askIn.value.trim()) return;
      e.stopPropagation();
      askIn.disabled = true;
      outsideNote.style.display = "none";
      try {
        const r = await (await import("./ai")).nlSql(askIn.value);  // ASK loads on demand (boot bundle budget)
        ta.value = r.sql;
        const out = r.outside_schema ?? [];
        const cls: Record<string, string> = { personal: t("pessoal", "personal"), never: t("restrita", "restricted"), unclassified: t("sem classe", "unclassified") };
        outsideNote.style.display = out.length ? "" : "none";
        outsideNote.textContent = out.length
          ? t("Lê tabelas fora do que a IA pode ver: ", "Reads tables outside what the AI can see: ") + out.map((o) => `${o.table} (${cls[o.class] ?? o.class})`).join(", ")
          : "";
        toast(`${r.explanation}${r.invalid ? ` — ${r.invalid}` : ""} · US$ ${num(r.cost, 4)}`, 8000);
      } catch (err) {
        toast(String((err as Error).message));
      } finally {
        askIn.disabled = false;
      }
    });
    v.tool.replaceChildren(el("button", { class: "btn primary", onclick: () => exec() }, t("Executar", "Run")), limitSel, exSel, askIn);

    try {
      const s = await api("/api/ql/schema", { signal: v.signal });
      exSel.append(...s.examples.map((x: any) => el("option", { value: x.sql }, bi(x.label))));
      side.replaceChildren(el("div", { class: "sect" }, t(`Tabelas (${s.tables.length})`, `Tables (${s.tables.length})`)),
        ...s.tables.map((tb: any) => {
          const cols = el("div", { style: { display: "none" } }, ...tb.columns.map((c: any) =>
            el("div", { class: "tl-col", title: `${c.name} ${c.type}${c.pk ? " PK" : ""}`, onclick: () => insert(c.name) }, `${c.name} `, el("span", { class: "muted" }, c.type.toLowerCase()))));
          const head = el("div", { class: `tl-tbl ${tb.blocked ? "tl-blocked" : ""}`, title: bi(tb.note) || `${tb.name} · ${tb.type}`,
            onclick: (e: Event) => {
              if ((e as MouseEvent).altKey || tb.blocked) { cols.style.display = cols.style.display === "none" ? "" : "none"; return; }
              ta.value = `SELECT *\nFROM ${tb.name}\nLIMIT 100`;
              cols.style.display = "";
              void exec();
            } }, tb.name, el("span", { class: "n" }, tb.blocked ? "🔒" : tb.rows ?? ""));
          return el("div", {}, head, cols);
        }),
        el("div", { class: "note" }, `${s.engine} · ${t("máx.", "max")} ${s.limits.max_rows} ${t("linhas", "rows")} · ${s.limits.timeout_s} s`));
      const want = v.ctx.tails[0]?.toLowerCase();
      const hit = want && s.tables.find((tb: any) => tb.name.toLowerCase() === want && !tb.blocked);
      if (hit) ta.value = `SELECT *\nFROM ${hit.name}\nLIMIT 100`;
    } catch (e) {
      side.replaceChildren(el("div", { class: "err" }, errMsg(e)));
    }
    await exec();
  },
});

// ================================================================== NSE — full-text search over the own corpus

const NSE_SOURCES: [string, string, string, string][] = [
  ["news", "Notícias Brasil", "Brazil news", "BRASIL"], ["bi", "Imprensa global e pesquisa", "Global press and research", "GLOBAL"], ["cvm", "CVM", "CVM", "CVM"], ["sec", "SEC", "SEC", "SEC"],
  ["doc", "Documentos abertos", "Opened documents", "DOC"]];
const srcLabel = (s: string) => { const x = NSE_SOURCES.find(([k]) => k === s); return x ? t(x[1], x[2]) : s; };
const NSE_PAGE = 100, NSE_RANKED = [3, 10, 25];
const NSE_DATES: [number, string, string][] = [[0, "Todas as datas", "All Dates"], [1, "Últimas 24 horas", "Last 24 hours"], [7, "Últimos 7 dias", "Last 7 days"], [30, "Últimos 30 dias", "Last 30 days"], [365, "Último ano", "Last year"]];
/** A document of the SEC's own full-text search, in the shape of an NSE hit. */
const fromEdgar = (i: any): any => ({ key: `edgar:${i.id}`, source: "sec", date: i.date, title: i.company && !plain(i.title).startsWith(i.company) ? `${i.company}: ${i.title}` : i.title, snippet: i.snippet ?? "", link: i.url,
  tickers: i.tickers ?? [], publisher: "SEC EDGAR", code: i.form || "SEC", online: true });

register({
  name: "NSE",
  title: ["Busca de notícias e documentos", "News and document search"],
  usage: "NSE <termos> [F:NEWS,BI,CVM,SEC,DOC] [TK:PETR4] [O:VEICULO] [D:AAAA-MM-DD] [U:AAAA-MM-DD] [ORD:DATA]",
  help: [
    "Busca de texto completo (SQLite FTS5) no que o terminal já guardou: notícias do feed Brasil, imprensa internacional, imprensa setorial, bancos centrais e pesquisa (título e lead), documentos IPE da CVM nos arquivos anuais já baixados, o log do ALRT e os documentos abertos no visualizador. Sem acento e sem maiúsculas, prefixo automático (dividend acha dividendos), \"frase exata\", -termo para excluir e a|b para um ou outro. Top Ranked mostra os mais relevantes (More » abre mais) e Time Ordered o resto por data, em páginas. Search News abre a busca avançada; Actions reindexa, cria alerta (SALT), exporta e leva ao DS; Custom Searches guarda buscas (as mesmas do TOP e do First Word); Translate traduz os títulos com a sua chave; Key Themes mostra os termos que se repetem no resultado; Sources filtra tipos e veículos; All Dates a janela; Time ordena tudo por data; polegares guardam o que é relevante por busca e reordenam. Com SEC nas fontes, a busca de texto completo do EDGAR entra num bloco à parte. Notícia abre no leitor, documento no visualizador; número + Enter abre a linha.",
    "Full-text search (SQLite FTS5) over what the terminal stored: the Brazil feed, international press, trade press, central banks and research (title and lead), CVM IPE filings of the yearly files already downloaded, the ALRT log, and documents opened in the viewer. Accent- and case-insensitive, automatic prefix (dividend finds dividends), \"exact phrase\", -term to exclude and a|b for either. Top Ranked lists the most relevant (More » opens more) and Time Ordered the rest by date, in pages. Search News opens the advanced search; Actions re-indexes, creates an alert (SALT), exports and goes to DS; Custom Searches keeps searches (shared with TOP and First Word); Translate translates the titles with your key; Key Themes shows the terms that repeat in the result; Sources filters kinds and outlets; All Dates the window; Time orders everything by date; thumbs keep what is relevant per search and re-rank. With SEC among the sources, EDGAR's full-text search comes in a block of its own. A story opens in the reader, a document in the viewer; a number + Enter opens the row.",
  ],
  async render(v) {
    const { terms, opts: O } = parseNse(v.ctx.tails);
    if (terms) recordNse(v.ctx.tails);
    const go = (q: string, o: Partial<NseOpts> = {}) => v.retail(nseTails(q, { ...O, ...o }));
    const low = terms.toLowerCase();
    let prefs = { ...newsPrefs(), min: 0 };
    let rankedN = 0;                     // index in NSE_RANKED
    let page = 0, total = 0;
    let ranked: any[] = [], timed: any[] = [], mine: any[] = [], edgar: { rows: any[]; total: number; error: string; pending: boolean } | null = null;
    let last: any = null, seq = 0, relHidden = false;
    let hideDisliked = true;
    const marks = () => feedback()[fbKey(low)];

    // ---- red bar
    const rbtn = (label: string, run: (a: HTMLElement) => void, cls = "nse-rbtn", title = "") => el("button", { type: "button", class: cls, title, onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label);
    const menu = (items: () => MenuItem[]) => (a: HTMLElement) => openMenu(a, items(), { plain: true });
    const reindex = async (full: boolean) => {
      toast(t("Indexando…", "Indexing…"));
      try {
        const r = await post("/api/nse/reindex", full ? { full: true } : {}, {}, { timeoutMs: 180_000 });
        toast(t(`Índice atualizado (${r.ms ?? "?"} ms)`, `Index updated (${r.ms ?? "?"} ms)`));
        v.retail(v.ctx.tails);
      } catch (e) {
        toast(errMsg(e));
      }
    };
    const words = () => queryTokens(low).filter((x) => !x.startsWith("-")).map((x) => x.replace(/"/g, ""));
    const actions = (): MenuItem[] => [
      { label: t("Reindexar o que mudou", "Re-index what changed"), run: () => void reindex(false) },
      { label: t("Reconstruir o índice inteiro…", "Rebuild the whole index…"), run: () => { if (confirm(t("Apagar o índice e reconstruir a partir das fontes guardadas?", "Drop the index and rebuild it from the stored sources?"))) void reindex(true); } },
      { label: t("Criar alerta com estes termos…", "Create an alert from these terms…"), sep: true, disabled: !terms, run: () => alertDialog(v, { words: words().join(", "), ticker: O.ticker, note: `NSE: ${low}`.slice(0, 200) }) },
      { label: t("Abrir a busca no DS (documentos)", "Open the search in DS (documents)"), disabled: !terms, run: () => v.run(`${O.ticker ? `${O.ticker} ` : ""}DS ${terms}`) },
      { label: t("Feed ao vivo com estes termos (NEWS)", "Live feed with these terms (NEWS)"), disabled: !terms, run: () => v.run(liveCmd()) },
      { label: t("Exportar CSV", "Export CSV"), sep: true, disabled: !rows.length, run: () => v.exportCsv?.() },
      { label: t("Feeds coletados…", "Collected feeds…"), run: () => feedsDialog(v) },
    ];
    const liveCmd = () => `NEWS${words().map((w) => ` Q:${w.toUpperCase().replace(/\s+/g, "_")}`).join("")}`;
    const current = (): SearchState => ({ terms: queryTokens(low).map((x) => x.replace(/"/g, "")), sources: O.outlets, dates: "all", ticker: O.ticker || undefined });
    const applySearch = (s: SearchState) => v.retail(nseTails(s.terms.map((x) => (/\s/.test(x.trim()) && !x.startsWith("-") ? `"${x.trim()}"` : x.trim())).join(" "),
      { ...O, outlets: s.sources, ticker: s.ticker ?? "", since: s.dates === "all" ? "" : daysAgo(s.dates === "today" ? 0 : s.dates === "24h" ? 1 : s.dates === "7d" ? 7 : 30, settings.tz), until: "" }));
    const advanced = () => {
      const toks = queryTokens(low);
      const all = input(toks.filter((x) => !x.startsWith("-") && !x.startsWith('"')).join(" "), { placeholder: "petrobras dividend" });
      const phrase = input((toks.find((x) => x.startsWith('"')) ?? "").replace(/"/g, ""), { placeholder: t("fato relevante", "material fact") });
      const minus = input(toks.filter((x) => x.startsWith("-")).map((x) => x.slice(1).replace(/"/g, "")).join(" "));
      const tkr = input(O.ticker, { placeholder: "PETR4, AAPL.US" });
      const since = el("input", { class: "field sm dd-in", type: "date", value: O.since }) as HTMLInputElement, until = el("input", { class: "field sm dd-in", type: "date", value: O.until }) as HTMLInputElement;
      const outlet = input(O.outlets.join(", "), { placeholder: t("qualquer", "any") });
      const kinds = NSE_SOURCES.map(([k]) => { const c = check(srcLabel(k), !O.sources.length || O.sources.includes(k)); return { k, ...c }; });
      docDialog(v, t("Buscar notícias", "Search News"), [field(t("Todas as palavras", "All these words"), all, t("a|b = um ou outro", "a|b = either")), field(t("Frase exata", "Exact phrase"), phrase), field(t("Sem estas palavras", "None of these"), minus), field(t("Ativo", "Security"), tkr),
        field(t("Veículo", "Outlet"), outlet, t("separados por vírgula", "comma-separated")), field(t("De", "From"), since), field(t("Até", "To"), until), el("div", { class: "dd-sect" }, t("Fontes", "Sources")), el("div", { class: "nwk-srcs" }, ...kinds.map((k) => k.row))],
        [{ label: t("Buscar", "Search"), primary: true, run: () => {
          const q = nseQuery({ all: all.value, phrase: phrase.value, exclude: minus.value });
          if (!q.replace(/-\S+/g, "").trim()) throw new Error(t("Dê ao menos uma palavra ou frase", "Give at least one word or phrase"));
          const on = kinds.filter((k) => k.box.checked).map((k) => k.k);
          go(q, { ticker: tkr.value.trim().toUpperCase(), since: since.value, until: until.value, outlets: outlet.value.split(",").map((x) => x.trim()).filter(Boolean), sources: on.length === kinds.length ? [] : on });
        } }]);
    };
    const themesBtn = rbtn(t("Temas-chave", "Key Themes"), () => themes.toggle(), "nse-yellowbtn");
    const facetQ = () => qs({ q: terms, source: O.sources.join(",") || undefined, ticker: O.ticker || undefined, since: O.since || undefined, until: O.until || undefined, outlet: O.outlets.join("|") || undefined });
    let facets: any = null;
    const loadFacets = async () => (facets ??= await api<any>(`/api/newspages/nse?${facetQ()}`, { signal: v.signal, timeoutMs: 60_000 }));
    const themes = new ThemesStrip({ key: () => facetQ(), button: () => themesBtn, pick: (th) => go(`${low} ${/\s/.test(th.terms[0]) ? `"${th.terms[0]}"` : th.terms[0]}`),
      load: async () => {
        if (!terms) return { themes: [], note: "" };
        const d = await loadFacets();
        return { note: t(`Termos que se repetem em ${d.sampled} de ${d.total} títulos do resultado (sem IA)`, `Terms repeated in ${d.sampled} of ${d.total} titles of the result (no AI)`),
          themes: d.themes.map((x: any): Theme => ({ label: x.label, terms: [x.term], n: x.n, detail: t(`em ${x.n} títulos; clique refina a busca`, `in ${x.n} titles; click refines the search`) })) };
      } });
    const pageLbl = el("span", { class: "nse-pagelbl" });
    const redBar = el("div", { class: "nse-redbar", role: "toolbar" },
      rbtn(t("Buscar notícias", "Search News"), advanced),
      rbtn(`${t("Ações", "Actions")} ▾`, menu(actions)),
      rbtn(t("Buscas salvas", "Custom Searches"), menu(() => searchItems(v, { current, apply: applySearch }))),
      rbtn(`${t("Traduzir", "Translate")} ▾`, menu(() => translateItems(prefs, () => { prefs = { ...newsPrefs(), min: 0 }; draw(); void rankShown(); }).slice(0, 2))),
      themesBtn, el("span", { class: "nse-sp" }), pageLbl,
      el("button", { type: "button", class: "nse-rtitle", title: t("Feed ao vivo com estes termos (NEWS)", "Live feed with these terms (NEWS)"), onclick: () => v.run(terms ? liveCmd() : "NEWS") }, "News Feed"));

    // ---- amber box and filters
    const search = el("input", { class: "nse-fin", placeholder: terms ? t("acrescentar termo…", "add a term…") : t("buscar: petrobras \"fato relevante\" -debêntures", "search: petrobras \"material fact\" -debentures"), spellcheck: "false", "aria-label": t("Termos da busca", "Search terms") }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && search.value.trim()) go(`${low} ${search.value}`.trim());
      else if (e.key === "Backspace" && !search.value && terms) go(queryTokens(low).slice(0, -1).join(" "));
      else if (e.key === "Escape") search.blur();
    });
    const tkIn = el("input", { class: "nse-tkin", value: O.ticker, placeholder: "ticker", title: t("Filtrar por ticker", "Filter by ticker"), spellcheck: "false" }) as HTMLInputElement;
    tkIn.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") go(low, { ticker: tkIn.value.trim().toUpperCase() }); else if (e.key === "Escape") tkIn.blur(); });
    const pill = (label: string, drop: () => void) => el("span", { class: "nse-pill" }, label, " ", el("button", { type: "button", class: "nse-px", title: t("Remover", "Remove"), onclick: drop }, "×"));
    const toks = queryTokens(low);
    const pills = [...toks.map((x, i) => pill(x, () => go(toks.filter((_, k) => k !== i).join(" ")))),
      ...(O.ticker ? [pill(O.ticker, () => go(low, { ticker: "" }))] : []), ...O.sources.map((s) => pill(srcLabel(s), () => go(low, { sources: O.sources.filter((x) => x !== s) }))),
      ...O.outlets.map((o) => pill(titleCase(o), () => go(low, { outlets: O.outlets.filter((x) => x !== o) }))),
      ...(O.since || O.until ? [pill(`${O.since || "…"} – ${O.until || t("hoje", "today")}`, () => go(low, { since: "", until: "" }))] : [])];
    const gbtn = (label: string, run: (a: HTMLElement) => void, o: { on?: boolean; title?: string } = {}) => el("button", { type: "button", class: `nse-gbtn${o.on ? " on" : ""}`, title: o.title, "aria-pressed": o.on === undefined ? undefined : String(o.on), onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label);
    const sourcesWin = async () => {
      const kinds = NSE_SOURCES.map(([k]) => { const c = check(srcLabel(k), !O.sources.length || O.sources.includes(k)); return { k, ...c }; });
      const outBox = el("div", { class: "nwk-srcs" }, terms ? t("Carregando os veículos…", "Loading the outlets…") : t("Digite uma busca para ver os veículos.", "Type a search to see the outlets."));
      const picked = new Set(O.outlets.map((x) => x.toUpperCase()));
      docDialog(v, t("Fontes", "Sources"), [el("div", { class: "dd-sect" }, t("Tipos", "Kinds")), el("div", { class: "nwk-srcs" }, ...kinds.map((k) => k.row)), el("div", { class: "dd-sect" }, t("Veículos neste resultado", "Outlets in this result")), outBox],
        [{ label: t("Aplicar", "Apply"), primary: true, run: () => {
          const on = kinds.filter((k) => k.box.checked).map((k) => k.k);
          if (!on.length) throw new Error(t("Escolha ao menos um tipo", "Choose at least one kind"));
          go(low, { sources: on.length === kinds.length ? [] : on, outlets: [...picked] });
        } }]);
      if (!terms) return;
      try {
        const d = await loadFacets();
        fill(outBox, ...(d.outlets.length ? d.outlets.map((o: any) => { const c = check(`${o.publisher} (${o.n})`, picked.has(o.publisher.toUpperCase())); c.box.addEventListener("change", () => { if (c.box.checked) picked.add(o.publisher.toUpperCase()); else picked.delete(o.publisher.toUpperCase()); }); return c.row; })
          : [el("span", { class: "dd-note" }, t("Nenhuma notícia com veículo neste resultado.", "No story with an outlet in this result."))]));
      } catch (e) {
        fill(outBox, el("span", { class: "down" }, errMsg(e)));
      }
    };
    const days = NSE_DATES.find(([n]) => n > 0 && O.since === daysAgo(n, settings.tz) && !O.until);
    const dateLabel = !O.since && !O.until ? t("Todas as datas", "All Dates") : days ? t(days[1], days[2]) : `${O.since || "…"} – ${O.until || t("hoje", "today")}`;
    const dateMenu = (): MenuItem[] => [...NSE_DATES.map(([n, pt, en]): MenuItem => ({ label: t(pt, en), checked: n ? days?.[0] === n : !O.since && !O.until, run: () => go(low, { since: n ? daysAgo(n, settings.tz) : "", until: "" }) })),
      { label: t("Período…", "Custom range…"), sep: true, checked: !!(O.since || O.until) && !days, run: () => {
        const a = el("input", { class: "field sm dd-in", type: "date", value: O.since }) as HTMLInputElement, b = el("input", { class: "field sm dd-in", type: "date", value: O.until }) as HTMLInputElement;
        docDialog(v, t("Período", "Date range"), [field(t("De", "From"), a), field(t("Até", "To"), b)], [{ label: t("Aplicar", "Apply"), primary: true, run: () => {
          if (a.value && b.value && a.value > b.value) throw new Error(t("A data inicial é depois da final", "The first date is after the last one"));
          go(low, { since: a.value, until: b.value });
        } }]);
      } }];
    const thumbsMenu = (): MenuItem[] => {
      const m = Object.values(marks() ?? {}), up = m.filter((x) => x === 1).length, down = m.length - up;
      return [
        { label: t(`Ocultar os marcados como irrelevantes (${down})`, `Hide the ones marked not relevant (${down})`), checked: hideDisliked, run: () => { hideDisliked = true; draw(); } },
        { label: t("Mostrar todos", "Show all"), checked: !hideDisliked, run: () => { hideDisliked = false; draw(); } },
        { label: t(`Limpar as marcas desta busca (${m.length})`, `Clear this search's marks (${m.length})`), sep: true, disabled: !m.length, run: () => { const fb = feedback(); delete fb[fbKey(low)]; save(FB_KEY, fb); draw(); } }];
    };
    const thumbsBtn = gbtn("▲▼ ▾", (a) => openMenu(a, thumbsMenu(), { plain: true, alignRight: true }), { title: t("Relevância marcada por você nesta busca (▲▼ em cada linha)", "Relevance you marked in this search (▲▼ on each row)") });
    const aiHost = el("div", { class: "nwk-ailine" });
    v.tool.replaceChildren(el("div", { class: "nse-head" }, redBar, el("div", { class: "nse-fline" },
      el("div", { class: "nse-amber", onclick: (e: Event) => { if (e.target === e.currentTarget) search.focus(); } }, ...pills, search, tkIn, pills.length ? el("button", { type: "button", class: "nse-px", title: t("Limpar tudo", "Clear all"), onclick: () => v.retail([]) }, "⊗") : null),
      gbtn(`☰ ${t("Fontes", "Sources")}${O.sources.length + O.outlets.length ? ` (${O.sources.length + O.outlets.length})` : ""}`, () => void sourcesWin(), { on: O.sources.length + O.outlets.length > 0 }),
      gbtn(`${dateLabel} ▾`, (a) => openMenu(a, dateMenu(), { plain: true }), { on: !!(O.since || O.until) }),
      gbtn(`≡ ${t("Data", "Time")}`, () => go(low, { time: !O.time }), { on: O.time, title: t("Ordenar tudo por data (sem o bloco Top Ranked)", "Order everything by date (without the Top Ranked block)") }), thumbsBtn), themes.el, aiHost));
    pageLbl.hidden = true;

    if (!terms.trim()) {
      emptyState(v, "Digite termos de busca e Enter.", "Type search terms and press Enter.", ["NSE OIL", "NSE \"FATO RELEVANTE\" F:CVM", "NSE DIVIDENDOS ORD:DATA", "NSE COPOM|SELIC", "NSE 8-K RESULTS F:SEC"]);
      const saved = searches();
      if (saved.length) v.body.querySelector(".empty")?.append(el("div", { class: "ex" }, ...saved.slice(0, 12).map((s) => el("button", { class: "chip", onclick: () => applySearch(s) }, s.name))));
      try {
        const s = await api("/api/nse/stats?personal=1", { signal: v.signal });  // + the personal partition's counts
        const own = (id: string): number => s.personal?.[id] ?? 0;
        const all = s.total + Object.values(s.personal ?? {}).reduce((a: number, n: any) => a + Number(n || 0), 0);
        v.body.querySelector(".empty")?.append(el("div", { class: "muted tl-idx" }, `${t("Indexado", "Indexed")}: ${s.sources.map((x: any) => `${srcLabel(x.id)} ${num(x.docs + own(x.id), 0)}`).join(" · ")} · ${s.engine.toUpperCase()}`));
        v.status({ source: t("acervo local", "local corpus"), ingested: s.last_refresh, base: `${num(all, 0)} ${t("documentos", "documents")}`, badge: s.last_error ? "stale" : "fresh", badgeText: s.engine.toUpperCase() });
      } catch (e) {
        if (!isAbort(e)) v.status({ source: t("acervo local", "local corpus"), base: errMsg(e), badge: "error", badgeText: t("erro", "error") });
      }
      search.focus();
      return;
    }

    // ---- results
    loading(v, t("índice local (a 1ª busca indexa os arquivos já baixados)", "local index (the first search indexes the files already downloaded)"));
    let rows: any[] = [];                // every row on screen, as numbered
    const isStory = (r: any) => (r.source === "news" || r.source === "bi") && !canView(r.link);
    const storyOf = (r: any) => ({ key: r.story_key ?? r.key, source: r.source, publisher: r.publisher ?? srcLabel(r.source), code: r.code ?? "", group: "press", kind: "imprensa", title: plain(r.title), summary: r.summary ?? (plain(r.snippet) || null),
      url: r.link, published_at: r.date, latest: r.date, topics: [], cats: [], tickers: r.tickers ?? [], others: [], outlets: 1, regions: [] });
    const open = (r: any) => {
      if (isStory(r)) {
        const list = rows.filter(isStory);
        openStory(v, list.map(storyOf), list.indexOf(r), prefs);
      } else if (canView(r.link)) openDoc(v, { link: r.link, delivered: /^\d{4}-\d{2}-\d{2}$/.test(r.date ?? "") ? r.date : undefined, subject: plain(r.title), category: srcLabel(r.source) }, () => v.retail(v.ctx.tails));
      else if (r.link) window.open(r.link, "_blank", "noopener");
      else toast(t("Este item não tem link", "This item has no link"));
    };
    numberKeys(v, (n) => (rows[n - 1] ? (open(rows[n - 1]), true) : false));
    const mark = (key: string, x: 1 | -1) => { save(FB_KEY, setFeedback(feedback(), low, key, marks()?.[key] === x ? 0 : x)); draw(); };
    const row = (r: any, tone: "lime" | "amber") => {
      rows.push(r);
      const n = rows.length, m = marks()?.[r.key], vd = verdictOf(r.story_key ?? r.key), tr = shownTr(vd, prefs);
      return el("div", { class: `nse-row ${tone}${m === -1 ? " off" : ""}`, role: "button", tabindex: "0", onclick: () => open(r), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && e.target === e.currentTarget) { e.preventDefault(); e.stopPropagation(); open(r); } },
        title: [plain(r.title), plain(r.snippet), r.publisher ?? srcLabel(r.source), r.personal ? t("pessoal: log do ALRT ou documento aberto por você", "personal: ALRT log or a document you opened") : ""].filter(Boolean).join("\n\n") },
        el("span", { class: "nse-rn" }, `${n})`),
        el("span", { class: "nse-title" }, ...(tr ? [el("span", { class: "nws-trl" }, t("Tradução: ", "Translation: ")), tr] : [hl(r.title)]),
          r.personal ? el("span", { class: "nse-own" }, t("pessoal", "personal")) : null,
          r.tickers?.length ? el("span", { class: "nse-tks" }, ...r.tickers.slice(0, 2).map((k: string) => el("a", { href: "#", class: "nse-tk", "data-sec": k, onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(k); } }, k))) : null),
        el("span", { class: "nse-th" },
          el("button", { type: "button", class: m === 1 ? "on" : "", title: t("Relevante", "Relevant"), "aria-pressed": String(m === 1), onclick: (e: Event) => { e.stopPropagation(); mark(r.key, 1); } }, "▲"),
          el("button", { type: "button", class: m === -1 ? "on" : "", title: t("Irrelevante nesta busca", "Not relevant in this search"), "aria-pressed": String(m === -1), onclick: (e: Event) => { e.stopPropagation(); mark(r.key, -1); } }, "▼")),
        el("span", { class: `nse-src ${tone}`, title: r.publisher ?? srcLabel(r.source) }, (r.code ?? NSE_SOURCES.find(([k]) => k === r.source)?.[3] ?? r.source).slice(0, 6).toUpperCase() + (r.alert ? "*" : "")),
        el("span", { class: "nse-tm", title: r.date?.length > 10 ? dateTime(r.date) : r.date ?? "" }, when(r.date)));
    };
    const pages = () => Math.max(1, Math.ceil(total / NSE_PAGE));
    function paintPage() {
      pageLbl.hidden = false;
      fill(pageLbl, el("button", { type: "button", class: "nse-pgb", disabled: page <= 0, title: t("Página anterior", "Previous page"), onclick: () => void load(page - 1) }, "◂"),
        ` ${t("Página", "Page")} ${page + 1} ${t("de", "of")} ${pages()} `,
        el("button", { type: "button", class: "nse-pgb", disabled: page + 1 >= pages(), title: t("Próxima página", "Next page"), onclick: () => void load(page + 1) }, "▸"));
    }
    function draw() {
      const y = v.body.scrollTop;
      rows = [];
      const m = marks(), off = (r: any) => hideDisliked && m?.[r.key] === -1;
      const sec = O.time || page > 0 ? { top: [] as any[], rest: timed } : nseSections(ranked, timed, NSE_RANKED[rankedN], m);
      const rest = (page === 0 ? [...sec.rest, ...mine.filter((x) => !sec.top.includes(x))].sort((a, b) => String(b.date ?? "").localeCompare(String(a.date ?? ""))) : sec.rest).filter((r) => !off(r));
      const out: (HTMLElement | null)[] = [];
      if (!relHidden) out.push(el("div", { class: "nse-rel" }, el("span", {}, `${t("Busca", "Related Search")}  "${low}"`), el("span", { class: "nse-sp" }), el("button", { type: "button", class: "nse-px", title: t("Ocultar", "Hide"), onclick: () => { relHidden = true; draw(); } }, "×")));
      if (sec.top.length) {
        const canMore = rankedN < NSE_RANKED.length - 1 && ranked.length > NSE_RANKED[rankedN];
        out.push(el("div", { class: "nse-sh" }, t("Mais relevantes", "Top Ranked News"), canMore || rankedN ? el("button", { type: "button", class: "nse-more", onclick: () => { rankedN = canMore ? rankedN + 1 : 0; draw(); } }, canMore ? `${t("Mais", "More")} »` : `« ${t("Menos", "Less")}`) : null));
        out.push(...sec.top.map((r) => row(r, "lime")));
      }
      if (edgar) {
        out.push(el("div", { class: "nse-sh" }, t("SEC EDGAR — texto completo (online)", "SEC EDGAR — full text (online)"), edgar.total ? el("span", { class: "nse-cnt" }, ` ${num(edgar.total, 0)}`) : null,
          el("button", { type: "button", class: "nse-more", onclick: () => v.run(`${O.ticker ? `${O.ticker} ` : ""}DS ${terms}`) }, `${t("Abrir no DS", "Open in DS")} »`)));
        if (edgar.pending) out.push(el("div", { class: "nse-note" }, t("Consultando o EDGAR…", "Asking EDGAR…")));
        else if (edgar.error) out.push(/SEC_USER_AGENT/.test(edgar.error) ? needsKeyCard("edgar", "SEC EDGAR", { run: (c) => v.run(c), why: bi(edgar.error) })
          : el("div", { class: "nse-note down" }, bi(edgar.error), " ", el("button", { type: "button", class: "nse-more", onclick: () => void loadEdgar() }, t("Tentar de novo", "Retry"))));
        else if (!edgar.rows.length) out.push(el("div", { class: "nse-note" }, t("Nenhum documento da SEC com estes termos.", "No SEC document with these terms.")));
        out.push(...edgar.rows.filter((r) => !off(r)).map((r) => row(r, "amber")));
      }
      if (rest.length) out.push(el("div", { class: "nse-sh" }, t("Por ordem de data", "Time Ordered News"), el("span", { class: "nse-cnt" }, ` ${num(total + mine.length, 0)}`)), ...rest.map((r) => row(r, "amber")));
      if (!rows.length && !edgar?.pending) out.push(el("div", { class: "empty" }, t("Nada encontrado. Tente menos termos, prefixos (ex.: dividend) ou outra janela de datas.", "Nothing found. Try fewer terms, prefixes (e.g. dividend) or another date window."),
        O.since || O.until || O.sources.length || O.outlets.length || O.ticker ? el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => v.retail(nseTails(low, { sources: [], ticker: "", since: "", until: "", outlets: [], time: O.time })) }, t("Limpar filtros", "Clear filters"))) : null));
      fill(v.body, el("div", { class: "nse-feed", "data-stories": "" }, ...out));
      v.body.scrollTop = y;
      fill(aiHost, prefs.translate ? aiLine(v, prefs) : null);
      paintPage();
      v.setExport(() => ({ name: "busca", header: ["data", "fonte", "veiculo", "tickers", "titulo", "trecho", "link"],
        rows: rows.map((r) => [r.date, r.alert ? `${r.source} ALRT` : r.source, r.publisher ?? "", (r.tickers ?? []).join(" "), plain(r.title), plain(r.snippet), r.link]) }));
    }
    const q = (o: Record<string, string | number | undefined>) => `/api/nse?${facetQ()}&${qs(o)}`;
    async function load(p: number) {
      const id = ++seq;
      try {
        const [r, d] = await Promise.all([p === 0 && !O.time ? api<any>(q({ sort: "rank", limit: 30 }), { signal: v.signal }) : Promise.resolve(null), api<any>(q({ sort: "date", limit: NSE_PAGE, offset: p * NSE_PAGE, personal: p === 0 ? 1 : undefined }), { signal: v.signal })]);
        if (id !== seq) return;
        page = p;
        last = d;
        total = d.total;
        if (p === 0) { ranked = r?.items ?? []; mine = d.personal?.items ?? []; }
        // only personal hits (F:DOC, a CVM alert): the ranked block takes them
        if (p === 0 && !O.time && !ranked.length && mine.length) ranked = mine;
        timed = d.items;
        draw();
        if (p) v.body.scrollTop = 0;
        v.subtitle(low);
        v.status({ source: t("acervo local", "local corpus"), ingested: d.stats?.last_refresh, base: `${num(d.total + (d.personal?.total ?? 0), 0)} ${t("resultados", "results")} · ${num(d.stats?.total ?? 0, 0)} ${t("documentos indexados", "documents indexed")} · ${d.elapsed_ms} ms`,
          badge: d.stats?.last_error ? "stale" : "fresh", badgeText: d.engine.toUpperCase() });
        void rankShown();
      } catch (e) {
        if (isAbort(e) || id !== seq) return;
        if (last) toast(errMsg(e));
        else showError(v, e);
      }
    }
    async function loadEdgar() {
      edgar = { rows: [], total: 0, error: "", pending: true };
      if (last) draw();
      try {
        const d = await api<any>(`/api/docsearch?${qs({ q: low.replace(/\|/g, " OR "), on: "sec", sec: O.ticker || undefined, since: O.since || undefined, until: O.until || undefined, sort: O.time ? "date" : "rank" })}`, { signal: v.signal, timeoutMs: 45_000 });
        const s = (d.status ?? []).find((x: any) => x.id === "sec") ?? {};
        edgar = { rows: (d.items ?? []).slice(0, 25).map(fromEdgar), total: s.total ?? 0, error: s.error ?? "", pending: false };
      } catch (e) {
        if (isAbort(e)) return;
        edgar = { rows: [], total: 0, error: errMsg(e), pending: false };
      }
      if (last) draw();
    }
    /** Titles in another language, with the user's key, only when translation is on. */
    async function rankShown() {
      if (!prefs.translate) return;
      await rankItems(rows.filter(isStory).slice(0, 100).map((r) => ({ id: r.story_key ?? r.key, title: plain(r.title), summary: r.summary, source: r.publisher })), v.signal, draw, () => fill(aiHost, aiLine(v, prefs)));
      if (!v.signal.aborted) fill(aiHost, aiLine(v, prefs));
    }
    if (O.sources.includes("sec")) void loadEdgar();
    await load(0);
  },
});

// ================================================================== SNAP — reproducible exports

export interface SnapshotPayload {
  data: ExportData;
  status?: StatusInfo;
  title?: string;
  note?: string;
  meta?: Record<string, unknown>;
  /** C12 execution manifest(s) the panel's exporter declared (View.setExport opts.manifests). None: the snapshot
   *  stores a minimal manifest marked complete=false. */
  manifests?: unknown[];
}

/** Store what a panel shows as a hashed JSON snapshot (worker: POST /api/snapshot). Toasts the result; null on failure.
 *  Wire from the panel Output menu with the panel's exporter() and its last StatusInfo. */
export async function saveSnapshot(v: Pick<View, "ctx">, payload: SnapshotPayload): Promise<{ id: number; sha256: string } | null> {
  try {
    const manifests = (payload.manifests ?? []).filter(Boolean);
    const r = await post("/api/snapshot", {
      fn: v.ctx.fn, security: v.ctx.security ?? null, tails: v.ctx.tails, title: payload.title ?? payload.data.name, note: payload.note ?? null,
      header: payload.data.header, rows: payload.data.rows.map((row) => row.map((c) => (c === undefined ? null : c))),
      status: payload.status ?? {}, meta: payload.meta ?? {}, ...(manifests.length ? { manifests } : {}),
    });
    toast(t(`Snapshot #${r.id} salvo · SHA-256 ${r.sha256.slice(0, 12)} — veja em SNAP`, `Snapshot #${r.id} saved · SHA-256 ${r.sha256.slice(0, 12)} — see SNAP`));
    return { id: r.id, sha256: r.sha256 };
  } catch (e) {
    toast(t(`Snapshot não salvo: ${errMsg(e)}`, `Snapshot not saved: ${errMsg(e)}`));
    return null;
  }
}

const kb = (n: number) => (n < 1024 ? `${n} B` : n < 1_048_576 ? `${num(n / 1024, 0)} KB` : `${num(n / 1_048_576, 1)} MB`);

async function snapDetail(v: View, id: number, back: () => void) {
  loading(v, "snapshot");
  try {
    const d = await api(`/api/snapshots/${id}`, { signal: v.signal });
    const doc = d.document;
    const st = doc.status ?? {};
    const k = (label: string, val: string | Node | null | undefined) => (val ? [el("dt", {}, label), el("dd", {}, val)] : []);
    const cols: Col<any>[] = doc.header.map((h: string, i: number) => ({ key: `c${i}`, label: h,
      num: doc.rows.some((r: any[]) => typeof r[i] === "number") && doc.rows.every((r: any[]) => r[i] === null || typeof r[i] === "number") }));
    const rows = doc.rows.slice(0, 2000).map((r: unknown[]) => Object.fromEntries(r.map((x, i) => [`c${i}`, x])));
    fill(v.body,
      el("div", { class: "toolbar" },
        el("button", { class: "btn", onclick: back }, t("◂ Voltar", "◂ Back")),
        el("button", { class: "btn", onclick: () => downloadFrom(`/api/snapshots/${id}.json`, `snap-${id}.json`).catch((e) => toast(errMsg(e))) }, "JSON ↓"),
        el("button", { class: "btn", onclick: () => downloadFrom(`/api/snapshots/${id}.csv`, `snap-${id}.csv`).catch((e) => toast(errMsg(e))) }, "CSV ↓"),
        el("button", { class: "btn", onclick: () => navigator.clipboard?.writeText(d.sha256).then(() => toast(t("Hash copiado", "Hash copied"))) }, t("Copiar hash", "Copy hash")),
        el("span", { class: `badge ${d.verify.ok ? "fresh" : "error"}` }, d.verify.ok ? t("hash confere", "hash verified") : t("HASH NÃO CONFERE", "HASH MISMATCH"))),
      el("dl", { class: "kv tl-kv" },
        ...k(t("Comando", "Command"), el("code", {}, doc.command)), ...k(t("Título", "Title"), doc.title), ...k(t("Criado", "Created"), dateTime(doc.created_at)),
        ...k("SHA-256", el("code", {}, d.sha256)), ...k(t("Recalculado", "Recomputed"), el("code", {}, d.verify.recomputed)),
        ...k(t("Fonte", "Source"), st.source), ...k(t("Evento", "Event"), st.event), ...k(t("Publicado", "Published"), st.published),
        ...k(t("Ingerido", "Ingested"), st.ingested ? dateTime(st.ingested) : null), ...k(t("Base", "Basis"), st.base),
        ...k(t("Versão", "Version"), `${doc.app_version}${doc.build ? ` · build ${doc.build}` : ""}`), ...k(t("Nota", "Note"), doc.note),
        ...k(t("Execução", "Execution"), ((ex: any[], vs: any[]) => ex.length ? el("code", {}, ex.map((e, i) => (e?.fingerprint ?? "").slice(0, 12)
          + (e?.complete === false ? t(" · incompleto", " · incomplete") : "") + (vs[i] && !vs[i].ok ? t(" · NÃO CONFERE", " · MISMATCH") : "")).join(" + ")) : null)(
          doc.executions ?? (doc.execution ? [doc.execution] : []), d.verify.executions ?? (d.verify.execution ? [d.verify.execution] : []))),
        ...k(t("Tamanho", "Size"), `${doc.rows.length} × ${doc.header.length} · ${kb(d.bytes)}`)),
      el("div", { class: "note" }, t("O SHA-256 é do arquivo JSON baixado (Get-FileHash / sha256sum reproduzem). O CSV é uma visão derivada.",
                                     "The SHA-256 is of the downloaded JSON file (Get-FileHash / sha256sum reproduce it). The CSV is a derived view.")),
      lined(table(rows, cols, { sortable: true, numbered: true })),
      doc.rows.length > rows.length ? el("div", { class: "note" }, t(`Mostrando ${rows.length} de ${doc.rows.length} linhas — baixe o JSON/CSV para tudo.`,
                                                                    `Showing ${rows.length} of ${doc.rows.length} rows — download the JSON/CSV for all.`)) : null);
    v.setExport(() => ({ name: `snap-${id}`, header: doc.header, rows: doc.rows }));
    v.subtitle(`#${id} ${doc.command}`);
    v.status({ source: st.source ?? "snapshot", ingested: st.ingested ?? doc.created_at, base: `SHA-256 ${d.sha256.slice(0, 12)}`,
               badge: d.verify.ok ? "fresh" : "error", badgeText: d.verify.ok ? t("íntegro", "intact") : t("alterado", "altered") });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "SNAP",
  title: ["Snapshots reproduzíveis", "Reproducible snapshots"],
  usage: "SNAP [id]",
  help: [
    "Snapshots do que um painel mostrou: função, ativo, parâmetros, as linhas da tabela, fonte, data de ingestão, versão do app (e commit, se houver) e hora, guardados como JSON canônico com SHA-256. O arquivo JSON baixado é exatamente o que foi assinado — Get-FileHash ou sha256sum reproduzem o hash; 'verificar' recalcula no worker e acusa qualquer alteração. O CSV traz os mesmos dados com os metadados em linhas '#'. Crie um snapshot pelo menu Output (91) de qualquer painel com tabela; aqui você lista, abre, baixa e exclui. SNAP 12 abre o snapshot 12.",
    "Snapshots of what a panel showed: function, security, parameters, the table rows, source, ingestion time, app version (and commit, when there is one) and time, stored as canonical JSON with a SHA-256. The downloaded JSON file is exactly what was hashed — Get-FileHash or sha256sum reproduce the hash; 'verify' recomputes it in the worker and flags any change. The CSV carries the same data with the metadata in '#' lines. Take a snapshot from the Output menu (91) of any panel with a table; here you list, open, download and delete them. SNAP 12 opens snapshot 12.",
  ],
  async render(v) {
    const want = Number(v.ctx.tails.find((x) => /^\d+$/.test(x)));
    const back = () => v.retail([]);
    if (want) return snapDetail(v, want, back);
    v.tool.replaceChildren(el("button", { class: "btn", onclick: () => v.retail([]) }, t("Atualizar", "Refresh")));
    loading(v, "snapshots");
    try {
      const d = await api("/api/snapshots", { signal: v.signal });
      const act = (label: string, title: string, fn: () => void) =>
        el("button", { class: `btn ${label === "×" ? "danger" : ""}`, title, onclick: (e: Event) => { e.stopPropagation(); fn(); } }, label);
      const cols: Col<any>[] = [
        { key: "id", label: "#", num: true },
        { key: "created_at", label: t("Criado", "Created"), fmt: (x) => dateTime(x) },
        { key: "command", label: t("Comando", "Command") },
        { key: "title", label: t("Título", "Title") },
        { key: "rows", label: t("Linhas", "Rows"), num: true, fmt: (x, r) => `${x} × ${r.cols}` },
        { key: "source", label: t("Fonte", "Source") },
        { key: "sha256", label: "SHA-256", fmt: (x) => el("code", {}, x.slice(0, 12)), title: (r) => r.sha256 },
        { key: "bytes", label: t("Tamanho", "Size"), num: true, fmt: (x) => kb(x) },
        { key: "actions", label: "", fmt: (_x, r) => el("span", { class: "tl-acts" },
            act("JSON ↓", t("Baixar o JSON assinado", "Download the hashed JSON"), () => downloadFrom(`/api/snapshots/${r.id}.json`, `snap-${r.id}.json`).catch((e) => toast(errMsg(e)))),
            act("CSV ↓", t("Baixar como CSV", "Download as CSV"), () => downloadFrom(`/api/snapshots/${r.id}.csv`, `snap-${r.id}.csv`).catch((e) => toast(errMsg(e)))),
            act("✓", t("Recalcular o SHA-256", "Recompute the SHA-256"), async () => {
              try {
                const x = await api(`/api/snapshots/${r.id}/verify`);
                toast(x.ok ? t(`#${r.id}: hash confere`, `#${r.id}: hash verified`) : t(`#${r.id}: HASH NÃO CONFERE`, `#${r.id}: HASH MISMATCH`));
              } catch (e) {
                toast(errMsg(e));
              }
            }),
            act("×", t("Excluir", "Delete"), async () => {
              if (!confirm(t(`Excluir o snapshot #${r.id}?`, `Delete snapshot #${r.id}?`))) return;
              try {
                await post("/api/snapshots/delete", { ids: [r.id] });
                v.retail([]);
              } catch (e) {
                toast(errMsg(e));
              }
            })) },
      ];
      fill(v.body, d.items.length
        ? lined(table(d.items, cols, { sortable: true, numbered: true, onRow: (r) => v.retail([String(r.id)]) }))
        : el("div", { class: "empty" }, t("Nenhum snapshot ainda. Use Output (91) → Snapshot num painel com tabela, ou POST /api/snapshot (veja APIDOC).",
                                          "No snapshots yet. Use Output (91) → Snapshot on a panel with a table, or POST /api/snapshot (see APIDOC).")));
      v.setExport(() => tableExport("snapshots", d.items, cols.slice(0, -1)));
      v.status({ source: t("snapshots locais", "local snapshots"), base: `${d.items.length} · ${kb(d.total_bytes)} · ${d.schema}`,
                 badge: "fresh", badgeText: `v${d.app_version}` });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ================================================================== APIDOC — local API reference

type Lang = "curl" | "ps" | "py";

function examples(r: any, base: string, lang: Lang): string {
  const url = base + r.example_path;
  const body = JSON.stringify(Object.fromEntries((r.body as string[]).filter((f) => !f.startsWith("(")).map((f) => [f, "…"])));
  const raw = (r.body as string[]).some((f) => f.startsWith("("));
  const qline = r.query.length ? `${lang === "py" ? "#" : "#"} ${t("parâmetros opcionais", "optional parameters")}: ${r.query.map((k: string) => `${k}=…`).join("&")}\n` : "";
  if (r.method === "GET") {
    if (lang === "curl") return `${qline}curl -s "${url}"`;
    if (lang === "ps") return `${qline}Invoke-RestMethod "${url}"`;
    return `${qline}import json, urllib.request\n\nwith urllib.request.urlopen("${url}") as r:\n    data = json.load(r)\nprint(data)`;
  }
  if (raw) {
    if (lang === "curl") return `curl -s -X POST -H "X-Filename: COTAHIST_A2025.ZIP" --data-binary @COTAHIST_A2025.ZIP "${url}"`;
    if (lang === "ps") return `Invoke-RestMethod -Method Post -Uri "${url}" -Headers @{ "X-Filename" = "COTAHIST_A2025.ZIP" } -InFile COTAHIST_A2025.ZIP`;
    return `import json, urllib.request\n\ndata = open("COTAHIST_A2025.ZIP", "rb").read()\nreq = urllib.request.Request("${url}", data=data, method="POST", headers={"X-Filename": "COTAHIST_A2025.ZIP"})\nwith urllib.request.urlopen(req) as r:\n    print(json.load(r))`;
  }
  if (lang === "curl") return `curl -s -X POST -H "Content-Type: application/json" -d '${body}' "${url}"`;
  if (lang === "ps") return `Invoke-RestMethod -Method Post -Uri "${url}" -ContentType "application/json" -Body '${body}'`;
  return `import json, urllib.request\n\nreq = urllib.request.Request("${url}", data=json.dumps(${body}).encode(), method="POST",\n                             headers={"Content-Type": "application/json"})\nwith urllib.request.urlopen(req) as r:\n    print(json.load(r))`;
}

register({
  name: "APIDOC",
  title: ["Referência da API local", "Local API reference"],
  aliases: ["API"],
  tails: ["GET", "POST", "CURL", "PS", "PY"],
  usage: "APIDOC [GET|POST] [CURL|PS|PY] [busca]",
  help: [
    "Referência da API HTTP local do worker (loopback 127.0.0.1; porta do worker em uso, 18100 no app instalado), gerada a partir das próprias rotas: método, caminho, módulo e função, documentação, parâmetros lidos no código (inferidos — podem faltar os tratados em funções auxiliares) e exemplos prontos para copiar em curl, PowerShell e Python. GET sem parâmetros de caminho pode ser testado aqui. Segurança, com franqueza: a API só escuta em loopback e não tem autenticação — qualquer programa do seu computador (curl, scripts, notebooks, Excel) que não seja um navegador cross-site pode chamá-la, e essa é outra fronteira de confiança (a máquina local), que a API não tenta fechar. Contra páginas web: o cabeçalho Host precisa nomear o loopback (127.0.0.1, localhost, ::1), senão 403 — isso barra DNS rebinding em GET e POST; o navegador marca como Sec-Fetch-Site: cross-site a requisição iniciada por outro site, e GET e POST assim recebem 403, a menos que o Origin (ou o Referer) seja o próprio app (ALLOWED_ORIGINS); todo POST com cabeçalho Origin de outro site também recebe 403, mesmo sem Sec-Fetch-Site. Chamadas sem Sec-Fetch-Site (curl, scripts, programas locais) e as de mesma origem ou digitadas na barra de endereços passam. Chaves de API nunca saem pela API.",
    "Reference of the worker's local HTTP API (loopback 127.0.0.1; the worker's port in use, 18100 in the installed app), generated from its own routes: method, path, module and function, documentation, parameters read in the code (inferred — those handled in helper functions can be missing) and ready-to-copy curl, PowerShell and Python examples. GETs without path parameters can be tried here. Security, honestly: the API listens on loopback only and has no authentication — any local program that is not a cross-site browser request (curl, scripts, notebooks, Excel) can call it, and that is a different trust boundary (the local machine) which the API does not try to close. Against web pages: the Host header must name the loopback (127.0.0.1, localhost, ::1) or the answer is 403 — this blocks DNS rebinding on GET and POST; a browser marks a request started by another site Sec-Fetch-Site: cross-site, and such GETs and POSTs get 403 unless the Origin (or the Referer) is the app itself (ALLOWED_ORIGINS); any POST whose Origin header is another site also gets 403, even without Sec-Fetch-Site. Calls without Sec-Fetch-Site (curl, scripts, local programs) and same-origin or typed-in ones pass. API keys never leave through the API.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const method = tails.find((x) => x === "GET" || x === "POST") ?? "";
    const lang: Lang = tails.includes("PS") ? "ps" : tails.includes("PY") ? "py" : "curl";
    const query = tails.filter((x) => !["GET", "POST", "CURL", "PS", "PY"].includes(x)).join(" ").toLowerCase();
    const set = (drop: string[], add?: string) => v.retail([...tails.filter((x) => !drop.includes(x)), ...(add ? [add] : [])]);
    const chip = (label: string, on: boolean, onclick: () => void) => el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), onclick }, label);
    const search = el("input", { class: "field", value: query, placeholder: t("filtrar rotas (ex.: salt, fin, ledger)", "filter routes (e.g. salt, fin, ledger)"), style: { width: "220px" } }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...tails.filter((x) => ["GET", "POST", "CURL", "PS", "PY"].includes(x)), ...search.value.trim().toUpperCase().split(/\s+/).filter(Boolean)]);
    });
    v.tool.replaceChildren(search,
      el("div", { class: "seg", role: "group", "aria-label": t("Método", "Method") },
        chip(t("Todas", "All"), !method, () => set(["GET", "POST"])), chip("GET", method === "GET", () => set(["GET", "POST"], "GET")),
        chip("POST", method === "POST", () => set(["GET", "POST"], "POST"))),
      el("span", { class: "tb-gap" }),
      el("div", { class: "seg", role: "group", "aria-label": t("Exemplos em", "Examples in") },
        chip("curl", lang === "curl", () => set(["CURL", "PS", "PY"])), chip("PowerShell", lang === "ps", () => set(["CURL", "PS", "PY"], "PS")),
        chip("Python", lang === "py", () => set(["CURL", "PS", "PY"], "PY"))));
    loading(v, t("rotas do worker", "worker routes"));
    try {
      const d = await api("/api/_routes", { signal: v.signal });
      const match = (r: any) => (!method || r.method === method) && (!query || [r.path, r.module, r.handler, r.summary, r.calls].some((s) => (s ?? "").toLowerCase().includes(query)));
      const rows = (d.routes as any[]).filter(match);
      const groups = new Map<string, any[]>();
      for (const r of rows) groups.set(r.module, [...(groups.get(r.module) ?? []), r]);
      const modDoc = new Map<string, string>((d.modules as any[]).map((m) => [m.name, m.doc]));
      const copyBtn = (pre: HTMLElement) => el("button", { class: "btn sm", onclick: () => navigator.clipboard?.writeText(pre.textContent ?? "").then(() => toast(t("Copiado", "Copied"))) },
        t("Copiar", "Copy"));
      const route = (r: any) => {
        const pre = el("pre", {}, examples(r, d.base_url, lang));
        const out = el("div");
        const tryBtn = r.method === "GET" && !r.path_params.length
          ? el("button", { class: "btn sm", title: t("Chamar agora e mostrar a resposta (até 20 KB)", "Call it now and show the response (up to 20 KB)"), onclick: async () => {
              out.replaceChildren(el("div", { class: "muted" }, t("chamando…", "calling…")));
              try {
                const res = await fetch(API_BASE + r.example_path, { signal: v.signal });
                const text = await res.text();
                let shown = text;
                try { shown = JSON.stringify(JSON.parse(text), null, 1); } catch { /* not JSON */ }
                out.replaceChildren(el("pre", {}, `HTTP ${res.status}\n${shown.slice(0, 20_000)}${shown.length > 20_000 ? "\n…" : ""}`));
              } catch (e) {
                out.replaceChildren(el("div", { class: "err" }, errMsg(e)));
              }
            } }, t("Testar", "Try"))
          : null;
        const p = (label: string, xs: string[]) => (xs.length ? el("div", { class: "p" }, el("b", {}, `${label}: `), xs.join(", ")) : null);
        return el("div", { class: "tl-route" },
          el("div", { class: "tl-rh" }, el("span", { class: `m ${r.method.toLowerCase()}` }, r.method), el("code", { class: "mn" }, r.path),
            el("span", { class: "muted" }, `  ${r.module}.${r.handler}${r.origin === "inline" ? t(" (no Handler)", " (inline)") : ""}`)),
          r.doc ? (r.doc.includes("\n\n")
            ? el("details", {}, el("summary", { class: "doc" }, r.summary), el("div", { class: "doc" }, r.doc))
            : el("div", { class: "doc" }, r.doc)) : null,
          r.calls ? el("div", { class: "p" }, el("b", {}, "→ "), el("code", {}, r.calls)) : null,
          p(t("Caminho", "Path"), r.path_params), p("Query", r.query), p(t("Corpo JSON", "JSON body"), r.body),
          pre, el("div", { class: "tl-acts" }, copyBtn(pre), tryBtn), out);
      };
      const sec = d.security ?? {};
      fill(v.body,
        el("dl", { class: "kv tl-kv" },
          el("dt", {}, "Base URL"), el("dd", {}, el("code", {}, d.base_url)),
          el("dt", {}, t("Versão", "Version")), el("dd", {}, `${d.version} · ${d.count} ${t("rotas", "routes")}`),
          el("dt", {}, t("Autenticação", "Auth")), el("dd", {}, bi(sec.auth)),
          el("dt", {}, "GET"), el("dd", {}, bi(sec.get)),
          el("dt", {}, "POST"), el("dd", {}, bi(sec.post)),
          el("dt", {}, "Host"), el("dd", {}, bi(sec.host)),
          el("dt", {}, t("Origens permitidas", "Allowed origins")), el("dd", { class: "muted" }, (d.allowed_origins as string[]).join(" · ")),
          el("dt", {}, t("Segredos", "Secrets")), el("dd", {}, bi(sec.secrets)),
          el("dt", {}, t("Erros", "Errors")), el("dd", {}, el("code", {}, d.errors?.shape ?? ""), " · ",
            Object.entries(d.errors ?? {}).filter(([k]) => k !== "shape").map(([k, s]) => `${k} ${bi(String(s))}`).join(" · "))),
        rows.length ? null : el("div", { class: "empty" }, t("Nenhuma rota com esse filtro.", "No route matches this filter.")),
        ...[...groups.entries()].map(([mod, rs]) => el("div", {},
          el("div", { class: "sect" }, `${mod} `, el("span", { class: "tl-moddoc" }, modDoc.get(mod) ?? "")),
          ...rs.map(route))));
      v.setExport(() => ({ name: "api", header: ["metodo", "caminho", "modulo", "funcao", "query", "corpo", "resumo"],
        rows: rows.map((r) => [r.method, r.path, r.module, r.handler, r.query.join(" "), r.body.join(" "), r.summary ?? ""]) }));
      v.status({ source: t("introspecção do worker", "worker introspection"), base: `${rows.length}/${d.count} ${t("rotas", "routes")} · ${d.base_url}`,
                 badge: "fresh", badgeText: `v${d.version}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
