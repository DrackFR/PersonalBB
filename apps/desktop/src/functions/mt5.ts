// MT5 — the user's own MetaTrader 5 as a read-only B3 real-time source (worker mt5feed.py, pack "realtime"): whether the
// terminal is open, logged in and connected (broker company, terminal build, ping — nothing from the account), what it
// feeds (header bid / ask, DOM, TAS, CHART intraday) and, with a security, its live quote with the quote's age.
// "<SEC> MT5" polls /api/mt5/quote/<sec> every 2 s while the panel is on screen; "MT5" alone shows the status.
import { api } from "../api";
import { register } from "../command";
import { dateTime, num, t } from "../format";
import { box, boxHead, kvRow } from "../screen";
import { mt5Status, type Mt5Status } from "../shell/mt5status";
import { el, loading } from "../ui";
import "./mt5.css";

const EVERY_MS = 2_000;

const STATE: Record<string, [pt: string, en: string]> = {
  connected: ["conectado", "connected"], disconnected: ["sem conexão com a corretora", "not connected to the broker"],
  not_running: ["terminal fechado", "terminal not running"], no_pack: ["pacote “realtime” não instalado", "“realtime” pack not installed"],
  not_windows: ["só no Windows", "Windows only"], disabled: ["desativado em SOURCES", "switched off in SOURCES"],
  busy: ["terminal não respondeu", "terminal did not answer"], error: ["erro", "error"],
};

const steps = () => el("ol", { class: "mt5-steps" },
  el("li", {}, t("Abra o MetaTrader 5 da sua corretora (o mesmo que você usa para operar) e faça login normalmente.",
    "Open your broker's MetaTrader 5 (the one you trade with) and log in as usual.")),
  el("li", {}, t("Deixe-o aberto: o PersonalBB se conecta ao terminal já aberto e só lê cotações — nunca abre o terminal, nunca faz login, nunca envia ordens nem lê saldo, posições ou histórico.",
    "Leave it open: PersonalBB attaches to the running terminal and only reads quotes — it never starts the terminal, never logs in, never sends orders and never reads balance, positions or history.")),
  el("li", {}, t("Com o terminal conectado, cabeçalho (compra / venda), DOM, TAS e o CHART intraday dos ativos da B3 passam a usar o MT5; fechado, voltam às fontes de antes.",
    "While the terminal is connected, the header (bid / ask), DOM, TAS and CHART intraday of B3 securities use MT5; when it is closed they go back to the previous sources.")),
  el("li", {}, t("Os dados são da licença da sua corretora: uso pessoal, não distribuir.", "The data come under your broker's licence: personal use, do not redistribute.")));

register({
  name: "MT5",
  title: ["MetaTrader 5 (tempo real B3)", "MetaTrader 5 (B3 real time)"],
  aliases: ["METATRADER"],
  needs: ["realtime"],
  usage: "[<B3 SEC>] MT5",
  examples: ["MT5", "PETR4 MT5", "WIN MT5", "WINZ26 MT5"],
  help: [
    "Usa o MetaTrader 5 da sua corretora como fonte de tempo real da B3, só para leitura: mostra se o terminal está aberto, logado e conectado (corretora, versão, ping — nada da conta) e, com um ativo (PETR4, WIN = contínuo do mini-índice, WINZ26, DOL), a cotação ao vivo e a idade dela. Com o terminal conectado, o cabeçalho (compra / venda), o DOM, o TAS e o CHART intraday dos ativos da B3 usam o MT5 automaticamente. Precisa do pacote “realtime” (SOURCES → Packs) e do Windows. O horário do servidor da corretora é convertido para UTC (padrão UTC−3, reestimado quando o mercado está andando).",
    "Uses your broker's MetaTrader 5 as a read-only B3 real-time source: shows whether the terminal is open, logged in and connected (broker, build, ping — nothing from the account) and, with a security (PETR4, WIN = mini-index continuous contract, WINZ26, DOL), its live quote and the quote's age. While the terminal is connected, the header (bid / ask), DOM, TAS and CHART intraday of B3 securities use MT5 automatically. Needs the “realtime” pack (SOURCES → Packs) and Windows. The broker's server clock is converted to UTC (UTC−3 by default, re-estimated while the market moves).",
  ],
  async render(v) {
    const sec = v.ctx.security ?? null;
    loading(v, "MetaTrader 5");
    const statusBox = el("div");
    const quoteBox = el("div");
    v.tool.replaceChildren(...(sec ? ["DOM", "TAS", "CHART"].map((fn) => el("button", { type: "button", class: "btn sm ghost",
      onclick: () => v.run(`${sec} ${fn}`) }, el("span", { class: "mn" }, fn), " ›")) : []),
      el("span", { class: "tb-spacer" }),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("SOURCES") }, el("span", { class: "mn" }, "SOURCES"), " ›"));
    v.body.replaceChildren(el("div", { class: "mt5" }, statusBox, quoteBox, box(boxHead(null, t("Como usar", "How to use")), steps())));

    const paintStatus = (s: Mt5Status | null) => {
      const st = s?.state ?? "error";
      const lbl = STATE[st] ?? [st, st];
      statusBox.replaceChildren(box(boxHead(null, t("Terminal", "Terminal")),
        kvRow(t("Estado", "State"), el("span", { class: s?.available ? "up" : "down" }, t(lbl[0], lbl[1]))),
        kvRow(t("Corretora", "Broker"), s?.broker ?? null),
        kvRow(t("Terminal", "Terminal"), s?.terminal ? `${s.terminal}${s.build ? ` · build ${s.build}` : ""}` : null),
        kvRow("Ping", s?.ping_ms != null ? `${num(s.ping_ms, 1)} ms` : null),
        kvRow(t("Relógio do servidor", "Server clock"), s?.offset_s != null ? `UTC${s.offset_s < 0 ? "−" : "+"}${num(Math.abs(s.offset_s) / 3600, 1)} h · ${
          s.offset_basis === "estimated" ? t("estimado", "estimated") : t("padrão B3", "B3 default")}` : null),
        s?.message ? el("div", { class: "note lb-note" }, s.message) : null));
      v.status({ source: s?.source ?? "MT5", base: t("só leitura de cotações", "quotes only, read-only"),
        badge: s?.available ? "fresh" : "error", badgeText: t(lbl[0], lbl[1]) });
    };

    const paintQuote = (q: any) => {
      const pct = q.pct == null ? null : `${q.pct > 0 ? "+" : ""}${num(q.pct * 100, 2)}%`;
      quoteBox.replaceChildren(box(boxHead(null, `${q.symbol}${q.description ? ` · ${q.description}` : ""}`),
        kvRow(t("Último", "Last"), q.last == null ? null : num(q.last, q.digits)),
        kvRow(t("Variação", "Change"), pct == null ? null : el("span", { class: q.pct >= 0 ? "up" : "down" }, pct)),
        kvRow(t("Compra / venda", "Bid / ask"), q.bid == null && q.ask == null ? null : `${num(q.bid, q.digits)} / ${num(q.ask, q.digits)}`),
        kvRow(t("Abertura · máx. · mín.", "Open · high · low"), q.open == null ? null : `${num(q.open, q.digits)} · ${num(q.high, q.digits)} · ${num(q.low, q.digits)}`),
        kvRow(t("Volume da sessão", "Session volume"), q.session_volume == null ? null : num(q.session_volume, 0)),
        kvRow(t("Horário da cotação", "Quote time"), q.time ? `${dateTime(q.time)} · ${t(`há ${num(q.age_s, 0)} s`, `${num(q.age_s, 0)} s old`)}` : null),
        kvRow(t("Fonte", "Source"), q.source)));
      v.status({ source: q.source, base: `${q.symbol} · ${t("cotação", "quote")}`, ingested: q.ingested_at,
        ...(q.age_s != null && q.age_s < 60 ? { badge: "fresh" as const, badgeText: t("ao vivo", "live") }
          : { badge: "stale" as const, badgeText: t(`há ${num(q.age_s ?? 0, 0)} s`, `${num(q.age_s ?? 0, 0)} s old`) }) });
    };

    let timer = 0;
    v.onDispose(() => clearTimeout(timer));
    const tick = async (first: boolean) => {
      if (v.signal.aborted) return;
      let next = EVERY_MS * 5;
      if (!document.hidden) {
        const s = await mt5Status(first);
        if (v.signal.aborted) return;
        paintStatus(s);
        if (sec && s?.available) {
          try {
            paintQuote(await api(`/api/mt5/quote/${encodeURIComponent(sec)}`, { signal: v.signal }));
            next = EVERY_MS;
          } catch (e) {
            if ((e as any)?.name === "AbortError") return;
            quoteBox.replaceChildren(el("div", { class: "note warn lb-note" }, (e as Error).message));
          }
        } else if (sec) {
          quoteBox.replaceChildren();
        }
      }
      timer = window.setTimeout(() => void tick(false), next);
    };
    await tick(true);
  },
});
