// PersonalBB native shell: a WebView window over the web UI plus the local
// Python worker, kept alive by a small supervisor thread:
//  * Probes GET http://127.0.0.1:18100/api/health (debug builds: the port in PERSONALBB_PORT, i.e. the
//    scripts/dev.ps1 slot, so a dev window never reuses the installed app's worker); ours is recognised by its
//    "Server: PersonalBBWorker/<v>" header (or "app": "personalbb" in the JSON).
//  * Already up (dev worker from scripts/dev.ps1, another app window, a leftover
//    from a crash): reused. Something else on the port: never spawned over (Python
//    on Windows binds with SO_REUSEADDR, so a second worker would share the port);
//    state "port_in_use". Release builds replace, once, an OLDER worker version or
//    one that skips sign-in (health "login": false, i.e. a dev worker); a dev
//    worker that survives keeps the installed app on "port_in_use".
//  * Down: spawns one (a share-exclusive lock file stops two app windows spawning
//    at once), polls until healthy, and respawns with backoff if it dies (at most
//    5 starts per minute, then "failed" until the minute frees up).
//  * Only the child this process spawned is killed on exit.
//  * Debug (source checkout): system Python, worker sources from the repo.
//  * Release (installed): the bundled embeddable Python (resources\python) runs the
//    bundled worker (resources\sidecar); sign-in with username + personal key is
//    required (PERSONALBB_REQUIRE_LOGIN=1); the worker log goes to
//    %LOCALAPPDATA%\PersonalBB\logs\worker.log (the shell's own notes go to the same file), rotated before each
//    spawn once it passes 5 MB: worker.log -> worker.1.log … worker.5.log. The worker's /api/diag bundles its tail.
// The UI reads the state with the `worker_status` command (boot.ts splash).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent};

#[cfg(windows)]
mod lp_drag;
mod updates;

const DEFAULT_PORT: u16 = 18100; // the installed app's worker; release builds never use another one
const MAX_STARTS_PER_MIN: usize = 5;
const START_TIMEOUT: Duration = Duration::from_secs(90); // own child alive but never healthy -> kill + retry
const LOG_MAX_BYTES: u64 = 5 * 1024 * 1024;
const LOG_KEEP: u32 = 5; // rotated generations: worker.1.log (newest) … worker.5.log

#[derive(Clone)]
struct Status {
    state: &'static str, // starting | ready | restarting | failed | port_in_use
    detail: String,
    restarts: u32,
    worker_version: Option<String>,
    stale: bool, // running worker is not the version this build ships
    owned: bool, // this window spawned the running worker
}

struct Sup {
    status: Mutex<Status>,
    child: Mutex<Option<Child>>,
    lock: Mutex<Option<File>>,
    stopping: AtomicBool,
    log_path: Option<PathBuf>,
    expected_version: Option<String>,
}

impl Sup {
    fn set(&self, state: &'static str, detail: &str) {
        let mut s = self.status.lock().unwrap();
        s.state = state;
        s.detail = detail.to_string();
    }
    fn note(&self, msg: &str) {
        // Shell events go to the worker log (release) or stderr (debug).
        match &self.log_path {
            Some(p) => {
                if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(p) {
                    let _ = writeln!(f, "[shell] {msg}");
                }
            }
            None => eprintln!("[shell] {msg}"),
        }
    }
}

/// Port of the worker this shell probes and spawns: release builds are hard-wired to DEFAULT_PORT; a debug build
/// follows PERSONALBB_PORT (set by scripts/dev.ps1 for the slot), falling back to DEFAULT_PORT.
fn worker_port() -> u16 {
    static PORT: OnceLock<u16> = OnceLock::new();
    *PORT.get_or_init(|| port_from(cfg!(debug_assertions), std::env::var("PERSONALBB_PORT").ok().as_deref()))
}

fn port_from(debug: bool, var: Option<&str>) -> u16 {
    if !debug {
        return DEFAULT_PORT;
    }
    var.and_then(|v| v.trim().parse::<u16>().ok()).filter(|p| *p != 0).unwrap_or(DEFAULT_PORT)
}

fn worker_addr() -> String {
    format!("127.0.0.1:{}", worker_port())
}

enum Probe {
    Ours(Option<String>, bool), // version from the health JSON (None if it lacks one), enforces sign-in
    Foreign,              // something answered, not our worker
    Silent,               // accepted the connection but sent nothing in time
    Down,                 // nothing listening
}

fn probe() -> Probe {
    let addr: SocketAddr = worker_addr().parse().unwrap();
    let mut s = match TcpStream::connect_timeout(&addr, Duration::from_millis(400)) {
        Ok(s) => s,
        Err(_) => return Probe::Down,
    };
    let _ = s.set_read_timeout(Some(Duration::from_millis(1500)));
    let _ = s.set_write_timeout(Some(Duration::from_millis(500)));
    let req = format!("GET /api/health HTTP/1.0\r\nHost: {addr}\r\nConnection: close\r\n\r\n");
    if s.write_all(req.as_bytes()).is_err() {
        return Probe::Silent;
    }
    let mut buf = Vec::new();
    let mut chunk = [0u8; 4096];
    while buf.len() < 65536 {
        match s.read(&mut chunk) {
            Ok(0) | Err(_) => break,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
        }
    }
    classify(&buf)
}

/// Sorts a raw /api/health HTTP response into ours / foreign / silent.
fn classify(buf: &[u8]) -> Probe {
    if buf.is_empty() {
        return Probe::Silent;
    }
    let text = String::from_utf8_lossy(buf);
    let (head, body) = text.split_once("\r\n\r\n").unwrap_or((&text, ""));
    if !head.starts_with("HTTP/") {
        return Probe::Foreign;
    }
    let by_header = head.lines().any(|l| l.to_ascii_lowercase().starts_with("server: personalbbworker/"));
    if !by_header && json_str(body, "app").as_deref() != Some("personalbb") {
        return Probe::Foreign;
    }
    let login = body.split_once("\"login\"").is_some_and(|(_, r)| r.trim_start().trim_start_matches(':').trim_start().starts_with("true"));
    Probe::Ours(json_str(body, "version"), login)
}

/// First `"key": "value"` string in a flat-ish JSON text (enough for the health payload).
fn json_str(body: &str, key: &str) -> Option<String> {
    let i = body.find(&format!("\"{key}\""))? + key.len() + 2;
    let rest = body[i..].trim_start().strip_prefix(':')?.trim_start().strip_prefix('"')?;
    Some(rest[..rest.find('"')?].to_string())
}

fn json_esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn ver_tuple(v: &str) -> Vec<u64> {
    v.split('.').map(|p| p.chars().take_while(|c| c.is_ascii_digit()).collect::<String>().parse().unwrap_or(0)).collect()
}

fn worker_src(app: &tauri::AppHandle) -> Option<PathBuf> {
    if cfg!(debug_assertions) {
        Some(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../sidecar/src/personalbb_worker"))
    } else {
        app.path().resource_dir().ok().map(|r| r.join("sidecar").join("personalbb_worker"))
    }
}

/// __version__ of the worker this build would launch.
fn shipped_version(app: &tauri::AppHandle) -> Option<String> {
    let txt = fs::read_to_string(worker_src(app)?.join("__init__.py")).ok()?;
    let line = txt.lines().find(|l| l.trim_start().starts_with("__version__"))?;
    let q = line.find(['"', '\''])?;
    let rest = &line[q + 1..];
    Some(rest[..rest.find(['"', '\''])?].to_string())
}

fn log_path(app: &tauri::AppHandle) -> Option<PathBuf> {
    if cfg!(debug_assertions) {
        return None;
    }
    let local = app.path().app_local_data_dir().ok()?;
    let logs = local.parent().map(|p| p.join("PersonalBB").join("logs")).unwrap_or(local.join("logs"));
    fs::create_dir_all(&logs).ok()?;
    Some(logs.join("worker.log"))
}

/// `worker.log` -> `worker.N.log`.
fn rotated(path: &Path, n: u32) -> PathBuf {
    let stem = path.file_stem().unwrap_or_default().to_string_lossy();
    let ext = path.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    path.with_file_name(format!("{stem}.{n}{ext}"))
}

/// Shifts a log past LOG_MAX_BYTES down one generation, dropping the oldest. Called right before a spawn, when no
/// child of ours holds the file (Windows refuses to rename a file another process has open); a failed rename just
/// leaves the log growing until the next spawn.
fn rotate_log(path: &Path) {
    if fs::metadata(path).map_or(true, |m| m.len() <= LOG_MAX_BYTES) {
        return;
    }
    let _ = fs::remove_file(rotated(path, LOG_KEEP));
    for n in (1..LOG_KEEP).rev() {
        let _ = fs::rename(rotated(path, n), rotated(path, n + 1));
    }
    let _ = fs::rename(path, rotated(path, 1));
}

fn no_window(cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(windows))]
    let _ = cmd;
}

fn worker_command(app: &tauri::AppHandle, log: Option<&PathBuf>) -> Command {
    let mut cmd = if cfg!(debug_assertions) {
        // Source checkout: apps/desktop/src-tauri -> repo/sidecar/src, system Python, no sign-in.
        let mut cmd = Command::new("python");
        cmd.env("PYTHONPATH", PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../sidecar/src"));
        cmd
    } else {
        // Installed: the embeddable Python's python313._pth already puts ..\sidecar on sys.path
        // (PYTHONPATH is ignored by an embedded interpreter).
        let res = app.path().resource_dir().unwrap_or_default();
        let mut cmd = Command::new(res.join("python").join("python.exe"));
        cmd.env("PERSONALBB_REQUIRE_LOGIN", "1");
        cmd
    };
    if let Some(p) = log {
        rotate_log(p);
        if let Ok(f) = OpenOptions::new().create(true).append(true).open(p) {
            if let Ok(f2) = f.try_clone() {
                cmd.stdout(Stdio::from(f)).stderr(Stdio::from(f2));
            }
        }
    }
    if cfg!(debug_assertions) && std::env::var_os("PERSONALBB_PROFILE").is_none() {
        // A debug shell started without scripts/dev.ps1: the worker's dev profile refuses the real data folder.
        cmd.env("PERSONALBB_PROFILE", "dev");
    }
    // The child listens where this shell probes (in release an inherited PERSONALBB_PORT cannot split them).
    cmd.args(["-m", "personalbb_worker"]).env("PYTHONDONTWRITEBYTECODE", "1").env("PERSONALBB_PORT", worker_port().to_string());
    no_window(&mut cmd);
    cmd
}

/// Cross-process "I am starting the worker" lock: a temp file opened share-exclusive. The OS drops it when this
/// process dies; the handle is not inheritable, so the Python child does not keep it.
fn try_lock() -> Option<File> {
    let path = std::env::temp_dir().join(format!("personalbb-worker-{}.lock", worker_port()));
    let mut o = OpenOptions::new();
    o.create(true).write(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        o.share_mode(0);
    }
    o.open(path).ok()
}

/// Ties the child to this process with a kill-on-close Job Object: if the shell crashes or is killed (e.g. by the
/// installer's "app is running" step during an upgrade) the worker dies with it instead of lingering with
/// python\*.dll locked. Plain kernel32 calls, no extra crate; failure just leaves the old behaviour.
#[cfg(windows)]
fn bind_to_shell(child: &Child) {
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    #[repr(C)]
    #[derive(Default)]
    struct Basic { per_process_time: i64, per_job_time: i64, flags: u32, min_ws: usize, max_ws: usize,
                   active_procs: u32, affinity: usize, priority: u32, sched: u32 }
    #[repr(C)]
    #[derive(Default)]
    struct Extended { basic: Basic, io: [u64; 6], proc_mem: usize, job_mem: usize, peak_proc: usize, peak_job: usize }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(attrs: *const c_void, name: *const u16) -> *mut c_void;
        fn SetInformationJobObject(job: *mut c_void, class: i32, info: *const c_void, len: u32) -> i32;
        fn AssignProcessToJobObject(job: *mut c_void, process: *mut c_void) -> i32;
    }
    const EXTENDED_LIMIT_INFORMATION: i32 = 9;
    const KILL_ON_JOB_CLOSE: u32 = 0x2000;
    static JOB: OnceLock<usize> = OnceLock::new(); // one job for the shell's lifetime; the OS closes it on exit
    let job = *JOB.get_or_init(|| unsafe {
        let j = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if j.is_null() {
            return 0;
        }
        let mut info = Extended::default();
        info.basic.flags = KILL_ON_JOB_CLOSE;
        let ok = SetInformationJobObject(j, EXTENDED_LIMIT_INFORMATION, &info as *const _ as *const c_void,
                                         std::mem::size_of::<Extended>() as u32);
        if ok == 0 { 0 } else { j as usize }
    });
    if job != 0 {
        unsafe { AssignProcessToJobObject(job as *mut c_void, child.as_raw_handle() as *mut c_void) };
    }
}
#[cfg(not(windows))]
fn bind_to_shell(_: &Child) {}

/// Release only: kill the python.exe listening on 127.0.0.1:18100 (an older installed worker). netstat's state
/// column is localised, so listeners are matched by foreign address 0.0.0.0:0 instead of "LISTENING".
fn kill_listener() -> Vec<u32> {
    let run = |args: &[&str], prog: &str| -> String {
        let mut c = Command::new(prog);
        c.args(args).stdin(Stdio::null()).stderr(Stdio::null());
        no_window(&mut c);
        c.output().map(|o| String::from_utf8_lossy(&o.stdout).into_owned()).unwrap_or_default()
    };
    let mut killed = Vec::new();
    let addr = worker_addr();
    for line in run(&["-ano", "-p", "TCP"], "netstat").lines() {
        let cols: Vec<&str> = line.split_whitespace().collect();
        if cols.len() < 5 || cols[1] != addr || cols[2] != "0.0.0.0:0" {
            continue;
        }
        let Ok(pid) = cols[cols.len() - 1].parse::<u32>() else { continue };
        let image = run(&["/FI", &format!("PID eq {pid}"), "/FO", "CSV", "/NH"], "tasklist").to_ascii_lowercase();
        if image.trim_start().starts_with("\"python") && !killed.contains(&pid) {
            run(&["/PID", &pid.to_string(), "/F"], "taskkill");
            killed.push(pid);
        }
    }
    killed
}

fn supervise(app: tauri::AppHandle, sup: Arc<Sup>) {
    let mut starts: VecDeque<Instant> = VecDeque::new(); // spawn attempts in the last minute
    let mut next_try = Instant::now();
    let mut spawned_at = Instant::now();
    let mut ever_spawned = false;
    let mut ever_ready = false;
    let mut child_healthy = false; // the current own child has answered health
    let mut silent = 0u32;
    let mut down = 0u32; // consecutive Down probes while our healthy child is still alive
    let mut stale_done = false;
    while !sup.stopping.load(Ordering::SeqCst) {
        // 1. Did our own child exit?
        let exited = {
            let mut c = sup.child.lock().unwrap();
            match c.as_mut().map(|ch| ch.try_wait()) {
                Some(Ok(Some(st))) => {
                    c.take();
                    Some(st.to_string())
                }
                Some(Err(e)) => {
                    c.take();
                    Some(e.to_string())
                }
                _ => None,
            }
        };
        if let Some(st) = exited {
            *sup.lock.lock().unwrap() = None;
            sup.note(&format!("worker exited ({st})"));
            // Backoff grows with recent starts: 0.5, 1, 2, 4, 8 s.
            next_try = Instant::now() + Duration::from_millis(500u64 << starts.len().min(4));
            sup.set("restarting", "o servidor parou — reiniciando…");
        }
        let own = sup.child.lock().unwrap().is_some();
        if own && ((!child_healthy && spawned_at.elapsed() > START_TIMEOUT) || down >= 20) {
            // Alive but never answered: kill it; the next tick sees the exit and retries.
            if let Some(ch) = sup.child.lock().unwrap().as_mut() {
                let _ = ch.kill();
            }
            sup.note(if down >= 20 { "worker alive but not listening; killed" } else { "worker did not become healthy in 90 s; killed" });
            down = 0;
        }

        match probe() {
            Probe::Ours(version, login) => {
                silent = 0;
                down = 0;
                child_healthy |= own;
                let older = match (&version, &sup.expected_version) {
                    (Some(v), Some(e)) => ver_tuple(v) < ver_tuple(e),
                    _ => false,
                };
                // Release: a worker that skips sign-in (a source-checkout dev worker) would let the installed app in
                // without an account, so it is replaced like an older version; if it survives, the app stays shut.
                let ungated = !login && !cfg!(debug_assertions);
                if (older || ungated) && !own && !stale_done && !cfg!(debug_assertions) {
                    stale_done = true;
                    sup.set("restarting", if ungated { "servidor de desenvolvimento em execução — substituindo…" }
                                          else { "versão antiga do servidor em execução — substituindo…" });
                    let pids = kill_listener();
                    sup.note(&format!("replacing worker {version:?} login={login} (pids {pids:?})"));
                    std::thread::sleep(Duration::from_millis(800));
                    continue;
                }
                if ungated && !own {
                    sup.set("port_in_use", &format!("a porta {} está com um servidor de desenvolvimento (sem login) — feche-o e reabra o PersonalBB", worker_port()));
                    std::thread::sleep(Duration::from_millis(1000));
                    continue;
                }
                let mut s = sup.status.lock().unwrap();
                if s.state != "ready" {
                    s.detail = if own { String::new() } else { "servidor já em execução reutilizado".into() };
                }
                s.state = "ready";
                s.stale = version.is_some() && sup.expected_version.is_some() && version != sup.expected_version;
                s.worker_version = version;
                s.owned = own;
                ever_ready = true;
            }
            Probe::Foreign => {
                silent = 0;
                sup.set("port_in_use", &format!("porta {} ocupada por outro programa", worker_port()));
            }
            Probe::Silent => {
                silent += 1;
                if !own && silent >= 4 {
                    sup.set("port_in_use", &format!("porta {} ocupada por um programa que não responde", worker_port()));
                }
            }
            Probe::Down => {
                silent = 0;
                if own && child_healthy {
                    down += 1;
                    sup.set("restarting", "o servidor parou — reiniciando…");
                }
                if !own && Instant::now() >= next_try {
                    while starts.front().is_some_and(|t| t.elapsed() > Duration::from_secs(60)) {
                        starts.pop_front();
                    }
                    if starts.len() >= MAX_STARTS_PER_MIN {
                        sup.set("failed", "o servidor local falhou várias vezes — veja o log");
                    } else if let Some(lock) = try_lock() {
                        // Re-probe under the lock: another window may have just brought one up.
                        if matches!(probe(), Probe::Down) {
                            starts.push_back(Instant::now());
                            // Spawn under the child mutex: the Exit handler sets `stopping` then takes this mutex,
                            // so a worker is never started after the shell began shutting down.
                            let mut slot = sup.child.lock().unwrap();
                            if sup.stopping.load(Ordering::SeqCst) {
                                break;
                            }
                            match worker_command(&app, sup.log_path.as_ref()).spawn() {
                                Ok(ch) => {
                                    bind_to_shell(&ch);
                                    sup.note(&format!("worker started (pid {})", ch.id()));
                                    *slot = Some(ch);
                                    drop(slot);
                                    *sup.lock.lock().unwrap() = Some(lock);
                                    spawned_at = Instant::now();
                                    child_healthy = false;
                                    let mut s = sup.status.lock().unwrap();
                                    s.owned = false; // true once the new child answers health
                                    if ever_spawned || ever_ready {
                                        s.restarts += 1;
                                        s.state = "restarting";
                                        s.detail = "o servidor parou — reiniciando…".into();
                                    } else {
                                        s.state = "starting";
                                        s.detail = "iniciando o servidor local…".into();
                                    }
                                    ever_spawned = true;
                                }
                                Err(e) => {
                                    sup.note(&format!("could not start the worker: {e}"));
                                    sup.set("failed", &format!("não foi possível iniciar o servidor: {e}"));
                                    next_try = Instant::now() + Duration::from_millis(500u64 << starts.len().min(4));
                                }
                            }
                        }
                    } else {
                        sup.set(if ever_ready { "restarting" } else { "starting" },
                                "outra janela do PersonalBB está iniciando o servidor…");
                    }
                } else if !own && ever_ready && sup.status.lock().unwrap().state == "ready" {
                    sup.set("restarting", "o servidor parou — reiniciando…");
                }
            }
        }
        // Fast polling only while waiting for a start; a foreign/failed port is re-checked every second.
        let pause = match sup.status.lock().unwrap().state { "ready" => 3000, "port_in_use" | "failed" => 1000, _ => 250 };
        std::thread::sleep(Duration::from_millis(pause));
    }
}

/// Opens an https link in the default browser (the update banner's download link): the webview itself does not open
/// new windows. Only https, so a page can never make the shell launch a file or a custom protocol handler.
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    if !is_web_link(&url) {
        return Err("só links https podem ser abertos".into());
    }
    let mut cmd = if cfg!(windows) {
        let mut c = Command::new("rundll32");
        c.args(["url.dll,FileProtocolHandler", &url]);
        c
    } else {
        let mut c = Command::new(if cfg!(target_os = "macos") { "open" } else { "xdg-open" });
        c.arg(&url);
        c
    };
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    no_window(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    std::thread::spawn(move || child.wait()); // reap the launcher
    Ok(())
}

fn is_web_link(url: &str) -> bool {
    url.len() <= 2048
        && url.strip_prefix("https://").is_some_and(|rest| !rest.is_empty() && !rest.starts_with('/'))
        && url.chars().all(|c| c.is_ascii_graphic())
}

#[tauri::command]
fn worker_status(sup: tauri::State<'_, Arc<Sup>>) -> String {
    let s = sup.status.lock().unwrap().clone();
    let opt = |v: &Option<String>| v.as_deref().map(json_esc).unwrap_or_else(|| "null".into());
    let log = sup.log_path.as_ref().map(|p| p.to_string_lossy().into_owned());
    format!(
        "{{\"state\":\"{}\",\"detail\":{},\"restarts\":{},\"log_path\":{},\"worker_version\":{},\"expected_version\":{},\"stale\":{},\"owned\":{},\"port\":{}}}",
        s.state, json_esc(&s.detail), s.restarts, opt(&log), opt(&s.worker_version), opt(&sup.expected_version), s.stale, s.owned,
        worker_port()
    )
}

/// Windows 11 rounds the corners of every top-level window (the undecorated ones too): ask DWM for square corners,
/// as in the Bloomberg terminal. Earlier Windows versions ignore the attribute (the call just fails).
#[cfg(windows)]
fn square_corners<R: tauri::Runtime>(window: &tauri::Window<R>) {
    use std::ffi::c_void;
    const DWMWA_WINDOW_CORNER_PREFERENCE: u32 = 33;
    const DWMWCP_DONOTROUND: u32 = 1;
    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmSetWindowAttribute(hwnd: *mut c_void, attr: u32, value: *const c_void, size: u32) -> i32;
    }
    if let Ok(hwnd) = window.hwnd() {
        let pref = DWMWCP_DONOTROUND;
        unsafe {
            DwmSetWindowAttribute(hwnd.0 as *mut c_void, DWMWA_WINDOW_CORNER_PREFERENCE,
                                  &pref as *const u32 as *const c_void, std::mem::size_of::<u32>() as u32);
        }
    }
}
#[cfg(not(windows))]
fn square_corners<R: tauri::Runtime>(_: &tauri::Window<R>) {}

/// Windows that keep the app running by themselves: the terminal, the Launcher and the components it opens
/// (launcher.ts, "panel-lp-…"). Not the hidden settings window, nor the panels popped out of the terminal, nor the
/// PBQuant Desktop windows ("pbq-…", pbqwindow.ts: pages of the Jupyter server the worker runs).
fn stands_alone(label: &str) -> bool {
    label == "main" || label == "launcher" || label.starts_with("panel-lp-")
}

#[derive(Debug, PartialEq)]
enum AfterClose {
    Nothing,
    Exit,
    /// The terminal closed and the Launcher or its windows stay: the panels popped out of the terminal and the
    /// PBQuant Desktop windows it opened go with it.
    ClosePopOuts(Vec<String>),
}

/// What closing window `closed` does to the app, given the other windows still open.
fn after_close(closed: &str, open: &[String]) -> AfterClose {
    if !stands_alone(closed) {
        return AfterClose::Nothing;
    }
    if !open.iter().any(|l| l != closed && stands_alone(l)) {
        return AfterClose::Exit;
    }
    if closed != "main" {
        return AfterClose::Nothing;
    }
    AfterClose::ClosePopOuts(open.iter().filter(|l| (l.starts_with("panel-") || l.starts_with("pbq-")) && !stands_alone(l)).cloned().collect())
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Arc::new(updates::Updates::default()))
        .invoke_handler(tauri::generate_handler![worker_status, open_external, updates::update_check, updates::update_state,
                                                 updates::update_install])
        // Every window of the app (main, popped-out panels, Launcher, settings) gets square corners once its page loads.
        .on_page_load(|webview, _| {
            let window = webview.window();
            square_corners(&window);
            #[cfg(windows)]
            lp_drag::observe(window);
        })
        // The app ends with the last window that stands alone (after_close): the Launcher and its windows outlive the
        // terminal, while the settings window, which only hides when closed, never keeps the app running.
        .on_window_event(|window, event| {
            if !matches!(event, tauri::WindowEvent::Destroyed) {
                return;
            }
            let app = window.app_handle();
            let open: Vec<String> = app.webview_windows().into_keys().collect();
            match after_close(window.label(), &open) {
                AfterClose::Nothing => {}
                AfterClose::Exit => app.exit(0),
                AfterClose::ClosePopOuts(labels) => {
                    for w in labels.iter().filter_map(|l| app.get_webview_window(l)) {
                        let _ = w.close();
                    }
                }
            }
        })
        .setup(|app| {
            let h = app.handle().clone();
            let sup = Arc::new(Sup {
                status: Mutex::new(Status { state: "starting", detail: String::new(), restarts: 0, worker_version: None, stale: false, owned: false }),
                child: Mutex::new(None),
                lock: Mutex::new(None),
                stopping: AtomicBool::new(false),
                log_path: log_path(&h),
                expected_version: shipped_version(&h),
            });
            app.manage(sup.clone());
            std::thread::Builder::new().name("worker-supervisor".into()).spawn(move || supervise(h, sup))?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building PersonalBB");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            let sup = handle.state::<Arc<Sup>>();
            sup.stopping.store(true, Ordering::SeqCst);
            if let Some(mut child) = sup.child.lock().unwrap().take() {
                let _ = child.kill();
                let _ = child.wait();
            }
            *sup.lock.lock().unwrap() = None;
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classify_health() {
        let ours = b"HTTP/1.0 200 OK\r\nServer: PersonalBBWorker/0.1.0 Python/3.13.1\r\nContent-Type: application/json\r\n\r\n{\"ok\": true, \"version\": \"0.1.0\", \"mode\": \"live\"}";
        assert!(matches!(classify(ours), Probe::Ours(Some(v), false) if v == "0.1.0"));
        let marker = b"HTTP/1.1 200 OK\r\n\r\n{\"ok\":true,\"app\":\"personalbb\",\"version\":\"0.2.0\",\"login\":true}";
        assert!(matches!(classify(marker), Probe::Ours(Some(v), true) if v == "0.2.0"));
        let gated = b"HTTP/1.0 401 Unauthorized\r\nServer: PersonalBBWorker/0.1.0 Python/3.13.1\r\n\r\n{\"error\": \"x\"}";
        assert!(matches!(classify(gated), Probe::Ours(None, false)));
        assert!(matches!(classify(b"HTTP/1.1 404 Not Found\r\nServer: nginx\r\n\r\nnope"), Probe::Foreign));
        assert!(matches!(classify(b"\x16\x03\x01garbage"), Probe::Foreign));
        assert!(matches!(classify(b""), Probe::Silent));
    }

    #[test]
    fn helpers() {
        assert!(ver_tuple("0.1.0") < ver_tuple("0.1.1"));
        assert!(ver_tuple("0.9.0") < ver_tuple("0.10.0"));
        assert!(ver_tuple("1.0.0") >= ver_tuple("1.0.0"));
        assert_eq!(json_esc("C:\\x\"y"), "\"C:\\\\x\\\"y\"");
        assert_eq!(json_str("{\"a\" :  \"b\"}", "a").as_deref(), Some("b"));
        assert!(is_web_link("https://github.com/x/releases/tag/v0.2.0"));
        for bad in ["http://x.com", "file:///C:/x.exe", "https://", "https:///x", "https://a b", "javascript:alert(1)"] {
            assert!(!is_web_link(bad), "{bad}");
        }
    }

    #[test]
    fn the_launcher_outlives_the_terminal() {
        let l = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        // only the terminal (with pop-outs, with the hidden settings): closing it ends the app
        assert_eq!(after_close("main", &l(&["main"])), AfterClose::Exit);
        assert_eq!(after_close("main", &l(&["settings", "panel-x1"])), AfterClose::Exit);
        // the Launcher or one of its windows is open: the app goes on, without the terminal's own pop-outs
        assert_eq!(after_close("main", &l(&["main", "launcher", "panel-x1", "panel-lp-a", "settings"])), AfterClose::ClosePopOuts(l(&["panel-x1"])));
        assert_eq!(after_close("main", &l(&["panel-lp-a"])), AfterClose::ClosePopOuts(vec![]));
        // … until the last of them closes
        assert_eq!(after_close("launcher", &l(&["launcher", "panel-lp-a", "settings"])), AfterClose::Nothing);
        assert_eq!(after_close("panel-lp-a", &l(&["main"])), AfterClose::Nothing);
        assert_eq!(after_close("panel-lp-a", &l(&["panel-lp-a", "settings", "panel-x1"])), AfterClose::Exit);
        // pop-outs and settings change nothing
        assert_eq!(after_close("panel-x1", &l(&["panel-x1"])), AfterClose::Nothing);
        assert_eq!(after_close("settings", &l(&["main"])), AfterClose::Nothing);
        // PBQuant Desktop windows: never keep the app running, and go with the terminal
        assert_eq!(after_close("pbq-main", &l(&["pbq-main"])), AfterClose::Nothing);
        assert_eq!(after_close("main", &l(&["main", "pbq-main", "pbq-app-x"])), AfterClose::Exit);
        assert_eq!(after_close("main", &l(&["main", "launcher", "pbq-main", "pbq-project-a", "panel-lp-a"])),
                   AfterClose::ClosePopOuts(l(&["pbq-main", "pbq-project-a"])));
    }

    #[test]
    fn worker_port_follows_the_slot_only_in_debug() {
        assert_eq!(port_from(false, Some("18111")), DEFAULT_PORT);
        assert_eq!(port_from(false, None), DEFAULT_PORT);
        assert_eq!(port_from(true, Some("18111")), 18111);
        assert_eq!(port_from(true, Some(" 18112 ")), 18112);
        for bad in [None, Some(""), Some("0"), Some("x"), Some("70000")] {
            assert_eq!(port_from(true, bad), DEFAULT_PORT, "{bad:?}");
        }
    }

    #[test]
    fn log_rotation() {
        let dir = std::env::temp_dir().join(format!("pbb-rotate-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let log = dir.join("worker.log");
        assert_eq!(rotated(&log, 3), dir.join("worker.3.log"));
        fs::write(&log, b"small").unwrap();
        rotate_log(&log);
        assert!(log.exists() && !rotated(&log, 1).exists(), "under the limit: untouched");
        for n in 1..=LOG_KEEP {
            fs::write(rotated(&log, n), n.to_string()).unwrap();
        }
        fs::write(&log, vec![b'x'; LOG_MAX_BYTES as usize + 1]).unwrap();
        rotate_log(&log);
        assert!(!log.exists());
        assert_eq!(fs::metadata(rotated(&log, 1)).unwrap().len(), LOG_MAX_BYTES + 1);
        for n in 2..=LOG_KEEP {
            assert_eq!(fs::read_to_string(rotated(&log, n)).unwrap(), (n - 1).to_string());
        }
        assert!(!rotated(&log, LOG_KEEP + 1).exists());
        fs::remove_dir_all(&dir).unwrap();
    }
}
