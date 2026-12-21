//! Authors (`src/vault/authors.rs`, `tests/legacy_stamps.rs`): records, ids, the
//! session's author, legacy names, and ids that collide.

use std::collections::BTreeMap;
use std::os::unix::fs::symlink;

use exo_access::{IdentityTrust, caller_from_flags};

use crate::authors::{
    AuthorFields, MAX_RECORD_BYTES, RecordFile, UNKNOWN, author_id, collision, config_identities,
    ensure_record, id_of, id_of_salted, implicit_author, one_line, owners_line, parse_record,
    read_record_file, read_records, render_record, same_fields, session_author, settle_id,
};
use crate::store::AgentMeta;
use crate::testkit::*;
use crate::types::{Author, AuthorKind, AuthorOrigin, Trust};

const VAULT: &str = "person/alex";

/// The version 1 record of contract 5.1.
const EXAMPLE: &str = "---\ntype: author\nid: 015ee0e9\nkind: ai\nprincipal: alex\nagent: claude-code\nmodel: anthropic/claude-fable-5-2\nmodel_trust: client-reported\nharness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: 2026-11-30\n---\n";

/// The version 2 record of contract 7.5.
const EXAMPLE_V2: &str = "---\ntype: author\nid: 6907aef2\nkind: ai\nactor: agent:review-bot\nchain: person:alice > agent:alice-assistant > agent:review-bot\nowners: agent:alice-assistant=person:alice; agent:review-bot=team:platform\nidentity_trust: credential\nmodel: anthropic/claude-opus-5-5\nmodel_trust: client-reported\nharness: claude-code 2.1.334\nharness_trust: client-reported\ncreated: 2026-11-09\n---\n";

fn map(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
    let mut out = BTreeMap::new();
    for (a, b) in pairs {
        out.insert(a.to_string(), b.to_string());
    }
    out
}

fn example() -> Author {
    Author {
        id: "015ee0e9".into(),
        kind: AuthorKind::Ai,
        actor: "agent:claude-code".into(),
        chain: vec!["agent:claude-code".into()],
        owners: map(&[("agent:claude-code", "person:alex")]),
        identity_trust: IdentityTrust::Local,
        model: Some("anthropic/claude-fable-5-2".into()),
        model_trust: Some(Trust::ClientReported),
        harness: Some("claude-code 2.1.332".into()),
        harness_trust: Some(Trust::ClientReported),
        origin: AuthorOrigin::Record,
    }
}

fn example_v2() -> Author {
    Author {
        id: "6907aef2".into(),
        kind: AuthorKind::Ai,
        actor: "agent:review-bot".into(),
        chain: vec![
            "person:alice".into(),
            "agent:alice-assistant".into(),
            "agent:review-bot".into(),
        ],
        owners: map(&[
            ("agent:alice-assistant", "person:alice"),
            ("agent:review-bot", "team:platform"),
        ]),
        identity_trust: IdentityTrust::Credential,
        model: Some("anthropic/claude-opus-5-5".into()),
        model_trust: Some(Trust::ClientReported),
        harness: Some("claude-code 2.1.334".into()),
        harness_trust: Some(Trust::ClientReported),
        origin: AuthorOrigin::Record,
    }
}

#[test]
fn the_contract_record_reads_and_writes_byte_for_byte() {
    assert_eq!(
        parse_record("6907aef2", EXAMPLE_V2.as_bytes()),
        Ok(example_v2())
    );
    assert_eq!(
        render_record(&example_v2(), None, date("2026-11-09")),
        EXAMPLE_V2
    );
    assert_eq!(id_of(&example_v2()), "6907aef2");
    assert_eq!(example_v2().actor_name(), "review-bot");
    assert_eq!(example_v2().for_whom_name(), "alice");
    assert_eq!(
        owners_line(&example_v2().chain, &example_v2().owners),
        "agent:alice-assistant=person:alice; agent:review-bot=team:platform"
    );
    // Version 1 (contract 5.1): still valid, read as a chain of one.
    assert_eq!(parse_record("015ee0e9", EXAMPLE.as_bytes()), Ok(example()));
    assert_eq!(
        author_id(&AuthorFields {
            kind: "ai",
            principal: "alex",
            agent: "claude-code",
            model: Some("anthropic/claude-fable-5-2"),
            model_trust: Some("client-reported"),
            harness: Some("claude-code 2.1.332"),
            harness_trust: Some("client-reported"),
        }),
        "015ee0e9"
    );
}

#[test]
fn a_human_record_has_no_model() {
    let v1 = "---\ntype: author\nid: 2911fed2\nkind: human\nprincipal: alex\nagent: alex\ncreated: 2026-12-02\n---\n";
    let human = parse_record("2911fed2", v1.as_bytes()).unwrap();
    assert_eq!(human.chain, ["person:alex"]);
    assert_eq!(
        (human.actor.as_str(), human.kind),
        ("person:alex", AuthorKind::Human)
    );
    assert!(human.owners.is_empty());
    assert_eq!(human.identity_trust, IdentityTrust::Local);
    let mut person = Author {
        id: String::new(),
        kind: AuthorKind::Human,
        actor: "person:alice".into(),
        chain: vec!["person:alice".into()],
        owners: BTreeMap::new(),
        identity_trust: IdentityTrust::Local,
        model: None,
        model_trust: None,
        harness: None,
        harness_trust: None,
        origin: AuthorOrigin::Record,
    };
    person.id = id_of(&person);
    let text = render_record(&person, None, date("2026-12-03"));
    assert_eq!(
        text,
        format!(
            "---\ntype: author\nid: {}\nkind: human\nactor: person:alice\nchain: person:alice\nidentity_trust: local\ncreated: 2026-12-03\n---\n",
            person.id
        )
    );
    assert_eq!(parse_record(&person.id, text.as_bytes()), Ok(person));
}

#[test]
fn records_that_do_not_validate_are_rejected() {
    // Each is some reason, and the same record under its own name is fine.
    assert!(parse_record("6907aef2", EXAMPLE_V2.as_bytes()).is_ok());
    let cases: Vec<(&str, String)> = vec![
        ("00000000", EXAMPLE_V2.to_string()),
        (
            "6907aef2",
            EXAMPLE_V2.replace("id: 6907aef2", "id: 00000000"),
        ),
        ("6907aef2", EXAMPLE_V2.replace("kind: ai", "kind: robot")),
        ("6907aef2", EXAMPLE_V2.replace("type: author", "type: note")),
        (
            "6907aef2",
            EXAMPLE_V2.replace("model: anthropic/claude-opus-5-5", "model: other/model"),
        ),
        (
            "6907aef2",
            EXAMPLE_V2.replace("identity_trust: credential", "identity_trust: local"),
        ),
        (
            "6907aef2",
            EXAMPLE_V2.replace("team:platform", "team:other"),
        ),
        (
            "6907aef2",
            EXAMPLE_V2.replace("model_trust: client-reported\n", ""),
        ),
        ("6907aef2", EXAMPLE_V2.replace("---\ntype", "type")),
        (
            "6907aef2",
            EXAMPLE_V2.replace("actor: agent:review-bot", "actor: agent:other"),
        ),
        (
            "6907aef2",
            EXAMPLE_V2.replace("kind: ai\n", "kind: ai\nprincipal: alice\n"),
        ),
        ("6907aef2", String::new()),
        (
            "015ee0e9",
            EXAMPLE.replace("principal: alex", "principal: blake"),
        ),
        ("015ee0e9", EXAMPLE.replace("agent: claude-code\n", "")),
        ("015EE0E9", EXAMPLE.replace("015ee0e9", "015EE0E9")),
    ];
    let mut accepted = Vec::new();
    for (i, (stem, text)) in cases.iter().enumerate() {
        match parse_record(stem, text.as_bytes()) {
            Ok(_) => accepted.push(i),
            Err(reason) => assert!(!reason.is_empty(), "{text}"),
        }
    }
    assert_eq!(accepted, Vec::<usize>::new());
    assert!(parse_record("6907aef2", b"\xff\xfe").is_err());
    // Text after the frontmatter is the owner's: the record is still read.
    assert!(parse_record("6907aef2", format!("{EXAMPLE_V2}body\n").as_bytes()).is_ok());
    // `created` is not part of the id and is not read: the record stays the author's
    // whatever it says.
    for created in ["created: 2027-01-01\n", "created: yesterday\n", ""] {
        let text = EXAMPLE_V2.replace("created: 2026-11-09\n", created);
        assert_eq!(
            parse_record("6907aef2", text.as_bytes()),
            Ok(example_v2()),
            "{created:?}"
        );
    }
}

#[test]
fn implicit_authors_follow_the_legacy_table() {
    let mut config = config();
    config.legacy.insert("claude".into(), AuthorKind::Ai);
    config.legacy.insert("alex".into(), AuthorKind::Human);
    let alex = implicit_author(&config, "alex");
    assert_eq!(alex.kind, AuthorKind::Human);
    assert_eq!(
        alex.id, "2911fed2",
        "the id a version 1 record of the same fields has"
    );
    assert_eq!(alex.origin, AuthorOrigin::Implicit);
    assert_eq!(alex.chain, ["person:alex"]);
    let claude = implicit_author(&config, "claude");
    assert_eq!(
        (claude.kind, claude.actor.as_str()),
        (AuthorKind::Ai, "agent:claude")
    );
    assert!(claude.owners.is_empty(), "the line records no owner");
    assert_eq!(claude.for_whom_name(), "claude");
    assert_eq!(claude.model, None);
    let stranger = implicit_author(&config, "gpt");
    assert_eq!(stranger.kind, AuthorKind::Unknown);
    assert_eq!(implicit_author(&config, UNKNOWN).kind, AuthorKind::Unknown);
    assert_ne!(stranger.id, claude.id);
    // People are people, other names agents, and no owner is guessed.
    let v2 = team_config();
    let alice = implicit_author(&v2, "alice");
    assert_eq!(
        (alice.actor.as_str(), alice.owners.len()),
        ("person:alice", 0)
    );
    let juno = implicit_author(&v2, "juno");
    assert_eq!((juno.actor.as_str(), juno.owners.len()), ("agent:juno", 0));
}

#[test]
fn implicit_authors_take_their_kind_from_the_agents_table() {
    let mut config = config();
    config.legacy.insert("both".into(), AuthorKind::Human);
    let mut org = exo_access::OrgBuilder::new();
    org.person("alex", &[]).unwrap();
    for agent in ["claude-code", "desk", "both"] {
        org.agent(agent, Some("person:alex"), &[], None).unwrap();
    }
    config.org = org.finish().unwrap();
    config.agent_meta.insert(
        "desk".into(),
        AgentMeta {
            kind: AuthorKind::Human,
            model: None,
            harness: None,
        },
    );
    assert_eq!(implicit_author(&config, "claude-code").kind, AuthorKind::Ai);
    assert_eq!(implicit_author(&config, "desk").kind, AuthorKind::Human);
    assert_eq!(implicit_author(&config, "both").kind, AuthorKind::Human);
    assert_eq!(implicit_author(&config, "gpt").kind, AuthorKind::Unknown);
    let v2 = team_config();
    assert_eq!(implicit_author(&v2, "juno").kind, AuthorKind::Ai);
    assert_eq!(implicit_author(&v2, "alice").kind, AuthorKind::Unknown);
}

#[test]
fn the_session_author_and_its_trust_labels() {
    let config = config();
    let agent = caller(&config, "claude-code");
    // Reported by the client: labelled so.
    let a = session_author(
        &config,
        agent.as_ref(),
        Some("anthropic/claude-fable-5-2"),
        Some("claude-code 2.1.332"),
    )
    .unwrap();
    assert_eq!(a.id, "5d4553b9");
    assert_eq!(
        (a.model_trust, a.harness_trust),
        (Some(Trust::ClientReported), Some(Trust::ClientReported))
    );
    assert_eq!(a.chain, ["person:alex", "agent:claude-code"]);
    assert_eq!(a.actor_name(), "claude-code");
    assert_eq!(a.for_whom_name(), "alex");
    // Nothing reported: no model, no harness, no labels; another author.
    let bare = session_author(&config, agent.as_ref(), None, None).unwrap();
    assert_eq!(
        (
            bare.model.clone(),
            bare.model_trust,
            bare.harness.clone(),
            bare.harness_trust
        ),
        (None, None, None, None)
    );
    assert_ne!(bare.id, a.id);
    assert_eq!(bare.id, id_of(&bare));
    // A client name of several lines or with characters a line must not hold is one
    // line or nothing.
    let odd = session_author(&config, agent.as_ref(), None, Some("  name\n1.0  ")).unwrap();
    assert_eq!(odd.harness.as_deref(), one_line("  name\n1.0  ").as_deref());
    assert!(!odd.harness.clone().unwrap_or_default().contains('\n'));
    // A person writing by hand is human; with nothing reported, the plainest author.
    let alex = caller(&config, "alex");
    let person = session_author(&config, alex.as_ref(), None, None).unwrap();
    assert_eq!(person.kind, AuthorKind::Human);
    assert_eq!((person.model.clone(), person.model_trust), (None, None));
    assert_eq!(person.id, "21087dc5");
    assert!(person.owners.is_empty());
    // What the client of a person reports is recorded as for any caller.
    let helped = session_author(
        &config,
        alex.as_ref(),
        Some("anthropic/claude-fable-5-2"),
        None,
    )
    .unwrap();
    assert_eq!(helped.kind, AuthorKind::Human);
    assert_eq!(helped.model_trust, Some(Trust::ClientReported));
    // No caller: refused.
    let error = session_author(&config, None, None, None).unwrap_err();
    assert_eq!(error.code(), "refused");
    // A delegation: every agent of the chain is listed with its owner.
    let team = team_config();
    let via = caller_from_flags(&team.org, "agent:alice-assistant", Some("person:alice")).unwrap();
    let delegated = session_author(&team, Some(&via), None, None).unwrap();
    assert_eq!(delegated.chain, ["person:alice", "agent:alice-assistant"]);
    assert_eq!(
        delegated.owners,
        map(&[("agent:alice-assistant", "person:alice")])
    );
}

#[test]
fn a_record_is_written_once_and_never_rewritten() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    let path = format!(".exograph/authors/{}.md", first.author.id);
    let record = kit.read(VAULT, &path);
    assert!(record.contains("created: 2026-11-30\n"));
    // A later day, the same author: the record is not touched.
    let mut w = writer(who.as_ref(), 2);
    w.today = date("2026-12-05");
    w.now += 5 * 86_400;
    let second = kit
        .append(&w, &add("a.md", &first.checksum, "Later"))
        .unwrap();
    assert_eq!(second.author, first.author);
    assert_eq!(kit.read(VAULT, &path), record);
    let records = read_records(&kit.vault(VAULT)).unwrap();
    assert_eq!(records.valid.len(), 1);
    assert_eq!(records.valid.get(&first.author.id), Some(&first.author));
    assert!(records.rejected.is_empty());
}

#[test]
fn a_record_that_is_not_valid_or_a_link_stops_the_write() {
    let config = config();
    let who = caller(&config, "claude-code");
    let author = session_author(&config, who.as_ref(), None, Some("claude-code 2.1.332")).unwrap();
    let name = format!(".exograph/authors/{}.md", author.id);
    // Damaged.
    let kit = Kit::new();
    kit.write(VAULT, &name, "not a record");
    let error = kit.refused(&writer(who.as_ref(), 1), &create("a.md", "A"), "internal");
    assert!(
        error.to_string().contains("exists and is not valid"),
        "{error}"
    );
    assert!(
        error
            .to_string()
            .ends_with("it is never rewritten, so nothing was written"),
        "{error}"
    );
    // Too large to be one.
    let kit = Kit::new();
    kit.write(VAULT, &name, &"x".repeat(MAX_RECORD_BYTES as usize + 1));
    let error = kit.refused(&writer(who.as_ref(), 1), &create("a.md", "A"), "internal");
    assert!(
        error.to_string().contains("it is too large to be a record"),
        "{error}"
    );
    // A link to a file outside, even to a valid record: never opened.
    let kit = Kit::new();
    let outside = kit.tmp.path().join("record.md");
    std::fs::write(&outside, render_record(&author, None, date("2026-11-30"))).unwrap();
    std::fs::create_dir_all(kit.vault_dir(VAULT).join(".exograph/authors")).unwrap();
    symlink(&outside, kit.vault_dir(VAULT).join(&name)).unwrap();
    let error = kit.refused(&writer(who.as_ref(), 1), &create("a.md", "A"), "refused");
    assert!(
        error.to_string().ends_with(
            "is a symbolic link; author records are only read and written inside the vault"
        ),
        "{error}"
    );
    assert_eq!(
        read_record_file(&kit.vault_dir(VAULT).join(&name)).unwrap(),
        RecordFile::Link
    );
    // The reader lists what it rejects, and reads the rest.
    kit.write(VAULT, ".exograph/authors/015ee0e9.md", EXAMPLE);
    kit.write(VAULT, ".exograph/authors/ffffffff.md", "junk");
    kit.write(VAULT, ".exograph/authors/readme.txt", "not a record file");
    let records = read_records(&kit.vault(VAULT)).unwrap();
    let valid: Vec<&String> = records.valid.keys().collect();
    assert_eq!(valid, ["015ee0e9"]);
    let rejected: Vec<&str> = records
        .rejected
        .iter()
        .map(|(name, _)| name.as_str())
        .collect();
    assert_eq!(
        rejected,
        ["ffffffff.md"],
        "a link is not opened, and not listed"
    );
}

#[test]
fn an_id_taken_by_another_author_is_not_shared() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let author =
        session_author(&kit.config, who.as_ref(), None, Some("claude-code 2.1.332")).unwrap();
    // Another author's valid record sits under this author's id: a made collision.
    // (Made here by hand: the record's own fields hash to another id, so it is
    // rejected by the reader, and the write refuses rather than rewrite it.)
    let mut other = author.clone();
    other.harness = Some("something else".into());
    let name = format!(".exograph/authors/{}.md", author.id);
    kit.write(
        VAULT,
        &name,
        &render_record(&other, None, date("2026-01-01")),
    );
    let error = kit.refused(&writer(who.as_ref(), 1), &create("a.md", "A"), "internal");
    assert!(
        error.to_string().contains("exists and is not valid"),
        "{error}"
    );

    // A dangling link holds the name: the author takes a salted id of its own, and
    // keeps it on the next write.
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join(".exograph/authors");
    std::fs::create_dir_all(&dir).unwrap();
    symlink(
        kit.tmp.path().join("nothing"),
        dir.join(format!("{}.md", author.id)),
    )
    .unwrap();
    let root = kit.vault(VAULT);
    let (settled, salt) = settle_id(&root, author.clone(), &mut SeqRandom(5)).unwrap();
    let salt = salt.unwrap();
    assert_eq!(salt.len(), 16);
    assert_ne!(settled.id, author.id);
    assert_eq!(settled.id, id_of_salted(&author, Some(&salt)));
    assert!(same_fields(&settled, &author));
    ensure_record(
        &root,
        &settled,
        Some(&salt),
        date("2026-11-30"),
        &mut SeqRandom(6),
    )
    .unwrap();
    let text = kit.read(VAULT, &format!(".exograph/authors/{}.md", settled.id));
    assert!(text.contains(&format!("salt: {salt}\n")), "{text}");
    assert_eq!(
        parse_record(&settled.id, text.as_bytes()),
        Ok(settled.clone())
    );
    // Again, with other random bytes: the record it has is found, no new salt.
    let (again, salt) = settle_id(&root, author.clone(), &mut SeqRandom(99)).unwrap();
    assert_eq!((again.id.as_str(), salt), (settled.id.as_str(), None));
    ensure_record(&root, &again, None, date("2026-12-01"), &mut SeqRandom(7)).unwrap();
    // Through the whole call too.
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    assert_eq!(first.author.id, settled.id);
    assert!(
        kit.read(VAULT, "a.md")
            .contains(&format!("(by:claude-code@{} 2026-11-30)", settled.id))
    );
    // No link: nothing to settle.
    let plain = Kit::new();
    let (same, salt) = settle_id(&plain.vault(VAULT), author.clone(), &mut NoRandom).unwrap();
    assert_eq!((same, salt), (author, None));
}

#[test]
fn the_ids_the_config_defines_are_not_taken_by_others() {
    let mut config = config();
    config.legacy.insert("claude".into(), AuthorKind::Ai);
    let identities = config_identities(&config);
    assert!(!identities.is_empty());
    for known in &identities {
        assert!(
            collision(&identities, known).is_none(),
            "an author does not collide with itself"
        );
        // Another author under the same id does.
        let mut other = known.clone();
        other.actor = "agent:someone-else".into();
        other.chain = vec!["agent:someone-else".into()];
        assert_eq!(collision(&identities, &other), Some(known));
    }
    let who = caller(&config, "claude-code");
    let author = session_author(&config, who.as_ref(), None, None).unwrap();
    assert!(collision(&identities, &author).is_none());
}
