// BQAP: share a published app with named colleagues and receive the apps they shared (docs/pbquant-sharing.md).
// The worker talks to the accounts server (pbq_share.py); access is by username, checked by the server for each
// download. A received app is someone else's code: it lands as a received project, reviewed and accepted before it is
// published and pinned here like the user's own apps.
import { ApiError, api, post } from "./api";
import { type PbqApp, type PbqProject, sizeText, stampText } from "./pbq-core";
import { type InboxShare, type MyShare, type ShareList, MAX_RECIPIENTS, inboxState, parseRecipients, recipientText } from "./pbq-share-core";
import { settings } from "./state";
import { t } from "./format";
import type { View } from "./types";
import { el, toast } from "./ui";

export interface ShareHooks {
  openApp: (a: PbqApp) => void;
  openProject: (pid: string) => void;
  pin: (a: PbqApp) => void;
  /** re-render the hub (after a publish, the new app joins the list) */
  reload: () => void;
}

const pt = () => settings.lang !== "en";

function errText(e: unknown): string {
  if (e instanceof ApiError) {
    const unknown = e.body?.unknown;
    if (Array.isArray(unknown) && unknown.length) return t(`Usuário(s) não encontrado(s): ${unknown.join(", ")}`, `User(s) not found: ${unknown.join(", ")}`);
    return (e.body?.error as string) || e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

/** Adds the Share button to each app row of `root` (li[data-app]) and the "Shared with you" section at its end. */
export async function mountSharing(v: View, root: HTMLElement, apps: PbqApp[], hooks: ShareHooks): Promise<void> {
  let list: ShareList, projects: PbqProject[];
  try {
    [list, projects] = await Promise.all([
      api<ShareList>("/api/pbq/shares", { signal: v.signal }),
      api<{ projects: PbqProject[] }>("/api/pbq/projects", { signal: v.signal }).then((r) => r.projects),
    ]);
  } catch (e) {
    if (v.signal.aborted) return;
    if (e instanceof ApiError && e.status === 404) return; // an older worker: no sharing
    const reason = e instanceof ApiError ? e.body?.reason : null;
    root.append(el("div", { class: "note info pbq-share-off" }, reason === "signed_out"
      ? t("Entre na sua conta PersonalBB para compartilhar apps com colegas e ver os que compartilharam com você.",
          "Sign in to your PersonalBB account to share apps with colleagues and see the ones shared with you.")
      : t(`Compartilhamento indisponível: ${errText(e)}`, `Sharing unavailable: ${errText(e)}`)));
    return;
  }
  if (v.signal.aborted) return;
  const mine = new Map(list.mine.filter((s) => s.app).map((s) => [s.app!, s]));
  for (const li of root.querySelectorAll<HTMLElement>("li.pbq-row[data-app]")) {
    const a = apps.find((x) => x.id === li.dataset.app);
    if (a) li.append(shareButton(a, mine.get(a.id) ?? null, li, list));
  }
  root.append(inboxSection(list, projects, apps, hooks));
}

// ------------------------------------------------------------------------------------------------ owner

function shareButton(a: PbqApp, share: MyShare | null, row: HTMLElement, list: ShareList): HTMLButtonElement {
  const label = share ? t(`Compartilhado com ${share.recipients.length}`, `Shared with ${share.recipients.length}`) : t("Compartilhar", "Share");
  const b = el("button", { type: "button", class: `btn sm ${share ? "" : "ghost "}pbq-sharebtn`, "aria-expanded": "false",
    title: t("Compartilhar com colegas autorizados", "Share with authorised colleagues"), "aria-label": `${label}: ${a.title}` }, label) as HTMLButtonElement;
  let form: HTMLElement | null = null;
  b.onclick = (e) => {
    e.stopPropagation();
    if (form) { form.remove(); form = null; b.setAttribute("aria-expanded", "false"); return; }
    form = shareForm(a, share, list, (s) => { share = s; b.textContent = s ? t(`Compartilhado com ${s.recipients.length}`, `Shared with ${s.recipients.length}`) : t("Compartilhar", "Share"); });
    row.after(form);
    b.setAttribute("aria-expanded", "true");
    form.querySelector("input")?.focus();
  };
  return b;
}

function shareForm(a: PbqApp, share: MyShare | null, list: ShareList, changed: (s: MyShare | null) => void): HTMLElement {
  const box = el("li", { class: "pbq-share" });
  const input = el("input", { type: "text", spellcheck: "false", autocomplete: "off", "aria-label": t("Usuários dos colegas", "Colleagues' usernames"),
    placeholder: t("usuários dos colegas, separados por vírgula (ex.: ana, bruno)", "colleagues' usernames, comma separated (e.g. ana, bruno)"),
    value: share ? share.recipients.map((r) => r.username).join(", ") : "" }) as HTMLInputElement;
  const msg = el("div", { class: "pbq-share-msg", role: "status", "aria-live": "polite" });
  const who = el("ul", { class: "pbq-share-who" });
  const paintWho = (s: MyShare | null) => who.replaceChildren(...(s ? s.recipients.map((r) => el("li", {}, recipientText(r, s.version, pt()))) : []));
  paintWho(share);
  const send = el("button", { type: "button", class: "btn sm primary" }, share ? t("Enviar versão atual", "Send current version") : t("Compartilhar", "Share")) as HTMLButtonElement;
  const withdraw = el("button", { type: "button", class: "btn sm ghost", hidden: !share }, t("Retirar o compartilhamento", "Withdraw the share")) as HTMLButtonElement;
  let armed = false;
  const busy = (on: boolean) => { send.disabled = on; withdraw.disabled = on; input.disabled = on; };
  send.onclick = async () => {
    const { names, bad } = parseRecipients(input.value, list.user);
    if (bad.length) return void msg.replaceChildren(el("span", { class: "neg" }, t(`Usuário inválido: ${bad.join(", ")}`, `Invalid username: ${bad.join(", ")}`)));
    if (!names.length) return void msg.replaceChildren(el("span", { class: "neg" }, t("Escreva o usuário de pelo menos um colega.", "Type at least one colleague's username.")));
    if (names.length > MAX_RECIPIENTS) return void msg.replaceChildren(el("span", { class: "neg" }, t(`No máximo ${MAX_RECIPIENTS} colegas.`, `At most ${MAX_RECIPIENTS} colleagues.`)));
    busy(true);
    msg.textContent = t("Enviando…", "Sending…");
    try {
      const r = await post<{ share: { id: string; version: number; bytes: number; recipients: MyShare["recipients"] } }>("/api/pbq/shares/send",
        { app: a.id, recipients: names, share: share?.id ?? null }, {}, { timeoutMs: 120_000 });
      share = { id: r.share.id, title: a.title, description: a.description, notebook: a.notebook, bytes: r.share.bytes, version: r.share.version,
                created_at: share?.created_at ?? null, updated_at: null, recipients: r.share.recipients, app: a.id };
      changed(share);
      paintWho(share);
      withdraw.hidden = false;
      send.textContent = t("Enviar versão atual", "Send current version");
      msg.replaceChildren(t(`Versão ${r.share.version} enviada (${sizeText(r.share.bytes)}). Os colegas a veem em BQAP → Compartilhados com você.`,
                            `Version ${r.share.version} sent (${sizeText(r.share.bytes)}). Colleagues see it in BQAP → Shared with you.`));
    } catch (e) {
      msg.replaceChildren(el("span", { class: "neg" }, errText(e)));
    } finally {
      busy(false);
    }
  };
  withdraw.onclick = async () => {
    if (!share) return;
    if (!armed) {
      armed = true;
      withdraw.textContent = t("Confirmar: ninguém mais poderá baixar", "Confirm: nobody can download it any more");
      return;
    }
    busy(true);
    try {
      await post("/api/pbq/shares/revoke", { id: share.id });
      share = null;
      changed(null);
      paintWho(null);
      withdraw.hidden = true;
      msg.textContent = t("Compartilhamento retirado. Cópias já recebidas continuam com quem as recebeu.", "Share withdrawn. Copies already received stay with whoever received them.");
    } catch (e) {
      msg.replaceChildren(el("span", { class: "neg" }, errText(e)));
    } finally {
      armed = false;
      withdraw.textContent = t("Retirar o compartilhamento", "Withdraw the share");
      busy(false);
    }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") send.click(); });
  box.append(
    el("div", { class: "pbq-share-row" }, input, send, withdraw),
    who, msg,
    el("p", { class: "pbq-share-note" }, t(
      "Vai a cópia publicada do app (não o projeto em edição). Só os colegas listados podem baixá-la; quem for retirado da lista perde o acesso. O app fica no servidor de contas do PersonalBB como enviado (sem criptografia de ponta a ponta): não inclua senhas nem dados que não possa compartilhar.",
      "What goes is the published copy of the app (not the project being edited). Only the listed colleagues can download it; anyone removed from the list loses access. The app is kept on the PersonalBB accounts server as sent (not end-to-end encrypted): do not include passwords or data you may not share.")));
  return box;
}

// ------------------------------------------------------------------------------------------------ recipient

function inboxSection(list: ShareList, projects: PbqProject[], apps: PbqApp[], hooks: ShareHooks): HTMLElement {
  const sec = el("section", { class: "pbq-inbox", "aria-label": t("Compartilhados com você", "Shared with you") },
    el("h3", { class: "pbq-inbox-h" }, t(`Compartilhados com você (${list.inbox.length})`, `Shared with you (${list.inbox.length})`)));
  if (!list.inbox.length) {
    sec.append(el("p", { class: "pbq-date" }, t("Nenhum app compartilhado com você ainda. Quando um colega compartilhar, ele aparece aqui.",
                                                 "No app shared with you yet. When a colleague shares one, it shows up here.")));
    return sec;
  }
  sec.append(el("ul", { class: "pbq-apps" }, ...list.inbox.map((s) => inboxRow(s, projects, apps, hooks))));
  return sec;
}

function inboxRow(s: InboxShare, projects: PbqProject[], apps: PbqApp[], hooks: ShareHooks): HTMLElement {
  const li = el("li", { class: "pbq-row pbq-inrow" });
  const msg = el("div", { class: "pbq-share-msg", role: "status", "aria-live": "polite" });
  const acts = el("div", { class: "pbq-acts" });
  const from = s.owner_display ? `${s.owner_display} (@${s.owner})` : `@${s.owner}`;
  const info = el("div", { class: "pbq-app pbq-static" },
    el("span", { class: "pbq-title" }, s.title),
    el("span", { class: "pbq-desc" }, s.description || t("Sem descrição.", "No description.")),
    el("span", { class: "pbq-date" }, t(`De ${from} · versão ${s.version} · ${sizeText(s.bytes)}${s.updated_at ? ` · ${stampText(s.updated_at)} UTC` : ""}`,
                                         `From ${from} · version ${s.version} · ${sizeText(s.bytes)}${s.updated_at ? ` · ${stampText(s.updated_at)} UTC` : ""}`)),
    msg);
  const btn = (label: string, cls: string, fn: () => Promise<void> | void) => {
    const b = el("button", { type: "button", class: `btn sm ${cls}` }, label) as HTMLButtonElement;
    b.onclick = async (e) => {
      e.stopPropagation();
      acts.querySelectorAll("button").forEach((x) => { (x as HTMLButtonElement).disabled = true; });
      try { await fn(); } catch (err) { msg.replaceChildren(el("span", { class: "neg" }, errText(err))); }
      finally { acts.querySelectorAll("button").forEach((x) => { (x as HTMLButtonElement).disabled = false; }); }
    };
    return b;
  };
  const receive = async () => {
    msg.textContent = t("Baixando…", "Downloading…");
    const r = await post<{ project: PbqProject; updated: boolean }>("/api/pbq/shares/receive", { id: s.id }, {}, { timeoutMs: 120_000 });
    const i = projects.findIndex((p) => p.id === r.project.id);
    if (i >= 0) projects[i] = r.project; else projects.push(r.project);
    s.project = r.project.id;
    s.installed_version = s.version;
    s.update = false;
    msg.textContent = r.updated
      ? t(`Atualizado para a versão ${s.version} (a anterior ficou num snapshot do projeto). Revise e aceite de novo.`, `Updated to version ${s.version} (the previous one is in a project snapshot). Review and accept it again.`)
      : t(`Recebido como o projeto “${r.project.id}”. Revise o código e aceite.`, `Received as the project “${r.project.id}”. Review the code and accept it.`);
    paint();
  };
  const acceptPublish = async (pid: string) => {
    await post("/api/pbq/projects/accept", { id: pid });
    const r = await post<{ app: PbqApp }>("/api/pbq/apps/publish", { project: pid, title: s.title, description: s.description });
    const p = projects.find((x) => x.id === pid);
    if (p) p.received = false;
    apps.push(r.app);
    toast(t(`“${r.app.title}” publicado: fixe no Launchpad pelo alfinete`, `“${r.app.title}” published: pin it to the Launchpad with the pin`), 5000);
    hooks.reload();
  };
  const leave = async () => {
    await post("/api/pbq/shares/revoke", { id: s.id });
    li.remove();
    toast(t("Removido da sua lista. O projeto recebido, se houver, continua com você.", "Removed from your list. The received project, if any, stays with you."), 5000);
  };
  function paint() {
    const st = inboxState(s, projects, apps);
    const remove = btn(t("Remover da lista", "Remove from the list"), "ghost", leave);
    switch (st.kind) {
      case "new":
        acts.replaceChildren(btn(t("Receber", "Receive"), "primary", receive), remove);
        break;
      case "update":
        acts.replaceChildren(btn(t(`Atualizar para a versão ${s.version}`, `Update to version ${s.version}`), "primary", receive),
          btn(t("Abrir o projeto", "Open the project"), "", () => hooks.openProject(st.project)), remove);
        break;
      case "review":
        acts.replaceChildren(btn(t("Revisar o código", "Review the code"), "", () => hooks.openProject(st.project)),
          btn(t("Aceitar e publicar", "Accept and publish"), "primary", () => acceptPublish(st.project)), remove);
        if (!msg.textContent) msg.replaceChildren(el("span", { class: "warn" }, t(
          `Este app traz código de ${from}: ele roda com o seu acesso aos dados. Revise antes de aceitar.`,
          `This app carries code from ${from}: it runs with your access to data. Review it before accepting.`)));
        break;
      case "publish":
        acts.replaceChildren(btn(t("Publicar", "Publish"), "primary", () => acceptPublish(st.project)), remove);
        break;
      case "ready":
        acts.replaceChildren(btn(t("Abrir o app", "Open the app"), "primary", () => hooks.openApp(st.app)),
          btn(t("Fixar no Launchpad", "Pin to the Launchpad"), "", () => hooks.pin(st.app)), remove);
        break;
    }
  }
  paint();
  li.append(info, acts);
  return li;
}
