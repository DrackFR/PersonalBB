// PersonalBB setup window (BACKLOG AU-2, docs/updates.md). A small Tauri app in the app's own design that installs
// PersonalBB by running the regular NSIS installer (embedded at build time, see build.rs) silently underneath:
//   setup_info    -> version, existing install (registry), default folder, whether PersonalBB is running
//   setup_browse  -> Windows folder picker (PowerShell's FolderBrowserDialog; no extra dependency)
//   setup_install -> writes the embedded installer to %TEMP%, runs it with /S [/NS] /D=<folder>, tracks progress;
//                    with pbquant=true it then installs the PBQuant Desktop packs (analysis if missing, then pbquant)
//                    with the installed app's own Python and packs CLI (docs/packs.md), hidden
//   setup_state   -> {phase: idle|preparing|installing|packs|done|error, progress, error, step, detail, elapsed, packs}
//   setup_cancel_packs -> stops the packs step (the app stays installed; the packs folder is left consistent)
//   setup_launch  -> starts the installed PersonalBB and closes this window
// The NSIS installer itself is unchanged: in-app updates keep downloading and running it directly. User data in
// %LOCALAPPDATA%\PersonalBB\state and \data is never touched (the installer only writes program files).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::io::{BufRead, BufReader, Read};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};

use serde_json::{json, Value};
use tauri::{AppHandle, Manager, State, WindowEvent};

mod logic;
use logic::{
    check_dir, install_plan, one_line, pack_failure, packs_outcome, parse_reg, parse_status, pbq_option, plan_fraction,
    scrub_env_var, status_present, ver, PackInfo, PackProgress, PbqOption, DATA_DIRS, PBQUANT,
};

const PAYLOAD: &[u8] = include_bytes!(env!("PBB_SETUP_PAYLOAD_FILE"));
const EXPECTED_BYTES: &str = env!("PBB_SETUP_EXPECTED");
const NO_WINDOW: u32 = 0x0800_0000; // CREATE_NO_WINDOW: no console flashes for reg/tasklist/powershell
const UNINSTALL_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\PersonalBB";
const DEFAULT_EXE: &str = "personalbb.exe";
// The packs manifest that ships in the installer, and whether its wheelhouse carries the pack wheels (build.rs).
const PACKS_JSON: &[u8] = include_bytes!(env!("PBB_SETUP_PACKS_FILE"));
const PACKS_BUNDLED: &str = env!("PBB_SETUP_PACKS_BUNDLED");
// Outer guard per pack: the CLI's own limits are 20 min for pip plus 5 min for the import check.
const PACK_TIMEOUT: Duration = Duration::from_secs(35 * 60);
const STATUS_TIMEOUT: Duration = Duration::from_secs(3 * 60);

#[derive(Default)]
struct Job {
    phase: &'static str, // idle | preparing | installing | packs | done | error
    progress: Option<f64>,
    error: Option<String>, // a key the page translates: "exit:<code>", "payload", "write:<msg>", "start:<msg>", "verify"
    // the optional packs step (PBQuant Desktop)
    step: Option<String>,   // "status", or the pack being installed ("analysis", "pbquant")
    detail: Option<String>, // the wheel pip is on ("numpy 2.5.4"), or "verify"
    packs_started: Option<Instant>,
    packs: Option<String>, // for the done screen: None | "ok" | "already" | "error:<key>" (logic::packs_outcome)
    cancel: bool,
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

fn run_install(app: AppHandle, job: Shared, dir: PathBuf, desktop: bool, pbquant: bool) {
    let fail = |key: String| set(&job, |j| { j.phase = "error"; j.error = Some(key); });
    set(&job, |j| *j = Job { phase: "preparing", progress: Some(0.0), ..Default::default() });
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
                Some(i) if ver(&i.version) == ver(&want) => {
                    // The app is installed. The optional packs step can only add to that, never turn it into a failure.
                    let outcome = if pbquant { packs_outcome(true, Some(run_packs(&job, &dir))) } else { None };
                    set(&job, |j| {
                        j.phase = "done";
                        j.progress = Some(1.0);
                        j.step = None;
                        j.detail = None;
                        j.packs = outcome;
                    });
                }
                _ => fail("verify".into()),
            }
        }
        Ok(st) => fail(format!("exit:{}", st.code().unwrap_or(-1))),
        Err(e) => fail(format!("start:{e}")),
    }
}

// ------------------------------------------------------------------ optional packs (PBQuant Desktop)

/// The embedded manifest: (target folder such as "cp313-win_amd64", packs). Empty when the build had none.
fn packs_manifest() -> (String, Vec<PackInfo>) {
    let Ok(v) = serde_json::from_slice::<Value>(PACKS_JSON) else { return (String::new(), Vec::new()) };
    let target = v["target"].as_str().unwrap_or_default().to_string();
    let packs = v["packs"]
        .as_object()
        .map(|m| {
            m.iter()
                .map(|(id, p)| PackInfo {
                    id: id.clone(),
                    requires: p["requires"]
                        .as_array()
                        .map(|a| a.iter().filter_map(|r| r.as_str().map(String::from)).collect())
                        .unwrap_or_default(),
                    disk_mb: p["size_mb"]["disk"].as_f64().unwrap_or(0.0),
                    dists: p["dists"].as_array().map(|a| a.len()).unwrap_or(0),
                })
                .collect()
        })
        .unwrap_or_default();
    (target, packs)
}

/// A pack installed for the user's app: its folder %LOCALAPPDATA%\PersonalBB\packs\<target>\<pack> has the marker and
/// no pending removal (packs.py MARKER / REMOVING). Read only; at install time the packs CLI's own status decides.
fn pack_marker(target: &str, id: &str) -> bool {
    if target.is_empty() {
        return false;
    }
    let d = data_root().join("packs").join(target).join(id);
    d.join(".pbb-pack.json").is_file() && !d.join(".pbb-removing").exists()
}

fn pbq_info() -> Value {
    let (target, packs) = packs_manifest();
    let present = |id: &str| pack_marker(&target, id);
    match pbq_option(&packs, PACKS_BUNDLED == "1", &present) {
        PbqOption::Unavailable(why) => json!({"state": "unavailable", "reason": why}),
        PbqOption::Installed => json!({"state": "installed"}),
        PbqOption::Offer { plan, disk_mb } => json!({"state": "offer", "plan": plan, "disk_mb": disk_mb.round()}),
    }
}

/// The installed app's Python running its packs CLI: hidden, without the setup's PERSONALBB_* / PYTHON* variables, so
/// the packs land where the installed app looks (%LOCALAPPDATA%\PersonalBB\packs) and the wheels come from
/// <app>\wheelhouse. `-I` (isolated, as the app runs it); `-X utf8` so the piped output is UTF-8.
fn packs_cli(dir: &Path, args: &[&str]) -> Command {
    let mut c = Command::new(dir.join("python").join("python.exe"));
    c.creation_flags(NO_WINDOW).current_dir(dir).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    for (k, _) in std::env::vars_os() {
        if scrub_env_var(&k.to_string_lossy()) {
            c.env_remove(&k);
        }
    }
    c.args(["-I", "-X", "utf8", "-m", "personalbb_worker.packs"]).args(args);
    c
}

/// Kills the CLI with its pip / import-check children. What that leaves is safe: pip stages into %TEMP%, the CLI's
/// `.<pack>.tmp-*` folder is only renamed into place at the very end, the next install (here or in the app) removes
/// leftovers under the packs lock, and the lock is released when the process dies.
fn kill_tree(child: &mut std::process::Child) {
    let _ = quiet("taskkill").args(["/T", "/F", "/PID", &child.id().to_string()]).output();
    let _ = child.kill();
    let _ = child.wait();
}

enum Ran {
    Exited(Option<i32>, String, String),
    Cancelled,
    TimedOut,
    Failed(String),
}

/// Runs the packs CLI, feeding each stdout line to `on_line`, until it exits, is cancelled, or `limit` passes.
fn run_cli(job: &Shared, dir: &Path, args: &[&str], limit: Duration, mut on_line: impl FnMut(&str)) -> Ran {
    let mut child = match packs_cli(dir, args).spawn() {
        Ok(c) => c,
        Err(e) => return Ran::Failed(format!("start: {e}")),
    };
    let (tx, rx) = std::sync::mpsc::channel::<String>();
    let out = child.stdout.take().map(|s| {
        std::thread::spawn(move || {
            for line in BufReader::new(s).lines().map_while(Result::ok) {
                if tx.send(line).is_err() {
                    break;
                }
            }
        })
    });
    let err = child.stderr.take().map(|mut s| {
        std::thread::spawn(move || {
            let mut b = Vec::new();
            let _ = s.read_to_end(&mut b);
            String::from_utf8_lossy(&b).into_owned()
        })
    });
    let t0 = Instant::now();
    let mut stdout = String::new();
    let drain = |stdout: &mut String, on_line: &mut dyn FnMut(&str)| {
        while let Ok(line) = rx.try_recv() {
            on_line(&line);
            stdout.push_str(&line);
            stdout.push('\n');
        }
    };
    let code = loop {
        drain(&mut stdout, &mut on_line);
        match child.try_wait() {
            Ok(Some(st)) => break Some(st.code()),
            Ok(None) => {}
            Err(e) => {
                kill_tree(&mut child);
                return Ran::Failed(e.to_string());
            }
        }
        if job.lock().unwrap().cancel {
            kill_tree(&mut child);
            break None;
        }
        if t0.elapsed() > limit {
            kill_tree(&mut child);
            return Ran::TimedOut;
        }
        std::thread::sleep(Duration::from_millis(250));
    };
    if let Some(h) = out {
        let _ = h.join(); // ends when the pipe closes (the process and its children are gone)
    }
    drain(&mut stdout, &mut on_line);
    let stderr = err.and_then(|h| h.join().ok()).unwrap_or_default();
    match code {
        Some(code) => Ran::Exited(code, stdout, stderr),
        None => Ran::Cancelled,
    }
}

/// The packs step: `status` (what the installed app already has), then `install <pack> --source wheelhouse --yes` for
/// each missing pack, dependencies first. Ok(number of packs installed) or Err(reason key for the page).
fn run_packs(job: &Shared, dir: &Path) -> Result<usize, String> {
    set(job, |j| {
        j.phase = "packs";
        j.progress = Some(0.0);
        j.step = Some("status".into());
        j.detail = None;
        j.packs_started = Some(Instant::now());
        j.cancel = false;
    });
    if !dir.join("python").join("python.exe").is_file() {
        return Err("other:python\\python.exe not found in the install folder".into());
    }
    let (target, packs) = packs_manifest();
    // installed / outdated / broken / missing, from the CLI itself; the markers only when status cannot run (its
    // error then shows up in the install that follows).
    let statuses = match run_cli(job, dir, &["status"], STATUS_TIMEOUT, |_| {}) {
        Ran::Exited(Some(0), out, _) => Some(parse_status(&out)),
        Ran::Cancelled => return Err("cancelled".into()),
        _ => None,
    };
    let present = |id: &str| match &statuses {
        Some(s) => s.iter().any(|(p, st)| p == id && status_present(st)),
        None => pack_marker(&target, id),
    };
    let plan = install_plan(&packs, PBQUANT, &present).ok_or_else(|| "other:no pbquant pack in this installer".to_string())?;
    for (i, id) in plan.iter().enumerate() {
        let dists = packs.iter().find(|p| &p.id == id).map(|p| p.dists).unwrap_or(0);
        set(job, |j| {
            j.step = Some(id.clone());
            j.detail = None;
            j.progress = Some(plan_fraction(&packs, &plan, i, 0.0));
        });
        let mut prog = PackProgress::default();
        let ran = run_cli(job, dir, &["install", id, "--source", "wheelhouse", "--yes"], PACK_TIMEOUT, |line| {
            prog.feed(line);
            let f = plan_fraction(&packs, &plan, i, prog.fraction(dists));
            let detail = if prog.verifying { Some("verify".to_string()) } else { prog.last_wheel.clone() };
            set(job, |j| {
                j.progress = Some(f);
                j.detail = detail;
            });
        });
        match ran {
            Ran::Exited(Some(0), _, _) => {}
            Ran::Exited(code, out, err) => return Err(pack_failure(code, &out, &err)),
            Ran::Cancelled => return Err("cancelled".into()),
            Ran::TimedOut => return Err("timeout".into()),
            Ran::Failed(e) => return Err(format!("other:{}", one_line(&e, 160))),
        }
    }
    Ok(plan.len())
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
        "pbquant": pbq_info(),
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
fn setup_install(app: AppHandle, job: State<'_, Shared>, dir: String, desktop: bool, pbquant: bool) -> Result<(), String> {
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
        if matches!(j.phase, "preparing" | "installing" | "packs") {
            return Err("busy".into());
        }
    }
    // Only when this installer offers it (in the manifest, wheels bundled, not installed already).
    let pbquant = pbquant && pbq_info()["state"] == "offer";
    let job = job.inner().clone();
    std::thread::spawn(move || run_install(app, job, dir, desktop, pbquant));
    Ok(())
}

#[tauri::command]
fn setup_state(job: State<'_, Shared>) -> String {
    let j = job.lock().unwrap();
    json!({
        "phase": if j.phase.is_empty() { "idle" } else { j.phase },
        "progress": j.progress,
        "error": j.error,
        "step": j.step,
        "detail": j.detail,
        "elapsed": j.packs_started.map(|t| t.elapsed().as_secs()),
        "cancelling": j.cancel,
        "packs": j.packs,
    })
    .to_string()
}

#[tauri::command]
fn setup_cancel_packs(job: State<'_, Shared>) {
    let mut j = job.lock().unwrap();
    if j.phase == "packs" {
        j.cancel = true;
    }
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
        .invoke_handler(tauri::generate_handler![setup_info, setup_browse, setup_install, setup_state, setup_cancel_packs, setup_launch])
        .on_window_event(|w, ev| {
            // No closing half-way through an install (the installer or the packs CLI would keep running unseen; the
            // packs step has its own Cancel button).
            if let WindowEvent::CloseRequested { api, .. } = ev {
                let busy = matches!(w.state::<Shared>().lock().unwrap().phase, "preparing" | "installing" | "packs");
                if busy {
                    api.prevent_close();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("PersonalBB setup failed to start");
}
