//! Tests of the parsing layers on bytes embedded in `git_bytes.rs` and written here by
//! hand. Nothing in this file starts a process or touches a file.

use std::cmp::Ordering;

use exo_inflate::{crc32, decompress_prefix_to_vec, decompress_to_vec};

use crate::git_bytes;
use crate::testkit::{Op, delta, entry_header, ofs_bytes};
use crate::*;

fn oid(hex: &str) -> Oid {
    Oid::from_hex(hex).unwrap()
}

#[test]
fn ids_parse_print_and_order() {
    let hex = "f045514ab88872f72b85ef3faaf8b56ac789aacb";
    let id = oid(hex);
    assert_eq!(id.to_hex(), hex);
    assert_eq!(format!("{id}"), hex);
    assert_eq!(format!("{id:?}"), hex);
    assert_eq!(id.kind(), HashKind::Sha1);
    assert_eq!(id.as_bytes().len(), 20);
    assert_eq!(id.first_byte(), 0xf0);
    assert_eq!(Oid::from_bytes(id.as_bytes()), Some(id));
    assert_eq!(Oid::from_hex_bytes(hex.as_bytes()), Some(id));
    for bad in [
        "",
        "f045",
        &hex[..39],
        &hex.to_uppercase(),
        &format!("{hex}0"),
        &hex.replace('f', "g"),
    ] {
        assert!(Oid::from_hex(bad).is_none(), "{bad}");
    }
    assert!(Oid::from_bytes(&[0; 19]).is_none());
    assert!(Oid::from_bytes(&[0; 21]).is_none());
    // SHA-256 ids fit the same type, and never equal a SHA-1 id.
    let long = "ab".repeat(32);
    let wide = oid(&long);
    assert_eq!(
        (wide.kind(), wide.as_bytes().len(), wide.to_hex()),
        (HashKind::Sha256, 32, long)
    );
    let zeros256 = oid(&"0".repeat(64));
    let zeros1 = oid(&"0".repeat(40));
    assert_ne!(zeros1, zeros256);
    assert!(oid(&"0".repeat(40)) < oid("0000000000000000000000000000000000000001"));
    assert!(
        oid("00ffffffffffffffffffffffffffffffffffffff")
            < oid("0100000000000000000000000000000000000000")
    );
    assert_eq!(
        (
            HashKind::Sha1.byte_len(),
            HashKind::Sha1.hex_len(),
            HashKind::Sha1.name()
        ),
        (20, 40, "sha1")
    );
    assert_eq!(
        (
            HashKind::Sha256.byte_len(),
            HashKind::Sha256.hex_len(),
            HashKind::Sha256.name()
        ),
        (32, 64, "sha256")
    );
    for kind in [Kind::Commit, Kind::Tree, Kind::Blob, Kind::Tag] {
        assert_eq!(Kind::from_name(kind.name().as_bytes()), Some(kind));
    }
    assert_eq!(Kind::from_name(b"Blob"), None);
}

#[test]
fn abbreviations_compare_with_ids() {
    let id = oid("f045514ab88872f72b85ef3faaf8b56ac789aacb");
    for len in MIN_PREFIX_HEX..=40 {
        let p = Prefix::from_hex(&id.to_hex()[..len]).unwrap();
        assert_eq!(p.hex_len(), len);
        assert_eq!(p.to_hex(), id.to_hex()[..len]);
        assert!(p.matches(&id), "{len}");
        assert_eq!(p.cmp_id(id.as_bytes()), Ordering::Equal);
    }
    let even = Prefix::from_hex("F04551").unwrap();
    assert_eq!(even.to_hex(), "f04551");
    assert_eq!(even.first_byte(), 0xf0);
    let odd = Prefix::from_hex("f0455").unwrap();
    assert!(odd.matches(&oid("f045500000000000000000000000000000000000")));
    assert!(odd.matches(&oid("f0455fffffffffffffffffffffffffffffffffff")));
    assert_eq!(
        odd.cmp_id(oid("f0454fffffffffffffffffffffffffffffffffff").as_bytes()),
        Ordering::Less
    );
    assert_eq!(
        odd.cmp_id(oid("f045600000000000000000000000000000000000").as_bytes()),
        Ordering::Greater
    );
    assert_eq!(
        even.cmp_id(oid("f045500000000000000000000000000000000000").as_bytes()),
        Ordering::Less
    );
    assert_eq!(
        even.cmp_id(oid("f045520000000000000000000000000000000000").as_bytes()),
        Ordering::Greater
    );
    assert_eq!(
        even.cmp_id(&[0xf0, 0x45]),
        Ordering::Less,
        "an id shorter than the abbreviation"
    );
    for bad in ["", "f04", "f04g", "f 045", &"f".repeat(65)] {
        assert!(Prefix::from_hex(bad).is_none(), "{bad}");
    }
    // 41 digits cannot abbreviate a SHA-1 id, but may a SHA-256 one.
    let long = Prefix::from_hex(&"a".repeat(41)).unwrap();
    assert!(!long.matches(&oid(&"a".repeat(40))));
    assert!(long.matches(&oid(&"a".repeat(64))));
}

#[test]
fn loose_headers() {
    assert_eq!(parse_loose_header(b"blob 0\0").unwrap(), (Kind::Blob, 0, 7));
    assert_eq!(
        parse_loose_header(b"commit 1234\0rest").unwrap(),
        (Kind::Commit, 1234, 12)
    );
    assert_eq!(
        parse_loose_header(b"tree 18446744073709551615\0")
            .unwrap()
            .1,
        u64::MAX
    );
    assert_eq!(
        parse_loose(b"tag 3\0abc").unwrap(),
        (Kind::Tag, &b"abc"[..])
    );
    assert_eq!(parse_loose(b"blob 0\0").unwrap(), (Kind::Blob, &b""[..]));
    let long = format!("blob {}\0", "1".repeat(40));
    let bad: [&[u8]; 14] = [
        b"",
        b"blob",
        b"blob 3",
        b"blob\x003",
        b"blob 3\0ab",
        b"blob 3\0abcd",
        b"blob 03\0abc",
        b"blob +3\0abc",
        b"blob  3\0abc",
        b"blob 18446744073709551616\0",
        b"blub 3\0abc",
        b" 3\0abc",
        b"blob \0",
        long.as_bytes(),
    ];
    for b in bad {
        assert!(
            matches!(parse_loose(b), Err(Error::Corrupt(_))),
            "{:?}",
            String::from_utf8_lossy(b)
        );
    }
    // git's well-known ids.
    assert_eq!(
        hash_object(Kind::Blob, b"").to_hex(),
        "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    );
    assert_eq!(
        hash_object(Kind::Tree, b"").to_hex(),
        "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    );
    assert_eq!(
        hash_object(Kind::Blob, b"hello\n").to_hex(),
        "ce013625030ba8dba906f756967f9e9ca394464a"
    );
    assert_eq!(
        loose_path(&oid(git_bytes::FIRST)),
        (
            "d4".to_string(),
            "1eb4439cd7736fd52601ab52588714e49706af".to_string()
        )
    );
}

#[test]
fn a_loose_object_file_that_git_wrote() {
    let file = git_bytes::bytes(git_bytes::LOOSE_COMMIT);
    let inflated = decompress_to_vec(&file, 1 << 20).unwrap();
    let (kind, body) = parse_loose(&inflated).unwrap();
    assert_eq!(kind, Kind::Commit);
    assert_eq!(hash_object(kind, body), oid(git_bytes::FIRST));
    let commit = parse_commit(body).unwrap();
    assert_eq!(commit.tree, oid("dcc0dfd861f5a4ac9b816be1b351c32156655268"));
    assert!(commit.parents.is_empty());
    assert_eq!(commit.message, b"one\n");
    let author = commit.author().unwrap();
    assert_eq!(
        (author.name.as_slice(), author.email.as_slice()),
        (&b"Ada Author"[..], &b"ada@example.com"[..])
    );
    assert_eq!((author.time, author.tz_minutes), (1_700_000_000, 90));
    assert_eq!(commit.committer().unwrap().tz_minutes, -420);
    assert_eq!(commit.time(), 1_700_000_005);
}

/// Rebuilds one object of the embedded pack with the pure functions alone.
fn from_pack(pack: &[u8], index: &Index, id: &Oid) -> (Kind, Vec<u8>) {
    let mut at = index.offset_at(index.find(id).unwrap()).unwrap() as usize;
    let mut deltas: Vec<Vec<u8>> = Vec::new();
    let (kind, mut data) = loop {
        let header = parse_entry_header(&pack[at..], HashKind::Sha1).unwrap();
        let (body, _) =
            decompress_prefix_to_vec(&pack[at + header.header_len..], header.size as usize)
                .unwrap();
        assert_eq!(body.len() as u64, header.size);
        match header.kind {
            EntryKind::Base(kind) => break (kind, body),
            EntryKind::OfsDelta { distance } => {
                deltas.push(body);
                at -= distance as usize;
            }
            EntryKind::RefDelta { base } => {
                deltas.push(body);
                at = index.offset_at(index.find(&base).unwrap()).unwrap() as usize;
            }
        }
    };
    while let Some(d) = deltas.pop() {
        data = apply_delta(&data, &d, 1 << 20).unwrap();
    }
    (kind, data)
}

#[test]
fn a_pack_and_index_that_git_wrote() {
    let pack = git_bytes::bytes(git_bytes::PACK);
    let index = Index::parse(git_bytes::bytes(git_bytes::IDX), HashKind::Sha1).unwrap();
    assert_eq!(parse_pack_header(&pack).unwrap(), 9);
    assert_eq!((index.count(), index.hash()), (9, HashKind::Sha1));
    assert_eq!(index.pack_checksum().unwrap(), &pack[pack.len() - 20..]);
    assert_eq!(
        exo_hash::sha1(&pack[..pack.len() - 20]),
        pack[pack.len() - 20..]
    );
    let offsets = index.sorted_offsets(pack.len() as u64 - 20).unwrap();
    assert_eq!(offsets.len(), 9);
    assert_eq!(offsets[0], 12);
    let mut deltas = 0;
    for (i, (hex, kind, size)) in git_bytes::OBJECTS.iter().enumerate() {
        let id = oid(hex);
        // The table is sorted, and so are the fixture's rows.
        assert_eq!(index.oid_at(i as u64), Some(id));
        assert_eq!(index.find(&id), Some(i as u64));
        let at = index.offset_at(i as u64).unwrap();
        let next = offsets
            .iter()
            .find(|o| **o > at)
            .copied()
            .unwrap_or(pack.len() as u64 - 20);
        assert_eq!(
            index.crc_at(i as u64).unwrap(),
            crc32(&pack[at as usize..next as usize])
        );
        if !matches!(
            parse_entry_header(&pack[at as usize..], HashKind::Sha1)
                .unwrap()
                .kind,
            EntryKind::Base(_)
        ) {
            deltas += 1;
            assert_eq!(*hex, git_bytes::NOTES_DELTA);
        }
        let (k, data) = from_pack(&pack, &index, &id);
        assert_eq!((k.name(), data.len() as u64), (*kind, *size), "{hex}");
        assert_eq!(hash_object(k, &data), id, "{hex}");
    }
    assert_eq!(deltas, 1);
    assert!(index.oid_at(9).is_none() && index.crc_at(9).is_none() && index.offset_at(9).is_err());
    assert!(index.find(&oid(&"0".repeat(40))).is_none());
    assert!(
        index
            .find(&oid("f045514ab88872f72b85ef3faaf8b56ac789aacc"))
            .is_none()
    );
    assert!(
        index.find(&oid(&"f0".repeat(32))).is_none(),
        "an id of another hash"
    );

    // Abbreviations: two trees and two blobs here share a first digit, none two.
    let mut found = Vec::new();
    index.find_prefix(&Prefix::from_hex("f045").unwrap(), &mut found, 8);
    assert_eq!(found, [oid(git_bytes::HEAD)]);
    index.find_prefix(&Prefix::from_hex("f045514ab").unwrap(), &mut found, 8);
    assert_eq!(found.len(), 1, "an id already found is not added again");
    found.clear();
    index.find_prefix(&Prefix::from_hex("f046").unwrap(), &mut found, 8);
    index.find_prefix(&Prefix::from_hex("0000").unwrap(), &mut found, 8);
    index.find_prefix(&Prefix::from_hex("ffff").unwrap(), &mut found, 8);
    index.find_prefix(&Prefix::from_hex(&"c".repeat(41)).unwrap(), &mut found, 8);
    assert!(found.is_empty());
    for (hex, _, _) in git_bytes::OBJECTS {
        for len in [4, 5, 11, 40] {
            let mut found = Vec::new();
            index.find_prefix(&Prefix::from_hex(&hex[..len]).unwrap(), &mut found, 8);
            assert_eq!(found, [oid(hex)], "{hex} {len}");
        }
    }

    // The objects themselves.
    let (_, head) = from_pack(&pack, &index, &oid(git_bytes::HEAD));
    let head = parse_commit(&head).unwrap();
    assert_eq!(head.parents, [oid(git_bytes::FIRST)]);
    assert_eq!(head.message, b"two\n\nwith a body\n");
    assert!(head.encoding.is_none() && head.extra.is_empty());
    let (_, root) = from_pack(&pack, &index, &head.tree);
    let root = parse_tree(&root, HashKind::Sha1).unwrap();
    assert_eq!(root.len(), 2);
    assert_eq!(
        (root[0].name.as_slice(), root[0].mode, root[0].is_tree()),
        (&b"dir"[..], MODE_TREE, true)
    );
    assert_eq!(
        (root[1].name.as_slice(), root[1].mode, root[1].is_tree()),
        (&b"notes.txt"[..], 0o100644, false)
    );
    assert_eq!(root[1].oid, oid(git_bytes::NOTES_BASE));
    let (_, tag) = from_pack(&pack, &index, &oid(git_bytes::TAG));
    let tag = parse_tag(&tag).unwrap();
    assert_eq!(
        (tag.target, tag.target_kind),
        (oid(git_bytes::FIRST), Kind::Commit)
    );
    assert_eq!(
        (tag.name.as_slice(), tag.message.as_slice()),
        (&b"v1"[..], &b"tagged\n"[..])
    );
    let tagger = parse_signature(&tag.tagger.unwrap()).unwrap();
    assert_eq!(
        (tagger.name.as_slice(), tagger.time, tagger.tz_minutes),
        (&b"Carl Committer"[..], 1_700_000_105, -420)
    );
    let (_, old) = from_pack(&pack, &index, &oid(git_bytes::NOTES_DELTA));
    let (_, new) = from_pack(&pack, &index, &oid(git_bytes::NOTES_BASE));
    assert_eq!(old.len(), new.len());
    assert!(
        String::from_utf8(old)
            .unwrap()
            .contains("line 20: the quick brown fox jumps over the lazy dog\n")
    );
    assert!(
        String::from_utf8(new)
            .unwrap()
            .contains("line 20: the quick brown fox jumps over the lazy cat\n")
    );
}

#[test]
fn indexes_that_are_cut_or_lie() {
    let good = git_bytes::bytes(git_bytes::IDX);
    for cut in 0..good.len() {
        let r = Index::parse(good[..cut].to_vec(), HashKind::Sha1);
        assert!(r.is_err(), "an index cut to {cut} bytes");
    }
    assert!(
        Index::parse(good.clone(), HashKind::Sha256).is_err(),
        "ids of another length"
    );
    let mut v = good.clone();
    v[0] = 0;
    assert!(
        matches!(Index::parse(v, HashKind::Sha1), Err(Error::Unsupported(_))),
        "version 1 has no magic"
    );
    let mut v = good.clone();
    v[7] = 3;
    assert!(matches!(
        Index::parse(v, HashKind::Sha1),
        Err(Error::Unsupported(_))
    ));
    // A fanout that decreases.
    let mut v = good.clone();
    v[8 + 4 * 0x30 + 3] = 9;
    assert!(matches!(
        Index::parse(v, HashKind::Sha1),
        Err(Error::Corrupt(_))
    ));
    // A fanout that claims more objects than the file holds, and fewer.
    for claim in [10u8, 200, 8] {
        let mut v = good.clone();
        v[8 + 4 * 255 + 3] = claim;
        assert!(
            matches!(Index::parse(v, HashKind::Sha1), Err(Error::Corrupt(_))),
            "{claim}"
        );
    }
    let mut v = good.clone();
    v[8 + 4 * 255] = 0xff;
    assert!(
        matches!(Index::parse(v, HashKind::Sha1), Err(Error::Corrupt(_))),
        "four billion objects"
    );
    // Extra bytes that are not whole 64-bit offsets.
    let mut v = good.clone();
    v.extend_from_slice(&[0; 4]);
    assert!(matches!(
        Index::parse(v, HashKind::Sha1),
        Err(Error::Corrupt(_))
    ));
    // An offset that points into a 64-bit table that is not there, and one past the pack.
    let table = 1032 + 9 * 24;
    let mut v = good.clone();
    v[table] = 0x80;
    let index = Index::parse(v, HashKind::Sha1).unwrap();
    assert!(matches!(index.offset_at(0), Err(Error::Corrupt(_))));
    assert!(matches!(index.sorted_offsets(849), Err(Error::Corrupt(_))));
    let mut v = good.clone();
    v[table + 1] = 0x40;
    let index = Index::parse(v, HashKind::Sha1).unwrap();
    assert!(matches!(index.sorted_offsets(849), Err(Error::Corrupt(_))));
    // Two objects at one offset, and an offset inside the pack's header.
    let mut v = good.clone();
    let (a, b) = (table, table + 4);
    for k in 0..4 {
        v[b + k] = v[a + k];
    }
    assert!(matches!(
        Index::parse(v, HashKind::Sha1).unwrap().sorted_offsets(849),
        Err(Error::Corrupt(_))
    ));
    let mut v = good.clone();
    for k in 0..4 {
        v[table + k] = 0;
    }
    assert!(matches!(
        Index::parse(v, HashKind::Sha1).unwrap().sorted_offsets(849),
        Err(Error::Corrupt(_))
    ));
    // The pack's real end is accepted; an end before the last entry is not.
    let index = Index::parse(good, HashKind::Sha1).unwrap();
    assert!(index.sorted_offsets(849).is_ok());
    assert!(matches!(index.sorted_offsets(821), Err(Error::Corrupt(_))));
}

#[test]
fn pack_and_entry_headers() {
    assert_eq!(
        parse_pack_header(b"PACK\0\0\0\x02\0\0\x01\x02").unwrap(),
        258
    );
    assert_eq!(parse_pack_header(b"PACK\0\0\0\x03\0\0\0\0more").unwrap(), 0);
    assert!(matches!(
        parse_pack_header(b"PACK\0\0\0\x04\0\0\0\0"),
        Err(Error::Unsupported(_))
    ));
    assert!(matches!(
        parse_pack_header(b"KCAP\0\0\0\x02\0\0\0\0"),
        Err(Error::Corrupt(_))
    ));
    assert!(matches!(
        parse_pack_header(b"PACK\0\0\0\x02\0\0\0"),
        Err(Error::Corrupt(_))
    ));

    let h = |bytes: &[u8]| parse_entry_header(bytes, HashKind::Sha1);
    assert_eq!(
        h(&[0x35]).unwrap(),
        EntryHeader {
            kind: EntryKind::Base(Kind::Blob),
            size: 5,
            header_len: 1
        }
    );
    assert_eq!(
        h(&[0x95, 0x0a, 0xff]).unwrap(),
        EntryHeader {
            kind: EntryKind::Base(Kind::Commit),
            size: 165,
            header_len: 2
        }
    );
    for (code, kind) in [
        (1, Kind::Commit),
        (2, Kind::Tree),
        (3, Kind::Blob),
        (4, Kind::Tag),
    ] {
        for size in [0u64, 15, 16, 2110, 0xffff_ffff, 1 << 40, (1 << 60) - 1] {
            let bytes = entry_header(code, size);
            assert_eq!(
                h(&bytes).unwrap(),
                EntryHeader {
                    kind: EntryKind::Base(kind),
                    size,
                    header_len: bytes.len()
                }
            );
        }
    }
    // Distances, in git's encoding with its "+1" per continuation byte.
    for (bytes, distance) in [
        (&[0x7f][..], 127u64),
        (&[0x80, 0x00], 128),
        (&[0x81, 0x00], 256),
        (&[0xff, 0x7f], 16511),
        (&[0x80, 0x80, 0x00], 16512),
    ] {
        let mut entry = entry_header(6, 16);
        entry.extend_from_slice(bytes);
        assert_eq!(
            h(&entry).unwrap().kind,
            EntryKind::OfsDelta { distance },
            "{bytes:?}"
        );
        assert_eq!(ofs_bytes(distance), bytes);
        assert_eq!(h(&entry).unwrap().header_len, 2 + bytes.len());
    }
    for distance in [1u64, 2, 174, 1 << 20, 1 << 33, u64::MAX >> 8] {
        let mut entry = entry_header(6, 1);
        entry.extend_from_slice(&ofs_bytes(distance));
        assert_eq!(h(&entry).unwrap().kind, EntryKind::OfsDelta { distance });
    }
    let base = Oid::from_hex(git_bytes::HEAD).unwrap();
    let mut entry = entry_header(7, 300);
    entry.extend_from_slice(base.as_bytes());
    assert_eq!(
        h(&entry).unwrap(),
        EntryHeader {
            kind: EntryKind::RefDelta { base },
            size: 300,
            header_len: 22
        }
    );

    let bad: [&[u8]; 10] = [
        &[],
        &[0x05], // type 0
        &[0x55], // type 5
        &[0xb5], // a size that does not end
        &[0xb5, 0x80, 0x80],
        &[
            0xb5, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f,
        ], // a size past 64 bits
        &[0x65],       // no distance
        &[0x65, 0x00], // distance 0
        &[
            0x65, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f,
        ],
        &[0x75, 1, 2, 3], // an id cut short
    ];
    for b in bad {
        assert!(matches!(h(b), Err(Error::Corrupt(_))), "{b:?}");
    }
    assert!(
        parse_entry_header(&entry, HashKind::Sha256).is_err(),
        "a 32-byte id is not there"
    );
}

#[test]
fn deltas_apply() {
    let base = b"the quick brown fox jumps over the lazy dog";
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
    assert_eq!(
        delta_sizes(&d).unwrap(),
        DeltaSizes {
            base: 43,
            result: 22,
            header_len: 2
        }
    );
    assert_eq!(
        apply_delta(base, &d, 100).unwrap(),
        b"quick red fox and dog!"
    );
    assert_eq!(apply_delta(base, &d, 22).unwrap().len(), 22);
    assert!(matches!(apply_delta(base, &d, 21), Err(Error::TooLarge(_))));
    // An empty result, and a copy of the whole base.
    assert_eq!(apply_delta(base, &delta(43, 0, &[]), 10).unwrap(), b"");
    assert_eq!(
        apply_delta(base, &delta(43, 43, &[Op::Copy(0, 43)]), 100).unwrap(),
        base
    );
    // A copy with no size byte is 0x10000 bytes; offsets and sizes use every byte.
    let big: Vec<u8> = (0..0x2_0100u32).map(|i| (i % 251) as u8).collect();
    let d = delta(
        big.len() as u64,
        0x10000 + 0x10203,
        &[Op::Copy(0x100, 0x10000), Op::Copy(0xfd, 0x10203)],
    );
    let out = apply_delta(&big, &d, 1 << 20).unwrap();
    assert_eq!(out[..0x10000], big[0x100..0x10100]);
    assert_eq!(out[0x10000..], big[0xfd..0xfd + 0x10203]);

    let bad: Vec<(Vec<u8>, &str)> = vec![
        (vec![], "empty"),
        (vec![43], "no result size"),
        (vec![0x80 | 43], "a size that does not end"),
        (
            vec![
                0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x01, 0,
            ],
            "a size past 64 bits",
        ),
        (delta(42, 3, &[Op::Copy(0, 3)]), "made for a shorter base"),
        (delta(44, 3, &[Op::Copy(0, 3)]), "made for a longer base"),
        (
            delta(43, 3, &[Op::Copy(41, 3)]),
            "a copy that runs past the base",
        ),
        (
            delta(43, 3, &[Op::Copy(43, 3)]),
            "a copy that starts at the end",
        ),
        (
            delta(43, 3, &[Op::Copy(0xffff_ffff, 3)]),
            "a copy from far away",
        ),
        (
            delta(43, 0x10000, &[Op::Copy(0, 0x10000)]),
            "a copy of 64 KiB from a small base",
        ),
        (delta(43, 4, &[Op::Copy(0, 3)]), "less than declared"),
        (
            delta(43, 2, &[Op::Copy(0, 3)]),
            "more than declared, by a copy",
        ),
        (
            delta(43, 2, &[Op::Insert(b"abc")]),
            "more than declared, by an insert",
        ),
        (vec![43, 3, 0], "the reserved instruction"),
        (vec![43, 3, 5, b'a', b'b'], "an insert cut short"),
        (vec![43, 3, 0x91], "a copy cut short"),
        (vec![43, 3, 0x91, 0], "a copy cut short after its offset"),
    ];
    for (d, why) in bad {
        assert!(
            matches!(apply_delta(base, &d, 1 << 20), Err(Error::Corrupt(_))),
            "{why}"
        );
    }
    // A declared result of 2^62 bytes is refused before anything is allocated.
    let mut huge = vec![43];
    huge.extend_from_slice(&[0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x3f]);
    assert!(matches!(
        apply_delta(base, &huge, 1 << 30),
        Err(Error::TooLarge(_))
    ));
}

#[test]
fn commits_parse() {
    let t = "4b825dc642cb6eb9a060e54bf8d69288fbee4904";
    let p1 = "1111111111111111111111111111111111111111";
    let p2 = "2222222222222222222222222222222222222222";
    let raw = format!(
        "tree {t}\nparent {p1}\nparent {p2}\nauthor A U Thor <author@example.com> 1112911993 -0700\ncommitter C O Mitter <committer@example.com> 1112912053 +0545\nmergetag object {p2}\n type commit\n tag v9\n \n a signed tag\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\nencoding ISO-8859-1\nx-custom\n\nsubject\n\ntree {t}\nparent {p1}\n"
    );
    let c = parse_commit(raw.as_bytes()).unwrap();
    assert_eq!(c.tree, oid(t));
    assert_eq!(c.parents, [oid(p1), oid(p2)]);
    assert_eq!(c.encoding.as_deref(), Some(&b"ISO-8859-1"[..]));
    assert_eq!(c.extra.len(), 3);
    assert_eq!(c.extra[0].0, b"mergetag");
    assert_eq!(
        c.extra[0].1,
        format!("object {p2}\ntype commit\ntag v9\n\na signed tag").as_bytes()
    );
    assert_eq!(
        c.extra[1],
        (
            b"gpgsig".to_vec(),
            b"-----BEGIN PGP SIGNATURE-----\n\nabc\n-----END PGP SIGNATURE-----".to_vec()
        )
    );
    assert_eq!(c.extra[2], (b"x-custom".to_vec(), Vec::new()));
    assert_eq!(
        c.message,
        format!("subject\n\ntree {t}\nparent {p1}\n").as_bytes(),
        "headers in the message stay there"
    );
    assert_eq!(c.committer().unwrap().tz_minutes, 345);
    assert_eq!(c.time(), 1_112_912_053);

    // No message at all, with and without the blank line; an empty message.
    for tail in ["", "\n", "\n\n"] {
        let raw = format!("tree {t}\nauthor a <a> 1 +0000\ncommitter c <c> 2 +0000{tail}");
        let c = parse_commit(raw.as_bytes()).unwrap();
        assert!(c.parents.is_empty());
        assert_eq!(c.message, if tail == "\n\n" { &b""[..] } else { b"" });
    }
    let bad = [
        String::new(),
        "\n".to_string(),
        format!("parent {p1}\ntree {t}\nauthor a <a> 1 +0000\ncommitter c <c> 2 +0000\n\nm"),
        format!(
            "tree {}\nauthor a <a> 1 +0000\ncommitter c <c> 2 +0000\n\nm",
            &t[..39]
        ),
        format!(
            "tree {}\nauthor a <a> 1 +0000\ncommitter c <c> 2 +0000\n\nm",
            t.to_uppercase()
        ),
        format!("tree {t}\nparent nope\nauthor a <a> 1 +0000\ncommitter c <c> 2 +0000\n\nm"),
        format!("tree {t}\ncommitter c <c> 2 +0000\n\nm"),
        format!("tree {t}\nauthor a <a> 1 +0000\n\nm"),
        format!(" tree {t}\nauthor a <a> 1 +0000\ncommitter c <c> 2 +0000\n\nm"),
        format!("tree{t}\n"),
    ];
    for raw in bad {
        assert!(
            matches!(parse_commit(raw.as_bytes()), Err(Error::Corrupt(_))),
            "{raw:?}"
        );
    }
}

#[test]
fn signatures_parse() {
    let s = parse_signature(b"A U Thor <author@example.com> 1112911993 -0700").unwrap();
    assert_eq!(
        s,
        Signature {
            name: b"A U Thor".to_vec(),
            email: b"author@example.com".to_vec(),
            time: 1_112_911_993,
            tz_minutes: -420
        }
    );
    let s = parse_signature(b"  Spaced  Out  <  me@x  >   12   +0000  ").unwrap();
    assert_eq!(
        (s.name.as_slice(), s.email.as_slice(), s.time),
        (&b"Spaced  Out"[..], &b"me@x"[..], 12)
    );
    let s = parse_signature(b"<> 0 +0000").unwrap();
    assert_eq!(
        (s.name.len(), s.email.len(), s.time, s.tz_minutes),
        (0, 0, 0, 0)
    );
    assert_eq!(
        parse_signature(b"n <e> -86400 +1400").unwrap().time,
        -86400,
        "before 1970"
    );
    assert_eq!(parse_signature(b"n <e> 5 +1400").unwrap().tz_minutes, 840);
    assert_eq!(parse_signature(b"n <e> 5 -0030").unwrap().tz_minutes, -30);
    // An email with brackets inside: the name ends at the first `<`, the email at the last `>`.
    let s = parse_signature(b"n <a<b>c> 7 +0100").unwrap();
    assert_eq!(
        (s.name.as_slice(), s.email.as_slice(), s.time),
        (&b"n"[..], &b"a<b>c"[..], 7)
    );
    // A time or a zone that cannot be read is 0; the name and email are kept.
    for raw in [
        &b"n <e>"[..],
        b"n <e> ",
        b"n <e> soon +0100",
        b"n <e> 99999999999999999999 +0100",
        b"n <e> 12",
        b"n <e> 12 0100",
        b"n <e> 12 +01:00",
        b"n <e> 12 +1",
    ] {
        let s = parse_signature(raw).unwrap();
        assert_eq!(
            (s.name.as_slice(), s.email.as_slice()),
            (&b"n"[..], &b"e"[..])
        );
        assert!(
            s.time == 0 || s.time == 12,
            "{:?}",
            String::from_utf8_lossy(raw)
        );
        assert!(s.tz_minutes == 0 || raw == b"n <e> soon +0100" || raw.starts_with(b"n <e> 9999"));
    }
    assert_eq!(parse_signature(b"n <e> soon +0100").unwrap().time, 0);
    for raw in [
        &b""[..],
        b"no brackets 12 +0000",
        b"only < 12",
        b"only > 12",
        b"> backwards < 1 +0000",
    ] {
        assert!(
            parse_signature(raw).is_none(),
            "{:?}",
            String::from_utf8_lossy(raw)
        );
    }
}

#[test]
fn tags_parse() {
    let c = "1111111111111111111111111111111111111111";
    let raw = format!("object {c}\ntype tree\ntag old\n\nno tagger, as in git's first years\n");
    let t = parse_tag(raw.as_bytes()).unwrap();
    assert_eq!(
        (t.target, t.target_kind, t.tagger.is_none()),
        (oid(c), Kind::Tree, true)
    );
    assert_eq!(t.name, b"old");
    let raw = format!("object {c}\ntype tag\ntag v\ntagger T <t@x> 5 +0000\ngpgsig x\n y\n");
    let t = parse_tag(raw.as_bytes()).unwrap();
    assert_eq!((t.target_kind, t.message.len()), (Kind::Tag, 0));
    let bad = [
        String::new(),
        format!("object {c}\ntype commit\n\nm"),
        format!("object {c}\ntag v\n\nm"),
        "type commit\ntag v\n\nm".to_string(),
        format!("object {c}\ntype branch\ntag v\n\nm"),
        format!("object {}\ntype commit\ntag v\n\nm", &c[..10]),
    ];
    for raw in bad {
        assert!(
            matches!(parse_tag(raw.as_bytes()), Err(Error::Corrupt(_))),
            "{raw:?}"
        );
    }
}

#[test]
fn trees_parse() {
    let id = oid(git_bytes::HEAD);
    let rows: [(&str, &[u8], Oid); 6] = [
        ("100644", b"a.txt", id),
        ("100755", b"run", id),
        ("120000", b"link", id),
        ("40000", b"dir", id),
        ("160000", b"sub", id),
        ("100644", b"caf\xc3\xa9 \xff", id),
    ];
    let entries = parse_tree(&crate::testkit::tree_bytes(&rows), HashKind::Sha1).unwrap();
    assert_eq!(entries.len(), 6);
    assert_eq!(
        entries[0],
        TreeEntry {
            name: b"a.txt".to_vec(),
            mode: 0o100644,
            oid: id
        }
    );
    assert_eq!(entries[1].mode, 0o100755);
    assert!(entries[2].is_symlink() && !entries[2].is_tree());
    assert!(entries[3].is_tree() && entries[3].mode == MODE_TREE);
    assert!(entries[4].is_gitlink() && !entries[4].is_tree());
    assert_eq!(entries[5].name, b"caf\xc3\xa9 \xff");
    assert!(entries.iter().all(TreeEntry::has_sound_name));
    assert!(parse_tree(b"", HashKind::Sha1).unwrap().is_empty());
    // Names git never writes parse, and are told apart.
    let odd: [(&str, &[u8], Oid); 4] = [
        ("100644", b"", id),
        ("100644", b".", id),
        ("100644", b"..", id),
        ("100644", b"a/b", id),
    ];
    let entries = parse_tree(&crate::testkit::tree_bytes(&odd), HashKind::Sha1).unwrap();
    assert!(entries.iter().all(|e| !e.has_sound_name()));
    // Modes git wrote long ago (0100664) keep their bits.
    assert_eq!(
        parse_tree(
            &crate::testkit::tree_bytes(&[("100664", b"x", id)]),
            HashKind::Sha1
        )
        .unwrap()[0]
            .mode,
        0o100664
    );

    let good = crate::testkit::tree_bytes(&rows[..2]);
    for cut in 1..good.len() {
        if cut == 6 + 1 + 5 + 1 + 20 {
            continue; // exactly the first entry
        }
        assert!(
            matches!(
                parse_tree(&good[..cut], HashKind::Sha1),
                Err(Error::Corrupt(_))
            ),
            "cut at {cut}"
        );
    }
    let bad: [(&str, &[u8]); 5] = [
        ("", b"x"),
        ("10064x", b"x"),
        ("100648", b"x"),
        ("12345670", b"x"),
        ("-1", b"x"),
    ];
    for (mode, name) in bad {
        let raw = crate::testkit::tree_bytes(&[(mode, name, id)]);
        assert!(
            matches!(parse_tree(&raw, HashKind::Sha1), Err(Error::Corrupt(_))),
            "{mode:?}"
        );
    }
    assert!(
        parse_tree(&good, HashKind::Sha256).is_err(),
        "ids of 32 bytes are not there"
    );
}

#[test]
fn ref_files_parse() {
    let hex = git_bytes::HEAD;
    let id = oid(hex);
    assert_eq!(
        parse_ref_file(format!("{hex}\n").as_bytes()).unwrap(),
        RefValue::Direct(id)
    );
    assert_eq!(
        parse_ref_file(hex.as_bytes()).unwrap(),
        RefValue::Direct(id)
    );
    assert_eq!(
        parse_ref_file(format!("{hex}\t\tbranch 'main' of example.com\n").as_bytes()).unwrap(),
        RefValue::Direct(id),
        "FETCH_HEAD"
    );
    for raw in [
        "ref: refs/heads/main\n",
        "ref:refs/heads/main",
        "ref:   refs/heads/main  \nmore\n",
    ] {
        assert_eq!(
            parse_ref_file(raw.as_bytes()).unwrap(),
            RefValue::Symbolic("refs/heads/main".to_string()),
            "{raw:?}"
        );
    }
    let upper = hex.to_uppercase();
    let long = format!("{hex}0\n");
    for raw in [
        "",
        "\n",
        "ref:",
        "ref: \n",
        &hex[..39],
        &upper,
        &long,
        "refs/heads/main\n",
        "ref: \u{ff}\n",
    ] {
        let r = parse_ref_file(raw.as_bytes());
        assert!(
            matches!(r, Err(Error::Corrupt(_))) || raw.contains('\u{ff}'),
            "{raw:?}"
        );
    }
    assert!(
        parse_ref_file(b"ref: \xff\xfe\n").is_err(),
        "a name that is not UTF-8"
    );
}

#[test]
fn packed_refs_parse() {
    let refs = parse_packed_refs(git_bytes::PACKED_REFS.as_bytes()).unwrap();
    assert_eq!(
        refs,
        [
            PackedRef {
                name: "refs/heads/main".to_string(),
                oid: oid(git_bytes::HEAD),
                peeled: None
            },
            PackedRef {
                name: "refs/tags/v1".to_string(),
                oid: oid(git_bytes::TAG),
                peeled: Some(oid(git_bytes::FIRST))
            },
        ]
    );
    assert!(parse_packed_refs(b"").unwrap().is_empty());
    assert!(
        parse_packed_refs(b"# only a header\n\n")
            .unwrap()
            .is_empty()
    );
    // No final newline, CRLF, and a name that is not UTF-8 (left out with its `^` line).
    let h = git_bytes::HEAD;
    let f = git_bytes::FIRST;
    let raw = format!("{h} refs/heads/a\r\n{f} refs/tags/\u{e9}\n{f} refs/heads/b");
    let mut bytes = raw.into_bytes();
    let refs = parse_packed_refs(&bytes).unwrap();
    assert_eq!(refs.len(), 3);
    assert_eq!(
        (refs[0].name.as_str(), refs[2].name.as_str()),
        ("refs/heads/a", "refs/heads/b")
    );
    let at = bytes.iter().position(|b| *b == 0xc3).unwrap();
    bytes[at] = 0xff;
    bytes.extend_from_slice(format!("\n{h} refs/tags/bad\u{ff}").as_bytes());
    let mut with_peel = format!("{h} refs/tags/x\n").into_bytes();
    with_peel.extend_from_slice(b"0000000000000000000000000000000000000001 refs/tags/\xff\n^0000000000000000000000000000000000000002\n");
    let refs = parse_packed_refs(&with_peel).unwrap();
    assert_eq!(refs.len(), 1);
    assert!(
        refs[0].peeled.is_none(),
        "the peeled id of a line left out is not given to the line before"
    );
    for raw in [
        format!("{h}\n"),
        format!("{h} \n"),
        format!("{} refs/heads/a\n", &h[..39]),
        format!("{h}refs/heads/a\n"),
        "refs/heads/a\n".to_string(),
        format!("{h} refs/heads/a\n^{}\n", &f[..20]),
        "^\n".to_string(),
    ] {
        assert!(
            matches!(parse_packed_refs(raw.as_bytes()), Err(Error::Corrupt(_))),
            "{raw:?}"
        );
    }
    // A `^` line with nothing above it is ignored rather than trusted.
    assert!(
        parse_packed_refs(format!("^{f}\n").as_bytes())
            .unwrap()
            .is_empty()
    );
}

#[test]
fn ref_names() {
    for good in [
        "HEAD",
        "refs/heads/main",
        "main",
        "feature/a-b_c.d",
        "refs/tags/v1.0",
        "a@b",
        "refs/heads/{x}",
        "caf\u{e9}",
    ] {
        assert!(is_safe_ref_name(good), "{good}");
    }
    let long = "a/".repeat(3000);
    for bad in [
        "",
        "/",
        "/etc/passwd",
        "refs//heads",
        "refs/heads/",
        "../config",
        "refs/../config",
        "refs/heads/..",
        ".git",
        "refs/.hidden",
        "a..b",
        "a b",
        "a\tb",
        "a\0b",
        "a~1",
        "a^",
        "a:b",
        "a?",
        "a*",
        "a[0]",
        "a\\b",
        "a@{1}",
        "main.lock",
        "refs/x.lock/y",
        "end.",
        "a\u{7f}",
        &long,
    ] {
        assert!(!is_safe_ref_name(bad), "{bad:?}");
        assert!(ref_candidates(bad).is_empty(), "{bad:?}");
    }
    assert_eq!(
        ref_candidates("main"),
        [
            "refs/main",
            "refs/tags/main",
            "refs/heads/main",
            "refs/remotes/main",
            "refs/remotes/main/HEAD"
        ]
    );
    assert_eq!(ref_candidates("HEAD")[0], "HEAD");
    assert_eq!(ref_candidates("FETCH_HEAD")[0], "FETCH_HEAD");
    assert_eq!(ref_candidates("refs/heads/main")[0], "refs/heads/main");
    assert_eq!(ref_candidates("heads/main")[1], "refs/tags/heads/main");
    // Files of the git directory that are not refs are never candidates by their own name.
    for name in [
        "config",
        "packed-refs",
        "description",
        "objects/info/alternates",
        "Head",
    ] {
        assert!(!ref_candidates(name).contains(&name.to_string()), "{name}");
    }
}
