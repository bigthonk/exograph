//! The complete program against the reference binary over one stdio session. Cargo
//! only: this file is outside `src/`, so the Rattle build never sees it, and it starts
//! programs. It passes without doing anything when the reference binary
//! (`<repository>/target/release/exograph`) has not been built.
//!
//! Both binaries take the indexer lease of their root and serve as the `indexer`, so
//! the answers are compared as they are, `server.role` included. (`exo_cli`'s own
//! comparison runs the skeleton, which never indexes.)

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

fn reference() -> Option<PathBuf> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../../target/release/exograph");
    if path.is_file() {
        Some(path)
    } else {
        eprintln!("skipped: no reference binary at {}", path.display());
        None
    }
}

/// Runs `binary`, copied to the same path in a fresh sandbox, with `args` and an empty
/// environment, a home of its own and nothing on `PATH`; standard output, standard
/// error and the exit code.
fn run(binary: &Path, sandbox: &Path, args: &[&str], input: &str) -> (String, String, Option<i32>) {
    let exe = sandbox.join("x/exograph");
    let mut child = Command::new(&exe)
        .args(args)
        .current_dir(sandbox.join("work"))
        .env_clear()
        .env("HOME", sandbox.join("home"))
        .env("PATH", sandbox.join("emptybin"))
        .env("USER", "dan")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap_or_else(|e| panic!("start {}: {e}", binary.display()));
    {
        use std::io::Write;
        let mut stdin = child.stdin.take().unwrap();
        let _ = stdin.write_all(input.as_bytes());
    }
    let output = child.wait_with_output().unwrap();
    (
        String::from_utf8_lossy(&output.stdout).into_owned(),
        String::from_utf8_lossy(&output.stderr).into_owned(),
        output.status.code(),
    )
}

/// `init`, then one stdio session; the session's answers as sorted lines, its exit
/// code and the first line of its standard error.
fn session(binary: &Path, sandbox: &Path, input: &str) -> (String, Option<i32>, String) {
    let _ = std::fs::remove_dir_all(sandbox);
    for dir in ["home", "x", "work", "emptybin"] {
        std::fs::create_dir_all(sandbox.join(dir)).unwrap();
    }
    std::fs::copy(binary, sandbox.join("x/exograph")).unwrap();
    let (_, err, code) = run(binary, sandbox, &["init", "--root", "r", "--no-clients"], "");
    assert_eq!(code, Some(0), "{err}");
    let (out, err, code) =
        run(binary, sandbox, &["serve", "--root", "r", "--as", "agent:cursor", "--for", "person:dan"], input);
    // The reference answers a ping while a tool call is still running, so its lines
    // can come in another order; this build answers in the order asked.
    let mut lines: Vec<&str> = out.lines().collect();
    lines.sort();
    let first = err.lines().next().unwrap_or_default().to_string();
    (lines.join("\n"), code, first)
}

#[test]
fn a_stdio_session_gives_the_same_answers_as_the_indexer() {
    let Some(reference) = reference() else {
        return;
    };
    let input = concat!(
        "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{},\"clientInfo\":{\"name\":\"t\",\"version\":\"1\"}}}\n",
        "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"status\",\"arguments\":{\"verbosity\":\"detailed\"}}}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":4,\"method\":\"tools/call\",\"params\":{\"name\":\"status\",\"arguments\":{\"nope\":1}}}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":5,\"method\":\"tools/call\",\"params\":{\"name\":\"nosuch\",\"arguments\":{}}}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":6,\"method\":\"ping\"}\n",
    );
    let sandbox = std::env::temp_dir().join(format!("exograph-ref-{}-stdio", std::process::id()));
    std::fs::create_dir_all(&sandbox).unwrap();
    let sandbox = std::fs::canonicalize(&sandbox).unwrap();
    let ours = PathBuf::from(env!("CARGO_BIN_EXE_exograph"));
    let expected = session(&reference, &sandbox, input);
    let found = session(&ours, &sandbox, input);
    assert!(expected.0.contains("\"id\":6"), "{}", expected.0);
    assert!(expected.0.contains("\\\"role\\\":\\\"indexer\\\""), "{}", expected.0);
    assert_eq!(found, expected);
    assert_eq!(found.2, format!("exograph: serving {}/work/r as indexer", sandbox.display()));
    let _ = std::fs::remove_dir_all(&sandbox);
}
