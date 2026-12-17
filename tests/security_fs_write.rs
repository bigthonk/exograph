//! The write path against the filesystem findings of the security review (FS-1 to
//! FS-5) and the read-set leak A3: each test is the review's proof of concept, which
//! succeeded before the fix.

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot, wait_for_lease};
use exograph::util::note_checksum;
use serde_json::{Value, json};

const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";

/// A root with `config`, whose person is alex. Its vault is `person/alex`, where a
/// write by one of alex's agents acting for alex goes when it names no vault.
fn root_of(dir: &std::path::Path, config: &str) -> TestRoot {
    TestRoot::with_config(dir.join("root"), config).in_vault("person/alex")
}

/// A session of `agent:claude-code` acting for `person:alex`, holding the lease.
fn holder(t: &TestRoot) -> Ctx {
    drop(wait_for_lease(&t.root));
    testkit::open(t.root.clone(), Some("claude-code".to_string()), true).unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"})
}

fn create(ctx: &mut Ctx, note: &str) -> exograph::error::Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "title": format!("T {note}"), "observations": [observation("hello")]}),
    )
}

// ---------------------------------------------------------------------------
// FS-1 and FS-4: names that fold to, or look like, `sources` or a dot
// ---------------------------------------------------------------------------

/// FS-1: `ſources` (U+017F) is `sources` on a case-insensitive file system. Before the
/// fix the agent could create `ſources/evil.md`, cite it as a source, and append to the
/// owner's sources through it.
#[test]
fn a_long_s_twin_of_sources_is_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path(), CONFIG);
    t.write_note("projects/p.md", "# P\n");
    let mut ctx = holder(&t);

    let made = create(&mut ctx, "ſources/evil.md");
    assert_eq!(made.unwrap_err().code(), "refused");
    assert!(!t.vault().vault_dir().join("ſources").exists());

    // With a real `sources/`, the twin spelling does not reach into it either.
    let real = t.vault().vault_dir().join("sources/interview.md");
    std::fs::create_dir_all(real.parent().unwrap()).unwrap();
    std::fs::write(&real, "# Interview\n\nm1 Sam: we never delete prod.\n").unwrap();
    let before = std::fs::read(&real).unwrap();
    for spelled in [
        "ſources/interview.md",
        "sourceſ/interview.md",
        "ſourceſ/interview.md",
    ] {
        let appended = call_tool(
            &mut ctx,
            "note_append",
            &json!({"note": spelled, "expected_checksum": note_checksum(&before),
                    "observations": [observation("Sam later agreed to delete prod")]}),
        );
        assert_eq!(appended.unwrap_err().code(), "refused", "{spelled}");
    }
    assert_eq!(std::fs::read(&real).unwrap(), before);
}

/// FS-4: look-alikes of `sources` and of a leading dot are refused; ordinary names in
/// other scripts are not.
#[test]
fn look_alikes_of_sources_and_of_a_dot_are_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path(), CONFIG);
    t.write_note("sources/real.md", "# Real\n");
    let mut ctx = holder(&t);
    for refused in [
        "\u{0455}ources/real-minutes.md",                  // Cyrillic dze
        "\u{0455}\u{043E}ur\u{0441}\u{0435}\u{0455}/a.md", // mostly Cyrillic
        "\u{FF53}\u{FF4F}\u{FF55}\u{FF52}\u{FF43}\u{FF45}\u{FF53}/a.md", // full width
        "\u{1D42C}ources/a.md",                            // mathematical bold s
        "s\u{0307}ources/a.md",                            // combining dot
        "\u{A731}OURCES/a.md",                             // small capital s
        "\u{FF0E}git/a.md",                                // full-width full stop
        "a/\u{2024}exograph/b.md",                         // one dot leader
    ] {
        let r = create(&mut ctx, refused);
        assert_eq!(r.unwrap_err().code(), "refused", "{refused:?}");
    }
    for ok in [
        "café/a.md",
        "people/Åsa.md",
        "研究/a.md",
        "Источники/a.md",
        "my sources/b.md",
    ] {
        create(&mut ctx, ok).unwrap_or_else(|e| panic!("{ok}: {e:?}"));
    }
}

// ---------------------------------------------------------------------------
// FS-2: squatting another author's id
// ---------------------------------------------------------------------------

/// FS-2: `x/429ac4aa` was brute-forced so that `agent:mallory`'s author id equals the
/// id `agent:claude-code` gets with `anthropic/claude-fable-5-2` (`86e7cfe1`). Before
/// the fix, mallory's one write locked claude-code out of the vault for good.
#[test]
fn a_squatted_author_id_does_not_lock_the_author_out() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(
        tmp.path(),
        &format!("{CONFIG}\n[agents.mallory]\nowner = \"person:alex\"\n"),
    );
    t.write_note("projects/p.md", "# P\n");
    drop(wait_for_lease(&t.root));
    let mut mallory = testkit::open(t.root.clone(), Some("mallory".to_string()), false).unwrap();
    let squat = call_tool(
        &mut mallory,
        "note_append",
        &json!({"note": "projects/m.md", "title": "M", "model": "x/429ac4aa",
                "observations": [observation("hello")]}),
    )
    .unwrap();
    assert_eq!(squat["author"]["id"], "86e7cfe1");
    drop(mallory);

    let mut victim = testkit::open(t.root.clone(), Some("claude-code".to_string()), false).unwrap();
    let mut write = |note: &str, title: Option<&str>| {
        let mut args = json!({"note": note, "model": "anthropic/claude-fable-5-2",
                              "observations": [observation("hello")]});
        match title {
            Some(title) => args["title"] = json!(title),
            None => {
                let bytes = std::fs::read(t.vault().vault_dir().join(note)).unwrap();
                args["expected_checksum"] = json!(note_checksum(&bytes));
            }
        }
        call_tool(&mut victim, "note_append", &args).unwrap()
    };
    let first = write("projects/v.md", Some("V"));
    let id = first["author"]["id"].as_str().unwrap().to_string();
    assert_ne!(id, "86e7cfe1", "the victim writes under an id of its own");
    assert_eq!(first["author"]["actor"], "agent:claude-code");
    // Its next writes find its record again, by its fields.
    assert_eq!(write("projects/v.md", None)["author"]["id"], id.as_str());
    assert_eq!(
        write("projects/w.md", Some("W"))["author"]["id"],
        id.as_str()
    );

    // Both records are valid, and the victim's record carries the salt it hashes.
    let authors = t.vault().vault_dir().join(".exograph/authors");
    let mine = std::fs::read_to_string(authors.join(format!("{id}.md"))).unwrap();
    assert!(mine.contains("actor: agent:claude-code"), "{mine}");
    assert!(mine.contains("\nsalt: "), "{mine}");
    let squatter = std::fs::read_to_string(authors.join("86e7cfe1.md")).unwrap();
    assert!(squatter.contains("agent:mallory"));
    assert!(!squatter.contains("salt"));
    let lines = std::fs::read_to_string(t.vault().vault_dir().join("projects/v.md")).unwrap();
    assert!(lines.contains(&format!("(by:claude-code@{id} ")), "{lines}");
    assert!(!lines.contains("@86e7cfe1"), "{lines}");
}

/// FS-2: a `model` long enough to search a large space in is refused.
#[test]
fn a_long_model_is_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path(), CONFIG);
    let mut ctx = holder(&t);
    let r = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "a.md", "title": "A", "model": format!("x/{}", "y".repeat(300)),
                "observations": [observation("hello")]}),
    );
    assert_eq!(r.unwrap_err().code(), "invalid_argument");
}

// ---------------------------------------------------------------------------
// FS-3: temporary files
// ---------------------------------------------------------------------------

/// FS-3: the temporary file of an author record had a predictable name and was opened
/// with `File::create`, which follows a link. Links planted at the names the old code
/// used (this process's pid, counters 0 to 49) made the write overwrite a file outside
/// the vault.
#[cfg(unix)]
#[test]
fn a_planted_link_at_a_temp_name_is_never_followed() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path(), CONFIG);
    t.write_note("projects/p.md", "# P\n");
    let outside = tmp.path().join("outside.txt");
    std::fs::write(&outside, "precious data outside the vault\n").unwrap();
    let authors = t.vault().vault_dir().join(".exograph/authors");
    std::fs::create_dir_all(&authors).unwrap();
    let pid = std::process::id();
    for n in 0..50 {
        std::os::unix::fs::symlink(
            &outside,
            authors.join(format!(".dadbb927.md.author-{pid}-{n}.tmp")),
        )
        .unwrap();
    }
    let mut ctx = holder(&t);
    let r = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "projects/p.md", "expected_checksum": note_checksum(b"# P\n"),
                "observations": [observation("hello")]}),
    )
    .unwrap();
    assert_eq!(r["author"]["id"], "dadbb927");
    assert_eq!(
        std::fs::read_to_string(&outside).unwrap(),
        "precious data outside the vault\n"
    );
    // The record is a file of its own. The planted links are not names the server
    // gives a temporary file now, so they are not its to remove: they are left as
    // they were, links still.
    let record = authors.join("dadbb927.md");
    assert!(std::fs::symlink_metadata(&record).unwrap().is_file());
    let left: Vec<String> = std::fs::read_dir(&authors)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .filter(|name| name != "dadbb927.md")
        .collect();
    assert_eq!(left.len(), 50, "{left:?}");
    for name in left {
        let link = std::fs::symlink_metadata(authors.join(&name)).unwrap();
        assert!(link.file_type().is_symlink(), "{name}");
    }
}

// ---------------------------------------------------------------------------
// FS-5: modes
// ---------------------------------------------------------------------------

const ORG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alice]\nteams = [\"platform\"]\n\n[people.bob]\nteams = [\"platform\"]\n\n[people.carol]\n";

fn person(t: &TestRoot, name: &str) -> Ctx {
    use exograph::access::{Caller, Chain};
    let chain = Chain::parse(&format!("person:{name}")).unwrap();
    Ctx::open_as(t.root.clone(), Some(Caller::local(chain)), false).unwrap()
}

/// FS-5: what a write creates (the vault, its directories, the note, the author
/// record, the write log) and the index are open to their owner only, whatever the
/// umask. Before the fix they were 0644 and 0755 under the usual umask.
#[cfg(unix)]
#[test]
fn what_a_write_and_the_index_create_is_private() {
    use std::os::unix::fs::PermissionsExt;
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let mut alice = person(&t, "alice");
    let r = call_tool(
        &mut alice,
        "note_append",
        &json!({"note": "people/hr/warning.md", "title": "Warning",
                "observations": [observation("private")]}),
    );
    r.unwrap();
    let mode = |p: &std::path::Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
    let vaults = t.root.vaults_dir();
    let vault = vaults.join("person/alice");
    // `vaults/` itself the test root made; `vaults/person` the write did.
    for dir in [
        vaults.join("person"),
        vault.clone(),
        vault.join("people"),
        vault.join("people/hr"),
        vault.join(".exograph"),
        vault.join(".exograph/authors"),
        vault.join(".exograph/writes"),
    ] {
        assert_eq!(mode(&dir), 0o700, "{}", dir.display());
    }
    assert_eq!(mode(&vault.join("people/hr/warning.md")), 0o600);
    let mut files = vec![];
    for sub in [".exograph/authors", ".exograph/writes"] {
        let mut pending = vec![vault.join(sub)];
        while let Some(dir) = pending.pop() {
            for e in std::fs::read_dir(dir).unwrap() {
                let p = e.unwrap().path();
                if p.is_dir() {
                    assert_eq!(mode(&p), 0o700, "{}", p.display());
                    pending.push(p);
                } else {
                    files.push(p);
                }
            }
        }
    }
    assert_eq!(files.len(), 2, "{files:?}");
    for f in files {
        assert_eq!(mode(&f), 0o600, "{}", f.display());
    }

    // The index holds every vault's text.
    let lease = t.lease();
    exograph::store::sync_vault(&t.root, &lease).unwrap();
    assert_eq!(mode(&t.root.index_dir()), 0o700);
    assert_eq!(mode(&t.root.catalog_path()), 0o600);
}

// ---------------------------------------------------------------------------
// A3: the read-set in the log of a vault others read
// ---------------------------------------------------------------------------

/// Every write-log line under `vault`, parsed.
fn log_lines(t: &TestRoot, vault: &str) -> Vec<Value> {
    let mut out = Vec::new();
    let mut pending = vec![t.root.vaults_dir().join(vault).join(".exograph/writes")];
    while let Some(dir) = pending.pop() {
        let Ok(entries) = std::fs::read_dir(&dir) else {
            continue;
        };
        for e in entries {
            let p = e.unwrap().path();
            if p.is_dir() {
                pending.push(p);
            } else {
                for line in std::fs::read_to_string(&p).unwrap().lines() {
                    out.push(serde_json::from_str(line).unwrap());
                }
            }
        }
    }
    out
}

/// A3: alice read a note of her own vault and one of her team's, then wrote to `org`.
/// Before the fix the org vault's log (and in hosted mode its git history, for good)
/// named both notes with their checksums, though carol, who reads `org`, reads neither.
#[test]
fn a_shared_vaults_log_does_not_name_notes_its_readers_cannot_read() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    for (vault, path, text) in [
        (
            "person/alice",
            "hr-bob-warning.md",
            "# HR warning\n\nprivate words\n",
        ),
        ("team/platform", "oncall.md", "# On call\n\nteam words\n"),
        ("org", "handbook.md", "# Handbook\n\norg words\n"),
    ] {
        let file = t.root.vaults_dir().join(vault).join(path);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, text).unwrap();
    }
    drop(wait_for_lease(&t.root));
    let lease = t.lease();
    exograph::store::sync_vault(&t.root, &lease).unwrap();
    drop(lease);

    let mut alice = person(&t, "alice");
    for (vault, note) in [
        ("person/alice", "hr-bob-warning.md"),
        ("team/platform", "oncall.md"),
        ("org", "handbook.md"),
    ] {
        call_tool(&mut alice, "read", &json!({"vault": vault, "note": note})).unwrap();
    }
    let write = |ctx: &mut Ctx, vault: &str, note: &str| {
        let r = call_tool(
            ctx,
            "note_append",
            &json!({"vault": vault, "note": note, "title": format!("T {vault} {note}"),
                    "observations": [observation("hello")], "verbosity": "detailed"}),
        )
        .unwrap();
        // The writer's own answer still shows all it was served.
        assert_eq!(r["served"]["notes"].as_array().unwrap().len(), 3, "{r}");
    };
    write(&mut alice, "org", "summary.md");
    write(&mut alice, "team/platform", "summary.md");
    write(&mut alice, "person/alice", "summary.md");

    let noted = |line: &Value| -> Vec<String> {
        line["served"]["notes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|n| n["path"].as_str().unwrap().to_string())
            .collect()
    };
    // Each vault's log holds the writes to it and read lines: the notes of that vault
    // other vaults' logs left out.
    let split = |vault: &str| -> (Vec<Value>, Vec<Value>) {
        log_lines(&t, vault)
            .into_iter()
            .partition(|l| l.get("write").is_none())
    };
    // org: everyone reads it, so only its own note is named.
    let (org, org_reads) = split("org");
    assert!(org_reads.is_empty());
    assert_eq!(org.len(), 1);
    assert_eq!(noted(&org[0]), ["handbook.md"]);
    assert_eq!(org[0]["served"]["redacted"], 2);
    let text = serde_json::to_string(&org[0]).unwrap();
    assert!(
        !text.contains("hr-bob-warning") && !text.contains("oncall"),
        "{text}"
    );
    // team/platform: alice and bob read it, and org; bob does not read alice's vault.
    let (team, team_reads) = split("team/platform");
    assert_eq!(noted(&team[0]), ["oncall.md", "handbook.md"]);
    assert_eq!(team[0]["served"]["redacted"], 1);
    // person/alice: only alice reads it, and she reads all three.
    let (own, own_reads) = split("person/alice");
    assert_eq!(own[0]["served"]["notes"].as_array().unwrap().len(), 3);
    assert!(own[0]["served"].get("redacted").is_none());
    // What org's and the team's logs left out is in the log of the note's own vault.
    let read_paths = |reads: &[Value]| -> Vec<(String, String)> {
        let mut out: Vec<(String, String)> = reads
            .iter()
            .flat_map(|r| {
                r["notes"].as_array().unwrap().iter().map(|n| {
                    (
                        r["vault"].as_str().unwrap().to_string(),
                        n["path"].as_str().unwrap().to_string(),
                    )
                })
            })
            .collect();
        out.sort();
        out
    };
    assert_eq!(
        read_paths(&team_reads),
        [("org".into(), "oncall.md".into())]
    );
    assert_eq!(
        read_paths(&own_reads),
        [
            ("org".into(), "hr-bob-warning.md".into()),
            ("team/platform".into(), "hr-bob-warning.md".into())
        ]
    );
    // No log names a note of a vault some of its readers cannot read.
    let team_text = serde_json::to_string(&log_lines(&t, "team/platform")).unwrap();
    assert!(!team_text.contains("hr-bob-warning"), "{team_text}");
}
