// PersonalBB native shell: a WebView window over the web UI plus the local
// Python worker. If a worker is already listening on 127.0.0.1:18100 (dev mode,
// started by scripts/dev.ps1) it is reused; otherwise the shell starts one and
// stops it on exit.
//  * Debug (source checkout): system Python, worker sources from the repo.
//  * Release (installed): the bundled embeddable Python (resources\python) runs the
//    bundled worker (resources\sidecar); sign-in with username + personal key is
//    required (PERSONALBB_REQUIRE_LOGIN=1); the worker log goes to
//    %LOCALAPPDATA%\PersonalBB\logs\worker.log.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, OpenOptions};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{Manager, RunEvent};

const WORKER_ADDR: &str = "127.0.0.1:18100";

struct Worker(Mutex<Option<Child>>);

fn worker_running() -> bool {
    let addr: SocketAddr = WORKER_ADDR.parse().unwrap();
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

fn worker_command(app: &tauri::AppHandle) -> Command {
    if cfg!(debug_assertions) {
        // Source checkout: apps/desktop/src-tauri -> repo/sidecar/src, system Python, no sign-in.
        let mut cmd = Command::new("python");
        cmd.env("PYTHONPATH", PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../sidecar/src"));
        cmd
    } else {
        // Installed: the embeddable Python's python313._pth already puts ..\sidecar on sys.path
        // (PYTHONPATH is ignored by an embedded interpreter).
        let res = app.path().resource_dir().expect("resource dir");
        let mut cmd = Command::new(res.join("python").join("python.exe"));
        cmd.env("PERSONALBB_REQUIRE_LOGIN", "1");
        if let Ok(local) = app.path().app_local_data_dir() {
            let logs = local.parent().map(|p| p.join("PersonalBB").join("logs")).unwrap_or(local.join("logs"));
            if fs::create_dir_all(&logs).is_ok() {
                if let Ok(f) = OpenOptions::new().create(true).append(true).open(logs.join("worker.log")) {
                    if let Ok(f2) = f.try_clone() {
                        cmd.stdout(Stdio::from(f)).stderr(Stdio::from(f2));
                    }
                }
            }
        }
        cmd
    }
}

fn spawn_worker(app: &tauri::AppHandle) -> Option<Child> {
    if worker_running() {
        return None;
    }
    let mut cmd = worker_command(app);
    cmd.args(["-m", "personalbb_worker"]).env("PYTHONDONTWRITEBYTECODE", "1");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    match cmd.spawn() {
        Ok(child) => Some(child),
        Err(e) => {
            eprintln!("could not start the PersonalBB worker: {e}");
            None
        }
    }
}

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            let child = spawn_worker(app.handle());
            app.manage(Worker(Mutex::new(child)));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building PersonalBB");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mut child) = handle.state::<Worker>().0.lock().unwrap().take() {
                let _ = child.kill();
            }
        }
    });
}
