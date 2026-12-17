//! Audit P1, check 1.7 run B (tag 07b): limits on file content, on commit b0ae803.
//!
//! The question: do notes, write logs and repository files that are huge, malformed
//! or built to be expensive stay within limits the server enforces itself, and does one
//! bad note leave a vault-wide search working? Each case goes in through the files of a
//! root (a vault or a repository), then through `sync` and the tools: the built binary
//! as a child process where time or memory is measured, or `exograph::mcp::call_tool`.
//!
//! Ordinary tests are hostile cases the server handles correctly; they are the evidence
//! for what passes. A test marked `#[ignore = "audit P1 finding P1-07b-n: ..."]`
//! asserts the CORRECT behaviour and FAILS on b0ae803: it is the reproducer of that
//! finding. Memory is the largest resident set size `ps -o rss=` reports for the child
//! while it runs, sampled every 20 ms.
//!
//! Run:
//!   cargo test --locked --test audit_p1_07b                 (the passing cases)
//!   cargo test --locked --test audit_p1_07b -- --ignored    (the findings, which fail)

use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, CONFIG_HEAD, TestRoot};
use exograph::store::{Catalog, Lease, Root, SyncOptions, SyncReport, sync_all};
use serde_json::{Value, json};

const MIB: u64 = 1024 * 1024;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// A root at `<dir>/root` with the test config plus `extra`, and the vaults `org` and
/// `person/alex` as plain directories. Returns the root's directory.
fn make_root(dir: &Path, extra: &str) -> PathBuf {
    let root = dir.join("root");
    std::fs::create_dir_all(root.join("vaults/org")).unwrap();
    std::fs::create_dir_all(root.join("vaults/person/alex")).unwrap();
    std::fs::write(root.join("exograph.toml"), format!("{CONFIG_HEAD}{extra}")).unwrap();
    root
}

fn write(path: &Path, content: impl AsRef<[u8]>) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, content).unwrap();
}

/// A note of one observation line that holds `word`.
fn note(title: &str, word: &str) -> String {
    format!("# {title}\n\n## Observations\n- [fact] the {word} line (2026-01-01)\n")
}

/// A sparse file of `len` bytes: `head`, then zero bytes. It costs no disk space.
fn sparse(path: &Path, head: &[u8], len: u64) {
    write(path, head);
    std::fs::OpenOptions::new()
        .write(true)
        .open(path)
        .unwrap()
        .set_len(len)
        .unwrap();
}

fn exograph(args: &[&str], root: &Path) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_exograph"));
    cmd.args(args).arg("--root").arg(root);
    cmd
}

fn shown(out: &Output) -> String {
    format!(
        "status {:?}\nstdout {}\nstderr {}",
        out.status.code(),
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

/// Runs `cmd` to the end. Returns its output, the time it took, and the largest
/// resident set size `ps` saw while it ran, in KiB.
fn measured(mut cmd: Command) -> (Output, Duration, u64) {
    let start = Instant::now();
    let mut child = cmd
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut out = child.stdout.take().unwrap();
    let mut err = child.stderr.take().unwrap();
    let out = std::thread::spawn(move || {
        let mut buf = Vec::new();
        out.read_to_end(&mut buf).unwrap();
        buf
    });
    let err = std::thread::spawn(move || {
        let mut buf = Vec::new();
        err.read_to_end(&mut buf).unwrap();
        buf
    });
    let pid = child.id().to_string();
    let mut peak = 0;
    let status = loop {
        if let Some(status) = child.try_wait().unwrap() {
            break status;
        }
        if let Ok(ps) = Command::new("ps").args(["-o", "rss=", "-p", &pid]).output()
            && let Ok(kib) = String::from_utf8_lossy(&ps.stdout).trim().parse::<u64>()
        {
            peak = peak.max(kib);
        }
        std::thread::sleep(Duration::from_millis(20));
    };
    let elapsed = start.elapsed();
    let output = Output {
        status,
        stdout: out.join().unwrap(),
        stderr: err.join().unwrap(),
    };
    (output, elapsed, peak)
}

/// `exograph sync` in a child process; it must succeed.
fn sync_measured(root: &Path) -> (Duration, u64) {
    let (out, elapsed, peak) = measured(exograph(&["sync"], root));
    assert!(out.status.success(), "{}", shown(&out));
    (elapsed, peak)
}

/// The same sync in this process, with the lease.
fn sync_here(root: &Path) -> SyncReport {
    let root = Root::open(root).unwrap();
    let lease = Lease::try_acquire(&root)
        .unwrap()
        .expect("the lease is free");
    sync_all(
        &root,
        &lease,
        &SyncOptions {
            fetch: true,
            repo: None,
        },
    )
    .unwrap()
}

/// A session of `person:alex`, without the lease.
fn session(root: &Path) -> Ctx {
    testkit::open(Root::open(root).unwrap(), Some("alex".to_string()), false).unwrap()
}

/// The vault paths of the note hits of a literal search for `text`.
fn note_hits(ctx: &mut Ctx, text: &str) -> Vec<String> {
    let answer = call_tool(
        ctx,
        "search",
        &json!({"query": text, "mode": "literal", "scope": ["notes"], "limit": 50}),
    )
    .unwrap();
    hit_names(&answer, "note")
}

/// The paths of the code hits of a literal search for `text`.
fn code_hits(ctx: &mut Ctx, text: &str) -> Vec<String> {
    let answer = call_tool(
        ctx,
        "search",
        &json!({"query": text, "mode": "literal", "scope": ["code"], "limit": 50}),
    )
    .unwrap();
    hit_names(&answer, "path")
}

fn hit_names(answer: &Value, key: &str) -> Vec<String> {
    let mut names: Vec<String> = answer["hits"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|h| {
            let loc = &h["loc"];
            let name = loc[key].as_str()?;
            Some(match loc["vault"].as_str() {
                Some(vault) => format!("{vault}/{name}"),
                None => name.to_string(),
            })
        })
        .collect();
    names.sort();
    names.dedup();
    names
}

/// A root that tracks `HEAD` of `repo` under the id `example.test/up`.
fn repo_root(dir: &Path, repo: &TestRepo, extra: &str) -> PathBuf {
    make_root(
        dir,
        &format!(
            "{extra}\n[[repo]]\nurl = {:?}\nid = \"example.test/up\"\nrefs = [\"HEAD\"]\n",
            repo.url()
        ),
    )
}

/// Bytes that look random: a linear congruential generator, so no crate is needed.
fn noise(len: usize, mut seed: u64) -> Vec<u8> {
    (0..len)
        .map(|_| {
            seed = seed
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            (seed >> 33) as u8
        })
        .collect()
}

/// A note of `n` wiki-links, all on one observation line or one per line.
fn links_note(n: usize, one_line: bool) -> String {
    let links = if one_line {
        "[[t]] ".repeat(n)
    } else {
        "[[t]]\n".repeat(n)
    };
    format!("# L\n\n## Observations\n- [fact] okapi {links} (2026-01-01)\n")
}

// ---------------------------------------------------------------------------
// P1-07b-1: wiki-links on one line cost the square of their number
// ---------------------------------------------------------------------------

const LINKS: usize = 100_000;

/// P1-07b-1, through `exograph sync`. One note of 100,000 wiki-links (600 KB, far under
/// the 8 MiB note limit) takes many times longer to index when the links share one
/// line than when each has its own: `parse_line` (src/vault/parse.rs:304-307) checks
/// every link against every span found before it on the line. The vault pass rebuilds
/// every vault at once, so no vault's changes are indexed until it ends. With the
/// release binary, 320,000 links on one line took 31.9 s of CPU and on separate lines
/// 0.65 s; a note at the 8 MiB limit did not finish in 30 minutes (see the reproducer
/// script docs/audits/reproducers/2026-12-p1/07b-1.sh).
#[test]
#[ignore = "audit P1 evidence, slow: fixed by vault: a note line of many wiki-links or anchors costs about its length to read"]
fn links_on_one_line_cost_no_more_than_links_on_many_lines() {
    let mut took = Vec::new();
    for one_line in [false, true] {
        let tmp = tempfile::tempdir().unwrap();
        let root = make_root(tmp.path(), "");
        write(
            &root.join("vaults/org/control.md"),
            note("Control", "zebra"),
        );
        write(
            &root.join("vaults/person/alex/links.md"),
            links_note(LINKS, one_line),
        );
        let (elapsed, peak) = sync_measured(&root);
        eprintln!("one line: {one_line}; sync took {elapsed:?}, peak {peak} KiB");
        took.push(elapsed);
    }
    let (many, one) = (took[0], took[1]);
    assert!(
        one < many * 4 + Duration::from_secs(5),
        "{LINKS} links: on separate lines the vault pass took {many:?}, on one line {one:?}"
    );
}

/// P1-07b-1, through `note_append`. In the process that holds the indexer lease, every
/// write runs one vault pass before it answers (`append_and_index`, src/vault/mod.rs:758).
/// A note of many links on one line in sam's vault, which alex cannot read, holds up
/// the write of alex's agent to alex's own vault for as long as that pass takes.
#[test]
#[ignore = "audit P1 evidence, slow: fixed by vault: a note line of many wiki-links or anchors costs about its length to read"]
fn a_write_does_not_wait_for_a_note_of_many_links_in_another_vault() {
    let mut took = Vec::new();
    for one_line in [false, true] {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            &format!("{CONFIG_HEAD}\n[people.sam]\n"),
        )
        .in_vault("person/alex");
        let sam = t.root.dir().join("vaults/person/sam/links.md");
        write(&sam, links_note(LINKS, one_line));
        let mut ctx = testkit::open(t.root.clone(), Some("test-agent".to_string()), true).unwrap();
        assert!(ctx.lease().is_some(), "the session holds the lease");
        let start = Instant::now();
        let written = call_tool(
            &mut ctx,
            "note_append",
            &json!({"note": "w.md", "title": "W", "observations": [
                {"category": "fact", "text": "hello", "provenance": "stated", "unsourced": "agent"}]}),
        );
        let elapsed = start.elapsed();
        assert!(written.is_ok(), "{written:?}");
        eprintln!("one line: {one_line}; note_append took {elapsed:?}");
        took.push(elapsed);
    }
    let (many, one) = (took[0], took[1]);
    assert!(
        one < many * 4 + Duration::from_secs(5),
        "a write beside {LINKS} links in sam's vault: separate lines {many:?}, one line {one:?}"
    );
}

// ---------------------------------------------------------------------------
// P1-07b-2: a note search keeps every matching line before it pages
// ---------------------------------------------------------------------------

/// P1-07b-2. A literal search of the notes builds a hit for every matching line of
/// every note in reach, and only then ranks and cuts the list to `limit`
/// (`search_found`, src/vault/query.rs:926-1222). Memory follows the number of
/// matching lines with no cap. Here 600 ordinary notes (about 7 MB) whose every line
/// holds the word: with the release binary, 500 such notes took 232 MB, 1,000 took
/// 452 MB and 2,000 (23 MB of notes) took 858 MB for an answer of 4.8 KB; `limit: 1`
/// changed nothing. Any caller who can search can send the query.
#[test]
fn a_note_search_does_not_hold_every_matching_line() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let mut bytes = 0u64;
    for i in 0..600 {
        let lines: String = (0..100)
            .map(|j| {
                format!("- [fact] the service {i} answers request {j} within the agreed time (unsourced - owner fiat, review) (2026-01-01)\n")
            })
            .collect();
        let text = format!("# Service {i}\n\n## Observations\n{lines}");
        bytes += text.len() as u64;
        write(
            &root.join(format!("vaults/org/p{:02}/n{i:04}.md", i / 100)),
            text,
        );
    }
    sync_measured(&root);
    let (out, elapsed, peak) = measured(exograph(
        &[
            "call",
            "--as",
            "person:alex",
            "search",
            r#"{"query":"service","mode":"literal","limit":1}"#,
        ],
        &root,
    ));
    assert!(out.status.success(), "{}", shown(&out));
    let answer: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(answer["hits"].as_array().unwrap().len(), 1);
    eprintln!(
        "{bytes} bytes of notes; search took {elapsed:?}, peak {peak} KiB, answer {} bytes",
        out.stdout.len()
    );
    let budget = (4 * bytes + 64 * MIB) / 1024;
    assert!(
        peak < budget,
        "a search for one hit over {bytes} bytes of notes peaked at {peak} KiB (budget {budget} KiB)"
    );
}

// ---------------------------------------------------------------------------
// P1-07b-3: a write-log line is read whole, however long
// ---------------------------------------------------------------------------

/// P1-07b-3, which confirms P0 hypothesis H-02a-4. `read_log` (src/vault/writelog.rs:
/// 389-395) reads each line of every `.exograph/writes/<month>/*.jsonl` file into
/// memory with `read_until`, with no limit, on every vault pass. Notes are refused past
/// 8 MiB and author records past 64 KiB; nothing limits the log. Three sparse log files
/// of 256 MiB of zero bytes each, with no newline: the pass reads each one whole. With
/// the release binary one such file of 1 GiB took sync to 1,544 MB.
#[test]
fn a_write_log_line_is_not_read_whole_whatever_its_length() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(
        &root.join("vaults/org/control.md"),
        note("Control", "zebra"),
    );
    let month = root.join("vaults/person/alex/.exograph/writes/2026-12");
    for session in ["000000000000", "000000000001", "000000000002"] {
        sparse(&month.join(format!("{session}.jsonl")), b"", 256 * MIB);
    }
    let (elapsed, peak) = sync_measured(&root);
    eprintln!("sync took {elapsed:?}, peak {peak} KiB");
    let mut ctx = session(&root);
    assert_eq!(note_hits(&mut ctx, "zebra"), ["org/control.md"]);
    assert!(
        peak < 128 * 1024,
        "three 256 MiB write-log lines took sync to {peak} KiB"
    );
}

// ---------------------------------------------------------------------------
// P1-07b-4: a note over the size limit vanishes without a word
// ---------------------------------------------------------------------------

/// P1-07b-4. A note larger than 8 MiB (`MAX_NOTE_BYTES`, src/vault/index.rs:23) is left
/// out of the index, and that is counted in the catalog (`index_report`), but no tool
/// reported the count, and `read` of the note answered a bare `not_found`, which
/// contract 3.3 defined as "no such ... note". `note_append` to the same note says it
/// exists and is too large. The agent was told the note does not exist.
///
/// The owner decided (2026-12-14) to keep `not_found` for such a note and to make
/// contract 3.3 say so plainly. The test asserted the opposite answer code, so it is
/// rewritten to the decision: `read` answers `not_found` with a message that says the
/// note is over the size limit, and `status` counts it under `vault.skipped.oversize`.
///
/// Named `read_of_a_note_over_the_size_limit_is_not_not_found` in the audit, and in the
/// findings index of docs/audits/2026-12-p1-findings.md; renamed for what it checks now.
#[test]
fn read_of_a_note_over_the_size_limit_says_it_is_not_found_and_status_counts_it() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    sparse(
        &root.join("vaults/person/alex/big.md"),
        b"# Big\n\n## Observations\n- [fact] the okapi line (2026-01-01)\n",
        8 * MIB + 1,
    );
    sync_here(&root);
    let opened = Root::open(&root).unwrap();
    let catalog = Catalog::open_ro(&opened).unwrap();
    assert_eq!(
        exograph::vault::index_report(&catalog.conn)
            .unwrap()
            .skipped_files,
        1,
        "the index counts the note it left out"
    );
    let mut ctx = testkit::open(opened, Some("test-agent".to_string()), false).unwrap();
    let appended = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "big.md", "observations": [
            {"category": "fact", "text": "more", "provenance": "stated", "unsourced": "agent"}]}),
    );
    let appended = appended.unwrap_err();
    assert_ne!(appended.code(), "not_found", "{appended}");
    let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
    assert_eq!(
        status["vault"]["skipped"]["oversize"],
        json!(1),
        "status counts the note it left out: {status}"
    );
    let read = call_tool(&mut ctx, "read", &json!({"note": "big.md"}));
    let read = read.expect_err("a note over the limit is not served");
    assert_eq!(read.code(), "not_found", "{read}");
    assert!(
        read.to_string().contains("larger than 8 MiB"),
        "read must say the note is over the limit, not that it does not exist: {read}; note_append said: {appended}"
    );
}

// ---------------------------------------------------------------------------
// Evidence: malformed and oversize notes do not fail a vault-wide search
// ---------------------------------------------------------------------------

/// The key clause of the check: notes that are binary, hold NUL bytes or invalid UTF-8,
/// carry bare carriage returns, or open frontmatter that never closes are each indexed
/// as text, and the other vault's note is still found. A note of 4 GiB (sparse) and
/// one just over 8 MiB are left out, by size, without being read.
#[test]
fn odd_notes_do_not_fail_a_vault_wide_search() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(
        &root.join("vaults/org/control.md"),
        note("Control", "zebra"),
    );
    let alex = root.join("vaults/person/alex");
    let mut nul = note("Nul", "nulword").into_bytes();
    nul.extend(vec![0u8; 100_000]);
    write(&alex.join("nul.md"), nul);
    let mut bad =
        b"# Bad\n\n## Observations\n- [fact] the \xff\xfe utfword line (2026-01-01)\n".to_vec();
    bad.extend(vec![0xc3u8; 100_000]);
    write(&alex.join("bad.md"), bad);
    // Search answers observation lines and titles, so the word is on an observation
    // line; the noise after it is the rest of the note.
    let mut binary = note("Binary", "binword").into_bytes();
    binary.extend(noise(100_000, 7));
    write(&alex.join("binary.md"), binary);
    write(
        &alex.join("cr.md"),
        format!("# Cr\r\n{}\n{}", "\r".repeat(100_000), note("Cr", "crword")),
    );
    write(
        &alex.join("open.md"),
        format!(
            "---\n{}{}",
            "k: v\n".repeat(20_000),
            note("Open", "openword")
        ),
    );
    sparse(&alex.join("huge.md"), b"# Huge hugeword\n", 4096 * MIB);
    sparse(&alex.join("over.md"), b"# Over overword\n", 8 * MIB + 1);

    let report = sync_here(&root);
    assert!(report.ok(), "{report:?}");
    let mut ctx = session(&root);
    assert_eq!(note_hits(&mut ctx, "zebra"), ["org/control.md"]);
    for (word, path) in [
        ("nulword", "person/alex/nul.md"),
        ("utfword", "person/alex/bad.md"),
        ("binword", "person/alex/binary.md"),
        ("crword", "person/alex/cr.md"),
        ("openword", "person/alex/open.md"),
    ] {
        assert_eq!(note_hits(&mut ctx, word), [path], "{word}");
    }
    assert!(note_hits(&mut ctx, "hugeword").is_empty());
    assert!(note_hits(&mut ctx, "overword").is_empty());
}

/// Frontmatter and line shapes built to be expensive: keys nested 2,000 deep by
/// indentation, an unclosed flow list of 100,000 brackets, a quoted value that never
/// closes, 50,000 unclosed `[[`, and 20,000 headings. Each note is indexed and found.
#[test]
fn deep_and_unclosed_note_structures_are_indexed() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let alex = root.join("vaults/person/alex");
    let deep: String = (0..2_000)
        .map(|d| format!("{}k:\n", " ".repeat(d)))
        .collect();
    write(
        &alex.join("deep.md"),
        format!("---\n{deep}---\n{}", note("Deep", "deepword")),
    );
    write(
        &alex.join("flow.md"),
        format!(
            "---\nk: {}\n---\n{}",
            "[".repeat(100_000),
            note("Flow", "flowword")
        ),
    );
    write(
        &alex.join("quote.md"),
        format!(
            "---\ntitle: \"{}\n---\n{}",
            "a\\\"".repeat(30_000),
            note("Quote", "quoteword")
        ),
    );
    write(
        &alex.join("unclosed.md"),
        format!(
            "# U\n\n## Observations\n- [fact] unclosedword {} (2026-01-01)\n",
            "[[".repeat(50_000)
        ),
    );
    let headings: String = (0..20_000).map(|i| format!("## h{i}\n")).collect();
    write(
        &alex.join("headings.md"),
        format!("{headings}{}", note("Headings", "headingword")),
    );

    let report = sync_here(&root);
    assert!(report.ok(), "{report:?}");
    let mut ctx = session(&root);
    for (word, path) in [
        ("deepword", "person/alex/deep.md"),
        ("flowword", "person/alex/flow.md"),
        ("quoteword", "person/alex/quote.md"),
        ("unclosedword", "person/alex/unclosed.md"),
        ("headingword", "person/alex/headings.md"),
    ] {
        assert_eq!(note_hits(&mut ctx, word), [path], "{word}");
    }
}

/// A write log of damaged lines (not JSON, not UTF-8, a cut-short entry) is counted and
/// skipped; the vault pass goes on and the notes are found.
#[test]
fn damaged_write_log_lines_are_skipped() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(
        &root.join("vaults/org/control.md"),
        note("Control", "zebra"),
    );
    write(
        &root.join("vaults/person/alex/n.md"),
        note("N", "okapiword"),
    );
    let mut log = b"not json\n\xff\xfe\n{\"v\":1,\"id\":\n".to_vec();
    log.extend(noise(10_000, 3));
    write(
        &root.join("vaults/person/alex/.exograph/writes/2026-12/000000000000.jsonl"),
        log,
    );
    let report = sync_here(&root);
    assert!(report.ok(), "{report:?}");
    let mut ctx = session(&root);
    assert_eq!(note_hits(&mut ctx, "zebra"), ["org/control.md"]);
    assert_eq!(note_hits(&mut ctx, "okapiword"), ["person/alex/n.md"]);
}

/// `note_append` refuses a write that would take a note past 8 MiB, and leaves the
/// note as it was: the limit holds on the write side too.
#[test]
fn a_write_that_would_pass_the_note_limit_is_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD).in_vault("person/alex");
    let path = t.vault().vault_dir().join("near.md");
    let mut text = b"# Near\n\n## Observations\n".to_vec();
    text.resize((8 * MIB - 100) as usize, b'x');
    text.push(b'\n');
    write(&path, &text);
    let before = std::fs::read(&path).unwrap();
    let mut ctx = testkit::open(t.root.clone(), Some("test-agent".to_string()), false).unwrap();
    let appended = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "near.md", "expected_checksum": exograph::util::note_checksum(&before),
                "observations": [{"category": "fact", "text": "y".repeat(1_000),
                                  "provenance": "stated", "unsourced": "agent"}]}),
    );
    assert!(appended.is_err(), "{appended:?}");
    assert_eq!(std::fs::read(&path).unwrap(), before);
}

// ---------------------------------------------------------------------------
// Evidence: repository content
// ---------------------------------------------------------------------------

/// A file over `[index] max_text_bytes`, a binary file and a file that is not UTF-8 are
/// each counted under `skipped`, and the rest of the repository is searchable.
#[test]
fn oversize_binary_and_non_utf8_files_are_counted_and_the_rest_indexed() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("small.py", "def kudu_small():\n    return 1\n");
    repo.write("big.txt", format!("okapibig\n{}", "b".repeat(5_000)));
    let mut bin = noise(500, 11);
    bin.extend(b"\0okapibin");
    repo.write("blob.bin", bin);
    repo.write("bad.py", b"def okapibad():\n    return '\xff\xfe'\n");
    repo.commit("odd files");
    let root = repo_root(tmp.path(), &repo, "\n[index]\nmax_text_bytes = 1000\n");
    let report = sync_here(&root);
    assert!(report.ok(), "{report:?}");
    let synced = &report.repos[0];
    assert_eq!(
        (
            synced.skipped_oversize,
            synced.skipped_binary,
            synced.skipped_not_utf8
        ),
        (1, 1, 1),
        "{synced:?}"
    );
    let mut ctx = session(&root);
    assert_eq!(code_hits(&mut ctx, "kudu_small"), ["small.py"]);
    assert!(code_hits(&mut ctx, "okapibig").is_empty());
}

/// Trees built with git plumbing, which a working tree could not hold: a file 300
/// directories deep, and a file whose path is about 16 KiB (64 names of 250 bytes).
/// Both are indexed and found. With the release binary a file 4,000 directories deep
/// took 0.26 s of CPU to index.
#[test]
#[ignore = "audit P1 evidence, slow: a repository tree 300 directories deep and a 16 KiB path"]
fn deep_directories_and_long_paths_in_a_repository_are_indexed() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("control.py", "def kudu_control():\n    return 1\n");
    repo.commit("control");
    let blob = |text: &str| {
        repo.git_stdin(&["hash-object", "-w", "--stdin"], text.as_bytes())
            .trim()
            .to_string()
    };
    let tree = |entries: &str| {
        repo.git_stdin(&["mktree"], entries.as_bytes())
            .trim()
            .to_string()
    };
    let mut deep = tree(&format!(
        "100644 blob {}\tdeep.py\n",
        blob("def okapi_deep():\n    return 1\n")
    ));
    for _ in 0..300 {
        deep = tree(&format!("040000 tree {deep}\td\n"));
    }
    let mut long = tree(&format!(
        "100644 blob {}\t{}.py\n",
        blob("def okapi_long():\n    return 1\n"),
        "x".repeat(240)
    ));
    for i in 0..64 {
        long = tree(&format!("040000 tree {long}\t{i:03}{}\n", "y".repeat(247)));
    }
    let head_tree = repo.git(&["rev-parse", "HEAD^{tree}"]).trim().to_string();
    let listing = repo.git(&["ls-tree", &head_tree]);
    let top = tree(&format!(
        "{listing}040000 tree {deep}\tdeep\n040000 tree {long}\tlong\n"
    ));
    let head = repo.git(&["rev-parse", "HEAD"]).trim().to_string();
    let commit = repo.git_stdin(
        &["commit-tree", &top, "-p", &head, "-m", "deep and long"],
        b"",
    );
    repo.git(&["update-ref", "refs/heads/main", commit.trim()]);

    let root = repo_root(tmp.path(), &repo, "");
    let report = sync_here(&root);
    assert!(report.ok(), "{report:?}");
    let mut ctx = session(&root);
    assert_eq!(code_hits(&mut ctx, "kudu_control"), ["control.py"]);
    let deep_hits = code_hits(&mut ctx, "okapi_deep");
    assert_eq!(deep_hits.len(), 1, "{deep_hits:?}");
    assert_eq!(deep_hits[0].matches("d/").count(), 300);
    let long_hits = code_hits(&mut ctx, "okapi_long");
    assert_eq!(long_hits.len(), 1, "{long_hits:?}");
    assert!(long_hits[0].len() > 16_000, "{}", long_hits[0].len());
}

/// Source built against the parsers: brackets nested past the 5,000 limit, and
/// manifests nested 10,000 deep. The sync succeeds, the nested file keeps its text
/// index, and the other files are found.
#[test]
fn deeply_nested_source_and_manifests_do_not_fail_the_sync() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("control.py", "def kudu_control():\n    return 1\n");
    let mut nested = String::from("int okapi_nested = ");
    for i in 0..6_000 {
        nested.push('(');
        if i % 60 == 59 {
            nested.push('\n');
        }
    }
    nested.push('1');
    for i in 0..6_000 {
        nested.push(')');
        if i % 60 == 59 {
            nested.push('\n');
        }
    }
    nested.push_str(";\n");
    repo.write("nested.cpp", nested);
    repo.write(
        "package.json",
        format!(
            "{{\"name\":\"okapi-pkg\",\"x\":{}1{}}}\n",
            "{\"a\":".repeat(10_000),
            "}".repeat(10_000)
        ),
    );
    repo.write(
        "Cargo.toml",
        format!(
            "[package]\nname = \"okapi\"\nversion = \"0.1.0\"\nx = {}{}\n",
            "[".repeat(10_000),
            "]".repeat(10_000)
        ),
    );
    repo.commit("nested");
    let root = repo_root(tmp.path(), &repo, "");
    let report = sync_here(&root);
    assert!(report.ok(), "{report:?}");
    let mut ctx = session(&root);
    assert_eq!(code_hits(&mut ctx, "kudu_control"), ["control.py"]);
    assert_eq!(code_hits(&mut ctx, "okapi_nested"), ["nested.cpp"]);
    assert_eq!(code_hits(&mut ctx, "okapi-pkg"), ["package.json"]);
}
