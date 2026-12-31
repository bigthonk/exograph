//! The gate: what a caller gets is a function of the vaults the caller may read.
//!
//! For every chain of a test organisation and a battery of every query:
//!
//! 1. no answer names a vault outside the chain's read reach, and
//! 2. the answers are the answers of the same queries over an index built from the
//!    readable vaults alone (non-interference): whatever the other vaults hold, add
//!    or lose, the caller cannot tell.

use std::collections::BTreeSet;

use exo_access::{Reach, VaultId};
use exo_text::plan::{Pattern, SearchMode};

use crate::build::{VaultInput, World, build};
use crate::citing::{notes_citing, notes_citing_repos};
use crate::gate::{Gate, Snapshot};
use crate::lines::{AuthorFilter, LineFilter, observations, supersession_chain};
use crate::links::{LinkSubject, line_texts, link_groups, links, links_walk};
use crate::read::read;
use crate::readset::{anchors, read_set};
use crate::search::{NoteQuery, search, search_groups, search_partial};
use crate::tests::kit::{LEDGER, PAYMENTS, Rng, VAULTS, chains, generated, org_config};

fn can_read(reach: &Reach, vault: &str) -> bool {
    match VaultId::parse(vault) {
        Ok(id) => reach.can_read(&id),
        Err(_) => false,
    }
}

/// Every query, over everything the inputs name. Each answer as text.
fn battery(gate: &Gate<'_>, all: &[VaultInput], with_words: bool) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut vaults: Vec<Option<&str>> = vec![None];
    for v in VAULTS {
        vaults.push(Some(v));
    }
    vaults.push(Some("team/ghost"));
    let mut names: BTreeSet<String> = BTreeSet::new();
    let mut line_ids: BTreeSet<String> = BTreeSet::new();
    let mut write_ids: BTreeSet<String> = BTreeSet::new();
    for input in all {
        for (path, bytes) in &input.notes {
            names.insert(path.clone());
            let parsed = exo_vault::parse_note(path, bytes, &[PAYMENTS, LEDGER]);
            names.insert(parsed.title.clone());
            for (k, obs) in parsed.observations.iter().enumerate() {
                if k % 3 == 0 {
                    line_ids.insert(obs.line_id.clone());
                }
            }
        }
        for e in &input.log.entries {
            write_ids.insert(e.id.clone());
        }
    }
    names.insert("Missing".to_string());
    out.push(format!("counts {:?}", gate.counts()));
    for id in &line_ids {
        for limit in [0, 1, 2, 100] {
            out.push(format!(
                "holders {id} {limit}: {:?}",
                gate.holders_of(id, limit)
            ));
        }
    }
    for vault in &vaults {
        for name in &names {
            out.push(format!(
                "read {vault:?} {name}: {:?}",
                read(gate, *vault, name, None, 400, true)
            ));
            out.push(format!(
                "read {vault:?} {name} 2..3: {:?}",
                read(gate, *vault, name, Some([2, 3]), 1, false)
            ));
            let subject = LinkSubject::Note {
                vault: vault.map(str::to_string),
                note: name.clone(),
                line_id: None,
            };
            let one = links(gate, &subject, true, true, true);
            if let Ok(list) = &one {
                for by in ["kind", "repo", "author"] {
                    out.push(format!(
                        "link_groups {by}: {:?}",
                        link_groups(gate, list, by)
                    ));
                }
                let mut from = Vec::new();
                for l in list {
                    from.push(l.from.clone());
                }
                out.push(format!("line_texts: {:?}", line_texts(gate, &from)));
            }
            out.push(format!("links {vault:?} {name}: {one:?}"));
            out.push(format!(
                "walk {vault:?} {name}: {:?}",
                links_walk(gate, &subject, true, true, &[], 4, false)
            ));
        }
        for id in &line_ids {
            for name in ["notes/n0.md", "Topic 1", "notes/n2.md"] {
                let subject = LinkSubject::Note {
                    vault: vault.map(str::to_string),
                    note: name.to_string(),
                    line_id: Some(id.clone()),
                };
                out.push(format!(
                    "links {vault:?} {name} {id}: {:?}",
                    links(gate, &subject, true, true, false)
                ));
                out.push(format!(
                    "chain {vault:?} {name} {id}: {:?}",
                    supersession_chain(gate, *vault, name, id)
                ));
            }
        }
        if let Some(v) = vault {
            for id in &write_ids {
                out.push(format!("read_set {v} {id}: {:?}", read_set(gate, v, id)));
            }
        }
        out.push(format!(
            "anchors {vault:?}: {:?}",
            anchors(gate, *vault, None)
        ));
        let filters = [
            LineFilter::default(),
            LineFilter {
                kinds: vec!["supersedes".to_string()],
                ..LineFilter::default()
            },
            LineFilter {
                provenance: vec![exo_vault::Provenance::Hunch],
                since: exo_vault::NoteDate::parse("2026-03"),
                ..LineFilter::default()
            },
            LineFilter {
                as_of: exo_vault::NoteDate::parse("2026-05-01"),
                ..LineFilter::default()
            },
            LineFilter {
                author: Some(AuthorFilter {
                    agent: Some("old-bot".to_string()),
                    ..AuthorFilter::default()
                }),
                ..LineFilter::default()
            },
        ];
        for (k, filter) in filters.iter().enumerate() {
            // The page, the next, and whether more follow.
            out.push(format!(
                "observations {vault:?} {k}: {:?}",
                observations(gate, *vault, None, filter, 0, 7)
            ));
            out.push(format!(
                "observations {vault:?} {k} +7: {:?}",
                observations(gate, *vault, Some("notes"), filter, 7, 5)
            ));
        }
        for text in [
            "ledger",
            "refund window",
            "pric",
            "topic",
            "source 0 ledger",
            "zzz",
        ] {
            for mode in [SearchMode::Words, SearchMode::Literal] {
                let mut q = NoteQuery {
                    pattern: Pattern {
                        query: text.to_string(),
                        mode,
                        case_sensitive: false,
                    },
                    vault: vault.map(str::to_string),
                    ..NoteQuery::default()
                };
                out.push(format!(
                    "search {vault:?} {text} {mode:?}: {:?}",
                    search(gate, &q)
                ));
                q.limit = 3;
                q.detailed = true;
                out.push(format!(
                    "search top {vault:?} {text} {mode:?}: {:?}",
                    search(gate, &q)
                ));
                out.push(format!(
                    "partial {vault:?} {text}: {:?}",
                    search_partial(gate, &q)
                ));
                for by in ["path", "kind", "author"] {
                    out.push(format!(
                        "groups {vault:?} {text} {by}: {:?}",
                        search_groups(gate, &q, by)
                    ));
                }
            }
        }
    }
    for repo in [PAYMENTS, LEDGER, "example.test/none/none"] {
        for path in ["", "src", "src/a.rs", "src/price.rs"] {
            out.push(format!(
                "citing {repo} {path}: {:?}",
                notes_citing(gate, repo, path, None)
            ));
            out.push(format!(
                "citing {repo} {path} 10..25: {:?}",
                notes_citing(gate, repo, path, Some([10, 25]))
            ));
            let subject = LinkSubject::Code {
                repo: repo.to_string(),
                path: if path.is_empty() {
                    None
                } else {
                    Some(path.to_string())
                },
                symbol: None,
            };
            out.push(format!(
                "code links {repo} {path}: {:?}",
                links(gate, &subject, true, true, false)
            ));
        }
        out.push(format!(
            "citing repos {repo}: {:?}",
            notes_citing_repos(gate, &[repo.to_string(), LEDGER.to_string()])
        ));
    }
    out.push(format!("has words {with_words}"));
    out
}

fn answers(
    config: &exo_write::Config,
    inputs: &[VaultInput],
    all: &[VaultInput],
    reach: &Reach,
    words: bool,
) -> Vec<String> {
    let mut world = World::new(config);
    crate::build::load(&mut world, inputs).unwrap();
    let index = world.index().unwrap();
    let docs = world.documents();
    let mut snapshot = Snapshot::bind(index, &docs, &config.repo_id_refs());
    if words {
        let w = snapshot.build_words();
        assert!(snapshot.set_words(w));
    }
    let gate = Gate::new(&snapshot, reach);
    let mut out = battery(&gate, all, true);
    out.pop();
    out
}

#[test]
fn a_caller_gets_what_the_vaults_it_reads_give_and_nothing_else() {
    let config = org_config();
    let all_chains = chains(&config);
    assert!(all_chains.len() >= 12, "{}", all_chains.len());
    let mut distinct: BTreeSet<Vec<String>> = BTreeSet::new();
    let mut answers_checked = 0usize;
    for seed in [1u64, 2, 3] {
        let inputs = generated(&config, seed);
        for (who, reach) in &all_chains {
            let mut readable: Vec<String> = Vec::new();
            for v in reach.read() {
                readable.push(v.to_string());
            }
            // One battery per reach and seed: chains with the same reach get the
            // same gate.
            if !distinct.insert({
                let mut key = readable.clone();
                key.push(seed.to_string());
                key
            }) {
                continue;
            }
            let full = answers(&config, &inputs, &inputs, reach, seed % 2 == 0);
            // 1. Nothing names a vault outside the reach.
            for v in VAULTS {
                if can_read(reach, v) {
                    continue;
                }
                let needle = format!("vault: {v:?}");
                for answer in &full {
                    assert!(
                        !answer.contains(&needle),
                        "{who} (seed {seed}) was given a row of {v}: {answer}"
                    );
                }
            }
            // 2. The same answers from the readable vaults alone.
            let mut visible: Vec<VaultInput> = Vec::new();
            for input in &inputs {
                if can_read(reach, &input.vault) {
                    visible.push(input.clone());
                }
            }
            let alone = answers(&config, &visible, &inputs, reach, seed % 2 == 1);
            assert_eq!(full.len(), alone.len());
            for k in 0..full.len() {
                assert!(
                    full[k] == alone[k],
                    "{who} (seed {seed}) can tell what it cannot read:\n with: {}\n alone: {}",
                    full[k],
                    alone[k]
                );
            }
            answers_checked += full.len();
        }
    }
    assert!(
        distinct.len() >= 12,
        "{} different reaches and seeds",
        distinct.len()
    );
    assert!(answers_checked > 10_000, "{answers_checked}");
}

/// What the hidden vaults hold may change in any way: the answers do not.
#[test]
fn changes_in_vaults_a_caller_cannot_read_change_none_of_its_answers() {
    let config = org_config();
    let inputs = generated(&config, 7);
    let other = generated(&config, 8);
    let mut rng = Rng(5);
    let mut seen: BTreeSet<Vec<String>> = BTreeSet::new();
    for (who, reach) in chains(&config) {
        let mut key = Vec::new();
        for v in reach.read() {
            key.push(v.to_string());
        }
        if !seen.insert(key) {
            continue;
        }
        let before = answers(&config, &inputs, &inputs, &reach, false);
        // Every hidden vault takes the content of another world, loses notes, or goes.
        let mut changed: Vec<VaultInput> = Vec::new();
        for input in &inputs {
            if can_read(&reach, &input.vault) {
                changed.push(input.clone());
                continue;
            }
            match rng.below(3) {
                0 => {}
                1 => {
                    for o in &other {
                        if o.vault == input.vault {
                            changed.push(o.clone());
                        }
                    }
                }
                _ => {
                    let mut less = input.clone();
                    less.notes.truncate(1);
                    less.log.entries.clear();
                    changed.push(less);
                }
            }
        }
        let after = answers(&config, &changed, &inputs, &reach, true);
        assert!(
            before == after,
            "{who} can tell that a vault it cannot read changed"
        );
    }
}

/// The modules that answer queries reach the rows through the gate only: none of
/// them names the index, the snapshot or the world.
#[test]
fn query_modules_see_rows_through_the_gate_only() {
    // The sources are read at compile time, so the test needs no files at run time:
    // under Bazel a test does not run in the package directory, as it does under cargo.
    let sources: [(&str, &str); 7] = [
        ("names", include_str!("../names.rs")),
        ("lines", include_str!("../lines.rs")),
        ("read", include_str!("../read.rs")),
        ("links", include_str!("../links.rs")),
        ("citing", include_str!("../citing.rs")),
        ("readset", include_str!("../readset.rs")),
        ("search", include_str!("../search.rs")),
    ];
    for (name, text) in &sources {
        let text = *text;
        for word in ["Index", "Snapshot", "World", "Tables", "Parts"] {
            let mut rest = text;
            loop {
                let at = match rest.find(word) {
                    Some(at) => at,
                    None => break,
                };
                let before = rest[..at].chars().next_back();
                let after = rest[at + word.len()..].chars().next();
                let whole = !before.is_some_and(|c| c.is_alphanumeric() || c == '_')
                    && !after.is_some_and(|c| c.is_alphanumeric() || c == '_');
                assert!(!whole, "src/{name}.rs names {word}");
                rest = &rest[at + word.len()..];
            }
        }
        assert!(text.contains("Gate"), "src/{name}.rs takes a gate");
    }
}

/// An index of one vault built in a world of many has the rows of the index built
/// from that vault alone, but for the ids of its notes.
#[test]
fn a_vault_is_indexed_by_itself() {
    let config = org_config();
    let inputs = generated(&config, 4);
    let all = build(&config, &inputs).unwrap().tables();
    for input in &inputs {
        let alone = build(&config, std::slice::from_ref(input))
            .unwrap()
            .tables();
        let first = all
            .notes
            .iter()
            .position(|n| n.vault == input.vault)
            .unwrap() as u32;
        let mut notes = Vec::new();
        for n in &all.notes {
            if n.vault == input.vault {
                notes.push(n.clone());
            }
        }
        assert_eq!(notes, alone.notes);
        let mut obs = Vec::new();
        for o in &all.obs {
            if all.notes[o.note as usize].vault == input.vault {
                let mut o = o.clone();
                o.note -= first;
                obs.push(o);
            }
        }
        assert_eq!(obs, alone.obs, "{}", input.vault);
        let mut rels = Vec::new();
        for r in &all.rels {
            if all.notes[r.note as usize].vault == input.vault {
                let mut r = r.clone();
                r.note -= first;
                r.to_note = r.to_note.map(|n| n - first);
                rels.push(r);
            }
        }
        assert_eq!(rels, alone.rels);
        let mut authors = Vec::new();
        for a in &all.authors {
            if a.vault == input.vault {
                authors.push(a.clone());
            }
        }
        assert_eq!(authors, alone.authors);
        let mut writes = Vec::new();
        for w in &all.writes {
            if w.vault == input.vault {
                writes.push(w.clone());
            }
        }
        assert_eq!(writes, alone.writes);
    }
}
