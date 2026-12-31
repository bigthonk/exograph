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

use exo_hash::sha256_hex;
use serde_json::{Value, json};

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
        fs::create_dir_all(root.join("vaults/person/alex")).unwrap();
        fs::create_dir_all(root.join("vaults/org")).unwrap();
        fs::write(
            root.join("exograph.toml"),
            r#"schema = 2
organisation = "alex"
[people.alex]
[agents.test-agent]
owner = "person:alex"
"#,
        )
        .unwrap();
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

    /// The records of the imports so far.
    fn manifests(&self) -> Vec<PathBuf> {
        let entries = fs::read_dir(self.imported("")).into_iter().flatten();
        let paths = entries.map(|entry| entry.unwrap().path());
        paths
            .filter(|path| path.extension().is_some_and(|e| e == "json"))
            .collect()
    }

    /// What `tool` answers in a new MCP session. The server brings its index up to date by
    /// itself, so new sessions ask until `done` accepts an answer, or time is up.
    fn ask_new_sessions(&self, tool: &str, arguments: &Value, done: fn(&Value) -> bool) -> Value {
        let started = std::time::Instant::now();
        loop {
            let answer = self.ask_new_session(tool, arguments);
            if done(&answer) || started.elapsed().as_secs() > 60 {
                return answer;
            }
        }
    }

    fn ask_new_session(&self, tool: &str, arguments: &Value) -> Value {
        let mut child = Command::new(server())
            .args(["serve", "--for", "person:alex", "--as"])
            .arg("agent:test-agent")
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

fn server() -> PathBuf {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../target/debug/exograph");
    assert!(
        path.is_file(),
        "build the portable exograph binary before the import tests"
    );
    path
}

/// Build the standalone examples before running this integration suite.
fn example(name: &str) -> PathBuf {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/debug/examples")
        .join(name);
    assert!(
        path.is_file(),
        "first run: cargo build --locked --manifest-path examples/import/Cargo.toml --examples"
    );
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
    // The root has an index, made before the import.
    let sync = Command::new(server())
        .args(["sync", "--no-fetch", "--root"])
        .arg(&desk.root)
        .output()
        .unwrap();
    assert!(sync.status.success(), "{sync:?}");
    let before = desk.ask_new_session("search", &question);
    assert_eq!(before["hits"], json!([]));

    let original = snapshot(&desk.collection);
    desk.plan();
    desk.copy();
    assert_eq!(original, snapshot(&desk.collection), "the originals");

    // As the README has it: nothing but a new session.
    let answer = desk.ask_new_sessions("search", &question, |a| a["hits"] != json!([]));
    let found = &answer["hits"][0]["loc"];
    let note = "sources/notebook/field/Herons.md";
    assert_eq!(found["note"], note, "{answer}");
    assert_eq!(found["lines"], json!([3, 3]), "{answer}");
    let read = desk.ask_new_session("read", &json!({"note": note}));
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
    let manifests = desk.manifests();
    assert_eq!(manifests.len(), 1);
    let manifest = manifests[0].strip_prefix(&desk.vault).unwrap();
    assert_eq!(
        contents(&desk.vault).into_keys().collect::<Vec<_>>(),
        [
            "sources/notebook/field/Herons.md",
            "sources/notebook/field/Sluice log.md",
            manifest.to_str().unwrap(),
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
    let text = fs::read_to_string(&desk.manifests()[0]).unwrap();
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
    write(
        &outside.join("notebook/import-0123456789abcdef.json"),
        "not a manifest",
    );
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
fn a_manifest_that_is_not_as_it_was_written_stops_the_import() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    desk.write("new.md", "# New\n");
    desk.plan();
    let path = desk.manifests().remove(0);
    let good = fs::read_to_string(&path).unwrap();
    let mut empty: Value = serde_json::from_str(&good).unwrap();
    empty["files"] = json!({});
    for bad in [
        good.replacen('{', "{\n  \"mine\": 1,", 1),
        serde_json::to_string_pretty(&empty).unwrap() + "\n",
        String::new(),
    ] {
        fs::write(&path, bad).unwrap();
        desk.fails("its content does not match its name");
    }
    // Named for its content, but of another version, of another place, or no manifest.
    fs::remove_file(&path).unwrap();
    for (bad, why) in [
        (
            good.replace("\"version\": 1", "\"version\": 2"),
            "another version",
        ),
        (
            good.replace("\"sources/notebook\"", "\"sources/x\""),
            "or place",
        ),
        ("{".to_string(), "EOF"),
    ] {
        let name = format!("import-{}.json", &sha256_hex(bad.as_bytes())[..16]);
        fs::write(desk.imported(&name), bad).unwrap();
        desk.fails(why);
        fs::remove_file(desk.imported(&name)).unwrap();
    }
    // A good one, but with a name in the collection too.
    let archived = desk.collection.join("record.json");
    fs::write(&path, &good).unwrap();
    desk.apply(&[]).unwrap();
    fs::hard_link(&path, &archived).unwrap();
    desk.fails("it has another name somewhere");
    fs::remove_file(&archived).unwrap();
    fs::remove_file(&path).unwrap();
    // A good one, but reached through a link; a directory; a pipe, which is not waited on.
    let away = desk.root.with_file_name("away.json");
    fs::write(&away, &good).unwrap();
    symlink(&away, &path).unwrap();
    desk.fails("not an ordinary file");
    fs::remove_file(&path).unwrap();
    fs::create_dir(&path).unwrap();
    desk.fails("not an ordinary file");
    fs::remove_dir(&path).unwrap();
    let made = Command::new("mkfifo").arg(&path).status().unwrap();
    assert!(made.success());
    desk.fails("not an ordinary file");
}

#[test]
fn every_import_has_a_manifest_of_its_own() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    let first = desk.manifests().remove(0);
    let before = fs::read(&first).unwrap();
    desk.write("new.md", "# New\n");
    desk.plan();
    desk.copy();
    assert_eq!(desk.manifests().len(), 2);
    assert_eq!(fs::read(&first).unwrap(), before);
}

#[test]
fn a_directory_cannot_take_the_name_of_a_manifest() {
    for name in [
        "import-0123456789abcdef.json",
        "Import-0123456789ABCDEF.JSON",
    ] {
        let desk = Desk::new();
        desk.write(&format!("{name}/chapter.md"), "# Chapter\n");
        desk.plan();
        desk.refuses("a name that this program keeps for its own records");
        for _ in 0..2 {
            let (report, _) = desk.apply(&["--copy", "--skip-refused"]).unwrap();
            assert!(report.starts_with("IMPORTED"), "{report}");
            assert_eq!(desk.manifests().len(), 1);
        }
    }
}

#[test]
fn a_note_and_a_directory_cannot_trade_places() {
    let desk = Desk::new();
    desk.write("pond.md", "# Pond\n");
    desk.write("reeds.md/leaf.md", "# Leaf\n");
    desk.plan();
    desk.copy();
    fs::remove_file(desk.imported("pond.md")).unwrap();
    fs::remove_dir_all(desk.imported("reeds.md")).unwrap();
    fs::remove_file(desk.collection.join("pond.md")).unwrap();
    fs::remove_dir_all(desk.collection.join("reeds.md")).unwrap();
    desk.write("pond.md/leaf.md", "# Leaf\n");
    desk.write("reeds.md", "# Reeds\n");
    desk.plan();
    desk.refuses("pond.md/leaf.md: an earlier import has a note where");
    desk.refuses("reeds.md: an earlier import has a note where");
}

#[test]
fn a_hard_link_is_not_a_copy() {
    use std::os::unix::ffi::OsStrExt;
    // To its own original, to another file with the same content, to one in a directory the
    // plan does not look into, and to one whose name the plan cannot spell.
    let odd = std::ffi::OsStr::from_bytes(b"\xff.md");
    for other in ["index.md", "twin.md", ".trash/index.md"].map(Path::new) {
        refuses_a_hard_link(other);
    }
    // macOS has no such names.
    if cfg!(target_os = "linux") {
        refuses_a_hard_link(Path::new(odd));
    }
}

fn refuses_a_hard_link(other: &Path) {
    let desk = Desk::new();
    let other = desk.collection.join(other);
    if !other.exists() {
        let text = fs::read_to_string(desk.collection.join("index.md")).unwrap();
        write(&other, &text);
    }
    desk.plan();
    fs::create_dir_all(desk.imported("")).unwrap();
    fs::hard_link(&other, desk.imported("index.md")).unwrap();
    desk.refuses("index.md: the vault's file there has another name somewhere");
}

#[test]
fn a_run_killed_after_it_placed_a_note_is_finished_by_the_next() {
    let desk = Desk::new();
    desk.plan();
    desk.copy();
    // Its temporary name is a second link to the note, and there is no manifest.
    let left = desk.imported(".import-0123456789abcdef.tmp");
    fs::hard_link(desk.imported("index.md"), &left).unwrap();
    fs::remove_file(&desk.manifests()[0]).unwrap();
    desk.copy();
    assert_eq!(desk.manifests().len(), 1);
    assert!(left.exists());
    // One, not two.
    let more = desk.imported(".import-fedcba9876543210.tmp");
    fs::hard_link(&left, &more).unwrap();
    desk.refuses("index.md: the vault's file there has another name somewhere");
    fs::remove_file(&more).unwrap();
    // Any other name counts.
    fs::rename(&left, desk.imported(".import-mine.tmp")).unwrap();
    desk.refuses("index.md: the vault's file there has another name somewhere");
}

#[test]
fn an_edited_list_of_ignored_files_decides_nothing() {
    let desk = Desk::new();
    let mut plan = desk.plan();
    desk.copy();
    let ignored = json!({"source": "../root/vaults/person/alex/sources/notebook/index.md",
        "reason": "not_markdown"});
    plan["ignored"].as_array_mut().unwrap().push(ignored);
    fs::write(&desk.plan, plan.to_string()).unwrap();
    let (report, accepted) = desk.apply(&[]).unwrap();
    assert!(accepted, "{report}");
}

#[test]
fn manifests_that_disagree_stop_the_import() {
    // Two vaults, each with a true manifest, merged without the note.
    let (one, two) = (Desk::new(), Desk::new());
    two.write("index.md", "# Index\nAnother version.\n");
    for desk in [&one, &two] {
        desk.plan();
        desk.copy();
    }
    for (desk, from) in [(&one, &two), (&two, &one)] {
        let manifest = from.manifests().remove(0);
        fs::copy(
            &manifest,
            desk.imported(manifest.file_name().unwrap().to_str().unwrap()),
        )
        .unwrap();
        fs::remove_file(desk.imported("index.md")).unwrap();
        desk.fails("disagree about \"sources/notebook/index.md\"");
        // The other desk is yet to get its copy of one manifest.
        fs::remove_file(desk.imported(manifest.file_name().unwrap().to_str().unwrap())).unwrap();
    }
}

#[test]
fn manifests_with_a_note_where_another_has_a_directory_stop_the_import() {
    for (here, there, about) in [
        ("pond.md", "pond.md/leaf.md", "sources/notebook/pond.md"),
        ("pond.md/leaf.md", "pond.md", "sources/notebook/pond.md"),
        ("Pond/a.md", "pond/b.md", "ond\""),
    ] {
        let (one, two) = (Desk::new(), Desk::new());
        for (desk, note) in [(&one, here), (&two, there)] {
            desk.write(note, "# Pond\n");
            desk.plan();
            desk.copy();
            fs::remove_file(desk.collection.join(note)).unwrap();
        }
        let manifest = two.manifests().remove(0);
        let name = manifest.file_name().unwrap().to_str().unwrap();
        fs::copy(&manifest, one.imported(name)).unwrap();
        // Neither note is in the vault or the plan any more.
        fs::remove_file(one.imported(here)).unwrap();
        one.write("new.md", "# New\n");
        one.plan();
        one.fails("disagree about");
        one.fails(about);
    }
}

#[test]
fn a_file_of_the_vault_that_cannot_be_read_is_refused() {
    use std::os::unix::fs::PermissionsExt;
    let desk = Desk::new();
    desk.plan();
    let there = desk.imported("index.md");
    let same_size = fs::read_to_string(desk.collection.join("index.md")).unwrap();
    write(&there, &same_size);
    fs::set_permissions(&there, fs::Permissions::from_mode(0o000)).unwrap();
    if fs::read(&there).is_ok() {
        return; // The tests run as root.
    }
    let (report, accepted) = desk.apply(&["--copy", "--skip-refused"]).unwrap();
    assert!(!accepted);
    assert!(
        report.contains("index.md: the vault has a file there that cannot be read"),
        "{report}"
    );
    assert!(report.contains("     2 copied"), "{report}");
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
    desk.refuses("Index.md: an earlier import has \"sources/notebook/index.md\" where this needs");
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
    assert!(!report.contains("checksums"), "{report}");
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
        "Internal ](<private draft>) and ](secret) \\[x](private) \\[[private]]\n[![m](one.png)](two.md) [a [b] c](three.md)\n",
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

#[test]
fn a_link_relative_to_its_note_is_followed() {
    let desk = Desk::new();
    desk.write(
        "field/log.md",
        "[[../index]] [[./Herons]] [[../../out]] [[../gone]]\n",
    );
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    let there = section(&report, "The note is there, but");
    let link = "field/log.md:1 [[../index]] -> sources/notebook/index.md";
    assert!(there.contains(&link), "{report}");
    let nothing = section(&report, "Nothing in the collection");
    for link in ["field/log.md:1 [[../../out]]", "field/log.md:1 [[../gone]]"] {
        assert!(nothing.contains(&link), "{report}");
    }
    assert!(!report.contains("[[./Herons]]"), "{report}");
}

#[test]
fn a_whole_path_goes_before_the_end_of_another() {
    let desk = Desk::new();
    desk.write("a/field/Herons.md", "# Other herons\n");
    desk.write("b/Reeds/x.md", "# One\n");
    desk.write("c/Reeds/x.md", "# Two\n");
    desk.write("links.md", "[[field/Herons]] [[Reeds/x]]\n");
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    let there = section(&report, "The note is there, but");
    let link = "links.md:1 [[field/Herons]] -> sources/notebook/field/Herons.md";
    assert!(there.contains(&link), "{report}");
    let several = section(&report, "Several notes have this name");
    let link =
        "links.md:1 [[Reeds/x]] -> sources/notebook/b/Reeds/x.md, sources/notebook/c/Reeds/x.md";
    assert!(several.contains(&link), "{report}");
}

#[test]
fn a_refused_note_goes_before_a_copied_one_that_only_ends_like_it() {
    let desk = Desk::new();
    desk.write("Weir.md", "# The weir\n");
    desk.write("archive/Weir.md", "# An old weir\n");
    desk.write("links.md", "[[Weir]]\n");
    desk.plan();
    desk.write("Weir.md", "# Rewritten\n");
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    let left_out = section(&report, "The file is not copied");
    assert!(
        left_out.contains(&"links.md:1 [[Weir]] -> Weir.md"),
        "{report}"
    );
}

#[test]
fn a_link_that_could_mean_several_notes_is_reported() {
    let desk = Desk::new();
    // One title, but a file name of six.
    desk.write("a/Twin.md", "# Twin\n");
    for dir in ["b", "c", "d", "e", "f"] {
        desk.write(&format!("{dir}/Twin.md"), &format!("# Different {dir}\n"));
    }
    desk.write("links.md", "[[Twin]]\n");
    desk.plan();
    let several = |flags: &[&str]| {
        let (report, _) = desk.apply(flags).unwrap();
        section(&report, "Several notes have this name").join("")
    };
    assert!(several(&[]).ends_with("sources/notebook/e/Twin.md and 1 more"));
    assert!(several(&["--full"]).ends_with("sources/notebook/f/Twin.md"));
}

#[test]
fn a_link_that_could_mean_a_refused_note_too_is_reported() {
    let desk = Desk::new();
    desk.write("a/Twin.md", "# One\n");
    desk.write("b/Twin.md", "# Two\n");
    desk.write("links.md", "[[Twin]]\n");
    desk.plan();
    desk.write("b/Twin.md", "# Rewritten\n");
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    let several = section(&report, "Several notes have this name");
    let link = "links.md:1 [[Twin]] -> sources/notebook/a/Twin.md, b/Twin.md (not copied)";
    assert!(several.contains(&link), "{report}");
    // With neither copied, both are named.
    desk.write("a/Twin.md", "# Rewritten\n");
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    let left_out = section(&report, "The file is not copied");
    let link = "links.md:1 [[Twin]] -> a/Twin.md, b/Twin.md";
    assert!(left_out.contains(&link), "{report}");
}

#[test]
fn a_refused_whole_path_goes_before_several_that_end_like_it() {
    let desk = Desk::new();
    for (note, title) in [("Weir.md", "1"), ("a/Weir.md", "2"), ("b/Weir.md", "3")] {
        desk.write(note, &format!("# Weir number {title}\n"));
    }
    desk.write("links.md", "[[Weir]]\n");
    desk.plan();
    desk.write("Weir.md", "# Rewritten\n");
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    let left_out = section(&report, "The file is not copied");
    assert!(
        left_out.contains(&"links.md:1 [[Weir]] -> Weir.md"),
        "{report}"
    );
    assert!(!report.contains("Several notes have this name"), "{report}");
}

#[test]
fn a_refused_note_is_not_a_directory() {
    let desk = Desk::new();
    desk.write("Pond.md", "# Pond\n");
    desk.write("archive/Pond/Leaf.md", "# A leaf\n");
    desk.write("links.md", "[[Pond/Leaf]] [[.trash/Leaf]]\n");
    desk.write(".trash/Leaf.md", "# Old leaf\n");
    desk.plan();
    desk.write("Pond.md", "# Rewritten\n");
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    let there = section(&report, "The note is there, but");
    let link = "links.md:1 [[Pond/Leaf]] -> sources/notebook/archive/Pond/Leaf.md";
    assert!(there.contains(&link), "{report}");
    let left_out = section(&report, "The file is not copied");
    assert!(
        left_out.contains(&"links.md:1 [[.trash/Leaf]] -> .trash"),
        "{report}"
    );
}

#[test]
fn a_heading_goes_before_a_file_name_with_a_number_sign() {
    let desk = Desk::new();
    desk.write("Weir.md", "# The weir\n## Repairs\n");
    desk.write("Weir#Repairs", "Not a note.\n");
    desk.write("C# notes.md", "# Sharp\n");
    desk.write("links.md", "[[Weir#Repairs]] [[C# notes]]\n");
    desk.plan();
    let (report, _) = desk.apply(&[]).unwrap();
    assert!(!report.contains("links.md:1 [["), "{report}");
}

#[test]
fn a_directory_that_could_not_be_listed_is_not_a_note() {
    let desk = Desk::new();
    desk.write("archive/Pond.md", "# A pond\n");
    desk.write("links.md", "[[Pond]] [[Pond.md/Leaf]]\n");
    let mut plan = desk.plan();
    // The planner says so when a listing breaks off, which a test cannot bring about.
    let ignored = json!({"source": "Pond.md", "reason": "unreadable_entry"});
    plan["ignored"].as_array_mut().unwrap().push(ignored);
    fs::write(&desk.plan, plan.to_string()).unwrap();
    let (report, _) = desk.apply(&[]).unwrap();
    assert!(!report.contains("[[Pond]]"), "{report}");
    let left_out = section(&report, "The file is not copied");
    assert!(
        left_out.contains(&"links.md:1 [[Pond.md/Leaf]] -> Pond.md"),
        "{report}"
    );
}

#[test]
fn a_title_with_the_heading_in_it_does_not_hide_a_refused_note() {
    let desk = Desk::new();
    desk.write("Weir.md", "# The weir\n");
    desk.write("links.md", "[[Weir#Repairs]] [[Mine#1]]\n");
    write(&desk.vault.join("notes/a.md"), "# Weir#Repairs\n");
    write(&desk.vault.join("notes/b.md"), "# Mine#1\n");
    desk.plan();
    desk.write("Weir.md", "# Rewritten\n");
    let (report, _) = desk.apply(&["--skip-refused"]).unwrap();
    let left_out = section(&report, "The file is not copied");
    let link = "links.md:1 [[Weir#Repairs]] -> Weir.md";
    assert!(left_out.contains(&link), "{report}");
    assert!(!report.contains("[[Mine#1]]"), "{report}");
}
