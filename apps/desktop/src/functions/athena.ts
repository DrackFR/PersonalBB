// ATHENA — investment-committee debate (KRNS AI family), in a tab of its own. Worker debate.py (/api/debate): a
// numbered facts pack from the terminal's public routes, a bull and a bear opening, each side's rebuttal of the other,
// and a judge (verdict, confidence, strongest points, concessions, open questions, what would change the verdict).
// Every claim shows the facts it cites; claims without a valid citation are marked unsupported.
import "./addon.css";
import "./athena.css";
import { api, post, qs, type ApiError } from "../api";
import { register } from "../command";
import { dateTime, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

type Side = "bull" | "bear";
type PStatus = "queued" | "working" | "done" | "failed" | "skipped";
interface Fact { id: string; route: string; key: string; value: string; source?: string | null; date?: string | null }
interface Point { id: string; claim: string; facts: string[]; bad_facts: string[]; supported: boolean; target?: string | null; target_ok?: boolean; concede?: boolean }
interface Pass { id: string; side: Side | "judge"; title: string; status: PStatus; model?: string; cost?: number; ms?: number; error?: string; output?: any }
interface Debate {
  id: string; ticker: string; lang: string; question?: string | null; status: "running" | "done" | "partial" | "failed"; stage?: string;
  created: string; updated: string; cost: number; ceiling?: number; models?: { debaters: string; judge: string }; labels?: { debaters: string; judge: string };
  passes: Pass[]; note?: string; disclaimer?: { pt: string; en: string }; ai_note?: string;
  pack?: { ticker: string; built: string; truncated?: boolean; facts: Fact[]; routes: { route: string; ok: boolean; source?: string; asof?: string; error?: string; facts?: number; stale?: any }[] } | null;
}
interface Item { id: string; ticker: string; question?: string | null; status: string; created: string; cost?: number; verdict?: string | null; confidence?: number | null }

const lang = () => (settings.lang === "en" ? "en" : "pt");
const SIDE_NAME: Record<Side, [string, string]> = { bull: ["Otimista", "Bull"], bear: ["Pessimista", "Bear"] };
const VERDICT: Record<string, [string, string]> = { bull: ["Otimista", "Bull"], bear: ["Pessimista", "Bear"], balanced: ["Equilibrado", "Balanced"] };
const VCLASS: Record<string, string> = { bull: "ok", bear: "error", balanced: "info" };
const STATUS: Record<PStatus, [string, string]> = {
  queued: ["na fila", "queued"], working: ["em andamento", "working"], done: ["pronto", "done"], failed: ["falhou", "failed"], skipped: ["pulado", "skipped"],
};
const DOT: Record<PStatus, string> = { queued: "", working: "info", done: "ok", failed: "bad", skipped: "warn" };
const STATE: Record<string, [string, string]> = { running: ["em andamento", "running"], done: ["concluído", "done"], partial: ["parcial", "partial"], failed: ["falhou", "failed"] };
const stateName = (s: string) => (STATE[s] ? t(...STATE[s]) : s);
const usd = (v: number | null | undefined) => (v == null ? "—" : `US$ ${num(v, v < 0.1 ? 3 : 2)}`);
const sleep = (ms: number, sig: AbortSignal) => new Promise<void>((res, rej) => {
  const stop = () => { clearTimeout(h); rej(Object.assign(new Error("aborted"), { name: "AbortError" })); };
  const h = setTimeout(() => { sig.removeEventListener("abort", stop); res(); }, ms);
  sig.addEventListener("abort", stop, { once: true });
});

register({
  name: "ATHENA",
  title: ["Athena · debate de comitê de investimento", "Athena · investment-committee debate"],
  ownTab: true,
  usage: "ATHENA <ticker>",
  examples: ["ATHENA PETR4", "ATHENA WEGE3"],
  help: [
    "Athena (KRNS AI) — debate de comitê de investimento sobre um ativo. Monta um pacote de fatos numerados (F1, F2…) com as rotas públicas do terminal que o relatório de pesquisa lê (perfil, demonstrações, scores, proventos, múltiplos, DCF, estimativas, notícias, documentos, preço, risco, volatilidade, opções, aluguel, liquidez); nada pessoal (carteira, teses) é lido. Um otimista e um pessimista abrem seus casos sem ver o outro, cada um rebate os pontos do outro e um juiz dá o veredito (otimista, pessimista ou equilibrado) com confiança, os 3 pontos mais fortes de cada lado, concessões, perguntas que os fatos não respondem e o que mudaria o veredito em condições verificáveis. Cada afirmação cita fatos do pacote; sem citação válida ela é marcada “sem fonte” e o juiz a desconta. Usa a sua chave da Anthropic dentro do teto diário de IA e do teto por relatório. Análise gerada por IA, não recomendação.",
    "Athena (KRNS AI) — an investment-committee debate on one security. Builds a pack of numbered facts (F1, F2…) from the terminal's public routes the research report reads (profile, statements, scores, dividends, multiples, DCF, estimates, news, filings, price, risk, volatility, options, securities lending, liquidity); nothing personal (portfolio, theses) is read. A bull and a bear open their cases without seeing each other, each rebuts the other's points and a judge gives the verdict (bull, bear or balanced) with a confidence, the 3 strongest points per side, concessions, questions the facts cannot answer and what would change the verdict as checkable conditions. Every claim cites facts from the pack; without a valid citation it is marked “unsupported” and the judge discounts it. Uses your Anthropic key within the daily AI ceiling and the per-report ceiling. AI-generated analysis, not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Debate de comitê", "Committee debate"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const tk0 = (v.ctx.security ?? v.ctx.tails.find((x) => /^[A-Z0-9^][A-Z0-9.:^=_\-]{0,23}$/i.test(x)) ?? "").toUpperCase();
    const ticker = el("input", { class: "field", value: tk0, placeholder: t("ativo — ex.: PETR4", "security — e.g. PETR4"), "aria-label": t("Ativo", "Security"), spellcheck: "false", maxlength: "24" }) as HTMLInputElement;
    const question = el("input", { class: "field ath-q", placeholder: t("pergunta do comitê (opcional) — ex.: o dividendo é sustentável?", "committee question (optional) — e.g. is the dividend sustainable?"), "aria-label": t("Pergunta", "Question"), maxlength: "400" }) as HTMLInputElement;
    const btn = el("button", { type: "button", class: "btn primary", onclick: () => start() }, "✦ Debate") as HTMLButtonElement;
    const recent = el("div", { class: "chips ath-recent" });
    const msg = el("div");
    const out = el("div", { class: "adn-col" });
    let seq = 0;
    let shown: Debate | null = null;

    const loadRecent = async () => {
      try {
        const d = await api<{ items: Item[] }>(`/api/debate?${qs({ limit: 12 })}`, { signal: sig });
        fill(recent, d.items.length ? el("span", { class: "adn-lbl ath-inl" }, t("Recentes", "Recent")) : null,
          ...d.items.map((it) => el("button", { type: "button", class: `chip${shown?.id === it.id ? " on" : ""}`, title: `${it.question ?? ""} · ${dateTime(it.created)} · ${usd(it.cost)}`,
                                                onclick: () => open(it.id) },
            it.ticker, it.verdict ? el("span", { class: `ath-v ${it.verdict}` }, ` · ${t(...VERDICT[it.verdict])}${it.confidence != null ? ` ${it.confidence}` : ""}`)
                                  : el("span", { class: "ath-v" }, ` · ${stateName(it.status)}`))));
      } catch (e) { if ((e as any)?.name !== "AbortError") fill(recent); }
    };

    const open = async (id: string) => {
      const my = ++seq;
      btn.disabled = false;   // a poll this replaces no longer owns the button
      try {
        const d = await api<Debate>(`/api/debate/run/${id}`, { signal: sig });
        if (my !== seq) return;
        if (d.status === "running") return poll(id, my);
        show(d);
      } catch (e) { if (my === seq && (e as any)?.name !== "AbortError") fill(msg, el("div", { class: "err" }, String((e as Error).message ?? e))); }
    };

    const loadLast = async (tk: string) => {
      const my = ++seq;
      btn.disabled = false;
      fill(out, el("section", { class: "adn-card" }, skeleton()));
      try {
        const d = await api<{ ticker: string; debate: Debate | null }>(`/api/debate/${encodeURIComponent(tk)}`, { signal: sig });
        if (my !== seq) return;
        if (d.debate?.status === "running") return poll(d.debate.id, my);
        if (d.debate) show(d.debate);
        else fill(out, el("div", { class: "empty" }, t(`Nenhum debate sobre ${d.ticker} ainda. Clique em ✦ Debate.`, `No debate on ${d.ticker} yet. Click ✦ Debate.`)));
      } catch (e) {
        if (my === seq && (e as any)?.name !== "AbortError") fill(out, el("div", { class: "err" }, (e as Error).message));
      }
    };

    const start = async () => {
      const tk = ticker.value.trim().toUpperCase();
      if (!tk) { ticker.focus(); return; }
      const my = ++seq;
      btn.disabled = true;
      fill(msg);
      try {
        const r = await post<any>("/api/debate/run", { ticker: tk, lang: lang(), question: question.value.trim() || undefined }, {}, { signal: sig });
        if (my !== seq) return;
        if (r.disabled) { fill(msg, el("div", { class: "note warn" }, r.disabled)); return; }
        loadRecent();
        await poll(r.id, my);
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        const body = (e as ApiError & { body?: any }).body;
        if (body?.code === "debate_running" && body.id) {
          fill(msg, el("div", { class: "note" }, t("Um debate já está em andamento: mostrando-o.", "A debate is already running: showing it.")));
          await poll(body.id, my);
        } else fill(msg, el("div", { class: "err" }, (e as Error).message));
      } finally {
        if (my === seq) btn.disabled = false;
      }
    };

    const poll = async (id: string, my: number) => {
      btn.disabled = true;
      try {
        for (;;) {
          const d = await api<Debate>(`/api/debate/run/${id}`, { signal: sig });
          if (my !== seq) return;
          show(d);
          if (d.status !== "running") { loadRecent(); return; }
          await sleep(2000, sig);
          if (my !== seq) return;
        }
      } catch (e) {
        if (my === seq && (e as any)?.name !== "AbortError") fill(msg, el("div", { class: "err" }, (e as Error).message));
      } finally {
        if (my === seq) btn.disabled = false;
      }
    };

    const show = (d: Debate) => {
      shown = d;
      if (!ticker.value) ticker.value = d.ticker;
      const facts = new Map((d.pack?.facts ?? []).map((f) => [f.id, f]));
      const by = new Map(d.passes.map((p) => [p.id, p]));
      const judge = by.get("judge");
      const j = judge?.status === "done" ? judge.output : null;
      const running = d.status === "running";
      v.status({ source: t("Fatos públicos do terminal · Anthropic", "Terminal public facts · Anthropic"), ingested: d.updated,
                 badge: running ? "stale" : "fresh", badgeText: running ? t("em andamento", "running") : t("gerado por IA", "AI-generated") });

      const factTitle = (id: string) => {
        const f = facts.get(id);
        return f ? `${f.id} · ${f.key} = ${f.value}\n${f.route} · ${f.source ?? "—"} · ${f.date ?? "—"}` : id;
      };
      const factLine = (f: Fact) => el("div", { class: "ath-fx" }, el("b", {}, f.id), ` ${f.key} = ${f.value}`, el("span", { class: "m" }, ` · ${f.source ?? "—"} · ${f.date ?? "—"} · ${f.route}`));
      const chipsOf = (ids: string[], bad: string[], host: () => HTMLElement) => [
        ...ids.map((id) => el("button", { type: "button", class: "ath-f", title: factTitle(id), onclick: (ev: Event) => {
          ev.stopPropagation();
          const box = host();
          const cur = box.querySelector(`[data-f="${id}"]`);
          if (cur) { cur.remove(); return; }
          const f = facts.get(id);
          if (f) { const line = factLine(f); line.dataset.f = id; box.append(line); }
        } }, id)),
        ...bad.map((id) => el("span", { class: "ath-f bad", title: t("id fora do pacote de fatos", "id not in the facts pack") }, id)),
      ];
      const point = (p: Point) => {
        const fx = el("div", { class: "ath-fxs" });
        return el("div", { class: `ath-pt${p.supported ? "" : " uns"}` },
          el("div", { class: "ath-pl" },
            el("span", { class: "ath-id" }, p.id),
            p.target ? el("span", { class: `ath-tg${p.target_ok ? "" : " bad"}`, title: p.target_ok ? "" : t("ponto inexistente", "no such point") }, `→ ${p.target}`) : null,
            el("span", { class: "ath-claim" }, p.claim),
            p.concede ? el("span", { class: "badge warn" }, t("concede", "concedes")) : null,
            p.supported ? null : el("span", { class: "badge error" }, t("sem fonte", "unsupported")),
            ...chipsOf(p.facts, p.bad_facts, () => fx)),
          fx);
      };
      const sideCol = (side: Side) => {
        const op = by.get(`${side}_open`), rb = by.get(`${side}_rebut`);
        const o = op?.status === "done" ? op.output : null, r = rb?.status === "done" ? rb.output : null;
        const passState = (p: Pass | undefined) => (p && p.status !== "done" ? el("div", { class: p.status === "failed" ? "adn-err" : "adn-note" },
          p.status === "working" ? skeleton() : `${t(...STATUS[p.status])}${p.error ? ` — ${p.error}` : ""}`) : null);
        return el("section", { class: `adn-card ath-side ${side}` },
          el("div", { class: "adn-h" }, el("b", {}, t(...SIDE_NAME[side])), el("span", { class: "adn-fill" }),
            el("span", {}, op?.model ?? "")),
          o ? el("div", { class: "ath-thesis" }, o.thesis) : null,
          passState(op),
          ...(o?.points ?? []).map(point),
          o?.what_breaks ? el("div", { class: "adn-note" }, el("b", {}, t("O que quebraria o caso: ", "What would break the case: ")), o.what_breaks) : null,
          el("div", { class: "adn-sub" }, t(`Réplica ao ${side === "bull" ? "pessimista" : "otimista"}`, `Rebuttal of the ${OTHER(side)}`)),
          passState(rb),
          ...(r?.points ?? []).map(point),
          r?.summary ? el("div", { class: "adn-note" }, r.summary) : null);
      };

      const progress = el("div", { class: "chips ath-prog" },
        el("span", { class: "ath-step" }, el("i", { class: `dot ${d.pack ? "ok" : running ? "info" : "bad"}` }), t("Fatos", "Facts"),
          d.pack ? el("span", { class: "m" }, ` ${d.pack.facts.length}`) : null),
        ...d.passes.map((p) => el("span", { class: "ath-step", title: p.error ?? "" }, el("i", { class: `dot ${DOT[p.status]}` }), p.title,
          p.status === "done" && p.cost != null ? el("span", { class: "m" }, ` ${usd(p.cost)}`) : p.status !== "done" ? el("span", { class: "m" }, ` ${t(...STATUS[p.status])}`) : null)));

      const strip = el("div", { class: "adn-kpis" },
        kpi(t("Veredito", "Verdict"), j ? el("span", { class: `badge ${VCLASS[j.verdict]}` }, t(...VERDICT[j.verdict])) : el("span", { class: "m" }, running ? "…" : "—"),
          d.question ? `${t("Pergunta", "Question")}: ${d.question}` : ""),
        kpi(t("Confiança", "Confidence"), j?.confidence != null ? `${j.confidence}/100` : "—"),
        kpi(t("Modelos", "Models"), d.labels?.debaters ?? "—", `${t("juiz", "judge")}: ${judge?.model ?? d.labels?.judge ?? "—"}`),
        kpi(t("Custo", "Cost"), usd(d.cost), d.ceiling ? `${t("teto", "ceiling")} ${usd(d.ceiling)}` : ""),
        kpi(t("Data", "Date"), dateTime(d.updated), `${d.ticker} · ${stateName(d.status)}`));

      const judgeCard = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Juiz", "Judge")), el("span", { class: "adn-fill" }), el("span", {}, judge?.model ?? "")),
        !j ? el("div", { class: judge?.status === "failed" ? "adn-err" : "adn-note" },
          judge?.status === "working" ? skeleton() : `${t(...STATUS[judge?.status ?? "queued"])}${judge?.error ? ` — ${judge.error}` : ""}`) : null,
        j ? el("div", { class: "ath-thesis" }, j.rationale) : null,
        j ? el("div", { class: "ath-cols" }, ...(["bull", "bear"] as Side[]).map((s) => el("div", {},
          el("div", { class: "adn-sub" }, t(`Pontos mais fortes — ${SIDE_NAME[s][0]}`, `Strongest points — ${SIDE_NAME[s][1]}`)),
          ...(j.strongest?.[s] ?? []).map((x: any) => el("div", { class: "ath-pt" }, el("div", { class: "ath-pl" },
            el("span", { class: `ath-id${x.known ? "" : " bad"}` }, x.ref), el("span", { class: "ath-claim" }, x.claim || "—"),
            x.supported ? null : el("span", { class: "badge error" }, t("sem fonte", "unsupported"))),
            el("div", { class: "adn-note ath-why" }, x.why)))))) : null,
        j?.conceded?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Concessões", "Conceded")),
          el("ul", { class: "ath-list" }, ...j.conceded.map((c: any) => el("li", {}, el("span", { class: `ath-v ${c.side}` }, t(...SIDE_NAME[c.side as Side])), " ",
            el("span", { class: `ath-id${c.known ? "" : " bad"}` }, c.ref), ` ${c.point}`)))) : null,
        j?.open_questions?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("Perguntas em aberto", "Open questions")),
          el("ul", { class: "ath-list" }, ...j.open_questions.map((q: string) => el("li", {}, q)))) : null,
        j?.would_change?.length ? el("div", {}, el("div", { class: "adn-sub" }, t("O que mudaria o veredito", "What would change the verdict")),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid" },
            el("thead", {}, el("tr", {}, ...[t("Condição", "Condition"), t("Como verificar", "How to check"), t("Favorece", "Favours"), t("Fatos", "Facts")].map((x) => el("th", {}, x)))),
            el("tbody", {}, ...j.would_change.map((w: any) => {
              const fx = el("div", { class: "ath-fxs" });
              return el("tr", {}, el("td", { class: "ath-wrap" }, w.condition), el("td", { class: "ath-wrap" }, w.check, fx),
                el("td", {}, w.favours ? el("span", { class: `ath-v ${w.favours}` }, t(...SIDE_NAME[w.favours as Side])) : "—"),
                el("td", { class: "ath-wrap" }, ...chipsOf(w.facts ?? [], w.bad_facts ?? [], () => fx)));
            }))))) : null);

      const pack = d.pack;
      const packCard = pack ? el("details", { class: "adn-card ath-pack" },
        el("summary", { class: "adn-h" }, el("b", {}, t("Pacote de fatos", "Facts pack")), el("span", { class: "adn-fill" }),
          el("span", {}, `${pack.facts.length} ${t("fatos", "facts")} · ${pack.routes.filter((r) => r.ok).length}/${pack.routes.length} ${t("rotas", "routes")}${pack.truncated ? ` · ${t("cortado", "truncated")}` : ""}`)),
        el("div", { class: "adn-scroll ath-packbox" }, el("table", { class: "grid" },
          el("thead", {}, el("tr", {}, ...["Id", t("Fato", "Fact"), t("Fonte", "Source"), t("Data", "Date")].map((x) => el("th", {}, x)))),
          el("tbody", {}, ...pack.facts.map((f) => el("tr", { id: `ath-${d.id}-${f.id}` }, el("td", {}, f.id),
            el("td", { class: "ath-wrap", title: f.route }, `${f.key} = ${f.value}`), el("td", { class: "lbl", title: f.route }, f.source ?? "—"), el("td", { class: "lbl" }, f.date ?? "—")))))),
        pack.routes.some((r) => !r.ok) ? el("div", { class: "adn-note" }, el("b", {}, t("Indisponíveis: ", "Unavailable: ")),
          pack.routes.filter((r) => !r.ok).map((r) => `${r.route} (${r.error ?? "—"})`).join(" · ")) : null) : null;

      fill(out,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, `${d.ticker}`), el("span", {}, t("debate", "debate")), el("span", { class: "adn-fill" }), progress),
          strip,
          d.note ? el("div", { class: d.status === "failed" ? "err" : "note warn" }, d.note) : null,
          running && d.stage === "facts" ? el("div", { class: "adn-note" }, t("Lendo os dados públicos do ativo…", "Reading the security's public data…"), skeleton()) : null),
        el("div", { class: "ath-cols" }, sideCol("bull"), sideCol("bear")),
        judgeCard,
        packCard,
        el("div", { class: "note" }, d.disclaimer ? t(d.disclaimer.pt, d.disclaimer.en) : t("Análise gerada por IA, não recomendação.", "AI-generated analysis, not a recommendation."),
          d.ai_note ? ` ${d.ai_note}` : ""));
    };
    const kpi = (label: string, val: Node | string, sub = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", {}, val), sub ? el("small", {}, sub) : null);

    ticker.addEventListener("keydown", (e) => { if (e.key === "Enter") { const tk = ticker.value.trim(); if (tk) loadLast(tk.toUpperCase()); } });
    question.addEventListener("keydown", (e) => { if (e.key === "Enter") start(); });

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Athena", ["debate de comitê de investimento", "investment-committee debate"], familyNav("ATHENA", v)),
      el("div", { class: "ath-body" },
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Comitê", "Committee"))),
          el("div", { class: "ath-ctl" }, ticker, question, btn,
            el("span", { class: "adn-note ath-cost" }, t("usa a sua chave da Anthropic, dentro do teto diário", "uses your Anthropic key, within the daily ceiling"))),
          recent, msg),
        out)));
    loadRecent();
    if (tk0) loadLast(tk0);
    else fill(out, el("div", { class: "empty" }, t("Digite um ativo e clique em ✦ Debate.", "Type a security and click ✦ Debate.")));
  },
});

function OTHER(side: Side): string { return side === "bull" ? "bear" : "bull"; }
