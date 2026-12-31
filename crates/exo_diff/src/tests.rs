//! Tests: the reference's own unit tests for this code, expected values taken from gix
//! by the comparison harness (`expected.rs`), properties over generated inputs
//! (`testgen.rs`), and hostile inputs against the limits.

use std::collections::BinaryHeap;

use super::*;
use crate::blame::Heap;
use crate::expected::{FIXED_BLAMES, GENERATED, LITERAL, RANDOM_BLAMES};
use crate::lines::{intern_hashed, intern_sorted};
use crate::myers::{Occ, bogo_sqrt, should_prune_common_line};
use crate::post::{Indents, indent_of_line, split_score};
use crate::testgen::{KINDS, Rng, TestCommit, case, digest, fixed_histories, history};

type H4 = (u32, u32, u32, u32);

fn hunk(old_start: u32, old_lines: u32, new_start: u32, new_lines: u32) -> LineHunk {
    LineHunk {
        old_start,
        old_lines,
        new_start,
        new_lines,
    }
}

fn tuples(hunks: &[LineHunk]) -> Vec<H4> {
    hunks
        .iter()
        .map(|h| (h.old_start, h.old_lines, h.new_start, h.new_lines))
        .collect()
}

/// What every answer must satisfy, cut or not: the hunks are in order, apart, inside
/// both files, and turn the old lines into the new lines.
fn assert_valid(old: &[u8], new: &[u8], hunks: &[LineHunk], what: &str) {
    let (a, b) = (split_lines(old), split_lines(new));
    let mut rebuilt: Vec<&[u8]> = Vec::new();
    let (mut at_old, mut at_new) = (1usize, 1usize);
    for (i, h) in hunks.iter().enumerate() {
        let (os, ol) = (h.old_start as usize, h.old_lines as usize);
        let (ns, nl) = (h.new_start as usize, h.new_lines as usize);
        assert!(ol > 0 || nl > 0, "{what}: hunk {i} is empty");
        if i == 0 {
            assert!(
                os >= at_old && ns >= at_new,
                "{what}: hunk {i} starts early"
            );
        } else {
            // An unchanged line lies between two hunks: they neither touch nor overlap.
            assert!(
                os > at_old && ns > at_new,
                "{what}: hunk {i} touches the one before"
            );
        }
        assert_eq!(
            os - at_old,
            ns - at_new,
            "{what}: unchanged lines before hunk {i}"
        );
        assert!(
            os + ol <= a.len() + 1 && ns + nl <= b.len() + 1,
            "{what}: hunk {i} out of range"
        );
        rebuilt.extend_from_slice(&a[at_old - 1..os - 1]);
        rebuilt.extend_from_slice(&b[ns - 1..ns - 1 + nl]);
        at_old = os + ol;
        at_new = ns + nl;
    }
    rebuilt.extend_from_slice(&a[at_old - 1..]);
    assert!(
        rebuilt == b,
        "{what}: applying the hunks to the old lines does not give the new"
    );
}

// ---- The reference's unit tests (src/git/mirror.rs, src/history/delta.rs, diff.rs) ----

#[test]
fn line_diffs() {
    let old = b"a\nb\nc\nd\n";
    let new = b"a\nB\nc\nd\ne\n";
    let hunks = diff_lines(old, new);
    assert_eq!(hunks, [hunk(2, 1, 2, 1), hunk(5, 0, 5, 1)]);
    assert_eq!(line_counts(&hunks), (2, 1));
    assert!(diff_lines(old, old).is_empty());
    assert_eq!(diff_lines(b"", b"x\ny\n"), [hunk(1, 0, 1, 2)]);
    assert_eq!(diff_lines(b"x\ny\n", b""), [hunk(1, 2, 1, 0)]);
    assert!(is_binary(b"\x89PNG\x00\x01"));
    assert!(!is_binary(b"plain text\n"));
    assert!(!is_binary(b""));
}

#[test]
fn is_binary_looks_at_the_first_8000_bytes() {
    let mut bytes = vec![b'a'; 9000];
    bytes[8000] = 0;
    assert!(!is_binary(&bytes));
    bytes[7999] = 0;
    assert!(is_binary(&bytes));
    assert!(is_binary(&[0]));
}

fn few_valued_lines(n: usize, seed: u64) -> Vec<u8> {
    let mut seed = seed.wrapping_add(0x9e37_79b9_7f4a_7c15);
    let mut out = Vec::with_capacity(2 * n);
    for _ in 0..n {
        seed = seed
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        out.push(b"abcd"[(seed >> 62) as usize]);
        out.push(b'\n');
    }
    out
}

/// `a_pathological_line_diff_is_one_replaced_stretch`, with 120 k lines a side instead
/// of a million: still past the limit of 200 k.
#[test]
fn a_pathological_line_diff_is_one_replaced_stretch() {
    let wrap = |mid: Vec<u8>| [&b"head\n"[..], &mid, b"tail\n"].concat();
    let old = wrap(few_valued_lines(120_000, 1));
    let new = wrap(few_valued_lines(120_000, 2));
    let diff = diff_lines_limited(&old, &new, Limits::DEFAULT);
    assert_eq!(diff.cut, Some(Cut::Lines));
    assert_eq!(diff.hunks.len(), 1);
    let h = diff.hunks[0];
    // The common first and last lines are left out of it.
    assert_eq!((h.old_start, h.new_start), (2, 2));
    assert!(h.old_lines <= 120_000 && h.old_lines > 119_000);
    assert!(h.new_lines <= 120_000 && h.new_lines > 119_000);
    assert_valid(&old, &new, &diff.hunks, "over the line limit");
    // A large file with a small change is still diffed line by line.
    let big: Vec<u8> = (0..300_000)
        .flat_map(|n| format!("{n}\n").into_bytes())
        .collect();
    let changed = String::from_utf8(big.clone())
        .unwrap()
        .replace("\n150000\n", "\nchanged\n");
    assert_eq!(
        diff_lines(&big, changed.as_bytes()),
        [hunk(150_001, 1, 150_001, 1)]
    );
}

#[test]
fn the_line_limit_counts_the_lines_between_the_common_ends() {
    let numbered = |prefix: &str, n: usize| -> Vec<u8> {
        (0..n)
            .flat_map(|i| format!("{prefix} {i}\n").into_bytes())
            .collect()
    };
    let limits = Limits {
        max_lines: 10,
        max_work: MAX_DIFF_WORK,
    };
    // Exactly at the limit: diffed. One past it: cut.
    let (old, new) = (numbered("old", 5), numbered("new", 5));
    let diff = diff_lines_limited(&old, &new, limits);
    assert_eq!((diff.cut, tuples(&diff.hunks)), (None, vec![(1, 5, 1, 5)]));
    let new = numbered("new", 6);
    let diff = diff_lines_limited(&old, &new, limits);
    assert_eq!(
        (diff.cut, tuples(&diff.hunks)),
        (Some(Cut::Lines), vec![(1, 5, 1, 6)])
    );
    // Common ends do not count, and stay out of the hunk.
    let old = [
        numbered("head", 4),
        numbered("old", 30),
        numbered("tail", 3),
    ]
    .concat();
    let new = [numbered("head", 4), numbered("new", 2), numbered("tail", 3)].concat();
    let diff = diff_lines_limited(&old, &new, limits);
    assert_eq!(
        (diff.cut, tuples(&diff.hunks)),
        (Some(Cut::Lines), vec![(5, 30, 5, 2)])
    );
    assert_eq!(diff_work(&old, &new), 32);
}

#[test]
fn diff_work_counts_the_lines_between_the_common_ends() {
    assert_eq!(diff_work(b"a\nb\nc\n", b"a\nx\ny\nc\n"), 3);
    assert_eq!(diff_work(b"a\n", b"a\n"), 0);
    assert_eq!(diff_work(b"a\na\n", b"a\n"), 1);
    assert_eq!(diff_work(b"", b"a\n"), 1);
    assert_eq!(diff_work(b"a\nb", b"a\nb\n"), 0);
}

#[test]
fn whole_file_hunks_cover_each_side() {
    assert_eq!(whole_file_hunks(b"", b"a\nb\n"), [hunk(1, 0, 1, 2)]);
    assert_eq!(whole_file_hunks(b"a\nb\nc", b""), [hunk(1, 3, 1, 0)]);
    assert_eq!(whole_file_hunks(b"target", b"a\nb\n"), [hunk(1, 1, 1, 2)]);
    assert_eq!(whole_file_hunks(b"", b""), []);
    assert_eq!(
        diff_lines(b"a\nb\nc\n", b"a\nB\nc\nd\n"),
        [hunk(2, 1, 2, 1), hunk(4, 0, 4, 1)]
    );
    assert_eq!(diff_lines(b"a\n", b"a\n"), []);
}

/// The overlap rule of `symbol_touches`, on its tests' spans.
#[test]
fn hunks_touch_symbols_as_the_reference_decides() {
    // `added_deleted_and_modified_symbols`: `round` is at 10-12 before and 15-17 after.
    let hunks = [hunk(10, 0, 10, 4), hunk(11, 1, 16, 1), hunk(13, 4, 18, 0)];
    assert!(hunks_touch(&hunks, &[(10, 12)], &[(15, 17)]));
    assert!(
        !hunks_touch(&hunks, &[(1, 3)], &[(1, 3)]),
        "Client is untouched"
    );
    assert!(
        !hunks_touch(&hunks, &[(5, 8)], &[(5, 8)]),
        "Client.price is untouched"
    );
    // `an_enclosing_symbol_is_modified_with_its_member`.
    let one = [hunk(6, 1, 6, 1)];
    assert!(hunks_touch(&one, &[(1, 20)], &[(1, 20)]));
    assert!(hunks_touch(&one, &[(5, 8)], &[(5, 8)]));
    assert!(!hunks_touch(&one, &[(10, 12)], &[(10, 12)]));
    // `pure_insertions_and_deletions_overlap_only_their_own_side`.
    let inserted = [hunk(4, 0, 4, 2)];
    assert!(!hunks_touch(&inserted, &[(1, 3)], &[(1, 3)]));
    assert!(!hunks_touch(&inserted, &[(5, 7)], &[(7, 9)]));
    assert!(hunks_touch(&[hunk(6, 0, 6, 1)], &[(5, 7)], &[(5, 8)]));
    assert!(hunks_touch(&[hunk(2, 1, 2, 0)], &[(1, 3)], &[(1, 2)]));
    assert!(!hunks_touch(&[hunk(2, 1, 2, 0)], &[(5, 7)], &[(4, 6)]));
    // `definitions_that_share_an_identity_are_one_symbol`: any of its spans.
    assert!(hunks_touch(
        &[hunk(3, 3, 3, 0)],
        &[(1, 2), (4, 5)],
        &[(1, 2)]
    ));
    assert!(!hunks_touch(&[], &[(1, 2)], &[(1, 2)]));
    assert!(!hunks_touch(&[hunk(1, 1, 1, 1)], &[], &[]));
}

#[test]
fn overlaps_is_inclusive_and_does_not_overflow() {
    assert!(overlaps(3, 1, &[(3, 3)]));
    assert!(overlaps(1, 3, &[(3, 9)]));
    assert!(!overlaps(1, 2, &[(3, 9)]));
    assert!(!overlaps(10, 5, &[(3, 9)]));
    assert!(overlaps(9, 5, &[(3, 9)]));
    assert!(!overlaps(5, 0, &[(1, 9)]), "no lines overlap nothing");
    assert!(overlaps(u32::MAX, u32::MAX, &[(u32::MAX, u32::MAX)]));
    assert!(!overlaps(u32::MAX, 1, &[(1, 5)]));
}

// ---- Expected values from the reference's libraries ----

#[test]
fn literal_cases_match_the_reference() {
    for (name, old, new, want) in LITERAL {
        let got = diff_lines(old.as_bytes(), new.as_bytes());
        assert_eq!(tuples(&got), *want, "{name}");
        assert_valid(old.as_bytes(), new.as_bytes(), &got, name);
    }
}

#[test]
fn generated_cases_match_the_reference() {
    assert_eq!(GENERATED.len(), (KINDS as usize) * 8);
    let mut with_hunks = 0;
    for (kind, seed, count, want) in GENERATED {
        let (old, new) = case(*kind, *seed, 1);
        let diff = diff_lines_limited(&old, &new, Limits::DEFAULT);
        assert_eq!(diff.cut, None);
        let got = tuples(&diff.hunks);
        assert_eq!(
            (got.len(), digest(&got)),
            (*count, *want),
            "kind {kind} seed {seed}"
        );
        if *count > 0 {
            with_hunks += 1;
        }
    }
    assert!(with_hunks > 80, "the table is not trivial: {with_hunks}");
}

// ---- Properties ----

#[test]
fn every_diff_is_a_valid_diff() {
    for kind in 0..KINDS {
        for seed in 100..112 {
            let (old, new) = case(kind, seed, 1);
            let what = format!("kind {kind} seed {seed}");
            let diff = diff_lines_limited(&old, &new, Limits::DEFAULT);
            assert_eq!(diff.cut, None, "{what}");
            assert_valid(&old, &new, &diff.hunks, &what);
            let back = diff_lines(&new, &old);
            assert_valid(&new, &old, &back, &format!("{what} reversed"));
            assert!(
                diff_lines(&old, &old).is_empty(),
                "{what}: a file against itself"
            );
            assert!(
                diff_lines(&new, &new).is_empty(),
                "{what}: a file against itself"
            );
            let (added, deleted) = line_counts(&diff.hunks);
            assert_eq!(
                count_lines(&old) + added - deleted,
                count_lines(&new),
                "{what}: the counts account for the change in length"
            );
        }
    }
}

#[test]
fn lines_map_across_a_diff_and_back() {
    for kind in [1u32, 5, 7, 8, 12] {
        for seed in 200..206 {
            let (old, new) = case(kind, seed, 1);
            let hunks = diff_lines(&old, &new);
            let (a, b) = (split_lines(&old), split_lines(&new));
            let mut unchanged = 0usize;
            for line in 1..=(b.len() as u32) {
                match new_to_old(&hunks, line) {
                    Some(LineMap::Line(o)) => {
                        assert!(
                            a[o as usize - 1] == b[line as usize - 1],
                            "kind {kind} seed {seed} line {line}"
                        );
                        assert_eq!(old_to_new(&hunks, o), Some(LineMap::Line(line)));
                        unchanged += 1;
                    }
                    Some(LineMap::Changed(i)) => {
                        let h = hunks[i];
                        assert!(h.new_start <= line && line < h.new_start + h.new_lines);
                    }
                    None => panic!("kind {kind} seed {seed}: line {line} has no answer"),
                }
            }
            let mut removed = 0u64;
            for line in 1..=(a.len() as u32) {
                if let Some(LineMap::Changed(i)) = old_to_new(&hunks, line) {
                    let h = hunks[i];
                    assert!(h.old_start <= line && line < h.old_start + h.old_lines);
                    removed += 1;
                }
            }
            assert_eq!(removed, line_counts(&hunks).1);
            assert_eq!(unchanged as u64 + line_counts(&hunks).0, b.len() as u64);
        }
    }
    let hunks = [hunk(2, 1, 2, 3), hunk(6, 2, 8, 0)];
    assert_eq!(new_to_old(&hunks, 1), Some(LineMap::Line(1)));
    assert_eq!(new_to_old(&hunks, 2), Some(LineMap::Changed(0)));
    assert_eq!(new_to_old(&hunks, 4), Some(LineMap::Changed(0)));
    assert_eq!(new_to_old(&hunks, 5), Some(LineMap::Line(3)));
    assert_eq!(new_to_old(&hunks, 7), Some(LineMap::Line(5)));
    assert_eq!(
        new_to_old(&hunks, 8),
        Some(LineMap::Line(8)),
        "after the deletion"
    );
    assert_eq!(old_to_new(&hunks, 6), Some(LineMap::Changed(1)));
    assert_eq!(old_to_new(&hunks, 7), Some(LineMap::Changed(1)));
    assert_eq!(old_to_new(&hunks, 8), Some(LineMap::Line(8)));
    assert_eq!(new_to_old(&hunks, 0), None);
    assert_eq!(old_to_new(&[], u32::MAX), Some(LineMap::Line(u32::MAX)));
    assert_eq!(
        new_to_old(&[hunk(1, 0, 1, 5)], 3),
        Some(LineMap::Changed(0))
    );
    assert_eq!(
        old_to_new(&[hunk(1, 0, 1, u32::MAX)], u32::MAX),
        None,
        "past u32"
    );
}

// ---- Limits and hostile inputs ----

/// Distinct lines with neighbours swapped: each common stretch the histogram finds
/// peels two lines, so the work grows with the square of the length.
fn swapped(n: usize) -> (Vec<u8>, Vec<u8>) {
    let old = (0..n)
        .flat_map(|i| format!("line {i}\n").into_bytes())
        .collect();
    let new = (0..n)
        .flat_map(|i| format!("line {}\n", i ^ 1).into_bytes())
        .collect();
    (old, new)
}

#[test]
fn the_work_limit_is_respected_and_cuts_to_one_hunk() {
    let (old, new) = swapped(2000);
    let exact = diff_lines_limited(&old, &new, Limits::DEFAULT);
    assert_eq!(exact.cut, None);
    assert_eq!(exact.hunks.len(), 1001);
    assert!(exact.work > 2_000_000, "quadratic: {}", exact.work);
    for max_work in [0u64, 1, 100, 5_000, 1_000_000, exact.work - 1] {
        let diff = diff_lines_limited(
            &old,
            &new,
            Limits {
                max_lines: MAX_DIFFED_LINES,
                max_work,
            },
        );
        assert_eq!(diff.cut, Some(Cut::Work), "max_work {max_work}");
        assert!(diff.work <= max_work);
        assert_eq!(tuples(&diff.hunks), [(1, 2000, 1, 2000)]);
        assert_valid(&old, &new, &diff.hunks, "cut by work");
    }
    let diff = diff_lines_limited(
        &old,
        &new,
        Limits {
            max_lines: MAX_DIFFED_LINES,
            max_work: exact.work,
        },
    );
    assert_eq!(
        (diff.cut, diff.hunks.len()),
        (None, 1001),
        "exactly enough work"
    );
    // Equal contents and one-sided changes cost almost nothing.
    assert_eq!(
        diff_lines_limited(
            &old,
            &old,
            Limits {
                max_lines: 0,
                max_work: 0
            }
        )
        .cut,
        None
    );
    let d = diff_lines_limited(
        b"",
        &old,
        Limits {
            max_lines: usize::MAX,
            max_work: 10,
        },
    );
    assert_eq!((d.cut, tuples(&d.hunks)), (None, vec![(1, 0, 1, 2000)]));
    // Every generated case stays within any limit it is given.
    for kind in 0..KINDS {
        let (old, new) = case(kind, 7, 1);
        for max_work in [0u64, 10, 1000, 50_000] {
            let diff = diff_lines_limited(
                &old,
                &new,
                Limits {
                    max_lines: MAX_DIFFED_LINES,
                    max_work,
                },
            );
            assert!(diff.work <= max_work, "kind {kind}");
            assert!(diff.hunks.len() <= 1 || diff.cut.is_none());
            assert_valid(
                &old,
                &new,
                &diff.hunks,
                &format!("kind {kind} under {max_work}"),
            );
        }
    }
}

#[test]
fn hostile_shapes_end_quickly() {
    // Many lines, one value; one side empty; reversed; a single huge line; only line feeds.
    let same = vec![b'\n'; 150_000];
    // (Where in the run the removed line is put is the indent heuristic's choice; the
    // value is the reference's.)
    assert_eq!(
        tuples(&diff_lines(&same, &same[..149_999])),
        [(149_998, 1, 149_998, 0)]
    );
    let long_a = vec![b'a'; 3 << 20];
    let mut long_b = long_a.clone();
    long_b[1 << 20] = b'b';
    assert_eq!(tuples(&diff_lines(&long_a, &long_b)), [(1, 1, 1, 1)]);
    let (old, _) = swapped(50_000);
    let reversed: Vec<u8> = (0..50_000)
        .rev()
        .flat_map(|i| format!("line {i}\n").into_bytes())
        .collect();
    let diff = diff_lines_limited(&old, &reversed, Limits::DEFAULT);
    assert_eq!(diff.cut, None);
    assert!(diff.work < 1_000_000);
    assert_valid(&old, &reversed, &diff.hunks, "reversed");
    // Two values, long: the Myers fallback with its heuristics, bounded.
    let (a, b) = (few_valued_lines(30_000, 3), few_valued_lines(30_000, 4));
    let diff = diff_lines_limited(&a, &b, Limits::DEFAULT);
    assert_eq!(diff.cut, None);
    assert!(diff.work < 100_000_000, "{}", diff.work);
    assert_valid(&a, &b, &diff.hunks, "few values");
    // NUL and other bytes are ordinary line content.
    assert_eq!(
        tuples(&diff_lines(b"a\0b\nc\n", b"a\0b\nd\n")),
        [(2, 1, 2, 1)]
    );
    assert_eq!(
        tuples(&diff_lines(b"\xff\xfe\n", b"\xff\n")),
        [(1, 1, 1, 1)]
    );
}

// ---- Lines and tokens ----

#[test]
fn lines_keep_their_line_feed() {
    assert!(split_lines(b"").is_empty());
    assert_eq!(split_lines(b"a\nb"), [&b"a\n"[..], b"b"]);
    assert_eq!(split_lines(b"a\nb\n"), [&b"a\n"[..], b"b\n"]);
    assert_eq!(split_lines(b"\n\n"), [&b"\n"[..], b"\n"]);
    assert_eq!(split_lines(b"a\r\nb"), [&b"a\r\n"[..], b"b"]);
    let mut rng = Rng::new(5);
    for _ in 0..200 {
        let len = rng.below(40);
        let data: Vec<u8> = (0..len).map(|_| b"a\n\r "[rng.below(4)]).collect();
        let lines = split_lines(&data);
        assert_eq!(lines.concat(), data);
        assert_eq!(lines.len() as u64, count_lines(&data));
        for line in &lines[..lines.len().saturating_sub(1)] {
            assert_eq!(line.last(), Some(&b'\n'));
        }
    }
}

#[test]
fn tokens_number_lines_by_first_appearance() {
    let input = intern(b"b\na\nb\nc", b"c\nc\nb\nd\n").unwrap();
    // `c` without a line feed is not `c\n`.
    assert_eq!(input.before, [0, 1, 0, 2]);
    assert_eq!(input.after, [3, 3, 0, 4]);
    assert_eq!(input.lines, [&b"b\n"[..], b"a\n", b"c", b"c\n", b"d\n"]);
    let empty = intern(b"", b"").unwrap();
    assert!(empty.before.is_empty() && empty.after.is_empty() && empty.lines.is_empty());
}

#[test]
fn the_table_and_the_sort_give_the_same_tokens() {
    for kind in 0..KINDS {
        for seed in 300..303 {
            let (old, new) = case(kind, seed, 1);
            let mut all = split_lines(&old);
            all.extend_from_slice(&split_lines(&new));
            let hashed = intern_hashed(&all, 8 * all.len() + 64).expect("no flood here");
            assert_eq!(hashed, intern_sorted(&all), "kind {kind} seed {seed}");
            for i in 0..all.len() {
                for j in [0, i / 2, i] {
                    assert_eq!(hashed[i] == hashed[j], all[i] == all[j]);
                }
            }
        }
    }
}

/// When probing costs too much (lines built to collide), the table gives up and the
/// sort takes over with the same tokens.
#[test]
fn a_flooded_table_gives_way_to_the_sort() {
    let (old, new) = case(8, 1, 1);
    let mut all = split_lines(&old);
    all.extend_from_slice(&split_lines(&new));
    assert!(all.len() > 100);
    assert_eq!(
        intern_hashed(&all, all.len() - 1),
        None,
        "each line costs a probe at least"
    );
    assert_eq!(intern_hashed(&all, 0), None);
    assert_eq!(intern_hashed(&[], 0), Some(vec![]));
    let input = intern(&old, &new).unwrap();
    let sorted = intern_sorted(&all);
    assert_eq!([&input.before[..], &input.after[..]].concat(), sorted);
    // Many long equal lines and many distinct ones: the sort's worst shapes stay quick.
    let long = vec![b'x'; 2000];
    let same: Vec<&[u8]> = vec![&long; 3000];
    assert!(intern_sorted(&same).iter().all(|t| *t == 0));
    let numbered: Vec<Vec<u8>> = (0..20_000u32)
        .rev()
        .map(|i| i.to_string().into_bytes())
        .collect();
    let distinct: Vec<&[u8]> = numbered.iter().map(Vec::as_slice).collect();
    assert_eq!(intern_sorted(&distinct), (0..20_000).collect::<Vec<u32>>());
}

#[test]
fn the_ordered_map_is_a_map() {
    let mut rng = Rng::new(3);
    let mut map: crate::ordmap::OrdMap<u32, u32> = crate::ordmap::OrdMap::new();
    let mut model = std::collections::BTreeMap::new();
    for _ in 0..3000 {
        let key = rng.below(1500) as u32;
        let value = rng.below(1000) as u32;
        assert_eq!(map.get(key), model.get(&key).copied());
        let added = map.insert(key, value);
        assert_eq!(added, !model.contains_key(&key));
        model.entry(key).or_insert(value);
    }
    for key in 0..1600 {
        assert_eq!(map.get(key), model.get(&key).copied());
    }
}

// ---- Parts of the algorithms (the unit tests of gix-imara-diff 0.3.4) ----

#[test]
fn common_line_pruning_ignores_distant_context() {
    let mut status = vec![Occ::Some; 700];
    status[100..450].fill(Occ::None);
    status[450..550].fill(Occ::Common);
    status[550..600].fill(Occ::None);
    assert!(!should_prune_common_line(&status, 500));
}

#[test]
fn candidate_line_counts_exactly_twice() {
    let run = |before: usize, after: usize| {
        let mut status = vec![Occ::Some; 40];
        let pos = 20;
        status[pos - before..pos].fill(Occ::None);
        status[pos] = Occ::Common;
        status[pos + 1..=pos + after].fill(Occ::None);
        should_prune_common_line(&status, pos)
    };
    assert!(!run(3, 3), "6 > 3 * 2 is false: kept");
    assert!(run(3, 4), "7 > 3 * 2: pruned");
}

#[test]
fn forward_scan_reaches_a_hundred_lines_past_the_candidate() {
    let pos = 120;
    let mut status = vec![Occ::Some; 300];
    status[pos - 3..pos].fill(Occ::None);
    status[pos..pos + 25].fill(Occ::Common);
    status[pos + 25..=pos + 100].fill(Occ::None);
    assert!(should_prune_common_line(&status, pos));
    status[pos + 100] = Occ::Some;
    assert!(!should_prune_common_line(&status, pos));
}

#[test]
fn bogo_sqrt_is_gits() {
    // for (i = 1; n > 0; n >>= 2) i <<= 1;
    for n in [
        0u64,
        1,
        2,
        3,
        4,
        5,
        15,
        16,
        17,
        255,
        256,
        1 << 20,
        (1 << 20) + 1,
        u32::MAX as u64,
    ] {
        let (mut i, mut m) = (1u64, n);
        while m > 0 {
            i <<= 1;
            m >>= 2;
        }
        assert_eq!(bogo_sqrt(n), i, "{n}");
    }
}

#[test]
fn indents_are_gits() {
    assert_eq!(indent_of_line(b"x\n"), 0);
    assert_eq!(indent_of_line(b"   x\n"), 3);
    assert_eq!(indent_of_line(b"\tx"), 8);
    assert_eq!(indent_of_line(b"  \tx"), 8);
    assert_eq!(indent_of_line(b"\t  x"), 10);
    assert_eq!(indent_of_line(b"\r\n"), 255, "blank");
    assert_eq!(indent_of_line(b" \t \x0c\n"), 255, "blank");
    assert_eq!(indent_of_line(b""), 255);
    assert_eq!(indent_of_line(&[b' '; 255]), 200, "clamped before overflow");
    assert_eq!(indent_of_line(&[b'\t'; 40]), 200);
    // `trailing_blanks_are_counted_not_positioned`: 300 lines of code, then 3 blank.
    let lines: [&[u8]; 2] = [b"\n", b"code\n"];
    let mut tokens = vec![1u32; 300];
    tokens.extend_from_slice(&[0, 0, 0]);
    let mut indents = Indents::new(&lines);
    let at_blanks = split_score(&tokens, tokens.len() - 4, &mut indents);
    let in_code = split_score(&tokens, 100, &mut indents);
    assert_eq!((in_code.indent, in_code.penalty), (0, 0));
    // -30 for each of 3 trailing blanks... the split line itself is code: none count.
    assert_eq!((at_blanks.indent, at_blanks.penalty), (0, 0));
    let on_blank = split_score(&tokens, tokens.len() - 3, &mut indents);
    assert_eq!((on_blank.indent, on_blank.penalty), (-1, -30 * 3 + 6 * 3));
}

// ---- The queue ----

struct ByKey(i64, u32);
impl PartialEq for ByKey {
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}
impl Eq for ByKey {}
impl PartialOrd for ByKey {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}
impl Ord for ByKey {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        self.0.cmp(&other.0)
    }
}

/// gix's queue is `std`'s `BinaryHeap` ordered by time alone; which of two commits with
/// one time comes first is decided by the heap's moves, so ours must make the same.
#[test]
fn the_heap_pops_equal_keys_in_std_order() {
    let mut rng = Rng::new(11);
    for round in 0..300 {
        let mut ours: Heap<i64, u32> = Heap::new();
        let mut std_heap: BinaryHeap<ByKey> = BinaryHeap::new();
        let keys = 1 + rng.below(6) as i64;
        let mut next = 0u32;
        for _ in 0..rng.range(1, 120) {
            if rng.chance(60) || std_heap.is_empty() {
                let key = rng.below(keys as usize) as i64;
                ours.push(key, next);
                std_heap.push(ByKey(key, next));
                next += 1;
            } else {
                let want = std_heap.pop().map(|b| (b.0, b.1));
                assert_eq!(ours.pop(), want, "round {round}");
            }
            assert_eq!(ours.is_empty(), std_heap.is_empty());
        }
        while let Some(b) = std_heap.pop() {
            assert_eq!(ours.pop(), Some((b.0, b.1)), "round {round}");
        }
        assert_eq!(ours.pop(), None);
    }
}

// ---- Blame ----

/// A history held in memory. Commits are their indices; a blob is the index of the
/// first commit with that content.
struct Mem {
    commits: Vec<TestCommit>,
    /// Calls of `content`.
    reads: u64,
    /// When set, `content` fails.
    broken: bool,
}

impl Mem {
    fn new(commits: Vec<TestCommit>) -> Mem {
        Mem {
            commits,
            reads: 0,
            broken: false,
        }
    }
}

impl History for Mem {
    type Commit = usize;
    type Blob = usize;
    type Error = &'static str;

    fn commit_time(&mut self, commit: usize) -> Result<i64, &'static str> {
        self.commits
            .get(commit)
            .map(|c| c.time)
            .ok_or("no such commit")
    }

    fn parents(&mut self, commit: usize) -> Result<Vec<usize>, &'static str> {
        self.commits
            .get(commit)
            .map(|c| c.parents.clone())
            .ok_or("no such commit")
    }

    fn blob_at(&mut self, commit: usize) -> Result<Option<usize>, &'static str> {
        let c = self.commits.get(commit).ok_or("no such commit")?;
        Ok(c.content.as_ref().map(|content| {
            (0..=commit)
                .find(|i| self.commits[*i].content.as_ref() == Some(content))
                .unwrap_or(commit)
        }))
    }

    fn content(&mut self, blob: usize) -> Result<Vec<u8>, &'static str> {
        self.reads += 1;
        if self.broken {
            return Err("unreadable");
        }
        self.commits
            .get(blob)
            .and_then(|c| c.content.clone())
            .ok_or("no such blob")
    }
}

fn rows(hunks: &[BlameHunk<usize>]) -> Vec<H4> {
    hunks
        .iter()
        .map(|h| (h.lines[0], h.lines[1], h.commit as u32, h.source_first))
        .collect()
}

/// What gix asserts in debug builds: each run's lines are the same lines in the commit
/// it is put on, at `source_first`. And runs are in order and do not overlap.
fn assert_blame_sound(commits: &[TestCommit], at: usize, hunks: &[BlameHunk<usize>], what: &str) {
    let blamed = split_lines(commits[at].content.as_ref().unwrap());
    let mut next = 1u32;
    for h in hunks {
        assert!(
            h.lines[0] >= next && h.lines[1] >= h.lines[0],
            "{what}: order"
        );
        next = h.lines[1] + 1;
        let source = split_lines(
            commits[h.commit]
                .content
                .as_ref()
                .expect("the commit has the file"),
        );
        for n in 0..=(h.lines[1] - h.lines[0]) {
            let line = blamed[(h.lines[0] + n) as usize - 1];
            assert!(
                line == source[(h.source_first + n) as usize - 1],
                "{what}: line {}",
                h.lines[0] + n
            );
        }
    }
    assert!(next as usize <= blamed.len() + 1, "{what}: past the end");
}

#[test]
fn fixed_histories_blame_as_the_reference() {
    let histories = fixed_histories();
    let mut checked = 0;
    for (index, at, want) in FIXED_BLAMES {
        let (name, _) = &histories[*index];
        let mut mem = Mem::new(fixed_histories().swap_remove(*index).1);
        let got = blame(&mut mem, *at, None, BlameLimits::DEFAULT).unwrap();
        assert_eq!(rows(&got), *want, "{name}, at commit {at}");
        assert!(got.iter().all(|h| !h.cut));
        assert_blame_sound(&mem.commits, *at, &got, name);
        checked += 1;
    }
    let with_file: usize = histories
        .iter()
        .map(|(_, c)| c.iter().filter(|c| c.content.is_some()).count())
        .sum();
    assert_eq!(
        checked, with_file,
        "every commit that has the file is in the table"
    );
}

#[test]
fn random_histories_blame_as_the_reference() {
    let mut merges = 0;
    for (seed, at, count, want) in RANDOM_BLAMES {
        let mut mem = Mem::new(history(*seed));
        merges += mem.commits.iter().filter(|c| c.parents.len() > 1).count();
        let got = blame(&mut mem, *at, None, BlameLimits::DEFAULT).unwrap();
        let got_rows = rows(&got);
        assert_eq!(
            (got_rows.len(), digest(&got_rows)),
            (*count, *want),
            "seed {seed} at {at}"
        );
        assert_blame_sound(&mem.commits, *at, &got, &format!("seed {seed} at {at}"));
    }
    assert!(merges > 100, "the histories have merges: {merges}");
}

#[test]
fn blame_is_sound_on_more_histories_and_spans() {
    let mut rng = Rng::new(21);
    let mut linear = 0;
    for seed in 1000..1150u64 {
        let commits = history(seed);
        for at in 0..commits.len() {
            let Some(content) = &commits[at].content else {
                continue;
            };
            let total = count_lines(content) as u32;
            let mut mem = Mem::new(history(seed));
            let whole = blame(&mut mem, at, None, BlameLimits::DEFAULT).unwrap();
            assert_blame_sound(&commits, at, &whole, &format!("seed {seed} at {at}"));
            if total == 0 {
                assert!(whole.is_empty());
                continue;
            }
            // Under any limit on work the answer is still sound, and with none at all
            // every line stays on the blamed commit.
            for max_work in [0u64, 40, 300, 3000] {
                let limits = BlameLimits {
                    max_work,
                    ..BlameLimits::DEFAULT
                };
                let got = blame(&mut mem, at, None, limits).unwrap();
                assert_blame_sound(
                    &commits,
                    at,
                    &got,
                    &format!("seed {seed} at {at} work {max_work}"),
                );
                if max_work == 0 {
                    assert_eq!(
                        (rows(&got), got[0].cut),
                        (vec![(1, total, at as u32, 1)], true)
                    );
                } else if got.iter().all(|h| !h.cut) {
                    assert_eq!(
                        got, whole,
                        "seed {seed} at {at}: not cut, so the same answer"
                    );
                }
            }
            // A span stays inside itself. With merges it is not always the whole-file
            // answer cut to the span, and not every line is placed: gix places a root
            // commit's lines only when nothing else is queued, and what is queued
            // depends on the lines asked for. Without merges both hold.
            let first = 1 + rng.below(total as usize) as u32;
            let last = first + rng.below((total - first + 3) as usize) as u32;
            let part = blame(&mut mem, at, Some([first, last]), BlameLimits::DEFAULT).unwrap();
            assert_blame_sound(&commits, at, &part, &format!("seed {seed} at {at} span"));
            for h in &part {
                assert!(first <= h.lines[0] && h.lines[1] <= last.min(total));
            }
            if commits.iter().all(|c| c.parents.len() < 2) {
                linear += 1;
                let covered: u32 = whole.iter().map(|h| h.lines[1] - h.lines[0] + 1).sum();
                assert_eq!(
                    covered, total,
                    "seed {seed} at {at}: no merges, every line placed"
                );
                let mut want = Vec::new();
                for h in &whole {
                    let (lo, hi) = (h.lines[0].max(first), h.lines[1].min(last.min(total)));
                    if lo <= hi {
                        want.push((lo, hi, h.commit as u32, h.source_first + (lo - h.lines[0])));
                    }
                }
                assert_eq!(
                    rows(&part),
                    want,
                    "seed {seed} at {at} lines [{first}, {last}]"
                );
            }
        }
    }
    assert!(
        linear > 50,
        "histories without merges were checked: {linear}"
    );
}

/// `blame_names_the_last_commit_per_line`, `blame_of_a_span_outside_the_file_is_an_argument_error`
/// and `blame_of_empty_and_unterminated_files` of the reference.
#[test]
fn blame_spans_and_errors() {
    let linear = || Mem::new(fixed_histories().swap_remove(0).1);
    let all = blame(&mut linear(), 2, None, BlameLimits::DEFAULT).unwrap();
    assert_eq!(rows(&all), [(1, 1, 0, 1), (2, 2, 1, 2), (3, 3, 0, 3)]);
    let one = blame(&mut linear(), 2, Some([2, 2]), BlameLimits::DEFAULT).unwrap();
    assert_eq!(rows(&one), [(2, 2, 1, 2)]);
    let clamped = blame(&mut linear(), 2, Some([2, 9]), BlameLimits::DEFAULT).unwrap();
    assert_eq!(
        rows(&clamped),
        [(2, 2, 1, 2), (3, 3, 0, 3)],
        "the span is cut at the last line"
    );
    for bad in [[3, 2], [0, 2]] {
        assert_eq!(
            blame(&mut linear(), 2, Some(bad), BlameLimits::DEFAULT),
            Err(BlameError::BadSpan)
        );
    }
    for bad in [[7, 9], [4, 4]] {
        assert_eq!(
            blame(&mut linear(), 2, Some(bad), BlameLimits::DEFAULT),
            Err(BlameError::PastEnd { total: 3 })
        );
    }
    assert_eq!(
        blame(&mut linear(), 2, Some([1, 3]), BlameLimits::DEFAULT)
            .unwrap()
            .len(),
        3
    );

    let commit = |parents: &[usize], time: i64, content: Option<&str>| TestCommit {
        parents: parents.to_vec(),
        time,
        content: content.map(|s| s.as_bytes().to_vec()),
    };
    let mut empty = Mem::new(vec![commit(&[], 1, Some("")), commit(&[0], 2, None)]);
    assert_eq!(blame(&mut empty, 0, None, BlameLimits::DEFAULT), Ok(vec![]));
    assert_eq!(
        blame(&mut empty, 0, Some([1, 1]), BlameLimits::DEFAULT),
        Err(BlameError::PastEnd { total: 0 })
    );
    assert_eq!(
        blame(&mut empty, 1, None, BlameLimits::DEFAULT),
        Err(BlameError::NotFound)
    );
    assert_eq!(
        blame(&mut empty, 9, None, BlameLimits::DEFAULT),
        Err(BlameError::History("no such commit"))
    );

    // A version that must be diffed is binary: refused, as gix refuses it.
    let mut binary = Mem::new(vec![
        commit(&[], 1, Some("a\0\n")),
        commit(&[0], 2, Some("a\nb\n")),
    ]);
    assert_eq!(
        blame(&mut binary, 1, None, BlameLimits::DEFAULT),
        Err(BlameError::Binary)
    );
    // Not diffed, not refused.
    assert_eq!(
        rows(&blame(&mut binary, 0, None, BlameLimits::DEFAULT).unwrap()),
        [(1, 1, 0, 1)]
    );

    let mut broken = linear();
    broken.broken = true;
    assert_eq!(
        blame(&mut broken, 2, None, BlameLimits::DEFAULT),
        Err(BlameError::History("unreadable"))
    );
}

/// `blame_stops_at_its_limit_on_work_and_marks_what_it_could_not_place`, in small.
#[test]
fn blame_stops_at_its_limits_and_marks_what_it_could_not_place() {
    let numbered =
        |prefix: &str, n: usize| -> String { (0..n).map(|i| format!("{prefix} {i}\n")).collect() };
    let new = numbered("new", 30);
    let commits = || {
        vec![
            TestCommit {
                parents: vec![],
                time: 100,
                content: Some(numbered("old", 30).into_bytes()),
            },
            TestCommit {
                parents: vec![0],
                time: 200,
                content: Some(new.clone().into_bytes()),
            },
            TestCommit {
                parents: vec![1],
                time: 300,
                content: Some(new.replacen("new 0\n", "first\n", 1).into_bytes()),
            },
        ]
    };
    let unlimited = blame(&mut Mem::new(commits()), 2, None, BlameLimits::DEFAULT).unwrap();
    assert_eq!(rows(&unlimited), [(1, 1, 2, 1), (2, 30, 1, 2)]);
    assert!(unlimited.iter().all(|h| !h.cut));
    assert_eq!(
        blame_since(&mut Mem::new(commits()), 2, BlameLimits::DEFAULT),
        Ok(None)
    );

    // 60 lines for the newest diff, 60 more for the one before: past 100 at commit 1.
    let limits = BlameLimits {
        max_diff_lines: 100,
        ..BlameLimits::DEFAULT
    };
    assert_eq!(
        blame_since(&mut Mem::new(commits()), 2, limits),
        Ok(Some(201))
    );
    let cut = blame(&mut Mem::new(commits()), 2, None, limits).unwrap();
    assert_eq!(rows(&cut), [(1, 1, 2, 1), (2, 30, 1, 2)]);
    assert_eq!(cut.iter().map(|h| h.cut).collect::<Vec<_>>(), [false, true]);

    // Past the limit at once: everything stays on the blamed commit, marked.
    let limits = BlameLimits {
        max_diff_lines: 59,
        ..BlameLimits::DEFAULT
    };
    assert_eq!(
        blame_since(&mut Mem::new(commits()), 2, limits),
        Ok(Some(301))
    );
    let cut = blame(&mut Mem::new(commits()), 2, Some([1, 5]), limits).unwrap();
    assert_eq!((rows(&cut), cut[0].cut), (vec![(1, 5, 2, 1)], true));

    // The commit limit: the third commit walked is past two.
    let limits = BlameLimits {
        max_commits: 2,
        ..BlameLimits::DEFAULT
    };
    assert_eq!(
        blame_since(&mut Mem::new(commits()), 2, limits),
        Ok(Some(101))
    );
    let cut = blame(&mut Mem::new(commits()), 2, None, limits).unwrap();
    assert_eq!(rows(&cut), [(1, 1, 2, 1), (2, 30, 1, 2)]);
    assert_eq!(
        cut.iter().map(|h| h.cut).collect::<Vec<_>>(),
        [false, false],
        "commit 1 is not older than the limit"
    );

    // This crate's own limit on work: no steps at all still gives an answer.
    let limits = BlameLimits {
        max_work: 0,
        ..BlameLimits::DEFAULT
    };
    let cut = blame(&mut Mem::new(commits()), 2, None, limits).unwrap();
    assert_eq!((rows(&cut), cut[0].cut), (vec![(1, 30, 2, 1)], true));
    // Enough for the first diff only: the rest is cut where it had got to.
    let mut exact = None;
    for max_work in (0..4000).step_by(20) {
        let limits = BlameLimits {
            max_work,
            ..BlameLimits::DEFAULT
        };
        let got = blame(&mut Mem::new(commits()), 2, None, limits).unwrap();
        assert_blame_sound(&commits(), 2, &got, "limited work");
        assert_eq!(
            got.iter().map(|h| h.lines[1] - h.lines[0] + 1).sum::<u32>(),
            30,
            "every line is placed"
        );
        if got.iter().all(|h| !h.cut) {
            exact = Some(max_work);
            assert_eq!(got, unlimited);
            break;
        }
    }
    assert!(exact.is_some(), "some finite work is enough");
}

#[test]
fn a_parent_with_the_same_content_costs_no_diff() {
    // Ten commits that do not touch the file, then the one that wrote it.
    let mut commits = vec![TestCommit {
        parents: vec![],
        time: 1,
        content: Some(b"a\nb\n".to_vec()),
    }];
    for i in 1..=10 {
        commits.push(TestCommit {
            parents: vec![i - 1],
            time: 1 + i as i64,
            content: Some(b"a\nb\n".to_vec()),
        });
    }
    let mut mem = Mem::new(commits);
    let got = blame(
        &mut mem,
        10,
        None,
        BlameLimits {
            max_diff_lines: 0,
            ..BlameLimits::DEFAULT
        },
    )
    .unwrap();
    assert_eq!((rows(&got), got[0].cut), (vec![(1, 2, 0, 1)], false));
    assert_eq!(mem.reads, 1, "only the blamed content was read");
}
