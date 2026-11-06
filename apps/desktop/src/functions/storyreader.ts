// Story reader for NEWS: a headline opened inside the panel, over the list, as in Bloomberg's in-terminal story view —
// the header strip (◂ Voltar | ▲ Anterior | ▼ Próxima n de N | Abrir no site | Original / Tradução), byline, amber
// headline, lead, the AI verdict, tickers and the other outlets. Only what the RSS terms allow is shown (title, lead
// and link): nothing is fetched here, the full story opens on the outlet's site.
import { t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import { canView, openDoc } from "./docview";
import { aiState, headlineText, relBars, verdictOf, type NewsPrefs } from "./newsai";
import "./storyreader.css";

/** The reader open over each panel body (one at a time: opening another story replaces it). */
const openIn = new WeakMap<HTMLElement, () => void>();

const REGIONS: Record<string, [pt: string, en: string]> = {
  BR: ["Brasil", "Brazil"], US: ["EUA", "US"], CRYPTO: ["Cripto", "Crypto"], DOCS: ["Docs CVM", "CVM filings"],
};

const bareDate = (x: string) => /^\d{4}-\d{2}-\d{2}$/.test(x);

/** As the feed's time column: "16:05" today, "27/10" otherwise (display time zone); a bare date (CVM filings) shows
 *  as the day. */
function storyTime(x: string | null | undefined): string {
  if (!x) return "—";
  if (bareDate(x)) return `${x.slice(8, 10)}/${x.slice(5, 7)}`;
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return "—";
  const day = (y: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(y);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

/** The full stamp, for the byline's tooltip: "05/11/2026, 16:05". */
function fullTime(x: string | null | undefined): string {
  if (!x) return "";
  if (bareDate(x)) return `${x.slice(8, 10)}/${x.slice(5, 7)}/${x.slice(0, 4)}`;
  const d = new Date(x);
  return Number.isNaN(d.getTime()) ? x : new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, dateStyle: "short", timeStyle: "short" }).format(d);
}

/** Open story `index` of `rows` (the list as shown) in a reader over the panel's list. Esc or ◂ Voltar closes it,
 *  ↑/↓ move through the list, Enter opens the story on the outlet's site (a regulator filing in the document viewer,
 *  as from the list). */
export function openStory(v: View, rows: any[], index: number, prefs: NewsPrefs): void {
  openIn.get(v.body)?.();
  if (v.signal.aborted || !rows[index]) return;
  let i = index;
  let original = prefs.original; // the Original / Tradução switch, kept while the reader is open
  let closed = false;
  const overflow = v.body.style.overflow;
  const list = v.body.querySelector("table[data-numbered]"); // the list under the reader: its row follows on close
  const bar = el("div", { class: "nwr-bar" });
  const doc = el("div", { class: "nwr-doc", tabindex: "-1" });
  const root = el("div", { class: "nwr", role: "dialog", "aria-label": t("Notícia", "Story") }, bar, doc);

  /** Cover the visible part of the body wherever its list is scrolled to (inset 0 is relative to the scrolled
   *  content). */
  const pin = () => {
    const { scrollTop: y, scrollLeft: x } = v.body;
    Object.assign(root.style, { top: `${y}px`, bottom: `${-y}px`, left: `${x}px`, right: `${-x}px` });
  };
  const isDoc = (g: any) => !!g.raw && canView(g.url);
  const site = () => {
    const g = rows[i];
    if (isDoc(g)) {
      close(false);
      openDoc(v, g.raw, () => v.retail(v.ctx.tails));
    } else if (g.url) window.open(g.url, "_blank", "noopener");
    else toast(t("Esta notícia não tem link", "This story has no link"));
  };
  const go = (d: number) => {
    if (i + d < 0 || i + d >= rows.length) return;
    i += d;
    render(true);
  };
  // A click on the strip keeps the focus on the story, so Enter keeps opening the site.
  const btn = (label: string, title: string, run: () => void, opts: { disabled?: boolean; on?: boolean } = {}) =>
    el("button", { type: "button", class: opts.on ? "nwr-b on" : "nwr-b", title, disabled: opts.disabled, "aria-pressed": opts.on == null ? undefined : String(opts.on),
                   onmousedown: (e: Event) => e.preventDefault(), onclick: run }, label);

  function byline(g: any): HTMLElement {
    const when = g.published_at ?? g.collected_at ?? g.latest;
    const region = REGIONS[g.region];
    const parts = [
      el("b", { class: "nwr-time", title: fullTime(when) }, storyTime(when)),
      el("span", { class: "nwr-pub" }, g.publisher),
      g.raw?.company && g.raw.company !== g.publisher ? el("span", {}, g.raw.company) : null, // CVM filings: the company
      region ? el("span", {}, t(...region)) : null,
      g.kind === "oficial" && g.category ? el("span", { class: g.alert ? "nwr-alert" : "nwr-cat" }, g.category)
        : g.alert ? el("span", { class: "nwr-alert" }, t("Alerta", "Alert")) : null,
    ].filter((x): x is HTMLElement => !!x);
    return el("div", { class: "nwr-by" }, ...parts.flatMap((p, k) => (k ? [el("span", { class: "nwr-dot" }, "·"), p] : [p])));
  }

  function render(top: boolean) {
    const g = rows[i];
    const vd = verdictOf(g.key);
    const focused = root.contains(document.activeElement);
    fill(bar,
      btn(t("◂ Voltar", "◂ Back"), t("Voltar à lista (Esc)", "Back to the list (Esc)"), () => close()),
      btn(t("▲ Anterior", "▲ Previous"), t("Notícia anterior (↑)", "Previous story (↑)"), () => go(-1), { disabled: i === 0 }),
      btn(t("▼ Próxima", "▼ Next"), t("Próxima notícia (↓)", "Next story (↓)"), () => go(1), { disabled: i >= rows.length - 1 }),
      el("span", { class: "nwr-pos" }, t(`${i + 1} de ${rows.length}`, `${i + 1} of ${rows.length}`)),
      isDoc(g) ? btn(t("Abrir documento", "Open document"), t("Abrir o documento no visualizador (Enter)", "Open the filing in the viewer (Enter)"), site)
        : btn(t("Abrir no site", "Open on site"), t("Abrir a matéria completa no site do veículo (Enter)", "Open the full story on the outlet's site (Enter)"), site,
              { disabled: !g.url }),
      vd?.tr ? el("span", { class: "nwr-gap" }) : null,
      vd?.tr ? btn("Original", t("Manchete original", "Original headline"), () => { original = true; render(false); }, { on: original }) : null,
      vd?.tr ? btn(t("Tradução", "Translation"), t("Manchete traduzida pela IA", "Headline translated by AI"), () => { original = false; render(false); }, { on: !original }) : null);
    const lead = g.summary ?? g.raw?.summary;
    const keep = top ? 0 : doc.scrollTop;
    fill(doc, el("article", { class: "nwr-story" },
      byline(g),
      el("h2", { class: vd?.score === 5 ? "nwr-h hot" : "nwr-h" }, ...headlineText(g.title, vd, { ...prefs, original })),
      lead ? el("p", { class: "nwr-lead" }, lead)
        : el("p", { class: "nwr-lead none" }, t("O feed não traz lead para esta manchete: a matéria está no site do veículo.",
                                                "The feed carries no lead for this headline: the story is on the outlet's site.")),
      vd && (vd.score != null || vd.why) ? el("div", { class: "nwr-ai" }, relBars(vd),
        el("span", { class: "nwr-why" }, vd.score != null ? `${t("Relevância", "Relevance")} ${vd.score}/5` : t("Relevância sem nota", "Relevance not scored"),
          vd.why ? ` — ${vd.why}` : ""),
        el("span", { class: "nwr-ailbl" }, `${t("IA", "AI")} · ${aiState.model}`)) : null,
      g.tickers?.length ? el("div", { class: "nwr-sec" }, el("span", { class: "nwr-k" }, "Tickers"),
        el("div", {}, ...g.tickers.map((tk: string) => el("a", { href: "#", class: "tkchip", "data-sec": tk, title: t(`Carregar ${tk} no grupo`, `Load ${tk} into the group`),
          onclick: (e: Event) => { e.preventDefault(); v.link(tk); } }, tk)))) : null,
      g.others?.length ? el("div", { class: "nwr-sec" }, el("span", { class: "nwr-k" }, t("Também em", "Also in")),
        el("ul", { class: "nwr-also" }, ...g.others.map((o: any) => el("li", {}, o.url
          ? el("a", { href: o.url, target: "_blank", rel: "noopener noreferrer", class: "nwr-o", title: o.url }, el("b", {}, o.publisher), " ", o.title)
          : el("span", { class: "nwr-o" }, el("b", {}, o.publisher), " ", o.title))))) : null,
      el("p", { class: "nwr-foot" }, t("Só título, lead e link (termos do RSS) — a matéria completa abre no site do veículo.",
                                       "Title, lead and link only (RSS terms) — the full story opens on the outlet's site."))));
    doc.scrollTop = keep;
    if (focused && !root.contains(document.activeElement)) doc.focus({ preventScroll: true }); // a focused ticker was redrawn
  }

  /** Close the reader; `follow` leaves the list's selection on the story being read. */
  function close(follow = true) {
    if (closed) return;
    closed = true;
    obs.disconnect();
    v.signal.removeEventListener("abort", onAbort);
    if (openIn.get(v.body) === drop) openIn.delete(v.body);
    const focused = root.contains(document.activeElement);
    root.remove();
    v.body.style.overflow = overflow;
    // Unless the list was drawn again meanwhile, its rows are `rows` in order (the feed table is not sortable).
    const tr = follow && list?.isConnected ? list.querySelector("tbody")?.children[i] as HTMLElement | undefined : undefined;
    if (tr) {
      list!.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
      tr.classList.add("sel");
      tr.scrollIntoView({ block: "nearest" });
    }
    if (focused) v.body.focus({ preventScroll: true });
  }
  const drop = () => close(false);
  const onAbort = () => close(false);

  root.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey) return; // Ctrl+C, Alt+←, Ctrl+1…9 keep their panel and terminal meaning
    if (e.key === "Escape") close();
    else if (e.key === "ArrowUp") go(-1);
    else if (e.key === "ArrowDown") go(1);
    else if (e.key === "Enter" && !(e.target as Element).closest("a, button")) site(); // Enter on a link or button is its own
    else return;
    e.preventDefault();
    e.stopPropagation(); // the panel's and the terminal's keys don't see these
  });

  // The list under the reader is drawn again on the 60 s refresh and when AI verdicts arrive (fill() empties the
  // body): put the reader back on top, with the verdict that may have come in. Anything else taking the body (a new
  // render, a filing, an error, the empty state) closes it.
  const obs = new MutationObserver(() => {
    if (root.isConnected || closed) return;
    if (v.signal.aborted || !v.body.querySelector("table[data-numbered]")) return close(false);
    v.body.append(root);
    pin();
    render(false);
    if (!document.activeElement || document.activeElement === document.body) doc.focus({ preventScroll: true });
  });

  v.body.style.position = "relative";
  v.body.style.overflow = "hidden"; // the list stays put under the reader, which scrolls on its own
  v.body.append(root);
  pin();
  render(true);
  doc.focus({ preventScroll: true });
  obs.observe(v.body, { childList: true });
  v.signal.addEventListener("abort", onAbort, { once: true });
  openIn.set(v.body, drop);
}
