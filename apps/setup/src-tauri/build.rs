// The NSIS installer that the setup window runs is embedded at build time (scripts\package.ps1 sets
// PBB_SETUP_PAYLOAD to the freshly built PersonalBB_<version>_x64-setup.exe). Without it (cargo check, a dev build)
// an empty payload is embedded and the window says it cannot install.
use std::{env, fs, path::PathBuf};

fn main() {
    println!("cargo:rerun-if-env-changed=PBB_SETUP_PAYLOAD");
    println!("cargo:rerun-if-env-changed=PBB_SETUP_EXPECTED_BYTES");
    let out = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR"));
    let payload = match env::var("PBB_SETUP_PAYLOAD") {
        Ok(p) if !p.trim().is_empty() => {
            let p = PathBuf::from(p.trim());
            assert!(p.is_file(), "PBB_SETUP_PAYLOAD points to a missing file: {}", p.display());
            println!("cargo:rerun-if-changed={}", p.display());
            p
        }
        _ => {
            let f = out.join("no-payload.bin");
            fs::write(&f, b"").expect("write empty payload");
            f
        }
    };
    println!("cargo:rustc-env=PBB_SETUP_PAYLOAD_FILE={}", payload.display());
    let expected = env::var("PBB_SETUP_EXPECTED_BYTES").ok().and_then(|v| v.trim().parse::<u64>().ok()).unwrap_or(0);
    println!("cargo:rustc-env=PBB_SETUP_EXPECTED={expected}");

    // Optional packs (PBQuant Desktop): the packs manifest that ships inside the installer (default: this checkout's
    // sidecar\packs\packs.json, the file package.ps1 bundles) and whether the installer's wheelhouse carries the pack
    // wheels. PBB_SETUP_PACKS_BUNDLED=1 only for a full build (not -NoPacks); unset = the option is not offered.
    println!("cargo:rerun-if-env-changed=PBB_SETUP_PACKS_JSON");
    println!("cargo:rerun-if-env-changed=PBB_SETUP_PACKS_BUNDLED");
    let manifest_dir = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let packs = match env::var("PBB_SETUP_PACKS_JSON") {
        Ok(p) if !p.trim().is_empty() => PathBuf::from(p.trim()),
        _ => manifest_dir.join("../../../sidecar/packs/packs.json"),
    };
    let packs = if packs.is_file() {
        println!("cargo:rerun-if-changed={}", packs.display());
        packs
    } else {
        let f = out.join("no-packs.json");
        fs::write(&f, b"").expect("write empty packs manifest");
        f
    };
    println!("cargo:rustc-env=PBB_SETUP_PACKS_FILE={}", packs.display());
    let bundled = env::var("PBB_SETUP_PACKS_BUNDLED").map(|v| v.trim() == "1").unwrap_or(false);
    println!("cargo:rustc-env=PBB_SETUP_PACKS_BUNDLED={}", if bundled { "1" } else { "0" });
    tauri_build::build()
}
