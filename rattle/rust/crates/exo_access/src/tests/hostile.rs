//! Input no honest caller sends: tokens, credential files, identities and config
//! tables made to break the parsers. Nothing here may panic, and nothing may be
//! accepted that the reference refuses.

use std::cell::Cell;

use exo_hash::sha256_hex;

use super::support::{NOW, SeqRandom, chain, small_org};
use crate::credential::{authenticate, authenticate_line, issue, load};
use crate::store::{CredentialStore, MemStore};
use crate::stored::{from_json, to_json};
use crate::token::{ID_BYTES, SECRET_BYTES, format_token, is_id, token_hash, token_id};
use crate::{Chain, Identity, OrgBuilder, Result, VaultId, is_name};

/// A store that counts how often it is read.
struct Spy {
    inner: MemStore,
    reads: Cell<usize>,
}

impl CredentialStore for Spy {
    fn read(&self, id: &str) -> Result<Option<String>> {
        self.reads.set(self.reads.get() + 1);
        self.inner.read(id)
    }
    fn write(&mut self, id: &str, text: &str, create: bool) -> Result<()> {
        self.inner.write(id, text, create)
    }
    fn names(&self) -> Result<Vec<String>> {
        self.inner.names()
    }
    fn remove(&mut self, id: &str) -> Result<bool> {
        self.inner.remove(id)
    }
    fn describe(&self, id: &str) -> String {
        self.inner.describe(id)
    }
}

const ID: &str = "3f9a0c1d2b4e";

fn secret() -> String {
    "ab".repeat(SECRET_BYTES)
}

#[test]
fn a_token_is_exactly_prefix_id_underscore_and_64_hex_digits() {
    let good = format!("exg_{ID}_{}", secret());
    assert_eq!(token_id(&good), Some(ID));
    let (id, token) = format_token(&[0x3f, 0x9a, 0x0c, 0x1d, 0x2b, 0x4e], &[0xab; SECRET_BYTES]);
    assert_eq!((id.as_str(), token.as_str()), (ID, good.as_str()));
    assert_eq!(ID_BYTES * 2, ID.len());

    let s = secret();
    let long = "a".repeat(1 << 20);
    let hostile: Vec<String> = vec![
        String::new(),
        "exg".into(),
        "exg_".into(),
        "exg__".into(),
        format!("exg_{ID}"),
        format!("exg_{ID}_"),
        format!("exg_{ID}{s}"),
        format!("exg_{ID}__{s}"),
        format!("exg_{ID}_{s}_"),
        format!("exg_{ID}_{s}_{s}"),
        format!("exg_{ID}_{s}0"),
        format!("exg_{ID}_{}", &s[1..]),
        format!("exg_{ID}0_{s}"),
        format!("exg_{}_{s}", &ID[1..]),
        format!("exg__{s}"),
        format!("EXG_{ID}_{s}"),
        format!("Exg_{ID}_{s}"),
        format!("exg-{ID}-{s}"),
        format!(" exg_{ID}_{s}"),
        format!("exg_{ID}_{s} "),
        format!("exg_{ID}_{s}\n"),
        format!("exg_{ID}_{s}\r\n"),
        format!("exg_{ID}_{s}\0"),
        format!("\0exg_{ID}_{s}"),
        format!("Bearer exg_{ID}_{s}"),
        format!("exg_{}_{s}", ID.to_uppercase()),
        format!("exg_{ID}_{}", s.to_uppercase()),
        format!("exg_3f9a0c1d2b4g_{s}"),
        format!("exg_{ID}_{}g", &s[1..]),
        // Path shapes of the right length.
        format!("exg_../vaults/ab_{s}"),
        format!("exg_../../../../_{s}"),
        format!("exg_/etc/passwd0_{s}"),
        format!("exg_......json.._{s}"),
        format!("exg_abcdef/bcdef_{s}"),
        format!("exg_abcdef\\bcdef_{s}"),
        format!("exg_abcde\0abcdef_{s}"),
        format!("exg_%2e%2e%2fabc_{s}"),
        // Characters that are digits or letters to Unicode, and not hex digits here.
        format!("exg_\u{ff13}f9a0c1d2b4e_{s}"),
        format!("exg_\u{663}\u{663}\u{663}\u{663}\u{663}\u{663}_{s}"),
        format!("exg_{ID}_{}\u{ff41}", &s[3..]),
        format!("exg_{ID}_{}", "\u{e9}".repeat(32)),
        format!("exg_{}_{s}", "\u{e9}".repeat(6)),
        format!("exg_{ID}_{}\u{301}", &s[2..]),
        format!("exg_{ID}\u{200b}_{s}"),
        format!("\u{feff}exg_{ID}_{s}"),
        "exg_\u{1f600}".into(),
        "\u{1f600}".into(),
        "_".repeat(200),
        format!("exg_{long}"),
        format!("exg_{ID}_{long}"),
        format!("exg_{long}_{s}"),
        long.clone(),
    ];
    let mut spy = Spy {
        inner: MemStore::new(),
        reads: Cell::new(0),
    };
    // A file under every name a careless join could reach.
    spy.inner.plant(ID, "{}");
    for token in &hostile {
        assert_eq!(token_id(token), None, "{:?}", &token[..token.len().min(80)]);
        assert!(authenticate(&spy, token, NOW).is_none());
        assert!(authenticate_line(&spy, token, NOW).is_none());
        // The hash is still defined: it is taken before the shape is looked at.
        assert_eq!(token_hash(token).len(), 32);
    }
    assert_eq!(spy.reads.get(), 0, "a malformed token read a file");
    // A well-formed token for an id that has no file reads once and is refused.
    assert!(authenticate(&spy, &format!("exg_000000000000_{s}"), NOW).is_none());
    assert_eq!(spy.reads.get(), 1);
    // Cutting a token anywhere, in the middle of a character too, never panics.
    let odd = format!("exg_{ID}_\u{e9}\u{1f600}{s}");
    for end in 0..odd.len() {
        if let Some(cut) = odd.get(..end) {
            assert_eq!(token_id(cut), None);
        }
    }
    for end in 0..good.len() {
        assert_eq!(token_id(&good[..end]), None, "{end}");
    }
}

#[test]
fn ids_are_twelve_lowercase_hex_digits_and_nothing_else() {
    assert!(is_id("000000000000"));
    assert!(is_id("abcdef012345"));
    for bad in [
        "",
        "abcdef01234",
        "abcdef0123456",
        "ABCDEF012345",
        "abcdef01234g",
        "../vaults/ab",
        "abcdef/12345",
        "abcdef.12345",
        "abcdef 12345",
        "abcdef01234\n",
        "\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}",
        "abcdef01234\u{0}",
    ] {
        assert!(!is_id(bad), "{bad:?}");
    }
}

/// A credential and its file's text.
fn sample() -> (crate::Credential, String) {
    let mut store = MemStore::new();
    let org = small_org();
    let issued = issue(
        &mut store,
        &mut SeqRandom(40),
        &org,
        chain("person:alice > agent:alice-assistant"),
        Some(NOW + 60),
        NOW,
    )
    .unwrap();
    let text = store.read(&issued.credential.id).unwrap().unwrap();
    (issued.credential, text)
}

#[test]
fn the_stored_form_reads_back_whatever_is_set() {
    let (base, text) = sample();
    assert_eq!(from_json(&text), Ok(base.clone()));
    for (expires, revoked, parent) in [
        (None, None, None),
        (Some(NOW + 1), None, None),
        (None, Some(NOW + 2), None),
        (None, None, Some("0a1b2c3d4e5f")),
        (Some(NOW + 1), Some(NOW + 2), Some("0a1b2c3d4e5f")),
        (Some(0), Some(-1), None),
        (Some(253_402_300_799), None, None),
    ] {
        let mut c = base.clone();
        c.expires = expires;
        c.revoked = revoked;
        c.parent = parent.map(str::to_string);
        assert_eq!(from_json(&to_json(&c)), Ok(c.clone()), "{c:?}");
    }
    // The shape of the contract's example, key for key.
    let mut c = base.clone();
    c.parent = Some("0a1b2c3d4e5f".to_string());
    c.revoked = Some(NOW + 30);
    assert_eq!(
        to_json(&c),
        format!(
            "{{\"v\":1,\"id\":\"{}\",\"chain\":\"person:alice > agent:alice-assistant\",\"created\":\"2026-11-30T22:14:05Z\",\"expires\":\"2026-11-30T22:15:05Z\",\"parent\":\"0a1b2c3d4e5f\",\"revoked\":\"2026-11-30T22:14:35Z\",\"token_sha256\":\"{}\"}}",
            c.id,
            exo_hash::hex_encode(&c.token_sha256)
        )
    );
}

#[test]
fn json_that_serde_would_read_the_same_is_read_the_same() {
    let (base, text) = sample();
    let body = text.trim_end();
    let id = &base.id;
    let hash = sha256_hex(b"x");
    // Spaces, any key order, null for a key without a value, and escapes.
    let spaced = body
        .replace("\":", "\" :\t")
        .replace(",\"", " ,\r\n \"")
        .replace('{', " {\n")
        .replace('}', "\n}\n\n");
    assert_eq!(from_json(&spaced), Ok(base.clone()));
    let reordered = format!(
        "{{\"token_sha256\":\"{hash}\",\"created\":\"2026-12-01T00:00:00Z\",\"revoked\":null,\"parent\":null,\"chain\":\"person:bob\",\"expires\":null,\"id\":\"{id}\",\"v\":1}}"
    );
    let c = from_json(&reordered).unwrap();
    assert_eq!(c.chain, chain("person:bob"));
    assert_eq!((c.expires, c.revoked, c.parent.clone()), (None, None, None));
    assert_eq!(c.created, 1_796_083_200);
    let escaped = reordered
        .replace("person:bob", "p\\u0065rson\\u003Abob")
        .replace("2026-12-01T", "2026-12-01\\u0054")
        .replace("\"v\"", "\"\\u0076\"");
    assert_eq!(from_json(&escaped), Ok(c.clone()));
    // An offset and a fraction in a time, as RFC 3339 allows.
    let offset = reordered.replace("2026-12-01T00:00:00Z", "2026-12-01T02:00:00.5+02:00");
    assert_eq!(from_json(&offset), Ok(c));
}

#[test]
fn a_file_that_is_not_exactly_a_credential_is_not_one() {
    let (base, text) = sample();
    let body = text.trim_end().to_string();
    let id = base.id.clone();
    let swap = |from: &str, to: &str| {
        let out = body.replace(from, to);
        assert_ne!(out, body, "{from:?} is not in the file");
        out
    };
    let deep = "[".repeat(200_000);
    let bad: Vec<String> = vec![
        String::new(),
        " ".into(),
        "null".into(),
        "1".into(),
        "\"x\"".into(),
        "[]".into(),
        "{}".into(),
        "{".into(),
        "}".into(),
        "{,}".into(),
        format!("[{body}]"),
        format!("{body}{body}"),
        format!("{body},"),
        format!("{body}x"),
        format!("{body}\0"),
        format!("\u{feff}{body}"),
        format!("// c\n{body}"),
        // Keys: unknown, twice, missing, not strings.
        swap("{\"v\":1,", "{\"v\":1,\"admin\":true,"),
        swap("{\"v\":1,", "{\"v\":1,\"v\":1,"),
        swap("{\"v\":1,", "{\"v\":1,\"V\":1,"),
        swap("\"chain\":", "\"chain\":\"person:bob\",\"chain\":"),
        swap("{\"v\":1,", "{"),
        swap("\"id\":", "\"ID\":"),
        swap("\"id\":", "id:"),
        swap("\"id\":", "'id':"),
        swap(&format!("\"id\":\"{id}\","), ""),
        swap("\"chain\":\"person:alice > agent:alice-assistant\",", ""),
        swap("\"created\":\"2026-11-30T22:14:05Z\",", ""),
        body[..body.rfind(",\"token_sha256\"").unwrap()].to_string() + "}",
        // v.
        swap("\"v\":1", "\"v\":2"),
        swap("\"v\":1", "\"v\":0"),
        swap("\"v\":1", "\"v\":-1"),
        swap("\"v\":1", "\"v\":01"),
        swap("\"v\":1", "\"v\":1.0"),
        swap("\"v\":1", "\"v\":1e0"),
        swap("\"v\":1", "\"v\":+1"),
        swap("\"v\":1", "\"v\":\"1\""),
        swap("\"v\":1", "\"v\":true"),
        swap("\"v\":1", "\"v\":null"),
        swap("\"v\":1", "\"v\":4294967297"),
        swap("\"v\":1", "\"v\":18446744073709551617"),
        swap("\"v\":1", &format!("\"v\":1{}", "0".repeat(5000))),
        swap("\"v\":1", "\"v\":"),
        swap("\"v\":1", "\"v\":[1]"),
        swap("\"v\":1", &format!("\"v\":{deep}")),
        // id and parent.
        swap(&id, "../vaults/ab"),
        swap(&id, &id.to_uppercase()),
        swap(&id, &format!("{id}0")),
        swap(&id, ""),
        swap(&format!("\"{id}\""), "null"),
        swap(&format!("\"{id}\""), "123456789012"),
        swap("\"created\":", "\"parent\":\"../evil\",\"created\":"),
        swap("\"created\":", "\"parent\":\"\",\"created\":"),
        swap("\"created\":", "\"parent\":12,\"created\":"),
        swap("\"created\":", "\"parent\":\"0A1B2C3D4E5F\",\"created\":"),
        // chain.
        swap("person:alice > agent:alice-assistant", ""),
        swap("person:alice > agent:alice-assistant", "alice"),
        swap("person:alice > agent:alice-assistant", "team:platform"),
        swap(
            "person:alice > agent:alice-assistant",
            "person:alice > person:bob",
        ),
        swap(
            "person:alice > agent:alice-assistant",
            "person:alice > agent:a > agent:a",
        ),
        swap(
            "person:alice > agent:alice-assistant",
            "person:a > agent:b > agent:c > agent:d > agent:e > agent:f > agent:g > agent:h > agent:i",
        ),
        swap(
            "person:alice > agent:alice-assistant",
            "person:alice\\u0000",
        ),
        swap(
            "\"person:alice > agent:alice-assistant\"",
            "[\"person:alice\"]",
        ),
        swap("\"person:alice > agent:alice-assistant\"", "null"),
        // Times.
        swap("2026-11-30T22:14:05Z", "2026-11-30"),
        swap("2026-11-30T22:14:05Z", "1796076845"),
        swap("\"2026-11-30T22:14:05Z\"", "1796076845"),
        swap("2026-11-30T22:14:05Z", "2026-02-30T00:00:00Z"),
        swap("2026-11-30T22:15:05Z", "8215747-12-14T00:00:00Z"),
        swap("2026-11-30T22:15:05Z", "never"),
        swap("\"2026-11-30T22:15:05Z\"", "false"),
        swap("\"created\":", "\"revoked\":\"yes\",\"created\":"),
        swap("\"created\":", "\"revoked\":true,\"created\":"),
        // The hash.
        swap("\"token_sha256\":\"", "\"token_sha256\":\"0"),
        swap("\"token_sha256\":\"", "\"token_sha256\":\"00"),
        body[..body.len() - 3].to_string() + "\"}",
        body[..body.len() - 3].to_string() + "G\"}",
        body[..body.len() - 3].to_string() + "A\"}",
        // Strings.
        swap("person:alice", "person:alice\n"),
        swap("person:alice", "person:alice\t"),
        swap("person:alice", "person:alice\\x41"),
        swap("person:alice", "person:alice\\u00"),
        swap("person:alice", "person:alice\\ud83d"),
        swap("person:alice", "person:alice\\ude00"),
        swap("person:alice", "person:alice\\ud83d\\u0041"),
        swap("person:alice", "person:alice\\ud83d\\ud83d"),
        swap("person:alice", "person:alice\\"),
        swap("\"person:alice", "'person:alice"),
        swap("alice-assistant\"", "alice-assistant"),
    ];
    for (i, text) in bad.iter().enumerate() {
        let shown = &text[..text.len().min(120)];
        assert!(from_json(text).is_err(), "case {i} was read: {shown:?}");
    }
    // The same through `load`: an error for the operator, never a credential.
    let mut store = MemStore::new();
    for (i, text) in bad.iter().enumerate() {
        store.write(&id, text, false).unwrap();
        assert!(load(&store, &id).is_err(), "case {i}");
        let token = format!("exg_{id}_{}", secret());
        assert!(authenticate(&store, &token, NOW).is_none(), "case {i}");
    }
}

/// Every cut of a good file and every change of one byte of it: read or refused, never
/// a panic, and never another credential's id or a chain that is not a chain.
#[test]
fn cut_and_changed_files_never_panic() {
    let (base, text) = sample();
    let body = text.trim_end();
    for end in 0..body.len() {
        assert!(from_json(&body[..end]).is_err(), "cut at {end}");
    }
    let bytes = body.as_bytes();
    let mut read = 0;
    for at in 0..bytes.len() {
        for change in [
            0u8, b'"', b'\\', b'{', b'}', b',', b':', b' ', b'0', b'u', 0x7f,
        ] {
            let mut changed = bytes.to_vec();
            if changed[at] == change {
                continue;
            }
            changed[at] = change;
            let text = String::from_utf8(changed).unwrap();
            if let Ok(c) = from_json(&text) {
                read += 1;
                assert!(is_id(&c.id), "{text}");
                assert!(!c.chain.is_empty() && c.chain.len() <= Chain::MAX_LEN);
                // What was read prints as a file that reads back the same.
                assert_eq!(from_json(&to_json(&c)), Ok(c.clone()), "{text}");
            }
        }
    }
    // Some changes do give a credential (another digit in a time or the hash).
    assert!(read > 0);
    assert_eq!(from_json(body), Ok(base));
}

#[test]
fn names_identities_and_chains_from_outside() {
    for good in ["a", "0", "a-", "a--b", "4o", "aB", "a0-Z"] {
        assert!(is_name(good), "{good}");
    }
    let long = "a".repeat(100_000);
    assert!(is_name(&long));
    for bad in [
        "",
        "-",
        "-a",
        "A",
        "Ab",
        "a b",
        "a_b",
        "a.b",
        "a/b",
        "a\\b",
        "..",
        ".",
        "a:b",
        "a>b",
        "a\n",
        "a\0",
        " a",
        "\u{e9}",
        "a\u{e9}",
        "\u{ff41}",
        "a\u{200b}",
        "a\u{301}",
    ] {
        assert!(!is_name(bad), "{bad:?}");
        assert!(Identity::person(bad).is_err(), "{bad:?}");
        assert!(Identity::parse(&format!("agent:{bad}")).is_err(), "{bad:?}");
        assert!(VaultId::person(bad).is_err(), "{bad:?}");
        assert!(VaultId::parse(&format!("team/{bad}")).is_err(), "{bad:?}");
    }
    for bad in [
        "",
        ":",
        "::",
        "person",
        "person:",
        ":alice",
        "person::alice",
        "person:alice:bob",
        "Person:alice",
        "person :alice",
        "person: alice",
        "persona:alice",
        "org:x",
        "\u{e9}:a",
    ] {
        assert!(Identity::parse(bad).is_err(), "{bad:?}");
    }
    for bad in [
        "",
        ">",
        " > ",
        "person:alice >",
        "> person:alice",
        "person:alice >> agent:juno",
        "person:alice > > agent:juno",
        "person:alice, agent:juno",
        "person:alice agent:juno",
        "person:alice > team:platform",
        "agent:a > person:alice",
        "agent:a > agent:a",
        "person:alice > agent:a > agent:b > agent:a",
        "person:a>agent:b>agent:c>agent:d>agent:e>agent:f>agent:g>agent:h>agent:i",
    ] {
        let err = Chain::parse(bad).unwrap_err();
        assert_eq!(err.code(), "invalid_argument", "{bad:?}");
    }
    // A very long chain is refused by its length, whatever else is wrong with it.
    let many = vec!["agent:a"; 50_000].join(">");
    assert!(Chain::parse(&many).is_err());
    // Whitespace around `>` is trimmed, as the reference trims it.
    assert_eq!(
        Chain::parse("\tperson:alice\u{a0}>\n agent:juno ").unwrap(),
        chain("person:alice > agent:juno")
    );
}

#[test]
fn a_config_that_breaks_a_rule_is_refused_with_the_references_words() {
    let err = |build: fn(&mut OrgBuilder) -> Result<()>| -> String {
        let mut b = OrgBuilder::new();
        b.person("alice", &["platform"]).unwrap();
        b.agent("juno", Some("team:platform"), &["platform"], None)
            .unwrap();
        let e = match build(&mut b) {
            Err(e) => e,
            Ok(()) => b.finish().unwrap_err(),
        };
        assert_eq!(e.code(), "internal");
        e.to_string()
    };
    assert_eq!(
        err(|b| b.person("Bob", &[])),
        "config: [people.Bob]: a name is a lowercase letter or digit, then letters, digits or '-'"
    );
    assert_eq!(
        err(|b| b.person("bob", &["Ops"])),
        "config: [people.bob]: team \"Ops\" is not a name: a lowercase letter or digit, then letters, digits or '-'"
    );
    assert_eq!(
        err(|b| b.person("bob", &["ops", "ops"])),
        "config: [people.bob]: team \"ops\" is listed twice"
    );
    assert_eq!(
        err(|b| b.person("alice", &[])),
        "config: [people.alice] is given twice"
    );
    assert_eq!(
        err(|b| b.agent("../x", Some("person:alice"), &[], None)),
        "config: [agents.../x]: a name is a lowercase letter or digit, then letters, digits or '-'"
    );
    assert_eq!(
        err(|b| b.agent("bot", None, &[], None)),
        "config: [agents.bot]: owner is required: a person or a team, such as owner = \"person:alice\""
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("alice"), &[], None)),
        "config: [agents.bot]: owner: identity: \"alice\" is not an identity: write person:<name>, agent:<name> or team:<name>"
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("agent:juno"), &[], None)),
        "config: [agents.bot]: owner agent:juno is an agent; an owner is a person or a team"
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("person:alice"), &["a", "b", "a"], None)),
        "config: [agents.bot]: team \"a\" is listed twice"
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("person:alice"), &[], Some(&["org", "vault"]))),
        "config: [agents.bot]: ceiling holds \"vault\"; the vault kinds are org, team, person and agent"
    );
    assert_eq!(
        err(|b| b.agent(
            "bot",
            Some("person:alice"),
            &[],
            Some(&["team", "org", "team"])
        )),
        "config: [agents.bot]: ceiling lists \"team\" twice"
    );
    assert_eq!(
        err(|b| b.agent("juno", Some("person:alice"), &[], None)),
        "config: [agents.juno] is given twice"
    );
    // The rules that span tables.
    assert_eq!(
        err(|b| b.agent("alice", Some("team:platform"), &[], None)),
        "config: alice is both a person and an agent; names are unique across people, agents and teams"
    );
    assert_eq!(
        err(|b| b.person("bob", &["alice"])),
        "config: alice is both a team and a person; names are unique across people, agents and teams"
    );
    assert_eq!(
        err(|b| b.person("bob", &["juno"])),
        "config: juno is both a team and an agent; names are unique across people, agents and teams"
    );
    assert_eq!(
        err(|b| b.person("aLICE", &[])),
        "config: person:aLICE and person:alice differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory"
    );
    assert_eq!(
        err(|b| b.agent("jUNO", Some("person:alice"), &[], None)),
        "config: agent:jUNO and agent:juno differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory"
    );
    assert_eq!(
        err(|b| b.person("bob", &["pLATFORM"])),
        "config: team:pLATFORM and team:platform differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory"
    );
    assert_eq!(
        err(|b| b.person("platforM", &[])),
        "config: person:platforM and team:platform differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory"
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("team:nobody"), &[], None)),
        "config: [agents.bot]: owner team:nobody is a team that no person or agent names"
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("person:juno"), &[], None)),
        "config: [agents.bot]: owner person:juno is not a person; juno is an agent or a team"
    );
    assert_eq!(
        err(|b| b.agent("bot", Some("person:platform"), &[], None)),
        "config: [agents.bot]: owner person:platform is not a person; platform is an agent or a team"
    );
}

#[test]
fn an_organisation_lists_what_it_was_given() {
    let org = super::support::org();
    let names: Vec<&str> = org.people().iter().map(|p| p.name()).collect();
    assert_eq!(names, ["alice", "bob"]);
    let names: Vec<&str> = org.agents().iter().map(|a| a.name()).collect();
    assert_eq!(
        names,
        [
            "alice-assistant",
            "heir",
            "juno",
            "narrow",
            "ops-bot",
            "orphan",
            "review-bot"
        ]
    );
    assert_eq!(org.team_names(), ["ops", "platform"]);
    assert_eq!(org.person("alice").unwrap().teams(), ["platform"]);
    assert!(org.person("carol").is_none());
    let narrow = org.agent("narrow").unwrap();
    assert_eq!(narrow.owner().to_string(), "team:platform");
    assert!(narrow.teams().is_empty());
    assert!(narrow.ceiling().allows(crate::VaultKind::Team));
    assert!(!narrow.ceiling().allows(crate::VaultKind::Person));
    assert_eq!(org.agent("juno").unwrap().ceiling(), crate::Ceiling::ALL);
    assert!(org.is_member("platform", &Identity::agent("juno").unwrap()));
    assert!(!org.is_member("platform", &Identity::team("platform").unwrap()));
    assert!(org.teams_of(&Identity::person("zed").unwrap()).is_empty());
    // An empty organisation is one; no one is in it.
    let empty = OrgBuilder::new().finish().unwrap();
    assert!(crate::reach(&empty, &chain("person:alice")).is_err());
    // An empty ceiling leaves an agent nothing when it acts for someone.
    let mut b = OrgBuilder::new();
    b.person("alice", &[]).unwrap();
    b.agent("mute", Some("person:alice"), &[], Some(&[]))
        .unwrap();
    let org = b.finish().unwrap();
    let r = crate::reach(&org, &chain("person:alice > agent:mute")).unwrap();
    assert!(r.is_empty() && r.write().is_empty());
    assert!(!crate::may_read(
        &org,
        &chain("person:alice > agent:mute"),
        &VaultId::org()
    ));
}
