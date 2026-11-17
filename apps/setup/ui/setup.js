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
    $("o-space").textContent = info.needs_mb ? `≈ ${fmt(info.needs_mb)} MB` : info.payload_mb ? `≈ ${fmt(info.payload_mb * 2)} MB` : "—";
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
      await invoke("setup_install", { dir, desktop: $("o-desktop").checked && !info.installed });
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

  function setProgress(p, phase) {
    const bar = $("p-bar");
    $("p-step").textContent = phase === "preparing"
      ? tx("Preparando os arquivos…", "Preparing the files…")
      : tx("Copiando os arquivos do programa…", "Copying the program files…");
    bar.classList.toggle("indet", p == null);
    $("p-fill").style.width = p == null ? "" : `${Math.round(p * 100)}%`;
    $("p-pct").textContent = p == null ? "" : `${Math.round(p * 100)}%`;
  }

  async function tick() {
    let st;
    try { st = JSON.parse(await invoke("setup_state")); } catch { return; }
    if (st.phase === "preparing" || st.phase === "installing") return setProgress(st.progress, st.phase);
    clearInterval(poll);
    if (st.phase === "done") return renderDone();
    if (st.phase === "error") return renderError(st.error);
  }

  function renderDone() {
    $("p-fill").style.width = "100%";
    show("done");
    $("d-title").textContent = tx(`PersonalBB ${info.version} está instalado`, `PersonalBB ${info.version} is installed`);
    footer({ label: tx("Abrir o PersonalBB", "Open PersonalBB"), run: launch }, { label: t("close"), run: close });
    if ($("o-open").checked) setTimeout(launch, 900);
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
