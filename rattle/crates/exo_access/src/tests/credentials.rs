//! The unit tests of `src/access/credential.rs`, over any store. Each body runs here
//! against a [`MemStore`], and in `disk.rs` against files.

use exo_hash::sha256_hex;

use super::support::{NOW, NoRandom, SameRandom, SeqRandom, chain, small_org};
use crate::credential::*;
use crate::store::{CredentialStore, MemStore};
use crate::token::{ID_LEN, same_hash, token_id};
use crate::{IdentityTrust, Org};

fn org() -> Org {
    small_org()
}

pub fn issued_token_authenticates<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(1);
    let issued = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    let token = &issued.token;
    assert!(token.starts_with("exg_"));
    assert_eq!(token.len(), 4 + ID_LEN + 1 + 64);
    assert_eq!(token.len(), crate::token::TOKEN_LEN);
    let found = authenticate(store, token, NOW + 10).unwrap();
    assert_eq!(found, issued.credential);
    assert!(found.matches_token(token));
    let caller = found.caller();
    assert_eq!(caller.trust, IdentityTrust::Credential);
    assert_eq!(caller.chain, chain("person:alice"));
    // The write log gets a reference, not the id a token carries.
    let reference = found.log_ref();
    assert_eq!(caller.credential.as_deref(), Some(reference.as_str()));
    assert_eq!(reference.len(), 16);
    assert!(!reference.contains(&found.id), "{reference}");
    let other = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    assert_ne!(other.credential.log_ref(), reference);
    assert!(!found.matches_token(&other.token));
    assert_eq!(
        reference,
        sha256_hex(
            format!(
                "exograph-credential-ref/1\n{}",
                sha256_hex(token.as_bytes())
            )
            .as_bytes()
        )[..16]
    );
    revoke(store, &other.credential.id, NOW).unwrap();
    let other = load(store, &other.credential.id).unwrap().unwrap();

    let text = store.read(&found.id).unwrap().unwrap();
    let secret = token.rsplit('_').next().unwrap();
    assert!(!text.contains(secret), "{text}");
    assert!(!text.contains(token.as_str()), "{text}");
    // Byte for byte what the reference writes.
    assert_eq!(
        text,
        format!(
            "{{\"v\":1,\"id\":\"{}\",\"chain\":\"person:alice\",\"created\":\"2026-11-30T22:14:05Z\",\"token_sha256\":\"{}\"}}\n",
            found.id,
            sha256_hex(token.as_bytes())
        )
    );
    let all = list(store).unwrap();
    assert_eq!(all.len(), 2);
    assert!(all.contains(&issued.credential));
    assert!(all.contains(&other));
    // The token is not in what `{:?}` prints either.
    assert!(!format!("{issued:?}").contains(secret));
}

pub fn wrong_tokens_are_refused<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(2);
    let issued = issue(
        store,
        &mut random,
        &org,
        chain("person:bob"),
        Some(NOW + 60),
        NOW,
    )
    .unwrap();
    let token = issued.token.clone();
    // One hex digit of the secret changed.
    let mut wrong = token.clone();
    let last = wrong.pop().unwrap();
    wrong.push(if last == '0' { '1' } else { '0' });
    assert!(authenticate(store, &wrong, NOW).is_none());
    for bad in [
        "",
        "exg_",
        "Bearer x",
        "exg_../../exograph_00",
        &token[..token.len() - 1],
        &format!("{token}0"),
        &token.replace("exg_", "exh_"),
    ] {
        assert!(authenticate(store, bad, NOW).is_none(), "{bad:?}");
    }
    // An id that does not exist, with a well-formed secret.
    let other = format!("exg_000000000000_{}", &token[token.len() - 64..]);
    assert!(authenticate(store, &other, NOW).is_none());

    assert!(authenticate(store, &token, NOW + 59).is_some());
    assert!(authenticate(store, &token, NOW + 60).is_none(), "expired");

    let revoked = revoke(store, &issued.credential.id, NOW + 1).unwrap();
    assert_eq!(revoked.revoked, Some(NOW + 1));
    assert!(authenticate(store, &token, NOW + 2).is_none());
    // A second revoke keeps the first time.
    assert_eq!(
        revoke(store, &issued.credential.id, NOW + 5)
            .unwrap()
            .revoked,
        Some(NOW + 1)
    );
    assert_eq!(
        revoke(store, "abcdefabcdef", NOW).unwrap_err().code(),
        "not_found"
    );
    // An id that is no id names no credential either.
    assert_eq!(
        revoke(store, "../../etc/passwd", NOW).unwrap_err().code(),
        "not_found"
    );
}

pub fn a_malformed_secret_names_no_credential<S: CredentialStore>(store: &mut S) {
    let org = org();
    let issued = issue(
        store,
        &mut SeqRandom(3),
        &org,
        chain("person:bob"),
        None,
        NOW,
    )
    .unwrap();
    let id = issued.credential.id.clone();
    assert_eq!(token_id(&issued.token), Some(id.as_str()));
    for secret in ["zz".repeat(32), "ab".repeat(31), "AB".repeat(32)] {
        let token = format!("exg_{id}_{secret}");
        assert_eq!(token_id(&token), None, "{token}");
        assert!(authenticate(store, &token, NOW).is_none());
    }
}

pub fn another_version_or_a_bad_parent_is_refused<S: CredentialStore>(store: &mut S) {
    let org = org();
    let issued = issue(
        store,
        &mut SeqRandom(4),
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    let good = store.read(&issued.credential.id).unwrap().unwrap();

    let other_version = good
        .replace("\"v\":1", "\"v\":2")
        .replace(&issued.credential.id, "0a0a0a0a0a0a");
    assert_ne!(other_version, good);
    store.write("0a0a0a0a0a0a", &other_version, false).unwrap();
    assert!(load(store, "0a0a0a0a0a0a").is_err(), "v 2");

    let bad_parent = good
        .replace(&issued.credential.id, "0b0b0b0b0b0b")
        .replace("\"created\":", "\"parent\":\"../evil\",\"created\":");
    assert!(bad_parent.contains("\"parent\":\"../evil\""));
    store.write("0b0b0b0b0b0b", &bad_parent, false).unwrap();
    assert!(load(store, "0b0b0b0b0b0b").is_err(), "parent");

    // A file that holds another credential's id.
    store.write("0c0c0c0c0c0c", &good, false).unwrap();
    let err = load(store, "0c0c0c0c0c0c").unwrap_err();
    assert!(err.to_string().contains("holds credential"), "{err}");
    // It authenticates nothing under the name it has.
    let stolen = issued
        .token
        .replace(&issued.credential.id, "0c0c0c0c0c0c");
    assert!(authenticate(store, &stolen, NOW).is_none());

    // None shows up as a credential; all are reported as unreadable, in name order.
    let listing = list_all(store).unwrap();
    assert_eq!(listing.credentials.len(), 1);
    assert_eq!(listing.unreadable.len(), 3);
    for (i, id) in ["0a0a0a0a0a0a", "0b0b0b0b0b0b", "0c0c0c0c0c0c"]
        .iter()
        .enumerate()
    {
        let e = &listing.unreadable[i];
        assert_eq!(e.code(), "internal");
        assert!(e.to_string().contains(id), "{e}");
    }
}

pub fn the_state_of_a_child_follows_its_own_parent<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(5);
    let parent = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    let other = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    let child = exchange(
        store,
        &mut random,
        &org,
        &parent.credential,
        "alice-assistant",
        NOW,
    )
    .unwrap();
    let parent = revoke(store, &parent.credential.id, NOW + 1).unwrap();
    let (other, child) = (other.credential, child.credential);
    // Every order of the listing gives the same answer.
    for all in [
        vec![other.clone(), parent.clone(), child.clone()],
        vec![parent.clone(), other.clone(), child.clone()],
        vec![child.clone(), other.clone(), parent.clone()],
    ] {
        assert_eq!(state(&all, &child, NOW + 2), "revoked");
        assert_eq!(state(&all, &other, NOW + 2), "live");
        assert_eq!(state(&all, &parent, NOW + 2), "revoked");
    }
    // A child whose parent is not in the listing at all is not live.
    assert_eq!(
        state(&[other.clone(), child.clone()], &child, NOW + 2),
        "revoked"
    );
    assert_eq!(line_top(&[other.clone(), child.clone()], &child, NOW), None);
}

pub fn issue_checks_the_chain<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(6);
    let err = issue(
        store,
        &mut random,
        &org,
        chain("person:bob > agent:alice-assistant"),
        None,
        NOW,
    )
    .unwrap_err();
    assert_eq!(err.code(), "refused");
    assert!(issue(store, &mut random, &org, chain("person:carol"), None, NOW).is_err());
    assert!(
        issue(
            store,
            &mut random,
            &org,
            chain("person:alice"),
            Some(NOW),
            NOW
        )
        .is_err()
    );
    // A random source that fails issues nothing, and writes nothing.
    let err = issue(store, &mut NoRandom, &org, chain("person:alice"), None, NOW).unwrap_err();
    assert_eq!(err.code(), "internal");
    assert!(list(store).unwrap().is_empty());
    assert!(store.names().unwrap().is_empty());
    // Nor does a source that repeats itself overwrite a credential.
    let first = issue(
        store,
        &mut SameRandom(7),
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    let err = issue(
        store,
        &mut SameRandom(7),
        &org,
        chain("person:bob"),
        None,
        NOW,
    )
    .unwrap_err();
    assert_eq!(err.code(), "internal");
    assert!(err.to_string().contains("already taken"), "{err}");
    assert_eq!(list(store).unwrap(), [first.credential]);
}

pub fn exchange_adds_one_agent<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(7);
    let parent = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    let child = exchange(
        store,
        &mut random,
        &org,
        &parent.credential,
        "alice-assistant",
        NOW,
    )
    .unwrap();
    assert_eq!(
        child.credential.chain.to_string(),
        "person:alice > agent:alice-assistant"
    );
    assert_eq!(child.credential.expires, Some(NOW + EXCHANGE_SECONDS));
    assert_eq!(
        child.credential.parent.as_deref(),
        Some(parent.credential.id.as_str())
    );
    let grandchild = exchange(
        store,
        &mut random,
        &org,
        &child.credential,
        "review-bot",
        NOW + 10,
    )
    .unwrap();
    assert_eq!(grandchild.credential.expires, Some(NOW + EXCHANGE_SECONDS));
    assert!(authenticate(store, &grandchild.token, NOW + 20).is_some());

    // Never longer than the parent.
    let short = issue(
        store,
        &mut random,
        &org,
        chain("person:alice"),
        Some(NOW + 100),
        NOW,
    )
    .unwrap();
    let c = exchange(
        store,
        &mut random,
        &org,
        &short.credential,
        "review-bot",
        NOW,
    )
    .unwrap();
    assert_eq!(c.credential.expires, Some(NOW + 100));
    // A parent that has expired gives nothing.
    let err = exchange(
        store,
        &mut random,
        &org,
        &short.credential,
        "alice-assistant",
        NOW + 100,
    )
    .unwrap_err();
    assert_eq!(err.code(), "refused");
    assert_eq!(err.to_string(), "the credential expires now");

    // An agent that may not act for the first identity, and names that are not agents.
    let bob = issue(store, &mut random, &org, chain("person:bob"), None, NOW).unwrap();
    let err = exchange(
        store,
        &mut random,
        &org,
        &bob.credential,
        "alice-assistant",
        NOW,
    )
    .unwrap_err();
    assert_eq!(err.code(), "refused");
    assert!(
        err.to_string().contains("may not act for person:bob"),
        "{err}"
    );
    assert_eq!(
        exchange(
            store,
            &mut random,
            &org,
            &parent.credential,
            "person:bob",
            NOW
        )
        .unwrap_err()
        .code(),
        "invalid_argument"
    );
    assert_eq!(
        exchange(
            store,
            &mut random,
            &org,
            &child.credential,
            "alice-assistant",
            NOW
        )
        .unwrap_err()
        .code(),
        "invalid_argument",
        "twice in a chain"
    );

    // Revoking the first revokes the whole line.
    revoke(store, &parent.credential.id, NOW + 30).unwrap();
    assert!(authenticate(store, &child.token, NOW + 31).is_none());
    assert!(authenticate(store, &grandchild.token, NOW + 31).is_none());
    assert!(authenticate(store, &short.token, NOW + 31).is_some());
    let all = list(store).unwrap();
    let find = |id: &str| all.iter().find(|c| c.id == id).unwrap();
    assert_eq!(
        state(&all, find(&grandchild.credential.id), NOW + 31),
        "revoked"
    );
    assert_eq!(state(&all, find(&short.credential.id), NOW + 31), "live");
    assert_eq!(
        state(&all, find(&short.credential.id), NOW + 100),
        "expired"
    );
}

pub fn a_line_is_named_by_its_issued_credential<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(8);
    let top = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    let child = exchange(
        store,
        &mut random,
        &org,
        &top.credential,
        "alice-assistant",
        NOW,
    )
    .unwrap();
    let grandchild = exchange(
        store,
        &mut random,
        &org,
        &child.credential,
        "review-bot",
        NOW,
    )
    .unwrap();
    let id = |issued: &Issued| issued.credential.id.clone();
    for issued in [&top, &child, &grandchild] {
        let (found, line) = authenticate_line(store, &issued.token, NOW).unwrap();
        assert_eq!(found.id, id(issued));
        assert_eq!(line, id(&top));
    }
    let all = list(store).unwrap();
    assert_eq!(
        line_top(&all, &grandchild.credential, NOW),
        Some(top.credential.id.as_str())
    );
    // A line whose top is revoked, or a credential that expired, is no line.
    assert_eq!(
        line_top(&all, &grandchild.credential, NOW + EXCHANGE_SECONDS),
        None
    );
    revoke(store, &top.credential.id, NOW).unwrap();
    let all = list(store).unwrap();
    assert_eq!(line_top(&all, &child.credential, NOW), None);
    assert!(authenticate_line(store, &grandchild.token, NOW).is_none());
}

pub fn expired_exchanged_credentials_are_pruned<S: CredentialStore>(store: &mut S) {
    let org = org();
    let mut random = SeqRandom(9);
    let parent = issue(
        store,
        &mut random,
        &org,
        chain("person:alice"),
        Some(NOW + 60),
        NOW,
    )
    .unwrap();
    let forever = issue(store, &mut random, &org, chain("person:alice"), None, NOW).unwrap();
    let mut children = Vec::new();
    for _ in 0..5 {
        children.push(
            exchange(
                store,
                &mut random,
                &org,
                &forever.credential,
                "review-bot",
                NOW,
            )
            .unwrap(),
        );
    }
    let short = exchange(
        store,
        &mut random,
        &org,
        &parent.credential,
        "review-bot",
        NOW,
    )
    .unwrap();
    assert_eq!(list(store).unwrap().len(), 8);
    // Nothing has expired long enough.
    assert_eq!(prune(store, NOW + 60 + PRUNE_AFTER_SECONDS - 1).unwrap(), 0);
    // The short child is gone; its expired parent, issued by hand, stays.
    assert_eq!(prune(store, NOW + 60 + PRUNE_AFTER_SECONDS).unwrap(), 1);
    assert!(load(store, &short.credential.id).unwrap().is_none());
    assert!(load(store, &parent.credential.id).unwrap().is_some());
    let later = NOW + EXCHANGE_SECONDS + PRUNE_AFTER_SECONDS;
    assert_eq!(prune(store, later).unwrap(), 5);
    let left: Vec<String> = list(store).unwrap().into_iter().map(|c| c.id).collect();
    assert_eq!(left.len(), 2);
    assert!(left.contains(&forever.credential.id) && left.contains(&parent.credential.id));
    assert!(authenticate(store, &forever.token, later).is_some());
    assert!(authenticate(store, &children[0].token, later).is_none());
    assert_eq!(prune(store, i64::MAX).unwrap(), 0);
}

pub fn a_far_future_expiry_is_refused_and_one_bad_file_hides_no_other<S: CredentialStore>(
    store: &mut S,
) {
    let org = org();
    let mut random = SeqRandom(10);
    // Past the year 9999 the stored time would not read back.
    let err = issue(
        store,
        &mut random,
        &org,
        chain("person:alice"),
        Some(NOW + 3_000_000_000 * 86_400),
        NOW,
    )
    .unwrap_err();
    assert_eq!(err.code(), "invalid_argument", "{err}");
    assert!(
        issue(
            store,
            &mut random,
            &org,
            chain("person:alice"),
            Some(i64::MAX),
            NOW
        )
        .is_err()
    );
    assert!(
        issue(
            store,
            &mut random,
            &org,
            chain("person:alice"),
            Some(NOW + MAX_LIFETIME_SECONDS + 1),
            NOW
        )
        .is_err()
    );
    let longest = issue(
        store,
        &mut random,
        &org,
        chain("person:alice"),
        Some(NOW + MAX_LIFETIME_SECONDS),
        NOW,
    )
    .unwrap();
    assert_eq!(
        load(store, &longest.credential.id).unwrap(),
        Some(longest.credential.clone()),
        "the longest expiry reads back"
    );
    let good = issue(store, &mut random, &org, chain("person:bob"), None, NOW).unwrap();

    // A file that does not read back, as a year past 9999 would write.
    let text = store
        .read(&good.credential.id)
        .unwrap()
        .unwrap()
        .replace(&good.credential.id, "fa005a7f888e")
        .replace(
            "\"created\":\"",
            "\"expires\":\"8215747-12-14T00:00:00Z\",\"created\":\"",
        );
    store.write("fa005a7f888e", &text, false).unwrap();
    assert!(load(store, "fa005a7f888e").is_err());

    let listing = list_all(store).unwrap();
    let mut ids: Vec<&str> = listing.credentials.iter().map(|c| c.id.as_str()).collect();
    ids.sort();
    let mut want = vec![longest.credential.id.as_str(), good.credential.id.as_str()];
    want.sort();
    assert_eq!(ids, want);
    assert_eq!(listing.unreadable.len(), 1);
    assert!(
        listing.unreadable[0].to_string().contains("fa005a7f888e"),
        "{}",
        listing.unreadable[0]
    );
    assert_eq!(list(store).unwrap().len(), 2);
    // Another credential is still revoked; the bad one says what to do.
    assert!(revoke(store, &good.credential.id, NOW + 1).is_ok());
    let err = revoke(store, "fa005a7f888e", NOW + 1).unwrap_err();
    assert!(err.to_string().contains("remove the file"), "{err}");
}

#[test]
fn an_issued_token_authenticates_and_its_file_holds_no_token() {
    issued_token_authenticates(&mut MemStore::new());
}

#[test]
fn wrong_malformed_expired_and_revoked_tokens_are_refused() {
    wrong_tokens_are_refused(&mut MemStore::new());
}

#[test]
fn a_token_with_a_malformed_secret_names_no_credential() {
    a_malformed_secret_names_no_credential(&mut MemStore::new());
}

#[test]
fn a_credential_file_of_another_version_or_with_a_bad_parent_is_refused() {
    another_version_or_a_bad_parent_is_refused(&mut MemStore::new());
}

#[test]
fn the_state_of_a_child_follows_its_own_parent_and_no_other_credential() {
    the_state_of_a_child_follows_its_own_parent(&mut MemStore::new());
}

#[test]
fn issue_checks_the_chain_and_the_random_source() {
    issue_checks_the_chain(&mut MemStore::new());
}

#[test]
fn exchange_adds_one_agent_for_at_most_an_hour_and_dies_with_its_parent() {
    exchange_adds_one_agent(&mut MemStore::new());
}

#[test]
fn a_line_of_credentials_is_named_by_its_issued_credential() {
    a_line_is_named_by_its_issued_credential(&mut MemStore::new());
}

#[test]
fn expired_exchanged_credentials_are_pruned_from_memory() {
    expired_exchanged_credentials_are_pruned(&mut MemStore::new());
}

#[test]
fn a_far_future_expiry_is_refused_and_one_bad_file_hides_no_other_in_memory() {
    a_far_future_expiry_is_refused_and_one_bad_file_hides_no_other(&mut MemStore::new());
}

#[test]
fn durations() {
    assert_eq!(parse_duration("90s").unwrap(), 90);
    assert_eq!(parse_duration("45m").unwrap(), 2700);
    assert_eq!(parse_duration("12h").unwrap(), 43_200);
    assert_eq!(parse_duration("30d").unwrap(), 2_592_000);
    assert_eq!(parse_duration("3650d").unwrap(), MAX_LIFETIME_SECONDS);
    assert_eq!(parse_duration(" 007h\n").unwrap(), 7 * 3600);
    for bad in [
        "3651d",
        "3000000000d",
        "",
        "d",
        "0h",
        "1.5h",
        "-1h",
        "+1h",
        "1w",
        "h1",
        "1 h",
        "1hh",
        "99999999999999999999d",
        "9223372036854775807s",
        "9223372036854775808s",
        "106751991167301d",
        // A last character of more than one byte is refused, not split inside.
        "9é",
        "é",
        "30日",
        "1\u{1d4b3}",
        "é1d",
        "\u{661}d",
        "1\u{0}d",
    ] {
        let err = parse_duration(bad).unwrap_err();
        assert_eq!(err.code(), "invalid_argument", "{bad:?}");
    }
    assert_eq!(
        parse_duration(" 3651d ").unwrap_err().to_string(),
        "expires: \"3651d\" is longer than ten years (3650d)"
    );
    assert_eq!(
        parse_duration(" 1w ").unwrap_err().to_string(),
        "expires: \" 1w \" is not a duration such as 90s, 45m, 12h or 30d"
    );
}

#[test]
fn same_hash_compares_every_byte() {
    let a = [7u8; 32];
    let mut b = a;
    assert!(same_hash(&a, &b));
    b[31] ^= 1;
    assert!(!same_hash(&a, &b));
    b = a;
    b[0] ^= 0x80;
    assert!(!same_hash(&a, &b));
    for i in 0..32 {
        for bit in 0..8 {
            let mut c = a;
            c[i] ^= 1 << bit;
            assert!(!same_hash(&a, &c), "byte {i} bit {bit}");
        }
    }
}

#[test]
fn expiry_rules_at_the_edges_of_time() {
    assert!(check_expiry(None, i64::MAX).is_ok());
    assert!(check_expiry(Some(NOW + 1), NOW).is_ok());
    assert!(check_expiry(Some(NOW), NOW).is_err());
    assert!(check_expiry(Some(NOW - 1), NOW).is_err());
    assert!(check_expiry(Some(NOW + MAX_LIFETIME_SECONDS), NOW).is_ok());
    assert!(check_expiry(Some(NOW + MAX_LIFETIME_SECONDS + 1), NOW).is_err());
    // `now` so late that ten years more does not fit an i64.
    assert!(check_expiry(Some(i64::MAX), i64::MAX - 1).is_err());
    assert!(check_expiry(Some(i64::MIN + 1), i64::MIN).is_ok());

    assert_eq!(exchange_expiry(None, NOW), Some(NOW + EXCHANGE_SECONDS));
    assert_eq!(exchange_expiry(Some(NOW + 5), NOW), Some(NOW + 5));
    assert_eq!(
        exchange_expiry(Some(NOW + 2 * EXCHANGE_SECONDS), NOW),
        Some(NOW + EXCHANGE_SECONDS)
    );
    assert_eq!(exchange_expiry(Some(NOW), NOW), None);
    assert_eq!(exchange_expiry(Some(NOW - 1), NOW), None);
    // The reference would overflow here; this refuses.
    assert_eq!(exchange_expiry(None, i64::MAX), None);
    assert_eq!(exchange_expiry(None, i64::MAX - EXCHANGE_SECONDS + 1), None);
}

/// A line of parents that loops, or is longer than any chain, is no line: the walk up
/// it is bounded.
#[test]
fn a_loop_of_parents_authenticates_nothing_and_ends() {
    let org = org();
    let mut store = MemStore::new();
    let mut random = SeqRandom(11);
    let a = issue(
        &mut store,
        &mut random,
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    let b = issue(
        &mut store,
        &mut random,
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    let (ia, ib) = (a.credential.id.clone(), b.credential.id.clone());
    // Each names the other as its parent; then one names itself.
    let with_parent = |store: &MemStore, id: &str, parent: &str| {
        store.read(id).unwrap().unwrap().replace(
            "\"created\":",
            &format!("\"parent\":\"{parent}\",\"created\":"),
        )
    };
    let ta = with_parent(&store, &ia, &ib);
    let tb = with_parent(&store, &ib, &ia);
    store.write(&ia, &ta, false).unwrap();
    store.write(&ib, &tb, false).unwrap();
    assert!(authenticate(&store, &a.token, NOW).is_none());
    assert!(authenticate(&store, &b.token, NOW).is_none());
    let all = list(&store).unwrap();
    assert_eq!(all.len(), 2);
    assert_eq!(state(&all, &all[0], NOW), "revoked");
    assert_eq!(line_top(&all, &all[0], NOW), None);

    let own = store.read(&ia).unwrap().unwrap().replace(&ib, &ia);
    store.write(&ia, &own, false).unwrap();
    assert!(authenticate(&store, &a.token, NOW).is_none());
}

#[test]
fn a_listing_is_oldest_first_then_by_id() {
    let org = org();
    let mut store = MemStore::new();
    let mut random = SeqRandom(12);
    let mut made = Vec::new();
    for now in [NOW + 5, NOW, NOW + 5, NOW - 3, NOW] {
        made.push(
            issue(
                &mut store,
                &mut random,
                &org,
                chain("person:bob"),
                None,
                now,
            )
            .unwrap()
            .credential,
        );
    }
    made.sort_by(|a, b| a.created.cmp(&b.created).then_with(|| a.id.cmp(&b.id)));
    assert_eq!(list(&store).unwrap(), made);
}

/// A line of parents is at most as long as a chain: an issued credential and seven
/// exchanges. One made longer by hand authenticates nothing.
#[test]
fn a_line_longer_than_a_chain_is_no_line() {
    let org = org();
    let mut store = MemStore::new();
    let mut random = SeqRandom(13);
    let top = issue(
        &mut store,
        &mut random,
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    // Each further credential is another issued one, given the last as its parent.
    let mut line = vec![top];
    for _ in 0..9 {
        let next = issue(
            &mut store,
            &mut random,
            &org,
            chain("person:alice"),
            None,
            NOW,
        )
        .unwrap();
        let mut c = next.credential.clone();
        c.parent = Some(line[line.len() - 1].credential.id.clone());
        let mut text = crate::stored::to_json(&c);
        text.push('\n');
        store.write(&c.id, &text, false).unwrap();
        line.push(Issued {
            credential: c,
            token: next.token,
        });
    }
    let all = list(&store).unwrap();
    let top_id = line[0].credential.id.clone();
    for (depth, issued) in line.iter().enumerate() {
        let found = authenticate_line(&store, &issued.token, NOW);
        let top = line_top(&all, &issued.credential, NOW);
        let said = state(&all, &issued.credential, NOW);
        if depth <= 7 {
            assert_eq!(found.unwrap().1, top_id, "depth {depth}");
            assert_eq!(top, Some(top_id.as_str()), "depth {depth}");
            assert_eq!(said, "live", "depth {depth}");
        } else {
            assert!(found.is_none(), "depth {depth}");
            assert_eq!(said, "revoked", "depth {depth}");
            // As in the reference, `line_top` walks one step further than the others.
            assert_eq!(top.is_some(), depth == 8, "depth {depth}");
        }
    }
}
