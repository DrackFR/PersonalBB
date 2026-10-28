import "./styles.css";
import "./functions";
import { api } from "./api";
import { registry } from "./command";
import { applyFonts } from "./fonts";
import { t } from "./format";
import { GROUPS, PanelManager, VIEWS, type ViewDef } from "./panels";
import { history, load, save, settings } from "./state";
import { openMenu } from "./menus";
import { startAlertBadge } from "./functions/alerts";
import { startSaltBadge } from "./functions/tools";
import { el, fill, toast } from "./ui";
import { licenseGate, session, signOut } from "./login";

const cmd = document.getElementById("cmd") as HTMLInputElement;
const suggest = document.getElementById("suggest") as HTMLUListElement;
const groupsEl = document.getElementById("groups")!;
const layoutsEl = document.getElementById("layouts")!;
const statusbar = document.getElementById("statusbar")!;
const viewsEl = document.getElementById("views")!;
const clockEl = document.getElementById("clock")!;
const viewTitle = document.getElementById("viewtitle")!;
const userViews: Record<string, ViewDef> = load("pbb.views", {});
let currentView: string = load("pbb.view", "Main");

let health: { ok: boolean; mode?: string; universe?: { tickers: string } } = { ok: false };

document.documentElement.dataset.theme = settings.theme;
applyFonts();

// A popped-out panel opens this same app with ?solo=<token>: one panel, no Launchpad chrome.
const solo = new URLSearchParams(location.search).get("solo");
if (solo) document.body.classList.add("solo");

// Installed copies ask for username + personal key once per computer (the worker decides whether it is required).
licenseGate().then(() => paintChrome());

let ready = false;
const mgr = new PanelManager(document.getElementById("grid")!, () => ready && paintChrome(), solo);
ready = true;

function paintChrome() {
  const g = mgr.active?.s.group ?? null;
  groupsEl.replaceChildren(...[...GROUPS, null].map((x) =>
    el("button", {
      class: `chip ${g === x ? "on" : ""}`, "data-g": x ?? "",
      style: x ? { background: `var(--g-${x.toLowerCase()})` } : { background: "#444", color: "#ccc" },
      title: t("Grupo do painel ativo", "Active panel group"),
      onclick: () => mgr.run(`GROUP ${x ?? "-"}`),
    }, x ?? "·")));
  const all = { ...VIEWS, ...userViews };
  viewsEl.replaceChildren(...Object.keys(all).map((name) =>
    el("button", { class: `chip ${name === currentView ? "on" : ""}`, title: t("Abrir view", "Open view"),
                   onclick: () => openView(name) }, name)));
  viewTitle.textContent = solo ? t("Painel destacado", "Popped-out panel") : `Launchpad - ${currentView}`;
  if (solo && mgr.active?.s.ctx) document.title = `${mgr.active.s.ctx.security ? `${mgr.active.s.ctx.security} ` : ""}${mgr.active.s.ctx.fn} — PersonalBB`;
  const layouts: [string, typeof settings.layout][] = [["2×2", "2x2"], ["1+2", "1p2"], ["3", "3x1"], ["1", "1"], ["Auto", "auto"]];
  layoutsEl.replaceChildren(
    el("button", { class: "chip", id: "newpanel", title: t("Novo painel (NEW · NEW WIN)", "New panel (NEW · NEW WIN)"),
                   onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
                     { label: t("Novo painel", "New panel"), run: () => mgr.addPanel("grid") },
                     { label: t("Novo painel em janela", "New panel in a window"), run: () => mgr.addPanel("window") },
                   ]) }, "＋"),
    ...layouts.map(([label, l]) =>
      el("button", { class: `chip ${settings.layout === l ? "on" : ""}`,
                     title: l === "auto" ? t("Todos os painéis em grade automática", "All panels in an automatic grid") : `LAYOUT ${label}`,
                     onclick: () => mgr.setLayout(l) }, label)),
    ...(session?.signed_in ? [el("button", { class: "chip", title: t("Conta neste computador", "Account on this computer"),
                       onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
                         ...(session?.role === "admin" ? [{ label: t("Usuários e chaves (USERS)", "Users and keys (USERS)"), run: () => mgr.run("USERS") }] : []),
                         { label: t("Sair (log off)", "Sign out"), run: () => signOut() },
                       ]) }, `👤 ${session.display_name || session.username}`)] : []));
  paintStatus();
}

function openView(name: string) {
  const v = userViews[name] ?? VIEWS[name];
  if (!v) return;
  currentView = name;
  save("pbb.view", name);
  mgr.applyView(v);
  paintChrome();
}

document.getElementById("saveview")!.addEventListener("click", () => {
  const name = prompt(t("Nome da view:", "View name:"), currentView in VIEWS ? "" : currentView)?.trim();
  if (!name) return;
  userViews[name] = mgr.snapshot();
  save("pbb.views", userViews);
  currentView = name;
  save("pbb.view", name);
  toast(t(`View “${name}” salva`, `View “${name}” saved`));
  paintChrome();
});

function tick() {
  clockEl.textContent = new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(new Date());
}
tick();
setInterval(tick, 1000);

// Unread filing alerts (ALRT) for the W lists, polled every 60 s; the main window only.
let alertCount = 0;
if (!solo) startAlertBadge((n) => { alertCount = n; paintStatus(); });
// Triggered price/news alerts (SALT) not yet seen.
let saltCount = 0;
if (!solo) startSaltBadge((n) => { saltCount = n; paintStatus(); });

function paintStatus() {
  const now = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", {
    timeZone: settings.tz, hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit",
  }).format(new Date());
  fill(statusbar,
    el("span", {}, el("span", { class: `dot ${health.ok ? "ok" : "bad"}` }),
      health.ok ? `worker · ${health.mode}` : t("worker offline — exibindo cache do navegador", "worker offline")),
    health.universe ? el("span", {}, t("cadastro CVM: ", "CVM registry: ") + health.universe.tickers) : null,
    el("span", {}, `${t("painel", "panel")} ${mgr.active?.s.id ?? ""}`),
    alertCount ? el("span", { class: "alrt-badge", title: t("Novos fatos relevantes / 8-K das suas listas — clique para ver", "New material facts / 8-Ks for your lists — click to view"),
                              onclick: () => mgr.run("ALRT NL") }, `ALRT ${alertCount}`) : null,
    saltCount ? el("span", { class: "alrt-badge", title: t("Alertas de preço/notícia disparados e não vistos — clique para ver", "Price/news alerts triggered and not seen — click to view"),
                             onclick: () => mgr.run("SALT") }, `SALT ${saltCount}`) : null,
    el("span", { class: "sp" }, "Ctrl+K · F1 · Alt+← · Ctrl+1–9"),
    el("span", {}, settings.lang === "en" ? "en-US" : "pt-BR"),
    el("span", {}, `${now} ${settings.tz === "America/Sao_Paulo" ? "BRT" : settings.tz}`),
  );
}

async function pollHealth() {
  try {
    health = await api("/api/health");
  } catch {
    health = { ok: false };
  }
  paintStatus();
}
pollHealth();
setInterval(pollHealth, 30000);

// ------------------------------------------------------------- autocomplete
interface Item { kind: string; value: string; desc: string }
let items: Item[] = [];
let sel = -1;
let seq = 0;

function closeSuggest() {
  suggest.hidden = true;
  items = [];
  sel = -1;
}

function paintSuggest() {
  if (!items.length) return closeSuggest();
  suggest.hidden = false;
  suggest.replaceChildren(...items.map((it, i) =>
    el("li", { role: "option", "aria-selected": i === sel ? "true" : "false",
               onmousedown: (e: Event) => { e.preventDefault(); accept(i, true); } },
      el("span", { class: "k" }, it.kind), el("span", { class: "v" }, it.value), el("span", { class: "d" }, it.desc))));
}

async function updateSuggest() {
  const q = cmd.value.trim().toUpperCase();
  const mine = ++seq;
  if (q.length < 1) {
    items = history.slice(0, 8).map((h) => ({ kind: t("recente", "recent"), value: h, desc: "" }));
    sel = -1;
    return paintSuggest();
  }
  const words = q.split(/\s+/);
  const last = words[words.length - 1];
  const prefix = words.slice(0, -1).join(" ");
  const join = (v: string) => (prefix ? `${prefix} ${v}` : v);
  const out: Item[] = [];
  for (const d of registry.values()) {
    if (d.name.startsWith(last)) out.push({ kind: t("função", "function"), value: join(d.name), desc: t(...d.title) });
  }
  for (const h of history) if (h.startsWith(q) && h !== q) out.push({ kind: t("recente", "recent"), value: h, desc: "" });
  items = out.slice(0, 10);
  sel = -1;
  paintSuggest();
  if (last.length >= 2 && !last.startsWith(":")) {
    try {
      const res = await api<{ items: { ticker: string; name: string }[] }>(`/api/search?q=${encodeURIComponent(last)}`);
      if (mine !== seq) return;
      const secs = res.items.map((s) => ({ kind: t("ativo", "security"), value: join(s.ticker), desc: s.name ?? "" }));
      items = [...secs.slice(0, 8), ...out].slice(0, 14);
      paintSuggest();
    } catch {
      /* worker offline: functions/history only */
    }
  }
}

function accept(i: number, execute = false) {
  const it = items[i];
  if (!it) return;
  cmd.value = it.value + (execute ? "" : " ");
  if (execute) submit();
  else updateSuggest();
}

function submit() {
  const v = cmd.value.trim();
  closeSuggest();
  if (!v) return;
  mgr.run(v);
  cmd.value = "";
}

cmd.addEventListener("input", updateSuggest);
cmd.addEventListener("focus", updateSuggest);
cmd.addEventListener("blur", () => setTimeout(closeSuggest, 100));
cmd.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    if (!items.length) return;
    e.preventDefault();
    sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    paintSuggest();
  } else if (e.key === "Tab" && items.length) {
    e.preventDefault();
    accept(sel >= 0 ? sel : 0);
  } else if (e.key === "Enter") {
    e.preventDefault();
    if (sel >= 0) accept(sel, true);
    else submit();
  } else if (e.key === "Escape") {
    if (cmd.value || !suggest.hidden) {
      cmd.value = "";
      closeSuggest();
    } else {
      mgr.active.bodyEl.focus();
    }
  }
});

// ------------------------------------------------------------- global keys
document.addEventListener("keydown", (e) => {
  const inField = e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement || e.target instanceof HTMLTextAreaElement;
  if ((e.ctrlKey && e.key.toLowerCase() === "k") || e.key === "F2" || (!inField && e.key === "/")) {
    e.preventDefault();
    cmd.focus();
    cmd.select();
  } else if (e.key === "F1") {
    e.preventDefault();
    mgr.run(`HELP ${mgr.active.s.ctx?.fn ?? ""}`);
  } else if (e.altKey && e.key === "ArrowLeft") {
    e.preventDefault();
    mgr.active.goBack();
  } else if (e.ctrlKey && !e.shiftKey && /^[1-9]$/.test(e.key)) {
    e.preventDefault();
    mgr.activateIndex(Number(e.key) - 1);
  } else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "e") {
    e.preventDefault();
    mgr.active.exportCsv();
  } else if (!inField && !e.ctrlKey && !e.altKey && !e.metaKey && /^[a-zA-Z]$/.test(e.key)) {
    // Typing anywhere starts a command, like a terminal.
    cmd.focus();
  }
});

setInterval(paintStatus, 30000);
paintChrome();
cmd.focus();
