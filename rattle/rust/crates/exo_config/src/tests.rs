//! Tests against what the reference answered: `testdata/reference_cases.txt` was
//! written by the oracle harness (NOTES.md) from `toml` 1.2.3 and the reference's
//! `Config::parse`, and the tests of `src/store/config.rs` and `src/store/init.rs`
//! are ported below it.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};

use exo_access::{Error, Identity, VaultKind};
use exo_write::AuthorKind;

use crate::config::*;
use crate::init::*;
use crate::value::{Value, float_value};
use crate::{document, plain};

const CASES: &str = include_str!("testdata/reference_cases.txt");

/// Undoes the harness's escaping: `\\`, `\n`, `\r`, `\t` and `\u{hex}`.
fn unescape(text: &str) -> String {
    let mut out = String::new();
    let mut chars = text.chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('n') => out.push('\n'),
            Some('r') => out.push('\r'),
            Some('t') => out.push('\t'),
            Some('\\') => out.push('\\'),
            Some('u') => {
                let mut hex = String::new();
                for h in chars.by_ref() {
                    if h == '}' {
                        break;
                    }
                    if h != '{' {
                        hex.push(h);
                    }
                }
                let code = u32::from_str_radix(&hex, 16).unwrap();
                out.push(char::from_u32(code).unwrap());
            }
            other => panic!("bad escape {other:?}"),
        }
    }
    out
}

/// A value as the harness writes the reference's.
fn dump(value: &Value, out: &mut String) {
    match value {
        Value::String(s) => out.push_str(&format!("s{s:?}")),
        Value::Integer(i) => out.push_str(&format!("i{}", i.to_i64().unwrap())),
        Value::Float(f) => out.push_str(&format!("f{:016x}", float_value(f).unwrap().to_bits())),
        Value::Boolean(b) => out.push_str(&format!("b{b}")),
        Value::Datetime(d) => out.push_str(&format!("d{d}")),
        Value::Array(a) => {
            out.push('[');
            for item in &a.items {
                dump(&item.value, out);
                out.push(',');
            }
            out.push(']');
        }
        Value::Table(t) => {
            out.push('{');
            for (key, entry) in &t.entries {
                out.push_str(&format!("{key:?}="));
                dump(&entry.item.value, out);
                out.push(',');
            }
            out.push('}');
        }
    }
}

fn toml_answer(doc: &str) -> String {
    let table = match document::parse(doc) {
        Ok(table) => table,
        Err(e) => return format!("err {}", e.render(doc)),
    };
    if let Err(e) = plain::check_plain(&table) {
        return format!("err {}", e.render(doc));
    }
    let mut out = String::new();
    dump(&Value::Table(table), &mut out);
    format!("ok {out}")
}

fn config_dump(c: &Config) -> String {
    let mut s = format!(
        "principal={:?} max={} poll={} commit={}\n",
        c.principal, c.max_text_bytes, c.poll_seconds, c.commit_seconds
    );
    for r in &c.repos {
        s.push_str(&format!("repo {:?} {:?} {:?}\n", r.id, r.url, r.refs));
    }
    for (n, p) in &c.people {
        s.push_str(&format!("person {:?} {:?}\n", n, p.teams));
    }
    for (n, a) in &c.agents {
        let mut ceiling: Vec<String> = Vec::new();
        for kind in VaultKind::ALL {
            if a.ceiling.allows(kind) {
                ceiling.push(kind.as_str().to_string());
            }
        }
        ceiling.sort();
        s.push_str(&format!(
            "agent {:?} {:?} {} {:?} {:?} {:?} {:?}\n",
            n, a.kind, a.owner, a.teams, ceiling, a.model, a.harness
        ));
    }
    for (n, k) in &c.legacy {
        s.push_str(&format!("legacy {n:?} {k:?}\n"));
    }
    for (team, members) in c.teams() {
        let names: Vec<String> = members.iter().map(|m| m.to_string()).collect();
        s.push_str(&format!("team {team:?} {names:?}\n"));
    }
    s
}

fn config_answer(doc: &str) -> String {
    match Config::parse(doc) {
        Ok(c) => format!("ok {}", config_dump(&c)),
        Err(e) => format!("err {e}"),
    }
}

#[test]
fn the_reference_cases() {
    let mut doc = String::new();
    let mut toml_cases = 0;
    let mut config_cases = 0;
    for line in CASES.lines() {
        if let Some(rest) = line.strip_prefix("D ") {
            doc = unescape(rest);
        } else if line == "D" {
            doc = String::new();
        } else if let Some(rest) = line.strip_prefix("T ") {
            assert_eq!(toml_answer(&doc), unescape(rest), "TOML layer on {doc:?}");
            toml_cases += 1;
        } else if let Some(rest) = line.strip_prefix("C ") {
            assert_eq!(
                config_answer(&doc),
                unescape(rest),
                "typed layer on {doc:?}"
            );
            config_cases += 1;
        } else {
            panic!("bad line {line:?}");
        }
    }
    assert_eq!(toml_cases, 507);
    assert!(config_cases > 150, "{config_cases}");
}

/// Bytes changed, removed and added at every place of some documents: nothing panics,
/// and an error's place is inside the document or just past it.
#[test]
fn hostile_input_is_refused_or_read() {
    let seeds = [
        SCHEMA_2_EXAMPLE,
        SECTION_1_TABLES,
        "a = [1, {b = \"x\\u00e9\"}, '''y''', 1979-05-27T07:32:00Z, 0x1F, -1.5e3]\n[[t]]\nk.l = true\n",
    ];
    let pieces = [
        "", "\"", "'", "[", "]", "{", "}", "=", ".", ",", "\n", "\r", "#", "\\", "\"\"\"", "'''",
        "\u{0}", "é", "0x", "-", "_", ":", " ",
    ];
    let mut checked = 0;
    for seed in seeds {
        for (at, _) in seed.char_indices() {
            for piece in pieces {
                let mut doc = String::from(&seed[..at]);
                doc.push_str(piece);
                let rest = &seed[at..];
                let mut skipped = rest.chars();
                if piece.is_empty() {
                    skipped.next();
                }
                doc.push_str(skipped.as_str());
                if let Err(e) = document::parse(&doc) {
                    let text = e.render(&doc);
                    assert!(text.ends_with('\n'));
                    if let Some(span) = e.span() {
                        assert!(span.start <= doc.len() && span.start <= span.end, "{doc:?}");
                    }
                }
                let _ = Config::parse(&doc);
                // A truncated document too.
                let _ = Config::parse(&doc[..at]);
                checked += 1;
            }
        }
    }
    assert!(checked > 10_000);
}

#[test]
fn nesting_is_limited() {
    let deep = format!("a = {}1{}\n", "[".repeat(100_000), "]".repeat(100_000));
    let e = document::parse(&deep).unwrap_err();
    assert_eq!(
        e.message(),
        "cannot recurse further; max recursion depth met"
    );
    let ok = format!("a = {}1{}\n", "[".repeat(80), "]".repeat(80));
    assert!(document::parse(&ok).is_ok());
    let keys = format!("{}x = 1\n", "a.".repeat(80));
    assert_eq!(
        document::parse(&keys).unwrap_err().message(),
        "recursion limit"
    );
    let unclosed = "a = {b=[".repeat(50_000);
    assert!(document::parse(&unclosed).is_err());
}

const CONTRACT_EXAMPLE: &str = r#"
schema    = 1
principal = "alex"

[vault]
path = "vault"

[index]
max_text_bytes = 2097152

[fetch]
poll_seconds = 90

[[repo]]
url  = "git@github.com:acme/payments.git"
refs = ["HEAD"]

[agents.claude-code]
kind    = "ai"

[legacy]
claude = "ai"
alex   = "human"
"#;

const SCHEMA_2_EXAMPLE: &str = r#"
schema       = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.juno]
kind  = "ai"
owner = "team:platform"
teams = ["platform"]

[agents.alice-assistant]
kind  = "ai"
owner = "person:alice"
"#;

const SECTION_1_TABLES: &str = r#"
schema       = 2
organisation = "alex"

[index]
max_text_bytes = 2097152

[fetch]
poll_seconds = 90

[[repo]]
url  = "git@github.com:acme/payments.git"
refs = ["HEAD"]

[people.alex]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[legacy]
claude = "ai"
alex   = "human"
"#;

fn refusal(text: &str) -> String {
    Config::parse(text).unwrap_err().to_string()
}

#[test]
fn schema_1_is_refused_and_says_what_to_do() {
    let withdrawn = "config: schema = 1 was withdrawn before the first release; this binary reads schema = 2. docs/decisions/2026-12-11-schema-1-withdrawn.md says how to convert a root";
    let e = Config::parse(CONTRACT_EXAMPLE).unwrap_err();
    assert!(matches!(e, Error::Config(_)));
    assert_eq!(e.to_string(), withdrawn);
    for text in [
        "schema = 1\n",
        "schema = 1\nprincipal = \"alex\"\n",
        "schema = 1\nprincipal = \"alex\"\n[agents.alex]\nkind = \"human\"\n[agents.pair]\nkind = \"mixed\"\n",
        "schema = 1\norganisation = \"alex\"\n[people.alex]\n[hosted]\ncommit_seconds = 5\n",
        "schema = 1\nprincipal = \"alex\"\ncolour = \"red\"\n",
        // A date is TOML, so the file is still a schema-1 file.
        "schema = 1\nsince = 2026-12-11\n",
    ] {
        assert_eq!(refusal(text), withdrawn, "{text}");
    }
    let unknown = "config: schema = 3 is not supported; this binary reads schema = 2";
    for text in [
        "schema = 3\norganisation = \"o\"\n".to_string(),
        CONTRACT_EXAMPLE.replace("schema    = 1", "schema = 3"),
        "schema = 3\ncolour = \"red\"\n".to_string(),
    ] {
        assert_eq!(refusal(&text), unknown, "{text}");
    }
    assert_eq!(
        refusal("schema = 0\n"),
        "config: schema = 0 is not supported; this binary reads schema = 2"
    );
    // A file that is not TOML is answered about its TOML, whatever its schema line.
    assert!(
        refusal("schema = 1\na = \n")
            .starts_with("config: exograph.toml: TOML parse error at line 2, column 5\n")
    );
}

#[test]
fn a_half_converted_file_is_told_what_replaces_each_schema_1_key() {
    let header = CONTRACT_EXAMPLE.replace("schema    = 1", "schema = 2");
    assert_eq!(
        refusal(&header),
        "config: principal is not a key of schema = 2: organisation replaces it"
    );
    let organisation = header.replace("principal = \"alex\"", "organisation = \"alex\"");
    let vault =
        "config: [vault] is not a key of schema = 2: vaults live under vaults/ (contract 7.2)";
    assert_eq!(refusal(&organisation), vault);
    assert_eq!(
        refusal("schema = 2\norganisation = \"alex\"\n[vault]\n"),
        vault
    );
    let no_vault = organisation.replace("[vault]\npath = \"vault\"\n", "");
    assert_eq!(
        refusal(&no_vault),
        "config: [agents.claude-code]: owner is required: a person or a team, such as owner = \"person:alice\""
    );
    let converted = no_vault.replace(
        "[agents.claude-code]\n",
        "[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n",
    );
    assert_eq!(
        Config::parse(&converted).unwrap(),
        Config::parse(SECTION_1_TABLES).unwrap()
    );
}

#[test]
fn parses_the_schema_2_example() {
    let c = Config::parse(SCHEMA_2_EXAMPLE).unwrap();
    assert_eq!(c.principal, "larkspur");
    let names: Vec<&String> = c.people.keys().collect();
    assert_eq!(names, ["alice", "bob"]);
    assert_eq!(c.people["alice"].teams, ["platform"]);
    assert!(c.people["bob"].teams.is_empty());
    let juno = &c.agents["juno"];
    assert_eq!(juno.owner.to_string(), "team:platform");
    assert_eq!(juno.teams, ["platform"]);
    for kind in VaultKind::ALL {
        assert!(juno.ceiling.allows(kind), "all four vault kinds by default");
    }
    assert_eq!(
        c.agents["alice-assistant"].owner.to_string(),
        "person:alice"
    );
    let teams = c.teams();
    let members: Vec<String> = teams["platform"].iter().map(|m| m.to_string()).collect();
    assert_eq!(members, ["person:alice", "agent:juno"]);
    let alice = Identity::person("alice").unwrap();
    assert!(c.is_member("platform", &alice));
    assert!(!c.is_member("platform", &Identity::person("bob").unwrap()));
    assert_eq!(c.teams_of(&Identity::agent("juno").unwrap()), ["platform"]);
    assert!(c.teams_of(&Identity::team("platform").unwrap()).is_empty());

    let narrow = Config::parse(&format!(
        "{SCHEMA_2_EXAMPLE}[agents.narrow]\nowner = \"team:platform\"\nceiling = [\"org\", \"team\"]\n"
    ))
    .unwrap();
    let ceiling = narrow.agents["narrow"].ceiling;
    assert!(ceiling.allows(VaultKind::Org) && ceiling.allows(VaultKind::Team));
    assert!(!ceiling.allows(VaultKind::Person) && !ceiling.allows(VaultKind::Agent));
    let left = Config::parse(&format!(
        "{SCHEMA_2_EXAMPLE}[agents.old]\nowner = \"person:carol\"\n"
    ))
    .unwrap();
    assert_eq!(left.agents["old"].owner.to_string(), "person:carol");
}

#[test]
fn the_config_feeds_the_access_and_write_crates() {
    let c = Config::parse(&format!(
        "{SECTION_1_TABLES}\n[agents.desk]\nowner = \"person:alex\"\nkind = \"human\"\nmodel = \"m\"\nceiling = [\"person\"]\nteams = [\"ops\"]\n"
    ))
    .unwrap();
    assert_eq!(c.org.people().len(), 1);
    assert!(c.org.has_person("alex"));
    let desk = c.org.agent("desk").unwrap();
    assert_eq!(desk.owner().to_string(), "person:alex");
    assert_eq!(desk.teams(), ["ops"]);
    assert!(desk.ceiling().allows(VaultKind::Person));
    assert!(!desk.ceiling().allows(VaultKind::Org));
    assert_eq!(c.org.team_names(), ["ops"]);

    let w = c.write_config();
    assert_eq!(w.principal, "alex");
    assert_eq!(w.repo_ids, ["github.com/acme/payments"]);
    assert_eq!(w.legacy["alex"], AuthorKind::Human);
    assert_eq!(w.agent_meta["desk"].kind, AuthorKind::Human);
    assert_eq!(w.agent_meta["desk"].model.as_deref(), Some("m"));
    assert_eq!(w.agent_meta["claude-code"].kind, AuthorKind::Ai);
    assert_eq!(w.org, c.org);
}

#[test]
fn a_schema_2_config_keeps_its_legacy_table() {
    let c = Config::parse(&format!(
        "{SCHEMA_2_EXAMPLE}\n[legacy]\nclaude = \"ai\"\nalice = \"human\"\necho = \"mixed\"\ngpt = \"unknown\"\n"
    ))
    .unwrap();
    let legacy: Vec<(&str, AuthorKind)> = c.legacy.iter().map(|(n, k)| (n.as_str(), *k)).collect();
    assert_eq!(
        legacy,
        [
            ("alice", AuthorKind::Human),
            ("claude", AuthorKind::Ai),
            ("echo", AuthorKind::Mixed),
            ("gpt", AuthorKind::Unknown),
        ]
    );
    assert!(Config::parse(SCHEMA_2_EXAMPLE).unwrap().legacy.is_empty());
    assert_eq!(
        refusal(&format!("{SCHEMA_2_EXAMPLE}\n[legacy]\nold = \"robot\"\n")),
        "config: [legacy] old: kind must be human, ai, mixed or unknown, not \"robot\""
    );
}

#[test]
fn a_schema_2_config_parses_the_tables_of_section_1() {
    let c = Config::parse(SECTION_1_TABLES).unwrap();
    assert_eq!(c.principal, "alex");
    assert_eq!(c.max_text_bytes, 2_097_152);
    assert_eq!(c.poll_seconds, 90);
    assert_eq!(c.repos.len(), 1);
    assert_eq!(c.repos[0].id, "github.com/acme/payments");
    assert_eq!(c.repos[0].refs, ["HEAD"]);
    assert_eq!(c.agents["claude-code"].kind, AuthorKind::Ai);
    assert_eq!(c.agents["claude-code"].model, None);
    assert_eq!(c.legacy["alex"], AuthorKind::Human);
    assert!(c.repo("github.com/acme/payments").is_some());
    assert!(c.repo("github.com/acme/other").is_none());
}

#[test]
fn defaults_and_overrides() {
    let c = Config::parse("schema = 2\norganisation = \"alex\"\n").unwrap();
    assert_eq!(c.max_text_bytes, DEFAULT_MAX_TEXT_BYTES);
    assert_eq!(c.poll_seconds, DEFAULT_POLL_SECONDS);
    assert_eq!(c.commit_seconds, DEFAULT_COMMIT_SECONDS);
    assert!(c.repos.is_empty() && c.agents.is_empty() && c.legacy.is_empty());
    assert!(c.people.is_empty());

    let c = Config::parse(
        r#"
schema = 2
organisation = "alex"
[[repo]]
url = "/srv/fixtures/payments"
id = "example.test/acme/payments"
refs = ["HEAD", "refs/heads/release"]
[[repo]]
url = "https://github.com/acme/ledger.git"
[people.alex]
[agents.claude-code]
owner = "person:alex"
model = "anthropic/claude-fable-5-2"
harness = "claude-code"
[agents.desk]
owner = "person:alex"
kind = "human"
"#,
    )
    .unwrap();
    assert_eq!(c.repos[0].id, "example.test/acme/payments");
    assert_eq!(c.repos[0].refs.len(), 2);
    assert_eq!(c.repos[1].id, "github.com/acme/ledger");
    assert_eq!(c.repos[1].refs, ["HEAD"], "refs defaults to HEAD");
    assert_eq!(
        c.agents["claude-code"].model.as_deref(),
        Some("anthropic/claude-fable-5-2")
    );
    assert_eq!(
        c.agents["claude-code"].harness.as_deref(),
        Some("claude-code")
    );
    assert_eq!(
        c.agents["claude-code"].kind,
        AuthorKind::Ai,
        "kind defaults to ai"
    );
    assert_eq!(c.agents["desk"].kind, AuthorKind::Human);
}

#[test]
fn hosted_commit_seconds_is_a_schema_2_setting() {
    let c = Config::parse(&format!("{SCHEMA_2_EXAMPLE}[hosted]\ncommit_seconds = 5\n")).unwrap();
    assert_eq!(c.commit_seconds, 5);
    assert_eq!(
        refusal(&format!("{SCHEMA_2_EXAMPLE}[hosted]\ncommit_seconds = 0\n")),
        "config: [hosted] commit_seconds must be at least 1"
    );
    let typo = refusal(&format!("{SCHEMA_2_EXAMPLE}[hosted]\ncommit_secs = 5\n"));
    assert!(
        typo.ends_with("unknown field `commit_secs`, expected `commit_seconds`\n"),
        "{typo}"
    );
}

#[test]
fn rejects_bad_configs() {
    let base = "schema = 2\norganisation = \"alex\"\n";
    let people = "schema = 2\norganisation = \"o\"\n[people.alice]\nteams = [\"platform\"]\n";
    let cases = [
        (
            "organisation = \"alex\"\n".to_string(),
            "missing field `schema`",
        ),
        (
            "schema = 2\norganisation = \"\"\n".to_string(),
            "organisation must be a non-empty single line",
        ),
        (
            "schema = 2\n".to_string(),
            "organisation must be a non-empty single line",
        ),
        (
            format!("{base}colour = \"red\"\n"),
            "unknown field `colour`",
        ),
        (
            format!("{base}[index]\nmax_bytes = 1\n"),
            "unknown field `max_bytes`, expected `max_text_bytes`",
        ),
        (
            format!("{base}[[repo]]\nurl = \"git@h:a/b.git\"\n[[repo]]\nurl = \"https://h/a/b\"\n"),
            "[[repo]] table 2 of the file: its id is configured twice",
        ),
        (
            format!("{base}[[repo]]\nurl = \"git@h:a/b\"\nrefs = []\n"),
            "[[repo]] table 1 of the file: refs must name at least one ref",
        ),
        (
            format!("{base}[[repo]]\nurl = \"git@h:a/b\"\nrefs = [\"main\", \"main\"]\n"),
            "[[repo]] table 1 of the file: ref \"main\" is listed twice",
        ),
        (
            format!("{base}[[repo]]\nurl = \"x\"\nid = \"../escape\"\n"),
            "[[repo]] table 1 of the file: its id is not usable: it has an empty, '.' or '..' segment",
        ),
        (
            format!("{base}[agents.Claude]\nowner = \"person:alex\"\n"),
            "[agents.Claude]: a name is a lowercase letter or digit, then letters, digits or '-'",
        ),
        (
            format!("{base}[agents.bot]\nowner = \"person:alex\"\nmodel = \"\"\n"),
            "[agents.bot]: model must be a non-empty single line",
        ),
        (
            format!("{base}[agents.bot]\nowner = \"person:alex\"\nharness = \"a\\nb\"\n"),
            "[agents.bot]: harness must be a non-empty single line",
        ),
        (
            format!("{people}[agents.bot]\n"),
            "[agents.bot]: owner is required",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"alice\"\n"),
            "[agents.bot]: owner: identity: \"alice\" is not an identity: write person:<name>, agent:<name> or team:<name>",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"agent:x\"\n"),
            "[agents.bot]: owner agent:x is an agent; an owner is a person or a team",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"team:nobody\"\n"),
            "[agents.bot]: owner team:nobody is a team that no person or agent names",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"person:platform\"\n"),
            "[agents.bot]: owner person:platform is not a person; platform is an agent or a team",
        ),
        (
            format!("{people}[agents.alice]\nowner = \"person:alice\"\n"),
            "alice is both a person and an agent",
        ),
        (
            format!("{people}[people.platform]\n"),
            "platform is both a team and a person",
        ),
        (
            format!("{people}[agents.platform]\nowner = \"person:alice\"\n"),
            "platform is both a team and an agent",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"person:alice\"\nceiling = [\"repo\"]\n"),
            "[agents.bot]: ceiling holds \"repo\"; the vault kinds are org, team, person and agent",
        ),
        (
            format!(
                "{people}[agents.bot]\nowner = \"person:alice\"\nceiling = [\"org\", \"org\"]\n"
            ),
            "[agents.bot]: ceiling lists \"org\" twice",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"person:alice\"\nteams = [\"Ops\"]\n"),
            "[agents.bot]: team \"Ops\" is not a name",
        ),
        (
            format!("{people}[people.bob]\nteams = [\"x\", \"x\"]\n"),
            "[people.bob]: team \"x\" is listed twice",
        ),
        (format!("{people}[people.Bob]\n"), "[people.Bob]: a name is"),
        (
            format!("{people}[people.bob]\nteams = [\"pLatform\"]\n"),
            "team:pLatform and team:platform differ only in case",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"person:alice\"\nkind = \"mixed\"\n"),
            "[agents.bot]: kind must be human or ai; a person working through this agent is the chain person:<name> > agent:bot, not a kind",
        ),
        (
            format!("{people}[agents.bot]\nowner = \"person:alice\"\nkind = \"unknown\"\n"),
            "[agents.bot]: kind must be human or ai, not \"unknown\"",
        ),
    ];
    for (text, needle) in cases {
        let err = Config::parse(&text).unwrap_err();
        assert!(matches!(err, Error::Config(_)), "{text}");
        assert!(
            err.to_string().contains(needle),
            "{err} should mention {needle}"
        );
    }
}

#[test]
fn a_toml_error_has_its_line_and_column() {
    assert_eq!(
        refusal("schema = 2\norganisation = \"alex\"\n[index]\nmax_text_bytes = \"big\"\n"),
        "config: exograph.toml: TOML parse error at line 4, column 18\n  |\n4 | max_text_bytes = \"big\"\n  |                  ^^^^^\ninvalid type: string \"big\", expected u64\n"
    );
    let e = document::parse("a = 1\nb = [1, 2\nc = 3\n").unwrap_err();
    assert_eq!(e.line_column("a = 1\nb = [1, 2\nc = 3\n"), Some((3, 1)));
    assert_eq!(
        e.message(),
        "missing comma between array elements, expected `,`"
    );
}

#[test]
fn repository_ids_from_urls() {
    let cases = [
        (
            "git@github.com:acme/payments.git",
            "github.com/acme/payments",
        ),
        ("github.com:acme/payments", "github.com/acme/payments"),
        (
            "git@GitHub.com:Acme/Payments.git",
            "github.com/Acme/Payments",
        ),
        (
            "ssh://git@github.com/acme/payments.git",
            "github.com/acme/payments",
        ),
        (
            "ssh://git@github.com:22/acme/payments.git",
            "github.com/acme/payments",
        ),
        (
            "https://github.com/acme/payments.git",
            "github.com/acme/payments",
        ),
        (
            "https://github.com/acme/payments/",
            "github.com/acme/payments",
        ),
        (
            "https://user:token@gitlab.example.com:8443/group/sub/repo.git",
            "gitlab.example.com/group/sub/repo",
        ),
        ("git://[::1]:9418/acme/payments.git", "::1/acme/payments"),
        ("file:///srv/git/payments.git", "localhost/srv/git/payments"),
        (
            "file://localhost/srv/git/payments.git",
            "localhost/srv/git/payments",
        ),
        ("/srv/git/payments.git", "localhost/srv/git/payments"),
        ("../fixtures/payments", "localhost/fixtures/payments"),
        ("./a/b:c", "localhost/a/b:c"),
    ];
    for (url, id) in cases {
        assert_eq!(repo_id_from_url(url).unwrap(), id, "{url}");
        validate_repo_id(id).unwrap();
    }
    for url in [
        "",
        "https://github.com",
        "https://github.com/",
        "git@github.com:",
    ] {
        assert!(repo_id_from_url(url).is_err(), "{url:?}");
    }
    assert_eq!(
        repo_id_from_url(" ").unwrap_err().to_string(),
        "config: cannot derive a repository id from its url: the url is empty"
    );
    // No message about a table without an `id` shows any of its URL.
    let head = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.test-agent]\nowner = \"person:alex\"\n";
    let good = "[[repo]]\nurl = \"https://example.test/a?token=s3cret\"\n";
    let pasted =
        format!("{head}[[repo]]\nurl = \"/srv/a\"\nid = \"https://me:s3cret@example.test/a\"\n");
    assert_eq!(
        Config::parse(&pasted).unwrap_err().to_string(),
        "config: [[repo]] table 1 of the file: its id is not usable: it has an empty, '.' or '..' segment"
    );
    let cases = [
        (
            "https://me:s3cret@example.test/",
            "[\"HEAD\"]",
            "cannot derive a repository id from its url: it has no path",
        ),
        (
            "https://example.test/a?token=s3cret",
            "[\"HEAD\"]",
            "its id is configured twice",
        ),
        (
            "https://example.test/b?token=s3cret",
            "[]",
            "refs must name at least one ref",
        ),
        (
            "https://example.test/b?token=s3cret",
            "[\"x\", \"x\"]",
            "ref \"x\" is listed twice",
        ),
        (
            "https://example.test/-b?token=s3cret",
            "[\"HEAD\"]",
            "the id made from its url is not usable: a segment starts with '-'",
        ),
    ];
    for (url, refs, why) in cases {
        let text = format!("{head}{good}[[repo]]\nurl = {url:?}\nrefs = {refs}\n");
        assert_eq!(
            Config::parse(&text).unwrap_err().to_string(),
            format!("config: [[repo]] table 2 of the file: {why}")
        );
    }
    // A usable `id` of the owner's own names its table, whatever the URL holds.
    let named = format!(
        "{head}[[repo]]\nurl = \"https://example.test/a?token=s3cret\"\nid = \"acme/pay\"\nrefs = []\n"
    );
    assert_eq!(
        Config::parse(&named).unwrap_err().to_string(),
        "config: repository \"acme/pay\": refs must name at least one ref"
    );
    // So do the other checks under such an id, and the place counts every table
    // before it.
    let own = "[[repo]]\nurl = \"https://example.test/c?token=s3cret\"\nid = \"acme/pay\"\n";
    let other = "[[repo]]\nurl = \"https://example.test/z?token=s3cret\"\n";
    let more = [
        (
            format!("{own}{own}"),
            "repository \"acme/pay\": its id is configured twice",
        ),
        (
            format!("{own}refs = [\"x\", \"x\"]\n"),
            "repository \"acme/pay\": ref \"x\" is listed twice",
        ),
        (
            format!("{good}{other}{own}refs = []\n"),
            "repository \"acme/pay\": refs must name at least one ref",
        ),
        (
            format!("{good}{other}{other}"),
            "[[repo]] table 3 of the file: its id is configured twice",
        ),
        (
            format!("{good}{other}[[repo]]\nurl = \"\"\n"),
            "[[repo]] table 3 of the file: cannot derive a repository id from its url: the url is empty",
        ),
        // The owner's id is printed as `Debug` prints it.
        (
            format!("{good}[[repo]]\nurl = \"x\"\nid = \"a\\\"b\"\nrefs = []\n"),
            "repository \"a\\\"b\": refs must name at least one ref",
        ),
        (
            format!("{good}[[repo]]\nurl = \"x\"\nid = \"a\\u200Bb\"\nrefs = []\n"),
            "repository \"a\\u{200b}b\": refs must name at least one ref",
        ),
        // Also where they wrote a URL there that passes for an id.
        (
            "[[repo]]\nurl = \"git@h:tok3n/a\"\nid = \"git@h:tok3n/a\"\nrefs = []\n".to_string(),
            "repository \"git@h:tok3n/a\": refs must name at least one ref",
        ),
    ];
    for (tables, why) in more {
        assert_eq!(
            Config::parse(&format!("{head}{tables}"))
                .unwrap_err()
                .to_string(),
            format!("config: {why}")
        );
    }
    // A message of the TOML layer still shows the line it is about, URL and all, as
    // the original's does: a fault of syntax, and a key or a value that the tables
    // do not take. Each is the original's, byte for byte.
    let list = "url = [\"https://me:s3cret@example.test/a\"]";
    let inline = "repo = [{ url = \"https://me:s3cret@example.test/a\", ref = [\"main\"] }]";
    let open = "url = \"https://me:s3cret@example.test/a";
    let shown = [
        (
            format!("{head}[[repo]]\n{list}\n"),
            format!(
                "line 9, column 7\n  |\n9 | {list}\n  |       {}\ninvalid type: sequence, expected a string\n",
                "^".repeat(36)
            ),
        ),
        (
            format!("{inline}\n{head}"),
            format!(
                "line 1, column 53\n  |\n1 | {inline}\n  | {}^^^\nunknown field `ref`, expected one of `url`, `refs`, `id`\n",
                " ".repeat(52)
            ),
        ),
        (
            format!("{head}[[repo]]\n{open}\n"),
            format!(
                "line 9, column 40\n  |\n9 | {open}\n  | {}^\ninvalid basic string, expected `\"`\n",
                " ".repeat(39)
            ),
        ),
    ];
    for (text, said) in shown {
        assert_eq!(
            Config::parse(&text).unwrap_err().to_string(),
            format!("config: exograph.toml: TOML parse error at {said}")
        );
    }
}

#[test]
fn repository_id_validation() {
    for ok in [
        "github.com/acme/payments",
        "example.test/a",
        "localhost/tmp/x y",
    ] {
        validate_repo_id(ok).unwrap();
    }
    for bad in [
        "", "/a", "a/", "a//b", "a/../b", "./a", "a\\b", "a/-rf", "a\nb",
    ] {
        assert!(validate_repo_id(bad).is_err(), "{bad:?}");
    }
    assert_eq!(
        validate_repo_id("a/-rf").unwrap_err().to_string(),
        "config: repository id \"a/-rf\" is not usable: a segment starts with '-'"
    );
}

#[test]
fn clone_urls() {
    let root = Path::new("/roots/alex");
    let repo = |url: &str| RepoConfig {
        id: "x/y".into(),
        url: url.into(),
        refs: vec!["HEAD".into()],
    };
    assert_eq!(
        repo("../fixtures/p").clone_url(root),
        "/roots/alex/../fixtures/p"
    );
    assert_eq!(repo("/abs/p").clone_url(root), "/abs/p");
    assert_eq!(repo("git@h:a/b.git").clone_url(root), "git@h:a/b.git");
    assert_eq!(repo("file:///abs/p").clone_url(root), "file:///abs/p");
    assert_eq!(repo("https://h/a/b").clone_url(root), "https://h/a/b");
}

#[test]
fn agent_names() {
    for ok in ["claude-code", "alex", "4o", "a", "helper-2"] {
        assert!(is_agent_name(ok), "{ok}");
    }
    for bad in ["", "Claude", "-x", "a b", "a_b", "a@b", "é"] {
        assert!(!is_agent_name(bad), "{bad}");
    }
}

// The writer side: `src/store/init.rs`.

static NEXT_DIR: AtomicU32 = AtomicU32::new(0);

/// A fresh directory under the system's temporary directory, removed when dropped.
struct TempDir(PathBuf);

impl TempDir {
    fn new() -> TempDir {
        let n = NEXT_DIR.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!("exo_config-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        TempDir(dir)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn the_default_root_is_the_variable_then_the_home_directory() {
    let home = Some(PathBuf::from("/home/a"));
    assert_eq!(
        default_root_from(Some("/r".into()), home.clone()),
        Some(PathBuf::from("/r"))
    );
    assert_eq!(
        default_root_from(Some("".into()), home.clone()),
        Some(PathBuf::from("/home/a/exograph"))
    );
    assert_eq!(
        default_root_from(None, home),
        Some(PathBuf::from("/home/a/exograph"))
    );
    assert_eq!(default_root_from(None, Some(PathBuf::new())), None);
    assert_eq!(default_root_from(None, None), None);
}

#[test]
fn a_login_name_becomes_a_config_name() {
    for (login, name) in [
        ("alice", Some("alice")),
        ("Alice.Smith", Some("alice-smith")),
        ("_svc__runner_", Some("svc-runner")),
        ("dan carroll", Some("dan-carroll")),
        ("josé", Some("jos")),
        ("1st", Some("1st")),
        ("---", None),
        ("", None),
        ("ü", None),
    ] {
        assert_eq!(name_from_login(login).as_deref(), name, "{login:?}");
    }
}

fn new_root(repos: &[&str]) -> NewRoot {
    NewRoot {
        organisation: "alice".into(),
        person: "alice".into(),
        agents: vec!["claude-code".into(), "cursor".into()],
        repos: repos.iter().map(|s| s.to_string()).collect(),
    }
}

#[test]
fn the_config_text_is_the_reference_s() {
    // What `target/release/exograph init --no-clients` wrote for a user `dan`.
    let plain = NewRoot {
        organisation: "dan".into(),
        person: "dan".into(),
        agents: Vec::new(),
        repos: Vec::new(),
    };
    assert_eq!(
        plain.config_text().unwrap(),
        "# Written by `exograph init`. The file is yours to edit: docs/CONTRACT.md,\n# section 7.1, has every key.\nschema       = 2\norganisation = \"dan\"\n\n# You. Your private notes are in vaults/person/dan.\n[people.dan]\n\n# Code to index. `exograph repo add` adds a repository; a running server\n# fetches it, or run `exograph sync`. Private repositories need the same\n# ssh key or credential helper that `git clone` uses.\n# [[repo]]\n# url  = \"https://github.com/BurntSushi/memchr.git\"\n# refs = [\"HEAD\"]\n"
    );
    assert_eq!(
        new_root(&["https://github.com/a/b.git", "/srv/git/\"odd\""])
            .config_text()
            .unwrap(),
        "# Written by `exograph init`. The file is yours to edit: docs/CONTRACT.md,\n# section 7.1, has every key.\nschema       = 2\norganisation = \"alice\"\n\n# You. Your private notes are in vaults/person/alice.\n[people.alice]\n\n# One agent per AI client, owned by you. A client connects as its agent\n# acting for you: --as agent:<name> --for person:alice.\n[agents.claude-code]\nowner = \"person:alice\"\n\n[agents.cursor]\nowner = \"person:alice\"\n\n# Code to index. `exograph repo add` adds a repository; a running server\n# fetches it, or run `exograph sync`. Private repositories need the same\n# ssh key or credential helper that `git clone` uses.\n[[repo]]\nurl = \"https://github.com/a/b.git\"\n\n[[repo]]\nurl = '/srv/git/\"odd\"'\n"
    );
}

#[test]
fn the_config_text_parses_as_what_was_asked() {
    let text = new_root(&[]).config_text().unwrap();
    let config = Config::parse(&text).unwrap();
    assert_eq!(config.principal, "alice");
    let agents: Vec<&String> = config.agents.keys().collect();
    assert_eq!(agents, ["claude-code", "cursor"]);
    for agent in config.agents.values() {
        assert_eq!(agent.owner.to_string(), "person:alice");
    }
    assert!(config.repos.is_empty());
    assert!(text.ends_with('\n') && !text.ends_with("\n\n"));

    let text = new_root(&["https://github.com/a/b.git", "/srv/git/\"odd\""])
        .config_text()
        .unwrap();
    let config = Config::parse(&text).unwrap();
    let urls: Vec<&str> = config.repos.iter().map(|r| r.url.as_str()).collect();
    assert_eq!(urls, ["https://github.com/a/b.git", "/srv/git/\"odd\""]);

    let mut clash = new_root(&[]);
    clash.person = "cursor".into();
    assert!(clash.config_text().is_err());
}

#[test]
fn strings_are_quoted_as_toml_quotes_them() {
    for (text, quoted) in [
        ("", "\"\""),
        ("acme corp", "\"acme corp\""),
        ("it's", "\"it's\""),
        ("say \"hi\"", "'say \"hi\"'"),
        ("a\\b", "'a\\b'"),
        ("a\\b'c", "'''a\\b'c'''"),
        ("a\\b'''c\"\"\"\"d", "\"a\\\\b'''c\\\"\\\"\\\"\\\"d\""),
        ("'\"", "\"\"\"'\"\"\"\""),
        ("a\nb", "\"\"\"\na\nb\"\"\""),
        ("a\u{1}b", "\"a\\u0001b\""),
        ("tab\there", "\"tab\\there\""),
        ("é", "\"é\""),
        ("\"\"\"'''", "\"\\\"\\\"\\\"'''\""),
    ] {
        let ours = toml_string(text);
        assert_eq!(ours, quoted, "{text:?}");
        // And it reads back as the same string.
        let doc = format!("a = {ours}\n");
        let table = document::parse(&doc).unwrap();
        assert_eq!(
            table.get("a"),
            Some(&Value::String(text.to_string())),
            "{doc}"
        );
    }
}

#[test]
fn repo_values() {
    let dir = TempDir::new();
    let cwd = dir.0.as_path();
    assert_eq!(
        repo_url("git@github.com:a/b.git", cwd).unwrap(),
        "git@github.com:a/b.git"
    );
    assert_eq!(
        repo_url(" ", cwd).unwrap_err().to_string(),
        "repo: a repository URL or path is empty"
    );
    assert!(repo_url("missing", cwd).is_err());
    std::fs::create_dir_all(cwd.join("plain")).unwrap();
    let plain = repo_url("plain", cwd).unwrap_err().to_string();
    assert!(plain.ends_with("plain is not a git repository"), "{plain}");
    std::fs::create_dir_all(cwd.join("work/.git")).unwrap();
    let canon = std::fs::canonicalize(cwd.join("work")).unwrap();
    assert_eq!(repo_url("work", cwd).unwrap(), canon.to_str().unwrap());
    assert_eq!(repo_url("./work/", cwd).unwrap(), canon.to_str().unwrap());
}

#[test]
fn an_existing_config_is_never_replaced() {
    let dir = TempDir::new();
    let root = dir.0.join("new/root");
    write_config(&root, "schema = 2\norganisation = \"o\"\n").unwrap();
    let again = write_config(&root, "other\n").unwrap_err();
    assert_eq!(again.code(), "refused");
    assert_eq!(
        again.to_string(),
        format!("{} exists already", root.join("exograph.toml").display())
    );
    assert_eq!(
        std::fs::read_to_string(root.join("exograph.toml")).unwrap(),
        "schema = 2\norganisation = \"o\"\n"
    );
    assert_eq!(Config::load(&root).unwrap().principal, "o");
    let missing = Config::load(&dir.0.join("nowhere"))
        .unwrap_err()
        .to_string();
    assert!(missing.starts_with("read "), "{missing}");
}

/// The text is the file's, to the letter, and only a regular file is read.
#[test]
fn the_text_of_the_config_is_read_from_a_regular_file_only() {
    let dir = TempDir::new();
    let text = "# mine\r\nschema = 2\r\norganisation = \"o\"";
    std::fs::write(dir.0.join("exograph.toml"), text).unwrap();
    assert_eq!(Config::read(&dir.0).unwrap(), text);
    assert_eq!(Config::load(&dir.0).unwrap().principal, "o");

    let missing = Config::read(&dir.0.join("nowhere")).unwrap_err();
    assert_eq!(missing.code(), "internal");
    let said = missing.to_string();
    assert!(
        said.starts_with(&format!(
            "read {}: ",
            dir.0.join("nowhere/exograph.toml").display()
        )),
        "{said}"
    );

    // A directory of that name can be opened, and is refused all the same.
    let other = dir.0.join("other");
    std::fs::create_dir_all(other.join("exograph.toml")).unwrap();
    for refused in [
        Config::read(&other).map(|_| ()),
        Config::load(&other).map(|_| ()),
    ] {
        assert_eq!(
            refused.unwrap_err().to_string(),
            format!(
                "read {}: it is not a regular file",
                other.join("exograph.toml").display()
            )
        );
    }

    std::fs::write(dir.0.join("exograph.toml"), [0xffu8, 0xfe]).unwrap();
    let said = Config::read(&dir.0).unwrap_err().to_string();
    assert!(said.starts_with("read "), "{said}");
}
