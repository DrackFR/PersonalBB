// PersonalBB setup window (BACKLOG AU-2). Plain script (no build step): talks to apps/setup/src-tauri/src/main.rs
// through window.__TAURI__ (app.withGlobalTauri). Theme follows Windows (light/dark), language follows Windows (pt/en).
"use strict";
(() => {
  const T = window.__TAURI__;
  const invoke = (cmd, args) => T.core.invoke(cmd, args);
  const win = () => T.window.getCurrentWindow();
  const $ = (id) => document.getElementById(id);

  // ---- theme: the Windows app mode, live
  const mq = matchMedia("(prefers-color-scheme: light)");
  const applyTheme = () => { document.documentElement.dataset.theme = mq.matches ? "light" : "dark"; };
  applyTheme();
  mq.addEventListener("change", applyTheme);

  // ---- language
  const pt = /^pt\b/i.test(navigator.language || "pt");
  document.documentElement.lang = pt ? "pt-BR" : "en";
  const S = {
    setup: ["· Instalação", "· Setup"],
    minimize: ["Minimizar", "Minimize"],
    close: ["Fechar", "Close"],
    tag: ["Terminal pessoal de pesquisa de mercado", "Personal market research terminal"],
    "s-options": ["Opções", "Options"],
    "s-progress": ["Instalação", "Install"],
    "s-done": ["Pronto", "Done"],
    version: ["Versão", "Version"],
    running: ["O PersonalBB está aberto: ele será fechado durante a instalação e você poderá abri-lo de novo no fim.",
              "PersonalBB is open: it will be closed while installing, and you can open it again at the end."],
    nopayload: ["Este instalador está incompleto (compilação de desenvolvimento, sem o pacote do PersonalBB).",
                "This installer is incomplete (a development build without the PersonalBB package)."],
    folder: ["Pasta de instalação", "Install folder"],
    browse: ["Procurar…", "Browse…"],
    desktop: ["Criar atalho na área de trabalho", "Create a desktop shortcut"],
    open: ["Abrir o PersonalBB ao terminar", "Open PersonalBB when done"],
    pbq: ["Instalar também o PBQuant Desktop", "Install PBQuant Desktop too"],
    space: ["Espaço necessário", "Space needed"],
    data: ["Seus dados", "Your data"],
    "data-kept": ["Carteira, teses e configurações ficam em", "Portfolio, theses and settings stay in"],
    "data-kept2": ["e não são alterados.", "and are not changed."],
    installing: ["Instalando o PersonalBB…", "Installing PersonalBB…"],
    "dont-close": ["Não desligue o computador. Quando terminar, o PersonalBB abre sozinho se você escolheu essa opção.",
                   "Keep the computer on. When it finishes, PersonalBB opens by itself if you chose that option."],
    "done-lead": ["Tudo pronto. Na primeira vez, o PersonalBB pede seu nome de usuário e sua chave pessoal.",
                  "All set. The first time, PersonalBB asks for your username and personal key."],
    "error-title": ["A instalação não terminou", "Setup did not finish"],
    "error-hint": ["Nada foi apagado: seus dados continuam onde estavam. Você pode tentar de novo.",
                   "Nothing was deleted: your data is where it was. You can try again."],
    cancel: ["Cancelar", "Cancel"],
  };
  const t = (k) => (S[k] ? S[k][pt ? 0 : 1] : k);
  const tx = (p, e) => (pt ? p : e);
  document.querySelectorAll("[data-t]").forEach((n) => { n.textContent = t(n.dataset.t); });
  document.querySelectorAll("[data-t-title]").forEach((n) => { n.title = t(n.dataset.tTitle); });
  document.title = tx("Instalar PersonalBB", "Install PersonalBB");

  // ---- error keys from main.rs
  function errorText(key) {
    const [k, ...rest] = String(key || "").split(":");
    const detail = rest.join(":");
    switch (k) {
      case "exit":
        if (detail === "1") return tx("A instalação foi cancelada.", "Setup was cancelled.");
        if (detail === "2") return tx("O instalador parou: o PersonalBB não pôde ser fechado (feche todas as janelas dele e tente de novo) ou uma versão mais nova já está instalada.",
                                      "The installer stopped: PersonalBB could not be closed (close all its windows and try again) or a newer version is already installed.");
        return tx(`O instalador terminou com o código ${detail}.`, `The installer ended with code ${detail}.`);
      case "verify": return tx("O instalador terminou, mas a versão instalada não é a esperada.", "The installer finished, but the installed version is not the expected one.");
      case "write": return tx(`Não foi possível preparar os arquivos na pasta temporária (${detail}).`, `Could not prepare the files in the temp folder (${detail}).`);
      case "start": return tx(`O instalador não pôde ser iniciado (${detail}). Um antivírus pode tê-lo bloqueado.`, `The installer could not start (${detail}). An antivirus may have blocked it.`);
      case "payload": return t("nopayload");
      case "newer": return tx("Uma versão mais nova já está instalada.", "A newer version is already installed.");
      case "busy": return tx("Uma instalação já está em andamento.", "An install is already running.");
      case "not-installed": return tx("O PersonalBB não foi encontrado.", "PersonalBB was not found.");
      case "dir-empty": return tx("Escolha uma pasta.", "Choose a folder.");
      case "dir-absolute": return tx("Use um caminho completo de uma unidade local, como C:\\Apps\\PersonalBB.", "Use a full local path such as C:\\Apps\\PersonalBB.");
      case "dir-chars": return tx("O caminho tem caracteres inválidos.", "The path has invalid characters.");
      case "dir-data": return tx("Essa é a pasta dos seus dados: escolha outra.", "That is your data folder: choose another one.");
      case "dir-moved": return tx("Atualizações ficam na pasta atual do PersonalBB.", "Updates stay in PersonalBB's current folder.");
      default: return String(key);
    }
  }

  // ---- PBQuant Desktop (optional packs step; the decisions are in main.rs / logic.rs)
  const PBQ_WHAT = () => tx("Cadernos de pesquisa: JupyterLab com a biblioteca de dados do PersonalBB, exemplos e apps.",
                            "Research notebooks: JupyterLab with PersonalBB's data library, examples and apps.");
  const LATER = () => tx("Dá para instalar depois pelo terminal: função BQNT, ou SOURCES → Packs.",
                         "You can install it later from the terminal: function BQNT, or SOURCES → Packs.");
  const packName = (id) => ({
    analysis: tx("bibliotecas de análise", "analysis libraries"),
    pbquant: "JupyterLab",
  }[id] || id);

  function packsReason(key) {
    const [k, ...rest] = String(key || "").split(":");
    const detail = rest.join(":");
    switch (k) {
      case "busy": return tx("outra janela do PersonalBB estava instalando bibliotecas.", "another PersonalBB window was installing libraries.");
      case "wheelhouse": return tx("as bibliotecas que vêm no instalador estão incompletas.", "the libraries bundled with the installer are incomplete.");
      case "requires": return tx("as bibliotecas de análise que ele exige não puderam ser instaladas.", "the analysis libraries it needs could not be installed.");
      case "python": return tx("o Python instalado não é o esperado.", "the installed Python is not the expected one.");
      case "timeout": return tx("demorou demais e foi interrompida.", "it took too long and was stopped.");
      case "space": return tx("falta espaço em disco.", "there is not enough disk space.");
      case "cancelled": return tx("você cancelou.", "you cancelled it.");
      default: return detail || k;
    }
  }

  // ---- views
  let info = null;
  let view = "options";
  function show(v) {
    view = v;
    for (const id of ["options", "progress", "done", "error"]) $("v-" + id).hidden = id !== v;
    const order = ["options", "progress", "done"];
    const at = order.indexOf(v === "error" ? "progress" : v);
    document.querySelectorAll(".steps li").forEach((li) => {
      const i = order.indexOf(li.dataset.step);
      li.classList.toggle("on", i === at);
      li.classList.toggle("past", i < at || (v === "done" && i === at));
    });
    const busy = v === "progress";
    $("tb-close").disabled = busy;
    $("b-cancel").hidden = v !== "options";
    $("b-cancel").onclick = close;
  }

  function footer(main, second) {
    const m = $("b-main"), s = $("b-second");
    m.textContent = main.label; m.onclick = main.run; m.disabled = !!main.disabled; m.hidden = !!main.hidden;
    s.hidden = !second;
    if (second) { s.textContent = second.label; s.onclick = second.run; }
  }

  const close = () => win().close();
  $("tb-close").onclick = close;
  $("b-cancel").onclick = close;
  $("tb-min").onclick = () => win().minimize();

  // ---- options
  function renderOptions() {
    show("options");
    const inst = info.installed;
    const rel = info.relation;
    $("ver").textContent = info.version;
    $("o-title").textContent = {
      new: tx("Instalar o PersonalBB", "Install PersonalBB"),
      upgrade: tx("Atualizar o PersonalBB", "Update PersonalBB"),
      same: tx("Reinstalar o PersonalBB", "Reinstall PersonalBB"),
      newer: tx("Uma versão mais nova já está instalada", "A newer version is already installed"),
    }[rel];
    $("o-lead").textContent = {
      new: tx(`Versão ${info.version}. Escolha onde instalar e clique em Instalar.`, `Version ${info.version}. Choose where to install it and click Install.`),
      upgrade: tx(`Da versão ${inst && inst.version} para a ${info.version}. Seus dados e configurações continuam como estão.`,
                  `From version ${inst && inst.version} to ${info.version}. Your data and settings stay as they are.`),
      same: tx(`A versão ${info.version} já está instalada. Reinstalar repõe os arquivos do programa.`, `Version ${info.version} is already installed. Reinstalling restores the program files.`),
      newer: tx(`Você tem a versão ${inst && inst.version}; este instalador é da ${info.version}. Não é preciso fazer nada.`,
                `You have version ${inst && inst.version}; this installer is ${info.version}. Nothing to do.`),
    }[rel];
    $("o-running").hidden = !info.running || rel === "newer";
    $("o-nopayload").hidden = info.has_payload;

    const dir = $("o-dir");
    dir.value = info.default_dir;
    dir.readOnly = !!inst;
    $("o-browse").hidden = !!inst;
    hint(inst ? tx("Atualizações ficam na pasta atual do PersonalBB.", "Updates stay in PersonalBB's current folder.") : "");
    $("o-desktop-row").hidden = !!inst; // an update keeps the shortcuts the user already has
    $("o-desktop").checked = !inst;
    renderPbq(rel);
    renderSpace();
    $("o-data").textContent = info.data_dir;

    for (const n of [$("o-dir"), $("o-browse"), $("o-desktop"), $("o-open")]) n.disabled = rel === "newer";
    if (rel === "newer") {
      footer({ label: tx("Abrir o PersonalBB", "Open PersonalBB"), run: launch });
    } else {
      footer({
        label: { new: tx("Instalar", "Install"), upgrade: tx("Atualizar", "Update"), same: tx("Reinstalar", "Reinstall") }[rel],
        run: start, disabled: !info.has_payload,
      });
    }
  }

  const fmt = (n) => Math.round(n).toLocaleString(pt ? "pt-BR" : "en-US");

  // PBQuant Desktop: a checkbox only when this installer can install it now; otherwise a line saying why not.
  function renderPbq(rel) {
    const p = info.pbquant || { state: "unavailable", reason: "no-manifest" };
    const row = $("o-pbq-row"), box = $("o-pbq"), note = $("o-pbq-note");
    // An older payload without the pack: say nothing (no promise to break). Nothing to install from a newer install.
    row.hidden = rel === "newer" || (p.state === "unavailable" && p.reason !== "not-bundled");
    row.classList.toggle("off", p.state !== "offer");
    $("o-pbq-label").textContent = p.state === "installed" ? tx("PBQuant Desktop", "PBQuant Desktop") : t("pbq");
    if (p.state === "offer") {
      box.disabled = false;
      box.checked = false; // opt-in, also on an update where it was never installed
      note.textContent = `${PBQ_WHAT()} ${tx(`Ocupa mais ≈ ${fmt(p.disk_mb)} MB.`, `Takes ≈ ${fmt(p.disk_mb)} MB more.`)}`;
    } else if (p.state === "installed") {
      box.disabled = true;
      box.checked = true;
      note.textContent = tx("Já instalado: nada a fazer. Para removê-lo, use SOURCES → Packs no PersonalBB.",
                            "Already installed: nothing to do. To remove it, use SOURCES → Packs in PersonalBB.");
    } else {
      box.disabled = true;
      box.checked = false;
      note.textContent = tx("Este instalador não traz as bibliotecas dele. Dá para instalá-lo depois pelo PersonalBB (função BQNT, ou SOURCES → Packs).",
                            "This installer does not carry its libraries. You can install it later from PersonalBB (function BQNT, or SOURCES → Packs).");
    }
  }

  const pbqChosen = () => !!info && !!info.pbquant && info.pbquant.state === "offer" && $("o-pbq").checked;

  function renderSpace() {
    const base = info.needs_mb || (info.payload_mb ? info.payload_mb * 2 : 0);
    if (!base) { $("o-space").textContent = "—"; return; }
    const extra = pbqChosen() ? info.pbquant.disk_mb : 0;
    $("o-space").textContent = extra
      ? `≈ ${fmt(base + extra)} MB (PersonalBB ≈ ${fmt(base)} MB + PBQuant Desktop ≈ ${fmt(extra)} MB)`
      : `≈ ${fmt(base)} MB`;
  }
  $("o-pbq").addEventListener("change", renderSpace);

  function hint(text, bad) {
    const h = $("o-dir-hint");
    h.textContent = text || "";
    h.classList.toggle("bad", !!bad);
    $("o-dir").classList.toggle("bad", !!bad);
  }

  $("o-dir").addEventListener("input", () => hint(""));
  $("o-browse").onclick = async () => {
    const b = $("o-browse");
    b.disabled = true;
    try {
      const picked = await invoke("setup_browse", { start: $("o-dir").value });
      if (picked) {
        // Picking a parent folder installs into <it>\PersonalBB, like most installers.
        $("o-dir").value = /\\personalbb$/i.test(picked) ? picked : picked.replace(/\\+$/, "") + "\\PersonalBB";
        hint("");
      }
    } finally { b.disabled = false; }
  };

  // ---- install
  let poll = null;
  async function start() {
    const dir = $("o-dir").value;
    try {
      await invoke("setup_install", { dir, desktop: $("o-desktop").checked && !info.installed, pbquant: pbqChosen() });
    } catch (e) {
      const key = String(e);
      if (key.startsWith("dir-")) { hint(errorText(key), true); $("o-dir").focus(); return; }
      return renderError(key);
    }
    show("progress");
    footer({ label: tx("Instalando…", "Installing…"), run: () => {}, disabled: true });
    $("p-dir").textContent = dir;
    setProgress(0, "preparing");
    clearInterval(poll);
    poll = setInterval(tick, 350);
  }

  const clock = (s) => (s >= 60 ? `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s` : `${s} s`);

  function setProgress(p, phase, st) {
    const bar = $("p-bar");
    const det = $("p-detail");
    if (phase === "packs") {
      $("p-title").textContent = tx("Instalando o PBQuant Desktop…", "Installing PBQuant Desktop…");
      $("p-step").textContent = st.step === "status"
        ? tx("Instalando o PBQuant Desktop: verificando o que já está instalado…", "Installing PBQuant Desktop: checking what is already installed…")
        : tx(`Instalando o PBQuant Desktop: ${packName(st.step)}…`, `Installing PBQuant Desktop: ${packName(st.step)}…`);
      const d = st.detail === "verify" ? tx("conferindo a instalação", "checking the install") : st.detail;
      det.hidden = false;
      det.textContent = [tx("O PersonalBB já está instalado.", "PersonalBB is already installed."), d, st.elapsed != null ? clock(st.elapsed) : ""]
        .filter(Boolean).join(" · ");
      footer({ label: tx("Instalando…", "Installing…"), run: () => {}, disabled: true },
             { label: st.cancelling ? tx("Cancelando…", "Cancelling…") : tx("Pular o PBQuant Desktop", "Skip PBQuant Desktop"),
               run: cancelPacks });
      $("b-second").disabled = !!st.cancelling;
    } else {
      $("p-title").textContent = t("installing");
      $("p-step").textContent = phase === "preparing"
        ? tx("Preparando os arquivos…", "Preparing the files…")
        : tx("Copiando os arquivos do programa…", "Copying the program files…");
      det.hidden = true;
    }
    bar.classList.toggle("indet", p == null);
    $("p-fill").style.width = p == null ? "" : `${Math.round(p * 100)}%`;
    $("p-pct").textContent = p == null ? "" : `${Math.round(p * 100)}%`;
  }

  // Stops the packs step only: the app itself is installed by then and stays installed.
  async function cancelPacks() {
    $("b-second").disabled = true;
    try { await invoke("setup_cancel_packs"); } catch { /* the step may have just ended */ }
  }

  async function tick() {
    let st;
    try { st = JSON.parse(await invoke("setup_state")); } catch { return; }
    if (st.phase === "preparing" || st.phase === "installing" || st.phase === "packs") return setProgress(st.progress, st.phase, st);
    clearInterval(poll);
    if (st.phase === "done") return renderDone(st.packs);
    if (st.phase === "error") return renderError(st.error);
  }

  function renderDone(packs) {
    $("p-fill").style.width = "100%";
    $("b-second").disabled = false;
    show("done");
    $("d-title").textContent = tx(`PersonalBB ${info.version} está instalado`, `PersonalBB ${info.version} is installed`);
    const box = $("d-pbq");
    box.hidden = !packs;
    if (packs) {
      const ok = packs === "ok" || packs === "already";
      box.className = "banner " + (ok ? "ok" : "warn");
      $("d-pbq-ico").textContent = ok ? "✓" : "!";
      $("d-pbq-msg").textContent = ok
        ? tx("O PBQuant Desktop também está instalado: abra-o no PersonalBB com a função BQNT.",
             "PBQuant Desktop is installed too: open it in PersonalBB with the function BQNT.")
        : `${tx("O PBQuant Desktop não pôde ser instalado agora", "PBQuant Desktop could not be installed now")}: ${packsReason(packs.replace(/^error:/, ""))} ${LATER()}`;
    }
    footer({ label: tx("Abrir o PersonalBB", "Open PersonalBB"), run: launch }, { label: t("close"), run: close });
    // Opening by itself only when there is nothing the user should read first.
    if ($("o-open").checked && (!packs || packs === "ok" || packs === "already")) setTimeout(launch, 900);
  }

  function renderError(key) {
    show("error");
    $("e-msg").textContent = errorText(key);
    footer({ label: tx("Tentar de novo", "Try again"), run: () => refresh() }, { label: t("close"), run: close });
  }

  async function launch() {
    try { await invoke("setup_launch"); } catch (e) { renderError(e); }
  }

  async function refresh() {
    info = JSON.parse(await invoke("setup_info"));
    renderOptions();
  }

  refresh().catch((e) => renderError(String(e)));
})();
