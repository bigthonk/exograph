//! Human curation: stated writes, correction drafts, the review inbox, and
//! triage. Every write goes through `note_append`; vault reach matches MCP.

use std::time::Duration;

use exograph::access::{Caller, Chain};
use exograph::git::testkit::TestRepo;
use exograph::mcp::types::{AuthorKind, Provenance};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::line_id;
use exograph::vault::NewSource;
use exograph::vault::curation::{
    Evidence, LineRef, ReplaceLabel, ReviewKind, ReviewQuery, StatedAppend, StatedObservation,
    Triage, TriageAction, append_stated, apply_correction, collect_inbox, draft_correction,
    endorse, review_inbox, triage,
};
use serde_json::json;

const PAYMENTS: &str = "example.test/acme/payments";
const VAULT: &str = "person/alex";
const SOURCE: &str = "sources/reviews/pricing-review-2026-11-28.md";
const SOURCE_TITLE: &str = "Pricing review 2026-11-28";
const SOURCE_TEXT: &str = "---\ntitle: Pricing review 2026-11-28\ntype: meeting\n---\n# Pricing review 2026-11-28\n\nm4 Alex: every price lookup goes through the pricing client.\n";
const PRICING: &str = "projects/pricing.md";
const PRICING_TEXT: &str = "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\n## Observations\n\n- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)\n- [fact] A hand-written line with no provenance tag (unsourced - owner fiat, import) (2026-11-02)\n- [fact] A stated line with no evidence #stated (by:alex 2026-11-03) (2026-11-03)\n";
const SECRET: &str = "private/secret.md";
const SECRET_TEXT: &str = "---\ntitle: Secret\n---\n# Secret\n\n## Observations\n\n- [fact] Only Pat may read this #stated (by:pat 2026-11-01) (unsourced - owner fiat, private) (2026-11-01)\n";

const PRICE_RS: &str = "pub fn price() -> u32 { 1 }\n";

struct Fx {
    _tmp: tempfile::TempDir,
    repo: TestRepo,
    t: TestRoot,
}

fn config(repo: &TestRepo) -> String {
    format!(
        "schema = 2\norganisation = \"acme\"\n\n[fetch]\npoll_seconds = 1\n\n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\nrefs = [\"HEAD\"]\n\n\
         [people.alex]\n\n\
         [people.pat]\n\n\
         [agents.claude-code]\nowner = \"person:alex\"\n",
        repo.url()
    )
}

fn fixture() -> Fx {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    repo.write("src/price.rs", PRICE_RS);
    repo.commit("Add price");
    let t = TestRoot::with_config(tmp.path().join("root"), &config(&repo)).in_vault(VAULT);
    t.write_note(SOURCE, SOURCE_TEXT);
    t.write_note(PRICING, PRICING_TEXT);
    let pat_dir = t
        .root
        .vault_dir_of(&exograph::access::VaultId::parse("person/pat").unwrap())
        .unwrap();
    std::fs::create_dir_all(pat_dir.join("private")).unwrap();
    std::fs::write(pat_dir.join(SECRET), SECRET_TEXT).unwrap();
    Fx { _tmp: tmp, repo, t }
}

fn holder(t: &TestRoot, who: Option<&str>) -> Ctx {
    drop(wait_for_lease(&t.root));
    for _ in 0..500 {
        let caller = t.caller(who);
        let ctx = Ctx::open_as(t.root.clone(), caller, true).unwrap();
        if ctx.is_indexer() {
            return ctx;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("the lease of a test root stayed held");
}

fn holder_as(t: &TestRoot, caller: Caller) -> Ctx {
    drop(wait_for_lease(&t.root));
    for _ in 0..500 {
        let ctx = Ctx::open_as(t.root.clone(), Some(caller.clone()), true).unwrap();
        if ctx.is_indexer() {
            return ctx;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("the lease of a test root stayed held");
}

fn sync(ctx: &Ctx) {
    let report = sync_all(&ctx.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

fn checksum_of(ctx: &mut Ctx, note: &str) -> String {
    let value = call_tool(
        ctx,
        "read",
        &json!({ "note": note, "vault": VAULT, "verbosity": "detailed" }),
    )
    .unwrap();
    value["loc"]["checksum"].as_str().unwrap().to_string()
}

fn note_text(t: &TestRoot, note: &str) -> String {
    std::fs::read_to_string(t.vault().vault_dir().join(note)).unwrap()
}

fn stated(category: &str, text: &str) -> StatedObservation {
    StatedObservation {
        category: category.into(),
        text: text.into(),
        sources: vec![NewSource {
            title: SOURCE_TITLE.into(),
            at: Some("m4".into()),
        }],
        unsourced: None,
        date: None,
        effective_from: None,
        effective_to: None,
    }
}

fn unsourced_evidence() -> Evidence {
    Evidence {
        sources: Vec::new(),
        unsourced: Some("review 2026-12-21".into()),
    }
}

#[test]
fn a_human_append_is_stated_and_stamped_as_the_person() {
    let fx = fixture();
    let mut ctx = holder(&fx.t, Some("alex"));
    sync(&ctx);
    let checksum = checksum_of(&mut ctx, PRICING);
    let result = append_stated(
        &mut ctx,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum),
            title: None,
            type_: None,
            observations: vec![stated("decision", "The refund window is 30 days")],
            relations: Vec::new(),
        },
    )
    .unwrap();
    assert_eq!(result.author.kind, AuthorKind::Human);
    assert_eq!(result.author.actor, "person:alex");
    assert_eq!(result.author.chain, vec!["person:alex".to_string()]);
    let written = result.text.expect("detailed text");
    assert_eq!(written.len(), 1);
    assert!(written[0].contains("#stated"), "{}", written[0]);
    assert!(written[0].contains("(by:alex@"), "{}", written[0]);
    assert!(!written[0].contains("#inferred"), "{}", written[0]);
    let file = note_text(&fx.t, PRICING);
    assert!(file.contains(&written[0]), "{file}");
}

#[test]
fn a_human_can_create_a_note() {
    let fx = fixture();
    let mut ctx = holder(&fx.t, Some("alex"));
    sync(&ctx);
    let result = append_stated(
        &mut ctx,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: "projects/refunds.md".into(),
            expected_checksum: None,
            title: Some("Refunds".into()),
            type_: Some("project".into()),
            observations: vec![stated("fact", "Refunds close after 30 days")],
            relations: Vec::new(),
        },
    )
    .unwrap();
    assert_eq!(result.author.kind, AuthorKind::Human);
    let file = note_text(&fx.t, "projects/refunds.md");
    assert!(file.contains("title: Refunds"), "{file}");
    assert!(file.contains("#stated"), "{file}");
}

#[test]
fn append_stated_refuses_a_review_category() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    for category in ["endorsed", "supersedes", "superseded"] {
        let err = append_stated(
            &mut alex,
            &StatedAppend {
                vault: Some(VAULT.into()),
                note: PRICING.into(),
                expected_checksum: Some(checksum.clone()),
                title: None,
                type_: None,
                observations: vec![stated(category, "Looks right [[Pricing#^aaaaaaaaaaaa]]")],
                relations: Vec::new(),
            },
        )
        .unwrap_err();
        assert_eq!(err.code(), "invalid_argument", "{category}");
    }
}

#[test]
fn an_agent_cannot_write_through_curation_but_mcp_still_can() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let checksum = checksum_of(&mut agent, PRICING);
    let refused = append_stated(
        &mut agent,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum.clone()),
            title: None,
            type_: None,
            observations: vec![stated("fact", "Agents do not write as the UI")],
            relations: Vec::new(),
        },
    )
    .unwrap_err();
    assert_eq!(refused.code(), "refused");

    let mcp = call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "fact",
                "text": "The agent still writes through MCP",
                "provenance": "inferred",
                "sources": [{ "title": SOURCE_TITLE, "at": "m4" }]
            }],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    assert_eq!(mcp["author"]["kind"], "ai");
    assert!(
        mcp["text"][0].as_str().unwrap().contains("#inferred"),
        "{mcp}"
    );
}

#[test]
fn curation_and_mcp_refuse_the_same_unwritable_vault() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let curation = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some("person/pat".into()),
            note: SECRET.into(),
            expected_checksum: None,
            title: Some("Secret".into()),
            type_: None,
            observations: vec![stated("fact", "Alex cannot write Pat's vault")],
            relations: Vec::new(),
        },
    )
    .unwrap_err();
    let mcp = call_tool(
        &mut alex,
        "note_append",
        &json!({
            "vault": "person/pat",
            "note": SECRET,
            "title": "Secret",
            "observations": [{
                "category": "fact",
                "text": "Alex cannot write Pat's vault",
                "provenance": "stated",
                "sources": [{ "title": SOURCE_TITLE }]
            }]
        }),
    )
    .unwrap_err();
    assert_eq!(curation.code(), mcp.code());
    assert_eq!(curation.code(), "refused");
}

#[test]
fn a_correction_draft_appends_a_supersedes_line_and_leaves_the_original() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let checksum = checksum_of(&mut agent, PRICING);
    let written = call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "decision",
                "text": "The window is 14 days",
                "provenance": "inferred",
                "sources": [{ "title": SOURCE_TITLE, "at": "m4" }]
            }],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    drop(agent);

    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let line = LineRef {
        vault: VAULT.into(),
        note: PRICING.into(),
        line_id: written["written"][0]["line_id"].as_str().unwrap().into(),
    };
    let draft = draft_correction(&mut alex, &line).unwrap();
    assert_eq!(draft.label, ReplaceLabel::Supersede);
    assert_eq!(draft.category, "supersedes");
    assert!(
        draft
            .text
            .contains(&format!("[[Pricing#^{}]]", line.line_id))
    );
    assert!(!draft.text.contains("#inferred"));
    assert!(!draft.text.contains("(by:"));
    assert!(!draft.offered_sources.is_empty());

    let before = note_text(&fx.t, PRICING);
    let result = apply_correction(
        &mut alex,
        &exograph::vault::curation::Correction {
            line: line.clone(),
            text: draft.text.clone(),
            evidence: Evidence {
                sources: draft.offered_sources.clone(),
                unsourced: None,
            },
            expected_checksum: draft.expected_checksum.clone(),
            date: None,
            effective_from: None,
            effective_to: None,
        },
    )
    .unwrap();
    assert_eq!(result.author.kind, AuthorKind::Human);
    let after = note_text(&fx.t, PRICING);
    assert!(after.starts_with(&before) || after.contains(written["text"][0].as_str().unwrap()));
    assert!(after.contains("[supersedes]"), "{after}");
    assert!(after.contains("#stated"), "{after}");
    assert!(
        after.contains(written["text"][0].as_str().unwrap()),
        "the original line stays: {after}"
    );
}

#[test]
fn review_inbox_lists_defects_and_unreviewed_inferences_and_hides_unread_vaults() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let checksum = checksum_of(&mut agent, PRICING);
    call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "fact",
                "text": "Retries are capped at three",
                "provenance": "hunch",
                "unsourced": "standup"
            }]
        }),
    )
    .unwrap();
    drop(agent);

    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let inbox = review_inbox(&mut alex, &ReviewQuery::default()).unwrap();
    assert!(
        inbox
            .items
            .iter()
            .any(|item| item.kind == ReviewKind::Defect && item.reason.contains("no provenance")),
        "{:?}",
        inbox.items
    );
    assert!(
        inbox
            .items
            .iter()
            .any(|item| item.kind == ReviewKind::Defect && item.reason.contains("no evidence")),
        "{:?}",
        inbox.items
    );
    assert!(
        inbox
            .items
            .iter()
            .any(|item| item.kind == ReviewKind::Inference
                && item.provenance == Some(Provenance::Hunch)),
        "{:?}",
        inbox.items
    );
    assert!(
        inbox.items.iter().all(|item| item.vault != "person/pat"),
        "Pat's vault is outside Alex's reach: {:?}",
        inbox.items
    );
    let queue = collect_inbox(&alex).unwrap();
    let whole = review_inbox(
        &mut alex,
        &ReviewQuery {
            limit: Some(200),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert_eq!(queue, whole.items);
    assert_eq!(whole.total, queue.len());
    drop(alex);

    let mut pat = holder_as(&fx.t, Caller::local(Chain::parse("person:pat").unwrap()));
    let pat_inbox = review_inbox(&mut pat, &ReviewQuery::default()).unwrap();
    assert!(
        pat_inbox.items.iter().all(|item| item.vault != VAULT),
        "Alex's vault is outside Pat's reach: {:?}",
        pat_inbox.items
    );
}

#[test]
fn triage_accept_and_correct_clear_inbox_items_with_human_provenance() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let checksum = checksum_of(&mut agent, PRICING);
    let written = call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "fact",
                "text": "The cache is warm",
                "provenance": "inferred",
                "sources": [{ "title": SOURCE_TITLE }]
            }],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    drop(agent);

    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let line_id = written["written"][0]["line_id"]
        .as_str()
        .unwrap()
        .to_string();
    let before = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Inference),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(before.items.iter().any(|item| item.line_id == line_id));

    let checksum = checksum_of(&mut alex, PRICING);
    let accepted = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id.clone(),
            },
            action: TriageAction::Accept,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: checksum,
        },
    )
    .unwrap();
    assert_eq!(accepted.author.kind, AuthorKind::Human);
    assert!(accepted.text.unwrap()[0].contains("#stated"));

    let after = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Inference),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(
        after.items.iter().all(|item| item.line_id != line_id),
        "{:?}",
        after.items
    );
}

#[test]
fn a_drifted_anchor_enters_the_inbox_and_leaves_when_dismissed_with_a_current_anchor() {
    let mut fx = fixture();
    let first = fx.repo.head();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let anchor = format!("code://{PAYMENTS}/src/price.rs@{first}");
    let written = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum),
            title: None,
            type_: None,
            observations: vec![StatedObservation {
                category: "fact".into(),
                text: format!("Price lives in {anchor}"),
                sources: Vec::new(),
                unsourced: None,
                date: None,
                effective_from: None,
                effective_to: None,
            }],
            relations: Vec::new(),
        },
    )
    .unwrap();
    let line_id = written.written[0].line_id.clone();
    drop(alex);

    fx.repo
        .write("src/price.rs", "pub fn price() -> u32 { 2 }\n");
    fx.repo.commit("Raise the price");
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let inbox = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Drift),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(
        inbox.items.iter().any(|item| item.line_id == line_id),
        "{:?}",
        inbox.items
    );

    let checksum = checksum_of(&mut alex, PRICING);
    let refused = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id.clone(),
            },
            action: TriageAction::Dismiss,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: checksum.clone(),
        },
    )
    .unwrap_err();
    assert_eq!(refused.code(), "invalid_argument");
    let accepted = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id.clone(),
            },
            action: TriageAction::Accept,
            text: Some(format!("Accepted [[Pricing#^{line_id}]]")),
            evidence: unsourced_evidence(),
            expected_checksum: checksum.clone(),
        },
    )
    .unwrap_err();
    assert_eq!(accepted.code(), "invalid_argument");

    let head = fx.repo.head();
    let dismissed = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id.clone(),
            },
            action: TriageAction::Dismiss,
            text: Some(format!(
                "[[Pricing#^{line_id}]] code://{PAYMENTS}/src/price.rs@{head}"
            )),
            evidence: unsourced_evidence(),
            expected_checksum: checksum,
        },
    )
    .unwrap();
    assert_eq!(dismissed.author.kind, AuthorKind::Human);
    let written_dismiss = dismissed.text.unwrap();
    assert!(
        written_dismiss[0].contains("#stated"),
        "{written_dismiss:?}"
    );
    assert!(
        written_dismiss[0].contains("Dismissed"),
        "dismiss must record the action in the text: {written_dismiss:?}"
    );
    let after = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Drift),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(
        after.items.iter().all(|item| item.line_id != line_id),
        "{:?}",
        after.items
    );
    assert!(
        after.total < inbox.total,
        "dismiss must not replace one drift item with another: before {} after {:?}",
        inbox.total,
        after.items
    );
    assert!(
        after.items.iter().all(|item| !item.text.contains(&anchor)),
        "the endorsement must not copy the stale anchor: {:?}",
        after.items
    );
    let file = note_text(&fx.t, PRICING);
    assert!(
        file.contains(written.text.as_ref().unwrap()[0].as_str()),
        "dismiss leaves the original line: {file}"
    );
    assert!(file.contains("[endorsed]"), "{file}");
}

#[test]
fn an_agent_cannot_triage() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let err = triage(
        &mut agent,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: "aaaaaaaaaaaa".into(),
            },
            action: TriageAction::Dismiss,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: "0".repeat(64),
        },
    )
    .unwrap_err();
    assert_eq!(err.code(), "refused");
}

#[test]
fn endorse_requires_the_pointer_and_human_provenance() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let raw = "- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)";
    let id = line_id(raw);
    let checksum = checksum_of(&mut alex, PRICING);
    let err = endorse(
        &mut alex,
        &LineRef {
            vault: VAULT.into(),
            note: PRICING.into(),
            line_id: id.clone(),
        },
        "Looks right",
        &unsourced_evidence(),
        &checksum,
    )
    .unwrap_err();
    assert_eq!(err.code(), "invalid_line");

    let ok = endorse(
        &mut alex,
        &LineRef {
            vault: VAULT.into(),
            note: PRICING.into(),
            line_id: id.clone(),
        },
        &format!("Still current [[Pricing#^{id}]]"),
        &unsourced_evidence(),
        &checksum,
    )
    .unwrap();
    assert_eq!(ok.author.kind, AuthorKind::Human);
}

#[test]
fn endorse_of_a_drifted_line_requires_a_current_anchor() {
    let mut fx = fixture();
    let first = fx.repo.head();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let anchor = format!("code://{PAYMENTS}/src/price.rs@{first}");
    let written = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum),
            title: None,
            type_: None,
            observations: vec![StatedObservation {
                category: "fact".into(),
                text: format!("Price lives in {anchor}"),
                sources: Vec::new(),
                unsourced: None,
                date: None,
                effective_from: None,
                effective_to: None,
            }],
            relations: Vec::new(),
        },
    )
    .unwrap();
    let line_id = written.written[0].line_id.clone();
    drop(alex);

    fx.repo
        .write("src/price.rs", "pub fn price() -> u32 { 2 }\n");
    fx.repo.commit("Raise the price");
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let line = LineRef {
        vault: VAULT.into(),
        note: PRICING.into(),
        line_id: line_id.clone(),
    };
    let refused = endorse(
        &mut alex,
        &line,
        &format!("Still current [[Pricing#^{line_id}]]"),
        &unsourced_evidence(),
        &checksum,
    )
    .unwrap_err();
    assert_eq!(refused.code(), "invalid_argument");

    let head = fx.repo.head();
    let ok = endorse(
        &mut alex,
        &line,
        &format!("Still current [[Pricing#^{line_id}]] code://{PAYMENTS}/src/price.rs@{head}"),
        &unsourced_evidence(),
        &checksum,
    )
    .unwrap();
    assert_eq!(ok.author.kind, AuthorKind::Human);
}

#[test]
fn inbox_answers_are_the_same_after_the_index_is_rebuilt() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let first = review_inbox(&mut alex, &ReviewQuery::default()).unwrap();
    drop(alex);
    std::fs::remove_dir_all(fx.t.root.dir().join("index")).unwrap();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let second = review_inbox(&mut alex, &ReviewQuery::default()).unwrap();
    assert_eq!(first.total, second.total);
    assert_eq!(
        first
            .items
            .iter()
            .map(|i| (&i.kind, &i.line_id, &i.reason))
            .collect::<Vec<_>>(),
        second
            .items
            .iter()
            .map(|i| (&i.kind, &i.line_id, &i.reason))
            .collect::<Vec<_>>()
    );
}

#[test]
fn a_write_without_evidence_is_refused_the_same_way_as_mcp() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let curation = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum.clone()),
            title: None,
            type_: None,
            observations: vec![StatedObservation {
                category: "fact".into(),
                text: "A line with no evidence".into(),
                sources: Vec::new(),
                unsourced: None,
                date: None,
                effective_from: None,
                effective_to: None,
            }],
            relations: Vec::new(),
        },
    )
    .unwrap_err();
    let mcp = call_tool(
        &mut alex,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "fact",
                "text": "A line with no evidence",
                "provenance": "stated"
            }]
        }),
    )
    .unwrap_err();
    assert_eq!(curation.code(), mcp.code());
    assert_eq!(curation.code(), "invalid_line");
}

#[test]
fn drafting_a_line_in_an_unread_vault_is_not_found_as_mcp_read_is() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let secret_line = SECRET_TEXT
        .lines()
        .find(|line| line.starts_with("- [fact]"))
        .unwrap();
    let line = LineRef {
        vault: "person/pat".into(),
        note: SECRET.into(),
        line_id: line_id(secret_line),
    };
    let curation = draft_correction(&mut alex, &line).unwrap_err();
    let mcp = call_tool(
        &mut alex,
        "read",
        &json!({ "note": SECRET, "vault": "person/pat" }),
    )
    .unwrap_err();
    assert_eq!(curation.code(), mcp.code());
    assert_eq!(curation.code(), "not_found");
}

#[test]
fn a_stated_line_drafts_as_correct_and_a_correction_needs_the_pointer() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let raw = "- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)";
    let id = line_id(raw);
    let line = LineRef {
        vault: VAULT.into(),
        note: PRICING.into(),
        line_id: id.clone(),
    };
    let draft = draft_correction(&mut alex, &line).unwrap();
    assert_eq!(draft.label, ReplaceLabel::Correct);
    assert!(draft.text.contains(&format!("[[Pricing#^{id}]]")));

    let err = apply_correction(
        &mut alex,
        &exograph::vault::curation::Correction {
            line,
            text: "Pricing stays with payments".into(),
            evidence: unsourced_evidence(),
            expected_checksum: draft.expected_checksum,
            date: None,
            effective_from: None,
            effective_to: None,
        },
    )
    .unwrap_err();
    assert_eq!(err.code(), "invalid_line");
}

#[test]
fn triage_correct_clears_an_inference_with_human_provenance() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let checksum = checksum_of(&mut agent, PRICING);
    let written = call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "fact",
                "text": "The cache is cold",
                "provenance": "inferred",
                "sources": [{ "title": SOURCE_TITLE }]
            }],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    drop(agent);

    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let line_id = written["written"][0]["line_id"]
        .as_str()
        .unwrap()
        .to_string();
    let checksum = checksum_of(&mut alex, PRICING);
    let corrected = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id.clone(),
            },
            action: TriageAction::Correct,
            text: None,
            evidence: Evidence {
                sources: vec![NewSource {
                    title: SOURCE_TITLE.into(),
                    at: None,
                }],
                unsourced: None,
            },
            expected_checksum: checksum,
        },
    )
    .unwrap();
    assert_eq!(corrected.author.kind, AuthorKind::Human);
    let text = corrected.text.unwrap();
    assert!(text[0].contains("[supersedes]"), "{}", text[0]);
    assert!(text[0].contains("#stated"), "{}", text[0]);

    let after = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Inference),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(
        after.items.iter().all(|item| item.line_id != line_id),
        "{:?}",
        after.items
    );
}

#[test]
fn review_inbox_pages_with_a_cursor() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let first = review_inbox(
        &mut alex,
        &ReviewQuery {
            limit: Some(1),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert_eq!(first.items.len(), 1);
    assert!(first.total >= 2, "{first:?}");
    assert!(first.more);
    let cursor = first.cursor.clone().expect("next page");
    let second = review_inbox(
        &mut alex,
        &ReviewQuery {
            cursor: Some(cursor),
            limit: Some(1),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert_eq!(second.items.len(), 1);
    assert_ne!(first.items[0].line_id, second.items[0].line_id);
    assert_eq!(first.total, second.total);
}

#[test]
fn a_correction_does_not_supersede_another_line_the_draft_mentions() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let other = "- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)";
    let other_id = line_id(other);
    let checksum = checksum_of(&mut alex, PRICING);
    let written = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum),
            title: None,
            type_: None,
            observations: vec![stated(
                "fact",
                &format!("See [[Pricing#^{other_id}]] for the owner"),
            )],
            relations: Vec::new(),
        },
    )
    .unwrap();
    let line = LineRef {
        vault: VAULT.into(),
        note: PRICING.into(),
        line_id: written.written[0].line_id.clone(),
    };
    let draft = draft_correction(&mut alex, &line).unwrap();
    assert!(
        !draft.text.contains(&format!("#^{other_id}")),
        "the draft must not keep a line pointer that a supersedes line would follow: {}",
        draft.text
    );
    apply_correction(
        &mut alex,
        &exograph::vault::curation::Correction {
            line,
            text: draft.text,
            evidence: Evidence {
                sources: draft.offered_sources,
                unsourced: draft.offered_unsourced,
            },
            expected_checksum: draft.expected_checksum,
            date: None,
            effective_from: None,
            effective_to: None,
        },
    )
    .unwrap();
    let read = call_tool(
        &mut alex,
        "read",
        &json!({ "note": PRICING, "vault": VAULT, "verbosity": "detailed" }),
    )
    .unwrap();
    let superseded = read["superseded"].as_array().cloned().unwrap_or_default();
    assert!(
        superseded
            .iter()
            .all(|row| row["line_id"].as_str() != Some(other_id.as_str())),
        "the other line stays current: {read}"
    );
}

#[test]
fn a_person_reads_an_agent_vault_and_cannot_write_it() {
    let fx = fixture();
    let mut agent = holder_as(
        &fx.t,
        Caller::local(Chain::parse("agent:claude-code").unwrap()),
    );
    sync(&agent);
    let written = call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": "agent/claude-code",
            "note": "notes/cache.md",
            "title": "Cache",
            "observations": [{
                "category": "fact",
                "text": "The cache is warm",
                "provenance": "inferred",
                "unsourced": "agent vault"
            }],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    drop(agent);

    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let line = LineRef {
        vault: "agent/claude-code".into(),
        note: "notes/cache.md".into(),
        line_id: written["written"][0]["line_id"].as_str().unwrap().into(),
    };
    let inbox = review_inbox(&mut alex, &ReviewQuery::default()).unwrap();
    let item = inbox
        .items
        .iter()
        .find(|item| item.line_id == line.line_id)
        .expect("the agent write is in the inbox");
    assert!(!item.writable);
    draft_correction(&mut alex, &line).unwrap();

    let curation = triage(
        &mut alex,
        &Triage {
            line: line.clone(),
            action: TriageAction::Accept,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: written["checksum"].as_str().unwrap().to_string(),
        },
    )
    .unwrap_err();
    let mcp = call_tool(
        &mut alex,
        "note_append",
        &json!({
            "vault": "agent/claude-code",
            "note": "notes/cache.md",
            "expected_checksum": written["checksum"],
            "observations": [{
                "category": "endorsed",
                "text": format!("Accepted [[Cache#^{}]]", line.line_id),
                "provenance": "stated",
                "unsourced": "review"
            }]
        }),
    )
    .unwrap_err();
    assert_eq!(curation.code(), mcp.code());
    assert_eq!(curation.code(), "refused");
}

#[test]
fn a_review_pointer_by_file_stem_clears_the_inbox() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let raw = "- [fact] A hand-written line with no provenance tag (unsourced - owner fiat, import) (2026-11-02)";
    let id = line_id(raw);
    let checksum = checksum_of(&mut alex, PRICING);
    call_tool(
        &mut alex,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "endorsed",
                "text": format!("Kept [[pricing#^{id}]]"),
                "provenance": "stated",
                "unsourced": "review"
            }]
        }),
    )
    .unwrap();
    let inbox = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Defect),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(
        inbox.items.iter().all(|item| item.line_id != id),
        "a stem pointer clears the defect the way the index resolves it: {:?}",
        inbox.items
    );
}

#[test]
fn triage_of_an_unread_vault_is_not_found_as_mcp_read_is() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let secret_line = SECRET_TEXT
        .lines()
        .find(|line| line.starts_with("- [fact]"))
        .unwrap();
    let curation = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: "person/pat".into(),
                note: SECRET.into(),
                line_id: line_id(secret_line),
            },
            action: TriageAction::Dismiss,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: "0".repeat(64),
        },
    )
    .unwrap_err();
    let mcp = call_tool(
        &mut alex,
        "read",
        &json!({ "note": SECRET, "vault": "person/pat" }),
    )
    .unwrap_err();
    assert_eq!(curation.code(), mcp.code());
    assert_eq!(curation.code(), "not_found");
}

#[test]
fn triage_refuses_a_line_that_is_not_in_the_inbox() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let raw = "- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)";
    let checksum = checksum_of(&mut alex, PRICING);
    let err = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id(raw),
            },
            action: TriageAction::Accept,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: checksum,
        },
    )
    .unwrap_err();
    assert_eq!(err.code(), "invalid_argument");
}

#[test]
fn triage_accepts_a_line_named_by_its_note_title() {
    let fx = fixture();
    let mut agent = holder(&fx.t, Some("claude-code"));
    sync(&agent);
    let checksum = checksum_of(&mut agent, PRICING);
    let written = call_tool(
        &mut agent,
        "note_append",
        &json!({
            "vault": VAULT,
            "note": PRICING,
            "expected_checksum": checksum,
            "observations": [{
                "category": "fact",
                "text": "Retries are capped at three",
                "provenance": "hunch",
                "unsourced": "standup"
            }]
        }),
    )
    .unwrap();
    drop(agent);

    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let accepted = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: "Pricing".into(),
                line_id: written["written"][0]["line_id"].as_str().unwrap().into(),
            },
            action: TriageAction::Accept,
            text: None,
            evidence: unsourced_evidence(),
            expected_checksum: checksum,
        },
    )
    .unwrap();
    assert_eq!(accepted.author.kind, AuthorKind::Human);
}

#[test]
fn a_correction_with_a_stale_checksum_is_refused() {
    let fx = fixture();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let raw = "- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)";
    let line = LineRef {
        vault: VAULT.into(),
        note: PRICING.into(),
        line_id: line_id(raw),
    };
    let draft = draft_correction(&mut alex, &line).unwrap();
    append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(draft.expected_checksum.clone()),
            title: None,
            type_: None,
            observations: vec![stated("fact", "The note changed after the draft")],
            relations: Vec::new(),
        },
    )
    .unwrap();
    let err = apply_correction(
        &mut alex,
        &exograph::vault::curation::Correction {
            line,
            text: draft.text,
            evidence: unsourced_evidence(),
            expected_checksum: draft.expected_checksum,
            date: None,
            effective_from: None,
            effective_to: None,
        },
    )
    .unwrap_err();
    assert_eq!(err.code(), "stale_checksum");
}

#[test]
fn a_supersedes_line_clears_a_drift_item_and_a_stale_draft_anchor_is_drift_again() {
    let mut fx = fixture();
    let first = fx.repo.head();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let anchor = format!("code://{PAYMENTS}/src/price.rs@{first}");
    let written = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum),
            title: None,
            type_: None,
            observations: vec![StatedObservation {
                category: "fact".into(),
                text: format!("Price lives in {anchor}"),
                sources: Vec::new(),
                unsourced: None,
                date: None,
                effective_from: None,
                effective_to: None,
            }],
            relations: Vec::new(),
        },
    )
    .unwrap();
    let line_id = written.written[0].line_id.clone();
    drop(alex);

    fx.repo
        .write("src/price.rs", "pub fn price() -> u32 { 2 }\n");
    fx.repo.commit("Raise the price");
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let line = LineRef {
        vault: VAULT.into(),
        note: PRICING.into(),
        line_id: line_id.clone(),
    };
    let draft = draft_correction(&mut alex, &line).unwrap();
    assert!(
        draft.text.contains(&anchor),
        "the draft keeps the original anchor: {}",
        draft.text
    );
    let corrected = apply_correction(
        &mut alex,
        &exograph::vault::curation::Correction {
            line,
            text: draft.text,
            evidence: unsourced_evidence(),
            expected_checksum: draft.expected_checksum,
            date: None,
            effective_from: None,
            effective_to: None,
        },
    )
    .unwrap();
    let new_id = corrected.written[0].line_id.clone();
    let inbox = review_inbox(
        &mut alex,
        &ReviewQuery {
            kind: Some(ReviewKind::Drift),
            ..ReviewQuery::default()
        },
    )
    .unwrap();
    assert!(
        inbox.items.iter().all(|item| item.line_id != line_id),
        "a supersedes line clears the original drift item: {:?}",
        inbox.items
    );
    assert!(
        inbox.items.iter().any(|item| item.line_id == new_id),
        "the replacement still carries the stale anchor: {:?}",
        inbox.items
    );
}

#[test]
fn dismiss_of_a_gone_anchor_is_refused() {
    let mut fx = fixture();
    let first = fx.repo.head();
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let checksum = checksum_of(&mut alex, PRICING);
    let anchor = format!("code://{PAYMENTS}/src/price.rs@{first}");
    let written = append_stated(
        &mut alex,
        &StatedAppend {
            vault: Some(VAULT.into()),
            note: PRICING.into(),
            expected_checksum: Some(checksum),
            title: None,
            type_: None,
            observations: vec![StatedObservation {
                category: "fact".into(),
                text: format!("Price lives in {anchor}"),
                sources: Vec::new(),
                unsourced: None,
                date: None,
                effective_from: None,
                effective_to: None,
            }],
            relations: Vec::new(),
        },
    )
    .unwrap();
    let line_id = written.written[0].line_id.clone();
    drop(alex);

    fx.repo.remove("src/price.rs");
    fx.repo.commit("Remove price");
    let mut alex = holder(&fx.t, Some("alex"));
    sync(&alex);
    let head = fx.repo.head();
    let checksum = checksum_of(&mut alex, PRICING);
    let err = triage(
        &mut alex,
        &Triage {
            line: LineRef {
                vault: VAULT.into(),
                note: PRICING.into(),
                line_id: line_id.clone(),
            },
            action: TriageAction::Dismiss,
            text: Some(format!(
                "Dismissed [[Pricing#^{line_id}]] code://{PAYMENTS}/src/price.rs@{head}"
            )),
            evidence: unsourced_evidence(),
            expected_checksum: checksum,
        },
    )
    .unwrap_err();
    assert_eq!(err.code(), "invalid_argument");
}
