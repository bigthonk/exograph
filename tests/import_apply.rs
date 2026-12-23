//! `examples/import/apply` on what `examples/import/plan` prints, in disposable
//! directories: what is copied, what is refused, what a retry does, and whether a new
//! session of the real server finds an imported paragraph.
#![cfg(unix)]

use std::collections::BTreeMap;
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::{MetadataExt, symlink};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use exograph::store::testkit::{AGENT, TestRoot};
use exograph::util::sha256_hex;
use serde_json::{Value, json};

// The steps of the example, for what happens between them.
#[path = "../examples/import/apply/copy.rs"]
#[expect(dead_code, reason = "these tests use only part of it")]
mod copy;
#[path = "../examples/import/apply/plan.rs"]
#[expect(dead_code, reason = "these tests use only part of it")]
mod plan;

const PARAGRAPH: &str = "The heron counts at Quillmere doubled after the sluice was repaired.";

/// A collection of an invented notebook and a root whose vault `person/alex` is empty.
struct Desk {
    _tmp: tempfile::TempDir,
    collection: PathBuf,
    root: PathBuf,
    vault: PathBuf,
    plan: PathBuf,
}

impl Desk {
    fn new() -> Desk {
        let tmp = tempfile::tempdir().unwrap();
        let base = tmp.path().canonicalize().unwrap();
        let root = base.join("root");
        TestRoot::new(&root, &[]);
        let desk = Desk {
            collection: base.join("notebook"),
            vault: root.join("vaults/person/alex"),
            plan: base.join("plan.json"),
            root,
            _tmp: tmp,
        };
        desk.write(
            "index.md",
            "# Index\nSee [[Herons]] and [[field/Sluice log]].\n",
        );
        desk.write(
            "field/Herons.md",
            &format!("# Heron survey\n\n{PARAGRAPH}\n\n![[map.png]] [[Gone]]\n"),
        );
        desk.write("field/Sluice log.md", "# Sluice log\nRepaired in May.\n");
        desk.write("field/map.png", "not really a picture");
        desk
    }

    fn write(&self, rel: &str, text: &str) {
        write(&self.collection.join(rel), text);
    }

    /// Runs the real planner into the plan file.
    fn plan(&self) -> Value {
        let run = Command::new(example("import"))
            .args([&self.collection, &self.vault])
            .arg("notebook")
            .output()
            .unwrap();
        assert!(run.status.success(), "{run:?}");
        fs::write(&self.plan, &run.stdout).unwrap();
        serde_json::from_slice(&run.stdout).unwrap()
    }

    /// Runs the example. The report, and whether every file was acceptable.
    fn apply(&self, flags: &[&str]) -> Result<(String, bool), String> {
        let run = Command::new(example("import-apply"))
            .args([&self.plan, &self.collection, &self.vault])
            .args(flags)
            .output()
            .unwrap();
        match run.status.code() {
            Some(code @ (0 | 1)) => Ok((String::from_utf8(run.stdout).unwrap(), code == 0)),
            Some(2) if run.stdout.is_empty() => Err(String::from_utf8(run.stderr).unwrap()),
            _ => panic!("{run:?}"),
        }
    }

    fn copy(&self) -> String {
        let (report, accepted) = self.apply(&["--copy"]).unwrap();
        assert!(accepted, "{report}");
        report
    }

    /// Runs the example, expecting a refusal that names `why` and writes nothing.
    fn refuses(&self, why: &str) {
        let before = snapshot(&self.vault);
        let (report, accepted) = self.apply(&["--copy"]).unwrap();
        assert!(!accepted, "{report}");
        assert!(report.contains(why), "{why:?} is not in:\n{report}");
        assert!(report.starts_with("NOT IMPORTED"), "{report}");
        assert_eq!(before, snapshot(&self.vault));
    }

    /// Runs the example, expecting it to stop with `why` and write nothing.
    fn fails(&self, why: &str) {
        let before = snapshot(&self.vault);
        let error = self.apply(&["--copy"]).unwrap_err();
        assert!(error.contains(why), "{why:?} is not in:\n{error}");
        assert_eq!(before, snapshot(&self.vault));
    }

    fn imported(&self, rel: &str) -> PathBuf {
        self.vault.join("sources/notebook").join(rel)
    }

    /// What `tool` answers in a new MCP session, after the index is brought up to date.
    fn ask_new_session(&self, tool: &str, arguments: Value) -> Value {
        let server = env!("CARGO_BIN_EXE_exograph");
        let sync = Command::new(server)
            .args(["sync", "--no-fetch", "--root"])
            .arg(&self.root)
            .output()
            .unwrap();
        assert!(sync.status.success(), "{sync:?}");
        let mut child = Command::new(server)
            .args(["serve", "--for", "person:alex", "--as"])
            .arg(format!("agent:{AGENT}"))
            .arg("--root")
            .arg(&self.root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .unwrap();
        let mut stdin = child.stdin.take().unwrap();
        for message in [
            json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "import-test", "version": "1"}}}),
            json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": tool, "arguments": arguments}}),
        ] {
            writeln!(stdin, "{message}").unwrap();
        }
        let answer = BufReader::new(child.stdout.take().unwrap())
            .lines()
            .map(|line| serde_json::from_str::<Value>(&line.unwrap()).unwrap())
            .find(|frame| frame["id"] == 2)
            .expect("an answer to the call");
        drop(stdin);
        assert!(child.wait().unwrap().success());
        let result = &answer["result"];
        assert_eq!(result["isError"], false, "{answer}");
        result["structuredContent"].clone()
    }
}

/// An example's binary. `cargo test` builds the examples beside the server's binary.
fn example(name: &str) -> PathBuf {
    let path = Path::new(env!("CARGO_BIN_EXE_exograph")).with_file_name("examples");
    let path = path.join(name);
    assert!(path.is_file(), "first run: cargo build --example {name}");
    path
}

fn write(path: &Path, text: &str) {
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, text).unwrap();
}

/// Everything about the entries under `dir` that a write could change.
fn snapshot(dir: &Path) -> BTreeMap<PathBuf, (u64, u32, [i64; 4], Vec<u8>)> {
    let mut found = BTreeMap::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(path) = pending.pop() {
        let meta = fs::symlink_metadata(&path).unwrap();
        let mut bytes = Vec::new();
        if meta.is_dir() {
            pending.extend(fs::read_dir(&path).unwrap().map(|e| e.unwrap().path()));
        } else if meta.is_file() {
            bytes = fs::read(&path).unwrap();
        }
        let modified = [meta.mtime(), meta.mtime_nsec()];
        let times = [modified[0], modified[1], meta.ctime(), meta.ctime_nsec()];
        found.insert(path, (meta.ino(), meta.mode(), times, bytes));
    }
    found
}

/// The files under `dir`, without what differs between two copies of them.
fn contents(dir: &Path) -> BTreeMap<PathBuf, Vec<u8>> {
    snapshot(dir)
        .into_iter()
        .filter(|(path, _)| path.is_file())
        .map(|(path, (.., bytes))| (path.strip_prefix(dir).unwrap().to_path_buf(), bytes))
        .collect()
}

/// The question the example exists for: what did my notebook say about the herons?
#[test]
fn a_new_session_finds_an_imported_paragraph() {
    let desk = Desk::new();
    let question = json!({"query": "heron Quillmere sluice", "scope": ["notes"]});
    let before = desk.ask_new_session("search", question.clone());
    assert_eq!(before["hits"], json!([]));

    let original = snapshot(&desk.collection);
    desk.plan();
    desk.copy();
    assert_eq!(original, snapshot(&desk.collection), "the originals");

    let answer = desk.ask_new_session("search", question);
    let found = &answer["hits"][0]["loc"];
    let note = "sources/notebook/field/Herons.md";
    assert_eq!(found["note"], note, "{answer}");
    assert_eq!(found["lines"], json!([3, 3]), "{answer}");
    let read = desk.ask_new_session("read", json!({"note": note}));
    assert!(read.to_string().contains(PARAGRAPH), "{read}");
}

#[test]
fn a_preview_writes_nothing() {
    let desk = Desk::new();
    desk.plan();
    let before = snapshot(&desk.root);
    let (report, accepted) = desk.apply(&[]).unwrap();
    assert!(accepted);
    assert!(
        report.starts_with("PREVIEW: nothing was written."),
        "{report}"
    );
    assert!(report.contains("     3 to copy"), "{report}");
    assert!(!report.contains("Quillmere"), "a note is quoted:\n{report}");
    assert_eq!(before, snapshot(&desk.root));
}

#[test]
fn repeating_an_import_changes_nothing() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    let first = snapshot(&desk.vault);
    assert_eq!(
        contents(&desk.vault).into_keys().collect::<Vec<_>>(),
        [
            "sources/notebook/field/Herons.md",
            "sources/notebook/field/Sluice log.md",
            "sources/notebook/import-manifest.json",
            "sources/notebook/index.md",
        ]
        .map(PathBuf::from)
    );
    // The same plan again, then a new plan of the same files.
    for replan in [false, true] {
        if replan {
            desk.plan();
        }
        let report = desk.copy();
        assert!(report.contains("     0 copied"), "{report}");
        assert!(report.contains("     3 already there"), "{report}");
        assert_eq!(first, snapshot(&desk.vault));
    }
}

#[test]
fn copies_are_exact_private_and_in_the_manifest() {
    let desk = Desk::new();
    let odd = b"\xef\xbb\xbf# Odd\r\nno last newline, not UTF-8: \xff";
    fs::write(desk.collection.join("odd.md"), odd).unwrap();
    desk.plan();
    desk.copy();
    let path = desk.imported("odd.md");
    assert_eq!(fs::read(&path).unwrap(), odd);
    assert_eq!(fs::metadata(&path).unwrap().mode() & 0o777, 0o600);
    assert_eq!(
        fs::metadata(desk.imported("field")).unwrap().mode() & 0o777,
        0o700
    );
    let text = fs::read_to_string(desk.imported("import-manifest.json")).unwrap();
    let manifest: Value = serde_json::from_str(&text).unwrap();
    assert_eq!(
        manifest["files"]["sources/notebook/odd.md"],
        json!({"size": odd.len(), "sha256": sha256_hex(odd)})
    );
    let machine = desk.root.parent().unwrap().to_str().unwrap();
    assert!(!text.contains(machine), "{text}");
}

/// A run stopped at any point leaves some whole notes, perhaps its temporary file, and
/// no manifest. The next run ends as a run that was never stopped.
#[test]
fn a_retry_ends_as_an_import_that_was_not_stopped() {
    let whole = Desk::new();
    whole.plan();
    whole.copy();
    let sources = ["index.md", "field/Herons.md", "field/Sluice log.md"];
    for done in 0..=sources.len() {
        let desk = Desk::new();
        desk.plan();
        for source in &sources[..done] {
            let text = fs::read_to_string(desk.collection.join(source)).unwrap();
            write(&desk.imported(source), &text);
        }
        // Its temporary file stays: nothing proves whose it is.
        let left = desk.imported("field/.import-0123456789abcdef.tmp");
        write(&left, "# Slu");
        desk.copy();
        assert_eq!(fs::read_to_string(&left).unwrap(), "# Slu");
        fs::remove_file(&left).unwrap();
        assert_eq!(contents(&whole.vault), contents(&desk.vault), "{done} done");
    }
}

#[test]
fn a_changed_original_is_refused() {
    let desk = Desk::new();
    desk.plan();
    // Of the same size, so that only the checksum tells.
    desk.write("field/Sluice log.md", "# Sluice log\nRepaired in Mai.\n");
    desk.refuses("field/Sluice log.md: it changed since the plan was made");
    fs::remove_file(desk.collection.join("field/Sluice log.md")).unwrap();
    desk.refuses("field/Sluice log.md: it is gone since the plan was made");
    // Nor is a link followed to where the bytes now are.
    let away = desk.root.with_file_name("away.md");
    fs::write(&away, "# Sluice log\nRepaired in May.\n").unwrap();
    symlink(&away, desk.collection.join("field/Sluice log.md")).unwrap();
    desk.refuses("field/Sluice log.md: it changed since the plan was made");
}

#[test]
fn a_file_changed_after_its_import_is_refused_and_the_old_copy_stays() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    desk.write("index.md", "# Index\nRewritten.\n");
    desk.write("new.md", "# New\n");
    let plan = desk.plan();
    assert!(plan["files"].to_string().contains("\"changed\""), "{plan}");
    desk.refuses("index.md: an earlier import copied another version of it");

    // Asked to, it copies the others.
    let old = fs::read(desk.imported("index.md")).unwrap();
    let (report, accepted) = desk.apply(&["--copy", "--skip-refused"]).unwrap();
    assert!(!accepted);
    assert!(report.starts_with("IMPORTED"), "{report}");
    assert!(report.contains("     1 copied"), "{report}");
    assert!(desk.imported("new.md").is_file());
    assert_eq!(fs::read(desk.imported("index.md")).unwrap(), old);

    // Deleting the copy does not make room for another version.
    fs::remove_file(desk.imported("index.md")).unwrap();
    desk.plan();
    desk.refuses("index.md: an earlier import copied another version of it");
}

#[test]
fn a_file_of_the_vault_is_never_replaced() {
    let desk = Desk::new();
    // Planned while the place was free: the plan says "copy".
    desk.plan();
    // Of the same size, so that only the content tells.
    let other = fs::read_to_string(desk.collection.join("index.md")).unwrap();
    write(&desk.imported("index.md"), &other.replace("See", "Saw"));
    desk.refuses("index.md: the vault already has a file there with other content");
    // And planned with it there.
    desk.plan();
    desk.refuses("index.md: the vault already has a file there with other content");
}

#[test]
fn names_that_some_file_systems_hold_to_be_one_are_refused() {
    let desk = Desk::new();
    desk.plan();
    // Again after the plan, then before it.
    write(&desk.imported("Index.md"), "# Mine\n");
    for _ in 0..2 {
        desk.refuses("index.md: ");
        desk.plan();
    }
}

#[test]
fn a_link_in_the_vault_is_not_followed() {
    let desk = Desk::new();
    desk.plan();
    let outside = desk.root.with_file_name("outside");
    fs::create_dir(&outside).unwrap();
    write(&outside.join("notebook/import-manifest.json"), "not one");
    let before = snapshot(&outside);
    for (link, target) in [
        ("sources", outside.clone()),
        ("sources/notebook", outside.join("notebook")),
    ] {
        let link = desk.vault.join(link);
        fs::create_dir_all(link.parent().unwrap()).unwrap();
        symlink(&target, &link).unwrap();
        desk.refuses("in the vault is not a plain directory");
        let (_, accepted) = desk.apply(&["--copy", "--skip-refused"]).unwrap();
        assert!(!accepted);
        assert_eq!(before, snapshot(&outside));
        fs::remove_file(&link).unwrap();
    }
    // The vault itself is not reached through one either.
    let alias = desk.root.with_file_name("alias");
    symlink(&desk.root, &alias).unwrap();
    let mut desk = desk;
    desk.vault = alias.join("vaults/person/alex");
    desk.fails("reached without symbolic links");
}

#[test]
fn a_plan_cannot_reach_outside_the_two_directories() {
    let desk = Desk::new();
    let good = desk.plan();
    let edits: [(&str, Value, &str); 9] = [
        ("/version", json!(2), "version 2"),
        ("/subtree", json!("sources"), "one directory name"),
        ("/subtree", json!("notes/notebook"), "one directory name"),
        ("/subtree", json!("sources/.."), "one directory name"),
        (
            "/files/0/source",
            json!("../secret.md"),
            "not a note inside",
        ),
        ("/files/0/source", json!("/etc/x.md"), "not a note inside"),
        (
            "/files/0/source",
            json!("field/map.png"),
            "not a note inside",
        ),
        (
            "/files/0/destination",
            json!("projects/a.md"),
            "not to the same path",
        ),
        ("/files/0/sha256", json!("abc"), "no checksum"),
    ];
    for (pointer, value, why) in edits {
        let mut plan = good.clone();
        *plan.pointer_mut(pointer).unwrap() = value.clone();
        fs::write(&desk.plan, plan.to_string()).unwrap();
        let before = snapshot(desk.root.parent().unwrap());
        let error = desk.apply(&["--copy"]).unwrap_err();
        assert!(error.contains(why), "{pointer} = {value}: {error}");
        assert_eq!(before, snapshot(desk.root.parent().unwrap()));
    }
}

#[test]
fn the_vault_must_be_named_and_apart_from_the_collection() {
    let mut desk = Desk::new();
    desk.plan();
    let vault = desk.vault.clone();
    for (wrong, why) in [
        (desk.root.clone(), "is a root, not a vault"),
        (desk.collection.clone(), "must not contain one another"),
        (
            desk.collection.join("field"),
            "must not contain one another",
        ),
        (vault.join("nothing"), "No such file"),
    ] {
        desk.vault = wrong;
        let error = desk.apply(&["--copy"]).unwrap_err();
        assert!(error.contains(why), "{error}");
    }
    desk.vault = vault;
    let other = fs::File::open(&desk.vault).unwrap();
    other.lock().unwrap();
    let error = desk.apply(&["--copy"]).unwrap_err();
    assert!(error.contains("another import"), "{error}");
    assert!(desk.apply(&[]).is_ok(), "a preview needs no lock");
}

/// The lines of the report under the line that starts with `heading`.
fn section<'a>(report: &'a str, heading: &str) -> Vec<&'a str> {
    report
        .lines()
        .skip_while(|line| !line.starts_with(heading))
        .skip(1)
        .map_while(|line| line.strip_prefix("  - "))
        .collect()
}

#[test]
fn the_report_names_links_that_lead_nowhere() {
    let desk = Desk::new();
    write(&desk.vault.join("projects/Weir.md"), "# The weir\n");
    desk.write("other/Twin.md", "# Twin\n");
    desk.write("field/Twin.md", "# Twin\n");
    desk.write(
        "links.md",
        "[[Heron survey]] [[Herons|the birds]] [[Weir]] [[index#Index]] [[#Here]]\n\
         [[field/Herons]] [[herons]] [[Twin]] [[Nobody]] [[map.png]]\n\
         `[[in code]]` [web](https://example.test/x) [up](#here)\n\
         [ok](field/Herons.md) [ok](<field/Sluice log.md>) [ok](field/Sluice%20log.md#may)\n\
         [no](field/none.md) [out](../../../../x.md) ![m](field/map.png)\n\
         [ref]: missing.md\n\
         ```\n[[in a fence]]\n```\n\
         [[After \u{202e}the fence]]\n",
    );
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    assert_eq!(
        section(&report, "Nothing in the collection or the vault"),
        [
            "field/Herons.md:5 [[Gone]]",
            "links.md:2 [[Nobody]]",
            "links.md:5 field/none.md",
            "links.md:5 ../../../../x.md",
            "links.md:6 missing.md",
            "links.md:10 [[After \\u{202e}the fence]]",
        ]
    );
    assert_eq!(
        section(&report, "The file is not copied"),
        [
            "field/Herons.md:5 [[map.png]] -> field/map.png",
            "links.md:2 [[map.png]] -> field/map.png",
            "links.md:5 field/map.png -> field/map.png",
        ]
    );
    let moved = "sources/notebook/field/";
    assert_eq!(
        section(&report, "The note is there, but"),
        [
            format!("index.md:2 [[field/Sluice log]] -> {moved}Sluice log.md"),
            format!("links.md:2 [[field/Herons]] -> {moved}Herons.md"),
            format!("links.md:2 [[herons]] -> {moved}Herons.md"),
        ]
    );
    assert_eq!(
        section(&report, "Several notes have this name"),
        [format!(
            "links.md:2 [[Twin]] -> {moved}Twin.md, sources/notebook/other/Twin.md"
        )]
    );
}

#[test]
fn the_report_names_what_only_obsidian_does() {
    let desk = Desk::new();
    desk.write("board.canvas", "{}");
    desk.write(".obsidian/app.json", "{}");
    let text = "---\naliases: [bird book]\n---\n# Log\n\
                [[Herons#^a1b2]] [[Herons#Counts]]\n\
                %% not for\nothers %%\n\
                > [!warning] Mind the step\n\
                ```dataview\nLIST\n```\n\
                Count `= this.count` and std::vector, and `a %% b`\n\
                rating:: 5\n\
                <% tp.date.now() %>\n";
    desk.write("log.md", text);
    desk.plan();
    let report = desk.copy();
    for (heading, places) in [
        ("Embeds", vec!["field/Herons.md:5"]),
        ("Links to a block", vec!["log.md:5"]),
        ("Links to a heading", vec!["log.md:5"]),
        ("Aliases", vec!["log.md:2"]),
        ("Comments", vec!["log.md:6"]),
        ("Dataview, Tasks", vec!["log.md:9", "log.md:12"]),
        ("Templater", vec!["log.md:14"]),
        ("Dataview fields", vec!["log.md:13"]),
        ("Callouts", vec!["log.md:8"]),
        ("Canvas and Bases files", vec!["board.canvas"]),
        ("Directories whose name starts", vec![".obsidian"]),
        (
            "The name does not end in .md",
            vec!["board.canvas", "field/map.png"],
        ),
    ] {
        assert_eq!(section(&report, heading), places, "{heading}:\n{report}");
    }
    assert_eq!(fs::read_to_string(desk.imported("log.md")).unwrap(), text);
}

#[test]
fn a_long_list_is_cut_unless_asked_for() {
    let desk = Desk::new();
    let links: String = (0..25).map(|i| format!("[[Nobody {i}]]\n")).collect();
    desk.write("links.md", &links);
    desk.plan();
    let (short, _) = desk.apply(&[]).unwrap();
    // The 25, and [[Gone]].
    assert_eq!(section(&short, "Nothing in the collection").len(), 20);
    assert!(
        short.contains("... and 6 more; --full lists them"),
        "{short}"
    );
    let (full, _) = desk.apply(&["--full"]).unwrap();
    assert_eq!(section(&full, "Nothing in the collection").len(), 26);
}

#[test]
fn a_manifest_of_another_kind_stops_the_import() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    desk.write("new.md", "# New\n");
    desk.plan();
    let path = desk.imported("import-manifest.json");
    let good = fs::read_to_string(&path).unwrap();
    for (bad, why) in [
        (
            good.replace("\"version\": 1", "\"version\": 2"),
            "version 2",
        ),
        (
            good.replace("\"sources/notebook\"", "\"sources/x\""),
            "sources/x",
        ),
        ("{".to_string(), "not a manifest"),
        // It would be rewritten without these.
        (good.replacen('{', "{\n  \"mine\": 1,", 1), "it was edited"),
        (good.clone() + "\n", "it was edited"),
    ] {
        assert_ne!(bad, good);
        fs::write(&path, bad).unwrap();
        desk.fails(why);
    }
    // A good one, but reached through a link; a directory; a pipe, which is not waited on.
    fs::remove_file(&path).unwrap();
    let away = desk.root.with_file_name("away.json");
    fs::write(&away, &good).unwrap();
    symlink(&away, &path).unwrap();
    desk.fails("something other than a file");
    fs::remove_file(&path).unwrap();
    fs::create_dir(&path).unwrap();
    desk.fails("something other than a file");
    fs::remove_dir(&path).unwrap();
    let made = Command::new("mkfifo").arg(&path).status().unwrap();
    assert!(made.success());
    desk.fails("something other than a file");
}

#[test]
fn a_directory_cannot_take_the_name_of_the_manifest() {
    for name in ["import-manifest.json", "Import-Manifest.JSON"] {
        let desk = Desk::new();
        desk.write(&format!("{name}/chapter.md"), "# Chapter\n");
        desk.plan();
        desk.refuses("is the name of the import's own record");
        for _ in 0..2 {
            let (report, _) = desk.apply(&["--copy", "--skip-refused"]).unwrap();
            assert!(report.starts_with("IMPORTED"), "{report}");
            assert!(desk.imported("import-manifest.json").is_file());
        }
    }
}

#[test]
fn an_edited_plan_does_not_bring_two_spellings_of_a_name() {
    let desk = Desk::new();
    desk.write("Field/other.md", "# Other\n");
    if desk.collection.join("Field/Herons.md").exists() {
        return; // This file system holds the two to be one.
    }
    let mut plan = desk.plan();
    for file in plan["files"].as_array_mut().unwrap() {
        file["status"] = json!("copy");
        file.as_object_mut().unwrap().remove("reason");
    }
    fs::write(&desk.plan, plan.to_string()).unwrap();
    desk.refuses("Field/other.md: its name differs only in letter case");
    desk.refuses("field/Herons.md: its name differs only in letter case");
}

#[test]
fn a_file_in_place_of_a_directory_is_refused_in_the_report() {
    let desk = Desk::new();
    write(&desk.vault.join("sources"), "a file");
    // The planner calls these blocked; an older plan does not.
    let mut plan = desk.plan();
    desk.refuses("index.md: something else is in the way");
    for file in plan["files"].as_array_mut().unwrap() {
        file["status"] = json!("copy");
    }
    fs::write(&desk.plan, plan.to_string()).unwrap();
    desk.refuses("index.md: \"sources\" in the vault is not a plain directory");
}

/// The copy of `desk`, with `change` made between its check and its first write.
fn changed_meanwhile(desk: &Desk, change: impl FnOnce()) -> Result<bool, String> {
    let plan = plan::Plan::parse(&fs::read_to_string(&desk.plan).unwrap()).unwrap();
    let (collection, vault) = copy::directories(&desk.collection, &desk.vault).unwrap();
    let work = copy::check(&plan, &collection, &vault).unwrap();
    assert_eq!(work.refused(), 0);
    change();
    copy::copy(&plan, &work, &collection, &vault)
}

#[test]
fn a_file_that_appears_during_the_copy_is_not_replaced() {
    let desk = Desk::new();
    desk.plan();
    let mine = desk.imported("index.md");
    let error = changed_meanwhile(&desk, || write(&mine, "# Mine\n")).unwrap_err();
    assert!(error.contains("a file appeared in the vault"), "{error}");
    assert_eq!(fs::read_to_string(&mine).unwrap(), "# Mine\n");
    let is_temporary = |path: &PathBuf| path.extension().is_some_and(|e| e == "tmp");
    assert!(!contents(&desk.vault).keys().any(is_temporary));
}

#[test]
fn an_original_that_changes_during_the_copy_stops_it_there() {
    let desk = Desk::new();
    desk.plan();
    let change = || desk.write("index.md", "# Index\nChanged meanwhile.\n");
    let error = changed_meanwhile(&desk, change).unwrap_err();
    assert!(error.contains("it changed since the plan"), "{error}");
    assert!(error.contains("2 files were copied before it"), "{error}");
    assert!(!desk.imported("index.md").exists());
    // Planning again goes on from there.
    desk.plan();
    desk.copy();
    assert_eq!(
        fs::read(desk.imported("index.md")).unwrap(),
        fs::read(desk.collection.join("index.md")).unwrap()
    );
}

#[test]
fn a_note_already_there_is_looked_at_again() {
    for lose_the_copy in [true, false] {
        let desk = Desk::new();
        desk.plan();
        let there = desk.imported("field/Herons.md");
        let original = desk.collection.join("field/Herons.md");
        write(&there, &fs::read_to_string(&original).unwrap());
        let error = changed_meanwhile(&desk, || {
            fs::remove_file(if lose_the_copy { &there } else { &original }).unwrap();
        })
        .unwrap_err();
        assert!(error.contains("stopped at \"field/Herons.md\""), "{error}");
        assert!(!desk.imported("import-manifest.json").exists());
    }
}

#[test]
fn the_manifest_is_looked_at_again_before_it_is_written() {
    let desk = Desk::new();
    desk.plan();
    let path = desk.imported("import-manifest.json");
    // One appears where none was; then the one that was read changes.
    let error = changed_meanwhile(&desk, || write(&path, "my own record")).unwrap_err();
    assert!(error.contains("but not the manifest"), "{error}");
    assert_eq!(fs::read_to_string(&path).unwrap(), "my own record");
    fs::remove_file(&path).unwrap();
    desk.copy();
    desk.write("new.md", "# New\n");
    desk.plan();
    let error = changed_meanwhile(&desk, || write(&path, "my own record")).unwrap_err();
    assert!(error.contains("it changed during the copy"), "{error}");
    assert_eq!(fs::read_to_string(&path).unwrap(), "my own record");
}

#[test]
fn the_report_tells_an_old_version_from_an_imported_note() {
    let desk = Desk::new();
    write(
        &desk.imported("field/Herons.md"),
        "# Heron survey\nAn older one.\n",
    );
    desk.write(
        "links.md",
        "[[Herons|Quillmere gossip]] [[field/Herons]] [a](field/Herons.md)\n\
         [[sluice LOG]] ![[Nobody|more gossip]]\n",
    );
    desk.plan();
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    assert_eq!(
        section(&report, "The file is not copied"),
        [
            "index.md:2 [[Herons]] -> field/Herons.md",
            "links.md:1 [[Herons]] -> field/Herons.md",
            "links.md:1 [[field/Herons]] -> field/Herons.md",
            "links.md:1 field/Herons.md -> field/Herons.md",
        ]
    );
    let sluice = "sources/notebook/field/Sluice log.md";
    assert_eq!(
        section(&report, "The note is there, but"),
        [
            format!("index.md:2 [[field/Sluice log]] -> {sluice}"),
            format!("links.md:2 [[sluice LOG]] -> {sluice}"),
        ]
    );
    assert_eq!(
        section(&report, "Nothing in the collection"),
        ["links.md:2 [[Nobody]]"]
    );
    assert!(!report.contains("gossip"), "a note is quoted:\n{report}");
}

#[test]
fn a_title_that_differs_only_in_case_is_found() {
    let desk = Desk::new();
    desk.write("links.md", "[[heron SURVEY]]\n");
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    assert!(
        section(&report, "The note is there, but")
            .contains(&"links.md:1 [[heron SURVEY]] -> sources/notebook/field/Herons.md"),
        "{report}"
    );
}

#[cfg(target_os = "linux")]
#[test]
fn names_that_are_not_utf_8_are_told_apart() {
    use std::os::unix::ffi::OsStrExt;
    let desk = Desk::new();
    for name in [b"\xff.md", b"\xfe.md"] {
        let path = desk.collection.join(std::ffi::OsStr::from_bytes(name));
        fs::write(path, "").unwrap();
    }
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    assert_eq!(
        section(&report, "The name is not UTF-8"),
        [
            "\u{fffd}.md (bytes fe2e6d64)",
            "\u{fffd}.md (bytes ff2e6d64)"
        ]
    );
}

#[test]
fn a_rename_that_changes_only_case_does_not_bring_another_version() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    fs::remove_file(desk.imported("index.md")).unwrap();
    fs::remove_file(desk.collection.join("index.md")).unwrap();
    desk.write("Index.md", "# Index\nRewritten.\n");
    desk.plan();
    desk.refuses("Index.md: its name differs only in letter case");
}

#[test]
fn an_import_of_nothing_says_so() {
    let desk = Desk::new();
    fs::remove_dir_all(&desk.collection).unwrap();
    desk.write("map.png", "not really a picture");
    desk.plan();
    let (report, accepted) = desk.apply(&["--copy"]).unwrap();
    assert!(accepted);
    assert!(
        report.starts_with("NOT IMPORTED: the plan has no note"),
        "{report}"
    );
    assert!(!report.contains("manifest"), "{report}");
    assert!(!desk.vault.join("sources").exists());
}

#[test]
fn a_link_the_vault_takes_for_another_note_is_reported() {
    let desk = Desk::new();
    // Notes of the vault with the names of notes of the collection.
    write(&desk.vault.join("field/Herons.md"), "# Other birds\n");
    write(&desk.vault.join("projects/Weir.md"), "# map.png\n");
    // And a title of one note that is the file name of another.
    desk.write("Pond.md", "# The pond\n");
    desk.write("field/Reeds.md", "# Pond\n");
    desk.write(
        "links.md",
        "[[field/Herons]] [[Pond]] [[field/Reeds]] [[Reeds]]\n",
    );
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    let there = section(&report, "The note is there, but");
    for link in [
        "links.md:1 [[field/Herons]] -> sources/notebook/field/Herons.md",
        "links.md:1 [[Pond]] -> sources/notebook/Pond.md",
        "links.md:1 [[field/Reeds]] -> sources/notebook/field/Reeds.md",
    ] {
        assert!(there.contains(&link), "{link}:\n{report}");
    }
    assert!(!report.contains("[[Reeds]]"), "{report}");
    // A picture of the collection, not the note of the vault with that title.
    let left_out = section(&report, "The file is not copied");
    assert_eq!(left_out, ["field/Herons.md:5 [[map.png]] -> field/map.png"]);
}

#[test]
fn words_that_only_look_like_a_link_are_not_quoted() {
    let desk = Desk::new();
    desk.write(
        "draft.md",
        "Internal ](<private draft>) and ](secret)\n[![m](one.png)](two.md) [a [b] c](three.md)\n",
    );
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    assert!(
        !report.contains("private") && !report.contains("secret"),
        "{report}"
    );
    for target in ["one.png", "two.md", "three.md"] {
        assert!(report.contains(&format!("draft.md:2 {target}")), "{report}");
    }
}
