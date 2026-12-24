//! The index as a function: the same for any order of its input, the same whether
//! built at once or change by change, and the same after a trip through bytes; and
//! bytes that are not an index are refused.

use crate::build::{VaultInput, World, build, load};
use crate::codec::{DecodeError, HEADER_LEN, decode, encode};
use crate::rows::Index;
use crate::strings::NONE;
use crate::tests::kit::{Rng, fixture_config, fixture_world, generated, org_config};

fn shuffle<T>(rng: &mut Rng, xs: &mut [T]) {
    for i in (1..xs.len()).rev() {
        xs.swap(i, rng.below(i + 1));
    }
}

#[test]
fn the_index_is_the_same_for_any_order_of_its_input() {
    let config = org_config();
    for seed in 1..=12u64 {
        let inputs = generated(&config, seed);
        let bytes = encode(&build(&config, &inputs).unwrap());
        let mut rng = Rng(seed * 77 + 1);
        for _ in 0..4 {
            let mut other = inputs.clone();
            shuffle(&mut rng, &mut other);
            for input in other.iter_mut() {
                shuffle(&mut rng, &mut input.notes);
                // Entries carry their place in the write order; read lines count in
                // file order, so they stay.
                shuffle(&mut rng, &mut input.log.entries);
            }
            assert_eq!(
                encode(&build(&config, &other).unwrap()),
                bytes,
                "seed {seed}"
            );
        }
        // And twice from the same input.
        assert_eq!(encode(&build(&config, &inputs).unwrap()), bytes);
    }
}

#[test]
fn an_index_updated_note_by_note_is_the_index_built_anew() {
    let config = org_config();
    for seed in 1..=8u64 {
        let mut inputs = generated(&config, seed);
        let other = generated(&config, seed + 1000);
        let mut world = World::new(&config);
        load(&mut world, &inputs).unwrap();
        assert_eq!(
            encode(&world.index().unwrap()),
            encode(&build(&config, &inputs).unwrap())
        );
        let mut rng = Rng(seed * 31 + 5);
        for step in 0..40 {
            let v = rng.below(inputs.len());
            let vault = inputs[v].vault.clone();
            match rng.below(6) {
                0 => {
                    // A note changes: a line is added.
                    let n = rng.below(inputs[v].notes.len());
                    let mut bytes = inputs[v].notes[n].1.clone();
                    bytes.extend_from_slice(format!("- [fact] added at step {step} #stated (by:alex 2026-12-01) (unsourced - owner fiat, test)\n").as_bytes());
                    world
                        .set_note(&vault, &inputs[v].notes[n].0, bytes.clone())
                        .unwrap();
                    inputs[v].notes[n].1 = bytes;
                }
                1 => {
                    // A note takes the text of another: titles, pointers and line
                    // ids move.
                    let n = rng.below(inputs[v].notes.len());
                    let from = &other[rng.below(other.len())];
                    let bytes = from.notes[rng.below(from.notes.len())].1.clone();
                    world
                        .set_note(&vault, &inputs[v].notes[n].0, bytes.clone())
                        .unwrap();
                    inputs[v].notes[n].1 = bytes;
                }
                2 => {
                    if inputs[v].notes.len() > 1 {
                        let n = rng.below(inputs[v].notes.len());
                        let (path, _) = inputs[v].notes.remove(n);
                        assert!(world.remove_note(&vault, &path));
                    }
                }
                3 => {
                    let path = format!("added/s{step}.md");
                    let bytes = format!("# Added {step}\n\n- [idea] new note [[Topic]] #hunch (by:old-bot 2026-12-02) src:[[Source 0]]\n").into_bytes();
                    world.set_note(&vault, &path, bytes.clone()).unwrap();
                    inputs[v].notes.push((path, bytes));
                }
                4 => {
                    // The log changes: its last entry goes.
                    let mut log = inputs[v].log.clone();
                    log.entries.pop();
                    world.set_log(&vault, log.clone()).unwrap();
                    inputs[v].log = log;
                }
                _ => {
                    // A note over the size limit is listed, not indexed.
                    let n = rng.below(inputs[v].notes.len());
                    let big = vec![b'x'; crate::build::MAX_NOTE_BYTES as usize + 1];
                    world
                        .set_note(&vault, &inputs[v].notes[n].0, big.clone())
                        .unwrap();
                    inputs[v].notes[n].1 = big;
                }
            }
            let updated = encode(&world.index().unwrap());
            let rebuilt = encode(&build(&config, &inputs).unwrap());
            assert!(
                updated == rebuilt,
                "seed {seed} step {step}: the updated index is not the rebuilt one"
            );
        }
        // A vault that goes is gone.
        let gone = inputs.remove(0);
        world.remove_vault(&gone.vault);
        assert_eq!(
            encode(&world.index().unwrap()),
            encode(&build(&config, &inputs).unwrap())
        );
    }
}

#[test]
fn the_fixture_updated_is_the_fixture_rebuilt() {
    let config = fixture_config();
    let mut world = fixture_world(&config, "incremental");
    let before = encode(&world.index().unwrap());
    let path = "decisions/retry-policy.md";
    let old = world.note_bytes("person/alex", path).unwrap().to_vec();
    let mut new = old.clone();
    new.extend_from_slice(
        b"- [fact] one more #stated (by:alex 2026-12-03) (unsourced - owner fiat, test)\n",
    );
    world.set_note("person/alex", path, new).unwrap();
    let changed = encode(&world.index().unwrap());
    assert_ne!(changed, before);
    world.set_note("person/alex", path, old).unwrap();
    assert_eq!(encode(&world.index().unwrap()), before, "and back");
}

#[test]
fn build_refuses_what_is_not_a_vault_or_a_path() {
    let config = org_config();
    let mut world = World::new(&config);
    assert!(world.add_vault("Person/alex").is_err());
    assert!(world.add_vault("team/").is_err());
    assert!(world.add_vault("nope").is_err());
    assert!(world.set_note("org", "", Vec::new()).is_err());
    assert!(world.set_note("org", "a\0b.md", Vec::new()).is_err());
    let twice = vec![
        VaultInput {
            vault: "org".to_string(),
            ..VaultInput::default()
        },
        VaultInput {
            vault: "org".to_string(),
            ..VaultInput::default()
        },
    ];
    assert!(build(&config, &twice).is_err());
    let note = ("a.md".to_string(), b"# A\n".to_vec());
    let twice = vec![VaultInput {
        vault: "org".to_string(),
        notes: vec![note.clone(), note],
        ..VaultInput::default()
    }];
    assert!(build(&config, &twice).is_err());
    // An empty world is an index.
    let empty = World::new(&config).index().unwrap();
    assert_eq!(decode(&encode(&empty)).unwrap(), empty);
}

#[test]
fn an_index_goes_through_bytes_unchanged() {
    let config = org_config();
    for seed in 1..=6u64 {
        let index = build(&config, &generated(&config, seed)).unwrap();
        let bytes = encode(&index);
        let back = decode(&bytes).unwrap();
        assert_eq!(back, index);
        assert_eq!(encode(&back), bytes);
        assert_eq!(back.tables(), index.tables());
    }
}

#[test]
fn bytes_that_are_not_an_index_are_refused() {
    let config = org_config();
    let index = build(&config, &generated(&config, 3)).unwrap();
    let bytes = encode(&index);
    assert_eq!(decode(&[]), Err(DecodeError::Short));
    // Every truncation, and every extension.
    for len in 0..bytes.len() {
        if len > 4096 && len % 97 != 0 {
            continue;
        }
        assert!(decode(&bytes[..len]).is_err(), "cut to {len}");
    }
    let mut longer = bytes.clone();
    longer.push(0);
    assert_eq!(decode(&longer), Err(DecodeError::BadLength));
    // Every single byte changed: the header's checksum covers the header, the
    // body's the rest.
    let mut rng = Rng(99);
    for at in 0..bytes.len() {
        if at > HEADER_LEN + 512 && rng.below(40) != 0 {
            continue;
        }
        let mut bad = bytes.clone();
        bad[at] ^= 1 << rng.below(8);
        assert!(decode(&bad).is_err(), "byte {at} changed");
    }
    let mut bad = bytes.clone();
    bad[0] = b'X';
    assert_eq!(decode(&bad), Err(DecodeError::BadMagic));
    // Random bytes, with and without a true magic.
    for n in 0..200 {
        let mut junk: Vec<u8> = Vec::new();
        for _ in 0..rng.below(300) {
            junk.push(rng.next() as u8);
        }
        if n % 2 == 0 && junk.len() >= 8 {
            junk[..8].copy_from_slice(&crate::codec::MAGIC);
        }
        assert!(decode(&junk).is_err());
    }
}

/// Rows that break a rule are refused even when the checksums are right: every
/// rule is checked by `Index::seal`, which `decode` ends with.
#[test]
fn rows_that_break_a_rule_are_refused() {
    let config = org_config();
    let index = build(&config, &generated(&config, 5)).unwrap();
    let parts = index.parts().clone();
    assert!(Index::seal(parts.clone()).is_ok());
    let n_notes = parts.notes.len() as u32;
    let n_strings = parts.strings.len() as u32;
    let mut broken: Vec<(&str, crate::rows::Parts)> = Vec::new();
    let mut p = parts.clone();
    p.vaults.swap(0, 1);
    broken.push(("vaults out of order", p));
    let mut p = parts.clone();
    p.notes.swap(0, 1);
    broken.push(("notes out of order", p));
    let mut p = parts.clone();
    p.notes[0].vault = 999;
    broken.push(("a note of no vault", p));
    let mut p = parts.clone();
    p.notes[0].path = n_strings;
    broken.push(("a path that is no string", p));
    let mut p = parts.clone();
    p.notes[0].layer = 9;
    broken.push(("a layer that is none", p));
    let mut p = parts.clone();
    p.notes[0].front = p.notes[0].lines + 1;
    broken.push(("frontmatter past the end", p));
    let mut p = parts.clone();
    p.obs[0].note = n_notes;
    broken.push(("an observation of no note", p));
    let mut p = parts.clone();
    p.obs[0].line = 0;
    broken.push(("line 0", p));
    let mut p = parts.clone();
    p.obs.swap(0, 1);
    broken.push(("observations out of order", p));
    let mut p = parts.clone();
    p.obs[0].provenance = 7;
    broken.push(("a provenance that is none", p));
    // An author, a write and a target of another vault.
    let last_author = parts.authors.len() as u32 - 1;
    let mut p = parts.clone();
    p.obs[0].author = last_author;
    broken.push(("an author of another vault", p));
    let mut p = parts.clone();
    p.obs[0].author = NONE;
    broken.push(("no author", p));
    let last_write = parts.writes.len() as u32 - 1;
    let mut p = parts.clone();
    p.obs[0].write = last_write;
    broken.push(("a write of another vault", p));
    let mut p = parts.clone();
    p.rels[0].to_note = n_notes - 1;
    broken.push(("a relation into another vault", p));
    let mut p = parts.clone();
    p.rels[0].note = n_notes;
    broken.push(("a relation of no note", p));
    let mut p = parts.clone();
    p.links[0].note = n_notes;
    broken.push(("an anchor of no note", p));
    let mut p = parts.clone();
    p.links[0].raw = NONE;
    broken.push(("an anchor without its text", p));
    let mut p = parts.clone();
    p.authors[0].kind = 200;
    broken.push(("an author kind that is none", p));
    let mut p = parts.clone();
    p.authors[0].shadow = 1;
    broken.push(("a shadow of nothing", p));
    let mut p = parts.clone();
    p.writes.swap(0, 1);
    broken.push(("writes out of order", p));
    let mut p = parts.clone();
    p.reads[0].write = parts.writes.len() as u32;
    broken.push(("a read-set of no write", p));
    let mut p = parts.clone();
    p.reads[0].kind = 77;
    broken.push(("a read kind that is none", p));
    let mut p = parts.clone();
    p.reads.swap(0, 1);
    broken.push(("read-sets out of order", p));
    for (what, p) in broken {
        assert!(Index::seal(p).is_err(), "{what} was taken");
    }
    // A string no row uses makes two files for one index: refused.
    let t = index.tables();
    let again = t.seal().unwrap();
    assert_eq!(encode(&again), encode(&index));
}

/// Two authors with one id: the record is the row the reference's `author` table
/// keeps, and the line's own author is kept beside it.
#[test]
fn an_author_that_shares_an_id_with_a_record_is_kept_beside_it() {
    use crate::gate::{Gate, Snapshot};
    let config = org_config();
    let implicit = exo_write::authors::implicit_author(&config, "old-bot");
    let mut record = exo_write::authors::implicit_author(&config, "claude-code");
    record.id = implicit.id.clone();
    let mut input = VaultInput {
        vault: "org".to_string(),
        notes: vec![(
            "notes/a.md".to_string(),
            b"# A\n\n- [fact] one #stated (by:old-bot 2026-03-02) (unsourced - owner fiat, x)\n- [fact] two #stated (by:old-bot 2026-03-03) (unsourced - owner fiat, x)\n".to_vec(),
        )],
        ..VaultInput::default()
    };
    input.log.records.insert(record.id.clone(), record.clone());
    let index = build(&config, std::slice::from_ref(&input)).unwrap();
    let t = index.tables();
    let rows: Vec<(String, u8, String)> = t
        .authors
        .iter()
        .map(|a| (a.id.clone(), a.shadow, a.actor.clone()))
        .collect();
    assert!(rows.contains(&(implicit.id.clone(), 0, "agent:claude-code".to_string())));
    assert!(rows.contains(&(implicit.id.clone(), 1, "agent:old-bot".to_string())));
    assert!(
        t.obs
            .iter()
            .all(|o| o.author_id == implicit.id && o.author_shadow == 1)
    );
    assert_eq!(decode(&encode(&index)).unwrap(), index);
    let docs: Vec<(&str, &str, &[u8])> = vec![("org", "notes/a.md", &input.notes[0].1)];
    let snapshot = Snapshot::bind(index, &docs, &config.repo_id_refs());
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let reach = exo_access::reach(&config.org, &caller.chain).unwrap();
    let gate = Gate::new(&snapshot, &reach);
    let read = crate::read::read(&gate, None, "A", None, 10, true).unwrap();
    assert_eq!(
        read.lines.unwrap()[0].author.actor,
        "agent:old-bot",
        "the line's own author"
    );
}

#[test]
fn a_note_over_the_limit_or_without_its_text_is_not_served() {
    use crate::gate::{Gate, Snapshot};
    let config = org_config();
    let mut world = World::new(&config);
    world
        .set_note(
            "org",
            "a.md",
            b"# A\n\n- [fact] small #stated (by:alex 2026-03-02) (unsourced - owner fiat, x)\n"
                .to_vec(),
        )
        .unwrap();
    world.set_oversize("org", "big/huge.md").unwrap();
    let index = world.index().unwrap();
    assert_eq!(
        index.tables().oversize,
        [("org".to_string(), "big/huge.md".to_string())]
    );
    assert_eq!(decode(&encode(&index)).unwrap(), index);
    let caller = exo_access::caller_from_flags(&config.org, "person:casey", None).unwrap();
    let reach = exo_access::reach(&config.org, &caller.chain).unwrap();
    // Bound to other bytes than the index was built from: the note has no text.
    let stale: Vec<(&str, &str, &[u8])> = vec![("org", "a.md", b"# A changed\n")];
    let snapshot = Snapshot::bind(index, &stale, &config.repo_id_refs());
    assert_eq!(snapshot.bound(), 0);
    let gate = Gate::new(&snapshot, &reach);
    assert_eq!(gate.counts().oversize, 1);
    let err = crate::read::read(&gate, None, "big/huge", None, 10, false).unwrap_err();
    assert_eq!(err.code(), "not_found");
    assert_eq!(
        err.message(),
        "the note \"big/huge\" in vault org is larger than 8 MiB, the most the server reads: it is not indexed or served (status counts it under vault.skipped.oversize)"
    );
    let err = crate::read::read(&gate, None, "a.md", None, 10, false).unwrap_err();
    assert_eq!(
        (err.code(), err.message()),
        ("not_found", "note \"a.md\" cannot be read")
    );
    // The rows are still served: they are the index's.
    let page = crate::lines::observations(
        &gate,
        None,
        None,
        &crate::lines::LineFilter::default(),
        0,
        10,
    )
    .unwrap();
    assert_eq!(page.lines.len(), 1);
}
