//! Records and checks the compatibility fixtures (`fixtures/compat/README.md`).
//!
//! ```text
//! cargo run --release -p exo_compat -- <command> --binary <exograph> [<group>]...
//!
//!   record     play the groups against the original and write down what it does
//!   check      say where a binary does something else; --original: marks do not count
//!   mark       record what the rewrite does instead, as the difference --why <id>, at
//!              the places that differ, have no mark for this program under another id,
//!              and whose description holds --only <text>; and take the marks <id> away
//!              where nothing differs any more
//!   generate   write new calls of the eight tools (tools-*.json), and record them
//! ```
//!
//! Without a group, every group of `manifest.json`. `--binary` for `record` and
//! `generate` is the original, built from its tag.
//!
//! The binary of `mark`, and of `check` without `--original`, is of this checkout: it has
//! to say the version that this program was built with, where the original said its own
//! (`version.rs`).
//!
//! `--skeleton` with `check` or `mark`: the binary is `exograph-skeleton` of `exo_cli`.
//! Where only the rewrite differs and the skeleton does what the original did, there is
//! no way to say so yet.

mod generate;

use std::path::{Path, PathBuf};
use std::process::ExitCode;

use exo_compat::version::{BUILT, Change, said, strays};
use exo_compat::{
    Program, compare, describe, fixtures, load, load_from, manifest, marks, places, play,
};
use exo_json::{Map, ObjectBuilder, Value};

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    let command = args.next().unwrap_or_default();
    let (mut binary, mut why, mut only) = (None, None, String::new());
    let mut program = Program::Rewrite;
    let mut groups = Vec::new();
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--binary" => binary = args.next().map(PathBuf::from),
            "--why" => why = args.next(),
            "--only" => only = args.next().unwrap_or_default(),
            "--original" => program = Program::Original,
            "--skeleton" => program = Program::Skeleton,
            _ => groups.push(arg),
        }
    }
    let Some(binary) = binary else {
        eprintln!(
            "--binary <exograph> is needed; the top of compat/src/main.rs says how this is used"
        );
        return ExitCode::from(2);
    };
    if groups.is_empty() && command != "generate" {
        groups = manifest().into_iter().map(|(name, _)| name).collect();
    }
    match command.as_str() {
        "generate" => {
            assert!(groups.is_empty(), "generate makes all of its groups");
            record(&binary, generate::groups());
        }
        "record" => {
            let fixtures = groups
                .iter()
                .map(|group| (group.clone(), load(&format!("{group}.json"))))
                .collect();
            record(&binary, fixtures);
        }
        _ => {}
    }
    let mut wrong = 0;
    for group in &groups {
        match command.as_str() {
            "record" => {}
            "check" => {
                let places = compare(&binary, program, group);
                places.iter().for_each(|place| println!("{place}"));
                println!("{group}: {} differ", places.len());
                wrong += places.len();
            }
            "mark" => {
                let why = why.as_deref().expect("--why <id>");
                mark(&fixtures(), &binary, program, group, why, &only);
            }
            _ => panic!("no command {command:?}"),
        }
    }
    if wrong == 0 {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}

/// What `binary` does; fails when it does not play its part, which is never recorded.
fn play_all(binary: &Path, group: &str, fixture: &Value) -> play::Seen {
    let mut seen = Vec::new();
    for (n, scenario) in play::items(fixture, "scenarios").iter().enumerate() {
        seen.extend(play::play(
            binary,
            &fixtures().join("inputs"),
            scenario,
            &format!("/scenarios/{n}"),
        ));
    }
    for (at, value) in &seen {
        let place = describe(fixture, group, at);
        assert!(!play::broken(value), "{place}: {value}");
    }
    seen
}

/// Fills in what each fixture expects, and writes the fixtures and the manifest when all
/// of them have been played: until then nothing on disk has changed.
fn record(binary: &Path, mut fixtures: Vec<(String, Value)>) {
    let mut listed = load("manifest.json");
    for (group, fixture) in &mut fixtures {
        exo_compat::validate(fixture, group);
        let seen = play_all(binary, group, fixture);
        let mut changed = 0;
        for old in places(fixture) {
            if !seen.iter().any(|(at, _)| *at == old) {
                println!("{}: no longer seen", describe(fixture, group, &old));
                object(fixture, &old).remove("expect");
            }
        }
        for (at, value) in &seen {
            let node = object(fixture, at);
            if node.get("expect").map(exo_json::to_string) != Some(exo_json::to_string(value)) {
                changed += 1;
                node.insert("expect", value.clone());
            }
        }
        object(&mut listed, "/groups").insert(group.as_str(), seen.len());
        println!(
            "{group}: {} recorded, {changed} of them new or changed",
            seen.len()
        );
    }
    object(&mut listed, "/groups").sort_keys();
    for (group, fixture) in &fixtures {
        write(&exo_compat::fixtures(), &format!("{group}.json"), fixture);
    }
    write(&exo_compat::fixtures(), "manifest.json", &listed);
}

fn mark(dir: &Path, binary: &Path, program: Program, group: &str, why: &str, only: &str) {
    // A mark would make another version the expected one.
    let asked = exo_json::parse(r#"{"name":"version","steps":[{"run":["--version"]}]}"#);
    let says = play::play(
        binary,
        &fixtures().join("inputs"),
        &asked.expect("JSON"),
        "",
    );
    let built = ObjectBuilder::new()
        .field("exit", 0)
        .field(
            "stdout",
            vec![Value::from(format!("exograph {BUILT}")), Value::from("")],
        )
        .build();
    assert!(
        matches!(&says[..], [(_, said)] if *said == built),
        "it is not of this checkout, version {BUILT}: {says:?}"
    );
    assert!(
        load("differences.json")["differences"].get(why).is_some(),
        "differences.json has no {why:?}"
    );
    let mut fixture = load_from(dir, &format!("{group}.json"));
    exo_compat::validate(&fixture, group);
    let change = Change::new(&fixture, BUILT);
    for (at, seen) in play_all(binary, group, &fixture) {
        let place = describe(&fixture, group, &at);
        if !place.contains(only) {
            continue;
        }
        // A mark, like the rest of a fixture, says the version that was recorded.
        let node = fixture.pointer(&at).expect("it was just played");
        let versions = said(node, &seen);
        assert!(
            versions.iter().all(|version| version == BUILT),
            "{place}: it says version {versions:?}, and {BUILT} is what it has to be"
        );
        assert!(
            !strays(&change, node, &seen),
            "{place}: it says a version where none is known to stand: {seen}"
        );
        let value = change.back().apply(node, &seen);
        let node = object(&mut fixture, &at);
        // A mark is changed only with the program that it is about; the other's stays.
        let skeleton = program == Program::Skeleton;
        let (mut own, mut kept) = (None, Vec::new());
        for mark in marks(&Value::Object(node.clone())) {
            if mark.get("only").is_some() == skeleton {
                own = Some(mark.clone());
            } else {
                kept.push(mark.clone());
            }
        }
        if own.as_ref().is_some_and(|m| m["why"].as_str() != Some(why)) {
            continue;
        }
        let text = |value: Option<&Value>| value.map(exo_json::to_string);
        let found = text(Some(&value));
        // The skeleton does what the rewrite's mark says, where it has none of its own.
        let original = node.get("expect").unwrap_or(&Value::Null);
        let matches = |m: &Value| text(Some(&exo_compat::rewrite(original, m))) == found;
        let like_rewrite = skeleton && kept.iter().any(matches);
        if text(node.get("expect")) == found || like_rewrite {
            if own.is_none() {
                continue;
            }
            println!("{place}: no longer differs");
        } else if own
            .as_ref()
            .is_some_and(|m| exo_compat::is_compact(m) && matches(m))
        {
            // Preserve a compact mark when it still describes the change.
            continue;
        } else {
            // A second difference that the place shows stays named.
            let also = own.as_ref().and_then(|m| m.get("also")).cloned();
            let mark = ObjectBuilder::new()
                .field("why", why)
                .field_if(skeleton, "only", "skeleton")
                .field_if(also.is_some(), "also", also.unwrap_or(Value::Null))
                .field("rewrite", value)
                .build();
            // The rewrite's mark goes first.
            kept.insert(if skeleton { kept.len() } else { 0 }, mark);
            println!("{place}: {why}");
        }
        match kept.len() {
            0 => node.remove("differs"),
            1 => node.insert("differs", kept.remove(0)),
            _ => node.insert("differs", Value::Array(kept)),
        };
    }
    write(dir, &format!("{group}.json"), &fixture);
}

fn object<'a>(value: &'a mut Value, at: &str) -> &'a mut Map {
    value
        .pointer_mut(at)
        .and_then(Value::as_object_mut)
        .unwrap_or_else(|| panic!("no object at {at}"))
}

fn write(dir: &Path, name: &str, value: &Value) {
    let mut out = String::new();
    layout(value, 0, 0, &mut out);
    out.push('\n');
    // Beside the fixture first, so that it is never half written.
    let (path, part) = (dir.join(name), dir.join(format!("{name}.part")));
    std::fs::write(&part, out)
        .and_then(|()| std::fs::rename(&part, &path))
        .unwrap_or_else(|e| panic!("write {name}: {e}"));
}

/// JSON with one space a level, and on one line whatever fits in 120 columns.
fn layout(value: &Value, depth: usize, used: usize, out: &mut String) {
    let compact = exo_json::to_string(value);
    let parts: Vec<(String, &Value)> = match value {
        _ if depth + used + compact.chars().count() <= 120 => Vec::new(),
        Value::Array(items) => items.iter().map(|v| (String::new(), v)).collect(),
        Value::Object(map) => map
            .iter()
            .map(|(k, v)| (exo_json::to_string(&Value::from(k)) + ": ", v))
            .collect(),
        _ => Vec::new(),
    };
    if parts.is_empty() {
        out.push_str(&compact);
        return;
    }
    let (open, close) = if matches!(value, Value::Array(_)) {
        ('[', ']')
    } else {
        ('{', '}')
    };
    out.push(open);
    for (n, (key, item)) in parts.iter().enumerate() {
        out.push_str(if n == 0 { "\n" } else { ",\n" });
        out.push_str(&" ".repeat(depth + 1));
        out.push_str(key);
        layout(item, depth + 1, key.chars().count(), out);
    }
    out.push('\n');
    out.push_str(&" ".repeat(depth));
    out.push(close);
}

#[cfg(test)]
mod tests {
    use super::*;
    use exo_compat::judge;
    use std::os::unix::fs::PermissionsExt;

    /// A program that says the right version to `--version`, and `version` in the answer
    /// of `call status`, laid out as in `layout`. `mark` is run on a fixture that expects
    /// something else there. Whether it wrote a mark, and how many places differ after.
    fn marked(name: &str, layout: &str, version: &str) -> (bool, usize) {
        let dir = std::env::temp_dir().join(format!("exo-mark-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let program = dir.join("exograph");
        let answer = layout.replace("VERSION", version);
        let script = format!(
            "#!/bin/sh\ncase \"$1\" in\n--version) echo 'exograph {BUILT}' ;;\ncall) echo '{answer}' ;;\nesac\n"
        );
        std::fs::write(&program, script).unwrap();
        std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
        let fixture = r#"{"scenarios":[{"name":"a","steps":[{"run":["call","status"],"expect":{"exit":0,"json":{"server":{"version":"0.1.0"}}}}]}]}"#;
        write(&dir, "g.json", &exo_json::parse(fixture).unwrap());
        let before = std::fs::read(dir.join("g.json")).unwrap();
        let differs = || {
            let fixture = load_from(&dir, "g.json");
            let seen = play_all(&program, "g", &fixture);
            judge(&fixture, Program::Rewrite, BUILT, "g", &seen).len()
        };
        assert_eq!(differs(), 1, "{name}: before");
        let ran = std::panic::catch_unwind(|| {
            mark(&dir, &program, Program::Rewrite, "g", "exo_cli/1", "");
        });
        let wrote = std::fs::read(dir.join("g.json")).unwrap() != before;
        assert_eq!(ran.is_ok(), wrote, "{name}: it is refused, or written down");
        let after = differs();
        std::fs::remove_dir_all(&dir).unwrap();
        (wrote, after)
    }

    #[test]
    fn a_wrong_version_in_what_a_command_prints_is_never_marked() {
        for (name, layout) in [
            ("compact", r#"{"server":{"version":"VERSION"}}"#),
            (
                "spaced",
                r#"{ "ms": 12, "server" : { "version" : "VERSION" } }"#,
            ),
            (
                "indented",
                "{\n    \"server\": {\n        \"version\": \"VERSION\"\n    },\n    \"ms\": 12\n}",
            ),
            (
                "after a warning",
                "a warning\n{\n \"server\": {\n  \"version\": \"VERSION\"\n }\n}",
            ),
        ] {
            assert_eq!(marked(name, layout, "0.2.99"), (false, 1), "{name}");
        }
        // The same command with the version that it was built with.
        let compact = r#"{"server":{"version":"VERSION"}}"#;
        assert_eq!(marked("built", compact, BUILT), (true, 0));
    }
}
