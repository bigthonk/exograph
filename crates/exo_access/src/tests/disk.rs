//! The same rules over files, and what only files can do wrong: modes, paths, and a
//! directory that is not one.

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;

use exo_hash::sha256_hex;

use super::credentials as bodies;
use super::support::{NOW, SeqRandom, TempRoot, chain, small_org};
use crate::credential::*;
use crate::store::{CredentialStore, DirStore, credentials_dir};
use crate::token::{OsRandom, RandomSource, token_id};

fn mode(p: &Path) -> u32 {
    fs::metadata(p).unwrap().permissions().mode() & 0o777
}

#[test]
fn the_rules_hold_over_files() {
    let run = |name: &str, body: fn(&mut DirStore)| {
        let tmp = TempRoot::new(name);
        body(&mut DirStore::new(tmp.dir()));
    };
    run("issued", bodies::issued_token_authenticates);
    run("wrong", bodies::wrong_tokens_are_refused);
    run("secret", bodies::a_malformed_secret_names_no_credential);
    run(
        "version",
        bodies::another_version_or_a_bad_parent_is_refused,
    );
    run("state", bodies::the_state_of_a_child_follows_its_own_parent);
    run("issue", bodies::issue_checks_the_chain);
    run("exchange", bodies::exchange_adds_one_agent);
    run("line", bodies::a_line_is_named_by_its_issued_credential);
    run("prune", bodies::expired_exchanged_credentials_are_pruned);
    run(
        "far",
        bodies::a_far_future_expiry_is_refused_and_one_bad_file_hides_no_other,
    );
}

#[test]
fn files_are_0600_in_a_directory_of_0700_and_no_temporary_file_is_left() {
    let tmp = TempRoot::new("modes");
    let mut store = DirStore::new(tmp.dir());
    let org = small_org();
    assert_eq!(store.dir(), credentials_dir(tmp.dir()));
    // Nothing is created by looking.
    assert!(list(&store).unwrap().is_empty());
    assert!(!store.dir().exists());

    let issued = issue(
        &mut store,
        &mut SeqRandom(20),
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    let path = store.dir().join(format!("{}.json", issued.credential.id));
    assert_eq!(mode(&path), 0o600);
    assert_eq!(mode(store.dir()), 0o700);
    assert_eq!(
        store.describe(&issued.credential.id),
        path.display().to_string()
    );

    // A directory someone loosened is tightened at the next write, and the rewritten
    // file is 0600 again.
    fs::set_permissions(store.dir(), fs::Permissions::from_mode(0o755)).unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
    revoke(&mut store, &issued.credential.id, NOW + 1).unwrap();
    assert_eq!(mode(store.dir()), 0o700);
    assert_eq!(mode(&path), 0o600);

    let names: Vec<String> = fs::read_dir(store.dir())
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    assert_eq!(names, [format!("{}.json", issued.credential.id)]);
}

/// Audit P1, T-1 (`is_id`, the only path guard of `load`): a token whose id is not
/// twelve lowercase hex digits is refused before any file is read, even when its
/// secret is well formed and a file at the path the id spells holds a matching hash.
#[test]
fn a_token_whose_id_is_a_path_reads_no_file_outside_credentials() {
    let tmp = TempRoot::new("path-id");
    let mut store = DirStore::new(tmp.dir());
    let org = small_org();
    // A real credential, so that credentials/ exists and `..` resolves through it.
    let real = issue(
        &mut store,
        &mut SeqRandom(21),
        &org,
        chain("person:bob"),
        None,
        NOW,
    )
    .unwrap();
    assert!(authenticate(&store, &real.token, NOW).is_some());

    let secret = "ab".repeat(32);
    for id in ["../vaults/ab", "../vaults/abcdef"] {
        let token = format!("exg_{id}_{secret}");
        let planted = store.dir().join(format!("{id}.json"));
        fs::create_dir_all(planted.parent().unwrap()).unwrap();
        let text = format!(
            "{{\"v\":1,\"id\":{id:?},\"chain\":\"person:alice\",\"created\":\"2026-12-01T00:00:00Z\",\"token_sha256\":\"{}\"}}\n",
            sha256_hex(token.as_bytes())
        );
        fs::write(&planted, text).unwrap();
        let where_ = fs::canonicalize(&planted).unwrap();
        let credentials = fs::canonicalize(store.dir()).unwrap();
        assert!(!where_.starts_with(&credentials), "{}", where_.display());
        assert_eq!(token_id(&token), None, "{token}");
        assert!(
            authenticate(&store, &token, NOW).is_none(),
            "a token naming {id:?} authenticated from a file outside credentials/"
        );
        assert!(load(&store, id).unwrap().is_none(), "{id}");
        // The store itself joins nothing but an id to its directory.
        assert!(store.read(id).unwrap().is_none(), "{id}");
        assert!(store.write(id, "x", false).is_err(), "{id}");
        assert!(!store.remove(id).unwrap(), "{id}");
        assert!(planted.exists());
    }
}

/// Audit P1, T-6 (`load` and `list_all`): a credential store that cannot be read is an
/// error, not an empty store. Only a missing file or directory means "no credential".
#[test]
fn a_credential_store_that_cannot_be_read_is_an_error_not_empty() {
    let tmp = TempRoot::new("unreadable");
    let mut store = DirStore::new(tmp.dir());
    let org = small_org();
    let dir = store.dir().to_path_buf();

    // credentials/ is a file: listing it fails, and so does pruning.
    fs::write(&dir, "not a directory\n").unwrap();
    assert!(list_all(&store).is_err(), "list_all");
    assert!(prune(&mut store, NOW).is_err(), "prune");
    fs::remove_file(&dir).unwrap();

    // credentials/<id>.json is a directory: reading it fails, and the listing says so.
    let issued = issue(
        &mut store,
        &mut SeqRandom(22),
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap();
    fs::create_dir(dir.join("0c0c0c0c0c0c.json")).unwrap();
    assert!(load(&store, "0c0c0c0c0c0c").is_err(), "load");
    // A token that names it is refused like any other.
    let token = format!("exg_0c0c0c0c0c0c_{}", "ab".repeat(32));
    assert!(authenticate(&store, &token, NOW).is_none());
    // Files that are not `<id>.json` are no one's, whatever they hold.
    fs::write(dir.join("notes.json"), "{}").unwrap();
    fs::write(dir.join("0d0d0d0d0d0d.txt"), "{}").unwrap();
    fs::write(dir.join("0D0D0D0D0D0D.json"), "{}").unwrap();
    fs::write(dir.join(".0e0e0e0e0e0e.json.tmp"), "{}").unwrap();
    // A file that is not UTF-8 is unreadable, not absent.
    fs::write(dir.join("0f0f0f0f0f0f.json"), [0xff, 0xfe, 0x00]).unwrap();
    let listing = list_all(&store).unwrap();
    assert_eq!(listing.credentials.len(), 1);
    assert_eq!(listing.credentials[0].id, issued.credential.id);
    assert_eq!(listing.unreadable.len(), 2, "{:?}", listing.unreadable);
    assert!(listing.unreadable[0].to_string().contains("0c0c0c0c0c0c"));
    assert!(listing.unreadable[1].to_string().contains("0f0f0f0f0f0f"));
}

#[test]
fn credentials_inside_the_vault_are_refused() {
    let tmp = TempRoot::new("vault");
    let org = small_org();
    // A schema-1 root whose vault is the root itself would hold credentials/.
    let mut inside = DirStore::with_vault(tmp.dir(), tmp.dir());
    let err = issue(
        &mut inside,
        &mut SeqRandom(23),
        &org,
        chain("person:alice"),
        None,
        NOW,
    )
    .unwrap_err();
    assert_eq!(err.code(), "internal");
    assert!(err.to_string().contains("inside the vault"), "{err}");
    assert!(!inside.dir().exists());

    let mut beside = DirStore::with_vault(tmp.dir(), &tmp.dir().join("vault"));
    assert!(
        issue(
            &mut beside,
            &mut SeqRandom(23),
            &org,
            chain("person:alice"),
            None,
            NOW
        )
        .is_ok()
    );
}

#[test]
fn the_systems_random_source_fills_and_differs() {
    let mut a = [0u8; 32];
    let mut b = [0u8; 32];
    OsRandom.fill(&mut a).unwrap();
    OsRandom.fill(&mut b).unwrap();
    assert_ne!(a, b);
    assert_ne!(a, [0u8; 32]);
    OsRandom.fill(&mut []).unwrap();
    let mut large = vec![0u8; 100_000];
    OsRandom.fill(&mut large).unwrap();
    assert!(large[99_000..].iter().any(|b| *b != 0));

    // Two credentials from it never share an id or a token.
    let tmp = TempRoot::new("os-random");
    let mut store = DirStore::new(tmp.dir());
    let org = small_org();
    let one = issue(
        &mut store,
        &mut OsRandom,
        &org,
        chain("person:bob"),
        None,
        NOW,
    )
    .unwrap();
    let two = issue(
        &mut store,
        &mut OsRandom,
        &org,
        chain("person:bob"),
        None,
        NOW,
    )
    .unwrap();
    assert_ne!(one.credential.id, two.credential.id);
    assert_ne!(one.token, two.token);
    assert!(authenticate(&store, &one.token, NOW).is_some());
}
