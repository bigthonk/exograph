//! Builds the web UI into the binary (docs/decisions/2026-12-21-embedded-ui.md).
//!
//! With the `ui` feature (on by default), every file under `ui/dist/`, the output of
//! `npm run build` in `ui/`, is listed in `$OUT_DIR/ui_assets.rs` with its bytes taken
//! by `include_bytes!`, and `src/mcp/api/assets.rs` includes that list. A file `x.gz`
//! beside `x` is `x` compressed, served to clients that accept gzip.
//!
//! Without `ui/dist/` (a checkout where the UI was never built, or the crate as
//! published), or without the feature, the list is empty: the binary builds as before
//! and its UI pages say how to build the UI. Set `EXOGRAPH_REQUIRE_UI=1` to fail the
//! build instead, as a release does, so that no release ships without its UI.
//!
//! No dependency, no network, nothing written outside `$OUT_DIR`.

use std::fmt::Write as _;
use std::path::{Path, PathBuf};

/// The most bytes the UI may add to the binary, compressed copies included.
const MAX_UI_BYTES: u64 = 64 * 1024 * 1024;

fn main() {
    println!("cargo::rerun-if-changed=build.rs");
    println!("cargo::rerun-if-env-changed=EXOGRAPH_REQUIRE_UI");
    let out_dir = PathBuf::from(std::env::var_os("OUT_DIR").expect("cargo sets OUT_DIR"));
    let manifest_dir = PathBuf::from(
        std::env::var_os("CARGO_MANIFEST_DIR").expect("cargo sets CARGO_MANIFEST_DIR"),
    );
    let required = std::env::var_os("EXOGRAPH_REQUIRE_UI").is_some_and(|v| v == "1");
    let feature = std::env::var_os("CARGO_FEATURE_UI").is_some();
    let dist = manifest_dir.join("ui").join("dist");

    let mut files = Vec::new();
    if feature {
        if dist.join("index.html").is_file() {
            println!("cargo::rerun-if-changed=ui/dist");
            collect(&dist, &dist, &mut files);
        } else {
            // Watching ui/ notices when `npm run build` makes ui/dist. A path that does
            // not exist would rerun this script, and rebuild the crate, every time.
            if manifest_dir.join("ui").is_dir() {
                println!("cargo::rerun-if-changed=ui");
            }
            if required {
                panic!(
                    "EXOGRAPH_REQUIRE_UI=1, but {} has no index.html: run `npm ci && npm run \
                     build` in ui/ first",
                    dist.display()
                );
            }
        }
    } else if required {
        panic!("EXOGRAPH_REQUIRE_UI=1, but the `ui` feature is off");
    }
    files.sort();

    let mut total: u64 = 0;
    let mut code = String::from(
        "// Written by build.rs from ui/dist; do not edit.\nstatic FILES: &[File] = &[\n",
    );
    for (path, file) in &files {
        let gzip = {
            let mut name = file.clone().into_os_string();
            name.push(".gz");
            PathBuf::from(name)
        };
        let bytes = std::fs::read(file).unwrap_or_else(|e| panic!("read {}: {e}", file.display()));
        total += bytes.len() as u64;
        let gzip_expr = if gzip.is_file() {
            total += std::fs::metadata(&gzip).map(|m| m.len()).unwrap_or(0);
            format!("Some(include_bytes!({:?}))", utf8(&gzip))
        } else {
            "None".to_string()
        };
        writeln!(
            code,
            "    File {{ path: {path:?}, etag: \"\\\"{:016x}\\\"\", body: include_bytes!({:?}), gzip: {gzip_expr} }},",
            fnv1a(&bytes),
            utf8(file),
        )
        .expect("writing to a String");
    }
    code.push_str("];\n");
    assert!(
        total <= MAX_UI_BYTES,
        "ui/dist holds {total} bytes, more than the {MAX_UI_BYTES} the binary takes"
    );
    let target = out_dir.join("ui_assets.rs");
    // Unchanged output is not written again, so nothing that includes it is rebuilt.
    if std::fs::read_to_string(&target).ok().as_deref() != Some(code.as_str()) {
        std::fs::write(&target, code).unwrap_or_else(|e| panic!("write {}: {e}", target.display()));
    }
}

/// Every file under `dir`, as its URL path below `dist` and its place on disk; a `.gz`
/// file is left out, as the compressed copy of the file beside it. Hidden files are
/// left out.
fn collect(dist: &Path, dir: &Path, out: &mut Vec<(String, PathBuf)>) {
    let entries = std::fs::read_dir(dir).unwrap_or_else(|e| panic!("read {}: {e}", dir.display()));
    for entry in entries {
        let entry = entry.unwrap_or_else(|e| panic!("read {}: {e}", dir.display()));
        let path = entry.path();
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if name.starts_with('.') {
            continue;
        }
        let kind = entry
            .file_type()
            .unwrap_or_else(|e| panic!("read {}: {e}", path.display()));
        if kind.is_dir() {
            collect(dist, &path, out);
        } else if kind.is_file() && !name.ends_with(".gz") {
            let relative = path.strip_prefix(dist).expect("under ui/dist");
            let url: Vec<String> = relative
                .components()
                .map(|c| utf8(Path::new(c.as_os_str())).to_string())
                .collect();
            out.push((format!("/{}", url.join("/")), path));
        }
    }
}

fn utf8(path: &Path) -> &str {
    path.to_str()
        .unwrap_or_else(|| panic!("{} is not valid UTF-8", path.display()))
}

/// FNV-1a, 64 bits: an entity tag that changes with the file, not a checksum anyone
/// relies on.
fn fnv1a(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x0100_0000_01b3);
    }
    hash
}
