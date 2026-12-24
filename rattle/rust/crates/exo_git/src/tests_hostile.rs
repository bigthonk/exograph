//! Repositories no git would write: built from parts with `testkit` and written with
//! plain file writes, so nothing here starts a process. Every case must end in an
//! error (or in the right bytes), never in a panic, a hang or a large allocation.

use exo_inflate::compress_to_vec;

use crate::git_bytes;
use crate::testkit::{
    Entry, Op, TempDir, build_pack, commit_bytes, delta, loose_file, tree_bytes, write_repo,
};
use crate::*;

fn blob_id(body: &[u8]) -> Oid {
    hash_object(Kind::Blob, body)
}

fn fake_id(n: u8) -> Oid {
    Oid::from_bytes(&[n; 20]).unwrap()
}

/// A repository holding the embedded pack that git wrote.
fn embedded(tag: &str) -> TempDir {
    let tmp = TempDir::new(tag);
    let head = Oid::from_hex(git_bytes::HEAD).unwrap();
    write_repo(
        &tmp.0,
        &[(
            git_bytes::bytes(git_bytes::PACK),
            git_bytes::bytes(git_bytes::IDX),
        )],
        &[],
        Some(head),
    );
    std::fs::write(tmp.0.join("packed-refs"), git_bytes::PACKED_REFS).unwrap();
    tmp
}

/// A tag that moves leaves `packed-refs` as long as it was, and a tool that copies a
/// mirror gives it the time it had. An open repository sees the move all the same, also
/// when the system gives the file the very stamp it had: two writes in one tick.
#[test]
fn a_packed_ref_that_moved_is_seen_when_the_file_keeps_its_length_and_time() {
    let tmp = embedded("packed-stamp");
    let path = tmp.0.join("packed-refs");
    let mut repo = Repo::open(&tmp.0).unwrap();
    let tag = |repo: &mut Repo| repo.read_ref("refs/tags/v1").unwrap();
    let id = |digit: char| {
        Some(RefValue::Direct(
            Oid::from_hex(&digit.to_string().repeat(40)).unwrap(),
        ))
    };
    let was = "21505f082884c309fef63152ec6ab4d01c126c98";
    // Ahead of the clock, so that the stamp is not settled however long the test takes.
    let ahead = std::time::SystemTime::now() + std::time::Duration::from_secs(3600);
    std::fs::File::options()
        .write(true)
        .open(&path)
        .unwrap()
        .set_modified(ahead)
        .unwrap();
    let time = std::fs::metadata(&path).unwrap().modified().unwrap();
    let edit = |digit: char| {
        let text = git_bytes::PACKED_REFS.replace(was, &digit.to_string().repeat(40));
        assert_eq!(text.len(), git_bytes::PACKED_REFS.len());
        std::fs::write(&path, text).unwrap();
        let file = std::fs::File::options().write(true).open(&path).unwrap();
        file.set_modified(time).unwrap();
        let meta = std::fs::metadata(&path).unwrap();
        assert_eq!(meta.modified().unwrap(), time);
        FileStamp::of(&meta)
    };

    assert_eq!(
        tag(&mut repo),
        Some(RefValue::Direct(Oid::from_hex(was).unwrap()))
    );
    edit('1');
    assert_eq!(tag(&mut repo), id('1'));
    // The next write lands in the same tick.
    let stamp = edit('2');
    repo.packed.as_mut().unwrap().stamp = stamp;
    assert_eq!(tag(&mut repo), id('2'));
    // Nothing is held once the stamp answers for the bytes, and nothing is read again.
    repo.packed.as_mut().unwrap().unsettled = None;
    let stamp = edit('3');
    repo.packed.as_mut().unwrap().stamp = stamp;
    assert_eq!(tag(&mut repo), id('2'), "the file was read again");
    // Another file in its place is told by its inode, whatever the times.
    std::fs::rename(&path, tmp.0.join("aside")).unwrap();
    edit('4');
    assert_eq!(tag(&mut repo), id('4'));
    // A time that lies ahead of the clock is waited for no longer than `OWN_WAIT_SECONDS`.
    for waited in [0, OWN_WAIT_SECONDS] {
        assert!(repo.packed.as_ref().unwrap().unsettled.is_some());
        let since = std::time::Instant::now()
            .checked_sub(std::time::Duration::from_secs(waited))
            .unwrap();
        repo.packed.as_mut().unwrap().since = since;
        assert_eq!(tag(&mut repo), id('4'));
    }
    assert!(repo.packed.as_ref().unwrap().unsettled.is_none());
}

/// A stamp answers for the bytes only when both times are whole seconds old.
#[test]
fn a_stamp_is_settled_once_its_times_are_old() {
    let stamp = |modified: i64, changed: i64| FileStamp {
        len: 1,
        modified: (modified, 999_999_999),
        changed: (changed, 0),
        device: 1,
        inode: 1,
    };
    for (modified, changed, now, settled) in [
        (100, 100, 100 + SETTLE_SECONDS, false),
        (100, 100, 101 + SETTLE_SECONDS, true),
        // A time put back, and one that lies ahead of the clock.
        (5, 100, 100 + SETTLE_SECONDS, false),
        (900, 100, 200, false),
        // No clock to compare with.
        (100, 100, i64::MIN, false),
        (i64::MAX, 0, i64::MAX, false),
    ] {
        assert_eq!(
            stamp(modified, changed).is_settled(now),
            settled,
            "{modified} {changed} {now}"
        );
    }
}

#[test]
fn the_embedded_pack_reads_from_disk_without_git() {
    let tmp = embedded("embedded");
    let mut repo = Repo::open(&tmp.0).unwrap();
    for (hex, kind, size) in git_bytes::OBJECTS {
        let id = Oid::from_hex(hex).unwrap();
        assert_eq!(
            repo.object_header(&id).unwrap().unwrap(),
            (Kind::from_name(kind.as_bytes()).unwrap(), size)
        );
        let (k, data) = repo.read_object_verified(&id).unwrap();
        assert_eq!((k.name(), data.len() as u64), (kind, size));
    }
    let head = Oid::from_hex(git_bytes::HEAD).unwrap();
    let first = Oid::from_hex(git_bytes::FIRST).unwrap();
    assert_eq!(
        repo.resolve_ref("HEAD").unwrap(),
        ("refs/heads/main".to_string(), head)
    );
    assert_eq!(
        repo.resolve_ref("v1").unwrap(),
        ("refs/tags/v1".to_string(), first)
    );
    assert_eq!(repo.rev_parse("HEAD~1").unwrap(), first);
    assert_eq!(
        repo.rev_parse("v1^{tree}").unwrap().to_hex(),
        "dcc0dfd861f5a4ac9b816be1b351c32156655268"
    );
    assert_eq!(repo.resolve_rev("f045514").unwrap(), head);
    let files: Vec<(Vec<u8>, String)> = repo
        .list_files(&head)
        .unwrap()
        .entries
        .into_iter()
        .map(|e| (e.path, e.oid.to_hex()))
        .collect();
    assert_eq!(
        files,
        [
            (
                b"dir/hello.txt".to_vec(),
                "ce013625030ba8dba906f756967f9e9ca394464a".to_string()
            ),
            (b"notes.txt".to_vec(), git_bytes::NOTES_BASE.to_string()),
        ]
    );
    let changes = repo.changes(&head, false).unwrap();
    assert_eq!(changes.len(), 1);
    assert_eq!(
        (changes[0].path.as_slice(), changes[0].status),
        (&b"notes.txt"[..], ChangeStatus::Modified)
    );
    assert_eq!(changes[0].old.unwrap().to_hex(), git_bytes::NOTES_DELTA);
    let root = repo.changes(&first, false).unwrap();
    assert_eq!(
        root.iter().map(|c| c.status.letter()).collect::<Vec<_>>(),
        ["A", "A"]
    );
    assert_eq!(
        repo.first_parent_chain(&head, None, 10).unwrap().commits,
        [head, first]
    );
    assert_eq!(
        repo.ancestry(&[head], &[first], 10).unwrap().commits,
        [head]
    );
    assert!(repo.is_ancestor(&first, &head, 10).unwrap());
    assert!(!repo.is_ancestor(&head, &first, 10).unwrap());
    assert_eq!(
        repo.list_refs("refs/").unwrap(),
        [
            ("refs/heads/main".to_string(), head),
            (
                "refs/tags/v1".to_string(),
                Oid::from_hex(git_bytes::TAG).unwrap()
            )
        ]
    );
}

#[test]
fn built_packs_with_every_kind_of_delta_read_back() {
    let base: Vec<u8> = (0..3000u32).map(|i| (i % 253) as u8).collect();
    let mut second = base[100..2100].to_vec();
    second.extend_from_slice(b"tail");
    let d1 = delta(3000, 2004, &[Op::Copy(100, 2000), Op::Insert(b"tail")]);
    let mut third = b"head".to_vec();
    third.extend_from_slice(&second[1000..2004]);
    let d2 = delta(2004, 1008, &[Op::Insert(b"head"), Op::Copy(1000, 1004)]);
    let fourth = third[..8].to_vec();
    let d3 = delta(1008, 8, &[Op::Copy(0, 8)]);
    let loose_body = b"a loose base, for a delta in a pack\n".to_vec();
    let fifth = loose_body[2..7].to_vec();
    let d4 = delta(loose_body.len() as u64, 5, &[Op::Copy(2, 5)]);
    let sixth = fourth[4..].to_vec();
    let d5 = delta(8, 4, &[Op::Copy(4, 4)]);
    let pack_a = build_pack(
        &[
            (blob_id(&base), Entry::Whole(Kind::Blob, base.clone())),
            (blob_id(&second), Entry::Ofs { base: 0, delta: d1 }),
            (
                blob_id(&third),
                Entry::Ref {
                    base: blob_id(&second),
                    delta: d2,
                },
            ),
            (blob_id(&fourth), Entry::Ofs { base: 2, delta: d3 }),
        ],
        false,
    );
    // A second pack, with all offsets in the 64-bit table, whose deltas have their
    // bases in the first pack and in a loose object.
    let pack_b = build_pack(
        &[
            (
                blob_id(&fifth),
                Entry::Ref {
                    base: blob_id(&loose_body),
                    delta: d4,
                },
            ),
            (
                blob_id(&sixth),
                Entry::Ref {
                    base: blob_id(&fourth),
                    delta: d5,
                },
            ),
        ],
        true,
    );
    let tmp = TempDir::new("built");
    write_repo(
        &tmp.0,
        &[pack_a, pack_b],
        &[(blob_id(&loose_body), loose_file(Kind::Blob, &loose_body))],
        None,
    );
    for cache_entries in [0, 64] {
        let mut limits = Limits::DEFAULT;
        limits.cache_entries = cache_entries;
        let mut repo = Repo::open_with(&tmp.0, limits).unwrap();
        assert_eq!(repo.odb().pack_count(), 2);
        for round in 0..2 {
            for body in [&base, &second, &third, &fourth, &fifth, &sixth, &loose_body] {
                let id = blob_id(body);
                assert_eq!(
                    repo.object_header(&id).unwrap(),
                    Some((Kind::Blob, body.len() as u64)),
                    "round {round}"
                );
                assert_eq!(&repo.read_object_verified(&id).unwrap().1, body);
                assert_eq!(repo.blob_size(&id).unwrap(), body.len() as u64);
            }
        }
        // The sixth sits on four deltas; a limit of three refuses it and nothing else.
        limits.max_delta_depth = 3;
        let mut repo = Repo::open_with(&tmp.0, limits).unwrap();
        assert!(matches!(repo.blob(&blob_id(&sixth)), Err(Error::Limit(_))));
        assert!(matches!(
            repo.object_header(&blob_id(&sixth)),
            Err(Error::Limit(_))
        ));
        assert_eq!(repo.blob(&blob_id(&fourth)).unwrap(), fourth);
        limits.max_delta_depth = 4096;
        limits.max_chain_bytes = 20;
        let mut repo = Repo::open_with(&tmp.0, limits).unwrap();
        assert!(matches!(
            repo.blob(&blob_id(&sixth)),
            Err(Error::TooLarge(_))
        ));
    }
}

#[test]
fn delta_cycles_end_at_the_depth_limit() {
    let (a, b, c) = (fake_id(0xa1), fake_id(0xb2), fake_id(0xc3));
    let d = delta(4, 4, &[Op::Copy(0, 4)]);
    let pack = build_pack(
        &[
            (
                a,
                Entry::Ref {
                    base: b,
                    delta: d.clone(),
                },
            ),
            (
                b,
                Entry::Ref {
                    base: a,
                    delta: d.clone(),
                },
            ),
            (
                c,
                Entry::Ref {
                    base: c,
                    delta: d.clone(),
                },
            ),
        ],
        false,
    );
    let tmp = TempDir::new("cycle");
    write_repo(&tmp.0, &[pack], &[], None);
    let mut repo = Repo::open(&tmp.0).unwrap();
    for id in [a, b, c] {
        assert!(
            matches!(repo.read_object(&id), Err(Error::Limit(_))),
            "{id}"
        );
        assert!(
            matches!(repo.object_header(&id), Err(Error::Limit(_))),
            "{id}"
        );
        assert!(!repo.has_commit(&id));
    }
    // A delta whose base is nowhere.
    let pack = build_pack(&[(a, Entry::Ref { base: b, delta: d })], false);
    let tmp = TempDir::new("orphan");
    write_repo(&tmp.0, &[pack], &[], None);
    let mut repo = Repo::open(&tmp.0).unwrap();
    assert!(matches!(repo.read_object(&a), Err(Error::Corrupt(_))));
    assert!(matches!(repo.read_object(&b), Err(Error::NotFound(_))));
}

#[test]
fn deltas_that_lie_are_refused() {
    let base = b"0123456789".to_vec();
    let cases: Vec<(Entry, &str)> = vec![
        (
            Entry::Ofs {
                base: 0,
                delta: delta(10, 5, &[Op::Copy(8, 5)]),
            },
            "a copy past the base",
        ),
        (
            Entry::Ofs {
                base: 0,
                delta: delta(10, 5, &[Op::Copy(1 << 31, 5)]),
            },
            "a copy from far away",
        ),
        (
            Entry::Ofs {
                base: 0,
                delta: delta(11, 5, &[Op::Copy(0, 5)]),
            },
            "the wrong base size",
        ),
        (
            Entry::Ofs {
                base: 0,
                delta: delta(10, 6, &[Op::Copy(0, 5)]),
            },
            "the wrong result size",
        ),
        (
            Entry::Ofs {
                base: 0,
                delta: vec![10, 5, 0],
            },
            "the reserved instruction",
        ),
        (
            Entry::Ofs {
                base: 0,
                delta: vec![],
            },
            "an empty delta",
        ),
        // An OFS_DELTA whose distance leads before the pack, and into the middle of
        // the base entry.
        (
            Entry::Raw {
                code: 6,
                size: 3,
                extra: vec![0xff, 0x7f],
                stream: compress_to_vec(&[10, 1, 0x90], 6),
            },
            "a base before the pack",
        ),
        (
            Entry::Raw {
                code: 6,
                size: 4,
                extra: vec![5],
                stream: compress_to_vec(&delta(10, 1, &[Op::Copy(0, 1)]), 6),
            },
            "a base inside another entry",
        ),
        // Type codes that mean nothing.
        (
            Entry::Raw {
                code: 0,
                size: 1,
                extra: vec![],
                stream: compress_to_vec(b"x", 6),
            },
            "type 0",
        ),
        (
            Entry::Raw {
                code: 5,
                size: 1,
                extra: vec![],
                stream: compress_to_vec(b"x", 6),
            },
            "type 5",
        ),
        // Sizes that are not the data's.
        (
            Entry::Raw {
                code: 3,
                size: 5,
                extra: vec![],
                stream: compress_to_vec(b"four", 6),
            },
            "less data than declared",
        ),
        (
            Entry::Raw {
                code: 3,
                size: 3,
                extra: vec![],
                stream: compress_to_vec(b"four", 6),
            },
            "more data than declared",
        ),
        (
            Entry::Raw {
                code: 3,
                size: 4,
                extra: vec![],
                stream: b"not zlib at all".to_vec(),
            },
            "no zlib stream",
        ),
        (
            Entry::Raw {
                code: 3,
                size: 4,
                extra: vec![],
                stream: vec![],
            },
            "no data",
        ),
    ];
    for (entry, why) in cases {
        let target = fake_id(0x77);
        let pack = build_pack(
            &[
                (blob_id(&base), Entry::Whole(Kind::Blob, base.clone())),
                (target, entry),
            ],
            false,
        );
        let tmp = TempDir::new("lies");
        write_repo(&tmp.0, &[pack], &[], None);
        let mut repo = Repo::open(&tmp.0).unwrap();
        assert!(
            matches!(repo.read_object(&target), Err(Error::Corrupt(_))),
            "{why}: {:?}",
            repo.read_object(&target)
        );
        let _ = repo.object_header(&target);
        assert_eq!(
            repo.blob(&blob_id(&base)).unwrap(),
            base,
            "{why}: the sound entry beside it still reads"
        );
    }
}

#[test]
fn absurd_declared_sizes_allocate_nothing() {
    let base = b"0123456789".to_vec();
    let huge_result = {
        let mut d = vec![10];
        d.extend_from_slice(&[0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f]); // 2^49 - 1
        d.push(0x90);
        d.push(5);
        d
    };
    let cases: Vec<(Entry, &str)> = vec![
        (
            Entry::Raw {
                code: 3,
                size: 1 << 50,
                extra: vec![],
                stream: compress_to_vec(b"tiny", 6),
            },
            "a blob of 2^50 bytes",
        ),
        (
            Entry::Raw {
                code: 3,
                size: (1 << 60) - 1,
                extra: vec![],
                stream: compress_to_vec(b"tiny", 6),
            },
            "a blob of 2^60 bytes",
        ),
        (
            Entry::Raw {
                code: 6,
                size: 1 << 45,
                extra: vec![20],
                stream: compress_to_vec(b"tiny", 6),
            },
            "a delta of 2^45 bytes",
        ),
        (
            Entry::Ofs {
                base: 0,
                delta: huge_result,
            },
            "a delta that declares a result of 2^49 bytes",
        ),
    ];
    for (entry, why) in cases {
        let target = fake_id(0x55);
        let pack = build_pack(
            &[
                (blob_id(&base), Entry::Whole(Kind::Blob, base.clone())),
                (target, entry),
            ],
            false,
        );
        let tmp = TempDir::new("absurd");
        write_repo(&tmp.0, &[pack], &[], None);
        let mut repo = Repo::open(&tmp.0).unwrap();
        assert!(
            matches!(repo.read_object(&target), Err(Error::TooLarge(_))),
            "{why}: {:?}",
            repo.read_object(&target)
        );
    }
    // Loose objects: a header that declares what is not there, and one too large.
    let tmp = TempDir::new("absurd-loose");
    let (a, b, c, d) = (fake_id(1), fake_id(2), fake_id(3), fake_id(4));
    write_repo(
        &tmp.0,
        &[],
        &[
            (a, compress_to_vec(b"blob 99999999999999999999\0x", 6)),
            (b, compress_to_vec(b"blob 1000000000000\0x", 6)),
            (c, b"not zlib".to_vec()),
            (d, loose_file(Kind::Blob, &vec![7u8; 5000])),
        ],
        None,
    );
    let mut limits = Limits::DEFAULT;
    limits.max_object_bytes = 4000;
    let mut repo = Repo::open_with(&tmp.0, limits).unwrap();
    assert!(matches!(repo.read_object(&a), Err(Error::Corrupt(_))));
    assert!(matches!(repo.read_object(&b), Err(Error::Corrupt(_))));
    assert!(matches!(repo.read_object(&c), Err(Error::Corrupt(_))));
    assert!(matches!(repo.read_object(&d), Err(Error::TooLarge(_))));
    assert!(matches!(
        repo.read_object_verified(&d),
        Err(Error::TooLarge(_))
    ));
    // A sound object stored under another object's name is caught by hashing.
    let tmp = TempDir::new("misnamed");
    write_repo(
        &tmp.0,
        &[],
        &[(a, loose_file(Kind::Blob, b"honest\n"))],
        None,
    );
    let mut repo = Repo::open(&tmp.0).unwrap();
    assert_eq!(repo.read_object(&a).unwrap().1, b"honest\n");
    assert!(matches!(
        repo.read_object_verified(&a),
        Err(Error::Corrupt(_))
    ));
}

#[test]
fn truncated_packs_and_offsets_past_the_end() {
    let pack = git_bytes::bytes(git_bytes::PACK);
    let idx = git_bytes::bytes(git_bytes::IDX);
    let ids: Vec<Oid> = git_bytes::OBJECTS
        .iter()
        .map(|o| Oid::from_hex(o.0).unwrap())
        .collect();
    // The pack cut at every length: each object is an error or exactly right.
    let mut refused = 0;
    for cut in 0..pack.len() {
        let tmp = TempDir::new("cut");
        write_repo(&tmp.0, &[(pack[..cut].to_vec(), idx.clone())], &[], None);
        let mut repo = Repo::open(&tmp.0).unwrap();
        for id in &ids {
            match repo.read_object_verified(id) {
                Ok(_) => {}
                Err(Error::Corrupt(_)) => refused += 1,
                Err(e) => panic!("cut at {cut}: {e}"),
            }
            let _ = repo.object_header(id);
        }
    }
    assert!(refused > 9 * 800, "{refused}");
    // An empty pack file, and none at all beside the index.
    let tmp = TempDir::new("no-pack");
    write_repo(&tmp.0, &[(Vec::new(), idx.clone())], &[], None);
    assert!(matches!(
        Repo::open(&tmp.0).unwrap().read_object(&ids[0]),
        Err(Error::Corrupt(_))
    ));
    std::fs::remove_file(tmp.0.join(format!("objects/pack/pack-{:040}.pack", 0))).unwrap();
    let mut repo = Repo::open(&tmp.0).unwrap();
    assert_eq!(
        repo.odb().pack_count(),
        0,
        "an index without its pack is no pack"
    );
    assert!(matches!(repo.read_object(&ids[0]), Err(Error::NotFound(_))));

    // An index whose offsets point past the pack, at its trailer, and into its header.
    let offsets_at = 1032 + 9 * 24;
    for (bytes, why) in [
        ([0x7f, 0xff, 0xff, 0xff], "far past the end"),
        ([0, 0, 0x03, 0x60], "past the end"),
        ([0, 0, 0x03, 0x55], "in the trailer"),
        ([0, 0, 0, 4], "in the header"),
    ] {
        let mut bad = idx.clone();
        bad[offsets_at..offsets_at + 4].copy_from_slice(&bytes);
        let tmp = TempDir::new("offsets");
        write_repo(&tmp.0, &[(pack.clone(), bad)], &[], None);
        let mut repo = Repo::open(&tmp.0).unwrap();
        for id in &ids {
            assert!(
                matches!(repo.read_object(id), Err(Error::Corrupt(_))),
                "{why}"
            );
        }
    }
    // An index for another pack: the object counts differ.
    let other = build_pack(
        &[(blob_id(b"x"), Entry::Whole(Kind::Blob, b"x".to_vec()))],
        false,
    );
    let tmp = TempDir::new("mismatch");
    write_repo(&tmp.0, &[(other.0, idx.clone())], &[], None);
    assert!(matches!(
        Repo::open(&tmp.0).unwrap().read_object(&ids[0]),
        Err(Error::Corrupt(_))
    ));
    // Bad fanouts are refused when the repository is opened.
    for (at, value) in [
        (8 + 4 * 0x30 + 3, 9u8),
        (8 + 4 * 255 + 3, 200),
        (8 + 4 * 255, 0xff),
        (3, 0),
        (7, 1),
    ] {
        let mut bad = idx.clone();
        bad[at] = value;
        let tmp = TempDir::new("fanout");
        write_repo(&tmp.0, &[(pack.clone(), bad)], &[], None);
        assert!(
            matches!(
                Repo::open(&tmp.0),
                Err(Error::Corrupt(_) | Error::Unsupported(_))
            ),
            "byte {at}"
        );
    }
    // Limits on the index and on the number of packs.
    let tmp = embedded("index-limit");
    let mut limits = Limits::DEFAULT;
    limits.max_index_bytes = 1000;
    assert!(matches!(
        Repo::open_with(&tmp.0, limits),
        Err(Error::TooLarge(_))
    ));
    limits = Limits::DEFAULT;
    limits.max_packs = 0;
    assert!(matches!(
        Repo::open_with(&tmp.0, limits),
        Err(Error::Limit(_))
    ));
}

/// A small generator, so that the damage below is the same on every run.
struct Lcg(u64);

impl Lcg {
    fn next(&mut self) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.0 >> 33
    }
}

#[test]
fn every_single_damaged_byte_is_an_error_or_harmless() {
    let pack = git_bytes::bytes(git_bytes::PACK);
    let idx = git_bytes::bytes(git_bytes::IDX);
    let ids: Vec<Oid> = git_bytes::OBJECTS
        .iter()
        .map(|o| Oid::from_hex(o.0).unwrap())
        .collect();
    let tmp = TempDir::new("damage");
    write_repo(&tmp.0, &[(pack.clone(), idx.clone())], &[], None);
    let pack_path = tmp.0.join(format!("objects/pack/pack-{:040}.pack", 0));
    let idx_path = tmp.0.join(format!("objects/pack/pack-{:040}.idx", 0));
    let mut wrong = 0;
    let mut check = |what: &str, at: usize| {
        let Ok(mut repo) = Repo::open(&tmp.0) else {
            return;
        };
        for (id, row) in ids.iter().zip(git_bytes::OBJECTS) {
            // With the id checked by hashing, a read is right or an error.
            if let Ok((kind, data)) = repo.read_object_verified(id) {
                assert_eq!(
                    (kind.name(), data.len() as u64),
                    (row.1, row.2),
                    "{what} byte {at}"
                );
            }
            let _ = repo.object_header(id);
            let _ = repo.find_prefix(&Prefix::from_hex(&row.0[..6]).unwrap());
        }
        let head = ids[8];
        let _ = repo.list_files(&head);
        let _ = repo.changes(&head, false);
        let _ = repo.ancestry(&[head], &[], 100);
        let _ = repo.rev_parse("HEAD~1^{tree}");
        wrong += 1;
    };
    for at in 0..pack.len() {
        for flip in [0xffu8, 0x01, 0x80] {
            let mut bad = pack.clone();
            bad[at] ^= flip;
            std::fs::write(&pack_path, &bad).unwrap();
            check("pack", at);
        }
    }
    std::fs::write(&pack_path, &pack).unwrap();
    for at in 0..idx.len() {
        for flip in [0xffu8, 0x01] {
            let mut bad = idx.clone();
            bad[at] ^= flip;
            std::fs::write(&idx_path, &bad).unwrap();
            check("index", at);
        }
    }
    assert!(wrong > 1000);
}

#[test]
fn parsers_take_any_bytes() {
    let pack = git_bytes::bytes(git_bytes::PACK);
    let idx = git_bytes::bytes(git_bytes::IDX);
    let commit = b"tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904\nparent 1111111111111111111111111111111111111111\nauthor A <a@b> 1 +0100\ncommitter C <c@d> 2 -0100\ngpgsig x\n y\n\nmessage\n".to_vec();
    let tag = b"object 4b825dc642cb6eb9a060e54bf8d69288fbee4904\ntype commit\ntag v1\ntagger T <t@x> 5 +0000\n\nm\n".to_vec();
    let tree = tree_bytes(&[
        ("100644", b"a", fake_id(1)),
        ("40000", b"b", fake_id(2)),
        ("120000", b"c", fake_id(3)),
    ]);
    let d = delta(
        43,
        22,
        &[
            Op::Copy(4, 5),
            Op::Insert(b" red"),
            Op::Copy(15, 4),
            Op::Insert(b" and "),
            Op::Copy(40, 3),
            Op::Insert(b"!"),
        ],
    );
    let base = b"the quick brown fox jumps over the lazy dog";
    let packed = git_bytes::PACKED_REFS.as_bytes().to_vec();
    let mut rng = Lcg(0x5eed);
    let seeds: [&[u8]; 7] = [&commit, &tag, &tree, &d, &packed, &pack, &idx];
    for seed in seeds {
        for round in 0..4000 {
            let mut bytes = seed.to_vec();
            let changes = 1 + rng.next() % 4;
            for _ in 0..changes {
                if bytes.is_empty() {
                    break;
                }
                let at = (rng.next() as usize) % bytes.len();
                match rng.next() % 4 {
                    0 => bytes[at] = rng.next() as u8,
                    1 => bytes.truncate(at),
                    2 => bytes.insert(at, rng.next() as u8),
                    _ => bytes[at] ^= 1 << (rng.next() % 8),
                }
            }
            if round % 7 == 0 {
                bytes = (0..rng.next() % 64).map(|_| rng.next() as u8).collect();
            }
            let _ = parse_commit(&bytes).map(|c| (c.author(), c.committer(), c.time()));
            let _ = parse_tag(&bytes);
            let _ = parse_tree(&bytes, HashKind::Sha1);
            let _ = parse_tree(&bytes, HashKind::Sha256);
            let _ = parse_signature(&bytes);
            let _ = parse_loose(&bytes);
            let _ = parse_ref_file(&bytes);
            let _ = parse_packed_refs(&bytes);
            let _ = parse_pack_header(&bytes);
            let _ = parse_entry_header(&bytes, HashKind::Sha1);
            let _ = parse_entry_header(&bytes, HashKind::Sha256);
            let _ = delta_sizes(&bytes);
            if let Ok(out) = apply_delta(base, &bytes, 1 << 16) {
                assert!(out.len() <= 1 << 16);
            }
            if let Ok(text) = std::str::from_utf8(&bytes) {
                let _ = is_safe_ref_name(text);
                let _ = ref_candidates(text);
                let _ = Prefix::from_hex(text);
                let _ = Oid::from_hex(text);
            }
            if let Ok(index) = Index::parse(bytes.clone(), HashKind::Sha1) {
                let _ = index.sorted_offsets(849);
                let mut found = Vec::new();
                for (hex, _, _) in git_bytes::OBJECTS {
                    let _ = index.find(&Oid::from_hex(hex).unwrap());
                    index.find_prefix(&Prefix::from_hex(&hex[..5]).unwrap(), &mut found, 4);
                }
                let mut i = 0;
                while i < index.count().min(16) {
                    let _ = (index.oid_at(i), index.crc_at(i), index.offset_at(i));
                    i += 1;
                }
                let _ = index.pack_checksum();
            }
        }
    }
}

/// Writes loose objects and returns their ids.
fn loose(kind: Kind, body: &[u8]) -> (Oid, Vec<u8>) {
    (hash_object(kind, body), loose_file(kind, body))
}

#[test]
fn hostile_trees_are_bounded_and_counted() {
    let blob = loose(Kind::Blob, b"x\n");
    // A tree with names git never writes, a path listed twice, and no order.
    let inner = loose(Kind::Tree, &tree_bytes(&[("100644", b"f", blob.0)]));
    let odd = loose(
        Kind::Tree,
        &tree_bytes(&[
            ("100644", b"z", blob.0),
            ("100644", b"", blob.0),
            ("100644", b".", blob.0),
            ("40000", b"..", inner.0),
            ("100644", b"a/b", blob.0),
            ("40000", b"d", inner.0),
            ("100755", b"z", blob.0),
            ("100644", b"a", blob.0),
            ("100644", b"d", blob.0),
        ]),
    );
    let c1 = loose(Kind::Commit, &commit_bytes(&odd.0, &[], 100, "odd"));
    let tmp = TempDir::new("odd-tree");
    write_repo(
        &tmp.0,
        &[],
        &[blob.clone(), inner.clone(), odd.clone(), c1.clone()],
        Some(c1.0),
    );
    let mut repo = Repo::open(&tmp.0).unwrap();
    let listing = repo.list_files(&c1.0).unwrap();
    let paths: Vec<(&[u8], u32)> = listing
        .entries
        .iter()
        .map(|e| (e.path.as_slice(), e.mode))
        .collect();
    assert_eq!(
        paths,
        [
            (&b"a"[..], 0o100644),
            (b"d", 0o100644),
            (b"d/f", 0o100644),
            (b"z", 0o100644)
        ]
    );
    assert_eq!(
        listing.skipped_malformed, 5,
        "four bad names and the second `z`"
    );
    let changes = repo.changes(&c1.0, false).unwrap();
    let rows: Vec<(&[u8], Option<u32>)> = changes
        .iter()
        .map(|c| (c.path.as_slice(), c.new_mode))
        .collect();
    assert_eq!(
        rows,
        [
            (&b"a"[..], Some(0o100644)),
            (b"d", Some(0o100644)),
            (b"z", Some(0o100755))
        ],
        "one row per name, the last stored"
    );
    assert!(
        repo.entry_at(&c1.0, b"../f").unwrap().is_some(),
        "a lookup finds what the tree holds, sound or not"
    );

    // Directories nested 3000 deep: refused by depth, not by the stack.
    let mut objects = vec![blob.clone()];
    let mut tree = loose(Kind::Tree, &tree_bytes(&[("100644", b"leaf", blob.0)]));
    for _ in 0..3000 {
        objects.push(tree.clone());
        tree = loose(Kind::Tree, &tree_bytes(&[("40000", b"d", tree.0)]));
    }
    objects.push(tree.clone());
    let deep = loose(Kind::Commit, &commit_bytes(&tree.0, &[], 100, "deep"));
    objects.push(deep.clone());
    let tmp = TempDir::new("deep-tree");
    write_repo(&tmp.0, &[], &objects, Some(deep.0));
    let mut repo = Repo::open(&tmp.0).unwrap();
    assert!(matches!(repo.list_files(&deep.0), Err(Error::Limit(_))));
    assert!(matches!(repo.changes(&deep.0, false), Err(Error::Limit(_))));
    let mut limits = Limits::DEFAULT;
    limits.max_tree_depth = 5000;
    let mut repo = Repo::open_with(&tmp.0, limits).unwrap();
    let listing = repo.list_files(&deep.0).unwrap();
    assert_eq!(listing.entries.len(), 1);
    assert_eq!(listing.entries[0].path.len(), 3000 * 2 + 4);
    let path = listing.entries[0].path.clone();
    assert_eq!(repo.entry_at(&deep.0, &path).unwrap().unwrap().oid, blob.0);

    // A "git bomb": ten levels of ten names for one subtree, 10^10 files in 11 objects.
    let mut objects = vec![blob.clone()];
    let mut level = loose(Kind::Tree, &tree_bytes(&[("100644", b"f", blob.0)]));
    for _ in 0..10 {
        objects.push(level.clone());
        let names: Vec<Vec<u8>> = (0..10).map(|i| format!("d{i}").into_bytes()).collect();
        let rows: Vec<(&str, &[u8], Oid)> = names
            .iter()
            .map(|n| ("40000", n.as_slice(), level.0))
            .collect();
        level = loose(Kind::Tree, &tree_bytes(&rows));
    }
    objects.push(level.clone());
    let bomb = loose(Kind::Commit, &commit_bytes(&level.0, &[], 100, "bomb"));
    let calm = loose(Kind::Commit, &commit_bytes(&inner.0, &[], 50, "calm"));
    objects.extend([bomb.clone(), calm.clone(), inner.clone()]);
    let tmp = TempDir::new("bomb");
    write_repo(&tmp.0, &[], &objects, Some(bomb.0));
    let mut limits = Limits::DEFAULT;
    limits.max_tree_entries = 20_000;
    let mut repo = Repo::open_with(&tmp.0, limits).unwrap();
    assert!(matches!(repo.list_files(&bomb.0), Err(Error::TooLarge(_))));
    assert!(matches!(
        repo.changes(&bomb.0, false),
        Err(Error::TooLarge(_))
    ));
    assert!(matches!(
        repo.diff_commits(Some(&bomb.0), &calm.0, false),
        Err(Error::TooLarge(_))
    ));
    assert!(
        repo.diff_commits(Some(&bomb.0), &bomb.0, false)
            .unwrap()
            .is_empty(),
        "equal trees are not read"
    );
    assert_eq!(
        repo.entry_at(&bomb.0, b"d1/d2/d3/d4/d5/d6/d7/d8/d9/d0/f")
            .unwrap()
            .unwrap()
            .oid,
        blob.0
    );
}

#[test]
fn hostile_histories_and_refs_are_bounded() {
    let blob = loose(Kind::Blob, b"x\n");
    let tree = loose(Kind::Tree, &tree_bytes(&[("100644", b"f", blob.0)]));
    // A commit whose parent is missing, one whose parent is a blob, one with no tree
    // object, and a tag that tags itself in a ring of two.
    let missing = fake_id(0xee);
    let orphan = loose(
        Kind::Commit,
        &commit_bytes(&tree.0, &[missing], 300, "orphan"),
    );
    let confused = loose(
        Kind::Commit,
        &commit_bytes(&tree.0, &[blob.0], 200, "confused"),
    );
    let treeless = loose(Kind::Commit, &commit_bytes(&missing, &[], 100, "treeless"));
    let garbage = loose(Kind::Commit, b"not a commit at all");
    let (ring_a, ring_b) = (fake_id(0x0a), fake_id(0x0b));
    let tag_a = format!("object {ring_b}\ntype tag\ntag a\n\nring\n");
    let tag_b = format!("object {ring_a}\ntype tag\ntag b\n\nring\n");
    let tmp = TempDir::new("histories");
    write_repo(
        &tmp.0,
        &[],
        &[
            blob.clone(),
            tree.clone(),
            orphan.clone(),
            confused.clone(),
            treeless.clone(),
            garbage.clone(),
            (ring_a, loose_file(Kind::Tag, tag_a.as_bytes())),
            (ring_b, loose_file(Kind::Tag, tag_b.as_bytes())),
        ],
        Some(orphan.0),
    );
    let mut repo = Repo::open(&tmp.0).unwrap();
    assert!(matches!(
        repo.first_parent_chain(&orphan.0, None, 10),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(
        repo.ancestry(&[orphan.0], &[], 10),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(
        repo.ancestry(&[confused.0], &[], 10),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(
        repo.is_ancestor(&tree.0, &confused.0, 10),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(
        repo.ancestry(&[missing], &[], 10),
        Err(Error::NotFound(_))
    ));
    assert!(
        repo.ancestry(&[], &[orphan.0], 10)
            .unwrap()
            .commits
            .is_empty()
    );
    assert_eq!(
        repo.ancestry(&[treeless.0], &[missing, blob.0], 10)
            .unwrap()
            .commits,
        [treeless.0],
        "hidden ids that are not commits are ignored"
    );
    assert!(matches!(
        repo.list_files(&treeless.0),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(repo.commit(&garbage.0), Err(Error::Corrupt(_))));
    assert!(repo.has_commit(&garbage.0), "its header says commit");
    assert!(matches!(repo.peel_to_commit(&ring_a), Err(Error::Limit(_))));
    assert!(matches!(
        repo.resolve_rev(&ring_a.to_hex()),
        Err(Error::Limit(_))
    ));
    assert_eq!(
        repo.rev_parse("HEAD~1").unwrap(),
        missing,
        "the parent's id is what the commit says"
    );
    assert!(matches!(
        repo.resolve_rev("HEAD~1"),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(repo.rev_parse("HEAD~2"), Err(Error::NotFound(_))));
    assert!(matches!(repo.rev_parse("HEAD^{"), Err(Error::NotFound(_))));
    assert!(matches!(
        repo.rev_parse("HEAD^99999999999999999999999"),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(
        repo.rev_parse("HEAD~99999999999999999999999"),
        Err(Error::NotFound(_))
    ));
    assert!(matches!(
        repo.rev_parse("HEAD~18446744073709551615"),
        Err(Error::Limit(_))
    ));
    assert!(matches!(
        repo.rev_parse("HEAD^{banana}"),
        Err(Error::Unsupported(_))
    ));

    // Refs: names that would leave the git directory are not looked up, a packed-refs
    // file that is damaged is an error, and one over the limit is refused.
    std::fs::write(tmp.0.join("secret"), format!("{}\n", orphan.0)).unwrap();
    std::fs::write(tmp.0.join("config"), format!("{}\n", orphan.0)).unwrap();
    for name in [
        "../secret",
        "refs/../secret",
        "secret",
        "config",
        "/etc/hosts",
        "refs/heads/../../secret",
    ] {
        assert_eq!(
            repo.read_ref(name).unwrap().is_some(),
            name == "secret" || name == "config",
            "{name}"
        );
        assert!(repo.find_ref(name).unwrap().is_none(), "{name}");
        assert!(repo.rev_parse(name).is_err(), "{name}");
    }
    std::fs::write(tmp.0.join("packed-refs"), "garbage\n").unwrap();
    assert!(matches!(repo.find_ref("nope"), Err(Error::Corrupt(_))));
    assert!(matches!(repo.list_refs("refs/"), Err(Error::Corrupt(_))));
    let mut limits = Limits::DEFAULT;
    limits.max_packed_refs_bytes = 4;
    let mut small = Repo::open_with(&tmp.0, limits).unwrap();
    assert!(matches!(small.find_ref("nope"), Err(Error::TooLarge(_))));
    assert_eq!(
        small.resolve_ref("HEAD").unwrap().1,
        orphan.0,
        "a loose ref is found before packed-refs is read"
    );
    std::fs::remove_file(tmp.0.join("packed-refs")).unwrap();
    assert!(repo.find_ref("nope").unwrap().is_none());

    // HEAD that is neither a ref nor an id; a repository of reftables.
    std::fs::write(tmp.0.join("HEAD"), "what\n").unwrap();
    assert!(matches!(repo.head(), Err(Error::Corrupt(_))));
    std::fs::write(
        tmp.0.join("config"),
        "[extensions]\n\trefStorage = reftable\n",
    )
    .unwrap();
    assert!(matches!(Repo::open(&tmp.0), Err(Error::Unsupported(_))));
    std::fs::write(
        tmp.0.join("config"),
        "[extensions]\n\tObjectFormat = SHA256\n",
    )
    .unwrap();
    assert!(matches!(Repo::open(&tmp.0), Err(Error::Unsupported(_))));
    std::fs::write(tmp.0.join("config"), "[core]\n\tbare = true\n").unwrap();
    std::fs::write(tmp.0.join("commondir"), "../other\n").unwrap();
    assert!(matches!(Repo::open(&tmp.0), Err(Error::Unsupported(_))));
}

#[test]
fn a_walk_with_clocks_that_ran_backwards_still_hides_what_it_meets() {
    // root(900) <- old(100) <- a(500) <- tip(600); hide `old`.
    let tree = loose(Kind::Tree, b"");
    let root = loose(Kind::Commit, &commit_bytes(&tree.0, &[], 900, "root"));
    let old = loose(Kind::Commit, &commit_bytes(&tree.0, &[root.0], 100, "old"));
    let a = loose(Kind::Commit, &commit_bytes(&tree.0, &[old.0], 500, "a"));
    let b = loose(Kind::Commit, &commit_bytes(&tree.0, &[root.0], 550, "b"));
    let tip = loose(
        Kind::Commit,
        &commit_bytes(&tree.0, &[a.0, b.0], 600, "tip"),
    );
    let tmp = TempDir::new("skew");
    write_repo(
        &tmp.0,
        &[],
        &[
            tree,
            root.clone(),
            old.clone(),
            a.clone(),
            b.clone(),
            tip.clone(),
        ],
        Some(tip.0),
    );
    let mut repo = Repo::open(&tmp.0).unwrap();
    assert_eq!(
        repo.ancestry(&[tip.0], &[], 100).unwrap().commits,
        [tip.0, b.0, root.0, a.0, old.0]
    );
    // `root` is listed through `b` while `old` (time 100) still waits in the queue.
    // Nothing wanted is left then, but the walk goes on for a few hidden commits, as
    // git's does: `old` marks `root` hidden, and `root` is dropped from the answer.
    assert_eq!(
        repo.ancestry(&[tip.0], &[old.0], 100).unwrap().commits,
        [tip.0, b.0, a.0]
    );
    assert_eq!(repo.ancestry(&[tip.0], &[tip.0], 100).unwrap().commits, []);
    assert_eq!(
        repo.ancestry(&[tip.0, a.0, tip.0], &[b.0], 100)
            .unwrap()
            .commits,
        [tip.0, a.0, old.0]
    );
    assert_eq!(
        repo.first_parent_chain(&tip.0, Some(&old.0), 100)
            .unwrap()
            .commits,
        [tip.0, a.0]
    );
    assert!(repo.is_ancestor(&root.0, &tip.0, 100).unwrap());
    assert!(!repo.is_ancestor(&tip.0, &root.0, 100).unwrap());
}
