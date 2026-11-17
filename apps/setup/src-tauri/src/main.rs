// PersonalBB setup window (BACKLOG AU-2, docs/updates.md). A small Tauri app in the app's own design that installs
// PersonalBB by running the regular NSIS installer (embedded at build time, see build.rs) silently underneath:
//   setup_info    -> version, existing install (registry), default folder, whether PersonalBB is running
//   setup_browse  -> Windows folder picker (PowerShell's FolderBrowserDialog; no extra dependency)
//   setup_install -> writes the embedded installer to %TEMP%, runs it with /S [/NS] /D=<folder>, tracks progress
//   setup_state   -> {phase: idle|preparing|installing|done|error, progress, error}
//   setup_launch  -> starts the installed PersonalBB and closes this window
// The NSIS installer itself is unchanged: in-app updates keep downloading and running it directly. User data in
// %LOCALAPPDATA%\PersonalBB\state and \data is never touched (the installer only writes program files).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

use serde_json::{json, Value};
use tauri::{AppHandle, Manager, State, WindowEvent};

mod logic;
use logic::{check_dir, parse_reg, ver, DATA_DIRS};

const PAYLOAD: &[u8] = include_bytes!(env!("PBB_SETUP_PAYLOAD_FILE"));
const EXPECTED_BYTES: &str = env!("PBB_SETUP_EXPECTED");
const NO_WINDOW: u32 = 0x0800_0000; // CREATE_NO_WINDOW: no console flashes for reg/tasklist/powershell
const UNINSTALL_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\PersonalBB";
const DEFAULT_EXE: &str = "personalbb.exe";

#[derive(Default)]
struct Job {
    phase: &'static str, // idle | preparing | installing | done | error
    progress: Option<f64>,
    error: Option<String>, // a key the page translates: "exit:<code>", "payload", "write:<msg>", "start:<msg>", "verify"
}

type Shared = Arc<Mutex<Job>>;

fn quiet(prog: &str) -> Command {
    let mut c = Command::new(prog);
    c.creation_flags(NO_WINDOW).stdin(Stdio::null()).stderr(Stdio::null());
    c
}

struct Installed {
    version: String,
    dir: PathBuf,
    exe: String,
}

fn installed() -> Option<Installed> {
    let out = quiet("reg").args(["query", UNINSTALL_KEY]).output().ok()?;
    if !out.status.success() {
        return None;
    }
    let vals = parse_reg(&String::from_utf8_lossy(&out.stdout));
    let get = |k: &str| vals.iter().find(|(n, _)| n.eq_ignore_ascii_case(k)).map(|(_, v)| v.trim_matches('"').to_string());
    let dir = get("InstallLocation").filter(|d| !d.is_empty())?;
    Some(Installed {
        version: get("DisplayVersion").unwrap_or_default(),
        dir: PathBuf::from(dir),
        exe: get("MainBinaryName").filter(|e| !e.is_empty()).unwrap_or_else(|| DEFAULT_EXE.into()),
    })
}

fn data_root() -> PathBuf {
    PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap_or_default()).join("PersonalBB")
}

fn is_running(exe: &str) -> bool {
    let filter = format!("IMAGENAME eq {exe}");
    quiet("tasklist")
        .args(["/FI", &filter, "/FO", "CSV", "/NH"])
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).to_ascii_lowercase().contains(&format!("\"{}\"", exe.to_ascii_lowercase())))
        .unwrap_or(false)
}

/// Bytes of the files under `dir` written since `since` (the installer's progress, as far as it can be seen).
fn bytes_since(dir: &Path, since: SystemTime, top: bool) -> u64 {
    let Ok(rd) = fs::read_dir(dir) else { return 0 };
    let mut sum = 0;
    for e in rd.flatten() {
        let Ok(md) = e.metadata() else { continue };
        if md.is_dir() {
            if top && DATA_DIRS.iter().any(|d| e.file_name().to_string_lossy().eq_ignore_ascii_case(d)) {
                continue;
            }
            sum += bytes_since(&e.path(), since, false);
        } else if md.modified().map(|m| m >= since).unwrap_or(false) {
            sum += md.len();
        }
    }
    sum
}

fn set(job: &Shared, f: impl FnOnce(&mut Job)) {
    f(&mut job.lock().unwrap());
}

fn run_install(app: AppHandle, job: Shared, dir: PathBuf, desktop: bool) {
    let fail = |key: String| set(&job, |j| { j.phase = "error"; j.error = Some(key); });
    set(&job, |j| *j = Job { phase: "preparing", progress: Some(0.0), error: None });
    let tmp = std::env::temp_dir().join(format!("PersonalBB-setup-{}", std::process::id()));
    let exe = tmp.join("PersonalBB-installer.exe");
    if let Err(e) = fs::create_dir_all(&tmp).and_then(|_| fs::write(&exe, PAYLOAD)) {
        let _ = fs::remove_dir_all(&tmp);
        return fail(format!("write:{e}"));
    }
    let start = SystemTime::now() - Duration::from_secs(2);
    let mut cmd = quiet(&exe.to_string_lossy());
    cmd.stdout(Stdio::null()).arg("/S");
    if !desktop {
        cmd.arg("/NS");
    }
    cmd.raw_arg(format!("/D={}", dir.display())); // NSIS: /D= must be last and unquoted, even with spaces
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            let _ = fs::remove_dir_all(&tmp);
            return fail(format!("start:{e}"));
        }
    };
    set(&job, |j| j.phase = "installing");
    let expected: u64 = EXPECTED_BYTES.parse().unwrap_or(0);
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break Ok(st),
            Ok(None) => {}
            Err(e) => break Err(e),
        }
        if expected > 0 {
            let done = bytes_since(&dir, start, true) as f64 / expected as f64;
            set(&job, |j| j.progress = Some(done.clamp(0.0, 0.97)));
        } else {
            set(&job, |j| j.progress = None);
        }
        std::thread::sleep(Duration::from_millis(400));
    };
    for _ in 0..10 {
        if fs::remove_dir_all(&tmp).is_ok() || !tmp.exists() {
            break;
        }
        std::thread::sleep(Duration::from_millis(300));
    }
    match status {
        Ok(st) if st.success() => {
            let want = app.package_info().version.to_string();
            match installed() {
                Some(i) if ver(&i.version) == ver(&want) => set(&job, |j| { j.phase = "done"; j.progress = Some(1.0); }),
                _ => fail("verify".into()),
            }
        }
        Ok(st) => fail(format!("exit:{}", st.code().unwrap_or(-1))),
        Err(e) => fail(format!("start:{e}")),
    }
}

#[tauri::command]
fn setup_info(app: AppHandle) -> String {
    let version = app.package_info().version.to_string();
    let inst = installed();
    let relation = match &inst {
        None => "new",
        Some(i) if ver(&i.version) < ver(&version) => "upgrade",
        Some(i) if ver(&i.version) == ver(&version) => "same",
        Some(_) => "newer",
    };
    let root = data_root();
    let default_dir = inst.as_ref().map(|i| i.dir.clone()).unwrap_or_else(|| root.clone());
    let exe = inst.as_ref().map(|i| i.exe.clone()).unwrap_or_else(|| DEFAULT_EXE.into());
    json!({
        "version": version,
        "has_payload": !PAYLOAD.is_empty(),
        "payload_mb": (PAYLOAD.len() as f64 / 1_048_576.0).round(),
        "needs_mb": (EXPECTED_BYTES.parse::<f64>().unwrap_or(0.0) / 1_048_576.0).round(),
        "installed": inst.as_ref().map(|i| json!({"version": i.version, "dir": i.dir.to_string_lossy()})).unwrap_or(Value::Null),
        "relation": relation,
        "default_dir": default_dir.to_string_lossy(),
        "data_dir": root.to_string_lossy(),
        "running": is_running(&exe),
    })
    .to_string()
}

#[tauri::command]
async fn setup_browse(start: String) -> Option<String> {
    tauri::async_runtime::spawn_blocking(move || {
        // The start folder goes in through the environment, never into the script text.
        let script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms; \
            $d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.ShowNewFolderButton = $true; \
            if ($env:PBB_BROWSE_START -and (Test-Path -LiteralPath $env:PBB_BROWSE_START)) { $d.SelectedPath = $env:PBB_BROWSE_START }; \
            $o = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }; \
            if ($d.ShowDialog($o) -eq 'OK') { $d.SelectedPath }";
        let out = quiet("powershell")
            .args(["-NoProfile", "-NonInteractive", "-STA", "-Command", script])
            .env("PBB_BROWSE_START", start)
            .output()
            .ok()?;
        let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
        (!s.is_empty()).then_some(s)
    })
    .await
    .ok()
    .flatten()
}

#[tauri::command]
fn setup_install(app: AppHandle, job: State<'_, Shared>, dir: String, desktop: bool) -> Result<(), String> {
    if PAYLOAD.is_empty() {
        return Err("payload".into());
    }
    let inst = installed();
    if let Some(i) = &inst {
        if ver(&i.version) > ver(&app.package_info().version.to_string()) {
            return Err("newer".into());
        }
    }
    let dir = check_dir(&dir, &data_root(), inst.as_ref().map(|i| i.dir.as_path())).map_err(String::from)?;
    {
        let j = job.lock().unwrap();
        if matches!(j.phase, "preparing" | "installing") {
            return Err("busy".into());
        }
    }
    let job = job.inner().clone();
    std::thread::spawn(move || run_install(app, job, dir, desktop));
    Ok(())
}

#[tauri::command]
fn setup_state(job: State<'_, Shared>) -> String {
    let j = job.lock().unwrap();
    json!({"phase": if j.phase.is_empty() { "idle" } else { j.phase }, "progress": j.progress, "error": j.error}).to_string()
}

#[tauri::command]
fn setup_launch(app: AppHandle) -> Result<(), String> {
    let i = installed().ok_or("not-installed")?;
    let exe = i.dir.join(&i.exe);
    Command::new(&exe).current_dir(&i.dir).spawn().map_err(|e| format!("start:{e}"))?;
    app.exit(0);
    Ok(())
}

fn main() {
    tauri::Builder::default()
        .manage::<Shared>(Arc::default())
        .invoke_handler(tauri::generate_handler![setup_info, setup_browse, setup_install, setup_state, setup_launch])
        .on_window_event(|w, ev| {
            // No closing half-way through an install (the installer would keep running unseen).
            if let WindowEvent::CloseRequested { api, .. } = ev {
                let busy = matches!(w.state::<Shared>().lock().unwrap().phase, "preparing" | "installing");
                if busy {
                    api.prevent_close();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("PersonalBB setup failed to start");
}
