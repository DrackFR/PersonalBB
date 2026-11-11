// P2 tools: SALT price/news alerts (+ startSaltBadge for the status bar), QL read-only SQL console over the
// local cache, NSE full-text search over the own corpus, SNAP reproducible exports (+ saveSnapshot for the
// panel Output menu) and APIDOC, the reference of the worker's local HTTP API.
import { API_BASE, ApiError, api, post, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, t } from "../format";
import { load, save, settings } from "../state";
import type { ExportData, StatusInfo, View } from "../types";
import { announce, notifyToggle } from "../notify";
import { el, emptyState, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { nlSql } from "./ai";
import { canView, openDoc } from "./docview";

const H0 = "\u0002", H1 = "\u0003"; // highlight markers from the worker (NSE)
const TICKER = /^[A-Z0-9][A-Z0-9.\-^]{0,24}$/;

function ensureStyle() {
  if (document.getElementById("tools-style")) return;
  document.head.append(el("style", { id: "tools-style" },
    ".tl-split { display: flex; height: 100%; min-height: 0; }" +
    ".tl-side { width: 230px; flex: none; overflow: auto; border-right: 1px solid var(--border); font-size: 11.5px; }" +
    ".tl-main { flex: 1; min-width: 0; display: flex; flex-direction: column; min-height: 0; }" +
    ".tl-sql { width: 100%; box-sizing: border-box; height: 120px; min-height: 60px; resize: vertical; background: var(--bg-raised);" +
    "  color: var(--text-primary); border: 1px solid var(--border); font-family: var(--fixed); font-size: 12px; padding: 4px 6px; }" +
    ".tl-res { flex: 1; overflow: auto; min-height: 0; }" +
    ".tl-tbl { padding: 2px 6px; cursor: pointer; white-space: nowrap; } .tl-tbl:hover, .tl-col:hover { background: var(--bg-hover); }" +
    ".tl-tbl .n { float: right; color: var(--text-muted); margin-left: 6px; }" +
    ".tl-col { padding: 0 6px 0 18px; color: var(--text-muted); cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }" +
    ".tl-blocked { color: var(--down); }" +
    "mark.tl-hl { background: #6b5200; color: #fff; padding: 0; }" +
    ".tl-h { margin: 8px 6px 2px; font-size: 12px; color: var(--label); font-weight: 600; }" +
    ".tl-route { border-top: 1px solid var(--border); padding: 4px 8px; }" +
    ".tl-route .m { display: inline-block; min-width: 40px; font-weight: 700; } .tl-route .m.get { color: var(--up); } .tl-route .m.post { color: var(--text-secondary); }" +
    ".tl-route code, .tl-kv code { font-family: var(--fixed); }" +
    ".tl-route pre { margin: 3px 0; padding: 4px 6px; background: var(--bg-raised); font-family: var(--fixed); font-size: 11.5px; white-space: pre-wrap; word-break: break-all; }" +
    ".tl-route .doc { color: var(--text-muted); font-size: 11.5px; white-space: pre-wrap; margin: 2px 0; }" +
    ".tl-route .p { font-size: 11.5px; color: var(--text-muted); } .tl-route .p b { color: var(--label); font-weight: 400; }" +
    ".tl-kv { display: grid; grid-template-columns: max-content 1fr; gap: 2px 10px; padding: 6px 8px; font-size: 12px; }" +
    ".tl-kv > b { color: var(--label); font-weight: 400; }" +
    "table.grid tr.tl-new td { font-weight: 700; }" +
    "table.grid tr.tl-new td:first-child::before { content: '● '; color: var(--accent, #ffb000); }"));
}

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
];
const DIRS: Record<string, [string, string, string][]> = {
  move: [["any", "alta ou baixa", "up or down"], ["up", "alta", "up"], ["down", "baixa", "down"]],
  high52: [["within", "perto da máxima (até X%)", "near the high (within X%)"], ["beyond", "X% ou mais abaixo", "X% or more below"]],
  low52: [["within", "perto da mínima (até X%)", "near the low (within X%)"], ["beyond", "X% ou mais acima", "X% or more above"]],
};
const KIND_SHORT: Record<string, [string, string]> = {
  above: ["acima", "above"], below: ["abaixo", "below"], move: ["variação", "move"], high52: ["máx. 52s", "52w high"],
  low52: ["mín. 52s", "52w low"], volume: ["volume", "volume"], news: ["notícia", "news"],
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
    case "tech": return t(`técnica: ${r.words}`, `technical: ${r.words}`);
  }
  return r.kind;
}

/** Trigger text: the worker's Portuguese message, rebuilt from the numbers for the English UI. */
function triggerText(tr: any): string {
  const d = tr.detail ?? {};
  if (settings.lang !== "en" || tr.kind === "news" || !tr.detail) return tr.message;
  const tk = tr.ticker ?? "";
  switch (tr.kind) {
    case "above": case "below":
      return `${tk} ${num(d.last)} crossed ${tr.kind} ${num(d.level)} (was ${num(d.ref)})`;
    case "move": return `${tk} ${d.pct >= 0 ? "+" : ""}${num(d.pct)}% on the day`;
    case "high52": case "low52":
      return `${tk} ${num(d.last)}: ${num(Math.abs(d.pct ?? 0), 1)}% from the 52-week ${tr.kind === "high52" ? "high" : "low"} (${num(d.extreme)})`;
    case "volume": return `${tk} volume ${num(d.ratio, 1)}× the 20-session average`;
    case "tech": return d.message_en ?? tr.message;  // techscreen.evaluate_rule writes its English message
  }
  return tr.message;
}

let saltTick: (() => void) | null = null;

/** Poll the count of unacknowledged SALT triggers every 60 s and hand the latest ones to the notices (mirrors
 *  startAlertBadge). Returns a stop function. */
export function startSaltBadge(onCount: (n: number) => void): () => void {
  let stopped = false;
  const tick = async () => {
    try {
      const d = await api("/api/salt?unacked=1&limit=20");
      if (stopped) return;
      onCount(d.unacked_count ?? 0);
      announce("salt", (d.triggers as any[]).map((tr) => ({ id: tr.id, title: `SALT · ${tr.ticker ?? t("notícia", "news")}`, body: triggerText(tr) })));
    } catch {
      /* worker unavailable: keep the last count */
    }
  };
  saltTick = tick;
  void tick();
  const timer = setInterval(tick, 60_000);
  return () => {
    stopped = true;
    clearInterval(timer);
    if (saltTick === tick) saltTick = null;
  };
}

register({
  name: "SALT",
  title: ["Alertas de preço e notícias", "Price and news alerts"],
  usage: "SALT [TICKER]",
  help: [
    "Regras de alerta suas, avaliadas pelo worker a cada 60 s: preço cruza acima/abaixo de um nível (é preciso cruzar — se o ativo já está do outro lado, só dispara depois de voltar e cruzar de novo), variação no dia ≥ X% (alta, baixa ou ambas), distância da máxima/mínima de 52 semanas (perto de: até X%, 0 = nova máxima/mínima; longe de: X% ou mais), volume ≥ X vezes a média dos 20 pregões anteriores e notícias do feed Brasil (NEWS) com palavras-chave (sem acento/maiúsculas, palavra inteira) e/ou marcadas com o ticker. Cada regra dispara no máximo uma vez por dia (horário de Brasília); 'Rearmar' permite outro disparo no mesmo dia. Disparos novos ficam em negrito e somam no contador da barra de status; clique para marcar como visto (notícias abrem no site do veículo). Preços: os mesmos do W (brapi com cache de 15 min, EUA via Finnhub/Tiingo, COTAHIST no fim do dia) — não é tempo real; para poupar a cota da brapi, só são consultados no horário de pregão ('Verificar agora' consulta sempre). SALT PETR4 já preenche o ticker.",
    "Your own alert rules, evaluated by the worker every 60 s: price crosses above/below a level (it has to cross — if the security is already on the other side, it fires only after coming back and crossing again), day move ≥ X% (up, down or either), distance from the 52-week high/low (near: within X%, 0 = new high/low; away: X% or more), volume ≥ X times the average of the previous 20 sessions, and Brazil feed news (NEWS) with keywords (accent/case-insensitive, whole words) and/or tagged with the ticker. Each rule fires at most once per day (Brasília time); 'Re-arm' allows one more trigger the same day. New triggers are bold and add to the status-bar counter; click to mark as seen (news opens on the outlet's site). Prices: the same as W (brapi cached 15 min, US via Finnhub/Tiingo, end-of-day COTAHIST) — not real time; to spare the brapi quota they are only fetched during trading hours ('Check now' always fetches). SALT PETR4 pre-fills the ticker.",
  ],
  async render(v) {
    ensureStyle();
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
      valLab.style.display = k === "news" ? "none" : "";
      wordsLab.style.display = k === "news" ? "" : "none";
      valIn.placeholder = { above: "40,00", below: "35,00", move: "3", high52: "0", low52: "0", volume: "2" }[k] ?? "";
      tkIn.placeholder = k === "news" ? t("(opcional)", "(optional)") : "PETR4";
    };
    kindSel.addEventListener("change", sync);
    sync();
    const create = async () => {
      const rule: Record<string, unknown> = { kind: kindSel.value, ticker: tkIn.value.trim().toUpperCase() || null, note: noteIn.value.trim() || null };
      if (kindSel.value === "news") rule.words = wordsIn.value;
      else rule.value = Number(valIn.value.replace(",", "."));
      if (DIRS[kindSel.value]) rule.dir = dirSel.value;
      try {
        await post("/api/salt/rules", { op: "create", rule });
        toast(t("Regra criada — verificando…", "Rule created — checking…"));
        valIn.value = "";
        wordsIn.value = "";
        noteIn.value = "";
        await paint();
        post("/api/salt/check", {}).then(() => { saltTick?.(); return paint(); }).catch(() => null);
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
        saltTick?.();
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
          saltTick?.();
          await paint();
        } catch (e) {
          toast(errMsg(e));
        }
      }, title: t("Avaliar todas as regras agora", "Evaluate every rule now") }, t("Verificar agora", "Check now")),
      el("button", { class: "btn", onclick: () => ackIds("all") }, t("Marcar todos como vistos", "Mark all as seen")),
      el("span", { style: { width: "6px" } }),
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
          : `${num(s.last)} · ${date(s.date)}`,
        title: (r) => r.last_error ?? (r.last_checked_at ? `${t("Verificada", "Checked")} ${dateTime(r.last_checked_at)}${r.last_seen?.source ? ` · ${r.last_seen.source}` : ""}` : undefined) },
      { key: "fired_day", label: t("Disparou", "Fired"), fmt: (x, r) => (x ? `${date(x)}${r.rearm ? t(" · rearmada", " · re-armed") : ""}` : "") },
      { key: "enabled", label: t("Ativa", "On"), fmt: (on, r) => {
          const cb = el("input", { type: "checkbox", checked: on, title: t("Ligar/desligar a regra", "Turn the rule on/off") }) as HTMLInputElement;
          cb.addEventListener("click", (e) => e.stopPropagation());
          cb.addEventListener("change", () => ruleOp({ op: "update", id: r.id, rule: { enabled: cb.checked } }));
          return cb;
        } },
      { key: "note", label: t("Nota", "Note"), cls: () => "muted" },
      { key: "actions", label: "", fmt: (_x, r) => el("span", {},
          el("button", { class: "chip", disabled: !r.fired_day || r.rearm, title: t("Permitir mais um disparo hoje", "Allow one more trigger today"),
                         onclick: (e: Event) => { e.stopPropagation(); void ruleOp({ op: "rearm", id: r.id }); } }, t("Rearmar", "Re-arm")),
          el("button", { class: "chip", title: t("Excluir a regra (o histórico de disparos fica)", "Delete the rule (the trigger log stays)"),
                         onclick: (e: Event) => { e.stopPropagation(); if (confirm(t(`Excluir a regra #${r.id}?`, `Delete rule #${r.id}?`))) void ruleOp({ op: "delete", id: r.id }); } }, "×")) },
    ];
    const openTrigger = (r: any) => {
      if (!r.acked) {
        r.acked = true;
        post("/api/salt/ack", { ids: [r.id] }).then(() => saltTick?.()).catch(() => null);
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
          el("div", { class: "tl-h" }, t(`Disparos (30 dias) · ${d.unacked_count} novos`, `Triggers (30 days) · ${d.unacked_count} new`)),
          trig.length ? table(trig, trigCols, { fit: true, numbered: true, onRow: openTrigger, rowClass: (r) => (r.acked ? "" : "tl-new") })
            : el("div", { class: "empty" }, t("Nenhum disparo ainda.", "No triggers yet.")),
          el("div", { class: "tl-h" }, t(`Regras (${d.rules.length})`, `Rules (${d.rules.length})`)),
          d.rules.length ? table(d.rules, ruleCols, { sortable: true })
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
    const timer = setInterval(() => { if (holder.isConnected) void paint(); }, 60_000);
    v.onDispose(() => clearInterval(timer));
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
    ensureStyle();
    const ta = el("textarea", { class: "tl-sql", spellcheck: "false", "aria-label": "SQL" }) as HTMLTextAreaElement;
    ta.value = load<string>("pbb.ql.sql", QL_DEFAULT);
    const limitSel = el("select", { title: t("Máximo de linhas", "Row limit") },
      ...[100, 1000, 5000].map((n) => el("option", { value: n, selected: n === load<number>("pbb.ql.limit", 1000) }, `${n} ${t("linhas", "rows")}`))) as HTMLSelectElement;
    const exSel = el("select", { title: t("Exemplos", "Examples") }, el("option", { value: "" }, t("Exemplos…", "Examples…"))) as HTMLSelectElement;
    const side = el("div", { class: "tl-side" }, el("div", { class: "muted", style: { padding: "6px" } }, t("carregando esquema…", "loading schema…")));
    const msg = el("div", { class: "note", style: { margin: "4px 0" } }, t("Ctrl+Enter executa · somente leitura", "Ctrl+Enter runs · read-only"));
    const res = el("div", { class: "tl-res" });
    const outsideNote = el("div", { class: "note", style: { margin: "4px 0", borderLeftColor: "var(--stale)", display: "none" } });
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
      res.replaceChildren(el("div", { class: "muted", style: { padding: "6px" } }, t("Executando…", "Running…")));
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
          ? table(rows, cols, { sortable: true, numbered: true })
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
        const r = await nlSql(askIn.value);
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
      side.replaceChildren(el("div", { class: "tl-h" }, t(`Tabelas (${s.tables.length})`, `Tables (${s.tables.length})`)),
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

const NSE_SOURCES: [string, string, string][] = [["news", "Notícias", "News"], ["cvm", "CVM", "CVM"], ["sec", "SEC", "SEC"], ["doc", "Documentos", "Documents"]];
const srcLabel = (s: string) => { const x = NSE_SOURCES.find(([k]) => k === s); return x ? t(x[1], x[2]) : s; };

register({
  name: "NSE",
  title: ["Busca no acervo local", "Search the local corpus"],
  usage: "NSE <termos> [F:NEWS|F:CVM|F:SEC|F:DOC] [TK:PETR4] [ORD:DATA]",
  help: [
    "Busca de texto completo (SQLite FTS5) no que o terminal já guardou: notícias do feed Brasil (título e lead), documentos IPE da CVM de todas as companhias nos arquivos anuais já baixados, entregas da SEC dos CIKs já consultados, o log do ALRT e os documentos abertos no visualizador (texto de HTML/TXT; PDF só pelo título). Sem acento e sem maiúsculas, prefixo automático (dividend acha dividendos), \"frase exata\" entre aspas e -termo para excluir. O índice é incremental (atualizado ao buscar, no máximo a cada minuto) e nada é baixado para a busca. Clique abre o documento no visualizador do terminal (CVM/SEC) ou a notícia no site do veículo. F: filtra a fonte, TK: o ticker, ORD:DATA ordena por data (padrão: relevância).",
    "Full-text search (SQLite FTS5) over what the terminal already stored: Brazil feed news (title and lead), CVM IPE filings of every company in the yearly files already downloaded, SEC filings of the CIKs already looked up, the ALRT log, and documents opened in the viewer (HTML/TXT text; PDFs by title only). Accent- and case-insensitive, automatic prefix (dividend finds dividends), \"exact phrase\" in quotes and -term to exclude. The index is incremental (refreshed on search, at most once a minute) and nothing is downloaded for searching. A click opens the filing in the in-terminal viewer (CVM/SEC) or the story on the outlet's site. F: filters the source, TK: the ticker, ORD:DATA sorts by date (default: relevance).",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const isOpt = (x: string) => x.startsWith("F:") || x.startsWith("TK:") || x === "ORD:DATA";
    const src = tails.find((x) => x.startsWith("F:"))?.slice(2).toLowerCase() ?? "";
    const tk = tails.find((x) => x.startsWith("TK:"))?.slice(3) ?? "";
    const byDate = tails.includes("ORD:DATA");
    const terms = tails.filter((x) => !isOpt(x)).join(" ");
    const go = (newTerms: string, opts: string[]) => v.retail([...newTerms.trim().split(/\s+/).filter(Boolean), ...opts]);
    const opts = () => tails.filter(isOpt);
    const setOpt = (prefix: string, value?: string) => go(terms, [...opts().filter((x) => !x.startsWith(prefix)), ...(value ? [value] : [])]);
    const search = el("input", { value: terms.toLowerCase(), class: "wide", placeholder: t("buscar: petrobras \"fato relevante\" -debêntures", "search: petrobras \"material fact\" -debentures") }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") go(search.value, opts()); });
    const tkIn = el("input", { value: tk, placeholder: "ticker", style: { width: "70px" }, title: t("Filtrar por ticker", "Filter by ticker") }) as HTMLInputElement;
    tkIn.addEventListener("keydown", (e) => { if (e.key === "Enter") setOpt("TK:", tkIn.value.trim() ? `TK:${tkIn.value.trim().toUpperCase()}` : undefined); });
    const chip = (label: string, on: boolean, onclick: () => void) => el("button", { class: `chip ${on ? "on" : ""}`, onclick }, label);
    v.tool.replaceChildren(search, tkIn,
      chip(t("Tudo", "All"), !src, () => setOpt("F:")),
      ...NSE_SOURCES.map(([k, pt, en]) => chip(t(pt, en), src === k, () => setOpt("F:", `F:${k.toUpperCase()}`))),
      el("span", { style: { width: "6px" } }),
      chip(t("Relevância", "Relevance"), !byDate, () => setOpt("ORD:")),
      chip(t("Data", "Date"), byDate, () => setOpt("ORD:", "ORD:DATA")),
      el("button", { class: "btn", title: t("Indexar agora o que mudou nas fontes", "Index what changed in the sources now"), onclick: async () => {
        toast(t("Indexando…", "Indexing…"));
        try {
          const r = await post("/api/nse/reindex", {});
          toast(t(`Índice atualizado (${r.ms ?? "?"} ms)`, `Index updated (${r.ms ?? "?"} ms)`));
          v.retail(tails);
        } catch (e) {
          toast(errMsg(e));
        }
      } }, t("Reindexar", "Re-index")));

    if (!terms.trim()) {
      emptyState(v, "Digite termos de busca e Enter.", "Type search terms and press Enter.",
        ["NSE \"FATO RELEVANTE\" F:CVM", "NSE DIVIDENDOS ORD:DATA", "NSE COPOM", "NSE 8-K RESULTS F:SEC"]);
      try {
        const st = await api("/api/nse/stats?personal=1", { signal: v.signal });  // + the personal partition's counts
        const own = (id: string): number => st.personal?.[id] ?? 0;
        const all = st.total + Object.values(st.personal ?? {}).reduce((a: number, n: any) => a + Number(n || 0), 0);
        v.body.querySelector(".empty")?.append(el("div", { class: "muted", style: { marginTop: "8px" } },
          `${t("Indexado", "Indexed")}: ${st.sources.map((s: any) => `${srcLabel(s.id)} ${num(s.docs + own(s.id), 0)}`).join(" · ")} · ${st.engine.toUpperCase()}`));
        v.status({ source: t("acervo local", "local corpus"), ingested: st.last_refresh, base: `${num(all, 0)} ${t("documentos", "documents")}`,
                   badge: "fresh", badgeText: st.engine.toUpperCase() });
      } catch { /* the stats line is optional */ }
      search.focus();
      return;
    }

    loading(v, t("índice local (a 1ª busca indexa os arquivos já baixados)", "local index (the first search indexes the files already downloaded)"));
    const cols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), width: "78px", num: true, fmt: (x) => when(x) },
      { key: "source", label: t("Fonte", "Source"), width: "70px", fmt: (x, r) => (r.alert ? `${srcLabel(x)} · ALRT` : srcLabel(x)) },
      { key: "tickers", label: "Ticker", width: "80px", raw: (r) => r.tickers.join(" "), title: (r) => r.tickers.join(" ") || undefined,
        fmt: (x: string[]) => (x.length ? el("span", {}, ...x.slice(0, 2).map((tkr) => el("a", { href: "#", class: "tkchip",
          onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(tkr); } }, tkr))) : "") },
      { key: "title", label: t("Título", "Title"), fmt: (x) => hl(x), raw: (r) => plain(r.title), title: (r) => plain(r.title) },
      { key: "snippet", label: t("Trecho", "Excerpt"), fmt: (x) => hl(x), raw: (r) => plain(r.snippet), cls: () => "muted", title: (r) => plain(r.snippet) || undefined },
    ];
    const open = (r: any) => {
      if (canView(r.link)) openDoc(v, { link: r.link, delivered: /^\d{4}-\d{2}-\d{2}$/.test(r.date ?? "") ? r.date : undefined, subject: plain(r.title),
                                        category: srcLabel(r.source) }, () => v.retail(v.ctx.tails));
      else if (r.link) window.open(r.link, "_blank", "noopener");
    };
    // personal=1 on the first page: the worker's personal partition (ALRT log, documents fetched in the viewer) comes
    // back apart, under "personal"
    const q = (offset: number) => `/api/nse?${qs({ q: terms, source: src, ticker: tk, sort: byDate ? "date" : "rank", limit: 100, offset,
                                                   personal: offset ? undefined : 1 })}`;
    try {
      const d = await api(q(0), { signal: v.signal });
      const mine: any[] = d.personal?.items ?? [];  // shown first; paging below is over the public index only
      const rows: any[] = [...d.items];
      const shown = () => [...mine, ...rows];
      const draw = () => {
        const more = rows.length < d.total
          ? el("div", { class: "form" }, el("button", { class: "btn", onclick: async () => {
              try {
                const n = await api(q(rows.length), { signal: v.signal });
                rows.push(...n.items);
                draw();
              } catch (e) {
                toast(errMsg(e));
              }
            } }, t(`Mais resultados (${rows.length} de ${d.total})`, `More results (${rows.length} of ${d.total})`)))
          : null;
        fill(v.body, shown().length ? table(shown(), cols, { fit: true, numbered: true, onRow: open })
          : el("div", { class: "empty" }, t("Nada encontrado. Tente menos termos ou prefixos (ex.: dividend).", "Nothing found. Try fewer terms or prefixes (e.g. dividend).")), more);
      };
      draw();
      v.setExport(() => ({ name: "busca", header: ["data", "fonte", "tickers", "titulo", "trecho", "link"],
        rows: shown().map((r) => [r.date, r.alert ? `${r.source} ALRT` : r.source, r.tickers.join(" "), plain(r.title), plain(r.snippet), r.link]) }));
      v.subtitle(terms.toLowerCase());
      v.status({ source: t("acervo local", "local corpus"), ingested: d.stats?.last_refresh,
                 base: `${num(d.total + (d.personal?.total ?? 0), 0)} ${t("resultados", "results")} · ${num(d.stats?.total ?? 0, 0)} ${t("documentos indexados", "documents indexed")} · ${d.elapsed_ms} ms`,
                 badge: d.stats?.last_error ? "stale" : "fresh", badgeText: d.engine.toUpperCase() });
    } catch (e) {
      showError(v, e);
    }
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
    const k = (label: string, val: string | Node | null | undefined) => (val ? [el("b", {}, label), el("span", {}, val)] : []);
    const cols: Col<any>[] = doc.header.map((h: string, i: number) => ({ key: `c${i}`, label: h,
      num: doc.rows.some((r: any[]) => typeof r[i] === "number") && doc.rows.every((r: any[]) => r[i] === null || typeof r[i] === "number") }));
    const rows = doc.rows.slice(0, 2000).map((r: unknown[]) => Object.fromEntries(r.map((x, i) => [`c${i}`, x])));
    fill(v.body,
      el("div", { class: "chips", style: { padding: "4px 6px" } },
        el("button", { class: "chip", onclick: back }, t("◂ Voltar", "◂ Back")),
        el("button", { class: "chip", onclick: () => downloadFrom(`/api/snapshots/${id}.json`, `snap-${id}.json`).catch((e) => toast(errMsg(e))) }, "JSON ↓"),
        el("button", { class: "chip", onclick: () => downloadFrom(`/api/snapshots/${id}.csv`, `snap-${id}.csv`).catch((e) => toast(errMsg(e))) }, "CSV ↓"),
        el("button", { class: "chip", onclick: () => navigator.clipboard?.writeText(d.sha256).then(() => toast(t("Hash copiado", "Hash copied"))) }, t("Copiar hash", "Copy hash")),
        el("span", { class: `badge ${d.verify.ok ? "fresh" : "error"}` }, d.verify.ok ? t("hash confere", "hash verified") : t("HASH NÃO CONFERE", "HASH MISMATCH"))),
      el("div", { class: "tl-kv" },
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
      table(rows, cols, { sortable: true, numbered: true }),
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
    ensureStyle();
    const want = Number(v.ctx.tails.find((x) => /^\d+$/.test(x)));
    const back = () => v.retail([]);
    if (want) return snapDetail(v, want, back);
    v.tool.replaceChildren(el("button", { class: "btn", onclick: () => v.retail([]) }, t("Atualizar", "Refresh")));
    loading(v, "snapshots");
    try {
      const d = await api("/api/snapshots", { signal: v.signal });
      const act = (label: string, title: string, fn: () => void) =>
        el("button", { class: "chip", title, onclick: (e: Event) => { e.stopPropagation(); fn(); } }, label);
      const cols: Col<any>[] = [
        { key: "id", label: "#", num: true },
        { key: "created_at", label: t("Criado", "Created"), fmt: (x) => dateTime(x) },
        { key: "command", label: t("Comando", "Command") },
        { key: "title", label: t("Título", "Title") },
        { key: "rows", label: t("Linhas", "Rows"), num: true, fmt: (x, r) => `${x} × ${r.cols}` },
        { key: "source", label: t("Fonte", "Source") },
        { key: "sha256", label: "SHA-256", fmt: (x) => el("code", {}, x.slice(0, 12)), title: (r) => r.sha256 },
        { key: "bytes", label: t("Tamanho", "Size"), num: true, fmt: (x) => kb(x) },
        { key: "actions", label: "", fmt: (_x, r) => el("span", {},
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
        ? table(d.items, cols, { sortable: true, numbered: true, onRow: (r) => v.retail([String(r.id)]) })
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
    "Referência da API HTTP local do worker (loopback 127.0.0.1; porta do worker em uso, 18100 no app instalado), gerada a partir das próprias rotas: método, caminho, módulo e função, documentação, parâmetros lidos no código (inferidos — podem faltar os tratados em funções auxiliares) e exemplos prontos para copiar em curl, PowerShell e Python. GET sem parâmetros de caminho pode ser testado aqui. Segurança, com franqueza: a API só escuta em loopback e não tem autenticação — qualquer programa do seu computador pode chamá-la; POST com cabeçalho Origin de outro site recebe 403, mas chamadas sem Origin (curl, scripts) são aceitas; GET não confere a origem (outro site pode disparar, não ler); o cabeçalho Host não é conferido. Chaves de API nunca saem pela API.",
    "Reference of the worker's local HTTP API (loopback 127.0.0.1; the worker's port in use, 18100 in the installed app), generated from its own routes: method, path, module and function, documentation, parameters read in the code (inferred — those handled in helper functions can be missing) and ready-to-copy curl, PowerShell and Python examples. GETs without path parameters can be tried here. Security, honestly: the API listens on loopback only and has no authentication — any program on your computer can call it; a POST whose Origin header is another site gets 403, but calls without Origin (curl, scripts) are accepted; GET does not check the origin (another site can fire one, not read it); the Host header is not checked. API keys never leave through the API.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const method = tails.find((x) => x === "GET" || x === "POST") ?? "";
    const lang: Lang = tails.includes("PS") ? "ps" : tails.includes("PY") ? "py" : "curl";
    const query = tails.filter((x) => !["GET", "POST", "CURL", "PS", "PY"].includes(x)).join(" ").toLowerCase();
    const set = (drop: string[], add?: string) => v.retail([...tails.filter((x) => !drop.includes(x)), ...(add ? [add] : [])]);
    const chip = (label: string, on: boolean, onclick: () => void) => el("button", { class: `chip ${on ? "on" : ""}`, onclick }, label);
    const search = el("input", { value: query, placeholder: t("filtrar rotas (ex.: salt, fin, ledger)", "filter routes (e.g. salt, fin, ledger)"), style: { width: "220px" } }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...tails.filter((x) => ["GET", "POST", "CURL", "PS", "PY"].includes(x)), ...search.value.trim().toUpperCase().split(/\s+/).filter(Boolean)]);
    });
    v.tool.replaceChildren(search,
      chip(t("Todas", "All"), !method, () => set(["GET", "POST"])), chip("GET", method === "GET", () => set(["GET", "POST"], "GET")),
      chip("POST", method === "POST", () => set(["GET", "POST"], "POST")), el("span", { style: { width: "6px" } }),
      chip("curl", lang === "curl", () => set(["CURL", "PS", "PY"])), chip("PowerShell", lang === "ps", () => set(["CURL", "PS", "PY"], "PS")),
      chip("Python", lang === "py", () => set(["CURL", "PS", "PY"], "PY")));
    loading(v, t("rotas do worker", "worker routes"));
    try {
      const d = await api("/api/_routes", { signal: v.signal });
      const match = (r: any) => (!method || r.method === method) && (!query || [r.path, r.module, r.handler, r.summary, r.calls].some((s) => (s ?? "").toLowerCase().includes(query)));
      const rows = (d.routes as any[]).filter(match);
      const groups = new Map<string, any[]>();
      for (const r of rows) groups.set(r.module, [...(groups.get(r.module) ?? []), r]);
      const modDoc = new Map<string, string>((d.modules as any[]).map((m) => [m.name, m.doc]));
      const copyBtn = (pre: HTMLElement) => el("button", { class: "chip", onclick: () => navigator.clipboard?.writeText(pre.textContent ?? "").then(() => toast(t("Copiado", "Copied"))) },
        t("Copiar", "Copy"));
      const route = (r: any) => {
        const pre = el("pre", {}, examples(r, d.base_url, lang));
        const out = el("div");
        const tryBtn = r.method === "GET" && !r.path_params.length
          ? el("button", { class: "chip", title: t("Chamar agora e mostrar a resposta (até 20 KB)", "Call it now and show the response (up to 20 KB)"), onclick: async () => {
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
          el("div", {}, el("span", { class: `m ${r.method.toLowerCase()}` }, r.method), " ", el("code", {}, r.path),
            el("span", { class: "muted" }, `  ${r.module}.${r.handler}${r.origin === "inline" ? t(" (no Handler)", " (inline)") : ""}`)),
          r.doc ? (r.doc.includes("\n\n")
            ? el("details", {}, el("summary", { class: "doc" }, r.summary), el("div", { class: "doc" }, r.doc))
            : el("div", { class: "doc" }, r.doc)) : null,
          r.calls ? el("div", { class: "p" }, el("b", {}, "→ "), el("code", {}, r.calls)) : null,
          p(t("Caminho", "Path"), r.path_params), p("Query", r.query), p(t("Corpo JSON", "JSON body"), r.body),
          pre, el("div", { class: "chips" }, copyBtn(pre), tryBtn), out);
      };
      const sec = d.security ?? {};
      fill(v.body,
        el("div", { class: "tl-kv" },
          el("b", {}, "Base URL"), el("code", {}, d.base_url),
          el("b", {}, t("Versão", "Version")), el("span", {}, `${d.version} · ${d.count} ${t("rotas", "routes")}`),
          el("b", {}, t("Autenticação", "Auth")), el("span", {}, bi(sec.auth)),
          el("b", {}, "GET"), el("span", {}, bi(sec.get)),
          el("b", {}, "POST"), el("span", {}, bi(sec.post)),
          el("b", {}, "Host"), el("span", {}, bi(sec.host)),
          el("b", {}, t("Origens permitidas", "Allowed origins")), el("span", { class: "muted" }, (d.allowed_origins as string[]).join(" · ")),
          el("b", {}, t("Segredos", "Secrets")), el("span", {}, bi(sec.secrets)),
          el("b", {}, t("Erros", "Errors")), el("span", {}, el("code", {}, d.errors?.shape ?? ""), " · ",
            Object.entries(d.errors ?? {}).filter(([k]) => k !== "shape").map(([k, s]) => `${k} ${bi(String(s))}`).join(" · "))),
        rows.length ? null : el("div", { class: "empty" }, t("Nenhuma rota com esse filtro.", "No route matches this filter.")),
        ...[...groups.entries()].map(([mod, rs]) => el("div", {},
          el("div", { class: "tl-h" }, `${mod} `, el("span", { class: "muted", style: { fontWeight: "400" } }, modDoc.get(mod) ?? "")),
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
