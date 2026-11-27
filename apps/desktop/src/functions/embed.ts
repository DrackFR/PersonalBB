// In-panel function host shared by RTN's output cards (routines.ts) and AIP's function blocks (aipanel.ts): renders a
// registered function into a body / tool pair owned by the caller, with a View of its own (not a panel), so it can be
// re-mounted (retail) and disposed without touching the panel around it. The caller decides what the embedded
// function's run() / link() may do; openCommand() is the usual answer for a click that asks to open a command.
import { registry } from "../command";
import { t } from "../format";
import { viewRefresh } from "../refresh";
import type { Badge, Ctx, ExportData, StatusInfo, View } from "../types";
import { toast } from "../ui";

export interface EmbedOpts {
  /** The id of the panel the host sits in (functions key their local state by it). */
  panelId: number;
  body: HTMLElement;
  tool: HTMLElement;
  status(s: StatusInfo): void;
  subtitle(s: string): void;
  /** The embedded function asks to run a command (a row click, SCREEN.OPEN…). */
  run(cmd: string): void;
  /** A link-group click; default: a toast pointing to the caller's own Open button. */
  link?(security: string): void;
}

export interface Embedded {
  /** The function's CSV exporter (setExport), if it set one. */
  readonly exporter: (() => ExportData) | null;
  /** The last status badge the function reported. */
  readonly badge: Badge | undefined;
  /** Render `ctx` (disposing the previous render first); resolves when render() returns. */
  mount(ctx: Ctx): Promise<void>;
  /** Abort the current render's signal without running its disposers (a step that timed out). */
  abort(): void;
  /** Abort and run the current render's disposers. */
  dispose(): void;
}

export function embedFunction(o: EmbedOpts): Embedded {
  let exporter: (() => ExportData) | null = null;
  let badge: Badge | undefined;
  let ctl = new AbortController();
  let disposers: (() => void)[] = [];
  const dispose = () => {
    ctl.abort();
    disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
    disposers = [];
  };
  const mount = (c: Ctx): Promise<void> => {
    dispose();
    ctl = new AbortController();
    const def = registry.get(c.fn);
    if (!def) return Promise.reject(new Error(t(`função desconhecida: ${c.fn}`, `unknown function: ${c.fn}`)));
    const view: View = {
      panelId: o.panelId, ctx: c, body: o.body, tool: o.tool, signal: ctl.signal,
      status: (s) => { badge = s.badge; o.status(s); },
      subtitle: (s) => o.subtitle(s),
      run: (x) => o.run(x),
      retail: (tails) => { void mount({ ...c, tails }); },
      link: (sec) => (o.link ? o.link(sec) : toast(t("Esta saída não tem grupo de vínculo — use Abrir", "This output has no link group — use Open"))),
      setExport: (fn) => { exporter = fn; },
      onDispose: (fn) => { disposers.push(fn); },
      every: viewRefresh(o.body, ctl.signal),
    };
    return Promise.resolve(def.render(view));
  };
  return {
    get exporter() { return exporter; },
    get badge() { return badge; },
    mount,
    abort: () => ctl.abort(),
    dispose,
  };
}

/** Open a command in a new panel of the main window (the shell's open-panel event, shared with ASK); in a popped-out
 *  window, a tab of this panel when `openTab` is given, else a toast with the command to type. */
export function openCommand(cmd: string, ctx?: Ctx, openTab?: (ctx: Ctx) => void) {
  const d: { command: string; where: "new"; avoid: number[]; handled?: boolean } = { command: cmd, where: "new", avoid: [] };
  window.dispatchEvent(new CustomEvent("pbb:ask-open", { detail: d }));  // functions/ai.ts ASK_OPEN_EVENT, main.ts listener
  if (d.handled) return;
  if (ctx && openTab) openTab(ctx);
  else toast(t(`Digite ${cmd} na barra de comando`, `Type ${cmd} in the command bar`));
}
