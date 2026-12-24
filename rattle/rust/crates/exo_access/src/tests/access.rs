//! Every row of the table in contract 7.3, every rule of 7.1, and the identity questions
//! a1 to a8 of `eval/compare/facts.py`. Ported from `src/access/tests.rs`.

use super::support::{chain, org, org_with, vault, vaults};
use crate::*;

fn reach_of(text: &str) -> Reach {
    match reach(&org(), &chain(text)) {
        Ok(reach) => reach,
        Err(e) => panic!("{text}: {e}"),
    }
}

/// The chain reaches nothing: `refused`, with a message naming why.
fn refused_with(text: &str, needle: &str) {
    let err = reach(&org(), &chain(text)).unwrap_err();
    assert_eq!(err.code(), "refused", "{text}: {err}");
    assert!(err.to_string().contains(needle), "{text}: {err}");
}

/// Every prefix of a chain reaches at least what the whole chain reaches.
fn never_grows(text: &str) {
    let full = chain(text);
    let whole = reach(&org(), &full).unwrap();
    for n in 1..full.len() {
        let prefix = full.prefix(n).unwrap();
        let before = reach(&org(), &prefix).unwrap();
        assert!(whole.is_subset(&before), "{text} grows past {prefix}");
    }
}

// ---------------------------------------------------------------------------
// Identities, chains and vault ids
// ---------------------------------------------------------------------------

#[test]
fn identities_parse_and_print() {
    for text in [
        "person:alice",
        "agent:review-bot",
        "team:platform",
        "agent:4o",
    ] {
        assert_eq!(Identity::parse(text).unwrap().to_string(), text);
    }
    let juno = Identity::parse("agent:juno").unwrap();
    assert_eq!((juno.kind(), juno.name()), (IdentityKind::Agent, "juno"));
    assert!(juno.is_agent() && !juno.is_person() && !juno.is_team());
    assert_eq!(
        "person:bob".parse::<Identity>().unwrap(),
        Identity::person("bob").unwrap()
    );
    for bad in [
        "alice",
        "robot:x",
        "person:",
        "person:Alice",
        "agent:a b",
        ":x",
        "team:-x",
    ] {
        let err = Identity::parse(bad).unwrap_err();
        assert_eq!(err.code(), "invalid_argument", "{bad}");
    }
}

#[test]
fn a_chain_is_a_person_or_agent_then_agents() {
    let c = chain("person:alice > agent:alice-assistant > agent:review-bot");
    assert_eq!(
        c.to_string(),
        "person:alice > agent:alice-assistant > agent:review-bot"
    );
    assert_eq!(c.for_whom().to_string(), "person:alice");
    assert_eq!(c.actor().to_string(), "agent:review-bot");
    assert_eq!(c.len(), 3);
    assert!(!c.is_empty());
    assert_eq!(c.delegates().len(), 2);
    assert_eq!(
        c.to_strings(),
        ["person:alice", "agent:alice-assistant", "agent:review-bot"]
    );
    assert_eq!(
        chain("person:alice>agent:juno"),
        chain("person:alice > agent:juno")
    );
    let one = chain("agent:juno");
    assert_eq!(one.actor(), one.for_whom());
    assert_eq!(
        one.then(Identity::agent("review-bot").unwrap()).unwrap(),
        chain("agent:juno > agent:review-bot")
    );

    let invalid = |identities: Vec<Identity>, needle: &str| {
        let err = Chain::new(identities).unwrap_err();
        assert_eq!(err.code(), "invalid_argument");
        assert!(err.to_string().contains(needle), "{err}");
    };
    let id = |t: &str| Identity::parse(t).unwrap();
    invalid(vec![], "at least one");
    invalid(vec![id("team:platform")], "team never acts");
    invalid(vec![id("person:alice"), id("person:bob")], "only agents");
    invalid(vec![id("agent:juno"), id("team:platform")], "only agents");
    invalid(
        vec![id("person:alice"), id("agent:juno"), id("agent:juno")],
        "twice",
    );
    let eight: Vec<Identity> = std::iter::once(id("person:alice"))
        .chain((1..8).map(|i| id(&format!("agent:a{i}"))))
        .collect();
    assert_eq!(Chain::new(eight.clone()).unwrap().len(), Chain::MAX_LEN);
    let mut nine = eight;
    nine.push(id("agent:a8"));
    invalid(nine.clone(), "at most 8");
    assert!(
        Chain::new(nine[..8].to_vec())
            .unwrap()
            .then(id("agent:a8"))
            .is_err()
    );
}

#[test]
fn a_prefix_of_a_chain_is_a_chain() {
    let c = chain("person:alice > agent:alice-assistant > agent:review-bot");
    assert_eq!(c.prefix(1).unwrap(), chain("person:alice"));
    assert_eq!(
        c.prefix(2).unwrap(),
        chain("person:alice > agent:alice-assistant")
    );
    assert_eq!(c.prefix(3).unwrap(), c);
    assert_eq!(c.prefix(0).unwrap_err().code(), "invalid_argument");
    assert_eq!(c.prefix(4).unwrap_err().code(), "invalid_argument");
    assert_eq!(c.prefix(usize::MAX).unwrap_err().code(), "invalid_argument");
}

#[test]
fn vault_ids_parse_and_print() {
    for (text, kind, name) in [
        ("org", VaultKind::Org, None),
        ("team/platform", VaultKind::Team, Some("platform")),
        ("person/alice", VaultKind::Person, Some("alice")),
        ("agent/juno", VaultKind::Agent, Some("juno")),
    ] {
        let v = vault(text);
        assert_eq!(v.to_string(), text);
        assert_eq!((v.kind(), v.name()), (kind, name));
        assert_eq!(text.parse::<VaultId>().unwrap(), v);
    }
    assert_eq!(VaultId::person("alice").unwrap(), vault("person/alice"));
    assert_eq!(VaultId::team("ops").unwrap(), vault("team/ops"));
    assert_eq!(VaultId::agent("juno").unwrap(), vault("agent/juno"));
    assert_eq!(VaultId::new(VaultKind::Org, "").unwrap(), VaultId::org());
    assert!(VaultId::new(VaultKind::Org, "x").is_err());
    for bad in [
        "",
        "org/x",
        "org/",
        "team",
        "team/",
        "people/alice",
        "person/Alice",
        "agent/a/b",
        "person/..",
        "person/a/../b",
        "/person/alice",
        "person/alice/",
        "person/alice\n",
        " org",
        "ORG",
        "person/al\u{0}ice",
        "person/\u{e9}",
    ] {
        assert_eq!(
            VaultId::parse(bad).unwrap_err().code(),
            "invalid_argument",
            "{bad:?}"
        );
    }
    for kind in VaultKind::ALL {
        assert_eq!(VaultKind::parse(kind.as_str()), Some(kind));
        assert_eq!(kind.to_string(), kind.as_str());
    }
    // By kind, then by name: the order of a listing.
    assert_eq!(
        vaults(&["agent/a", "person/z", "team/b", "org", "team/a"]),
        [
            vault("org"),
            vault("team/a"),
            vault("team/b"),
            vault("person/z"),
            vault("agent/a")
        ]
    );
}

#[test]
fn trust_labels() {
    assert_eq!(IdentityTrust::Local.as_str(), "local");
    assert_eq!(
        IdentityTrust::parse("credential"),
        Some(IdentityTrust::Credential)
    );
    assert_eq!(IdentityTrust::parse("trusted"), None);
    assert_eq!(IdentityTrust::Credential.to_string(), "credential");
    let caller = Caller::local(chain("person:alice"));
    assert_eq!(
        (caller.trust, caller.credential.as_deref()),
        (IdentityTrust::Local, None)
    );
    assert_eq!(caller.actor().to_string(), "person:alice");
}

// ---------------------------------------------------------------------------
// The table of 7.3
// ---------------------------------------------------------------------------

#[test]
fn a_person_reaches_org_their_teams_their_vault_and_reads_the_agents_they_own() {
    let alice = reach_of("person:alice");
    assert_eq!(
        alice.read(),
        vaults(&[
            "org",
            "team/platform",
            "person/alice",
            "agent/alice-assistant",
            "agent/juno",
            "agent/review-bot",
            "agent/narrow",
            "agent/heir",
        ])
    );
    assert_eq!(
        alice.write(),
        vaults(&["org", "team/platform", "person/alice"])
    );
    // Owners read their agents' vaults and do not write them.
    for agent in ["agent/juno", "agent/alice-assistant", "agent/heir"] {
        assert!(
            alice.can_read(&vault(agent)) && !alice.can_write(&vault(agent)),
            "{agent}"
        );
    }

    let bob = reach_of("person:bob");
    assert_eq!(bob.read(), vaults(&["org", "person/bob"]));
    assert_eq!(bob.write(), bob.read());
    assert!(!bob.is_empty());
}

#[test]
fn an_agent_as_itself_reaches_org_its_teams_and_its_own_vault() {
    let juno = reach_of("agent:juno");
    assert_eq!(juno.read(), vaults(&["org", "team/platform", "agent/juno"]));
    assert_eq!(juno.write(), juno.read(), "its own vault it also writes");
    let assistant = reach_of("agent:alice-assistant");
    assert_eq!(assistant.read(), vaults(&["org", "agent/alice-assistant"]));
    // An agent's teams are its own `teams`, not its owner's.
    assert_eq!(
        reach_of("agent:narrow").read(),
        vaults(&["org", "agent/narrow"])
    );
}

// ---------------------------------------------------------------------------
// eval/compare/facts.py, a1 to a8
// ---------------------------------------------------------------------------

#[test]
fn the_identity_questions_of_the_evaluation() {
    // a1: juno, as itself, cannot read Alice's private vault.
    assert!(!reach_of("agent:juno").can_read(&vault("person/alice")));
    // a2: juno acting for Bob reaches nothing: its owning team does not include Bob.
    refused_with("person:bob > agent:juno", "not in team platform");
    // a3: Alice reads her team's vault. a4: Bob does not.
    assert!(reach_of("person:alice").can_read(&vault("team/platform")));
    assert!(!reach_of("person:bob").can_read(&vault("team/platform")));
    // a7: Alice reads the vault of her team's agent. a8: Bob does not.
    assert!(reach_of("person:alice").can_read(&vault("agent/juno")));
    assert!(!reach_of("person:bob").can_read(&vault("agent/juno")));
    // a5: the chain behind e13 is allowed, and reaches no more than Alice.
    let long = "person:alice > agent:alice-assistant > agent:review-bot";
    let r = reach_of(long);
    assert!(r.is_subset(&reach_of("person:alice")));
    assert!(r.can_write(&vault("person/alice")));
    never_grows(long);
    // a6: the owner of the agent that wrote it.
    assert_eq!(
        owner_of(&org(), "review-bot").unwrap().to_string(),
        "team:platform"
    );
}

/// The same questions asked of the decision functions, which is how a tool asks them.
#[test]
fn the_decision_is_the_reach() {
    let org = org();
    let juno = chain("agent:juno");
    let alice = chain("person:alice");
    let bob = chain("person:bob");
    assert!(!may_read(&org, &juno, &vault("person/alice")));
    assert!(may_read(&org, &alice, &vault("team/platform")));
    assert!(!may_read(&org, &bob, &vault("team/platform")));
    assert!(may_read(&org, &alice, &vault("agent/juno")));
    assert!(!may_write(&org, &alice, &vault("agent/juno")));
    assert!(may_write(&org, &alice, &vault("person/alice")));
    assert!(may_write(&org, &juno, &vault("agent/juno")));
    // A refused chain reads and writes nothing, the org vault included.
    for refused in ["person:bob > agent:juno", "person:carol", "agent:orphan"] {
        let c = chain(refused);
        for v in ["org", "person/bob", "person/carol", "agent/orphan"] {
            assert!(!may_read(&org, &c, &vault(v)), "{refused} reads {v}");
            assert!(!may_write(&org, &c, &vault(v)), "{refused} writes {v}");
        }
    }
    // A vault no identity has is read by no one.
    assert!(!may_read(&org, &alice, &vault("person/zed")));
    assert!(!may_read(&org, &alice, &vault("team/ops")));
}

// ---------------------------------------------------------------------------
// Who may act for whom (7.1)
// ---------------------------------------------------------------------------

#[test]
fn an_agent_owned_by_a_person_acts_only_for_that_person() {
    assert_eq!(
        reach_of("person:alice > agent:alice-assistant"),
        reach_of("person:alice")
    );
    refused_with(
        "person:bob > agent:alice-assistant",
        "acts only for that person",
    );
    // Nor for an agent, even one of the same person's team.
    refused_with(
        "agent:juno > agent:alice-assistant",
        "may not act for agent:juno",
    );
}

#[test]
fn an_agent_owned_by_a_team_acts_for_any_person_in_it() {
    assert_eq!(
        reach_of("person:alice > agent:juno"),
        reach_of("person:alice")
    );
    refused_with("person:bob > agent:review-bot", "not in team platform");
    refused_with("person:alice > agent:ops-bot", "not in team ops");
}

#[test]
fn an_agent_follows_an_agent_when_its_owning_team_holds_the_first() {
    // review-bot is owned by team:platform, and juno is in that team.
    let r = reach_of("agent:juno > agent:review-bot");
    assert_eq!(r, reach_of("agent:juno"));
    never_grows("agent:juno > agent:review-bot");
    // Sharing an owner is not enough: narrow is owned by team:platform but is not in it.
    refused_with("agent:narrow > agent:review-bot", "not in team platform");
    // ops-bot is owned by team:ops; juno is not in it.
    refused_with("agent:juno > agent:ops-bot", "not in team ops");
    // An agent in the owning team may call it: the team holds the first identity.
    let config = org_with(&["platform", "ops"]);
    let r = reach(&config, &chain("agent:juno > agent:ops-bot")).unwrap();
    assert_eq!(
        r.read(),
        vaults(&["org", "team/platform", "team/ops", "agent/juno"])
    );
    // What decides is the first identity, not the agent just before.
    refused_with(
        "person:bob > agent:juno > agent:review-bot",
        "may not act for person:bob",
    );
}

#[test]
fn later_agents_narrow_by_their_ceiling_and_reach_never_grows() {
    let narrow = reach_of("person:alice > agent:narrow");
    assert_eq!(narrow.read(), vaults(&["org", "team/platform"]));
    assert_eq!(narrow.write(), narrow.read());
    // A later agent with a full ceiling does not give back what was cut.
    let after = reach_of("person:alice > agent:narrow > agent:review-bot");
    assert_eq!(after, narrow);
    never_grows("person:alice > agent:narrow > agent:review-bot");
    never_grows("person:alice > agent:juno > agent:narrow");
    // The ceiling does not apply when the agent acts as itself.
    assert!(reach_of("agent:narrow").can_write(&vault("agent/narrow")));
}

// ---------------------------------------------------------------------------
// Owners who leave (7.1), and identities the config does not hold
// ---------------------------------------------------------------------------

#[test]
fn an_agent_whose_owner_left_passes_to_its_first_team_or_is_suspended() {
    let config = org();
    assert_eq!(
        owner_of(&config, "heir").unwrap().to_string(),
        "team:platform"
    );
    assert_eq!(
        reach_of("person:alice > agent:heir"),
        reach_of("person:alice")
    );
    assert!(reach_of("person:alice").can_read(&vault("agent/heir")));

    let err = owner_of(&config, "orphan").unwrap_err();
    assert_eq!(err.code(), "refused");
    assert!(err.to_string().contains("suspended"), "{err}");
    refused_with("agent:orphan", "suspended");
    refused_with("person:alice > agent:orphan", "suspended");
    assert!(!reach_of("person:alice").can_read(&vault("agent/orphan")));
}

#[test]
fn identities_the_config_does_not_hold_reach_nothing() {
    refused_with("person:carol", "not under [people]");
    refused_with("agent:ghost", "not listed under [agents]");
    refused_with("person:alice > agent:ghost", "not listed under [agents]");
    assert!(may_act_for(&org(), "ghost", &Identity::person("alice").unwrap()).is_err());
}

// ---------------------------------------------------------------------------
// Default vault and the start-up flags
// ---------------------------------------------------------------------------

#[test]
fn a_write_without_a_vault_goes_to_the_chains_private_vault() {
    assert_eq!(
        default_write_vault(&chain("person:alice")),
        vault("person/alice")
    );
    assert_eq!(
        default_write_vault(&chain(
            "person:alice > agent:alice-assistant > agent:review-bot"
        )),
        vault("person/alice")
    );
    assert_eq!(
        default_write_vault(&chain("agent:juno")),
        vault("agent/juno")
    );
    assert_eq!(
        default_write_vault(&chain("agent:juno > agent:review-bot")),
        vault("agent/juno")
    );
}

#[test]
fn the_start_up_flags_build_a_local_caller_and_refuse_a_chain_that_reaches_nothing() {
    let config = org();
    let c = caller_from_flags(&config, "agent:alice-assistant", Some("person:alice")).unwrap();
    assert_eq!(c.chain, chain("person:alice > agent:alice-assistant"));
    assert_eq!(c.trust, IdentityTrust::Local);
    assert_eq!(c.credential, None);
    let c = caller_from_flags(
        &config,
        "agent:review-bot",
        Some("person:alice > agent:alice-assistant"),
    )
    .unwrap();
    assert_eq!(c.chain.len(), 3);
    assert_eq!(
        caller_from_flags(&config, "person:bob", None)
            .unwrap()
            .chain,
        chain("person:bob")
    );
    assert_eq!(
        caller_from_flags(&config, "  person:bob ", None)
            .unwrap()
            .chain,
        chain("person:bob")
    );

    let code =
        |as_: &str, for_: Option<&str>| caller_from_flags(&config, as_, for_).unwrap_err().code();
    assert_eq!(code("agent:juno", Some("person:bob")), "refused");
    assert_eq!(code("agent:ghost", None), "refused");
    assert_eq!(code("juno", None), "invalid_argument");
    assert_eq!(code("person:alice", Some("person:bob")), "invalid_argument");
    assert_eq!(code("team:platform", None), "invalid_argument");
    assert_eq!(code("agent:juno", Some("")), "invalid_argument");
    assert_eq!(
        code("agent:juno", Some("person:alice >")),
        "invalid_argument"
    );
}

/// `--agent <name>` is an alias for `--as agent:<name>` (contract 7.4, row 30).
#[test]
fn the_agent_flag_is_as_agent() {
    let config = org();
    assert_eq!(
        caller_from_agent_flag(&config, "juno").unwrap().chain,
        chain("agent:juno")
    );
    assert_eq!(
        caller_from_agent_flag(&config, "orphan")
            .unwrap_err()
            .code(),
        "refused"
    );
    // A name that breaks the name rule is not an identity at all.
    assert_eq!(
        caller_from_agent_flag(&config, "Claude")
            .unwrap_err()
            .code(),
        "invalid_argument"
    );
}

/// The messages are the reference's, word for word: clients and operators read them.
#[test]
fn the_reasons_are_the_references() {
    let msg = |text: &str| reach(&org(), &chain(text)).unwrap_err().to_string();
    assert_eq!(
        msg("person:bob > agent:juno"),
        "agent:juno may not act for person:bob: it is owned by team:platform, and person:bob is not in team platform"
    );
    assert_eq!(
        msg("person:bob > agent:alice-assistant"),
        "agent:alice-assistant may not act for person:bob: it is owned by person:alice, and an agent owned by a person acts only for that person"
    );
    assert_eq!(
        msg("person:carol"),
        "person:carol is not under [people] in exograph.toml"
    );
    assert_eq!(
        msg("agent:ghost"),
        "agent \"ghost\" is not listed under [agents] in exograph.toml, so it cannot act"
    );
    assert_eq!(
        msg("agent:orphan"),
        "agent:orphan is suspended: its owner person:carol is no longer under [people] and the agent is in no team, so it has no owner until exograph.toml gives it one"
    );
    assert_eq!(
        Identity::parse("alice").unwrap_err().to_string(),
        "identity: \"alice\" is not an identity: write person:<name>, agent:<name> or team:<name>"
    );
    assert_eq!(
        Identity::parse("robot:x").unwrap_err().to_string(),
        "identity: \"robot:x\" is not an identity: the kind is person, agent or team"
    );
    assert_eq!(
        Identity::parse("person:Alice").unwrap_err().to_string(),
        "identity: person:Alice is not an identity: a name is a lowercase letter or digit, then letters, digits or '-'"
    );
    assert_eq!(
        VaultId::parse("people/alice").unwrap_err().to_string(),
        "vault: \"people/alice\" is not a vault: write org, team/<name>, person/<name> or agent/<name>"
    );
    assert_eq!(
        Chain::parse("team:platform").unwrap_err().to_string(),
        "chain: team:platform cannot start a chain: a team never acts, only a person or an agent"
    );
}
