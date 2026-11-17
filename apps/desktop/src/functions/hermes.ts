// HERMES — the KRNS brief delivered to the inbox (KRNS AI family). Worker hermes.py: GET /api/hermes (settings, status,
// today's delivery, the last 14), POST /api/hermes/settings, POST /api/hermes/run (deliver now, on a click). Opt-in,
// off by default: once a day after the chosen hour the worker files one inbox item (WATCH) with the headline, the
// points and a link that opens KRNS. Content: the digest (default, no AI — what moved in the KRNS signal strip since
// the previous delivery, in plain sentences from the numbers) or the KRNS AI brief (krnsx.h_brief; a scheduled one
// obeys the background AI switch and allowance of WATCH, a click is interactive).
import "./addon.css";
import "./hermes.css";
import { api, post } from "../api";
import { register } from "../command";
import { date, dateTime, num, t } from "../format";
import { settings as appSettings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

type Content = "digest" | "ai";
interface Settings { enabled: boolean; hour: number; lang: "pt" | "en"; content: Content }
interface Point { signal: string | null; text: string | null; direction: "up" | "down" | "neutral" | null }
interface Brief { id: number; day: string; lang: string; content: Content; trigger: "schedule" | "manual"; ts: string; headline: string; since: string | null;
                  inbox_id: string | null; cost: number | null; model: string | null; points: Point[]; watch: string[] }
interface State { day: string; attempts?: number; last_at?: string; status?: "delivered" | "skipped" | "failed"; note?: string | null; trigger?: string }
interface Payload {
  settings: Settings; today: Brief | null; history: Brief[]; day: string; inbox_kind: string;
  status: { state: State | null; next_at: string | null; ai: string | null; background: string | null; auto_off: string | null; busy: boolean;
            allowance: { cap_usd: number; spent_today: number; reserved_now: number } | null };
}
interface RunResult { status: "delivered" | "skipped" | "failed"; note?: string | null; brief?: Brief }

const HOURS = Array.from({ length: 24 }, (_, h) => h);
const ARROW: Record<string, string> = { up: "▲", down: "▼", neutral: "•" };
const STATUS: Record<string, { cls: string; name: [string, string] }> = {
  delivered: { cls: "fresh", name: ["entregue", "delivered"] }, skipped: { cls: "manual", name: ["não entregue", "not delivered"] },
  failed: { cls: "error", name: ["falhou", "failed"] },
};
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

register({
  name: "HERMES",
  title: ["Hermes · resumo diário", "Hermes · daily brief"],
  ownTab: true,
  usage: "HERMES",
  examples: ["HERMES"],
  help: [
    "Hermes (KRNS AI) — entrega o resumo do KRNS na caixa de entrada (WATCH), uma vez por dia, depois da hora escolhida. Desligado por padrão. Conteúdo padrão, sem IA e sem custo: o que mudou na faixa de sinais do KRNS (tom do Fed, BCE e Copom, escalas em portos, travessias em gargalos marítimos, payroll, indústria e Treasury 2 anos dos EUA, WTI, países em fase de alta do ciclo) desde a entrega anterior, em frases a partir dos números; um sinal só conta como movido fora de uma faixa de ruído por unidade (tom 0,05; Treasury 5 bp; escalas 3%; travessias 5%; WTI 1%; payroll 20 mil; indústria 0,1 p.p.; ciclo 1 país). Opcional: o resumo por IA do KRNS (Claude Haiku, sua chave). Agendado, ele segue a regra da IA em segundo plano de WATCH (consentimento, chave liga/desliga e limite diário); fechada, nada é gerado nem entregue e o status diz por quê. “Entregar agora” é um clique (teto diário normal). O item da caixa de entrada abre o KRNS. Guarda as 14 últimas entregas. Só roda com o PersonalBB aberto.",
    "Hermes (KRNS AI) — delivers the KRNS brief to the inbox (WATCH), once a day, after the hour you pick. Off by default. Default content, no AI and no cost: what changed in the KRNS signal strip (Fed, ECB and Copom tone, port calls, chokepoint transits, US payrolls, industry and 2-year Treasury, WTI, countries in an improving cycle phase) since the previous delivery, in sentences from the numbers; a signal only counts as moved outside a noise band per unit (tone 0.05; Treasury 5 bp; port calls 3%; transits 5%; WTI 1%; payrolls 20k; industry 0.1 pp; cycle 1 country). Optional: the KRNS AI brief (Claude Haiku, your key). Scheduled, it follows WATCH's background AI rule (consent, on/off switch and daily allowance); closed, nothing is generated or delivered and the status says why. “Deliver now” is a click (normal daily ceiling). The inbox item opens KRNS. Keeps the last 14 deliveries. Runs only while PersonalBB is open.",
  ],
  async render(v: View) {
    v.subtitle(t("Resumo diário", "Daily brief"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const st = { d: null as Payload | null, sel: null as number | null, busy: false, saving: false, msg: "" as string, msgCls: "" };
    const kpis = el("div", { class: "adn-kpis hrm-kpis" });
    const left = el("div", { class: "adn-col" });
    const right = el("div", { class: "adn-col" });
    const open = (fn: string) => v.newTab?.({ fn, tails: [] });
    let seq = 0;

    const load = async () => {
      const my = ++seq;
      if (!st.d) fill(right, skeleton());
      try {
        const d = await api<Payload>("/api/hermes", { signal: sig });
        if (my !== seq || sig.aborted) return;
        apply(d);
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(right, el("div", { class: "adn-err" }, e instanceof Error ? e.message : String(e)));
      }
    };
    const apply = (d: Payload) => {
      st.d = d;
      if (st.sel != null && !d.history.some((b) => b.id === st.sel)) st.sel = null;
      paint();
      v.status({ source: t("Faixa de sinais do KRNS", "KRNS signal strip"), ingested: d.today?.ts ?? null, badge: d.settings.enabled ? "fresh" : "manual",
                 badgeText: d.settings.enabled ? t("ligado", "on") : t("desligado", "off") });
    };

    const save = async (patch: Partial<Settings>) => {
      if (st.saving) return;
      st.saving = true;
      const my = ++seq;
      try {
        const d = await post<Payload>("/api/hermes/settings", patch, {}, { signal: sig });
        if (my !== seq || sig.aborted) return;
        st.msg = "";
        apply(d);
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.msg = e instanceof Error ? e.message : String(e);
        st.msgCls = "adn-err";
        paint();
      } finally {
        st.saving = false;
      }
    };

    const run = async () => {
      if (st.busy) return;
      st.busy = true;
      st.msg = "";
      paint();
      const my = ++seq;
      try {
        const d = await post<Payload & { result: RunResult }>("/api/hermes/run", { lang: appSettings.lang === "en" ? "en" : "pt" }, {}, { signal: sig, timeoutMs: 240_000 });
        if (my !== seq || sig.aborted) return;
        const r = d.result;
        st.msg = r.status === "delivered" ? t("Entregue na caixa de entrada (WATCH).", "Delivered to the inbox (WATCH).") : (r.note ?? t(...STATUS[r.status].name));
        st.msgCls = r.status === "delivered" ? "adn-note" : "adn-err";
        st.sel = r.brief?.id ?? null;
        st.busy = false;
        apply(d);
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.msg = e instanceof Error ? e.message : String(e);
        st.msgCls = "adn-err";
      } finally {
        st.busy = false;
      }
      if (!sig.aborted) paint();
    };

    const kpi = (label: string, val: string, sub = "", cls = "") =>
      el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);

    const settingsCard = (d: Payload) => {
      const s = d.settings;
      const seg = <K extends keyof Settings>(k: K, opts: [Settings[K], string][], label: string) =>
        el("div", { class: "seg sm", role: "group", "aria-label": label },
          ...opts.map(([val, name]) => el("button", { type: "button", "aria-pressed": String(s[k] === val), disabled: st.saving,
            onclick: () => { if (s[k] !== val) void save({ [k]: val } as Partial<Settings>); } }, name)));
      const hour = el("select", { class: "field sm", "aria-label": t("Hora", "Hour"), disabled: st.saving,
        onchange: () => void save({ hour: Number(hour.value) }) }, ...HOURS.map((h) => el("option", { value: String(h), selected: h === s.hour }, hh(h)))) as HTMLSelectElement;
      const row = (label: string, ctl: Node) => el("div", { class: "hrm-set" }, el("span", { class: "adn-lbl" }, label), ctl);
      const aiWhy = s.content === "ai" ? (d.status.ai ?? d.status.background) : null;
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Entrega", "Delivery")), el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn sm ghost", onclick: () => open("WATCH") }, "WATCH ›")),
        row(t("Entrega diária", "Daily delivery"), seg("enabled", [[false, t("Desligada", "Off")], [true, t("Ligada", "On")]], t("Entrega diária", "Daily delivery"))),
        row(t("Depois das", "After"), hour),
        row(t("Idioma", "Language"), seg("lang", [["pt", "Português"], ["en", "English"]], t("Idioma", "Language"))),
        row(t("Conteúdo", "Content"), seg("content", [["digest", t("Resumo dos números", "Number digest")], ["ai", t("✦ Resumo por IA", "✦ AI brief")]], t("Conteúdo", "Content"))),
        s.content === "digest"
          ? el("div", { class: "adn-note" }, t("Sem IA e sem custo: frases a partir dos números da faixa de sinais.", "No AI and no cost: sentences from the numbers of the signal strip."))
          : el("div", { class: "adn-note" }, t("Resumo por IA do KRNS (Claude Haiku, sua chave). Agendado, usa a IA em segundo plano de WATCH e o limite diário dela; ",
                                               "The KRNS AI brief (Claude Haiku, your key). Scheduled, it uses WATCH's background AI and its daily allowance; "),
              d.status.allowance ? `US$ ${num(d.status.allowance.spent_today, 3)} / ${num(d.status.allowance.cap_usd, 2)} ${t("hoje", "today")}.` : ""),
        aiWhy ? el("div", { class: "adn-note warn hrm-why" }, el("b", {}, t("Agendado não roda agora: ", "Scheduled will not run now: ")), aiWhy) : null,
        el("div", { class: "adn-row" },
          el("button", { type: "button", class: `btn sm${s.content === "ai" ? " ai" : ""}`, disabled: st.busy || d.status.busy, onclick: () => void run() },
            st.busy ? t("Entregando…", "Delivering…") : t("Entregar agora", "Deliver now")),
          el("span", { class: "adn-fill" }),
          el("small", { class: "m" }, s.enabled ? `${t("próxima", "next")}: ${d.status.next_at ? dateTime(d.status.next_at) : "—"}` : t("entrega diária desligada", "daily delivery off"))),
        st.busy ? skeleton() : null,
        st.msg ? el("div", { class: st.msgCls }, st.msg) : null);
    };

    const methodCard = () => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Método", "Method"))),
      el("ul", { class: "adn-caveats" },
        el("li", {}, t("Compara a faixa de sinais do KRNS de hoje com a da entrega anterior (não necessariamente ontem), sinal a sinal.",
                       "Compares today's KRNS signal strip with the one of the previous delivery (not necessarily yesterday), signal by signal.")),
        el("li", {}, t("Mudou = fora da faixa de ruído da unidade: tom 0,05; Treasury 5 bp; indústria 0,1 p.p.; payroll 20 mil; escalas 3%; travessias 5%; WTI 1%; ciclo 1 país. Mudança de postura do banco central vem primeiro.",
                       "Moved = outside the unit's noise band: tone 0.05; Treasury 5 bp; industry 0.1 pp; payrolls 20k; port calls 3%; transits 5%; WTI 1%; cycle 1 country. A central bank's stance change comes first.")),
        el("li", {}, t("Escalas e travessias são médias de 7 dias com cerca de uma semana de atraso; payroll e indústria são mensais: “sem mudança” é o normal entre dias.",
                       "Port calls and transits are 7-day means about a week behind; payrolls and industry are monthly: “no change” is normal between days.")),
        el("li", {}, t("▲ ▼ no resumo dos números = direção do número; no resumo por IA = leitura para ativos de risco.",
                       "▲ ▼ in the number digest = direction of the number; in the AI brief = reading for risk assets.")),
        el("li", {}, t("Sem dado = dito como tal, nunca zero. Só roda com o PersonalBB aberto. Não é recomendação.",
                       "Missing data is said as such, never zero. Runs only while PersonalBB is open. Not a recommendation."))));

    const briefCard = (b: Brief | null, title: string) => {
      if (!b) return el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, title)),
        el("div", { class: "empty" }, t("Nada entregue hoje ainda.", "Nothing delivered today yet.")));
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, title), el("span", {}, date(b.day)), el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn sm ghost", onclick: () => open("KRNS") }, "KRNS ›")),
        el("div", { class: "hrm-meta" },
          el("span", { class: `badge ${b.content === "ai" ? "info" : "manual"}` }, b.content === "ai" ? t("✦ IA", "✦ AI") : t("números", "numbers")),
          el("small", { class: "m" }, [dateTime(b.ts), b.trigger === "schedule" ? t("agendado", "scheduled") : t("clique", "click"),
            b.since ? `${t("vs", "vs")} ${date(b.since)}` : t("primeira entrega", "first delivery"), b.model ?? "",
            b.cost != null ? `US$ ${num(b.cost, 4)}` : ""].filter(Boolean).join(" · "))),
        el("p", { class: "hrm-head" }, b.headline),
        b.points.length ? el("ul", { class: "hrm-pts" }, ...b.points.map((p) => el("li", {},
          el("span", { class: `hrm-dir ${p.direction === "up" ? "up" : p.direction === "down" ? "down" : "m"}`, "aria-hidden": "true" }, ARROW[p.direction ?? "neutral"] ?? "•"),
          el("span", {}, p.signal && p.text && !p.text.startsWith(p.signal) ? el("b", {}, `${p.signal}: `) : null, p.text ?? ""))))
          : el("div", { class: "adn-note" }, t("sem pontos", "no points")),
        b.watch.length ? el("div", { class: "adn-ai" }, el("b", {}, t("A observar: ", "Watch: ")), b.watch.join(" · ")) : null,
        b.content === "ai" ? el("div", { class: "adn-note" }, t("Gerado por IA a partir da faixa de sinais, leituras de bancos centrais e manchetes; confira no KRNS.",
                                                                 "AI-generated from the signal strip, central-bank readings and headlines; check in KRNS.")) : null);
    };

    const historyCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Histórico", "History")), el("span", {}, t(`últimas ${d.history.length}`, `last ${d.history.length}`))),
      d.history.length ? el("div", { class: "adn-scroll" }, el("table", { class: "grid fit hrm-tbl" },
        el("thead", {}, el("tr", {}, ...[t("Dia", "Day"), "", t("Manchete", "Headline"), t("Via", "Via")].map((x) => el("th", {}, x)))),
        el("tbody", {}, ...d.history.map((b) => {
          const pick = () => { st.sel = st.sel === b.id ? null : b.id; paint(); };
          return el("tr", { class: `pick${b.id === st.sel ? " sel" : ""}`, tabindex: "0", onclick: pick,
            onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } } },
            el("td", {}, date(b.day)),
            el("td", {}, el("span", { class: `badge ${b.content === "ai" ? "info" : "manual"}` }, b.content === "ai" ? "IA" : "#"), el("small", { class: "m" }, ` ${b.lang}`)),
            el("td", { class: "hrm-h", title: b.headline }, b.headline),
            el("td", { class: "m" }, b.trigger === "schedule" ? t("agenda", "sched.") : t("clique", "click")));
        }))))
        : el("div", { class: "adn-note" }, t("Nenhuma entrega ainda.", "No delivery yet.")));

    const paint = () => {
      const d = st.d;
      if (!d) return;
      const s = d.settings;
      const last = d.status.state;
      fill(kpis,
        kpi(t("Entrega diária", "Daily delivery"), s.enabled ? t("ligada", "on") : t("desligada", "off"), s.enabled ? `${t("depois das", "after")} ${hh(s.hour)}` : t("opt-in", "opt-in"), s.enabled ? "up" : "m"),
        kpi(t("Conteúdo", "Content"), s.content === "ai" ? t("✦ IA", "✦ AI") : t("números", "numbers"), s.content === "ai" ? (d.status.ai ? t("sem chave/consentimento", "no key/consent") : "Claude Haiku") : t("sem custo", "no cost")),
        kpi(t("Hoje", "Today"), d.today ? t("entregue", "delivered") : last?.status ? t(...STATUS[last.status].name) : "—",
          d.today ? dateTime(d.today.ts) : last?.note ? last.note.slice(0, 80) : date(d.day), d.today ? "up" : last?.status === "failed" ? "down" : ""),
        kpi(t("Próxima", "Next"), d.status.next_at ? dateTime(d.status.next_at) : "—", s.enabled ? s.lang.toUpperCase() : t("desligada", "off")));
      const sel = st.sel != null ? d.history.find((b) => b.id === st.sel) ?? null : null;
      fill(left, settingsCard(d), methodCard());
      fill(right, briefCard(sel ?? d.today, sel ? t("Entrega escolhida", "Selected delivery") : t("Hoje", "Today")), historyCard(d));
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Hermes", ["o resumo do KRNS na caixa de entrada, uma vez por dia", "the KRNS brief in your inbox, once a day"], familyNav("HERMES", v)),
      el("div", { class: "hrm-body" }, kpis, el("div", { class: "hrm-main" }, left, right))));
    void load();
    const timer = setInterval(() => { if (!st.busy && !st.saving && document.visibilityState === "visible") void load(); }, 120_000);
    v.onDispose(() => clearInterval(timer));
  },
});
