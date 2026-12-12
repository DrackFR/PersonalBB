import {post} from "../api";
import {el} from "../ui";
import {appendCapture, marketSteps, maxCaptureBytes, type Capture} from "./lab-market-core";
import "./lab-market-controls.css";

type Controls = {
  read: () => any;
  update: (p: any) => void;
  message: (s: string) => void;
  signal: AbortSignal;
};

export function marketControls(c: Controls): HTMLElement {
  const symbol = el("input", {value: "DEMO3", size: 16, maxlength: 40, "aria-label": "Ativo da gravação"});
  const allow = el("input", {type: "checkbox"});
  const repeat = el("input", {type: "checkbox"});
  const replace = el("input", {type: "checkbox"});
  const start = el("button", {type: "button", disabled: true}, "Capturar");
  const stop = el("button", {type: "button", disabled: true}, "Parar");
  const status = el("div", {role: "status"});
  const slider = el("input", {type: "range", min: 0, max: 0, value: 0, step: 1,
    disabled: true, "aria-label": "Corte por hora de recepção"});
  const load = el("button", {type: "button"}, "Ler eventos");
  const play = el("button", {type: "button", disabled: true}, "Reproduzir");
  const cutoff = el("button", {type: "button", disabled: true}, "Aplicar corte");
  const last = el("button", {type: "button", disabled: true}, "Até o fim");
  const stamp = el("div", {class: "lm-clock"});
  const detail = el("div", {class: "lm-detail"});
  let input: Capture | undefined;
  let cached = "";
  let series: ReturnType<typeof marketSteps> = [];
  let controller: AbortController | undefined;
  let timer: number | undefined;
  let animation: number | undefined;

  const fail = (e: unknown) => {
    const message = e instanceof Error ? e.message : String(e);
    status.textContent = message;
    c.message(message);
  };
  const pause = () => {
    window.clearInterval(animation);
    animation = undefined;
    play.textContent = "Reproduzir";
  };
  const enable = () => {
    start.disabled = !allow.checked || !replace.checked || !!controller;
    stop.disabled = !controller;
    symbol.disabled = repeat.disabled = replace.disabled = load.disabled = !!controller;
    slider.disabled = last.disabled = cutoff.disabled = play.disabled = !!controller || !series.length;
  };
  const halt = () => {
    window.clearTimeout(timer);
    timer = undefined;
    controller?.abort();
    controller = undefined;
    replace.checked = false;
    pause();
    enable();
  };

  function paint() {
    const point = series[Number(slider.value)];
    stamp.textContent = point ? "Recepção " + point.time + " · origem " + point.sourceTime : "Sem eventos.";
    detail.textContent = point && input
      ? [input.symbol, input.venue, input.fixture ? "sintético" : input.source ?? "importado",
         "eventos " + point.index, "compra / venda " + point.book, "último " + point.last,
         "fase " + point.phase, "lacunas " + point.gaps, "IDs inferidos " + point.inferred].join(" · ")
      : "";
  }
  const refresh = () => {
    pause();
    series = [];
    try {
      input = c.read();
      if (input) {
        cached = JSON.stringify(input);
        series = marketSteps(input);
        slider.max = String(Math.max(0, series.length - 1));
        const end = input.as_of ? Date.parse(input.as_of) : Infinity;
        slider.value = String(Math.max(0, series.filter(r => Date.parse(r.time) <= end).length - 1));
      }
    } catch (e) { fail(e); }
    paint();
    enable();
  };
  const setCut = (all: boolean) => {
    pause();
    try {
      if (!input || !series.length) return;
      if (JSON.stringify(c.read()) !== cached) throw new Error("Os eventos mudaram. Selecione Ler eventos primeiro.");
      const updated = {...input};
      if (all) delete updated.as_of;
      else updated.as_of = series[Number(slider.value)].time;
      c.update(updated);
      refresh();
      c.message("Corte atualizado. Execute a análise para recalcular o livro e o volume.");
    } catch (e) { fail(e); }
  };
  const begin = async () => {
    if (controller || !allow.checked || !replace.checked || c.signal.aborted) return;
    const ticker = symbol.value.trim().toUpperCase();
    if (!ticker) return fail("Informe um símbolo.");
    let previous: Capture | undefined;
    let expected = "";
    try { expected = JSON.stringify(c.read()); } catch (e) { return fail(e); }
    let count = 0;
    pause();
    const task = new AbortController();
    controller = task;
    enable();
    const take = async () => {
      if (task.signal.aborted || c.signal.aborted) return;
      status.textContent = "Consultando livro e fita…";
      let waiting = true;
      try {
        const sample = await post<Capture>("/api/lab", {action: "capture", input: {
          symbol: ticker, depth: 5, limit: 40, retention_confirmed: true,
        }}, {}, {signal: task.signal});
        waiting = false;
        if (task.signal.aborted || c.signal.aborted) return;
        if (JSON.stringify(c.read()) !== expected) throw new Error("Gravação parada. A entrada mudou durante a captura.");
        const next = previous ? appendCapture(previous, sample) : sample;
        const serialized = JSON.stringify(next);
        if (new TextEncoder().encode(serialized).length > maxCaptureBytes)
          throw new Error("Limite de 150 KiB atingido. Os lotes anteriores permanecem no editor.");
        c.update(next);
        previous = next;
        expected = JSON.stringify(c.read());
        count++;
        refresh();
        status.textContent = (next.fixture ? "Dados sintéticos (DEMO3). " : "Dados reais via " + (next.source ?? "fonte") + ". ") +
          "Lotes capturados " + count + " · " + next.events.length + " eventos. Execute a análise para registrar esta versão.";
        if (repeat.checked && count < 30) timer = window.setTimeout(() => void take(), 3000);
        else halt();
      } catch (e) {
        if (task.signal.aborted || c.signal.aborted) return;
        if (waiting && previous && JSON.stringify(previous) === expected) {
          try {
            if (JSON.stringify(c.read()) === expected) {
              c.update({...previous, events: [...previous.events,
                {type: "disconnect", received_at: new Date().toISOString(), instrument: previous.instrument}]});
              refresh();
            }
          } catch { /* User editor changes always win. */ }
        }
        halt();
        fail(e);
      }
    };
    await take();
  };
  start.onclick = () => void begin();
  stop.onclick = () => { halt(); status.textContent = "Gravação parada. Execute a análise para registrar a versão."; };
  repeat.onchange = () => { start.textContent = repeat.checked ? "Gravar série" : "Capturar"; };
  allow.onchange = () => { if (!allow.checked) halt(); enable(); };
  replace.onchange = enable;
  load.onclick = refresh;
  slider.oninput = () => { pause(); paint(); };
  cutoff.onclick = () => setCut(false);
  last.onclick = () => setCut(true);
  play.onclick = () => {
    if (animation !== undefined) return pause();
    if (slider.value === slider.max) slider.value = "0";
    paint();
    play.textContent = "Pausar";
    animation = window.setInterval(() => {
      if (c.signal.aborted || slider.value === slider.max) return pause();
      slider.value = String(Number(slider.value) + 1);
      paint();
    }, 600);
  };
  c.signal.addEventListener("abort", halt, {once: true});
  const panel = el("section", {class: "lm-controls"},
    el("div", {class: "lm-row"}, el("b", {}, "Livro e fita"), symbol,
      el("label", {}, repeat, " Repetir a cada 3 s, até 30 lotes"), start, stop),
    el("div", {class: "lm-row"}, el("label", {}, allow, " A fonte permite retenção local"),
      el("label", {}, replace, " Substituir a entrada com a nova captura")),
    el("div", {}, "DEMO3 é sintético. Use PETR4 via MT5 ou HL-BTC.PERP. Fotografias não identificam posição na fila."),
    status, el("div", {class: "lm-row"}, load, play, slider, cutoff, last), stamp, detail);
  refresh();
  return panel;
}
