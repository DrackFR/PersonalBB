// SKPI — Brazilian regulator sector KPIs (SUSEP, ANAC, ANS, ANATEL, ANP E&P, CONAB; ANM CFEM status).
// Shows company KPI cards + monthly/crop-year chart + YoY table + peer overview + explicit CNPJ/registry mapping.
import { LineSeries, createChart, type IChartApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { actBtn, head, redBar, tabsRow } from "../screen";
import { settings } from "../state";
import { el, emptyState, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { svgBox, themeChart, tok } from "./macrokit";
import "./skpi.css";

const SECTORS = ["insurance", "airlines", "health", "telecom", "oil_gas", "agro", "mining"] as const;

interface SkpiCard {
  id: string;
  label: [string, string];
  unit: string;
  freq: string;
  yoy_kind: "pct" | "pp";
  value: number | null;
  period: string | null;
  as_of: string | null;
  prev_value: number | null;
  mom: number | null;
  yoy: number | null;
  spark: number[];
  source: string;
  url: string | null;
  ingested_at: string | null;
  stale: boolean;
}

interface SkpiSeries {
  id: string;
  label: [string, string];
  unit: string;
  freq: string;
  yoy_kind: "pct" | "pp";
  source: string;
  url: string | null;
  ingested_at: string | null;
  stale: boolean;
  obs: { date: string; period: string; value: number | null; yoy: number | null }[];
}

function fmtVal(x: number | null | undefined, unit = ""): string {
  if (x == null || !Number.isFinite(x)) return "—";
  if (unit === "voos") return num(x, 0);
  if (unit === "MMm³/d") return num(x, 2);
  if (unit === "kg/ha") return num(x, 0);
  return Math.abs(x) >= 1000 ? num(x, 1) : num(x, 2);
}

function fmtDelta(x: number | null | undefined, kind: "pct" | "pp" = "pct"): string {
  if (x == null || !Number.isFinite(x)) return "—";
  const sign = x > 0 ? "+" : "";
  return `${sign}${num(x, 2)}${kind === "pp" ? " pp" : "%"}`;
}

function deltaCls(x: number | null | undefined, invert = false): string {
  if (x == null || !Number.isFinite(x) || x === 0) return "muted";
  const good = invert ? x < 0 : x > 0;
  return good ? "up" : "down";
}

function miniSpark(values: number[]): SVGSVGElement | null {
  const pts = values.filter((x) => x != null && Number.isFinite(x));
  if (pts.length < 2) return null;
  const lo = Math.min(...pts), hi = Math.max(...pts), span = hi - lo || 1;
  const { s, add } = svgBox(64, 18, { cls: "skpi-spark", fixed: true });
  const d = pts.map((v, i) => {
    const x = (i / (pts.length - 1)) * 62 + 1;
    const y = 16 - ((v - lo) / span) * 14;
    return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  const stroke = pts[pts.length - 1] >= pts[0] ? "var(--up)" : "var(--down)";
  add("path", { d, fill: "none", stroke, "stroke-width": 1.3 });
  return s;
}

register({
  name: "SKPI",
  title: ["KPIs Setoriais (Reguladores BR)", "Brazilian Regulator Sector KPIs"],
  usage: "SKPI [ticker | setor | REFRESH]",
  tails: ["INSURANCE", "AIRLINES", "HEALTH", "TELECOM", "OIL_GAS", "AGRO", "MINING", "MAP", "REFRESH"],
  help: [
    "KPIs operacionais mensais e de safra extraídos diretamente de dados abertos de reguladores brasileiros (SUSEP SES, ANAC, ANS, ANATEL, ANP Produção E&P e CONAB Safras), com mapeamento explícito e auditável por CNPJ / código de registro para empresas listadas na B3 (BBSE3, PSSA3, CXSE3, IRBR3, AZUL4, GOLL4, HAPV3, RDOR3, VIVT3, TIMS3, BRIT3, DESK3, FIQE3, PETR4, PRIO3, RECV3, BRAV3, SLCE3, AGRO3, TTEN3, SMTO3). Use SKPI <ticker> para os cartões, gráfico mensal, tabela YoY e pares; ou SKPI <setor> (AIRLINES, INSURANCE, HEALTH, TELECOM, OIL_GAS, AGRO) para o panorama setorial. Toda série também abre em SERIES SKPI:<id>.",
    "Monthly operational and crop-year KPIs parsed directly from Brazilian regulator open data (SUSEP SES, ANAC, ANS, ANATEL, ANP E&P Production and CONAB Crops), with explicit reviewable CNPJ / registry-code mapping to listed B3 equities. Run SKPI <ticker> for KPI cards, monthly chart, YoY table and peers, or SKPI <sector> (AIRLINES, INSURANCE, HEALTH, TELECOM, OIL_GAS, AGRO) for the sector overview. Every series is also available via SERIES SKPI:<id>.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const refresh = tails.includes("REFRESH");
    const cleanTails = tails.filter((x) => x !== "REFRESH");
    const firstTail = cleanTails[0] ?? "";
    const sectorArg = (SECTORS as readonly string[]).find((s) => s.toUpperCase() === firstTail);
    const mapMode = firstTail === "MAP";
    const tickerArg = !sectorArg && !mapMode ? (firstTail || v.ctx.security || "").toUpperCase() : "";

    let chart: IChartApi | null = null;
    v.onDispose(() => { chart?.remove(); chart = null; });

    const navTicker = (tk: string) => v.run(`${tk} SKPI`);
    const navSector = (sec: string) => v.run(`SKPI ${sec.toUpperCase()}`);
    const doRefresh = () => {
      if (tickerArg) v.run(`${tickerArg} SKPI REFRESH`);
      else if (sectorArg) v.run(`SKPI ${sectorArg.toUpperCase()} REFRESH`);
      else v.run("SKPI AIRLINES REFRESH");
    };

    const bar = redBar({
      sec: tickerArg || undefined,
      acts: [
        actBtn(1, t("Setores", "Sectors"), () => navSector("airlines")),
        actBtn(2, t("Mapeamento & Fontes", "Mapping & Sources"), () => v.run("SKPI MAP")),
        actBtn(98, t("Atualizar", "Refresh"), doRefresh),
      ],
      right: [t("SKPI · KPIs de Reguladores BR", "SKPI · BR Regulator KPIs")],
    });

    // Always fetch lightweight catalogue first (no network call unless sector is requested)
    loading(v, t("Carregando catálogo SKPI", "Loading SKPI catalogue"));
    try {
      const cat = await api("/api/skpi", { signal: v.signal });
      const sectors: any[] = cat.sectors ?? [];
      const tickers: any[] = cat.tickers ?? [];

      const activeTab = mapMode ? "map" : sectorArg ? sectorArg : "";
      const tabs = tabsRow([
        ...sectors.map((s) => ({
          label: `${t(s.label[0], s.label[1])}${s.status === "unavailable" ? " ⚠" : ""}`,
          on: activeTab === s.id,
          run: () => navSector(s.id),
        })),
        { label: t("Mapeamento", "Mapping"), on: mapMode, run: () => v.run("SKPI MAP") },
      ]);

      const quickStrip = el("div", { class: "skpi-bar-tickers" },
        el("span", { class: "skpi-bar-lbl" }, t("Empresas:", "Tickers:")),
        ...tickers.map((x) =>
          el("button", {
            type: "button",
            class: `chip${tickerArg === x.ticker ? " on" : ""}`,
            title: `${x.name} (${x.regulator})${x.status === "unavailable" ? " — indisponível" : ""}`,
            onclick: () => navTicker(x.ticker),
          }, x.ticker),
        ),
      );

      v.tool.replaceChildren(head(bar, tabs), quickStrip);

      // ---- 1) Mapping & Sources audit view
      if (mapMode) {
        const srcCols: Col<any>[] = [
          { key: "name", label: t("Regulador", "Regulator") },
          { key: "sector", label: t("Setor", "Sector") },
          { key: "freq", label: t("Freq.", "Freq.") },
          { key: "status", label: t("Status", "Status"),
            fmt: (x) => (x === "live" ? t("Ativo (ao vivo)", "Live") : t("Indisponível", "Unavailable")),
            cls: (x) => (x === "live" ? "skpi-status-ok" : "skpi-status-off") },
          { key: "note", label: t("Detalhes / Motivo", "Details / Reason"), fmt: (_, r) => r.note ?? r.reason ?? "—" },
        ];
        const mapRows = (cat.entity_map ?? []).map((m: any) => ({
          ticker: m.ticker,
          name: m.name,
          regulator: m.regulator,
          id_kind: m.id_kind,
          status: m.status,
          codes: (m.entities ?? []).map((e: any) => [e.code, e.cnpj, e.name].filter(Boolean).join(" · ")).join(" | "),
        }));
        const mapCols: Col<any>[] = [
          { key: "ticker", label: "Ticker" },
          { key: "name", label: t("Grupo / Empresa", "Group / Company") },
          { key: "regulator", label: t("Regulador", "Regulator") },
          { key: "id_kind", label: t("Chave", "Key type") },
          { key: "codes", label: t("Entidades mapeadas (explícito)", "Mapped entities (explicit)") },
        ];
        v.body.replaceChildren(el("div", { class: "skpi-wrap" },
          el("div", { class: "skpi-box" },
            el("div", { class: "skpi-box-head" }, t("Fontes regulatórias (dados abertos BR)", "Regulator data sources (BR open data)")),
            table(cat.sources ?? [], srcCols)),
          el("div", { class: "skpi-box" },
            el("div", { class: "skpi-box-head" }, t("Tabela explícita Ticker → CNPJ / Registro regulatório", "Explicit Ticker → CNPJ / Regulator Registry Table")),
            table(mapRows, mapCols, { sortable: true, onRow: (r) => navTicker(r.ticker) })),
        ));
        v.setExport(() => tableExport("skpi_entity_map", mapRows, mapCols));
        v.status({ source: "SKPI Catalogue", base: `${(cat.sources ?? []).length} ${t("reguladores", "regulators")} · ${tickers.length} tickers` });
        return;
      }

      // ---- 2) Sector overview mode (default when no ticker is given: airlines)
      if (!tickerArg) {
        const chosen = sectorArg ?? "airlines";
        loading(v, t(`Carregando panorama ${chosen}…`, `Loading ${chosen} overview…`));
        const d = await api(`/api/skpi?${qs({ sector: chosen, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        const ov = d.overview;
        if (!ov) return emptyState(v, "Panorama indisponível", "Overview unavailable");
        if (ov.status === "unavailable") {
          v.body.replaceChildren(el("div", { class: "skpi-wrap" },
            el("div", { class: "skpi-warn" },
              el("div", { class: "skpi-warn-title" }, `${ov.regulator} — ${t("Fonte indisponível", "Source unavailable")}`),
              el("div", {}, ov.reason ?? "—"))));
          v.status({ source: ov.regulator, base: t("indisponível", "unavailable") });
          return;
        }
        const cols: Col<any>[] = [
          { key: "ticker", label: t("Ticker / Peer", "Ticker / Peer"),
            fmt: (x, r) => r.is_peer ? el("span", {}, x, el("span", { class: "skpi-peer-tag" }, "peer")) : x },
          { key: "name", label: t("Empresa / Grupo", "Company / Group") },
          { key: "period", label: t("Período", "Period"), fmt: (x) => x ?? "—" },
          ...(ov.columns ?? []).filter((c: any) => !["name", "period"].includes(c.key)).map((c: any): Col<any> => ({
            key: c.key,
            label: t(c.label[0], c.label[1]),
            num: !!c.num,
            fmt: (x) => (c.kind ? fmtDelta(x, c.kind) : fmtVal(x)),
            cls: (x) => (c.kind ? deltaCls(x, c.key.includes("loss_ratio")) : ""),
          })),
        ];
        v.body.replaceChildren(el("div", { class: "skpi-wrap" },
          el("div", { class: "skpi-head-line" },
            el("div", { class: "skpi-title" },
              el("span", { class: "skpi-tkr" }, ov.regulator),
              el("span", {}, t(ov.label[0], ov.label[1]))),
            el("div", { class: "skpi-meta" },
              el("span", {}, `${t("Referência", "As of")}: ${ov.as_of ? date(ov.as_of) : "—"}`),
              el("span", {}, `${t("Fonte", "Source")}: ${ov.source ?? "—"}`))),
          el("div", { class: "skpi-box" },
            el("div", { class: "skpi-box-head" },
              el("span", {}, t("Comparativo setorial (clique para detalhar)", "Sector comparison (click a row for company view)")),
              el("span", { class: "muted" }, `${(ov.rows ?? []).length} ${t("entidades", "entities")}`)),
            table(ov.rows ?? [], cols, {
              sortable: true,
              onRow: (r) => { if (r.ticker && !r.is_peer) navTicker(r.ticker); },
            })),
        ));
        v.setExport(() => tableExport(`skpi_${chosen}`, ov.rows ?? [], cols));
        v.status({
          source: ov.source, event: ov.as_of, ingested: ov.ingested_at,
          ...sourceBadge(ov.source, ov.ingested_at, 1440, ov.stale),
        });
        return;
      }

      // ---- 3) Single-ticker KPI view
      loading(v, `${tickerArg} · ${t("Buscando KPIs regulatórios…", "Fetching regulator KPIs…")}`);
      const d = await api(`/api/skpi/${encodeURIComponent(tickerArg)}?${qs({ refresh: refresh ? 1 : undefined })}`, { signal: v.signal });

      if (d.status === "unavailable" || d.status === "unmapped") {
        v.body.replaceChildren(el("div", { class: "skpi-wrap" },
          el("div", { class: "skpi-warn" },
            el("div", { class: "skpi-warn-title" },
              `${d.ticker}${d.name ? ` · ${d.name}` : ""} — ${d.status === "unavailable" ? t("Fonte regulatória indisponível", "Regulator source unavailable") : t("Sem mapeamento SKPI", "Not mapped in SKPI")}`),
            el("div", {}, d.reason ?? "—")),
          el("div", { class: "skpi-box" },
            el("div", { class: "skpi-box-head" }, t("Tickers mapeados com dados ao vivo", "Tickers mapped with live regulator data")),
            el("div", { class: "skpi-map-row" },
              ...tickers.filter((x) => x.status === "live").map((x) =>
                el("button", { type: "button", class: "btn sm", onclick: () => navTicker(x.ticker) }, `${x.ticker} · ${x.regulator}`)))),
        ));
        v.status({ source: d.source ?? "SKPI", base: d.status });
        return;
      }

      const cards: SkpiCard[] = d.cards ?? [];
      const seriesList: SkpiSeries[] = d.series ?? [];
      if (!cards.length) {
        return emptyState(v, d.errors?.join(" · ") || `Sem KPIs disponíveis para ${d.ticker}`, d.errors?.join(" · ") || `No KPIs available for ${d.ticker}`);
      }

      const cardsEl = el("div", { class: "skpi-cards" });
      const chartHead = el("div", { class: "skpi-chart-head" });
      const chartBox = el("div", { class: "skpi-chart-box" });
      const tableWrap = el("div", { class: "skpi-scroll" });
      let selectedId = seriesList[0]?.id ?? "";

      const renderChartAndTable = (sid: string) => {
        selectedId = sid;
        const ser = seriesList.find((x) => x.id === sid) ?? seriesList[0];
        if (!ser) return;

        // Highlight active card
        cardsEl.querySelectorAll<HTMLElement>(".skpi-card").forEach((c) => {
          c.classList.toggle("on", c.dataset.sid === ser.id);
        });

        // Header + open in SERIES button
        const openSeriesBtn = el("button", {
          type: "button",
          class: "btn sm",
          title: t("Abrir esta série no gráfico SERIES", "Open this series in SERIES"),
          onclick: () => v.run(`SERIES SKPI:${ser.id}`),
        }, `SERIES SKPI:${ser.id} »`);
        chartHead.replaceChildren(
          el("span", {}, `${t(ser.label[0], ser.label[1])} (${ser.unit}) · ${ser.source}`),
          openSeriesBtn,
        );

        // Chart
        chart?.remove();
        chartBox.replaceChildren();
        const pts = ser.obs.filter((o) => o.value != null && Number.isFinite(o.value));
        if (pts.length) {
          chart = createChart(chartBox, {
            autoSize: true,
            layout: {
              background: { color: tok("--bg-panel") },
              textColor: tok("--text-secondary"),
              fontFamily: tok("--stack-num"),
              attributionLogo: false,
            },
            grid: { vertLines: { color: tok("--chart-grid") }, horzLines: { color: tok("--chart-grid") } },
            rightPriceScale: { borderColor: tok("--border") },
            timeScale: { borderColor: tok("--border") },
            localization: { locale: settings.lang === "en" ? "en-US" : "pt-BR", priceFormatter: (p: number) => fmtVal(p, ser.unit) },
          });
          const line = chart.addSeries(LineSeries, {
            color: tok("--chart-line"),
            lineWidth: 2,
            title: ser.unit,
            priceLineVisible: false,
          });
          themeChart(v, chart, [[line, "--chart-line"]]);
          line.setData(pts.map((p) => ({ time: p.date as Time, value: p.value as number })));
          chart.timeScale().fitContent();
        } else {
          chartBox.append(el("div", { class: "empty" }, t("Sem observações", "No observations")));
        }

        // YoY Table (newest first)
        const invert = ser.id.includes("LOSS_RATIO");
        const tblRows = [...ser.obs].reverse().map((o) => ({
          period: o.period,
          date: o.date,
          value: o.value,
          yoy: o.yoy,
          source: ser.source,
        }));
        const tblCols: Col<any>[] = [
          { key: "period", label: t("Período", "Period") },
          { key: "value", label: `${t("Valor", "Value")} (${ser.unit})`, num: true, fmt: (x) => fmtVal(x, ser.unit) },
          { key: "yoy", label: ser.yoy_kind === "pp" ? "YoY (pp)" : "YoY (%)", num: true,
            fmt: (x) => fmtDelta(x, ser.yoy_kind), cls: (x) => deltaCls(x, invert) },
          { key: "source", label: t("Fonte", "Source") },
        ];
        tableWrap.replaceChildren(table(tblRows, tblCols, { sortable: true }));
        v.setExport(() => tableExport(`skpi_${d.ticker}_${ser.id}`, tblRows, tblCols));
      };

      // Build KPI cards
      cardsEl.replaceChildren(...cards.map((c) => {
        const invert = c.id.includes("LOSS_RATIO");
        const card = el("button", {
          type: "button",
          class: `skpi-card${c.id === selectedId ? " on" : ""}`,
          "data-sid": c.id,
          onclick: () => renderChartAndTable(c.id),
        },
          el("div", { class: "skpi-card-top" },
            el("span", {}, t(c.label[0], c.label[1])),
            el("span", { class: "muted" }, c.period ?? "—")),
          el("div", { class: "skpi-card-val" },
            el("span", { class: "skpi-card-num" }, fmtVal(c.value, c.unit)),
            el("span", { class: "skpi-card-unit" }, c.unit)),
          el("div", { class: "skpi-card-chg" },
            el("span", { class: deltaCls(c.yoy, invert) }, `YoY ${fmtDelta(c.yoy, c.yoy_kind)}`),
            miniSpark(c.spark ?? [])),
          el("div", { class: "skpi-card-src", title: `${c.source} · ${c.as_of ?? "—"}` },
            `${c.source} · ${c.as_of ? date(c.as_of) : "—"}${c.stale ? " (cache)" : ""}`),
        );
        return card;
      }));

      // Peer comparison panel
      const peerBox = (() => {
        const ov = d.peers;
        if (!ov || !ov.rows?.length) return null;
        const cols: Col<any>[] = [
          { key: "ticker", label: t("Ticker", "Ticker"),
            fmt: (x, r) => r.is_peer ? el("span", {}, x, el("span", { class: "skpi-peer-tag" }, "peer")) : x },
          { key: "period", label: t("Per.", "Per."), fmt: (x) => x ?? "—" },
          ...(ov.columns ?? []).filter((c: any) => !["name", "period"].includes(c.key)).slice(0, 4).map((c: any): Col<any> => ({
            key: c.key,
            label: t(c.label[0], c.label[1]),
            num: !!c.num,
            fmt: (x) => (c.kind ? fmtDelta(x, c.kind) : fmtVal(x)),
            cls: (x) => (c.kind ? deltaCls(x, c.key.includes("loss_ratio")) : ""),
          })),
        ];
        return el("div", { class: "skpi-box" },
          el("div", { class: "skpi-box-head" },
            el("span", {}, `${t("Pares do setor", "Sector peers")} · ${ov.regulator}`),
            el("button", { type: "button", class: "btn sm", onclick: () => navSector(ov.sector) }, t("Ver setor »", "Full sector »"))),
          el("div", { class: "skpi-scroll" }, table(ov.rows, cols, {
            rowClass: (r) => (r.ticker === d.ticker ? "on" : ""),
            onRow: (r) => { if (r.ticker && !r.is_peer) navTicker(r.ticker); },
          })),
        );
      })();

      // Optional SUSEP breakdown by line of business (top ramos 12M)
      const breakdownBox = (d.breakdown ?? []).length ? el("div", { class: "skpi-box" },
        el("div", { class: "skpi-box-head" }, t("Principais ramos (últimos 12M · SUSEP SES)", "Top lines of business (last 12M · SUSEP SES)")),
        table(d.breakdown, [
          { key: "code", label: t("Ramo", "Code") },
          { key: "name", label: t("Descrição", "Line") },
          { key: "premiums_12m_m", label: t("Prêmios 12M (R$ mi)", "12M Premiums (R$ m)"), num: true, fmt: (x) => fmtVal(x) },
          { key: "loss_ratio_12m", label: t("Sinistralidade 12M (%)", "12M Loss Ratio (%)"), num: true, fmt: (x) => fmtVal(x) },
        ]),
      ) : null;

      // Explicit mapping provenance strip
      const mappingBox = el("div", { class: "skpi-box" },
        el("div", { class: "skpi-box-head" }, t("Mapeamento explícito regulatório (auditável)", "Explicit regulator entity mapping (auditable)")),
        ...(d.mapping ?? []).map((m: any) => el("div", { class: "skpi-map-row" },
          el("strong", {}, `${m.regulator} (${m.id_kind}):`),
          ...(m.entities ?? []).map((e: any) => el("span", {},
            [e.code, e.cnpj ? `CNPJ ${e.cnpj}` : null, e.name].filter(Boolean).join(" · "))),
        )),
      );

      v.body.replaceChildren(el("div", { class: "skpi-wrap" },
        el("div", { class: "skpi-head-line" },
          el("div", { class: "skpi-title" },
            el("span", { class: "skpi-tkr" }, d.ticker),
            el("span", {}, d.name ?? d.ticker),
            d.sector_label ? el("span", { class: "chip" }, t(d.sector_label[0], d.sector_label[1])) : null),
          el("div", { class: "skpi-meta" },
            el("span", {}, `${t("Fonte", "Source")}: ${d.source ?? "—"}`),
            el("span", {}, `${t("Último período", "As of")}: ${d.as_of ? date(d.as_of) : "—"}`),
            el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${d.ticker} DES`) }, "DES »"),
            el("button", { type: "button", class: "btn sm", onclick: () => v.run(`${d.ticker} FIN`) }, "FIN »"))),
        ...(d.errors ?? []).map((err: string) => el("div", { class: "skpi-warn" }, err)),
        cardsEl,
        el("div", { class: "skpi-chart-panel" }, chartHead, chartBox),
        el("div", { class: "skpi-grid-2" },
          el("div", { class: "skpi-box" },
            el("div", { class: "skpi-box-head" }, t("Série histórica & YoY", "Historical series & YoY")),
            tableWrap),
          peerBox ?? el("div")),
        breakdownBox,
        mappingBox,
      ));

      renderChartAndTable(selectedId);
      v.status({
        source: d.source, event: d.as_of, ingested: d.ingested_at,
        base: `${d.ticker} · ${cards.length} KPIs`,
        ...sourceBadge(d.source, d.ingested_at, 1440, d.stale),
      });
    } catch (e) {
      showError(v, e);
    }
  },
});
