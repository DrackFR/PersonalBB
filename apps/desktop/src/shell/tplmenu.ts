// "New from template" (workspace templates by task, wstemplates.ts): the popup of the workspace tab strip's `+`, the
// gallery's template cards and the `TEMPLATE` / `TPL` command all end here. The popup is a kit `.menu` with a small
// inline ticker field (the command line's own security resolution: wstemplates.ts resolveSecurity, with a live preview
// of what the text becomes) above the templates by task and the desk presets: pick a template, type the ticker (templates that need none ignore
// it), Enter or click. Applying creates a NEW workspace through the host (main.ts stores it under a free name and opens
// its tab); the workspace that was open is stored as it is and never overwritten.
import "./tplmenu.css";
import { t } from "../format";
import { closeMenu } from "../menus";
import type { ViewDef } from "../panels";
import { el, toast } from "../ui";
import { expand, findTemplate, parseTpl, resolveSecurity, templateFns, templateNames, ALL_TEMPLATES, BLOOMBERG_PRESETS, type Template } from "../wstemplates";

export interface TemplateHost {
  /** A popped-out window holds one panel: no workspaces there. */
  solo: boolean;
  /** Names of every workspace (built-in and the user's). */
  taken(): ReadonlySet<string>;
  /** Store the open workspace, save `view` as a new user workspace `name` and open it in a new tab. */
  create(name: string, view: ViewDef): void;
  /** A new empty workspace (the menu's first row). */
  newEmpty(): void;
  /** The active panel's security, offered as the ticker. */
  activeSecurity(): string | undefined;
  /** "Criar com IA": hand this request to ASK, which builds the screen with its own tools (and asks for a key or
   *  consent first when there is none). Absent: the menu has no AI row. */
  askAi?(request: string): void;
}

export interface Templates {
  /** The popup under `anchor` (null: near the top of the window); `only`: just that template (a prompt). */
  openMenu(anchor: HTMLElement | null, opts?: { only?: Template; message?: string }): void;
  /** Open a template by key (gallery card): without a needed ticker it asks for one. */
  open(key: string): void;
  /** The command `TEMPLATE | TPL | MODELO [<name> [ticker]]` (words as parsed: upper-case). */
  command(args: string[]): void;
}

export function createTemplates(host: TemplateHost): Templates {
  let current: { node: HTMLElement; anchor: HTMLElement | null; off: () => void } | null = null;

  function close() {
    if (!current) return;
    const { node, off } = current;
    current = null;
    off();
    node.remove();
  }

  /** Build the workspace and hand it over; false when the template cannot be applied. */
  function apply(tpl: Template, security: string): boolean {
    if (host.solo) { toast(t("Abra workspaces na janela principal", "Open workspaces from the main window")); return false; }
    let ex: ReturnType<typeof expand>;
    try { ex = expand(tpl, { security: security || undefined, taken: host.taken() }); } catch { return false; }
    if (!ex.view.panels.length) { toast(t("Nenhuma função deste modelo está disponível", "None of this template's functions is available")); return false; }
    host.create(ex.name, ex.view);
    const n = ex.view.panels.length;
    toast(t(`“${ex.name}” criado — ${n} painéis ligados no grupo A`, `“${ex.name}” created — ${n} panels linked in group A`) +
      (ex.dropped.length ? t(` · sem função: ${ex.dropped.join(", ")}`, ` · not available: ${ex.dropped.join(", ")}`) : ""), ex.dropped.length ? 6000 : 3500);
    return true;
  }

  function openMenu(anchor: HTMLElement | null, opts: { only?: Template; message?: string } = {}) {
    if (host.solo) return void toast(t("Abra workspaces na janela principal", "Open workspaces from the main window"));
    const reopen = current !== null && current.anchor === anchor && anchor !== null && !opts.only;
    close();
    closeMenu();
    if (reopen) return;
    const list = opts.only ? [opts.only] : ALL_TEMPLATES;
    let sel = 0;

    const input = el("input", { class: "field sm tpl-in", type: "text", spellcheck: "false", autocomplete: "off",
                                placeholder: t("Ativo — ex.: PETR4, AAPL US", "Security — e.g. PETR4, AAPL US"),
                                "aria-label": t("Ativo do modelo", "Template security"), value: host.activeSecurity() ?? "" }) as HTMLInputElement;
    const res = el("div", { class: "tpl-res", "aria-live": "polite" });
    const rows = list.map((tpl, i) => el("div", {
      role: "menuitem", class: "tpl-row", "data-tpl": tpl.key, title: t(...tpl.blurb),
      onmousedown: (e: Event) => { e.preventDefault(); go(i); },
      onmousemove: () => { if (sel !== i) mark(i); },
    },
      el("span", { class: "tx" }, el("span", { class: "tpl-name" }, t(...tpl.label)), el("span", { class: "tpl-fns" }, templateFns(tpl).join(" · "))),
      el("span", { class: "tpl-tag" }, tpl.needsSecurity ? t("ativo", "ticker") : t("sem ativo", "no ticker"))));

    // "Criar com IA" (SEN-3): the screen described in plain words; ASK builds it (open_workspace / build_panel).
    const aiIn = el("input", { class: "field sm tpl-in tpl-ai-in", type: "text", spellcheck: "false", autocomplete: "off",
                               placeholder: t("Descreva a tela — ex.: bancos brasileiros, juros e câmbio", "Describe the screen — e.g. Brazilian banks, rates and FX"),
                               "aria-label": t("Descrição da tela para a IA criar", "Description of the screen for the AI to build") }) as HTMLInputElement;
    const aiGo = () => {
      const want = aiIn.value.trim();
      if (!want) return aiIn.focus();
      close();
      host.askAi!(t(`Monte uma tela nova (workspace) para: ${want}. Escolha os painéis e o layout e abra-a em uma nova aba.`,
                    `Build a new screen (workspace) for: ${want}. Choose the panels and the layout and open it in a new tab.`));
    };
    aiIn.addEventListener("keydown", (e) => {
      if (e.key === "Escape") return;  // the menu closes
      e.stopPropagation();             // Enter and the arrows belong to this field, not to the template list
      if (e.key === "Enter") { e.preventDefault(); aiGo(); }
    });

    function say(text: string, kind: "" | "ok" | "err" = "") {
      res.className = `tpl-res${kind ? ` ${kind}` : ""}`;
      res.textContent = text;
    }
    /** The live preview: what the typed text resolves to, for the templates that use it. */
    function preview() {
      const text = input.value.trim();
      if (!text) return say(t("Ativo para os modelos que usam um; macro e carteira não precisam.", "A security for the templates that use one; macro and portfolio need none."));
      const r = resolveSecurity(text);
      say(r.ok ? `→ ${r.label}` : r.message, r.ok ? "ok" : "err");
    }
    function mark(i: number) {
      sel = i;
      rows.forEach((n, k) => { n.classList.toggle("sel", k === i); n.setAttribute("aria-selected", String(k === i)); });
    }
    function go(i: number) {
      const tpl = list[i]!;
      mark(i);
      let security = "";
      if (tpl.needsSecurity) {
        const r = resolveSecurity(input.value);
        if (!r.ok) { say(r.message, "err"); input.focus(); input.select(); return; }
        security = r.security;
      }
      if (apply(tpl, security)) close();
    }

    const node = el("div", { class: "menu plain tpl-menu", role: "dialog", "aria-label": t("Novo workspace a partir de um modelo", "New workspace from a template") },
      ...(opts.only || !host.askAi ? [] : [
        el("p", { class: "mhead" }, t("CRIAR COM IA", "BUILD WITH AI")),
        el("div", { class: "tpl-tk tpl-ai" }, el("div", { class: "tpl-ai-row" }, aiIn,
          el("button", { type: "button", class: "btn primary sm", onmousedown: (e: Event) => e.preventDefault(), onclick: aiGo }, t("Criar", "Build"))),
          el("div", { class: "tpl-res" }, t("O ASK escolhe os painéis, monta o layout e abre numa aba nova; você ajusta depois.",
                                            "ASK picks the panels, builds the layout and opens it in a new tab; you adjust it afterwards."))),
        el("hr"),
      ]),
      ...(opts.only ? [] : [
        el("p", { class: "mhead" }, t("NOVO WORKSPACE", "NEW WORKSPACE")),
        el("div", { role: "menuitem", class: "tpl-empty", onmousedown: (e: Event) => { e.preventDefault(); close(); host.newEmpty(); } },
          el("span", { class: "tx" }, t("Novo workspace vazio", "New empty workspace"))),
        el("hr"),
      ]),
      el("p", { class: "mhead" }, opts.only ? t(...opts.only.label) : t("A PARTIR DE UM MODELO", "FROM A TEMPLATE")),
      el("div", { class: "tpl-tk" }, input, res),
      ...rows.flatMap((r, i) => (!opts.only && list[i] === BLOOMBERG_PRESETS[0] ? [el("p", { class: "mhead" }, t("MESAS PRONTAS", "DESK PRESETS")), r] : [r])),
      opts.only ? el("div", { class: "tpl-act" },
        el("button", { type: "button", class: "btn sm", onclick: close }, t("Cancelar", "Cancel")),
        el("button", { type: "button", class: "btn primary sm", onclick: () => go(0) }, t("Criar workspace", "Create workspace"))) : null);

    input.addEventListener("input", preview);
    node.addEventListener("keydown", (e) => {
      e.stopPropagation(); // the shell's "type anywhere" and shortcuts must not see these keys
      if (e.key === "Escape") { e.preventDefault(); close(); }
      else if (e.key === "Enter") { e.preventDefault(); go(sel); }
      else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        mark((sel + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length);
      }
    });
    const outside = (e: MouseEvent) => {
      const tg = e.target as Node;
      if (!node.contains(tg) && !(anchor && anchor.contains(tg))) close();
    };
    document.addEventListener("mousedown", outside, true);
    const off = () => { document.removeEventListener("mousedown", outside, true); anchor?.classList.remove("open"); };

    document.body.append(node);
    if (anchor) {
      const r = anchor.getBoundingClientRect();
      const minTop = document.getElementById("titlebar")?.getBoundingClientRect().bottom ?? 0;
      node.style.left = `${Math.max(4, Math.min(r.left, innerWidth - node.getBoundingClientRect().width - 4))}px`;
      node.style.top = `${Math.max(minTop, r.bottom + 4)}px`;
      anchor.classList.add("open");
    } else {
      node.style.left = `${Math.max(4, (innerWidth - node.getBoundingClientRect().width) / 2)}px`;
      node.style.top = "96px";
    }
    node.style.maxHeight = `${innerHeight - parseFloat(node.style.top) - 8}px`;
    node.style.overflowY = "auto";
    current = { node, anchor, off };
    mark(0);
    if (opts.message) say(opts.message, "err");
    else preview();
    input.focus();
    input.select();
  }

  const open = (key: string) => {
    const tpl = findTemplate(key);
    if (!tpl) return;
    if (!tpl.needsSecurity) return void apply(tpl, "");
    openMenu(null, { only: tpl });
  };

  function command(args: string[]) {
    const p = parseTpl(args);
    if (p.kind === "menu") return openMenu(document.querySelector<HTMLElement>(".wst-add"));
    if (p.kind === "unknown") return void toast(t(`Modelo desconhecido: ${p.word}. Modelos: ${templateNames()}`, `Unknown template: ${p.word}. Templates: ${templateNames()}`), 7000);
    if (p.kind === "ask") return openMenu(null, { only: p.tpl, message: p.message });
    apply(p.tpl, p.security);
  }

  return { openMenu, open, command };
}
