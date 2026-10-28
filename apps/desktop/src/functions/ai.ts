// AI in the terminal (Claude, through the worker — the key never reaches this page):
//  * ASK — research assistant that answers from the terminal's own data, citing source and date, and suggests
//    screens to open (the ASKB pattern);
//  * helpers used by other screens: document summary / questions with page links (DOCS viewer), news brief
//    (NEWS) and plain-language → SQL (QL).
import { API_BASE, api, post } from "../api";
import { looksLikeTicker, register, registry } from "../command";
import { dateTime, num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, showError, toast } from "../ui";

function ensureStyle() {
  if (document.getElementById("ai-style")) return;
  document.head.append(el("style", { id: "ai-style" },
    ".ai-wrap { display: flex; flex-direction: column; height: 100%; min-height: 0; }" +
    ".ai-log { flex: 1; overflow: auto; padding: 6px 10px; min-height: 0; }" +
    ".ai-msg { margin: 8px 0; line-height: 1.45; font-size: 12.5px; }" +
    ".ai-user { color: var(--accent); border-left: 2px solid var(--accent); padding-left: 8px; white-space: pre-wrap; }" +
    ".ai-bot { color: var(--text-primary); }" +
    ".ai-bot p { margin: 4px 0; } .ai-bot ul, .ai-bot ol { margin: 4px 0 4px 18px; padding: 0; }" +
    ".ai-h { color: var(--label); font-weight: 600; margin: 8px 0 2px; }" +
    ".ai-bot code { background: var(--bg-raised); padding: 0 3px; }" +
    "table.ai-tbl { border-collapse: collapse; margin: 4px 0; font-size: 12px; } table.ai-tbl td, table.ai-tbl th { border: 1px solid var(--border); padding: 2px 6px; }" +
    "table.ai-tbl th { color: var(--label); text-align: left; } table.ai-tbl td.n { text-align: right; font-variant-numeric: tabular-nums; }" +
    ".ai-progress { color: var(--text-muted); font-style: italic; font-size: 11.5px; margin: 2px 0; }" +
    ".ai-tools { display: flex; flex-wrap: wrap; gap: 4px; margin: 3px 0; }" +
    ".ai-tool { font-size: 10.5px; color: var(--text-muted); border: 1px solid var(--border); padding: 0 5px; border-radius: 2px; max-width: 360px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }" +
    ".ai-tool.ok::before { content: '✓ '; color: var(--up); } .ai-tool.err::before { content: '✕ '; color: var(--down); } .ai-tool.run::before { content: '… '; }" +
    ".ai-sug { display: flex; flex-wrap: wrap; gap: 4px; margin: 4px 0; }" +
    ".ai-meta { color: var(--text-muted); font-size: 10.5px; margin-top: 2px; }" +
    ".ai-cite { color: var(--accent); cursor: pointer; font-size: 10.5px; border: 1px solid var(--border); padding: 0 3px; margin: 0 1px; border-radius: 2px; }" +
    ".ai-cite:hover { background: var(--bg-raised); }" +
    ".ai-input { display: flex; gap: 6px; padding: 6px; border-top: 1px solid var(--border); align-items: flex-end; }" +
    ".ai-input textarea { flex: 1; min-height: 34px; max-height: 140px; resize: vertical; background: var(--bg-input, #111); color: var(--text-primary); border: 1px solid var(--border); font: inherit; padding: 4px 6px; }" +
    ".ai-presets { display: flex; flex-wrap: wrap; gap: 4px; padding: 4px 8px; border-bottom: 1px solid var(--border); }" +
    ".ai-note { color: var(--text-muted); font-size: 10.5px; padding: 0 8px 4px; }" +
    ".ai-overlay { position: absolute; inset: 0; background: var(--bg-panel); z-index: 20; display: flex; flex-direction: column; }" +
    ".ai-overlay-h { display: flex; gap: 8px; align-items: center; padding: 4px 8px; border-bottom: 1px solid var(--border); }" +
    ".ai-overlay-b { flex: 1; overflow: auto; padding: 8px 12px; }" +
    ".ai-form label { display: flex; gap: 8px; align-items: center; margin: 6px 0; } .ai-form label > span { min-width: 210px; color: var(--label); }" +
    ".ai-side { width: 42%; min-width: 260px; border-left: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; }"));
}

// ------------------------------------------------------------------ markdown (safe: DOM nodes only, no innerHTML)

export interface MdOpts {
  onPage?: (page: number) => void;
  cites?: { n: number; page?: number | null; cited_text?: string }[];
  items?: { n: number; url?: string; title?: string; source?: string }[];
}

function inline(s: string, o: MdOpts): (string | Node)[] {
  const out: (string | Node)[] = [];
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`|\[p\. ?(\d+)(?:–(\d+))?\]|\[§(\d+)\]|\[(\d+)\]|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|\*([^*\s][^*]*)\*)/g;
  let last = 0;
  for (let m: RegExpExecArray | null; (m = re.exec(s)); ) {
    if (m.index > last) out.push(s.slice(last, m.index));
    if (m[2]) out.push(el("b", {}, m[2]));
    else if (m[3]) out.push(el("code", {}, m[3]));
    else if (m[4]) {
      const p = Number(m[4]);
      out.push(el("span", { class: "ai-cite", title: t("ir para a página", "go to page"), onclick: () => o.onPage?.(p) }, `p. ${m[4]}${m[5] ? `–${m[5]}` : ""}`));
    } else if (m[6]) {
      const c = o.cites?.find((x) => x.n === Number(m[6]));
      out.push(el("span", { class: "ai-cite", title: c?.cited_text ?? "" }, `§${m[6]}`));
    } else if (m[7]) {
      const it = o.items?.find((x) => x.n === Number(m[7]));
      out.push(it?.url ? el("a", { class: "ai-cite", href: it.url, target: "_blank", rel: "noopener noreferrer", title: `${it.source ?? ""} · ${it.title ?? ""}` }, m[7])
                       : `[${m[7]}]`);
    } else if (m[8] && m[9]) out.push(el("a", { href: m[9], target: "_blank", rel: "noopener noreferrer" }, m[8]));
    else if (m[10]) out.push(el("i", {}, m[10]));
    last = m.index + m[0].length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

export function md(text: string, o: MdOpts = {}): HTMLElement {
  const root = el("div", { class: "ai-bot" });
  const lines = text.replace(/\r/g, "").split("\n");
  let para: string[] = [];
  let list: HTMLElement | null = null;
  const flush = () => {
    if (para.length) root.append(el("p", {}, ...para.flatMap((l, i) => [...(i ? [el("br")] : []), ...inline(l, o)])));
    para = [];
  };
  const cells = (l: string) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (!l.trim()) { flush(); list = null; continue; }
    const h = /^(#{1,4})\s+(.*)$/.exec(l);
    if (h) { flush(); list = null; root.append(el("div", { class: "ai-h" }, ...inline(h[2], o))); continue; }
    if (/^\s*\|/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      flush(); list = null;
      const head = cells(l);
      const body: string[][] = [];
      i += 2;
      for (; i < lines.length && /^\s*\|/.test(lines[i]); i++) body.push(cells(lines[i]));
      i--;
      const isNum = (c: string) => /^[-+]?[\d.,]+\s*(%|p\.p\.|bp|x)?$/.test(c.replace(/^R\$\s*|^US\$\s*/, ""));
      root.append(el("table", { class: "ai-tbl" },
        el("thead", {}, el("tr", {}, ...head.map((c) => el("th", {}, ...inline(c, o))))),
        el("tbody", {}, ...body.map((r) => el("tr", {}, ...r.map((c) => el("td", { class: isNum(c) ? "n" : "" }, ...inline(c, o))))))));
      continue;
    }
    const li = /^\s*([-*•]|\d+[.)])\s+(.*)$/.exec(l);
    if (li) {
      flush();
      const ordered = /\d/.test(li[1]);
      if (!list || (list.tagName === "OL") !== ordered) { list = el(ordered ? "ol" : "ul"); root.append(list); }
      list.append(el("li", {}, ...inline(li[2], o)));
      continue;
    }
    list = null;
    para.push(l);
  }
  flush();
  return root;
}

// ------------------------------------------------------------------ shared bits

const usd = (x: number | null | undefined) => (x == null ? "—" : `US$ ${num(x, x < 0.1 ? 4 : 2)}`);

async function aiStatus(signal?: AbortSignal): Promise<any> {
  return api("/api/ai/status", { signal });
}

function overlay(v: View, title: string, body: Node, actions: Node[] = []): HTMLElement {
  ensureStyle();
  v.body.style.position = "relative";
  const box = el("div", { class: "ai-overlay" },
    el("div", { class: "ai-overlay-h" }, el("b", {}, title), el("span", { style: { flex: "1" } }), ...actions,
      el("button", { class: "chip", onclick: () => box.remove() }, t("Fechar", "Close"))),
    el("div", { class: "ai-overlay-b" }, body));
  v.body.append(box);
  return box;
}

function noKey(): HTMLElement {
  return el("div", { class: "empty" },
    t("A IA precisa de uma chave da Anthropic: abra SOURCES → Global → Anthropic (Claude), cole a chave e Salvar.",
      "AI needs an Anthropic key: open SOURCES → Global → Anthropic (Claude), paste the key and Save."));
}

// ------------------------------------------------------------------ ASK

const PRESETS_SEC: [string, string, (s: string) => string][] = [
  ["Resumo da empresa", "Company primer", (s) => `Faça um resumo de ${s}: o que a empresa faz, desempenho da ação em 1 ano, múltiplos contra os pares, últimos resultados e proventos, e os principais riscos.`],
  ["Preparar resultado", "Earnings prep", (s) => `Prepare-me para o próximo resultado de ${s}: últimos trimestres (receita, EBITDA, lucro, margens), tendência, consenso se houver, proventos e o que observar.`],
  ["Pós-evento", "Post-event", (s) => `Quais foram os últimos fatos relevantes e comunicados de ${s}, e como o preço reagiu a cada um?`],
  ["Pares", "Peers", (s) => `Compare ${s} com os pares em múltiplos, rentabilidade, endividamento e retorno em 1 ano.`],
  ["Riscos", "Risks", (s) => `Quais os principais riscos de ${s} hoje (alavancagem, liquidez, volatilidade, eventos recentes, aluguel de ações)?`],
];
const PRESETS_GEN: [string, string, string][] = [
  ["O que mudou hoje", "What moved today", "O que mudou hoje no mercado brasileiro? Ibovespa, câmbio, juros (DI), maiores altas e baixas e as notícias que importam."],
  ["Juros e Copom", "Rates & Copom", "Onde estão a Selic, a curva DI e a trajetória implícita para as próximas reuniões do Copom? O que o Focus espera?"],
  ["Panorama global", "Global markets", "Resuma os mercados globais hoje: principais índices, juros dos EUA, dólar e commodities."],
];

register({
  name: "ASK",
  title: ["Assistente de pesquisa (IA)", "Research assistant (AI)"],
  aliases: ["IA", "AI"],
  usage: "ASK [pergunta] · PETR4 ASK",
  help: [
    "Assistente de IA (Claude) que responde com os dados do próprio terminal: consulta as funções e o cache local, cita fonte e data de cada número e sugere telas para abrir. Atalhos de fluxo (resumo da empresa, preparar resultado, pós-evento, pares, riscos, o que mudou hoje). Sua carteira fica de fora, a menos que você permita em Ajustes. Custo por uso da sua chave Anthropic, com teto diário em Ajustes. Respostas de IA não são determinísticas: confira as fontes.",
    "AI assistant (Claude) that answers from the terminal's own data: it queries the functions and the local cache, cites each number's source and date, and suggests screens to open. Workflow shortcuts (company primer, earnings prep, post-event, peers, risks, what moved today). Your portfolio stays out unless you allow it in Settings. Pay-per-use on your Anthropic key, with a daily ceiling in Settings. AI answers are not deterministic: check the sources.",
  ],
  async render(v) {
    ensureStyle();
    const convKey = `pbb.ask.conv.${v.panelId}`;
    let convId: string | null = load<string | null>(convKey, null);
    let st: any = null;
    let busy: AbortController | null = null;
    const log = el("div", { class: "ai-log" });
    const ta = el("textarea", { placeholder: t("Pergunte sobre empresas, mercado, macro… (Enter envia, Shift+Enter quebra linha)",
                                               "Ask about companies, markets, macro… (Enter sends, Shift+Enter new line)") }) as HTMLTextAreaElement;
    const sendBtn = el("button", { class: "btn primary" }, t("Enviar", "Send")) as HTMLButtonElement;
    const meta = el("span", { class: "muted", style: { fontSize: "11px" } });
    // ASK takes no security of its own, so "PETR4 ASK" arrives as a tail: a lone ticker becomes the context and
    // only longer text counts as a question.
    const tl = v.ctx.tails.filter((x) => !/^#/.test(x));
    const tickerFirst = tl.length > 0 && looksLikeTicker(tl[0]) &&
      (tl.length === 1 || /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(tl[0]) || tl[0].includes("."));  // "QUAL A SELIC" is not a ticker
    const sec = v.ctx.security ?? (tickerFirst ? tl[0] : undefined);
    const question = (sec && tl[0] === sec ? tl.slice(1) : tl).join(" ").trim();
    const presets = el("div", { class: "ai-presets" },
      ...(sec ? PRESETS_SEC.map(([pt, en, f]) => el("button", { class: "chip", onclick: () => send(f(sec)) }, t(pt, en))) : []),
      ...PRESETS_GEN.map(([pt, en, q]) => el("button", { class: "chip", onclick: () => send(q) }, t(pt, en))));
    v.tool.replaceChildren(
      el("button", { class: "chip", onclick: () => { convId = null; save(convKey, null); log.replaceChildren(); welcome(); } }, t("Nova conversa", "New chat")),
      el("button", { class: "chip", onclick: () => history() }, t("Histórico", "History")),
      el("button", { class: "chip", onclick: () => settingsForm(v, () => refreshMeta()) }, t("Ajustes", "Settings")),
      meta);
    v.body.replaceChildren(el("div", { class: "ai-wrap" }, presets, log,
      el("div", { class: "ai-input" }, ta, sendBtn),
      el("div", { class: "ai-note" }, t("IA (Claude) — respostas não determinísticas; confira as fontes citadas. Não é recomendação de investimento.",
                                         "AI (Claude) — answers are not deterministic; check the cited sources. Not investment advice."))));
    v.subtitle(sec ? `${sec}` : t("pergunte qualquer coisa", "ask anything"));
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(ta.value); }
    });
    sendBtn.onclick = () => (busy ? busy.abort() : send(ta.value));
    v.onDispose(() => busy?.abort());

    async function refreshMeta() {
      try {
        st = await aiStatus(v.signal);
        const m = st.models.find((x: any) => x.id === st.settings.model);
        meta.textContent = ` ${m?.label ?? st.settings.model} · ${t("hoje", "today")} ${usd(st.spent_today)} / ${usd(st.settings.budget_usd)}`;
        v.status({ source: "Anthropic (Claude)", base: m?.label ?? st.settings.model, badge: st.key ? "fresh" : "stale",
                   badgeText: st.key ? t("IA pronta", "AI ready") : t("sem chave", "no key") });
        if (!st.key) log.replaceChildren(noKey());
      } catch (e) {
        showError(v, e);
      }
    }

    function welcome() {
      if (log.childElementCount) return;
      log.append(el("div", { class: "ai-msg muted" },
        sec ? t(`Pergunte sobre ${sec} ou use um atalho acima. As respostas vêm dos dados do terminal, com fonte e data.`,
                `Ask about ${sec} or use a shortcut above. Answers come from the terminal's data, with source and date.`)
            : t("Pergunte sobre empresas, mercados ou macro, ou use um atalho acima.", "Ask about companies, markets or macro, or use a shortcut above.")));
    }

    function userBubble(text: string) {
      log.append(el("div", { class: "ai-msg ai-user" }, text));
    }

    function botBubble() {
      const progress = el("div", { class: "ai-progress" });
      const tools = el("div", { class: "ai-tools" });
      const answer = el("div");
      const sug = el("div", { class: "ai-sug" });
      const foot = el("div", { class: "ai-meta" });
      const box = el("div", { class: "ai-msg" }, progress, tools, answer, sug, foot);
      log.append(box);
      return { box, progress, tools, answer, sug, foot };
    }

    const toolLabel = (x: any) => {
      const inp = x.input ?? {};
      const what = x.name === "api_get" ? inp.path : x.name === "run_sql" ? `SQL: ${String(inp.sql ?? "").slice(0, 80)}` : x.name === "suggest_command" ? `→ ${inp.command}` : x.name;
      return `${what ?? ""}${x.source ? ` · ${x.source}` : ""}${x.asof ? ` · ${String(x.asof).slice(0, 10)}` : ""}${x.error ? ` · ${x.error}` : ""}`;
    };
    const suggestBtn = (s: any) => el("button", { class: "chip", title: s.why, onclick: () => v.run(s.command) }, `▸ ${s.command}`);

    function renderTurn(turn: any) {
      const b = botBubble();
      for (const x of turn.tools ?? []) if (x.name !== "suggest_command") b.tools.append(el("span", { class: `ai-tool ${x.ok ? "ok" : "err"}`, title: toolLabel(x) }, toolLabel(x)));
      b.answer.replaceChildren(md(turn.text || ""));
      for (const s of turn.suggest ?? []) b.sug.append(suggestBtn(s));
      b.foot.textContent = turn.cost != null ? `${turn.model ?? ""} · ${usd(turn.cost)}` : "";
    }

    async function loadConv(id: string) {
      try {
        const c = await api(`/api/ai/conv/${id}`, { signal: v.signal });
        log.replaceChildren();
        for (const turn of c.transcript) turn.role === "user" ? userBubble(turn.text) : renderTurn(turn);
        log.scrollTop = log.scrollHeight;
      } catch {
        convId = null;
        save(convKey, null);
        welcome();
      }
    }

    async function history() {
      try {
        const d = await api("/api/ai/conv", { signal: v.signal });
        const list = el("div", {}, ...(d.items.length ? d.items.map((c: any) =>
          el("div", { style: { display: "flex", gap: "8px", padding: "3px 0", borderBottom: "1px solid var(--border)" } },
            el("a", { href: "#", style: { flex: "1" }, onclick: (e: Event) => { e.preventDefault(); convId = c.id; save(convKey, c.id); box.remove(); loadConv(c.id); } }, c.title || c.id),
            el("span", { class: "muted" }, dateTime(c.updated)),
            el("button", { class: "chip", onclick: async () => { await post(`/api/ai/conv/${c.id}/delete`, {}); history(); box.remove(); } }, "×")))
          : [el("div", { class: "muted" }, t("Nenhuma conversa ainda.", "No conversations yet."))]));
        const box = overlay(v, t("Conversas", "Conversations"), list);
      } catch (e) {
        toast(String((e as Error).message));
      }
    }

    async function send(text: string) {
      text = text.trim();
      if (!text || busy) return;
      if (st && !st.key) { log.replaceChildren(noKey()); return; }
      if (log.firstElementChild?.classList.contains("muted")) log.replaceChildren();
      ta.value = "";
      userBubble(text);
      const b = botBubble();
      b.progress.textContent = t("pensando…", "thinking…");
      let answer = "", progressText = "", raf = 0;
      const toolEls = new Map<string, HTMLElement>();
      const paint = () => { raf = 0; b.answer.replaceChildren(md(answer)); log.scrollTop = log.scrollHeight; };
      busy = new AbortController();
      sendBtn.textContent = t("Parar", "Stop");
      try {
        const res = await fetch(`${API_BASE}/api/ai/ask`, {
          method: "POST", headers: { "Content-Type": "application/json" }, signal: busy.signal,
          body: JSON.stringify({ conv_id: convId, text, ctx: { security: sec, fn: v.ctx.fn },
                                 functions: [...registry.values()].map((d) => ({ name: d.name, title: d.title[0] })) }),
        });
        if (!res.ok || !res.body) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.error ?? `HTTP ${res.status}`);
        }
        const reader = res.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          for (let i; (i = buf.indexOf("\n")) >= 0; ) {
            const line = buf.slice(0, i);
            buf = buf.slice(i + 1);
            if (!line.trim()) continue;
            const ev = JSON.parse(line);
            if (ev.type === "conv") { convId = ev.id; save(convKey, ev.id); }
            else if (ev.type === "text") { answer += ev.delta; b.progress.textContent = ""; if (!raf) raf = requestAnimationFrame(paint); }
            else if (ev.type === "progress") { progressText += ev.delta; b.progress.textContent = progressText.split("\n").filter(Boolean).pop() ?? ""; }
            else if (ev.type === "tool_start") { progressText = ""; b.progress.textContent = t("consultando dados…", "querying data…"); }
            else if (ev.type === "tool" && ev.name !== "suggest_command") {
              const chip = el("span", { class: "ai-tool run" }, toolLabel(ev));
              toolEls.set(ev.id, chip);
              b.tools.append(chip);
            } else if (ev.type === "tool_result" && ev.name !== "suggest_command") {
              const chip = toolEls.get(ev.id);
              if (chip) { chip.className = `ai-tool ${ev.ok ? "ok" : "err"}`; chip.textContent = toolLabel({ ...ev, input: undefined }) || chip.textContent; chip.title = chip.textContent ?? ""; }
            } else if (ev.type === "suggest") b.sug.append(suggestBtn(ev));
            else if (ev.type === "note") b.foot.append(el("div", {}, `⚠ ${ev.text}`));
            else if (ev.type === "error") b.foot.append(el("div", { class: "down" }, ev.error));
            else if (ev.type === "done") {
              b.foot.prepend(`${usd(ev.cost)} · ${t("hoje", "today")} ${usd(ev.spent_today)} / ${usd(ev.budget_usd)}`);
            }
          }
        }
      } catch (e) {
        if ((e as Error).name !== "AbortError") b.foot.append(el("div", { class: "down" }, String((e as Error).message)));
        else b.foot.append(el("div", { class: "muted" }, t("interrompido", "stopped")));
      } finally {
        if (raf) cancelAnimationFrame(raf);
        paint();
        b.progress.textContent = "";
        busy = null;
        sendBtn.textContent = t("Enviar", "Send");
        refreshMeta();
      }
    }

    await refreshMeta();
    if (convId) await loadConv(convId);
    else welcome();
    if (question.split(/\s+/).length >= 3 && st?.key) send(question);
  },
});

function settingsForm(v: View, done: () => void) {
  aiStatus().then((st) => {
    const s = st.settings;
    const model = el("select", {}, ...st.models.map((m: any) =>
      el("option", { value: m.id, selected: m.id === s.model }, `${m.label} — US$ ${m.price[0]}/${m.price[1]} por M tokens`))) as HTMLSelectElement;
    const budget = el("input", { type: "number", min: "0", max: "500", step: "0.5", value: String(s.budget_usd), style: { width: "80px" } }) as HTMLInputElement;
    const effort = (k: string) => el("select", { "data-k": k }, ...st.efforts.map((e: string) => el("option", { value: e, selected: s.effort[k] === e }, e))) as HTMLSelectElement;
    const efforts = Object.keys(s.effort).map(effort);
    const port = el("input", { type: "checkbox", checked: s.allow_portfolio }) as HTMLInputElement;
    const web = el("input", { type: "checkbox", checked: s.allow_web }) as HTMLInputElement;
    const labels: Record<string, [string, string]> = { ask: ["ASK", "ASK"], summary: ["Resumo de documento", "Document summary"], doc_qa: ["Pergunta a documento", "Document question"],
                                                       news: ["Resumo de notícias", "News brief"], sql: ["SQL em linguagem natural", "Plain-language SQL"] };
    const form = el("div", { class: "ai-form" },
      el("label", {}, el("span", {}, t("Modelo", "Model")), model),
      el("label", {}, el("span", {}, t("Teto de gasto por dia (US$)", "Daily spend ceiling (US$)")), budget,
        el("span", { class: "muted" }, `${t("hoje", "today")} ${usd(st.spent_today)}`)),
      ...efforts.map((sel) => el("label", {}, el("span", {}, `${t("Esforço", "Effort")}: ${t(...labels[sel.dataset.k!])}`), sel)),
      el("label", {}, el("span", {}, t("Permitir acesso à carteira (LEDGER, PORT, PERF, RISK…)", "Allow portfolio access (LEDGER, PORT, PERF, RISK…)")), port),
      el("label", {}, el("span", {}, t("Permitir busca na web (US$ 0,01 por busca)", "Allow web search (US$ 0.01 per search)")), web),
      el("div", { class: "muted", style: { marginTop: "8px" } },
        t("Esforço maior = respostas mais cuidadosas e mais tokens. A carteira, quando permitida, é enviada à Anthropic só nas perguntas que precisarem dela.",
          "Higher effort = more careful answers and more tokens. When allowed, portfolio data is sent to Anthropic only for questions that need it.")),
      el("div", { class: "ai-h" }, t("Uso hoje", "Usage today")),
      el("div", {}, ...(st.by_feature.length ? st.by_feature.map((f: any) => el("div", {}, `${f.feature}: ${f.calls} ${t("chamadas", "calls")} · ${usd(f.cost)}`))
                                             : [el("span", { class: "muted" }, "—")])));
    const box = overlay(v, t("Ajustes da IA", "AI settings"), form, [el("button", { class: "btn primary", onclick: async () => {
      try {
        await post("/api/ai/settings", { model: model.value, budget_usd: Number(budget.value), allow_portfolio: port.checked, allow_web: web.checked,
                                         effort: Object.fromEntries(efforts.map((e) => [e.dataset.k!, e.value])) });
        toast(t("Ajustes salvos", "Settings saved"));
        box.remove();
        done();
      } catch (e) {
        toast(String((e as Error).message));
      }
    } }, t("Salvar", "Save"))]);
  }).catch((e) => toast(String(e.message ?? e)));
}

// ------------------------------------------------------------------ document summary / questions (DOCS viewer)

/** Buttons for the document viewer: "✦ Resumo IA" and "✦ Perguntar". The answers open in a side pane next to
 *  the document; page links move the PDF viewer to that page. */
export function docAiButtons(stamp: { sha256: string; kind: string }, title: string, side: HTMLElement, goPage: (p: number) => void): HTMLElement[] {
  ensureStyle();
  if (!["pdf", "html", "txt", "xml"].includes(stamp.kind)) return [];
  const show = (...nodes: (Node | string)[]) => {
    side.hidden = false;
    side.replaceChildren(el("div", { class: "ai-overlay-h" }, el("b", {}, "✦ IA"), el("span", { style: { flex: "1" } }),
      el("button", { class: "chip", onclick: () => { side.hidden = true; } }, "×")),
      el("div", { class: "ai-overlay-b" }, ...nodes));
  };
  const base = { sha: stamp.sha256, kind: stamp.kind, title };
  const result = (d: any) => [md(d.markdown || "", { onPage: goPage, cites: d.citations }),
    el("div", { class: "ai-meta" }, `${d.model ?? ""} · ${d.cached ? t("do cache", "cached") : usd(d.cost)}${d.pages ? ` · ${d.pages} ${t("páginas", "pages")}` : ""} · ${d.note ?? ""}`)];
  const summary = async (refresh = false) => {
    show(el("div", { class: "ai-progress" }, t("estimando custo…", "estimating cost…")));
    try {
      const st = await aiStatus();
      if (!st.key) return show(noKey());
      if (!refresh) {
        const est = await api(`/api/ai/doc/estimate?sha=${stamp.sha256}&kind=${stamp.kind}&title=${encodeURIComponent(title)}`);
        if (!est.cached && est.est_usd > 0.25 &&
            !confirm(t(`Resumir este documento (${num(est.tokens, 0)} tokens) custa cerca de US$ ${num(est.est_usd, 2)}. Continuar?`,
                       `Summarising this document (${num(est.tokens, 0)} tokens) costs about US$ ${num(est.est_usd, 2)}. Continue?`))) return show(el("div", { class: "muted" }, t("cancelado", "cancelled")));
      }
      show(el("div", { class: "ai-progress" }, t("lendo o documento e resumindo… (documentos longos levam até 1–2 min)", "reading and summarising… (long documents take up to 1–2 min)")));
      const d = await post("/api/ai/doc/summary", { ...base, refresh });
      show(...result(d), el("div", { style: { marginTop: "6px" } },
        el("button", { class: "chip", onclick: () => summary(true) }, t("Gerar de novo", "Regenerate")), " ", ask));
    } catch (e) {
      show(el("div", { class: "down" }, String((e as Error).message)));
    }
  };
  const askBox = () => {
    const q = el("textarea", { placeholder: t("Pergunte sobre este documento…", "Ask about this document…"), style: { width: "100%", minHeight: "48px" } }) as HTMLTextAreaElement;
    const out = el("div");
    const go = async () => {
      if (!q.value.trim()) return;
      out.replaceChildren(el("div", { class: "ai-progress" }, t("procurando no documento…", "searching the document…")));
      try {
        const d = await post("/api/ai/doc/ask", { ...base, question: q.value });
        out.replaceChildren(...result(d));
      } catch (e) {
        out.replaceChildren(el("div", { class: "down" }, String((e as Error).message)));
      }
    };
    q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); } });
    show(q, el("button", { class: "btn primary", onclick: go }, t("Perguntar", "Ask")), out);
    q.focus();
  };
  const ask = el("button", { class: "chip", onclick: askBox }, t("✦ Perguntar", "✦ Ask"));
  return [el("button", { class: "chip", title: t("Resumo por IA com citações de página", "AI summary with page citations"), onclick: () => summary() }, t("✦ Resumo IA", "✦ AI summary")),
          el("button", { class: "chip", onclick: askBox }, t("✦ Perguntar", "✦ Ask"))];
}

// ------------------------------------------------------------------ news brief (NEWS) and plain-language SQL (QL)

export async function newsBrief(v: View, ticker?: string, refresh = false) {
  const body = el("div", {}, el("div", { class: "ai-progress" }, t("lendo as manchetes…", "reading the headlines…")));
  const box = overlay(v, `✦ ${t("Resumo das notícias", "News brief")}${ticker ? ` — ${ticker}` : ""}`, body,
    [el("button", { class: "chip", onclick: () => { box.remove(); newsBrief(v, ticker, true); } }, t("Atualizar", "Refresh"))]);
  try {
    const st = await aiStatus();
    if (!st.key) return body.replaceChildren(noKey());
    const d = await post("/api/ai/news", { ticker, hours: 24, refresh });
    body.replaceChildren(md(d.markdown, { items: d.items }),
      el("div", { class: "ai-meta" }, `${d.items.length} ${t("manchetes", "headlines")} · ${d.model} · ${d.cached ? t("do cache", "cached") : usd(d.cost)} · ${dateTime(d.generated_at)} · ${d.note}`));
  } catch (e) {
    body.replaceChildren(el("div", { class: "down" }, String((e as Error).message)));
  }
}

export async function nlSql(question: string): Promise<{ sql: string; explanation: string; invalid: string | null; cost: number }> {
  return post("/api/ai/sql", { question });
}
