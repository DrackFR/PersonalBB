// In-app updates (BACKLOG AU-1): tauri-plugin-updater reads the signed feed
// (plugins.updater in tauri.conf.json: latest.json in the public repo DrackFR/PersonalBB-releases), downloads the
// NSIS installer in the background and checks its minisign signature against the public key compiled into the
// config, with requireSignedVersion so an old genuine installer cannot be replayed as a "newer" one.
// The UI drives it with three commands and polls `update_state` while a download runs:
//   update_check   -> starts a check (and, when a newer version exists, its download); returns the state
//   update_state   -> {enabled, phase, current, version, notes, date, done, total, error}
//   update_install -> only once phase == "ready": stops the worker (the installer must overwrite python\ and the
//                     sidecar), runs the installer in passive mode and exits; the installer relaunches the app.
// Disabled (enabled=false, the UI falls back to the admin "Release" banner) in debug builds (unless
// PERSONALBB_UPDATER_TEST=1), when no public key is configured, and when PERSONALBB_NO_UPDATER=1. Nothing is installed without the user's click on Restart.
use std::sync::{Arc, Mutex};

use tauri::{AppHandle, Manager};
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::{json_esc, Sup};

#[derive(Clone, Default)]
pub struct Snapshot {
    phase: &'static str, // idle | checking | none | downloading | ready | error
    version: Option<String>,
    notes: Option<String>,
    date: Option<String>,
    done: u64,
    total: Option<u64>,
    error: Option<String>,
}

#[derive(Default)]
pub struct Updates {
    snap: Mutex<Snapshot>,
    ready: Mutex<Option<(Update, Vec<u8>)>>,
}

pub fn enabled(app: &AppHandle) -> bool {
    let env_is = |k: &str| std::env::var(k).is_ok_and(|v| v == "1");
    // Debug builds only with PERSONALBB_UPDATER_TEST=1 (an isolated test shell against a local feed).
    if (cfg!(debug_assertions) && !env_is("PERSONALBB_UPDATER_TEST")) || env_is("PERSONALBB_NO_UPDATER") {
        return false;
    }
    app.config().plugins.0.get("updater")
        .and_then(|u| u.get("pubkey")).and_then(|k| k.as_str())
        .is_some_and(|k| !k.trim().is_empty())
}

fn render(app: &AppHandle, s: &Snapshot) -> String {
    let opt = |v: &Option<String>| v.as_deref().map(json_esc).unwrap_or_else(|| "null".into());
    format!(
        "{{\"enabled\":{},\"phase\":\"{}\",\"current\":{},\"version\":{},\"notes\":{},\"date\":{},\"done\":{},\"total\":{},\"error\":{}}}",
        enabled(app), if s.phase.is_empty() { "idle" } else { s.phase }, json_esc(&app.package_info().version.to_string()),
        opt(&s.version), opt(&s.notes), opt(&s.date), s.done, s.total.map(|t| t.to_string()).unwrap_or_else(|| "null".into()),
        opt(&s.error)
    )
}

#[tauri::command]
pub fn update_state(app: AppHandle, st: tauri::State<'_, Arc<Updates>>) -> String {
    render(&app, &st.snap.lock().unwrap())
}

#[tauri::command]
pub async fn update_check(app: AppHandle, st: tauri::State<'_, Arc<Updates>>) -> Result<String, String> {
    if !enabled(&app) {
        return Ok(render(&app, &Snapshot::default()));
    }
    {
        let mut s = st.snap.lock().unwrap();
        if matches!(s.phase, "checking" | "downloading" | "ready") {
            return Ok(render(&app, &s)); // one at a time; a ready download waits for the restart
        }
        *s = Snapshot { phase: "checking", ..Default::default() };
    }
    let st: Arc<Updates> = st.inner().clone();
    // The hook runs inside install(), right before the installer starts (the plugin copies it into the Update).
    let h = app.clone();
    let found = match app.updater_builder().on_before_exit(move || stop_worker(&h)).build() {
        Ok(u) => u.check().await.map_err(|e| e.to_string()),
        Err(e) => Err(e.to_string()),
    };
    match found {
        Err(e) => *st.snap.lock().unwrap() = Snapshot { phase: "error", error: Some(e), ..Default::default() },
        Ok(None) => *st.snap.lock().unwrap() = Snapshot { phase: "none", ..Default::default() },
        Ok(Some(update)) => {
            *st.snap.lock().unwrap() = Snapshot {
                phase: "downloading",
                version: Some(update.version.clone()),
                notes: update.body.clone(),
                date: update.date.map(|d| d.to_string()),
                ..Default::default()
            };
            let (st2, st3) = (st.clone(), st.clone());
            tauri::async_runtime::spawn(async move {
                let got = update.download(
                    move |chunk, total| {
                        let mut s = st2.snap.lock().unwrap();
                        s.done += chunk as u64;
                        s.total = total;
                    },
                    || {},
                ).await;
                let mut s = st3.snap.lock().unwrap();
                match got {
                    Ok(bytes) => {
                        s.phase = "ready";
                        *st3.ready.lock().unwrap() = Some((update, bytes));
                    }
                    Err(e) => {
                        s.phase = "error";
                        s.error = Some(e.to_string());
                    }
                }
            });
        }
    }
    let snap = st.snap.lock().unwrap().clone();
    Ok(render(&app, &snap))
}

/// Stops this shell's worker and any PersonalBB worker on the port (other windows' workers would keep python\*.dll
/// locked), then hands over to the installer, which exits this process. Returns only on failure.
#[tauri::command]
pub fn update_install(app: AppHandle, st: tauri::State<'_, Arc<Updates>>) -> Result<(), String> {
    let Some((update, bytes)) = st.ready.lock().unwrap().take() else {
        return Err("nenhuma atualização baixada".into());
    };
    if let Err(e) = update.install(&bytes) {
        // The installer did not start. If the hook already stopped the worker, the supervisor has ended too:
        // keep the download for a retry and say so (reopening the app brings the worker back).
        let stopped = app.state::<Arc<Sup>>().stopping.load(std::sync::atomic::Ordering::SeqCst);
        let msg = if stopped { format!("{e} — feche e reabra o PersonalBB") } else { e.to_string() };
        app.state::<Arc<Sup>>().note(&format!("update: install failed: {e}"));
        *st.ready.lock().unwrap() = Some((update, bytes));
        return Err(msg);
    }
    Ok(()) // not reached on Windows: install() exits the process
}

fn stop_worker(app: &AppHandle) {
    let sup = app.state::<Arc<Sup>>();
    sup.note("update: stopping the worker before the installer runs");
    sup.stopping.store(true, std::sync::atomic::Ordering::SeqCst);
    if let Some(mut child) = sup.child.lock().unwrap().take() {
        let _ = child.kill();
        let _ = child.wait();
    }
    *sup.lock.lock().unwrap() = None;
    crate::kill_listener();
}
