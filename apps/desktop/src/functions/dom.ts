// DOM — market depth (reference: the "Market Depth" panel): a header line with the symbol, the spread and the total
// size on each side, and the live/paused stream toggle at the right; then the ladder VENUE | SIZE | BID || ASK | SIZE |
// VENUE, bids left (price green), asks right (price red), each level's size drawn as a bar behind the figure (bids grow
// from the right edge of their size cell toward the centre, asks from the left) so the walls stand out.
// Data: the worker's /api/dom/<symbol> (orderbook.py → Hyperliquid's public l2Book, every perp of the main DEX and the
// HIP-3 DEXes; DEMO3 = a synthetic FIXTURE book). B3 symbols (PETR4, WIN, WINZ26, DOL…) come from the user's own
// MetaTrader 5 when it is open and logged in (mt5feed.py: the depth the broker sends; answers carry mt5: true and the
// source "MT5 (<broker>)"). The UI never calls the provider; the worker caches the book 1 s (MT5: 0.5 s) and shares one
// request among every panel that polls the same contract.
// This module also holds the pieces TAS (tas.ts) shares: the poll loop, the refresh control, the stream icon, the
// number formats and the empty state.
import { api, ApiError, qs } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge } from "../ui";
import "./dom.css";

// ------------------------------------------------------------------ shared with TAS

/** Refresh choices (seconds) and their tails. */
export const EVERY: [tail: string, s: number][] = [["1S", 1], ["2S", 2], ["5S", 5]];
export const EVERY_TAILS = [...EVERY.map((x) => x[0]), "PAUSE"];

export const pref = {
  get(key: string): string | null { try { return localStorage.getItem(key); } catch { return null; } },
  set(key: string, v: string) { try { localStorage.setItem(key, v); } catch { /* private window */ } },
};

/** The refresh interval from the tails, else the panel kind's last choice, else `def` seconds. */
export function everyOf(tails: string[], key: string, def: number): number {
  const tl = EVERY.find((x) => tails.includes(x[0]));
  if (tl) return tl[1];
  const saved = Number(pref.get(key));
  return EVERY.some((x) => x[1] === saved) ? saved : def;
}

/** A number with `d` decimals, trailing zeros dropped (sizes as the reference prints them: 5.082, 127.49, 0.162). */
export function trim(x: number | null | undefined, d: number): string {
  const s = num(x, d);
  return d > 0 && x != null ? s.replace(/0+$/, "").replace(/[.,]$/, "") : s;
}

/** The live / paused stream icon (a dot between two pairs of arcs; a slash across it while paused). */
export function streamIcon(paused: boolean): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.3");
  svg.setAttribute("stroke-linecap", "round");
  const dot = document.createElementNS(ns, "circle");
  dot.setAttribute("cx", "8"); dot.setAttribute("cy", "8"); dot.setAttribute("r", "1.4"); dot.setAttribute("fill", "currentColor");
  svg.append(dot);
  for (const d of ["M5.6 5.4a3.6 3.6 0 0 0 0 5.2", "M10.4 5.4a3.6 3.6 0 0 1 0 5.2", "M3.4 3.2a6.6 6.6 0 0 0 0 9.6", "M12.6 3.2a6.6 6.6 0 0 1 0 9.6",
    ...(paused ? ["M2.5 13.5 13.5 2.5"] : [])]) {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  return svg;
}

export interface Feed {
  /** The header line's stream toggle (live ↔ paused). */
  button: HTMLButtonElement;
  readonly paused: boolean;
  /** First request (awaited by render), then one every `every` seconds while live and the window is visible. */
  start(): Promise<void>;
}

/** The poll loop of a live panel: one request at a time (the next is scheduled when the previous answers), nothing
 *  while paused or while the window is hidden, stopped when the panel moves on. `tick(first)` paints. */
export function feed(v: View, every: number, startPaused: boolean, tick: (first: boolean) => Promise<boolean>): Feed {
  let timer = 0;
  let paused = startPaused;
  let alive = true;
  const button = el("button", { type: "button", class: "ibtn on lb-stream" }) as HTMLButtonElement;
  const paint = () => {
    button.className = `ibtn lb-stream${paused ? "" : " on"}`;
    button.setAttribute("aria-pressed", String(!paused));
    button.title = paused
      ? t("Pausado — clique para retomar a atualização", "Paused — click to resume streaming")
      : t(`Ao vivo (a cada ${every} s) — clique para pausar`, `Live (every ${every} s) — click to pause`);
    button.replaceChildren(streamIcon(paused));
    button.closest(".lb")?.classList.toggle("paused", paused);
  };
  const loop = async () => {
    if (!alive || v.signal.aborted) return;
    if (!paused && !document.hidden) {
      try { alive = await tick(false); } catch { /* the tick shows its own errors */ }
    }
    if (alive && !v.signal.aborted) timer = window.setTimeout(loop, every * 1000);
  };
  button.addEventListener("click", () => {
    paused = !paused;
    paint();
    clearTimeout(timer);
    if (!paused) void loop();
  });
  v.onDispose(() => { alive = false; clearTimeout(timer); });
  paint();
  return {
    button,
    get paused() { return paused; },
    async start() {
      alive = await tick(true);
      paint();
      if (alive && !paused && !v.signal.aborted) timer = window.setTimeout(loop, every * 1000);
    },
  };
}

/** The refresh control of the toolbar: 1 s / 2 s / 5 s (the stream icon pauses). */
export function everySeg(v: View, every: number, key: string, keep: string[]): HTMLElement {
  return el("div", { class: "seg sm", role: "group", title: t("Intervalo de atualização", "Refresh interval") },
    ...EVERY.map(([tail, s]) => el("button", {
      type: "button", class: s === every ? "on" : "", "aria-pressed": String(s === every),
      onclick: () => { pref.set(key, String(s)); v.retail([...keep, tail]); },
    }, `${s}s`)));
}

/** Next-step buttons at the right of the toolbar ("TAS ›", "CHART ›", "PERP ›"). */
export function links(v: View, items: [label: string, cmd: () => string, title: string][]): HTMLElement[] {
  return [el("span", { class: "tb-spacer" }),
    ...items.map(([label, cmd, title]) => el("button", { type: "button", class: "btn sm ghost lb-link", title, onclick: () => v.run(cmd()) },
      el("span", { class: "mn" }, label), " ›"))];
}

export const EXAMPLES = (fn: string) => [`HL-BTC.PERP ${fn}`, `XYZ-NVDA.PERP ${fn}`, `ETH CRYPTO ${fn}`, `PETR4 ${fn}`, `WIN ${fn}`, `DEMO3 ${fn}`];

/** The ticker line's tooltip: the contract and where it comes from. */
export const contractTitle = (d: any) => d.fixture ? d.contract
  : d.mt5 ? [d.contract, d.description, d.source].filter(Boolean).join(" · ")
  : `${d.contract} · Hyperliquid ${d.hip3 ? `HIP-3 ${d.dex}` : t("principal", "main DEX")}`;

/** True for the worker's refusal of a symbol it cannot serve (no book exists for it): an empty state, no polling. */
export const refused = (e: unknown) => e instanceof ApiError && e.status === 400;

export function unsupported(v: View, fn: string, e: unknown) {
  v.body.replaceChildren(el("div", { class: "empty" },
    el("div", {}, (e as Error).message),
    el("div", { class: "muted" }, t(
      `${fn} mostra perpétuos da Hyperliquid (DEX principal e HIP-3: cripto e ações, índices e commodities sintéticos) e, com o MetaTrader 5 da sua corretora aberto e logado (pacote “realtime”), ações e futuros da B3 (PETR4, WIN, WINZ26, DOL) — veja MT5. Nenhuma outra fonte do PersonalBB publica livro de ofertas ou negócios — um livro nunca é inventado.`,
      `${fn} covers Hyperliquid perpetuals (main DEX and HIP-3: crypto plus synthetic stocks, indices and commodities) and, with your broker's MetaTrader 5 open and logged in (“realtime” pack), B3 stocks and futures (PETR4, WIN, WINZ26, DOL) — see MT5. No other PersonalBB source publishes an order book or prints — a book is never made up.`)),
    el("div", { class: "ex" }, EXAMPLES(fn).map((x) => el("button", { type: "button", class: "chip", onclick: () => v.run(x) }, x)))));
  v.status({ badge: "error", badgeText: t("sem livro", "no book") });
}

/** Status line of a DOM / TAS answer. */
export function statusOf(v: View, d: any, every: number, what: string) {
  const live = !d.fixture && !d.stale;
  v.status({
    source: d.fixture || d.mt5 ? d.source : `${d.source}${d.hip3 ? ` · HIP-3 ${d.dex}` : ""}`,
    base: `${d.contract} · ${what}`,
    ...(live ? { badge: "fresh", badgeText: t(`ao vivo · ${every}s`, `live · ${every}s`) } : sourceBadge(d.source, d.ingested_at, 1, d.stale)),
  });
}

/** The "refresh failed, showing the copy from N s ago" line of a stale answer. */
export function staleNote(d: any): HTMLElement | null {
  return d.stale ? el("div", { class: "note lb-note" }, t(`Atualização falhou (${d.error ?? "?"}) — mostrando a última cópia recebida.`,
    `Refresh failed (${d.error ?? "?"}) — showing the last copy received.`)) : null;
}

// ------------------------------------------------------------------ DOM

const DEPTHS = [10, 20];
const GROUPS = [5, 4, 3, 2];

register({
  name: "DOM",
  title: ["Profundidade de mercado", "Market Depth"],
  needsSecurity: true,
  aliases: ["DEPTH", "BOOK"],
  tails: [...EVERY_TAILS, "D10", "D20", "G5", "G4", "G3", "G2"],
  usage: "<PERP> DOM [1S|2S|5S] [D10|D20] [G5|G4|G3|G2]",
  examples: ["HL-BTC.PERP DOM", "XYZ-NVDA.PERP DOM", "ETH CRYPTO DOM", "PETR4 DOM", "WIN DOM", "DEMO3 DOM"],
  help: [
    "Livro de ofertas ao vivo de um contrato perpétuo da Hyperliquid (API pública, sem conta): compras à esquerda (preço em verde), vendas à direita (preço em vermelho), o tamanho de cada nível desenhado como barra atrás do número — as barras são proporcionais ao maior nível visível dos dois lados, então as paredes saltam aos olhos. No alto, o spread (passe o mouse: em pontos-base do meio) e o tamanho total de cada lado nos níveis exibidos (passe o mouse: desequilíbrio). Símbolos: HL-BTC.PERP ou BTC (DEX principal), XYZ-NVDA.PERP (DEX HIP-3 xyz: ações, índices e commodities sintéticos — fora do pregão do ativo o preço é dos traders do perpétuo), ETH CRYPTO (o perpétuo do ativo na Hyperliquid, não o livro à vista); DEMO3 é um livro sintético (FIXTURE). Ações e futuros da B3 (PETR4, WIN = contrato contínuo do mini-índice, WINZ26, DOL) vêm do MetaTrader 5 da sua corretora quando ele está aberto e logado (pacote “realtime”; o PersonalBB só lê cotações, nunca a conta): o livro que a corretora envia, com a fonte “MT5 (corretora)”; sem o MT5 a B3 não tem livro aqui. A Polymarket Perps e os demais ativos não têm livro disponível aqui. Atualiza a cada 1, 2 ou 5 s (o worker consulta a Hyperliquid no máximo uma vez por segundo por contrato); o ícone de transmissão à direita pausa e retoma. D10/D20 = níveis por lado; G5…G2 agrupa os preços em 5…2 algarismos significativos. Um tamanho que mudou pisca na direção da mudança. Exporta (CSV) os níveis exibidos.",
    "Live order book of a Hyperliquid perpetual (public API, no account): bids on the left (price green), asks on the right (price red), each level's size drawn as a bar behind the figure — bars are proportional to the largest level shown on either side, so the walls stand out. Across the top, the spread (hover: in basis points of the mid) and the total size on each side over the levels shown (hover: imbalance). Symbols: HL-BTC.PERP or BTC (main DEX), XYZ-NVDA.PERP (HIP-3 DEX xyz: synthetic stocks, indices and commodities — outside the underlying's session the price is set by perp traders), ETH CRYPTO (the asset's Hyperliquid perp, not the spot book); DEMO3 is a synthetic book (FIXTURE). B3 stocks and futures (PETR4, WIN = the mini-index continuous contract, WINZ26, DOL) come from your broker's MetaTrader 5 while it is open and logged in (“realtime” pack; PersonalBB only reads quotes, never the account): the depth the broker sends, sourced as “MT5 (broker)”; without MT5, B3 has no book here. Polymarket Perps and other securities have no book available here. Refreshes every 1, 2 or 5 s (the worker asks Hyperliquid at most once a second per contract); the stream icon at the right pauses and resumes. D10/D20 = levels per side; G5…G2 groups prices to 5…2 significant figures. A size that changed flashes in the direction of the change. Exports (CSV) the levels shown.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const every = everyOf(tails, "pbb.dom.every", 1);
    const depth = DEPTHS.find((n) => tails.includes(`D${n}`)) ?? 20;
    const group = GROUPS.find((n) => tails.includes(`G${n}`)) ?? null;
    const evTail = EVERY.find((x) => tails.includes(x[0]))?.[0] ?? "";
    /** The tails of this view with some choices changed ("" = no refresh tail: the saved choice applies). */
    const tailsOf = (o: { depth?: number; group?: number | null; ev?: string }) => {
      const dd = o.depth ?? depth, g = o.group === undefined ? group : o.group, ev = o.ev ?? evTail;
      return [...(ev ? [ev] : []), ...(dd !== 20 ? [`D${dd}`] : []), ...(g ? [`G${g}`] : [])];
    };
    let perpId: string | null = null;

    const groupSel = el("select", { title: t("Agrupar preços (algarismos significativos)", "Group prices (significant figures)"),
      onchange: (e: Event) => { const g = Number((e.target as HTMLSelectElement).value); v.retail(tailsOf({ group: g || null })); } },
      el("option", { value: "0", selected: group == null }, t("Preço exato", "Exact price")),
      ...GROUPS.map((n) => el("option", { value: String(n), selected: group === n }, t(`${n} algarismos`, `${n} sig. figs`)))) as HTMLSelectElement;
    v.tool.replaceChildren(
      everySeg(v, every, "pbb.dom.every", tailsOf({ ev: "" })),
      el("span", { class: "tb-sep" }),
      el("div", { class: "seg sm", role: "group", title: t("Níveis por lado", "Levels per side") },
        ...DEPTHS.map((n) => el("button", { type: "button", class: n === depth ? "on" : "", "aria-pressed": String(n === depth),
          onclick: () => v.retail(tailsOf({ depth: n })) }, t(`${n} níveis`, `${n} levels`)))),
      el("span", { class: "tb-sep" }),
      groupSel,
      ...links(v, [
        ["TAS", () => `${sec} TAS`, t("Negócios (time & sales) do mesmo contrato", "Time & sales of the same contract")],
        ["CHART", () => `${perpId ?? sec} CHART`, t("Gráfico do contrato", "Chart of the contract")],
        ["PERP", () => "PERP", t("Monitor de perpétuos", "Perpetuals monitor")],
      ]));

    // Persistent frame: header line, stale note, ladder (the tbody is replaced on each refresh, scroll is kept).
    const sym = el("span", { class: "lb-sym" }, sec);
    const spread = el("span", { class: "lb-v" }, "—");
    const bidTot = el("span", { class: "lb-v" }, "—");
    const askTot = el("span", { class: "lb-v" }, "—");
    const noteBox = el("div");
    const tbody = el("tbody");
    const head = el("thead", {}, el("tr", {},
      el("th", {}, t("Mercado", "Venue")), el("th", { class: "n" }, t("Tam.", "Size")), el("th", { class: "n" }, "Bid"),
      el("th", { class: "n" }, "Ask"), el("th", { class: "n" }, t("Tam.", "Size")), el("th", {}, t("Mercado", "Venue"))));
    const grid = el("table", { class: "grid lined lb-grid dom-ladder" }, head, tbody);
    let st: Feed | null = null;
    let built = false;
    let prev = { bids: new Map<number, number>(), asks: new Map<number, number>(), bb: null as number | null, ba: null as number | null };
    let last: any = null;
    let prevSeen = false;

    const fl = (side: "bids" | "asks", px: number, sz: number) => {
      const p = prev[side].get(px);
      return p == null || p === sz ? "" : sz > p ? " flash-up" : " flash-down";
    };
    const sizeCell = (lv: any, side: "bids" | "asks", d: any, first: boolean) => lv
      ? el("td", { class: `n lb-sz${first ? "" : fl(side, lv.px, lv.sz)}`, title: `${t("Ordens", "Orders")}: ${lv.n ?? "?"} · ${t("acumulado", "cumulative")} ${trim(lv.cum, d.sz_decimals)}` },
        // --bar rather than .up/.down: those utility classes would also colour the figure (it stays primary)
        el("span", { class: `bar-fill${side === "bids" ? "" : " l"}`,
          style: `--fill: ${Math.min(100, lv.pct).toFixed(1)}%; --bar: var(${side === "bids" ? "--up-soft" : "--down-soft"})` }, trim(lv.sz, d.sz_decimals)))
      : el("td", { class: "n lb-sz" });

    const paint = (d: any, first: boolean) => {
      last = d;
      perpId = d.perp_id ?? null;
      sym.title = contractTitle(d);
      spread.textContent = d.spread == null ? "—" : num(d.spread, d.px_decimals);
      spread.title = d.spread_bps == null ? "" : `${num(d.spread_bps, 2)} bp · ${t("meio", "mid")} ${num(d.mid, d.px_decimals + 1)}`;
      bidTot.textContent = trim(d.bid_total, Math.min(3, d.sz_decimals));
      askTot.textContent = trim(d.ask_total, Math.min(3, d.sz_decimals));
      const imb = d.imbalance == null ? "" : `${t("Desequilíbrio", "Imbalance")} ${d.imbalance > 0 ? "+" : ""}${num(d.imbalance * 100, 1)}% (${t("compra − venda", "bid − ask")})`;
      bidTot.title = askTot.title = imb;
      noteBox.replaceChildren(...[staleNote(d), d.note ? el("div", { class: "note lb-note" }, d.note) : null, d.crossed ? el("div", { class: "note warn lb-note" },
        t("Livro cruzado (bid ≥ ask) neste instante.", "Crossed book (bid ≥ ask) at this instant.")) : null].filter(Boolean) as HTMLElement[]);
      const rows: HTMLElement[] = [];
      const n = Math.max(d.bids.length, d.asks.length);
      const venueB = (lv: any) => el("td", { class: "lb-venue" }, lv ? d.venue : "");
      for (let i = 0; i < n; i++) {
        const b = d.bids[i], a = d.asks[i];
        const pxFl = (side: "bb" | "ba", px: number | undefined) => (first || i || px == null || prev[side] == null || prev[side] === px ? ""
          : px > prev[side]! ? " flash-up" : " flash-down");
        rows.push(el("tr", {},
          venueB(b), sizeCell(b, "bids", d, first),
          el("td", { class: `n up${pxFl("bb", b?.px)}` }, b ? num(b.px, d.px_decimals) : ""),
          el("td", { class: `n down${pxFl("ba", a?.px)}` }, a ? num(a.px, d.px_decimals) : ""),
          sizeCell(a, "asks", d, first), venueB(a)));
      }
      tbody.replaceChildren(...(rows.length ? rows : [el("tr", {}, el("td", { colspan: 6, class: "lb-empty" },
        t("Livro vazio neste instante.", "The book is empty at this instant.")))]));
      prev = { bids: new Map(d.bids.map((x: any) => [x.px, x.sz])), asks: new Map(d.asks.map((x: any) => [x.px, x.sz])),
        bb: d.best_bid, ba: d.best_ask };
      statusOf(v, d, every, `${d.bids.length}+${d.asks.length} ${t("níveis", "levels")}${d.sig ? ` · ${d.sig} ${t("alg.", "s.f.")}` : ""}`);
      groupSel.disabled = !!d.fixture;
    };

    v.setExport(() => ({
      name: `dom_${sec.toLowerCase()}`,
      header: [t("Nível", "Level"), t("Mercado bid", "Bid venue"), t("Tam. bid", "Bid size"), t("Ordens bid", "Bid orders"), "Bid", "Ask",
        t("Tam. ask", "Ask size"), t("Ordens ask", "Ask orders"), t("Mercado ask", "Ask venue"), t("Horário (UTC)", "Time (UTC)")],
      rows: last ? Array.from({ length: Math.max(last.bids.length, last.asks.length) }, (_, i) => {
        const b = last.bids[i], a = last.asks[i];
        return [i + 1, b ? last.venue : "", b?.sz, b?.n, b?.px, a?.px, a?.sz, a?.n, a ? last.venue : "",
          last.time ? new Date(last.time).toISOString() : ""];
      }) : [],
    }));

    st = feed(v, every, tails.includes("PAUSE"), async (first) => {
      if (first) loading(v, t("Livro de ofertas (Hyperliquid / MT5)", "Order book (Hyperliquid / MT5)"));
      try {
        const d = await api(`/api/dom/${encodeURIComponent(sec)}?${qs({ depth, group: group ?? undefined })}`, { signal: v.signal });
        if (!built) {
          built = true;
          v.body.replaceChildren(el("div", { class: "lb" },
            el("div", { class: "lb-head" }, sym,
              el("span", { class: "cap" }, "Spread"), spread, el("span", { class: "cap" }, "Bid"), bidTot,
              el("span", { class: "cap" }, "Ask"), askTot,
              el("span", { class: "tb-spacer" }), el("span", { class: "cap lb-paused" }, t("pausado", "paused")), st!.button),
            noteBox, el("div", { class: "lb-wrap" }, grid)));
        }
        paint(d, first || !prevSeen);
        prevSeen = true;
        return true;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return false;
        if (refused(e)) { unsupported(v, "DOM", e); return false; }
        if (!built) { showError(v, e); return true; } // worker down or provider failing: keep trying
        noteBox.replaceChildren(el("div", { class: "note lb-note" }, (e as Error).message));
        return true;
      }
    });
    await st.start();
  },
});
