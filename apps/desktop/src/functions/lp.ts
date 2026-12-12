// LP (Launchpad) and BLP: the command line sends them to the shell (panels.ts run → main.ts, launcher.ts), so this screen
// shows only where LP was stored inside a panel: what it does, and buttons that do it.
import { register } from "../command";
import { t } from "../format";
import { el } from "../ui";

register({
  name: "LP",
  aliases: ["BLP"],
  title: ["Launchpad", "Launchpad"],
  tails: ["OPEN", "OFF", "LAUNCHER"],
  usage: "LP [OPEN|OFF|<comando>]",
  examples: ["LP", "LP PETR4 GP", "BLP", "LP OFF"],
  help: ["Abre o Launcher, uma janela própria fora do terminal que abre cada componente em uma janela solta; LP <comando> abre só aquele componente, BLP a função ativa.",
         "Opens the Launcher, a window of its own outside the terminal that opens each component as a loose window; LP <command> opens just that component, BLP the active function."],
  render(v) {
    const send = (detail: { act: string; cmd?: null }) => window.dispatchEvent(new CustomEvent("pbb:launchpad", { detail }));
    const btn = (label: string, detail: { act: string; cmd?: null }, primary = false) => el("button", { type: "button", class: `btn${primary ? " primary" : ""}`, onclick: () => send(detail) }, label);
    v.body.replaceChildren(el("div", { class: "empty pempty" },
      el("div", {}, t("O Launcher é uma janela própria: cada componente aberto por ele é outra janela, livre em qualquer tela, mesmo com o terminal fechado.",
                      "The Launcher is a window of its own: every component it opens is another window, free on any screen, even with the terminal closed.")),
      el("div", { class: "ex" },
        btn(t("Abrir o Launcher (LP)", "Open the Launcher (LP)"), { act: "open" }, true),
        btn(t("Fechar o Launcher (LP OFF)", "Close the Launcher (LP OFF)"), { act: "close" }))));
    v.status({ source: "PersonalBB" });
  },
});
