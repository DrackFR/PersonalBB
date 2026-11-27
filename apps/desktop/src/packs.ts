// Packs UI (worker packs.py, OB-0.3): the install card a function shows instead of rendering while a pack it needs is
// missing, and the pack rows of SOURCES. Nothing is downloaded or installed without a click; PyPI needs a second,
// explicit confirmation naming pypi.org. Pure decisions live in packs-logic.ts.
import "./packs.css";
import { api, post } from "./api";
import { t } from "./format";
import { el, toast } from "./ui";
import { chooseSource, isReady, missingPacks, type PackInfo, type PacksStatus } from "./packs-logic";

export { isPackMissing, packOf, missingPacks, chooseSource } from "./packs-logic";
export type { PackInfo, PacksStatus } from "./packs-logic";

const TTL_MS = 3000;
let cache: { at: number; p: Promise<PacksStatus> } | null = null;

/** GET /api/packs, cached for ~3 s (force = skip the cache); installs and removals invalidate it. */
export function packStatus(force = false): Promise<PacksStatus> {
  if (!force && cache && Date.now() - cache.at < TTL_MS) return cache.p;
  const p = api<PacksStatus>("/api/packs");
  cache = { at: Date.now(), p };
  p.catch(() => { if (cache?.p === p) cache = null; });
  return p;
}
export const invalidatePacks = () => { cache = null; };

/** Missing packs for a function's `needs` (dependencies first). An unreachable or older worker blocks nothing. */
export async function missingFor(needs: string[]): Promise<string[]> {
  try {
    return missingPacks(needs, (await packStatus()).packs);
  } catch {
    return [];
  }
}

type CardView = { body: HTMLElement; signal?: AbortSignal };
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const mb = (n: number | null | undefined) => {
  if (n == null) return "?";
  if (n < 1) return `${Math.round(n * 1000)} kB`;
  return `${n.toFixed(n >= 100 ? 0 : 1)} MB`;
};

/** The install card for `packId` (or, when it requires another missing pack, for that one first). `onReady` runs once
 *  the requested pack is usable, so the caller re-renders the function. */
export async function showPackCard(view: CardView, packId: string, onReady: () => void): Promise<void> {
  const gone = () => view.signal?.aborted === true || !view.body.isConnected;
  let st: PacksStatus;
  try {
    st = await packStatus(true);
  } catch (e) {
    view.body.replaceChildren(el("div", { class: "err", role: "alert" }, String((e as Error).message)));
    return;
  }
  if (gone()) return;
  const target = missingPacks([packId], st.packs)[0];
  if (!target) return onReady();
  const pack = st.packs.find((p) => p.id === target)!;
  view.body.replaceChildren(packCard(st, pack, {
    wanted: target !== packId ? st.packs.find((p) => p.id === packId) : undefined,
    onDone: () => void showPackCard(view, packId, onReady),
    gone,
  }));
}

interface CardOpts { wanted?: PackInfo; onDone: () => void; gone: () => boolean; compact?: boolean }

/** One pack as a card: description, libraries, sizes, source and the Install action; also used inside SOURCES. */
export function packCard(st: PacksStatus, p: PackInfo, o: CardOpts): HTMLElement {
  const root = el("div", { class: "pk-card" });
  const msg = el("div", { class: "pk-msg", "aria-live": "polite" });
  const actions = el("div", { class: "pk-actions" });
  const logBox = el("pre", { class: "pk-log" });
  const src = chooseSource(st, p);
  const title = t(...p.title);

  const libs = el("table", { class: "pk-libs" },
    el("tr", {}, el("th", {}, t("Biblioteca", "Library")), el("th", {}, t("Versão", "Version")), el("th", {}, t("Licença", "Licence"))),
    ...p.dists.map((d) => el("tr", {}, el("td", {}, d.name), el("td", {}, d.installed ?? d.version), el("td", {}, d.license))));

  root.append(
    el("div", { class: "pk-title" }, title, el("span", { class: `pk-state pk-${p.status}` }, statusText(p.status))),
    ...(o.wanted ? [el("div", { class: "pk-note" }, t(`${t(...o.wanted.title)} precisa primeiro deste pacote.`,
      `${t(...o.wanted.title)} needs this pack first.`))] : []),
    el("div", { class: "pk-enables" }, t("Habilita: ", "Enables: "), t(...p.enables)),
    ...(o.compact ? [] : [libs]),
    el("div", { class: "pk-sizes" },
      t(`Download ≈ ${mb(p.size_mb.download)} · em disco ≈ ${mb(p.size_mb.disk)}`, `Download ≈ ${mb(p.size_mb.download)} · on disk ≈ ${mb(p.size_mb.disk)}`),
      p.disk_mb != null ? t(` · instalado: ${mb(p.disk_mb)}`, ` · installed: ${mb(p.disk_mb)}`) : ""),
    el("div", { class: "pk-source" }, sourceText(src.kind)),
    msg, logBox, actions);

  const setLog = (job: PackInfo["job"]) => { logBox.textContent = (job?.log ?? []).slice(-12).join("\n"); logBox.hidden = !job?.log?.length; };
  logBox.hidden = true;

  const showButtons = (error?: string) => {
    msg.textContent = error ?? "";
    msg.className = error ? "pk-msg pk-err" : "pk-msg";
    actions.replaceChildren();
    if (src.kind === "none") {
      msg.textContent = src.reason || t("Instalação automática indisponível neste ambiente.", "Automatic install is not available here.");
      return;
    }
    const go = () => (src.kind === "pypi" ? confirmPypi() : void start("wheelhouse"));
    actions.append(el("button", { class: "btn primary", onclick: go },
      error ? t("Tentar de novo", "Retry") : p.status === "outdated" ? t("Atualizar", "Update") : t("Instalar", "Install")));
  };

  const confirmPypi = () => {
    actions.replaceChildren(
      el("div", { class: "pk-warn" }, t(
        `O instalador não traz este pacote. Ele será baixado de pypi.org (≈ ${mb(p.size_mb.download)}), com verificação de hash.`,
        `This pack is not bundled with the installer. It will be downloaded from pypi.org (≈ ${mb(p.size_mb.download)}), hash-checked.`)),
      el("button", { class: "btn primary", onclick: () => void start("pypi") }, t("Confirmar download de pypi.org", "Confirm download from pypi.org")),
      el("button", { class: "btn", onclick: () => showButtons() }, t("Cancelar", "Cancel")));
  };

  const start = async (source: "wheelhouse" | "pypi") => {
    actions.replaceChildren();
    msg.className = "pk-msg";
    msg.textContent = t("Instalando…", "Installing…");
    try {
      const body: Record<string, unknown> = { pack: p.id, confirm: true, source };
      if (source === "pypi") body.confirm_host = "pypi.org";
      await post("/api/packs/install", body);
      invalidatePacks();
      await poll();
    } catch (e) {
      showButtons(String((e as Error).message));
    }
  };

  const poll = async () => {
    for (;;) {
      await sleep(1500);
      if (o.gone()) return;
      let cur: PackInfo | undefined;
      try {
        cur = (await packStatus(true)).packs.find((x) => x.id === p.id);
      } catch (e) {
        msg.textContent = String((e as Error).message);
        continue;
      }
      if (!cur) return;
      setLog(cur.job);
      if (cur.job?.state === "error" || cur.status === "error") return showButtons(cur.job?.error ?? t("A instalação falhou.", "The install failed."));
      if (cur.job?.state === "running" || cur.status === "installing") { msg.textContent = t("Instalando…", "Installing…"); continue; }
      if (isReady(cur) || cur.job?.state === "done") {
        toast(t(`${title}: pacote instalado`, `${title}: pack installed`));
        return o.onDone();
      }
      return showButtons();
    }
  };

  if (p.status === "installing" || p.job?.state === "running") {
    msg.textContent = t("Instalando…", "Installing…");
    setLog(p.job);
    void poll();
  } else if (p.status === "error" || p.job?.state === "error") {
    showButtons(p.job?.error ?? t("A última instalação falhou.", "The last install failed."));
  } else if (!o.compact || p.status !== "installed") {
    showButtons();
  }
  return root;
}

function statusText(s: string): string {
  const m: Record<string, [string, string]> = {
    installed: ["instalado", "installed"], system: ["no Python do sistema", "in system Python"], outdated: ["desatualizado", "outdated"],
    missing: ["não instalado", "not installed"], installing: ["instalando", "installing"], error: ["erro", "error"], broken: ["danificado", "broken"] };
  return m[s] ? t(...m[s]) : s;
}

function sourceText(k: "wheelhouse" | "pypi" | "none"): string {
  if (k === "wheelhouse") return t("Fonte: pacotes que acompanham o instalador (offline).", "Source: wheels bundled with the installer (offline).");
  if (k === "pypi") return t("Fonte: pypi.org (será pedida uma segunda confirmação).", "Source: pypi.org (a second confirmation will be asked).");
  return t("Fonte: indisponível.", "Source: unavailable.");
}

/** The Packs section of SOURCES: status per pack, versions, disk used, Install / Update / Remove (with a confirm step).
 *  Null when the worker has no /api/packs (older worker). */
export async function packsSection(onChange: () => void, signal?: AbortSignal): Promise<HTMLElement | null> {
  let st: PacksStatus;
  try {
    st = await packStatus(true);
  } catch {
    return null;
  }
  const box = el("div", { class: "pk-sec" });
  box.append(el("div", { class: "sect" }, t("Pacotes opcionais (bibliotecas Python)", "Optional packs (Python libraries)")));
  if (!st.install_supported) box.append(el("div", { class: "note" }, st.reason ?? t("Instalação automática indisponível neste ambiente.", "Automatic install is not available here.")));
  for (const p of st.packs) {
    const row = el("div", { class: "pk-row" });
    const own = el("span", { class: "pk-rm" });
    const gone = () => signal?.aborted === true || !row.isConnected;
    row.append(packCard(st, p, { onDone: () => { invalidatePacks(); onChange(); }, gone, compact: true }));
    if (p.status === "installed" || p.status === "broken" || p.status === "outdated") {
      const reset = () => own.replaceChildren(el("button", { class: "btn", onclick: ask }, t("Remover", "Remove")));
      const ask = () => own.replaceChildren(
        el("span", { class: "pk-warn" }, t(`Remover ${t(...p.title)} (${mb(p.disk_mb)})?`, `Remove ${t(...p.title)} (${mb(p.disk_mb)})?`)),
        el("button", { class: "btn", onclick: () => void remove() }, t("Confirmar remoção", "Confirm removal")),
        el("button", { class: "btn", onclick: reset }, t("Cancelar", "Cancel")));
      const remove = async () => {
        try {
          const r = await post<{ removed: boolean; pending_restart?: boolean; cleanup_pending?: boolean }>("/api/packs/remove", { pack: p.id, confirm: true });
          invalidatePacks();
          toast(r.pending_restart
            ? t("Remoção pendente: termina ao reiniciar o serviço de dados", "Removal pending: completes when the data service restarts")
            : r.cleanup_pending
              ? t("Pacote removido; o espaço em disco é liberado ao reiniciar o serviço de dados (arquivos em uso)",
                  "Pack removed; the disk space is freed when the data service restarts (files in use)")
              : t("Pacote removido", "Pack removed"));
          onChange();
        } catch (e) {
          own.replaceChildren(el("span", { class: "pk-err" }, String((e as Error).message)));
        }
      };
      reset();
      row.append(own);
    }
    box.append(row);
  }
  return box;
}
