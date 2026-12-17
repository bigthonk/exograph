//! Residuals of the security review's A2 and FS-4, found when the first fixes were
//! verified.
//!
//! A2: a vault directory left on disk by a departed identity must not open for a new
//! identity whose name differs only in case. The proof of concept succeeded before the
//! fix on a file system that ignores case (macOS and Windows by default); on one that
//! does not, the directories are distinct and the test checks that nothing crosses
//! either.
//!
//! FS-4: precomposed and hooked look-alikes of `sources` were written before the fix.

use exograph::access::{Caller, Chain, VaultId};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot};
use serde_json::json;

/// `bob` has left the config; `bOb`, team `pLatform` and agent `jUno` are new.
const ORG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.bOb]\nteams = [\"pLatform\"]\n\n[agents.jUno]\nowner = \"person:bOb\"\n";

fn session(t: &TestRoot, chain: &str) -> Ctx {
    let chain = Chain::parse(chain).unwrap();
    Ctx::open_as(t.root.clone(), Some(Caller::local(chain)), false).unwrap()
}

/// True when the file system under `dir` finds `NAME` at `name`.
fn folds_case(dir: &std::path::Path) -> bool {
    let probe = dir.join("case-probe");
    std::fs::write(&probe, "").unwrap();
    let folds = dir.join("CASE-PROBE").exists();
    std::fs::remove_file(probe).unwrap();
    folds
}

#[test]
fn a_departed_identitys_vault_does_not_open_for_a_case_twin() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let vaults = t.root.vaults_dir();
    let mut secrets = Vec::new();
    for (old, note) in [
        ("person/bob", "b.md"),
        ("team/platform", "t.md"),
        ("agent/juno", "j.md"),
    ] {
        let file = vaults.join(old).join(note);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, format!("# B\n\n- [fact] {old} secret xyzsecret\n")).unwrap();
        secrets.push((file.clone(), std::fs::read(&file).unwrap()));
    }
    let folds = folds_case(&vaults);

    // The store refuses the directory, with the spelling it found.
    for twin in ["person/bOb", "team/pLatform", "agent/jUno"] {
        let id = VaultId::parse(twin).unwrap();
        let checked = t.root.checked_vault_dir(&id);
        if folds {
            let err = checked.unwrap_err();
            assert_eq!(err.code(), "refused", "{twin}");
            assert!(err.to_string().contains("on disk as"), "{twin}: {err}");
            assert_eq!(t.root.vault_dir_of(&id), None, "{twin}");
            assert!(t.root.for_vault(&id).is_none(), "{twin}");
        } else {
            assert_eq!(checked.unwrap(), Some(vaults.join(twin)));
        }
    }

    // The tools take only lower-case vault ids, so a session reaches the twin vaults
    // as its defaults: reads look in every vault in reach (team/pLatform among them),
    // a write without `vault` goes to the chain's own.
    for chain in ["person:bOb", "agent:jUno"] {
        let mut ctx = session(&t, chain);
        for note in ["b.md", "t.md", "j.md"] {
            let read = call_tool(&mut ctx, "read", &json!({"note": note}));
            if let Ok(answer) = &read {
                assert!(
                    !answer.to_string().contains("xyzsecret"),
                    "{chain}: {answer}"
                );
            }
        }
        let wrote = call_tool(
            &mut ctx,
            "note_append",
            &json!({"note": "n.md", "title": "N",
                    "observations": [{"category": "fact", "text": "hello",
                                      "provenance": "stated", "unsourced": "agent"}]}),
        );
        if folds {
            let err = wrote.unwrap_err();
            assert_eq!(err.code(), "refused", "{chain}: {err}");
            assert!(err.to_string().contains("on disk as"), "{chain}: {err}");
        } else {
            wrote.unwrap();
        }
    }
    for (file, before) in secrets {
        assert_eq!(std::fs::read(&file).unwrap(), before);
        assert!(!file.with_file_name("n.md").exists(), "{}", file.display());
    }
}

/// One person and an agent of that person's.
const ONE: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";

#[test]
fn precomposed_and_hooked_look_alikes_of_sources_are_refused() {
    let tmp = tempfile::tempdir().unwrap();
    // The vault a write by the agent, acting for alex, goes to when it names none.
    let t = TestRoot::with_config(tmp.path().join("root"), ONE).in_vault("person/alex");
    t.write_note("sources/real.md", "# Real\n");
    drop(testkit::wait_for_lease(&t.root));
    let mut ctx = testkit::open(t.root.clone(), Some("claude-code".to_string()), true).unwrap();
    let create = |ctx: &mut Ctx, note: &str| {
        call_tool(
            ctx,
            "note_append",
            &json!({"note": note, "title": format!("T {note}"),
                    "observations": [{"category": "fact", "text": "hello",
                                      "provenance": "stated", "unsourced": "agent"}]}),
        )
    };
    for refused in [
        "\u{1E61}ources/a.md", // ṡ, precomposed
        "\u{015D}ources/a.md", // ŝ
        "s\u{00F3}urces/a.md", // ó
        "\u{0282}ources/a.md", // ʂ
        "\u{A7A9}ources/a.md", // ꞩ
        "\u{A645}ources/a.md", // ꙅ
        "s\u{00F8}urces/a.md", // ø
        "sou\u{024D}ces/a.md", // ɍ
        "sour\u{023C}es/a.md", // ȼ
        "sourc\u{0247}s/a.md", // ɇ
        "so\u{0289}rces/a.md", // ʉ
        "a/\u{FE52}git/b.md",  // small full stop
    ] {
        let r = create(&mut ctx, refused);
        assert_eq!(r.unwrap_err().code(), "refused", "{refused:?}");
    }
    for ok in ["\u{00F8}l/a.md", "na\u{00EF}ve/a.md", "\u{015D}ource/a.md"] {
        create(&mut ctx, ok).unwrap_or_else(|e| panic!("{ok}: {e:?}"));
    }
}
