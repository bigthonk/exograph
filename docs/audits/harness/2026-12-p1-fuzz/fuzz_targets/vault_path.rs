//! Fuzz target `vault_path`: the check a `note_append` path passes before anything is
//! written (`check_note_path` and `locate` in `vault/append.rs`, crate-private),
//! through the nearest public entry, the tool call itself:
//! `exograph::mcp::call_tool(ctx, "note_append", ...)`, as a client reaches it over
//! stdio, HTTP or `exograph call`. Also `exograph::util::path_skeleton`, the public
//! folding the check applies to each segment.
//!
//! The input, as UTF-8, is the `note` argument (with `.md` added when missing, so that
//! the schema's `\.md$` pattern lets it through to the check). The call carries one
//! observation without evidence and no `title`, so every path the check accepts is then
//! refused by a later rule and nothing is ever written. The oracle:
//! - the call never succeeds and never panics (`call_tool` catches a panic and answers
//!   `internal` with "panicked"; libFuzzer's own panic hook aborts first in any case);
//!   any other `internal` answer is printed once per kind, `NON-CONTRACT ANSWER`;
//! - a path the check lets through (any answer but `refused`) is a clean relative path
//!   inside the vault: not absolute, no empty, `.` or `..` segment, no backslash or
//!   control character, no segment starting with `-`, no directory starting with a
//!   dot, and a first directory that is not `sources`;
//! - the vault's top directory holds the same entries after the call as before.
#![no_main]

use std::cell::RefCell;
use std::path::PathBuf;

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot};
use libfuzzer_sys::fuzz_target;
use serde_json::json;

const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";

struct World {
    _dir: tempfile::TempDir,
    ctx: Ctx,
    vault_dir: PathBuf,
    before: Vec<std::ffi::OsString>,
    internal_seen: std::collections::BTreeSet<String>,
}

fn entries(dir: &std::path::Path) -> Vec<std::ffi::OsString> {
    let mut names: Vec<_> = std::fs::read_dir(dir)
        .expect("read the vault directory")
        .map(|e| e.expect("a directory entry").file_name())
        .collect();
    names.sort();
    names
}

fn world() -> World {
    let dir = tempfile::tempdir().expect("a temporary directory");
    let t = TestRoot::with_config(dir.path().join("root"), CONFIG).in_vault("person/alex");
    t.write_note(
        "projects/p.md",
        "# P\n\n- [fact] Hello #stated (unsourced - owner fiat, chat)\n",
    );
    t.write_note("sources/real.md", "# Real\n\nm1 Sam: hello.\n");
    let vault_dir = t.vault().vault_dir();
    let ctx = testkit::open(t.root.clone(), Some("claude-code".to_string()), false)
        .expect("open a session");
    let before = entries(&vault_dir);
    World {
        _dir: dir,
        ctx,
        vault_dir,
        before,
        internal_seen: Default::default(),
    }
}

thread_local! {
    static WORLD: RefCell<World> = RefCell::new(world());
}

fn looks_clean(note: &str) -> Result<(), String> {
    if note.starts_with('/') {
        return Err("absolute".into());
    }
    if note.chars().any(|c| c == '\\' || c.is_control()) {
        return Err("backslash or control character".into());
    }
    let segments: Vec<&str> = note.split('/').collect();
    let (file, dirs) = segments.split_last().expect("split yields one segment");
    for s in &segments {
        if s.is_empty() || *s == "." || *s == ".." {
            return Err(format!("segment {s:?}"));
        }
        if s.starts_with('-') {
            return Err(format!("segment {s:?} starts with '-'"));
        }
    }
    if !file.ends_with(".md") {
        return Err("not a .md file".into());
    }
    for d in dirs {
        if d.starts_with('.') || exograph::util::path_skeleton(d).starts_with('.') {
            return Err(format!("hidden directory {d:?}"));
        }
    }
    if let Some(first) = dirs.first()
        && (first.eq_ignore_ascii_case("sources")
            || exograph::util::path_skeleton(first) == "sources")
    {
        return Err(format!("first directory {first:?} is sources"));
    }
    Ok(())
}

fuzz_target!(|data: &[u8]| {
    let Ok(text) = std::str::from_utf8(data) else {
        return;
    };
    for segment in text.split('/') {
        let _ = exograph::util::path_skeleton(segment);
    }
    let note = if text.ends_with(".md") {
        text.to_string()
    } else {
        format!("{text}.md")
    };
    WORLD.with(|w| {
        let mut w = w.borrow_mut();
        let args = json!({
            "note": note,
            "observations": [{"category": "fact", "text": "x", "provenance": "stated"}],
        });
        let answer = call_tool(&mut w.ctx, "note_append", &args);
        let error = match answer {
            Ok(v) => panic!("note_append without evidence succeeded for {note:?}: {v}"),
            Err(e) => e,
        };
        if let exograph::Error::Internal(message) = &error {
            assert!(!message.contains("panicked"), "note {note:?}: {message}");
        }
        if error.code() == "internal" {
            // An answer outside the contract's codes that is not a panic (an I/O error,
            // say): logged once per kind for the report, not a crash.
            let kind: String = format!("{error:?}").chars().take(48).collect();
            if w.internal_seen.insert(kind) {
                eprintln!("NON-CONTRACT ANSWER for note {note:?}: {error:?}");
            }
        }
        if error.code() != "refused" {
            // The schema may refuse the argument before the check (invalid_argument on
            // `note`); only an answer about a later rule says the check passed.
            let about_note = format!("{error:?}").contains("field: \"note\"");
            if !about_note && let Err(why) = looks_clean(&note) {
                panic!("the path check let {note:?} through ({why}); answer {error:?}");
            }
        }
        let after = entries(&w.vault_dir);
        assert_eq!(
            after, w.before,
            "the vault's top directory changed after {note:?}"
        );
    });
});
