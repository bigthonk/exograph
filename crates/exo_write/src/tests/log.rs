//! The write log (`src/vault/writelog.rs`): the line, reading it back, the order.

use std::collections::BTreeMap;
use std::os::unix::fs::PermissionsExt as _;

use crate::logline::{
    Entry, LogLine, LoggedReadSet, MAX_ORDER, Parsed, ReadLine, ReadNote, in_write_order,
    may_name_in_log, order_of, parse_any, parse_entry, pieces, render_log_line, render_read_line,
};
use crate::testkit::*;
use crate::types::{NoteRead, ReadSet};
use crate::writelog::{
    MAX_LOG_LINE_BYTES, MAX_LOG_LINE_PIECES, ReadBudget, append_line, last_order, read_log,
    read_log_within, session_file,
};

const VAULT: &str = "person/alex";
const A: &str = "aaaaaaaaaaaa";
const B: &str = "bbbbbbbbbbbb";

fn entry(session: &str, n: u64, time: &str) -> String {
    format!(
        "{{\"v\":1,\"id\":\"{session}.{n}\",\"time\":\"{time}\",\"session\":\"{session}\",\"author\":\"015ee0e9\",\"note\":\"a.md\",\"before\":null,\"after\":\"sha256:00\",\"lines\":[\"- x [[Y]]\"],\"read_set\":{{\"code\":[],\"commits\":[],\"notes\":[],\"tools\":{{}}}}}}"
    )
}

fn ordered(n: u64) -> String {
    format!(
        "{{\"v\":1,\"id\":\"{A}.{n}\",\"order\":{n},\"time\":\"2026-12-01T10:00:00Z\",\"session\":\"{A}\",\"author\":\"015ee0e9\",\"note\":\"a.md\"}}"
    )
}

fn log(kit: &Kit) -> crate::writelog::Log {
    read_log(&kit.vault(VAULT), &mut ReadBudget::default()).unwrap()
}

fn orders(log: &crate::writelog::Log) -> Vec<Option<u64>> {
    log.entries.iter().map(|e| e.order).collect()
}

#[test]
fn a_line_has_exactly_the_contract_fields_in_order() {
    let mut tools = BTreeMap::new();
    tools.insert("search".to_string(), 2u64);
    let sum = exo_hash::note_checksum(b"x");
    let set = ReadSet {
        code: vec![
            "code://github.com/acme/payments/src/a.rs@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c"
                .into(),
        ],
        commits: vec![],
        notes: vec![NoteRead {
            vault: String::new(),
            path: "a \"b\".md".into(),
            checksum: sum.clone(),
        }],
        tools,
    };
    let lines = vec!["- [fact] a \"quote\" \\ and \u{1} and é and \u{2028}".to_string()];
    let line = LogLine {
        v: 1,
        id: "5e5510000001.3",
        order: 7,
        time: "2026-11-30T22:14:05Z",
        session: SESSION,
        author: "015ee0e9",
        credential: None,
        vault: "person/alex",
        note: "projects/pricing.md",
        before: None,
        after: &sum,
        lines: &lines,
        served: LoggedReadSet::all(&set),
    };
    let text = render_log_line(&line);
    assert_eq!(
        text,
        format!(
            "{{\"v\":1,\"id\":\"5e5510000001.3\",\"order\":7,\"time\":\"2026-11-30T22:14:05Z\",\"session\":\"5e5510000001\",\"author\":\"015ee0e9\",\"vault\":\"person/alex\",\"note\":\"projects/pricing.md\",\"before\":null,\"after\":\"{sum}\",\"lines\":[\"- [fact] a \\\"quote\\\" \\\\ and \\u0001 and é and \u{2028}\"],\"served\":{{\"code\":[\"{}\"],\"commits\":[],\"notes\":[{{\"path\":\"a \\\"b\\\".md\",\"checksum\":\"{sum}\"}}],\"tools\":{{\"search\":2}}}}}}",
            set.code[0]
        )
    );
    assert!(!text.contains('\n'));
    // It reads back as what was written.
    let back = parse_entry(&text).unwrap();
    assert_eq!(
        back,
        Entry {
            id: "5e5510000001.3".into(),
            session: SESSION.into(),
            n: 3,
            order: Some(7),
            time: NOW,
            author: "015ee0e9".into(),
            note: "projects/pricing.md".into(),
            before: None,
            after: Some(sum.clone()),
            lines: lines.clone(),
            served: set.clone(),
        }
    );
    // With a credential and a checksum found, both in their places.
    let with = LogLine {
        credential: Some("cred-1"),
        before: Some(&sum),
        ..line.clone()
    };
    let text = render_log_line(&with);
    assert!(text.contains("\"author\":\"015ee0e9\",\"credential\":\"cred-1\",\"vault\":"));
    assert!(text.contains(&format!("\"before\":\"{sum}\",\"after\":")));
    assert_eq!(parse_entry(&text).unwrap().before, Some(sum.clone()));
    // A read line.
    let read = ReadLine {
        v: 1,
        write: "5e5510000001.3",
        time: "2026-11-30T22:14:05Z",
        vault: "org",
        notes: vec![ReadNote {
            path: "p.md",
            checksum: &sum,
            at: 4,
        }],
    };
    let text = render_read_line(&read);
    assert_eq!(
        text,
        format!(
            "{{\"v\":1,\"write\":\"5e5510000001.3\",\"time\":\"2026-11-30T22:14:05Z\",\"vault\":\"org\",\"notes\":[{{\"path\":\"p.md\",\"checksum\":\"{sum}\",\"at\":4}}]}}"
        )
    );
    match parse_any(&text) {
        Some(Parsed::Read(r)) => {
            assert_eq!(
                (r.write.as_str(), r.vault.as_str()),
                ("5e5510000001.3", "org")
            );
            assert_eq!(r.notes, [(4, "p.md".to_string(), sum.clone())]);
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_log_names_a_note_only_when_every_reader_of_its_vault_reads_the_note() {
    let config = team_config();
    // Into, of, allowed.
    for (into, of, allowed) in [
        ("org", "org", true),
        ("org", "person/alice", false),
        ("org", "team/platform", false),
        ("team/platform", "org", true),
        ("team/platform", "team/platform", true),
        ("team/platform", "person/alice", false),
        ("person/alice", "org", true),
        ("person/alice", "team/platform", true),
        ("person/alice", "person/alice", true),
        ("person/alice", "person/bob", false),
        ("person/bob", "team/platform", false),
        ("org", "not a vault", false),
    ] {
        assert_eq!(
            may_name_in_log(&config, into, of),
            allowed,
            "{into} <- {of}"
        );
    }
}

#[test]
fn a_line_logged_under_the_old_name_read_set_reads_as_served() {
    let sum = exo_hash::note_checksum(b"x");
    let old = format!(
        "{{\"v\":1,\"id\":\"{A}.1\",\"time\":\"2026-12-01T10:00:00Z\",\"session\":\"{A}\",\"author\":\"015ee0e9\",\"note\":\"a.md\",\"read_set\":{{\"notes\":[{{\"path\":\"p.md\",\"checksum\":\"{sum}\"}}],\"tools\":{{\"read\":1}}}}}}"
    );
    let e = parse_entry(&old).unwrap();
    assert_eq!(e.served.notes.len(), 1);
    assert_eq!(e.served.tools.get("read"), Some(&1));
    assert_eq!(
        (e.order, e.before.clone(), e.after.clone()),
        (None, None, None)
    );
    // Both names in one line is a duplicate field.
    let both = old.replace("\"read_set\":", "\"served\":{},\"read_set\":");
    assert!(parse_entry(&both).is_none());
    // A minimal entry still parses; a missing field reads as its empty value.
    let minimal = format!(
        "{{\"v\":1,\"id\":\"{A}.1\",\"time\":\"2026-12-01T10:00:00Z\",\"session\":\"{A}\",\"author\":\"015ee0e9\",\"note\":\"a.md\"}}"
    );
    assert!(parse_entry(&minimal).is_some());
    // The order: a positive number up to 2^53.
    let with_order = |order: &str| {
        parse_entry(&minimal.replace("\"time\"", &format!("\"order\":{order},\"time\"")))
            .map(|e| e.order)
    };
    assert_eq!(with_order("5"), Some(Some(5)));
    assert_eq!(with_order("0"), None);
    assert_eq!(with_order("\"5\""), None);
    assert_eq!(with_order("5.0"), None);
    assert_eq!(with_order("-1"), None);
    assert_eq!(with_order(&MAX_ORDER.to_string()), Some(Some(MAX_ORDER)));
    assert_eq!(with_order(&(MAX_ORDER + 1).to_string()), None);
    assert_eq!(
        order_of(
            minimal
                .replace("\"time\"", "\"order\":9,\"time\"")
                .as_bytes()
        ),
        9
    );
    assert_eq!(order_of(minimal.as_bytes()), 0);
    assert_eq!(order_of(b"\xff not json"), 0);
}

#[test]
fn the_month_is_the_one_the_session_started_in() {
    let kit = Kit::new();
    let root = kit.vault(VAULT);
    // 2026-11-30T23:59:59Z and one second later.
    let last = 1_796_083_199;
    assert_eq!(exo_access::format_rfc3339(last), "2026-11-30T23:59:59Z");
    let writes = kit.vault_dir(VAULT).join(".exograph/writes");
    assert_eq!(
        session_file(&root, A, last).unwrap(),
        writes.join(format!("2026-11/{A}.jsonl"))
    );
    assert_eq!(
        session_file(&root, A, last + 1).unwrap(),
        writes.join(format!("2026-12/{A}.jsonl"))
    );
    for bad in [
        "",
        "AAAAAAAAAAAA",
        "aaaaaaaaaaa",
        "../../../etc",
        "aaaaaaaaaaa/",
    ] {
        let error = session_file(&root, bad, last).unwrap_err();
        assert_eq!(error.code(), "internal", "{bad}");
    }
    // A write late in the session goes to the session's month, not the write's.
    let who = caller(&kit.config, "claude-code");
    let mut w = writer(who.as_ref(), 1);
    w.now = last + 86_400 * 3;
    w.today = date("2026-12-03");
    kit.append(&w, &create("a.md", "A")).unwrap();
    assert!(writes.join(format!("2026-11/{SESSION}.jsonl")).is_file());
    assert!(!writes.join("2026-12").exists());
    assert!(kit.read(VAULT, "a.md").contains("created: 2026-12-03"));
}

#[test]
fn damaged_lines_are_counted_and_entries_are_in_time_order() {
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join(".exograph/writes");
    std::fs::create_dir_all(dir.join("2026-11")).unwrap();
    std::fs::create_dir_all(dir.join("2026-12")).unwrap();
    std::fs::write(
        dir.join("2026-12").join(format!("{A}.jsonl")),
        format!(
            "{}\n\n{}\nnot json\n{{\"v\": 2}}\n{}\n{}\n{}\n{}",
            entry(A, 2, "2026-12-02T10:00:00Z"),
            entry(A, 1, "2026-12-01T10:00:00Z"),
            entry(A, 0, "2026-12-01T10:00:00Z"),
            entry(A, 3, "yesterday"),
            entry(B, 9, "2026-12-01T10:00:00Z").replace(&format!("{B}.9"), "cccccccccccc.9"),
            entry(A, 4, "2026-12-01T10:00:00Z").replace("015ee0e9", "nobody"),
        ),
    )
    .unwrap();
    std::fs::write(
        dir.join("2026-11").join(format!("{B}.jsonl")),
        format!("{}\n", entry(B, 10, "2026-12-01T10:00:00Z")),
    )
    .unwrap();
    std::fs::write(dir.join("2026-11").join("notes.txt"), "ignored").unwrap();
    std::fs::write(dir.join("stray.jsonl"), "ignored: not in a month directory").unwrap();
    std::fs::write(
        dir.join("2026-11").join("binary.jsonl"),
        [0xff, 0xfe, b'\n'],
    )
    .unwrap();
    let log = log(&kit);
    let ids: Vec<&str> = log.entries.iter().map(|e| e.id.as_str()).collect();
    assert_eq!(ids, [format!("{A}.1"), format!("{B}.10"), format!("{A}.2")]);
    assert_eq!(log.damaged, 7);
    assert_eq!(log.unreadable, 0);
}

fn at(session: &str, n: u64, time: i64, order: Option<u64>) -> Entry {
    Entry {
        id: format!("{session}.{n}"),
        session: session.into(),
        n,
        order,
        time,
        author: "015ee0e9".into(),
        note: "a.md".into(),
        before: None,
        after: None,
        lines: Vec::new(),
        served: ReadSet::default(),
    }
}

#[test]
fn entries_are_in_write_order_where_the_log_records_it() {
    let ids = |entries: Vec<Entry>| -> Vec<String> {
        in_write_order(entries).into_iter().map(|e| e.id).collect()
    };
    let c = "cccccccccccc";
    assert_eq!(
        ids(vec![at(A, 1, 100, Some(8)), at(B, 1, 100, Some(7))]),
        [format!("{B}.1"), format!("{A}.1")]
    );
    assert_eq!(
        ids(vec![at(A, 1, 101, Some(7)), at(B, 1, 100, Some(8))]),
        [format!("{A}.1"), format!("{B}.1")]
    );
    assert_eq!(
        ids(vec![
            at(B, 1, 100, None),
            at(A, 1, 100, None),
            at(c, 1, 99, None)
        ]),
        [format!("{c}.1"), format!("{A}.1"), format!("{B}.1")]
    );
    assert_eq!(
        ids(vec![
            at(c, 2, 102, Some(2)),
            at(A, 1, 100, Some(1)),
            at(B, 1, 100, None),
            at(B, 2, 101, None),
            at(B, 3, 103, None),
        ]),
        [
            format!("{B}.1"),
            format!("{A}.1"),
            format!("{B}.2"),
            format!("{c}.2"),
            format!("{B}.3"),
        ]
    );
    assert!(ids(Vec::new()).is_empty());
}

#[test]
fn the_last_order_of_a_log_counts_what_was_appended_since() {
    let kit = Kit::new();
    let root = kit.vault(VAULT);
    assert_eq!(last_order(&root).unwrap(), 0, "no log at all");
    let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-12");
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join(format!("{A}.jsonl"));
    std::fs::write(&path, format!("{}\n{}\n", ordered(2), ordered(1))).unwrap();
    assert_eq!(last_order(&root).unwrap(), 2);
    // Appended since, in another file too.
    std::fs::write(
        dir.join(format!("{B}.jsonl")),
        format!("{}\n", ordered(9).replace(A, B)),
    )
    .unwrap();
    assert_eq!(last_order(&root).unwrap(), 9);
    // A line too long to be the server's is skipped, and the one after it counts.
    let mut text = std::fs::read_to_string(&path).unwrap();
    text.push_str(&format!(
        "{{\"order\":77,\"pad\":\"{}\"}}\n",
        "x".repeat(17 << 20)
    ));
    text.push_str(&ordered(12));
    text.push('\n');
    std::fs::write(&path, text).unwrap();
    assert_eq!(last_order(&root).unwrap(), 12);
    // Lines that are no entry carry no order: a higher number in one is not believed.
    let mut file = std::fs::OpenOptions::new()
        .append(true)
        .open(&path)
        .unwrap();
    use std::io::Write as _;
    writeln!(file, "{{\"order\":500}}").unwrap();
    writeln!(file, "{{\"v\":1,\"order\":0}}").unwrap();
    writeln!(file, "not json").unwrap();
    drop(file);
    let before = last_order(&root).unwrap();
    // Another opening of the same root starts from nothing and agrees.
    let fresh = crate::RootState::new();
    let again = crate::Root::open(&kit.dir(), &kit.config, &fresh).unwrap();
    let again = again
        .for_vault(&exo_access::VaultId::parse(VAULT).unwrap())
        .unwrap();
    assert_eq!(last_order(&again).unwrap(), before);
    kit.state.forget_order_scans();
    assert_eq!(last_order(&root).unwrap(), before);
    // A file that shrank is read again from its start.
    std::fs::write(&path, format!("{}\n", ordered(3))).unwrap();
    std::fs::remove_file(dir.join(format!("{B}.jsonl"))).unwrap();
    // The highest order one opening has seen never goes down: an order is not reused.
    assert_eq!(last_order(&again).unwrap(), 12);
    let fresh = crate::RootState::new();
    let third = crate::Root::open(&kit.dir(), &kit.config, &fresh).unwrap();
    let third = third
        .for_vault(&exo_access::VaultId::parse(VAULT).unwrap())
        .unwrap();
    assert_eq!(last_order(&third).unwrap(), 3);
}

#[test]
fn the_order_of_writes_is_one_sequence_per_vault() {
    let kit = Kit::new();
    kit.make_vault("org");
    let alex = caller(&kit.config, "alex");
    let agent = caller(&kit.config, "claude-code");
    let mut expected = Vec::new();
    for i in 1..=6u32 {
        let who = if i % 2 == 0 {
            alex.as_ref()
        } else {
            agent.as_ref()
        };
        let mut request = create(&format!("n{i}.md"), &format!("N{i}"));
        request.observations = vec![unsourced("x")];
        if i % 3 == 0 {
            request.vault = Some("org".into());
        } else {
            expected.push(Some(expected.len() as u64 + 1));
        }
        // Two sessions take turns: the order is the vault's, not the session's.
        let session = if i % 2 == 0 { A } else { B };
        let mut w = writer(who, i);
        w.session = session;
        kit.append(&w, &request).unwrap();
    }
    let own = log(&kit);
    assert_eq!(orders(&own), expected);
    let ids: Vec<&str> = own.entries.iter().map(|e| e.id.as_str()).collect();
    assert_eq!(
        ids,
        [
            format!("{B}.1"),
            format!("{A}.2"),
            format!("{A}.4"),
            format!("{B}.5")
        ]
    );
    let org = read_log(&kit.vault("org"), &mut ReadBudget::default()).unwrap();
    assert_eq!(orders(&org), [Some(1), Some(2)]);
}

#[test]
fn an_order_past_the_bound_is_refused_and_nothing_is_written() {
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-12");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(
        dir.join(format!("{A}.jsonl")),
        format!(
            "{}\n",
            ordered(1).replace("\"order\":1,", &format!("\"order\":{MAX_ORDER},"))
        ),
    )
    .unwrap();
    let who = caller(&kit.config, "alex");
    let error = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap_err();
    assert_eq!(error.code(), "internal");
    assert!(error.to_string().contains("write order"), "{error}");
    assert!(!kit.vault_dir(VAULT).join("a.md").exists());
}

#[test]
fn unreadable_month_folders_are_counted_and_the_next_order_is_refused() {
    if is_superuser() {
        return;
    }
    let kit = Kit::new();
    let root = kit.vault(VAULT);
    let writes = kit.vault_dir(VAULT).join(".exograph/writes");
    let mut months = Vec::new();
    for m in 1..=8 {
        let dir = writes.join(format!("2026-{m:02}"));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o000)).unwrap();
        months.push(dir);
    }
    let log = read_log(&root, &mut ReadBudget::default()).unwrap();
    assert_eq!(log.unreadable, 8);
    assert!(log.entries.is_empty());
    let refused = last_order(&root).unwrap_err();
    assert_eq!(refused.code(), "internal");
    assert!(
        refused.to_string().contains("cannot be listed"),
        "{refused}"
    );
    // A write is refused too, before anything is written.
    let who = caller(&kit.config, "alex");
    let error = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap_err();
    assert_eq!(error.to_string(), refused.to_string());
    assert!(!kit.vault_dir(VAULT).join("a.md").exists());
    for dir in &months {
        std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    assert_eq!(last_order(&root).unwrap(), 0);
}

#[test]
fn an_unreadable_log_file_is_counted_and_the_rest_read() {
    if is_superuser() {
        return;
    }
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-12");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join(format!("{A}.jsonl")), format!("{}\n", ordered(1))).unwrap();
    let closed = dir.join(format!("{B}.jsonl"));
    std::fs::write(&closed, format!("{}\n", ordered(2).replace(A, B))).unwrap();
    std::fs::set_permissions(&closed, std::fs::Permissions::from_mode(0o000)).unwrap();
    let log = log(&kit);
    assert_eq!((log.entries.len(), log.unreadable, log.damaged), (1, 1, 0));
    assert!(
        last_order(&kit.vault(VAULT)).is_err(),
        "an order it cannot read may be the highest"
    );
}

#[test]
fn a_log_line_over_the_limit_is_counted_and_the_next_one_read() {
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-12");
    std::fs::create_dir_all(&dir).unwrap();
    let long = ordered(1).replace("a.md", &"n".repeat(MAX_LOG_LINE_BYTES));
    std::fs::write(
        dir.join(format!("{A}.jsonl")),
        format!("{}\n{long}\n{}\n", ordered(2), ordered(3)),
    )
    .unwrap();
    let log = log(&kit);
    assert_eq!(orders(&log), [Some(2), Some(3)]);
    assert_eq!(log.damaged, 1);
    // A line of too many pieces is not parsed either.
    let many = format!(
        "{{\"v\":1,\"id\":\"{A}.4\",\"order\":4,\"time\":\"2026-12-01T10:00:00Z\",\"session\":\"{A}\",\"author\":\"015ee0e9\",\"note\":\"a.md\",\"lines\":[{}\"\"]}}",
        "\"\",".repeat(MAX_LOG_LINE_PIECES as usize)
    );
    assert!(pieces(&many) > MAX_LOG_LINE_PIECES);
    assert!(pieces(&ordered(1)) < 100);
    std::fs::write(dir.join(format!("{B}.jsonl")), format!("{many}\n")).unwrap();
    let log = self::log(&kit);
    assert_eq!((log.entries.len(), log.damaged), (2, 2));
}

#[test]
fn entries_and_read_lines_are_kept_within_their_charges() {
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-12");
    std::fs::create_dir_all(&dir).unwrap();
    let sum = exo_hash::note_checksum(b"x");
    let read = |n: u64| {
        format!(
            "{{\"v\":1,\"write\":\"{A}.{n}\",\"time\":\"2026-12-01T10:00:00Z\",\"vault\":\"org\",\"notes\":[{{\"path\":\"p.md\",\"checksum\":\"{sum}\",\"at\":0}}]}}"
        )
    };
    std::fs::write(
        dir.join(format!("{A}.jsonl")),
        format!(
            "{}\n{}\n{}\n{}\n{}\n",
            ordered(1),
            read(1),
            ordered(2),
            read(2),
            ordered(3)
        ),
    )
    .unwrap();
    let root = kit.vault(VAULT);
    let all = read_log(&root, &mut ReadBudget::default()).unwrap();
    assert_eq!((all.entries.len(), all.reads.len(), all.damaged), (3, 2, 0));
    assert!(all.entries_charged > 0 && all.reads_charged > 0);
    let one_entry = all.entries_charged / 3;
    let one_read = all.reads_charged / 2;
    // Room for two entries: the third is counted as damaged.
    let two = read_log_within(&root, one_entry * 2, &mut ReadBudget::default()).unwrap();
    assert_eq!((two.entries.len(), two.damaged), (2, 1));
    assert_eq!(two.entries_charged, one_entry * 2);
    // Read lines of every vault share one budget.
    let mut budget = ReadBudget {
        left: one_read + one_read / 2,
    };
    let first = read_log(&root, &mut budget).unwrap();
    assert_eq!((first.reads.len(), first.damaged), (1, 1));
    assert_eq!(budget.left, one_read / 2);
    let second = read_log(&root, &mut budget).unwrap();
    assert_eq!((second.reads.len(), second.damaged), (0, 2));
    assert_eq!(second.entries.len(), 3);
}

#[test]
fn no_log_directory_is_an_empty_log() {
    let kit = Kit::new();
    assert_eq!(log(&kit), crate::writelog::Log::default());
    let none = read_log(&kit.vault("org"), &mut ReadBudget::default()).unwrap();
    assert_eq!(none, crate::writelog::Log::default());
    assert_eq!(last_order(&kit.vault("org")).unwrap(), 0);
}

#[test]
fn a_line_is_appended_with_its_line_end_and_nothing_else() {
    let kit = Kit::new();
    let root = kit.vault(VAULT);
    let set = ReadSet::default();
    let lines = vec!["- r [[X]]".to_string()];
    let line = LogLine {
        v: 1,
        id: "aaaaaaaaaaaa.1",
        order: 1,
        time: "2026-12-01T10:00:00Z",
        session: A,
        author: "015ee0e9",
        credential: None,
        vault: VAULT,
        note: "a.md",
        before: None,
        after: "sha256:00",
        lines: &lines,
        served: LoggedReadSet::all(&set),
    };
    let started = 1_796_083_200;
    append_line(&root, started, &line).unwrap();
    append_line(
        &root,
        started,
        &LogLine {
            id: "aaaaaaaaaaaa.2",
            order: 2,
            ..line.clone()
        },
    )
    .unwrap();
    let text = kit.read(VAULT, &format!(".exograph/writes/2026-12/{A}.jsonl"));
    assert_eq!(
        text,
        format!(
            "{}\n{}\n",
            render_log_line(&line),
            render_log_line(&LogLine {
                id: "aaaaaaaaaaaa.2",
                order: 2,
                ..line.clone()
            })
        )
    );
    assert_eq!(orders(&log(&kit)), [Some(1), Some(2)]);
}
