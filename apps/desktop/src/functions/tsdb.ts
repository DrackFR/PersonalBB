// TSDB: the local time-series store (TSSTORE, PL-1). What the collector keeps of the securities the user follows
// (1-minute bars, end-of-day quotes, their roll-ups): bytes against the budget, each dataset's retention, the last
// capture, open gaps and the retention log; a switch to stop collecting and the budget. GET /api/tsstore, POST
// /api/tsstore/settings, POST /api/tsstore/run (docs/tsstore.md).
import { api, post } from "../api";
import { register } from "../command";
import { dateTime, num, t } from "../format";
import { box, boxHead, kvRow } from "../screen";
import type { View } from "../types";
import { el, loading, showError, table, toast } from "../ui";

interface DatasetRow {
  id: string; title: string; captured: boolean; keep_days: number | null; then: string; into: string | null;
  first_day: string | null; last_day: string | null; bytes: number; files: number; rows: number;
  open: number; closed: number; superseded: number; dropped: number;
}
interface GapRow { dataset: string; sec_id: string; day: string; reason: string; detail: string | null; filled_at: string | null }
interface LogRow { at: string; action: string; dataset: string; day: string | null; rows: number | null; bytes: number | null; reason: string; into_path: string | null }
interface Status {
  enabled: boolean; auto_off: string | null; collector: string; running: boolean; lock_error: string | null; last_error: string | null;
  bytes: number; budget_bytes: number; over_budget: boolean; datasets: DatasetRow[];
  last_capture: { started_at: number; ended_at: number | null; ok: number; failed: number; deferred: number; rows: number; complete: number } | null;
  gaps: { open: number; recent: GapRow[] }; retention_log: LogRow[];
  watch: { count: number; skipped: number; excluded: string[] };
}

const GIB = 1024 ** 3;
export const size = (b: number | null | undefined) =>
  b == null ? "—" : b >= GIB ? `${num(b / GIB, 2)} GiB` : b >= 1024 ** 2 ? `${num(b / 1024 ** 2, 1)} MiB` : `${num(b / 1024, 0)} KiB`;
const epoch = (s: number | null | undefined) => (s == null ? null : dateTime(new Date(s * 1000).toISOString()));

const REASON: Record<string, [string, string]> = {
  collector_off: ["coletor desligado", "collector off"], source_error: ["erro da fonte", "source error"],
  no_data: ["sem barras", "no bars"], not_served: ["não servido", "not served"], not_applicable: ["sem intraday", "no intraday"],
};

register({
  name: "TSDB",
  aliases: ["TSSTORE"],
  title: ["Arquivo local de séries", "Local time-series store"],
  usage: "TSDB",
  help: ["O que o coletor guarda dos ativos que você acompanha (barras de 1 minuto, fechamentos e seus resumos): espaço usado e orçamento, retenção, última coleta, lacunas registradas (nunca preenchidas) e o que a retenção resumiu ou removeu.",
         "What the collector keeps of the securities you follow (1-minute bars, closing quotes and their roll-ups): space used and budget, retention, last capture, recorded gaps (never filled in) and what retention rolled up or removed."],
  render(v: View) {
    loading(v, "TSSTORE");
    api<Status>("/api/tsstore", { signal: v.signal }).then((s) => draw(v, s)).catch((e) => showError(v, e));
  },
});

function draw(v: View, s: Status) {
  const state = s.auto_off ? t("desligado neste perfil", "off in this profile")
    : !s.enabled ? t("coleta desligada", "collection off") : s.running ? t("coletando…", "collecting…") : t("ligado", "on");
  const save = (body: Record<string, unknown>) => post<Status>("/api/tsstore/settings", body)
    .then((r) => { draw(v, r); toast(t("Salvo", "Saved")); }).catch((e) => toast(String((e as Error).message ?? e)));
  const budget = el("input", { class: "field", type: "number", min: "0.25", step: "0.25", style: { width: "80px" },
                               value: String(+(s.budget_bytes / GIB).toFixed(2)), "aria-label": t("Orçamento (GiB)", "Budget (GiB)") }) as HTMLInputElement;
  const lc = s.last_capture;
  const head = box(boxHead(null, t("Coletor", "Collector")),
    kvRow(t("Estado", "State"), state, null, s.auto_off ?? undefined),
    kvRow(t("Espaço", "Space"), `${size(s.bytes)} / ${size(s.budget_bytes)}${s.over_budget ? t(" — acima do orçamento", " — over budget") : ""}`),
    kvRow(t("Ativos acompanhados", "Securities followed"), String(s.watch.count),
      s.watch.skipped ? t(`${s.watch.skipped} acima do limite`, `${s.watch.skipped} over the cap`) : null),
    kvRow(t("Última coleta", "Last capture"), lc ? `${epoch(lc.started_at)} · ${lc.ok} ok · ${lc.failed} ${t("falhas", "failed")} · ${lc.deferred} ${t("adiados", "deferred")} · ${num(lc.rows, 0)} ${t("linhas", "rows")}` : null),
    kvRow(t("Lacunas abertas", "Open gaps"), String(s.gaps.open)),
    s.last_error || s.lock_error ? kvRow(t("Erro", "Error"), s.last_error ?? s.lock_error) : null,
    el("div", { class: "ex", style: { display: "flex", gap: "6px", alignItems: "center", marginTop: "6px" } },
      el("button", { type: "button", class: s.enabled ? "btn sm" : "btn sm primary", onclick: () => save({ enabled: !s.enabled }) },
        s.enabled ? t("Desligar coleta", "Stop collecting") : t("Ligar coleta", "Start collecting")),
      el("span", {}, t("Orçamento (GiB)", "Budget (GiB)")), budget,
      el("button", { type: "button", class: "btn sm", onclick: () => save({ budget_gib: Number(budget.value) }) }, t("Salvar", "Save")),
      el("button", { type: "button", class: "btn sm", disabled: !!s.auto_off || !s.enabled,
                     onclick: () => post("/api/tsstore/run", {}).then(() => toast(t("Coletor acordado", "Collector woken"))) }, t("Coletar agora", "Collect now"))));
  const ds = box(boxHead(null, t("Conjuntos", "Datasets")), table(s.datasets, [
    { key: "id", label: "ID" },
    { key: "title", label: t("Conjunto", "Dataset") },
    { key: "bytes", label: t("Espaço", "Space"), num: true, fmt: (b: number) => size(b), raw: (r) => r.bytes },
    { key: "rows", label: t("Linhas", "Rows"), num: true, fmt: (n: number) => num(n, 0) },
    { key: "closed", label: t("Dias fechados", "Closed days"), num: true },
    { key: "open", label: t("Abertos", "Open"), num: true },
    { key: "first_day", label: t("Desde", "Since") },
    { key: "keep_days", label: t("Retenção", "Retention"),
      fmt: (k: number | null, r) => k == null ? t("mantido", "kept") : `${k} ${t("dias", "days")}${r.into ? ` → ${r.into}` : ""}` },
  ], { kit: false }));
  const gaps = s.gaps.recent.length ? box(boxHead(null, t("Lacunas recentes (nunca preenchidas)", "Recent gaps (never filled in)")), table(s.gaps.recent, [
    { key: "day", label: t("Dia", "Day") }, { key: "sec_id", label: t("Ativo", "Security") }, { key: "dataset", label: t("Conjunto", "Dataset") },
    { key: "reason", label: t("Motivo", "Reason"), fmt: (x: string) => (REASON[x] ? t(...REASON[x]) : x), title: (r) => r.detail ?? undefined },
    { key: "filled_at", label: t("Coberta depois", "Covered later"), fmt: (x: string | null) => (x ? dateTime(x) : "—") },
  ], { kit: false, sec: (r) => r.sec_id })) : null;
  const log = s.retention_log.length ? box(boxHead(null, t("Retenção (o que foi resumido ou removido)", "Retention (what was rolled up or removed)")), table(s.retention_log, [
    { key: "at", label: t("Quando", "When"), fmt: (x: string) => dateTime(x) }, { key: "action", label: t("Ação", "Action") },
    { key: "dataset", label: t("Conjunto", "Dataset") }, { key: "day", label: t("Dia", "Day") },
    { key: "bytes", label: t("Espaço", "Space"), num: true, fmt: (b: number | null) => size(b) },
    { key: "reason", label: t("Motivo", "Reason") }, { key: "into_path", label: t("Para", "Into") },
  ], { kit: false })) : null;
  v.body.replaceChildren(...[head, ds, gaps, log].filter(Boolean) as HTMLElement[]);
  v.status({ source: "TSSTORE", badge: s.over_budget || s.last_error ? "stale" : "fresh",
             badgeText: s.over_budget ? t("acima do orçamento", "over budget") : state });
}
