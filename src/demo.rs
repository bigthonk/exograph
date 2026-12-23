//! A scripted handoff using the same tools as `exograph call`. Only the
//! immutable source is seeded directly, as in a real vault.

use std::path::Path;
use std::process::ExitCode;

use exograph::access::caller_from_flags;
use exograph::error::{Error, Result};
use exograph::mcp::types::{AuthorKind, AuthorOrigin, Loc, PointerType, Provenance, ReadResult};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::Root;
use exograph::store::init::{NewRoot, write_config};
use exograph::util::{create_private_dir, random_hex};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use super::{Failure, print_json, print_out};

const FIXTURE: &str = include_str!("../demo/memory/replay-v1.json");

#[derive(Debug, Default, PartialEq)]
pub(super) struct Options {
    pub same_client: bool,
    pub without_correction: bool,
    pub json: bool,
}

// Deliberately omit the fixture's expected answers. Only the tests use them.
#[derive(Deserialize, Serialize)]
struct Replay {
    version: u32,
    client_label: String,
    owner: String,
    writer: String,
    reader: String,
    question: String,
    #[serde(flatten)]
    launch: Launch,
}

#[derive(Deserialize, Serialize)]
struct Launch {
    vault: String,
    note: String,
    title: String,
    source: Source,
    events: Vec<Event>,
}

#[derive(Deserialize, Serialize)]
struct Source {
    note: String,
    title: String,
    text: String,
}

#[derive(Deserialize, Serialize)]
struct Event {
    id: String,
    actor: String,
    kind: AuthorKind,
    category: String,
    provenance: Provenance,
    text: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    supersedes: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    unsourced: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    sources: Vec<Value>,
}

fn session(dir: &Path, actor: &str, owner: &str) -> Result<Ctx> {
    let root = Root::open(dir)?;
    let owner = actor.starts_with("agent:").then_some(owner);
    let caller = caller_from_flags(&root.config, actor, owner)?;
    Ctx::open_as(root, Some(caller), true)
}

fn record(dir: &Path, replay: &Replay, without_correction: bool) -> Result<()> {
    let config = NewRoot {
        organisation: "demo".into(),
        person: "alice".into(),
        agents: vec!["scout".into(), "relay".into()],
        repos: vec![],
    };
    write_config(dir, &config.config_text()?)?;
    let launch = &replay.launch;
    let mut ids = std::collections::HashMap::new();
    for event in &launch.events {
        if without_correction && event.supersedes.is_some() {
            continue;
        }
        let mut ctx = session(dir, &event.actor, &replay.owner)?;
        let mut args = json!({"vault": launch.vault, "note": launch.note});
        if ids.is_empty() {
            args["title"] = json!(launch.title);
        } else {
            // The writer sees the note in this session before appending to it.
            let read = call_tool(&mut ctx, "read", &args)?;
            args["expected_checksum"] = read["loc"]["checksum"].clone();
        }
        let mut text = event.text.clone();
        if let Some(target) = &event.supersedes {
            let id = ids
                .get(target)
                .ok_or_else(|| Error::internal("missing demo target"))?;
            text.push_str(&format!(" [[{}#^{id}]]", launch.title));
        }
        let mut obs =
            json!({"text": text, "category": event.category, "provenance": event.provenance});
        if let Some(place) = &event.unsourced {
            obs["unsourced"] = json!(place);
        } else {
            call_tool(
                &mut ctx,
                "read",
                &json!({"vault": launch.vault, "note": launch.source.note}),
            )?;
            obs["sources"] = json!(event.sources);
        }
        args["observations"] = json!([obs]);
        let out = call_tool(&mut ctx, "note_append", &args)?;
        let id = out["written"][0]["line_id"]
            .as_str()
            .ok_or_else(|| Error::internal("missing demo line id"))?;
        if ids.is_empty() {
            // The first append has created the private vault and initialized Git.
            let vault = ctx
                .root
                .vault_dir_named(&launch.vault)
                .ok_or_else(incomplete)?;
            std::fs::create_dir_all(vault.join("sources"))
                .and_then(|()| std::fs::write(vault.join(&launch.source.note), &launch.source.text))
                .map_err(|e| Error::io("seed demo checklist", e))?;
        }
        ids.insert(event.id.clone(), id.to_owned());
    }
    Ok(())
}

fn incomplete() -> Error {
    Error::internal("incomplete launch note in demo")
}

/// The reader has only the root and its identity. Search for the topic, then
/// read the whole note so even a low-ranked original decision is accounted for.
fn recall(dir: &Path, reader: &str, owner: &str) -> Result<(Launch, Vec<String>)> {
    let mut ctx = session(dir, reader, owner)?;
    let search = call_tool(
        &mut ctx,
        "search",
        &json!({"scope": ["notes"], "query": "launch"}),
    )?;
    let loc = search["hits"][0].get("loc").ok_or_else(incomplete)?;
    let note: ReadResult = serde_json::from_value(call_tool(
        &mut ctx,
        "read",
        &json!({
            "vault": loc["vault"], "note": loc["note"], "verbosity": "detailed"
        }),
    )?)?;
    let lines = note.lines.ok_or_else(incomplete)?;
    let mut events = Vec::new();
    let mut history = Vec::new();
    let alias = |index: usize| format!("launch-{}", index + 1);
    for (i, line) in lines.iter().enumerate() {
        if line.author.origin != AuthorOrigin::Record || line.sources.iter().any(|s| !s.resolved) {
            return Err(incomplete());
        }
        let provenance = line.provenance.ok_or_else(incomplete)?;
        // In this one fixture each sentence precedes its optional pointer and tag.
        let [number, _] = line.loc.lines.ok_or_else(incomplete)?;
        let (body, _) = note
            .text
            .lines()
            .nth(number.checked_sub(1).ok_or_else(incomplete)? as usize)
            .and_then(|s| s.strip_prefix(&format!("- [{}] ", line.category)))
            .and_then(|s| s.split_once(&format!(" #{provenance} ")))
            .ok_or_else(incomplete)?;
        let (text, supersedes) = match line.pointers.as_slice() {
            [] => (body, None),
            [p] if p.resolved && p.type_ == PointerType::Supersedes => {
                let target = lines
                    .iter()
                    .position(|l| l.loc.line_id.as_ref() == Some(&p.line_id))
                    .ok_or_else(incomplete)?;
                let pointer = format!(" [[{}#^{}]]", p.target, p.line_id);
                (
                    body.strip_suffix(&pointer).ok_or_else(incomplete)?,
                    Some(alias(target)),
                )
            }
            _ => return Err(incomplete()),
        };
        if !line.superseded_by.is_empty() {
            history.push(alias(i));
        }
        events.push(Event {
            id: alias(i),
            actor: line.author.actor.clone(),
            kind: line.author.kind,
            category: line.category.clone(),
            provenance,
            text: text.into(),
            supersedes,
            unsourced: line.unsourced.clone(),
            sources: line
                .sources
                .iter()
                .map(|s| json!({"title": s.target}))
                .collect(),
        });
    }
    // Follow the citation itself. The checklist mentions a pending review,
    // but does not establish why Alice picked either day.
    let citation = lines
        .iter()
        .flat_map(|line| &line.sources)
        .next()
        .ok_or_else(incomplete)?;
    let source = call_tool(
        &mut ctx,
        "read",
        &json!({
            "vault": loc["vault"], "note": citation.target
        }),
    )?;
    let checklist = Source {
        note: source["loc"]["note"]
            .as_str()
            .ok_or_else(incomplete)?
            .into(),
        title: citation.target.clone(),
        text: source["text"].as_str().ok_or_else(incomplete)?.into(),
    };
    let Loc::Note(location) = note.loc else {
        return Err(incomplete());
    };
    let title = exograph::vault::parse_note(&location.note, note.text.as_bytes(), &[]).title;
    Ok((
        Launch {
            vault: location.vault,
            note: location.note,
            title,
            events,
            source: checklist,
        },
        history,
    ))
}

fn cleanup<T>(dir: &Path, result: Result<T>) -> Result<T> {
    if let Err(error) = std::fs::remove_dir_all(dir) {
        let cleanup = format!("remove demo root {}", dir.display());
        let context = match result {
            Err(original) => format!("{original}\nAlso failed to {cleanup}"),
            Ok(_) => cleanup,
        };
        return Err(Error::io(context, error));
    }
    result
}

pub(super) fn run(options: Options) -> std::result::Result<ExitCode, Failure> {
    let mut replay: Replay = serde_json::from_str(FIXTURE).map_err(Error::from)?;
    if options.same_client {
        replay.reader.clone_from(&replay.writer);
    }
    let suffix = random_hex(16).map_err(|e| Error::io("name demo root", e))?;
    let dir = std::env::temp_dir().join(format!("exograph-demo-{suffix}"));
    create_private_dir(&dir).map_err(|e| Error::io("create demo root", e))?;
    let result = record(&dir, &replay, options.without_correction)
        .and_then(|()| recall(&dir, &replay.reader, &replay.owner));
    let (launch, history) = cleanup(&dir, result)?;
    replay.launch = launch;

    let launch = &replay.launch;
    let mut current = launch
        .events
        .iter()
        .filter(|e| e.provenance == Provenance::Stated && !history.contains(&e.id));
    let decision = current.next().ok_or_else(incomplete)?;
    let reason = launch
        .events
        .iter()
        .find(|e| e.provenance == Provenance::Inferred)
        .ok_or_else(incomplete)?;
    if current.next().is_some()
        || decision.kind != AuthorKind::Human
        || decision.actor != replay.owner
    {
        return Err(incomplete().into());
    }
    if options.json {
        let mut output = json!(replay);
        output["answer"] =
            json!({"current": decision.id, "history": history, "unconfirmed": [reason.id]});
        print_json(&output)?;
    } else {
        let mut story = format!(
            "{} · offline · temporary root removed\n",
            replay.client_label
        );
        for event in &launch.events {
            story.push_str(&format!(
                "  {} ({})  {}\n",
                event.actor, event.provenance, event.text
            ));
        }
        story.push_str(&format!(
            "\nFresh session for {} · no transcript\n{}\n",
            replay.reader, replay.question
        ));
        story.push_str(&format!(
            "Current      {} Stated by Alice [{}]\n",
            decision.text, decision.id
        ));
        for old in launch.events.iter().filter(|e| history.contains(&e.id)) {
            story.push_str(&format!(
                "History      {} [{}] Replaced by [{}]\n",
                old.text, old.id, decision.id
            ));
        }
        story.push_str(&format!(
            "Unconfirmed  {} ({}, {}, {})\n",
            reason.text, reason.actor, reason.provenance, reason.id
        ));
        story.push_str(&format!("Source       {}/{}\n", launch.vault, launch.note));
        story.push_str(&format!(
            "Evidence     {} — “{}” Alice gave no reason.\n",
            launch.source.title,
            launch.source.text.lines().last().ok_or_else(incomplete)?
        ));
        print_out(&story)?;
    }
    Ok(ExitCode::SUCCESS)
}

#[test]
fn a_cleanup_failure_preserves_the_original_error_and_path() {
    let tmp = tempfile::tempdir().unwrap();
    let missing = tmp.path().join("gone");
    let error = cleanup::<()>(&missing, Err(Error::internal("append failed"))).unwrap_err();
    let message = error.to_string();
    assert!(message.contains("append failed"), "{message}");
    assert!(
        message.contains(&missing.display().to_string()),
        "{message}"
    );
}

#[test]
fn a_cold_reader_finds_the_actual_writes_even_after_an_index_rebuild() {
    use exograph::store::{Lease, sync_vault};

    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let mut replay: Replay = serde_json::from_str(FIXTURE).unwrap();
    replay.launch.note = "projects/new-plan.md".into();
    replay.launch.title = "New plan".into();
    replay.launch.events[2].text = "The launch is Monday.".into();
    record(dir, &replay, false).unwrap();
    let read = || recall(dir, &replay.reader, &replay.owner).unwrap();
    let before = read();
    assert_eq!(before.0.note, "projects/new-plan.md");
    assert_eq!(before.0.title, "New plan");
    assert_eq!(before.0.events[2].text, "The launch is Monday.");
    assert_eq!(before.1, ["launch-1"]);
    let root = Root::open(dir).unwrap();
    std::fs::remove_dir_all(root.index_dir()).unwrap();
    let lease = Lease::try_acquire(&root).unwrap().unwrap();
    sync_vault(&root, &lease).unwrap();
    drop(lease);
    assert_eq!(json!(read()), json!(before));
}
