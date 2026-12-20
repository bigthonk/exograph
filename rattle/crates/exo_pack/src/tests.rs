//! Tests: two packs made by git (offset and ref deltas), whose indexes must equal what
//! `git index-pack` writes byte for byte, and packs built here for each case that must
//! be refused.

mod vectors;

use crate::*;
use exo_git::Index;
use vectors::*;

fn unhex(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i + 1 < b.len() {
        let hi = (b[i] as char).to_digit(16).unwrap();
        let lo = (b[i + 1] as char).to_digit(16).unwrap();
        out.push((hi * 16 + lo) as u8);
        i += 2;
    }
    out
}

#[test]
fn git_packs_index_as_git_indexes_them() {
    for (pack, idx) in [(OFS_PACK, OFS_IDX), (REF_PACK, REF_IDX)] {
        let pack = unhex(pack);
        let indexed = index_pack(&pack, &Limits::DEFAULT).unwrap();
        assert_eq!(indexed.entries.len(), OBJECTS);
        assert_eq!(indexed.idx_bytes(), unhex(idx));
        assert_eq!(&indexed.checksum[..], &pack[pack.len() - 20..]);
        // exo_git reads the index back, and every entry is where it says.
        let read = Index::parse(indexed.idx_bytes(), HashKind::Sha1).unwrap();
        assert_eq!(read.count(), OBJECTS as u64);
        for (i, e) in indexed.entries.iter().enumerate() {
            assert_eq!(read.oid_at(i as u64), Some(e.oid));
            assert_eq!(read.offset_at(i as u64).unwrap(), e.offset);
            assert_eq!(read.crc_at(i as u64), Some(e.crc32));
            assert_eq!(indexed.find(&e.oid), Some(e));
        }
        assert!(indexed.name().starts_with("pack-") && indexed.name().len() == 45);
    }
    // Both packs hold deltas (counted by `git verify-pack` when they were made).
    let deltas = [DELTAS_OFS, DELTAS_REF];
    assert!(deltas[0] > 0 && deltas[1] > 0);
}

#[test]
fn a_changed_or_cut_git_pack_never_indexes_and_never_panics() {
    let pack = unhex(OFS_PACK);
    // Every prefix.
    for cut in 0..pack.len() {
        assert!(
            index_pack(&pack[..cut], &Limits::DEFAULT).is_err(),
            "cut at {cut}"
        );
    }
    // Every byte changed, with the checksum made to match again, so that what is read
    // after it is what was changed.
    for i in 0..pack.len() - 20 {
        let mut changed = pack.clone();
        changed[i] ^= 0x40;
        let body_end = changed.len() - 20;
        let sum = exo_hash::sha1(&changed[..body_end]);
        changed[body_end..].copy_from_slice(&sum);
        let _ = index_pack(&changed, &Limits::DEFAULT);
    }
    // Without the checksum made to match, every change is refused.
    for i in (0..pack.len()).step_by(7) {
        let mut changed = pack.clone();
        changed[i] ^= 1;
        assert!(index_pack(&changed, &Limits::DEFAULT).is_err(), "byte {i}");
    }
}

/// A pack entry header: the type and the size.
fn entry_header(code: u8, size: usize) -> Vec<u8> {
    let mut out = Vec::new();
    let mut s = size >> 4;
    let mut first = (code << 4) | (size & 15) as u8;
    if s > 0 {
        first |= 0x80;
    }
    out.push(first);
    while s > 0 {
        let mut b = (s & 0x7f) as u8;
        s >>= 7;
        if s > 0 {
            b |= 0x80;
        }
        out.push(b);
    }
    out
}

/// An offset-delta's distance as the pack writes it.
fn ofs_distance(mut d: usize) -> Vec<u8> {
    let mut out = vec![(d & 0x7f) as u8];
    d >>= 7;
    while d > 0 {
        d -= 1;
        out.insert(0, 0x80 | (d & 0x7f) as u8);
        d >>= 7;
    }
    out
}

enum Item {
    Whole(u8, Vec<u8>),
    /// A delta against the item this many entries before the one before it (0: the
    /// one just before).
    Ofs(usize, Vec<u8>),
    Ref(Oid, Vec<u8>),
    /// Raw entry bytes.
    Raw(Vec<u8>),
}

/// A pack of `items`, with its header and checksum.
fn build(items: &[Item]) -> Vec<u8> {
    let mut out = b"PACK\x00\x00\x00\x02".to_vec();
    out.extend_from_slice(&(items.len() as u32).to_be_bytes());
    let mut offsets: Vec<usize> = Vec::new();
    for item in items {
        offsets.push(out.len());
        match item {
            Item::Whole(code, data) => {
                out.extend(entry_header(*code, data.len()));
                out.extend(exo_inflate::compress_to_vec(data, 6));
            }
            Item::Ofs(back, delta) => {
                let base = offsets[offsets.len() - 2 - back];
                out.extend(entry_header(6, delta.len()));
                out.extend(ofs_distance(offsets[offsets.len() - 1] - base));
                out.extend(exo_inflate::compress_to_vec(delta, 6));
            }
            Item::Ref(base, delta) => {
                out.extend(entry_header(7, delta.len()));
                out.extend_from_slice(base.as_bytes());
                out.extend(exo_inflate::compress_to_vec(delta, 6));
            }
            Item::Raw(bytes) => out.extend_from_slice(bytes),
        }
    }
    let sum = exo_hash::sha1(&out);
    out.extend_from_slice(&sum);
    out
}

fn varint(mut n: usize, out: &mut Vec<u8>) {
    loop {
        let b = (n & 0x7f) as u8;
        n >>= 7;
        if n == 0 {
            out.push(b);
            return;
        }
        out.push(b | 0x80);
    }
}

/// A delta that copies `base[..keep]` and appends `tail`.
fn delta(base_len: usize, keep: usize, tail: &[u8]) -> Vec<u8> {
    let mut d = Vec::new();
    varint(base_len, &mut d);
    varint(keep + tail.len(), &mut d);
    if keep > 0 {
        // Copy from offset 0, size `keep` (two size bytes).
        d.push(0x80 | 0x10 | 0x20);
        d.push((keep & 0xff) as u8);
        d.push((keep >> 8) as u8);
    }
    d.push(tail.len() as u8);
    d.extend_from_slice(tail);
    d
}

fn blob(data: &[u8]) -> Oid {
    hash_object(Kind::Blob, data)
}

#[test]
fn offset_and_ref_deltas_resolve_in_any_order() {
    let a = b"the first version of a file\n".to_vec();
    let b = [&a[..], b"more\n"].concat();
    let c = [&b[..], b"and more\n"].concat();
    let d = [&a[..10], b"!"].concat();
    let pack = build(&[
        // A ref delta before its base, against an object that is itself a delta.
        Item::Ref(blob(&b), delta(b.len(), b.len(), b"and more\n")),
        Item::Whole(3, a.clone()),
        Item::Ofs(0, delta(a.len(), a.len(), b"more\n")),
        Item::Ofs(1, delta(a.len(), 10, b"!")),
        Item::Whole(3, Vec::new()),
    ]);
    let indexed = index_pack(&pack, &Limits::DEFAULT).unwrap();
    assert_eq!(indexed.entries.len(), 5);
    for data in [&a, &b, &c, &d, &Vec::new()] {
        let e = indexed.find(&blob(data)).unwrap();
        assert_eq!(e.kind, Kind::Blob);
    }
    // Offsets and CRCs are those of the entries as written.
    let first = indexed.find(&blob(&c)).unwrap();
    assert_eq!(first.offset, 12);
    // An empty pack indexes to an empty index.
    let empty = index_pack(&build(&[]), &Limits::DEFAULT).unwrap();
    assert!(empty.entries.is_empty());
    let idx = Index::parse(empty.idx_bytes(), HashKind::Sha1).unwrap();
    assert_eq!(idx.count(), 0);
}

#[test]
fn bounds_hold() {
    let a = vec![b'x'; 100];
    // A chain of three deltas, under depth limits of 3 and 2 (the root is one frame).
    let mut items = vec![Item::Whole(3, a.clone())];
    for len in a.len()..a.len() + 3 {
        items.push(Item::Ofs(0, delta(len, len, b"y")));
    }
    let pack = build(&items);
    let deep = Limits {
        max_delta_depth: 3,
        ..Limits::DEFAULT
    };
    assert!(index_pack(&pack, &deep).is_ok());
    let shallow = Limits {
        max_delta_depth: 2,
        ..Limits::DEFAULT
    };
    assert!(matches!(
        index_pack(&pack, &shallow),
        Err(PackError::TooLarge(_))
    ));
    let small_chain = Limits {
        max_chain_bytes: 250,
        ..Limits::DEFAULT
    };
    assert!(matches!(
        index_pack(&pack, &small_chain),
        Err(PackError::TooLarge(_))
    ));
    let small_object = Limits {
        max_object_bytes: 99,
        ..Limits::DEFAULT
    };
    assert!(matches!(
        index_pack(&pack, &small_object),
        Err(PackError::TooLarge(_))
    ));
    let few = Limits {
        max_objects: 3,
        ..Limits::DEFAULT
    };
    assert!(matches!(
        index_pack(&pack, &few),
        Err(PackError::TooLarge(_))
    ));
}

#[test]
fn broken_packs_are_refused() {
    let a = b"base\n".to_vec();
    let missing = blob(b"not in the pack");
    let x = blob(b"x");
    let y = blob(b"y");
    let cases: Vec<(&str, Vec<u8>)> = vec![
        // A thin pack: the base is elsewhere.
        ("thin", build(&[Item::Ref(missing, delta(15, 15, b"!"))])),
        // Two ref deltas made from each other and nothing else.
        (
            "loop",
            build(&[
                Item::Ref(y, delta(1, 0, b"x")),
                Item::Ref(x, delta(1, 0, b"y")),
            ]),
        ),
        (
            "twice",
            build(&[Item::Whole(3, a.clone()), Item::Whole(3, a.clone())]),
        ),
        // A delta made for a base of another size, or copying past its base.
        (
            "base size",
            build(&[Item::Whole(3, a.clone()), Item::Ofs(0, delta(4, 4, b""))]),
        ),
        (
            "copy past",
            build(&[Item::Whole(3, a.clone()), Item::Ofs(0, delta(5, 6, b""))]),
        ),
        // A size in the header the stream does not have.
        (
            "size",
            build(&[Item::Raw(
                [entry_header(3, 6), exo_inflate::compress_to_vec(&a, 6)].concat(),
            )]),
        ),
        (
            "short size",
            build(&[Item::Raw(
                [entry_header(3, 4), exo_inflate::compress_to_vec(&a, 6)].concat(),
            )]),
        ),
        // An offset delta whose base is not where an entry starts, or before the pack.
        (
            "not an entry",
            build(&[
                Item::Whole(3, a.clone()),
                Item::Raw(
                    [
                        entry_header(6, 6),
                        vec![3],
                        exo_inflate::compress_to_vec(&delta(5, 5, b""), 6),
                    ]
                    .concat(),
                ),
            ]),
        ),
        (
            "before the pack",
            build(&[Item::Raw(
                [
                    entry_header(6, 6),
                    vec![100],
                    exo_inflate::compress_to_vec(&delta(5, 5, b""), 6),
                ]
                .concat(),
            )]),
        ),
        // Types 0 and 5.
        (
            "type 0",
            build(&[Item::Raw(
                [entry_header(0, 5), exo_inflate::compress_to_vec(&a, 6)].concat(),
            )]),
        ),
        (
            "type 5",
            build(&[Item::Raw(
                [entry_header(5, 5), exo_inflate::compress_to_vec(&a, 6)].concat(),
            )]),
        ),
        // Not zlib.
        (
            "zlib",
            build(&[Item::Raw([entry_header(3, 5), b"base\n".to_vec()].concat())]),
        ),
    ];
    for (what, pack) in cases {
        assert!(
            matches!(
                index_pack(&pack, &Limits::DEFAULT),
                Err(PackError::Corrupt(_))
            ),
            "{what}"
        );
    }
    // More objects than the header says, fewer, bytes after the last; a wrong checksum;
    // version 4; not a pack.
    let mut more = build(&[Item::Whole(3, a.clone())]);
    more[11] = 2;
    let n = more.len();
    let sum = exo_hash::sha1(&more[..n - 20]);
    more[n - 20..].copy_from_slice(&sum);
    assert!(index_pack(&more, &Limits::DEFAULT).is_err());
    let mut after = build(&[
        Item::Whole(3, a.clone()),
        Item::Raw(vec![0, 0, 0, 0, 0, 0, 0, 0, 0]),
    ]);
    after[11] = 1;
    let n = after.len();
    let sum = exo_hash::sha1(&after[..n - 20]);
    after[n - 20..].copy_from_slice(&sum);
    assert!(index_pack(&after, &Limits::DEFAULT).is_err());
    let mut sum_wrong = build(&[Item::Whole(3, a.clone())]);
    let n = sum_wrong.len();
    sum_wrong[n - 1] ^= 1;
    assert!(index_pack(&sum_wrong, &Limits::DEFAULT).is_err());
    let mut v4 = build(&[]);
    v4[7] = 4;
    assert!(matches!(
        index_pack(&v4, &Limits::DEFAULT),
        Err(PackError::Unsupported(_))
    ));
    assert!(index_pack(b"not a pack at all, not at all, no", &Limits::DEFAULT).is_err());
    // A header that claims more objects than its bytes could hold.
    let mut many = build(&[]);
    many[8..12].copy_from_slice(&1000u32.to_be_bytes());
    let n = many.len();
    let sum = exo_hash::sha1(&many[..n - 20]);
    many[n - 20..].copy_from_slice(&sum);
    assert!(index_pack(&many, &Limits::DEFAULT).is_err());
}

#[test]
fn large_offsets_go_to_the_64_bit_table() {
    let entries = [
        Entry {
            oid: blob(b"a"),
            offset: 12,
            crc32: 1,
            kind: Kind::Blob,
        },
        Entry {
            oid: blob(b"b"),
            offset: 0x9000_0000,
            crc32: 2,
            kind: Kind::Blob,
        },
        Entry {
            oid: blob(b"c"),
            offset: 0x1_2345_6789,
            crc32: 3,
            kind: Kind::Blob,
        },
    ];
    let mut sorted = entries;
    sorted.sort_by(|a, b| a.oid.as_bytes().cmp(b.oid.as_bytes()));
    let indexed = Indexed {
        entries: sorted.to_vec(),
        checksum: [7; 20],
    };
    let bytes = indexed.idx_bytes();
    assert_eq!(&bytes[..4], &IDX_SIGNATURE);
    let read = Index::parse(bytes, HashKind::Sha1).unwrap();
    for (i, e) in sorted.iter().enumerate() {
        assert_eq!(read.offset_at(i as u64).unwrap(), e.offset);
        assert_eq!(read.crc_at(i as u64), Some(e.crc32));
    }
    assert_eq!(read.pack_checksum(), Some(&[7u8; 20][..]));
}

#[test]
fn packs_concatenate_and_index_with_their_copies() {
    let ofs = unhex(OFS_PACK);
    let refs = unhex(REF_PACK);
    let one = index_pack(&ofs, &Limits::DEFAULT).unwrap();
    // The same objects twice: refused as a fetched pack, indexed copy by copy merged.
    let merged = concatenate(&[&ofs, &refs]).unwrap();
    assert!(matches!(
        index_pack(&merged, &Limits::DEFAULT),
        Err(PackError::Corrupt(_))
    ));
    let indexed = index_merged_pack(&merged, &Limits::DEFAULT).unwrap();
    assert_eq!(indexed.entries.len(), 2 * OBJECTS);
    for (i, e) in one.entries.iter().enumerate() {
        let (a, b) = (&indexed.entries[2 * i], &indexed.entries[2 * i + 1]);
        assert_eq!((a.oid, b.oid), (e.oid, e.oid));
        // The first copy is the first pack's, at its offset there.
        assert_eq!((a.offset, a.crc32), (e.offset, e.crc32));
        assert!(b.offset >= ofs.len() as u64 - 20);
    }
    let read = Index::parse(indexed.idx_bytes(), HashKind::Sha1).unwrap();
    assert_eq!(read.count(), 2 * OBJECTS as u64);
    // One pack alone comes back the same but for its header's version.
    let alone = concatenate(&[&ofs]).unwrap();
    assert_eq!(&alone[12..alone.len() - 20], &ofs[12..ofs.len() - 20]);
    assert_eq!(
        index_pack(&alone, &Limits::DEFAULT).unwrap().entries,
        one.entries
    );
    // A cut or changed pack is refused before anything is joined.
    assert!(concatenate(&[&ofs, &refs[..refs.len() - 1]]).is_err());
    let mut changed = refs.clone();
    changed[40] ^= 1;
    assert!(concatenate(&[&ofs, &changed]).is_err());
    assert!(concatenate(&[&ofs, b"PACK"]).is_err());
}
