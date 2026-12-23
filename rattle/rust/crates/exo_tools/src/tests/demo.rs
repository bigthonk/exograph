//! Change the note and its evidence and rebuild the index before the reader starts.
//! Echoing the embedded replay, even with the expected flags, would fail this test.

use crate::{Tools, store, sync};
use exo_access::Caller;
use exo_cli::{NoRunner, NoSignals, Platform, SessionInfo, ToolSet, ToolSource, run_main};
use exo_config::Config;
use exo_json::Map;
use exo_mcp::{CallContext, ToolError, ToolResult};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

#[derive(Clone)]
enum Reschedule {
    Read,
    Rebuild,
    FailSearch {
        root: Arc<Mutex<PathBuf>>,
        panic: bool,
    },
}

struct Client {
    tools: Tools,
    mode: Reschedule,
    fresh: bool,
}

impl ToolSource for Reschedule {
    type Set = Client;

    fn open(&self, _: &std::path::Path, _: &Config) -> Client {
        Client {
            tools: Tools::new(),
            mode: self.clone(),
            fresh: true,
        }
    }
}

impl ToolSet for Client {
    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
        session: &SessionInfo<'_>,
    ) -> Option<ToolResult> {
        let mut args = args.clone();
        // Only redirect writes and their checksum reads. The detailed read
        // must use the new path from search.
        if context.given.get("verbosity").is_none()
            && args.get("note").and_then(|note| note.as_str()) == Some("projects/launch.md")
        {
            args.insert("note", "projects/new-plan.md");
        }
        if name == "note_append" {
            if args.get("title").is_some() {
                args.insert("title", "New plan");
            }
            let item = args.get_mut("observations")?.at_mut(0)?.get_mut("text")?;
            *item = item
                .as_str()?
                .replace("Friday", "Monday")
                .replace("[[Launch#^", "[[New plan#^")
                .into();
        }
        if name == "read" && args.get("note")?.as_str()? == "sources/checklist.md" {
            let source = session
                .root_dir
                .join("vaults/person/alice/sources/checklist.md");
            std::fs::write(source, "# Review checklist\n\nWaiting for sign-off.\n").unwrap();
        }
        if name == "search" {
            assert!(self.fresh);
            let dir = session.root_dir;
            match &self.mode {
                Reschedule::Read => {}
                Reschedule::Rebuild => {
                    sync::sync_vault(dir, session.config).unwrap();
                    std::fs::remove_dir_all(store::index_dir(dir)).unwrap();
                    assert_eq!(sync::sync_vault(dir, session.config).unwrap().lines, 3);
                }
                Reschedule::FailSearch { root, panic } => {
                    assert!(
                        dir.join("vaults/person/alice/projects/new-plan.md")
                            .is_file()
                    );
                    *root.lock().unwrap() = dir.to_path_buf();
                    if *panic {
                        panic!("interrupted search");
                    }
                    return Some(Err(ToolError::refused("demo search refused")));
                }
            }
        }
        self.fresh = false;
        self.tools.call(name, &args, caller, context, session)
    }
}

fn demo(tools: Reschedule) -> (u8, String, String) {
    let platform = Platform {
        tools,
        runner: NoRunner,
        shutdown: NoSignals,
    };
    let mut out = Vec::new();
    let mut err = Vec::new();
    let args = vec!["demo".into(), "--same-client".into(), "--json".into()];
    let code = run_main(args, None, platform, &b""[..], &mut out, &mut err);
    (
        code,
        String::from_utf8(out).unwrap(),
        String::from_utf8(err).unwrap(),
    )
}

fn failed_search(panic: bool, message: &str) {
    let root = Arc::new(Mutex::new(PathBuf::new()));
    let (code, out, err) = demo(Reschedule::FailSearch {
        root: root.clone(),
        panic,
    });
    assert_eq!(code, 1);
    assert!(out.is_empty());
    assert!(err.contains(message), "{err}");
    let dir = root.lock().unwrap();
    assert!(dir.is_absolute());
    assert!(!dir.exists());
}

#[test]
fn a_refused_search_removes_the_populated_demo_root() {
    failed_search(false, "demo search refused");
}

// Only the Cargo build can unwind a tool panic.
#[cfg(panic = "unwind")]
#[test]
fn a_panicking_search_removes_the_populated_demo_root() {
    failed_search(true, "tool search panicked");
}

#[test]
fn a_cold_reader_finds_the_actual_writes_even_after_an_index_rebuild() {
    let run = |mode| {
        let (code, out, err) = demo(mode);
        assert_eq!(code, 0, "{err}");
        exo_json::parse(&out).unwrap()
    };
    let before = run(Reschedule::Read);
    assert_eq!(before["note"].as_str(), Some("projects/new-plan.md"));
    assert_eq!(before["title"].as_str(), Some("New plan"));
    assert_eq!(
        before["source"]["text"].as_str(),
        Some("# Review checklist\n\nWaiting for sign-off.\n")
    );
    assert_eq!(
        before["events"][2]["text"].as_str(),
        Some("The launch is Monday.")
    );
    assert_eq!(before["answer"]["history"][0].as_str(), Some("launch-1"));
    assert_eq!(before, run(Reschedule::Rebuild));
}
