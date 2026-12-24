//! The properties to prove first, checked here over every chain of up to three
//! identities that the test organisation's names can spell.

use super::support::{org, vault};
use crate::*;

fn identities() -> Vec<Identity> {
    let mut out = Vec::new();
    for person in ["alice", "bob", "carol"] {
        out.push(Identity::person(person).unwrap());
    }
    for agent in [
        "juno",
        "review-bot",
        "alice-assistant",
        "narrow",
        "heir",
        "orphan",
        "ops-bot",
        "ghost",
    ] {
        out.push(Identity::agent(agent).unwrap());
    }
    out
}

/// Every vault an identity or team of the organisation could have, and some no one has.
fn universe() -> Vec<VaultId> {
    let mut out = vec![VaultId::org()];
    for team in ["platform", "ops", "nobody"] {
        out.push(VaultId::team(team).unwrap());
    }
    for id in identities() {
        out.push(VaultId::person(id.name()).unwrap());
        out.push(VaultId::agent(id.name()).unwrap());
    }
    out
}

fn chains() -> Vec<Chain> {
    let ids = identities();
    let mut out = Vec::new();
    for a in &ids {
        let Ok(one) = Chain::of(a.clone()) else {
            continue;
        };
        for b in &ids {
            let Ok(two) = one.then(b.clone()) else {
                continue;
            };
            for c in &ids {
                if let Ok(three) = two.then(c.clone()) {
                    out.push(three);
                }
            }
            out.push(two);
        }
        out.push(one);
    }
    out
}

#[test]
fn what_a_chain_reaches() {
    let org = org();
    let universe = universe();
    let mut allowed = 0;
    let mut refused = 0;
    for chain in chains() {
        let r = match reach(&org, &chain) {
            Ok(r) => r,
            Err(e) => {
                refused += 1;
                assert_eq!(e.code(), "refused", "{chain}");
                // A refused chain reads and writes nothing.
                for v in &universe {
                    assert!(!may_read(&org, &chain, v) && !may_write(&org, &chain, v));
                }
                continue;
            }
        };
        allowed += 1;
        // Listed in order, once each.
        for list in [r.read(), r.write()] {
            for i in 1..list.len() {
                assert!(list[i - 1] < list[i], "{chain}: {list:?}");
            }
        }
        // What is written is read.
        for v in r.write() {
            assert!(r.can_read(v), "{chain} writes {v} and does not read it");
        }
        // The decision functions are the reach.
        for v in &universe {
            assert_eq!(may_read(&org, &chain, v), r.can_read(v), "{chain} {v}");
            assert_eq!(may_write(&org, &chain, v), r.can_write(v), "{chain} {v}");
            assert_eq!(r.can_read(v), r.read().contains(v));
        }
        // Nothing outside the organisation's vaults is reached.
        for v in r.read() {
            assert!(universe.contains(v), "{chain} reaches {v}");
        }
        // A suspended agent's vault is sealed, and no one reads another person's.
        assert!(!r.can_read(&vault("agent/orphan")), "{chain}");
        assert!(!r.can_read(&vault("agent/ghost")), "{chain}");
        let first = chain.for_whom();
        for person in ["alice", "bob", "carol"] {
            let theirs = VaultId::person(person).unwrap();
            if r.can_read(&theirs) {
                assert!(first.is_person() && first.name() == person, "{chain}");
            }
        }
        // An agent's vault is written only by a chain that starts with that agent.
        for v in r.write() {
            if v.kind() == VaultKind::Agent {
                assert!(
                    first.is_agent() && Some(first.name()) == v.name(),
                    "{chain}"
                );
            }
        }
        // Reach never grows along a chain.
        for n in 1..chain.len() {
            let prefix = chain.prefix(n).unwrap();
            let before = reach(&org, &prefix).unwrap();
            assert!(r.is_subset(&before), "{chain} grows past {prefix}");
        }
        // The default vault of a write is one the first identity alone writes.
        let alone = reach(&org, &chain.prefix(1).unwrap()).unwrap();
        assert!(alone.can_write(&default_write_vault(&chain)), "{chain}");
        // Every identity in an allowed chain is known and every delegate may act.
        for agent in chain.delegates() {
            assert_eq!(may_act_for(&org, agent.name(), first).ok(), Some(true));
        }
    }
    assert!(allowed > 20 && refused > 100, "{allowed} {refused}");
}

#[test]
fn a_chain_that_is_refused_stays_refused_when_it_grows() {
    let org = org();
    for chain in chains() {
        if chain.len() == 3 || reach(&org, &chain).is_ok() {
            continue;
        }
        for next in identities() {
            if let Ok(longer) = chain.then(next) {
                assert!(reach(&org, &longer).is_err(), "{longer}");
            }
        }
    }
}
