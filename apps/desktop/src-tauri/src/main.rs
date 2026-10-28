// PersonalBB native shell: a WebView window over the web UI plus the local
// Python worker. If a worker is already listening on 127.0.0.1:18100 (dev mode,
// started by scripts/dev.ps1) it is reused; otherwise the shell starts one from
// the bundled worker sources using the system Python and stops it on exit.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{Manager, RunEvent};

const WORKER_ADDR: &str = "127.0.0.1:18100";

struct Worker(Mutex<Option<Child>>);

fn worker_running() -> bool {
    let addr: SocketAddr = WORKER_ADDR.parse().unwrap();
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

fn worker_src(app: &tauri::AppHandle) -> PathBuf {
    if cfg!(debug_assertions) {
        // Source checkout: apps/desktop/src-tauri -> repo/sidecar/src
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../sidecar/src")
    } else {
        app.path().resource_dir().expect("resource dir").join("sidecar")
    }
}

fn spawn_worker(app: &tauri::AppHandle) -> Option<Child> {
    if worker_running() {
        return None;
    }
    let mut cmd = Command::new("python");
    cmd.args(["-m", "personalbb_worker"])
        .env("PYTHONPATH", worker_src(app))
        .env("PYTHONDONTWRITEBYTECODE", "1");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    match cmd.spawn() {
        Ok(child) => Some(child),
        Err(e) => {
            eprintln!("could not start worker (is Python 3.11+ on PATH?): {e}");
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
