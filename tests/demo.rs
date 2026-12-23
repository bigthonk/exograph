//! The installed command needs no checkout, configured root or MCP client.
#![cfg(unix)]

use std::fs;
use std::process::Command;

use serde_json::Value;

fn demo(args: &[&str], git: bool, expected_exit: i32) -> String {
    let dir = tempfile::tempdir().unwrap();
    let home = dir.path();
    let scratch = home.join("tmp");
    let root = home.join("real");
    let settings = home.join(".cursor/mcp.json");
    fs::create_dir(&scratch).unwrap();
    fs::create_dir(&root).unwrap();
    fs::create_dir(home.join(".cursor")).unwrap();
    fs::write(&settings, "{}").unwrap();
    fs::write(root.join("exograph.toml"), "leave this alone").unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .current_dir(home)
        .env_clear()
        .env(
            "PATH",
            if git {
                std::env::var_os("PATH").unwrap()
            } else {
                home.into()
            },
        )
        .env("HOME", home)
        .env("TMPDIR", &scratch)
        .env("EXOGRAPH_ROOT", &root)
        .arg("demo")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(expected_exit), "{out:?}");
    let mut entries: Vec<_> = fs::read_dir(home)
        .unwrap()
        .map(|entry| entry.unwrap().file_name())
        .collect();
    entries.sort();
    assert_eq!(entries, [".cursor", "real", "tmp"]);
    assert_eq!(fs::read_dir(&scratch).unwrap().count(), 0);
    assert_eq!(fs::read_dir(&root).unwrap().count(), 1);
    assert_eq!(
        fs::read_to_string(root.join("exograph.toml")).unwrap(),
        "leave this alone"
    );
    assert_eq!(fs::read_to_string(settings).unwrap(), "{}");
    String::from_utf8(out.stdout).unwrap()
}

#[test]
fn a_new_session_recovers_the_launch_and_the_control_changes_the_answer() {
    let fixture: Value =
        serde_json::from_str(include_str!("../demo/memory/replay-v1.json")).unwrap();
    let mut expected = fixture.clone();
    let answers = expected
        .as_object_mut()
        .unwrap()
        .remove("expected")
        .unwrap();
    expected["answer"] = answers["handoff"].clone();
    let run = |args: &[&str]| serde_json::from_str::<Value>(&demo(args, true, 0)).unwrap();

    let switched = run(&["--json"]);
    assert_eq!(switched, expected);
    assert_eq!(switched["version"], 1);
    assert_eq!(switched["client_label"], "Simulated clients");
    assert_ne!(switched["reader"], switched["writer"]);
    assert_eq!(switched, run(&["--json"]));

    expected["reader"] = fixture["writer"].clone();
    assert_eq!(run(&["--same-client", "--json"]), expected);

    expected["reader"] = fixture["reader"].clone();
    expected["events"].as_array_mut().unwrap().pop();
    expected["answer"] = answers["without_correction"].clone();
    let control = run(&["--json", "--without-correction"]);
    assert_eq!(control, expected);
    assert_ne!(control["answer"]["current"], switched["answer"]["current"]);
    assert!(!control.to_string().contains("Friday"));
}

#[test]
fn a_reader_can_tell_the_decision_from_history_and_the_guess() {
    let story = demo(&[], true, 0);
    for words in [
        &["Current", "Friday", "Alice", "launch-3"][..],
        &["History", "Thursday", "launch-1"],
        &[
            "Unconfirmed",
            "accessibility",
            "scout",
            "inferred",
            "launch-2",
        ],
    ] {
        assert!(
            story
                .lines()
                .any(|line| words.iter().all(|word| line.contains(word))),
            "{story}"
        );
    }
    assert!(story.contains("Simulated clients"));
    assert!(story.contains("agent:relay"));
    assert!(story.contains("The accessibility review is still pending."));
    let control = demo(&["--same-client", "--without-correction"], true, 0);
    assert!(
        control
            .lines()
            .any(|line| line.contains("Current") && line.contains("Thursday"))
    );
    assert!(!control.contains("Friday"));
}

#[test]
fn no_explicit_root_and_no_leftovers_even_if_git_is_missing() {
    demo(&["--root", "real"], true, 2);
    demo(&[], false, 1);
}
