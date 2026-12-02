// Pure helpers of the setup window (no Tauri, no crates): registry output, versions, install-folder checks, and the
// optional PBQuant Desktop packs step (which packs, how much space, the packs CLI's output). Tested on their own:
//   rustc --edition 2021 --test src/logic.rs -o <scratch>\logic-tests.exe && <scratch>\logic-tests.exe
use std::path::{Path, PathBuf};

/// Folders under %LOCALAPPDATA%\PersonalBB that hold the user's data: never an install target, never walked.
pub const DATA_DIRS: [&str; 3] = ["state", "data", "backups"];

/// `reg query` output -> (name, value) pairs. Lines look like "    DisplayVersion    REG_SZ    0.1.0".
pub fn parse_reg(text: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for line in text.lines() {
        let t = line.trim();
        let Some((name, rest)) = t.split_once("    ") else { continue };
        let rest = rest.trim_start();
        match rest.split_once("    ") {
            Some((ty, val)) if ty.starts_with("REG_") => out.push((name.to_string(), val.trim().to_string())),
            None if rest.starts_with("REG_") => out.push((name.to_string(), String::new())),
            _ => {}
        }
    }
    out
}

/// "1.2.3" (pre-release / build suffixes ignored) -> comparable triple.
pub fn ver(v: &str) -> (u64, u64, u64) {
    let core = v.trim().trim_start_matches('v').split(['-', '+']).next().unwrap_or("");
    let mut it = core.split('.').map(|p| p.parse::<u64>().unwrap_or(0));
    (it.next().unwrap_or(0), it.next().unwrap_or(0), it.next().unwrap_or(0))
}

pub fn norm(p: &Path) -> String {
    p.to_string_lossy().replace('/', "\\").trim_end_matches('\\').to_lowercase()
}

/// Checks a folder typed or picked by the user. Returns the cleaned path or an error key for the page.
pub fn check_dir(raw: &str, root: &Path, current: Option<&Path>) -> Result<PathBuf, &'static str> {
    let s = raw.trim().trim_matches('"').replace('/', "\\");
    let s = s.trim_end_matches('\\');
    if s.is_empty() {
        return Err("dir-empty");
    }
    let p = PathBuf::from(s);
    let b = s.as_bytes();
    // A full local path: "X:\something" (no UNC, no relative paths, no drive root).
    if !(b.len() > 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && b[2] == b'\\') {
        return Err("dir-absolute");
    }
    if s[3..].chars().any(|c| matches!(c, '<' | '>' | '"' | '|' | '?' | '*' | ':') || c.is_control()) {
        return Err("dir-chars");
    }
    let n = norm(&p);
    for d in DATA_DIRS {
        let data = norm(&root.join(d));
        if n == data || n.starts_with(&format!("{data}\\")) {
            return Err("dir-data");
        }
    }
    if let Some(cur) = current {
        if n != norm(cur) {
            return Err("dir-moved"); // an update stays where the app is (the updater and shortcuts point there)
        }
    }
    Ok(p)
}

// ------------------------------------------------------------------ optional packs (PBQuant Desktop)

/// The pack the setup window offers ("Install PBQuant Desktop too").
pub const PBQUANT: &str = "pbquant";

/// One pack of the bundled manifest (sidecar/packs/packs.json), as far as the setup needs it.
#[derive(Clone, Debug, PartialEq)]
pub struct PackInfo {
    pub id: String,
    pub requires: Vec<String>,
    pub disk_mb: f64,
    pub dists: usize,
}

/// Packs to install so that `want` works, dependencies first, without those `present` says are there already.
/// None when `want` or one of its requirements is not in the manifest (or the requirements loop).
pub fn install_plan(packs: &[PackInfo], want: &str, present: &dyn Fn(&str) -> bool) -> Option<Vec<String>> {
    fn visit(packs: &[PackInfo], id: &str, present: &dyn Fn(&str) -> bool, out: &mut Vec<String>, path: &mut Vec<String>) -> bool {
        if out.iter().any(|o| o == id) || present(id) {
            return true;
        }
        if path.iter().any(|p| p == id) {
            return false; // a requirements cycle: refuse rather than guess an order
        }
        let Some(p) = packs.iter().find(|p| p.id == id) else { return false };
        path.push(id.to_string());
        for r in &p.requires {
            if !visit(packs, r, present, out, path) {
                return false;
            }
        }
        path.pop();
        out.push(id.to_string());
        true
    }
    let mut out = Vec::new();
    visit(packs, want, present, &mut out, &mut Vec::new()).then_some(out)
}

/// Disk space (MB) the planned packs take once unpacked (the manifest's `size_mb.disk`).
pub fn plan_disk_mb(packs: &[PackInfo], plan: &[String]) -> f64 {
    plan.iter().filter_map(|id| packs.iter().find(|p| &p.id == id)).map(|p| p.disk_mb).sum()
}

/// What the options screen shows for PBQuant Desktop.
#[derive(Clone, Debug, PartialEq)]
pub enum PbqOption {
    /// Not offered; the key says why: "no-pack" (this installer has no such pack), "not-bundled" (built without the
    /// wheels, package.ps1 -NoPacks), "no-manifest" (no usable manifest embedded).
    Unavailable(&'static str),
    /// Already installed: nothing to do (no checkbox the user could untick expecting a removal).
    Installed,
    /// A checkbox: these packs, in this order, need about `disk_mb` more.
    Offer { plan: Vec<String>, disk_mb: f64 },
}

pub fn pbq_option(packs: &[PackInfo], bundled: bool, present: &dyn Fn(&str) -> bool) -> PbqOption {
    if packs.is_empty() {
        return PbqOption::Unavailable("no-manifest");
    }
    if !packs.iter().any(|p| p.id == PBQUANT) {
        return PbqOption::Unavailable("no-pack");
    }
    match install_plan(packs, PBQUANT, present) {
        None => PbqOption::Unavailable("no-pack"),
        Some(plan) if plan.is_empty() => PbqOption::Installed,
        Some(_) if !bundled => PbqOption::Unavailable("not-bundled"),
        Some(plan) => {
            let disk_mb = plan_disk_mb(packs, &plan);
            PbqOption::Offer { plan, disk_mb }
        }
    }
}

/// `python -m personalbb_worker.packs status` -> (pack, status) pairs. Pack lines look like
/// "  analysis  installed  disk=310.2 sources=['wheelhouse']"; the header lines are skipped.
pub fn parse_status(text: &str) -> Vec<(String, String)> {
    text.lines()
        .filter(|l| l.starts_with("  ") && l.contains(" disk="))
        .filter_map(|l| {
            let mut it = l.split_whitespace();
            Some((it.next()?.to_string(), it.next()?.to_string()))
        })
        .collect()
}

/// A status the packs installer need not touch ("system": importable from the interpreter itself).
pub fn status_present(status: &str) -> bool {
    matches!(status, "installed" | "system")
}

/// Why an `install` run of the packs CLI failed, as a key the page translates: "busy" (another PersonalBB window or
/// install holds the packs lock), "wheelhouse" (wheels missing or not matching the lock), "requires" (a required pack
/// is missing), "python" (wrong interpreter), "timeout" (pip or the import check timed out), "space" (disk full), or
/// "other:<the CLI's last error line>".
pub fn pack_failure(code: Option<i32>, stdout: &str, stderr: &str) -> String {
    let last = |t: &str| t.lines().rev().map(str::trim).find(|l| l.starts_with("error:")).map(|l| l["error:".len()..].trim().to_string());
    let line = last(stderr).or_else(|| last(stdout)).unwrap_or_default();
    let all = format!("{stdout}\n{stderr}").to_lowercase();
    let low = line.to_lowercase();
    if low.contains("another personalbb window") || low.contains("another pack job") {
        "busy".into()
    } else if low.contains("wheelhouse unusable") || low.contains("sha256 differs") || low.contains("no wheel in the wheelhouse") {
        "wheelhouse".into()
    } else if low.contains("needs pack") {
        "requires".into()
    } else if low.contains("is not the packs' target") {
        "python".into()
    } else if low.contains("timed out") {
        "timeout".into()
    } else if all.contains("no space left") || all.contains("not enough space") || all.contains("errno 28") {
        "space".into()
    } else if !line.is_empty() {
        format!("other:{}", one_line(&line, 160))
    } else {
        match code {
            Some(c) => format!("other:exit {c}"),
            None => "other:killed".into(),
        }
    }
}

/// A message on one line of at most `max` characters.
pub fn one_line(s: &str, max: usize) -> String {
    let s = s.split_whitespace().collect::<Vec<_>>().join(" ");
    if s.chars().count() <= max {
        s
    } else {
        s.chars().take(max.saturating_sub(1)).collect::<String>() + "…"
    }
}

/// Where one pack install stands, from the CLI's stdout lines so far.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct PackProgress {
    pub processed: usize, // wheels pip picked up ("Processing …whl")
    pub unpacking: bool,  // "Installing collected packages": pip writes the files (the long part)
    pub verifying: bool,  // pip done ("Successfully installed"): the import check runs
    pub last_wheel: Option<String>,
}

impl PackProgress {
    pub fn feed(&mut self, line: &str) {
        let t = line.trim();
        if let Some(rest) = t.strip_prefix("Processing ") {
            self.processed += 1;
            let file = rest.split(" (from").next().unwrap_or(rest).trim();
            let name = file.rsplit(['\\', '/']).next().unwrap_or(file);
            let mut parts = name.trim_end_matches(".whl").split('-');
            if let (Some(n), Some(v)) = (parts.next(), parts.next()) {
                self.last_wheel = Some(format!("{n} {v}"));
            }
        } else if t.starts_with("Installing collected packages") {
            self.unpacking = true;
        } else if t.starts_with("Successfully installed") {
            self.verifying = true;
        }
    }

    /// Share of this pack's install done (0..1): collecting the wheels is quick (up to 0.15), unpacking is most of the
    /// time (stays at 0.15; the page shows the elapsed time meanwhile), then the import check (0.9).
    pub fn fraction(&self, dists: usize) -> f64 {
        if self.verifying {
            0.9
        } else if self.unpacking {
            0.15
        } else if dists > 0 {
            0.15 * (self.processed.min(dists) as f64 / dists as f64)
        } else {
            0.0
        }
    }
}

/// Progress of the whole packs step: the packs already done plus a share of the current one, weighted by disk size.
pub fn plan_fraction(packs: &[PackInfo], plan: &[String], done: usize, current: f64) -> f64 {
    let w = |id: &String| packs.iter().find(|p| &p.id == id).map(|p| p.disk_mb.max(1.0)).unwrap_or(1.0);
    let total: f64 = plan.iter().map(w).sum();
    if total <= 0.0 {
        return 0.0;
    }
    let before: f64 = plan.iter().take(done).map(w).sum();
    let cur = plan.get(done).map(w).unwrap_or(0.0) * current.clamp(0.0, 1.0);
    ((before + cur) / total).clamp(0.0, 1.0)
}

/// The packs line of the done screen: None (not chosen), "ok", "already" (nothing was needed), or "error:<key>".
pub fn packs_outcome(chosen: bool, result: Option<Result<usize, String>>) -> Option<String> {
    if !chosen {
        return None;
    }
    Some(match result {
        Some(Ok(0)) => "already".into(),
        Some(Ok(_)) => "ok".into(),
        Some(Err(key)) => format!("error:{key}"),
        None => "error:other:not run".into(),
    })
}

/// Environment variables the packs CLI must not inherit from the setup window: they would move the packs, the state,
/// the wheelhouse or the interpreter's paths away from what the installed app uses.
pub fn scrub_env_var(name: &str) -> bool {
    let n = name.to_ascii_uppercase();
    n.starts_with("PERSONALBB_") || n.starts_with("PYTHON")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reg_output_is_parsed() {
        let text = "\r\nHKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\PersonalBB\r\n    \
                    MainBinaryName    REG_SZ    personalbb.exe\r\n    DisplayVersion    REG_SZ    0.1.0\r\n    \
                    InstallLocation    REG_SZ    \"E:\\My Apps\\PersonalBB\"\r\n    NoModify    REG_DWORD    0x1\r\n    Empty    REG_SZ\r\n";
        let v = parse_reg(text);
        assert!(v.contains(&("DisplayVersion".into(), "0.1.0".into())));
        assert!(v.contains(&("InstallLocation".into(), "\"E:\\My Apps\\PersonalBB\"".into())));
        assert!(v.contains(&("Empty".into(), String::new())));
        assert_eq!(v.len(), 5);
    }

    #[test]
    fn versions_compare() {
        assert!(ver("0.1.10") > ver("0.1.9"));
        assert_eq!(ver("v1.2.3-beta+5"), (1, 2, 3));
        assert!(ver("0.2.0") > ver("0.1.99"));
    }

    #[test]
    fn folders_are_checked() {
        let root = Path::new(r"C:\Users\u\AppData\Local\PersonalBB");
        assert!(check_dir(r"C:\Users\u\AppData\Local\PersonalBB", root, None).is_ok());
        assert!(check_dir(r"D:\Apps\PersonalBB\", root, None).is_ok());
        assert_eq!(check_dir(r"C:\Users\u\AppData\Local\PersonalBB\state", root, None), Err("dir-data"));
        assert_eq!(check_dir(r"c:/users/u/appdata/local/personalbb/DATA/x", root, None), Err("dir-data"));
        assert_eq!(check_dir(r"C:\", root, None), Err("dir-absolute"));
        assert_eq!(check_dir(r"Apps\PBB", root, None), Err("dir-absolute"));
        assert_eq!(check_dir(r"\\server\share\PBB", root, None), Err("dir-absolute"));
        assert_eq!(check_dir(r"D:\a|b", root, None), Err("dir-chars"));
        assert_eq!(check_dir("  ", root, None), Err("dir-empty"));
        assert_eq!(check_dir(r"D:\Other", root, Some(Path::new(r"E:\PersonalBB"))), Err("dir-moved"));
        assert!(check_dir(r"e:\personalbb", root, Some(Path::new(r"E:\PersonalBB"))).is_ok());
    }

    fn manifest() -> Vec<PackInfo> {
        let p = |id: &str, req: &[&str], disk: f64, dists: usize| PackInfo {
            id: id.into(),
            requires: req.iter().map(|r| r.to_string()).collect(),
            disk_mb: disk,
            dists,
        };
        vec![p("schema", &[], 11.0, 5), p("analysis", &[], 310.0, 13), p("plots", &["analysis"], 66.0, 8), p(PBQUANT, &["analysis"], 273.0, 92)]
    }

    #[test]
    fn plan_installs_requirements_first_and_skips_present_ones() {
        let m = manifest();
        assert_eq!(install_plan(&m, PBQUANT, &|_| false), Some(vec!["analysis".to_string(), PBQUANT.to_string()]));
        assert_eq!(install_plan(&m, PBQUANT, &|id| id == "analysis"), Some(vec![PBQUANT.to_string()]));
        assert_eq!(install_plan(&m, PBQUANT, &|id| id == PBQUANT), Some(vec![]));
        assert_eq!(install_plan(&m, "nope", &|_| false), None);
        let mut broken = m.clone();
        broken.retain(|p| p.id != "analysis");
        assert_eq!(install_plan(&broken, PBQUANT, &|_| false), None);
        let mut cyc = m.clone();
        cyc[1].requires = vec![PBQUANT.into()];
        assert_eq!(install_plan(&cyc, PBQUANT, &|_| false), None);
        assert_eq!(plan_disk_mb(&m, &["analysis".into(), PBQUANT.into()]), 583.0);
    }

    #[test]
    fn option_states() {
        let m = manifest();
        assert_eq!(pbq_option(&m, true, &|_| false), PbqOption::Offer { plan: vec!["analysis".into(), PBQUANT.into()], disk_mb: 583.0 });
        assert_eq!(pbq_option(&m, true, &|id| id == "analysis"), PbqOption::Offer { plan: vec![PBQUANT.into()], disk_mb: 273.0 });
        assert_eq!(pbq_option(&m, true, &|_| true), PbqOption::Installed);
        assert_eq!(pbq_option(&m, false, &|_| true), PbqOption::Installed); // installed earlier: still "nothing to do"
        assert_eq!(pbq_option(&m, false, &|_| false), PbqOption::Unavailable("not-bundled"));
        assert_eq!(pbq_option(&m[..3], true, &|_| false), PbqOption::Unavailable("no-pack"));
        assert_eq!(pbq_option(&[], true, &|_| false), PbqOption::Unavailable("no-manifest"));
    }

    #[test]
    fn status_output_is_parsed() {
        // Real output of `python -m personalbb_worker.packs status` (2026-12-02), CRLF as on Windows.
        let text = "target cp313-win_amd64  python 3.13.17  dir C:\\x\\packs\r\n\
                    wheelhouse: {'present': True, 'path': 'C:\\\\a', 'complete': False}  install_supported: True\r\n  \
                    schema    installed  disk=10.8 sources=['wheelhouse', 'pypi']\r\n  \
                    analysis  missing    disk=None sources=['pypi']\r\n  \
                    pbquant   outdated   disk=280.1 sources=['wheelhouse']\r\n";
        let v = parse_status(text);
        let want: Vec<(String, String)> =
            [("schema", "installed"), ("analysis", "missing"), ("pbquant", "outdated")].iter().map(|(a, b)| (a.to_string(), b.to_string())).collect();
        assert_eq!(v, want);
        assert!(status_present("installed") && status_present("system"));
        assert!(!status_present("outdated") && !status_present("broken") && !status_present("missing") && !status_present("error"));
    }

    #[test]
    fn cli_failures_are_classified() {
        // Real messages of personalbb_worker.packs (2026-12-02).
        let busy = "error: outra janela do PersonalBB está instalando/removendo pacotes: aguarde e tente de novo. / another PersonalBB window is installing or removing packs: wait and try again.\n";
        assert_eq!(pack_failure(Some(1), "", busy), "busy");
        assert_eq!(pack_failure(Some(1), "", "error: wheelhouse unusable: wheel formulaic==1.2.2 ausente do wheelhouse / wheel formulaic==1.2.2 missing from the wheelhouse\n"), "wheelhouse");
        assert_eq!(pack_failure(Some(1), "", "error: o pacote 'pbquant' exige 'analysis' instalado antes / pack 'pbquant' needs pack 'analysis' first\n"), "requires");
        assert_eq!(pack_failure(Some(1), "wheelhouse: pip install pbquant\nerror: pip excedeu o tempo limite (1200 s) / pip timed out after 1200 s\n", ""), "timeout");
        assert_eq!(pack_failure(Some(1), "ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device\nerror: pip exited with code 1\n", ""), "space");
        assert_eq!(pack_failure(Some(1), "x\nerror: import check failed: ImportError: DLL load failed\n", ""), "other:import check failed: ImportError: DLL load failed");
        assert_eq!(pack_failure(Some(3), "", ""), "other:exit 3");
        assert_eq!(pack_failure(None, "", ""), "other:killed");
        assert_eq!(one_line("a\n  b", 10), "a b");
        assert_eq!(one_line("abcdefghijk", 5), "abcd…");
    }

    #[test]
    fn progress_follows_pip_output() {
        let mut p = PackProgress::default();
        p.feed("wheelhouse: pip install analysis");
        assert_eq!(p.fraction(13), 0.0);
        p.feed(r"Processing C:\App\wheelhouse\numpy-2.5.4-cp313-cp313-win_amd64.whl (from -r C:\T\requirements.txt (line 1))");
        assert_eq!(p.processed, 1);
        assert_eq!(p.last_wheel.as_deref(), Some("numpy 2.5.4"));
        assert!(p.fraction(13) > 0.0 && p.fraction(13) < 0.15);
        p.feed("Installing collected packages: numpy, pandas");
        assert_eq!(p.fraction(13), 0.15);
        p.feed("Successfully installed numpy-2.5.4");
        assert_eq!(p.fraction(13), 0.9);
        let m = manifest();
        let plan = vec!["analysis".to_string(), PBQUANT.to_string()];
        assert_eq!(plan_fraction(&m, &plan, 0, 0.0), 0.0);
        assert!((plan_fraction(&m, &plan, 1, 0.0) - 310.0 / 583.0).abs() < 1e-9);
        assert_eq!(plan_fraction(&m, &plan, 2, 0.0), 1.0);
    }

    #[test]
    fn done_screen_outcome_and_env() {
        assert_eq!(packs_outcome(false, Some(Ok(2))), None);
        assert_eq!(packs_outcome(true, Some(Ok(2))).as_deref(), Some("ok"));
        assert_eq!(packs_outcome(true, Some(Ok(0))).as_deref(), Some("already"));
        assert_eq!(packs_outcome(true, Some(Err("busy".into()))).as_deref(), Some("error:busy"));
        assert!(scrub_env_var("PERSONALBB_PACKS_DIR") && scrub_env_var("personalbb_profile") && scrub_env_var("PYTHONPATH"));
        assert!(!scrub_env_var("PATH") && !scrub_env_var("LOCALAPPDATA") && !scrub_env_var("TEMP"));
    }
}

