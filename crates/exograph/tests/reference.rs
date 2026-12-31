//! The program against what the original Rust implementation did, as recorded in
//! `fixtures/compat/` (its README.md). The original is not needed, and a fixture that is
//! missing fails its test.

use std::collections::BTreeSet;
use std::path::Path;

use exo_json::Value;

// As in exo_cli/tests/reference.rs, keep the unpublished fixture player out of
// the dependencies Cargo sends to crates.io.
pub mod exo_compat {
    include!("../../../compat/src/lib.rs");
}

fn check(group: &str) {
    let program = Path::new(env!("CARGO_BIN_EXE_exograph"));
    let build = if cfg!(feature = "ui") {
        exo_compat::Program::Embedded
    } else {
        exo_compat::Program::Rewrite
    };
    exo_compat::check(program, build, group);
}

macro_rules! groups {
    ($($test:ident $group:literal)*) => {
        /// The groups of fixtures, one test each.
        const GROUPS: &[&str] = &[$($group),*];
        $(
            #[test]
            fn $test() {
                check($group);
            }
        )*
    };
}

groups! {
    call "call"
    credential "credential"
    http "http"
    init "init"
    platform "platform"
    sources "sources"
    status "status"
    stdio "stdio"
    sync "sync"
    tools_history "tools-history"
    tools_links "tools-links"
    tools_map "tools-map"
    tools_note_append "tools-note_append"
    tools_read "tools-read"
    tools_search "tools-search"
    tools_status "tools-status"
    tools_symbol "tools-symbol"
    ui "ui"
    ui_tools "ui-tools"
    usage "usage"
}

#[test]
fn every_fixture_is_listed_and_played() {
    let tested: BTreeSet<String> = GROUPS.iter().map(|g| g.to_string()).collect();
    let listed: BTreeSet<String> = exo_compat::manifest()
        .into_iter()
        .map(|(name, _)| name)
        .collect();
    assert_eq!(tested, listed, "the tests of this file, and manifest.json");
    let mut there = BTreeSet::new();
    for entry in std::fs::read_dir(exo_compat::fixtures()).expect("the fixtures") {
        let name = entry
            .expect("an entry")
            .file_name()
            .into_string()
            .expect("a name in UTF-8");
        if let Some(group) = name.strip_suffix(".json") {
            there.insert(group.to_string());
        }
    }
    assert!(there.remove("manifest") && there.remove("differences"));
    assert_eq!(
        there, listed,
        "the files of fixtures/compat, and manifest.json"
    );
}

#[test]
#[should_panic(expected = "nosuch.json cannot be read")]
fn a_missing_fixture_is_a_failure() {
    check("nosuch");
}

/// Every difference `differences.json` lists is marked somewhere, or it says why none
/// is; and it lists every one that a NOTES.md numbers.
#[test]
fn every_documented_difference_is_listed() {
    let listed = exo_compat::load("differences.json");
    let listed = listed["differences"].as_object().expect("differences");
    let mut marked = BTreeSet::new();
    for group in GROUPS {
        marks(&exo_compat::load(&format!("{group}.json")), &mut marked);
    }
    for (id, difference) in listed.iter() {
        let kind = difference["kind"].as_str().unwrap_or("");
        assert!(
            kind == "deliberate" || (kind == "gap" && difference["issue"].as_i64().is_some()),
            "{id}: {kind:?}"
        );
        let excused = difference["not_recorded"].as_str().is_some();
        assert!(
            marked.contains(id) != excused,
            "{id}: marked in a fixture, or not_recorded, and not both"
        );
    }
    for name in ["exo_cli", "exo_mcp", "exo_tools"] {
        let notes = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join(name)
            .join("NOTES.md");
        let notes =
            std::fs::read_to_string(&notes).unwrap_or_else(|e| panic!("{}: {e}", notes.display()));
        let (_, section) = notes
            .split_once("\n## Deliberate differences")
            .expect("the section");
        let section = section.split("\n## ").next().unwrap_or("");
        let numbered: Vec<&str> = section
            .lines()
            .filter_map(|line| line.split_once(". "))
            .map(|(n, _)| n)
            .filter(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
            .collect();
        assert!(
            !numbered.is_empty(),
            "{name}/NOTES.md numbers its differences"
        );
        for n in numbered {
            assert!(
                listed.contains_key(&format!("{name}/{n}")),
                "differences.json has no {name}/{n}"
            );
        }
    }
}

/// The ids of the differences marked in a fixture.
fn marks(node: &Value, found: &mut BTreeSet<String>) {
    match node {
        Value::Array(items) => items.iter().for_each(|item| marks(item, found)),
        Value::Object(map) => {
            for mark in exo_compat::marks(node) {
                for id in exo_compat::reasons(mark) {
                    found.insert(id.to_string());
                }
            }
            for (key, value) in map.iter() {
                if !matches!(key, "expect" | "differs") {
                    marks(value, found);
                }
            }
        }
        _ => {}
    }
}
