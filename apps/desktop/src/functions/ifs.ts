// IFS — industry statistics read by AI: one operating-KPI table across a company's listed industry peers, built from what
// the AI reader (KPI, worker dockpi.py) found in each company's own releases. Worker kpisector.py (docs/kpisector.md):
// GET /api/kpisector/<ticker>?n=12 (never calls the model) and POST /api/kpisector/read {ticker, max} (one background job,
// on click only: at most `max` model calls, one per peer with nothing read yet; polled here while it runs).
//   IFS <TICKER>      IFS AIR | AUTO | RETAIL: public industry statistics (indstats.ts)
import "./ifs.css";
import { api, post } from "../api";
import { register } from "../command";
import { big, date, dateTime, num, t } from "../format";
import type { View } from "../types";
import { el, fill } from "../ui";
import { renderIndustry } from "./indstats";
import { industryOfTails } from "./indstats-core";

interface Src { url: string | null; title: string | null; date: string | null; kind: string | null }
interface Cell { value: number; unit: string | null; period: string | null; label: string; quote: string; source: Src }
interface Key { id: string; key: string; label: [string, string]; basis: "stock" | "flow" | "change"; unit: string | null; same_unit: boolean; companies: number; period: string | null; total: number | null }
interface Row { ticker: string; name: string | null; values: Record<string, Cell>; countries: { name: string; units: number | null; period: string | null; new: boolean }[] }
interface Peer { ticker: string; name: string | null; mcap: number | null; currency: string | null; self: boolean; read: boolean; documents_read: number; last_read_at: string | null; latest: { title: string | null; date: string | null; url: string | null } | null }
interface Item { ticker: string; name: string | null; outcome: "pending" | "running" | "read" | "cached" | "skipped" | "error"; reason: string | null; cost: number | null }
interface Job { state: "idle" | "running" | "done" | "error" | "interrupted"; ticker?: string; industry?: string | null; max?: number; done?: number; total?: number; cost?: number; items?: Item[]; stopped?: string | null; error?: string | null; started_at?: string; finished_at?: string | null }
interface Payload {
  ticker: string; industry: string | null; level: string | null; sector: string | null; currency: string | null; source: string | null; as_of: string | null;
  peers: Peer[]; table: { keys: Key[]; rows: Row[] }; coverage: { read: number; total: number };
  plan: { unread: number; max_default: number; max_cap: number; calls: number };
  job: Job; ai: { state: "ready" | "disabled"; reason?: string }; note: [string, string]; errors: string[]; fixture?: boolean;
}
interface StartAnswer { disabled?: string; already_running?: boolean; started?: boolean; job?: Job }

const safeUrl = (u: string | null | undefined) => (u && /^https?:\/\//i.test(u) ? u : null);
const fmt = (v: number | null | undefined) => (v == null ? "—" : num(v, Number.isInteger(v) ? 0 : Math.abs(v) < 10 ? 2 : 1));
const BASIS: Record<Key["basis"], [string, string]> = { stock: ["", ""], flow: ["no período", "in the period"], change: ["variação", "change"] };
const OUTCOME: Record<Item["outcome"], [string, string]> = {
  pending: ["na fila", "queued"], running: ["lendo…", "reading…"], read: ["lido", "read"], cached: ["já lido", "already read"],
  skipped: ["pulado", "skipped"], error: ["erro", "error"],
};
const POLL_MS = 4000;

register({
  name: "IFS",
  title: ["Estatísticas do setor", "Industry statistics"],
  usage: "IFS <TICKER> | IFS AIR|AUTO|RETAIL",
  tails: ["AIR", "AUTO", "RETAIL"],
  examples: ["IFS AIR", "IFS AUTO", "IFS RETAIL", "IFS SMFT3", "IFS AAPL.US"],
  help: [
    "IFS AIR, IFS AUTO e IFS RETAIL mostram estatísticas públicas do setor: aviação (BTS nos EUA, ANAC no Brasil), veículos (BTS/BEA, ANFAVEA, Fenabrave e emplacamentos europeus da ACEA) e varejo (Census e PMC do IBGE). Com um ticker, a tela mostra os indicadores operacionais (lojas, aberturas, países, clientes, frota, capacidade…) das empresas do mesmo setor, lado a lado. Os pares são as empresas listadas da mesma indústria do TradingView no mesmo mercado (B3 ou EUA), da maior para a menor. Cada número foi lido pela IA no release da própria empresa (função KPI) e só aparece quando a citação está no documento, palavra por palavra; passe o mouse ou clique na célula para ver a citação e abrir o documento. Entram só indicadores da empresa inteira que pelo menos duas empresas divulgam. Unidades e definições são as de cada empresa: nada é convertido, e o total só aparece quando todas usam a mesma unidade e o mesmo período. O que falta aparece como —, nunca como zero. Abrir esta tela não gasta nada; o botão ✦ Ler os releases do setor com IA lê o último release das empresas ainda não lidas (até o número escolhido, no máximo 12 chamadas ao modelo, uma por empresa), com a sua chave Anthropic, dentro do teto diário, e para no primeiro limite atingido. Clique numa empresa para abrir o KPI dela.",
    "IFS AIR, IFS AUTO and IFS RETAIL show public industry statistics: airlines (BTS for the US, ANAC for Brazil), vehicles (BTS/BEA, ANFAVEA, Fenabrave and ACEA European registrations) and retail (US Census and IBGE PMC). With a ticker, the screen shows the operating indicators (stores, openings, countries, customers, fleet, capacity…) of the companies of one industry, side by side. Peers are the listed companies of the same TradingView industry on the same market (B3 or US), largest first. Every number was read by the AI in the company's own release (the KPI function) and is shown only when its quote is in the document, word for word; hover or click a cell to see the quote and open the document. Only company-wide indicators that at least two companies report are shown. Units and definitions are each company's own: nothing is converted, and a total is shown only when all use the same unit and period. A missing value shows as —, never as zero. Opening this screen spends nothing; the ✦ Read the industry's releases with AI button reads the latest release of the companies not read yet (up to the number chosen, at most 12 model calls, one per company), with your Anthropic key, within the daily ceiling, and stops at the first limit reached. Click a company to open its KPI.",
  ],
  async render(v: View) {
    const industry = v.ctx.security ? null : industryOfTails(v.ctx.tails);
    if (industry) return renderIndustry(v, industry);
    v.subtitle(t("Estatísticas do setor", "Industry statistics"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const start = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
    const field = el("input", { class: "field ifs-tk", value: start, placeholder: "SMFT3 · AAPL.US", "aria-label": "Ticker", spellcheck: "false" }) as HTMLInputElement;
    const go = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Montar", "▶ Build")) as HTMLButtonElement;
    field.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
    const out = el("div", { class: "ifs-out" });
    const st = { d: null as Payload | null, col: "", cell: null as { row: Row; key: Key } | null, max: 6, busy: false, err: "" };
    let seq = 0;
    let timer = 0;
    const stopPoll = () => { window.clearTimeout(timer); timer = 0; };
    v.onDispose(stopPoll);
    sig.addEventListener("abort", stopPoll);
    const open = (fn: string, security: string) => v.newTab?.({ fn, tails: [], security });

    const load = async (quiet = false) => {
      const tk = field.value.trim().toUpperCase();
      stopPoll();
      if (!tk) {
        fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: SMFT3, AAPL.US).", "Type a B3 or US ticker (e.g. SMFT3, AAPL.US).")));
        return;
      }
      const my = ++seq;
      if (!quiet) {
        go.disabled = true;
        st.cell = null; st.err = "";
        fill(out, el("div", { class: "empty" }, t("Buscando os pares e o que já foi lido…", "Fetching the peers and what was already read…")));
      }
      try {
        const d = await api<Payload>(`/api/kpisector/${encodeURIComponent(tk)}?n=12`, { signal: sig, timeoutMs: 60_000 });
        if (my !== seq || sig.aborted) return;
        st.d = d;
        if (!d.table.keys.some((k) => k.id === st.col)) st.col = d.table.keys[0]?.id ?? "";
        st.max = Math.min(Math.max(1, st.max), d.plan.max_cap);
        paint();
        v.status({ source: d.fixture ? "fixture" : `${d.source ?? "TradingView"} · ${t("IA sobre releases CVM/SEC", "AI over CVM/SEC releases")}`,
                   ingested: d.as_of, badge: d.fixture ? "fixture" : "fresh", badgeText: d.fixture ? "fixture" : t("lido", "read") });
        if (d.job.state === "running" && d.job.ticker === d.ticker) timer = window.setTimeout(() => void load(true), POLL_MS);
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError" || sig.aborted) return;
        if (quiet && st.d) { st.err = e instanceof Error ? e.message : String(e); paint(); return; }
        fill(out, el("div", { class: "err" }, el("strong", {}, "IFS"), e instanceof Error ? e.message : String(e)));
      } finally {
        if (my === seq) go.disabled = false;
      }
    };

    const readAll = async () => {
      const d = st.d;
      if (!d || st.busy) return;
      st.busy = true; st.err = "";
      paint();
      try {
        const r = await post<StartAnswer>("/api/kpisector/read", { ticker: d.ticker, max: st.max }, {}, { signal: sig, timeoutMs: 60_000 });
        if (sig.aborted) return;
        if (r.disabled) st.err = r.disabled;
        else if (r.already_running) st.err = t("Já há uma leitura do setor em andamento; acompanhe abaixo.", "An industry reading is already running; follow it below.");
      } catch (e) {
        if ((e as any)?.name === "AbortError" || sig.aborted) return;
        st.err = e instanceof Error ? e.message : String(e);
      } finally {
        st.busy = false;
      }
      if (!sig.aborted) void load(true);
    };

    const colHead = (k: Key) => {
      const b = BASIS[k.basis];
      return el("th", { class: `n ifs-col${k.id === st.col ? " on" : ""}`, title: t("Clique para ordenar as barras por este indicador", "Click to rank the bars by this indicator"),
                        onclick: () => { st.col = k.id; paint(); } },
        el("div", {}, t(k.label[0], k.label[1])),
        el("small", { class: "ifs-u" }, [t(b[0], b[1]), k.same_unit ? (k.unit ?? "") : "≠"].filter(Boolean).join(" · ")));
    };
    const cellTd = (row: Row, k: Key) => {
      const c = row.values[k.id];
      if (!c) return el("td", { class: "n ifs-miss" }, "—");
      const on = st.cell?.row.ticker === row.ticker && st.cell.key.id === k.id;
      return el("td", { class: `n ifs-cell${on ? " on" : ""}`, title: `“${c.quote}”${c.source.title ? ` — ${c.source.title}` : ""}`, tabindex: "0",
                        onclick: () => { st.cell = on ? null : { row, key: k }; paint(); },
                        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { st.cell = on ? null : { row, key: k }; paint(); } } },
        el("b", {}, fmt(c.value)), c.unit ? el("span", { class: "ifs-u" }, ` ${c.unit}`) : null,
        el("small", { class: "ifs-p" }, c.period ?? date(c.source.date)));
    };

    const quoteBox = () => {
      if (!st.cell) return null;
      const { row, key } = st.cell;
      const c = row.values[key.id];
      if (!c) return null;
      const u = safeUrl(c.source.url);
      return el("div", { class: "ifs-quote" },
        el("div", {}, el("b", {}, row.ticker), ` · ${t(key.label[0], key.label[1])} (${c.label}): `, el("b", {}, `${fmt(c.value)}${c.unit ? ` ${c.unit}` : ""}`), ` · ${c.period ?? "—"}`),
        el("blockquote", {}, `“${c.quote}”`),
        el("div", { class: "ifs-src" }, `${date(c.source.date)} · `,
          u ? el("a", { href: u, target: "_blank", rel: "noopener" }, c.source.title || t("documento", "document")) : (c.source.title ?? t("documento sintético", "synthetic document")),
          " ", el("button", { type: "button", class: "btn sm ghost", onclick: () => open("KPI", row.ticker) }, "KPI ›")));
    };

    const bars = (d: Payload) => {
      const k = d.table.keys.find((x) => x.id === st.col);
      if (!k) return null;
      const rows = d.table.rows.filter((r) => r.values[k.id]).sort((a, b) => b.values[k.id].value - a.values[k.id].value);
      const top = Math.max(...rows.map((r) => Math.abs(r.values[k.id].value)), 0) || 1;
      return el("section", { class: "ifs-card" },
        el("div", { class: "sect" }, `${t("Ranking", "Ranking")} · ${t(k.label[0], k.label[1])}${k.total != null ? ` · ${t("total", "total")} ${fmt(k.total)} ${k.unit ?? ""}` : ""}`),
        !k.same_unit ? el("div", { class: "ifs-warn" }, t("Unidades diferentes entre as empresas: a ordem é só dos números, não da mesma medida.",
                                                         "Units differ between companies: the order is of the numbers only, not of the same measure.")) : null,
        el("div", { class: "ifs-bars" }, ...rows.map((r) => {
          const c = r.values[k.id];
          const w = Math.max(1, (Math.abs(c.value) / top) * 100);
          return el("div", { class: `ifs-brow${r.ticker === d.ticker ? " me" : ""}` },
            el("button", { type: "button", class: "ifs-tk-link", onclick: () => open("KPI", r.ticker), title: r.name ?? r.ticker }, r.ticker),
            el("div", { class: "ifs-track" }, el("div", { class: `ifs-fill${c.value < 0 ? " neg" : ""}`, style: { width: `${w}%` } })),
            el("span", { class: "n" }, `${fmt(c.value)}${c.unit ? ` ${c.unit}` : ""}`), el("small", { class: "ifs-p" }, c.period ?? ""));
        })));
    };

    const jobBox = (d: Payload) => {
      const j = d.job;
      const mine = j.ticker === d.ticker;
      const running = j.state === "running";
      const calls = Math.min(d.plan.unread, st.max);
      const why = d.ai.state !== "ready" ? (d.ai.reason ?? t("IA indisponível", "AI unavailable")) : "";
      const btn = el("button", { type: "button", class: "btn ai", disabled: st.busy || running || !!why || calls === 0, onclick: () => readAll(),
                                 title: why || t(`Até ${calls} chamada(s) ao modelo, uma por empresa ainda não lida`, `Up to ${calls} model call(s), one per company not read yet`) },
        st.busy ? t("Iniciando…", "Starting…") : t(`✦ Ler os releases do setor com IA (até ${calls})`, `✦ Read the industry's releases with AI (up to ${calls})`));
      const sizes = [3, 6, 12].filter((n) => n <= d.plan.max_cap);
      const items = j.items ?? [];
      return el("section", { class: "ifs-card" },
        el("div", { class: "sect" }, t("Leitura por IA", "AI reading")),
        el("div", { class: "ifs-jobbar" }, btn,
          el("span", { class: "chips" }, el("span", { class: "ifs-lbl" }, t("até", "up to")),
            ...sizes.map((n) => el("button", { type: "button", class: `chip${st.max === n ? " on" : ""}`, disabled: running, onclick: () => { st.max = n; paint(); } }, String(n))))),
        el("div", { class: "ifs-note" }, why ? why
          : calls === 0 ? t("Todas as empresas listadas já têm um release lido.", "Every company listed already has a release read.")
          : t(`Fará no máximo ${calls} chamada(s) ao modelo mais barato — uma por empresa ainda não lida, da maior para a menor —, com a sua chave, dentro do teto diário; para no primeiro limite atingido. Nada é enviado antes do clique.`,
              `At most ${calls} call(s) to the cheapest model — one per company not read yet, largest first —, with your key, within the daily ceiling; stops at the first limit reached. Nothing is sent before the click.`)),
        st.err ? el("div", { class: "err" }, st.err) : null,
        j.state !== "idle" && items.length ? el("div", { class: "ifs-job" },
          el("div", {}, el("b", {}, running ? t("Lendo", "Reading") : j.state === "interrupted" ? t("Interrompida", "Interrupted") : j.state === "error" ? t("Erro", "Error") : t("Concluída", "Finished")),
            ` · ${j.done ?? 0}/${j.total ?? 0}${mine ? "" : ` · ${j.ticker}`} · US$ ${num(j.cost ?? 0, 4)}`,
            j.stopped === "budget" ? t(" · parou no limite de gasto", " · stopped at the spending limit") : "",
            j.finished_at ? el("small", { class: "ifs-p" }, ` ${dateTime(j.finished_at)}`) : null),
          running ? el("progress", { class: "ifs-prog", max: String(j.total || 1), value: String(j.done ?? 0) }) : null,
          el("ul", { class: "ifs-items" }, ...items.map((it) => el("li", { class: `o-${it.outcome}` }, el("b", {}, it.ticker), ` ${t(...OUTCOME[it.outcome])}`,
            it.cost ? ` · US$ ${num(it.cost, 4)}` : "", it.reason ? el("small", { class: "ifs-p" }, ` — ${it.reason}`) : null))),
          j.error ? el("div", { class: "err" }, j.error) : null) : null);
    };

    const peersBox = (d: Payload) => el("section", { class: "ifs-card" },
      el("div", { class: "sect" }, t(`Empresas do setor (${d.peers.length})`, `Companies of the industry (${d.peers.length})`)),
      el("div", { class: "ifs-scroll" }, el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, el("th", {}, "Ticker"), el("th", {}, t("Nome", "Name")), el("th", { class: "n" }, `${t("Valor de mercado", "Market cap")}${d.currency ? ` (${d.currency})` : ""}`),
          el("th", {}, t("Lido", "Read")), el("th", {}, t("Último documento lido", "Latest document read")), el("th", {}, t("Lido em", "Read at")))),
        el("tbody", {}, ...d.peers.map((p) => {
          const u = safeUrl(p.latest?.url);
          return el("tr", { class: p.self ? "ifs-me" : "" },
            el("td", {}, el("button", { type: "button", class: "ifs-tk-link", onclick: () => open("KPI", p.ticker) }, p.ticker)),
            el("td", {}, p.name ?? "—"), el("td", { class: "n" }, p.mcap == null ? "—" : big(p.mcap, 1)),
            el("td", {}, p.read ? `✓ ${p.documents_read}` : "—"),
            el("td", {}, p.latest ? [`${date(p.latest.date)} · `, u ? el("a", { href: u, target: "_blank", rel: "noopener" }, p.latest.title ?? t("documento", "document")) : (p.latest.title ?? "—")] : "—"),
            el("td", {}, p.last_read_at ? dateTime(p.last_read_at) : "—"));
        })))));

    const paint = () => {
      const d = st.d;
      if (!d) return;
      const keys = d.table.keys;
      const table = keys.length
        ? el("div", { class: "ifs-scroll" }, el("table", { class: "grid ifs-tbl" },
            el("thead", {}, el("tr", {}, el("th", {}, t("Empresa", "Company")), ...keys.map(colHead))),
            el("tbody", {}, ...d.table.rows.map((r) => el("tr", { class: r.ticker === d.ticker ? "ifs-me" : "" },
              el("td", {}, el("button", { type: "button", class: "ifs-tk-link", onclick: () => open("KPI", r.ticker), title: t("Abrir KPI", "Open KPI") }, r.ticker),
                el("small", { class: "ifs-p" }, ` ${r.name ?? ""}`),
                r.countries.length ? el("div", { class: "ifs-ctry" }, r.countries.map((c) => `${c.name}${c.units != null ? ` ${fmt(c.units)}` : ""}${c.new ? " ★" : ""}`).join(" · ")) : null),
              ...keys.map((k) => cellTd(r, k)))))))
        : el("div", { class: "empty" }, d.coverage.read < 2
            ? t("Menos de duas empresas lidas: ainda não há o que comparar. Leia os releases do setor abaixo.", "Fewer than two companies read: nothing to compare yet. Read the industry's releases below.")
            : t("Nenhum indicador da empresa inteira é divulgado por duas ou mais empresas lidas.", "No company-wide indicator is reported by two or more of the companies read."));
      fill(out,
        el("div", { class: "ifs-head" },
          el("b", {}, d.industry ?? t("setor não identificado", "industry not identified")),
          d.level === "sector" ? el("small", { class: "ifs-p" }, t(" (setor: a indústria tem poucas empresas)", " (sector: the industry has few companies)")) : null,
          el("span", { class: "ifs-cov" }, t(`${d.coverage.read} de ${d.coverage.total} empresas lidas`, `${d.coverage.read} of ${d.coverage.total} companies read`)),
          d.fixture ? el("span", { class: "badge" }, "fixture") : null),
        el("section", { class: "ifs-card" }, el("div", { class: "sect" }, t("Indicadores operacionais por empresa", "Operating indicators by company")), table, quoteBox()),
        el("div", { class: "ifs-main" }, el("div", { class: "ifs-col2" }, bars(d), jobBox(d)), el("div", { class: "ifs-col2" }, peersBox(d))),
        el("div", { class: "ifs-note" }, t(d.note[0], d.note[1])),
        ...d.errors.map((e) => el("div", { class: "ifs-warn" }, e)));
      v.setExport(() => ({
        name: `IFS_${d.ticker}`,
        header: ["Ticker", t("Nome", "Name"), ...keys.flatMap((k) => [`${t(k.label[0], k.label[1])}${k.basis === "stock" ? "" : ` (${k.basis})`}`, t("unidade", "unit"), t("período", "period")])],
        rows: d.table.rows.map((r) => [r.ticker, r.name, ...keys.flatMap((k) => { const c = r.values[k.id]; return c ? [c.value, c.unit, c.period] : [null, null, null]; })]),
      }));
    };

    v.body.replaceChildren(el("div", { class: "ifs" },
      el("div", { class: "ifs-bar" }, el("span", { class: "ifs-lbl" }, "Ticker"), field, go,
        el("button", { type: "button", class: "btn sm ghost", onclick: () => load() }, t("Atualizar", "Refresh"))),
      out));
    if (start) void load();
    else fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: SMFT3, AAPL.US).", "Type a B3 or US ticker (e.g. SMFT3, AAPL.US).")));
  },
});
