// Pure helpers of the setup window (no Tauri): registry output, versions, install-folder checks. Tested on their own:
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
}

