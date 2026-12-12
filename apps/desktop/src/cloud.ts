// Personal data in the account (worker: cloudsync.py, docs/cloud-sync.md): the "Dados na nuvem" card shown in
// SOURCES under the account vault, and a watcher that tells the user when this computer received another computer's
// data (reload) or when both computers changed (choose in SOURCES). Lazy chunk: loaded by SOURCES and, after start,
// by main.ts; nothing here runs unless the worker has /api/cloud/status.
import { api, post } from "./api";
import { dateTime, t } from "./format";
import { el, toast } from "./ui";
import "./cloud.css";

export interface CloudVersion { gen: number; kind: string; created_at: string; device: string | null; label: string | null; bytes: number }
export interface CloudStatus {
  enabled: boolean; reason: string | null; message: string | null; username?: string; owner?: string | null;
  has_key?: boolean; head?: number | null; base?: number | null; applied_gen?: number | null; applied_at?: string | null;
  last_push?: string | null; last_pull?: string | null; last_check?: string | null;
  conflict?: { kind: "first" | "both"; head: number | null; at: string } | null;
  error?: string | null; error_code?: string | null; last_copy?: string | null; recovery?: boolean;
  bytes?: number | null; limit?: number | null; versions?: CloudVersion[]; account_has_data?: boolean;
  files_skipped?: number; // RMS attachment files left out of the last upload (over the per-version budget)
  ok?: boolean; code?: string; // refusals of the action routes
}

const LONG = { timeoutMs: 300_000 }; // first upload / restore of a large ledger
const KIND: Record<string, [string, string]> = {
  auto: ["automática", "automatic"], manual: ["manual", "manual"], restore: ["restauração", "restore"],
  side: ["cópia separada", "set-aside copy"],
};

const mb = (n: number | null | undefined) => (n == null ? "—" : n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1048576).toFixed(1)} MB`);

async function act(path: string, body: unknown, done: string): Promise<CloudStatus | null> {
  try {
    const r = await post<CloudStatus>(path, body, {}, LONG);
    if (r.ok === false) {
      toast(r.message || r.error || t("Não foi possível concluir", "Could not complete"));
      return r;
    }
    toast(done);
    return r;
  } catch (e) {
    toast(String((e as Error).message));
    return null;
  }
}

/** The SOURCES card. Null when the worker predates cloudsync or the account is not usable here (the vault box above
 *  already asks to sign in / unlock). */
export async function cloudSection(onChange: () => void, signal?: AbortSignal): Promise<HTMLElement | null> {
  let s: CloudStatus;
  try {
    s = await api<CloudStatus>("/api/cloud/status?refresh=1", { signal, timeoutMs: 30_000 });
  } catch {
    return null;
  }
  if (["signed_out", "locked", "disabled"].includes(s.reason ?? "")) return null;
  const box = el("div", { class: "card cl-box" });
  box.append(el("div", { class: "card-h" }, el("span", {}, t("Dados na nuvem — backup e sincronização", "Cloud data — backup and sync"))));
  const run = async (path: string, body: unknown, done: string) => {
    const r = await act(path, body, done);
    if (r) onChange();
    return r;
  };

  if (!s.enabled) {
    box.append(el("div", { class: "pv-txt" }, t(
      "Guarda na sua conta, cifrado neste computador, o que você escreveu: carteira, teses, decisões, casos de DCF e PLAN, desenhos, alertas e regras SALT, colunas do W, conversas e painéis do ASK, rotinas e estratégias ALGO. Dados de mercado não vão (cada computador baixa os seus). Use um computador de cada vez: ao abrir, o PersonalBB recebe a versão mais nova; depois de uma mudança, envia uma nova versão.",
      "Keeps in your account, encrypted on this computer, what you wrote: portfolio, theses, decisions, DCF and PLAN cases, drawings, alerts and SALT rules, W columns, ASK conversations and panels, routines and ALGO strategies. Market data stays out (each computer downloads its own). Use one computer at a time: on start PersonalBB receives the newest version; after a change it sends a new one.")));
    if (s.reason === "owner") {
      box.append(el("div", { class: "warn pv-txt" }, s.message ?? ""),
        el("div", { class: "pv-line" }, el("button", { class: "btn", onclick: () => confirm(t(
          "Associar os dados deste computador à conta atual? Eles passarão a ser enviados para ela.",
          "Bind this computer's data to the current account? It will be sent to that account from now on."))
          && void run("/api/cloud/enable", { force_owner: true }, t("Dados na nuvem ativados", "Cloud data turned on")) },
          t("Associar a esta conta", "Bind to this account"))));
      return box;
    }
    const line = el("div", { class: "pv-line" }, el("button", { class: "btn primary", onclick: async () => {
      const r = await run("/api/cloud/enable", {}, t("Dados na nuvem ativados", "Cloud data turned on"));
      if (r?.code === "need_key") box.append(recoverForm(onChange));
    } }, t("Ativar neste computador", "Turn on for this computer")));
    box.append(line);
    if (s.account_has_data && !s.has_key) {
      box.append(el("div", { class: "muted pv-txt" }, t(
        "A conta já tem dados de outro computador. Ao ativar, este computador recebe a chave pelo cofre da conta; se o cofre foi redefinido, use o código de recuperação.",
        "The account already holds data from another computer. Turning on gets the key from the account vault; if the vault was reset, use the recovery code.")));
    }
    return box;
  }

  // ---- on
  const st = el("div", { class: "pv-txt" },
    el("span", { class: s.error ? "warn" : "up" }, el("i", { class: `dot ${s.error ? "warn" : "ok"}` }), s.error ? t("Ativo, com erro", "On, with an error") : t("Ativo", "On")),
    ` · ${t("versão da conta", "account version")} ${s.head ?? "—"}`,
    s.base != null && s.base !== s.head ? ` · ${t("este computador em", "this computer at")} ${s.base}` : "",
    s.last_push ? ` · ${t("último envio", "last upload")} ${dateTime(s.last_push)}` : "",
    s.last_pull ? ` · ${t("último recebimento", "last download")} ${dateTime(s.last_pull)}` : "",
    s.bytes != null ? ` · ${mb(s.bytes)} ${t("de", "of")} ${mb(s.limit)}` : "");
  box.append(st);
  if (s.error) box.append(el("div", { class: "down pv-txt" }, s.error));
  if (s.files_skipped) box.append(el("div", { class: "muted pv-txt" }, t(
    `${s.files_skipped} anexo(s) de pesquisa (RMS) mais antigo(s) ficaram só neste computador: o limite é 64 MB de arquivos por versão. Os dados e o texto deles viajam normalmente.`,
    `${s.files_skipped} older research (RMS) attachment file(s) stayed on this computer only: the limit is 64 MB of files per version. Their data and text travel as usual.`)));

  if (s.conflict) {
    const first = s.conflict.kind === "first";
    box.append(el("div", { class: "cl-conflict" },
      el("div", { class: "pv-txt" }, first
        ? t("Este computador já tinha dados próprios e a conta tem dados de outro computador. Escolha qual lado vale — o outro fica guardado como cópia separada por 30 dias.",
            "This computer already had its own data and the account holds another computer's. Choose which side wins — the other is kept as a set-aside copy for 30 days.")
        : t("Os dados mudaram aqui e em outro computador desde a última sincronização. Nada foi sobrescrito. Escolha qual lado vale — o outro fica guardado como cópia separada por 30 dias.",
            "The data changed here and on another computer since the last sync. Nothing was overwritten. Choose which side wins — the other is kept as a set-aside copy for 30 days.")),
      el("div", { class: "pv-line" },
        el("button", { class: "btn primary", onclick: () => confirm(t("Enviar os dados deste computador como a versão da conta?", "Send this computer's data as the account version?"))
          && void run("/api/cloud/resolve", { keep: "local" }, t("Dados deste computador enviados", "This computer's data sent")) },
          t("Manter os dados deste computador", "Keep this computer's data")),
        el("button", { class: "btn", onclick: () => confirm(t("Substituir os dados deste computador pelos da conta? (uma cópia deles fica guardada)", "Replace this computer's data with the account's? (a copy of it is kept)"))
          && void run("/api/cloud/resolve", { keep: "remote" }, t("Dados da conta aplicados — recarregando", "Account data applied — reloading")).then((r) => r && r.ok !== false && location.reload()) },
          t("Usar os dados da conta", "Use the account's data")))));
  }

  const codeOut = el("div", {});
  box.append(el("div", { class: "pv-line" },
    el("button", { class: "btn", onclick: () => void run("/api/cloud/sync", {}, t("Sincronizado", "Synced")) }, t("Sincronizar agora", "Sync now")),
    el("button", { class: "btn", onclick: () => void run("/api/cloud/backup", { label: "backup manual" }, t("Backup enviado", "Backup sent")) }, t("Fazer backup agora", "Back up now")),
    el("button", { class: "btn", onclick: async () => {
      if (s.recovery && !confirm(t("Gerar um novo código? O código anterior deixa de valer.", "Make a new code? The previous one stops working."))) return;
      const r = await act("/api/cloud/recovery", {}, t("Código criado", "Code created"));
      const code = (r as any)?.code as string | undefined;
      if (code) codeOut.replaceChildren(recoveryCode(code));
    } }, s.recovery ? t("Novo código de recuperação", "New recovery code") : t("Criar código de recuperação", "Create recovery code")),
    el("button", { class: "btn", onclick: () => void run("/api/cloud/disable", {}, t("Desativado neste computador", "Turned off for this computer")) }, t("Desativar neste computador", "Turn off here")),
    el("button", { class: "btn", onclick: () => {
      const typed = prompt(t("Isto apaga TODAS as versões guardadas na conta (os dados deste computador ficam). Digite APAGAR para confirmar.",
                              "This deletes EVERY version stored in the account (this computer's data stays). Type APAGAR to confirm."));
      if (typed === "APAGAR") void run("/api/cloud/purge", { confirm: "APAGAR" }, t("Dados da conta apagados", "Account data deleted"));
    } }, t("Apagar da conta…", "Delete from account…"))), codeOut);
  if (!s.recovery) box.append(el("div", { class: "muted pv-txt" }, t(
    "Sem código de recuperação, os dados só abrem com a senha da conta. Se o administrador redefinir a sua senha e você perder este computador, eles ficam ilegíveis. Crie um código e guarde-o fora do computador.",
    "Without a recovery code the data opens only with the account password. If the administrator resets your password and you lose this computer, it becomes unreadable. Create a code and keep it off this computer.")));

  const versions = s.versions ?? [];
  if (versions.length) {
    const tbl = el("table", { class: "grid cl-ver" },
      el("thead", {}, el("tr", {}, ...["#", t("Quando", "When"), t("Tipo", "Kind"), t("Computador", "Computer"), t("Tamanho", "Size"), ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, ...versions.map((ver) => el("tr", {},
        el("td", { class: "num" }, String(ver.gen), ver.gen === s.head ? el("span", { class: "cl-head" }, t(" atual", " current")) : ""),
        el("td", {}, dateTime(ver.created_at)),
        el("td", {}, t(...(KIND[ver.kind] ?? [ver.kind, ver.kind])), ver.label ? el("span", { class: "muted" }, ` · ${ver.label}`) : ""),
        el("td", { class: "muted" }, ver.device ? ver.device.slice(0, 6) : "—"),
        el("td", { class: "num" }, mb(ver.bytes)),
        el("td", {}, ver.gen === s.head ? "" : el("button", { class: "btn sm", onclick: () => confirm(t(
          `Restaurar a versão ${ver.gen}? Os dados atuais deste computador ficam guardados como cópia separada, e a versão ${ver.gen} passa a valer em todos os computadores.`,
          `Restore version ${ver.gen}? This computer's current data is kept as a set-aside copy, and version ${ver.gen} becomes current on every computer.`))
          && void run("/api/cloud/restore", { gen: ver.gen }, t("Versão restaurada — recarregando", "Version restored — reloading")).then((r) => r && r.ok !== false && location.reload()) },
          t("Restaurar", "Restore")))))));
    box.append(el("div", { class: "cap" }, t("Versões guardadas na conta", "Versions kept in the account")), el("div", { class: "cl-scroll" }, tbl),
      el("div", { class: "muted pv-txt" }, t(
        "A conta guarda a versão atual, as 5 mais novas, uma por dia nos últimos 14 dias e uma por mês nos últimos 6 meses (até 150 MB).",
        "The account keeps the current version, the 5 newest, one per day for 14 days and one per month for 6 months (up to 150 MB).")));
  }
  if (s.last_copy) box.append(el("div", { class: "muted pv-txt" }, `${t("Cópia local antes da última troca", "Local copy before the last replacement")}: ${s.last_copy}`));
  return box;
}

function recoveryCode(code: string): HTMLElement {
  return el("div", { class: "cl-code" },
    el("div", { class: "pv-txt" }, t(
      "Código de recuperação — mostrado só agora. Guarde-o fora deste computador (papel, gerenciador de senhas). Ele abre os seus dados se a senha for redefinida.",
      "Recovery code — shown only now. Keep it off this computer (paper, password manager). It opens your data if the password is reset.")),
    el("div", { class: "pv-line" }, el("code", { class: "cl-code-v" }, code),
      el("button", { class: "btn sm", onclick: () => void navigator.clipboard?.writeText(code).then(() => toast(t("Copiado", "Copied"))) }, t("Copiar", "Copy"))));
}

function recoverForm(onChange: () => void): HTMLElement {
  const input = el("input", { type: "text", class: "field", spellcheck: "false", autocomplete: "off", style: { width: "260px" },
                              placeholder: "XXXXX-XXXXX-XXXXX-XXXXX-XXXXX", "aria-label": t("Código de recuperação", "Recovery code") }) as HTMLInputElement;
  const go = async () => {
    const r = await act("/api/cloud/recover", { code: input.value }, t("Chave recuperada — dados ativados", "Key recovered — cloud data on"));
    if (r && r.ok !== false) onChange();
  };
  input.addEventListener("keydown", (e) => e.key === "Enter" && void go());
  return el("div", { class: "cl-code" },
    el("div", { class: "pv-txt" }, t("Informe o código de recuperação que você guardou ao ativar em outro computador.",
                                      "Enter the recovery code you kept when turning this on on another computer.")),
    el("div", { class: "pv-line" }, input, el("button", { class: "btn primary", onclick: () => void go() }, t("Recuperar", "Recover"))));
}

/** Background watch (main window): a banner when this computer received another computer's data while open
 *  (reload to see it) or when both computers changed (choose in SOURCES). Polls only while the worker answers. */
export function watchCloud(run: (cmd: string) => void, everyMs = 60_000): void {
  const bar = el("div", { class: "acct-banner cl-banner", role: "status", hidden: true });
  const grid = document.getElementById("grid");
  grid?.parentElement?.insertBefore(bar, grid);
  let seen: number | null | undefined;
  const show = (text: string, label: string, onclick: () => void) => {
    bar.replaceChildren(el("span", { class: "acct-banner-t" }, text), el("button", { class: "btn sm acct-btn", onclick }, label),
      el("button", { class: "btn sm acct-btn", onclick: () => { bar.hidden = true; } }, t("Fechar", "Close")));
    bar.hidden = false;
  };
  const tick = async () => {
    let s: CloudStatus;
    try {
      s = await api<CloudStatus>("/api/cloud/status", { timeoutMs: 20_000 });
    } catch {
      return;
    }
    if (!s.enabled) return;
    if (s.conflict) {
      show(t("Seus dados mudaram aqui e em outro computador. Escolha qual versão vale.", "Your data changed here and on another computer. Choose which version wins."),
           t("Resolver", "Resolve"), () => run("SOURCES"));
    } else if (seen !== undefined && s.applied_gen != null && s.applied_gen !== seen) {
      show(t("Seus dados foram atualizados com a versão de outro computador.", "Your data was updated with another computer's version."),
           t("Recarregar", "Reload"), () => location.reload());
    }
    seen = s.applied_gen ?? null;
  };
  void tick();
  setInterval(() => void tick(), everyMs);
}
