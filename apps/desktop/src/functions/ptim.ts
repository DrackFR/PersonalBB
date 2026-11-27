// PTIM: how long each function takes to render and which ones block the main thread (recorder: ../paneltiming.ts,
// definitions: ../paneltiming-core.ts). Local diagnostics: reads this computer's localStorage ring, no worker route.
import { register } from "../command";
import { dateTime, num, pct, t } from "../format";
import { longSource, ptClear, ptSnapshot } from "../paneltiming";
import { OTHER, SAMPLE_CAP, summarizeAll, type Summary } from "../paneltiming-core";
import { el, emptyState, table, tableExport, toast, type Col } from "../ui";

const ms = (x: number | null | undefined) => (x == null ? "—" : num(x, 0));
const count = (x: number) => (x ? num(x, 0) : "—");

register({
  name: "PTIM",
  title: ["Tempo dos painéis", "Panel timing"],
  usage: "PTIM",
  help: [
    "Quanto cada função demora do comando até a primeira renderização pronta, medido neste computador: mediana, p90 e pior caso das últimas renderizações, tempo até a pintura, tempo esperando a rede, falhas, respostas servidas da última cópia boa e tarefas longas (trechos de 50 ms ou mais em que a janela ficou travada) atribuídas à função que renderizava no momento. Clique num cabeçalho para ordenar; Limpar zera os registros; exportável em CSV. Diagnóstico local: nada é enviado ao worker nem à conta.",
    "How long each function takes from the command to its first finished render, measured on this computer: median, p90 and worst of the latest renders, time to paint, time waiting on the network, failures, answers served from the last good copy and long tasks (stretches of 50 ms or more during which the window was blocked) attributed to the function rendering at that moment. Click a header to sort; Clear resets the records; exportable as CSV. Local diagnostics: nothing is sent to the worker or to the account.",
  ],
  render(v) {
    const store = ptSnapshot();
    const rows = summarizeAll(store);
    const cols: Col<Summary>[] = [
      { key: "fn", label: t("Função", "Function"), fmt: (x) => (x === OTHER ? t("(outros)", "(other)") : x),
        headTitle: t("Código da função; (outros) = tarefas longas fora de qualquer renderização", "Function code; (other) = long tasks outside any render") },
      { key: "runs", label: t("Rend.", "Renders"), num: true, fmt: count,
        headTitle: t("Renderizações concluídas desde a última limpeza", "Renders finished since the last clear") },
      { key: "n", label: "n", num: true, fmt: count,
        headTitle: t(`Amostras por trás das estatísticas (as últimas ${SAMPLE_CAP})`, `Samples behind the statistics (the latest ${SAMPLE_CAP})`) },
      { key: "last", label: t("Última ms", "Last ms"), num: true, fmt: ms },
      { key: "median", label: t("Mediana ms", "Median ms"), num: true, fmt: ms,
        headTitle: t("Do comando até a função terminar a primeira renderização", "From the command until the function finished its first render") },
      { key: "p90", label: "p90 ms", num: true, fmt: ms },
      { key: "worst", label: t("Pior ms", "Worst ms"), num: true, fmt: ms },
      { key: "paint", label: t("Pintura ms", "Paint ms"), num: true, fmt: ms,
        headTitle: t("Mediana até dois quadros de animação depois da renderização pronta (aprox. quando apareceu na tela)", "Median until two animation frames after the finished render (about when it was on screen)") },
      { key: "net", label: t("Rede ms", "Network ms"), num: true, fmt: ms,
        headTitle: t("Mediana do tempo, dentro da renderização, esperando pedidos ao worker", "Median time, inside the render, waiting on requests to the worker") },
      { key: "netShare", label: t("Rede %", "Network %"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 0)),
        headTitle: t("Parte do tempo de renderização das amostras gasta esperando a rede", "Share of the samples' render time spent waiting on the network") },
      { key: "early", label: t("Antes dos dados", "Before data"), num: true, fmt: count,
        headTitle: t("Amostras em que a função deu a renderização por pronta com pedidos ainda em aberto: os tempos acima subestimam", "Samples where the function reported its render finished with requests still open: the times above understate") },
      { key: "complete", label: t("Dados ms", "Data ms"), num: true, fmt: ms,
        headTitle: t("Nessas amostras, mediana até o último desses pedidos responder", "In those samples, median until the last of those requests answered") },
      { key: "stale", label: t("Cópia", "Last good"), num: true, fmt: count,
        headTitle: t("Renderizações que mostraram a última cópia boa (resposta nova lenta ou com falha)", "Renders that showed the last good copy (fresh answer slow or failed)") },
      { key: "fails", label: t("Falhas", "Failures"), num: true, fmt: count, cls: (x) => (x ? "down" : ""),
        headTitle: t("Renderizações que terminaram em erro (não entram nos tempos)", "Renders that ended in an error (not in the times)") },
      { key: "long", label: t("Tarefas longas", "Long tasks"), num: true, fmt: count },
      { key: "longMs", label: t("Longas ms", "Long ms"), num: true, fmt: (x) => (x ? num(x, 0) : "—"),
        headTitle: t("Soma das durações das tarefas longas", "Sum of the long tasks' durations") },
      { key: "longMax", label: t("Maior ms", "Longest ms"), num: true, fmt: (x) => (x ? num(x, 0) : "—") },
      { key: "lastAt", label: t("Último registro", "Last record"), fmt: (x) => (x ? dateTime(new Date(x).toISOString()) : "—"), cls: () => "muted" },
    ];
    v.tool.replaceChildren(
      el("button", { type: "button", class: "btn sm", onclick: () => v.reload?.() }, t("Atualizar", "Refresh")),
      el("button", { type: "button", class: "btn sm", onclick: () => v.exportCsv?.(), disabled: !rows.length }, "CSV"),
      el("button", { type: "button", class: "btn sm", disabled: !rows.length, onclick: () => {
        if (!confirm(t("Apagar todos os tempos registrados neste computador?", "Delete every timing recorded on this computer?"))) return;
        ptClear();
        toast(t("Tempos dos painéis apagados", "Panel timings cleared"));
        v.reload?.();
      } }, t("Limpar", "Clear")));
    v.setExport(() => tableExport("PTIM", rows, cols.map((c) => (c.key === "lastAt" ? { ...c, raw: (r: Summary) => (r.lastAt ? new Date(r.lastAt).toISOString() : "") } : c))));
    const source = longSource === "long-animation-frame" ? t("quadros de animação longos", "long animation frames")
      : longSource === "longtask" ? t("tarefas longas", "long tasks") : null;
    const note = el("div", { class: "note info" },
      t("Método. O relógio parte quando o painel começa a mostrar a função e para quando o render() dela termina; uma renderização interrompida (outro comando, painel fechado) não conta, uma que termina em erro conta só como falha, e a troca automática de uma cópia antiga pela resposta nova não é medida. ",
        "Method. The clock starts when the panel begins to show the function and stops when its render() finishes; an interrupted render (another command, a closed panel) does not count, one that ends in an error counts only as a failure, and the automatic swap of an old copy for the fresh answer is not measured. "),
      t("“Pintura” soma dois quadros de animação e fica vazia com a janela oculta. “Rede” só enxerga os pedidos que a função faz com o sinal do próprio painel. ",
        "“Paint” adds two animation frames and stays empty while the window is hidden. “Network” only sees the requests the function makes with the panel's own signal. "),
      source
        ? t(`Tarefas longas: ${source} do WebView nesta janela (50 ms ou mais), atribuídos à função cuja renderização mais se sobrepõe ao trecho — atribuição aproximada: com vários painéis renderizando juntos, ou trabalho feito depois da renderização pronta, o trecho pode cair na função errada ou em “(outros)”. `,
            `Long tasks: the WebView's ${source} in this window (50 ms or more), attributed to the function whose render overlaps the stretch the most — the attribution is approximate: with several panels rendering together, or work done after the finished render, a stretch may land on the wrong function or on “(other)”. `)
        : t("Tarefas longas: este WebView não oferece a medição nesta janela, as colunas ficam vazias. ", "Long tasks: this WebView does not offer the measurement in this window, the columns stay empty. "),
      t("Os registros ficam só neste computador (todas as janelas somam no mesmo lugar), nas últimas renderizações de cada função.",
        "The records stay on this computer only (every window adds to the same place), for the latest renders of each function."));
    if (!rows.length) {
      emptyState(v, "Nenhum tempo registrado ainda — abra algumas funções e volte aqui", "No timing recorded yet — open a few functions and come back", ["W", "HELP"]);
      v.body.append(note);
    } else {
      const renders = rows.reduce((a, r) => a + r.runs, 0);
      const longs = rows.reduce((a, r) => a + r.long, 0);
      v.body.replaceChildren(
        el("div", { class: "chips", style: { padding: "4px 6px" } },
          el("span", { class: "covchip" }, `${rows.filter((r) => r.fn !== OTHER).length} ${t("funções", "functions")}`),
          el("span", { class: "covchip" }, `${num(renders, 0)} ${t("renderizações", "renders")}`),
          el("span", { class: "covchip" }, `${num(longs, 0)} ${t("tarefas longas", "long tasks")}`),
          el("span", { class: "covchip" }, `${t("desde", "since")} ${dateTime(new Date(store.since).toISOString())}`)),
        table(rows, cols, { sortable: true, kit: { name: "PTIM" } }),
        note);
    }
    v.status({ source: t("medição local", "local measurement"), badge: "manual", badgeText: "local" });
  },
});
