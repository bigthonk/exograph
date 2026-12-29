//! What a crash leaves, and what the next write and the next reader make of it: a log
//! file that ends without a line end, a partial last line, a note that ends without a
//! line end, a temporary file never renamed, a write abandoned between the log and the
//! note.

use std::io::Write as _;

use crate::testkit::*;
use crate::writelog::{ReadBudget, last_order, read_log};

const VAULT: &str = "person/alex";
const A: &str = "aaaaaaaaaaaa";

fn ordered(n: u64) -> String {
    format!(
        "{{\"v\":1,\"id\":\"{A}.{n}\",\"order\":{n},\"time\":\"2026-12-01T10:00:00Z\",\"session\":\"{A}\",\"author\":\"015ee0e9\",\"note\":\"a.md\"}}"
    )
}

fn orders(kit: &Kit) -> (Vec<Option<u64>>, u64) {
    let log = read_log(&kit.vault(VAULT), &mut ReadBudget::default()).unwrap();
    (log.entries.iter().map(|e| e.order).collect(), log.damaged)
}

#[test]
fn an_entry_without_a_line_end_counts_for_the_next_order() {
    let kit = Kit::new();
    let root = kit.vault(VAULT);
    let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-12");
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join(format!("{A}.jsonl"));
    std::fs::write(&path, format!("{}\n{}", ordered(3), ordered(4))).unwrap();
    assert_eq!(orders(&kit), (vec![Some(3), Some(4)], 0));
    assert_eq!(
        last_order(&root).unwrap(),
        4,
        "the next write would repeat 4"
    );
    // The next append ends the line first; both orders still count, read again.
    let mut file = std::fs::OpenOptions::new()
        .append(true)
        .open(&path)
        .unwrap();
    writeln!(file, "\n{}", ordered(5)).unwrap();
    drop(file);
    assert_eq!(last_order(&root).unwrap(), 5);
    assert_eq!(orders(&kit), (vec![Some(3), Some(4), Some(5)], 0));
    kit.state.forget_order_scans();
    assert_eq!(last_order(&root).unwrap(), 5);
}

#[test]
fn a_line_cut_short_is_ended_before_the_next_entry_and_counted_as_damaged() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    let path = kit
        .vault_dir(VAULT)
        .join(format!(".exograph/writes/2026-11/{SESSION}.jsonl"));
    let whole = std::fs::read(&path).unwrap();
    // A full disk cut the second entry short: the start of a line, no line end.
    let mut file = std::fs::OpenOptions::new()
        .append(true)
        .open(&path)
        .unwrap();
    file.write_all(b"{\"v\":1,\"id\":\"5e5510000001.2\",\"order\":2,\"time\":\"2026-11-30T22:1")
        .unwrap();
    drop(file);
    let torn = std::fs::read(&path).unwrap();
    assert_eq!(orders(&kit), (vec![Some(1)], 1));
    // The fragment claims no order: the next write takes 2.
    let second = kit
        .append(
            &writer(who.as_ref(), 3),
            &add("a.md", &first.checksum, "After the crash"),
        )
        .unwrap();
    let after = std::fs::read(&path).unwrap();
    // Nothing already written changed; the fragment was ended, and the entry is a line
    // of its own.
    assert!(after.starts_with(&torn));
    assert!(torn.starts_with(&whole));
    assert_eq!(after[torn.len()], b'\n');
    assert_eq!(after[after.len() - 1], b'\n');
    let text = String::from_utf8(after).unwrap();
    let lines: Vec<&str> = text.lines().collect();
    assert_eq!(lines.len(), 3);
    assert!(lines[2].starts_with(&format!("{{\"v\":1,\"id\":\"{SESSION}.3\",\"order\":2,")));
    assert!(lines[2].contains(&format!("\"after\":\"{}\"", second.checksum)));
    assert_eq!(orders(&kit), (vec![Some(1), Some(2)], 1));
    // A file that is only a fragment, and an empty one.
    for (start, damaged) in [("{\"v\":1,\"id\"", 1), ("", 0), ("\n\n", 0), ("{}", 1)] {
        let kit = Kit::new();
        let dir = kit.vault_dir(VAULT).join(".exograph/writes/2026-11");
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join(format!("{SESSION}.jsonl"));
        std::fs::write(&path, start).unwrap();
        kit.append(&writer(who.as_ref(), 1), &create("a.md", "A"))
            .unwrap();
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.starts_with(start));
        let rest = &text[start.len()..];
        let ended = start.is_empty() || start.ends_with('\n');
        assert_eq!(rest.starts_with('\n'), !ended, "{start:?}");
        assert_eq!(orders(&kit), (vec![Some(1)], damaged), "{start:?}");
    }
}

#[test]
fn a_note_that_ends_without_a_line_end_is_ended_and_not_otherwise_changed() {
    let who_config = config();
    let who = caller(&who_config, "claude-code");
    for (original, expected_tail, first_line) in [
        (
            "# T\n\n## Observations\n\n- [a] one",
            "- [a] one\n- [fact] New",
            6,
        ),
        (
            "# T\n\n## Observations",
            "## Observations\n\n- [fact] New",
            5,
        ),
        (
            "# T\n\ntext cut sho",
            "text cut sho\n\n## Observations\n\n- [fact] New",
            7,
        ),
        (
            "# T\r\n\r\n## Observations\r\n\r\n- [a] one",
            "- [a] one\r\n- [fact] New",
            6,
        ),
        ("", "## Observations\n\n- [fact] New", 3),
        (
            "- [fact] half a line (by:al",
            "- [fact] half a line (by:al\n\n## Observations\n\n- [fact] New",
            5,
        ),
    ] {
        let kit = Kit::new();
        kit.write(VAULT, "a.md", original);
        let sum = kit.checksum(VAULT, "a.md");
        let result = kit
            .append(&writer(who.as_ref(), 1), &add("a.md", &sum, "New"))
            .unwrap();
        let text = kit.read(VAULT, "a.md");
        assert!(text.starts_with(original), "{original:?}");
        assert!(
            text[original.len()..].starts_with(['\n', '\r', '#']),
            "{original:?}: {text:?}"
        );
        assert!(
            text.starts_with(expected_tail) || text.contains(expected_tail),
            "{original:?}: {text:?}"
        );
        assert!(text.ends_with('\n'));
        assert_eq!(result.written[0].line, first_line, "{original:?}");
        let line = text.lines().nth(first_line as usize - 1).unwrap();
        assert_eq!(exo_hash::line_id(line), result.written[0].line_id);
    }
}

#[test]
fn a_temporary_file_never_renamed_is_removed_by_the_next_write_of_that_note() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("notes/a.md", "A"))
        .unwrap();
    // A writer killed after writing its temporary file and before the rename.
    let leftover = kit
        .vault_dir(VAULT)
        .join(format!("notes/.a.md.{SESSION}-00112233445566ff.tmp"));
    std::fs::write(&leftover, "half a note").unwrap();
    assert_eq!(
        kit.checksum(VAULT, "notes/a.md"),
        first.checksum,
        "the note is whole"
    );
    kit.append(
        &writer(who.as_ref(), 2),
        &add("notes/a.md", &first.checksum, "Next"),
    )
    .unwrap();
    assert!(!leftover.exists());
}

#[test]
fn a_write_abandoned_after_its_log_line_leaves_the_note_whole_and_the_log_ahead() {
    // The log line is flushed before the note is renamed into place. A process killed
    // between the two leaves an entry whose `after` no note has: the note is still
    // exactly what `before` names, and the next write finds it so.
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    let path = kit
        .vault_dir(VAULT)
        .join(format!(".exograph/writes/2026-11/{SESSION}.jsonl"));
    let ghost = exo_hash::note_checksum(b"never written");
    let mut file = std::fs::OpenOptions::new()
        .append(true)
        .open(&path)
        .unwrap();
    writeln!(
        file,
        "{{\"v\":1,\"id\":\"{SESSION}.2\",\"order\":2,\"time\":\"2026-11-30T22:14:05Z\",\"session\":\"{SESSION}\",\"author\":\"{}\",\"vault\":\"person/alex\",\"note\":\"a.md\",\"before\":\"{}\",\"after\":\"{ghost}\",\"lines\":[\"- r [[X]]\"],\"served\":{{\"code\":[],\"commits\":[],\"notes\":[],\"tools\":{{}}}}}}",
        first.author.id, first.checksum
    )
    .unwrap();
    drop(file);
    assert_eq!(kit.checksum(VAULT, "a.md"), first.checksum);
    let next = kit
        .append(
            &writer(who.as_ref(), 3),
            &add("a.md", &first.checksum, "Again"),
        )
        .unwrap();
    let log = read_log(&kit.vault(VAULT), &mut ReadBudget::default()).unwrap();
    let chain: Vec<(Option<u64>, Option<String>, Option<String>)> = log
        .entries
        .iter()
        .map(|e| (e.order, e.before.clone(), e.after.clone()))
        .collect();
    assert_eq!(
        chain,
        [
            (Some(1), None, Some(first.checksum.clone())),
            (Some(2), Some(first.checksum.clone()), Some(ghost)),
            (
                Some(3),
                Some(first.checksum.clone()),
                Some(next.checksum.clone())
            ),
        ]
    );
    assert_eq!(kit.checksum(VAULT, "a.md"), next.checksum);
}

#[test]
fn a_write_that_fails_at_the_log_leaves_the_note_as_it_was() {
    if is_superuser() {
        return;
    }
    use std::os::unix::fs::PermissionsExt as _;
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    let month = kit.vault_dir(VAULT).join(".exograph/writes/2026-11");
    let file = month.join(format!("{SESSION}.jsonl"));
    std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o400)).unwrap();
    let error = kit.refused(
        &writer(who.as_ref(), 2),
        &add("a.md", &first.checksum, "x"),
        "internal",
    );
    assert!(error.to_string().starts_with("append to "), "{error}");
    std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
    kit.append(&writer(who.as_ref(), 2), &add("a.md", &first.checksum, "x"))
        .unwrap();
}

#[test]
fn observer_sees_replacement_only_on_success() {
    use crate::append::{Observer, append_observed};
    use crate::core::Plan;
    use crate::{AppendRequest, NoGit, ReadSet, Root};
    use std::time::Duration;

    #[derive(Default)]
    struct Check {
        prepared: bool,
        after: String,
        committed: bool,
    }
    impl Observer for Check {
        fn prepare(&mut self, root: &Root<'_>, _: &AppendRequest, plan: &Plan, _: &str, _: u64) {
            let bytes = std::fs::read(root.vault_dir().join("a.md")).unwrap();
            assert_eq!(Some(exo_hash::note_checksum(&bytes)), plan.before);
            self.prepared = true;
            self.after = plan.after.clone();
        }

        fn committed(&mut self, root: &Root<'_>) {
            assert!(self.prepared);
            let bytes = std::fs::read(root.vault_dir().join("a.md")).unwrap();
            assert_eq!(exo_hash::note_checksum(&bytes), self.after);
            self.committed = true;
        }
    }

    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    let req = add("a.md", &first.checksum, "Again");
    let mut check = Check::default();
    // The author exists. Randomness first fails naming the note temporary,
    // after the journal has been prepared and the write logged.
    assert!(
        append_observed(
            &kit.root(),
            &writer(who.as_ref(), 2),
            &req,
            &ReadSet::default(),
            false,
            &mut NoGit,
            &mut NoRandom,
            Duration::ZERO,
            Some(&mut check)
        )
        .is_err()
    );
    assert!(check.prepared && !check.committed);
    assert_eq!(orders(&kit).0, vec![Some(1), Some(2)]);
    let mut check = Check::default();
    append_observed(
        &kit.root(),
        &writer(who.as_ref(), 3),
        &req,
        &ReadSet::default(),
        false,
        &mut NoGit,
        &mut SeqRandom(0),
        Duration::ZERO,
        Some(&mut check),
    )
    .unwrap();
    assert!(check.committed);
}

#[test]
fn a_bounded_walk_marks_a_cut_and_keeps_path_order() {
    let kit = Kit::new();
    for name in ["z.md", "b.md", "a.md", "d.md", "f.md"] {
        kit.write(VAULT, &format!("sample/{name}"), "x");
    }
    let dir = kit.vault_dir(VAULT).join("sample");
    let full = crate::fsio::walk_notes_within(&dir, 5);
    assert!(!full.truncated);
    assert_eq!(full.files.len(), 5);
    let walk = crate::fsio::walk_notes_within(&dir, 4);
    assert!(walk.truncated);
    assert_eq!(walk.unreadable, 0);
    assert_eq!(walk.files.len(), 4);
    assert!(walk.files.windows(2).all(|pair| pair[0].rel < pair[1].rel));
}
