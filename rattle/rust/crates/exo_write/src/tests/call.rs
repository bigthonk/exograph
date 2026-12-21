//! `note_append` from the outside (`tests/vault_append.rs`): what lands in the vault.

use std::collections::BTreeMap;

use exo_access::format_rfc3339;
use exo_hash::{line_id, note_checksum};
use exo_vault::{Provenance, parse_note};

use crate::authors::session_author;
use crate::testkit::*;
use crate::types::{
    AppendRequest, AuthorKind, AuthorOrigin, NewObservation, NewSource, NoteRead, ReadSet, Trust,
};

const VAULT: &str = "person/alex";

#[test]
fn the_clock_of_the_tests_is_the_references() {
    assert_eq!(format_rfc3339(NOW), "2026-11-30T22:14:05Z");
    assert_eq!(format_rfc3339(SESSION_STARTED), "2026-11-30T21:00:00Z");
}

#[test]
fn a_new_note_its_author_record_and_its_log_line() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let anchor =
        format!("code://github.com/acme/payments/src/price.rs#PricingClient.price@{COMMIT}");
    let commit = format!("code://github.com/acme/payments@{COMMIT}");
    let mut tools = BTreeMap::new();
    tools.insert("search".to_string(), 7);
    tools.insert("read".to_string(), 4);
    let read_set = ReadSet {
        code: vec![anchor.clone()],
        commits: vec![commit.clone()],
        notes: vec![NoteRead {
            vault: String::new(),
            path: SOURCE.into(),
            checksum: note_checksum(SOURCE_TEXT.as_bytes()),
        }],
        tools,
    };
    let call = AppendRequest {
        note: "projects/pricing.md".into(),
        title: Some("Pricing".into()),
        type_: Some("project".into()),
        model: Some("anthropic/claude-fable-5-2".into()),
        observations: vec![
            NewObservation {
                category: "decision".into(),
                text: format!("Price lookups go through {anchor}"),
                provenance: Provenance::Inferred,
                date: Some("2026-11-28".into()),
                ..observation("")
            },
            NewObservation {
                date: Some("2026-07-27".into()),
                effective_from: Some("2026-06-10".into()),
                effective_to: Some("2026-07-27".into()),
                sources: vec![NewSource {
                    title: "Pricing review 2026-11-28".into(),
                    at: Some("m9".into()),
                }],
                unsourced: None,
                category: "status".into(),
                text: "Quotes were served from the legacy cache".into(),
                provenance: Provenance::Stated,
            },
        ],
        relations: vec![relation("depends_on", "Claims Intake")],
        ..AppendRequest::default()
    };
    let mut random = SeqRandom(1);
    let result = crate::append(
        &kit.root(),
        &writer(who.as_ref(), 3),
        &call,
        &read_set,
        true,
        &mut crate::NoGit,
        &mut random,
    )
    .unwrap();

    let decision = format!(
        "- [decision] Price lookups go through {anchor} #inferred (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)"
    );
    let status = "- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)";
    let rel = "- depends_on [[Claims Intake]]";
    let expected = format!(
        "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n\n## Observations\n\n{decision}\n{status}\n\n## Relations\n\n{rel}\n"
    );
    assert_eq!(kit.read(VAULT, "projects/pricing.md"), expected);

    // The result: where the lines landed, who wrote them, and the note's new checksum.
    assert_eq!(result.vault, VAULT);
    assert_eq!(result.note, "projects/pricing.md");
    assert_eq!(result.checksum, note_checksum(expected.as_bytes()));
    assert_eq!(result.write_id, format!("{SESSION}.3"));
    let landed: Vec<(u32, String)> = result
        .written
        .iter()
        .map(|w| (w.line, w.line_id.clone()))
        .collect();
    assert_eq!(
        landed,
        [
            (12, line_id(&decision)),
            (13, line_id(status)),
            (17, line_id(rel))
        ]
    );
    for written in &result.written {
        let line = expected.lines().nth(written.line as usize - 1).unwrap();
        assert_eq!(line_id(line), written.line_id);
    }
    assert_eq!(
        result.text.as_deref(),
        Some(&[decision.clone(), status.to_string(), rel.to_string()][..])
    );
    assert_eq!(result.served.as_ref(), Some(&read_set));
    let author = &result.author;
    assert_eq!(
        author.id, "5d4553b9",
        "the author of contract 5.1, as a version 2 record"
    );
    assert_eq!(
        (author.kind, author.origin),
        (AuthorKind::Ai, AuthorOrigin::Record)
    );
    assert_eq!(author.model_trust, Some(Trust::ClientReported));
    assert_eq!(author.harness.as_deref(), Some("claude-code 2.1.332"));
    assert_eq!(author.harness_trust, Some(Trust::ClientReported));
    assert_eq!(
        session_author(
            &kit.config,
            who.as_ref(),
            Some("anthropic/claude-fable-5-2"),
            Some("claude-code 2.1.332")
        )
        .unwrap(),
        *author
    );

    // The author record of contract 5.1, byte for byte.
    assert_eq!(
        kit.read(VAULT, ".exograph/authors/5d4553b9.md"),
        "---\ntype: author\nid: 5d4553b9\nkind: ai\nactor: agent:claude-code\nchain: person:alex > agent:claude-code\nowners: agent:claude-code=person:alex\nidentity_trust: local\nmodel: anthropic/claude-fable-5-2\nmodel_trust: client-reported\nharness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: 2026-11-30\n---\n"
    );

    // The log: one file for the session, in the month it started, one object per line,
    // byte for byte as the reference's serializer writes it.
    let log = kit.read(VAULT, &format!(".exograph/writes/2026-11/{SESSION}.jsonl"));
    let source_sum = note_checksum(SOURCE_TEXT.as_bytes());
    assert_eq!(
        log,
        format!(
            "{{\"v\":1,\"id\":\"{SESSION}.3\",\"order\":1,\"time\":\"2026-11-30T22:14:05Z\",\"session\":\"{SESSION}\",\"author\":\"5d4553b9\",\"vault\":\"person/alex\",\"note\":\"projects/pricing.md\",\"before\":null,\"after\":\"{}\",\"lines\":[\"{decision}\",\"{status}\",\"{rel}\"],\"served\":{{\"code\":[\"{anchor}\"],\"commits\":[\"{commit}\"],\"notes\":[{{\"path\":\"{SOURCE}\",\"checksum\":\"{source_sum}\"}}],\"tools\":{{\"read\":4,\"search\":7}}}}}}\n",
            result.checksum
        )
    );
    // Nothing else is in the vault: no lock, no temporary file.
    let names: Vec<String> = kit.files().into_keys().collect();
    assert_eq!(
        names,
        [
            "person/alex/.exograph/authors/5d4553b9.md".to_string(),
            format!("person/alex/.exograph/writes/2026-11/{SESSION}.jsonl"),
            "person/alex/projects/pricing.md".to_string(),
            format!("person/alex/{SOURCE}"),
        ]
    );
    assert!(
        kit.dir().join(".lock").is_file(),
        "the lock is in the root, outside the vault"
    );

    // Concise: no text and no read-set in the answer; the log has them all the same.
    let mut second = add("projects/pricing.md", &result.checksum, "A second call");
    second.model = Some("anthropic/claude-fable-5-2".into());
    let concise = kit.append(&writer(who.as_ref(), 4), &second).unwrap();
    assert!(concise.text.is_none() && concise.served.is_none());
    assert_eq!(concise.written[0].line, 14);
    let lines = kit.log_lines(VAULT);
    assert_eq!(lines.len(), 2);
    assert!(lines[1].contains("\"order\":2,"));
    assert!(lines[1].contains(&format!("\"before\":\"{}\"", result.checksum)));
}

#[test]
fn appending_changes_no_existing_byte() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    // A note as a person left it: relations first, odd spacing, a fenced block that
    // looks like a section, no line end at the end of the file.
    let original = "---\ntitle: \"Claims\n  Intake\"\ntags: [a, b]\n---\n# Claims Intake\n\n\n## Relations\n- owned_by [[Sam]]\n\n```\n## Observations\n```\n\n## Observations\n\n   - [fact] indented by hand   \n\n## Later\n\ntrailing text";
    kit.write(VAULT, "projects/claims-intake.md", original);
    let request = AppendRequest {
        note: "projects/claims-intake.md".into(),
        expected_checksum: Some(note_checksum(original.as_bytes())),
        model: Some("anthropic/claude-fable-5-2".into()),
        observations: vec![
            observation("First new line"),
            observation("Second new line"),
        ],
        relations: vec![
            relation("depends_on", "Pricing"),
            relation("part_of", "Claims"),
        ],
        ..AppendRequest::default()
    };
    let result = kit.append(&writer(who.as_ref(), 1), &request).unwrap();
    let text = kit.read(VAULT, "projects/claims-intake.md");
    let stamp = "#stated (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-30)";
    assert_eq!(
        text,
        format!(
            "---\ntitle: \"Claims\n  Intake\"\ntags: [a, b]\n---\n# Claims Intake\n\n\n## Relations\n- owned_by [[Sam]]\n\n```\n## Observations\n```\n- depends_on [[Pricing]]\n- part_of [[Claims]]\n\n## Observations\n\n   - [fact] indented by hand   \n- [fact] First new line {stamp}\n- [fact] Second new line {stamp}\n\n## Later\n\ntrailing text"
        )
    );
    // Remove the inserted lines and the original is back, byte for byte.
    let mut removed = String::new();
    for line in text.split_inclusive('\n') {
        if !line.contains("new line") && !line.contains("depends_on") && !line.contains("part_of") {
            removed.push_str(line);
        }
    }
    assert_eq!(removed, original);
    // The reported line numbers are those of the note as it is now, although the
    // relations were inserted above the observations.
    let lines: Vec<u32> = result.written.iter().map(|w| w.line).collect();
    assert_eq!(lines, [21, 22, 15, 16]);
    // Here the old note is not a prefix of the new one: both sections are in the
    // middle of the file.
    assert!(!text.starts_with(original));
}

#[test]
fn a_title_is_written_as_given_and_quoted_only_where_yaml_needs_it() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let request = AppendRequest {
        note: "deep/er/dir/q3.md".into(),
        title: Some("  Q3: plans #1  ".into()),
        relations: vec![relation("about", "Pricing")],
        ..AppendRequest::default()
    };
    kit.append(&writer(who.as_ref(), 1), &request).unwrap();
    let text = kit.read(VAULT, "deep/er/dir/q3.md");
    assert_eq!(
        text,
        "---\ntitle: \"Q3: plans #1\"\ntype: note\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Q3: plans #1\n\n## Relations\n\n- about [[Pricing]]\n"
    );
    let parsed = parse_note("deep/er/dir/q3.md", text.as_bytes(), &[]);
    assert_eq!(parsed.title, "Q3: plans #1");
    assert_eq!(parsed.type_.as_deref(), Some("note"));
    assert_eq!(parsed.author.as_deref(), Some("claude-code"));
}

#[test]
fn a_replacing_line_is_written_supersedes_under_either_name() {
    let kit = Kit::new();
    let who = caller(&kit.config, "alex");
    for (i, category) in ["supersedes", "superseded"].iter().enumerate() {
        let note = format!("notes/s{i}.md");
        let mut request = create(&note, &format!("S{i}"));
        request.observations = vec![NewObservation {
            category: category.to_string(),
            text: "Replaces [[Pricing#^0123456789ab]]".into(),
            ..observation("")
        }];
        // A person at a client that reports nothing: the plainest author there is.
        let mut w = writer(who.as_ref(), i as u32 + 1);
        w.client = None;
        let result = kit.append(&w, &request).unwrap();
        let text = kit.read(VAULT, &note);
        assert!(
            text.contains("- [supersedes] Replaces [[Pricing#^0123456789ab]] #stated (by:alex@21087dc5 2026-11-30)"),
            "{text}"
        );
        assert_eq!(result.author.id, "21087dc5");
        assert_eq!(result.author.kind, AuthorKind::Human);
    }
}

#[test]
fn every_category_and_tag_is_written_and_read_back() {
    let kit = Kit::new();
    let who = caller(&kit.config, "alex");
    let categories = [
        "fact",
        "decision",
        "risk",
        "question",
        "status",
        "todo",
        "endorsed",
        "contradiction",
        "supersedes",
        "preference",
        "open_question",
        "follow-up",
        "a1",
    ];
    let mut observations = Vec::new();
    for (i, category) in categories.iter().enumerate() {
        let provenance = Provenance::ALL[i % 3];
        observations.push(NewObservation {
            category: category.to_string(),
            provenance,
            ..unsourced(&format!("Line {i}"))
        });
    }
    let request = AppendRequest {
        note: "notes/all.md".into(),
        title: Some("All".into()),
        observations,
        ..AppendRequest::default()
    };
    let result = kit.append(&writer(who.as_ref(), 1), &request).unwrap();
    let text = kit.read(VAULT, "notes/all.md");
    let parsed = parse_note("notes/all.md", text.as_bytes(), &[]);
    assert_eq!(parsed.observations.len(), categories.len());
    for (i, o) in parsed.observations.iter().enumerate() {
        assert_eq!(o.category, categories[i]);
        assert_eq!(o.provenance, Some(Provenance::ALL[i % 3]));
        assert_eq!(o.line, result.written[i].line);
        assert_eq!(o.line_id, result.written[i].line_id);
        assert_eq!(o.unsourced.as_deref(), Some("standup"));
        assert_eq!(o.obs_date, Some(date("2026-11-30")));
        assert!(o.has_evidence);
    }
}

#[test]
fn a_write_must_present_the_checksum_of_the_note_as_it_is() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let w = |seq| writer(who.as_ref(), seq);
    let first = kit.append(&w(1), &create("notes/a.md", "A")).unwrap();
    // No checksum for a note that exists: the answer carries the current one.
    let mut blind = add("notes/a.md", "", "x");
    blind.expected_checksum = None;
    let error = kit.refused(&w(2), &blind, "stale_checksum");
    assert_eq!(
        error.to_string(),
        "note \"notes/a.md\" exists; pass its checksum as expected_checksum"
    );
    match &error {
        crate::Error::StaleChecksum { checksum, .. } => assert_eq!(checksum, &first.checksum),
        other => panic!("{other}"),
    }
    // A stale one.
    let stale = add("notes/a.md", &note_checksum(b"old"), "x");
    let error = kit.refused(&w(3), &stale, "stale_checksum");
    assert_eq!(
        error.to_string(),
        "note \"notes/a.md\" changed since it was read; read it again and retry"
    );
    // A checksum for a note that does not exist.
    let mut ghost = add("notes/ghost.md", &first.checksum, "x");
    ghost.title = Some("Ghost".into());
    let error = kit.refused(&w(4), &ghost, "not_found");
    assert_eq!(
        error.to_string(),
        "note \"notes/ghost.md\" does not exist; omit expected_checksum and give a title to create it"
    );
    // The right one.
    let second = kit
        .append(&w(5), &add("notes/a.md", &first.checksum, "Second"))
        .unwrap();
    assert_ne!(second.checksum, first.checksum);
    assert_eq!(second.checksum, kit.checksum(VAULT, "notes/a.md"));
    // The line of a failed call is checked before the checksum: an invalid line of a
    // stale call is `invalid_line`.
    let mut both = add("notes/a.md", &first.checksum, "");
    both.observations[0].text = " ".into();
    kit.refused(&w(6), &both, "invalid_line");
}

#[test]
fn a_write_after_the_server_closes_its_writes_refuses_and_writes_nothing() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    kit.append(&writer(who.as_ref(), 1), &create("notes/a.md", "A"))
        .unwrap();
    let root = kit.root();
    assert!(!root.writes().is_closed());
    assert_eq!(root.writes().close(std::time::Duration::from_millis(10)), 0);
    assert!(root.writes().is_closed());
    let error = kit.refused(
        &writer(who.as_ref(), 2),
        &create("notes/b.md", "B"),
        "internal",
    );
    assert_eq!(
        error.to_string(),
        "internal: the server is closing, so the write was not made; nothing was written"
    );
}

#[test]
fn a_caller_that_may_not_write_to_the_vault_is_refused() {
    let kit = Kit::new();
    let alex = caller(&kit.config, "alex");
    let w = writer(alex.as_ref(), 1);
    // Another person's vault, whether or not it exists.
    let mut request = create("notes/a.md", "A");
    request.vault = Some("person/blake".into());
    let error = kit.refused(&w, &request, "refused");
    assert_eq!(
        error.to_string(),
        "person:alex may not write to vault person/blake"
    );
    // Text that is no vault id.
    request.vault = Some("nowhere".into());
    let error = kit.refused(&w, &request, "invalid_argument");
    assert_eq!(error.field(), Some("vault"));
    // No caller at all.
    request.vault = None;
    let error = kit.refused(&writer(None, 1), &request, "refused");
    assert_eq!(
        error.to_string(),
        "this server was started without an agent or an identity (--agent, or --as), so it cannot write"
    );
    // An agent the config does not list has no chain to call with.
    assert!(caller(&kit.config, "stranger").is_none());
    // The org vault is open to a person of the organisation.
    request.vault = Some("org".into());
    request.observations = vec![unsourced("To the org")];
    let result = kit.append(&w, &request).unwrap();
    assert_eq!(result.vault, "org");
    assert!(kit.files().contains_key("org/notes/a.md"));
}

#[test]
fn broken_calls_are_invalid_arguments() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    let field = |request: &AppendRequest| -> String {
        let error = kit.refused(&w, request, "invalid_argument");
        error.field().unwrap().to_string()
    };
    let mut none = create("new.md", "T");
    none.observations.clear();
    assert_eq!(field(&none), "observations");
    let mut many = create("new.md", "T");
    many.observations = (0..51).map(|i| unsourced(&format!("n{i}"))).collect();
    assert_eq!(field(&many), "observations");
    let mut many = create("new.md", "T");
    many.relations = (0..51)
        .map(|i| relation("about", &format!("n{i}")))
        .collect();
    assert_eq!(field(&many), "relations");
    for bad in ["sha256:abc", "", "SHA256:0000", "md5:0"] {
        let mut request = create("new.md", "T");
        request.expected_checksum = Some(bad.into());
        assert_eq!(field(&request), "expected_checksum");
    }
    for bad in ["", "  ", "a\nb", "a\u{202E}b", &"t".repeat(501)] {
        let mut request = create("new.md", "T");
        request.title = Some(bad.to_string());
        assert_eq!(field(&request), "title", "{bad:?}");
        let mut request = create("new.md", "T");
        request.type_ = Some(bad.to_string());
        assert_eq!(field(&request), "type", "{bad:?}");
    }
    for bad in [
        "claude",
        "Anthropic/claude",
        "a/b c",
        &format!("a/{}", "b".repeat(199)),
    ] {
        let mut request = create("new.md", "T");
        request.model = Some(bad.to_string());
        assert_eq!(field(&request), "model", "{bad:?}");
    }
    // Title and type against whether the note exists.
    let mut no_title = create("new.md", "T");
    no_title.title = None;
    assert_eq!(field(&no_title), "title");
    let made = kit.append(&w, &create("made.md", "Made")).unwrap();
    let mut titled = add("made.md", &made.checksum, "x");
    titled.title = Some("Again".into());
    assert_eq!(field(&titled), "title");
    let mut typed = add("made.md", &made.checksum, "x");
    typed.type_ = Some("project".into());
    assert_eq!(field(&typed), "type");
    // A new note must not take a title links already resolve by.
    let error = kit.refused(&w, &create("other.md", "Made"), "invalid_argument");
    assert_eq!(
        error.to_string(),
        "title: title \"Made\" already names the note \"made.md\"; links to it would become ambiguous, so choose another title or append to that note"
    );
    // Nor one that is the file name of another note.
    kit.refused(&w, &create("other.md", "made"), "invalid_argument");
    // 50 of each is the most, and is taken.
    let mut full = create("full.md", "Full");
    full.observations = (0..50).map(|i| unsourced(&format!("n{i}"))).collect();
    full.relations = (0..50)
        .map(|i| relation("about", &format!("n{i}")))
        .collect();
    let result = kit.append(&w, &full).unwrap();
    assert_eq!(result.written.len(), 100);
}

#[test]
fn a_line_that_fails_validation_is_named_by_its_index() {
    let kit = Kit::new();
    kit.write(
        VAULT,
        "notes/derived.md",
        "---\ntitle: Derived\n---\n# Derived\n",
    );
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    let reason = |o: NewObservation| -> String {
        let mut request = create("new.md", "T");
        request.observations = vec![observation("fine"), o];
        let error = kit.refused(&w, &request, "invalid_line");
        match error {
            crate::Error::InvalidLine { index, reason } => {
                assert_eq!(index, 1);
                reason
            }
            other => panic!("{other}"),
        }
    };
    let with = |edit: &dyn Fn(&mut NewObservation)| -> String {
        let mut o = observation("Some text");
        edit(&mut o);
        reason(o)
    };
    assert!(
        with(&|o| o.category = "Fact".into()).starts_with("category \"Fact\": a lowercase letter")
    );
    assert_eq!(
        with(&|o| o.category = "x".into()),
        "category \"x\" would be read as a checkbox"
    );
    assert!(with(&|o| o.text = "two\nlines".into()).starts_with("the text holds a line break"));
    assert!(with(&|o| o.text = "bidi \u{202E}".into()).starts_with("the text holds a line break"));
    assert_eq!(with(&|o| o.text = "  ".into()), "the text is empty");
    assert_eq!(
        with(&|o| o.text = "x".repeat(2001)),
        "the text is longer than 2000 characters"
    );
    assert_eq!(
        with(&|o| o.date = Some("soon".into())),
        "date \"soon\" is not YYYY, YYYY-MM or YYYY-MM-DD"
    );
    assert_eq!(
        with(&|o| o.effective_from = Some("2026-13".into())),
        "effective_from \"2026-13\" is not YYYY, YYYY-MM or YYYY-MM-DD"
    );
    assert_eq!(
        with(&|o| o.effective_to = Some("2026-07".into())),
        "effective_to needs effective_from"
    );
    assert_eq!(
        with(&|o| {
            o.effective_from = Some("2026-07-27".into());
            o.effective_to = Some("2026-07-27".into());
        }),
        "effective_to 2026-07-27 is exclusive and must be later than effective_from 2026-07-27"
    );
    assert!(
        with(&|o| o.unsourced = Some("standup".into()))
            .starts_with("give sources or the unsourced marker, not both")
    );
    assert!(
        with(&|o| {
            o.sources.clear();
            o.unsourced = Some("(here)".into());
        })
        .starts_with("unsourced: say where it was said")
    );
    assert!(with(&|o| o.sources.clear()).starts_with("no evidence: give a source under sources/"));
    // What the server writes itself may not be in the text.
    for (text, what) in [
        ("Mine #stated", "a provenance tag"),
        ("Mine (by:alex 2026-01-01)", "a (by:...) stamp"),
        ("Mine (by:", "a (by:...) stamp"),
        ("Mine src:[[Pricing review 2026-11-28]]", "a src: citation"),
        ("Mine (2026-11-30)", "a closing (date)"),
        ("Mine (unsourced - owner fiat, me)", "an unsourced marker"),
        ("@effective:2026-01-01 Mine", "an @effective qualifier"),
        ("Mine @effective", "an @effective qualifier"),
    ] {
        assert_eq!(
            with(&|o| o.text = text.into()),
            format!("the text holds {what}; the server writes that from the call's own fields"),
            "{text}"
        );
    }
    // Anchors.
    assert!(
        with(&|o| o.text = "See code://github.com/acme/payments/src/a.rs".into())
            .starts_with("the text holds a code:// anchor that is not well formed")
    );
    assert!(
        with(&|o| o.text = "See code://github.com/acme/payments/src/a.rs@4f2a9c0".into())
            .contains("must pin a full commit id of 40 or 64 hex digits")
    );
    // Sources.
    assert!(
        with(&|o| o.sources[0].title = "No such".into())
            .ends_with("does not name a note under sources/")
    );
    assert_eq!(
        with(&|o| o.sources[0].title = "Derived".into()),
        "source \"Derived\" is a derived note; a source must be a note under sources/"
    );
    assert!(
        with(&|o| o.sources[0].title = "a]b".into())
            .starts_with("source \"a]b\": a title or path on one line")
    );
    assert_eq!(
        with(&|o| o.sources[0].at = Some("page 4".into())),
        "source \"Pricing review 2026-11-28\": at \"page 4\" is not m<number>, YYYY-MM-DD or p.<number>"
    );
    // Relations are counted after the observations.
    for (type_, target, start) in [
        ("Depends", "X", "relation type \"Depends\""),
        ("x-y", "X", "relation type \"x-y\""),
        ("about", "", "relation target \"\""),
        ("about", "a|b", "relation target \"a|b\""),
        ("about", "a\nb", "relation target \"a\\nb\""),
    ] {
        let mut request = create("new.md", "T");
        request.relations = vec![relation("about", "Fine"), relation(type_, target)];
        let error = kit.refused(&w, &request, "invalid_line");
        assert!(
            error.to_string().starts_with(&format!("line 2: {start}")),
            "{error}"
        );
    }
}

#[test]
fn an_observation_cites_each_source_once_and_a_line_is_bounded() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    let source = |title: &str, at: Option<&str>| NewSource {
        title: title.to_string(),
        at: at.map(str::to_string),
    };
    // The same note by title and by path, at the same place: twice.
    let mut request = create("new.md", "T");
    request.observations[0].sources = vec![
        source("Pricing review 2026-11-28", Some("m4")),
        source(SOURCE, Some("m4")),
    ];
    let error = kit.refused(&w, &request, "invalid_line");
    assert!(
        error
            .to_string()
            .ends_with("is cited twice at the same place; cite each source once"),
        "{error}"
    );
    // At two places: two citations.
    request.observations[0].sources = vec![
        source("Pricing review 2026-11-28", Some("m4")),
        source(SOURCE, Some("m9")),
        source("pricing-review-2026-11-28", None),
    ];
    let result = kit.append(&w, &request).unwrap();
    let text = kit.read(VAULT, "new.md");
    assert!(text.contains(&format!(
        "src:[[Pricing review 2026-11-28]] @m4 src:[[{SOURCE}]] @m9 src:[[pricing-review-2026-11-28]] (2026-11-30)"
    )));
    // 21 sources are one too many.
    let mut request = add("new.md", &result.checksum, "Many");
    request.observations[0].sources = (0..21)
        .map(|i| source(SOURCE, Some(&format!("m{i}"))))
        .collect();
    let error = kit.refused(&writer(who.as_ref(), 2), &request, "invalid_line");
    assert_eq!(
        error.to_string(),
        "line 0: 21 sources: an observation cites at most 20"
    );
    request.observations[0].sources.pop();
    kit.append(&writer(who.as_ref(), 3), &request).unwrap();
}

#[test]
fn a_source_is_preferred_over_a_derived_note_of_the_same_title() {
    let kit = Kit::new();
    kit.write(
        VAULT,
        "aaa/twin.md",
        "---\ntitle: Pricing review 2026-11-28\n---\n",
    );
    let who = caller(&kit.config, "claude-code");
    let result = kit.append(&writer(who.as_ref(), 1), &create("new.md", "T"));
    assert!(
        result.is_ok(),
        "the title names the source, not its derived twin at an earlier path"
    );
}

#[test]
fn a_pinned_agent_writes_as_configured_whatever_the_client_reports() {
    let kit = Kit::new();
    let who = caller(&kit.config, "pinned");
    let mut request = create("new.md", "T");
    request.model = Some("anthropic/claude-fable-5-2".into());
    let result = kit.append(&writer(who.as_ref(), 1), &request).unwrap();
    let a = &result.author;
    assert_eq!(a.model.as_deref(), Some("example/pinned-1"));
    assert_eq!(a.model_trust, Some(Trust::Configured));
    assert_eq!(a.harness.as_deref(), Some("house"));
    assert_eq!(a.harness_trust, Some(Trust::Configured));
    assert_eq!(a.chain, ["person:alex", "agent:pinned"]);
    assert_eq!(
        a.owners.get("agent:pinned").map(String::as_str),
        Some("person:alex")
    );
    let record = kit.read(VAULT, &format!(".exograph/authors/{}.md", a.id));
    assert_eq!(
        crate::authors::parse_record(&a.id, record.as_bytes()).as_ref(),
        Ok(a)
    );
}

#[test]
fn a_credential_is_logged_and_a_local_caller_has_none() {
    let kit = Kit::new();
    let mut who = caller(&kit.config, "alex").unwrap();
    who.credential = Some("cred-7f3a".into());
    who.trust = exo_access::IdentityTrust::Credential;
    let result = kit
        .append(&writer(Some(&who), 1), &create("new.md", "T"))
        .unwrap();
    assert_eq!(
        result.author.identity_trust,
        exo_access::IdentityTrust::Credential
    );
    let lines = kit.log_lines(VAULT);
    assert!(
        lines[0].contains("\"author\":\"")
            && lines[0].contains(",\"credential\":\"cred-7f3a\",\"vault\":")
    );
    let local = caller(&kit.config, "alex");
    let second = kit
        .append(&writer(local.as_ref(), 2), &create("two.md", "Two"))
        .unwrap();
    assert_ne!(
        second.author.id, result.author.id,
        "the trust of the identity is part of the id"
    );
    assert!(!kit.log_lines(VAULT)[1].contains("credential"));
}

#[test]
fn a_note_stays_within_the_size_that_is_read() {
    use crate::validate::MAX_NOTE_BYTES;
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    let head = "# Big\n\n## Observations\n\n";
    let filler = "x".repeat(99);
    let mut text = String::with_capacity(MAX_NOTE_BYTES as usize);
    text.push_str(head);
    while text.len() + 100 <= MAX_NOTE_BYTES as usize - 20 {
        text.push_str(&filler);
        text.push('\n');
    }
    // Room for less than one more line: the write would pass the bound.
    kit.write(VAULT, "big.md", &text);
    let sum = kit.checksum(VAULT, "big.md");
    let error = kit.refused(&w, &add("big.md", &sum, "One line too many"), "refused");
    assert_eq!(
        error.to_string(),
        "note \"big.md\" would grow past 8388608 bytes, which is the largest note that is read; nothing was written"
    );
    // A note already past it is not read at all.
    text.push_str(&"y".repeat(300));
    kit.write(VAULT, "big.md", &text);
    let error = kit.refused(&w, &add("big.md", &sum, "x"), "refused");
    assert_eq!(
        error.to_string(),
        "note \"big.md\" is larger than 8388608 bytes and is not written to"
    );
    // With room for the line, it is written.
    let small = &text[..text.len() - 1300];
    kit.write(VAULT, "big.md", small);
    let sum = kit.checksum(VAULT, "big.md");
    let result = kit.append(&w, &add("big.md", &sum, "Fits")).unwrap();
    assert_eq!(result.checksum, kit.checksum(VAULT, "big.md"));
}
