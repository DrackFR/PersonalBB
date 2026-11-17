// ARGOS — "vigia as suas teses": the thesis monitor of the KRNS AI family, in a panel (tab) of its own. Worker
// argos.py: GET /api/argos lists the open theses of TESE with their signals (target and invalidation near or hit,
// horizon, catalysts, unusual moves against the security's own volatility, news and filings since the thesis was
// last touched or checked), most attention first — no AI, nothing leaves the PC. ✦ Checar (POST /api/argos/ai, on a
// click) sends one thesis and the numbered evidence to the model and shows: still standing or not, whether the written
// invalidation condition looks met, points for and against with their evidence, what cannot be answered. The thesis
// text is personal data: the check runs only with "personal data" on in the ASK settings.
import "./addon.css";
import "./argos.css";
import { api, post } from "../api";
import { register } from "../command";
import { date, dateTime, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

type Level = "alert" | "watch" | "info";
interface Signal { id: string; level: Level; pt: string; en: string; weight: number }
interface Ev { id: string; kind: string; date: string | null; text: string; url?: string | null }
interface Point { text: string; cites: string[]; unsupported: boolean }
interface Check {
  status: "intact" | "strengthened" | "weakened" | "broken" | "unclear"; summary: string; invalidation_met: "yes" | "no" | "unknown";
  invalidation_why: string; points_for: Point[]; points_against: Point[]; catalysts: { catalyst: string; happened: string; cites: string[] }[];
  unknowns: string[]; next_check: string; evidence: Ev[]; docs_read?: { date: string | null; title: string; url: string; ok: boolean; chars: number | null; why: string | null }[]; model: string; cost: number | null; at: string; outdated: boolean;
}
interface Row {
  id: number; ticker: string; title: string; side: "long" | "short"; conviction: number | null; target: number | null; inval_price: number | null;
  inval_text: string | null; horizon: string | null; days_to_horizon: number | null; last: number | null; last_date: string | null; pnl: number | null;
  to_target: number | null; to_inval: number | null; price: { chg5: number | null; chg20: number | null; z5: number | null; z20: number | null; off_high: number | null } | null;
  evidence: { since: string; news_new: number; filings_new: number; news: number; filings: number; errors: string[] } | null;
  signals: Signal[]; attention: number; level: Level | null; check: Check | null; price_error: string | null; updated_at: string;
  next_catalyst: { date: string; text: string; days: number } | null;
}
interface Payload { theses: Row[]; count: number; counts: Record<string, number>; today: string; personal_allowed: boolean; ai_key: boolean; computed_at: string }

const LV: Record<Level, { badge: string; name: [string, string] }> = {
  alert: { badge: "error", name: ["Alerta", "Alert"] }, watch: { badge: "warn", name: ["Atenção", "Watch"] }, info: { badge: "info", name: ["Info", "Info"] },
};
const ST: Record<Check["status"], { cls: string; name: [string, string] }> = {
  intact: { cls: "manual", name: ["De pé", "Intact"] }, strengthened: { cls: "fresh", name: ["Reforçada", "Strengthened"] },
  weakened: { cls: "warn", name: ["Enfraquecida", "Weakened"] }, broken: { cls: "error", name: ["Quebrada", "Broken"] },
  unclear: { cls: "stale", name: ["Inconclusiva", "Unclear"] },
};
const YN: Record<string, [string, string]> = { yes: ["sim", "yes"], no: ["não", "no"], unknown: ["não dá para dizer", "cannot tell"] };
const sp = (v: number | null | undefined, d = 1) => (v == null ? "" : `${v > 0 ? "+" : ""}${num(v * 100, d)}%`);
const dir = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const safeUrl = (u: string | null | undefined) => (u && /^https?:\/\//i.test(u) ? u : null);

register({
  name: "ARGOS",
  title: ["Argos · vigia das teses", "Argos · thesis monitor"],
  ownTab: true,
  usage: "ARGOS [TICKER]",
  examples: ["ARGOS", "ARGOS PETR4"],
  help: [
    "Argos (KRNS AI) — vigia as suas teses abertas (TESE) e diz quais pedem atenção hoje. Para cada tese, sinais calculados sem IA: alvo ou invalidação atingidos ou a menos de 5%, horizonte vencido ou a 30 dias, catalisadores atrasados ou próximos, queda de 10% ou mais contra a tese desde a entrada, movimento incomum em 5 ou 20 pregões (em desvios da volatilidade diária do próprio ativo), tese sem edição há 120 dias e quantas notícias e documentos do ticker saíram desde a última edição ou checagem. A lista vem ordenada pela atenção (soma dos pesos dos sinais). ✦ Checar tese envia UMA tese (texto, alvo, condição de invalidação, catalisadores) e as evidências numeradas (preço, trechos de documentos, manchetes) ao modelo, que responde se ela segue de pé, se a condição de invalidação parece ter ocorrido, pontos a favor e contra com as evidências citadas, o que não dá para responder e o que checar em seguida. A tese é dado pessoal: a checagem só roda com “dados pessoais” ligado em ASK → Ajustes; sem isso nada é enviado. Usa a sua chave Anthropic dentro do teto diário. Lê trechos dos documentos mais recentes da CVM/SEC (baixados do regulador e lidos aqui) e as manchetes das notícias; não é recomendação.",
    "Argos (KRNS AI) — watches your open theses (TESE) and says which need attention today. For each thesis, signals computed without AI: target or invalidation reached or within 5%, horizon passed or within 30 days, catalysts overdue or coming, a fall of 10% or more against the thesis since entry, an unusual move over 5 or 20 sessions (in deviations of the security's own daily volatility), a thesis not edited for 120 days, and how many news items and filings of the ticker came out since the last edit or check. The list is ordered by attention (the sum of the signals' weights). ✦ Check thesis sends ONE thesis (text, target, invalidation condition, catalysts) and the numbered evidence (price, filing excerpts, headlines) to the model, which answers whether it still stands, whether the invalidation condition looks met, points for and against with the evidence cited, what cannot be answered and what to check next. The thesis is personal data: the check runs only with “personal data” on in ASK → Settings; without it nothing is sent. Uses your Anthropic key within the daily ceiling. Reads excerpts of the newest CVM/SEC filings (downloaded from the regulator and read here) and the news headlines; not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Vigia das teses", "Thesis monitor"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const want = (v.ctx.security ?? v.ctx.tails.find((x) => /^[A-Z0-9][A-Z0-9.\-^]{2,24}$/i.test(x)) ?? "").toUpperCase();
    const st = { d: null as Payload | null, sel: null as number | null, busy: new Set<number>(), err: {} as Record<number, string>, filter: "all" as "all" | Level | "quiet" };
    const kpis = el("div", { class: "adn-kpis" });
    const list = el("div");
    const detail = el("div", { class: "adn-col" });
    const refresh = el("button", { type: "button", class: "btn sm", onclick: () => load() }, t("Atualizar", "Refresh")) as HTMLButtonElement;
    let seq = 0;
    const tp = (s: { pt: string; en: string }) => (settings.lang === "en" ? s.en : s.pt);
    const open = (fn: string, tails: string[] = [], security?: string) => v.newTab?.({ fn, tails, security });

    const load = async () => {
      const my = ++seq;
      refresh.disabled = true;
      if (!st.d) fill(list, skeleton());
      try {
        const d = await api<Payload>("/api/argos", { signal: sig, timeoutMs: 180_000 });
        if (my !== seq) return;
        st.d = d;
        if (st.sel == null || !d.theses.some((r) => r.id === st.sel)) st.sel = (d.theses.find((r) => r.ticker === want) ?? d.theses[0])?.id ?? null;
        paint();
        v.status({ source: t("TESE · preços SALT · notícias · documentos", "TESE · SALT prices · news · filings"), ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(list, el("div", { class: "err" }, e instanceof Error ? e.message : String(e)));
      } finally {
        if (my === seq) refresh.disabled = false;
      }
    };

    const kpi = (label: string, val: string, sub = "", cls = "", on?: () => void, active = false) =>
      el(on ? "button" : "div", { class: `adn-kpi${on ? " arg-kbtn" : ""}${active ? " on" : ""}`, ...(on ? { type: "button", onclick: on, "aria-pressed": String(active) } : {}) },
        el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);

    const paint = () => {
      const d = st.d!;
      const c = d.counts;
      const pick = (f: typeof st.filter) => () => { st.filter = st.filter === f ? "all" : f; paint(); };
      const checked = d.theses.filter((r) => r.check).length;
      fill(kpis,
        kpi(t("Teses abertas", "Open theses"), String(d.count), date(d.today), "", pick("all"), st.filter === "all"),
        kpi(t("Alerta", "Alert"), String(c.alert ?? 0), t("agir ou rever", "act or review"), c.alert ? "down" : "", pick("alert"), st.filter === "alert"),
        kpi(t("Atenção", "Watch"), String(c.watch ?? 0), t("olhar esta semana", "look this week"), c.watch ? "warn" : "", pick("watch"), st.filter === "watch"),
        kpi(t("Quietas", "Quiet"), String((c.quiet ?? 0) + (c.info ?? 0)), t("nada pede ação", "nothing asks for action"), "", pick("quiet"), st.filter === "quiet"),
        kpi(t("Checadas por IA", "AI-checked"), `${checked}/${d.count}`, d.personal_allowed ? t("dados pessoais: ligado", "personal data: on") : t("dados pessoais: desligado", "personal data: off"), d.personal_allowed ? "" : "m"));
      if (!d.count) {
        fill(list, el("div", { class: "empty" }, t("Nenhuma tese aberta. Escreva a primeira em TESE.", "No open thesis. Write the first one in TESE."), " ",
          el("button", { type: "button", class: "btn sm", onclick: () => open("TESE") }, "TESE ›")));
        fill(detail);
        return;
      }
      const rows = d.theses.filter((r) => st.filter === "all" || (st.filter === "quiet" ? r.level == null || r.level === "info" : r.level === st.filter));
      fill(list, el("div", { class: "adn-scroll" }, el("table", { class: "grid fit arg-tbl" },
        el("thead", {}, el("tr", {}, ...[["", ""], [t("Ativo", "Security"), ""], [t("Tese", "Thesis"), ""], [t("Último", "Last"), "n"], ["P&L", "n"], [t("Alvo", "Target"), "n"],
          [t("Inval.", "Inval."), "n"], [t("Horiz.", "Horizon"), "n"], ["✦", ""], [t("Sinais", "Signals"), ""]]
          .map(([x, cls]) => el("th", { class: cls }, x)))),
        el("tbody", {}, ...rows.map((r) => {
          const top = r.signals.slice(0, 1);
          const tr = el("tr", { class: `pick${r.id === st.sel ? " sel" : ""}`, tabindex: "0", onclick: () => { st.sel = r.id; paint(); },
            onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); st.sel = r.id; paint(); } } },
            el("td", {}, el("i", { class: `dot ${r.level === "alert" ? "bad" : r.level === "watch" ? "warn" : r.level === "info" ? "info" : "ok"}`, title: r.level ? t(...LV[r.level].name) : t("quieta", "quiet") })),
            el("td", {}, r.ticker, el("small", { class: "m" }, ` ${r.side === "long" ? "L" : "S"}`)),
            el("td", { class: "arg-title", title: r.title }, r.title),
            el("td", { class: "n" }, r.last == null ? "—" : num(r.last, 2)),
            el("td", { class: `n ${dir(r.pnl)}` }, sp(r.pnl)),
            el("td", { class: "n" }, sp(r.to_target)), el("td", { class: `n ${r.to_inval != null && Math.abs(r.to_inval) <= 0.05 ? "down" : ""}` }, sp(r.to_inval)),
            el("td", { class: `n ${r.days_to_horizon != null && r.days_to_horizon < 0 ? "down" : ""}` }, r.days_to_horizon == null ? "" : `${r.days_to_horizon}d`),
            el("td", {}, r.check ? el("span", { class: `badge ${ST[r.check.status].cls}`, title: `${dateTime(r.check.at)}${r.check.outdated ? t(" · tese editada depois", " · thesis edited since") : ""}` },
              t(...ST[r.check.status].name), r.check.outdated ? " *" : "") : el("span", { class: "m" }, "—")),
            el("td", { class: "arg-sigs" }, ...top.map((s) => el("span", { class: `badge ${LV[s.level].badge}`, title: tp(s) }, tp(s))),
              r.signals.length > 1 ? el("small", { class: "m", title: r.signals.slice(1).map(tp).join("\n") }, ` +${r.signals.length - 1}`) : null));
          return tr;
        })))));
      paintDetail();
    };

    const cite = (id: string, ev: Ev[]) => {
      const e = ev.find((x) => x.id === id);
      const url = safeUrl(e?.url);
      const label = `${e?.date ? `${date(e.date)} · ` : ""}${e?.text ?? ""}`;
      return url ? el("a", { class: "arg-cite", href: url, target: "_blank", rel: "noopener", title: label }, id) : el("span", { class: "arg-cite", title: label }, id);
    };
    const points = (title: string, cls: string, pts: Point[], ev: Ev[]) => el("div", { class: "arg-side" },
      el("div", { class: `arg-side-h ${cls}` }, title),
      pts.length ? el("ul", { class: "arg-pts" }, ...pts.map((p) => el("li", {}, el("span", {}, p.text), " ",
        ...(p.unsupported ? [el("span", { class: "badge stale", title: t("o modelo não citou evidência válida", "the model cited no valid evidence") }, t("sem fonte", "unsupported"))] : p.cites.map((c) => cite(c, ev))))))
        : el("div", { class: "adn-note" }, t("nenhum ponto", "no point")));

    const checkBlock = (r: Row) => {
      const d = st.d!;
      const busy = st.busy.has(r.id);
      const why = !d.ai_key ? t("Defina a chave Anthropic em SOURCES para usar a checagem.", "Set the Anthropic key in SOURCES to use the check.")
        : !d.personal_allowed ? t("A tese é um dado pessoal. Ligue “dados pessoais” em ASK → Ajustes para a IA poder lê-la; sem isso nada é enviado.",
                                  "The thesis is personal data. Turn on “personal data” in ASK → Settings so the AI may read it; without it nothing is sent.") : "";
      const btn = el("button", { type: "button", class: "btn ai", disabled: busy || !!why, onclick: () => runCheck(r.id) },
        busy ? t("Checando…", "Checking…") : r.check ? t("✦ Checar de novo", "✦ Check again") : t("✦ Checar tese", "✦ Check thesis")) as HTMLButtonElement;
      const head = el("div", { class: "adn-h" }, el("b", {}, t("Checagem por IA", "AI check")), el("span", { class: "adn-fill" }),
        why && !d.personal_allowed && d.ai_key ? el("button", { type: "button", class: "btn sm ghost", onclick: () => open("ASK") }, "ASK ›") : null, btn);
      const c = r.check;
      return el("section", { class: "adn-card" }, head,
        why ? el("div", { class: "adn-note" }, why) : null,
        st.err[r.id] ? el("div", { class: "adn-err" }, st.err[r.id]) : null,
        busy ? skeleton() : null,
        !c ? (why || busy ? null : el("div", { class: "adn-note" }, t("Envia esta tese e as evidências abaixo ao modelo (sua chave, dentro do teto diário). Nada é enviado antes do clique.",
                                                                    "Sends this thesis and the evidence below to the model (your key, within the daily ceiling). Nothing is sent before the click.")))
          : el("div", { class: "arg-check" },
            el("div", { class: "arg-verdict" }, el("span", { class: `badge ${ST[c.status].cls}` }, t(...ST[c.status].name)),
              el("span", { class: "m" }, `${t("invalidação ocorreu", "invalidation met")}: `), el("b", { class: c.invalidation_met === "yes" ? "down" : "" }, t(...(YN[c.invalidation_met] ?? YN.unknown))),
              el("span", { class: "adn-fill" }), el("small", { class: "m" }, `${dateTime(c.at)} · ${c.model}${c.cost != null ? ` · US$ ${num(c.cost, 3)}` : ""}`)),
            c.outdated ? el("div", { class: "adn-note warn" }, t("A tese foi editada depois desta checagem.", "The thesis was edited after this check.")) : null,
            el("p", { class: "arg-sum" }, c.summary),
            c.invalidation_why ? el("div", { class: "adn-note" }, c.invalidation_why) : null,
            el("div", { class: "arg-2" }, points(t("A favor", "For"), "up", c.points_for, c.evidence), points(t("Contra", "Against"), "down", c.points_against, c.evidence)),
            c.catalysts.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Catalisadores", "Catalysts")),
              el("ul", { class: "arg-pts" }, ...c.catalysts.map((k) => el("li", {}, el("span", {}, k.catalyst), " ",
                el("span", { class: `badge ${k.happened === "yes" ? "fresh" : k.happened === "no" ? "manual" : "stale"}` }, `${t("ocorreu", "happened")}: ${t(...(YN[k.happened] ?? YN.unknown))}`), " ",
                ...k.cites.map((x) => cite(x, c.evidence)))))) : null,
            c.unknowns.length ? el("div", {}, el("div", { class: "adn-sub" }, t("O que as evidências não respondem", "What the evidence cannot answer")),
              el("ul", { class: "adn-caveats" }, ...c.unknowns.map((u) => el("li", {}, u)))) : null,
            c.next_check ? el("div", { class: "adn-ai" }, el("b", {}, t("Checar em seguida: ", "Check next: ")), c.next_check) : null,
            c.docs_read?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Documentos lidos", "Filings read")),
              el("ul", { class: "arg-evl" }, ...c.docs_read.map((x) => {
                const url = safeUrl(x.url);
                return el("li", {}, el("span", { class: `badge ${x.ok ? "manual" : "stale"}` }, x.ok ? t("lido", "read") : t("não lido", "unread")), " ",
                  el("small", { class: "m" }, `${x.date ? date(x.date) : ""} `), url ? el("a", { href: url, target: "_blank", rel: "noopener" }, x.title) : x.title,
                  el("small", { class: "m" }, x.ok ? ` · ${num((x.chars ?? 0) / 1000, 1)}k ${t("caracteres, trecho enviado", "characters, excerpt sent")}` : ` · ${x.why ?? ""}`));
              }))) : null,
            el("details", { class: "arg-ev" }, el("summary", {}, t(`Evidências enviadas (${c.evidence.length})`, `Evidence sent (${c.evidence.length})`)),
              el("ul", { class: "arg-evl" }, ...c.evidence.map((e) => {
                const url = safeUrl(e.url);
                return el("li", {}, el("span", { class: "arg-cite" }, e.id), " ", el("small", { class: "m" }, `${e.kind}${e.date ? ` · ${date(e.date)}` : ""} `),
                  url ? el("a", { href: url, target: "_blank", rel: "noopener" }, e.text) : e.text);
              }))),
            el("div", { class: "adn-note" }, t("Gerado por IA a partir de trechos dos documentos lidos, títulos e manchetes; confira as fontes. Não é recomendação.",
                                               "AI-generated from excerpts of the filings read, titles and headlines; check the sources. Not a recommendation."))));
    };

    const paintDetail = () => {
      const r = st.d?.theses.find((x) => x.id === st.sel);
      if (!r) return fill(detail);
      const kv = (k: string, val: Node | string, cls = "") => el("div", { class: "kvt" }, el("span", {}, k), el("span", { class: cls }, val));
      fill(detail,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, r.ticker), el("span", {}, r.side === "long" ? t("comprado", "long") : t("vendido", "short")), el("span", { class: "adn-fill" }),
            el("button", { type: "button", class: "btn sm ghost", onclick: () => open("TESE", [String(r.id)]) }, "TESE ›"),
            el("button", { type: "button", class: "btn sm ghost", onclick: () => open("ATHENA", [], r.ticker) }, "ATHENA ›"),
            el("button", { type: "button", class: "btn sm ghost", onclick: () => open("THEMIS", [], r.ticker) }, "THEMIS ›")),
          el("div", { class: "arg-t" }, r.title),
          r.inval_text ? el("div", { class: "adn-note" }, el("b", {}, t("Invalida se: ", "Invalid if: ")), r.inval_text) : null,
          r.signals.length ? el("ul", { class: "arg-siglist" }, ...r.signals.map((s) => el("li", {}, el("span", { class: `badge ${LV[s.level].badge}` }, t(...LV[s.level].name)), " ", tp(s))))
            : el("div", { class: "adn-note" }, t("Nenhum sinal: nada pede ação hoje.", "No signal: nothing asks for action today.")),
          el("div", { class: "arg-kv" },
            kv(t("Último", "Last"), r.last == null ? (r.price_error ?? "—") : `${num(r.last, 2)} · ${date(r.last_date)}`),
            kv(t("Desde a entrada", "Since entry"), sp(r.pnl) || "—", dir(r.pnl)),
            kv(t("Até o alvo", "To target"), r.target == null ? "—" : `${sp(r.to_target)} (${num(r.target, 2)})`),
            kv(t("Até a invalidação", "To invalidation"), r.inval_price == null ? "—" : `${sp(r.to_inval)} (${num(r.inval_price, 2)})`),
            kv(t("5 / 20 pregões", "5 / 20 sessions"), r.price ? `${sp(r.price.chg5) || "—"} / ${sp(r.price.chg20) || "—"}` : "—"),
            kv(t("Do topo de 52 sem.", "From 52-wk high"), sp(r.price?.off_high) || "—"),
            kv(t("Horizonte", "Horizon"), r.horizon ? `${date(r.horizon)} (${r.days_to_horizon}d)` : "—"),
            kv(t("Próximo catalisador", "Next catalyst"), r.next_catalyst ? `${date(r.next_catalyst.date)} · ${r.next_catalyst.text}` : "—"),
            kv(t("Notícias / documentos novos", "New news / filings"), r.evidence ? `${r.evidence.news_new} / ${r.evidence.filings_new} ${t("desde", "since")} ${date(r.evidence.since)}` : "—")),
          r.evidence?.errors.length ? el("div", { class: "adn-note warn" }, r.evidence.errors.join(" · ")) : null),
        checkBlock(r));
    };

    const runCheck = async (id: number) => {
      if (st.busy.has(id)) return;
      st.busy.add(id);
      delete st.err[id];
      paintDetail();
      try {
        const r = await post<any>("/api/argos/ai", { id, lang: settings.lang === "en" ? "en" : "pt" }, {}, { signal: sig, timeoutMs: 180_000 });
        const row = st.d?.theses.find((x) => x.id === id);
        if (r.disabled) st.err[id] = r.disabled;
        else if (row) row.check = r;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.err[id] = e instanceof Error ? e.message : String(e);
      } finally {
        st.busy.delete(id);
      }
      if (!sig.aborted) paint();
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Argos", ["vigia as suas teses e diz quais pedem atenção hoje", "watches your theses and says which need attention today"], familyNav("ARGOS", v)),
      el("div", { class: "arg-body" },
        kpis,
        el("div", { class: "arg-main" },
          el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Teses abertas", "Open theses")), el("span", {}, t("mais atenção primeiro", "most attention first")),
            el("span", { class: "adn-fill" }), refresh, el("button", { type: "button", class: "btn sm ghost", onclick: () => open("TESE") }, "TESE ›")), list),
          detail))));
    load();
  },
});
