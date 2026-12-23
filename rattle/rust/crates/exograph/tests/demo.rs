//! The installed command needs no checkout, configured root or MCP client.
#![cfg(unix)]

use std::fs;
use std::process::Command;

mod common;

fn demo(args: &[&str], git: bool, expected_exit: i32) -> String {
    let dir = common::Home::new();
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
    let canonical = include_str!("../../../../../demo/memory/replay-v1.json");
    assert_eq!(include_str!("../../exo_cli/src/replay-v1.json"), canonical);
    let fixture = exo_json::parse(canonical).unwrap();
    let mut expected = fixture.clone();
    let answers = expected
        .as_object_mut()
        .unwrap()
        .remove("expected")
        .unwrap();
    expected
        .as_object_mut()
        .unwrap()
        .insert("answer", answers["handoff"].clone());
    let run = |args: &[&str]| {
        let output = demo(args, true, 0);
        let mut value = exo_json::parse(&output).unwrap();
        value.sort_all_keys();
        assert_eq!(output, format!("{}\n", exo_json::to_string_pretty(&value)));
        value
    };

    let switched = run(&["--json"]);
    assert_eq!(switched, expected);
    assert_eq!(switched["version"].as_i64(), Some(1));
    assert_eq!(switched["client_label"].as_str(), Some("Simulated clients"));
    assert_ne!(switched["reader"], switched["writer"]);
    assert_eq!(switched, run(&["--json"]));

    expected
        .as_object_mut()
        .unwrap()
        .insert("reader", fixture["writer"].clone());
    assert_eq!(run(&["--same-client", "--json"]), expected);

    expected
        .as_object_mut()
        .unwrap()
        .insert("reader", fixture["reader"].clone());
    expected
        .get_mut("events")
        .unwrap()
        .as_array_mut()
        .unwrap()
        .pop();
    expected
        .as_object_mut()
        .unwrap()
        .insert("answer", answers["without_correction"].clone());
    let control = run(&["--json", "--without-correction"]);
    assert_eq!(control, expected);
    assert_ne!(control["answer"]["current"], switched["answer"]["current"]);
    assert!(!control.to_string().contains("Friday"));
    expected
        .as_object_mut()
        .unwrap()
        .insert("reader", fixture["writer"].clone());
    assert_eq!(
        run(&["--same-client", "--without-correction", "--json"]),
        expected
    );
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
fn no_root_or_client_options_and_no_external_git_needed() {
    for flag in [
        "--root",
        "--as",
        "--client",
        "--repo",
        "--json=true",
        "launch",
    ] {
        assert!(demo(&[flag, "real"], true, 2).is_empty());
    }
    assert_eq!(demo(&[], false, 0), demo(&[], true, 0));
    assert_eq!(demo(&["--help"], false, 0), exo_cli::USAGE);
    assert!(
        exo_cli::USAGE.contains("exograph demo [--same-client] [--without-correction] [--json]")
    );
}

/// Exact text captured from the original before its retirement. Only the
/// reader name changes when Scout starts a new session.
#[test]
fn the_four_stories_match_the_original_byte_for_byte() {
    const HANDOFF: &str = "Simulated clients · offline · temporary root removed
  person:alice (stated)  The launch is Thursday.
  agent:scout (inferred)  The launch may depend on the accessibility review.
  person:alice (stated)  The launch is Friday.

Fresh session for agent:relay · no transcript
Which launch date is current, who decided it and why?
Current      The launch is Friday. Stated by Alice [launch-3]
History      The launch is Thursday. [launch-1] Replaced by [launch-3]
Unconfirmed  The launch may depend on the accessibility review. (agent:scout, inferred, launch-2)
Source       person/alice/projects/launch.md
Evidence     Review checklist — “The accessibility review is still pending.” Alice gave no reason.
";
    const CONTROL: &str = "Simulated clients · offline · temporary root removed
  person:alice (stated)  The launch is Thursday.
  agent:scout (inferred)  The launch may depend on the accessibility review.

Fresh session for agent:relay · no transcript
Which launch date is current, who decided it and why?
Current      The launch is Thursday. Stated by Alice [launch-1]
Unconfirmed  The launch may depend on the accessibility review. (agent:scout, inferred, launch-2)
Source       person/alice/projects/launch.md
Evidence     Review checklist — “The accessibility review is still pending.” Alice gave no reason.
";

    assert_eq!(demo(&[], true, 0), HANDOFF);
    assert_eq!(demo(&["--without-correction"], true, 0), CONTROL);
    assert_eq!(
        demo(&["--same-client"], true, 0),
        HANDOFF.replace("agent:relay", "agent:scout")
    );
    assert_eq!(
        demo(&["--same-client", "--without-correction"], true, 0),
        CONTROL.replace("agent:relay", "agent:scout")
    );
}
