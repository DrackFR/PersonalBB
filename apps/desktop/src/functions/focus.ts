// FQ — Focus: one ticker, its last price, % change and change, as large as the panel allows (user capture 2026-11-11).
// Built for a corner of a dashboard or a second screen: nothing on screen but the quote. The panel runs bare
// (FnDef.bare): its title bar overlays the quote and fades in only under the pointer, and there is no quote strip,
// tool row or status line. The ticker changes from that title bar or follows the panel's link group, as for every
// security function. Sizes: every line is a multiple of --fq-f, which fit() sets by measuring the text at 100 px and
// scaling it to the panel (so long tickers and prices shrink to fit instead of overflowing). Refresh every 60 s.
import "./focus.css";
import { api, qs } from "../api";
import type { PriceBarV1, PricesV1 } from "../contracts.gen";
import { register, secLabel } from "../command";
import { num, t } from "../format";
import { FONTS_CHANGED } from "../fonts";
import type { View } from "../types";
import { el } from "../ui";

const REFRESH_MS = 60_000;
/** The bare ticker, as in the capture ("NVDA US Equity" → "NVDA", "PETR4 BZ" → "PETR4"); the tooltip has the rest. */
const shortLabel = (sec: string) => secLabel(sec).split(" ")[0] || sec;

interface Quote { last: number; chg: number | null; pct: number | null; date: string; source: string | null; currency: string | null }

async function quote(sec: string, signal: AbortSignal): Promise<{ q: Quote; d: PricesV1 }> {
  const d = await api<PricesV1>(`/api/prices/${encodeURIComponent(sec)}?${qs({ years: 1 })}`, { signal });
  const bars = d.bars.filter((b): b is PriceBarV1 & { close: number } => b.close != null);
  const last = bars[bars.length - 1], prev = bars[bars.length - 2];
  if (!last) throw new Error(t("sem cotação", "no quote"));
  const chg = prev ? last.close - prev.close : null;
  return {
    d,
    q: { last: last.close, chg, pct: prev && chg != null && prev.close ? (chg / prev.close) * 100 : null, date: last.date,
         source: last.source ?? null, currency: d.security?.currency ?? null },
  };
}

const signed = (x: number | null, suffix = "") => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "-" : ""}${num(Math.abs(x))}${suffix}`);

register({
  name: "FQ",
  title: ["Foco", "Focus"],
  needsSecurity: true,
  examples: ["NVDA US FQ", "PETR4 FQ", "BTC FQ"],
  bare: true,
  usage: "<ativo> FQ",
  help: [
    "Um ativo, seu preço e sua variação, do maior tamanho que o painel permite. Feito para o canto de um painel de trabalho ou uma segunda tela: os números preenchem o painel em qualquer tamanho. A barra de título aparece sob o ponteiro e some de novo, então só a cotação fica na tela. Troque o ativo pela barra de título ou vincule o painel a um grupo (A–F) para ele seguir o que você clicar em outro painel. Mostra o último fechamento/preço, a variação % e a variação absoluta contra o fechamento anterior (verde sobe, vermelho cai; paleta daltônica com :palette cb); atualiza a cada 60 s; o tooltip traz o nome, a data, a moeda e a fonte.",
    "One ticker, its price and its change, as large as the panel allows. Built for a corner of a dashboard or a second screen: the numbers fill the panel at any size. The title bar fades in under the pointer and out again, so there is nothing on screen but the quote. Change the ticker from its title bar, or link the panel to a group (A–F) so it follows whatever you click elsewhere. Shows the last price, the % change and the change against the previous close (green up, red down; colour-blind palette with :palette cb); refreshes every 60 s; the tooltip gives the name, date, currency and source.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const tk = el("div", { class: "fq-tk" }, shortLabel(sec));
    const px = el("div", { class: "fq-px" }, "—");
    const pct = el("div", { class: "fq-ch" }, "");
    const chg = el("div", { class: "fq-ch" }, "");
    const box = el("div", { class: "fq-box" }, tk, px, pct, chg);
    const root = el("div", { class: "fq-root", title: secLabel(sec) }, box);
    v.body.replaceChildren(root);

    // Fit: lay the block out at --fq-f = 100px, measure, scale to the panel (92% of the width, 88% of the height).
    const fit = () => {
      const w = root.clientWidth, h = root.clientHeight;
      if (!w || !h) return;
      root.style.setProperty("--fq-f", "100px");
      const bw = box.scrollWidth, bh = box.scrollHeight;
      if (!bw || !bh) return;
      const f = Math.max(8, Math.min((w * 0.92) / bw, (h * 0.88) / bh) * 100);
      root.style.setProperty("--fq-f", `${f.toFixed(2)}px`);
    };
    const ro = new ResizeObserver(() => fit());
    ro.observe(root);
    addEventListener(FONTS_CHANGED, fit);
    v.onDispose(() => { ro.disconnect(); removeEventListener(FONTS_CHANGED, fit); });

    let failed = false;
    const load = async () => {
      try {
        const { q, d } = await quote(sec, v.signal);
        if (v.signal.aborted) return;
        failed = false;
        const dir = q.chg == null || q.chg === 0 ? "flat" : q.chg > 0 ? "up" : "down";
        root.dataset.dir = dir;
        root.classList.remove("fq-err");
        px.textContent = num(q.last);
        pct.textContent = signed(q.pct, "%");
        chg.textContent = signed(q.chg);
        root.title = [secLabel(sec), d.security?.name, `${q.date}${q.currency ? ` · ${q.currency}` : ""}`,
                      q.source ? `${t("fonte", "source")} ${q.source}` : ""].filter(Boolean).join("\n");
        v.status({ source: q.source ?? d.sources?.join(", "), event: q.date, ingested: d.ingested_at ?? null,
                   badge: d.errors?.length ? "stale" : "fresh" });
      } catch (e: any) {
        if (e?.name === "AbortError" || v.signal.aborted) return;
        // Keep the last quote on a failed refresh (dimmed); with none yet, say so in place of the price.
        if (!failed && px.textContent === "—") { pct.textContent = t("sem cotação", "no quote"); chg.textContent = ""; }
        failed = true;
        root.classList.add("fq-err");
        root.title = `${secLabel(sec)}\n${String(e?.message ?? e)}`;
        v.status({ badge: "error", badgeText: String(e?.message ?? e) });
      }
      fit();
    };
    await load();
    const timer = window.setInterval(() => { void load(); }, REFRESH_MS);
    v.onDispose(() => clearInterval(timer));
  },
});
